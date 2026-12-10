"""«Где используется» карточки операции (RD9): ЭТК с операциями шаблона, какие идут за шаблоном, и что сделает его
сохранение — по правилу `etk_live.follows_template`, тем же, что у чтения ЭТК и автоматической ревизии."""

from copy import deepcopy

from app.modules.techcards.etk_live import follows_template, live_document
from app.modules.techcards.operation_cards import takes_template
from tests.techcards.library import load_library
from tests.techcards.test_project_list import LIBRARY, _card, _document, world  # noqa: F401
from app.main import app


def _with_edited(document: dict, template_id: str) -> dict:
    """The document with every operation of the template corrected by hand («Править операцию» stamps `edited`)."""
    edited = deepcopy(document)
    for op in edited["operations"]:
        if op.get("template_id") == template_id:
            op["edited"] = {"at": "10.12.2026 10:00", "by": "Орлова"}
    return edited


def test_usage_lists_the_cards_and_says_what_a_save_reaches(world, monkeypatch):  # noqa: F811
    client, statements = world
    monkeypatch.delenv("ETK_AUTO_REVISION", raising=False)
    load_library(app.state.techcards_uow_factory, LIBRARY["templates"])
    document = _document()
    crimp = document["operations"][1]
    template_id = crimp["template_id"]
    follows = _card(client, "КБ1", document=document, issue=True)
    edited = _card(client, "КБ2", document=_with_edited(document, template_id), issue=True)
    draft = _card(client, "КБ3", document=document)
    _card(client, "КБ4")  # no ETK yet: not listed

    statements.clear()
    response = client.get(f"/api/techcards/templates/{template_id}/usage")

    assert response.status_code == 200, response.text
    usage = response.json()
    assert usage["template"]["id"] == template_id
    assert [card["item_index"] for card in usage["cards"]] == ["КБ1", "КБ2", "КБ3"]
    by_id = {card["card_id"]: card for card in usage["cards"]}
    assert by_id[follows["id"]]["follows"] is True and by_id[follows["id"]]["status"] == "Выдана"
    assert by_id[edited["id"]]["follows"] is False
    assert by_id[draft["id"]]["status"] == "Черновик"
    positions = [op["position"] for op in by_id[follows["id"]]["operations"]]
    assert positions == [op["position"] for op in document["operations"] if op.get("template_id") == template_id]
    assert all("|" not in op["label"] for op in by_id[follows["id"]]["operations"])
    assert (usage["issued_follow"], usage["issued_edited"], usage["drafts_follow"]) == (1, 1, 1)
    assert usage["auto_revision"] is False  # no ETK_AUTO_REVISION: «при их пересборке» on the screen
    # Two reads: the template and the cards — not one per card.
    reads = [sql for sql in statements if sql.lstrip().upper().startswith("SELECT")]
    assert len(reads) == 2, reads


def test_follows_template_is_the_rule_the_etk_read_applies():
    """An operation the read fills from its template is the one «Где используется» counts as following it."""
    from tests.techcards.test_project_list import CARDS

    document = _document()
    template_id = document["operations"][1]["template_id"]
    edited = _with_edited(document, template_id)
    view = live_document(edited, manual_keys=(), templates=list(CARDS), built_at=None)
    for op, shown in zip(edited["operations"], view["operations"]):
        if takes_template(op, template_id, ""):
            assert follows_template(op, ()) is (shown["card_source"] == "template")


def test_usage_of_an_unknown_template_is_404(world):  # noqa: F811
    client, _ = world
    assert client.get("/api/techcards/templates/нет-такого/usage").status_code == 404
