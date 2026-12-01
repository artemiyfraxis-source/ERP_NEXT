"""«КСВН по полосам» разъёма БД.КОАКС (владелец 01.12.2026, вариант А: норма по комплектующим берёт КСВН каждого разъёма
в фактической полосе, а не одно худшее число до его верхней частоты).

Ячейка «КСВН по полосам» — ступенчатая функция из документа изготовителя, JSON-список [{"to_ghz": 1, "vswr": 1.07},
{"to_ghz": 3, "vswr": 1.09}, …]: от 0 до 1 ГГц КСВН ≤ 1,07, выше и до 3 ГГц ≤ 1,09 и т. д.; выше последней границы
разъём не нормирован. Этот формат читает норма полосы (`coax_vswr.vswr_bands` / `connector_bands`, PR #1084).
Изготовитель не публикует (RUICHI SMA-C58P) — аналог того же ряда, пола, исполнения и кабеля у изготовителя, который
публикует (АМЭЛ), по правилам `coax-data-sources`; откуда — в ячейке «КСВН по полосам, источник» («аналог АМЭЛ …»).

Здесь — только запись: проверка ступеней, текст ячейки, загрузка файла `coax-connector-vswr-bands.json`."""

from __future__ import annotations

import json
from typing import Any, Iterable, Mapping, Sequence

VSWR_BANDS_COLUMN = "КСВН по полосам"
VSWR_BANDS_SOURCE_COLUMN = "КСВН по полосам, источник"

Bands = tuple[tuple[float, float], ...]  # ((to_ghz, vswr), …) by to_ghz ascending


def parse_vswr_bands(value: object) -> Bands:
    """The cell (JSON text or a list) → ((to_ghz, vswr), …). Strict: every step {to_ghz > 0, vswr ≥ 1}, each to_ghz
    once; anything else — the whole cell is unreadable, () (never a guess from a part of it)."""
    if isinstance(value, str):
        try:
            value = json.loads(value) if value.strip() else []
        except ValueError:
            return ()
    if not isinstance(value, (list, tuple)):
        return ()
    steps: dict[float, float] = {}
    for item in value:
        if not isinstance(item, Mapping):
            return ()
        try:
            to_ghz, vswr = float(item["to_ghz"]), float(item["vswr"])
        except (KeyError, TypeError, ValueError):
            return ()
        if to_ghz <= 0 or vswr < 1 or to_ghz in steps:
            return ()
        steps[to_ghz] = vswr
    return tuple(sorted(steps.items()))


def _number(value: float) -> int | float:
    return int(value) if float(value).is_integer() else round(float(value), 3)


def bands_text(bands: Iterable[tuple[float, float]]) -> str:
    """((1, 1.07), (3, 1.09)) → '[{"to_ghz": 1, "vswr": 1.07}, {"to_ghz": 3, "vswr": 1.09}]' — what the cell stores."""
    return json.dumps([{"to_ghz": _number(to_ghz), "vswr": _number(vswr)} for to_ghz, vswr in sorted(bands)])


def bands_label(value: object) -> str:
    """The cell for a person: «≤1,07 до 1 ГГц; ≤1,09 до 3 ГГц»; unreadable — ''."""
    def shown(number: float) -> str:
        return f"{number:.3f}".rstrip("0").rstrip(".").replace(".", ",")
    return "; ".join(f"≤{shown(vswr)} до {shown(to_ghz)} ГГц" for to_ghz, vswr in parse_vswr_bands(value))


def _folded(value: object) -> str:
    return " ".join(str(value or "").casefold().split())


# --- the seed file `backend/data/cables/coax-connector-vswr-bands.json` ---

def seed_entries(document: Mapping[str, Any]) -> list[dict[str, Any]]:
    """{"connectors": [{article, cables?: [..], bands: [{to_ghz, vswr}], source}]} → checked entries {article, cables
    (folded; empty — every row of the article), text, source}. Refused: no article, no source, steps the cell would not
    read back (КСВН < 1, f ≤ 0, f twice), an article twice for the same cable."""
    entries: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for position, item in enumerate(document.get("connectors") or []):
        article = " ".join(str(item.get("article") or "").split())
        where = f"Разъём №{position + 1} «{article}»"
        if not article:
            raise ValueError(f"Разъём №{position + 1}: нет артикула")
        source = " ".join(str(item.get("source") or "").split())
        if not source:
            raise ValueError(f"{where}: нет источника")
        bands = parse_vswr_bands(item.get("bands") or [])
        if not bands or len(bands) != len(item.get("bands") or []):
            raise ValueError(f"{where}: полосы КСВН не читаются (КСВН ≥ 1, частота > 0, каждая граница один раз)")
        cables = sorted({_folded(cable) for cable in item.get("cables") or [] if _folded(cable)})
        for cable in cables or [""]:
            if (_folded(article), cable) in seen:
                raise ValueError(f"{where}: повторяется в файле")
            seen.add((_folded(article), cable))
        entries.append({"article": article, "cables": cables, "text": bands_text(bands), "source": source})
    return entries


def seed_changes(fields: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]) -> tuple[dict[str, str], str]:
    """What the seed writes into one БД.КОАКС row: ({column: value}, problem). Only an empty cell is filled; the same
    steps — nothing (the source too, when it is there); other steps — kept, with the problem named (the owner's or a
    later document's value stays)."""
    article = _folded(fields.get("coaxArticle") or fields.get("Артикул"))
    cable = _folded(fields.get("coaxWire") or fields.get("Провод"))
    entry = next((item for item in entries
                  if _folded(item["article"]) == article and (not item["cables"] or cable in item["cables"])), None)
    if entry is None:
        return {}, ""
    current = fields.get(VSWR_BANDS_COLUMN)
    if current in (None, "", []):
        return {VSWR_BANDS_COLUMN: entry["text"], VSWR_BANDS_SOURCE_COLUMN: entry["source"]}, ""
    if parse_vswr_bands(current) == parse_vswr_bands(entry["text"]):
        return ({VSWR_BANDS_SOURCE_COLUMN: entry["source"]}
                if not str(fields.get(VSWR_BANDS_SOURCE_COLUMN) or "").strip() else {}), ""
    return {}, (f"{fields.get('Артикул')} ({fields.get('Провод') or '—'}): в ячейке «{current}», "
                f"в файле «{entry['text']}» — оставлено")
