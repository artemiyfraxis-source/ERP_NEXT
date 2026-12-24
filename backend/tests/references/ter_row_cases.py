"""Invented rows of a terminal and wires, random but the same from one seed: the generator is checked by them against the lookup of the server —
the machine is set by the row the sheet of the crimp takes its norms from. frontend/src/test/terRowCases.ts builds the same series (`hash_of` says
so); here are the server's answers, kept in frontend/src/__fixtures__/terRowAnswers.json. To write them anew, from backend/:

    python -m tests.references.ter_row_cases
"""

import json
import re
from pathlib import Path

from app.modules.references.technology import (
    TerminalRecord, fold_wire_section, matching_terminal_records, row_wire_section, terminal_record_for_section, wire_section,
)
from app.workflows.techcard_build import wire_row_finder

ANSWERS = Path(__file__).resolve().parents[3] / "frontend" / "src" / "__fixtures__" / "terRowAnswers.json"
SEED, CASES = 1645, 5230
STOP, NONE = "x", "-"  # several rows fit and their lengths differ; no row or no length in it
LETTERS = {"a": "2.5", "b": "3.5", "c": "4", "d": "6", "e": "7.62"}

GOST = {"0.2": 24, "0.35": 22, "0.5": 20, "0.75": 18, "1": 17, "1.5": 16, "2.5": 14}
AWG = ["32", "30", "28", "26", "24", "22", "20", "18", "16", "14"]
MM2 = ["0,05", "0.08", "0,12", "0,2", "0,35", "0.5", "0,75", "1", "1,5", "2,5"]
STRIPS = ["2,0-2,5", "2,5", "3,0 - 3,5", "3.5 мм", "5–6", "6,35 - 7,62 (справочно)", "", "4,0"]
ASKED = ["X-1.5", "x-1.5", "JST X-1.5", "X -1.5"]
WIRES = [*(f"UL1007 {size} AWG" for size in AWG), *(f"UL1061 {size}AWG красный" for size in AWG[:6]), *(f"МГТФ {size}" for size in MM2),
         "НВ4 0,30", "ПВ-3 1,0 мм²", "Провод красный", "Провод красный", "Провод монтажный", "Провод монтажный"]
_BITS = 0xFFFFFFFF


def _random(seed: int):
    """mulberry32: whole numbers of 32 bits, the same series in JavaScript and in Python."""
    state = seed & _BITS

    def following() -> float:
        nonlocal state
        state = (state + 0x6D2B79F5) & _BITS
        value = ((state ^ (state >> 15)) * (1 | state)) & _BITS
        value = ((value + (((value ^ (value >> 7)) * (61 | value)) & _BITS)) & _BITS) ^ value
        return (value ^ (value >> 14)) / 4294967296
    return following


def cases(seed: int = SEED, count: int = CASES) -> list[dict]:
    """`rowCases` of the frontend, draw for draw: every `pick` and `chance` stands where it stands there."""
    following = _random(seed)

    def pick(values):
        return values[int(following() * len(values))]

    def chance(part: float) -> bool:
        return following() < part

    def pair(values):
        first, last = pick(values), pick(values)
        return (first, first) if chance(0.3) else (first, last)

    def cable(mark: str, supplier: str = "") -> dict:
        return {"mark": mark, "color": pick(["", "красный"]), "supplier": supplier, "awg": pick(["", "24", "22 AWG"]), "mm2": pick(["", "0,35", "0,3", "0,75"])}

    made = []
    for _ in range(count):
        asked = pick(ASKED)
        exact = asked.lower() == "x-1.5"
        rows = []
        for _ in range(pick([1, 2, 2, 2, 3])):
            article = pick(["X-1.5", "x-1.5"]) if chance(0.85) else pick(["X 1.5", "Y-2.0"]) if exact else "Y-2.0"
            awg = pair(AWG) if chance(0.7) else ("", "")
            mm2 = pair(MM2) if chance(0.6) else ("", "")
            rows.append({"article": article, "awgFrom": awg[0], "awgTo": awg[1], "mm2From": mm2[0], "mm2To": mm2[1], "strip": pick(STRIPS)})
        wire, gost, folded = pick(WIRES), chance(0.5), chance(0.15)
        kind = int(following() * 5)
        cables = ([] if kind == 0 else [cable(wire)] if kind == 1 else [cable(wire), cable(wire)] if kind == 2
                  else [cable("Другой-7", wire.split(" ")[0])] if kind == 3 else [cable(f"{wire}-0,66")])
        made.append({"asked": asked, "wire": wire, "gost": gost, "folded": folded, "rows": rows, "cables": cables})
    return made


def hash_of(made: list[dict]) -> str:
    """FNV-1a of the series, as `rowCasesHash` of the frontend."""
    value = 0x811C9DC5
    for case in made:
        text = "|".join([case["asked"], case["wire"], str(int(case["gost"])), str(int(case["folded"])),
                         *(";".join(row[key] for key in ("article", "awgFrom", "awgTo", "mm2From", "mm2To", "strip")) for row in case["rows"]),
                         *(";".join(row[key] for key in ("mark", "color", "supplier", "awg", "mm2")) for row in case["cables"])])
        for letter in text:
            value = ((value ^ ord(letter)) * 16777619) & _BITS
    return f"{value:08x}"


def _set_to(strip: str) -> str:
    """The number the machine is set to: the larger end of a range (owner 07.12)."""
    numbers = re.findall(r"\d+(?:[.,]\d+)?", strip.split("(")[0])
    return f"{max(float(number.replace(',', '.')) for number in numbers):g}" if numbers else ""


def answer(case: dict) -> str:
    """What the sheet of the crimp says of this wire: `techcard_build._enrich_side` — the rows of the article, the section of the wire by its name or
    its row of the cable bases, the row by the section. `x` — another order of the same rows would give another length: nobody can say which is meant."""
    gost = GOST if case["gost"] else {}
    records = [TerminalRecord.from_fields({"terArticle": row["article"], "terStrip": row["strip"], **{key: row[key] for key in ("awgFrom", "awgTo", "mm2From", "mm2To")}})
               for row in case["rows"]]
    own = matching_terminal_records(records, case["asked"])
    section = wire_section(case["wire"], gost)
    if not section.label:
        found = wire_row_finder([{"Марка": row["mark"], "Цвет": row["color"], "Артикул поставщика": row["supplier"], "AWG": row["awg"], "Сечение, мм2": row["mm2"]}
                                 for row in case["cables"]])(case["wire"])
        section = row_wire_section(found, gost) if found is not None else section
    if case["folded"]:
        section = fold_wire_section(section, gost)
    first = [terminal_record_for_section(own[at:] + own[:at], section) for at in range(len(own))] if section.label else []
    lengths = {_set_to(row.strip) for row in ([row for row in first if row is not None] or own)}
    if len(lengths) > 1:
        return STOP
    length = lengths.pop() if lengths else ""
    return next(letter for letter, number in LETTERS.items() if number == length) if length else NONE


if __name__ == "__main__":
    made = cases()
    text = "".join(answer(case) for case in made)
    ANSWERS.write_text(json.dumps({
        "_comment": "From which row of a terminal the machine is set, by the server: one letter for each pair of rows and a wire of the seeded series "
                    "(backend/tests/references/ter_row_cases.py writes this file; frontend/src/test/terRowCases.ts builds the same series, `hash` says so). "
                    "`x` — several rows fit the wire and their lengths differ: the generator builds no card; `-` — no row or no length; the rest — the length, mm.",
        "seed": SEED, "cases": CASES, "hash": hash_of(made), "letters": LETTERS, "answers": [text[at:at + 100] for at in range(0, len(text), 100)],
    }, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print({letter: text.count(letter) for letter in sorted(set(text))})
