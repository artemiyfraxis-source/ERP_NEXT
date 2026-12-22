"""T4a «Склейка звеньев»: the stand's «что стоит + что предложить» per port (`app.workflows.vna_stand`).

Oracle cases (marked ORACLE) build the expected chain by running today's `vna_bench_api._adapter_chain` over the same
fixture (its database reads replaced by the fixture's plain records), so the new module is checked against the engine
it will replace. The rest are new behaviour of the declared-links model (unfit links kept and marked, replacement,
validation, statuses). Inventory numbers and articles are invented."""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace
from uuid import NAMESPACE_URL, uuid5

import pytest

from app.modules.production.rf_interfaces import RfDetails, RfInterface
from app.workflows import vna_bench_api as api
from app.workflows import vna_stand as st
from app.workflows.vna_stand import Adapter, Face, Link, PortSide

TODAY = date(2026, 12, 21)
TOP = 6e9

M35 = ("3.5mm", "вилка", "штырь")
F35 = ("3.5mm", "розетка", "гнездо")
MS = ("SMA", "вилка", "штырь")
FS = ("SMA", "розетка", "гнездо")
MN = ("N", "вилка", "штырь")
FN = ("N", "розетка", "гнездо")


def uid(number: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"vna-stand-test/{number}"))


def adapter(number, a, b, *, file=True, problem="", **extra) -> Adapter:
    return Adapter(instrument_id=uid(number), number=number, name=f"Переход {number}",
                   faces=(Face(*a), Face(*b)), has_file=file, file_problem=problem, **extra)


def plane_35() -> Face:
    return Face(*M35)


def side(port, item, declared=(), plane=None) -> PortSide:
    return PortSide(port=port, plane=plane or plane_35(), item=Face(*item) if item else None,
                    declared=tuple(Link(uid(n)) for n in declared), plane_name=f"ТП.00{port}",
                    item_name=f"сторона {'А' if port == 1 else 'Б'}")


def numbers(result) -> list[tuple[str, bool, str]]:
    by_id = {uid(n): n for n in NAMES}
    return [(by_id.get(one.instrument_id, one.instrument_id), one.reversed, one.state) for one in result.links]


NAMES = [f"ТП.{k:03d}" for k in range(1, 80)]

# The bench's usual pool: two 3,5 F–F, SMA M–M ×2, an SMA F–F (never used), SMA F – N M, a spare written off.
POOL = [
    adapter("ТП.010", F35, F35),
    adapter("ТП.011", F35, F35),
    adapter("ТП.020", MS, MS, file=False),
    adapter("ТП.021", MS, MS),
    adapter("ТП.022", MS, MS),
    adapter("ТП.030", FS, FS),
    adapter("ТП.040", MS, MN),
    adapter("ТП.041", MS, MN, problem="файл старше контроля"),
]


# ---- the oracle: today's `_adapter_chain` over the same plain records --------------------------------------------------

def _interface(face: Face) -> RfInterface:
    return RfInterface(series=face.series, body=face.body,
                       center=face.center or ("гнездо" if face.body == "розетка" else "штырь"), impedance_ohm=50.0)


def _article(face: Face) -> tuple[str, dict]:
    series = "SMA" if face.series == "3.5mm" else face.series
    kind = "male" if face.body == "вилка" else "female"
    article = f"ART-{face.series}-{kind}"
    return article, {"coaxArticle": article, "coaxType": f"{series}-{kind}"}


def oracle(monkeypatch, pool: list[Adapter], items: list[Face], *, port_adapters: bool = True,
           cable_end: Face | None = None):
    """{port: [(number, reversed)]} and the refusal text of `_adapter_chain` with no operator choice."""
    details, cards, files = {}, [], {}
    for a in pool:
        key = uuid5(NAMESPACE_URL, a.instrument_id)
        details[key] = RfDetails(interfaces=tuple(_interface(f) for f in a.faces), role="adapter")
        cards.append(SimpleNamespace(id=key, inventory_number=a.number, name=a.name, serial_number=None))
        files[key] = (SimpleNamespace(id=uuid5(key, "file"), file_name=f"{a.number}.s2p", content=b"! test\n")
                      if a.has_file else None, a.file_problem)
    snapshot = {"cables": [], "vna_model": "S50180"}
    for port in (1, 2):
        cable = uuid5(NAMESPACE_URL, f"cable-{port}")
        details[cable] = RfDetails(interfaces=(_interface(Face(*MN)), _interface(cable_end or Face(*MS))), role="test_cable")
        entry = {"instrument_id": str(cable), "end": "B", "inventory_number": f"КБЛ.{port}"}
        if port_adapters:
            permanent = uuid5(NAMESPACE_URL, f"port-adapter-{port}")
            details[permanent] = RfDetails(interfaces=(_interface(Face(*F35)), _interface(Face(*M35))), role="adapter",
                                           confirmed=True, source="тест")
            entry["port_adapter"] = {"instrument_id": str(permanent), "inventory_number": f"ТП.00{port}", "end": "B"}
        snapshot["cables"].append(entry)

    class Registry:
        def __init__(self, _session):
            pass

        def list(self):
            return details

    monkeypatch.setattr(api, "RfRepository", Registry)
    monkeypatch.setattr(api, "_latest_file", lambda _uow, key: files[key][0])
    monkeypatch.setattr(api, "_adapter_file_problem", lambda _uow, card, *_a: files[card.id][1])
    session = SimpleNamespace(scalars=lambda _query: list(cards))
    rows, ends = [], []
    for k, face in enumerate(items):
        article, row = _article(face)
        rows.append(row)
        ends.append(("A" if k == 0 else "B", article))
    chain, refusal, _first = api._adapter_chain(SimpleNamespace(session=session),
                                                SimpleNamespace(snapshot=snapshot, instrument_id=None),
                                                ends, rows, today=TODAY, top_hz=TOP)
    back = {str(uuid5(NAMESPACE_URL, a.instrument_id)): a.number for a in pool}
    picked = {1: [], 2: []}
    for one in sorted(chain, key=lambda c: (c["side"], c["order"])):
        picked[1 if one["side"] == "left" else 2].append((back[one["instrument_id"]], one["reversed"]))
    return picked, refusal


def proposal(result) -> dict[int, list[tuple[str, bool]]]:
    by_id = {uid(n): n for n in NAMES}
    return {p.port: [(by_id[one.instrument_id], one.reversed) for one in p.links] for p in result.ports}


ORACLE_CASES = [
    # (id, items per side, port adapters, cable end)
    ("sma-female-both-sides", [Face(*FS), Face(*FS)], True, None),
    ("n-female-port1-sma-female-port2", [Face(*FN), Face(*FS)], True, None),
    ("3.5-female-item-still-gets-simple-adapter", [Face(*F35), Face(*FS)], True, None),
    ("no-port-adapter-direct-mate", [Face(*FS), Face(*FS)], False, None),
    ("no-port-adapter-n-item", [Face(*FN), Face(*FN)], False, Face(*FS)),
]


@pytest.mark.parametrize("items, port_adapters, cable_end", [c[1:] for c in ORACLE_CASES],
                         ids=[c[0] for c in ORACLE_CASES])
def test_empty_declared_proposes_what_todays_engine_picks(monkeypatch, items, port_adapters, cable_end):
    """ORACLE: empty declared → the proposal equals `_adapter_chain`'s pick, ids, order and orientation."""
    expected, refusal = oracle(monkeypatch, POOL, items, port_adapters=port_adapters, cable_end=cable_end)
    plane = plane_35() if port_adapters else (cable_end or Face(*MS))
    sides = [PortSide(port=k + 1, plane=plane, item=face) for k, face in enumerate(items)]
    result = st.combine_stand(sides, POOL, TOP, TODAY)
    assert refusal is None or "Сначала померьте" in refusal
    assert proposal(result) == expected
    for port in result.ports:
        assert all(one.state == "proposed" for one in port.links)
        assert port.needs_confirmation == bool(port.links) and port.as_is == (not port.links)


@pytest.mark.parametrize("items, port_adapters, cable_end", [c[1:] for c in ORACLE_CASES],
                         ids=[c[0] for c in ORACLE_CASES])
def test_declared_equal_to_todays_pick_stands_as_is(monkeypatch, items, port_adapters, cable_end):
    """ORACLE: the operator declares exactly today's pick → kept, same ids and order, nothing proposed."""
    expected, _ = oracle(monkeypatch, POOL, items, port_adapters=port_adapters, cable_end=cable_end)
    plane = plane_35() if port_adapters else (cable_end or Face(*MS))
    sides = [PortSide(port=k + 1, plane=plane, item=face, declared=tuple(Link(uid(n)) for n, _r in expected[k + 1]))
             for k, face in enumerate(items)]
    result = st.combine_stand(sides, POOL, TOP, TODAY)
    assert proposal(result) == expected
    for port in result.ports:
        assert port.as_is and not port.needs_confirmation and port.note == "стоит как есть"
        assert all(one.state == "kept" for one in port.links)


def test_two_stage_35_ff_then_simple_sma_with_files_preferred(monkeypatch):
    """ORACLE + explicit: 3,5 мм plane, SMA розетка item: 3,5 F–F first, then SMA M–M with a file that holds (ТП.020 has
    no file → skipped); port 2 takes the other 3,5 F–F and the other SMA M–M."""
    expected, _ = oracle(monkeypatch, POOL, [Face(*FS), Face(*FS)])
    result = st.combine_stand([side(1, FS), side(2, FS)], POOL, TOP, TODAY)
    assert proposal(result) == expected == {1: [("ТП.010", False), ("ТП.021", False)],
                                            2: [("ТП.011", False), ("ТП.022", False)]}
    first = result.ports[0].links[0]
    assert first.text == "3,5 мм розетка – 3,5 мм розетка" and first.status.keys == ("SMA", "SMA")
    assert first.corrected and first.status.file_text == "поправка учтётся"


def test_helpers_match_todays_rules():
    """ORACLE: the face rules of `vna_bench_api` (`_series_key`, `_mates`, `_is_sma_ff`, `_is_35_ff`, `_active_adapter`)."""
    for series in ("3.5mm", "3,5 мм", "SMA", "N", "BNC"):
        assert st.mating_key(series) == api._series_key(series)
    faces = [M35, F35, MS, FS, MN, FN]
    for a in faces:
        for b in faces:
            assert st.mates(Face(*a), Face(*b)) == api._mates((api._series_key(a[0]), a[1]), (api._series_key(b[0]), b[1]))
    for a in faces:
        for b in faces:
            rf = RfDetails(interfaces=(_interface(Face(*a)), _interface(Face(*b))), role="adapter")
            mine = adapter("ТП.070", a, b)
            assert st.is_sma_ff(mine) == api._is_sma_ff(rf)
            assert st.is_35_ff(mine) == api._is_35_ff(rf)
    for status, quantity in (("Используется", 1), ("Не используется", 1), ("Используется", 0)):
        card = SimpleNamespace(status=status, quantity=quantity)
        assert st.is_active(adapter("ТП.071", MS, MS, status=status, quantity=quantity)) == api._active_adapter(card)


# ---- new behaviour: declared links ----------------------------------------------------------------------------------

def test_a_middle_link_changed_keeps_the_head_and_reproposes_the_tail():
    port = side(1, FN, declared=("ТП.011", "ТП.040"))
    stood = st.combine_port(port, POOL, TOP, TODAY)
    assert numbers(stood) == [("ТП.011", False, "kept"), ("ТП.040", False, "kept")] and stood.as_is
    # replace link 0 by ТП.010: ТП.040 is dropped and re-proposed after it
    changed = st.replace_link(port, 0, POOL, TOP, TODAY, new_id=uid("ТП.010"))
    assert numbers(changed) == [("ТП.010", False, "kept"), ("ТП.040", False, "proposed")]
    assert changed.links[0].source == "picked" and changed.needs_confirmation
    # «Сменить» link 1 with no pick: ТП.040 itself is excluded, ТП.041 (file with a problem) is the next
    again = st.replace_link(port, 1, POOL, TOP, TODAY)
    assert numbers(again) == [("ТП.011", False, "kept"), ("ТП.041", False, "proposed")]
    with pytest.raises(ValueError):
        st.replace_link(port, 5, POOL, TOP, TODAY)


def test_a_partial_declared_chain_gets_only_the_missing_tail():
    result = st.combine_port(side(1, FS, declared=("ТП.011",)), POOL, TOP, TODAY)
    assert numbers(result) == [("ТП.011", False, "kept"), ("ТП.021", False, "proposed")]
    assert result.needs_confirmation and not result.as_is


@pytest.mark.parametrize("extra, reason", [
    (dict(f_max_ghz=4.0), "годен до 4 ГГц, а норма до 6 ГГц"),
    (dict(resource_used=500, resource_limit=500), "ресурс исчерпан: 500 из 500"),
    (dict(control_due=TODAY - timedelta(days=3)), "контроль просрочен с 19.12.2026"),
    (dict(control_reason="контроль просрочен: 100 сочленений с замера 01.11.2026 (норма 100)"),
     "контроль просрочен: 100 сочленений с замера 01.11.2026 (норма 100)"),
    (dict(status="Не используется"), "снят с использования"),
    (dict(quantity=0), "нет в наличии"),
])
def test_an_unfit_declared_link_is_kept_marked_and_a_replacement_offered(extra, reason):
    pool = [a if a.number != "ТП.021" else adapter("ТП.021", MS, MS, **extra) for a in POOL]
    result = st.combine_port(side(1, FS, declared=("ТП.010", "ТП.021")), pool, TOP, TODAY)
    assert numbers(result) == [("ТП.010", False, "kept"), ("ТП.021", False, "unfit")]
    assert result.links[1].reasons == (reason,) and not result.links[1].corrected
    assert result.needs_confirmation and result.replace_at == 1 and not result.as_is
    assert [(one.number, one.state) for one in result.replacement] == [("ТП.022", "proposed")]


def test_a_link_that_does_not_mate_is_kept_with_the_reason_in_real_series():
    result = st.combine_port(side(1, FS, declared=("ТП.021",)), POOL, TOP, TODAY)
    link = result.links[0]
    assert link.state == "unfit" and link.reasons == ("не стыкуется с ТП.001 (3,5 мм вилка)",)
    assert "SMA вилка" not in link.reasons[0]
    assert [(one.number, one.state) for one in result.replacement] == [("ТП.010", "proposed"), ("ТП.022", "proposed")]


def test_a_spare_not_in_use_is_never_proposed_and_no_candidate_is_a_problem():
    pool = [adapter("ТП.010", F35, F35, status="Не используется"), adapter("ТП.011", F35, F35, quantity=0),
            adapter("ТП.030", FS, FS)]
    result = st.combine_port(side(1, FS), pool, TOP, TODAY)
    assert result.links == () and result.needs_confirmation
    assert result.problem == "В реестре нет годного перехода 3,5 мм розетка – розетка для порта 1 (ТП.001 → сторона А)"


def test_sma_female_female_and_permanent_adapters_are_never_proposed():
    pool = [adapter("ТП.010", F35, F35, permanent=True), adapter("ТП.030", FS, FS)]
    result = st.combine_port(side(1, MS, plane=Face(*MS)), pool, TOP, TODAY)
    assert result.links == () and "SMA вилка – SMA розетка" in result.problem


def test_frequency_resource_and_control_filter_the_proposal():
    pool = [adapter("ТП.010", F35, F35, f_max_ghz=4.0), adapter("ТП.011", F35, F35, resource_used=10, resource_limit=10),
            adapter("ТП.012", F35, F35, control_due=TODAY - timedelta(days=1)), adapter("ТП.013", F35, F35, file=False),
            adapter("ТП.021", MS, MS)]
    result = st.combine_port(side(1, FS), pool, TOP, TODAY)
    assert numbers(result) == [("ТП.013", False, "proposed"), ("ТП.021", False, "proposed")]
    # ТП.013 has no file: neither it nor the link behind it is corrected
    assert [one.corrected for one in result.links] == [False, False]
    assert result.links[0].status.file_text == "файла снятия нет"


def test_candidates_with_a_good_file_then_any_file_then_none():
    by_file = [adapter("ТП.040", MS, MN, file=False), adapter("ТП.041", MS, MN, problem="старый"),
               adapter("ТП.042", MS, MN)]
    plane = Face(*FS)
    assert numbers(st.combine_port(side(1, FN, plane=plane), by_file, TOP, TODAY))[0][0] == "ТП.042"
    assert numbers(st.combine_port(side(1, FN, plane=plane), by_file[:2], TOP, TODAY))[0][0] == "ТП.041"
    assert numbers(st.combine_port(side(1, FN, plane=plane), by_file[:1], TOP, TODAY))[0][0] == "ТП.040"


def test_the_same_adapter_never_on_both_ports():
    one_ff = [a for a in POOL if a.number != "ТП.011"]
    result = st.combine_stand([side(1, FS), side(2, FS)], one_ff, TOP, TODAY)
    assert numbers(result.ports[0])[0][0] == "ТП.010"
    assert result.ports[1].links == () and "3,5 мм розетка – розетка для порта 2" in result.ports[1].problem
    # declared on both: kept on port 1, unfit on port 2; port 1 never proposes what port 2 declared
    both = st.combine_stand([side(1, FS, declared=("ТП.010",)), side(2, FS, declared=("ТП.010", "ТП.021"))],
                            POOL, TOP, TODAY)
    assert numbers(both.ports[0]) == [("ТП.010", False, "kept"), ("ТП.022", False, "proposed")]
    assert both.ports[1].links[0].state == "unfit"
    assert "уже стоит на порту 1" in both.ports[1].links[0].reasons[0]
    assert [one.number for one in both.ports[1].replacement] == ["ТП.011", "ТП.020"]


def test_one_port_mode_is_an_empty_valid_result():
    result = st.combine_stand([side(1, FS), side(2, None, declared=("ТП.011",))], POOL, TOP, TODAY)
    unused = result.ports[1]
    assert not unused.used and unused.links == () and unused.problem is None and unused.note == "порт не используется"
    assert not unused.needs_confirmation
    # the adapter physically on the unused port is not proposed on port 1
    assert numbers(result.ports[0])[0][0] == "ТП.010"
    assert st.validate_declared([side(1, FS), side(2, None)], POOL) == []


def test_no_plane_is_a_problem_not_an_exception():
    result = st.combine_port(PortSide(port=1, plane=None, item=Face(*FS)), POOL, TOP, TODAY)
    assert result.problem.startswith("У порта 1 не описан разъём плоскости") and result.needs_confirmation


def test_the_tail_never_exceeds_three_links():
    pool = POOL + [adapter("ТП.050", M35, F35), adapter("ТП.051", F35, M35)]
    # 3,5 F–F, then two 3,5 M–F extensions declared: outer is 3,5 розетка, an SMA item needs a 4th link
    result = st.combine_port(side(1, FS, declared=("ТП.010", "ТП.050", "ТП.051")), pool, TOP, TODAY)
    assert [one.state for one in result.links] == ["kept", "kept", "kept"]
    assert result.problem == "На порту 1 не больше 3 переходов, а нужно ещё 1 — снимите лишний переход"


@pytest.mark.parametrize("declared, port2, expected", [
    (("ТП.010", "ТП.021", "ТП.022", "ТП.040"), (), ["На порту 1 не больше 3 переходов, указано 4"]),
    (("ТП.030",), (), ["ТП.030: SMA розетка – розетка: на стенде такие не используются"]),
    (("ТП.099",), (), ["Переход не найден в реестре СИ"]),
    (("ТП.060",), (), ["ТП.060: стоит на порту постоянно и входит в калибровку — его в цепочку не ставят"]),
    (("ТП.061",), (), ["ТП.061: не переход — в цепочку стенда не ставится"]),
    (("ТП.062",), (), ["ТП.062: снят с использования"]),
    (("ТП.010",), ("ТП.010",), ["Переход ТП.010 выбран и для порта 1, и для порта 2 — один переход не может стоять "
                                "на обоих портах"]),
    (("ТП.021", "ТП.021"), (), ["Переход ТП.021 стоит в цепочке дважды"]),
    (("ТП.010", "ТП.021"), ("ТП.011", "ТП.022"), []),
])
def test_validate_declared_refuses_in_words(declared, port2, expected):
    pool = POOL + [adapter("ТП.060", F35, M35, permanent=True), adapter("ТП.061", MS, MS, role="test_cable"),
                   adapter("ТП.062", MS, MS, status="Не используется")]
    refusals = st.validate_declared([side(1, FS, declared=declared), side(2, FS, declared=port2)], pool)
    assert [r.reason for r in refusals] == expected


def test_unknown_source_is_refused():
    port = PortSide(port=1, plane=plane_35(), item=Face(*FS), declared=(Link(uid("ТП.010"), source="guess"),))
    assert [r.reason for r in st.validate_declared([port], POOL)] == ["Неизвестный источник перехода: guess"]


def test_link_status_texts():
    status = st.link_status(adapter("ТП.080", MS, MS, f_max_ghz=18.0, resource_used=120, resource_limit=500,
                                    control_due=date(2027, 3, 1), problem="", rf_unconfirmed=True), TOP, TODAY)
    assert (status.frequency_ok, status.frequency_text) == (True, "годен до 18 ГГц")
    assert (status.resource_left, status.resource_text) == (380, "ресурс: осталось 380 из 500")
    assert (status.control_overdue, status.control_text) == (False, "контроль до 01.03.2027")
    assert status.rf_unconfirmed and status.faces == ("SMA вилка", "SMA вилка")
    bare = st.link_status(adapter("ТП.081", F35, F35, file=True, problem="полоса уже нормы"), 6.5e9, TODAY)
    assert bare.frequency_text == "предел частоты не указан" and bare.resource_text == "ресурс: предел не задан"
    assert bare.control_text == "срок контроля не указан" and bare.file_text == "файл снятия не годится: полоса уже нормы"
    assert bare.faces == ("3,5 мм розетка", "3,5 мм розетка") and bare.keys == ("SMA", "SMA")
    low = st.link_status(adapter("ТП.082", MS, MS, f_max_ghz=4.5), 6.5e9, TODAY)
    assert low.frequency_text == "годен до 4,5 ГГц, а норма до 6,5 ГГц"


def test_port_2_orientation_is_mirrored_like_today(monkeypatch):
    """ORACLE: an asymmetric adapter (SMA M – N M) on port 2 faces the cable with its side 2 when not reversed."""
    pool = [adapter("ТП.040", MS, MN), adapter("ТП.043", MN, MS)]
    expected, _ = oracle(monkeypatch, pool, [Face(*FN), Face(*FN)], port_adapters=False, cable_end=Face(*FS))
    sides = [PortSide(port=k, plane=Face(*FS), item=Face(*FN)) for k in (1, 2)]
    assert proposal(st.combine_stand(sides, pool, TOP, TODAY)) == expected
    assert expected == {1: [("ТП.040", False)], 2: [("ТП.043", False)]}


def test_unknown_twice_and_one_faced_links_are_marked_not_dropped():
    one_faced = Adapter(instrument_id=uid("ТП.075"), number="ТП.075", faces=(Face(*MS),))
    pool = POOL + [one_faced]
    unknown = st.combine_port(side(1, FS, declared=("ТП.099", "ТП.010")), pool, TOP, TODAY)
    assert unknown.links[0].state == "unfit" and unknown.links[0].reasons == ("не найден в реестре СИ",)
    assert unknown.replace_at == 0 and [one.number for one in unknown.replacement] == ["ТП.011", "ТП.021"]
    twice = st.combine_port(side(1, FS, declared=("ТП.010", "ТП.010")), pool, TOP, TODAY)
    assert "стоит в цепочке дважды" in twice.links[1].reasons
    faced = st.combine_port(side(1, FS, declared=("ТП.075",)), pool, TOP, TODAY)
    assert faced.links[0].reasons == ("в реестре не описаны два разъёма",)
    stand = st.combine_stand([side(1, FS, declared=("ТП.010", "ТП.021")), side(2, None)], pool, TOP, TODAY)
    assert not stand.needs_confirmation and stand.ports[0].as_is
    assert st.combine_stand([side(1, FS)], pool, TOP, TODAY).needs_confirmation
