"""Замеры КСВН коаксиальных сборок и паспортные данные изделия по HTTP (ОТК, ВАЦ).

Норму КСВН сервер берёт из ЭТК, на ревизии которой запущено задание (ключ `coaxVswrNorm`), — клиент норму не передаёт.
ЭТК, выпущенная до нормы (ключа нет), но с коаксиальной сборкой в `build_config.coax` (разъёмы на обоих концах), получает
норму «на лету» — теми же `enrich_coax_vswr_norm` / `vswr_norm` по текущим справочникам (`source: "computed"`, основание
с датой), без пересборки ЭТК. Не коаксиальная сборка — «норма не задана» с причиной, вердикт ставит контролёр.
Норма заказчика (технолог задаёт её в генераторе, владелец 23.10, `source: "customer"`): закреплённая ревизия
остаётся правилом, но если в ТЕКУЩЕЙ выданной ревизии ЭТК норма заказчика есть и отличается от закреплённой (или в
закреплённой её нет), новые замеры судятся по текущей — последнее требование технолога действует на ещё не измеренные
изделия, а каждый сохранённый замер хранит свой снимок нормы. Основание это говорит: «норма заказчика из ревизии N ЭТК».
Замер пишет раздел «ОТК» (правка), читает «Производство» (просмотр) — как остальной ОТК в production/api.py.
Паспорт изделия — JSON из разделов: сведения об изделии и ЭТК, норма с основанием и список проверок ОТК (`checks`);
КСВН — первая проверка (`kind: "vswr"`), другие виды проверок добавляются в тот же список.
"""

from __future__ import annotations

import base64
import binascii
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal, Mapping
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select

from app.modules.production.api import production_uow_factory, shipped_task_ids, techcards_uow_factory
from app.modules.production.domain import ProductionValidationError
from app.modules.production.instrument_validity import day_text
from app.modules.production.traceability import SerialStatus
from app.modules.production.vna_files import VnaFileError, parse_vna_traces
from app.modules.production.vna_profiles import stand_note_of
from app.modules.production.vswr import (
    AFTER_REWORK_GAP,
    CONFIRMATION_KEY,
    CONFIRMATION_NAME,
    awaits_confirmation,
    verdict_name,
    VSWR_FILE_LIMIT,
    LossVerdict,
    RecordVswrCommand,
    preview_vswr,
    VswrMeasurement,
    VswrFileInput,
    VswrVerdict,
    covered_band,
    downsample,
    item_band_of,
    judged_points,
    list_vswr_for_serial,
    list_vswr_for_task,
    record_vswr,
    repeat_spread,
    required_ends,
    vswr_file,
)
from app.modules.production.autoplan_api import references_uow_factory
from app.modules.production.domain import ProductionStatus
from app.shared.project_number import normalize_project_number
from app.modules.references.coax_vswr import (
    SOURCE_CUSTOMER,
    CustomerNormError,
    assembly_loss_norm,
    cable_card,
    measured_loss_norm,
    cable_standard,
    components_of,
    customer_norm,
    customer_of,
    with_customer_norm,
)
from app.modules.identity.infrastructure import IdentityDepartmentRow, IdentityUserRow
from app.modules.production.instrument_serials import is_in_house_serial
from app.modules.production.vna_session_infrastructure import VnaSessionRow
from app.modules.techcards.etk_builder import vswr_control, vswr_in_sample
from app.workflows.otk_sample import otk_state
from app.modules.techcards.etk_read import issued_card_for_item, pinned_card
from app.modules.techcards.project_cards import TechcardStatus
from app.shared.clock import shop_day, shop_now
from app.shared.http_auth import Principal, production_overview_principal, production_quality_principal, require_section
from app.shared.public_url import item_passport_url
from app.shared.stored_files import file_response
from app.shared.vna_capture import CaptureSettings
from app.workflows.coax_passport_form import (
    cable_row,
    climatic_rows,
    electrical_rows,
    made_on,
    mechanical_rows,
    parameter_rows,
)
from app.workflows.coax_passport_archive import otk_accepted_status
from app.workflows.coax_passport_pdf import loss_series, peak
from app.workflows import vswr_file_name
from app.workflows.techcard_build import enrich_coax_vswr_norm, load_coax_refs
from app.workflows.vna_capture_instrument import capture_evidence

router = APIRouter(prefix="/api/production/vswr", tags=["production"])
# Печать паспорта — просмотр «Производства» или «ОТК»: права правки не нужно (владелец 01.12).
passport_print_principal = require_section(("production", "quality"), "view",
                                           detail="Паспорт печатают разделы «Производство» и «ОТК».")

NORM_KEY = "coaxVswrNorm"
OLD_ETK_REASON = "ЭТК выпущена до нормы КСВН"
NO_ETK_REASON = "ЭТК задания не найдена — норма КСВН неизвестна"
NOT_COAX_REASON = "не коаксиальная сборка"
NO_REFS_REASON = "справочники коаксиальных разъёмов недоступны — норма КСВН не рассчитана"
COMPUTED = "computed"


class VswrFilePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    end: Literal["A", "B"] | None = None  # Required for .s1p; .s2p uses port_mapping instead.
    file_name: str = Field(min_length=1, max_length=255)
    file_base64: str = Field(min_length=1)
    capture_settings: CaptureSettings | None = None
    capture_job_id: UUID | None = None


class RecordVswrPayload(BaseModel):
    # Нормы в теле нет и быть не может: extra="forbid" отвечает 422, если клиент её прислал.
    model_config = ConfigDict(extra="forbid")

    task_id: UUID
    position: int = Field(ge=1)
    instrument_id: UUID
    file_name: str | None = Field(default=None, min_length=1, max_length=255)
    file_base64: str | None = Field(default=None, min_length=1)
    files: list[VswrFilePayload] | None = Field(default=None, min_length=1, max_length=2)
    band_from_mhz: Decimal | None = None
    band_to_mhz: Decimal | None = None
    verdict: VswrVerdict | None = None  # ручной — только когда нормы в ЭТК нет
    reason: str = Field(default="", max_length=1000)
    # СТО ФРАК-002 п. 12.4.1 (0258): причина повторного измерения изделия — обязательна со второй попытки.
    remeasure_reason: str = Field(default="", max_length=600)
    # В имени файла нет номера изделия (`vswr_file_name`): человек подтвердил, что это замер выбранного изделия.
    file_confirmed: bool = False
    capture_settings: CaptureSettings | None = None
    capture_job_id: UUID | None = None
    port_mapping: dict[str, str] | None = None

    @model_validator(mode="after")
    def file_shape(self):
        if self.files is not None:
            if any(value is not None for value in (self.file_name, self.file_base64, self.capture_settings, self.capture_job_id)):
                raise ValueError("Передайте либо один файл замера, либо список файлов по концам")
        elif self.file_name is None or self.file_base64 is None:
            raise ValueError("Приложите файл замера или файлы по концам сборки")
        return self


# --- Норма и ЭТК задания -----------------------------------------------------------------------------------------------


def undefined_norm(reason: str) -> dict[str, Any]:
    return {"status": "undefined", "reason": reason, "vswrMax": None}


def coax_config(document: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
    """`build_config.coax` of the ETK when it is an assembly with a connector on both ends (the only kind that has a
    norm); anything else — None."""
    config = document.get("build_config") if isinstance(document, Mapping) else None
    coax = config.get("coax") if isinstance(config, Mapping) else None
    if not isinstance(coax, Mapping):
        return None
    for side in ("sideA", "sideB"):
        end = coax.get(side)
        if not isinstance(end, Mapping) or not str(end.get("article") or "").strip():
            return None
    return coax


class CoaxRefs:
    """The БД.КОАКС rows, cable cards and БД.ПРОВ rows, read at most once per request and only when an old ETK needs them."""

    def __init__(self, factory: Callable[[], Any] | None) -> None:
        self._factory = factory
        self._loaded: tuple[Any, Any, Any] | None = None

    def get(self) -> tuple[Any, Any, Any] | None:
        if self._loaded is None and self._factory is not None:
            self._loaded = load_coax_refs(self._factory)
        return self._loaded


def computed_norm(document: Mapping[str, Any] | None, refs: CoaxRefs, now: datetime) -> dict[str, Any]:
    """The norm of an ETK issued before `coaxVswrNorm`, from its coax config and the references of today."""
    coax = coax_config(document)
    if coax is None:
        return undefined_norm(NOT_COAX_REASON)
    loaded = refs.get()
    if loaded is None:
        return undefined_norm(NO_REFS_REASON)
    rows, cards, wires = loaded
    norm = enrich_coax_vswr_norm({"coax": coax}, rows, cards, wires)["coax"].get("vswrNorm")
    if not isinstance(norm, Mapping):
        return undefined_norm(NOT_COAX_REASON)
    computed = f"рассчитана по справочникам на {now:%d.%m.%Y} — {OLD_ETK_REASON}"
    if norm.get("source") == SOURCE_CUSTOMER:
        # Норма заказчика из build_config — как задал технолог; «на лету» рассчитана только справочная по комплектующим.
        return {**norm, "components": {**components_of(norm), "basis": computed}}
    return {**norm, "source": COMPUTED, "basis": computed}


def etk_norm(document: Mapping[str, Any] | None, refs: CoaxRefs | None = None, now: datetime | None = None) -> dict[str, Any]:
    """Норма КСВН из документа ЭТК; ключа нет (ЭТК старее нормы) — расчёт по её коаксиальной сборке и текущим
    справочникам, а без сборки — «не задана» с причиной."""
    norm = document.get(NORM_KEY) if isinstance(document, Mapping) else None
    if isinstance(norm, Mapping):
        return dict(norm)
    return computed_norm(document, refs or CoaxRefs(None), now or shop_now())


def document_customer(document: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Норма заказчика, которую несёт документ ЭТК: из `coaxVswrNorm`, а ЭТК без него — из `build_config.coax`."""
    if not isinstance(document, Mapping):
        return None
    norm = document.get(NORM_KEY)
    if isinstance(norm, Mapping):
        return customer_of(norm)
    coax = coax_config(document)
    try:
        return customer_norm(coax.get("vswrCustomer")) if coax is not None else None
    except CustomerNormError:
        return None


def task_norm(
    document: Mapping[str, Any] | None, current: Mapping[str, Any] | None, current_revision: int | None,
    refs: CoaxRefs, now: datetime, *, measured: Callable[[], bool] = lambda: False,
) -> dict[str, Any]:
    """Норма для новых замеров задания: закреплённой ревизии ЭТК (`etk_norm`), но норма заказчика ТЕКУЩЕЙ выданной
    ревизии (`current`; None — задание и так на текущей) перекрывает закреплённую, когда её там нет или она другая.
    «Контроль КСВН» (все / 1 из N / не проверять) тоже берётся из текущей выданной ревизии, когда он там задан: технолог
    снял контроль (708К., владелец 19.11: «нет переходников» к ВАЦ) — запущенное задание больше не ждёт замеров. Но
    задание, у которого замеры уже есть (`measured`, спрашивается только тогда), «не проверять» новой ревизии не
    снимает: его замеры и вердикты остаются на виду с прежним контролем. Ужесточение («не проверять» → «все») действует
    всегда. Справочная норма по комплектующим и факты сборки — из закреплённой ревизии."""
    norm = _task_norm(document, current, current_revision, refs, now)
    control = document_control(current) if current is not None else None
    if control is None or control == vswr_control(norm.get("control")):
        return norm
    if control["mode"] == "none" and measured():
        return norm
    return {**norm, "control": control}


def task_measured(uow_factory: Callable[[], Any], task_id: UUID) -> Callable[[], bool]:
    """Есть ли у задания хоть один замер КСВН — лениво, для `task_norm`."""
    return lambda: bool(list_vswr_for_task(task_id, uow_factory()))


def document_control(document: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """«Контроль КСВН» документа ЭТК: из его нормы (`coaxVswrNorm.control`), иначе из build_config; не задан — None."""
    if not isinstance(document, Mapping):
        return None
    norm = document.get(NORM_KEY)
    config = document.get("build_config")
    coax = config.get("coax") if isinstance(config, Mapping) else None
    return (vswr_control(norm.get("control") if isinstance(norm, Mapping) else None)
            or vswr_control(coax.get("vswrControl") if isinstance(coax, Mapping) else None))


def _task_norm(
    document: Mapping[str, Any] | None, current: Mapping[str, Any] | None, current_revision: int | None,
    refs: CoaxRefs, now: datetime,
) -> dict[str, Any]:
    norm = etk_norm(document, refs, now)
    # Only an explicit norm requirement may narrow the pinned assembly's physical ends.
    if "requiredEnds" not in norm:
        config = document.get("build_config", {}) if isinstance(document, Mapping) else {}
        coax = config.get("coax", {}) if isinstance(config, Mapping) else {}
        ends = [end for end in ("A", "B") if isinstance(coax, Mapping)
                and isinstance(coax.get(f"side{end}"), Mapping) and coax[f"side{end}"].get("article")]
        if ends:
            norm = {**norm, "requiredEnds": ends}
    wanted = document_customer(current) if current is not None else None
    if wanted is None or wanted == customer_of(norm):
        return norm
    overridden = with_customer_norm(norm, wanted)
    overridden["basis"] = f"{wanted['basis']}; норма заказчика из ревизии {current_revision} ЭТК"
    overridden["customerRevision"] = current_revision
    return overridden


def etk_control(document: Mapping[str, Any] | None, norm: Mapping[str, Any]) -> dict[str, Any]:
    """«Контроль КСВН» задания (генератор, владелец 22.10): из нормы ЭТК (`control`), иначе из её build_config; ЭТК до
    настройки — каждое изделие, как было."""
    config = document.get("build_config") if isinstance(document, Mapping) else None
    coax = config.get("coax") if isinstance(config, Mapping) else None
    return (vswr_control(norm.get("control")) or vswr_control(coax.get("vswrControl") if isinstance(coax, Mapping) else None)
            or {"mode": "all", "every": None})


def _current_document(card, shown) -> dict[str, Any] | None:
    """Документ текущей выданной ревизии, когда задание закреплено на другой; задание на текущей — None."""
    if shown is card or card.status is not TechcardStatus.ISSUED:
        return None
    return dict(card.document or {})


def acceptance_revision(task) -> int | None:
    """Ревизия ЭТК, по которой ОТК судит задание: «Обновить норму ОТК» (`qc_norm_revision`, ревизия новее закреплённой,
    отличается от неё только нормой приёмки), иначе закреплённая."""
    override = getattr(task, "qc_norm_revision", None)
    return override if override is not None else task.techcard_revision


# Ошибки разбора сохранённого документа ЭТК — только вокруг `dict(документ)` в `_task_etk` (и разбора правилом КСВН в
# `otk_sample.read_task_etk`); чтение карточки, база и программа в остальном коде падают ошибкой запроса.
ETK_PARSE_ERRORS: tuple[type[BaseException], ...] = (TypeError, ValueError, AttributeError, KeyError)


class EtkUnreadable(Exception):
    """Документ ЭТК задания есть, но прочитать его нельзя (не словарь): «не прочитана», а не «КСВН не требуется»
    (`otk_sample.read_task_etk`)."""


def _task_etk(
    techcards_factory: Callable[[], Any] | None, task,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any] | None]:
    """(документ ревизии ЭТК, по которой ОТК судит задание — закреплённой или «нормы ОТК» (`acceptance_revision`),
    ссылка на неё, документ текущей выданной ревизии — когда она другая). Нет ЭТК — пустой документ, пустая ссылка и
    None. Документ ЭТК не словарь — `EtkUnreadable`."""
    empty = {"techcard_id": None, "item_index": "", "product_name": "", "revision": acceptance_revision(task),
             "current_revision": None, "fallback": None}
    if techcards_factory is None:
        return {}, empty, None
    with techcards_factory() as techcards:
        card = techcards.techcards.get(task.techcard_id) if task.techcard_id else None
        if card is None:
            card = issued_card_for_item(techcards, task.project, task.item)
        if card is None:
            return {}, empty, None
        shown, info = pinned_card(techcards, card, acceptance_revision(task))
    # Разбор документа — единственное место, где ошибка значит «ЭТК не прочитана» (`EtkUnreadable`); чтение карточки,
    # ревизии и база выше — наш код: их ошибка падает ошибкой запроса.
    if shown.document is not None and not isinstance(shown.document, Mapping):
        raise EtkUnreadable(f"документ ЭТК {card.item_index} (ревизия {info['pinned']}) — не словарь, а "
                            f"{type(shown.document).__name__}")
    try:
        document = dict(shown.document or {})
    except ETK_PARSE_ERRORS as error:
        raise EtkUnreadable(f"документ ЭТК {card.item_index} не разобран — {type(error).__name__}: {error}") from error
    if getattr(task, "qc_norm_revision", None) is not None and isinstance(document.get(NORM_KEY), Mapping):
        # Норма из «Обновить нормы ОТК»: замер хранит в снимке нормы её ревизию — паспорт и карточка ОТК называют
        # ревизию, по которой судили замер, а не только текущую норму задания.
        document[NORM_KEY] = {**document[NORM_KEY], "etkRevision": info["pinned"]}
    return document, {
        "techcard_id": str(card.id), "item_index": card.item_index, "product_name": card.product_name,
        "revision": info["pinned"] if info["pinned"] is not None else card.revision,
        "current_revision": info["current"], "fallback": info["fallback"],
    }, _current_document(card, shown)


# --- Ответы ------------------------------------------------------------------------------------------------------------


def _num(value: Any) -> float | None:
    return float(value) if value is not None else None


def _comma(value: Decimal) -> str:
    """0.0254 → «0,0254»: КСВН и U — как записаны, без хвостовых нулей."""
    text = format(value.normalize(), "f")
    return text.replace(".", ",")


def vswr_decision(item: VswrMeasurement) -> dict[str, Any]:
    """Решение по замеру сборки — как его записал сервер по правилу СТО ФРАК-002-2026 п. 13.3 (`vswr.decide_by_rule`):
    решает один замер (≤ норма + U — «pass», выше — «fail»); «border» — только у замеров до 04.12.2026, текст — причина
    решения; «годно» выше нормы — «выше нормы на …, в пределах U ВАЦ». Затухание выше нормы (0226) — «fail», как КСВН."""
    status = item.outcome.value
    text = item.verdict_reason if status == "border" else ""
    if (item.verdict is VswrVerdict.PASS and not item.verdict_manual and item.norm_vswr_max is not None
            and item.max_vswr > item.norm_vswr_max):
        text = f"выше нормы на {_comma(item.max_vswr - item.norm_vswr_max)}, в пределах U ВАЦ" + (
            f" ±{_comma(item.uncertainty)}" if item.uncertainty is not None else "")
    if awaits_confirmation(item):
        text = f"{CONFIRMATION_NAME}: {item.file_meta[CONFIRMATION_KEY]}"
    return {"status": status, "uncertainty": _num(item.uncertainty), "text": text}


def _loss_result(item: VswrMeasurement) -> dict[str, Any] | None:
    """Затухание замера (0226): пик, его частота, норма и решение; замер без S21 / S12 или до 0226 — None."""
    if item.loss_peak_db is None:
        return None
    return {"peak_db": _num(item.loss_peak_db), "peak_mhz": _num(item.loss_peak_mhz), "norm_db": _num(item.loss_norm_db),
            "verdict": None if item.loss_verdict is LossVerdict.UNDEFINED else item.loss_verdict.value}


def _measurement_result(item: VswrMeasurement, *, trace: bool = False) -> dict[str, Any]:
    result = {
        "id": str(item.id), "serial_id": str(item.serial_id), "serial_number": item.serial_number,
        "attempt": item.attempt, "instrument_id": str(item.instrument_id),
        "band_mhz": [_num(item.band_from_mhz), _num(item.band_to_mhz)],
        "max_vswr": _num(item.max_vswr), "max_vswr_mhz": _num(item.max_vswr_mhz),
        "norm": item.norm, "norm_vswr_max": _num(item.norm_vswr_max),
        # «verdict» — готовность изделия: худшее из КСВН и затухания (0226); «vswr_verdict» — решение по одному КСВН.
        "verdict": item.outcome.value, "verdict_name": verdict_name(item),
        # «Годно» через переход без подтверждённых данных — ждёт подтверждения контролёра (СТО ФРАК-002, #1151).
        "awaits_confirmation": awaits_confirmation(item),
        "confirmation_required": (item.file_meta or {}).get(CONFIRMATION_KEY) or "",
        "vswr_verdict": item.verdict.value, "loss": _loss_result(item),
        "verdict_manual": item.verdict_manual, "verdict_reason": item.verdict_reason,
        # «Брак» по КСВН при КСВН в норме: файл не покрыл полосу или конец — не брак изделия, а неполный замер.
        "incomplete": item.incomplete and item.loss_verdict is not LossVerdict.FAIL,
        "decision": vswr_decision(item),
        "remeasure_reason": item.remeasure_reason,
        "repeat_of": str(item.repeat_of) if item.repeat_of is not None else None, "repeat_set": list(item.repeat_set),
        "vswr_spread": repeat_spread(item.repeat_set),
        "inspector": {"id": str(item.inspector_id), "name": item.inspector_name},
        "measured_at": item.measured_at.isoformat(),
        "file_name": item.file_name, "points": item.points, "file_meta": item.file_meta,
    }
    if trace:
        result["trace"] = [{"mhz": mhz, "vswr": vswr} for mhz, vswr in item.trace]
    if item.complete is not None:
        result.update(
            port_mapping=item.port_mapping, required_ends=list(item.required_ends),
            end_results=list(item.end_results), complete=item.complete,
            traces=[{
                "name": row.name, "quantity": row.quantity, "points": row.points,
                **({"trace": [{"mhz": mhz, "value": value} for mhz, value in row.trace]} if trace else {}),
            } for row in item.traces],
            files=[{
                "end": row.end, "file_name": row.file_name, "file_meta": row.file_meta,
                "download_url": f"/api/production/vswr/measurements/{item.id}/files/{row.end}",
            } for row in item.files],
        )
    return result


def _instrument_result(instrument) -> dict[str, Any] | None:
    if instrument is None:
        return None
    return {
        "id": str(instrument.id), "name": instrument.name, "instrument_type": instrument.instrument_type,
        "inventory_number": instrument.inventory_number,
        # Заводской номер изготовителя («зав. №» в паспорте изделия); внутренний «ФР-…» — не заводской.
        "serial_number": (instrument.serial_number.strip() if getattr(instrument, "serial_number", "")
                          and not is_in_house_serial(instrument.serial_number) else None),
        "verification_number": instrument.verification_number,
        # Календарные дни «YYYY-MM-DD» (instrument_validity): «поверка до» в паспорте — дата свидетельства, не момент.
        "verified_at": day_text(instrument.verified_at),
        "verification_due": day_text(instrument.verification_due),
    }


def _norm_result(norm: Mapping[str, Any]) -> dict[str, Any]:
    band = norm.get("bandMhz")
    if isinstance(band, Mapping):
        band = [band.get("from"), band.get("to")]
    status = str(norm.get("status") or "ok").strip().lower()
    return {
        "status": "ok" if status == "ok" else "undefined",
        "reason": str(norm.get("reason") or ""),
        "vswr_max": _num(norm.get("vswrMax")) if status == "ok" else None,
        "band_mhz": list(band) if isinstance(band, (list, tuple)) else None,
        "s21_db": norm.get("s21Db"), "length_m": norm.get("lengthM"),
        "source": norm.get("source"), "basis": norm.get("basis"),
        "components": _components_result(norm) if norm.get("source") == SOURCE_CUSTOMER else None,
        "required_ends": list(required_ends(norm)),
    }


def _components_result(norm: Mapping[str, Any]) -> dict[str, Any]:
    """Справочная норма по комплектующим при норме заказчика."""
    components = components_of(norm)
    band = components.get("bandMhz")
    status = str(components.get("status") or "").strip().lower()
    return {
        "status": "ok" if status == "ok" else "undefined", "reason": str(components.get("reason") or ""),
        "vswr_max": _num(components.get("vswrMax")) if status == "ok" else None,
        "band_mhz": list(band) if isinstance(band, (list, tuple)) else None,
    }


def _cable_name(norm: Mapping[str, Any]) -> str | None:
    cable = norm.get("cable")
    return (str(cable.get("name") or "").strip() or None) if isinstance(cable, Mapping) else None


def _ends_result(norm: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [{
        "side": end.get("side"), "article": end.get("article"), "vswr_text": end.get("vswrText"),
        "vswr": end.get("vswr"), "max_ghz": end.get("maxGhz"),
    } for end in norm.get("ends") or () if isinstance(end, Mapping)]


# --- Маршруты ----------------------------------------------------------------------------------------------------------


def _guard(operation):
    try:
        return operation()
    except ProductionValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


def _decode(payload: RecordVswrPayload | VswrFilePayload) -> bytes:
    try:
        content = base64.b64decode(payload.file_base64 or "", validate=True)
    except (binascii.Error, ValueError) as error:
        raise HTTPException(status_code=422, detail="Файл замера передан не в base64") from error
    if len(content) > VSWR_FILE_LIMIT:
        raise HTTPException(status_code=422, detail="Файл замера больше 6 МБ")
    return content


def _file_input(payload: RecordVswrPayload | VswrFilePayload, instrument_id: UUID, actor_id: UUID, uow_factory) -> VswrFileInput:
    content = _decode(payload)
    settings = payload.capture_settings.model_dump(exclude_none=True) if payload.capture_settings else None
    verified = False
    if payload.capture_job_id is not None:
        settings, verified = _guard(lambda: capture_evidence(
            uow_factory(), payload.capture_job_id, instrument_id, actor_id, content))
    return VswrFileInput(
        file_name=payload.file_name or "", content=content, end=getattr(payload, "end", None),
        capture_settings=settings, capture_verified=verified, evidence_id=payload.capture_job_id,
    )


def _task(uow_factory, task_id: UUID):
    with uow_factory() as uow:
        task = uow.production.get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Задание не найдено")
    return task


def _serial_measurements(uow_factory, task, position: int) -> tuple[Any, list[VswrMeasurement]]:
    """Изделие задания по позиции и все его замеры (первая попытка первой). Изделия ещё нет в реестре — замеров нет."""
    if not 1 <= position <= task.quantity:
        raise HTTPException(status_code=404, detail=f"В задании {task.number} изделия с 1 по {task.quantity}")
    with uow_factory() as uow:
        serial = uow.serials.by_position(task.id, position)
    if serial is None:
        return None, []
    return serial, list(list_vswr_for_serial(serial.id, uow_factory()))


def _sample_result(uow_factory, task, control: Mapping[str, Any]) -> dict[str, Any]:
    """Выборка партии задания (позиции 1, 1+N, …): у каждого образца — замер, которым он покрывает группу по правилу
    свидетеля (`qc_items.sample_vswr`: последний замер его первой попытки ОТК); без такого замера — verdict None."""
    from app.modules.production.qc_items import sample_vswr

    measured: dict[UUID, list[VswrMeasurement]] = {}
    for item in list_vswr_for_task(task.id, uow_factory()):
        measured.setdefault(item.serial_id, []).append(item)
    units = []
    with uow_factory() as uow:
        reviews: dict[UUID, list] = {}
        for review in uow.qc_reviews.for_task(task.id):
            reviews.setdefault(review.serial_id, []).append(review)
        for position in range(1, task.quantity + 1):
            if not vswr_in_sample(control, position):
                continue
            serial = uow.serials.by_position(task.id, position)
            item = (sample_vswr(reviews.get(serial.id, ()), measured.get(serial.id, ()))
                    if serial is not None else None)
            units.append({
                "position": position, "serial_number": serial.serial_number if serial else None,
                "factory_number": serial.factory_number if serial else None,
                "verdict": item.outcome.value if item else None,
                "verdict_name": verdict_name(item) if item else None,
                "max_vswr": _num(item.max_vswr) if item else None,
                # 03.12.2026: a sample unit measured up to the stand's top — its note goes into every passport of the batch.
                "stand_note": stand_note_of(item.file_meta) if item else "",
            })
    return {"every": control["every"], "units": units}


def stand_top_of(uow_factory, instrument_id: UUID, norm: Mapping[str, Any]) -> Decimal | None:
    """Предел стенда для замера из файла (QUALITY-03, владелец 03.12.2026, #1261): прибор — ВАЦ с подтверждённой
    полосой (карточка ВЧ: оба порта и нижняя частота), его верх не ниже `STAND_TOP_GHZ` и ниже верха полосы нормы — полоса
    судится до верха прибора, как на стенде (`derive_profile`, то же правило); иначе None — полоса нормы целиком. Норма
    затухания на этом верхе не определена — 422, как на стенде (`vna_plan_api.STAND_LOSS_UNDEFINED`)."""
    from app.modules.production.rf_infrastructure import RfRepository
    from app.modules.production.vna_profiles import derive_profile

    from .vna_plan_api import STAND_LOSS_UNDEFINED, stand_loss_defined

    with uow_factory() as uow:
        rf = RfRepository(uow.session).get(instrument_id)
    if not (rf.confirmed and rf.f_min_ghz is not None and len(rf.interfaces) == 2
            and all(port.f_max_ghz is not None for port in rf.interfaces)):
        return None
    band = (rf.f_min_ghz, min(port.f_max_ghz for port in rf.interfaces))
    top = derive_profile(norm, instrument_band_ghz=band).get("stand_top_mhz")
    if not top:
        return None
    if not stand_loss_defined(norm, float(top)):
        raise HTTPException(status_code=422, detail=STAND_LOSS_UNDEFINED)
    return Decimal(str(top))


def _record_command(payload: RecordVswrPayload, principal: Principal, now: datetime, uow_factory, techcards_factory,
                    refs_factory) -> RecordVswrCommand:
    """Команда записи замера из файла: норма — из закреплённой ревизии ЭТК задания (старая ЭТК — расчёт по справочникам;
    норма заказчика текущей ревизии перекрывает — `task_norm`), предел стенда, поздний замер. Одна на запись и проверку."""
    from .otk_sample import read_task_etk

    task = _task(uow_factory, payload.task_id)
    read = read_task_etk(techcards_factory, task)   # одно правило ЭТК с реестром, окном и паспортом
    document, etk, current = read.document, read.etk, read.current
    norm = (task_norm(document, current, etk["current_revision"], CoaxRefs(refs_factory), now,
                      measured=task_measured(uow_factory, task.id)) if etk["techcard_id"] and not read.unread
            else undefined_norm(NO_ETK_REASON))
    files = tuple(_file_input(file, payload.instrument_id, principal.actor.id, uow_factory) for file in payload.files or ())
    legacy = None if files else _file_input(payload, payload.instrument_id, principal.actor.id, uow_factory)
    top = stand_top_of(uow_factory, payload.instrument_id, norm)
    from .otk_sample import late_vswr_gap
    return RecordVswrCommand(
        task_id=task.id, position=payload.position, instrument_id=payload.instrument_id,
        file_name=legacy.file_name if legacy else "", content=legacy.content if legacy else b"",
        norm=norm, actor=principal.actor, now=now,
        band_from_mhz=payload.band_from_mhz, band_to_mhz=payload.band_to_mhz,
        loss_norm_db=(measured_loss_norm(norm, top_mhz=float(top)) if top is not None
                      else measured_loss_norm(norm, payload.band_to_mhz)),
        stand_top_mhz=top,
        verdict=payload.verdict, reason=payload.reason, remeasure_reason=payload.remeasure_reason,
        vswr_gap=late_vswr_gap(document, etk, read=read),
        capture_settings=legacy.capture_settings if legacy else None,
        capture_verified=legacy.capture_verified if legacy else False, port_mapping=payload.port_mapping,
        evidence_id=legacy.evidence_id if legacy else None, files=files,
    )


def _file_question(payload: RecordVswrPayload, uow_factory) -> str | None:
    """Чей замер в файле, по его имени: однозначно другого изделия — отказ с обоими номерами; номера в имени нет — вопрос
    человеку (`file_confirmed`), None — имя назвало это изделие. Трассу, снятую с прибора заданием агента для этого
    изделия, без номера в имени не спрашиваем: чей это замер, известно по заданию."""
    task = _task(uow_factory, payload.task_id)
    with uow_factory() as uow:
        serial = uow.serials.by_position(task.id, payload.position)
    factory_number = serial.factory_number if serial is not None else None
    chosen = factory_number or (serial.serial_number if serial is not None else f"{task.number}, № {payload.position}")
    question = None
    for file in payload.files or (payload,):
        name = file.file_name or ""
        found = vswr_file_name.file_item(name, factory_number=factory_number, project=task.project or "", item=task.item or "",
                                         serial_number=serial.serial_number if serial is not None else "")
        if found.status == vswr_file_name.OTHER:
            raise HTTPException(status_code=422, detail={"code": vswr_file_name.OTHER_CODE,
                                                         "message": vswr_file_name.other_item_text(name, found.named, chosen)})
        if found.status == vswr_file_name.UNNAMED and file.capture_job_id is None:
            question = question or vswr_file_name.unnamed_text(name, chosen, found.named)
    return question


@router.post("")
def upload_measurement(
    payload: RecordVswrPayload,
    principal: Annotated[Principal, Depends(production_quality_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], Any], Depends(production_uow_factory)],
    techcards_factory: Annotated[Callable[[], Any] | None, Depends(techcards_uow_factory)],
    refs_factory: Annotated[Callable[[], Any] | None, Depends(references_uow_factory)],
) -> dict:
    """Замер из файла ВАЦ. Норма — из закреплённой ревизии ЭТК задания; вердикт по ней сам, а без нормы — вручную.
    Файл другого изделия не записывается, имя без номера — только с подтверждением (`_file_question`)."""
    command = _record_command(payload, principal, now, uow_factory, techcards_factory, refs_factory)
    if (question := _file_question(payload, uow_factory)) and not payload.file_confirmed:
        raise HTTPException(status_code=422, detail={"code": vswr_file_name.CONFIRM_CODE, "message": question})
    measurement = _guard(lambda: record_vswr(command, uow_factory()))
    return {"measurement": _measurement_result(measurement, trace=True), "position": payload.position}


@router.post("/preview")
def preview_measurement(
    payload: RecordVswrPayload,
    principal: Annotated[Principal, Depends(production_quality_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], Any], Depends(production_uow_factory)],
    techcards_factory: Annotated[Callable[[], Any] | None, Depends(techcards_uow_factory)],
    refs_factory: Annotated[Callable[[], Any] | None, Depends(references_uow_factory)],
) -> dict:
    """Проверка замера из файла БЕЗ записи («Замеры КСВН партии», обход ОТК 09.12.2026): та же команда и тот же
    `record_vswr`, что у записи, — норма, полоса, предел стенда, ВАЦ, поверка, поздний замер, причина повторного
    измерения; транзакция не фиксируется (выход из единицы работы без commit — откат), поэтому вердикт до записи — ровно
    тот, что запишет POST, а отказ — тот же 422/404 с текстом. `file_question` — в имени файла нет номера изделия: POST примет
    его только с `file_confirmed`."""
    command = _record_command(payload, principal, now, uow_factory, techcards_factory, refs_factory)
    question = _file_question(payload, uow_factory)
    # Файл разбирается и судится ДО входа в единицу работы (как у записи); под замком — та же короткая часть, без commit.
    measurement, recorded = _guard(lambda: preview_vswr(command, uow_factory()))
    result = _measurement_result(measurement)
    keep = ("serial_id", "attempt", "band_mhz", "max_vswr", "max_vswr_mhz", "norm_vswr_max", "verdict", "verdict_name",
            "awaits_confirmation", "vswr_verdict", "loss", "verdict_reason", "file_name", "incomplete")
    return {"measurement": {key: result[key] for key in keep}, "position": payload.position, "recorded": recorded,
            **({"file_question": question} if question and not recorded else {})}


@router.get("/tasks")
def coax_tasks(
    _principal: Annotated[Principal, Depends(production_overview_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], Any], Depends(production_uow_factory)],
    techcards_factory: Annotated[Callable[[], Any] | None, Depends(techcards_uow_factory)],
    refs_factory: Annotated[Callable[[], Any] | None, Depends(references_uow_factory)],
) -> dict:
    """Список для выбора задания в «Замерах КСВН»: только задания, чья закреплённая ЭТК — коаксиальная сборка. Каждая
    ЭТК читается один раз, справочники — один раз и только если нужна норма старой ЭТК; файлов замеров не грузим.
    Задания КБ, уехавшей целиком (`shipped_task_ids`), не показываем — мерить уже нечего (владелец 18.11). Задания, чья
    ЭТК говорит «Контроль КСВН: не проверять» (с учётом текущей выданной ревизии, `task_norm`) и у которых нет ни
    одного замера, тоже не показываем — КСВН у них не измеряется (708К.: нет переходников к ВАЦ, владелец 19.11)."""
    with uow_factory() as uow:
        tasks = [task for task in uow.production.list(limit=1000) if task.status is not ProductionStatus.CANCELLED]
        shipped = shipped_task_ids(uow, tasks)
        tasks = [task for task in tasks if task.id not in shipped]
    documents = _etk_documents(techcards_factory, tasks)
    refs = CoaxRefs(refs_factory)
    rows = []
    for task in tasks:
        key = (task.techcard_id, acceptance_revision(task), task.project, task.item)
        found = documents.get(key)
        if found is None or coax_config(found[0]) is None:
            continue
        document, current, current_revision = found
        measured = task_measured(uow_factory, task.id)
        norm = task_norm(document, current, current_revision, refs, now, measured=measured)
        control = etk_control(document, norm)
        if control["mode"] == "none" and not measured():
            continue  # КСВН не измеряется и замеров нет — в списке делать нечего
        shown = _norm_result(norm)
        otk = otk_state(uow_factory, task, document)
        # Мерить — по «Контролю КСВН» и «Контролю ОТК» (только образцы выборки ОТК; сплошной контроль — все).
        required = [position for position in range(1, task.quantity + 1) if otk.measured(control, position)]
        # Экран ОТК группирует замеры по заданию/КБ (владелец 19.11): проект, КБ, ревизия ЭТК, полоса нормы и брак.
        rows.append({
            "id": str(task.id), "number": task.number, "name": task.name, "item": task.item, "project": task.project,
            "quantity": task.quantity, "status": task.status.value,
            "etk_revision": acceptance_revision(task) if task.techcard_revision is not None else current_revision,
            "norm": {"status": shown["status"], "vswr_max": shown["vswr_max"], "source": shown["source"],
                     "band_mhz": shown["band_mhz"]},
            "control": control,
            "required": {"total": len(required), **_progress(uow_factory, task, required)},
        })
    return {"tasks": rows}


EtkDocuments = tuple[dict[str, Any], dict[str, Any] | None, int | None]


def _etk_documents(techcards_factory: Callable[[], Any] | None, tasks) -> dict[tuple[Any, Any, Any, Any], EtkDocuments]:
    """(документ закреплённой ревизии ЭТК, документ текущей выданной — когда она другая, номер текущей) каждого задания
    (ключ — как в `coax_tasks`); одна транзакция, каждая (карточка, ревизия) читается один раз."""
    if techcards_factory is None:
        return {}
    found: dict[tuple[Any, Any, Any, Any], EtkDocuments] = {}
    by_card: dict[tuple[Any, Any], EtkDocuments] = {}
    with techcards_factory() as techcards:
        for task in tasks:
            key = (task.techcard_id, acceptance_revision(task), task.project, task.item)
            if key in found:
                continue
            card = techcards.techcards.get(task.techcard_id) if task.techcard_id else None
            if card is None:
                card = issued_card_for_item(techcards, task.project, task.item)
            if card is None:
                continue
            card_key = (card.id, acceptance_revision(task))
            if card_key not in by_card:
                shown, _info = pinned_card(techcards, card, acceptance_revision(task))
                by_card[card_key] = (dict(shown.document or {}), _current_document(card, shown), card.revision)
            found[key] = by_card[card_key]
    return found


def _retest(serial, stale) -> bool:
    """Изделие вернулось из доработки («В работе») с замером, сделанным до неё: нужен новый замер. «На доработке» мерить
    ещё нельзя (`vswr._measurable`) — его последний замер показывают как был."""
    return serial.id in stale and serial.status is SerialStatus.IN_PROGRESS


def _progress(uow_factory, task, required: list[int]) -> dict[str, Any]:
    """Сколько из требуемых изделий задания уже имеют замер, сколько изделий в браке по последнему замеру и наибольший
    КСВН последних замеров; заданию без замеров изделия не перебираем. Замер до доработки не в счёт
    (`qc_items.standing_and_stale`): переделанное изделие, вернувшееся из доработки, требует нового и вне выборки
    (`retest`)."""
    from app.modules.production.qc_items import standing_and_stale

    latest, stale = standing_and_stale(list_vswr_for_task(task.id, uow_factory()))
    if not latest and not stale:
        return {"measured": 0, "failed": 0, "max_vswr": None}
    with uow_factory() as uow:
        serials = {serial.position: serial for serial in uow.serials.list_for_task(task.id)}
    positions = set(required) | {position for position, serial in serials.items() if _retest(serial, stale)}
    peaks = [item.max_vswr for item in latest.values() if item.max_vswr is not None]
    return {
        "total": len(positions),
        "measured": sum(1 for position in positions if position in serials and serials[position].id in latest),
        "failed": sum(item.outcome is VswrVerdict.FAIL for item in latest.values()),
        "max_vswr": _num(max(peaks)) if peaks else None,
    }


@router.get("/tasks/{task_id}")
def task_measurements(
    task_id: UUID,
    _principal: Annotated[Principal, Depends(production_overview_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], Any], Depends(production_uow_factory)],
    techcards_factory: Annotated[Callable[[], Any] | None, Depends(techcards_uow_factory)],
    refs_factory: Annotated[Callable[[], Any] | None, Depends(references_uow_factory)],
) -> dict:
    """По изделиям задания: действующий (последний) замер и число попыток; изделия без замера — attempts 0. Изделие,
    вернувшееся из доработки, мерить заново: `latest` — null, `vswr_gap` — почему, `in_sample` — и вне выборки.
    `passport_available` — выдаст ли сервер паспорт изделия сейчас (`qc_items_api.passport_positions`); `to_measure` — ждёт ли
    изделие замера сейчас: нужен по плану, годного в счёт нет, и ОТК его ещё не отбраковал, не вернул и не принял."""
    from app.modules.production.qc_items import latest_reviews, standing_and_stale

    from .qc_items_api import can_measure, item_state, passport_positions

    task = _task(uow_factory, task_id)
    rows = list(list_vswr_for_task(task.id, uow_factory()))
    latest: dict[UUID, VswrMeasurement] = {}
    attempts: dict[UUID, int] = {}
    for item in rows:  # порядок: позиция, попытка — последняя попытка перекрывает
        latest[item.serial_id] = item
        attempts[item.serial_id] = attempts.get(item.serial_id, 0) + 1
    standing, stale = standing_and_stale(rows)
    serials = []
    with uow_factory() as uow:
        for position in range(1, task.quantity + 1):
            serial = uow.serials.by_position(task.id, position)
            if serial is not None:
                serials.append((position, serial))
        reviews = latest_reviews(list(uow.qc_reviews.for_task(task.id)))
    from .otk_sample import ETK_UNREAD_TEXT, read_task_etk

    read = read_task_etk(techcards_factory, task)   # ЭТК не прочитана — норма «не задана» с этой причиной, не 500
    document, etk, current = read.document, read.etk, read.current
    norm = (undefined_norm(ETK_UNREAD_TEXT) if read.unread else
            task_norm(document, current, etk["current_revision"], CoaxRefs(refs_factory), now,
                      measured=task_measured(uow_factory, task.id)) if etk["techcard_id"]
            else undefined_norm(NO_ETK_REASON))
    control = etk_control(document, norm)
    otk = otk_state(uow_factory, task, document)
    # Требуемые замеры — по всей партии задания (выборка 1 из N: первое и каждое N-е; «Контроль ОТК» — только образцы
    # выборки ОТК, на сплошном контроле — все), замерено — у кого есть замер. Стенд ВАЦ предлагает только `in_sample`.
    retest = {position for position, serial in serials if _retest(serial, stale)}
    measured = {position for position, serial in serials if serial.id in standing}
    required = [position for position in range(1, task.quantity + 1) if otk.measured(control, position) or position in retest]
    ready = passport_positions(uow_factory, techcards_factory, task)
    planned = {position for position, _ in serials if otk.measured(control, position)} | retest

    def to_measure(position: int, serial) -> bool:
        state = item_state(serial, reviews.get(serial.id))   # брак до решения мерить можно, но предлагать его нечего
        return (position in planned and state != "rejected" and can_measure(serial, state)
                and (position in retest or serial.id not in latest))
    return {
        "task": {"id": str(task.id), "number": task.number, "name": task.name, "quantity": task.quantity,
                 "project": task.project, "item": task.item, "version": task.version, "status": task.status.value},
        "etk": {"item_index": etk["item_index"], "revision": etk["revision"], "current_revision": etk["current_revision"]},
        # The ВАЦ bench shows the КБ profile by its ETK in one line (owner 02.12.2026): cable, connectors, length, norms.
        "norm": {**_norm_result(norm), "cable": _cable_name(norm), "ends": _ends_result(norm),
                 "loss": loss_norm_result(norm)},
        "control": control,
        "otk_control": otk.as_json(),
        "required": {"total": len(required), "measured": len(measured.intersection(required))},
        "serials": [{
            "position": position, "serial_id": str(serial.id), "serial_number": serial.serial_number,
            "factory_number": serial.factory_number,
            "status": serial.status.value, "attempts": attempts.get(serial.id, 0),
            "in_sample": position in planned, "to_measure": to_measure(position, serial),
            "latest": (_measurement_result(latest[serial.id])
                       if serial.id in latest and position not in retest else None),
            "vswr_gap": AFTER_REWORK_GAP if serial.id in stale else "",
            "passport_available": position in ready,
        } for position, serial in serials],
    }


@router.get("/tasks/{task_id}/serials/{position}")
def serial_measurements(
    task_id: UUID, position: int,
    _principal: Annotated[Principal, Depends(production_overview_principal)],
    uow_factory: Annotated[Callable[[], Any], Depends(production_uow_factory)],
) -> dict:
    """Все попытки замера одного изделия, первая первой (без трассы — она в паспорте)."""
    task = _task(uow_factory, task_id)
    serial, rows = _serial_measurements(uow_factory, task, position)
    return {
        "task_id": str(task.id), "position": position,
        "serial_number": serial.serial_number if serial else None,
        "factory_number": serial.factory_number if serial else None,
        "measurements": [_measurement_result(item) for item in rows],
    }


@router.get("/measurements/{measurement_id}/files/{end}")
def measurement_end_file(
    measurement_id: UUID, end: Literal["A", "B"],
    _principal: Annotated[Principal, Depends(production_overview_principal)],
    uow_factory: Annotated[Callable[[], Any], Depends(production_uow_factory)],
) -> Response:
    """Исходный файл замера выбранного конца сборки."""
    name, content = _guard(lambda: vswr_file(measurement_id, uow_factory(), end))
    return file_response(content, name, download=True)


@router.get("/measurements/{measurement_id}/file")
def measurement_file(
    measurement_id: UUID,
    _principal: Annotated[Principal, Depends(production_overview_principal)],
    uow_factory: Annotated[Callable[[], Any], Depends(production_uow_factory)],
) -> Response:
    """Выгрузка ВАЦ как приложена, с исходным именем."""
    name, content = _guard(lambda: vswr_file(measurement_id, uow_factory()))
    return file_response(content, name, download=True)


@router.get("/tasks/{task_id}/serials/{position}/passport")
def serial_passport(
    task_id: UUID, position: int,
    _principal: Annotated[Principal, Depends(production_overview_principal)],
    uow_factory: Annotated[Callable[[], Any], Depends(production_uow_factory)],
    techcards_factory: Annotated[Callable[[], Any] | None, Depends(techcards_uow_factory)],
    now: Annotated[datetime, Depends(shop_now)],
    refs_factory: Annotated[Callable[[], Any] | None, Depends(references_uow_factory)],
) -> dict:
    """Паспорт изделия (`item_passport.serial_passport`): коаксиальная сборка с замером — изделие и ЭТК, кабель и концы,
    норма с основанием, проверки ОТК (`kind: "coax"`); любое другое изделие, принятое ОТК, — паспорт изделия
    (`kind: "item"`: технические данные из ЭТК, чек-лист ОТК, приёмка). `passport_available` — выдаётся ли PDF."""
    from .item_passport import archived_document, passport_available, refusal_of, serial_passport as passport_of

    task = _task(uow_factory, task_id)
    passport = passport_of(uow_factory, techcards_factory, refs_factory, task, position, now)
    passport["passport_available"] = passport_available(passport)
    if not passport["passport_available"]:
        with uow_factory() as uow:
            serial = uow.serials.by_position(task.id, position)
        document = archived_document(uow_factory, serial.id if serial is not None else None)
        # Выданный раньше паспорт — история: «PDF» его покажет, печать и перевыпуск — нет (ревью #1289, п. 3).
        passport["archived"] = ({"version": document.version, "issued_at": document.issued_at.isoformat(),
                                 "issued_local": document.issued_local.isoformat(),
                                 "current": False, "reason": refusal_of(passport)} if document is not None else None)
    factory_number = passport["product"]["factory_number"]
    # Адрес электронного паспорта (QR листа): публичный адрес ERP и ключ не заданы — пусто.
    passport["public_url"] = item_passport_url(factory_number) if factory_number else ""
    return passport


@router.get("/tasks/{task_id}/serials/{position}/passport.pdf")
def serial_passport_pdf(
    task_id: UUID, position: int,
    principal: Annotated[Principal, Depends(passport_print_principal)],
    uow_factory: Annotated[Callable[[], Any], Depends(production_uow_factory)],
    techcards_factory: Annotated[Callable[[], Any] | None, Depends(techcards_uow_factory)],
    now: Annotated[datetime, Depends(shop_now)],
    refs_factory: Annotated[Callable[[], Any] | None, Depends(references_uow_factory)],
    download: bool = False,
) -> Response:
    """«Паспорт качества» PDF в фирменном виде Fraxis (ОТК, «Производство» → «Паспорта»): сборке — после записанного
    замера (своего или, вне выборки «1 из N», выборки партии), любому другому изделию — после приёмки ОТК. Принятое
    изделие — паспорт из архива (0226): первая печать кладёт его туда, перепечатка отдаёт те же байты. Печать не требует
    права правки."""
    task = _task(uow_factory, task_id)
    content, file_name = passport_pdf_of(uow_factory, techcards_factory, refs_factory, task, position,
                                         issued_by=principal.actor.name, now=now, history=True)
    return file_response(content, file_name, download=download)


class ReissuePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=1000)


@router.post("/tasks/{task_id}/serials/{position}/passport/reissue")
def serial_passport_reissue(
    task_id: UUID, position: int, payload: ReissuePayload,
    principal: Annotated[Principal, Depends(production_quality_principal)],
    uow_factory: Annotated[Callable[[], Any], Depends(production_uow_factory)],
    techcards_factory: Annotated[Callable[[], Any] | None, Depends(techcards_uow_factory)],
    now: Annotated[datetime, Depends(shop_now)],
    refs_factory: Annotated[Callable[[], Any] | None, Depends(references_uow_factory)],
) -> dict:
    """Перевыпуск выданного паспорта новой версией по тому же замеру (раздел «ОТК» на правку; администратор — всегда):
    PDF строится заново нынешним построителем, прежние версии остаются в архиве, причина и «версия было → стало» — в
    журнале. Паспорта в архиве нет — 409."""
    from .coax_passport_archive import REASON_REQUIRED, ReissueRefused, reissue_pdf
    from .item_passport import serial_passport as passport_of

    task = _task(uow_factory, task_id)
    with uow_factory() as uow:
        serial = uow.serials.by_position(task.id, position)
    if serial is None:
        raise HTTPException(status_code=404, detail="Изделия с таким номером нет")
    passport = passport_of(uow_factory, techcards_factory, refs_factory, task, position, now)
    withheld = passport.get("etk_unread") or ((passport.get("item") or {}).get("withheld") if passport.get("kind") == "batch"
                                              else passport.get("withheld"))
    if withheld:
        # Сегодня паспорта нет (правило свидетеля КСВН) — перевыпуска тоже (ревью #1289, п. 3).
        from .item_passport import refusal_of

        raise HTTPException(status_code=409, detail=refusal_of(passport))
    try:
        return reissue_pdf(uow_factory, serial.id, passport, actor=principal.actor, reason=payload.reason, now=now,
                           task=task)
    except ReissueRefused as error:
        raise HTTPException(status_code=422 if str(error) == REASON_REQUIRED else 409, detail=str(error)) from error


NO_MEASUREMENT = "Паспорт выдаётся после замера КСВН изделия или выборки партии"


def passport_pdf_of(uow_factory, techcards_factory, refs_factory, task, position: int, *, issued_by: str,
                    now: datetime, history: bool = False) -> tuple[bytes, str]:
    """(PDF паспорта изделия, имя файла) — `item_passport.passport_pdf_of`: сборка, ещё не измеренная, — 409 «нет
    замера»; изделие без замера КСВН до приёмки ОТК — 409 «после приёмки ОТК»."""
    from .item_passport import passport_pdf_of as pdf_of

    return pdf_of(uow_factory, techcards_factory, refs_factory, task, position, issued_by=issued_by, now=now,
                  history=history)


def _judged_revision(task, etk: Mapping[str, Any], norm: Mapping[str, Any], latest) -> Any:
    """Ревизия ЭТК нормы паспорта: замера нет — ревизия, по которой ОТК судит задание; замер есть — та, по которой
    судили его (снимок `etkRevision` после «Обновить норму ОТК», иначе закреплённая ревизия задания)."""
    if latest is None:
        return etk["revision"]
    if isinstance(norm, Mapping) and norm.get("etkRevision") is not None:
        return norm["etkRevision"]
    return task.techcard_revision if task.techcard_revision is not None else etk["revision"]


def passport_data(uow_factory, techcards_factory, refs_factory, task, position: int, now: datetime) -> dict[str, Any]:
    """JSON паспорта изделия задания по позиции — общий для экрана ОТК, PDF и электронного паспорта."""
    from .otk_sample import ETK_UNREAD_TEXT, read_task_etk

    serial, rows = _serial_measurements(uow_factory, task, position)
    read = read_task_etk(techcards_factory, task)   # ЭТК не прочитана — норма «не задана» с этой причиной, не 500
    document, etk, current = read.document, read.etk, read.current
    refs = CoaxRefs(refs_factory)
    etk_side = (undefined_norm(ETK_UNREAD_TEXT) if read.unread else
                task_norm(document, current, etk["current_revision"], refs, now,
                          measured=task_measured(uow_factory, task.id)) if etk["techcard_id"]
                else undefined_norm(NO_ETK_REASON))
    latest = rows[-1] if rows else None
    if latest is not None:
        # Строка КСВН паспорта — только замер, который в счёт по правилу свидетеля (`qc_items.standing_vswr`): замер
        # прежней попытки (до «На доработку») в паспорт не идёт никогда (финальное ревью #1289).
        from app.modules.production.qc_items import latest_reviews, standing_vswr

        with uow_factory() as uow:
            review = latest_reviews(list(uow.qc_reviews.for_serial(serial.id))).get(serial.id)
        latest = standing_vswr(review, latest)
    # Норма паспорта — та, по которой судили последний замер (снимок); замера ещё нет — норма из ЭТК задания.
    norm = latest.norm if latest is not None else etk_side
    cable = etk_side.get("cable") if isinstance(etk_side.get("cable"), Mapping) else {}
    # «Стандарт» кабеля из «Коаксиальных кабелей» (владелец 25.10: «RG-316 (MIL-DTL-17/113)»); нет — None, печать «—»
    loaded = refs.get() if cable.get("name") else None
    standard = cable_standard(loaded[2], str(cable.get("name"))) if loaded is not None else ""
    checks: list[dict[str, Any]] = []
    loss_norm = loss_norm_result(norm, float(latest.band_to_mhz) if latest is not None else None)
    approval = None
    if latest is not None:
        with uow_factory() as uow:
            instrument = _instrument_result(uow.instruments.get(latest.instrument_id))
            calibration, power, points = _calibration(uow, latest.file_meta)
            head = otk_head(uow)
            judged = _judged(uow, latest)
        measurement = _measurement_result(latest, trace=True)
        if points:
            measurement["points"] = points
        check = {
            "kind": "vswr", "title": "КСВН по ВАЦ", "verdict": latest.outcome.value,
            "verdict_name": verdict_name(latest), "vswr_verdict": latest.verdict.value,
            "measurement": measurement,
            "instrument": instrument, "attempts": len(rows),
            "inspector": {"id": str(latest.inspector_id), "name": latest.inspector_name},
            "inspected_at": latest.measured_at.isoformat(),
            "calibration": calibration, "power_dbm": power, **({"judged": judged} if judged else {}),
        }
        if measurement["loss"] is not None:
            check["loss"] = measurement["loss"]      # записано стендом (0226)
        else:
            _with_loss(check, loss_norm)            # замер до 0226 — по его трассам
        checks.append(check)
        # Начальник ОТК (руководитель отдела «ОТК», `otk_head`) подписывает годное изделие, принятое ОТК, той же датой,
        # что контролёр (владелец 01.12.2026: «дату такую же»); его нет или изделие не принято — строки для руки.
        if head and check["verdict"] == "pass" and serial is not None and otk_accepted_status(
                serial.status.value, serial.current_box_id is not None):
            approval = {"head": head, "date": shop_day(latest.measured_at).isoformat()}
    control = etk_control(document, etk_side)
    sample = None
    if latest is None and control["mode"] == "sample" and not vswr_in_sample(control, position):
        sample = _sample_result(uow_factory, task, control)
    certificate = _certificate(uow_factory, task, document, etk_side, cable, standard, loaded, latest, now)
    return {
        "product": {
            "task_id": str(task.id), "task_number": task.number, "project": task.project, "item": task.item,
            "name": task.name or etk["product_name"], "serial_number": serial.serial_number if serial else None,
            "factory_number": serial.factory_number if serial else None,
            "position": position, "status": serial.status.value if serial else None,
            "cable": {"name": cable.get("name"), "loss_db_m": cable.get("lossDbM"), "standard": standard or None},
            "length_m": etk_side.get("lengthM"), "ends": _ends_result(etk_side),
        },
        "etk": etk,
        "norm": {
            **_norm_result(norm),
            "basis": ((f"ЭТК {etk['item_index']}, ревизия {_judged_revision(task, etk, norm, latest)}" if etk["techcard_id"]
                       else "ЭТК задания не найдена")
                      + (f"; {norm['basis']}" if isinstance(norm, Mapping) and norm.get("basis") else "")),
            "from_snapshot": latest is not None,
            "loss": loss_norm,
        },
        "checks": checks,
        "control": control,
        # Изделие вне выборки «1 из N» без своего замера: паспорт ссылается на результаты выборки партии.
        "vswr_sample": sample,
        "verdict": checks[0]["verdict"] if checks else None,
        "approval": approval,
        "inspector": checks[0]["inspector"] if checks else None,
        "inspected_at": checks[0]["inspected_at"] if checks else None,
        "certificate": certificate,
    }


def loss_norm_result(norm: Mapping[str, Any], top_mhz: float | None = None) -> dict[str, Any]:
    """Норма вносимых потерь паспорта (владелец 01.12.2026: «так же по затуханию») — `assembly_loss_norm` той же нормы
    (снимка последнего замера) на верхней частоте его полосы, как её считал стенд."""
    found = assembly_loss_norm(norm, top_mhz)
    return {"status": found["status"], "reason": found["reason"], "loss_max_db": found["lossMaxDb"],
            "cable_db": found["cableDb"], "connector_db": found["connectorDb"], "top_mhz": found["topMhz"],
            "source": found["source"]}


def _with_loss(check: dict[str, Any], loss_norm: Mapping[str, Any]) -> None:
    """Затухание замера до 0226 (решение по затуханию тогда не записывалось): пик по трассам S21 / S12 записи и норма
    паспорта — для строки «Затухание», без решения: такой замер затуханием не бракуется (как у стенда и вкладки
    «Паспорта», 0226: undefined не мешает)."""
    check.setdefault("vswr_verdict", check["verdict"])
    found = peak(loss_series(check))
    if found is None:
        check["loss"] = None
        return
    limit = loss_norm.get("loss_max_db") if loss_norm.get("status") == "ok" else None
    check["loss"] = {"peak_db": round(found[1], 3), "peak_mhz": found[0], "norm_db": limit, "verdict": None}


def _judged(uow, item: VswrMeasurement) -> dict[str, Any] | None:
    """По чему судили замер — из его файла: сколько точек в полосе (`points`), какую часть полосы файл покрыл (`band_mhz`) и
    сами кривые, только внутри неё. Паспорт печатает и рисует это, а не `trace` записи: там не больше 500 точек на всю
    развёртку (`vswr.TRACE_LIMIT`), первая из них в полосе — не первая точка файла, а последняя может лежать выше полосы.
    Решение контролёра (`border_decision`, `confirm_pass`) — по точкам замера, о котором оно: у замера двумя файлами — по обоим
    концам, хотя сама строка решения хранит файл худшего. Файла не прочитать — None: паспорт строится по записи, как раньше.

    Замер до 0226 затухания не записал (`loss_peak_db`): число на его паспорте — с кривой записи, и её же рисует график. По
    файлу оно было бы другим, а решения по нему нет, — поэтому кривых затухания здесь у него нет."""
    meta = item.file_meta or {}
    decided = meta.get("decision_of") or meta.get("confirmation_of")
    curves = uow.vswr.samples(UUID(decided) if decided else item.id) or _file_curves(uow, item.id)
    low, high = item.band_from_mhz, item.band_to_mhz
    inside = {name: judged_points(points, low, high) for name, points in curves.items()}
    ends = sorted(name for name in curves if name.endswith(("S11", "S22")) and inside[name])
    if not ends:
        return None
    summary = meta.get("summary_trace")
    return {
        "points": max(len(inside[name]) for name in ends),
        "band_mhz": covered_band([curves[name] for name in ends], low, high),
        # Кривые те же, что у записи; у решения контролёра и у замера до 0182 она одна, без имени.
        **({"traces": [{"name": row.name, "quantity": row.quantity,
                        "trace": _drawn(inside.get(row.name, ()), "value", lowest=row.quantity == "magnitude")}
                       for row in item.traces if row.quantity == "vswr" or item.loss_peak_db is not None]}
           if item.traces else {"trace": _drawn(inside[summary if summary in ends else ends[0]], "vswr")}),
    }


def _file_curves(uow, measurement_id: UUID) -> dict[str, Any]:
    """Кривые из самого файла: у записи до 0182 своих нет — ни у неё, ни у решения контролёра по ней."""
    stored = uow.vswr.file(measurement_id)
    try:
        return {trace.name: trace.points for trace in parse_vna_traces(stored[1], stored[0])} if stored else {}
    except VnaFileError:
        return {}


def _drawn(points, value: str, *, lowest: bool = False) -> list[dict[str, float]]:
    """Кривая для графика: не больше 500 точек, среди них первая, последняя и худшая."""
    worst = (min if lowest else max)(range(len(points)), key=lambda index: points[index][1], default=0)
    return [{"mhz": round(hz / 1e6, 6), value: round(found, 4)}
            for hz, found in downsample(points, keep=(0, worst, len(points) - 1), lowest=lowest)]


def _calibration(uow, file_meta: Mapping[str, Any] | None) -> tuple[dict[str, Any] | None, float | None, int | None]:
    """(калибровка, мощность, точки) замера со стенда ВАЦ: сеанс из `capture_settings.session_id` — АКМ (карточка СИ
    и заводской №) и дата калибровки сеанса, мощность и число точек профиля (файл хранит только полосу изделия,
    `item_band_of` — точек в нём). Замер из файла — (None, None, None)."""
    settings = (file_meta or {}).get("capture_settings") or {}
    if not isinstance(settings, Mapping):
        return None, None, None
    power = settings.get("power_dbm")
    points = (item_band_of(file_meta) or settings).get("points")
    calibration = None
    try:
        session = uow.session.get(VnaSessionRow, UUID(str(settings.get("session_id")))) if settings.get("session_id") else None
    except ValueError:
        session = None
    if session is not None:
        acm = (session.snapshot or {}).get("acm") or {}
        card = None
        try:
            card = uow.instruments.get(UUID(str(acm.get("id")))) if acm.get("id") else None
        except ValueError:
            card = None
        if card is not None or acm.get("serial"):
            calibration = {
                "kit": (card.name if card is not None else "") or "АКМ",
                "serial_number": acm.get("serial") or (card.serial_number if card is not None else None),
                "date": shop_day(session.calibrated_at).isoformat() if session.calibrated_at else None,
            }
    return (calibration, float(power) if isinstance(power, (int, float)) else None,
            int(points) if isinstance(points, (int, float)) and points > 1 else None)


OTK_DEPARTMENTS = ("отк", "отдел технического контроля", "отдел отк")


def is_otk_department(name: object) -> bool:
    """Отдел ОТК по названию: «ОТК», «Отдел ОТК», «Отдел технического контроля», в том числе с пояснением в скобках —
    на проде отдел называется «Отдел технического контроля (ОТК)»."""
    folded = _folded(name)
    return folded in OTK_DEPARTMENTS or folded.split(" (")[0] in OTK_DEPARTMENTS or "(отк)" in folded
OTK_HEAD_TITLE = "начальник отк"


def _folded(text: object) -> str:
    return " ".join(str(text or "").split()).casefold()


def otk_head(uow) -> str:
    """ФИО начальника ОТК для подписи паспорта: руководитель отдела «ОТК» («Сотрудники» → отделы и их руководители);
    отдела или руководителя нет — действующий сотрудник с должностью «Начальник ОТК»; нет и его — ''."""
    heads = uow.session.execute(select(IdentityDepartmentRow.name, IdentityUserRow.name).join(
        IdentityUserRow, IdentityUserRow.id == IdentityDepartmentRow.head_user_id,
    ).where(IdentityUserRow.active.is_(True)).order_by(IdentityDepartmentRow.position)).all()
    head = next((" ".join(name.split()) for department, name in heads if is_otk_department(department)), "")
    if head:
        return head
    rows = uow.session.scalars(select(IdentityUserRow).where(IdentityUserRow.active.is_(True),
                                                             IdentityUserRow.job_title != ""))
    found = sorted(" ".join(row.name.split()) for row in rows if _folded(row.job_title) == OTK_HEAD_TITLE)
    return found[0] if found else ""


def _customer(uow_factory, project: str) -> str | None:
    """Заказчик проекта из списка проектов плана (`production_plan_projects`); не задан — None."""
    canon = normalize_project_number(project)
    with uow_factory() as uow:
        found = next((item.customer for item in uow.plan_projects.list()
                      if normalize_project_number(item.project) == canon and str(item.customer or "").strip()), "")
    return str(found).strip() or None


def _certificate(uow_factory, task, document: Mapping[str, Any], etk_side: Mapping[str, Any], cable: Mapping[str, Any],
                 standard: str, loaded, latest: VswrMeasurement | None, now: datetime) -> dict[str, Any]:
    """Сведения «Паспорта качества» (форма без чертежа, владелец 01.12): шапка (заказчик, заказ, даты; номера задания «ПЗ-…» в паспорте нет — владелец 01.12: «вместо ПЗ — понятные номера») и
    строки разделов «Параметры», «Механические», «Климатические», «Электрические» (справочные — по кабелю) — только
    то, что есть в ЭТК и справочниках; КСВН и диапазон частот клиент печатает из нормы и замера."""
    name = str(cable.get("name") or "")
    card = cable_card(loaded[1], name) if loaded is not None and name else None
    wire = cable_row(loaded[2], card, name) if loaded is not None and name else {}
    config = document.get("build_config") if isinstance(document, Mapping) else None
    coax = config.get("coax") if isinstance(config, Mapping) else None
    band = etk_side.get("bandMhz")
    band_to = band[1] if isinstance(band, (list, tuple)) and len(band) > 1 else None
    made, made_source = made_on(task, latest.measured_at if latest is not None else None)
    ends = [end for end in etk_side.get("ends") or () if isinstance(end, Mapping)]
    return {
        # Дата выдачи — дата решения ОТК (последний замер изделия): перепечатка даёт тот же паспорт.
        "issued_on": (latest.measured_at.date() if latest is not None else now.date()).isoformat(),
        "made_on": made.isoformat() if made is not None else None,
        "made_on_source": made_source,
        "customer": _customer(uow_factory, task.project),
        "order_number": task.project,
        "quantity": 1,
        "parameters": parameter_rows(coax if isinstance(coax, Mapping) else None, ends, etk_side.get("lengthM"),
                                     name, standard, card, wire),
        "mechanical": mechanical_rows(card),
        "climatic": climatic_rows(card, wire),
        "electrical": electrical_rows(card, wire, band_to),
    }
