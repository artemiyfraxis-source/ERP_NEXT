"""The check of one group of `pdf_font_cases` — the tests are split over three files, for CI gives a file to one worker."""

from __future__ import annotations

import json
from pathlib import Path

from app.shared.pdf_remark import undecoded_text
from app.shared.pdf_text import undecoded_pages
from tests.pdf_font_cases import group_files
from tests.pdf_readings import READERS, fingerprint, plain, read, remarks

GOLDEN = json.loads((Path(__file__).parent / "fixtures" / "pdf-font-matrix.json").read_text(encoding="utf-8"))


def read_as_on_main(group: str) -> None:
    other_fields, other_remark = [], []
    for name, content in group_files(group).items():
        *prints, said, pages = GOLDEN[name].split()
        if (",".join(map(str, undecoded_pages(content))) or "none") != pages:
            other_remark.append(name)
        sentence = undecoded_text(f"стр. {pages.replace(',', ', ')}")
        for reader, golden, had in zip(READERS, prints, said, strict=True):
            answer = plain(read(content, reader))
            if fingerprint(answer) != golden:
                other_fields.append(f"{name} | {reader}")
            if set(remarks(answer)) != ({sentence} if had == "+" else set()):
                other_remark.append(f"{name} | {reader}")
    assert (other_fields, other_remark) == ([], [])
