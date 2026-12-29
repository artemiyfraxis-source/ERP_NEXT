"""One key of a terminal article for the server and the generator: the answers the generator is checked by are the server's own (`terminal_key_cases`)."""

import json

from tests.references.terminal_key_cases import ARTICLES, FIXTURE, made, text


def test_the_keys_the_generator_is_checked_by_are_the_servers_own():
    """The articles are those of the file: a new mirror of БД.ТЕР does not touch it."""
    kept = FIXTURE.read_text(encoding="utf-8")
    answers = json.loads(kept)
    articles = [article for article, *_keys in answers["keys"]]
    assert set(ARTICLES) <= set(articles) and len(articles) > 1500
    assert kept == text(made(articles, answers["mirror"])), "python -m tests.references.terminal_key_cases — и то же правило в frontend/src/terminalKey.ts"


def test_the_examples_tell_what_they_are_for():
    answers = made(ARTICLES, [])
    keys, signs = ({row[0]: row[at] for row in answers["keys"]} for at in (1, 2))
    assert keys["SСZH–003T-P0.5"] == keys["SCZH-003T-P0.5"] != keys["SCZH-003T-P05"]
    assert len({keys[article] for article in ("НВИ 2.5-4", "НВИ 2,5-4", "НВИ 25-4", "НВИ 2.54")}) == 4 and keys["НВИ 2.5-4"] == keys["НВИ 2.5–4"]
    assert keys["ТМ"] == "тм" and keys["НКИ 1.5-4 M4"] != keys["НКИ 1.5-4 М4"]  # one Latin letter in the article folds the others
    assert signs["НВИ 2,5-4"] == signs["НВИ 2.5-4"] not in (signs["НВИ 25-4"], signs["НВИ 2.54"]) and signs["X1, 2"] != signs["X1.2"]
    assert sum(taken is None for _asked, _rows, taken in answers["lookups"]) >= 5
