"""«ВАЦ · Своя сборка»: заводской № по выбору человека (владелец 17.12.2026) — при замере или после него, до выдачи паспорта;
исправление — в журнал; тот же номер — предупреждение; норма и вердикт не меняются."""
import re

import pytest
from sqlalchemy import select

from app.modules.production.vna_session_infrastructure import VnaBenchItemRow
from app.shared.persistence import AuditEventRow
from tests.identity.test_api_tokens import _csrf, tokens_api  # noqa: F401 — fixtures `env` depends on
from tests.production.test_api import production_api  # noqa: F401
from tests.warehouse.test_vna_jobs import capture  # noqa: F401
from tests.workflows.test_vna_bench_api import (  # noqa: F401 — helpers and fixtures shared with the bench tests
    ADHOC_ROWS,
    REMEASURE,
    URL,
    calibrate,
    env,
    measure,
    post,
    session_path,
    state,
)

ASSEMBLY = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)
NAME = "Сборка SMA-C174P – SMA-C316F, RG-316, 150 мм"


@pytest.fixture
def bench(env, monkeypatch):
    from app.workflows import vna_bench_api as bench_api

    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (ADHOC_ROWS, (), ()))
    env["stub"].dut_vswr = 1.2
    calibrate(env)
    return env


def _measured(env, number=None, reason=REMEASURE):
    target = {**ASSEMBLY, **({"factory_number": number} if number is not None else {})}
    measure(env, state(env), target, reason=reason)
    env["stub"].drive()
    return state(env)["session"]["items"][-1]


def _set(env, item, number, expect=200):
    view = state(env)
    return post(env, session_path(view, f"/items/{item['id']}/factory-number"),
                {"version": view["session"]["version"], "factory_number": number}, expect)


def _issue(env, item, expect=200):
    response = env["admin"].post(URL + session_path(state(env), f"/items/{item['id']}/passport"), headers=_csrf(env["admin"]))
    assert response.status_code == expect, response.text
    return response.json()


def _journal(env):
    with env["sessions"]() as session:
        return [(e.actor_name, e.details) for e in session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "production.vna_adhoc_factory_number_set").order_by(AuditEventRow.occurred_at))]


def test_number_given_at_measurement_is_kept_as_typed_and_reaches_the_passport_and_the_journal(bench):
    item = _measured(bench, "  FRX.M.x.SMSF.1  ")
    assert item["target"]["factory_number"] == "FRX.M.x.SMSF.1" and item["target"]["name"] == NAME
    assert item["verdict"]["code"] == "pass" and item["verdict"]["final"]   # the verdict does not depend on the number
    assert item["passport_issued"] is None and item["same_number"] == []
    with bench["sessions"]() as session:
        assert [r.adhoc["factory_number"] for r in session.scalars(select(VnaBenchItemRow))] == ["FRX.M.x.SMSF.1"]
    passport = _issue(bench, item)
    assert passport["product"]["factory_number"] == "FRX.M.x.SMSF.1"
    assert re.fullmatch(r"\d\d\.\d\d\.\d{4}-[0-9A-F]{6}", passport["adhoc"]["number"]) and passport["verdict"] == "pass"
    rows = bench["admin"].get(URL + "/history").json()["rows"]
    own = [r for r in rows if r.get("kind") == "adhoc"]
    assert len(own) == 1 and own[0]["factory_number"] == "FRX.M.x.SMSF.1" and own[0]["product"] == NAME
    assert own[0]["verdict"] == "pass" and own[0]["task_number"] == "" and own[0]["max_vswr"] > 1


def test_without_a_number_everything_stays_as_before(bench):
    item = _measured(bench)
    assert item["target"]["factory_number"] is None and item["same_number"] == []
    response = bench["admin"].get(URL + session_path(state(bench), f"/items/{item['id']}/passport"))
    assert response.status_code == 200, response.text
    assert response.json()["product"]["factory_number"] is None and response.json()["adhoc"]["issued"] is None
    with bench["sessions"]() as session:
        assert "factory_number" not in session.scalars(select(VnaBenchItemRow)).one().adhoc
    own = [r for r in bench["admin"].get(URL + "/history").json()["rows"] if r.get("kind") == "adhoc"]
    assert own[0]["factory_number"] is None


def test_number_entered_and_corrected_after_the_measurement_is_journaled_until_the_passport_is_issued(bench):
    item = _measured(bench)
    verdict = item["verdict"]
    item = _set(bench, item, " ФРХ.Сб.1 ")["session"]["items"][-1]   # Cyrillic kept as typed
    assert item["target"]["factory_number"] == "ФРХ.Сб.1" and item["verdict"] == verdict
    item = _set(bench, item, "FRX.M.x.SMSF.2")["session"]["items"][-1]
    _set(bench, item, "FRX.M.x.SMSF.2")   # the same value — nothing to journal
    assert [details["before"] for _, details in _journal(bench)] == [None, "ФРХ.Сб.1"]
    assert [details["after"] for _, details in _journal(bench)] == ["ФРХ.Сб.1", "FRX.M.x.SMSF.2"]
    assert all(details["assembly"] == NAME and details["run_id"] == item["id"] for _, details in _journal(bench))
    passport = _issue(bench, item)
    assert passport["product"]["factory_number"] == "FRX.M.x.SMSF.2" and passport["adhoc"]["issued"]["by"]
    item = state(bench)["session"]["items"][-1]
    assert item["passport_issued"]["by"] and item["passport_issued"]["at"]
    refused = _set(bench, item, "FRX.M.x.SMSF.3", 409)
    assert refused["detail"]["code"] == "passport_issued" and "не меняется" in refused["detail"]["message"]
    again = _issue(bench, item)   # a reprint: the same passport, no second issue in the journal
    assert again["product"]["factory_number"] == "FRX.M.x.SMSF.2" and again["adhoc"] == passport["adhoc"]
    with bench["sessions"]() as session:
        issued = session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "production.vna_adhoc_passport_issued")).all()
        assert len(issued) == 1 and issued[0].details["factory_number"] == "FRX.M.x.SMSF.2"


def test_a_number_can_be_removed_before_the_passport(bench):
    item = _measured(bench, "FRX.1")
    item = _set(bench, item, "   ")["session"]["items"][-1]
    assert item["target"]["factory_number"] is None
    assert _journal(bench)[-1][1]["before"] == "FRX.1" and _journal(bench)[-1][1]["after"] is None


def test_the_same_number_twice_warns_with_the_other_measurement_and_is_not_refused(bench):
    first = _measured(bench, "FRX.M.x.SMSF.1")
    second = _measured(bench, "frx.m.x.smsf.1 ")   # a re-measure of the same piece: accepted
    assert second["id"] != first["id"] and second["target"]["factory_number"] == "frx.m.x.smsf.1"
    assert [(o["kind"], o["name"]) for o in second["same_number"]] == [("adhoc", NAME)]
    assert second["same_number"][0]["measured_at"] and second["same_number"][0]["operator"]
    first = next(i for i in state(bench)["session"]["items"] if i["id"] == first["id"])
    assert len(first["same_number"]) == 1   # both name each other
    third = _set(bench, second, "FRX.M.x.SMSF.9")["session"]["items"][-1]
    assert third["same_number"] == []


def test_correction_before_any_measurement_and_bad_numbers_are_refused(bench):
    view = state(bench)
    measure(bench, view, {**ASSEMBLY, "factory_number": "FRX.1"})   # the sweep is not done yet
    item = state(bench)["session"]["items"][-1]
    assert _set(bench, item, "FRX.2", 409)["detail"]["code"] in ("not_measured", "busy")
    bench["stub"].drive()
    item = state(bench)["session"]["items"][-1]
    for bad in ("FRX\n1", "X" * 65):
        _set(bench, item, bad, 422)
    view = state(bench)
    post(bench, session_path(view, "/items"), {"version": view["session"]["version"], "reason": REMEASURE,
                                               "target": {**ASSEMBLY, "factory_number": "A\tB"}}, 422)


def test_an_old_screen_sends_the_target_back_without_or_with_the_new_key(bench):
    item = _measured(bench)
    old = {k: v for k, v in item["target"].items() if k != "factory_number"}   # the display keys of an old screen
    plan = post(bench, session_path(state(bench), "/plan"), {"target": old})
    assert plan["refusal"] is None
    plan = post(bench, session_path(state(bench), "/plan"), {"target": item["target"]})   # sent back as received
    assert plan["refusal"] is None


def test_an_old_item_without_the_key_reads_as_no_number_and_can_get_one(bench):
    item = _measured(bench, "FRX.1")
    with bench["sessions"]() as session:   # an item stored by the previous version: no key at all
        row = session.scalars(select(VnaBenchItemRow)).one()
        row.adhoc = {k: v for k, v in row.adhoc.items() if k != "factory_number"}
        session.commit()
    item = state(bench)["session"]["items"][-1]
    assert item["target"]["factory_number"] is None and item["passport_issued"] is None
    assert _set(bench, item, "FRX.7")["session"]["items"][-1]["target"]["factory_number"] == "FRX.7"
