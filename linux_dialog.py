"""Scoped AT-SPI recovery for Linux. No global input, focus changes or screenshots."""
import asyncio
import os

ROOT = "/org/a11y/atspi/accessible/root"
REGISTRY = "org.a11y.atspi.Registry"
ACCESS = "org.a11y.atspi.Accessible"
ACTION = "org.a11y.atspi.Action"
DBUS = "org.freedesktop.DBus"


def session():
    kind = os.environ.get("XDG_SESSION_TYPE", "").lower()
    if kind == "wayland" or (kind != "x11" and os.environ.get("WAYLAND_DISPLAY")):
        return "Wayland"
    return "X11" if kind == "x11" or os.environ.get("DISPLAY") else "Linux"


def owned(pid, leader):
    try:
        return (leader > 1 and os.getsid(leader) == leader != os.getsid(0)
                and os.getsid(pid) == leader)
    except (AttributeError, OSError, ValueError):
        return False


async def call(bus, dest, path, interface, member, sig="", args=()):
    from dbus_next import Message, MessageType
    result = await bus.call(Message(destination=dest, path=path, interface=interface,
                                    member=member, signature=sig, body=list(args)))
    if not result or result.message_type != MessageType.METHOD_RETURN:
        raise RuntimeError("Unavailable accessibility object")
    return result.body[0]


async def pid_for(bus, dest):
    if not dest.startswith(":"):
        return 0
    return await call(bus, DBUS, "/org/freedesktop/DBus", DBUS,
                      "GetConnectionUnixProcessID", "s", [dest])


async def inspect_dialog(bus, dest, path, pid):
    from dialog_watch import Dialog
    async def get(node, key):
        return await call(bus, dest, node, ACCESS, key)

    async def name(node):
        result = await call(bus, dest, node, DBUS+".Properties", "Get", "ss", [ACCESS, "Name"])
        return result.value or ""

    # AT-SPI state bits: enabled 8, modal 16, showing 25, visible 30.
    state = (await get(path, "GetState"))[0]
    if not (state & (1 << 25) and state & (1 << 30)):
        return
    title = await name(path)
    valid = bool(state & (1 << 16))
    queue = list(await get(path, "GetChildren"))
    labels, buttons, visited = [], [], set()
    while queue and len(visited) < 40:
        owner, node = queue.pop()
        if owner not in ("", dest) or node in visited:
            valid = False
            break
        visited.add(node)
        role = (await get(node, "GetRoleName")).casefold()
        label = await name(node)
        children = await get(node, "GetChildren")
        if role in ("push button", "button"):
            buttons.append(node)
            flags = (await get(node, "GetState"))[0]
            valid &= (label.strip().casefold() == "ok" and not children and
                      all(flags & (1 << bit) for bit in (8, 25, 30)))
        elif role in ("label", "static", "static text", "panel", "filler", "image",
                      "grouping", "section", "icon", "graphic", "root pane"):
            if label:
                labels.append(label)
        else:
            valid = False
            break
        queue.extend(children)
    ok = buttons[0] if len(buttons) == 1 else ""
    if valid and ok and not queue:
        actions = await call(bus, dest, ok, ACTION, "GetActions")
        # Qt buttons may additionally support SetFocus. Never invoke it.
        names = [a[0].casefold().replace(" ", "") for a in actions]
        trigger = [i for i, name in enumerate(names) if name in ("press", "click", "activate")]
        valid = len(trigger) == 1 and all(i in trigger or name == "setfocus" for i, name in enumerate(names))
        if valid:
            ok = (ok, trigger[0])
    text = "\n".join(labels)
    return Dialog((dest, path), pid, title, text, ok,
                  bool(valid and ok and not queue and len(text)+len(title) <= 2048))


async def windows(bus, apps, leader):
    result = []
    if len(apps) > 512:
        raise RuntimeError("Too many applications")
    for dest, root in apps:
        try:
            pid = await pid_for(bus, dest)
        except RuntimeError:
            continue  # application departed the registry
        if not pid or not owned(pid, leader):
            continue
        children = await call(bus, dest, root, ACCESS, "GetChildren")
        if len(children) > 128:
            raise RuntimeError("Too many windows")
        for owner, path in children:
            if owner not in ("", dest):
                continue
            role = await call(bus, dest, path, ACCESS, "GetRoleName")
            if role.casefold() not in ("dialog", "alert", "alert message", "file chooser", "option pane"):
                continue
            d = await inspect_dialog(bus, dest, path, pid)
            if d:
                if role.casefold() not in ("dialog", "alert", "alert message"):
                    from dataclasses import replace
                    d = replace(d, standard=False)
                result.append(d)
    return result


async def probe(leader=None, target=None, live=None):
    from dbus_next.aio import MessageBus
    session_bus = await MessageBus().connect()
    try:
        address = await call(session_bus, "org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus", "GetAddress")
    finally:
        session_bus.disconnect()
    if not address or not address.startswith("unix:"):
        raise RuntimeError("No local accessibility bus")
    bus = await MessageBus(bus_address=address).connect()
    try:
        apps = await call(bus, REGISTRY, ROOT, ACCESS, "GetChildren")
        if leader is None:
            return len(apps)
        found = await windows(bus, apps, leader)
        if target is None:
            return found
        from dialog_watch import classify
        if found != [target] or not classify(target):
            return False
        dest, path = target.hwnd
        if await pid_for(bus, dest) != target.pid or not owned(target.pid, leader) or not live():
            return False
        return bool(await call(bus, dest, target.ok[0], ACTION, "DoAction", "i", [target.ok[1]]))
    finally:
        bus.disconnect()


def query(*args):
    return asyncio.run(asyncio.wait_for(probe(*args), timeout=2.5))


def diagnostic():
    try:
        count = query()
        return {"ok": bool(count), "message": (
            f"AT-SPI connected. {count} registered applications. Only accessible dialogs can be detected."
            if count else "AT-SPI connected, but no applications are registered. Check desktop accessibility settings.")}
    except ImportError:
        return {"ok": False, "message": "Missing dbus-next. Run sh install.sh in the extracted Linux folder."}
    except Exception:
        return {"ok": False, "message": "Cannot reach AT-SPI. Check at-spi2-core and launch DeskPilot from your desktop session."}


def cpu(pid):
    try:
        with open(f"/proc/{pid}/stat", encoding="utf8") as src:
            fields = src.read().rsplit(")", 1)[1].split()
        return (int(fields[11])+int(fields[12]))/os.sysconf("SC_CLK_TCK")
    except (OSError, IndexError, ValueError, AttributeError):
        return None
