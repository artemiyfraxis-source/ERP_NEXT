"""Два стандарта типовых дефектов — СТО ФРАК-001-2026 (общие, разд. 4.x) и СТО ФРАК-003-2026 (коаксиальные сборки,
разд. 5.x) — и раздел СТО по коду операции ЭТК — для ссылки «Дефекты и критерии приёмки — по СТО ФРАК-001-2026, разд. 4.3»
в комплекте ТД. Коды разделов и строк двух стандартов не пересекаются (4.x.y / 5.x.y), поэтому плоские ключи однозначны;
обозначение стандарта у раздела — `section_designation()`, у строки — поле `designation`.

Код операции — код карты библиотеки (БД.ОП «Номер»: CUT_WIRE+1strip, PRS_TERMINAL_auto, INS_housing_GX …). Раздел
ищется по правилам сверху вниз, первое совпадение решает; частные правила стоят выше общих префиксов:
- коаксиал — СТО-003: INS_housing_COAX*, PRS_CAP_COAX → 5.6; SDR_COAX* → 5.5; PRS_MHF* → 5.4; PRS_SLEEVE_coax → 5.3;
  CUT_COAX* → 001 4.1 + 003 5.1; STRIP_COAX* → 001 4.2 + 003 5.2; INS_SLEEVE_coax → 001 4.5 + 003 5.7
  FAKRA/HFM: PRS_ и PRS_PIN_coax → 001 4.3 + 003 5.3; STRIP_ → 4.2 + 5.2; SDR_ → 4.4 + 5.5; INS_ → 5.6
  (совмещённые «+strip»/«+crimp» коаксиала добавляют и 5.2/5.3);
- 4.4 «Лужение и пайка» — по подразделам: SDR_tin → 4.4.1, SDR_W_W → 4.4.4, прочая пайка → 4.4
  (общие дефекты 4.4.2 и особенности разъёмов 4.4.3 печатаются вместе);
- маркировка (INS_MARK*, INS_ПМЛ, LASER_MARK, PRINT_MARK*) → 4.6; корпуса, терминалы, фиксаторы, RJ (INS_housing*,
  INS_terminal*, INS_lock, INS_RJ*) → 4.7; стяжки, гофра и нитяной бандаж (INS_стяжки, INS_гофра*, INS_гермоввод, INS_LACE), раскладка на плазе
  (Раскладка), ручная сборка жгута (Handjob) и смотка в бухту (TWIST_BAY) → 4.9; скрутка экрана на станке снятия оболочки
  (TWST_SHILED) — разделка экрана → 4.2; изоляция (HEAT_*, INS_TUT, INS_TUT_long,
  INS_SLEEVE*, INS_WRAP, INS_BRAID, INS_NEYLON, INS_CAP, INS_END_CAP, INS_tape, INS_TAPE*) → 4.5;
- по префиксу: CUT_ → 4.1 (и совмещённые CUT_WIRE+1strip…), STRIP_ → 4.2, PRS_ → 4.3, TWIST/TWST → 4.10,
  MOLD_ / SEAL / PLASM / US_WELD, заливка компаундом (POT_COMPOUND) и уплотнение входа трубкой (INS_SEAL_TUBE) → 4.11,
  PREP_FOLD → 4.12.
ОТК, упаковка и покупка (OTK_*, BOX, BUY) — не операции изготовления: раздела у них нет, и нормоконтроль о них не
предупреждает (`outside_sto`).
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parents[3] / "data"
STO_FILE = DATA_DIR / "sto-frak-001-2026.json"
STO_001 = "СТО ФРАК-001-2026"
STO_003 = "СТО ФРАК-003-2026"
# Реестр стандартов: обозначение → файл; первый — основной (его отдаёт `sto()` без аргумента).
STO_FILES: dict[str, Path] = {STO_001: STO_FILE, STO_003: DATA_DIR / "sto-frak-003-2026.json"}

# Правило: шаблон кода операции → разделы (обозначение стандарта, код раздела) по порядку; первое совпадение решает.
_RULES: tuple[tuple[re.Pattern[str], tuple[tuple[str, str], ...]], ...] = tuple(
    (re.compile(pattern), ((STO_001, sections),) if isinstance(sections, str) else tuple(sections))
    for pattern, sections in (
    (r"(?i)^INS_housing_COAX", ((STO_003, "5.6"),)),
    (r"(?i)^PRS_CAP_COAX$", ((STO_003, "5.6"),)),
    (r"(?i)^SDR_COAX", ((STO_003, "5.5"),)),
    (r"(?i)^PRS_MHF", ((STO_003, "5.4"),)),
    (r"(?i)^PRS_SLEEVE_COAX$", ((STO_003, "5.3"),)),
    (r"(?i)^CUT_COAX", ((STO_001, "4.1"), (STO_003, "5.1"))),
    (r"(?i)^STRIP_COAX", ((STO_001, "4.2"), (STO_003, "5.2"))),
    (r"(?i)^INS_SLEEVE_COAX$", ((STO_001, "4.5"), (STO_003, "5.7"))),
    (r"(?i)^(PRS_(FAKRA|HFM)_|PRS_PIN_coax$)", ((STO_001, "4.3"), (STO_003, "5.3"))),
    (r"(?i)^STRIP_(FAKRA|HFM)", ((STO_001, "4.2"), (STO_003, "5.2"))),
    (r"(?i)^SDR_(FAKRA|HFM)", ((STO_001, "4.4"), (STO_003, "5.5"))),
    (r"(?i)^INS_(FAKRA|HFM)_", ((STO_003, "5.6"),)),
    (r"^SDR_tin$", "4.4.1"),
    (r"^SDR_W_W$", "4.4.4"),
    (r"^SDR_", "4.4"),
    (r"^(INS_MARK|INS_ПМЛ$|LASER_MARK$|PRINT_MARK)", "4.6"),
    (r"^(INS_housing|INS_terminal|INS_lock$|INS_RJ)", "4.7"),
    (r"^(INS_стяжки$|INS_гофра|INS_гермоввод$|INS_LACE$|Раскладка$|Handjob$|TWIST_BAY$)", "4.9"),
    (r"^INS_SEAL_TUBE$", "4.11"),
    (r"^TWST_SHILED$", "4.2"),
    (r"^(HEAT_|INS_TUT(?:_long)?$|INS_SLEEVE|INS_WRAP$|INS_BRAID$|INS_NEYLON$|INS_CAP$|INS_END_CAP$|INS_tape$|INS_TAPE)", "4.5"),
    (r"^CUT_", "4.1"),
    (r"^STRIP_", "4.2"),
    (r"^PRS_", "4.3"),
    (r"^(TWIST|TWST_)", "4.10"),
    (r"^(MOLD_|SEAL$|PLASM$|US_WELD$|POT_COMPOUND$)", "4.11"),
    (r"^PREP_FOLD$", "4.12"),
))
_OUTSIDE_STO = re.compile(r"^(OTK_|BOX$|BUY$)", re.IGNORECASE)


def _designation(doc: str | None) -> str:
    """Обозначение стандарта по короткому имени: «003» / «СТО ФРАК-003-2026» → «СТО ФРАК-003-2026»; None — основной."""
    key = str(doc or "").strip()
    if not key:
        return STO_001
    for designation in STO_FILES:
        if key == designation or key == designation.split("-")[1] or designation.endswith(f"-{key}-2026"):
            return designation
    raise KeyError(key)


@lru_cache(maxsize=None)
def _load(designation: str) -> dict[str, Any]:
    return json.loads(STO_FILES[designation].read_text(encoding="utf-8"))


def sto(doc: str | None = None) -> dict[str, Any]:
    """СТО как есть (читается один раз за процесс); без аргумента — СТО ФРАК-001-2026, иначе «003» / обозначение.
    Неизвестный стандарт — KeyError."""
    return _load(_designation(doc))


def standards() -> list[dict[str, Any]]:
    """Все стандарты реестра по порядку (001, 003)."""
    return [_load(designation) for designation in STO_FILES]


def _walk(sections: list[dict[str, Any]]):
    for section in sections:
        yield section
        yield from _walk(section.get("subsections") or [])


@lru_cache(maxsize=1)
def _titles() -> dict[str, str]:
    return {str(section["code"]): str(section["title"]) for document in standards() for section in _walk(document["sections"])}


@lru_cache(maxsize=1)
def _designations() -> dict[str, str]:
    """Код раздела → обозначение стандарта (коды 4.x и 5.x не пересекаются)."""
    return {str(section["code"]): str(document["designation"])
            for document in standards() for section in _walk(document["sections"])}


def section_designation(section: str) -> str:
    """Обозначение стандарта, которому принадлежит раздел или строка («4.3» / «4.3.14» → 001, «5.5» → 003)."""
    code = str(section)
    found = _designations().get(code)
    if found is not None:
        return found
    parent = code.rsplit(".", 1)[0]
    return _designations().get(parent) or (STO_003 if code.startswith("5.") else STO_001)


@lru_cache(maxsize=1)
def sto_row_codes() -> frozenset[str]:
    """Коды строк обоих СТО («4.3.14», «5.5.2»): к ним привязаны рисунки стандартов (std_figures). Перенесённые и
    упразднённые коды 001 (`moved_codes`, `retired_codes`) сюда не входят."""
    return frozenset(str(row["code"]) for document in standards() for section in _walk(document["sections"])
                     for row in section.get("rows") or [])


def _section_codes(code: str) -> list[str]:
    """Коды разделов СТО (обоих стандартов) для кода операции по порядку; пусто — раздела нет."""
    code = str(code or "").strip()
    if not code:
        return []
    for pattern, sections in _RULES:
        if pattern.search(code):
            found = [section for _doc, section in sections]
            break
    else:
        return []
    coax = bool(_COAX_OP.search(code))
    # Совмещённая операция «CUT_WIRE+1crimp+tin» — резка, опрессовка и лужение в одном: даём все разделы СТО;
    # у коаксиала «+strip»/«+crimp» — ещё и разделы СТО-003.
    for part, pattern, coax_part in _COMBINED:
        if pattern.search(code):
            for extra in (part, coax_part if coax else None):
                if extra and extra not in found:
                    found.append(extra)
    return found


def sto_section(code: str) -> dict[str, Any] | None:
    """{section, title, designation, standards} раздела СТО для кода операции; None — раздела нет.

    `section`/`title` — как раньше, через запятую; `designation` — обозначения через «; »; `standards` — по стандартам:
    [{designation, section, title}] для печати «по СТО …, разд. …»."""
    sections = _section_codes(code)
    if not sections:
        return None
    grouped: dict[str, list[str]] = {}
    for part in sections:
        grouped.setdefault(section_designation(part), []).append(part)
    return {"section": ", ".join(sections), "title": "; ".join(_titles()[part] for part in sections),
            "designation": "; ".join(grouped),
            "standards": [{"designation": designation, "section": ", ".join(parts),
                           "title": "; ".join(_titles()[part] for part in parts)} for designation, parts in grouped.items()]}


@lru_cache(maxsize=1)
def _section_norms() -> dict[str, list[dict[str, str]]]:
    return {str(section["code"]): list(section.get("norms") or [])
            for document in standards() for section in _walk(document["sections"])}


def _clause_items(clauses: str) -> list[str]:
    """«п. 5.5, 5.6 (прил. А, табл. 1)» → [«5.5», «5.6 (прил. А, табл. 1)»]: запятые в скобках не делят."""
    body = re.sub(r"^\s*п\.\s*", "", clauses.strip())
    items, depth, current = [], 0, ""
    for char in body:
        depth += (char == "(") - (char == ")")
        if char == "," and depth == 0:
            items.append(current.strip())
            current = ""
        else:
            current += char
    return [*items, current.strip()] if current.strip() else items


def sto_norms(code: str) -> list[dict[str, str]]:
    """Нормативные требования раздела(ов) СТО для кода операции: [{doc, clauses, subject}].

    Совмещённые коды склеивают нормы своих разделов (документ — один раз, пункты — по порядку без повторов);
    общая пайка (4.4) — нормы 4.4.2 и 4.4.3."""
    sections = _section_codes(code)
    sources = [part for section in sections for part in (("4.4.2", "4.4.3") if section == "4.4" else (section,))]
    merged: dict[str, dict[str, Any]] = {}
    for source in sources:
        for norm in _section_norms().get(source, []):
            entry = merged.setdefault(norm["doc"], {"doc": norm["doc"], "items": [], "subject": norm.get("subject", "")})
            entry["items"].extend(item for item in _clause_items(norm["clauses"]) if item not in entry["items"])
    return [{"doc": entry["doc"], "clauses": "п. " + ", ".join(entry["items"]), "subject": entry["subject"]} for entry in merged.values()]


_COAX_OP = re.compile(r"(?i)(COAX|FAKRA|HFM)")
# (раздел 001, шаблон «+…» в коде, раздел 003 для коаксиала)
_COMBINED = (
    ("4.2", re.compile(r"\+\d*strip", re.IGNORECASE), "5.2"),
    ("4.3", re.compile(r"\+\d*crimp", re.IGNORECASE), "5.3"),
    ("4.4.1", re.compile(r"\+tin\b", re.IGNORECASE), None),
    ("4.6", re.compile(r"\+\d*mark", re.IGNORECASE), None),
)


@lru_cache(maxsize=1)
def _section_rows() -> dict[str, list[dict[str, str]]]:
    """Строки дефектов каждого раздела СТО; раздел с подразделами — строки всех подразделов по порядку.
    Строка несёт `section` и `designation` своего стандарта."""
    found: dict[str, list[dict[str, str]]] = {}

    def walk(sections: list[dict[str, Any]], designation: str) -> list[dict[str, str]]:
        collected: list[dict[str, str]] = []
        for section in sections:
            rows = [{key: str(row.get(key) or "") for key in ("code", "defect", "criterion", "class", "method", "action")}
                    | {"section": str(section["code"]), "designation": designation} for row in section.get("rows") or []]
            rows += walk(section.get("subsections") or [], designation)
            found[str(section["code"])] = rows
            collected += rows
        return collected

    for document in standards():
        walk(document["sections"], str(document["designation"]))
    return found


def sto_defects(codes: list[str]) -> list[dict[str, str]]:
    """Типовые дефекты СТО для операций с этими кодами — список причин брака ОТК (владелец 19.11): разделы по
    `_section_codes` в порядке операций, каждая строка один раз. ОТК, упаковка и покупка разделов не дают."""
    seen: set[str] = set()
    result: list[dict[str, str]] = []
    for code in codes:
        for section in _section_codes(code):
            for row in _section_rows().get(section, []):
                if row["code"] not in seen:
                    seen.add(row["code"])
                    result.append(row)
    return result


def sto_defect(code: str) -> dict[str, str] | None:
    """Строка дефекта СТО по его коду («4.6.16», «5.8.1») из любого стандарта; нет такого — None."""
    code = str(code or "").strip()
    return next((row for rows in _section_rows().values() for row in rows if row["code"] == code), None)


def sto_section_defects(section: str) -> list[dict[str, str]]:
    """Строки дефектов раздела СТО («4.13», «5.8») с подразделами."""
    return list(_section_rows().get(section, []))


def outside_sto(code: str) -> bool:
    """ОТК, упаковка, покупка: СТО их не нормирует, отсутствие раздела — не замечание."""
    return bool(_OUTSIDE_STO.search(str(code or "").strip()))


def _reference(document: dict[str, Any]) -> dict[str, Any]:
    return {"designation": str(document["designation"]), "revision": str(document["revision"]), "title": str(document["title"])}


def sto_reference(codes: list[str] | None = None) -> dict[str, Any]:
    """Ссылка на стандарты. Верхний уровень — СТО-001 (как раньше: designation, revision, title); `standards` — по
    стандартам: обозначение, редакция, название и `sections` — использованные разделы. Без `codes` — все стандарты и все
    их верхние разделы; с кодами операций — только стандарты, разделы которых эти операции применяют."""
    if codes is None:
        grouped = {str(document["designation"]): [str(section["code"]) for section in document["sections"]]
                   for document in standards()}
    else:
        grouped = {}
        for code in codes:
            for section in _section_codes(code):
                used = grouped.setdefault(section_designation(section), [])
                if section not in used:
                    used.append(section)
    grouped = grouped or {STO_001: []}  # операции без разделов: печатный заголовок всё равно называет основной стандарт
    return {**_reference(sto()), "standards": [{**_reference(sto(designation)), "sections": sections}
                                               for designation, sections in grouped.items()]}
