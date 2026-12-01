"""«Паспорт качества» по форме без чертежа (владелец 01.12.2026): шапка и разделы из ЭТК, справочника кабелей и
списка проектов плана; полей чертежа заказчика в ответе нет, значения без данных не выдумываются."""

import json
from datetime import datetime
from pathlib import Path

from app.main import app
from app.modules.production.plan import PlanProjectSnapshot
from app.modules.references.cable_structure import card_from_seed
from app.modules.references.domain import CABLE_TABS
from tests.production.test_api import production_api  # noqa: F401
from tests.workflows.test_coax_vswr_api import (
    COAX_CONFIG, GOOD, ROWS, _FakeRefs, _as, _body, _card, _drop_refs, _instrument, _launch,
)

SEED = Path(__file__).resolve().parents[2] / "data" / "cables" / "coax-cables.json"


def _rg316():
    cables = json.loads(SEED.read_text(encoding="utf-8"))["cables"]
    position, item = next((i, item) for i, item in enumerate(cables) if item["name"] == "RG-316")
    return card_from_seed(item, position)


class _Records:
    def list(self, *, tab, **_kwargs):
        rows = ({"Марка": "RG316", "Стандарт": "MIL-DTL-17/113", "Цвета": "коричневый"},) if tab == CABLE_TABS else ROWS
        return [type("Record", (), {"fields": row})() for row in rows]


class _CardRefs(_FakeRefs):
    tech_operations = _Records()
    cable_structure = type("Cables", (), {"cards": staticmethod(lambda: [_rg316()])})()


def _config():
    coax = {**COAX_CONFIG["coax"], "sideA": {**COAX_CONFIG["coax"]["sideA"], "connName": "SMA-male"}}
    return {"coax": coax}


def _passport(client, position=1, *, customer=True, refs=_CardRefs):
    _as({"quality": "edit", "production": "edit"})
    app.state.references_uow_factory = lambda: refs()
    try:
        card = _card(None, config=_config())
        task, instrument = _launch(client, card, key=f"passport-form-{position}-{customer}"), _instrument(client)
        if customer:
            with app.state.production_uow_factory() as uow:
                uow.plan_projects.replace((PlanProjectSnapshot(project="591К.3", customer="ООО «Ромашка»",
                                                               imported_at=datetime(2026, 9, 1)),))
                uow.commit()
        recorded = client.post("/api/production/vswr", json=_body(
            task, instrument, GOOD, band_from_mhz=1000, band_to_mhz=3000))
        assert recorded.status_code == 200, recorded.text
        response = client.get(f"/api/production/vswr/tasks/{task['id']}/serials/{position}/passport")
    finally:
        _drop_refs()
    assert response.status_code == 200, response.text
    return task, response.json()


def test_certificate_header_and_sections_come_from_etk_cable_card_and_plan(production_api):  # noqa: F811
    client, _ = production_api
    task, body = _passport(client)
    certificate = body["certificate"]
    assert certificate["customer"] == "ООО «Ромашка»"
    assert certificate["order_number"] == "591K.3" and certificate["batch"] == task["number"]
    assert certificate["quantity"] == 1 and certificate["issued_on"] == "2026-09-22"
    assert certificate["made_on"] == "2026-09-22" and certificate["made_on_source"] == "measurement"
    rows = {row["label"]: row["value"] for row in certificate["parameters"]}
    assert rows["Разъём (сторона 1)"] == "SMA-male (SMA-J-1)" and rows["Разъём (сторона 2)"] == "SMA-P-2"
    assert rows["Длина, м"] == "0,5" and rows["Марка кабеля"] == "RG-316 (MIL-DTL-17/113)"
    assert rows["Центральный проводник (диаметр), мм"] == "0,51" and rows["Изоляция (материал)"] == "ПТФЭ сплошной"
    assert rows["Внешняя оболочка (диаметр), мм"] == "2,49" and rows["Цвет"] == "коричневый"
    assert certificate["mechanical"] == [
        {"label": "Мин. радиус изгиба кабеля, мм", "value": "12,7 (однократный изгиб); 25 (многократный изгиб)"}]
    assert certificate["climatic"] == [{"label": "Диапазон рабочей температуры кабеля, °C", "value": "−55 … +200"}]
    electrical = {row["label"]: row["value"] for row in certificate["electrical"]}
    assert electrical["Волновое сопротивление, Ом"] == "50 ±2" and electrical["Погонная ёмкость, пФ/м"] == "96,5"
    # Чертежа заказчика нет: ни его номера, ни ТХ, ни пунктов чертежа.
    text = json.dumps(body, ensure_ascii=False)
    for absent in ("Чертёж", "drawing", "Пункт чертежа", "ТХ / спецификация"):
        assert absent not in text
    # Старые поля паспорта на месте — ответ совместим.
    assert body["product"]["cable"]["standard"] == "MIL-DTL-17/113" and body["checks"][0]["kind"] == "vswr"


def test_without_a_card_or_customer_rows_are_skipped_not_invented(production_api):  # noqa: F811
    client, _ = production_api
    _task, body = _passport(client, customer=False, refs=_FakeRefs)
    certificate = body["certificate"]
    assert certificate["customer"] is None
    labels = [row["label"] for row in certificate["parameters"]]
    assert labels == ["Разъём (сторона 1)", "Разъём (сторона 2)", "Длина, м", "Марка кабеля"]
    assert certificate["mechanical"] == [] and certificate["climatic"] == []
    assert all(row["label"] != "Погонная ёмкость, пФ/м" for row in certificate["electrical"])
