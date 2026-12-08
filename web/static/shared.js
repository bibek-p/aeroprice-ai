// ---------- Shared helpers (used by every page script) ----------

const currency = (value) =>
  new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" }).format(value);

const dateTime = (iso) =>
  new Date(iso).toLocaleString("en-US", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });

const marginSeverity = (current, { min_margin_pct, target_margin_pct }) => {
  if (current < min_margin_pct) return "critical";
  if (current < target_margin_pct) return "warning";
  return "good";
};

// ---------- Shared result-card building blocks ----------
// Used by both workspace.js (the live result card for a part-pricing run)
// and approvals.js (the "View full overview" modal) -- kept here once
// instead of two copies that could silently drift apart.

function buildRecommendedMarginHTML(r) {
  const target = r.thresholds.target_margin_pct;
  return `
    <div class="viz-block">
      <div class="viz-block__header"><span>Recommended margin</span></div>
      <div class="recommended-margin">
        <span class="recommended-margin__value">${target}%</span>
        <p class="recommended-margin__why">${r.margin_analysis}</p>
      </div>
    </div>`;
}

function buildMarginMeterHTML(r, severity) {
  const { min_margin_pct, target_margin_pct, max_margin_pct } = r.thresholds;
  const current = r.current_margin_pct;

  const domainMin = Math.min(0, current, min_margin_pct) - 5;
  const domainMax = Math.max(max_margin_pct, current) + 5;
  const span = domainMax - domainMin;
  const pct = (value) => ((value - domainMin) / span) * 100;

  const fillWidth = Math.max(0, Math.min(100, pct(current)));

  return `
    <div class="viz-block">
      <div class="viz-block__header">
        <span>Margin position</span>
        <span class="muted">${current.toFixed(1)}% current &middot; ${min_margin_pct}% floor &middot; ${target_margin_pct}% target</span>
      </div>
      <div class="meter">
        <div class="meter__track">
          <div class="meter__fill" style="width: ${fillWidth}%; background: var(--status-${severity});"></div>
          <div class="meter__tick" style="left: ${pct(min_margin_pct)}%;"><span>min</span></div>
          <div class="meter__tick" style="left: ${pct(target_margin_pct)}%;"><span>target</span></div>
        </div>
      </div>
    </div>`;
}

function buildDecisionReportHTML(r) {
  return `
    <div class="viz-block">
      <div class="viz-block__header"><span>Decision rationale report</span></div>
      <div class="report">
        <div class="report__item report__item--summary">
          <h4>Decision summary</h4>
          <p>${r.decision_summary}</p>
        </div>
        <div class="report__item">
          <h4>Margin analysis</h4>
          <p>${r.margin_analysis}</p>
        </div>
        <div class="report__item">
          <h4>Lifecycle &amp; inventory considerations</h4>
          <p>${r.lifecycle_analysis}</p>
        </div>
        <div class="report__item">
          <h4>Price change analysis</h4>
          <p>${r.price_change_analysis}</p>
        </div>
        <div class="report__item report__item--recommendation">
          <h4>Recommendation</h4>
          <p>${r.recommendation}</p>
        </div>
      </div>
    </div>`;
}

// ---------- Sidebar collapse (narrow viewports) ----------

const sidebarToggle = document.getElementById("sidebar-toggle");
if (sidebarToggle) {
  sidebarToggle.addEventListener("click", () => {
    document.getElementById("sidebar").classList.toggle("is-open");
  });
}

// ---------- Sidebar expand/collapse (desktop icon-rail vs. labeled), persisted ----------

const SIDEBAR_EXPANDED_KEY = "aeroprice-sidebar-expanded";
const sidebarEl = document.getElementById("sidebar");
if (sidebarEl) {
  if (localStorage.getItem(SIDEBAR_EXPANDED_KEY) === "1") {
    sidebarEl.classList.add("is-expanded");
  }
  const setExpanded = (expanded) => {
    sidebarEl.classList.toggle("is-expanded", expanded);
    localStorage.setItem(SIDEBAR_EXPANDED_KEY, expanded ? "1" : "0");
  };
  document.getElementById("sidebar-expand-pill")?.addEventListener("click", () => setExpanded(true));
  document.getElementById("sidebar-collapse-toggle")?.addEventListener("click", () => setExpanded(false));
}

// ---------- AI status pill: a real reachability check, not a fabricated uptime claim ----------

async function checkAiStatus() {
  const dot = document.querySelector("#ai-status-pill .status-pill__dot");
  const text = document.getElementById("ai-status-text");
  if (!dot || !text) return;

  try {
    const res = await fetch("/api/health");
    if (!res.ok) throw new Error("unhealthy");
    const data = await res.json();
    dot.className = "status-pill__dot status-pill__dot--good";
    text.textContent = "AI System: Operational";
    const modelText = document.getElementById("ai-model-text");
    if (modelText) modelText.textContent = `Model: ${data.model}`;
  } catch (e) {
    dot.className = "status-pill__dot status-pill__dot--critical";
    text.textContent = "AI System: Unreachable";
  }
}

checkAiStatus();

// ---------- Pending-approvals badges (sidebar + topbar bell), one real count from the backend ----------

async function updateSidebarBadge() {
  const sidebarBadge = document.getElementById("sidebar-pending-badge");
  const bellBadge = document.getElementById("topbar-bell-badge");
  if (!sidebarBadge && !bellBadge) return;

  try {
    const res = await fetch("/api/approvals?status=pending");
    const data = await res.json();
    const count = Array.isArray(data) ? data.length : 0;
    [sidebarBadge, bellBadge].forEach((badge) => {
      if (!badge) return;
      if (count > 0) {
        badge.textContent = count;
        badge.hidden = false;
      } else {
        badge.hidden = true;
      }
    });
  } catch (e) {
    if (sidebarBadge) sidebarBadge.hidden = true;
    if (bellBadge) bellBadge.hidden = true;
  }
}

updateSidebarBadge();

// ---------- Toasts (replaces alert()) ----------
// #toast-stack lives in base.html on every page -- this is the only place
// that ever creates a .toast element, so every alert() in the app routes
// through here instead of a native browser dialog.

function showToast(message, variant = "default") {
  const stack = document.getElementById("toast-stack");
  if (!stack) return;
  const el = document.createElement("div");
  el.className = `toast${variant !== "default" ? ` toast--${variant}` : ""}`;
  el.textContent = message;
  stack.appendChild(el);
  setTimeout(() => {
    el.classList.add("toast--leaving");
    setTimeout(() => el.remove(), 200);
  }, 3800);
}

// ---------- Confirm / prompt dialogs (replaces confirm() / prompt()) ----------
// Both resolve the same way native confirm()/prompt() do (false/null on
// cancel) so call sites barely change -- just add `await` -- but the
// overlay/box reuses the app's own panel/btn/field-select styling instead
// of an unstylable native dialog.

function _openDialogOverlay(innerHTML, boxClass = "") {
  const overlay = document.createElement("div");
  overlay.className = "dialog-overlay";
  overlay.innerHTML = `<div class="dialog-box ${boxClass}">${innerHTML}</div>`;
  document.body.appendChild(overlay);
  requestAnimationFrame(() => overlay.classList.add("is-visible"));
  return overlay;
}

function _closeDialogOverlay(overlay) {
  overlay.classList.remove("is-visible");
  setTimeout(() => overlay.remove(), 150);
}

function confirmDialog(message, { okLabel = "Confirm", cancelLabel = "Cancel", danger = false } = {}) {
  return new Promise((resolve) => {
    const overlay = _openDialogOverlay(`
      <p class="dialog-box__message">${message}</p>
      <div class="dialog-box__actions">
        <button class="btn btn--secondary" data-action="cancel">${cancelLabel}</button>
        <button class="btn ${danger ? "btn--reject" : "btn--primary"}" data-action="ok">${okLabel}</button>
      </div>`);

    const finish = (result) => {
      _closeDialogOverlay(overlay);
      resolve(result);
    };
    overlay.querySelector('[data-action="ok"]').addEventListener("click", () => finish(true));
    overlay.querySelector('[data-action="cancel"]').addEventListener("click", () => finish(false));
    overlay.addEventListener("click", (e) => { if (e.target === overlay) finish(false); });
  });
}

function promptDialog(message, { label = "", placeholder = "", required = false } = {}) {
  return new Promise((resolve) => {
    const overlay = _openDialogOverlay(`
      <p class="dialog-box__message">${message}</p>
      ${label ? `<label class="field-label">${label}</label>` : ""}
      <textarea class="field-select" id="dialog-prompt-input" rows="3" placeholder="${placeholder}"></textarea>
      <p class="muted dialog-box__error" id="dialog-prompt-error" hidden>This field is required.</p>
      <div class="dialog-box__actions">
        <button class="btn btn--secondary" data-action="cancel">Cancel</button>
        <button class="btn btn--primary" data-action="ok">Submit</button>
      </div>`);

    const input = overlay.querySelector("#dialog-prompt-input");
    input.focus();
    const finish = (result) => {
      _closeDialogOverlay(overlay);
      resolve(result);
    };
    overlay.querySelector('[data-action="ok"]').addEventListener("click", () => {
      const value = input.value.trim();
      if (required && !value) {
        overlay.querySelector("#dialog-prompt-error").hidden = false;
        return;
      }
      finish(value || null);
    });
    overlay.querySelector('[data-action="cancel"]').addEventListener("click", () => finish(null));
    overlay.addEventListener("click", (e) => { if (e.target === overlay) finish(null); });
  });
}

// ---------- Topbar part search (cross-page -- jumps into Decision History) ----------
// Workspace/History/Approvals each had their own disconnected, page-local
// search. This is the one search box that's always visible, on every page,
// and deep-links straight to a part's full cross-type decision history
// instead of making the user re-type the part number per page.

async function initTopbarSearch() {
  const wrap = document.getElementById("topbar-search");
  if (!wrap) return;
  const input = document.getElementById("topbar-search-input");
  const list = document.getElementById("topbar-search-list");

  let parts = [];
  try {
    parts = await fetch("/api/parts").then((r) => r.json());
  } catch (e) {
    return; // search is a convenience, not critical -- fail quiet
  }

  const goToPart = (partNumber) => {
    window.location.href = `/history?part=${encodeURIComponent(partNumber)}`;
  };

  input.addEventListener("input", () => {
    const needle = input.value.trim().toLowerCase();
    if (!needle) {
      list.hidden = true;
      return;
    }
    const matches = parts
      .filter((p) => p.part_number.toLowerCase().includes(needle) || p.description.toLowerCase().includes(needle))
      .slice(0, 8);
    list.innerHTML = matches.length
      ? matches.map((p) => `<li data-part-number="${p.part_number}"><span>${p.part_number}</span><span class="muted">${p.description}</span></li>`).join("")
      : `<li class="topbar-search__empty muted">No matching parts</li>`;
    list.hidden = false;
    list.querySelectorAll("li[data-part-number]").forEach((li) => {
      li.addEventListener("click", () => goToPart(li.dataset.partNumber));
    });
  });

  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && input.value.trim()) goToPart(input.value.trim());
  });

  document.addEventListener("click", (e) => {
    if (!wrap.contains(e.target)) list.hidden = true;
  });
}

initTopbarSearch();

// ---------- Logout ----------

const logoutBtn = document.getElementById("logout-btn");
if (logoutBtn) {
  logoutBtn.addEventListener("click", async () => {
    await fetch("/api/logout", { method: "POST" });
    window.location.href = "/login";
  });
}
