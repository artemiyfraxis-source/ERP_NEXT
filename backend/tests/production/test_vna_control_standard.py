"""The VNA's control adapter (СТО ФРАК-002-2026, разд. 14): who may be it, when a new curve may be taken, where it applies."""

from datetime import UTC, datetime, timedelta
from itertools import product
from uuid import uuid4

import pytest

from app.modules.production.domain import ProductionValidationError
from app.modules.production.rf_interfaces import RfDetails, RfInterface
from app.modules.production.vna_control_standard import (Plane, decision_reason, eligibility_problems,
                                                         kit_check_problem, planes_problem)
from app.modules.production.vna_port_adapters import port_adapter_sides

NOW = datetime(2026, 12, 22, 12, tzinfo=UTC)
CARD = dict(quantity=1, serial_number="A-004", status="Действует", used=12, resource=3000)


def port(series="3.5mm", male=False):
    return RfInterface(series, "вилка" if male else "розетка", "штырь" if male else "гнездо", 50, 20, True, "РЭ ADP1A")


def adapter(*ports, role="adapter", confirmed=True):
    return RfDetails(ports or (port(), port()), role, confirmed, "РЭ ADP1A")


def test_one_active_35_female_pair_with_a_serial_number_may_be_appointed():
    assert eligibility_problems(adapter(), **CARD) == ()


@pytest.mark.parametrize(("rf", "card", "problem"), [
    (adapter(port(male=True), port()), {}, "не переход 3,5 мм розетка – розетка"),
    (adapter(port("SMA"), port("SMA")), {}, "не переход 3,5 мм розетка – розетка"),
    (adapter(port(), port("SMA")), {}, "не переход 3,5 мм розетка – розетка"),
    (adapter(role="auto_calibration"), {}, "не переход 3,5 мм розетка – розетка"),   # the ACM has two such ports too
    (adapter(confirmed=False), {}, "разъёмы в карточке не подтверждены"),
    (adapter(), {"quantity": 2}, "в карточке 2 шт — нужен один экземпляр"),
    (adapter(), {"serial_number": "  "}, "нет зав. №"),
    (adapter(), {"status": "Не используется"}, "статус «Не используется»"),
    (adapter(), {"used": 3000}, "ресурс исчерпан: 3000 из 3000"),
])
def test_a_card_that_breaks_one_rule_is_refused_with_that_reason(rf, card, problem):
    assert eligibility_problems(rf, **{**CARD, **card}) == (problem,)


def test_every_reason_is_named_at_once_and_an_unstated_resource_is_not_exhausted():
    card = dict(quantity=3, serial_number="", status="Поверка не подтверждена", used=9000, resource=None)
    assert eligibility_problems(RfDetails(), **card) == (
        "не переход 3,5 мм розетка – розетка", "разъёмы в карточке не подтверждены",
        "в карточке 3 шт — нужен один экземпляр", "нет зав. №", "статус «Поверка не подтверждена»")
    assert eligibility_problems(adapter(), **{**CARD, "used": 9000, "resource": None}) == ()


def test_an_adapter_that_can_stay_on_a_port_is_never_eligible():
    """A permanent port adapter is inside the calibration. Its shape alone rules it out; should the port rule ever take
    another shape, this fails and the eligibility rule needs its own word about it."""
    for first, second in product(product(("3.5mm", "SMA"), (True, False)), repeat=2):
        rf = adapter(port(*first), port(*second))
        assert port_adapter_sides(rf) is None or eligibility_problems(rf, **CARD), rf


@pytest.mark.parametrize(("kit", "weekly", "problem"), [
    (None, None, "ежемесячная проверка ВАЦ мерами 6650F27 ещё не проводилась"),
    ((NOW - timedelta(days=1), False), None, "последняя ежемесячная проверка ВАЦ мерами 6650F27 не пройдена"),
    ((datetime(2026, 11, 22, 11, tzinfo=UTC), True), None, "ежемесячная проверка ВАЦ мерами 6650F27 просрочена"),
    ((NOW - timedelta(days=2), True), (NOW - timedelta(days=1), False),
     "после непройденной еженедельной проверки ВАЦ ещё не проверен мерами 6650F27"),
    ((NOW - timedelta(days=2), True), (NOW - timedelta(days=2), False),
     "после непройденной еженедельной проверки ВАЦ ещё не проверен мерами 6650F27"),
    ((datetime(2026, 11, 22, 12, tzinfo=UTC), True), None, ""),   # the last moment of its month
    ((NOW - timedelta(hours=1), True), (NOW - timedelta(days=1), False), ""),   # the measures cleared the VNA
    ((NOW - timedelta(days=2), True), (NOW - timedelta(days=1), True), ""),     # a passed repeat lifted the failure
])
def test_a_new_curve_needs_a_fresh_passed_kit_check_and_after_a_failure_one_made_since(kit, weekly, problem):
    assert kit_check_problem(kit, weekly, NOW) == problem


def test_after_a_failure_the_measures_come_first_and_the_curve_after_them():
    """14.3.1: a curve measured before the measures cleared the VNA may be of the VNA that failed."""
    kit, failed, passed = (NOW - timedelta(hours=2), True), (NOW - timedelta(hours=3), False), (NOW - timedelta(hours=3), True)
    early, late = NOW - timedelta(hours=2, minutes=1), NOW - timedelta(hours=1)
    assert kit_check_problem(kit, failed, NOW, early) == "её сняли раньше, чем проверили ВАЦ мерами 6650F27 после непройденной еженедельной, — снимите заново"
    assert kit_check_problem(kit, failed, NOW, late) == kit_check_problem(kit, failed, NOW, kit[0]) == ""
    assert kit_check_problem(kit, passed, NOW, early) == kit_check_problem(kit, None, NOW, early) == ""   # nothing failed: the month only went on


def test_the_reason_of_a_decision_is_kept_as_one_line_and_is_no_formality():
    assert decision_reason("  переход упал,\n мерами  проверен ") == "переход упал, мерами проверен"
    for said in ("", " " * 20, "к о р", "слишком…", "п" * 501):
        with pytest.raises(ProductionValidationError, match="Укажите причину — от 10 до 500 знаков"):
            decision_reason(said)


def test_a_curve_applies_only_at_the_connectors_it_was_taken_at():
    adapters = (Plane(port(male=True).label, uuid4()), Plane(port(male=True).label, uuid4()))
    others = tuple(Plane(plane.connector, uuid4()) for plane in adapters)
    bare_cable = Plane(port("SMA", male=True).label, uuid4())
    assert planes_problem(adapters, adapters) == ""
    assert planes_problem(adapters, others) == ""   # another adapter with the same connector
    assert planes_problem(adapters, (adapters[0], bare_cable)) == (
        "порт 2: кривая снята на 3,5 мм вилка, штырь, сейчас SMA вилка, штырь")
    assert planes_problem((bare_cable, bare_cable), adapters).count("порт") == 2
