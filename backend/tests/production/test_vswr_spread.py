"""Разброс повторных подключений: один помощник, запись замера и строка паспорта (только от двух подключений)."""

from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.modules.production.instrument_norms import spread_text, vswr_spread
from app.modules.production.vswr import VswrVerdict, decide_by_rule, repeat_spread
from tests.production.test_instrument_norms import _s2p
from tests.workflows.test_coax_passport_pdf import _v3_passport


def test_spread_is_max_minus_min_with_four_decimals():
    assert spread_text(vswr_spread([1.061472, 1.061318])) == "0,0002"
    assert spread_text(vswr_spread([1.061472, 1.061318, 1.061313])) == "0,0002"
    assert spread_text(vswr_spread([1.061, 1.061, 1.061])) == "0,0000"
    assert spread_text(vswr_spread([1.061, 1.064, 1.062])) == "0,0030"
    assert vswr_spread([1.061]) is None and vswr_spread([]) is None
    assert vswr_spread([1.061, None]) is None and spread_text(None) == ""


def _passport(gamma):
    from app.modules.production.instrument_characterization import characterization
    from app.modules.production.instrument_public import conclusion, public_passport
    from tests.production.test_instrument_passport import instrument, rf

    def file(vswr):
        g = (vswr - 1) / (vswr + 1)
        return characterization(_s2p([(0.01, 0.01, 0.999), (9, 0.01, 0.999), (18, g, 0.999)]))

    first = file(gamma[0])
    return dict(conclusion(public_passport(instrument(), rf(), first, repeats=tuple(file(v) for v in gamma[1:]))).lines)


def test_instrument_passport_prints_the_spread_only_with_repeats():
    assert "Разброс повторных подключений" not in _passport([1.10])
    three = _passport([1.1000, 1.1002, 1.1001])
    assert three["Разброс повторных подключений"] == "0,0002" and list(three)[:2] == ["Норма", "Результат"]
    assert list(three).index("Разброс повторных подключений") == 2   # right under the КСВН result row


def test_instrument_record_carries_the_spread():
    from app.modules.production.instrument_characterization import application, characterization
    from app.modules.production.vna_bench import application_view

    def file(vswr):
        g = (vswr - 1) / (vswr + 1)
        return characterization(_s2p([(0.01, 0.01, 0.999), (9, 0.01, 0.999), (18, g, 0.999)]))

    single = application_view(application(file(1.10)))
    assert single["vswr_spread"] is None and single["vswr_spread_text"] == ""
    series = application_view(application(file(1.1000), repeats=(file(1.1002), file(1.1001))))
    assert series["vswr_spread"] == pytest.approx(0.0002, abs=1e-5) and series["vswr_spread_text"] == "0,0002"


def test_assembly_record_reason_names_the_spread_after_a_remeasure():
    origin = SimpleNamespace(id=uuid4(), verdict=VswrVerdict.BORDER, repeat_of=None, attempt=1,
                             max_vswr=Decimal("1.3500"), max_vswr_mhz=Decimal("1800"), uncertainty=Decimal("0.0273"))
    verdict, reason, _, repeat_set = decide_by_rule(Decimal("1.3502"), Decimal("1800"), Decimal("1.35"),
                                                    Decimal("0.0273"), [origin])
    # A legacy «на границе» origin (before 04.12.2026): its re-measure decides by itself, ≤ norm + U — pass.
    assert verdict is VswrVerdict.PASS and reason.endswith(", разброс 0,0002") and repeat_spread(repeat_set) == pytest.approx(0.0002)
    verdict, reason, _, repeat_set = decide_by_rule(Decimal("1.2000"), Decimal("1800"), Decimal("1.35"),
                                                    Decimal("0.0273"), [origin])
    assert verdict is VswrVerdict.PASS and reason.endswith(", разброс 0,1500")
    assert repeat_spread(repeat_set) == pytest.approx(0.15)
    assert decide_by_rule(Decimal("1.2"), Decimal("1800"), Decimal("1.35"), Decimal("0.0273"), [])[1] == ""
    assert repeat_spread(()) is None and repeat_spread(None) is None


def test_coax_passport_has_the_spread_line_under_the_vswr_row_only_with_repeats():
    from app.workflows.coax_passport_pdf import _acceptance_rows

    passport = _v3_passport()
    assert [label for label, _v, _o in _acceptance_rows(passport)[0]] == ["КСВН", "Затухание"]
    passport["checks"][0]["measurement"]["repeat_set"] = [{"attempt": 1, "max_vswr": 1.3800, "max_vswr_mhz": 3660, "uncertainty": 0.02},
                                                           {"attempt": None, "max_vswr": 1.3798, "max_vswr_mhz": 3660, "uncertainty": 0.02}]
    rows = _acceptance_rows(passport)[0]
    assert [label for label, _v, _o in rows] == ["КСВН", "Разброс повторных подключений", "Затухание"]
    assert rows[1][1] == "0,0002"
