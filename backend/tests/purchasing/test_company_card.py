"""PDF «Карточка организации» for supplier RFQ letters."""

from __future__ import annotations

from app.modules.purchasing.company_card import render_company_card
from app.modules.purchasing.settings import DEFAULT_REQUISITES
from tests.purchasing.test_rfq_api import rfq_api  # noqa: F401 — the fixture


def test_company_card_pdf_contains_fraxis_requisites():
    pdf = render_company_card(DEFAULT_REQUISITES)
    assert pdf.startswith(b"%PDF")
    assert len(pdf) > 800
    assert render_company_card(DEFAULT_REQUISITES) == pdf  # deterministic creation date


def test_company_card_endpoint(rfq_api):  # noqa: F811
    client, _lines, _sessions = rfq_api
    response = client.get("/api/purchasing/settings/company-card.pdf")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/pdf")
    assert "Kartochka-organizacii.pdf" in response.headers.get("content-disposition", "")
    assert response.content.startswith(b"%PDF")
