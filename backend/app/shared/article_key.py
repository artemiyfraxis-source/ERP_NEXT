"""Additive article comparison policy; never use this to rewrite display or stored keys.

`article_key` — separators and leading zeros of the numeric articles of Molex. `mark_fractions` — what every key of the application
needs before it drops «.» and «-»: «НВИ 2.5-4» and «НВИ 25-4» are 2,5 mm² and 25 mm²."""

from __future__ import annotations

import re

from .article_maker import normalize_maker
from .article_match import compact

_SEPARATORS = re.compile(r"[\s\-‐‑‒–—]+")
_NUMERIC = re.compile(r"[0-9]+")
# Numeric families already identified as Molex in connector_housings.py / connector_catalog_data.py.
# Full patterns, not article length or an arbitrary numeric prefix, establish identity.
_FAMILIES = re.compile(
    r"(?:51021[0-9]{2}00|51047[0-9]{2}00|430(?:20|25)[0-9]{2}0[0-9]"
    r"|43640[0-9]{2}0[0-9]|43645[0-9]{2}00|39012[0-9]{2}[0-9]|22552[0-9]{2}1"
    r"|502578[0-9]{2}(?:0[0-9]|1[146])|501189[0-9]{2}1[01]"
    r"|501330[0-9]{2}(?:00|31)|51110[0-9]{2}[56][01]"
    r"|78172[05]00[0-9]|34(?:967|791)[0-9]{4}|39039[0-9]{2}2"
    r"|10530[78][12]2[0-9]{2}|(?:200277|201444)[12]1[0-9]{2}|206461[0-9]{4}"
    r"|1727080[0-2][0-9]{2}|(?:200453|215913)10[0-9]{2}"
    r"|172256[12][01][0-9]{2}|172258[34]1[0-9]{2}|20534102[0-9]{2}"
    r"|(?:504051|503764)[0-9]{2}01|505570[0-9]{2}0[01]"
    r"|(?:505565|214526)[0-9]{2}0[0-9]|2145252[0-9]{3}"
    r"|(?:51065|502351|87439)[0-9]{2}0[01]|50375[0-9]{2}3"
    r"|2127242[0-9]{2}[01]|21409220[0-9]0|2147192[0-9]{2}0"
    r"|2201[23][0-9]{2}[17]|901230[12][0-9]{2}|15119200[0-9]{2}"
    r"|502439[0-9]{2}00|9508[0-9]{3}|51163[0-9]{2}00|505794[0-9]{2}"
    r"|501646[0-9]{2}0[0124]|3502300[0-9]{2})"
)


def is_molex_article(
    value: object, *, manufacturer: object = "", catalog_molex: bool = False,
) -> bool:
    """An explicit different maker vetoes family inference and catalogue evidence."""
    maker = normalize_maker(manufacturer)
    if maker:
        return maker == "MOLEX"
    digits = _SEPARATORS.sub("", str(value if value is not None else "").strip())
    return catalog_molex or bool(_FAMILIES.fullmatch(digits.lstrip("0")))


def article_key(
    value: object, *, manufacturer: object = "", catalog_molex: bool = False,
) -> str:
    """Fold separators/leading zeros only for numeric articles of confirmed Molex origin.

    Other articles, including suffixes, retain their spelling (apart from outer whitespace).
    Callers must also check manufacturer compatibility: the key does not encode a maker.
    Empty and entirely zero numeric articles cannot identify a component.
    """
    article = str(value if value is not None else "").strip()
    digits = _SEPARATORS.sub("", article)
    if not _NUMERIC.fullmatch(digits):
        return article
    if not digits.strip("0"):
        return ""
    if is_molex_article(article, manufacturer=manufacturer, catalog_molex=catalog_molex):
        return digits.lstrip("0")
    return article


# --- Fractions in an article (coordinator 24.12.2026) ---
# A sign between two digits makes a fraction when one or two digits stand before it and at most three after: «2.5», «P0,6», «1.25», «2. 5». In
# «45.7373.8006» and «СЦНК.685169.002» the dots only divide groups of digits, as a hyphen would. A fraction may begin with its sign, «НВИ .5-4»;
# the comma of a list does not begin one: «контакт (Male), 22-26AWG».
# Read wrongly in free text, for a side that marks names and not articles alone: «(Male),22-26AWG» without the space — «,22» is a fraction; «М4. 2,5» —
# «4.2,5»; three digits before the sign — «101,6» is «1016», no fraction.
# The marks are letters: no key of the application folds or strips them (`article_match.compact` leaves only letters and digits, `snap_key` reads
# «|» as 1), and no article has them side by side.
DOT_MARK, COMMA_MARK, BOUNDARY_MARK = "щжщ", "щжжщ", "жщж"
_LEADING = "ж"  # «4-.5» is no «4.5»: a sign without a digit before it begins with this one too
_SIGN = re.compile(r"(?:(?<!\d)(\d{1,2})\s?([.,])\s?|(?<![\w.,])(?<!\d\s)(\.\s?|,))(?=\d{1,3}(?!\d))")
_MARKED = rf"(?:{DOT_MARK}|{COMMA_MARK})\d+"
_NUMBER = rf"(?:\d+(?:{_MARKED})+|{_LEADING}{_MARKED}|\d+)"
_NEIGHBOURS = re.compile(rf"(?<!\d)(?<!{DOT_MARK})(?<!{COMMA_MARK})({_NUMBER})([\W_]+)(?=({_NUMBER}))")


def _mark_signs(text: object, one_sign: bool) -> str:
    def mark(found: re.Match[str]) -> str:
        return (found[1] or _LEADING) + (DOT_MARK if one_sign or "." in (found[2] or found[3]) else COMMA_MARK)
    return _SIGN.sub(mark, re.sub(r"\s+", " ", str(text if text is not None else "").strip()))


def mark_fractions(text: object, *, one_sign: bool = False) -> str:
    """The text for an article key: the sign of every fraction as letters — a dot and a comma apart, with `one_sign` alike —, and a mark where
    a fraction ends and the next number begins, or the other way round: «НВИ 2.5-4» is neither «НВИ 25-4» nor «НВИ 2.54». A boundary without
    a fraction beside it means nothing, as before: «43030-0001» is «430300001». With `one_sign` a sign that only divides digits is marked too, or its
    comma would make «100,5» «1005»: «45,7373,8006» is «45.7373.8006», but neither is «4573738006» then. For keys only: never shown, never stored. A key that
    reads look-alikes as digits (`snap_key`: «PO.6» is «P0.6») must do so before the marks: a sign beside a letter is none."""
    marked = _mark_signs(text, one_sign)
    if one_sign:
        marked = re.sub(r"(?<=\d)[.,](?=\d)", DOT_MARK, marked)
    return _NEIGHBOURS.sub(lambda pair: pair[0] if pair[1].isdigit() and pair[3].isdigit() else pair[0] + BOUNDARY_MARK, marked)


def differs_by_fraction(article: object, text: object) -> bool:
    """The article stands in the text by its letters and digits, but not once the signs of fractions count: «НВИ 25-4» in «Наконечник НВИ 2,5-4».
    A comma is a dot, as in `compact`. Signs only: «НВ4 0,2» still stands in a text that runs its numbers together, «НВ40,2». So it does not tell where
    a number ends — «НВИ 2,5-4» in «НВИ 2,54», «ПуГВ 1» in «ПуГВ 1,5» —, no more than `compact` does for «ПуГВ 1» in «ПуГВ 10»."""
    return compact(article) in compact(text) and compact(_mark_signs(article, True)) not in compact(_mark_signs(text, True))
