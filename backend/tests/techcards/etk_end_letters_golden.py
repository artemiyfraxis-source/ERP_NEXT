"""The golden of cards WITHOUT `endLetters` (`fixtures/etk-end-letters-golden.json`, review #1568): its cases and the digest.

Only `build_etk` and the bundled libraries are imported, so the file runs on main's code as it was before the end-letters
change. Re-take the digests ONLY from there, never from the branch under test (the digests prove the branch equals main):
    git worktree add ../etk-golden <main SHA before the change>
    copy this file and both fixtures (etk-end-letters-golden.json, template-write-back-main.json) into its backend/tests/techcards/
    cd ../etk-golden/backend && .venv/Scripts/python -m tests.techcards.etk_end_letters_golden
and copy the fixtures back; review the diff of the digests.
An INTENDED change of the texts (29.12.2026, the end in the result names) re-takes only the digests it moves, after the
documents of main and of the branch were compared path by path; say it in the fixture's `_comment`."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
from typing import Any

from app.modules.techcards.etk_builder import build_etk
from app.modules.techcards.operation_cards import parse_operation_library

ROOT = Path(__file__).resolve().parents[3]
FIXTURE = Path(__file__).parent / "fixtures" / "etk-end-letters-golden.json"
_LIBRARIES = [json.loads((ROOT / "backend" / "data" / name).read_text(encoding="utf-8"))["templates"]
              for name in ("techcard-library.json", "techcard-library-erp.json")]
BUNDLED = tuple(parse_operation_library(_LIBRARIES[0] + _LIBRARIES[1]))
_BY_CODE = {card.code: card for card in BUNDLED}


def cases() -> list[dict[str, Any]]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["cases"]


def case_input(case: dict[str, Any]) -> tuple[dict[str, Any], list[Any], dict[str, Any]]:
    """(config, cards, kwargs) of a case: `ref` — a config in a repo fixture file (path, then keys); `cards` — «library»
    (both bundled libraries) or library codes (a dict — that card with those fields replaced)."""
    if "ref" in case:
        value: Any = json.loads((ROOT / case["ref"][0]).read_text(encoding="utf-8"))
        for key in case["ref"][1:]:
            value = value[key]
        config = deepcopy(value)
    else:
        config = deepcopy(case["config"])
    if case["cards"] == "library":
        cards = list(BUNDLED)
    else:
        cards = [_BY_CODE[item] if isinstance(item, str) else replace(_BY_CODE[item["lib"]], **{
            key: value for key, value in item.items() if key != "lib"}) for item in case["cards"]]
    return config, cards, dict(case.get("kwargs") or {})


def digest(document: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(document, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()


# ── «Сохранить также в шаблон» from a card without `endLetters`: what main stores for the same edit (round 4, item 5) ──

WRITE_BACK = Path(__file__).parent / "fixtures" / "template-write-back-main.json"
CONFIG = json.loads((Path(__file__).parent / "generator_713k4_config.json").read_text(encoding="utf-8"))


def _coax(code: str, **op: Any) -> dict[str, Any]:
    template = _BY_CODE[code]
    return {"mode": "coax", "partQty": 1, "coax": {"cableArt": "RG-316", "sideA": {"article": "MMCX-male"}, "sideB": {
        "article": "N-male"}}, "ops": [{"templateId": template.source_id, **op}]}


def _applicator() -> dict[str, Any]:
    config = deepcopy(CONFIG)
    config["ops"][0]["terminalNorm"] = {"applicator": "A19"}
    return config


def write_back_configs() -> dict[str, tuple[dict[str, Any], str]]:
    """Real templates of the bundled libraries: {case: (config, code)} — with an applicator, a chosen machine, a HEX."""
    machine = {"model": "BZW-50X", "inventory": "ОБ.777", "name": "Станок"}
    return {
        "cut+crimp": (_applicator(), "CUT_WIRE+1crimp"), "cut+2 crimps": (CONFIG, "CUT_WIRE+2crimp"),
        "tails": (CONFIG, "CUT_WIRE+2strip+tin"), "heat": (CONFIG, "HEAT_TTK_short"),
        "coax cut": (_coax("CUT_COAX+2strip", type="coaxCut", opKey="coaxCutStrip", stripSides=["A", "B"], machine=machine), "CUT_COAX+2strip"),
        "coax sleeve": (_coax("PRS_SLEEVE_coax", type="coaxShield", opKey="coaxShield", units=2), "PRS_SLEEVE_coax"),
    }


_STEP = ("kind", "text", "tolerance")
_TOOL = ("section", "name", "inventory_number", "program", "parameters", "norm", "unit")


def write_back_edits(card: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """One edit of the card a technologist sees: {edit: the card as sent}."""
    steps = [{key: step[key] for key in ("number", *_STEP)} for step in card["steps"]]
    tools = [{key: tool[key] for key in ("number", *_TOOL)} for tool in card["tooling"]]
    middle = len(steps) // 2
    text, tolerance, parameters = deepcopy(steps), deepcopy(steps), deepcopy(tools)
    text[middle]["text"] += " Проверить на просвет."
    tolerance[middle]["tolerance"] = "±7 мм"
    parameters[0]["parameters"] = "правка технолога"
    new_step = {"number": "", "kind": "Операция", "text": "Новый шаг технолога.", "tolerance": "±9 мм"}
    new_tool = {**{key: "" for key in ("number", *_TOOL)}, "section": "Инструмент", "name": "Новый инструмент технолога"}
    return {name: {**card, "steps": steps, "tooling": tools, **edit} for name, edit in {
        "nothing": {}, "step text": {"steps": text}, "step tolerance": {"steps": tolerance},
        "step removed": {"steps": steps[:middle] + steps[middle + 1:]}, "step added": {"steps": [*steps[:middle], new_step, *steps[middle:]]},
        "tool parameters": {"tooling": parameters}, "tool removed": {"tooling": tools[1:]}, "tool added": {"tooling": [new_tool, *tools]},
    }.items()}


def _stored(lines: list[dict[str, Any]], own: list[Any], shown: list[dict[str, Any]], keys: tuple[str, ...]) -> list[Any]:
    """The stored lines by where each came from: «T3» — line 3 of the template as it is, «S5» — line 5 as the card shows it
    for this product, else {column: value}."""
    plain = lambda value: "" if str(value or "").strip() in ("-", "—") else str(value or "").strip()
    row = lambda line: tuple(plain(line[key] if isinstance(line, dict) else getattr(line, key)) for key in keys)
    sources = [(mark, [row(line) for line in items]) for mark, items in (("T", own), ("S", shown))]
    return [next((f"{mark}{rows.index(row(line))}" for mark, rows in sources if row(line) in rows), dict(zip(keys, row(line)))) for line in lines]


def write_back() -> dict[str, dict[str, dict[str, list[Any]]]]:
    from app.modules.techcards.etk_live import fresh_card, template_record
    from app.modules.techcards.project_cards import operation_key
    result: dict[str, dict[str, dict[str, list[Any]]]] = {}
    for name, (config, code) in write_back_configs().items():
        document = build_etk(deepcopy(config), BUNDLED)
        operation = next(op for op in document["operations"] if op["code"] == code)
        template, filled, card = _BY_CODE[code], fresh_card(document, operation_key(operation), BUNDLED), operation["card"]
        result[name] = {}
        for edit, sent in write_back_edits(card).items():
            try:
                record = template_record(template, filled, sent)
            except ValueError as refused:  # main refused nothing
                result[name][edit] = {"refused": [str(refused)]}
                continue
            result[name][edit] = {"steps": _stored(record["steps"], list(template.steps), card["steps"], _STEP),
                                  "tooling": _stored(record["tooling"], list(template.tooling), card["tooling"], _TOOL)}
    return result


def retake() -> None:
    WRITE_BACK.write_text(json.dumps(write_back(), ensure_ascii=False, indent=1).replace("\n     ", " ") + "\n", encoding="utf-8", newline="\n")
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    for case in data["cases"]:
        config, cards, kwargs = case_input(case)
        case["sha256"] = digest(build_etk(config, cards, **kwargs))
    with FIXTURE.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, ensure_ascii=False, separators=(",", ":"))
        handle.write("\n")


if __name__ == "__main__":
    retake()
