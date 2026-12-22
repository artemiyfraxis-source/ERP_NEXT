import copy
from dataclasses import replace
from uuid import uuid4

import pytest

from app.modules.production.rf_interfaces import RfDetails, RfInterface, propose_details
from app.modules.production.vna_port_adapters import (calibrated_part_hash, free_end, outer_interface, plane_record,
                                                      port_adapter_places, port_adapter_sides, port_order, port_planes,
                                                      select_port_adapters)


def iface(series, male):
    return RfInterface(series, "вилка" if male else "розетка", "штырь" if male else "гнездо", 50, 20, True, "Паспорт")


def adapter(first, second, role="adapter", confirmed=True):
    return RfDetails((first, second), role, confirmed, "Паспорт", 0)


def test_male_female_35mm_adapter_has_female_inner_and_male_outer_side():
    rf = adapter(iface("3.5mm", True), iface("3.5mm", False))
    assert port_adapter_sides(rf) == (1, 0)
    assert outer_interface(rf) == iface("3.5mm", True)
    assert port_adapter_sides(adapter(iface("3.5mm", False), iface("3.5mm", True))) == (0, 1)


def test_other_adapters_are_not_port_adapters():
    for rf in (adapter(iface("3.5mm", False), iface("3.5mm", False)), adapter(iface("3.5mm", True), iface("3.5mm", True)),
               adapter(iface("SMA", True), iface("3.5mm", False)), adapter(iface("3.5mm", True), iface("3.5mm", False), role="test_cable"),
               adapter(iface("3.5mm", True), iface("3.5mm", False), confirmed=False), RfDetails()):
        assert port_adapter_sides(rf) is None and outer_interface(rf) is None


def test_registry_proposals_for_si006_007_and_si008_009():
    mf = replace(propose_details("СИ.006", "ADP1A-35M-35F"), confirmed=True, source="x")
    ff = replace(propose_details("СИ.008", "ADP1A-35F-35F"), confirmed=True, source="x")
    assert port_adapter_sides(mf) == (1, 0) and port_adapter_sides(ff) is None


def test_selection_port_one_gets_lower_inventory_number():
    mf = adapter(iface("3.5mm", True), iface("3.5mm", False))
    ff = adapter(iface("3.5mm", False), iface("3.5mm", False))
    a, b, c = uuid4(), uuid4(), uuid4()
    assert select_port_adapters([(b, "СИ.007", mf), (c, "СИ.008", ff), (a, "СИ.006", mf)]) == ([a, b], None)
    assert select_port_adapters([(c, "СИ.008", ff)]) == ([], None)
    chosen, problem = select_port_adapters([(a, "СИ.006", mf)])
    assert chosen == [] and "нужны два" in problem


def test_port_order_follows_the_number_not_the_category_prefix():
    """Перенумерация 04.12.2026: порядок портов не зависит от букв категории — число, затем префикс."""
    mf = adapter(iface("3.5mm", True), iface("3.5mm", False))
    a, b = uuid4(), uuid4()
    assert select_port_adapters([(b, "СИ.007", mf), (a, "ВО.001", mf)]) == ([a, b], None)
    assert select_port_adapters([(b, "ВО.010", mf), (a, "СИ.002", mf)]) == ([a, b], None)  # строкой было бы наоборот
    assert select_port_adapters([(b, "ВО.002", mf), (a, "ВО.1", mf)]) == ([a, b], None)
    assert port_order("ИО.005") < port_order("ВО.006") < port_order("ВО.010") < port_order("СИ.010")


def test_a_port_may_be_left_without_its_adapter_and_the_other_keeps_its_own():
    mf = adapter(iface("3.5mm", True), iface("3.5mm", False))
    pair, one = [("b", "СИ.007", mf), ("a", "СИ.006", mf)], [("a", "СИ.006", mf)]
    assert [select_port_adapters(pair, without) for without in ((), {1}, {2}, {1, 2})] == [
        (["a", "b"], None), ([None, "b"], None), (["a", None], None), ([None, None], None)]
    # One card: refused for two ports in the words of before, enough when the other port goes without.
    problem = "У ВАЦ найден один постоянный переход порта (СИ.006); нужны два — по одному на порт"
    assert [select_port_adapters(one, without) for without in ((), {1}, {2}, {1, 2})] == [
        ([], problem), ([None, "a"], None), (["a", None], None), ([None, None], None)]
    assert select_port_adapters([], {1}) == ([], None)   # nothing to take off


def test_the_card_of_one_port_never_moves_to_the_port_of_a_broken_one():
    """Review of #1598: СИ.006 (port 1) out of use, a client asks for port 2 without — СИ.007 of port 2 stood on port 1."""
    mf = adapter(iface("3.5mm", True), iface("3.5mm", False))
    six, seven, third = (("a", "СИ.006", mf), ("b", "СИ.007", mf), ("c", "СИ.015", mf))
    broken = "{} отмечен «Не используется» — откройте сеанс без перехода на порту {}".format
    assert select_port_adapters([seven], {2}, [six]) == ([], broken("СИ.006", 1))
    assert select_port_adapters([six], {1}, [seven]) == ([], broken("СИ.007", 2))
    assert select_port_adapters([seven], {1}, [six]) == ([None, "b"], None)
    assert select_port_adapters([six], {2}, [seven]) == (["a", None], None)
    assert select_port_adapters([seven], {1, 2}, [six]) == ([None, None], None)
    assert "нужны два" in select_port_adapters([seven], (), [six])[1]   # nothing chosen: the words of before
    # A third card replaced both, or two are in use: they are the pair of the ports, whoever was there before.
    assert select_port_adapters([third], {2}, [six, seven]) == (["c", None], None)
    assert [select_port_adapters([seven, third], without, [six]) for without in ((), {1}, {2})] == [
        (["b", "c"], None), ([None, "c"], None), (["b", None], None)]


@pytest.mark.parametrize("cards, places", [
    ([], [None, None]),
    ([("СИ.007", True), ("СИ.006", True)], ["СИ.006", "СИ.007"]),
    ([("СИ.006", False), ("СИ.007", True), ("СИ.015", True)], ["СИ.007", "СИ.015"]),   # two in use: as the session takes them
    ([("СИ.006", False), ("СИ.007", True)], ["СИ.006", "СИ.007"]),   # the broken one keeps its port
    ([("СИ.006", True), ("СИ.007", False)], ["СИ.006", "СИ.007"]),
    ([("СИ.006", False), ("СИ.007", False)], ["СИ.006", "СИ.007"]),
    ([("СИ.006", False), ("СИ.007", False), ("СИ.015", True)], ["СИ.015", "СИ.015"]),   # neither place is known
    ([("СИ.006", True)], ["СИ.006", "СИ.006"]), ([("СИ.006", False)], ["СИ.006", "СИ.006"])])
def test_the_card_that_belongs_to_each_port(cards, places):
    mf, ff = adapter(iface("3.5mm", True), iface("3.5mm", False)), adapter(iface("3.5mm", False), iface("3.5mm", False))
    assert port_adapter_places([("другой", "СИ.001", ff, True), *((n, n, mf, usable) for n, usable in cards)]) == places


# ---- the calibration plane of each port ------------------------------------------------------------------------------

N_PORT = iface("N", False)   # Planar S50180: N розетка
PLUG, SOCKET, SMA_PLUG, N_PLUG = iface("3.5mm", True), iface("3.5mm", False), iface("SMA", True), iface("N", True)


def cable(first, second):
    return RfDetails((first, second), "test_cable", True, "Паспорт", 0)


@pytest.mark.parametrize("ends,stated,free", [
    ((SMA_PLUG, N_PLUG), "B", "A"),   # C50SMNM.2 as the registry lists it; «B», the default of a session, is on the VNA
    ((N_PLUG, SMA_PLUG), "B", "B"), ((N_PLUG, SMA_PLUG), "A", "B"),
    ((N_PLUG, N_PLUG), "B", "B"), ((N_PLUG, N_PLUG), "A", "A"),        # both ends fit the VNA: what was stated
    ((SMA_PLUG, PLUG), "A", "A"),                                      # neither does: an accessory between, as stated
    ((iface("N", False), N_PLUG), "B", "A")])                          # the same series: the socket is not on a socket
def test_the_free_end_of_a_cable_is_the_one_that_is_not_on_the_vna(ends, stated, free):
    assert free_end(cable(*ends), N_PORT, stated) == free
    # A card without an impedance still tells its ends apart; a VNA card without ports and a one-ended card do not.
    bare = tuple(replace(end, impedance_ohm=None, f_confirmed=False) for end in ends)
    assert free_end(RfDetails(bare, "test_cable"), N_PORT, stated) == free
    assert free_end(cable(*ends), None, stated) == free_end(RfDetails((ends[0],), "test_cable"), N_PORT, stated) == stated


def bench_cables(*adapters):
    """Two C50SMNM.2 of a session and what stands on them; {id: RF data}."""
    details = {"c1": cable(SMA_PLUG, N_PLUG), "c2": cable(SMA_PLUG, N_PLUG),
               "p1": adapter(PLUG, SOCKET), "p2": adapter(SOCKET, PLUG)}
    return [dict(instrument_id=f"c{i}", inventory_number=f"ВО.09{i}", end="B", **(
        {"port_adapter": dict(instrument_id=f"p{i}", inventory_number=f"ВО.00{i}", end="A" if i == 1 else "B")}
        if i in adapters else {})) for i in (1, 2)], details


@pytest.mark.parametrize("standing,expected", [
    ((1, 2), [("p1", "ВО.001", "A", PLUG), ("p2", "ВО.002", "B", PLUG)]),
    ((), [("c1", "ВО.091", "A", SMA_PLUG), ("c2", "ВО.092", "A", SMA_PLUG)]),
    ((2,), [("c1", "ВО.091", "A", SMA_PLUG), ("p2", "ВО.002", "B", PLUG)])])
def test_the_plane_is_the_outer_end_of_the_permanent_adapter_else_the_free_cable_end(standing, expected):
    cables, details = bench_cables(*standing)
    planes = port_planes(cables, (N_PORT, N_PORT), details.get)
    assert [(p.instrument_id, p.number, p.end, p.interface) for p in planes] == expected
    assert plane_record(planes[0]) == dict(
        instrument_id=expected[0][0], inventory_number=expected[0][1], end=expected[0][2], series=expected[0][3].series,
        body="вилка", center="штырь")


def test_a_card_the_registry_does_not_describe_has_no_connector_at_the_plane():
    cables, _ = bench_cables(1)
    planes = port_planes(cables, (N_PORT, N_PORT), lambda _key: None)
    assert [(p.instrument_id, p.end, p.interface) for p in planes] == [("p1", "A", None), ("c2", "B", None)]
    assert plane_record(planes[1])["series"] is None and port_planes([], (), lambda _key: None) == []


def hashed(cables, details):
    planes = port_planes(cables, (N_PORT, N_PORT), details.get)
    return calibrated_part_hash([{**one, "plane": plane_record(plane)} for one, plane in zip(cables, planes)])


def test_the_hash_of_the_calibrated_part_moves_with_everything_inside_the_calibration_and_with_nothing_else():
    cables, details = bench_cables(1, 2)
    known = hashed(cables, details)
    assert len(known) == 64 and hashed(copy.deepcopy(cables), dict(details)) == known
    renumbered = [{**one, "inventory_number": "СИ.999",
                   "port_adapter": {**one["port_adapter"], "inventory_number": "СИ.1"}} for one in cables]
    assert hashed(renumbered, details) == known   # a number is not a part
    other = {
        "another cable behind the same adapter": ([{**cables[0], "instrument_id": "c3"}, cables[1]],
                                                  {**details, "c3": details["c1"]}),
        "port 1 without its adapter": (bench_cables(2)[0], details),
        "port 2 without its adapter": (bench_cables(1)[0], details),
        "no adapters": (bench_cables()[0], details), "the cables changed places": (cables[::-1], details),
        "another adapter": ([{**cables[0], "port_adapter": {**cables[0]["port_adapter"], "instrument_id": "p3"}},
                             cables[1]], {**details, "p3": details["p1"]}),
        "another connector at the plane": (bench_cables()[0], {**details, "c1": cable(iface("SMA", False), N_PLUG)})}
    found = {name: hashed(*what) for name, what in other.items()}
    assert len({known, *found.values()}) == len(found) + 1, found
