"""Public read port of the techcards module for other modules: the issued ЭТК of a project item.

Production shows the fitter the ЭТК of his operation without giving him the techcards section, so it reads
the card through this function and never touches the techcards infrastructure."""

import re
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from typing import Any
from uuid import UUID

from .application import UnitOfWork
from .connector_housings import attach_housings
from .etk_builder import attach_route, fill_generator_chain
from .etk_links import served_document
from .etk_live import live_document, load_templates
from .etk_parts import EtkLot, EtkLots, attach_parts
from .harness import application as harness
from .harness.application import HarnessNotFound
from .kitsets import Kitset, project_key
from .operation_cards import OperationCardTemplate
from .project_cards import ProjectTechcard, TechcardStatus

# The lots handed to the shop per (project, item index) as the ETK names them — the fulfillment read port
# (`app.workflows.etk_lots.IssuedKitLots`), one batched query for all the cards asked.
IssuedLots = Callable[[Sequence[tuple[str, str]]], Mapping[tuple[str, str], Sequence[EtkLot]]]


def _kb_key(value: object) -> str:
    return re.sub(r"[\s\-]+", "", str(value or "")).upper()


def _kitset_lots(kitset: Kitset | None, item_index: str) -> tuple[EtkLot, ...]:
    wanted = _kb_key(item_index)
    assembly = next((item for item in kitset.live_assemblies if _kb_key(item.index) == wanted), None) if kitset else None
    if assembly is None:
        return ()
    return tuple(
        EtkLot(article=component.article, name=component.name, grn=component.lot.grn, package=component.lot.package)
        for component in assembly.components if component.lot is not None and component.lot.grn.strip()
    )


def card_lots(uow: Any, cards: Sequence[ProjectTechcard], issued: IssuedLots | None = None) -> dict[UUID, EtkLots]:
    """Current ГРН bindings of each card's project + КБ: the «Состав» lots (one query for all the projects) and the
    lots issued to the shop (one query through `issued`). A card without a project or index gets none."""
    keys = list(dict.fromkeys(
        (card.project, card.item_index) for card in cards if card.project.strip() and card.item_index.strip()
    ))
    if not keys:
        return {}
    repository = getattr(uow, "kitsets", None)
    kitsets: Mapping[str, Kitset] = repository.for_projects([project for project, _ in keys]) if repository else {}
    handed = issued(keys) if issued is not None else {}
    asked = set(keys)
    return {
        card.id: EtkLots(
            issued=tuple(handed.get((card.project, card.item_index), ())),
            kitset=_kitset_lots(kitsets.get(project_key(card.project)), card.item_index),
        )
        for card in cards if (card.project, card.item_index) in asked
    }


def card_view(
    card: ProjectTechcard, identify: Callable[[str], str] | None = None, lots: EtkLots | None = None,
    templates: Sequence[OperationCardTemplate] = (), frozen: bool = False, revision_local: datetime | None = None,
) -> dict[str, Any]:
    """The card as the screens read it: the document enriched with parts (ГРН by the current `lots` bindings),
    housings and the route scheme; operation cards nobody edited by hand come from their `templates` as they are now
    (etk_live), each operation says where its card came from. `frozen` — the document is a stored revision: shown as
    it was issued, without the live templates. `revision_local` — the stamp of the card's current revision: who has no
    right to the revision journal (a fitter in «Мои задания») sees and prints the same date from it."""
    issued = card.status is TechcardStatus.ISSUED
    if frozen:
        document = card.document
    else:
        # An issued card never changes silently: its stored revision is shown, the labels read the stored stamps;
        # a template change reaches it as a revision (automatic or by hand). A draft follows its templates live.
        document = live_document(
            card.document, manual_keys=card.manual_operation_keys, templates=templates, built_at=card.updated_at,
            stored=issued)
    return {
        "id": str(card.id),
        "version": card.version,
        "project": card.project,
        "item_index": card.item_index,
        "product_name": card.product_name,
        "source_calculation": card.source_calculation,
        "deadline": card.deadline.isoformat() if card.deadline else None,
        "status": card.status.value,
        "revision": card.revision,
        "document": served_document(attach_route(attach_housings(attach_parts(fill_generator_chain(document), identify, lots))),
                                    card.manual_operation_keys),
        "manual_operation_keys": list(card.manual_operation_keys),
        "created_at": card.created_at.isoformat(),
        "updated_at": card.updated_at.isoformat(),
        "issued_at": card.issued_at.isoformat() if card.issued_at else None,
        "issued_local": card.issued_local.isoformat() if card.issued_local else None,
        "revision_local": revision_local.isoformat() if revision_local else None,
        "review_note": card.review_note or None,
    }


def card_views(
    uow: Any, cards: Sequence[ProjectTechcard], identify: Callable[[str], str] | None = None,
    issued: IssuedLots | None = None, frozen: bool = False,
) -> list[dict[str, Any]]:
    """`card_view` of several cards with their current ГРН bindings (`card_lots`) and the library templates their
    operations name read in one go."""
    lots = card_lots(uow, cards, issued) if cards else {}
    templates = load_templates(getattr(uow, "operation_cards", None), [card.document for card in cards])
    stamps = uow.techcards.revision_stamps(cards)
    return [card_view(card, identify, lots.get(card.id), templates, frozen, stamps.get(card.id)) for card in cards]


def served_snapshot(document: Mapping[str, Any] | None, manual_keys: Sequence[str] = ()) -> Mapping[str, Any] | None:
    """A stored document served as it is (a cutting group's frozen copy) with the read-time links of `etk_links` —
    both ends of every wire and the splice composition; the stored copy itself is never changed."""
    return served_document(document, manual_keys)


def _item_index(project: str, item: str) -> str:
    rest = str(item or "").strip()
    if project and rest.lower().startswith(project.lower()):
        rest = rest[len(project):]
    return rest.lstrip(". ").strip()


def saved_harness(uow: UnitOfWork, project: str, item: str) -> dict[str, Any]:
    """The saved harness drawing of the item, read-only and without the revision history, in the shape the editor
    reads it (`document`, `design`, `revision`, `version`, `warnings`; no drawing — `design: None`). Production shows it
    to the fitter, who has no «Проекты» right."""
    project = str(project or "").strip()
    index = _item_index(project, item)
    try:
        if not project or not index:
            raise HarnessNotFound(index)
        kitset, index = harness.position(uow, project, index)
        return harness.view(harness.current(uow, kitset.project, index))
    except HarnessNotFound:
        return harness.view(None)


def issued_card_for_item(uow: UnitOfWork, project: str, item: str) -> ProjectTechcard | None:
    """The issued card of the project and the КБ index taken from the item («591K.3КБ1» or «591K.3.КБ1»)."""
    project = str(project or "").strip()
    index = _item_index(project, item)
    if not project or not index:
        return None
    for candidate in dict.fromkeys((index, index.upper())):
        card = uow.techcards.by_key(project, candidate)
        if card is not None:
            return card if card.status is TechcardStatus.ISSUED else None
    return None


def pinned_card(uow: Any, card: ProjectTechcard, revision: int | None) -> tuple[ProjectTechcard, dict[str, Any]]:
    """The card as a task launched with `revision` sees it: the stored document of that revision, plus the notice for
    the screen — `pinned` (the revision shown), `current`, `newer` (a later revision exists), `fallback` (why the
    current document is shown instead: the task predates pinning or the revision row is missing; else None). The card
    returned carries the NUMBER of the revision whose document it shows: the sheet and the print name that one, with its
    own date (`revision_stamps`), never the current number over an old document."""
    current = card.revision
    info: dict[str, Any] = {"pinned": revision, "current": current, "newer": False, "fallback": None}
    if revision is None:
        info["fallback"] = "Задание создано до закрепления ревизии — показана текущая ЭТК"
        return card, info
    if revision == current:
        return card, info
    row = next((item for item in uow.techcards.revisions(card.id) if item.revision == revision), None)
    if row is None or not row.document:
        info["fallback"] = f"Ревизия {revision} не найдена — показана текущая ЭТК"
        return card, info
    info["newer"] = current > revision
    return replace(card, document=row.document, revision=row.revision), info


# What a revision may change and still be «only the acceptance norm» (owner 02.12.2026): the VSWR norm, band, loss and
# «Контроль КСВН» of the assembly — the document key `coaxVswrNorm`, their inputs in `build_config.coax`, the
# «Контроль КСВН» operation's norm fields and the wording of its «Контроль» step(s) (band, limit, method:
# `etk_builder.vswr_step` / `_short_vswr`) — and the provenance stamps of `source` (builders write only these three;
# the card content they stamp is compared in the operations). Any other step of that operation is compared as is.
_ACCEPTANCE_COAX_KEYS = ("vswrNorm", "vswrCustomer", "vswrControl")
_ACCEPTANCE_FIELDS = ("coaxVswrNorm", "coaxVswrControl")
_ACCEPTANCE_OPERATION = "coaxVswr"
_ACCEPTANCE_STEP = "Контроль"
_PROVENANCE_KEYS = ("operation_library_commit", "technology_snapshot", "templates")


def _without_acceptance(document: Mapping[str, Any]) -> dict[str, Any]:
    stripped = deepcopy(dict(document))
    stripped.pop("coaxVswrNorm", None)
    source = stripped.get("source")
    if isinstance(source, dict):
        for key in _PROVENANCE_KEYS:
            source.pop(key, None)
    config = stripped.get("build_config")
    coax = config.get("coax") if isinstance(config, dict) else None
    if isinstance(coax, dict):
        for key in _ACCEPTANCE_COAX_KEYS:
            coax.pop(key, None)
    for operation in stripped.get("operations") or ():
        if not isinstance(operation, dict) or operation.get("type") != _ACCEPTANCE_OPERATION:
            continue
        fields = operation.get("fields")
        if isinstance(fields, dict):
            for key in _ACCEPTANCE_FIELDS:
                fields.pop(key, None)
        card = operation.get("card")
        for step in (card.get("steps") or ()) if isinstance(card, dict) else ():
            if isinstance(step, dict) and step.get("kind") == _ACCEPTANCE_STEP:
                step.pop("text", None)
                step.pop("tolerance", None)
    return stripped


def acceptance_only_change(pinned: Mapping[str, Any] | None, current: Mapping[str, Any] | None) -> bool:
    """True when two ETK documents differ only in the acceptance data ОТК reads (VSWR / loss norm, band, «Контроль
    КСВН» and its wording) — cutting, BOM, operations, times, tooling and route are the same. Identical documents are
    not a change; a missing document never qualifies."""
    if not isinstance(pinned, Mapping) or not isinstance(current, Mapping) or not pinned or not current:
        return False
    return pinned != current and _without_acceptance(pinned) == _without_acceptance(current)
