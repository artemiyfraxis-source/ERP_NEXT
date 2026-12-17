"""PDF «Карточка организации» for supplier RFQ letters (legal / bank-facing requisites).

Built from purchasing `letter_requisites` plus the shared Fraxis letterhead lines (ИНН/КПП/ОГРН,
address, phones, mail). ERP does not send mail itself — the buyer downloads this PDF and attaches
it; the letter body says the card is enclosed (same wording as procurement supplier-request letters).
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.shared.fraxis_document import COMPANY, REQUISITES, FraxisPdf

from . import settings as purchasing_settings


def render_company_card(requisites: str | None = None) -> bytes:
    """A4 Fraxis sheet: company name, letter_requisites lines, then letterhead contacts."""
    lines = [row.strip() for row in (requisites or "").splitlines() if row.strip()]
    if not lines:
        lines = [row.strip() for row in str(purchasing_settings.DEFAULT_REQUISITES).splitlines() if row.strip()]
    pdf = FraxisPdf(form="Карточка организации", created=datetime(2026, 1, 1, tzinfo=timezone.utc))
    pdf.set_title("Карточка организации")
    pdf.top("Карточка организации", "Company details", COMPANY)
    pdf.section("Реквизиты покупателя")
    pdf.paragraph(COMPANY, bold=True)
    for line in lines:
        pdf.paragraph(line)
    pdf.section("Контакты")
    for line in REQUISITES:
        pdf.paragraph(line)
    pdf.note(
        "Файл прикладывается к каждому исходящему запросу КП поставщику. "
        "Полные банковские реквизиты для оплаты счёта — по запросу или в договоре."
    )
    return bytes(pdf.output())
