/* Read aloud: the line above the message box while a reply is read, or why it cannot be read. The app has the state (S.aloud). */
const aloudShow = (() => {
  const make = (tag, props, ...inside) => { const e = Object.assign(document.createElement(tag), props); e.append(...inside); return e; };
  const words = make("span", {className: "keep-text"});
  const button = (textContent, title, what) => make("button", {type: "button", className: "p-btn", textContent, title, onclick: () => call("aloud", what)});
  const skip = button("Skip", "Go on with the next reply", "skip"), stop = button("", "", "stop");
  const speed = make("select", {id: "aloudSpeed", title: "Reading speed"},
    ...[.75, 1, 1.25, 1.5, 1.75, 2].map(x => make("option", {value: String(x), textContent: x + "\u00d7"})));
  speed.setAttribute("aria-label", "Reading speed");
  speed.onchange = () => call("aloud", "speed", Number(speed.value));
  const bar = make("div", {className: "keep-bar", id: "aloudBar", hidden: true}, make("div", {className: "keep-words"}, words), speed, skip, stop);
  bar.setAttribute("role", "status");
  document.querySelector(".composer-inner").prepend(bar);
  return function show() {
    const a = S.aloud, bad = a?.error || "";
    bar.hidden = !a;
    bar.classList.toggle("bad", !!bad);
    if (!a) return;
    const text = bad ? "Read aloud does not work: " + bad : "Reading aloud" + (a.waiting ? " \u00b7 " + a.waiting + " more waiting" : "");
    if (words.textContent !== text) words.textContent = text;
    speed.hidden = !!bad;
    if (speed.value !== String(a.speed)) speed.value = String(a.speed);
    skip.hidden = !!bad || !a.waiting;
    stop.textContent = bad ? "Close" : "Stop";
    stop.title = bad ? "Hide this" : "Stop reading. The next new reply is read again";
  };
})();
