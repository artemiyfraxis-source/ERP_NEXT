"""Generator «Проверка → Выпуск» (RD9, 10.12.2026): the build of the generator never issues a revision of an issued ETK
that does not change it, and never drops a change silently — for this endpoint «changed» is the whole document without
its service marks, every difference named in Russian; the revision that goes out carries what changed and the warnings
it accepted (stamped by the server); an ETK is never issued with a server-side warning that was neither fixed nor
accepted; a revision of an issued card needs the issue right; a save over an older draft is refused in words."""

from __future__ import annotations

from copy import deepcopy
from uuid import UUID

from app.main import app
from app.modules.techcards.etk_derive import (
    PINOUT_FIELD, comparable_document, issued_document_changes, open_warnings,
)
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.identity import Actor
from tests.techcards.test_assembly_drafts_api import _card, _csrf, drafts_api  # noqa: F401
from tests.techcards.test_build_preview import _accept_all, _build, _build_accepted, _counts, _preview
from tests.techcards.test_scheme_corrections import CORRECTED, GENERATOR

LINKS = [{"wire": "W1", "from": {"end": "X1", "pin": 1}, "to": {"end": "X2", "pin": 1}}]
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


def test_rebuild_with_a_route_change_issues_one_revision_that_says_what_changed(drafts_api):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    issued, accepted = _issued(admin)

    rebuilt = _rebuild(admin, issued, {**deepcopy(GENERATOR), "route": CORRECTED}, accepted)

    assert rebuilt.status_code == 200, rebuilt.text
    assert rebuilt.json()["revision"] == 2
    latest = _latest(admin, issued)
    assert latest["reason"] == "Пересборка в генераторе: Схема ПФ"
    assert [item["field"] for item in latest["diff"]["changes"]] == ["Схема ПФ"]


def test_a_difference_without_a_name_of_its_own_is_still_named():
    old = {"operations": [], "build_config": {"partQty": 10, "fancy": 1}, "extra": 1}
    new = {"operations": [], "build_config": {"partQty": 10, "fancy": 2}, "extra": 2}
    fields = [item["field"] for item in issued_document_changes(old, new)]
    assert fields == ["Изменены параметры сборки: fancy", "Изменены параметры сборки: extra"]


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
