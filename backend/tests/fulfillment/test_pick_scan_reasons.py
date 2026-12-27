"""У каждого отказа скана ГРН — устойчивый код (`reason` рядом с `detail`): по нему, а не по словам, экран набора решает,
предложить ли партию другому заказу и сказать ли «уже в резерве» (проверка #1715). Перечисление полное: новый отказ без
кода не создать, новый код без случая здесь не пройдёт."""

import re
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from app.modules.fulfillment import pick_scan as module
from app.modules.fulfillment.domain import FulfillmentValidationError, KitReserve
from app.modules.fulfillment.pick_scan import PickLotCommand, PickScanRefused, ScanReason, pick_lot
from app.modules.warehouse.domain import StockLot, WarehouseValidationError
from tests.fulfillment.test_pick_api import KEEPER, NOW, PROJECT, env, reserved_on  # noqa: F401

PART = ("XHP-4", "Корпус JST XHP-4")
GRN = "PPM.26.0000001"
SOURCES = (Path(module.__file__), Path(module.__file__).parents[2] / "workflows" / "kit_pick_scan.py")


def shelf(factory, grn: str = GRN, quantity: str = "25", *, article: str = PART[0], name: str = PART[1], unit: str = "шт",
          package: str = "", quarantined: bool = False) -> StockLot:
    item = StockLot.create(
        warehouse="ЦАР", grn=grn, package=package, name=name, item_type="Комплектующие", purpose="Склад", unit=unit,
        quantity=Decimal(quantity), storage_location="1F4", source_receiving_ids=(f"r-{grn}-{package}",), article=article,
    )
    if quarantined:
        item = replace(item, grn_contract_version=1, grn_id=uuid4(), grn_category="PPM", grn_context={}, quality_state="QTN",
                       quality_version=1, expiry_required=False)
    with factory() as uow:
        uow.warehouse.add(item)
        uow.commit()
    return item


def kit(client, kb: str, need: str = "10", *, part: tuple[str, str] = PART, purpose: str = "", project: str = PROJECT) -> dict:
    response = client.post("/api/issues", headers={"Idempotency-Key": f"t-{uuid4()}"}, json={
        "purpose": purpose or f"{project} · {kb} · Жгут", "deadline": "2026-12-20",
        "lines": [{"article": part[0], "name": part[1], "unit": "шт", "requirement": need}]})
    assert response.status_code == 200, response.text
    return response.json()["request"]


def here(client, code: str = GRN, project: str = PROJECT):
    return client.post(f"/api/issues/projects/{project}/scan-grn", json={"code": code})


def board(client, code: str = GRN):
    return client.post("/api/issues/scan-grn", json={"code": code})


def not_a_grn(client, factory, _patch):
    return [here(client, "12C7B"), board(client, "12C7B")]


def lot_not_found(client, factory, _patch):
    return [here(client), board(client)]


def lot_empty(client, factory, _patch):
    from app.modules.warehouse.infrastructure import StockLotRow
    item = shelf(factory)
    with factory() as uow:
        uow.session.get(StockLotRow, item.id).written_off = Decimal("25")
        uow.commit()
    return [here(client), board(client)]


def not_issuable(client, factory, _patch):
    shelf(factory, quarantined=True)
    kit(client, "КБ1")
    return [here(client), board(client)]


def several_packages(client, factory, _patch):
    shelf(factory, package="1"), shelf(factory, package="2")
    kit(client, "КБ1")
    return [here(client), board(client)]


def no_project(client, factory, _patch):
    shelf(factory)
    return [here(client, project="%20")]


def no_waiting_position(client, factory, _patch):
    shelf(factory)
    kit(client, "КБ1", part=("KD-9", "Гильза"))
    return [here(client), board(client)]


def already_picked(client, factory, _patch):
    item = shelf(factory)
    kit(client, "КБ1")
    assert here(client).status_code == 200 and reserved_on(factory, item.id) == Decimal("10")
    return [here(client)]


def lookalike(client, factory, _patch):
    shelf(factory, article="НВ-4 0.5 красный", name="НВ-4 0.5 красный")
    kit(client, "КБ1", part=("НВ4 0,5 красный", "НВ4 0,5 красный"))
    return [board(client)]


def unit_mismatch(client, factory, _patch):
    shelf(factory, unit="кг")
    kit(client, "КБ1")
    return [here(client), board(client)]


def no_free_stock(client, factory, _patch):
    shelf(factory)
    kit(client, "КБ1", "25", project="999К.1")
    assert here(client, project="999К.1").status_code == 200
    kit(client, "КБ1")
    return [here(client), board(client)]


def held_by_other_kb(client, factory, _patch):
    item = shelf(factory)
    with factory() as uow:
        uow.warehouse.add(item.reserve(Decimal("25")))
        uow.kit_reserves.add(KitReserve(
            id=uuid4(), project=PROJECT, item_index="КБ2", article=PART[0], lot_id=item.id, warehouse=item.warehouse,
            grn=item.grn, package=item.package, unit=item.unit, quantity=Decimal("25"), created_at=NOW, created_by="Технолог"))
        uow.commit()
    kit(client, "КБ1")
    return [here(client), board(client)]


def request_gone(client, factory, _patch):
    item = shelf(factory)
    with pytest.raises(PickScanRefused) as refused:  # заявку закрыли между выбором и резервом
        pick_lot(PickLotCommand(project="", lot_id=item.id, actor=KEEPER, now=NOW, request_id=uuid4()), factory)
    return [refused.value]


def changed(client, factory, patch):
    shelf(factory)
    kit(client, "КБ1")
    answers = []
    for error in (FulfillmentValidationError("нет позиций, ждущих партию"), WarehouseValidationError("Партия на удержании")):
        def bind(*_args, raised=error):
            raise raised
        patch.setattr(module, "bind_project_lots", bind)
        answers += [here(client), board(client)]
    return answers


CASES = {
    ScanReason.NOT_A_GRN: not_a_grn, ScanReason.LOT_NOT_FOUND: lot_not_found, ScanReason.LOT_EMPTY: lot_empty,
    ScanReason.NOT_ISSUABLE: not_issuable, ScanReason.SEVERAL_PACKAGES: several_packages, ScanReason.NO_PROJECT: no_project,
    ScanReason.REQUEST_GONE: request_gone, ScanReason.NO_WAITING_POSITION: no_waiting_position,
    ScanReason.ALREADY_PICKED: already_picked, ScanReason.LOOKALIKE: lookalike, ScanReason.UNIT_MISMATCH: unit_mismatch,
    ScanReason.NO_FREE_STOCK: no_free_stock, ScanReason.HELD_BY_OTHER_KB: held_by_other_kb, ScanReason.CHANGED: changed,
}


@pytest.mark.parametrize("reason", list(ScanReason), ids=lambda reason: reason.value)
def test_every_refusal_carries_its_code_next_to_the_text(env, monkeypatch, reason):
    client, factory, _sessions = env
    for answer in CASES[reason](client, factory, monkeypatch):
        if isinstance(answer, PickScanRefused):
            assert answer.reason is reason and str(answer)
            continue
        body = answer.json()
        assert answer.status_code == 422 and set(body) == {"detail", "reason"}, body
        assert body["reason"] == reason.value, body
        assert isinstance(body["detail"], str) and body["detail"]


def test_a_refusal_cannot_be_written_without_a_code():
    with pytest.raises(TypeError):
        PickScanRefused("текст")
    with pytest.raises(ValueError):
        PickScanRefused("текст", "придумано")
    calls = [call for source in SOURCES for call in re.findall(r"raise PickScanRefused\((.*?)\n(?=\s*\S)", source.read_text("utf-8"), re.S)]
    used = {name for source in SOURCES for name in re.findall(r"ScanReason\.([A-Z_]+)", source.read_text("utf-8"))}
    assert len(calls) >= len(ScanReason) and used == {reason.name for reason in ScanReason}


def test_the_codes_the_screen_reads_stay_as_they_are():
    """Экран (F05) сравнивает эти строки: переименовать код — сломать вопрос о другом заказе."""
    assert [reason.value for reason in ScanReason] == [
        "not_a_grn", "lot_not_found", "lot_empty", "not_issuable", "several_packages", "no_project", "request_gone",
        "no_waiting_position", "already_picked", "lookalike", "unit_mismatch", "no_free_stock", "held_by_other_kb", "changed"]


def test_a_refused_scan_writes_nothing_and_the_message_has_a_decimal_comma(env):
    client, factory, _sessions = env
    item = shelf(factory, quantity="7.25")
    first, second = kit(client, "КБ1", "5"), kit(client, "КБ2", "5")
    taken = here(client)
    assert taken.status_code == 200 and "reason" not in taken.json()
    assert taken.json()["message"] == f"{GRN} → {PROJECT} КБ1, КБ2: 7,25 шт; КБ2 ждёт ещё 2,75"
    assert (taken.json()["reserved"], taken.json()["remaining"]) == ("7.25", "2.75")  # числа — как были
    refused = here(client)
    assert refused.json()["reason"] == "no_free_stock" and reserved_on(factory, item.id) == Decimal("7.25")
    with factory() as uow:
        versions = [uow.fulfillment.get(UUID(request["id"])).version for request in (first, second)]
    assert versions == [first["version"] + 1, second["version"] + 1]
