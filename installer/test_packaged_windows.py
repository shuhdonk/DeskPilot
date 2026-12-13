"""Smoke-test the packaged Windows app twice in a throwaway offline profile."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
from contextlib import closing

def smoke():
    exe = Path(__file__).resolve().parent/"dist/DeskPilot/DeskPilot.exe"
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        stage=Path(folder)
        profile=stage/"DeskpilotWeb"
        profile.mkdir()
        prefs=dict(server_url="http://127.0.0.1:9/v1",model_name="offline",api_key="",
                   file_workspace=str(stage),tts_enabled=False,agent_autowake=False)
        (profile/"deskpilot_settings.json").write_text(json.dumps(prefs))
        chat=profile/"deskpilot_chats.json"
        fixture={"order":["c"],"chats":{"c":dict(title="Orbit",messages=[
            dict(role="user",content="A test game\n\n\n**details**\n\x60\x60\x60py\n    print('Orbit')\n\x60\x60\x60",ts="2026-12-13T10:02:30"),
            dict(role="user",content="Separate message",ts="2026-12-13T10:02:31"),
            dict(role="assistant",content="Keep this transcript")])}}
        raw=json.dumps(fixture)
        chat.write_text(raw)
        env=dict(os.environ,LOCALAPPDATA=str(stage),APPDATA=str(stage),
                 WEBVIEW2_USER_DATA_FOLDER=str(stage/"wv2"),HF_HOME=str(stage/"hf"))
        si=subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow=0
        for action in ("migrated","loaded"):
            subprocess.run([str(exe),"--autoexit","6"],cwd=stage,env=env,
                           startupinfo=si,check=True,timeout=55)
            assert (stage/"wv2").is_dir()
            assert (profile/"deskpilot_chats.json.before-sqlite").read_text()==raw
            mirror=json.loads(chat.read_text("utf8"))
            assert mirror["chats"]["c"]["messages"]==fixture["chats"]["c"]["messages"]
            with closing(sqlite3.connect(str(chat.with_suffix(".sqlite3")))) as db:
                assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
                assert db.execute("SELECT revision=mirror FROM state").fetchone()[0]
                content=dict(db.execute("SELECT id,body FROM conversations"))
                assert {k:json.loads(v) for k,v in content.items()}==mirror["chats"]
            log=(profile/"logs/desktop.log").read_text("utf8")
            assert "history."+action in log and "Keep this transcript" not in log
            print("PASS packaged Desktop",action,flush=True)

if __name__=="__main__":
    smoke()
