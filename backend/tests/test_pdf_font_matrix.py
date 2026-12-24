"""Every kind of PDF font × every kind of its map × the page or a block of it × plain or encrypted with an empty password, the
ways a page uses its fonts and ordinary files — by every reader. The net under the readers of PDFs: whatever changes under
them (a library, a font table, a new reader), the fields and the remark «В файле есть знаки без расшифровки» stay.

The expectations are made by the code of `main` this test came to (`make_pdf_goldens.py`, how — in its header). A reading
changed on purpose later: run `python tests/make_pdf_goldens.py .` in `backend` on the changed code and commit the file with
the change — its `git diff` lists what is read otherwise. The command with `main`'s code then compares `main` with itself."""

from __future__ import annotations

import pytest

from tests.pdf_font_cases import CASES, SETUPS, group_files, groups
from tests.pdf_matrix import GOLDEN, read_as_on_main
from tests.pdf_readings import READERS

ELSEWHERE = ("TrueType", "Type0", "Type1")  # test_pdf_font_matrix_truetype.py, …_type0.py


@pytest.mark.parametrize("group", [group for group in groups() if not group.startswith(ELSEWHERE)])
def test_the_fields_and_the_remark_are_mains(group):
    read_as_on_main(group)


def test_every_cell_has_its_golden():
    assert {name for group in ("setups", "files") for name in group_files(group)} <= set(GOLDEN)
    with_remark = [name for name, line in GOLDEN.items() if not line.endswith(" none")]
    assert (len(CASES), len(SETUPS) * 2, len(GOLDEN) * len(READERS), len(with_remark)) == (1064, 46, 3351, 65)
