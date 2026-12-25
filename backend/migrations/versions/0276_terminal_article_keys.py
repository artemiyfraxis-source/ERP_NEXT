"""«Одна деталь — одна действующая строка» в «Терминалах» и «Наконечниках» — правило самой базы (координатор 24.12.2026).

Карта, которая пишет артикул не буква в букву, находит строку по ключу. Две действующие строки под одним ключом («43030-0001» и
«430300001», «НВИ 2.5-4» и «НВИ 2,5-4») — это «нет нормы»: чью взять, сказать некому. Раньше вторую строку не пускала только загрузка.

Новая таблица `terminal_article_keys` (record_id → `reference_records` ON DELETE CASCADE, key, live):
- key — ключи артикула REEL и артикула BAG каждой строки обеих таблиц (`technology.part_keys`): как написан и по числам, с любым
  знаком дроби; коротких (меньше трёх знаков) нет, длинный — своим отпечатком. CHECK длины 3–200;
- live — строка не в архиве (`reference_entries`, kind = 'record_archive');
- уникальный индекс `ux_terminal_article_keys_live` по key там, где live. Архивных строк под одним ключом может быть сколько угодно.
Своя таблица, а не колонка: ни одна из двух таблиц не видит другую, архив — не колонка строки, артикулы лежат в JSON `fields`.

Ключ считает Python, поэтому здесь его замороженная копия (`_part_keys`); приложение не импортируется. Правило в приложении поменяли —
тест `tests/migrations/test_0276_terminal_article_keys.py` падает: нужна новая миграция, которая заполнит таблицу заново.

Проверка до записи: две действующие строки под одним ключом — миграция останавливается и называет их вместе с таблицей каждой, ничего не
изменив. Выбирать между ними она не может: технолог переносит одну в архив и повторяет обновление. Печатает сверку: строк в каждой таблице,
без артикула, ключей действующих и архивных, и сколько архивных строк стоит рядом с действующей под одним ключом: карта из такой пары берёт
действующую (#1673).

DESTRUCTIVE = False: таблица добавляется, строки справочников не меняются. Откат удаляет таблицу.
"""

from __future__ import annotations

from collections import defaultdict
from hashlib import sha256
import re
from uuid import UUID

from alembic import op
import sqlalchemy as sa

revision = "0276_terminal_article_keys"
down_revision = "0273_evidence_rows_immutable"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

TABLE = "terminal_article_keys"
SOURCES = {"terminal_records": "Терминалы", "lug_records": "Наконечники"}
SHOWN = 10

# --- A frozen copy of `app.shared.article_key.mark_fractions` and `technology.part_keys` at this revision ---
_DOT, _COMMA, _EDGE = "щжщ", "щжжщ", "жщж"
_SIGN = re.compile(r"(?:(?<!\d)(\d{1,2})\s?([.,])\s?|(?<![\w.,])(?<!\d\s)(\.\s?|,))(?=\d{1,3}(?!\d))")
_MARKED = rf"(?:{_DOT}|{_COMMA})\d+"
_NUMBER = rf"(?:\d+(?:{_MARKED})+|ж{_MARKED}|\d+)"
_NEIGHBOURS = re.compile(rf"(?<!\d)(?<!{_DOT})(?<!{_COMMA})({_NUMBER})([\W_]+)(?=({_NUMBER}))")


def _marked(text: str, one_sign: bool) -> str:
    said = _SIGN.sub(lambda sign: (sign[1] or "ж") + (_DOT if one_sign or "." in (sign[2] or sign[3]) else _COMMA), re.sub(r"\s+", " ", text.strip()))
    if one_sign:
        said = re.sub(r"(?<=\d)[.,](?=\d)", _DOT, said)
    said = _NEIGHBOURS.sub(lambda pair: pair[0] if pair[1].isdigit() and pair[3].isdigit() else pair[0] + _EDGE, said)
    return re.sub(r"[\s./()_-]", "", said.casefold())


def _part_keys(article: str) -> set[str]:
    return {key if len(key) <= 200 else f"{key[:135]}#{sha256(key.encode('utf-8')).hexdigest()}"
            for key in (_marked(article, False), _marked(article, True)) if len(key) >= 3}


# The BAG article of a row stored before the contact card had keys of its own stands in its sheet column only
# (`technology.terminal_card_fields`): the known headers first, then any with «(bag)».
_BAG_HEADERS = ("артикул контакта (bag)", "артикул (bag)", "артикул bag", "bag")


def _articles(fields: dict) -> list[str]:
    """[the REEL article, the BAG article] of a row, as the application reads them; empty ones left out."""
    bag = fields.get("terArticleBag")
    if not bag:
        headers = {re.sub(r"\s+", " ", str(name or "").lower()).strip(): name for name in fields if name != "terArticleBag"}
        column = next((headers[name] for name in _BAG_HEADERS if name in headers), next((name for key, name in headers.items() if re.search(r"\(bag\)", key)), None))
        bag = fields[column] if column is not None else ""
    return [article for value in (fields.get("terArticle"), bag) if (article := str(value or "").strip())]


def _table(name: str, *columns: sa.Column) -> sa.TableClause:
    return sa.table(name, *(sa.column(column.name, column.type) for column in columns))


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":  # nobody adds or archives a terminal between the reading and the index
        bind.exec_driver_sql("LOCK TABLE terminal_records, lug_records, reference_entries IN SHARE ROW EXCLUSIVE MODE")
    entries = _table("reference_entries", sa.Column("kind", sa.String), sa.Column("normalized_key", sa.String))
    archived = {UUID(key) for key in bind.scalars(sa.select(entries.c.normalized_key).where(entries.c.kind == "record_archive"))}
    rows: list[dict] = []
    owners: dict[str, dict[UUID, tuple[str, str]]] = defaultdict(dict)  # key → the live rows that have it: the article and the table of each
    for name, title in SOURCES.items():
        source = _table(name, sa.Column("id", sa.Uuid(as_uuid=True)), sa.Column("fields", sa.JSON))
        records = bind.execute(sa.select(source.c.id, source.c.fields).order_by(source.c.id)).all()
        without = 0
        for record in records:
            live, articles = record.id not in archived, _articles(record.fields or {})
            keys = {key: article for article in reversed(articles) for key in _part_keys(article)}
            without += not keys
            rows += [{"record_id": record.id, "key": key, "live": live} for key in sorted(keys)]
            if live:
                for key, article in keys.items():
                    owners[key][record.id] = article, title
        print(f"0276: {name}: строк {len(records)}, без артикула {without}")
    twins = sorted({tuple(sorted(named.values())) for named in owners.values() if len(named) > 1})
    if twins:
        shown = "; ".join(" и ".join(f"«{article}» ({title})" for article, title in named) for named in twins[:SHOWN])
        raise RuntimeError(f"0276: у одной детали несколько действующих строк — {shown}" + (f" и ещё {len(twins) - SHOWN}" if len(twins) > SHOWN else "")
                           + ". Перенесите лишнюю строку в архив («База данных» → «Терминалы» / «Наконечники») и повторите обновление; ничего не изменено")
    op.create_table(
        TABLE,
        sa.Column("record_id", sa.Uuid(as_uuid=True), sa.ForeignKey("reference_records.id", name="fk_terminal_article_keys_record", ondelete="CASCADE"), primary_key=True),
        sa.Column("key", sa.String(200), primary_key=True),
        sa.Column("live", sa.Boolean(), nullable=False),
        sa.CheckConstraint("length(key) BETWEEN 3 AND 200", name="ck_terminal_article_keys_length"),
    )
    target = _table(TABLE, sa.Column("record_id", sa.Uuid(as_uuid=True)), sa.Column("key", sa.String), sa.Column("live", sa.Boolean))
    if rows:
        bind.execute(target.insert(), rows)
    op.create_index("ix_terminal_article_keys_key", TABLE, ["key"])
    op.create_index("ux_terminal_article_keys_live", TABLE, ["key"], unique=True, postgresql_where=sa.text("live"), sqlite_where=sa.text("live"))
    beside = {row["record_id"] for row in rows if not row["live"] and row["key"] in owners}
    print(f"0276: ключей {len(rows)}: действующих {sum(row['live'] for row in rows)}, в архиве {sum(not row['live'] for row in rows)};"
          f" архивных строк рядом с действующей под одним ключом: {len(beside)}")


def downgrade() -> None:
    op.drop_table(TABLE)
