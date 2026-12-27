"""A КБ in a session on the СИ grid (1 МГц – 18 ГГц) behind an adapter whose file ends lower: a TNC one is measured to 11 ГГц
(coordinator, 23.12.2026). It is left uncorrected with a widened U, because its file has to reach the end of the grid. By the
switch of `vna_band_correction` the file decides inside the band of the КБ — what is not judged need not be corrected — and is
never continued. The switch is on in these tests unless one turns it off."""

import base64
import cmath
import math
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.main import app
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production import adapter_files
from app.modules.production.infrastructure import (ProductionInstrumentFileRow, ProductionInstrumentRow, ProductionOperationRow,
                                                   ProductionTaskRow, ProductionVswrMeasurementRow)
from app.modules.production.instrument_norms import Norm, Segment
from app.modules.production.rf_infrastructure import RfRepository
from app.modules.production.rf_interfaces import RfDetails
from app.modules.production.vna_dsp import TRACES, TwoPort, cascade, read_touchstone, vswr
from app.modules.production.vna_planner import RfAsset, plan_connections
from app.modules.production.vswr import RecordVswrCommand, VswrVerdict, preview_vswr
from app.shared.identity import Actor
from app.workflows import coax_vswr_api, vna_band_correction, vna_bench_api as bench_api, vna_plan_api
from app.workflows.coax_passport_pdf import calibration_text
from app.workflows.coax_public_passport import public_item_passport
from app.workflows.coax_vswr_api import CoaxRefs
from tests.identity.test_api_tokens import tokens_api  # noqa: F401 — fixtures `env` depends on
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_vna_planner import asset, fixture, port as plan_port
from tests.production.test_vna_sessions import session_plan
from tests.warehouse.test_vna_jobs import S2_INSTRUMENT, capture  # noqa: F401
from tests.workflows.test_coax_vswr_api import NORM
from tests.workflows.test_vna_bench_api import env, measure, port, post, session_path, state, straight  # noqa: F401
from tests.workflows.test_vna_bench_api_more import _csrf, _si_grid_session, _stand_card
from tests.workflows.test_vna_bench_orientation import kb_bench, lopsided
from tests.workflows.test_vna_fixture_chain import content_of, network, oriented, profile_points

STEP = (18e9 - 1e6) / 2000   # the shop's grid: … 10 998,389 and 11 007,388 МГц, no point at 11 ГГц
GRID = [1e6 + STEP * i for i in range(2001)]
LAST = 10998.389   # МГц: the last point of the sweep inside a band to 11 ГГц, and of the file of a TNC adapter


@pytest.fixture(autouse=True)
def switch(monkeypatch):
    def turn(on: bool):
        monkeypatch.setenv(vna_band_correction.SWITCH, "1") if on else monkeypatch.delenv(vna_band_correction.SWITCH, raising=False)
    turn(True)
    return turn


def kb(points, more=0.05):
    """The КБ itself: it reflects the more the higher, so its worst point is the last one of the band."""
    s11 = [(0.01 + more * f / 18e9) * cmath.exp(2j * math.pi * f * 1e-11) for f in points]
    s21 = [0.99 * cmath.exp(-2j * math.pi * f * 45e-12) for f in points]
    return TwoPort.from_traces(list(points), dict(S11=s11, S21=s21, S12=s21, S22=[0.9 * v for v in s11]))


def filed(env, card_id, number, data, minutes=0):  # noqa: F811
    """A «Замер ВАЦ» of the shop on the card, the newest one."""
    with env["sessions"]() as session:
        session.add(ProductionInstrumentFileRow(
            id=uuid4(), instrument_id=card_id, kind="Прочее", uploaded_at=env["clock"].now + timedelta(minutes=minutes),
            file_name=f"Замер ВАЦ S50180, АКМ, {env['clock'].now:%d.%m.%Y}, {number}.s2p", content=content_of(data),
            uploaded_by=session.scalar(select(IdentityUserRow.id))))
        session.commit()


def tnc_kb(env, monkeypatch, port_no, *, band_mhz=(1.0, 11000.0), file_to_hz=11e9, file_from_hz=1e6, holds=lambda _i: True,  # noqa: F811
           seed=1.0):
    """A КБ with a TNC розетка on the side of `port_no`, the other one SMA on the cable itself; СИ.020 «SMA розетка – TNC вилка»
    is measured by the shop up to `file_to_hz`, on the points of the grid whose number `holds`. → the target, the adapter's
    network on the whole grid."""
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
    with env["sessions"]() as session:
        session.add(ProductionInstrumentRow(id=adapter_id, version=1, inventory_number="СИ.020", status="Действует",
                    name="Переход коаксиальный SMA розетка – TNC вилка", instrument_type="Оснастка", kind="Принадлежность"))
        session.add(ProductionTaskRow(id=task_id, number="VNA-T", source_idempotency_key="vna-t", source_fingerprint="x",
                    version=1, created_at=env["clock"].now, project="Тест", item="КБ3", name="Кабель", quantity=2, status="Запущено",
                    launched_by="Admin"))
        session.flush()
        RfRepository(session).save(adapter_id, RfDetails((port("SMA", male=False), port("TNC")), "adapter", True, "Паспорт",
                                                         norm_id="mil-55339-40b-43b"))
        session.add(ProductionOperationRow(id=operation_id, task_id=task_id, position=1, code="VSWR", stage="Контроль",
                    description="Контроль КСВН", seconds_per_unit=1, setup_seconds=1, norm_seconds=2))
        session.commit()
    filed(env, adapter_id, "СИ.020", network([f for i, f in enumerate(GRID) if file_from_hz <= f <= file_to_hz and holds(i)], seed))
    monkeypatch.setattr(bench_api, "vna_plan", lambda *args: deepcopy(planned))
    monkeypatch.setattr(bench_api, "_task_etk", lambda *args: (None, {"current_revision": 3}, None))
    monkeypatch.setattr(bench_api, "task_norm", lambda *args: profile["norm"])
    return dict(kind="assembly", task_id=str(task_id), position=1), network(GRID, seed)


def the_record(env):  # noqa: F811
    with env["sessions"]() as session:
        record = session.scalar(select(ProductionVswrMeasurementRow))
        assert record is not None, state(env)["session"]["items"]
        return record, read_touchstone(bytes(record.content), record.file_name)


def recorded(env, target, adapter, port_no, more=0.05):  # noqa: F811
    """The КБ measured behind the adapter as planned → (the plan, the item of the page, the record of ОТК, its corrected file)."""
    straight(env)
    view = _si_grid_session(env)
    found = post(env, session_path(view, "/plan"), {"target": target})
    assert found["refusal"] is None, found["refusal"]
    turned = port_no == 2   # side 1, SMA, is toward the port on both
    beside = oriented(adapter, turned)
    env["stub"].sweep = lambda _profile: content_of(cascade([beside, kb(GRID, more)] if port_no == 1 else [kb(GRID, more), beside]))
    measure(env, view, target)
    env["stub"].drive()
    return found, state(env)["session"]["items"][-1], *the_record(env)


def apart(data, *what):
    """How far the stored file is from these networks in a row, over every point and parameter it holds."""
    want = cascade([one(data.frequencies) for one in what])
    return max(abs(a - b) for name in TRACES for a, b in zip(data.trace(name), want.trace(name)))


def adapters_of(record) -> dict:
    return {one["inventory_number"]: one for one in record.file_meta["capture_settings"]["adapters"]}


@pytest.mark.parametrize("port_no", [1, 2])
def test_a_kb_behind_a_tnc_adapter_is_corrected_inside_its_band(env, monkeypatch, port_no):  # noqa: F811
    """Corrected at every swept point of the band and judged by them; the rest of the sweep is not in the file. The band is the
    norm's, the frequencies are the ones there are, U is the VNA's own."""
    target, adapter = tnc_kb(env, monkeypatch, port_no)
    found, item, record, data = recorded(env, target, adapter, port_no)
    assert [(a["number"], a["characterized"]) for a in found["adapters"]] == [("СИ.020", True)] and found["adapter_note"] is None
    assert apart(data, kb) < 1e-6 and list(data.frequencies) == pytest.approx([f for f in GRID if f <= 11e9], abs=1e-3)
    settings = record.file_meta["capture_settings"]
    one, = settings["adapters"]
    assert one["correction"] and one["within_band"] is True and one["reason"] == "" and one["evidence"] == (
        "точки файла без пересчёта; в полосе изделия, точки 1–10998,389 МГц")
    # Said in the row itself, with the sweep the file is a part of.
    assert settings["item_band"] == dict(band_mhz=[1.0, 11000.0], points=1223, from_hz=1e6, to_hz=pytest.approx(LAST * 1e6))
    assert (settings["start_hz"], settings["stop_hz"], settings["points"]) == (1e6, 18e9, 2001)
    assert float(record.uncertainty) == 0.045 and float(record.norm_vswr_max) == 1.5   # 2 % · 1,5²: nothing of the adapter's
    assert "uncertainty_extra" not in record.file_meta and "uncertainty_extra" not in settings
    inside = [max(vswr(a), vswr(b)) for a, b in zip(data.s11, data.s22)]
    assert float(record.max_vswr) == round(max(inside), 4) and record.verdict == "pass" and record.complete
    assert item["verdict"]["code"] == "pass" and item["verdict"]["instrument_check"]["status"] == "ok"
    assert [point["vswr"] for point in item["trace"]] == pytest.approx(inside) and item["trace"][-1]["mhz"] == pytest.approx(LAST)
    # Truthful: the judged band is the norm's, no frequency is rounded up to it, nothing is said of a limit of the stand.
    assert (float(record.band_from_mhz), float(record.band_to_mhz)) == (1.0, 11000.0) and record.points == len(inside) == 1223
    assert float(record.max_vswr_mhz) == LAST == item["verdict"]["worst_mhz"]
    assert not {"stand_top_mhz", "stand_note", "norm_band_to_mhz", "capture_warnings"} & set(record.file_meta)
    assert "предел стенда" not in f"{record.verdict_reason} {record.file_meta} {bytes(record.content)[:3000].decode()}".lower()
    assert printed(env, target) == ("1223 точки, 1,0 МГц – 10,998 ГГц.", "0,001 – 10,998 ГГц", 1223)


def printed(env, target):  # noqa: F811
    """What the passports say of the sweep: the line of the PDF, the band of the public page, the number of points."""
    answer = env["admin"].get(f"/api/production/vswr/tasks/{target['task_id']}/serials/1/passport")
    assert answer.status_code == 200, answer.text
    check, = answer.json()["checks"]
    line = calibration_text(check, answer.json()["norm"]["band_mhz"]).replace("\u00a0", " ")
    return line.split("дБм, ")[1], public_item_passport(answer.json())["measured_band"], check["measurement"]["points"]


@pytest.mark.parametrize("value", [None, "", "0", "true"])
def test_without_the_switch_everything_is_as_before(env, monkeypatch, switch, value):  # noqa: F811
    """The adapter stays in the КБ, U is widened by it, the whole sweep is in the file, and the row says nothing new."""
    switch(False)
    if value is not None:
        monkeypatch.setenv(vna_band_correction.SWITCH, value)
    target, adapter = tnc_kb(env, monkeypatch, 1)
    found, item, record, data = recorded(env, target, adapter, 1)
    reason = "файл снят до 10998,4 МГц, нужно до 18000 МГц — выше файла не продолжают"
    assert found["adapter_note"] == f"поправка на переход СИ.020 не внесена: {reason}" and not found["adapters"][0]["characterized"]
    settings = record.file_meta["capture_settings"]
    one, = settings["adapters"]
    assert set(one) == {"side", "order", "inventory_number", "instrument_id", "file_name", "sha256", "reversed", "correction",
                        "reason", "evidence"} and not one["correction"] and one["reason"] == reason
    assert "item_band" not in settings and "deembedding" not in settings and len(data.frequencies) == len(GRID) == record.points
    assert record.file_meta["uncertainty_extra"] == 0.5124 and float(record.uncertainty) == 0.5574
    assert record.complete and record.verdict == "pass" == item["verdict"]["code"]
    assert printed(env, target) == ("1223 точки, 1,0 МГц – 11 ГГц.", "0,001 – 11 ГГц", 2001)   # those judged; the sweep has 2001


@pytest.mark.parametrize("on, verdict, widened", [(False, "pass", 0.5574), (True, "fail", 0.045)])
def test_a_kb_that_passed_by_the_widened_u_only_is_rejected_when_corrected(env, monkeypatch, switch, on, verdict, widened):  # noqa: F811
    """КСВН 1,564 of the КБ itself at a norm 1,5: above the norm with the U of the VNA, below it with the adapter's share."""
    switch(on)
    target, adapter = tnc_kb(env, monkeypatch, 1)
    _found, item, record, _data = recorded(env, target, adapter, 1, more=0.3437)
    assert (record.verdict, float(record.uncertainty), item["verdict"]["code"]) == (verdict, widened, verdict) and record.complete
    assert 1.5 + 0.045 < float(record.max_vswr) < 1.5 + 0.5574
    if on:
        assert float(record.max_vswr) == pytest.approx(1.5641, abs=2e-4)
        assert record.verdict_reason == f"КСВН {record.max_vswr:f} выше нормы 1,5 с погрешностью ВАЦ ±0,045".replace(".", ",")


@pytest.mark.parametrize("band, file_from, first, last, line", [
    # ends lower than the file
    ((1.0, 6000.0), 1e6, 1.0, 5994.667, ("667 точек, 1,0 МГц – 5,995 ГГц.", "0,001 – 5,995 ГГц", 667)),
    # begins above the start of the file, the sweep below it
    ((100.0, 11000.0), 50e6, 108.994, LAST, ("1211 точек, 109 МГц – 10,998 ГГц.", "0,109 – 10,998 ГГц", 1211))])
def test_the_file_has_to_cover_the_band_only(env, monkeypatch, band, file_from, first, last, line):  # noqa: F811
    target, adapter = tnc_kb(env, monkeypatch, 1, band_mhz=band, file_from_hz=file_from)
    _found, _item, record, data = recorded(env, target, adapter, 1)
    assert apart(data, kb) < 1e-6 and [data.frequencies[0], data.frequencies[-1]] == pytest.approx([first * 1e6, last * 1e6], abs=1e3)
    assert record.complete and record.verdict == "pass" and [float(record.band_from_mhz), float(record.band_to_mhz)] == list(band)
    # Every point of the sweep in the band is there: the passport never calls it a part of the norm's band, its file read or not.
    assert printed(env, target) == line
    monkeypatch.setattr(coax_vswr_api, "_judged", lambda *_args: None)
    assert printed(env, target) == line


@pytest.mark.parametrize("on", [True, False])
def test_a_file_too_coarse_above_the_band_corrects_inside_it(env, monkeypatch, switch, on):  # noqa: F811
    """The file goes to 18 ГГц, but above 11 ГГц it holds every hundredth point: S21 turns by more than 5° between them, and there
    nothing may be interpolated (СТО 12.5.2). In the band it has every point — that is what is judged."""
    switch(on)
    target, adapter = tnc_kb(env, monkeypatch, 1, file_to_hz=18e9, holds=lambda i: i < 1223 or i % 100 == 0)
    _found, _item, record, data = recorded(env, target, adapter, 1)
    one, = record.file_meta["capture_settings"]["adapters"]
    if on:
        assert one["correction"] and one["within_band"] is True and apart(data, kb) < 1e-6
        assert (len(data.frequencies), float(record.max_vswr_mhz), record.complete, float(record.uncertainty)) == (1223, LAST, True, 0.045)
    else:
        assert not one["correction"] and one["reason"] == ("фаза S21 файла меняется на 6,8° за шаг файла (больше 5°) — пересчёт на "
                                                           "сетку сеанса не допускается (СТО п. 12.5.3)")
        assert len(data.frequencies) == len(GRID) and record.file_meta["uncertainty_extra"] > 0


def test_a_band_with_one_point_of_the_grid_is_measured_as_before(env, monkeypatch, switch):  # noqa: F811
    """A customer's 1570–1580 МГц holds 1575,9125 МГц only. Corrected there alone, the result would be a file of one row, which is
    no measurement — so the adapter stays in the КБ, as without the switch, and the КБ is recorded."""
    target, adapter = tnc_kb(env, monkeypatch, 1, band_mhz=(1570.0, 1580.0))
    found, _item, record, data = recorded(env, target, adapter, 1)
    one, = record.file_meta["capture_settings"]["adapters"]
    assert found["adapter_note"] == f"поправка на переход СИ.020 не внесена: {one['reason']}"
    assert one["reason"] == "файл снят до 10998,4 МГц, нужно до 18000 МГц — выше файла не продолжают" and not one["correction"]
    assert record.complete and record.verdict == "pass" and float(record.max_vswr_mhz) == 1575.913 and len(data.frequencies) == len(GRID)
    assert record.file_meta["uncertainty_extra"] > 0 and "item_band" not in record.file_meta["capture_settings"]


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
    assert record.file_meta["uncertainty_extra"] > 0 and len(data.frequencies) == len(GRID) and apart(data, kb) > 5e-3
    assert "item_band" not in record.file_meta["capture_settings"]


def test_a_file_that_begins_inside_the_band_is_refused_as_before(env, monkeypatch):  # noqa: F811
    """Its norm begins at 0,5 ГГц: nothing says what the adapter does from 1 to 55 МГц."""
    target, _adapter = tnc_kb(env, monkeypatch, 1, file_from_hz=50e6)
    view = _si_grid_session(env)
    refusal = post(env, session_path(view, "/plan"), {"target": target}, expect=409)["detail"]
    assert refusal["code"] == "adapter_uncharacterized" and "ни файл, ни норма не покрывают полосу изделия 1 МГц–11 ГГц" in refusal["message"]


def test_a_file_of_the_whole_grid_corrects_the_whole_sweep(env, monkeypatch):  # noqa: F811
    """Nothing changes for it: the file keeps every point, the evidence is the one of before."""
    target, adapter = tnc_kb(env, monkeypatch, 1, file_to_hz=18e9)
    _found, _item, record, data = recorded(env, target, adapter, 1)
    one, = record.file_meta["capture_settings"]["adapters"]
    assert one["evidence"] == "точки файла без пересчёта" and "within_band" not in one
    assert "item_band" not in record.file_meta["capture_settings"] and len(data.frequencies) == len(GRID) and apart(data, kb) < 1e-6


# ---- the chain of the shop: 3,5 мм розетка – розетка, then the adapter of the item's own series, on both ports; planned for real ---

def shop_chain(env, monkeypatch, files: dict, networks: dict, *, vswr_max=1.35):  # noqa: F811
    """`files` — {number: МГц its file ends at}, of a КБ to 3 ГГц; `networks` — {number: what the adapter is}, by default a
    lopsided precise one and a plain one. Side 1 of each is toward its port. → (the record, its corrected file)."""
    ids, target = kb_bench(env, monkeypatch, "instrument")
    for module in (vna_plan_api, bench_api):
        monkeypatch.setattr(module, "task_norm", lambda *args: {**NORM, "bandMhz": [1, 3000], "vswrMax": vswr_max})
    points = profile_points(env)
    what = {number: networks.get(number, lopsided if number in ("СИ.050", "СИ.051") else plain)
            for number in ("СИ.050", "СИ.054", "СИ.055", "СИ.051")}
    for number, network_of in what.items():
        filed(env, ids[number], number, network_of([f for f in points if f <= files.get(number, 18000) * 1e6]), minutes=2)
    row = [what["СИ.050"](points), what["СИ.054"](points), kb(points), oriented(what["СИ.055"](points), True),
           oriented(what["СИ.051"](points), True)]
    env["stub"].sweep = lambda _profile: content_of(cascade(row))
    measure(env, state(env), target)
    env["stub"].drive()
    return the_record(env)


def plain(points):
    return network(points, 1.0)


def reflecting(points):
    """|Γ| 0,05 at both ends and every frequency."""
    s11 = [0.05 * cmath.exp(2j * math.pi * f * 3e-11) for f in points]
    s21 = [0.99 * cmath.exp(-2j * math.pi * f * 20e-12) for f in points]
    return TwoPort.from_traces(list(points), dict(S11=s11, S21=s21, S12=s21, S22=s11))


@pytest.mark.parametrize("short", [("СИ.054",), ("СИ.055",), ("СИ.054", "СИ.055")])
def test_a_short_file_behind_a_long_one_is_corrected_with_it(env, monkeypatch, short):  # noqa: F811
    """On one port or on both the file of the second adapter ends with the band of the КБ, the first one's with the grid."""
    record, data = shop_chain(env, monkeypatch, dict.fromkeys(short, 3000), {})
    adapters = adapters_of(record)
    assert all(a["correction"] for a in adapters.values()) and "uncertainty_extra" not in record.file_meta
    assert {number for number, a in adapters.items() if a.get("within_band")} == set(short)
    assert {number for number, a in adapters.items() if "в полосе изделия" in a["evidence"]} == set(short)
    assert apart(data, kb) < 1e-3 and data.frequencies[-1] == pytest.approx(2997.834e6, abs=1e3) and record.complete


@pytest.mark.parametrize("on, widened, u, left_in", [(True, 0.1404, 0.1658, ["СИ.054"]), (False, 0.2989, 0.3243, ["СИ.050", "СИ.054"])])
def test_a_chain_is_corrected_from_the_port_up_to_the_first_file_that_does_not_reach(env, monkeypatch, switch, on, widened, u,  # noqa: F811
                                                                                    left_in):
    """СТО 12.5.3. |Γ| 0,05 each, norm 1,30: the near one covers the band, the far one ends at 2 ГГц — only the far one is left
    in the КБ and in U; as before both, for the file of the near one ends below the grid."""
    switch(on)
    monkeypatch.setattr(bench_api, "_adapter_file_problem", lambda *_args: "")   # how far the files reach is under test
    monkeypatch.setattr(bench_api, "norm_for", lambda *_args: Norm("Норма", "тест", 0.0, (Segment(27.0, 1.10),)))   # |Γ| 0,048
    record, data = shop_chain(env, monkeypatch, {"СИ.050": 3000, "СИ.054": 2000}, {"СИ.050": reflecting, "СИ.054": reflecting},
                              vswr_max=1.30)
    adapters = adapters_of(record)
    assert [number for number, a in adapters.items() if not a["correction"]] == left_in
    assert record.file_meta["uncertainty_extra"] == widened and float(record.uncertainty) == u
    assert record.file_meta["uncertainty_extra_reason"] == f"U расширена на ±{widened} за переходы без поправки: ".replace(".", ",") + (
        "; ".join(f"{number} |Γ| ≤ 0,05 (файл)" for number in left_in))
    if on:
        assert adapters["СИ.050"]["within_band"] is True and adapters["СИ.054"]["reason"] == (
            "файл снят до 1998,89 МГц, нужно до 2997,83 МГц — выше файла не продолжают")
        assert len(data.frequencies) == 667 and apart(data, reflecting, kb) < 1e-3
    else:
        assert adapters["СИ.054"]["reason"] == "ближе к порту стоит СИ.050, поправка на который не внесена"
        assert len(data.frequencies) == 4001 and apart(data, reflecting, reflecting, kb) < 1e-3


def test_one_port_is_corrected_inside_the_band_while_the_other_keeps_its_adapter(env, monkeypatch):  # noqa: F811
    """Each port by its own files: the КБ and what is left of port 2, over the points of the band; U widened by that one only."""
    record, data = shop_chain(env, monkeypatch, {"СИ.054": 3000, "СИ.055": 2000}, {})
    adapters = adapters_of(record)
    assert {number: (a["side"], a["correction"], a.get("within_band", False)) for number, a in adapters.items()} == {
        "СИ.050": ("left", True, False), "СИ.054": ("left", True, True),
        "СИ.051": ("right", True, False), "СИ.055": ("right", False, False)}
    assert adapters["СИ.055"]["reason"] == "переход СИ.055 пригоден до 2 ГГц, а полоса изделия — до 3 ГГц (СТО 12.5.3)"
    # MIL-PRF-55339/55 at 3 ГГц is 1,065: |Γ| 0,0315 to the 0,1489 of the norm 1,35.
    assert record.file_meta["uncertainty_extra"] == 0.0903 and "СИ.055 |Γ| ≤ 0,0315 (норма)" in record.file_meta["uncertainty_extra_reason"]
    assert record.complete and len(data.frequencies) == 667 == record.file_meta["capture_settings"]["item_band"]["points"]
    assert apart(data, kb, lambda points: oriented(plain(points), True)) < 1e-3


# ---- the record is judged the same later -------------------------------------------------------------------------------------

@pytest.mark.parametrize("on", [True, False])
def test_a_stored_record_is_judged_the_same_from_its_own_file(env, monkeypatch, switch, on):  # noqa: F811
    """From the row alone — its file, settings and norm — for whoever judges it later, and whatever the switch is by then."""
    switch(on)
    target, adapter = tnc_kb(env, monkeypatch, 1)
    _found, _item, record, _data = recorded(env, target, adapter, 1)
    switch(not on)
    meta = record.file_meta
    again, stored = preview_vswr(RecordVswrCommand(
        task_id=UUID(target["task_id"]), position=2, instrument_id=record.instrument_id, file_name=record.file_name,
        content=bytes(record.content), norm=record.norm, actor=Actor(id=record.inspector_id, name=record.inspector_name, department=""),
        now=env["clock"].now, port_mapping=record.port_mapping, capture_settings=meta["capture_settings"],
        capture_verified=meta["capture_verified"], extra_uncertainty=record.uncertainty.__class__(str(meta.get("uncertainty_extra", 0))),
        extra_uncertainty_reason=meta.get("uncertainty_extra_reason", "")), app.state.production_uow_factory())
    assert not stored and again.complete and again.verdict is VswrVerdict.PASS
    for name in ("max_vswr", "max_vswr_mhz", "uncertainty", "band_from_mhz", "band_to_mhz", "points", "verdict_reason", "norm_vswr_max"):
        assert getattr(again, name) == getattr(record, name), name
    assert again.verdict.value == record.verdict and list(again.end_results) == record.end_results


def test_the_file_of_the_record_uploaded_by_hand_is_that_record(env, monkeypatch):  # noqa: F811
    """«Замеры КСВН» takes the corrected file downloaded from ERP: it is the evidence of this item already — the same number and
    verdict, no second attempt. By itself it would be a sweep that ends below the band, and the item «брак»."""
    target, adapter = tnc_kb(env, monkeypatch, 1)
    _found, _item, record, _data = recorded(env, target, adapter, 1)
    body = dict(task_id=target["task_id"], position=1, instrument_id=str(record.instrument_id), file_name=record.file_name,
                file_base64=base64.b64encode(bytes(record.content)).decode(), remeasure_reason="файл из ERP", file_confirmed=True)
    asked, taken = (env["admin"].post("/api/production/vswr" + path, json=body, headers=_csrf(env["admin"])) for path in ("/preview", ""))
    assert asked.status_code == 200 == taken.status_code, asked.text + taken.text
    assert asked.json()["recorded"] is True and taken.json()["measurement"]["id"] == str(record.id)
    for found in (asked.json()["measurement"], taken.json()["measurement"]):
        assert (found["verdict"], found["max_vswr"], found["attempt"]) == ("pass", float(record.max_vswr), 1)
    with env["sessions"]() as session:
        assert len(list(session.scalars(select(ProductionVswrMeasurementRow.id)))) == 1


def test_nobody_but_the_server_says_that_a_file_keeps_the_band(env, monkeypatch):  # noqa: F811
    """The word of a client would turn a sweep that ends too early into a measured band."""
    target, adapter = tnc_kb(env, monkeypatch, 1)
    _found, _item, record, _data = recorded(env, target, adapter, 1)
    said = {key: record.file_meta["capture_settings"][key] for key in ("start_hz", "stop_hz", "points", "item_band")}
    one = dict(file_name=record.file_name, file_base64=base64.b64encode(bytes(record.content)).decode(), capture_settings=said)
    where = dict(task_id=target["task_id"], position=2, instrument_id=str(record.instrument_id), remeasure_reason="файл из ERP")
    for body in ({**where, **one}, {**where, "files": [{**one, "end": "A"}]}):
        for path in ("/preview", ""):
            answer = env["admin"].post("/api/production/vswr" + path, json=body, headers=_csrf(env["admin"]))
            assert answer.status_code == 422 and "item_band" in answer.text, answer.text
    with env["sessions"]() as session:
        assert len(list(session.scalars(select(ProductionVswrMeasurementRow.id)))) == 1


# ---- the plan asks the files what the bench asks them -------------------------------------------------------------------------

def tnc_side(env, monkeypatch, points, *, norm_id="mil-55339-40b-43b"):  # noqa: F811
    """The КБ of `_real_plan_setup` goes to 11 ГГц and has a TNC розетка on side А; СИ.020 «SMA вилка – TNC вилка» of the shop is
    measured on these points to 10 998,389 МГц. → its id."""
    rows, coax, rest = CoaxRefs.get(None)
    monkeypatch.setattr(CoaxRefs, "get", lambda self: (
        ({**rows[0], "coaxType": "TNC female", "Частота до, ГГц": "11"}, rows[1]), coax, rest))
    for module in (vna_plan_api, bench_api):
        monkeypatch.setattr(module, "task_norm", lambda *args: {**NORM, "bandMhz": [1, 11000]})
    adapter = _stand_card(env, "СИ.020", "Переход коаксиальный SMA вилка – TNC вилка", RfDetails(
        (port("SMA", maximum=18), port("TNC", maximum=11)), "adapter", True, "Паспорт", 0, norm_id=norm_id))
    filed(env, adapter, "СИ.020", plain([f for f in points if f <= 11e9]))
    return adapter


def tnc_shop(env, monkeypatch, **card):  # noqa: F811
    """A session of the instrument grid, nothing of the plan stubbed: СИ.020 stands behind the 3,5 мм розетка – розетка of port 1.
    → the target, the id of СИ.020."""
    _ids, target = kb_bench(env, monkeypatch, "instrument")
    points = profile_points(env)
    adapter = tnc_side(env, monkeypatch, points, **card)
    row = [lopsided(points), plain(points), kb(points), oriented(lopsided(points), True)]   # СИ.055 is an ideal thru
    env["stub"].sweep = lambda _profile: content_of(cascade(row))
    return target, adapter


def planned(env, target, *grid):  # noqa: F811
    with env["sessions"]() as session:
        operation = session.scalar(select(ProductionOperationRow.id).where(ProductionOperationRow.task_id == UUID(target["task_id"])))
    return vna_plan_api.vna_plan(UUID(target["task_id"]), operation, UUID(S2_INSTRUMENT), None, env["clock"].now,
                                 app.state.production_uow_factory, None, None, frozenset(), *grid)


@pytest.mark.parametrize("on", [True, False])
def test_the_plan_and_the_bench_give_one_answer_on_a_tnc_adapter(env, monkeypatch, switch, on):  # noqa: F811
    """Neither is stubbed. For a session on the instrument grid the plan counts on the correction exactly when the bench makes it;
    a КБ in its own session is swept to 11 000 МГц, and there the file does not reach — by the switch or not."""
    switch(on)
    target, adapter = tnc_shop(env, monkeypatch)
    chains = planned(env, target, tuple(profile_points(env)))["chains"]
    counted = str(adapter) in {one["instrument_id"] for one in chains["characterizations"]}
    found = post(env, session_path(state(env), "/plan"), {"target": target})
    assert found["refusal"] is None, found["refusal"]
    judged = {a["number"]: a["characterized"] for a in found["adapters"]}
    assert counted is on is judged["СИ.020"] and all(ok for number, ok in judged.items() if number != "СИ.020")
    assert chains["method"] == ("с исключением переходника (де-эмбеддинг)" if on else "через переходник после калибровки")
    measure(env, state(env), target)
    env["stub"].drive()
    record, data = the_record(env)
    assert adapters_of(record)["СИ.020"]["correction"] is on and (apart(data, kb) < 1e-3) is on
    own = planned(env, target)["chains"]
    assert str(adapter) not in {one["instrument_id"] for one in own["characterizations"]}
    switch(not on)
    assert planned(env, target)["chains"] == own


@pytest.mark.parametrize("on", [True, False])
def test_the_plan_does_not_refuse_what_the_bench_corrects(env, monkeypatch, switch, on):  # noqa: F811
    """No norm on the card, only the owner's concession «допущен до 11 ГГц»: uncorrected, nothing bounds the adapter from 10 998 to
    11 000 МГц, and the plan refuses the КБ. The bench corrects it at every point it sweeps — so does the plan by the switch."""
    switch(on)
    target, _adapter = tnc_shop(env, monkeypatch, norm_id="")
    monkeypatch.setattr(adapter_files, "concession_for", lambda *_args: SimpleNamespace(fmax_ghz=11.0))
    found = post(env, session_path(state(env), "/plan"), {"target": target}, expect=200 if on else 409)
    if not on:
        assert found["detail"]["code"] == "adapter_uncharacterized" and "не покрыто 10,998–11 ГГц" in found["detail"]["message"]
        return
    assert found["refusal"] is None, found["refusal"]
    measure(env, state(env), target)
    env["stub"].drive()
    record, data = the_record(env)
    assert adapters_of(record)["СИ.020"]["within_band"] and record.complete and apart(data, kb) < 1e-3
