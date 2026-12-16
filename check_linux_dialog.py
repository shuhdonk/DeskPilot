"""Optional local Linux smoke test. Uses only the two Qt dialogs it starts."""
import os
import subprocess
import sys
import time
from types import SimpleNamespace

def fixture(kind):
    from PyQt6.QtWidgets import QApplication, QMessageBox
    from PyQt6.QtCore import QTimer
    app = QApplication([])
    box = QMessageBox()
    box.setWindowTitle("DeskPilot test")
    box.setText("File not found." if kind == "error" else "Overwrite existing file?")
    box.setIcon(QMessageBox.Icon.Critical if kind=="error" else QMessageBox.Icon.Question)
    buttons = QMessageBox.StandardButton
    box.setStandardButtons(buttons.Ok if kind=="error" else buttons.Yes | buttons.No)
    QTimer.singleShot(18000, lambda: box.done(0))
    return 0 if box.exec()==buttons.Ok.value else 2


def check():
    import linux_dialog as linux
    import dialog_watch as dw
    print(linux.session(), linux.diagnostic()["message"], flush=True)
    print("Leave the two test dialogs alone. No files will be changed.", flush=True)
    host = SimpleNamespace(settings={"dialog_watch":{"mode":"Automatic","delay":3,"notify":False}})
    for kind in ("error","question"):
        proc = subprocess.Popen([sys.executable, __file__, kind],start_new_session=True,
                                env=dict(os.environ,QT_LINUX_ACCESSIBILITY_ALWAYS_ON="1"))
        watch = dw.start(host,proc,None,"test","Test",linux.cpu)
        try:
            if not watch:
                raise RuntimeError("Could not verify ownership of test dialog.")
            deadline=time.monotonic()+20
            while time.monotonic()<deadline and proc.poll() is None:
                if kind=="question" and watch.can_park() and not watch.attempts:
                    print("PASS decision detected and left untouched.")
                    break
                time.sleep(.25)
            else:
                if kind!="error" or proc.poll()!=0 or watch.attempts!=1:
                    print(watch.report())
                    print("Test incomplete. Check AT-SPI and Qt accessibility support.")
                    return 1
                print("PASS recognized error acknowledged.")
        finally:
            if watch:
                watch.close()
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
    return 0


if __name__=="__main__":
    if not sys.platform.startswith("linux"):
        sys.exit("Run this test in a Linux desktop session.")
    sys.exit(fixture(sys.argv[1]) if len(sys.argv)>1 else check())
