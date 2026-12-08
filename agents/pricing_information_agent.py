"""Pricing Information Agent.

Handles "Pricing information" requests -- e.g. "what's the escalation % for
CF6 LLP". compute_escalation_pct() already does the real math (average YoY
list-price change from price_history_yearly); this agent's only job is to
turn that number plus the per-part breakdown into a short, readable
explanation for the requestor -- grounded strictly in the numbers it's
given, never inventing a cause the data doesn't support.
"""
import json

from agents.llm_client import chat_completion_with_retry, estimate_cost_usd

SYSTEM_INSTRUCTION = """You are explaining a price-escalation lookup to someone at an
aerospace spare parts business. You will receive the scope of the lookup (a part segment
and/or engine model), the computed average year-over-year escalation %, the number of
parts it was computed from, and a per-part breakdown (each part's own average escalation).

Write a short, factual explanation (3-4 sentences) that:
1. States the scope and the overall average escalation % plainly
2. Names the specific part(s) from the breakdown with the highest and lowest escalation,
   if the breakdown has more than one part, to make the number concrete rather than abstract
3. Does NOT speculate about causes (e.g. inflation, demand) beyond what the data shows --
   if asked for a reason, say the data available doesn't indicate a cause

Respond with ONLY the explanation text -- no JSON, no markdown, no preamble.
"""


def draft_escalation_narrative(result: dict, breakdown: list[dict], execution=None) -> str:
    response = chat_completion_with_retry(
        messages=[
            {"role": "system", "content": SYSTEM_INSTRUCTION},
            {"role": "user", "content": json.dumps({"result": result, "breakdown": breakdown})},
        ],
    )
    if execution is not None and response.usage is not None:
        execution.set_token_usage(
            response.usage.prompt_tokens,
            response.usage.completion_tokens,
            estimate_cost_usd(response.usage.prompt_tokens, response.usage.completion_tokens),
        )
    return response.choices[0].message.content.strip()
