"""Build the pricing-agent SQLite database: schema + a large, realistic
synthetic dataset.

This is NOT real GE Aerospace or any proprietary data -- that isn't public,
for obvious reasons. It's a procedurally generated dataset (~150 parts)
with internally consistent cost/margin/inventory/lifecycle logic, built
from the same pricing policy the agents actually enforce, so the generated
data exercises the same auto-approve/exception paths at realistic scale.

The catalog is engine-parts-centric: every part belongs to one of 10
jet-engine part segments (HPT Blades, LLP, etc.), applies to one or more
real engine models, carries 3 years of price/sales history (what the
escalation-% lookup for "Pricing Information" requests computes from), a
ship-hold code (not just a shippable boolean), and a slice of parts have
alternates and/or supersessions.

Run with: python -m scripts.build_database
"""
import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path

DB_PATH = Path(__file__).parent.parent / "data" / "pricing.db"
SCHEMA_PATH = Path(__file__).parent / "schema.sql"

RNG = random.Random(42)  # fixed seed -> reproducible dataset across re-runs
TODAY = date(2026, 11, 19)
PART_COUNT = 150

# ---------- Reference data ----------

# "categories" in the schema -- the part-segment taxonomy for this POC.
SEGMENTS = [
    "HPT Blades", "HPT Nozzles", "HPT Shrouds", "Consumables", "LLP",
    "HPC Blades", "HPC Vanes", "Frames and Cases", "Kits", "Assemblies and Modules",
]
SEGMENT_WEIGHTS = [18, 12, 10, 25, 12, 18, 12, 15, 13, 15]  # sums to PART_COUNT

ENGINE_MODELS = [
    ("CFM56-5B", "CFM56-5B"), ("CFM56-7B", "CFM56-7B"),
    ("CF6-80C2", "CF6-80C2"), ("CF34-3", "CF34-3"), ("CF34-8E", "CF34-8E"),
    ("GE90-94B", "GE90-94B"), ("GE90-115B", "GE90-115B"),
    ("GEnx-1B", "GEnx-1B"), ("GE9X", "GE9X"),
    ("LEAP-1A", "LEAP-1A"), ("LEAP-1B", "LEAP-1B"),
]
# Rough "engine family" grouping so a part's applicability list stays
# plausible (a CFM56 LLP doesn't also fit a GE90).
ENGINE_FAMILIES = {
    "CFM56": ["CFM56-5B", "CFM56-7B"],
    "CF6": ["CF6-80C2"],
    "CF34": ["CF34-3", "CF34-8E"],
    "GE90": ["GE90-94B", "GE90-115B"],
    "GEnx": ["GEnx-1B"],
    "GE9X": ["GE9X"],
    "LEAP": ["LEAP-1A", "LEAP-1B"],
}

MANUFACTURERS = [
    ("GE", "GE Aerospace"), ("CFMI", "CFM International"),
    ("SAFRAN", "Safran Aircraft Engines"), ("HON", "Honeywell"),
    ("COLLINS", "Collins Aerospace"), ("PARKER", "Parker Aerospace"),
    ("WOODWARD", "Woodward Inc."), ("MTU", "MTU Aero Engines"),
    ("IHI", "IHI Corporation"), ("PW", "Pratt & Whitney"),
]

SUPPLIERS = [
    ("AERSALE", "AerSale"), ("VASAERO", "VAS Aero Services"),
    ("CHROMALLOY", "Chromalloy"), ("STDAERO", "StandardAero"),
    ("COMPCTRL", "Component Control"), ("AARCORP", "AAR Corp"),
    ("LHT", "Lufthansa Technik"), ("DELTATO", "Delta TechOps"),
]

LIFECYCLE_STATUSES = ["Active", "Obsolete", "Life-Time-Buy"]
LIFECYCLE_WEIGHTS = [0.82, 0.10, 0.08]

WAREHOUSES = [
    "Evendale, OH", "Wichita, KS", "Cincinnati, OH", "Celma, Brazil",
    "Villaroche, France", "Singapore", "Petersburg, FL", "Dallas, TX",
]

SHIP_CODES = [
    ("X", "Ready to ship - no restrictions", True),
    ("Y", "Ships with configuration/traceability note", True),
    ("A", "AOG priority release", True),
    ("N", "Not shippable - engineering hold", False),
    ("1", "Quality hold", False),
    ("2", "Awaiting certification paperwork", False),
]

# cost range ($), lead-time range (days), on-hand stock range, manufacturer codes
SEGMENT_PROFILE = {
    "HPT Blades":             {"cost": (3500, 28000),   "lead": (30, 120), "stock": (0, 40),   "mfrs": ["GE", "SAFRAN", "MTU"]},
    "HPT Nozzles":            {"cost": (5000, 35000),   "lead": (30, 120), "stock": (0, 30),   "mfrs": ["GE", "SAFRAN"]},
    "HPT Shrouds":            {"cost": (2500, 18000),   "lead": (21, 90),  "stock": (0, 40),   "mfrs": ["GE", "MTU", "IHI"]},
    "Consumables":            {"cost": (5, 400),        "lead": (1, 10),   "stock": (500, 20000), "mfrs": ["PARKER", "WOODWARD", "HON"]},
    "LLP":                    {"cost": (40000, 450000), "lead": (60, 240), "stock": (0, 8),    "mfrs": ["GE", "CFMI", "PW"]},
    "HPC Blades":             {"cost": (800, 9000),     "lead": (21, 75),  "stock": (0, 60),   "mfrs": ["GE", "SAFRAN", "IHI"]},
    "HPC Vanes":              {"cost": (600, 7000),     "lead": (21, 75),  "stock": (0, 60),   "mfrs": ["GE", "MTU"]},
    "Frames and Cases":       {"cost": (6000, 120000),  "lead": (45, 150), "stock": (0, 15),   "mfrs": ["GE", "CFMI", "SAFRAN"]},
    "Kits":                   {"cost": (300, 12000),    "lead": (7, 45),   "stock": (10, 300), "mfrs": ["HON", "COLLINS", "WOODWARD"]},
    "Assemblies and Modules": {"cost": (25000, 600000), "lead": (90, 270), "stock": (0, 6),    "mfrs": ["GE", "CFMI", "PW", "SAFRAN"]},
}

DESC_TEMPLATES = {
    "HPT Blades":             {"types": ["HPT Stage 1 Blade", "HPT Stage 2 Blade", "HPT Rotor Blade"], "attrs": ["Single Crystal", "Film Cooled", "Shrouded"], "materials": ["Nickel Superalloy", "CMSX-4"]},
    "HPT Nozzles":            {"types": ["HPT Nozzle Guide Vane", "HPT Nozzle Segment", "HPT Nozzle Assembly"], "attrs": ["Stage 1", "Stage 2", "Film Cooled"], "materials": ["Cobalt Alloy", "Nickel Superalloy"]},
    "HPT Shrouds":            {"types": ["HPT Shroud Segment", "HPT Shroud Block", "HPT Outer Air Seal"], "attrs": ["Stage 1", "Stage 2", "Abradable"], "materials": ["Ceramic Coated", "Nickel Alloy"]},
    "Consumables":            {"types": ["O-Ring", "Gasket", "Seal", "Lockwire", "Washer", "Clip"], "attrs": ["Fuel System", "Hydraulic", "HPT Stage 1", "General Use"], "materials": ["Viton", "Silicone", "PTFE"]},
    "LLP":                    {"types": ["HPC Disk", "HPT Disk", "Fan Disk", "Main Shaft", "HPC Spool"], "attrs": ["Stage 1", "Stage 2", "Forward", "Aft"], "materials": ["Titanium Alloy", "Nickel Superalloy"]},
    "HPC Blades":             {"types": ["HPC Rotor Blade", "HPC Stage Blade"], "attrs": ["Stage 1", "Stage 2", "Stage 3", "Stage 4"], "materials": ["Titanium Alloy", "Stainless Steel"]},
    "HPC Vanes":              {"types": ["HPC Stator Vane", "HPC Variable Vane"], "attrs": ["Stage 1", "Stage 2", "Stage 3"], "materials": ["Titanium Alloy", "Stainless Steel"]},
    "Frames and Cases":       {"types": ["Compressor Case", "Turbine Frame", "Combustor Case", "Fan Case"], "attrs": ["Forward", "Aft", "Mid"], "materials": ["Titanium", "Inconel"]},
    "Kits":                   {"types": ["Overhaul Kit", "Repair Kit", "Hardware Kit", "Seal Kit"], "attrs": ["HPT Module", "HPC Module", "Accessory Gearbox"], "materials": []},
    "Assemblies and Modules": {"types": ["HPT Module Assembly", "HPC Module Assembly", "Fan Module", "Combustor Assembly"], "attrs": ["Complete", "Partial", "Exchange"], "materials": []},
}

# ---------- Pricing policy (same values used by pricing_engine.py's thresholds) ----------

POLICY_GLOBAL = {
    "min_margin_pct": 25.0,
    "target_margin_pct": 45.0,
    "max_margin_pct": 65.0,
    "max_price_increase_pct_without_approval": 10.0,
    "max_price_decrease_pct_without_approval": 10.0,
}

CATEGORY_OVERRIDES = {
    "LLP": {"target_margin_pct": 42.0, "min_margin_pct": 28.0},
    "Assemblies and Modules": {"target_margin_pct": 40.0, "min_margin_pct": 25.0},
    "Consumables": {"target_margin_pct": 48.0, "min_margin_pct": 30.0},
}

LIFECYCLE_OVERRIDES = {
    "Obsolete": {"requires_approval": True, "note": "Obsolete parts require pricing leader approval regardless of margin."},
    "Life-Time-Buy": {"min_margin_pct": 15.0, "requires_approval": True, "note": "LTB parts have constrained supply; min margin floor relaxed but still flagged for review."},
}

# Modest annual list-price escalation per segment, used to generate 3 years
# of believable price history (and therefore a real, non-fabricated
# escalation % for Pricing Information requests to compute from).
SEGMENT_ESCALATION_PCT = {
    "HPT Blades": 5.5, "HPT Nozzles": 5.0, "HPT Shrouds": 4.5,
    "Consumables": 3.0, "LLP": 6.5, "HPC Blades": 4.5, "HPC Vanes": 4.0,
    "Frames and Cases": 5.0, "Kits": 3.5, "Assemblies and Modules": 5.5,
}


def resolve_thresholds(category: str, lifecycle: str) -> dict:
    thresholds = dict(POLICY_GLOBAL)
    thresholds.update(CATEGORY_OVERRIDES.get(category, {}))
    lifecycle_override = LIFECYCLE_OVERRIDES.get(lifecycle, {})
    if "min_margin_pct" in lifecycle_override:
        thresholds["min_margin_pct"] = lifecycle_override["min_margin_pct"]
    return thresholds


# ---------- Generators ----------

_used_part_numbers = set()

SEGMENT_PREFIX = {
    "HPT Blades": "HPTB", "HPT Nozzles": "HPTN", "HPT Shrouds": "HPTS",
    "Consumables": "CSM", "LLP": "LLP", "HPC Blades": "HPCB",
    "HPC Vanes": "HPCV", "Frames and Cases": "FRM", "Kits": "KIT",
    "Assemblies and Modules": "ASM",
}


def gen_part_number(segment: str) -> str:
    n = lambda a, b: RNG.randint(a, b)
    prefix = SEGMENT_PREFIX[segment]
    for _ in range(50):
        pn = f"{prefix}-{n(10000, 99999)}-{RNG.choice(['A', 'B', 'C'])}{n(1, 9)}"
        if pn not in _used_part_numbers:
            _used_part_numbers.add(pn)
            return pn
    raise RuntimeError(f"Could not generate a unique part number for {segment}")


def gen_description(segment: str) -> str:
    t = DESC_TEMPLATES[segment]
    pieces = [RNG.choice(t["types"])]
    if t["attrs"]:
        pieces.append(RNG.choice(t["attrs"]))
    if t["materials"]:
        pieces.append(RNG.choice(t["materials"]))
    return ", ".join(pieces)


def gen_pricing(segment: str, lifecycle: str, cost: float) -> float:
    """Pick a current_list_price. Most parts land near the target margin
    (compliant); a slice land below the margin floor, and another slice
    land far from the target margin (compliant on margin, but a big enough
    price swing to trip the price-change-without-approval flag) -- this is
    what keeps the Decision Gate's exception paths exercised at scale."""
    thresholds = resolve_thresholds(segment, lifecycle)
    roll = RNG.random()

    if roll < 0.82:
        margin = thresholds["target_margin_pct"] + RNG.uniform(-1.5, 1.5)
    elif roll < 0.92:
        margin = thresholds["min_margin_pct"] - RNG.uniform(1, 10)  # can go negative
    else:
        direction = RNG.choice([-1, 1])
        margin = thresholds["target_margin_pct"] + direction * RNG.uniform(15, 25)
        margin = max(margin, thresholds["min_margin_pct"] + 2)

    margin = min(margin, 90)
    return round(cost / (1 - margin / 100), 2)


def gen_inventory(segment: str, lifecycle: str):
    profile = SEGMENT_PROFILE[segment]
    lead_lo, lead_hi = profile["lead"]
    stock_lo, stock_hi = profile["stock"]

    if lifecycle == "Obsolete":
        on_hand = 0 if RNG.random() < 0.6 else RNG.randint(0, max(1, stock_lo // 10 or 1))
        lead_time = lead_hi * RNG.randint(2, 4)
    elif lifecycle == "Life-Time-Buy":
        on_hand = RNG.randint(max(1, stock_lo // 20 or 1), max(2, stock_lo // 5 or 2))
        lead_time = int(lead_hi * RNG.uniform(1.5, 2.5))
    else:
        on_hand = RNG.randint(stock_lo, stock_hi) if stock_hi > stock_lo else stock_hi
        lead_time = RNG.randint(lead_lo, lead_hi)

    allocated = int(on_hand * RNG.uniform(0.05, 0.3))
    available = max(0, on_hand - allocated)
    warehouse = RNG.choice(WAREHOUSES)

    if available > 0:
        ship_code = RNG.choices(["X", "Y", "A"], weights=[70, 20, 10], k=1)[0]
    else:
        ship_code = RNG.choices(["N", "1", "2"], weights=[50, 30, 20], k=1)[0]

    return on_hand, allocated, available, warehouse, ship_code, lead_time


def gen_sales_history(segment: str, lifecycle: str):
    stock_ceiling = SEGMENT_PROFILE[segment]["stock"][1]

    if lifecycle == "Obsolete":
        days_ago = RNG.randint(400, 900)
        ttm = RNG.choice([0, 0, 0, 1, 2])
    elif lifecycle == "Life-Time-Buy":
        days_ago = RNG.randint(60, 300)
        ttm = RNG.randint(1, 10)
    else:
        days_ago = RNG.randint(0, 45)
        if stock_ceiling >= 5000:
            ttm = RNG.randint(100, 800)
        elif stock_ceiling < 50:
            ttm = RNG.randint(0, 8)
        else:
            ttm = RNG.randint(5, 80)

    last_sold_date = (TODAY - timedelta(days=days_ago)).isoformat()
    return last_sold_date, ttm


def build():
    DB_PATH.parent.mkdir(exist_ok=True)
    if DB_PATH.exists():
        DB_PATH.unlink()

    conn = sqlite3.connect(DB_PATH)
    conn.executescript(SCHEMA_PATH.read_text())

    # Lookup tables -- insert in fixed order so id == list index + 1.
    conn.executemany("INSERT INTO categories (id, name) VALUES (?, ?)", list(enumerate(SEGMENTS, start=1)))
    segment_ids = {name: i for i, name in enumerate(SEGMENTS, start=1)}

    conn.executemany(
        "INSERT INTO engine_models (id, code, name) VALUES (?, ?, ?)",
        [(i, code, name) for i, (code, name) in enumerate(ENGINE_MODELS, start=1)],
    )
    engine_model_ids = {code: i for i, (code, _) in enumerate(ENGINE_MODELS, start=1)}

    conn.executemany(
        "INSERT INTO manufacturers (id, code, name) VALUES (?, ?, ?)",
        [(i, code, name) for i, (code, name) in enumerate(MANUFACTURERS, start=1)],
    )
    manufacturer_ids = {code: i for i, (code, _) in enumerate(MANUFACTURERS, start=1)}

    conn.executemany(
        "INSERT INTO suppliers (id, code, name) VALUES (?, ?, ?)",
        [(i, code, name) for i, (code, name) in enumerate(SUPPLIERS, start=1)],
    )
    supplier_ids = {code: i for i, (code, _) in enumerate(SUPPLIERS, start=1)}

    conn.executemany("INSERT INTO lifecycle_statuses (id, name) VALUES (?, ?)", list(enumerate(LIFECYCLE_STATUSES, start=1)))
    lifecycle_ids = {name: i for i, name in enumerate(LIFECYCLE_STATUSES, start=1)}

    conn.executemany(
        "INSERT INTO warehouses (id, name, location) VALUES (?, ?, ?)",
        [(i, name, name) for i, name in enumerate(WAREHOUSES, start=1)],
    )
    warehouse_ids = {name: i for i, name in enumerate(WAREHOUSES, start=1)}

    conn.executemany("INSERT INTO ship_codes (code, description, is_shippable) VALUES (?, ?, ?)", SHIP_CODES)

    # Pricing policy tables
    conn.execute(
        "INSERT INTO policy_global VALUES (1, ?, ?, ?, ?, ?)",
        (
            POLICY_GLOBAL["min_margin_pct"], POLICY_GLOBAL["target_margin_pct"], POLICY_GLOBAL["max_margin_pct"],
            POLICY_GLOBAL["max_price_increase_pct_without_approval"], POLICY_GLOBAL["max_price_decrease_pct_without_approval"],
        ),
    )
    for segment, override in CATEGORY_OVERRIDES.items():
        conn.execute(
            "INSERT INTO category_policy_overrides (category_id, target_margin_pct, min_margin_pct) VALUES (?, ?, ?)",
            (segment_ids[segment], override.get("target_margin_pct"), override.get("min_margin_pct")),
        )
    for lifecycle, override in LIFECYCLE_OVERRIDES.items():
        conn.execute(
            "INSERT INTO lifecycle_policy_overrides (lifecycle_status_id, min_margin_pct, requires_approval, note) VALUES (?, ?, ?, ?)",
            (lifecycle_ids[lifecycle], override.get("min_margin_pct"), int(override.get("requires_approval", False)), override.get("note")),
        )

    # ---------- Generate parts ----------
    segment_sequence = []
    for segment, weight in zip(SEGMENTS, SEGMENT_WEIGHTS):
        segment_sequence.extend([segment] * weight)
    RNG.shuffle(segment_sequence)
    assert len(segment_sequence) == PART_COUNT

    stats = {"Active": 0, "Obsolete": 0, "Life-Time-Buy": 0, "flagged": 0}
    parts_by_segment: dict[str, list[str]] = {s: [] for s in SEGMENTS}

    for segment in segment_sequence:
        part_number = gen_part_number(segment)
        parts_by_segment[segment].append(part_number)
        description = gen_description(segment)
        manufacturer_code = RNG.choice(SEGMENT_PROFILE[segment]["mfrs"])
        supplier_code = RNG.choice(SUPPLIERS)[0]
        lifecycle = RNG.choices(LIFECYCLE_STATUSES, weights=LIFECYCLE_WEIGHTS, k=1)[0]
        stats[lifecycle] += 1

        conn.execute(
            "INSERT INTO parts (part_number, description, category_id, manufacturer_id, supplier_id, lifecycle_status_id, uom) "
            "VALUES (?, ?, ?, ?, ?, ?, 'EA')",
            (part_number, description, segment_ids[segment], manufacturer_ids[manufacturer_code], supplier_ids[supplier_code], lifecycle_ids[lifecycle]),
        )

        # Engine model applicability: 1-3 models from one randomly chosen family.
        family = RNG.choice(list(ENGINE_FAMILIES.keys()))
        family_models = ENGINE_FAMILIES[family]
        applicable = RNG.sample(family_models, k=min(len(family_models), RNG.randint(1, 2)))
        for code in applicable:
            conn.execute(
                "INSERT INTO part_engine_models (part_number, engine_model_id) VALUES (?, ?)",
                (part_number, engine_model_ids[code]),
            )

        cost_lo, cost_hi = SEGMENT_PROFILE[segment]["cost"]
        standard_cost = round(RNG.uniform(cost_lo, cost_hi), 2)
        actual_cost = round(standard_cost * RNG.uniform(0.95, 1.08), 2)
        conn.execute(
            "INSERT INTO costs (part_number, standard_cost, actual_cost, currency) VALUES (?, ?, ?, 'USD')",
            (part_number, standard_cost, actual_cost),
        )

        on_hand, allocated, available, warehouse, ship_code, lead_time = gen_inventory(segment, lifecycle)
        shipable = 1 if dict((c, s) for c, _, s in SHIP_CODES)[ship_code] else 0
        conn.execute(
            "INSERT INTO inventory (part_number, on_hand_qty, allocated_qty, available_qty, warehouse_id, ship_code, shipable, lead_time_days) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (part_number, on_hand, allocated, available, warehouse_ids[warehouse], ship_code, shipable, lead_time),
        )

        list_price = gen_pricing(segment, lifecycle, actual_cost)
        last_sold_price = round(list_price * RNG.uniform(0.96, 0.995), 2)
        last_sold_date, ttm = gen_sales_history(segment, lifecycle)
        conn.execute(
            "INSERT INTO price_history (part_number, current_list_price, last_sold_price, last_sold_date, transactions_ttm, currency) "
            "VALUES (?, ?, ?, ?, ?, 'USD')",
            (part_number, list_price, last_sold_price, last_sold_date, ttm),
        )

        # 3 years of price/sales history, trending down to current_list_price
        # at an escalation rate typical for the segment (so escalation-%
        # lookups compute a real, internally-consistent number).
        esc = SEGMENT_ESCALATION_PCT[segment] / 100
        for years_ago in (2, 1, 0):
            year = TODAY.year - years_ago
            year_price = round(list_price / ((1 + esc) ** years_ago), 2)
            conn.execute(
                "INSERT INTO price_history_yearly (part_number, year, list_price) VALUES (?, ?, ?)",
                (part_number, year, year_price),
            )
            year_units = max(0, int(ttm * RNG.uniform(0.7, 1.3) / 3))
            conn.execute(
                "INSERT INTO sales_history_yearly (part_number, year, units_sold, revenue) VALUES (?, ?, ?, ?)",
                (part_number, year, year_units, round(year_units * year_price, 2)),
            )

        thresholds = resolve_thresholds(segment, lifecycle)
        margin_pct = (list_price - actual_cost) / list_price * 100
        recommended = round(actual_cost / (1 - thresholds["target_margin_pct"] / 100), 2)
        price_change_pct = (recommended - list_price) / list_price * 100
        flagged = (
            margin_pct < thresholds["min_margin_pct"]
            or lifecycle in LIFECYCLE_OVERRIDES
            or abs(price_change_pct) > thresholds["max_price_increase_pct_without_approval"]
        )
        if flagged:
            stats["flagged"] += 1

    # ---------- Alternates and supersessions (within the same segment) ----------
    for segment, part_numbers in parts_by_segment.items():
        if len(part_numbers) < 2:
            continue
        pool = list(part_numbers)
        RNG.shuffle(pool)

        # ~15% of parts in this segment get an alternate (seeded both directions).
        alt_count = max(0, int(len(pool) * 0.15) // 2)
        for i in range(alt_count):
            a, b = pool[i * 2], pool[i * 2 + 1]
            conn.execute("INSERT OR IGNORE INTO part_alternates (part_number, alternate_part_number) VALUES (?, ?)", (a, b))
            conn.execute("INSERT OR IGNORE INTO part_alternates (part_number, alternate_part_number) VALUES (?, ?)", (b, a))

        # ~10% get a supersession pair (old -> new), drawn from the remaining pool.
        remaining = pool[alt_count * 2:]
        super_count = max(0, int(len(pool) * 0.10) // 2)
        for i in range(min(super_count, len(remaining) // 2)):
            old, new = remaining[i * 2], remaining[i * 2 + 1]
            conn.execute("INSERT OR IGNORE INTO part_supersessions (old_part_number, new_part_number) VALUES (?, ?)", (old, new))

    conn.commit()
    conn.close()

    print(f"Built {DB_PATH} with {PART_COUNT} parts across {len(SEGMENTS)} segments.")
    print(f"  Lifecycle: {stats['Active']} Active, {stats['Obsolete']} Obsolete, {stats['Life-Time-Buy']} Life-Time-Buy")
    print(f"  Would route to pricing leader review: {stats['flagged']} of {PART_COUNT} ({stats['flagged'] / PART_COUNT * 100:.0f}%)")


if __name__ == "__main__":
    build()
