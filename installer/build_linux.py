"""Build the Linux source installer from the same app tree as the Windows setup."""
import re
import zipfile
from pathlib import Path


HERE = Path(__file__).resolve().parent
APP = HERE.parent / "app"
if not APP.is_dir():
    APP = HERE.parent
FILES = ("model_call.py", "reviewer.py", "claude_code.py", "command_schedule.py", "lead_acceptance.py", "adversarial.py", "release_gate.py", "cache_probe.py", "usage_meter.py", "deskpilot.py", "chatgpt_plan.py", "conversation_store.py", "desktop_runtime.py", "main_geometry.py", "workspace.py", "productivity.py", "chat_transfer.py", "temp_files.py", "window_layout.py", "game_studio.py", "workflows.py", "workflow_ai.py", "model_lab.py", "project_hub.py", "memory_hub.py", "dialog_watch.py", "linux_dialog.py", "check_linux_dialog.py", "recovery.py", "development.py", "development.html", "web_main.py", "web_shim.py", "web_dialogs.py", "web_ui.html", "ui/edit_menu.js",
         "transcript_html.py", "transcript_buffer.py", "requirements.txt",
         "next/settings_schema.py", "next/settings_window.py", "next/settings_ui.html")
INSTALL = """#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ "$(uname -s)" != Linux ]; then
    echo "Run this installer on Linux." >&2
    exit 1
fi
python3 -c 'import tkinter, venv' || {
    echo "Install Python 3, Tk and venv first. See INSTALL_LINUX.md." >&2
    exit 1
}
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip check
.venv/bin/python -c 'import openai, webview, dbus_next'
echo "DeskPilot installed. Start it with sh run.sh"
"""
RUN = """#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
    echo "Run sh install.sh first." >&2
    exit 1
fi
exec .venv/bin/python web_main.py "$@"
"""


def build():
    import verify_release
    verify_release.preflight()
    version = re.search(r'^VERSION\s*=\s*"([\d.]+)"', (APP / "deskpilot.py").read_text(
        encoding="utf-8"), re.MULTILINE).group(1)
    target = HERE / "output" / f"DeskPilot-{version}-linux.zip"
    target.parent.mkdir(exist_ok=True)
    contents = {name: (APP / name).read_bytes() for name in FILES}
    guide = (APP / "INSTALL_LINUX.md").read_text(encoding="utf-8")
    guide = re.sub(r"## Step 2 .*?(?=## Step 3)", """## Step 2 - Open the extracted folder

Open a terminal in the folder containing this file and run `sh install.sh`.
This creates a local virtual environment and downloads Python dependencies.
Start DeskPilot with `sh run.sh`, then continue at Step 6. Steps 3 to 5 are
the manual alternative. Keep this folder in place after installation.

""", guide, flags=re.S)
    guide = guide.replace("git python3 python3-venv python3-tk",
                          "python3 python3-venv python3-tk python3-dev build-essential portaudio19-dev")
    guide = guide.replace("git python3 python3-tkinter",
                          "python3 python3-tkinter python3-devel gcc portaudio-devel")
    guide = guide.replace("git python tk", "python tk base-devel portaudio")
    contents.update({"INSTALL_LINUX.md": guide.encode(), "install.sh": INSTALL.encode(),
                     "run.sh": RUN.encode()})
    for name, data in contents.items():
        if name.endswith(".py"):
            compile(data, name, "exec")
    with zipfile.ZipFile(target, "x") as z:
        for name, data in contents.items():
            entry = zipfile.ZipInfo.from_file(APP / "deskpilot.py", name)
            entry.create_system = 3
            entry.external_attr = (0o100755 if name.endswith(".sh") else 0o100644) << 16
            z.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    with zipfile.ZipFile(target) as z:
        if z.testzip() or {n: z.read(n) for n in z.namelist()} != contents:
            raise RuntimeError("Linux ZIP verification failed")
    print(f"Verified {len(contents)} files in {target}")
    verify_release.verify(version, require_both=False)


if __name__ == "__main__":
    build()
