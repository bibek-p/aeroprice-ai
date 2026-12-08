"""Integration tests for the 3 new request-type generators added to
agents/supervisor.py: Pricing Information, Pricing Query, Pricing Update.

Same approach as test_supervisor_integration.py -- monkeypatch the
LLM-calling agent functions with canned responses so these run fast, free,
and deterministically. The point is to exercise orchestration/record-shape/
audit-log wiring, not agent prompt quality.
"""
import agents.audit_log as audit_log_module
import agents.supervisor as supervisor
from agents.tracing import list_agent_executions, list_pipeline_runs

FAKE_MASTER = {
    "part_number": "PN-TEST",
    "description": "Test HPT Disk",
    "category": "LLP",
    "engine_models": ["CF6-80C2"],
    "lifecycle_status": "Active",
}
FAKE_COST = {
    "part_number": "PN-TEST",
    "actual_cost": 100.0,
    "current_list_price": 150.0,
    "last_sold_date": "2026-01-01",
    "transactions_ttm": 20,
}


FAKE_ALTERNATES = [{"part_number": "PN-ALT", "description": "Alt part", "current_list_price": 140.0, "actual_cost": 90.0}]
FAKE_SUPERSESSIONS = {"superseded_by": [], "supersedes": []}


def _patch_query_update_path(monkeypatch):
    monkeypatch.setattr(supervisor, "gather_part_master", lambda pn, execution=None: FAKE_MASTER)
    monkeypatch.setattr(supervisor, "gather_cost_and_price", lambda pn, execution=None: FAKE_COST)
    monkeypatch.setattr(supervisor, "get_alternates", lambda pn: FAKE_ALTERNATES)
    monkeypatch.setattr(supervisor, "get_supersessions", lambda pn: FAKE_SUPERSESSIONS)


# ---- Pricing Information ---------------------------------------------------

FAKE_BREAKDOWN = [
    {"part_number": "LLP-1", "description": "HPT Disk", "first_year_price": 80000, "last_year_price": 90000, "escalation_pct": 6.5},
]


def test_pricing_information_stream_by_segment(temp_db, monkeypatch, tmp_path):
    monkeypatch.setattr(audit_log_module, "LOG_PATH", tmp_path / "audit.jsonl")
    monkeypatch.setattr(
        supervisor, "compute_escalation_pct",
        lambda segment=None, engine_model_code=None: {"segment": segment, "engine_model": engine_model_code, "part_count": 12, "escalation_pct": 6.5},
    )
    monkeypatch.setattr(supervisor, "get_escalation_breakdown", lambda segment=None, engine_model_code=None: FAKE_BREAKDOWN)
    monkeypatch.setattr(supervisor, "draft_escalation_narrative", lambda result, breakdown, execution=None: "LLP parts have escalated 6.5% on average.")

    events = list(supervisor.process_pricing_information_stream(segment="LLP", engine_model=None))

    result = next(e for e in events if e["type"] == "result")["data"]
    assert result["request_type"] == "pricing_information"
    assert result["decision"] == "INFORMATION_PROVIDED"
    assert result["escalation_pct"] == 6.5
    assert result["part_count"] == 12
    assert result["segment"] == "LLP"
    assert result["narrative"] == "LLP parts have escalated 6.5% on average."
    assert result["breakdown"] == FAKE_BREAKDOWN

    run_id = next(e["pipeline_run_id"] for e in events if e["type"] == "step_start")
    names = [e["agent_name"] for e in list_agent_executions(run_id)]
    assert names == ["Escalation Lookup", "Escalation Breakdown", "Escalation Analysis Agent"]

    records = audit_log_module.read_log()
    assert len(records) == 1
    assert records[0]["request_type"] == "pricing_information"


def test_pricing_information_stream_no_match(temp_db, monkeypatch, tmp_path):
    monkeypatch.setattr(audit_log_module, "LOG_PATH", tmp_path / "audit.jsonl")
    monkeypatch.setattr(
        supervisor, "compute_escalation_pct",
        lambda segment=None, engine_model_code=None: {"segment": segment, "engine_model": engine_model_code, "part_count": 0, "escalation_pct": None},
    )

    events = list(supervisor.process_pricing_information_stream(segment="Nonexistent", engine_model=None))
    result = next(e for e in events if e["type"] == "result")["data"]
    assert result["escalation_pct"] is None
    assert result["decision"] == "INFORMATION_PROVIDED"
    assert result["breakdown"] == []
    assert "No matching parts" in result["narrative"]

    # No match -- the LLM call and the breakdown lookup should be skipped
    # entirely, not just given empty inputs.
    run_id = next(e["pipeline_run_id"] for e in events if e["type"] == "step_start")
    names = [e["agent_name"] for e in list_agent_executions(run_id)]
    assert names == ["Escalation Lookup"]


# ---- Pricing Query -----------------------------------------------------

def test_pricing_query_stream_always_pending_approval(temp_db, monkeypatch, tmp_path):
    monkeypatch.setattr(audit_log_module, "LOG_PATH", tmp_path / "audit.jsonl")
    _patch_query_update_path(monkeypatch)
    monkeypatch.setattr(supervisor, "draft_investigation_note", lambda question, facts, execution=None: "Investigated: price jump due to escalation.")

    events = list(supervisor.process_pricing_query_stream("PN-TEST", "Why did the price jump 20%?"))

    step_events = [e for e in events if e["type"] in ("step_start", "step_done")]
    run_ids = {e["pipeline_run_id"] for e in step_events}
    assert len(run_ids) == 1

    result = next(e for e in events if e["type"] == "result")["data"]
    assert result["request_type"] == "pricing_query"
    assert result["decision"] == "PENDING_PRICING_LEADER_APPROVAL"
    assert result["requester_note"] == "Why did the price jump 20%?"
    assert result["narrative"] == "Investigated: price jump due to escalation."
    assert result["current_list_price"] == 150.0
    assert result["recommended_price"] == 150.0  # no price change proposed
    assert result["price_change_pct"] == 0
    assert result["alternates"] == FAKE_ALTERNATES
    assert result["superseded_by"] == []

    run_id = next(e["pipeline_run_id"] for e in events if e["type"] == "step_start")
    names = [e["agent_name"] for e in list_agent_executions(run_id)]
    assert names == [
        "Enterprise Data Retrieval Agent", "Cost & Margin Agent",
        "Alternates & Supersession Lookup", "Pricing Query Agent",
    ]
    run_row = next(r for r in list_pipeline_runs(limit=10) if r["id"] == run_id)
    assert run_row["status"] == "completed"


def test_pricing_query_stream_propagates_agent_failure(temp_db, monkeypatch, tmp_path):
    monkeypatch.setattr(audit_log_module, "LOG_PATH", tmp_path / "audit.jsonl")

    def boom(pn, execution=None):
        raise RuntimeError("data retrieval down")

    monkeypatch.setattr(supervisor, "gather_part_master", boom)

    raised = None
    try:
        list(supervisor.process_pricing_query_stream("PN-TEST", "why?"))
    except RuntimeError as e:
        raised = e
    assert raised is not None and "data retrieval down" in str(raised)


# ---- Pricing Update -----------------------------------------------------

def test_pricing_update_stream_always_pending_approval(temp_db, monkeypatch, tmp_path):
    monkeypatch.setattr(audit_log_module, "LOG_PATH", tmp_path / "audit.jsonl")
    _patch_query_update_path(monkeypatch)
    monkeypatch.setattr(supervisor, "draft_update_request", lambda payload, execution=None: "Requested temporary price change summary.")

    events = list(supervisor.process_pricing_update_stream("PN-TEST", 200.0, "customer asked for a rush quote"))

    result = next(e for e in events if e["type"] == "result")["data"]
    assert result["request_type"] == "pricing_update"
    assert result["decision"] == "PENDING_PRICING_LEADER_APPROVAL"
    assert result["current_list_price"] == 150.0
    assert result["recommended_price"] == 200.0
    # price_change_pct = (200-150)/150*100 = 33.3
    assert result["price_change_pct"] == 33.3
    # implied_margin_pct = (200-100)/200*100 = 50.0
    assert result["implied_margin_pct"] == 50.0
    assert result["requester_note"] == "customer asked for a rush quote"
    assert result["narrative"] == "Requested temporary price change summary."
    assert "Temporary pricing update requested" in result["flags"][0]
    assert result["alternates"] == FAKE_ALTERNATES
    assert result["superseded_by"] == []

    run_id = next(e["pipeline_run_id"] for e in events if e["type"] == "step_start")
    names = [e["agent_name"] for e in list_agent_executions(run_id)]
    assert names == [
        "Enterprise Data Retrieval Agent", "Cost & Margin Agent",
        "Alternates & Supersession Lookup", "Pricing Update Agent",
    ]


def test_pricing_update_stream_persists_to_audit_log(temp_db, monkeypatch, tmp_path):
    log_path = tmp_path / "audit.jsonl"
    monkeypatch.setattr(audit_log_module, "LOG_PATH", log_path)
    _patch_query_update_path(monkeypatch)
    monkeypatch.setattr(supervisor, "draft_update_request", lambda payload, execution=None: "summary")

    list(supervisor.process_pricing_update_stream("PN-TEST", 175.0, None))

    assert log_path.exists()
    records = audit_log_module.read_log()
    assert len(records) == 1
    assert records[0]["request_type"] == "pricing_update"
    assert records[0]["requested_price"] == 175.0
