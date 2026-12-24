"""An article on both sides: the generator takes the strip of a contact or a lug from the row of the terminal reference it finds, the
server takes the norms of the crimp. The spellings are shared — frontend/src/__fixtures__/articleKeys.json (the image build of the site
sees only frontend/); the frontend half is frontend/src/articleKey.test.ts.

What is proven here is a base whose only row is the article asked for: there both sides find it. It is NOT one rule for every base. The
server asks first by `_normalized_article`, which drops a point and keeps a comma, and only when that finds nothing by the numbers. So
with a row «НВИ 2,54» in the base it answers «НВИ 2,5-4» with that row, and «НВИ 2.5-4» with a row «НВИ 25-4»; the generator reads the
numbers at once and takes neither."""

import json
from pathlib import Path

import pytest

from app.modules.references.technology import TerminalRecord, _decimal_article, matching_terminal_records

GROUPS = json.loads((Path(__file__).resolve().parents[3] / "frontend" / "src" / "__fixtures__" / "articleKeys.json")
                    .read_text(encoding="utf-8"))["groups"]
KNOWN = [group for group in GROUPS if sum(sign.isalnum() for sign in group["key"]) >= 3]  # a shorter article is only itself


@pytest.mark.parametrize("group", KNOWN, ids=[group["key"] for group in KNOWN])
def test_the_server_finds_a_lone_row_by_every_spelling_the_generator_finds_it_by(group):
    row = TerminalRecord.from_fields({"terArticle": group["spellings"][-1]})
    assert [matching_terminal_records((row,), spelling, any_sign=True) for spelling in group["spellings"]] == [(row,)] * len(group["spellings"])


def test_the_second_pass_of_the_server_reads_the_fractions_of_an_article_by_the_generators_key():
    fractions = [group for group in KNOWN if "·" in group["key"]]
    assert len(fractions) > 5
    assert {spelling: _decimal_article(spelling) for group in fractions for spelling in group["spellings"]} == {
        spelling: group["key"] for group in fractions for spelling in group["spellings"]}


def test_every_group_is_an_article_of_its_own():
    keys = [group["key"] for group in GROUPS]
    assert len(set(keys)) == len(keys)
