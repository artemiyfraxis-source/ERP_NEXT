"""GRN-D category defaults, exact raster payloads, editing and immutable job provenance."""

from dataclasses import replace
from datetime import date
from uuid import UUID

import pytest
from sqlalchemy import select, update

from app.main import app
from app.modules.warehouse.label_jobs import LabelJobRow, claim
from app.modules.warehouse.label_templates import LabelTemplateRow
from app.modules.warehouse.infrastructure import StockLotRow
from app.modules.warehouse.labels.defaults import GRN_DESIGN_REVISIONS, default_template, grn_template
from app.modules.warehouse.labels.layout import GrnLabelData, js_round
from app.modules.warehouse.labels.render import render
from app.modules.warehouse.labels.settings import PrintSettings
from app.modules.warehouse.labels.template import FORMATS, check_template, intake_content, lot_content
from app.modules.warehouse.labels_application import SAMPLE, _builtin_render, print_label, sample_content, tspl_job, with_form
from tests.warehouse.grn_raster_decoder import decode_code128, decode_qr
from tests.warehouse.test_receipts import NOW, _accept, _receipt, stand  # noqa: F401


@pytest.mark.parametrize("category", GRN_DESIGN_REVISIONS)
@pytest.mark.parametrize("label_format", FORMATS)
@pytest.mark.parametrize("dpi", (203, 300))
@pytest.mark.parametrize("kind", ("lot", "intake"))
def test_seven_designs_render_and_both_raster_codes_decode(category, label_format, dpi, kind):
    width, height = FORMATS[label_format]
    settings = PrintSettings(width_mm=width, height_mm=height, dpi=dpi)
    template = check_template(grn_template(category, kind, label_format), kind, label_format)
    content = with_form(sample_content(kind, category), None)
    layout = render(template, content, settings)
    assert not layout.skipped and not layout.overflow
    assert layout.image.mode == "1"
    assert content.code in layout.texts
    assert "05364575" in " ".join(layout.texts)
    assert "22.11.2027" in " ".join(layout.texts)
    assert content.value("quantity") in " ".join(layout.texts)
    for element in template.elements:
        if element.kind not in ("qr", "code128"):
            continue
        scale = dpi / 25.4
        crop = layout.image.convert("L").crop(tuple(js_round(value * scale) for value in
            (element.x_mm, element.y_mm, element.x_mm + element.w_mm, element.y_mm + element.h_mm)))
        decoded = decode_qr(crop, layout.qr_modules, layout.qr_module_dots) if element.kind == "qr" else decode_code128(crop)
        assert decoded == content.code


@pytest.mark.parametrize("category", GRN_DESIGN_REVISIONS)
def test_package_suffix_roundtrips_without_normalizing_grn(category):
    content = sample_content("lot", category)
    content = replace(content, code=content.code + "-02", values=dict(content.values, grn=content.code + "-02"))
    template = grn_template(category, "lot", "100x50")
    settings = PrintSettings(width_mm=100, height_mm=50)
    layout = render(template, content, settings)
    for e in template.elements:
        if e.kind not in ("qr", "code128"):
            continue
        crop = layout.image.convert("L").crop(tuple(js_round(v * 300 / 25.4) for v in
            (e.x_mm, e.y_mm, e.x_mm + e.w_mm, e.y_mm + e.h_mm)))
        assert (decode_qr(crop, layout.qr_modules, layout.qr_module_dots) if e.kind == "qr" else decode_code128(crop)) == content.code


@pytest.mark.parametrize("state,expected", [(None, "ВК: неизвестно"), ("IQH", "КАРАНТИН"), ("QTN", "КАРАНТИН"),
    ("REJECTED", "НЕ ГОДЕН"), ("RELEASED", "ГОДЕН ✓"), ("NOT_REQUIRED", "ВК не требуется")])
def test_expiry_and_quality_are_stored_facts_not_guesses(state, expected):
    content = lot_content(replace(SAMPLE, category="PPM", quality_state=state, expiry_date=None))
    assert content.value("expiry") == "Годен до: не ограничен"  # no shelf life: not a missing fact
    assert lot_content(replace(SAMPLE, category="PPM", quality_state=state, expiry_date=None, expiry_required=True)
                       ).value("expiry") == "Годен до: неизвестно"
    assert content.value("quality") == expected
    content = lot_content(replace(SAMPLE, category="PPM", expiry_date=date(2027, 11, 22)))
    assert content.value("expiry") == "Годен до: 22.11.2027"


def test_only_a_code_is_required_and_overlong_data_or_overlap_still_fail_actionably():
    content = sample_content("lot", "PPM")
    template = grn_template("PPM", "lot", "100x50")
    settings = PrintSettings(width_mm=100, height_mm=50)
    no_code = template.model_copy(update={"elements": [e for e in template.elements if e.kind not in ("qr", "code128")]})
    with pytest.raises(ValueError, match="хотя бы один код"):
        render(no_code, content, settings)
    # One code is enough; no expiry/quality/passport fields are mandatory.
    qr_only = template.model_copy(update={"elements": [e for e in template.elements if e.kind != "code128" and e.field not in ("expiry", "quality", "quantity")]})
    assert render(qr_only, content, settings).qr_modules
    with pytest.raises(ValueError, match="100×50"):
        render(template, replace(content, values=dict(content.values, name="Длинное русское наименование " * 30)), settings)
    with pytest.raises(ValueError, match="перекрывает"):
        render(template.model_copy(update={"elements": [e.model_copy(update={"y_mm": 5}) if e.kind == "code128" else e
                                                         for e in template.elements]}), content, settings)


def _code_template(*codes):
    from app.modules.warehouse.labels.template import LabelTemplate
    elements = [{"id": "name", "kind": "field", "field": "name", "x_mm": 1, "y_mm": 14, "w_mm": 56, "h_mm": 4, "font_mm": 1.6}]
    if "qr" in codes:
        elements.append({"id": "qr", "kind": "qr", "x_mm": 1, "y_mm": 1, "w_mm": 12, "h_mm": 12})
    if "bar" in codes:  # 5 mm wide: far too narrow for a ГРН
        elements.append({"id": "code128", "kind": "code128", "x_mm": 20, "y_mm": 1, "w_mm": 5, "h_mm": 5})
    return LabelTemplate.model_validate({"elements": elements}).model_dump(mode="json")


def test_designer_saves_and_prints_a_qr_only_category_template(stand):
    client, sessions = stand
    url = "/api/stock/labels/templates/lot/58x30"
    saved = client.put(url, params=scope(), json={"template": _code_template("qr"), "version": None})
    assert saved.status_code == 200, saved.text
    assert "warnings" not in saved.json()
    assert client.post(url + "/preview", params=scope(), json={"template": _code_template("qr")}).status_code == 200


def test_unfitting_code128_saves_with_a_warning_and_prints_without_the_bar(stand):
    client, _ = stand
    url = "/api/stock/labels/templates/lot/58x30"
    body = {"template": _code_template("qr", "bar"), "version": None}
    saved = client.put(url, params=scope(), json=body)
    assert saved.status_code == 200, saved.text
    assert "штрихкод" in saved.json()["warnings"][0].lower() or "Штрихкод" in saved.json()["warnings"][0]
    layout = render(parse_saved(body["template"]), sample_content("lot", "PPM"), PrintSettings(width_mm=58, height_mm=30))
    assert layout.qr_modules and layout.bar_module_dots is None and layout.skipped == ("code128",)


def test_category_template_without_any_fitting_code_is_refused(stand):
    client, _ = stand
    url = "/api/stock/labels/templates/lot/58x30"
    none = client.put(url, params=scope(), json={"template": _code_template(), "version": None})
    assert none.status_code == 422 and "хотя бы один код" in none.text
    bar_only = client.put(url, params=scope(), json={"template": _code_template("bar"), "version": None})
    assert bar_only.status_code == 422 and "не помещается по ширине" in bar_only.text


def parse_saved(raw):
    from app.modules.warehouse.labels.template import LabelTemplate
    return LabelTemplate.model_validate(raw)


def scope(category="PPM", printer="TSC", **extra):
    return {"category": category, "printer_name": printer, **extra}


def test_per_printer_edit_preview_reset_and_version_conflicts(stand):
    client, _ = stand
    url = "/api/stock/labels/templates/lot/100x50"
    templates = client.get("/api/stock/labels/grn-templates", params={"printer_name": "TSC"}).json()
    assert len(templates["categories"]) == 7
    original = client.get("/api/stock/labels/templates/lot", params=scope()).json()["formats"]["100x50"]
    assert original["is_default"] and original["form"] is None
    form = {"form_id": "05.11", "form_revision": "3", "form_effective_date": "2026-11-22"}
    body = {"template": original["template"], "version": None, "form": form}
    saved = client.put(url, params=scope(), json=body)
    assert saved.status_code == 200, saved.text
    assert saved.json()["version"] == 1 and saved.json()["form"] == form
    assert client.put(url, params=scope(), json=body).status_code == 409
    other = client.get("/api/stock/labels/templates/lot", params=scope(printer="TSC-2")).json()["formats"]["100x50"]
    assert other["is_default"] and other["form"] is None and other["version"] == 1
    png = client.post(url + "/preview", params=scope(), json=body)
    assert png.status_code == 200 and png.headers["content-type"] == "image/png", png.text
    assert client.delete(url, params=scope(version=0)).status_code == 409
    reset = client.delete(url, params=scope(version=1))
    assert reset.status_code == 200 and reset.json()["is_default"] and reset.json()["version"] == 2
    assert client.put(url, params=scope(), json={**body, "version": 1}).status_code == 409
    assert client.put(url, params=scope(), json={**body, "version": 2}).status_code == 200
    # The R&D ampersand is an ordinary query value, never a separator or a renamed prefix.
    assert client.get("/api/stock/labels/templates/lot", params=scope("R&D")).status_code == 200
    assert client.get("/api/stock/labels/templates/instrument", params=scope()).status_code == 422


def test_category_test_job_is_pinned_and_snapshotted(stand):
    client, sessions = stand
    result = client.post("/api/stock/labels/templates/lot/100x50/test", params=scope("R&D"))
    assert result.status_code == 200, result.text
    with sessions() as session:
        job = session.get(LabelJobRow, UUID(result.json()["job_id"]))
        assert job.grn_category == "R&D" and job.target_printer == "TSC"
        assert job.template_version == "builtin:legacy-1"
        assert job.grn_provenance["code"] == "R&D.26.000002"
    factory = app.state.warehouse_uow_factory
    assert claim(factory(), printer="OTHER", host="pc", now=NOW) is None
    assert claim(factory(), printer="TSC", host="pc", now=NOW) is not None


def test_receipt_auto_print_and_reprint_snapshot_current_quality(stand):
    client, sessions = stand
    receipt = _receipt(client)
    response = _accept(client, receipt["id"], expiry_date="2027-11-22", series="05364575")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["label_job_id"], body
    with sessions() as session:
        job = session.get(LabelJobRow, UUID(body["label_job_id"]))
        assert job.grn_id and job.grn_category == "PPM"
        assert job.grn_provenance["quality_state"] == "RELEASED"
        assert job.grn_provenance["expiry_date"] == "2027-11-22"
        assert job.grn_provenance["source_kind"] == "warehouse_receipt"
        assert job.grn_provenance["values"]["received"] == "поступило 23.10.2026"
        original_bytes = bytes(job.tspl)
    with sessions.begin() as session:
        # Simulate a subsequent recorded QC decision; old bytes must remain a RELEASED snapshot.
        session.execute(update(StockLotRow).where(StockLotRow.id == UUID(body["lot"]["id"]))
                        .values(quality_state="QTN", quality_basis="Повторный контроль"))
    printed = client.post(f"/api/stock/batches/{body['lot']['id']}/label")
    assert printed.status_code == 200, printed.text
    with sessions() as session:
        assert len(list(session.scalars(select(LabelJobRow)))) == 2
        assert bytes(session.get(LabelJobRow, UUID(body["label_job_id"])).tspl) == original_bytes
        reprint = session.get(LabelJobRow, UUID(printed.json()["job_id"]))
        assert reprint.grn_provenance["quality_state"] == "QTN"
        assert reprint.grn_provenance["quality_basis"] == "Повторный контроль"


def test_form_is_separate_from_template_and_copied_to_job(stand):
    client, sessions = stand
    params = scope("PPM", printer=" TSC ")
    url = "/api/stock/labels/templates/lot/100x50"
    template = client.get(url, params=params).json()["template"]
    form = {"form_id": "05.11", "form_revision": "3", "form_effective_date": "2026-11-22"}
    saved = client.put(url, params=params, json={"template": template, "form": form, "version": None})
    assert saved.status_code == 200, saved.text
    printed = client.post(url + "/test", params=params)
    assert printed.status_code == 200, printed.text
    with sessions() as session:
        job = session.get(LabelJobRow, UUID(printed.json()["job_id"]))
        assert job.target_printer == "TSC"
        assert (job.form_id, job.form_revision, job.form_effective_date) == ("05.11", "3", date(2026, 11, 22))
        assert job.template_version == "db:1"
        assert job.grn_provenance["values"]["form_footer"] == "Форма 05.11 Rev.3 22.11.2026"
        assert job.grn_provenance["template"] == template
    assert client.put(url, params=params, json={"template": template, "version": 1, "form": {"form_id": "05.11"}}).status_code == 422


def test_invalid_category_template_never_silently_falls_back(stand):
    client, sessions = stand
    url = "/api/stock/labels/templates/lot/100x50"
    template = client.get(url, params=scope()).json()["template"]
    assert client.put(url, params=scope(), json={"template": template, "version": None}).status_code == 200
    with sessions.begin() as session:
        session.execute(update(LabelTemplateRow).where(LabelTemplateRow.category == "PPM")
                        .values(template={"profiles": {"TSC": {"template": {}, "form": None}}}))
    assert client.get(url, params=scope()).status_code == 422
    assert client.get("/api/stock/labels/grn-templates", params={"printer_name": "TSC"}).status_code == 422
    assert client.post(url + "/test", params=scope()).status_code == 422
    assert client.delete(url, params=scope(version=1)).status_code == 200


def test_instrument_passport_url_is_not_written_into_grn_number(stand):
    _, sessions = stand
    content = replace(sample_content("instrument"), code="https://erp.example.test/instruments/passport/034")
    result = print_label(app.state.warehouse_uow_factory(), content, PrintSettings(width_mm=100, height_mm=50),
                         1, NOW, kind="instrument", lot_id=None, created_by="ОТК")
    with sessions() as session:
        job = session.get(LabelJobRow, UUID(result.job_id))
        assert job.grn_number is None and job.grn_id is None
        assert job.grn_provenance["code"] == content.code


def test_legacy_custom_templates_are_isolated_from_categories(stand):
    client, sessions = stand
    legacy = default_template("lot", "58x40", "qr").model_dump(mode="json")
    saved = client.put("/api/stock/labels/templates/lot/58x40", json={"template": legacy, "version": None})
    assert saved.status_code == 200
    assert client.get("/api/stock/labels/templates/lot", params=scope()).json()["formats"]["58x40"]["is_default"]
    with sessions() as session:
        row = session.scalar(select(LabelTemplateRow).where(LabelTemplateRow.category == ""))
        # Stored without the designer's `hidden` key: the release before 08.12.2026 reads it too.
        assert row.template == {"elements": [{key: value for key, value in element.items() if key != "hidden"}
                                             for element in legacy["elements"]]}
    assert not lot_content(GrnLabelData("OLD.26.0000001", "", "", "1", "шт", "", None)).category


@pytest.mark.parametrize("category", GRN_DESIGN_REVISIONS)
@pytest.mark.parametrize("kind", ("lot", "intake"))
def test_builtin_label_of_every_category_is_the_stamp_layout_with_the_full_grn_code(category, kind):
    settings = PrintSettings(width_mm=58, height_mm=30)
    content = sample_content(kind, category)
    layout, template = _builtin_render(content, settings)
    text = " ".join(layout.texts)
    assert content.code in layout.texts and content.value("name") in text
    assert "Годен до" not in text and not layout.skipped and not layout.overflow
    assert any(element.kind == "stamp" for element in template.elements)
    # The sample lot is in quarantine: the word instead of the stamp; an accepted act always has the ОТК stamp.
    assert ("КАРАНТИН" in layout.texts) == (kind == "lot") and ("ОТК" in layout.texts) == (kind == "intake")
    assert layout.bar_module_dots is None and layout.qr_modules  # QR only: no Code128 bar
    header = tspl_job(layout, settings, 1)[:60].decode("ascii", "ignore")
    assert header.startswith("SIZE 58 mm,30 mm") and "GAP 2 mm,0 mm" in header
    assert (layout.width, layout.height) == (685, 354)  # 58 x 30 mm at 300 dpi
    if kind == "lot":
        # No place or warehouse on 58 × 30 (owner 04.12.2026): the label stays true when the box moves.
        assert "шт" not in text and content.value("place_warehouse").split(" · ")[0] not in text


@pytest.mark.parametrize("state, stamp", [("RELEASED", ("ВК", "ГОДЕН")), ("IQH", ("КАРАНТИН",)), ("QTN", ("КАРАНТИН",)),
                                          ("PNC", ("НЕ", "ГОДЕН")), ("REJECTED", ("НЕ", "ГОДЕН")),
                                          ("NOT_REQUIRED", ()), (None, ())])
def test_ppm_lot_on_58x30_shows_captioned_rows_and_the_stamp_by_its_quality_state(state, stamp):
    content = lot_content(replace(SAMPLE, category="PPM", grn="PPM.26.000042", grn_number="PPM.26.000042",
                                  item_name="N-male RG-402", place="19F7C", warehouse="ЦАР", quality_state=state))
    layout, _ = _builtin_render(content, PrintSettings(width_mm=58, height_mm=30))
    text = " ".join(layout.texts)
    assert "PPM.26.000042" in layout.texts and "N-male RG-402" in text
    assert ("Производитель", "JST", "Поступило", "25.09.2026", "Партия", "12/2026") == layout.texts[6:12]
    assert not any(word in text for word in ("шт", "19F7C", "ЦАР", "Годен до", "для "))
    assert layout.texts[12:] == (("FRAXIS · ВХОДНОЙ КОНТРОЛЬ",) if stamp[:1] == ("ВК",) else ()) + stamp


def test_designer_default_of_a_category_is_the_printing_layout_and_saving_it_changes_nothing(stand):
    client, sessions = stand
    url = "/api/stock/labels/templates/lot/58x30"
    original = client.get("/api/stock/labels/templates/lot", params=scope()).json()["formats"]["58x30"]
    assert original["is_default"] and original["design_revision"] == "builtin:stamps-1"
    assert original["template"] == default_template("lot", "58x30", "qr").model_dump(mode="json")
    saved = client.put(url, params=scope(), json={"template": original["template"], "version": None})
    assert saved.status_code == 200, saved.text
    settings = PrintSettings(width_mm=58, height_mm=30)
    content = sample_content("lot", "PPM")
    with sessions() as session:
        from app.modules.warehouse.labels_application import layout_in
        assert layout_in(session, content, settings.model_copy(update={"printer_name": "TSC"})).image.tobytes() ==             _builtin_render(content, settings)[0].image.tobytes()


@pytest.mark.parametrize("label_format", FORMATS)
@pytest.mark.parametrize("category", ("", "PPM", "CSM", "FRX"))
def test_lot_labels_print_no_quantity_and_the_finished_goods_label_shows_project_kb_and_count(category, label_format):
    from app.modules.warehouse.labels_application import render_builtin
    width, height = FORMATS[label_format]
    settings = PrintSettings(width_mm=width, height_mm=height)
    data = replace(SAMPLE, category=category, quantity="338", unit="шт", sku="533К.12 КБ2")
    lot = lot_content(data)
    text = " ".join(render_builtin(lot, settings).texts)
    assert "шт" not in text and "338" not in text, text
    # An old saved template that still asks for the quantity or «артикул и количество» prints no number.
    assert lot.value("quantity") == "" and "338" not in lot.value("article_quantity")
    # Finished goods (the intake label): project + КБ and the fixed accepted count are both printed.
    act = " ".join(render_builtin(intake_content(data, "533К.12", "КБ2"), settings).texts)
    assert "533К.12 КБ2" in act and "338 шт" in act


def test_customer_material_names_its_order_after_the_place():
    from app.modules.warehouse.labels_application import render_builtin
    data = replace(SAMPLE, category="CSM", place="3A1A", warehouse="ЦАР", manufacturer="",
                   context={"customer_order": "663К.2"}, owner="ООО НПК РТС")
    texts = render_builtin(lot_content(data), PrintSettings(width_mm=58, height_mm=40)).texts
    assert any("3A1A" in line and "для 663К.2" in line for line in texts), texts
    assert data.item_name in texts
    # 58 × 30 (owner 04.12.2026): the owner where a lot has its maker, the order where it has its batch, no «для».
    texts = render_builtin(lot_content(data), PrintSettings(width_mm=58, height_mm=30)).texts
    assert texts[6:12] == ("Владелец", "ООО НПК РТС", "Поступило", "25.09.2026", "Заказ", "663К.2"), texts
    assert data.item_name in texts and not any("для" in line or "3A1A" in line for line in texts)


@pytest.mark.parametrize("category, state, show, text", [
    ("FRX", "NOT_REQUIRED", True, "ОТК"), ("R&D", None, True, "ОТК"), ("FRX", "RELEASED", True, "ОТК"),
    ("FRX", "QTN", False, "ОТК"), ("PPM", "RELEASED", True, "ВК"), ("PPM", "NOT_REQUIRED", False, "ВК")])
def test_own_production_lots_carry_the_otk_stamp_not_the_incoming_one(category, state, show, text):
    # Owner 04.12.2026: «почему на готовой продукции ВК если там ОТК».
    from app.modules.warehouse.labels.template import lot_content
    stamp = next(e for e in default_template("lot", "58x30", "qr", category).elements if e.kind == "stamp")
    assert stamp.text == text
    data = GrnLabelData(grn=f"{category}.26.000012", sku="", item_name="Жгут", quantity="1", unit="шт",
                        manufacturer_batch="", received_on=date(2026, 12, 4), category=category, quality_state=state)
    assert lot_content(data).stamp.show is show


@pytest.mark.parametrize("state, stamp, quality", [("NOT_REQUIRED", ("БЕЗ", "ВК"), "БЕЗ ВК · старый остаток"),
                                                   (None, ("БЕЗ", "ВК"), "БЕЗ ВК · старый остаток"),
                                                   ("QTN", ("КАРАНТИН",), "КАРАНТИН")])
def test_an_old_balance_never_looks_inspected_on_its_label(state, stamp, quality):
    """OLD (0266): no «ВК · ГОДЕН» stamp and no «ВК не требуется» — the label says the lot was never inspected."""
    content = lot_content(replace(SAMPLE, category="OLD", grn="OLD.26.0000042", grn_number="OLD.26.0000042",
                                  item_name="N-male RG-402", quality_state=state))
    assert content.value("quality") == quality
    assert quality in content.value("receipt_quality")
    layout, _ = _builtin_render(content, PrintSettings(width_mm=58, height_mm=30))
    assert "OLD.26.0000042" in layout.texts
    assert "FRAXIS · ВХОДНОЙ КОНТРОЛЬ" not in layout.texts and "ГОДЕН" not in layout.texts
    assert layout.texts[12:] == stamp
