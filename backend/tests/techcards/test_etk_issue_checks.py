"""Issuing an ETK demands every decision of the generator's «Проверка» (walkthrough 21.12.2026, L07): the generator
screen's own checks — a wire outside its contact's range, an operation the form leaves out for want of a card — come
with the config (`formWarnings`) and are written into `document.warnings`, so «Выпустить ЭТК» of the sheet and `/issue`
ask for them; an operation without a card is never accepted «как есть». A config without the key builds exactly as
before (every card built until now), and the automatic rebuild reproduces the list from the stored input."""

from __future__ import annotations

from copy import deepcopy
import json

from app.modules.techcards import etk_builder
from app.modules.techcards.etk_builder import FORM_WARNINGS_KEY, NOT_ACCEPTABLE, build_etk
from app.modules.techcards.etk_derive import open_warnings
from tests.techcards.test_assembly_drafts_api import _card, _csrf, drafts_api  # noqa: F401
from tests.techcards.test_build_preview import _accept_all, _build
from tests.techcards.test_scheme_corrections import GENERATOR
from tests.workflows.test_etk_refresh import CARDS, CONFIG

WIRE = "• «Провод НВ4 0,5 мм²» (0.5 мм²) вне диапазона терминала A «Клемма JST SXH-001T-P0.6» (0.08–0.35 мм²)"
NO_CARD = f"Операция без карточки: «Пайка разъёма А1 — XHP-4» не войдёт в ЭТК — заведите карточку операции ({NOT_ACCEPTABLE})"


def _with_form(config: dict, *warnings: str) -> dict:
    return {**deepcopy(config), FORM_WARNINGS_KEY: list(warnings)}


def _issue(admin, card: dict, accepted: list[dict] | None = None):
    return admin.post(f"/api/techcards/projects/{card['id']}/issue", headers=_csrf(admin), json={
        "version": card["version"], **({"accepted_warnings": accepted} if accepted is not None else {})})


# ── the builder ──

def test_a_config_without_form_warnings_builds_exactly_as_before():
    """Every stored input (131 issued cards) has no such key: the builder's output is the old one, byte for byte."""
    assert FORM_WARNINGS_KEY not in CONFIG
    built = build_etk(deepcopy(CONFIG), CARDS)
    before = etk_builder._build_etk(deepcopy(CONFIG), CARDS)  # main's builder body, unchanged under its new name
    assert json.dumps(built, ensure_ascii=False, sort_keys=False, default=str) == \
        json.dumps(before, ensure_ascii=False, sort_keys=False, default=str)
    assert FORM_WARNINGS_KEY not in built["build_config"]


def test_an_empty_form_list_adds_nothing_to_the_document():
    assert build_etk(_with_form(CONFIG), CARDS) == build_etk(deepcopy(CONFIG), CARDS)


def test_form_warnings_follow_the_builders_own_and_stay_out_of_the_build_config():
    plain = build_etk(deepcopy(CONFIG), CARDS)
    built = build_etk(_with_form(CONFIG, WIRE, NO_CARD, WIRE, "", 7), CARDS)  # repeats, blanks and non-texts dropped

    assert built["warnings"] == [*plain["warnings"], WIRE, NO_CARD]
    assert FORM_WARNINGS_KEY not in built["build_config"]
    assert {key: value for key, value in built.items() if key != "warnings"} == \
        {key: value for key, value in plain.items() if key != "warnings"}


# ── the sheet and /issue demand the same decisions ──

def test_a_draft_carries_the_form_warnings_and_issue_refuses_them_until_accepted(drafts_api):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    card = _card(admin)
    server = _accept_all(admin, card, GENERATOR)  # the builder's own, accepted in the generator
    draft = _build(admin, card, _with_form(GENERATOR, WIRE), server)

    assert WIRE in draft["document"]["warnings"]
    assert open_warnings(draft["document"]) == [WIRE]
    stored = admin.get(f"/api/techcards/projects/{card['id']}").json()
    assert FORM_WARNINGS_KEY not in stored["document"]["build_config"]

    refused = _issue(admin, draft)
    assert refused.status_code == 422
    detail = refused.json()["detail"]
    assert detail.startswith("ЭТК не выпущена: предупреждения сборки не исправлены и не приняты")
    assert "«Провод НВ4 0,5 мм²»" in detail and "• " not in detail  # the form's list marker is not shown

    issued = _issue(admin, draft, [{"key": WIRE, "text": "Провод не подходит к контакту", "reason": "по КД заказчика"}])
    assert issued.status_code == 200, issued.text
    document = issued.json()["document"]
    assert issued.json()["status"] == "Выдана" and open_warnings(document) == []
    assert {item["key"]: item["origin"] for item in document["accepted_warnings"]}[WIRE] == "server"


def test_an_operation_without_a_card_is_never_issued_even_accepted(drafts_api):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    card = _card(admin)
    accepted = [*_accept_all(admin, card, GENERATOR), {"key": NO_CARD, "text": NO_CARD, "reason": "так надо"}]
    draft = _build(admin, card, _with_form(GENERATOR, NO_CARD), accepted)  # a draft is saved

    assert open_warnings(draft["document"]) == [NO_CARD]
    refused = _issue(admin, draft, [{"key": NO_CARD, "text": NO_CARD, "reason": "так надо"}])

    assert refused.status_code == 422
    assert refused.json()["detail"] == ("ЭТК не выпущена: Операция без карточки: «Пайка разъёма А1 — XHP-4» не войдёт в ЭТК — "
                                        "заведите карточку операции. Принять как есть нельзя — исправьте в генераторе и "
                                        "сохраните ЭТК заново.")
    assert admin.get(f"/api/techcards/projects/{card['id']}").json()["status"] != "Выдана"


def test_a_revision_of_an_issued_card_that_drops_an_operation_is_refused(drafts_api):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    card = _card(admin)
    accepted = _accept_all(admin, card, GENERATOR)
    issued = _issue(admin, _build(admin, card, GENERATOR, accepted))
    assert issued.status_code == 200, issued.text

    revision = admin.post(f"/api/techcards/projects/{card['id']}/build", headers=_csrf(admin), json={
        "version": issued.json()["version"], "config": _with_form(GENERATOR, NO_CARD),
        "accepted_warnings": [*accepted, {"key": NO_CARD, "text": NO_CARD, "reason": "так надо"}]})

    assert revision.status_code == 422 and "Принять как есть нельзя" in revision.json()["detail"]
    revisions = admin.get(f"/api/techcards/projects/{card['id']}/revisions").json()["items"]
    assert [item["revision"] for item in revisions] == [1]


def test_the_preview_shows_the_form_warnings_as_the_build_will_store_them(drafts_api):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    card = _card(admin)
    preview = admin.post(f"/api/techcards/projects/{card['id']}/build/preview", headers=_csrf(admin), json={
        "version": card["version"], "config": _with_form(GENERATOR, WIRE)})
    assert preview.status_code == 200, preview.text
    assert WIRE in preview.json()["document"]["warnings"]
