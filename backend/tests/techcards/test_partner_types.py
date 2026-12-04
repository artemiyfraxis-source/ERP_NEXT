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
