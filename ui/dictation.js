/* Dictation: the line above the message box while the app listens, or why it cannot. The app has the state (S.dictation). */
const dictationShow = (() => {
  const make = (tag, props, ...inside) => { const e = Object.assign(document.createElement(tag), props); e.append(...inside); return e; };
  const words = make("span", {className: "keep-text"});
  const button = make("button", {type: "button", className: "p-btn", onclick: () => call("mic", ["loading", "listening", "silent"].includes(S.dictation?.state) ? "stop" : "close")});
  const bar = make("div", {className: "keep-bar", id: "dictationBar", hidden: true}, make("div", {className: "keep-words"}, words), button);
  bar.setAttribute("role", "status");
  document.querySelector(".composer-inner").prepend(bar);
  const says = {
    loading: "Getting dictation ready. The first time, it downloads the speech model, which can take a while.",
    listening: "Your words appear after each pause.",
    silent: "No sound from the microphone right now. If you’re speaking, check that it isn’t muted.",
    writing: "Writing your last words…"
  };
  return function show() {
    const d = S.dictation, bad = d?.error || "";
    bar.hidden = !d;
    bar.classList.toggle("bad", !!bad);
    if (!d) return;
    const there = d.chat && d.chat !== S.current ? (S.chats || []).find(c => c.id === d.chat)?.title || "another chat" : "";
    const text = bad ? "Dictation does not work: " + bad
      : (d.state === "listening" ? "Listening (" + d.engine + "). " : "") + says[d.state] + (there ? " They go to “" + there + "”." : "") + (d.engine === "Google" ? " Google turns your speech into text, because the speech model is missing." : "");
    if (words.textContent !== text) words.textContent = text;
    button.textContent = bad || d.state === "writing" ? "Close" : "Stop";
    button.title = bad ? "Hide this" : "Turn dictation off";
  };
})();
