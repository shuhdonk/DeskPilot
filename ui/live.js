/* The line above the message box: who is working, on what and for how long. S.live comes from the workers themselves, one row
   each, so a notice about something else cannot take its place. */
const LIVE_SILENT = 180, LIVE_LONG = 300;     /* seconds: from then on a model's reply is called unusually long */
function liveTime(s) {
  if (s == null) return "";
  if (s < 1) return "<1s";
  const n = Math.floor(s);
  return n < 60 ? n + "s" : Math.floor(n / 60) + "m " + n % 60 + "s";
}
function liveDoing(r, running) {
  const [what, tool] = r.doing.split(" "), main = r.kind === "chat", command = tool === "run_shell" || tool === "run_background";
  if (what === "run" && main && running) return running;
  if (tool === "compact") return "Compacting this chat";
  if (tool === "handoff") return "Writing handoff notes";
  if (what === "run") {
    const words = command ? "running a command" : "using " + tool;
    return main ? words[0].toUpperCase() + words.slice(1) : r.who + " is " + words;
  }
  if (what === "tool") {
    const thing = {write_local_file: "a file", edit_local_file: "an edit", submit_review: "its report"}[tool];
    return r.who + " is writing " + (command ? "a command" : thing || "a request (" + tool + ")");
  }
  if (what === "thinking" || what === "writing") return r.who + " is " + what;
  return main ? "Waiting for " + r.who : r.who + " is waiting for its model";
}
/* What the line says in this state of the app, or null for no line. `now` is in seconds, like the rows' times. `running` is
   how the chat itself names the tool that runs now, such as "Running npm test…". `commands` still run in the background, and
   nobody else is at work. */
function liveLine(s, now, running, commands = 0) {
  const rows = (s.live || []).filter(r => r.chat === s.current), main = rows.find(r => r.kind === "chat");
  const chat = (s.chats || []).find(c => c.id === s.current), busy = !!s.busy && (chat?.running ?? true);
  const line = (text, more = [], slow = false) =>
    ({text, more: more.filter(Boolean).join(" \u00b7 "), slow, still: !busy && !rows.length});
  if (busy && chat?.pending) return line("Waiting for your answer");
  const left = commands ? commands + " background command" + (commands === 1 ? "" : "s") + " still running" : "";
  if (s.stopped && !busy) {
    return line(s.keep ? "Stopped" : "Stopped. Send a message to continue.",
      [rows.length === 1 ? rows[0].who + " is still working" : rows.length ? rows.length + " still working" : left]);
  }
  const r = main || (!busy && rows[0]);
  if (!r) return busy ? line(s.stopped ? "Stopping\u2026" : running || "Working\u2026") : left ? line("Finished", [left]) : null;
  const age = now - r.since, silent = now - r.heard, slow = !r.doing.startsWith("run ") && (silent >= LIVE_SILENT || age >= LIVE_LONG);
  return line(s.stopped && main ? "Stopping\u2026" : liveDoing(r, running), [
    r.about, liveTime(age), r.chars ? r.chars.toLocaleString("en-US") + " characters" : "", r.note,
    slow && "Unusually long." + (silent >= LIVE_SILENT ? " Nothing readable for " + liveTime(silent) + "." : "")
      + (main ? " Press Stop if it looks stuck" : ""),
    rows.length > 1 ? rows.length - 1 + " more at work" : ""], slow);
}
