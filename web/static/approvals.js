// Approval Queue page: list pending/approved/rejected decisions and let a
// pricing leader actually approve or reject them. Real mutation against
// the backend (agents/approvals_store.py) -- nothing here is simulated.

let activeStatusFilter = "pending";
let lastRecords = [];

async function loadApprovals() {
  const url = activeStatusFilter ? `/api/approvals?status=${activeStatusFilter}` : "/api/approvals";
  const res = await fetch(url);
  const records = await res.json();
  renderApprovals(records);
}

function renderApprovals(records) {
  lastRecords = records;
  const container = document.getElementById("approvals-list");
  const emptyState = document.getElementById("approvals-empty");
  document.getElementById("approvals-count").textContent = `${records.length} decision(s)`;

  if (records.length === 0) {
    container.innerHTML = "";
    emptyState.hidden = false;
    return;
  }
  emptyState.hidden = true;

  container.innerHTML = records.map(buildApprovalCardHTML).join("");

  container.querySelectorAll("[data-action]").forEach((btn) => {
    btn.addEventListener("click", () => handleReviewAction(btn.dataset.requestId, btn.dataset.action));
  });
  container.querySelectorAll("[data-view-request-id]").forEach((btn) => {
    btn.addEventListener("click", () => openFullOverviewModal(btn.dataset.viewRequestId));
  });

  focusRequestedCard();
}

function focusRequestedCard() {
  const focusId = new URLSearchParams(window.location.search).get("focus");
  if (!focusId) return;
  const el = document.getElementById(`approval-${focusId}`);
  if (!el) return;
  el.scrollIntoView({ behavior: "smooth", block: "center" });
  el.classList.add("is-focused");
  setTimeout(() => el.classList.remove("is-focused"), 2200);
}

const REQUEST_TYPE_LABELS = {
  part_pricing: null, // the default/original flow -- no badge needed
  pricing_query: "Pricing query",
  pricing_update: "Pricing update",
};

function buildApprovalCardHTML(r) {
  const status = r.review.status;
  const arrow = r.price_change_pct >= 0 ? "↑" : "↓";

  const statusBadge = {
    pending: '<span class="badge badge--warning">Pending review</span>',
    approved: '<span class="badge badge--good">Approved</span>',
    rejected: '<span class="badge badge--critical">Rejected</span>',
  }[status];

  const typeLabel = REQUEST_TYPE_LABELS[r.request_type];
  const typeBadgeHTML = typeLabel ? `<span class="badge badge--good" style="margin-left:6px;">${typeLabel}</span>` : "";

  const narrativeHTML =
    r.request_type === "pricing_query"
      ? `<p class="approval-card__summary"><strong>Question:</strong> ${r.requester_note}</p>
         <p class="approval-card__summary">${r.narrative}</p>`
      : r.request_type === "pricing_update"
      ? `<p class="approval-card__summary">${r.narrative}</p>`
      : "";

  // Same alternates/supersession data the Workspace result card shows --
  // surfaced here too since this is where the pricing leader actually
  // decides, and "this part was superseded" is often the deciding factor.
  const refRowsHTML = (list) =>
    list.map((p) => `<li>${p.part_number} &mdash; ${p.description || ""} (${currency(p.current_list_price)})</li>`).join("");
  const alternatesHTML =
    (r.request_type === "pricing_query" || r.request_type === "pricing_update") &&
    ((r.superseded_by && r.superseded_by.length) || (r.alternates && r.alternates.length))
      ? `${r.superseded_by && r.superseded_by.length ? `<p class="approval-card__summary"><strong>⚠ Superseded by:</strong></p><ul class="flags">${refRowsHTML(r.superseded_by)}</ul>` : ""}
         ${r.alternates && r.alternates.length ? `<p class="approval-card__summary"><strong>Alternates:</strong></p><ul class="flags">${refRowsHTML(r.alternates)}</ul>` : ""}`
      : "";

  const actionsHTML =
    status === "pending"
      ? `
      <div class="approval-card__actions">
        <button class="btn btn--approve" data-request-id="${r.request_id}" data-action="approve">Approve</button>
        <button class="btn btn--reject" data-request-id="${r.request_id}" data-action="reject">Reject</button>
      </div>`
      : `
      <p class="muted approval-card__reviewed">
        ${status === "approved" ? "Approved" : "Rejected"} ${dateTime(r.review.reviewed_at)}${
          r.review.reviewer_note ? ` &mdash; &ldquo;${r.review.reviewer_note}&rdquo;` : ""
        }
      </p>`;

  const flagsHTML =
    r.flags && r.flags.length > 0
      ? `<ul class="flags">${r.flags.map((f) => `<li>${f}</li>`).join("")}</ul>`
      : "";

  return `
    <article class="approval-card" id="approval-${r.request_id}">
      <div class="approval-card__head">
        <div>
          <h3>${r.part_number}</h3>
          <p class="muted">${r.description} &middot; ${r.category} &middot; ${r.lifecycle_status}</p>
          <p class="muted" style="font-size:0.7rem;">Request ${r.request_id.slice(0, 8)}</p>
        </div>
        <div>${statusBadge}${typeBadgeHTML}</div>
      </div>
      <div class="approval-card__prices">
        <span>${currency(r.current_list_price)} &rarr; <strong>${currency(r.recommended_price)}</strong></span>
        <span class="muted">${arrow} ${Math.abs(r.price_change_pct).toFixed(1)}%</span>
        <span class="muted">Submitted ${dateTime(r.timestamp)}</span>
      </div>
      ${flagsHTML}
      <p class="approval-card__summary">${r.decision_summary}</p>
      ${narrativeHTML}
      ${alternatesHTML}
      <button class="btn btn--secondary approval-card__view-btn" data-view-request-id="${r.request_id}">View full overview</button>
      ${actionsHTML}
    </article>`;
}

// ---------- "View full overview" modal ----------
// Approving/rejecting straight off the condensed card summary wasn't
// enough context for a real decision -- this reuses the exact same
// margin meter / decision rationale report the Workspace result card
// shows (via the shared.js helpers), so the pricing leader sees everything
// the AI saw before acting, not just the three-line summary.

function openFullOverviewModal(requestId) {
  const r = lastRecords.find((x) => x.request_id === requestId);
  if (!r) return;

  const overlay = _openDialogOverlay(buildFullOverviewHTML(r), "dialog-box--wide");
  overlay.querySelector(".dialog-box__close").addEventListener("click", () => _closeDialogOverlay(overlay));
  overlay.addEventListener("click", (e) => { if (e.target === overlay) _closeDialogOverlay(overlay); });

  if (r.review.status === "pending") {
    overlay.querySelector('[data-action="approve"]')?.addEventListener("click", async () => {
      _closeDialogOverlay(overlay);
      await handleReviewAction(r.request_id, "approve");
    });
    overlay.querySelector('[data-action="reject"]')?.addEventListener("click", async () => {
      _closeDialogOverlay(overlay);
      await handleReviewAction(r.request_id, "reject");
    });
  }
}

function buildFullOverviewHTML(r) {
  const actionsHTML =
    r.review.status === "pending"
      ? `<div class="approval-card__actions" style="margin-top:16px;">
          <button class="btn btn--approve" data-action="approve">Approve</button>
          <button class="btn btn--reject" data-action="reject">Reject</button>
        </div>`
      : `<p class="muted approval-card__reviewed" style="margin-top:16px;">
          ${r.review.status === "approved" ? "Approved" : "Rejected"} ${dateTime(r.review.reviewed_at)}${
            r.review.reviewer_note ? ` &mdash; &ldquo;${r.review.reviewer_note}&rdquo;` : ""
          }
        </p>`;

  const header = `
    <button class="dialog-box__close" aria-label="Close">&times;</button>
    <div class="result-head">
      <div>
        <h2>${r.part_number}</h2>
        <p class="muted">${r.description || ""} &middot; ${r.category || ""} &middot; ${r.lifecycle_status || ""}</p>
      </div>
    </div>`;

  if (r.request_type === "pricing_query" || r.request_type === "pricing_update") {
    const refRowsHTML = (list) =>
      list.map((p) => `<li>${p.part_number} &mdash; ${p.description || ""} (${currency(p.current_list_price)})</li>`).join("");
    const refsHTML = `
      ${r.superseded_by && r.superseded_by.length ? `<div class="viz-block viz-block--highlight"><div class="viz-block__header"><span>&#9888; Superseded by</span></div><ul class="flags">${refRowsHTML(r.superseded_by)}</ul></div>` : ""}
      ${r.alternates && r.alternates.length ? `<div class="viz-block"><div class="viz-block__header"><span>Alternate parts</span></div><ul class="flags">${refRowsHTML(r.alternates)}</ul></div>` : ""}`;

    const bodyHTML =
      r.request_type === "pricing_query"
        ? `<div class="viz-block"><div class="viz-block__header"><span>Question</span></div><p class="narrative">${r.requester_note}</p></div>
           <div class="viz-block viz-block--highlight"><div class="viz-block__header"><span>Investigation note</span></div><p class="narrative">${r.narrative}</p></div>`
        : `<div class="stat-row">
             <div class="stat-tile"><span class="stat-tile__label">Current price</span><span class="stat-tile__value">${currency(r.current_list_price)}</span></div>
             <div class="stat-tile stat-tile--focal"><span class="stat-tile__label">Requested price</span><span class="stat-tile__value">${currency(r.requested_price)}</span></div>
             <div class="stat-tile"><span class="stat-tile__label">Implied margin</span><span class="stat-tile__value">${r.implied_margin_pct != null ? r.implied_margin_pct + "%" : "—"}</span></div>
           </div>
           <div class="viz-block viz-block--highlight"><div class="viz-block__header"><span>Summary</span></div><p class="narrative">${r.narrative}</p></div>`;

    return `${header}${bodyHTML}${refsHTML}${actionsHTML}`;
  }

  // part_pricing -- the full report, identical to the Workspace result card.
  const severity = marginSeverity(r.current_margin_pct, r.thresholds);
  const arrow = r.price_change_pct >= 0 ? "↑" : "↓";
  const flagsHTML =
    r.flags && r.flags.length > 0
      ? `<div class="viz-block"><div class="viz-block__header"><span>Flags</span></div><ul class="flags">${r.flags.map((f) => `<li>${f}</li>`).join("")}</ul></div>`
      : "";
  const approvalHTML = r.approval_request
    ? `<div class="viz-block viz-block--highlight"><div class="viz-block__header"><span>Approval request drafted for pricing leader</span></div><p class="narrative">${r.approval_request}</p></div>`
    : "";

  return `
    ${header}
    <div class="stat-row">
      <div class="stat-tile"><span class="stat-tile__label">Current price</span><span class="stat-tile__value">${currency(r.current_list_price)}</span></div>
      <div class="stat-tile stat-tile--focal">
        <span class="stat-tile__label">AI recommended price</span>
        <span class="stat-tile__value">${currency(r.recommended_price)}</span>
        <span class="stat-tile__delta">${arrow} ${Math.abs(r.price_change_pct).toFixed(1)}% vs current</span>
      </div>
      <div class="stat-tile"><span class="stat-tile__label">Current margin</span><span class="stat-tile__value stat-tile__value--${severity}">${r.current_margin_pct.toFixed(1)}%</span></div>
    </div>
    ${buildRecommendedMarginHTML(r)}
    ${buildMarginMeterHTML(r, severity)}
    ${flagsHTML}
    ${buildDecisionReportHTML(r)}
    ${approvalHTML}
    ${actionsHTML}`;
}

async function handleReviewAction(requestId, action) {
  const verb = action === "approve" ? "approve" : "reject";

  let note = null;
  if (action === "reject") {
    // Rejections require a reason -- this is an audit trail a pricing
    // leader may need to explain later, so "reject with no note" isn't
    // allowed the way it was with the old optional prompt().
    note = await promptDialog("Why are you rejecting this pricing recommendation?", {
      label: "Reason for rejection (required)",
      placeholder: "e.g. margin assumption looks wrong, needs re-pricing against latest cost data",
      required: true,
    });
    if (note === null) return; // cancelled
  } else {
    const confirmed = await confirmDialog("Approve this pricing recommendation?", { okLabel: "Approve" });
    if (!confirmed) return;
  }

  const res = await fetch(`/api/approvals/${requestId}/${action}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ note }),
  });

  if (!res.ok) {
    showToast("Failed to update review status.", "critical");
    return;
  }

  showToast(action === "approve" ? "Approved." : "Rejected.", action === "approve" ? "good" : "critical");
  await loadApprovals();
  if (typeof updateSidebarBadge === "function") updateSidebarBadge();
}

document.querySelectorAll("#approval-filters .filter-tab").forEach((tab) => {
  tab.addEventListener("click", () => {
    document.querySelectorAll("#approval-filters .filter-tab").forEach((t) => t.classList.remove("is-active"));
    tab.classList.add("is-active");
    activeStatusFilter = tab.dataset.status;
    loadApprovals();
  });
});

loadApprovals();
