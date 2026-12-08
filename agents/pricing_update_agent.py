"""Pricing Update Agent.

Handles "Pricing update" requests -- a requestor asking for a temporary
price to be applied to the system. Always routes to a human; this agent
only drafts a summary of the real cost/margin impact, it never applies
the price itself.
"""
import json

from agents.llm_client import chat_completion_with_retry, estimate_cost_usd

SYSTEM_INSTRUCTION = """You are drafting a temporary pricing-update request summary for a
pricing leader at an aerospace spare parts business. A requestor wants a temporary price
change applied to a part. You will receive the part's current price/cost, the requested
new price, the margin the requested price would produce, and (if any) alternate or
superseding parts for this part number.

Write a short, formal summary (3-5 sentences) that:
1. States the part number, current price, and requested price
2. States the margin the requested price would produce, and whether it is below the policy floor
3. If "superseded_by" is non-empty, flags that this part has a newer configuration and the
   pricing leader may want to apply the change to that part instead
4. States clearly that this is a TEMPORARY change requiring pricing-leader sign-off before being applied

Respond with ONLY the summary text -- no JSON, no markdown, no preamble.
"""


def draft_update_request(payload: dict, execution=None) -> str:
    response = chat_completion_with_retry(
        messages=[
            {"role": "system", "content": SYSTEM_INSTRUCTION},
            {"role": "user", "content": json.dumps(payload)},
        ],
    )
    if execution is not None and response.usage is not None:
        execution.set_token_usage(
            response.usage.prompt_tokens,
            response.usage.completion_tokens,
            estimate_cost_usd(response.usage.prompt_tokens, response.usage.completion_tokens),
        )
    return response.choices[0].message.content.strip()
