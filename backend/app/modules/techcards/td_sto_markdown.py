"""СТО ФРАК-001-2026 «Типовые дефекты» текстом Markdown для «ОТК → Методики» (владелец 02.12.2026: «где посмотреть наши
2 методики»).

Источник один — `backend/data/sto-frak-001-2026.json` (по нему печатается СТО в комплекте ТД, `stoPrint.ts`, и строится
список причин брака ОТК). `docs/quality/СТО-ФРАК-001-2026-типовые-дефекты.md` — его выгрузка тем же порядком разделов,
что у печати; тест держит файл равным выгрузке. Обновить файл после правки JSON:

    python -m app.modules.techcards.td_sto_markdown
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .td_sto import STO_FILE, sto

DOC_FILE = STO_FILE.parents[2] / "docs" / "quality" / "СТО-ФРАК-001-2026-типовые-дефекты.md"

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


def sto_markdown(data: dict[str, Any] | None = None) -> str:
    data = data or sto()
    intro = data["intro"]
    lines = [
        f"# {data['designation']}", "",
        f"**{data['title']}**", "",
        f"Редакция {data['revision']} от {'.'.join(reversed(str(data['date']).split('-')))}.", "",
        "Текст выгружен из базы ERP (`backend/data/sto-frak-001-2026.json`) — по ней же печатается СТО в комплекте ТД.", "",
    ]
    if data.get("foreword"):
        lines += ["## Предисловие", "", *_paragraphs(data["foreword"])]
    lines += ["## 1 Область применения", "", *_paragraphs(intro["scope"]),
              "## 2 Нормативные ссылки", "", "В настоящем стандарте использованы нормативные ссылки на следующие документы:", "",
              *(f"- {reference};" if index < len(intro["references"]) - 1 else f"- {reference}."
                for index, reference in enumerate(intro["references"])), ""]
    if intro.get("abbreviations"):
        lines += ["## 3 Термины, сокращения и классификация дефектов", "", "### 3.1 Сокращения", "",
                  *_table(("Сокращение", "Расшифровка"), [(item["abbr"], item["meaning"]) for item in intro["abbreviations"]]),
                  "### 3.2 Классы дефектов и соответствие уровней качества", ""]
    else:
        lines += ["## 3 Классы дефектов", ""]
    lines += _table(("Класс дефекта", "Определение по ГОСТ 15467-79", "Применимость для изделий по РВ"),
                    [(item["class"], item["meaning"], item["rv"]) for item in intro["classes"]])
    if intro.get("classes_note"):
        lines += [intro["classes_note"], ""]
    moved = {old: (new, str(data.get("moved_doc") or "")) for old, new in (data.get("moved_codes") or {}).items()}
    lines += ["## 4 Типовые дефекты, признаки отбраковки и методы контроля", ""]
    for section in data["sections"]:
        lines += _section(section, 3, moved)
    lines += ["## 5 Порядок действий при выявлении дефекта", "", *_paragraphs(data["actions"])]
    if data.get("bibliography"):
        lines += ["## Приложение А (справочное) Библиография", "", *_paragraphs(data["bibliography"])]
    lines += ["## Лист регистрации изменений", "",
              *_table(("Изм.", "Извещение", "Изменённые разделы", "Дата", "Подпись"),
                      [(item["change"], item["notice"], item["sections"], item["date"], item["signature"])
                       for item in data["changes"]])]
    details = data.get("changes_detail") or []
    current = [item for item in details if str(item.get("change")).startswith("Ред.")]
    earlier = [item for item in details if item not in current]
    # Содержание изменений текущей редакции входит в выпуск (PDF); история прежних — только на экране ERP.
    for title, items in (("## Содержание изменений", current), ("## История изменений редакций 1–3", earlier)):
        if items:
            lines += [title, "", *_table(("Изм.", "Раздел", "Было", "Стало", "Причина"),
                                         [(item.get("change"), item.get("section"), item.get("was"), item.get("now"),
                                           item.get("reason")) for item in items])]
    return "\n".join(lines).rstrip() + "\n"


def write(path: Path = DOC_FILE) -> Path:
    path.write_bytes(sto_markdown().encode("utf-8"))
    return path


if __name__ == "__main__":
    print(write())
