"""Папка проекта на Диске по номеру проекта (владелец 04.12.2026: расчёты теперь в ERP партнёра, ссылки на расчёт нет).

    ERP_KD_ROOT_FOLDER_ID=... ERP_DATABASE_URL=... ERP_GOOGLE_SERVICE_ACCOUNT_JSON=... \\
        python -m app.workflows.kd_folder_search [--project 394К.10 ...] [--fill]

Корень «!Кабели» → «<база>. <Заказчик>» → «<номер проекта>» (иногда глубже: 35К. → 35К.М → 35К.М.34; одноверсионный проект
может быть самой верхней папкой). Имена сверяются по первому слову через `project_key` («718К.» ≡ «718К.1»).
Только `list_folder` (GET). Не угадывает: ровно одно совпадение — папка, иначе причина. `folder_url` — папка ПРОЕКТА, не «КД».
Корень задаёт `ERP_KD_ROOT_FOLDER_ID`; пусто — поиск выключен. По умолчанию пробный прогон, `--fill` пишет только пустые.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
import os
import re
import sys
import uuid
from typing import Protocol

from app.modules.requests.google_drive import DriveEntry, DriveError, drive_reader_from_env
from app.modules.techcards.kitsets import project_key
from app.shared.clock import moscow_now
from app.shared.identity import Actor
from app.workflows.folders_from_calc import FOLDER_URL, save_folder

ROOT_ENV = "ERP_KD_ROOT_FOLDER_ID"
FOLDER_MIME_TYPE = "application/vnd.google-apps.folder"
MAX_DEPTH = 3
OFF = "поиск по номеру проекта выключен (не задан ERP_KD_ROOT_FOLDER_ID)"
NOT_FOUND = "не найдена"
AMBIGUOUS = "несколько папок"
_BASE = re.compile(r"^([1-9]\d*(?:К[А-Я]?|МФ))(?:\.|$)")


class FolderLister(Protocol):
    def list_folder(self, folder_id: str) -> list[DriveEntry]: ...


@dataclass(frozen=True)
class FoundFolder:
    id: str
    name: str
    path: str

    @property
    def url(self) -> str:
        return FOLDER_URL.format(id=self.id)


@dataclass(frozen=True)
class FolderSearch:
    folder: FoundFolder | None
    reason: str = ""


def kd_root_folder_id() -> str:
    return os.getenv(ROOT_ENV, "").strip()


def _token(name: str) -> str:
    parts = str(name or "").split()
    return project_key(parts[0]) if parts else ""


def _base(key: str) -> str:
    match = _BASE.match(key)
    return match.group(1) if match else ""


class CachedLister:
    """Один листинг на папку за прогон: корень «!Кабели» — сотни папок, проектов — десятки."""

    def __init__(self, reader: FolderLister) -> None:
        self._reader, self._cache = reader, {}

    def list_folder(self, folder_id: str) -> list[DriveEntry]:
        if folder_id not in self._cache:
            self._cache[folder_id] = self._reader.list_folder(folder_id)
        return self._cache[folder_id]


def find_project_folder(reader: FolderLister, project_number: str, root_id: str) -> FolderSearch:
    """Папка проекта по номеру. Ровно одно совпадение — она; иначе None и причина. Диск только читается."""
    root_id = str(root_id or "").strip()
    if not root_id:
        return FolderSearch(None, OFF)
    target = project_key(project_number)
    base = _base(target)
    if not base:
        return FolderSearch(None, f"{NOT_FOUND}: не похоже на номер проекта")
    matches: list[tuple[FoundFolder, tuple[str, ...]]] = []  # папка и цепочка id предков

    def walk(folder_id: str, path: str, ancestors: tuple[str, ...], depth: int) -> None:
        for entry in reader.list_folder(folder_id):
            if entry.mime_type != FOLDER_MIME_TYPE:
                continue
            key = _token(entry.name)
            if _base(key) != base:
                continue
            here = f"{path}/{entry.name}" if path else entry.name
            if key == target:
                matches.append((FoundFolder(entry.id, entry.name, here), ancestors))
            if depth < MAX_DEPTH:
                walk(entry.id, here, (*ancestors, entry.id), depth + 1)

    walk(root_id, "", (), 1)
    # «394К. Заказчик» сам складывается в 394К.1 — если глубже есть настоящая «394К.1», внешняя папка лишь контейнер
    found = [item for item in matches if not any(item[0].id in other[1] for other in matches)]
    if not found:
        return FolderSearch(None, NOT_FOUND)
    if len(found) > 1:
        return FolderSearch(None, f"{AMBIGUOUS}: " + "; ".join(item[0].path for item in found))
    return FolderSearch(found[0][0])


def run(techcards_factory, production_factory, reader_factory: Callable[[], FolderLister], actor: Actor, now: datetime,
        root_id: str, *, fill: bool, projects: Sequence[str] = ()) -> tuple[str, int]:
    if not str(root_id or "").strip():
        return OFF.capitalize(), 0
    wanted = {project_key(item) for item in projects}
    with techcards_factory() as uow:
        kitsets = list(uow.kitsets.list())
    todo = sorted((k for k in kitsets if not k.folder_url and (not wanted or project_key(k.project) in wanted)),
                  key=lambda k: k.project)
    lines: list[str] = []
    failed = saved = 0
    try:
        reader = CachedLister(reader_factory())
        for item in todo:
            result = find_project_folder(reader, item.project, root_id)
            if result.folder is None:
                failed += 1
                lines.append(f"  {item.project} → {result.reason}")
                continue
            lines.append(f"  {item.project} → {result.folder.path} · {result.folder.url}")
            if fill:
                save_folder(techcards_factory, production_factory, item.project, result.folder.url, actor, now,
                            note="папка найдена по номеру проекта", only_if_empty=True)
                saved += 1
    except DriveError as error:  # ключ не прочитан или корень недоступен — дальше идти нет смысла
        return f"Google Диск не читается: {error}", 2
    head = f"Проектов без папки: {len(todo)} (всего проектов: {len(kitsets)})"
    if fill:
        tail = f"Записано папок: {saved}, не найдено: {failed}."
    else:
        tail = f"Пробный прогон — в базу ничего не записано. Найдено: {len(todo) - failed}, не найдено: {failed}. Запись: --fill."
    return "\n".join([head, *lines, tail]), 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Найти папки проектов на Диске по номеру проекта (Диск только читается).")
    parser.add_argument("--project", action="append", default=[], help="только этот проект (можно несколько раз)")
    parser.add_argument("--fill", action="store_true", help="записать найденные папки (только в пустые)")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    root_id = kd_root_folder_id()
    if not root_id:
        print(OFF.capitalize())
        return 0
    url = os.getenv("ERP_DATABASE_URL", "").strip()
    if not url:
        print("Задайте ERP_DATABASE_URL (та же база, что у приложения)", file=sys.stderr)
        return 2
    from types import SimpleNamespace

    from app.database import configure_database

    holder = SimpleNamespace(state=SimpleNamespace())
    engine = configure_database(holder, url)
    state = holder.state
    actor = Actor(id=uuid.uuid4(), name="папки по номеру проекта", department="")
    try:
        text, code = run(state.techcards_uow_factory, state.production_uow_factory, drive_reader_from_env, actor,
                         moscow_now(), root_id, fill=args.fill, projects=args.project)
    finally:
        engine.dispose()
    print(text)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
