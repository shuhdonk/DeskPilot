r"""Build the DeskPilot Windows installer (DeskPilot-Setup-<version>.exe).

One command:   python build_installer.py

Steps:
  1. read VERSION out of deskpilot.py  (the single source of truth)
  2. generate version_info.txt from it  -> the exe's right-click Properties
     is always in step with the app, so the two can never drift
  3. PyInstaller --onedir build into dist\DeskPilot\
  4. stage the private Node.js into dist\DeskPilot\node\  (downloaded once,
     cached in installer\node_cache\; skipped if you already have it there)
  5. copy app_icon.ico + OPTIONAL_EXTRAS.txt next to the exe
  6. compile DeskPilot.iss with Inno Setup -> installer\output\

Why onedir and not onefile: a 154 MB onefile re-extracts to a temp folder on
EVERY launch. Installed as a folder it starts faster, and the installer can
compress it. The app already looks for app_icon.ico and node\ next to the exe,
which is exactly where this layout puts them.

Requirements: PyInstaller (pip install pyinstaller) and Inno Setup 6
(winget install JRSoftware.InnoSetup). ISCC is auto-detected.
"""
from __future__ import annotations

import hashlib
import argparse
import os
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent                                  # projects/deskpilot, or the repo root
DIST = HERE / "dist" / "DeskPilot"
OUT = HERE / "output"
NODE_CACHE = HERE / "node_cache"


def _find_tree(candidates: list, marker: str) -> Path:
    """First folder that actually holds `marker`, else the first candidate.

    This script has to work from two different checkouts, and they disagree about where
    the program lives:
      * the dev workspace  - installer/ sits beside app/ (before 1.2.160: beside
                             deskpilot_web/ and deskpilot_data/)
      * the published repo - installer/ sits INSIDE the repo, and the app is flat at the
                             repo root (that is the layout INSTALL_*.md documents and
                             what github.com/shuhdonk/DeskPilot actually contains)
    Hard-coding either one makes the other fail, and it fails as "FATAL: web build
    incomplete" pointing at a path that looks like a typo - so probe for the marker file
    instead. Dev workspace is listed first, so nothing about the current build changes.
    """
    for c in candidates:
        if (c / marker).is_file():
            return c
    return candidates[0]

# ── the two flavours this script can build ───────────────────────────────────
# Same product name, same AppId, same install dir: `--web` builds the WebView2 shell
# as an IN-PLACE UPGRADE of DeskPilot, not a second program. That is deliberate (owner
# 2026-11-12: "I ultimately want it called DeskPilot still, so I will move this one
# before installing that one") and it means the .iss needs no changes at all - see
# select_flavour() for what actually differs.
WEB_DIR = _find_tree([ROOT / "app", ROOT / "deskpilot_web", ROOT], "web_main.py")
WEB_SRC = WEB_DIR / "deskpilot.py"
WEB_ENTRY = WEB_DIR / "web_main.py"
WEB_NEXT = WEB_DIR / "next"
WEB_UI = WEB_DIR / "web_ui.html"
sys.path.append(str(WEB_DIR))
from read_aloud import VOICE_FILES                        # noqa: E402  plain Python, no window
VOICE_LICENCE = HERE / "KOKORO-LICENSE.txt"

# Reassigned by select_flavour(). ENTRY is the script PyInstaller compiles: the Tk build
# runs deskpilot.py's main(), the web build runs web_main.py's, which subclasses it.
# The published repo ships the web shell only, so the classic tree may simply not be
# there - select_flavour() says so instead of building the web file under --tk.
TK_DIR = _find_tree([ROOT / "deskpilot_data"], "deskpilot.py")
SRC = TK_DIR / "deskpilot.py"
ENTRY = SRC
NEXT_DIR = TK_DIR / "next"
IS_WEB = False

# Node pin: the version this app is actually developed and tested against
# (24.x "Krypton" LTS). Override with --node-version, or --skip-node to ship a
# smaller installer that relies on a system Node. The zip layout is
# node-vX-win-x64\node.exe (+ npm, npx, corepack).
NODE_VERSION = "24.20.0"
NODE_URL = "https://nodejs.org/dist/v{v}/node-v{v}-win-x64.zip"

ISCC_CANDIDATES = [
    r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    r"C:\Program Files\Inno Setup 6\ISCC.exe",
    # `winget install JRSoftware.InnoSetup` without admin installs HERE, not in
    # Program Files, and adds nothing to PATH - so shutil.which() misses it too.
    # Expand at lookup time rather than hard-coding a username.
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"),
]


def read_version() -> str:
    """VERSION from deskpilot.py - the only place the version is written."""
    txt = SRC.read_text(encoding="utf-8", errors="replace")
    m = re.search(r'^VERSION\s*=\s*"([0-9.]+)"', txt, re.M)
    if not m:
        raise SystemExit(f"could not find VERSION in {SRC}")
    return m.group(1)


def write_version_info(version: str) -> Path:
    """Emit the PyInstaller version resource with `version` filled in.

    Written, never hand-edited: a stale FileVersion is exactly the drift this
    project avoids everywhere else.
    """
    parts = [int(p) for p in version.split(".")]
    while len(parts) < 4:
        parts.append(0)
    quad = ", ".join(str(p) for p in parts[:4])
    dotted = ".".join(str(p) for p in parts[:4])
    out = HERE / "version_info.txt"
    out.write_text(
        "# GENERATED by build_installer.py from deskpilot.py VERSION - do not edit.\n"
        "VSVersionInfo(\n"
        "  ffi=FixedFileInfo(\n"
        f"    filevers=({quad}),\n"
        f"    prodvers=({quad}),\n"
        "    mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)\n"
        "  ),\n"
        "  kids=[\n"
        "    StringFileInfo([StringTable('040904B0', [\n"
        "      StringStruct('CompanyName',      'Deskpilot'),\n"
        "      StringStruct('FileDescription',  'Deskpilot - local AI desktop assistant'),\n"
        f"      StringStruct('FileVersion',      '{dotted}'),\n"
        "      StringStruct('InternalName',     'DeskPilot'),\n"
        "      StringStruct('LegalCopyright',   'MIT License'),\n"
        "      StringStruct('OriginalFilename', 'DeskPilot.exe'),\n"
        "      StringStruct('ProductName',      'Deskpilot'),\n"
        f"      StringStruct('ProductVersion',   '{dotted}'),\n"
        "    ])]),\n"
        "    VarFileInfo([VarStruct('Translation', [1033, 1200])])\n"
        "  ]\n"
        ")\n",
        encoding="utf-8", newline="\n")
    return out


def run(cmd: list, cwd: Path | None = None) -> None:
    print("+ " + " ".join(str(c) for c in cmd))
    subprocess.run([str(c) for c in cmd], check=True, cwd=str(cwd) if cwd else None)


def spellchecker_data_args() -> list:
    r"""--add-data args for the spell-check dictionary, or [] if unavailable.

    Why this is not just "--collect-all spellchecker": the package ships 12
    language dictionaries (7.2 MB) and the app only ever checks English, so
    collect-all would add ~6.6 MB of dead weight to every installer on GitHub.
    Only en.json.gz is needed - 635 KB.

    Why it must be declared at all: pyspellchecker builds the resource path at
    RUNTIME (filename = f"resources/{lang}.json.gz"), so PyInstaller's static
    analysis cannot see it and there is no bundled hook for the package. Left
    alone, the exe builds clean and then fails on the first spell check - the
    worst failure mode, because nothing about the build looks wrong.

    Absent library -> [] and the feature is simply unavailable in the exe, which
    is correct: spell check is optional and off by default, so it must never be
    able to fail a build.
    """
    try:
        import importlib.util
        spec = importlib.util.find_spec("spellchecker")
    except Exception:
        spec = None
    if spec is None or not spec.submodule_search_locations:
        print("  spellchecker not installed - building WITHOUT spell check "
              "(pip install pyspellchecker to include it)")
        return []
    pkg = Path(next(iter(spec.submodule_search_locations)))
    en = pkg / "resources" / "en.json.gz"
    if not en.is_file():
        print(f"  WARNING: {en} missing - building WITHOUT spell check")
        return []
    print(f"  spell check: bundling {en.name} ({en.stat().st_size / 1024:.0f} KB)")
    # Windows --add-data separator is ';' -> lands at
    # _internal\spellchecker\resources\en.json.gz, where pkgutil.get_data looks.
    return ["--add-data", f"{en}{os.pathsep}spellchecker{os.sep}resources"]


def select_flavour(web: bool) -> None:
    """Point the build at the Tk tree or the web tree.

    What changes: the entry script, which deskpilot.py supplies VERSION, and which next/
    tree ships. What does NOT change: product name, AppId, install dir, exe name, or the
    data profile resolution in deskpilot.py - so a web installer upgrades an existing
    DeskPilot in place and keeps using %LOCALAPPDATA%\\Deskpilot... except that the web
    shell overrides its own profile to DeskpilotWeb at startup (web_main._web_profile),
    which is why the migrated history lives there and survives the install.
    """
    global SRC, ENTRY, NEXT_DIR, IS_WEB
    IS_WEB = bool(web)
    if not web:
        # Test TK_DIR, never SRC: SRC is a module global that a previous --web call has
        # already repointed at the web tree, so checking it here would pass in a checkout
        # that has no classic tree at all. (Caught by exactly that mistake in testing.)
        if not (TK_DIR / "deskpilot.py").is_file():
            raise SystemExit(
                f"FATAL: the classic (Tk) build needs {TK_DIR / 'deskpilot.py'}, and this\n"
                f"  checkout does not contain it. The published repo ships the web shell\n"
                f"  only - build it with:  python build_installer.py --web")
        SRC, ENTRY, NEXT_DIR = TK_DIR / "deskpilot.py", TK_DIR / "deskpilot.py", TK_DIR / "next"
        return
    missing = [str(p) for p in (WEB_SRC, WEB_ENTRY, WEB_UI) if not p.is_file()]
    missing += [str(WEB_NEXT / f) for f in
                ("settings_window.py", "settings_schema.py", "settings_ui.html")
                if not (WEB_NEXT / f).is_file()]
    if missing:
        raise SystemExit("FATAL: web build incomplete, missing:\n  " + "\n  ".join(missing))
    SRC, ENTRY, NEXT_DIR = WEB_SRC, WEB_ENTRY, WEB_NEXT
    print("flavour: WEB  (entry web_main.py, source %s)" % WEB_SRC.name)


def web_data_args() -> list:
    r"""--add-data for the web shell's own html, at the bundle ROOT.

    web_main.py reads web_ui.html off disk; in a frozen build __file__ is inside
    PYZ-00.pyz, so it resolves the path through sys._MEIPASS (web_main._resource_dir).
    Ship it somewhere that disagrees with that resolver and the exe builds cleanly,
    starts, prints "missing web_ui.html" and exits 2 - so verify_bundle() checks for it
    at the exact path the resolver will ask for.

    The four sibling .py modules (transcript_html, transcript_buffer, web_shim,
    web_dialogs) are NOT listed: they are statically imported, so PyInstaller compiles
    them into the PYZ. verify_bundle() confirms that from the toc instead.
    """
    if not IS_WEB:
        return []
    return ["--add-data", f"{WEB_UI}{os.pathsep}.", "--add-data",
            f"{WEB_DIR / 'ui' / 'edit_menu.js'}{os.pathsep}ui", "--add-data",
            f"{WEB_DIR / 'ui' / 'select_menu.js'}{os.pathsep}ui", "--add-data",
            f"{WEB_DIR / 'development.html'}{os.pathsep}.", "--paths", str(WEB_DIR)]


def check_voice(folder: Path) -> Path:
    """The voice of read aloud, complete and the files that are meant."""
    wrong = [name for name, digest in VOICE_FILES.items()
             if not (folder / name).is_file() or hashlib.sha256((folder / name).read_bytes()).hexdigest() != digest]
    if wrong:
        raise SystemExit("Voice files missing or not the right ones in %s: %s" % (folder, ", ".join(wrong)))
    return folder


def voice_folder() -> Path:
    """Where this build takes them from. They are too big for the source tree."""
    folder = os.environ.get("DP_VOICE_FILES", "")
    if not folder or not Path(folder).is_dir():
        raise SystemExit("Set DP_VOICE_FILES to a folder with %s.\n  They come from "
                         "https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.0" % " and ".join(VOICE_FILES))
    return check_voice(Path(folder))


def voice_data_args() -> list:
    r"""--add-data for the voice and its licence, at _internal\kokoro_models, where the app looks (deskpilot._voice_folders)."""
    args = []
    for f in [*(voice_folder() / name for name in VOICE_FILES), VOICE_LICENCE]:
        args += ["--add-data", f"{f}{os.pathsep}kokoro_models"]
    return args


def next_data_args() -> list:
    r"""--add-data for the settings UI: exactly the three files the child loads.

    Listed individually on purpose. --add-data with a DIRECTORY copies everything
    under it, and next/ is also where the development harness lives - a directory
    arg shipped every .bak / .pre-* backup, all seven test suites and __pycache__
    inside the installer.

    Missing files are fatal here: without them the child cannot start and Settings
    silently falls back to the Tk dialog, which is the exact failure mode
    verify_bundle() exists to catch.
    """
    nd = NEXT_DIR
    need = ("settings_window.py", "settings_schema.py", "settings_ui.html")
    missing = [f for f in need if not (nd / f).is_file()]
    if missing:
        raise SystemExit(f"FATAL: settings UI incomplete, missing {missing} in {nd}")
    args = []
    for f in need:
        args += ["--add-data", f"{nd / f}{os.pathsep}next"]
    return args


def pyinstaller_build(version: str) -> None:
    r"""onedir build of the app into dist\DeskPilot\."""
    if DIST.exists():
        shutil.rmtree(DIST, ignore_errors=True)
    vinfo = write_version_info(version)
    run([sys.executable, "-m", "PyInstaller",
         "--noconfirm", "--clean", "--windowed",
         "--name", "DeskPilot",
         "--distpath", HERE / "dist",
         "--workpath", HERE / "build",
         "--specpath", HERE / "build",
         "--icon", HERE / "app_icon.ico",
         "--version-file", vinfo,
         # the app reads these at runtime; hidden-import keeps them in the bundle
         "--hidden-import", "pypdf",
         "--hidden-import", "PIL.ImageGrab",
         "--hidden-import", "sounddevice",
         "--hidden-import", "speech_recognition",
         "--hidden-import", "pyaudio",
         "--hidden-import", "numpy",
         "--hidden-import", "espeakng_loader",
         # spell check (v1.1.78): imported inside try/except, so name it
         # explicitly rather than rely on the analysis catching it there.
         "--hidden-import", "spellchecker",
         # These four are NOT optional. A rebuild without phonemizer +
         # espeakng_loader produced an exe missing them entirely (365 + 7
         # entries), i.e. Kokoro TTS silently broken - caught only by
         # diffing the bundle afterwards. verify_bundle() below now fails the
         # build if they go missing again.
         "--collect-all", "kokoro_onnx",
         "--collect-all", "faster_whisper",
         "--collect-all", "phonemizer",
         "--collect-all", "espeakng_loader",
         # ── the WebView2 settings window (v1.2.29) ─────────────────────────
         # The app never imports webview at module level (only inside the child
         # path), so static analysis collects NONE of it - verified: a build
         # without these flags had zero webview files in _internal, which would
         # have silently degraded every shipped Settings back to Tk.
         # --collect-all, not --hidden-import: pywebview loads its GUI backend and
         # its JS bridge via importlib.import_module and ships .js/.dll payload.
         "--collect-all", "webview",
         # the WinForms backend does `import clr`; pythonnet leaves clr.__spec__
         # None, which defeats naive module analysis.
         "--collect-all", "pythonnet",
         "--hidden-import", "clr",
         "--hidden-import", "System",
         "--hidden-import", "Microsoft.VisualBasic",
         # the settings UI itself: schema + bridge + html, read at runtime from
         # sys._MEIPASS/next by the --settings-window child.
         *next_data_args(),
         *web_data_args(),
         # spell-check dictionary: en only, and only if the lib is installed
         *spellchecker_data_args(), *voice_data_args(),
         str(ENTRY)])
    verify_bundle()


def verify_bundle() -> None:
    """Fail loudly if the bundle is missing something the app needs at runtime.

    This is the recorded verification rule made automatic: a build that
    silently drops phonemizer / espeakng_loader ships an exe whose TTS is
    broken, and nothing else about the build looks wrong. Checked against the
    onedir payload (\"_internal\"), where collected packages land as real
    folders next to the exe.
    """
    internal = DIST / "_internal"
    if not internal.is_dir():
        raise SystemExit(f"PyInstaller produced no {internal} - build failed")
    check_voice(internal / "kokoro_models")
    names = {p.name.lower() for p in internal.iterdir()}
    blob = " ".join(sorted(names)).lower()
    # Only things that MUST be inside the bundle. Note what is deliberately
    # NOT here: nvidia\cublas (~735 MB) and the Whisper model weights
    # are external extras the user copies next to the exe - demanding them
    # here would fail every build (it did).
    # webview + pythonnet are required as of v1.2.29: without them the Settings
    # button silently opens the old Tk dialog in the shipped exe while everything
    # still "builds fine" - the same failure mode as the phonemizer story below.
    required = ("kokoro_onnx", "faster_whisper", "phonemizer", "espeakng_loader",
                "_sounddevice_data", "webview", "pythonnet")
    missing = [r for r in required if r not in blob]
    print(f"bundle payload: {len(names)} entries under _internal")
    if missing:
        raise SystemExit(
            "BUNDLE INCOMPLETE - missing: " + ", ".join(missing) +
            "\n  TTS/dictation would be broken in the shipped exe. "
            "Check the --collect-all / --hidden-import flags.")
    print("bundle verified: " + ", ".join(required))

    # Spell check (v1.1.78) is OPTIONAL and off by default, so it is reported
    # rather than required - demanding it here would fail every build on a
    # machine without pyspellchecker, the exact mistake the nvidia\cublas note
    # above warns about. But if the dictionary silently missed the bundle the
    # feature is dead in the shipped exe, so it must at least be stated.
    # The settings UI ships as data files; if they are absent the child cannot
    # start and the app falls back to Tk, so state it rather than stay silent.
    nxt = internal / "next"
    ui = nxt / "settings_ui.html"
    if nxt.is_dir() and ui.is_file():
        shipped = sorted(p.name for p in nxt.iterdir() if p.is_file())
        extra = [p.name for p in nxt.iterdir() if not p.is_file()]
        print(f"settings UI: bundled {shipped}"
              + (f"  ⚠ unexpected entries: {extra}" if extra else ""))
        if len(shipped) > 3:
            print(f"WARNING: {len(shipped)} files in next/ - expected exactly 3; "
                  f"development scratch is being shipped")
    else:
        print("settings UI: NOT bundled - Settings falls back to the Tk dialog")

    # ── web flavour only: the shell's own payload ───────────────────────────
    # Both of these are silent-death failures, the class verify_bundle exists for:
    # a missing web_ui.html makes the exe exit 2 on launch, and a web module that did
    # not make it into the PYZ raises ImportError the first time the window opens.
    if IS_WEB:
        # In onedir, sys._MEIPASS IS _internal (measured: next/ lands at _internal\next and
        # the shipped Tk build reads it from sys._MEIPASS/next). So --add-data "X;." putting
        # web_ui.html at _internal\web_ui.html is exactly what _resource_dir() asks for -
        # checking the bundle ROOT here was my error, and it failed a correct bundle.
        shell = internal / "web_ui.html"
        if not shell.is_file():
            raise SystemExit(
                f"BUNDLE INCOMPLETE - {shell} missing.\n"
                "  web_main._resource_dir() looks for web_ui.html at sys._MEIPASS (= _internal);\n"
                "  if it is not there the shipped exe prints 'missing web_ui.html' and exits 2.")
        print(f"web shell UI: bundled ({shell.stat().st_size / 1024:.0f} KB at "
              f"{shell.relative_to(DIST)})")
        toc0 = HERE / "build" / "DeskPilot" / "PYZ-00.toc"
        if toc0.is_file():
            t0 = toc0.read_text(encoding="utf-8", errors="replace")
            need = ("web_shim", "web_dialogs", "transcript_html", "transcript_buffer")
            gone = [m for m in need if m not in t0]
            if gone:
                raise SystemExit(
                    "BUNDLE INCOMPLETE - web modules not in the PYZ: " + ", ".join(gone) +
                    "\n  the web window would ImportError on first paint.")
            print("web modules: bundled " + ", ".join(need))

    en = internal / "spellchecker" / "resources" / "en.json.gz"
    print("spell check: " + (f"dictionary bundled ({en.stat().st_size / 1024:.0f} KB)"
                             if en.is_file() else
                             "NOT bundled - feature unavailable in this exe"))

    # Pure-Python modules are not loose folders in onedir - they live inside
    # PYZ-00.pyz. The build's PYZ-00.toc is the authoritative list, so consult
    # it too; checking _internal alone would give false confidence that
    # 'openai' shipped when it did not.
    toc = HERE / "build" / "DeskPilot" / "PYZ-00.toc"
    if toc.is_file():
        txt = toc.read_text(encoding="utf-8", errors="replace")
        mods = ("openai", "pypdf", "PIL.ImageGrab", "numpy", "av",
                "sounddevice", "speech_recognition", "tkinter", "sqlite3",
                "kokoro_onnx", "faster_whisper", "phonemizer", "espeakng_loader",
                "webview", "webview.platforms.winforms", "clr")
        gone = [m for m in mods if m not in txt]
        if gone:
            raise SystemExit("BUNDLE MISSING MODULES: " + ", ".join(gone) +
                             f"\n  (checked {toc})")
        print(f"module check OK against {toc.name}: {len(mods)} modules present")
    else:
        print(f"NOTE: no {toc} - module check skipped")


def stage_node(node_version: str) -> None:
    """Put a private Node.js next to the exe (the app appends it to PATH)."""
    target = DIST / "node"
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    zip_path = NODE_CACHE / f"node-v{node_version}-win-x64.zip"
    if not zip_path.is_file():
        NODE_CACHE.mkdir(parents=True, exist_ok=True)
        url = NODE_URL.format(v=node_version)
        print(f"downloading {url}")
        # v1.2.165: verified against nodejs.org's own SHASUMS256.txt, and written to a .part
        # file first, so a cut download or a tampered file never becomes the cached zip.
        part = zip_path.with_suffix(".zip.part")
        with urllib.request.urlopen(url, timeout=120) as r, open(part, "wb") as f:
            shutil.copyfileobj(r, f)
        sums_url = url.rsplit("/", 1)[0] + "/SHASUMS256.txt"
        with urllib.request.urlopen(sums_url, timeout=60) as r:
            sums = r.read().decode("utf-8", "replace")
        want = next((ln.split()[0] for ln in sums.splitlines()
                     if len(ln.split()) == 2 and ln.split()[1] == zip_path.name), "")
        got = hashlib.sha256(part.read_bytes()).hexdigest()
        if not want or want.lower() != got:
            part.unlink(missing_ok=True)
            raise SystemExit(f"Node.js checksum mismatch for {zip_path.name}: "
                             f"expected {want or '(not listed)'}, got {got}")
        part.replace(zip_path)
    tmp = HERE / "node_stage"
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(tmp)
    inner = tmp / f"node-v{node_version}-win-x64"
    if not inner.is_dir():
        raise SystemExit(f"unexpected zip layout in {zip_path}")
    shutil.move(str(inner), str(target))
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"staged node -> {target} ({(target / 'node.exe').stat().st_size} bytes node.exe)")


def stage_extras() -> None:
    for f in ("app_icon.ico", "OPTIONAL_EXTRAS.txt"):
        shutil.copy2(HERE / f, DIST / f)


def find_iscc() -> Path:
    for c in ISCC_CANDIDATES:
        if Path(c).is_file():
            return Path(c)
    w = shutil.which("iscc")
    if w:
        return Path(w)
    raise SystemExit(
        "Inno Setup not found. Install it:\n"
        "    winget install JRSoftware.InnoSetup\n"
        "or pass --iscc <path to ISCC.exe>")


def guard_version_is_new(version: str, allow_duplicate: bool) -> None:
    """Refuse to build a version whose installer already exists.

    This is the mechanical half of a rule that prose kept failing to enforce: after
    editing deskpilot.py, bump VERSION and build. Forgetting the bump is invisible -
    the build succeeds and silently overwrites the previous release's bytes with a
    different program under the same name, so nobody can tell which exe has which fix.
    Failing here makes the forgotten bump impossible to miss.

    --allow-duplicate is the escape hatch for a genuine rebuild of the SAME source
    (e.g. after fixing the packaging without touching the app). It compares the source
    hash recorded for that version, so it cannot be used to paper over a real change.
    """
    exe = OUT / f"DeskPilot-Setup-{version}.exe"
    if not exe.is_file():
        return
    src_sha = hashlib.sha256(SRC.read_bytes()).hexdigest()
    stamp = OUT / f"DeskPilot-Setup-{version}.sha256"
    recorded = stamp.read_text(encoding="utf-8").split("\n")[0].strip() if stamp.is_file() else ""
    if allow_duplicate:
        print(f"  note: rebuilding over the existing {exe.name} (--allow-duplicate)")
        return
    if recorded and recorded == src_sha:
        raise SystemExit(
            f"{exe.name} was already built from this exact source. Nothing to do.\n"
            f"  Rebuild it deliberately with --allow-duplicate.")
    raise SystemExit(
        f"VERSION is still {version!r} but {exe.name} already exists, built from\n"
        f"different source (recorded {recorded[:12] or 'n/a'}..., now {src_sha[:12]}...).\n"
        f"\n"
        f"  You edited deskpilot.py without bumping VERSION. Bump it first, then build:\n"
        f"      deskpilot.py:  VERSION    = \"{version}\"   ->  the next number\n"
        f"  If this really is a rebuild of the same source, pass --allow-duplicate.")


# ctranslate2, onnxruntime and espeak-ng need these next to the app. PyInstaller only
# warns when it cannot find them, so 1.2.302 was built with no working voice.
CPP_RUNTIME = ("msvcp140.dll", "msvcp140_1.dll", "vcruntime140.dll", "vcruntime140_1.dll")


def _missing_runtime(folders) -> list:
    found = {p.name.lower() for d in folders if Path(d).is_dir() for p in Path(d).iterdir()}
    return [n for n in CPP_RUNTIME if n not in found]


def check_cpp_runtime(folders=None) -> None:
    """Stop before the freeze (and the release claim) if the runtime cannot be collected."""
    if folders is None:
        folders = [d for d in os.environ.get("PATH", "").split(os.pathsep) if d]
        folders += [sys.base_prefix, os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")]
    missing = _missing_runtime(folders)
    if missing:
        raise SystemExit(
            "Microsoft C++ runtime not found: " + ", ".join(missing) +
            "\n  Voice input and speech would not work in the shipped app."
            "\n  Put a folder holding the 64-bit files on PATH, then build again.")


def make_installer(version: str, iscc: Path) -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    run([iscc, f"/DAppVersion={version}",
         f"/DDistDir={DIST}",
         f"/DOutDir={OUT}",
         HERE / "DeskPilot.iss"])
    exe = OUT / f"DeskPilot-Setup-{version}.exe"
    if not exe.is_file():
        raise SystemExit(f"ISCC ran but {exe} is missing")
    stamp = OUT / f"DeskPilot-Setup-{version}.sha256"
    stamp.write_text(hashlib.sha256(SRC.read_bytes()).hexdigest() + "\n"
                     f"{SRC.stat().st_size} bytes of {SRC.name} at "
                     f"{__import__('datetime').datetime.now():%Y-%m-%d %H:%M:%S}\n",
                     encoding="utf-8")
    print(f"\ninstaller: {exe}  ({exe.stat().st_size / 1048576:.1f} MB)")
    print(f"source   : sha256 {hashlib.sha256(SRC.read_bytes()).hexdigest()}")
    print(f"           recorded for the rebuild guard in {stamp.name}")
    return exe


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--allow-duplicate", action="store_true",
                    help="rebuild over an existing installer for the same VERSION. Without it a\n                    forgotten version bump stops the build, because shipping two different\n                    programs under one name makes fixes untraceable.")
    ap.add_argument("--skip-pyinstaller", action="store_true",
                    help="reuse an existing dist\\DeskPilot (iterate on the .iss fast)")
    ap.add_argument("--skip-node", action="store_true",
                    help="do not bundle Node (smaller installer, npx MCP servers "
                         "then need a system Node)")
    ap.add_argument("--node-version", default=NODE_VERSION)
    ap.add_argument("--iscc")
    ap.add_argument("--web", action="store_true",
                    help="build the WebView2 shell (app/) instead of the Tk UI.\n"
                         "Same product name, AppId and install dir, so it upgrades an\n"
                         "existing DeskPilot in place - move or uninstall the Tk install\n"
                         "first if you want to keep it.")
    args = ap.parse_args()

    select_flavour(args.web)
    version = read_version()
    print(f"VERSION from deskpilot.py: {version}")

    # Before any expensive step: catch a forgotten VERSION bump here rather than after
    # four minutes of PyInstaller.
    guard_version_is_new(version, args.allow_duplicate)
    if args.web:
        import verify_release
        verify_release.preflight()

    if not args.skip_pyinstaller:
        check_cpp_runtime()
        voice_folder()                           # before the freeze, not after minutes of it
        pyinstaller_build(version)
    if not DIST.is_dir():
        raise SystemExit(f"{DIST} missing - run without --skip-pyinstaller first")

    if not args.skip_node:
        stage_node(args.node_version)
    stage_extras()
    iscc = Path(args.iscc) if args.iscc else find_iscc()
    if args.web:
        verify_release.frozen(version)
    make_installer(version, iscc)
    if args.web:
        verify_release.verify(version, require_both=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
