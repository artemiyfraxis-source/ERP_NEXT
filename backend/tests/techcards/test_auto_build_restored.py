"""Three fields of the auto-build command that only the rebuild of issued cards fills (app/workflows/techcards_rebuild.py): the
change list of its revision, the acceptances («Принято как есть») a rollback brings back as they were — why, who and when — and
its last check before the card is saved. Without them a batch build is what it was; no request can send them."""

from __future__ import annotations

from copy import deepcopy
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest

from app.main import app
from app.modules.techcards.application import AutoBuildProjectTechcardCommand, auto_build_project_techcard, preview_project_techcard_changes
from app.modules.techcards.etk_derive import open_warnings
from app.modules.techcards.project_cards import ProjectTechcard, TechcardRevision, TechcardValidationError
from app.shared.identity import Actor
from tests.techcards.test_assembly_drafts_api import NOW, _csrf, drafts_api  # noqa: F401
from tests.techcards.test_generator_release import _issued, _latest, _rebuild
from tests.techcards.test_scheme_corrections import CORRECTED, GENERATOR

COMMAND = Actor(id=uuid4(), name="пересборка выданных ЭТК", department="")
LATER = NOW + timedelta(days=3)
CHANGES = ({"operation_key": "", "label": "Схема ПФ", "field": "Схема ПФ", "old": "было", "new": "стало"},)


def _card(card_id: str) -> tuple[ProjectTechcard, TechcardRevision]:
    with app.state.techcards_uow_factory() as uow:
        return uow.techcards.get(UUID(card_id)), max(uow.techcards.revisions(UUID(card_id)), key=lambda item: item.revision)


def _command(card_id: str, **fields: Any) -> AutoBuildProjectTechcardCommand:
    config = {**deepcopy(GENERATOR), "route": CORRECTED}
    return AutoBuildProjectTechcardCommand(card_id=UUID(card_id), expected_version=_card(card_id)[0].version, actor=COMMAND, now=LATER,
                                           **{"config": config, "inputs": config, "reason": "правила", **fields})


def _run(card_id: str, **fields: Any) -> tuple[ProjectTechcard, TechcardRevision]:
    auto_build_project_techcard(_command(card_id, **fields), app.state.techcards_uow_factory())
    return _card(card_id)


def test_a_batch_build_without_the_fields_is_what_it_was(drafts_api):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    issued, _accepted = _issued(admin)
    card, revision = _run(issued["id"])
    assert (card.revision, revision.reason, revision.diff, revision.actor_name) == (2, "правила", None, COMMAND.name)
    assert card.document["accepted_warnings"] == issued["document"]["accepted_warnings"]


def test_the_change_list_lands_in_the_revision_and_the_reason_stays_the_commands(drafts_api):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    issued, _accepted = _issued(admin)
    # open warnings do not stop it: the caller checked the card itself, that is why it does not use `only_if_changed`
    card, revision = _run(issued["id"], changes=CHANGES, accepted_warnings=())
    assert card.revision == 2 and open_warnings(card.document)
    assert revision.reason == "правила" and revision.diff == {"changes": [dict(CHANGES[0])], "reason": "правила"}


def test_only_if_changed_keeps_its_own_list_and_its_refusal(drafts_api):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    issued, _accepted = _issued(admin)
    with pytest.raises(TechcardValidationError, match="не исправлены и не приняты"):
        _run(issued["id"], changes=CHANGES, accepted_warnings=(), only_if_changed=True)
    _card_, revision = _run(issued["id"], changes=CHANGES, only_if_changed=True)
    assert revision.revision == 2 and revision.reason.startswith("правила: ") and "было" not in str(revision.diff)


def test_an_acceptance_comes_back_with_its_author_and_date(drafts_api):  # noqa: F811
    _sessions, clock, admin = drafts_api
    issued, _accepted = _issued(admin)
    was = issued["document"]["accepted_warnings"]
    assert was and {(item["by"], item["at"], item["origin"]) for item in was} == {("Admin", clock().isoformat(timespec="minutes"), "server")}
    lost, _revision = _run(issued["id"], accepted_warnings=())
    assert "accepted_warnings" not in lost.document and len(open_warnings(lost.document)) == len(was)

    shown = preview_project_techcard_changes(_command(issued["id"], restored_warnings=tuple(was)), app.state.techcards_uow_factory())[0]
    card, revision = _run(issued["id"], restored_warnings=tuple(was))

    assert card.document["accepted_warnings"] == was == shown.document["accepted_warnings"]  # not the command's name and time
    assert open_warnings(card.document) == [] and card.revision == 3
    assert (revision.actor_name, revision.diff) == (COMMAND.name, {"accepted": was})


@pytest.mark.parametrize("change", [
    {"key": "Операция 99 (НЕТ): такого предупреждения в карте нет"},  # its warning is not in the built document
    {"origin": "screen"}, {"origin": ""},  # a check of the screen, or nobody knows of what: the build cannot tell it is there
], ids=["no-warning", "screen", "no-origin"])
def test_an_acceptance_that_cannot_come_back_as_it_was_refuses_the_build(drafts_api, change):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    issued, _accepted = _issued(admin)
    was = issued["document"]["accepted_warnings"]
    _run(issued["id"], accepted_warnings=())
    broken = {**was[0], **change}
    with pytest.raises(TechcardValidationError, match="Принятое предупреждение не вернуть таким, каким было: ") as refused:
        _run(issued["id"], restored_warnings=(broken, *was[1:]))
    assert broken["key"] in str(refused.value) and _card(issued["id"])[0].revision == 2  # named, and nothing is written


def test_a_warning_accepted_again_since_is_not_overwritten(drafts_api):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    issued, _accepted = _issued(admin)
    was = issued["document"]["accepted_warnings"]
    with pytest.raises(TechcardValidationError, match="не вернуть таким, каким было"):
        _run(issued["id"], restored_warnings=({**was[0], "reason": "прежняя причина"},))
    assert _card(issued["id"])[0].document["accepted_warnings"] == was


def test_the_last_check_comes_before_the_save_and_what_it_refuses_leaves_no_trace(drafts_api):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    issued, _accepted = _issued(admin)
    before, seen = _card(issued["id"]), []

    def look(uow: Any) -> None:
        seen.append(uow.techcards.get(UUID(issued["id"])).revision)

    def refuse(uow: Any) -> None:
        look(uow)
        raise TechcardValidationError("комплект ТД на подписи")
    preview_project_techcard_changes(_command(issued["id"], before_save=refuse), app.state.techcards_uow_factory())
    assert seen == []  # a preview saves nothing: nothing to check, nothing to lock
    with pytest.raises(TechcardValidationError, match="комплект ТД на подписи"):
        _run(issued["id"], before_save=refuse)
    assert _card(issued["id"]) == before and seen == [1]
    assert _run(issued["id"], before_save=look)[0].revision == 2 and seen == [1, 1]


def test_no_request_can_send_the_fields(drafts_api):  # noqa: F811
    """The build route has no such fields and ignores what a client adds: the list and the stamps are always the server's."""
    _sessions, _clock, admin = drafts_api
    schemas = app.openapi()["components"]["schemas"]
    assert not [name for name, schema in schemas.items() if "restored_warnings" in schema.get("properties", {})]
    assert schemas["AutoBuildTechcardPayload"]["properties"].keys() == {"version", "config", "draft_id", "generator_origin", "accepted_warnings"}

    issued, accepted = _issued(admin)
    forged = {**issued["document"]["accepted_warnings"][0], "by": "Чужой", "at": "2020-01-01T00:00", "origin": "server"}
    body = {
        "version": issued["version"], "config": {**deepcopy(GENERATOR), "route": CORRECTED},
        "accepted_warnings": [{**item, "by": "Чужой", "at": "2020-01-01T00:00"} for item in accepted],
        "restored_warnings": [forged], "changes": [{"operation_key": "", "label": "Подделка", "field": "Подделка", "old": "", "new": "да"}],
    }
    for route in ("build/preview", "build"):
        answer = admin.post(f"/api/techcards/projects/{issued['id']}/{route}", headers=_csrf(admin), json=body)
        assert answer.status_code == 200, answer.text
        assert "Чужой" not in answer.text and "Подделка" not in answer.text, route
    line = _latest(admin, issued)
    assert line["revision"] == 2 and "Чужой" not in str(line) and [item["field"] for item in line["diff"]["changes"]] == ["Схема ПФ"]
    # the same body without them gives the same card: they change nothing
    assert _rebuild(admin, answer.json(), body["config"], accepted).json()["revision"] == 2
