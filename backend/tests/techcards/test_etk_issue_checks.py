"""Issuing an ETK demands every decision of the generator's «Проверка» (walkthrough 21.12.2026, L07): the generator
screen's own checks — a wire outside its contact's range, an operation the form leaves out for want of a card — come
with the config (`formWarnings`) and are written into `document.warnings`, so «Выпустить ЭТК» of the sheet and `/issue`
ask for them; an operation without a card is never accepted «как есть». A config without the key builds exactly as
before (every card built until now), and the automatic rebuild reproduces the list from the stored input."""

from __future__ import annotations

from copy import deepcopy
import json

from app.modules.techcards import etk_builder
from app.modules.techcards.etk_builder import FORM_WARNINGS_KEY, NOT_ACCEPTABLE, WORDING_KEY, build_etk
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


# ── the server's own «нет карточки» (review of #1544): never accepted for a card of the new wording edition ──

def _add_template(code: str) -> None:
    from datetime import datetime

    from app.main import app
    from app.modules.techcards.operation_cards import parse_operation_template
    from tests.techcards.test_operation_card_api import _template

    raw = _template(f"tpl-{code.lower()}", code)
    with app.state.techcards_uow_factory() as uow:
        uow.operation_cards.save_sheet(
            parse_operation_template(source_id=raw["id"], title=raw["title"], category=raw["category"], rows=raw["rows"]),
            description="L07", saved_at=datetime(2026, 12, 21, 12, 0), saved_by="Admin")
        uow.commit()


def test_a_new_edition_card_with_an_operation_without_its_card_is_not_issued_whatever_the_browser_sends(drafts_api):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    card = _card(admin)
    # The generator names each operation's template; three of them are not in the library yet. No `formWarnings`: an API call
    # or a stale tab.
    config = {**deepcopy(GENERATOR), WORDING_KEY: 1}
    for op in config["ops"]:
        op["templateId"] = "cut-wire" if op["opNum"] == "CUT_WIRE" else f"tpl-{op['opNum'].lower()}"
    accepted = _accept_all(admin, card, config)
    missing = [item["key"] for item in accepted if "нет карточки" in item["key"]]
    assert missing and all(NOT_ACCEPTABLE in key for key in missing)
    draft = _build(admin, card, config, accepted)

    refused = _issue(admin, draft, accepted)

    assert refused.status_code == 422, refused.text
    assert "нет карточки" in refused.json()["detail"] and "Принять как есть нельзя" in refused.json()["detail"]

    # The cards appear in the library: the next build no longer has the warning and the ETK is issued.
    for code in ("CUT_TUT", "INS_TUT", "PRS_TERM"):
        _add_template(code)
    fresh = admin.get(f"/api/techcards/projects/{card['id']}").json()
    rebuilt = _build(admin, fresh, config, _accept_all(admin, fresh, config))
    assert not any("нет карточки" in text for text in rebuilt["document"]["warnings"])
    assert _issue(admin, rebuilt).status_code == 200


def test_a_card_built_before_keeps_its_card_warning_acceptable(drafts_api):  # noqa: F811
    _sessions, _clock, admin = drafts_api
    card = _card(admin)
    accepted = _accept_all(admin, card, GENERATOR)
    missing = [item["key"] for item in accepted if "нет карточки" in item["key"]]
    assert missing and not any(NOT_ACCEPTABLE in key for key in missing)
    assert _issue(admin, _build(admin, card, GENERATOR, accepted)).status_code == 200


def test_a_screen_warning_with_its_list_marker_is_closed_by_the_key_the_screen_sends(drafts_api):  # noqa: F811
    """The stored text keeps the form's «• »; the screen's key (`checkId`) and the server (`normalized_key`) both take it as
    written, only the refusal text drops the marker."""
    _sessions, _clock, admin = drafts_api
    card = _card(admin)
    draft = _build(admin, card, _with_form(GENERATOR, WIRE), _accept_all(admin, card, GENERATOR))
    assert WIRE.startswith("• ") and WIRE in draft["document"]["warnings"]
    bare = _issue(admin, draft, [{"key": WIRE.removeprefix("• "), "text": "без маркера", "reason": "по КД"}])
    assert bare.status_code == 422 and "«Провод НВ4" in bare.json()["detail"]  # another key: still open
    fresh = admin.get(f"/api/techcards/projects/{card['id']}").json()
    assert _issue(admin, fresh, [{"key": WIRE, "text": "с маркером", "reason": "по КД"}]).status_code == 200
