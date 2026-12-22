"""RQ-16 (21.12.2026): every writer of requests passes the rules CHECK 0268 holds (planned date ≥ deadline, prices ≥ 0)
in the domain first (`check_storable` in `create_request_batch`) — the techcard's calc requests, «Заказать недостающее»
and the Roller_Buyer import. «Состав ЗКП» → materialize: `tests/procurement/test_composition_materialize.py`."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.main import app
from app.modules.requests.domain import RequestDraft, ValidationError, check_storable
from app.modules.requests.infrastructure import RequestRow
from app.shared.http_auth import authenticated_principal
from tests.procurement.test_backorder_flow import db  # noqa: F401 — fixture
from tests.techcards.test_kitset_api import _load, _principal, kitset_api  # noqa: F401 — fixture
from tests.workflows import test_kitset_requests_to_procurement as kitset_calc
from tests.workflows.test_rb_procurement_import import _flow, _reference, erp, snapshot  # noqa: F401 — fixtures


def _rows_obey_the_checks(sessions):
    with sessions() as session:
        rows = session.scalars(select(RequestRow)).all()
    assert rows
    for row in rows:
        assert row.planned_date >= row.procurement_deadline, row.legacy_id
        assert (row.price is None or row.price >= 0) and (row.price_with_vat is None or row.price_with_vat >= 0)
        assert row.legacy_unchecked is False


def test_check_storable_names_the_broken_rule():
    draft = RequestDraft(
        purpose="RND", delivery_point=None, name="Провод", item_type=None, quantity=Decimal("1"), unit="м",
        quality_document=None, procurement_deadline=date(2027, 2, 1), planned_date=date(2026, 12, 22),
    )
    with pytest.raises(ValidationError, match="плановая дата 22.12.2026 раньше срока закупки 01.02.2027"):
        check_storable(draft)
    with pytest.raises(ValidationError, match="Цена с НДС не может быть отрицательной"):
        check_storable(RequestDraft(**{**draft.__dict__, "planned_date": date(2027, 2, 1),
                                       "price_with_vat": Decimal("-1")}))


def test_techcard_calc_requests_obey_the_checks(db):  # noqa: F811
    kitset_calc.kitset_requests(db)
    _rows_obey_the_checks(db.sessions)


def test_techcard_calc_with_a_negative_price_is_refused_whole_before_the_database(db, monkeypatch):  # noqa: F811
    monkeypatch.setattr(kitset_calc, "ZPK", [kitset_calc.ZPK[0], kitset_calc.ZPK[1],
                                             ["2", "Кабель", "РК-50", "2", "-5", "-6", "", ""]])
    with pytest.raises(ValidationError, match="Позиция 2: Цена не может быть отрицательной"):
        kitset_calc.kitset_requests(db)
    with db.sessions() as session:
        assert session.scalar(select(func.count()).select_from(RequestRow)) == 0


def test_order_missing_requests_obey_the_checks(kitset_api):  # noqa: F811
    client, _lot = kitset_api
    app.dependency_overrides[authenticated_principal] = _principal({"projects": "edit", "newrequest": "edit"})
    assert _load(client, deadline="2026-10-20").status_code == 200
    assert client.post("/api/techcards/kitsets/708К.4/order-missing", json={}).status_code == 200
    with app.state.uow_factory() as uow:
        filed = [row for row in uow.requests.recent(100) if row.creation_key.startswith("kitset-missing:")]
    assert filed and all(row.planned_date >= row.procurement_deadline for row in filed)


def test_roller_buyer_import_requests_obey_the_checks(erp, snapshot):  # noqa: F811
    _reference(erp, snapshot)
    _flow(erp, snapshot)
    _rows_obey_the_checks(erp)
