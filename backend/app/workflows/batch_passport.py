"""«Паспорт на партию» (владелец 03.12.2026: «… проверку выборочно одной шт из всех или из 50 … или вообще проверки не
будет; и соответственно на основе этого выдавать паспорт на партию»).

Партия — одно производственное задание (ПЗ). Задание, чья ЭТК говорит «Контроль ОТК: 1 шт. на партию / выборочно 1 из
N / без проверки» (`otk_sample.OtkState.sampled`), получает один паспорт на партию вместо паспортов изделий: «Паспорт»
по изделию, его PDF, печать и электронный паспорт по QR изделия показывают паспорт его партии.

- Номер «ПС.<проект>.<КБ>.П<n>»: n закрепляется первой выдачей (архив 0236) — наибольший уже выданный n того же
  проекта и изделия + 1, под замком задания и проекта; номер первой выдачи UNIQUE, гонка — следующий номер. До первой
  выдачи JSON и экраны показывают номер, который будет выдан.
- Содержание — тот же лист, что паспорт изделия (`passport_sheet.py`): шапка «Паспорт на партию» с номером и QR
  (электронный паспорт первого принятого изделия); раздел 1 — наименование, обозначение, количество в партии
  (принятые ОТК), заводские номера, заказ, получатель, ЭТК, комплект поставки; раздел 2 — технические данные ЭТК;
  раздел 3 — свидетельство о приёмке партии, строка «Контроль ОТК: …», отметка о сплошном контроле, таблица
  проверенных изделий (заводской №, проверка, ☑ Годно ☐ Не годно, средство контроля и дата; у образцов сборки — КСВН и
  затухание) и графики КСВН образцов; разделы 4, 5, штамп и подписи.
- Выдаётся, когда принято хоть одно изделие; архив — `production_batch_passport_documents` (основание — отпечаток
  принятых изделий и вердиктов образцов: новое — новая версия).
- Печать: `POST …/batch-passport/print` и сразу, когда решено последнее изделие задания (`print_batch_when_complete`,
  ключ «batch:<задание>:<версия>» от одного системного заказчика печати — UNIQUE очереди печати пропускает одно
  задание на версию, кто бы ни закрыл партию; если на принтере ОТК включено «сразу»).

API (`/api/production/qc`): `GET /tasks/{id}/batch-passport` (JSON: number, quantity, numbers, control, …,
`available`, `pdf_url`, `public_url`), `GET /tasks/{id}/batch-passport.pdf`, `POST /tasks/{id}/batch-passport/print`.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import datetime
import hashlib
import json
import logging
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError

from app.modules.production.api import production_uow_factory, techcards_uow_factory
from app.modules.production.autoplan_api import references_uow_factory
from app.modules.production.passport_documents import REISSUE
from app.modules.production.qc_items import (
    ReviewState,
    _aware,
    accepted_by_batch,
    accepted_by_sample,
    conceded,
    covering_sample,
    hand_in_waits,
    latest_reviews,
    left_others_waiting,
    task_complete,
    vswr_witnesses,
)
from app.modules.production.traceability import SerialStatus, default_designation, factory_project
from app.modules.production.vna_profiles import stand_note_of
from app.modules.production.vswr import LATE_KEY, VswrMeasurement, VswrVerdict
from app.shared.clock import shop_now
from app.shared.fraxis_document import COMPANY, FraxisPdf
from app.shared.http_auth import Principal, production_quality_principal
from app.shared.identity import Actor
from app.shared.public_url import item_passport_url
from app.shared.stored_files import file_response

from .coax_passport_archive import decision_stamp, otk_accepted_status, printed_as_issued
from .coax_passport_form import made_on
from .coax_passport_pdf import (
    PANEL_EXTRA,
    _panel,
    chart_axis,
    chart_panels,
    above_norm,
    allowance_text,
    number,
    peak_frequency,
)
from .coax_vswr_api import _customer, _task, otk_head, passport_print_principal
from .item_passport import (RESULTS, _local, box_concession_facts, concession_facts, instrument_tool, is_coax,
                            technical_groups)
from .otk_passport_print import Printer, PrintInput, Warehouse, _queue
from .otk_sample import ETK_UNREAD_TEXT, OtkState, coax_vswr_control, otk_state, read_task_etk
from .passport_sheet import (
    DASH,
    ITEM_RESOURCES,
    checklist_table,
    concession_text,
    created_of,
    day,
    item_grid,
    legal,
    legal_blocks,
    product_designation,
    qr,
    signs,
)

router = APIRouter(prefix="/api/production/qc", tags=["production"])
Factory = Annotated[Callable[[], Any], Depends(production_uow_factory)]
Techcards = Annotated[Callable[[], Any] | None, Depends(techcards_uow_factory)]
Refs = Annotated[Callable[[], Any] | None, Depends(references_uow_factory)]
Now = Annotated[datetime, Depends(shop_now)]
log = logging.getLogger(__name__)

BATCH = "batch"   # `kind` паспорта на партию
CHART_SAMPLES = 4   # графики КСВН — первых K образцов, дальше — только строки таблицы
NOT_AVAILABLE = "Паспорт на партию выдаётся после приёмки ОТК хотя бы одного изделия партии"
TABLE_HEADINGS = ("Заводской №", "Проверка / норма", "Результат", "Средство контроля, дата")
STANDARD = "ГОСТ Р ИСО 2859-1"
BATCH_ACCEPTANCE_TEXT = (
    "{company} изготовило партию изделий {name}, обозначение {designation}, в количестве {quantity} шт., заводские "
    "номера {numbers}, по чертежу и техническим характеристикам заказчика. Изготовитель отвечает за качество "
    "изготовления изделий партии. {result} Управление производством и выпуск продукции осуществляются в соответствии "
    "с пп. 8.5.1 и 8.6 ГОСТ Р ИСО 9001-2015 и IPC/WHMA-A-620E, класс 3. Пригодность изделий для работы в конкретной "
    "аппаратуре при условиях эксплуатации, неизвестных изготовителю, настоящим паспортом не подтверждается."
)
BATCH_ACCEPTED = ("По результатам приёмки ОТК подтверждает соответствие изделий партии требованиям чертежа и "
                  "согласованным техническим характеристикам.")
BATCH_PENDING = "Приёмка ОТК партии не проведена — документ паспортом не является."
BATCH_CONCESSION = (", кроме {numbers}: допущено с отклонением по решению о несоответствии (строка допуска в таблице "
                    "проверенных изделий), соответствие в части отклонения не подтверждается.")
# Заказчик автоматической печати паспорта на партию: ключ «batch:<задание>:<версия>» — один на всех (UNIQUE очереди
# печати по заказчику и ключу), поэтому две одновременные «последние» приёмки печатают паспорт один раз.
AUTO_PRINT_REQUESTER = UUID("00000000-0000-0000-0000-0000000ba7c4")


# --- номер и номера ----------------------------------------------------------------------------------------------


BY_BATCH_LINE = "приёмка партией ОТК — приняты сданные изделия, кроме отсеянных"
NO_SAMPLE_CHECK = "приёмка партией ОТК — образец выборки по чек-листу ОТК не проверялся"


def control_line(state: OtkState, *, by_batch: bool = False, samples_checked: bool = True, vswr: str = "") -> str:
    """Строка раздела 3 — что ОТК на деле проверило (QUALITY-M01, ревью #1288): «выборочный … ГОСТ Р ИСО 2859-1» —
    только если образцы выборки ОТК проверило по чек-листу (`samples_checked`), иначе — «приёмка партией ОТК»;
    `by_batch` — паспорт принятых «партией ОТК» при «Контроле ОТК» каждое изделие; `vswr` — строка о КСВН по фактам
    (`vswr_fact`), у КБ без требования КСВН её нет."""
    if by_batch and not state.sampled:
        line = BY_BATCH_LINE
    elif state.mode in ("sample", "batch") and not samples_checked:
        line = NO_SAMPLE_CHECK
    elif state.mode == "sample":
        line = f"выборочный, 1 из {state.every} ({STANDARD})"
    elif state.mode == "batch":
        line = f"выборочный, 1 шт. на партию ({STANDARD})"
    elif state.mode == "none":
        line = "без проверки — приёмка по ЭТК" if vswr else "без проверки — приёмка по ЭТК без измерений"
    else:
        line = "сплошной, каждое изделие"
    return f"{line}; {vswr}" if vswr else line


def vswr_fact(accepted: Sequence[tuple[Any, Any]], witnesses: Mapping[UUID, Any],
              vswr_control: Mapping[str, Any] | None, state: OtkState) -> str:
    """КСВН паспорта на партию по фактам (ревью #1288, п. 4) — по свидетелям правила #1289 (`qc_items.witness_of`):
    у каждого изделия свой замер — «КСВН измерен у каждого изделия»; изделия покрыты образцами — «КСВН: выборочно,
    образцы FRX…1, …, 1 из N»; КСВН не требуется — ""."""
    found = [witnesses.get(serial.id) for serial, _review in accepted]
    if not any(witness is not None for witness in found):
        return ""
    if all(witness is not None and witness.own for witness in found):
        return "КСВН измерен у каждого изделия"
    samples = list(dict.fromkeys(witness.number for witness in found if witness is not None))
    if (vswr_control or {}).get("mode") == "sample":
        every = f"1 из {(vswr_control or {}).get('every')}"
    else:
        every = f"1 из {state.every}" if state.mode == "sample" else "1 шт. на партию"
    return f"КСВН: выборочно, {'образец' if len(samples) == 1 else 'образцы'} {numbers_text(samples)}, {every}"


# Паспорт на партию не строится (QUALITY-06, правило владельца 03.12.2026): фраза «ОТК подтверждает соответствие изделий
# партии» — только про изделия, у которых есть годный замер КСВН, которого требует ЭТК. Кто покрыт — решает одно правило
# #1289 (`qc_items.vswr_witnesses`, по плану ЭТК); здесь — последний рубеж построителя: изделие без годного свидетеля в
# партию не входит, а если всё же оказалось в ней — документа нет.
REFUSED = "Паспорт на партию не выдаётся"


class BatchPassportRefused(ValueError):
    """Паспорт на партию не строится: в партии изделие без годного замера КСВН, которого требует ЭТК (API — 409)."""


def refused_of(passport: Mapping[str, Any]) -> str:
    """Текст отказа паспорта на партию (JSON `refused.text`); паспорт выдаётся — ""."""
    refused = passport.get("refused")
    return str(refused.get("text") or REFUSED) if isinstance(refused, Mapping) and refused else ""


def refusal_of(accepted: Sequence[tuple[Any, Any]], witnesses: Mapping[UUID, Any]) -> dict[str, Any] | None:
    """Почему паспорт на партию из изделий `accepted` не выдаётся (None — выдаётся): у изделия свидетель КСВН
    (`qc_items.VswrWitness`) не годен — причины `gap` с номерами. → {text, numbers}."""
    gaps: dict[str, list[str]] = {}
    for serial, _review in accepted:
        witness = witnesses.get(serial.id)
        if witness is not None and not witness.passes:
            gaps.setdefault(witness.gap or "нет годного замера КСВН", []).append(
                serial.factory_number or f"№ {serial.position}")
    if not gaps:
        return None
    parts = [f"{numbers_text(numbers)} — {gap}" for gap, numbers in gaps.items()]
    return {"text": f"{REFUSED}: " + "; ".join(parts) + ".",
            "numbers": [number for numbers in gaps.values() for number in numbers]}


def _checked_by_otk(serial, review) -> bool:
    """ОТК проверило изделие само, по чек-листу: принято своей попыткой (не «по выборке», не «партией ОТК») или, по
    старому порядку, коробкой ОТК — для строки «Контроль ОТК» (выборочный контроль был, только если образец проверен)."""
    if review is None:
        return otk_accepted_status(serial.status.value, serial.current_box_id is not None)
    return (conceded(review) or review.state is ReviewState.ACCEPTED) and not (
        accepted_by_sample(review) or accepted_by_batch(review))


def samples_checked(accepted: Sequence[tuple[Any, Any]], serials: Sequence[Any], latest: Mapping[UUID, Any],
                    state: OtkState) -> bool:
    """Выборка ЭТК была: каждое изделие проверено ОТК само или его образец ОТК проверило по чек-листу."""
    if state.mode not in ("sample", "batch"):
        return True
    by_position = {serial.position: serial for serial in serials}
    for serial, review in accepted:
        if _checked_by_otk(serial, review):
            continue
        sample = by_position.get(covering_sample(state.mode, state.every, serial.position) or 0)
        if sample is None or sample.id == serial.id or not _checked_by_otk(sample, latest.get(sample.id)):
            return False
    return True


def _tail(number_text: str) -> int | None:
    tail = number_text.rsplit(".", 1)[-1]
    return int(tail) if tail.isdigit() else None


def numbers_text(numbers: Sequence[str]) -> str:
    """Заводские номера партии: подряд — «FRX….1 – FRX….500»; иначе «FRX….: 1–5, 7, 9–12» (k по порядку)."""
    if not numbers:
        return ""
    if len(numbers) == 1:
        return numbers[0]
    prefixes = {item.rsplit(".", 1)[0] for item in numbers}
    tails = [_tail(item) for item in numbers]
    if len(prefixes) != 1 or any(tail is None for tail in tails):
        return ", ".join(numbers)
    ordered = sorted(tails)
    if ordered == list(range(ordered[0], ordered[0] + len(ordered))):
        prefix = next(iter(prefixes))
        return f"{prefix}.{ordered[0]} – {prefix}.{ordered[-1]}"
    runs: list[tuple[int, int]] = []
    for tail in ordered:
        if runs and tail == runs[-1][1] + 1:
            runs[-1] = (runs[-1][0], tail)
        else:
            runs.append((tail, tail))
    parts = [f"{start}–{end}" if end > start else str(start) for start, end in runs]
    return f"{next(iter(prefixes))}.: {', '.join(parts)}"


def task_number(uow, task, archived: Sequence[Any], first_factory_number: str) -> str:
    """Номер паспорта на партию задания: выданный (первой выдачей) или тот, что будет выдан сейчас — наибольший выданный
    n проекта и изделия + 1."""
    if archived:
        return archived[0].number
    return batch_number(task, first_factory_number, uow.batch_passport_documents.next_seq(task.project, task.item))


def batch_number(task, first_factory_number: str, seq: int) -> str:
    """«ПС.<проект>.<КБ>.П<n>»: проект и изделие — как в заводском номере партии (без «FRX.»)."""
    base = product_designation(first_factory_number)
    base = base[4:] if base.upper().startswith("FRX.") else base
    if not base:
        base = ".".join(part for part in (factory_project(task.project), default_designation(task.item) or task.item)
                        if part)
    return f"ПС.{base}.П{seq}"


# --- JSON --------------------------------------------------------------------------------------------------------


def _accepted(serial, review) -> bool:
    """Принято ОТК: статус «Принято ОТК» / «Сдано на ГП» или окончательное «годное» решение; «использовать как есть» —
    и пока коробка не закрыта (изделие ещё числится «Брак»), паспорт тогда — со строкой допуска (QUALITY-05)."""
    if otk_accepted_status(serial.status.value, serial.current_box_id is not None):
        return True
    return (review is not None and review.final and review.accepted_outcome
            and (serial.status is not SerialStatus.DEFECT or conceded(review)))


def _vswr_rows(number_text: str, measurement, instruments: Mapping[UUID, Any]) -> list[dict[str, Any]]:
    """КСВН и затухание образца сборки — строки таблицы проверенных изделий."""
    tool = instrument_tool(instruments.get(measurement.instrument_id)) or "ВАЦ"
    when = day(_iso(_local(measurement.measured_at)))
    over = above_norm(measurement.max_vswr, measurement.norm_vswr_max)   # годна до нормы + U (СТО п. 13.3)
    value = f"пик {number(measurement.max_vswr, 3 if over else 2)}"
    if measurement.max_vswr_mhz is not None:
        value += f" (на {peak_frequency(measurement.max_vswr_mhz)})"
    if measurement.norm_vswr_max is not None:
        value += f", норма ≤ {number(measurement.norm_vswr_max)}"
    value += allowance_text(measurement.max_vswr, measurement.norm_vswr_max, measurement.uncertainty)
    # 03.12.2026: measured up to the stand's top — right after «КСВН», so `short_norm` (cut at «; », ~120 знаков) keeps it.
    stand_note = stand_note_of(measurement.file_meta)
    label = f"КСВН ({stand_note})" if stand_note else "КСВН"
    rows = [{"kind": "vswr", "title": number_text, "criterion": f"{label}: {value}",
             "result": {VswrVerdict.PASS: "pass", VswrVerdict.FAIL: "fail"}.get(measurement.verdict),
             "tool": f"{tool}, {when}" if when else tool}]
    if measurement.loss_peak_db is not None:
        loss = f"пик {number(measurement.loss_peak_db)} дБ"
        result = {"pass": "pass", "fail": "fail"}.get(measurement.loss_verdict.value)
        if measurement.loss_norm_db is not None and result is not None:
            label = "Затухание"
            loss += f", норма ≤ {number(measurement.loss_norm_db)} дБ"
        else:
            # Нормы затухания нет — оценивать не по чему: «не оценивается», а не два пустых флажка (QUALITY-M03).
            label, result = "Затухание (норма не определена)", "na"
        rows.append({"kind": "loss", "title": number_text, "criterion": f"{label}: {loss}", "result": result,
                     "tool": f"{tool}, {when}" if when else tool})
    return rows


def concession_row(label: str, facts: Mapping[str, Any]) -> dict[str, Any]:
    """«Использовать как есть» в таблице проверенных изделий: кто и когда решил, отклонение, № решения, основание
    (`concession_facts` изделия или `box_concession_facts` брака коробки)."""
    return {"kind": "concession", "title": label, "result": "concession", "tool": DASH, "full": True,
            "criterion": concession_text(facts)}


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat() if moment is not None else None


def accepted_measurement(review, measurements: Sequence[VswrMeasurement]) -> VswrMeasurement | None:
    """Замер, по которому принято изделие: из строки КСВН его принявшей попытки ОТК (`vswr_measurement_id`); без неё —
    последний замер не позже решения. Перемер после приёмки паспорт не меняет."""
    if review is None:
        return None
    own = [item for item in measurements if item.serial_id == review.serial_id]
    ids = {check.vswr_measurement_id for check in review.checks if check.kind == "vswr" and check.vswr_measurement_id}
    chosen = [item for item in own if item.id in ids]
    if chosen:
        return max(chosen, key=lambda item: item.attempt)
    if review.decided_at is None:
        return None
    decided = _aware(review.decided_at)
    before = [item for item in own if _aware(item.measured_at) <= decided]
    if before:
        return max(before, key=lambda item: item.attempt)
    # Принято раньше без требуемого замера и померено потом (поздний замер, `vswr.record_vswr`): в паспорт — он.
    return late_measurement(review, measurements)


def late_measurement(review, measurements: Sequence[VswrMeasurement]) -> VswrMeasurement | None:
    """Годный поздний замер изделия, принятого раньше без требуемого замера (`vswr.LATE_KEY`); первый такой."""
    late = [item for item in measurements if item.serial_id == review.serial_id and item.file_meta.get(LATE_KEY)
            and item.outcome is VswrVerdict.PASS]
    return min(late, key=lambda item: item.attempt) if late else None


def basis_key(accepted: Sequence[tuple[Any, Any]], measured: Sequence[Any]) -> str:
    """Основание паспорта на партию: принятые изделия (их попытка ОТК или статус) и вердикты замеров образцов."""
    fingerprint = json.dumps([
        [[str(serial.id), str(review.id) if review is not None else serial.status.value] for serial, review in accepted],
        [[str(item.serial_id), str(item.id), item.outcome.value] for item in measured],
    ], ensure_ascii=False, separators=(",", ":"))
    return "batch:" + hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:40]


def by_batch_only(state: OtkState) -> bool:
    """«Контроль ОТК» каждое изделие: паспорт на партию — только у изделий, принятых «партией ОТК» (принятые по одному
    получают паспорт изделия, как раньше)."""
    return not state.sampled


def batch_passport_data(uow_factory, techcards_factory, refs_factory, task, now: datetime, *,
                        read=None) -> dict[str, Any]:
    """JSON паспорта на партию задания — общий для экрана, PDF и электронного паспорта. «Контроль ОТК» каждое
    изделие — партия из изделий, принятых «партией ОТК» (`by_batch_only`)."""
    from .coax_vswr_api import passport_data
    from .qc_items_api import _serial_on_item

    read = read if read is not None else read_task_etk(techcards_factory, task)   # уже прочитанная — не второй раз
    document, etk = read.document, read.etk
    state = otk_state(uow_factory, task, document)
    with uow_factory() as uow:
        serials = sorted(uow.serials.list_for_task(task.id), key=lambda serial: serial.position)
        latest = latest_reviews(list(uow.qc_reviews.for_task(task.id)))
        measurements = list(uow.vswr.list_for_task(task.id))
        ids = {check.instrument_id for review in latest.values() for check in review.checks if check.instrument_id}
        ids |= {item.instrument_id for item in measurements}
        instruments = {item_id: uow.instruments.get(item_id) for item_id in ids}
        head = otk_head(uow)
        archived = uow.batch_passport_documents.versions(task.id)
        # Одно правило #1289: свидетель КСВН каждого изделия по плану ЭТК; не годен — изделие не в партии.
        # ЭТК не прочитана (`EtkCase.UNREAD`): ни одно изделие не в партии, отказ — «ЭТК не прочитана».
        witnesses = ({} if read.unread else vswr_witnesses(
            serials, list(uow.qc_reviews.for_task(task.id)), uow.vswr.outcomes(task_id=task.id),
            read.rule(lambda: bool(list(uow.vswr.outcomes(task_id=task.id)))).planned))
        withheld = ({serial.id for serial in serials} if read.unread else
                    {serial_id for serial_id, witness in witnesses.items() if witness is not None and not witness.passes})
        withheld_numbers = [serial.factory_number or f"№ {serial.position}" for serial in serials
                            if serial.id in withheld and _accepted(serial, latest.get(serial.id))]
        accepted = [(serial, latest.get(serial.id)) for serial in serials
                    if _accepted(serial, latest.get(serial.id)) and serial.id not in withheld
                    and (not by_batch_only(state) or accepted_by_batch(latest.get(serial.id)))]
        first = accepted[0][0] if accepted else (serials[0] if serials else None)
        first_number = (first.factory_number if first is not None else "") or ""
        number_text = task_number(uow, task, archived, first_number)
        by_box = uow.qc.concessions([serial.id for serial, review in accepted if review is None])
    vswr_control = coax_vswr_control(document)
    refused = {"text": ETK_UNREAD_TEXT, "numbers": []} if read.unread else refusal_of(accepted, witnesses)
    numbers = [serial.factory_number for serial, _review in accepted if serial.factory_number]
    used: dict[UUID, VswrMeasurement] = {}
    rows: list[dict[str, Any]] = []
    inspected: list[dict[str, Any]] = []
    samples: list[Any] = []
    conceded_numbers: list[str] = []
    for serial, review in accepted:
        if review is None:
            if serial.id in by_box:   # допущено «как есть» по браку коробки (коробка C): попытки ОТК у изделия нет
                label, facts = serial.factory_number or f"№ {serial.position}", box_concession_facts(*by_box[serial.id])
                own = [concession_row(label, facts)]
                conceded_numbers.append(label)
                rows += own
                inspected.append({"factory_number": serial.factory_number, "position": serial.position,
                                  "decided_at": facts["disposed_at"], "inspector": facts["disposed_by"], "rows": own})
            continue
        by_sample = accepted_by_sample(review)
        linked = any(check.kind == "vswr" and check.vswr_measurement_id for check in review.checks)
        if by_sample and not linked and late_measurement(review, measurements) is None:
            continue
        label = serial.factory_number or f"№ {serial.position}"
        # Принято партией ОТК: в паспорте — только проверенное по изделию (строки «обязательно» остались у него) и
        # годный замер текущей попытки (ссылка в строке КСВН); значений не выдумываем.
        batched = accepted_by_batch(review)
        own = []
        # Принятое по выборке («без проверки») с замером КСВН, которого требует ЭТК, — в паспорте только его замер.
        for check in () if by_sample else review.checks:
            if not check.required or check.kind in ("passport", "vswr"):
                continue
            tool = instrument_tool(instruments.get(check.instrument_id)) if check.instrument_id else ""
            when = day(_iso(_local(check.checked_at or review.decided_at)))
            # Размер числом без прибора — средство из ЭТК за использованное не выдаём (как в паспорте изделия).
            planned = "" if check.kind == "dimensions" and check.result == "ok" else check.tools
            tool = tool or " ".join(str(planned or "").split()) or DASH
            own.append({"kind": check.kind, "title": label, "criterion": f"{check.title}: {check.criterion}",
                        "result": RESULTS.get(check.result or ""), "tool": f"{tool}, {when}" if when else tool})
        measurement = (accepted_measurement(review, measurements) if linked or not (batched or by_sample)
                       else late_measurement(review, measurements))
        if measurement is not None:
            own += _vswr_rows(label, measurement, instruments)
            samples.append(serial)
            used[serial.id] = measurement
        if conceded(review):
            # «Использовать как есть»: изделие в партии по решению о несоответствии — строка допуска в таблице проверок.
            own.append(concession_row(label, concession_facts(review)))
            conceded_numbers.append(label)
        if batched and not own:
            continue
        rows += own
        inspected.append({"factory_number": serial.factory_number, "position": serial.position,
                          "decided_at": _iso(_local(review.decided_at)), "inspector": review.inspector_name,
                          "rows": own})
    decided = [_local(review.decided_at) for _serial, review in accepted if review is not None and review.decided_at]
    last = max(decided, default=None)
    deciders = [review for _serial, review in accepted if review is not None and review.decided_at]
    inspector = max(deciders, key=lambda review: _local(review.decided_at)).inspector_name if deciders else ""
    name = task.name or etk["product_name"]
    coax = None
    if is_coax(document) and first is not None:
        coax = passport_data(uow_factory, techcards_factory, refs_factory, task, first.position, now)
    charts = []
    for serial in samples[:CHART_SAMPLES]:
        sampled = passport_data(uow_factory, techcards_factory, refs_factory, task, serial.position, now)
        if sampled["checks"]:
            charts.append({"factory_number": serial.factory_number, "check": sampled["checks"][0],
                           "norm": sampled["norm"]})
    made, made_source = made_on(task, last)
    quantity = len(accepted)
    measured = [used[serial.id] for serial in samples]
    passport = {
        "kind": BATCH,
        "number": number_text,
        "product": {
            "task_id": str(task.id), "task_number": task.number, "project": task.project, "item": task.item,
            "name": name, "factory_number": first_number or None, "serial_number": first.serial_number if first else None,
            "position": first.position if first else None, "status": first.status.value if first else None,
            "in_box": bool(first and first.current_box_id is not None),
        },
        "etk": etk,
        "control": {**state.as_json(), "line": control_line(
            state, by_batch=by_batch_only(state), samples_checked=samples_checked(accepted, serials, latest, state),
            vswr=vswr_fact(accepted, witnesses, vswr_control, state))},
        "quantity": quantity,
        "task_quantity": task.quantity,
        "numbers": {"first": numbers[0] if numbers else None, "last": numbers[-1] if numbers else None,
                    "text": numbers_text(numbers), "list": numbers},
        "certificate": {
            "made_on": made.isoformat() if made is not None else None, "made_on_source": made_source,
            "customer": _customer(uow_factory, task.project), "order_number": task.project, "quantity": quantity,
            "issued_on": last.date().isoformat() if last is not None else None,
        },
        "checks": [],
        "checklist": rows,
        "inspected": inspected,
        "withheld": withheld_numbers,   # приняты ОТК, но без годного замера КСВН, которого требует ЭТК, — не в партии
        "escalation": state.escalation.reason or None,
        "charts": charts,
        "charts_total": len(samples),
        "technical": technical_groups(document, name, serial_on_item=_serial_on_item(document), coax=coax),
        "acceptance": {"mode": BATCH, "decided_at": _iso(last), "inspector": inspector} if quantity else None,
        "verdict": "pass" if quantity else None,
        "approval": {"head": head, "date": last.date().isoformat()} if head and last is not None and quantity else None,
        "inspector": {"name": inspector} if inspector and quantity else None,
        "inspected_at": _iso(last) if quantity else None,
        "basis_key": basis_key(accepted, measured) if quantity else None,
        "archive": [{"version": item.version, "issued_at": item.issued_at.isoformat(),
                     "issued_local": item.issued_local.isoformat(), "quantity": item.quantity,
                     "issued_by": item.issued_by} for item in archived],
        "conceded": conceded_numbers,   # допущены «использовать как есть» — соответствие в части отклонения не подтверждено
        "refused": None,
    }
    if refused is None:
        # Партия уже выдана на том же основании — решение ОТК с тем временем, с которым выдан лист.
        return printed_as_issued(passport, next((item for item in reversed(archived) if passport["basis_key"]
                                                 and item.basis_key.split(REISSUE, 1)[0] == passport["basis_key"]), None))
    # Отказ: документа нет — ни одного изделия «в партии», ни фразы о приёмке, ни подписей; экраны показывают причину.
    return {**passport, "quantity": 0, "numbers": {"first": None, "last": None, "text": "", "list": []},
            "certificate": {**passport["certificate"], "quantity": 0}, "checklist": [], "inspected": [], "charts": [],
            "charts_total": 0, "acceptance": None, "verdict": None, "approval": None, "inspector": None,
            "inspected_at": None, "basis_key": None, "conceded": [],
            "refused": {**refused, "quantity": quantity}}


def batch_summary(uow, task, serials: Sequence[Any], latest: Mapping[UUID, Any],
                  withheld: Collection[UUID] = (), by_batch: bool = False) -> dict[str, Any]:
    """Паспорт на партию коротко для карточки задания ОТК (в открытой транзакции): {number, available, quantity,
    pdf_url, issued_version}. `withheld` — принятые изделия без годного замера КСВН, которого требует ЭТК (`vswr_withheld`);
    `by_batch` — только изделия, принятые «партией ОТК» (`by_batch_only`)."""
    accepted = [serial for serial in sorted(serials, key=lambda serial: serial.position)
                if _accepted(serial, latest.get(serial.id)) and serial.id not in withheld
                and (not by_batch or accepted_by_batch(latest.get(serial.id)))]
    archived = uow.batch_passport_documents.versions(task.id)
    first = next((serial.factory_number for serial in accepted if serial.factory_number), "") or next(
        (serial.factory_number for serial in sorted(serials, key=lambda serial: serial.position) if serial.factory_number), "")
    number_text = task_number(uow, task, archived, first or "")
    numbers = [serial.factory_number for serial in accepted if serial.factory_number]
    return {"number": number_text, "available": bool(accepted), "quantity": len(accepted),
            "pdf_url": f"/api/production/qc/tasks/{task.id}/batch-passport.pdf" if accepted else "",
            "numbers": numbers_text(numbers), "first": numbers[0] if numbers else None,
            "issued_version": archived[-1].version if archived else None,
            "issued_quantity": archived[-1].quantity if archived else None,
            "issued_at": archived[-1].issued_at.isoformat() if archived else None,
            "issued_local": archived[-1].issued_local.isoformat() if archived else None}


def available(passport: Mapping[str, Any]) -> bool:
    return bool(passport.get("quantity")) and not refused_of(passport)


def file_name(passport: Mapping[str, Any]) -> str:
    return f"Паспорт {passport.get('number') or 'на партию'}.pdf"


def public_url(passport: Mapping[str, Any]) -> str:
    first = (passport.get("numbers") or {}).get("first") or ""
    return item_passport_url(first) if first else ""


# --- PDF -----------------------------------------------------------------------------------------------------------


def acceptance_text(passport: Mapping[str, Any]) -> str:
    product, etk = passport.get("product") or {}, passport.get("etk") or {}
    name = " ".join(str(product.get("name") or etk.get("product_name") or "").split()) or DASH
    first = (passport.get("numbers") or {}).get("first") or ""
    result = BATCH_ACCEPTED if available(passport) else BATCH_PENDING
    conceded_numbers = list(passport.get("conceded") or ()) if available(passport) else []
    if conceded_numbers:
        # Допущенные «использовать как есть» фразой о соответствии не покрываются (QUALITY-05).
        result = BATCH_ACCEPTED.removesuffix(".") + BATCH_CONCESSION.format(numbers=numbers_text(conceded_numbers))
    return BATCH_ACCEPTANCE_TEXT.format(
        company=COMPANY, name=f"«{name}»" if name != DASH else name, designation=product_designation(first) or DASH,
        quantity=passport.get("quantity") or 0, numbers=(passport.get("numbers") or {}).get("text") or DASH,
        result=result)


def _section_1(pdf: FraxisPdf, passport: Mapping[str, Any]) -> None:
    product, etk = passport.get("product") or {}, passport.get("etk") or {}
    certificate = passport.get("certificate") or {}
    first = (passport.get("numbers") or {}).get("first") or ""
    quantity = passport.get("quantity") or 0
    revision = etk.get("revision") if etk.get("revision") is not None else DASH
    pdf.section("1 Основные сведения об изделии")
    rows = [
        [("Наименование", product.get("name") or etk.get("product_name") or DASH)],
        [("Обозначение", product_designation(first) or DASH), ("Количество в партии", f"{quantity} шт.")],
        [("Заводские номера", (passport.get("numbers") or {}).get("text") or "не выданы")],
        [("Изготовитель", COMPANY), ("Дата изготовления", day(certificate.get("made_on")))],
        [("Заказ", certificate.get("order_number") or product.get("project") or ""),
         ("Получатель", certificate.get("customer") or "")],
    ]
    if etk.get("techcard_id"):
        rows.append([("Изготовлено по", f"ЭТК {etk.get('item_index')}, ред. {revision} (технологическая документация изготовителя)")])
    rows.append([("Комплект поставки", f"изделие — {quantity} шт.; паспорт {passport.get('number')} — 1 экз.")])
    pdf.fields(rows)


def _charts(pdf: FraxisPdf, passport: Mapping[str, Any]) -> None:
    """Графики КСВН образцов: по портам каждого образца, на всю ширину, с переносом на новый лист."""
    panels = []
    for chart in passport.get("charts") or ():
        shown = chart_panels({"checks": [chart["check"]], "norm": chart.get("norm") or {}})
        vswr = [panel for panel in shown if not panel.unit]
        axis = chart_axis({"checks": [chart["check"]]}, vswr) if vswr else None
        if axis is None:
            continue
        label = chart.get("factory_number") or ""
        panels += [(type(panel)(f"{label} — {panel.title}", panel.points, panel.scale, panel.norm, panel.unit), axis)
                   for panel in vswr]
    if not panels:
        return
    total = passport.get("charts_total") or 0
    shown_count = len(passport.get("charts") or ())
    caption = f"Графики КСВН образцов{f' (первых {shown_count} из {total})' if total > shown_count else ''}"
    height = 34.0
    pdf.section(caption, keep=height + PANEL_EXTRA + 6)
    room = 9.0   # подписи шкалы слева
    width = pdf.content_width - room - 1.0
    for panel, axis in panels:
        if pdf.get_y() + height + PANEL_EXTRA + 2 > pdf.h - pdf.b_margin:
            pdf.add_page()
        top = pdf.get_y() + 1.0
        _panel(pdf, panel, axis, pdf.l_margin + room, top + 5.4, width, height)
        pdf.set_fill_color(255, 255, 255)
        pdf.set_y(top + height + PANEL_EXTRA)


def batch_passport_pdf(passport: Mapping[str, Any], *, public_url: str = "") -> bytes:
    """PDF «Паспорта на партию» по JSON `batch_passport_data`. Отказ (`refused`) — `BatchPassportRefused`: документа с
    фразой о соответствии изделий без того, что требует план контроля, не бывает."""
    if refused_of(passport):
        raise BatchPassportRefused(refused_of(passport))
    number_text = str(passport.get("number") or "ПС")
    pdf = FraxisPdf(form="", created=created_of(passport))
    pdf.set_title(f"Паспорт на партию {number_text}")
    pdf.set_subject("Паспорт на партию изделий, принятую ОТК")
    qr_size = 22.0 if public_url else 0.0
    meta = () if available(passport) else ("ЧЕРНОВИК: приёмка ОТК не завершена",)
    top = pdf.top("Паспорт на партию", "Batch passport", number_text, meta, aside_width=qr_size)
    if public_url:
        qr(pdf, public_url, top, qr_size)
    _section_1(pdf, passport)
    grid = item_grid(passport, fits=pdf.grid_fits)
    if grid:
        pdf.section("2 Основные технические данные", keep=min(10 + 5.1 * len(grid), 40))
        pdf.grid(grid)
    else:
        pdf.section("2 Основные технические данные", keep=10)
        pdf.paragraph("Технические данные — по чертежу и техническим характеристикам заказчика.")
    pdf.section("3 Свидетельство о приёмке", keep=40)
    pdf.paragraph(acceptance_text(passport))
    control = passport.get("control") or {}
    plain = [[("Контроль ОТК", str(control.get("line") or ""))]]
    if passport.get("escalation"):
        plain.append([("Сплошной контроль", f"{passport['escalation'].removeprefix('Сплошной контроль: ')}; "
                                            "дальше каждое изделие партии проверено ОТК по чек-листу")])
    pdf.fields(plain, bold=False)
    rows = list(passport.get("checklist") or ())
    if rows:
        pdf.paragraph("Проверенные ОТК изделия партии:")
        checklist_table(pdf, rows, TABLE_HEADINGS)
    _charts(pdf, passport)
    product = passport.get("product") or {}
    for title, texts, height in legal_blocks(pdf, product_designation(str(product.get("factory_number") or "")),
                                             ITEM_RESOURCES):
        legal(pdf, title, texts, height)
    pdf.ln(3)
    signs(pdf, passport, available(passport), day(passport.get("inspected_at")))
    return bytes(pdf.output())


# --- архив -----------------------------------------------------------------------------------------------------------


def issued_batch_pdf(uow_factory, task, passport: Mapping[str, Any], *, issued_by: str, now: datetime,
                     archive: bool = True) -> tuple[bytes, Any]:
    """(PDF, выданный документ архива или None). Основание уже выдано — те же байты; иначе лист строится заново и —
    если принято хоть одно изделие с заводским номером и `archive` — кладётся в архив новой версией."""
    key = passport.get("basis_key")
    numbers = passport.get("numbers") or {}
    if key:
        with uow_factory() as uow:
            found = uow.batch_passport_documents.find(task.id, key)
        if found is not None:
            return found[1], found[0]
    content = batch_passport_pdf(passport, public_url=public_url(passport))
    if not archive or not key or not available(passport) or not numbers.get("first"):
        return content, None
    for _attempt in range(2):   # гонка за номер первой выдачи — второй раз со следующим номером
        try:
            with uow_factory() as uow:
                uow.production.lock(task.id)   # замок задания и его проекта: номер считается по выданным
                number_text = task_number(uow, task, uow.batch_passport_documents.versions(task.id), numbers["first"])
                if number_text != passport.get("number"):
                    passport = {**passport, "number": number_text}
                    content = batch_passport_pdf(passport, public_url=public_url(passport))
                document, stored = uow.batch_passport_documents.issue(
                    task_id=task.id, number=number_text, basis_key=key, quantity=int(passport["quantity"]),
                    first_factory_number=numbers["first"], last_factory_number=numbers["last"],
                    file_name=file_name(passport), pdf=content, issued_at=now, issued_by=issued_by.strip() or "ERP",
                    decided_local=decision_stamp(passport))
                uow.commit()
            return stored, document
        except IntegrityError:
            with uow_factory() as uow:
                found = uow.batch_passport_documents.find(task.id, key)
            if found is not None:
                return found[1], found[0]
    raise RuntimeError("Паспорт на партию не удалось положить в архив: параллельные выдачи — повторите печать")


def archived_batch_pdf(uow_factory, task) -> tuple[bytes, Any] | None:
    """Последняя выданная версия паспорта на партию задания (с перевыпусками) или None — только для просмотра «PDF»
    как истории (`item_passport.passport_pdf_of(history=True)`, правило #1289); печать и выдача её не берут."""
    with uow_factory() as uow:
        versions = uow.batch_passport_documents.versions(task.id)
        if not versions:
            return None
        found = uow.batch_passport_documents.find(task.id, versions[-1].basis_key.split("#r", 1)[0])
    return (found[1], found[0]) if found is not None else None


def batch_pdf_of(uow_factory, techcards_factory, refs_factory, task, *, issued_by: str, now: datetime,
                 archive: bool = True) -> tuple[bytes, str, Any]:
    """(PDF, имя файла, выданный документ) — 409, пока ни одно изделие партии не принято."""
    passport = batch_passport_data(uow_factory, techcards_factory, refs_factory, task, now)
    if refused_of(passport):
        raise HTTPException(status_code=409, detail=refused_of(passport))
    if not available(passport):
        raise HTTPException(status_code=409, detail=NOT_AVAILABLE)
    content, document = issued_batch_pdf(uow_factory, task, passport, issued_by=issued_by, now=now, archive=archive)
    return content, document.file_name if document is not None else file_name(passport), document


def is_batch_task(techcards_factory, task) -> bool:
    """Паспорт задания — на партию: «Контроль ОТК» ЭТК 1 шт. на партию, 1 из N или без проверки."""
    from app.modules.production.qc_items import SAMPLE_MODES
    from app.modules.techcards.etk_builder import otk_control

    # ЭТК не прочитана — документа нет: паспорт не на партию (выданный на партию открывается из архива, `item_passport`).
    return otk_control(read_task_etk(techcards_factory, task).document)["mode"] in SAMPLE_MODES


def has_batch_accepted(uow_factory, task) -> bool:
    """У задания есть изделия, принятые «партией ОТК» (их последняя попытка)."""
    with uow_factory() as uow:
        return any(accepted_by_batch(review) for review in latest_reviews(list(uow.qc_reviews.for_task(task.id))).values())


def has_batch_passport(uow_factory, techcards_factory, task) -> bool:
    """Есть ли у задания паспорт на партию: выборка в ЭТК или изделия, принятые «партией ОТК»."""
    return is_batch_task(techcards_factory, task) or has_batch_accepted(uow_factory, task)


def print_batch_when_complete(task, actor: Actor, now: datetime, factory, techcards, refs, warehouse, *,
                              by_batch: bool = False) -> str:
    """Решено последнее изделие задания с паспортом на партию — паспорт на принтер ОТК один раз (ключ
    «batch:<задание>:<версия>»), если там включено «сразу». Сбой печати решений ОТК не отменяет. `by_batch` — только что
    «Принять партию» при «Контроле ОТК» каждое изделие: паспорт принятых партией — сразу, не дожидаясь остальных.
    → not_batch | incomplete | no_printer | print_off | nothing | refused | printed | print_failed."""
    from app.modules.warehouse import document_print
    from app.modules.warehouse.domain import WarehouseValidationError

    sampled = is_batch_task(techcards, task)
    if not sampled and not by_batch:
        return "not_batch"
    if warehouse is None:
        return "no_printer"
    if sampled:
        with factory() as uow:
            complete = task_complete(list(uow.serials.list_for_task(task.id)), list(uow.qc_reviews.for_task(task.id)),
                                     int(task.quantity))
        if not complete:
            return "incomplete"
    chosen = document_print.passport_printer(warehouse(), now)
    if chosen is None:
        return "no_printer"
    if not chosen["auto_print"]:
        return "print_off"
    try:
        passport = batch_passport_data(factory, techcards, refs, task, now)
        if refused_of(passport):
            log.warning("Паспорт на партию %s не напечатан: %s", task.number, refused_of(passport))
            return "refused"
        if not available(passport):
            return "nothing"
        content, document = issued_batch_pdf(factory, task, passport, issued_by=actor.name, now=now)
        version = document.version if document is not None else passport["basis_key"]
        key = f"batch:{task.id}:{version}"
        # Один раз на версию паспорта, кто бы ни закрыл задание (решение, кнопка, сообщение о приёмке коробки).
        if document_print.job_with_key(warehouse(), key) is not None:
            return "printed"
        # Один заказчик на все автоматические печати партии: одновременный двойник упрётся в UNIQUE очереди печати и
        # получит то же задание печати.
        requester = Actor(id=AUTO_PRINT_REQUESTER, name=actor.name, department=actor.department)
        title = document.file_name if document is not None else file_name(passport)
        job = document_print.enqueue_passport(warehouse, pdf=content, title=title, actor=requester,
                                              now=now, key=key, automatic=True)
    except (HTTPException, WarehouseValidationError, document_print.PrintJobClosed) as error:
        log.warning("Паспорт на партию %s не отправлен на печать: %s", task.number, getattr(error, "detail", error))
        return "print_failed"
    except Exception:  # noqa: BLE001 — решения ОТК уже записаны: сбой листа их не отменяет, он в журнале
        log.exception("Паспорт на партию %s не собран для печати", task.number)
        return "print_failed"
    return "printed" if job else "print_off"


def print_after_waiting(task, actor: Actor, now: datetime, factory, techcards, refs, warehouse) -> str:
    """Партию приняли, часть осталась ждать замера (`left_others_waiting`) и теперь решена последняя — решением по изделию,
    автоприёмкой по замеру или отсевом: паспорт партии печатается сейчас, один раз (ключ — версия паспорта)."""
    if warehouse is None:
        return "no_printer"
    with factory() as uow:
        if hand_in_waits(uow, uow.production.get(task.id)):
            return "incomplete"
        if not left_others_waiting(uow, latest_reviews(list(uow.qc_reviews.for_task(task.id))).values()):
            return "not_batch"
    return print_batch_when_complete(task, actor, now, factory, techcards, refs, warehouse, by_batch=True)


# --- маршруты --------------------------------------------------------------------------------------------------------


@router.get("/tasks/{task_id}/batch-passport")
def batch_passport(task_id: UUID, _principal: Annotated[Principal, Depends(passport_print_principal)], now: Now,
                   factory: Factory, techcards: Techcards, refs: Refs) -> dict:
    """Паспорт на партию задания (JSON): номер, количество, номера, контроль ОТК, проверенные изделия, выдачи архива;
    `available` — выдаётся ли PDF, `pdf_url`, `public_url` (QR). Задание без выборки в ЭТК — 404."""
    task = _task(factory, task_id)
    if not has_batch_passport(factory, techcards, task):
        raise HTTPException(status_code=404, detail="ЭТК задания: «Контроль ОТК» — каждое изделие, паспорт — на изделие")
    passport = batch_passport_data(factory, techcards, refs, task, now)
    passport["available"] = available(passport)
    passport["pdf_url"] = f"/api/production/qc/tasks/{task.id}/batch-passport.pdf" if passport["available"] else ""
    passport["public_url"] = public_url(passport) if passport["available"] else ""
    return passport


@router.get("/tasks/{task_id}/batch-passport.pdf")
def batch_passport_pdf_route(task_id: UUID, principal: Annotated[Principal, Depends(passport_print_principal)], now: Now,
                             factory: Factory, techcards: Techcards, refs: Refs, download: bool = False) -> Response:
    """PDF паспорта на партию: первая выдача кладёт его в архив (0236), дальше — те же байты до нового основания. ЭТК
    задания не прочитана — выданный паспорт открывается из архива (контролируемый документ), нового нет (409)."""
    task = _task(factory, task_id)
    if read_task_etk(techcards, task).unread:
        archived = archived_batch_pdf(factory, task)
        if archived is None:
            raise HTTPException(status_code=409, detail=ETK_UNREAD_TEXT)
        return file_response(archived[0], archived[1].file_name, download=download)
    if not has_batch_passport(factory, techcards, task):
        raise HTTPException(status_code=404, detail="ЭТК задания: «Контроль ОТК» — каждое изделие, паспорт — на изделие")
    content, name, _document = batch_pdf_of(factory, techcards, refs, task, issued_by=principal.actor.name, now=now)
    return file_response(content, name, download=download)


class ReissueInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=1000)


@router.post("/tasks/{task_id}/batch-passport/reissue")
def batch_passport_reissue(task_id: UUID, payload: ReissueInput,
                           principal: Annotated[Principal, Depends(production_quality_principal)], now: Now,
                           factory: Factory, techcards: Techcards, refs: Refs) -> dict:
    """Перевыпуск выданного паспорта на партию новой версией по тому же основанию (как у паспорта изделия: причина
    обязательна, прежние версии остаются, событие в журнале). Не выдан — 409."""
    from .coax_passport_archive import REASON_REQUIRED, ReissueRefused, reissue_pdf

    task = _task(factory, task_id)
    if read_task_etk(techcards, task).unread:   # перевыпуск — новый документ: по непрочитанной ЭТК его нет
        raise HTTPException(status_code=409, detail=ETK_UNREAD_TEXT)
    if not has_batch_passport(factory, techcards, task):
        raise HTTPException(status_code=404, detail="ЭТК задания: «Контроль ОТК» — каждое изделие, паспорт — на изделие")
    passport = batch_passport_data(factory, techcards, refs, task, now)
    try:
        return reissue_pdf(factory, task.id, passport, actor=principal.actor, reason=payload.reason, now=now, task=task)
    except ReissueRefused as error:
        raise HTTPException(status_code=422 if str(error) == REASON_REQUIRED else 409, detail=str(error)) from error


@router.post("/tasks/{task_id}/batch-passport/print")
def batch_passport_print(task_id: UUID, payload: PrintInput, principal: Printer, now: Now, factory: Factory,
                         techcards: Techcards, refs: Refs, warehouse: Warehouse) -> dict:
    """«Печать паспорта на партию» — на принтер паспортов ОТК (право — как у печати паспорта изделия)."""
    task = _task(factory, task_id)
    if read_task_etk(techcards, task).unread:   # печать — выдача: по непрочитанной ЭТК паспорта нет
        raise HTTPException(status_code=409, detail=ETK_UNREAD_TEXT)
    if not has_batch_passport(factory, techcards, task):
        raise HTTPException(status_code=404, detail="ЭТК задания: «Контроль ОТК» — каждое изделие, паспорт — на изделие")
    content, name, _document = batch_pdf_of(factory, techcards, refs, task, issued_by=principal.actor.name, now=now)
    return {"job": _queue(warehouse, content, name, principal.actor, now, f"batch-passport:{payload.idempotency_key}")}
