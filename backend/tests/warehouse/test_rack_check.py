"""STK-03: which lots a new «Раскладка» would leave on places that no longer exist (pure rules)."""

from dataclasses import replace
from decimal import Decimal

import pytest

from app.modules.warehouse.domain import StockLot
from app.modules.warehouse.rack_check import orphaned_lots, orphaned_receiving, orphaned_text, plural
from app.workflows.stock_receipt import PlacedReceivingLine
from app.shared.warehouse_location import RackLayout


def _lot(grn, place, quantity="5", warehouse="ЦАР", package=""):
    return StockLot.create(
        warehouse=warehouse, grn=grn, package=package, name="Позиция", item_type="Комплектующие", purpose="Склад",
        unit="шт", quantity=Decimal(quantity), storage_location=place, source_receiving_ids=(f"r-{grn}-{package}",),
    )


def test_lots_on_removed_racks_and_shelves_are_found_by_place():
    lots = [
        _lot("PPM.26.000001", "1A1"),  # stays
        _lot("PPM.26.000002", "4A1", warehouse="ЖУК"),  # rack 4 is gone
        _lot("PPM.26.000003", "2C5", package="П1"),  # shelf C of rack 2 is gone
        _lot("PPM.26.000004", "2B9"),  # stays
        replace(_lot("PPM.26.000005", "1A1"), storage_location="Стеллаж у окна"),  # an old free-text address never blocks
        replace(_lot("PPM.26.000006", "1A1"), storage_location=""),
        _lot("PPM.26.000007", "3A1").write_off(Decimal("5")),  # nothing left there
    ]

    orphans = orphaned_lots(lots, RackLayout(racks=2, shelves=2))

    assert [(item.grn, item.package, item.warehouse, item.place) for item in orphans] == [
        ("PPM.26.000003", "П1", "ЦАР", "2C5"), ("PPM.26.000002", "", "ЖУК", "4A1"),
    ]


def test_a_rack_with_its_own_shelf_count_keeps_its_shelves():
    lots = [_lot("PPM.26.000001", "2E1"), _lot("PPM.26.000002", "1E1")]
    assert [item.grn for item in orphaned_lots(lots, RackLayout(racks=2, shelves=2, per_rack={2: 5}))] == ["PPM.26.000002"]


def test_a_layout_that_only_grows_leaves_nothing():
    lots = [_lot("PPM.26.000001", "32Z999"), _lot("PPM.26.000002", "1A1")]
    assert orphaned_lots(lots, RackLayout(racks=40, shelves=26)) == []


def test_the_refusal_lists_ten_lots_then_the_rest():
    orphans = orphaned_lots([_lot(f"PPM.26.{n:06d}", f"9A{n}") for n in range(1, 13)], RackLayout(racks=2, shelves=2))

    text = orphaned_text(orphans)

    assert text.startswith("На стеллажах и полках, которых не будет в новой раскладке, лежат 12 партий: "
                            "PPM.26.000001 — 9A1 (ЦАР); PPM.26.000010 — 9A10 (ЦАР);")
    assert text.endswith(" и ещё 2. Сначала переместите их.")
    assert text.count("PPM.26.") == 10


def test_one_lot_reads_in_the_singular():
    orphans = orphaned_lots([_lot("PPM.26.000009", "4A1", package="П2")], RackLayout(racks=2, shelves=2))
    assert orphaned_text(orphans) == ("На стеллажах и полках, которых не будет в новой раскладке, лежит 1 партия: "
                                      "PPM.26.000009 / П2 — 4A1 (ЦАР). Сначала переместите их.")


def test_receiving_lines_placed_on_removed_places_are_listed_after_the_lots():
    """A «Приёмка» line placed but not handed to the stock yet would be refused as a missing place when it is: the
    layout keeps its place too (STK-03, part 2)."""
    lines = [PlacedReceivingLine("PPM.26.000020", "", "ЦАР", "4A2"), PlacedReceivingLine("PPM.26.000021", "1", "ЖУК", "1A1"),
             PlacedReceivingLine("ПР-17", "", "ЦАР", "Стеллаж у окна")]
    waiting = orphaned_receiving(lines, RackLayout(racks=2, shelves=2))
    orphans = orphaned_lots([_lot("PPM.26.000009", "4A1")], RackLayout(racks=2, shelves=2))

    assert [(item.grn, item.place) for item in waiting] == [("PPM.26.000020", "4A2")]
    assert orphaned_text(orphans, waiting) == (
        "На стеллажах и полках, которых не будет в новой раскладке, лежит 1 партия: PPM.26.000009 — 4A1 (ЦАР). "
        "Сначала переместите их. Строк «Приёмки» с местом там, ещё не переданных на склад: 1 — "
        "PPM.26.000020 — 4A2 (ЦАР). Сначала смените им место в «Приёмке».")
    assert orphaned_text([], waiting).startswith("Строк «Приёмки» с местом там")


@pytest.mark.parametrize(("count", "form"), [
    (0, "полей"), (1, "поле"), (2, "поля"), (4, "поля"), (5, "полей"), (11, "полей"), (12, "полей"), (21, "поле"),
    (22, "поля"), (111, "полей"), (101, "поле"),
])
def test_plural(count, form):
    assert plural(count, ("поле", "поля", "полей")) == form
