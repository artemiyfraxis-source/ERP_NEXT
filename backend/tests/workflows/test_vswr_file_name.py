"""Чей замер в файле, по его имени: чужое — только однозначно названное другое изделие; сомнение — вопрос, а не отказ."""

import pytest

from app.workflows.vswr_file_name import OTHER, OWN, UNNAMED, file_item

NUMBER = "FRX.591К.3.КБ1.3"


def status(name, number=NUMBER, serial="ПЗ-0004-0003", project="591К.3", item="КБ1"):
    return file_item(name, factory_number=number, serial_number=serial, project=project, item=item).status


@pytest.mark.parametrize("name", [
    "FRX.591К.3.КБ1.3.s2p", "frx.591k.3.kb1.3.S2P", "FRX_591К.3.КБ1.3.s2p".replace("FRX_", "FRX."), "КБ1.3.s2p", "KB1.3 (1).csv",
    "замер КБ1.3 повтор.s2p", "591К.3.КБ1.3.s2p", "591К.3 КБ1.3.txt", "ПЗ-0004-0003.s2p", "КБ1.3_2.s2p", "FRX.591К.3.КБ1.3.2.s2p",
    "КБ1.3.12.2026.s2p", "АКЧю591Лю3юЛИ1ю3.s2p",
])
def test_the_name_of_this_item_is_its_own(name):
    assert status(name) == OWN


@pytest.mark.parametrize(("name", "named"), [
    ("FRX.591К.3.КБ1.6.s2p", "591К.3.КБ1.6"), ("КБ1.6.s2p", "КБ1.6"), ("kb1.6.csv", "КБ1.6"), ("КБ1.30.s2p", "КБ1.30"),
    ("КБ2.3.s2p", "КБ2.3"), ("FRX.831К.КБ1.3.s2p", "831К.КБ1.3"), ("831К.1 КБ1.3.s2p", "831К.1.КБ1.3"), ("ПЗ-0004-0006.s2p", "ПЗ-0004-0006"),
    ("ПЗ-0009-0003.s2p", "ПЗ-0009-0003"), ("dup КБ1.5.s2p", "КБ1.5"), ("АКЧю591Лю3юЛИ1ю6.s2p", "591К.3.КБ1.6"),
])
def test_a_name_of_another_item_says_which(name, named):
    found = file_item(name, factory_number=NUMBER, serial_number="ПЗ-0004-0003", project="591К.3", item="КБ1")
    assert (found.status, found.named) == (OTHER, named)


@pytest.mark.parametrize("name", [
    "trace_0001.s2p", "Изделие 3.s2p", "2026-12-26 14-05.s1p", "sweep 100К points.s1p", "S11.csv", "8.s2p", "831К.s2p",
    "КБ1.27.12.2026.s2p",       # КБ1 от 27.12.2026, а не изделие 27
    "КБ1.6ГГц.s2p",             # полоса, а не изделие
    "КБ1.3 и КБ1.6.s2p",        # названы оба
    "591К КБ1.3.s2p",           # проект без добавки: «591К» или «591К.3» — не сказано
    "КБ1.3 100К точек.s1p",
])
def test_a_doubtful_name_is_asked_about_never_refused(name):
    assert status(name) == UNNAMED


def test_an_item_without_a_factory_number_yet():
    own = dict(number=None, serial="ПЗ-0004-0003")
    assert status("КБ1.6.s2p", **own) == UNNAMED      # k сверить не с чем
    assert status("КБ2.6.s2p", **own) == OTHER and status("FRX.831К.КБ1.3.s2p", **own) == OTHER
    assert status("ПЗ-0004-0003.s2p", **own) == OWN and status("ПЗ-0004-0006.s2p", **own) == OTHER


def test_a_designation_that_is_not_a_kb():
    own = dict(number="FRX.120К.ЖГ-7.4", serial="", project="120К.", item="Жгут 7")
    assert status("FRX.120К.ЖГ-7.4.s2p", **own) == OWN and status("FRX.120К.ЖГ-7.5.s2p", **own) == OTHER
    assert status("7.s2p", **own) == UNNAMED
