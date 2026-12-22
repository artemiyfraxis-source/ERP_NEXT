from dataclasses import replace
from uuid import uuid4

import pytest

from app.modules.production.rf_interfaces import RfDetails, RfInterface
from app.modules.production.vna_planner import RfAsset, plan_connections


def port(series, male, ohms=50, maximum=18):
    return RfInterface(series, "вилка" if male else "розетка", "штырь" if male else "гнездо",
                       ohms, maximum, True, "Паспорт")


def asset(role, *ports, quantity=1, label="Оснастка", **changes):
    return RfAsset(uuid4(), label, RfDetails(tuple(ports), role, True, "Паспорт", 0,
                    kit_definition="6650F27-full" if role == "solt_kit" else ""), quantity, **changes)


def fixture():
    vna = asset("vna", port("N", False), port("N", False), label="ВАЦ")
    cables = asset("test_cable", port("N", True), port("3.5mm", False), quantity=2, label="Тестовый кабель")
    kit = asset("solt_kit", port("3.5mm", True, maximum=26.5), port("3.5mm", False, maximum=26.5), label="6650F27")
    return vna, cables, kit


def plan(vna, dut, *items, **kwargs):
    return plan_connections(vna, dut, list(items), (0.001, 6), **kwargs)


def test_sma_both_ends_uses_six_sol_and_defined_same_gender_thru():
    vna, cable, kit = fixture()
    result = plan(vna, (port("SMA", True),) * 2, cable, kit)
    assert result["status"] == "ready" and result["method"] == "SOLT 6650F27"
    standards = result["calibration_connections"]["standards"]
    assert len(standards) == 7 and standards[-1]["standard"] == "MA6666A-11"
    assert standards[-1]["directions"] == ["1 → 2", "2 → 1"]
    assert [p["steps"][0]["unit_slot"] for p in result["measurement_connections"]] == [1, 2]


def test_mixed_genders_and_scarce_adapter_joint_allocation():
    vna, cable, kit = fixture()
    adapter = asset("adapter", port("3.5mm", True), port("3.5mm", True))
    result = plan(vna, (port("SMA", True), port("SMA", False)), cable, kit, adapter)
    assert result["status"] == "ready"
    assert result["calibration_connections"]["standards"][-1]["standard"] == "MA6666C-11"
    assert plan(vna, (port("SMA", False),) * 2, cable, kit, adapter)["status"] == "blocked"
    assert plan(vna, (port("SMA", False),) * 2, cable, kit, replace(adapter, quantity=2))["status"] == "ready"


def test_n_dut_requires_n_acm_or_qualified_post_calibration_adapters():
    vna, cable, kit = fixture()
    n_cable = asset("test_cable", port("N", True), port("N", False), quantity=2)
    dut = (port("N", True),) * 2
    assert plan(vna, dut, n_cable, kit)["status"] == "blocked"
    acm = asset("auto_calibration", port("N", True), port("N", True))
    result = plan(vna, dut, n_cable, kit, acm)
    assert result["method"] == "АКМ" and result["status"] == "ready"
    transition = asset("adapter", port("3.5mm", True), port("N", False), quantity=2)
    result = plan(vna, dut, cable, kit, transition)
    assert result["status"] == "qualified" and not result["automatic_acceptance"]
    assert result["method"] == "через переходник после калибровки"
    assert all(len(p["after_calibration"]) == 1 for p in result["measurement_connections"])


@pytest.mark.parametrize("failure", ["75", "band", "unconfirmed", "unavailable", "quantity"])
def test_unusable_assets_are_excluded(failure):
    vna, cable, kit = fixture()
    if failure == "75":
        cable = replace(cable, rf=replace(cable.rf, interfaces=tuple(replace(p, impedance_ohm=75) for p in cable.rf.interfaces)))
    if failure == "band":
        kit = replace(kit, rf=replace(kit.rf, interfaces=tuple(replace(p, f_max_ghz=3) for p in kit.rf.interfaces)))
    if failure == "unconfirmed":
        cable = replace(cable, rf=replace(cable.rf, confirmed=False))
    if failure == "unavailable":
        cable = replace(cable, available=False)
    if failure == "quantity":
        cable = replace(cable, quantity=1)
    assert plan(vna, (port("SMA", True),) * 2, cable, kit)["status"] == "blocked"


def test_acm_preferred_when_complete_confirmed_and_fitting():
    vna, cable, kit = fixture()
    acm = asset("auto_calibration", port("3.5mm", True), port("3.5mm", True))
    assert plan(vna, (port("SMA", True),) * 2, cable, kit, acm)["method"] == "АКМ"
    unknown = replace(acm, rf=RfDetails(role="auto_calibration"))
    assert plan(vna, (port("SMA", True),) * 2, cable, kit, unknown)["method"] == "SOLT 6650F27"


def test_search_limit_is_reported_and_does_not_claim_impossibility():
    vna, cable, kit = fixture()
    result = plan(vna, (port("SMA", True),) * 2, cable, kit, max_states=1)
    assert result["status"] == "blocked" and result["search_limited"]


def one_port_fixture(series, cables=1, adapters=2):
    vna, _, kit = fixture()
    cable = asset("test_cable", port("N", True), port("3.5mm", True), quantity=cables)
    adapter = asset("adapter", port("SMA", False), port(series, False), quantity=adapters)
    load = asset("load", port("SMA", True), label="Нагрузка SMA 50 Ом")
    acm = asset("auto_calibration", port("3.5mm", False), port("3.5mm", False), label="АКМ")
    return vna, cable, adapter, load, kit, acm


@pytest.mark.parametrize("series", ["BNC", "TNC"])
def test_one_port_composite_termination_two_orientations_one_attempt(series):
    vna, cable, adapter, load, kit, acm = one_port_fixture(series)
    result = plan(vna, (port(series, True),) * 2, cable, adapter, load, kit, acm)
    assert result["status"] == "qualified" and result["mode"] == "one_port_reversal"
    assert result["one_attempt"] and not result["automatic_acceptance"]
    assert len(result["orientations"]) == 2
    assert [o["side"] for o in result["orientations"]] == ["А", "Б"]
    for orientation in result["orientations"]:
        assert orientation["calibration"]["method"] == "АКМ, один порт"
        assert orientation["termination"]["load_id"] == str(load.id)
        assert orientation["termination"]["label"] == "Составная нагрузка 50 Ом"
        # The two ends use different physical adapters simultaneously; flipping reuses those units.
        assert orientation["measurement"]["steps"][-1]["unit_slot"] == 1
        assert orientation["termination"]["steps"][0]["unit_slot"] == 2
    assert next(a["quantity"] for a in result["allocations"] if a["instrument_id"] == str(adapter.id)) == 2


@pytest.mark.parametrize("series", ["BNC", "TNC"])
def test_two_port_remains_default_with_composite_load_also_available(series):
    vna, cable, adapter, load, kit, acm = one_port_fixture(series, cables=2)
    result = plan(vna, (port(series, True),) * 2, cable, adapter, load, kit, acm)
    assert result["mode"] == "two_port" and result["status"] == "qualified"
    assert result["calibration_method"] == "АКМ"


@pytest.mark.parametrize("series", ["BNC", "TNC"])
def test_one_port_sol_and_explicit_load_kit_are_allowed_but_reference_kit_is_not_load(series):
    vna, cable, adapter, load, kit, _ = one_port_fixture(series)
    missing = plan(vna, (port(series, True),) * 2, cable, adapter, kit)
    assert missing["status"] == "blocked" and any("нужна нагрузка SMA 50 Ом" in p for p in missing["problems"])
    load_kit = replace(load, rf=replace(load.rf, role="load_kit", kit_definition="SMA-MF06-loads"))
    result = plan(vna, (port(series, True),) * 2, cable, adapter, load_kit, kit)
    assert result["mode"] == "one_port_reversal"
    assert all(len(o["calibration"]["standards"]) == 3 for o in result["orientations"])
    assert all(o["calibration"]["method"] == "SOL 6650F27" for o in result["orientations"])
    assert all(o["termination"]["load_id"] != str(kit.id) for o in result["orientations"])


@pytest.mark.parametrize("state", [("load_kit", "SMA-MF06-loads"), ("solt_kit", "SMA-MF06-characterized")])
def test_sma_mf06_loads_stay_dut_terminations_after_the_kit_is_activated(state):
    """Activation turns СИ.004 into a characterized SOL kit for Arinst; its 50-ohm loads remain DUT terminations,
    and the characterized kit never becomes a Planar SOLT calibration kit."""
    vna, cable, adapter, load, kit, _ = one_port_fixture("TNC")
    role, definition = state
    mf06 = replace(load, rf=replace(load.rf, role=role, kit_definition=definition), label="SMA-MF06")
    result = plan(vna, (port("TNC", True),) * 2, cable, adapter, mf06, kit)
    assert result["mode"] == "one_port_reversal"
    assert all(o["termination"]["load_id"] == str(mf06.id) for o in result["orientations"])
    assert all(o["calibration"]["kit_id"] == str(kit.id) for o in result["orientations"])
    # Without the 6650F27 the activated SMA-MF06 alone is no Planar calibration kit.
    assert plan(vna, (port("TNC", True),) * 2, cable, adapter, mf06)["status"] == "blocked"


def test_one_port_cannot_reuse_scarce_adapter_for_far_end():
    vna, cable, adapter, load, kit, acm = one_port_fixture("BNC", adapters=1)
    result = plan(vna, (port("BNC", True),) * 2, cable, adapter, load, kit, acm)
    assert result["status"] == "blocked"
    assert any("одновременно" in problem for problem in result["problems"])
    direct_load = replace(load, rf=replace(load.rf, interfaces=(port("BNC", False),)))
    result = plan(vna, (port("BNC", True),) * 2, cable, adapter, direct_load, kit, acm)
    assert result["mode"] == "one_port_reversal"
    assert all(not o["termination"]["steps"] for o in result["orientations"])


@pytest.mark.parametrize("cables", [1, 2])
def test_characterization_changes_planned_method_without_claiming_applied_correction(cables):
    vna, cable, adapter, load, kit, acm = one_port_fixture("TNC", cables=cables)
    file_id = uuid4()
    characterized = replace(adapter, quantity=1, characterization_file_id=file_id)
    second = replace(characterized, id=uuid4(), characterization_file_id=uuid4())
    result = plan(vna, (port("TNC", True),) * 2, cable, characterized, second, load, kit, acm)
    assert result["method"] == "с исключением переходника (де-эмбеддинг)"
    assert not result["automatic_acceptance"] and result["status"] == "qualified"
    assert all(c["file_id"] in (str(file_id), str(second.characterization_file_id)) and c["requires_orientation_confirmation"] for c in result["characterizations"])


def test_one_characterization_does_not_describe_two_physical_units():
    vna, cable, adapter, load, kit, acm = one_port_fixture("TNC", cables=2)
    result = plan(vna, (port("TNC", True),) * 2, cable, replace(adapter, characterization_file_id=uuid4()), load, kit, acm)
    assert "де-эмбеддинг" not in result["method"]
    assert not result["characterizations"]


def test_direct_one_port_and_mixed_dut_have_accurate_method_labels():
    vna, cable, adapter, load, kit, acm = one_port_fixture("BNC")
    result = plan(vna, (port("SMA", False),) * 2, cable, load, kit, acm)
    assert result["method"] == "Однопортовое измерение с переворотом"
    assert not result["characterizations"]
    characterized = replace(adapter, quantity=1, characterization_file_id=uuid4())
    mixed = plan(vna, (port("SMA", False), port("BNC", True)), cable, characterized, load, kit, acm)
    assert mixed["mode"] == "one_port_reversal"
    assert mixed["method"] == "с исключением переходника (де-эмбеддинг)"


def test_owner_confirmed_acm_geometry_without_band_cannot_authorize_calibration():
    from app.modules.production.rf_interfaces import propose_details
    vna, cable, _, _, kit, acm = one_port_fixture("BNC")
    acm = replace(acm, rf=propose_details("СИ.104", "ACM2520-111"))
    # Geometry is confirmed, but no frequency rating was supplied in the owner's answer.
    assert acm.rf.confirmed
    result = plan(vna, (port("SMA", False),) * 2, replace(cable, quantity=2), kit, acm)
    assert result["calibration_method"] == "SOLT 6650F27"


# ---- permanent port adapters СИ.006 / СИ.007 (owner, 03.12.2026) -----------------------------------------------------

def port_fixture(*, quantity=2):
    """VNA with two port cables (N male - SMA male) and permanent 3.5 mm male-female adapters on its ports."""
    vna = asset("vna", port("N", False), port("N", False), label="ВАЦ")
    cable = asset("test_cable", port("N", True), port("SMA", True), quantity=2, label="СИ.100/101")
    permanent = [asset("adapter", port("3.5mm", True), port("3.5mm", False), label=f"СИ.00{n}",
                       parent_id=vna.id, number=f"СИ.00{n}") for n in (7, 6)]  # deliberately out of order
    kit = asset("solt_kit", port("3.5mm", True, maximum=26.5), port("3.5mm", False, maximum=26.5), label="6650F27")
    acm = asset("auto_calibration", port("3.5mm", False), port("3.5mm", False), label="АКМ")
    ff35 = asset("adapter", port("3.5mm", False), port("3.5mm", False), quantity=2, label="СИ.008/009")
    return vna, cable, permanent, kit, acm, ff35


def tail_labels(result):
    return [[s["label"] for s in m["after_calibration"]] for m in result["measurement_connections"]]


@pytest.mark.parametrize("dut_male", [False, True])
def test_sma_dut_goes_through_35_ff_then_simple_sma_adapter(dut_male):
    vna, cable, permanent, kit, acm, ff35 = port_fixture()
    # female DUT needs a male out-end (SMA m-m); male DUT needs a female out-end (SMA m-f)
    simple = asset("adapter", port("SMA", True), port("SMA", dut_male is False), quantity=2, label="SMA")
    junk = asset("adapter", port("SMA", False), port("SMA", False), quantity=2, label="SMA f-f")
    result = plan(vna, (port("SMA", dut_male),) * 2, cable, *permanent, kit, acm, ff35, simple, junk)
    assert result["status"] == "qualified" and result["calibration_method"] == "АКМ"
    assert tail_labels(result) == [["СИ.008/009", "SMA"]] * 2
    assert not result["automatic_acceptance"]
    assert all(plane["interface"] == "3.5mm вилка, штырь" for plane in result["calibration_plane"])


def test_sma_female_female_adapter_is_never_chosen():
    vna, cable, _, kit, acm, _ = port_fixture()
    ff = asset("adapter", port("SMA", False), port("SMA", False), quantity=2, label="SMA f-f")
    # Without the guard cable (SMA male) + f-f would reach an SMA male DUT.
    assert plan(vna, (port("SMA", True),) * 2, cable, kit, ff)["status"] == "blocked"
    ok = plan(vna, (port("SMA", False),) * 2, cable, kit)
    assert ok["status"] == "ready"


def test_port_adapters_are_inside_the_calibration_not_stand_adapters():
    vna, cable, permanent, kit, acm, ff35 = port_fixture()
    simple = asset("adapter", port("SMA", True), port("SMA", True), quantity=2, label="SMA m-m")
    result = plan(vna, (port("SMA", False),) * 2, cable, *permanent, kit, acm, ff35, simple)
    ids = {str(a.id) for a in permanent}
    steps = [s for m in result["measurement_connections"] for s in m["steps"]]
    assert not ids & {s["instrument_id"] for s in steps}
    assert not ids & {a["instrument_id"] for a in result["allocations"]}
    assert not ids & {s["instrument_id"] for c in result["calibration_connections"]["chains"] for s in c["steps"]}
    # port 1 gets the lower inventory number, port 2 the higher one
    assert [m["port_adapter"]["label"] for m in result["measurement_connections"]] == ["СИ.006", "СИ.007"]
    # calibration chain is only the cable; the plane is the adapter's outer end
    assert [[s["label"] for s in c["steps"]] for c in result["calibration_connections"]["chains"]] == [["СИ.100/101"]] * 2


def test_sma_dut_cannot_mate_the_precision_end_directly():
    vna, cable, permanent, kit, acm, _ = port_fixture()
    for dut in (port("SMA", False), port("SMA", True)):
        assert plan(vna, (dut,) * 2, cable, *permanent, kit, acm)["status"] == "blocked"
    # a simple SMA adapter alone is not enough either: it would mate the precision end
    simple = asset("adapter", port("SMA", True), port("SMA", True), quantity=2)
    assert plan(vna, (port("SMA", False),) * 2, cable, *permanent, kit, acm, simple)["status"] == "blocked"


def test_35mm_female_dut_mates_the_port_adapter_directly():
    vna, cable, permanent, kit, acm, ff35 = port_fixture()
    result = plan(vna, (port("3.5mm", False),) * 2, cable, *permanent, kit, acm, ff35)
    assert result["status"] == "ready" and result["automatic_acceptance"]
    assert tail_labels(result) == [[], []]
    # a male 3.5 mm DUT needs СИ.008/009
    male = plan(vna, (port("3.5mm", True),) * 2, cable, *permanent, kit, acm, ff35)
    assert male["status"] == "qualified" and tail_labels(male) == [["СИ.008/009"]] * 2


def test_acm_at_port_adapter_plane_is_preferred_over_solt():
    vna, cable, permanent, kit, acm, _ = port_fixture()
    dut = (port("3.5mm", False),) * 2
    assert plan(vna, dut, cable, *permanent, kit, acm)["calibration_method"] == "АКМ"
    assert plan(vna, dut, cable, *permanent, kit)["calibration_method"] == "SOLT 6650F27"


def test_without_port_adapter_children_the_cable_end_stays_the_plane():
    vna, _, _, kit, acm, _ = port_fixture()
    cable = asset("test_cable", port("N", True), port("3.5mm", False), quantity=2, label="Кабель")
    result = plan(vna, (port("SMA", True),) * 2, cable, kit, acm)
    assert result["status"] == "ready"
    assert all(m["port_adapter"] is None for m in result["measurement_connections"])
    # an adapter that is not a child of the VNA is an ordinary adapter, never a port adapter
    loose = asset("adapter", port("3.5mm", True), port("3.5mm", False), quantity=2, label="Общий")
    assert all(m["port_adapter"] is None for m in plan(vna, (port("SMA", True),) * 2, cable, loose, kit, acm)["measurement_connections"])


def test_single_port_adapter_blocks_the_plan():
    vna, cable, permanent, kit, acm, _ = port_fixture()
    result = plan(vna, (port("3.5mm", False),) * 2, cable, permanent[0], kit, acm)
    assert result["status"] == "blocked" and "нужны два" in result["problems"][0]


def test_one_port_reversal_uses_port_adapter_plane():
    vna, cable, permanent, kit, acm, ff35 = port_fixture()
    load = asset("load", port("SMA", True), label="Нагрузка SMA 50 Ом")
    # two-port is impossible with a single cable, so the one-port reversal plans port 1 on the permanent adapter
    one_cable = replace(cable, quantity=1)
    simple = asset("adapter", port("SMA", True), port("SMA", True), quantity=2, label="SMA m-m")
    result = plan(vna, (port("SMA", False),) * 2, one_cable, *permanent, kit, acm, ff35, simple, load)
    assert result["mode"] == "one_port_reversal"
    first = result["orientations"][0]
    assert first["measurement"]["port_adapter"]["label"] == "СИ.006"
    assert first["calibration_plane"]["interface"] == "3.5mm вилка, штырь"
    assert permanent[0].id.hex not in str(first["measurement"]["steps"]).replace("-", "")


def test_port_adapter_may_be_bound_to_its_cable_card():
    """Owner 16.11.2026: accessories are shared between VNAs — СИ.006 may be a child of cable СИ.100, СИ.007 of СИ.101."""
    vna, _, _, kit, acm, ff35 = port_fixture()
    cables = [asset("test_cable", port("N", True), port("SMA", True), label=f"СИ.10{n}", number=f"СИ.10{n}")
              for n in (0, 1)]
    permanent = [asset("adapter", port("3.5mm", True), port("3.5mm", False), label=f"СИ.00{n}",
                       parent_id=cable.id, number=f"СИ.00{n}") for n, cable in zip((6, 7), cables)]
    simple = asset("adapter", port("SMA", True), port("SMA", True), quantity=2, label="SMA")
    result = plan(vna, (port("SMA", False),) * 2, *cables, *permanent, kit, acm, ff35, simple)
    assert result["status"] == "qualified" and result["calibration_method"] == "АКМ"
    assert [m["port_adapter"]["label"] for m in result["measurement_connections"]] == ["СИ.006", "СИ.007"]
    # each port's cable is the one its adapter is bound to
    assert [[s["label"] for s in m["steps"] if s["role"] == "test_cable"] for m in result["measurement_connections"]] == [
        ["СИ.100"], ["СИ.101"]]
    assert tail_labels(result) == [["СИ.008/009", "SMA"]] * 2


# ---- simple SMA adapters with unconfirmed maker data (prod 03.12.2026: СИ.054–059 all unconfirmed) ------------------

def unconfirmed(male_a, male_b, *, maximum=None, number="СИ.057", quantity=2, basis="норма", ohms=50):
    """A registry SMA adapter whose RF card is not confirmed: 50 Ом known, f_max as typed (or missing), no f_min;
    `basis` — what bounds its |Γ| over the band (set by the API from its file or norm)."""
    sides = tuple(RfInterface("SMA", "вилка" if m else "розетка", "штырь" if m else "гнездо", ohms, maximum, False, "")
                  for m in (male_a, male_b))
    return RfAsset(uuid4(), f"{number} · Переходник SMA", RfDetails(sides, "adapter", False), quantity, number=number,
                   gamma_basis=basis)


QUALIFIED_NOTE = "данные производителя не подтверждены: замер без поправки, неопределённость расширена"


@pytest.mark.parametrize("dut_male", [True, False])
def test_unconfirmed_simple_adapter_gives_a_qualified_plan_after_35_ff(dut_male):
    vna, cable, permanent, kit, acm, ff35 = port_fixture()
    # male DUT → m–f S-312 (no f_max on prod); female DUT → m–m S-311 (18 GHz typed, unconfirmed)
    simple = unconfirmed(True, not dut_male, maximum=None if dut_male else 18,
                         number="СИ.057" if dut_male else "СИ.054")
    result = plan(vna, (port("SMA", dut_male),) * 2, cable, *permanent, kit, acm, ff35, simple)
    assert result["status"] == "qualified" and not result["automatic_acceptance"] and not result["problems"]
    assert result["calibration_method"] == "АКМ" and result["method"] == "через переходник после калибровки"
    assert tail_labels(result) == [["СИ.008/009", simple.label]] * 2
    assert result["unconfirmed_adapters"] == [str(simple.id)]
    note = f"Переход {simple.number} — {QUALIFIED_NOTE}" + ("; предел частоты не указан" if dut_male else "")
    assert note in result["warnings"]


def test_unconfirmed_adapter_never_lets_the_dut_mate_the_precision_end():
    vna, cable, permanent, kit, acm, ff35 = port_fixture()
    simple = unconfirmed(True, False)
    for dut in (port("SMA", True), port("SMA", False)):
        result = plan(vna, (dut,) * 2, cable, *permanent, kit, acm, ff35, simple)
        for m in result["measurement_connections"]:
            # the DUT always sits on the simple adapter, never on СИ.008/009 or the port adapter
            assert m["after_calibration"] and m["after_calibration"][-1]["label"] == simple.label
    # the simple adapter alone (no СИ.008/009) still cannot sit on the precision end
    assert plan(vna, (port("SMA", True),) * 2, cable, *permanent, kit, acm, simple)["status"] == "blocked"


def test_confirmed_simple_adapter_wins_over_an_unconfirmed_one():
    vna, cable, permanent, kit, acm, ff35 = port_fixture()
    loose = unconfirmed(True, False)
    sound = asset("adapter", port("SMA", True), port("SMA", False), quantity=2, label="SMA m-f подтв.")
    result = plan(vna, (port("SMA", True),) * 2, cable, *permanent, kit, acm, ff35, loose, sound)
    assert tail_labels(result) == [["СИ.008/009", "SMA m-f подтв."]] * 2
    assert not result.get("unconfirmed_adapters") and not any(QUALIFIED_NOTE in w for w in result["warnings"])


def test_unconfirmed_adapter_with_known_limit_below_the_band_is_refused():
    vna, cable, permanent, kit, acm, ff35 = port_fixture()
    slow = unconfirmed(True, False, maximum=3)  # band of plan() is up to 6 GHz
    assert plan(vna, (port("SMA", True),) * 2, cable, *permanent, kit, acm, ff35, slow)["status"] == "blocked"


def test_only_adapters_may_be_unconfirmed_never_a_cable():
    vna, cable, permanent, kit, acm, ff35 = port_fixture()
    simple = unconfirmed(True, False)
    loose_ff = replace(ff35, rf=replace(ff35.rf, confirmed=False), gamma_basis="норма")
    # Any post-calibration adapter is judged alike: usable, but named in the note and never corrected.
    result = plan(vna, (port("SMA", True),) * 2, cable, *permanent, kit, acm, loose_ff, simple)
    assert result["status"] == "qualified" and len(result["unconfirmed_adapters"]) == 2
    loose_cable = replace(cable, rf=replace(cable.rf, confirmed=False))
    assert plan(vna, (port("SMA", True),) * 2, loose_cable, *permanent, kit, acm, ff35, simple)["status"] == "blocked"


def test_unconfirmed_adapter_without_file_or_norm_over_the_band_is_not_planned():
    vna, cable, permanent, kit, acm, ff35 = port_fixture()
    bare = unconfirmed(True, False, basis="", number="СИ.030")
    result = plan(vna, (port("SMA", True),) * 2, cable, *permanent, kit, acm, ff35, bare)
    assert result["status"] == "blocked"
    assert any(p.startswith("Цепь возможна только через СИ.030 — данные производителя не подтверждены") and
               "полосу 0,001–6 ГГц" in p for p in result["problems"])
    # one with a norm is taken instead, even though «СИ.030» sorts first
    normed = unconfirmed(True, False, basis="норма", number="СИ.057")
    result = plan(vna, (port("SMA", True),) * 2, cable, *permanent, kit, acm, ff35, bare, normed)
    assert result["unconfirmed_adapters"] == [str(normed.id)]


def test_unconfirmed_adapter_with_its_own_file_beats_one_with_a_norm():
    vna, cable, permanent, kit, acm, ff35 = port_fixture()
    normed = unconfirmed(True, False, basis="норма", number="СИ.057")
    filed = unconfirmed(True, False, basis="файл", number="СИ.059")
    result = plan(vna, (port("SMA", True),) * 2, cable, *permanent, kit, acm, ff35, normed, filed)
    assert result["unconfirmed_adapters"] == [str(filed.id)]


def test_unconfirmed_75_ohm_adapter_is_refused():
    vna, cable, permanent, kit, acm, ff35 = port_fixture()
    wrong = unconfirmed(True, False, ohms=75)
    assert plan(vna, (port("SMA", True),) * 2, cable, *permanent, kit, acm, ff35, wrong)["status"] == "blocked"


def test_unconfirmed_adapter_never_goes_inside_the_calibration():
    """Without port adapters the calibration plane may move past an adapter; an unconfirmed one stays after it."""
    vna, cable, kit = fixture()  # cable ends 3,5 мм розетка
    simple = unconfirmed(True, True, number="СИ.054")
    result = plan(vna, (port("SMA", False),) * 2, cable, kit, simple)
    assert result["status"] == "qualified" and result["unconfirmed_adapters"] == [str(simple.id)]
    assert tail_labels(result) == [[simple.label]] * 2
    assert all(s["role"] == "test_cable" for c in result["calibration_connections"]["chains"] for s in c["steps"])
    # the same adapter confirmed would be calibrated through (plane on its SMA end)
    sure = asset("adapter", port("SMA", True), port("SMA", True), quantity=2, label="SMA m-m подтв.")
    assert tail_labels(plan(vna, (port("SMA", False),) * 2, cable, kit, sure)) == [[], []]


# ---- the bench's band rule in the plan (`adapter_band`; `band_rule` — the API sets files and characterizations) ----

GAP_TAIL = "— вклад перехода в КСВН не оценить, охарактеризуйте переход (СТО п. 12.5.2)"


def sma_mf(number, *, quantity=2, norm_id="", file_band=None, characterized=False):
    """A confirmed simple SMA m–f adapter card."""
    rf = RfDetails((port("SMA", True), port("SMA", False)), "adapter", True, "Паспорт", 0, norm_id=norm_id)
    return RfAsset(uuid4(), f"{number} · Переходник SMA", rf, quantity, number=number, file_band_ghz=file_band,
                   characterization_file_id=uuid4() if characterized else None)


def band_items(*simple):
    vna, cable, permanent, kit, acm, ff35 = port_fixture()
    ff35 = replace(ff35, rf=replace(ff35.rf, norm_id="adp1a-35"))   # 0–32 ГГц: bounds СИ.008/009 uncorrected
    return vna, (cable, *permanent, kit, acm, ff35, *simple)


def pieces(file_band):
    """Two cards of one piece each, with their own files (characterized over the band as the bench resamples)."""
    return [sma_mf(n, quantity=1, file_band=file_band, characterized=True) for n in ("СИ.060", "СИ.062")]


def test_the_plan_refuses_a_confirmed_mil_55339_adapter_as_the_bench_does():
    """The norm MIL-PRF-55339/55 starts at 0,5 ГГц, the КБ band at 1 МГц: the bench refuses the session — the plan now
    says the same instead of planning the chain."""
    vna, items = band_items(sma_mf("СИ.054", norm_id="mil-55339-55"))
    dut = (port("SMA", True),) * 2
    assert plan(vna, dut, *items)["status"] == "qualified"            # without the rule: planned
    result = plan(vna, dut, *items, band_rule=True)
    text = ("Переход стенда СИ.054: ни файл, ни норма не покрывают полосу изделия 1 МГц–6 ГГц: файла замера нет, норма "
            f"MIL-PRF-55339/55 — 0,5–27 ГГц; не покрыто 1 МГц–0,5 ГГц {GAP_TAIL}")
    assert result["status"] == "blocked" and not result["automatic_acceptance"]
    assert result["band_refusals"] == [text] and result["problems"][0] == text
    # a norm over the whole band (ESCC 3402/003, 0–18 ГГц) — the same chain is planned
    vna, items = band_items(sma_mf("СИ.054", norm_id="escc-3402-003-sma"))
    assert plan(vna, dut, *items, band_rule=True)["status"] == "qualified"


def test_a_corrected_adapter_needs_no_norm_but_one_behind_an_uncorrected_one_is_judged_by_its_own_span():
    dut = (port("SMA", True),) * 2
    # its own file from 1 МГц: covered whether corrected or not
    vna, items = band_items(*pieces((0.001, 18)))
    assert plan(vna, dut, *items, band_rule=True)["status"] == "qualified"
    # a file from 10 МГц would correct it (the first point held down to 1 МГц), but СИ.008/009 before it stays
    # uncorrected — so does it, and its file alone misses 1–10 МГц (as `_stand_adapters` blocks the chain)
    vna, items = band_items(*pieces((0.01, 18)))
    result = plan(vna, dut, *items, band_rule=True)
    assert result["status"] == "blocked"
    assert result["band_refusals"] == [
        f"Переход стенда {number}: ни файл, ни норма не покрывают полосу изделия 1 МГц–6 ГГц: файл замера — 10 МГц–18 ГГц, "
        f"норма не назначена; не покрыто 1–10 МГц {GAP_TAIL}" for number in ("СИ.060", "СИ.062")]


def test_a_pooled_card_file_is_never_the_piece_own():
    """A card on 2 pieces (the registry binds files to cards, not pieces): its file neither corrects nor bounds it."""
    from app.modules.production.adapter_band import pooled_file_text

    vna, items = band_items(sma_mf("СИ.061", file_band=(0.001, 18)))
    dut = (port("SMA", True),) * 2
    result = plan(vna, dut, *items, band_rule=True)
    assert result["status"] == "blocked"
    assert result["band_refusals"] == [
        "Переход стенда СИ.061: ни файл, ни норма не покрывают полосу изделия 1 МГц–6 ГГц: файл карточки на 2 шт. не "
        f"привязан к экземпляру, норма не назначена; не покрыто 1 МГц–6 ГГц {GAP_TAIL}"]
    # with a norm over the band it is planned uncorrected, and the plan says why its file is not used
    vna, items = band_items(sma_mf("СИ.061", file_band=(0.001, 18), norm_id="escc-3402-003-sma"))
    result = plan(vna, dut, *items, band_rule=True)
    assert result["status"] == "qualified" and "де-эмбеддинг" not in result["method"]
    assert f"Переход СИ.061: {pooled_file_text(2)}" in result["warnings"]
    # an unconfirmed pooled card named for lack of a basis says the same about its file
    vna, cable, permanent, kit, acm, ff35 = port_fixture()
    loose = replace(unconfirmed(True, False, basis="", number="СИ.057"), file_band_ghz=(0.001, 18))
    result = plan(vna, dut, cable, *permanent, kit, acm, ff35, loose, band_rule=True)
    assert result["status"] == "blocked" and f"Переход СИ.057: {pooled_file_text(2)}" in result["problems"]


def test_a_reversal_plan_after_a_refused_two_port_chain_names_the_refusal_as_a_warning():
    """The bench refuses only a blocked plan; a worse plan taken instead (here the one-port reversal) shows the
    operator which adapter was skipped and why, in its warnings — and carries no `band_refusals`."""
    vna, items = band_items(sma_mf("СИ.054", norm_id="mil-55339-55"))
    load = asset("load", port("SMA", False), label="Нагрузка SMA 50 Ом")
    result = plan(vna, (port("SMA", True),) * 2, *items, load, band_rule=True)
    assert result["mode"] == "one_port_reversal" and result["status"] == "qualified"
    assert "band_refusals" not in result
    assert any(w.startswith("Переход стенда СИ.054: ни файл, ни норма не покрывают") for w in result["warnings"])


def test_a_pooled_card_without_a_file_gets_no_note_about_its_file():
    vna, items = band_items(sma_mf("СИ.061", norm_id="escc-3402-003-sma"))
    result = plan(vna, (port("SMA", True),) * 2, *items, band_rule=True)
    assert result["status"] == "qualified" and not any("не привязан к экземпляру" in w for w in result["warnings"])


# ---- a bench session opened without a permanent adapter on a port (22.12.2026) ------------------------------------------

CABLE_END, OUTER_END = "SMA вилка, штырь", "3.5mm вилка, штырь"


@pytest.mark.parametrize("without", [(), (1,), (2,), (1, 2)])
def test_the_plan_takes_the_configuration_of_the_session_port_by_port(without):
    """SMA розетка on both sides: straight on the cable of a port without, F–F + a simple SMA behind a permanent adapter."""
    vna, cable, permanent, kit, acm, ff35 = port_fixture()
    simple = asset("adapter", port("SMA", True), port("SMA", True), quantity=2, label="SMA")
    items = (cable, *permanent, kit, acm, ff35, simple)
    result = plan(vna, (port("SMA", False),) * 2, *items, without=without)
    off = [n in without for n in (1, 2)]
    assert result["calibration_method"] == "АКМ" and result["status"] == ("ready" if all(off) else "qualified")
    assert tail_labels(result) == [[] if one else ["СИ.008/009", "SMA"] for one in off]
    assert [p["interface"] for p in result["calibration_plane"]] == [CABLE_END if one else OUTER_END for one in off]
    assert [p["after_items"] for p in result["calibration_plane"]] == [1, 1]
    assert [(m["port_adapter"] or {}).get("label") for m in result["measurement_connections"]] == [
        None if one else label for one, label in zip(off, ("СИ.006", "СИ.007"))]
    if not without:
        assert result == plan(vna, (port("SMA", False),) * 2, *items)   # nothing chosen — the plan of before


def test_the_plane_of_a_port_without_stays_on_the_cable():
    """A bench without permanent adapters may be planned with the kit behind an adapter; a session that was calibrated on the
    cables cannot: whatever the item needs comes after the plane."""
    vna, cable, permanent, kit, acm, ff35 = port_fixture()
    dut = (port("SMA", True),) * 2
    free = plan(vna, dut, cable, kit, acm, ff35)
    assert free["calibration_method"] == "SOLT 6650F27" and tail_labels(free) == [[], []]
    held = plan(vna, dut, cable, *permanent, kit, acm, ff35, without=(1, 2))
    assert held["calibration_method"] == "АКМ" and tail_labels(held) == [["СИ.008/009"]] * 2
    assert [p["interface"] for p in held["calibration_plane"]] == [CABLE_END] * 2
    # No path leaves the VNA port past the cable, however short it would be.
    direct = asset("adapter", port("N", True), port("SMA", False), quantity=2, label="N – SMA")
    routed = plan(vna, dut, cable, *permanent, kit, acm, ff35, direct, without=(1, 2))
    assert [[s["label"] for s in m["steps"]] for m in routed["measurement_connections"]] == [["СИ.100/101", "СИ.008/009"]] * 2


def test_one_adapter_is_enough_when_the_other_port_goes_without():
    vna, cable, permanent, kit, acm, _ = port_fixture()
    dut = (port("3.5mm", False),) * 2
    single = lambda without: plan(vna, dut, cable, permanent[0], kit, acm, without=without)  # noqa: E731
    assert "нужны два" in single(())["problems"][0]
    assert [[(m["port_adapter"] or {}).get("label") for m in single(without)["measurement_connections"]]
            for without in ((1,), (2,))] == [[None, "СИ.007"], ["СИ.007", None]]
    # An adapter over the band stops only the port that has it.
    narrow = replace(permanent[0], rf=replace(permanent[0].rf, interfaces=tuple(
        replace(p, f_max_ghz=3) for p in permanent[0].rf.interfaces)))
    pair = lambda without: plan(vna, dut, cable, narrow, permanent[1], kit, acm, without=without)["status"]  # noqa: E731
    assert (pair(()), pair((1,)), pair((2,))) == ("blocked", "blocked", "ready")   # СИ.007 stands on port 2


def test_a_one_port_reversal_starts_from_the_cable_of_a_port_without():
    """An item that needs the F–F: the adapter comes after the calibration, though the kit could calibrate behind it."""
    vna, cable, permanent, kit, acm, ff35 = port_fixture()
    load = asset("load", port("SMA", False), label="Нагрузка SMA 50 Ом")
    result = plan(vna, (port("SMA", True),) * 2, replace(cable, quantity=1), *permanent, kit, acm, ff35, load, without=(1,))
    assert result["mode"] == "one_port_reversal"
    for orientation in result["orientations"]:
        assert orientation["measurement"]["port_adapter"] is None
        assert [s["label"] for s in orientation["measurement"]["after_calibration"]] == ["СИ.008/009"]
        assert orientation["calibration_plane"]["interface"] == CABLE_END


def test_a_port_without_takes_the_cable_its_adapter_was_bound_to():
    vna, _, _, kit, acm, ff35 = port_fixture()
    cables = [asset("test_cable", port("N", True), port("SMA", True), label=f"СИ.10{n}", number=f"СИ.10{n}") for n in (0, 1)]
    permanent = [asset("adapter", port("3.5mm", True), port("3.5mm", False), label=f"СИ.00{n}", parent_id=cable.id,
                       number=f"СИ.00{n}") for n, cable in zip((6, 7), cables)]
    simple = asset("adapter", port("SMA", True), port("SMA", True), quantity=2, label="SMA")
    for without in ((1,), (2,), (1, 2)):
        result = plan(vna, (port("SMA", False),) * 2, *cables, *permanent, kit, acm, ff35, simple, without=without)
        assert [m["steps"][0]["label"] for m in result["measurement_connections"]] == ["СИ.100", "СИ.101"], without
