"""What ONE wire gets from every row of the repository's БД.ТЕР, for every wire of its БД.ПРОВ (`backend/data/reference-mirror`): each
article asked as the base writes it and, where it has a sign between two digits, with the other sign («НВИ 2.5-4», «НВИ 2,5-4»).

The snapshot `fixtures/one_wire_norms_main.tsv` is what the code of main answers; `test_one_wire_norms.py` compares ours with it. Made so
(the file runs with the code of either branch):

    git archive origin/main backend | tar -x -C <folder>
    cd <folder>/backend && PYTHONPATH=. python -X utf8 <repository>/backend/tests/references/one_wire_norms.py <repository>/backend/tests/references/fixtures/one_wire_norms_main.tsv
"""

from __future__ import annotations

from inspect import signature
from pathlib import Path
import re
import sys

from app.modules.references import technology
from app.modules.references.load_mirror import BUNDLED_MIRROR

# Everything the lookup says of the wire's own section, then what the operation prints.
OF_THE_WIRE = ("crimp_height", "pull_force", "applicator", "range_only", "found", "height_from", "height_thinner", "pull_calculated", "pull_maker", "pull_own_awg")
PRINTED = ("crimp_height", "pull_force", "applicator")
Norm = tuple[str, ...]


def _mirror(name: str) -> str:
    return (Path(BUNDLED_MIRROR) / name).read_text(encoding="utf-8-sig")


def wires() -> dict[str, technology.WireSection]:
    """The sizes of the wires of БД.ПРОВ from the thinnest, as a card reads them: by the name, else by the row
    (`techcard_build._enrich_side`). Wires of one AWG and one section are one here: the lookup knows no more of them."""
    table = technology.parse_spr_kab_tsv(_mirror("СПР.КАБ.tsv"))["kab_awg"]
    gost = technology.gost_awg_from_wire_table(dict(zip(table["header"], row)) for row in table["rows"])
    headers, *rows = technology.parse_mirror_rows(_mirror("БД.ПРОВ.tsv"))
    sizes = {}
    for row in rows:
        fields = dict(zip(headers, row))
        section = technology.wire_section(fields.get("Марка") or "", gost)
        section = section if section.label else technology.row_wire_section(fields, gost)
        mm2 = format(section.mm2.normalize(), "f").replace(".", ",") if section.mm2 else "—"
        sizes[f"{section.awg or '—'} AWG {mm2} мм²"] = section
    return dict(sorted(sizes.items(), key=lambda item: (item[1].mm2, -item[1].awg)))


def terminals() -> tuple[technology.TerminalRecord, ...]:
    headers, records = technology.sheet_snapshot_records("ter", technology.parse_mirror_rows(_mirror("БД.ТЕР.tsv")))
    snapshot = technology.import_supplymap_snapshot({
        "meta": {"schemaVersion": technology.TECH_SNAPSHOT_SCHEMA_VERSION, "columnHeadersByTab": {"ter": headers}}, "records": records})
    return tuple(technology.TerminalRecord.from_fields(record.fields) for record in snapshot.records)


def other_sign(article: str) -> str:
    """«НВИ 2.5-4» → «НВИ 2,5-4» and back; "" — it has no sign between two digits."""
    turned = re.sub(r"(?<=\d)[.,](?=\d)", lambda sign: "." if sign[0] == "," else ",", article)
    return turned if turned != article else ""


def one_wire_norms(**asked: bool) -> dict[tuple[str, str], Norm]:
    """(article asked, size of a wire of БД.ПРОВ) → its norm. `together=True` — of two wires of the size in one contact."""
    rows, sizes, norms = terminals(), wires(), {}
    # A crimp of one wire asks so (`techcard_build._enrich_side`); the code of main does not know the word.
    asked = asked or ({"any_sign": True} if "any_sign" in signature(technology.resolve_terminal).parameters else {})
    stored = list(dict.fromkeys(row.article for row in rows if row.article))
    for article in [*stored, *filter(None, map(other_sign, stored))]:
        for name, section in sizes.items():
            result = technology.resolve_terminal(rows, article, (section,), **asked)
            [wire] = result.by_section or [None]
            said = [getattr(wire, field, "") for field in OF_THE_WIRE] + [getattr(result, field) for field in PRINTED]
            norms[article, name] = tuple(value if isinstance(value, str) else str(int(value)) if value else "" for value in said)
    return norms


def _runs(numbers: list[int]) -> str:
    """1, 2, 3, 7 → «1-3,7»."""
    runs: list[list[int]] = []
    for number in numbers:
        if runs and number == runs[-1][1] + 1:
            runs[-1][1] = number
        else:
            runs.append([number, number])
    return ",".join(str(low) if low == high else f"{low}-{high}" for low, high in runs)


def write(path: Path, norms: dict[tuple[str, str], Norm]) -> None:
    """A line per article and answer; the wires that get it — by their numbers in the list on top."""
    order = {name: number for number, name in enumerate(dict.fromkeys(name for _article, name in norms), 1)}
    of: dict[tuple[str, Norm], list[int]] = {}
    for (article, name), norm in norms.items():
        of.setdefault((article, norm), []).append(order[name])
    cell = lambda text: text.replace("\\", "\\\\").replace("\n", "\\n").replace("\t", "\\t")  # noqa: E731
    lines = [f"# {number}\t{name}" for name, number in order.items()] + ["\t".join(("article", "wires", *OF_THE_WIRE, *(f"printed {name}" for name in PRINTED)))]
    lines += ["\t".join((cell(article), _runs(numbers), *map(cell, norm))) for (article, norm), numbers in of.items()]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def read(path: Path) -> dict[tuple[str, str], Norm]:
    lines = [line.split("\t") for line in path.read_text(encoding="utf-8").splitlines()]
    order = {int(first[2:]): name for first, name, *_ in lines if first.startswith("# ")}
    norms = {}
    for article, runs, *norm in lines[len(order) + 1:]:
        article, *norm = (re.sub(r"\\(.)", lambda mark: {"n": "\n", "t": "\t"}.get(mark[1], mark[1]), text) for text in (article, *norm))
        for run in runs.split(","):
            low, _dash, high = run.partition("-")
            for number in range(int(low), int(high or low) + 1):
                norms[article, order[number]] = tuple(norm)
    return norms


if __name__ == "__main__":
    write(Path(sys.argv[1]), one_wire_norms())
