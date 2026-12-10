"""TC-N01: the generator restores the form of an issued ETK without a form snapshot and compares the config the form
builds with the stored one, minus what the server writes from the references on every build. That list lives in ONE
place shared with the frontend — `frontend/src/genEnrichedKeys.json` — and this test fails when an enricher of
`with_technology` starts writing a key the list does not drop (the restore would then report a false «не восстановлено»
on every production card)."""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
from typing import Any

from app.workflows.etk_inputs_backfill import _COAX_END_KEYS, _OPERATION_KEYS
from app.workflows.techcard_build import Refs, with_technology
from tests.workflows.test_techcard_build_refresh import _config, _refs

KEYS = json.loads((Path(__file__).resolve().parents[3] / "frontend" / "src" / "genEnrichedKeys.json").read_text(encoding="utf-8"))
TEMPLATE = "tpl-cut"
MACHINE = {"model": "EW-DEMO", "name": "Автомат демо", "inventory": "ОБ.900"}
DIAMETERS = ("outerDiameter", "conductorDiameter")


def _full_config() -> dict[str, Any]:
    """Every enricher has something to write: a crimp cut (terminal norm, linear timing, template equipment), marks
    (mark kit, shrink requirements), a shrink operation, a coax cut with a machine, a coax assembly with two ends."""
    config = _config()
    config["ops"][0]["templateId"] = TEMPLATE
    config["ops"] += [
        {"type": "heatTut", "opNum": "HEAT_TYT_short", "opKey": "heatTut", "tutArt": "ТУТ 4/2", "tutName": "ТУТ 4/2"},
        {"type": "coaxCut", "opNum": "CUT_COAX", "opKey": "coaxCut", "machine": dict(MACHINE)},
    ]
    config["coax"]["sideB"]["wire"] = "RG-316"
    return config


def _full_refs() -> Refs:
    base = _refs()
    return Refs(**{
        **base.__dict__,
        "equipment_models": ({"id": "m1", "article": "EW-DEMO", "name": "Автомат новый", "role": "", "display": "",
                              "inventory_numbers": ("ОБ.900",)},),
        "template_tools": ({"template_id": TEMPLATE, "model_id": "m1", "tool_name": "EW-DEMO | Автомат демо",
                            "inventory_number": "ОБ.900", "position": 1},),
    })


def _written(raw: Any, enriched: Any, path: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    """Paths (list positions as ints) of every value the enrichment added or changed."""
    if raw == enriched:
        return []
    if isinstance(raw, dict) and isinstance(enriched, dict):
        return [found for key in enriched if raw.get(key) != enriched.get(key)
                for found in (_written(raw[key], enriched[key], (*path, key)) if key in raw else [(*path, key)])]
    if isinstance(raw, list) and isinstance(enriched, list) and len(raw) == len(enriched):
        return [found for index, (a, b) in enumerate(zip(raw, enriched)) for found in _written(a, b, (*path, index))]
    return [path]


def _dropped_by_the_client(path: tuple[Any, ...], raw: dict[str, Any], owned: dict[str, Any]) -> bool:
    match path:
        case (key,) if key in KEYS["top"]:
            return True
        case ("ops", int(), key, *_) if key in KEYS["op"]:
            return True
        case ("ops", int(index), key) if key in KEYS["opWhenBuildHasNone"]:
            return key not in raw["ops"][index]  # the client drops it only where the generator wrote none
        case ("ops", int(), "machine", key) if key in KEYS["opMachine"]:
            return True
        case ("coax", key, *_) if key in KEYS["coax"]:
            return True
        case ("coax", "sideA" | "sideB", key) if key in KEYS["coaxEnd"]:
            return True
        case ("wires", int(), name) | ("ops", int(), "wires", int(), name) if name in DIAMETERS:
            return "/".join(map(str, path)) in owned  # recorded in `refOwned`: the client drops it while it is that value
    return False


def test_every_key_the_enrichers_write_is_one_the_restore_drops():
    raw = _full_config()
    enriched, stamp = with_technology(deepcopy(raw), refs=_full_refs())
    assert stamp is not None
    written = _written(raw, enriched)
    # The fixture exercises every enricher (a new enricher needs a case here too).
    heads = {path[2] if path[0] == "ops" and len(path) > 2 else path[1] if path[0] == "coax" else path[0] for path in written}
    assert {"terminalNorm", "markKit", "linearTiming", "equipmentTools", "shrinkRequirements", "machine", "vswrNorm",
            "sideA", "refOwned"} <= heads, heads
    stray = [path for path in written if not _dropped_by_the_client(path, raw, enriched.get("refOwned") or {})]
    assert stray == [], f"enricher keys missing from frontend/src/genEnrichedKeys.json: {stray}"


def test_the_list_covers_what_the_backfill_strips():
    assert set(_OPERATION_KEYS) <= set(KEYS["op"])
    assert set(_COAX_END_KEYS) <= set(KEYS["coaxEnd"])
