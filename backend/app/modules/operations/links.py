"""Where a notification leads (обход 08.12.2026, SHELL-10): the screen and its address parameters, and the words of the
link («Открыть 591К.3 в «Приёмке с производства»»).

A producer writes the place with the notification (`app.shared.notifications.place`); a notification without one — older
rows and producers that do not write it yet — gets the places its kind means. Either way the reader gets the first place
HE may open (review of #1316: «готова к получению» goes to the requester, an operator without «Комплектация» — the
kitting screen would answer «Нет доступа»); none — no link, the notification only informs.

Kind → who receives it (producer) → where it leads, first the reader may open:
- ship — storekeepers (`shipping_goods`) or the project manager (`shipping`) → «Приёмка с производства» (either key).
- absent — supply (`procurement` edit) → the project («Снабжение» → «Заказать недостающее» is its card's tab).
- ready — the requester (any level) and the site's masters → «Комплектация и выдача» by number; else «Мои заявки».
- arrival — storekeepers → «Комплектация и выдача» by project.
- status — the purchase line's initiator (any level) → «Мои заявки».
- nonconformity, quarantine, disposal — technologist (full levels) and/or supply → «Приёмка».
- digest — full levels → «Заявки» (old rows; new digests carry a link per part), error — full levels → «Системный журнал».
- equipment_setup — the assigned technician (`eqsetup`) → «Наладка оборудования».
- etk_setup_correction — technologist → «Техкарты проектов».
- production (arbiter) — the operator (`myops`) → «Задания».
- security — full levels → «Сотрудники». document, leave — the person → «Моя карточка», its tab.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from urllib.parse import parse_qsl

# Older notifications told the way in words: «Открыть: портал → Отгрузка → карточка проекта» — a screen that does not
# exist (SHELL-10). The link says it now; the line is not shown.
_PORTAL_LINE = re.compile(r"^\s*Открыть: портал\b.*$", re.MULTILINE)

FULL = "full"
# section → the access keys that open it (any one; `navigation.ts` NAV), () — everyone, FULL — full levels only.
SECTION_NEEDS: dict[str, tuple[str, ...] | str] = {
    "intake": ("shipping", "shipping_goods"),
    "kitting": ("fulfillment", "handout"),
    "receiving": ("receiving",),
    "stock": ("warehouse",),
    "myrequests": ("myrequests",),
    "requests": ("requests",),
    "procurement": ("procurement",),
    "equipmentsetup": ("eqsetup",),
    "techcards": ("techcards",),
    "projects": ("projects",),
    "myops": ("myops",),
    "quality": ("quality",),
    "staff": FULL,
    "card": (),
    "operations": ("operations",),
}

# The screen in the prepositional case, as the link says it: «Открыть … в «Приёмке с производства»».
_WHERE = {
    "intake": "«Приёмке с производства»",
    "kitting": "«Комплектации и выдаче»",
    "receiving": "«Приёмке»",
    "stock": "«Складе»",
    "myrequests": "«Моих заявках»",
    "requests": "«Заявках»",
    "procurement": "«Снабжении»",
    "equipmentsetup": "«Наладке оборудования»",
    "techcards": "«Техкартах проектов»",
    "projects": "«Проектах»",
    "myops": "«Заданиях»",
    "quality": "«ОТК»",
    "staff": "«Сотрудниках»",
    "card": "«Моей карточке»",
    "operations": "«Системном журнале»",
}

# kind → candidates: (section, the parameter that takes the notification's number, fixed parameters), first allowed wins.
Candidate = tuple[str, str | None, dict[str, str]]
_BY_KIND: dict[str, tuple[Candidate, ...]] = {
    "absent": (("projects", None, {}),),
    "ready": (("kitting", "q", {}), ("myrequests", None, {})),
    "arrival": (("kitting", "q", {}),),
    "status": (("myrequests", None, {}),),
    "nonconformity": (("receiving", None, {}),),
    "quarantine": (("receiving", None, {}),),
    "disposal": (("receiving", None, {}),),
    "digest": (("requests", None, {}),),
    "equipment_setup": (("equipmentsetup", None, {}),),
    "etk_setup_correction": (("techcards", None, {}),),
    "production": (("myops", None, {}),),
    "security": (("staff", None, {}),),
    "document": (("card", None, {"tab": "documents"}),),
    "leave": (("card", None, {"tab": "leave"}),),
    "error": (("operations", None, {}),),
}

Allowed = Callable[[tuple[str, ...] | str], bool]


def decode(link: str | None) -> dict[str, str] | None:
    pairs = dict(parse_qsl(str(link or ""), keep_blank_values=False))
    return pairs if pairs.get("section") else None


def _shipment(reference: str) -> dict[str, str]:
    """A shipment is named «591К.3 · КБ3 · PL591К.3-1»: its PL number opens its card in the journal; without one — the
    project, the first part."""
    parts = [part.strip() for part in str(reference or "").split(" · ") if part.strip()]
    number = next((part for part in parts if part.upper().startswith("PL")), "")
    if number:
        return {"section": "intake", "tab": "journal", "q": number}
    return {"section": "intake", "view": "board", **({"q": parts[0]} if parts else {})}


def by_kind(kind: str, reference: str) -> list[dict[str, str]]:
    kind = str(kind or "").strip().lower()
    if kind == "ship":
        return [_shipment(reference)]
    reference = str(reference or "").strip()
    return [{"section": section, **fixed, **({number: reference} if number and reference else {})}
            for section, number, fixed in _BY_KIND.get(kind, ())]


def shown_body(body: str) -> str:
    return _PORTAL_LINE.sub("", str(body or "")).strip()


def notification_place(kind: str, reference: str, link: str | None, allowed: Allowed = lambda needs: True) -> dict | None:
    """{"section", "params", "label"} — the first place the reader may open; None — the notification only informs."""
    for pairs in [*filter(None, [decode(link)]), *by_kind(kind, reference)]:
        section = pairs.get("section", "")
        # A section this table does not know is not offered: nobody can say who may open it (review of #1316).
        if section not in SECTION_NEEDS or not allowed(SECTION_NEEDS[section]):
            continue
        params = {key: value for key, value in pairs.items() if key != "section"}
        target = params.get("q") or params.get("project") or ""
        where = _WHERE.get(section)
        label = " ".join(part for part in ("Открыть", target, f"в {where}" if where else "") if part)
        return {"section": section, "params": params, "label": label}
    return None
