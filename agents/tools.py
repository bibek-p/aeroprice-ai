"""Lookup functions the agent can call as tools.

Each one is a SQL query against data/pricing.db (see scripts/build_database.py
for the schema and seed data) -- not an in-memory dict. Unlike Gemini (which
can build a tool schema straight from a function's docstring and type
hints), the OpenAI Chat Completions API needs an explicit JSON schema per
tool -- TOOL_SCHEMAS below. TOOL_FUNCTIONS maps each schema's name back to
the actual Python function so the agent's manual tool-calling loop can
execute whichever one the model asks for.

Functions below the tool-schema section (engine models, alternates,
supersessions, yearly history, escalation %) are plain DB-access helpers,
not LLM tools -- they back the Pricing Information / Query / Update request
types directly, without going through a tool-calling loop.
"""
from agents.db import get_connection


def get_part_master(part_number: str) -> dict:
    """Look up master data for a spare part: description, part segment, applicable engine models, and lifecycle status.

    Args:
        part_number: The part number to look up, e.g. "HPTB-12345-A1".
    """
    conn = get_connection()
    row = conn.execute(
        """
        SELECT p.part_number, p.description, c.name AS category,
               ls.name AS lifecycle_status, p.uom, m.name AS manufacturer, m.code AS manufacturer_code,
               s.name AS supplier, s.code AS supplier_code
        FROM parts p
        JOIN categories c ON c.id = p.category_id
        JOIN lifecycle_statuses ls ON ls.id = p.lifecycle_status_id
        JOIN manufacturers m ON m.id = p.manufacturer_id
        JOIN suppliers s ON s.id = p.supplier_id
        WHERE p.part_number = ?
        """,
        (part_number,),
    ).fetchone()

    if row is None:
        conn.close()
        return {"error": f"Part {part_number} not found in parts master."}

    result = dict(row)
    result["engine_models"] = [
        r["code"] for r in conn.execute(
            "SELECT em.code FROM part_engine_models pem JOIN engine_models em ON em.id = pem.engine_model_id "
            "WHERE pem.part_number = ? ORDER BY em.code",
            (part_number,),
        ).fetchall()
    ]
    conn.close()
    return result


def get_cost_data(part_number: str) -> dict:
    """Look up standard and actual manufacturing cost for a spare part.

    Args:
        part_number: The part number to look up.
    """
    conn = get_connection()
    row = conn.execute(
        "SELECT part_number, standard_cost, actual_cost, currency FROM costs WHERE part_number = ?",
        (part_number,),
    ).fetchone()
    conn.close()

    if row is None:
        return {"error": f"No cost data found for {part_number}."}
    return dict(row)


def get_inventory_status(part_number: str) -> dict:
    """Look up on-hand quantity, available quantity, ship code, shipability, and lead time for a spare part.

    Args:
        part_number: The part number to look up.
    """
    conn = get_connection()
    row = conn.execute(
        """
        SELECT i.part_number, i.on_hand_qty, i.allocated_qty, i.available_qty,
               w.name AS warehouse, i.ship_code, sc.description AS ship_code_description,
               i.shipable, i.lead_time_days
        FROM inventory i
        JOIN warehouses w ON w.id = i.warehouse_id
        JOIN ship_codes sc ON sc.code = i.ship_code
        WHERE i.part_number = ?
        """,
        (part_number,),
    ).fetchone()
    conn.close()

    if row is None:
        return {"error": f"No inventory data found for {part_number}."}
    result = dict(row)
    result["shipable"] = bool(result["shipable"])
    return result


def get_price_history(part_number: str) -> dict:
    """Look up current list price, last sold price/date, and transaction volume for a spare part.

    Args:
        part_number: The part number to look up.
    """
    conn = get_connection()
    row = conn.execute(
        """
        SELECT part_number, current_list_price, last_sold_price, last_sold_date, transactions_ttm, currency
        FROM price_history WHERE part_number = ?
        """,
        (part_number,),
    ).fetchone()
    conn.close()

    if row is None:
        return {"error": f"No price history found for {part_number}."}
    return dict(row)


def list_all_parts() -> list[dict]:
    """Return the full parts master list, sorted by part number. Used by the web UI's part picker."""
    conn = get_connection()
    rows = conn.execute(
        """
        SELECT p.part_number, p.description, c.name AS category,
               ls.name AS lifecycle_status, p.uom, m.name AS manufacturer
        FROM parts p
        JOIN categories c ON c.id = p.category_id
        JOIN lifecycle_statuses ls ON ls.id = p.lifecycle_status_id
        JOIN manufacturers m ON m.id = p.manufacturer_id
        ORDER BY p.part_number
        """
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def list_all_categories() -> list[str]:
    """Distinct part-segment names from the catalog -- used to populate the
    segment picker when an admin assigns an approver, and for policy overrides."""
    conn = get_connection()
    rows = conn.execute("SELECT name FROM categories ORDER BY name").fetchall()
    conn.close()
    return [row["name"] for row in rows]


def list_all_engine_models() -> list[dict]:
    """All engine models in the catalog -- used to populate the engine-model
    picker for Pricing Information requests."""
    conn = get_connection()
    rows = conn.execute("SELECT code, name FROM engine_models ORDER BY code").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_engine_models_for_part(part_number: str) -> list[str]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT em.code FROM part_engine_models pem JOIN engine_models em ON em.id = pem.engine_model_id "
        "WHERE pem.part_number = ? ORDER BY em.code",
        (part_number,),
    ).fetchall()
    conn.close()
    return [r["code"] for r in rows]


def get_alternates(part_number: str) -> list[dict]:
    """Interchangeable parts for this part number, with their current price/cost."""
    conn = get_connection()
    rows = conn.execute(
        """
        SELECT pa.alternate_part_number AS part_number, p.description,
               ph.current_list_price, c.actual_cost
        FROM part_alternates pa
        JOIN parts p ON p.part_number = pa.alternate_part_number
        LEFT JOIN price_history ph ON ph.part_number = pa.alternate_part_number
        LEFT JOIN costs c ON c.part_number = pa.alternate_part_number
        WHERE pa.part_number = ?
        """,
        (part_number,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_supersessions(part_number: str) -> dict:
    """Supersedure chain for this part: what it was superseded by (if
    retired), and what it supersedes (if it's the newer configuration)."""
    conn = get_connection()
    superseded_by = conn.execute(
        """
        SELECT ps.new_part_number AS part_number, p.description, ph.current_list_price, c.actual_cost
        FROM part_supersessions ps
        JOIN parts p ON p.part_number = ps.new_part_number
        LEFT JOIN price_history ph ON ph.part_number = ps.new_part_number
        LEFT JOIN costs c ON c.part_number = ps.new_part_number
        WHERE ps.old_part_number = ?
        """,
        (part_number,),
    ).fetchall()
    supersedes = conn.execute(
        """
        SELECT ps.old_part_number AS part_number, p.description, ph.current_list_price, c.actual_cost
        FROM part_supersessions ps
        JOIN parts p ON p.part_number = ps.old_part_number
        LEFT JOIN price_history ph ON ph.part_number = ps.old_part_number
        LEFT JOIN costs c ON c.part_number = ps.old_part_number
        WHERE ps.new_part_number = ?
        """,
        (part_number,),
    ).fetchall()
    conn.close()
    return {
        "superseded_by": [dict(r) for r in superseded_by],
        "supersedes": [dict(r) for r in supersedes],
    }


def get_yearly_price_history(part_number: str) -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT year, list_price FROM price_history_yearly WHERE part_number = ? ORDER BY year",
        (part_number,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_yearly_sales_history(part_number: str) -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT year, units_sold, revenue FROM sales_history_yearly WHERE part_number = ? ORDER BY year",
        (part_number,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def compute_escalation_pct(segment: str | None = None, engine_model_code: str | None = None) -> dict:
    """Average year-over-year list-price escalation %, computed for real
    from price_history_yearly -- for a part segment, an engine model, or
    both. This is what a "Pricing Information" request answers; nothing
    here is a stored/fabricated rate."""
    conn = get_connection()
    query = """
        SELECT phy.part_number, phy.year, phy.list_price
        FROM price_history_yearly phy
        JOIN parts p ON p.part_number = phy.part_number
        JOIN categories c ON c.id = p.category_id
    """
    conditions = []
    params: list = []
    if engine_model_code:
        query += """
            JOIN part_engine_models pem ON pem.part_number = p.part_number
            JOIN engine_models em ON em.id = pem.engine_model_id
        """
        conditions.append("em.code = ?")
        params.append(engine_model_code)
    if segment:
        conditions.append("c.name = ?")
        params.append(segment)
    if conditions:
        query += " WHERE " + " AND ".join(conditions)
    query += " ORDER BY phy.part_number, phy.year"

    rows = conn.execute(query, params).fetchall()
    conn.close()

    by_part: dict[str, list[tuple[int, float]]] = {}
    for r in rows:
        by_part.setdefault(r["part_number"], []).append((r["year"], r["list_price"]))

    yoy_rates = []
    for series in by_part.values():
        series.sort()
        for (_, p1), (_, p2) in zip(series, series[1:]):
            if p1 > 0:
                yoy_rates.append((p2 - p1) / p1 * 100)

    if not yoy_rates:
        return {
            "segment": segment, "engine_model": engine_model_code,
            "part_count": len(by_part), "escalation_pct": None,
            "note": "No matching parts with price history found.",
        }

    return {
        "segment": segment,
        "engine_model": engine_model_code,
        "part_count": len(by_part),
        "escalation_pct": round(sum(yoy_rates) / len(yoy_rates), 2),
    }


def get_escalation_breakdown(segment: str | None = None, engine_model_code: str | None = None) -> list[dict]:
    """Per-part detail backing a compute_escalation_pct() result -- each
    matching part's own average YoY escalation, so a Pricing Information
    narrative can cite which specific parts are driving the number instead
    of just reporting one aggregate percentage."""
    conn = get_connection()
    query = """
        SELECT phy.part_number, p.description, phy.year, phy.list_price
        FROM price_history_yearly phy
        JOIN parts p ON p.part_number = phy.part_number
        JOIN categories c ON c.id = p.category_id
    """
    conditions = []
    params: list = []
    if engine_model_code:
        query += """
            JOIN part_engine_models pem ON pem.part_number = p.part_number
            JOIN engine_models em ON em.id = pem.engine_model_id
        """
        conditions.append("em.code = ?")
        params.append(engine_model_code)
    if segment:
        conditions.append("c.name = ?")
        params.append(segment)
    if conditions:
        query += " WHERE " + " AND ".join(conditions)
    query += " ORDER BY phy.part_number, phy.year"

    rows = conn.execute(query, params).fetchall()
    conn.close()

    by_part: dict[str, dict] = {}
    for r in rows:
        entry = by_part.setdefault(r["part_number"], {"description": r["description"], "series": []})
        entry["series"].append((r["year"], r["list_price"]))

    breakdown = []
    for part_number, entry in by_part.items():
        series = sorted(entry["series"])
        yoy_rates = [
            (p2 - p1) / p1 * 100
            for (_, p1), (_, p2) in zip(series, series[1:])
            if p1 > 0
        ]
        if not yoy_rates:
            continue
        breakdown.append({
            "part_number": part_number,
            "description": entry["description"],
            "first_year_price": series[0][1],
            "last_year_price": series[-1][1],
            "escalation_pct": round(sum(yoy_rates) / len(yoy_rates), 2),
        })

    breakdown.sort(key=lambda x: x["escalation_pct"], reverse=True)
    return breakdown


def _schema(name: str, description: str) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": {
                    "part_number": {"type": "string", "description": "The part number to look up."}
                },
                "required": ["part_number"],
            },
        },
    }


_PART_MASTER_SCHEMA = _schema("get_part_master", "Look up master data for a spare part: description, part segment, applicable engine models, and lifecycle status.")
_COST_DATA_SCHEMA = _schema("get_cost_data", "Look up standard and actual manufacturing cost for a spare part.")
_INVENTORY_SCHEMA = _schema("get_inventory_status", "Look up on-hand quantity, available quantity, ship code, shipability, and lead time for a spare part.")
_PRICE_HISTORY_SCHEMA = _schema("get_price_history", "Look up current list price, last sold price/date, and transaction volume for a spare part.")

# Each specialist agent gets only the tool schema(s) relevant to its job --
# this mirrors the diagram's system boundaries: Enterprise Data Retrieval,
# Inventory & Shipability, and Cost & Margin each own a different "system."
DATA_RETRIEVAL_TOOL_SCHEMAS = [_PART_MASTER_SCHEMA]
INVENTORY_TOOL_SCHEMAS = [_INVENTORY_SCHEMA]
COST_MARGIN_TOOL_SCHEMAS = [_COST_DATA_SCHEMA, _PRICE_HISTORY_SCHEMA]

TOOL_FUNCTIONS = {
    "get_part_master": get_part_master,
    "get_cost_data": get_cost_data,
    "get_inventory_status": get_inventory_status,
    "get_price_history": get_price_history,
}
