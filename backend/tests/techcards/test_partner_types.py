from app.modules.requests.domain import unit_for_type
from app.modules.techcards.partner_types import OUR_KINDS, PARTNER_TYPES, map_partner_type


def test_partner_words_map_to_our_kinds():
    assert map_partner_type("Соединитель").kind == "Соед"
    assert map_partner_type("Терминал").kind == "Терминал"
    assert map_partner_type("Провод").kind == "Провод"
    assert map_partner_type("Кабель").kind == "Кабель"
    assert map_partner_type("Термоусадочная трубка").kind == "ТУТ"
    assert all(map_partner_type(word).known for word in PARTNER_TYPES)
    assert set(PARTNER_TYPES.values()) <= set(OUR_KINDS)


def test_case_spaces_and_yo_do_not_matter_and_our_own_words_pass():
    assert map_partner_type("  соединитель ").kind == "Соед"
    assert map_partner_type("ОПЛЕТКА").kind == "Оплётка"
    assert map_partner_type("Соед").known and map_partner_type("Соед").kind == "Соед"
    assert map_partner_type("ттк").kind == "ТТК"


def test_metre_kinds_keep_their_unit():
    assert unit_for_type(map_partner_type("Провод").kind) == "м"
    assert unit_for_type(map_partner_type("Термоусадочная трубка").kind) == "м"
    assert unit_for_type(map_partner_type("Соединитель").kind) == "шт"


def test_unknown_type_is_kept_verbatim_and_marked():
    mapped = map_partner_type("Гофротруба  ПНД")
    assert not mapped.known
    assert mapped.kind == "Гофротруба ПНД" == mapped.partner
    empty = map_partner_type(None)
    assert not empty.known and empty.kind == ""


# Every type word of the live feed (04.12.2026), with its spelling variants.
LIVE_KNOWN = {
    "Соед": "Соед", "Соединитель": "Соед", "Разъем": "Разъем", "Разъём": "Разъем", "Разъёмы": "Разъем",
    "Разъемы": "Разъем", "Корпус": "Корпус", "Компонент": "Компонент", "ЭКБ": "Компонент",
    "Терминал": "Терминал", "Терминалы": "Терминал",
    "Провод": "Провод", "Монтажный провод": "Провод", "Монтажные провода": "Провод",
    "Кабель": "Кабель", "Коаксиальный кабель": "Кабель",
    "ТУТ": "ТУТ", "ТТК": "ТТК", "Маркировка": "Маркировка", "Др": "Др",
}
LIVE_UNKNOWN = ("Оболочка", "Расходник", None)


def test_every_live_feed_spelling_maps_to_one_kind():
    assert {word: map_partner_type(word).kind for word in LIVE_KNOWN} == LIVE_KNOWN
    assert all(map_partner_type(word).known for word in LIVE_KNOWN)


def test_mixed_live_words_stay_unknown_and_keep_the_word():
    for word in LIVE_UNKNOWN:
        mapped = map_partner_type(word)
        assert not mapped.known and mapped.kind == (word or "")


def test_a_free_text_type_flows_through_supply_and_issue_with_the_unit_its_name_implies():
    from datetime import datetime
    from decimal import Decimal

    from app.modules.techcards.kitsets import KitAssembly, KitComponent, Kitset, issue_tasks, supply_lines

    tube = KitComponent("ТУТ 9/4,5мм", "Оболочка", name="ТУТ 9/4,5мм, черная", per_unit=Decimal("0.2"))
    gland = KitComponent("PG-7", "Оболочка", name="Ввод кабельный PG-7", per_unit=Decimal("1"))
    kitset = Kitset(project="900К.1", customer="АО «Пример»", calc_source="partner:900К.1",
                    assemblies=(KitAssembly("КБ1", "Жгут", Decimal("10"), (tube, gland)),),
                    updated_at=datetime(2026, 12, 4), updated_by="x", created_at=datetime(2026, 12, 4))
    assert {line.article: (line.unit, line.need) for line in supply_lines(kitset, [])} == {
        "ТУТ 9/4,5мм": ("м", Decimal("2.00")), "PG-7": ("шт", Decimal("10"))}
    (task,) = issue_tasks(kitset, set())
    assert [(item.article, item.unit) for item in task.items] == [("ТУТ 9/4,5мм", "м"), ("PG-7", "шт")]
