"""«ВАЦ · Своя сборка», ручная цепочка переходов (владелец 17.12.2026: «нужна функция ручной смены и исключения»):
сменить, исключить, добавить переход, вплоть до прямого подключения. Отказ — только невозможное; износ прецизионного
конца и переход без поправки — предупреждения с подтверждением; поправка — только на допустимую часть цепочки."""
import cmath
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.infrastructure import ProductionInstrumentFileRow, ProductionInstrumentRow
from app.modules.production.rf_infrastructure import RfRepository
from app.modules.production.rf_interfaces import RfDetails, RfInterface
from app.modules.production.vna_dsp import TwoPort, cascade
from app.modules.production.vna_session_infrastructure import VnaBenchItemRow, VnaSessionRow
from tests.identity.test_api_tokens import _csrf, tokens_api  # noqa: F401 — fixtures `env` depends on
from tests.production.test_api import production_api  # noqa: F401
from tests.warehouse.test_vna_jobs import capture  # noqa: F401
from tests.workflows.test_vna_bench_api import (  # noqa: F401 — helpers and fixtures shared with the bench tests
    ADHOC_ROWS,
    URL,
    calibrate,
    env,
    grid,
    measure,
    post,
    session_path,
    state,
    touchstone,
)

TARGET = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)


def face(series, male, ghz=26.5):
    return RfInterface(series, "вилка" if male else "розетка", "штырь" if male else "гнездо", 50, ghz, True, "Паспорт")


@pytest.fixture
def bench(env, monkeypatch):
    """Side А of the item — SMA розетка (needs an adapter onto the 3,5 мм розетка of the port cable), side Б — SMA вилка
    (mates the cable directly). Adapters: X — SMA вилка–вилка without a file, Y — the same with an ideal-thru file, Z — SMA
    вилка–розетка with a file, V — the same without, W — written off, B — only up to 3 GHz."""
    from app.workflows import vna_bench_api as bench_api

    rows = ({**ADHOC_ROWS[0], "Тип/Серия": "SMA-female"}, {**ADHOC_ROWS[1], "Тип/Серия": "SMA-male"})
    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (rows, (), ()))
    ids = {}
    with env["sessions"]() as session:
        for key, number, faces, status, quantity in (
                ("X", "ВО.047", (face("SMA", True), face("SMA", True)), "Действует", 1),
                ("Y", "ВО.050", (face("SMA", True), face("SMA", True)), "Действует", 1),
                ("Z", "ВО.051", (face("SMA", True), face("SMA", False)), "Действует", 1),
                ("V", "ВО.052", (face("SMA", True), face("SMA", False)), "Действует", 1),
                ("W", "ВО.060", (face("SMA", True), face("SMA", True)), "Не используется", 1),
                ("B", "ВО.070", (face("SMA", True, 3), face("SMA", True, 3)), "Действует", 1),
                ("F", "ВО.080", (face("SMA", False), face("SMA", False)), "Действует", 1)):
            ids[key] = uuid4()
            session.add(ProductionInstrumentRow(id=ids[key], version=1, inventory_number=number, name=f"Переход {number}",
                        instrument_type="Оснастка", kind="Принадлежность", status=status, serial_number=f"S{number[-2:]}",
                        quantity=quantity))
            session.flush()
            RfRepository(session).save(ids[key], RfDetails(faces, "adapter", True, "Паспорт", norm_id="mil-55339-55"))
        points = grid(dict(start_hz=10e6, stop_hz=18e9, points=1601))
        for key, number in (("Y", "ВО.050"), ("Z", "ВО.051")):
            session.add(ProductionInstrumentFileRow(id=uuid4(), instrument_id=ids[key], kind="Прочее",
                        file_name=f"Замер ВАЦ S50180, АКМ, {env['clock'].now - timedelta(days=1):%d.%m.%Y}, {number}.s2p",
                        content=touchstone(points, [0j] * len(points), [1 + 0j] * len(points)),
                        uploaded_at=env["clock"].now, uploaded_by=session.scalar(select(IdentityUserRow.id).limit(1))))
        session.commit()
    env["adapters"] = {key: str(value) for key, value in ids.items()}
    env["stub"].dut_vswr = 1.2
    calibrate(env)
    return env


def plan(env, chain1=None, chain2=None, **extra):
    target = {**TARGET, **extra}
    if chain1 is not None:
        target["chain1"] = [env["adapters"][k] for k in chain1]
    if chain2 is not None:
        target["chain2"] = [env["adapters"][k] for k in chain2]
    return post(env, session_path(state(env), "/plan"), {"target": target}), target


def test_automatic_selection_is_unchanged_and_the_editor_sees_its_chain(bench):
    found, _ = plan(bench)
    # Automatic: the first fitting adapter with a valid file is ВО.050 (ВО.047 has none): no manual mode, no warnings.
    assert found["refusal"] is None and [a["number"] for a in found["adapters"]] == ["ВО.050"]
    assert found["chain"]["manual"] is False and found["chain"]["warnings"] == []
    port1, port2 = found["chain"]["ports"]
    assert [a["number"] for a in port1["adapters"]] == ["ВО.050"] and port2["adapters"] == []
    options = {o["number"]: o for o in port1["adapters"][0]["options"]}
    assert {"ВО.047", "ВО.050", "ВО.051", "ВО.052", "ВО.070"} <= set(options) and "ВО.060" not in options   # written off
    assert "ВО.080" not in options   # SMA F–F is never offered
    assert options["ВО.047"]["characterized"] is False and options["ВО.050"]["usable"] is True
    assert options["ВО.050"]["serial_number"] == "S50"


@pytest.mark.parametrize("chain1,chain2,words", [
    ([], None, "не стыкуется"),                    # side А (SMA розетка) onto the cable's 3,5 мм розетка
    (["X"], ["X"], "обоих портах"),
    (["X", "X"], None, "дважды"),
    (["W"], None, "не используется"),
    (["B"], None, "до 3 ГГц"),
    (["F"], None, "SMA розетка – розетка"),       # 03.12.2026: на стенде такие не используются
])
def test_only_the_impossible_is_refused(bench, chain1, chain2, words):
    found, target = plan(bench, chain1, chain2)
    assert found["refusal"] is not None and words in found["refusal"]["message"], found["refusal"]
    assert found["chain"]["manual"] is True   # the editor stays: change it right from the refusal
    measure(bench, state(bench), target, expect=409)


def test_an_adapter_without_a_file_is_measured_after_confirmation_and_named_everywhere(bench):
    found, target = plan(bench, ["X"], [])
    assert found["refusal"] is None
    warnings = found["chain"]["warnings"]
    assert any(w.startswith("Поправка на ВО.047 не учтена") for w in warnings)
    assert any(w.startswith("Обычный SMA на прецизионный СИ.101") for w in warnings)   # side Б straight onto 3,5 мм
    assert "сторона А (SMA-C174P) — к ВО.047 на порту 1" in found["connection_hint"]
    assert "сторона Б (SMA-C316F) — напрямую к" in found["connection_hint"]
    refused = measure(bench, state(bench), target, expect=409)
    assert refused["detail"]["code"] == "chain_confirm" and refused["detail"]["message"].endswith("Подключить всё равно?")
    measure(bench, state(bench), {**target, "chain_confirmed": True})
    bench["stub"].drive()
    item = state(bench)["session"]["items"][-1]
    assert item["verdict"]["code"] == "pass" and item["plan"]["chain"]["manual"] is True
    # Координатор 17.12.2026: переход без поправки может и занизить КСВН — «Годно» ждёт подтверждения контролёра.
    assert item["verdict"]["confirmation_needed"] and "ВО.047 без поправки" in item["verdict"]["confirmation_text"]
    assert bench["admin"].get(URL + session_path(state(bench), f"/items/{item['id']}/passport")).status_code == 409
    view = state(bench)
    post(bench, session_path(view, f"/items/{item['id']}/confirm"),
         {"version": view["session"]["version"], "reason": "отражение ВО.047 оценено по паспорту"})
    with bench["sessions"]() as session:
        row = session.scalars(select(VnaBenchItemRow)).one()
        assert [(a["number"], a["correction"]) for a in row.adhoc["adapters"]] == [("ВО.047", False)]
        assert row.adhoc["chain_set_by"] and row.adhoc["chain_manual"] is True
    own = [r for r in bench["admin"].get(URL + "/history").json()["rows"] if r.get("kind") == "adhoc"]
    assert own[0]["adapter_note"] == "без поправки на переход ВО.047"
    passport = bench["admin"].get(URL + session_path(state(bench), f"/items/{item['id']}/passport")).json()
    assert passport["adhoc"]["note"] == "без поправки на переход ВО.047" and passport["adhoc"]["chain_set_by"]


def test_a_corrected_adapter_behind_an_uncorrected_one_is_not_removed(bench):
    found, _ = plan(bench, ["X", "Z"], [])   # ВО.047 at the port, ВО.051 toward the item (turned: its розетка on ВО.047)
    assert found["refusal"] is None
    adapters = found["chain"]["ports"][0]["adapters"]
    assert [(a["number"], a["corrected"], a["reversed"]) for a in adapters] == [("ВО.047", False, False), ("ВО.051", False, True)]
    assert any("Поправка на ВО.051 не учтена: ближе к порту стоит переход без поправки" in w for w in found["chain"]["warnings"])
    found, _ = plan(bench, ["Y", "V"], [])   # the corrected one at the port: it alone is removed
    assert [(a["number"], a["corrected"]) for a in found["chain"]["ports"][0]["adapters"]] == [("ВО.050", True), ("ВО.052", False)]


def test_a_manual_chain_with_every_correction_and_a_direct_port_has_no_note(bench):
    found, target = plan(bench, ["Y"], [])
    assert not any("Поправка" in w for w in found["chain"]["warnings"])
    measure(bench, state(bench), {**target, "chain_confirmed": True})
    bench["stub"].drive()
    item = state(bench)["session"]["items"][-1]
    own = [r for r in bench["admin"].get(URL + "/history").json()["rows"] if r.get("kind") == "adhoc"]
    assert own[0]["adapter_note"] is None
    assert bench["admin"].get(URL + session_path(state(bench), f"/items/{item['id']}/passport")).json()["adhoc"]["note"] is None


# ---- de-embedding order and orientation on a known chain (T_meas = T_1·T_2·T_item·…) -------------------------------------

F = (1e9, 2e9, 3e9)


def two_port(s11, s21, s12, s22):
    return TwoPort(F, (s11,) * 3, (s21,) * 3, (s12,) * 3, (s22,) * 3)


DUT = two_port(0.2 + 0.1j, 0.8 * cmath.exp(-0.5j), 0.8 * cmath.exp(-0.5j), 0.15 - 0.05j)
A1 = two_port(0.05 + 0.02j, 0.95 * cmath.exp(-0.3j), 0.95 * cmath.exp(-0.3j), 0.08 - 0.01j)   # asymmetric
A2 = two_port(0.1 - 0.03j, 0.9 * cmath.exp(-0.7j), 0.9 * cmath.exp(-0.7j), 0.02 + 0.06j)


def flip(data):
    return TwoPort(data.frequencies, data.s22, data.s12, data.s21, data.s11)


def close(a, b):
    return all(abs(x - y) < 1e-9 for name in ("s11", "s21", "s12", "s22") for x, y in zip(getattr(a, name), getattr(b, name)))


def remove(monkeypatch, measured, chain, files):
    from app.workflows import vna_bench_api as bench_api

    monkeypatch.setattr(bench_api, "_file_data", lambda _uow, file_id, _sha, _what: files[file_id])
    return bench_api._remove_adapters(None, chain, measured, F[-1])


def entry(file_id, order, reversed_=False, correction=True, side="left"):
    return dict(side=side, order=order, file_id=file_id, sha256="x", number=file_id, reversed=reversed_, correction=correction)


def test_deembedding_direct_one_reversed_and_uncorrected(monkeypatch):
    files = {"a1": A1, "a2": A2, "a1r": flip(A1)}
    assert close(remove(monkeypatch, DUT, [], files), DUT)                                   # direct
    assert close(remove(monkeypatch, cascade([A1, DUT]), [entry("a1", 0)], files), DUT)      # one adapter
    # Stored the other way round (its side 2 toward the port): the chain says «reversed», the file is turned back.
    assert close(remove(monkeypatch, cascade([A1, DUT]), [entry("a1r", 0, reversed_=True)], files), DUT)
    measured = cascade([A1, A2, DUT])
    assert close(remove(monkeypatch, measured, [entry("a1", 0), entry("a2", 1)], files), DUT)   # order from the port
    # Uncorrected nearest the item: only A1 comes off, A2 stays in the result.
    assert close(remove(monkeypatch, measured, [entry("a1", 0), entry("a2", 1, correction=False)], files), cascade([A2, DUT]))
    # Uncorrected at the port: A2 behind it cannot come off (the manual chain marks it correction=False) — nothing removed.
    assert close(remove(monkeypatch, measured, [entry("a1", 0, correction=False), entry("a2", 1, correction=False)], files),
                 measured)
    # Port 2 side: the chain runs from port 2 toward the item; the file keeps its side 1 toward VNA port 1 (its side 2 faces
    # the port 2 cable), so T_meas = T_item·T_adapter.
    right = cascade([DUT, A1])
    assert close(remove(monkeypatch, right, [entry("a1", 0, side="right")], files), DUT)


def test_a_plain_plan_reads_each_adapter_file_once(bench, monkeypatch):
    """Ревью #1480: редактор цепочки не читает файлы всех переходов — каждый файл план читает не больше одного раза."""
    from app.workflows import vna_bench_api as bench_api

    calls = []
    original = bench_api._adapter_file_problem
    monkeypatch.setattr(bench_api, "_adapter_file_problem",
                        lambda uow, card, *rest: calls.append(card.inventory_number) or original(uow, card, *rest))
    found, _ = plan(bench)
    assert found["refusal"] is None and calls and len(calls) == len(set(calls))
    assert "ВО.047" not in calls or calls.count("ВО.047") == 1


def test_a_port_the_automatic_selection_did_not_reach_is_not_called_direct(bench, monkeypatch):
    from app.workflows import vna_bench_api as bench_api

    rows = ({**ADHOC_ROWS[0], "Тип/Серия": "N-female"}, {**ADHOC_ROWS[1], "Тип/Серия": "SMA-male"})
    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (rows, (), ()))
    found, _ = plan(bench)
    assert found["refusal"] is not None
    port1, port2 = found["chain"]["ports"]
    assert port1["unresolved"] and port2["unresolved"] and port2["adapters"] == []


def test_the_real_shape_exclude_and_measure_without_correction_give_a_valid_chain_through_the_full_plan(env, monkeypatch):
    """Ревью #1480 на форме реального стенда: постоянные переходы портов (3,5 мм вилка наружу), 3,5 F–F ВО.003 / ВО.004,
    простые SMA ВО.050 (с файлом) и ВО.047 (без файла); на порт 2 сеанса поставлен ВО.003. Автоподбор не ставит ВО.003
    на оба порта; «Исключить ВО.047» даёт допустимую цепочку (порт 2 — напрямую к постоянному переходу, с
    предупреждением об износе), «Мерить без поправки на ВО.047» — тоже допустима."""
    from app.workflows import vna_bench_api as bench_api
    from tests.workflows.test_vna_bench_api import port
    from tests.workflows.test_vna_bench_api_more import _port_adapters, _stand_card

    rows = ({**ADHOC_ROWS[0], "Тип/Серия": "SMA-male"}, {**ADHOC_ROWS[1], "Тип/Серия": "SMA-female"})
    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (rows, (), ()))
    _port_adapters(env)
    ff = RfDetails((port(male=False), port(male=False)), "adapter", True, "Паспорт", norm_id="adp1a-35")
    mf = RfDetails((face("SMA", True), face("SMA", False)), "adapter", True, "Паспорт", norm_id="mil-55339-55")
    mm = RfDetails((face("SMA", True), face("SMA", True)), "adapter", True, "Паспорт", norm_id="mil-55339-55")
    vo003 = _stand_card(env, "ВО.003", "3,5 мм F-F", ff, thru_file=True)
    vo004 = _stand_card(env, "ВО.004", "3,5 мм F-F", ff, thru_file=True)
    _stand_card(env, "ВО.050", "SMA m-f", mf, thru_file=True)
    _stand_card(env, "ВО.047", "SMA m-m", mm)
    view = calibrate(env)
    with env["sessions"]() as session:   # ВО.003 стоит на кабеле порта 2 на весь сеанс («Переходы на портах»)
        row = session.scalar(select(VnaSessionRow))
        row.snapshot = {**row.snapshot, "ports": {"port2": str(vo003)}}
        session.commit()
    target = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)
    auto = post(env, session_path(state(env), "/plan"), {"target": target})
    assert auto["refusal"]["message"].startswith("Сначала померьте переход ВО.047"), auto["refusal"]
    port1, port2 = auto["chain"]["ports"]
    assert [a["number"] for a in port1["adapters"]] == ["ВО.003", "ВО.050"]
    assert [a["number"] for a in port2["adapters"]] == ["ВО.004", "ВО.047"]   # not ВО.003 twice
    lists = [[a["instrument_id"] for a in port1["adapters"]], [a["instrument_id"] for a in port2["adapters"]]]
    excluded = next(a for a in port2["adapters"] if a["number"] == "ВО.047")["exclude"]
    assert excluded == []   # ВО.004 без ВО.047 к розетке сборки не встаёт — напрямую к постоянному переходу
    for chain2 in (excluded, lists[1]):   # «Исключить ВО.047», «Мерить без поправки на ВО.047»
        found = post(env, session_path(state(env), "/plan"), {"target": {**target, "chain1": lists[0], "chain2": chain2}})
        assert found["refusal"] is None, (chain2, found["refusal"])
    direct = post(env, session_path(state(env), "/plan"), {"target": {**target, "chain1": lists[0], "chain2": []}})
    assert any(w.startswith("Обычный SMA на прецизионный СИ.007") for w in direct["chain"]["warnings"])
    assert str(vo004) in lists[1]
