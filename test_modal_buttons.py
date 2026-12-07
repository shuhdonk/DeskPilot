# -*- coding: utf-8 -*-
r"""v1.2.90: every modal kind must render ITS OWN buttons.

The bug the owner found by asking "why is it coming back keep planning? There must be a bug?"

`showModal()` in web_ui.html decided the buttons with an if/else chain that tested the generic
`needsText` branch BEFORE `p.kind === "question"`. `needsText` is true for questions, so the
generic Cancel/OK pair always won and the option buttons were never created. Rendered proof from
Chromium before the fix:

    question  : {'labels': ['Cancel', 'OK']}          <- should be the options
    permission: {'labels': ['Deny', 'Allow', 'Always allow']}

Two consequences, both real:
  * `exit_plan_mode` could not be approved AT ALL. The dialog showed Cancel/OK, so the only way to
    answer was OK-on-an-empty-input, which is a non-approve answer, which the tool reported as
    "The user chose to keep planning" - attributing a decision the user never made. The owner was
    away, saw the same message three times, and correctly suspected a bug rather than their own
    clicks.
  * `ask_user_question` (A9) has shown Cancel/OK instead of its option buttons since it shipped.

⚠ The existing A9 tests never caught this because they assert the PYTHON side - the tool schema,
the answer plumbing, the NOT ANSWERED wording. Nothing ever looked at the buttons the user is
actually shown. A dialog feature is not tested until the rendered buttons are tested.
"""
import io
import pathlib
import re
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

fail = []
ok = 0


def check(name, cond, extra=""):
    global ok
    if cond:
        ok += 1
        print("PASS %s" % name)
    else:
        fail.append(name)
        print("FAIL %s%s" % (name, ("  <- " + str(extra)[:240]) if extra else ""))


UI = (HERE / "web_ui.html").read_text(encoding="utf-8", errors="replace")

print("=== 1. source: the question branch must precede the generic needsText branch ===")
i_q = UI.find('p.kind === "question"')
i_t = UI.find("else if (needsText)")
check("both branches exist", i_q > 0 and i_t > 0, (i_q, i_t))
check("question is tested BEFORE needsText (else needsText always wins)",
      0 < i_q < i_t, "question at %d, needsText at %d" % (i_q, i_t))
check("the question branch renders the options",
      re.search(r'\(p\.options \|\| \[\]\)\.forEach', UI) is not None)
check("and still offers a typed answer and an explicit Skip",
      "Send answer" in UI and "Skip" in UI)

print("\n=== 2. the SECOND bug: a typed approval was rejected by a sliced label ===")
# The owner's screenshot shows the dialog with "approved" typed into the input and only
# Cancel/OK offered. So the answer DID reach Python, and Python still said "keep planning":
#     startswith(PLAN_APPROVE_LABEL[:8].lower())   ->   startswith("approve ")
# That prefix carries a TRAILING SPACE, so "approved" cannot match it. Only the exact button
# label would, and those buttons were never rendered. Two stacked bugs, each hiding the other.
import deskpilot as app

check("plan_answer_is_approve exists", hasattr(app, "plan_answer_is_approve"))
check("plan_answer_is_no_answer exists", hasattr(app, "plan_answer_is_no_answer"))
check("the exact string the owner typed IS an approval now",
      app.plan_answer_is_approve("approved") is True)
check("the full button label is an approval", app.plan_answer_is_approve("Approve and execute"))
check("'approve' alone is an approval", app.plan_answer_is_approve("approve") is True)
check("plain affirmatives count", all(app.plan_answer_is_approve(x)
                                      for x in ("yes", "ok", "go", "proceed", "do it")))
check("'Keep planning' is NOT an approval",
      app.plan_answer_is_approve("Keep planning") is False)
check("nor is empty, None or a random answer",
      not any(app.plan_answer_is_approve(x) for x in ("", None, "maybe", "no")))

print("\n=== 2b. a non-answer is never reported as a decision ===")
check("None is a no-answer", app.plan_answer_is_no_answer(None) is True)
check("empty string is a no-answer", app.plan_answer_is_no_answer("") is True)
check("Skip is a no-answer", app.plan_answer_is_no_answer("Skip") is True)
check("a real choice is NOT a no-answer",
      not any(app.plan_answer_is_no_answer(x)
              for x in ("Keep planning", "approved", "no")))
DS = (HERE / "deskpilot.py").read_text(encoding="utf-8", errors="replace")
seg = DS[DS.find("ans = self._ask_user_question_dialog(q, [PLAN_APPROVE_LABEL"):][:1400]
check("exit_plan_mode checks no-answer BEFORE treating it as a choice",
      0 < seg.find("plan_answer_is_no_answer") < seg.find("plan_answer_is_approve"),
      seg[:300])
check("the sliced-prefix comparison is gone from the caller",
      "PLAN_APPROVE_LABEL[:8]" not in seg, seg[:300])

if not re.search(r"function showModal", UI):
    print("\nSKIP browser half - showModal not found")
    print("\n%s  %d passed, %d failed" % ("FAILURES" if fail else "MODAL BUTTONS OK", ok, len(fail)))
    sys.exit(1 if fail else 0)

import _browser as B

if not B.browser_available():
    print("\nSKIP browser half - no Chromium on this box")
    print("\n%s  %d passed, %d failed" % ("FAILURES" if fail else "MODAL BUTTONS OK", ok, len(fail)))
    sys.exit(1 if fail else 0)

PROBE = """
  function buttonsFor(p) {
    showModal(p);
    const row = document.getElementById('m-btns');
    const labels = Array.from(row.querySelectorAll('button')).map(b => b.textContent);
    const inp = document.getElementById('m-input');
    return {labels: labels, inputVisible: !inp.classList.contains('hidden')};
  }
  const question = buttonsFor({key: 'k1', title: 'DeskPilot is asking',
                               message: 'Approve this plan?', kind: 'question',
                               options: ['Approve and execute', 'Keep planning']});
  const noOpts = buttonsFor({key: 'k5', title: 't', message: 'm', kind: 'question',
                             options: []});
  const permission = buttonsFor({key: 'k2', title: 't', message: 'm', kind: 'permission'});
  const yesno = buttonsFor({key: 'k3', title: 't', message: 'm', kind: 'yesno'});
  const str = buttonsFor({key: 'k4', title: 't', message: 'm', kind: 'string'});
  const ync = buttonsFor({key: 'k6', title: 't', message: 'm', kind: 'yesnocancel'});
  return {question, noOpts, permission, yesno, str, ync};
"""
r = B.run_html(B.shell_doc(), PROBE)

print("\n=== 3. browser: a QUESTION shows its option buttons (the reported bug) ===")
q = (r.get("question") or {}).get("labels") or []
check("the option buttons are rendered", "Approve and execute" in q, r.get("question"))
check("both options appear, in order",
      q[:2] == ["Approve and execute", "Keep planning"], q)
check("a typed answer is still possible", "Send answer" in q, q)
check("and Skip is the explicit non-answer", "Skip" in q, q)
check("the input stays visible for questions",
      (r.get("question") or {}).get("inputVisible") is True, r.get("question"))
check("generic Cancel/OK are GONE from a question",
      "Cancel" not in q and "OK" not in q, q)

print("\n=== 4. browser: a question with no options still has a usable path ===")
n = (r.get("noOpts") or {}).get("labels") or []
check("Send answer and Skip remain", "Send answer" in n and "Skip" in n, n)

print("\n=== 5. browser: every OTHER kind is unchanged (the reorder must not regress them) ===")
p = (r.get("permission") or {}).get("labels") or []
check("permission still Deny / Allow / Always allow",
      p == ["Deny", "Allow", "Always allow"], p)
check("permission hides the input",
      (r.get("permission") or {}).get("inputVisible") is False, r.get("permission"))
y = (r.get("yesno") or {}).get("labels") or []
check("yesno still No / Yes", y == ["No", "Yes"], y)
s = (r.get("str") or {}).get("labels") or []
check("string still Cancel / OK with the input visible",
      s == ["Cancel", "OK"] and (r.get("str") or {}).get("inputVisible") is True, r.get("str"))
c = (r.get("ync") or {}).get("labels") or []
check("yesnocancel still Cancel / No / Yes", c == ["Cancel", "No", "Yes"], c)

print("\n=== 6. browser: clicking an option answers with that option's label ===")
r2 = B.run_html(B.shell_doc(), """
  const seen = [];
  window.pywebview = {api: {dialog_answer: (k, v) => { seen.push([k, v]); return {}; }}};
  showModal({key: 'kk', title: 't', message: 'Approve this plan?', kind: 'question',
             options: ['Approve and execute', 'Keep planning']});
  const btn = Array.from(document.querySelectorAll('#m-btns button'))
                   .find(b => b.textContent === 'Approve and execute');
  if (btn) btn.click();
  return {seen: seen, found: !!btn};
""")
check("the Approve button exists to be clicked", r2.get("found") is True, r2)
check("clicking it answers with its own label, not `true`",
      r2.get("seen") == [["kk", "Approve and execute"]], r2)

print("\n%s  %d passed, %d failed" % ("FAILURES" if fail else "MODAL BUTTONS OK", ok, len(fail)))
for n_ in fail:
    print("  - %s" % n_)
sys.exit(1 if fail else 0)
