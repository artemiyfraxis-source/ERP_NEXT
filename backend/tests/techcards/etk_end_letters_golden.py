"""The golden of cards WITHOUT `endLetters` (`fixtures/etk-end-letters-golden.json`, review #1568): its cases and the digest.

Only `build_etk` and the bundled libraries are imported, so the file runs on main's code as it was before the end-letters
change. Re-take the digests ONLY from there, never from the branch under test (the digests prove the branch equals main):
    git worktree add ../etk-golden <main SHA before the change>
    copy this file and fixtures/etk-end-letters-golden.json into its backend/tests/techcards/
    cd ../etk-golden/backend && .venv/Scripts/python -m tests.techcards.etk_end_letters_golden
and copy the fixture back; review the diff of the digests."""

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


def retake() -> None:
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    for case in data["cases"]:
        config, cards, kwargs = case_input(case)
        case["sha256"] = digest(build_etk(config, cards, **kwargs))
    with FIXTURE.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, ensure_ascii=False, separators=(",", ":"))
        handle.write("\n")


if __name__ == "__main__":
    retake()
