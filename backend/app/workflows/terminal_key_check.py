"""Read-only count before migration 0286 (REF-W06, 28.12.2026): what one key for every dash and look-alike letter does to «Терминалы» and «Наконечники».

    python -m app.workflows.terminal_key_check [--names FILE] [--database-url URL]        (else ERP_DATABASE_URL)

Meant for a production copy. One read-only transaction; prints counts only. `--names` writes the articles behind them to a new file outside any repository
(the repository is public). Exit code 1 — the update to 0286 would stop: two live rows of one part, or fewer key rows than there are (`db_integrity.compare`
reads that as lost rows); 0 — it would pass; 2 — nothing was counted.

«Before» is the key of 0276: `technology.part_keys` without `one_spelling`. «After» is the key of the application as it is now."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from hashlib import sha256
import os
from pathlib import Path
import re
import sys
from typing import Any
from uuid import UUID

from sqlalchemy import event, func, select
from sqlalchemy.orm import sessionmaker

from app.modules.references.application import archived_record_reasons, resolvable_records
from app.modules.references.domain import TERMINAL_TABS, TechOperationRecord
from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork, TerminalArticleKeyRow
from app.modules.references.technology import (
    _DASHES, _LOOKALIKES, _normalized_article, _terminal_records_by, PART_KEY_MAX, PART_KEY_MIN, SeveralTerminals, TerminalRecord, matching_terminal_records,
    part_keys, row_article,
)
from app.modules.techcards.etk_builder import CRIMP_TYPES
from app.modules.techcards.infrastructure import ProjectTechcardRow
from app.modules.techcards.project_cards import TechcardStatus
from app.shared.article_key import mark_fractions
from app.workflows.techcard_build import _one_wire_per_contact

TITLES = {tab.value: title for tab, title in zip(TERMINAL_TABS, ("Терминалы", "Наконечники"))}
BOTH_TABLES = "между таблицами"
DASH, LETTERS, BOTH, ALREADY = "тире", "буквы", "тире и буквы", "общий ключ уже сейчас"
STARTS, OTHER, STOPS = "начнёт находить строку", "найдёт другую строку", "перестанет находить строку"


def _dashes(article: str) -> str:
    return _DASHES.sub("-", article)


def _letters(article: str) -> str:
    return article.translate(_LOOKALIKES[1]) if re.search("[A-Za-z]", article) else article


def _keys(article: str, spelling: Callable[[str], str] = str) -> set[str]:
    """`technology.part_keys` with `spelling` in the place of `one_spelling`; without one — the keys of 0276."""
    keys = (_normalized_article(mark_fractions(spelling(article), one_sign=one_sign)) for one_sign in (False, True))
    return {key if len(key) <= PART_KEY_MAX else f"{key[:PART_KEY_MAX - 65]}#{sha256(key.encode('utf-8')).hexdigest()}" for key in keys if len(key) >= PART_KEY_MIN}


@lru_cache(maxsize=None)
def _article_key_before(value: str) -> str:
    return _normalized_article(mark_fractions(value))


@lru_cache(maxsize=None)
def _decimal_article_before(value: str) -> str:
    return _normalized_article(mark_fractions(re.sub(r"\s,\s*|,\s+", ";", str(value or "").strip()), one_sign=True))


def _found_before(records: Sequence[TerminalRecord], article: str, any_sign: bool) -> tuple[TerminalRecord, ...]:
    """`matching_terminal_records` with the keys of 0276."""
    try:
        if found := _terminal_records_by(_article_key_before, records, article):
            return found
        found = _terminal_records_by(_decimal_article_before, records, article) if any_sign else ()
    except SeveralTerminals:
        return ()
    # what `_terminal_records_by` asks of `_decimal_article` itself: of archived rows alone the second look guesses nothing
    return () if all(row.archived for row in found) and len({row.article.casefold().strip() for row in found}) > 1 else found


@dataclass
class Report:
    rows: Counter = field(default_factory=Counter)  # (table, live) → rows
    without: Counter = field(default_factory=Counter)  # table → rows without a key
    changed: Counter = field(default_factory=Counter)  # (table, live) → rows whose keys change
    stored: int = 0  # rows of `terminal_article_keys` as they are
    before: int = 0
    after: int = 0
    merged: list[str] = field(default_factory=list)  # rows whose REEL and BAG articles become one key
    shortened: list[str] = field(default_factory=list)  # rows a key of which becomes shorter than the lookup asks for
    collisions: list[tuple[str, str, str]] = field(default_factory=list)  # (cause, tables, the pair) of live rows
    beside_live: list[tuple[str, str]] = field(default_factory=list)  # (cause, the pair) of an archived row and a live one
    cards: int = 0  # issued cards
    terminals: int = 0  # crimped ends of theirs that name a terminal
    lookups: list[tuple[str, str, str]] = field(default_factory=list)  # (what changes, the card, the article → the rows)

    @property
    def lost(self) -> int:
        """How many rows of the table `db_integrity.compare` would miss after the refill."""
        return max(self.stored - self.after, 0)

    @property
    def stops(self) -> bool:
        return bool(self.collisions or self.lost)


def _pairs(rows: Mapping[UUID, set[str]]) -> set[tuple[UUID, UUID]]:
    owners: dict[str, list[UUID]] = defaultdict(list)
    for record_id, keys in rows.items():
        for key in keys:
            owners[key].append(record_id)
    return {(one, other) for ids in owners.values() for one in ids for other in ids if one.int < other.int}


def count(records: Sequence[TechOperationRecord], archived: Iterable[UUID], stored: int, cards: Iterable[tuple[str, Any]]) -> Report:
    """The report over the rows of the two tables, the ids of the archived ones, the number of key rows and the (name, document) of the issued cards."""
    report, archived = Report(stored=stored), set(archived)
    named: dict[UUID, str] = {}
    keys: dict[str, dict[UUID, set[str]]] = {way: {} for way in ("before", DASH, LETTERS, "after")}
    for record in records:
        terminal = TerminalRecord.from_fields(record.fields)
        articles = [article for article in (terminal.article.strip(), terminal.article_bag.strip()) if article]
        table, live = TITLES[record.tab.value], record.id not in archived
        named[record.id] = f"«{row_article(record.fields)}» ({table}{'' if live else ', архив'})"
        for way, spelled in (("before", _keys), (DASH, lambda article: _keys(article, _dashes)), (LETTERS, lambda article: _keys(article, _letters)), ("after", part_keys)):
            keys[way][record.id] = {key for article in articles for key in spelled(article)}
        old, new = keys["before"][record.id], keys["after"][record.id]
        report.rows[table, live] += 1
        report.without[table] += not old
        report.changed[table, live] += old != new
        report.before += len(old)
        report.after += len(new)
        if len(new) < len(old):
            spelled = f"{named[record.id]}: " + " / ".join(f"«{article}»" for article in articles)
            (report.shortened if any(len(part_keys(article)) < len(_keys(article)) for article in articles) else report.merged).append(spelled)
    tables = {record.id: TITLES[record.tab.value] for record in records}
    pairs = {way: _pairs(found) for way, found in keys.items()}
    for pair in sorted(pairs["after"] | pairs["before"], key=lambda ids: tuple(sorted(named[record_id] for record_id in ids))):
        by_dash, by_letters = pair in pairs[DASH], pair in pairs[LETTERS]
        cause = ALREADY if pair in pairs["before"] else BOTH if by_dash == by_letters else DASH if by_dash else LETTERS
        words, shelved = " и ".join(sorted(named[record_id] for record_id in pair)), sum(record_id in archived for record_id in pair)
        if not shelved:
            of = {tables[record_id] for record_id in pair}
            report.collisions.append((cause, of.pop() if len(of) == 1 else BOTH_TABLES, words))
        elif shelved == 1:
            report.beside_live.append((cause, words))
    _count_cards(report, records, archived, named, cards)
    return report


def _count_cards(report: Report, records: Sequence[TechOperationRecord], archived: set[UUID], named: Mapping[UUID, str], cards: Iterable[tuple[str, Any]]) -> None:
    """What the build of a card (`techcard_build._enrich_side`) finds by the article of each crimped end, before and after."""
    rows = resolvable_records(records, archived)
    terminals = tuple(TerminalRecord.from_fields(record.fields, archived=record.id in archived) for record in rows)
    names = {id(terminal): named[record.id] for terminal, record in zip(terminals, rows)}

    @lru_cache(maxsize=None)
    def change(article: str, any_sign: bool) -> tuple[str, str] | None:
        old, new = ([names[id(row)] for row in found] for found in (
            _found_before(terminals, article, any_sign), matching_terminal_records(terminals, article, any_sign=any_sign)))
        if old == new:
            return None
        return STARTS if not old else OTHER if new else STOPS, f"«{article}»: {', '.join(old) or 'нет'} → {', '.join(new) or 'нет'}"

    for card, document in cards:
        report.cards += 1
        config = document.get("build_config") if isinstance(document, Mapping) else None
        operations = config.get("ops") if isinstance(config, Mapping) else None
        for operation in operations if isinstance(operations, list) else ():
            if not isinstance(operation, Mapping) or operation.get("type") not in CRIMP_TYPES or not isinstance(operation.get("wires"), list):
                continue
            wires = [wire for wire in operation["wires"] if isinstance(wire, Mapping)]
            for side in ("ep", "epB") if operation["type"] == "cutWireCrimp" else ("ep",):
                endpoint = operation.get(side)
                article = str(endpoint.get("termArt") or endpoint.get("termName") or "").strip() if isinstance(endpoint, Mapping) else ""
                if not article:
                    continue
                report.terminals += 1
                any_sign = _one_wire_per_contact(operation, endpoint, wires, own_pins=side == "ep", topology=config.get("topologyVersion") is not None)
                if found := change(article, any_sign):
                    report.lookups.append((found[0], card, found[1]))


def read(engine) -> Report:
    """`count` over the database, in one read-only transaction."""
    def read_only(connection) -> None:
        if connection.dialect.name == "postgresql":
            connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        elif connection.dialect.name == "sqlite":
            connection.exec_driver_sql("PRAGMA query_only = ON")

    event.listen(engine, "begin", read_only)
    try:
        with SqlAlchemyReferencesUnitOfWork(sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)) as uow:
            records = uow.tech_operations.list(tab=TERMINAL_TABS, query="", limit=1_000_000)
            stored = uow.session.scalar(select(func.count()).select_from(TerminalArticleKeyRow))
            cards = uow.session.execute(select(ProjectTechcardRow.project, ProjectTechcardRow.item_index, ProjectTechcardRow.document).where(
                ProjectTechcardRow.status == TechcardStatus.ISSUED.value).order_by(ProjectTechcardRow.project, ProjectTechcardRow.item_index)).all()
            return count(records, archived_record_reasons(uow), stored, ((f"{card.project} · {card.item_index}", card.document) for card in cards))
    finally:
        event.remove(engine, "begin", read_only)


def lines(report: Report) -> list[str]:
    """Counts only: no article, no project."""
    said = ["1. Строки"]
    for table in TITLES.values():
        said.append(f"  {table}: действуют {report.rows[table, True]}, в архиве {report.rows[table, False]}, без ключа {report.without[table]};"
                    f" ключ меняется: действующих {report.changed[table, True]}, архивных {report.changed[table, False]}")
    causes = Counter((cause, tables) for cause, tables, _pair in report.collisions)
    said += [f"2. Пары действующих строк одной детали: {len(report.collisions)}", *(f"  {cause}, {tables}: {number}" for (cause, tables), number in sorted(causes.items()))]
    if report.collisions:
        said.append("  !!! Миграция 0286 остановится на них: лишнюю строку каждой пары технолог переносит в архив до обновления")
    said.append(f"3. Строк ключей: в таблице {report.stored}, по правилу 0276 {report.before}, по новому {report.after}")
    said.append(f"  строк, где REEL и BAG становятся одним ключом: {len(report.merged)}; где ключ становится короче {PART_KEY_MIN} знаков: {len(report.shortened)}")
    if report.stored != report.before:
        said.append("  таблица не равна правилу 0276: база уже обновлена или строки правили мимо ERP")
    if report.lost:
        said.append(f"  !!! СТРОК КЛЮЧЕЙ СТАНЕТ МЕНЬШЕ НА {report.lost}: db_integrity.compare прочтёт это как потерю строк и остановит обновление сервера")
    beside = Counter(cause for cause, _pair in report.beside_live)
    fresh = len(report.beside_live) - beside[ALREADY]
    said += [f"4. Архивных строк встанет рядом с действующей (пар): {fresh}; уже стоят: {beside[ALREADY]}",
             *(f"  {cause}: {number}" for cause, number in sorted(beside.items()) if cause != ALREADY)]
    changes = {what: [(card, article) for kind, card, article in report.lookups if kind == what] for what in (STARTS, OTHER, STOPS)}
    said.append(f"5. Выданных ЭТК {report.cards}, концов с терминалом {report.terminals}; терминал ищется иначе в {len({card for _what, card, _article in report.lookups})} ЭТК")
    said += [f"  {what}: ЭТК {len({card for card, _article in found})}, концов {len(found)}, артикулов {len({article for _card, article in found})}" for what, found in changes.items()]
    return said


def names(report: Report) -> list[str]:
    """The articles behind the counts."""
    return ["Пары действующих строк", *(f"  {cause}, {tables}: {pair}" for cause, tables, pair in report.collisions),
            "REEL и BAG — один ключ", *(f"  {row}" for row in report.merged),
            f"Ключ короче {PART_KEY_MIN} знаков", *(f"  {row}" for row in report.shortened),
            "Архивная рядом с действующей", *(f"  {cause}: {pair}" for cause, pair in report.beside_live),
            "Выданные ЭТК", *(f"  {what}: {card}: {article}" for what, card, article in sorted(set(report.lookups)))]


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="python -m app.workflows.terminal_key_check", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--names", type=Path, metavar="FILE", help="куда записать артикулы: новый файл вне репозитория")
    parser.add_argument("--database-url", default=os.environ.get("ERP_DATABASE_URL", ""))
    args = parser.parse_args(argv)
    if not args.database_url.strip():
        print("Задайте ERP_DATABASE_URL (или --database-url)", file=sys.stderr)
        return 2
    target = args.names.resolve() if args.names else None
    if target and (target.exists() or not target.parent.is_dir() or any((folder / ".git").exists() for folder in target.parents)):
        print("--names: нужен новый файл в имеющейся папке вне репозитория", file=sys.stderr)
        return 2
    from app.database import build_engine

    engine = build_engine(args.database_url.strip())
    try:
        report = read(engine)
    finally:
        engine.dispose()
    print("\n".join(lines(report)))
    if target:
        with open(target, "x", encoding="utf-8", newline="") as file:
            file.write("\n".join(names(report)) + "\n")
    return int(report.stops)


if __name__ == "__main__":
    sys.exit(main())
