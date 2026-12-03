"""«Принтеры склада» tiles of «Оборудование» as device cards (owner 20.11.2026: «по принтерам тоже функционала нет»).

`stations(session, rows, now)` takes the rows `machines_api` built and, for the warehouse devices:
- names a device without an ОБ number by what it is and its model — «Принтер этикеток TSC MB341», «МФУ Pantum BM2300»
  — instead of the bare kind (the tile showed «Без номера»);
- gives the label printer `station = {kind: "labels"}` (its card: queue, recent jobs, «Пробная этикетка», «Перепечатать»);
- makes ONE card of one physical МФУ of a PC (owner 02–03.12.2026: «зачем нам ещё одно устройство», «почему так много
  принтеров?»): document queues of one model are one printer however many drivers they use (the vendor-driver queue
  prints, the others are `aliases`), and the PC's scanners join it — with one printer every scanner of the PC, with
  several a scanner that shares a vendor/model word or is the vendor's model-less driver («Color Network ScanGear» is
  Canon's). `station = {kind: "mfp", machine_id, scanners, printers, aliases}`, the tile is named by the printer model
  («МФУ Canon iR C3326»), its state tells «Принтер виден / не найден» and «Сканер виден / не найден» apart. A scanner
  without a printer keeps its own tile («Сканер …»);
- shows only printers attached to the PC: a document queue on a network port (IP_, TCP, WSD, http/IPP, \\server) makes no card;
- marks as `stale: true` (the screen hides it behind «Показать отключённые») a card all of whose devices are absent:
  at once while the PC's agent is online (it reports the full list, so a missing device is gone), after 24 h unseen
  while the agent is offline. A scanner unseen over 24 h is not folded into a live МФУ."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select

from app.modules.warehouse.devices import DeviceRow, PrinterRow
from app.modules.warehouse.mfp_names import is_network_port, model_of, physical_groups, scanner_belongs  # noqa: F401  (model_of: public)
from app.modules.warehouse.scan_agents import LIVE_FOR, ScanAgentRow

LABELS_NAME = "Принтер этикеток"
STALE_AFTER = timedelta(hours=24)


def _aware(moment: datetime | None, now: datetime) -> datetime | None:
    if moment is None:
        return None
    return moment.replace(tzinfo=now.tzinfo) if moment.tzinfo is None else moment


class _Clock:
    """Presence of a device as its agent tells it: `live` — reported now; `gone` — absent while the agent is online or
    unseen over a day while it is offline (nothing to show any more)."""

    def __init__(self, session, now: datetime | None) -> None:
        self.now = now
        self.online = {}
        if now is not None:
            for machine, seen, legacy in session.execute(select(ScanAgentRow.machine_id, ScanAgentRow.last_seen, ScanAgentRow.legacy)):
                moment = _aware(seen, now)
                self.online[machine] = moment is not None and not legacy and now - moment <= LIVE_FOR

    def live(self, machine: str, present: bool, seen: datetime | None) -> bool:
        if self.now is None:
            return bool(present)
        moment = _aware(seen, self.now)
        return bool(present) and self.online.get(machine, False) and moment is not None and self.now - moment <= LIVE_FOR

    def gone(self, machine: str, present: bool, seen: datetime | None) -> bool:
        if self.now is None:
            return False
        if not present:
            return True  # the agent's last report said absent: moved or unplugged — no card, online or not (owner 03.12)
        moment = _aware(seen, self.now)
        if self.online.get(machine, False):
            return False
        return moment is not None and moment < self.now - STALE_AFTER

    def expired(self, seen: datetime | None) -> bool:
        moment = _aware(seen, self.now) if self.now is not None else None
        return moment is not None and moment < self.now - STALE_AFTER


def _state(printer: bool | None, scanner: bool | None) -> dict:
    parts = []
    if printer is not None:
        parts.append("Принтер виден" if printer else "Принтер не найден")
    if scanner is not None:
        parts.append("Сканер виден" if scanner else "Сканер не найден")
    ok = all(flag for flag in (printer, scanner) if flag is not None)
    return {"text": " · ".join(parts), "tone": "ok" if ok else "warn"}


def stations(session, rows: list[dict], now: datetime | None = None) -> list[dict]:
    clock = _Clock(session, now)
    # A document queue on a network port is not a printer of this PC (owner 03.12.2026): it makes no card here.
    network = set()
    printers = {}
    for machine, name, kind, driver, present, seen, port in session.execute(
            select(PrinterRow.machine_id, PrinterRow.name, PrinterRow.kind, PrinterRow.driver, PrinterRow.present,
                   PrinterRow.last_seen, PrinterRow.port)):
        if kind == "document" and is_network_port(port):
            network.add((machine, name))
        else:
            printers[(machine, name)] = (kind, driver, present, seen)
    queues: dict[str, list[tuple[str, str]]] = {}
    for (machine, name), (kind, driver, _present, _seen) in sorted(printers.items()):
        if kind == "document":
            queues.setdefault(machine, []).append((name, driver))
    scanners = {f"device:{machine}:scan:{device}": (machine, device, name, present, seen)
                for machine, device, name, present, seen in session.execute(
                    select(DeviceRow.machine_id, DeviceRow.device_id, DeviceRow.name, DeviceRow.present, DeviceRow.last_seen)
                    .where(DeviceRow.kind == "scan"))}
    # physical printers: (machine, primary queue) -> its alias queues and scanner ids; a queue or scanner folded in has no tile
    cards: dict[tuple[str, str], dict] = {}
    primary_of: dict[tuple[str, str], str] = {}
    for machine, items in queues.items():
        for names in physical_groups(items):
            cards[(machine, names[0])] = {"aliases": names[1:], "scanners": []}
            for name in names:
                primary_of[(machine, name)] = names[0]
    taken: set[tuple[str, str]] = set()
    for machine, device, name, present, seen in scanners.values():
        if clock.expired(seen):
            continue
        own = [primary for (m, primary) in cards if m == machine]
        matching = [primary for primary in own if scanner_belongs(name, primary)]
        target = own[0] if len(own) == 1 else matching[0] if len(matching) == 1 else None
        if target is not None:
            cards[(machine, target)]["scanners"].append(device)
            taken.add((machine, device))
    scanner_info = {(machine, device): (present, seen) for machine, device, _name, present, seen in scanners.values()}

    def printer_live(machine: str, names: list[str]) -> bool:
        return any(clock.live(machine, printers[(machine, n)][2], printers[(machine, n)][3]) for n in names)

    def printer_gone(machine: str, names: list[str]) -> bool:
        return all(clock.gone(machine, printers[(machine, n)][2], printers[(machine, n)][3]) for n in names)

    result = []
    for row in rows:
        key = row["key"]
        if key in scanners:
            machine, device, _name, present, seen = scanners[key]
            if (machine, device) in taken:
                continue  # the scanner of an МФУ: shown inside the printer's tile
            live = clock.live(machine, present, seen)
            row = {**row, "station": {"kind": "mfp", "machine_id": machine, "scanners": [device], "printers": [], "aliases": []},
                   "stale": clock.gone(machine, present, seen), "state": _state(None, live)}
            if not row["inventory"]:
                row["name"] = f"Сканер {model_of(row['device'])}".strip()
        elif key == "printer:label-agent":
            row = {**row, "station": {"kind": "labels"}}
            if not row["inventory"] and row["device"]:
                row["name"] = f"{LABELS_NAME} {model_of(row['device'])}"
        elif row["kind"] == "printer" and key.startswith("printer:"):
            machine, _, name = key[len("printer:"):].partition(":")
            if (machine, name) in network:
                continue
            kind = printers.get((machine, name), (None,))[0]
            if kind == "document":
                primary = primary_of[(machine, name)]
                if primary != name:
                    continue  # another queue of the same аппарат: an alias inside the primary's tile
                card = cards[(machine, name)]
                names = [name, *card["aliases"]]
                scan_state = [(clock.live(machine, *scanner_info[(machine, device)]),
                               clock.gone(machine, *scanner_info[(machine, device)])) for device in card["scanners"]]
                gone = printer_gone(machine, names) and all(g for _live, g in scan_state)
                row = {**row, "station": {"kind": "mfp", "machine_id": machine, "scanners": card["scanners"],
                                          "printers": [name], "aliases": card["aliases"]},
                       "stale": gone,
                       "state": _state(printer_live(machine, names), any(live for live, _g in scan_state) if scan_state else None)}
                if not row["inventory"]:
                    row["name"] = f"{'МФУ' if card['scanners'] else 'Принтер документов'} {model_of(name)}"
            elif kind == "tspl":
                row = {**row, "station": {"kind": "labels"}}
                if not row["inventory"]:
                    row["name"] = f"{LABELS_NAME} {model_of(name)}"
        result.append(row)
    return result
