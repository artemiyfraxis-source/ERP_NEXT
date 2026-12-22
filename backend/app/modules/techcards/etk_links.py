"""Read-time links of an ETK document: both ends of every wire and the composition of every splice (12.12.2026).

The sheet needs a connection table with both ends of each wire or core («X1:1 → X2:1», «X1:2 → С1») and which wires
enter which splice. Issued documents mostly lack them: the generator form writes `config.connections` only for cores
with pins on both ends, and a splice operation keeps only counts. Storing new keys would make `etk_refresh` revise every
issued card, so both are DERIVED HERE, on read, from the document's own `build_config` — the way housings, parts and the
route are attached (`etk_read.card_view`). Nothing of it is ever stored, and nothing is guessed: an end the config does
not know is not written.

What is added (view only):
- `document.connections` — the whole derived table when the stored document has no `connections` key; a stored
  table gets only the derived splice and free-tail rows APPENDED (coordinator 12.12.2026: a stored row is never changed
  or removed, a wire core whose connector end a stored row has is left alone, nothing repeats): rows `{wire, from, to}` in the shape the form writes (`tcGenLogic.connections_`), a connector end
  `{end: "А1", conn, label, pin}`; new ends without a pin — a splice `{end: "С1", kind: "splice", label, conn: ""}` and a
  free tail `{end: "хвост", kind: "free", label: "", conn: ""}`. Sources: the pins of both ends (`pinout.ends`, else the
  operations' `pins`), the splices and tails of the form (`pinout.splices`, `pinout.tails`). A topology v1 card has its
  table from the build already.
- `operations[splice].fields.spliceSets` — `[{name, size, ends: [{side, wire, color, to}]}]` (`to` — «X1:2», another
  splice's name or «хвост», "" — not known): from topology v1 (`physicalConnections`), else `pinout.splices` with the
  names of the form snapshot (`gen_state.S.splices`), else the operation's branch / label. A splice group given only by
  COUNT keeps no key (the figure says «по чертежу» as before).
Hand-edited operations (`edited`, `manual_operation_keys`) get no links: no splice set for them, no row through their
connector or splice.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
import re
from typing import Any

from .etk_wording import end_letters, end_letters_of, end_name
from .project_cards import TechcardValidationError, operation_key

SPLICE = "splice"
FREE = "free"
FREE_END = "хвост"
_CONNECTOR_OP = re.compile(r"^(?:prsTerm|insTerm|solderConn)([AB])(\d+)$")
_OP_PRIORITY = {"insTerm": 0, "solderConn": 1, "prsTerm": 2}
_SIDE_RU = {"A": "А", "B": "В"}
# An end key's side by its head. Keys are «А1» / «В1» (they stay identifiers in a card with `endLetters` too); «Б» is read as
# side B as well, so a key written with the name's letter is never dropped or a KeyError.
_SIDE_OF_KEY = {"А": "A", "В": "B", "Б": "B"}
_SPLICE_LABEL = re.compile(
    r"^Сростки\s+(?!—)(.+?)(?:\s+(?:опрессовкой гильзой|ленточным обжимом|ультразвуковой сваркой))?\s+—\s")
_REST_BRANCH = "остальные"


def _text(value: object) -> str:
    return str(value or "").strip()


def _list(value: object) -> list[Any]:
    return value if isinstance(value, list) else []


def _map(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def core_pins(value: object) -> list[int | None]:
    """`parseCorePins_` of the form: the k-th place is the k-th core of the wire row (cables × cores), None — this core
    does not come here. «1, 2, 3», «1-6», «11:1-9» (from the 11th core), «_» (skip one core)."""
    out: list[int | None] = []
    for token in re.split(r"[,;\s]+", str(value or "")):
        if token == "_":
            out.append(None)
            continue
        match = re.fullmatch(r"(?:(\d+):)?(\d+)(?:-(\d+))?", token)
        if not match:
            continue
        if match.group(1):
            at = int(match.group(1)) - 1
            if at < 0 or at > 2000:
                continue
            while len(out) < at:
                out.append(None)
        start = int(match.group(2))
        finish = int(match.group(3)) if match.group(3) else start
        step = 1 if finish >= start else -1
        pin = start
        for _ in range(200):
            if pin > 0:
                out.append(pin)
            if pin == finish:
                break
            pin += step
    while out and out[-1] is None:
        out.pop()
    return out


def _count(value: object) -> int:
    try:
        number = round(float(str(value).replace(",", ".")))
    except (TypeError, ValueError):
        return 1
    return max(1, number)


def _hand_edited(op: Mapping[str, Any], manual: set[str]) -> bool:
    if op.get("edited") or op.get("card_source") == "edited":
        return True
    try:
        return operation_key(dict(op)) in manual
    except TechcardValidationError:
        return False


class _Wire:
    """One row of `build_config.wires` (position = the form's active wire position `pos`)."""

    def __init__(self, raw: Mapping[str, Any]):
        self.name = _text(raw.get("art")) or _text(raw.get("name"))
        cores = _count(raw.get("cores")) if raw.get("cores") is not None else 1
        self.cable = cores > 1
        self.units = _count(raw.get("qty")) * cores
        self.colors = [str(color or "") for color in _list(raw.get("coreColors"))] if self.cable else []

    def color(self, unit: int) -> str:
        return self.colors[unit] if unit < len(self.colors) else ""

    def label(self, unit: int) -> str:
        """The wire of a connection row as the form names it: «LiYCY 4x0,5 · белый/синий», a shield «… · экран»."""
        if unit >= self.units:
            return f"{self.name or 'Кабель'} · экран"
        color = self.color(unit)
        return f"{self.name} · {color}" if color else self.name


class _Links:
    def __init__(self, document: Mapping[str, Any], config: Mapping[str, Any], manual: set[str]):
        self.config = config
        self.complex = config.get("tab") == "complex"
        self.wires = [_Wire(raw) if isinstance(raw, Mapping) else None for raw in _list(config.get("wires"))]
        self.config_ops = [op for op in _list(config.get("ops")) if isinstance(op, Mapping)]
        self.operations = _list(document.get("operations"))
        self.pinout = _map(config.get("pinout"))
        # Connector ends of the config («А1» → connector, label) and the ends a hand edit closed.
        self.ends: dict[str, dict[str, str]] = {}
        for op in self.config_ops:
            match = _CONNECTOR_OP.match(_text(op.get("opKey")))
            if match:
                ep = _map(op.get("ep"))
                key = _SIDE_RU[match.group(1)] + match.group(2)
                found = self.ends.setdefault(key, {"conn": "", "label": ""})
                found["conn"] = found["conn"] or _text(ep.get("connArt")) or _text(ep.get("connName"))
                found["label"] = found["label"] or _text(ep.get("label"))
        self.closed_ends: set[str] = set()
        self.edited_splice_ops: set[str] = set()
        for op in self.operations:
            if not isinstance(op, Mapping) or not _hand_edited(op, manual):
                continue
            match = _CONNECTOR_OP.match(_text(op.get("opKey")))
            if match:
                self.closed_ends.add(_SIDE_RU[match.group(1)] + match.group(2))
            if op.get("type") == SPLICE:
                self.edited_splice_ops.add(_text(op.get("opKey")))
        self.cores = self._cores()
        self.splices = self._splices()
        self.tails = {(end["pos"], end["unit"], end["side"]) for end in map(self._wire_end, _list(self.pinout.get("tails")))
                      if end is not None}
        self.names = self._splice_names()
        self.members = self._members()

    # ── sources ──

    @staticmethod
    def _wire_end(raw: object) -> dict[str, Any] | None:
        end = _map(raw)
        pos, unit, side = end.get("pos"), end.get("unit"), end.get("side")
        if type(pos) is not int or type(unit) is not int or pos < 0 or unit < 0 or side not in ("A", "B"):
            return None
        return {"pos": pos, "unit": unit, "side": side}

    def _cores(self) -> dict[str, dict[int, list[int | None]]]:
        """{end key: {wire pos: core pins}} — `pinout.ends` (the form's own record); a card without it — the operations'
        `pins`, for a wire row of the operation equal to exactly one row of `wires` (a part of a cable routed here has a
        changed row: not known which cores, not taken)."""
        found: dict[str, dict[int, list[int | None]]] = {}
        if self.pinout:
            for end in _list(self.pinout.get("ends")):
                key = _text(_map(end).get("end"))
                if not key or key[0] not in _SIDE_OF_KEY:
                    continue
                for wire in _list(_map(end).get("wires")):
                    pos = _map(wire).get("pos")
                    if type(pos) is int and 0 <= pos < len(self.wires):
                        found.setdefault(key, {})[pos] = core_pins(_map(wire).get("pins"))
                if key not in self.ends and _text(_map(end).get("conn")):
                    self.ends[key] = {"conn": _text(_map(end).get("conn")), "label": ""}
                elif key in self.ends and _text(_map(end).get("conn")):
                    self.ends[key]["conn"] = _text(_map(end).get("conn"))
            return found
        raw_wires = _list(self.config.get("wires"))
        chosen: dict[str, Mapping[str, Any]] = {}
        for op in self.config_ops:
            match = _CONNECTOR_OP.match(_text(op.get("opKey")))
            if not match or not any(_text(pin) for pin in _list(op.get("pins"))):
                continue
            key = _SIDE_RU[match.group(1)] + match.group(2)
            if key not in chosen or _OP_PRIORITY[str(op.get("type"))] < _OP_PRIORITY[str(chosen[key].get("type"))]:
                chosen[key] = op
        for key, op in chosen.items():
            pins = _list(op.get("pins"))
            for index, wire in enumerate(_list(op.get("wires"))):
                same = [pos for pos, raw in enumerate(raw_wires) if raw == wire]
                if len(same) == 1 and index < len(pins):
                    listed: list[int | None] = []
                    for token in re.split(r"[,;\s]+", str(pins[index] or "")):
                        if re.fullmatch(r"\d+", token) and int(token) > 0:
                            listed.append(int(token))
                    if listed:
                        found.setdefault(key, {})[same[0]] = listed
        return found

    def _splices(self) -> list[list[dict[str, Any]]]:
        result = []
        for raw in _list(self.pinout.get("splices")):
            ends = [end for end in map(self._wire_end, _list(raw)) if end is not None]
            if len(ends) != len(_list(raw)):
                return []  # a record this reader does not understand: no splice is taken from it
            result.append(ends)
        return result

    def _splice_names(self) -> list[str]:
        """Names of `pinout.splices` («С1» or the technologist's «X10»): from the form snapshot when its splices are the
        same ends in the same order; else from the one splice operation that names all the drawn splices in its label;
        else "" (not known)."""
        names = [""] * len(self.splices)
        if not self.splices:
            return names
        state = _map(_map(self.config.get("gen_state")).get("S"))
        if state:
            active = [wire for wire in _list(state.get("wires")) if isinstance(wire, Mapping) and wire.get("compId")]
            pos_of = {wire.get("idx"): pos for pos, wire in enumerate(active)}
            listed: list[tuple[str, list[dict[str, Any]]]] = []
            for index, splice in enumerate(_list(state.get("splices"))):
                ends = [{"pos": pos_of[end.get("idx")], "unit": end.get("unit"), "side": end.get("side")}
                        for end in _list(_map(splice).get("ends")) if isinstance(end, Mapping) and end.get("idx") in pos_of]
                if ends:
                    listed.append((_text(_map(splice).get("name")) or f"С{index + 1}", ends))
            if [ends for _, ends in listed] == self.splices:
                return [name for name, _ in listed]
        drawn = [index for index, ends in enumerate(self.splices) if len(ends) >= 2]
        ops = [op for op in self.config_ops if op.get("type") == SPLICE]
        if len(ops) == 1:
            labelled = self._op_names(ops[0])
            if labelled and len(labelled) == len(drawn) == _count(ops[0].get("units") or len(drawn)):
                for index, name in zip(drawn, labelled):
                    names[index] = name
        return names

    @staticmethod
    def _op_names(op: Mapping[str, Any]) -> list[str]:
        branch = _text(op.get("branch"))
        if branch == _REST_BRANCH:
            return []
        if not branch:
            match = _SPLICE_LABEL.match(_text(op.get("label")))
            branch = match.group(1) if match else ""
        return [name for name in (part.strip() for part in branch.split(",")) if name]

    def _members(self) -> dict[str, list[int]]:
        """{splice op key: indexes of `pinout.splices`} — by the names the operation lists (its branch, else its label),
        every name found once among the named drawn splices and as many as the operation's `units`."""
        by_name: dict[str, list[int]] = {}
        for index, name in enumerate(self.names):
            if name and len(self.splices[index]) >= 2:
                by_name.setdefault(name, []).append(index)
        result: dict[str, list[int]] = {}
        for op in self.config_ops:
            if op.get("type") != SPLICE:
                continue
            wanted = self._op_names(op)
            if not wanted or any(len(by_name.get(name, ())) != 1 for name in wanted) or len(set(wanted)) != len(wanted):
                continue
            if op.get("units") is not None and _count(op.get("units")) != len(wanted):
                continue
            result[_text(op.get("opKey"))] = [by_name[name][0] for name in wanted]
        return result

    # ── ends ──

    def _blocked_splices(self) -> set[int]:
        blocked: set[int] = set()
        for key in self.edited_splice_ops:
            members = self.members.get(key)
            blocked.update(members if members is not None else range(len(self.splices)))
        return blocked

    def _joints(self) -> dict[tuple[int, int, str], tuple[str, int]]:
        joints: dict[tuple[int, int, str], tuple[str, int]] = {}
        for index, ends in enumerate(self.splices):
            for end in ends:
                joints[(end["pos"], end["unit"], end["side"])] = (SPLICE, index)
        for end in self.tails:
            joints.setdefault(end, (FREE, -1))
        return joints

    def _splice_name(self, index: int) -> str:
        return self.names[index] or f"С{index + 1}"

    def _joint_end(self, joint: tuple[str, int]) -> dict[str, Any]:
        kind, index = joint
        if kind == SPLICE:
            return {"end": self._splice_name(index), "kind": SPLICE, "label": self.names[index], "conn": ""}
        return {"end": FREE_END, "kind": FREE, "label": "", "conn": ""}

    def _connector_end(self, key: str, pin: int) -> dict[str, Any]:
        info = self.ends.get(key, {})
        return {"end": key, "conn": info.get("conn", ""), "label": info.get("label", "") if self.complex else "", "pin": pin}

    def _at(self, pos: int, unit: int) -> list[tuple[str, int]]:
        """Connector ends of a wire core with a pin, in the form's order (side А before В, by ordinal)."""
        found = []
        for key in sorted(self.cores, key=lambda item: (item[0] != "А", int(item[1:]) if item[1:].isdigit() else 0)):
            pins = self.cores[key].get(pos)
            if pins and unit < len(pins) and pins[unit] is not None:
                found.append((key, pins[unit]))
        return found

    # ── results ──

    def connections(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        joints = self._joints()
        blocked = self._blocked_splices()
        for pos, wire in enumerate(self.wires):
            if wire is None:
                continue
            lengths = [len(by_pos[pos]) for by_pos in self.cores.values() if pos in by_pos]
            lengths += [unit + 1 for (at, unit, _side) in joints if at == pos]
            for unit in range(max(lengths, default=0)):
                at = self._at(pos, unit)
                name = wire.label(unit)
                extra: dict[str, Any] = {"shield": True} if unit >= wire.units else {}
                if any(wire.colors):
                    extra = {**extra, "wirePos": pos, "unit": unit}
                closed = any(key in self.closed_ends for key, _ in at)
                if len(at) >= 2 and not closed:
                    first = self._connector_end(*at[0])
                    rows.extend({"wire": name, "from": first, "to": self._connector_end(*other), **extra} for other in at[1:])
                for side in ("A", "B"):
                    joint = joints.get((pos, unit, side))
                    if joint is None or (joint[0] == SPLICE and joint[1] in blocked):
                        continue
                    if any(_SIDE_OF_KEY[key[0]] == side for key, _ in at):
                        continue  # a connector and a joint on the same end: the config contradicts itself
                    other = [item for item in at if _SIDE_OF_KEY[item[0][0]] != side]
                    if len(other) == 1:
                        if other[0][0] not in self.closed_ends:
                            rows.append({"wire": name, "from": self._connector_end(*other[0]), "to": self._joint_end(joint),
                                         **extra})
                    elif not other and side == "B":
                        start = joints.get((pos, unit, "A"))
                        if (start is None or (start[0] == SPLICE and start[1] in blocked)
                                or (start[0] == FREE and joint[0] == FREE)):
                            continue
                        rows.append({"wire": name, "from": self._joint_end(start), "to": self._joint_end(joint), **extra})
        return rows

    def _to(self, pos: int, unit: int, side: str, joints: Mapping[tuple[int, int, str], tuple[str, int]]) -> str:
        """Where the other end of a spliced wire core goes: «X1:2» (connector label, else its key), another splice, «хвост»."""
        other = "B" if side == "A" else "A"
        at = [item for item in self._at(pos, unit) if _SIDE_OF_KEY[item[0][0]] == other]
        if len(at) == 1:
            key, pin = at[0]
            if key in self.closed_ends:
                return ""
            return f"{end_name(key, self.ends.get(key, {}).get('label'))}:{pin}"
        joint = joints.get((pos, unit, other)) if not at else None
        if joint is None:
            return ""
        return self._splice_name(joint[1]) if joint[0] == SPLICE else FREE_END

    def splice_sets(self) -> dict[str, list[dict[str, Any]]]:
        """{splice op key: spliceSets} of the operations whose splices are known one by one."""
        if self.config.get("topologyVersion") == 1:
            return self._physical_sets()
        joints = self._joints()
        result: dict[str, list[dict[str, Any]]] = {}
        for key, members in self.members.items():
            sets = []
            for index in members:
                ends = []
                for end in self.splices[index]:
                    wire = self.wires[end["pos"]] if end["pos"] < len(self.wires) else None
                    ends.append({"side": end["side"], "wire": wire.name if wire else "",
                                 "color": wire.color(end["unit"]) if wire else "",
                                 "to": self._to(end["pos"], end["unit"], end["side"], joints)})
                sets.append({"name": self._splice_name(index), "size": len(ends), "ends": ends})
            result[key] = sets
        return result

    def _physical_sets(self) -> dict[str, list[dict[str, Any]]]:
        """Topology v1: every physical segment names both its ends; a splice is the segment ends with its `spliceId`."""
        wires = {raw.get("idx"): _Wire(raw) for raw in _list(self.config.get("wires")) if isinstance(raw, Mapping)}
        by_splice: dict[str, list[dict[str, Any]]] = {}
        labels: dict[str, str] = {}

        def far(end: Mapping[str, Any]) -> str:
            kind = end.get("kind")
            if kind == "pin":
                return f"{_text(end.get('label')) or _text(end.get('conn'))}:{end.get('pin')}"
            if kind == SPLICE:
                return _text(end.get("label"))
            if kind == FREE:
                return FREE_END
            material = _map(end.get("material"))
            return _text(material.get("art")) or _text(material.get("name"))

        for segment in _list(self.config.get("physicalConnections")):
            segment = _map(segment)
            wire = wires.get(segment.get("idx"))
            unit = segment.get("unit") if type(segment.get("unit")) is int else 0
            for own, peer in (("from", "to"), ("to", "from")):
                end = _map(segment.get(own))
                splice_id = _text(end.get("spliceId"))
                if end.get("kind") != SPLICE or not splice_id:
                    continue
                labels.setdefault(splice_id, _text(end.get("label")))
                side = _map(end.get("end")).get("side")
                by_splice.setdefault(splice_id, []).append({
                    "side": side if side in ("A", "B") else "", "wire": _text(segment.get("wire")),
                    "color": wire.color(unit) if wire else "", "to": far(_map(segment.get(peer)))})
        result: dict[str, list[dict[str, Any]]] = {}
        for op in self.config_ops:
            ids = [_text(item) for item in _list(op.get("spliceIds"))]
            if op.get("type") != SPLICE or not ids or any(item not in by_splice for item in ids):
                continue
            result[_text(op.get("opKey"))] = [
                {"name": labels.get(item, ""), "size": len(by_splice[item]), "ends": by_splice[item]} for item in ids]
        return result


def _appended(stored: Sequence[Any], derived: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Of the derived rows, those a stored table lacks (coordinator 12.12.2026): only rows with a splice or a free-tail
    end; a row whose connector end (end key + pin) a stored row already has is that wire core's stored row — left
    alone; a row equal to one already there is not repeated (a second read gives the same view)."""
    taken: set[tuple[str, object]] = set()
    for row in stored:
        for side in ("from", "to"):
            end = _map(_map(row).get(side))
            if "pin" in end:
                taken.add((_text(end.get("end")), end.get("pin")))
    added: list[dict[str, Any]] = []
    for row in derived:
        ends = (row["from"], row["to"])
        if not any(end.get("kind") in (SPLICE, FREE) for end in ends):
            continue
        if any("pin" in end and (end["end"], end["pin"]) in taken for end in ends):
            continue
        if row in stored or row in added:
            continue
        added.append(row)
    return added


def attach_links(document: Mapping[str, Any] | None, manual_keys: Iterable[str] = ()) -> Mapping[str, Any] | None:
    """The document with the read-time links (see the module doc) — a new dict; the given one is never changed. A
    document without a generator config (coax, hand-built, imported) is returned as it is."""
    if not isinstance(document, Mapping):
        return document
    config = document.get("build_config")
    if not isinstance(config, Mapping) or config.get("mode") == "coax" or config.get("tab") in ("coax", "manual"):
        return document
    with end_letters(end_letters_of(config)):
        return _attached(document, config, manual_keys)


def _attached(document: Mapping[str, Any], config: Mapping[str, Any], manual_keys: Iterable[str]) -> dict[str, Any]:
    """`attach_links` under the card's end letters: a splice end «to» names a connector end without a designation «Б1» in a
    card with `endLetters` (the end KEYS in the rows stay «А1» / «В1»)."""
    links = _Links(document, config, set(manual_keys))
    result: dict[str, Any] = dict(document)
    if config.get("topologyVersion") != 1:
        stored = document.get("connections")
        if "connections" not in document:
            rows = links.connections()
            if rows:
                result["connections"] = rows
        elif isinstance(stored, list):
            added = _appended(stored, links.connections())
            if added:
                result["connections"] = [*stored, *added]
    sets = links.splice_sets()
    if sets:
        operations: list[Any] = []
        for op in links.operations:
            key = _text(op.get("opKey")) if isinstance(op, Mapping) else ""
            if (isinstance(op, Mapping) and op.get("type") == SPLICE and key in sets
                    and key not in links.edited_splice_ops):
                fields = op.get("fields") if isinstance(op.get("fields"), Mapping) else {}
                op = {**op, "fields": {**fields, "spliceSets": sets[key]}}
            operations.append(op)
        result["operations"] = operations
    return result


def served_document(document: Mapping[str, Any] | None, manual_keys: Sequence[str] = ()) -> Mapping[str, Any] | None:
    """`attach_links` for the read paths: a config this reader cannot follow never breaks the read — the document is
    served as stored (the links are a view, the stored card stays the source)."""
    try:
        return attach_links(document, manual_keys)
    except Exception:  # noqa: BLE001 — a view enrichment must not fail a card read
        return document
