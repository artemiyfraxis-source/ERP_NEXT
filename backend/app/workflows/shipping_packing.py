"""Read the exact project KB catalog for Shipping without cross-module ORM imports in its domain."""

from sqlalchemy import select

from app.modules.techcards.kitset_infrastructure import KitExclusionRow, KitsetRow
from app.shared.project_number import normalize_project_number


def known_pack_items(uow, project: str) -> set[str]:
    return set(pack_item_details(uow, project))


def pack_item_details(uow, project: str) -> dict[str, dict[str, str]]:
    items = {}
    key = normalize_project_number(project)
    row = uow.session.scalar(select(KitsetRow).where(KitsetRow.project_key == key))
    if row is not None:
        # A КБ «снята с заказа» is not packed and has no addressee of its own.
        excluded = set(uow.session.scalars(select(KitExclusionRow.item_index).where(
            KitExclusionRow.project_key == key, KitExclusionRow.restored_at.is_(None),
        )))
        items.update({str(item["index"]): {"name": str(item.get("name") or item["index"]), "unit": "шт", "customer": row.customer}
                      for item in row.assemblies if str(item["index"]).strip().upper() not in excluded})
    for good in uow.goods.for_project(project):
        items[good.item_index] = {"name": good.name, "unit": good.unit, "customer": good.customer}
    return items
