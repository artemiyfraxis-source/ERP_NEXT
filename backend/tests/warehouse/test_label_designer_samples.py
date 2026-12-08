"""The label designer of the 04.12.2026 renders: hidden elements, real samples, thumbnails and a draft's test print."""

from __future__ import annotations

import io

import pytest
from PIL import Image
from sqlalchemy import select

from app.main import app
from app.modules.warehouse.label_jobs import LabelJobRow
from app.modules.warehouse.labels.render import render
from app.modules.warehouse.labels.settings import PrintSettings
from app.modules.warehouse.labels.template import LabelTemplate
from app.modules.warehouse.labels_application import DRAFT_REVISION, designer_sample, lot_content, SAMPLE
from tests.view_access import as_viewer
from tests.warehouse.test_api import warehouse_api  # noqa: F401 — fixture
from tests.warehouse.test_label_templates import MINE, element, tpl


@pytest.fixture()
def labels(warehouse_api):  # noqa: F811
    return warehouse_api


def _jobs() -> list[LabelJobRow]:
    with app.state.warehouse_uow_factory() as uow:
        rows = list(uow.session.scalars(select(LabelJobRow).order_by(LabelJobRow.created_at)))
        uow.session.expunge_all()
    return rows


def test_a_hidden_element_stays_in_the_template_but_does_not_print():
    shown = LabelTemplate.model_validate(tpl(element(id="grn", font_mm=4), element(id="name", field="name", y_mm=12)))
    hidden = LabelTemplate.model_validate(tpl(element(id="grn", font_mm=4), element(id="name", field="name", y_mm=12, hidden=True)))
    settings = PrintSettings(width_mm=58, height_mm=40)
    content = lot_content(SAMPLE)
    assert content.value("name") in render(shown, content, settings).texts
    assert content.value("name") not in render(hidden, content, settings).texts
    assert content.value("grn") in render(hidden, content, settings).texts
    assert hidden.model_dump()["elements"][1]["hidden"] is True


def test_samples_offer_printed_lots_first_and_the_built_in_sample(labels):
    client, lot = labels
    assert client.post(f"/api/stock/batches/{lot.id}/label", json={"copies": 1}).status_code == 200
    answer = client.get("/api/stock/labels/templates/lot/samples")
    assert answer.status_code == 200, answer.text
    body = answer.json()
    recent = [item for item in body["samples"] if item["group"] == "recent"]
    assert [item["id"] for item in recent] == [str(lot.id)]
    assert recent[0]["values"]["grn"] == recent[0]["number"] and recent[0]["at"]
    # The one lot is also the longest name: a lot is offered once, under «recent».
    assert len(body["samples"]) == 1
    assert body["builtin"]["id"] == "" and body["builtin"]["values"]["grn"] == SAMPLE.grn
    # Another category has none of these lots: only its own built-in sample.
    ppm = client.get("/api/stock/labels/templates/lot/samples", params={"category": "PPM"}).json()
    assert ppm["samples"] == [] and ppm["builtin"]["number"] == "PPM.26.000002"
    assert client.get("/api/stock/labels/templates/lot/samples", params={"category": "XYZ"}).status_code == 422


def test_the_ГП_sample_carries_the_acts_own_number():
    content = designer_sample("intake", "FRX")
    assert (content.code, content.category, content.value("project_item")) == ("FRX.26.000012", "FRX", "533К.12 КБ1")
    assert content.stamp.show


def test_a_draft_test_print_draws_the_unsaved_template_on_the_chosen_sample(labels):
    client, lot = labels
    done = client.post("/api/stock/labels/templates/lot/58x40/test", json={"template": MINE, "sample": str(lot.id)})
    assert done.status_code == 200, done.text
    [job] = _jobs()
    assert (job.kind, job.lot_id, job.template_version) == ("sample", None, DRAFT_REVISION)
    assert job.grn_provenance is None or job.grn_provenance["template"]["elements"][0]["id"] == "grn"
    saved = client.post("/api/stock/labels/templates/lot/58x40/test")
    assert saved.status_code == 200 and _jobs()[-1].template_version != DRAFT_REVISION
    assert client.post("/api/stock/labels/templates/lot/58x40/test", json={"sample": "x"}).status_code == 404
    assert client.get("/api/stock/labels/templates/lot").json()["formats"]["58x40"]["is_default"], "a test saves nothing"


def test_the_card_thumbnail_is_the_current_template_on_its_sample_for_viewers_too(labels):
    client, _ = labels
    as_viewer("management", "warehouse")
    png = client.get("/api/stock/labels/templates/lot/58x30/sample.png", params={"category": "PPM"})
    intake = client.get("/api/stock/labels/templates/intake/58x30/sample.png", params={"category": "FRX"})
    instrument = client.get("/api/stock/labels/templates/instrument/58x30/sample.png")
    for answer in (png, intake, instrument):
        assert answer.status_code == 200, answer.text
        assert answer.headers["content-type"] == "image/png"
        assert Image.open(io.BytesIO(answer.content)).size == (685, 354)


def test_the_templates_answer_carries_the_built_in_elements_to_put_back(labels):
    client, _ = labels
    formats = client.get("/api/stock/labels/templates/instrument").json()["formats"]
    ids = [item["id"] for item in formats["58x30"]["builtin"]["elements"]]
    assert "table_band_head" in ids and "rule_1" in ids
