"""«Общий стандарт» коаксиальных кабелей и разъёмов (владелец 02.12.2026): изготовитель неизвестен, известны тип кабеля
или серия разъёма — норма по стандарту типа/серии. И слова выбора «Своя сборка» на стенде ВАЦ: серия, пол, исполнение,
типы кабеля с карточками изготовителей."""

from dataclasses import replace

import pytest

from app.modules.references.application import import_coax_cards, load_generic_connectors
from app.modules.references.cable_structure import card_from_seed
from app.modules.references.coax_vswr import (GENERIC_MAKER, cable_type_name, cable_types, connector_cells, connector_kind,
                                              vswr_norm)
from app.modules.references.domain import TechOperationTab
from app.modules.references.load_cables import DEFAULT_FILE, GENERIC_FILE, read_seed
from app.modules.references.load_mirror import ACTOR
from tests.references.test_load_mirror import NOW, sessions, uow  # noqa: F401  (fixtures)


@pytest.mark.parametrize("text, kind", [
    ("SMA-male", ("SMA", "вилка", "прямой", "на кабель")),
    ("SMA-male R/A", ("SMA", "вилка", "угловой", "на кабель")),
    ("N-female flange", ("N", "розетка", "прямой", "на панель (фланец)")),
    ("TNC-female bulkhead", ("TNC", "розетка", "прямой", "на панель (проходной)")),
    ("MHF1-plug (Lock)", ("MHF1", "вилка", "прямой", "на кабель")),
    ("2.92mm-male", ("2.92mm", "вилка", "прямой", "на кабель")),
    ("RP-SMA-female R/A", ("RP-SMA", "розетка", "угловой", "на кабель")),
    ("QMA", ("QMA", "", "прямой", "на кабель")),
])
def test_connector_kind_reads_the_series_gender_angle_and_mount(text, kind):
    found = connector_kind(text)
    assert (found["series"], found["gender"], found["angle"], found["mount"]) == kind


def test_cable_types_put_the_type_card_as_the_standard_and_its_maker_cards_under_it():
    cards = tuple(card_from_seed(item, n) for n, item in enumerate(read_seed(DEFAULT_FILE)["cables"]))
    groups = {group["type"]: group for group in cable_types(cards, ["RG58", "RG-6"])}
    rg58 = groups["RG-58"]
    assert rg58["generic"] == "RG-58"
    assert {card["article"] for card in rg58["cards"]} >= {"BS1889", "BS1872"}
    assert all(card["maker"] for card in rg58["cards"])
    assert groups["RG-6"] == {"type": "RG-6", "generic": None, "cards": []}   # 75 Ом — своей карточки нет
    assert cable_type_name(cards, "RG58") == "RG-58" and cable_type_name(cards, "RG-58 C/U") == "RG-58"


def test_every_generic_cable_card_is_a_valid_card_marked_as_the_type_standard():
    cards = {item["name"]: item for item in read_seed(DEFAULT_FILE)["cables"]}
    for name in ("RG-213", "LMR-100", "РК50-4-11", "РК50-2-11", "РК50-1,5-21"):
        card = card_from_seed(cards[name], 0)
        assert not card.is_maker_card and card.attenuation, name
        assert cards[name]["notes_ru"].startswith("Общий стандарт типа, не изделие изготовителя:"), name
        assert cards[name]["sources"], name


def test_generic_connectors_are_created_once_never_touch_a_maker_row_and_give_a_norm(uow):  # noqa: F811
    document = read_seed(GENERIC_FILE)
    assert all(entry["article"].endswith(f"({GENERIC_MAKER})") for entry in document["connectors"])
    assert all(entry.get("source") for entry in document["connectors"] if entry["bands"])
    first = load_generic_connectors(document, ACTOR, NOW, uow)
    assert len(first["created"]) == len(document["connectors"]) and not first["filled"]
    second = load_generic_connectors(document, ACTOR, NOW, uow)
    assert second["created"] == [] and second["filled"] == []
    with uow:
        rows = [record.fields for record in uow.tech_operations.list(tab=TechOperationTab.COAX, query="", limit=1000)]
    sma = next(row for row in rows if row["Артикул"] == f"SMA-male ({GENERIC_MAKER})")
    assert sma["Тип/Серия"] == "SMA-male" and sma["Производитель"] == GENERIC_MAKER and sma["КСВН по полосам"]
    n = next(row for row in rows if row["Артикул"] == f"N-male ({GENERIC_MAKER})")
    assert not n.get("КСВН по полосам")   # no reliable source — no steps: the norm is «не определена», the controller decides
    # The norm works with the generic cards like with any others: SMA вилка × 2 on the RG-58 type card.
    cables = tuple(card_from_seed(item, n) for n, item in enumerate(read_seed(DEFAULT_FILE)["cables"]))
    rg58 = next(card for card in cables if card.name == "RG-58")
    article = f"SMA-male ({GENERIC_MAKER})"
    assert connector_cells(rows, article)[1] is not None or sma["КСВН по полосам"]
    norm = vswr_norm([("A", article), ("B", article)], rows, rg58, "RG-58", 1000, ())
    assert norm["status"] == "ok" and norm["vswrMax"] is not None, norm
    undefined = vswr_norm([("A", f"N-male ({GENERIC_MAKER})"), ("B", article)], rows, rg58, "RG-58", 1000, ())
    assert undefined["status"] == "undefined"


def test_a_generic_row_with_bands_already_set_keeps_them(uow):  # noqa: F811
    document = read_seed(GENERIC_FILE)
    load_generic_connectors(document, ACTOR, NOW, uow)
    with uow:
        record = next(r for r in uow.tech_operations.list(tab=TechOperationTab.COAX, query="", limit=1000)
                      if r.fields["Артикул"] == f"SMA-male ({GENERIC_MAKER})")
        uow.tech_operations.save(replace(record, fields={**record.fields, "КСВН по полосам": '[{"to_ghz": 6, "vswr": 1.3}]'}))
        uow.commit()
    assert load_generic_connectors(document, ACTOR, NOW, uow)["filled"] == []
    with uow:
        record = next(r for r in uow.tech_operations.list(tab=TechOperationTab.COAX, query="", limit=1000)
                      if r.fields["Артикул"] == f"SMA-male ({GENERIC_MAKER})")
    assert record.fields["КСВН по полосам"] == '[{"to_ghz": 6, "vswr": 1.3}]'


def test_the_generic_cable_cards_load_with_the_others(uow):  # noqa: F811
    result = import_coax_cards(read_seed(DEFAULT_FILE), ACTOR, NOW, uow)
    assert result["created"] == len(read_seed(DEFAULT_FILE)["cables"])
