from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from app.modules.fulfillment.domain import FulfillmentLine, FulfillmentRequest, LotSnapshot
from app.modules.techcards.kitset_calc import calc_project_number, parse_calc_sheets
from app.modules.techcards.kitsets import (
    customer_is_placeholder,
    CalcKitset,
    KitAssembly,
    KitComponent,
    KitLot,
    Kitset,
    KitsetValidationError,
    SupplyRow,
    SupplyStock,
    batch_quantity,
    default_scrap,
    issue_tasks,
    kit_number,
    manual_kitset,
    project_key,
    sort_kitsets,
    supply_lines,
    refresh_from_calc,
    write_from_calc,
)
from app.workflows.project_kitset import generator_bom, supply_kitting
from tests.techcards.calc_sheets import calc_sheets, grid
from app.modules.techcards import kitsets


@pytest.fixture(autouse=True)
def scrap_allowance_on(monkeypatch):
    """These rules are written with the «% брака» allowance on; it is switched off for now («выдаём вровень», owner
    10.10.2026) and the formula stays behind `SCRAP_APPLIED` — `test_kit_need_has_no_scrap_allowance_for_now` checks
    the switched-off state."""
    monkeypatch.setattr(kitsets, "SCRAP_APPLIED", True)


def test_kit_need_has_no_scrap_allowance_for_now(monkeypatch):
    monkeypatch.setattr(kitsets, "SCRAP_APPLIED", False)
    wire = KitComponent(article="W", type="Провод", per_unit=Decimal("1.5"), scrap_pct=Decimal("5"))
    piece = KitComponent(article="P", type="Разъём", per_unit=Decimal("0.333"), scrap_pct=Decimal("5"))
    assert wire.scrap_pct == Decimal("5")  # the typed % is kept
    assert wire.batch(Decimal("10")) == Decimal("15.00")  # 1,5 × 10, nothing on top
    assert piece.batch(Decimal("3")) == Decimal("1")  # 0,999 → 1 шт
    assert batch_quantity(Decimal("1.5"), Decimal("10"), Decimal("5"), "м") == Decimal("15.75")  # the formula itself


def parse(sheets, title="708К.4 Расчет"):
    return parse_calc_sheets(sheets, title, "https://docs.google.com/spreadsheets/d/calc/edit")


NOW = datetime(2026, 9, 29, 12, 0)


def test_numbers_and_batch_follow_tc_kit_num_and_batch_qty():
    assert kit_number("1,56") == Decimal("1.56")
    assert kit_number(" 2 ") == Decimal("2")
    assert kit_number("") == 0
    assert kit_number("abc") == 0
    # Метры: 1,5 × 10 × 1,05 = 15,75; 0,333 × 3 × 1,05 = 1,04895 → 1,05 (вверх до сотых по правилам JS round)
    assert batch_quantity("1,5", 10, 5, "м") == Decimal("15.75")
    assert batch_quantity("0.333", 3, 5, "м") == Decimal("1.05")
    assert batch_quantity("1,5", 3, 5, "м") == Decimal("4.73")


def test_piece_batch_rounds_up_to_whole_pieces_after_scrap():
    """Василий, 04.10: «округлять шт, половинки быть не может» — после брака вверх до целого."""
    assert batch_quantity("1,5", 3, 5, "шт") == Decimal("5")  # 4,725
    assert batch_quantity("0.333", 3, 5, "шт") == Decimal("2")  # 1,05
    assert batch_quantity("1,5", 10, 5, "шт") == Decimal("16")  # 15,75
    # Целое остаётся целым: сначала до сотых, потом вверх, — 2 × 10 × 1,05 = 21, а 0,1 × 30 не станет 4.
    assert batch_quantity("2", 10, 5, "шт") == Decimal("21")
    assert batch_quantity("0.1", 30, 0, "шт") == Decimal("3")
    assert batch_quantity("", 10, 5, "шт") == Decimal("0")
    # Единица — по типу строки, как в импорте из расчёта: провод в метрах, разъём штучный.
    assert KitComponent(article="W", type="Провод", per_unit=Decimal("1.5"), scrap_pct=Decimal("5")).batch(
        Decimal("3")) == Decimal("4.73")
    assert KitComponent(article="X", type="Разъём", per_unit=Decimal("1.5"), scrap_pct=Decimal("5")).batch(
        Decimal("3")) == Decimal("5")


def test_scrap_default_is_zero_for_pieces_and_five_for_wire():
    assert [default_scrap(kind) for kind in ("Разъём", "Контакт", "", "Провод", "Кабель", "ТУТ", "Шлейф")] == [
        Decimal("0"), Decimal("0"), Decimal("0"), Decimal("5"), Decimal("5"), Decimal("5"), Decimal("5"),
    ]
    assert KitComponent(article="X", type="Разъём").scrap_pct == Decimal("0")
    assert KitComponent(article="W", type="Провод").scrap_pct == Decimal("5")
    assert KitComponent(article="W", type="Провод", scrap_pct=Decimal("0")).scrap_pct == Decimal("0")


def test_calc_number_takes_file_name_only_when_it_refines_the_cell():
    assert calc_project_number("720К.", "720К.1.2 Расчет") == "720К.1.2"
    assert calc_project_number("720К.1", "721К.1.2 Расчет") == "720К.1"
    assert calc_project_number("720К.1.2", "720К.1 Расчет") == "720К.1.2"
    assert project_key("720k.") == "720К.1"


def test_parse_calc_reads_zkz_assemblies_and_spa_composition():
    data = parse(calc_sheets())
    assert data.project == "708К.4"
    assert data.customer == "ООО Заказчик"
    assert [(a.index, a.name, a.run) for a in data.assemblies] == [
        ("КБ1", "Жгут питания", Decimal("10")), ("КБ2", "Жгут сигнальный", Decimal("4")),
    ]
    first = data.assemblies[0].components
    assert [(c.article, c.type, c.per_unit, c.scrap_pct) for c in first] == [
        ("UL1007 22AWG", "Провод", Decimal("1.5"), Decimal("5")),
        ("43025-0400", "Разъём", Decimal("2"), Decimal("0")),
    ]
    assert first[0].link == "https://snab.example/ul1007"


def test_parse_calc_refuses_foreign_files():
    with pytest.raises(KitsetValidationError, match="нет листа «ЗКЗ»"):
        parse({"Лист1": grid([["a"]])}, "x")
    with pytest.raises(KitsetValidationError, match="Вкл. в расчет"):
        parse({"ЗКЗ": grid([[], ["", "1К.1"], [], ["Индекс сборки", "Наименование сборки по чертежу", "Вкл. в расчет?"], ["КБ1", "x", 0]])}, "x")


def test_refresh_keeps_person_edits_and_lot_binding():
    data = parse(calc_sheets(), "708К.4")
    first = write_from_calc(data, None, who="Технолог", now=NOW)
    lot = KitLot(lot_id=uuid4(), warehouse="ЦАР", grn="FRX.26.0000001")
    edited, count = first.with_edits([
        {"index": "КБ1", "art": "UL1007 22AWG", "per": "2", "scrap": "10", "name": "Провод UL1007 красный",
         "lot": {"lot_id": str(lot.lot_id), "warehouse": "ЦАР", "grn": lot.grn}},
    ], who="Технолог", now=NOW)
    assert count == 1
    wire = edited.assembly("КБ1").components[0]
    assert (wire.per_unit, wire.scrap_pct, wire.lot.grn) == (Decimal("2"), Decimal("10"), "FRX.26.0000001")
    assert wire.batch(Decimal("10")) == Decimal("22.00")

    refreshed = write_from_calc(data, edited, who="Технолог", now=NOW)
    wire = refreshed.assembly("КБ1").components[0]
    assert (wire.per_unit, wire.scrap_pct, wire.name, wire.lot.grn) == (
        Decimal("2"), Decimal("10"), "Провод UL1007 красный", "FRX.26.0000001",
    )
    assert refreshed.version == edited.version + 1
    assert refreshed.lines == 3

    cleared, _ = refreshed.with_edits([{"index": "КБ1", "art": "UL1007 22AWG", "per": "2", "scrap": "10", "lot": {}}],
                                      who="Технолог", now=NOW)
    assert cleared.assembly("КБ1").components[0].lot is None



# ── «Обновить из расчёта» и несколько строк одного артикула в КБ ─────────────────────────────────────────────────────

TWIN = "ТТК 4,8/1,6мм"
LOT = {"lot_id": str(uuid4()), "warehouse": "ЦАР", "grn": "FRX.26.0000001"}
RED, BLUE, GREEN = "Красный", "Синий", "Зелёный"


def _twins(*rows: str | tuple[str, str], kb: str = "КБ1"):
    """Расчёт, где артикул стоит в КБ (тираж КБ1 — 10) несколькими строками: «на 1 шт» или (наименование, «на 1 шт»)."""
    sheets = calc_sheets()
    named = [("Трубка", row) if isinstance(row, str) else row for row in rows]
    sheets["СПЯ"] = grid([
        ["Сборка", "Артикул КД", "Тип", "Наименование", "Кол-во на комплект", "Ссылка"],
        *([kb, TWIN, "ТТК", name, per, "Склад"] for name, per in named),
    ])
    return parse(sheets)


def _was(*held: str, kb: str = "КБ1") -> str:
    """Замечание: число строк артикула в расчёте изменилось, вот что держали прежние."""
    return (f"{kb}, артикул {TWIN}: в расчёте изменилось число строк — значения взяты из расчёта. Было: {'; '.join(held)}. "
            "Проверьте и задайте заново.")


def _tube(per: str, *, name: str = "Трубка", scrap: str = "5", link: str = "Склад", grn: str | None = None):
    """Строка артикула: на 1 шт, % брака, наименование, ссылка, ГРН и сколько её на тираж 10."""
    return per, scrap, name, link, grn, str((Decimal(per) * 10).quantize(Decimal("0.01")))


def _held(kitset, kb: str = "КБ1"):
    assembly = kitset.assembly(kb)
    return [(str(row.per_unit), str(row.scrap_pct), row.name, row.link, row.lot.grn if row.lot else None,
             str(row.batch(Decimal(10)).quantize(Decimal("0.01")))) for row in assembly.components]


def _stored(per: tuple[str, ...], *edits: dict):
    kitset = write_from_calc(_twins(*per), None, who="Т", now=NOW)
    if edits:
        kitset, _ = kitset.with_edits([{"index": "КБ1", "art": TWIN, **edit} for edit in edits], who="Т", now=NOW)
    return kitset


@pytest.fixture()
def no_scrap(monkeypatch):
    monkeypatch.setattr(kitsets, "SCRAP_APPLIED", False)


def test_two_rows_with_different_quantities_and_no_edits_keep_their_own(no_scrap):
    """Две строки одного артикула с одним именем, 0,5 и 0,3 на жгут, расчёт тот же, никто ничего не вводил (на проде —
    2 КБ): обе становились 0,3, и КБ просила 0,6 вместо 0,8."""
    for per in (("0.5", "0.3"), ("0.74", "0.3")):
        stored = _stored(per)
        again, notes = refresh_from_calc(_twins(*per), stored, who="Т", now=NOW)
        assert _held(again) == _held(stored) == [_tube(value) for value in per] and notes == ()
        (task,) = issue_tasks(again, set())
        assert sum(item.need for item in task.items) == sum(Decimal(value) for value in per) * 10


@pytest.mark.parametrize("calc", [("1", "2"), ("1", "3"), ("4", "2")], ids=["расчёт тот же", "изменена вторая", "изменена первая"])
@pytest.mark.parametrize(("edit", "first", "second"), [
    ({}, {}, {}),
    ({"pos": 0, "lot": LOT}, {"grn": LOT["grn"]}, {}),
    ({"pos": 0, "name": "Трубка FRX"}, {"name": "Трубка FRX"}, {}),
    ({"pos": 1, "name": "Трубка FRX"}, {}, {"name": "Трубка FRX"}),
    ({"pos": 0, "per": "5"}, {"per": "5"}, {}),
    ({"pos": 1, "per": "5"}, {}, {"per": "5"}),
    ({"pos": 1, "scrap": "7"}, {}, {"scrap": "7"}),
    ({"pos": 0, "link": "https://s.example/1"}, {"link": "https://s.example/1"}, {}),
], ids=["без правок", "ГРН у первой", "имя первой", "имя второй", "на 1 шт первой", "на 1 шт второй", "брак второй", "ссылка первой"])
def test_each_of_two_rows_of_one_article_keeps_its_own(no_scrap, calc, edit, first, second):
    """Строк столько же — каждая остаётся при своём. Число из расчёта сохранённую строку не меняет — как и у одной; какие
    числа разошлись, сказано."""
    stored = _stored(("1", "2"), *([edit] if edit else []))
    expected = [_tube(**{"per": "1", **first}), _tube(**{"per": "2", **second})]
    assert _held(stored) == expected
    again, notes = refresh_from_calc(_twins(*calc), stored, who="Т", now=NOW)
    assert _held(again) == expected
    assert not any("изменилось число строк" in note or "убраны" in note for note in notes)
    differ = [(fresh, row[0]) for fresh, row in zip(calc, expected) if fresh != row[0]]
    said = [note for note in notes if "«на 1 шт» оставлено" in note]
    assert len(said) == bool(differ)
    assert all(f"в расчёте {fresh}, в карточке {held}" in said[0] for fresh, held in differ)


GRN = LOT["grn"]
ON_FIRST, NAMED = {"pos": 0, "lot": LOT}, {"pos": 0, "name": "Трубка FRX"}


@pytest.mark.parametrize(("was", "edits", "calc", "expected"), [
    # разные наименования: имя ведёт строку, только пока строк столько же
    (((RED, "1"), (BLUE, "2")), (ON_FIRST,), ((RED, "1"), (BLUE, "2")), [_tube("1", name=RED, grn=GRN), _tube("2", name=BLUE)]),
    (((RED, "1"), (BLUE, "1")), (ON_FIRST,), ((RED, "1"), (BLUE, "1")), [_tube("1", name=RED, grn=GRN), _tube("1", name=BLUE)]),
    (("1", "2", "3"), ({"pos": 0, "per": "5"}, {"pos": 2, "scrap": "7"}), ("1", "2", "3"),
     [_tube("5"), _tube("2"), _tube("3", scrap="7")]),
    (("1", "1"), ({"pos": 1, "per": "4"},), ("1", "1"), [_tube("1"), _tube("4")]),
    # расчёт переставил или заменил строки: введённое остаётся на своём месте (в «Не закрыто»)
    (("1", "2"), (NAMED,), ("2", "1"), [_tube("1", name="Трубка FRX"), _tube("2")]),
    (((RED, "1"), (BLUE, "2")), (ON_FIRST,), ((BLUE, "2"), (GREEN, "3")), [_tube("1", name=RED, grn=GRN), _tube("2", name=BLUE)]),
], ids=["имена и ГРН", "имена, поровну на 1 шт", "три строки", "поровну на 1 шт", "переставлены", "одна заменена"])
def test_as_many_rows_as_before_keep_their_own_in_order(no_scrap, was, edits, calc, expected):
    again, notes = refresh_from_calc(_twins(*calc), _stored(was, *edits), who="Т", now=NOW)
    assert _held(again) == expected and not any("изменилось число строк" in note for note in notes)


@pytest.mark.parametrize(("was", "edits", "calc", "held"), [
    # ревью #1687
    (((RED, "1"), (BLUE, "2")), (ON_FIRST,), ((GREEN, "3"), (RED, "1"), (BLUE, "2")),
     ("«Красный» на 1 шт 1", f"ГРН {GRN} снят с «Красный»", "«Синий» на 1 шт 2")),
    (((RED, "1"), (BLUE, "2")), (ON_FIRST,), ((BLUE, "1"),),
     ("«Красный» на 1 шт 1", f"ГРН {GRN} снят с «Красный»", "«Синий» на 1 шт 2")),
    (((RED, "1"), (BLUE, "1")), (), ((GREEN, "1"), (RED, "1"), (BLUE, "1")), ("«Красный» на 1 шт 1", "«Синий» на 1 шт 1")),
    (((RED, "1"), (BLUE, "2")), (ON_FIRST,), ((BLUE, "7"),),
     ("«Красный» на 1 шт 1", f"ГРН {GRN} снят с «Красный»", "«Синий» на 1 шт 2")),
    (("2", "2"), ({"pos": 1, "per": "5"},), ("2",), ("«Трубка» на 1 шт 2", "«Трубка» на 1 шт 5")),
    (("1",), ({"pos": 0, "per": "2"},), ("1", "2"), ("«Трубка» на 1 шт 2",)),
    # остальное
    (("1", "2"), (), ("1", "2", "7"), ("«Трубка» на 1 шт 1", "«Трубка» на 1 шт 2")),
    (("1", "2", "3"), (), ("2", "3"), ("«Трубка» на 1 шт 1", "«Трубка» на 1 шт 2", "«Трубка» на 1 шт 3")),
    (("1",), ({**ON_FIRST, **NAMED},), ("1", "1"), ("«Трубка FRX» на 1 шт 1", f"ГРН {GRN} снят с «Трубка FRX»")),
    (("1", "2"), (NAMED, {"pos": 1, "name": "Трубка FRX"}), ("7",), ("«Трубка FRX» на 1 шт 1", "«Трубка FRX» на 1 шт 2")),
    (("1", "2"), ({"pos": 0, "scrap": "7", "link": "https://s.example/1"},), ("1",),
     ("«Трубка» на 1 шт 1, % брака 7, ссылка https://s.example/1", "«Трубка» на 1 шт 2")),
    ((("", "1"), ("", "2")), (), ("1",), (f"«{TWIN}» на 1 шт 1", f"«{TWIN}» на 1 шт 2")),
], ids=["B1 новая строка первой", "B2 осталась синяя с числом красной", "B2 три поровну", "B3 осталась синяя, число другое",
        "F4 убрана введённая", "F4 одна введённая стала двумя", "добавлена", "убрана одна из трёх", "ГРН и имя, 1 → 2",
        "одно имя у обеих", "брак и ссылка", "без наименования"])
def test_another_number_of_rows_takes_the_calculation_and_names_what_was(no_scrap, was, edits, calc, held):
    """Строк стало больше или меньше: какая из них какая, не видно ни по имени, ни по числу — строки берутся из расчёта,
    ни одно значение и ни один ГРН не переходят на другую строку, и всё прежнее названо."""
    fresh = _twins(*calc)
    again, notes = refresh_from_calc(fresh, _stored(was, *edits), who="Т", now=NOW)
    assert _held(again) == _held(write_from_calc(fresh, None, who="Т", now=NOW))
    assert notes == (_was(*held),)
    assert refresh_from_calc(fresh, again, who="Т", now=NOW)[1] == ()  # второй раз строк столько же — сказать нечего


@pytest.mark.parametrize(("edits", "notes"), [
    ((), (f"КБ1: строк больше нет в расчёте, убраны: {TWIN}.",)),
    ((ON_FIRST,), (f"КБ1: ГРН {GRN} снят с «Трубка»: строки больше нет в расчёте.",)),
])
@pytest.mark.parametrize("was", [("1",), ("1", "2")])
def test_an_article_gone_from_the_calculation(no_scrap, was, edits, notes):
    again, said = refresh_from_calc(_twins(), _stored(was, *edits), who="Т", now=NOW)
    assert (_held(again), said) == ([], notes)


def test_the_same_article_twice_in_two_assemblies(no_scrap):
    def both(first, second):
        one, two = _twins(*first), _twins(*second, kb="КБ2")
        return replace(one, assemblies=(one.assemblies[0], two.assemblies[1]))

    data = both(("0.5", "0.3"), ("0.74", "0.3"))
    stored = write_from_calc(data, None, who="Т", now=NOW)
    again, notes = refresh_from_calc(data, stored, who="Т", now=NOW)
    assert (_held(again), _held(again, "КБ2"), notes) == (
        [_tube("0.5"), _tube("0.3")], [_tube("0.74"), _tube("0.3")], ())
    again, notes = refresh_from_calc(both(("0.5", "0.3"), ("9",)), stored, who="Т", now=NOW)
    assert (_held(again), _held(again, "КБ2")) == ([_tube("0.5"), _tube("0.3")], [_tube("9")])
    assert notes == (_was("«Трубка» на 1 шт 0.74", "«Трубка» на 1 шт 0.3", kb="КБ2"),)


def _write_from_calc_203055f29(
    data: CalcKitset, current: Kitset | None, *, who: str, now: datetime, keep_manual_run: bool = True,
) -> Kitset:
    """`write_from_calc` кода main 203055f29, до построчного сопоставления: у артикула с одной строкой итог тот же."""
    kept: dict[tuple[str, str], KitComponent] = {}
    if current is not None:
        for assembly in current.assemblies:
            for component in assembly.components:
                kept[(assembly.index, component.article)] = component
    assemblies = []
    for assembly in data.assemblies:
        components = []
        for component in assembly.components:
            keep = kept.get((assembly.index, component.article))
            if keep is None:
                components.append(component)
                continue
            components.append(replace(
                component,
                per_unit=keep.per_unit,
                scrap_pct=keep.scrap_pct,
                name=keep.name or component.name,
                link=keep.link or component.link,
                lot=keep.lot,
            ))
        previous = current.assembly(assembly.index) if current is not None else None
        listed = {component.article for component in components}
        components += [item for item in (previous.components if previous else ()) if item.manual and item.article not in listed]
        ops = assembly.calc_ops
        if ops is None and previous is not None:
            ops = previous.calc_ops
        run, run_manual = assembly.run, False
        if keep_manual_run and previous is not None and previous.run_manual:
            run, run_manual = previous.run, True
        assemblies.append(replace(
            assembly, components=tuple(components), calc_ops=ops, run=run, run_manual=run_manual,
        ))
    return Kitset(
        project=data.project,
        customer=data.customer,
        calc_source=data.calc_source,
        assemblies=tuple(assemblies),
        updated_at=now,
        updated_by=who,
        created_at=current.created_at if current is not None else now,
        version=current.version + 1 if current is not None else 1,
        folder_url=current.folder_url if current is not None else "",
        # Снятие КБ с заказа живёт своими строками, не в JSON сборок: обновление из расчёта его не снимает.
        exclusions=current.exclusions if current is not None else (),
    )


def test_an_article_with_one_row_is_refreshed_as_before():
    """Случайные карточки без повторов артикула в КБ: итог до знака тот же, что у прежнего кода."""
    import random

    rng = random.Random(1225)
    articles = [f"A{n}" for n in range(6)]

    def component(article, stored):
        lot = KitLot(uuid4(), "ЦАР", f"FRX.26.{rng.randrange(9)}") if stored and rng.random() < 0.3 else None
        return KitComponent(
            article, rng.choice(("Провод", "Разъём", "")), name=rng.choice(("", "Имя", "Другое")),
            link=rng.choice(("", "https://s.example/1")), per_unit=Decimal(rng.choice(("0", "1", "1.50", "2"))),
            scrap_pct=rng.choice((None, Decimal("3"))), lot=lot, manual=stored and rng.random() < 0.2)

    def assemblies(stored):
        return tuple(KitAssembly(
            f"КБ{n}", rng.choice(("", "Жгут")), Decimal(rng.randrange(1, 9)),
            tuple(component(article, stored) for article in rng.sample(articles, rng.randrange(len(articles)))),
            calc_ops=rng.choice((None, (), ({"code": "CUT"},))), run_manual=stored and rng.random() < 0.3,
        ) for n in rng.sample(range(1, 5), rng.randrange(1, 5)))

    checked = 0
    for _ in range(400):
        current = None if rng.random() < 0.1 else Kitset(
            project="708К.4", customer="З", calc_source="c", assemblies=assemblies(True), updated_at=NOW, updated_by="Т",
            created_at=NOW, version=rng.randrange(1, 9))
        data = CalcKitset("708К.4", "З", "c", assemblies(False))
        keep = rng.random() < 0.5
        before = _write_from_calc_203055f29(data, current, who="Х", now=NOW, keep_manual_run=keep)
        after, notes = refresh_from_calc(data, current, who="Х", now=NOW, keep_manual_run=keep)
        # КБ расчёта — как раньше; КБ, которой в нём нет, остаётся в карточке какой была (обход 26.12.2026)
        listed, left = after.assemblies[:len(data.assemblies)], after.assemblies[len(data.assemblies):]
        assert repr(replace(after, assemblies=listed)) == repr(before)
        in_calc = {item.index for item in data.assemblies}
        assert left == tuple(item for item in (current.assemblies if current else ()) if item.index not in in_calc)
        assert current is not None or notes == ()
        checked += current is not None
    assert checked > 300


def test_a_run_typed_in_erp_is_a_whole_number_and_survives_the_refresh():
    """115К.5 (owner 02.12.2026): the calculation says 10, 90 were ordered — the run is typed in ERP and «Обновить из
    расчёта» keeps it; a card typed anew by hand takes its typed run."""
    data = parse(calc_sheets(), "708К.4")
    first = write_from_calc(data, None, who="Технолог", now=NOW)
    assert first.assembly("КБ1").run == Decimal("10") and not first.assembly("КБ1").run_manual
    for bad in ("0", "-3", "2.5", "abc", "", None, "NaN", "Infinity"):
        with pytest.raises(KitsetValidationError, match="целое число от 1"):
            first.with_run("КБ1", bad, who="Технолог", now=NOW)
    with pytest.raises(KitsetValidationError, match="нет сборки"):
        first.with_run("КБ9", 5, who="Технолог", now=NOW)
    with pytest.raises(KitsetValidationError, match="Тираж больше 100000"):
        first.with_run("КБ1", "100001", who="Технолог", now=NOW)
    assert first.with_run("КБ1", 100000, who="Т", now=NOW).assembly("КБ1").run == Decimal("100000")

    typed = first.with_run("кб1", "90", who="Мастер", now=NOW)
    kb1 = typed.assembly("КБ1")
    assert (kb1.run, kb1.run_manual, typed.version, typed.updated_by) == (Decimal("90"), True, first.version + 1, "Мастер")
    assert typed.assembly("КБ2") == first.assembly("КБ2")
    assert first.with_run("КБ1", 7, who="Т", now=NOW).assembly("КБ1").run == Decimal("7")

    refreshed = write_from_calc(data, typed, who="Технолог", now=NOW)
    assert (refreshed.assembly("КБ1").run, refreshed.assembly("КБ1").run_manual) == (Decimal("90"), True)
    assert (refreshed.assembly("КБ2").run, refreshed.assembly("КБ2").run_manual) == (data.assemblies[1].run, False)

    retyped = manual_kitset(project="708К.4", customer="Заказчик", assemblies=[
        {"index": "КБ1", "name": "Жгут", "run": "12", "components": []},
    ], who="Технолог", now=NOW, current=typed)
    assert (retyped.assembly("КБ1").run, retyped.assembly("КБ1").run_manual) == (Decimal("12"), False)


def test_technologist_row_stays_at_the_end_until_the_calculation_lists_it():
    data = parse(calc_sheets(), "708К.4")
    first = write_from_calc(data, None, who="Технолог", now=NOW)
    tube = KitComponent(article="ТТК 4,8/1,6мм", type="ТТК", per_unit=Decimal("0.04"))
    added = first.with_component("кб1", tube, who="Технолог", now=NOW)
    assert added.version == first.version + 1
    assert [(item.article, item.manual) for item in added.assembly("КБ1").components][-1] == ("ТТК 4,8/1,6мм", True)

    refreshed = write_from_calc(data, added, who="Технолог", now=NOW)
    assert refreshed.assembly("КБ1").components[-1].article == "ТТК 4,8/1,6мм"
    assert refreshed.assembly("КБ1").components[-1].manual

    kb1 = data.assemblies[0]
    calc_tube = KitComponent(article="ТТК 4,8/1,6мм", type="ТТК")
    listed = replace(data, assemblies=(replace(kb1, components=(*kb1.components, calc_tube)), *data.assemblies[1:]))
    taken = write_from_calc(listed, refreshed, who="Технолог", now=NOW).assembly("КБ1").components
    assert [(item.article, item.manual, item.per_unit) for item in taken if item.article == "ТТК 4,8/1,6мм"] == [
        ("ТТК 4,8/1,6мм", False, Decimal("0.04")),
    ]

    with pytest.raises(KitsetValidationError, match="пришёл из расчёта"):
        refreshed.without_component("КБ1", "UL1007 22AWG", who="Технолог", now=NOW)
    gone = refreshed.without_component("КБ1", "ТТК 4,8/1,6мм", who="Технолог", now=NOW)
    assert gone.assembly("КБ1").components == first.assembly("КБ1").components

def test_refresh_keeps_hand_set_piece_scrap_and_defaults_only_new_lines():
    data = parse(calc_sheets(), "708К.4")
    first = write_from_calc(data, None, who="Технолог", now=NOW)
    edited, _ = first.with_edits([{"index": "КБ1", "art": "43025-0400", "per": "2", "scrap": "3"}],
                                 who="Технолог", now=NOW)
    refreshed = write_from_calc(data, edited, who="Технолог", now=NOW)
    assert refreshed.assembly("КБ1").components[1].scrap_pct == Decimal("3")
    assert refreshed.assembly("КБ2").components[0].scrap_pct == Decimal("0")  # «Контакт», не правили


def test_manual_card_defaults_scrap_by_type_and_keeps_typed_value():
    kitset = manual_kitset(project="708К.4", customer="", who="Т", now=NOW, assemblies=[{
        "index": "кб1", "run": "3", "components": [
            {"art": "W", "type": "Провод", "per": "1,5"},
            {"art": "X", "type": "Разъём", "per": "1,5", "scrap": ""},
            {"art": "Y", "type": "Разъём", "per": "1,5", "scrap": "5"},
        ],
    }])
    components = kitset.assembly("КБ1").components
    assert [(c.article, c.scrap_pct, c.batch(Decimal("3"))) for c in components] == [
        ("W", Decimal("5"), Decimal("4.73")), ("X", Decimal("0"), Decimal("5")), ("Y", Decimal("5"), Decimal("5")),
    ]


def test_supply_takes_latest_stage_and_marks_stock_and_missing():
    kitset = write_from_calc(parse(calc_sheets(), "708К.4"), None, who="Т", now=NOW)
    kitset, _ = kitset.with_edits([{"index": "КБ2", "art": "43030-0007", "per": "8", "scrap": "5",
                                    "lot": {"warehouse": "ЦАР", "grn": "G-1"}}], who="Т", now=NOW)
    lines = {line.article: line for line in supply_lines(kitset, [
        SupplyRow("UL1007 22AWG", "Запрос", "Новая"),
        SupplyRow("ul1007  22awg", "Приёмка", "Готово", received=True),
    ])}
    assert lines["UL1007 22AWG"].stage == "Приёмка · Готово"
    assert lines["UL1007 22AWG"].received is True
    assert lines["UL1007 22AWG"].need == Decimal("15.75")
    assert lines["43025-0400"].stage == "не заведено"
    assert lines["43030-0007"].stage == "со склада"


def test_supply_line_without_purchase_is_from_stock_when_kitted_even_without_grn():
    kitset = _replaced_wire_kitset()
    kitted = [SupplyStock("GHR-04V-S", "Колодка 4pin 1.25мм", Decimal("20"))]
    lines = {line.article: line for line in supply_lines(kitset, [], kitted=kitted)}
    assert lines["GHR-04V-S"].stage == "со склада"
    assert lines["Силиконовый 28AWG черный"].stage == "не заведено"
    zero = {line.article: line for line in supply_lines(
        kitset, [], kitted=[SupplyStock("GHR-04V-S", "Колодка 4pin 1.25мм", Decimal("0"))])}
    assert zero["GHR-04V-S"].stage == "не заведено"
    # A purchase row still wins over the kit.
    bought = {line.article: line for line in supply_lines(
        kitset, [SupplyRow("GHR-04V-S", "Закупка", "В работе")], kitted=kitted)}
    assert bought["GHR-04V-S"].stage == "Закупка · В работе"


def _replaced_wire_kitset():
    return manual_kitset(project="720К.1", customer="З", who="Т", now=NOW, assemblies=[{
        "index": "КБ1", "name": "Жгут", "run": "10", "components": [
            {"art": "Силиконовый 28AWG черный", "type": "Провод", "name": "Силиконовый 28AWG черный", "per": "0,5"},
            {"art": "GHR-04V-S", "type": "Разъём", "name": "Колодка 4pin 1.25мм", "per": "2"},
        ],
    }])


def _replace_wire(kitset):
    changed, _ = kitset.with_edits([{"index": "КБ1", "art": "Силиконовый 28AWG черный", "per": "0,5", "scrap": "5",
                                     "name": "Силиконовый 30AWG черный"}], who="Т", now=NOW)
    return changed


def test_generator_bom_takes_the_wire_replaced_in_the_calc_and_keeps_the_kd_article():
    kitset = _replaced_wire_kitset()
    before = generator_bom(kitset, kitset.assembly("КБ1"), [])["components"]
    assert [(c["name"], c["art"], c["kd"]) for c in before] == [
        ("Силиконовый 28AWG черный", "Силиконовый 28AWG черный", ""),
        ("Колодка 4pin 1.25мм", "GHR-04V-S", ""),
    ]
    # The wire changed in «Наименование»: the saved card gives the generator the new one, nothing is rebuilt.
    kitset = _replace_wire(kitset)
    after = generator_bom(kitset, kitset.assembly("КБ1"), [])["components"]
    assert [(c["id"], c["name"], c["art"], c["kd"]) for c in after] == [
        ("kit-0", "Силиконовый 30AWG черный", "Силиконовый 30AWG черный", "Силиконовый 28AWG черный"),
        ("kit-1", "Колодка 4pin 1.25мм", "GHR-04V-S", ""),
    ]


def test_supply_counts_purchases_of_the_wire_replaced_in_the_calc():
    kitset = _replace_wire(_replaced_wire_kitset())
    assert {line.article: line.stage for line in supply_lines(kitset, [])}["Силиконовый 28AWG черный"] == "не заведено"
    lines = {line.article: line for line in supply_lines(kitset, [
        SupplyRow("Силиконовый 30AWG черный", "Закупка", "В работе"),
        SupplyRow("Силиконовый 28AWG черный", "Запрос", "Новая"),
        SupplyRow("Колодка 4pin 1.25мм", "Закупка", "В работе"),  # a description is not the connector's article
    ])}
    wire = lines["Силиконовый 28AWG черный"]
    assert (wire.stage, wire.name, len(wire.rows)) == ("Закупка · В работе", "Силиконовый 30AWG черный", 2)
    assert lines["GHR-04V-S"].stage == "не заведено"


def test_issue_tasks_one_per_assembly_and_waiting_notes():
    kitset = write_from_calc(parse(calc_sheets(), "708К.4"), None, who="Т", now=NOW)
    kitset, _ = kitset.with_edits([{"index": "КБ2", "art": "43030-0007", "per": "8", "scrap": "0",
                                    "lot": {"warehouse": "ЦАР", "grn": "G-1"}}], who="Т", now=NOW)
    tasks = issue_tasks(kitset, {("G-1", "")})
    assert [task.purpose for task in tasks] == ["708К.4 · КБ1 · Жгут питания", "708К.4 · КБ2 · Жгут сигнальный"]
    assert tasks[0].items[0].name == "UL1007 22AWG"
    assert tasks[0].waiting[0] == "UL1007 22AWG: ГРН не выбран (15.75)"
    assert tasks[1].waiting == ()
    assert tasks[1].items[0].need == Decimal("32.00")


def test_issue_and_supply_take_piece_batch_in_whole_pieces():
    kitset = write_from_calc(parse(calc_sheets(), "708К.4"), None, who="Т", now=NOW)
    kitset, _ = kitset.with_edits([{"index": "КБ1", "art": "43025-0400", "per": "1,5", "scrap": "5"}],
                                  who="Т", now=NOW)
    first = issue_tasks(kitset, set())[0]
    assert [(item.article, item.need) for item in first.items] == [
        ("UL1007 22AWG", Decimal("15.75")), ("43025-0400", Decimal("16")),
    ]
    assert first.waiting[1] == "Корпус Molex: ГРН не выбран (16)"
    need = {line.article: line.need for line in supply_lines(kitset, [])}
    assert (need["UL1007 22AWG"], need["43025-0400"]) == (Decimal("15.75"), Decimal("16"))


def test_supply_matches_a_row_without_article_by_its_name():
    """A manual request typed without АРТИКУЛ КД used to stay «не заведено»: its name finds the position."""
    kitset = write_from_calc(parse(calc_sheets(), "708К.4"), None, who="Т", now=NOW)
    lines = {line.article: line for line in supply_lines(kitset, [
        SupplyRow("", "Запрос", "Новый", name="  корпус   MOLEX "),  # the spec name, spacing and case aside
        SupplyRow("", "Закупка", "В работе", name="43030-0007"),  # the КД article typed as the name
        SupplyRow("", "Запрос", "Новый", name="Что-то другое"),
    ])}
    assert lines["43025-0400"].stage == "Запрос · Новый"
    assert lines["43030-0007"].stage == "Закупка · В работе"
    assert lines["UL1007 22AWG"].stage == "не заведено"


def test_supply_short_is_need_less_free_stock_open_purchases_and_kits():
    kitset = write_from_calc(parse(calc_sheets(), "708К.4"), None, who="Т", now=NOW)
    lines = {line.article: line for line in supply_lines(kitset, [
        SupplyRow("43030-0007", "Запрос", "Новый", open_quantity=Decimal("10")),
        SupplyRow("43030-0007", "Приёмка", "Готово", received=True),  # accepted: counted on the shelf, not here
        SupplyRow("UL1007 22AWG", "Закупка", "В работе", open_quantity=Decimal("20")),
    ], stock=[
        SupplyStock("43025-0400", "Корпус Molex", Decimal("15")),
        SupplyStock("43030-0007", "Контакт", Decimal("4")),
        SupplyStock("", "43030-0007", Decimal("2")),  # a lot accepted without an article, named by it
    ], kitted=[SupplyStock("43030-0007", "Контакт", Decimal("6"))])}
    molex, contact, wire = lines["43025-0400"], lines["43030-0007"], lines["UL1007 22AWG"]
    assert (molex.need, molex.free, molex.ordered, molex.short) == (Decimal("20"), Decimal("15"), 0, Decimal("5"))
    assert (contact.need, contact.free, contact.ordered, contact.kitted, contact.short) == (
        Decimal("32"), Decimal("6"), Decimal("10"), Decimal("6"), Decimal("10"),
    )
    assert (wire.need, wire.ordered, wire.short) == (Decimal("15.75"), Decimal("20"), Decimal("0"))


def test_supply_counts_stock_without_grn_once_less_what_kits_marked_off_book():
    """«Есть на складе, без ГРН» covers the need like a lot does; a kit line marked «есть, не заведено» takes those
    same unbooked goods, so it uses the «без ГРН» up instead of being counted next to it."""
    kitset = write_from_calc(parse(calc_sheets(), "708К.4"), None, who="Т", now=NOW)
    rows = [SupplyRow("43030-0007", "Закупка", "В работе", open_quantity=Decimal("18"))]
    lotless = [SupplyStock("43030-0007", "Контакт", Decimal("12")), SupplyStock("", "Корпус Molex", Decimal("5"))]

    lines = {line.article: line for line in supply_lines(kitset, rows, off_book=lotless)}

    contact, molex = lines["43030-0007"], lines["43025-0400"]
    assert (contact.need, contact.free, contact.off_book, contact.ordered, contact.short) == (
        Decimal("32"), 0, Decimal("12"), Decimal("18"), Decimal("2"),
    )
    assert (molex.off_book, molex.short) == (Decimal("5"), Decimal("15"))  # matched by the spec name

    in_kits = [
        SupplyStock("43030-0007", "Контакт", Decimal("8"), off_book=True),  # «есть, не заведено», not issued yet
        SupplyStock("43030-0007", "Контакт", Decimal("3")),  # reserved on a lot
    ]
    kitted = {line.article: line for line in supply_lines(kitset, rows, kitted=in_kits, off_book=lotless)}
    contact = kitted["43030-0007"]
    assert (contact.kitted, contact.off_book, contact.short) == (Decimal("11"), Decimal("4"), Decimal("0"))
    assert contact.issued == 0
    # need 32: 18 bought + 11 kitted + 4 still unbooked on the shelf = 33 — the 8 marked off-book count once

    more = [SupplyStock("43030-0007", "Контакт", Decimal("20"), off_book=True)]
    over = {line.article: line for line in supply_lines(kitset, rows, kitted=more, off_book=lotless)}["43030-0007"]
    assert (over.kitted, over.off_book) == (Decimal("20"), Decimal("0"))  # never below zero


def _supply_kit_request():
    return FulfillmentRequest.create(
        number="К-1", source_idempotency_key="supply-test", source_fingerprint="supply-test",
        requester="Кладовщик", purpose="708К.4 · КБ1 · Жгут", deadline=NOW.date(), created_at=NOW,
        lines=(FulfillmentLine.create(article="КД-1", name="Провод", unit="м", requirement=Decimal("100")),),
    )


@pytest.mark.parametrize("state", ["снята отметка", "нет на складе", "отменена", "другой проект"])
def test_supply_kitting_does_not_cover_inactive_or_other_project_marks(state):
    request = _supply_kit_request()
    line_id = request.lines[0].id
    request = request.mark_off_book(line_id)
    if state == "снята отметка":
        request = request.clear_off_book(line_id)
    elif state == "нет на складе":
        request = request.mark_absent(line_id, by="Кладовщик", at=NOW)
    elif state == "отменена":
        request = request.cancel()
    else:
        request = replace(request, purpose="709К.1 · КБ1 · Жгут")
    assert supply_kitting("708К.4", [request]) == []


def test_supply_kitting_keeps_good_returns_out_of_lot_coverage():
    request = _supply_kit_request()
    bound, remainder = request.lines[0].bind(
        LotSnapshot(uuid4(), "ЦАР", "FRX.26.0000001", "", "1F4"), Decimal("100"),
    )
    assert remainder is None
    returned = bound.mark_issued().settle_return(Decimal("30"), Decimal("0"), Decimal("0"))
    (item,) = supply_kitting("708К.4", [replace(request, lines=(returned,))])
    assert (item.quantity, item.issued, item.off_book) == (Decimal("70"), Decimal("70"), False)


def test_sort_kitsets_like_portal():
    rows = [
        {"project": "10К.1", "customer": "Б", "status": "В работе", "updated_at": datetime(2026, 9, 1)},
        {"project": "9К.1", "customer": "А", "status": "Новый", "updated_at": datetime(2026, 9, 3)},
    ]
    statuses = ["Новый", "ТК готова", "КБ набрана", "В работе"]
    assert [r["project"] for r in sort_kitsets(rows, "upd", statuses)] == ["9К.1", "10К.1"]
    assert [r["project"] for r in sort_kitsets(rows, "upd_asc", statuses)] == ["10К.1", "9К.1"]
    assert [r["project"] for r in sort_kitsets(rows, "no", statuses)] == ["9К.1", "10К.1"]
    assert [r["project"] for r in sort_kitsets(rows, "status", statuses)] == ["9К.1", "10К.1"]
    assert [r["project"] for r in sort_kitsets(rows, "customer", statuses)] == ["9К.1", "10К.1"]


# ── «Стадия» on «Снабжение»: one word + tone (owner, 12.10.2026) ──


def _position(**values) -> kitsets.SupplyLine:
    base = {"article": "LP-12-C04PE-02-001", "name": "", "kbs": ("КБ1",), "need": Decimal("20"), "grn": "", "stage": "",
            "received": False}
    return kitsets.SupplyLine(**{**base, **values})


def _row(where: str, status: str, source: str, **values) -> SupplyRow:
    return SupplyRow("LP-12-C04PE-02-001", where, status, source, **values)


@pytest.mark.parametrize(("line", "key", "label", "tone"), [
    (_position(free=Decimal("25")), "stock", "Со склада", "info"),
    (_position(free=Decimal("5")), "short", "Не хватает 15", "danger"),
    (_position(free=Decimal("5"), ordered=Decimal("2.5")), "short", "Не хватает 12,5", "danger"),
    (_position(kitted=Decimal("20")), "kitting", "В комплектации", "ok"),
    (_position(kitted=Decimal("20"), issued=Decimal("12")), "kitting", "В комплектации", "ok"),
    # Everything the project needs is already issued from the warehouse (owner 17.10.2026): not «в комплектации».
    (_position(kitted=Decimal("20"), issued=Decimal("20")), "issued", "Выдано в производство", "ok"),
    (_position(ordered=Decimal("20"), rows=(_row("Закупка", "В работе", "ЗК-1", open_quantity=Decimal("20")),)),
     "procurement", "В закупке", "warn"),
    (_position(free=Decimal("20"), rows=(_row("Приёмка", "Готово", "ЗК-1", received=True),)),
     "received", "Принято на склад", "ok"),
    # A request entered without «В закупку»: no procurement line in ERP — bought outside the system.
    (_position(free=Decimal("20"), rows=(_row("Запрос", "Закрыто", "З-7"),)), "outside", "Куплено вне системы", "neutral"),
    (_position(ordered=Decimal("20"), rows=(_row("Запрос", "Новый", "З-8", open_quantity=Decimal("20")),)),
     "outside", "Куплено вне системы", "neutral"),
    # Procurement closed it from the shelf («Готово · без ГРН»): stock, no purchase.
    (_position(off_book=Decimal("20"), rows=(_row("Закупка", "Готово · без ГРН", "ЗК-2"),)), "stock", "Со склада", "info"),
    (_position(need=Decimal("0")), "none", "Нет потребности", "neutral"),
])
def test_supply_state(line, key, label, tone):
    state = kitsets.supply_state(line)
    assert (state.key, state.label, state.tone) == (key, label, tone)
    assert "Нужно" in state.hint


def test_supply_state_hint_carries_the_numbers_and_the_rows():
    short = kitsets.supply_state(_position(free=Decimal("5"), ordered=Decimal("2.5"), kitted=Decimal("1")))
    assert short.hint == "Нужно 20 · свободно 5 · без ГРН 0 · в закупке 2,5 · в комплектации 1 → не хватает 11,5"
    buying = kitsets.supply_state(_position(
        ordered=Decimal("20"), rows=(_row("Закупка", "В пути", "ЗК-1", open_quantity=Decimal("20")),),
    ))
    assert buying.hint.startswith("В закупке 20: ЗК-1 · Закупка · В пути")
    assert kitsets.supply_state(_position(free=Decimal("25"))).hint.startswith("Свободно на складе 25 из нужных 20")


def test_supply_lines_carry_the_first_link_of_the_position():
    kitset = manual_kitset(project="720К.1", customer="З", who="Т", now=NOW, assemblies=[
        {"index": "КБ1", "run": "1", "components": [{"art": "XHP-4", "per": "1"}]},
        {"index": "КБ2", "run": "1", "components": [{"art": "xhp-4", "per": "1", "link": "https://shop.example/xhp"}]},
    ])
    (line,) = supply_lines(kitset, [])
    assert line.link == "https://shop.example/xhp"


def test_supply_lines_count_the_issued_part_of_the_kits_apart_from_the_reserve():
    """A kit line holding 9, of it issued 5 (the rest reserved) — the position keeps both numbers (owner 17.10.2026)."""
    kitset = _replaced_wire_kitset()
    line = {item.article: item for item in supply_lines(kitset, [], kitted=[
        SupplyStock("GHR-04V-S", "Колодка 4pin 1.25мм", Decimal("9"), issued=Decimal("5"))])}["GHR-04V-S"]
    assert (line.kitted, line.issued) == (Decimal("9"), Decimal("5"))


def test_generator_bom_title_reads_like_the_kd_not_the_supplier_page():
    """Owner 22.10: «Данные из листа» showed supplier-page titles; `title` is the reference name, `name` stays as is."""
    from app.modules.references.load_mirror import BUNDLED_MIRROR, read_mirror
    from app.workflows.item_names import REF, ReferenceNames, StockNames

    snapshot = read_mirror(BUNDLED_MIRROR)
    book = ReferenceNames(record for records in snapshot.tables.values() for record in records)
    site = "Автомобильный провод ПВАМ (медный). Продажа от 5 м!"
    kitset = manual_kitset(project="720К.2", customer="З", who="Т", now=NOW, assemblies=[{
        "index": "КБ1", "name": "Жгут", "run": "10", "components": [
            {"art": "ПВАМ 0,35 красный", "type": "Провод", "name": site, "per": "0,5"},
            {"art": "ТУТ 3,0/1,5мм, чёрная", "type": "Трубка", "name": "Трубка термоусадочная ТУТ нг 3,0/1,5 черная, Rexant купить оптом", "per": "1"},
            {"art": "ТТК 6/2мм, чёрная", "type": "Трубка", "name": 'Трубка 85205 ТТК "Flex" 6/2 (КВТ)', "per": "1"},
            {"art": "SXH-001T-P0.6", "type": "Терминал", "name": "", "per": "2"},
            {"art": "XHP-4", "type": "Разъём", "name": "", "per": "1"},
            {"art": "ZZ-9", "type": "Разъём", "name": "", "per": "1"},
        ],
    }])
    rows = generator_bom(kitset, kitset.assembly("КБ1"), [], (book, StockNames()))["components"]
    assert [c["title"] for c in rows] == [
        "Провод ПВАМ 0,35 мм² красный",
        "Трубка термоусадочная ТУТ 3/1,5 мм, чёрная (Rexant)",
        "Трубка термоусадочная клеевая ТТК 6/2 мм, чёрная (КВТ Калуга)",
        "Контакт обжимной JST XH гнездо",
        "Корпус JST XH 4 конт.",
        "ZZ-9",  # the references do not know it: today's value
    ]
    assert rows[0]["title_source"] == REF and "справочника" in rows[0]["title_hint"]
    assert rows[0]["name"] == site  # the generator keeps recognising parts by `name`
    # Without resolvers the answer is what it was.
    assert "title" not in generator_bom(kitset, kitset.assembly("КБ1"), [])["components"][0]


def test_generator_bom_skips_a_row_zeroed_in_the_spec():
    """Владелец 25.10: строку расчёта не удаляют, а обнуляют в СПЯ и добавляют нужную — генератор берёт только её."""
    kitset = _replaced_wire_kitset()
    zeroed, _ = kitset.with_edits([{"index": "КБ1", "art": "GHR-04V-S", "per": "0", "scrap": "0"}], who="Т", now=NOW)
    rows = generator_bom(zeroed, zeroed.assembly("КБ1"), [])["components"]
    assert [(c["id"], c["art"]) for c in rows] == [("kit-0", "Силиконовый 28AWG черный")]


def test_calc_number_from_file_name_when_cell_is_an_unfilled_template():
    assert calc_project_number("К.", "853К. Расчет") == "853К."
    assert calc_project_number("К.", "Расчет без номера") == "К."


@pytest.mark.parametrize("value", ['ООО "', "АО «»", "ИП", "", "  ", "ООО «  »"])
def test_placeholder_customer_is_detected(value):
    assert customer_is_placeholder(value)


@pytest.mark.parametrize("value", ['ООО "Вионет"', "ИП Иванов", "Индивидуальный предприниматель Петров", "LLC Acme", "АО «Вектор»", "Вионет"])
def test_real_customer_is_not_a_placeholder(value):
    assert not customer_is_placeholder(value)


# ── КБ снята с заказа (владелец 10.12.2026, 663К.3 КБ4) ──


LATER = datetime(2026, 9, 30, 12, 0)


def _two_kb():
    return write_from_calc(parse(calc_sheets(), "708К.4"), None, who="Т", now=NOW)


def test_excluded_kb_leaves_the_order_with_reason_who_and_when():
    kitset = _two_kb()
    excluded = kitset.excluded(" кб2 ", reason="  Заказчик  снял  ", who="Технолог", now=LATER)
    row = excluded.exclusion("КБ2")
    assert (row.item_index, row.reason, row.excluded_by, row.excluded_at, row.active) == (
        "КБ2", "Заказчик снял", "Технолог", LATER, True,
    )
    assert [item.index for item in excluded.live_assemblies] == ["КБ1"]
    assert [item.index for item in excluded.assemblies] == ["КБ1", "КБ2"]  # the composition is kept
    assert excluded.version == kitset.version + 1 and excluded.updated_by == "Технолог"
    assert excluded.lines == kitset.lines - max(1, len(kitset.assembly("КБ2").components))
    assert kitset.exclusion("КБ2") is None and kitset.live_assemblies == kitset.assemblies


@pytest.mark.parametrize("index, reason, message", [
    ("КБ9", "Снята", "нет сборки «КБ9»"),
    ("КБ2", "   ", "Укажите причину"),
    ("КБ2", None, "Укажите причину"),
])
def test_exclusion_refuses_unknown_kb_and_empty_reason(index, reason, message):
    with pytest.raises(KitsetValidationError, match=message):
        _two_kb().excluded(index, reason=reason, who="Технолог", now=LATER)


def test_exclusion_refuses_a_kb_already_excluded_and_restore_of_a_kb_in_the_order():
    excluded = _two_kb().excluded("КБ2", reason="Снята", who="Технолог", now=LATER)
    with pytest.raises(KitsetValidationError, match="уже снята"):
        excluded.excluded("кб2", reason="Ещё раз", who="Технолог", now=LATER)
    with pytest.raises(KitsetValidationError, match="не снята"):
        excluded.restored("КБ1", who="Технолог", now=LATER)
    with pytest.raises(KitsetValidationError, match="раньше"):
        excluded.restored("КБ2", who="Технолог", now=NOW)


def test_restore_closes_the_row_and_a_repeat_exclusion_adds_a_new_one():
    excluded = _two_kb().excluded("КБ2", reason="Снята", who="Технолог", now=LATER)
    restored = excluded.restored("КБ2", who="Начальник", now=LATER)
    assert restored.exclusion("КБ2") is None
    assert [item.index for item in restored.live_assemblies] == ["КБ1", "КБ2"]
    (closed,) = restored.exclusions
    assert (closed.restored_by, closed.restored_at, closed.active) == ("Начальник", LATER, False)
    again = restored.excluded("КБ2", reason="Снова снята", who="Технолог", now=LATER)
    assert [(item.reason, item.active) for item in again.exclusions] == [("Снята", False), ("Снова снята", True)]
    assert again.exclusions[0].id != again.exclusions[1].id


def test_exclusion_survives_the_refresh_from_the_calculation():
    data = parse(calc_sheets(), "708К.4")
    excluded = write_from_calc(data, None, who="Т", now=NOW).excluded("КБ2", reason="Снята", who="Т", now=LATER)
    refreshed = write_from_calc(data, excluded, who="Т", now=LATER)
    assert refreshed.exclusions == excluded.exclusions
    assert [item.index for item in refreshed.live_assemblies] == ["КБ1"]


def test_issue_tasks_and_supply_skip_an_excluded_kb():
    kitset = _two_kb()
    excluded = kitset.excluded("КБ2", reason="Снята", who="Т", now=LATER)
    assert [task.index for task in issue_tasks(kitset, set())] == ["КБ1", "КБ2"]
    assert [task.index for task in issue_tasks(excluded, set())] == ["КБ1"]
    before = {line.article: line for line in supply_lines(kitset, [])}
    after = {line.article: line for line in supply_lines(excluded, [])}
    only_kb2 = {article for article, line in before.items() if line.kbs == ("КБ2",)}
    assert only_kb2 and not only_kb2 & after.keys()
    assert all("КБ2" not in line.kbs for line in after.values())


@pytest.fixture()
def kitset_session():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session, sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.shared.persistence import create_schema

    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    engine.dispose()


def test_repository_round_trip_of_exclusions_and_their_history(kitset_session):
    from sqlalchemy import func, select

    from app.modules.techcards.kitset_infrastructure import KitExclusionRow, SqlAlchemyKitsetRepository

    data = parse(calc_sheets(), "708К.4")
    with kitset_session() as session:
        repository = SqlAlchemyKitsetRepository(session)
        repository.save(write_from_calc(data, None, who="Т", now=NOW))
        session.commit()
    with kitset_session() as session:
        repository = SqlAlchemyKitsetRepository(session)
        current = repository.get("708К.4")
        assert current.exclusions == ()
        repository.save(current.excluded("КБ2", reason="Снята", who="Т", now=LATER), expected_version=current.version)
        session.commit()
    with kitset_session() as session:
        repository = SqlAlchemyKitsetRepository(session)
        stored = repository.get("708к.4")
        assert [(item.item_index, item.reason, item.active) for item in stored.exclusions] == [("КБ2", "Снята", True)]
        assert [item.index for item in repository.for_projects(["708К.4"])["708К.4"].live_assemblies] == ["КБ1"]
        assert [item.index for item in repository.list()[0].live_assemblies] == ["КБ1"]
        # «Обновить из расчёта» and a card written without its exclusions leave the row as it is.
        refreshed = write_from_calc(data, stored, who="Т", now=LATER)
        repository.save(refreshed)
        session.commit()
        repository.save(replace(refreshed, exclusions=(), version=refreshed.version + 1))
        session.commit()
    with kitset_session() as session:
        repository = SqlAlchemyKitsetRepository(session)
        stored = repository.get("708К.4")
        assert [item.index for item in stored.live_assemblies] == ["КБ1"]
        # Restore and exclude again in one save: the closing UPDATE goes before the new row (partial UNIQUE).
        again = stored.restored("КБ2", who="Н", now=LATER).excluded("КБ2", reason="Снова", who="Т", now=LATER)
        repository.save(again)
        session.commit()
    with kitset_session() as session:
        repository = SqlAlchemyKitsetRepository(session)
        rows = repository.get("708К.4").exclusions
        assert [(item.reason, item.restored_by, item.active) for item in rows] == [
            ("Снята", "Н", False), ("Снова", None, True),
        ]
        # Equal timestamps (one clock tick): the closed row reads first, the open one is always last for its КБ.
        assert rows[0].excluded_at == rows[1].excluded_at and rows[-1].active
        assert repository.delete("708К.4") == 1
        session.commit()
        assert session.scalar(select(func.count()).select_from(KitExclusionRow)) == 0


def test_database_refuses_a_second_live_exclusion_of_one_kb(kitset_session):
    from sqlalchemy.exc import IntegrityError

    from app.modules.techcards.kitset_infrastructure import SqlAlchemyKitsetRepository

    with kitset_session() as session:
        repository = SqlAlchemyKitsetRepository(session)
        card = _two_kb().excluded("КБ2", reason="Снята", who="Т", now=LATER)
        repository.save(card)
        session.commit()
        # Two «Снять с заказа» computed from the same read: the second row hits the partial UNIQUE index.
        twin = replace(card, exclusions=(), version=card.version).excluded("КБ2", reason="Тоже", who="Т", now=LATER)
        with pytest.raises(IntegrityError):
            repository.save(replace(twin, version=card.version))


PRINTED_MARKS = (
    "Маркировка", "Маркировка 2/1мм", "Маркировка 4,8/2,4 мм", 'Маркировка "TEST-1 + Зав.номер" 6/3мм', 'Маркировка "ABC"',
    "Маркировка «ВХОД 1» 4/2мм", "Маркировка кабеля", "Маркировка провода", "Маркировка жгута", "Маркировка соединителей",
    "Маркировка разъёма", "Маркировка разъемов", "Маркировка флажок", "Маркировка децимальный номер", "Маркировка XS7",
    "Маркировка A3", "  маркировка 2/1мм ", "МАРКИРОВКА КАБЕЛЯ",
)


@pytest.mark.parametrize("text", PRINTED_MARKS)
def test_a_printed_mark_is_one_of_the_known_texts(text):
    """Owner 22.12.2026, «Набор · 820К.»: «Маркировка 2/1мм — 6928 шт» stood in every kit."""
    for article, name in ((text, text), (text, ""), ("", text), ("поз. 12", text), ("Маркировка", text)):
        assert kitsets.is_printer_consumable(KitComponent(article=article, name=name)), (article, name)


@pytest.mark.parametrize("article,name", [
    ("248-501", "Маркировка клемм WAGO"),
    ("248-501", "Маркировка кабеля"),
    ("WAGO 793-501", "Маркировка WMB"),
    ("DEK 5/5", "Маркировка"),
    ("ZB 5", "Маркировка"),
    ("У-134", "Маркировка кабеля"),
    ("TMS SCE 1/4", "Маркировка кабеля"),
    ("0828734,", "Маркировка кабеля"),
    ("", "Маркировка клемм Phoenix Contact UC-TM 5 0818085"),
    ("Маркировка клемм Phoenix Contact UC-TM 5 0818085", ""),
    ("", "Маркировка, разъём DB-9M"),
    ("Трубка белая 2/1мм", "Маркировка 2/1мм"),
    ("Маркировка 2/1мм", "Трубка белая 2/1мм"),
    ("Маркировка кабеля", "TMS-SCE-1K-1/4-2.0-4"),
    ("", 'Маркировка "ABC" TMS-SCE'),
    ("", "Маркировка 2/1мм белая"),
    ("Хлястик", "Хлястик"),
    ("Маркировка хлястик", ""),
    ("ТУТ 2/1", "ТУТ 2/1"),
    ("Бирка маркировочная", ""),
    ("Маркировочная трубка 2/1мм", ""),
    ("Лента монтажная 3M", ""),
    ("Кабель ленточный 10х0,08", "Кабель ленточный, маркировка синяя"),
    ("", "Кабель, лента экрана, маркировка синяя"),
    ("Кабель ленточный 10х0,08, маркировка синяя", ""),
    ("FC-10", "Шлейф, лента 1,27 мм с маркировкой"),
    ("П-1", "Провод в ленте, маркировка белая"),
    ("", "Кабели ленточные, маркировка синяя"),
    ("", "Провода в ленте, маркировка белая"),
    ("", "Шлейфы ленточные с маркировкой"),
    ("", "Жгуты в ленте, маркировка А"),
])
def test_anything_else_stays_in_the_kit(article, name):
    assert not kitsets.is_printer_consumable(KitComponent(article=article, name=name))


@pytest.mark.parametrize("article,kind,name", [
    ("Лента Vell VL-S641", "Др", ""), ("VL-S641", "Лента", ""), ("LABEL-18", "Др", "Лента для этикеток"),
    ("Vell VL-S641 лента 18 мм", "Др", ""), ("Маркировочная лента 12 мм", "Др", ""),
    ("Термотрансферная лента для этикеток", "Др", ""), ("RB-110", "Др", "Риббон, красящая лента для этикеток"),
])
def test_the_printer_tape_is_still_a_consumable(article, kind, name):
    assert kitsets.is_printer_consumable(KitComponent(article=article, type=kind, name=name))


def test_a_mark_with_a_bound_grn_is_real_stock_while_the_tape_is_skipped_as_before():
    lot = KitLot(uuid4(), "ЦАР", "FRX.26.0000001")
    assert not kitsets.is_printer_consumable(KitComponent(article="Маркировка 2/1мм", lot=lot))
    assert kitsets.is_printer_consumable(KitComponent(article="Лента Vell VL-S641", type="Др", lot=lot))


def _marked_kitset(*marks):
    return manual_kitset(project="820К.1", customer="З", who="Т", now=NOW, assemblies=[{
        "index": "КБ1", "name": "Жгут", "run": "10", "components": [
            {"art": "GHR-04V-S", "type": "Разъём", "name": "Колодка", "per": "2"},
            *({"art": text, "type": "ТУТ", "name": text, "per": "4"} for text in marks),
        ],
    }])


def test_marks_stay_in_the_specification_and_leave_the_kit_and_the_supply():
    plain, marked = _marked_kitset(), _marked_kitset("Маркировка 2/1мм", "Маркировка кабеля")
    assert [row.article for row in marked.assemblies[0].components] == [
        "GHR-04V-S", "Маркировка 2/1мм", "Маркировка кабеля",
    ]
    assert issue_tasks(marked, set()) == issue_tasks(plain, set())
    rows = [SupplyRow("Маркировка 2/1мм", "Закупка", "В работе", open_quantity=Decimal("40"))]
    assert supply_lines(marked, rows) == supply_lines(plain, rows)


def test_a_kb_of_marks_only_has_nothing_to_pick_and_says_why():
    kitset = _marked_kitset("Маркировка 2/1мм")
    assembly = kitset.assemblies[0]
    assert kitsets.nothing_to_pick(replace(assembly, components=assembly.components[1:])) == (
        "набирать нечего: все позиции — расходник маркиратора"
    )
    assert kitsets.nothing_to_pick(assembly) == ""


# ── «Обновить из расчёта» говорит, что изменилось и что оставлено (обход 26.12.2026, PRJ-10) ────────────────────────


def _calc(**cells):
    """Расчёт `calc_sheets` с другими ячейками СПЯ: {артикул: (наименование, «на 1 шт», ссылка)}, None — строки нет."""
    sheets = calc_sheets()
    rows = []
    for row in sheets["СПЯ"]:
        change = cells.get(row[1], ...)
        if change is None:
            continue
        rows.append(row if change is ... else [*row[:3], *(str(cell) for cell in change)])
    sheets["СПЯ"] = grid(rows)
    return parse(sheets)


def test_a_kept_quantity_that_differs_from_the_calculation_is_named_with_both_numbers():
    stored = write_from_calc(_calc(), None, who="Т", now=NOW)
    again, notes = refresh_from_calc(_calc(**{"43025-0400": ("Корпус Molex", "2,5", "Склад")}), stored, who="Т", now=NOW)
    assert str(again.assembly("КБ1").components[1].per_unit) == "2"  # the card's number stays
    assert notes == (
        "КБ1: «на 1 шт» оставлено как в карточке: 43025-0400 — в расчёте 2,5, в карточке 2. "
        "Нужно число из расчёта — поправьте в «Спецификации».",)


def test_names_links_rows_runs_and_a_new_kb_are_named():
    data = _calc()
    stored = write_from_calc(data, None, who="Т", now=NOW).with_run("КБ2", 90, who="Т", now=NOW)
    fresh = _calc(**{"43025-0400": ("Корпус другой", "2", "https://s.example/2"), "UL1007 22AWG": None})
    fresh = replace(fresh, customer="АО Новый", assemblies=(
        replace(fresh.assemblies[0], name="Жгут питания 2", run=Decimal("25"),
                components=(*fresh.assemblies[0].components, KitComponent(article="NEW-1"))),
        fresh.assemblies[1], KitAssembly(index="КБ3", name="Ещё", run=Decimal("5")),
    ))
    _again, notes = refresh_from_calc(fresh, stored, who="Т", now=NOW)
    assert notes == (
        "Заказчик: «ООО Заказчик» → «АО Новый».",
        "КБ1: название «Жгут питания» → «Жгут питания 2».",
        "КБ1: тираж 10 → 25 по расчёту.",
        "КБ1: новые строки из расчёта: NEW-1.",
        "КБ1: строк больше нет в расчёте, убраны: UL1007 22AWG.",
        "КБ1: наименование оставлено как в карточке, в расчёте другое: 43025-0400.",
        "КБ1: ссылка оставлена как в карточке, в расчёте другое: 43025-0400.",
        "КБ2: тираж 90 введён вручную и оставлен, в расчёте 4.",
        "КБ3 добавлена из расчёта: тираж 5, строк состава 0.",
    )


def test_an_unchanged_calculation_says_nothing_and_leaves_the_same_content():
    stored = write_from_calc(_calc(), None, who="Т", now=NOW)
    again, notes = refresh_from_calc(_calc(), stored, who="Другой", now=LATER)
    assert notes == () and kitsets.same_content(again, stored)
    edited = stored.with_run("КБ1", 90, who="Т", now=NOW)
    assert not kitsets.same_content(edited, stored)


def test_nothing_is_said_about_the_quantities_of_an_excluded_kb():
    stored = write_from_calc(_calc(), None, who="Т", now=NOW).excluded("КБ1", reason="Снята", who="Т", now=NOW)
    fresh = _calc(**{"43025-0400": ("Корпус Molex", "7", "Склад")})
    assert refresh_from_calc(fresh, stored, who="Т", now=NOW)[1] == ()


def test_a_kb_gone_from_the_calculation_stays_in_the_card_as_it_was():
    stored = write_from_calc(_calc(), None, who="Т", now=NOW)
    fresh = _calc()
    again, _notes = refresh_from_calc(replace(fresh, assemblies=fresh.assemblies[1:]), stored, who="Т", now=NOW)
    assert [item.index for item in again.assemblies] == ["КБ2", "КБ1"]
    assert again.assembly("КБ1") == stored.assembly("КБ1")


@pytest.mark.parametrize(("title", "lead"), [
    ("Новый контакт по звонку с +7 000 000-00-00 из CoMagic", True),
    ("Новый контакт по звонку с +7 000 000-00-00", True),
    ("Новая заявка", False), ("ООО «Новый контакт»", False), ("АО «Новые технологии»", False),
    ("Новый Звонок ООО", False), ("", False), (None, False), ("CoMagic", True),
])
def test_a_crm_lead_title_is_not_a_customer(title, lead):
    assert kitsets.customer_is_lead_title(title) is lead
    # The partner's feed creates its projects by this rule, by itself: a lead title must not stop it.
    assert kitsets.customer_is_placeholder(title) is (not title)


def test_a_kb_is_restored_right_after_it_was_excluded_when_sqlite_dropped_the_zone():
    """PRJ-29: the moment read back is the shop wall clock, not UTC."""
    from datetime import timedelta

    from app.shared.clock import SHOP_TZ

    moment = datetime(2026, 12, 26, 12, 0, tzinfo=SHOP_TZ)
    stored = write_from_calc(_calc(), None, who="Т", now=NOW).excluded("КБ2", reason="Снята", who="Т", now=moment)
    naive = replace(stored, exclusions=(replace(stored.exclusions[0], excluded_at=moment.replace(tzinfo=None)),))
    assert naive.restored("КБ2", who="Т", now=moment + timedelta(seconds=1)).exclusion("КБ2") is None
    with pytest.raises(KitsetValidationError, match="раньше"):
        naive.restored("КБ2", who="Т", now=moment - timedelta(minutes=1))


def test_a_changed_kb_sheet_a_filled_name_and_an_excluded_kb_are_named():
    data = _calc()
    ops = tuple(replace(item, calc_ops=({"code": "CUT_WIRE", "len": "100"},)) for item in data.assemblies)
    stored = write_from_calc(replace(data, assemblies=ops), None, who="Т", now=NOW).excluded("КБ2", reason="Снята", who="Т", now=NOW)
    fresh = _calc(**{"UL1007 22AWG": ("Провод UL1007", "1,5", "https://snab.example/ul1007")})
    fresh = replace(fresh, assemblies=(
        replace(fresh.assemblies[0], calc_ops=({"code": "CUT_WIRE", "len": "120"},)),
        replace(fresh.assemblies[1], calc_ops=ops[1].calc_ops, name="Другое имя")))
    assert refresh_from_calc(fresh, stored, who="Т", now=NOW)[1] == (
        "КБ1: строки листа КБ1 расчёта (длины резки, лужение) изменились и взяты из расчёта.",
        "КБ1: пустые наименование или ссылка заполнены из расчёта: UL1007 22AWG.",
        "КБ2 (снята с заказа): данные обновлены по расчёту.",
    )
