"""PRJ-26: заказчик из ленты партнёра в прямых кавычках заводится в «ёлочках» (только новые записи)."""

from __future__ import annotations

import pytest

from app.workflows import partner_projects as pp
from tests.workflows.test_partner_projects import (  # noqa: F401 — the `sessions` fixture
    NOW, _feed, _kb, _project, _reconcile, _row, _state, sessions,
)


@pytest.mark.parametrize("raw, expected", [
    ('ООО "ЭЛЕСТИМ-КАРДИО"', "ООО «ЭЛЕСТИМ-КАРДИО»"),
    ('АО "Альфа" и "Бета"', "АО «Альфа» и «Бета»"),
    ("АО «Новый»", "АО «Новый»"),
    ('ООО "Без пары', 'ООО "Без пары'),
    ("", ""),
])
def test_straight_quote_pairs_become_guillemets(raw, expected):
    assert pp.guillemets(raw) == expected


def test_a_created_project_takes_the_customer_in_guillemets(sessions):
    feed = _feed()
    feed["projects"].append(_project("801К.1", "q1", [_kb("КБ1", _row("P", 2))], customer='ООО "ЭЛЕСТИМ-КАРДИО"'))
    _reconcile(sessions, feed, pp.Mode.FULL, now=NOW)
    kitsets, _links, _state_row = _state(sessions)
    assert kitsets["801К.1"].customer == "ООО «ЭЛЕСТИМ-КАРДИО»"
