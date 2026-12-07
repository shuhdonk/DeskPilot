"""v1.2.147, from the owner's first run of the agent team:

1. The page fits the window when the top bar's pills wrap onto a second line (the controls row and
   "Revert turn" were cut off the bottom until the window was widened).
2. An agent card with a review badge and a folder link stays inside the inspector panel.
3. Compiled Python files, pytest's cache and a stray DeskPilot chat/settings file in an agent's copy
   are not its work: not listed, not applied. A file the project already had still counts.
"""
import io
import json
import pathlib
import shutil
import sys
import tempfile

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
        print("FAIL %s %s" % (name, str(extra)[:500]))


import deskpilot as app                                          # noqa: E402
import _browser as BRW                                           # noqa: E402

print("=== 1. what counts as an agent's work ===")
tmp = pathlib.Path(tempfile.mkdtemp(prefix="fit_"))
real, ws = tmp / "real", tmp / "ws"
for root in (real, ws):
    root.mkdir()
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    (root / "kept.pyc").write_bytes(b"the project's own")
app._agent_write_source(ws, {"kind": "profile", "source": str(real)})
app._agent_write_manifest(ws, "profile")
(ws / "a.py").write_text("x = 2\n", encoding="utf-8")
(ws / "kept.pyc").write_bytes(b"changed on purpose")
(ws / "proof.py").write_text("print(5)\n", encoding="utf-8")
for rel in ("__pycache__/a.cpython-312.pyc", "next/__pycache__/b.pyc", "loose.pyc",
            ".pytest_cache/v/x", "deskpilot_chats.json", "deskpilot_settings.json",
            "sub/deskpilot_chats.json"):
    p = ws / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"{}")
WANT = ["a.py", "kept.pyc", "proof.py", "sub/deskpilot_chats.json"]
plan = app.agent_apply_plan(str(ws))
check("*** apply takes the real work only ***",
      sorted(r for r, _k, _p in plan["writes"]) == WANT, plan)
plan2 = app.agent_apply_plan(str(ws), ["deskpilot_chats.json"])
check("naming a leftover does not apply it", not plan2["writes"] and plan2["refused"], plan2)
diff = app.agent_workspace_diff(str(ws))
text = json.dumps(diff, default=str)
check("*** the change list shows no leftovers either ***",
      "proof.py" in text and "__pycache__" not in text and "loose.pyc" not in text and
      ".pytest_cache" not in text and "deskpilot_settings.json" not in text, text)
shutil.rmtree(tmp, ignore_errors=True)

print("=== 2. the page fits the window ===")
if not BRW.browser_available():
    print("*** SKIP: no chromium - the layout checks are UNVERIFIED. ***")
else:
    ROWS = [{"id": "u1", "task": "Create a file", "state": "idle", "steps": 3, "calls": 4,
             "chars": 3700, "dur": 16.2, "ts": 1, "preview": "done", "name": "Stretchy",
             "agent": "ag4", "team": 1, "live": 0, "need": 0, "tasks": 1,
             "spend": "24.0k in / 949 out \u00b7 $0.0010", "model": "deepseek/deepseek-v4.1-flash-1017",
             "workspace": "C:\\W\\Agents\\Stretchy", "folder": "Stretchy", "review": "12 findings \u00b7 1 of 2 reviewed", "pending": 3,
             "title": "Create a file", "role": "a long role text that has to be cut short somewhere"}]
    out = BRW.run_html(BRW.shell_doc(chrome={"panel_agents": ROWS, "panel_open": True,
                                             "panel_width": 320}), r"""
      return (async () => {
        const sleep = (ms) => new Promise(r => setTimeout(r, ms));
        await sleep(400);
        openPanelTab("agents"); await sleep(400);
        const H = window.innerHeight, bar = document.querySelector(".topbar");
        const low = () => ["shell", "controls", "sidebar", "panel-foot"].map((c) => {
          const e = document.querySelector("." + c);
          return e ? Math.round(e.getBoundingClientRect().bottom) : -1; });
        const out = {H: H, bar1: bar.offsetHeight, low1: low()};
        const m = document.querySelector(".metrics");
        m.style.maxWidth = "420px";
        for (let i = 0; i < 6; i++) {
          const p = document.createElement("span");
          p.className = "pill"; p.textContent = "a long status pill " + i; m.appendChild(p);
        }
        await sleep(150);
        out.bar2 = bar.offsetHeight; out.low2 = low();
        document.querySelector(".afinh").click(); await sleep(50);
        const bad = (q) => { const c = document.querySelector(".acard"), R = c.getBoundingClientRect().right;
          return [...c.querySelectorAll(q)].filter(e => e.getBoundingClientRect().right > R).map(e => e.className); };
        out.closed = bad(".ahd > *, .aft > *");
        out.foot = document.querySelectorAll(".acard .aft > *").length;
        document.querySelector(".acard").click(); await sleep(300);
        const card = document.querySelector(".acard"), R = card.getBoundingClientRect().right;
        out.over = [...card.querySelectorAll(".asub > span")]
          .filter(e => e.getBoundingClientRect().right > R).map(e => e.className || "stats");
        out.statsShare = card.querySelector('.asub > span').offsetWidth / card.querySelector('.asub').offsetWidth;
        out.parts = card.querySelectorAll(".asub > span").length;
        return out;
      })();
    """, window="1200,800")
    out = out if isinstance(out, dict) else {"raw": out}
    H = out.get("H", 0)
    check("one-line top bar: the page ends at the window's bottom",
          out.get("low1") and out["low1"][0] == H and max(out["low1"]) <= H, out)
    check("(setup) the top bar grew", out.get("bar2", 0) > out.get("bar1", 0) + 15, out)
    check("*** wrapped top bar: nothing is cut off the bottom ***",
          out.get("low2") and out["low2"][0] == H and 0 < out["low2"][1] <= H and
          max(out["low2"]) <= H, out)
    check("*** an agent card keeps its badges inside, and its stats are not squeezed ***",
          out.get("parts") == 2 and out.get("foot") == 4 and out.get("closed") == [] and out.get("over") == [] and
          out.get("statsShare", 0) > 0.95, out)

print("\n%d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
