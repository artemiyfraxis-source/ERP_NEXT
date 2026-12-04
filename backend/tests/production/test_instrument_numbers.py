import re

from app.modules.production.traceability import (INSTRUMENT_NUMBER_PATTERN, bare_number_candidates,
                                                 normalize_instrument_number)


def test_number_pattern_takes_every_category_prefix():
    for number in ("СИ.035", "ИО.001", "ВО.012", "СИ.1000"):
        assert re.fullmatch(INSTRUMENT_NUMBER_PATTERN, number)
    for text in ("ОБ.044", "СИ035", "CИ.035", "ВО.", "ПЗ-0001"):
        assert not re.fullmatch(INSTRUMENT_NUMBER_PATTERN, text)


def test_typed_numbers_are_normalized_and_bare_numbers_try_every_category():
    assert normalize_instrument_number(" си.35 ") == "СИ.035"
    assert normalize_instrument_number("CИ.035") == "СИ.035"     # Latin C
    assert normalize_instrument_number("BO.7") == "ВО.007"       # Latin B, O
    assert normalize_instrument_number("ио.1000") == "ИО.1000"
    assert normalize_instrument_number("ОБ.044") is None and normalize_instrument_number("a20") is None
    assert normalize_instrument_number("45") is None
    assert bare_number_candidates("45") == ("СИ.045", "ИО.045", "ВО.045")
    assert bare_number_candidates("СИ.045") == () and bare_number_candidates("") == ()
