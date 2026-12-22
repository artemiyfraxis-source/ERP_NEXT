"""The golden of cards WITHOUT `endLetters` (`fixtures/etk-end-letters-golden.json`, review #1568): its cases and the digest.

Only `build_etk` and the bundled libraries are imported, so the file runs on main's code as it was before the end-letters
change. Re-take the digests ONLY from there, never from the branch under test (the digests prove the branch equals main):
    git worktree add ../etk-golden <main SHA before the change>
    copy this file and both fixtures (etk-end-letters-golden.json, template-write-back-main.json) into its backend/tests/techcards/
    cd ../etk-golden/backend && .venv/Scripts/python -m tests.techcards.etk_end_letters_golden
and copy the fixtures back; review the diff of the digests."""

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


def write_back_configs() -> dict[str, tuple[dict[str, Any], str]]:
    """Real templates of the bundled libraries: {case: (config, code)}."""
    return {
        "cut+crimp": (CONFIG, "CUT_WIRE+1crimp"), "cut+2 crimps": (CONFIG, "CUT_WIRE+2crimp"),
        "tails": (CONFIG, "CUT_WIRE+2strip+tin"), "heat": (CONFIG, "HEAT_TTK_short"),
        "coax cut": (_coax("CUT_COAX+2strip", type="coaxCut", opKey="coaxCutStrip", stripSides=["A", "B"]), "CUT_COAX+2strip"),
        "coax sleeve": (_coax("PRS_SLEEVE_coax", type="coaxShield", opKey="coaxShield", units=2), "PRS_SLEEVE_coax"),
    }


def write_back_edits(steps: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """The edits of the steps a card shows: {edit: the steps as sent}."""
    shown = [{key: step[key] for key in ("number", "kind", "text", "tolerance")} for step in steps]
    middle = len(shown) // 2
    text, tolerance = deepcopy(shown), deepcopy(shown)
    text[middle]["text"] += " Проверить на просвет."
    tolerance[middle]["tolerance"] = "±7 мм"
    new = {"number": "", "kind": "Операция", "text": "Новый шаг технолога.", "tolerance": "±9 мм"}
    return {"text": text, "tolerance": tolerance, "removed": shown[:middle] + shown[middle + 1:],
            "added": [*shown[:middle], new, *shown[middle:]]}


def stored_steps(record: dict[str, Any], template: Any, shown: list[dict[str, Any]]) -> list[list[str]]:
    """The stored steps, each [text, tolerance] told by where it comes from: «T3» — the template's step 3 as it is,
    «S5» — the card's step 5 as this product shows it, else the words themselves."""
    def source(value: Any, key: str) -> str:
        text = str(value or "").strip()
        for mark, items in (("T", [getattr(step, key) for step in template.steps]), ("S", [step[key] for step in shown])):
            if (place := next((index for index, item in enumerate(items) if str(item or "").strip() == text), None)) is not None:
                return f"{mark}{place}"
        return text
    return [[source(step["text"], "text"), source(step["tolerance"], "tolerance")] for step in record["steps"]]


def write_back() -> dict[str, dict[str, list[list[str]]]]:
    from app.modules.techcards.etk_live import fresh_card, template_record
    from app.modules.techcards.project_cards import operation_key
    result: dict[str, dict[str, list[list[str]]]] = {}
    for name, (config, code) in write_back_configs().items():
        document = build_etk(deepcopy(config), BUNDLED)
        operation = next(op for op in document["operations"] if op["code"] == code)
        template, filled = _BY_CODE[code], fresh_card(document, operation_key(operation), BUNDLED)
        shown = operation["card"]["steps"]
        result[name] = {edit: stored_steps(template_record(template, filled, {**operation["card"], "steps": steps}), template, shown)
                        for edit, steps in write_back_edits(shown).items()}
    return result


def retake() -> None:
    WRITE_BACK.write_text(json.dumps(write_back(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    for case in data["cases"]:
        config, cards, kwargs = case_input(case)
        case["sha256"] = digest(build_etk(config, cards, **kwargs))
    with FIXTURE.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, ensure_ascii=False, separators=(",", ":"))
        handle.write("\n")


if __name__ == "__main__":
    retake()
