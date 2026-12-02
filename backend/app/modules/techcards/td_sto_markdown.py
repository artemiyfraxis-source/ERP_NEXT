"""СТО ФРАК-001-2026 «Типовые дефекты» текстом Markdown для «ОТК → Методики» (владелец 02.12.2026: «где посмотреть наши
2 методики»).

Источник один — `backend/data/sto-frak-001-2026.json` (по нему печатается СТО в комплекте ТД, `stoPrint.ts`, и строится
список причин брака ОТК). `docs/quality/СТО-ФРАК-001-2026-типовые-дефекты.md` — его выгрузка тем же порядком разделов,
что у печати; тест держит файл равным выгрузке. Обновить файл после правки JSON:

    python -m app.modules.techcards.td_sto_markdown
"""

from __future__ import annotations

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


def _section(section: dict[str, Any], level: int) -> list[str]:
    lines = [f"{'#' * level} {section['code']} {section['title']}", ""]
    norms = "; ".join(f"{norm['doc']}, {norm['clauses']}" for norm in section.get("norms") or [])
    if norms:
        lines += [f"**Нормативные требования:** {norms}", ""]
    if section.get("scope"):
        lines += [str(section["scope"]), ""]
    rows = section.get("rows") or []
    if rows:
        lines += _table(ROW_HEAD, [(row["code"], row["defect"], row["criterion"], row["class"], row["method"],
                                    row["action"], row.get("basis", "")) for row in rows])
    for sub in section.get("subsections") or []:
        lines += _section(sub, level + 1)
    return lines


def sto_markdown(data: dict[str, Any] | None = None) -> str:
    data = data or sto()
    intro = data["intro"]
    lines = [
        f"# {data['designation']}", "",
        f"**{data['title']}**", "",
        f"Редакция {data['revision']} от {'.'.join(reversed(str(data['date']).split('-')))}. Текст выгружен из базы ERP "
        "(`backend/data/sto-frak-001-2026.json`) — по ней же печатается СТО в комплекте ТД.", "",
        "## 1. Область применения", "", *(line for paragraph in intro["scope"] for line in (paragraph, "")),
        "## 2. Нормативные ссылки", "", *(f"- {reference}" for reference in intro["references"]), "",
        "## 3. Классы дефектов", "",
        *_table(("Класс", "Значение", "Для изделия по РВ"),
                [(item["class"], item["meaning"], item["rv"]) for item in intro["classes"]]),
    ]
    if intro.get("classes_note"):
        lines += [intro["classes_note"], ""]
    lines += ["## 4. Типовые дефекты, признаки отбраковки и методы контроля", ""]
    for section in data["sections"]:
        lines += _section(section, 3)
    lines += ["## 5. Действия при выявлении дефекта", "", *(f"{index}. {action}" for index, action in
                                                           enumerate(data["actions"], start=1)), ""]
    lines += ["## Лист регистрации изменений", "",
              *_table(("Изм.", "Извещение", "Изменённые разделы", "Дата", "Подпись"),
                      [(item["change"], item["notice"], item["sections"], item["date"], item["signature"])
                       for item in data["changes"]])]
    details = data.get("changes_detail") or []
    if details:
        lines += ["## Содержание изменений", "",
                  *_table(("Изм.", "Раздел", "Было", "Стало", "Причина"),
                          [(item.get("change"), item.get("section"), item.get("was"), item.get("now"), item.get("reason"))
                           for item in details])]
    return "\n".join(lines).rstrip() + "\n"


def write(path: Path = DOC_FILE) -> Path:
    path.write_bytes(sto_markdown().encode("utf-8"))
    return path


if __name__ == "__main__":
    print(write())
