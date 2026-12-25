"""The monthly check of the VNA by the measures of 6650F27 (СТО ФРАК-002-2026, изм. 3, 14.8): which pieces it takes at the
calibration planes, how S2VNA's descriptions are matched to them, the 21 connections and the one repeat — first the rules
alone, then the bench itself with the stub agent, from what today's window sends."""

from datetime import timedelta
import re
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, update

from app.modules.production import vna_bench as bench
from app.modules.production.domain import ProductionValidationError
from app.modules.production.rf_infrastructure import RfDetailsRow, RfInterfaceRow
from app.modules.production.rf_interfaces import RfInterface
from app.modules.production.vna_check_infrastructure import VnaCheckRow
from app.modules.production.vna_port_adapters import PortPlane
from app.modules.production.vna_session_infrastructure import VnaBenchItemRow, VnaSessionRow
from app.shared.clock import as_utc, shop_moment
from app.shared.persistence import AuditEventRow
from app.workflows import vna_bench_checks as checks
from tests.workflows import test_vna_bench_api as stand
from tests.workflows.test_vna_bench_api import (KIT, annul, calibrate, calibrate_from_waiting, capture, control_heartbeat,  # noqa: F401
                                                env, gamma, grid, matings, measure, post, production_api, session_path, state,
                                                straight, taken_off, tokens_api, touchstone, weekly_ready)
from tests.warehouse.test_vna_jobs import S2_INSTRUMENT
from tests.workflows.test_vna_bench_api_more import _port_adapters

def plane(connector: str | None, series: str = "3.5mm", number: str = "ВО.001") -> PortPlane:
    return PortPlane("card", number, "B", connector and RfInterface(
        series, connector, "штырь" if connector == "вилка" else "гнездо"))


def kit(first="вилка", second="вилка", standards=KIT, selection=None):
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
    ("вилка", "вилка", "FF"), ("розетка", "розетка", "MM"), ("вилка", "розетка", "FM")])
def test_a_kit_of_both_connectors_needs_nobody_to_choose(first, second, letters):
    """S2VNA names the connector of the measure itself (РЭ ч. 2, с. 493): «-F-» goes on a plug. Its load names none."""
    pieces = kit(first, second)
    assert [piece.definition["label"] for piece in pieces] == [label for letter in letters for label in (
        f"OPEN -{letter}-", f"SHORT -{letter}-", "BROADBAND LOAD")] + ["THRU"]
    assert pieces[1].definition == next(s for s in KIT if s["label"] == f"SHORT -{letters[0]}-")   # with everything S2VNA knows of it


def test_a_kit_that_does_not_name_its_connectors_is_taken_while_there_is_no_choice():
    plain = [dict(type=kind, label=kind.lower()) for kind in ("OPEN", "SHORT", "LOAD", "THRU")]
    assert [piece.definition["label"] for piece in kit(standards=plain)] == ["open", "short", "load"] * 2 + ["thru"]
    named = [*KIT[:4], *(dict(type="LOAD", label=f"LOAD -{letter}-") for letter in "MF"),
             *(dict(type="THRU", label=f"MA6666{letter}") for letter in "ABC")]
    assert [piece.definition["label"] for piece in kit(standards=named)[-2:]] == ["LOAD -F-", "MA6666B"]
    assert [piece.definition["label"] for piece in kit("вилка", "розетка", standards=named)[-2:]] == ["LOAD -M-", "MA6666C"]


@pytest.mark.parametrize(("standards", "why"), [
    ([s for s in KIT if s["label"] != "OPEN -F-"], "нет описания меры «ХХ розетка»: есть OPEN -M-"),
    ([s for s in KIT if s["type"] != "LOAD"], "нет описания меры «СН розетка»$"),
    ([*KIT, dict(type="OPEN", label="OPEN 2 -F-")], "несколько описаний меры «ХХ розетка»: OPEN -F-, OPEN 2 -F-"),
    ([dict(type="OPEN", label="OPEN"), dict(type="OPEN", label=""), *KIT[2:]],
     "несколько описаний меры «ХХ розетка»: OPEN, без названия — верните набору заводские названия"),
])
def test_a_kit_that_leaves_a_doubt_is_refused_by_the_name_of_the_piece(standards, why):
    with pytest.raises(ProductionValidationError, match=why):
        kit(standards=standards)


def test_a_description_named_by_hand_still_decides():
    doubled = [*KIT, dict(type="OPEN", label="OPEN 2 -F-")]
    pieces = kit(standards=doubled, selection={"OPEN_1": "OPEN 2 -F-", "OPEN_2": "OPEN -F-"})
    assert (pieces[0].definition["label"], pieces[3].definition["label"]) == ("OPEN 2 -F-", "OPEN -F-")
    with pytest.raises(ProductionValidationError, match="Мера «OPEN 9» для OPEN_1 не найдена"):
        kit(selection={"OPEN_1": "OPEN 9"})


# ---- the 21 connections ----------------------------------------------------------------------------------------------

def test_all_21_connections_are_known_before_the_kit_is_read():
    steps = checks.kit_phases(checks.series_of(checks.measures([plane("вилка"), plane("вилка")]), []))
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
    assert [step["row"] is not None for step in checks.kit_phases(series)] == [True] * 5 + [False] * 16
    assert checks.upcoming(checks.series_of(pieces, measured(pieces))) is None


# ---- the one repeat (14.8.2) -----------------------------------------------------------------------------------------

def test_a_repeated_piece_stands_after_its_first_series_and_decides():
    pieces = kit()
    rows = [*connected(pieces[0]), *connected(pieces[1], ratio=1.31)]
    series = checks.series_of(pieces, rows, again=["short_p1"])
    steps = checks.kit_phases(series)
    assert len(steps) == 24
    assert [(step["key"], step["again"]) for step in steps[3:9]] == [("short_p1", False)] * 3 + [("short_p1", True)] * 3
    assert steps[6]["label"] == "КЗ розетка, 6650F27-DF, порт 1 — повтор"
    one, number = checks.upcoming(series)
    assert (one.measure.key, one.again, number) == ("short_p1", True, 1)   # before the pieces not measured yet
    repeated = checks.series_of(pieces, [*rows, *connected(pieces[1], ratio=0.62, again=True)], again=["short_p1"])
    assert checks.out_of_tolerance(series) == [] and checks.upcoming(repeated)[0].measure.key == "load_p1"
    assert {one.measure.key: one.ratio for one in checks.deciding(repeated)}["short_p1"] == 0.62
    assert [one.ratio for one in repeated if one.measure.key == "short_p1"] == [1.31, 0.62]   # both series stay


def test_only_the_one_piece_out_of_tolerance_may_be_repeated_and_only_once():
    pieces = kit()
    rows = measured(pieces, short_p1=1.31)
    series = checks.series_of(pieces, rows)
    assert checks.repeat_problem(series, "short_p1") == ""
    assert checks.repeat_problem(series, "open_p1") == "ХХ розетка, 6650F27-KF, порт 1: в допуске — повторять незачем"
    assert checks.repeat_problem(series, "adapter") == "Такой меры в проверке нет"
    unfinished = checks.series_of(pieces, [*connected(pieces[0], ratio=1.31, count=2)])
    assert checks.repeat_problem(unfinished, "open_p1") == "ХХ розетка, 6650F27-KF, порт 1: сначала снимите все три подключения"
    two = checks.series_of(pieces, measured(pieces, short_p1=1.31, thru=1.05))
    assert checks.repeat_problem(two, "short_p1") == (
        "Вне допуска: КЗ розетка, перемычка. Повторить можно только одну меру (СТО 14.8.2) — проведите проверку заново")
    again = checks.series_of(pieces, [*rows, *connected(pieces[1], ratio=1.2, again=True)], again=["short_p1"])
    assert checks.repeat_problem(again, "short_p1").startswith("Повторить можно одну меру и один раз за проверку")


def test_the_load_out_at_both_plugs_is_one_piece_and_at_a_plug_and_a_socket_two():
    """14.8.2 speaks of the physical piece: two plugs take the same load in turn, a plug and a socket — two different ones."""
    out = dict(load_p1=1.31, load_p2=1.18)
    plugs_, mixed = kit(), kit("вилка", "розетка")
    series = checks.series_of(plugs_, measured(plugs_, **out))
    assert [checks.repeat_problem(series, key) for key in out] == ["", ""]   # named by either of its places
    assert checks.piece_view(checks.out_of_tolerance(series)) == {
        "measure": "load_p1", "places": ["load_p1", "load_p2"], "label": "СН розетка, 6650F27-LF, порты 1 и 2"}
    series = checks.series_of(mixed, measured(mixed, **out))
    assert checks.repeat_problem(series, "load_p1").startswith("Вне допуска: СН розетка, СН вилка. Повторить можно только одну меру")
    three = checks.series_of(plugs_, measured(plugs_, **out, open_p1=1.02))
    assert checks.repeat_problem(three, "load_p1").startswith("Вне допуска: ХХ розетка, СН розетка. ")


@pytest.mark.parametrize("bad", [
    dict(ratio=1.2), dict(result_text="Δ отражения 0,8 ≤ 0,61 дБ — не годен")])   # the second — as a connection was kept before #1616
def test_the_only_repeat_is_not_given_where_it_can_no_longer_help(bad):
    """The short of port 1 is out by its three connections. One connection puts a piece out (14.8.1): with another piece out too the
    check cannot pass any more; the same short out at port 2 is repeated at both ports, once its three connections are made."""
    pieces = kit()

    def asked(*rows):
        return checks.repeat_problem(checks.series_of(pieces, [*connected(pieces[0]), *connected(pieces[1], ratio=1.31), *rows]), "short_p1")

    def first(piece, result):
        return SimpleNamespace(target=piece.target, standard=piece.kind, connection_no=1, result=result)
    good = dict(ratio=0.9, result_text="Δ отражения 0,1 ≤ 0,61 дБ — годен")
    assert asked(first(pieces[2], good)) == asked(*connected(pieces[2]), *connected(pieces[3]), first(pieces[4], good)) == ""
    assert asked(first(pieces[2], bad)) == (
        "Вне допуска: КЗ розетка, СН розетка. Повторить можно только одну меру (СТО 14.8.2) — проведите проверку заново")
    assert asked(*connected(pieces[2]), *connected(pieces[3]), first(pieces[4], bad)) == (
        "КЗ розетка, 6650F27-DF, порт 2: сначала снимите все три подключения")


def test_the_edge_of_the_tolerance_is_inside_it():
    pieces = kit()
    assert checks.out_of_tolerance(checks.series_of(pieces, measured(pieces, thru=1.0))) == []


def test_the_journal_says_the_share_of_each_piece_and_both_series_of_a_repeated_one():
    pieces = kit()
    rows = measured(pieces, short_p1=1.31)
    assert checks.journal_note(checks.series_of(pieces, rows)) == (
        "Доля допуска по мерам: ХХ п.1 0,5; КЗ п.1 1,31; СН п.1 0,5; ХХ п.2 0,5; КЗ п.2 0,5; СН п.2 0,5; "
        "перемычка 0,5")
    series = checks.series_of(pieces, [*rows, *connected(pieces[1], ratio=0.62, again=True)], again=["short_p1"])
    note = checks.journal_note(series, "грязь на разъёме")
    assert "; КЗ п.1 0,62 (повтор, первая серия 1,31); СН п.1 0,5; " in note
    assert note.endswith("; перемычка 0,5. Причина повтора: грязь на разъёме")


def test_a_share_next_to_the_limit_is_told_from_it():
    assert [checks.share_text(share) for share in (0.4, 0.99, 0.997, 0.9999, 1, 1.004, 1.0004, 1.000001, 1.01, 1.31, 1000)] == [
        "0,4", "0,99", "0,997", "0,9999", "1", "1,004", "1,0004", "1,000001", "1,01", "1,31", "1000"]
    pieces = kit()
    rows = [*measured(pieces, short_p1=1.004), *connected(pieces[1], ratio=0.997, again=True)]
    assert "; КЗ п.1 0,997 (повтор, первая серия 1,004); " in checks.journal_note(checks.series_of(pieces, rows, again=["short_p1"]))


@pytest.mark.parametrize(("results", "words"), [
    ([dict(ratio=0.4), dict(ratio=1.31, deviation=0.8, limit=0.61)], "ХХ п.2 — Δ отражения 0,8 дБ при пределе 0,61 дБ"),
    ([dict(ratio=1.31, deviation=0.8, limit=0.61, again=True)], "ХХ п.2, повтор — Δ отражения 0,8 дБ при пределе 0,61 дБ"),
    ([dict(ratio=1.0, deviation=0.61, limit=0.61)], ""),
    ([dict(ratio=1.0004, deviation=0.61024, limit=0.61)], "ХХ п.2 — Δ отражения 0,6102 дБ при пределе 0,61 дБ"),   # over, and seen to be over
    # Before #1616 the first two connections kept their words alone.
    ([dict(result_text="Δ отражения 0,8 ≤ 0,61 дБ — не годен"), dict(result_text="Δ отражения 0,1 ≤ 0,61 дБ — годен")],
     "ХХ п.2 — Δ отражения 0,8 ≤ 0,61 дБ — не годен"),
    ([dict(result_text="Δ отражения 0,1 ≤ 0,61 дБ — годен"), {}], ""),
])
def test_a_series_out_of_tolerance_is_told_in_words_whole_or_not(results, words):
    assert checks.out_text([SimpleNamespace(target="port2", standard="OPEN", result=result) for result in results]) == words


def test_a_number_over_its_limit_is_written_as_over_it():
    assert [checks.compared_text(*of) for of in (("OPEN", 0.8, 0.61, 1.31), ("OPEN", 0.61, 0.61, 1.0), ("LOAD", 0.012, 0.035, 0.34),
                                                 ("THRU", 0.0, 1000.0, 0.0), ("LOAD", 0.03514, 0.035, 1.004), ("LOAD", 0.0349, 0.035, 0.997))] == [
        "Δ отражения 0,8 > 0,61 дБ", "Δ отражения 0,61 ≤ 0,61 дБ", "|Г| 0,012 ≤ 0,035", "ΔS21 0 дБ", "|Г| 0,0351 > 0,035", "|Г| 0,035 ≤ 0,035"]


def test_the_words_of_a_series_follow_what_is_compared():
    out = dict(ratio=2.0, deviation=0.5, limit=0.25)
    said = [checks.out_text([SimpleNamespace(target=target, standard=standard, result=out)])
            for target, standard in (("port1", "LOAD"), ("thru", "THRU"))]
    assert said == ["СН п.1 — |Г| 0,5 при пределе 0,25", "перемычка — ΔS21 0,5 дБ при пределе 0,25 дБ"]
    assert checks.journal_note([], "", said) == (
        "Доля допуска по мерам: . Вне допуска до этой проверки: СН п.1 — |Г| 0,5 при пределе 0,25; "
        "перемычка — ΔS21 0,5 дБ при пределе 0,25 дБ")


# ---- on the bench ----------------------------------------------------------------------------------------------------

def plugs(env, series="SMA"):  # noqa: F811
    """The shop's port cables end in an SMA plug (C50SMNM.2); those of the shared fixture — in a 3,5 мм socket."""
    with env["sessions"]() as session:
        for key in ("cable1", "cable2"):
            end = session.scalar(select(RfInterfaceRow).where(RfInterfaceRow.instrument_id == env["ids"][key],
                                                              RfInterfaceRow.series != "N"))
            end.series, end.body, end.center = series, "вилка", "штырь"
        session.commit()


@pytest.fixture()
def monthly(env):  # noqa: F811
    """A calibrated bench with the shop's cables."""
    plugs(env)
    calibrate(env)
    return env


@pytest.fixture()
def measuring(env):  # noqa: F811
    """The same on a stand the СИ of the shared fixture goes on without an adapter: a socket on port 1, a plug on port 2."""
    straight(env)
    calibrate(env)
    return env


def begin(env, expect=200):  # noqa: F811
    """What today's window sends: the kind of the check and nothing else."""
    control_heartbeat(env["agent"], version=checks.KIT_AGENT)
    view = state(env)
    answer = post(env, session_path(view, "/checks"), {"version": view["session"]["version"], "kind": "monthly"}, expect)
    if expect == 200:
        env["stub"].drive()
    return answer


def check_of(env):  # noqa: F811
    return state(env)["session"]["checks"][-1]


def press(env, *, wrong=(), times=None):  # noqa: F811
    """«Измерить» until the check waits for nothing (or `times` times); a piece in `wrong` is connected wrong: a load stands
    in its place, in the place of a load — an open."""
    done = 0
    while times is None or done < times:
        view = state(env)
        check = view["session"]["checks"][-1]
        phase = next((p for p in check["phases"] if p["status"] == "pending"), None)
        if phase is None:
            return
        kind = phase["key"].split("_")[0].upper()
        mistaken = ("kit", KIT[0]) if kind == "LOAD" else ("load",)
        env["stub"].connected = mistaken if phase["key"] in wrong else ("kit", next(m for m in KIT if m["type"] == kind))
        post(env, session_path(view, f"/checks/{check['id']}/next"), {"version": view["session"]["version"]})
        env["stub"].drive()
        done += 1


def repeat(env, measure_, reason="грязь на разъёме", expect=200):  # noqa: F811
    view = state(env)
    check = view["session"]["checks"][-1]
    return post(env, session_path(view, f"/checks/{check['id']}/repeat"),
                {"version": view["session"]["version"], "measure": measure_, "reason": reason}, expect)


def recalibrate(env):  # noqa: F811
    """«Калибровать АКМ» again, five minutes later in the same session."""
    env["clock"].now += timedelta(minutes=5)
    control_heartbeat(env["agent"], version=checks.KIT_AGENT)
    calibrate_from_waiting(env, state(env))


def shop(moment) -> str:
    return f"{shop_moment(moment):%d.%m.%Y %H:%M}"


def masked(said: str) -> str:
    """What was out of tolerance, without the measured numbers."""
    return re.sub(r"(отражения|\|Г\||пределе|ΔS21) \d+(?:,\d+)?", r"\1 N", said)


def left_out(note: str) -> list[str]:
    """What the row names of earlier checks, the measured numbers masked."""
    _own, *tail = note.split(". Вне допуска до этой проверки: ")
    return masked(tail[0]).split("; ") if tail else []


def journal(env):  # noqa: F811
    with env["sessions"]() as session:
        return [(row.passed, row.note) for row in session.scalars(select(VnaCheckRow).where(
            VnaCheckRow.kind == "kit_standards").order_by(VnaCheckRow.recorded_at))]


@pytest.mark.parametrize(("planes", "piece", "mark", "torque"), [
    ("port adapters", "ХХ розетка", "6650F27-KF", "0,9 Н·м"),   # 3,5 мм plugs, the outer ends of the permanent adapters
    ("bare cables", "ХХ розетка", "6650F27-KF", "0,56 Н·м"),    # SMA plugs of the cables themselves
    ("sockets", "ХХ вилка", "6650F27-KM", "0,9 Н·м"),
])
def test_a_kit_of_both_connectors_passes_from_what_todays_window_sends(env, planes, piece, mark, torque):  # noqa: F811
    if planes == "port adapters":
        _port_adapters(env)
    elif planes == "bare cables":
        plugs(env)
    calibrate(env)
    control_heartbeat(env["agent"], version=checks.KIT_AGENT)
    view = state(env)
    begun = post(env, session_path(view, "/checks"), {"version": view["session"]["version"], "kind": "monthly"})
    waiting = begun["session"]["checks"][-1]   # the agent has not read the kit yet
    assert waiting["status"] == "running" and [p["status"] for p in waiting["phases"]] == ["pending"] * 21
    env["stub"].drive()
    check = check_of(env)
    assert (check["status"], check["refusal"], check["can_repeat"], check["repeated"]) == ("pending", None, None, None)
    first = check["phases"][0]
    assert (first["label"], first["piece"], first["mark"], first["torque"]) == (f"{piece}, {mark}, порт 1", piece, mark, torque)
    press(env)
    check = check_of(env)
    assert (check["status"], len(check["phases"])) == ("passed", 21), check
    assert check["result_text"] == "худшая доля допуска 0 ≤ 1"   # the pieces of the stub are ideal
    assert "перемычка" not in check["phases"][-1]["result_text"] and "ΔS21" in check["phases"][-1]["result_text"]
    [(passed, note)] = journal(env)
    assert passed and note.startswith("Доля допуска по мерам: ХХ п.1 ") and "; перемычка " in note
    with env["sessions"]() as session:
        assert session.scalar(select(func.count()).select_from(VnaBenchItemRow).where(VnaBenchItemRow.kind == "kit_standards")) == 21
    assert [(due["kind"], due["status"]) for due in state(env)["due"]] == [("weekly", "due"), ("monthly", "ok")]


def test_the_labels_in_s2vna_leave_a_doubt_and_the_check_says_which_piece(monthly, monkeypatch):
    monkeypatch.setattr(stand, "KIT", [dict(type="OPEN", label="OPEN 1"), dict(type="OPEN", label="OPEN 2"), *KIT[2:]])
    begin(monthly)
    check = check_of(monthly)
    assert check["status"] == "refused" and "несколько описаний меры «ХХ розетка»: OPEN 1, OPEN 2" in check["refusal"]["message"]


def test_a_plane_without_a_described_connector_is_refused_before_anything_is_moved(monthly):
    with monthly["sessions"]() as session:
        for row in session.scalars(select(RfInterfaceRow).where(RfInterfaceRow.instrument_id == monthly["ids"]["cable2"])):
            session.delete(row)
        session.get(RfDetailsRow, monthly["ids"]["cable2"]).confirmed = False
        session.commit()
    refusal = begin(monthly, expect=422)["detail"]
    assert "не указаны разъёмы — неизвестно, какую меру 6650F27 на него ставить" in str(refusal)
    assert state(monthly)["session"]["checks"] == []


def test_an_agent_that_drops_the_short_is_to_update_before_anything_is_connected(monthly):
    """S2VNA calls it «SHOR» and an agent before 2.16.1 drops it: the kit would look broken. It updates itself between sessions."""
    control_heartbeat(monthly["agent"], version="2.16.0")
    view, before = state(monthly), matings(monthly, monthly["ids"]["kit"])
    refusal = post(monthly, session_path(view, "/checks"), {"version": view["session"]["version"], "kind": "monthly"}, 409)
    assert refusal["detail"] == {"code": "agent_update", "message": (
        "На ПК с ВАЦ агент 2.16.0, ежемесячной проверке нужен 2.16.1 или новее. Закройте сеанс — агент обновится, затем начните "
        "проверку заново")}
    after = state(monthly)
    assert (after["session"]["version"], after["session"]["checks"]) == (view["session"]["version"], [])
    assert matings(monthly, monthly["ids"]["kit"]) == before
    begin(monthly)
    assert check_of(monthly)["status"] == "pending"


def test_a_card_changed_in_the_middle_of_a_check_is_named_and_the_check_goes_on_once_it_is_right(monthly):
    """The window would wait for the kit forever: «Агент читает описания мер…»."""
    def connector(series):   # of the cable's end at port 2
        with monthly["sessions"]() as session:
            session.get(RfInterfaceRow, (monthly["ids"]["cable2"], 2)).series = series
            session.commit()
    begin(monthly)
    press(monthly, times=2)
    connector("N")
    check = check_of(monthly)
    assert (check["status"], check["phases"]) == ("refused", [])
    assert check["refusal"]["code"] == "kit_choice" and re.fullmatch(
        r"Порт 2: у \S+ разъём N, меры 6650F27 — 3,5 мм, к нему они не подходят\. Исправьте карточку или закройте сеанс",
        check["refusal"]["message"])
    view, before = state(monthly), matings(monthly, monthly["ids"]["kit"])
    refused = post(monthly, session_path(view, f"/checks/{check['id']}/next"), {"version": view["session"]["version"]}, 409)
    assert refused["detail"] == check["refusal"] and matings(monthly, monthly["ids"]["kit"]) == before   # the same words
    connector("SMA")
    assert [p["status"] for p in check_of(monthly)["phases"][:3]] == ["passed", "passed", "pending"]
    press(monthly)
    assert check_of(monthly)["status"] == "passed"


def test_a_piece_connected_wrong_is_taken_once_more_before_the_next_one(monthly):
    begin(monthly)
    press(monthly, wrong={"short_p1"}, times=6)
    check = check_of(monthly)
    assert [p["status"] for p in check["phases"][2:7]] == ["passed", "failed", "failed", "failed", "pending"]   # said at once
    assert check["can_repeat"] == {"measure": "short_p1", "places": ["short_p1"], "label": "КЗ розетка, 6650F27-DF, порт 1"}
    repeat(monthly, "short_p1", "  не затянул   ключом ")
    check = check_of(monthly)
    assert (len(check["phases"]), check["can_repeat"]) == (24, None)
    assert (check["repeated"]["label"], check["repeated"]["reason"]) == ("КЗ розетка, 6650F27-DF, порт 1", "не затянул ключом")
    assert [(p["key"], p["again"], p["status"]) for p in check["phases"][6:10]] == [
        ("short_p1", True, "pending")] * 3 + [("load_p1", False, "pending")]
    press(monthly)
    assert check_of(monthly)["status"] == "passed"
    [(passed, note)] = journal(monthly)   # one check, one row: the repeated series decides, the first one is named
    assert passed and "(повтор, первая серия " in note and note.count("не затянул ключом") == 1


def told(env, event_type):  # noqa: F811
    """The events of the VNA's audit: by whom, and what they say besides the ids of the session and the check, the numbers masked."""
    with env["sessions"]() as session:
        found = session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == event_type)
                                .order_by(AuditEventRow.occurred_at)).all()
        assert {row.aggregate_id for row in found} <= {UUID(S2_INSTRUMENT)}
        return [(row.actor_name, {key: [masked(one) for one in value] if key == "out" else value
                                  for key, value in row.details.items() if not key.endswith("_id")}) for row in found]


def test_every_repeat_asked_for_is_kept_and_journaled_at_once_even_if_it_is_never_finished(monthly):
    """23.12.2026: the reason and its author lived in the session alone, and a second repeat of the check, under a new calibration,
    took the place of the first."""
    begin(monthly)
    press(monthly, wrong={"open_p1"}, times=3)
    repeat(monthly, "open_p1", "грязь на разъёме")
    asked = ("Admin", {"piece": "ХХ розетка, 6650F27-KF, порт 1", "out": ["ХХ п.1 — Δ отражения N дБ при пределе N дБ"],
                       "reason": "грязь на разъёме"})
    assert told(monthly, "production.vna_check_repeat_asked") == [asked]   # before a single connection of it
    press(monthly, times=1)
    assert (check_of(monthly)["dropped"], check_of(monthly)["journaled"]) == ([], False)
    recalibrate(monthly)
    ended = check_of(monthly)
    [dropped] = ended["dropped"]   # out of the count, not out of sight
    assert (dropped["label"], dropped["reason"], dropped["by"], dropped["made"]) == (
        "ХХ розетка, 6650F27-KF, порт 1", "грязь на разъёме", "Admin", 1)
    assert (ended["repeated"], ended["journaled"]) == (None, False)   # the check itself starts from its first piece
    press(monthly, wrong={"open_p1"}, times=3)
    repeat(monthly, "open_p1", "мера стояла не до конца")
    check = check_of(monthly)
    assert check["repeated"]["reason"] == "мера стояла не до конца"   # the one in force
    assert [one["reason"] for one in check["dropped"]] == ["грязь на разъёме"]
    press(monthly, times=2)
    assert [one["made"] for one in check_of(monthly)["dropped"]] == [1]   # its own connection, not those of the repeat in force
    assert told(monthly, "production.vna_check_repeat_asked") == [asked, (asked[0], {**asked[1], "reason": "мера стояла не до конца"})]
    with monthly["sessions"]() as session:
        kept = session.scalars(select(VnaSessionRow)).one().snapshot["kit_repeats"][check["id"]]
    assert [one["reason"] for one in kept] == ["грязь на разъёме", "мера стояла не до конца"]
    assert len({one["check_id"] for one in kept}) == 2   # each of its own calibration


def test_two_windows_ask_for_a_repeat_and_the_second_answers_an_old_screen(monthly):
    begin(monthly)
    press(monthly, wrong={"open_p1"}, times=3)
    seen = state(monthly)
    check = seen["session"]["checks"][-1]
    ask = {"version": seen["session"]["version"], "measure": "open_p1"}
    post(monthly, session_path(seen, f"/checks/{check['id']}/repeat"), {**ask, "reason": "грязь на разъёме"})
    refusal = post(monthly, session_path(seen, f"/checks/{check['id']}/repeat"), {**ask, "reason": "не та мера"}, 409)
    assert refusal["detail"]["code"] == "stale"
    assert check_of(monthly)["repeated"]["reason"] == "грязь на разъёме"
    assert [said["reason"] for _who, said in told(monthly, "production.vna_check_repeat_asked")] == ["грязь на разъёме"]


def test_a_check_left_for_a_new_one_is_journaled_with_what_was_out_and_its_rows_stay(monthly):
    """Two pieces out: the check cannot pass any more. The operator begins anew under the same calibration."""
    begin(monthly)
    begin(monthly)
    assert told(monthly, checks.ABANDONED) == []   # nothing was connected in the first one
    press(monthly, wrong={"open_p1", "short_p1"}, times=5)
    left = check_of(monthly)["id"]
    begin(monthly)
    assert told(monthly, checks.ABANDONED) == [("Admin", {"operator": "Admin", "made": 5, "last_at": as_utc(monthly["clock"].now).isoformat(), "out": [
        "ХХ п.1 — Δ отражения N дБ при пределе N дБ", "КЗ п.1 — Δ отражения N дБ при пределе N дБ"]})]   # the short by two connections of three
    begin(monthly)   # over one with nothing connected yet: what was left before it has been said
    assert len(told(monthly, checks.ABANDONED)) == 1
    press(monthly, times=2)
    begin(monthly)   # and this one is left too: the last of them, whatever was left before
    assert [said["made"] for _who, said in told(monthly, checks.ABANDONED)] == [5, 2]
    with monthly["sessions"]() as session:
        assert session.scalar(select(func.count()).select_from(VnaBenchItemRow).where(VnaBenchItemRow.run_id == UUID(left))) == 5
    press(monthly)
    assert check_of(monthly)["status"] == "passed"
    assert len(left_out(journal(monthly)[-1][1])) == 2   # and the row of the new one names them
    begin(monthly)
    assert len(told(monthly, checks.ABANDONED)) == 2   # a check that is over is left behind by nobody


def test_a_window_that_has_not_seen_the_last_connection_does_not_begin_a_new_check_instead(monthly):
    """Two windows: one asks «начать заново?» about three connections, the other goes on meanwhile. The consent was to lose three."""
    begin(monthly)
    press(monthly, times=3)
    asked = state(monthly)
    press(monthly, times=1)
    refusal = post(monthly, session_path(asked, "/checks"), {"version": asked["session"]["version"], "kind": "monthly"}, 409)["detail"]
    assert refusal["code"] == "stale"
    check = check_of(monthly)
    assert (check["id"], [p["status"] for p in check["phases"]].count("passed")) == (asked["session"]["checks"][-1]["id"], 4)
    assert told(monthly, checks.ABANDONED) == []


def test_a_repeat_left_for_a_new_check_is_journaled_the_failed_check_is_already_in_the_journal(monthly):
    begin(monthly)
    press(monthly, wrong={"thru"})
    repeat(monthly, "thru")
    press(monthly, times=2)
    begin(monthly)
    assert told(monthly, checks.ABANDONED) == [("Admin", {"operator": "Admin", "made": 2, "last_at": as_utc(monthly["clock"].now).isoformat(), "out": []})]
    assert [passed for passed, _note in journal(monthly)] == [False]


def test_a_load_out_at_both_ports_is_repeated_at_both_for_one_reason(monthly):
    """14.8.2, «одна мера»: the stand ends in two plugs, so one and the same load is dirty at port 1 and at port 2."""
    begin(monthly)
    press(monthly, wrong={"load_p1", "load_p2"}, times=16)   # at port 1 whole, at port 2 by its first connection: a repeat now would miss it
    assert check_of(monthly)["can_repeat"] is None
    assert repeat(monthly, "load_p1", expect=409)["detail"] == {
        "code": "repeat_refused", "message": "СН розетка, 6650F27-LF, порт 2: сначала снимите все три подключения"}
    press(monthly, wrong={"load_p1", "load_p2"})
    check = check_of(monthly)
    both = {"measure": "load_p1", "places": ["load_p1", "load_p2"], "label": "СН розетка, 6650F27-LF, порты 1 и 2"}
    assert (check["status"], check["can_repeat"]) == ("failed", both)
    before = matings(monthly, monthly["ids"]["kit"])
    repeat(monthly, "load_p2")   # named by either of its places
    check = check_of(monthly)
    assert {key: check["repeated"][key] for key in both} == both and check["can_repeat"] is None
    [(_who, said)] = told(monthly, "production.vna_check_repeat_asked")
    assert (said["piece"], said["out"]) == (both["label"], [f"СН п.{port} — |Г| N при пределе N" for port in (1, 2)])
    assert [(p["key"], p["status"]) for p in check["phases"] if p["again"]] == [
        (key, "pending") for key in ("load_p1", "load_p2") for _ in range(3)]
    press(monthly, times=3)
    assert check_of(monthly)["status"] == "pending" and len(journal(monthly)) == 1   # the other port is still to come
    press(monthly)
    assert check_of(monthly)["status"] == "passed"
    assert matings(monthly, monthly["ids"]["kit"]) == before + 6
    (failed, _), (passed, note) = journal(monthly)
    assert (failed, passed) == (False, True)
    assert note.count("(повтор, первая серия ") == 2 and note.endswith(". Причина повтора: грязь на разъёме")
    over = check_of(monthly)
    monthly["clock"].now += timedelta(minutes=5)
    control_heartbeat(monthly["agent"])
    calibrate_from_waiting(monthly, state(monthly))
    now = check_of(monthly)   # a finished repeat is read the same under any calibration; its piece is off the cables: the ACM was there
    assert over["on_cables"] and {**now, "version": over["version"], "on_cables": over["on_cables"]} == over and now["on_cables"] is None


@pytest.mark.parametrize(("waits_for", "code"), [
    *((waits_for, "calibration_expired") for waits_for in ("a piece", "a card changed", "labels in doubt", "nothing")),
    ("its own turn: a newer check was begun", "stale")])
def test_a_refused_press_counts_a_joint_only_when_a_piece_was_asked_for(monthly, monkeypatch, waits_for, code):
    """The calibration is over, «Измерить» refused: the piece was on the port all the same. With no piece asked for there was none."""
    cables = [monthly["ids"][key] for key in ("cable1", "cable2")]
    if waits_for == "labels in doubt":
        monkeypatch.setattr(stand, "KIT", [dict(type="OPEN", label="OPEN 1"), dict(type="OPEN", label="OPEN 2"), *KIT[2:]])
    begin(monthly)
    press(monthly, times={"labels in doubt": 0, "nothing": 21}.get(waits_for, 1))
    if waits_for == "a card changed":
        with monthly["sessions"]() as session:
            session.get(RfInterfaceRow, (cables[1], 2)).series = "N"
            session.commit()
    if code == "stale":
        begin(monthly)
    before = [matings(monthly, cable) for cable in cables]
    monthly["clock"].now += timedelta(hours=4, minutes=1)
    control_heartbeat(monthly["agent"])
    view = state(monthly)
    check = view["session"]["checks"][0]["id"]
    refusal = post(monthly, session_path(view, f"/checks/{check}/next"), {"version": view["session"]["version"]}, 409)
    assert refusal["detail"]["code"] == code
    assert [matings(monthly, cable) - count for cable, count in zip(cables, before)] == [1 if waits_for == "a piece" else 0, 0]
    with monthly["sessions"]() as session:
        assert not session.scalar(select(func.count()).select_from(AuditEventRow).where(
            AuditEventRow.event_type == "production.vna_bench_matings_not_counted"))
        # Asked past the refusal, whatever its code: the older check must not answer with the piece it once waited for.
        asked = checks._phase_matings(SimpleNamespace(session=session), session.scalars(select(VnaSessionRow)).one(), check)
        assert bool(asked) == (waits_for == "a piece")


def test_a_repeated_piece_is_screwed_on_anew_and_the_ledger_counts_it(monthly):
    """10.7: every real mating is counted. A repeat is three more — not the connections of the first series once again."""
    def mated():
        return matings(monthly, monthly["ids"]["kit"]), matings(monthly, monthly["ids"]["cable1"])
    begin(monthly)
    kit_before, cable_before = mated()
    press(monthly, wrong={"short_p1"}, times=6)
    assert mated() == (kit_before + 6, cable_before + 6)
    repeat(monthly, "short_p1")
    assert mated() == (kit_before + 6, cable_before + 6)   # asked for, nothing is connected yet
    press(monthly, times=3)
    assert mated() == (kit_before + 9, cable_before + 9)


def test_a_piece_taken_off_for_the_repeat_is_counted_again_when_it_comes_back(monthly):
    begin(monthly)
    press(monthly, wrong={"short_p1"}, times=6)
    monthly["stub"].corrupt = 1
    press(monthly, times=1)   # the load is on port 1, its file came broken: the same connection would be swept again
    before = matings(monthly, monthly["ids"]["kit"])
    repeat(monthly, "short_p1")
    press(monthly, times=3)
    press(monthly, times=1)   # the load once more, after the short has stood in its place
    assert matings(monthly, monthly["ids"]["kit"]) == before + 4


def test_a_failed_check_stops_the_measurements_until_the_repeat_is_over(measuring):
    """The thru is the last piece: the row of the failed check is written at once, and the stop with it."""
    begin(measuring)
    press(measuring, wrong={"thru"})
    check = check_of(measuring)
    assert check["status"] == "failed" and check["can_repeat"]["measure"] == "thru"
    view = state(measuring)
    assert measure(measuring, view, expect=409)["detail"]["code"] == "control_failed"
    repeat(measuring, "thru")
    check = check_of(measuring)
    assert (check["status"], check["finished_at"]) == ("pending", None)
    assert measure(measuring, state(measuring), expect=409)["detail"]["code"] == "control_failed"   # asked for, not passed yet
    press(measuring)
    assert check_of(measuring)["status"] == "passed"
    assert [passed for passed, _note in journal(measuring)] == [False, True]   # both decisions stay
    measuring["stub"].connected = None
    assert measure(measuring, state(measuring), expect=409)["detail"]["code"] == "check_piece"   # the thru is still there
    taken_off(measuring)
    measure(measuring, state(measuring))


def test_an_annulled_failure_lets_the_bench_measure_and_the_check_still_reads_failed(measuring):
    """The way out of a stop no repeat can lift: annulled in the VNA's card, the open session goes on measuring. The office does not see
    the cables: the thru comes off by the word of the operator."""
    begin(measuring)
    press(measuring, wrong={"thru"})
    assert measure(measuring, state(measuring), expect=409)["detail"]["code"] == "control_failed"
    annul(measuring, "kit_standards", "предел перемычки не учитывал её потерь")
    view = state(measuring)
    assert [due["status"] for due in view["due"]] == ["due", "due"]   # as if no check had been made yet: warns, stops nothing
    assert check_of(measuring)["status"] == "failed" and [passed for passed, _note in journal(measuring)] == [False]
    measuring["stub"].connected = None
    assert measure(measuring, view, expect=409)["detail"]["code"] == "check_piece"
    measure(measuring, taken_off(measuring))


def test_a_repeat_that_fails_too_leaves_the_check_failed(monthly):
    begin(monthly)
    press(monthly, wrong={"thru"})
    repeat(monthly, "thru")
    press(monthly, wrong={"thru"})
    check = check_of(monthly)
    assert (check["status"], check["can_repeat"]) == ("failed", None)
    assert "один раз за проверку" in repeat(monthly, "thru", expect=409)["detail"]["message"]
    assert [passed for passed, _note in journal(monthly)] == [False, False]


def test_a_check_opened_by_the_repeat_goes_on_after_another_run(monthly):
    """The window keeps an unfinished check by `finished_at`: another run makes its status «refused», and the server goes on from
    the same connection all the same."""
    begin(monthly)
    press(monthly, wrong={"thru"})
    repeat(monthly, "thru")
    press(monthly, times=1)
    stub = monthly["stub"]
    stub.connected = None
    weekly_ready(monthly)   # something to begin the weekly check with
    view = state(monthly)
    post(monthly, session_path(view, "/checks"), {"version": view["session"]["version"], "kind": "weekly"})
    stub.drive()

    def of_the_month() -> dict:
        return next(check for check in state(monthly)["session"]["checks"] if check["kind"] == "monthly")
    check = of_the_month()
    assert (check["status"], check["refusal"]["code"], check["finished_at"]) == ("refused", "stopped", None)
    assert check["repeated"]["measure"] == "thru" and [p["status"] for p in check["phases"][-3:]] == ["passed", "pending", "pending"]
    for _ in range(2):
        stub.connected = ("kit", next(m for m in KIT if m["type"] == "THRU"))
        view = state(monthly)
        post(monthly, session_path(view, f"/checks/{check['id']}/next"), {"version": view["session"]["version"]})
        stub.drive()
    assert of_the_month()["status"] == "passed"
    assert [passed for passed, _note in journal(monthly)] == [True, False, True]   # the first is what the curve of the weekly check rests on


def really(env, load=1.023, loss=0.145):  # noqa: F811
    """The pieces as they are and not as S2VNA describes them: loads of this КСВН, a jumper that takes away so many dB. By default — as they
    were measured on 16.11.2026."""
    stub, described = env["stub"], env["stub"].sweep

    def sweep(profile):
        kind, f = stub.connected[1]["type"], grid(profile)
        if kind == "LOAD":
            return touchstone(f, [gamma(load)] * len(f), [complex(1e-6)] * len(f))
        return touchstone(f, [0j] * len(f), [complex(10 ** (-loss / 20))] * len(f)) if kind == "THRU" else described(profile)
    stub.sweep = sweep


def test_a_good_kit_passes_though_s2vna_describes_it_as_an_ideal_one(monthly):
    """Till 25.12.2026 the limits left nothing for the pieces themselves: this kit did not pass, and the VNA was stopped."""
    begin(monthly)
    really(monthly)
    press(monthly)
    check = check_of(monthly)
    assert (check["status"], check["result_text"], check["limits_note"]) == ("passed", "худшая доля допуска 0,48 ≤ 1", checks.LIMITS_NOTE)
    said = {phase["key"]: phase["worst"]["text"] for phase in check["phases"]}
    assert said["load_p1"] == said["load_p2"] == "|Г| 0,011 ≤ 0,029" and said["thru"] == "ΔS21 0,145 ≤ 0,3 дБ"
    [(passed, note)] = journal(monthly)
    assert passed and "СН п.1 0,39; " in note and note.endswith("перемычка 0,48")


@pytest.mark.parametrize(("piece", "out"), [
    (dict(load=1.07), "|Г| 0,034 > 0,029"), (dict(loss=0.31), "ΔS21 0,31 > 0,3 дБ"), (dict(loss=-0.11), "ΔS21 0,11 > 0,1 дБ")])
def test_a_kit_beyond_the_makers_documents_stops_the_vna_and_both_ways_out_are_said(measuring, piece, out):
    begin(measuring)
    really(measuring, **piece)
    press(measuring)
    check = check_of(measuring)
    assert check["status"] == "failed" and out in {phase["worst"]["text"] for phase in check["phases"]}
    assert measure(measuring, state(measuring), expect=409)["detail"] == {"code": "control_failed", "message": (
        "Последняя проверка «Меры 6650F27 (ежемесячно)» не пройдена — замеры остановлены: пройдите проверку заново или аннулируйте её в "
        "карточке ВАЦ → «Журнал проверок ВАЦ» (суперадминистратор)")}


def test_a_share_just_over_the_limit_never_reads_as_the_limit(monthly, monkeypatch):
    monkeypatch.setattr(checks, "judge_kit_standard", lambda *_of: SimpleNamespace(ratio=1.004, deviation=0.03514, limit=0.035))
    begin(monthly)
    press(monthly)
    check = check_of(monthly)
    assert (check["status"], check["result_text"]) == ("failed", "худшая доля допуска 1,004 > 1")
    assert check["phases"][2]["result_text"] == "Δ отражения 0,0351 > 0,035 дБ — не годен; по трём подключениям 1,004 допуска"
    [(passed, note)] = journal(monthly)
    assert not passed and note.startswith("Доля допуска по мерам: ХХ п.1 1,004; ")


def test_a_repeat_is_not_taken_under_a_calibration_that_has_run_out(monthly):
    """11.5, four hours. The window hides the key then; the server answers whoever asks all the same, and the repeat stays unspent."""
    begin(monthly)
    press(monthly, wrong={"open_p1"}, times=3)
    monthly["clock"].now += timedelta(hours=4, minutes=1)
    control_heartbeat(monthly["agent"], version=checks.KIT_AGENT)
    refusal = repeat(monthly, "open_p1", expect=409)["detail"]
    assert refusal["code"] == "calibration_expired" and "откалибруйте заново" in refusal["message"]
    check = check_of(monthly)
    assert (check["repeated"], len(check["phases"]), told(monthly, "production.vna_check_repeat_asked")) == (None, 21, [])
    recalibrate(monthly)
    assert (check_of(monthly)["dropped"], check_of(monthly)["can_repeat"]) == ([], None)   # nothing was asked for: nothing has ended


def test_a_piece_out_by_its_first_connection_takes_the_repeat_of_another_away(monthly):
    begin(monthly)
    press(monthly, wrong={"open_p1"}, times=3)
    assert check_of(monthly)["can_repeat"]["places"] == ["open_p1"]
    press(monthly, wrong={"short_p1"}, times=1)
    assert check_of(monthly)["can_repeat"] is None
    assert repeat(monthly, "open_p1", expect=409)["detail"] == {"code": "repeat_refused", "message": (
        "Вне допуска: ХХ розетка, КЗ розетка. Повторить можно только одну меру (СТО 14.8.2) — проведите проверку заново")}
    assert told(monthly, "production.vna_check_repeat_asked") == []


def test_what_may_not_be_repeated(monthly):
    begin(monthly)
    press(monthly, wrong={"open_p2", "short_p2"}, times=16)   # up to the load of port 2
    assert check_of(monthly)["can_repeat"] is None
    assert "Вне допуска: ХХ розетка, КЗ розетка. " in repeat(monthly, "open_p2", expect=409)["detail"]["message"]
    assert "в допуске" in repeat(monthly, "open_p1", expect=409)["detail"]["message"]
    assert "сначала снимите все три" in repeat(monthly, "load_p2", expect=409)["detail"]["message"]
    assert "только с причиной" in repeat(monthly, "open_p2", reason="  ", expect=422)["detail"]["message"]


def test_the_window_gets_the_share_of_each_connection_and_the_worst_of_its_series(monthly):
    begin(monthly)
    press(monthly, wrong={"open_p1"}, times=2)    # connected wrong, then put right: the series is as bad as its worst connection
    press(monthly, times=2)
    first, second, third, short, to_come = check_of(monthly)["phases"][:5]
    assert first["share"] == second["share"] > 1 and first["worst"]["text"].startswith("Δ отражения ") and " > 0,4 дБ" in first["worst"]["text"]
    assert third["share"] < 1 and third["status"] == "failed"   # this connection alone is right; its status is the verdict of all three
    assert third["worst"] == {"share": first["share"], "text": first["worst"]["text"]}
    assert short["share"] <= 1 and short["worst"]["share"] == short["share"]
    assert (to_come["share"], to_come["worst"], to_come["result_text"]) == (None, None, None)
    as_written_before(monthly)
    assert [(phase["share"], phase["worst"]) for phase in check_of(monthly)["phases"][:4]] == [(None, None)] * 4   # their text is all there is


def test_an_older_check_does_not_speak_over_a_newer_one(monthly):
    """A failed check, then a new one that finds another piece out: the first cannot lift the stop by its own repeat."""
    begin(monthly)
    press(monthly, wrong={"thru"})
    old = check_of(monthly)["id"]
    begin(monthly)
    press(monthly, wrong={"open_p1"})
    view = state(monthly)
    first, second = view["session"]["checks"]
    assert (first["can_repeat"], second["can_repeat"]["measure"]) == (None, "open_p1")
    for tail, body in (("repeat", {"measure": "thru", "reason": "грязь"}), ("next", {})):
        refusal = post(monthly, session_path(view, f"/checks/{old}/{tail}"), {"version": view["session"]["version"], **body}, 409)
        assert refusal["detail"]["message"] == "После этой проверки начата новая — продолжайте её"


def as_written_before(env):  # noqa: F811
    """The session as the code before #1616 left it in the base: a connection says neither its piece nor its series, its result —
    nothing of the tolerance until the third one, the last of all speaks for the whole check in its own text."""
    with env["sessions"]() as session:
        row = session.scalars(select(VnaSessionRow)).one()
        assert "kit_repeats" not in row.snapshot
        row.steps = [{**step, "item": {key: value for key, value in (step.get("item") or {}).items()
                                       if key not in ("piece", "again")} or None} for step in row.steps]
        for item in session.scalars(select(VnaBenchItemRow).where(VnaBenchItemRow.kind == "kit_standards")):
            result = {key: value for key, value in item.result.items() if key not in ("within", "again", "share", "check_text", *(
                ("ratio", "deviation", "limit") if item.connection_no < bench.REPEATS else ()))}
            result["result_text"] = result["result_text"].replace(" > ", " ≤ ")   # «0,8 ≤ 0,61 дБ — не годен», as it was then
            if "check_text" in item.result:
                result["result_text"] = item.result["check_text"]
            item.result = result
        session.commit()


def test_a_check_begun_before_the_release_goes_on_after_it(monthly):
    begin(monthly)
    press(monthly, wrong={"open_p1"}, times=5)   # the open at port 1 whole, the short twice
    as_written_before(monthly)
    check = check_of(monthly)
    assert [p["status"] for p in check["phases"][:6]] == ["passed", "passed", "failed", "passed", "passed", "pending"]
    assert (check["status"], check["refusal"], check["can_repeat"]["places"]) == ("pending", None, ["open_p1"])
    press(monthly, times=1)
    with monthly["sessions"]() as session:   # the third connection joins the two made before: one series of the short
        assert len(set(session.scalars(select(VnaBenchItemRow.group_id).where(VnaBenchItemRow.standard == "SHORT")))) == 1
    repeat(monthly, "open_p1")
    press(monthly)
    assert check_of(monthly)["status"] == "passed"
    [(passed, note)] = journal(monthly)
    assert passed and note.count("; ") == 6 and note.count("(повтор, первая серия ") == 1


def test_a_check_failed_before_the_release_reads_the_same_and_its_piece_may_be_repeated_after(monthly):
    begin(monthly)
    press(monthly, wrong={"thru"})
    before = check_of(monthly)
    as_written_before(monthly)
    check = check_of(monthly)
    assert (check["status"], check["result_text"], check["finished_at"]) == (
        "failed", before["result_text"], before["finished_at"]) and "худшая доля допуска" in check["result_text"]
    assert check["can_repeat"] == before["can_repeat"] and check["can_repeat"]["measure"] == "thru"
    repeat(monthly, "thru")
    press(monthly)
    assert check_of(monthly)["status"] == "passed"
    assert [passed for passed, _note in journal(monthly)] == [False, True]


def test_a_new_calibration_ends_the_repeat_of_a_finished_check(monthly):
    """One calibration for all the connections of a decision (11.5): asked for under the old one, the repeat goes with it."""
    begin(monthly)
    press(monthly, wrong={"thru"})
    repeat(monthly, "thru")
    press(monthly, times=1)
    opened = check_of(monthly)
    assert (opened["status"], opened["journaled"]) == ("pending", True)   # the window says what a new calibration will do to it
    recalibrate(monthly)
    check = check_of(monthly)   # the row of the journal stands; a new check is needed
    assert (check["status"], len(check["phases"]), check["repeated"], check["can_repeat"]) == ("failed", 21, None, None)
    [dropped] = check["dropped"]
    assert (dropped["measure"], dropped["places"], dropped["made"]) == ("thru", ["thru"], 1)
    assert "Калибровка сменилась" in repeat(monthly, "thru", expect=409)["detail"]["message"]


@pytest.mark.parametrize("repeated", [3, 1])
def test_calibrating_until_the_kit_passes_leaves_every_failure_in_the_journal(monthly, repeated):
    """A new calibration is a new basis: the check starts again from its first piece, its repeat unspent. What was out of tolerance
    before it — the piece, its repeat, whole or not — the row of the journal names: nothing measured in a check disappears."""
    clock = monthly["clock"]
    begin(monthly)
    press(monthly, wrong={"open_p1"}, times=3)
    failed = [("ХХ п.1 — Δ отражения N дБ при пределе N дБ", clock.now)]
    repeat(monthly, "open_p1")
    clock.now += timedelta(minutes=1)
    press(monthly, wrong={"open_p1"}, times=repeated)
    failed.append(("ХХ п.1, повтор — Δ отражения N дБ при пределе N дБ", clock.now))
    if repeated == 3:   # on to the next pieces: the short is right, the load is out by its first connection
        assert check_of(monthly)["can_repeat"] is None
        clock.now += timedelta(minutes=1)
        press(monthly, wrong={"load_p1"}, times=4)
        failed.append(("СН п.1 — |Г| N при пределе N", clock.now))
    recalibrate(monthly)
    calibrated = clock.now
    check = check_of(monthly)
    assert (check["repeated"], check["can_repeat"], [p["status"] for p in check["phases"]]) == (None, None, ["pending"] * 21)
    press(monthly, wrong={"open_p1"}, times=3)
    repeat(monthly, "open_p1", "мера стояла не до конца")
    press(monthly)
    assert check_of(monthly)["status"] == "passed"
    [(passed, note)] = journal(monthly)
    assert passed and note.count("(повтор, первая серия ") == 1 and ". Причина повтора: мера стояла не до конца. " in note
    assert left_out(note) == [f"{said}, {shop(at)}, до калибровки от {shop(calibrated)}" for said, at in failed]


@pytest.mark.parametrize("where", ["the same session", "another session", "another VNA"])
def test_a_failure_left_in_an_unfinished_check_is_named_by_the_next_one_and_only_once(monthly, where):
    """Another check instead of the one that goes wrong: in the same session, or after it. Another VNA's is not this one's."""
    clock = monthly["clock"]
    begin(monthly)
    press(monthly, wrong={"short_p1"}, times=6)
    at, calibrated, check = clock.now, None, check_of(monthly)["id"]
    with monthly["sessions"]() as session:   # another person at the bench that day
        row = session.scalars(select(VnaSessionRow)).one()
        row.snapshot, left_in = {**row.snapshot, "operator": {**row.snapshot["operator"], "name": "Петрова К."}}, row.id
        session.commit()
    if where != "the same session":
        view = state(monthly)
        post(monthly, session_path(view, "/abort"), {"version": view["session"]["version"], "drop_calibration": True})
        monthly["stub"].drive()
        if where == "another VNA":
            with monthly["sessions"]() as session:
                session.execute(update(VnaSessionRow).values(instrument_id=monthly["ids"]["kit"]))   # any card but the VNA
                session.commit()
        clock.now += timedelta(minutes=5)
        control_heartbeat(monthly["agent"], version=checks.KIT_AGENT)
        post(monthly, "/sessions")
        monthly["stub"].drive()
        calibrate_from_waiting(monthly, state(monthly))
        calibrated = clock.now
    begin(monthly)
    # The audit of the VNA too, whichever session it was left in: closed in the middle of the check, that one cannot say it any more.
    # It names that session and who was making the check; the one who begins the new one is the author of the event.
    left = [] if where == "another VNA" else [("Admin", {"operator": "Петрова К.", "made": 6, "last_at": as_utc(at).isoformat(),
                                                         "out": ["КЗ п.1 — Δ отражения N дБ при пределе N дБ"]})]
    assert told(monthly, checks.ABANDONED) == left
    with monthly["sessions"]() as session:
        assert [(e.details["session_id"], e.details["check_id"]) for e in session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == checks.ABANDONED))] == [(str(left_in), check)] * len(left)
    press(monthly)
    [(passed, note)] = journal(monthly)
    before = f"до калибровки от {shop(calibrated)}" if calibrated else "в незаконченной проверке"
    assert passed and left_out(note) == ([] if where == "another VNA" else [
        f"КЗ п.1 — Δ отражения N дБ при пределе N дБ, {shop(at)}, {before}"])
    begin(monthly)
    press(monthly)
    assert left_out(journal(monthly)[1][1]) == [] and told(monthly, checks.ABANDONED) == left   # the row before has said it


def test_the_row_of_the_journal_is_never_cut_however_much_it_has_to_name(monthly, monkeypatch):
    named = [f"ХХ п.1 — Δ отражения {number} дБ при пределе 0,4 дБ" for number in range(60)]
    monkeypatch.setattr(checks, "_left_out", lambda *_rest: named)
    begin(monthly)
    press(monthly)
    [(_passed, note)] = journal(monthly)
    assert len(note) > 2500 and note.endswith("; ".join(named))


def test_a_failure_left_before_the_release_is_named_in_its_own_words(monthly):
    begin(monthly)
    press(monthly, wrong={"open_p1"}, times=2)
    at = monthly["clock"].now
    as_written_before(monthly)
    recalibrate(monthly)
    press(monthly)
    [(passed, note)] = journal(monthly)
    [said] = left_out(note)
    assert passed and re.fullmatch(r"ХХ п\.1 — Δ отражения N ≤ [\d,]+ дБ — не годен, " + re.escape(
        f"{shop(at)}, до калибровки от {shop(monthly['clock'].now)}"), said)
