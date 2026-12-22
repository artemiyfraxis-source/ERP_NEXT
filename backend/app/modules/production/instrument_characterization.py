"""Shared measured facts for an instrument label and its on-demand passport."""

from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal, ROUND_CEILING
import math
import re

from app.shared.clock import shop_wall

from .instrument_concessions import Concession
from .instrument_serials import CONNECTOR_LETTERS, IN_HOUSE_SERIAL
from .rf_interfaces import RfDetails, parse_interfaces
from .instrument_norms import (Assessment, LossAssessment, LossUncertainty, Norm, Uncertainty, assess,
                              assess_loss, ghz_text, loss_db, norms_data, transfer_points, vswr_spread, worst)
from .traceability import InstrumentFile
from .vna_characterization import is_characterization_file
from .vna_files import VSWR_CEILING, VnaFileError, VnaTrace, _decode, parse_vna_traces

# Standard frequency steps and round limits (owner 17.11): the label and the planner speak in these, not in raw maxima.
# Classic frequency steps (owner 17.11/18.11): VSWR is quoted «до 1 / 3 / 6 / 12 / 18 ГГц»; 26,5 and 40 GHz are kept for a
# future VNA upgrade. A band below a step (series limit or measured top) ends at that maximum instead («или максимум»).
STEPS_GHZ = (1.0, 3.0, 6.0, 12.0, 18.0, 26.5, 40.0)
STEP_TOLERANCE_GHZ = 0.05
VSWR_LADDER = (1.05, 1.10, 1.15, 1.20, 1.25, 1.30, 1.40, 1.50, 2.0)
LOSS_LADDER = (0.05, 0.1, 0.15, 0.2, 0.3, 0.5, 1.0, 2.0)
# Above the band its MIL sheets cover a step is never claimed. N is not capped: /54B and ADP1A rate it to 18 GHz.
SERIES_LIMIT_GHZ = {name: float(entry["to_ghz"]) for name, entry in norms_data()["series_top_ghz"].items()}


def step_stops(highest: float) -> list[float]:
    """Band edges «до 1 / 3 / 6 / 12 / 18 ГГц» up to `highest`, ending at `highest` itself when it is off-step."""
    stops = [stop for stop in STEPS_GHZ if stop <= highest + STEP_TOLERANCE_GHZ]
    if not stops or highest - stops[-1] > STEP_TOLERANCE_GHZ:
        stops.append(round(highest, 1))  # «или максимум»: the last band ends where the measurement/series does
    return stops


def round_up_ladder(value: float, ladder: tuple[float, ...]) -> float | None:
    """The smallest round value not below `value` (tiny float noise tolerated); None above the ladder."""
    return next((step for step in ladder if value <= step + 1e-9), None)


@dataclass(frozen=True)
class StepLimits:
    stop_ghz: float
    vswr: float          # worst VSWR of both ports from the lowest measured frequency to this step
    loss_db: float       # worst insertion loss over the same span

    @property
    def vswr_round(self) -> float | None:
        return round_up_ladder(self.vswr, VSWR_LADDER)

    @property
    def loss_round(self) -> float | None:
        return round_up_ladder(self.loss_db, LOSS_LADDER)


def _vswr_text(value: float | None) -> str:
    return f"{value:.2f}".replace(".", ",") if value is not None else ">2"


def _loss_text(value: float | None) -> str:
    return f"{value:.2f}".replace(".", ",") if value is not None else ">2"


@dataclass(frozen=True)
class Application:
    """Where the measured item stays within its own norm (maker spec, else MIL-PRF-55339 sheet), owner 18.11.

    There is no shop-wide VSWR threshold: without a norm the bands are quoted as measured and no range is claimed."""
    steps: tuple[StepLimits, ...]   # every band the measurement and the connector series allow
    fit_ghz: float | None = None    # highest measured frequency up to which VSWR (and loss) stay within the norm
    check: Assessment | None = None
    loss_check: LossAssessment | None = None
    # The owner's «Допущен с отклонением» on this measurement: the range becomes its fmax, the verdict stays as measured.
    concession: Concession | None = None
    vswr_spread: float | None = None   # разброс худших КСВН повторных подключений; None - подключение одно

    @property
    def judged(self) -> bool:
        return bool(self.check and self.check.status in ("pass", "border", "fail"))

    @property
    def limit_ghz(self) -> float | None:
        """The label's range: the last band edge within `fit_ghz` (the grid and the line agree), else `fit_ghz`;
        with a concession — its fmax."""
        if self.concession is not None:
            return self.concession.fmax_ghz
        if self.fit_ghz is None:
            return None
        edges = [step.stop_ghz for step in self.steps if step.stop_ghz <= self.fit_ghz + STEP_TOLERANCE_GHZ]
        return edges[-1] if edges else math.floor(self.fit_ghz * 10) / 10 or None

    @property
    def bands(self) -> tuple[StepLimits, ...]:
        """The bands the label and the passport quote: within the norm's range; all measured bands without a norm."""
        if not self.judged:
            return self.steps
        if self.limit_ghz is None:
            return ()
        return tuple(step for step in self.steps if step.stop_ghz <= self.limit_ghz + 1e-9)

    @property
    def at_limit(self) -> StepLimits | None:
        return self.bands[-1] if self.bands else None

    @property
    def fit_line(self) -> str:
        """«Пригоден до 18 ГГц»; "" without a norm (the verdict says «норма не назначена») or when it fails at once."""
        if self.concession is not None:
            return self.concession.line
        return f"Пригоден до {ghz_text(self.fit_ghz)} ГГц" if self.judged and self.fit_ghz else ""

    @property
    def range_line(self) -> str:
        if not self.judged:
            below = self.check is not None and self.check.status == "below_accuracy"
            return "Норма ниже точности ВАЦ" if below else "Норма не назначена"
        if self.concession is not None:
            return self.concession.line
        if self.limit_ghz:
            return f"Применять до {number(self.limit_ghz)} ГГц"
        statuses = {a.status for a in (self.check, self.loss_check) if a is not None}
        return "Не соответствует норме" if "fail" in statuses else ""

    def table_lines(self, long: bool = False) -> tuple[str, str, str]:
        """Three monospace rows: the band edges, VSWR and loss upper bounds (round values) per band.
        `long` — full row titles for the wide label («Частота до, ГГц», «Вносимые потери, дБ ≤»)."""
        bands = self.bands
        if not bands:
            return "", "", ""
        cells = [(number(step.stop_ghz), _vswr_text(step.vswr_round), _loss_text(step.loss_round)) for step in bands]
        width = max(len(text) for cell in cells for text in cell) + 2  # ≥ 2 spaces: the renderer keeps them
        head, vswr, loss = (("Частота до, ГГц", "КСВН ≤", "Потери, дБ ≤") if long
                            else ("до ГГц", "КСВН ≤", "дБ ≤"))
        label = max(len(head), len(vswr), len(loss)) + 2
        rows = [name.ljust(label) + "".join(cell[index].ljust(width) for cell in cells)
                for index, name in enumerate((head, vswr, loss))]
        return tuple(row.rstrip() for row in rows)

    # Kept for templates saved before 18.11 that still show these two fields.
    @property
    def limit_line(self) -> str:
        return self.range_line

    @property
    def values_line(self) -> str:
        step = self.at_limit
        if step is None:
            return ""
        return f"КСВН ≤ {_vswr_text(step.vswr_round)} · потери ≤ {_loss_text(step.loss_round)} дБ"


def series_cap_ghz(series: tuple[str, ...]) -> float | None:
    caps = [SERIES_LIMIT_GHZ[name] for name in series if name in SERIES_LIMIT_GHZ]
    return min(caps) if caps else None


def fit_ghz(check: Assessment | None, loss: LossAssessment | None) -> float | None:
    """«Пригоден до X ГГц»: the measured top without a clear excess; otherwise it stops below the classic band
    (1 / 3 / 6 / 12 / 18 GHz) holding the first point above the norm + U (owner decisions 18.11, 01.12)."""
    if check is None or check.status not in ("pass", "border", "fail"):
        return None
    # Owner 01.12.2026: only an excess above the limit + U cuts the range — the point the decision fails on (СИ.034: КСВН 1,123 at 5,53 GHz under 1,144 ± 0,021 had cut it to 3 GHz).
    failing = [a for a in (check, loss) if a is not None and a.status in ("pass", "border", "fail")
               and a.excess_ghz is not None]
    if not failing:
        return check.stop_ghz
    if any(a.within_ghz is None for a in failing):
        return None  # nothing within the norm was measured below the first excess
    # An edge below the band of the first excess, and one the points within the norm actually reach.
    edges = [edge for edge in STEPS_GHZ if all(edge < a.excess_ghz - 1e-9 and edge <= a.within_ghz + STEP_TOLERANCE_GHZ
                                               for a in failing)]
    return edges[-1] if edges else None


def application(summary, series: tuple[str, ...] = (), norm: Norm | None = None, *,
                uncertainty: Uncertainty | None = None, loss_uncertainty: LossUncertainty | None = None,
                repeats: tuple = ()) -> Application:
    """Worst-case limits per classic band (cumulative from the lowest frequency) and the range within the item's norm.

    `repeats` — earlier connections of the same control (a legacy 3-connection series, rotated 120°): the worst one
    decides. One measurement decides by itself (СТО ФРАК-002-2026 п. 13.3, owner 04.12.2026): ≤ limit + U — pass."""
    first, second, transfer = summary.points("S11"), summary.points("S22"), transfer_points(summary)
    highest = min(first[-1][0] / 1e9, series_cap_ghz(series) or math.inf)
    steps = []
    for stop in step_stops(highest):
        edge = stop * 1e9 + 0.5  # the step edge itself, no tolerance: a point at 6.04 GHz is not «до 6»
        vswr = max((v for pts in (first, second) for f, v in pts if f <= edge), default=math.inf)
        loss = max((loss_db(v) for f, v in transfer if f <= edge), default=math.inf)
        steps.append(StepLimits(stop, vswr, loss))
    connections = (summary, *repeats)
    check = worst([assess(m, norm, uncertainty) for m in connections])
    loss_check = worst([assess_loss(m, norm.loss if norm else None, loss_uncertainty) for m in connections])
    peaks = [max((v for pts in (m.points("S11"), m.points("S22")) for _, v in pts), default=None) for m in connections]
    return Application(tuple(steps), fit_ghz(check, loss_check), check, loss_check, vswr_spread=vswr_spread(peaks))


def number(value: float) -> str:
    return format(value, ".8g").replace(".", ",")


def upper_two(value: float) -> str:
    return str(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_CEILING)).replace(".", ",")


def series_text(series: str) -> str:
    """A series as printed in Russian: «3,5 мм» for the registry's «3.5mm» (decimal comma, space before the unit)."""
    return "3,5 мм" if series == "3.5mm" else series


def connector_line(name: str, serial: str, rf: RfDetails) -> str:
    ports = rf.interfaces or parse_interfaces(name)
    if ports:
        ends = []
        for port in ports:
            series = "RP-SMA" if port.series == "SMA" and ((port.body == "вилка") != (port.center == "штырь")) else port.series
            # Russian connector gender follows the central contact, including reverse-polarity SMA.
            ends.append(f"{series_text(series)} " + ("вилка" if port.center == "штырь" else "розетка"))
        return " – ".join(ends)
    if IN_HOUSE_SERIAL.fullmatch(serial):
        parts = serial.split("-")
        if len(parts) == 4:
            series = {letter: key for key, letter in CONNECTOR_LETTERS.items()}
            if all(letter.upper() in series for letter in parts[1]):
                # Serial case and Russian connector gender both encode the central contact.
                return " – ".join(f"{series_text(series[letter.upper()])} " +
                                  ("вилка" if letter.isupper() else "розетка")
                                  for letter in parts[1])
    short = re.sub(r"(?i)\b(?:переходник|прямой)\b|\bВЧ[-–—]", "", name)
    return " ".join(short.split()).strip(" ,–—-") or name.strip()


ORIENTATION_MARK = "Стороны одинаковые — отметьте сторону 1 точкой маркера"


def orientation(name: str, serial: str, rf: RfDetails) -> tuple[str, bool]:
    """A two-port СИ is measured and de-embedded in one orientation: side 1 (registry interface 1, end «А», port 1 of
    the stored `.s2p`) faces VNA port 1. Returns the instruction and whether the sides look alike and need a mark
    (owner 01.12.2026: the adapter goes back into its bag and must be reconnected the same way)."""
    ports = rf.interfaces or parse_interfaces(name)
    if len(ports) != 2:
        return "", False
    ends = connector_line(name, serial, rf).split(" – ")
    alike = (ports[0].series, ports[0].body, ports[0].center) == (ports[1].series, ports[1].body, ports[1].center)
    if alike or len(ends) != 2:
        return "Сторона 1 (отмечена точкой) → к порту 1 ВАЦ, сторона 2 → к порту 2", alike
    return f"Сторона 1 ({ends[0]}, отмечена точкой) → к порту 1 ВАЦ, сторона 2 ({ends[1]}) → к порту 2", False


def impedance_warning(rf: RfDetails) -> str:
    values = sorted({p.impedance_ohm for p in rf.interfaces if p.impedance_ohm is not None and p.impedance_ohm != 50})
    return f"{' / '.join(number(value) for value in values)} Ом — не для 50 Ом тракта" if values else ""


@dataclass(frozen=True)
class Characterization:
    file_name: str
    measured_on: date
    operator: str
    traces: tuple[VnaTrace, ...]
    comments: tuple[str, ...]
    calibrated: datetime | None = None   # калибровка ВАЦ перед замером — стенные часы цеха, как печатает паспорт СИ

    def points(self, name: str):
        return next(trace.points for trace in self.traces if trace.name == name)

    @property
    def band(self) -> tuple[float, float]:
        points = self.points("S11")
        return points[0][0] / 1e9, points[-1][0] / 1e9

    @property
    def parameters_line(self) -> str:
        maximum = max(value for name in ("S11", "S22") for _, value in self.points(name))
        start, stop = self.band
        bound = f"≥ {number(VSWR_CEILING)}" if maximum >= VSWR_CEILING else f"≤ {upper_two(maximum)}"
        return f"КСВН {bound} · {number(start)}–{number(stop)} ГГц"

    @property
    def loss_line(self) -> str:
        loss = max(loss_db(value) for _, value in transfer_points(self))
        return "Потери: ∞ дБ" if not math.isfinite(loss) else f"Потери ≤ {upper_two(loss)} дБ"

    @property
    def measurement_date(self) -> str:
        return f"Замер {self.measured_on:%d.%m.%y}"


def _date(text: str) -> date | None:
    for match in re.finditer(r"(?<!\d)(\d{4})[-.](\d{2})[-.](\d{2})(?!\d)|(?<!\d)(\d{2})[.](\d{2})[.](\d{2}|\d{4})(?!\d)", text):
        parts = match.groups()
        try:
            if parts[0]:
                return date(int(parts[0]), int(parts[1]), int(parts[2]))
            year = int(parts[5])
            return date(year + 2000 if year < 100 else year, int(parts[4]), int(parts[3]))
        except ValueError:
            continue
    return None


def _wall(text: str) -> datetime | None:
    """ISO stamp of a header as the shop wall clock; a naive one is the clock of the PC that wrote it — as written."""
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return shop_wall(moment) if moment.tzinfo else moment
    except (ValueError, OverflowError):
        return None


def _header(text: str) -> tuple[str, ...]:
    return tuple(line.strip()[1:].strip() for line in text.splitlines() if line.strip().startswith("!"))


def _clipped(comments: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(line[:2000] for line in comments[:100])


def _measured(comments: tuple[str, ...], file_name: str, uploaded_at: datetime) -> datetime:
    """When the file was measured: `captured=` of the header, else a date in the header, in the file name, else the upload."""
    def midnight(day: date | None) -> datetime | None:
        return datetime.combine(day, time.min) if day else None

    for comment in comments:
        match = re.search(r"(?:^|[;\s])captured=(\d{4}-\d{2}-\d{2}T[^;\s]{1,40})(?:$|[;\s])", comment, re.I)
        if match and (captured := _wall(match[1]) or midnight(_date(match[1]))):
            return captured
    return midnight(_date("\n".join(comments))) or midnight(_date(file_name)) or shop_wall(uploaded_at)


def _calibrated(comments: tuple[str, ...]) -> datetime | None:
    """The bench record «calibration=<ISO>» or the header «… at <ISO>»."""
    for comment in comments:
        match = re.search(r"(?:calibration=| at )(\d{4}-\d{2}-\d{2}T[0-9:.+Z-]{5,32})", comment)
        if match and (moment := _wall(match[1])):
            return moment
    return None


def measurement_stamps(file_name: str, content: bytes, uploaded_at: datetime) -> tuple[datetime | None, datetime | None]:
    """(measured, calibrated) of a new .s2p file as the instrument passport prints them — the stamps the file row keeps
    (0271): the passport of an old measurement shows the same date and number whatever the shop zone becomes. Any other
    file — (None, None)."""
    if not file_name.lower().endswith(".s2p"):
        return None, None
    try:
        comments = _header(_decode(content or b""))
    except VnaFileError:
        comments = ()
    return _measured(comments, file_name, uploaded_at), _calibrated(_clipped(comments))


def characterization(file: InstrumentFile) -> Characterization | None:
    """Only a named, two-port 50-ohm measurement is eligible; unrelated attachments are never evidence."""
    if not is_characterization_file(file.file_name):
        return None
    try:
        text = _decode(file.content or b"")
        for line in text.splitlines():
            options = line.split("!", 1)[0].strip()
            if options.startswith("#"):
                match = re.search(r"\bR\s+(\S+)", options, re.I)
                if match and float(match[1]) != 50:
                    return None
        traces = parse_vna_traces(file.content or b"", file.file_name)
    except (VnaFileError, ValueError, OverflowError):
        return None
    if {trace.name for trace in traces} != {"S11", "S21", "S12", "S22"}:
        return None
    comments = _header(text)
    if any("SYNTHETIC OFFLINE DATA - NOT A MEASUREMENT" in comment.upper() for comment in comments):
        return None
    # A stored file keeps the stamps it was recorded with; a file being characterized before it is stored has none yet.
    measured = file.measured_local or _measured(comments, file.file_name, file.uploaded_at)
    # Uploaded files are bounded, but arbitrary comment payloads must not produce thousands of PDF pages.
    clipped = len(comments) > 100 or any(len(line) > 2000 for line in comments)
    comments = _clipped(comments)
    calibrated = file.calibrated_local or _calibrated(comments)
    if clipped:
        comments += ("Заголовок сокращён; полный текст — в исходном файле замера.",)
    return Characterization(file.file_name, measured.date(), file.uploaded_by_name, traces, comments, calibrated)
