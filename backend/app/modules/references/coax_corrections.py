"""Исправления ячеек БД.КОАКС и «Коаксиальных кабелей» по документу изготовителя (03.12.2026, сверка #1086).

Владелец 17.10.2026: «документация превыше» — значение из документа изготовителя этой самой детали переписывает
заполненную ячейку, старое значение остаётся в журнале (`maker-docs-over-shop-values`). Файл
`backend/data/cables/coax-reference-corrections.json`:

    {"corrections": [{"base": "coax" | "cab_coax", "match": {"Артикул": "N-111L"} (или {"Марка": "RG-316"}, ключи —
      столбцы строки; без учёта регистра и пробелов; все строки, что подходят), "field": "Частота до, ГГц",
      "old": "8", "new": "11", "source": "страница изготовителя …, открыто 03.12.2026"}]}

Ячейка со старым значением получает новое, в «Источник данных» дописывается «03.12.2026: <поле> «старое» → «новое» —
<источник>». Ячейка уже с новым значением не трогается (второй запуск ничего не меняет); с третьим — остаётся и
печатается: её поменял человек или более поздний документ. Здесь — только проверка файла и правка одной строки;
запись — `application.apply_reference_corrections`, запуск — `load_cables` при каждом обновлении."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

BASES = ("coax", "cab_coax")
SOURCE_COLUMN = "Источник данных"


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


def matches(fields: Mapping[str, Any], entry: Mapping[str, Any]) -> bool:
    return all(_folded(fields.get(name)) == _folded(value) for name, value in entry["match"].items())


def correction_changes(fields: Mapping[str, Any], entries: Sequence[Mapping[str, Any]], base: str,
                       day: str) -> tuple[dict[str, str], list[str]]:
    """What the corrections write into one row of `base`: ({column: value}, kept problems). The journal line goes to
    «Источник данных» with the date `day` (ДД.ММ.ГГГГ)."""
    changes: dict[str, str] = {}
    notes: list[str] = []
    kept: list[str] = []
    for entry in entries:
        if entry["base"] != base or not matches(fields, entry):
            continue
        current = fields.get(entry["field"])
        if _same(current, entry["new"]):
            continue
        label = " / ".join(str(fields.get(name) or "") for name in entry["match"])
        if not _same(current, entry["old"]):
            kept.append(f"{label}: «{entry['field']}» = «{current or ''}», ждали «{entry['old']}» — оставлено")
            continue
        changes[entry["field"]] = entry["new"]
        notes.append(f"{day}: {entry['field']} «{entry['old']}» → «{entry['new']}» — {entry['source']}")
    if notes:
        previous = str(fields.get(SOURCE_COLUMN) or "").strip()
        changes[SOURCE_COLUMN] = "; ".join([previous, *notes] if previous else notes)
    return changes, kept
