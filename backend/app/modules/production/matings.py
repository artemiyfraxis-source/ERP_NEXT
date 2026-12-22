"""Per-connector mating counters; the registry RF interface order defines the physical sides A and B."""

from .domain import ProductionValidationError

KINDS = ("measurement", "calibration", "manual", "initial", "correction")
MAX_COUNT = 2_147_483_647


def status_for(total: int, resource: int | None) -> str:
    if resource is None:
        return "unknown"
    if total >= resource:
        return "exhausted"
    return "warning" if total * 5 >= resource * 4 else "ok"


def resource_problem(used: int | None, resource: int | None) -> str:
    """«ресурс исчерпан: 500 из 500» — why an adapter may not take one more connection on the VNA bench (owner): the
    busier side has reached the resource BEFORE it, so the 500th mating is allowed and the 501st is not. '' — it may, or
    no resource is stated. The one rule of the bench engines and of the stand view. `used` counts from the first mating of
    the piece, not from its last control: the resource is the maker's mechanical life (СТО 13.1.2); the 100 matings since
    a control are another rule (15.3, `adapter_file_problem`)."""
    return f"ресурс исчерпан: {used or 0} из {resource}" if status_for(used or 0, resource) == "exhausted" else ""


# СТО ФРАК-002 10.6.2: «При исчерпании установленного ресурса сочленений переходов проводится их внеочередной контроль
# технических характеристик (пункт 15.3)». It does not say that the control restarts the count, nor for how many matings
# more — so nothing is reset here: the technical department sets the new figure on the card, and the card's figure wins.
RESOURCE_WAY = "нужен внеочередной контроль (СТО 15.3) и новый ресурс в карточке"


def resource_refusal(exhausted: str, why: str = "") -> str:
    """The whole refusal of the adapters `exhausted` names («ВО.050: ресурс исчерпан: 500 из 500; ВО.055: …»; '' stays
    ''): `why` nothing else fits, and what brings them back."""
    return f"{exhausted} — {why + '; ' if why else ''}{RESOURCE_WAY}" if exhausted else ""


def resource_text(used: int | None, resource: int | None) -> str:
    """The resource of a stand link in words, whatever its state: «ресурс: осталось 60 из 500». No limit, neither on the card
    nor in a norm — the link is not judged by its resource: a mark for the technical department to fill the card, never a
    refusal (coordinator 22.12.2026)."""
    if resource is None:
        return "ресурс: предел не задан"
    return resource_problem(used, resource) or f"ресурс: осталось {resource - (used or 0)} из {resource}"


def end_names(rf) -> tuple[str, ...]:
    """A load or a one-port item has a single side; any other item with two RF interfaces has A and B."""
    return ("A", "B") if len(rf.interfaces) == 2 and rf.role != "load" else ("A",)


def validate_entry(*, end: str, delta: int, kind: str, note: str, total: int, first: bool) -> None:
    if end not in ("A", "B") or kind not in KINDS or type(delta) is not int or delta == 0:
        raise ProductionValidationError("Укажите сторону A/B, ненулевое целое число и вид сочленения")
    if delta < 0 and kind != "correction":
        raise ProductionValidationError("Уменьшить счётчик можно только исправлением")
    if kind in ("initial", "correction") and not note.strip():
        raise ProductionValidationError("Для начального значения или исправления укажите причину")
    if kind == "initial" and not first:
        raise ProductionValidationError("Начальное значение задаётся один раз, до первого сочленения стороны")
    if total + delta < 0:
        raise ProductionValidationError("Число сочленений не может быть отрицательным")
    if total + delta > MAX_COUNT:
        raise ProductionValidationError("Число сочленений слишком велико")
