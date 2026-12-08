-- Normalized schema for the pricing agent MVP.
-- Lookup tables (categories, manufacturers, lifecycle_statuses, warehouses,
-- engine_models, ship_codes, suppliers) exist so parts/inventory reference
-- IDs, not repeated strings -- this is what makes it "proper relational"
-- rather than a JSON dump in SQLite.
--
-- "categories" holds the part-segment taxonomy (HPT Blades, LLP, etc.) --
-- the table/column names stayed as categories/category_id to avoid a
-- mechanical rename across every file that scopes approvers and policy
-- overrides by this dimension; only the *values* and user-facing labels
-- changed to the engine-parts segment taxonomy.

PRAGMA foreign_keys = ON;

CREATE TABLE categories (
    id   INTEGER PRIMARY KEY,
    name TEXT UNIQUE NOT NULL
);

CREATE TABLE engine_models (
    id   INTEGER PRIMARY KEY,
    code TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL
);

CREATE TABLE manufacturers (
    id   INTEGER PRIMARY KEY,
    code TEXT UNIQUE NOT NULL,
    name TEXT UNIQUE NOT NULL
);

CREATE TABLE suppliers (
    id   INTEGER PRIMARY KEY,
    code TEXT UNIQUE NOT NULL,
    name TEXT UNIQUE NOT NULL
);

CREATE TABLE lifecycle_statuses (
    id   INTEGER PRIMARY KEY,
    name TEXT UNIQUE NOT NULL
);

CREATE TABLE warehouses (
    id       INTEGER PRIMARY KEY,
    name     TEXT UNIQUE NOT NULL,
    location TEXT NOT NULL
);

-- Ship-hold codes: real MRO/ERP shipability reasons, not just a boolean.
CREATE TABLE ship_codes (
    code          TEXT PRIMARY KEY,
    description   TEXT NOT NULL,
    is_shippable  INTEGER NOT NULL CHECK (is_shippable IN (0, 1))
);

CREATE TABLE parts (
    part_number         TEXT PRIMARY KEY,
    description         TEXT NOT NULL,
    category_id         INTEGER NOT NULL REFERENCES categories(id),
    manufacturer_id     INTEGER NOT NULL REFERENCES manufacturers(id),
    supplier_id         INTEGER NOT NULL REFERENCES suppliers(id),
    lifecycle_status_id INTEGER NOT NULL REFERENCES lifecycle_statuses(id),
    uom                 TEXT NOT NULL DEFAULT 'EA'
);
CREATE INDEX idx_parts_category ON parts(category_id);
CREATE INDEX idx_parts_lifecycle ON parts(lifecycle_status_id);
CREATE INDEX idx_parts_supplier ON parts(supplier_id);

-- A part can apply to more than one engine model (e.g. a common fastener
-- used on both CFM56-5B and CFM56-7B).
CREATE TABLE part_engine_models (
    part_number    TEXT NOT NULL REFERENCES parts(part_number),
    engine_model_id INTEGER NOT NULL REFERENCES engine_models(id),
    PRIMARY KEY (part_number, engine_model_id)
);
CREATE INDEX idx_pem_engine_model ON part_engine_models(engine_model_id);

-- Interchangeable parts (symmetric by convention: both directions seeded).
CREATE TABLE part_alternates (
    part_number           TEXT NOT NULL REFERENCES parts(part_number),
    alternate_part_number TEXT NOT NULL REFERENCES parts(part_number),
    PRIMARY KEY (part_number, alternate_part_number)
);

-- Supersedure / old-new configuration chain: old_part_number was replaced
-- by new_part_number. Directional.
CREATE TABLE part_supersessions (
    old_part_number TEXT NOT NULL REFERENCES parts(part_number),
    new_part_number TEXT NOT NULL REFERENCES parts(part_number),
    PRIMARY KEY (old_part_number, new_part_number)
);

CREATE TABLE costs (
    part_number   TEXT PRIMARY KEY REFERENCES parts(part_number),
    standard_cost REAL NOT NULL,
    actual_cost   REAL NOT NULL,
    currency      TEXT NOT NULL DEFAULT 'USD'
);

CREATE TABLE inventory (
    part_number    TEXT PRIMARY KEY REFERENCES parts(part_number),
    on_hand_qty    INTEGER NOT NULL,
    allocated_qty  INTEGER NOT NULL,
    available_qty  INTEGER NOT NULL,
    warehouse_id   INTEGER NOT NULL REFERENCES warehouses(id),
    ship_code      TEXT NOT NULL REFERENCES ship_codes(code),
    shipable       INTEGER NOT NULL CHECK (shipable IN (0, 1)),
    lead_time_days INTEGER NOT NULL
);
CREATE INDEX idx_inventory_warehouse ON inventory(warehouse_id);

-- Current snapshot (what the Cost & Margin Agent reads for a live pricing
-- decision -- unchanged shape from before this addition).
CREATE TABLE price_history (
    part_number        TEXT PRIMARY KEY REFERENCES parts(part_number),
    current_list_price REAL NOT NULL,
    last_sold_price     REAL NOT NULL,
    last_sold_date      TEXT NOT NULL,
    transactions_ttm    INTEGER NOT NULL,
    currency            TEXT NOT NULL DEFAULT 'USD'
);

-- 3 years of list-price history, one row per part per year -- what the
-- escalation-% lookup (Pricing Information requests) actually computes from.
CREATE TABLE price_history_yearly (
    part_number TEXT NOT NULL REFERENCES parts(part_number),
    year        INTEGER NOT NULL,
    list_price  REAL NOT NULL,
    PRIMARY KEY (part_number, year)
);

-- 3 years of sales history, one row per part per year.
CREATE TABLE sales_history_yearly (
    part_number TEXT NOT NULL REFERENCES parts(part_number),
    year        INTEGER NOT NULL,
    units_sold  INTEGER NOT NULL,
    revenue     REAL NOT NULL,
    PRIMARY KEY (part_number, year)
);

-- Pricing policy, normalized instead of a nested JSON blob.
CREATE TABLE policy_global (
    id                                       INTEGER PRIMARY KEY CHECK (id = 1),
    min_margin_pct                           REAL NOT NULL,
    target_margin_pct                        REAL NOT NULL,
    max_margin_pct                           REAL NOT NULL,
    max_price_increase_pct_without_approval REAL NOT NULL,
    max_price_decrease_pct_without_approval REAL NOT NULL
);

CREATE TABLE category_policy_overrides (
    category_id       INTEGER PRIMARY KEY REFERENCES categories(id),
    target_margin_pct REAL,
    min_margin_pct    REAL
);

CREATE TABLE lifecycle_policy_overrides (
    lifecycle_status_id INTEGER PRIMARY KEY REFERENCES lifecycle_statuses(id),
    min_margin_pct       REAL,
    requires_approval    INTEGER NOT NULL DEFAULT 0 CHECK (requires_approval IN (0, 1)),
    note                 TEXT
);
