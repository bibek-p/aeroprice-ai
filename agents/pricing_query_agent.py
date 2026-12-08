"""Pricing Query Agent.

Handles "Pricing query" requests -- a requestor asking why a part's price
jumped sharply, or why a part isn't showing a current price in the system.
Always routes to a human; this agent's job is only to gather real
supporting facts and draft an investigation note, never to resolve the
question itself.
"""
import json

from agents.llm_client import chat_completion_with_retry, estimate_cost_usd

SYSTEM_INSTRUCTION = """You are drafting an investigation note for a pricing leader at an
aerospace spare parts business. A requestor has submitted a pricing query -- for example,
why a part's price jumped sharply, or why a part isn't showing a current price in the
system. You will receive the requestor's question plus whatever real part data (cost,
price history, inventory, alternates, supersessions) is available.

Write a short, factual investigation note (3-5 sentences) that:
1. Restates the requestor's question in one sentence
2. Summarizes the relevant real data that is available (or explicitly says what's missing)
3. If the facts include a "superseded_by" entry, explicitly call out that this part has been
   superseded by a newer part number and its current price -- this is usually the direct
   answer to "why isn't this part showing a current price"
4. If the facts include "alternates", mention them as a substitute option worth considering
5. Does NOT answer or resolve the question -- a pricing leader makes that call

Respond with ONLY the investigation note text -- no JSON, no markdown, no preamble.
"""


def draft_investigation_note(question: str, facts: dict, execution=None) -> str:
    response = chat_completion_with_retry(
        messages=[
            {"role": "system", "content": SYSTEM_INSTRUCTION},
            {"role": "user", "content": json.dumps({"question": question, "facts": facts})},
        ],
    )
    if execution is not None and response.usage is not None:
        execution.set_token_usage(
            response.usage.prompt_tokens,
            response.usage.completion_tokens,
            estimate_cost_usd(response.usage.prompt_tokens, response.usage.completion_tokens),
        )
    return response.choices[0].message.content.strip()
