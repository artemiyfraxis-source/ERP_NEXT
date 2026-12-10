"""«Где используется» карточки операции (RD9): ЭТК с операциями шаблона, какие идут за шаблоном, и что сделает его
сохранение — по правилу `etk_live.follows_template`, тем же, что у чтения ЭТК и автоматической ревизии."""

from copy import deepcopy
from uuid import UUID

from app.modules.techcards.infrastructure import ProjectTechcardRow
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


def _rebuildable(card: dict) -> dict:
    """The card as the generator leaves it: with `inputs` (the automatic revision rebuilds only such cards)."""
    uow = app.state.techcards_uow_factory()
    with uow:
        uow.session.get(ProjectTechcardRow, UUID(card["id"])).inputs = {"ops": []}
        uow.session.commit()
    return card


def test_usage_lists_the_cards_and_says_what_a_save_reaches(world, monkeypatch):  # noqa: F811
    client, statements = world
    monkeypatch.delenv("ETK_AUTO_REVISION", raising=False)
    load_library(app.state.techcards_uow_factory, LIBRARY["templates"])
    document = _document()
    crimp = document["operations"][1]
    template_id = crimp["template_id"]
    follows = _rebuildable(_card(client, "КБ1", document=document, issue=True))
    edited = _rebuildable(_card(client, "КБ2", document=_with_edited(document, template_id), issue=True))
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
    assert usage["cards_count"] == 3 and usage["restricted"] is False and usage["issued_hand_built"] == 0
    # Three reads: the template, the template list and the cards — not one per card.
    reads = [sql for sql in statements if sql.lstrip().upper().startswith("SELECT")]
    assert len(reads) == 3, reads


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


def test_an_issued_card_without_inputs_is_not_counted_as_following(world, monkeypatch):  # noqa: F811
    client, _ = world
    monkeypatch.delenv("ETK_AUTO_REVISION", raising=False)
    load_library(app.state.techcards_uow_factory, LIBRARY["templates"])
    document = _document()
    template_id = document["operations"][1]["template_id"]
    rebuilt = _rebuildable(_card(client, "КБ1", document=document, issue=True))
    by_hand = _card(client, "КБ2", document=document, issue=True)  # no inputs: the refresh skips it

    usage = client.get(f"/api/techcards/templates/{template_id}/usage").json()

    by_id = {card["card_id"]: card for card in usage["cards"]}
    assert by_id[rebuilt["id"]]["hand_built"] is False and by_id[rebuilt["id"]]["follows"] is True
    assert by_id[by_hand["id"]]["hand_built"] is True and by_id[by_hand["id"]]["follows"] is False
    assert all(op["follows"] is False for op in by_id[by_hand["id"]]["operations"])
    assert (usage["issued_follow"], usage["issued_edited"], usage["issued_hand_built"]) == (1, 0, 1)


def test_an_operation_is_listed_only_where_template_for_resolves_it_to_this_template(world):  # noqa: F811
    client, _ = world
    load_library(app.state.techcards_uow_factory, LIBRARY["templates"])
    document = _document()
    template_id = document["operations"][1]["template_id"]
    other = next(op["template_id"] for op in document["operations"] if op.get("template_id") and op["template_id"] != template_id)
    mine = {op["position"] for op in document["operations"] if op.get("template_id") == template_id}

    own = deepcopy(document)  # «Ручная сборка»: the same code, no template id (and no template card)
    own_op = next(op for op in own["operations"] if op.get("template_id") == template_id)
    own_op.pop("template_id")
    own_op.pop("card", None)
    foreign = deepcopy(document)  # the same code, ANOTHER template's id
    foreign_op = next(op for op in foreign["operations"] if op.get("template_id") == template_id)
    foreign_op["template_id"] = other
    own_card = _rebuildable(_card(client, "КБ1", document=own, issue=True))
    foreign_card = _rebuildable(_card(client, "КБ2", document=foreign, issue=True))
    plain = _rebuildable(_card(client, "КБ3", document=document, issue=True))

    usage = client.get(f"/api/techcards/templates/{template_id}/usage").json()
    by_id = {card["card_id"]: card for card in usage["cards"]}

    def listed(card: dict) -> set[int]:
        return {op["position"] for op in by_id[card["id"]]["operations"]} if card["id"] in by_id else set()

    assert listed(plain) == mine
    assert own_op["position"] not in listed(own_card)  # the own operation is not this template's, nor «edited by hand»
    assert foreign_op["position"] not in listed(foreign_card)  # another template's id wins over the code
    assert usage["issued_edited"] == 0


def test_without_the_techcards_right_only_the_counts_go_out(world):  # noqa: F811
    from app.shared.http_auth import Principal, authenticated_principal
    from app.shared.identity import Actor

    client, _ = world
    load_library(app.state.techcards_uow_factory, LIBRARY["templates"])
    document = _document()
    template_id = document["operations"][1]["template_id"]
    _rebuildable(_card(client, "КБ1", document=document, issue=True))
    _card(client, "КБ2", document=document)

    full = client.get(f"/api/techcards/templates/{template_id}/usage").json()
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=UUID("30000000-0000-0000-0000-000000000002"), name="Технолог", department="Производство"),
        email="tpl@example.test", roles=frozenset({"engineer"}), permissions={"erptctpl": "view"},
    )
    narrow = client.get(f"/api/techcards/templates/{template_id}/usage").json()

    assert full["restricted"] is False and len(full["cards"]) == 2
    assert narrow["restricted"] is True and narrow["cards"] == []
    assert narrow["cards_count"] == 2 and narrow["issued_follow"] == full["issued_follow"] == 1
