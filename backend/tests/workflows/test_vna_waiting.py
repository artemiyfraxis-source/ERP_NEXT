"""Ждёт ли изделие замера КСВН и что такое неполный замер — правила одним местом; HTTP — `test_vswr_foreign_file_api.py`."""

from decimal import Decimal

import pytest

from app.modules.production.vswr import is_incomplete
from app.workflows.vna_waiting import awaits_measurement


@pytest.mark.parametrize(("status", "verdict", "extra", "waits"), [
    ("В работе", None, {}, True), ("В работе", "fail", {}, True), ("В работе", "border", {}, True),
    ("В работе", "pass", {}, False), ("В работе", "held", {}, False),
    ("В работе", None, {"planned": False}, False), ("В работе", "pass", {"planned": False, "reworked": True}, True),   # мерили до доработки
    ("Брак", None, {}, False), ("Брак", "fail", {}, False), ("На доработке", None, {}, False), ("На доработке", "fail", {"reworked": True}, False),
    ("Принято ОТК", None, {}, False), ("Сдано на ГП", "fail", {}, False),
    ("В работе", None, {"task_done": True}, False), ("В работе", None, {"task_done": True, "boxed": True}, True), ("В работе", None, {"task_done": True, "reworked": True}, True),
])
def test_who_waits_for_a_measurement(status, verdict, extra, waits):
    assert awaits_measurement(**{"status": status, "planned": True, "verdict": verdict, **extra}) is waits


@pytest.mark.parametrize(("verdict", "top", "norm", "manual", "incomplete"), [
    ("fail", "1.21", "1.35", False, True), ("fail", "1.42", "1.35", False, False), ("pass", "1.21", "1.35", False, False),
    ("fail", "1.21", None, False, True),       # нормы нет: «брак» сам собой — только неполному файлу
    ("fail", "1.90", None, True, False),       # полный без нормы судит контролёр
    ("fail", "1.35", "1.35", True, False),     # старый «на границе», забракованный решением
])
def test_a_reject_the_rule_did_not_prove_is_an_incomplete_measurement(verdict, top, norm, manual, incomplete):
    assert is_incomplete(verdict, Decimal(top), norm and Decimal(norm), manual=manual) is incomplete
