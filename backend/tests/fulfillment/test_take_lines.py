"""«Взять отмеченные» (окно набора одной таблицей, 10.12.2026): всё или с отчётом — найденные строки берутся, остальные
называются с причиной; точный артикул КД — совпадение, а не «похоже»; окно заявки знает, что строка лежит на складе."""

from decimal import Decimal

import pytest
from uuid import uuid4

from app.shared import article_match
from tests.fulfillment.test_pick_api import PROJECT, env, kit, lines_of, lot, reserved_on  # noqa: F401 — фикстура env

XHP = ("XHP-4", "Корпус JST XHP-4")
SMA = ("SMA-J-RG316", "Разъём SMA вилка под RG-316")


def take(client, *pairs: tuple[dict, str], versions: dict | None = None):
    """`pairs`: (заявка, id строки)."""
    lines = [{"request_id": request["id"], "line_id": line_id} for request, line_id in pairs]
    return client.post("/api/issues/take-lines", json={
        "lines": lines, "versions": versions or {request["id"]: request["version"] for request, _ in pairs},
    })


def manual(client, purpose: str, *lines: tuple[str, str, str]) -> dict:
    response = client.post("/api/issues", headers={"Idempotency-Key": f"t-{uuid4()}"}, json={
        "purpose": purpose, "deadline": "2026-12-20",
        "lines": [{"article": article, "name": name, "unit": "шт", "requirement": need} for article, name, need in lines],
    })
    assert response.status_code == 200, response.text
    return response.json()["request"]


def test_a_fuzzy_name_with_the_same_kd_article_is_exact_name_kd():
    # «Корпус JST XHP-4» содержит артикул партии (нечёткое по наименованию) и артикул КД тот же — совпадение «name_kd».
    match = article_match.match_lot("XHP-4", "Корпус JST XHP-4", "XHP-4", "Корпус JST XHP-4")
    assert match is not None and match.kind == article_match.EXACT and match.rule == "name_kd" and match.basis == "name"
    index = article_match.LotIndex([type("Lot", (), {"article": "XHP-4", "name": "Корпус JST XHP-4"})()])
    assert [pair[0] for pair in index.matches("XHP-4", "Корпус JST XHP-4")] == [match]
    # Один артикул КД (наименование партию не нашло) — прежнее совпадение по артикулу.
    assert article_match.match_lot("BL2018P-04", "Колодка SMP-04V-BC", "BL2018P-04", "Корпус").rule == ""
    order = [article_match.Match("exact", rule) for rule in ("name_article", "name_kd", "")] + [article_match.Match("fuzzy", "name_in")]
    assert sorted(order, key=article_match.rank) == order


def test_xhp4_named_and_same_article_is_found_and_taken(env):
    client, factory, _sessions = env
    xhp = lot(factory, "PPM.26.000013", "50", article=XHP[0], name=XHP[1])
    kit(client, "КБ1", (*XHP, "40"))
    [position] = client.get(f"/api/issues/projects/{PROJECT}/found").json()["positions"]
    assert position["group"] == "found" and position["match"] == "exact-name_kd"
    assert position["lots"][0] | {} == {**position["lots"][0], "grn": xhp.grn, "warehouse": "ЦАР", "take": "40"}


def test_bl2018_kd_article_alone_is_never_found_while_the_name_finds_a_lookalike(env):
    """Владелец 13.10: «BL2018P-04 / Колодка SMP-04V-BC» — партия SMP-04V-BC, а не партия артикула КД. Партия
    BL2018P-04 показывается первой среди «похоже», без галочки и без «Взять»: «Взять отмеченные» её не берёт."""
    client, factory, _sessions = env
    smp = lot(factory, "PPM.26.000030", "10", article="SMP-04V-BC", name="Колодка")
    bl = lot(factory, "PPM.26.000031", "10", article="BL2018P-04", name="Корпус")
    request = kit(client, "КБ1", ("BL2018P-04", "Колодка SMP-04V-BC", "2"))
    [position] = client.get(f"/api/issues/projects/{PROJECT}/found").json()["positions"]
    assert position["group"] == "similar"
    assert [item["grn"] for item in position["lots"]] == [bl.grn, smp.grn]
    assert position["note"] == "тот же артикул КД, наименование другое — проверьте"
    body = take(client, (request, request["lines"][0]["id"])).json()
    assert body["taken"] == 0 and body["lines"][0]["refused"].endswith("— выберите партию")
    assert reserved_on(factory, bl.id) == 0 and reserved_on(factory, smp.id) == 0
    candidates = client.get(f"/api/issues/projects/{PROJECT}/candidates").json()["positions"][0]["candidates"]
    assert [item["grn"] for item in candidates] == [bl.grn, smp.grn]


def test_same_kd_article_alone_stays_similar_and_first_when_the_name_finds_a_lookalike(env):
    client, factory, _sessions = env
    lot(factory, "PPM.26.000020", "100", article="RG316", name="Кабель RG316")  # «RG316» стоит в наименовании позиции
    sma = lot(factory, "PPM.26.000008", "60", article=SMA[0], name="Разъём SMA")
    kit(client, "КБ1", (*SMA, "20"))
    [position] = client.get(f"/api/issues/projects/{PROJECT}/found").json()["positions"]
    assert position["group"] == "similar" and position["lots"][0]["grn"] == sma.grn
    assert position["note"] == "тот же артикул КД, наименование другое — проверьте"


def test_take_reserves_what_the_row_showed_after_the_kb_above(env):
    """PPM13 50, PPM14 50, КБ1 и КБ2 по 40; КБ1 не отмечена, берут КБ2 — ровно показанное строке: PPM13 10 + PPM14 30."""
    client, factory, _sessions = env
    first = lot(factory, "PPM.26.000013", "50", article=XHP[0], name=XHP[1])
    second = lot(factory, "PPM.26.000014", "50", article=XHP[0], name=XHP[1])
    kit(client, "КБ1", (*XHP, "40"))
    kb2 = kit(client, "КБ2", (*XHP, "40"))
    rows = {item["kb"]: item for item in client.get(f"/api/issues/projects/{PROJECT}/found").json()["positions"]}
    assert [(item["grn"], item["take"]) for item in rows["КБ2"]["lots"]] == [(first.grn, "10"), (second.grn, "30")]
    body = take(client, (kb2, kb2["lines"][0]["id"])).json()
    assert body["taken"] == 1 and body["lines"][0]["grns"] == [first.grn, second.grn]
    assert (reserved_on(factory, first.id), reserved_on(factory, second.id)) == (Decimal("10"), Decimal("30"))


def test_a_scanned_lot_is_taken_first_and_a_foreign_one_is_refused(env):
    client, factory, _sessions = env
    first = lot(factory, "PPM.26.000013", "50", article=XHP[0], name=XHP[1])
    second = lot(factory, "PPM.26.000014", "50", article=XHP[0], name=XHP[1])
    other = lot(factory, "PPM.26.000099", "50", article="DB9", name="Разъём DB-9")
    request = kit(client, "КБ1", (*XHP, "40"))
    line_id = request["lines"][0]["id"]
    refused = client.post("/api/issues/take-lines", json={
        "lines": [{"request_id": request["id"], "line_id": line_id, "lots": [{"lot_id": str(other.id)}]}],
        "versions": {request["id"]: request["version"]},
    }).json()
    assert refused["taken"] == 0 and refused["lines"][0]["refused"].startswith("отсканированная партия не подходит строке")
    body = client.post("/api/issues/take-lines", json={
        "lines": [{"request_id": request["id"], "line_id": line_id, "lots": [{"lot_id": str(second.id)}]}],
        "versions": {request["id"]: request["version"]},
    }).json()
    assert body["taken"] == 1 and body["lines"][0]["grns"] == [second.grn]
    assert (reserved_on(factory, first.id), reserved_on(factory, second.id)) == (0, Decimal("40"))


def test_take_marked_is_all_or_reported(env):
    client, factory, _sessions = env
    xhp = lot(factory, "PPM.26.000013", "50", article=XHP[0], name=XHP[1])
    short = lot(factory, "PPM.26.000014", "10", article="SXH-001T-P0.6", name="Клемма")
    request = kit(client, "КБ1", (*XHP, "40"), ("SXH-001T-P0.6", "Клемма JST", "160"), ("DB9", "Разъём DB-9", "5"))
    found = {item["article"]: item for item in client.get(f"/api/issues/{request['id']}/found").json()["positions"]}
    assert found[XHP[0]]["group"] == "found"
    assert found["SXH-001T-P0.6"]["group"] == "similar" and found["SXH-001T-P0.6"]["note"] == "не хватает: есть 10 шт"
    assert found["DB9"]["group"] == "absent"

    response = take(client, *[(request, line["id"]) for line in request["lines"]])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["taken"] == 1
    by_name = {line["name"]: line for line in body["lines"]}
    assert by_name[XHP[1]]["refused"] == "" and by_name[XHP[1]]["taken"] == "40" and by_name[XHP[1]]["grns"] == [xhp.grn]
    assert by_name["Клемма JST"]["refused"] == "не хватает: есть 10 шт — выберите партию"
    assert by_name["Разъём DB-9"]["refused"] == "на складе нет — ждёт поставки"
    assert body["message"].startswith("Взято 1 из 3 поз. Не взято: Клемма JST (КБ1)")
    assert reserved_on(factory, xhp.id) == Decimal("40") and reserved_on(factory, short.id) == 0
    assert body["requests"][0]["version"] == request["version"] + 1

    # Второй раз та же строка уже набрана — отказ с причиной, ничего не записано.
    again = take(client, (body["requests"][0], request["lines"][0]["id"])).json()
    assert again["taken"] == 0 and again["lines"][0]["refused"] == "уже набрана" and again["requests"] == []


def test_stale_version_refuses_the_line_and_writes_nothing(env):
    client, factory, _sessions = env
    xhp = lot(factory, "PPM.26.000013", "50", article=XHP[0], name=XHP[1])
    request = kit(client, "КБ1", (*XHP, "40"))
    body = take(client, (request, request["lines"][0]["id"]), versions={request["id"]: request["version"] + 5}).json()
    assert body["taken"] == 0 and body["lines"][0]["refused"] == "заявку изменили после загрузки — обновите экран"
    assert reserved_on(factory, xhp.id) == 0 and lines_of(factory, request["id"])[0].lot is None


def test_request_without_project_finds_and_takes_its_own_lines(env):
    client, factory, _sessions = env
    sma = lot(factory, "PPM.26.000008", "60", article=SMA[0], name="Разъём SMA")
    request = manual(client, "708К.2 / КБ1", (*SMA, "20"))
    [position] = client.get(f"/api/issues/{request['id']}/found").json()["positions"]
    assert position["group"] == "found" and position["lots"][0]["grn"] == sma.grn and position["lots"][0]["place"] == "1F4"

    body = take(client, (request, request["lines"][0]["id"])).json()
    assert body["taken"] == 1 and reserved_on(factory, sma.id) == Decimal("20")


def test_take_needs_lines(env):
    client, _factory, _sessions = env
    assert client.post("/api/issues/take-lines", json={"lines": [], "versions": {}}).status_code == 422


def test_state_word_is_the_board_column_for_a_kit_in_picking(env):
    client, factory, _sessions = env
    request = kit(client, "КБ1", (*XHP, "4"))
    assert request["state"] == "Не начата"
    marked = client.post(f"/api/issues/{request['id']}/lines/{request['lines'][0]['id']}/absent", json={"version": request["version"]})
    assert marked.status_code == 200, marked.text
    assert marked.json()["request"]["state"] == "Ждёт поставки"


def test_one_state_one_word():
    """Обход 09.12: «Закрыто» на доске, «Готово» в окне, «КБ Выдана» в тексте — одно состояние; сервер пишет слово доски."""
    from app.modules.fulfillment.domain import FulfillmentStatus as S

    assert {status: status.word for status in S} == {
        S.NEW: "Не начата", S.UNDERFILLED: "Набирается", S.COMPLETE: "К выдаче", S.READY: "К выдаче",
        S.PARTLY_ISSUED: "К выдаче", S.ISSUED: "Закрыто", S.RETURNED: "Закрыто", S.DONE: "Закрыто", S.CANCELLED: "Отменена",
    }


def test_a_lot_named_as_the_position_is_offered_before_a_code_inside_the_name(env):
    """708К.2 на стенде 09.12: позиция «Разъём SMA вилка под RG-316» (артикул SMA), партия с тем же наименованием лежала
    за кабелем RG-316, чей артикул просто стоит внутри наименования."""
    client, factory, _sessions = env
    lot(factory, "PPM.26.000016", "120", article="RG-316", name="Кабель коаксиальный RG-316")
    sma = lot(factory, "PPM.26.000008", "60", article="SMA-J-RG316", name=SMA[1])
    kit(client, "КБ1", ("SMA", SMA[1], "20"))
    [position] = client.get(f"/api/issues/projects/{PROJECT}/found").json()["positions"]
    assert position["group"] == "similar" and position["lots"][0]["grn"] == sma.grn
    candidates = client.get(f"/api/issues/projects/{PROJECT}/candidates").json()["positions"][0]["candidates"]
    assert [item["grn"] for item in candidates] == [sma.grn, "PPM.26.000016"]


def test_two_part_numbers_in_the_name_keep_both_lots_similar(env):
    """Ревью RD3: наименование «BL2018P-04 / SMP-04V-BC» нечётко находит обе партии; артикул КД BL2018P-04 не решает,
    какая это деталь (владелец 13.10 — по наименованию): обе «похоже», без галочки, «Взять» отказывает."""
    client, factory, _sessions = env
    bl = lot(factory, "PPM.26.000031", "10", article="BL2018P-04", name="Корпус")
    smp = lot(factory, "PPM.26.000030", "10", article="SMP-04V-BC", name="Колодка")
    request = kit(client, "КБ1", ("BL2018P-04", "BL2018P-04 / SMP-04V-BC", "2"))
    [position] = client.get(f"/api/issues/projects/{PROJECT}/found").json()["positions"]
    assert position["group"] == "similar"
    assert {item["grn"] for item in position["lots"]} == {bl.grn, smp.grn}
    assert all(item["match"].startswith("fuzzy") for item in position["lots"])
    body = take(client, (request, request["lines"][0]["id"])).json()
    assert body["taken"] == 0 and reserved_on(factory, bl.id) == 0 and reserved_on(factory, smp.id) == 0
    candidates = client.get(f"/api/issues/projects/{PROJECT}/candidates").json()["positions"][0]["candidates"]
    assert {item["kind"] for item in candidates} == {"fuzzy"}


def test_a_busy_lot_found_by_name_never_lets_the_kd_article_alone_decide(env):
    """Решение координатора RD3: наименование нашло партию, но она занята — строка не «найдено» по артикулу КД. Выбирать
    нечего, поэтому это «нет» с причиной, а не «похоже» с пустым выбором (обход 26.12, KIT-07)."""
    client, factory, _sessions = env
    smp = lot(factory, "PPM.26.000030", "10", article="SMP-04V-BC", name="Колодка")
    bl = lot(factory, "PPM.26.000031", "10", article="BL2018P-04", name="Корпус")
    other = kit(client, "КБ1", ("SMP-04V-BC", "SMP-04V-BC", "10"), project="999К.1")
    held = take(client, (other, other["lines"][0]["id"])).json()
    assert held["taken"] == 1 and reserved_on(factory, smp.id) == Decimal("10")
    request = kit(client, "КБ1", ("BL2018P-04", "SMP-04V-BC", "2"))
    [position] = client.get(f"/api/issues/projects/{PROJECT}/found").json()["positions"]
    assert (position["group"], position["lots"]) == ("absent", [])
    assert position["note"] == f"по наименованию есть {smp.grn}, но занята: в резерве у других заявок"
    body = take(client, (request, request["lines"][0]["id"])).json()
    assert body["taken"] == 0 and reserved_on(factory, bl.id) == 0


def test_global_search_says_the_board_word_for_a_kit_being_picked(env):
    """Ревью RD3: поиск по ERP пишет то же слово, что доска, — «Ждёт поставки», а не «Набирается»."""
    from uuid import UUID

    from app.workflows.search_api import _state_words

    client, _factory, sessions = env
    request = kit(client, "КБ1", (*XHP, "4"))
    fresh = kit(client, "КБ2", (*XHP, "4"))
    marked = client.post(f"/api/issues/{request['id']}/lines/{request['lines'][0]['id']}/absent", json={"version": request["version"]})
    status = marked.json()["request"]["status"]
    with sessions() as session:
        words = _state_words(session, [(UUID(request["id"]), status), (UUID(fresh["id"]), fresh["status"])])
    assert words == {UUID(request["id"]): "Ждёт поставки", UUID(fresh["id"]): "Не начата"}


def test_a_scanned_lot_counted_for_the_kb_above_names_that_kb(env):
    """Ревью RD3: PPM13 50 весь посчитан для КБ1 (нужно 50), КБ2 берёт из PPM14; скан PPM13 для КБ2 называет КБ1."""
    client, factory, _sessions = env
    first = lot(factory, "PPM.26.000013", "50", article=XHP[0], name=XHP[1])
    lot(factory, "PPM.26.000014", "50", article=XHP[0], name=XHP[1])
    kit(client, "КБ1", (*XHP, "50"))
    kb2 = kit(client, "КБ2", (*XHP, "40"))
    body = client.post("/api/issues/take-lines", json={
        "lines": [{"request_id": kb2["id"], "line_id": kb2["lines"][0]["id"], "lots": [{"lot_id": str(first.id)}]}],
        "versions": {kb2["id"]: kb2["version"]},
    }).json()
    assert body["lines"][0]["refused"] == "партия уже посчитана для КБ1 — снимите её там или возьмите другую"



@pytest.mark.parametrize("twin", ["XHP4", "XHP 4"])
def test_the_same_article_written_without_a_hyphen_or_with_a_space_is_not_another_part(env, twin):
    """Ревью RD3 (`settle`): «XHP-4» и «XHP4» / «XHP 4» на складе — одна деталь: позиция остаётся «найдено»."""
    client, factory, _sessions = env
    xhp = lot(factory, "PPM.26.000013", "50", article=XHP[0], name=XHP[1])
    lot(factory, "PPM.26.000015", "50", article=twin, name=XHP[1])
    kit(client, "КБ1", (*XHP, "40"))
    [position] = client.get(f"/api/issues/projects/{PROJECT}/found").json()["positions"]
    assert position["group"] == "found" and position["lots"][0]["grn"] == xhp.grn


def test_a_scanned_lot_counted_for_two_kb_above_names_both(env):
    client, factory, _sessions = env
    first = lot(factory, "PPM.26.000013", "50", article=XHP[0], name=XHP[1])
    lot(factory, "PPM.26.000014", "50", article=XHP[0], name=XHP[1])
    kit(client, "КБ1", (*XHP, "20"))
    kit(client, "КБ2", (*XHP, "30"))
    kb3 = kit(client, "КБ3", (*XHP, "40"))
    body = client.post("/api/issues/take-lines", json={
        "lines": [{"request_id": kb3["id"], "line_id": kb3["lines"][0]["id"], "lots": [{"lot_id": str(first.id)}]}],
        "versions": {kb3["id"]: kb3["version"]},
    }).json()
    assert body["lines"][0]["refused"] == "партия уже посчитана для КБ1, КБ2 — снимите её там или возьмите другую"
