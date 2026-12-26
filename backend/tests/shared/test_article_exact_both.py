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
