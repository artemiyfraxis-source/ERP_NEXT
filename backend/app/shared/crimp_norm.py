"""How a crimp height is shown — the one place of the backend for it (coordinator 26.12.2026). A height that is not the maker's own carries its mark: «расчётная: …» of a wire outside the maker's
table, «по сумме сечений …» of several wires in one contact. It is an assumption, so the number never stands without the mark: whoever shows a height takes the text from here. Who reads a height and
does not show it is named, with the reason, in `tests/test_crimp_height_readers.py`. The screens have the same rule in `frontend/src/crimpContact.ts`."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

CALCULATED_MARK = "расчётная"  # one wire outside the maker's table (owner 10.12.2026)
SUMMED_MARK = "по сумме сечений"  # several wires in one contact, the height is for their copper together


def height_text(height: object, note: object = "", *beside: str) -> str:
    """«1,22–1,30 мм (по сумме сечений 1,04 мм² — подтвердить на пробных образцах)». `beside` — what else the same brackets say, before the mark: «из ЭТК», «допуск 1,25–1,35»."""
    said = " · ".join(part for part in (*beside, str(note or "").strip()) if part)
    return f"{height} мм ({said})" if said else f"{height} мм"


def height_sentence(label: object, height: object, note: object) -> str:
    """The same as a sentence of a card's step: «14 AWG: 1,43 мм — расчётная: ….»"""
    return f"{label}: {height} мм — {note}."


def _entries(ends: object) -> list[Mapping[str, Any]]:
    return [item for item in ends if isinstance(item, Mapping)] if isinstance(ends, (list, tuple)) else []


def notes_text(ends: object, key: str = "crimpHeightNote") -> str:
    """The notes `key` of the crimp entries (`crimpEnds`, `bySection`): one note as is; several entries — each with its section («20 AWG — …»)."""
    entries = _entries(ends)
    noted = [item for item in entries if item.get(key)]
    if len({str(item[key]) for item in noted}) == 1 and len(entries) == len(noted):
        return str(noted[0][key])
    return "; ".join(dict.fromkeys(f"{item.get('section') or item.get('art')} — {item[key]}" for item in noted))


def heights_text(height: object, ends: object) -> str:
    """The heights of a crimp operation. `height` — as the card writes them: «1,30», «2×20 AWG: 1,30; 20 AWG: 1,00», «1,30 (А) / 1,00 (Б)»; `ends` — its entries, they carry the marks. Several
    heights at one end, one of them for wires together — each on its own with its own mark: the sheet and the print set such a text line by line. "" — there is no height."""
    height = str(height if height is not None else "").strip()
    if not height:
        return ""
    own = [item for item in _entries(ends) if item.get("crimpHeight")]
    if (len({str(item["crimpHeight"]) for item in own}) > 1 and len({str(item.get("ends")) for item in own}) == 1
            and any(str(item.get("crimpHeightNote") or "").startswith(SUMMED_MARK) for item in own)):
        return "; ".join(f"{item.get('section')}: {height_text(item['crimpHeight'], item.get('crimpHeightNote'))}" for item in own)
    return height_text(height, notes_text(ends))
