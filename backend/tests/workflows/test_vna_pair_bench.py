"""An adapter of another series measured on the VNA bench as a back-to-back pair and split into halves (T6, W4)."""

import cmath
import math
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.modules.production.infrastructure import (ProductionInstrumentFileRow, ProductionInstrumentRow,
                                                   SqlAlchemyProductionUnitOfWork)
from app.modules.production.instrument_characterization import characterization
from app.modules.production.instrument_norms import norm_by_id
from app.modules.production.instrument_public import conclusion, public_passport
from app.modules.production.rf_infrastructure import RfRepository
from app.modules.production.rf_interfaces import RfDetails
from app.modules.production.vna_dsp import TRACES, TwoPort, cascade, read_touchstone
from app.modules.production.vna_pair_split import split_info, split_mark, split_pair
from app.modules.production.vna_session_infrastructure import VnaBenchItemRow, VnaSessionRow
from app.modules.production import vna_bench as bench
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow
from app.workflows import vna_bench_api as bench_api
from app.modules.production.instrument_concession_infrastructure import InstrumentConcessionRow
from tests.identity.test_api_tokens import _csrf, tokens_api  # noqa: F401
from tests.production.test_api import production_api  # noqa: F401
from tests.warehouse.test_vna_jobs import capture  # noqa: F401
from tests.workflows.test_vna_bench_api import (_legacy_border_item, calibrate, env, measure, port, post, retry,  # noqa: F401
                                                session_path, state, straight)
from tests.workflows.test_vna_fixture_chain import card, content_of, dut_network, mating_totals, network, profile_points

TAU = 150e-12   # each half's delay


def half(points, gamma: float, sma_port: int, s21: float = 0.995) -> TwoPort:
    """A half as split: the SMA end on `sma_port` carries the reflection, the inner (BNC) face is matched."""
    t = [s21 * cmath.exp(-1j * 2 * math.pi * f * TAU) for f in points]
    zero, reflection = [0j] * len(points), [complex(gamma) * cmath.exp(1j * 2 * math.pi * f * 1e-11) for f in points]
    s11, s22 = (reflection, zero) if sma_port == 1 else (zero, reflection)
    return TwoPort.from_traces(list(points), dict(S11=s11, S21=t, S12=t, S22=s22))


def pair_card(env, number, faces, name="Переход коаксиальный BNC – SMA", norm_id="mil-55339-45b"):
    """An item of the pair: a registry adapter without its own file (MIL-PRF-55339/45B, /46B: VSWR 1,30 from 0,5 to
    4 ГГц, loss 0,2 дБ at 3 ГГц)."""
    card_id = uuid4()
    with env["sessions"]() as session:
        session.add(ProductionInstrumentRow(id=card_id, version=1, inventory_number=number, name=name,
                    instrument_type="Оснастка", kind="Принадлежность", status="Действует", serial_number=f"S-{number}"))
        session.flush()
        RfRepository(session).save(card_id, RfDetails(tuple(faces), "adapter", True, "Паспорт", norm_id=norm_id))
        session.commit()
    return card_id


def pair_bench(env, gamma_a=0.01, gamma_b=0.008, *, asymmetric=0.0, b_above_3_5_ghz=None):
    """СИ.050 (BNC вилка – SMA вилка: its SMA is side 2, turned) + СИ.051 (BNC розетка – SMA розетка), screwed by BNC
    and swept SMA to SMA straight on the cables (no fixtures)."""
    straight(env)   # its SMA розетка sits on the cable of port 2 itself
    view = calibrate(env)
    points = profile_points(env)
    a = pair_card(env, "СИ.050", (port("BNC"), port("SMA")), name="Переход коаксиальный BNC вилка – SMA вилка")
    b = pair_card(env, "СИ.051", (port("BNC", male=False), port("SMA", male=False)),
                  name="Переход коаксиальный BNC розетка – SMA розетка", norm_id="mil-55339-46b")

    def sweep(profile):
        from tests.workflows.test_vna_bench_api import grid
        f = grid(profile)
        b = half(f, gamma_b, 2)
        if b_above_3_5_ghz is not None:   # B's SMA end worse at the top of the band
            b = TwoPort(b.frequencies, b.s11, b.s21, b.s12, tuple(
                complex(b_above_3_5_ghz) if hz > 3.5e9 else v for hz, v in zip(b.frequencies, b.s22)))
        joined = cascade([half(f, gamma_a, 1), b])
        if asymmetric:
            joined = TwoPort(joined.frequencies, joined.s11, joined.s21, tuple(v + asymmetric for v in joined.s12),
                             joined.s22)
        return content_of(joined)
    env["stub"].sweep = sweep
    target = dict(kind="instrument", instrument_id=str(a), pair_with=str(b))
    return SimpleNamespace(view=view, points=points, a=a, b=b, target=target)


def files_of(env, card_id):
    with env["sessions"]() as session:
        return [(row.id, row.file_name, bytes(row.content)) for row in session.scalars(
            select(ProductionInstrumentFileRow).where(ProductionInstrumentFileRow.instrument_id == card_id))]


def record(env, item_id):
    view = state(env)
    return post(env, session_path(view, f"/items/{item_id}/record"), {"version": view["session"]["version"]})


def close_to(data: TwoPort, want: TwoPort) -> float:
    count = len(data.frequencies)
    return max(abs(x - y) for t in TRACES for x, y in zip(data.trace(t), want.trace(t)[:count]))


def test_a_pair_is_planned_measured_split_and_written_to_both_cards(env):
    pair = pair_bench(env)
    plan = post(env, session_path(pair.view, "/plan"), {"target": {**pair.target, "pair_with": None}})
    assert [c["number"] for c in plan["pair_choices"]] == ["СИ.051"]
    assert plan["pair_choices"][0]["text"] == "BNC розетка – SMA розетка" and plan["pair_series"] == "BNC"
    plan = post(env, session_path(pair.view, "/plan"), {"target": pair.target})
    assert plan["refusal"] is None, plan
    assert plan["band_mhz"][1] == 4000 and plan["pair_choices"][0]["instrument_id"] == str(pair.b)
    assert plan["pair_series"] == "BNC"
    assert plan["connection_hint"] == ("Пара СИ.050 (SMA→BNC) + СИ.051 (BNC→SMA), свинчена по BNC; SMA СИ.050 — к порту 1, "
                                       "SMA СИ.051 — к порту 2")
    measure(env, pair.view, pair.target)
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    assert item["refusal"] is None and item["verdict"]["code"] == "pass" and item["verdict"]["final"], item
    assert (item["target"]["pair_with"], item["target"]["pair_number"]) == (str(pair.b), "СИ.051")
    assert item["verdict"]["pair_series"] == "BNC"
    halves = item["verdict"]["halves"]
    assert [(h["number"], h["verdict"]) for h in halves] == [("СИ.050", "pass"), ("СИ.051", "pass")]
    assert halves[0]["worst_vswr"] == pytest.approx(1.0202, abs=2e-4)
    for one in halves:   # the VNA's U on the attributed reflection; the widened U is stored beside, larger
        u = one["split_u"]
        assert u["gamma_res"] == pytest.approx(0.01, abs=1e-5) and u["vswr_extra"] > 0 and u["loss_extra_db"] > 0
        assert u["vswr"] > u["vswr_extra"] and u["loss_db"] > u["loss_extra_db"]
    with env["sessions"]() as session:
        run = next(s["item"] for s in session.scalar(select(VnaSessionRow.steps)) if (s.get("item") or {}).get("pair"))
    assert {k: v for k, v in run["pair"].items() if k != "instrument_id"} == dict(
        number="СИ.051", name="Переход коаксиальный BNC розетка – SMA розетка", serial="S-СИ.051", reversed_a=True,
        reversed_b=False, norm_id="mil-55339-46b", series="BNC")
    # 10.7: the SMA ends (A's side 2, B's side 2) and the BNC joint (A's side 1, B's side 1) — the first connection
    numbers = {"СИ.050": pair.a, "СИ.051": pair.b}
    assert mating_totals(env, numbers) == {("СИ.050", "A"): 1, ("СИ.050", "B"): 1, ("СИ.051", "A"): 1,
                                           ("СИ.051", "B"): 1}

    record(env, item["id"])
    (a_id, a_name, a_content), = files_of(env, pair.a)
    (b_id, b_name, b_content), = files_of(env, pair.b)
    day = env["clock"].now.strftime("%d.%m.%Y")
    assert a_name == f"Замер ВАЦ S50180, АКМ, {day}, СИ.050, деление пары с СИ.051.s2p"
    assert b_name == f"Замер ВАЦ S50180, АКМ, {day}, СИ.051, деление пары с СИ.050.s2p"
    points = [f for f in pair.points if f <= 4e9 + 1]
    # port order = card sides: A turned (its SMA is side 2), B as split (its SMA is side 2)
    assert close_to(read_touchstone(a_content, a_name), bench.reversed_two_port(half(points, 0.01, 1))) < 1e-9
    assert close_to(read_touchstone(b_content, b_name), half(points, 0.008, 2)) < 1e-9
    a_info, b_info = (split_info(c.decode().splitlines()) for c in (a_content, b_content))
    assert (a_info.partner_number, a_info.partner_id, a_info.partner_file_id) == ("СИ.051", pair.b, b_id)
    assert (b_info.partner_number, b_info.partner_id, b_info.partner_file_id) == ("СИ.050", pair.a, a_id)
    assert "! Сторона 1 (BNC): не измерена отдельно (принята согласованной)" in a_content.decode()
    assert "! Сторона 1 (BNC): не измерена отдельно (принята согласованной)" in b_content.decode()
    with env["sessions"]() as session:
        row = session.scalar(select(VnaBenchItemRow))
        assert (row.recorded_file_id, row.result["pair_file_id"]) == (a_id, str(b_id))
        sources = sorted(e.details["source"] for e in session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "production.instrument_file_uploaded")))
    assert sources == [f"vna-bench:{row.command_id}", f"vna-bench:{row.command_id}:pair"]
    item = state(env)["session"]["items"][0]
    assert item["recorded_to"] == "карточки СИ.050 и СИ.051"
    assert item["label_instrument_ids"] == [str(pair.a), str(pair.b)] and item["label_instrument_id"] == str(pair.a)
    record(env, item["id"])   # idempotent: nothing new on either card
    assert len(files_of(env, pair.a)) == 1 and len(files_of(env, pair.b)) == 1

    # W5: the passport of each card names the method
    with SqlAlchemyProductionUnitOfWork(env["sessions"]) as uow:
        for card_id, file_id, partner in ((pair.a, a_id, "СИ.051"), (pair.b, b_id, "СИ.050")):
            measured = characterization(uow.instrument_files.get(card_id, file_id))
            passport = public_passport(uow.instruments.get(card_id), RfRepository(uow.session).get(card_id), measured)
            method = dict(conclusion(passport).lines)["Способ"]
            assert method.startswith(f"по делению пары с {partner} (оценка), U ±"), method

    # a concession decided on B finds this run and B's own file
    with SqlAlchemyProductionUnitOfWork(env["sessions"]) as uow:
        found = bench_api.record_instrument_measurement(uow, UUID(state(env)["session"]["id"]), pair.b,
                                                        Actor(uuid4(), "Контролёр", "ОТК"), env["clock"].now)
        assert [r.recorded_file_id for r in found] == [b_id]
        found = bench_api.record_instrument_measurement(uow, UUID(state(env)["session"]["id"]), pair.a,
                                                        Actor(uuid4(), "Контролёр", "ОТК"), env["clock"].now)
        assert [r.recorded_file_id for r in found] == [a_id]


def test_halves_are_judged_by_their_own_norm_in_one_connection(env):
    """СИ.051's SMA end at VSWR 1,305 against 1,30: above the norm, within its U — годен by one connection (owner
    04.12.2026, СТО п. 13.3); no repeat connections."""
    pair = pair_bench(env, gamma_b=0.305 / 2.305)
    measure(env, pair.view, pair.target)
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    assert item["verdict"]["code"] == "pass" and item["verdict"]["final"] and item["connections_total"] == 1, item["verdict"]
    assert [h["verdict"] for h in item["verdict"]["halves"]] == ["pass", "pass"]
    assert mating_totals(env, {"СИ.050": pair.a, "СИ.051": pair.b}) == {
        ("СИ.050", "B"): 1, ("СИ.050", "A"): 1, ("СИ.051", "B"): 1, ("СИ.051", "A"): 1}


def test_a_legacy_border_pair_takes_three_connections_and_the_run_takes_the_worse(env):
    """A pair series stored «на границе» before 04.12.2026: 12.4, three connections turned at the SMA joints; the BNC
    joint stays screwed and is counted once."""
    pair = pair_bench(env, gamma_b=0.305 / 2.305)
    measure(env, pair.view, pair.target)
    env["stub"].drive()
    _legacy_border_item(env)
    item = state(env)["session"]["items"][0]
    assert item["verdict"]["code"] == "border" and item["connections_total"] == 3, item["verdict"]
    for _ in range(2):
        view = state(env)
        post(env, session_path(view, f"/items/{item['id']}/connections"), {"version": view["session"]["version"]})
        with env["sessions"]() as session:
            label = session.scalar(select(VnaSessionRow.steps))[-1]["label"]
        assert label.startswith("Отключите пару СИ.050 + СИ.051 от кабелей (стык BNC не разбирайте), поверните")
        env["stub"].drive()
    item = state(env)["session"]["items"][0]
    halves = item["verdict"]["halves"]
    assert item["verdict"]["final"] and [c["no"] for c in item["connections"]] == [1, 2, 3]
    assert halves[0]["verdict"] == "pass" and halves[1]["verdict"] in ("pass", "fail")
    worst = max((h["verdict"] for h in halves), key=bench_api.VERDICT_RANK.__getitem__)
    assert item["verdict"]["code"] == worst
    assert mating_totals(env, {"СИ.050": pair.a, "СИ.051": pair.b}) == {
        ("СИ.050", "B"): 3, ("СИ.050", "A"): 1, ("СИ.051", "B"): 3, ("СИ.051", "A"): 1}
    record(env, item["id"])
    assert len(files_of(env, pair.a)) == 3 and len(files_of(env, pair.b)) == 3


def test_a_pair_that_cannot_be_split_refuses_the_sweep_in_words(env):
    pair = pair_bench(env, asymmetric=0.1)   # |S21 − S12| = 0,1: a bad joint
    measure(env, pair.view, pair.target)
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    assert item["verdict"] is None and item["refusal"]["code"] == "pair_split"
    assert item["refusal"]["message"].startswith("Пару нельзя разделить: |S21 − S12| = 0,1"), item["refusal"]
    with env["sessions"]() as session:
        assert session.scalar(select(func.count()).select_from(VnaBenchItemRow)) == 0
    # The refusal itself sends the operator to the joint («Пересоберите пару»): the pair measured again was assembled anew, and
    # every one of its four ends has worked twice.
    assert "Пересоберите пару" in item["refusal"]["message"]
    ends = [("СИ.050", "A"), ("СИ.050", "B"), ("СИ.051", "A"), ("СИ.051", "B")]
    assert mating_totals(env, {"СИ.050": pair.a, "СИ.051": pair.b}) == dict.fromkeys(ends, 1)
    measure(env, state(env), pair.target)
    env["stub"].drive()
    again = state(env)["session"]["items"][-1]
    assert again["id"] != item["id"] and again["refusal"]["code"] == "pair_split"
    assert mating_totals(env, {"СИ.050": pair.a, "СИ.051": pair.b}) == dict.fromkeys(ends, 2)


def test_a_lost_pair_is_repeated_only_with_the_same_partner(env):
    """A+B is lost, A+C is chosen and stands between the cables: «Повторить» would split C's curve into the halves A and B."""
    pair = pair_bench(env)
    c = str(pair_card(env, "СИ.056", (port("BNC", male=False), port("SMA", male=False)), norm_id="mil-55339-46b"))
    measure(env, pair.view, pair.target)
    env["stub"].errors["capture"] = "ВАЦ не ответил за 120 с на «capture»"
    env["stub"].drive()
    del env["stub"].errors["capture"]
    view = state(env)
    failure = view["session"]["failure"]
    assert failure["name"] == "СИ.050 + СИ.051"
    assert (failure["target"]["instrument_id"], failure["target"]["pair_with"]) == (str(pair.a), str(pair.b))
    for chosen, name in ((dict(pair_with=c), "СИ.050 + СИ.056"), (dict(pair_with=None), "СИ.050"),
                         (dict(instrument_id=str(pair.b), pair_with=str(pair.a)), "СИ.051 + СИ.050")):
        answer = retry(env, view, 409, target={**pair.target, **chosen})["detail"]
        assert answer == dict(code="other_target", message=f"«Повторить» относится к СИ.050 + СИ.051, а на экране выбрано {name} — "
                                                           "вернитесь к СИ.050 + СИ.051 или измерьте выбранное заново")
    assert env["stub"].poll() is None
    retry(env, view, target=pair.target)
    env["stub"].drive()
    assert state(env)["session"]["items"][-1]["verdict"]["halves"][0]["number"] == "СИ.050"


def test_a_pair_is_refused_in_words(env):
    pair = pair_bench(env)
    from tests.workflows.test_vna_bench_api_more import _port_adapters   # noqa: F401 — the bench without them is enough

    def refused(**change):
        found = post(env, session_path(pair.view, "/plan"), {"target": {**pair.target, **change}})["refusal"] or {}
        return found.get("code"), found.get("message")
    assert refused(pair_with=str(pair.a)) == ("pair_invalid", "Пару составляют два разных перехода — СИ.050 выбран "
                                                              "дважды")
    # the partner as a fixture too
    code, message = refused(right=dict(instrument_id=str(pair.b)))
    assert code == "pair_invalid" and message == "СИ.051 входит в пару — оснасткой его не указывают"
    # SMA F–F, no face of another series, two plugs of BNC, two different series
    ff = card(env, "СИ.052", (port("SMA", False), port("SMA", False)))
    assert refused(pair_with=str(ff))[1] == "СИ.052: переходы SMA розетка – розетка на стенде не применяют"
    assert refused(pair_with=str(env["ids"]["dut"]))[1].startswith("СИ.035: делят только пару переходов")
    plug = pair_card(env, "СИ.053", (port("BNC"), port("SMA")))
    assert refused(pair_with=str(plug))[1] == ("СИ.050 и СИ.053 не свинчиваются: у обоих BNC вилка — нужны вилка и "
                                               "розетка одной серии")
    tnc = pair_card(env, "СИ.054", (port("TNC", False), port("SMA")), norm_id="")
    assert refused(pair_with=str(tnc))[1] == "Стороны пары разных серий: СИ.050 — BNC вилка, СИ.054 — TNC розетка"
    # a fixture on the right must mate B's SMA end (SMA розетка): a 3,5 мм розетка – розетка sits on the cable, not on B
    points = pair.points
    sockets = card(env, "СИ.055", (port(male=False), port(male=False)), data=network(points, 1.0))
    assert refused(right=dict(instrument_id=str(sockets)))[1] == (
        "СИ.055 не стыкуется с СИ.051 — проверьте порядок или «сторона 2 к ВАЦ»")
    assert refused() == (None, None)


def test_pair_matings_unit():
    row = SimpleNamespace(snapshot=dict(cables=[dict(instrument_id="c1", end="B"), dict(instrument_id="c2", end="B")]))
    pair = dict(instrument_id="b", reversed_a=False, reversed_b=True)

    def counted(connection_no):
        entries = bench_api._instrument_matings(row, dict(instrument_id="a", pair=pair, fixtures=[],
                                                          connection_no=connection_no))
        return sorted((e["instrument_id"], e["end"]) for e in entries)
    # A as listed: SMA side 1 (A); B turned: SMA side 1 (A); the BNC joint (A's B, B's B) with the first connection
    assert counted(2) == [("a", "A"), ("b", "A"), ("c1", "B"), ("c2", "B")]
    assert counted(1) == [("a", "A"), ("a", "B"), ("b", "A"), ("b", "B"), ("c1", "B"), ("c2", "B")]


def _marked_content(content: bytes, gamma: float) -> bytes:
    points = (1e6, 1e9, 2e9)
    split = split_pair(TwoPort(points, (complex(gamma),) * 3, (0.97 + 0j,) * 3, (0.97 + 0j,) * 3, (0j,) * 3))
    return "".join(f"! {line}\n" for line in split_mark("СИ.099", uuid4(), uuid4(), split)).encode() + content


def test_a_split_fixture_narrows_the_item_norm_and_says_so(env):
    """Main 04.12.2026 (Q1): a СИ fixture that is a split half — guard band Γ_norm − Γ_res; the plan names it."""
    straight(env)
    view = calibrate(env)
    points = profile_points(env)
    left = card(env, "СИ.060", (port(), port(male=False)), data=network(points, 1.0))
    with env["sessions"]() as session:
        row = session.scalar(select(ProductionInstrumentFileRow).where(ProductionInstrumentFileRow.instrument_id == left))
        row.content = _marked_content(bytes(row.content), 0.02)
        session.commit()
    target = dict(kind="instrument", instrument_id=str(env["ids"]["dut"]), left=dict(instrument_id=str(left)))
    env["stub"].sweep = lambda profile: content_of(cascade([network(points, 1.0), dut_network(points)]))
    plan = post(env, session_path(view, "/plan"), {"target": target})
    assert plan["refusal"] is None and plan["adapter_note"] == (
        "оснастка СИ.060 — по делению пары с СИ.099 (оценка): допуск изделия сужен на |Γ| 0,02")
    measure(env, view, target)
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    # the DUT (VSWR ≈ 1,02) passes ADP1A 1,06 on its own (T5); narrowed by Γ_res 0,02 the norm (≈ 1,018) is below the
    # VNA's accuracy: no conclusion
    assert item["verdict"]["code"] == "not_assessed", item["verdict"]


def test_guarded_norm_and_vswr():
    norm = norm_by_id("mil-55339-45b")
    guarded = bench_api._guarded(norm, [dict(split_gamma=0.05), dict()])
    gamma = (1.3 - 1) / 2.3 - 0.05
    assert guarded.limit(1.0) == pytest.approx((1 + gamma) / (1 - gamma)) and guarded.limit(0.1) is None
    assert bench_api._guarded(norm, [dict()]) is norm and bench_api._guarded(None, [dict(split_gamma=0.1)]) is None
    assert bench_api._guarded_vswr(1.1, 1.0) == 1.0


def test_a_kb_through_a_split_adapter_gets_a_wider_u(env, monkeypatch):
    from tests.workflows.test_vna_bench_api_more import _adapter_assembly, _measure_adapter_assembly
    task_id, adapter_id, content, file_name, _ = _adapter_assembly(env, monkeypatch)
    with env["sessions"]() as session:
        row = session.scalar(select(ProductionInstrumentFileRow).where(
            ProductionInstrumentFileRow.instrument_id == adapter_id))
        row.content = _marked_content(bytes(row.content), 0.02)
        session.commit()
    _, adapters, plan, item, _, settings, _ = _measure_adapter_assembly(env, task_id)
    assert [(a["correction"], a["split_gamma"], a["split_partner"]) for a in adapters] == [(True, 0.02, "СИ.099")]
    assert settings["deembedding"] == "T-matrix" and settings["uncertainty_extra"] > 0
    assert settings["uncertainty_extra_reason"].startswith("U расширена на ±")
    assert "за переходы по делению пары (оценка): СИ.020 — с СИ.099, |Γ| стыка ≤ 0,02" in settings["uncertainty_extra_reason"]


def test_a_concession_on_the_partner_carries_the_bench_row_of_its_file(env):
    """СИ.051's SMA end at VSWR 1,36 above 3,5 ГГц: a clear excess over 1,30 + U, within the 0,10 margin of a concession.
    The run fails (the worse half); «Допуск до 4 ГГц» on СИ.051 with the session finds the run and B's own file."""
    pair = pair_bench(env, b_above_3_5_ghz=0.36 / 2.36)
    measure(env, pair.view, pair.target)
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    assert [h["verdict"] for h in item["verdict"]["halves"]] == ["pass", "fail"] and item["verdict"]["code"] == "fail"
    response = env["admin"].post(f"/api/production/instruments/{pair.b}/concession", headers=_csrf(env["admin"]),
                                 json=dict(fmax_ghz=4, session_id=state(env)["session"]["id"]))
    assert response.status_code == 200, response.text
    (b_id, _, _), = files_of(env, pair.b)
    with env["sessions"]() as session:
        bench_row = session.scalar(select(VnaBenchItemRow))
        concession = session.scalar(select(InstrumentConcessionRow).where(InstrumentConcessionRow.instrument_id == pair.b))
        assert bench_row.result["pair_file_id"] == str(b_id)
        assert (concession.file_id, concession.bench_item_id) == (b_id, bench_row.id)
