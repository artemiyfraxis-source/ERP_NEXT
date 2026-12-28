"""Партия другого цвета — не та же деталь (28.12.2026): цвета читаются целыми словами, `match_lot` и `LotIndex` дают один
класс на случайных данных, другой цвет — последнее из похожих и никогда не точное."""

import random
from types import SimpleNamespace

import pytest

from app.modules.references import core_colors
from app.shared import article_match
from app.shared.article_match import EXACT, FUZZY, OTHER_COLOUR, colour_text, colours, differ, match_lot


def lot(article: str, name: str) -> SimpleNamespace:
    return SimpleNamespace(article=article, name=name)


@pytest.mark.parametrize("text, said", [
    ("НВ-4 0,5 красный", "красный"), ("нв-4 0,5 КРАСН.", "красный"), ("НВ4 0,2 крас", "красный"), ("трубка черная", "чёрный"),
    ("чёрн.", "чёрный"), ("Housing, black", "чёрный"), ("cиний", "синий"),  # «c» — латинская
    ("бело-синий", "бело-синий"), ("сине-белый", "бело-синий"), ("ПуГВ 4 жёлто-зелёный", "жёлто-зелёный"),
    ("ПуГВ 4 зелено-желтая", "жёлто-зелёный"), ("белый/синий", "белый, синий"), ("тёмно-синяя", "синий"),
    ("Реле серии 55", ""), ("посеребрённый, серебро", ""), ("синхронный", ""), ("reduced", ""), ("Белкаб", ""),
    ("TS-1-BLACK", ""), ("", ""), (None, ""),
])
def test_a_colour_is_read_as_a_whole_word(text, said):
    assert colour_text(colours(text)) == said


def test_the_colour_agrees_with_the_word_it_stands_by():
    assert colour_text(colours("синий"), feminine=True) == "синяя"
    assert colour_text(colours("белый/чёрно-красный"), feminine=True) == "белая, чёрно-красная"


def test_every_colour_of_the_wire_base_is_read_here():
    """Палитра справочника (`core_colors`) шире: оттенок здесь — его основной цвет, цвет покрытия контакта не читается."""
    unread = {"золотистый", "серебристый", "натуральный"}
    for name, _stem, _aliases in core_colors._PALETTE:
        said = colour_text(colours(name))
        assert said == ("" if name in unread else name.split("-")[-1]), name


@pytest.mark.parametrize("kd, other, different", [
    ("красный", "синий", True), ("красный", "красная", False), ("красный", "", False), ("", "синий", False),
    ("красный, чёрный", "чёрный", False), ("бело-синий", "белый/синий", False), ("бело-синий", "сине-белый", False),
    ("жёлто-зелёный", "зелёный", True), ("бело-синий", "бело-красный", True),
])
def test_colours_differ_only_when_both_sides_name_them_and_share_none(kd, other, different):
    assert differ(colours(kd), colours(other)) is differ(colours(other), colours(kd)) is different


def test_another_colour_is_never_exact_whatever_found_the_lot():
    red = "Провод НВ-4 0,5 красный"
    assert match_lot("НВ-4 0,5", red, "НВ-4 0,5", "Провод НВ-4 0,5 синий").label == "fuzzy-other_colour"
    assert match_lot("НВ-4 0,5", red, "НВ-4 0,5", "Провод НВ-4 0,5").label == "exact-name_kd"
    assert match_lot("НВ-4 0,5", "Провод НВ-4 0,5", "НВ-4 0,5", "Провод НВ-4 0,5 синий").label == "exact-name_kd"
    # Трубка и корпус — как провод; совпадение только по артикулу КД остаётся «по артикулу».
    assert match_lot("ТУТ 4/2", "Трубка белая", "ТУТ 4/2", "Трубка чёрная") == article_match.Match(FUZZY, OTHER_COLOUR)
    assert match_lot("", "XHP-4", "XHP-4", "Корпус белый").label == "exact-name_article"
    assert match_lot("чёрный", "XHP-4", "XHP-4", "Корпус белый") == article_match.Match(FUZZY, OTHER_COLOUR, named=True)


def test_another_colour_is_offered_last_and_does_not_let_the_kd_article_decide():
    """Правило владельца 13.10 держится: наименование нашло партию (пусть другого цвета) — один артикул КД не точный."""
    blue = lot("SMP-04V-BC", "Колодка синяя")
    by_article, lookalike = lot("BL2018P-04", "Корпус"), lot("SMP-04V", "Колодка")
    found = article_match.candidates("BL2018P-04", "SMP-04V-BC красная", [blue, lookalike, by_article])
    assert [(match.label, match.basis) for match, _lot in found] == [
        ("exact", "article"), ("fuzzy-name_in", "name"), ("fuzzy-other_colour", "name")]
    assert max(article_match._RANK_ORDER, key=lambda rule: article_match.rank(article_match.Match(FUZZY, rule))) == OTHER_COLOUR
    assert set(article_match._RANK_ORDER) == {*article_match._NAME_RULES, *article_match._ARTICLE_RULES, OTHER_COLOUR}


ARTICLES = ("НВ-4 0,5", "НВ4 0,5", "HB-4 0,5", "нв4", "XHP-4", "XHP4", "ТУТ 4/2", "ТУТ 4/2 белая", "SMP-04V-BC", "-", "")
WORDS = ("Провод", "Корпус", "Трубка", "НВ-4 0,5", "НВ4 0,50", "XHP-4", "ТУТ 4/2", "SMP-04V-BC", "мм²", "серии", "/", "-")
COLOURS = ("", "", "красный", "красн.", "синий", "cиняя", "black", "чёрная", "бело-синий", "белый/синий", "жёлто-зелёный", "бел")


def _side(rng: random.Random) -> SimpleNamespace:
    colour = rng.choice(COLOURS)
    name = " ".join(rng.sample(WORDS, rng.randint(0, 3)) + [colour]).strip()
    return lot(f"{rng.choice(ARTICLES)}{' ' + rng.choice(COLOURS) if rng.random() < 0.2 else ''}", name)


@pytest.mark.parametrize("seed", range(8))
def test_match_lot_and_lot_index_give_the_same_class(seed):
    rng = random.Random(seed)
    lots = [_side(rng) for _ in range(200)]
    index = article_match.LotIndex(lots)
    seen: dict[str, int] = {}
    for _ in range(150):
        kd = _side(rng)
        pairs = [(match, id(item)) for item in lots
                 if (match := match_lot(kd.article, kd.name, item.article, item.name)) is not None]
        assert [(match, id(item)) for match, item in index.matches(kd.article, kd.name)] == pairs
        for match, item in index.matches(kd.article, kd.name):
            different = differ(colours(kd.article, kd.name), colours(item.article, item.name))
            assert (match.rule == OTHER_COLOUR) is different and (match.kind == EXACT) <= (not different)
            seen[match.kind if not different else OTHER_COLOUR] = seen.get(match.kind if not different else OTHER_COLOUR, 0) + 1
    assert min(seen.get(kind, 0) for kind in (EXACT, FUZZY, OTHER_COLOUR)) > 50  # данные задевают все три класса
