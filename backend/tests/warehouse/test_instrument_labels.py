"""Instrument content, raster output, designer templates and the new queue kind."""

import io
from datetime import date, datetime

import pytest
from PIL import Image
from sqlalchemy import select

from app.main import app
from app.modules.warehouse.label_jobs import LabelJobRow, add_job
from app.modules.warehouse.labels.defaults import default_template
from app.modules.warehouse.labels.render import render
from app.modules.warehouse.labels.settings import PrintSettings
from app.modules.warehouse.labels.template import FORMATS, check_template, instrument_content
from app.modules.warehouse.labels_application import layout_in, sample_content, tspl_job
from app.shared.clock import SHOP_TZ
from tests.warehouse.test_api import warehouse_api  # noqa: F401


def content(**values):
    return instrument_content("СИ.034", "SMA розетка – SMA розетка", **values)


def test_serials_and_verification_have_domain_display_rules():
    data = content(serial_number="ADP-ss-26-034", in_house_serial=True, verification_due=date(2027, 11, 17), model="S-322")
    assert data.code == "СИ.034"
    assert data.value("inventory_number") == "СИ.034"
    assert data.value("name") == "SMA розетка – SMA розетка"
    assert data.value("model") == "S-322"
    assert data.value("serial_number") == "№ ADP-ss-26-034"
    assert data.value("verification_due") == "Поверка до 17.11.2027"
    assert content(serial_number="N8B139").value("serial_number") == "Зав. № N8B139"
    assert content().value("serial_number") == ""
    assert content().value("verification_due") == ""
    assert content(accessory=True, verification_due=date(2027, 11, 17)).value("verification_due") == ""


@pytest.mark.parametrize("label_format", FORMATS)
@pytest.mark.parametrize("dpi", [203, 300])
@pytest.mark.parametrize("code_type", ["qr", "both", "code128"])
def test_default_templates_always_render_cyrillic_inventory_qr_without_overflow(label_format, dpi, code_type):
    width, height = FORMATS[label_format]
    settings = PrintSettings(width_mm=width, height_mm=height, dpi=dpi, code_type=code_type)
    template = check_template(default_template("instrument", label_format, code_type), "instrument", label_format)
    layout = render(template, sample_content("instrument"), settings)
    assert "ВО.000" in layout.texts
    assert ("Заводской № S-322.1" if width >= 90 else "Зав. № S-322.1") in layout.texts
    assert "Поверка до 17.11.2027" in layout.texts
    assert layout.qr_modules and layout.qr_module_dots >= 2
    assert not layout.overflow and not layout.skipped
    assert layout.bar_module_dots is None
    # Hairline rules lie in the empty space between grid rows; every other box stands alone.
    boxes = [(e.x_mm, e.y_mm, e.x_mm + e.w_mm, e.y_mm + e.h_mm) for e in template.elements if e.kind != "line"]
    for index, a in enumerate(boxes):
        for b in boxes[index + 1:]:
            assert a[2] <= b[0] + 1e-9 or b[2] <= a[0] + 1e-9 or a[3] <= b[1] + 1e-9 or b[3] <= a[1] + 1e-9
    job = tspl_job(layout, settings, 1)
    assert job.startswith(f"SIZE {width:g} mm,{height:g} mm\r\n".encode())
    assert b"BITMAP " in job and job.endswith(b"PRINT 1,1\r\n")
    assert layout.image.getbbox() and layout.image.mode == "1"


def test_long_names_are_ellipsized_inside_their_boxes():
    settings = PrintSettings(width_mm=58, height_mm=30)
    data = instrument_content("СИ.034", "Очень длинное наименование разъёма " * 20,
                              serial_number="Очень-длинный-заводской-номер-" * 20)
    layout = render(default_template("instrument", "58x30", "qr"), data, settings)
    assert any(text.endswith("…") for text in layout.texts)
    assert layout.qr_modules
    assert not layout.overflow


SI009 = dict(serial_number="N8B140", model="ADP1A-35F-35F", accessory=True, manufacturer="Планар",
             type_line="Переход коаксиальный", model_line="ADP1A-35F-35F",
             connector_line="3.5mm розетка – 3.5mm розетка", measured_on=date(2026, 11, 16),
             next_control=date(2027, 11, 16),
             bands=(("1", "1,05", "0,05"), ("3", "1,05", "0,05"), ("6", "1,10", "0,10"), ("12", "1,10", "0,10"),
                    ("18", "1,15", "0,15")))


def _label(dpi=300, **values):
    data = instrument_content("СИ.009", "Переход коаксиальный ADP1A-35F-35F", **(SI009 | values))
    template = default_template("instrument", "58x30", "qr")
    return template, render(template, data, PrintSettings(width_mm=58, height_mm=30, dpi=dpi))


def _box(element, dpi=300):
    scale = dpi / 25.4
    return [round(v * scale) for v in (element.x_mm, element.y_mm, element.x_mm + element.w_mm, element.y_mm + element.h_mm)]


@pytest.mark.parametrize("dpi", [203, 300])
def test_58x30_label_is_pure_black_and_white_with_solid_type(dpi):
    template, layout = _label(dpi)
    assert layout.image.mode == "1"
    assert set(layout.image.convert("L").getdata()) <= {0, 255}  # no grey: a dot prints or not
    assert not layout.overflow
    texts = [e for e in template.elements if e.kind in ("field", "text")]
    # Thermal print (owner 18.11): one SemiBold sans face, no thin monospace; capitals ≥ 1.5 mm since the 04.12.2026
    # stamp design keeps every data line of the label (1.6 before it).
    assert all(e.bold and not e.mono and e.font_mm >= 1.5 for e in texts)
    # Strokes: almost no black run is a single dot wide. Left out: the stamp (its sub-millimetre ring text is drawn on
    # its own) and, at 203 dpi, the kind and model beside the stamp — shrunk to keep the model whole, its strokes are
    # a dot at 203 dpi (the shop's TSC MB341 prints 300).
    image = layout.image.convert("L")
    for element in template.elements:
        if element.kind == "stamp" or (dpi == 203 and element.id == "type_model_line"):
            image.paste(255, tuple(_box(element, dpi)))
    runs, single = 0, 0
    for y in range(image.height):
        row, length = [image.getpixel((x, y)) for x in range(image.width)] + [255], 0
        for value in row:
            if value == 0:
                length += 1
            elif length:
                runs, single, length = runs + 1, single + (length == 1), 0
    assert single / runs < 0.03


def test_58x30_band_grid_columns_line_up_under_the_frequencies():
    template, layout = _label()
    by_id = {e.id: e for e in template.elements}
    for n in range(1, 6):
        band, vswr, loss = by_id[f"table_band_{n}"], by_id[f"table_vswr_{n}"], by_id[f"table_loss_{n}"]
        assert band.align == vswr.align == loss.align == "right"
        assert band.x_mm == vswr.x_mm == loss.x_mm and band.w_mm == vswr.w_mm == loss.w_mm
    # The printed numbers end on the same column of dots as the frequency above them.
    image = layout.image.convert("L")

    def ink_right(element):
        x0, y0, x1, y1 = _box(element)
        columns = [x for x in range(x0, x1) if any(image.getpixel((x, y)) == 0 for y in range(y0 + 4, y1 - 2))]
        return max(columns)

    for n in range(1, 6):
        edges = [ink_right(by_id[f"{prefix}_{n}"]) for prefix in ("table_band", "table_vswr", "table_loss")]
        assert max(edges) - min(edges) <= 2, (n, edges)
    for value in ("Частота до, ГГц", "КСВН ≤", "Потери, дБ ≤", "18", "1,15", "0,15",
                  "Контроль 16.11.2027"):
        assert value in layout.texts


def test_58x30_fewer_bands_pack_to_the_right_and_more_keep_the_full_range():
    four = instrument_content("СИ.034", "SMA", bands=(("1", "1,05", "0,05"), ("3", "1,10", "0,10"),
                                                      ("6", "1,15", "0,10"), ("12", "1,25", "0,50")))
    assert [four.value(f"table_band_{n}") for n in range(1, 6)] == ["", "1", "3", "6", "12"]
    seven = instrument_content("СИ.034", "SMA", bands=tuple((str(f), "1,05", "0,05") for f in (1, 3, 6, 12, 18, 26.5, 40)))
    assert [seven.value(f"table_band_{n}") for n in range(1, 6)] == ["1", "3", "6", "12", "40"]
    empty = instrument_content("СИ.034", "SMA", accessory=True)
    assert empty.value("table_band_head") == "" and empty.value("table_vswr_1") == ""
    assert empty.value("dates_line") == "Не измерен"


def test_58x30_maker_and_resource_rows_only_when_known_and_never_leave_a_hole():
    _template, layout = _label(manufacturer="")
    assert not any(text.startswith("Изготовитель") for text in layout.texts)
    data = instrument_content("СИ.034", "SMA", serial_number="S-322.1")
    assert [data.value(f"info_{n}") for n in (1, 2, 3)] == ["Зав. № S-322.1", "", ""]
    _template, layout = _label(mating_resource=3000, temp_min_c=-60, temp_max_c=85)
    assert "Изготовитель: Планар" in layout.texts and "Ресурс 3000 сочл. · −60…+85 °C" in layout.texts
    counted = instrument_content("СИ.009", "x", mating_resource=3000, mating_count=120, temp_min_c=-60, temp_max_c=85)
    assert counted.value("resource_line") == "Ресурс: осталось 2880 из 3000 · −60…+85 °C"
    assert instrument_content("СИ.009", "x").value("resource_line") == ""
    # All four known: the maker gives way, the verification stays.
    full = instrument_content("СИ.009", "x", "N8B140", date(2027, 11, 17), manufacturer="Планар", mating_resource=3000)
    assert [full.value(f"info_{n}") for n in (1, 2, 3)] == ["Зав. № N8B140", "Ресурс 3000 сочл.", "Поверка до 17.11.2027"]


def test_designer_supports_saved_instrument_template_and_queue_kind(warehouse_api):  # noqa: F811
    client, _lot = warehouse_api
    response = client.get("/api/stock/labels/templates/instrument")
    assert response.status_code == 200, response.text
    view = response.json()
    assert view["kind"] == "instrument" and "inventory_number" in [item["key"] for item in view["fields"]]
    template = view["formats"]["58x30"]["template"]
    response = client.put("/api/stock/labels/templates/instrument/58x30", json={"template": template, "version": None})
    assert response.status_code == 200, response.text
    png = client.post("/api/stock/labels/templates/instrument/58x30/preview",
                      json={"template": template})
    assert png.status_code == 200, png.text
    assert Image.open(io.BytesIO(png.content)).size == (685, 354)
    with app.state.warehouse_uow_factory() as uow:
        layout = layout_in(uow.session, content(), PrintSettings(width_mm=58, height_mm=30))
        job_id = add_job(uow.session, tspl=tspl_job(layout, PrintSettings(width_mm=58, height_mm=30), 1), copies=1,
                         kind="instrument", lot_id=None, created_by="ОТК", now=datetime(2026, 11, 17, tzinfo=SHOP_TZ))
        uow.commit()
    with app.state.warehouse_uow_factory() as uow:
        row = uow.session.scalar(select(LabelJobRow).where(LabelJobRow.id == job_id))
        assert row.kind == "instrument" and row.lot_id is None


@pytest.mark.parametrize("dpi", [203, 300])
@pytest.mark.parametrize("label_format", ["58x30", "58x40"])
@pytest.mark.parametrize("matings", [0, 87])
def test_control_by_date_and_matings_always_fits_the_label_of_a_long_adapter(label_format, dpi, matings):
    from app.modules.production.instrument_control import control_due
    control = control_due(date(2026, 12, 2), matings, date(2026, 12, 2))
    data = instrument_content("СИ.008", "Переход коаксиальный ADP1A-35F-35F", **{
        **SI009, "measured_on": date(2026, 12, 2), "next_control": control.due_on, "control_short": control.short,
        "control_line": control.label_line})
    width, height = FORMATS[label_format]
    layout = render(default_template("instrument", label_format, "qr"), data,
                    PrintSettings(width_mm=width, height_mm=height, dpi=dpi, code_type="qr"))
    line = f"Контроль: до 02.12.2027 или через {100 - matings} сочл."
    assert data.value("dates_line") == line
    assert line in layout.texts and not any(text.endswith("…") for text in layout.texts)
    assert not layout.overflow and not layout.skipped


@pytest.mark.parametrize("dpi", [203, 300])
@pytest.mark.parametrize("label_format", ["58x40"])
def test_verdict_is_white_on_black_in_the_header_and_an_unmeasured_card_prints_no_empty_rules(label_format, dpi):
    """Owner 04.12.2026: the verdict prints white on black at the right of the header, where the kind stood; the kind
    goes before the model and the maker keeps its line; without a measurement the grid's three rules are not printed
    and «Не измерен» is said once."""
    width, height = FORMATS[label_format]
    settings = PrintSettings(width_mm=width, height_mm=height, dpi=dpi, code_type="qr")
    template = default_template("instrument", label_format, "qr")
    badge = next(e for e in template.elements if e.id == "verdict_badge")
    assert badge.invert and badge.align == "right"
    measured = instrument_content("СИ.009", "Переход коаксиальный ADP1A-35F-35F", **{
        **SI009, "connector_line": "3,5 мм розетка – 3,5 мм розетка", "mating_resource": 3000, "temp_min_c": -60,
        "temp_max_c": 85, "verdict_line": "Годен до 6 ГГц", "control_short": "Контроль: до 04.12.2027 или на 100-м сочл."})
    assert [measured.value(f"info_{n}") for n in (1, 2, 3)] == [
        "Зав. № N8B140", "Изготовитель: Планар", "Ресурс 3000 сочл. · −60…+85 °C"]
    layout = render(template, measured, settings)
    assert measured.value("verdict_badge") == "ГОДЕН ДО 6 ГГц"   # capitals, the unit as written
    for text in ("ГОДЕН ДО 6 ГГц", "Переход коаксиальный ADP1A-35F-35F", "Изготовитель: Планар",
                 "Контроль: до 04.12.2027 или на 100-м сочл."):
        assert text in layout.texts
    assert not layout.overflow and not any(text.endswith("…") for text in layout.texts)
    # The longest badge fits the header too.
    overdue = instrument_content("СИ.009", "x", **{**SI009, "verdict_line": "Годен", "control_overdue": True})
    assert overdue.value("verdict_badge") == "КОНТРОЛЬ ПРОСРОЧЕН"
    # The bottom line says what the stale measurement found instead of repeating the box.
    assert overdue.value("dates_line") == "Замер 16.11.2026: годен до 18 ГГц"
    late = render(template, overdue, settings)
    assert "КОНТРОЛЬ ПРОСРОЧЕН" in late.texts and "Замер 16.11.2026: годен до 18 ГГц" in late.texts
    assert not late.overflow and not any(text.endswith("…") for text in late.texts)
    # White text inside the box: the badge's box holds black and white dots.
    image = layout.image.convert("L")
    x0, y0 = round(badge.x_mm * dpi / 25.4), round(badge.y_mm * dpi / 25.4)
    x1, y1 = round((badge.x_mm + badge.w_mm) * dpi / 25.4) - 1, round((badge.y_mm + badge.h_mm) * dpi / 25.4) - 1
    assert image.getpixel((x1 - 1, (y0 + y1) // 2)) == 0
    blank = instrument_content("СИ.012", "Переход коаксиальный S-322", serial_number="S-322.1", accessory=True,
                               type_line="Переход коаксиальный", model_line="S-322",
                               connector_line="SMA розетка – SMA розетка", mating_resource=500,
                               range_line="Не измерен", verdict_line="Не измерен")
    assert blank.value("verdict_badge") == "НЕ ИЗМЕРЕН" and blank.value("dates_line") == ""
    unmeasured = render(template, blank, settings)
    assert unmeasured.texts.count("НЕ ИЗМЕРЕН") == 1 and "Не измерен" not in unmeasured.texts and not unmeasured.overflow
    ruled = render(template, measured, settings).image.convert("L")
    bare = unmeasured.image.convert("L")
    rows = [round(e.y_mm * dpi / 25.4) for e in template.elements if e.id.startswith("rule_")]
    for y in rows:   # a rule's row is solid ink across the label when measured, blank without a measurement
        line = range(round(5 * dpi / 25.4), round((width - 5) * dpi / 25.4))
        assert min(ruled.getpixel((x, y + 1)) for x in line) == 0
        assert all(bare.getpixel((x, y + 1)) == 255 for x in line)


# The prod card ВО.004 (owner check 04.12.2026): measured good over the whole range.
VO004 = dict(serial_number="N8B140", model="РНДМ.468562.014", accessory=True, manufacturer="Планар",
             type_line="Переход коаксиальный", model_line="РНДМ.468562.014",
             connector_line="3,5 мм розетка – 3,5 мм розетка", mating_resource=3000, temp_min_c=-60, temp_max_c=85,
             bands=(("1", "1,05", "0,05"), ("3", "1,05", "0,10"), ("6", "1,05", "0,10"), ("12", "1,05", "0,15"),
                    ("18", "1,05", "0,20")),
             measured_on=date(2026, 12, 2), control_short="Контроль: до 02.12.2027 или на 100-м сочл.")


@pytest.mark.parametrize("dpi", [203, 300])
def test_58x30_prod_card_keeps_every_data_line_beside_the_stamp(dpi):
    data = instrument_content("ВО.004", "Переход коаксиальный РНДМ.468562.014", **VO004, verdict_line="Годен")
    template = default_template("instrument", "58x30", "qr")
    layout = render(template, data, PrintSettings(width_mm=58, height_mm=30, dpi=dpi))
    assert not layout.overflow and not any(text.endswith("…") for text in layout.texts)
    assert layout.texts[:9] == (
        "ВО.004", "FRAXIS · ТЕХНИЧЕСКИЙ КОНТРОЛЬ", "ОТК", "ГОДЕН", "Переход коаксиальный РНДМ.468562.014",
        "3,5 мм розетка – 3,5 мм розетка", "Зав. № N8B140", "Изготовитель: Планар", "Ресурс 3000 сочл. · −60…+85 °C")
    assert layout.texts[-1] == "Контроль: до 02.12.2027 или на 100-м сочл." and "0,20" in layout.texts
    # Everything prints inside the printer's 1 mm field, the stamp included.
    left, top, right, bottom = Image.eval(layout.image.convert("L"), lambda v: 255 - v).getbbox()
    margin = round(dpi / 25.4) - 1
    assert left >= margin and top >= margin and right <= layout.width - margin and bottom <= layout.height - margin
    stamp = next(e for e in template.elements if e.kind == "stamp")
    assert stamp.w_mm == stamp.h_mm == 10.2 and stamp.x_mm + stamp.w_mm <= 57 and stamp.y_mm >= 1


@pytest.mark.parametrize("verdict, overdue, stamp, word", [
    ("Годен", False, "ГОДЕН", ()),
    ("Годен до 6 ГГц", False, "ДО 6 ГГц", ()),
    ("Не годен", False, "", ("НЕ", "ГОДЕН")),
    ("Не измерен", False, "", ("НЕ", "ИЗМЕРЕН")),
    ("Не оценивается", False, "", ("НЕ", "ОЦЕНИВАЕТСЯ")),
    ("Годен", True, "", ("КОНТРОЛЬ", "ПРОСРОЧЕН")),
    ("", False, "", ()),
])
def test_58x30_stamp_follows_the_verdict_and_replaces_the_black_plate(verdict, overdue, stamp, word):
    """Owner 04.12.2026: «Годен» → the ОТК stamp «ГОДЕН», «Годен до 6 ГГц» → «ДО 6 ГГц»; any other verdict or an overdue
    control prints the verdict in a word in the stamp's place; no verdict — nothing; no white-on-black plate."""
    data = instrument_content("ВО.004", "Переход коаксиальный РНДМ.468562.014",
                              **{**VO004, "verdict_line": verdict, "control_overdue": overdue})
    assert data.value("verdict_stamp") == stamp
    assert data.stamp.show == bool(stamp) and data.stamp.word == " ".join(word)
    template = default_template("instrument", "58x30", "qr")
    assert not any(e.invert for e in template.elements) and "verdict_badge" not in {e.field for e in template.elements}
    for dpi in (203, 300):
        layout = render(template, data, PrintSettings(width_mm=58, height_mm=30, dpi=dpi))
        assert not layout.overflow
        drawn = ("FRAXIS · ТЕХНИЧЕСКИЙ КОНТРОЛЬ", "ОТК", stamp) if stamp else word
        start = layout.texts.index(drawn[0]) if drawn else 0
        assert layout.texts[start:start + len(drawn)] == drawn
        assert ("ОТК" in layout.texts) == bool(stamp)
