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
# Слова процесса и наладки: только для осмотра и размеров, и только когда шаг не называет ОТК и приёмку. Электрика
# (прозвонка, изоляция) — всегда ОТК, эти слова к ней не применяются. Сомнение — проверка остаётся в плане ОТК.
# Pull-test — исполнителя лишь когда речь об образце или наладке: на готовом изделии его делает ОТК.
_EXECUTOR_PROCESS = re.compile(
    r"тестов\w*\s+образц|межоперационн|в\s+процессе\s+(?:выполнения|изготовления)\s+парти|выборочн\w*[^.]*\bв\s+парти"
    r"|(?:наладк|настройк)\w*[^.]*(?:образц|пробн)|(?:образц|пробн)\w*[^.]*(?:наладк|настройк)",
    re.IGNORECASE)
_OTK_OWN = re.compile(r"(?<![А-ЯЁа-яё])ОТК(?![А-ЯЁа-яё])|[Пп]риёмк|[Пп]риемк")
# Вид контроля — метка в начале шага ЭТК: заглавные «ВИЗУАЛЬНЫЙ КОНТРОЛЬ (…):». Длинный текст до «:» меткой не считается.
_LABEL = re.compile(r"^\s*([А-ЯЁ][А-ЯЁ\- ]{0,60}?)\s*(?:\([^)]{0,80}\))?\s*:")
_LABEL_VISUAL = re.compile(r"ВИЗУАЛЬН")
_LABEL_DIMENSIONS = re.compile(r"ИНСТРУМЕНТАЛЬН|ИЗМЕРИТЕЛЬН")
# Пункт «размеров» ЭТК про надпись/этикетку/печать — это проверка маркировки, числом его не измерить.
# Слова целиком: «печатная плата», «отпечаток» маркировкой не считаются. В маркировку уходит только пункт БЕЗ допуска.
_MARKING_POINT = re.compile(r"(?<![а-яё])(?:печат(?:ь|и|ью|ей)|этикет\w*|маркиров\w*|надпис\w*|текст(?:ы|ов|а)?|шрифт\w*|читаем\w*)(?![а-яё])",
                            re.IGNORECASE)
_TITLE_LIMIT = 90
_MAGNIFIER = re.compile(r"^лупа(?:\s+изм\.?)?(?:\s*(\d+)\s*[×xх])?\s*(?:\(.*\))?$", re.IGNORECASE)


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


def _title(text: str, taken: set[str]) -> str:
    """Название строки одного размера — шаг ЭТК без допуска, впереди «Размер:»; одинаковые различаются номером."""
    text = " ".join(text.split())
    if len(text) > _TITLE_LIMIT:
        text = text[:_TITLE_LIMIT].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    title = f"Размер: {text}" if text else "Размер"
    candidate, number = title, 1
    while candidate in taken:
        number += 1
        candidate = f"{title} ({number})"
    taken.add(candidate)
    return candidate


def _source(*parts: str) -> str:
    return "; ".join(part for part in parts if part)


def _points(items: Sequence[Mapping[str, Any]]) -> list[str]:
    """Пункты ОТК: один шаг ЭТК — один пункт (по «;» не режется), одинаковый контроль двух концов сборки — один раз."""
    return list(dict.fromkeys(text for text in (_item_text(item) for item in items) if text))


def is_executor_control(text: str, *, electrical: bool = False) -> bool:
    """Контроль исполнителя; `electrical` — прозвонка/изоляция: только прежние слова (исполнитель, пробные образцы…)."""
    if _EXECUTOR.search(text):
        return True
    return not electrical and bool(_EXECUTOR_PROCESS.search(text)) and not _OTK_OWN.search(text)


def _control_label(item: Mapping[str, Any]) -> str:
    """Короткое имя вида контроля в начале шага («ВИЗУАЛЬНЫЙ КОНТРОЛЬ (…):»); иначе пусто — шаг остаётся где был."""
    match = _LABEL.match(str(item.get("text") or ""))
    return match[1] if match and "КОНТРОЛЬ" in match[1] else ""


def _regroup(visual: Sequence[Mapping[str, Any]], dimensions: Sequence[Mapping[str, Any]]):
    """Шаги осмотра и размеров ЭТК → (осмотр, размеры) по метке вида контроля в тексте шага; без метки — как было."""
    both = [("visual", item) for item in visual] + [("dimensions", item) for item in dimensions]
    out: dict[str, list[Mapping[str, Any]]] = {"visual": [], "dimensions": []}
    for kind, item in both:
        label = _control_label(item)
        if _LABEL_VISUAL.search(label):
            kind = "visual"
        elif _LABEL_DIMENSIONS.search(label):
            kind = "dimensions"
        out[kind].append(item)
    return out["visual"], out["dimensions"]


def instruments(tools: Sequence[str]) -> list[str]:
    """Чем меряют: без «Визуально», без повторов; из луп остаётся самая сильная («Лупа 4×», «Лупа» → «Лупа 10×»)."""
    found: list[str] = []
    best: tuple[int, str] | None = None
    for tool in dict.fromkeys(str(tool).strip() for tool in tools):
        if not tool or tool.casefold() in ("визуально", "визуальный", "—"):
            continue
        magnifier = _MAGNIFIER.match(tool)
        if magnifier is None:
            found.append(tool)
        elif best is None or int(magnifier[1] or 0) > best[0]:
            best = (int(magnifier[1] or 0), tool)
    return ([best[1]] if best else []) + found


def _split(items: Sequence[Mapping[str, Any]], electrical: bool = False) -> tuple[list[Mapping[str, Any]], list[str]]:
    """Шаги ЭТК → (шаги для ОТК, пункты контроля исполнителя)."""
    flags = [(item, is_executor_control(_item_text(item), electrical=electrical)) for item in items]
    otk = [item for item, own in flags if not own]
    executor = [item for item, own in flags if own]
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
    tools = ", ".join(instruments(plan.get("tools") or ())) if plan else "ВАЦ (S11, S22)"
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


def checklist_points(facts: ChecklistFacts, stored: Sequence[str] = ()) -> ChecklistPoints:
    """Пункты для карточки изделия: те же, из которых собран критерий строки (`criterion` = пункты через «; »).
    `stored` — критерии/пункты строк уже записанной попытки: у изделия с открытой или решённой попыткой строки
    остаются прежними, и то, что среди них есть, во «Контроле исполнителя» не повторяется."""
    rows, executor = _rows(facts)
    executor = [point for point in executor if not any(point in text for text in stored)]
    several = {kind for kind in {row["kind"] for row in rows} if sum(1 for row in rows if row["kind"] == kind) > 1}
    # У вида с несколькими строками (по строке на размер) пункты — у самой строки: критерий строки и есть её пункт.
    return ChecklistPoints({row["kind"]: list(row.get("points") or [row["criterion"]]) for row in rows
                            if row["kind"] not in several}, executor)


def _rows(facts: ChecklistFacts) -> tuple[list[dict[str, Any]], list[str]]:
    plans = {str(check.get("kind")): check for check in facts.checks if isinstance(check, Mapping)}
    rows: list[dict[str, Any]] = []
    executor: list[str] = []

    def otk_items(items: Sequence[Mapping[str, Any]], electrical: bool = False) -> list[Mapping[str, Any]]:
        kept, own = _split(items, electrical)
        executor.extend(own)
        return kept

    visual, dimensions = plans.get("visual"), plans.get("dimensions")
    visual_steps, dimension_steps = _regroup(list((visual or {}).get("items") or ()),
                                             list((dimensions or {}).get("items") or ()))
    if visual is None and visual_steps:
        visual = {"items": visual_steps}
    if visual is not None:
        items = otk_items(visual_steps)
        points = _points(items) or ["без типовых дефектов операций по СТО"]
        rows.append(dict(kind="visual", title="Внешний осмотр", criterion="; ".join(points), points=points,
                         source=_source(_operations(items), str(visual.get("method") or "")),
                         tools=", ".join(instruments(visual.get("tools") or ())) or "—", required=True))

    items = otk_items(dimension_steps)
    marking_points = [item for item in items if not str(item.get("tolerance") or "").strip()
                      and not _LABEL_DIMENSIONS.search(_control_label(item))
                      and _MARKING_POINT.search(str(item.get("text") or ""))]
    items = [item for item in items if item not in marking_points]
    # «Измерить» без допуска в тексте, но с меткой «ИНСТРУМЕНТАЛЬНЫЙ КОНТРОЛЬ», — тоже измеряемый пункт; проверка не теряется.
    measured = [item for item in items if str(item.get("tolerance") or "").strip()
                or _LABEL_DIMENSIONS.search(_control_label(item))]
    # План размеров без шагов ЭТК вовсе или с шагами без допуска — строка «норма не установлена» (порог не придумывается);
    # а если все его шаги ушли в осмотр, к исполнителю или в маркировку, строки без нормы нет.
    unnormed = dimensions is not None and (bool(items) or not (dimensions.get("items") or ()) and not marking_points)
    dimension_tools = ", ".join(instruments((dimensions or {}).get("tools") or ())) or "рулетка, линейка, штангенциркуль"
    dimension_source = _source("КД", _operations(items), str((dimensions or {}).get("method") or ""))
    if measured:
        # Один допуск — одна строка и одно измеренное число: «мм» одного поля на 9 пунктов не говорит, что измерено.
        titles: set[str] = set()
        by_point: dict[str, Mapping[str, Any]] = {}
        for item in measured:
            if _item_text(item):
                by_point.setdefault(_item_text(item), item)
        for point, item in by_point.items():
            shown = point.replace("; ", ", ")
            rows.append(dict(kind="dimensions", title=_title(str(item.get("text") or ""), titles), criterion=shown,
                             points=[shown], source=dimension_source, tools=dimension_tools, required=True))
    elif facts.length_mm or unnormed:
        points = [f"длина {number_text(facts.length_mm, 0)} мм, допуск по КД"] if facts.length_mm else [NO_NORM]
        rows.append(dict(kind="dimensions", title="Размеры", criterion="; ".join(points), points=points,
                         source=dimension_source, tools=dimension_tools, required=True))

    if facts.marks or facts.factory_number or marking_points:
        texts = [str(mark.get("text") or "").strip() for mark in facts.marks if str(mark.get("text") or "").strip()]
        parts = ([f"заводской номер {facts.factory_number} на этикетке, читается"] if facts.factory_number else [])
        parts += [f"надпись «{text}» по ЭТК, читается" for text in dict.fromkeys(texts) if "{№" not in text]
        parts += _points(marking_points)
        parts = parts or ["метки по ЭТК, читаются"]
        rows.append(dict(kind="marking", title="Маркировка", criterion="; ".join(parts), points=parts,
                         source=_operations([*facts.marks, *marking_points]) or "ЭТК",
                         tools="скан QR этикетки" if facts.factory_number else "—", required=True))

    vswr = _vswr_row(facts, plans.get("vswr"))
    if vswr is not None:
        rows.append(vswr)

    continuity = plans.get("continuity")
    if continuity is not None:
        items = otk_items(list(continuity.get("items") or ()), electrical=True)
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
