"""СТО ФРАК-001-2026 «Типовые дефекты» и СТО ФРАК-003-2026 «Коаксиальные сборки» текстом Markdown для «ОТК → Методики»
(владелец 02.12.2026: «где посмотреть наши 2 методики»).

Источник у каждого свой — `backend/data/sto-frak-001-2026.json` и `sto-frak-003-2026.json` (по ним печатается СТО в
комплекте ТД, `stoPrint.ts`, и строится список причин брака ОТК). `docs/quality/СТО-ФРАК-001-2026-типовые-дефекты.md` и
`СТО-ФРАК-003-2026-коаксиальные-сборки.md` — выгрузки тем же порядком разделов, что у печати; тест держит файлы равными
выгрузке. Обновить файлы после правки JSON:

    python -m app.modules.techcards.td_sto_markdown
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .td_sto import STO_001, STO_003, STO_FILES, STO_FILE, sto

_QUALITY = STO_FILE.parents[2] / "docs" / "quality"
DOC_FILE = _QUALITY / "СТО-ФРАК-001-2026-типовые-дефекты.md"
DOC_FILE_003 = _QUALITY / "СТО-ФРАК-003-2026-коаксиальные-сборки.md"
DOC_FILES: dict[str, Path] = {STO_001: DOC_FILE, STO_003: DOC_FILE_003}

ROW_HEAD = ("Код", "Дефект", "Признак / критерий отбраковки", "Класс", "Метод контроля", "Действие", "Основание")


def _cell(value: Any) -> str:
    return " ".join(str(value or "").split()).replace("|", "/") or "—"


def _table(head: tuple[str, ...], rows: list[tuple[Any, ...]]) -> list[str]:
    return ["| " + " | ".join(head) + " |", "|" + "|".join("---" for _ in head) + "|",
            *("| " + " | ".join(_cell(value) for value in row) + " |" for row in rows), ""]


def _norms(section: dict[str, Any]) -> str:
    """Строка «Нормативные требования» как в тексте СТО (`norms_text`, у подразделов 4.4.x пустая); без неё — из структурных `norms` (по ним печать ТД)."""
    if "norms_text" in section:
        return str(section["norms_text"] or "")
    return "; ".join(f"{norm['doc']}, {norm['clauses']}" if norm.get("clauses") else str(norm["doc"])
                     for norm in section.get("norms") or [])


def _section(section: dict[str, Any], level: int, moved: dict[str, tuple[str, str]]) -> list[str]:
    lines = [f"{'#' * level} {section['code']} {section['title']}", ""]
    norms = _norms(section)
    if norms:
        lines += [f"**Нормативные требования:** {norms}.", ""]
    if section.get("scope"):
        lines += [str(section["scope"]), ""]
    rows = section.get("rows") or []
    if rows:
        lines += _table(ROW_HEAD, [(row["code"], row["defect"], row["criterion"], row["class"], row["method"],
                                    row["action"], row.get("basis", "")) for row in rows])
    gone = [f"- {old} — Исключён — см. {doc}, п. {new}." for old, (new, doc) in moved.items() if old.rsplit(".", 1)[0] == str(section["code"])]
    if gone:
        lines += [*gone, ""]
    for sub in section.get("subsections") or []:
        lines += _section(sub, level + 1, moved)
    return lines


def _paragraphs(items: list[str]) -> list[str]:
    """Абзацы раздела; перечисление «1. …», «2. …» идёт сплошным нумерованным списком."""
    lines: list[str] = []
    for item in items:
        listed = bool(re.match(r"^\d+\. ", item))
        if not (listed and lines and re.match(r"^\d+\. ", lines[-1])):
            lines.append("") if lines else None
        lines.append(item)
    return [*lines, ""]


def _intro(data: dict[str, Any], lines: list[str]) -> None:
    """Вводные разделы 1–3 по тем полям введения, что есть (у СТО-003 введение может быть неполным)."""
    intro = data.get("intro") or {}
    number = 1  # номера глав фиксированы по ГОСТ Р 1.5: 1 область, 2 ссылки, 3 термины/классы, 4 общие требования
    if intro.get("scope"):
        lines += [f"## {number} Область применения", "", *_paragraphs(intro["scope"])]
    references = intro.get("references") or []
    if references:
        lines += [f"## 2 Нормативные ссылки", "", "В настоящем стандарте использованы нормативные ссылки на следующие документы:", "",
                  *(f"- {reference};" if index < len(references) - 1 else f"- {reference}." for index, reference in enumerate(references)), ""]
    classes = intro.get("classes") or []
    number = 3
    if intro.get("abbreviations") and not classes:
        # СТО-003: термины без таблицы классов (классы — по СТО-001, об этом `classes_note`).
        lines += [f"## {number} Термины и определения", "",
                  *_table(("Термин", "Определение"), [(item["abbr"], item["meaning"]) for item in intro["abbreviations"]])]
    elif intro.get("abbreviations"):
        lines += [f"## {number} Термины, сокращения и классификация дефектов", "", f"### {number}.1 Сокращения", "",
                  *_table(("Сокращение", "Расшифровка"), [(item["abbr"], item["meaning"]) for item in intro["abbreviations"]]),
                  f"### {number}.2 Классы дефектов и соответствие уровней качества", ""]
    elif classes:
        lines += [f"## {number} Классы дефектов", ""]
    if classes:
        lines += _table(("Класс дефекта", "Определение по ГОСТ 15467-79", "Применимость для изделий по РВ"),
                        [(item["class"], item["meaning"], item["rv"]) for item in classes])
    if intro.get("classes_note"):
        lines += [intro["classes_note"], ""]
    if intro.get("general"):
        lines += ["## 4 Общие требования", "", *_paragraphs(intro["general"])]


def sto_markdown(data: dict[str, Any] | None = None) -> str:
    data = data or sto()
    designation = str(data["designation"])
    source = STO_FILES[designation].name
    date = str(data.get("date") or "")
    lines = [
        f"# {designation}", "",
        f"**{data['title']}**", "",
        f"Редакция {data['revision']}" + (f" от {'.'.join(reversed(date.split('-')))}" if date else "") + ".", "",
        f"Текст выгружен из базы ERP (`backend/data/{source}`) — по ней же печатается СТО в комплекте ТД.", "",
    ]
    if data.get("foreword"):
        lines += ["## Предисловие", "", *_paragraphs(data["foreword"])]
    _intro(data, lines)
    moved = {old: (new, str(data.get("moved_doc") or "")) for old, new in (data.get("moved_codes") or {}).items()}
    # Номер главы с дефектами — по кодам разделов (001: 4.x, 003: 5.x).
    chapter = str(data["sections"][0]["code"]).split(".")[0] if data.get("sections") else "4"
    lines += [f"## {chapter} Типовые дефекты, признаки отбраковки и методы контроля", ""]
    for section in data["sections"]:
        lines += _section(section, 3, moved)
    if (data.get("intro") or {}).get("nonconformity"):
        lines += [f"## {int(chapter) + 1} Порядок действий при выявлении несоответствия", "", *_paragraphs(data["intro"]["nonconformity"])]
    if data.get("actions"):
        lines += [f"## {int(chapter) + 1} Порядок действий при выявлении дефекта", "", *_paragraphs(data["actions"])]
    if data.get("bibliography"):
        lines += ["## Приложение А (справочное) Библиография", "", *_paragraphs(data["bibliography"])]
    if data.get("changes"):
        lines += ["## Лист регистрации изменений", "",
                  *_table(("Изм.", "Извещение", "Изменённые разделы", "Дата", "Подпись"),
                          [(item["change"], item["notice"], item["sections"], item["date"], item["signature"])
                           for item in data["changes"]])]
    details = data.get("changes_detail") or []
    # Текущая редакция и изменения к ней («Ред. 4», «Изм. 1»); «1», «2» — история изменений прежних редакций.
    current = [item for item in details if str(item.get("change")).startswith(("Ред.", "Изм."))]
    earlier = [item for item in details if item not in current]
    # Содержание изменений текущей редакции входит в выпуск (PDF); история прежних — только на экране ERP.
    for title, items in (("## Содержание изменений", current), ("## История изменений редакций 1–3", earlier)):
        if items:
            lines += [title, "", *_table(("Изм.", "Раздел", "Было", "Стало", "Причина"),
                                         [(item.get("change"), item.get("section"), item.get("was"), item.get("now"),
                                           item.get("reason")) for item in items])]
    return "\n".join(lines).rstrip() + "\n"


def write(path: Path = DOC_FILE, data: dict[str, Any] | None = None) -> Path:
    path.write_bytes(sto_markdown(data).encode("utf-8"))
    return path


def write_all() -> list[Path]:
    """Выгрузить оба стандарта в docs/quality."""
    return [write(path, sto(designation)) for designation, path in DOC_FILES.items()]


if __name__ == "__main__":
    for written in write_all():
        print(written)
