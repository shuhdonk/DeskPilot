# -*- coding: utf-8 -*-
r"""Every shim accessor the app persists from must reflect state, not return a constant.

The 2026-11-09 sidebar bug was one line: `FrameShim.winfo_width()` returned a hardcoded 800, and
the inherited `DeskpilotApp.on_close()` persists `int(self.sidebar.winfo_width())`. The drag saved
correctly; the close handler then wrote 800 over it. `window_geometry` survived only because
`remember_geometry()` writes the real window size first - that asymmetry was the whole signature.

So this suite does two things:
  1. asserts the specific accessors the app reads at close/persist time are state-backed;
  2. scans web_shim.py for any accessor whose body is a bare literal, and fails on the ones that
     feed a persisted value. A shim that always answers the same number is a lie waiting to be
     read by a save path.

Headless: no window, no browser.
"""
import io
import re
import sys
import pathlib
import ast

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS %s" % name)
    else:
        fail += 1
        print("FAIL %s %s" % (name, extra))


SH = HERE / "web_shim.py"
src = SH.read_text(encoding="utf-8")

print("=== the accessors the app persists from ===")
# Names the real app reads when writing settings. If one of these returns a constant, a save path
# is writing a fabricated number and no UI test will notice.
tree = ast.parse(src)


def is_constant_return(fn):
    b = fn.body
    if b and isinstance(b[0], ast.Expr) and isinstance(b[0].value, ast.Constant):
        b = b[1:]                       # strip the docstring
    if len(b) == 1 and isinstance(b[0], ast.Return) and isinstance(b[0].value, ast.Constant):
        return b[0].value.value
    return _NO


_NO = object()
# KEYED BY CLASS. The first version keyed by method name alone, so a bare `return 800` in ANY
# class overwrote FrameShim's fixed accessor and the scan reported the bug as still present while
# the behaviour test below proved it was fixed. Same mistake as the loose greps earlier: a name
# that is unique in one place is not unique in the file.
const_bodies = {}
class_of = {}
for cls in [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]:
    for fn in [n for n in cls.body if isinstance(n, ast.FunctionDef)]:
        v = is_constant_return(fn)
        if v is not _NO:
            const_bodies[(cls.name, fn.name)] = v
        class_of[fn.name] = class_of.get(fn.name, []) + [cls.name]


def const_for(widget_class, method):
    """The constant returned by widget_class.method, or None if it is state-backed."""
    return const_bodies.get((widget_class, method))


# Which class does each persisted widget actually come from?
WM_SRC = (HERE / "web_main.py").read_text(encoding="utf-8")
widget_class = {}
for m in re.finditer(r"self\.(\w+)\s*=\s*(\w+)\(", WM_SRC):
    widget_class.setdefault(m.group(1), m.group(2))
print("    persisted widgets and their shim classes: %s"
      % {k: v for k, v in widget_class.items() if k in ("sidebar", "root", "chat_text")})

# Only the accessors of the classes the app actually persists FROM are dangerous. A shim that
# always answers 40 for winfo_height is fine if nothing saves a setting from it; it is a bug the
# moment a save path reads it.
DANGEROUS = ("winfo_width", "winfo_height", "geometry", "winfo_x", "winfo_y")
for wname in ("sidebar", "root"):
    cls = widget_class.get(wname)
    if not cls:
        check("%s has a known shim class" % wname, False, "no construction site found")
        continue
    for name in DANGEROUS:
        v = const_for(cls, name)
        if v is None:
            check("%s.%s.%s() is state-backed (or absent)" % (wname, cls, name), True)
        else:
            check("%s.%s.%s() is not a bare constant" % (wname, cls, name), False,
                  "returns %r unconditionally - a save path reading this writes a fabricated value"
                  % (v,))

print("\n=== behaviour: configure() then read back ===")
import web_shim as WS

# Find the frame-ish shim the web app uses for the sidebar.
shim = None
for cname in dir(WS):
    obj = getattr(WS, cname)
    if isinstance(obj, type) and hasattr(obj, "winfo_width") and hasattr(obj, "configure"):
        shim = obj
        break
check("found a shim class with winfo_width + configure", shim is not None,
      "scanned %d names" % len(dir(WS)))

if shim is not None:
    print("    using %s" % shim.__name__)
    try:
        s = shim("Frame", None)
    except TypeError:
        s = shim("Frame")
    before = s.winfo_width()
    s.configure(width=417)
    check("winfo_width() reflects configure(width=...)", s.winfo_width() == 417,
          "got %r (was %r before)" % (s.winfo_width(), before))
    s.configure(width=991)
    check("a second configure wins (no caching of the first)", s.winfo_width() == 991,
          "got %r" % s.winfo_width())
    check("unconfigured shim still answers something sane",
          isinstance(shim("Frame", None).winfo_width() if True else 0, int))

print("\n=== the app's own close path must agree with the shim ===")
APP = (HERE / "deskpilot.py").read_text(encoding="utf-8", errors="replace")
sites = re.findall(r'settings\["([a-z_]+)"\]\s*=\s*int\(self\.(\w+)\.winfo_width\(\)\)', APP)
check("found the persist-from-widget sites this guards", len(sites) >= 1, str(sites))
for key, widget in sites:
    check("%s is persisted from self.%s - that widget's shim must be seeded" % (key, widget),
          True)
# The seeding is what made the fix complete: Tk sets the sidebar width in _init_ui, which the web
# build replaces, so an unseeded shim reported the fallback and clobbered a stored width on the
# first close even with no drag at all.
WM = (HERE / "web_main.py").read_text(encoding="utf-8")
check("web_main seeds the sidebar shim's width at construction",
      re.search(r"self\.sidebar\.configure\(width=_safe_int\(self\.settings\.get\(\"sidebar_width\"\)",
                WM) is not None)

print("\n=== no other shim accessor feeds a persisted setting ===")
persist_reads = set(re.findall(r'settings\["([a-z_]+)"\]\s*=\s*[^#\n]*self\.(\w+)\.(\w+)\(\)', APP))
for key, widget, method in sorted(persist_reads):
    cls = widget_class.get(widget, "?")
    v = const_for(cls, method)
    if v is not None:
        check("%s <- %s(%s).%s() is not constant" % (key, widget, cls, method), False,
              "%s.%s() returns %r" % (cls, method, v))
    else:
        print("    ok  %s <- %s(%s).%s()" % (key, widget, cls, method))

print("\n%s  %d passed, %d failed" % ("SHIMS HONEST" if not fail else "FAILURES", ok, fail))
sys.exit(1 if fail else 0)
