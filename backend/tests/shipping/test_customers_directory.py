"""Справочник заказчиков отгрузки (01.12.2026): разовое наполнение, правила нормализации, команда нормализации, миграция."""

import csv
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select

from app.modules.shipping import address_normalize, customers_backfill
from app.modules.shipping.customers_infrastructure import CustomerProjectRow, CustomerRow, CustomerUseRow
from app.modules.shipping.infrastructure import ProjectAddresseeRow, ShipmentRow
from app.modules.shipping.normalize_rules import (
    normalize_address, normalize_carrier, normalize_company, normalize_person, normalize_phone,
)
from app.shared.persistence import AuditEventRow
from tests.shipping.test_project_ship import (
    PDF, PROJECT, _body, _card, _decide, _ship, _stock, env,  # noqa: F401
)

NOW = datetime(2026, 12, 1, 10, 0)


# ------------------------------------------------------------------ правила

@pytest.mark.parametrize("raw,expected", [
    ("Москва ,ул Ленина д5 корп 2 125009", "125009, Москва, ул. Ленина д. 5 корп. 2"),
    ("г.Москва, Москва, улица Ленина, дом 5", "г. Москва, ул. Ленина, д. 5"),
    ("125009 г Москва  ул.Тверская,д.1,стр1", "125009, г. Москва ул. Тверская, д. 1, стр. 1"),
    ("Московская область, г. Мытищи,  Ленина 5", "Московская обл., г. Мытищи, Ленина 5"),
    ("Дмитровское шоссе, д 100 стр 2, г Москва, 127247", "127247, Дмитровское ш., д. 100 стр. 2, г. Москва"),
    ("г. Тула, ул. Мира, д. 1", "г. Тула, ул. Мира, д. 1"),  # уже нормально — без изменений
])
def test_address_rules_fix_form_and_never_invent(raw, expected):
    fix = normalize_address(raw)
    assert (fix.text, fix.manual) == (expected, False)
    assert normalize_address(fix.text).text == fix.text  # идемпотентно


@pytest.mark.parametrize("raw", [
    "Московская область, г. Мытищи, Ленина 5; тел 8 903 1112233",  # посторонние сведения
    "МО, Химки, 141400, ул. Ленина, 141407",  # два индекса — какой настоящий, неясно
    "дом",  # слишком коротко
])
def test_doubtful_addresses_go_to_manual_review(raw):
    assert normalize_address(raw).manual


@pytest.mark.parametrize("raw,expected", [
    ('ООО "НТЦ "Альбатрос""', "ООО «НТЦ „Альбатрос“»"),
    ('ООО"МЕГАТРОН"', "ООО «МЕГАТРОН»"),
    ("ООО  “НПК РТС”", "ООО «НПК РТС»"),
    ("ООО «Мегатрон »", "ООО «Мегатрон»"),
    ("ООО «НПК РТС»", "ООО «НПК РТС»"),
])
def test_company_quotes_and_spacing(raw, expected):
    assert normalize_company(raw).text == expected


def test_unbalanced_quotes_are_manual():
    assert normalize_company('АО "РТС').manual


@pytest.mark.parametrize("raw,expected", [
    ("8 (903) 111-22-33", "+7 903 111-22-33"), ("89031112233", "+7 903 111-22-33"),
    ("+7(495)1234567", "+7 495 123-45-67"), ("12-34-56", "12-34-56"), ("903 111 22 33", "+7 903 111-22-33"),
])
def test_phone_only_clearly_russian_numbers(raw, expected):
    assert normalize_phone(raw).text == expected


def test_phone_with_text_is_left_alone_and_flagged():
    fix = normalize_phone("+7 903 111-22-33 доб 5")
    assert fix.text == "+7 903 111-22-33 доб 5" and fix.manual


def test_carrier_canonical_list_unknown_stays():
    assert [normalize_carrier(x).text for x in ("сдек", "CDEK", "ДЛ", "pecom", "Яндекс.Доставка", "самовывоз")] == [
        "СДЭК", "СДЭК", "Деловые линии", "ПЭК", "Яндекс Доставка", "Самовывоз"]
    assert normalize_carrier("Байкал-сервис").text == "Байкал-сервис"
    assert normalize_person("иванов иван").text == "Иванов Иван"


# ------------------------------------------------------------------ данные

def _dirty_world(client, sessions):
    """Закрытая отправка проекта с «грязными» полями и карточка с ними же."""
    good = _stock(client)
    card = _card(client, shipping_point="Москва", upd_type="БУМАГА")
    _decide(client)
    response = _ship(client, _body([(good, "6")], addressee_version=card["version"],
        addressee={"contact": "иванов иван", "phone": "8 903 111-22-33"},
        documents={"upd_number": "77", "upd_date": "2026-09-22", "deadline": "2026-09-30"},
        upd_file={"file_name": "upd.pdf", "content_type": "application/pdf", "content_base64": PDF}, ship=True))
    assert response.status_code == 200, response.text
    assert response.json()["shipment"]["status"] == "Закрыта"
    with sessions() as session:
        shipment = session.scalar(select(ShipmentRow))
        shipment.receiver, shipment.shipping_point, shipment.carrier = 'ООО"Мега"', "г Москва ,ул Ленина д5", "сдек"
        shipment.contact = "иванов иван"  # при записи имя уже приводится к виду — грязь кладём напрямую
        shipment.inherited_fields = ""
        row = session.get(ProjectAddresseeRow, PROJECT)
        row.shipping_point, row.carrier, row.receiver = "г Москва ,ул Ленина д5", "сдек", 'ООО"Мега"'
        session.commit()


def _snapshot(sessions):
    with sessions() as session:
        return (
            [(r.number, r.version, r.status, r.receiver, r.shipping_point, r.carrier, r.phone) for r in session.scalars(select(ShipmentRow))],
            [(r.project, r.version, r.shipping_point, r.carrier, r.receiver) for r in session.scalars(select(ProjectAddresseeRow))],
            session.query(AuditEventRow).count(),
        )


def test_normalizer_dry_run_writes_nothing_and_reports_counts(env, tmp_path):  # noqa: F811
    client, sessions = env
    _dirty_world(client, sessions)
    before = _snapshot(sessions)
    with sessions() as session:
        changes, scanned = address_normalize.scan(session)
    assert _snapshot(sessions) == before
    summary = {(row["таблица"], row["поле"]): row for row in address_normalize.summarize(changes, scanned)}
    assert summary[("shipments", "shipping_point")]["применить"] == 1
    assert summary[("shipments", "carrier")]["применить"] == 1
    assert summary[("shipments", "receiver")]["применить"] == 1
    assert summary[("shipments", "contact")]["применить"] == 1  # «иванов иван»
    # Телефон при записи уже приводится к «+7 XXX XXX-XX-XX» (INT-2): чинить в нормализаторе нечего.
    assert ("shipments", "phone") not in summary or summary[("shipments", "phone")]["применить"] == 0
    assert summary[("shipping_project_addressees", "shipping_point")]["применить"] == 1
    report = tmp_path / "report.csv"
    summary_path = address_normalize.write_reports(changes, scanned, report)
    rows = list(csv.reader(report.open(encoding="utf-8-sig"), delimiter=";"))
    assert rows[0] == ["таблица", "строка", "поле", "было", "стало", "правило", "статус"]
    assert any(row[0] == "shipments" and row[2:] == ["carrier", "сдек", "СДЭК", "ТК по списку", "применить"] for row in rows)
    totals = [row for row in csv.reader(summary_path.open(encoding="utf-8-sig"), delimiter=";") if row[1:2] == ["ИТОГО"]]
    assert {row[0] for row in totals} == {"shipments", "shipping_project_addressees"}
    assert _snapshot(sessions) == before


@pytest.fixture
def normalizer(env, monkeypatch):  # noqa: F811
    client, sessions = env
    _dirty_world(client, sessions)
    monkeypatch.setattr("app.database.build_engine", lambda url: sessions.kw["bind"])
    return sessions, lambda *arguments: address_normalize.main([*arguments, "--database-url", "sqlite://"])


def test_normalizer_without_a_report_name_writes_into_the_report_folder(normalizer, monkeypatch, tmp_path):
    sessions, run = normalizer
    monkeypatch.setenv("ERP_REPORT_DIR", str(tmp_path))
    assert run("--apply") == 0
    names = sorted(path.name for path in tmp_path.iterdir())
    assert len(names) == 2 and names[0].startswith("address-normalize-") and names[1].endswith(".csv")
    with sessions() as session:
        assert session.scalar(select(ShipmentRow)).carrier == "СДЭК"


@pytest.mark.parametrize("folder", ["ERP_REPORT_DIR", "--report"])
def test_normalizer_changes_nothing_when_its_report_cannot_be_written(normalizer, monkeypatch, tmp_path, capsys, folder):
    sessions, run = normalizer
    before, missing = _snapshot(sessions), tmp_path / "нет такой папки"
    if folder == "ERP_REPORT_DIR":
        monkeypatch.setenv(folder, str(missing))
    named = ["--report", str(missing / "r.csv")] if folder == "--report" else []
    assert run("--apply", *named) == 2
    assert "база не тронута" in capsys.readouterr().err
    assert _snapshot(sessions) == before


def test_normalizer_apply_keeps_closed_shipment_closed_and_audits(env):  # noqa: F811
    client, sessions = env
    _dirty_world(client, sessions)
    with sessions() as session:
        changes, _ = address_normalize.scan(session)
        before_version = session.scalar(select(ShipmentRow)).version
    done = address_normalize.apply(sessions, changes, NOW)
    assert done[("shipments", "carrier")] == 1
    with sessions() as session:
        shipment = session.scalar(select(ShipmentRow))
        assert shipment.status == "Закрыта" and shipment.version == before_version + 1
        assert (shipment.receiver, shipment.shipping_point, shipment.carrier, shipment.contact, shipment.phone) == (
            "ООО «Мега»", "г. Москва, ул. Ленина д. 5", "СДЭК", "Иванов Иван", "+7 903 111-22-33")
        card = session.get(ProjectAddresseeRow, PROJECT)
        assert (card.shipping_point, card.carrier, card.receiver) == ("г. Москва, ул. Ленина д. 5", "СДЭК", "ООО «Мега»")
        events = list(session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == "shipping.history_normalized")))
        assert len(events) == 1 and events[0].details["before_carrier"] == "сдек" and events[0].details["after_carrier"] == "СДЭК"
    # второй проход ничего не находит
    with sessions() as session:
        again, _ = address_normalize.scan(session)
    assert [c for c in again if c.status == address_normalize.APPLY] == []


def test_normalizer_edits_active_shipment_head_but_not_inherited_fields(env):  # noqa: F811
    client, sessions = env
    _dirty_world(client, sessions)
    with sessions() as session:
        shipment = session.scalar(select(ShipmentRow))
        shipment.status, shipment.inherited_fields = "Новая", "shipping_point"
        session.commit()
        changes, _ = address_normalize.scan(session)
    inherited = [c for c in changes if c.table == "shipments" and c.field == "shipping_point"]
    assert inherited and inherited[0].status.startswith("пропущено")
    address_normalize.apply(sessions, changes, NOW)
    with sessions() as session:
        shipment = session.scalar(select(ShipmentRow))
        assert shipment.status == "Новая" and shipment.carrier == "СДЭК" and shipment.receiver == "ООО «Мега»"


def test_backfill_is_idempotent_and_dry_run_writes_nothing(env):  # noqa: F811
    client, sessions = env
    _dirty_world(client, sessions)
    with sessions() as session:  # справочник строится заново из карточек и отправок
        for model in (CustomerUseRow, CustomerProjectRow, CustomerRow):
            for row in session.scalars(select(model)):
                session.delete(row)
        session.commit()

    def state():
        with sessions() as session:
            return (
                sorted((r.name, r.inn, r.last_project) for r in session.scalars(select(CustomerRow))),
                sorted((r.kind, r.key, r.uses) for r in session.scalars(select(CustomerUseRow))),
                sorted(r.project_key for r in session.scalars(select(CustomerProjectRow))),
            )

    with sessions() as session:
        dry = customers_backfill.backfill(session, NOW, create=True)
        session.rollback()
    assert state() == ([], [], []) and dry.customers_total == 1
    for _ in range(2):
        with sessions() as session:
            customers_backfill.backfill(session, NOW, create=True)
            session.commit()
    names, uses, links = state()
    assert [n[0] for n in names] == ["Заказчик"] and links == [PROJECT]
    assert ("carrier", "сдек", 2) in uses  # карточка + отправка, а не 4 после двух запусков


# ------------------------------------------------------------------ миграция

def _config(path: Path) -> Config:
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{path.as_posix()}")
    return config


def _tables(path: Path) -> set[str]:
    with sqlite3.connect(path) as connection:
        return {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_migration_up_down_up_and_constraints(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "erp.db"
    config = _config(path)
    command.upgrade(config, "0229_passport_printing")
    assert "shipping_customers" not in _tables(path)
    command.upgrade(config, "0230_shipping_customers")
    mine = {"shipping_customers", "shipping_customer_uses", "shipping_customer_projects"}
    assert mine <= _tables(path)
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        insert = ("INSERT INTO shipping_customers (id, inn, name_key, name, last_project, created_at, updated_at)"
                  " VALUES (?, ?, ?, ?, '', '2026-12-01', '2026-12-01')")
        connection.execute(insert, ("a1", None, "ооо мегатрон", "ООО Мегатрон"))
        for args in (("a2", None, "ооо мегатрон", "дубль без ИНН"), ("a3", "12", "x", "x"), ("a4", "", "", "")):
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(insert, args)
        connection.execute(insert, ("a5", "7701234567", "ооо мегатрон", "тот же ключ, но с ИНН"))
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(insert, ("a6", "7701234567", "y", "y"))
        use = ("INSERT INTO shipping_customer_uses (id, customer_id, kind, key, value, extra, uses, last_used_at, last_project)"
               " VALUES (?, ?, ?, ?, 'v', '', ?, '2026-12-01', '')")
        connection.execute(use, ("u1", "a1", "address", "k", 1))
        for args in (("u2", "a1", "address", "k", 1), ("u3", "a1", "bad", "k2", 1), ("u4", "a1", "carrier", "k3", 0),
                     ("u5", "nope", "carrier", "k4", 1)):
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(use, args)
        connection.commit()
    command.downgrade(config, "0229_passport_printing")
    assert mine.isdisjoint(_tables(path))
    command.upgrade(config, "0230_shipping_customers")
    assert mine <= _tables(path)
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM shipping_customers").fetchone()[0] == 0


# ------------------------------------------------------------------ замечания ревью #1079

def test_person_rule_does_not_recase_organisations_or_quoted_text():
    for raw in ('ооо «ромашка»', "ИП иванов иван", "ООО РОМАШКА Иванов", 'иванов "бизнес"', "ао мега"):
        assert normalize_person(raw).text == raw
    assert normalize_person("иванов иван").text == "Иванов Иван"


def test_normalizer_refuses_rows_changed_after_the_scan(env):  # noqa: F811
    client, sessions = env
    _dirty_world(client, sessions)
    with sessions() as session:
        shipment = session.scalar(select(ShipmentRow))
        shipment.status, shipment.inherited_fields = "Новая", ""
        session.commit()
        changes, _ = address_normalize.scan(session)
    with sessions() as session:  # чужая правка уже после просмотра
        session.scalar(select(ShipmentRow)).version += 1
        session.commit()
    address_normalize.apply(sessions, changes, NOW)
    shipments = [c for c in changes if c.table == "shipments" and c.status != "пропущено"]
    assert shipments and all(c.status.startswith("ошибка") for c in shipments)
    with sessions() as session:
        shipment = session.scalar(select(ShipmentRow))
        assert (shipment.carrier, shipment.receiver) == ("сдек", 'ООО"Мега"')  # не тронуто
        assert session.get(ProjectAddresseeRow, PROJECT).carrier == "СДЭК"  # а карточка, не менявшаяся, исправлена


def test_normalizer_audit_has_before_after_and_leaves_directory_counters(env):  # noqa: F811
    client, sessions = env
    _dirty_world(client, sessions)
    with sessions() as session:
        shipment = session.scalar(select(ShipmentRow))
        shipment.status, shipment.inherited_fields = "Новая", ""
        session.commit()
        counters = sorted((r.kind, r.key, r.uses) for r in session.scalars(select(CustomerUseRow)))
        changes, _ = address_normalize.scan(session)
    address_normalize.apply(sessions, changes, NOW)
    with sessions() as session:
        events = {e.event_type: e.details for e in session.scalars(select(AuditEventRow)) if e.actor_name == address_normalize.ACTOR.name}
        card = events["shipping.addressee_set"]
        assert (card["before_carrier"], card["after_carrier"]) == ("сдек", "СДЭК")
        assert (card["before_receiver"], card["after_receiver"]) == ('ООО"Мега"', "ООО «Мега»")
        head = events["shipping.head_edited"]
        assert (head["before_shipping_point"], head["after_shipping_point"]) == ("г Москва ,ул Ленина д5", "г. Москва, ул. Ленина д. 5")
        assert (head["before_carrier"], head["after_carrier"]) == ("сдек", "СДЭК")
        assert sorted((r.kind, r.key, r.uses) for r in session.scalars(select(CustomerUseRow))) == counters  # +1 не добавлено


# ------------------------------------------------------------------ дефекты репетиции на копии прода

def test_person_rule_leaves_organisation_and_single_words_alone():
    for raw in ('АО "ДИАКОН-ДС"', "самовывоз", "Самовывоз", "курьер", 'ООО "МЕГАТРОН"'):
        fix = normalize_person(raw)
        assert (fix.text, fix.rules, fix.manual) == (raw, (), False), raw
    assert normalize_person("иванов иван иванович").text == "Иванов Иван Иванович"
    assert normalize_person("иванов иван иванович петрович мл").text == "иванов иван иванович петрович мл"  # не 2–3 слова


@pytest.mark.parametrize("raw", ['ООО "МЕГАТРОН" Николай', 'Николай ООО "МЕГАТРОН"'])
def test_organisation_mixed_with_a_name_goes_to_manual_review(raw):
    for fix in (normalize_person(raw), normalize_company(raw)):
        assert fix.manual and fix.text.replace("«", '"').replace("»", '"') == raw.replace("«", '"')


def test_person_field_with_ip_and_a_name_is_manual_but_a_company_field_ip_is_fine():
    assert normalize_person("ИП иванов иван").manual and normalize_person("ИП иванов иван").text == "ИП иванов иван"
    assert not normalize_company("ИП Иванов Иван").manual


def test_two_street_words_or_truncated_address_go_to_manual_review():
    two = normalize_address("ул Аминьевское шоссе")
    assert two.manual and "два обозначения улицы" in two.reason
    cut = normalize_address("амьевское шоссе, д 5")
    assert cut.manual and "обрезан" in cut.reason
    assert not normalize_address("г Москва, Аминьевское шоссе, д 5").manual  # одно обозначение — обычная правка
    assert not normalize_address("ул Ленина д 5").manual


def test_whitespace_only_fixes_name_their_rule(env):  # noqa: F811
    assert normalize_address("г.  Москва,  ул. Ленина 5 ").rules == ("пробелы",)
    assert normalize_company("ООО  «Мега»").rules == ("пробелы",)
    client, sessions = env
    with sessions() as session:
        session.add(ProjectAddresseeRow(project="900К.1", version=1, receiver="ООО «Мега»", shipping_point="г. Москва,  ул. Ленина 5",
                                        contact="", phone="", carrier="", updated_by="", terms=None, upd_type=None))
        session.commit()
        changes, _ = address_normalize.scan(session)
    assert changes and all(change.rule for change in changes)


# ------------------------------------------------------------------ вторая репетиция на копии прода

@pytest.mark.parametrize("raw", ["самовывоз", "Самовывоз", "в пн сами приедут", "сами заберут в пятницу"])
def test_pickup_is_not_an_address(raw):
    fix = normalize_address(raw)
    assert fix.manual and fix.reason == "самовывоз — не адрес" and fix.text == raw


def test_junk_is_not_called_truncated():
    junk = normalize_address("уадыьа")
    assert junk.manual and junk.reason == "не похоже на адрес"
    assert "обрезан" in normalize_address("амьевское шоссе, д 5").reason


@pytest.mark.parametrize("raw,expected", [
    ("шереметьевское ш,", "шереметьевское ш."), ("Дмитровское ш 5", "Дмитровское ш. 5"),
    ("Дмитровское шоссе", "Дмитровское ш."), ("Ленина ул,", "Ленина ул."), ("Мира пр-т, 5", "Мира пр-кт, 5"),
    ("Тихий пер", "Тихий пер."), ("Невская наб,", "Невская наб."), ("Садовый б-р", "Садовый б-р"), ("Садовый бульвар", "Садовый б-р"),
])
def test_street_type_abbreviations_get_the_same_form(raw, expected):
    assert normalize_address(raw).text == expected


def test_ten_digit_phone_without_country_code_is_russian():
    from app.modules.shipping.customers import phone_key
    for raw in ("903 111 22 33", "9031112233", "(903) 111-22-33", "+7 903 111-22-33", "8 903 111 22 33"):
        fix = normalize_phone(raw)
        assert (fix.text, fix.manual) == ("+7 903 111-22-33", False), raw
    assert normalize_phone("4951234567").text == "+7 495 123-45-67"
    assert phone_key("903 111 22 33") == phone_key("8 903 111-22-33") == phone_key("+7 903 111-22-33")


def test_customer_key_folds_quotes_punctuation_form_case_spaces():
    from app.modules.shipping.customers import customer_key, is_generic_name
    same = ['ООО «Райт Групп»', '"Райт Групп"', "Райт Групп", "ооо  райт  групп", "ООО Райт-Групп", "Райт Групп, ИНН 7701234567"]
    assert len({customer_key(x) for x in same}) == 1
    assert customer_key("ЯНДЕКС ИСПЫТАНИЯ") == customer_key("ЯНДЕКС.ИСПЫТАНИЯ")
    assert customer_key("АО Мегатрон") != customer_key("Мегатрон") and customer_key("ООО") == "ооо"
    assert not is_generic_name("ООО Мегатрон") and is_generic_name("Самовывоз")


def test_backfill_merges_spellings_and_reports_them(env):  # noqa: F811
    client, sessions = env
    _dirty_world(client, sessions)
    with sessions() as session:
        for model in (CustomerUseRow, CustomerProjectRow, CustomerRow):
            for row in session.scalars(select(model)):
                session.delete(row)
        session.scalar(select(ShipmentRow)).customer = 'ООО «ЗАКАЗЧИК.»'
        session.commit()
        summary = customers_backfill.backfill(session, NOW, create=True)
        assert session.query(CustomerRow).count() == 1 and summary.customers_total == 1
        (name, spellings), = summary.merged.items()
        assert sorted(spellings) == ["Заказчик", "ООО «ЗАКАЗЧИК.»"]
        assert any("<-" in line and "ООО «ЗАКАЗЧИК.»" in line for line in summary.lines())
        session.rollback()
