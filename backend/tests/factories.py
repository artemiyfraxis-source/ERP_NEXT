from uuid import NAMESPACE_URL, UUID, uuid5

from app.shared.identity import Actor as IdentityActor


def Actor(*, name: str, department: str, id: UUID | None = None) -> IdentityActor:
    """Deterministic identities for tests; production IDs come from Identity."""
    return IdentityActor(
        id=id or uuid5(NAMESPACE_URL, f"erp-test:{department}:{name}"),
        name=name,
        department=department,
    )


def browser_moment(value):
    """What the current page sends for a planned moment: shop wall time WITH its offset («2026-09-22T09:00+02:00»). A
    zone-less value is refused by the API (`app.shared.zoned_moment`)."""
    from datetime import datetime

    from app.shared.clock import shop_moment

    if value is None:
        return None
    return shop_moment(value if isinstance(value, datetime) else datetime.fromisoformat(value)).isoformat()
