"""Build the Linux source installer from the same app tree as the Windows setup."""
import re
import zipfile
from pathlib import Path


HERE = Path(__file__).resolve().parent
APP = HERE.parent / "app"
if not APP.is_dir():
    APP = HERE.parent
FILES = ("model_call.py", "connection.py", "loops.py", "turns.py", "keep_going.py", "read_aloud.py", "dictation.py", "review_series.py", "stay_awake.py", "reviewer.py", "claude_code.py", "command_schedule.py", "lead_acceptance.py", "adversarial.py", "release_gate.py", "cache_probe.py", "usage_meter.py", "deskpilot.py", "chatgpt_plan.py", "conversation_store.py", "desktop_runtime.py", "main_geometry.py", "workspace.py", "productivity.py", "chat_transfer.py", "temp_files.py", "project_folder.py", "one_window.py", "deskpilot.png", "window_layout.py", "game_studio.py", "workflows.py", "workflow_ai.py", "model_lab.py", "project_hub.py", "memory_hub.py", "dialog_watch.py", "linux_dialog.py", "check_linux_dialog.py", "recovery.py", "development.py", "development.html", "web_main.py", "web_shim.py", "web_dialogs.py", "web_ui.html", "ui/edit_menu.js", "ui/select_menu.js",
         "transcript_html.py", "transcript_buffer.py", "requirements.txt",
         "next/settings_schema.py", "next/settings_window.py", "next/settings_ui.html")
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
    contents.update({"INSTALL_LINUX.md": (APP / "INSTALL_LINUX.md").read_bytes(), "run.sh": RUN.encode(),
                     "install.sh": (HERE / "install-linux.sh").read_bytes()})
    if b"\r" in contents["install.sh"]:
        raise ValueError("install-linux.sh needs Unix line ends")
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
