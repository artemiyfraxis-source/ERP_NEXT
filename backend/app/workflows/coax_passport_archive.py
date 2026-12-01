"""Выдача паспорта качества из архива (0226, решение 27.11.2026 «PDF-архив + бумага»).

Паспорт изделия с решением ОТК «Годно» выдаётся один раз на основание: первая печать, «PDF» или электронный паспорт
кладут PDF в `production_passport_documents`, дальше все получают те же байты. Основание — последний замер изделия, а
изделие вне выборки «1 из N» без своего замера — выборка партии (отпечаток её последних результатов). Новый замер —
новое основание, новая версия; прежняя остаётся в архиве. Изделие без решения «Годно» (брак, на границе, не измерено)
в архив не попадает: его лист строится заново и паспортом не считается.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
import hashlib
import json
from typing import Any
from uuid import UUID

from sqlalchemy.exc import IntegrityError

from app.shared.public_url import item_passport_url
from app.workflows.coax_passport_pdf import coax_passport_pdf


def passport_basis(passport: Mapping[str, Any]) -> tuple[str, UUID | None] | None:
    """(основание, id замера) паспорта с решением «Годно»; иначе None — выдавать в архив нечего."""
    check = next((item for item in passport.get("checks") or () if item.get("kind") == "vswr"), None)
    if check is not None:
        measurement = check.get("measurement") or {}
        if check.get("verdict") != "pass" or not measurement.get("id"):
            return None
        return str(measurement["id"]), UUID(str(measurement["id"]))
    sample = passport.get("vswr_sample") or {}
    measured = [unit for unit in sample.get("units") or () if unit.get("verdict")]
    if not measured or any(unit.get("verdict") != "pass" for unit in measured):
        return None
    fingerprint = json.dumps([(unit.get("position"), unit.get("verdict"), unit.get("max_vswr")) for unit in measured],
                             ensure_ascii=False, separators=(",", ":"))
    return "sample:" + hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:40], None


def passport_status(factory_number: str | None, passport: Mapping[str, Any] | None) -> str:
    """Почему паспорта нет: «номер не выдан», «не измерено», «не принято ОТК»; паспорт есть — пусто."""
    if not factory_number:
        return "номер не выдан"
    if passport is None:
        return "не измерено"
    sample = passport.get("vswr_sample") or {}
    if not passport.get("checks") and not any(unit.get("verdict") for unit in sample.get("units") or ()):
        return "не измерено"
    if passport_basis(passport) is not None:
        return ""
    verdicts = [check.get("verdict") for check in passport.get("checks") or ()] or [
        unit.get("verdict") for unit in sample.get("units") or () if unit.get("verdict")]
    return "на границе — требуется перемер" if "border" in verdicts and "fail" not in verdicts else "не принято ОТК"


def revision_row(version: int, issued_at: datetime, basis_key: str) -> dict[str, Any]:
    """Строка листа регистрации изменений: первая выдача; дальше — по новому замеру или новой выборке партии."""
    if version == 1:
        change = "Первая выдача"
    elif basis_key.startswith("sample:"):
        change = "Повторная выдача: новые результаты выборки партии"
    else:
        change = "Повторная выдача: новый замер КСВН"
    return {"version": version, "date": issued_at.date().isoformat(), "change": change}


def passport_file_name(factory_number: str) -> str:
    return f"Паспорт {factory_number}.pdf"


def issued_pdf(uow_factory: Callable[[], Any], serial_id: UUID, passport: Mapping[str, Any], *, issued_by: str,
               now: datetime) -> tuple[bytes, bool]:
    """(PDF, из архива ли). Решение «Годно» и выданный номер — паспорт из архива (первый раз кладётся туда);
    иначе — лист, построенный заново, без записи в архив."""
    factory_number = str((passport.get("product") or {}).get("factory_number") or "")
    basis = passport_basis(passport)
    if basis is None or not factory_number:
        return coax_passport_pdf(passport, public_url=item_passport_url(factory_number) if factory_number else ""), False
    key, measurement_id = basis
    with uow_factory() as uow:
        found = uow.passport_documents.find(serial_id, key)
        previous = uow.passport_documents.versions(serial_id) if found is None else []
    if found is not None:
        return found[1], True
    # Лист регистрации изменений: выданные редакции этого заводского номера и новая (владелец 01.12).
    revisions = [revision_row(document.version, document.issued_at, document.basis_key) for document in previous]
    revisions.append(revision_row(len(previous) + 1, now, key))
    content = coax_passport_pdf({**passport, "revisions": revisions}, public_url=item_passport_url(factory_number))
    try:
        with uow_factory() as uow:
            _document, stored = uow.passport_documents.issue(
                serial_id=serial_id, measurement_id=measurement_id, basis_key=key, factory_number=factory_number,
                file_name=passport_file_name(factory_number), pdf=content, issued_at=now,
                issued_by=issued_by.strip() or "ERP")
            uow.commit()
        return stored, True
    except IntegrityError:
        # Тот же паспорт выдали параллельно — отдаём выданный.
        with uow_factory() as uow:
            found = uow.passport_documents.find(serial_id, key)
        if found is None:
            raise
        return found[1], True
