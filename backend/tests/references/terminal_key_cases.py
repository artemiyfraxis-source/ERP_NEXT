"""The key of a terminal article — one rule in two languages: `_article_key` of the server and `terminalKey` of the generator (frontend/src/terminalKey.ts). The answers of the server
are kept in frontend/src/__fixtures__/terminalKeys.json; test_terminal_key_cases.py says they are its own, terminalKey.test.ts checks the generator by them. The rule has changed — write
them anew, from backend/, and make the generator follow:

    python -m tests.references.terminal_key_cases
"""

import json
from pathlib import Path
from random import Random

from app.modules.references.technology import TerminalRecord, _article_key, matching_terminal_records

FIXTURE = Path(__file__).resolve().parents[3] / "frontend" / "src" / "__fixtures__" / "terminalKeys.json"
MIRROR = Path(__file__).resolve().parents[2] / "data" / "reference-mirror" / "БД.ТЕР.tsv"
DASHES, CYRILLIC, LATIN = "‐‑‒–—―−", "АВЕКМНОРСТХУавекмнорстху", "ABEKMHOPCTXYabekmhopctxy"
SEED, RANDOM = 286, 1200

ARTICLES = [
    "НВИ 2.5-4", "НВИ 2,5-4", "НВИ 25-4", "НВИ 2.54", "НВИ 2.5–4", "нви2.5 - 4", "НВИ_2.5/4", "НВИ .5-4", "НВИ 4-.5", "НВИ,5", "НВИ 2 . 5-4", "ТМ", "ТМ 50-8", "ТМ-50–8", "НШВИ 0.25-8", "НШВИ0,5-8",
    "SCZH-003T-P0.5", "SСZH–003T-P0.5", "sсzh—003t-р0.5", "SCZH-003T-P05", "SCZH 003T P0,5", "SYM-001T-P0.6", "SYM‑001T‑P0.6", "SYM-001T-P0.6(N)", "JST SYM-001T-P0.6 (n)", "НКИ 1.5-4 M4", "НКИ 1.5-4 М4",
    "43030-0001", "430300001", "43030 0001", "43030−0001", "45.7373.8006", "45-7373-8006", "45,7373,8006", "СЦНК.685169.002", "101,6", "10,16", "X 100.5", "X1, 2", "X1.2", "X1 .2", "(Male),22-26AWG", "(Male), 22-26AWG",
    "М4. 2,5", "2.5.3", "2.5-3.5", "2.5+4", "A|B", "а", "Р0.6", "P0.6", "Ё-1.5", "ß-2.5", "10µ", "№ 5.5", "½-2.5", "X²-2.5", "٢.٥-4", "X\t2.5\n4", "X\u00a02.5", "X\x1c2", "X\ufeff2.5", "", " ", "-", ".", "..5", "5.", "1.2345",
]


def _written(random: Random) -> str:
    """Something like an article: groups of letters and digits with every separator there is between them."""
    letters = random.choice(["ABCDEHKMOPTXYabcehkmopxyZ", CYRILLIC, LATIN + CYRILLIC, "НВИШЩЖнвищж"])
    parts = []
    for _ in range(random.randint(1, 5)):
        parts.append("".join(random.choice("0123456789") for _ in range(random.randint(1, 4))) if random.random() < 0.6
                     else "".join(random.choice(letters) for _ in range(random.randint(1, 3))))
        parts.append(random.choice(["", "", "-", ".", ".", ",", ", ", " .", " ", "/", "(", ")", "_", "+", *DASHES]))
    return "".join(parts)


def articles() -> list[str]:
    """The named ones, those of the mirror of БД.ТЕР, the same retyped with other dashes and look-alikes, and random ones from one seed."""
    random = Random(SEED)
    rows = [line.split("\t") for line in MIRROR.read_text(encoding="utf-8").splitlines()]
    own = list(dict.fromkeys(cell.strip().strip('"') for row in rows for cell in row[6:8] if cell.strip()))
    swap = dict(zip(LATIN, CYRILLIC, strict=True))
    retyped = ["".join(random.choice(DASHES) if sign == "-" and random.random() < 0.7 else swap[sign] if sign in swap and random.random() < 0.3 else sign for sign in article) for article in own[::3]]
    return list(dict.fromkeys([*ARTICLES, *own, *retyped, *(_written(random) for _ in range(RANDOM))]))


# What is asked and the articles of the base, «*» — a row in the archive: the row the card takes. Not here: «(N)» of JST after another article — the server drops it from any, the generator
# only from the documented contact (tcGenLogic.test.ts).
LOOKUPS = [
    ("SСZH–003T-P0.5", ["SXH-001T-P0.6", "SCZH-003T-P0.5"]), ("SCZH-003T-P0.5", ["SСZH—003T-P0.5"]), ("JST SCZH–003T-P0.5", ["SCZH-003T-P0.5"]), ("SCZH-003T-P05", ["SCZH-003T-P0.5"]),
    ("НВИ 2.5–4", ["НВИ 25-4", "НВИ 2,5-4", "НВИ 2.5-4"]), ("НВИ 25-4", ["НВИ 2.5-4"]), ("НВИ 2,5-4", ["НВИ 2.5-4"]), ("КВТ НВИ 2.5-4", ["НВИ 25-4", "НВИ 2.5-4"]),
    ("НКИ 1.5-4", ["HKИ 1.5-4"]), ("ТМ", ["TM"]), ("ТМ 50–8", ["TM 50-8", "ТМ 50-8"]), ("43030 0001", ["43030-0002", "43030−0001"]), ("Molex 430300001", ["43030-0001"]),
    ("SCZH 003T P0.5", ["SCZH–003T-P0.5*", "SCZH-003T-P0.5"]), ("SCZH–003T-P0.5", ["SCZH–003T-P0.5*", "SCZH-003T-P0.5"]), ("SCZH-003T-P0.5", ["SCZH-003T-P0.5*", "SCZH-003T-P0.5"]),
    ("SCZH 003T P0.5", ["SCZH–003T-P0.5*"]), ("X", ["X-"]), ("X-", ["X"]), ("", ["X"]),
]


def _taken(asked: str, rows: list[str]) -> int | None:
    records = [TerminalRecord(article=row.rstrip("*"), strip=str(at), archived=row.endswith("*")) for at, row in enumerate(rows)]
    found = matching_terminal_records(records, asked)
    return int(found[0].strip) if found else None


def made(asked: list[str]) -> dict:
    return {
        "_comment": "The keys the server gives to terminal articles (`keys`: article, key) and the row it takes (`lookups`: what is asked, the articles of the base — «*» in the archive —, the index "
                    "of the row or null). Written by backend/tests/references/terminal_key_cases.py, read by frontend/src/terminalKey.test.ts: the generator must answer the same.",
        "keys": [[article, _article_key(article)] for article in asked],
        "lookups": [[article, rows, _taken(article, rows)] for article, rows in LOOKUPS],
    }


def text(answers: dict) -> str:
    """One pair a line: a changed key is a changed line."""
    def line(item: object) -> str:
        return json.dumps(item, ensure_ascii=False)
    return "{\n" + ",\n".join(f" {line(name)}: " + (line(value) if isinstance(value, str) else "[\n  " + ",\n  ".join(map(line, value)) + "\n ]") for name, value in answers.items()) + "\n}\n"


if __name__ == "__main__":
    answers = made(articles())
    FIXTURE.write_text(text(answers), encoding="utf-8", newline="\n")
    print(len(answers["keys"]), "keys")
