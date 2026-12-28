"""Project kitset card — SUPPLYMAP TcKitset.gs («Проекты», ключ erptechmap).

One card per calculation: project number, customer, every assembly (КБ) with its run and composition.
The calculation brings the structure, a person brings the numbers: «на 1 шт», «% брака», the purchased
name, the link and the chosen warehouse lot survive «Обновить из расчёта» (key КБ + артикул).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, InvalidOperation
import re
from typing import Any, Iterable, Mapping
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from app.modules.requests.domain import normalize_unit, unit_for_type
from app.shared.clock import as_utc, shop_moment

from .etk_parts import kit_article
from .harness.schema import HARNESS_CONTENT_TYPE, HARNESS_UNLINKED_CONTENT_TYPE


# Брак по умолчанию для метражных позиций (провод, кабель) — 5 %: столько же зашито в BOM ERP («БРАК, ДОЛЯ» = 0,05).
# Штучным — 0 (технолог Василий, 04.10: «пока даём без брака, лучше пусть походят донабирать, чем возвраты делать»):
# запас технолог ставит руками 0, 1, 2, 3…
SCRAP_DEFAULT = Decimal("5")
PIECE_SCRAP_DEFAULT = Decimal("0")
# «Выдаём вровень» (владелец, 10.10.2026): запас на брак пока НЕ добавляется к «на партию» — ни в выдачу, ни в резерв
# ГРН, ни в потребность снабжения; нехватку довыдают отдельной заявкой («Довыдача»). «% брака» строк хранится и
# правится как прежде — вернуть запас = True здесь и `KIT_SCRAP_APPLIED` в ProjectsPage.tsx.
# Включая запас, пересмотрите и вопросы о КБ партнёра: пока он не считается, расхождение в одном «% брака» вопросом не
# бывает (`partner_feed.SCRAP_ASKS`; тест `test_scrap_asks_only_when_it_counts` держит их вместе).
SCRAP_APPLIED = False
# Счётные единицы: половинки штуки не бывает, партия округляется вверх до целого.
PIECE_UNITS = frozenset({"шт"})
_HOMOGLYPHS = str.maketrans("KCEOPAHTMBXY", "КСЕОРАНТМВХУ")
_PROJECT_RE = re.compile(
    r"^(?:[1-9]\d*(?:К[А-Я]?|МФ)(?:\.(?:[А-Я]{1,3}|[1-9]\d*))*\.?|П\d{4}-[1-9]\d*(?:\.[1-9]\d*)?)$"
)


class KitsetValidationError(ValueError):
    pass


class KitsetVersionConflict(RuntimeError):
    """`save(expected_version=…)`: the stored card is not the version the change was computed from (someone saved it
    in between). Not a validation error: the caller retries from a fresh read."""


class KitsetNotFound(KitsetValidationError):
    """«Карточка набора не найдена» — not a failure: the tile outlived the card (SUPPLYMAP `gone`)."""


def kit_number(value: object) -> Decimal:
    """`tcKitNum_`: «1,56», «1.56» and empty all read; anything else is 0."""
    text = re.sub(r"\s", "", str(value if value is not None else "")).replace(",", ".", 1)
    match = re.match(r"^[+-]?(\d+\.?\d*|\.\d+)(e[+-]?\d+)?", text, flags=re.I)
    if not match:
        return Decimal("0")
    try:
        number = Decimal(match[0])
    except InvalidOperation:
        return Decimal("0")
    return number if number.is_finite() else Decimal("0")


# Верхняя граница ручного тиража: опечатка в лишний ноль не должна раздуть «Заказано» и заявку на комплектацию.
RUN_MAX = 100000
# Верхняя граница «На 1 шт» — одна для «Спецификации» и ленты партнёра (`partner_feed`): больше — опечатка, а не
# состав (обход 17.12, PRJ-01: 999999999 в ячейке давал «19 999 999 980 шт» на партию).
PER_MAX = Decimal("100000")
_EDIT_NUMBER = re.compile(r"^(?:\d+(?:[.,]\d*)?|[.,]\d+)$")


class KitsetCellConflict(KitsetValidationError):
    """A spec cell changed by someone else since the person's screen read it (`base` of the edit): the save is refused,
    never written over silently. `field` — the cell, `current` — what is stored now."""

    def __init__(self, message: str, field: str, current: object) -> None:
        super().__init__(message)
        self.field = field
        self.current = current


class KitsetFieldError(KitsetValidationError):
    """A spec cell refused: the message names the column, `field` says which one («per», «scrap»)."""

    def __init__(self, message: str, field: str) -> None:
        super().__init__(message)
        self.field = field


def edit_number(value: object, field: str) -> Decimal:
    """A number a person typed into «На 1 шт» / «% брака»: digits with one «,» or «.» — no sign, no exponent, no junk
    read as 0 (обход 17.12, PRJ-01: «abc» → 0, «-2» → −40 на партию, «1e3» → 1000). «На 1 шт» — от 0 до `PER_MAX`,
    «% брака» — от 0 до 100; anything else is refused with the column's name."""
    if isinstance(value, bool):
        value = None
    text = re.sub(r"\s", "", str(value)) if value is not None else ""
    number = None
    if _EDIT_NUMBER.match(text):
        try:
            number = Decimal(text.replace(",", "."))
        except InvalidOperation:
            number = None
    if field == "scrap":
        if number is None or not number.is_finite() or number > 100:
            raise KitsetFieldError("% брака — число от 0 до 100.", "scrap")
        return number
    if number is None or not number.is_finite() or number > PER_MAX:
        raise KitsetFieldError(f"Количество на 1 шт — число от 0 до {PER_MAX:,}.".replace(",", " "), "per")
    return number


_CELL_LABELS = {"per": "На 1 шт", "scrap": "% брака", "name": "Наименование", "link": "Ссылка", "lot": "ГРН склада"}


def _lot_binding(lot: KitLot | None) -> tuple[str, str, str] | None:
    return None if lot is None else (str(lot.lot_id or ""), lot.grn, lot.package)


def _same_lot(stored: KitLot | None, seen: object) -> bool:
    try:
        lot = _lot(seen) if seen not in (None, "") else None
    except (KitsetValidationError, ValueError):
        return False
    if stored is None or lot is None:
        return stored is None and lot is None
    if stored.lot_id is not None and lot.lot_id is not None:
        return stored.lot_id == lot.lot_id
    return (stored.grn, stored.package) == (lot.grn, lot.package)


def _cell_text(component: "KitComponent", field: str) -> str:
    if field == "per":
        return format(component.per_unit.normalize(), "f")
    if field == "scrap":
        return format((component.scrap_pct or Decimal("0")).normalize(), "f")
    if field == "lot":
        return component.lot.grn if component.lot is not None else "не выбран"
    return str(getattr(component, field))


def _seen_number(value: object) -> Decimal | None:
    """A number the screen showed, read without the input bounds: a stored «-2» or «150» (imports have no bounds) must
    still match, or the row could never be corrected."""
    text = re.sub(r"\s", "", str(value if value is not None else "")).replace(",", ".")
    try:
        number = Decimal(text) if text else Decimal("0")
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def _check_base(component: "KitComponent", base: Mapping[str, Any], who: str) -> None:
    """The cells the person's screen read before the edit (`base`) must still be what is stored: a cell somebody changed
    meanwhile is refused with what is there now — two tabs never overwrite each other's cell silently. Cells not in
    `base` are not checked (different cells of one row merge)."""
    for field, seen in base.items():
        if field not in _CELL_LABELS:
            continue
        if field == "lot":
            same = _same_lot(component.lot, seen)
        elif field in ("per", "scrap"):
            stored = component.per_unit if field == "per" else (component.scrap_pct or Decimal("0"))
            same = _seen_number(seen) == stored
        else:
            same = str(seen if seen is not None else "") == str(getattr(component, field))
        if not same:
            by = f" (карточку последним сохранял(а) {who})" if who else ""
            current: object = (
                None if component.lot is None else {
                    "lot_id": str(component.lot.lot_id or ""), "warehouse": component.lot.warehouse,
                    "grn": component.lot.grn, "package": component.lot.package,
                }
            ) if field == "lot" else _cell_text(component, field)
            shown = _cell_text(component, field).replace(".", ",") if field in ("per", "scrap") else _cell_text(component, field)
            raise KitsetCellConflict(
                f"«{_CELL_LABELS[field]}» у {component.article} уже изменили{by}: сейчас «{shown}». "
                "Ваше значение не записано.",
                field, current,
            )


def batch_quantity(per: object, run: object, scrap_pct: object, unit: str) -> Decimal:
    """`tcKitBatchQty_`: расход на штуку × тираж × (1 + брак%), округление до сотых; штучное (`PIECE_UNITS`) —
    затем вверх до целого (Василий, 04.10: «округлять шт, половинки быть не может»). Метры остаются до сотых.
    Тот же расчёт на экране — `kitBatch` в ProjectsPage.tsx."""
    quantity = kit_number(per) * kit_number(run) * (1 + kit_number(scrap_pct) / 100)
    quantity = quantity.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if unit in PIECE_UNITS:
        return quantity.quantize(Decimal("1"), rounding=ROUND_CEILING)
    return quantity


def default_scrap(item_type: str) -> Decimal:
    """«% брака» новой строки набора: штучным 0, метражным `SCRAP_DEFAULT`. Сохранённое значение не трогается."""
    return PIECE_SCRAP_DEFAULT if unit_for_type(item_type) in PIECE_UNITS else SCRAP_DEFAULT


def project_number_valid(value: object) -> bool:
    """`projNoValid_` on the raw string: a Latin «K» is refused on purpose, so the number gets typed right."""
    return bool(_PROJECT_RE.match(re.sub(r"\s+", "", str(value or "").strip().upper())))


_LEGAL_FORM_ONLY = re.compile(r"^(?:ООО|ОАО|ЗАО|ПАО|АО|ИП|НПО|НПП|НПК|ТОО|ФГУП|МУП|ГУП)?[\s\"'«»“”„.,-]*$", re.IGNORECASE)


def customer_is_placeholder(value: object) -> bool:
    """Пустой заказчик или одна форма собственности с пробелами/кавычками («ООО "», «АО «»», «ИП»)."""
    return bool(_LEGAL_FORM_ONLY.match(str(value or "").strip()))


_LEAD_TITLE = re.compile(
    r"\bco\s?magic\b|^\W*нов(?:ый|ая|ое)\s+(?:контакт|лид|сделка|обращение)\s+(?:по|из|с)\s", re.IGNORECASE,
)


def customer_is_lead_title(value: object) -> bool:
    """The title a CRM gives a call it knows nothing about («Новый контакт по звонку с … из CoMagic»), not a customer
    (обход 26.12.2026, 921К.1). Apart from `customer_is_placeholder`: the partner's feed creates its projects by that
    one, and such a title must not hold an automatic creation back."""
    return bool(_LEAD_TITLE.search(str(value or "")))


def project_key(value: object) -> str:
    """`projNoNorm_`: spaces out, upper case, Latin homoglyphs → Cyrillic, «2000К» ≡ «2000К.1»."""
    normalized = re.sub(r"\s+", "", str(value or "").strip().upper()).translate(_HOMOGLYPHS)
    return re.sub(r"^([1-9]\d*(?:К[А-Я]?|МФ)(?:\.[А-Я]{1,3})?)\.?$", r"\1.1", normalized)


# Two forms of a decimal designation in a name: the six-part one («БЦТС.002.02.00000.201.00») and the classic ЕСКД one —
# developer code, six digits of the classifier, three of the serial, optionally the execution («НСАМ.685621.028»,
# «НСАМ.685621.028-01»; owner 14.12.2026, 389К.3: the pull attached nothing and said nothing). The execution is part
# of the designation: a «-01» drawing is not the drawing of the base assembly.
DECIMAL_DESIGNATION_RE = re.compile(
    r"(?<![А-ЯЁA-Z0-9])(?P<designation>[А-ЯЁA-Z]{2,6}\.(?:\d{3}\.\d{2}\.\d{5}\.\d{3}\.\d{2}|\d{6}\.\d{3}(?:-\d{2,3})?))(?!\d)",
    re.IGNORECASE,
)


def designation_of(name: object) -> str:
    """The decimal designation in a name, casefolded; '' — none."""
    matched = DECIMAL_DESIGNATION_RE.search(str(name or ""))
    return matched.group("designation").casefold() if matched else ""


def item_id(project: object, index: object) -> str:
    """`tcKitItemId_`: артикул изделия = номер проекта + индекс сборки («708К.4» + «КБ1» → «708К.4КБ1»)."""
    return str(project or "").strip() + str(index or "").strip().upper()


@dataclass(frozen=True)
class KitLot:
    """СКЛАД/ГРН/ПАКЕТ: the concrete warehouse lot a technologist picked for the line (owner 02.09.2026)."""

    lot_id: UUID | None
    warehouse: str
    grn: str
    package: str = ""


@dataclass(frozen=True)
class KitComponent:
    article: str
    type: str = ""
    name: str = ""
    link: str = ""
    per_unit: Decimal = Decimal("1")
    scrap_pct: Decimal | None = None  # не задан → `default_scrap(type)`: штучным 0, метражным 5 %
    lot: KitLot | None = None
    # Строку добавил технолог в генераторе (владелец 21.10.2026), а не расчёт: «Обновить из расчёта» её не стирает,
    # убрать её можно тем же путём, каким добавили.
    manual: bool = False
    # Из ERP партнёра (`partner_feed.write_from_partner`): давальческий материал заказчика — не закупается и не
    # выдаётся со склада; поставщик и «в КП» — как у партнёра; `src_per`/`src_scrap` — последние значения партнёра:
    # «на 1 шт» / «% брака», отличные от них, правил человек, и партнёр их не перезаписывает.
    tolling: bool = False
    supplier: str = ""
    in_kp: str = ""
    src_per: Decimal | None = None
    src_scrap: Decimal | None = None
    # «Наименование по КД» у партнёра: вместе с артикулом различает одинаковые артикулы одной КБ (живая лента
    # 04.12.2026 — один артикул на разных местах жгута).
    drawing_name: str = ""

    def __post_init__(self) -> None:
        if self.scrap_pct is None:
            object.__setattr__(self, "scrap_pct", default_scrap(self.type))

    @property
    def unit(self) -> str:
        """Consumption unit, including named metre materials with a generic calc type."""
        return unit_for_type(self.type, f"{self.article} {self.name}")

    def batch(self, run: Decimal, *, unit: str | None = None) -> Decimal:
        """«На партию»: расход × тираж, без запаса на брак, пока `SCRAP_APPLIED` выключен."""
        return batch_quantity(self.per_unit, run, self.scrap_pct if SCRAP_APPLIED else Decimal("0"), unit or self.unit)


@dataclass(frozen=True)
class KitAssembly:
    index: str
    name: str
    run: Decimal
    components: tuple[KitComponent, ...] = ()
    # Строки листа КБn расчёта для генератора (`tcCalcOps_`: длины резки, лужение), прочитанные при заведении или
    # «Обновить из расчёта». None — ещё не читались (карточка старше), тогда генератор прочитает лист сам и запомнит.
    calc_ops: tuple[dict[str, str], ...] | None = None
    # Тираж введён человеком в ERP (владелец 02.12.2026, 115К.5: расчёт говорит 10, заказано 90) — «Обновить из
    # расчёта» его не меняет.
    run_manual: bool = False


@dataclass(frozen=True)
class CalcKitset:
    """What one calculation says: `tcReadCalcKitset_` result."""

    project: str
    customer: str
    calc_source: str
    assemblies: tuple[KitAssembly, ...]


@dataclass(frozen=True)
class KitDocument:
    """КД — attached to the assembly (КБ), not to a spec line: a drawing is issued for the product (TcKd.gs).

    A register row as on the SUPPLYMAP sheet «КД» (№ ПРОЕКТА, КБ, ИМЯ ФАЙЛА, ЗАГРУЖЕНО, КТО); the file itself
    lives in the ERP database (owner, 29.09: off Google Drive). `file_id` / `url` are the historical Drive
    reference of a row attached while КД lived on Drive — read-only; such a row has no bytes (`size` is None)
    until the one-time import (`import_kd_from_drive`) brings them over."""

    id: UUID
    project: str
    item_index: str
    file_name: str
    content_type: str
    size: int | None
    uploaded_at: datetime
    uploaded_by: str
    file_id: str = ""
    url: str = ""

    @property
    def stored(self) -> bool:
        """The bytes are in ERP (downloadable); otherwise only the archived Drive link is left."""
        return self.size is not None


DOCUMENT_KINDS = {HARNESS_CONTENT_TYPE: "harness", HARNESS_UNLINKED_CONTENT_TYPE: "harness_unlinked"}


def document_kind(document: KitDocument) -> str:
    """«harness» — the harness drawing edited in ERP; «harness_unlinked» — such a drawing unlinked from its position;
    «file» — an attached file."""
    return DOCUMENT_KINDS.get((document.content_type or "").split(";")[0].strip(), "file")


def document_json(document: KitDocument) -> dict[str, Any]:
    """A row of the «КД» register as `tcKdByAssembly_` hands it to the card. `stored` — the bytes are in ERP (the
    card links the download); otherwise `url` is the archived Drive link of a row from before the move, read-only.
    `kind` — «harness» for the harness drawing (opened in the drawing editor), «file» otherwise."""
    return {
        "id": str(document.id), "index": document.item_index, "name": document.file_name,
        "size": document.size, "stored": document.stored, "url": document.url or None,
        "uploaded_at": document.uploaded_at.isoformat(), "who": document.uploaded_by,
        "kind": document_kind(document),
    }


@dataclass(frozen=True)
class KitExclusion:
    """«КБ снята с заказа» (владелец 10.12.2026, 663К.3 КБ4 — «совсем»): одна строка `techcard_kit_exclusions`.

    Строка не часть JSON сборок: «Обновить из расчёта» пересобирает сборки, а снятие остаётся (ключ — проект + индекс
    КБ). «Вернуть в заказ» закрывает строку (`restored_*`); повторное снятие — новая строка, история остаётся строками."""

    id: UUID
    item_index: str
    reason: str
    excluded_by: str
    excluded_at: datetime
    restored_by: str | None = None
    restored_at: datetime | None = None

    @property
    def active(self) -> bool:
        return self.restored_at is None


EXCLUSION_REASON_MAX = 1000


FOLDER_URL_MAX = 1024


def clean_folder_url(value: object) -> str:
    """Ссылка на папку проекта: пусто — убрать; иначе http(s)-адрес не длиннее FOLDER_URL_MAX."""
    url = str(value or "").strip()
    if not url:
        return ""
    if len(url) > FOLDER_URL_MAX:
        raise KitsetValidationError(f"Ссылка длиннее {FOLDER_URL_MAX} символов.")
    parts = urlsplit(url)
    if parts.scheme.lower() not in {"http", "https"} or not parts.netloc or any(ch.isspace() for ch in url):
        raise KitsetValidationError("Введите ссылку, начинающуюся с http:// или https://")
    return url


@dataclass(frozen=True)
class Kitset:
    project: str
    customer: str
    calc_source: str
    assemblies: tuple[KitAssembly, ...]
    updated_at: datetime
    updated_by: str
    created_at: datetime
    version: int = 1
    folder_url: str = ""
    # Every exclusion row of the project, restored ones included (history), oldest first; hydrated by the repository.
    exclusions: tuple[KitExclusion, ...] = ()

    @property
    def lines(self) -> int:
        """Rows of «Наборы»: an assembly without composition still takes one row; an excluded КБ takes none."""
        return sum(max(1, len(assembly.components)) for assembly in self.live_assemblies)

    @property
    def live_assemblies(self) -> tuple[KitAssembly, ...]:
        """The assemblies still in the order: all of them less the ones «сняты с заказа»."""
        excluded = {item.item_index for item in self.exclusions if item.active}
        if not excluded:
            return self.assemblies
        return tuple(item for item in self.assemblies if item.index.strip().upper() not in excluded)

    def exclusion(self, index: str) -> KitExclusion | None:
        """The active exclusion of the КБ, None when the КБ is in the order."""
        wanted = str(index or "").strip().upper()
        return next((item for item in self.exclusions if item.active and item.item_index == wanted), None)

    def excluded(self, index: str, *, reason: str, who: str, now: datetime) -> Kitset:
        """«Снять с заказа»: the КБ leaves the order with a reason, who and when. Refused for an unknown КБ, an empty
        reason and a КБ already excluded. Readers and the command (refusals by kits, tasks, goods) come later."""
        assembly = self._assembly_or_fail(index)
        text = re.sub(r"\s+", " ", str(reason or "")).strip()
        if not text:
            raise KitsetValidationError("Укажите причину, по которой КБ снимается с заказа.")
        if len(text) > EXCLUSION_REASON_MAX:
            raise KitsetValidationError(f"Причина длиннее {EXCLUSION_REASON_MAX} символов.")
        who = str(who or "").strip()
        if not who:
            raise KitsetValidationError("Не указано, кто снимает КБ с заказа.")
        key = assembly.index.strip().upper()
        if self.exclusion(key) is not None:
            raise KitsetValidationError(f"{assembly.index} уже снята с заказа.")
        row = KitExclusion(id=uuid4(), item_index=key, reason=text, excluded_by=who, excluded_at=now)
        return replace(
            self, exclusions=(*self.exclusions, row), updated_at=now, updated_by=who, version=self.version + 1,
        )

    def restored(self, index: str, *, who: str, now: datetime) -> Kitset:
        """«Вернуть в заказ»: the active exclusion row is closed (who, when); the row itself stays as history."""
        wanted = str(index or "").strip().upper()
        current = self.exclusion(wanted)
        if current is None:
            raise KitsetValidationError(f"{wanted or index} не снята с заказа.")
        who = str(who or "").strip()
        if not who:
            raise KitsetValidationError("Не указано, кто возвращает КБ в заказ.")
        if _before(now, current.excluded_at):
            raise KitsetValidationError("Время возврата раньше времени снятия.")
        closed = replace(current, restored_by=who, restored_at=now)
        return replace(
            self, exclusions=tuple(closed if item is current else item for item in self.exclusions),
            updated_at=now, updated_by=who, version=self.version + 1,
        )

    def assembly(self, index: str) -> KitAssembly | None:
        wanted = str(index or "").strip().upper()
        return next((item for item in self.assemblies if item.index.upper() == wanted), None)

    def with_edits(self, edits: Iterable[dict[str, Any]], *, who: str, now: datetime) -> tuple[Kitset, int]:
        """`tcKitsetSaveEdits`: [{index, art, per, scrap, name?, link?, lot?}] — structure is not touched.

        per/scrap/name/link/lot missing or None = unchanged; lot {} or "" clears the binding (the person changed their
        mind). per/scrap are checked (`edit_number`): a wrong number refuses the whole save, it is never stored as 0.
        `base` {cell: value the screen read} — a cell changed since is refused (`KitsetCellConflict`).
        `pos` — the row's place in its КБ (the card gives it): two rows of one article in a КБ are edited one by one;
        a `pos` whose row is not that article any more is refused (`KitsetCellConflict`, «row»). Without `pos` every
        row of the article in the КБ is edited, as before.
        """
        wanted: dict[tuple[str, str], dict[str, Any]] = {}
        placed: dict[tuple[str, int], dict[str, Any]] = {}
        for edit in edits:
            index, art = str(edit.get("index") or "").strip(), str(edit.get("art") or "").strip()
            if edit.get("pos") is not None:
                try:
                    pos = int(edit["pos"])
                except (TypeError, ValueError) as error:
                    raise KitsetValidationError("Место строки передано не числом") from error
                assembly = self.assembly(index)
                found = assembly.components[pos] if assembly is not None and 0 <= pos < len(assembly.components) else None
                if found is None or found.article != art:
                    raise KitsetCellConflict(
                        f"Строки {index or 'КБ'} изменились с момента загрузки — «{art}» не на прежнем месте. Обновите страницу.",
                        "row", None,
                    )
                first = next(i for i, row in enumerate(assembly.components) if row.article == art)
                if "lot" in edit and pos != first:
                    # Резерв ГРН ведётся по первой строке артикула в КБ (`kitset_reserve.row_wants`).
                    raise KitsetValidationError(
                        f"«{art}» в {assembly.index} не одной строкой: ГРН выбирайте в первой строке этого артикула."
                    )
                placed[(assembly.index, pos)] = edit
            else:
                wanted[(index, art)] = edit
        updated = 0
        assemblies = []
        for assembly in self.assemblies:
            components = []
            for pos, component in enumerate(assembly.components):
                edit = placed.get((assembly.index, pos)) or wanted.get((assembly.index, component.article))
                if edit is None:
                    components.append(component)
                    continue
                if isinstance(edit.get("base"), Mapping):
                    _check_base(component, edit["base"], self.updated_by)
                changed = component
                if edit.get("per") is not None:
                    changed = replace(changed, per_unit=edit_number(edit["per"], "per"))
                if edit.get("scrap") is not None:
                    changed = replace(changed, scrap_pct=edit_number(edit["scrap"], "scrap"))
                if edit.get("name") is not None:
                    changed = replace(changed, name=str(edit["name"]))
                if edit.get("link") is not None:
                    changed = replace(changed, link=str(edit["link"]))
                if "lot" in edit and edit["lot"] is not None:
                    changed = replace(changed, lot=_lot(edit["lot"]))
                components.append(changed)
                updated += 1
            assemblies.append(replace(assembly, components=tuple(components)))
        return replace(
            self, assemblies=tuple(assemblies), updated_at=now, updated_by=who, version=self.version + 1,
        ), updated

    def with_component(self, index: str, component: KitComponent, *, who: str, now: datetime) -> Kitset:
        """Технолог добавил комплектующее в состав КБ: строка встаёт в конец (позиции строк расчёта не сдвигаются) и
        дальше идёт как любая строка набора — в «Проекты», резерв ГРН и заявку на комплектацию."""
        assembly = self._assembly_or_fail(index)
        article = component.article.strip()
        if not article:
            raise KitsetValidationError("Укажите артикул комплектующего.")
        if component.per_unit <= 0:
            raise KitsetValidationError("Количество на изделие должно быть больше нуля.")
        if any(item.article == article for item in assembly.components):
            raise KitsetValidationError(f"В {assembly.index} уже есть «{article}» — его количество правится в «Спецификации» проекта.")
        added = replace(component, article=article, name=component.name.strip(), type=component.type.strip(), manual=True)
        return self._with_assembly(replace(assembly, components=(*assembly.components, added)), who=who, now=now)

    def without_component(self, index: str, article: str, *, who: str, now: datetime) -> Kitset:
        """Убрать строку, добавленную технологом; строка расчёта убирается только в самом расчёте."""
        assembly = self._assembly_or_fail(index)
        wanted = str(article or "").strip()
        found = next((item for item in assembly.components if item.article == wanted), None)
        if found is None:
            raise KitsetValidationError(f"В {assembly.index} нет «{wanted}».")
        if not found.manual:
            raise KitsetValidationError(f"«{wanted}» пришёл из расчёта — уберите его в расчёте и обновите проект.")
        rest = tuple(item for item in assembly.components if item is not found)
        return self._with_assembly(replace(assembly, components=rest), who=who, now=now)

    def with_run(self, index: str, run: object, *, who: str, now: datetime) -> Kitset:
        """Тираж КБ, введённый человеком: целое число от 1; дальше «Обновить из расчёта» его не трогает.
        Тот же тираж ещё раз (пересчёт заявки и «Заказано» следом) карточку не меняет: ни отметки «вручную», ни версии —
        иначе пересчёт тихо отрезал бы КБ от тиража партнёра и расчёта."""
        assembly = self._assembly_or_fail(index)
        try:
            value = Decimal(str(run).strip().replace(",", ".")) if run is not None else None
        except InvalidOperation:
            value = None
        if value is None or not value.is_finite() or value != value.to_integral_value() or value < 1:
            raise KitsetValidationError("Тираж — целое число от 1.")
        if value > RUN_MAX:
            raise KitsetValidationError(f"Тираж больше {RUN_MAX} — проверьте число.")
        if Decimal(int(value)) == assembly.run:
            return self
        return self._with_assembly(
            replace(assembly, run=Decimal(int(value)), run_manual=True), who=who, now=now,
        )

    def _assembly_or_fail(self, index: str) -> KitAssembly:
        assembly = self.assembly(index)
        if assembly is None:
            raise KitsetValidationError(f"В проекте «{self.project}» нет сборки «{index}».")
        return assembly

    def _with_assembly(self, changed: KitAssembly, *, who: str, now: datetime) -> Kitset:
        assemblies = tuple(changed if item.index == changed.index else item for item in self.assemblies)
        return replace(self, assemblies=assemblies, updated_at=now, updated_by=who, version=self.version + 1)


def _before(left: datetime, right: datetime) -> bool:
    """`left < right` as moments; SQLite hands a timestamp back without its zone — the shop wall clock `shop_now` wrote."""
    return as_utc(shop_moment(left)) < as_utc(shop_moment(right))


def _lot(value: Any) -> KitLot | None:
    if not value:
        return None
    if not isinstance(value, dict):
        raise KitsetValidationError("Партия склада передана не в том виде")
    grn = str(value.get("grn") or "").strip()
    if not grn:
        return None
    lot_id = value.get("lot_id")
    return KitLot(
        lot_id=UUID(str(lot_id)) if lot_id else None,
        warehouse=str(value.get("warehouse") or "").strip(),
        grn=grn,
        package=str(value.get("package") or "").strip(),
    )


def _with_stored(fresh: KitComponent, stored: KitComponent) -> KitComponent:
    """A calculation row with what the stored row of it holds."""
    return replace(
        fresh,
        per_unit=stored.per_unit,
        scrap_pct=stored.scrap_pct,
        name=stored.name or fresh.name,
        link=stored.link or fresh.link,
        lot=stored.lot,
    )


def _dropped_note(index: str, article: str, stored: list[KitComponent], fresh: list[KitComponent]) -> str:
    """What the rows of an article held before the calculation changed their number. The card does not keep whether a value
    was typed or came from an earlier calculation, so every row is named with its number; «% брака» and ссылка only when the
    calculation cannot have given them now."""
    links = {row.link for row in fresh}
    held = []
    for row in stored:
        name = f"«{row.name or article}»"
        text = f"{name} на 1 шт {_display(row.per_unit)}"
        if row.scrap_pct != default_scrap(row.type):
            text += f", % брака {_display(row.scrap_pct)}"
        if row.link and row.link not in links:
            text += f", ссылка {row.link}"
        held.append(text)
        if row.lot is not None:
            held.append(f"ГРН {row.lot.grn} снят с {name}")
    return (f"{index}, артикул {article}: в расчёте изменилось число строк — значения взяты из расчёта. "
            f"Было: {'; '.join(held)}. Проверьте и задайте заново.")


def _comma(value: Decimal) -> str:
    return _display(value).replace(".", ",")


def _named(names: Iterable[str], limit: int = 8) -> str:
    listed = list(dict.fromkeys(names))
    more = len(listed) - limit
    return ", ".join(listed[:limit]) + (f" и ещё {more}" if more > 0 else "")


def index_key(index: object) -> str:
    """How `Kitset.assembly` and the exclusion rows compare КБ indexes."""
    return str(index or "").strip().upper()


def _kept_notes(index: str, kept: list[tuple[KitComponent, KitComponent]]) -> list[str]:
    """What stayed as the card holds it although the calculation says otherwise: (the calculation's row, the card's row).
    Every quantity is named with both numbers — the kit and the purchase go by the card's; names and links by article.
    «% брака» is not compared: the calculation has no such column."""
    notes = []
    retyped = [f"{fresh.article}: «{was.type}» → «{fresh.type}»" for fresh, was in kept if fresh.type != was.type]
    if retyped:
        notes.append(f"{index}: тип строк изменён по расчёту: {_named(retyped)}.")
    filled = [fresh.article for fresh, was in kept
              if (fresh.name and not was.name) or (fresh.link and not was.link)]
    if filled:
        notes.append(f"{index}: пустые наименование или ссылка заполнены из расчёта: {_named(filled)}.")
    articles = [fresh.article for fresh, _ in kept]
    numbers = [
        f"{fresh.article}{f' «{was.name}»' if articles.count(fresh.article) > 1 and was.name else ''} — "
        f"в расчёте {_comma(fresh.per_unit)}, в карточке {_comma(was.per_unit)}"
        for fresh, was in kept if fresh.per_unit != was.per_unit
    ]
    if numbers:
        notes.append(f"{index}: «на 1 шт» оставлено как в карточке: {'; '.join(numbers)}. "
                     "Нужно число из расчёта — поправьте в «Спецификации».")
    for field_name, words in (("name", "наименование оставлено"), ("link", "ссылка оставлена")):
        other = [
            fresh.article for fresh, was in kept
            if getattr(was, field_name) and getattr(fresh, field_name)
            and getattr(was, field_name) != getattr(fresh, field_name)
        ]
        if other:
            notes.append(f"{index}: {words} как в карточке, в расчёте другое: {_named(other)}.")
    return notes


def _change_notes(before: KitAssembly, after: KitAssembly, fresh: KitAssembly) -> list[str]:
    """What the calculation changed in the КБ (its name, run, rows) and a run it could not change."""
    index = after.index
    notes = []
    if before.name != after.name:
        notes.append(f"{index}: название «{before.name}» → «{after.name}».")
    if before.run != after.run:
        notes.append(f"{index}: тираж {_comma(before.run)} → {_comma(after.run)} по расчёту.")
    elif after.run_manual and fresh.run != after.run:
        notes.append(f"{index}: тираж {_comma(after.run)} введён вручную и оставлен, в расчёте {_comma(fresh.run)}.")
    had, has = ({row.article for row in item.components} for item in (before, after))
    added = [row.article for row in after.components if row.article not in had]
    if added:
        notes.append(f"{index}: новые строки из расчёта: {_named(added)}.")
    bound = {row.article for row in before.components if row.lot is not None}  # named with their ГРН by the other note
    gone = [row.article for row in before.components if row.article not in has | bound]
    if gone:
        notes.append(f"{index}: строк больше нет в расчёте, убраны: {_named(gone)}.")
    if before.calc_ops != after.calc_ops:
        notes.append(f"{index}: строки листа {index} расчёта (длины резки, лужение) "
                     f"{'прочитаны' if before.calc_ops is None else 'изменились и взяты из расчёта'}.")
    return notes


def same_content(left: Kitset, right: Kitset) -> bool:
    """Two versions of a card that differ in nothing but who saved them last and when."""
    return replace(left, updated_at=right.updated_at, updated_by=right.updated_by, version=right.version) == right


def refresh_from_calc(
    data: CalcKitset, current: Kitset | None, *, who: str, now: datetime, keep_manual_run: bool = True,
) -> tuple[Kitset, tuple[str, ...]]:
    """`tcKitsetWrite_(keepEdits=true)`: rows rebuilt from the calculation, a person's numbers kept. → (the card, what the
    person must know: what changed, what was kept against the calculation, what was not kept). An unchanged calculation
    over an unedited card says nothing.

    Kept per КБ + артикул, row by row: на 1 шт и % брака always; наименование and ссылка when the person filled them
    (введённое сильнее расчёта); the lot binding (расчёт про склад ничего не знает). An article with as many rows as before
    keeps them in order, each its own. When the calculation has more or fewer rows of the article, nothing tells which row is
    which — names and numbers may be a person's edits — so none is guessed: the rows are the calculation's, and what the
    stored ones held is named (`_dropped_note`). Rows the technologist added (`manual`) stay at the end of their КБ; once the
    calculation lists the same article, its row takes over. A run typed in ERP (`run_manual`) stays too — unless
    `keep_manual_run` is off (the rows are typed anew).

    A КБ the calculation no longer has stays in the card as it stands, after the calculation's ones, with its composition, КД
    and ТК (обход 26.12.2026: it vanished without a word while its kit request stayed on the board). Whether it leaves the
    order, and what the person reads about it, is decided by `workflows.kitset_refresh` — it needs the КБ's requests, tasks and
    goods.
    """
    stored: dict[tuple[str, str], list[KitComponent]] = {}
    for assembly in current.assemblies if current is not None else ():
        for component in assembly.components:
            stored.setdefault((assembly.index, component.article), []).append(component)
    notes: list[str] = []
    if current is not None and data.customer != current.customer:
        notes.append(f"Заказчик: «{current.customer}» → «{data.customer}».")
    if current is not None and data.calc_source != current.calc_source:
        notes.append("Ссылка на расчёт в карточке заменена.")
    assemblies = []
    for assembly in data.assemblies:
        kept: list[tuple[KitComponent, KitComponent]] = []
        components = list(assembly.components)
        places: dict[str, list[int]] = {}
        for place, component in enumerate(components):
            places.setdefault(component.article, []).append(place)
        for article, mine in places.items():
            before = stored.get((assembly.index, article), [])
            if not before:
                continue
            if len(before) != len(mine):
                notes.append(_dropped_note(assembly.index, article, before, [components[place] for place in mine]))
                continue
            for place, was in zip(mine, before):
                kept.append((components[place], was))
                components[place] = _with_stored(components[place], was)
        previous = current.assembly(assembly.index) if current is not None else None
        listed = {component.article for component in components}
        components += [item for item in (previous.components if previous else ()) if item.manual and item.article not in listed]
        ops = assembly.calc_ops
        if ops is None and previous is not None:
            ops = previous.calc_ops
        run, run_manual = assembly.run, False
        if keep_manual_run and previous is not None and previous.run_manual:
            run, run_manual = previous.run, True
        assemblies.append(replace(
            assembly, components=tuple(components), calc_ops=ops, run=run, run_manual=run_manual,
        ))
        if current is None:
            continue
        if current.exclusion(assembly.index) is not None:  # nothing is picked or bought for it: one line is enough
            if previous is not None and previous != assemblies[-1]:
                notes.append(f"{assembly.index} (снята с заказа): данные обновлены по расчёту.")
            continue
        if previous is None:
            notes.append(f"{assembly.index} добавлена из расчёта: тираж {_comma(run)}, строк состава {len(components)}.")
            continue
        said = [*_change_notes(previous, assemblies[-1], assembly), *_kept_notes(assembly.index, kept)]
        after = assemblies[-1].components
        if [row.article for row in after] != [row.article for row in previous.components] \
                and sorted(row.article for row in after) == sorted(row.article for row in previous.components):
            said.append(f"{assembly.index}: порядок строк взят из расчёта.")
        notes += said
    in_calc = {index_key(assembly.index) for assembly in data.assemblies}
    assemblies += [item for item in (current.assemblies if current else ()) if index_key(item.index) not in in_calc]
    listed = {(assembly.index, component.article) for assembly in assemblies for component in assembly.components}
    notes += [f"{index}: ГРН {row.lot.grn} снят с «{row.name or article}»: строки больше нет в расчёте."
              for (index, article), rows in stored.items() if (index, article) not in listed
              for row in rows if row.lot is not None]
    return Kitset(
        project=data.project,
        customer=data.customer,
        calc_source=data.calc_source,
        assemblies=tuple(assemblies),
        updated_at=now,
        updated_by=who,
        created_at=current.created_at if current is not None else now,
        version=current.version + 1 if current is not None else 1,
        folder_url=current.folder_url if current is not None else "",
        # Снятие КБ с заказа живёт своими строками, не в JSON сборок: обновление из расчёта его не снимает.
        exclusions=current.exclusions if current is not None else (),
    ), tuple(notes)


def write_from_calc(
    data: CalcKitset, current: Kitset | None, *, who: str, now: datetime, keep_manual_run: bool = True,
) -> Kitset:
    """`refresh_from_calc` without its notes."""
    return refresh_from_calc(data, current, who=who, now=now, keep_manual_run=keep_manual_run)[0]


def manual_kitset(
    *, project: str, customer: str, assemblies: Iterable[dict[str, Any]], who: str, now: datetime,
    current: Kitset | None = None,
) -> Kitset:
    """A card without a calculation file: the same rows typed in (index, name, run, composition)."""
    parsed = []
    for item in assemblies:
        index = str(item.get("index") or "").strip().upper()
        if not index:
            continue
        parsed.append(KitAssembly(
            index=index,
            name=str(item.get("name") or "").strip(),
            run=kit_number(item.get("run")),
            components=tuple(
                KitComponent(
                    article=str(component.get("art") or "").strip(),
                    type=str(component.get("type") or "").strip(),
                    name=str(component.get("name") or "").strip(),
                    link=str(component.get("link") or "").strip(),
                    per_unit=kit_number(component.get("per")) or Decimal("1"),
                    scrap_pct=(
                        kit_number(component.get("scrap")) if component.get("scrap") not in (None, "") else None
                    ),
                )
                for component in item.get("components") or []
                if str(component.get("art") or "").strip()
            ),
        ))
    if not parsed:
        raise KitsetValidationError("Нужна хотя бы одна сборка с индексом")
    return write_from_calc(
        CalcKitset(project=project, customer=customer, calc_source="", assemblies=tuple(parsed)),
        current, who=who, now=now, keep_manual_run=False,
    )


# ── Сортировка списка (kitSortList_) ──────────────────────────────────────


def sort_kitsets(rows: list[dict[str, Any]], by: str, statuses: list[str]) -> list[dict[str, Any]]:
    """Portal list order: fresh first (default), old first, by status, by number, by customer."""

    def updated(row: dict[str, Any]) -> float:
        value = row.get("updated_at")
        return value.timestamp() if isinstance(value, datetime) else 0.0

    def rank(row: dict[str, Any]) -> int:
        return statuses.index(row["status"]) if row.get("status") in statuses else 999

    if by == "upd_asc":
        return sorted(rows, key=updated)
    if by == "status":
        return sorted(rows, key=lambda row: (rank(row), -updated(row)))
    if by == "no":
        return sorted(rows, key=lambda row: _natural(row["project"]))
    if by == "customer":
        return sorted(rows, key=lambda row: (str(row.get("customer") or "").casefold(), -updated(row)))
    return sorted(rows, key=updated, reverse=True)


def _natural(value: str) -> list:
    return [int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", str(value))]


# ── Снабжение проекта (tcKitsetSupply_) ───────────────────────────────────


@dataclass(frozen=True)
class SupplyRow:
    """One row of the purchase chain tied to the project: where it is and in which status."""

    article: str
    where: str  # «Запрос» · «Закупка» · «Приёмка»
    status: str
    source_id: str = ""
    received: bool = False
    # A row without an article (a manual request) is matched by its name within the project.
    name: str = ""
    # What the row still brings to the project (a request not yet in procurement, the live procurement line not yet
    # accepted): «В закупке» of the position. Accepted goods are counted on the shelf or in the kit instead.
    open_quantity: Decimal = Decimal("0")
    unit: str = ""


@dataclass(frozen=True)
class SupplyStock:
    """A quantity of the item the project already has: a free warehouse lot, the project's kit lines, or what its
    procurement marked «Есть на складе, без ГРН». `off_book` — a kit line marked «есть, не заведено» (no lot): it
    takes from that same unbooked stock, so it uses up the procurement's «без ГРН» instead of adding to it."""

    article: str
    name: str
    quantity: Decimal
    off_book: bool = False
    issued: Decimal = Decimal("0")  # of `quantity`, issued (less what came back good); the rest awaits handout
    unit: str = ""


@dataclass(frozen=True)
class SupplyLine:
    article: str
    name: str
    kbs: tuple[str, ...]
    need: Decimal
    grn: str
    stage: str
    received: bool
    rows: tuple[SupplyRow, ...] = field(default_factory=tuple)
    item_type: str = ""  # of the first spec line with this article
    ordered: Decimal = Decimal("0")  # «В закупке»: open requests and procurement lines of the project
    free: Decimal = Decimal("0")  # «Свободно»: free stock (with the project's own reserves) under this item
    kitted: Decimal = Decimal("0")  # reserved, issued or marked off-book in the project's kits
    issued: Decimal = Decimal("0")  # of `kitted`, already issued from the warehouse (less what came back good)
    # «Без ГРН»: procurement covered it «Есть на складе, без ГРН» — on the shelf, in no lot, reserved nowhere; less
    # what the project's kits marked «есть, не заведено» (the same unbooked goods, never counted twice).
    off_book: Decimal = Decimal("0")
    link: str = ""  # the first supplier link of the position in the spec
    # Where the shown «Наименование» comes from (`app.workflows.item_names`): ref | stock | spec | site | "" (unknown),
    # and the tooltip that says so (or why no name was found).
    name_source: str = ""
    name_hint: str = ""
    unit: str = ""
    key: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "unit", unit_for_type(self.item_type, f"{self.article} {self.name}", unit=self.unit))
        if not self.key:
            object.__setattr__(self, "key", self.article)

    @property
    def short(self) -> Decimal:
        """«Не хватает»: need − free stock − in procurement − already in the kits − on the shelf without a ГРН, never
        below zero."""
        return max(self.need - self.free - self.ordered - self.kitted - self.off_book, Decimal("0"))


@dataclass(frozen=True)
class SupplyState:
    """One word of «Стадия» on «Снабжение», its tone and a tooltip with the numbers behind it."""

    key: str  # short | issued | kitting | procurement | received | outside | stock | none
    label: str
    tone: str  # ok | warn | danger | info | neutral
    hint: str


_PROCUREMENT_PLACES = ("Закупка", "Приёмка")


def supply_state(line: SupplyLine) -> SupplyState:
    """The position's state in one word (owner, 12.10.2026: «если заведено без кнопки в закупку — значит это куплено вне
    системы»), first that holds:

    - «Не хватает N» — need − free − without ГРН − in procurement − in the kits is still above zero (the checkbox);
    - «Выдано в производство» — the project's kits already issued the whole need from the warehouse (owner 17.10.2026:
      «почему пишется в комплектации, если оно уже выдано»);
    - «В комплектации» — the project's kits cover the whole need, part of it still awaiting handout;
    - «В закупке» — an ERP procurement line of the position is still open;
    - «Принято на склад» — procurement brought it and receiving accepted it;
    - «Куплено вне системы» — only purchase requests, none handed to procurement («В закупку» never pressed);
    - «Со склада» — free stock (or the stock procurement marked «без ГРН») covers it, no purchase in ERP.
    """
    def n(value: Decimal) -> str:
        return _display(value).replace(".", ",")

    numbers = (
        f"Нужно {n(line.need)} · свободно {n(line.free)} · без ГРН {n(line.off_book)} · в закупке {n(line.ordered)}"
        f" · в комплектации {n(line.kitted)}"
    )
    if line.need <= 0:
        return SupplyState("none", "Нет потребности", "neutral", numbers)
    if line.short > 0:
        return SupplyState(
            "short", f"Не хватает {n(line.short)}", "danger", f"{numbers} → не хватает {n(line.short)}",
        )
    if line.issued >= line.need:
        return SupplyState(
            "issued", "Выдано в производство", "ok",
            f"Выдано со склада по комплектации проекта: {n(line.issued)} из {n(line.need)} · {numbers}",
        )
    if line.kitted >= line.need:
        return SupplyState(
            "kitting", "В комплектации", "ok",
            f"По комплектации проекта: выдано {n(line.issued)}, к выдаче {n(line.kitted - line.issued)} из {n(line.need)}"
            f" · {numbers}",
        )
    procurement = [row for row in line.rows if row.where in _PROCUREMENT_PLACES]
    rows_text = "; ".join(f"{row.source_id} · {row.where} · {row.status}" for row in line.rows if row.source_id)
    open_lines = [row for row in procurement if not row.received and not row.status.endswith("без ГРН")]
    if open_lines:
        return SupplyState("procurement", "В закупке", "warn", f"В закупке {n(line.ordered)}: {rows_text} · {numbers}")
    if any(row.received for row in procurement):
        return SupplyState("received", "Принято на склад", "ok", f"Принято по закупке: {rows_text} · {numbers}")
    if line.rows and not procurement:
        return SupplyState(
            "outside", "Куплено вне системы", "neutral",
            f"Заявка без «В закупку» — закупки в ERP нет: {rows_text} · {numbers}",
        )
    if line.off_book > 0 and line.free < line.need:
        return SupplyState(
            "stock", "Со склада", "info", f"Закупка отметила «Есть на складе, без ГРН»: {n(line.off_book)} · {numbers}",
        )
    return SupplyState("stock", "Со склада", "info", f"Свободно на складе {n(line.free)} из нужных {n(line.need)} · {numbers}")


_SUPPLY_RANK = {"Запрос": 1, "Закупка": 2, "Приёмка": 3}


def _article_key(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold()


def _supply_match(lines: dict[str, dict[str, Any]], article: object, name: object, unit: str = "") -> str | None:
    """The spec position an item belongs to. With an article: the КД article, then the article actually used
    (`kit_article`) — a description is never taken for an article. Without one (a manual request): its name
    against the position's article or name."""
    if unit:
        lines = {key: line for key, line in lines.items() if line["unit"] == normalize_unit(unit)}
    art = _article_key(article)
    if art:
        if art in lines:
            return art
        return next((key for key, line in lines.items() if art == _article_key(line["article"]) or art in line["used"]), None)
    label = _article_key(name)
    if not label:
        return None
    if label in lines:
        return label
    return next((key for key, line in lines.items()
                 if label == _article_key(line["article"]) or label in line["names"] or label in line["used"]), None)


def supply_lines(
    kitset: Kitset, rows: Iterable[SupplyRow], stock: Iterable[SupplyStock] = (),
    kitted: Iterable[SupplyStock] = (), off_book: Iterable[SupplyStock] = (), absent: Iterable[SupplyStock] = (),
    *, off_book_taken: Iterable[SupplyStock] = (), reference_units: Mapping[str, str] | None = None,
) -> tuple[SupplyLine, ...]:
    """Positions of the spec against purchasing, keyed by the КД article (the one key calc and purchase share).

    A row replaced in the calc (`kit_article`: the wire in «Наименование» differs from the КД one) is bought as the
    item actually used, so purchases under either article count for the position. A row without an article counts
    by its name. Each row, lot and kit line counts for one position only. `off_book` — procurement covers «Есть на
    складе, без ГРН» (no lot holds them, so they are in no `stock`): they count for the position less the kit lines
    marked «есть, не заведено» of it; bound to a ГРН, a cover leaves them and is counted with its lot instead.
    `off_book_taken` — «есть, не заведено» of kits that do not count for the position: only taken off `off_book`.
    `absent` — kit lines the storekeeper marked «нет на складе» (owner 12.10.2026): the shelf does not have what the
    books show, so «Свободно» of the position drops by them (never below zero) and the need shows as «Не хватает».
    Stage = the LATEST row of the position (one bought, another still requested → it is on its way);
    no rows → «со склада» if the spec has a ГРН or the line is already kitted (reserved/issued/off-book), else «не заведено».
    """
    lines: dict[str, dict[str, Any]] = {}
    for assembly in kitset.live_assemblies:
        for component in assembly.components:
            key = _article_key(component.article)
            if not key or component.tolling or is_printer_consumable(component):
                continue
            unit = component_unit(component, reference_units)
            line = lines.get(key)
            if line is not None and line["unit"] != unit:
                # Same article in different units in different КБ: never summed — its own position per unit, so one
                # inconsistent row does not take the whole supply screen down.
                key = f"{key}\x1f{unit}"
                line = lines.get(key)
            if line is None:
                line = lines[key] = {
                    "article": component.article, "name": component.name, "type": component.type, "kbs": [],
                    "unit": unit,
                    "link": component.link.strip(),
                    "need": Decimal("0"), "grn": "", "rows": (), "used": set(), "names": set(),
                    "free": Decimal("0"), "kitted": Decimal("0"), "off_book": Decimal("0"),
                    "kitted_off_book": Decimal("0"), "absent": Decimal("0"), "issued": Decimal("0"),
                }
            used = _article_key(kit_article(component.article, component.name)["art"])
            if used != key:
                line["used"].add(used)
            if _article_key(component.name):
                line["names"].add(_article_key(component.name))
            if not line["link"] and component.link.strip():
                line["link"] = component.link.strip()
            if assembly.index and assembly.index not in line["kbs"]:
                line["kbs"].append(assembly.index)
            line["need"] = (line["need"] + component.batch(assembly.run, unit=unit)).quantize(Decimal("0.01"))
            if component.lot and component.lot.grn and not line["grn"]:
                line["grn"] = component.lot.grn
    for row in rows:
        key = _supply_match(lines, row.article, row.name, row.unit)
        if key is not None:
            lines[key]["rows"] += (row,)
    for items, field_name in ((stock, "free"), (kitted, "kitted"), (off_book, "off_book"), (absent, "absent")):
        for item in items:
            key = _supply_match(lines, item.article, item.name, item.unit)
            if key is not None and item.quantity > 0:
                lines[key][field_name] += item.quantity
                if field_name == "kitted" and item.off_book:
                    lines[key]["kitted_off_book"] += item.quantity
                if field_name == "kitted":
                    lines[key]["issued"] += min(item.issued, item.quantity)
    for item in off_book_taken:
        key = _supply_match(lines, item.article, item.name, item.unit)
        if key is not None and item.quantity > 0:
            lines[key]["kitted_off_book"] += item.quantity
    article_units: dict[str, set[str]] = {}
    for line in lines.values():
        article_units.setdefault(_article_key(line["article"]), set()).add(line["unit"])
    result = []
    for line in lines.values():
        found = line["rows"]
        best = None
        for row in found:
            if best is None or _SUPPLY_RANK[row.where] > _SUPPLY_RANK[best.where]:
                best = row
        if best is not None:
            stage = best.where + (f" · {best.status}" if best.status else "")
        else:
            stage = "со склада" if line["grn"] or line["kitted"] > 0 else "не заведено"
        result.append(SupplyLine(
            article=line["article"], name=line["name"], kbs=tuple(line["kbs"]), need=line["need"],
            key=(f"{_article_key(line['article'])}\x1f{line['unit']}"
                 if len(article_units[_article_key(line["article"])]) > 1 else line["article"]),
            grn=line["grn"], stage=stage, received=any(row.where == "Приёмка" and row.received for row in found),
            rows=found, item_type=line["type"], unit=line["unit"],
            ordered=sum((row.open_quantity for row in found), Decimal("0")),
            free=max(line["free"] - line["absent"], Decimal("0")), kitted=line["kitted"], issued=line["issued"],
            off_book=max(line["off_book"] - line["kitted_off_book"], Decimal("0")), link=line["link"],
        ))
    return tuple(result)


# ── Отправить на комплектацию (issueKitsetTasks_) ─────────────────────────


@dataclass(frozen=True)
class KitIssueItem:
    name: str
    article: str
    need: Decimal
    lot: KitLot | None
    unit: str


@dataclass(frozen=True)
class KitIssueTask:
    index: str
    purpose: str
    items: tuple[KitIssueItem, ...]
    waiting: tuple[str, ...]


def component_unit(component: KitComponent, reference_units: Mapping[str, str] | None = None) -> str:
    """Reference units are keyed by normalized material article; no purchase-pack conversion."""
    article = kit_article(component.article, component.name)["art"]
    reference = (reference_units or {}).get(_article_key(article), "")
    return unit_for_type(component.type, f"{component.article} {component.name}", reference_unit=reference)


_CABLE_LEAD = re.compile(r"\s*(?:кабел(?:ь|и)|провода?|шлейфы?|жгуты?)\b", re.I)


def _is_label_tape(component: KitComponent) -> bool:
    """Same rule as tcGenMarks.coaxMarkDefaults: printer labels and ribbons, not ordinary mounting tapes. A row named as a
    cable is never tape: «Кабель ленточный …, маркировка синяя»."""
    if _CABLE_LEAD.match(component.name.strip() or component.article):
        return False
    text = f"{component.type} {component.article} {component.name}"
    return bool(re.search(r"лент", text, re.I) and re.search(r"vell|vl-s641|этикет|маркиров", text, re.I))


# The whole text of a printed mark, nothing after it: «Маркировка» alone or with ONE of — a quoted print with an optional
# tube size, a tube size, what is marked, a designator (XS5).
_TUBE_SIZE = r"\d+(?:[.,]\d+)?\s*/\s*\d+(?:[.,]\d+)?\s*мм"
_PRINTED_MARK = re.compile(
    r"маркировка(?:"
    rf"\s*(?:\"[^\"]+\"|«[^»]+»)(?:\s*{_TUBE_SIZE})?"
    rf"|\s+(?:{_TUBE_SIZE}|кабеля|провода|жгута|соединителей|разъ[её]ма|разъ[её]мов|флажок|децимальный\s+номер"
    r"|[a-zа-яё]{1,3}\d{1,3})"
    r")?", re.I,
)
_POSITION = re.compile(r"поз\.?\s*\d+", re.I)


def is_printed_mark(article: str, name: str) -> bool:
    """A mark the shop prints itself (owner 22.12.2026, 820К.: «Маркировка 2/1мм — 6928 шт» in every kit). A whitelist:
    the name is one of the known texts of a mark (`_PRINTED_MARK`) and the article adds nothing — empty, «поз. N», the
    name again or such a text too. Anything else («Маркировка клемм WAGO», article «248-501») stays in the kit: an
    extra row is safer than a lost part. A row without a name goes by its article, as in the kit request."""
    article, name = str(article or "").strip(), str(name or "").strip()
    if not _PRINTED_MARK.fullmatch(name or article):
        return False
    return not article or bool(_POSITION.fullmatch(article) or _PRINTED_MARK.fullmatch(article))


def is_printer_consumable(component: KitComponent) -> bool:
    """What the marking printer uses up — its tape and the marks printed on it — stays in the specification but is
    never picked, reserved, supplied or bought by the composition. A mark row with a bound ГРН is real stock and goes
    on as any row; the tape is skipped with a ГРН too, as before."""
    return _is_label_tape(component) or (component.lot is None and is_printed_mark(component.article, component.name))


_SKIP_WORDS = {
    "tolling": "давальческие",
    "printer": "расходник маркиратора",
    "zero": "с нулевой потребностью",
}


def _issue_skip_cause(component: KitComponent, assembly: KitAssembly) -> str | None:
    """Why a composition row never reaches a kit request (`issue_tasks`): customer-supplied material, the marking
    printer's tape and marks, a row without a name or with nothing to pick for the run. None — the row goes.
    No reference units needed: the batch is rounded to hundredths and, for piece units, then up, so it is zero for
    every unit or for none — the decision is the same with the unit of the component's type."""
    if component.tolling:
        return "tolling"
    if is_printer_consumable(component):
        return "printer"
    name = component.name.strip() or component.article.strip()
    if not name or component.batch(assembly.run) <= 0:
        return "zero"
    return None


def nothing_to_pick(assembly: KitAssembly) -> str:
    """The reason a КБ WITH composition cannot be sent for picking: every row drops out of `issue_tasks`. '' — there is
    something to pick (or no composition at all: that is «нет состава», a different reason)."""
    if not assembly.components:
        return ""
    causes = [_issue_skip_cause(component, assembly) for component in assembly.components]
    if any(cause is None for cause in causes):
        return ""
    present = [word for key, word in _SKIP_WORDS.items() if key in causes]
    return "набирать нечего: все позиции — " + " или ".join(present)


def issue_tasks(
    kitset: Kitset, available_lots: set[tuple[str, str]], *, reference_units: Mapping[str, str] | None = None,
) -> tuple[KitIssueTask, ...]:
    """One fulfillment request per assembly with composition (owner 01.09.2026): the kit of one КБ goes to the
    shop without waiting for the rest. Name = the purchased name, else the КД article. A line without a lot,
    or with a lot no longer on the shelf, still goes and waits for delivery — a missing balance is «ждём
    поставки», not a refusal. `available_lots` = {(grn, package)} of lots with a balance."""
    tasks = []
    for assembly in kitset.live_assemblies:
        if not assembly.components:
            continue
        items, waiting = [], []
        for component in assembly.components:
            if _issue_skip_cause(component, assembly) is not None:
                continue
            name = component.name.strip() or component.article.strip()
            unit = component_unit(component, reference_units)
            need = component.batch(assembly.run, unit=unit)
            lot = component.lot
            items.append(KitIssueItem(name=name, article=component.article.strip(), need=need, lot=lot, unit=unit))
            if lot is None:
                waiting.append(f"{name}: ГРН не выбран ({_display(need)})")
            elif (lot.grn, lot.package) not in available_lots:
                waiting.append(f"{name}: ГРН {lot.grn} не найден на складе ({_display(need)})")
        purpose = f"{kitset.project} · {assembly.index}" + (f" · {assembly.name}" if assembly.name else "")
        tasks.append(KitIssueTask(index=assembly.index, purpose=purpose, items=tuple(items), waiting=tuple(waiting)))
    return tuple(tasks)


def _display(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text
