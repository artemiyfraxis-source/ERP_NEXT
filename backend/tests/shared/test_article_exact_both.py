"""Партия, у которой и артикул, и наименование — как у позиции, — эта позиция, что бы ни лежало рядом (обход 26.12.2026,
KIT-12); правило владельца 13.10 («BL2018P-04 / SMP-04V-BC» — по наименованию, артикул КД не решает) не меняется."""

from types import SimpleNamespace

import pytest

from app.shared import article_match


def lot(article: str, name: str) -> SimpleNamespace:
    return SimpleNamespace(article=article, name=name)


def labels(article: str, name: str, *lots) -> dict[str, str]:
    """Наименование партии → чем она совпала, у тех, что остались кандидатами."""
    return {found.name: match.label for match, found in article_match.candidates(article, name, lots)}


NV4 = ("НВ4 0,5", "Провод НВ4 0,5 мм²")
RED = lot("Провод НВ-4 0.5 мм² красный", "Провод НВ-4 0.5 мм² красный")


@pytest.mark.parametrize("own", [lot(*NV4), lot("hb4 0.5", " провод  нв4 0.5 мм² ")])
def test_the_same_article_and_name_is_exact_next_to_a_lookalike(own):
    assert labels(*NV4, own, RED)[own.name] == "exact-name_kd"
    assert labels(*NV4, RED, own)[RED.name].startswith("fuzzy-")


def test_the_same_article_with_another_name_is_still_doubted_next_to_a_lookalike():
    other = lot("НВ4 0,5", "Провод монтажный")
    assert labels(*NV4, other, RED)[other.name] == "fuzzy-name_in"
    own = lot(*NV4)
    both = labels(*NV4, other, RED, own)
    assert (both[own.name], both[other.name]) == ("exact-name_kd", "fuzzy-name_in")


def test_a_lot_the_kd_article_alone_found_is_exact_when_its_name_is_the_positions():
    """Наименование без кода нашло только похожую партию: своя, найденная артикулом, — не «наименование другое»."""
    own = lot("KD-17", "Разъём SMA вилка под RG-316")
    cable = lot("RG-316", "Кабель коаксиальный RG-316")
    assert labels("KD-17", "Разъём SMA вилка под RG-316", cable, own) == {own.name: "exact-name_kd", cable.name: "fuzzy-name_in"}
    foreign = lot("KD-17", "Гильза")
    assert labels("KD-17", "Разъём SMA вилка под RG-316", cable, foreign)[foreign.name] == "exact"


def test_two_part_numbers_in_the_name_stay_the_owners_rule():
    bl, smp = lot("BL2018P-04", "Корпус"), lot("SMP-04V-BC", "Колодка")
    assert set(labels("BL2018P-04", "BL2018P-04 / SMP-04V-BC", bl, smp).values()) == {"fuzzy-name_in"}
    assert labels("BL2018P-04", "SMP-04V-BC", bl, smp) == {"Колодка": "exact-name_article"}
    # Найденная по наименованию точно — только она, даже если рядом партия с артикулом КД.
    named = lot("BL2018P-04", "Колодка SMP")
    assert labels("BL2018P-04", "SMP-04V-BC", named, smp) == {"Колодка": "exact-name_article"}


def test_without_a_lookalike_nothing_changes():
    a, b = lot("KD-1", "Гильза"), lot("KD-1", "Втулка")
    assert labels("KD-1", "Гильза", a, b) == {"Гильза": "exact", "Втулка": "exact"}


# Разные детали, которые похожи друг на друга записью: вид тире, знак умножения, цвет, длина, префикс, сечение, пустые
# поля, прочерк вместо артикула.
DIFFERENT = (
    ("НВ-4 0,5", "Провод НВ-4 0,5 мм²"), ("НВ–4 0,5", "Провод НВ–4 0,5 мм²"), ("НВ—4 0,5", "Провод НВ—4 0,5 мм²"),
    ("НВ-4 0,35", "Провод НВ-4 0,35 мм²"), ("НВ-4 0,5 красный", "Провод НВ-4 0,5 мм² красный"),
    ("НВ-4 0,5 синий", "Провод НВ-4 0,5 мм² синий"), ("НВ-4 0,5", "Провод НВ-4 0,5 мм² белый"),
    ("КММ 4×0,35", "Кабель КММ 4×0,35"), ("КММ 4x0,35", "Кабель КММ 4x0,35"), ("КММ 2x0,35", "Кабель КММ 2x0,35"),
    ("M3x10", "Винт M3x10"), ("M3x12", "Винт M3x12"), ("M3x100", "Винт M3x100"),
    ("480699-0", "Корпус 480699-0"), ("1-480699-0", "Корпус 1-480699-0"), ("XHP-4", "Корпус XHP-4"),
    ("XHP-4", "Корпус XHP-4 белый"), ("XHP-40", "Корпус XHP-40"), ("B-XHP-4", "Корпус B-XHP-4"),
    ("", "Гайка М3"), ("", "Гайка М4"), ("-", "Гайка М5"), ("-", "Провод монтажный"), ("—", "Гайка М6"), ("-", ""),
    ("KD-7", ""), ("BL2018P-04", "BL2018P-04 / SMP-04V-BC"),
)


def _exact(article: str, name: str, *lots) -> list:
    """Что возьмёт «Взять» (`pick_found`): точные по наименованию; по одному артикулу — только если оно не нашло ничего."""
    found = article_match.candidates(article, name, lots)
    named = any(match.basis == "name" for match, _lot in found)
    return [part for match, part in found if match.kind == article_match.EXACT and (match.basis == "name" or not named)]


@pytest.mark.parametrize("own", range(len(DIFFERENT)), ids=str)
def test_no_other_part_becomes_exact_and_the_own_one_does(own):
    article, name = DIFFERENT[own]
    others = [lot(*pair) for index, pair in enumerate(DIFFERENT) if index != own]
    for other in others:  # по одной: другая деталь не точная; тот же артикул без похожей рядом — правило владельца 09.12
        if not article_match.compact(article) or other.article != article:
            assert _exact(article, name, other) == [], (other.article, other.name)
    code = article_match.compact(name)[1:]
    if len(code) < 4 or not any(char.isdigit() for char in code):
        return  # в наименовании нет кода — похожей по нему партии не бывает
    near = lot(code, "Похожая партия")  # артикул внутри наименования: наименование находит и её
    assert _exact(article, name, *others, near) == []
    mine = lot(article, name)
    assert _exact(article, name, near, *others, mine) == ([mine] if article_match.compact(article) else [])


def test_the_latin_and_the_cyrillic_x_are_one_sign_and_the_multiplication_sign_is_doubted():
    assert labels("КММ 4x0,35", "Кабель КММ 4x0,35", lot("КММ 4х0,35", "Кабель КММ 4х0,35")) == {"Кабель КММ 4х0,35": "exact-name_kd"}
    assert _exact("КММ 4x0,35", "Кабель КММ 4x0,35", lot("КММ 4×0,35", "Кабель КММ 4×0,35")) == []


def test_a_dash_is_not_an_article():
    """Прочерк в обоих артикулах делал «Гайку» точной партией «Провода»; с тем же наименованием — как было."""
    assert labels("-", "Гайка М3", lot("-", "Провод монтажный")) == {}
    assert labels("-", "Гайка М3", lot("-", "Гайка М3")) == {"Гайка М3": "exact"}
    index = article_match.LotIndex([lot("-", "Провод монтажный"), lot("-", "Гайка М3")])
    assert [(match.label, found.name) for match, found in index.matches("-", "Гайка М3")] == [("exact", "Гайка М3")]
    # Прочерк с тем же наименованием рядом с похожей партией точным не становится: артикула, который подтвердил бы, нет.
    near = lot("М3", "Гайка М3x0,5")
    settled = article_match.settle("Гайка М3x0,5", [(article_match.Match("exact", ""), lot("-", "Гайка М3x0,5")),
                                                   (article_match.Match("fuzzy", "name_in"), near)])
    assert [match.label for match, _found in settled] == ["exact", "fuzzy-name_in"]


def test_a_lot_named_with_two_part_numbers_is_doubted_for_the_position_smp():
    """Партия названа парой «BL2018P-04 / SMP-04V-BC», позиция — SMP-04V-BC: одна она «похоже»; рядом со своей партией
    SMP-04V-BC точна только своя."""
    pair, smp = lot("BL2018P-04", "BL2018P-04 / SMP-04V-BC"), lot("SMP-04V-BC", "Колодка")
    assert labels("SMP-04V-BC", "SMP-04V-BC", pair) == {pair.name: "fuzzy-name_in"}
    assert labels("SMP-04V-BC", "SMP-04V-BC", pair, smp) == {smp.name: "exact-name_article", pair.name: "fuzzy-name_in"}
    assert labels("SMP-04V-BC", "Колодка SMP-04V-BC", pair) == {pair.name: "fuzzy-in_name"}
