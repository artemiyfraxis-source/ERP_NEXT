"""The automatic refresh of issued ETKs is exempt from the issue-time checks (walkthrough 21.12.2026, L07): a card whose
stored generator input carries the screen's warnings — even one no reason covers (an operation without a card) — is
re-derived with the same warnings, gets its revision when a reference changes, and a card without them is untouched."""

from __future__ import annotations

from app.modules.techcards import etk_derive
from app.modules.techcards.etk_builder import FORM_WARNINGS_KEY, NOT_ACCEPTABLE, WORDING_KEY
from app.workflows.etk_refresh import run_refresh
from tests.references.test_load_mirror import sessions  # noqa: F401  (fixture)
from tests.workflows.test_etk_refresh import (  # noqa: F401  (fixture `base`)
    CONFIG, T1, _depths, _derive, _revisions, _row, _set_depth, _settle, _store, base,
)

WIRE = "• «RG316» (0.5 мм²) вне диапазона терминала A «SMA-C174P» (0.08–0.35 мм²)"
NO_CARD = f"Операция без карточки: «Пайка разъёма А1» не войдёт в ЭТК — заведите карточку операции ({NOT_ACCEPTABLE})"


def test_an_issued_card_with_an_open_not_acceptable_warning_still_gets_its_automatic_revision(base):  # noqa: F811
    inputs = {**CONFIG, FORM_WARNINGS_KEY: [WIRE, NO_CARD], WORDING_KEY: 1}  # a card built from now on
    document = _derive(base, config=inputs)
    assert document["warnings"][-2:] == [WIRE, NO_CARD]
    _store(base, document, inputs=inputs)
    _settle(base)  # the stored input gives the same document: nothing to issue

    _set_depth(base, "0,9")
    report = run_refresh(base, now=T1)

    assert report.count("revised") == 1, report.text()
    row = _row(base)
    assert row.revision == 2 and "0,9" in _depths(row.document)
    assert row.document["warnings"][-2:] == [WIRE, NO_CARD]  # the same decisions stay asked, nothing new
    assert NO_CARD in etk_derive.open_warnings(row.document)  # open, and the refresh was not refused for it
    assert [item.revision for item in _revisions(base)] == [1, 2]


def test_an_issued_card_built_before_keeps_its_document(base):  # noqa: F811
    document = _derive(base)
    _store(base, document)

    report = run_refresh(base, now=T1, everything=True)

    assert report.count("revised", "refreshed") == 0, report.text()
    row = _row(base)
    assert row.document["warnings"] == document["warnings"] and row.revision == 1
    assert FORM_WARNINGS_KEY not in row.inputs and WORDING_KEY not in row.inputs  # absent, not empty: nothing to carry
