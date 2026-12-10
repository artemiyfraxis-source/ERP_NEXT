"""Generator «Проверка → Выпуск» (RD9, 10.12.2026): the build of the generator never issues a revision of an issued ETK
that does not change it; the revision that does go out carries what changed; the preview tells the step «Проверка»
what «Выпустить ревизию N» would change; a save over an older draft is refused in words."""

from __future__ import annotations

from copy import deepcopy

from tests.techcards.test_assembly_drafts_api import _card, _csrf, drafts_api  # noqa: F401
from tests.techcards.test_build_preview import _build, _counts, _preview
from tests.techcards.test_scheme_corrections import CORRECTED, GENERATOR


def _issue(admin, card: dict) -> dict:
    issued = admin.post(f"/api/techcards/projects/{card['id']}/issue", headers=_csrf(admin), json={"version": card["version"]})
    assert issued.status_code == 200, issued.text
    return issued.json()


def _revisions(admin, card: dict) -> list[dict]:
    return admin.get(f"/api/techcards/projects/{card['id']}/revisions").json()["items"]


def test_preview_of_a_draft_has_no_changes_and_of_an_issued_card_lists_them(drafts_api):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    card = _card(admin)
    draft = _preview(admin, card, GENERATOR)
    assert draft.status_code == 200, draft.text
    assert draft.json()["changes"] is None

    issued = _issue(admin, _build(admin, card, GENERATOR))
    same = _preview(admin, issued, GENERATOR)
    assert same.status_code == 200, same.text
    assert same.json()["changes"] == []

    changed = _preview(admin, issued, {**GENERATOR, "route": CORRECTED})
    assert changed.status_code == 200, changed.text
    assert [item["field"] for item in changed.json()["changes"]] == ["Схема ПФ"]


def test_rebuild_of_an_issued_card_without_a_change_writes_nothing(drafts_api):  # noqa: F811
    sessions, _clock, admin = drafts_api
    issued = _issue(admin, _build(admin, _card(admin), GENERATOR))
    before = _counts(sessions)

    again = admin.post(f"/api/techcards/projects/{issued['id']}/build", headers=_csrf(admin), json={
        "version": issued["version"], "config": deepcopy(GENERATOR),
    })

    assert again.status_code == 200, again.text
    assert again.json()["revision"] == 1 and again.json()["version"] == issued["version"]
    assert _counts(sessions) == before
    assert [item["revision"] for item in _revisions(admin, issued)] == [1]


def test_rebuild_with_a_change_issues_one_revision_that_says_what_changed(drafts_api):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    issued = _issue(admin, _build(admin, _card(admin), GENERATOR))

    rebuilt = admin.post(f"/api/techcards/projects/{issued['id']}/build", headers=_csrf(admin), json={
        "version": issued["version"], "config": {**deepcopy(GENERATOR), "route": CORRECTED},
    })

    assert rebuilt.status_code == 200, rebuilt.text
    assert rebuilt.json()["revision"] == 2
    latest = max(_revisions(admin, issued), key=lambda item: item["revision"])
    assert latest["revision"] == 2
    assert latest["reason"] == "Пересборка в генераторе: Схема ПФ"
    assert [item["field"] for item in latest["diff"]["changes"]] == ["Схема ПФ"]


def test_a_save_over_an_older_draft_is_refused_with_its_time(drafts_api):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    card = _card(admin)
    _build(admin, card, GENERATOR)  # the first technologist saved the draft

    second = admin.post(f"/api/techcards/projects/{card['id']}/build", headers=_csrf(admin), json={
        "version": card["version"], "config": deepcopy(GENERATOR),
    })

    assert second.status_code in (409, 422), second.text
    detail = second.json()["detail"]
    assert "изменилась после того, как вы открыли форму: сейчас черновик от " in detail
    assert "Ваши правки не сохранены" in detail
