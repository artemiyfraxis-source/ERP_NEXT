"""БУМАГА САМА НЕ МЕНЯЕТСЯ: что напечатано у упакованной, уехавшей и закрытой отправки, меняет только человек.

Закрыт весь вид ошибки, а не случаи. Писатели доставки и ссылок находятся по исходникам: новый — без строки в `WRITERS` —
роняет тест. Каждый, через кого пишет справочник, прогоняется по всем клеткам «статус × снимок × поле × своё или пустое»,
и результат настоящей функции печати до и после обязан совпасть. Заказчики выдуманы."""

from __future__ import annotations

import ast
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update

from app.modules.shipping.documents import _delivery_fields
from app.modules.shipping.infrastructure import (
    FinishedGoodRow, ProjectAddresseeRow, ShipmentLineRow, ShipmentRow, SqlAlchemyShippingUnitOfWork,
)
from tests.shipping.test_customers_master import NOW, URL, create, env, ok, sort  # noqa: F401
from tests.shipping.test_customers_postgres import SHIPMENT
from tests.shipping.test_customers_references import NEW_PHONE, NEW_TEXT, card_of, save_card, shipment_of
from tests.shipping.test_project_ship import _body, _ship, _stock

APP = Path(__file__).resolve().parents[2] / "app"

# ------------------------------------------------------------------ (а) кто пишет

# Записи в хранилище карточек, доставки КБ и отправок: `uow.<что>.<как>(…)`.
STORES = {("addressees", "add"), ("item_addressees", "add"), ("shipments", "add"), ("references", "refer"), ("references", "release"),
          ("corrections", "write_shipment"), ("corrections", "restore_shipment")}
FIELDS = {"receiver", "shipping_point", "contact", "phone", "terms", "carrier", "inherited_fields", "delivery_snapshot_at",
          "customer_id", "address_id", "contact_id", "address_value_id", "contact_value_id"}
ROWS = {"ShipmentRow", "ProjectAddresseeRow", "ItemAddresseeRow"}
# Меняют доставку отправки; у писателя с пометкой PLAIN их быть не должно.
CHANGERS = {"edit_head", "follow", "correct_history", "with_records", "frozen", "add_pieces", "absorb", "update_documents",
            "without_stale_records", "freeze_papers", "follow_card", "_back_to_work", "refer", "release"}

DIRECTORY = "справочник: проверяется по всем клеткам"
RULE = "само правило: снимок того, что напечатано"
PERSON = "человек меняет саму отправку: он и отвечает за перепечатку, ответ её называет"
HAND = "текст карточки переписали руками: отправки без снимка идут за ней, как на main"
NEW = "отправка только заводится: бумаги ещё нет"
PLAIN = "доставки не касается"
STORE = "хранилище: пишет, что ему дали"
# Ключ — путь от `app/` и имя: одноимённые функции разных модулей — разные писатели.
WRITERS = {
    "modules/shipping/application.py:_set_project_addressee": DIRECTORY,  # выбор в карточке и «Отгрузить»; без выбора — HAND
    "modules/shipping/customers_application.py:_follow_record": DIRECTORY,
    "modules/shipping/customers_application.py:_decide": DIRECTORY,  # решение о накопленном: по одному и общим сохранением
    # Проект ушёл от заказчика — командой справочника или сохранением карточки: ссылки на его записи сняты, отправка на бумаге пропущена.
    "modules/shipping/customers_application.py:let_records_go": DIRECTORY,
    "modules/shipping/customers_application.py:return_value": DIRECTORY,
    "modules/shipping/customers_merge.py:_carry_references": DIRECTORY,  # две карточки стали одной: ссылки — на записи остающейся
    "modules/shipping/application.py:rollback_shipped": DIRECTORY,  # откат отгрузки снимает устаревшую ссылку
    "modules/shipping/application.py:freeze_papers": RULE,
    "modules/shipping/application.py:follow_card": HAND,
    "modules/shipping/application.py:update_documents": HAND + "; тип УПД и трек печати доставки не меняют",
    "modules/shipping/application.py:edit_shipment_head": PERSON,  # правка шапки и `refresh_delivery`
    "modules/shipping/application.py:correct_shipment_history": PERSON,
    "modules/shipping/application.py:normalize_shipment_history": PERSON,
    "modules/shipping/application.py:_pack_into": PERSON,
    "modules/shipping/application.py:merge_shipments": PERSON,
    "modules/shipping/application.py:_create_shipment": NEW,
    "modules/shipping/application.py:set_item_addressees": "доставка КБ: печать отправки её не читает",
    # Проект перевели на самовывоз: свои адрес и перевозчик у КБ сняты вместе с условием.
    "modules/shipping/application.py:_settle_own_delivery": "доставка КБ: печать отправки её не читает",
    **{f"modules/shipping/application.py:{name}": PLAIN for name in (
        "_pick", "_pack", "issue_document", "set_tk_note", "unpick_line", "_attach_upd", "_close_if_complete", "_mark_shipped", "set_requested",
        "lay_out_shipment", "close_shipment", "cancel_shipment", "approve_no_upd")},
    "workflows/goods_item_correction.py:_correct": PLAIN, "workflows/goods_item_correction.py:_undo": PLAIN,
    # Прямые записи в строки таблиц.
    **{f"modules/shipping/infrastructure.py:{name}": STORE for name in ("SqlAlchemyShipmentRepository.add", "SqlAlchemyProjectAddresseeRepository.add",
                                                       "SqlAlchemyItemAddresseeRepository.add", "SqlAlchemyDirectoryReferences.refer",
                                                       "SqlAlchemyDirectoryReferences.release")},
}


# `replace(…, **выражение)`, где поля известны и доставки среди них нет, — само выражение, а не вся функция.
KNOWN_STARS = {"{name: getattr(new_act, name) for name in GRN_FIELDS}"}  # строка ГП получает ГРН нового акта


def _functions(tree):
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node.name, node
        elif isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    yield f"{node.name}.{item.name}", item


def _calls(function):
    return [node.func for node in ast.walk(function) if isinstance(node, ast.Call)]


def _stores(function) -> bool:
    return any(isinstance(call, ast.Attribute) and isinstance(call.value, ast.Attribute) and (call.value.attr, call.attr) in STORES
               for call in _calls(function))


def _writes_rows(function, in_references: bool) -> bool:
    """Пишет поля доставки прямо в строку таблицы: присваивание, `setattr` или `update(<строка>)` в функции, где есть строка."""
    names = {node.id for node in ast.walk(function) if isinstance(node, ast.Name)} | {
        node.attr for node in ast.walk(function) if isinstance(node, ast.Attribute)}
    if not names & ROWS and not (in_references and "_row" in names):
        return False
    for node in ast.walk(function):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AugAssign) else []
        if any(isinstance(target, ast.Attribute) and target.attr in FIELDS for target in targets):
            return True
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and (
                node.func.id == "setattr" or node.func.id == "update" and node.args and getattr(node.args[0], "id", "") in ROWS):
            return True
    return False


def _changes_delivery(function) -> set[str]:
    """Чем функция меняет доставку: методы домена и `replace(…)` с полем доставки — или с `**`, где поля не видно."""
    used = {getattr(call, "attr", getattr(call, "id", "")) for call in _calls(function)} & CHANGERS
    for node in ast.walk(function):
        if isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) == "replace":
            used |= {f"replace({keyword.arg or '**'}…)" for keyword in node.keywords
                     if (ast.unparse(keyword.value) not in KNOWN_STARS if keyword.arg is None else keyword.arg in FIELDS)}
    return used


def _found() -> dict[str, ast.FunctionDef]:
    found = {}
    for path in sorted(APP.rglob("*.py")):
        for name, function in _functions(ast.parse(path.read_text(encoding="utf-8"))):
            if _stores(function) or _writes_rows(function, name.startswith("SqlAlchemyDirectoryReferences.")):
                found[f"{path.relative_to(APP).as_posix()}:{name}"] = function
    return found


def test_every_writer_of_a_delivery_has_its_row():
    """Новый писатель карточки или отправки: впишите его в `WRITERS`; пишет справочник — добавьте и в `DIRECTORY_WRITERS`."""
    found = _found()
    assert set(found) == set(WRITERS)
    for name, reason in WRITERS.items():
        if reason == PLAIN:
            used = _changes_delivery(found[name])
            assert not used, f"{name} помечен «{PLAIN}», а вызывает {used}"
    assert {name.split(":")[1] for name, reason in WRITERS.items() if reason == DIRECTORY} == {name for names in DIRECTORY_WRITERS for name in names[1:]}


@pytest.mark.parametrize("line,caught", [
    ('replace(shipment, contact="x")', True), ('dataclasses.replace(shipment, address_id=None)', True), ("replace(shipment, **values)", True),
    ("shipment.edit_head(fields, card)", True), ("replace(shipment, tk_note=text)", False), ('name.replace("а", "б")', False)])
def test_the_scan_sees_a_delivery_changed_in_place(line, caught):
    assert bool(_changes_delivery(ast.parse(f"def write(shipment):\n    return {line}"))) is caught


# ------------------------------------------------------------------ (б) все клетки

PROJECT = "591К.3"  # проект помощников «Отгрузить»
STATUSES = ("Упакована", "Отгружена", "Закрыта")
CARD = {"terms": "ДОСТАВКА ТК", "carrier": "СДЭК", "shipping_point": "г. Тула, ул. Мира, д. 1", "contact": "Иванов Иван", "phone": "+7 900 000-00-01"}
OWN = {**CARD, "carrier": "Деловые линии"}  # адрес и получатель — как в карточке: такой текст разбор и узнаёт
PRINTED = tuple(CARD)
CELLS = [(status, snapshot, field, own) for status in STATUSES for snapshot in (True, False) for field in PRINTED for own in (True, False)]


@pytest.fixture()
def shelf(env):
    """Проект с карточкой и отправка на каждую клетку: одно из пяти полей пусто или все свои."""
    client, sessions = env
    customer = create(client, "Заказчик")
    good = _stock(client)
    assert save_card(client, PROJECT, **CARD).status_code == 200
    assert save_card(client, PROJECT, version=1, phone="").status_code == 200  # получатель накоплен и без телефона
    assert save_card(client, PROJECT, version=2, phone=CARD["phone"]).status_code == 200
    cells = {}
    with sessions() as session:
        for number, cell in enumerate(CELLS):
            status, snapshot, field, own = cell
            text = {**OWN, **({} if own else {field: None if field == "terms" else ""})}
            row = ShipmentRow(**{**SHIPMENT, **text, "id": uuid4(), "number": f"ОТГ-К-{number}", "status": status, "customer": "Заказчик",
                                 "receiver": "Склад", "pl_number": f"PL-К-{number}", "tk_note": "", "created_at": NOW + timedelta(seconds=number),
                                 "inherited_fields": "" if snapshot else field, "delivery_snapshot_at": NOW if snapshot else None})
            session.add(row)
            session.flush()
            session.add(ShipmentLineRow(id=uuid4(), shipment_id=row.id, finished_good_id=UUID(good["id"]), position=0, project=PROJECT, item_index="КБ1",
                                        article="A", name="Жгут", requested=1, picked=0, unit="шт"))
            cells[cell] = row.id
        session.commit()
    (customer,) = [row for row in client.get(URL).json()["customers"] if row["id"] == customer["id"]]
    return client, sessions, customer, good, cells


def printed(sessions, cells):
    with SqlAlchemyShippingUnitOfWork(sessions) as uow:
        card = uow.addressees.get(PROJECT)
        return {cell: _delivery_fields(shipment := uow.shipments.get(shipment_id), shipment.customer, card) for cell, shipment_id in cells.items()}


def _added(client, customer, kind, version=None):
    path, body, group = {"address": ("addresses", {"text": NEW_TEXT}, "address_records"),
                         "contact": ("contacts", {"person": "Без Телефона"}, "contact_records")}[kind]
    made = ok(client.post(f"{URL}/{customer['id']}/{path}", json=body))
    return made[group][-1]


def _values(customer, kind):
    return [item for item in customer["unsorted"] if item["kind"] == kind]


def _sorted_all(client, customer, kind):
    """Разобрать все накопленные значения вида: получателя с телефоном и без."""
    for item in _values(customer, kind):
        customer = ok(sort(client, customer, item, "add"))
    return customer


def edit_record(client, sessions, customer, good, kind):
    customer = _sorted_all(client, customer, kind)
    column, group, path, body = {"address": ("address_id", "address_records", "addresses", {"text": NEW_TEXT}),
                                 "contact": ("contact_id", "contact_records", "contacts", {"person": "Петров Пётр", "phone": NEW_PHONE})}[kind]
    record = next(row for row in customer[group] if row["id"] == card_of(client, PROJECT)[column])
    ok(client.put(f"{URL}/{customer['id']}/{path}/{record['id']}", json={"version": record["version"], **body}))
    assert card_of(client, PROJECT)[{"address": "shipping_point", "contact": "phone"}[kind]] == {"address": NEW_TEXT, "contact": NEW_PHONE}[kind]


def pick(client, sessions, customer, good, kind):
    record = _added(client, customer, kind)
    assert save_card(client, PROJECT, version=card_of(client, PROJECT)["version"], **{f"{kind}_id": record["id"]}).status_code == 200


def project_ship(client, sessions, customer, good, kind):
    record = _added(client, customer, kind)
    answer = _ship(client, {**_body([(good, "1")], addressee_version=card_of(client, PROJECT)["version"], addressee={f"{kind}_id": record["id"]}),
                            "confirm_beyond_order": True})
    assert answer.status_code == 200, answer.text


def settle(client, sessions, customer, good, kind):
    assert len(_values(customer, kind)) == {"address": 1, "contact": 2}[kind]
    _sorted_all(client, customer, kind)
    assert card_of(client, PROJECT)[f"{kind}_id"]


def undo(client, sessions, customer, good, kind):
    customer = _sorted_all(client, customer, kind)
    with sessions() as session:  # ссылка в карточке есть, а снимков ещё нет — как у прежних отправок
        session.execute(update(ShipmentRow).where(ShipmentRow.inherited_fields != "").values(delivery_snapshot_at=None))
        session.commit()
    for item in [item for item in customer["sorted"] if item["kind"] == kind]:
        customer = ok(sort(client, customer, item, "return"))
    assert card_of(client, PROJECT)[f"{kind}_id"] is None


def name_taken_off(client, sessions, customer, good, kind):
    """Проект стоял у чужого заказчика по ошибке («это он»), адрес разобрали, решение отменили — ссылки сняты, печать та же."""
    customer = _sorted_all(client, customer, kind)
    customer = ok(client.put(f"{URL}/{customer['id']}", json={"version": customer["version"], "name": "ООО «Лютик»"}))  # «Заказчик» — прежнее написание
    with sessions() as session:  # ссылка в карточке есть, а снимков ещё нет — как у прежних отправок
        session.execute(update(ShipmentRow).where(ShipmentRow.inherited_fields != "").values(delivery_snapshot_at=None))
        session.commit()
    assert card_of(client, PROJECT)[f"{kind}_id"]
    ok(client.post(f"{URL}/{customer['id']}/names/remove", json={"source": "Заказчик"}))
    assert card_of(client, PROJECT)[f"{kind}_id"] is None


def merged_with_another(client, sessions, customer, good, kind):
    """Карточку объединили с другой: карточка проекта ссылается на её записи, печать та же и у отправок без снимка."""
    customer = _sorted_all(client, customer, kind)
    with sessions() as session:
        session.execute(update(ShipmentRow).where(ShipmentRow.inherited_fields != "").values(delivery_snapshot_at=None))
        session.commit()
    before = card_of(client, PROJECT)[f"{kind}_id"]
    kept = create(client, "ООО «Лютик»")
    ask = client.get(f"{URL}/{kept['id']}/merge", params={"other": customer["id"]})
    ok(client.post(f"{URL}/{kept['id']}/merge", json={"other": customer["id"], "token": ask.json()["question"]["token"]}))
    assert card_of(client, PROJECT)[f"{kind}_id"] not in (None, before)


def saved_for_another(client, sessions, customer, good, kind):
    """На проекте уже другой заказчик, карточку просто сохранили — ссылки прежнего сняты, печать та же и у отправок без снимка."""
    _sorted_all(client, customer, kind)
    with sessions() as session:
        session.execute(update(ShipmentRow).where(ShipmentRow.inherited_fields != "").values(delivery_snapshot_at=None))
        session.execute(update(FinishedGoodRow).values(customer="Другой заказчик"))
        session.commit()
    assert card_of(client, PROJECT)[f"{kind}_id"]
    assert save_card(client, PROJECT, version=card_of(client, PROJECT)["version"], note="комментарий").status_code == 200
    assert card_of(client, PROJECT)[f"{kind}_id"] is None


def left_with_a_record(client, sessions, customer, kind):
    """Уехали со ссылкой на запись, текст которой с тех пор другой."""
    record = _added(client, customer, kind)
    with sessions() as session:
        session.execute(update(ShipmentRow).where(getattr(ShipmentRow, {"address": "shipping_point", "contact": "contact"}[kind]) != "").values(
            **{f"{kind}_id": UUID(record["id"]), "customer_id": UUID(customer["id"])}))
        session.commit()


def unship(client, sessions, customer, good, kind):
    """Отгрузку откатили: ссылка снята, отправка снова в работе — с прежним текстом."""
    with sessions() as session:
        ids = list(session.scalars(select(ShipmentRow.id).where(ShipmentRow.status.in_(("Отгружена", "Закрыта")))))
    for shipment_id in ids:
        version = shipment_of(client, str(shipment_id))["version"]
        answer = client.post(f"/api/shipping/shipments/{shipment_id}/unship", json={"version": version, "reason": "по ошибке"})
        assert answer.status_code == 200, answer.text


# (действие, функции `WRITERS`, через которые оно пишет)
DIRECTORY_WRITERS = ((edit_record, "_follow_record"), (pick, "_set_project_addressee"), (project_ship, "_set_project_addressee"),
                     (settle, "_decide"), (undo, "return_value"), (name_taken_off, "let_records_go"),
                     (saved_for_another, "let_records_go"), (merged_with_another, "_carry_references"), (unship, "rollback_shipped"))


@pytest.mark.parametrize("kind", ["address", "contact"])
@pytest.mark.parametrize("writer", [names[0] for names in DIRECTORY_WRITERS], ids=lambda writer: writer.__name__)
def test_paper_prints_the_same_after_the_directory(shelf, writer, kind):
    client, sessions, customer, good, cells = shelf
    if writer is unship:
        left_with_a_record(client, sessions, customer, kind)
        cells = {cell: shipment_id for cell, shipment_id in cells.items() if cell[0] != "Упакована"}
    before = printed(sessions, cells)
    # Проверка самой проверки: без снимка пустое печатается из карточки, со снимком — пустым.
    assert {before[(status, False, field, False)][{"shipping_point": "address"}.get(field, field)] == before[(status, True, field, False)][
        {"shipping_point": "address"}.get(field, field)] for status, _, field, _ in cells if field in ("shipping_point", "contact")} == {False}
    writer(client, sessions, customer, good, kind)
    after = printed(sessions, cells)
    changed = [cell for cell in cells if after[cell] != before[cell]]
    assert not changed, f"изменилась печать, клеток: {len(changed)} из {len(cells)}: {changed[:4]}"


@pytest.mark.parametrize("kind", ["address", "contact"])
def test_sorting_and_undo_leave_no_trace_on_paper_shipments(shelf, kind):
    """Разбор и возврат отправку на бумаге не трогают: ни ссылки, ни отметки, ни текста — только снимок там, где его не было."""
    client, sessions, customer, _good, _cells = shelf
    columns = [column for column in ShipmentRow.__table__.columns if column.key not in ("version", "delivery_snapshot_at", "inherited_fields")]

    def kept(where):
        with sessions() as session:
            return session.execute(select(*columns).where(where).order_by(ShipmentRow.number)).all()

    with_snapshot = ShipmentRow.inherited_fields == ""
    before = kept(ShipmentRow.delivery_snapshot_at.is_not(None))
    with sessions() as session:
        ids = list(session.scalars(select(ShipmentRow.id).where(with_snapshot, ShipmentRow.delivery_snapshot_at.is_not(None))))
    customer = _sorted_all(client, customer, kind)
    assert kept(ShipmentRow.id.in_(ids)) == before
    with sessions() as session:
        assert session.scalar(select(ShipmentRow.id).where(ShipmentRow.address_id.is_not(None) | ShipmentRow.contact_id.is_not(None))) is None
    for item in [item for item in customer["sorted"] if item["kind"] == kind]:
        customer = ok(sort(client, customer, item, "return"))
    assert kept(ShipmentRow.id.in_(ids)) == before


def test_the_snapshot_is_taken_once(shelf):
    client, sessions, customer, good, _cells = shelf

    def stamps():
        with sessions() as session:
            return session.execute(select(ShipmentRow.id, ShipmentRow.version, ShipmentRow.delivery_snapshot_at).where(
                ShipmentRow.number.like("ОТГ-К-%")).order_by(ShipmentRow.number)).all()

    settle(client, sessions, customer, good, "address")
    once = stamps()
    assert all(stamp is not None for _, _, stamp in once)
    pick(client, sessions, customer, good, "contact")
    assert stamps() == once


def test_a_cancelled_shipment_and_one_not_on_paper_get_no_snapshot(shelf):
    client, sessions, customer, good, _cells = shelf
    with sessions() as session:
        session.execute(update(ShipmentRow).values(status="Отменена", delivery_snapshot_at=None))
        session.commit()
    settle(client, sessions, customer, good, "address")
    with sessions() as session:
        assert session.scalar(select(ShipmentRow.id).where(ShipmentRow.delivery_snapshot_at.is_not(None))) is None
        assert session.get(ProjectAddresseeRow, PROJECT).address_id is not None and session.scalar(select(FinishedGoodRow.id))
