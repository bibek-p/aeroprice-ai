// Decision History page: audit trail table with client-side search and
// decision filter. Uses currency()/dateTime() from shared.js.

let allRecords = [];
let activeDecisionFilter = "";

// Mirrors the request-type badge already shown in the Approval Queue
// (approvals.js's REQUEST_TYPE_LABELS) -- History had no equivalent, so a
// pricing_query/pricing_update row looked identical to an ordinary
// part_pricing decision.
const HISTORY_TYPE_LABELS = {
  part_pricing: "Part pricing",
  pricing_query: "Pricing query",
  pricing_update: "Pricing update",
  pricing_information: "Information",
};

async function loadAuditLog() {
  const res = await fetch("/api/audit-log");
  allRecords = await res.json();

  // Deep-link from the topbar search (shared.js) -- jumping here with
  // ?part=XYZ prefills the search instead of making the user re-type it.
  const partParam = new URLSearchParams(window.location.search).get("part");
  if (partParam) document.getElementById("history-search").value = partParam;

  renderHistoryTable();
}

function renderHistoryTable() {
  const needle = document.getElementById("history-search").value.trim().toLowerCase();

  const filtered = allRecords.filter((r) => {
    const matchesSearch = !needle || r.part_number.toLowerCase().includes(needle);
    const matchesDecision = !activeDecisionFilter || r.decision === activeDecisionFilter;
    return matchesSearch && matchesDecision;
  });

  document.getElementById("audit-count").textContent =
    `${filtered.length} of ${allRecords.length} decision(s)`;

  const tbody = document.getElementById("audit-table-body");
  const emptyState = document.getElementById("history-empty");

  if (filtered.length === 0) {
    tbody.innerHTML = "";
    emptyState.hidden = allRecords.length === 0 ? true : false;
    emptyState.querySelector("p").textContent =
      allRecords.length === 0 ? "No decisions logged yet." : "No decisions match this filter.";
    emptyState.hidden = false;
    return;
  }
  emptyState.hidden = true;

  tbody.innerHTML = filtered
    .map((r) => {
      // Pricing Information records (escalation-% lookups) aren't pricing
      // decisions -- no price was recommended -- so they get their own row
      // shape instead of reusing current/recommended price columns.
      const typeLabel = HISTORY_TYPE_LABELS[r.request_type] || "Part pricing";
      const typeChipHTML = `<span class="chip chip--good">${typeLabel}</span>`;

      if (r.request_type === "pricing_information") {
        return `
          <tr>
            <td>${dateTime(r.timestamp)}</td>
            <td>${r.part_number}</td>
            <td>${typeChipHTML}</td>
            <td>&mdash;</td>
            <td colspan="2">Escalation: ${r.escalation_pct != null ? r.escalation_pct + "%" : "no data"} (${r.part_count} parts)</td>
            <td>&mdash;</td>
            <td>${r.duration_seconds}s</td>
          </tr>`;
      }

      const isAutoApproved = r.decision === "AUTO_APPROVED";
      const chipClass = isAutoApproved ? "chip--good" : "chip--warning";
      const chipLabel = isAutoApproved ? "Auto-approved" : "Pending approval";
      return `
        <tr>
          <td>${dateTime(r.timestamp)}</td>
          <td>${r.part_number}</td>
          <td>${typeChipHTML}</td>
          <td><span class="chip ${chipClass}">${chipLabel}</span></td>
          <td>${currency(r.current_list_price)}</td>
          <td>${currency(r.recommended_price)}</td>
          <td>${r.flags.length}</td>
          <td>${r.duration_seconds}s</td>
        </tr>`;
    })
    .join("");
}

document.getElementById("history-search").addEventListener("input", renderHistoryTable);

document.querySelectorAll("#history-filters .filter-tab").forEach((tab) => {
  tab.addEventListener("click", () => {
    document.querySelectorAll("#history-filters .filter-tab").forEach((t) => t.classList.remove("is-active"));
    tab.classList.add("is-active");
    activeDecisionFilter = tab.dataset.decision;
    renderHistoryTable();
  });
});

loadAuditLog();
