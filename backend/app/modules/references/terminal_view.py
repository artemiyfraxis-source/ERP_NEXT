"""«Терминалы»: артикул первым и в общем виде столбцов (владелец 28.12.2026: «да»).

    ERP_DATABASE_URL=... python -m app.modules.references.terminal_view [--apply]

Вид, сохранённый кнопкой «Сохранить для всех», стоит поверх порядка по умолчанию, где артикул уже первый (REF-W13).
Команда ставит столбцы артикула (катушка, затем пакет — как в порядке по умолчанию) в начало; порядок остальных, показанные
и скрытые столбцы — как были. Столбец таблицы, которого в виде нет, экран сам ставит на его место по умолчанию. Общие виды
других таблиц не меняются. Запись — тем же путём, что кнопка (`references.column_view_saved` в журнале). Без `--apply` только
печатает «было» и «станет»; повторный запуск ничего не меняет.

Личное расположение столбцов лежит в браузере человека. Новый общий вид один раз заменяет в нём порядок и скрытые столбцы
этой вкладки, как после любого «Сохранить для всех» (`DataTable.tsx`)."""

from __future__ import annotations

import argparse
import os
from collections.abc import Sequence
from datetime import datetime, timezone
from uuid import UUID

from app.database import build_engine, build_references_uow_factory
from app.shared.identity import Actor

from .application import move_view_columns_first

ACTOR = Actor(id=UUID(int=0), name="ERP Integration", department="System")
VIEW = "ter"  # ReferencesPage.tsx `sharedKey`
# each: the sheet's column, else its schema key; the order of the default (terminalColumns.tsx)
ARTICLES = (("Артикул контакта (REEL)", "terArticle"), ("Артикул контакта (BAG)", "terArticleBag"))


def _lines(columns: Sequence[dict]) -> str:
    return "\n".join(f"  {place:>2}. {'показан' if item['visible'] else 'скрыт  '}  {item['key']}"
                     for place, item in enumerate(columns, 1))


def report(before: list[dict], after: list[dict], applied: bool) -> str:
    if not before:
        return "У «Терминалов» нет общего вида: действует порядок по умолчанию, артикул уже первый. Ничего не записано."
    if before == after:
        return f"Артикул уже стоит первым, ничего не записано.\n{_lines(before)}"
    done = "Записано." if applied else "Пробный запуск, ничего не записано. Записать — с ключом --apply."
    return f"Было:\n{_lines(before)}\nСтанет:\n{_lines(after)}\n{done}"


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.modules.references.terminal_view",
                                     description="Общий вид «Терминалов»: артикул первым")
    parser.add_argument("--apply", action="store_true", help="записать; без ключа — только показать")
    apply = parser.parse_args(argv).apply
    database_url = os.getenv("ERP_DATABASE_URL", "").strip()
    if not database_url:
        raise RuntimeError("Set ERP_DATABASE_URL")
    uow = build_references_uow_factory(build_engine(database_url))()
    print(report(*move_view_columns_first(VIEW, ARTICLES, ACTOR, datetime.now(timezone.utc), uow, dry_run=not apply), applied=apply))


if __name__ == "__main__":
    main()
