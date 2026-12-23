"""Выдача паспорта качества из архива (0226, решение 27.11.2026 «PDF-архив + бумага»).

Паспорт изделия выдаётся один раз на основание — после решения ОТК по изделию («Принято ОТК» / «Сдано на ГП») и
только годного (худшее из КСВН и затухания): первая печать или «PDF» после приёмки кладут PDF в
`production_passport_documents`, дальше все получают те же байты. Электронный паспорт без входа архив только читает,
никогда не пишет. Основание — последний замер изделия, а изделие вне выборки «1 из N» без своего замера — выборка
партии (отпечаток её последних результатов). Новый замер — новое основание, новая версия; прежняя остаётся в архиве.
До приёмки ОТК и у негодного изделия лист строится заново и паспортом не считается.

Паспорт любого другого изделия, принятого ОТК (владелец 03.12.2026: «всё, что сделали, должно получить номер и типа
паспорт»; `item_passport.py`, `kind: "item"`): основание — принятая попытка ОТК изделия («review:<id>», ОТК по изделиям)
или коробка ОТК, которой изделие принято партией («box:<id>»); замера у такого паспорта нет (0235).

Напечатанный и электронный PDF несут ФИО контролёра и начальника ОТК (подписи приёмки по ГОСТ Р 2.610-2019) — решение
владельца 01.12.2026; на странице электронного паспорта фамилий нет.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
import hashlib
import json
from typing import Any
from uuid import UUID

from sqlalchemy.exc import IntegrityError

from app.modules.production.traceability import otk_accepted_status
from app.shared.clock import shop_wall
from app.shared.public_url import item_passport_url
from app.workflows.coax_passport_pdf import DRAFTS, coax_passport_pdf, document_designation, drawn_from_file
from app.workflows.passport_sheet import item_passport_pdf, sample_units

ITEM = "item"   # `kind` паспорта любого изделия, принятого ОТК (без замера КСВН)


def passport_pdf(passport: Mapping[str, Any], *, public_url: str = "") -> bytes:
    """Лист паспорта по его JSON: коаксиальная сборка с замером — `coax_passport_pdf`, любое другое изделие —
    `item_passport_pdf`."""
    if passport.get("kind") == ITEM:
        return item_passport_pdf(passport, public_url=public_url)
    if passport.get("kind") == "batch":
        from app.workflows.batch_passport import batch_passport_pdf

        return batch_passport_pdf(passport, public_url=public_url)
    return coax_passport_pdf(passport, public_url=public_url)


def item_basis(passport: Mapping[str, Any]) -> str | None:
    """Основание паспорта изделия без замера: «review:<id>» — принятая попытка ОТК изделия, «box:<id>» — коробка ОТК,
    принявшая изделие партией; не принято — None."""
    acceptance = passport.get("acceptance") if isinstance(passport.get("acceptance"), Mapping) else None
    if not acceptance:
        return None
    if acceptance.get("mode") == "items" and acceptance.get("review_id"):
        return f"review:{acceptance['review_id']}"
    box = acceptance.get("box") if isinstance(acceptance.get("box"), Mapping) else {}
    if acceptance.get("mode") == "batch" and box.get("id"):
        return f"box:{box['id']}"
    return None


def passport_basis(passport: Mapping[str, Any]) -> tuple[str, UUID | None] | None:
    """(основание, id замера) паспорта с решением «Годно»; иначе None — выдавать в архив нечего."""
    acceptance = passport.get("acceptance") if isinstance(passport.get("acceptance"), Mapping) else {}
    if passport.get("kind") == ITEM or acceptance.get("concession"):
        # Паспорт изделия — по приёмке ОТК; сборка «использовать как есть» — по решению о несоответствии, не по замеру.
        key = item_basis(passport)
        return (key, None) if key else None
    check = next((item for item in passport.get("checks") or () if item.get("kind") == "vswr"), None)
    if check is not None:
        measurement = check.get("measurement") or {}
        if check.get("verdict") != "pass" or not measurement.get("id"):
            return None
        return str(measurement["id"]), UUID(str(measurement["id"]))
    # Годен — образец группы этого изделия (`sample_units`), а не вся выборка; отпечаток — по всей выборке, как у уже
    # выданных паспортов.
    judged = sample_units(passport)
    if not judged or any(unit.get("verdict") != "pass" for unit in judged):
        return None
    measured = [unit for unit in (passport.get("vswr_sample") or {}).get("units") or () if unit.get("verdict")]
    fingerprint = json.dumps([(unit.get("position"), unit.get("verdict"), unit.get("max_vswr")) for unit in measured],
                             ensure_ascii=False, separators=(",", ":"))
    return "sample:" + hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:40], None


def decision_stamp(passport: Mapping[str, Any]) -> datetime | None:
    """Время решения ОТК, как оно напечатано на листе (стенные часы цеха, без пояса) — его хранит выданный паспорт
    (0271). Решения с временем нет (выборка партии) — None: на листе стоит день выдачи."""
    stamp = passport.get("inspected_at")
    return shop_wall(datetime.fromisoformat(str(stamp))) if stamp else None


def printed_as_issued(passport: dict[str, Any], document: Any) -> dict[str, Any]:
    """Паспорт, который уже выдан (`document` — его строка архива): решение ОТК — с тем временем, с которым лист выдан
    (`decided_local`), а не пересчитанным из момента. Им печатают перевыпуск, электронный паспорт и карточка изделия. Не
    выдан или время то же — паспорт как есть."""
    if document is None or decision_stamp(passport) == document.decided_local:
        return passport
    stamp, day = document.decided_local.isoformat(), document.decided_local.date().isoformat()
    certificate = {**(passport.get("certificate") or {}), "issued_on": day}
    decided = passport.get("inspected_at")
    if not decided:
        return {**passport, "certificate": certificate}
    if certificate.get("made_on_source") == "measurement":      # дата изготовления — то же решение, не последняя сдача
        certificate["made_on"] = day
    shown = {**passport, "certificate": certificate, "inspected_at": stamp}
    if passport.get("approval"):
        shown["approval"] = {**passport["approval"], "date": day}
    if (passport.get("acceptance") or {}).get("decided_at") == decided:
        shown["acceptance"] = {**passport["acceptance"], "decided_at": stamp}
    if passport.get("checks"):
        shown["checks"] = [{**check, "inspected_at": stamp} if check.get("inspected_at") == decided else check
                           for check in passport["checks"]]
    return shown


def as_on_paper(uow_factory: Callable[[], Any], serial_id: UUID, passport: dict[str, Any]) -> dict[str, Any]:
    """Электронный паспорт повторяет бумажный: строка полосы и график на странице — те же, что на выданном листе. Лист из
    архива, построенный по кривой записи (`coax_passport_pdf.drawn_from_file` — нет), таким и остаётся до перевыпуска, и
    страница строится так же. Не выдан или построен по файлу — паспорт как есть."""
    basis = passport_basis(passport) if any(check.get("judged") for check in passport.get("checks") or ()) else None
    if basis is None:
        return passport
    with uow_factory() as uow:
        issued = uow.passport_documents.find(serial_id, basis[0])
    if issued is None or drawn_from_file(issued[1]):
        return passport
    return {**passport, "checks": [{key: value for key, value in check.items() if key != "judged"} for check in passport["checks"]]}


def passport_status(factory_number: str | None, passport: Mapping[str, Any] | None) -> str:
    """Почему паспорта нет: «номер не выдан», «не измерено», «не принято ОТК»; паспорт есть — пусто."""
    if not factory_number:
        return "номер не выдан"
    if passport is not None and passport.get("kind") == ITEM:
        return "" if passport_basis(passport) is not None else "не принято ОТК"
    if passport is None:
        return "не измерено"
    sample = passport.get("vswr_sample") or {}
    if not passport.get("checks") and not any(unit.get("verdict") for unit in sample.get("units") or ()):
        return "не измерено"
    if passport_basis(passport) is not None:
        return ""
    verdicts = [check.get("verdict") for check in passport.get("checks") or ()] or [
        unit.get("verdict") for unit in sample_units(passport)]
    if "fail" in verdicts:
        return "не принято ОТК"
    reason = next((DRAFTS[verdict][0] for verdict in verdicts if verdict in DRAFTS), None)
    return reason or "не принято ОТК"


def passport_file_name(factory_number: str) -> str:
    """«Паспорт ПС.831К.КБ2.1.pdf» — по номеру паспорта; изделие без заводского номера — по тому, что есть."""
    number = factory_number.strip()
    return f"Паспорт {document_designation(number) if number.upper().startswith('FRX.') else number}.pdf"


# Изделие, принятое ОТК (решение ОТК по изделию, 0224) — только его паспорт выдаётся в архив.
OTK_ACCEPTED = ("Принято ОТК", "Сдано на ГП")


def accepted_by_otk(passport: Mapping[str, Any]) -> bool:
    # «Сдано на ГП» без приёмки ОТК (нет попытки и коробки — `acceptance`) принятым не считается (`otk_accepted_status`).
    product = passport.get("product") or {}
    return otk_accepted_status(str(product.get("status") or ""), bool(product.get("in_box") or passport.get("acceptance")))


def issued_pdf(uow_factory: Callable[[], Any], serial_id: UUID, passport: Mapping[str, Any], *, issued_by: str,
               now: datetime, archive: bool = True) -> tuple[bytes, bool]:
    """(PDF, из архива ли). Уже выданный паспорт — из архива, те же байты. Выдаётся в архив (первая печать после
    решения ОТК) только паспорт годного изделия с заводским номером, принятого ОТК; иначе — лист, построенный заново,
    без записи. `archive=False` (электронный паспорт без входа) — только читает архив, не пишет."""
    if passport.get("kind") == "batch":
        # Паспорт на партию — свой архив (0236, `batch_passport.issued_batch_pdf`), не архив паспортов изделий.
        from types import SimpleNamespace

        from app.workflows.batch_passport import issued_batch_pdf

        task = SimpleNamespace(id=UUID(str((passport.get("product") or {}).get("task_id"))))
        content, document = issued_batch_pdf(uow_factory, task, passport, issued_by=issued_by, now=now, archive=archive)
        return content, document is not None
    factory_number = str((passport.get("product") or {}).get("factory_number") or "")
    basis = passport_basis(passport)
    url = item_passport_url(factory_number) if factory_number else ""
    if basis is None or not factory_number:
        return passport_pdf(passport, public_url=url), False
    key, measurement_id = basis
    with uow_factory() as uow:
        found = uow.passport_documents.find(serial_id, key)
    if found is not None:
        return found[1], True
    content = passport_pdf(passport, public_url=url)
    if not archive or not accepted_by_otk(passport):
        return content, False
    for _attempt in range(2):
        try:
            with uow_factory() as uow:
                _document, stored = uow.passport_documents.issue(
                    serial_id=serial_id, measurement_id=measurement_id, basis_key=key, factory_number=factory_number,
                    file_name=passport_file_name(factory_number), pdf=content, issued_at=now,
                    issued_by=issued_by.strip() or "ERP", decided_local=decision_stamp(passport))
                uow.commit()
            return stored, True
        except IntegrityError:
            # Параллельная выдача: то же основание — отдаём выданный; другое заняло версию — ещё раз со следующей.
            with uow_factory() as uow:
                found = uow.passport_documents.find(serial_id, key)
            if found is not None:
                return found[1], True
    raise RuntimeError("Паспорт не удалось положить в архив: параллельные выдачи — повторите печать")


NOT_ARCHIVED = "Паспорта в архиве нет: перевыпускать нечего — сначала он выдаётся обычным порядком (после решения ОТК)"
REASON_REQUIRED = "Укажите причину перевыпуска"
NOT_ACCEPTED = "Изделие не принято ОТК или паспорт недоступен — перевыпуск возможен, только пока паспорт выдаётся"
CONFLICT = "Паспорт уже перевыпускается — обновите и повторите"


class ReissueRefused(Exception):
    """Перевыпуск невозможен — текст по-русски для ответа 409/422."""


def reissue_pdf(uow_factory: Callable[[], Any], serial_id: UUID, passport: Mapping[str, Any], *, actor: Any, reason: str,
                now: datetime, task: Any) -> dict[str, Any]:
    """Перевыпуск выданного паспорта новой версией по ТОМУ ЖЕ основанию (замер и вердикт не меняются): PDF строится заново
    нынешним построителем, кладётся в архив версией max+1 (`basis_key` «<основание>#r<n>»), прежние версии остаются.
    Те же условия, что у первой выдачи: изделие принято ОТК и паспорт доступен (паспорт на партию — есть принятые).
    Под замком задания, как первая выдача; гонка — «уже перевыпускается». Событие аудита — кто, зачем, версия «было →
    стало». → {"old_version", "new_version", "file_name"}."""
    reason = (reason or "").strip()
    if not reason:
        raise ReissueRefused(REASON_REQUIRED)
    batch = passport.get("kind") == "batch"
    if batch:
        from app.workflows.batch_passport import available, batch_passport_pdf, public_url, refused_of

        key = passport.get("basis_key")
        if refused_of(passport):
            raise ReissueRefused(refused_of(passport))
        if not available(passport):
            raise ReissueRefused(NOT_ACCEPTED)
        if not key:
            raise ReissueRefused(NOT_ARCHIVED)
        content = batch_passport_pdf(passport, public_url=public_url(passport))
        aggregate, kind = task.id, "batch"
    else:
        from app.workflows.item_passport import passport_available

        factory_number = str((passport.get("product") or {}).get("factory_number") or "")
        if not accepted_by_otk(passport) or not passport_available(passport):
            raise ReissueRefused(NOT_ACCEPTED)
        basis = passport_basis(passport)
        if basis is None or not factory_number:
            raise ReissueRefused(NOT_ARCHIVED)
        key = basis[0]
        content = passport_pdf(passport, public_url=item_passport_url(factory_number))
        aggregate, kind = serial_id, "item" if passport.get("kind") == ITEM else "coax"
    issuer = actor.name.strip() or "ERP"
    try:
        with uow_factory() as uow:
            uow.production.lock(task.id)   # замок задания, как у первой выдачи: двойной щелчок идёт по очереди
            if batch:
                done = uow.batch_passport_documents.reissue(task_id=task.id, basis_key=key, pdf=content, issued_at=now,
                                                            issued_by=issuer)
            else:
                done = uow.passport_documents.reissue(serial_id=serial_id, basis_key=key, pdf=content, issued_at=now,
                                                      issued_by=issuer)
            if done is None:
                raise ReissueRefused(NOT_ARCHIVED)
            old, new = done
            from uuid import uuid4

            from app.shared.events import AuditEvent

            uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=aggregate, event_type="production.passport_reissued",
                                     actor=actor, occurred_at=now, details={
                                         "reason": reason, "old_version": str(old.version),
                                         "new_version": str(new.version), "basis_key": key, "kind": kind}))
            uow.commit()
    except IntegrityError as error:
        raise ReissueRefused(CONFLICT) from error
    return {"old_version": old.version, "new_version": new.version, "file_name": new.file_name}
