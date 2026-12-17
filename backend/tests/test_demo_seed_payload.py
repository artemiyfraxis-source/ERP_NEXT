"""The demo seed's stock entry (`scripts/demo/seed_demo.py`) must pass the schema of «Внести позиции»: when the API adds a
required field (it did: `grn_category`, `operation_id`), this test fails instead of the seed failing silently on a fresh stand."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from uuid import UUID

from app.modules.warehouse.api import ManualStockPayload

SEED = Path(__file__).resolve().parents[2] / "scripts" / "demo" / "seed_demo.py"


def _seed():
    spec = importlib.util.spec_from_file_location("demo_seed_under_test", SEED)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_seed_stock_payloads_match_the_api_schema() -> None:
    seed = _seed()
    for warehouse, rows in (("ЦАР", seed.STOCK_TSAR), ("ЖУК", seed.STOCK_ZHUK)):
        body = seed.stock_payload(warehouse, rows)
        parsed = ManualStockPayload.model_validate(body)
        assert len(parsed.items) == len(rows)
        assert all(item.grn_category.value == "PPM" for item in parsed.items)
        assert UUID(body["operation_id"]) == parsed.operation_id


def test_seed_stock_operation_id_is_stable_per_warehouse_and_rows() -> None:
    seed = _seed()
    assert seed.stock_payload("ЦАР", seed.STOCK_TSAR)["operation_id"] == seed.stock_payload("ЦАР", seed.STOCK_TSAR)["operation_id"]
    assert seed.stock_payload("ЦАР", seed.STOCK_TSAR)["operation_id"] != seed.stock_payload("ЖУК", seed.STOCK_ZHUK)["operation_id"]
