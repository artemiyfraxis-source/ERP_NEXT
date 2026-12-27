"""Чей замер в файле, по его имени (правило — координатор 27.12.2026): своё в любом написании, чужое — только изделие, которое есть в
реестре, всё сомнительное — вопрос. Формы номеров — из `test_factory_number.py`: КБ, обозначение НПК РТС с точкой, PN заказчика с «/»."""

from itertools import product

import pytest

from app.workflows.vswr_file_name import OTHER, OWN, UNNAMED, NamedItem, judge


def made(project, designation, kb, k, task=4):
    return NamedItem(label=f"FRX.{project}.{designation}.{k}", project=project, designation=designation, kb=kb, k=k, erp=f"ПЗ-{task:04d}-{k:04d}")


def away(project, designation, k):
    """Изделие другой КБ: без проекта его в имени файла не узнать."""
    return NamedItem(label=f"FRX.{project}.{designation}.{k}", project=project, designation=designation, k=k, kin=False)


KB = [made("591К.3", "КБ1", "КБ1", k) for k in range(1, 31)] + [away("831К", "КБ1", 3), away("831К", "КБ4", 27), away("591К", "КБ1", 3)]
RTS = [made("831К", "34.226", "КБ2", k) for k in range(1, 13)]
PN = [made("708К.4", "120907/АА", "КБ5", k) for k in range(1, 13)]


def verdict(name, items, k):
    own = next(item for item in items if item.kin and item.k == k)
    return judge(name, own, [item for item in items if item is not own])


@pytest.mark.parametrize(("items", "k", "names"), [
    (KB, 3, ["FRX.591К.3.КБ1.3.s2p", "frx.591k.3.kb1.3.S2P", "FRX_591К_3_КБ1_3.csv", "FRX-591К-3-КБ1-03.txt", "КБ1.3.s2p", "KB1.3 (1).csv", "КБ01.3.s2p", "КБ-1.3.s1p",
             "замер КБ1.3 повтор.s2p", "591К.3.КБ1.3.s2p", "591К.3 КБ1.3.txt", "591К3КБ1.3.s2p", "ПЗ-0004-0003.s2p", "ПЗ-0004-3.s2p", "ПЗ 4 3.s2p", "КБ1.3_2.s2p",
             "FRX.591К.3.КБ1.3.2.s2p", "КБ1.3А.s1p", "КБ1.3 Б.s1p", "КБ1.3 12.12.2026.s2p", "591К.3.КБ1.3 2026-12-27.s2p", "АКЧю591Лю3юЛИ1ю3.s2p"]),
    (RTS, 7, ["FRX.831К.34.226.7.s2p", "831К.34.226.7.s2p", "34.226.7.s2p", "34-226-07.s2p", "КБ2.7.s2p", "831К КБ2.7.s2p", "831К 34.226.7 27.12.2026.s2p"]),
    (PN, 5, ["FRX.708К.4.120907/АА.5.s2p", "FRX.708К.4.120907-АА.5.s2p", "frx.708k.4.120907_aa.05.csv", "120907-AA.5.s2p", "КБ5.5.s2p", "708К.4.КБ5.5.s1p"]),
])
def test_any_spelling_of_the_item_is_its_own(items, k, names):
    assert {name: verdict(name, items, k).status for name in names} == dict.fromkeys(names, OWN)


@pytest.mark.parametrize(("items", "k", "name", "named"), [
    (KB, 3, "FRX.591К.3.КБ1.6.s2p", "FRX.591К.3.КБ1.6"), (KB, 3, "КБ1.6.s2p", "FRX.591К.3.КБ1.6"), (KB, 3, "kb1.6 повтор.csv", "FRX.591К.3.КБ1.6"),
    (KB, 3, "КБ1.30.s2p", "FRX.591К.3.КБ1.30"), (KB, 3, "FRX.831К.КБ1.3.s2p", "FRX.831К.КБ1.3"), (KB, 3, "831К КБ4.27.s2p", "FRX.831К.КБ4.27"),
    (KB, 3, "КБ1.6А.s1p", "FRX.591К.3.КБ1.6"), (KB, 3, "АКЧю591Лю3юЛИ1ю6.s2p", "FRX.591К.3.КБ1.6"), (KB, 3, "FRX.591К.КБ1.3.s2p", "FRX.591К.КБ1.3"),
    (RTS, 7, "FRX.831К.34.226.8.s2p", "FRX.831К.34.226.8"), (RTS, 7, "34.226.8.s2p", "FRX.831К.34.226.8"), (RTS, 7, "КБ2.8.s2p", "FRX.831К.34.226.8"),
    (PN, 5, "FRX.708К.4.120907-AA.6.s2p", "FRX.708К.4.120907/АА.6"),
])
def test_another_item_of_the_registry_is_named(items, k, name, named):
    found = verdict(name, items, k)
    assert (found.status, found.named) == (OTHER, (named,))


@pytest.mark.parametrize(("items", "k", "name"), [
    (KB, 3, "trace_0001.s2p"), (KB, 3, "Изделие 3.s2p"), (KB, 3, "2026-12-26 14-05.s1p"), (KB, 3, "sweep 100К points.s1p"), (KB, 3, "S11.csv"), (KB, 3, "8.s2p"), (KB, 3, "831К.s2p"),
    # Дата или номер: изделие 27 у КБ есть, но это и 27 декабря.
    (KB, 3, "591К.3.КБ1.27.12.2026.s2p"), (KB, 3, "КБ1.27.12.26.s2p"), (KB, 3, "КБ1_27_12_2026.s2p"), (KB, 3, "831К КБ4 27.12.2026.s2p"), (KB, 3, "КБ1.27.12.s2p"),
    (KB, 27, "591К.3.КБ1.27.12.2026.s2p"), (KB, 3, "КБ1.3.12.2026.s2p"),       # и своё, если читается датой
    # Не как на этикетке или дальше есть цифры: пара, дата, время, число через пробел, номер ERP, копия файла.
    (KB, 3, "КБ1.5-6.s2p"), (KB, 6, "КБ1.5-6.s2p"), (KB, 3, "КБ1.1-1.6.s2p"), (KB, 3, "КБ1.5, 1.6.s2p"), (KB, 3, "КБ1_27_12.s2p"), (KB, 3, "КБ1 27-12.s2p"), (KB, 3, "КБ1 14-05.s2p"),
    (KB, 3, "КБ1 5 м.s2p"), (KB, 3, "КБ1 2-й замер.s2p"), (KB, 3, "КБ1_6.s2p"), (KB, 3, "КБ1-6.s2p"), (KB, 3, "kb01-06.csv"), (KB, 3, "КБ1.06.s2p"), (KB, 3, "КБ1.6 (1).s2p"),
    (KB, 3, "591К.3_КБ1_6.s2p"), (KB, 3, "831К КБ4 27.s2p"), (KB, 3, "ПЗ-0004-0006.s2p"), (RTS, 7, "34-226-8.s2p"), (KB, 3, "FRX.591К.3.КБ1.6 2026-12-27.s2p"),
    # Число с единицей.
    (KB, 3, "591К.3_КБ1_401 точек.s2p"), (KB, 3, "КБ1 6 ГГц.s2p"), (KB, 3, "КБ1.6ГГц.s2p"), (KB, 6, "КБ1 6 GHz.s2p"), (KB, 3, "КБ1_10 dBm.s2p"),
    (KB, 3, "КБ1 (1).s2p"), (KB, 1, "КБ1 (1).s2p"),   # вторая копия файла «КБ1», а не изделие 1
    (KB, 3, "КБ1.3 и КБ1.6.s2p"), (KB, 3, "831К.2 партия КБ1.3.s2p"),          # двое; другой проект рядом
    (KB, 3, "КБ1.77.s2p"), (KB, 3, "КБ2.3.s2p"), (KB, 3, "FRX.999К.КБ1.3.s2p"), (RTS, 7, "FRX.831К.34.226.80.s2p"),   # такого изделия в реестре нет
])
def test_everything_else_is_a_question(items, k, name):
    assert verdict(name, items, k).status == UNNAMED


def test_a_question_names_whom_else_the_name_may_mean():
    assert verdict("КБ1.27.12.2026.s2p", KB, 3).named == ("FRX.591К.3.КБ1.27",)
    assert verdict("КБ1.3 и КБ1.6.s2p", KB, 3).named == ("FRX.591К.3.КБ1.6",)
    assert verdict("trace.s2p", KB, 3).named == ()


def test_designations_a_file_name_cannot_tell_apart_are_a_question():
    """«/» в имени файла Windows нельзя: «120907/АА» и «120907.АА» пишутся одинаково."""
    twin = away("708К.4", "120907.АА", 5)
    assert verdict("708К.4.120907-АА.5.s2p", [*PN, twin], 5).status == UNNAMED


@pytest.mark.parametrize(("items", "kbs"), [(KB, ["КБ1"]), (RTS, ["34.226", "КБ2"]), (PN, ["120907/АА", "КБ5"])], ids=["КБ", "34.226", "120907/АА"])
def test_no_spelling_of_the_own_item_is_ever_foreign(items, kbs):
    """Свойство: любое изделие × префикс × обозначение × разделитель × нули × регистр и раскладка букв × хвост."""
    lat = str.maketrans("АВСЕНКМОРТХУ", "ABCEHKMOPTXY")
    checked = asked = 0
    for own in (item for item in items if item.kin and item.k in (1, 3, 7, 12, 27)):
        others = [item for item in items if item is not own]
        for prefix, name, sep, zeros, tail, latin in product(
                ("", own.project, f"FRX.{own.project}"), kbs, ".-_ ", ("", "0"),
                ("", " повтор", " 27.12.2026", "_2026-12-27", ".2", "А", " 401 точек", ".12.2026"), (False, True)):
            text = ".".join(part for part in (prefix, name.replace("КБ", f"КБ{zeros}"), f"{zeros}{own.k}") if part)
            text = text.replace("/", "-").replace(".", sep) + tail
            text = text.replace("КБ", "KB").translate(lat).lower() if latin else text
            found = judge(f"{text}.s2p", own, others)
            assert found.status != OTHER, (text, own.label, found)
            checked += 1
            asked += found.status == UNNAMED
            if tail in ("", " повтор", "_2026-12-27", "А"):
                assert found.status == OWN, (text, own.label, found)
    assert checked > 1000 and asked < checked / 2


@pytest.mark.parametrize(("items", "kbs"), [(KB, ["КБ1", "591К.3.КБ1"]), (RTS, ["34.226", "КБ2"]), (PN, ["120907-АА", "КБ5"])], ids=["КБ", "34.226", "120907/АА"])
def test_a_shortened_pair_a_date_a_time_or_a_spaced_number_is_never_foreign(items, kbs):
    """Свойство: к какому бы изделию файл ни загружали, такая форма — свой номер или вопрос, но не отказ."""
    names = [f"{kb}{tail}" for kb in kbs for tail in (
        ".5-6", ".5–6", ".5_6", ".5+6", ".1-1.6", ".5, 1.6", "_27_12", " 27-12", " 14-05", "_14_05", " 5 м", " 5м", " 2-й замер", " 2 повтор", "_5", "-5", " 5", ".05", ".5 (1)", ".5_v2",
        ".27.12.2026", ".27.12", ".5.1", ".5 14-05", " 401 точек", " 6 ГГц")]
    kin = [item for item in items if item.kin]
    found = {(name, own.label): judge(f"{name}.s2p", own, [item for item in items if item is not own]).status for name in names for own in kin}
    assert {case: status for case, status in found.items() if status == OTHER} == {}
    # А форма этикетки без хвоста — отказ каждому, кроме своего.
    for kb in kbs:
        assert {own.k: judge(f"{kb}.5.s2p", own, [item for item in items if item is not own]).status for own in kin} == {
            own.k: OWN if own.k == 5 else OTHER for own in kin}
