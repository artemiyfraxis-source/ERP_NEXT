"""Чей замер в файле — по его имени (обход 26.12.2026, координатор 27.12): файл, имя которого однозначно называет другое изделие,
к этому изделию не записывается; имя без номера (как назвал прибор, дата) — только когда человек подтвердил, чей это замер.

Имя судится мягко в пользу своего изделия (номер целиком, хвост «КБ1.5» без номера проекта — как «Замеры партии») и строго против
чужого: чужое — только полный номер «…КБ1.6» (с проектом или без), «FRX.<проект>.<изделие>.<k>» или «ПЗ-0004-0003». Дата после КБ
(«КБ1.27.12.2026»), номер без проекта у чужой добавки, два изделия в имени — не доказательство: спрашиваем. Ничего не пишет."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.modules.warehouse.scan import RUSSIAN_LAYOUT_KEYS

OWN, OTHER, UNNAMED = "own", "other", "unnamed"
CONFIRM_CODE, OTHER_CODE = "file_item_unconfirmed", "file_of_other_item"

_LOOKALIKE = str.maketrans("ABCEHKMOPTXY", "АВСЕНКМОРТХУ")
_EXTENSION = re.compile(r"\.(?:s1p|s2p|csv|txt)$", re.IGNORECASE)
_PROJECT = r"\d+К(?:\.\d+)?"
_NOT_INSIDE = r"(?<![0-9А-ЯA-Z])"
# После k — конец номера: сторона «А»/«Б» или разделитель, но не ещё цифры и не слово («КБ1.6ГГЦ» — не изделие).
_TAIL_END = r"(?:[АБВ])?(?![0-9А-ЯA-Z])"
_WITH_PROJECT = re.compile(rf"{_NOT_INSIDE}(?:FRХ[. ]?)?({_PROJECT})[. \-]*(КБ\d+)[. ](\d+){_TAIL_END}")
_BARE = re.compile(rf"{_NOT_INSIDE}(КБ\d+)\.(\d+){_TAIL_END}(?!\.\d)")
_FACTORY = re.compile(rf"{_NOT_INSIDE}FRХ\.({_PROJECT})\.([^ .]*[^0-9. ][^ .]*)\.(\d+){_TAIL_END}")
_ERP = re.compile(rf"{_NOT_INSIDE}(ПЗ-\d+)-(\d+)(?!\d)")
_ANY_PROJECT = re.compile(rf"(?<![0-9А-ЯA-Z])({_PROJECT})(?![0-9А-ЯA-Z])")
_OWN_TAIL = re.compile(r"(?:^|\.)(КБ\d+)\.(\d+)$")


def name_key(text: str) -> str:
    """Тот же ключ, что `numberKey` экрана: регистр, латинские двойники («KB1» → «КБ1»), пробелы и подчёркивания — одно."""
    folded = str(text or "").upper().translate(_LOOKALIKE).replace("Ё", "Е")
    return re.sub(r"КВ(?=\d)", "КБ", re.sub(r"[\s_]+", " ", folded)).strip()


def _stems(file_name: str) -> list[str]:
    stem = _EXTENSION.sub("", str(file_name or "").strip())
    typed = [stem]
    if re.search(r"[А-ЯЁа-яё]", stem) and not re.search(r"[A-Za-z.]", stem):   # этикетка, набранная при русской раскладке
        typed.append(stem.upper().translate(RUSSIAN_LAYOUT_KEYS))
    return [name_key(one) for one in typed]


def _contains(stem: str, needle: str) -> bool:
    """Номер стоит в имени целиком: «КБ1.5» не находится в «КБ1.50»."""
    return bool(needle) and re.search(rf"(?<![0-9А-ЯA-Z]){re.escape(needle)}(?!\d)", stem) is not None


@dataclass(frozen=True)
class FileItem:
    """`status` — own / other / unnamed; `named` — какие ещё изделия названы в имени (у чужого и у имени с двумя)."""
    status: str
    named: str = ""


def _split_factory(number: str) -> tuple[str, str, int] | None:
    found = _FACTORY.fullmatch(name_key(number))
    return (found[1], found[2], int(found[3])) if found else None


def _foreign(stem: str, own: tuple[str, str, int] | None, project: str, designation: str, erp: str) -> tuple[list[str], bool]:
    """(чужие изделия, названные в имени; названо ли своё или то, что от своего не отличить)."""
    others: list[str] = []
    own_seen = False
    def judge(named_project: str, item: str, k: int) -> None:
        nonlocal own_seen
        if own is not None:
            same_item = (item, k) == own[1:]
        elif item == designation or not designation:   # заводской номер ещё не выдан: k сверить не с чем
            same_item = True
        else:
            same_item = False
        same_project = not named_project or not project or named_project == project or project.startswith(f"{named_project}.")
        if same_item and same_project:
            own_seen = True
        else:
            others.append(".".join(part for part in (named_project, item, str(k)) if part))

    taken: list[tuple[int, int]] = []
    for pattern in (_FACTORY, _WITH_PROJECT):
        for found in pattern.finditer(stem):
            if not any(low < found.end() and found.start() < high for low, high in taken):
                taken.append(found.span())
                judge(found[1], found[2], int(found[3]))
    for found in _BARE.finditer(stem):
        if not any(low < found.end() and found.start() < high for low, high in taken):
            judge("", found[1], int(found[2]))
    for found in _ERP.finditer(stem):
        if found[0] == erp:
            own_seen = True
        else:
            others.append(found[0])
    return others, own_seen


def file_item(file_name: str, *, factory_number: str | None, serial_number: str, project: str = "", item: str = "") -> FileItem:
    """Чьё изделие называет имя файла: `factory_number` / `serial_number` — изделия, к которому замер загружают; `project` и
    `item` — его задания (для изделия, заводской номер которого ещё не выдан)."""
    own = _split_factory(factory_number or "")
    own_project = own[0] if own else name_key(project).replace(" ", "").rstrip(".")
    designation = own[1] if own else next(iter(re.findall(r"КБ\d+", name_key(item))), "")
    erp = name_key(serial_number)
    others: list[str] = []
    named = False
    for stem in _stems(file_name):
        full = _contains(stem, name_key(factory_number or "")) or _contains(stem, erp)
        tail = _OWN_TAIL.search(name_key(factory_number or ""))
        bare = bool(tail) and not _ANY_PROJECT.search(stem) and "FRХ" not in stem and _contains(stem, f"{tail[1]}.{tail[2]}")
        found, own_seen = _foreign(stem, own, own_project, designation, erp)
        exact = own is not None and any(
            (one[1], one[2], int(one[3])) == own for pattern in (_FACTORY, _WITH_PROJECT) for one in pattern.finditer(stem))
        if (full or bare or exact) and not found:
            return FileItem(OWN)
        others += found
        named = named or full or bare or own_seen
    if others and not named:
        return FileItem(OTHER, ", ".join(dict.fromkeys(others)))
    return FileItem(UNNAMED, ", ".join(dict.fromkeys(others)))


def other_item_text(file_name: str, named: str, chosen: str) -> str:
    return (f"Файл «{file_name}» — замер другого изделия: в имени {named}, а загружаете в {chosen}. Замер не записан. "
            f"Откройте изделие {named} или выберите файл изделия {chosen}; имя ошибочное — переименуйте файл")


def unnamed_text(file_name: str, chosen: str, named: str = "") -> str:
    what = f"названо и другое изделие ({named})" if named else "нет номера изделия"
    return f"В имени файла «{file_name}» {what} — подтвердите, что это замер {chosen}"
