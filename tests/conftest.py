"""Shared test fixtures.

Every test that touches the database gets an isolated temp SQLite file via
`temp_db` -- never the real data/pricing.db -- so test runs can't corrupt
real audit history or pending approvals.
"""
import sqlite3
from pathlib import Path

import pytest

import agents.audit_log as audit_log_module
import agents.db as db_module

SCHEMA_PATH = Path(__file__).parent.parent / "scripts" / "schema.sql"


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    db_path = tmp_path / "test_pricing.db"
    monkeypatch.setattr(db_module, "DB_PATH", db_path)
    yield db_path


@pytest.fixture
def temp_log(tmp_path, monkeypatch):
    log_path = tmp_path / "test_audit.jsonl"
    monkeypatch.setattr(audit_log_module, "LOG_PATH", log_path)
    yield log_path


@pytest.fixture
def temp_catalog_db(temp_db):
    """A temp DB with the minimal catalog tables policy_store.py needs
    (categories, lifecycle_statuses, policy_global, and the two override
    tables), seeded with a couple of rows -- without pulling in the full
    parts/inventory schema, which policy_store never touches."""
    conn = sqlite3.connect(temp_db)
    conn.executescript(
        """
        CREATE TABLE categories (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL);
        CREATE TABLE lifecycle_statuses (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL);

        CREATE TABLE policy_global (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            min_margin_pct REAL NOT NULL,
            target_margin_pct REAL NOT NULL,
            max_margin_pct REAL NOT NULL,
            max_price_increase_pct_without_approval REAL NOT NULL,
            max_price_decrease_pct_without_approval REAL NOT NULL
        );

        CREATE TABLE category_policy_overrides (
            category_id INTEGER PRIMARY KEY REFERENCES categories(id),
            target_margin_pct REAL,
            min_margin_pct REAL
        );

        CREATE TABLE lifecycle_policy_overrides (
            lifecycle_status_id INTEGER PRIMARY KEY REFERENCES lifecycle_statuses(id),
            min_margin_pct REAL,
            requires_approval INTEGER NOT NULL DEFAULT 0 CHECK (requires_approval IN (0, 1)),
            note TEXT
        );

        INSERT INTO categories (id, name) VALUES (1, 'Avionics'), (2, 'Structural');
        INSERT INTO lifecycle_statuses (id, name) VALUES (1, 'Active'), (2, 'Obsolete');
        INSERT INTO policy_global (id, min_margin_pct, target_margin_pct, max_margin_pct,
            max_price_increase_pct_without_approval, max_price_decrease_pct_without_approval)
            VALUES (1, 25.0, 40.0, 60.0, 10.0, 10.0);
        """
    )
    conn.commit()
    conn.close()
    yield temp_db


@pytest.fixture
def temp_full_catalog_db(temp_db):
    """A temp DB built from the real scripts/schema.sql (not a hand-rolled
    subset), seeded with a handful of engine parts across two segments and
    two engine models, with alternates, a supersession, and 3 years of
    price history -- for testing agents/tools.py's engine-parts-specific
    lookups (escalation %, alternates, supersessions) against the real
    schema rather than a parallel mini-schema that could drift from it."""
    conn = sqlite3.connect(temp_db)
    conn.executescript(SCHEMA_PATH.read_text())
    conn.executescript(
        """
        INSERT INTO categories (id, name) VALUES (1, 'LLP'), (2, 'Consumables');
        INSERT INTO engine_models (id, code, name) VALUES (1, 'CF6-80C2', 'CF6-80C2'), (2, 'CFM56-5B', 'CFM56-5B');
        INSERT INTO manufacturers (id, code, name) VALUES (1, 'GE', 'GE Aerospace');
        INSERT INTO suppliers (id, code, name) VALUES (1, 'AERSALE', 'AerSale');
        INSERT INTO lifecycle_statuses (id, name) VALUES (1, 'Active'), (2, 'Obsolete');
        INSERT INTO warehouses (id, name, location) VALUES (1, 'Evendale, OH', 'Evendale, OH');
        INSERT INTO ship_codes (code, description, is_shippable) VALUES
            ('X', 'Ready to ship', 1), ('N', 'Engineering hold', 0);

        INSERT INTO parts (part_number, description, category_id, manufacturer_id, supplier_id, lifecycle_status_id, uom)
            VALUES
            ('LLP-1001-A1', 'HPT Disk, Stage 1', 1, 1, 1, 1, 'EA'),
            ('LLP-1002-A1', 'HPT Disk, Stage 2', 1, 1, 1, 1, 'EA'),
            ('CSM-2001-B1', 'O-Ring, Fuel System', 2, 1, 1, 1, 'EA');

        INSERT INTO part_engine_models (part_number, engine_model_id) VALUES
            ('LLP-1001-A1', 1), ('LLP-1002-A1', 1), ('CSM-2001-B1', 2);

        INSERT INTO costs (part_number, standard_cost, actual_cost, currency) VALUES
            ('LLP-1001-A1', 50000, 52000, 'USD'),
            ('LLP-1002-A1', 48000, 49500, 'USD'),
            ('CSM-2001-B1', 10, 11, 'USD');

        INSERT INTO inventory (part_number, on_hand_qty, allocated_qty, available_qty, warehouse_id, ship_code, shipable, lead_time_days)
            VALUES
            ('LLP-1001-A1', 2, 0, 2, 1, 'X', 1, 90),
            ('LLP-1002-A1', 0, 0, 0, 1, 'N', 0, 180),
            ('CSM-2001-B1', 500, 50, 450, 1, 'X', 1, 5);

        INSERT INTO price_history (part_number, current_list_price, last_sold_price, last_sold_date, transactions_ttm, currency)
            VALUES
            ('LLP-1001-A1', 90000, 89000, '2026-01-01', 2, 'USD'),
            ('LLP-1002-A1', 88000, 87000, '2025-06-01', 1, 'USD'),
            ('CSM-2001-B1', 20, 19.5, '2026-03-01', 400, 'USD');

        INSERT INTO price_history_yearly (part_number, year, list_price) VALUES
            ('LLP-1001-A1', 2024, 80000), ('LLP-1001-A1', 2025, 85000), ('LLP-1001-A1', 2026, 90000),
            ('LLP-1002-A1', 2024, 78000), ('LLP-1002-A1', 2025, 83000), ('LLP-1002-A1', 2026, 88000),
            ('CSM-2001-B1', 2024, 18), ('CSM-2001-B1', 2025, 19), ('CSM-2001-B1', 2026, 20);

        INSERT INTO part_alternates (part_number, alternate_part_number) VALUES
            ('LLP-1001-A1', 'LLP-1002-A1'), ('LLP-1002-A1', 'LLP-1001-A1');

        INSERT INTO part_supersessions (old_part_number, new_part_number) VALUES
            ('CSM-2001-B1', 'LLP-1002-A1');

        INSERT INTO policy_global (id, min_margin_pct, target_margin_pct, max_margin_pct,
            max_price_increase_pct_without_approval, max_price_decrease_pct_without_approval)
            VALUES (1, 25.0, 40.0, 60.0, 10.0, 10.0);
        """
    )
    conn.commit()
    conn.close()
    yield temp_db
