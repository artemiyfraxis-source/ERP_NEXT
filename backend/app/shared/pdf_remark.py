"""One sentence beside what is read of a PDF: some of its characters are not known (`pdf_text.undecoded_where` finds them). The
reading itself does not change; the person compares the numbers with the document."""

from __future__ import annotations

from .pdf_text import UNDECODED, undecoded_where


def undecoded_text(where: str) -> str:
    """«» — every character of the file is known."""
    return f"{UNDECODED} ({where}) — сверьте количества и цены с документом" if where else ""


def undecoded_remark(content: bytes) -> str:
    return undecoded_text(undecoded_where(content))
