"""`sql_canonical` is `canonical_key` in SQL — the same answer for the same text, on SQLite here and on PostgreSQL in
tests/references/test_delete_postgres.py (locale C: no `lower()`)."""

import pytest
from sqlalchemy import create_engine, literal, select

from app.shared.text_key import article_values, canonical_key, key_parts, sql_canonical

SAMPLES = [
    "RG-316/U", "rg 316", "МгТФ 0,12", "МГТФ-0,12", "мгтф\u20130,12", "Ёлка", "ЁЖ-1", "ҐЄІЇ ґєії", "430300001", "43030-0001",
    "A\tB\nC", "  X  ", "AUD\u2212H\u20111", "A\u00a0B", "\u0410-1", "A-1", "ШВВП 2×0,5", "5034290000", "",
]


@pytest.mark.parametrize("text", SAMPLES)
def test_sql_canonical_is_canonical_key_on_sqlite(text):
    engine = create_engine("sqlite+pysqlite:///:memory:")
    with engine.connect() as connection:
        assert connection.execute(select(sql_canonical(literal(text), "sqlite"))).scalar() == canonical_key(text)


def test_look_alikes_and_lists():
    assert canonical_key("\u0410-1") != canonical_key("A-1")  # Cyrillic «А» is not Latin «A»
    assert key_parts("AUD-1; AUD-2 / aud 3, AUD-4") >= {"aud1", "aud2", "aud3", "aud4"}
    assert article_values({"a": [{"article": "X-1", "qty": 2}, {"Артикул контакта": "Y 2"}], "name": "Z"}) == ["X-1", "Y 2"]
