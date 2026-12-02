"""«Принтеры склада» tiles of «Оборудование» as device cards (owner 20.11.2026: «по принтерам тоже функционала нет»).

`stations(session, rows)` takes the rows `machines_api` built and, for the warehouse devices:
- names a device without an ОБ number by what it is and its model — «Принтер этикеток TSC MB341», «МФУ Pantum BM2300»
  — instead of the bare kind (the tile showed «Без номера»);
- gives the label printer `station = {kind: "labels"}` (its card: queue, recent jobs, «Пробная этикетка», «Перепечатать»);
- folds the scanners of a PC into the tile of that PC's document printer (agent 2.12.0, kind 'document') — one МФУ, one
  tile, named by the printer model («МФУ Canon iR C3326»; owner 02.12.2026: «зачем нам ещё одно устройство») — with
  `station = {kind: "mfp", machine_id, scanners, printers}`. With one document printer on the PC every live scanner of
  the PC belongs to it (a Canon's «Color Network ScanGear 2» shares no word with the printer); with several, a scanner
  goes to the printer it shares a vendor/model word with. A scanner without a printer keeps its own tile («Сканер …»),
  a printer without a scanner — «Принтер документов …».
- marks a scanner / document printer unseen for over 24 h as `stale: true` (a card of the past; the screen hides it
  behind «Показать отключённые»); a stale scanner is never folded into a live МФУ."""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from sqlalchemy import select

from app.modules.warehouse.devices import DeviceRow, PrinterRow

LABELS_NAME = "Принтер этикеток"
_NOISE = re.compile(r"\b(?:scanner|series|wia|сканер|printer|принтер|ufr\s*ii|pcl(?:\s*\d+[a-z]*)?)\b", re.IGNORECASE)
_GENERIC = {"color", "colour", "network", "usb", "scangear", "driver", "mfp", "мфу", "the"}
STALE_AFTER = timedelta(hours=24)


def model_of(name: str) -> str:
    """«Pantum BM2300 Series Scanner» → «Pantum BM2300»; «TSC MB341» stays."""
    text = " ".join(_NOISE.sub(" ", name or "").split())
    return text.strip(" -·,") or (name or "").strip()


def _words(name: str) -> set[str]:
    return {word for word in re.findall(r"[a-zа-я0-9]+", model_of(name).lower()) if len(word) >= 3 and word not in _GENERIC}


def _stale(seen: datetime | None, now: datetime | None) -> bool:
    if now is None or seen is None:
        return False
    seen = seen.replace(tzinfo=now.tzinfo) if seen.tzinfo is None else seen
    return seen < now - STALE_AFTER


def stations(session, rows: list[dict], now: datetime | None = None) -> list[dict]:
    printers = {(machine, name): (kind, seen) for machine, name, kind, seen in session.execute(
        select(PrinterRow.machine_id, PrinterRow.name, PrinterRow.kind, PrinterRow.last_seen))}
    documents: dict[str, list[str]] = {}
    for (machine, name), (kind, seen) in sorted(printers.items()):
        if kind == "document":
            documents.setdefault(machine, []).append(name)
    scanners = {f"device:{machine}:scan:{device}": (machine, device, name, _stale(seen, now))
                for machine, device, name, seen in session.execute(
                    select(DeviceRow.machine_id, DeviceRow.device_id, DeviceRow.name, DeviceRow.last_seen)
                    .where(DeviceRow.kind == "scan"))}
    # printer name -> the live scanner ids of its МФУ; a scanner id taken by a printer has no tile of its own
    folded: dict[tuple[str, str], list[str]] = {}
    taken: set[tuple[str, str]] = set()
    for machine, names in documents.items():
        live = [(device, scan_name) for m, device, scan_name, stale in scanners.values() if m == machine and not stale]
        for device, scan_name in live:
            if len(names) == 1:
                target = names[0]
            else:
                matches = [name for name in names if _words(name) & _words(scan_name)]
                if len(matches) != 1:
                    continue
                target = matches[0]
            folded.setdefault((machine, target), []).append(device)
            taken.add((machine, device))
    result = []
    for row in rows:
        key = row["key"]
        if key in scanners:
            machine, device, scan_name, stale = scanners[key]
            if (machine, device) in taken:
                continue  # the scanner of an МФУ: shown inside the printer's tile
            row = {**row, "station": {"kind": "mfp", "machine_id": machine, "scanners": [device], "printers": []},
                   "stale": stale}
            if not row["inventory"]:
                row["name"] = f"Сканер {model_of(row['device'])}".strip()
        elif key == "printer:label-agent":
            row = {**row, "station": {"kind": "labels"}}
            if not row["inventory"] and row["device"]:
                row["name"] = f"{LABELS_NAME} {model_of(row['device'])}"
        elif row["kind"] == "printer" and key.startswith("printer:"):
            machine, _, name = key[len("printer:"):].partition(":")
            kind, seen = printers.get((machine, name), (None, None))
            if kind == "document":
                own = folded.get((machine, name), [])
                row = {**row, "station": {"kind": "mfp", "machine_id": machine, "scanners": own, "printers": [name]},
                       "stale": _stale(seen, now) and not own}
                if not row["inventory"]:
                    row["name"] = f"{'МФУ' if own else 'Принтер документов'} {model_of(name)}"
            elif kind == "tspl":
                row = {**row, "station": {"kind": "labels"}}
                if not row["inventory"]:
                    row["name"] = f"{LABELS_NAME} {model_of(name)}"
        result.append(row)
    return result
