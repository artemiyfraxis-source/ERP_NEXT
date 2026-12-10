"""«Печать этикеток ГРН» (Roller_Buyer `routes/labels.ts`): the printer settings, the label templates of the designer,
what a lot's label says and one print — the TSPL job is queued for the print agent of the warehouse PC (label_jobs.py),
the server never prints.

Every label — a lot's, the sample, an act of «Приёмка с производства» — is drawn by the one renderer
(`labels/render.py`) from the template of its kind in the settings' format: the saved one (label_templates.py) or the
built-in one (`labels/defaults.py`)."""

from __future__ import annotations

import threading
from contextlib import contextmanager
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid4

from app.shared.clock import MOSCOW
from app.shared.events import AuditEvent
from app.shared.identity import Actor

from .label_jobs import COPIES_MAX, QUEUED
from .label_templates import (
    FormMetadata, StoredTemplate, reset_template, save_template, stored_template, stored_template_in, stored_templates,
)
from .labels.defaults import GRN_DESIGN_REVISIONS, builtin_revision, default_template
from .labels.layout import GrnLabelData, LabelLayout, label_png
from .labels.render import render
from .labels.settings import CODE_TYPE_LABELS, DEFAULT_PRINT_SETTINGS, PrintSettings
from .labels.template import (
    FIELDS, FORMATS, KIND_LABELS, LabelContent, LabelTemplate, format_key, intake_content, lot_content, parse_template,
)
from .labels.tspl import TsplOptions, build_tspl_job

# «queued» — in the print queue; the agent of the warehouse PC prints it (the old keys stay for the screens).
PrintStatus = Literal["queued"]
# The queue's kind (migrations 0141/0188), not the template's: an intake label is queued as «lot».
LabelKind = Literal["lot", "sample", "instrument"]

# A sample with the same fields as a real label — to see that everything fits (Roller_Buyer SAMPLE).
SAMPLE = GrnLabelData(
    grn="FRX.26.0000041",
    sku="XHP-4",
    item_name="XH 4pin (однорядный)",
    quantity="338",
    unit="шт",
    manufacturer_batch="12/2026",
    received_on=date(2026, 9, 25),
    place="1F4",
    warehouse="ЦАР",
    manufacturer="JST",
    quality_state="RELEASED",  # the designer shows the stamp of a released lot
)
# The sample of an act of «Приёмка с производства» (ГРН «FRX.YY.NNNNNN», «проект КБ» in the article's place).
SAMPLE_INTAKE_DATA = GrnLabelData(
    grn="FRX.26.000012",
    sku="533К.12 КБ1",
    item_name="Жгут CCW-0,2 питания блока",
    quantity="350",
    unit="шт",
    manufacturer_batch="",
    received_on=date(2026, 10, 22),
    place="А-1",
    warehouse="ГП",
)
SAMPLE_INTAKE = intake_content(SAMPLE_INTAKE_DATA, "533К.12", "КБ1")


def sample_content(kind: str, category: str = "") -> LabelContent:
    if category:
        if category not in GRN_DESIGN_REVISIONS or kind not in ("lot", "intake"):
            raise ValueError("Неизвестная категория или вид этикетки ГРН")
        context = {"purpose": "Цех", "equipment": "Стенд", "subcontractor": "Цех", "production_order": "42",
                   "acceptance_document": "17", "customer_order": "42", "transfer_document": "17", "project": "42"}
        data = replace(SAMPLE, grn=f"{category}.26.000002", grn_number=f"{category}.26.000002", category=category,
                       sku="SMA-C174P", item_name="SMA-male RG-174", manufacturer="RUICHI",
                       manufacturer_batch="05364575", expiry_date=date(2027, 11, 22), quality_state="IQH",
                       context=context, owner="Заказчик")
        return intake_content(replace(data, quality_state="RELEASED"), "42", "КБ1") if kind == "intake" else lot_content(data)
    if kind == "instrument":
        # The designer's sample: a measured adapter with every field of the identification card filled.
        from .labels.template import instrument_content
        return instrument_content(
            "ВО.000", "Переход коаксиальный S-322 (SMA розетка – SMA розетка)", "S-322.1", date(2027, 11, 17), model="S-322",
            manufacturer="Gsm-repiteri", type_line="Переход коаксиальный", model_line="S-322",
            bands=(("1", "1,05", "0,05"), ("3", "1,10", "0,10"), ("6", "1,15", "0,10"), ("12", "1,25", "0,50")),
            mating_resource=500, temp_min_c=-55, temp_max_c=125,
            connector_line="SMA розетка – SMA розетка", range_line="Частотный диапазон 0–12 ГГц",
            table=("до ГГц  1     3     6     12", "КСВН ≤  1,05  1,10  1,15  1,25", "дБ ≤    0,05  0,10  0,10  0,50"),
            table_long=("Частота до, ГГц  1     3     6     12", "КСВН ≤           1,05  1,10  1,15  1,25",
                        "Потери, дБ ≤     0,05  0,10  0,10  0,50"),
            measured_on=date(2026, 11, 16), next_control=date(2027, 11, 16), measurement_date="Замер 16.11.26")
    return SAMPLE_INTAKE if kind == "intake" else lot_content(SAMPLE)


def designer_sample(kind: str, category: str = "") -> LabelContent:
    """The designer's own «Пример» before a real label is chosen, its thumbnail and its test print. A ГП label carries
    the act's own number in its category (FRX.26.000012, decision 08.12.2026), not a lot's PPM sample."""
    if kind == "intake" and category:
        number = f"{category}.26.000012"
        return intake_content(replace(SAMPLE_INTAKE_DATA, grn=number, grn_number=number, category=category,
                                      quality_state="RELEASED"), "533К.12", "КБ1")
    return sample_content(kind, category)


# --- Real samples: the designer's «Пример» (04.12.2026 render) ------------------------------------------------------

SAMPLES_RECENT = 3


Rights = tuple[tuple[str, ...], str]  # (sections — any of them, «view» | «edit»)


@dataclass(frozen=True)
class SampleSource:
    """Where the real samples of a label kind come from. `listing(uow_factory, category)` → [{id, number, text, note,
    group: «recent» (printed lately) | «check» (the hardest to fit), at}]; `content(uow_factory, id)` → the label's
    values (KeyError — gone). Lots live here; acts and instruments register theirs from `workflows/finished_goods_label.py`
    and `workflows/instrument_labels.py`.

    A real sample shows and prints another module's data, so it takes that module's own rights on top of the
    warehouse's: `read` to list samples and preview one, `test_print` for a test print on one (an СИ label with «ГОДЕН» is
    printed by ОТК only). `journal` — the audit event of a test print on a real sample, its aggregate the sample."""

    listing: Callable[[Callable[[], object], str], list[dict]]
    content: Callable[[Callable[[], object], str], LabelContent]
    read: Rights = (("warehouse",), "view")
    test_print: Rights = (("warehouse",), "edit")
    journal: str = ""


SAMPLE_SOURCES: dict[str, SampleSource] = {}


def register_sample_source(kind: str, source: SampleSource) -> None:
    SAMPLE_SOURCES[kind] = source


def sample_values(content: LabelContent) -> dict:
    """What the designer shows of a sample: the text of every field of its kind and what the stamp prints."""
    values = {key: content.value(key) for key in FIELDS[content.kind]}
    return {"values": values, "stamp": "" if not (content.stamp.show or content.stamp.word)
            else content.stamp.word or "печать"}


def samples_view(uow_factory, kind: str, category: str = "") -> dict:
    """The samples of a kind: real ones (recent first, then those that test the fit) and the built-in one last."""
    source = SAMPLE_SOURCES.get(kind)
    found = source.listing(uow_factory, category) if source else []
    samples, seen = [], set()
    for item in found:
        if item["id"] in seen:
            continue
        try:
            content = source.content(uow_factory, item["id"])
        except (KeyError, ValueError):
            continue  # gone or unreadable since — not offered
        if content.category != category:
            continue
        seen.add(item["id"])
        samples.append({**item, **sample_values(content)})
    builtin = designer_sample(kind, category)
    text = (builtin.value("project_item") or builtin.value("type_model_line")
            or " · ".join(part for part in (builtin.value("article"), builtin.value("name")) if part))
    return {"samples": samples, "builtin": {"id": "", "number": builtin.value("grn") or builtin.value("inventory_number")
                                            or builtin.code, "text": text, "note": "образец ERP", "group": "builtin",
                                            **sample_values(builtin)}}


def sample_label(uow_factory, kind: str, category: str, sample: str | None) -> LabelContent:
    """The content a designer's preview or test print is drawn with: the chosen real sample or the built-in one."""
    if not sample:
        return designer_sample(kind, category)
    source = SAMPLE_SOURCES.get(kind)
    if source is None:
        raise KeyError("Для этого вида этикетки нет примеров")
    content = source.content(uow_factory, sample)
    if content.category != category:
        raise ValueError("Категория образца не совпадает с категорией шаблона")
    return content


def _lot_listing(uow_factory, category: str) -> list[dict]:
    from sqlalchemy import func, select

    from .infrastructure import StockLotRow
    from .label_jobs import LabelJobRow
    in_category = StockLotRow.grn_category == category if category else StockLotRow.grn_category.is_(None)
    with uow_factory() as uow:
        session = uow.session
        recent = session.execute(
            select(StockLotRow, func.max(LabelJobRow.created_at).label("at"))
            .join(LabelJobRow, LabelJobRow.lot_id == StockLotRow.id)
            .where(LabelJobRow.kind == "lot", in_category)
            .group_by(StockLotRow.id).order_by(func.max(LabelJobRow.created_at).desc()).limit(SAMPLES_RECENT)).all()
        longest = session.scalar(select(StockLotRow).where(in_category)
                                 .order_by(func.length(StockLotRow.name).desc(), StockLotRow.grn).limit(1))
        held = session.scalar(select(StockLotRow).where(in_category, StockLotRow.quality_state.in_(("IQH", "QTN", "PNC", "REJECTED")))
                              .order_by(func.length(StockLotRow.name).desc(), StockLotRow.grn).limit(1))

        def row(lot, group: str, note: str = "", at=None) -> dict:
            return {"id": str(lot.id), "number": lot_code(lot.grn, lot.package), "group": group, "note": note,
                    "text": " · ".join(part for part in (lot.article if lot.article != lot.name else "", lot.name) if part),
                    "at": at.isoformat() if at else None}
        listing = [row(lot, "recent", at=at) for lot, at in recent]
        if longest is not None:
            listing.append(row(longest, "check", f"самое длинное наименование ({len(longest.name)} зн.)"))
        if held is not None:
            listing.append(row(held, "check", "карантин или брак — словом вместо печати"))
        return listing


def sample_print_journal(kind: str, sample: str | None, content: LabelContent, actor: Actor, now: datetime):
    """The audit record of a test print on a real sample whose source asks for one; None — nothing to journal."""
    source = SAMPLE_SOURCES.get(kind)
    if not sample or source is None or not source.journal:
        return None
    try:
        aggregate = UUID(sample)
    except ValueError:
        aggregate = UUID(int=0)
    number = content.value("inventory_number") or content.value("grn") or content.code
    return lambda job_id, _earlier: AuditEvent(
        id=uuid4(), aggregate_id=aggregate, event_type=source.journal, actor=actor, occurred_at=now,
        details={"sample": sample, "number": number, "job_id": str(job_id),
                 "message": f"Пробная этикетка {number} из редактора шаблонов — в очереди принтера"})


def _lot_sample(uow_factory, sample: str) -> LabelContent:
    try:
        lot_id = UUID(sample)
    except ValueError as error:
        raise KeyError("Партия не найдена") from error
    return lot_content(lot_label_data(uow_factory(), lot_id))


register_sample_source("lot", SampleSource(listing=_lot_listing, content=_lot_sample))


@dataclass(frozen=True)
class PrintResult:
    """One print handed to the queue. The keys are the old ones so the screens still render: `reason` says it is
    queued, `file` names the queued job (there is no job file any more)."""

    status: PrintStatus
    reason: str | None
    file: str
    copies: int
    job_id: str

    def as_dict(self) -> dict:
        return asdict(self)


def effective_label_settings(settings: PrintSettings | None, kind: str = "lot") -> PrintSettings:
    """One format policy for the designer, previews and queued labels."""
    if settings is not None:
        return settings
    if kind == "instrument":
        return DEFAULT_PRINT_SETTINGS.model_copy(update={"height_mm": 30})
    return DEFAULT_PRINT_SETTINGS


def label_settings(uow, kind: str = "lot") -> PrintSettings:
    with uow:
        return effective_label_settings(uow.label_settings.load(), kind)


def _settings_message(settings: PrintSettings) -> str:
    return (
        f"принтер {settings.printer_name or '— не выбран'}; {CODE_TYPE_LABELS[settings.code_type]}; "
        f"{_mm(settings.width_mm)}×{_mm(settings.height_mm)} мм, {settings.dpi} dpi; зазор {_mm(settings.gap_mm)} мм; "
        f"нагрев {settings.density}; скорость {settings.speed}; сдвиг {_mm(settings.offset_x_mm)} / "
        f"{_mm(settings.offset_y_mm)} мм"
    )


def _mm(value: float) -> str:
    return format(Decimal(str(value)).normalize(), "f").replace(".", ",")


def save_label_settings(uow, settings: PrintSettings, actor: Actor, now: datetime) -> PrintSettings:
    """Whole settings replaced; who changed them goes to the warehouse journal."""
    with uow:
        uow.label_settings.save(settings, now, actor.name)
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=UUID(int=0), event_type="warehouse.label_settings_saved", actor=actor,
            occurred_at=now, details={**settings.model_dump(), "message": f"настройки — {_settings_message(settings)}"},
        ))
        saved = uow.label_settings.load()
        uow.commit()
    return saved


def _quantity(value: Decimal) -> str:
    # The balance to three decimals, without trailing zeros: «338», «2.5».
    return format(value.quantize(Decimal("0.001")).normalize(), "f")


def _day(moment: datetime | None) -> date | None:
    if moment is None:
        return None
    # SQLite gives back the Moscow wall time without a zone; PostgreSQL an aware value.
    return moment.date() if moment.tzinfo is None else moment.astimezone(MOSCOW).date()


def lot_arrivals(uow, lot_ids) -> dict[UUID, date | None]:
    """THE source of the «Принято» day of the stock list (and of the acceptance answer), for a whole list in one statement.
    A lot carried over from the old system «came» on the day of the transfer: that is no acceptance, so its day is None
    (but the lot is in the dict). A lot without any arrival event is absent.
    The place for a fallback (owner is deciding what `OLD.…` lots show: the УПД day «по УПД» or the transfer day
    «перенос»): the `legacy_imported` branch below, where `moment` is the transfer moment. Not implemented yet."""
    found = uow.warehouse.arrivals(lot_ids)
    return {
        lot_id: None if kind == "warehouse.legacy_imported" else _day(moment)
        for lot_id, (moment, kind) in found.items()
    }


def lot_code(grn: str, package: str) -> str:
    """What the label's codes carry: the ГРН, with «-<пакет>» for a package — the scan field reads it back as that
    lot."""
    return f"{grn}-{package}" if package else grn


def lot_label_data(uow, lot_id: UUID) -> GrnLabelData:
    """What the lot's label says: its CURRENT balance is what physically lies in the box. KeyError — no such lot."""
    with uow:
        lot = uow.warehouse.get(lot_id)
        if lot is None:
            raise KeyError("Партия не найдена")
        received = uow.warehouse.received_at(lot_id)
        return _data_in(uow.session, lot, received)


def _data_in(session, lot, received):
    from app.shared.project_identity import display_grn_context
    data = label_of(lot, received)
    data = replace(data, context=display_grn_context(session, data.context))
    if getattr(lot, "material_owner_id", None):
        from .grn_registry import MaterialOwnerRow
        owner = session.get(MaterialOwnerRow, lot.material_owner_id)
        data = replace(data, owner=owner.display_name if owner else str(lot.material_owner_id))
    return data


def label_of(lot, received: datetime | None) -> GrnLabelData:
    """The label of a lot already read (ГРН, артикул, наименование, остаток, место, склад, дата прихода)."""
    name = lot.name or lot.article
    return GrnLabelData(
        grn=lot_code(lot.grn, lot.package),
        sku=lot.article if lot.article and lot.article != name else "",
        item_name=name,
        quantity=_quantity(lot.balance),
        unit=lot.unit,
        manufacturer_batch=lot.series,
        received_on=_day(received),
        place=lot.storage_location,
        warehouse=lot.warehouse,
        manufacturer=lot.manufacturer,
        purpose=lot.purpose,
        category=getattr(lot, "grn_category", None) or "",
        grn_id=getattr(lot, "grn_id", None), grn_number=lot.grn,
        expiry_date=getattr(lot, "expiry_date", None), quality_state=getattr(lot, "quality_state", None),
        quality_basis=getattr(lot, "quality_basis", None) or "", context=getattr(lot, "grn_context", None) or {},
        owner=str(getattr(lot, "material_owner_id", None) or ""),
        package=lot.package, expiry_required=bool(getattr(lot, "expiry_required", False)),
    )


def find_lot(uow, warehouse: str, grn: str, package: str) -> UUID:
    """The lot of a ГРН + ПАКЕТ (the receiving screen prints the labels of what it has just put on stock).
    KeyError — not on stock yet: the warehouse takes a receipt in the background, a moment after «Передать на склад»."""
    with uow:
        lot = uow.warehouse.by_key(warehouse.strip(), grn.strip(), package.strip())
    if lot is None:
        raise KeyError("Партия ещё не на складе: после «Передать на склад» склад принимает её в фоне — повторите через несколько секунд")
    return lot.id


def _sized(settings: PrintSettings, label_format: str) -> PrintSettings:
    width, height = FORMATS[label_format]
    return settings.model_copy(update={"width_mm": float(width), "height_mm": float(height)})


def render_builtin(content: LabelContent, settings: PrintSettings) -> LabelLayout:
    """The built-in template of the settings' code type. As the hard-coded layout did, a ГРН Code128 cannot carry
    (Cyrillic) or that does not fit the bars falls back to the QR-only label."""
    return _builtin_render(content, settings)[0]


def _builtin_render(content: LabelContent, settings: PrintSettings) -> tuple[LabelLayout, LabelTemplate]:
    label_format = format_key(settings.width_mm, settings.height_mm)
    # Owner 01.12: every ГРН category prints with the pre-GRN built-in layout (ГРН/QR, name, place, date, series);
    # the category designs stay in labels/defaults.py but are not the built-in fallback. A saved template wins.
    # `render` applies the strict category rules (both codes, passport fields) only to category content, so the legacy
    # layout draws the same values without the category; the code stays the full ГРН.
    category, content = content.category, replace(content, category="")
    if settings.code_type != "qr":
        try:
            template = default_template(content.kind, label_format, settings.code_type, category)
            layout = render(template, content, settings)
            if not layout.skipped:
                return layout, template
        except ValueError:
            pass
    template = default_template(content.kind, label_format, "qr", category)
    return render(template, content, settings), template


def render_saved(template: LabelTemplate, content: LabelContent, settings: PrintSettings) -> LabelLayout:
    """A saved or designed template. A category template needs one code that carries the full ГРН; the rest is the
    user's choice, so the built-in layout and a saved copy of it print the same."""
    return render(template, content, settings)


def render_label(uow, content: LabelContent, settings: PrintSettings) -> LabelLayout:
    """The label as it prints: the saved template of its kind in the settings' format, else the built-in one.
    ValueError — a code does not fit its element."""
    with uow:
        return layout_in(uow.session, content, settings)


def lot_layout_in(session, lot, received: datetime | None, settings: PrintSettings) -> LabelLayout:
    """The lot's label as `render_label` draws it, read inside a transaction already open."""
    return layout_in(session, lot_content(_data_in(session, lot, received)), settings)


def layout_in(session, content: LabelContent, settings: PrintSettings) -> LabelLayout:
    """Render a saved or built-in template using the caller's open transaction."""
    stored = selected_template_in(session, content, settings)
    content = with_form(content, stored.form if stored else None)
    if stored is not None and stored.template is not None:
        return render_saved(stored.template, content, settings)
    return render_builtin(content, settings)


def selected_template_in(session, content, settings):
    return stored_template_in(session, content.kind, format_key(settings.width_mm, settings.height_mm),
                              content.category, settings.printer_name if content.category else "")


def with_form(content: LabelContent, form: FormMetadata | None) -> LabelContent:
    if not content.category:
        return content
    values = dict(content.values, form_footer=form.footer() if form else "")
    if content.category == "CSM":
        values["context"] = " · ".join(part for part in (content.value("owner"), content.value("context")) if part)
    return replace(content, values=values)


DRAFT_REVISION = "draft"  # a designer's unsaved template sent to «Пробная печать»


def prepare_label_in(session, content: LabelContent, settings: PrintSettings, draft: LabelTemplate | None = None):
    """Read the design once: raster and provenance always describe the same revision and payload. `draft` — the
    designer's unsaved template, printed as is (its form metadata stays the stored one)."""
    stored = selected_template_in(session, content, settings)
    content = with_form(content, stored.form if stored else None)
    template = draft or (stored.template if stored and stored.template else None)
    revision = DRAFT_REVISION if draft else f"db:{stored.version}" if template else ""
    if template:
        layout = render_saved(template, content, settings)
    else:
        layout, template = _builtin_render(content, settings)
        revision = builtin_revision(template)
    source = dict(content.source)
    if content.grn_id:
        from .grn_registry import GrnRegistryRow
        identity = session.get(GrnRegistryRow, content.grn_id)
        if identity is None:
            raise ValueError("Не найдена идентичность ГРН")
        if ((content.grn_number and identity.number != content.grn_number) or (identity.category or "") != content.category
                or lot_code(identity.number, source.get("package") or "") != content.code):
            raise ValueError("Данные этикетки не соответствуют сохранённой идентичности ГРН")
        content = replace(content, grn_number=identity.number)
        source.update(source_kind=identity.source_kind, source_op_id=identity.source_op_id)
        from .grn import GrnContext
        source["origin_context"] = {name: str(value) if name == "owner_id" and value is not None else value
                                    for name in GrnContext.__dataclass_fields__
                                    for value in [getattr(identity, name)]}
    snapshot = dict(grn_id=content.grn_id, grn_category=content.category or None,
                    grn_number=(content.grn_number or content.code) if content.kind != "instrument" else None,
                    template_kind=content.kind,
                    template_format=format_key(settings.width_mm, settings.height_mm), template_version=revision,
                    grn_provenance={**source, "code": content.code, "values": dict(content.values), "source": source,
                                    "template": template.model_dump(mode="json"),
                                    "settings": settings.model_dump(mode="json")})
    if stored and stored.form:
        snapshot.update(stored.form.model_dump())
    if content.category and settings.printer_name:
        snapshot["target_printer"] = settings.printer_name
    return layout, snapshot


def preview_png(uow, content: LabelContent, settings: PrintSettings) -> bytes:
    """The preview is the very raster the printer gets, dot for dot."""
    return label_png(render_label(uow, content, settings))


def thumbnail_png(uow, kind: str, settings: PrintSettings, category: str = "") -> bytes:
    """The template a kind prints with now (saved or built-in) on the designer's sample: the printer card's tiles."""
    return preview_png(uow, designer_sample(kind, category), settings)


# --- The designer's templates ------------------------------------------------------------------------------------


def _template_view(template: LabelTemplate, stored: StoredTemplate | None, label_format: str, category: str = "") -> dict:
    width, height = FORMATS[label_format]
    saved = stored is not None and stored.template is not None
    return {
        "template": template.model_dump(mode="json"),
        "is_default": not saved,
        # The version a save must send back: null while nothing is stored.
        "version": stored.version if stored is not None else None,
        "width_mm": width,
        "height_mm": height,
        "updated_at": stored.updated_at.isoformat() if saved else None,
        "updated_by": stored.updated_by if saved else None,
        "category": category,
        "design_revision": f"db:{stored.version}" if saved else builtin_revision(template),
        "form": stored.form.model_dump(mode="json") if stored and stored.form else None,
    }


def templates_view(uow, kind: str, settings: PrintSettings, category: str = "") -> dict:
    """The designer's start: the fields of the kind and the template of every format (saved or built-in — the built-in
    one follows the settings' code type)."""
    stored = stored_templates(uow, kind, category, settings.printer_name if category else "")
    formats = {}
    for label_format in FORMATS:
        saved = stored.get(label_format)
        builtin = default_template(kind, label_format, settings.code_type, category)
        template = saved.template if saved is not None and saved.template is not None else builtin
        # `builtin` — the built-in elements the designer puts back («Таблица» re-adds the band grid of an СИ label).
        formats[label_format] = _template_view(template, saved, label_format, category) | {
            "builtin": builtin.model_dump(mode="json")}
    return {
        "kind": kind,
        "kind_label": KIND_LABELS[kind],
        "fields": [{"key": key, "label": label} for key, label in FIELDS[kind].items()],
        "formats": formats,
        "current_format": format_key(settings.width_mm, settings.height_mm),
        "code_type": settings.code_type,
        "category": category, "printer_name": settings.printer_name,
    }


def check_renders(template: LabelTemplate, kind: str, label_format: str, settings: PrintSettings,
                  content: LabelContent | None = None, category: str = "", form: FormMetadata | None = None) -> LabelLayout:
    """Draw the template on the sample (or the given content) at the format's size. ValueError — a code does not fit."""
    # The designer's sample, as its preview draws: what is saved is checked on what the user has just seen.
    return render_saved(template, with_form(content or designer_sample(kind, category), form), _sized(settings, label_format))


def save_label_template(uow, kind: str, label_format: str, raw, expected_version: int | None, settings: PrintSettings,
                        actor: Actor, now: datetime, *, category: str = "", form: FormMetadata | None = None) -> dict:
    """TemplateError / ValueError — not a valid template (Russian); StaleTemplate — saved by someone in between."""
    template = parse_template(raw, kind, label_format)
    layout = check_renders(template, kind, label_format, settings, category=category, form=form)
    stored = save_template(uow, kind, label_format, template, expected_version, actor, now, category=category,
                           printer_name=settings.printer_name if category else "", form=form)
    view = _template_view(template, stored, label_format, category)
    if layout.skipped:
        view["warnings"] = ["Штрихкод не помещается по ширине и не будет напечатан — уберите его или оставьте только QR"]
    return view


def reset_label_template(uow, kind: str, label_format: str, settings: PrintSettings, actor: Actor, now: datetime,
                         *, category: str = "", expected_version: int | None = None) -> dict:
    reset_template(uow, kind, label_format, actor, now, category=category, printer_name=settings.printer_name if category else "",
                   expected_version=expected_version)
    stored = stored_template(uow, kind, label_format, category, settings.printer_name if category else "")
    template = stored.template if stored and stored.template else (
        default_template(kind, label_format, settings.code_type, category))
    return _template_view(template, stored, label_format, category)


def preview_template_png(raw, kind: str, label_format: str, settings: PrintSettings,
                         content: LabelContent | None = None, *, category: str = "", form: FormMetadata | None = None) -> bytes:
    """The designer's unsaved template drawn exactly as it would print (sample data unless a lot is given)."""
    template = parse_template(raw, kind, label_format)
    if content and content.category != category:
        raise ValueError("Категория образца не совпадает с категорией шаблона")
    return label_png(check_renders(template, kind, label_format, settings, content, category, form))


def tspl_job(layout: LabelLayout, settings: PrintSettings, copies: int) -> bytes:
    dots_per_mm = settings.dpi / 25.4
    return build_tspl_job(layout.image, TsplOptions(
        width_mm=settings.width_mm,
        height_mm=settings.height_mm,
        gap_mm=settings.gap_mm,
        density=settings.density,
        speed=settings.speed,
        copies=copies,
        offset_x_dots=settings.offset_x_mm * dots_per_mm,
        offset_y_dots=settings.offset_y_mm * dots_per_mm,
    ))


LOT_LABEL_REQUESTED = "warehouse.lot_label_requested"


def lot_label_prints(session, lot_id: UUID) -> int:
    """How many label print jobs the lot has, from whatever screen they were made (a failed or cancelled job printed
    nothing and does not count). The ordinal of the next print is this + 1."""
    from sqlalchemy import func, select

    from .label_jobs import LabelJobRow
    # only jobs of a STOCK lot: a finished-goods act label is a `kind="lot"` job too, with the act's id as `lot_id`
    return int(session.scalar(select(func.count()).select_from(LabelJobRow).where(
        LabelJobRow.lot_id == lot_id, LabelJobRow.kind == "lot", _is_stock_lot(lot_id),
        LabelJobRow.status.not_in(("failed", "cancelled")))) or 0)


def _is_stock_lot(lot_id: UUID):
    from sqlalchemy import exists, select

    from .infrastructure import StockLotRow
    return exists(select(StockLotRow.id).where(StockLotRow.id == lot_id))


def lot_print_history(uow, lot_id: UUID) -> list[dict]:
    """The lot's print jobs that have no journal record (made before every print was journaled), as history rows: read-only,
    nothing is written back. Read for one lot, only when its history is opened."""
    from sqlalchemy import select

    from app.shared.persistence import AuditEventRow
    from .infrastructure import StockLotRow
    from .journal import event_text
    from .label_jobs import LabelJobRow
    with uow:
        lot = uow.session.get(StockLotRow, lot_id)
        if lot is None:
            return []
        covered = {str((details or {}).get("job_id")) for (details,) in uow.session.execute(select(AuditEventRow.details).where(
            AuditEventRow.aggregate_id == lot_id, AuditEventRow.event_type == LOT_LABEL_REQUESTED))}
        jobs = uow.session.execute(select(LabelJobRow.id, LabelJobRow.created_at, LabelJobRow.created_by, LabelJobRow.copies).where(
            LabelJobRow.lot_id == lot_id, LabelJobRow.kind == "lot", LabelJobRow.status.not_in(("failed", "cancelled")))
            .order_by(LabelJobRow.created_at, LabelJobRow.id)).all()
        rows = []
        for ordinal, (job_id, created_at, created_by, copies) in enumerate(jobs, start=1):
            if str(job_id) in covered:
                continue
            details = {"copies": copies, "repeat": ordinal > 1, "ordinal": ordinal, "by": created_by or ""}
            rows.append({"occurred_at": created_at.isoformat(), "kind": "Этикетки",
                         "lot": lot.grn + (f" / {lot.package}" if lot.package else ""), "name": lot.name,
                         "event": event_text(LOT_LABEL_REQUESTED, details), "who": created_by or "", "warehouse": lot.warehouse})
        return rows


def lot_label_prints_of(uow, lot_id: UUID) -> int:
    with uow:
        return lot_label_prints(uow.session, lot_id)


def label_request_served(uow, replay: UUID) -> bool:
    """The journal record of a keyed print request is there: the request was served (by this or a parallel call)."""
    from app.shared.persistence import AuditEventRow
    with uow:
        return uow.session.get(AuditEventRow, replay) is not None


_LOT_PRINTS = threading.Lock()


@contextmanager
def _lot_print_guard(journaled: bool):
    """A journaled lot print counts the lot's jobs and adds its own: in this process one at a time (SQLite takes no row
    lock; PostgreSQL's `FOR UPDATE` on the lot row below covers the other processes)."""
    if not journaled:
        yield
        return
    with _LOT_PRINTS:
        yield


def print_label(uow, content: LabelContent, settings: PrintSettings, copies: int, now: datetime, *, kind: LabelKind,
                lot_id: UUID | None, created_by: str, draft: LabelTemplate | None = None,
                journal: Callable[[UUID, int], AuditEvent] | None = None, replay: UUID | None = None) -> PrintResult:
    """The TSPL job (copies inside it) goes to the print queue; the agent of the warehouse PC prints it. The label is
    drawn from the template of `content.kind`; `kind` is the job's kind in the queue.

    `replay` — the id of the journal record `journal` writes for a request with an idempotency key: when it is there
    already, the request was served (its answer may have been lost) and its job is answered again, no second job."""
    if not 1 <= copies <= COPIES_MAX:
        raise ValueError(f"Копий — от 1 до {COPIES_MAX}")
    from .label_jobs import add_job
    with _lot_print_guard(journal is not None), uow:
        if replay is not None:
            from app.shared.persistence import AuditEventRow
            served = uow.session.get(AuditEventRow, replay)
            if served is not None:
                details = dict(served.details)
                if (details.get("lot_id"), details.get("copies")) != (str(lot_id) if lot_id else None, copies):
                    raise ValueError("Повтор печати с тем же номером содержит другие данные")
                job_id = str(details["job_id"])
                return PrintResult(status="queued", reason=QUEUED, file=job_id, copies=copies, job_id=job_id)
        # A reprint reads current stock and quality in the same transaction as its immutable job.
        if lot_id is not None and content.kind == "lot":
            lot = uow.warehouse.get(lot_id)
            if lot is None:
                raise KeyError("Партия не найдена")
            content = lot_content(_data_in(uow.session, lot, uow.warehouse.received_at(lot_id)))
        earlier = 0
        if journal is not None and lot_id is not None:
            # The ordinal comes from the lot's JOBS, counted under the lot's row lock in the transaction of the new job:
            # two prints at once wait for each other and get different ordinals.
            from sqlalchemy import select

            from .infrastructure import StockLotRow
            uow.session.execute(select(StockLotRow.id).where(StockLotRow.id == lot_id).with_for_update()).all()
            earlier = lot_label_prints(uow.session, lot_id)
        layout, snapshot = prepare_label_in(uow.session, content, settings, draft)
        job_id = add_job(uow.session, tspl=tspl_job(layout, settings, copies), copies=copies, kind=kind, lot_id=lot_id,
                         created_by=created_by, now=now, snapshot=snapshot)
        if journal is not None:  # in the job's transaction: no job without its record
            uow.audit.add(journal(job_id, earlier))
        uow.commit()
    return PrintResult(status="queued", reason=QUEUED, file=str(job_id), copies=copies, job_id=str(job_id))
