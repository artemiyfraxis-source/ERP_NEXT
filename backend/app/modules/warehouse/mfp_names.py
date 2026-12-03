"""Names of МФУ devices: one physical аппарат is one card, however many Windows queues and scanner drivers it has
(owner 03.12.2026: «почему так много принтеров?»). Pure functions, no database."""

from __future__ import annotations

import re

_NOISE = re.compile(r"\b(?:scanner|series|wia|сканер|printer|принтер|generic\s+plus|ufr\s*ii|pcl(?:\s*\d+[a-z]*)?)\b",
                    re.IGNORECASE)
_EMPTY_BRACKETS = re.compile(r"[(\[{]\s*[)\]}]")
_GENERIC = {"color", "colour", "network", "usb", "scangear", "driver", "mfp", "мфу", "the"}
# A scanner driver that names no model, and the printer vendor it belongs to («Color Network ScanGear 2» is Canon's).
VENDOR_SCANNER_DRIVERS = {"scangear": "canon"}


_NETWORK_PORT = re.compile(r"^(?:ip_|tcp|wsd|http|ipp|lpr|\\|\d{1,3}(?:\.\d{1,3}){3}|[a-z][a-z0-9+.-]*://)", re.IGNORECASE)


def is_network_port(port: str) -> bool:
    """A queue on a network port (IP_192.168.1.75, TCP…, WSD-…, http/IPP, \\server\share) is another аппарат reached over the
    network, not a printer attached to this PC (owner 03.12.2026). USB001, LPT1, DOT4_001 and an unknown (empty) port are local."""
    return bool(_NETWORK_PORT.match((port or "").strip()))


def model_of(name: str) -> str:
    """«Pantum BM2300 Series Scanner» → «Pantum BM2300»; «Canon iR C3326 (UFR II)» → «Canon iR C3326»; «TSC MB341» stays."""
    text = _NOISE.sub(" ", name or "")
    text = _EMPTY_BRACKETS.sub(" ", text)
    text = " ".join(text.split()).strip(" -·,;:")
    return text or (name or "").strip()


def words(name: str) -> set[str]:
    return {word for word in re.findall(r"[a-zа-я0-9]+", model_of(name).lower()) if len(word) >= 2 and word not in _GENERIC and not word.isdigit()}


def model_key(name: str) -> str:
    """The same аппарат under any queue name: «Canon iR C3326 (UFR II)» and «Canon iR C3326 UFR II» share one key."""
    return re.sub(r"[^0-9a-zа-я]", "", model_of(name).lower())


def prefer(queue: tuple[str, str]) -> tuple[int, str]:
    """Sort key of a queue `(name, driver)`: the vendor's own driver first, Windows' generic IPP / Microsoft class last."""
    name, driver = queue
    generic = re.search(r"microsoft|\bipp\b|class driver", driver or "", re.IGNORECASE) is not None
    return (1 if generic else 0, name)


def physical_groups(queues: list[tuple[str, str]]) -> list[list[str]]:
    """Queues `(name, driver)` of one PC → one list of names per physical printer, the vendor-driver queue first."""
    grouped: dict[str, list[tuple[str, str]]] = {}
    for queue in queues:
        grouped.setdefault(model_key(queue[0]), []).append(queue)
    return [[name for name, _driver in sorted(items, key=prefer)] for _key, items in sorted(grouped.items())]


def scanner_belongs(scanner: str, printer: str) -> bool:
    """A scanner shares a vendor/model word with the printer, or is a vendor's model-less scanner driver of its vendor."""
    lowered = scanner.lower()
    if words(scanner) & words(printer):
        return True
    return any(hint in lowered and vendor in words(printer) for hint, vendor in VENDOR_SCANNER_DRIVERS.items())
