"""Один терминал — один ключ, каким бы тире и какими бы буквами его ни написали (REF-W06, 28.12.2026).

«SCZH–003T–P0.5» с длинным тире и «SСZH-003T-P0.5» с русской «С» читаются как «SCZH-003T-P0.5», а ключ 0276 считал их другими деталями: база
пускала вторую строку, а карта с таким написанием не находила первую. Ключ приложения (`technology.part_keys`) теперь сначала приводит
написание (`technology.one_spelling`): дефисы, тире и минус (U+2010–U+2015, U+2212) — это «-»; 12 русских букв, похожих на латинские, — латинские,
если в артикуле есть хоть одна латинская («НВИ» и «ТМ» остаются собой).

Меняются только строки `terminal_article_keys`: таблица заполняется заново по этому правилу. Артикулы в «Терминалах» и «Наконечниках» остаются, как
записаны; таблица, её CHECK и уникальный индекс по ключам действующих строк — прежние. Правило здесь — замороженная копия (`_part_keys`),
приложение не импортируется. Правило в приложении поменяли — тест `tests/migrations/test_0286_terminal_keys_folded.py` падает: нужна новая
миграция, которая заполнит таблицу ещё раз.

Проверка до записи: две действующие строки под одним ключом — миграция останавливается и называет их вместе с таблицей каждой, ничего не
изменив. Выбирать, объединять или убирать в архив она не может: лишнюю строку переносит в архив технолог и повторяет обновление. Подсчёт
заранее — `python -m app.workflows.terminal_key_check` на копии базы.

Так же, до записи, она останавливается, если строк в `terminal_article_keys` стало бы меньше: REEL и BAG одной строки, разные только тире или
буквами, — теперь один ключ, а ключ короче трёх знаков («Q–9» → «q9») не хранится. Иначе убыль нашла бы уже после миграции сверка обновления
(`app.db_integrity compare`), не назвав ни строки. Технолог правит названные артикулы и повторяет обновление.

Печатает сверку: ключей до и после, у скольких строк они другие, сколько архивных строк стоит рядом с действующей под одним ключом.

DESTRUCTIVE = False. Откат заполняет таблицу по правилу 0276. Пару действующих строк он дать может: у «Q–9» и «Q–9/» по новому правилу ключа нет,
и база пускает обе, а по правилу 0276 ключ у них один. Тогда и откат называет их и останавливается до записи.
"""

from __future__ import annotations

from collections import defaultdict
from hashlib import sha256
import re
from uuid import UUID

from alembic import op
import sqlalchemy as sa

revision = "0286_terminal_keys_folded"
down_revision = "0285_partner_questions"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

TABLE = "terminal_article_keys"
SOURCES = {"terminal_records": "Терминалы", "lug_records": "Наконечники"}
SHOWN = 10

# --- A frozen copy of `technology.one_spelling`, `app.shared.article_key.mark_fractions` and `technology.part_keys` at this revision ---
_DASHES = re.compile("[\u2010-\u2015\u2212]")
_LOOKALIKES = str.maketrans("асеорхукмтвнАСЕОРХУКМТВН", "aceopxykmtbhACEOPXYKMTBH")
_DOT, _COMMA, _EDGE = "щжщ", "щжжщ", "жщж"
_SIGN = re.compile(r"(?:(?<!\d)(\d{1,2})\s?([.,])\s?|(?<![\w.,])(?<!\d\s)(\.\s?|,))(?=\d{1,3}(?!\d))")
_MARKED = rf"(?:{_DOT}|{_COMMA})\d+"
_NUMBER = rf"(?:\d+(?:{_MARKED})+|ж{_MARKED}|\d+)"
_NEIGHBOURS = re.compile(rf"(?<!\d)(?<!{_DOT})(?<!{_COMMA})({_NUMBER})([\W_]+)(?=({_NUMBER}))")


def _one_spelling(article: str) -> str:
    text = _DASHES.sub("-", article)
    return text.translate(_LOOKALIKES) if re.search("[A-Za-z]", text) else text


def _marked(text: str, one_sign: bool) -> str:
    said = _SIGN.sub(lambda sign: (sign[1] or "ж") + (_DOT if one_sign or "." in (sign[2] or sign[3]) else _COMMA), re.sub(r"\s+", " ", text.strip()))
    if one_sign:
        said = re.sub(r"(?<=\d)[.,](?=\d)", _DOT, said)
    said = _NEIGHBOURS.sub(lambda pair: pair[0] if pair[1].isdigit() and pair[3].isdigit() else pair[0] + _EDGE, said)
    return re.sub(r"[\s./()_-]", "", said.casefold())


def _part_keys_0276(article: str) -> set[str]:
    return {key if len(key) <= 200 else f"{key[:135]}#{sha256(key.encode('utf-8')).hexdigest()}"
            for key in (_marked(article, False), _marked(article, True)) if len(key) >= 3}


def _part_keys(article: str) -> set[str]:
    return _part_keys_0276(_one_spelling(article))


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


def _shown(article: str, title: str) -> str:
    """«QСH–1» (Терминалы; тире не дефис, русские буквы «С»): the two articles of a pair may look the same."""
    marks = ["тире не дефис"] if _DASHES.search(article) else []
    if re.search("[A-Za-z]", article) and (letters := "".join(dict.fromkeys(letter for letter in article if ord(letter) in _LOOKALIKES))):
        marks.append(f"русские буквы «{letters}»")
    return f"«{article}» ({title}{'; ' if marks else ''}{', '.join(marks)})"


def _why_fewer(articles: list[str]) -> str:
    """Why a row has fewer keys than are stored for it."""
    if short := [article for article in articles if len(_part_keys(article)) < len(_part_keys_0276(article))]:
        return f"у «{short[0]}» ключ короче трёх знаков"
    if len(articles) == 2 and _part_keys(articles[0]) & _part_keys(articles[1]):
        return f"REEL и BAG «{articles[1]}» — один артикул"
    return "ключи записаны мимо ERP"


def _named(problems: list[str]) -> str:
    return "; ".join(problems[:SHOWN]) + (f" и ещё {len(problems) - SHOWN}" if len(problems) > SHOWN else "")


def _refill(part_keys, again: str, keep_count: bool) -> None:
    """Every key of `terminal_article_keys` anew by `part_keys`: read and checked first, written then. `again` — what to repeat after a refusal;
    `keep_count` — refuse to leave fewer rows of keys than there are."""
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":  # nobody adds, edits or archives a terminal between the reading and the writing
        bind.exec_driver_sql(f"LOCK TABLE terminal_records, lug_records, reference_entries, {TABLE} IN SHARE ROW EXCLUSIVE MODE")
    table = lambda name, *columns: sa.table(name, *(sa.column(column, kind) for column, kind in columns))  # noqa: E731
    entries = table("reference_entries", ("kind", sa.String()), ("normalized_key", sa.String()))
    target = table(TABLE, ("record_id", sa.Uuid(as_uuid=True)), ("key", sa.String()), ("live", sa.Boolean()))
    archived = {UUID(key) for key in bind.scalars(sa.select(entries.c.normalized_key).where(entries.c.kind == "record_archive"))}
    stored: dict[UUID, set[str]] = defaultdict(set)
    for row in bind.execute(sa.select(target.c.record_id, target.c.key)):
        stored[row.record_id].add(row.key)
    before = sum(map(len, stored.values()))
    rows: list[dict] = []
    changed, fewer = 0, []
    owners: dict[str, dict[UUID, tuple[str, str]]] = defaultdict(dict)  # key → the live rows that have it: the article and the table of each
    for name, title in SOURCES.items():
        source = table(name, ("id", sa.Uuid(as_uuid=True)), ("fields", sa.JSON()))
        for record in bind.execute(sa.select(source.c.id, source.c.fields).order_by(source.c.id)).all():
            live = record.id not in archived
            articles, had = _articles(record.fields or {}), stored.pop(record.id, set())
            keys = {key: article for article in reversed(articles) for key in part_keys(article)}
            changed += set(keys) != had
            if len(keys) < len(had):
                fewer.append(f"{_shown(articles[0] if articles else 'без артикула', title if live else f'{title}, архив')}: {_why_fewer(articles)}")
            rows += [{"record_id": record.id, "key": key, "live": live} for key in sorted(keys)]
            if live:
                for key, article in keys.items():
                    owners[key][record.id] = article, title
    fewer = [*sorted(fewer), *(f"ключи без строки {record_id}" for record_id in stored)]  # what is left of `stored` has no row
    twins = sorted({tuple(sorted(named.values())) for named in owners.values() if len(named) > 1})
    problems = []
    if twins:
        problems.append(f"у одной детали несколько действующих строк — {_named([' и '.join(_shown(article, title) for article, title in named) for named in twins])}."
                        " Перенесите лишнюю строку в архив")
    if keep_count and len(rows) < before:
        problems.append(f"строк ключей стало бы меньше ({before} → {len(rows)}) — {_named(fewer)}."
                        " Уберите повтор из ячейки BAG, а короткий артикул запишите через дефис (строку из архива сначала верните)")
    if problems:
        raise RuntimeError(f"0286: {'. '.join(problems)} («База данных» → «Терминалы» / «Наконечники») и повторите {again}; ничего не изменено")
    bind.execute(sa.delete(target))
    if rows:
        bind.execute(target.insert(), rows)
    beside = {row["record_id"] for row in rows if not row["live"] and row["key"] in owners}
    print(f"0286: ключей было {before}, стало {len(rows)} (действующих {sum(row['live'] for row in rows)}, в архиве {sum(not row['live'] for row in rows)});"
          f" строк с другими ключами: {changed}; архивных строк рядом с действующей под одним ключом: {len(beside)}")


def upgrade() -> None:
    _refill(_part_keys, "обновление", keep_count=True)


def downgrade() -> None:
    _refill(_part_keys_0276, "откат", keep_count=False)
