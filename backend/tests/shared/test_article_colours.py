"""Партия другого цвета — не та же деталь (28.12.2026): цвета читает один читатель — тот же, что у «Поставки»; `match_lot` и `LotIndex` дают один
класс на случайных данных, другой цвет — последнее из похожих и никогда не точное."""

import random
from types import SimpleNamespace

import pytest

from app.modules.references import core_colors
from app.shared import article_match
from app.shared import colours as shared_colours
from app.shared.article_match import EXACT, FUZZY, OTHER_COLOUR, match_lot
from app.shared.colours import colour_text, differ, is_colour, name_colours, text_colours as colours
from app.workflows.wire_names import item_colours, said_colours
from tests.workflows.test_wire_names import WRITTEN


def lot(article: str, name: str) -> SimpleNamespace:
    return SimpleNamespace(article=article, name=name)


@pytest.mark.parametrize("text, said", [
    ("НВ-4 0,5 красный", "красный"), ("нв-4 0,5 КРАСН.", "красный"), ("НВ4 0,2 крас", "красный"), ("трубка черная", "чёрный"),
    ("чёрн.", "чёрный"), ("Housing, black", "чёрный"), ("cиний", "синий"),  # «c» — латинская
    ("бело-синий", "бело-синий"), ("сине-белый", "сине-белый"), ("ПуГВ 4 жёлто-зелёный", "жёлто-зелёный"),
    ("ПуГВ 4 зелено-желтая", "жёлто-зелёный"), ("белый/синий", "белый, синий"), ("тёмно-синяя", "тёмно-синий"),
    ("НВ-4 0,5 ж/з", "жёлто-зелёный"), ("НВ-4 0,5 кр.", "красный"), ("чр", "чёрный"), ("BK", "чёрный"), ("ТУТ 4/2 WH", "белый"),
    ("салатовый", "светло-зелёный"), ("бордо", "бордовый"), ("коричнев.", "коричневый"), ("темно-красный", "темно-красный"),
    ("Провод ПВАМ 0,35 роз.", "розовый"), ("XH 4pin роз.", ""), ("НВ-4 сер. 123", ""), ("ПуГВ 1,0 1 кор.", ""),
    ("Лента 12 мм чёрный на белом", ""), ("Tape, black on white", ""), ("Лента белая, чёрным на жёлтом", "белый"),
    ("красный на складе", "красный"), ("ярко освещённый", ""),
    ("Реле серии 55", ""), ("посеребрённый", ""), ("синхронный", ""), ("reduced", ""), ("Белкаб", ""),
    ("TS-1-BLACK", "чёрный"), ("", ""), (None, ""),
])
def test_a_colour_is_read_as_a_whole_word(text, said):
    assert colour_text(colours(text)) == said


def test_the_colour_agrees_with_the_word_it_stands_by():
    assert colour_text(colours("синий"), feminine=True) == "синяя"
    assert colour_text(colours("белый, чёрно-красный"), feminine=True) == "белая, чёрно-красная"


def test_there_is_one_palette_and_one_reader():
    assert core_colors._PALETTE is shared_colours._PALETTE and core_colors.name_colours is name_colours
    assert not hasattr(article_match, "_PALETTE")


# «светло-зелёно» alone is half a word, nobody writes it: such stems are left out.
FORMS = sorted({form for name, stem, aliases in shared_colours._PALETTE for form in (name, *aliases, *(() if "-" in stem else (stem,)))}
               | set(WRITTEN)
               | {f"{left}{sep}{right}" for left in ("бело", "сине", "чёрно", "б", "ж", "тёмно") for sep in "-/ "
                  for right in ("синий", "красная", "з", "зелёный")
                  if left != "тёмно" or sep != "/" and right != "з"})


def test_every_form_the_delivery_reads_the_kit_desk_reads_the_same():
    """Каждое написание, которое понимает «Поставка» (#1784), — тот же цвет для набора: у провода и у другой детали."""
    read = 0
    for form in FORMS:
        for text, theirs in ((f"Провод НВ-4 0,5 {form}", said_colours((), f"Провод НВ-4 0,5 {form}")),
                             (f"Корпус XHP-4 {form}", item_colours(f"Корпус XHP-4 {form}"))):
            assert not theirs or colours(text) == set(theirs), text
            read += bool(theirs)
    assert read > 200


@pytest.mark.parametrize("token, colour", [
    ("черная", True), ("белый/синий", True), ("бело-синяя", True), ("ж/з", True), ("BK", True), ("тёмно-синий", True),
    ("TS-1-BLACK", False), ("SMA-black", False), ("XHP-4", False), ("серия", False), ("", False),
])
def test_a_token_is_a_colour_only_as_a_whole(token, colour):
    assert is_colour(token) is colour


@pytest.mark.parametrize("kd, other, different", [
    ("красный", "синий", True), ("красный", "красная", False), ("красный", "", False), ("", "синий", False),
    ("красный, чёрный", "чёрный", False), ("бело-синий", "белый/синий", False), ("бело-синий", "сине-белый", False),
    ("жёлто-зелёный", "зелёный", True), ("бело-синий", "бело-красный", True), ("бело-синий", "синий", True),
    ("тёмно-синий", "синий", True), ("светло-зелёный", "зелёный", True), ("салатовый", "светло-зелёный", False),
    ("ж/з", "зелёно-жёлтый", False), ("ж/з", "жёлтый/зелёный", False), ("ж/з", "красный", True), ("бордо", "красный", True),
    ("чёрный на белом", "красный", False), ("красный/чёрный", "жёлтый", True),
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
COLOURS = ("", "", "красный", "красн.", "кр.", "синий", "cиняя", "тёмно-синий", "black", "BK", "чёрная", "бело-синий", "белый/синий",
           "жёлто-зелёный", "ж/з", "бел", "сер. 12", "чёрный на белом")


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
