"""Чей замер в файле — по его имени (обход 26.12.2026; правило — координатор 27.12). Три ответа, одно правило:

- СВОЁ — имя содержит обозначение этого изделия в любом написании: заводской номер, проект + изделие + k, изделие + k, КБ задания + k,
  номер ERP;
- ЧУЖОЕ (не записывается, подтверждением не обходится) — только бесспорное: номер другого изделия, которое есть в реестре (проверяется
  по изделиям с этим k, а не угадывается), стоит как на этикетке — k присоединён точкой («КБ1.5»), — после него в имени нет цифр, а
  своего номера нет;
- всё остальное — ВОПРОС: номера нет, названы двое, «КБ1.5-6», «КБ1 5», «КБ1 2-й замер», номер читается и как дата («КБ1.27.12.2026») или
  как число с единицей («401 точек»), рядом стоит номер другого проекта.

Обе стороны читаются одинаково, частями (`parts`): регистр, латинские двойники, «KB» = «КБ», разделители « », «_», «-», «/», «.» и
ведущие нули номера не меняют. Ничего не пишет."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlalchemy import or_, select

from app.modules.production.infrastructure import ProductionArchiveItemRow, ProductionSerialRow, ProductionTaskRow
from app.modules.production.traceability import default_designation, factory_project
from app.modules.warehouse.scan import RUSSIAN_LAYOUT_KEYS

OWN, OTHER, UNNAMED = "own", "other", "unnamed"
CONFIRM_CODE, OTHER_CODE = "file_item_unconfirmed", "file_of_other_item"

_LOOKALIKE = str.maketrans("ABCEHKMOPTXY", "АВСЕНКМОРТХУ")
_EXTENSION = re.compile(r"\.(?:s1p|s2p|csv|txt)$", re.IGNORECASE)
_PART = re.compile(r"[0-9A-ZА-Я]+")
_PROJECT = re.compile(r"\d+К")
_SEPARATED = re.compile(r"[\s_\-/.]*")
_END = re.compile(r"(\d+)[АБВ]")            # «КБ1.3А» — конец А изделия 3
# Единица после числа: «401 точек», «3 ГГц», «10 dBm» — это не номер (латиница — уже двойниками).
_UNIT = re.compile(r"ТОЧ|РОINТ|РТS?$|[КМГ]?ГЦ|[КМG]?НZ|ДБ|DВ|ШТ|РСS?$|ММ$|МИН$|СЕК$")
_KNOWN_LIMIT = 5000                         # изделий с одним из названных k: больше — имя не разбираем, спрашиваем


@dataclass(frozen=True)
class Part:
    text: str       # без ведущих нулей
    raw: str        # как в имени: «03» — месяц, «3» — номер
    before: str     # разделитель перед частью

    @property
    def number(self) -> int | None:
        return int(self.text) if self.text.isdigit() else None


def parts(text: str) -> list[Part]:
    """Имя или номер частями: «frx_591k.3-KB01/05» → FRХ 591К 3 КБ1 5."""
    folded = str(text or "").upper().translate(_LOOKALIKE).replace("Ё", "Е")
    folded = re.sub(r"К[БВ][\s_.\-]*0*(?=\d)", "КБ", folded)
    folded = re.sub(r"(?<=[0-9A-ZА-Я])(?=КБ\d)|(?<=\dК)(?=\d)", "\0", folded)   # «591К3КБ1.5»
    found, end = [], 0
    for match in _PART.finditer(folded):
        raw = match[0]
        found.append(Part(str(int(raw)) if raw.isdigit() else raw, raw, folded[end:match.start()].replace("\0", "")))
        end = match.end()
    return found


def _texts(text: str) -> tuple[str, ...]:
    return tuple(part.text for part in parts(text))


@dataclass(frozen=True)
class NamedItem:
    """Изделие реестра и всё, чем его называют. `kin` — из той же КБ, что и своё: его зовут и без проекта («КБ1.6»)."""
    label: str
    project: str = ""
    designation: str = ""
    kb: str = ""            # «КБ<n>» позиции задания: у обозначения заказчика файл называют и так
    k: int | None = None
    erp: str = ""
    kin: bool = True

    @property
    def spellings(self) -> frozenset[tuple[str, ...]]:
        found: set[tuple[str, ...]] = {_texts(self.erp)} if self.erp else set()
        if self.k is not None:
            for name in {self.designation, self.kb} - {""}:
                item = (*_texts(name), str(self.k))
                if self.project:
                    found.add((*_texts(self.project), *item))
                if self.kin:
                    found.add(item)
        return frozenset(one for one in found if len(one) > 1)


@dataclass(frozen=True)
class FileItem:
    """`named` — другие изделия, названные в имени (у чужого — чьё это; у вопроса — кто назван ещё)."""
    status: str
    named: tuple[str, ...] = field(default=())


def _dates(found: list[Part]) -> set[int]:
    """С каких частей начинается дата: 27.12.2026, 27_12_26, 2026-12-27, 27.12 (месяц двумя цифрами через точку)."""
    taken: set[int] = set()
    starts: set[int] = set()
    day = lambda part: part.number is not None and 1 <= part.number <= 31 and len(part.raw) <= 2  # noqa: E731
    month = lambda part: part.number is not None and 1 <= part.number <= 12 and len(part.raw) <= 2  # noqa: E731
    long_year = lambda part: part.number is not None and len(part.raw) == 4 and 2000 <= part.number <= 2099  # noqa: E731
    year = lambda part: long_year(part) or (part.number is not None and len(part.raw) == 2 and 20 <= part.number <= 39)  # noqa: E731
    for at in range(len(found) - 2):
        one, two, three = found[at:at + 3]
        if two.before == three.before and (day(one) and month(two) and year(three) or long_year(one) and month(two) and day(three)):
            taken |= {at, at + 1, at + 2}
            starts.add(at)
    for at in range(len(found) - 1):
        one, two = found[at:at + 2]
        if not taken & {at, at + 1} and two.before == "." and day(one) and month(two) and len(two.raw) == 2:
            starts.add(at)
    return starts


def _places(found: list[Part], spelling: tuple[str, ...]) -> list[tuple[int, int]]:
    """Где имя содержит написание целыми частями через обычные разделители («КБ1 (1)» — копия файла, а не изделие 1); k может стоять с
    буквой конца сборки («КБ1.3А»)."""
    texts, size, places = [part.text for part in found], len(spelling), []
    for at in range(len(texts) - size + 1):
        head, last = texts[at:at + size - 1], texts[at + size - 1]
        if any(not _SEPARATED.fullmatch(part.before) for part in found[at + 1:at + size]):
            continue
        if tuple(head) == spelling[:-1] and (last == spelling[-1] or (end := _END.fullmatch(last)) and str(int(end[1])) == spelling[-1]):
            places.append((at, at + size))
    return places


def _named_in(found: list[Part], own: NamedItem, others: Iterable[NamedItem]) -> FileItem:
    dates = _dates(found)
    units = {at for at in range(len(found) - 1) if found[at].number is not None and _UNIT.match(found[at + 1].text)}

    def places(item: NamedItem) -> set[tuple[int, int]]:
        return {place for spelling in item.spellings for place in _places(found, spelling)}
    mine = places(own)
    foreign = {item.label: spots for item in others if (spots := places(item))}
    every = {spot for spots in foreign.values() for spot in spots}
    inside = lambda spot, wider: any(low <= spot[0] and spot[1] <= high and (low, high) != spot for low, high in wider)  # noqa: E731
    # Короткое написание внутри длинного — часть длинного: «КБ1.3» в «831К.КБ1.3» называет изделие проекта 831К.
    own_spots = {spot for spot in mine if not inside(spot, every)}
    foreign = {label: kept for label, spots in foreign.items() if (kept := {spot for spot in spots if not inside(spot, mine)})}
    clear = lambda spot: spot[1] - 1 not in dates and spot[1] - 1 not in units  # noqa: E731
    if foreign:
        def certain(spot: tuple[int, int]) -> bool:
            k = found[spot[1] - 1]
            return (clear(spot) and k.before == "." and not k.raw.startswith("0")
                    and not any(char.isdigit() for part in found[spot[1]:] for char in part.raw))
        sure = [] if own_spots else sorted(label for label, spots in foreign.items() if any(map(certain, spots)))
        return FileItem(OTHER, tuple(sure)) if sure else FileItem(UNNAMED, tuple(sorted(foreign)))
    project = _texts(own.project)
    for low, high in own_spots:
        if not clear((low, high)):
            continue
        whole = bool(project) and tuple(part.text for part in found[low:high])[:len(project)] == project
        strangers = [at for at, part in enumerate(found) if not low <= at < high and _PROJECT.fullmatch(part.text)]
        if whole or not strangers:
            return FileItem(OWN)
    return FileItem(UNNAMED)


def _readings(file_name: str) -> list[list[Part]]:
    stem = _EXTENSION.sub("", str(file_name or "").strip())
    typed = [stem]
    if re.search(r"[А-ЯЁа-яё]", stem) and not re.search(r"[A-Za-z.]", stem):   # этикетка, набранная при русской раскладке
        typed.append(stem.upper().translate(RUSSIAN_LAYOUT_KEYS))
    return [parts(one) for one in typed]


def judge(file_name: str, own: NamedItem, others: Iterable[NamedItem]) -> FileItem:
    others = list(others)
    answers = [_named_in(found, own, others) for found in _readings(file_name)]
    return next((one for status in (OWN, OTHER) for one in answers if one.status == status), answers[0])


def _numbers(file_name: str) -> set[int]:
    """Числа имени — среди них k названного изделия."""
    return {int(found[1]) for reading in _readings(file_name) for part in reading
            if (found := re.fullmatch(r"(\d{1,6})[АБВ]?", part.text)) and int(found[1])}


def _erp_numbers(file_name: str) -> set[str]:
    """Номера изделий ERP в имени так, как их хранит реестр: «ПЗ-4-3» → «ПЗ-0004-0003»."""
    return {f"ПЗ-{int(reading[at + 1].text):04d}-{int(reading[at + 2].text):04d}" for reading in _readings(file_name) for at in range(len(reading) - 2)
            if reading[at].text == "ПЗ" and reading[at + 1].text.isdigit() and reading[at + 2].text.isdigit()}


def file_item(session, file_name: str, *, task, position: int) -> tuple[FileItem, str]:
    """(чей замер по имени файла, как назвать изделие, к которому его загружают). Реестр читается одним запросом по k и номерам
    ERP из имени, архивные номера — вторым; больше `_KNOWN_LIMIT` совпадений по k — не решаем, спрашиваем."""
    serial, own_task = ProductionSerialRow, factory_project(task.project)
    columns = (serial.id, serial.factory_number, serial.product_designation, serial.item_serial, serial.serial_number,
               serial.task_id, ProductionTaskRow.project, ProductionTaskRow.item)
    query = select(*columns).join(ProductionTaskRow, ProductionTaskRow.id == serial.task_id)
    mine = session.execute(query.where(serial.task_id == task.id, serial.position == position)).first()
    kb = default_designation(task.item) or ""

    def item(row, kin: bool) -> NamedItem:
        return NamedItem(label=row.factory_number or row.serial_number, project=factory_project(row.project), designation=row.product_designation or "",
                         kb=(default_designation(row.item) or "") if kin else "", k=row.item_serial, erp=row.serial_number, kin=kin)
    if mine is None:   # изделия ещё нет в реестре: назвать его можно только номером ERP
        own = NamedItem(label=f"{task.number}, № {position}", erp=f"{task.number}-{position:04d}")
        own_id, designation = None, ""
    else:
        own, own_id, designation = item(mine, True), mine.id, mine.product_designation or ""
    numbers, erp = _numbers(file_name), _erp_numbers(file_name)
    if not numbers:
        return judge(file_name, own, ()), own.label
    rows = session.execute(query.where(or_(serial.item_serial.in_(numbers), serial.serial_number.in_(erp))).limit(_KNOWN_LIMIT + 1)).all()
    archive = ProductionArchiveItemRow
    old = session.execute(select(archive.factory_number, archive.project, archive.product_designation, archive.item_serial)
                          .where(archive.item_serial.in_(numbers)).limit(_KNOWN_LIMIT + 1)).all()
    if len(rows) > _KNOWN_LIMIT or len(old) > _KNOWN_LIMIT:
        return FileItem(UNNAMED), own.label

    def kin(row) -> bool:
        """Та же КБ: это задание, то же обозначение или та же позиция проекта."""
        return row.task_id == task.id or factory_project(row.project) == own_task and (
            row.product_designation == designation if designation and row.product_designation else (default_designation(row.item) or "") == kb != "")
    others = [item(row, kin(row)) for row in rows if row.id != own_id]
    others += [NamedItem(label=row.factory_number, project=factory_project(row.project), designation=row.product_designation, k=row.item_serial,
                         kin=factory_project(row.project) == own_task and row.product_designation in (designation, kb)) for row in old]
    return judge(file_name, own, others), own.label


def other_item_text(file_name: str, named: Iterable[str], chosen: str) -> str:
    theirs = ", ".join(named)
    return (f"Файл «{file_name}» — замер изделия {theirs}, а вы загружаете его в {chosen}. "
            f"Переименуйте файл или загрузите его в {theirs}")


def unnamed_text(file_name: str, chosen: str, named: Iterable[str] = ()) -> str:
    theirs = ", ".join(named)
    what = f"можно прочитать и номер {theirs}" if theirs else "нет однозначного номера изделия"
    return f"В имени файла «{file_name}» {what} — подтвердите, что это замер {chosen}"


REFRESH = "Если галочки подтверждения нет — обновите страницу (F5)"
