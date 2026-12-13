/* ═════════════════ RIGHT-CLICK MENU ════════════════════════════════════════
   pywebview suppresses the browser context menu BY DESIGN (maintainer: "to hide
   browser UI attributes"), which is why right-click did nothing anywhere in the
   app. Enabling WebView2's AreDefaultContextMenusEnabled would instead expose
   Save as / View source / Print / Open link in new tab - wrong for an app - so
   this is a small in-page menu offering only what makes sense per target.

   Styles are set here rather than in the stylesheet so the whole feature is one
   self-contained block: nothing else in the file has to change for it to work.
*/
(function () {
  const MENU_ID = "ctxm";
  const css = document.createElement("style");
  css.textContent =
    "#" + MENU_ID + "{position:fixed;z-index:2147483647;min-width:150px;padding:4px;" +
    "background:var(--surface3,var(--bg-input,#272d37));border:1px solid var(--border,#495260);border-radius:8px;" +
    "box-shadow:0 8px 22px rgba(0,0,0,.45);display:flex;flex-direction:column}" +
    "#" + MENU_ID + " button{background:transparent;border:0;color:var(--text,#eef2fa);" +
    "cursor:pointer;text-align:left;font-family:inherit;" +
    "font-size:calc(var(--fs,15px) * 11.5 / 13);padding:5px 10px;border-radius:5px}" +
    "#" + MENU_ID + " button:hover{background:var(--surface2,#394357);color:var(--accent,#90bcff)}" +
    "#" + MENU_ID + " button:disabled{color:var(--dim,#8893a6);cursor:default;" +
    "background:transparent}" +
    "#" + MENU_ID + ".hidden{display:none}";
  document.head.appendChild(css);

  const menu = document.createElement("div");
  menu.id = MENU_ID;
  menu.className = "hidden";
  document.body.appendChild(menu);

  function hideMenu() {
    menu.classList.add("hidden");
    if (menu.parentNode !== document.body) document.body.appendChild(menu);
  }

  function item(label, on, enabled) {
    const b = document.createElement("button");
    b.textContent = label;
    b.disabled = enabled === false;
    // v1.2.125: KEEP THE COMPOSER SELECTION ALIVE ACROSS THE CLICK.
    // Clicking a <button> moves focus off the textarea, so by the time onclick runs
    // document.activeElement is this button - and copySel()'s first branch
    // (`document.activeElement === t`) is false. It then falls through to selText(),
    // which reads window.getSelection() and is EMPTY for a textarea (that API does not
    // expose a control's internal selection), so it copied "". That is exactly the
    // reported bug: right-click -> Copy did nothing, while Ctrl+C worked because
    // Chromium handles that natively inside the control.
    //
    // preventDefault() on mousedown stops the focus shift entirely, so the textarea
    // keeps BOTH focus and its selectionStart/End and copySel()'s first branch runs.
    // This is why the old code looked correct: it works for transcript selections
    // (which ARE a window selection) and silently fails for composer ones.
    b.addEventListener("mousedown", (ev) => ev.preventDefault());
    b.onclick = () => { hideMenu(); if (on) on(); };
    return b;
  }

  function show(x, y, items) {
    menu.textContent = "";
    items.forEach((it) => menu.appendChild(it));
    if (!items.length) { hideMenu(); return; }
    menu.classList.remove("hidden");
    place(x, y);
  }

  function place(x, y) {
    // Measure AFTER unhiding: a hidden element reports 0x0, which would defeat the clamp
    // and let the menu open off-screen near the right or bottom edge.
    const r = menu.getBoundingClientRect();
    menu.style.left = Math.max(8, Math.min(x, window.innerWidth - r.width - 8)) + "px";
    menu.style.top = (y + r.height > window.innerHeight - 8)
      ? Math.max(8, window.innerHeight - r.height - 8) + "px" : y + "px";
  }

  const ta = () => document.getElementById("text");
  const selText = () => {
    const s = window.getSelection();
    return (s && s.rangeCount && !s.isCollapsed) ? s.toString() : "";
  };
  function copyTo(text) {
    const a = api();
    if (!a) {
      return navigator.clipboard ? navigator.clipboard.writeText(text).then(() => true, () => false)
                                 : Promise.resolve(false);
    }
    return Promise.resolve(a.copy_text(text)).then((r) => !(r && r.ok === false), () => false)
      .then((ok) => { if (!ok) toast("could not copy to the clipboard"); return ok; });
  }
  // Paste goes through the bridge, NOT the async web Clipboard read API: that one needs a
  // permission the app never requests, and paste_text() already reads the Win32 clipboard
  // and returns {text: ""} - the same path the mic/attach buttons use.
  function pasteInto(t = ta()) {
    if (!t) return;
    const a = api();
    if (!a) return;
    const was=t.value, start=t.selectionStart, end=t.selectionEnd;
    Promise.resolve(a.paste_text()).then((r) => {
      if (!t.isConnected || t.value!==was || t.readOnly || t.disabled) return;
      const txt = (r && r.text) || "";
      if (!txt) { toast("clipboard is empty"); return; }
      // setRangeText keeps native undo, which manual value splicing would destroy.
      t.setRangeText(txt, start, end, "end");
      t.dispatchEvent(new Event("input", { bubbles: true }));  // autosize + send state
      t.focus();
    }).catch(() => toast("paste failed"));
  }
  function cutSel(t = ta()) {
    if (!t || t.selectionStart === t.selectionEnd) return;
    const from = t.selectionStart, to = t.selectionEnd, was = t.value;
    /* v1.2.153: the text goes only once it IS on the clipboard; a failed copy used to lose it */
    copyTo(was.slice(from, to)).then((ok) => {
      if (ok && t.isConnected && !t.disabled && !t.readOnly && t.value === was) {
        t.setRangeText("", from, to, "end");
        t.dispatchEvent(new Event("input", { bubbles: true }));
      }
      t.focus();   // put the caret back where the user was typing
    });
  }
  function copySel(t = ta()) {
    // The composer branch must not depend on document.activeElement: that was false whenever
    // the click came from the context menu (see item()). A non-empty selection on the
    // textarea is the real precondition; if it is empty, fall through to the page selection.
    if (t && t.selectionStart !== t.selectionEnd) {
      copyTo(t.value.slice(t.selectionStart, t.selectionEnd));
    } else {
      copyTo(selText());
    }
  }
  function selectAll(t = ta(), scope = null) {
    if (t && document.activeElement === t) { t.select(); t.focus(); return; }
    const host = scope || document.querySelector(".transcript");
    if (!host) return;
    const rng = document.createRange();
    rng.selectNodeContents(host);
    const s = window.getSelection();
    s.removeAllRanges();
    s.addRange(rng);
  }

  /* ── spellcheck ───────────────────────────────────────────────────────────
     The red squiggle the owner sees is Chromium's (the textarea inherits
     spellcheck, and WebView2 draws it). The CORRECTIONS are the app's, because
     Chromium renders suggestions only in the native menu - which pywebview
     switches off, and which measurement showed also carries Reload / Print /
     Save as (see web_main.Api.spell_at). So: ask the app's engine about the
     word at the caret, and offer its candidates here.

     The menu opens synchronously with Cut/Copy/Paste and gains suggestions a
     frame later, because the bridge round-trip must not delay the menu.

     The caret IS the pointer here: Chromium moves the caret to a right-click
     that lands outside the current selection before contextmenu fires, so
     selectionStart is the word the owner actually clicked. (If they right-click
     inside an existing selection, the caret stays at the selection start.) */
  let spellToken = 0;
  let lastXY = { x: 0, y: 0 };

  function sep() {
    const d = document.createElement("div");
    d.style.cssText = "height:1px;margin:3px 6px;background:var(--border)";
    return d;
  }

  function replaceWord(hit, word) {
    const t = ta();
    if (!t) return;
    // Re-verify against the CURRENT text: the suggestion list was built from a
    // snapshot, and the owner may have typed while it was in flight. Replacing
    // stale offsets would chew unrelated characters.
    if (t.value.slice(hit.start, hit.end) !== hit.word) {
      toast("text changed - right-click again");
      return;
    }
    t.setRangeText(word, hit.start, hit.end, "end");
    t.dispatchEvent(new Event("input", { bubbles: true }));   // autosize + send state
    t.focus();
  }

  function addWord(word) {
    const a = api();
    if (!a || typeof a.spell_add_word !== "function") return;
    Promise.resolve(a.spell_add_word(word))
      .then((r) => toast(r && r.ok ? ('"' + word + '" added to your dictionary')
                                   : "could not add that word"))
      .catch(() => toast("could not add that word"));
  }

  function addSuggestions(t, value, off) {
    const a = api();
    // typeof guard, not just `if (!a)`: a.spell_at(...) would THROW synchronously
    // if the bridge predates this method, and the throw escapes the contextmenu
    // listener before .catch() exists - which would break every older test stub
    // (and any future bridge without spellcheck) instead of degrading quietly.
    if (!a || typeof a.spell_at !== "function") return;
    const mine = ++spellToken;
    Promise.resolve(a.spell_at(value, off)).then((r) => {
      // Drop a stale answer: menu closed, another right-click superseded it, or
      // the draft moved under us.
      if (mine !== spellToken || menu.classList.contains("hidden")) return;
      if (t.value !== value) return;
      if (!r || !r.word) return;
      const hit = { start: r.start, end: r.end, word: r.word };
      const head = [];
      (r.sugg || []).forEach((w) => head.push(item(w, () => replaceWord(hit, w))));
      // "Add to dictionary" is offered even when the engine has no candidates:
      // that is exactly the case where the word is the owner's own jargon.
      head.push(item("Add \u201C" + r.word + "\u201D to dictionary", () => addWord(r.word)));
      head.push(sep());
      // prepend(...head) keeps head's order ABOVE the existing items - no
      // reverse(), which would flip the ranking and park the separator on top.
      menu.prepend(...head);
      // Suggestions made the menu taller; re-clamp or the last item can sit
      // below the viewport, unreachable.
      place(lastXY.x, lastXY.y);
      // Deliberately NOT focusing the menu: that would drop the caret and make
      // a later Cut/Copy/Paste target the wrong thing.
    }).catch(() => {});      // no engine yet: the menu simply has no suggestions
  }

  document.addEventListener("contextmenu", (e) => {
    hideMenu();
    ++spellToken;
    const dialog = e.target.closest("dialog[open]");
    const scope = dialog || e.target.closest(".modal-scrim") || document.querySelector(".transcript") || document.body;
    const t = e.target.closest("textarea,input");
    const inBox = !!(t && !t.disabled && typeof t.selectionStart === 'number');
    if (t && !inBox) return;
    const typed = inBox && t.selectionStart !== t.selectionEnd;
    const picked = !inBox && !!selText();
    const items = [];
    if (inBox) {
      if (t.value && t.type !== 'password') {
        if (!t.readOnly) items.push(item("Cut", () => cutSel(t), typed));
        items.push(item("Copy", () => copySel(t), typed));
      }
      if (!t.readOnly) items.push(item("Paste", () => pasteInto(t)));
      if (t.value) items.push(item("Select all", () => {t.focus();t.select()}));
    } else if (picked) {
      /* v1.2.165: the PAGE selection - copySel() preferred a stale selection left in the composer. */
      items.push(item("Copy", () => copyTo(selText())));
      items.push(item("Select all", () => selectAll(null, scope)));
    } else {
      return;   // nothing to do here: stay inert rather than showing an empty menu
    }
    e.preventDefault();   // only once we know we are replacing the native menu
    lastXY = { x: e.clientX, y: e.clientY };
    (dialog || document.body).appendChild(menu);
    show(e.clientX, e.clientY, items);
    if (inBox && t===ta()) addSuggestions(t, t.value, t.selectionStart);
  });

  addEventListener("pointerdown", (e) => { if (!menu.contains(e.target)) hideMenu(); }, true);
  addEventListener("keydown", (e) => {
    if (menu.classList.contains("hidden")) return;
    hideMenu();
    if (e.key === "Escape") { e.preventDefault(); e.stopImmediatePropagation(); }
  }, true);
  document.addEventListener("close", e => { if (e.target.contains(menu)) hideMenu(); }, true);
  // ⚠ `wheel`, NOT `scroll`. The first version closed the menu on any scroll event, and the
  // transcript auto-scrolls while a turn streams, so the menu dismissed itself a frame after
  // opening whenever the chat was moving - the owner's video shows exactly that, and it only
  // stayed open when the window was still. `scroll` fires for programmatic scrollTop changes too;
  // `wheel` fires only on real user input, which is the case where a floating menu should go away.
  addEventListener("wheel", hideMenu, {passive: true});
  addEventListener("blur", hideMenu);
})();
