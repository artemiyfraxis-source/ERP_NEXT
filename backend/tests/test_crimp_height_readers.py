"""Every place of the backend that reads a crimp height, by name (coordinator 26.12.2026). A height that is not the maker's own carries its mark, and a number without it is an assumption passed off
as a norm: so whoever SHOWS a height takes the text from `app.shared.crimp_norm`, and whoever only compares or carries it stands here with the reason. A new reader fails this test until it is one of the
two. The screens have the same list — `frontend/src/crimpHeightReaders.test.ts`; what each output prints — `tests/workflows/test_crimp_height_shown.py`."""

from __future__ import annotations

import ast
from collections import Counter
import io
from pathlib import Path
import tokenize

APP = Path(__file__).resolve().parents[1] / "app"
FORMATTER = "shared/crimp_norm.py"
WORDS = {"crimpHeight", "crimp_height"}  # the field of a card, the column of the base, the key of an answer
CELL = "a cell of the base: the maker's own norms, nothing there is marked"
WITH_ITS_MARK = "carries the height and its mark side by side as data"
COMPARES = "compares or counts, shows nothing"
SHOWN = "takes the text from `crimp_norm`; the bare height is compared"
# (file, function) → how many times it names a height, and why it may
READERS = {
    ("modules/production/autoplan.py", "setup_key"): (2, SHOWN),
    ("modules/production/machine_queue.py", "crimp_rows"): (2, WITH_ITS_MARK),
    ("modules/references/api.py", "resolve_terminal_norm"): (4, WITH_ITS_MARK),
    ("modules/references/technology.py", "TerminalRecord"): (1, CELL), ("modules/references/technology.py", "from_fields"): (1, CELL), ("modules/references/technology.py", "_row_gap"): (1, CELL),
    ("modules/references/technology.py", "_nearest_table_height"): (1, CELL), ("modules/references/technology.py", "_single_section_pull"): (1, CELL), ("modules/references/technology.py", "_pull_of_shared"): (1, CELL),
    ("modules/references/technology.py", "_names_wires"): (1, CELL), ("modules/references/technology.py", "_shared_norm"): (4, CELL),
    ("modules/references/technology.py", "TerminalSectionResolution"): (1, WITH_ITS_MARK), ("modules/references/technology.py", "TerminalResolution"): (1, WITH_ITS_MARK),
    ("modules/references/technology.py", "__post_init__"): (2, WITH_ITS_MARK), ("modules/references/technology.py", "_calculated"): (1, WITH_ITS_MARK), ("modules/references/technology.py", "norm"): (1, WITH_ITS_MARK),
    ("modules/references/technology.py", "resolve_terminal"): (8, WITH_ITS_MARK),
    ("modules/techcards/etk_builder.py", "_fields"): (3, WITH_ITS_MARK), ("modules/techcards/etk_builder.py", "_crimp_ends"): (2, WITH_ITS_MARK), ("modules/techcards/etk_builder.py", "_resolve_card"): (4, SHOWN),
    ("modules/techcards/etk_derive.py", "<module>"): (1, "the Russian name of the field"), ("modules/techcards/etk_derive.py", "_param_changes"): (1, SHOWN), ("modules/techcards/etk_derive.py", "lines"): (1, COMPARES),
    ("modules/techcards/etk_fills.py", "<module>"): (2, "a made-up value to find the places of a template"),
    ("modules/techcards/harness_catalog.py", "_terminals"): (1, CELL),
    ("workflows/etk_content_probe.py", "_no_strip_silent"): (1, COMPARES), ("workflows/etk_content_probe.py", "_height_maker"): (1, COMPARES),
    ("workflows/etk_refresh.py", "reissue_preview"): (1, COMPARES),
    ("workflows/press_setup_check.py", "Required"): (1, WITH_ITS_MARK), ("workflows/press_setup_check.py", "required"): (3, WITH_ITS_MARK), ("workflows/press_setup_check.py", "check"): (7, SHOWN),
    ("workflows/techcard_build.py", "_enrich_side"): (4, WITH_ITS_MARK),
    ("workflows/terminal_crimp.py", "crimp_display"): (1, CELL), ("workflows/terminal_crimp.py", "_conductor_and_pull"): (3, CELL),
}


def _files() -> dict[str, str]:
    return {path.relative_to(APP).as_posix(): path.read_text(encoding="utf-8") for path in sorted(APP.rglob("*.py"))}


def _readers(name: str, source: str) -> Counter[tuple[str, str]]:
    functions = [node for node in ast.walk(ast.parse(source)) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
    spans = sorted(((node.lineno, node.end_lineno or node.lineno, node.name) for node in functions), key=lambda span: span[1] - span[0])
    found: Counter[tuple[str, str]] = Counter()
    for token in tokenize.generate_tokens(io.StringIO(source).readline):  # neither comments nor prose: a name, or a string that is nothing but the word
        if token.type in (tokenize.NAME, tokenize.STRING) and token.string.strip("\"'") in WORDS:
            found[name, next((where for first, last, where in spans if first <= token.start[0] <= last), "<module>")] += 1
    return found


def _is_height(value: ast.expr) -> bool:
    """`height`, `need.crimp_height`, `item["crimpHeight"]`, `fields.get("crimpHeight")` — and not what is counted of it, like the difference from a norm."""
    if isinstance(value, ast.Call):
        return isinstance(value.func, ast.Attribute) and value.func.attr == "get" and "height" in ast.unparse(value).lower()
    return isinstance(value, (ast.Name, ast.Attribute, ast.Subscript)) and "height" in ast.unparse(value).lower()


def test_every_reader_of_a_crimp_height_is_the_formatter_or_named_here_with_the_reason():
    found: Counter[tuple[str, str]] = Counter()
    for name, source in _files().items():
        if name != FORMATTER and any(word in source for word in WORDS):
            found += _readers(name, source)
    assert dict(found) == {place: count for place, (count, _why) in READERS.items()}


def test_no_reader_writes_millimetres_after_a_height_by_itself():
    """A height read into a variable of another name is shown past the list above: in the files of the readers nothing but the formatter puts «мм» after a height."""
    bare = []
    for name, source in _files().items():
        if name == FORMATTER or name not in {place for place, _function in READERS}:
            continue
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.JoinedStr):
                bare += [f"{name}:{node.lineno}" for value, after in zip(node.values, node.values[1:]) if isinstance(value, ast.FormattedValue) and _is_height(value.value)
                         and isinstance(after, ast.Constant) and str(after.value).startswith(" мм")]
    assert bare == []
