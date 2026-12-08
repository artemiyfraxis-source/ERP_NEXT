"""`article_match.LotIndex` gives exactly what `match_lot` gives pair by pair — the same lots, in lot order, with the
same rule — on the documented cases and on random texts built from the parts the rules look at (twins, separators,
codes inside names, wire wording)."""

import random
from types import SimpleNamespace

import pytest

from app.shared import article_match

CASES = [
    ("BL2018TS", "", "bl2018ts", ""),
    ("НВ4", "", "HB4", ""),
    ("SHF-001T-0.8BS", "", "SHF001T 0.8BS", ""),
    ("GHR-04V-S", "", "", "Колодка GHR-04V-S 4pin"),
    ("BL2018TS", "SHF-001T-0.8BS", "SHF-001T-0.8BS", "Контакт"),
    ("BL2018P-04", "SMP-04V-BC", "smp04v-bc", "Корпус"),
    ("BL2018P-04", "SMP-04V-BC", "", "Корпус SMP-04V-BC JST"),
    ("BL2018P-04", "Корпус SMP-04V-BC", "SMP-04V-BC", ""),
    ("", "НВ4 0,2 красный", "НВ-4 0,20 красн.", ""),
    ("ПВВС 4х0,35мм, черный", "ПВВС 4х0,35мм, черный", "ПВВС 4x0,35 черн.", ""),
    ("НВ4 0,2 красный", "", "НВ-4 0,20 красн.", ""),
    ("", "Вилка USB-A на кабель", "", "вилка usb-a на кабель"),
]


def _pairwise(article, name, lots):
    return [(match, lot) for lot in lots if (match := article_match.match_lot(article, name, lot.article, lot.name))]


def _same(article, name, lots):
    index = article_match.LotIndex(lots)
    expected = [(match.label, id(lot)) for match, lot in _pairwise(article, name, lots)]
    assert [(match.label, id(lot)) for match, lot in index.matches(article, name)] == expected


def test_documented_cases():
    lots = [SimpleNamespace(article=article, name=name) for _kd, _kd_name, article, name in CASES]
    for kd, kd_name, _article, _name in CASES:
        _same(kd, kd_name, lots)


PARTS = ["SMP", "04V", "BC", "SHF", "001T", "0.8BS", "НВ4", "HB4", "НВ-4", "1007", "UL", "22AWG", "GHR", "Корпус", "Контакт",
         "красный", "красн.", "черн.", "0,2", "0,20", "4х0,35мм", "ПВВС", "МГТФ", "0,35", "-", " ", ".", "/", "X", "x"]


def _text(rng: random.Random) -> str:
    if rng.random() < 0.1:
        return ""
    return "".join(rng.choice(PARTS) + rng.choice(["", "", " ", "-"]) for _ in range(rng.randint(1, 4))).strip()


@pytest.mark.parametrize("seed", range(6))
def test_random_texts(seed):
    rng = random.Random(seed)
    lots = [SimpleNamespace(article=_text(rng), name=_text(rng)) for _ in range(300)]
    for _ in range(150):
        if rng.random() < 0.3:  # a position copied from a lot, as the shop types it
            lot = rng.choice(lots)
            _same(rng.choice([lot.article, lot.article.lower(), ""]), rng.choice([lot.name, lot.article, _text(rng)]), lots)
        else:
            _same(_text(rng), _text(rng), lots)
