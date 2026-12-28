/* Every <select> opens a list that the page draws. The window library's own list opened over its field on Linux, and
   letting go of the mouse then picked the entry under the pointer. The <select> keeps the value and sends its events,
   so the code around it does not know the difference. The list is a dialog, because only the top layer is never cut
   off by the dialog that the field is in. Its styles are here, so that every window that loads this file has it. */
(function () {
  const css = document.createElement("style");
  css.textContent =
    "dialog.selectMenu{position:fixed;inset:auto;margin:0;box-sizing:border-box;padding:4px;overflow:auto;outline:0;" +
    "background:var(--surface3,var(--bg-input,#272d37));color:var(--text,#eef2fa);" +
    "border:1px solid var(--border,#495260);border-radius:8px;box-shadow:0 8px 22px rgba(0,0,0,.45)}" +
    "dialog.selectMenu::backdrop{background:transparent}" +
    "dialog.selectMenu div{padding:5px 10px;border-radius:5px;white-space:pre-wrap;overflow-wrap:anywhere;min-height:1.2em}" +
    "dialog.selectMenu [role=option]{cursor:pointer}" +
    "dialog.selectMenu .at{background:var(--surface2,#394357);color:var(--accent,#90bcff)}" +
    "dialog.selectMenu [aria-selected=true]{font-weight:600}" +
    "dialog.selectMenu [aria-disabled=true]{opacity:.5;cursor:default}" +
    "dialog.selectMenu .group{font-weight:600;opacity:.7}";
  document.head.appendChild(css);

  const menu = document.createElement("dialog");
  menu.className = "selectMenu";
  menu.tabIndex = -1;
  menu.setAttribute("role", "listbox");
  document.body.appendChild(menu);
  let field = null, at = null, pressed = null, typed = "", typedAt = 0;

  const dropDown = (e) => {
    const s = e.target.closest?.("select");
    return s && !s.disabled && !s.multiple && s.size < 2 ? s : null;
  };
  const rows = () => [...menu.querySelectorAll("[role=option]:not([aria-disabled])")];

  function mark(row, scroll) {
    if (!row) return;
    at?.classList.remove("at");
    at = row;
    at.classList.add("at");
    menu.setAttribute("aria-activedescendant", at.id);
    if (scroll) at.scrollIntoView({ block: "nearest" });
  }

  function open(select) {
    field = select;
    at = null;
    typed = "";
    menu.replaceChildren();
    menu.setAttribute("aria-label", select.getAttribute("aria-label") || select.labels?.[0]?.textContent.trim() || select.title || "Choices");
    let group = null;
    [...select.options].forEach((o, i) => {
      if (o.hidden) return;
      const parent = o.parentElement.localName === "optgroup" ? o.parentElement : null;
      if (parent && parent !== group) {
        const head = document.createElement("div");
        head.className = "group";
        head.textContent = parent.label;
        menu.appendChild(head);
      }
      group = parent;
      const row = document.createElement("div");
      row.id = "selectMenu" + i;
      row.setAttribute("role", "option");
      row.setAttribute("aria-selected", String(i === select.selectedIndex));
      if (o.disabled || parent?.disabled) row.setAttribute("aria-disabled", "true");
      row.dataset.value = o.value;
      row.dataset.index = i;
      row.textContent = o.label;
      row.title = o.title;
      menu.appendChild(row);
    });
    const f = select.getBoundingClientRect(), gap = 3, edge = 6;
    const below = innerHeight - f.bottom - gap - edge, above = f.top - gap - edge;
    menu.style.font = getComputedStyle(select).font;
    menu.style.minWidth = Math.min(f.width, innerWidth - 2 * edge) + "px";
    menu.style.maxWidth = Math.max(Math.min(420, innerWidth - 2 * edge), Math.min(f.width, innerWidth - 2 * edge)) + "px";
    menu.style.maxHeight = "none";
    menu.style.left = menu.style.top = "0";
    menu.showModal();
    menu.focus();
    const up = menu.offsetHeight > below && above > below;
    menu.style.maxHeight = Math.max(60, Math.min(420, up ? above : below)) + "px";
    menu.style.top = (up ? f.top - gap - menu.offsetHeight : f.bottom + gap) + "px";
    menu.style.left = Math.max(edge, Math.min(f.left, innerWidth - menu.offsetWidth - edge)) + "px";
    mark(menu.querySelector("[aria-selected=true]:not([aria-disabled])") || rows()[0], true);
  }

  function pick(row) {
    const select = field, i = Number(row.dataset.index);
    menu.close();
    // The page may have drawn the field anew while the list was open. Then nobody listens to this one.
    if (!select.isConnected || select.selectedIndex === i || select.options[i]?.value !== row.dataset.value) return;
    select.selectedIndex = i;
    for (const kind of ["input", "change"]) select.dispatchEvent(new Event(kind, { bubbles: true }));
  }

  // The library opens its list when the button goes down. Ours opens with the click, after it was let go.
  window.addEventListener("mousedown", (e) => {
    const s = e.button === 0 && dropDown(e);
    pressed = s || null;
    if (s) { e.preventDefault(); s.focus(); }
  }, true);
  window.addEventListener("click", (e) => {
    const s = e.button === 0 && dropDown(e);
    if (s && s === pressed) open(s);            // a click on the field's label only goes to the field
    pressed = null;
  }, true);

  menu.addEventListener("mousedown", (e) => {
    const r = menu.getBoundingClientRect();
    if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) menu.close();
    else e.preventDefault();
  });
  menu.addEventListener("mousemove", (e) => {
    const row = e.target.closest("[role=option]:not([aria-disabled])");
    if (row && row !== at) mark(row, false);
  });
  menu.addEventListener("click", (e) => {
    const row = e.target.closest("[role=option]:not([aria-disabled])");
    if (row) pick(row);
  });
  window.addEventListener("resize", () => menu.open && menu.close());

  window.addEventListener("keydown", (e) => {
    if (!menu.open) {
      const s = dropDown(e);
      if (s && !e.ctrlKey && !e.metaKey && (e.key === " " || e.key === "F4" || (e.altKey && /^Arrow(Up|Down)$/.test(e.key)))) {
        e.preventDefault();
        e.stopImmediatePropagation();
        if (!e.repeat) open(s);
      }
      return;
    }
    // Nothing behind the list may act on its keys.
    e.preventDefault();
    e.stopImmediatePropagation();
    const all = rows(), i = all.indexOf(at), now = Date.now();
    if (now - typedAt >= 900) typed = "";
    const to = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: all.length - 1, PageDown: i + 8, PageUp: i - 8 }[e.key];
    if (to !== undefined) mark(all[Math.max(0, Math.min(all.length - 1, to))], true);
    else if (["Escape", "Tab", "F4"].includes(e.key)) menu.close();
    else if (e.key === "Enter" || (e.key === " " && !typed)) { if (at && !e.repeat) pick(at); }
    else if (e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) {
      typed += e.key.toLowerCase();
      typedAt = now;
      mark(all.find((row) => row.textContent.trim().toLowerCase().startsWith(typed)), true);
    }
  }, true);
})();
