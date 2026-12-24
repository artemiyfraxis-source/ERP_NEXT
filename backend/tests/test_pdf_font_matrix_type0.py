"""The Type0 and Type1 fonts of `test_pdf_font_matrix.py`."""

import pytest

from tests.pdf_font_cases import groups
from tests.pdf_matrix import read_as_on_main


@pytest.mark.parametrize("group", [group for group in groups() if group.startswith(("Type0", "Type1"))])
def test_the_fields_and_the_remark_are_mains(group):
    read_as_on_main(group)
