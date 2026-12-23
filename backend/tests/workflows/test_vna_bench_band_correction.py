"""A КБ in a session on the СИ grid (1 МГц – 18 ГГц) behind an adapter whose file ends lower: a TNC one is measured to 11 ГГц
(coordinator, 23.12.2026). It used to be left uncorrected with a widened U, because the file had to reach the end of the grid.
What is not judged need not be corrected: the file decides inside the band of the КБ, and is never continued."""

import cmath
import math
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.infrastructure import (ProductionInstrumentFileRow, ProductionInstrumentRow, ProductionOperationRow,
                                                   ProductionTaskRow, ProductionVswrMeasurementRow)
from app.modules.production.rf_infrastructure import RfRepository
from app.modules.production.rf_interfaces import RfDetails
from app.modules.production.vna_dsp import TRACES, TwoPort, cascade, read_touchstone, vswr
from app.modules.production.vna_planner import RfAsset, plan_connections
from app.workflows import vna_bench_api as bench_api
from tests.identity.test_api_tokens import tokens_api  # noqa: F401 — fixtures `env` depends on
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_vna_planner import asset, fixture, port as plan_port
from tests.production.test_vna_sessions import session_plan
from tests.warehouse.test_vna_jobs import capture  # noqa: F401
from tests.workflows.test_vna_bench_api import env, measure, port, post, session_path, state, straight  # noqa: F401
from tests.workflows.test_vna_bench_api_more import _si_grid_session
from tests.workflows.test_vna_bench_orientation import kb_bench, lopsided
from tests.workflows.test_vna_fixture_chain import content_of, network, oriented, profile_points

STEP = (18e9 - 1e6) / 2000   # the shop's grid: … 10 998,389 and 11 007,388 МГц, no point at 11 ГГц
GRID = [1e6 + STEP * i for i in range(2001)]
LAST = 10998.389   # МГц: the last point of the sweep inside a band to 11 ГГц, and of the file of a TNC adapter


def kb(points):
    """The КБ itself: it reflects the more the higher, so its worst point is the last one of the band."""
    s11 = [(0.01 + 0.05 * f / 18e9) * cmath.exp(2j * math.pi * f * 1e-11) for f in points]
    s21 = [0.99 * cmath.exp(-2j * math.pi * f * 45e-12) for f in points]
    return TwoPort.from_traces(list(points), dict(S11=s11, S21=s21, S12=s21, S22=[0.9 * v for v in s11]))


def tnc_kb(env, monkeypatch, port_no, *, band_mhz=(1.0, 11000.0), file_to_hz=11e9, file_from_hz=1e6, seed=1.0):  # noqa: F811
    """A КБ with a TNC розетка on the side of `port_no`, the other one SMA on the cable itself; СИ.020 «SMA розетка – TNC вилка»
    is measured by the shop up to `file_to_hz`. → the target, the adapter's network on the whole grid."""
    data, _ = session_plan("acm")
    adapter_id, task_id, operation_id = uuid4(), uuid4(), uuid4()
    vna, cable, _ = fixture()
    cable = replace(cable, rf=replace(cable.rf, interfaces=(plan_port("N", True), plan_port("3.5mm", True))))
    acm = asset("auto_calibration", plan_port("3.5mm", False), plan_port("3.5mm", False))
    faces = (plan_port("SMA", False), plan_port("TNC", True))
    adapter = RfAsset(adapter_id, "СИ.020", RfDetails(faces, "adapter", True, "Паспорт", 0), 1, characterization_file_id=uuid4())
    ends = (plan_port("TNC", False), plan_port("SMA", False))
    chains = plan_connections(vna, ends if port_no == 1 else ends[::-1], [cable, acm, adapter], tuple(v / 1000 for v in band_mhz))
    assert chains["status"] == "qualified", chains
    band = list(band_mhz)
    profile = {**data["profile"], "band_mhz": band, "norm_band_mhz": band, "target_step_mhz": 20.0,
               "norm": {**data["profile"]["norm"], "bandMhz": band}}
    planned = {**data, "status": "qualified", "chains": chains, "profile": profile}
    moment = env["clock"].now
    with env["sessions"]() as session:
        session.add(ProductionInstrumentRow(id=adapter_id, version=1, inventory_number="СИ.020", status="Действует",
                    name="Переход коаксиальный SMA розетка – TNC вилка", instrument_type="Оснастка", kind="Принадлежность"))
        session.add(ProductionTaskRow(id=task_id, number="VNA-T", source_idempotency_key="vna-t", source_fingerprint="x",
                    version=1, created_at=moment, project="Тест", item="КБ3", name="Кабель", quantity=1, status="Запущено",
                    launched_by="Admin"))
        session.flush()
        RfRepository(session).save(adapter_id, RfDetails((port("SMA", male=False), port("TNC")), "adapter", True, "Паспорт",
                                                         norm_id="mil-55339-40b-43b"))
        session.add(ProductionInstrumentFileRow(
            id=uuid4(), instrument_id=adapter_id, kind="Прочее", uploaded_at=moment,
            file_name=f"Замер ВАЦ S50180, АКМ, {moment:%d.%m.%Y}, СИ.020.s2p",
            content=content_of(network([f for f in GRID if file_from_hz <= f <= file_to_hz], seed)),
            uploaded_by=session.scalar(select(IdentityUserRow.id))))
        session.add(ProductionOperationRow(id=operation_id, task_id=task_id, position=1, code="VSWR", stage="Контроль",
                    description="Контроль КСВН", seconds_per_unit=1, setup_seconds=1, norm_seconds=2))
        session.commit()
    monkeypatch.setattr(bench_api, "vna_plan", lambda *args: deepcopy(planned))
    monkeypatch.setattr(bench_api, "_task_etk", lambda *args: (None, {"current_revision": 3}, None))
    monkeypatch.setattr(bench_api, "task_norm", lambda *args: profile["norm"])
    return dict(kind="assembly", task_id=str(task_id), position=1), network(GRID, seed)


def recorded(env, target, adapter, port_no):  # noqa: F811
    """The КБ measured behind the adapter as planned → (the plan, the item of the page, the record of ОТК, its corrected file)."""
    straight(env)
    view = _si_grid_session(env)
    found = post(env, session_path(view, "/plan"), {"target": target})
    assert found["refusal"] is None, found["refusal"]
    turned = port_no == 2   # side 1, SMA, is toward the port on both
    beside = oriented(adapter, turned)
    env["stub"].sweep = lambda _profile: content_of(cascade([beside, kb(GRID)] if port_no == 1 else [kb(GRID), beside]))
    measure(env, view, target)
    env["stub"].drive()
    item = state(env)["session"]["items"][-1]
    with env["sessions"]() as session:
        record = session.scalar(select(ProductionVswrMeasurementRow))
        assert record is not None, item
        return found, item, record, read_touchstone(bytes(record.content), record.file_name)


def off(data):
    """How far the stored file is from the КБ itself, over every point and parameter it holds."""
    want = kb(data.frequencies)
    return max(abs(a - b) for name in TRACES for a, b in zip(data.trace(name), want.trace(name)))


@pytest.mark.parametrize("port_no", [1, 2])
def test_a_kb_behind_a_tnc_adapter_is_corrected_inside_its_band(env, monkeypatch, port_no):  # noqa: F811
    """Corrected at every swept point of the band and judged by them; the rest of the sweep is not in the file. The band is the
    norm's, the frequencies are the ones there are."""
    target, adapter = tnc_kb(env, monkeypatch, port_no)
    found, item, record, data = recorded(env, target, adapter, port_no)
    assert [(a["number"], a["characterized"]) for a in found["adapters"]] == [("СИ.020", True)] and found["adapter_note"] is None
    assert off(data) < 1e-6 and list(data.frequencies) == pytest.approx([f for f in GRID if f <= 11e9], abs=1e-3)
    settings = record.file_meta["capture_settings"]
    one, = settings["adapters"]
    assert one["correction"] and one["reason"] == "" and one["evidence"] == (
        "точки файла без пересчёта; в полосе изделия, точки 1–10998,389 МГц")
    assert "uncertainty_extra" not in record.file_meta and "uncertainty_extra" not in settings
    inside = [max(vswr(a), vswr(b)) for a, b in zip(data.s11, data.s22)]
    assert float(record.max_vswr) == round(max(inside), 4) and record.verdict == "pass" and record.complete
    assert item["verdict"]["code"] == "pass" and item["verdict"]["instrument_check"]["status"] == "ok"
    assert [point["vswr"] for point in item["trace"]] == pytest.approx(inside) and item["trace"][-1]["mhz"] == pytest.approx(LAST)
    # Truthful: the judged band is the norm's, no frequency is rounded up to it, nothing is said of a limit of the stand.
    assert (float(record.band_from_mhz), float(record.band_to_mhz)) == (1.0, 11000.0) and record.points == len(inside)
    assert float(record.max_vswr_mhz) == LAST == item["verdict"]["worst_mhz"]
    assert not {"stand_top_mhz", "stand_note", "norm_band_to_mhz", "capture_warnings"} & set(record.file_meta)
    assert "предел стенда" not in f"{record.verdict_reason} {record.file_meta} {bytes(record.content)[:3000].decode()}".lower()


@pytest.mark.parametrize("band, file_from, first, last", [
    ((1.0, 6000.0), 1e6, 1.0, 5994.667),      # ends lower than the file
    ((100.0, 11000.0), 50e6, 108.994, LAST)])   # begins above the start of the file, the sweep below it
def test_the_file_has_to_cover_the_band_only(env, monkeypatch, band, file_from, first, last):  # noqa: F811
    target, adapter = tnc_kb(env, monkeypatch, 1, band_mhz=band, file_from_hz=file_from)
    _found, _item, record, data = recorded(env, target, adapter, 1)
    assert off(data) < 1e-6 and [data.frequencies[0], data.frequencies[-1]] == pytest.approx([first * 1e6, last * 1e6], abs=1e3)
    assert record.complete and record.verdict == "pass" and [float(record.band_from_mhz), float(record.band_to_mhz)] == list(band)


@pytest.mark.parametrize("holds, reason", [
    (False, "переход СИ.020 пригоден до 10,99 ГГц, а полоса изделия — до 11 ГГц (СТО 12.5.3)"),
    (True, "файл снят до 10989,4 МГц, нужно до 10998,4 МГц — выше файла не продолжают")])
def test_a_file_one_point_short_of_the_band_corrects_nothing(env, monkeypatch, holds, reason):  # noqa: F811
    """Never continued, also where the adapter itself may be used to 11 ГГц (`holds`: a concession of the owner). As before — left
    in, said so, U widened, the whole sweep in the file."""
    if holds:
        monkeypatch.setattr(bench_api, "_adapter_file_problem", lambda *_args: "")
    target, adapter = tnc_kb(env, monkeypatch, 1, file_to_hz=10.99e9)
    found, _item, record, data = recorded(env, target, adapter, 1)
    one, = record.file_meta["capture_settings"]["adapters"]
    assert not one["correction"] and one["reason"] == reason and "within_band" not in one
    assert found["adapter_note"] == f"поправка на переход СИ.020 не внесена: {reason}"
    assert record.file_meta["uncertainty_extra"] > 0 and len(data.frequencies) == len(GRID) and off(data) > 5e-3


def test_a_file_that_begins_inside_the_band_is_refused_as_before(env, monkeypatch):  # noqa: F811
    """Its norm begins at 0,5 ГГц: nothing says what the adapter does from 1 to 55 МГц."""
    target, _adapter = tnc_kb(env, monkeypatch, 1, file_from_hz=50e6)
    view = _si_grid_session(env)
    refusal = post(env, session_path(view, "/plan"), {"target": target}, expect=409)["detail"]
    assert refusal["code"] == "adapter_uncharacterized" and "ни файл, ни норма не покрывают полосу изделия 1 МГц–11 ГГц" in refusal["message"]


@pytest.mark.parametrize("short", [("СИ.054",), ("СИ.055",), ("СИ.054", "СИ.055")])
def test_a_short_file_behind_a_long_one_is_corrected_with_it(env, monkeypatch, short):  # noqa: F811
    """The chain of the shop, on both ports: a 3,5 мм розетка – розетка on the permanent adapter, measured over the whole grid, then
    the adapter of the item's own series, on one port or on both measured to the end of the band only (3 ГГц here)."""
    ids, target = kb_bench(env, monkeypatch, "instrument")
    moment = env["clock"].now + timedelta(minutes=2)
    with env["sessions"]() as session:
        for number in ("СИ.054", "СИ.055"):
            session.add(ProductionInstrumentFileRow(
                id=uuid4(), instrument_id=ids[number], kind="Прочее", uploaded_at=moment,
                file_name=f"Замер ВАЦ S50180, АКМ, {env['clock'].now:%d.%m.%Y}, {number}.s2p",
                content=content_of(network([f for f in GRID if number not in short or f <= 3e9], 1.0)),
                uploaded_by=session.scalar(select(IdentityUserRow.id))))
        session.commit()
    points = profile_points(env)
    precise, plain = lopsided(points), network(points, 1.0)
    chain = [precise, plain, kb(points), oriented(plain, True), oriented(precise, True)]   # side 1 toward the port on both ports
    env["stub"].sweep = lambda _profile: content_of(cascade(chain))
    view = state(env)
    measure(env, view, target)
    env["stub"].drive()
    with env["sessions"]() as session:
        record = session.scalar(select(ProductionVswrMeasurementRow))
        data = read_touchstone(bytes(record.content), record.file_name)
    adapters = {a["inventory_number"]: a for a in record.file_meta["capture_settings"]["adapters"]}
    assert all(a["correction"] for a in adapters.values()) and "uncertainty_extra" not in record.file_meta
    assert {number for number, a in adapters.items() if "в полосе изделия" in a["evidence"]} == set(short)
    assert off(data) < 1e-3 and data.frequencies[-1] == pytest.approx(2997.834e6, abs=1e3) and record.complete


def test_a_file_of_the_whole_grid_corrects_the_whole_sweep(env, monkeypatch):  # noqa: F811
    """Nothing changes for it: the file keeps every point, the evidence is the one of before."""
    target, adapter = tnc_kb(env, monkeypatch, 1, file_to_hz=18e9)
    _found, _item, record, data = recorded(env, target, adapter, 1)
    one, = record.file_meta["capture_settings"]["adapters"]
    assert one["evidence"] == "точки файла без пересчёта" and "within_band" not in one
    assert len(data.frequencies) == len(GRID) and off(data) < 1e-6
