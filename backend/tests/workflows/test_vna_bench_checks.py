"""The monthly check of the VNA by the measures of 6650F27 (СТО ФРАК-002-2026, изм. 3, 14.8): which pieces it takes at the
calibration planes, how S2VNA's descriptions are matched to them, the 21 connections and the one repeat."""

from types import SimpleNamespace

import pytest

from app.modules.production import vna_bench as bench
from app.modules.production.domain import ProductionValidationError
from app.modules.production.rf_interfaces import RfInterface
from app.workflows import vna_bench_checks as checks

# The kit as S2VNA holds it (docs/vna/s2vna-commissioning-2026-11-14.md: 6650F27, 7 measures): both connectors of each
# measure and one thru. The numbers are invented; `c` tells the two connectors apart.
S2VNA_KIT = [dict(type=kind, label=f"{kind} -{letter}-", c=(number, 0, 0, 0))
             for number, (kind, letter) in enumerate((k, x) for k in ("OPEN", "SHORT", "LOAD") for x in "FM")] + [
                 dict(type="THRU", label="THRU", c=(9, 0, 0, 0))]


def plane(connector: str | None, series: str = "3.5mm", number: str = "ВО.001") -> SimpleNamespace:
    """What the check needs of `vna_port_adapters.PortPlane`: whose connector it is and which."""
    return SimpleNamespace(number=number, interface=connector and RfInterface(
        series, connector, "штырь" if connector == "вилка" else "гнездо"))


def kit(first="вилка", second="вилка", standards=S2VNA_KIT, selection=None):
    return checks.described(checks.measures([plane(first), plane(second)]), standards, selection or {})


def connected(series, *, ratio=0.5, again=False, count=bench.REPEATS):
    """The accepted connections of one piece; the last one holds the share of the tolerance of all three."""
    measure = series if isinstance(series, checks.Measure) else series.measure
    return [SimpleNamespace(target=measure.target, standard=measure.kind, connection_no=number, result={
        **({"ratio": ratio} if number == bench.REPEATS else {}), **({"again": True} if again else {})})
        for number in range(1, count + 1)]


def measured(pieces, **out):
    """The rows of a whole check: every piece at half its tolerance, those in `out` at the share given."""
    return [row for piece in pieces for row in connected(piece, ratio=out.get(piece.key, 0.5))]


@pytest.mark.parametrize(("first", "second", "marks"), [
    # The shop's stand: a plug on both ports, so every piece is a socket.
    ("вилка", "вилка", ["6650F27-KF", "6650F27-DF", "6650F27-LF", "6650F27-KF", "6650F27-DF", "6650F27-LF", "MA6666B-11"]),
    ("розетка", "розетка", ["6650F27-KM", "6650F27-DM", "6650F27-LM", "6650F27-KM", "6650F27-DM", "6650F27-LM", "MA6666A-11"]),
    ("вилка", "розетка", ["6650F27-KF", "6650F27-DF", "6650F27-LF", "6650F27-KM", "6650F27-DM", "6650F27-LM", "MA6666C-11"]),
    ("розетка", "вилка", ["6650F27-KM", "6650F27-DM", "6650F27-LM", "6650F27-KF", "6650F27-DF", "6650F27-LF", "MA6666C-11"]),
])
def test_each_piece_mates_the_connector_it_goes_on(first, second, marks):
    pieces = checks.measures([plane(first), plane(second)])
    assert [piece.mark for piece in pieces] == marks
    assert [(piece.kind, piece.port) for piece in pieces] == list(bench.KIT_ORDER)


def test_the_words_are_those_on_the_pieces_and_the_wrench_follows_the_joint():
    pieces = checks.measures([plane("вилка"), plane("вилка", "SMA", "ВО.091")])
    assert [piece.label for piece in pieces[:3]] == [
        "ХХ розетка, 6650F27-KF, порт 1", "КЗ розетка, 6650F27-DF, порт 1", "СН розетка, 6650F27-LF, порт 1"]
    assert pieces[-1].label == "Перемычка розетка – розетка, MA6666B-11, между портами"
    # A port adapter is 3,5 мм, a bare cable SMA (СТО прил. Б).
    assert [piece.torque for piece in (pieces[0], pieces[3], pieces[6])] == [
        "0,9 Н·м", "0,56 Н·м", "порт 1 — 0,9 Н·м, порт 2 — 0,56 Н·м"]


@pytest.mark.parametrize(("bad", "why"), [
    (plane(None, number="ВО.002"), "Порт 2: в карточке ВО.002 не указаны разъёмы"),
    (plane("вилка", "N", "ВО.091"), "Порт 2: у ВО.091 разъём N, меры 6650F27 — 3,5 мм"),
])
def test_a_plane_no_piece_can_be_named_for_is_said(bad, why):
    with pytest.raises(ProductionValidationError, match=why):
        checks.measures([plane("вилка"), bad])


@pytest.mark.parametrize(("first", "second", "letters"), [
    ("вилка", "вилка", "FFFFFF"), ("розетка", "розетка", "MMMMMM"), ("вилка", "розетка", "FFFMMM")])
def test_a_kit_of_both_connectors_needs_nobody_to_choose(first, second, letters):
    """S2VNA names the connector of the measure itself (РЭ ч. 2, с. 493): «-F-» goes on a plug."""
    pieces = kit(first, second)
    kinds = ["OPEN", "SHORT", "LOAD"] * 2
    assert [piece.definition["label"] for piece in pieces] == [f"{kind} -{letter}-" for kind, letter in zip(kinds, letters)] + ["THRU"]
    assert pieces[0].definition["c"] == S2VNA_KIT[0 if first == "вилка" else 1]["c"]


def test_a_kit_that_does_not_name_its_connectors_is_taken_while_there_is_no_choice():
    plain = [dict(type=kind, label=kind.lower()) for kind in ("OPEN", "SHORT", "LOAD", "THRU")]
    assert [piece.definition["label"] for piece in kit(standards=plain)] == ["open", "short", "load"] * 2 + ["thru"]
    thrus = [dict(type="THRU", label=f"MA6666{letter}") for letter in "ABC"]
    assert kit(standards=[*S2VNA_KIT[:6], *thrus])[-1].definition["label"] == "MA6666B"
    assert kit("вилка", "розетка", standards=[*S2VNA_KIT[:6], *thrus])[-1].definition["label"] == "MA6666C"


@pytest.mark.parametrize(("standards", "why"), [
    (S2VNA_KIT[1:], "нет описания меры «ХХ розетка»: есть OPEN -M-"),
    ([s for s in S2VNA_KIT if s["type"] != "LOAD"], "нет описания меры «СН розетка»$"),
    ([*S2VNA_KIT, dict(type="OPEN", label="OPEN 2 -F-")], "несколько описаний меры «ХХ розетка»: OPEN -F-, OPEN 2 -F-"),
    ([dict(type="OPEN", label="OPEN"), dict(type="OPEN", label=""), *S2VNA_KIT[2:]],
     "несколько описаний меры «ХХ розетка»: OPEN, без названия — верните набору заводские названия"),
])
def test_a_kit_that_leaves_a_doubt_is_refused_by_the_name_of_the_piece(standards, why):
    with pytest.raises(ProductionValidationError, match=why):
        kit(standards=standards)


def test_a_description_named_by_hand_still_decides():
    doubled = [*S2VNA_KIT, dict(type="OPEN", label="OPEN 2 -F-")]
    pieces = kit(standards=doubled, selection={"OPEN_1": "OPEN 2 -F-", "OPEN_2": "OPEN -F-"})
    assert (pieces[0].definition["label"], pieces[3].definition["label"]) == ("OPEN 2 -F-", "OPEN -F-")
    with pytest.raises(ProductionValidationError, match="Мера «OPEN 9» для OPEN_1 не найдена"):
        kit(selection={"OPEN_1": "OPEN 9"})


# ---- the 21 connections ----------------------------------------------------------------------------------------------

def test_all_21_connections_are_known_before_the_kit_is_read():
    steps = checks.phases(checks.series_of(checks.measures([plane("вилка"), plane("вилка")]), []))
    keys = [f"{kind}_p{port}" for port in (1, 2) for kind in ("open", "short", "load")] + ["thru"]
    assert [(step["key"], step["connection_no"]) for step in steps] == [(key, n) for key in keys for n in (1, 2, 3)]
    assert {step["definition"] for step in steps} == {None} and {step["connections_total"] for step in steps} == {3}
    assert (steps[0]["piece"], steps[0]["mark"], steps[0]["torque"]) == ("ХХ розетка", "6650F27-KF", "0,9 Н·м")


def test_the_next_connection_follows_what_is_measured():
    pieces = kit()
    assert checks.upcoming(checks.series_of(pieces, [])) == (checks.Series(pieces[0], False, ()), 1)
    rows = [*connected(pieces[0]), *connected(pieces[1], count=2)]
    series = checks.series_of(pieces, list(reversed(rows)))   # the order they come from the base in does not matter
    one, number = checks.upcoming(series)
    assert (one.measure.key, number) == ("short_p1", 3)
    assert [step["row"] is not None for step in checks.phases(series)] == [True] * 5 + [False] * 16
    assert checks.upcoming(checks.series_of(pieces, measured(pieces))) is None


# ---- the one repeat (14.8.2) -----------------------------------------------------------------------------------------

def test_a_repeated_piece_stands_after_its_first_series_and_decides():
    pieces = kit()
    rows = [*connected(pieces[0]), *connected(pieces[1], ratio=1.31)]
    series = checks.series_of(pieces, rows, again="short_p1")
    steps = checks.phases(series)
    assert len(steps) == 24
    assert [(step["key"], step["again"]) for step in steps[3:9]] == [("short_p1", False)] * 3 + [("short_p1", True)] * 3
    assert steps[6]["label"] == "КЗ розетка, 6650F27-DF, порт 1 — повтор"
    one, number = checks.upcoming(series)
    assert (one.measure.key, one.again, number) == ("short_p1", True, 1)   # before the pieces not measured yet
    repeated = checks.series_of(pieces, [*rows, *connected(pieces[1], ratio=0.62, again=True)], again="short_p1")
    assert checks.out_of_tolerance(series) == [] and checks.upcoming(repeated)[0].measure.key == "load_p1"
    assert {one.measure.key: one.ratio for one in checks.deciding(repeated)}["short_p1"] == 0.62
    assert [one.ratio for one in repeated if one.measure.key == "short_p1"] == [1.31, 0.62]   # both series stay


def test_only_the_one_piece_out_of_tolerance_may_be_repeated_and_only_once():
    pieces = kit()
    rows = measured(pieces, short_p1=1.31)
    series = checks.series_of(pieces, rows)
    assert checks.repeat_problem(series, "short_p1") == ""
    assert checks.repeat_problem(series, "open_p1") == "ХХ розетка в допуске — повторять её незачем"
    assert checks.repeat_problem(series, "adapter") == "Такой меры в проверке нет"
    unfinished = checks.series_of(pieces, [*connected(pieces[0], ratio=1.31, count=2)])
    assert checks.repeat_problem(unfinished, "open_p1") == "ХХ розетка: сначала снимите все три подключения"
    two = checks.series_of(pieces, measured(pieces, short_p1=1.31, thru=1.05))
    assert checks.repeat_problem(two, "short_p1").startswith("Вне допуска: КЗ п.1, перемычка. Повторить можно только одну")
    again = checks.series_of(pieces, [*rows, *connected(pieces[1], ratio=1.2, again=True)], again="short_p1")
    assert checks.repeat_problem(again, "short_p1").startswith("Повторить можно одну меру и один раз за проверку")


def test_the_edge_of_the_tolerance_is_inside_it():
    pieces = kit()
    assert checks.out_of_tolerance(checks.series_of(pieces, measured(pieces, thru=1.0))) == []


def test_the_journal_says_the_share_of_each_piece_and_both_series_of_a_repeated_one():
    pieces = kit()
    rows = measured(pieces, short_p1=1.31)
    assert checks.journal_note(checks.series_of(pieces, rows)) == (
        "Доля допуска √(U²+δ²) по мерам: ХХ п.1 0,5; КЗ п.1 1,31; СН п.1 0,5; ХХ п.2 0,5; КЗ п.2 0,5; СН п.2 0,5; "
        "перемычка 0,5")
    series = checks.series_of(pieces, [*rows, *connected(pieces[1], ratio=0.62, again=True)], again="short_p1")
    assert "; КЗ п.1 0,62 (повтор, первая серия 1,31: грязь на разъёме); СН п.1 0,5" in checks.journal_note(series, "грязь на разъёме")
