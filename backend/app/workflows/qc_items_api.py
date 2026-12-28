"""ОТК по изделиям — доска, карточка изделия, чек-лист, решение и брак (владелец 27.11.2026, план ОТК v2 §2.1–2.4, §4).

Доска: «Ждут ОТК» (сданные с финальной операции изделия; КБ «партией» — коробкой), «На доработке», брак без решения
(брак ОТК изделий, брак цеха, брак ОТК коробок) — на экране одной таблицей «Брак и доработка», — «Принято · 30 дней». Изделие по номерам, если ЭТК ставит на нём
заводской номер, мерит КСВН каждого или выпускает паспорт по ВАЦ (`items_mode`); иначе ОТК партией, как раньше.
Карточка изделия: чек-лист из ЭТК (`production/qc_checklist.py`), замеры КСВН изделия, «Открыть станок» — рабочее
место ВАЦ в «Оборудовании» с номером изделия (`otk_serial`). Запись — `production/qc_items.py`.
"""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from app.modules.production.api import _box_result, _execution, _kb_run, production_uow_factory, shipped_task_ids, techcards_uow_factory
from app.modules.production.application import ConcurrentProductionUpdate
from app.modules.production.domain import ProductionStatus, ProductionValidationError
from app.modules.production.autoplan_api import references_uow_factory
from app.modules.production.qc_checklist import ChecklistFacts, build_checklist, checklist_points, number_text
from app.modules.production.qc_items import (
    STATE_NAMES,
    DecideItemCommand,
    DisposeItemCommand,
    QcReview,
    RecordCheckCommand,
    ReviewDefect,
    ReviewState,
    current_vswr,
    decide_item,
    dispose_item,
    final_boxes,
    latest_reviews,
    measure_wait,
    out_of_tolerance,
    record_check,
    NotTaskMember,
    VswrMissing,
    VswrRule,
    WAIT_CONFIRM,
    WAIT_MEASURE,
    accepted_by_batch,
    accepted_by_sample,
    coverable,
    failed_latest,
    rework_done,
    standing_and_stale,
    task_queue,
    vswr_since,
    item_witness,
    vswr_withheld,
    vswr_witnesses,
)
from app.modules.production.qc_pieces import (
    CancelHandInCommand,
    HandInBoxReworkCommand,
    ReplaceBoxDecisionCommand,
    ScrapBoxReworkRestCommand,
    cancel_box_rework_hand_in,
    hand_in_box_rework,
    piece_notes,
    piece_word,
    pieces_version,
    reject_counts,
    replace_box_decision,
    rework_boxes,
    scrap_box_rework_rest,
)
from app.modules.production.traceability import (BoxStatus, DefectDisposition, DefectStatus, SerialStatus, SerialUnit,
                                                 validate_box_number)
from app.modules.production.passport_documents import SqlAlchemyPassportDocumentRepository
from app.modules.production.instrument_validity import day_text
from app.modules.production.vna_profiles import stand_note_of
from app.modules.production.vswr import AFTER_REWORK_GAP, LossVerdict, VswrMeasurement, VswrVerdict, is_vna, verdict_name
from app.modules.techcards.etk_builder import otk_control, vswr_in_sample
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.vna_session_infrastructure import VnaSessionRow
from app.modules.production.vna_sessions import TERMINAL
from sqlalchemy import select
from types import SimpleNamespace

from app.modules.production.infrastructure import ProductionSerialRow, ProductionTaskRow
from app.shared.clock import shop_ago, shop_now
from app.shared.http_auth import (
    Principal,
    production_edit_principal,
    production_overview_principal,
    production_quality_principal,
    production_view_principal,
    production_view_work_principal,
    section_allowed,
)

from .coax_passport_archive import otk_accepted_status
from .coax_vswr_api import _task, coax_config, etk_control, loss_norm_result
from .batch_passport import batch_summary, print_after_waiting, print_batch_when_complete
from .otk_passport_print import auto_accept_notes, print_after_accept
from .otk_sample import (ETK_UNREAD, ETK_UNREAD_REFUSAL, ETK_UNREAD_TEXT, UNREAD_REASON, OtkState, TaskEtk, accept_covered, context_vswr_rule, etk_unread, otk_state, otk_state_in,
                         box_vswr_guard, contained, read_task_etk)
from .qc_batch_accept import BatchDefectInput, ReadFactory, box_use_as_is_refusal, catalogue_by_code, catalogue_view, catalogued_defects, quick_codes
from .qc_board_projects import BoardRules, board_projects
from .qc_plan_api import _usable, build_plan, usable_controls
from app.modules.production.rf_infrastructure import RfRepository

router = APIRouter(prefix="/api/production", tags=["production"])
log = logging.getLogger(__name__)

# Только ворота из контракта уровней (level_migration.GATES): доску читают, как прежнюю очередь ОТК, с просмотром
# «Ресурсного планирования»; строку доработки — с «Заданиями».
qc_view_principal = production_overview_principal
rework_view_principal = production_view_principal
Factory = Annotated[Callable[[], Any], Depends(production_uow_factory)]
Techcards = Annotated[Callable[[], Any] | None, Depends(techcards_uow_factory)]
Refs = Annotated[Callable[[], Any] | None, Depends(references_uow_factory)]
Now = Annotated[datetime, Depends(shop_now)]


def _warehouse(request: Request) -> Callable[[], Any] | None:
    """Очередь печати паспортов (склад); не настроена — «Годен» без печати."""
    factory = getattr(request.app.state, "warehouse_uow_factory", None)
    return factory if callable(factory) else None


Warehouse = Annotated[Callable[[], Any] | None, Depends(_warehouse)]
ACCEPTED_DAYS = 30
_SERIAL_TEMPLATE = re.compile(r"FRX\..*\{№", re.IGNORECASE)


# --- Режим ОТК и чек-лист ---------------------------------------------------------------------------------------


def _operations(document: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [operation for operation in document.get("operations") or () if isinstance(operation, Mapping)]


def _marks(document: Mapping[str, Any]) -> list[dict[str, str]]:
    marks = []
    for operation in _operations(document):
        fields = operation.get("fields") if isinstance(operation.get("fields"), Mapping) else {}
        for mark in fields.get("marks") or ():
            if isinstance(mark, Mapping) and str(mark.get("text") or "").strip():
                marks.append({"operation": f"{operation.get('position')}.", "text": str(mark["text"])})
    return marks


def _serial_on_item(document: Mapping[str, Any]) -> bool:
    """В ЭТК — заводской номер на изделии (генератор 27.11: `fields.serial` или надпись FRX…{№})."""
    for operation in _operations(document):
        fields = operation.get("fields") if isinstance(operation.get("fields"), Mapping) else {}
        if isinstance(fields.get("serial"), Mapping):
            return True
        if any(isinstance(mark, Mapping) and _SERIAL_TEMPLATE.search(str(mark.get("text") or ""))
               for mark in fields.get("marks") or ()):
            return True
    return False


# Доска ОТК: задание, чью ЭТК не прочитать, — метка вместо документа (значение — вид причины, `TaskEtk.kind`).
UNREAD_MARK = "__etk_unread__"


def board_control(document: Mapping[str, Any]) -> str:
    """Подпись контроля на доске: ЭТК не прочитана — первым словом с видом причины (контролёр видит это до кнопки,
    которая ответит 409); иначе «Контроль» ЭТК."""
    if UNREAD_MARK in document:
        return f"ЭТК не прочитана ({document[UNREAD_MARK]}) — принять нельзя, брак записывается"
    return _control_text(document)


def board_items_mode(document: Mapping[str, Any], serials: list[SerialUnit], reviewed: bool = False) -> bool:
    """`items_mode` доски; ЭТК не прочитана — явно «по изделиям» (режим не угадывается по пустому документу)."""
    return True if UNREAD_MARK in document else items_mode(document, serials, reviewed)


def items_mode(document: Mapping[str, Any], serials: list[SerialUnit], reviewed: bool = False) -> bool:
    """ОТК по изделиям, если есть хоть одно: заводской номер на изделии, КСВН «каждое изделие», «Паспорт по ВАЦ»;
    иначе партией (решение владельца 27.11 №3). Изделия уже проверяются по номерам — так и остаётся."""
    # Заводской номер выдаётся при запуске любому заданию (#1073): по изделиям решает ЭТК — номер на изделии.
    if reviewed or _serial_on_item(document):
        return True
    if otk_control(document)["mode"] != "all":
        return True  # «Контроль ОТК» с выборкой или без проверки — изделия по номерам: образцы и приёмка по выборке
    if coax_config(document) is None:
        return False
    control = etk_control(document, document.get("coaxVswrNorm") if isinstance(document.get("coaxVswrNorm"), Mapping) else {})
    return bool(control.get("passport")) or control.get("mode") == "all"


def _control_text(document: Mapping[str, Any]) -> str:
    if coax_config(document) is None:
        return "по номерам" if _serial_on_item(document) else ""
    control = etk_control(document, document.get("coaxVswrNorm") if isinstance(document.get("coaxVswrNorm"), Mapping) else {})
    text = {"all": "КСВН каждое", "none": "КСВН не проверять"}.get(control["mode"], f"КСВН 1 из {control.get('every')}")
    return text + (" · паспорт" if control.get("passport") else "")


def vswr_progress(document: Mapping[str, Any], serials: list[SerialUnit], verdicts: Mapping[UUID, VswrVerdict],
                  otk: OtkState | None = None, retest: Collection[UUID] = ()) -> dict | None:
    """Ход замеров КСВН задания для доски («обзор коаксиальных заданий», бывшая вкладка «Замеры КСВН»): контроль ЭТК,
    норма, «померено N из M» по выборке (1 из N — первое и каждое N-е изделие; с «Контролем ОТК» — только образцы
    выборки ОТК, на сплошном контроле — все; `retest` — и вне выборки: переделанные после замера, им нужен новый), брак
    по последнему замеру. ЭТК не прочитана (метка доски `UNREAD_MARK`)
    — явная метка `mode: "unread"` (экран: «КСВН: ЭТК не прочитана»), а не None («КСВН нет»)."""
    if UNREAD_MARK in document:
        return {"mode": "unread", "every": None, "total": len(serials), "measured": 0, "failed": 0, "norm_vswr_max": None}
    if coax_config(document) is None:
        return None
    norm = document.get("coaxVswrNorm") if isinstance(document.get("coaxVswrNorm"), Mapping) else {}
    control = etk_control(document, norm)
    required = [serial for serial in serials if serial.id in retest or (
        otk.measured(control, serial.position) if otk is not None else vswr_in_sample(control, serial.position))]
    status = str(norm.get("status") or "ok").strip().lower()
    return {"mode": control["mode"], "every": control.get("every"), "total": len(required),
            "measured": sum(1 for serial in required if serial.id in verdicts),
            "failed": sum(1 for verdict in verdicts.values() if verdict is VswrVerdict.FAIL),
            "norm_vswr_max": norm.get("vswrMax") if status == "ok" else None}


def _checklist(plan: dict, context: dict, serial: SerialUnit):
    """Чек-лист ОТК изделия из ЭТК. ЭТК не прочитана — строк нет (заглушка не сохраняется никогда): проверки не
    записываются, «Годен» — отказ, «Брак» / «На доработку» пишутся без строк с пометкой «ЭТК не прочитана на момент
    решения» в журнале (`qc_items.decide_item`)."""
    if etk_unread(context):
        return ()
    return build_checklist(_facts(plan, context, serial))


def _facts(plan: dict, context: dict, serial: SerialUnit) -> ChecklistFacts:
    document = context["document"]
    coax = coax_config(document)
    vswr = dict(plan["vswr"] or {}, basis=context.get("basis"), source=context.get("source")) if plan["vswr"] else None
    return ChecklistFacts(
        checks=plan["checks"], coax=context["coax"], vswr=vswr, position=serial.position, marks=_marks(document),
        factory_number=serial.factory_number if _serial_on_item(document) else None, passport=bool((context.get("control") or {}).get("passport")),
        length_mm=(coax.get("finishedLength") or coax.get("cableLength")) if coax else None,
        otk_sample=context["otk"].in_sample(serial.position) if context.get("otk") is not None else True,
    )


def _nav(serials: list[SerialUnit], current: SerialUnit, waiting: list[SerialUnit], project: str) -> dict[str, Any]:
    """Соседи изделия в задании по позиции для «‹ КБ1.2 · 3 из 4 · КБ1.4 ›» и ближайшее ждущее ОТК (после «Годно»):
    список изделий задания карточка уже загрузила — лишних запросов нет."""
    ordered = sorted(serials, key=lambda unit: unit.position)
    index = next((at for at, unit in enumerate(ordered) if unit.id == current.id), 0)
    link = lambda unit: None if unit is None else {"serial_id": str(unit.id), "short": short_number(unit, project)}  # noqa: E731
    others = sorted((unit for unit in waiting if unit.id != current.id), key=lambda unit: unit.position)
    following = next((unit for unit in others if unit.position > current.position), others[0] if others else None)
    return {"prev": link(ordered[index - 1]) if index > 0 else None,
            "next": link(ordered[index + 1]) if index + 1 < len(ordered) else None,
            "index": index + 1, "total": len(ordered), "next_waiting": link(following)}


# --- Ответы -----------------------------------------------------------------------------------------------------------


def _naive(value: datetime) -> datetime:
    """SQLite отдаёт время без пояса, PostgreSQL — с поясом: сравниваем в UTC без пояса."""
    return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def short_number(serial: SerialUnit, project: str) -> str:
    """«.КБ1.3» — заводской номер без «FRX.<проект>» (проект и так в заголовке карточки), иначе «№ 3»."""
    number = serial.factory_number
    if number:
        prefix = f"FRX.{str(project or '').rstrip('.')}"
        return number[len(prefix):] if number.startswith(prefix) and len(number) > len(prefix) else number
    return f"№ {serial.position}"


def item_state(serial: SerialUnit, review: QcReview | None) -> str:
    """waiting | open | rework | rejected | rejected_batch | accepted | scrapped — колонка доски и статус карточки.
    `rejected_batch` — брак из приёмки коробкой: решения по изделию нет, но статус «Брак» записала сама коробка ОТК;
    принятое коробкой («Принято ОТК» без попытки) — accepted."""
    if review is None:
        if otk_accepted_status(serial.status.value, serial.current_box_id is not None):
            return "accepted"
        return "rejected_batch" if serial.status is SerialStatus.DEFECT else "waiting"
    if review.state is ReviewState.OPEN:
        return "open"
    if review.final:
        return "accepted" if review.accepted_outcome else "scrapped"
    if serial.status is SerialStatus.REWORK:
        return "rework"
    if review.state is ReviewState.REJECTED and review.disposition is None:
        return "rejected"
    return "waiting"  # сдано после доработки — новая попытка


def can_measure(serial: SerialUnit, state: str) -> bool:
    """Обычный замер КСВН изделия до решения ОТК: запишет ли его сервер сейчас (`vswr._measurable`; поздний замер принятого —
    отдельный путь). Не то же, что `can_check`: штуку, сданную после доработки в коробку R, проверяют коробкой, а новый
    замер ей нужен свой; брак изделия мерят до решения по нему."""
    return state == "rejected" or (serial.status is SerialStatus.IN_PROGRESS and state in ("waiting", "open", "idle"))


def _accepted_in_box(uow, task_id: UUID) -> dict[UUID, Any]:
    """Коробка → её приёмка ОТК (`BoxInspectionRecord`: когда, кто) — у изделия, принятого коробкой (обычной, после
    доработки, «как есть»), своей попытки ОТК с датой и контролёром нет."""
    return {record.box_id: record for record in uow.qc.box_inspections(task_ids=[task_id])}


def _with_box_acceptance(item: dict[str, Any], serial: SerialUnit, review: QcReview | None, accepted_in: Mapping) -> None:
    if review is None and item["state"] == "accepted" and (record := accepted_in.get(serial.current_box_id)) is not None:
        item.update(decided_at=_iso(record.inspected_at), inspector=record.inspector)


STATE_TEXT = {"waiting": "Ждёт ОТК", "open": "Проверяется", "rework": "На доработке", "rejected": "Брак — решение", "rejected_batch": "Брак — приёмка коробкой",
              "accepted": "Годен", "scrapped": "Списан", "idle": "Не сдано в ОТК"}
COLUMN_OF = {"waiting": "waiting", "open": "waiting", "rework": "rework", "rejected": "rejected",
             "accepted": "accepted", "scrapped": "accepted"}


def defects_result(defects: Sequence[ReviewDefect]) -> list[dict[str, Any]]:
    return [{"code": defect.code, "name": defect.name, "class": defect.defect_class, "location": defect.location}
            for defect in defects]


def sent_to_rework(reviews: Sequence[QcReview]) -> dict[UUID, QcReview]:
    """Изделие, вернувшееся с доработки и начатое заново (открыта попытка 2, 3 …) → прошлая попытка: что было не так и кто
    отправил. У новой попытки своего решения ещё нет — без прошлой экран не назовёт, что перепроверять."""
    latest = latest_reviews(reviews)
    back = {serial_id: review.attempt for serial_id, review in latest.items() if review.state is ReviewState.OPEN and review.attempt > 1}
    return {review.serial_id: review for review in sorted(reviews, key=lambda item: item.attempt)
            if review.attempt < back.get(review.serial_id, 0)}


def _before_rework(review: QcReview, defects: Mapping[UUID, Sequence[ReviewDefect]]) -> dict[str, Any]:
    return {"defects": defects_result(defects.get(review.id, ())), "reason": review.reason, "defect_number": review.defect_number,
            "defect_character": review.defect_character, "defect_description": review.defect_description,
            "inspector": review.inspector_name, "decided_at": _iso(review.decided_at),
            "disposition": review.disposition.value if review.disposition else None, "act_reference": review.act_reference,
            "disposed_by": review.disposed_by, "disposed_at": _iso(review.disposed_at)}


def _item(serial: SerialUnit, review: QcReview | None, project: str,
          defects: Mapping[UUID, Sequence[ReviewDefect]] | None = None, back: Mapping[UUID, QcReview] | None = None) -> dict[str, Any]:
    state = item_state(serial, review)
    attempt = (review.attempt + (1 if state == "waiting" else 0)) if review else 1
    return {
        "serial_id": str(serial.id), "position": serial.position, "serial_number": serial.serial_number,
        "factory_number": serial.factory_number, "short": short_number(serial, project), "state": state,
        "state_name": STATE_TEXT[state], "attempt": attempt,
        "version": review.version if review is not None and review.state is ReviewState.OPEN else 0,
        "review_version": review.version if review is not None else 0,
        "reason": review.reason if review else "", "defect_number": review.defect_number if review else None,
        "defect_character": review.defect_character if review else "",
        "defect_description": review.defect_description if review else "",
        # Дефекты СТО / свои последней попытки (брак, доработка): код, название, класс, где и что именно.
        "defects": defects_result((defects or {}).get(review.id, ())) if review else [],
        "decided_at": _iso(review.decided_at) if review else None, "inspector": review.inspector_name if review else "",
        "disposition": review.disposition.value if review and review.disposition else None,
        "act_reference": review.act_reference if review else "",
        "disposed_by": review.disposed_by if review else "", "disposed_at": _iso(review.disposed_at) if review else None,
        # Ключ есть только у вернувшегося с доработки изделия, чья новая попытка уже открыта.
        **({"before_rework": _before_rework(back[serial.id], defects or {})} if back and serial.id in back else {}),
    }


def _wait_for_measure(item: dict[str, Any], review: QcReview | None, witness) -> None:
    """Ждущее ОТК изделие без годного замера, которого требует ЭТК, — «Ждёт замера», а не «Ждёт ОТК» (`qc_items.measure_wait`,
    владелец 28.12.2026): «Принять партию» оставляет его в партии. `waits` — те же слова отдельным ключом."""
    waits = measure_wait(review, witness) if item["state"] in ("waiting", "open") else ""
    if waits:
        item.update(state_name=waits, waits=waits)


def passport_ready(serial: SerialUnit, review: QcReview | None, withheld: bool = False) -> bool:
    """Есть ли у изделия PDF паспорта (`item_passport.passport_available`, без сборки листа): только у принятого ОТК
    («Годен», «использовать как есть» или коробка принята) — до решения ОТК паспорта нет (QUALITY-22, 409), замер есть
    или нет. `withheld` — ЭТК требует замер КСВН, а годного замера нет: и принятому паспорта нет."""
    accepted = otk_accepted_status(serial.status.value, serial.current_box_id is not None) or (review is not None and review.final and review.accepted_outcome
                                                       and serial.status is not SerialStatus.DEFECT)
    return accepted and not withheld


def passport_positions(factory, techcards, task) -> set[int]:
    """Позиции изделий задания, чей паспорт сервер выдаст сейчас: `passport_ready` (принято ОТК) и правило замера КСВН с
    доработкой (`withheld_serials`) — одно поле `passport_available` у изделий стенда ВАЦ и окна приёмки коробки, как у
    окна КБ и карточки изделия. Экран судит по нему, а не по вердикту последнего замера."""
    held = withheld_serials(factory, techcards, [task.id])
    with factory() as uow:
        latest = latest_reviews(list(uow.qc_reviews.for_task(task.id)))
        return {serial.position for serial in uow.serials.list_for_task(task.id)
                if passport_ready(serial, latest.get(serial.id), serial.id in held)}


# ЭТК задания не прочитана (`otk_sample.EtkCase.UNREAD`): паспорта нет ни у одного изделия задания, принятого как угодно
# (попыткой, коробкой) — причина на экране реестра и окна изделия. «Не прочитана» ≠ «КСВН не требуется».
# Код причины — `ETK_UNREAD` (= `EtkCase.UNREAD.value`), текст — `ETK_UNREAD_TEXT`; в ответе `withheld_serials` —
# `UNREAD_REASON` (строка-текст с кодом, `otk_sample.HeldReason`).
_REASON_NAMES = (ETK_UNREAD, ETK_UNREAD_TEXT)   # реэкспорт для реестра и тестов


def _light_serials(uow, task_id: UUID, ids: set[UUID] | None = None, positions: set[int] | None = None) -> list[SimpleNamespace]:
    """Изделия задания колонками (id, позиция, номера) — для правила свидетеля, без чтения всех изделий большого задания:
    `ids` — нужные изделия, `positions` — ещё и изделия на этих позициях (образцы групп); обоих нет — все."""
    row = ProductionSerialRow
    query = select(row.id, row.position, row.factory_number, row.serial_number, row.status, row.current_box_id).where(
        row.task_id == task_id)
    if ids is None and positions is None:
        return [SimpleNamespace(**item._asdict()) for item in uow.session.execute(query)]
    found: dict[UUID, SimpleNamespace] = {}
    wanted = list(ids or ())
    for start in range(0, len(wanted), 500):
        for item in uow.session.execute(query.where(row.id.in_(wanted[start:start + 500]))):
            found[item.id] = SimpleNamespace(**item._asdict())
    if positions:
        for item in uow.session.execute(query.where(row.position.in_(sorted(positions)))):
            found.setdefault(item.id, SimpleNamespace(**item._asdict()))
    return list(found.values())


def withheld_serials(factory, techcards, task_ids, only: set[UUID] | None = None,
                     etk_cache: dict[tuple, Any] | None = None) -> dict[UUID, str]:
    """{изделие: почему}: изделиям заданий нужен годный замер КСВН (ЭТК по плану — свидетель `witness_of`), а его нет — паспорта
    нет, коробка их не принимает (`finalize_task_boxes`, «Принято ОТК» без замера не ставится). ЭТК и правило замера —
    `otk_sample.read_task_etk` (одно место для окна изделия, коробки ОТК, реестра и паспортов): (а)/(б) — по документу
    ЭТК, (г) нет карточки — прежнее правило (`_no_card_rule`); (в) ЭТК не прочитана — держится КАЖДОЕ изделие задания с
    `ETK_UNREAD`, принятое коробкой и со своим годным замером тоже: паспорта нет, пока ЭТК не прочитается (следующее
    удачное чтение снимает всё само). Ошибка чтения заданий и изделий и ошибка самого правила или программы — ошибка
    запроса, а не тихое состояние. `only` — только эти изделия (реестр читает нужные, а не все 50 000 изделий задания)."""
    if only is not None:
        return _withheld_batch(factory, techcards, task_ids, only, {} if etk_cache is None else etk_cache)
    return _withheld_by_task(factory, techcards, task_ids, only)


def _etk_key(task) -> tuple:
    """Чем определена ЭТК задания для `read_task_etk`: карточка (или КБ, если карточки нет) и ревизии задания."""
    return (task.techcard_id, task.project, task.item, task.techcard_revision, task.qc_norm_revision)


def _read_once(techcards, task, cache: dict[tuple, Any]) -> TaskEtk:
    """`read_task_etk` с памятью на запрос: задания одной ЭТК (все задания КБ обычно) читают её один раз, «не прочитана»
    тоже запоминается (и пишется в журнал один раз). Ошибка программы не запоминается — она падает ошибкой запроса."""
    key = _etk_key(task)
    if key not in cache:
        # Ошибка программы на одном документе — это задание «не прочитана», страница отвечает (`otk_sample.contained`).
        cache[key] = contained(lambda: read_task_etk(techcards, task), task, cache.setdefault(("__logged__",), {}))
    return cache[key]


def _withheld_batch(factory, techcards, task_ids, only: set[UUID], etk_cache: dict[tuple, Any]) -> dict[UUID, str]:
    """`withheld_serials` для нужных изделий (`only`) многих заданий — числом запросов, не растущим с заданиями: задания,
    изделия, «у задания есть замеры», образцы групп, попытки ОТК и замеры — по одному запросу на всё (куски по 500 id), ЭТК —
    раз на ЭТК (`etk_cache`). Правило и ответ — те же, что у `_withheld_by_task` (тест сравнивает)."""
    witnesses, unread, _reviews = _witness_batch(factory, techcards, task_ids, only, etk_cache)
    return {**{serial_id: UNREAD_REASON for serial_id in unread},
            **{serial_id: item.gap or "" for serial_id, item in witnesses.items() if item is not None and not item.passes}}


def open_state_names(factory, techcards, serials: Mapping[UUID, UUID], etk_cache: dict[tuple, Any] | None = None) -> dict[UUID, str]:
    """{изделие: слова} начатой проверки ({изделие: задание} — открытые попытки): «Ждёт замера» и прочее ожидание (`measure_wait`)
    или «Проверяется» — те же слова, что на доске и в окне изделия, для «Реестра изделий». Правило замера — приёмки (`witness`)."""
    witnesses, unread, latest = _witness_batch(factory, techcards, set(serials.values()), set(serials),
                                               {} if etk_cache is None else etk_cache, accepting=True)
    return {serial_id: ("" if serial_id in unread else measure_wait(latest.get(serial_id), witnesses.get(serial_id)))
            or STATE_TEXT["open"] for serial_id in serials}


def _witness_batch(factory, techcards, task_ids, only: set[UUID], etk_cache: dict[tuple, Any], accepting: bool = False,
                   ) -> tuple[dict[UUID, Any], set[UUID], dict[UUID, QcReview]]:
    """Свидетели замера нужных изделий многих заданий (`_withheld_batch`) → (изделие → свидетель, изделия заданий с непрочитанной
    ЭТК, последние попытки). `accepting` — правило приёмки (с учётом сплошного контроля), иначе — по плану ЭТК."""
    from app.modules.production.infrastructure import ProductionQcReviewRow, ProductionVswrMeasurementRow

    task_ids = list(dict.fromkeys(task_ids))
    wanted = list(only)
    if not task_ids or not wanted:
        return {}, set(), {}
    serial_row, measure_row = ProductionSerialRow, ProductionVswrMeasurementRow
    columns = (serial_row.id, serial_row.position, serial_row.factory_number, serial_row.serial_number, serial_row.status,
               serial_row.current_box_id, serial_row.task_id)
    pick = (lambda rule: rule.witness) if accepting else (lambda rule: rule.planned)
    with factory() as uow:
        session = uow.session
        tasks = {row.id: SimpleNamespace(**row._asdict()) for row in session.execute(select(
            ProductionTaskRow.id, ProductionTaskRow.number, ProductionTaskRow.project, ProductionTaskRow.item,
            ProductionTaskRow.techcard_id, ProductionTaskRow.techcard_revision, ProductionTaskRow.qc_norm_revision,
        ).where(ProductionTaskRow.id.in_(task_ids))).all()}
        missing = set(task_ids) - set(tasks)
        if missing:   # как `.one()` у задания по одному: нет задания — ошибка запроса, не тихий ответ
            raise LookupError(f"задания нет: {sorted(map(str, missing))}")
        by_task: dict[UUID, dict[UUID, SimpleNamespace]] = defaultdict(dict)
        for begin in range(0, len(wanted), 500):
            for row in session.execute(select(*columns).where(
                    serial_row.task_id.in_(task_ids), serial_row.id.in_(wanted[begin:begin + 500]))):
                by_task[row.task_id][row.id] = SimpleNamespace(**row._asdict())
        measured_tasks = set(session.scalars(select(serial_row.task_id).join(
            measure_row, measure_row.serial_id == serial_row.id).where(serial_row.task_id.in_(task_ids)).distinct()))
        rules: dict[UUID, Any] = {}
        unread: set[UUID] = set()
        for task_id, task in tasks.items():
            read = _read_once(techcards, task, etk_cache)
            if read.unread:
                unread.add(task_id)
                continue
            rules[task_id] = read.rule(task_id in measured_tasks, otk_state_in(uow, task_id, read.document) if accepting else None)
        # Образцы групп (выборка): изделия на позициях свидетелей, которых среди нужных нет, — одним запросом.
        positions: dict[UUID, set[int]] = {}
        for task_id, rule in rules.items():
            have = {serial.position for serial in by_task[task_id].values()}
            extra = {at for serial in by_task[task_id].values() if (at := pick(rule)(serial)) is not None} - have
            if extra:
                positions[task_id] = extra
        if positions:
            from sqlalchemy import and_, or_

            for row in session.execute(select(*columns).where(or_(*(
                    and_(serial_row.task_id == task_id, serial_row.position.in_(sorted(found)))
                    for task_id, found in positions.items())))):
                by_task[row.task_id].setdefault(row.id, SimpleNamespace(**row._asdict()))
        every = [serial_id for serials in by_task.values() for serial_id in serials]
        reviews_by: dict[UUID, list] = defaultdict(list)
        outcomes_by: dict[UUID, list] = defaultdict(list)
        task_of = {serial_id: task_id for task_id, serials in by_task.items() for serial_id in serials}
        repository = uow.qc_reviews
        for begin in range(0, len(every), 500):
            chunk = every[begin:begin + 500]
            # Попытки ОТК этих изделий — тем же чтением, что `for_task` репозитория (его выборка и сборка), по id изделий.
            for row in session.scalars(repository._select().where(ProductionQcReviewRow.serial_id.in_(chunk))
                                       .order_by(ProductionQcReviewRow.serial_id, ProductionQcReviewRow.attempt)):
                review = repository._domain(row)
                reviews_by[task_of[review.serial_id]].append(review)
            for outcome in uow.vswr.outcomes(serial_ids=chunk):
                outcomes_by[task_of[outcome.serial_id]].append(outcome)
    witnesses: dict[UUID, Any] = {}
    latest: dict[UUID, QcReview] = {}
    for task_id, rule in rules.items():
        found = vswr_witnesses(list(by_task[task_id].values()), reviews_by[task_id], outcomes_by[task_id], pick(rule))
        witnesses.update({serial_id: item for serial_id, item in found.items() if serial_id in only})
        latest.update(latest_reviews(reviews_by[task_id]))
    return witnesses, {serial_id for task_id in unread for serial_id in by_task[task_id]}, latest


def _withheld_by_task(factory, techcards, task_ids, only: set[UUID] | None = None) -> dict[UUID, str]:
    """Прежнее чтение `withheld_serials` — задание за заданием (все изделия задания, `only is None`); эталон для теста
    `_withheld_batch`."""
    held: dict[UUID, str] = {}
    etk_cache: dict[tuple, Any] = {}
    for task_id in task_ids:
        with factory() as uow:
            # Задание — колонками (id, ЭТК, проект, КБ): целиком (`uow.production.get`) оно тянет таблицы исполнителей операций.
            row = uow.session.execute(select(
                ProductionTaskRow.id, ProductionTaskRow.number, ProductionTaskRow.project, ProductionTaskRow.item,
                ProductionTaskRow.techcard_id, ProductionTaskRow.techcard_revision, ProductionTaskRow.qc_norm_revision,
            ).where(ProductionTaskRow.id == task_id)).one()
            task = SimpleNamespace(**row._asdict())
            serials = _light_serials(uow, task.id, only)
            reviews = list(uow.qc_reviews.for_task(task.id))
            outcomes = list(uow.vswr.outcomes(task_id=task.id))
        read = _read_once(techcards, task, etk_cache)
        if read.unread:
            held.update({serial.id: UNREAD_REASON for serial in serials if only is None or serial.id in only})
            continue
        rule = read.rule(bool(outcomes))
        if only is not None:   # образцы групп — изделия на позициях свидетелей
            with factory() as uow:
                serials = _light_serials(uow, task.id, only, {at for serial in serials if (at := rule.planned(serial)) is not None})
        found = vswr_witnesses(serials, reviews, outcomes, rule.planned)
        held.update({serial_id: item.gap or "" for serial_id, item in found.items()
                     if item is not None and not item.passes and (only is None or serial_id in only)})
    return held


def _task_result(task) -> dict[str, Any]:
    return {"id": str(task.id), "number": task.number, "project": task.project, "item": task.item, "name": task.name,
            "quantity": task.quantity, "version": task.version}


def _board_task(task) -> dict[str, Any]:
    """Задание группы доски. `cancelled` (ключ есть только у отменённого): в проектах доски такого задания нет, а брак по нему
    ещё ждёт решения — экран говорит об этом в строке."""
    return {**_task_result(task), **({"cancelled": True} if task.status is ProductionStatus.CANCELLED else {})}


def _vswr_result(item: VswrMeasurement | None, instruments: dict[UUID, Any]) -> dict[str, Any] | None:
    if item is None:
        return None
    instrument = instruments.get(item.instrument_id)
    return {
        "id": str(item.id), "attempt": item.attempt, "max_vswr": float(item.max_vswr),
        "max_vswr_mhz": float(item.max_vswr_mhz), "norm_vswr_max": float(item.norm_vswr_max) if item.norm_vswr_max is not None else None,
        "verdict": item.outcome.value, "verdict_name": verdict_name(item), "measured_at": item.measured_at.isoformat(),
        "loss_verdict": item.loss_verdict.value,
        "inspector": item.inspector_name,
        "instrument": f"{instrument.inventory_number} {instrument.name}" if instrument else "",
        # 03.12.2026: measured up to the stand's top — ОТК sees it next to the verdict (ревью #1261).
        "stand_note": stand_note_of(item.file_meta),
        # СТО ФРАК-002 п. 12.4.1 (0258): причина повторного измерения — в таблице попыток окна изделия ОТК.
        "remeasure_reason": item.remeasure_reason,
        # Почему замер решён так (неполная полоса, предел стенда, затухание) — текст дефекта окна замера (#1291).
        "verdict_reason": item.verdict_reason,
    }


LOSS_NAMES = {LossVerdict.PASS: "годно", LossVerdict.FAIL: "не годно", LossVerdict.UNDEFINED: "без нормы"}


def _loss_result(vswr_check, measurement: VswrMeasurement | None, norm: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Строка чек-листа «Затухание» сразу за «КСВН» (владелец 02.12.2026). До замера — норма по ЭТК задания сейчас
    (кабель на верхней частоте × длина + 0,1·√f на разъём; `lossMaxDb` заказчика важнее). После замера — только то, что
    записал замер: его норма потерь и основание из снимка нормы замера; нормы в замере нет — «норма не задана» (по
    текущей ЭТК замер не пересуживается). Решение — `loss_verdict` замера. Своей строки в попытке ОТК нет: решение уже в
    готовности изделия (худшее из КСВН и затухания, 0226). КСВН не меряется — строки нет."""
    if vswr_check is None or not vswr_check.required:
        return None
    if measurement is not None:
        snapshot = loss_norm_result(measurement.norm or {}, float(measurement.band_to_mhz))
        norm_db = float(measurement.loss_norm_db) if measurement.loss_norm_db is not None else None
        source_of = snapshot.get("source")
        reason = "" if norm_db is not None else str(snapshot.get("reason") or "")
    else:
        norm = norm or {}
        norm_db = norm.get("loss_max_db") if norm.get("status") == "ok" else None
        source_of = norm.get("source")
        reason = "" if norm_db is not None else str(norm.get("reason") or "")
    source = "норма заказчика из КД" if source_of == "customer" else         "ЭТК: затухание кабеля на верхней частоте × длина + 0,1·√f дБ на разъём"
    verdict = measurement.loss_verdict if measurement is not None else None
    return {"after": vswr_check.position, "norm_db": norm_db, "reason": reason, "source": f"{source}; СТО ФРАК-002-2026",
            "peak_db": float(measurement.loss_peak_db) if measurement is not None and measurement.loss_peak_db is not None else None,
            "peak_mhz": float(measurement.loss_peak_mhz) if measurement is not None and measurement.loss_peak_mhz is not None else None,
            "verdict": verdict.value if verdict is not None else None,
            "verdict_name": LOSS_NAMES[verdict] if verdict is not None else ""}


# --- Доска ------------------------------------------------------------------------------------------------------------


@router.get("/qc/board")
def qc_board(_principal: Annotated[Principal, Depends(qc_view_principal)], now: Now, factory: Factory,
             techcards: Techcards) -> dict:
    """Доска ОТК: группы «КБ · колонка» с изделиями (или коробкой партии, или браком цеха) и счётчики шапки."""
    since = shop_ago(now, timedelta(days=ACCEPTED_DAYS))
    with factory() as uow:
        boxes = uow.qc_reviews.queue_boxes()
        board_reviews = uow.qc_reviews.board(since)
        reviewed_serials = {item.id: item for item in uow.qc_reviews.serials(list({r.serial_id for r in board_reviews}))}
        task_ids = {box.task_id for box in boxes} | {serial.task_id for serial in reviewed_serials.values()}
        tasks = uow.production.get_many(list(task_ids))
        coverage: dict = {}   # раздача отгруженного по КБ — одна на запрос: её же берут проекты доски
        shipped = shipped_task_ids(uow, list(tasks.values()), coverage)
        per_task = {}
        for task_id, task in tasks.items():
            serials = list(uow.serials.list_for_task(task_id))
            per_task[task_id] = (final_boxes([box for box in boxes if box.task_id == task_id], task), serials,
                                 list(uow.qc_reviews.for_task(task_id)),
                                 uow.vswr.latest_verdicts([serial.id for serial in serials]))
        defects = [item for item in uow.defects.list() if item.status is DefectStatus.PENDING and not item.replaced_by_output_id]
        # Коробки R — сданные после доработки брака коробки (`qc_pieces`): группа партии называет брак (один запрос).
        rework_of = uow.qc.rework_box_defects([box.id for box in boxes]) if boxes else {}
        # Брак коробок без решения — два запроса на доску (не три на каждый брак истории); штуки брака КБ считает
        # журнал (`qc_pieces.box_reject_counts` в `board_projects`).
        undecided = uow.qc.undecided_rejections()
        rejections = [inspection for inspection, _box in undecided]
        rejection_boxes = {inspection.box_id: box for inspection, box in undecided}
        # QUALITY-12: кто зафиксировал брак коробки — контролёр приёмки коробки (пользователь ERP).
        inspector_ids = list({item.inspector_id for item in rejections if item.inspector_id})
        inspectors = ({row.id: row.name for row in uow.session.scalars(
            select(IdentityUserRow).where(IdentityUserRow.id.in_(inspector_ids)))} if inspector_ids else {})
        defect_tasks = uow.production.get_many(list({item.task_id for item in defects}
                                                    | {box.task_id for box in rejection_boxes.values() if box}))
        operators = {item.id: item.name for item in uow.operators.list()}
        registry = list(uow.instruments.list())
        back = {serial_id: review for _b, _s, reviews, _v in per_task.values() for serial_id, review in sent_to_rework(reviews).items()}
        sifted_defects = uow.qc_reviews.defects([*(review.id for review in back.values()),
                                                 *(review.id for _b, _s, reviews, _v in per_task.values()
                                                   for review in latest_reviews(reviews).values()
                                                   if review.state in (ReviewState.REJECTED, ReviewState.REWORK))])
    expired = sum(1 for item in registry if item.kind.value == "Средство измерений" and item.status.value != "Не используется"
                  and item not in _usable([item], now))

    etk_seen: dict[UUID, tuple[Any, OtkState]] = {}
    rules: dict[UUID, Callable[[Any], VswrRule]] = {}   # задание → правило замера КСВН по его ЭТК (замеры задания → правило)
    unread_tasks: dict[UUID, str] = {}   # задание → вид причины «ЭТК не прочитана»
    logged: dict = {}   # ошибка программы на доске — в журнал один раз

    def etk_of(task) -> tuple[Any, OtkState]:
        """Документ ЭТК и состояние ОТК задания — один раз на запрос (группы и проекты доски берут одно и то же). ЭТК —
        `read_task_etk`, как у реестра и окна: не прочитана — задание в `unread_tasks`, доска говорит об этом."""
        if task.id not in etk_seen:
            def board_facts():
                read = read_task_etk(techcards, task)
                otk = otk_state(factory, task, read.document)
                if not read.unread:   # разбор доски — здесь же: упадёт — задание «ошибка программы», а не вся доска
                    board_control(read.document)
                    vswr_progress(read.document, [], {}, otk)
                    items_mode(read.document, [])
                return read, otk

            read, otk = contained(board_facts, task, logged, lambda broken: (broken, None))
            if read.unread:
                unread_tasks[task.id] = read.kind
            elif otk is not None:
                rules[task.id] = lambda measured, read=read, otk=otk: read.rule(measured, otk)
            # (в): документа нет — вместо пустого документа метка с видом причины (`board_control`, `board_items_mode`
            # читают её и для групп, и для проектов доски).
            document = {UNREAD_MARK: read.kind} if read.unread else read.document
            etk_seen[task.id] = (document, otk if otk is not None else otk_state(factory, task, {}))
        return etk_seen[task.id]

    to_measure: dict[UUID, int] = {}   # задание → сколько его сданных изделий ждёт замера (или его подтверждения)

    def mark_waiting(task_id: UUID, items: list[dict[str, Any]], serials, reviews, latest) -> None:
        """«Ждёт замера» у изделий доски: замеры задания — один запрос, и только когда ждущие ОТК у него есть."""
        if task_id not in rules or not any(item["state"] in ("waiting", "open") for item in items):
            return
        with factory() as uow:
            outcomes = uow.vswr.outcomes(task_id=task_id)
        witnesses = vswr_witnesses(serials, reviews, outcomes, rules[task_id](bool(outcomes)).witness)
        for item in items:
            serial_id = UUID(item["serial_id"])
            _wait_for_measure(item, latest.get(serial_id), witnesses.get(serial_id))
        to_measure[task_id] = sum(item.get("waits") in (WAIT_MEASURE, WAIT_CONFIRM) for item in items)

    groups: list[dict[str, Any]] = []
    for task_id, (task_boxes, serials, reviews, verdicts) in per_task.items():
        task = tasks[task_id]
        reviewed = bool(reviews)
        document, otk = etk_of(task)
        handed = max((box.closed_at or box.created_at for box in task_boxes), default=None)
        control = " · ".join(part for part in (board_control(document), otk.board_text) if part)
        base = {"task": _board_task(task), "control": control, "otk": otk.board_text, "handed_at": _iso(handed),
                "etk_unread": ETK_UNREAD_TEXT if task_id in unread_tasks else "",
                "vswr": vswr_progress(document, serials, verdicts, otk)}
        by_items = board_items_mode(document, serials, reviewed)
        # Коробку R (сдано после доработки брака коробки) ОТК принимает коробкой и у КБ, которую проверяет по изделиям:
        # своя группа, а мест для изделий она не даёт (`queue_boxes(task_id)` — то же правило у команд). Коробка R видна и
        # у КБ, отгруженной мимо ОТК: её брак закрывает только приёмка этой коробки.
        for box in [box for box in task_boxes if box.id in rework_of or not (by_items or task_id in shipped)]:
            groups.append({**base, "key": f"box:{box.id}", "column": "waiting", "kind": "batch",
                           "handed_at": _iso(box.closed_at or box.created_at),
                           "box": {**_box_result(box), "qc_inspected": False, "kb_shipped": False,
                                   "rework_of": [reject["number"] for reject in rework_of.get(box.id, [])],
                                   "rework_defects": rework_of.get(box.id, [])}, "items": []})
        if not by_items:
            continue
        task_boxes = [box for box in task_boxes if box.id not in rework_of]
        per_task[task_id] = (task_boxes, serials, reviews, verdicts)   # проекты доски считают места так же
        queue = task_queue(task_boxes, serials, reviews)
        latest = queue.latest
        shown: list[dict[str, Any]] = []
        if task_id not in shipped:
            shown += [_item(serial, latest.get(serial.id), task.project, sifted_defects, back) for serial in (*queue.reviewed, *queue.waiting)]
            mark_waiting(task_id, shown, serials, reviews, latest)
        seen = {item["serial_id"] for item in shown}
        for serial in serials:
            review = latest.get(serial.id)
            if str(serial.id) in seen or review is None or not review.final:
                continue
            moment = review.disposed_at or review.decided_at
            if moment is not None and _naive(moment) >= _naive(since):
                shown.append(_item(serial, review, task.project, sifted_defects))
        by_column: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for item in shown:
            if item["state"] != "rejected_batch":   # брак коробкой — не решение ОТК по изделию: на доске ему делать нечего
                by_column[COLUMN_OF[item["state"]]].append(item)
        for column, items in by_column.items():
            groups.append({**base, "key": f"{task_id}:{column}", "column": column, "kind": "items",
                           "items": sorted(items, key=lambda item: item["position"])})
    for defect in defects:
        task = defect_tasks.get(defect.task_id)
        groups.append({"key": f"defect:{defect.id}", "column": "rejected", "kind": "defect", "items": [],
                       "task": _board_task(task) if task else None, "control": "", "otk": "", "vswr": None, "handed_at": _iso(defect.created_at),
                       "defect": {"id": str(defect.id), "number": defect.number, "version": defect.version,
                                  "quantity": float(defect.quantity), "character": defect.character,
                                  "description": defect.description, "operator": operators.get(defect.operator_id, "")}})
    for rejection in rejections:
        box = rejection_boxes.get(rejection.box_id)
        task = defect_tasks.get(box.task_id) if box else None
        groups.append({"key": f"inspection:{rejection.id}", "column": "rejected", "kind": "box_reject", "items": [],
                       "task": _board_task(task) if task else None, "control": "", "otk": "", "vswr": None,
                       "handed_at": _iso(rejection.inspected_at),
                       "rejection": {"id": str(rejection.id), "defect_number": rejection.defect_number,
                                     "rejected": rejection.rejected, "character": rejection.defect_character,
                                     "inspector": inspectors.get(rejection.inspector_id, ""),
                                     "description": rejection.defect_description,
                                     "use_as_is_refusal": box_use_as_is_refusal(rejection),
                                     "box": (box.code or box.number) if box else ""}})
    order = {"waiting": 0, "rework": 1, "rejected": 2, "accepted": 3}
    groups.sort(key=lambda group: (order[group["column"]], group["handed_at"] or "", group["key"]))
    # Годный замер, но автоприёмки не было (ЭТК не прочитана, `otk_passport_print.after_pass`): изделие ещё не принято —
    # на доске «автоприёмка не выполнена», человек принимает вручную.
    waiting = {UUID(item["serial_id"]): (item, UUID(group["task"]["id"])) for group in groups for item in group["items"]
               if item.get("state") in ("waiting", "open")}
    if waiting:
        with factory() as uow:
            notes = auto_accept_notes(uow, waiting, lambda serial_id: waiting[serial_id][1] in unread_tasks)
        for serial_id, note in notes.items():
            waiting[serial_id][0]["auto_accept_note"] = note
    return {"groups": groups, "workshop_defects": len(defects), "expired_instruments": expired,
            "accepted_days": ACCEPTED_DAYS,
            **board_projects(factory, now, since, tasks=tasks, per_task=per_task, boxes=boxes, shipped=shipped, coverage=coverage,
                             board_reviews=board_reviews, to_measure=to_measure,
                             rules=BoardRules(etk_of, item_state, board_items_mode, vswr_progress, board_control))}


@router.get("/qc/tasks/{task_id}")
def qc_task(task_id: UUID, _principal: Annotated[Principal, Depends(qc_view_principal)], now: Now, factory: Factory,
            techcards: Techcards, refs: Refs) -> dict:
    """Карточка задания ОТК (владелец 01.12: «карточка на каждое задание», без номера ПЗ на экране): норма и полоса КСВН,
    контроль и ход замеров, изделия плиткой по заводскому номеру (состояние, наибольший КСВН последнего замера), все
    замеры задания (таблица, Excel, файлы) и сколько изделий ещё без заводского номера."""
    task = _task(factory, task_id)
    plan, context = build_plan(task, now, factory, techcards, refs)
    with factory() as uow:
        serials = list(uow.serials.list_for_task(task.id))
        reviews = list(uow.qc_reviews.for_task(task.id))
        boxes = final_boxes(uow.qc_reviews.queue_boxes(task.id), task)
        measurements = list(uow.vswr.list_for_task(task.id))
        verdicts = uow.vswr.latest_verdicts([serial.id for serial in serials])
        registry = {item.id: item for item in uow.instruments.list()}
        otk: OtkState = context["otk"]
        queue = task_queue(boxes, serials, reviews)
        # Изделия брака коробки: решения ОТК по изделию у них нет — что с ними, говорит журнал (`qc_pieces.piece_notes`).
        box_notes = piece_notes(uow, task.id)
        accepted_in = _accepted_in_box(uow, task.id)
        notes = auto_accept_notes(uow, [serial.id for serial in serials], lambda _serial_id: etk_unread(context))
        control = context.get("control") if context["coax"] else None
        # Паспорт — по правилу свидетеля КСВН (`qc_items.witness_of`, по плану ЭТК): то же, что у паспорта и «Паспортов».
        # ЭТК не прочитана — паспорта нет ни у одного изделия задания (`withheld_serials`).
        withheld = ({serial.id for serial in serials} if etk_unread(context)
                    else vswr_withheld(serials, reviews, measurements, context_vswr_rule(context).planned))
        witnesses = {} if etk_unread(context) else vswr_witnesses(serials, reviews, measurements, context_vswr_rule(context).witness)
        # «Контроль ОТК» каждое изделие — паспорт на партию только у принятых «партией ОТК» (если такие есть).
        by_batch = not otk.sampled and any(accepted_by_batch(review) for review in queue.latest.values())
        batch = (batch_summary(uow, task, serials, queue.latest, withheld, by_batch=by_batch)
                 if otk.sampled or by_batch else None)
    in_queue = {serial.id for serial in (*queue.reviewed, *queue.waiting)}
    by_position = {serial.position: serial for serial in serials}
    covered = coverable(otk.mode, otk.every, queue, serials, otk.escalation, failed_latest(measurements)) if otk.sampled else []
    latest_measurement: dict[UUID, VswrMeasurement] = {}
    for measurement in measurements:
        latest_measurement[measurement.serial_id] = measurement
    stale = standing_and_stale(measurements)[1]
    retest = {serial.id for serial in serials if serial.id in stale and serial.status is SerialStatus.IN_PROGRESS}
    by_serial = {serial.id: serial for serial in serials}
    attempts: dict[UUID, list[QcReview]] = defaultdict(list)
    for review in reviews:
        attempts[review.serial_id].append(review)
    items = []
    for serial in serials:
        review = queue.latest.get(serial.id)
        item = _item(serial, review, task.project)
        box_note = box_notes.get(serial.id) if review is None else None
        if box_note is not None and box_note.state:
            item.update(state=box_note.state, state_name=box_note.name)
        elif review is None and serial.id not in in_queue and item["state"] == "waiting":
            item.update(state="idle", state_name=STATE_TEXT["idle"])
        else:
            _wait_for_measure(item, review, witnesses.get(serial.id))
        _with_box_acceptance(item, serial, review, accepted_in)
        measured = latest_measurement.get(serial.id)
        if item["state"] in ("waiting", "open"):
            # Попытка после доработки: замер прошлой попытки не в счёт — плитка без КСВН, изделие снова к замеру.
            measured = current_vswr(measured, vswr_since(attempts[serial.id], item["attempt"]))
        sample = by_position.get(otk.sample_of(serial.position) or 0)
        items.append({**item, "in_qc": serial.id in in_queue, "vswr": _vswr_result(measured, registry),
                      # Мерили только до доработки (`vswr.valid_now`): нужен новый замер — и изделию вне выборки.
                      "vswr_gap": AFTER_REWORK_GAP if serial.id in stale else "",
                      "can_measure": can_measure(serial, item["state"]),
                      "in_sample": serial.id in retest or (
                          control is not None and otk.measured(control, serial.position)),
                      "otk_sample": otk.sampled and otk.in_sample(serial.position),
                      "sample_of": (sample.factory_number or f"№ {sample.position}") if sample is not None else None,
                      "accepted_by_sample": accepted_by_sample(review),
                      # Годный замер, автоприёмка не выполнена (ЭТК не прочитана) — примите вручную.
                      # Штуку коробки R принимает коробка, а не изделие.
                      "auto_accept_note": (notes.get(serial.id, "") if item["state"] in ("waiting", "open")
                                           and not (box_note is not None and box_note.refusal) else ""),
                      "passport_available": (bool(batch and batch["available"]) and item["state"] == "accepted"
                                             and serial.id not in withheld if otk.sampled else
                                             passport_ready(serial, review, serial.id in withheld))})
    document = context["document"]
    vswr = plan["vswr"]
    handed = max((box.closed_at or box.created_at for box in boxes), default=None)
    return {
        "task": _task_result(task), "etk": plan["etk"], "control": _control_text(document), "handed_at": _iso(handed),
        # ЭТК не прочитана — явно «по изделиям» (документа нет, режим не угадывается).
        "items_mode": etk_unread(context) or items_mode(document, serials, bool(reviews)),
        "norm": ({"vswr_max": vswr["norm_vswr_max"], "band_mhz": vswr["band_mhz"], "status": vswr["norm_status"],
                  "reason": vswr["norm_reason"], "basis": context.get("basis"), "source": context.get("source")}
                 if vswr else None),
        "vswr": vswr_progress(document, serials, verdicts, otk, retest),
        "otk_control": otk.as_json(),
        "can_accept_batch": bool(covered), "accept_batch_count": len(covered),
        "batch_passport": ({"number": batch["number"], "available": batch["available"], "quantity": batch["quantity"],
                            "pdf_url": batch["pdf_url"]} if batch is not None else None),
        "items": items,
        "without_numbers": sum(1 for serial in serials if not serial.factory_number),
        "measurements": [{**_vswr_result(entry, registry), "serial_id": str(entry.serial_id),
                          "number": by_serial[entry.serial_id].factory_number or f"№ {by_serial[entry.serial_id].position}"}
                         for entry in reversed(measurements) if entry.serial_id in by_serial],
    }


@router.get("/qc/tasks/{task_id}/vna-session")
def qc_task_vna_session(task_id: UUID, principal: Annotated[Principal, Depends(qc_view_principal)], factory: Factory) -> dict:
    """Открытые сеансы рабочего места ВАЦ глазами карточки задания: чей сеанс (сервер, не браузер) и под какое задание
    он открыт (`snapshot.assembly.task_id`), характеристика ли это мер. Сеансом управляет `vnaBenchApi`."""
    with factory() as uow:
        rows = list(uow.session.scalars(select(VnaSessionRow).where(
            VnaSessionRow.purpose == "bench", VnaSessionRow.state.not_in(TERMINAL))))
    result = []
    for row in rows:
        snapshot = row.snapshot if isinstance(row.snapshot, Mapping) else {}
        assembly = snapshot.get("assembly") if isinstance(snapshot.get("assembly"), Mapping) else {}
        result.append({"id": str(row.id), "mine": row.operator_id == principal.actor.id,
                       "task_id": assembly.get("task_id"), "for_task": assembly.get("task_id") == str(task_id),
                       "characterization": bool(snapshot.get("characterization"))})
    return {"sessions": result}


def _scanned_boxes(uow, text: str) -> list[dict[str, Any]]:
    """Коробки по номеру (000123-4) или коду с коробки (разделители любые, `box_code_key`). `state` — что с ней у ОТК:
    `waiting` — ждёт, `inspected` — ОТК её принимал, `not_handed` — монтажник ещё не сдал, `other_operation` — не с
    последней операции (в ОТК такую не сдают), `closed` — израсходована без приёмки коробкой, `shipped` — не принята,
    а КБ уже отгружен: на доске её нет (`shipped_task_ids`). Коробка R (сдано после доработки) ждёт приёмки и у
    отгруженного КБ — она всегда `waiting`, как на доске."""
    try:
        numbered = uow.boxes.by_number(validate_box_number(text))
        boxes = [numbered] if numbered is not None else []
    except ProductionValidationError:
        boxes = list(uow.boxes.by_code(text))
    if not boxes:
        return []
    tasks = uow.production.get_many(list({box.task_id for box in boxes}))
    inspected = {record.box_id for record in uow.qc.box_inspections(task_ids=list(tasks))}
    shipped = shipped_task_ids(uow, list(tasks.values()))
    reworked = uow.qc.rework_box_defects([box.id for box in boxes])
    result = []
    for box in boxes:
        task = tasks.get(box.task_id)
        if task is None:
            continue
        state = ("inspected" if box.id in inspected else "other_operation" if box.operation_id != task.final_operation.id
                 else "not_handed" if box.status in (BoxStatus.OPEN, BoxStatus.RETURNED)
                 else "closed" if box.status not in (BoxStatus.OPERATOR_CLOSED, BoxStatus.CONFIRMED)
                 else "shipped" if task.id in shipped and box.id not in reworked else "waiting")
        result.append({"box_id": str(box.id), "code": box.code, "number": box.number, "task_id": str(task.id),
                       "task_number": task.number, "project": task.project, "item": task.item, "state": state,
                       "operation_position": box.operation_position})
    return result


@router.get("/qc/scan")
def qc_scan(q: str, _principal: Annotated[Principal, Depends(qc_view_principal)], factory: Factory) -> dict:
    """Скан QR или ввод номера: серийный ERP или заводской FRX… (тот же ключ, что у печати и стенда ВАЦ); изделия с таким
    номером нет — коробка по коду или номеру (`boxes`)."""
    with factory() as uow:
        serials = uow.qc_reviews.find_serials(q)
        tasks = uow.production.get_many(list({serial.task_id for serial in serials}))
        boxes = [] if serials else _scanned_boxes(uow, q)
    return {"items": [{"serial_id": str(serial.id), "serial_number": serial.serial_number,
                       "factory_number": serial.factory_number, "task_id": str(serial.task_id),
                       "task_number": tasks[serial.task_id].number, "project": tasks[serial.task_id].project,
                       "item": tasks[serial.task_id].item, "short": short_number(serial, tasks[serial.task_id].project),
                       "status": serial.status.value} for serial in serials if serial.task_id in tasks],
            "boxes": boxes}


# --- Карточка изделия -------------------------------------------------------------------------------------------------


def _judged_note(vswr: VswrMeasurement | None, plan: Mapping[str, Any], task) -> str:
    """Замер изделия судили по другой норме, чем критерий сейчас («Обновить норму ОТК» после замера): вердикт замера
    остаётся его (снимок нормы), и строка КСВН говорит, по какой норме он вынесен — без молчаливого противоречия."""
    judged = vswr.norm_vswr_max if vswr is not None else None
    current = (plan.get("vswr") or {}).get("norm_vswr_max")
    if judged is None or current is None or float(judged) == float(current):
        return ""
    revision = vswr.norm.get("etkRevision") if isinstance(vswr.norm, Mapping) else None
    revision = revision if revision is not None else task.techcard_revision
    return (f"; замер {vswr.attempt} судили по норме ≤ {number_text(judged)}"
            + (f" (ревизия {revision} ЭТК)" if revision is not None else "") + " — его вердикт остаётся, перемер — по текущей")


def _serial(factory, serial_id: UUID) -> SerialUnit:
    with factory() as uow:
        serial = uow.qc_reviews.serial(serial_id)
    if serial is None:
        raise HTTPException(status_code=404, detail="Изделие не найдено")
    return serial


def _prepared(serial_id: UUID, now: datetime, factory, techcards, refs):
    serial = _serial(factory, serial_id)
    task = _task(factory, serial.task_id)
    plan, context = build_plan(task, now, factory, techcards, refs)
    return serial, task, plan, context, _checklist(plan, context, serial)


@router.get("/qc/items/{serial_id}")
def qc_item(serial_id: UUID, _principal: Annotated[Principal, Depends(qc_view_principal)], now: Now, factory: Factory,
            techcards: Techcards, refs: Refs) -> dict:
    """Карточка изделия: шапка, чек-лист (открытой попытки или будущей — из ЭТК сейчас), замеры КСВН, попытки, СИ."""
    serial, task, plan, context, checklist = _prepared(serial_id, now, factory, techcards, refs)
    with factory() as uow:
        reviews = list(uow.qc_reviews.for_serial(serial.id))
        boxes = final_boxes(uow.qc_reviews.queue_boxes(task.id), task)
        task_serials = list(uow.serials.list_for_task(task.id))
        queue = task_queue(boxes, task_serials, uow.qc_reviews.for_task(task.id))
        box_note = None if reviews else piece_notes(uow, task.id).get(serial.id)
        accepted_in = {} if reviews else _accepted_in_box(uow, task.id)
        measurements = list(uow.vswr.list_for_serial(serial.id))
        registry = {item.id: item for item in uow.instruments.list()}
        sifted_defects = uow.qc_reviews.defects([review.id for review in reviews])
        passport_doc = SqlAlchemyPassportDocumentRepository(uow.session).latest_by_serial([serial.id]).get(serial.id)
        passport_issued_at = _iso(passport_doc.issued_at) if passport_doc is not None else None
        passport_issued_local = passport_doc.issued_local.isoformat() if passport_doc is not None else None
    latest = latest_reviews(reviews).get(serial.id)
    item = _item(serial, latest, task.project, sifted_defects, sent_to_rework(reviews))
    if box_note is not None and box_note.state:   # изделие брака коробки — словами журнала, как в окне КБ
        item.update(state=box_note.state, state_name=box_note.name)
    _with_box_acceptance(item, serial, latest, accepted_in)
    open_review = latest if latest is not None and latest.state is ReviewState.OPEN else None
    checks = open_review.checks if open_review else (latest.checks if latest is not None and item["state"] != "waiting" else checklist)
    attempt = item["attempt"]
    vswr = current_vswr(measurements[-1] if measurements else None, vswr_since(reviews, attempt)) if item["state"] in ("waiting", "open") else None
    in_queue = any(unit.id == serial.id for unit in (*queue.reviewed, *queue.waiting))
    can_check = item["state"] in ("waiting", "open") and (in_queue or (latest is None and queue.free_slots > 0
                                                                       and serial.status is SerialStatus.IN_PROGRESS))
    blocked = "" if can_check or item["state"] not in ("waiting", "open") else (
        "Изделие ещё не сдано в ОТК: сданных изделий задания нет или все уже на проверке")
    if box_note is not None and box_note.refusal:   # решает коробка: та же причина, что у отказа команд изделия
        can_check, blocked = False, box_note.refusal
    usable = _usable(list(registry.values()), now)
    suggested = {entry["purpose"]: entry["id"] for entry in plan["instruments"]}
    analyser = next((entry["id"] for entry in plan["instruments"] if entry["purpose"] == "КСВН"), None)
    handed = max((box.closed_at or box.created_at for box in boxes), default=None)
    vswr_check = next((check for check in checks if check.kind == "vswr"), None)
    judged = vswr if vswr is not None else next(
        (entry for entry in measurements if vswr_check is not None and entry.id == vswr_check.vswr_measurement_id), None)
    if judged is None and item["state"] not in ("waiting", "open") and measurements:
        # QUALITY-19: решённое без ссылки на замер (брак, доработка, списание) — затухание того же замера, что плитка
        # КСВН окна (последний замер изделия, `measurements[0]` ответа).
        judged = measurements[-1]
    otk: OtkState = context["otk"]
    # ЭТК велит мерить изделие (само или образец его группы), а годного замера нет — карточка просит замер
    # (`qc_items.witness_of`, как паспорт); `vswr_witness` — чей замер покрывает изделие.
    unread = etk_unread(context)
    with factory() as uow:
        note = (auto_accept_notes(uow, [serial.id], lambda _serial_id: unread).get(serial.id, "")
                if item["state"] in ("waiting", "open") and not (box_note is not None and box_note.refusal) else "")
        # ЭТК не прочитана — свидетеля нет: паспорта нет, причина — «ЭТК не прочитана» (`withheld_serials`).
        rule = context_vswr_rule(context)
        witness = None if unread else item_witness(uow, serial, latest, rule.planned)
        if not unread and box_note is None and (latest is not None or in_queue):
            # Ждёт ли замера — по правилу приёмки: на сплошном контроле изделие мерится само, образец его не покрывает.
            _wait_for_measure(item, latest, item_witness(uow, serial, latest, rule.witness) if otk.escalated else witness)
        rf_roles = {item_id: details.role for item_id, details in RfRepository(uow.session).list().items()}
    missing = unread or (witness is not None and not witness.passes)
    item.update(otk_sample=otk.sampled and otk.in_sample(serial.position), accepted_by_sample=accepted_by_sample(latest),
                otk_control=otk.as_json(), vswr_missing=missing,
                vswr_witness=witness.as_json() if witness is not None else None)
    fresh = checklist_points(_facts(plan, context, serial))
    judged_note = _judged_note(vswr, plan, task)
    return {
        "nav": _nav(task_serials, serial, list(queue.waiting), task.project),
        "executor_points": fresh.executor,
        "item": {**item, "task": _task_result(task), "etk": plan["etk"], "handed_at": _iso(handed),
                 "status": serial.status.value, "can_check": can_check, "blocked": blocked,
                 "can_measure": can_measure(serial, item["state"]),
                 "passport_available": passport_ready(serial, latest, missing),
                 # «Выпущен» — только когда документ паспорта есть; иначе паспорт лишь «готов к печати» (одно правило с реестром).
                 "passport_issued_at": passport_issued_at, "passport_issued_local": passport_issued_local,
                 # Почему паспорта нет, хотя ОТК решило: нужен замер КСВН (текст правила свидетеля).
                 "vswr_gap": ETK_UNREAD_TEXT if unread else (witness.gap or "") if missing and witness is not None else "",
                 # ЭТК задания не прочитана: текст на экране (шапка окна, кнопка паспорта), печать — отказ сервера (409).
                 "etk_unread": ETK_UNREAD_TEXT if unread else "",
                 # Годный замер, автоприёмка не выполнена (ЭТК не прочитана) — примите вручную.
                 "auto_accept_note": note,
                 "state_label": STATE_NAMES.get(latest.state) if latest else item["state_name"]},
        "checks": [{
            "position": check.position, "kind": check.kind, "title": check.title,
            "criterion": check.criterion + (judged_note if check.kind == "vswr" else ""),
            # Пункты ОТК: свежие из ЭТК (kind есть и в записанной попытке); у записанных раньше — по «; » из сохранённого критерия.
            "points": _check_points(check, fresh.by_kind, judged_note),
            "source": check.source, "tools": check.tools, "required": check.required, "result": check.result,
            "value": check.value, "out_of_tolerance": out_of_tolerance(check),
            "instrument_id": str(check.instrument_id) if check.instrument_id else None,
            "suggested_instrument_id": suggested.get({"dimensions": "Размеры", "continuity": "Прозвонка"}.get(check.kind, "")),
            "checked_by": check.checked_by, "checked_at": _iso(check.checked_at),
        } for check in checks],
        "vswr": _vswr_result(vswr, registry),
        "loss": _loss_result(vswr_check, judged, context.get("loss_norm")),
        "measurements": [_vswr_result(entry, registry) for entry in reversed(measurements)],
        "attempts": [{"attempt": review.attempt, "state": review.state.value, "state_name": STATE_NAMES[review.state],
                      "decided_at": _iso(review.decided_at), "inspector": review.inspector_name, "reason": review.reason,
                      "defect_number": review.defect_number, "defect_character": review.defect_character,
                      "disposition": review.disposition.value if review.disposition else None}
                     for review in reversed(reviews)],
        "instruments": [{"id": str(entry.id), "inventory_number": entry.inventory_number, "name": entry.name,
                         "verification_due": day_text(entry.verification_due), "without_verification": False,
                         # ВАЦ ли прибор — то же правило, что у записи замера (`vswr.is_vna`: роль ВЧ-карточки), #1291.
                         "is_vna": is_vna(entry, rf_roles.get(entry.id, "unknown"))} for entry in usable] + [
            {"id": str(entry.id), "inventory_number": entry.inventory_number, "name": entry.name,
             "verification_due": None, "without_verification": True, "is_vna": False}
            for entry in usable_controls(registry.values())],
        "defects": plan["defects"], "sto": plan["sto"],
        "machine": {"vna": bool(context["coax"]), "analyser_id": analyser,
                    "link": f"?section=machines&tab=vna&otk_serial={serial.factory_number or serial.serial_number}"},
    }


def _check_points(check, fresh: Mapping[str, list[str]], judged_note: str) -> list[str]:
    """Пункты проверки для окна: свежие из ЭТК только пока критерий записанной попытки с ними совпадает (иначе ЭТК
    поменялась — верим записанному), у записанных раньше — сохранённый критерий, разрезанный по «; »."""
    points = fresh.get(check.kind)
    if points and "; ".join(points) == check.criterion:
        return list(points) + ([judged_note.removeprefix("; ")] if check.kind == "vswr" and judged_note else [])
    return list(dict.fromkeys(part.strip() for part in check.criterion.split("; ") if part.strip()))


class CheckInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=0)
    result: Literal["ok", "fail"] | None = None
    value: str = Field(default="", max_length=500)
    instrument_id: UUID | None = None


class DecisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=0)
    decision: Literal["accept", "rework", "reject"]
    reason: str = Field(default="", max_length=2000)
    defect_character: str = Field(default="", max_length=255)
    defect_description: str = Field(default="", max_length=4000)
    # Дефекты СТО / свои (1–10; проверка — как в «Принять партию»): у «Брак» вместо пары character+description.
    defects: list[BatchDefectInput] | None = Field(default=None, max_length=100)


class DispositionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)
    disposition: DefectDisposition
    act_reference: str = Field(min_length=1, max_length=2000)


@router.post("/qc/items/{serial_id}/checks/{position}")
def qc_item_check(serial_id: UUID, position: int, payload: CheckInput,
                  principal: Annotated[Principal, Depends(production_quality_principal)], now: Now, factory: Factory,
                  techcards: Techcards, refs: Refs) -> dict:
    serial, _task_, plan, _context, checklist = _prepared(serial_id, now, factory, techcards, refs)
    if etk_unread(_context):   # строк чек-листа по непрочитанной ЭТК нет — и попытка не открывается
        raise HTTPException(status_code=409, detail=ETK_UNREAD_REFUSAL)
    review = _execution(lambda: record_check(RecordCheckCommand(
        serial_id=serial.id, position=position, result=payload.result, value=payload.value,
        instrument_id=payload.instrument_id, expected_version=payload.version, checklist=checklist,
        etk_revision=plan["etk"]["revision"], actor=principal.actor, now=now), factory()))
    return {"version": review.version, "attempt": review.attempt}


@router.post("/qc/items/{serial_id}/decision")
def qc_item_decision(serial_id: UUID, payload: DecisionInput,
                     principal: Annotated[Principal, Depends(production_quality_principal)], now: Now,
                     factory: Factory, techcards: Techcards, refs: Refs, warehouse: Warehouse) -> dict:
    serial, task, plan, _context, checklist = _prepared(serial_id, now, factory, techcards, refs)
    defects = (catalogued_defects(payload.defects, catalogue_by_code(plan))
               if payload.defects and payload.decision != "accept" else ())
    review = _execution(lambda: decide_item(DecideItemCommand(
        serial_id=serial.id, decision=payload.decision, expected_version=payload.version, checklist=checklist,
        etk_revision=plan["etk"]["revision"], actor=principal.actor, now=now, reason=payload.reason,
        defect_character=payload.defect_character, defect_description=payload.defect_description,
        defects=defects, vswr=context_vswr_rule(_context)), factory()))
    covered: list[UUID] = []
    otk: OtkState = _context["otk"]
    if otk.sampled:
        # «Контроль ОТК» с выборкой: «Годен» образца принимает сданные изделия его группы «по выборке»; паспорт — на
        # партию, когда решено последнее изделие задания (паспортов изделий нет).
        if review.state is ReviewState.ACCEPTED:
            covered = _accept_covered_quietly(task, principal.actor, now, factory, techcards, refs)
        passport = print_batch_when_complete(task, principal.actor, now, factory, techcards, refs, warehouse)
    else:
        # «Годен» — паспорт сразу на принтер ОТК, как после годного замера (0229; включено «сразу после замера»);
        # паспорт — у любого принятого изделия, не только у сборки с замером (владелец 03.12.2026).
        passport = (print_after_accept(task, serial.position, f"accept:{review.id}", principal.actor, now, factory,
                                       techcards, refs, warehouse)
                    if review.state is ReviewState.ACCEPTED and warehouse is not None else "")
        print_after_waiting(task, principal.actor, now, factory, techcards, refs, warehouse)
    return {"state": review.state.value, "state_name": STATE_NAMES[review.state], "defect_number": review.defect_number,
            "attempt": review.attempt, "passport": passport, "accepted_by_sample": len(covered)}


@router.get("/qc/items/{serial_id}/defect-catalogue")
def qc_item_defect_catalogue(serial_id: UUID, _principal: Annotated[Principal, Depends(qc_view_principal)], now: Now,
                             factory: ReadFactory, techcards: Techcards, refs: Refs) -> dict:
    """Дефекты СТО для окна «Брак» изделия — тот же список и быстрые кнопки, что в «Принять партию»."""
    _serial_, _task_, plan, context, _checklist_ = _prepared(serial_id, now, factory, techcards, refs)
    continuity = any(check["kind"] == "continuity" for check in plan["checks"])
    return {"defects": catalogue_view(list(catalogue_by_code(plan).values()), quick_codes(plan, bool(context["coax"]), continuity))}


def _accept_covered_quietly(task, actor, now: datetime, factory, techcards, refs) -> list[UUID]:
    """Приёмка по выборке сразу после «Годен» образца: решение образца уже записано — сбой здесь его не отменяет
    (изделия примет кнопка «Принять по выборке»)."""
    try:
        return accept_covered(task, actor, now, factory, techcards, refs)
    except (ProductionValidationError, ConcurrentProductionUpdate, KeyError) as error:
        log.info("ОТК %s: приёмка по выборке не выполнена — %s", task.number, error)
        return []


@router.post("/qc/items/{serial_id}/disposition")
def qc_item_disposition(serial_id: UUID, payload: DispositionInput,
                        principal: Annotated[Principal, Depends(production_edit_principal)], now: Now,
                        factory: Factory, techcards: Techcards, refs: Refs, warehouse: Warehouse) -> dict:
    _serial_, _task_, _plan, context, _checklist_ = _prepared(serial_id, now, factory, techcards, refs)
    review = _execution(lambda: dispose_item(DisposeItemCommand(
        serial_id=serial_id, disposition=payload.disposition, act_reference=payload.act_reference,
        expected_version=payload.version, actor=principal.actor, now=now, vswr=context_vswr_rule(context)), factory()))
    # Списание последнего изделия задания с паспортом на партию — паспорт на партию на принтер ОТК.
    passport = (print_batch_when_complete(_task(factory, _serial(factory, serial_id).task_id), principal.actor, now,
                                          factory, techcards, refs, warehouse) if review.final else "")
    return {"disposition": review.disposition.value if review.disposition else None,
            "box_id": str(review.box_id) if review.box_id else None, "passport": passport}


class AcceptBatchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int | None = Field(default=None, ge=1)


@router.post("/qc/tasks/{task_id}/accept-batch")
def qc_task_accept_batch(task_id: UUID, payload: AcceptBatchInput,
                         principal: Annotated[Principal, Depends(production_quality_principal)], now: Now,
                         factory: Factory, techcards: Techcards, refs: Refs, warehouse: Warehouse) -> dict:
    """«Принять по выборке» (ЭТК «Контроль ОТК» 1 шт. на партию / 1 из N) или «Принять без проверки» (без проверки):
    сданные изделия, покрытые годным образцом, — «Годен» по выборке; без проверки — все сданные. `version` — версия
    задания на экране (иначе без проверки версии; запись всё равно под замком задания). Сплошной контроль или нечего
    принять — 422 с причиной; изделие без годного замера КСВН, которого требует ЭТК, — 409 с номерами (паспорт без
    замера не выдаётся). → {accepted, passport}."""
    task = _task(factory, task_id)
    try:
        accepted = _execution(lambda: accept_covered(task, principal.actor, now, factory, techcards, refs,
                                                     expected_version=payload.version, strict=True))
    except VswrMissing as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    passport = print_batch_when_complete(task, principal.actor, now, factory, techcards, refs, warehouse)
    return {"accepted": len(accepted), "serial_ids": [str(item) for item in accepted], "passport": passport}


class ScrapReworkRestInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pieces: int = Field(ge=1)   # сколько штук на доработке видел человек (изменилось — 409)
    reason: str = Field(min_length=1, max_length=2000)


@router.post("/qc/rejections/{inspection_id}/scrap-rework-rest")
def qc_scrap_box_rework_rest(inspection_id: UUID, payload: ScrapReworkRestInput,
                             principal: Annotated[Principal, Depends(production_edit_principal)], now: Now,
                             factory: Factory) -> dict:
    """«Списать остаток доработки» брака коробки ОТК с решением «Доработка» (`qc_pieces.scrap_box_rework_rest`): право —
    как у решения по браку коробки (правка производства). → {inspection_id, scrapped}."""
    scrapped = _execution(lambda: scrap_box_rework_rest(ScrapBoxReworkRestCommand(
        inspection_id=inspection_id, pieces=payload.pieces, reason=payload.reason, actor=principal.actor, now=now,
    ), factory()))
    return {"inspection_id": str(inspection_id), "scrapped": scrapped}


# --- Брак коробки ОТК: возврат доработки, «как есть», «Исправить решение» (шаг T2, `qc_pieces`) -----------------------


def _decision_result(decision) -> dict[str, Any] | None:
    if decision is None:
        return None
    return {"id": str(decision.id), "disposition": decision.disposition.value, "decided_by": decision.decided_by,
            "decided_at": decision.decided_at.isoformat(), "act_reference": decision.act_reference}


@router.get("/qc/rejections/{inspection_id}/pieces")
def qc_rejection_pieces(inspection_id: UUID, _principal: Annotated[Principal, Depends(rework_view_principal)],
                        factory: ReadFactory) -> dict:
    """Брак коробки поштучно: решение, версия для команд (`version`), штуки по состояниям и каждое изделие — его
    состояние (`qc_pieces.piece_word`: pending, rework, rechecking, scrapped, conceded, accepted, rejected_again) и
    коробка R, если сдано после доработки."""
    with factory() as uow:
        inspection = uow.qc.get(inspection_id)
        if inspection is None:
            raise HTTPException(status_code=404, detail="Брак коробки не найден")
        box = uow.boxes.get(inspection.box_id)
        task = uow.production.get(box.task_id) if box is not None else None
        if box is None or task is None:
            raise HTTPException(status_code=404, detail="Коробка или задание брака не найдены")
        decision = uow.qc.decision_for(inspection.id)
        pieces = list(uow.qc.rejected_pieces_of(inspection.id))
        serials = {serial.id: serial for serial in uow.serials.list_for_task(task.id)}
        boxes = {box_id: uow.boxes.get(box_id) for box_id in {piece.rework_box_id for piece in pieces} if box_id}
    rows = []
    for piece in pieces:
        serial = serials.get(piece.serial_id)
        rework_box = boxes.get(piece.rework_box_id) if piece.rework_box_id else None
        rows.append({
            "serial_id": str(piece.serial_id), "position": serial.position if serial else None,
            "number": (serial.factory_number or serial.serial_number) if serial else "",
            "short": short_number(serial, task.project) if serial else "", "state": piece_word(piece),
            "released_at": _iso(piece.released_at), "closed_at": _iso(piece.closed_at), "closed_by": piece.closed_by,
            "rework_box": ({"id": str(rework_box.id), "code": rework_box.code or rework_box.number,
                            "version": rework_box.version} if rework_box is not None else None),
        })
    rows.sort(key=lambda row: (row["position"] or 0, row["serial_id"]))
    return {"inspection_id": str(inspection.id), "defect_number": inspection.defect_number,
            "box": box.code or box.number, "task": _task_result(task), "rejected": inspection.rejected,
            "decision": _decision_result(decision), "version": pieces_version(decision, pieces),
            "counts": reject_counts(pieces), "pieces": rows}


class BoxReworkHandInInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    numbers: list[str] = Field(min_length=1, max_length=1000)   # заводские или серийные номера, как набраны
    version: str = Field(min_length=1, max_length=64)            # версия брака из GET …/pieces (изменилась — 409)


@router.post("/qc/rejections/{inspection_id}/rework-hand-in")
def qc_box_rework_hand_in(inspection_id: UUID, payload: BoxReworkHandInInput,
                          principal: Annotated[Principal, Depends(production_view_work_principal)], now: Now,
                          factory: Factory) -> dict:
    """«Сдать после доработки» по браку коробки (`qc_pieces.hand_in_box_rework`): номера штук с доработки — в новую
    коробку R для ОТК (без сдач: «сделано» не растёт). Право: правка «Заданий»; участник задания — или правка
    производства вместо участия. Любой КБ: коробку R ОТК принимает коробкой и там, где остальные изделия проверяет по
    номерам. → {box, serial_ids, handed, rest, version}."""
    privileged = principal.full_access or section_allowed(principal, ("production",), "edit")
    try:
        result = _execution(lambda: hand_in_box_rework(HandInBoxReworkCommand(
            inspection_id=inspection_id, numbers=tuple(payload.numbers), version=payload.version,
            actor=principal.actor, now=now, privileged=privileged), factory()))
    except NotTaskMember as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    return {"box": _box_result(result.box), "serial_ids": [str(item) for item in result.serial_ids],
            "handed": len(result.serial_ids), "rest": result.rest, "version": result.version}


class CancelHandInInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)                                   # версия коробки R (`rework_boxes[].version`)
    reason: str = Field(min_length=1, max_length=2000)


@router.post("/qc/rework-boxes/{box_id}/cancel")
def qc_cancel_box_rework_hand_in(box_id: UUID, payload: CancelHandInInput,
                                 principal: Annotated[Principal, Depends(production_view_work_principal)], now: Now,
                                 factory: Factory) -> dict:
    """«Отменить сдачу после доработки» по браку коробки (`qc_pieces.cancel_box_rework_hand_in`): коробка R, которую
    ОТК ещё не принимал, удаляется, её штуки снова на доработке. Право: правка «Заданий»; тот, кто сдал (участник
    задания), — или правка производства. Outbox нет. → {inspection_id, box_id, serial_ids, pieces, version}."""
    privileged = principal.full_access or section_allowed(principal, ("production",), "edit")
    try:
        result = _execution(lambda: cancel_box_rework_hand_in(CancelHandInCommand(
            box_id=box_id, expected_version=payload.version, reason=payload.reason, actor=principal.actor, now=now,
            privileged=privileged), factory()))
    except NotTaskMember as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    return {"inspection_id": str(result.inspection_id), "box_id": str(box_id),
            "serial_ids": [str(item) for item in result.serial_ids], "pieces": len(result.serial_ids),
            "version": result.version}


class ReplaceBoxDecisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    disposition: DefectDisposition
    act_reference: str = Field(min_length=1, max_length=2000)
    version: str = Field(min_length=1, max_length=64)            # версия брака из GET …/pieces (изменилась — 409)


@router.post("/qc/rejections/{inspection_id}/replace-decision")
def qc_replace_box_decision(inspection_id: UUID, payload: ReplaceBoxDecisionInput,
                            principal: Annotated[Principal, Depends(production_edit_principal)], now: Now,
                            factory: Factory, techcards: Techcards) -> dict:
    """«Исправить решение» по браку коробки (`qc_pieces.replace_box_decision`): право — как у решения (правка
    производства); «Использовать как есть» — через проверку класса дефекта и годного замера КСВН (409 с причиной).
    → {decision, pieces, box (коробка C допуска или null), version, overrun (null; иначе «Списание» сняли, когда замену уже
    запустили: launched — всего, written_off — из него списано, run, over, replacements, text — предупреждение, решение записано)}."""

    result = _execution(lambda: replace_box_decision(ReplaceBoxDecisionCommand(
        inspection_id=inspection_id, disposition=payload.disposition, act_reference=payload.act_reference,
        version=payload.version, actor=principal.actor, now=now, use_as_is_refusal=box_use_as_is_refusal,
        accepted_guard=box_vswr_guard(techcards),
        kb_run=(lambda task: _kb_run(techcards, task.project, task.item)) if techcards is not None else None), factory()))
    overrun = result.overrun
    return {"decision": _decision_result(result.decision), "pieces": result.pieces,
            "box": _box_result(result.box) if result.box is not None else None, "version": result.version,
            "overrun": None if overrun is None else {
                "launched": overrun.launched + overrun.written_off, "written_off": overrun.written_off, "run": overrun.run,
                "over": overrun.over,
                "replacements": list(overrun.replacements), "text": overrun.text}}


# --- Доработка у монтажника («Мои задания») ---------------------------------------------------------------------------


@router.get("/qc/rework")
def qc_rework(principal: Annotated[Principal, Depends(rework_view_principal)], factory: ReadFactory,
              task_id: UUID | None = None, operation_id: UUID | None = None) -> dict:
    """Доработка монтажника («Мои задания»). Без параметров — всё, что должно на заданиях, где вызывающий — УЧАСТНИК
    (команда или исполнитель операции; правка производства чужих заданий не добавляет — для них доска ОТК), одним
    чтением, отменённые — нет. С `task_id` и `operation_id` (финальная операция) — одно задание, как в его карточке.
    `items` — изделия, отправленные на доработку решением по изделию: сдаются по одному (`rework-done`).
    `box_rework` — браки коробок (`qc_pieces`), по которым монтажнику есть что делать: штуки на доработке (их номера —
    `items`; сдаются «Сдать после доработки» по браку) или сданные и ждущие ОТК в коробке R (`rework_boxes`: пока
    `inspected` false и решение «Доработка» — «Отменить сдачу»). ОТК принял R и на доработке пусто — брака здесь нет;
    снова забракованное — новый брак, появится с решением «Доработка»."""
    if (task_id is None) != (operation_id is None):
        raise HTTPException(status_code=422, detail="Для одного задания укажите и задание, и его финальную операцию")
    with factory() as uow:
        if task_id is None:
            tasks = uow.qc.rework_tasks(principal.actor.id)
        else:
            task = uow.production.get(task_id)
            tasks = [task] if task is not None and task.final_operation.id == operation_id else []
        if not tasks:
            return {"items": [], "box_rework": []}
        ids = [task.id for task in tasks]
        serials = uow.serials.on_rework(ids)
        listed = uow.qc.rejection_list(ids)
        facts = uow.qc.rejection_facts(ids)
        on_box = {piece.serial_id for pieces, _boxes in facts.values() for piece in pieces if piece.at_rework}
        by_item = [serial for serial in serials if serial.id not in on_box]
        reasons = uow.qc_reviews.rework_reasons([serial.id for serial in by_item])
    # Ключи задания и брака — те же имена и смысл, что у `GET /qc/rejections`.
    of_task = {task.id: {"task_id": str(task.id), "project": task.project,
                         "item_index": str(task.item or "").strip().rsplit(".", 1)[-1]} for task in tasks}
    projects = {task.id: task.project for task in tasks}
    order = {task.id: index for index, task in enumerate(tasks)}

    def named(serial: SerialUnit) -> dict[str, Any]:
        return {"serial_id": str(serial.id), "short": short_number(serial, projects[serial.task_id]),
                "number": serial.factory_number or serial.serial_number}

    box_rework = []
    for row in sorted(listed, key=lambda row: order[row["task_id"]]):
        inspection, decision = row["inspection"], row["decision"]
        pieces, boxes = facts.get(inspection.id) or ([], {})
        at_rework = {piece.serial_id for piece in pieces if piece.at_rework}
        counts = reject_counts(pieces)
        if not at_rework and not counts["rechecking"]:
            continue
        box_rework.append({
            **of_task[row["task_id"]], "inspection_id": str(inspection.id), "defect_number": inspection.defect_number,
            "reason": inspection.defect_description, "by_items": row["by_items"],
            "decision": _decision_result(decision),
            "version": pieces_version(decision, pieces), "pieces": counts, "rework_boxes": rework_boxes(boxes),
            "items": [named(serial) for serial in serials if serial.id in at_rework],   # по порядку номеров
        })
    items = []
    for serial in sorted(by_item, key=lambda serial: (order[serial.task_id], serial.position)):
        reason, attempt = reasons.get(serial.id, ("", 1))
        items.append({**of_task[serial.task_id], **named(serial), "reason": reason, "attempt": attempt})
    return {"items": items, "box_rework": box_rework}


@router.post("/my/serials/{serial_id}/rework-done")
def qc_rework_done(serial_id: UUID, principal: Annotated[Principal, Depends(production_view_work_principal)], now: Now,
                   factory: Factory, techcards: Techcards, refs: Refs) -> dict:
    """Монтажник сдал изделие после доработки: новая попытка ОТК открыта сейчас. Участник задания; мастер
    («Ресурсное планирование» на правку) и администратор — за любого."""
    with factory() as uow:
        found = uow.qc_reviews.serial(serial_id)
        piece = next((item for item in uow.qc.rejected_pieces([found.task_id])
                      if item.serial_id == found.id and item.open), None) if found is not None else None
        inspection = uow.qc.get(piece.inspection_id) if piece is not None else None
    if inspection is not None:
        # Брак коробки (`qc_pieces`) сдают по браку коробки номерами — в коробку, которую примет ОТК, а не по одному.
        raise HTTPException(status_code=422, detail=(
            f"Изделие на доработке по браку коробки {inspection.defect_number or ''} — его сдают «Сдать после "
            "доработки» по этому браку (номерами, в коробку для ОТК), а не по одному"))
    serial, _task_, plan, _context, checklist = _prepared(serial_id, now, factory, techcards, refs)
    privileged = principal.full_access or section_allowed(principal, ("production",), "edit")
    try:
        review = _execution(lambda: rework_done(serial.id, principal.actor, now, factory(), checklist=checklist,
                                                etk_revision=plan["etk"]["revision"], privileged=privileged))
    except NotTaskMember as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    return {"serial_id": str(serial.id), "status": SerialStatus.IN_PROGRESS.value, "attempt": review.attempt}


# «Принять партию» (владелец 07.12.2026) — свой файл, маршруты на этом же роутере (`/api/production/qc/...`).
from . import qc_batch_accept  # noqa: E402

router.add_api_route("/qc/tasks/{task_id}/batch-accept", qc_batch_accept.qc_batch_accept_view, methods=["GET"])
router.add_api_route("/qc/tasks/{task_id}/batch-accept", qc_batch_accept.qc_batch_accept, methods=["POST"])
