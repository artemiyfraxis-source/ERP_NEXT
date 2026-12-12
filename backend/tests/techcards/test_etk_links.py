"""Read-time links of an ETK document (`etk_links`, 12.12.2026): both ends of every wire and the splice composition,
derived from the document's own build config and never stored."""
from copy import deepcopy
import json
from pathlib import Path

from app.modules.techcards import etk_links
from app.modules.techcards.etk_builder import build_etk
from app.modules.techcards.etk_links import attach_links, core_pins, served_document

FIXTURES = Path(__file__).resolve().parent
RED = {"name": "Провод 0,35 красный", "art": "Провод 0,35 красный", "qty": 1, "length": 200}
BLACK = {"name": "Провод 0,35 чёрный", "art": "Провод 0,35 чёрный", "qty": 1, "length": 200}
BLUE = {"name": "Провод 0,35 синий", "art": "Провод 0,35 синий", "qty": 1, "length": 300}
WHITE = {"name": "Провод 0,35 белый", "art": "Провод 0,35 белый", "qty": 1, "length": 250}


def _connector(key: str, conn: str, label: str) -> dict:
    side = "A" if key.startswith("A") else "B"
    return {"type": "insTerm", "opKey": f"insTerm{key}", "side": side, "ep": {"connArt": conn, "label": label}}


def _spliced(**extra) -> dict:
    """Red and black from X1 into one splice at their B ends, blue from that splice (its A end) to X2:1; white from
    X1:3 to a free tail."""
    config = {
        "tab": "complex", "wires": [RED, BLACK, BLUE, WHITE],
        "ops": [_connector("A1", "SMP-03V-BC", "X1"), _connector("B1", "SMR-02V-B", "X2"),
                {"type": "splice", "opKey": "splice", "units": 1,
                 "label": "Сростки X9 опрессовкой гильзой — 1 шт по 3 провода: ГС-1 ×1"}],
        "pinout": {
            "ends": [{"end": "А1", "conn": "SMP-03V-BC", "checked": True, "sig": "",
                      "wires": [{"pos": 0, "art": RED["art"], "pins": "1"}, {"pos": 1, "art": BLACK["art"], "pins": "2"},
                                {"pos": 3, "art": WHITE["art"], "pins": "3"}]},
                     {"end": "В1", "conn": "SMR-02V-B", "checked": True, "sig": "",
                      "wires": [{"pos": 2, "art": BLUE["art"], "pins": "1"}]}],
            "splices": [[{"pos": 0, "unit": 0, "side": "B"}, {"pos": 1, "unit": 0, "side": "B"},
                         {"pos": 2, "unit": 0, "side": "A"}]],
            "tails": [{"pos": 3, "unit": 0, "side": "B"}],
        },
        **extra,
    }
    return config


def _document(config: dict, *operations: dict) -> dict:
    ops = operations or ({"type": "splice", "opKey": "splice", "operation_key": "PRS::op:splice::", "fields": {}},)
    return {"build_config": config, "operations": list(ops)}


def _ends(rows: list[dict]) -> list[str]:
    def end(item: dict) -> str:
        return f"{item['end']}:{item['pin']}" if "pin" in item else f"{item['end']}({item['kind']})"
    return [f"{row['wire']}: {end(row['from'])} → {end(row['to'])}" for row in rows]


def _sets(document) -> list[dict] | None:
    return next(op for op in document["operations"] if op["type"] == "splice")["fields"].get("spliceSets")


def test_core_pins_read_the_form_notation():
    assert core_pins("1, 2, 3") == [1, 2, 3]
    assert core_pins("1-3") == [1, 2, 3]
    assert core_pins("3:5-6") == [None, None, 5, 6]
    assert core_pins("_ 4") == [None, 4]
    assert core_pins("") == []


def test_pairs_from_the_operation_pins_are_the_table_the_form_writes():
    config = json.loads((FIXTURES / "generator_713k4_config.json").read_text(encoding="utf-8"))
    written = config.pop("connections")
    document = build_etk(config, [])
    assert "connections" not in document

    assert attach_links(document)["connections"] == written


def test_connector_to_splice_and_tail_rows_from_the_pinout():
    rows = attach_links(_document(_spliced()))["connections"]

    assert _ends(rows) == [
        "Провод 0,35 красный: А1:1 → X9(splice)",
        "Провод 0,35 чёрный: А1:2 → X9(splice)",
        "Провод 0,35 синий: В1:1 → X9(splice)",
        "Провод 0,35 белый: А1:3 → хвост(free)",
    ]
    assert rows[0]["from"] == {"end": "А1", "conn": "SMP-03V-BC", "label": "X1", "pin": 1}
    assert rows[0]["to"] == {"end": "X9", "kind": "splice", "label": "X9", "conn": ""}
    assert rows[3]["to"] == {"end": "хвост", "kind": "free", "label": "", "conn": ""}


def test_pins_on_both_ends_pair_like_the_form_and_a_cable_core_carries_its_colour():
    cable = {"name": "LiYCY 2x0,5", "art": "LiYCY 2x0,5", "qty": 1, "cores": 2, "length": 300,
             "coreColors": ["белый", "коричневый"]}
    config = {"tab": "complex", "wires": [cable], "ops": [_connector("A1", "SMP-02V-BC", "X1"), _connector("B1", "SMR-02V-B", "X2")],
              "pinout": {"ends": [{"end": "А1", "conn": "SMP-02V-BC", "wires": [{"pos": 0, "pins": "1, 2"}]},
                                  {"end": "В1", "conn": "SMR-02V-B", "wires": [{"pos": 0, "pins": "2, 1"}]}]}}

    rows = attach_links(_document(config))["connections"]

    assert _ends(rows) == ["LiYCY 2x0,5 · белый: А1:1 → В1:2", "LiYCY 2x0,5 · коричневый: А1:2 → В1:1"]
    assert rows[0]["wirePos"] == 0 and rows[1]["unit"] == 1


def test_splice_to_splice_core_is_a_row_too():
    config = _spliced()
    config["pinout"]["splices"].append([{"pos": 3, "unit": 0, "side": "B"}, {"pos": 2, "unit": 0, "side": "B"}])
    config["pinout"]["ends"][1]["wires"] = []
    config["pinout"]["tails"] = []

    rows = attach_links(_document(config))["connections"]

    assert "Провод 0,35 синий: С1(splice) → С2(splice)" in _ends(rows)


def test_splice_sets_take_the_names_of_the_form_snapshot():
    state = {"S": {"wires": [{"idx": 4, "compId": "k1"}, {"idx": 5, "compId": "k2"}, {"idx": 6, "compId": "k3"},
                             {"idx": 7, "compId": "k4"}],
                   "splices": [{"id": "s1", "name": "Х-узел", "ends": [{"idx": 4, "unit": 0, "side": "B"},
                                                                       {"idx": 5, "unit": 0, "side": "B"},
                                                                       {"idx": 6, "unit": 0, "side": "A"}]}]}}
    config = _spliced(gen_state=state)
    config["ops"][2]["label"] = "Сростки Х-узел опрессовкой гильзой — 1 шт по 3 провода"

    (spliced,) = _sets(attach_links(_document(config)))

    assert spliced == {"name": "Х-узел", "size": 3, "ends": [
        {"side": "B", "wire": "Провод 0,35 красный", "color": "", "to": "X1:1"},
        {"side": "B", "wire": "Провод 0,35 чёрный", "color": "", "to": "X1:2"},
        {"side": "A", "wire": "Провод 0,35 синий", "color": "", "to": "X2:1"},
    ]}


def test_splice_sets_take_the_names_from_the_operation_label_without_a_snapshot():
    (spliced,) = _sets(attach_links(_document(_spliced())))
    assert spliced["name"] == "X9" and spliced["size"] == 3


def test_several_splice_groups_are_told_apart_by_their_branch_names():
    config = _spliced(gen_state={"S": {
        "wires": [{"idx": n, "compId": f"k{n}"} for n in range(4)],
        "splices": [{"id": "a", "name": "С1", "ends": [{"idx": 0, "unit": 0, "side": "B"}, {"idx": 1, "unit": 0, "side": "B"},
                                                      {"idx": 2, "unit": 0, "side": "A"}]},
                    {"id": "b", "name": "С2", "ends": [{"idx": 3, "unit": 0, "side": "B"}, {"idx": 2, "unit": 0, "side": "B"}]}]}})
    config["pinout"]["splices"].append([{"pos": 3, "unit": 0, "side": "B"}, {"pos": 2, "unit": 0, "side": "B"}])
    config["pinout"]["tails"] = []
    config["pinout"]["ends"][1]["wires"] = []
    config["ops"][2:] = [{"type": "splice", "opKey": "splice1", "units": 1, "branch": "С1", "label": "Сростки С1 — 1 шт по 3 провода"},
                         {"type": "splice", "opKey": "splice2", "units": 1, "branch": "С2", "label": "Сростки С2 — 1 шт по 2 провода"}]
    document = _document(config, {"type": "splice", "opKey": "splice1", "fields": {}},
                         {"type": "splice", "opKey": "splice2", "fields": {}})

    first, second = (op["fields"]["spliceSets"] for op in attach_links(document)["operations"])

    assert [item["name"] for item in first] == ["С1"] and [item["name"] for item in second] == ["С2"]
    assert second[0]["ends"] == [{"side": "B", "wire": "Провод 0,35 белый", "color": "", "to": "X1:3"},
                                 {"side": "B", "wire": "Провод 0,35 синий", "color": "", "to": "С1"}]


def test_splices_given_only_by_count_keep_no_key():
    config = {"tab": "complex", "wires": [RED, BLACK],
              "ops": [{"type": "splice", "opKey": "splice", "units": 2, "label": "Сростки X10, X9 опрессовкой гильзой — 2 шт по 3, 4 провода"}]}
    document = attach_links(_document(config))
    assert _sets(document) is None and "connections" not in document


def test_a_label_that_names_other_splices_than_the_pinout_has_is_not_guessed():
    config = _spliced()
    config["ops"][2]["label"] = "Сростки X9, X10 опрессовкой гильзой — 2 шт по 3 провода"
    config["ops"][2]["units"] = 2
    document = attach_links(_document(config))
    assert _sets(document) is None
    # The rows still go to the splice, under its ordinal name.
    assert "Провод 0,35 красный: А1:1 → С1(splice)" in _ends(document["connections"])


def test_topology_v1_splices_come_from_the_physical_segments():
    def pin(idx, side, pin_no, label):
        return {"end": {"idx": idx, "unit": 0, "side": side}, "kind": "pin", "epId": f"e-{label}", "pin": pin_no,
                "conn": "SMP-02V-BC", "label": label}

    def splice(idx, side):
        return {"end": {"idx": idx, "unit": 0, "side": side}, "kind": "splice", "spliceId": "s1", "label": "С1"}

    config = {"tab": "complex", "topologyVersion": 1, "wires": [{**RED, "idx": 0}, {**BLACK, "idx": 1}],
              "physicalConnections": [{"idx": 0, "unit": 0, "wire": RED["art"], "from": pin(0, "A", 1, "X1"), "to": splice(0, "B")},
                                      {"idx": 1, "unit": 0, "wire": BLACK["art"], "from": splice(1, "A"),
                                       "to": {"end": {"idx": 1, "unit": 0, "side": "B"}, "kind": "free"}}],
              "ops": [{"type": "splice", "opKey": "splice", "units": 1, "spliceIds": ["s1"], "label": "Сростки С1 — 1 шт по 2 провода"}]}
    built = {"connections": [{"stored": True}]}
    document = attach_links({**_document(config), **built})

    assert document["connections"] == [{"stored": True}]
    assert _sets(document) == [{"name": "С1", "size": 2, "ends": [
        {"side": "B", "wire": RED["art"], "color": "", "to": "X1:1"},
        {"side": "A", "wire": BLACK["art"], "color": "", "to": "хвост"},
    ]}]


def test_a_stored_table_gets_only_the_splice_and_tail_rows_appended():
    stored = [{"wire": "старый", "from": {"end": "А1", "conn": "SMP-03V-BC", "label": "X1", "pin": 1},
               "to": {"end": "В1", "conn": "SMR-02V-B", "label": "X2", "pin": 1}}]
    kept = deepcopy(stored)
    document = {**_document(_spliced()), "connections": stored}

    rows = attach_links(document)["connections"]

    assert rows[:1] == kept and document["connections"] == kept  # the stored row first, byte-identical, not changed
    # А1:1 and В1:1 already have their stored row: those cores are left alone; the others' rows are appended.
    assert _ends(rows[1:]) == [
        "Провод 0,35 чёрный: А1:2 → X9(splice)",
        "Провод 0,35 белый: А1:3 → хвост(free)",
    ]


def test_a_stored_table_without_splices_or_tails_stays_as_it_is():
    config = json.loads((FIXTURES / "generator_713k4_config.json").read_text(encoding="utf-8"))
    document = build_etk(config, [])
    assert attach_links(document)["connections"] == document["connections"]


def test_appended_rows_respect_hand_edits():
    stored = [{"wire": "корпус", "from": {"end": "А9", "pin": 9}, "to": {"end": "корпус", "pin": 1}}]
    edited_splice = {"type": "splice", "opKey": "splice", "fields": {}, "edited": {"at": "12.12.2026 10:00", "by": "т"}}
    document = {**_document(_spliced(), edited_splice), "connections": stored}
    assert _ends(attach_links(document)["connections"][1:]) == ["Провод 0,35 белый: А1:3 → хвост(free)"]


def test_reading_a_view_again_gives_the_same_view():
    for stored in (None, [{"wire": "старый", "from": {"end": "А1", "pin": 1}, "to": {"end": "В1", "pin": 1}}]):
        config = _spliced()
        config["pinout"]["splices"].append([{"pos": 3, "unit": 0, "side": "B"}, {"pos": 2, "unit": 0, "side": "B"}])
        config["pinout"]["ends"][1]["wires"] = []
        config["pinout"]["tails"] = []
        document = _document(config) if stored is None else {**_document(config), "connections": stored}
        once = attach_links(document)
        assert attach_links({**once, "connections": once["connections"]})["connections"] == once["connections"]


def test_hand_edited_operations_get_no_links():
    edited_splice = {"type": "splice", "opKey": "splice", "fields": {}, "edited": {"at": "12.12.2026 10:00", "by": "т"}}
    document = attach_links(_document(_spliced(), edited_splice))
    assert _sets(document) is None
    assert _ends(document["connections"]) == ["Провод 0,35 белый: А1:3 → хвост(free)"]

    connector = {"type": "insTerm", "opKey": "insTermA1", "code": "INS", "side": "A", "operation_key": "INS::op:insTermA1::A",
                 "fields": {}}
    document = attach_links(_document(_spliced(), {"type": "splice", "opKey": "splice", "fields": {}}, connector),
                            manual_keys=("INS::op:insTermA1::A",))
    assert _ends(document["connections"]) == ["Провод 0,35 синий: В1:1 → X9(splice)"]
    assert [end["to"] for end in _sets(document)[0]["ends"]] == ["", "", "X2:1"]


def test_the_given_document_is_never_changed():
    document = _document(_spliced())
    before = deepcopy(document)
    viewed = attach_links(document)
    assert document == before and viewed is not document and "connections" in viewed


def test_documents_without_a_generator_config_pass_as_they_are():
    for document in (None, {}, {"operations": []}, {"build_config": {"mode": "coax"}}, {"build_config": {"tab": "manual"}}):
        assert attach_links(document) is document


def test_a_config_the_reader_cannot_follow_never_breaks_the_read(monkeypatch):
    document = _document(_spliced())

    def broken(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(etk_links, "_Links", broken)
    assert served_document(document) is document
    garbage = _document({"tab": "complex", "wires": "x", "ops": [None, 3], "pinout": {"ends": [None, {"end": ""}],
                                                                                          "splices": [[{"pos": "a"}]]}})
    assert served_document(garbage) == garbage


def test_a_splice_row_never_reaches_the_builders_pin_links():
    """`_links` / PinoutLinks of the builder read `config.connections` and need a pin on both ends: a row with a splice
    end (as the view shows it) is dropped there, not read."""
    config = {"assemblyName": "Жгут", "partQty": 1, "wires": [RED],
              "ops": [{"type": "insTerm", "opKey": "insTermA1", "side": "A", "ep": {"connArt": "SMP-02V-BC"}, "wires": [RED]}],
              "connections": [{"wire": RED["art"], "from": {"end": "А1", "conn": "SMP-02V-BC", "label": "", "pin": 1},
                               "to": {"end": "С1", "kind": "splice", "label": "С1", "conn": ""}}]}
    assert "connections" not in build_etk(config, [])
