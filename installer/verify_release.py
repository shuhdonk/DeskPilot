"""Run standalone after both builds, or as a gate in each platform builder."""
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile

HERE = Path(__file__).resolve().parent
APP = HERE.parent / "app"
if not APP.is_dir():
    APP = HERE.parent
OUT = HERE / "output"


def preflight():
    ui = APP / "web_ui.html"
    subprocess.run([sys.executable, str(APP/"build_ui.py"), "--check"],check=True)
    if shutil.which("node"):
        for path in (ui, APP/"next/settings_ui.html"):
            subprocess.run(["node","-e","new Function(require('fs').readFileSync(process.argv[1],'utf8').split('<script>')[1].split('</script>')[0])",str(path)],check=True)
    from build_linux import FILES
    for name in FILES:
        if name.endswith(".py"):
            compile((APP/name).read_bytes(),name,"exec")
    version = re.search(r'^VERSION\s*=\s*"([\d.]+)"',(APP/"deskpilot.py").read_text("utf8"),re.M).group(1)
    print("Verified desktop bundle, settings and Python sources",version)
    return version


def frozen(version):
    from PyInstaller.archive.readers import CArchiveReader
    root = HERE / "dist/DeskPilot"
    archive = CArchiveReader(str(root/"DeskPilot.exe"))
    modules = archive.open_embedded_archive("PYZ.pyz")
    for name in ("deskpilot","conversation_store","desktop_runtime","main_geometry","workspace",
                 "development","game_studio","workflows","workflow_ai","model_lab","recovery","project_hub","memory_hub",
                 "productivity","chat_transfer","temp_files","project_folder","one_window","connection","loops","turns","keep_going","read_aloud","dictation","review_series","stay_awake","window_layout","sqlite3","psutil","pypdf"):
        if modules.extract(name) is None:
            raise ValueError("Missing frozen module "+name)
    if version not in modules.extract("deskpilot").co_consts or b"desktop_info" not in archive.extract("web_main"):
        raise ValueError("Frozen app version or bridge mismatch")
    for name in ("web_ui.html","ui/edit_menu.js","ui/select_menu.js","development.html","next/settings_ui.html","next/settings_window.py","next/settings_schema.py"):
        if (root/"_internal"/name).read_bytes() != (APP/name).read_bytes():
            raise ValueError("Stale package file "+name)
    print("Verified Windows bundle",version)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def verify(version, require_both=True):
    from build_linux import FILES
    exe = OUT/f"DeskPilot-Setup-{version}.exe"
    linux = OUT/f"DeskPilot-{version}-linux.zip"
    if not require_both and not (exe.is_file() and exe.with_suffix(".sha256").is_file() and linux.is_file()):
        return
    with zipfile.ZipFile(linux) as z:
        if z.testzip() or len(set(z.namelist()))!=len(z.namelist()):
            raise ValueError("Invalid ZIP contents")
        for name in FILES:
            if z.read(name)!=(APP/name).read_bytes():
                raise ValueError("Stale Linux file "+name)
        for name in ("install.sh","run.sh"):
            if not z.getinfo(name).external_attr >> 16 & 0o111 or b"\r" in z.read(name):
                raise ValueError("Linux script mode or line ending mismatch")
    with exe.open("rb") as f:
        if f.read(2)!=b"MZ" or exe.stat().st_size<1000000:
            raise ValueError("Windows setup file invalid")
    if exe.with_suffix(".sha256").read_text("utf8").splitlines()[0]!=digest(APP/"deskpilot.py"):
        raise ValueError("Windows source stamp mismatch")
    checksums=OUT/f"DeskPilot-{version}-SHA256SUMS.txt"
    lines=[digest(p)+"  "+p.name for p in (exe,linux)]
    if checksums.exists() and checksums.read_text("utf8").splitlines()!=lines:
        raise ValueError("Release artifacts differ from the existing checksums")
    checksums.write_bytes(("\n".join(lines)+"\n").encode())
    print("Verified release",checksums)


if __name__=="__main__":
    version=preflight()
    if "--frozen" in sys.argv:
        frozen(version)
    verify(version)
