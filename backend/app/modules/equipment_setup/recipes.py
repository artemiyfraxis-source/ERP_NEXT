"""Immutable manually recorded recipes: geometry is not a machine command or a trial verdict."""

import re
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from uuid import UUID

from .domain import SetupValidationError, _instant, _integer, _required, _uuid


_NUMBER = re.compile(r"^[+-]?\d+(?:[.,]\d+)?$")
_TOLERANCE = re.compile(r"^\d+(?:[.,]\d+)?$")
TOLERANCE_DECIMALS = 6


def as_decimal(text) -> Decimal | None:
    """«325,00» / «6.5» / «-2» → Decimal; anything else (words, exponents, NaN) → None."""
    text = str(text or "").strip().replace(" ", "")
    if not _NUMBER.match(text):
        return None
    try:
        return Decimal(text.replace(",", "."))
    except InvalidOperation:
        return None


@dataclass(frozen=True)
class RecipeField:
    label: str
    value: str
    unit: str = ""
    tolerance: str = ""  # «±» of a numeric value, as typed («0,3»); empty — the value has no checked tolerance

    def __post_init__(self):
        for key, maximum in (("label", 160), ("value", 500), ("unit", 40), ("tolerance", 40)):
            value = getattr(self, key)
            if not isinstance(value, str) or len(value) > maximum:
                raise SetupValidationError("Поле рецепта слишком длинное или имеет неверный тип")
            object.__setattr__(self, key, value.strip())
        if not self.label or not self.value:
            raise SetupValidationError("Укажите название и значение поля рецепта")
        if self.tolerance:
            # A tolerance is a number ≥ 0 (comma or dot, ≤ 6 decimals) on a numeric value; stored with a dot. Never ignored silently.
            if not _TOLERANCE.match(self.tolerance) or len(self.tolerance.replace(",", ".").partition(".")[2]) > TOLERANCE_DECIMALS:
                raise SetupValidationError(f"Допуск «{self.label}»: неотрицательное число, не более {TOLERANCE_DECIMALS} знаков после запятой")
            if as_decimal(self.value) is None:
                raise SetupValidationError(f"Допуск «{self.label}»: у параметра с допуском значение должно быть числом")
            object.__setattr__(self, "tolerance", self.tolerance.replace(",", "."))


def fields(values: tuple[RecipeField, ...]) -> None:
    if not isinstance(values, tuple) or len(values) > 100 or any(not isinstance(item, RecipeField) for item in values):
        raise SetupValidationError("Допустимо не более 100 полей в разделе рецепта")
    labels = [item.label.casefold() for item in values]
    if len(set(labels)) != len(labels):
        raise SetupValidationError("Названия полей раздела не должны повторяться")


@dataclass(frozen=True)
class ManualRecipeVersion:
    recipe_id: UUID
    version: int
    machine_id: UUID  # the БД.ОБ unit (tech_operation_records.id)
    title: str
    geometry: tuple[RecipeField, ...]
    panel_settings: tuple[RecipeField, ...]
    source: str
    created_by: UUID
    created_at: datetime

    def __post_init__(self):
        _uuid(self.recipe_id, "Рецепт")
        _uuid(self.created_by, "Автор")
        _uuid(self.machine_id, "Физический станок")
        _integer(self.version, "Версия рецепта")
        for key, maximum in (("title", 200), ("source", 2000)):
            value = _required(getattr(self, key), key)
            if len(value) > maximum:
                raise SetupValidationError("Слишком длинное поле рецепта")
            object.__setattr__(self, key, value)
        object.__setattr__(self, "created_at", _instant(self.created_at))
        fields(self.geometry)
        fields(self.panel_settings)
        if not self.panel_settings:
            raise SetupValidationError("Нужны фактически записанные настройки панели станка")


TRIAL_MAX = Decimal("1000000")  # a trial is a length, a time, a temperature: nothing a shop measures is larger
TRIAL_DECIMALS = 6


@dataclass(frozen=True)
class SetupTrialMeasurement:
    id: UUID
    task_id: UUID
    recipe_id: UUID
    recipe_version: int
    label: str
    value: Decimal
    unit: str
    measured_by: UUID
    measured_at: datetime

    def __post_init__(self):
        for key in ("id", "task_id", "recipe_id", "measured_by"):
            _uuid(getattr(self, key), key)
        _integer(self.recipe_version, "Версия рецепта")
        for key in ("label", "unit"):
            value = _required(getattr(self, key), key)
            if len(value) > 160:
                raise SetupValidationError("Слишком длинное поле измерения")
            object.__setattr__(self, key, value)
        if not isinstance(self.value, Decimal) or not self.value.is_finite():
            raise SetupValidationError("Нужно конечное числовое значение измерения")
        if abs(self.value) > TRIAL_MAX or self.value.as_tuple().exponent < -TRIAL_DECIMALS:
            raise SetupValidationError(f"Измерение: не больше {TRIAL_MAX} по модулю и не более {TRIAL_DECIMALS} знаков после запятой")
        object.__setattr__(self, "measured_at", _instant(self.measured_at))


@dataclass(frozen=True)
class ParameterVerdict:
    """One checked parameter of the recipe against the last trial of it: «в допуске» / «вне допуска» / no trial yet."""
    label: str
    unit: str
    nominal: str
    tolerance: str
    measured: str | None
    deviation: str | None
    verdict: str  # "ok" | "bad" | "missing"


def judge(nominal: Decimal, tolerance: Decimal, measured: Decimal) -> tuple[Decimal, bool]:
    """Deviation from the nominal and «within tolerance» — exact decimals, the edge of the tolerance is inside."""
    deviation = measured - nominal
    return deviation, abs(deviation) <= tolerance


def signed(value: Decimal) -> str:
    return f"{value:f}" if value == 0 else f"{value:+f}"


def checked_parameters(recipe) -> tuple[RecipeField, ...]:
    """The recipe fields a trial is checked against: a numeric value with a tolerance (the rest are plain settings)."""
    return tuple(item for item in (*recipe.geometry, *recipe.panel_settings) if item.tolerance and as_decimal(item.value) is not None)


def review(recipe, trials) -> tuple[ParameterVerdict, ...]:
    """The verdict per checked parameter from its LAST trial (`trials` in any order) of this very recipe version."""
    latest = {}
    for trial in sorted(trials, key=lambda item: item.measured_at, reverse=True):
        if (trial.recipe_id, trial.recipe_version) == (recipe.recipe_id, recipe.version):
            latest.setdefault(trial.label.strip().casefold(), trial)
    result = []
    for field in checked_parameters(recipe):
        trial = latest.get(field.label.strip().casefold())
        if trial is None:
            result.append(ParameterVerdict(field.label, field.unit, field.value, field.tolerance, None, None, "missing"))
            continue
        deviation, ok = judge(as_decimal(field.value), as_decimal(field.tolerance), trial.value)
        result.append(ParameterVerdict(field.label, field.unit, field.value, field.tolerance, str(trial.value), signed(deviation), "ok" if ok else "bad"))
    return tuple(result)


def trial_verdict(recipe, trial) -> dict:
    """What the journal shows for one trial, from the recipe version the trial itself is pinned to."""
    field = next((item for item in checked_parameters(recipe) if item.label.strip().casefold() == trial.label.strip().casefold()), None) if recipe else None
    if field is None:
        return {"nominal": None, "tolerance": None, "deviation": None, "verdict": None}
    deviation, ok = judge(as_decimal(field.value), as_decimal(field.tolerance), trial.value)
    return {"nominal": field.value, "tolerance": field.tolerance, "deviation": signed(deviation), "verdict": "ok" if ok else "bad"}


# --- ОБ.019 (Eastontech EW-3185+L): proposal from the last recorded recipe, else the ETK nominal (owner 18.11.2026) ---
# Keys are the live snapshot keys of «Станки» (production/machines.py decode_ob019 `wire`); registers hold ×0,01 мм.

OB019_INVENTORY = "ОБ.019"
WIRE_LABEL = "Провод"
PLC_STEP = Decimal("0.01")
PLC_MAX = Decimal("655.35")  # u16 ×0,01 of D34–D43; D32 (length) is u32
LENGTH_MAX = Decimal("99999.99")
# Cut diameter without a recipe: Ø жилы + 0,15 мм (owner 20.11.2026, was + 0,10 since 19.11: a safer start — shallower
# than the tested 0,80 for ПВАМ 0,35, which gives 0,79).
DIAMETER_OVER_CONDUCTOR = Decimal("0.15")
DIAMETER_SOURCE = "Ø жилы + 0,15"
HALF_PULL = Decimal("0.5")  # «полустягивание»: the slug moves half the strip length and stays on the end (owner 19.11.2026)
FULL_PULL_EXTRA = Decimal("2.00")  # «стягивание»: the pull runs past the strip so the slug comes off (owner 19.11.2026: «должно быть больше»)


@dataclass(frozen=True)
class PanelParameter:
    key: str
    label: str
    register: str
    in_recipe: bool = True
    unit: str = "мм"


OB019_SPEED_PARAMETERS = (
    PanelParameter("speed_feed", "Подача провода", "D100", unit=""),
    PanelParameter("speed_cutter", "Нож", "D101", unit=""),
    PanelParameter("speed_pipe", "Трубка", "D102", unit=""),
    PanelParameter("speed_clamp_front", "Передний прижим", "D103", unit=""),
    PanelParameter("speed_clamp_back", "Задний прижим", "D104", unit=""),
    PanelParameter("speed_cut_slow", "Замедление при резке", "D120", unit=""),
    PanelParameter("speed_strip", "Зачистка", "D121", unit=""),
    PanelParameter("speed_out", "Вывод провода", "D122", unit=""),
    PanelParameter("speed_film", "Прокатка плёнки", "D123", unit=""),
)
OB019_PARAMETERS = (
    PanelParameter("length_mm", "Длина провода", "D32", in_recipe=False),
    PanelParameter("strip_front_mm", "Зачистка начала", "D34"),
    PanelParameter("pull_front_mm", "Стягивание начала", "D36"),
    PanelParameter("strip_back_mm", "Зачистка конца", "D38"),
    PanelParameter("pull_back_mm", "Стягивание конца", "D40"),
    PanelParameter("diameter_mm", "Диаметр реза", "D42"),
    PanelParameter("knife_back_mm", "Отвод ножа", "D43"),
) + OB019_SPEED_PARAMETERS
OB019_BY_KEY = {item.key: item for item in OB019_PARAMETERS}
RECIPE_PARAMETERS = tuple(item for item in OB019_PARAMETERS if item.in_recipe)
# The ETK strip a recipe was recorded against: a later job with another ETK strip keeps the machine's offset.
ETK_STRIP_LABELS = {"strip_front_mm": "Зачистка начала по ЭТК", "strip_back_mm": "Зачистка конца по ЭТК"}
PULL_SIDES = {"pull_front_mm": ("strip_front_mm", "partial_front"), "pull_back_mm": ("strip_back_mm", "partial_back")}


def is_ob019(inventory_number: str) -> bool:
    return "".join(str(inventory_number or "").split()).upper() == OB019_INVENTORY


def decimal_value(value) -> Decimal | None:
    """«5», «5,00», «0.80» → Decimal; empty, a range («3–4») or text → None."""
    if isinstance(value, Decimal):
        return value if value.is_finite() else None
    text = str(value if value is not None else "").strip().replace(",", ".").replace(" ", "")
    if not text:
        return None
    try:
        number = Decimal(text)
    except ArithmeticError:
        return None
    return number if number.is_finite() else None


def plc_value(key: str, value) -> Decimal:
    """A value the panel can hold: geometry in 0.01 mm, speed as an integer from 0 to 99."""
    parameter = OB019_BY_KEY.get(key)
    if parameter is None:
        raise SetupValidationError("Неизвестный параметр ОБ.019")
    number = decimal_value(value)
    if number is None:
        raise SetupValidationError(f"{parameter.label}: нужно число")
    if parameter in OB019_SPEED_PARAMETERS:
        if number < 0 or number > 99 or number != number.to_integral_value():
            raise SetupValidationError(f"{parameter.label}: нужно целое число от 0 до 99")
        return number.quantize(Decimal(1))
    if number < 0 or number > (LENGTH_MAX if key == "length_mm" else PLC_MAX):
        raise SetupValidationError(f"{parameter.label}: значение вне диапазона станка")
    if number != number.quantize(PLC_STEP):
        raise SetupValidationError(f"{parameter.label}: точность станка — 0,01 мм")
    return number.quantize(PLC_STEP)


def plain(value: Decimal) -> str:
    """0,01 мм as the panel shows it, with a decimal comma: «5,00»."""
    return format(value.quantize(PLC_STEP), "f").replace(".", ",")


def wire_key(text: str) -> str:
    return " ".join(str(text or "").split()).casefold().replace(".", ",")


def recipe_value(recipe: ManualRecipeVersion, label: str, *, geometry: bool = False) -> str | None:
    values = recipe.geometry if geometry else recipe.panel_settings
    return next((item.value for item in values if item.label.casefold() == label.casefold()), None)


def recipe_wire(recipe: ManualRecipeVersion) -> str:
    return recipe_value(recipe, WIRE_LABEL, geometry=True) or ""


def latest_for_wire(versions, wire: str) -> ManualRecipeVersion | None:
    """The newest recorded version for this machine and wire: what the operator last confirmed on the machine."""
    key = wire_key(wire)
    if not key:
        return None
    found = [item for item in versions if wire_key(recipe_wire(item)) == key]
    return max(found, key=lambda item: (item.created_at, item.version), default=None)


@dataclass(frozen=True)
class EtkNominal:
    """What the issued ETK (cutting group) or the wire reference gives; None — not given."""

    wire: str = ""
    length_mm: Decimal | None = None
    strip_front_mm: Decimal | None = None
    strip_back_mm: Decimal | None = None
    partial_front: bool = False
    partial_back: bool = False
    conductor_mm: Decimal | None = None


@dataclass(frozen=True)
class ProposedValue:
    key: str
    value: Decimal | None
    source: str


NO_DATA = "Нет данных"


def _signed(value: Decimal) -> str:
    return ("+" if value > 0 else "") + plain(value)


def ob019_proposal(recipe: ManualRecipeVersion | None, etk: EtkNominal | None,
                   length: Decimal | None = None) -> tuple[ProposedValue, ...]:
    """Start values: the recipe (shifted when the job's ETK strip differs from the one it was recorded against), else
    the ETK nominal; the length is the job's only, never a recipe's."""
    etk = etk or EtkNominal()
    saved = {item.key: decimal_value(recipe_value(recipe, item.label)) for item in RECIPE_PARAMETERS} if recipe else {}
    tag = f"Рецепт, версия {recipe.version}" if recipe else ""
    result: dict[str, ProposedValue] = {}
    job_length = length if length is not None else etk.length_mm
    result["length_mm"] = ProposedValue("length_mm", job_length,
        "Задание" if length is not None else ("ЭТК" if job_length is not None else NO_DATA))
    for key in ETK_STRIP_LABELS:
        nominal, base = getattr(etk, key), saved.get(key)
        if base is not None:
            recorded = decimal_value(recipe_value(recipe, ETK_STRIP_LABELS[key], geometry=True))
            if nominal is not None and recorded is not None and nominal != recorded:
                shift = base - recorded
                result[key] = ProposedValue(key, max(nominal + shift, Decimal(0)),
                    f"ЭТК, поправка рецепта {_signed(shift)}" if shift else "ЭТК")
            else:
                result[key] = ProposedValue(key, base, tag)
        else:
            result[key] = ProposedValue(key, nominal, "ЭТК" if nominal is not None else NO_DATA)
    for key, (strip, partial) in PULL_SIDES.items():
        base, proposed_strip = saved.get(key), result[strip].value
        if base is not None:
            previous_strip = saved.get(strip)
            if base == 0:
                value = Decimal(0)
            elif proposed_strip is not None and previous_strip is not None and base == (
                    previous_strip * HALF_PULL).quantize(PLC_STEP, rounding=ROUND_HALF_UP):
                value = (proposed_strip * HALF_PULL).quantize(PLC_STEP, rounding=ROUND_HALF_UP)
            else:
                shift = proposed_strip - previous_strip if proposed_strip is not None and previous_strip is not None else Decimal(0)
                value = max(base + shift, Decimal(0))
            result[key] = ProposedValue(key, value, tag)
        elif proposed_strip is None:
            result[key] = ProposedValue(key, None, NO_DATA)
        elif proposed_strip == 0:
            result[key] = ProposedValue(key, Decimal(0), "ЭТК: без зачистки")
        elif getattr(etk, partial):
            # Three pull-off modes (owner 19.11.2026): full = strip + 2,00, half = half of it, none = 0. Half rounds
            # 0,005 up (ROUND_HALF_UP) — the card's pullFor (Ob019SettingsPanel.tsx) rounds the same way.
            result[key] = ProposedValue(key, (proposed_strip * HALF_PULL).quantize(PLC_STEP, rounding=ROUND_HALF_UP),
                                        "ЭТК: полустягивание")
        else:
            result[key] = ProposedValue(key, min(proposed_strip + FULL_PULL_EXTRA, PLC_MAX), "ЭТК: стягивание (зачистка + 2,00)")
    if saved.get("diameter_mm") is not None:
        result["diameter_mm"] = ProposedValue("diameter_mm", saved["diameter_mm"], tag)
    elif etk.conductor_mm is not None:
        # The knife closes just above the conductor (owner 20.11.2026): Ø жилы of the reference + 0,15 мм.
        diameter = (etk.conductor_mm + DIAMETER_OVER_CONDUCTOR).quantize(PLC_STEP)
        result["diameter_mm"] = ProposedValue("diameter_mm", diameter, DIAMETER_SOURCE)
    else:
        result["diameter_mm"] = ProposedValue("diameter_mm", None, NO_DATA)
    back = saved.get("knife_back_mm")
    result["knife_back_mm"] = ProposedValue("knife_back_mm", back, tag if back is not None else NO_DATA)
    for parameter in OB019_SPEED_PARAMETERS:
        value = saved.get(parameter.key)
        # Old recipes have geometry only. Never invent a speed or reuse another wire's settings.
        result[parameter.key] = ProposedValue(parameter.key, value, tag if value is not None else NO_DATA)
    return tuple(result[item.key] for item in OB019_PARAMETERS)


def recipe_holds(recipe: ManualRecipeVersion | None, key: str) -> bool:
    """The recipe has a panel value for this parameter: that value is what the machine held when it cut right, so it is
    final — the machine's offset is not added on top of it (owner 19.11.2026)."""
    parameter = OB019_BY_KEY.get(key)
    return recipe is not None and parameter is not None and parameter.in_recipe \
        and decimal_value(recipe_value(recipe, parameter.label)) is not None


def ob019_recipe_fields(wire: str, values: dict[str, object],
                        etk_strip: dict[str, Decimal | None]) -> tuple[tuple[RecipeField, ...], tuple[RecipeField, ...]]:
    """Geometry (wire + the ETK strip it was recorded against) and the panel values as the machine holds them."""
    name = " ".join(str(wire or "").split())
    if not name:
        raise SetupValidationError("Укажите провод")
    missing = [item.label for item in RECIPE_PARAMETERS
               if item not in OB019_SPEED_PARAMETERS and values.get(item.key) in (None, "")]
    if missing:
        raise SetupValidationError("Не заданы: " + ", ".join(missing))
    geometry = [RecipeField(WIRE_LABEL, name)]
    for key, label in ETK_STRIP_LABELS.items():
        nominal = etk_strip.get(key)
        if nominal is not None:
            geometry.append(RecipeField(label, plain(plc_value(key, nominal)), "мм"))
    panel = tuple(RecipeField(item.label,
                              str(plc_value(item.key, values[item.key])) if item in OB019_SPEED_PARAMETERS
                              else plain(plc_value(item.key, values[item.key])), item.unit)
                  for item in RECIPE_PARAMETERS if values.get(item.key) not in (None, ""))
    return tuple(geometry), panel
