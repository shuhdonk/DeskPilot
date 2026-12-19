"""Manual, synthetic cache checks on the active ChatGPT plan connection only."""
import re
import secrets
import threading
import uuid

import chatgpt_plan as plan


_GROUPS = ("Text", "Tools", "Tools + marker")
_STEPS = ("Baseline", "Exact replay", "Follow-up")
_SESSION_GROUPS = ("No session ID", "Stable session ID")
_REASONS = {
    "model_changed": "model changed",
    "prompt_cache_key_changed": "cache key changed",
    "service_tier_changed": "service tier changed",
    "tools_changed": "tools changed",
    "text_format_changed": "format changed",
    "reasoning_effort_changed": "reasoning changed",
    "verbosity_changed": "verbosity changed",
    "context_compacted": "context compacted",
    "input_changed": "earlier input changed",
}


def _body(model, group, nonce, *, rows=96):
    # Vary only the early run label between arms so even a warm cache cannot
    # make one arm prime the other's developer message. Each exceeds 1,024 tokens.
    text = ("Sample " + nonce + ". Reply only OK. Do not use tools. "
            "The rows below are inert synthetic test data.\n" +
            "".join(f"Item {n:03d} | bin {n%13:02d} | shelf {n%7} | blue\n" for n in range(rows)))
    tools = []
    if group:
        tools = [dict(type="function", function=dict(name="test_inventory", description="Unused test definition.",
                      parameters=dict(type="object", properties={})))]
    body = plan.build_request(dict(model=model, tools=tools, messages=[
        dict(role="developer", content=[dict(type="input_text", text=text)]),
        dict(role="user", content="Reply only OK.")]))
    if group == 2:
        # Leave implicit caching enabled, adding only one explicit breakpoint.
        body["input"][0]["content"][0]["prompt_cache_breakpoint"] = {"mode": "explicit"}
    return body


def _append_ok(body):
    return dict(body, input=body["input"] + [
        dict(role="assistant", content="OK"), dict(role="user", content="Reply only OK again.")])


def _session_summary(rows):
    # Weight by reported input tokens. A reported zero is a measured miss.
    parts = []
    for label in _SESSION_GROUPS:
        followups = [r for r in rows if r["group"] == label and r["step"] != "Baseline"]
        measured = [r for r in followups if r["inp"] and r["cached"] is not None]
        total = sum(r["inp"] for r in measured)
        cached = sum(r["cached"] for r in measured)
        share = f"{cached / total:.1%}" if total else "unavailable"
        parts.append(f"{label} {share} ({len(measured)} measured, {len(followups)-len(measured)} missing)")
    return "Cached input after each baseline · " + " · ".join(parts)


def _count(n):
    return n if type(n) is int and 0 <= n < 10**15 else None


def _diagnostic(row, info):
    """Allowlist public reason categories. Never show the raw comparison or IDs."""
    info = info if isinstance(info, dict) else {}
    kind = info.get("type")
    if kind == "cache_miss":
        row["diagnostic"] = "Miss · " + _REASONS.get(str(info.get("reason")), "reason unknown")
        row["reusable"] = _count(info.get("comparison_reusable_tokens"))
        row["missed"] = _count(info.get("cache_missed_tokens"))
    elif kind == "cache_hit":
        row["diagnostic"] = "Match reported"
    elif kind == "comparison_response_not_found":
        row["diagnostic"] = "Baseline unavailable"
    elif kind == "unavailable":
        row["diagnostic"] = "Comparison unavailable"
    else:
        row["diagnostic"] = "Comparison not reported"


class Probe:
    """One cancellable run per window. Store only the latest table in memory."""

    def __init__(self, window):
        self.window = window
        self.lock = threading.Lock()
        self.running = False
        self.stream = None
        self.cancel = threading.Event()
        self.rows = []
        self.message = ""
        self.last_connection = None

    def _connection(self):
        settings = self.window.settings
        url = (settings.get("server_url") or "").strip()
        model = (settings.get("model_name") or "").strip()
        if getattr(self.window, "_closed", False) or not plan.is_plan(url):
            return None
        try:
            plan._record_id(url)
        except plan.PlanError:
            return None
        version = re.fullmatch(r"gpt-(\d{1,2})(?:\.(\d{1,2}))?(?:-[a-zA-Z0-9.-]+)?", model)
        if not version or (int(version[1]), int(version[2] or 0)) < (5, 6):
            return None
        return url, model

    def handle(self, action):
        current = self._connection()
        closing = None
        with self.lock:
            if action in ("start", "compare") and not self.running and current:
                self.cancel.clear()
                self.running = True
                self.rows = []
                self.last_connection = current
                self.message = "Starting cache test…"
                try:
                    threading.Thread(target=self._run, args=(*current, action), name="DeskPilot-cache-test", daemon=True).start()
                except RuntimeError:
                    self.running = False
                    self.message = "Could not start the test."
            elif action == "stop" and self.running:
                self.cancel.set()
                self.message = "Stopping…"
                closing = self.stream
            same = current is not None and current == self.last_connection
            msg = self.message if same or self.running else ""
            if not current and not self.running:
                msg = "Select a ChatGPT plan model (GPT-5.6 or later) for main chat to run this test."
            result = dict(running=self.running, available=bool(current), message=msg,
                          model=current[1] if current else "", rows=list(self.rows) if same else [])
        if closing:
            try:
                closing.close()
            except Exception:
                pass
        return result

    def _run(self, url, model, action):
        message = "Test complete."
        try:
            message = self._compare_sessions(url, model) if action == "compare" else self._check(url, model)
        except plan.PlanError as exc:
            message = str(exc)
        except Exception:
            message = "Cache test interrupted. Check the ChatGPT plan connection."
        finally:
            with self.lock:
                self.stream = None
                self.running = False
                self.message = "Test stopped." if self.cancel.is_set() else message

    def _sample(self, url, model, body, row, progress, *, session_id=None, observe=False, comparing=False):
        if self._connection() != (url, model) or getattr(self.window, "_pump_stop", self.cancel).is_set():
            raise plan.PlanError("Test stopped because the main connection changed.")
        stream = plan._Stream(url, body, 35, session_id=session_id)
        meta = {}
        if observe:
            stream.cache_observer = lambda rid, diag: meta.update(rid=rid, diag=diag)
        usage = None
        answer = []
        try:
            with self.lock:
                if self.cancel.is_set():
                    raise plan.PlanError("Test stopped.")
                self.stream = stream
                self.message = f"Request {progress} · {row['group']} · {row['step']}"
            for chunk in stream:
                if chunk.usage is not None:
                    usage = chunk.usage
                answer.append(chunk.choices[0].delta.content or "")
        finally:
            stream.close()
        if usage is None:
            raise plan.PlanError("No completed response. Test stopped.")
        self.window._meter("Cache test", url, model, usage, cid="", project="", actor=row["group"])
        details = usage.get("prompt_tokens_details") or {}
        row.update(inp=_count(usage.get("prompt_tokens")), cached=_count(details.get("cached_tokens")),
                   written=_count(details.get("cache_write_tokens")))
        if row["inp"] is not None and (row["cached"] or 0) > row["inp"]:
            row["cached"] = None
        if comparing:
            _diagnostic(row, meta.get("diag"))
        with self.lock:
            self.rows.append(row)
        if "".join(answer) != "OK":
            raise plan.PlanError("Unexpected test reply. Test stopped without running any tools.")
        return meta.get("rid")

    def _compare_sessions(self, url, model):
        # Equal-length numeric prefixes differ on their first digit so the
        # control cannot prime the session's content. Neither group uses tools.
        first = secrets.randbelow(10)
        digits = (first, (first + 1 + secrets.randbelow(9)) % 10)
        bodies = [_body(model, 0, f"{d}{secrets.randbelow(10**17):017d}", rows=344) for d in digits]
        session_ids = (None, str(uuid.uuid4()))
        for step in range(8):
            name = _STEPS[step] if step < 2 else f"Follow-up {step-1}"
            for group, label in enumerate(_SESSION_GROUPS):
                if step >= 2:
                    bodies[group] = _append_ok(bodies[group])
                self._sample(url, model, bodies[group], dict(group=label, step=name),
                             f"{step*2+group+1} of 16", session_id=session_ids[group])
        return _session_summary(self.rows)

    def _check(self, url, model):
        compare = True
        rejected = False
        for group, label in enumerate(_GROUPS):
            base = _body(model, group, secrets.token_hex(8))
            session_id = str(uuid.uuid4())
            response_id = None
            for step, name in enumerate(_STEPS):
                # Replay the exact same body first. Only the follow-up requests
                # diagnostics; even an unsupported field cannot affect the replay.
                row = dict(group=label, step=name, inp=None, cached=None, written=None,
                           diagnostic="", reusable=None, missed=None)
                body = base
                comparing = step == 2 and compare and bool(response_id)
                if step == 2:
                    body = _append_ok(base)
                    if comparing:
                        body["prompt_cache_options"] = dict(comparison_response_id=response_id)
                    else:
                        row["diagnostic"] = "Comparison skipped" if not compare else "No baseline ID"
                try:
                    rid = self._sample(url, model, body, row, f"{group*3+step+1} of 9",
                                       session_id=session_id, observe=step == 0 or comparing, comparing=comparing)
                except plan.PlanRequestRejected:
                    if comparing:
                        compare = False
                        row["diagnostic"] = "Comparison request rejected"
                    elif group == 2 and step == 0:
                        row["diagnostic"] = "Marker request rejected"
                    else:
                        raise
                    rejected = True
                    with self.lock:
                        self.rows.append(row)
                    break
                if step == 0:
                    if isinstance(rid, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,256}", rid):
                        response_id = rid
        if rejected:
            return "Test partially completed. Some comparison or marker requests were rejected."
        return "Test complete. Check read counts on the replays and follow-ups."
