"""How a card or a load may write the article of a terminal, and whether its row is still found (#1673, coordinator 24.12.2026): every REEL and BAG article of the
repository's mirror in nineteen spellings. Main found the row by the letters and digits alone; now a fraction must stay one — those that lose their row by it are
listed one by one in `fixtures/article_spellings_lost.tsv`, and nothing else changes. Written so (after a change of the key — read the difference first):

    cd backend && PYTHONPATH=. python -X utf8 -m tests.references.test_article_spellings"""

from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path
import re

from app.modules.references.technology import matching_terminal_records
from tests.references.one_wire_norms import other_sign, terminals

LOST = Path(__file__).parent / "fixtures" / "article_spellings_lost.tsv"
SIGN = r"(?<=\d)[.,](?=\d)"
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


def _main_lookup(rows):
    """The lookup of main (a93a3ae61) over these rows: exact, by the letters and digits — and a comma —, without JST's reel mark, without the maker's word."""
    exact, keyed = defaultdict(list), defaultdict(list)
    for row in rows:
        for index, spell in ((exact, lambda text: text.casefold().strip()), (keyed, _main_key)):
            for value in {spell(article) for article in (row.article, row.article_bag) if article}:
                index[value].append(row)

    def lookup(asked: str) -> tuple:
        if asked.casefold().strip() in exact:
            return tuple(exact[asked.casefold().strip()])
        without_maker = " ".join(asked.split()[1:])
        return next((tuple(keyed[key]) for key in map(_main_key, (asked, re.sub(r"\(\s*n\s*\)\s*$", "", asked, flags=re.IGNORECASE), without_maker)) if len(key) >= 3 and key in keyed), ())
    return lookup


def _answers() -> tuple[Counter, list[tuple[str, str, str]]]:
    """(spelling → how many were asked), the (spelling, asked, article) main found and we do not."""
    rows, asks, lost = terminals(), Counter(), []
    on_main = _main_lookup(rows)
    for name, spell in SPELLINGS.items():
        for article in dict.fromkeys(value for row in rows for value in (row.article, row.article_bag) if value):
            asked = spell(article)
            if asked == article and name != "as written":
                continue
            asks[name] += 1
            found, was = matching_terminal_records(rows, asked), on_main(asked)
            assert found in (was, ()), (name, asked, article)  # never a row main did not find
            if was and not found:
                lost.append((name, asked, article))
    return asks, lost


def test_only_a_broken_fraction_loses_the_row_it_had():
    asks, lost = _answers()
    assert sum(asks.values()) == 5737 and len(SPELLINGS) == 19
    assert ["\t".join(line) for line in lost] == LOST.read_text(encoding="utf-8").splitlines()
    # What the list is made of: the sign of a fraction is gone, or the fraction runs into the next number.
    assert Counter(name for name, _asked, _article in lost) == {"the sign dropped": 119, "a hyphen for the sign": 119, "no separators": 79, "no hyphens": 59, "the maker, no hyphens": 59, "no brackets": 1}
    assert all(re.search(r"(?<!\d)\d{1,2}[.,]\d{1,3}(?!\d)", article) for _name, _asked, article in lost)


if __name__ == "__main__":
    LOST.write_text("".join("\t".join(line) + "\n" for line in _answers()[1]), encoding="utf-8", newline="\n")
