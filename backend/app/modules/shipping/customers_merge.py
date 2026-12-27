"""«Объединить с …»: две карточки одной организации становятся одной. Остаётся открытая, вторая уходит в архив насовсем.

ЧТО ПЕРЕХОДИТ — В ОСТАЮЩУЮСЯ КАРТОЧКУ: адреса, получатели, накопленное с решениями, названия, проекты, отправки и реквизиты, которых
у неё нет. Одна запись из двух — только когда текст тот же (`customers_proposals.equal_text`); похожие остаются двумя.

ЗАПИСИ КОПИРУЮТСЯ, А НЕ ПЕРЕВЕШИВАЮТСЯ: на адрес второй карточки ссылается бумага, и ключ базы держит адрес, получателя и заказчика
отправки вместе. Поэтому вторая карточка остаётся снимком на день объединения, бумага — до знака прежней, а карточки проектов, доставка
КБ и неупакованные отправки переходят на записи остающейся (`_carry_references`): дальше они идут за её правкой.

ВТОРАЯ КАРТОЧКА БОЛЬШЕ НИЧЬЯ: её названия у остающейся, а ключ — метка с номером остающейся (`customers_infrastructure.MERGED`). По
этой строке, а не по журналу, её не находит ни одно название и ИНН, её не вернуть и не объединить снова, а отправки на бумаге видны у
остающейся (`successor`).

ВОПРОС — ТОТ ЖЕ РАСЧЁТ БЕЗ ЗАПИСИ: `merge_question` проделывает всё под теми же замками и откатывает. Нажатие присылает отпечаток
вопроса (`token`): изменилось с тех пор что-нибудь из перечисленного — отказ и новый вопрос, а не молчаливая разница."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Collection, Sequence
from dataclasses import asdict, dataclass, replace
from typing import Any
from uuid import UUID

from .application import ConcurrentShippingUpdate, ShippingConflict, UnitOfWork
from .customers import CustomerSummary, comment_text
from .customers_application import (
    ADDED, ADDRESS, CARRIER, COLUMN, CONTACT, By, _apply, _audit, _checked_notice, _customer, _few, _joined, _label, _Reach, _set_archived, _value_text,
)
from .customers_infrastructure import merged_key
from .customers_proposals import equal_text
from .customers_references import KINDS, TAKEN
from .domain import MARKS, DeliveryTerms, ShippingValidationError

FILLS = {ADDRESS: ("consignee", "comment"), CONTACT: ()}  # чего у совпавшей записи нет, берётся у второй
OWN_WORDS = {"consignee": "грузополучатель адреса", "comment": "комментарий адреса", "address_id": "адрес получателя"}
REQUISITES = {"inn": "ИНН", "kpp": "КПП", "default_terms": "способ доставки", "default_carrier": "ТК по умолчанию", "comment": "комментарий"}


@dataclass(frozen=True)
class MergeQuestion:
    """Что перейдёт из второй карточки (`source_*`) в остающуюся; `same_*` — станет одной записью с имеющейся. `carriers` — накопленные
    ТК, разобранные и нет; `unsorted` — неразобранные адреса и получатели."""

    source_id: str
    source_name: str
    target_name: str
    addresses: tuple[str, ...]
    same_addresses: tuple[str, ...]
    contacts: tuple[str, ...]
    same_contacts: tuple[str, ...]
    carriers: tuple[str, ...]
    same_carriers: tuple[str, ...]
    unsorted: tuple[str, ...]
    same_unsorted: tuple[str, ...]
    names: tuple[str, ...]
    projects: tuple[str, ...]
    shipments: tuple[str, ...]
    paper: int  # сколько из них упаковано, уехало или закрыто: на них не меняется ничего
    requisites: tuple[str, ...]  # что впишется в остающуюся
    stays: tuple[str, ...]  # своё у остающейся есть: у второй останется в архиве
    notice: str
    token: str = ""


def merge_question(target_id: UUID, source_id: UUID, by: By, uow: UnitOfWork) -> MergeQuestion:
    """Что перейдёт, если объединить, — или отказ с причиной. Не записывает ничего: без `commit` операция откатывается целиком."""
    with uow:
        return _merge(uow, target_id, source_id, by)


def merge_customers(target_id: UUID, source_id: UUID, token: str, by: By, uow: UnitOfWork) -> tuple[CustomerSummary, CustomerSummary]:
    """Объединить: (остающаяся, архивная). `token` — отпечаток вопроса, на который ответил человек."""
    with uow:
        question = _merge(uow, target_id, source_id, by)
        if question.token != token:
            raise ConcurrentShippingUpdate("Карточки изменились, пока вы читали: проверьте, что переходит, и нажмите ещё раз")
        uow.customers.flush()
        result = uow.customers.summary(target_id), uow.customers.summary(source_id)
        uow.commit()
        return replace(result[0], notice=question.notice), result[1]


def _merge(uow: UnitOfWork, target_id: UUID, source_id: UUID, by: By) -> MergeQuestion:
    if target_id == source_id:
        raise ShippingValidationError("Это та же карточка: выберите другую")
    customers = uow.customers

    def pick() -> tuple[set[str], set[str | None]]:
        (keys, inn), (other, number) = customers.known_as(target_id), customers.known_as(source_id)
        return keys | other, {inn, number}

    def held() -> set[str]:
        """Проекты, на которых написан уже другой, а записаны они за второй или берут её адреса."""
        mine = customers.record_ids(source_id)
        return {*customers.linked(source_id), *(project for text in uow.references.everywhere() if {text.address_id, text.contact_id} & mine
                                                for project in text.projects)}

    reach = _Reach(uow, pick, held)
    customers.lock_values(target_id, source_id)
    # Замки — по порядку номеров: встречное объединение (эта в ту) не ждёт по кругу.
    rows = {customer_id: _customer(uow, customer_id) for customer_id in sorted((target_id, source_id))}
    customers.read_again()
    target, source = rows[target_id], rows[source_id]
    if target.inn and source.inn and target.inn != source.inn:
        raise ShippingConflict(f"У карточек разные ИНН: «{target.name}» — {target.inn}, «{source.name}» — {source.inn}. Это разные организации")
    reach.before(by.now)
    directory = customers.loaded()
    stood = {side.id: dict(directory.standing.get(side.id, {})) for side in (target, source)}
    seen = {side.id: _shipments_at(customers, directory, side.id) for side in (target, source)}
    versions = _versions(customers, target, source)

    addresses = _carry_records(uow, ADDRESS, source, target, by, {})
    contacts = _carry_records(uow, CONTACT, source, target, by, addresses.ids)
    was = {name: getattr(target, name) for name in REQUISITES}
    values = _carry_values(uow, source, target, addresses.ids | contacts.ids, addresses.copied | contacts.copied, takes_carrier=not target.default_carrier)
    holders = _carry_references(uow, source, target, addresses.ids | contacts.ids, values, by)
    names = customers.give_names(source, target)
    links = {}
    for project in customers.linked(source.id):
        former = customers.moved_from(project)
        links[project] = str(former.id) if former is not None else None
        # У кого проект забрали ещё раньше, помнит и новая связь: отмена «это тот же, что …» вернёт его туда же.
        customers.link_project(project, target, by.now, moved_from=former if former is not None and former is not target else source)

    source.archived_at, source.name_key, source.version = by.now, merged_key(target.id), source.version + 1
    customers.flush()  # ИНН свободен раньше, чем его получит остающаяся: у действующих он один
    changed, stays = _take_requisites(source, target)
    target.version += 1
    customers.flush()
    for row in values.setters:  # ТК поставило накопленное — его возврат её и снимет
        row.sets_carrier = bool(target.default_carrier) and target.default_carrier != was["default_carrier"]
    reach.stood = {project: target if holder is source else holder for project, holder in reach.stood.items()}
    known = {row.id for row in customers.all_values(target.id)}
    _count, told = reach.settle(target, by)
    customers.gather(target, by.now)
    for row in customers.all_values(target.id):  # с проектами собралось и вписанное в них, чего не было ни у одной из двух
        if row.id not in known:
            if row.kind == CARRIER:
                values.carriers += (_value_text(row),)
            else:
                values.unsorted += (_value_text(row),)
    directory = customers.loaded()
    projects, shipments = _all_came(customers, directory, target, stood, seen)
    working = {text.shipment_id for text in uow.references.everywhere() if text.place == "shipment" and not text.on_paper}
    question = MergeQuestion(
        source_id=str(source.id), source_name=source.name, target_name=target.name, addresses=addresses.moved, same_addresses=addresses.same,
        contacts=contacts.moved, same_contacts=contacts.same, carriers=values.carriers, same_carriers=values.same_carriers,
        unsorted=values.unsorted, same_unsorted=values.same_unsorted, names=tuple(names), projects=projects,
        shipments=tuple(item.number for item in shipments), paper=sum(item.id not in working for item in shipments),
        requisites=tuple(REQUISITES[name] for name in REQUISITES if f"after_{name}" in changed), stays=(*stays, *addresses.stays, *contacts.stays),
        notice=_joined(_checked_notice({}, changed), told))
    _journal(uow, source, target, by, question, changed, {
        "from": str(source.id), "to": str(target.id), "addresses": _texts(addresses.ids), "contacts": _texts(contacts.ids), "values": _texts(values.ids),
        "restored": addresses.restored + contacts.restored, "filled": addresses.filled + contacts.filled, "main": addresses.main + contacts.main,
        "values_before": values.before, "names": names, "projects": links, "holders": holders, "shipments": [str(item.id) for item in shipments]})
    return replace(question, token=_print(question, versions))


def _texts(ids: dict[UUID, UUID]) -> dict[str, str]:
    return {str(old): str(new) for old, new in ids.items()}


def _versions(customers: Any, *sides: Any) -> list:
    """Версии всего, о чём спрашивают: счётчик применений их не двигает — новое применение вопроса не меняет."""
    return [[str(side.id), side.version, *([str(row.id), row.version] for row in (
        *customers.records(ADDRESS, side.id), *customers.records(CONTACT, side.id), *customers.all_values(side.id)))] for side in sides]


def _print(question: MergeQuestion, versions: list) -> str:
    return hashlib.sha256(json.dumps([asdict(question), versions], ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _shipments_at(customers: Any, directory: Any, customer_id: UUID) -> dict[UUID, Any]:
    return {item.id: item for item in customers.shipments_read() if customer_id in directory.shipment_places(item)}


# ------------------------------------------------------------------ записи

class _Carried:
    """Записи одного вида: номер у второй карточки → номер у остающейся — и что при этом случилось."""

    def __init__(self) -> None:
        self.ids: dict[UUID, UUID] = {}
        self.copied: set[UUID] = set()
        self.moved: tuple[str, ...] = ()
        self.same: tuple[str, ...] = ()
        self.restored: list[str] = []
        self.filled: list[dict] = []
        self.main: list[str] = []
        self.stays: tuple[str, ...] = ()


def _one(kind: str, mine: Any, theirs: Any) -> bool:
    """Тот же адрес или тот же человек: равен текст, а у человека — и телефон. Похожее — не то же."""
    if kind == ADDRESS:
        return equal_text(mine.text, theirs.text)
    return equal_text(mine.person, theirs.person) and equal_text(mine.phone, theirs.phone)


def _carry_records(uow: UnitOfWork, kind: str, source: Any, target: Any, by: By, places: dict[UUID, UUID]) -> _Carried:
    """`places` — куда перешли адреса: получатель остаётся при своём."""
    customers, result = uow.customers, _Carried()
    own, coming = customers.records(kind, target.id), customers.records(kind, source.id)
    main = any(row.is_main for row in own)
    own.sort(key=lambda row: row.archived_at is not None)  # одинаковых бывает две — действующая и в архиве: берётся действующая
    for row in coming:
        live = row.archived_at is None
        twin = next((item for item in own if _one(kind, item, row)), None)
        close = next((item for item in own if live and item.archived_at is None and item.key == row.key and not _one(kind, item, row)), None)
        if close is not None:  # двух действующих с одним ключом база не держит, а решить, одно ли это, программа не вправе
            raise ShippingConflict(f"{'Адреса' if kind == ADDRESS else 'Получатели'} «{_label(kind, close)}» и «{_label(kind, row)}» отличаются только знаками: "
                                   "исправьте в одной из карточек и объедините снова")
        extra = {"address_id": places.get(row.address_id)} if kind == CONTACT else {}
        if twin is None:
            kept = customers.copy_to(row, target, is_main=False, **extra)
            result.copied.add(kept.id)
            if live:
                result.moved += (_label(kind, row),)
        else:
            kept = twin
            _join_twin(uow, kind, row, twin, extra, by, result)
            if live:
                result.same += (_label(kind, twin),)
        result.ids[row.id] = kept.id
        if row.is_main and not main:  # основная остающейся остаётся основной; своей нет — основной становится перешедшая
            kept.is_main = True
            kept.version += twin is not None
            result.main.append(str(kept.id))
        customers.flush()
    return result


def _join_twin(uow: UnitOfWork, kind: str, row: Any, twin: Any, extra: dict, by: By, result: _Carried) -> None:
    """Запись уже есть: пустое в ней заполняется, вписанное не меняется. Убранная в архив возвращается, раз у второй она действует."""
    if row.archived_at is None and twin.archived_at is not None:
        _set_archived(twin, False, by)
        result.restored.append(str(twin.id))
        if kind == CONTACT and twin.address_id is not None and uow.customers.record(ADDRESS, twin.customer_id, twin.address_id).archived_at is not None:
            twin.address_id = None
    values = {name: getattr(row, name) for name in FILLS[kind]} | (extra if row.archived_at is None else {})
    result.stays += tuple(f"{OWN_WORDS[name]} «{_label(kind, twin)}»: {_place(uow, value) if name == 'address_id' else value}" for name, value in values.items()
                          if value and getattr(twin, name) and value != getattr(twin, name))
    filled = _apply(twin, {name: value for name, value in values.items() if value and not getattr(twin, name)})
    if filled:
        twin.version += 1
        result.filled.append({"id": str(twin.id), **filled})


def _place(uow: UnitOfWork, address_id: UUID) -> str:
    return uow.customers.record_by_id(ADDRESS, address_id).text


# ------------------------------------------------------------------ накопленное

class _Values:
    def __init__(self) -> None:
        self.ids: dict[UUID, UUID] = {}
        self.marks: dict[UUID, UUID] = {}  # чьим решением стоит ссылка: только там, где решение то же
        self.before: dict[str, list] = {}
        self.setters: list[Any] = []
        self.carriers: tuple[str, ...] = ()
        self.same_carriers: tuple[str, ...] = ()
        self.unsorted: tuple[str, ...] = ()
        self.same_unsorted: tuple[str, ...] = ()


def _carry_values(uow: UnitOfWork, source: Any, target: Any, ids: dict[UUID, UUID], copied: set[UUID], *, takes_carrier: bool) -> _Values:
    """Накопленное — вместе с решениями. То же значение есть у обеих — применения складываются (точный счёт потом задаёт `gather`), а
    решено остаётся так, как решили в остающейся; не решали — как во второй. `copied` — записи, снятые со второй карточки: версия у них та
    же, поэтому возврат решения уберёт и такую запись, если её не меняли; запись, которая была и без него, он не тронет."""
    customers, result = uow.customers, _Values()
    own = {(row.kind, row.key): row for row in customers.all_values(target.id)}
    for row in customers.all_values(source.id):
        twin, carrier, waiting = own.get((row.kind, row.key)), row.kind == CARRIER, row.decision is None
        record = ids.get(row.address_id or row.contact_id)
        decided = {"decision": row.decision, "decided_at": row.decided_at, "decided_by": row.decided_by, "sets_carrier": False,
                   "record_version": row.record_version if record in copied else None,
                   "address_id": record if row.kind == ADDRESS else None, "contact_id": record if row.kind == CONTACT else None}
        if twin is None:
            kept = customers.copy_to(row, target, **decided)
        else:
            kept = twin
            result.before[str(twin.id)] = [twin.uses, twin.last_project, twin.last_used_at.isoformat(), twin.value, twin.extra, twin.decision]
            twin.uses += row.uses
            if row.last_used_at.replace(tzinfo=None) > twin.last_used_at.replace(tzinfo=None):
                twin.last_used_at, twin.last_project = row.last_used_at, row.last_project
            if twin.decision is None and not waiting and equal_text(twin.value, row.value) and equal_text(twin.extra, row.extra):
                _apply(twin, decided)
                twin.version += 1
        result.ids[row.id] = kept.id
        if record is not None and record in (kept.address_id, kept.contact_id):
            result.marks[row.id] = kept.id
        if row.sets_carrier and takes_carrier and kept.decision == ADDED:
            result.setters.append(kept)
        text = _value_text(row)
        if carrier and twin is None:
            result.carriers += (text,)
        elif carrier:
            result.same_carriers += (text,)
        elif waiting and twin is None:
            result.unsorted += (text,)
        elif waiting:
            result.same_unsorted += (text,)
        customers.flush()
    return result


# ------------------------------------------------------------------ кто берёт адрес и получателя

def _carry_references(uow: UnitOfWork, source: Any, target: Any, ids: dict[UUID, UUID], values: _Values, by: By) -> list[dict]:
    """Карточки проектов, доставка КБ и отправки не на бумаге — на записи остающейся; ни текст, ни версия не меняются. Кто выбрал запись —
    человек, разбор или карточка проекта, — остаётся известно: отметка разбора переходит вместе с решением, взятое из карточки
    отправка снова пишет в свой журнал (`taken_from_card`). Бумага — до знака прежняя, снимок ей не нужен: печатается тот же текст."""
    done = []
    for text in uow.references.everywhere():
        columns = [column for column in KINDS if getattr(text, column) in ids]
        if not columns or text.on_paper:
            continue
        holder = uow.shipments.get(text.shipment_id) if text.place == "shipment" else uow.addressees.get(text.project) if text.place == "card" \
            else uow.item_addressees.get(text.project, text.item_index)
        taken = uow.customers.taken_from_card(text.shipment_id) if text.place == "shipment" else {}
        was = {name: getattr(holder, name) for column in columns for name in (column, MARKS[column])}
        for column in columns:
            uow.references.release(text, column)
        for column in columns:
            mark = was[MARKS[column]]
            uow.references.refer(text, column, ids[was[column]], target.id, values.marks.get(mark, mark))
        done.append({"place": text.place, "project": text.project, **({"item_index": text.item_index} if text.place == "item" else {}),
                     **({"shipment": str(text.shipment_id)} if text.place == "shipment" else {}), **{name: str(value) for name, value in was.items() if value}})
        ours = {column: str(ids[was[column]]) for column in columns if taken.get(column) == str(was[column])}
        if text.place == "shipment":
            _audit(uow, text.shipment_id, "shipping.head_customer_merged", by, {"project": text.project, "customer": target.name, "moved_from": source.name, TAKEN: ours})
    return done


# ------------------------------------------------------------------ реквизиты

def _take_requisites(source: Any, target: Any) -> tuple[dict, tuple[str, ...]]:
    """(«было / стало» остающейся, что у второй своё): вписанное не меняется, пустое берётся у второй. ТК при самовывозе не бывает. Сменились
    проверенные реквизиты — отметка «проверен» снята, как у всякой правки."""
    values = {"inn": target.inn or source.inn, "kpp": target.kpp or source.kpp}
    pickup = DeliveryTerms.PICKUP.value
    if source.default_terms and not target.default_terms and not (source.default_terms == pickup and target.default_carrier):
        values["default_terms"] = source.default_terms
    if source.default_carrier and not target.default_carrier and values.get("default_terms", target.default_terms) != pickup:
        values["default_carrier"] = source.default_carrier
    if source.comment and source.comment not in target.comment:
        try:
            values["comment"] = comment_text(f"{target.comment}\n{source.comment}")
        except ShippingValidationError:
            pass  # вместе не помещаются: комментарий второй останется в её карточке
    if target.verified_at is not None and (values["inn"], values["kpp"]) != (target.inn, target.kpp):
        values |= {"verified_at": None, "verified_by": ""}
    details = _apply(target, values)
    target.last_project = target.last_project or source.last_project
    target.upd_type = target.upd_type or source.upd_type
    stays = tuple(f"{title}: {getattr(source, name)}" if name != "default_terms" else title for name, title in REQUISITES.items()
                  if getattr(source, name) and getattr(source, name) != getattr(target, name) and not (name == "comment" and source.comment in target.comment))
    return details, stays


# ------------------------------------------------------------------ ничего не потерялось

def _all_came(customers: Any, directory: Any, target: Any, stood: dict[UUID, dict[str, str]], seen: dict[UUID, dict[UUID, Any]]) -> tuple[tuple[str, ...], list]:
    """(проекты, отправки), которые пришли. Всё, что стояло у любой из двух, обязано стоять у остающейся: на проекте вписан ИНН другой
    организации или название второй карточки подходит и тёзке — объединение увело бы их, и оно отказывает."""
    now, shown = directory.standing.get(target.id, {}), _shipments_at(customers, directory, target.id)
    before = {key: project for side in stood.values() for key, project in side.items()}
    lost = sorted(project for key, project in before.items() if key not in now)
    if lost:
        raise ShippingConflict(f"На проектах {_few(lost)} написана другая организация — другой ИНН, чем у «{target.name}»: после объединения "
                               "они остались бы без заказчика. Сначала отнесите их к своему заказчику")
    missing = {key: item for side in seen.values() for key, item in side.items() if key not in shown}
    if missing:
        raise ShippingConflict(f"Отправки {_few([item.number for item in missing.values()])} после объединения ушли бы от «{target.name}»: название на них "
                               "подходит другой организации или в нём другой ИНН. Сначала исправьте заказчика в этих отправках")
    return tuple(sorted(project for key, project in now.items() if key not in stood[target.id])), [
        item for key, item in shown.items() if key not in seen[target.id]]


def _journal(uow: UnitOfWork, source: Any, target: Any, by: By, question: MergeQuestion, changed: dict, ids: dict) -> None:
    """Событие — у обеих карточек. У остающейся — номера всего перешедшего и что было до этого: по ним объединение разбирают руками."""
    counts: Sequence[tuple[str, Collection]] = (
        ("адресов", question.addresses), ("получателей", question.contacts), ("перевозчиков", question.carriers), ("не разобрано", question.unsorted),
        ("названий", question.names), ("отправок", question.shipments),
        ("совпало записей", (*question.same_addresses, *question.same_contacts)))
    said = ", ".join(f"{word}: {len(rows)}" for word, rows in counts if rows)
    shared = {**({"value": said} if said else {}), **({"project": ", ".join(question.projects)} if question.projects else {})}
    _audit(uow, target.id, "shipping.customer_merged", by, {"customer": target.name, "moved_from": source.name, **shared, **changed, "ids": ids})
    _audit(uow, source.id, "shipping.customer_merged_away", by, {"customer": source.name, "moved_to": target.name, **shared})
