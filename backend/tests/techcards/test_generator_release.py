"""Generator «Проверка → Выпуск» (RD9, 10.12.2026): the build of the generator never issues a revision of an issued ETK
that does not change it, and never drops a change silently — for this endpoint «changed» is the whole document without
its service marks, every difference named in Russian; the revision that goes out carries what changed and the warnings
it accepted (stamped by the server); an ETK is never issued with a server-side warning that was neither fixed nor
accepted; a revision of an issued card needs the issue right; a save over an older draft is refused in words."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from app.main import app
from app.modules.references.application import RecordArchiveCommand, set_record_archived
from app.modules.references.domain import TechOperationRecord, TechOperationTab
from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork
from app.modules.references.shrink_temperature import DOCUMENT, KIND, LOWER, UPPER
from app.modules.techcards.etk_derive import (
    PINOUT_FIELD, comparable_document, issued_document_changes, open_warnings,
)
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.identity import Actor
from tests.techcards.test_assembly_drafts_api import _card, _csrf, drafts_api  # noqa: F401
from tests.techcards.test_build_preview import _accept_all, _build, _build_accepted, _counts, _preview
from tests.techcards.test_scheme_corrections import CORRECTED, GENERATOR

NOW = datetime(2026, 12, 27, 12, 0)
LINKS = [{"wire": "W1", "from": {"end": "X1", "pin": 1}, "to": {"end": "X2", "pin": 1}}]
RESTORE_FIXTURE = json.loads((Path(__file__).resolve().parents[3] / "frontend" / "src" / "__fixtures__" / "tcN01RestoreRelease.json")
                             .read_text(encoding="utf-8"))
SWAPPED = [{"wire": "W1", "from": {"end": "X1", "pin": 1}, "to": {"end": "X2", "pin": 2}}]


def _issue(admin, card: dict) -> dict:
    issued = admin.post(f"/api/techcards/projects/{card['id']}/issue", headers=_csrf(admin), json={"version": card["version"]})
    assert issued.status_code == 200, issued.text
    return issued.json()


def _issued(admin, config: dict = GENERATOR) -> tuple[dict, list[dict]]:
    card = _card(admin)
    accepted = _accept_all(admin, card, config)
    return _issue(admin, _build(admin, card, config, accepted)), accepted


def _rebuild(admin, card: dict, config: dict, accepted: list[dict] | None):
    return admin.post(f"/api/techcards/projects/{card['id']}/build", headers=_csrf(admin), json={
        "version": card["version"], "config": deepcopy(config),
        **({"accepted_warnings": accepted} if accepted is not None else {}),
    })


def _revisions(admin, card: dict) -> list[dict]:
    return admin.get(f"/api/techcards/projects/{card['id']}/revisions").json()["items"]


def _latest(admin, card: dict) -> dict:
    return max(_revisions(admin, card), key=lambda item: item["revision"])


# ── what «changed» means for «Выпустить ревизию N» ──

def test_preview_of_a_draft_has_no_changes_and_of_an_issued_card_lists_them(drafts_api):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    card = _card(admin, "КБ2")
    draft = _preview(admin, card, GENERATOR)
    assert draft.status_code == 200, draft.text
    assert draft.json()["changes"] is None

    issued, accepted = _issued(admin)
    same = admin.post(f"/api/techcards/projects/{issued['id']}/build/preview", headers=_csrf(admin), json={
        "version": issued["version"], "config": deepcopy(GENERATOR), "accepted_warnings": accepted,
    })
    assert same.status_code == 200, same.text
    assert same.json()["changes"] == []

    changed = admin.post(f"/api/techcards/projects/{issued['id']}/build/preview", headers=_csrf(admin), json={
        "version": issued["version"], "config": {**deepcopy(GENERATOR), "route": CORRECTED}, "accepted_warnings": accepted,
    })
    assert changed.status_code == 200, changed.text
    assert [item["field"] for item in changed.json()["changes"]] == ["Схема ПФ"]


def test_byte_identical_rebuild_writes_nothing(drafts_api):  # noqa: F811
    sessions, _clock, admin = drafts_api
    issued, accepted = _issued(admin)
    before = _counts(sessions)

    again = _rebuild(admin, issued, GENERATOR, accepted)

    assert again.status_code == 200, again.text
    assert again.json()["revision"] == 1 and again.json()["version"] == issued["version"]
    assert _counts(sessions) == before
    assert [item["revision"] for item in _revisions(admin, issued)] == [1]


def test_a_rebuild_without_the_accepted_list_keeps_the_accepted_and_writes_nothing(drafts_api):  # noqa: F811
    sessions, _clock, admin = drafts_api
    issued, _accepted = _issued(admin)
    before = _counts(sessions)

    again = _rebuild(admin, issued, GENERATOR, None)

    assert again.status_code == 200, again.text
    assert again.json()["revision"] == 1 and _counts(sessions) == before


def test_key_order_timestamps_and_form_snapshot_alone_are_no_change():
    document = {
        "schema_version": 7, "source": {"templates": {"t1": "aaa"}},
        "operations": [{"code": "CUT", "side": "", "operation_fingerprint": "f1", "edited": {"at": "01.12.2026 10:00", "by": "А"},
                        "card_source": "template", "title": "Резка"}],
        "warnings": ["W"], "build_config": {"partQty": 10, "otkControl": {"mode": "all"}, "gen_state": {"v": 1, "S": {"a": 1}}},
        "accepted_warnings": [{"key": "W", "text": "W", "reason": "так надо", "by": "Анна", "at": "2026-12-01T10:00"}],
    }
    shuffled = {
        "build_config": {"gen_state": {"v": 1, "S": {"a": 2}}, "otkControl": {"mode": "all"}, "partQty": 10},
        "accepted_warnings": [{"at": "2026-12-10T09:00", "by": "Борис", "reason": "так надо", "text": "W", "key": " W "}],
        "warnings": ["W"],
        "operations": [{"title": "Резка", "side": "", "code": "CUT", "operation_fingerprint": "f2", "card_changed_at": "x"}],
        "source": {"templates": {"t1": "bbb"}}, "schema_version": 8,
    }
    assert comparable_document(document) == comparable_document(shuffled)
    assert issued_document_changes(document, shuffled) == []


def test_another_otk_control_issues_a_revision_that_names_it(drafts_api):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    issued, accepted = _issued(admin)
    sample = {**deepcopy(GENERATOR), "otkControl": {"mode": "sample", "every": 50}}

    preview = admin.post(f"/api/techcards/projects/{issued['id']}/build/preview", headers=_csrf(admin), json={
        "version": issued["version"], "config": sample, "accepted_warnings": accepted,
    })
    assert preview.status_code == 200, preview.text
    assert {"field": "Контроль ОТК", "old": "каждое изделие", "new": "выборочно 1 из 50"}.items() <= {
        key: value for item in preview.json()["changes"] if item["field"] == "Контроль ОТК" for key, value in item.items()
    }.items()

    rebuilt = _rebuild(admin, issued, sample, accepted)

    assert rebuilt.status_code == 200, rebuilt.text
    assert rebuilt.json()["revision"] == 2
    assert rebuilt.json()["document"]["build_config"]["otkControl"] == {"mode": "sample", "every": 50}
    latest = _latest(admin, issued)
    assert latest["revision"] == 2 and latest["reason"].startswith("Пересборка в генераторе: ")
    assert "Контроль ОТК" in latest["reason"]
    assert "Контроль ОТК" in [item["field"] for item in latest["diff"]["changes"]]


def test_another_pinout_issues_a_revision_that_names_it(drafts_api):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    issued, accepted = _issued(admin, {**deepcopy(GENERATOR), "connections": LINKS})

    rebuilt = _rebuild(admin, issued, {**deepcopy(GENERATOR), "connections": SWAPPED}, accepted)

    assert rebuilt.status_code == 200, rebuilt.text
    assert rebuilt.json()["revision"] == 2
    fields = [item["field"] for item in _latest(admin, issued)["diff"]["changes"]]
    assert PINOUT_FIELD in fields


def _hookup_links() -> list[dict]:
    """Links of a hookup-wire КБ exactly as the generator writes them (tcGenLogic connections_): wire, from, to only."""
    end = lambda key, conn, pin: {"end": key, "conn": conn, "label": "", "pin": pin}  # noqa: E731
    return [{"wire": "ПВ3", "from": end("А1", "PHR-2", pin), "to": end("В1", "XHP-2", pin)} for pin in (1, 2)]


def test_rebuilding_an_issued_hookup_wire_card_with_no_edits_is_no_change(drafts_api):  # noqa: F811
    # Ревью #1369: «Пересобрать» без правок у выданной КБ из монтажных проводов — ни изменений, ни ревизии. Связь хранит
    # строку и жилу (`wirePos`, `unit`) только у цветного кабеля в оболочке; запиши генератор их и у проводов — та же
    # сборка дала бы «Изменены параметры сборки: connections» и ревизию 2 (так было на a0485e054).
    sessions, _clock, admin = drafts_api
    config = {**deepcopy(GENERATOR), "connections": _hookup_links()}
    issued, accepted = _issued(admin, config)
    before = _counts(sessions)

    preview = admin.post(f"/api/techcards/projects/{issued['id']}/build/preview", headers=_csrf(admin), json={
        "version": issued["version"], "config": deepcopy(config), "accepted_warnings": accepted,
    })
    assert preview.status_code == 200, preview.text
    assert preview.json()["changes"] == []
    again = _rebuild(admin, issued, config, accepted)
    assert again.status_code == 200, again.text
    assert again.json()["revision"] == 1 and _counts(sessions) == before

    located = [{**link, "wirePos": 0, "unit": unit} for unit, link in enumerate(_hookup_links())]
    changed = admin.post(f"/api/techcards/projects/{issued['id']}/build/preview", headers=_csrf(admin), json={
        "version": issued["version"], "config": {**deepcopy(config), "connections": located}, "accepted_warnings": accepted,
    })
    assert changed.status_code == 200, changed.text
    assert "Изменены параметры сборки: connections" in [item["field"] for item in changed.json()["changes"]]


def test_rebuild_with_a_route_change_issues_one_revision_that_says_what_changed(drafts_api):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    issued, accepted = _issued(admin)

    rebuilt = _rebuild(admin, issued, {**deepcopy(GENERATOR), "route": CORRECTED}, accepted)

    assert rebuilt.status_code == 200, rebuilt.text
    assert rebuilt.json()["revision"] == 2
    latest = _latest(admin, issued)
    assert latest["reason"] == "Пересборка в генераторе: Схема ПФ"
    assert [item["field"] for item in latest["diff"]["changes"]] == ["Схема ПФ"]


def test_a_card_issued_without_a_form_snapshot_rebuilt_from_its_restored_form(drafts_api):  # noqa: F811
    """TC-N01: a card issued without a form snapshot (`gen_state`) is rebuilt from the config of the form the generator
    RESTORED from it (`frontend/src/__fixtures__/tcN01RestoreRelease.json`, kept current by genConfigRestore.test.ts, which
    also checks that the server's equipment and linear timing in the stored operations restore the same form): no change, no revision;
    one edited length is one named change, and the revision it issues keeps the snapshot, so the next rebuild takes the
    normal path."""
    sessions, _clock, admin = drafts_api
    head = {key: GENERATOR[key] for key in ("projectNo", "assemblyIndex")}
    issued_config, restored = ({**deepcopy(RESTORE_FIXTURE[key]), **head} for key in ("issued", "restored"))
    assert "gen_state" not in issued_config and restored["gen_state"]["v"] == 1
    issued, accepted = _issued(admin, issued_config)
    assert "gen_state" not in admin.get(f"/api/techcards/projects/{issued['id']}").json()["document"]["build_config"]

    same = admin.post(f"/api/techcards/projects/{issued['id']}/build/preview", headers=_csrf(admin), json={
        "version": issued["version"], "config": restored, "accepted_warnings": accepted,
    })
    assert same.status_code == 200, same.text
    assert same.json()["changes"] == []
    before = _counts(sessions)
    assert _rebuild(admin, issued, restored, accepted).json()["revision"] == 1
    assert _counts(sessions) == before

    longer = deepcopy(restored)
    longer["wires"][0]["length"] = longer["wires"][0]["length"] + 100
    for op in longer["ops"]:
        for wire in op.get("wires", []):
            wire["length"] = longer["wires"][0]["length"]
    rebuilt = _rebuild(admin, issued, longer, accepted)
    assert rebuilt.status_code == 200, rebuilt.text
    assert rebuilt.json()["revision"] == 2
    assert _latest(admin, issued)["diff"]["changes"]
    assert admin.get(f"/api/techcards/projects/{issued['id']}").json()["document"]["build_config"]["gen_state"]["v"] == 1


def test_a_difference_without_a_name_of_its_own_is_still_named():
    old = {"operations": [], "build_config": {"partQty": 10, "fancy": 1}, "extra": 1}
    new = {"operations": [], "build_config": {"partQty": 10, "fancy": 2}, "extra": 2}
    fields = [item["field"] for item in issued_document_changes(old, new)]
    assert fields == ["Изменены параметры сборки: fancy", "Изменены параметры сборки: extra"]


def test_generator_rules_version_is_named_and_absent_on_both_sides_is_no_change():
    """PR 1462: `build_config.genRules` — версия правил генератора. У старой карты её нет ни до, ни после пересборки — изменений
    нет; перевод карты на новые правила назван по-русски."""
    old = {"operations": [], "build_config": {"partQty": 10}}
    assert issued_document_changes(old, {"operations": [], "build_config": {"partQty": 10}}) == []
    fields = [item["field"] for item in issued_document_changes(old, {"operations": [], "build_config": {"partQty": 10, "genRules": 2}})]
    assert fields == ["Изменены параметры сборки: правила генератора"]


# ── accepted warnings ──

def test_accepted_warnings_are_stored_with_the_servers_who_and_when(drafts_api):  # noqa: F811
    _sessions, clock, admin = drafts_api
    card = _card(admin)
    accepted = _accept_all(admin, card, GENERATOR)
    accepted.append({"key": "Распиновка не проверена: А1", "text": "Распиновка не проверена. А1", "reason": "прямая"})
    forged = [{**item, "by": "Кто-то", "at": "2000-01-01T00:00"} for item in accepted]

    built = _build(admin, card, GENERATOR, forged)

    stored = built["document"]["accepted_warnings"]
    assert {item["key"] for item in stored} == {item["key"] for item in accepted}
    assert {item["by"] for item in stored} == {"Admin"}
    assert {item["at"] for item in stored} == {clock().isoformat(timespec="minutes")}
    assert next(item for item in stored if item["key"].startswith("Распиновка"))["reason"] == "прямая"
    assert open_warnings(built["document"]) == []


def test_issue_with_a_warning_neither_fixed_nor_accepted_is_refused(drafts_api):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    card = _card(admin)
    built = _build(admin, card, GENERATOR, [])
    assert built["document"]["warnings"]

    refused = admin.post(f"/api/techcards/projects/{card['id']}/issue", headers=_csrf(admin), json={"version": built["version"]})

    assert refused.status_code == 422
    assert refused.json()["detail"].startswith("ЭТК не выпущена: предупреждения сборки не исправлены и не приняты")
    assert admin.get(f"/api/techcards/projects/{card['id']}").json()["status"] != "Выдана"


def test_first_issue_journal_shows_what_was_accepted(drafts_api):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    issued, accepted = _issued(admin)

    first = _latest(admin, issued)

    assert first["revision"] == 1
    shown = first["diff"]["accepted"]
    assert [item["key"] for item in shown] == [item["key"] for item in accepted]
    assert all(item["reason"] == "Проверено технологом" and item["by"] == "Admin" and item["at"] for item in shown)


def test_a_revision_with_an_open_server_warning_is_refused(drafts_api):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    issued, accepted = _issued(admin)

    refused = _rebuild(admin, issued, {**deepcopy(GENERATOR), "route": CORRECTED}, accepted[1:])

    assert refused.status_code == 422
    assert "не исправлены и не приняты" in refused.json()["detail"]
    assert [item["revision"] for item in _revisions(admin, issued)] == [1]


def test_accepting_a_warning_alone_is_a_change_of_an_issued_card(drafts_api):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    issued, accepted = _issued(admin)
    extra = {"key": "Нет схемы ПФ", "text": "Нет схемы ПФ. Собранная ЭТК без схемы полуфабрикатов", "reason": "одна операция"}

    preview = admin.post(f"/api/techcards/projects/{issued['id']}/build/preview", headers=_csrf(admin), json={
        "version": issued["version"], "config": deepcopy(GENERATOR), "accepted_warnings": [*accepted, extra],
    })
    assert preview.status_code == 200, preview.text
    assert preview.json()["changes"] == [{"operation_key": "", "label": "Принято как есть", "field": extra["text"],
                                          "old": "", "new": "одна операция"}]

    rebuilt = _rebuild(admin, issued, GENERATOR, [*accepted, extra])

    assert rebuilt.status_code == 200, rebuilt.text
    assert rebuilt.json()["revision"] == 2
    latest = _latest(admin, issued)
    assert latest["reason"] == f"Пересборка в генераторе: Принято как есть: {extra['text']}"
    assert [item["key"] for item in latest["diff"]["accepted"]] == ["Нет схемы ПФ"]


# ── an acceptance is valid only while its warning exists (review 2) ──

WARNED = "Операция 2 (PRS_TERMINAL_auto): нет нормы терминала 39000038 для провода 16AWG"


def _switchable_warning(monkeypatch) -> list[bool]:
    """The build gives WARNED while the returned flag is on (the terminal norm is missing)."""
    from app.modules.techcards import application

    present = [True]
    real = application.build_etk

    def build(*args, **kwargs):
        built = real(*args, **kwargs)
        return {**built, "warnings": [*built.get("warnings", []), WARNED]} if present[0] else built

    monkeypatch.setattr(application, "build_etk", build)
    return present


def test_a_stale_acceptance_does_not_cover_the_warning_when_it_comes_back(drafts_api, monkeypatch):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    present = _switchable_warning(monkeypatch)
    card = _card(admin)
    accepted = _accept_all(admin, card, GENERATOR)
    built = _build(admin, card, GENERATOR, accepted)
    assert {item["key"]: item["origin"] for item in built["document"]["accepted_warnings"]}[WARNED] == "server"

    present[0] = False  # the norm is added: the warning is gone; an old screen still sends its acceptance
    fixed = _build(admin, built, GENERATOR, accepted)
    assert WARNED not in {item["key"] for item in fixed["document"]["accepted_warnings"]}

    present[0] = True  # the norm is removed again: the warning is open, the old reason does not cover it
    again = _build(admin, fixed, GENERATOR, None)
    assert open_warnings(again["document"]) == [WARNED]
    refused = admin.post(f"/api/techcards/projects/{card['id']}/issue", headers=_csrf(admin), json={"version": again["version"]})
    assert refused.status_code == 422 and WARNED in refused.json()["detail"]


def test_a_screen_only_acceptance_lives_while_the_screen_sends_it(drafts_api):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    card = _card(admin)
    accepted = _accept_all(admin, card, GENERATOR)
    pinout = {"key": "Распиновка не проверена: А1", "text": "Распиновка не проверена. А1", "reason": "прямая"}
    built = _build(admin, card, GENERATOR, [*accepted, pinout])
    assert {item["key"]: item["origin"] for item in built["document"]["accepted_warnings"]}[pinout["key"]] == "screen"

    kept = _build(admin, built, GENERATOR, None)  # an automatic path sends nothing: kept as it was
    assert pinout["key"] in {item["key"] for item in kept["document"]["accepted_warnings"]}

    gone = _build(admin, kept, GENERATOR, accepted)  # the screen no longer shows it
    assert pinout["key"] not in {item["key"] for item in gone["document"]["accepted_warnings"]}


# ── «Выпустить ЭТК» on the ETK sheet with the warnings accepted in its window ──

def test_issue_with_accepted_warnings_stamps_them_and_keeps_the_earlier_ones(drafts_api):  # noqa: F811
    _sessions, clock, admin = drafts_api
    card = _card(admin)
    warnings = _accept_all(admin, card, GENERATOR)
    assert len(warnings) >= 1
    built = _build(admin, card, GENERATOR, warnings[:-1])  # one left open
    last = warnings[-1]["key"]
    assert open_warnings(built["document"]) == [last]

    issued = admin.post(f"/api/techcards/projects/{card['id']}/issue", headers=_csrf(admin), json={
        "version": built["version"],
        "accepted_warnings": [{"key": last, "text": last, "reason": "проверено по чертежу", "by": "Кто-то", "at": "2000-01-01"}],
    })

    assert issued.status_code == 200, issued.text
    document = issued.json()["document"]
    assert issued.json()["status"] == "Выдана" and open_warnings(document) == []
    stored = {item["key"]: item for item in document["accepted_warnings"]}
    assert stored[last]["reason"] == "проверено по чертежу" and stored[last]["by"] == "Admin"
    assert stored[last]["at"] == clock().isoformat(timespec="minutes")
    assert len(stored) == len(warnings)
    assert {item["key"] for item in _latest(admin, issued.json())["diff"]["accepted"]} == set(stored)


# ── PUT …/etk cannot erase the server's warnings ──

def _put(admin, card: dict, document: dict):
    return admin.put(f"/api/techcards/projects/{card['id']}/etk", headers=_csrf(admin),
                     json={"version": card["version"], "document": document})


def test_put_of_a_generator_card_keeps_the_servers_warnings(drafts_api):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    card = _card(admin)
    built = _build(admin, card, GENERATOR, [])
    server = built["document"]["warnings"]
    assert server

    put = _put(admin, built, {**deepcopy(built["document"]), "warnings": []})

    assert put.status_code == 200, put.text
    assert put.json()["document"]["warnings"] == server
    refused = admin.post(f"/api/techcards/projects/{card['id']}/issue", headers=_csrf(admin), json={"version": put.json()["version"]})
    assert refused.status_code == 422


def test_put_revision_of_an_issued_card_follows_the_issue_rule(drafts_api):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    issued, _accepted = _issued(admin)
    document = deepcopy(issued["document"])

    kept = _put(admin, issued, {key: value for key, value in document.items() if key != "accepted_warnings"})
    assert kept.status_code == 200, kept.text  # no list sent: the card keeps what it accepted
    assert open_warnings(kept.json()["document"]) == []

    refused = _put(admin, kept.json(), {**document, "warnings": [], "accepted_warnings": []})

    assert refused.status_code == 422 and "не исправлены и не приняты" in refused.json()["detail"]
    assert [item["revision"] for item in _revisions(admin, issued)] == [1, 2]


def test_put_of_a_hand_built_card_sends_its_own_warnings(drafts_api):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    card = _card(admin)
    built = _build(admin, card, GENERATOR, None)
    hand = admin.put(f"/api/techcards/projects/{card['id']}/etk", headers=_csrf(admin), json={
        "version": built["version"], "document": {**deepcopy(built["document"]), "warnings": ["Проверить вручную"]},
    })
    assert hand.status_code == 200
    # A card with inputs keeps the server's — a fresh card without inputs takes the document's own warnings.
    fresh = _card(admin, "КБ2")
    own = _put(admin, fresh, {**deepcopy(built["document"]), "warnings": ["Проверить вручную"]})
    assert own.status_code == 200, own.text
    assert own.json()["document"]["warnings"] == ["Проверить вручную"]
    assert admin.post(f"/api/techcards/projects/{fresh['id']}/issue", headers=_csrf(admin),
                      json={"version": own.json()["version"]}).status_code == 422
    cleared = _put(admin, own.json(), {**deepcopy(built["document"]), "warnings": []})
    assert cleared.json()["document"]["warnings"] == []


# ── the machine of an operation is part of the document ──

def test_another_machine_of_an_operation_is_a_named_change():
    def doc(model: str) -> dict:
        return {"operations": [{"code": "CUT", "side": "", "title": "Резка", "card": {"tooling": [
            {"section": "Оборудование", "name": "Автомат резки", "inventory_number": "", "equipment_model_id": model}]}}]}

    changes = issued_document_changes(doc("m-1"), doc("m-2"))

    assert [(item["field"], item["old"], item["new"]) for item in changes] == [
        ("Станок операции 1", "Автомат резки (m-1)", "Автомат резки (m-2)")]
    assert issued_document_changes(doc("m-1"), doc("m-1")) == []


# ── who may write a revision ──

def _generator_only() -> Principal:
    return Principal(
        actor=Actor(id=UUID("30000000-0000-0000-0000-0000000000a1"), name="Технолог", department="Производство"),
        email="gen@example.test", roles=frozenset({"operator"}), permissions={"tcgen": "edit"},
    )


def test_a_generator_only_person_saves_a_draft_but_not_a_revision_of_an_issued_card(drafts_api):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    draft_card = _card(admin, "КБ2")
    issued, accepted = _issued(admin)
    app.dependency_overrides[authenticated_principal] = _generator_only
    try:
        draft = _rebuild(admin, draft_card, GENERATOR, [])
        revision = _rebuild(admin, issued, {**deepcopy(GENERATOR), "route": CORRECTED}, accepted)
    finally:
        app.dependency_overrides.pop(authenticated_principal, None)

    assert draft.status_code == 200, draft.text
    assert revision.status_code == 403
    assert "правом выпуска ЭТК" in revision.json()["detail"]
    assert [item["revision"] for item in _revisions(admin, issued)] == [1]


def test_a_save_over_an_older_draft_is_refused_with_its_time(drafts_api):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    card = _card(admin)
    _build_accepted(admin, card, GENERATOR)  # the first technologist saved the draft

    second = _rebuild(admin, card, GENERATOR, None)

    assert second.status_code in (409, 422), second.text
    detail = second.json()["detail"]
    assert "изменилась после того, как вы открыли форму: сейчас черновик от " in detail
    assert "Ваши правки не сохранены" in detail


# ── a warning no reason covers: braids to contacts without a method (G4, coordinator 17.12) ──

BRAIDS = ("Операция 7 (SDR_DB): способ присоединения оплёток экранов к контактам 1, 20, 21 не задан — выберите его по "
          "чертежу; ЭТК не выпускается, пока способ не задан (принятием не снимается)")


def test_open_warnings_keep_a_not_acceptable_warning_whatever_the_reason():
    document = {"warnings": [BRAIDS, "W"], "accepted_warnings": [
        {"key": BRAIDS, "text": BRAIDS, "reason": "так надо", "by": "Анна", "at": "2026-12-17T10:00"},
        {"key": "W", "text": "W", "reason": "так надо", "by": "Анна", "at": "2026-12-17T10:00"}]}
    assert open_warnings(document) == [BRAIDS]


def test_issue_with_braids_without_a_method_is_refused_even_accepted(drafts_api, monkeypatch):  # noqa: F811
    from app.modules.techcards import application

    real = application.build_etk
    monkeypatch.setattr(application, "build_etk", lambda *args, **kwargs: (
        lambda built: {**built, "warnings": [*built.get("warnings", []), BRAIDS]})(real(*args, **kwargs)))
    _sessions, _clock, admin = drafts_api
    card = _card(admin)
    accepted = _accept_all(admin, card, GENERATOR)
    assert BRAIDS in [item["key"] for item in accepted]
    built = _build(admin, card, GENERATOR, accepted)

    refused = admin.post(f"/api/techcards/projects/{card['id']}/issue", headers=_csrf(admin), json={"version": built["version"]})

    assert refused.status_code == 422
    assert "способ присоединения оплёток" in refused.json()["detail"]
    assert admin.get(f"/api/techcards/projects/{card['id']}").json()["status"] != "Выдана"


@pytest.mark.parametrize("left", ["живая с тем же именем", "ни одной"])
def test_the_preview_says_that_a_tube_of_the_issued_card_is_in_the_archive_and_what_is_taken_instead(drafts_api, left):  # noqa: F811
    """REF-W15: «Выпустить ревизию N» is a new build — an archived tube goes out of it, but never in silence: the list before the
    confirmation, and the journal after it, name the tube and what the card takes."""
    sessions, _clock, admin = drafts_api
    tube = "ТТК 12/4 чёрная" if left == "ни одной" else "ТУТ 4/2 проверка"
    app.state.references_uow_factory = lambda: SqlAlchemyReferencesUnitOfWork(sessions)
    try:
        ids = []
        with app.state.references_uow_factory() as uow:
            for low, article in (("115", "Т-1"), ("120", "Т-2")):
                record = TechOperationRecord(
                    id=uuid4(), tab=TechOperationTab.HEAT_SHRINK, display_text=tube, normalized_search=tube.casefold(), source_sheet="БД.МАТ",
                    sort_key=low, fields={"Наименование": tube, "Группа": "ТТК", "Производитель": "КВТ", "Серия": "ТТК(3:1)", "Артикул": article,
                                          "Цвет": "черный", "Клеевой слой": "да", "Размер до, мм": "12", "Размер после, мм": "4",
                                          LOWER: low, UPPER: "140", KIND: "оптимальная", DOCUMENT: "Паспорт"})
                ids.append(record.id)
                if left != "ни одной" or low == "115":
                    uow.tech_operations.save(record)
            uow.commit()
        # the second card names no record: the shop's default series finds the tube
        name = tube if left != "ни одной" else "ТТК 12/4мм, черная"
        heat = {"type": "heatTut", "opKey": "heatHs", "opNum": "HEAT_TYT", "label": "Усадка", "shrinkMaterials": [{"art": "", "name": name}], "tutCount": 1}
        config = {**deepcopy(GENERATOR), "ops": [*deepcopy(GENERATOR["ops"]), heat]}
        issued, accepted = _issued(admin, config)

        def preview() -> list[dict]:
            answer = admin.post(f"/api/techcards/projects/{issued['id']}/build/preview", headers=_csrf(admin), json={
                "version": issued["version"], "config": deepcopy(config), "accepted_warnings": accepted})
            assert answer.status_code == 200, answer.text
            return [item for item in answer.json()["changes"] if item["field"] == "Трубка в архиве"]

        assert preview() == []
        set_record_archived(RecordArchiveCommand(record_id=ids[0], reason="дубль", actor=Actor(uuid4(), "Т", ""), now=NOW, archive=True),
                            app.state.references_uow_factory())
        [line] = preview()
        gone = f"трубка «{tube}» (КВТ, арт. Т-1) в архиве — "
        assert line["new"].startswith(gone + ("другой подходящей в базе нет; температура усадки: не задано — проверить" if left == "ни одной"
                                              else f"взята «{tube}» (КВТ, арт. Т-2); температура усадки: 120…140 °C"))
        again = _rebuild(admin, issued, config, accepted)
        assert again.status_code == 200, again.text
        assert again.json()["revision"] == 2
        assert line["new"] in {item["new"] for item in _latest(admin, issued)["diff"]["changes"]}
        issued = again.json()
        assert preview() == []  # said once: the revision is built without it
    finally:
        del app.state.references_uow_factory
