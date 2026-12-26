"""БД.ТЕР contact card by protocol v5.2 (owner 12.10.2026, «карточка контакта»): Male / Female, the BAG article of
the same record, insulation crimp and OD, «Металл / Покрытие», max current, datasheet — derived from the sheet
columns; a terminal is found by REEL or BAG article; a load never writes the technologist's fields and brings units
to the base's; the mirror gives the load's payload, and its second apply changes nothing."""

import json
import random
import re
import time
from dataclasses import replace
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.modules.references.domain import TERMINAL_TABS, TechOperationTab
from app.modules.references.importers import TECHNOLOGIST_REASON, import_rows, technologist_field
from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork, TerminalRecordRow
from app.modules.references.load_mirror import ACTOR, default_source, load_mirror, main, ter_import_rows
from app.modules.references.technology import (
    PullForceUnread, TER_CARD_KEYS, TerminalRecord, contact_gender, matching_terminal_records, normalize_material, parse_mirror_rows, pull_force_newtons,
    resolve_terminal, sync_schema_fields, wire_section,
)
from app.shared.bulk_import import ImportRowIn
from app.shared.persistence import create_schema
from tests.identity.test_api_tokens import tokens_api  # noqa: F401  (fixture)
from tests.identity.test_refs_tokens import refs_api  # noqa: F401  (fixture)
from tests.references.test_import_api import TER_SHEET, _record, fresh_limiter, loader  # noqa: F401  (fixtures)

NOW = datetime(2026, 10, 12, 12, 0)


@pytest.mark.parametrize("raw, gender", [
    ("Male (Pin)", "Male"), ("Male (tab)", "Male"), ("Male (Pin) — см. notes", "Male"), ("male", "Male"),
    ("Female", "Female"), ("Female (Socket)", "Female"), ("Гнездо", "Female"), ("Штырь", "Male"),
    ("Обжимной контакт", ""), ("Кольцевой наконечник", ""), ("", ""),
])
def test_contact_type_becomes_male_or_female_and_a_type_without_a_gender_gives_none(raw, gender):
    assert contact_gender(raw) == gender


def test_material_pull_force_units_follow_the_protocol():
    assert normalize_material("Brass/Tin") == "Brass / Tin"
    assert normalize_material("Phosphor  Bronze /Gold 0,76µm") == "Phosphor Bronze / Gold 0,76µm"
    # kgf ×9.8, lbf ×4.448, rounded to 0,1 N; AWG labels and wire marks are not forces
    assert pull_force_newtons("28 AWG: 2 kgf\n26-24 AWG: 3,5 кгс (UL1007)") == "28 AWG: 19,6\n26-24 AWG: 34,3 (UL1007)"
    assert pull_force_newtons("10 lbf") == "44,5"
    assert pull_force_newtons("2kgf") == "19,6"
    assert pull_force_newtons("28 AWG: 9,8; 26 AWG: 19,6") == "28 AWG: 9,8; 26 AWG: 19,6"  # already N: untouched


def _newtons(number, unit):
    force = (Decimal(number.replace(",", ".")) * Decimal("9.8" if unit.casefold()[0] in "kк" else "4.448")).quantize(Decimal("0.1"), ROUND_HALF_UP)
    return format(force.normalize(), "f").replace(".", ",")


KGF, LBF = ("кгс", "kgf", "КГС", "kgs", "кгф"), ("lbf", "lbs", "lb", "фунтов", "фунт", "фунт-сил")
# What an entry of a force cell is given for. A load multiplied its numbers too: «0,5 мм²: 5 кгс» became «4,9 мм²: 49» (review of #1622).
LABELS = ("22 AWG", "28–24 AWG", "AWG 22", "AWG 28-24", "22+20 AWG", "2 x 22 AWG", "2/0 AWG", "0,5 мм²", "0,35 мм2", "0,5+0,35 мм²", "2 х 0,5 мм²", "18 AWG (0,75 мм²)", "0,75 мм² (18 AWG)", "0,5", "22+20", "UL1007", "UL 1007, 22 AWG", "Усилие")


@pytest.mark.parametrize("label", LABELS)
def test_what_a_force_is_given_for_is_never_multiplied(label):
    for unit in (*KGF, *LBF):
        for force, expected in ((f"5 {unit}", _newtons("5", unit)), (f"3–5,5{unit}", f"{_newtons('3', unit)}–{_newtons('5,5', unit)}"), (f"3 ± 0,5 {unit}.", f"{_newtons('3', unit)} ± {_newtons('0,5', unit)}")):
            assert pull_force_newtons(f"{label}: {force}") == f"{label}: {expected}"
            assert pull_force_newtons(f"{label}: {force}; 20 AWG: 7 {unit}") == f"{label}: {expected}; 20 AWG: {_newtons('7', unit)}"
            assert pull_force_newtons(f"20 AWG: 7 {unit} (UL1007)\n{label}: {force}") == f"20 AWG: {_newtons('7', unit)} (UL1007)\n{label}: {expected}"


@pytest.mark.parametrize(("text", "newtons"), [
    ("0,35 мм2 2 кгс", "0,35 мм2 19,6"), ("AWG 22 2 кгс", "AWG 22 19,6"), ("AWG 18-20 lbf", "AWG 18-89"), ("от 2 до 3 кгс", "от 19,6 до 29,4"), ("5 кгс до 7 кгс", "49 до 68,6"), ("5 кгс и 7 кгс", "49 и 68,6"), ("1-4 кгс", "9,8-39,2"), ("2—3 кгс", "19,6—29,4"), ("≥5 кгс", "≥49"),
    ("5 кгс / 49 Н", "49 / 49 Н"), ("28 AWG: 9,8 Н; 26 AWG: 3 кгс", "28 AWG: 9,8 Н; 26 AWG: 29,4"), ("28 AWG: —; 26 AWG: 3 кгс", "28 AWG: —; 26 AWG: 29,4"),  # newtons already
    ("UL1007:\n28 AWG: 2 кгс, не менее", "UL1007:\n28 AWG: 19,6, не менее"),
])
def test_only_the_number_at_its_unit_is_a_force(text, newtons):
    assert pull_force_newtons(text) == newtons


# A load of such a cell is refused: the text does not say which numbers are in kgf, or what the number at the unit is. Beside it — what is in the way.
UNREAD = {
    "28 AWG: 2; 26 AWG: 3 кгс": "2", "28 AWG: 2 26 AWG: 3 kgf": "2", "28 AWG: не менее 2; 26 AWG: 3 кгс": "2", "MIN 5; MAX 7 кгс": "5", "мин5; макс 7 кгс": "5", "28 AWG: 5 кг; 26 AWG: 3 кгс": "5 кг",
    # the 2, 5 and 5,2 kgf hidden in what looks like the next size (review of #1669)
    "28 AWG: 2,26 AWG: 3 кгс": "2,26", "22 AWG: 5,20 AWG: 7 кгс": "5,20", "1 мм²: 5,2 мм²: 7 кгс": "5,2 мм²", "AWG 28-2; AWG 26: 3 кгс": "2", "28-2 AWG 26: 3 кгс": "26", "AWG 28: 2-AWG 26: 3 кгс": "2", "AWG 22,5 кгс": "AWG 22,5",
    "22 AWG: 5-20 AWG: 7 кгс": "5-20 AWG", "22 AWG: 2X20 AWG: 7 кгс": "2X20 AWG", "22 AWG 5 + 20 AWG 7 кгс": "5 + 20 AWG", "Усилие: 5-20 AWG: 7 кгс": "5-20 AWG", "1 мм²:\n5,2 мм²: 7 кгс": "1 мм²", "1 мм² 5; 2 мм²: 7 кгс": "5",
    # one entry — one size: a list goes by lines or «;»
    "28 AWG: 2 кгс, 26 AWG: 3 кгс": "26 AWG", "22 AWG, 20 AWG: 7 кгс": "20 AWG", "22 AWG 5, 20 AWG: 7 кгс": "5", "5 кгс (0,75 мм²)": "0,75 мм²", "22 AWG:\n5 кгс": "22 AWG", "5 кгс; 22 AWG": "22 AWG",
    "22 AWG (2 провода): 5 кгс": "2 провода", "2 x 5 кгс": "2", "5 кгс × 2": "2", "5 кгс (TE 114-18081, табл. 2)": "114", "TE 114-18081: 5 кгс": "114", "0,5 5 кгс": "0,5",
    "22-5 кгс": "22-5", "0,5-5 кгс": "0,5-5", "0,5 - 5 кгс": "0,5", "0,5 — 5 кгс": "0,5", "12 - 31 кгс": "12", "3 ± 5 кгс": "3 ± 5", "2/3 кгс": "2", "2-1/2 lbs": "2", "1,000 lbf": "1,000", "1 000 lbf": "1", ".5 lbf": "5", "1234567 кгс": "1234567",
    "не менее 5 кгс за 10 с": "5 кгс за", "5 кгс при 25 °C": "5 кгс при", "5 кгс ± 10 %": "10", "кгс: 5": "кгс", "кгс\n28 AWG: 2": "кгс", "22 AWG: 20 Н / кгс": "20 Н / кгс", "0,5 кв.мм: 5 кгс": "0,5", "22 и 24 AWG: 5 кгс": "22",
    # a word after the unit: another quantity, or the number that is left would read as «49 min»
    **{text: text for text in ("5 кгс/см²", "5 lb·in", "5 lb-in", "5 lb.in", "5 lbf ft", "5 кгс м", "5 кгс min", "5 кгс. Не менее")},
    **{f"{size} {tail}": tail for size in ("22 AWG", "AWG 22") for tail in ("5 кгс/см²", "5 lb·in", "5 кгс min")}, "AWG 22-5 кгс/см²": "5 кгс/см²",  # the size before it does not hide the tail (review of #1671)
}


@pytest.mark.parametrize(("text", "in_the_way"), UNREAD.items())
def test_a_text_that_does_not_say_which_numbers_are_in_kgf_gives_no_guess(text, in_the_way):
    with pytest.raises(PullForceUnread) as refused:
        pull_force_newtons(text)
    assert str(refused.value) == in_the_way


# Another unit than Н beside a number: main kept such a cell as it came, and the card printed «5 кг Н».
OTHER_UNITS = {
    **{f"5 {unit}": f"5 {unit}" for unit in ("кг", "кГ", "кг·с", "кг-с", "kg", "KG", "даН", "кН", "kN", "кгc", "kгс", "кгсм", "г", "мм", "Н·м", "Н · м", "Н.м", "Нм", "Н/мм²", "Н / мм²", "min", "не менее", "кг/см²", "фн", "oz", "шт")}, "5кг": "5кг", "5 кг.": "5 кг",
    "28 AWG: 5 кг": "5 кг", "28 AWG: 9,8; 26 AWG: 0,5 кг": "0,5 кг", "28 AWG: 9,8 Н\n26 AWG: 5–7 кг": "7 кг", "от 5 до 7 кг": "7 кг", "2x5 кг": "5 кг", "min5 кгc": "5 кгc", "28 AWG: 9,8 (1 кг)": "1 кг", "UL1007 22 AWG: 5 kg": "5 kg",
    "кг: 5": "кг", "Усилие, кг\n28 AWG: 5": "кг", "28 AWG: 5\nкН": "кН", "22 AWG 40 min": "40 min", "AWG 22-5 кгc": "5 кгc",
    # not about the force, and refused all the same: written without a number beside a word, or in other words («наконечник UL», «при комнатной температуре»)
    "22 AWG (2 провода): 40": "2 провода", "40 Н (скорость 25 мм/мин)": "25 мм/мин", "40 (UL 486A)": "486A", "40¹": "40¹", "40 Н при 20 С": "20 С",
}
IN_NEWTONS = ("", "40", "9,8–39,2", "28 AWG: 9,8; 26 AWG: 19,6", "28 AWG: 16\n26 AWG: 24", "22+22 AWG: 44,1", "2 x 22 AWG: 8", "2х0,5 мм²: 40", "0,5 мм2 лужёный: 40", "AWG 22: 40", "18 AWG (0,75 мм²): 40", "40 Н", "40 N, не менее", "40H", "40 ньютонов", "40 newtons min", "40 Н (min)", "40 N min.", "40*", "40 Н при 20 °C", "40 Н / 50 Н", "40…60", "от 5 до 7",
              "0,5 кв.мм: 40", "0,5 мм кв: 40", "0,5 и 0,75 мм²: 40", "22 и 24 AWG: 40",
              "5 до 7 Н", "не менее 40", "≥40 (по каталогу)", "UL1007 22 AWG лужёный: 40", "UL 1007 лужёный: 40", "28 AWG: —", "28 AWG: 40\nUL1007: 50", "40 ± 5", "норма не дана: 40")


@pytest.mark.parametrize(("text", "in_the_way"), OTHER_UNITS.items())
def test_a_force_in_another_unit_is_not_taken_for_newtons(text, in_the_way):
    with pytest.raises(PullForceUnread) as refused:
        pull_force_newtons(text)
    assert str(refused.value) == in_the_way


def test_a_cell_in_newtons_is_untouched():
    assert [pull_force_newtons(text) for text in IN_NEWTONS] == list(IN_NEWTONS)
    header, *rows = parse_mirror_rows((default_source() / "БД.ТЕР.tsv").read_text(encoding="utf-8-sig"))
    cells = [text for row in rows if (text := dict(zip(header, row)).get("Усилие обрыва контакта, N", "").strip())]
    assert len(cells) == 225 and [pull_force_newtons(text) for text in cells] == cells  # every cell of the repository's mirror


def test_whatever_stands_in_a_cell_only_a_force_at_its_unit_is_multiplied():
    """Cells put together at random from what the reading knows: only the numbers at kgf / lbf change, and nothing changes twice. A number of nobody,
    with a space before it or without, and a force that lost its unit, whatever stands between it and the next entry, give no value."""
    rnd, refused = random.Random(1223), 0
    words, notes = ("", "", " не менее", " min", " (по каталогу)", " для лужёной жилы", " —", ","), ("", "", ", не менее", " (min)", " (по каталогу)", " —", ",")

    def number():
        return rnd.choice((str(rnd.randint(1, 60)), f"{rnd.randint(0, 40)},{rnd.randint(1, 9)}", f"{rnd.randint(1, 40)}.{rnd.randint(10, 99)}"))
    for _ in range(3000):
        entries = []
        for _entry in range(rnd.randint(1, 4)):
            unit, low, label = rnd.choice((*KGF, *LBF, "Н", "Н")), number(), rnd.choice((*LABELS, ""))
            label += rnd.choice(words) if label not in ("0,5", "22+20", "AWG 28-24", "") else ""  # these are sizes only right before the colon
            force = rnd.choice(((low,), (low,), (low, "–", str(Decimal(low.replace(",", ".")) * 2)), (low, " ± ", str(Decimal(low.replace(",", ".")) / 2)[:4])))
            entries.append([f"{label}: " if label else "", force if len(force) == 1 or Decimal(force[2]) else (low,), unit, rnd.choice(notes)])
        if all(unit == "Н" for _label, _force, unit, _tail in entries):
            continue
        breaks = [rnd.choice(("; ", "\n", ";")) for _entry in entries[1:]] + [""]
        cell = "".join(f"{label}{''.join(force)} {unit}{tail}{after}" for (label, force, unit, tail), after in zip(entries, breaks))
        expected = "".join(label + ("".join(force) + " Н" if unit == "Н" else "".join(part if part in ("–", " ± ") else _newtons(part, unit) for part in force)) + tail + after
                           for (label, force, unit, tail), after in zip(entries, breaks)).strip()
        assert pull_force_newtons(cell) == expected == pull_force_newtons(expected), cell
        spoiled = []
        extra = rnd.choice((" {}", ",{}", ", {}", "-{}", "/{}", "+{}", " {} шт", "({})", "№{}", " MAX{}", " {}-й", " {} кг")).format(number())
        place = rnd.randrange(len(entries))
        spoiled.append([(*entry[:3], entry[3] + extra) if at == place else entry for at, entry in enumerate(entries)])
        # «22 AWG: 5» and «–7 кгс» are a range: the next entry must have what it is given for.
        if all(entry[0] for entry in entries[place:place + 2]) and any(entry[2] != "Н" for at, entry in enumerate(entries) if at != place):
            spoiled.append([(*entry[:2], None, "") if at == place else entry for at, entry in enumerate(entries)])
        for items in spoiled:
            between = [rnd.choice((",", ", ", " ", "-", "–", " - ", "/", " / ", "+", "x", ";", "\n", " и ")) if item[2] is None and after else after for item, after in zip(items, breaks)]
            text = "".join(f"{label}{''.join(force)}{'' if unit is None else ' ' + unit}{tail}{after}" for (label, force, unit, tail), after in zip(items, between))
            with pytest.raises(PullForceUnread):
                print(f"{text!r} → {pull_force_newtons(text)!r}")
            refused += 1
    assert refused > 4000


def _refused_by_1669(text):
    """The reading merged with #1669 (main 6b0104674), as it was: whatever it refused stays refused."""
    unit = r"(?<![^\W\d_])(?:kgf|kgs|кгс|кгф|lbf|lbs|lb|фунт\w*(?:-сил\w*)?)\b"
    joint, mm2, number = r"\s*[-–+/&xх×]\s*", r"[мm]{2}\s*[2²](?!\w)", r"\d{1,5}(?:[.,]\d\d?)?(?![.,]?\d)"
    gauges, sections = rf"\d{{1,2}}(?:{joint}\d{{1,2}}){{0,3}}", rf"\d+(?:[.,]\d+)?(?:{joint}\d+(?:[.,]\d+)?){{0,3}}"
    cell = re.compile(rf"(?P<size>AWG\s*(?:{gauges}(?=\s*:)|\d{{1,2}}(?![.,]?\d))|(?:{gauges}\s*AWG(?!\w)|{sections}\s*{mm2})(?:\s*\((?:\s*\d+(?:[.,]\d+)?\s*{mm2}|\s*\d{{1,2}}\s*AWG)\s*\))?|^\s*{sections}\s*(?=:))"
                      rf"|(?P<glued>AWG\s*\d+(?:[.,]\d+)*)|(?<![\w.,])(?P<low>{number})(?:(?P<to>[-–—…]|\.{{2,3}}|\s*±\s*|\s+(?:до|to)\s+)(?P<high>{number}))?"
                      rf"\s*(?:(?P<unit>{unit})\.?+(?!\s*(?:[/·⋅*-]\s*[^\W\d_]|(?:in|ft|[cсmм]?[mм])\b))|[НN]\b)|UL\s?\d{{4,5}}(?!\w)|(?P<unread>\d+(?:[.,]\d+)*|{unit})", re.IGNORECASE)
    if not re.search(unit, text, re.IGNORECASE):
        return False
    for part in re.split(r"\n|;", text.strip()):
        size = forced = False
        for found in cell.finditer(part):
            if found["glued"] or found["unread"] or found["size"] and (size or forced or ":" in part[:found.start()]):
                return True
            size, forced = size or bool(found["size"]), forced or bool(found["low"])
            if found["unit"] and found["high"]:
                low, high = (Decimal(found[name].replace(",", ".")) for name in ("low", "high"))
                if not (high < low if "±" in found["to"] else low < high <= 5 * low):
                    return True
        if size and not forced and not re.search(r"[-–—]\s*$", part):
            return True
    return False


def test_whatever_1669_refused_is_refused():
    rnd, refused = random.Random(1671), 0
    tokens = ("5", "22", "1,5", "AWG", "мм²", "кгс", "lb", "Н", ":", "-", "/", "·", "x", ",", ";", "(", ")", "до", "и", "±", "—", ".", "\n", "min", "м", "см²", "in", "кг", "UL", "кв", " ")
    sizes, tails = ("22 AWG", "AWG 22", "AWG 22-20", "22+20 AWG", "0,5 мм²", "0,5 кв.мм", "0,5", "UL 1007", ""), ("/см²", "·in", "-in", " min", " м", " / мм²", ".м", " и 7", "")
    for turn in range(60_000):
        text = f"{rnd.choice(sizes)}{rnd.choice((' ', ': ', '-', ' - ', ''))}5 {rnd.choice(('кгс', 'lb'))}{rnd.choice(tails)}" if turn % 6 == 0 else rnd.choice(("", " ")).join(rnd.choices(tokens, k=rnd.randint(2, 8)))
        if _refused_by_1669(text):
            refused += 1
            with pytest.raises(PullForceUnread):
                print(f"{text!r} → {pull_force_newtons(text)!r}")
    assert refused > 15_000


def test_a_cell_of_any_length_is_read_at_once():
    for text in ("1+" * 20_000 + "1 кгс", "22 AWG: 5 кгс; " * 2_000, "5" + " " * 20_000 + "кгс", "1" * 20_000 + " кгс", "5 кгс - " * 5_000, "AWG " * 20_000 + "5 кгс", "UL1007 " * 5_000 + "5 кгс",
                 "5 кгс" + " " * 20_000 + "1", "1." * 20_000, "5 " + "а." * 20_000):
        started = time.perf_counter()
        try:
            pull_force_newtons(text)
        except PullForceUnread:
            pass
        assert time.perf_counter() - started < 3, text[:20]


FORCE_RULE = "Усилие — в ньютонах, кгс (kgf) или фунтах (lbf): единица у каждого своя, диапазон — без пробелов (2–3 кгс), каждое сечение — с новой строки, пояснение — в скобках или перед числом"


def test_a_load_writes_the_force_of_a_size_and_refuses_the_one_it_cannot_read(loader):  # noqa: F811
    sessions, _tokens, _client, load = loader
    report = load("ter", [{"fields": {"terArticle": "NEW-1", "terPullForceMin": "0,5 мм²: 5 кгс\n22+20 AWG: 6 кгс", "terPullForceMax": "0,5 мм²: 7 кгс"}},
                          {"fields": {"terArticle": "NEW-2", "terPullForceMin": "28 AWG: 2,26 AWG: 3 кгс"}},
                          {"fields": {"terArticle": "NEW-3", "terPullForceMin": "28 AWG: 9,8"}}]).json()
    assert [(item["key"], item["reason"]) for item in report["refused"]] == [
        ("NEW-2", "terPullForceMin: в «28 AWG: 2,26 AWG: 3 кгс» непонятно, что значит «2,26». " + FORCE_RULE)]
    stored = _ter(sessions)
    assert (stored["NEW-1"].fields["terPullForceMin"], stored["NEW-1"].fields["terPullForceMax"]) == ("0,5 мм²: 49\n22+20 AWG: 58,8", "0,5 мм²: 68,6")
    assert "NEW-2" not in stored and stored["NEW-3"].fields["terPullForceMin"] == "28 AWG: 9,8"


@pytest.mark.parametrize(("column", "key"), [
    ("terPullForceMin", "terPullForceMin"), ("terPullForceMax", "terPullForceMax"), ("Усилие обрыва контакта, N", "terPullForceMin"), ("Усилие обрыва до, N", "terPullForceMax"),
    ("Pull force min", "terPullForceMin"), ("Pull Force Max", "terPullForceMax"), ("Pull test min", "terPullForceMin"), ("Pull-off force max", "terPullForceMax")])
def test_every_column_that_fills_the_force_goes_through_the_same_reading(loader, column, key):  # noqa: F811
    """Main brought only «Усилие обрыва…» to newtons: «Pull force min» filled the same key with «5 кгс» as it came."""
    sessions, _tokens, _client, load = loader
    uow = SqlAlchemyReferencesUnitOfWork(sessions)
    with uow:  # a load writes only the columns the base has
        uow.tech_operations.save(_record(TechOperationTab.TERMINAL, "Колонка", {"terArticle": "COLUMN", column: ""}))
        uow.commit()
    report = load("ter", [{"fields": {"terArticle": article, column: text}} for article, text in (("KGF", "28 AWG: 5 кгс"), ("N", "28 AWG: 5"), ("KG", "28 AWG: 5 кг"), ("MIX", "5 кгc"))]).json()  # the last letter of MIX is Latin
    assert [(item["key"], item["reason"]) for item in report["refused"]] == [
        ("KG", f"{column}: в «28 AWG: 5 кг» непонятно, что значит «5 кг». {FORCE_RULE}"),
        ("MIX", f"{column}: в «5 кгc» непонятно, что значит «5 кгc» (в слове буквы двух алфавитов). {FORCE_RULE}")]
    stored = _ter(sessions)
    assert (stored["KGF"].fields[key], stored["N"].fields[key]) == ("28 AWG: 49", "28 AWG: 5") and not {"KG", "MIX"} & stored.keys()


def test_card_keys_come_from_the_sheet_columns_and_nothing_is_guessed():
    fields = sync_schema_fields("ter", {
        "Артикул контакта (REEL)": "39000038", "Артикул контакта (BAG)": "39000039", "Тип контакта": "Female (Socket)",
        "Высота обжима изоляции, мм": "", "Материал контакта": "Brass/Tin", "Максисмальная сила тока, А": "9",
        "Ссылка на DATASHEET на сайте производителя": "https://www.molex.com/x", "От AWG": "24", "До AWG": "18",
    })
    assert {key: fields[key] for key in TER_CARD_KEYS if key in fields} == {
        "terGender": "Female", "terArticleBag": "39000039", "terInsCrimpHeight": "", "terMaterial": "Brass / Tin",
        "terMaxCurrent": "9", "terDatasheet": "https://www.molex.com/x",
    }
    assert fields["Артикул контакта (BAG)"] == "39000039" and fields["terArticle"] == "39000038"
    assert "mm2From" not in fields  # mm² is not computed from AWG


def test_a_bag_article_finds_the_same_terminal_record():
    card = TerminalRecord.from_fields({"terArticle": "39000038", "terArticleBag": "39000039", "terApplicator": "M5",
                                       "terCrimpHeight": "1,8", "awgFrom": "24", "awgTo": "18"})
    # a row stored before terArticleBag existed: its sheet column gives the BAG article
    legacy = TerminalRecord.from_fields({"terArticle": "5556-T", "Артикул контакта (BAG)": "5556-TL",
                                         "terApplicator": "M6"})
    other = TerminalRecord.from_fields({"terArticle": "39000040"})
    records = (card, legacy, other)
    assert matching_terminal_records(records, "39000039") == (card,)
    assert matching_terminal_records(records, "Molex 39000039") == (card,)
    assert matching_terminal_records(records, "5556 tl") == (legacy,)
    assert legacy.article_bag == "5556-TL"  # stored spelling kept
    resolved = resolve_terminal(records, "39000039", (wire_section("UL1007 22 AWG", {}),))
    assert (resolved.applicator, resolved.crimp_height) == ("M5", "1,8")


# --- the load: POST /api/references/import/ter ---

def _ter(sessions) -> dict[str, TerminalRecordRow]:
    with sessions() as session:
        return {row.fields.get("terArticle"): row for row in session.scalars(
            select(TerminalRecordRow))}  # «Терминалы» have a table of their own (0253)


def test_a_load_by_the_bag_article_updates_the_reel_row(loader):  # noqa: F811
    sessions, _tokens, _client, load = loader
    assert load("ter", [{"fields": {"terArticle": "ZHR-5", "terArticleBag": "ZHR-5-B"}}]).json()["updated"]
    report = load("ter", [{"fields": {"terArticle": "zhr 5 b", "terStep": "1,7"}}]).json()
    assert report["created"] == [] and [item["key"] for item in report["updated"]] == ["zhr 5 b"]
    rows = _ter(sessions)
    assert (rows["ZHR-5"].fields["terStep"], rows["ZHR-5"].fields["terArticleBag"]) == ("1,7", "ZHR-5-B")
    assert "zhr 5 b" not in rows


def test_a_load_writes_nothing_into_the_row_of_another_number(loader):  # noqa: F811
    """Main dropped the dot between two digits: a load of «НВИ 2.5-4» wrote its force into «НВИ 25-4», a lug ten times as big (review of #1645)."""
    sessions, _tokens, _client, load = loader
    force = lambda article, value: load("ter", [{"fields": {"terArticle": article, "terPullForceMin": value}}]).json()  # noqa: E731
    load("ter", [{"fields": {"terArticle": "НВИ 25-4", "terPullForceMin": "900"}}, {"fields": {"terArticle": "430300001", "terArticleBag": "39-00-0077", "terPullForceMin": "89"}},
                 {"fields": {"terArticle": "SYM-001T-P06", "terPullForceMin": "10"}}])
    assert [force(article, "135")["created"] for article in ("НВИ 2.5-4", "НВИ 2.54", "SYM-001T-P0.6")] == [["НВИ 2.5-4"], ["НВИ 2.54"], ["SYM-001T-P0.6"]]
    # Another spelling of the same numbers finds its row, as before.
    for article, value in (("нви 2.5 / 4", "136"), ("43030-0001", "90"), ("39000077", "91"), ("sym 001t p0.6", "35")):
        report = force(article, value)
        assert (report["created"], [item["key"] for item in report["updated"]]) == ([], [article])
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:  # contacts and lugs
        rows = {record.fields.get("terArticle"): record for record in uow.tech_operations.list(tab=TERMINAL_TABS, query="", limit=1000)}
    assert {article: rows[article].fields["terPullForceMin"] for article in ("НВИ 25-4", "НВИ 2.5-4", "НВИ 2.54", "SYM-001T-P06", "SYM-001T-P0.6", "430300001")} == {
        "НВИ 25-4": "900", "НВИ 2.5-4": "136", "НВИ 2.54": "135", "SYM-001T-P06": "10", "SYM-001T-P0.6": "35", "430300001": "91"}


def test_a_load_adds_no_second_row_of_a_terminal_by_another_sign(loader):  # noqa: F811
    """Main added «НВИ 2,5-4» beside «НВИ 2.5-4» without a word, and a card took the new, empty row by its letters (review of #1673)."""
    sessions, _tokens, _client, load = loader
    send = lambda *articles, **fields: load("ter", [{"fields": {"terArticle": article, "terPullForceMin": "135", **fields}} for article in articles]).json()  # noqa: E731
    assert send("НВИ 2.5-4", "45.7373.8006", "СЦНК.685169.002", "X1")["created"] == ["НВИ 2.5-4", "45.7373.8006", "СЦНК.685169.002", "X1"]
    assert send("REEL-9", terArticleBag="РПИ-М 1.5-(6.3)")["created"] == ["REEL-9"]
    for article, stored in (("НВИ 2,5-4", "«НВИ 2.5-4»"), ("нви 2,5 / 4", "«НВИ 2.5-4»"), ("РПИ-М 1,5-(6.3)", "«РПИ-М 1.5-(6.3)» (артикул BAG строки «REEL-9»)"), ("45,7373,8006", "«45.7373.8006»")):
        report = send(article)
        assert (report["created"], report["updated"], [(item["key"], item["reason"]) for item in report["refused"]]) == ([], [], [(article, f"в базе есть {stored} — напишите артикул так же")])
    # Both signs in one file: the first is the row, the second is refused — in a dry run too.
    for run in (1, 0):
        report = load("ter", [{"fields": {"terArticle": article}} for article in ("ВРПИ-М 1,5-4", "ВРПИ-М 1.5-4")], dry_run=run).json()
        assert (report["created"], [item["reason"] for item in report["refused"]]) == (["ВРПИ-М 1,5-4"], ["в базе есть «ВРПИ-М 1,5-4» — напишите артикул так же"])
    # Dots that only divide groups of digits are no fraction: the row is found and written, as on main. An article of two signs is only itself.
    report = send("45-7373-8006", "СЦНК 685169 002", terStep="2")
    assert (report["created"], [item["key"] for item in report["updated"]], report["refused"]) == ([], ["45-7373-8006", "СЦНК 685169 002"], [])
    assert send("X-1")["created"] == ["X-1"]


@pytest.mark.parametrize("field", ["terApplicator", "Аппликатор", "mm2From", "mm2To"])
def test_the_load_never_writes_the_technologists_fields(loader, field):  # noqa: F811
    sessions, _tokens, _client, load = loader
    before = _ter(sessions)["ZHR-5"].fields
    report = load("ter", [{"fields": {"terArticle": "ZHR-5", field: "S5"}},
                          {"fields": {"terArticle": "PHR-2", "terManufacturer": "JST"}}]).json()
    assert report["created"] == ["PHR-2"]
    assert report["refused"] == [{"key": "ZHR-5", "reason": f"{field}: {TECHNOLOGIST_REASON}"}]
    assert _ter(sessions)["ZHR-5"].fields == before


@pytest.mark.parametrize("name", ["Аппликатор", "Пневма Автомат", "ОТР", "С зачисткой", "От мм2", "До мм2",
                                  "terApplicator", "mm2From"])
def test_technologist_columns_are_recognised_by_their_header(name):
    assert technologist_field(name)


@pytest.mark.parametrize("name", ["terArticle", "Артикул контакта (REEL)", "От AWG", "Длина зачистки, мм",
                                  "Высота обжима изоляции, мм", "terStrip"])
def test_other_columns_are_not_the_technologists(name):
    assert not technologist_field(name)


def test_the_load_brings_units_to_the_base_and_a_second_apply_changes_nothing(loader):  # noqa: F811
    sessions, _tokens, _client, load = loader
    rows = [{"fields": {"terArticle": "ZHR-5", "terPullForceMin": "28 AWG: 2 kgf", "awgFrom": "#30",
                        "terMaterial": "Brass/Tin", "terGender": "Female (Socket)", "terInsCrimpHeight": ""}}]
    report = load("ter", rows).json()
    assert report["refused"] == [], report
    zhr = _ter(sessions)["ZHR-5"].fields
    assert (zhr["terPullForceMin"], zhr["awgFrom"], zhr["terMaterial"]) == ("28 AWG: 19,6", "30", "Brass / Tin")
    # the base had no «Тип контакта»: the gender is the type now, and read back from it
    assert (zhr["terType"], zhr["terGender"]) == ("Female", "Female")
    assert zhr["От AWG"] == "30" and not zhr.get("mm2From") and not zhr.get("terInsCrimpHeight")  # nothing computed
    again = load("ter", rows).json()
    assert (again["created"], again["updated"], again["unchanged"], again["refused"]) == ([], [], 1, [])


def test_a_gender_against_the_contact_type_given_with_it_is_refused(loader):  # noqa: F811
    sessions, _tokens, _client, load = loader
    report = load("ter", [{"fields": {"terArticle": "ZHR-5", "terType": "Male (Pin)", "terGender": "Female"}}]).json()
    assert report["updated"] == [] and "расходятся" in report["refused"][0]["reason"]
    # a row with the «Тип контакта» column: the type given in the load, not the stored one, is what the gender meets
    uow = SqlAlchemyReferencesUnitOfWork(sessions)
    with uow:
        uow.tech_operations.save(_record(TechOperationTab.TERMINAL, "JST | PH | PH", sync_schema_fields("ter", {
            **TER_SHEET, "Артикул контакта (REEL)": "PHR-2", "Тип контакта": "Female (Socket)"})))
        uow.commit()
    report = load("ter", [{"fields": {"terArticle": "PHR-2", "terType": "Male (Pin)", "terGender": "Male"}}]).json()
    assert report["refused"] == [], report
    assert (_ter(sessions)["PHR-2"].fields["Тип контакта"], _ter(sessions)["PHR-2"].fields["terGender"]) == (
        "Male (Pin)", "Male")


# --- the mirror → the load's payload ---

@pytest.fixture()
def sessions():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    engine.dispose()


def test_the_mirror_export_carries_the_card_and_never_the_technologists_fields():
    export = ter_import_rows(default_source())
    assert len(export.rows) > 400 and export.skipped  # rows without a REEL article have no import key
    for row in export.rows:
        fields = row["fields"]
        assert fields["terArticle"] and all(fields.values())  # empty cells are left out, never sent as ""
        assert not any(technologist_field(name) for name in fields)
        assert not set(fields) & {"terCrimpHeight", "terPullForceMin", "terStrip", "awgFrom"}  # ERP keeps these
    [mini_fit] = [row["fields"] for row in export.rows if row["fields"]["terArticle"] == "39000038"]
    assert mini_fit["terArticleBag"] == "39000039" and mini_fit["terGender"] == "Female"
    assert mini_fit["terMaterial"] == "Brass / Tin" and mini_fit["terMaxCurrent"] == "9"


def test_the_export_flag_writes_the_load_body_without_a_database(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    target = tmp_path / "ter.json"
    assert main(["--export-ter", str(target)]) == 0
    body = json.loads(target.read_text(encoding="utf-8"))
    assert body["rows"] == ter_import_rows(default_source()).rows
    assert "БД.ТЕР" in capsys.readouterr().out


def test_the_mirror_export_fills_rows_stored_before_the_card_and_its_second_apply_changes_nothing(sessions):
    uow = SqlAlchemyReferencesUnitOfWork(sessions)
    load_mirror(default_source(), uow, dry_run=False, now=NOW)
    with uow:  # the base as production holds it: loaded before the card keys existed
        for record in uow.tech_operations.list(tab=TechOperationTab.TERMINAL, query="", limit=100_000):
            uow.tech_operations.save(replace(record, fields={
                key: value for key, value in record.fields.items() if key not in TER_CARD_KEYS}))
        uow.commit()
    rows = [ImportRowIn(**row) for row in ter_import_rows(default_source()).rows]

    def apply():
        return import_rows("ter", SqlAlchemyReferencesUnitOfWork(sessions), rows, ACTOR, NOW, dry_run=False,
                           source="api", limiter=None)

    first = apply()
    assert first.refused == [] and first.created == [] and len(first.updated) > 300
    assert {name for item in first.updated for name in item.changes} <= set(TER_CARD_KEYS)
    second = apply()
    assert (second.created, second.updated, second.refused, second.unchanged) == ([], [], [], len(rows))
    with uow:
        records = [TerminalRecord.from_fields(record.fields)
                   for record in uow.tech_operations.list(tab=TechOperationTab.TERMINAL, query="", limit=100_000)]
    [found] = matching_terminal_records(records, "39000039")  # the BAG article of the Mini-Fit Jr. contact
    assert found.article == "39000038" and found.gender == "Female"


def test_jst_reel_suffix_n_finds_the_same_contact():
    """JST «(N)» — пометка катушки, контакт тот же (394К.10: SYM-001T-P0.6(N) → SYM-001T-P0.6)."""
    card = TerminalRecord.from_fields({"terArticle": "SYM-001T-P0.6", "awgFrom": "28", "awgTo": "22"})
    other = TerminalRecord.from_fields({"terArticle": "SYM-001T-P0.6A", "awgFrom": "28", "awgTo": "22"})
    assert matching_terminal_records((other, card), "SYM-001T-P0.6(N)") == (card,)
    assert matching_terminal_records((other, card), "SYM-001T-P0.6 (n)") == (card,)
    assert matching_terminal_records((other, card), "SYM-001T-P0.6N") == ()


@pytest.mark.parametrize("article", ["JST SYM-001T-P0.6(N)", "jst SYM-001T-P0.6 (n)"])
def test_jst_prefixed_reel_suffix_finds_either_article_without_replacing_an_existing_match(article):
    card = TerminalRecord(article="SYM-001T-P0.6")
    assert matching_terminal_records((card,), article) == (card,)
    bag = replace(card, article="REEL-1", article_bag="SYM-001T-P0.6")
    assert matching_terminal_records((bag,), article) == (bag,)
    for existing in (
        replace(card, article=article),
        replace(card, article="SYM-001T-P0.6(N)"),
        replace(card, article="OTHER", article_bag="SYM-001T-P0.6(N)"),
        replace(card, article="JST SYM-001T-P0.6"),  # the pre-existing suffix lookup still wins
    ):
        assert matching_terminal_records((card, existing), article) == (existing,)


@pytest.mark.parametrize("article", [
    "Molex SYM-001T-P0.6(N)", "JST SYM-001T-P0.6-N", "JST SYM-001T-P0.6N", "JST SYM-001T-P0.6A(N)",
])
def test_jst_prefixed_reel_alias_does_not_extend_to_unsupported_suffixes_or_other_makers(article):
    assert matching_terminal_records((TerminalRecord(article="SYM-001T-P0.6"),), article) == ()
