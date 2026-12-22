"""The labels of the VNA, the АКМ, the kits of measures and their tags (owner 22.12.2026). Every value is invented."""

import base64
import hashlib
import io
import json
import re
from dataclasses import replace
from datetime import date, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from PIL import Image
from sqlalchemy import select

from app.main import app
from app.modules.production.rf_infrastructure import RfDetailsRow, RfRepository
from app.modules.production.rf_interfaces import RfDetails, RfInterface
from app.modules.production.rf_kit_characterization import REQUIRED_PIECES
from app.modules.production.rf_kit_characterization_infrastructure import RfKitStandardRow
from app.modules.production.traceability import InstrumentCategory, InstrumentKind, InstrumentStatus, MeasurementInstrument
from app.modules.warehouse.infrastructure import SqlAlchemyLabelSettings, SqlAlchemyWarehouseUnitOfWork
from app.modules.warehouse.label_jobs import LabelJobRow
from app.modules.warehouse.label_templates import LabelTemplateRow
from app.modules.warehouse.labels.defaults import default_template
from app.modules.warehouse.labels.instrument_kinds import ACM, FORM_FORMATS, KIT, LID, VNA, LidRow, form_content, form_template
from app.modules.warehouse.labels.layout import SANS_SEMIBOLD, font, text_width
from app.modules.warehouse.labels.render import font_dots
from app.modules.warehouse.labels.settings import LABEL_SIZES, PrintSettings
from app.modules.warehouse.labels.template import FORMATS, format_key
from app.modules.warehouse.labels_application import render_builtin
from app.modules.warehouse.marking_render import presets
from app.workflows import instrument_label_kinds as kinds, instrument_labels
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_instrument_passport import measured_file
from tests.production.test_instruments_api import EVIDENCE, _as, create
from tests.workflows.test_instrument_labels import BASE, NOW, jobs_and_audit, setup

TODAY = date(2026, 12, 22)
LINK = "https://erp-server.example.test/p/" + "0" * 32 + "." + "A" * 32  # as long as a real passport link
TYPE = "Анализатор цепей векторный"


def port(series, male=False, top=None, ohms=50):
    return RfInterface(series, "вилка" if male else "розетка", "штырь" if male else "гнездо", ohms, top)


VNA_RF = RfDetails((port("N", top=18),) * 2, "vna", f_min_ghz=0.0001)
ACM_RF = RfDetails((port("3.5mm", top=20),) * 2, "auto_calibration", f_min_ghz=0.0001)
K6650 = RfDetails((port("3.5mm", True, 26.5), port("3.5mm", False, 26.5)), "solt_kit", f_min_ghz=0, kit_definition="6650F27-full")
SMA = RfDetails((port("SMA", True, 6), port("SMA", False, 6)), "load_kit", f_min_ghz=0, kit_definition="SMA-MF06-loads")
SMA_DONE = replace(SMA, role="solt_kit", kit_definition="SMA-MF06-characterized")
REGISTERED = tuple(kinds.Piece(*piece, f"903-{n}") for n, piece in enumerate(kinds.KITS["SMA-MF06-loads"].pieces, start=1))
PUBLISHED = kinds.KitPieces(1, date(2026, 12, 20), REGISTERED)


def item(number="ВО.901", name="Автоматический калибровочный модуль ACM2520-111 (АКМ)", **values):
    return MeasurementInstrument(**dict(dict(
        id=uuid4(), version=1, inventory_number=number, name=name, instrument_type="", verification_number=None, verified_at=None,
        verification_due=None, status=InstrumentStatus.ACTIVE, kind=InstrumentKind.ACCESSORY, serial_number="00000002"), **values))


def acm(until="29.10.2027", **values):
    return item(article="ACM2520-111", custom_fields={kinds.CHARACTERIZED_UNTIL: until} if until is not None else {}, **values)


def analyser(**values):
    return item("СИ.900", "Анализатор цепей векторный Planar S50180", **dict(dict(
        kind=InstrumentKind.MEASURING, article="S50180", serial_number="00000001", verification_number="С-АБВ/21-08-2026/000000001",
        verified_at=datetime(2026, 8, 21), verification_due=datetime(2027, 8, 20)), **values))


def kit(number="ВО.902", **values):
    return item(number, "Набор мер 6650F27", **values)


UNVERIFIED = dict(kind=InstrumentKind.MEASURING, status=InstrumentStatus.UNVERIFIED, verification_number=None, verified_at=None,
                  verification_due=None)
EXPIRED = dict(kind=InstrumentKind.MEASURING, verification_number="В-17", verified_at=datetime(2025, 12, 22),
               verification_due=datetime(2026, 12, 21))


# --- the state line -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("card,today,text,fit,note", [
    (analyser(), TODAY, "ПОВЕРЕН ДО 20.08.2027", True, "Поверен 21.08.2026 · запись ФИФ 000000001"),
    (analyser(), date(2027, 8, 20), "ПОВЕРЕН ДО 20.08.2027", True, "Поверен 21.08.2026 · запись ФИФ 000000001"),  # the last day
    (analyser(), date(2027, 8, 21), "ПОВЕРКА ИСТЕКЛА 20.08.2027", False, "Для приёмки не применять"),
    (analyser(verification_number="В-17"), TODAY, "ПОВЕРЕН ДО 20.08.2027", True, "Поверен 21.08.2026 · № В-17"),
    (analyser(verification_due=None), TODAY, "ПОВЕРКА НЕ УКАЗАНА", False, "Для приёмки не применять"),
    (analyser(**UNVERIFIED), TODAY, "ПОВЕРКА НЕ УКАЗАНА", False, "Для приёмки не применять"),
    (analyser(kind=InstrumentKind.ACCESSORY, verified_at=None, verification_due=None), TODAY, "ПОВЕРКА НЕ УКАЗАНА", False,
     "Для приёмки не применять"),
    (analyser(status=InstrumentStatus.INACTIVE), TODAY, "НЕ ДЛЯ ПРИЁМКИ", False, "Не используется"),
    (analyser(category=InstrumentCategory.TEST), TODAY, "АТТЕСТОВАН ДО 20.08.2027", True, "Аттестован 21.08.2026 · запись ФИФ 000000001"),
])
def test_vna_state(card, today, text, fit, note):
    assert kinds.vna_state(card, today) == kinds.State(text, fit, note)


@pytest.mark.parametrize("card,today,text,fit,note", [
    (acm(), TODAY, "ХАРАКТЕРИЗАЦИЯ ДО 29.10.2027", True, "Поверке не подлежит · средство калибровки СИ.900"),
    (acm(), date(2027, 10, 29), "ХАРАКТЕРИЗАЦИЯ ДО 29.10.2027", True, "Поверке не подлежит · средство калибровки СИ.900"),
    (acm(), date(2027, 10, 30), "ХАРАКТЕРИЗАЦИЯ ИСТЕКЛА 29.10.2027", False, "Поверке не подлежит · для калибровки не применять"),
    (acm(None), TODAY, "ХАРАКТЕРИЗАЦИЯ НЕ УКАЗАНА", False, "Поверке не подлежит · в карточке нет срока"),
    (acm("до осени"), TODAY, "ХАРАКТЕРИЗАЦИЯ НЕ УКАЗАНА", False, "Поверке не подлежит · срок в карточке — не дата"),
    (acm(status=InstrumentStatus.INACTIVE), TODAY, "НЕ ДЛЯ ПРИЁМКИ", False, "Поверке не подлежит · не используется"),
    # Carded as a measuring instrument with a verification: the label neither repeats it nor denies the card.
    (acm(kind=InstrumentKind.MEASURING, verification_number="В-17", verified_at=datetime(2026, 8, 21),
         verification_due=datetime(2027, 8, 20)), TODAY, "ХАРАКТЕРИЗАЦИЯ ДО 29.10.2027", True, "Средство калибровки СИ.900"),
    (acm(**UNVERIFIED), TODAY, "НЕ ДЛЯ ПРИЁМКИ", False, "Поверка не подтверждена"),
    # …and its verification has run out: the card forbids it, whatever the characterization says.
    (acm(**EXPIRED), TODAY, "ПОВЕРКА ИСТЕКЛА 21.12.2026", False, "Для приёмки не применять"),
    (acm(**{**EXPIRED, "verification_due": datetime(2026, 12, 22)}), TODAY, "ХАРАКТЕРИЗАЦИЯ ДО 29.10.2027", True, "Средство калибровки СИ.900"),
])
def test_acm_state(card, today, text, fit, note):
    assert kinds.acm_state(card, today, "СИ.900") == kinds.State(text, fit, note)


@pytest.mark.parametrize("card,rf,pieces,text,fit,note", [
    (kit(), K6650, kinds.KitPieces(), "МЕРЫ ДЛЯ ПРОВЕРКИ ВАЦ", True, "Поверке не подлежит · СТО ФРАК-002, разд. 14"),
    (kit(), SMA, kinds.KitPieces(), "НЕ ХАРАКТЕРИЗОВАН", False, "Поверке не подлежит · для приёмки не применять"),
    (kit(), SMA_DONE, PUBLISHED, "ХАРАКТЕРИЗОВАН 20.12.2026", True, "Поверке не подлежит · СТО ФРАК-002, п. 12.6"),
    (kit(custom_fields={kinds.CHARACTERIZED_UNTIL: "20.12.2027"}), SMA_DONE, PUBLISHED, "ХАРАКТЕРИЗОВАН ДО 20.12.2027", True,
     "Поверке не подлежит · СТО ФРАК-002, п. 12.6"),
    (kit(custom_fields={kinds.CHARACTERIZED_UNTIL: "21.12.2026"}), SMA_DONE, PUBLISHED, "ХАРАКТЕРИЗАЦИЯ ИСТЕКЛА 21.12.2026", False,
     "Поверке не подлежит · для приёмки не применять"),
    (kit(), RfDetails(role="solt_kit"), kinds.KitPieces(), "НЕ ДЛЯ ПРИЁМКИ", False, "Поверке не подлежит · нет данных о мерах"),
    (kit(status=InstrumentStatus.INACTIVE), RfDetails(role="solt_kit"), kinds.KitPieces(), "НЕ ДЛЯ ПРИЁМКИ", False,
     "Поверке не подлежит · нет данных о мерах"),
    (kit(status=InstrumentStatus.INACTIVE), K6650, kinds.KitPieces(), "НЕ ДЛЯ ПРИЁМКИ", False, "Поверке не подлежит · не используется"),
    (kit(**UNVERIFIED), K6650, kinds.KitPieces(), "НЕ ДЛЯ ПРИЁМКИ", False, "Поверка не подтверждена"),
    (kit(**EXPIRED), K6650, kinds.KitPieces(), "ПОВЕРКА ИСТЕКЛА 21.12.2026", False, "Для приёмки не применять"),
    (kit(**EXPIRED), SMA_DONE, PUBLISHED, "ПОВЕРКА ИСТЕКЛА 21.12.2026", False, "Для приёмки не применять"),
    # A term that is not a date may have passed: never the plain «ХАРАКТЕРИЗОВАН <дата>».
    *((kit(custom_fields={kinds.CHARACTERIZED_UNTIL: text}), rf, PUBLISHED, "ХАРАКТЕРИЗАЦИЯ НЕ УКАЗАНА", False,
       "Поверке не подлежит · срок в карточке — не дата") for text in ("01.12.2025 г.", "2027-12-20", "?") for rf in (SMA_DONE, K6650)),
    (kit(custom_fields={kinds.CHARACTERIZED_UNTIL: "  "}), SMA_DONE, PUBLISHED, "ХАРАКТЕРИЗОВАН 20.12.2026", True,
     "Поверке не подлежит · СТО ФРАК-002, п. 12.6"),
    (kit(custom_fields={kinds.CHARACTERIZED_UNTIL: "21.12.2026"}), K6650, kinds.KitPieces(), "ХАРАКТЕРИЗАЦИЯ ИСТЕКЛА 21.12.2026", False,
     "Поверке не подлежит · для приёмки не применять"),
])
def test_kit_state(card, rf, pieces, text, fit, note):
    assert kinds.kit_state(card, rf, pieces, TODAY) == kinds.State(text, fit, note)


@pytest.mark.parametrize("text,day", [
    ("29.10.2027", date(2027, 10, 29)), (" 29.10.2027 ", date(2027, 10, 29)), ("29.02.2028", date(2028, 2, 29)),
    ("29.02.2027", None), ("2027-10-29", None), ("29.10.27", None), ("9.10.2027", None), ("29/10/2027", None),
    ("до 29.10.2027", None), ("29.10.2027 г.", None), ("32.13.2027", None), ("00.00.0000", None), ("٢٩.10.2027", None), ("", None),
])
def test_the_characterization_day_is_read_only_as_a_whole_date(text, day):
    assert kinds.characterized_until(acm(text)) == day


def contents():
    vna = lambda card, today=TODAY: kinds.vna_content(card, VNA_RF, today, type_line=TYPE, code=LINK)  # noqa: E731
    module = lambda card, today=TODAY: kinds.acm_content(card, ACM_RF, today, vna_number="СИ.900", code=LINK)  # noqa: E731
    return {
        "vna": vna(analyser()), "vna-expired": vna(analyser(), date(2028, 1, 1)), "vna-no-date": vna(analyser(verification_due=None)),
        "vna-off": vna(analyser(status=InstrumentStatus.INACTIVE)), "vna-attested": vna(analyser(category=InstrumentCategory.TEST)),
        "acm": module(acm()), "acm-expired": module(acm(), date(2028, 1, 1)), "acm-no-date": module(acm(None)),
        "acm-unverified": module(acm(**UNVERIFIED)), "acm-expired-card": module(acm(**EXPIRED)),
        "kit-bad-term": kinds.kit_content(kit("ВО.903", custom_fields={kinds.CHARACTERIZED_UNTIL: "01.12.2025 г."}), SMA_DONE, PUBLISHED, TODAY, code=LINK),
        "kit-expired-card": kinds.kit_content(kit(**EXPIRED), K6650, kinds.KitPieces(), TODAY, code=LINK),
        "kit-6650": kinds.kit_content(kit(), K6650, kinds.KitPieces(), TODAY, code=LINK),
        "kit-sma": kinds.kit_content(kit("ВО.903"), SMA, kinds.KitPieces(), TODAY, code=LINK),
        "kit-sma-done": kinds.kit_content(kit("ВО.903", custom_fields={kinds.CHARACTERIZED_UNTIL: "20.12.2027"}), SMA_DONE, PUBLISHED, TODAY, code=LINK),
        "kit-sma-expired": kinds.kit_content(kit("ВО.903", custom_fields={kinds.CHARACTERIZED_UNTIL: "21.12.2026"}), SMA_DONE, PUBLISHED, TODAY, code=LINK),
        "kit-unknown": kinds.kit_content(kit(), RfDetails(role="solt_kit"), kinds.KitPieces(), TODAY, code=LINK),
        "lid-6650": kinds.lid_content(kit(), K6650, kinds.KitPieces(), TODAY),
        "lid-sma": kinds.lid_content(kit("ВО.903"), SMA_DONE, PUBLISHED, TODAY),
    }


@pytest.mark.parametrize("dpi", [203, 300])
@pytest.mark.parametrize("name", list(contents()))
def test_every_line_fits_whole_in_the_erp_font(name, dpi):
    content = contents()[name]
    width, height = FORMATS[FORM_FORMATS[content.kind]]
    assert (width, height) in LABEL_SIZES  # only the rolls the shop loads
    layout = render_builtin(content, PrintSettings(width_mm=width, height_mm=height, dpi=dpi))
    assert not layout.overflow
    printed = set(layout.texts)
    for key, value in content.values.items():
        if value and not key.startswith(("row_", "blank_")):
            assert " ".join(value.split()) in printed, key  # whole: neither cut with «…» nor broken
    if content.kind != LID:
        assert layout.qr_module_dots >= 2


@pytest.mark.parametrize("dpi", [203, 300])
@pytest.mark.parametrize("name", list(contents()))
def test_the_state_line_stays_big(name, dpi):
    """The longest state must not shrink into the small print: capitals of at least 1.8 mm, black on white or inverted."""
    content = contents()[name]
    element = next(e for e in form_template(content.kind).elements if e.field in ("state_fit", "state_unfit") and content.value(e.field))
    text, scale = content.value(element.field), dpi / 25.4
    room = element.w_mm * scale - (2 * 0.5 * scale + 2 if element.invert else 0)
    size = font_dots(1.8, scale)
    assert text_width(text, font(SANS_SEMIBOLD, size)) <= room, text
    assert element.invert == (element.field == "state_unfit")


@pytest.mark.parametrize("form", [VNA, ACM, KIT, LID])
def test_boxes_stand_apart_inside_the_label(form):
    width, height = FORMATS[FORM_FORMATS[form]]
    elements = [e for e in form_template(form).elements if e.kind != "line" and e.field != "state_unfit"]
    assert not any(e.kind == "stamp" for e in elements)
    for index, a in enumerate(elements):
        assert a.x_mm + a.w_mm <= width + 1e-6 and a.y_mm + a.h_mm <= height + 1e-6, a.id
        for b in elements[index + 1:]:
            apart = (a.x_mm + a.w_mm <= b.x_mm + 0.02 or b.x_mm + b.w_mm <= a.x_mm + 0.02
                     or a.y_mm + a.h_mm <= b.y_mm + 0.02 or b.y_mm + b.h_mm <= a.y_mm + 0.02)
            assert apart, (a.id, b.id)


def test_words_that_must_never_print():
    for name, content in contents().items():
        text = " ".join(value for value in content.values.values())
        assert "ГОДЕН" not in text and "ОТК" not in text, name
        assert not re.search(r"ПОВЕРЕН(?! ДО \d{2}\.\d{2}\.\d{4})", text), name
        if not name.startswith("vna"):
            assert "ПОВЕРЕН" not in text and "Поверен" not in text, name
        for wrong in ("Рабочая мера", "В составе", "Контрольная мера", "None"):
            assert wrong not in text, name


# --- kits: one list of measures for the count, the sheet and the tags -------------------------------------------------


def test_6650f27_sheet_and_tags_follow_the_card_composition():
    content = kinds.lid_content(kit(), K6650, kinds.KitPieces(), TODAY)
    assert [(content.value(f"measure_{n}"), content.value(f"connector_{n}"), content.value(f"number_{n}")) for n in range(1, 10)] == [
        ("Короткое замыкание (КЗ)", "розетка", ""), ("Короткое замыкание (КЗ)", "вилка", ""),
        ("Холостой ход (ХХ)", "розетка", ""), ("Холостой ход (ХХ)", "вилка", ""),
        ("Согласованная нагрузка (СН)", "розетка", ""), ("Согласованная нагрузка (СН)", "вилка", ""),
        ("Перемычка (Перем.)", "вилка – вилка", ""), ("Перемычка (Перем.)", "розетка – розетка", ""),
        ("Перемычка (Перем.)", "вилка – розетка", "")]
    assert content.value("band_1") == "до 26,5 ГГц"
    assert kinds.kit_content(kit(), K6650, kinds.KitPieces(), TODAY, code="").value("detail_2") == "9 мер · состав в крышке"
    assert kinds.tag_texts(kit(), K6650) == tuple(f"ВО.902\n{line}" for line in (
        "КЗ розетка", "КЗ вилка", "ХХ розетка", "ХХ вилка", "СН розетка", "СН вилка", "Перем. в–в", "Перем. р–р", "Перем. в–р"))


def test_registered_measures_give_the_count_the_numbers_and_the_first_line_of_the_tag():
    card = kit("ВО.903")
    assert kinds.tag_texts(card, SMA_DONE, PUBLISHED) == (
        "ВО.903-1\nКЗ розетка\n≤ 3 ГГц", "ВО.903-2\nКЗ вилка\n≤ 6 ГГц", "ВО.903-3\nХХ розетка\n≤ 3 ГГц", "ВО.903-4\nХХ вилка\n≤ 6 ГГц",
        "ВО.903-5\nСН розетка\n≤ 6 ГГц", "ВО.903-6\nСН вилка\n≤ 6 ГГц", "ВО.903-7\nПерем. в–в\n≤ 6 ГГц", "ВО.903-8\nПерем. р–р\n≤ 6 ГГц")
    assert kinds.lid_content(card, SMA_DONE, PUBLISHED, TODAY).value("number_5") == "903-5"
    three = kinds.KitPieces(registered=REGISTERED[:3])
    assert kinds.kit_content(card, SMA, three, TODAY, code="").value("detail_2") == "3 меры · состав в крышке"
    assert len(kinds.tag_texts(card, SMA, three)) == 3
    assert kinds.tag_texts(card, SMA)[0] == "ВО.903\nКЗ розетка\n≤ 3 ГГц"  # nothing registered: the kit's number
    own = kinds.KitPieces(registered=(replace(REGISTERED[0], mark="M-77"),))
    assert kinds.tag_texts(card, SMA, own)[0].startswith("M-77\n")


def test_a_kit_too_big_for_the_sheet_prints_no_sheet_instead_of_a_short_one():
    ten = kinds.KitPieces(registered=tuple(kinds.Piece("LOAD", "male", None, 6, f"903-{n}") for n in range(1, 11)))
    with pytest.raises(ValueError, match="В наборе 10 мер, а на лист 100 × 50 мм помещается 9"):
        kinds.lid_content(kit("ВО.903"), SMA, ten, TODAY)
    assert kinds.kit_content(kit("ВО.903"), SMA, ten, TODAY, code="").value("detail_2") == "10 мер"
    assert [row["form"] for row in kinds.forms_view(SMA, ten)] == ["card"] and len(kinds.tag_texts(kit("ВО.903"), SMA, ten)) == 10
    with pytest.raises(ValueError, match="помещается 9 мер, а в наборе 10"):
        form_content(LID, "ВО.903", "", fit_for_use=True, rows=(LidRow("", "", ""),) * 10)


def test_the_definition_names_the_measures_the_registry_demands():
    assert {piece[:3] for piece in kinds.KITS["SMA-MF06-loads"].pieces} == REQUIRED_PIECES


def test_tags_print_on_the_marking_roll_with_one_type_size():
    stock = next(geometry for inventory, name, geometry in presets() if (inventory, name) == ("ОБ.102", "10×60"))
    heights = set()
    for text in (*kinds.tag_texts(kit(), K6650), *kinds.tag_texts(kit("ВО.903"), SMA_DONE, PUBLISHED)):
        image = Image.open(io.BytesIO(kinds.tag_png(text)))
        assert image.size == (round(stock["width_mm"] * 300 / 25.4), round(stock["height_mm"] * 300 / 25.4))
        ink = image.convert("L").point(lambda value: 255 - value).getbbox()
        assert ink[3] <= round(14 * 300 / 25.4)  # the transparent tail stays empty
        heights.add(ink[2] - ink[0])
    assert kinds.TAG_GEOMETRY.min_font_mm == kinds.TAG_GEOMETRY.max_font_mm == 1.6
    with pytest.raises(ValueError, match="не помещается"):
        kinds.tag_png("ОЧЕНЬ-ДЛИННЫЙ-НОМЕР-МЕРЫ\nКЗ розетка")


def test_a_kit_without_a_composition_has_no_sheet_and_no_tags():
    unknown = RfDetails(role="solt_kit")
    assert [row["form"] for row in kinds.forms_view(unknown)] == ["card"]
    for call in (lambda: kinds.lid_content(kit(), unknown, kinds.KitPieces(), TODAY), lambda: kinds.tag_texts(kit(), unknown)):
        with pytest.raises(ValueError, match="Состав набора"):
            call()


# --- through the API --------------------------------------------------------------------------------------------------


def card(client, sessions, number, name, rf, **values):
    created = create(client, number, **{"name": name, "kind": "Принадлежность", "status": "Действует", **values})
    with sessions.begin() as session:
        RfRepository(session).save(UUID(created["id"]), rf)
    return created


def size_of(job):
    return job.tspl.split(b"\r\n", 1)[0].decode()


def test_each_kind_prints_in_its_own_size_and_others_in_the_settings_size(production_api):
    client, _ = production_api
    adapter, sessions = setup(client)
    kit_card = card(client, sessions, "ВО.902", "Набор мер 6650F27", K6650)
    module = card(client, sessions, "ВО.901", "Модуль ACM2520-111", ACM_RF)
    for target, body, size in ((adapter, {}, "SIZE 58 mm,30 mm"), (module, {}, "SIZE 58 mm,30 mm"), (kit_card, {}, "SIZE 58 mm,40 mm"),
                               (kit_card, {"form": "lid"}, "SIZE 100 mm,50 mm")):
        response = client.post(f"{BASE}/{target['id']}/label", json=body)
        assert response.status_code == 200, response.text
        with sessions() as session:
            assert size_of(session.get(LabelJobRow, UUID(response.json()["job_ids"][0]))) == size
    for form, size in (("card", (685, 472)), ("lid", (1181, 591))):
        preview = client.get(f"{BASE}/{kit_card['id']}/label.png?form={form}")
        assert Image.open(io.BytesIO(preview.content)).size == size
    assert client.get(f"{BASE}/{adapter['id']}/label.png?form=lid").status_code == 422
    assert client.post(f"{BASE}/{module['id']}/label", json={"form": "lid"}).status_code == 422
    assert client.post(f"{BASE}/{module['id']}/label", json={"form": "tag"}).status_code == 422


def test_the_lid_sheet_and_the_case_label_wait_side_by_side(production_api):
    client, _ = production_api
    _, sessions = setup(client)
    kit_card = card(client, sessions, "ВО.902", "Набор мер 6650F27", K6650)
    url = f"{BASE}/{kit_card['id']}/label"
    client.post(url, json={})
    client.post(url, json={"form": "lid"})
    with sessions.begin() as session:  # the card changes: only the outdated case label leaves with its new print
        from app.modules.production.infrastructure import ProductionInstrumentRow
        session.get(ProductionInstrumentRow, UUID(kit_card["id"])).serial_number = "00000009"
    client.post(url, json={})
    jobs, events = jobs_and_audit(sessions)
    assert sorted(size_of(job) for job in jobs) == ["SIZE 100 mm,50 mm", "SIZE 58 mm,40 mm"]
    assert sorted(event.details.get("form", "card") for event in events) == ["card", "card", "lid"]
    with sessions.begin() as session:
        instrument_labels.withdraw_instrument_labels_in(session, [UUID(kit_card["id"])], NOW + timedelta(seconds=1))
    assert jobs_and_audit(sessions)[0] == []  # a withdrawal takes both


def test_a_batch_of_different_sizes_is_refused_whole(production_api):
    client, _ = production_api
    adapter, sessions = setup(client)
    kit_card = card(client, sessions, "ВО.902", "Набор мер 6650F27", K6650)
    module = card(client, sessions, "ВО.901", "Модуль ACM2520-111", ACM_RF)
    refused = client.post(f"{BASE}/labels", json={"ids": [adapter["id"], kit_card["id"]]})
    assert refused.status_code == 422
    assert "рулон 58 × 30 мм. Не подходят к нему: ВО.902 — 58 × 40 мм." in refused.json()["detail"]
    assert jobs_and_audit(sessions) == ([], [])
    assert client.post(f"{BASE}/labels", json={"ids": [adapter["id"], module["id"]]}).status_code == 200  # both 58 × 30


def test_a_list_of_another_size_than_the_roll_is_refused_and_the_sizes_are_told_before(production_api):
    client, _ = production_api
    adapter, sessions = setup(client)
    kits = [card(client, sessions, f"ВО.90{n}", "Набор мер 6650F27", K6650) for n in (2, 3)]
    ids = [row["id"] for row in kits]
    sizes = client.get(f"{BASE}/label-sizes").json()
    assert sizes == {"roll": {"width_mm": 58, "height_mm": 30}, "shared": {"width_mm": 58, "height_mm": 30}, "own": {i: {"width_mm": 58, "height_mm": 40} for i in ids}}
    for saved in (False, True):  # settings nobody has saved work by their defaults: the same 58 × 30
        if saved:
            with sessions.begin() as session:
                SqlAlchemyLabelSettings(session).save(PrintSettings(width_mm=58, height_mm=30), NOW, "ОТК")
        for chosen in (ids, ids[:1]):
            refused = client.post(f"{BASE}/labels", json={"ids": chosen})
            assert refused.status_code == 422
            assert "Этикетки в списке — 58 × 40 мм, а в настройках печати рулон 58 × 30 мм" in refused.json()["detail"]
    assert jobs_and_audit(sessions) == ([], [])
    assert client.post(f"{BASE}/{ids[0]}/label", json={}).status_code == 200  # one card from its window: warned, not refused
    assert client.post(f"{BASE}/labels", json={"ids": [adapter["id"]]}).status_code == 200
    with sessions.begin() as session:
        SqlAlchemyLabelSettings(session).save(PrintSettings(width_mm=58, height_mm=40), NOW, "ОТК")
    assert client.get(f"{BASE}/label-sizes").json()["roll"] == {"width_mm": 58, "height_mm": 40}
    assert client.post(f"{BASE}/labels", json={"ids": ids}).status_code == 200
    _as({})
    assert client.get(f"{BASE}/label-sizes").status_code == 403


def test_a_mixed_list_names_the_roll_and_the_cards_that_do_not_fit_it(production_api, monkeypatch):
    client, _ = production_api
    adapter, sessions = setup(client)
    kits = [card(client, sessions, f"ВО.90{n}", "Набор мер 6650F27", K6650)["id"] for n in (2, 3, 4)]
    detail = lambda ids: client.post(f"{BASE}/labels", json={"ids": ids}).json()["detail"]  # noqa: E731
    # The kits are the biggest group and still the ones that do not fit.
    assert "рулон 58 × 30 мм. Не подходят к нему: ВО.902, ВО.903, ВО.904 — 58 × 40 мм." in detail([*kits, adapter["id"]])
    assert "СИ.034" not in detail([*kits, adapter["id"]])
    with sessions.begin() as session:
        SqlAlchemyLabelSettings(session).save(PrintSettings(width_mm=100, height_mm=50), NOW, "ОТК")
    module = card(client, sessions, "ВО.901", "Модуль ACM2520-111", ACM_RF)["id"]
    both = detail([*kits, adapter["id"], module])
    assert "рулон 100 × 50 мм. Не подходят к нему: ВО.902, ВО.903, ВО.904 — 58 × 40 мм; ВО.901 — 58 × 30 мм." in both
    nothing = detail([*kits, module])  # not one fits: all are named
    assert "рулон 100 × 50 мм. Не подходят к нему: ВО.902, ВО.903, ВО.904 — 58 × 40 мм; ВО.901 — 58 × 30 мм." in nothing
    monkeypatch.setattr(instrument_labels, "NAMED_MAX", 2)
    assert instrument_labels._named(["А", "Б", "В", "Г"]) == "А, Б и ещё 2" and instrument_labels._named(["А", "Б"]) == "А, Б"
    assert jobs_and_audit(sessions) == ([], [])


def test_label_forms_describe_the_sizes_the_tags_and_the_roll(production_api):
    client, _ = production_api
    adapter, sessions = setup(client)
    assert client.get(f"{BASE}/{adapter['id']}/label-forms").json() == {
        "forms": [], "roll": {"width_mm": 58, "height_mm": 30}, "tags": [], "tags_problem": "", "lid_problem": ""}
    kit_card = card(client, sessions, "ВО.903", "Набор мер SMA-MF06", SMA)
    with sessions.begin() as session:
        SqlAlchemyLabelSettings(session).save(PrintSettings(width_mm=58, height_mm=30), NOW, "ОТК")
        for piece in REGISTERED:
            session.add(RfKitStandardRow(
                id=uuid4(), kit_instrument_id=UUID(kit_card["id"]), piece_label=piece.mark, kind=piece.kind, gender=piece.gender,
                gender2=piece.gender2, f_min_hz=0, f_max_hz=piece.f_max_ghz * 1e9, version=1, created_at=NOW, updated_at=NOW,
                created_by="ОТК", updated_by="ОТК"))
    url = f"{BASE}/{kit_card['id']}/label-forms"
    body = client.get(url).json()
    assert body["roll"] == {"width_mm": 58, "height_mm": 30}
    assert [(row["form"], row["title"], row["width_mm"], row["height_mm"]) for row in body["forms"]] == [
        ("card", "На кейс", 58, 40), ("lid", "В крышку кейса", 100, 50)]
    assert [tag["text"].split("\n")[0] for tag in body["tags"]] == [f"ВО.903-{n}" for n in range(1, 9)]
    assert Image.open(io.BytesIO(base64.b64decode(body["tags"][0]["png_b64"]))).size == (118, 709)
    with sessions.begin() as session:
        session.scalars(select(RfKitStandardRow).where(RfKitStandardRow.piece_label == "903-1")).one().piece_label = "Х" * 60
    long = client.get(url).json()
    assert long["tags"] == [] and "не помещается" in long["tags_problem"] and len(long["forms"]) == 2
    assert client.get(f"{BASE}/{uuid4()}/label-forms").status_code == 404
    _as({})
    assert client.get(url).status_code == 403


def test_a_published_kit_reads_its_generation_and_day(production_api):
    client, _ = production_api
    _, sessions = setup(client)
    kit_card = card(client, sessions, "ВО.903", "Набор мер SMA-MF06", SMA)
    with sessions.begin() as session:
        row = session.get(RfDetailsRow, UUID(kit_card["id"]))
        row.role, row.kit_definition, row.characterization_generation, row.characterization_hash = "solt_kit", "SMA-MF06-characterized", 2, "a" * 64
    with sessions() as session:
        pieces = kinds.kit_pieces_in(session, UUID(kit_card["id"]))
    assert pieces == kinds.KitPieces(2, None, ())
    assert kinds.kit_state(kit(), SMA_DONE, pieces, TODAY).text == "ХАРАКТЕРИЗОВАН"


def test_the_acm_names_the_analyser_it_is_registered_under(production_api):
    from app.modules.production.infrastructure import SqlAlchemyInstrumentRepository
    client, _ = production_api
    _, sessions = setup(client)
    analyser_card = card(client, sessions, "СИ.900", "Анализатор S50180", VNA_RF, kind="Средство измерений", **EVIDENCE)
    meter = create(client, "СИ.906", name="Мультиметр", **EVIDENCE, status="Действует")
    module = card(client, sessions, "ВО.901", "Модуль ACM2520-111", ACM_RF, parent_id=analyser_card["id"],
                  custom_fields={kinds.CHARACTERIZED_UNTIL: "29.10.2099"})
    with sessions() as session:
        read = lambda: SqlAlchemyInstrumentRepository(session).get(UUID(module["id"]))  # noqa: E731
        content = kinds.own_content(session, read(), ACM_RF, TODAY, ACM, type_line="", code="")
        assert content.value("state_fit") == "ХАРАКТЕРИЗАЦИЯ ДО 29.10.2099"
        assert content.value("note_1") == "Поверке не подлежит · средство калибровки СИ.900"
        other = kinds.own_content(session, replace(read(), parent_id=UUID(meter["id"])), ACM_RF, TODAY, ACM, type_line="", code="")
        assert other.value("note_1").endswith("средство калибровки ВАЦ")


def test_a_saved_shared_template_never_reaches_a_label_of_its_own(production_api):
    client, _ = production_api
    adapter, sessions = setup(client)
    kit_card = card(client, sessions, "ВО.902", "Набор мер 6650F27", K6650)
    before = client.get(f"{BASE}/{kit_card['id']}/label.png").content
    warehouse = lambda: SqlAlchemyWarehouseUnitOfWork(sessions)  # noqa: E731
    app.state.warehouse_uow_factory, old = warehouse, getattr(app.state, "warehouse_uow_factory", None)
    try:
        _as({"quality": "edit", "production": "view", "warehouse": "edit"})
        template = {"elements": [{"id": "own", "kind": "text", "text": "Общий", "x_mm": 2, "y_mm": 2, "w_mm": 50, "h_mm": 8}]}
        for size in ("58x30", "58x40"):
            assert client.put(f"/api/stock/labels/templates/instrument/{size}", json={"template": template, "version": None}).status_code == 200
        with sessions() as session:
            assert session.scalar(select(LabelTemplateRow.kind).limit(1)) == "instrument"
        assert client.get(f"{BASE}/{kit_card['id']}/label.png").content == before
        # …and the designer of the shared template offers no card that prints another label.
        listing = instrument_labels._instrument_samples(warehouse, "")
        assert {row["id"] for row in listing} == {adapter["id"]}
        with pytest.raises(ValueError, match="своя этикетка"):
            instrument_labels._instrument_sample(warehouse, kit_card["id"])
        preview = client.post("/api/stock/labels/templates/instrument/58x30/preview", json={"template": template, "sample": kit_card["id"]})
        assert preview.status_code == 422, preview.text
    finally:
        app.state.warehouse_uow_factory = old


# --- the shared label ---------------------------------------------------------------------------------------------------


def tool(name, designation="", article="", type_="Штангенциркуль"):
    return item("СИ.905", name, instrument_type=type_, doc_designation=designation, article=article, kind=InstrumentKind.MEASURING,
                verification_number="В-17", verified_at=datetime(2026, 8, 21), verification_due=datetime(2027, 8, 20))


@pytest.mark.parametrize("card_,line,rest", [
    (tool("Штангенциркуль ШЦ-I-150-0,05", "Штангенциркуль ШЦ-I-150-0,05"), "Штангенциркуль ШЦ-I-150-0,05", ""),
    (tool("Штангенциркуль ШЦ-150"), "Штангенциркуль", "ШЦ-150"),
    (tool("Штангенциркуль ШЦ-150 0–150 мм", "ШЦ-150"), "Штангенциркуль ШЦ-150", "0–150 мм"),
    (tool("Fluke 17B+ мультиметр", "17B+", type_="Мультиметр"), "Мультиметр 17B+", "Fluke"),
    (tool("Осциллограф Rigol (DS1054Z)"), "Осциллограф DS1054Z", "Rigol"),  # no empty brackets
    (tool("Весы «ВК-300», 300 г", "ВК-300"), "Весы ВК-300", "300 г"),
    (tool("Камера КТ-1 −20…+60 °C", "КТ-1"), "Камера КТ-1", "−20…+60 °C"),  # the sign is not a separator
    (tool("Микрометр МК 25-1, ГОСТ 6507", "МК 25-1"), "Микрометр МК 25-1", "ГОСТ 6507"),
])
def test_the_shared_label_says_kind_and_name_once(card_, line, rest):
    content = instrument_labels._content(card_, None, TODAY)
    assert content.value("type_model_line") == line and content.value("connector_line") == rest
    for width, height in LABEL_SIZES:
        layout = render_builtin(content, PrintSettings(width_mm=width, height_mm=height))
        assert not layout.overflow and not any(text.endswith("…") for text in layout.texts)
        assert " ".join(layout.texts).count("Штангенциркуль" if "Штанген" in line else "Мультиметр") <= 1


@pytest.mark.parametrize("name,designation,rest", [
    ("Штангенциркуль ШЦ-150-0,05", "ШЦ-150", "ШЦ-150-0,05"), ("Камера КТ-1/2", "КТ-1", "КТ-1/2"), ("Прибор 1.5", "1", "1.5"),
    ("Прибор А-1.5", "1.5", "А-1.5"), ("Прибор 2/А-1", "А-1", "2/А-1"), ("Прибор 0,05", "05", "0,05"), ("Прибор 0,05", "0", "0,05"),
])
def test_a_part_of_a_compound_mark_is_never_cut_out(name, designation, rest):
    assert instrument_labels.name_once(tool(name, designation))[2] == rest


@pytest.mark.parametrize("designation", ["100", "100,0", "10.5"])
def test_a_designation_of_digits_only_stays_in_the_name(designation):
    card_ = tool(f"Угольник поверочный {designation} мм", designation, type_="Угольник")
    assert instrument_labels.name_once(card_) == ("Угольник поверочный", designation, f"{designation} мм")


def test_a_name_that_repeats_nothing_is_left_as_it_was():
    content = instrument_labels._content(tool("Fluke 17B+", type_="Мультиметр"), None, TODAY)
    assert (content.value("type_model_line"), content.value("connector_line")) == ("Мультиметр", "Fluke 17B+")


# Everything a print of the shared label is made of — every value, the stamp, the QR link, the template and all print settings
# (roll, code type, density, offsets …) — as computed on main at 887ec87fa, the last commit before the labels of
# 22.12.2026 (#1599), and with the same result at 2858973a5, its merge. The renderer itself is not touched by them. Not pixels: Pillow lays text out by Raqm on Linux and
# without it on Windows. A pin changes only with a decision to change that label.
SHARED_PINS = {
    "adapter default": "e648cb3e7aee802b2eac085debb32f9c",
    "measured default": "3cdec220e75f7bdae06d9e6f5315b8df",
    "cable default": "6498cd0cc2a1c0107838060395b3291f",
    "meter default": "56a70f7cb8ed06d17c777ef53bb89cce",
    "adapter 58x30": "deb335c33b22f64fae539a76720cc13c",
    "measured 58x30": "384e5bae74a1547d1caed6b75718e549",
    "cable 58x30": "4ff7fc265d2bbc6e49d674a3b600b3b1",
    "meter 58x30": "b57576b5fa2c790c259129797fd4d8b7",
    "adapter 58x40": "636f9db9f8e8244829e875c9a414f5fc",
    "measured 58x40": "f39e5c259677786133b28e9e1c4a3ffd",
    "cable 58x40": "a2a473ebbf537578a52227973d7e53ca",
    "meter 58x40": "eb174262b8663f8d2c45a422a9369cf1",
    "adapter 100x50": "529d91953d5ef80f0b26610fbe0f002f",
    "measured 100x50": "363dcac769176aa7a34b84d66b05ee69",
    "cable 100x50": "729373198961a7e6a2ef0b458a6fd7bd",
    "meter 100x50": "4ec7264ebe86231e1d2de754a4f4aa64",
}
PINNED_LINK = "https://erp.example.test/p/pinned"
# Nothing here is a default: a setting lost on the way to the printer changes the pin.
PINNED_SETTINGS = dict(code_type="both", density=10, speed=3, gap_mm=3, offset_x_mm=0.5, offset_y_mm=-0.5)


def fingerprint(content, settings):
    template = default_template(content.kind, format_key(settings.width_mm, settings.height_mm), settings.code_type)
    given = [content.kind, content.code, dict(content.values), content.stamp.show, content.stamp.word,
             template.model_dump(mode="json"), settings.model_dump(mode="json")]
    return hashlib.sha256(json.dumps(given, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:32]


def test_the_shared_label_of_every_other_kind_is_what_it_was(production_api, monkeypatch):
    from app.modules.production.infrastructure import SqlAlchemyInstrumentRepository
    client, _ = production_api
    adapter, sessions = setup(client)
    accessory = dict(kind="Принадлежность", status="Действует")
    cards = {
        "adapter": adapter["id"],
        "measured": create(client, "СИ.035", name="Переход коаксиальный S-322", serial_number="S-322.2", **accessory)["id"],
        "cable": create(client, "СИ.036", name="Кабель N вилка – SMA вилка", serial_number="C.1", **accessory)["id"],
        "meter": create(client, "СИ.037", name="Fluke 17B+", instrument_type="Мультиметр", serial_number="7", status="Действует", **EVIDENCE)["id"]}
    with sessions.begin() as session:
        RfRepository(session).save(UUID(cards["cable"]), RfDetails((port("N", True), port("SMA", True)), "test_cable"))
        RfRepository(session).save(UUID(cards["measured"]), RfDetails((port("SMA"),) * 2, "adapter", norm_id="mil-55339-55"))
    file = measured_file()
    assert client.post(f"{BASE}/{cards['measured']}/files", json={"kind": "Прочее", "file_name": file.file_name,
                       "content_base64": base64.b64encode(file.content).decode()}).status_code == 200
    drawn = {}
    monkeypatch.setattr(instrument_labels, "public_passport_url", lambda item_id: PINNED_LINK)
    monkeypatch.setattr(instrument_labels, "layout_in", lambda session, content, settings: fingerprint(content, settings))
    for size in (None, *LABEL_SIZES):
        if size:
            with sessions.begin() as session:
                SqlAlchemyLabelSettings(session).save(
                    PrintSettings(width_mm=size[0], height_mm=size[1], **PINNED_SETTINGS), NOW, "ОТК")
        with sessions() as session:
            for name, item_id in cards.items():
                digest, _used = instrument_labels.label_in(
                    session, SqlAlchemyInstrumentRepository(session).get(UUID(item_id)), TODAY)
                drawn[f"{name} {format_key(*size) if size else 'default'}"] = digest
    assert drawn == SHARED_PINS
