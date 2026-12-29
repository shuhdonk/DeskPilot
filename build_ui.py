"""Assemble the desktop shell in script order, without a runtime web server."""
from pathlib import Path
import sys

PARTS = ("shell.html", "desktop.js", "projects.js", "memory.js", "transcript.js", "live.js", "activity.js", "keep.js", "aloud.js", "dictation.js", "inspector.js",
         "bridge.js", "composer.js", "model_lab.js", "workflows.js", "workspace.js",
         "productivity.js", "about.js", "usage.js", "cache_test.js", "boot.js", "edit_menu.js", "select_menu.js", "end.html")


def assemble(check=False):
    folder = Path(__file__).resolve().parent
    output = folder / "web_ui.html"
    html = "".join((folder/"ui"/p).read_text("utf8") for p in PARTS)
    if output.exists() and output.read_text("utf8") == html:
        return
    if check:
        raise ValueError("Desktop bundle is stale. Run python app/build_ui.py")
    temp = output.with_suffix(".html.new")
    temp.write_bytes(html.encode("utf8"))
    temp.replace(output)


if __name__=="__main__":
    assemble("--check" in sys.argv)
