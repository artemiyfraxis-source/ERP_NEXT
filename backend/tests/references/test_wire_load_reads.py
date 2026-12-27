"""A load of «Монтажные провода» reads the base once, however many rows it adds, and refuses the rows it always refused."""

import pytest
from sqlalchemy import event
from sqlalchemy.engine import Engine

from app.shared import bulk_import
from app.shared.bulk_import import ImportRateLimiter
from tests.references.test_api import references_api  # noqa: F401  (fixture)


@pytest.fixture(autouse=True)
def fresh_limiter(monkeypatch):
    monkeypatch.setattr(bulk_import, "RATE_LIMITER", ImportRateLimiter())


BASE = [
    {"Марка": "НВ-4 0,20", "Цвет": "красный", "Число жил": "1"},
    {"Марка": "МГТФ 0,07", "Число жил": "1"},
    {"Марка": "ПуГВ 1,0", "Цвет": "синий", "Число жил": "1"},
    {"Марка": "АУД 1х0,5", "Цвет": "белый", "Число жил": "1"},
]


def _seed(client):
    for fields in BASE:
        made = client.post("/api/references/tech-operations", json={"tab": "prov", "cable_kind": "wire", "fields": fields})
        assert made.status_code == 201, made.text
        if fields["Марка"].startswith("ПуГВ"):
            put = client.post(f"/api/references/tech-operations/{made.json()['id']}/archive", json={"reason": "дубль"})
            assert put.status_code == 200, put.text


def _load(client, rows, dry_run=0):
    answer = client.post("/api/references/import/prov", params={"dry_run": dry_run},
                         json={"rows": [{"fields": {"Вид кабеля": "wire", **fields}} for fields in rows]})
    assert answer.status_code == 200, answer.text
    return answer.json()


THERE = "уже есть — у каждого цвета марки одна строка"
ADDED = {"Марка": "АУД 1×0,5", "Цвет": "чёрный"}  # the one new row of the load below
# what the load refuses, word for word: (the row, the reason, the mark of the row that is there, is it archived)
REFUSED = [
    ({"Марка": "НВ-4 0.20", "Цвет": "Красный"}, f"Провод «НВ-4 0,20» цвета «Красный» {THERE}", "НВ-4 0,20", False),
    ({"Марка": "МГТФ 0.07"}, f"Провод «МГТФ 0,07» без цвета {THERE}", "МГТФ 0,07", False),
    ({"Марка": "ПуГВ 1.0", "Цвет": "синий"}, "Провод «ПуГВ 1,0» цвета «синий» уже есть в базе, но запись в архиве (причина: дубль). "
     "Включите «Архив» над таблицей и верните её из архива — вторую такую запись не создаю", "ПуГВ 1,0", True),
    ({"Марка": "ПуГВ 1,0", "Цвет": "синий"},
     "в архиве: запись с этим ключом есть, но перенесена в архив — верните её из архива в «Базе данных»", "ПуГВ 1,0", True),
    ({"Марка": "АУД 1x0,5", "Цвет": "белый"}, f"Провод «АУД 1х0,5» цвета «белый» {THERE}", "АУД 1х0,5", False),
    # the row the same load has just added
    ({"Марка": "АУД 1x0,5", "Цвет": "Чёрный"}, f"Провод «АУД 1×0,5» цвета «Чёрный» {THERE}", "АУД 1×0,5", False),
    ({"Марка": "НВ-4 0,20", "Цвет": "синий, зелёный"},
     "«Цвет»: один цвет на строку — другой цвет монтажного провода добавьте своей строкой", None, False),
]


def _key(fields):
    return " / ".join(value for value in (fields["Марка"], fields.get("Цвет")) if value)


@pytest.mark.parametrize("dry_run", [0, 1])
def test_a_load_refuses_the_wires_it_always_refused_word_for_word(references_api, dry_run):
    _seed(references_api)
    report = _load(references_api, [ADDED, *(fields for fields, *_ in REFUSED)], dry_run)
    assert report["created"] == [_key(ADDED)] and not report["updated"]
    said = {item["key"]: item for item in report["refused"]}
    assert {key: item["reason"] for key, item in said.items()} == {_key(fields): reason for fields, reason, *_ in REFUSED}
    for fields, _reason, there, archived in REFUSED:
        existing = said[_key(fields)].get("existing")
        if there is None or (dry_run and there == ADDED["Марка"]):  # a row of a preview is in no base: nothing to open
            assert existing is None
        else:
            assert (existing["article"], existing["archived"]) == (there, archived)


def test_a_repeated_key_and_a_row_refused_on_the_way_leave_the_index_right(references_api):
    """A row refused after its check adds nothing: the same mark and colour in another spelling is then a new row."""
    _seed(references_api)
    report = _load(references_api, [
        {"Марка": "НОВ 1,5", "Цвет": "синий", "Наружный диаметр, мм": "не число"},
        {"Марка": "НОВ 1.5", "Цвет": "синий"},
        {"Марка": "НОВ 1.5", "Цвет": "Синий "},
        {"Марка": "НОВ 2,5", "Цвет": "синий"},
        {"Марка": "НОВ 2.5", "Цвет": "синий"},
    ])
    assert "НОВ 2,5 / синий" in report["created"]
    reasons = {item["key"]: item["reason"] for item in report["refused"]}
    assert reasons["НОВ 2.5 / синий"] == f"Провод «НОВ 2,5» цвета «синий» {THERE}"
    # before the index each of these was compared with the base as it stood; the outcome is the same
    assert "НОВ 1,5 / синий" in reasons and "Наружный диаметр" in reasons["НОВ 1,5 / синий"]


def test_the_base_is_read_as_often_for_forty_new_wires_as_for_two(references_api):
    _seed(references_api)
    reads = []

    def seen(_connection, _cursor, statement, *_rest):
        # the reading of a whole base (`SqlAlchemyTechOperationRepository.list`): ordered, not by the id of a row
        if statement.lstrip().upper().startswith("SELECT") and "sort_key" in statement and "ORDER BY" in statement:
            reads.append(statement)

    event.listen(Engine, "before_cursor_execute", seen)
    try:
        counts = []
        for size in (2, 40):
            reads.clear()
            rows = [{"Марка": f"НОВ-{size} {number}", "Цвет": color} for number in range(size // 2) for color in ("синий", "белый")]
            # an existing wire changed between the new ones does not start the reading over
            rows.insert(1, {"Марка": "НВ-4 0,20", "Цвет": "красный", "Поставщик": f"Поставщик {size}"})
            report = _load(references_api, rows)
            assert len(report["created"]) == size and len(report["updated"]) == 1 and not report["refused"]
            counts.append(len(reads))
    finally:
        event.remove(Engine, "before_cursor_execute", seen)
    assert counts == [2, 2]  # the base as the load finds it, and the wires at the first new row


def test_one_wire_of_the_screen_is_checked_against_the_base_as_before(references_api):
    _seed(references_api)
    post = lambda fields: references_api.post("/api/references/tech-operations", json={"tab": "prov", "cable_kind": "wire", "fields": fields})  # noqa: E731
    twin = post({"Марка": "НВ-4 0.20", "Цвет": "Красный"})
    assert twin.status_code == 422 and twin.json()["detail"] == f"Провод «НВ-4 0,20» цвета «Красный» {THERE}"
    assert twin.json()["existing"]["article"] == "НВ-4 0,20"
    made = post({"Марка": "НВ-4 0,20", "Цвет": "белый"})
    assert made.status_code == 201
    renamed = references_api.patch(f"/api/references/tech-operations/{made.json()['id']}",
                                   json={"edits": [{"field": "Цвет", "old": "белый", "value": "красный"}]})
    assert renamed.status_code == 422 and renamed.json()["detail"] == f"Провод «НВ-4 0,20» цвета «красный» {THERE}"
