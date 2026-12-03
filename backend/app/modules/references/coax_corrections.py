"""Исправления ячеек БД.КОАКС и «Коаксиальных кабелей» по документу изготовителя (03.12.2026, сверка #1086).

Владелец 17.10.2026: «документация превыше» — значение из документа изготовителя этой самой детали переписывает
заполненную ячейку, старое значение остаётся в журнале (`maker-docs-over-shop-values`). Файл
`backend/data/cables/coax-reference-corrections.json`:

    {"corrections": [{"base": "coax" | "cab_coax", "match": {"Артикул": "N-111L"} (или {"Марка": "RG-316"}, ключи —
      столбцы строки; без учёта регистра и пробелов; все строки, что подходят), "field": "Частота до, ГГц",
      "old": "8", "new": "11", "source": "страница изготовителя …, открыто 03.12.2026"}]}

Ячейка со старым значением получает новое, в «Источник данных» дописывается «03.12.2026: <поле> «старое» → «новое» —
<источник>». Ячейка уже с новым значением не трогается (второй запуск ничего не меняет); с третьим — остаётся и
печатается: её поменял человек или более поздний документ. Исправление, которое журнал строки уже показывает, второй раз
не пишется: владелец вернул старое значение — так и остаётся. «Марка» и «Провод» сравниваются ключом кабеля генератора
(«RG-316» = «RG316»), остальные столбцы — без учёта регистра и пробелов. Здесь — только проверка файла и правка одной строки;
запись — `application.apply_reference_corrections`, запуск — `load_cables` при каждом обновлении."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from .domain import cable_key

BASES = ("coax", "cab_coax")
SOURCE_COLUMN = "Источник данных"
# Columns that name a cable: matched by the generator's cable key («RG-316» = «RG316» = «rg 316»), as the norm finds it.
CABLE_NAME_COLUMNS = ("Марка", "Провод")


def _folded(value: object) -> str:
    return " ".join(str(value if value is not None else "").casefold().split())


def _same(left: object, right: object) -> bool:
    """Two cell values are the same: equal after trimming, or the same number with a comma or a point («12,4» = «12.4»)."""
    a, b = str(left if left is not None else "").strip(), str(right if right is not None else "").strip()
    if a == b:
        return True
    try:
        return float(a.replace(",", ".")) == float(b.replace(",", "."))
    except ValueError:
        return False


def correction_entries(document: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The checked corrections of the file. Refused: an unknown base, no match, no field, the same old and new value,
    no source, two corrections of one field of the same rows."""
    entries: list[dict[str, Any]] = []
    seen: set[tuple] = set()
    for position, item in enumerate(document.get("corrections") or []):
        where = f"Исправление №{position + 1}"
        base = str(item.get("base") or "").strip()
        if base not in BASES:
            raise ValueError(f"{where}: база «{base}» — нужна coax или cab_coax")
        match = {str(key).strip(): str(value).strip() for key, value in (item.get("match") or {}).items()
                 if str(key).strip() and str(value).strip()}
        field = str(item.get("field") or "").strip()
        source = " ".join(str(item.get("source") or "").split())
        old, new = str(item.get("old") if item.get("old") is not None else "").strip(), str(item.get("new") or "").strip()
        if not match or not field:
            raise ValueError(f"{where}: нужны строка (match) и поле (field)")
        if not new or _same(old, new):
            raise ValueError(f"{where}: новое значение пустое или равно старому")
        if not source:
            raise ValueError(f"{where}: нет источника")
        key = (base, tuple(sorted((name, _folded(value)) for name, value in match.items())), field)
        if key in seen:
            raise ValueError(f"{where}: поле «{field}» этих строк исправляется дважды")
        seen.add(key)
        entries.append({"base": base, "match": match, "field": field, "old": old, "new": new, "source": source})
    return entries


def _match_key(column: str, value: object) -> str:
    return cable_key(value) if column in CABLE_NAME_COLUMNS else _folded(value)


def matches(fields: Mapping[str, Any], entry: Mapping[str, Any]) -> bool:
    return all(_match_key(name, fields.get(name)) == _match_key(name, value) and _match_key(name, value)
               for name, value in entry["match"].items())


def journal_mark(entry: Mapping[str, Any]) -> str:
    """The part of the journal line that names the correction («Частота до, ГГц «8» → «11»»): a row whose
    «Источник данных» has it was corrected once — the owner's later revert is not undone (review #1124)."""
    return f"{entry['field']} «{entry['old']}» → «{entry['new']}»"


# Outcome of one correction on one row (`correction_outcomes`).
WRITTEN, ALREADY, DIFFERS, REVERTED = "written", "already", "differs", "reverted"


def correction_outcomes(fields: Mapping[str, Any], entries: Sequence[Mapping[str, Any]],
                        base: str) -> list[tuple[int, str]]:
    """(entry index, outcome) of every correction of `base` matching the row: «written» — the cell holds the old value
    and the correction was never applied to it; «already» — it holds the new one; «reverted» — the journal shows the
    correction was applied and the cell holds something else (the owner took it back); «differs» — neither."""
    journal = str(fields.get(SOURCE_COLUMN) or "")
    outcomes: list[tuple[int, str]] = []
    for index, entry in enumerate(entries):
        if entry["base"] != base or not matches(fields, entry):
            continue
        current = fields.get(entry["field"])
        if _same(current, entry["new"]):
            outcomes.append((index, ALREADY))
        elif journal_mark(entry) in journal:
            outcomes.append((index, REVERTED))
        elif _same(current, entry["old"]):
            outcomes.append((index, WRITTEN))
        else:
            outcomes.append((index, DIFFERS))
    return outcomes


def correction_changes(fields: Mapping[str, Any], entries: Sequence[Mapping[str, Any]], base: str,
                       day: str) -> tuple[dict[str, str], list[str]]:
    """What the corrections write into one row of `base`: ({column: value}, kept problems). The journal line goes to
    «Источник данных» with the date `day` (ДД.ММ.ГГГГ). A correction the journal shows as applied and since reverted is
    skipped silently."""
    changes: dict[str, str] = {}
    notes: list[str] = []
    kept: list[str] = []
    for index, outcome in correction_outcomes(fields, entries, base):
        entry = entries[index]
        if outcome == DIFFERS:
            label = " / ".join(str(fields.get(name) or "") for name in entry["match"])
            kept.append(f"{label}: «{entry['field']}» = «{fields.get(entry['field']) or ''}», "
                        f"ждали «{entry['old']}» — оставлено")
        elif outcome == WRITTEN:
            changes[entry["field"]] = entry["new"]
            notes.append(f"{day}: {journal_mark(entry)} — {entry['source']}")
    if notes:
        previous = str(fields.get(SOURCE_COLUMN) or "").strip()
        changes[SOURCE_COLUMN] = "; ".join([previous, *notes] if previous else notes)
    return changes, kept
