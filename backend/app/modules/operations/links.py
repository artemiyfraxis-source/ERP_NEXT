"""Where a notification leads (обход 08.12.2026, SHELL-10): the screen and its address parameters, and the words of the
link («Открыть 591К.3 в «Приёмке с производства»»).

A producer writes the place with the notification (`app.shared.notifications.place`); a notification without one — older
rows and producers that do not write it yet — gets the place its kind always means, with its number as the search word.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qsl

# Older notifications told the way in words: «Открыть: портал → Отгрузка → карточка проекта» — a screen that does not
# exist (SHELL-10). The link says it now; the line is not shown.
_PORTAL_LINE = re.compile(r"^\s*Открыть: портал\b.*$", re.MULTILINE)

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

# kind → (section, the parameter that takes the notification's number, fixed parameters).
_BY_KIND: dict[str, tuple[str, str | None, dict[str, str]]] = {
    "ship": ("intake", "q", {}),
    "absent": ("kitting", "q", {}),
    "ready": ("kitting", "q", {}),
    "issue": ("kitting", "q", {}),
    "return": ("kitting", "q", {}),
    "arrival": ("kitting", "q", {}),
    "status": ("myrequests", None, {}),
    "nonconformity": ("receiving", None, {}),
    "quarantine": ("receiving", None, {}),
    "disposal": ("receiving", None, {}),
    "digest": ("requests", None, {}),
    "equipment_setup": ("equipmentsetup", None, {}),
    "etk_setup_correction": ("techcards", None, {}),
    "production": ("myops", None, {}),
    "security": ("staff", None, {}),
    "document": ("card", None, {"tab": "documents"}),
    "leave": ("card", None, {"tab": "leave"}),
    "error": ("operations", None, {}),
}


def decode(link: str | None) -> dict[str, str] | None:
    pairs = dict(parse_qsl(str(link or ""), keep_blank_values=False))
    return pairs if pairs.get("section") else None


def by_kind(kind: str, reference: str) -> dict[str, str] | None:
    rule = _BY_KIND.get(str(kind or "").strip().lower())
    if rule is None:
        return None
    section, number_param, fixed = rule
    # A shipment is named «591К.3 · КБ3 · PL591К.3-1»: the screen is searched by its project, the first part.
    reference = str(reference or "").split(" · ")[0].strip()
    return {"section": section, **fixed, **({number_param: reference} if number_param and reference else {})}


def shown_body(body: str) -> str:
    return _PORTAL_LINE.sub("", str(body or "")).strip()


def notification_place(kind: str, reference: str, link: str | None) -> dict | None:
    """{"section", "params", "label"} for the page and the bell; None — the notification only informs."""
    pairs = decode(link) or by_kind(kind, reference)
    if pairs is None:
        return None
    section = pairs.pop("section")
    target = pairs.get("q") or pairs.get("project") or ""
    where = _WHERE.get(section)
    label = " ".join(part for part in ("Открыть", target, f"в {where}" if where else "") if part)
    return {"section": section, "params": pairs, "label": label}
