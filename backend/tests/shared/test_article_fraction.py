"""Fractions in an article (`app.shared.article_key`, coordinator 24.12.2026): every key of the application drops «.» and «-», so «НВИ 2.5-4» and «НВИ 25-4» — 2,5 mm²
and 25 mm² — are one article to it. Passed through `mark_fractions` first they are two under any of these keys, and what has no fraction is keyed as before."""

from __future__ import annotations

from random import Random
import re
import time

import pytest

from app.modules.references.technology import _article_key as card_key, _decimal_article as card_key_of_any_sign
from app.modules.warehouse.upd_lines import snap_key
from app.modules.warehouse.word_search import article_key as stock_key
from app.shared.article_key import BOUNDARY_MARK, COMMA_MARK, DOT_MARK, article_key as molex_key, differs_by_fraction, mark_fractions
from app.shared.article_match import compact
from app.workflows.article_key import code_key
from app.workflows.warehouse_article import _article_key as lot_key
from tests.references.one_wire_norms import terminals

KEYS = {"склад": stock_key, "УПД": snap_key, "закупки": code_key, "артикул партии": lot_key, "«возможно есть»": compact}
ARTICLES = sorted({article for row in terminals() for article in (row.article, row.article_bag) if article})
FRACTION = re.compile(r"(?<![\d.,])\d{1,2}[.,]\d{1,3}(?![\d.,])")  # one sign, plain to see
DIGITS = re.compile(r"(?<![\d.,])\d{2,5}(?![\d.,])")


def _moved(article: str) -> set[str]:
    """The article with one fraction sign more, less or elsewhere, and with a fraction run into the next number: each of them is another article."""
    changed = set()
    for found in FRACTION.finditer(article):
        before, digits, after = article[:found.start()], re.sub(r"[.,]", "", found[0]), article[found.end():]
        changed |= {f"{before}{digits}{after}", *(f"{before}{digits[:at]}.{digits[at:]}{after}" for at in (1, 2) if 1 <= len(digits) - at <= 3 and digits[:at] != found[0][:at + 1].rstrip(".,"))}
        if (run := re.match(r"[ ()/_-]+(\d{1,2})(?!\d)", after)) and len(found[0].split(max(".,", key=found[0].count))[1] + run[1]) <= 3:
            changed.add(f"{before}{found[0]}{run[1]}{after[run.end():]}")
    for found in DIGITS.finditer(article):
        digits = found[0]
        changed |= {f"{article[:found.start()]}{digits[:at]}{sign}{digits[at:]}{article[found.end():]}" for sign in ".," for at in (1, 2) if 1 <= len(digits) - at <= 3}
    return changed - {article}


def _random_articles(count: int) -> list[str]:
    rnd = Random(2412)
    piece = lambda: rnd.choice((str(rnd.randint(1, 99)), str(rnd.randint(1, 99)), f"{rnd.randint(0, 25)}{rnd.choice('.,')}{rnd.randint(1, 99)}", str(rnd.randint(100, 99999)), f"{rnd.randint(1, 9):03d}",  # noqa: E731
                                rnd.choice(("НВИ", "P", "SYM", "ТУТ", "O", "О", "I", "l", "x", "(н)", "A", "ЖЩ"))))
    return ["".join(piece() + rnd.choice(("-", " ", "/", "_", "", ".", " - ", "(", ")", "+", "")) for _ in range(rnd.randint(2, 6))) for _ in range(count)]


@pytest.mark.parametrize("name", KEYS)
def test_a_fraction_sign_more_less_or_elsewhere_is_another_article_under_every_key(name):
    """Without the marks each of these keys takes most of such pairs for one article."""
    key, pairs, one = KEYS[name], 0, 0
    for article in (*ARTICLES, *_random_articles(4000)):
        for other in _moved(article):
            pairs += 1
            one += key(article) == key(other)
            assert key(mark_fractions(article)) != key(mark_fractions(other)), (article, other)
            assert key(mark_fractions(article, one_sign=True)) != key(mark_fractions(other, one_sign=True)) or re.sub(",", ".", article) == re.sub(",", ".", other), (article, other)
    assert pairs > 15_000 and one > pairs / 3, (pairs, one)


@pytest.mark.parametrize("name", KEYS)
def test_what_has_no_fraction_and_another_spelling_of_one_are_keyed_as_before(name):
    key = KEYS[name]
    for article in ("43030-0001", "Molex 16-02-0086", "45.7373.8006", "СЦНК.685169.002-02", "1-962842-1", "XHP-4", "ПМ 10-6", "SHR-02V-S-B", "0430250600", "43030.0001", "UL1007", "контакт (Male), 22-26AWG", "лента ПЭТ , 12", ""):
        assert mark_fractions(article) == article and key(mark_fractions(article)) == key(article)
    assert key(mark_fractions(" НВИ   25 -\t4")) == key(" НВИ   25 -\t4") == key("НВИ 25-4")
    for spellings in (("НВИ 2.5-4", "нви2.5 - 4", "НВИ 2. 5-4", "НВИ_2 . 5/4"), ("РПИ-М 1,5-6,3", "РПИ М 1,5 6,3", "рпи-м 1 , 5/6, 3"), ("ТУТ 3,0/1,5", "тут 3,0 1,5"), ("FDFD1.25-187-8", "FDFD 1.25-1878")):
        assert len({key(mark_fractions(spelling)) for spelling in spellings}) == 1, spellings
    # A dot and a comma are apart as written; `one_sign` — for a side that takes a comma for a dot — makes them one.
    for comma, dot in (("НВИ 2,5-4", "НВИ 2.5-4"), ("НВИ ,5-4", "НВИ .5-4")):
        assert key(mark_fractions(comma)) != key(mark_fractions(dot)) and key(mark_fractions(comma, one_sign=True)) == key(mark_fractions(dot, one_sign=True)) == key(mark_fractions(dot))
    # So is the comma that only divides digits — and there it is no hyphen: with the sign dropped «100,5» would be «1005», another part.
    for commas, dots, hyphens in (("45,7373,8006", "45.7373.8006", "45-7373-8006"), ("СЦНК.685169,002-02", "СЦНК.685169.002-02", "СЦНК-685169-002-02"), ("X 100,5", "X 100.5", "X 1005"), ("X 12.10,2026", "X 12.10.2026", "X 12.10-2026")):
        assert key(mark_fractions(commas, one_sign=True)) == key(mark_fractions(dots, one_sign=True)) != key(mark_fractions(hyphens, one_sign=True))
        assert key(mark_fractions(hyphens)) == key(mark_fractions(dots))  # as written a dot between groups of digits is a hyphen


def test_the_pairs_a_production_copy_has_are_told_apart():
    """The reference pairs that collide today only because the dot is dropped (24.12.2026)."""
    for one, other in (("НШВ 1.0", "НШВ 10"), ("НШВ 2.5", "НШВ 25"), ("ПМ 2.5", "ПМ 25"), ("ПуГВ 1,0", "ПуГВ 10"), ("ТУТ 3,0/1,5", "ТУТ 30/15"), ("НВИ 2.5-4", "НВИ 25-4"), ("X 4-.5", "X 4.5"), ("НВИ .5-4", "НВИ 5-4"), ("НВИ ,5-4", "НВИ 5-4")):
        for key in (*KEYS.values(), card_key, card_key_of_any_sign):
            assert key(mark_fractions(one)) != key(mark_fractions(other)), (one, other)


def test_the_marks_are_letters_that_no_key_folds_and_no_article_has():
    for mark in (DOT_MARK, COMMA_MARK, BOUNDARY_MARK):
        assert mark.isalpha() and all(key(f"1{mark}2").casefold() == f"1{mark}2" for key in KEYS.values())
        assert not any(mark in article.casefold() for article in ARTICLES)
    assert molex_key(mark_fractions("43030-0001"), catalog_molex=True) == "430300001"  # the numeric articles of Molex have no fraction
    assert mark_fractions(None) == mark_fractions("  ") == "" and mark_fractions("  НВИ   25-4 ") == "НВИ 25-4"
    # What stands between two numbers stays beside the mark: a key that keeps «;» or «+» still sees it.
    assert mark_fractions("НВИ 2.5-4; 6,3+1") == f"НВИ 2{DOT_MARK}5-{BOUNDARY_MARK}4; {BOUNDARY_MARK}6{COMMA_MARK}3+{BOUNDARY_MARK}1"


@pytest.mark.parametrize(("article", "text", "differs"), [
    ("НВИ 25-4", "Наконечник НВИ 2.5-4 КВТ", True), ("НВИ 25-4", "Наконечник НВИ 2,5-4", True), ("НВИ 2.5-4", "Наконечник НВИ 25-4", True), ("ПуГВ 10", "Провод ПуГВ 1,0 красный", True),
    ("НВИ 2.5-4", "Наконечник НВИ 2,5-4 100 шт", False), ("ГС 2,5", "Гильза ГС 2.5 100 шт", False), ("НВИ 25-4", "Наконечник НВИ 25-4, провод 2,5 мм", False),
    ("43030-0001", "Контакт 430300001 под провод 2,5 мм", False), ("43030-0001", "Контакт 43030-0001 2,5 мм", False), ("XHP-4", "JST XHP-4", False),
    ("НВ4 0,2", "Провод НВ40,2 красный", False), ("22-26AWG", "контакт (Male), 22-26AWG", False), ("НВИ 254", "Наконечник НВИ 25. 4 шт", True),
    ("НВИ 2,5-4", "Наконечник НВИ 2,54", False), ("ПуГВ 1", "Провод ПуГВ 1,5", False), ("ПуГВ 1", "Провод ПуГВ 10", False),  # where a number ends is not told
    ("НВИ 25-4", "Наконечник НКИ 2.5-4", False), ("", "НВИ 2.5-4", False), (None, None, False),  # not in the text at all: that is no difference by a fraction
])
def test_an_article_inside_a_text_differs_from_it_by_a_fraction_only(article, text, differs):
    assert differs_by_fraction(article, text) is differs


def test_a_text_of_any_length_is_marked_at_once():
    for text in ("1" * 20_000, "1." * 20_000, "1-" * 20_000, "2.5-" * 20_000, "1" + "-" * 20_000 + "x", " " * 20_000 + ".5", "2.5" + " " * 20_000 + "4", ". " * 20_000):
        started = time.perf_counter()
        mark_fractions(text)
        mark_fractions(text, one_sign=True)
        differs_by_fraction("25-4", text)
        assert time.perf_counter() - started < 3, text[:10]
