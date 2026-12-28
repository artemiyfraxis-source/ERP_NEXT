"""One split of an article cell for the whole server: what «Поставка» shows before accepting is what the lot gets."""

import ast
from decimal import Decimal
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.modules.warehouse import api
from app.modules.warehouse.application import ManualStockItem, _lot_from_payload, manual_lot
from app.modules.warehouse.domain import StockLot
from app.modules.warehouse.word_search import article_key
from app.modules.warehouse.grn import GrnContext
from app.workflows import lot_names_refresh, warehouse_article

CELLS = json.loads((Path(__file__).parent / "fixtures" / "article-maker-cell.json").read_text(encoding="utf-8"))
LOTS = ([(cell, article, maker) for cell, article, maker in CELLS["split"] + CELLS["on_accept"]]
        + [(cell, cell, "") for cell in CELLS["whole"]])
APP = Path(__file__).parents[2] / "app"


@pytest.mark.parametrize("cell, article, maker", LOTS)
def test_the_accepted_lot_gets_the_article_and_maker_of_the_cell(cell, article, maker):
    lot = manual_lot(ManualStockItem(
        warehouse="ЦАР", name="Разъём", item_type="Разъём", purpose="Склад", unit="шт", quantity=1,
        storage_location="1F4", article=cell, grn_category="OLD", grn_context=GrnContext(),
    ))
    assert (lot.article, lot.manufacturer) == (article, maker)


@pytest.mark.parametrize("cell, article, maker", LOTS)
def test_the_lot_of_a_received_event_gets_the_same(cell, article, maker):
    lot = _lot_from_payload({
        "warehouse": "ЦАР", "grn": "OLD.26.1", "name": "Разъём", "item_type": "Разъём", "purpose": "Склад",
        "unit": "шт", "quantity": "1", "storage_location": "1F4", "receiving_line_id": "line", "article": cell,
    })
    assert (lot.article, lot.manufacturer) == (article, maker)


@pytest.mark.parametrize("cell, article, maker", LOTS)
def test_the_article_lookup_asks_for_the_same(monkeypatch, cell, article, maker):
    asked = []

    def facts(uow, looked, warehouse, sources):
        asked.append((looked, (sources[0][1] or {}).get("manufacturer", "")))
        return SimpleNamespace(info=None, places=[], lots=())

    monkeypatch.setattr(api, "article_facts", facts)
    monkeypatch.setattr(api, "_with_full_name", lambda info, *args: info)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    api.article_info(request, None, lambda: None, cell)
    assert asked == [(article, maker)]


def test_no_other_place_splits_an_article_cell_by_itself():
    """`split_article_maker` splits anything after «@»: the server splits a cell only through `split_article_cell`.
    Purchasing's quote import is the one caller left (out of this change's scope)."""
    users = set()
    for path in APP.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
            names = ([node.id] if isinstance(node, ast.Name) else [node.attr] if isinstance(node, ast.Attribute)
                     else [alias.name for alias in node.names] if isinstance(node, ast.ImportFrom) else [])
            if "split_article_maker" in names:
                users.add(path.relative_to(APP).as_posix())
    assert users == {"shared/article_maker.py", "modules/purchasing/quote_import.py"}


def _lot(article: str) -> StockLot:
    return StockLot.create(warehouse="ЦАР", grn="OLD.26.1", package="", name="Разъём", item_type="Разъём",
                           purpose="Склад", unit="шт", quantity=Decimal(1), storage_location="1F4",
                           source_receiving_ids=("line",), article=article)


@pytest.mark.parametrize("cell", CELLS["whole"])
def test_the_names_refresh_does_not_split_a_lot_kept_whole(cell):
    lot = _lot(cell)
    assert lot_names_refresh._written_maker([lot]) is None
    assert lot_names_refresh._group_key(lot) == article_key(lot.article)


def test_the_match_key_still_reads_past_a_supplier_tail():
    assert warehouse_article._without_supplier("МТ-2К@RUICHI 6х2") == "МТ-2К"
    assert warehouse_article._without_supplier("SXH-001T-P0.6##6000@JST") == "SXH-001T-P0.6"
