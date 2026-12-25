"""«Прервать сеанс» of a session that has measured something and waits for the next item — with the stub agent. The stop is a command of its
own, after the last step of the session. Asked which item its step was of, `_item_view` answered with an error 500, nothing was stopped
and nothing could be (24.12.2026)."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.modules.production.infrastructure import ProductionInstrumentFileRow, ProductionInstrumentRow, ProductionVswrMeasurementRow
from app.modules.production.rf_infrastructure import RfInterfaceRow, RfRepository
from app.modules.production.rf_interfaces import RfDetails
from app.modules.production.vna_session_infrastructure import VnaBenchItemRow, VnaCommandRow, VnaSessionRow
from app.shared.persistence import AuditEventRow
from app.workflows import vna_bench_api
from tests.workflows.test_vna_bench_api import (ADHOC_ROWS, REMEASURE, calibrate, capture, control_heartbeat, env, port, post,  # noqa: F401
                                                production_api, session_path, state, tokens_api)
from tests.workflows.test_vna_bench_api_more import _adapter_assembly
from tests.workflows.test_vna_bench_manual_chain import TARGET as OWN_ASSEMBLY
from tests.workflows.test_vna_pair_bench import pair_card

KINDS = ("СИ", "пара", "своя сборка", "КБ")
STOPPED_BY_ADMIN = "production.vna_bench_session_stopped_by_admin"


@pytest.fixture()
def bench(env, monkeypatch):  # noqa: F811
    """A calibrated session of the cables of the shop (a plug on both ports): an item of every kind goes between them."""
    task_id, *_rest, plan = _adapter_assembly(env, monkeypatch)
    plan["profile"]["target_step_mhz"] = 20.0   # a short КБ: the grid of the СИ serves it
    monkeypatch.setattr(vna_bench_api, "_coax_refs", lambda _factory: (tuple({**one, "Тип/Серия": "SMA-female"} for one in ADHOC_ROWS[:2]), (), ()))
    halves = [pair_card(env, number, (port("BNC", male=male), port("SMA", male=False)), norm_id=norm)
              for number, male, norm in (("СИ.050", True, "mil-55339-44c"), ("СИ.051", False, "mil-55339-46b"))]
    alone = uuid4()
    with env["sessions"]() as session:
        for key in ("cable1", "cable2"):
            end = session.scalar(select(RfInterfaceRow).where(RfInterfaceRow.instrument_id == env["ids"][key], RfInterfaceRow.series != "N"))
            end.series, end.body, end.center = "SMA", "вилка", "штырь"
        session.add(ProductionInstrumentRow(id=alone, version=1, inventory_number="ВО.012", name="Переход коаксиальный ADP1A", instrument_type="Оснастка",
                                            kind="Принадлежность", status="Действует", serial_number="T-012"))
        session.flush()
        RfRepository(session).save(alone, RfDetails((port(male=False), port(male=False)), "adapter", True, "Паспорт", norm_id="adp1a-35"))
        session.commit()
    calibrate(env)
    env["items"] = dict(zip(KINDS, (dict(kind="instrument", instrument_id=str(alone)), dict(kind="instrument", instrument_id=str(halves[0]), pair_with=str(halves[1])),
                                    OWN_ASSEMBLY, dict(kind="assembly", task_id=str(task_id), position=1))))
    return env


def measured(env, kinds) -> dict:  # noqa: F811
    for number, kind in enumerate(kinds, start=1):
        view = state(env)
        post(env, session_path(view, "/items"), {"version": view["session"]["version"], "target": env["items"][kind], "reason": REMEASURE})
        env["stub"].drive()
        items = state(env)["session"]["items"]
        assert len(items) == number and items[-1]["verdict"]["final"], kind
    return state(env)


def recorded(env):  # noqa: F811
    """Everything the measurements have left: the rows of the session, the files in the cards of the СИ, the КСВН of the КБ."""
    with env["sessions"]() as session:
        return ([(row.id, row.kind, row.verdict, row.result, row.recorded_file_id) for row in session.scalars(select(VnaBenchItemRow).order_by(VnaBenchItemRow.created_at, VnaBenchItemRow.id))],
                sorted((str(row.instrument_id), row.file_name, bytes(row.content)) for row in session.scalars(select(ProductionInstrumentFileRow))),
                [(row.id, row.max_vswr, bytes(row.content or b"")) for row in session.scalars(select(ProductionVswrMeasurementRow).order_by(ProductionVswrMeasurementRow.id))])


def stops(env) -> list[tuple[str, str]]:  # noqa: F811
    """What the instrument was told of the stop: the session's own journal of commands."""
    with env["sessions"]() as session:
        return [(row.op, row.status) for row in session.scalars(select(VnaCommandRow).where(VnaCommandRow.op.in_(("abort", "restore"))).order_by(VnaCommandRow.expected_version))]


def stop(env, view, expect=200, **said):  # noqa: F811
    return post(env, session_path(view, "/abort"), {"version": view["session"]["version"], **said}, expect)


@pytest.mark.parametrize("confirmed", [True, False], ids=["the calibration is given up", "the calibration has run out"])
@pytest.mark.parametrize("kinds", [KINDS[:1], KINDS], ids=["one СИ", "an item of each kind"])
def test_an_idle_session_with_measurements_is_stopped(bench, kinds, confirmed):
    view = measured(bench, kinds)
    session_id, kept = UUID(view["session"]["id"]), recorded(bench)
    assert view["session"]["state"] == "ready" and len(kept[0]) == len(kinds)
    if confirmed:   # a calibration in force is erased only knowingly: without the word nothing is stopped
        assert stop(bench, view, 409)["detail"]["code"] == "calibration_loss"
        assert state(bench)["session"]["state"] == "ready" and stops(bench) == []
    else:
        bench["clock"].now += vna_bench_api.timedelta(hours=4, minutes=1)
        control_heartbeat(bench["agent"])
        view = state(bench)
    stopping = stop(bench, view, **({"drop_calibration": True} if confirmed else {}))
    for seen in (stopping, state(bench)):   # the answer, and every poll while the instrument is being given back
        assert (seen["session"]["state"], [one["verdict"]["code"] for one in seen["session"]["items"]]) == ("aborting", [one["verdict"]["code"] for one in view["session"]["items"]])
    assert stop(bench, view, 409, drop_calibration=True)["detail"]["code"] == "stale"   # pressed twice, it is one stop
    bench["stub"].drive()
    assert state(bench)["session"] is None and stops(bench) == [("abort", "done"), ("restore", "done")]
    with bench["sessions"]() as session:
        assert session.get(VnaSessionRow, session_id).state == "aborted"
    assert recorded(bench) == kept
    assert post(bench, "/sessions")["session"]["status"] == "open"   # and the instrument is free


def test_a_stop_of_somebody_elses_session_by_an_administrator_is_in_the_journal_once(bench):
    measured(bench, KINDS[:1])
    kept = recorded(bench)
    with bench["sessions"]() as session:
        session.scalars(select(VnaSessionRow)).one().operator_id = uuid4()
        session.commit()
    view = state(bench)
    stop(bench, view, drop_calibration=True)
    stop(bench, view, 409, drop_calibration=True)
    bench["stub"].drive()
    with bench["sessions"]() as session:
        [event] = session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == STOPPED_BY_ADMIN))
        row = session.scalars(select(VnaSessionRow)).one()
        assert (event.aggregate_id, event.actor_name, row.state) == (row.id, "Admin", "aborted")
    assert stops(bench) == [("abort", "done"), ("restore", "done")] and recorded(bench) == kept
