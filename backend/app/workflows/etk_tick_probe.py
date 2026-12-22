"""Read-only count for the rehearsal of #1568 (coordinator, 22.12.2026): «Сохранить также в шаблон» under «identical or
refuse» over the hand edits the shop already has.

    python -m app.workflows.etk_tick_probe [--database-url URL] [--list]

For every ISSUED techcard: its hand-edited operations; how many of them do not know the template they were made over
(`overrides.operations[…].card_template_version`); and, for each, what the tick would answer if the edit were saved again
as it is — computed by the application's own rule (`techcards.application.operation_template_edit`), nothing is written: the
connection is read-only (PostgreSQL: a read-only transaction, checked; SQLite: `PRAGMA query_only`). Two counts of refusals:
as the shop would get it now, and `rule` — the same with the version check set aside (an edit without a known version is
refused before the rule is asked). The report names projects, items and operation codes only."""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import replace
import os
import re
import sys
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.modules.techcards.application import operation_template_edit
from app.modules.techcards.etk_live import load_templates, template_for, template_version
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.project_cards import ProjectTechcard, TechcardStatus, TechcardValidationError, operation_key

# A refusal by its kind (the messages of `application` / `etk_live`), in the order they are asked.
KINDS: tuple[tuple[str, str], ...] = (
    ("нет шаблона", r"нет шаблона в библиотеке"), ("версия шаблона неизвестна", r"^Неизвестно, по какому шаблону"),
    ("шаблон изменён после правки", r"^Шаблон операции .* изменили"), ("исправлена длина зачистки", r"^Длина зачистки"),
    ("сборщик не заполняет карту", r"^Сборщик не заполняет"), ("правка того, что заполняет сборщик", r"заполняется значениями этого изделия"),
    ("правка слов, по которым сборщик ставит значение", r"^По словам, которые вы изменили"),
    ("правка строки, которой в карте уже нет", r"^Строки .* уже нет"),
    ("карта читалась бы иначе", r"читалась бы не так"),
)


def _kind(message: str) -> str:
    return next((name for name, pattern in KINDS if re.search(pattern, message)), "другое")


def _answer(card: ProjectTechcard, operation: dict[str, Any], templates: list[Any]) -> str:
    """The kind of the refusal, "" — the edit would go into the template."""
    try:
        operation_template_edit(card, operation, templates)
    except TechcardValidationError as error:
        return _kind(str(error))
    return ""


def _of_today(card: ProjectTechcard, key: str, version: str) -> ProjectTechcard:
    """The card as if this hand edit were made over the template as it is now."""
    overrides = dict(card.overrides or {})
    edits = dict(overrides.get("operations") or {})
    edits[key] = {**(edits.get(key) or {}), "card_template_version": version}
    return replace(card, overrides={**overrides, "operations": edits})


def probe(sessions: Any) -> tuple[Counter[str], list[str]]:
    """(the counts, a line per hand-edited operation)."""
    counts: Counter[str] = Counter()
    lines: list[str] = []
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        for card in uow.techcards.list():
            if card.status is not TechcardStatus.ISSUED or not card.document:
                continue
            counts["выданных карт"] += 1
            manual = set(card.manual_operation_keys)
            edited = []
            for operation in card.document.get("operations") or []:
                try:
                    key = operation_key(operation)
                except TechcardValidationError:
                    continue
                if (key in manual or operation.get("edited")) and isinstance(operation.get("card"), dict):
                    edited.append((key, operation))
            if not edited:
                continue
            counts["карт с ручными правками"] += 1
            templates = load_templates(uow.operation_cards, [card.document])
            by_id = {item.source_id: item for item in templates}
            for key, operation in edited:
                counts["операций с ручной правкой"] += 1
                override = ((card.overrides or {}).get("operations") or {}).get(key) or {}
                counts["из них без версии шаблона"] += not override.get("card_template_version")
                now = _answer(card, operation, templates)
                template = template_for(operation, by_id, templates)
                rule = _answer(_of_today(card, key, template_version(template)), operation, templates) if template else now
                counts["галочка: отказ сейчас"] += bool(now)
                counts["галочка: отказ по правилу"] += bool(rule)
                if now:
                    counts[f"  сейчас · {now}"] += 1
                if rule:
                    counts[f"  по правилу · {rule}"] += 1
                lines.append(f"{card.project} {card.item_index} · {operation.get('code')}: сейчас — {now or 'запишет'}; по правилу — {rule or 'запишет'}")
    return counts, lines


def _read_only(session: Session) -> None:
    if session.get_bind().dialect.name == "postgresql":
        session.execute(text("SET TRANSACTION READ ONLY"))
        if str(session.execute(text("SHOW transaction_read_only")).scalar()) != "on":
            raise SystemExit("соединение не подтвердило режим «только чтение»")
    else:
        session.execute(text("PRAGMA query_only = ON"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Галочка «Сохранить также в шаблон» над ручными правками выданных ЭТК (только чтение)")
    parser.add_argument("--database-url", help="по умолчанию ERP_DATABASE_URL")
    parser.add_argument("--list", action="store_true", help="строка на каждую операцию с ручной правкой")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    url = (args.database_url or os.getenv("ERP_DATABASE_URL", "")).strip()
    if not url:
        print("Задайте ERP_DATABASE_URL или --database-url", file=sys.stderr)
        return 2
    from app.database import build_engine

    engine = build_engine(url)
    try:
        class ReadOnly(Session):
            def __init__(self, *arguments: Any, **options: Any) -> None:
                super().__init__(*arguments, **options)
                _read_only(self)

        counts, lines = probe(sessionmaker(bind=engine, expire_on_commit=False, class_=ReadOnly))
    finally:
        engine.dispose()
    for name, count in counts.items():
        print(f"{name}: {count}")
    if args.list:
        print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
