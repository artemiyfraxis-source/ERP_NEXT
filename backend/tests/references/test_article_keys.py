"""One key of a contact or a lug on both sides: the generator finds the row of the terminal reference by the same key as
the server's norm lookup, or it offers to add a lug the base already has. The spellings are shared —
frontend/src/__fixtures__/articleKeys.json (the image build of the site sees only frontend/), the frontend half is
frontend/src/articleKey.test.ts."""

import json
from pathlib import Path

import pytest

from app.modules.references import technology

GROUPS = json.loads((Path(__file__).resolve().parents[3] / "frontend" / "src" / "__fixtures__" / "articleKeys.json")
                    .read_text(encoding="utf-8"))["groups"]
terminal_key = getattr(technology, "terminal_key", None)


@pytest.mark.skipif(terminal_key is None, reason="`terminal_key` comes with #1622: whoever merges second drops this skip")
@pytest.mark.parametrize("group", GROUPS, ids=[group["key"] or "(empty)" for group in GROUPS])
def test_the_server_knows_an_article_by_the_key_the_generator_uses(group):
    assert [terminal_key(spelling) for spelling in group["spellings"]] == [group["key"]] * len(group["spellings"])


def test_every_group_is_an_article_of_its_own():
    keys = [group["key"] for group in GROUPS]
    assert len(set(keys)) == len(keys)
