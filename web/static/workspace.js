// Pricing Workspace page: part search, the live agent-flow pipeline, and
// result cards. Uses currency(), dateTime(), marginSeverity() from shared.js.

let parts = [];
const selectedParts = new Set(); // insertion order preserved

// ---------- Part combobox (multi-select) ----------

async function loadParts() {
  const res = await fetch("/api/parts");
  parts = await res.json();

  const searchInput = document.getElementById("part-search");
  searchInput.addEventListener("focus", () => renderComboboxList(searchInput.value));
  searchInput.addEventListener("input", () => renderComboboxList(searchInput.value));

  document.addEventListener("click", (e) => {
    if (!document.getElementById("part-combobox").contains(e.target)) {
      hideComboboxList();
    }
  });

  const optionsHTML = parts.map((p) => `<option value="${p.part_number}">${p.part_number} -- ${p.description}</option>`).join("");
  document.getElementById("query-part").innerHTML = optionsHTML;
  document.getElementById("update-part").innerHTML = optionsHTML;
}

// ---------- Request type tabs ----------

const REQUEST_TYPES = ["part_pricing", "pricing_information", "pricing_query", "pricing_update"];

document.querySelectorAll("#request-type-tabs .filter-tab").forEach((tab) => {
  tab.addEventListener("click", () => {
    document.querySelectorAll("#request-type-tabs .filter-tab").forEach((t) => t.classList.remove("is-active"));
    tab.classList.add("is-active");
    REQUEST_TYPES.forEach((type) => {
      document.getElementById(`form-${type}`).hidden = type !== tab.dataset.type;
    });
  });
});

async function loadSegmentsAndEngineModels() {
  const [segments, engineModels] = await Promise.all([
    fetch("/api/segments").then((r) => (r.ok ? r.json() : [])).catch(() => []),
    fetch("/api/engine-models").then((r) => r.json()),
  ]);
  const segmentSelect = document.getElementById("info-segment");
  segments.forEach((s) => segmentSelect.insertAdjacentHTML("beforeend", `<option value="${s}">${s}</option>`));
  const engineSelect = document.getElementById("info-engine-model");
  engineModels.forEach((m) => engineSelect.insertAdjacentHTML("beforeend", `<option value="${m.code}">${m.code}</option>`));
}

// ---------- Simple step progress (for the 3 new request types, which don't
// share the part-pricing pipeline's fixed agent list) ----------

function showSimpleFlow(label) {
  document.getElementById("agent-flow-simple").hidden = false;
  document.getElementById("agent-flow-simple-label").textContent = label;
  document.getElementById("agent-flow-simple-steps").innerHTML = "";
}

function hideSimpleFlow() {
  document.getElementById("agent-flow-simple").hidden = true;
}

function updateSimpleFlowStep(agent, status) {
  const list = document.getElementById("agent-flow-simple-steps");
  let item = list.querySelector(`[data-agent="${agent}"]`);
  if (!item) {
    list.insertAdjacentHTML("beforeend", `<li data-agent="${agent}"><span class="agent-flow-simple__dot"></span><span class="agent-flow-simple__name">${agent}</span></li>`);
    item = list.querySelector(`[data-agent="${agent}"]`);
  }
  item.className = status;
}

function runRequestStreamWithProgress(url) {
  return new Promise((resolve, reject) => {
    const es = new EventSource(url);
    let pipelineRunId = null;
    es.onmessage = (event) => {
      const data = JSON.parse(event.data);
      if (data.pipeline_run_id) pipelineRunId = data.pipeline_run_id;
      if (data.type === "step_start") {
        updateSimpleFlowStep(data.agent, "is-active");
      } else if (data.type === "step_done") {
        updateSimpleFlowStep(data.agent, "is-done");
      } else if (data.type === "result") {
        es.close();
        resolve(data.data);
      } else if (data.type === "error") {
        es.close();
        reject(new Error(data.message));
      }
    };
    es.onerror = async () => {
      es.close();
      const recovered = pipelineRunId ? await recoverResultFromAuditLog(pipelineRunId) : null;
      if (recovered) {
        showToast("Connection dropped, but the request had already finished -- recovered the result.", "default");
        resolve(recovered);
        return;
      }
      reject(new Error("Connection to server lost"));
    };
  });
}

async function submitEscalationLookup() {
  const segment = document.getElementById("info-segment").value;
  const engineModel = document.getElementById("info-engine-model").value;
  const button = document.getElementById("info-button");
  const container = document.getElementById("results-container");

  button.disabled = true;
  document.getElementById("empty-state").hidden = true;
  container.innerHTML = "";
  showSimpleFlow(segment || engineModel || "catalog-wide");

  try {
    const params = new URLSearchParams({ request_type: "pricing_information" });
    if (segment) params.set("segment", segment);
    if (engineModel) params.set("engine_model", engineModel);
    const result = await runRequestStreamWithProgress(`/api/request-stream?${params}`);
    container.insertAdjacentHTML("beforeend", buildEscalationCardHTML(result));
  } catch (e) {
    container.insertAdjacentHTML("beforeend", `<div class="result-card result-card--error">${e.message}</div>`);
  }
  hideSimpleFlow();
  button.disabled = false;
}

async function submitPricingQuery() {
  const partNumber = document.getElementById("query-part").value;
  const question = document.getElementById("query-question").value.trim();
  if (!partNumber || !question) {
    showToast("Select a part and enter your question.", "critical");
    return;
  }
  const button = document.getElementById("query-button");
  const container = document.getElementById("results-container");

  button.disabled = true;
  document.getElementById("empty-state").hidden = true;
  container.innerHTML = "";
  showSimpleFlow(`Pricing query: ${partNumber}`);

  try {
    const params = new URLSearchParams({ request_type: "pricing_query", part_number: partNumber, question });
    const result = await runRequestStreamWithProgress(`/api/request-stream?${params}`);
    container.insertAdjacentHTML("beforeend", buildQueryCardHTML(result));
    document.getElementById("query-question").value = "";
  } catch (e) {
    container.insertAdjacentHTML("beforeend", `<div class="result-card result-card--error">${e.message}</div>`);
  }
  hideSimpleFlow();
  button.disabled = false;
  if (typeof updateSidebarBadge === "function") updateSidebarBadge();
}

async function submitPricingUpdate() {
  const partNumber = document.getElementById("update-part").value;
  const requestedPrice = document.getElementById("update-price").value;
  const note = document.getElementById("update-note").value.trim();
  if (!partNumber || !requestedPrice) {
    showToast("Select a part and enter a requested price.", "critical");
    return;
  }
  const button = document.getElementById("update-button");
  const container = document.getElementById("results-container");

  button.disabled = true;
  document.getElementById("empty-state").hidden = true;
  container.innerHTML = "";
  showSimpleFlow(`Pricing update: ${partNumber}`);

  try {
    const params = new URLSearchParams({ request_type: "pricing_update", part_number: partNumber, requested_price: requestedPrice, note });
    const result = await runRequestStreamWithProgress(`/api/request-stream?${params}`);
    container.insertAdjacentHTML("beforeend", buildUpdateCardHTML(result));
    document.getElementById("update-price").value = "";
    document.getElementById("update-note").value = "";
  } catch (e) {
    container.insertAdjacentHTML("beforeend", `<div class="result-card result-card--error">${e.message}</div>`);
  }
  hideSimpleFlow();
  button.disabled = false;
  if (typeof updateSidebarBadge === "function") updateSidebarBadge();
}

function buildEscalationCardHTML(r) {
  const label = r.segment || r.engine_model || "Catalog-wide";
  const value = r.escalation_pct != null ? `${r.escalation_pct}%` : "No data";
  const breakdown = r.breakdown || [];

  const breakdownHTML = breakdown.length
    ? `<div class="viz-block">
        <div class="viz-block__header"><span>Per-part breakdown</span><span class="muted">highest to lowest escalation</span></div>
        ${breakdown
          .map(
            (p) => `
          <div class="part-ref-row">
            <span class="part-ref-row__number">${p.part_number}</span>
            <span class="muted">${p.description || ""}</span>
            <span class="muted">${currency(p.first_year_price)} &rarr; ${currency(p.last_year_price)}</span>
            <span class="part-ref-row__price">${p.escalation_pct}%</span>
          </div>`
          )
          .join("")}
      </div>`
    : "";

  return `
    <article class="result-card">
      <div class="result-head">
        <div><h2>${label}</h2><p class="muted">Escalation % &middot; ${r.part_count} part(s) in scope</p></div>
        <span class="badge badge--good">Information</span>
      </div>
      <div class="stat-row">
        <div class="stat-tile stat-tile--focal">
          <span class="stat-tile__label">Average year-over-year escalation</span>
          <span class="stat-tile__value">${value}</span>
        </div>
      </div>
      <div class="viz-block viz-block--highlight">
        <div class="viz-block__header"><span>What this means</span></div>
        <p class="narrative">${r.narrative || ""}</p>
      </div>
      ${breakdownHTML}
      <p class="muted">Computed from real 3-year list-price history across every matching part &mdash; not a stored or estimated rate.</p>
    </article>`;
}

function buildQueryCardHTML(r) {
  return `
    <article class="result-card">
      <div class="result-head">
        <div><h2>${r.part_number}</h2><p class="muted">${r.description || ""} &middot; ${r.category || ""}</p></div>
        <span class="badge badge--warning">Pending human review</span>
      </div>
      <div class="viz-block">
        <div class="viz-block__header"><span>Your question</span></div>
        <p class="narrative">${r.requester_note}</p>
      </div>
      <div class="viz-block viz-block--highlight">
        <div class="viz-block__header"><span>Investigation note for pricing leader</span></div>
        <p class="narrative">${r.narrative}</p>
      </div>
      ${buildAlternatesSupersessionHTML(r)}
      <p class="muted">This query always routes to a pricing leader &mdash; see the Approval Queue for the outcome.</p>
    </article>`;
}

function buildUpdateCardHTML(r) {
  const arrow = r.price_change_pct >= 0 ? "↑" : "↓";
  return `
    <article class="result-card">
      <div class="result-head">
        <div><h2>${r.part_number}</h2><p class="muted">${r.description || ""} &middot; ${r.category || ""}</p></div>
        <span class="badge badge--warning">Pending human review</span>
      </div>
      <div class="stat-row">
        <div class="stat-tile">
          <span class="stat-tile__label">Current price</span>
          <span class="stat-tile__value">${currency(r.current_list_price)}</span>
        </div>
        <div class="stat-tile stat-tile--focal">
          <span class="stat-tile__label">Requested price</span>
          <span class="stat-tile__value">${currency(r.requested_price)}</span>
          <span class="stat-tile__delta">${arrow} ${Math.abs(r.price_change_pct).toFixed(1)}% vs current</span>
        </div>
        <div class="stat-tile">
          <span class="stat-tile__label">Implied margin</span>
          <span class="stat-tile__value">${r.implied_margin_pct != null ? r.implied_margin_pct + "%" : "—"}</span>
        </div>
      </div>
      <div class="viz-block viz-block--highlight">
        <div class="viz-block__header"><span>Summary for pricing leader</span></div>
        <p class="narrative">${r.narrative}</p>
      </div>
      ${buildAlternatesSupersessionHTML(r)}
      <p class="muted">This is a TEMPORARY price request &mdash; it only takes effect once a pricing leader approves it in the Approval Queue.</p>
    </article>`;
}

// Shared by the Pricing Query and Pricing Update result cards -- surfaces
// get_alternates()/get_supersessions() data so "why isn't this part showing
// a current price" has a direct, actionable answer (it's superseded by X)
// instead of only a generic investigation note.
function buildAlternatesSupersessionHTML(r) {
  const supersededBy = r.superseded_by || [];
  const alternates = r.alternates || [];
  if (supersededBy.length === 0 && alternates.length === 0) return "";

  const rowHTML = (p) => `
    <div class="part-ref-row">
      <span class="part-ref-row__number">${p.part_number}</span>
      <span class="muted">${p.description || ""}</span>
      <span class="part-ref-row__price">${p.current_list_price != null ? currency(p.current_list_price) : "—"}</span>
    </div>`;

  const supersededHTML = supersededBy.length
    ? `<div class="viz-block viz-block--highlight">
        <div class="viz-block__header"><span>⚠ Superseded by</span></div>
        <p class="muted" style="margin-top:0;">This part has been replaced by a newer configuration -- likely why it isn't showing a current price.</p>
        ${supersededBy.map(rowHTML).join("")}
      </div>`
    : "";

  const alternatesHTML = alternates.length
    ? `<div class="viz-block">
        <div class="viz-block__header"><span>Alternate parts</span></div>
        ${alternates.map(rowHTML).join("")}
      </div>`
    : "";

  return supersededHTML + alternatesHTML;
}

function renderComboboxList(filterText) {
  const list = document.getElementById("part-list");
  const needle = filterText.trim().toLowerCase();

  const matches = parts.filter(
    (p) =>
      !selectedParts.has(p.part_number) &&
      (p.part_number.toLowerCase().includes(needle) || p.description.toLowerCase().includes(needle))
  );

  if (matches.length === 0) {
    list.innerHTML = `<li class="combobox__empty">No matching parts</li>`;
  } else {
    list.innerHTML = matches
      .map(
        (p) => `
        <li class="combobox__item" data-part-number="${p.part_number}">
          <span class="combobox__item-number">${p.part_number}</span>
          <span class="combobox__item-desc">${p.description}</span>
        </li>`
      )
      .join("");

    list.querySelectorAll(".combobox__item").forEach((item) => {
      item.addEventListener("click", () => addPart(item.dataset.partNumber));
    });
  }

  list.hidden = false;
}

function hideComboboxList() {
  document.getElementById("part-list").hidden = true;
}

function addPart(partNumber) {
  selectedParts.add(partNumber);
  const searchInput = document.getElementById("part-search");
  searchInput.value = "";
  searchInput.focus();
  hideComboboxList();
  renderSelectedChips();
}

function removePart(partNumber) {
  selectedParts.delete(partNumber);
  renderSelectedChips();
}

function renderSelectedChips() {
  const row = document.getElementById("selected-chips");
  row.innerHTML = Array.from(selectedParts)
    .map(
      (pn) => `
      <span class="chip-removable" data-part-number="${pn}">
        ${pn}
        <button type="button" aria-label="Remove ${pn}">&times;</button>
      </span>`
    )
    .join("");

  row.querySelectorAll(".chip-removable button").forEach((btn) => {
    btn.addEventListener("click", () => removePart(btn.parentElement.dataset.partNumber));
  });

  const button = document.getElementById("run-button");
  const n = selectedParts.size;
  button.disabled = n === 0;
  button.textContent = n > 1 ? `Run AI pricing analysis (${n})` : "Run AI pricing analysis";
}

// ---------- Live agent flow (node-graph pipeline, which agent is working now) ----------

const ALL_FLOW_NODES = [
  "Enterprise Data Retrieval Agent",
  "Inventory & Shipability Agent",
  "Cost & Margin Agent",
  "Pricing Strategy Agent",
  "Decision Gate",
  "Approval Agent",
];

function showAgentFlow(partNumber, current, total) {
  document.getElementById("agent-flow").hidden = false;
  document.getElementById("agent-flow-part").textContent =
    total > 1 ? `Processing ${current} of ${total}: ${partNumber}` : `Processing ${partNumber}`;

  // Reset every node to pending, and hide the Approval node/arrow until (and
  // unless) this part's pipeline actually reaches it.
  ALL_FLOW_NODES.forEach((agent) => {
    const node = document.querySelector(`.flow__node[data-node="${agent}"]`);
    if (node) node.className = node.classList.contains("flow__node--mini") ? "flow__node flow__node--mini" : "flow__node";
  });
  document.getElementById("flow-node-approval").hidden = true;
  document.getElementById("flow-arrow-approval").hidden = true;
}

function hideAgentFlow() {
  document.getElementById("agent-flow").hidden = true;
}

function setFlowNodeState(agent, state) {
  if (agent === "Approval Agent") {
    document.getElementById("flow-node-approval").hidden = false;
    document.getElementById("flow-arrow-approval").hidden = false;
  }
  const node = document.querySelector(`.flow__node[data-node="${agent}"]`);
  if (!node) return;
  const base = node.classList.contains("flow__node--mini") ? "flow__node flow__node--mini" : "flow__node";
  node.className = `${base} ${state}`;
}

// Decision Gate is plain Python with no LLM call -- it resolves in
// microseconds, so without a floor its node would flip straight to "done"
// and never visibly pulse. This minimum keeps every step perceivable; it's
// a no-op for the LLM-backed agents, which already take well over this long.
const MIN_STEP_VISIBLE_MS = 700;
const stepStartedAt = {};

// Wraps the SSE stream for one part in a Promise so the batch loop below can
// just `await` it like a normal request -- the live flow diagram updates as
// a side effect of the step_start/step_done events along the way.
function runSingleRequestWithProgress(partNumber) {
  return new Promise((resolve, reject) => {
    const es = new EventSource(`/api/price-request-stream?part_number=${encodeURIComponent(partNumber)}`);
    let pipelineRunId = null;

    // Tracks the in-flight "flip this node to is-done" delay for whichever
    // step finished most recently. The result/error handler below awaits it
    // before resolving -- without that, "result" (which the server sends
    // right after the last step_done) can arrive and resolve this promise
    // while that last node's artificial pause is still pending, so the
    // batch loop moves on and the viewer never actually sees it finish.
    let pendingStepDelay = Promise.resolve();

    es.onmessage = async (event) => {
      const data = JSON.parse(event.data);
      if (data.pipeline_run_id) pipelineRunId = data.pipeline_run_id;
      if (data.type === "step_start") {
        stepStartedAt[data.agent] = Date.now();
        setFlowNodeState(data.agent, "is-active");
      } else if (data.type === "step_done") {
        const elapsed = Date.now() - (stepStartedAt[data.agent] ?? Date.now());
        const remaining = MIN_STEP_VISIBLE_MS - elapsed;
        pendingStepDelay =
          remaining > 0
            ? new Promise((r) => setTimeout(r, remaining)).then(() => setFlowNodeState(data.agent, "is-done"))
            : Promise.resolve(setFlowNodeState(data.agent, "is-done"));
      } else if (data.type === "result") {
        await pendingStepDelay;
        es.close();
        resolve(data.data);
      } else if (data.type === "error") {
        await pendingStepDelay;
        es.close();
        reject(new Error(data.message));
      }
    };

    es.onerror = async () => {
      es.close();
      // The connection can drop (flaky local network/proxy/antivirus) even
      // after the server has already finished the work and logged the
      // decision -- confirmed by server logs showing full completion for
      // requests the UI reported as "failed". Before giving up, check
      // whether that already happened instead of discarding a real result.
      const recovered = pipelineRunId ? await recoverResultFromAuditLog(pipelineRunId) : null;
      if (recovered) {
        showToast("Connection dropped, but the request had already finished -- recovered the result.", "default");
        resolve(recovered);
        return;
      }
      reject(new Error("Connection to server lost"));
    };
  });
}

// Looks up a request_id that may have finished server-side after the
// client's EventSource connection dropped. Short retries (not one shot)
// because the server can still be a second or two from calling
// log_decision() at the exact moment the client sees the connection error.
// Uses /api/decisions/<id> (not /api/audit-log) since this must work for
// the approver role too, which /api/audit-log blocks.
async function recoverResultFromAuditLog(requestId, attempts = 5, delayMs = 1000) {
  for (let i = 0; i < attempts; i++) {
    try {
      const res = await fetch(`/api/decisions/${encodeURIComponent(requestId)}`);
      if (res.ok) return await res.json();
    } catch (e) {
      // ignore and retry
    }
    await new Promise((r) => setTimeout(r, delayMs));
  }
  return null;
}

// ---------- Running requests (sequential batch) ----------

let batchCancelRequested = false;

async function runPricingRequests() {
  const partNumbers = Array.from(selectedParts);
  if (partNumbers.length === 0) return;

  const button = document.getElementById("run-button");
  const container = document.getElementById("results-container");
  const cancelButton = document.getElementById("cancel-batch-button");

  button.disabled = true;
  document.getElementById("empty-state").hidden = true;
  container.innerHTML = "";
  batchCancelRequested = false;

  // Only show the stop control for multi-part batches -- a single part
  // already finishes in ~10s, a stop button for that case is just noise.
  cancelButton.hidden = partNumbers.length <= 1;
  cancelButton.onclick = () => {
    batchCancelRequested = true;
    cancelButton.disabled = true;
    cancelButton.textContent = "Stopping after this part…";
  };

  for (let i = 0; i < partNumbers.length; i++) {
    if (batchCancelRequested && i > 0) {
      showToast(`Batch stopped after ${i} of ${partNumbers.length} parts.`, "default");
      break;
    }

    const partNumber = partNumbers[i];
    showAgentFlow(partNumber, i + 1, partNumbers.length);
    cancelButton.hidden = partNumbers.length <= 1;
    cancelButton.disabled = false;
    cancelButton.textContent = "Stop after this part";

    try {
      const result = await runSingleRequestWithProgress(partNumber);
      container.insertAdjacentHTML("beforeend", buildResultCardHTML(result));
    } catch (e) {
      container.insertAdjacentHTML(
        "beforeend",
        `<div class="result-card result-card--error">Failed for ${partNumber}: ${e.message}</div>`
      );
    }
  }

  cancelButton.hidden = true;
  hideAgentFlow();
  button.disabled = false;
  if (typeof updateSidebarBadge === "function") updateSidebarBadge();
}

// ---------- Building a result card ----------

function buildResultCardHTML(r) {
  const isAutoApproved = r.decision === "AUTO_APPROVED";
  const severity = marginSeverity(r.current_margin_pct, r.thresholds);
  const arrow = r.price_change_pct >= 0 ? "↑" : "↓";

  const flagsHTML =
    r.flags && r.flags.length > 0
      ? `
      <div class="viz-block">
        <div class="viz-block__header"><span>Flags</span></div>
        <ul class="flags">${r.flags.map((f) => `<li>${f}</li>`).join("")}</ul>
      </div>`
      : "";

  const approvalHTML = r.approval_request
    ? `
      <div class="viz-block viz-block--highlight">
        <div class="viz-block__header"><span>Approval request drafted for pricing leader</span></div>
        <p class="narrative">${r.approval_request}</p>
      </div>`
    : "";

  return `
    <article class="result-card">
      <div class="result-head">
        <div>
          <h2>${r.part_number}</h2>
          <p class="muted">${r.description} · ${r.category} · ${r.lifecycle_status}</p>
        </div>
        <span class="badge ${isAutoApproved ? "badge--good" : "badge--warning"}">
          ${isAutoApproved ? "Auto-approved" : "Pending human review"}
        </span>
      </div>

      <div class="stat-row">
        <div class="stat-tile">
          <span class="stat-tile__label">Current price</span>
          <span class="stat-tile__value">${currency(r.current_list_price)}</span>
        </div>
        <div class="stat-tile stat-tile--focal">
          <span class="stat-tile__label">AI recommended price</span>
          <span class="stat-tile__value">${currency(r.recommended_price)}</span>
          <span class="stat-tile__delta">${arrow} ${Math.abs(r.price_change_pct).toFixed(1)}% vs current</span>
        </div>
        <div class="stat-tile">
          <span class="stat-tile__label">Current margin</span>
          <span class="stat-tile__value stat-tile__value--${severity}">${r.current_margin_pct.toFixed(1)}%</span>
        </div>
      </div>

      ${buildRecommendedMarginHTML(r)}
      ${buildMarginMeterHTML(r, severity)}
      ${flagsHTML}
      ${buildDecisionReportHTML(r)}
      ${approvalHTML}
    </article>`;
}

document.getElementById("run-button").addEventListener("click", runPricingRequests);
document.getElementById("info-button").addEventListener("click", submitEscalationLookup);
document.getElementById("query-button").addEventListener("click", submitPricingQuery);
document.getElementById("update-button").addEventListener("click", submitPricingUpdate);

loadParts();
loadSegmentsAndEngineModels();
