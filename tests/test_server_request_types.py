"""End-to-end tests (TestClient) for the new API surface added alongside
the Pricing Information / Query / Update request types: /api/request-stream
(dispatch + error cases), /api/segments, /api/engine-models.

/api/price-request-stream is deliberately not touched by this file --
test_server_auth.py and friends already cover the original path, and the
point of this module is that it kept working unmodified.
"""
import json

from fastapi.testclient import TestClient

import agents.supervisor as supervisor
from agents.audit_log import log_decision
from agents.users_store import create_user
from web.server import app


def _login(client, username="wendy", password="pw", role="admin"):
    create_user(username, password, "Wendy", role)
    res = client.post("/api/login", json={"username": username, "password": password})
    assert res.status_code == 200


def _parse_sse_events(text: str) -> list[dict]:
    return [json.loads(line[len("data: "):]) for line in text.splitlines() if line.startswith("data: ")]


def test_segments_and_engine_models_require_login(temp_db, temp_log):
    client = TestClient(app)
    assert client.get("/api/segments").status_code == 401
    assert client.get("/api/engine-models").status_code == 401


def test_segments_and_engine_models_return_catalog_data(temp_full_catalog_db, temp_log):
    client = TestClient(app)
    _login(client)

    segments = client.get("/api/segments").json()
    assert segments == ["Consumables", "LLP"]

    engine_models = client.get("/api/engine-models").json()
    assert {m["code"] for m in engine_models} == {"CF6-80C2", "CFM56-5B"}


def test_segments_available_to_non_admin_approver(temp_full_catalog_db, temp_log):
    """Regression: /api/segments must NOT require admin, unlike
    /api/admin/categories -- approvers use it on the Pricing Information
    form too."""
    client = TestClient(app)
    _login(client, username="leader", password="pw", role="approver")
    assert client.get("/api/segments").status_code == 200


def test_request_stream_unknown_type_yields_error_event(temp_db, temp_log):
    client = TestClient(app)
    _login(client)
    res = client.get("/api/request-stream", params={"request_type": "not_a_real_type"})
    assert res.status_code == 200
    events = _parse_sse_events(res.text)
    assert events[-1]["type"] == "error"
    assert "Unknown request_type" in events[-1]["message"]


def test_request_stream_pricing_query_missing_params_yields_error_event(temp_db, temp_log):
    client = TestClient(app)
    _login(client)
    res = client.get("/api/request-stream", params={"request_type": "pricing_query", "part_number": "PN-1"})
    events = _parse_sse_events(res.text)
    assert events[-1]["type"] == "error"
    assert "question" in events[-1]["message"]


def test_request_stream_pricing_update_missing_params_yields_error_event(temp_db, temp_log):
    client = TestClient(app)
    _login(client)
    res = client.get("/api/request-stream", params={"request_type": "pricing_update", "part_number": "PN-1"})
    events = _parse_sse_events(res.text)
    assert events[-1]["type"] == "error"
    assert "requested_price" in events[-1]["message"]


def test_request_stream_requires_login(temp_db, temp_log):
    client = TestClient(app)
    res = client.get("/api/request-stream", params={"request_type": "pricing_information"})
    assert res.status_code == 401


def test_request_stream_pricing_information_end_to_end(temp_full_catalog_db, temp_log, monkeypatch):
    client = TestClient(app)
    _login(client)
    # Everything up to the narrative is real DB math against temp_full_catalog_db;
    # only the LLM drafting step is mocked, same as every other agent test.
    monkeypatch.setattr(supervisor, "draft_escalation_narrative", lambda result, breakdown, execution=None: "mock narrative")

    res = client.get("/api/request-stream", params={"request_type": "pricing_information", "segment": "LLP"})
    assert res.status_code == 200
    events = _parse_sse_events(res.text)
    result = next(e for e in events if e["type"] == "result")["data"]
    assert result["request_type"] == "pricing_information"
    assert result["decision"] == "INFORMATION_PROVIDED"
    assert result["narrative"] == "mock narrative"
    assert len(result["breakdown"]) == 2
    assert result["part_count"] == 2
    assert result["escalation_pct"] is not None


# ---- /api/decisions/{request_id} -- recovery lookup for the Workspace UI ----
# when the SSE connection drops after the server already finished the work.

def _minimal_record(request_id: str) -> dict:
    return {
        "request_id": request_id,
        "timestamp": "2026-01-01T00:00:00+00:00",
        "duration_seconds": 1.0,
        "request_type": "part_pricing",
        "part_number": "PN-TEST",
        "decision": "AUTO_APPROVED",
    }


def test_get_decision_by_request_id(temp_db, temp_log):
    log_decision(_minimal_record("req-123"))
    client = TestClient(app)
    _login(client)

    res = client.get("/api/decisions/req-123")
    assert res.status_code == 200
    assert res.json()["part_number"] == "PN-TEST"


def test_get_decision_unknown_id_returns_404(temp_db, temp_log):
    client = TestClient(app)
    _login(client)
    assert client.get("/api/decisions/not-a-real-id").status_code == 404


def test_get_decision_requires_login(temp_db, temp_log):
    log_decision(_minimal_record("req-456"))
    client = TestClient(app)
    assert client.get("/api/decisions/req-456").status_code == 401


def test_get_decision_available_to_approver_role(temp_db, temp_log):
    """The whole point of this endpoint vs. /api/audit-log: an approver
    submitting their own request from Workspace must be able to recover
    its result too, not just admin/viewer roles."""
    log_decision(_minimal_record("req-789"))
    client = TestClient(app)
    _login(client, username="leader", password="pw", role="approver")
    res = client.get("/api/decisions/req-789")
    assert res.status_code == 200
