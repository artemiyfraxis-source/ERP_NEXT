"""Чек-лист ОТК изделия по типу сборки и материалам (план ОТК v2 §1, таблица «Чек-лист»).

Чистая функция: на входе — что сервер уже вывел из закреплённой ревизии ЭТК задания (`workflows/qc_plan_api.py`: шаги
«Контроль» операций и разделы СТО ФРАК-001, коаксиальная сборка и «Контроль КСВН» с нормой, метки, «Паспорт по ВАЦ»),
на выходе — строки проверки изделия с критерием и основанием. Порог, которого нет в источнике, не придумывается:
строка говорит «норма не установлена». Прозвонка у коаксиальной сборки — только когда КСВН не меряется (708К.: нет
переходов к ВАЦ); сопротивление изоляции — только когда его требует шаг ЭТК (по КД); паспорт выпускается при «Годен».
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import re
from typing import Any

from .qc_items import ReviewCheck

NO_NORM = "норма не установлена"
_INSULATION = re.compile(r"изоляц", re.IGNORECASE)
_OPERATION_NUMBER = re.compile(r"^\s*(\d+)\.")
# Контроль самого исполнителя в операции (пробные образцы, «исполнителем — 100 %», «через каждые 50 шт.», первая сборка
# партии): ОТК его не повторяет на готовом изделии — в чек-лист он не входит, окно показывает его справочно.
_EXECUTOR = re.compile(r"исполнител|пробн(?!ик)|тестов\w*\s+рез|через\s+кажд|на\s+первой\s+сборке", re.IGNORECASE)


@dataclass(frozen=True)
class ChecklistFacts:
    """`checks` — проверки плана ОТК задания (`qc_plan`: kind, title, method, tools, items[operation, text, tolerance]);
    `vswr` — ход/норма КСВН плана (mode, every, norm_vswr_max, band_mhz, norm_status, norm_reason) и основание нормы
    (`basis`, `source`); `marks` — метки ЭТК [{operation, text}]; `length_mm` — длина сборки из ЭТК резки."""
    checks: Sequence[Mapping[str, Any]] = ()
    coax: bool = False
    vswr: Mapping[str, Any] | None = None
    position: int = 1
    marks: Sequence[Mapping[str, Any]] = ()
    factory_number: str | None = None
    passport: bool = False
    length_mm: Any = None
    # «Контроль ОТК» (владелец 03.12.2026): изделие — образец выборки, «каждое изделие» или задание на сплошном
    # контроле; False — изделие принимается по выборке и на ВАЦ не меряется.
    otk_sample: bool = True


def number_text(value: Any, digits: int = 2) -> str:
    """1.99 → «1,99»; 12400 → «12 400» (как на экранах ERP)."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value or "")
    if digits == 0 or number == int(number):
        return f"{int(round(number)):,}".replace(",", " ")
    return f"{number:.{digits}f}".rstrip("0").rstrip(".").replace(".", ",")


def _band(band: Any) -> str:
    if not isinstance(band, (list, tuple)) or len(band) != 2 or band[0] is None or band[1] is None:
        return ""
    return f" в полосе {number_text(band[0], 0)}–{number_text(band[1], 0)} МГц"


def _operations(items: Sequence[Mapping[str, Any]]) -> str:
    numbers = []
    for item in items:
        match = _OPERATION_NUMBER.match(str(item.get("operation") or ""))
        if match and match[1] not in numbers:
            numbers.append(match[1])
    return f"ЭТК оп. {', '.join(numbers)}" if numbers else ""


def _source(*parts: str) -> str:
    return "; ".join(part for part in parts if part)


def _points(items: Sequence[Mapping[str, Any]]) -> list[str]:
    """Пункты ОТК: один шаг ЭТК — один пункт (по «;» не режется), одинаковый контроль двух концов сборки — один раз."""
    return list(dict.fromkeys(text for text in (_item_text(item) for item in items) if text))


def is_executor_control(text: str) -> bool:
    return bool(_EXECUTOR.search(text))


def _split(items: Sequence[Mapping[str, Any]]) -> tuple[list[Mapping[str, Any]], list[str]]:
    """Шаги ЭТК → (шаги для ОТК, пункты контроля исполнителя)."""
    otk = [item for item in items if not is_executor_control(_item_text(item))]
    executor = [item for item in items if is_executor_control(_item_text(item))]
    return otk, _points(executor)


def _item_text(item: Mapping[str, Any]) -> str:
    text, tolerance = str(item.get("text") or "").strip(), str(item.get("tolerance") or "").strip()
    return f"{text} {tolerance}".strip() if tolerance and tolerance not in text else text


def _vswr_row(facts: ChecklistFacts, plan: Mapping[str, Any] | None) -> dict[str, Any] | None:
    vswr = facts.vswr
    if not facts.coax or not isinstance(vswr, Mapping):
        return None
    mode = vswr.get("mode")
    source = _source(str(vswr.get("basis") or ""), "СТО ФРАК-002-2026 п. 13.3")
    if mode == "none":
        return dict(kind="vswr", title="КСВН", criterion="не проверять (ЭТК: «Контроль КСВН» — не проверять)",
                    source=_source("ЭТК", str(vswr.get("basis") or "")), tools="—", required=False)
    if not facts.otk_sample:
        return dict(kind="vswr", title="КСВН", criterion="вне выборки — не меряется",
                    source="ЭТК «Контроль ОТК»", tools="—", required=False)
    if mode == "sample":
        every = int(vswr.get("every") or 50)
        if (facts.position - 1) % every != 0:
            return dict(kind="vswr", title="КСВН", criterion=f"вне выборки 1 из {every} — не меряется",
                        source="ЭТК «Контроль КСВН»", tools="—", required=False)
    norm = vswr.get("norm_vswr_max")
    if vswr.get("norm_status") == "ok" and norm is not None:
        criterion = f"≤ {number_text(norm)}{_band(vswr.get('band_mhz'))}"
        if vswr.get("source") == "customer":
            source = _source("норма заказчика из КД", source)
    else:
        reason = str(vswr.get("norm_reason") or "").strip()
        criterion = NO_NORM + (f" ({reason})" if reason else "")
    tools = ", ".join(plan.get("tools") or ()) if plan else "ВАЦ (S11, S22)"
    return dict(kind="vswr", title="КСВН", criterion=criterion, source=source, tools=tools or "ВАЦ", required=True)


@dataclass(frozen=True)
class ChecklistPoints:
    """Пункты проверок для окна ОТК: `by_kind` — что смотрит ОТК (по виду проверки), `executor` — контроль исполнителя
    в операциях ЭТК (ОТК не повторяет, окно показывает справочно)."""
    by_kind: Mapping[str, list[str]]
    executor: list[str]


def build_checklist(facts: ChecklistFacts) -> tuple[ReviewCheck, ...]:
    """Строки ОТК изделия по порядку: осмотр, размеры, маркировка, КСВН, прозвонка, изоляция, паспорт."""
    rows, _executor = _rows(facts)
    return tuple(ReviewCheck(position=index, **{key: value for key, value in row.items() if key != "points"})
                 for index, row in enumerate(rows, 1))


def checklist_points(facts: ChecklistFacts) -> ChecklistPoints:
    """Пункты для карточки изделия: те же, из которых собран критерий строки (`criterion` = пункты через «; »)."""
    rows, executor = _rows(facts)
    return ChecklistPoints({row["kind"]: list(row.get("points") or [row["criterion"]]) for row in rows}, executor)


def _rows(facts: ChecklistFacts) -> tuple[list[dict[str, Any]], list[str]]:
    plans = {str(check.get("kind")): check for check in facts.checks if isinstance(check, Mapping)}
    rows: list[dict[str, Any]] = []
    executor: list[str] = []

    def otk_items(items: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
        kept, own = _split(items)
        executor.extend(own)
        return kept

    visual = plans.get("visual")
    if visual is not None:
        items = otk_items(list(visual.get("items") or ()))
        points = _points(items) or ["без типовых дефектов операций по СТО"]
        rows.append(dict(kind="visual", title="Внешний осмотр", criterion="; ".join(points), points=points,
                         source=_source(_operations(items), str(visual.get("method") or "")),
                         tools=", ".join(visual.get("tools") or ()) or "визуально", required=True))

    dimensions = plans.get("dimensions")
    if dimensions is not None or facts.length_mm:
        items = otk_items(list((dimensions or {}).get("items") or ()))
        measured = [item for item in items if str(item.get("tolerance") or "").strip()]
        if measured:
            points = _points(measured)
        elif facts.length_mm:
            points = [f"длина {number_text(facts.length_mm, 0)} мм, допуск по КД"]
        else:
            points = [NO_NORM]
        rows.append(dict(kind="dimensions", title="Размеры", criterion="; ".join(points), points=points,
                         source=_source("КД", _operations(items), str((dimensions or {}).get("method") or "")),
                         tools=", ".join((dimensions or {}).get("tools") or ()) or "рулетка, линейка, штангенциркуль",
                         required=True))

    if facts.marks or facts.factory_number:
        texts = [str(mark.get("text") or "").strip() for mark in facts.marks if str(mark.get("text") or "").strip()]
        parts = ([f"заводской номер {facts.factory_number} на этикетке, читается"] if facts.factory_number else [])
        parts += [text for text in dict.fromkeys(texts) if "{№" not in text]
        parts = parts or ["метки по ЭТК, читаются"]
        rows.append(dict(kind="marking", title="Маркировка", criterion="; ".join(parts), points=parts,
                         source=_operations(facts.marks) or "ЭТК",
                         tools="скан QR этикетки" if facts.factory_number else "визуально", required=True))

    vswr = _vswr_row(facts, plans.get("vswr"))
    if vswr is not None:
        rows.append(vswr)

    continuity = plans.get("continuity")
    if continuity is not None:
        items = otk_items(list(continuity.get("items") or ()))
        circuits = [item for item in items if not _INSULATION.search(_item_text(item))]
        insulation = [item for item in items if _INSULATION.search(_item_text(item))]
        measures_vswr = vswr is not None and vswr["required"]
        if not facts.coax or not measures_vswr:
            default = ("центр и экран без обрыва и замыкания" if facts.coax
                       else "все цепи по таблице соединений КД, без обрывов и замыканий")
            points = _points(circuits) or [default]
            rows.append(dict(kind="continuity", title="Прозвонка" if facts.coax else "Прозвонка цепей",
                             criterion="; ".join(points), points=points,
                             source=_source("КД (Э4)" if not facts.coax else "", _operations(circuits),
                                            str(continuity.get("method") or "")),
                             tools="мультиметр", required=True))
        if insulation:
            rows.append(dict(kind="insulation", title="Сопротивление изоляции",
                             criterion="; ".join(_points(insulation)), points=_points(insulation),
                             source=_source("КД", _operations(insulation)), tools="мегаомметр", required=True))

    if facts.passport:
        rows.append(dict(kind="passport", title="Паспорт", criterion="PDF по ВАЦ на изделие",
                         source="ЭТК «Паспорт по ВАЦ»", tools="—", required=False))

    return rows, list(dict.fromkeys(executor))
