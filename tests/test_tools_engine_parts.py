"""Tests for the engine-parts-specific lookups added to agents/tools.py:
engine model applicability, alternates, supersessions, yearly history, and
the real (not fabricated) escalation-% computation that backs Pricing
Information requests.
"""
from agents.tools import (
    compute_escalation_pct,
    get_alternates,
    get_engine_models_for_part,
    get_escalation_breakdown,
    get_inventory_status,
    get_part_master,
    get_supersessions,
    get_yearly_price_history,
    get_yearly_sales_history,
    list_all_categories,
    list_all_engine_models,
)


def test_get_part_master_includes_engine_models(temp_full_catalog_db):
    result = get_part_master("LLP-1001-A1")
    assert result["category"] == "LLP"
    assert result["engine_models"] == ["CF6-80C2"]
    assert "error" not in result


def test_get_part_master_unknown_part(temp_full_catalog_db):
    result = get_part_master("NOPE-0000")
    assert "error" in result


def test_get_inventory_status_includes_ship_code(temp_full_catalog_db):
    result = get_inventory_status("LLP-1002-A1")
    assert result["ship_code"] == "N"
    assert result["shipable"] is False
    assert "ship_code_description" in result


def test_get_engine_models_for_part(temp_full_catalog_db):
    assert get_engine_models_for_part("LLP-1001-A1") == ["CF6-80C2"]
    assert get_engine_models_for_part("CSM-2001-B1") == ["CFM56-5B"]


def test_list_all_categories_and_engine_models(temp_full_catalog_db):
    assert list_all_categories() == ["Consumables", "LLP"]
    assert {m["code"] for m in list_all_engine_models()} == {"CF6-80C2", "CFM56-5B"}


def test_get_alternates(temp_full_catalog_db):
    alts = get_alternates("LLP-1001-A1")
    assert len(alts) == 1
    assert alts[0]["part_number"] == "LLP-1002-A1"
    assert alts[0]["current_list_price"] == 88000


def test_get_supersessions_both_directions(temp_full_catalog_db):
    # CSM-2001-B1 was superseded by LLP-1002-A1
    old_side = get_supersessions("CSM-2001-B1")
    assert old_side["superseded_by"][0]["part_number"] == "LLP-1002-A1"
    assert old_side["supersedes"] == []

    new_side = get_supersessions("LLP-1002-A1")
    assert new_side["supersedes"][0]["part_number"] == "CSM-2001-B1"
    assert new_side["superseded_by"] == []


def test_get_yearly_price_and_sales_history(temp_full_catalog_db):
    history = get_yearly_price_history("LLP-1001-A1")
    assert [h["year"] for h in history] == [2024, 2025, 2026]
    assert history[-1]["list_price"] == 90000

    # No sales_history_yearly rows seeded for this fixture -- should be empty, not an error.
    assert get_yearly_sales_history("LLP-1001-A1") == []


def test_compute_escalation_pct_by_segment(temp_full_catalog_db):
    result = compute_escalation_pct(segment="LLP")
    assert result["part_count"] == 2
    # LLP-1001-A1: 80000->85000->90000 => (6.25% + 5.88%) / 2 ~= 6.07%
    # LLP-1002-A1: 78000->83000->88000 => (6.41% + 6.02%) / 2 ~= 6.22%
    assert 5.5 < result["escalation_pct"] < 6.8


def test_compute_escalation_pct_by_engine_model(temp_full_catalog_db):
    result = compute_escalation_pct(engine_model_code="CFM56-5B")
    assert result["part_count"] == 1
    # CSM-2001-B1: 18->19->20 => (5.56% + 5.26%) / 2 ~= 5.41%
    assert 5.0 < result["escalation_pct"] < 5.8


def test_compute_escalation_pct_no_match_returns_none_not_zero(temp_full_catalog_db):
    result = compute_escalation_pct(segment="Nonexistent Segment")
    assert result["escalation_pct"] is None


def test_get_escalation_breakdown_per_part_detail(temp_full_catalog_db):
    breakdown = get_escalation_breakdown(segment="LLP")
    assert len(breakdown) == 2
    by_part = {b["part_number"]: b for b in breakdown}
    assert by_part["LLP-1001-A1"]["first_year_price"] == 80000
    assert by_part["LLP-1001-A1"]["last_year_price"] == 90000
    assert by_part["LLP-1002-A1"]["escalation_pct"] > by_part["LLP-1001-A1"]["escalation_pct"]
    # sorted descending by escalation_pct
    assert breakdown[0]["escalation_pct"] >= breakdown[1]["escalation_pct"]


def test_get_escalation_breakdown_no_match_returns_empty_list(temp_full_catalog_db):
    assert get_escalation_breakdown(segment="Nonexistent Segment") == []
