"""Ручки генератора: описание сборки → маршрут.

Два входа вместо одного флага «режим»: у жгута и коаксиала разные поля.
У жгута разъём описывается числом контактов, у коаксиала — типом посадки
пина и крышкой; у жгута несколько проводов, у коаксиала один кабель с
экраном. Свести их в одну схему значило бы получить набор полей,
половина которых всегда пустая, и валидацию «если режим коакс, то
обязательно…» вместо типов, которые проверяются сами.
"""

from collections.abc import Callable, Mapping, Sequence
import base64
import binascii
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, Security
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from app.shared.clock import shop_now
from app.shared.file_types import sniffed_type
from app.shared.notifications import TECHNOLOGIST_AUDIENCE, notification_requested
from app.shared.stored_files import decode_upload, file_response
from app.shared.http_auth import (
    TOKEN_SCOPE_PREFIX, Principal, authenticated_principal, refuse_api_tokens, require_section, tcgen_principal, techcards_edit_principal, techcards_view_principal,
    tctemplates_edit_principal, tctemplates_view_principal, section_allowed,
)
from app.modules.references.application import UnitOfWork as ReferencesUnitOfWork
from app.modules.references.application import FieldEdit
from app.modules.references.domain import (
    TERMINAL_TABS, ReferenceValidationError, StaleRecordError, TechOperationTab, archive_key,
)
from app.modules.references.application import (
    OPERATION_NAME_KEY, archived_operation_codes, archived_operation_facts, operation_code,
)
from app.workflows.etk_lots import IssuedKitLots
from app.workflows.new_operation import NewOperationUnitOfWork, create_operation
from app.workflows.operation_archive import (
    ArchiveCommand, OperationArchiveConflict, archive_usage, archived_of_unit, set_archived,
)
from app.workflows.operation_card_save import SaveOperationCard, save_operation_card
from app.workflows.techcard_build import coax_customer_problem, with_technology
from app.workflows.item_names import ReferenceNames, reference_records
from app.workflows.warehouse_article import infer_article_identity

from .application import (
    SketchChange,
    recheck_sketch_sizes,
    ChangeProjectTechcardCommand,
    IssueProjectTechcardCommand,
    AutoBuildProjectTechcardCommand,
    CreateProjectTechcardCommand,
    EditTechcardOperationCommand,
    RebuildProjectTechcardCommand,
    ReturnOperationToTemplateCommand,
    SaveTechcardRouteCommand,
    UnitOfWork,
    create_project_techcard,
    auto_build_project_techcard,
    card_version,
    preview_project_techcard_changes,
    new_operation,
    cards_waiting_for_template,
    create_template_for_operation,
    delete_project_techcard,
    holds_for_cards,
    discard_project_techcard_draft,
    preview_project_techcard_delete,
    edit_project_operation,
    issue_project_techcard,
    operation_return_preview,
    rebuild_project_techcard,
    return_operation_to_template,
    save_project_route,
    template_refusals,
)

from .domain.coax import КоаксСборка
from .domain.coax import Сторона as КоаксСторона
from .domain.coax import построить_коакс
from .domain.harness import Провод, Разъём, Сборка, построить
from .etk_read import IssuedLots, card_views
from .td_grades import reference_grades
from .project_cards import OperationSketch, ProjectTechcard, TechcardRevision, TechcardStatus, TechcardValidationError, document_sketches
from .project_cards import operation_key as etk_operation_key
from .operation_cards import OperationCardTemplate
from .grapher_import import GrapherComponent, GrapherImportError, read_export
from .harness import SheetRow
from .harness.rules import to_decimal
from .connector_housings import attach_housings, connector_catalog, housing_of
from .connector_series import RECORD_ID_KEY, connector_series, find_in_series
from .assembly_schema import generator_to_assembly
from .scheme_corrections import list_scheme_corrections
from .assembly_drafts import AssemblyDraftError, AssemblyDraftNotFound, draft_for_card, finalise_draft
from .generator_drafts import (
    GeneratorDraft,
    GeneratorDraftConflict,
    GeneratorDraftTooLarge,
    SaveGeneratorDraftCommand,
    delete_generator_draft,
    get_generator_draft,
    save_generator_draft,
)
from .etk_builder import attach_route, document_route, fill_generator_chain, propose_route
from .template_usage import operation_usage
from .mark_defaults import last_builds, project_mark_defaults
from .etk_parts import attach_parts
from .template_sheets import TemplateDraftConflict, TemplateSheetNotFound
from .template_sheet_service import (
    delete_template_sheet,
    draft_result,
    drop_template_draft,
    edit_template_draft,
    get_template_draft,
    open_template_draft,
    save_template_draft,
    template_sheet_catalog,
    template_sheet_usage,
)

router = APIRouter(prefix="/api", tags=["Генератор"])

# Потолки на входе. Не ради «валидации вообще»: длина в миллиметрах
# больше километра или сотня проводов в одной сборке — это опечатка, и
# поймать её здесь дешевле, чем печатать карту с такой длиной.
MAX_ЧИСЛО = 1_000_000.0
MAX_ПРОВОДОВ = 200


class ProjectTechcardPayload(BaseModel):
    project: str = Field(min_length=1, max_length=255)
    item_index: str = Field(min_length=1, max_length=255)
    product_name: str = Field(min_length=1, max_length=512)
    source_calculation: str = Field(default="", max_length=512)
    deadline: date | None = None


class VersionPayload(BaseModel):
    version: int = Field(ge=1)


class RebuildTechcardPayload(VersionPayload):
    # A card the server derives itself (built by the generator: it has inputs) keeps its stored `warnings` whatever the
    # document sends; a hand-built one (no inputs) sends its own. `accepted_warnings` [{key, text, reason}]: who and when
    # are stamped by the server; only those whose warning the document has (or a screen-only key) stay. A revision of an
    # issued card through this route is refused while a warning is neither fixed nor accepted, as «Выпустить ЭТК».
    document: dict[str, Any]


class AcceptedWarningPayload(BaseModel):
    key: str = Field(min_length=1, max_length=1000)
    text: str = Field(default="", max_length=2000)
    reason: str = Field(min_length=1, max_length=300)


class AutoBuildTechcardPayload(VersionPayload):
    config: dict[str, Any]
    # «Ручная сборка» opened from an agent's draft: the build finalises it (final config + revision, corpus example).
    draft_id: UUID | None = None
    # «Поправить вручную»: the generator («Типовая») config the manual one came from. The server rebuilds the automatic
    # scheme from it to log the master's corrections (techcards.scheme_corrected); it is never taken as the scheme.
    generator_origin: dict[str, Any] | None = None
    # «Проверка» генератора: предупреждения, принятые как есть, с причиной; кто и когда — ставит сервер. Нет поля —
    # у ЭТК остаются принятые в её документе.
    accepted_warnings: list[AcceptedWarningPayload] | None = Field(default=None, max_length=200)


class IssueTechcardPayload(VersionPayload):
    # «Выпустить с N предупреждениями» листа ЭТК: непринятые предупреждения, принятые одной причиной (кто и когда —
    # ставит сервер); к принятым в документе добавляются.
    accepted_warnings: list[AcceptedWarningPayload] = Field(default_factory=list, max_length=200)


class EditOperationPayload(VersionPayload):
    operation: dict[str, Any]
    # «Сохранить также в шаблон» — правка уходит и в шаблон операции (нужна правка «Шаблонов техкарт»).
    to_template: bool = False


class ReturnOperationPayload(VersionPayload):
    # `seen` просмотра: возвращается ровно то, что показало окно.
    seen: str = Field(min_length=1, max_length=64)


class RoutePayload(VersionPayload):
    route: dict[str, Any]


class RecordStepPayload(BaseModel):
    kind: str = Field(default="", max_length=32)
    text: str = Field(default="", max_length=10_000)
    tolerance: str = Field(default="", max_length=1_000)


class RecordToolPayload(BaseModel):
    section: str = Field(default="", max_length=64)
    name: str = Field(default="", max_length=1_000)
    inventory_number: str = Field(default="", max_length=255)
    program: str = Field(default="", max_length=255)
    parameters: str = Field(default="", max_length=1_000)
    norm: str = Field(default="", max_length=255)
    unit: str = Field(default="", max_length=64)


class OperationFieldEditPayload(BaseModel):
    field: str = Field(min_length=1, max_length=255)
    old: str = Field(default="", max_length=10_000)
    value: str = Field(default="", max_length=10_000)


class OperationRecordPayload(BaseModel):
    """SUPPLYMAP tcCardEditForm_ → portalTcRecordSave: name, safety (without the form heading), defects, steps,
    tooling. Empty rows are dropped server-side (tcRecordNormalize_)."""

    name: str = Field(default="", max_length=512)
    safety: str = Field(default="", max_length=10_000)
    defects: str = Field(default="", max_length=20_000)
    revision: str = Field(default="", max_length=255)
    steps: list[RecordStepPayload] = Field(default_factory=list, max_length=200)
    tooling: list[RecordToolPayload] = Field(default_factory=list, max_length=200)
    # `version` of the card the form was opened on: another save since then — 409, nothing is overwritten.
    base_version: str = Field(min_length=1, max_length=64)
    # The form's БД.ОП parameters, written in the same transaction (old values checked); the rename of the row is
    # derived from `name` on the server.
    op_record_id: UUID | None = None
    op_edits: list[OperationFieldEditPayload] = Field(default_factory=list, max_length=60)


class NewOperationPayload(BaseModel):
    """«Новая операция»: `code` — «Номер» (БД.ОП) and the card's code; `copy_of` — the code of an operation to copy
    (steps, tooling, defects, safety, norms); none — a blank card. Lengths are checked with Russian messages inside."""

    code: str = Field(default="", max_length=255)
    name: str = Field(default="", max_length=1_000)
    copy_of: str | None = Field(default=None, max_length=255)
    category: str = Field(default="", max_length=255)


class TemplateDraftOpenPayload(BaseModel):
    """portalTcTplDraft(templateId, title): templateId задан → черновик правки, иначе новый."""

    template_id: str = Field(default="", max_length=255)
    title: str = Field(default="", max_length=400)


class TemplateDraftRowsPayload(BaseModel):
    rows: list[list[str | None]] = Field(max_length=400)
    # «updatedAt» of the draft the screen edits: the draft saved from another window since then — 409.
    base_updated_at: str | None = Field(default=None, max_length=64)


class TemplateDraftSavePayload(BaseModel):
    title: str = Field(default="", max_length=400)
    category: str = Field(default="", max_length=255)
    description: str = Field(default="", max_length=5_000)


class GrapherComponentPayload(BaseModel):
    id: str = Field(min_length=1, max_length=255)
    article: str = Field(default="", max_length=512)
    name: str = Field(default="", max_length=512)


class AssemblyFromGeneratorPayload(BaseModel):
    config: dict[str, Any]


class GrapherSheetRowPayload(BaseModel):
    """A row of «Данные из листа»: the drawing is checked against it."""
    id: str = Field(min_length=1, max_length=255)
    type: str = Field(default="", max_length=128)
    name: str = Field(default="", max_length=512)
    article: str = Field(default="", max_length=512)
    kd: str = Field(default="", max_length=512)
    qty: str | float | None = None


class GrapherImportPayload(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content_base64: str = Field(min_length=1, max_length=42_000_000)
    components: list[GrapherComponentPayload] = Field(default_factory=list, max_length=5000)
    sheet: list[GrapherSheetRowPayload] = Field(default_factory=list, max_length=5000)


def _generator_gate(*scopes: str):
    """«Генератор техкарт» for a person (the generator's own gate decides), or an API token with one of `scopes` —
    authenticated_principal admits no other token here (FastAPI security scopes, see app.shared.http_auth)."""

    def gate(
        principal: Annotated[Principal, Security(
            authenticated_principal, scopes=[TOKEN_SCOPE_PREFIX + scope for scope in scopes],
        )],
    ) -> Principal:
        return principal if principal.service else tcgen_principal(principal)

    gate.token_scopes = frozenset(scopes)  # type: ignore[attr-defined]  (the contract test reads it)
    return gate


# «Чертёж → схема сборки»: the assembly drafts API (assembly_api.py) takes an `assembly` token; the conversion of a
# generator config into «Ручная сборка» is pure computation and serves both the generator and the drafting agent.
assembly_principal = _generator_gate("assembly")
generator_or_assembly_principal = _generator_gate("tcgen", "assembly")
# The generator's draft on the server is a person's own scratch pad: the generator's gate, and no token at all (a token
# acts for nobody, so it has no draft).
generator_person_principal = _generator_gate()


def techcards_uow_factory(request: Request) -> Callable[[], UnitOfWork]:
    factory = getattr(request.app.state, "techcards_uow_factory", None)
    if not callable(factory):
        raise HTTPException(status_code=503, detail="База ERP не настроена")
    return factory


def optional_references_uow_factory(request: Request) -> Callable[[], ReferencesUnitOfWork] | None:
    factory = getattr(request.app.state, "references_uow_factory", None)
    return factory if callable(factory) else None


def etk_part_identifier(
    references_factory: Annotated[
        Callable[[], ReferencesUnitOfWork] | None,
        Depends(optional_references_uow_factory),
    ],
) -> Callable[[str], str] | None:
    """Name of an ETK component by the warehouse article rules (`stock05ArtInfo_` over БД.ТЕР and БД.КОАКС), then by
    the reference names «Снабжения» (`ReferenceNames`: провод, ТУТ/ТТК, клеммы, корпуса) — so a wire or a tube reads like
    the КД, not like the supplier's page title. Display only: read when the ETK is shown, not stored in the document.
    The records are read once per request and only when a document has a component row."""
    if references_factory is None:
        return None
    records: tuple = ()
    loaded = False
    names: ReferenceNames | None = None

    def identify(article: str) -> str:
        nonlocal records, loaded, names
        if not loaded:
            with references_factory() as uow:
                records = tuple(
                    record
                    for tab in (TERMINAL_TABS, TechOperationTab.COAX)
                    for record in uow.tech_operations.list(tab=tab, query="", limit=10_000)
                )
            names = ReferenceNames(reference_records(references_factory))
            loaded = True
        info = infer_article_identity(article, records)
        if info:
            return info.name
        return (names.name(article) if names else "") or ""

    return identify


def _run(operation):
    try:
        return operation()
    except TechcardValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except KeyError as error:
        raise HTTPException(status_code=404, detail="Карточка проекта не найдена") from error
    except (IntegrityError, StaleDataError) as error:
        raise HTTPException(status_code=409, detail="Карточка проекта изменена конкурентно") from error


def _refuse_coax_customer(config: dict[str, Any]) -> None:
    """«Норма заказчика (КД)» коакса, которую не прочитать (КСВН < 1, полоса, основание), — 422 до сборки."""
    problem = coax_customer_problem(config)
    if problem:
        raise HTTPException(status_code=422, detail=problem)


def etk_issued_lots(request: Request) -> IssuedLots | None:
    """Lots handed to the shop, read through the Fulfillment port; None when that module is not wired (tests)."""
    factory = getattr(request.app.state, "fulfillment_uow_factory", None)
    return IssuedKitLots(factory) if callable(factory) else None


class EtkCards:
    """Project cards as the screens read them: parts by the warehouse article rules and each component's ГРН by the
    current lot bindings of the card's project + КБ (issued lots, else the «Состав» lot, else the snapshot), read once
    for all the cards of the request."""

    def __init__(
        self, uow_factory: Callable[[], UnitOfWork], identify: Callable[[str], str] | None, issued: IssuedLots | None,
    ):
        self.uow_factory, self.identify, self.issued = uow_factory, identify, issued

    def many(self, cards: Sequence[ProjectTechcard]) -> list[dict]:
        if not cards:
            return []
        with self.uow_factory() as uow:
            return card_views(uow, cards, self.identify, self.issued)

    def one(self, card: ProjectTechcard) -> dict:
        """One card for its screen. `template_refusals` — {operation key: why its hand edit cannot go into the template};
        only when there are any."""
        view = self.many([card])[0]
        if not card.manual_operation_keys and not any(
                isinstance(item, dict) and item.get("edited") for item in (card.document or {}).get("operations") or []):
            return view
        with self.uow_factory() as uow:
            refusals = template_refusals(card, uow)
        return {**view, "template_refusals": refusals} if refusals else view


def etk_cards(
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
    identify: Annotated[Callable[[str], str] | None, Depends(etk_part_identifier)],
    issued: Annotated[IssuedLots | None, Depends(etk_issued_lots)],
) -> EtkCards:
    return EtkCards(uow_factory, identify, issued)


def _revision_result(revision: TechcardRevision) -> dict:
    return {
        "id": str(revision.id),
        "revision": revision.revision,
        "reason": revision.reason,
        "actor_name": revision.actor_name,
        "occurred_at": revision.occurred_at.isoformat(),
        # Время, с которым ревизия выпущена (без пояса) — его печатает лист; `occurred_at` — момент.
        "issued_local": revision.issued_local.isoformat() if revision.issued_local else None,
        "source": revision.source,
        "diff": revision.diff,
        "document": revision.document,
    }


def _operation_norms(references_factory: Callable[[], ReferencesUnitOfWork] | None) -> dict[str, dict[str, str]] | None:
    """БД.ОП by operation code → time norms (SUPPLYMAP tcRecordsForPortal_: «Время Операции», «Время подготовки,
    сек»; the first row of a code wins). None — the references snapshot is not loaded, so «нет норм» is unknown."""
    if references_factory is None:
        return None
    with references_factory() as references_uow:
        if references_uow.tech_operations.metadata() is None:
            return None
        records = references_uow.tech_operations.list(tab=TechOperationTab.OPERATION, query="", limit=100_000)
    norms: dict[str, dict[str, str]] = {}
    for record in records:
        code = str(record.fields.get("opNumber") or "").strip()
        if code and code not in norms:
            norms[code] = {
                "operation_seconds": str(record.fields.get("tOp") or ""),
                "setup_seconds": str(record.fields.get("tPrep") or ""),
            }
    return norms


def _archived_operations(references_factory: Callable[[], ReferencesUnitOfWork] | None) -> dict[str, dict[str, str]]:
    """Casefolded code → {reason, by, at} of the archived operations («В архив»); {} — no references wired."""
    if references_factory is None:
        return {}
    with references_factory() as references_uow:
        return archived_operation_facts(references_uow)


def operation_grade_reference(
    references_factory: Annotated[
        Callable[[], ReferencesUnitOfWork] | None,
        Depends(optional_references_uow_factory),
    ],
) -> dict[str, dict[str, str]]:
    """БД.ОП by operation code → профессия и разряд комплекта ТД (td_grades.reference_grades); {} — справочника нет."""
    if references_factory is None:
        return {}
    with references_factory() as references_uow:
        records = references_uow.tech_operations.list(tab=TechOperationTab.OPERATION, query="", limit=100_000)
    return reference_grades(record.fields for record in records)


def _operation_card_result(
    card: OperationCardTemplate, *, detail: bool = False, norms: dict[str, dict[str, str]] | None = None,
    archived: dict[str, dict[str, str]] | None = None,
) -> dict:
    controls = sum(1 for step in card.steps if step.kind == "Контроль")
    result = {
        "id": card.source_id,
        "code": card.code,
        "title": card.title,
        "name": card.name,
        "category": card.category,
        "steps": len(card.steps),
        "controls": controls,
        "tooling": len(card.tooling),
        "first_step": card.steps[0].text if card.steps else "",
        "step_text": " ".join(step.text for step in card.steps),
        "norms": None if norms is None else norms.get(card.code),
        "norms_known": norms is not None,
        "changed_at": card.changed_at.isoformat() if card.changed_at else None,
        "changed_by": card.changed_by,
        "version": card_version(card),
        "archived": archive_key(card.code) in (archived or {}),
        **{key: (archived or {}).get(archive_key(card.code), {}).get(source, "")
           for key, source in (("archive_reason", "reason"), ("archive_by", "by"), ("archive_at", "at"))},
    }
    if detail:
        result["document"] = card.document()
        result["raw_rows"] = [list(row) for row in card.raw_rows]
    return result


@router.post("/techcards/grapher/import")
def import_grapher_export(
    payload: GrapherImportPayload,
    _principal: Annotated[Principal, Depends(tcgen_principal)],
) -> dict:
    try:
        content = base64.b64decode(payload.content_base64, validate=True)
        return read_export(content, payload.filename, tuple(
            GrapherComponent(item.id, item.article, item.name) for item in payload.components
        ), tuple(
            SheetRow(item.id, item.type, item.name, item.article, item.kd, to_decimal(item.qty))
            for item in payload.sheet
        ))
    except (binascii.Error, GrapherImportError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.post("/techcards/assembly/from-generator", dependencies=[Depends(generator_or_assembly_principal)])
def assembly_from_generator(payload: AssemblyFromGeneratorPayload) -> dict:
    """Генераторная сборка как ручная («Ручная сборка»: блоки с операциями) — открыть и править в редакторе схемы.
    Операции генератора идут со своими полями как есть; ничего не сохраняется."""
    try:
        return generator_to_assembly(payload.config)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.get("/techcards/templates", dependencies=[Depends(tctemplates_view_principal)])
def operation_card_templates(
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
    references_factory: Annotated[
        Callable[[], ReferencesUnitOfWork] | None,
        Depends(optional_references_uow_factory),
    ],
    include_archived: bool = False,
) -> dict:
    """The library of operation cards. A card of an archived operation («В архив») is left out — every picker reads this
    list — unless `include_archived`: then it is in, marked `archived` with its reason (the «Показать архив» switch)."""
    with uow_factory() as uow:
        cards = uow.operation_cards.list()
    norms = _operation_norms(references_factory)
    archived = _archived_operations(references_factory)
    if not include_archived:
        cards = [card for card in cards if archive_key(card.code) not in archived]
    return {
        "items": [_operation_card_result(card, norms=norms, archived=archived) for card in cards],
    }


@router.get("/techcards/templates/{source_id}", dependencies=[Depends(tctemplates_view_principal)])
def operation_card_template(
    source_id: str,
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
    references_factory: Annotated[
        Callable[[], ReferencesUnitOfWork] | None,
        Depends(optional_references_uow_factory),
    ],
) -> dict:
    with uow_factory() as uow:
        card = uow.operation_cards.get(source_id)
    if card is None:
        raise HTTPException(status_code=404, detail="Карточка операции не найдена")
    return _operation_card_result(card, detail=True, norms=_operation_norms(references_factory),
                                  archived=_archived_operations(references_factory))


@router.get("/techcards/templates/{source_id}/usage")
def operation_card_usage(
    source_id: str,
    principal: Annotated[Principal, Depends(tctemplates_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
) -> dict:
    """«Где используется» карточки операции: ЭТК с её операциями и что сделает сохранение шаблона (template_usage.py).
    The table names projects, КБ and products of ETKs: without the right to «Техкарты проектов» only the counts go out."""
    usage = _sheet_run(lambda: operation_usage(uow_factory(), source_id))
    if not section_allowed(principal, ("techcards",), "view"):
        usage = {**usage, "cards": [], "restricted": True}
    return usage


def _sheet_run(operation):
    try:
        return _run(operation)
    except TemplateSheetNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except TemplateDraftConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


# ── Шаблоны-листы БД.ТК (SUPPLYMAP portalTcTplList/Draft/Save/DropDraft/Delete) ──

@router.get("/techcards/template-sheets", dependencies=[Depends(tctemplates_view_principal)])
def template_sheets(
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
) -> dict:
    return template_sheet_catalog(uow_factory())


@router.post("/techcards/template-sheets/drafts", status_code=201)
def open_template_sheet_draft(
    payload: TemplateDraftOpenPayload,
    principal: Annotated[Principal, Depends(tctemplates_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
) -> dict:
    draft, reopened, stale = _sheet_run(lambda: open_template_draft(
        uow_factory(), template_id=payload.template_id, title=payload.title, actor=principal.actor, now=now,
    ))
    # `reopened`: the template already had an open draft — it is returned as it was saved, not rebuilt.
    return {**draft_result(draft, with_rows=True, stale=stale), "reopened": reopened}


@router.get("/techcards/template-sheets/drafts/{draft_id}", dependencies=[Depends(tctemplates_view_principal)])
def template_sheet_draft(
    draft_id: UUID,
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
) -> dict:
    draft, stale = _sheet_run(lambda: get_template_draft(uow_factory(), draft_id))
    return draft_result(draft, with_rows=True, stale=stale)


@router.put("/techcards/template-sheets/drafts/{draft_id}")
def edit_template_sheet_draft(
    draft_id: UUID,
    payload: TemplateDraftRowsPayload,
    _principal: Annotated[Principal, Depends(tctemplates_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
) -> dict:
    draft = _sheet_run(lambda: edit_template_draft(
        uow_factory(), draft_id, rows=payload.rows, now=now, base_updated_at=payload.base_updated_at,
    ))
    return draft_result(draft, with_rows=True)


@router.post("/techcards/template-sheets/drafts/{draft_id}/save")
def save_template_sheet_draft(
    draft_id: UUID,
    payload: TemplateDraftSavePayload,
    principal: Annotated[Principal, Depends(tctemplates_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
) -> dict:
    return _sheet_run(lambda: save_template_draft(
        uow_factory(), draft_id, title=payload.title, category=payload.category,
        description=payload.description, actor=principal.actor, now=now, archived_of=archived_of_unit,
    ))


@router.delete("/techcards/template-sheets/drafts/{draft_id}")
def drop_template_sheet_draft(
    draft_id: UUID,
    principal: Annotated[Principal, Depends(tctemplates_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
) -> dict:
    return _sheet_run(lambda: drop_template_draft(uow_factory(), draft_id, actor=principal.actor, now=now))


@router.get("/techcards/template-sheets/{template_id}/usage", dependencies=[Depends(tctemplates_view_principal)])
def template_sheet_usage_endpoint(
    template_id: str,
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
) -> dict:
    """The ETKs that take this template — what the delete window shows before asking."""
    return _sheet_run(lambda: template_sheet_usage(uow_factory(), template_id))


@router.delete("/techcards/template-sheets/{template_id}")
def delete_template_sheet_endpoint(
    template_id: str,
    principal: Annotated[Principal, Depends(tctemplates_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
) -> dict:
    return _sheet_run(lambda: delete_template_sheet(
        uow_factory(), template_id, actor=principal.actor, now=now, archived_of=archived_of_unit))


@router.put("/techcards/templates/{source_id}")
def edit_operation_card_template(
    source_id: str,
    payload: OperationRecordPayload,
    principal: Annotated[Principal, Depends(tctemplates_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
    references_factory: Annotated[
        Callable[[], ReferencesUnitOfWork] | None,
        Depends(optional_references_uow_factory),
    ],
) -> dict:
    """«Править» карточки операции: шаблон и строка БД.ОП (параметры, новое название) одной транзакцией
    (`workflows/operation_card_save.py`): чужая правка с открытия формы — 409, нет права на «Справочник» при
    переименовании или правке параметров — 403, ничего не записано."""
    command = SaveOperationCard(
        source_id=source_id, record=payload.model_dump(exclude={"base_version", "op_record_id", "op_edits"}),
        base_version=payload.base_version, actor=principal.actor, now=now,
        can_edit_references=section_allowed(principal, ("erpref",), "edit"),
        op_record_id=payload.op_record_id,
        op_edits=tuple(FieldEdit(item.field, item.old, item.value) for item in payload.op_edits),
    )
    try:
        saved = _sheet_run(lambda: _run(lambda: save_operation_card(command, NewOperationUnitOfWork(uow_factory()))))
    except HTTPException as error:
        if error.status_code == 404:
            raise HTTPException(status_code=404, detail="Карточка операции не найдена") from error
        raise
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except StaleRecordError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ReferenceValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except LookupError as error:
        raise HTTPException(status_code=404, detail="Строка БД.ОП не найдена — откройте карточку заново") from error
    return {
        **_operation_card_result(saved.card, detail=True, norms=_operation_norms(references_factory)),
        "op_records": [{"id": str(record.id), "tab": record.tab.value, "display_text": record.display_text,
                        "fields": record.fields} for record in saved.records],
    }


@router.post("/techcards/operations", status_code=201)
def create_operation_endpoint(
    payload: NewOperationPayload,
    principal: Annotated[Principal, Depends(tctemplates_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
    references_factory: Annotated[
        Callable[[], ReferencesUnitOfWork] | None,
        Depends(optional_references_uow_factory),
    ],
) -> dict:
    """A new operation: its БД.ОП row and its card template in one transaction (both edit rights needed — the
    operation row is «Справочник», the card «Шаблоны техкарт»; no API token — the template gate refuses tokens).
    A taken code — 422."""
    if not section_allowed(principal, ("erpref",), "edit"):
        raise HTTPException(status_code=403, detail="Раздел «Справочник» открыт вам только на просмотр.")
    created = _run(lambda: create_operation(
        new_operation(payload.code, payload.name, payload.copy_of or "", payload.category),
        principal.actor, now, NewOperationUnitOfWork(uow_factory()),
    ))
    norms = _operation_norms(references_factory)
    record = created.record
    return {
        "code": record.fields.get("opNumber", ""),
        "name": record.fields.get("opName", ""),
        "record": {"id": str(record.id), "tab": record.tab.value, "display_text": record.display_text,
                   "fields": record.fields},
        "templates": [_operation_card_result(card, detail=True, norms=norms) for card in created.templates],
    }


class OperationTemplatePayload(BaseModel):
    """«Создать шаблон» операции справочника: `code` — её «Номер» в БД.ОП."""

    model_config = ConfigDict(extra="forbid")
    code: str = Field(default="", max_length=255)


def _reference_operation(uow: NewOperationUnitOfWork, code: str) -> tuple[str, str, str | None] | None:
    """The БД.ОП row of `code` (case as stored, the name, the archive reason or None); none — None."""
    wanted = code.casefold()
    archived = archived_operation_codes(uow)
    # The rows that mention the code first (a search, not the whole БД.ОП); not among them — the whole tab, once.
    for query, limit in ((code, 500), ("", 100_000)):
        for record in uow.tech_operations.list(tab=TechOperationTab.OPERATION, query=query, limit=limit):
            stored = operation_code(record.fields)
            if stored and stored.casefold() == wanted:
                return stored, str(record.fields.get(OPERATION_NAME_KEY) or ""), archived.get(archive_key(stored))
    return None


def _template_impact(uow_factory: Callable[[], UnitOfWork], code: str) -> dict:
    with uow_factory() as uow:
        count, cards = cards_waiting_for_template(code, uow)
    return {"count": count, "cards": cards}


@router.post("/techcards/operations/template", status_code=201)
def create_operation_template_endpoint(
    payload: OperationTemplatePayload,
    principal: Annotated[Principal, Depends(tctemplates_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
    references_factory: Annotated[
        Callable[[], ReferencesUnitOfWork] | None,
        Depends(optional_references_uow_factory),
    ],
) -> dict:
    """«Создать шаблон» для операции, что уже есть в справочнике (строки закупки и прочие операции только БД.ОП):
    пустой шаблон техкарты с кодом и названием строки. Строка БД.ОП не создаётся и не меняется; право — «Шаблоны
    техкарт» на правку. Шаблон уже есть, операции нет или она в архиве — 422 с причиной."""
    card = _run(lambda: create_template_for_operation(
        payload.code, principal.actor, now, NewOperationUnitOfWork(uow_factory()), _reference_operation))
    return {"code": card.code, "name": card.title.split(" | ", 1)[-1],
            "template": _operation_card_result(card, detail=True, norms=_operation_norms(references_factory)),
            # «ЭТК, которые получат ревизию ночью: N» — выданные ЭТК с этой операцией без карточки (автоматическая пересборка).
            "etk_revisions": _template_impact(uow_factory, card.code)}


@router.get("/techcards/operations/template-impact")
def operation_template_impact(
    code: Annotated[str, Query(max_length=255)],
    principal: Annotated[Principal, Depends(tctemplates_edit_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
) -> dict:
    """До «Создать шаблон»: сколько выданных ЭТК держат операцию `code` без карточки — они получат автоматическую ревизию
    «обновлено по справочнику», когда шаблон появится. {count, cards: до 10 «проект · КБ»}."""
    return _template_impact(uow_factory, code)


class ArchivePayload(BaseModel):
    code: str = Field(default="", max_length=255)
    reason: str = Field(default="", max_length=1_000)  # optional; its limit is checked with a Russian message inside


def _archive_run(operation):
    try:
        return _run(operation)
    except OperationArchiveConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ReferenceValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


def _archive_command(payload: ArchivePayload, principal: Principal, now: datetime, archive: bool) -> ArchiveCommand:
    if not section_allowed(principal, ("erpref",), "edit"):
        raise HTTPException(status_code=403, detail="Раздел «Справочник» открыт вам только на просмотр.")
    return ArchiveCommand(code=payload.code, reason=payload.reason, actor=principal.actor, now=now, archive=archive)


@router.post("/techcards/operations/archive")
def archive_operation_endpoint(
    payload: ArchivePayload,
    principal: Annotated[Principal, Depends(tctemplates_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
) -> dict:
    """«В архив»: the operation (its БД.ОП row and its card) leaves every picker; nothing is deleted. Who may edit the
    operations reference may do it (as «Новая операция»). 409 — it is already archived."""
    command = _archive_command(payload, principal, now, True)
    return _archive_run(lambda: set_archived(command, NewOperationUnitOfWork(uow_factory())))


@router.post("/techcards/operations/restore")
def restore_operation_endpoint(
    payload: ArchivePayload,
    principal: Annotated[Principal, Depends(tctemplates_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
) -> dict:
    """«Вернуть из архива». 409 — it is not in the archive any more."""
    command = _archive_command(payload, principal, now, False)
    return _archive_run(lambda: set_archived(command, NewOperationUnitOfWork(uow_factory())))


# Who may read an ETK may read the archived codes its sheet marks: «Техкарты проектов», the fitter's own task ETK («Задания»,
# `production/api.py` operation_etk) and the machine card's job ETK (`equipment_setup_model.setup_model_etk`: production,
# myops, quality, warehouse). Codes only — nothing else of the reference leaves.
archived_codes_principal = require_section(("techcards", "myops", "production", "quality", "warehouse"), "view",
                                           detail="Раздел «Техкарты проектов» вам не открыт.")


# Its own router: the techcards router gate (`techcards_router_principal`) admits only the techcards sections.
archived_codes_router = APIRouter(prefix="/api", tags=["Генератор"])


@archived_codes_router.get("/techcards/operations/archived", dependencies=[Depends(archived_codes_principal)])
def archived_operation_codes_endpoint(
    references_factory: Annotated[
        Callable[[], ReferencesUnitOfWork] | None,
        Depends(optional_references_uow_factory),
    ],
) -> dict:
    """The codes of the operations now in the archive («В архив»), as one key each (`archive_key`): the ETK sheet and its
    print mark an operation of an issued card whose code is here «операция в архиве». Only the codes — the sheet reader
    (a fitter from his task, too) may see no reference or template list."""
    return {"codes": sorted(_archived_operations(references_factory))}


@router.get("/techcards/operations/archive-usage")
def archive_usage_endpoint(
    code: Annotated[str, Query(max_length=255)],
    principal: Annotated[Principal, Depends(tctemplates_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
) -> dict:
    """What the «В архив» window shows before the confirmation: the row, the card, the ETKs (issued, drafts) using the
    code. Without the right to «Техкарты проектов» only the counts go out (as «Где используется»)."""
    return _archive_run(lambda: archive_usage(
        code, NewOperationUnitOfWork(uow_factory()), with_cards=section_allowed(principal, ("techcards",), "view")))


def _operation_count(document: Any) -> int:
    operations = document.get("operations") if isinstance(document, dict) else None
    return sum(isinstance(op, dict) for op in operations) if isinstance(operations, list) else 0


def pf_pending(document: Any) -> bool:
    """«ПФ не настроены»: the ETK has a block scheme, but only the one derived «по ПФ на операцию» — nobody cut it into
    semi-finished items (owner 13.10). The same scheme the card's read gives (`document_route` over the document with
    its generator chain filled, as `card_view` reads it); the screen's `pfPending` applies the same rule to it."""
    if not isinstance(document, dict):
        return False
    route = document_route(fill_generator_chain(document))
    return bool(route and route.get("blocks")) and route.get("source") not in ("manual", "generated")


def card_summary(card: ProjectTechcard) -> dict:
    """A row of «Техкарты проектов»: what the list shows, without the document (≈35–120 KB per card enriched with parts,
    housings and live templates — 173 cards on production did not answer in 20 s). The ETK itself is read by the card's
    own GET when the technologist opens it."""
    return {
        "id": str(card.id),
        "version": card.version,
        "project": card.project,
        "item_index": card.item_index,
        "product_name": card.product_name,
        "deadline": card.deadline.isoformat() if card.deadline else None,
        "status": card.status.value,
        "revision": card.revision,
        "has_document": card.document is not None,
        "operations": _operation_count(card.document),
        "pf_pending": pf_pending(card.document),
        "review_note": card.review_note or None,
        "updated_at": card.updated_at.isoformat(),
        "issued_at": card.issued_at.isoformat() if card.issued_at else None,
        "issued_local": card.issued_local.isoformat() if card.issued_local else None,
    }


@router.get("/techcards/projects", dependencies=[Depends(techcards_view_principal)])
def project_techcards(
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
) -> dict:
    """The list of project cards as summaries (`card_summary`); `GET /techcards/projects/{id}` gives one card whole."""
    with uow_factory() as uow:
        cards = uow.techcards.list()
        # «Удалить карточку ТК» is offered only where it can succeed: for the never-built cards the answer carries what
        # holds each one (short words), computed for the whole page in a fixed number of statements.
        never_built = [card for card in cards if card.document is None and card.status is TechcardStatus.DRAFT]
        held = holds_for_cards(uow, never_built, now) if never_built else {}
    return {"items": [
        {**card_summary(card), **({"delete_holds": [hold.short for hold in held[card.id][0]]} if card.id in held else {})}
        for card in cards
    ]}


@router.post("/techcards/projects", status_code=201)
def add_project_techcard(
    payload: ProjectTechcardPayload,
    principal: Annotated[Principal, Depends(techcards_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
    etk: Annotated[EtkCards, Depends(etk_cards)],
) -> dict:
    card = _run(lambda: create_project_techcard(CreateProjectTechcardCommand(
        project=payload.project,
        item_index=payload.item_index,
        product_name=payload.product_name,
        source_calculation=payload.source_calculation,
        deadline=payload.deadline,
        actor=principal.actor,
        now=now,
    ), uow_factory()))
    return etk.one(card)


@router.get("/techcards/projects/{card_id}", dependencies=[Depends(techcards_view_principal)])
def project_techcard(
    card_id: UUID,
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
    etk: Annotated[EtkCards, Depends(etk_cards)],
) -> dict:
    with uow_factory() as uow:
        card = uow.techcards.get(card_id)
    if card is None:
        raise HTTPException(status_code=404, detail="Карточка проекта не найдена")
    return etk.one(card)


@router.put("/techcards/projects/{card_id}/etk")
def rebuild_project_etk(
    card_id: UUID,
    payload: RebuildTechcardPayload,
    principal: Annotated[Principal, Depends(techcards_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
    etk: Annotated[EtkCards, Depends(etk_cards)],
) -> dict:
    card = _run(lambda: rebuild_project_techcard(RebuildProjectTechcardCommand(
        card_id=card_id,
        expected_version=payload.version,
        actor=principal.actor,
        now=now,
        document=payload.document,
    ), uow_factory()))
    return etk.one(card)


# A `tcgen` API token reads and routes, it never writes a project techcard (an issued card would get a new revision):
# the agent flow writes assembly drafts only. Refused before the body is read.
@router.post(
    "/techcards/projects/{card_id}/build",
    dependencies=[Depends(refuse_api_tokens("Токен API не собирает техкарты проектов."))],
)
def auto_build_project_etk(
    card_id: UUID,
    payload: AutoBuildTechcardPayload,
    principal: Annotated[Principal, Depends(tcgen_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
    etk: Annotated[EtkCards, Depends(etk_cards)],
    references_factory: Annotated[
        Callable[[], ReferencesUnitOfWork] | None,
        Depends(optional_references_uow_factory),
    ],
) -> dict:
    if payload.draft_id is not None:
        _draft_run(lambda: draft_for_card(payload.draft_id, card_id, uow_factory))
    _refuse_coax_customer(payload.config)
    config, technology_source = with_technology(payload.config, references_factory)
    try:
        card = _run(lambda: auto_build_project_techcard(AutoBuildProjectTechcardCommand(
            card_id=card_id,
            expected_version=payload.version,
            config=config,
            inputs=payload.config,
            actor=principal.actor,
            now=now,
            technology_source=technology_source,
            generator_origin=payload.generator_origin,
            # «Выпустить ревизию N» генератора: выданная ЭТК без изменений — без ревизии (RD9); ревизия несёт «что
            # изменилось» и пишется с причиной «Пересборка в генераторе» (черновик — без неё).
            reason="Пересборка в генераторе",
            only_if_changed=True,
            accepted_warnings=_accepted(payload),
            # Ревизию выданной ЭТК пишет тот же, кто выпускает (/issue); черновик — право генератора.
            may_revise=section_allowed(principal, ("techcards",), "edit"),
        ), uow_factory()))
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    if payload.draft_id is not None:
        # The config as the master built it (before the reference norms are filled in) — the pair to the draft.
        _draft_run(lambda: finalise_draft(
            payload.draft_id, payload.config, card.revision, principal.actor, now, uow_factory,
        ))
    return etk.one(card)


def _accepted(payload: AutoBuildTechcardPayload) -> tuple[dict[str, str], ...] | None:
    if payload.accepted_warnings is None:
        return None
    return tuple(item.model_dump() for item in payload.accepted_warnings)


# «Схема полуфабрикатов» and «Проверка» of the generator: the same body, gate and build as the build itself, computed
# and returned as the card view without writing anything (preview_project_techcard_changes never commits), plus — for
# an issued card — what «Выпустить ревизию N» would change.
@router.post(
    "/techcards/projects/{card_id}/build/preview",
    dependencies=[Depends(refuse_api_tokens("Токен API не собирает техкарты проектов."))],
)
def preview_project_etk(
    card_id: UUID,
    payload: AutoBuildTechcardPayload,
    principal: Annotated[Principal, Depends(tcgen_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
    etk: Annotated[EtkCards, Depends(etk_cards)],
    references_factory: Annotated[
        Callable[[], ReferencesUnitOfWork] | None,
        Depends(optional_references_uow_factory),
    ],
) -> dict:
    _refuse_coax_customer(payload.config)
    config, technology_source = with_technology(payload.config, references_factory)
    card, changes = _run(lambda: preview_project_techcard_changes(AutoBuildProjectTechcardCommand(
        card_id=card_id,
        expected_version=payload.version,
        config=config,
        inputs=payload.config,
        actor=principal.actor,
        now=now,
        technology_source=technology_source,
        accepted_warnings=_accepted(payload),
    ), uow_factory()))
    # «Проверка» генератора: у выданной ЭТК — что изменит «Выпустить ревизию N» (пусто — ревизия не нужна); черновик — null.
    return {**etk.one(card), "changes": changes}


@router.get("/techcards/scheme-corrections", dependencies=[Depends(tcgen_principal)])
def scheme_corrections(
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
    since: date | None = None,
    project: str = "",
) -> dict:
    """Журнал правок «Схемы полуфабрикатов» (techcards.scheme_corrected), новые сверху; токен `tcgen` читает."""
    with uow_factory() as uow:
        items = list_scheme_corrections(uow.session, since=since, project=project.strip())
    return {"items": items}


def _draft_run(operation):
    try:
        return operation()
    except AssemblyDraftNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except AssemblyDraftError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.post("/techcards/projects/{card_id}/issue")
def issue_project_etk(
    card_id: UUID,
    payload: IssueTechcardPayload,
    principal: Annotated[Principal, Depends(techcards_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
    etk: Annotated[EtkCards, Depends(etk_cards)],
) -> dict:
    card = _run(lambda: issue_project_techcard(IssueProjectTechcardCommand(
        card_id=card_id,
        expected_version=payload.version,
        actor=principal.actor,
        now=now,
        refuse_open_warnings=True,
        accepted_warnings=tuple(item.model_dump() for item in payload.accepted_warnings),
    ), uow_factory()))
    return etk.one(card)


@router.delete("/techcards/projects/{card_id}/etk")
def discard_project_etk_draft(
    card_id: UUID,
    payload: VersionPayload,
    principal: Annotated[Principal, Depends(techcards_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
    etk: Annotated[EtkCards, Depends(etk_cards)],
) -> dict:
    """«Удалить созданные» генератора: убрать собранный, ещё не выданный черновик ЭТК."""
    card = _run(lambda: discard_project_techcard_draft(ChangeProjectTechcardCommand(
        card_id=card_id,
        expected_version=payload.version,
        actor=principal.actor,
        now=now,
    ), uow_factory()))
    return etk.one(card)


@router.get("/techcards/projects/{card_id}/delete-preview")
def project_techcard_delete_preview(
    card_id: UUID,
    principal: Annotated[Principal, Depends(techcards_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
) -> dict:
    """Окно подтверждения «Удалить карточку ТК»: что держит, что пропадёт вместе с карточкой, какие старые черновики уйдут."""
    return _run(lambda: preview_project_techcard_delete(card_id, now, uow_factory()))


@router.delete("/techcards/projects/{card_id}")
def delete_project_techcard_card(
    card_id: UUID,
    payload: VersionPayload,
    principal: Annotated[Principal, Depends(techcards_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
) -> dict:
    """«Удалить карточку ТК»: только карточку, на которую ничего не опирается (не выдавалась, без ЭТК, ревизий, выпусков
    ТД, заданий, комплектации); иначе 422 с тем, что её держит."""
    card = _run(lambda: delete_project_techcard(ChangeProjectTechcardCommand(
        card_id=card_id, expected_version=payload.version, actor=principal.actor, now=now,
    ), uow_factory()))
    return {"id": str(card.id), "project": card.project, "item_index": card.item_index}


@router.put("/techcards/projects/{card_id}/operations/{operation_key:path}")
def edit_project_etk_operation(
    card_id: UUID,
    operation_key: str,
    payload: EditOperationPayload,
    principal: Annotated[Principal, Depends(techcards_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
    etk: Annotated[EtkCards, Depends(etk_cards)],
) -> dict:
    if payload.to_template and not section_allowed(principal, ("erptctpl",), "edit"):
        raise HTTPException(status_code=403, detail="Сохранить правку в шаблон: раздел «Шаблоны техкарт» открыт вам только на просмотр.")
    card = _run(lambda: edit_project_operation(EditTechcardOperationCommand(
        card_id=card_id,
        expected_version=payload.version,
        actor=principal.actor,
        now=now,
        operation_key=operation_key,
        operation=payload.operation,
        to_template=payload.to_template,
    ), uow_factory()))
    return etk.one(card)


@router.get("/techcards/projects/{card_id}/template-return/{operation_key:path}", dependencies=[Depends(techcards_edit_principal)])
def preview_operation_return(
    card_id: UUID, operation_key: str,
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
) -> dict:
    """«Вернуть операцию к шаблону» до подтверждения: `changes` — что изменится в этой ЭТК и какой текст ручной правки пропадёт,
    `seen` — отметка показанного, с ней подтверждают. Ничего не сохраняет."""
    return _run(lambda: operation_return_preview(card_id, operation_key, uow_factory()))


@router.post("/techcards/projects/{card_id}/template-return/{operation_key:path}")
def return_project_operation_to_template(
    card_id: UUID, operation_key: str, payload: ReturnOperationPayload,
    principal: Annotated[Principal, Depends(techcards_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
    etk: Annotated[EtkCards, Depends(etk_cards)],
) -> dict:
    """«Вернуть операцию к шаблону»: ручная правка операции в этой ЭТК снята, карта заполнена по шаблону — новая ревизия."""
    return etk.one(_run(lambda: return_operation_to_template(ReturnOperationToTemplateCommand(
        card_id=card_id, expected_version=payload.version, actor=principal.actor, now=now, operation_key=operation_key,
        seen=payload.seen,
    ), uow_factory())))


# «ЭТК: правка размеров» (owner 20.11.2026, Слава): the setup technician corrects the sizes of a wire cut in the ETK and
# nothing else of it. `etksizes` on edit (or «Техкарты проектов» on edit), and always «Техкарты проектов» on view — the
# project ETK itself (the router alone opens to «Шаблоны техкарт» / «Генератор» readers too).
etk_sizes_principal = require_section(
    ("techcards", "etksizes"), "edit", detail="Правка размеров ЭТК вам не открыта.",
)
# The size keys of the correction after a trial (production/machine_writes.py OFFSET_KEYS). The ETK holds only the
# strip of each end (`fields.strip` lenA / lenB): length, pull-offs, cut Ø and knife back-off are the machine's or the
# generator's — refused as the machine card's correction refuses them.
ETK_SIZE_SIDES = {"strip_front_mm": ("a", "зачистка начала"), "strip_back_mm": ("b", "зачистка конца")}
# The side as the ETK screen names the field («Зачистка начала (сторона А), мм»): refusals name it the same way.
_SIZE_SIDE_NAMES = {"a": "сторона А", "b": "сторона В"}
ETK_SIZES_ONLY_STRIP = ("В ЭТК правится только зачистка начала и конца; длину и остальное правит технолог")
_WIRE_CUTS = ("cutWire", "cutWireStrip")  # workflows/ob019_setup.py WIRE_CUTS
_SIZE_STEP = Decimal("0.01")
_SIZE_LIMIT = Decimal(1000)  # a strip is millimetres; anything from a metre up is a typo


class EtkSizesPayload(VersionPayload):
    model_config = ConfigDict(extra="forbid")
    length_mm: str | None = Field(default=None, max_length=20)
    strip_front_mm: str | None = Field(default=None, max_length=20)
    pull_front_mm: str | None = Field(default=None, max_length=20)
    strip_back_mm: str | None = Field(default=None, max_length=20)
    pull_back_mm: str | None = Field(default=None, max_length=20)
    diameter_mm: str | None = Field(default=None, max_length=20)
    knife_back_mm: str | None = Field(default=None, max_length=20)


def _size_mm(label: str, text: str) -> Decimal:
    try:
        value = Decimal(text.strip().replace(",", "."))
    except InvalidOperation as error:
        raise HTTPException(status_code=422, detail=f"{label}: нужно число, мм") from error
    # Bounds first: quantize raises on an infinite value or one past the context precision («1E+30»).
    if not value.is_finite() or value < 0 or value >= _SIZE_LIMIT:
        raise HTTPException(status_code=422, detail=f"{label}: число от 0 до 999,99 мм")
    if value != value.quantize(_SIZE_STEP):
        raise HTTPException(status_code=422, detail=f"{label}: число с точностью 0,01 мм")
    return value


def _shown_mm(value: Decimal) -> str:
    return f"{value:.2f}".replace(".", ",")


_CUT_LENGTH = re.compile(r"(\d+(?:[.,]\d+)?)\s*мм")


def _cut_length_mm(length_kd: object) -> Decimal | None:
    """The cut length of a wire cut, mm, from the ETK's «Длина по КД» («255.5мм»; a batch of lengths «180 мм ×3, 200 мм
    ×1» — the shortest): what a strip is checked against. None — not known (no length in the ETK)."""
    found = []
    for number in _CUT_LENGTH.findall(str(length_kd or "")):
        try:
            value = Decimal(number.replace(",", "."))
        except InvalidOperation:
            continue
        if value.is_finite() and value > 0:
            found.append(value)
    return min(found) if found else None


def _stored_strip_mm(strip: Mapping[str, Any], side: str) -> Decimal | None:
    """The stored strip of `side`, mm (empty — 0); not a number — None (any sent value is a change)."""
    try:
        value = Decimal(str(strip.get("len" + side.upper()) or "0").replace(",", "."))
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def _other_strip_mm(strip: Mapping[str, Any], values: Mapping[str, tuple[Decimal, str]], side: str,
                    cut: Decimal | None) -> Decimal:
    """The strip of the other end, as it will be after this correction (sent now, else stored); not stripped — 0. A stored
    size that is itself out of the cut (an old card: 0, the whole length) does not bound this side — it is not being edited."""
    other = "b" if side == "a" else "a"
    if other in values:
        return values[other][0]
    if not strip.get(other):
        return Decimal(0)
    value = _stored_strip_mm(strip, other)
    if value is None or value <= 0 or (cut is not None and value >= cut):
        return Decimal(0)
    return value


def _refuse_strip_out_of_cut(shown: str, value: Decimal, cut: Decimal | None, other: Decimal) -> None:
    """TC-02 (обход 21.12): a strip is more than nothing and leaves insulation between the ends — under the cut length
    minus the other end's strip. 0 or 300 on a 255,5 mm wire never makes a revision."""
    top = (cut - other - _SIZE_STEP) if cut is not None else _SIZE_LIMIT - _SIZE_STEP
    if value > 0 and value <= top:
        return
    if cut is None:
        raise HTTPException(status_code=422, detail=f"{shown}: число от 0,01 до 999,99 мм")
    if top < _SIZE_STEP:
        raise HTTPException(status_code=422, detail=f"{shown}: провод длиной {_shown_length(cut)} мм не оставляет места "
                                                     f"под зачистку — другой конец зачищается на {_shown_length(other)} мм")
    rest = f", другой конец — {_shown_length(other)} мм" if other > 0 else ""
    raise HTTPException(status_code=422, detail=f"{shown}: от 0,01 до {_shown_mm(top)} мм — длина реза "
                                                 f"{_shown_length(cut)} мм{rest}")


def _shown_length(value: Decimal) -> str:
    """«255,5», «260» — a length as the ETK writes it, with a decimal comma."""
    text = format(value.normalize(), "f")
    return text.replace(".", ",")


# `:path`: an operation key may hold slashes (`PRS_HKИ/НВИ/РПИ::…`) and the server sees a `%2F` already decoded. The
# PUT above takes any tail, so a longer sibling route of another method keeps its own suffix (this one does).
# `techcards` view on top: the router opens to template / generator readers too, and they never edit a project ETK.
@router.patch("/techcards/projects/{card_id}/operations/{operation_key:path}/sizes",
              dependencies=[Depends(techcards_view_principal)])
def edit_project_etk_sizes(
    card_id: UUID,
    operation_key: str,
    payload: EtkSizesPayload,
    principal: Annotated[Principal, Depends(etk_sizes_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
    etk: Annotated[EtkCards, Depends(etk_cards)],
) -> dict:
    """The strip sizes of one wire cut, written the way the machine card's correction writes them
    (workflows/machine_writes_api.py `_correct_etk`): the operation edit with the reason «правка наладчика: …» (an
    issued ETK gets a new revision) and the technologist told in the same transaction (not asked)."""
    sizes = {key: value for key, value in payload.model_dump(exclude={"version"}).items() if value not in (None, "")}
    if not sizes:
        raise HTTPException(status_code=422, detail="Укажите размер")
    if any(key not in ETK_SIZE_SIDES for key in sizes):
        raise HTTPException(status_code=422, detail=ETK_SIZES_ONLY_STRIP)
    with uow_factory() as uow:
        card = uow.techcards.get(card_id)
    if card is None:
        raise HTTPException(status_code=404, detail="Карточка проекта не найдена")

    def same_key(operation: dict) -> bool:
        try:
            return etk_operation_key(operation) == operation_key
        except TechcardValidationError:
            return False

    operation = next((item for item in (card.document or {}).get("operations") or [] if same_key(item)), None)
    if operation is None:
        raise HTTPException(status_code=404, detail="Операция ЭТК не найдена")
    strip = (operation.get("fields") or {}).get("strip")
    if operation.get("type") not in _WIRE_CUTS or not isinstance(strip, dict):
        raise HTTPException(status_code=422, detail="Размеры правятся только у резки провода с разделкой")
    strip, changes = dict(strip), []
    values: dict[str, tuple[Decimal, str]] = {}
    for key, text in sizes.items():
        side, label = ETK_SIZE_SIDES[key]
        shown = f"{label.capitalize()} ({_SIZE_SIDE_NAMES[side]})"
        value = _size_mm(shown, text)
        if not strip.get(side):
            raise HTTPException(status_code=422, detail=f"{shown}: эта сторона провода не разделывается")
        # Only a side whose size changes is a correction (and is checked): the same value sent again — nothing to do, even
        # where an old card holds a size the rule would refuse today.
        if _stored_strip_mm(strip, side) != value:
            values[side] = (value, shown)
    cut = _cut_length_mm((operation.get("fields") or {}).get("lengthKd"))
    for side, (value, shown) in values.items():
        _refuse_strip_out_of_cut(shown, value, cut, _other_strip_mm(strip, values, side, cut))
    for side, (value, _shown) in values.items():
        label = ETK_SIZE_SIDES["strip_front_mm" if side == "a" else "strip_back_mm"][1]
        old = str(strip.get("len" + side.upper()) or "")
        before = _stored_strip_mm(strip, side) if old.strip() else None
        strip["len" + side.upper()] = format(value.normalize(), "f")
        # TC-10 (обход 21.12): прежнее значение — тем же видом, что новое («5,50 → 6,00 мм»), не сырой строкой «5.5».
        was = _shown_mm(before) if before is not None and before.is_finite() else (old or "—")
        changes.append(f"{label} {was} → {_shown_mm(value)} мм")
    if not changes:
        return etk.one(card)
    edited = {**operation, "fields": {**operation["fields"], "strip": strip}}
    reason = "правка наладчика: " + "; ".join(changes)
    notice = notification_requested(
        key=f"etk-sizes:{card.id}:{card.version + 1}", now=now, title="Правка ЭТК наладчиком",
        body=f"{principal.actor.name}: ЭТК {card.project}, {reason}", kind="etk_setup_correction",
        reference=str(card.id), audiences=(TECHNOLOGIST_AUDIENCE,))
    updated = _run(lambda: edit_project_operation(EditTechcardOperationCommand(
        card_id=card.id, expected_version=payload.version, actor=principal.actor, now=now,
        operation_key=operation_key, operation=edited, reason=reason, notice=notice,
    ), uow_factory()))
    return etk.one(updated)


@router.put("/techcards/projects/{card_id}/route")
def save_project_etk_route(
    card_id: UUID,
    payload: RoutePayload,
    principal: Annotated[Principal, Depends(techcards_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
    etk: Annotated[EtkCards, Depends(etk_cards)],
) -> dict:
    """«Сохранить ПФ»: операции ЭТК, разложенные технологом по полуфабрикатам (блоки схемы, порядок операций внутри
    блока — порядок работы). Схема проверяется целиком (422 «Схема полуфабрикатов: …»); выданная ЭТК — новой ревизией."""
    card = _run(lambda: save_project_route(SaveTechcardRouteCommand(
        card_id=card_id,
        expected_version=payload.version,
        actor=principal.actor,
        now=now,
        route=payload.route,
    ), uow_factory()))
    return etk.one(card)


@router.post("/techcards/projects/{card_id}/route/propose", dependencies=[Depends(techcards_edit_principal)])
def propose_project_etk_route(
    card_id: UUID,
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
) -> dict:
    """«Предложить разбивку на ПФ»: схема ПФ по правилу генератора (ручная сборка — её блоки) для правки технологом.
    Ничего не сохраняет: сохраняет «Сохранить ПФ» (PUT …/route). `same` — ЭТК уже разбита так."""
    with uow_factory() as uow:
        card = uow.techcards.get(card_id)
    if card is None:
        raise HTTPException(status_code=404, detail="Карточка проекта не найдена")
    proposal = propose_route(card.document)
    if proposal is None:
        raise HTTPException(status_code=422, detail="Электронная техкарта ещё не собрана")
    return proposal


@router.get("/techcards/projects/{card_id}/revisions", dependencies=[Depends(techcards_view_principal)])
def project_etk_revisions(
    card_id: UUID,
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
) -> dict:
    with uow_factory() as uow:
        if uow.techcards.get(card_id) is None:
            raise HTTPException(status_code=404, detail="Карточка проекта не найдена")
        revisions = uow.techcards.revisions(card_id)
    return {"items": [_revision_result(revision) for revision in revisions]}


# ── эскиз операции: своя картинка технолога ─────────────────────────────────

SKETCH_TYPES = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif"}
MAX_SKETCH_BYTES = 10 * 1024 * 1024


class SketchPayload(BaseModel):
    file_name: str = Field(default="", max_length=512)
    content_type: str = Field(min_length=1, max_length=255)
    content_base64: str = Field(min_length=1, max_length=14_000_000)


def _sketch_result(sketch: OperationSketch) -> dict:
    return {
        "operation_key": sketch.operation_key, "file_name": sketch.file_name, "size": sketch.size,
        "uploaded_by": sketch.uploaded_by, "uploaded_at": sketch.uploaded_at.isoformat(),
    }


def _operation_keys(card: ProjectTechcard) -> set[str]:
    keys = set()
    for item in (card.document or {}).get("operations") or []:
        try:
            keys.add(etk_operation_key(item))
        except TechcardValidationError:
            continue
    return keys


def _card_or_404(uow, card_id: UUID) -> ProjectTechcard:
    card = uow.techcards.get(card_id)
    if card is None:
        raise HTTPException(status_code=404, detail="Карточка проекта не найдена")
    return card


@router.get("/techcards/projects/{card_id}/sketches", dependencies=[Depends(techcards_view_principal)])
def operation_sketches(
    card_id: UUID,
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
) -> dict:
    with uow_factory() as uow:
        card = _card_or_404(uow, card_id)
        sketches = document_sketches(uow.techcards.sketches(card_id), card.document)
    return {"items": [_sketch_result(sketch) for sketch in sketches]}


@router.get("/techcards/projects/{card_id}/sketches/{operation_key:path}", dependencies=[Depends(techcards_view_principal)])
def operation_sketch(
    card_id: UUID,
    operation_key: str,
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
) -> Response:
    with uow_factory() as uow:
        found = uow.techcards.sketch_content(card_id, operation_key)
    if found is None:
        raise HTTPException(status_code=404, detail="Эскиз не найден")
    sketch, content = found
    return file_response(content, sketch.file_name)


def _commit_sketch_check(uow, card: ProjectTechcard, now: datetime, change: SketchChange | None = None) -> int:
    """Commit the sketch change with the card's size flags rechecked; the card's version after it. `change` — the
    picture really changed (an issued ETK gets one revision with a journal line), None — it did not."""
    version = recheck_sketch_sizes(uow, card, now, change).version
    uow.commit()
    return version


@router.put("/techcards/projects/{card_id}/sketches/{operation_key:path}")
def put_operation_sketch(
    card_id: UUID,
    operation_key: str,
    payload: SketchPayload,
    principal: Annotated[Principal, Depends(techcards_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
) -> dict:
    """Картинка эскиза к операции ЭТК — хранится в базе ERP, одна на операцию (новая заменяет старую)."""
    content_type = payload.content_type.strip().lower()
    if content_type not in SKETCH_TYPES:
        raise HTTPException(status_code=422, detail="Эскиз — картинка PNG, JPG, WEBP или GIF")
    content = decode_upload(payload.content_base64.split(",", 1)[-1], "Картинка передана не в base64")
    if not content:
        raise HTTPException(status_code=422, detail="Картинка пустая")
    if len(content) > MAX_SKETCH_BYTES:
        raise HTTPException(status_code=422, detail="Картинка эскиза больше 10 МБ")
    # The bytes decide, not the declared type: a page or an SVG named «.png» is not a sketch (audit F04).
    content_type = sniffed_type(content) or ""
    if content_type not in SKETCH_TYPES:
        raise HTTPException(status_code=422, detail="Файл не похож на картинку PNG, JPG, WEBP или GIF")
    with uow_factory() as uow:
        card = _card_or_404(uow, card_id)
        if operation_key not in _operation_keys(card):
            raise HTTPException(status_code=404, detail="Операция не найдена в ЭТК")
        sketch = OperationSketch(
            operation_key=operation_key,
            file_name=payload.file_name.strip() or f"эскиз{SKETCH_TYPES[content_type]}",
            content_type=content_type, size=len(content), uploaded_by=principal.actor.name, uploaded_at=now,
        )
        before = uow.techcards.sketch_content(card_id, operation_key)
        # The same picture again (same bytes) is no change of the ETK: no revision.
        change = None if before is not None and before[1] == content else SketchChange(
            operation_key, before[0].file_name if before is not None else "", sketch.file_name, principal.actor)
        uow.techcards.put_sketch(card_id, sketch, content)
        # A sketch uploaded again for a changed length leaves the review note at once (card version moves only then).
        version = _run(lambda: _commit_sketch_check(uow, card, now, change))
    return {**_sketch_result(sketch), "card_version": version}


@router.delete("/techcards/projects/{card_id}/sketches/{operation_key:path}")
def delete_operation_sketch(
    card_id: UUID,
    operation_key: str,
    principal: Annotated[Principal, Depends(techcards_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
) -> dict:
    with uow_factory() as uow:
        card = _card_or_404(uow, card_id)
        before = uow.techcards.sketch_content(card_id, operation_key)
        deleted = uow.techcards.delete_sketch(card_id, operation_key)
        # Removing a picture that was there changes the ETK (one revision); nothing to remove — nothing changes.
        change = SketchChange(operation_key, before[0].file_name, "", principal.actor) if deleted and before is not None else None
        version = _run(lambda: _commit_sketch_check(uow, card, now, change))
    return {"deleted": deleted, "card_version": version}


@router.get("/techcards/connector-families", dependencies=[Depends(tctemplates_view_principal)])
def connector_families(article: str = "") -> dict:
    """База разъёмов: семейства корпусов с рисунком по образцу артикула — чтобы видеть, что умеет схема.
    `article` — проверить свой артикул: какой корпус нарисует ЭТК (или None — серия не распознана)."""
    return {"items": connector_catalog(), "match": housing_of(article[:255]) if article.strip() else None,
            "series_count": len(connector_series())}


@router.get("/techcards/connector-series", dependencies=[Depends(tctemplates_view_principal)])
def connector_series_view(
    references_factory: Annotated[
        Callable[[], ReferencesUnitOfWork] | None,
        Depends(optional_references_uow_factory),
    ],
    article: str = "",
) -> dict:
    """«База данных → Разъёмы» по сериям: все корпуса серии (по таблицам каталога производителя), вилки на плату,
    совместимые терминалы БД.ТЕР и диапазон провода. `article` — найти серию и корпус своего артикула."""
    records: list[dict] = []
    coax: list[dict] = []
    if references_factory is not None:
        with references_factory() as uow:
            records = [{**record.fields, RECORD_ID_KEY: str(record.id)}
                       for record in uow.tech_operations.list(tab=TERMINAL_TABS, query="", limit=10_000)]
            coax = [record.fields for record in uow.tech_operations.list(tab=TechOperationTab.COAX, query="", limit=10_000)]
    series = connector_series(records, coax)
    return {"series": series, "match": find_in_series(article[:255], series) if article.strip() else None}


# ── жгут ────────────────────────────────────────────────────────────────────


class ВходПровода(BaseModel):
    name: str = Field(default="", max_length=512)
    length_mm: float = Field(default=0.0, ge=0, le=MAX_ЧИСЛО)
    qty: float = Field(default=1.0, gt=0, le=MAX_ЧИСЛО)
    # Разделка: снять изоляцию с концов под опрессовку или пайку.
    strip: bool = True


class ВходРазъёма(BaseModel):
    name: str = Field(default="", max_length=512)
    # Сколько контактов заводится: по нему считается норма опрессовки.
    contacts: float = Field(default=1.0, gt=0, le=MAX_ЧИСЛО)
    # Пайка вместо опрессовки — другая операция и другое время.
    solder: bool = False


class ЖгутIn(BaseModel):
    name: str = Field(default="", max_length=512)
    wires: list[ВходПровода] = Field(min_length=1, max_length=MAX_ПРОВОДОВ)
    side_a: ВходРазъёма | None = None
    side_b: ВходРазъёма | None = None
    heatshrink: bool = False
    twist: bool = False
    marking: bool = False


# ── коаксиал ────────────────────────────────────────────────────────────────


class ВходСтороны(BaseModel):
    article: str = Field(default="", max_length=512)
    name: str = Field(default="", max_length=512)
    # «пайка» — прямой разъём, корпус монтируется отдельной операцией.
    # «внутри корпуса» — угловой (R/A): пин паяется уже в корпусе.
    #
    # Перечисление, а не строка: от типа посадки зависит и наличие
    # монтажа корпуса, и момент, когда надевается термоусадка. Опечатка
    # здесь дала бы правдоподобный, но неверный маршрут.
    # «цанга» — цанговый центральный контакт: не паяется, садится при монтаже корпуса.
    pin_type: Literal["пайка", "внутри корпуса", "цанга"] = "пайка"
    cover: Literal["", "обжим", "винт"] = ""


class КоаксIn(BaseModel):
    name: str = Field(default="", max_length=512)
    cable_article: str = Field(default="", max_length=512)
    cable_name: str = Field(default="", max_length=512)
    cable_length_mm: float = Field(default=0.0, ge=0, le=MAX_ЧИСЛО)
    side_a: ВходСтороны | None = None
    side_b: ВходСтороны | None = None
    shield_type: Literal["обжим", "пайка"] = "обжим"
    tut_article: str = Field(default="", max_length=512)
    tut_name: str = Field(default="", max_length=512)
    tut_length_mm: float = Field(default=20.0, ge=0, le=MAX_ЧИСЛО)
    strip_free_end: bool = False


# ── выдача ──────────────────────────────────────────────────────────────────


def _выдать(шаги, предупреждения: list[str]) -> dict:
    """Маршрут в вид, пригодный для показа и печати.

    `depends_on` отдаётся наружу намеренно: по нему видно, что можно
    делать параллельно. Без него маршрут выглядит строго последовательным,
    и мастер планирует смену хуже, чем мог бы.
    """
    return {
        "steps": [
            {
                "position": ш.position,
                "code": ш.code,
                "name": ш.name,
                "component": ш.component,
                "semi_product": ш.semi_product,
                "count": ш.count,
                "length_m": ш.length_m,
                "requirement": ш.requirement,
                "depends_on": ш.depends_on,
            }
            for ш in шаги
        ],
        "warnings": предупреждения,
    }


@router.post("/route/harness", dependencies=[Depends(tcgen_principal)])
def route_harness(body: ЖгутIn) -> dict:
    """Маршрут обычной кабельной сборки."""
    сборка = Сборка(
        name=body.name,
        wires=[Провод(**w.model_dump()) for w in body.wires],
        side_a=Разъём(**body.side_a.model_dump()) if body.side_a else None,
        side_b=Разъём(**body.side_b.model_dump()) if body.side_b else None,
        heatshrink=body.heatshrink,
        twist=body.twist,
        marking=body.marking,
    )
    return _выдать(*построить(сборка))


@router.post("/route/coax", dependencies=[Depends(tcgen_principal)])
def route_coax(body: КоаксIn) -> dict:
    """Маршрут коаксиальной сборки."""
    сборка = КоаксСборка(
        cable_article=body.cable_article,
        cable_name=body.cable_name,
        cable_length_mm=body.cable_length_mm,
        side_a=КоаксСторона(**body.side_a.model_dump()) if body.side_a else None,
        side_b=КоаксСторона(**body.side_b.model_dump()) if body.side_b else None,
        shield_type=body.shield_type,
        tut_article=body.tut_article,
        tut_name=body.tut_name,
        tut_length_mm=body.tut_length_mm,
        strip_free_end=body.strip_free_end,
    )
    return _выдать(*построить_коакс(сборка))


# ── Черновик генератора ТК на сервере (владелец 11.10.2026) ─────────────────────────────────────────────────────────
# The unfinished generator form of the signed-in person for one position (КБ): read, save over a version, delete. Only
# one's own draft — the person is the session's, never a parameter. No audit event per save (a scratch pad).


class GeneratorDraftBody(BaseModel):
    payload: dict[str, Any]
    build_fingerprint: str = Field(default="", max_length=64)
    # The version the browser saved over; 0 — it has none yet (the first save creates the draft).
    base_version: int = Field(ge=0)


def _generator_position(project: str, item_index: str) -> tuple[str, str]:
    project, item_index = project.strip(), item_index.strip()
    if not project or not item_index:
        raise HTTPException(status_code=422, detail="Укажите проект и КБ черновика.")
    return project, item_index


def _generator_draft_json(draft: GeneratorDraft) -> dict:
    return {
        "project": draft.project, "item_index": draft.item_index, "payload": draft.payload,
        "build_fingerprint": draft.build_fingerprint, "version": draft.version,
        "created_at": draft.created_at.isoformat(), "updated_at": draft.updated_at.isoformat(),
    }


@router.get("/techcards/generator-draft")
def read_generator_draft(
    principal: Annotated[Principal, Depends(generator_person_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
    project: Annotated[str, Query(max_length=255)] = "",
    item_index: Annotated[str, Query(max_length=64)] = "",
) -> dict:
    project, item_index = _generator_position(project, item_index)
    draft = get_generator_draft(principal.actor.id, project, item_index, uow_factory)
    return {"draft": None if draft is None else _generator_draft_json(draft)}


@router.put("/techcards/generator-draft")
def write_generator_draft(
    payload: GeneratorDraftBody,
    principal: Annotated[Principal, Depends(generator_person_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
    project: Annotated[str, Query(max_length=255)] = "",
    item_index: Annotated[str, Query(max_length=64)] = "",
) -> dict:
    project, item_index = _generator_position(project, item_index)
    try:
        draft = save_generator_draft(SaveGeneratorDraftCommand(
            user_id=principal.actor.id, project=project, item_index=item_index, payload=payload.payload,
            build_fingerprint=payload.build_fingerprint, base_version=payload.base_version, now=now,
        ), uow_factory)
    except GeneratorDraftTooLarge as error:
        raise HTTPException(status_code=413, detail=str(error)) from error
    except GeneratorDraftConflict as error:
        current = error.current
        raise HTTPException(status_code=409, detail={
            "message": str(error), "code": "generator_draft_conflict", "version": current.version,
            "updated_at": current.updated_at.isoformat() if current.version else None,
        }) from error
    return _generator_draft_json(draft)


@router.get("/techcards/generator-mark-defaults")
def generator_mark_defaults(
    _principal: Annotated[Principal, Depends(generator_person_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
    project: Annotated[str, Query(max_length=255)] = "",
) -> dict:
    """Последний выбор маркировки проводов в проекте (владелец 20.11): `{kind, tapeMm, tubeByDia}` — `kind` последней
    собранной КБ («none» / «tube» / «tape» / «laser»), размеры — последней КБ, где они были (mark_defaults.py)."""
    project = project.strip()
    if not project:
        raise HTTPException(status_code=422, detail="Укажите проект.")
    with uow_factory() as uow:
        cards = uow.techcards.for_project(project)
        built = last_builds(uow.session, [card.id for card in cards])
    return project_mark_defaults(cards, built)


@router.delete("/techcards/generator-draft")
def remove_generator_draft(
    principal: Annotated[Principal, Depends(generator_person_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(techcards_uow_factory)],
    project: Annotated[str, Query(max_length=255)] = "",
    item_index: Annotated[str, Query(max_length=64)] = "",
) -> dict:
    project, item_index = _generator_position(project, item_index)
    return {"deleted": delete_generator_draft(principal.actor.id, project, item_index, uow_factory)}
