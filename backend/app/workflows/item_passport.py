"""Паспорт любого изделия, принятого ОТК (владелец 03.12.2026: «всё, что сделали, должно получить номер и типа паспорт»).

До сих пор паспорт получала только коаксиальная сборка с замером КСВН (`coax_vswr_api.passport_data`). Здесь — один
диспетчер для «Паспорта» (JSON), PDF, печати, реестра «Паспорта» и электронного паспорта (`serial_passport`):

- коаксиальная сборка (ЭТК с `build_config.coax` или нормой КСВН; изделие с замером КСВН — всегда), у которой есть
  замер КСВН изделия или — вне выборки «1 из N» — результаты выборки партии, а также ещё не принятая ОТК сборка —
  прежний паспорт сборки (`kind: "coax"`), теперь с таблицей чек-листа ОТК в разделе 3;
- любое другое изделие (жгут, провод, сборка с «Контроль КСВН: не проверять», сборка, принятая без замера) — паспорт
  изделия (`kind: "item"`, `item_passport_data`): тот же верх JSON (`product`, `etk`, `certificate`, `checks` = [],
  `checklist`, `acceptance`, `approval`, `inspector`, `inspected_at`) и технические данные из ЭТК (`technical`).

Чек-лист раздела 3 — строки последней принятой попытки ОТК изделия (`QcReview.checks`: обязательные, без «Паспорт» и
без КСВН — у замера свои строки), а у изделия, принятого партией (коробкой), — строки чек-листа ЭТК с «Годно» и строка
«Приёмка партией: коробка ОТК …, дата». Технические данные — только то, что есть в ЭТК: ничего не придумывается.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select

from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.qc_items import (SAMPLE_MODES, QcReview, ReviewState, VswrWitness, accepted_by_batch,
                                             conceded, item_witness, latest_reviews)
from app.modules.production.traceability import SerialStatus
from app.modules.techcards.etk_builder import otk_control
from app.shared.clock import SHOP_TZ
from app.workflows.coax_passport_archive import (
    ITEM, accepted_by_otk, issued_pdf, otk_accepted_status, passport_basis, passport_file_name, printed_as_issued,
)
from app.workflows.coax_passport_form import made_on
from app.workflows.coax_passport_pdf import technical_cells
from app.workflows.coax_vswr_api import (
    NO_MEASUREMENT,
    NORM_KEY,
    _customer,
    coax_config,
    otk_head,
    passport_data,
)

COAX = "coax"
BATCH = "batch"   # паспорт на партию (`batch_passport.py`)
NOT_ACCEPTED = "Паспорт выдаётся после приёмки ОТК"
# Строки чек-листа, которых в таблице паспорта нет: «Паспорт» — сам документ; КСВН — у замера свои строки итога.
SKIPPED_KINDS = frozenset({"passport", "vswr"})
RESULTS = {"ok": "pass", "fail": "fail"}
_NUMBER_TEMPLATE = "{№"


def _local(moment: datetime | None) -> datetime | None:
    """Время решения ОТК по времени цеха; SQLite отдаёт время без пояса — оно уже время цеха (`shop_now`)."""
    if moment is None:
        return None
    return moment.astimezone(SHOP_TZ) if moment.tzinfo is not None else moment


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _number(value: Any) -> str:
    try:
        number = float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return ""
    if number <= 0:
        return ""
    return f"{number:.0f}" if number == int(number) else f"{number:g}".replace(".", ",")


# --- чек-лист ОТК ----------------------------------------------------------------------------------------------------


def instrument_tool(instrument) -> str:
    """Средство контроля строки чек-листа: наименование СИ и заводской №; инвентарный номер — внутренний, не печатается."""
    if instrument is None:
        return ""
    name = _text(getattr(instrument, "name", ""))
    serial = _text(getattr(instrument, "serial_number", ""))
    return f"{name}, зав. № {serial}" if name and serial else name


def review_rows(review: QcReview, instruments: Mapping[UUID, Any]) -> list[dict[str, Any]]:
    """Строки таблицы чек-листа из принятой попытки ОТК изделия: обязательные, без «Паспорт» и КСВН."""
    rows = []
    for check in review.checks:
        if not check.required or check.kind in SKIPPED_KINDS:
            continue
        tool = instrument_tool(instruments.get(check.instrument_id)) if check.instrument_id else ""
        # Размер записан числом без прибора (владелец 28.12.2026): средство из ЭТК за использованное не выдаём.
        planned = "" if check.kind == "dimensions" and check.result == "ok" else _text(check.tools)
        rows.append({"kind": check.kind, "title": check.title, "criterion": check.criterion,
                     "result": RESULTS.get(check.result or ""), "value": check.value,
                     "tool": tool or planned or "—"})
    return rows


def batch_rows(checklist: Sequence[Any]) -> list[dict[str, Any]]:
    """Строки чек-листа ЭТК изделия, принятого партией: решение коробки «годно» — у каждой обязательной строки."""
    return [{"kind": check.kind, "title": check.title, "criterion": check.criterion, "result": "pass", "value": "",
             "tool": _text(check.tools) or "—"}
            for check in checklist if check.required and check.kind not in SKIPPED_KINDS]


def _user_name(uow, user_id: UUID | None) -> str:
    if user_id is None:
        return ""
    row = uow.session.scalar(select(IdentityUserRow).where(IdentityUserRow.id == user_id))
    return _text(row.name) if row is not None else ""


def concession_facts(review: QcReview) -> dict[str, Any]:
    """Решение «использовать как есть» для паспорта (QUALITY-05): № решения о несоответствии, основание, кто и когда
    решил, отклонение (характер и место дефекта из решения ОТК «Брак»)."""
    defect = "; ".join(part for part in (_text(review.defect_character), _text(review.defect_description)) if part)
    return {"defect_number": _text(review.defect_number), "act_reference": _text(review.act_reference),
            "disposed_by": _text(review.disposed_by), "disposed_at": _iso(_local(review.disposed_at)), "defect": defect}


def box_concession_facts(inspection, decision) -> dict[str, Any]:
    """`concession_facts` изделия, допущенного «как есть» по браку коробки (коробка C, `qc.concessions`): № брака и
    отклонение — из проверки, забраковавшей изделие, основание, кто и когда — из решения по браку."""
    defect = "; ".join(part for part in (_text(inspection.defect_character), _text(inspection.defect_description)) if part)
    return {"defect_number": _text(inspection.defect_number), "act_reference": _text(decision.act_reference),
            "disposed_by": _text(decision.decided_by), "disposed_at": _iso(_local(decision.decided_at)), "defect": defect}


def acceptance_of(uow_factory: Callable[[], Any], techcards_factory, refs_factory, task, serial,
                  now: datetime) -> dict[str, Any] | None:
    """Приёмка изделия ОТК: {mode: items | batch, review_id | box, decided_at, inspector, checklist}. По изделиям — его
    последняя попытка ОТК с окончательным «годным» решением (паспорт печатается сразу после «Годен», коробка может ещё
    ждать остальные изделия; в архив он ляжет после приёмки коробки — `issued_pdf`). Партией — коробка ОТК, которой
    изделие принято («Принято ОТК» / «Сдано на ГП»). Не принято — None."""
    if serial is None:
        return None
    with uow_factory() as uow:
        review = latest_reviews(list(uow.qc_reviews.for_serial(serial.id))).get(serial.id)
        # «Использовать как есть» — приёмка и пока коробка не закрыта (изделие ещё «Брак»): паспорт — со строкой допуска,
        # а не лист «требованиям не соответствует» (QUALITY-05).
        if (review is not None and review.final and review.accepted_outcome
                and (serial.status.value != "Брак" or conceded(review))):
            instruments = {check.instrument_id: uow.instruments.get(check.instrument_id)
                           for check in review.checks if check.instrument_id}
            result = {"mode": "items", "review_id": str(review.id), "attempt": review.attempt,
                      "decided_at": _iso(_local(review.decided_at)), "inspector": _text(review.inspector_name),
                      "checklist": review_rows(review, instruments)}
            if review.state is ReviewState.REJECTED:
                # «Использовать как есть»: изделие допущено решением о несоответствии, а не соответствием чертежу.
                result["concession"] = concession_facts(review)
            return result
        if not otk_accepted_status(serial.status.value, serial.current_box_id is not None) or serial.current_box_id is None:
            return None
        inspection = uow.qc.by_box(serial.current_box_id)
        box = uow.boxes.get(serial.current_box_id) if inspection is not None else None
        inspector = _user_name(uow, inspection.inspector_id) if inspection is not None else ""
        conceded_box = uow.qc.concessions([serial.id]).get(serial.id)
    if inspection is None or box is None:
        return None
    from .qc_items_api import _checklist
    from .qc_plan_api import build_plan

    plan, context = build_plan(task, now, uow_factory, techcards_factory, refs_factory)
    return {"mode": "batch", "box": {"id": str(box.id), "number": box.number, "code": box.code},
            "decided_at": _iso(_local(inspection.inspected_at)), "inspector": inspector,
            "checklist": batch_rows(_checklist(plan, context, serial)),
            # Допущено «как есть» по браку коробки: соответствие в части отклонения не подтверждается, как у допуска
            # изделия.
            **({"concession": box_concession_facts(*conceded_box)} if conceded_box is not None else {})}


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat() if moment is not None else None


# --- технические данные из ЭТК ----------------------------------------------------------------------------------------


def _operations(document: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [operation for operation in document.get("operations") or () if isinstance(operation, Mapping)]


def _connectors(document: Mapping[str, Any]) -> list[dict[str, str]]:
    """Соединители изделия: узлы топологии ЭТК (`conn`, по сторонам), без сростков и свободных концов; топологии нет —
    артикулы соединителей операций."""
    topology = document.get("topology") if isinstance(document.get("topology"), Mapping) else {}
    seen: list[tuple[str, str]] = []
    for node in topology.get("nodes") or ():
        if not isinstance(node, Mapping) or node.get("kind") in ("splice", "free") or node.get("id") == "Сростки":
            continue
        connector = _text(node.get("conn"))
        if not connector or connector == "Свободный конец":
            continue
        key = (_text(node.get("side")), connector)
        if key not in seen:
            seen.append(key)
    if not seen:
        for operation in _operations(document):
            connector = _text(operation.get("connector_article"))
            if connector and ("", connector) not in seen:
                seen.append(("", connector))
    return [{"label": f"Сторона {side}" if side else "Соединитель", "value": connector} for side, connector in seen]


def _wires(document: Mapping[str, Any]) -> list[dict[str, str]]:
    """Провода и кабели по рёбрам топологии ЭТК: «марка — N × L мм», одинаковые (марка, длина) — одной строкой."""
    topology = document.get("topology") if isinstance(document.get("topology"), Mapping) else {}
    counted: dict[tuple[str, str], float] = {}
    for edge in topology.get("edges") or ():
        if not isinstance(edge, Mapping):
            continue
        names = [_text(wire) for wire in edge.get("wires") or () if _text(wire)]
        if not names:
            continue
        single = len(names) == 1
        length = _number(edge.get("length")) if single else ""
        for name in names:
            key = (name, length)
            try:
                count = float(edge.get("count") or 0) if single else 0.0
            except (TypeError, ValueError):
                count = 0.0
            counted[key] = counted.get(key, 0.0) + count
    rows = []
    for (name, length), count in counted.items():
        amount = f"{count:g}".replace(".", ",") if count > 0 else ""
        tail = (f"{amount} × {length} мм" if amount and length else f"{amount} шт" if amount
                else f"{length} мм" if length else "")
        rows.append({"label": "Провод", "value": f"{name} — {tail}" if tail else name})
    return rows


def _marks(document: Mapping[str, Any], serial_on_item: bool) -> list[dict[str, str]]:
    texts: list[str] = []
    for operation in _operations(document):
        fields = operation.get("fields") if isinstance(operation.get("fields"), Mapping) else {}
        for mark in fields.get("marks") or ():
            text = _text(mark.get("text")) if isinstance(mark, Mapping) else ""
            if text and _NUMBER_TEMPLATE not in text and text not in texts:
                texts.append(text)
    rows = [{"label": "Заводской номер", "value": "на этикетке изделия"}] if serial_on_item else []
    return rows + [{"label": "Метка", "value": text} for text in texts]


def _length_mm(document: Mapping[str, Any]) -> str:
    config = document.get("build_config") if isinstance(document.get("build_config"), Mapping) else {}
    coax = config.get("coax") if isinstance(config.get("coax"), Mapping) else {}
    return _number(coax.get("finishedLength") or coax.get("cableLength"))


def technical_groups(document: Mapping[str, Any], name: str, *, serial_on_item: bool = False,
                     coax: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    """Раздел 2 паспорта изделия группами [{title, rows: [{label, value}]}] — только то, что есть в ЭТК; пустых строк
    и групп нет. Коаксиальная сборка без замера (`coax` — её паспорт сборки) — клетки сборки, соединителей и кабеля без
    норм КСВН и затухания."""
    groups: list[dict[str, Any]] = []
    if coax is not None:
        cells = technical_cells({**coax, "norm": {}})
        for title, rows in cells.items():
            values = [{"label": label, "value": value} for label, value, _bold in rows if _text(value)]
            if values:
                groups.append({"title": title, "rows": values})
        marks = _marks(document, serial_on_item)
        if marks:
            groups.append({"title": "Маркировка", "rows": marks})
        return groups
    # Наименование уже в разделе 1 — в разделе 2 группа «Изделие» только с тем, что его дополняет (длина).
    product = []
    length = _length_mm(document)
    if length:
        product.append({"label": "Длина, мм", "value": length})
    for title, rows in (("Изделие", product), ("Соединители", _connectors(document)), ("Провода и кабели", _wires(document)),
                        ("Маркировка", _marks(document, serial_on_item))):
        if rows:
            groups.append({"title": title, "rows": rows})
    return groups


# --- JSON паспорта изделия ------------------------------------------------------------------------------------------


def item_passport_data(uow_factory, techcards_factory, refs_factory, task, position: int, now: datetime, *,
                       coax: Mapping[str, Any] | None = None,
                       acceptance: dict[str, Any] | None = None, read=None) -> dict[str, Any]:
    """JSON паспорта любого изделия задания по позиции (`kind: "item"`) — общий для экрана, PDF и электронного паспорта.
    `read` — уже прочитанная ЭТК (`otk_sample.read_task_etk`), иначе читается здесь."""
    from .otk_sample import read_task_etk
    from .qc_items_api import _serial_on_item

    if not 1 <= position <= task.quantity:
        raise HTTPException(status_code=404, detail=f"В задании {task.number} изделия с 1 по {task.quantity}")
    with uow_factory() as uow:
        serial = uow.serials.by_position(task.id, position)
    read = read if read is not None else read_task_etk(techcards_factory, task)
    document, etk = read.document, read.etk
    if acceptance is None:  # диспетчер мог уже посчитать приёмку (чек-лист партии строится дорого) — второй раз не считаем
        acceptance = acceptance_of(uow_factory, techcards_factory, refs_factory, task, serial, now)
    checklist = list((acceptance or {}).pop("checklist", ()) or ())
    decided = datetime.fromisoformat(acceptance["decided_at"]) if acceptance and acceptance.get("decided_at") else None
    approval = None
    if acceptance is not None and decided is not None:
        with uow_factory() as uow:
            head = otk_head(uow)
        if head:
            approval = {"head": head, "date": decided.date().isoformat()}
    made, made_source = made_on(task, decided)
    name = task.name or etk["product_name"]
    return {
        "kind": ITEM,
        "product": {
            "task_id": str(task.id), "task_number": task.number, "project": task.project, "item": task.item,
            "name": name, "serial_number": serial.serial_number if serial else None,
            "factory_number": serial.factory_number if serial else None, "position": position,
            "status": serial.status.value if serial else None,
            "in_box": bool(serial and serial.current_box_id is not None),   # принято коробкой ОТК (`otk_accepted_status`)
        },
        "etk": etk,
        "certificate": {
            "made_on": made.isoformat() if made is not None else None, "made_on_source": made_source,
            "customer": _customer(uow_factory, task.project), "order_number": task.project, "quantity": 1,
            "issued_on": decided.date().isoformat() if decided is not None else None,
        },
        "checks": [],
        "checklist": checklist,
        "acceptance": acceptance,
        "verdict": "pass" if acceptance is not None else None,
        "approval": approval,
        "inspector": {"name": acceptance["inspector"]} if acceptance and acceptance.get("inspector") else None,
        "inspected_at": acceptance["decided_at"] if acceptance else None,
        "technical": technical_groups(document, name, serial_on_item=_serial_on_item(document), coax=coax),
    }


def is_coax(document: Mapping[str, Any]) -> bool:
    """ЭТК коаксиальной сборки: сборка в `build_config.coax` или норма КСВН ЭТК (`coaxVswrNorm`)."""
    return coax_config(document) is not None or isinstance(document.get(NORM_KEY), Mapping)


def _sample_measured(passport: Mapping[str, Any]) -> bool:
    return any(unit.get("verdict") for unit in (passport.get("vswr_sample") or {}).get("units") or ())


def serial_passport(uow_factory, techcards_factory, refs_factory, task, position: int, now: datetime) -> dict[str, Any]:
    """Паспорт изделия задания (`_serial_passport`); уже выданный — со временем решения ОТК, с которым выдан
    (`printed_as_issued`)."""
    passport = _serial_passport(uow_factory, techcards_factory, refs_factory, task, position, now)
    basis = passport_basis(passport) if passport.get("kind") != BATCH else None   # партия — в `batch_passport_data`
    if basis is None:
        return passport
    with uow_factory() as uow:
        serial = uow.serials.by_position(task.id, position)
        document = uow.passport_documents.latest_of(serial.id, basis[0]) if serial is not None else None
    return printed_as_issued(passport, document)


def _serial_passport(uow_factory, techcards_factory, refs_factory, task, position: int, now: datetime) -> dict[str, Any]:
    """Диспетчер паспорта изделия задания: коаксиальная сборка с замером (или выборкой партии) и ещё не принятая
    сборка — паспорт сборки (`kind: "coax"`, с чек-листом ОТК); всё остальное — паспорт изделия (`kind: "item"`). ЭТК
    задания не прочитана (`otk_sample.EtkCase.UNREAD`) — новый паспорт не выдаётся (`etk_unread`: `passport_available`,
    409 у печати, автопечати и перевыпуска), а вид паспорта берётся из ВЫДАННЫХ документов, не из ЭТК: у задания есть
    паспорт на партию в архиве — паспорт на партию (его «PDF» — из архива, `issued_passport`), иначе — паспорт изделия
    (его выданный PDF — из архива, `archived_pdf`). Выданный документ открывается всегда."""
    from .otk_sample import ETK_UNREAD_TEXT, read_task_etk

    read = read_task_etk(techcards_factory, task)
    if read.unread:
        if _has_batch_archive(uow_factory, task):
            passport = batch_passport_of(uow_factory, techcards_factory, refs_factory, task, position, now, read=read)
        else:
            passport = item_passport_data(uow_factory, techcards_factory, refs_factory, task, position, now, read=read)
            passport["withheld"] = ETK_UNREAD_TEXT
        passport["etk_unread"] = ETK_UNREAD_TEXT
        return passport
    document, etk = read.document, read.etk
    if otk_control(document)["mode"] in SAMPLE_MODES:
        # «Контроль ОТК» 1 шт. на партию / 1 из N / без проверки — паспорт на партию (владелец 03.12.2026).
        return batch_passport_of(uow_factory, techcards_factory, refs_factory, task, position, now, read=read)

    with uow_factory() as uow:
        serial = uow.serials.by_position(task.id, position)
        measured = serial is not None and uow.vswr.latest_for_serial(serial.id) is not None
        latest = latest_reviews(list(uow.qc_reviews.for_serial(serial.id))).get(serial.id) if serial is not None else None
        # Правило свидетеля КСВН (`qc_items.witness_of`, по плану ЭТК) — одно с приёмкой, паспортом на партию и «Паспортами».
        witness = (item_witness(uow, serial, latest, read.rule(
            lambda: bool(list(uow.vswr.outcomes(task_id=task.id)))).planned)
                   if serial is not None else None)
    if accepted_by_batch(latest):
        # Принято «партией ОТК» (владелец 07.12.2026) — паспорт на партию принятых партией, как у выборки: замера у
        # изделия может не быть, в паспорте только выполненные замеры.
        return batch_passport_of(uow_factory, techcards_factory, refs_factory, task, position, now, read=read)
    if not (measured or is_coax(document)):
        return item_passport_data(uow_factory, techcards_factory, refs_factory, task, position, now, read=read)
    passport = passport_data(uow_factory, techcards_factory, refs_factory, task, position, now)
    acceptance = acceptance_of(uow_factory, techcards_factory, refs_factory, task, serial, now)
    passport["vswr_witness"] = witness.as_json() if witness is not None else None
    if acceptance is not None and (reason := withheld(witness)):
        # Годного замера, которого требует ЭТК (своего или образца группы), нет: паспорта нет, хоть ОТК изделие и
        # приняло — ни «как есть», ни приёмка партией его не заменяют (владелец 03.12.2026).
        passport.update(kind=COAX, withheld=reason)
        return passport
    if passport["checks"] or _sample_measured(passport) or acceptance is None:
        passport["kind"] = COAX
        if acceptance is not None:
            passport["checklist"] = acceptance.pop("checklist", [])
            passport["acceptance"] = acceptance
        return passport
    # Сборка принята ОТК без замера («Контроль КСВН: не проверять», приёмка партией) — паспорт изделия с данными сборки.
    return item_passport_data(uow_factory, techcards_factory, refs_factory, task, position, now, coax=passport,
                              acceptance=acceptance, read=read)


def withheld(witness: VswrWitness | None) -> str:
    """Почему паспорт принятого изделия задержан (`qc_items.witness_of`): «Паспорт выдаётся после замера КСВН …: <что
    не так>»; "" — не задержан."""
    if witness is None or witness.passes:
        return ""
    return f"{NO_MEASUREMENT}: {witness.gap}"


def batch_passport_of(uow_factory, techcards_factory, refs_factory, task, position: int, now: datetime, *,
                      read=None) -> dict[str, Any]:
    """Паспорт на партию глазами изделия `position`: JSON партии (`kind: "batch"`) и `item` — это изделие."""
    from .batch_passport import batch_passport_data

    if not 1 <= position <= task.quantity:
        raise HTTPException(status_code=404, detail=f"В задании {task.number} изделия с 1 по {task.quantity}")
    with uow_factory() as uow:
        serial = uow.serials.by_position(task.id, position)
    passport = batch_passport_data(uow_factory, techcards_factory, refs_factory, task, now, read=read)
    numbers = set((passport.get("numbers") or {}).get("list") or ())
    passport["item"] = {"position": position, "factory_number": serial.factory_number if serial else None,
                        "serial_number": serial.serial_number if serial else None,
                        "status": serial.status.value if serial else None,
                        "in_batch": bool(serial and serial.factory_number in numbers),
                        # Принято ОТК, но ЭТК требует замер КСВН, а годного нет: паспорта у изделия нет (409).
                        "withheld": bool(serial and (serial.factory_number or f"№ {serial.position}")
                                         in (passport.get("withheld") or ()))}
    return passport


def passport_available(passport: Mapping[str, Any]) -> bool:
    """Выдаётся ли PDF паспорта: только принятому ОТК (QUALITY-22, координатор 08.12.2026: лист «ОТК подтверждает
    соответствие» до решения ОТК — неправда; до приёмки — 409); сборке — ещё и с замером или выборкой партии и без
    задержки по КСВН; паспорт на партию — когда принято хоть одно изделие партии. ЭТК задания не прочитана — нет."""
    if passport.get("etk_unread"):
        return False
    if passport.get("kind") == BATCH:
        # Отказ паспорта на партию (`batch_passport.refusal_of`): изделия партии без годного замера КСВН (QUALITY-06).
        return (bool(passport.get("quantity")) and not (passport.get("item") or {}).get("withheld")
                and not passport.get("refused"))
    if not (passport.get("acceptance") or accepted_by_otk(passport)):
        return False
    if passport.get("kind") == ITEM:
        return True
    if passport.get("withheld"):
        return False
    return bool(passport.get("checks")) or _sample_measured(passport)


def _has_batch_archive(uow_factory, task) -> bool:
    """У задания есть выданный паспорт на партию (архив `batch_passport_documents`)."""
    with uow_factory() as uow:
        return bool(uow.batch_passport_documents.versions(task.id))


def issued_passport(uow_factory, task, serial) -> tuple[bytes, str, datetime] | None:
    """(PDF, имя файла, когда выдан — `issued_local`, как на листе) выданного раньше паспорта изделия — свой PDF изделия из архива или паспорт на
    партию, в которую изделие вошло; не выдавался — None. Выданный документ — контролируемый: открывается при любой ЭТК
    сегодня. Список номеров партии в архиве не хранится (только первый и последний): изделие «в партии» — номер в
    диапазоне И изделие принято ОТК сейчас (не брак, не доработка, решение ОТК «принято») — номер внутри диапазона, не
    принятый ОТК, паспорт на партию не получает."""
    if serial is None:
        return None
    document = archived_document(uow_factory, serial.id)
    if document is not None:
        found = archived_pdf(uow_factory, serial.id)
        return (found[0], found[1], document.issued_local) if found is not None else None
    from .batch_passport import archived_batch_pdf

    number = serial.factory_number or ""
    found = archived_batch_pdf(uow_factory, task) if number else None
    if (found is None or not _within(number, found[1].first_factory_number, found[1].last_factory_number)
            or not _accepted_now(uow_factory, serial)):
        return None
    return found[0], found[1].file_name, found[1].issued_local


def _accepted_now(uow_factory, serial) -> bool:
    """Изделие принято ОТК: статус «Принято ОТК» / в коробке ОТК или последняя попытка ОТК — принятое решение; брак и
    доработка — нет."""
    if serial.status in (SerialStatus.DEFECT, SerialStatus.REWORK):
        return False
    if otk_accepted_status(serial.status.value, serial.current_box_id is not None):
        return True
    with uow_factory() as uow:
        latest = latest_reviews(list(uow.qc_reviews.for_serial(serial.id))).get(serial.id)
    return latest is not None and latest.final and latest.accepted_outcome


def issued_passport_pdf(uow_factory, task, passport: Mapping[str, Any], serial) -> tuple[bytes, str] | None:
    """(PDF, имя файла) выданного раньше паспорта изделия (`issued_passport`) или None."""
    found = issued_passport(uow_factory, task, serial)
    return (found[0], found[1]) if found is not None else None


def archived_document(uow_factory, serial_id: UUID | None):
    """Последняя выданная версия паспорта изделия (без PDF) или None."""
    if serial_id is None:
        return None
    with uow_factory() as uow:
        return uow.passport_documents.latest_by_serial([serial_id]).get(serial_id)


def archived_pdf(uow_factory, serial_id: UUID | None) -> tuple[bytes, str] | None:
    """Последний выданный паспорт изделия из архива (0226) — (PDF, имя файла); не выдавался — None."""
    document = archived_document(uow_factory, serial_id)
    if document is None:
        return None
    with uow_factory() as uow:
        found = uow.passport_documents.find(serial_id, document.basis_key)
    return (found[1], found[0].file_name) if found is not None else None


def refusal_of(passport: Mapping[str, Any]) -> str:
    """Почему паспорт сегодня не выдаётся (текст 409): ЭТК задания не прочитана, нет годного замера КСВН (`withheld`),
    не принято ОТК."""
    if passport.get("etk_unread"):
        return str(passport["etk_unread"])
    if passport.get("kind") == BATCH:
        from .batch_passport import NOT_AVAILABLE, refused_of

        if refused_of(passport):
            return refused_of(passport)
        return NO_MEASUREMENT if (passport.get("item") or {}).get("withheld") else NOT_AVAILABLE
    if passport.get("withheld"):
        return str(passport["withheld"])
    measured = passport.get("kind") == COAX and (passport.get("control") or {}).get("mode") != "none" and passport.get("acceptance")
    return NO_MEASUREMENT if measured else NOT_ACCEPTED


def _archived_batch(uow_factory, task, passport: Mapping[str, Any]) -> tuple[bytes, str] | None:
    """Просмотр «PDF» (история, как у паспорта изделия): выданный раньше паспорт на партию, куда изделие входило."""
    from .batch_passport import archived_batch_pdf

    number = str((passport.get("item") or {}).get("factory_number") or "")
    found = archived_batch_pdf(uow_factory, task) if number else None
    if found is None or not _within(number, found[1].first_factory_number, found[1].last_factory_number):
        return None
    return found[0], found[1].file_name


def _within(number: str, first: str, last: str) -> bool:
    """Заводской номер в диапазоне выданного паспорта на партию (тот же префикс, хвост между первым и последним)."""
    def split(text: str) -> tuple[str, int | None]:
        head, _, tail = text.rpartition(".")
        return head, int(tail) if tail.isdigit() else None
    (head, k), (low_head, low), (high_head, high) = split(number), split(first), split(last)
    if k is None or low is None or high is None or not head == low_head == high_head:
        return number in (first, last)
    return low <= k <= high


def passport_pdf_of(uow_factory, techcards_factory, refs_factory, task, position: int, *, issued_by: str,
                    now: datetime, history: bool = False) -> tuple[bytes, str]:
    """(PDF паспорта изделия, имя файла) — тот же лист для «PDF», печати через ERP (0229) и печати коробки. Паспорта
    сегодня нет — 409 с причиной (`refusal_of`): нет годного замера КСВН, которого требует ЭТК, или не принято ОТК.
    `history` — только просмотр «PDF» в ERP: паспорт, выданный раньше, читается из архива как история, хотя сегодня
    его бы не выдали (ревью #1289, п. 3); печать, автопечать и перевыпуск такой паспорт не берут — 409 с причиной,
    электронный паспорт его тоже не отдаёт."""
    passport = serial_passport(uow_factory, techcards_factory, refs_factory, task, position, now)
    with uow_factory() as uow:
        serial = uow.serials.by_position(task.id, position)
    if not passport_available(passport):
        if history and passport.get("etk_unread"):
            # ЭТК не прочитана: выданный документ — по архиву и только принятому ОТК (`issued_passport`).
            if (archived := issued_passport_pdf(uow_factory, task, passport, serial)) is not None:
                return archived
        elif history and (archived := archived_pdf(uow_factory, serial.id if serial is not None else None)) is not None:
            return archived
        elif history and passport.get("kind") == BATCH and (archived := _archived_batch(uow_factory, task, passport)):
            return archived
        raise HTTPException(status_code=409, detail=refusal_of(passport))
    if passport.get("kind") == BATCH:
        from .batch_passport import file_name, issued_batch_pdf

        content, document = issued_batch_pdf(uow_factory, task, passport, issued_by=issued_by, now=now)
        return content, document.file_name if document is not None else file_name(passport)
    factory_number = passport["product"]["factory_number"] or ""
    content, _archived = issued_pdf(uow_factory, serial.id, passport, issued_by=issued_by, now=now)
    return content, passport_file_name(factory_number or passport["product"]["serial_number"] or task.number)
