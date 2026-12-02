// Better Fav: the little bits of behaviour HTMX doesn't cover.

const isPhone = () => window.matchMedia("(max-width: 759px)").matches;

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
  const item = document.querySelector("#detail .item");
  document.querySelectorAll(".row.is-current").forEach(r => r.classList.remove("is-current"));
  if (item) document.getElementById("row-" + item.dataset.id)?.classList.add("is-current");
}

document.addEventListener("htmx:afterSwap", e => {
  if (e.detail.target.id !== "detail") return;
  markCurrent();
  document.body.classList.toggle("show-detail", !!document.querySelector("#detail .item"));
  // A new item opens at its top (not where the previous one was scrolled).
  if (e.detail.requestConfig.verb === "get") {
    document.getElementById("detail").scrollTop = 0;
    if (isPhone()) window.scrollTo(0, 0);
  }
});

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
  if (e.key === "/") {
    e.preventDefault();
    if (isPhone()) document.body.classList.remove("show-detail");
    document.querySelector(".search input[name=q]")?.focus();
  } else if (e.key === "j" || e.key === "k") {
    const rows = [...document.querySelectorAll("#list .row")];
    if (!rows.length) return;
    const i = rows.findIndex(r => r.classList.contains("is-current"));
    const next = rows[i < 0 ? 0 : Math.min(rows.length - 1, Math.max(0, i + (e.key === "j" ? 1 : -1)))];
    next.click();
    next.scrollIntoView({ block: "nearest" });
  } else if (e.key === "Escape" && document.body.classList.contains("show-detail") && isPhone()) {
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

function toast(text, kind = "ok") {
  const box = document.querySelector(".toasts");
  if (!box) return;
  const t = document.createElement("div");
  t.className = "toast toast-" + kind;
  t.textContent = text;
  box.append(t);
  setTimeout(() => t.classList.add("is-leaving"), kind === "error" ? 6000 : 3000);
  setTimeout(() => t.remove(), kind === "error" ? 6400 : 3400);
}

// Sent by the server in HX-Trigger: {"toast": {"text": ..., "kind": ...}}.
document.addEventListener("toast", e => toast(e.detail.text, e.detail.kind));

// Polling (status line, queue) fails quietly; an action the user clicked never does.
const quiet = e => !!e.detail.elt?.matches?.("[hx-trigger*=every]");
document.addEventListener("htmx:responseError", e => {
  if (quiet(e)) return;
  const s = e.detail.xhr.status;
  toast(s === 404 ? "Cette fiche n'existe plus." : `Ça n'a pas marché (erreur ${s}).`, "error");
});
document.addEventListener("htmx:sendError", e => {
  if (!quiet(e)) toast("Le serveur ne répond pas : vérifie ta connexion.", "error");
});
