"""How a card or a load may write the article of a terminal, and whether its row is still found (#1673, coordinator 24.12.2026): every REEL and BAG article of the
repository's mirror in nineteen spellings — and, for the second look by any decimal sign, with its other sign in the same nineteen. Main found the row by the letters
and digits alone, then by the numbers of the article; now a fraction must stay one. Where the answer is another one than main's (a93a3ae61, with #1622) is listed line
by line, and nothing else changes. Written so (after a change of the key — read the difference first):

    cd backend && PYTHONPATH=. python -X utf8 -m tests.references.test_article_spellings"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import replace
from pathlib import Path
import re

import pytest

from app.modules.references.technology import SeveralTerminals, find_terminal_records, matching_terminal_records, resolve_terminal, wire_section
from tests.references.one_wire_norms import other_sign, terminals

FIXTURES = Path(__file__).parent / "fixtures"
LOST, OTHER = FIXTURES / "article_spellings_lost.tsv", FIXTURES / "article_spellings_other_sign.tsv"
SIGN = r"(?<=\d)[.,](?=\d)"
FRACTION = re.compile(r"(?<!\d)\d{1,2}[.,]\d{1,3}(?!\d)")
SPELLINGS = {
    "as written": lambda article: article, "lower case": str.lower, "no spaces": lambda article: re.sub(r"\s", "", article), "spaces for hyphens": lambda article: article.replace("-", " "),
    "underscores": lambda article: re.sub(r"[\s-]", "_", article), "no hyphens": lambda article: article.replace("-", ""), "no brackets": lambda article: re.sub(r"[()]", "", article),
    "spaced hyphens": lambda article: article.replace("-", " - "), "slash for hyphen": lambda article: article.replace("-", "/"), "no separators": lambda article: re.sub(r"[\s/()_-]", "", article),
    "a space after the sign": lambda article: re.sub(SIGN, lambda sign: sign[0] + " ", article), "a space before the sign": lambda article: re.sub(SIGN, lambda sign: " " + sign[0], article),
    "the sign dropped": lambda article: re.sub(SIGN, "", article), "a hyphen for the sign": lambda article: re.sub(SIGN, "-", article), "the other sign": lambda article: other_sign(article) or article,
    "Molex hyphen": lambda article: re.sub(r"^(\d{5})(\d{4})$", r"\1-\2", article),
    "with the maker": lambda article: f"КВТ {article}", "the maker, no hyphens": lambda article: "Molex " + article.replace("-", ""), "JST's reel mark": lambda article: f"{article}(N)",
}


def _main_key(text: str) -> str:
    return re.sub(r"[\s./()_-]", "", text.casefold())


def _main_sign_key(text: str) -> str:
    """`_decimal_article` of main: the sign between any two digits stays, comma and dot alike, and so does every boundary between two numbers."""
    return _main_key(re.sub(r"(?<=\d)[\s./()_-]+(?=\d)", "|", re.sub(r"(?<=\d)[.,](?=\d)", "·", text)))


def _main_lookup(rows, any_sign: bool = False):
    """The lookup of main (a93a3ae61) over these rows: exact, by the key — the letters and digits, and a comma —, without JST's reel mark, without the maker's word;
    `any_sign` — nothing found so, once more by the numbers, where rows of several articles are none."""
    exact, first, second = defaultdict(list), defaultdict(list), defaultdict(list)
    for row in rows:
        for index, spell in ((exact, lambda text: text.casefold().strip()), (first, _main_key), (second, _main_sign_key)):
            for value in {spell(article) for article in (row.article, row.article_bag) if article}:
                index[value].append(row)

    def by(key, index, asked: str) -> tuple:
        spelled = (asked, re.sub(r"\(\s*n\s*\)\s*$", "", asked, flags=re.IGNORECASE), " ".join(asked.split()[1:]))
        if words := re.fullmatch(r"jst\s+(.*?)\(\s*n\s*\)\s*", asked.strip(), re.IGNORECASE):  # JST's mark after its name — that one contact only
            spelled += (words[1],) if key(words[1]) == key("SYM-001T-P0.6") else ()
        return next((tuple(index[found]) for found in map(key, spelled) if len(found) >= 3 and found in index), ())

    def lookup(asked: str) -> tuple:
        if asked.casefold().strip() in exact:
            return tuple(exact[asked.casefold().strip()])
        found = by(_main_key, first, asked)
        if found or not any_sign:
            return found
        found = by(_main_sign_key, second, asked)
        return found if len({row.article.casefold().strip() for row in found}) == 1 else ()
    return lookup


def _articles(rows) -> list[str]:
    return list(dict.fromkeys(value for row in rows for value in (row.article, row.article_bag) if value))


def _answers(any_sign: bool = False, spelled=lambda article: article) -> tuple[Counter, list[tuple[str, str, str]], list[tuple[str, str, str]]]:
    """(spelling → how many were asked), the (spelling, asked, article) main found and we do not, the ones only we find — always the article's own row."""
    rows, asks, lost, gained = terminals(), Counter(), [], []
    on_main = _main_lookup(rows, any_sign)
    for name, spell in SPELLINGS.items():
        for article in _articles(rows):
            if not (written := spelled(article)):
                continue
            asked = spell(written)
            if asked == written and name != "as written":
                continue
            asks[name] += 1
            found, was = matching_terminal_records(rows, asked, any_sign=any_sign), on_main(asked)
            assert found in (was, ()) or not was and found == matching_terminal_records(rows, article), (name, asked, article)  # never another row
            if found != was:
                (gained if found else lost).append((name, asked, article))
    return asks, lost, gained


def _lines(answers) -> list[str]:
    return ["\t".join((kind, *line)) for kind, found in zip(("не находит", "находит"), answers[1:]) for line in found]


def test_only_a_broken_fraction_loses_the_row_it_had():
    asks, lost, gained = _answers()
    assert sum(asks.values()) == 5737 and len(SPELLINGS) == 19 and gained == []
    assert ["\t".join(line) for line in lost] == LOST.read_text(encoding="utf-8").splitlines()
    # What the list is made of: the sign of a fraction is gone, or the fraction runs into the next number.
    assert Counter(name for name, _asked, _article in lost) == {"the sign dropped": 119, "a hyphen for the sign": 119, "no separators": 79, "no hyphens": 59, "the maker, no hyphens": 59}
    assert all(FRACTION.search(article) for _name, _asked, article in lost)


def test_the_look_by_any_sign_finds_what_main_finds_but_for_the_same_broken_fractions():
    """One wire in one contact: the second look of #1622. Asked with the article's own sign it loses exactly the lines above. Asked with the other one it loses
    the questions whose sign is gone (a line each, the same texts) and finds 17 that main did not: a dot with a space beside it, a boundary far from the fraction."""
    assert _answers(any_sign=True) == _answers()  # nothing found that main does not find either
    asks, lost, gained = answers = _answers(any_sign=True, spelled=other_sign)
    assert _lines(answers) == OTHER.read_text(encoding="utf-8").splitlines()
    assert (asks["as written"], sum(asks.values())) == (132, 2177)
    assert Counter(name for name, _asked, _article in lost) == {"the sign dropped": 119, "a hyphen for the sign": 119}
    assert all(FRACTION.search(article) for _name, _asked, article in lost) and {asked for _name, asked, _article in lost} <= {asked for _name, asked, _article in _answers()[1]}
    assert Counter(name for name, _asked, _article in gained) == {"a space after the sign": 8, "a space before the sign": 8, "no brackets": 1}


HYPHEN, PLAIN = (replace(terminals()[0], article=article, article_bag="", awg_from="22", awg_to="18", crimp_height=height, pull_force_min="") for article, height in (("43030-0001", "0,90"), ("430300001", "1,10")))
CARDS = ("Molex 43030-0001", "Molex 430300001", "43030 0001", "43030-0001(N)")  # what issued cards write


@pytest.mark.parametrize("any_sign", [False, True])
def test_an_archived_duplicate_gives_way_to_the_live_row_of_another_spelling(any_sign):
    """«43030-0001» went to the archive as a duplicate of «430300001»: a card that writes neither of them letter for letter takes the live one — main took whichever
    came first, #1673 took none at first. Two live ones are still nobody's; two archived ones resolve as on main."""
    shelved = replace(HYPHEN, archived=True)
    for rows in ((shelved, PLAIN), (PLAIN, shelved)):
        for asked in CARDS:
            assert find_terminal_records(rows, asked, any_sign=any_sign) == (PLAIN,)
            assert resolve_terminal(rows, asked, (wire_section("UL1007 20 AWG"),), any_sign=any_sign).crimp_height == "1,10"
        assert find_terminal_records(rows, "43030-0001", any_sign=any_sign) == (shelved,)  # its own article, letter for letter: as on main
    for asked in CARDS:
        with pytest.raises(SeveralTerminals) as several:
            find_terminal_records((HYPHEN, PLAIN), asked, any_sign=any_sign)
        assert several.value.articles == ("43030-0001", "430300001")
        both = (shelved, replace(PLAIN, archived=True))
        assert find_terminal_records(both, asked, any_sign=any_sign) == both == tuple(replace(row, archived=True) for row in _main_lookup((HYPHEN, PLAIN), any_sign)(asked))
    third = replace(PLAIN, article="4303 00001")
    with pytest.raises(SeveralTerminals) as several:  # two live ones beside an archived one: only they are named
        find_terminal_records((shelved, PLAIN, third), "Molex 43030-0001", any_sign=any_sign)
    assert several.value.articles == ("4303 00001", "430300001")


def test_archived_rows_alone_are_no_answer_of_the_second_look():
    """Two archived rows under one key by the other sign: main gave none of them to «НВИ 2,5-4»; with one live row it is that one."""
    dot, slash = (replace(PLAIN, article=article, archived=True) for article in ("НВИ 2.5-4", "НВИ 2.5/4"))
    assert matching_terminal_records((dot, slash), "НВИ 2,5-4", any_sign=True) == _main_lookup((dot, slash), True)("НВИ 2,5-4") == ()
    live = replace(slash, archived=False)
    assert matching_terminal_records((dot, live), "НВИ 2,5-4", any_sign=True) == (live,)
    assert matching_terminal_records((dot,), "НВИ 2,5-4", any_sign=True) == (dot,)  # an archived terminal still resolves what names it


@pytest.mark.parametrize("any_sign", [False, True])
def test_an_exact_article_of_an_archived_row_and_of_a_live_one_is_the_live_ones(any_sign):
    """The duplicate is in the archive, its article is the BAG one of the row that stays, or its REEL one (coordinator 24.12.2026): letter for letter it is the live row
    too, whichever the base lists first — main gave both, and the norm of the first. What only an archived row has is found as before."""
    shelved = replace(HYPHEN, archived=True)
    for live in (replace(PLAIN, article="REEL-1", article_bag="43030-0001"), replace(PLAIN, article="43030-0001")):
        for rows in ((shelved, live), (live, shelved)):
            for asked in ("43030-0001", " 43030-0001 ", *CARDS):
                assert find_terminal_records(rows, asked, any_sign=any_sign) == ((live,) if asked.strip() == "43030-0001" or live.article == "REEL-1" else rows)
                if asked.strip() == "43030-0001":
                    assert resolve_terminal(rows, asked, (wire_section("UL1007 20 AWG"),), any_sign=any_sign).crimp_height == "1,10"
    own = replace(shelved, article_bag="43030-0002")
    for rows in ((own, PLAIN), (PLAIN, own)):  # its other article nobody else has
        assert find_terminal_records(rows, "43030-0002", any_sign=any_sign) == (own,)
    both = (shelved, replace(PLAIN, article="43030-0001", archived=True))
    assert find_terminal_records(both, "43030-0001", any_sign=any_sign) == both == _main_lookup(both, any_sign)("43030-0001")


@pytest.mark.parametrize("any_sign", [False, True])
def test_a_bag_article_of_two_contacts_written_letter_for_letter_is_taken_as_on_main(any_sign):
    """One BAG article in the rows of two REEL ones: both rows, and the norm of the first one that fits the wire — as on main. By the key it is nobody's."""
    one, two = replace(HYPHEN, article="REEL-1", article_bag="BAG-7"), replace(PLAIN, article="REEL-2", article_bag="BAG-7")
    for rows in ((one, two), (two, one)):
        assert find_terminal_records(rows, "BAG-7", any_sign=any_sign) == find_terminal_records(rows, " bag-7", any_sign=any_sign) == rows == _main_lookup(rows, any_sign)("BAG-7")
        resolved = resolve_terminal(rows, "BAG-7", (wire_section("UL1007 20 AWG"),), any_sign=any_sign)
        assert (resolved.crimp_height, resolved.rivals) == (rows[0].crimp_height, ())
        with pytest.raises(SeveralTerminals):
            find_terminal_records(rows, "bag 7", any_sign=any_sign)


if __name__ == "__main__":
    LOST.write_text("".join("\t".join(line) + "\n" for line in _answers()[1]), encoding="utf-8", newline="\n")
    OTHER.write_text("".join(line + "\n" for line in _lines(_answers(any_sign=True, spelled=other_sign))), encoding="utf-8", newline="\n")
