"""«КСВН по полосам» разъёма БД.КОАКС (владелец 01.12.2026, вариант А: норма по комплектующим берёт КСВН каждого разъёма
в фактической полосе, а не одно худшее число до его верхней частоты).

Ячейка «КСВН по полосам» — ступенчатая функция из документа изготовителя, JSON-список [{"to_ghz": 1, "vswr": 1.07},
{"to_ghz": 3, "vswr": 1.09}, …]: от 0 до 1 ГГц КСВН ≤ 1,07, выше и до 3 ГГц ≤ 1,09 и т. д.; выше последней границы
разъём не нормирован. Этот формат читает норма полосы (`coax_vswr.vswr_bands` / `connector_bands`, PR #1084).
Изготовитель не публикует (RUICHI SMA-C58P) — аналог того же ряда, пола, исполнения и кабеля у изготовителя, который
публикует (АМЭЛ), по правилам `coax-data-sources`; откуда — в ячейке «КСВН по полосам, источник» («аналог АМЭЛ …»).

Здесь — только запись: проверка ступеней, текст ячейки, загрузка файла `coax-connector-vswr-bands.json`. Читает ступени
один разборщик — `coax_vswr.vswr_bands` (его же берёт норма)."""

from __future__ import annotations

import json
from typing import Any, Iterable, Mapping, Sequence

from .coax_vswr import INSERTION_LOSS_COLUMN, INSERTION_LOSS_SOURCE_COLUMN, insertion_loss_spec, vswr_bands

VSWR_BANDS_COLUMN = "КСВН по полосам"
VSWR_BANDS_SOURCE_COLUMN = "КСВН по полосам, источник"

Bands = tuple[tuple[float, float], ...]  # ((to_ghz, vswr), …) by to_ghz ascending


def parse_vswr_bands(value: object) -> Bands:
    """The steps as the norm reads them — the one shared parser, `coax_vswr.vswr_bands` (lenient: an unreadable step is
    skipped). The editor and the loader read the same steps; `bands_problem` says what was skipped."""
    return vswr_bands(value)


def bands_problem(value: object) -> str:
    """Why a «КСВН по полосам» cell is not a clean step list — the warning for the editor and the refusal for the seed
    file; '' — every step reads (to_ghz > 0, vswr ≥ 1, each to_ghz once). An empty cell has no problem."""
    raw = value
    if isinstance(raw, str):
        if not raw.strip():
            return ""
        try:
            raw = json.loads(raw)
        except ValueError:
            return "не JSON: нужен список ступеней [{\"to_ghz\": …, \"vswr\": …}]"
    if raw in (None, []):
        return ""
    if not isinstance(raw, (list, tuple)):
        return "нужен список ступеней [{\"to_ghz\": …, \"vswr\": …}]"
    tops: list[float] = []
    for number, item in enumerate(raw, start=1):
        try:
            to_ghz, vswr = float(item["to_ghz"]), float(item["vswr"])
        except (KeyError, TypeError, ValueError):
            return f"ступень {number}: нужны to_ghz и vswr числами"
        if to_ghz <= 0 or vswr < 1:
            return f"ступень {number}: частота > 0 и КСВН ≥ 1"
        if to_ghz in tops:
            return f"ступень {number}: граница {to_ghz:g} ГГц повторяется"
        tops.append(to_ghz)
    return ""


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
    """{"connectors": [{article, cables?: [..], bands: [{to_ghz, vswr}], source, insertion_loss?, insertion_loss_source?}]}
    → checked entries {article, cables (folded; empty — every row of the article), text, source, loss: {text, source} |
    None}. Refused: no article, no source, steps the cell would not read back (КСВН < 1, f ≤ 0, f twice), an article
    twice for the same cable, insertion loss that does not read (`coax_vswr.insertion_loss_spec`) or has no source."""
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
        problem = bands_problem(item.get("bands") or [])
        bands = parse_vswr_bands(item.get("bands") or [])
        if problem or not bands:
            raise ValueError(f"{where}: полосы КСВН не читаются — {problem or 'нет ступеней'}")
        cables = sorted({_folded(cable) for cable in item.get("cables") or [] if _folded(cable)})
        for cable in cables or [""]:
            if (_folded(article), cable) in seen:
                raise ValueError(f"{where}: повторяется в файле")
            seen.add((_folded(article), cable))
        loss = None
        if item.get("insertion_loss") is not None:
            loss = insertion_loss_spec(item["insertion_loss"])
            loss_source = " ".join(str(item.get("insertion_loss_source") or "").split())
            if loss is None:
                raise ValueError(f"{where}: вносимые потери не читаются — нужно {{sqrt_k, to_ghz}} или {{steps: [{{to_ghz, db}}]}}")
            if not loss_source:
                raise ValueError(f"{where}: у вносимых потерь нет источника")
            loss = {"text": json.dumps(loss), "source": loss_source}
        entries.append({"article": article, "cables": cables, "text": bands_text(bands), "source": source, "loss": loss})
    return entries


def seed_changes(fields: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]) -> tuple[dict[str, str], str]:
    """What the seed writes into one БД.КОАКС row: ({column: value}, problem). «КСВН по полосам» and «Вносимые потери»
    (when the file gives them) each: only an empty cell is filled; the same value — nothing (the source too, when it is
    there); another value — kept, with the problem named (the owner's or a later document's value stays)."""
    article = _folded(fields.get("coaxArticle") or fields.get("Артикул"))
    cable = _folded(fields.get("coaxWire") or fields.get("Провод"))
    entry = next((item for item in entries
                  if _folded(item["article"]) == article and (not item["cables"] or cable in item["cables"])), None)
    if entry is None:
        return {}, ""
    changes: dict[str, str] = {}
    problems: list[str] = []
    where = f"{fields.get('Артикул')} ({fields.get('Провод') or '—'})"
    for column, source_column, value, source, same in (
            (VSWR_BANDS_COLUMN, VSWR_BANDS_SOURCE_COLUMN, entry["text"], entry["source"],
             lambda current, text: parse_vswr_bands(current) == parse_vswr_bands(text)),
            *(((INSERTION_LOSS_COLUMN, INSERTION_LOSS_SOURCE_COLUMN, entry["loss"]["text"], entry["loss"]["source"],
                lambda current, text: insertion_loss_spec(current) == insertion_loss_spec(text)),)
              if entry.get("loss") else ())):
        current = fields.get(column)
        if current in (None, "", []):
            changes.update({column: value, source_column: source})
        elif same(current, value):
            if not str(fields.get(source_column) or "").strip():
                changes[source_column] = source
        else:
            problems.append(f"{where}: «{column}» в ячейке «{current}», в файле «{value}» — оставлено")
    return changes, "; ".join(problems)
