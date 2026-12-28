/* Keep going: the switch, the small window that asks for the time, and the line above the message box. The app has the rule and
   the state (S.keep). The page only shows it, and counts the minutes. */
const KEEP_WAITS = {answer: "waiting for your answer", review: "being reviewed", team: "agents are working", command: "waiting for a command",
  notes: "writing handoff notes", old: "waiting for the old chat to finish", typing: "waits while you type"};
function keepTime(s) {
  const m = Math.floor(Math.max(0, s) / 60), h = Math.floor(m / 60);
  return h ? h + " h" + (m % 60 ? " " + m % 60 + " min" : "") : m ? m + " min" : "less than a minute";
}
/* What the line says, or null for no line. `now` is in seconds. */
function keepLine(k, now) {
  if (!k) return null;
  const asks = k.asks.length, on = k.state === "on";
  const counts = [k.done + " done", asks && asks + (asks === 1 ? " question" : " questions") + " for you"];
  if (!on) return {text: "Keep going is paused: " + k.why, more: counts.filter(Boolean).join(" \u00b7 ")};
  const worked = k.spent + now - k.since, left = k.hours * 3600 - worked;
  const stage = k.waits === "server" ? "the last request failed, next try " + (k.retry - now > 60
    ? "in " + keepTime(k.retry - now) : "soon") : KEEP_WAITS[k.waits] || "";
  return {text: ["Keep going", !k.hours ? keepTime(worked) : left > 0 ? keepTime(left) + " left" : "time is up, finishing",
      k.look ? "checking what is still missing" : k.step].filter(Boolean).join(" \u00b7 "),
    more: [stage, k.waits === "server" && k.error, ...counts, k.awake].filter(Boolean).join(" \u00b7 ")};
}
const keepUI = (() => {
  const make = (tag, props, ...inside) => { const e = Object.assign(document.createElement(tag), props); e.append(...inside); return e; };
  const words = make("span", {className: "keep-text"}), more = make("span", {className: "keep-more"});
  const button = (textContent, title, what) => make("button", {type: "button", className: "p-btn", textContent, title,
    onclick: () => { chat = S.current; run(what()); }});
  const more1 = button("+1 hour", "Work one hour longer", () => "more");
  const off = button("Turn off", "An ordinary chat again", () => "off");
  const toggle = button("", "", () => S.keep?.state === "on" ? "pause" : "go_on");
  const bar = make("div", {className: "keep-bar", id: "keepBar", hidden: true}, make("div", {className: "keep-words"}, words, more), more1, off, toggle);
  bar.setAttribute("role", "status");
  document.querySelector(".composer-inner").prepend(bar);

  const hours = make("select", {id: "keepHours"}, ...[[.5, "30 minutes"], [1, "1 hour"], [2, "2 hours"], [4, "4 hours"], [8, "8 hours"], [12, "12 hours"], [24, "24 hours"]].map(([value, textContent]) => make("option", {value, textContent})));
  const notes = make("div", {id: "keepNotes"}), said = make("div", {id: "keepSaid"});
  said.setAttribute("role", "status");
  const cancel = make("button", {type: "button", id: "keepCancel", textContent: "Cancel"});
  const start = make("button", {type: "button", id: "keepStart", className: "primary", textContent: "Start"});
  const dlg = make("dialog", {id: "keepDialog", className: "hub"},
    make("header", {}, make("strong", {className: "grow", textContent: "Keep going"})),
    make("section", {},
      make("p", {textContent: "The model works on this project by itself until it is finished or the time is over. It decides what to do next, and its work is reviewed as usual. If something should come first, say so in the chat before you start."}),
      make("label", {htmlFor: "keepHours", textContent: "Work for"}), hours, notes, said),
    make("footer", {}, make("span", {className: "grow"}), cancel, start));
  dlg.setAttribute("aria-label", "Keep going");
  document.body.append(dlg);
  dlg.onkeydown = e => e.stopPropagation();
  cancel.onclick = () => dlg.close();

  let chat = "", timer = null;
  const run = (what, ...a) => call("keep_going", what, chat, ...a).then(r => {
    if (r && !r.error) return r;
    said.textContent = r?.error || "DeskPilot did not answer. Try again.";
  });
  async function open() {
    chat = S.current || "";
    const r = await call("keep_going", "form", chat);
    if (!r || r.error) return;                    // call() has said why
    hours.value = String(r.hours);
    if (hours.selectedIndex < 0) hours.value = "4";
    notes.replaceChildren(...r.notes.map(textContent => make("p", {textContent})));
    said.textContent = "";
    if (!dlg.open) dlg.showModal();
    hours.focus();
  }
  start.onclick = async () => {
    start.disabled = true;
    const r = await run("start", Number(hours.value));
    start.disabled = false;
    if (r) dlg.close();
  };
  $("keepBox").onchange = e => {
    const on = e.target.checked;
    e.target.checked = S.keep?.state === "on";
    if (!on || S.keep) toggle.onclick(); else open();
  };

  function line() {
    const l = keepLine(S.keep, Date.now() / 1000);
    bar.hidden = !l;
    if (l && words.textContent !== l.text) words.textContent = l.text;
    if (l && more.textContent !== l.more) more.textContent = l.more;
  }
  return function show() {
    const on = S.keep?.state === "on";
    $("keepBox").checked = on;
    $("keepWrap").classList.toggle("on", on);
    toggle.textContent = on ? "Pause" : "Go on";
    toggle.title = on ? "What runs now may finish. Nothing new starts after it" : "Work on";
    more1.hidden = !on || !S.keep.hours;
    off.hidden = on;
    line();
    clearInterval(timer);
    timer = on ? setInterval(line, 5000) : null;
  };
})();
