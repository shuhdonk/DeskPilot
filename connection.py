"""Which server and model a chat works with.

The settings hold the default connection and the saved ones ("profiles"). A chat can have a choice of its own in `chat["model"]`:
{"profile": name} follows that saved connection, with "model" it takes another model of it, and {"profile": "", "server": url,
"model": id} is a model of a server that was the default when it was picked. A key is never in a chat. Without a choice the chat
follows the default. A choice that is gone is never replaced by another model or account: its connection has no server, `missing`
says what is gone, and `refuse` stops every request for it.

`Settings` are the app's settings. Read, the connection in them is the one of the chat that the code works for. Everything else, and
every copy (`dict(settings)`), is what is stored, so that saving can never turn a chat's model into the default."""
from typing import Any, Dict, List

CONNECTION_PROFILES_MAX = 40

# What a saved connection profile holds. Deliberately the SAME keys the settings
# form uses, so applying a profile is a plain merge and there is no second schema
# to keep in step. `kind` is "openrouter" or "server" and only drives the UI.
PROFILE_KEYS = ("server_url", "api_key", "model_name", "provider_routing",
                "context_window_override", "max_tokens")
PROFILE_BLANKS = {"context_window_override": 0, "max_tokens": 0}   # the rest blank to ""


def _profiles(settings: dict) -> List[dict]:
    """The saved connection profiles, sanitised.

    Stored in the settings file rather than a separate one: they ARE settings, and
    a second file would need its own backup/atomic-write story for no gain. Every
    read sanitises, because this list is user-editable JSON on disk and a malformed
    entry must not take the Settings window down.
    """
    raw = (settings or {}).get("connection_profiles")
    out: List[dict] = []
    if not isinstance(raw, list):
        return out
    for item in raw[:CONNECTION_PROFILES_MAX]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        row = {"name": name[:60],
               "kind": "openrouter" if str(item.get("kind")) == "openrouter" else "server"}
        for k in PROFILE_KEYS:
            v = item.get(k)
            row[k] = "" if v is None else v
        out.append(row)
    return out


def profile_apply(settings: dict, name: str) -> dict:
    """Return the settings keys a named profile would set. Does not mutate.

    A pure function so the UI can preview what a profile will do, and so the
    "apply" path is testable without a settings file. Unknown name -> {}.
    """
    want = str(name or "").strip().lower()
    for row in _profiles(settings):
        if row["name"].lower() == want:
            # v1.2.156: EVERY key, blanks included. Skipping blanks kept the previous connection's
            # value, so one server's API key was sent to the next server.
            return {k: (row[k] if row.get(k) not in (None, "") else PROFILE_BLANKS.get(k, ""))
                    for k in PROFILE_KEYS}
    return {}


def profile_upsert(settings: dict, name: str, values: dict,
                   kind: str = "server") -> dict:
    """Add or replace a profile by name. Returns the new settings dict.

    Replacing by name (rather than appending a duplicate) is what makes "save"
    idempotent: pressing Save twice on the same profile must not leave two entries
    that then disagree about which one is current.
    """
    name = str(name or "").strip()[:60]
    if not name:
        return settings
    rows = [r for r in _profiles(settings) if r["name"].lower() != name.lower()]
    row = {"name": name,
           "kind": "openrouter" if str(kind) == "openrouter" else "server"}
    for k in PROFILE_KEYS:
        v = (values or {}).get(k)
        row[k] = "" if v is None else v
    rows.append(row)
    settings = dict(settings or {})
    settings["connection_profiles"] = rows[:CONNECTION_PROFILES_MAX]
    return settings


def profile_delete(settings: dict, name: str) -> dict:
    """Remove a profile by name. Returns the new settings dict."""
    want = str(name or "").strip().lower()
    settings = dict(settings or {})
    settings["connection_profiles"] = [r for r in _profiles(settings)
                                       if r["name"].lower() != want]
    return settings


KEYS = PROFILE_KEYS


def choice(chat: Any) -> dict:
    """The chat's own choice, or {}."""
    c = chat.get("model") if isinstance(chat, dict) else None
    c = {k: c[k].strip() for k in ("profile", "server", "model") if isinstance(c.get(k), str)} if isinstance(c, dict) else {}
    return c if c.get("profile") or (c.get("server") and c.get("model")) else {}


def new_name(name: Any, renamed: Any) -> Any:
    """What a connection is called after these renames, [[old, new], ...] in the order they were made."""
    for pair in renamed if isinstance(renamed, list) else []:
        if isinstance(pair, list) and len(pair) == 2 and isinstance(name, str) and name.lower() == str(pair[0]).lower():
            name = str(pair[1])
    return name


def rename(chats: Any, renamed: Any) -> None:
    """Chats follow their connection to its new name."""
    for chat in chats:
        if choice(chat).get("profile"):
            chat["model"]["profile"] = new_name(choice(chat)["profile"], renamed)


def _on_server(stored: dict, default: dict, url: str) -> dict:
    """What is known about a server that was the default once. With several accounts there, nobody knows which: then none."""
    if default.get("server_url") == url:
        return default
    found = [c for c in (profile_apply(stored, p["name"]) for p in _profiles(stored)) if c["server_url"] == url]
    return found[0] if len({c["api_key"] for c in found}) == 1 else {}


def of_chat(stored: dict, chat: Any) -> dict:
    """The connection of this chat, as a dict of its own."""
    default = {k: stored.get(k) for k in KEYS}
    c = choice(chat)
    if not c:
        return default
    conn = profile_apply(stored, c["profile"]) if c.get("profile") else _on_server(stored, default, c["server"])
    if conn.get("server_url"):
        return dict(conn, model_name=c.get("model") or conn["model_name"])
    return dict(PROFILE_BLANKS, server_url="", api_key="", provider_routing="",
                model_name=c.get("model") or c["profile"], missing=c.get("profile") or c["server"])


def missing(conn: Any) -> str:
    """The name of a connection that a chat was given and that is gone, or ""."""
    return (conn or {}).get("missing") or ""


class Gone(RuntimeError):
    """A request for a chat whose connection is gone. It is not sent to anyone else."""


def refuse(conn: Any) -> None:
    if missing(conn):
        raise Gone("This chat's connection \u201c%s\u201d is gone. Pick a model at the top, then send again." % missing(conn))


def identity(conn: dict) -> tuple:
    """Equal for two chats that have the same model with the same window."""
    return tuple(conn.get(k) or "" for k in ("server_url", "api_key", "model_name", "provider_routing", "context_window_override"))


class Settings(dict):
    def __init__(self, stored, chat):
        """`chat()` is the connection that the code which reads works with, or None for the default."""
        super().__init__(stored)
        self._chat = chat

    def stored(self) -> dict:
        return dict(self)

    def __getitem__(self, k):
        own = self._chat() if k in KEYS else None
        return super().__getitem__(k) if own is None else own.get(k)

    def get(self, k, default=None):
        own = self._chat() if k in KEYS else None
        if own is None:
            return super().get(k, default)
        return default if own.get(k) is None else own[k]
