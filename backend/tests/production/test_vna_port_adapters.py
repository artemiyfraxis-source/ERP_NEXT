from dataclasses import replace
from uuid import uuid4

from app.modules.production.rf_interfaces import RfDetails, RfInterface, propose_details
from app.modules.production.vna_port_adapters import outer_interface, port_adapter_sides, port_order, select_port_adapters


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
