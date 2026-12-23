// Better Fav: the little bits of behaviour HTMX doesn't cover.

const isPhone = () => window.matchMedia("(max-width: 759px)").matches;

// Interface texts in the page's language: window.T (set by the server) maps each French
// text to its translation; {name} placeholders are filled from `values`.
const tr = (text, values = {}) =>
  ((window.T && window.T[text]) || text.split("§")[0]).replace(/'/g, "’").replace(/\{(\w+)\}/g, (_, k) => values[k] ?? "");

function toggleFilters(btn) {
  const open = document.body.classList.toggle("filters-open");
  btn.setAttribute("aria-expanded", open);
}

// Phone: leave the full-screen item. Going back keeps the list's scroll position.
function closeDetail() {
  if (history.state && history.state.htmx) { history.back(); return false; }
  document.body.classList.remove("show-detail");
  history.pushState(null, "", "/");
  return false;
}

function markCurrent() {
  const item = document.querySelector("#detail .item[data-id]");
  document.querySelectorAll("#list .is-current").forEach(r => r.classList.remove("is-current"));
  if (item) document.getElementById("row-" + item.dataset.id)?.classList.add("is-current");
}

document.addEventListener("htmx:afterSwap", e => {
  if (e.detail.target.id !== "detail") return;
  markCurrent();
  // The stroke is drawn when the item has just been kept, not each time it opens.
  if (e.detail.requestConfig.path?.endsWith("/star")) document.querySelector("#detail h1.is-starred")?.classList.add("just-starred");
  document.body.classList.toggle("show-detail", !!document.querySelector("#detail .item"));
  // A new item opens at its top (not where the previous one was scrolled).
  if (e.detail.requestConfig.verb === "get") {
    document.getElementById("detail").scrollTop = 0;
    if (isPhone()) window.scrollTo(0, 0);
  }
});

// The list's row is replaced after the item: it has to be marked again.
document.addEventListener("htmx:afterSettle", e => { if (e.detail.target.id === "detail") markCurrent(); });

// Back/forward: HTMX restores the page content but not <body>'s class.
document.addEventListener("htmx:historyRestore", () => {
  document.body.classList.toggle("show-detail", location.pathname.startsWith("/f/"));
  markCurrent();
});

// Keyboard: "/" search, j/k next/previous item, Escape back to the list.
document.addEventListener("keydown", e => {
  if (e.target.closest("input, textarea, select") || e.metaKey || e.ctrlKey || e.altKey) {
    if (e.key === "Escape") e.target.blur();
    return;
  }
  if (e.key === "?") { e.preventDefault(); openHelp(); return; }
  if (e.key === "n") { e.preventDefault(); openAdd(); return; }
  if (e.key === "s") { document.querySelector("#detail [data-key=s]")?.click(); return; }
  if (e.key === "/") {
    e.preventDefault();
    if (isPhone()) document.body.classList.remove("show-detail");
    document.querySelector(".search input[name=q]")?.focus();
  } else if (e.key === "j" || e.key === "k") {
    const rows = [...document.querySelectorAll("#list .row, #list .card-it")];
    if (!rows.length) return;
    const i = rows.findIndex(r => r.classList.contains("is-current"));
    const next = rows[i < 0 ? 0 : Math.min(rows.length - 1, Math.max(0, i + (e.key === "j" ? 1 : -1)))];
    next.click();
    next.scrollIntoView({ block: "nearest" });
  } else if (e.key === "Escape" && document.body.classList.contains("show-detail")
             && (isPhone() || document.body.classList.contains("layout-grid"))) {
    closeDetail();
  }
});

// ---------- Feedback: progress bar, busy buttons, toasts ----------

// A thin bar at the top while anything is loading; shown only past 150 ms so quick
// clicks don't flicker. Busy buttons get their spinner from CSS (.htmx-request).
let pending = 0, barTimer;
document.addEventListener("htmx:beforeRequest", e => {
  if (quiet(e)) return;
  if (pending++ === 0) barTimer = setTimeout(() => document.body.classList.add("is-loading"), 150);
});
document.addEventListener("htmx:afterRequest", e => {
  if (quiet(e)) return;
  if (--pending > 0) return;
  pending = 0;
  clearTimeout(barTimer);
  document.body.classList.remove("is-loading");
});

function toast(text, kind = "ok", undo = "", undoTarget = "") {
  const box = document.querySelector(".toasts");
  if (!box) return;
  const t = document.createElement("div");
  t.className = "toast toast-" + kind;
  const msg = document.createElement("span");
  msg.textContent = text;
  t.append(msg);
  if (undo) {  // a toggle: "Annuler" sends it again and shows the restored detail
    const b = document.createElement("button");
    b.textContent = tr("Annuler§défaire");
    b.onclick = () => {
      dismiss();
      const id = (undo.match(/\/items\/(\d+)\//) || [])[1];
      const relist = () => {  // the row left the list (trash, swipe): put the list back
        if (id && !document.getElementById("row-" + id)) htmx.ajax("GET", "/items" + location.search, { target: "#list" });
      };
      if (undoTarget) {
        htmx.ajax("POST", undo, { target: undoTarget, swap: "outerHTML" });
      } else if (document.body.classList.contains("show-detail") || !isPhone()) {
        htmx.ajax("POST", undo, { target: "#detail", swap: "innerHTML" }).then(relist);
      } else {
        htmx.ajax("POST", undo, { swap: "none" }).then(relist);
      }
    };
    t.append(b);
  }
  box.append(t);
  const stay = kind === "error" ? 6000 : undo ? 5000 : 3000;
  let remaining = stay, started = 0, leaveTimer, removeTimer;
  const pause = () => {
    if (!leaveTimer) return;
    clearTimeout(leaveTimer);
    clearTimeout(removeTimer);
    leaveTimer = removeTimer = null;
    remaining = Math.max(0, remaining - (Date.now() - started));
    t.classList.remove("is-leaving");
  };
  const resume = () => {
    if (leaveTimer || document.hidden || t.matches(":hover") || !t.isConnected) return;
    started = Date.now();
    leaveTimer = setTimeout(() => {
      leaveTimer = null;
      t.classList.add("is-leaving");
      removeTimer = setTimeout(dismiss, 400);
    }, remaining);
  };
  function dismiss() {
    clearTimeout(leaveTimer);
    clearTimeout(removeTimer);
    leaveTimer = removeTimer = null;
    document.removeEventListener("visibilitychange", onVisibility);
    t.removeEventListener("mouseenter", pause);
    t.removeEventListener("mouseleave", resume);
    t.remove();
  }
  const onVisibility = () => document.hidden ? pause() : resume();
  t.addEventListener("mouseenter", pause);
  t.addEventListener("mouseleave", resume);
  document.addEventListener("visibilitychange", onVisibility);
  resume();
}

// Sent by the server in HX-Trigger: {"toast": {"text": ..., "kind": ..., "undo": ...}}.
document.addEventListener("toast", e => toast(e.detail.text, e.detail.kind, e.detail.undo, e.detail.undo_target));

// hx-confirm opens our own dialog instead of the browser's grey box. The button that
// asked names the action (data-confirm-label); a .danger button makes it red.
function askConfirm(text, label, danger) {
  const dlg = document.getElementById("confirm-dialog");
  if (!dlg?.showModal) return Promise.resolve(window.confirm(text));
  dlg.querySelector("#confirm-text").textContent = text;
  const ok = dlg.querySelector("#confirm-ok");
  ok.textContent = label || tr("Confirmer");
  ok.className = danger ? "danger-solid" : "primary";
  dlg.returnValue = "";
  dlg.showModal();
  return new Promise(res => dlg.addEventListener("close", () => res(dlg.returnValue === "ok"), { once: true }));
}
document.addEventListener("htmx:confirm", e => {
  if (!e.detail.question) return;
  e.preventDefault();
  const elt = e.detail.elt;
  document.querySelectorAll(".menu:popover-open").forEach(m => m.hidePopover());
  askConfirm(e.detail.question, elt.dataset.confirmLabel, elt.classList.contains("danger"))
    .then(yes => { if (yes) e.detail.issueRequest(true); });
});

// "More" menus (Popover API): placed under their button, right-aligned.
document.addEventListener("click", e => {
  const b = e.target.closest("[popovertarget]");
  const menu = b && document.getElementById(b.getAttribute("popovertarget"));
  if (!menu?.classList.contains("menu")) return;
  requestAnimationFrame(() => {
    const r = b.getBoundingClientRect();
    const up = r.bottom + 6 + menu.offsetHeight > innerHeight;
    menu.style.top = `${up ? Math.max(8, r.top - 6 - menu.offsetHeight) : r.bottom + 6}px`;
    menu.style.left = `${Math.min(innerWidth - menu.offsetWidth - 8, Math.max(8, b.matches(".account-btn, .foot-status") ? r.left : r.right - menu.offsetWidth))}px`;
  });
});
// A menu item that did its job closes the menu.
document.addEventListener("htmx:beforeRequest", e => e.detail.elt.closest?.(".menu")?.hidePopover?.());

// Opening an item: a skeleton if the answer takes more than a blink.
const SKELETON = `<div class="item skeleton" aria-busy="true" aria-label="${tr("Chargement")}">
  <div class="sk sk-bar"></div><div class="sk sk-title"></div><div class="sk sk-meta"></div>
  <div class="sk-body"><div class="sk sk-media"></div><div class="sk-lines">
  <div class="sk sk-line"></div><div class="sk sk-line"></div><div class="sk sk-line short"></div>
  </div></div></div>`;
let skeletonTimer;
document.addEventListener("htmx:beforeRequest", e => {
  if (e.detail.target?.id !== "detail" || e.detail.requestConfig?.verb !== "get") return;
  clearTimeout(skeletonTimer);
  skeletonTimer = setTimeout(() => { e.detail.target.innerHTML = SKELETON; }, 120);
});
["htmx:beforeSwap", "htmx:afterRequest"].forEach(ev =>
  document.addEventListener(ev, e => { if (e.detail.target?.id === "detail") clearTimeout(skeletonTimer); }));

// Polling (status line, queue) fails quietly; an action the user clicked never does.
const quiet = e => !!e.detail.elt?.matches?.("[hx-trigger*=every]");
document.addEventListener("htmx:responseError", e => {
  if (quiet(e)) return;
  const s = e.detail.xhr.status;
  toast(s === 404 ? tr("Cette fiche n'existe plus.") : tr("Ça n'a pas marché (erreur {s}).", { s }), "error");
});
document.addEventListener("htmx:sendError", e => {
  if (!quiet(e)) toast(tr("Le serveur ne répond pas : vérifie ta connexion."), "error");
});

// ---------- Lot 2: add dialog, layout, palette ----------

// "Ctrl K" on Windows/Linux, "⌘K" on a Mac.
if (/Mac|iPhone|iPad/.test(navigator.platform)) {
  document.querySelectorAll(".mod-k").forEach(k => { k.textContent = "⌘K"; });
}

function openAdd() {
  const d = document.getElementById("add-dialog");
  if (!d) return;
  d.querySelector("#add-result").textContent = "";
  d.showModal();
  d.querySelector("input[name=url]").focus();
}
// The answer is in #add-result: success closes the dialog, a refusal stays to be read.
// Instant: the dialog closes as soon as the link is sent; the toast confirms it (or says
// why it was refused, and the dialog comes back with the link to fix it).
function addSent(form) {
  form.dataset.url = form.querySelector("input[name=url]").value;
  form.closest("dialog").close();
}
function addDone(form) {
  if (form.querySelector("#add-result .ok")) { form.reset(); return; }
  const d = form.closest("dialog");
  form.querySelector("input[name=url]").value = form.dataset.url || "";
  d.showModal();
}

// List or mosaic: remembered in a cookie the server reads; the list reloads in place.
function setLayout(v) {
  document.cookie = `layout=${v}; path=/; max-age=31536000; samesite=lax`;
  document.body.classList.toggle("layout-grid", v === "grid");
  htmx.ajax("GET", "/items" + location.search, { target: "#list" });
}

// The search form carries the sort: keep it in step with the list's header.
document.addEventListener("htmx:afterSwap", e => {
  if (e.detail.target.id !== "list") return;
  const head = document.querySelector("#list .list-head");
  const sort = document.querySelector(".search input[name=sort]");
  if (head && sort) sort.value = head.dataset.sort;
});

// Command palette: items (words + meaning) and actions, all from the keyboard.
function openPalette() {
  const d = document.getElementById("palette");
  if (!d) return;
  const q = d.querySelector("input");
  q.value = "";
  d.showModal();
  q.focus();
  htmx.ajax("GET", "/palette", { target: "#pal-results" });
}
const palOptions = () => [...document.querySelectorAll("#pal-results .opt")];
function palMove(step) {
  const opts = palOptions();
  if (!opts.length) return;
  let i = opts.findIndex(o => o.classList.contains("is-active"));
  opts[i]?.classList.remove("is-active");
  i = (i + step + opts.length) % opts.length;
  opts[i].classList.add("is-active");
  opts[i].scrollIntoView({ block: "nearest" });
}
function palRun(opt) {
  document.getElementById("palette").close();
  if (opt.dataset.item) {
    history.pushState({}, "", "/f/" + opt.dataset.item);
    htmx.ajax("GET", "/items/" + opt.dataset.item, { target: "#detail" });
    return;
  }
  const a = opt.dataset.action;
  if (a === "add") openAdd();
  else if (a === "run") htmx.ajax("POST", "/reglages/lancer-file", { target: "#queue", swap: "outerHTML" });
  else if (a === "layout") setLayout(document.body.classList.contains("layout-grid") ? "list" : "grid");
  else if (a === "theme") cycleTheme(true);
  else if (a === "help") openHelp();
  else location.href = opt.getAttribute("href");
}
document.addEventListener("keydown", e => {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); openPalette(); }
});
document.getElementById("palette")?.addEventListener("keydown", e => {
  if (e.key === "ArrowDown") { e.preventDefault(); palMove(1); }
  else if (e.key === "ArrowUp") { e.preventDefault(); palMove(-1); }
  else if (e.key === "Escape") { e.preventDefault(); e.currentTarget.close(); }
  else if (e.key === "Enter") {
    const o = document.querySelector("#pal-results .opt.is-active");
    if (o) { e.preventDefault(); palRun(o); }
  }
});
document.addEventListener("click", e => {
  const o = e.target.closest("#pal-results .opt");
  if (o) { e.preventDefault(); palRun(o); return; }
  // A click on a dialog's backdrop closes it.
  if (e.target.matches?.("dialog.palette, dialog.add-dialog")) e.target.close();
});
document.addEventListener("htmx:afterSwap", e => {
  if (e.detail.target.id === "pal-results") palOptions()[0]?.classList.add("is-active");
});

// ---------- Lot 3: phone ----------

// The compact media card opens the player (or the photos) in place.
function openMedia(btn) {
  const fig = btn.closest(".media");
  fig.classList.add("is-open");
  fig.querySelector("video")?.play().catch(() => {});
}

function focusNotes(id) {
  const box = document.getElementById("notes-" + id);
  box?.scrollIntoView({ block: "center", behavior: "smooth" });
  box?.focus({ preventScroll: true });
}

// The active filter chip is in view when the page opens.
if (isPhone()) document.querySelector(".chips [aria-current]")?.scrollIntoView({ inline: "center", block: "nearest" });

// Swipe a row to the left to archive it (phone; "Annuler" in the toast puts it back).
let swipe = null;
const SWIPE_AT = 96;
document.addEventListener("touchstart", e => {
  const row = e.target.closest("#list .row");
  if (!row || !isPhone() || ["archived", "trash"].includes(document.querySelector(".search input[name=view]")?.value)) return;
  swipe = { row, x: e.touches[0].clientX, y: e.touches[0].clientY, dx: 0, axis: null };
}, { passive: true });
document.addEventListener("touchmove", e => {
  if (!swipe) return;
  const dx = e.touches[0].clientX - swipe.x, dy = e.touches[0].clientY - swipe.y;
  if (!swipe.axis && Math.hypot(dx, dy) > 10) swipe.axis = Math.abs(dx) > Math.abs(dy) ? "x" : "y";
  if (swipe.axis !== "x") return;
  swipe.dx = Math.min(0, dx);
  swipe.row.style.transform = `translateX(${swipe.dx}px)`;
  swipe.row.classList.toggle("swipe-armed", swipe.dx < -SWIPE_AT);
}, { passive: true });
document.addEventListener("touchend", () => {
  if (!swipe) return;
  const { row, dx, axis } = swipe;
  swipe = null;
  if (axis !== "x") return;
  row.style.transition = "transform .2s ease";
  if (dx < -SWIPE_AT) {
    row.style.transform = "translateX(-105%)";
    const id = row.id.replace("row-", "");
    htmx.ajax("POST", `/items/${id}/archive`, { swap: "none" })
      .then(() => setTimeout(() => document.getElementById(row.id)?.remove(), 120));
  } else {
    row.style.transform = "";
    row.classList.remove("swipe-armed");
    setTimeout(() => { row.style.transition = ""; }, 220);
  }
});

// ---------- Lot 4: settings tabs, auto-save ----------

(function settingsTabs() {
  const list = document.querySelector(".set-tabs");
  if (!list) return;
  const tabs = [...list.querySelectorAll("[role=tab]")];
  document.body.classList.add("tabs-ready");
  const show = (id, focus) => {
    if (!document.getElementById(id)?.classList.contains("set-panel")) id = tabs[0].getAttribute("aria-controls");
    for (const t of tabs) {
      const on = t.getAttribute("aria-controls") === id;
      t.setAttribute("aria-selected", on);
      t.tabIndex = on ? 0 : -1;
      if (on && focus) t.focus();
      if (on && isPhone()) t.scrollIntoView({ inline: "center", block: "nearest" });
    }
    document.querySelectorAll(".set-panel").forEach(p => { p.hidden = p.id !== id; });
  };
  tabs.forEach(t => t.addEventListener("click", e => {
    e.preventDefault();
    const id = t.getAttribute("aria-controls");
    history.replaceState(null, "", "#" + id);
    show(id);
    window.scrollTo(0, 0);
  }));
  // Arrow keys move between tabs (the ARIA tabs pattern).
  list.addEventListener("keydown", e => {
    const i = tabs.indexOf(document.activeElement);
    const step = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[e.key];
    if (i < 0 || !step) return;
    e.preventDefault();
    const t = tabs[(i + step + tabs.length) % tabs.length];
    history.replaceState(null, "", "#" + t.getAttribute("aria-controls"));
    show(t.getAttribute("aria-controls"), true);
  });
  window.addEventListener("hashchange", () => show(location.hash.slice(1)));
  show(location.hash.slice(1));
  // #avance in the URL picks the tab: the page itself stays at the top.
  window.addEventListener("load", () => window.scrollTo(0, 0));
})();

// Forms that save themselves on change: a toast says it worked (or points at the error).
// (beforeSwap, not afterRequest: the answer replaces the form, which then no longer
// sends its events up to the document.)
document.addEventListener("htmx:beforeSwap", e => {
  const form = e.detail.requestConfig?.elt;
  if (!form?.matches?.("form[data-autosave]") || !e.detail.xhr || e.detail.xhr.status >= 400) return;
  if (e.detail.xhr.responseText.includes("flash error")) toast(tr("Pas enregistré : voir le message dans le formulaire."), "error");
  else toast(tr("Enregistré."));
});

// ---------- Lot 5: theme, help, view transitions ----------

const THEMES = { auto: ["monitor", tr("automatique")], light: ["sun", tr("clair")], dark: ["moon", tr("sombre")] };
const currentTheme = () => document.documentElement.dataset.theme || "auto";
function setTheme(t) {
  document.documentElement.classList.add("theme-switching");
  if (t === "auto") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = t;
  try { t === "auto" ? localStorage.removeItem("theme") : localStorage.setItem("theme", t); } catch (e) {}
  const dark = t === "dark" || (t === "auto" && matchMedia("(prefers-color-scheme: dark)").matches);
  document.querySelector("#theme-color")?.setAttribute("content", dark ? "#131411" : "#f1f2ee");
  paintThemeControls();
  requestAnimationFrame(() => requestAnimationFrame(() => document.documentElement.classList.remove("theme-switching")));
}
matchMedia("(prefers-color-scheme: dark)").addEventListener?.("change", () => {
  if (currentTheme() === "auto") setTheme("auto");
});
function cycleTheme(say) {
  const order = ["auto", "light", "dark"];
  const next = order[(order.indexOf(currentTheme()) + 1) % 3];
  setTheme(next);
  if (say) toast(tr("Thème {name}.", { name: THEMES[next][1] }));
}
// The sidebar button shows the current theme's icon; the settings switch its choice.
function paintThemeControls() {
  const t = currentTheme();
  document.querySelectorAll(".theme-btn").forEach(b => {
    b.setAttribute("aria-label", tr("Thème : {name}", { name: THEMES[t][1] }));
    b.title = tr("Thème : {name} (cliquer pour changer)", { name: THEMES[t][1] });
    const tpl = document.querySelector(`.theme-seg [data-theme-pick=${t}] svg`)?.outerHTML;
    if (tpl) b.innerHTML = tpl;
  });
  document.querySelectorAll(".theme-label").forEach(s => { s.textContent = THEMES[t][1]; });
  document.querySelectorAll("[data-theme-pick]").forEach(b => {
    const on = b.dataset.themePick === t;
    b.setAttribute("aria-checked", on);
    b.classList.toggle("on", on);
  });
}
document.addEventListener("click", e => {
  const b = e.target.closest("[data-theme-pick]");
  if (b) setTheme(b.dataset.themePick);
});
paintThemeControls();

// Plain POST forms (login, logout) are sent once; pageshow frees them after a "back".
document.addEventListener("submit", e => {
  const form = e.target;
  if (!(form instanceof HTMLFormElement) || form.method.toLowerCase() !== "post") return;
  if (e.defaultPrevented || form.hasAttribute("hx-post") || form.hasAttribute("hx-get")) return;
  if (form.dataset.submitting) { e.preventDefault(); return; }
  form.dataset.submitting = "1";
  const btn = e.submitter || form.querySelector("button:not([type=button]), input[type=submit]");
  if (btn) { btn.disabled = true; btn.dataset.disabledBySubmit = "1"; }
});
window.addEventListener("pageshow", () => {
  document.querySelectorAll("form[data-submitting]").forEach(f => { delete f.dataset.submitting; });
  document.querySelectorAll("[data-disabled-by-submit]").forEach(b => {
    b.disabled = false;
    delete b.dataset.disabledBySubmit;
  });
});

function openHelp() {
  const d = document.getElementById("help-dialog");
  if (d && !d.open) d.showModal();
}

// Sidebar groups (themes, collections) fold; the choice stays on this device.
function applyFolds() {
  document.querySelectorAll("details[data-fold]").forEach(d => {
    try { if (localStorage.getItem("fold:" + d.dataset.fold) === "closed") d.open = false; } catch (e) {}
    if (d.dataset.foldBound) return;
    d.dataset.foldBound = "1";
    d.addEventListener("toggle", () => {
      try { localStorage.setItem("fold:" + d.dataset.fold, d.open ? "open" : "closed"); } catch (e) {}
    });
  });
}
applyFolds();
document.addEventListener("htmx:afterSettle", applyFolds);  // hx-boost swaps the whole page

// ---------- Settings helpers: copy, reveal the key, app switcher ----------

// navigator.clipboard only exists on HTTPS (or localhost): over plain HTTP on the local
// network, fall back to the old execCommand route instead of failing silently.
function copyText(text) {
  if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text);
  return new Promise((ok, fail) => {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.cssText = "position:fixed;top:0;left:0;opacity:0";
    document.body.append(ta);
    ta.select();
    try { document.execCommand("copy") ? ok() : fail(); } catch (e) { fail(e); } finally { ta.remove(); }
  });
}
document.addEventListener("click", e => {
  const b = e.target.closest("[data-copy]");
  if (!b) return;
  const src = document.querySelector(b.dataset.copy);
  const text = (src?.value ?? src?.textContent ?? "").trim();
  copyText(text).then(() => {
    // The button itself says it worked, for two seconds (plus a toast).
    if (!b.dataset.label) b.dataset.label = b.innerHTML;
    b.classList.add("copied");
    b.innerHTML = `<svg class="ico" width="14" height="14" viewBox="0 0 256 256" fill="currentColor" aria-hidden="true"><path d="M232.49,80.49l-128,128a12,12,0,0,1-17,0l-56-56a12,12,0,1,1,17-17L96,183,215.51,63.51a12,12,0,0,1,17,17Z"/></svg>${tr("Copié")}`;
    clearTimeout(b._t);
    b._t = setTimeout(() => { b.innerHTML = b.dataset.label; b.classList.remove("copied"); }, 2000);
    toast(tr("Copié dans le presse-papiers."));
  }, () => toast(tr("Copie impossible : sélectionne le texte et copie-le à la main."), "error"));
});

function toggleKey(btn) {
  const input = document.getElementById("api-token");
  const shown = input.type === "text";
  input.type = shown ? "password" : "text";
  btn.setAttribute("aria-label", shown ? tr("Afficher la clé") : tr("Masquer la clé"));
}

// A row of buttons that shows one panel (the MCP client picker).
document.addEventListener("click", e => {
  const b = e.target.closest("[data-switch]");
  if (!b) return;
  const group = b.closest(".switcher");
  group.querySelectorAll("[data-switch]").forEach(x => {
    const on = x === b;
    x.setAttribute("aria-selected", on);
    document.getElementById(x.dataset.switch).hidden = !on;
  });
});

// ---------- Live progress, "since your last visit" ----------

// The waiting strip shrank: items became ready. Say so and show them in the list.
let waitingCount = Number(document.getElementById("queue")?.dataset.n || 0);
document.addEventListener("htmx:afterSwap", e => {
  const q = document.getElementById("queue");
  if (!q || !(e.detail.target === q || e.detail.elt === q || e.detail.target.contains?.(q))) return;
  const n = Number(q.dataset.n || 0);
  if (n < waitingCount) {
    const k = waitingCount - n;
    toast(k > 1 ? tr("{n} fiches sont prêtes.", { n: k }) : tr("Une fiche est prête."));
    if (!document.querySelector(".search input[name=q]")?.value) htmx.ajax("GET", "/items" + location.search, { target: "#list" });
  }
  waitingCount = n;
});

// "Last visit" = when the page was last left (hidden). The banner lists what got ready
// after it; closing the banner counts as having seen it.
function markSeen(hide) {
  document.cookie = `seen=${new Date().toISOString()}; path=/; max-age=31536000; samesite=lax`;
  if (hide) document.querySelector(".since")?.remove();
}
if (!document.cookie.split("; ").some(c => c.startsWith("seen="))) markSeen(false);
document.addEventListener("visibilitychange", () => { if (document.hidden) markSeen(false); });

// ---------- Fields that only matter for one option ----------
// data-show-when="name=a|b": shown only when the form's field `name` (radio, select or
// checkbox) is one of those values. Hidden fields keep their value and are still sent.
function fieldValue(form, name) {
  const els = [...form.querySelectorAll(`[name="${name}"]`)];
  const radio = els.find(e => e.type === "radio" && e.checked);
  if (radio) return radio.value;
  const el = els.find(e => e.type !== "radio" && e.type !== "hidden");
  if (!el) return "";
  return el.type === "checkbox" ? (el.checked ? "on" : "off") : el.value;
}
function applyShowWhen(root = document) {
  root.querySelectorAll("[data-show-when]").forEach(el => {
    const form = el.closest("form");
    if (!form) return;
    const [name, values] = el.dataset.showWhen.split("=");
    el.hidden = !values.split("|").includes(fieldValue(form, name));
  });
}
applyShowWhen();
document.addEventListener("change", e => { if (e.target.form) applyShowWhen(e.target.form); });
document.addEventListener("htmx:afterSettle", () => applyShowWhen());

// The queue panel rises from the sidebar's status line; on smaller screens that line sits
// behind "Filtres", so open those first.
function openQueue() {
  const b = document.querySelector("button.foot-status");
  if (!b) return;
  if (!b.offsetParent) document.querySelector(".filters-toggle")?.click();
  requestAnimationFrame(() => b.click());
}

// ---------- Selection: act on several fiches at once ----------
// In selection mode a click checks a fiche instead of opening it; Shift+click checks a range.
const picked = new Set();
let pickAnchor = null;
const selecting = () => document.body.classList.contains("selecting");
const pickRows = () => [...document.querySelectorAll("#list .row[id^='row-'], #list .card-it[id^='row-']")];
function setSelecting(on) {
  document.body.classList.toggle("selecting", on);
  if (!on) { picked.clear(); pickAnchor = null; }
  paintPicked();
}
function paintPicked() {
  const on = selecting();
  for (const r of pickRows()) {
    const p = on && picked.has(r.id.slice(4));
    r.classList.toggle("is-picked", p);
    if (on) r.setAttribute("aria-checked", p ? "true" : "false"); else r.removeAttribute("aria-checked");
  }
  document.querySelectorAll("[data-select-toggle]").forEach(b => b.setAttribute("aria-pressed", on ? "true" : "false"));
  const bar = document.getElementById("bulk-bar");
  if (!bar) return;
  bar.hidden = !on;
  document.getElementById("bulk-n").textContent = picked.size;
  document.getElementById("bulk-word").textContent = picked.size > 1 ? tr("sélectionnées") : tr("sélectionnée");
  bar.querySelectorAll("[data-needs]").forEach(b => { b.disabled = !picked.size; });
}
document.addEventListener("click", e => {
  if (!selecting()) return;
  const row = e.target.closest("#list .row[id^='row-'], #list .card-it[id^='row-']");
  if (!row) return;
  e.preventDefault();
  e.stopPropagation();  // capture phase: the row's own link and HTMX never see the click
  const rows = pickRows(), id = row.id.slice(4);
  if (e.shiftKey && pickAnchor) {
    const a = rows.findIndex(r => r.id.slice(4) === pickAnchor), b = rows.indexOf(row);
    rows.slice(Math.min(a, b), Math.max(a, b) + 1).forEach(r => picked.add(r.id.slice(4)));
  } else {
    if (picked.has(id)) picked.delete(id); else picked.add(id);
    pickAnchor = id;
  }
  paintPicked();
}, true);
function selectAll() { pickRows().forEach(r => picked.add(r.id.slice(4))); paintPicked(); }
function bulk(action, value = "") {
  if (!picked.size) return;
  htmx.ajax("POST", "/items/lot", { values: { ids: [...picked].join(","), action, value },
                                    target: "#bulk-sink", swap: "outerHTML" }).then(() => setSelecting(false));
}
// Sent by the server with a toast when fiches changed or left the list.
document.addEventListener("relist", () => htmx.ajax("GET", "/items" + location.search, { target: "#list" }));
document.addEventListener("htmx:afterSettle", () => { if (selecting()) paintPicked(); });
document.addEventListener("keydown", e => { if (e.key === "Escape" && selecting() && !document.querySelector(":popover-open")) setSelecting(false); });
