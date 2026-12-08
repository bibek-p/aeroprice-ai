"""Supervisor Agent (Orchestrator).

This is plain Python, not an LLM call -- the supervisor's job is to plan
and sequence work, not to reason freely. It calls each specialist agent in
order, merges their output into one facts packet, and applies the Decision
Gate: clean requests auto-approve, flagged requests route to pricing
leader review with a drafted approval request.

This mirrors the top two layers of the target architecture: the Supervisor
Agent box (orchestration) and the Decision Gate box (routing).
"""
import json
import sys
import time
import uuid
from datetime import datetime, timezone

from agents.approval_agent import draft_approval_request
from agents.audit_log import log_decision
from agents.cost_margin_agent import gather_cost_and_price
from agents.data_retrieval_agent import gather_part_master
from agents.inventory_agent import gather_inventory_status
from agents.llm_client import MODEL
from agents.pricing_information_agent import draft_escalation_narrative
from agents.pricing_query_agent import draft_investigation_note
from agents.pricing_strategy_agent import recommend_price
from agents.pricing_update_agent import draft_update_request
from agents.tools import (
    compute_escalation_pct,
    get_alternates,
    get_escalation_breakdown,
    get_supersessions,
)
from agents.tracing import PipelineRunRecorder


def gather_all_facts(part_number: str) -> dict:
    """Delegate to the three data agents and merge their results into one facts packet."""
    master = gather_part_master(part_number)
    inventory = gather_inventory_status(part_number)
    cost_and_price = gather_cost_and_price(part_number)
    return {**master, **inventory, **cost_and_price}


def process_pricing_request_stream(part_number: str):
    """Run the full pipeline for one part, yielding a progress event before and
    after each agent runs, then a final {"type": "result", "data": record}.

    This is what lets the web UI show which agent is working right now --
    process_pricing_request() below just drains this generator and returns
    the final record, for callers (the CLI) that don't need live progress.
    """
    request_id = str(uuid.uuid4())
    started_at = time.monotonic()
    print(f"\n[SUPERVISOR] New pricing request {request_id} received for part {part_number}")

    run = PipelineRunRecorder(request_id, part_number, MODEL)
    run.__enter__()

    def step_start(agent, execution_id):
        print(f"[SUPERVISOR] -- delegating to {agent}...")
        return {
            "type": "step_start",
            "agent": agent,
            "part_number": part_number,
            "pipeline_run_id": request_id,
            "agent_execution_id": execution_id,
        }

    def step_done(agent, execution_id, status="completed"):
        return {
            "type": "step_done",
            "agent": agent,
            "part_number": part_number,
            "pipeline_run_id": request_id,
            "agent_execution_id": execution_id,
            "status": status,
        }

    try:
        execution = run.agent("Enterprise Data Retrieval Agent")
        with execution:
            yield step_start(execution.agent_name, execution.id)
            master = gather_part_master(part_number, execution=execution)
            execution.set_output_summary(master)
        yield step_done(execution.agent_name, execution.id)

        execution = run.agent("Inventory & Shipability Agent")
        with execution:
            yield step_start(execution.agent_name, execution.id)
            inventory = gather_inventory_status(part_number, execution=execution)
            execution.set_output_summary(inventory)
        yield step_done(execution.agent_name, execution.id)

        execution = run.agent("Cost & Margin Agent")
        with execution:
            yield step_start(execution.agent_name, execution.id)
            cost_and_price = gather_cost_and_price(part_number, execution=execution)
            execution.set_output_summary(cost_and_price)
        yield step_done(execution.agent_name, execution.id)

        facts = {**master, **inventory, **cost_and_price}

        execution = run.agent("Pricing Strategy Agent")
        with execution:
            yield step_start(execution.agent_name, execution.id)
            pricing = recommend_price(facts, execution=execution)
            execution.set_output_summary(pricing)
        yield step_done(execution.agent_name, execution.id)

        execution = run.agent("Decision Gate")
        with execution:
            yield step_start(execution.agent_name, execution.id)
            if pricing["requires_approval"]:
                decision = "PENDING_PRICING_LEADER_APPROVAL"
                print(f"[SUPERVISOR] Decision Gate: EXCEPTION -- routing to pricing leader review ({len(pricing['flags'])} flag(s))")
            else:
                decision = "AUTO_APPROVED"
                print("[SUPERVISOR] Decision Gate: standard, compliant case -- auto-approved")
            execution.set_output_summary({"decision": decision, "flag_count": len(pricing["flags"])})
        yield step_done(execution.agent_name, execution.id)

        if decision == "PENDING_PRICING_LEADER_APPROVAL":
            execution = run.agent("Approval Agent")
            with execution:
                yield step_start(execution.agent_name, execution.id)
                approval_request = draft_approval_request(pricing, execution=execution)
                execution.set_output_summary({"approval_request": approval_request})
            yield step_done(execution.agent_name, execution.id)
        else:
            approval_request = None
    except BaseException:
        # BaseException, not Exception: a client disconnecting mid-stream
        # throws GeneratorExit in here (which isn't an Exception subclass),
        # and the pipeline_runs row must still be finalized rather than left
        # stuck as 'running' forever.
        run.__exit__(*sys.exc_info())
        raise
    else:
        run.__exit__(None, None, None)

    duration_seconds = round(time.monotonic() - started_at, 2)
    print(f"[SUPERVISOR] Done. Final decision: {decision} ({duration_seconds}s)\n")

    record = {
        "request_id": request_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "duration_seconds": duration_seconds,
        "request_type": "part_pricing",
        "part_number": part_number,
        "description": pricing["description"],
        "category": pricing["category"],
        "lifecycle_status": pricing["lifecycle_status"],
        "decision": decision,
        "actual_cost": pricing["actual_cost"],
        "current_list_price": pricing["current_list_price"],
        "recommended_price": pricing["recommended_price"],
        "current_margin_pct": pricing["current_margin_pct"],
        "price_change_pct": pricing["price_change_pct"],
        "thresholds": pricing["thresholds"],
        "scenarios": pricing["scenarios"],
        "flags": pricing["flags"],
        "narrative": pricing["narrative"],
        "decision_summary": pricing["decision_summary"],
        "margin_analysis": pricing["margin_analysis"],
        "lifecycle_analysis": pricing["lifecycle_analysis"],
        "price_change_analysis": pricing["price_change_analysis"],
        "recommendation": pricing["recommendation"],
        "approval_request": approval_request,
    }
    log_decision(record)
    print(f"[SUPERVISOR] Decision logged to audit trail (request_id={request_id})")

    yield {"type": "result", "data": record}


def process_pricing_request(part_number: str) -> dict:
    """Run the full pipeline for one part number and return the final decision."""
    for event in process_pricing_request_stream(part_number):
        if event["type"] == "result":
            return event["data"]
    raise RuntimeError("pipeline ended without producing a result")


def process_pricing_requests(part_numbers: list[str]) -> list[dict]:
    """Run the pipeline for multiple part numbers, one at a time.

    Sequential on purpose: each request already makes 5-6 LLM calls, so running
    several requests concurrently multiplies rate-limit risk fast. A failure
    on one part doesn't stop the batch -- it's recorded and the rest continue.
    """
    results = []
    for i, part_number in enumerate(part_numbers, start=1):
        print(f"\n[SUPERVISOR] ===== Batch {i}/{len(part_numbers)}: {part_number} =====")
        try:
            results.append(process_pricing_request(part_number))
        except Exception as e:
            print(f"[SUPERVISOR] FAILED for {part_number}: {e}")
            results.append({"part_number": part_number, "decision": "ERROR", "error": str(e)})
    return results


def process_pricing_information_stream(segment: str | None, engine_model: str | None):
    """Pricing Information request: "what's the escalation % for CF6 LLP"
    style questions. Not a pricing decision -- no Decision Gate, no human
    approval, just a real number computed from price_history_yearly.
    """
    request_id = str(uuid.uuid4())
    started_at = time.monotonic()
    label = segment or engine_model or "catalog-wide"
    print(f"\n[SUPERVISOR] New pricing-information request {request_id} for {label}")

    run = PipelineRunRecorder(request_id, label, MODEL)
    run.__enter__()

    def step_start(agent, execution_id):
        return {"type": "step_start", "agent": agent, "part_number": label,
                "pipeline_run_id": request_id, "agent_execution_id": execution_id}

    def step_done(agent, execution_id, status="completed"):
        return {"type": "step_done", "agent": agent, "part_number": label,
                "pipeline_run_id": request_id, "agent_execution_id": execution_id, "status": status}

    try:
        execution = run.agent("Escalation Lookup")
        with execution:
            yield step_start(execution.agent_name, execution.id)
            result = compute_escalation_pct(segment=segment, engine_model_code=engine_model)
            execution.set_output_summary(result)
        yield step_done(execution.agent_name, execution.id)

        breakdown: list = []
        narrative = "No matching parts with price history were found for this scope."
        if result["escalation_pct"] is not None:
            execution = run.agent("Escalation Breakdown")
            with execution:
                yield step_start(execution.agent_name, execution.id)
                breakdown = get_escalation_breakdown(segment=segment, engine_model_code=engine_model)
                execution.set_output_summary({"breakdown": breakdown})
            yield step_done(execution.agent_name, execution.id)

            execution = run.agent("Escalation Analysis Agent")
            with execution:
                yield step_start(execution.agent_name, execution.id)
                narrative = draft_escalation_narrative(result, breakdown, execution=execution)
                execution.set_output_summary({"narrative": narrative})
            yield step_done(execution.agent_name, execution.id)
    except BaseException:
        run.__exit__(*sys.exc_info())
        raise
    else:
        run.__exit__(None, None, None)

    duration_seconds = round(time.monotonic() - started_at, 2)
    record = {
        "request_id": request_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "duration_seconds": duration_seconds,
        "request_type": "pricing_information",
        "part_number": label,
        "segment": segment,
        "engine_model": engine_model,
        "decision": "INFORMATION_PROVIDED",
        "escalation_pct": result["escalation_pct"],
        "part_count": result["part_count"],
        "narrative": narrative,
        "breakdown": breakdown,
    }
    log_decision(record)
    print(f"[SUPERVISOR] Pricing-information result logged (request_id={request_id})")
    yield {"type": "result", "data": record}


def process_pricing_query_stream(part_number: str, question: str):
    """Pricing Query request: a requestor asking why a price jumped, or why
    a part isn't showing a current price. Always routed to a human --
    this only gathers real facts and drafts an investigation note.
    """
    request_id = str(uuid.uuid4())
    started_at = time.monotonic()
    print(f"\n[SUPERVISOR] New pricing-query request {request_id} for part {part_number}")

    run = PipelineRunRecorder(request_id, part_number, MODEL)
    run.__enter__()

    def step_start(agent, execution_id):
        return {"type": "step_start", "agent": agent, "part_number": part_number,
                "pipeline_run_id": request_id, "agent_execution_id": execution_id}

    def step_done(agent, execution_id, status="completed"):
        return {"type": "step_done", "agent": agent, "part_number": part_number,
                "pipeline_run_id": request_id, "agent_execution_id": execution_id, "status": status}

    try:
        execution = run.agent("Enterprise Data Retrieval Agent")
        with execution:
            yield step_start(execution.agent_name, execution.id)
            master = gather_part_master(part_number, execution=execution)
            execution.set_output_summary(master)
        yield step_done(execution.agent_name, execution.id)

        execution = run.agent("Cost & Margin Agent")
        with execution:
            yield step_start(execution.agent_name, execution.id)
            cost_and_price = gather_cost_and_price(part_number, execution=execution)
            execution.set_output_summary(cost_and_price)
        yield step_done(execution.agent_name, execution.id)

        facts = {**master, **cost_and_price}

        # Not an LLM call -- plain DB lookups, same as compute_escalation_pct
        # in the Pricing Information flow. This is the data that actually
        # answers "why isn't this part showing a current price" (it's been
        # superseded) directly, instead of leaving the agent to guess.
        execution = run.agent("Alternates & Supersession Lookup")
        with execution:
            yield step_start(execution.agent_name, execution.id)
            alternates = get_alternates(part_number)
            supersessions = get_supersessions(part_number)
            execution.set_output_summary({"alternates": alternates, "supersessions": supersessions})
        yield step_done(execution.agent_name, execution.id)

        facts = {**facts, "alternates": alternates, **supersessions}

        execution = run.agent("Pricing Query Agent")
        with execution:
            yield step_start(execution.agent_name, execution.id)
            investigation_note = draft_investigation_note(question, facts, execution=execution)
            execution.set_output_summary({"investigation_note": investigation_note})
        yield step_done(execution.agent_name, execution.id)
    except BaseException:
        run.__exit__(*sys.exc_info())
        raise
    else:
        run.__exit__(None, None, None)

    duration_seconds = round(time.monotonic() - started_at, 2)
    current_price = facts.get("current_list_price")
    record = {
        "request_id": request_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "duration_seconds": duration_seconds,
        "request_type": "pricing_query",
        "part_number": part_number,
        "description": facts.get("description"),
        "category": facts.get("category"),
        "lifecycle_status": facts.get("lifecycle_status"),
        "decision": "PENDING_PRICING_LEADER_APPROVAL",
        "actual_cost": facts.get("actual_cost"),
        "current_list_price": current_price,
        "recommended_price": current_price,  # no price change proposed -- this is an investigation, not a recommendation
        "current_margin_pct": None,
        "price_change_pct": 0,
        "thresholds": {},
        "scenarios": {},
        "flags": ["Pricing query -- always requires human review"],
        "narrative": investigation_note,
        "decision_summary": question,
        "margin_analysis": "",
        "lifecycle_analysis": "",
        "price_change_analysis": "",
        "recommendation": "Pricing leader to investigate and respond to the requestor.",
        "approval_request": investigation_note,
        "requester_note": question,
        "alternates": alternates,
        "supersedes": facts.get("supersedes", []),
        "superseded_by": facts.get("superseded_by", []),
    }
    log_decision(record)
    print(f"[SUPERVISOR] Pricing query logged for pricing-leader review (request_id={request_id})")
    yield {"type": "result", "data": record}


def process_pricing_update_stream(part_number: str, requested_price: float, note: str | None):
    """Pricing Update request: a requestor wants a temporary price applied.
    Always routed to a human -- this only computes the real margin impact
    and drafts a summary, it never applies the price itself.
    """
    request_id = str(uuid.uuid4())
    started_at = time.monotonic()
    print(f"\n[SUPERVISOR] New pricing-update request {request_id} for part {part_number}")

    run = PipelineRunRecorder(request_id, part_number, MODEL)
    run.__enter__()

    def step_start(agent, execution_id):
        return {"type": "step_start", "agent": agent, "part_number": part_number,
                "pipeline_run_id": request_id, "agent_execution_id": execution_id}

    def step_done(agent, execution_id, status="completed"):
        return {"type": "step_done", "agent": agent, "part_number": part_number,
                "pipeline_run_id": request_id, "agent_execution_id": execution_id, "status": status}

    try:
        execution = run.agent("Enterprise Data Retrieval Agent")
        with execution:
            yield step_start(execution.agent_name, execution.id)
            master = gather_part_master(part_number, execution=execution)
            execution.set_output_summary(master)
        yield step_done(execution.agent_name, execution.id)

        execution = run.agent("Cost & Margin Agent")
        with execution:
            yield step_start(execution.agent_name, execution.id)
            cost_and_price = gather_cost_and_price(part_number, execution=execution)
            execution.set_output_summary(cost_and_price)
        yield step_done(execution.agent_name, execution.id)

        facts = {**master, **cost_and_price}
        actual_cost = facts["actual_cost"]
        current_price = facts["current_list_price"]
        implied_margin_pct = round((requested_price - actual_cost) / requested_price * 100, 1) if requested_price else None
        price_change_pct = round((requested_price - current_price) / current_price * 100, 1) if current_price else None

        execution = run.agent("Alternates & Supersession Lookup")
        with execution:
            yield step_start(execution.agent_name, execution.id)
            alternates = get_alternates(part_number)
            supersessions = get_supersessions(part_number)
            execution.set_output_summary({"alternates": alternates, "supersessions": supersessions})
        yield step_done(execution.agent_name, execution.id)

        execution = run.agent("Pricing Update Agent")
        with execution:
            yield step_start(execution.agent_name, execution.id)
            payload = {
                "part_number": part_number,
                "current_list_price": current_price,
                "requested_price": requested_price,
                "actual_cost": actual_cost,
                "implied_margin_pct": implied_margin_pct,
                "requester_note": note,
                "alternates": alternates,
                "superseded_by": supersessions["superseded_by"],
            }
            update_summary = draft_update_request(payload, execution=execution)
            execution.set_output_summary({"update_summary": update_summary})
        yield step_done(execution.agent_name, execution.id)
    except BaseException:
        run.__exit__(*sys.exc_info())
        raise
    else:
        run.__exit__(None, None, None)

    duration_seconds = round(time.monotonic() - started_at, 2)
    flags = ["Temporary pricing update requested -- always requires human review"]
    record = {
        "request_id": request_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "duration_seconds": duration_seconds,
        "request_type": "pricing_update",
        "part_number": part_number,
        "description": facts.get("description"),
        "category": facts.get("category"),
        "lifecycle_status": facts.get("lifecycle_status"),
        "decision": "PENDING_PRICING_LEADER_APPROVAL",
        "actual_cost": actual_cost,
        "current_list_price": current_price,
        "recommended_price": requested_price,
        "current_margin_pct": round((current_price - actual_cost) / current_price * 100, 1) if current_price else None,
        "price_change_pct": price_change_pct,
        "thresholds": {},
        "scenarios": {},
        "flags": flags,
        "narrative": update_summary,
        "decision_summary": f"Temporary price update requested: {current_price} -> {requested_price}",
        "margin_analysis": f"Requested price implies {implied_margin_pct}% margin." if implied_margin_pct is not None else "",
        "lifecycle_analysis": "",
        "price_change_analysis": "",
        "recommendation": "Pricing leader to approve or reject the temporary price change.",
        "approval_request": update_summary,
        "requester_note": note,
        "requested_price": requested_price,
        "implied_margin_pct": implied_margin_pct,
        "alternates": alternates,
        "superseded_by": supersessions["superseded_by"],
    }
    log_decision(record)
    print(f"[SUPERVISOR] Pricing update logged for pricing-leader review (request_id={request_id})")
    yield {"type": "result", "data": record}


if __name__ == "__main__":
    part_numbers = sys.argv[1:] or ["GE90-FB-7421"]
    results = process_pricing_requests(part_numbers)
    print(json.dumps(results, indent=2))
