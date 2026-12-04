"""Permanent port adapters of a VNA (owner, 03.12.2026).

The port cables are no longer mated directly: one permanent adapter stays on port 1, the other on port 2 (3.5 mm male -
3.5 mm female; the female side sits on the cable's SMA male end, the outer end is 3.5 mm male). They are INSIDE the
calibration, so the calibration plane is their outer end and ERP never corrects or lists them as stand adapters.
Pure functions over (key, inventory number, RfDetails); no persistence.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from .rf_interfaces import RfDetails


def port_order(number: str) -> tuple:
    """Port order key of an inventory number: the numeric part first, then the prefix — «ВО.001» before «СИ.007»
    whatever the category letters (renumbering 04.12.2026)."""
    text = str(number or "").strip()
    return (tuple(int(part) for part in re.findall(r"\d+", text)), re.sub(r"[\d.\s]+", "", text).upper(), text)


def port_adapter_sides(rf: RfDetails) -> tuple[int, int] | None:
    """(inner, outer) interface indexes of a 3.5 mm male-female adapter, else None.

    inner is the female side (it sits on the cable), outer is the male side (the calibration plane)."""
    if rf.role != "adapter" or not rf.confirmed or len(rf.interfaces) != 2:
        return None
    male = [i for i, p in enumerate(rf.interfaces) if (p.series, p.body, p.center) == ("3.5mm", "вилка", "штырь")]
    female = [i for i, p in enumerate(rf.interfaces) if (p.series, p.body, p.center) == ("3.5mm", "розетка", "гнездо")]
    return (female[0], male[0]) if len(male) == 1 and len(female) == 1 else None


def select_port_adapters(children: Iterable[tuple[object, str, RfDetails]]) -> tuple[list, str | None]:
    """Keys of the permanent adapters of ports 1 and 2 among the children of one VNA, plus a problem text.

    `children` are (key, inventory number, rf) of the VNA's usable child cards. Port 1 gets the lower inventory
    number (as for the cables) by `port_order`: numeric part, then prefix. No candidates -> ([], None): the old
    behaviour (cable end is the plane) applies. Exactly one candidate cannot serve two ports -> a problem."""
    found = sorted(((number, str(key), key) for key, number, rf in children if port_adapter_sides(rf)),
                   key=lambda entry: (port_order(entry[0]), entry[1]))
    if not found:
        return [], None
    if len(found) == 1:
        return [], (f"У ВАЦ найден один постоянный переход порта ({found[0][0]}); нужны два — по одному на порт")
    return [found[0][2], found[1][2]], None


def outer_interface(rf: RfDetails):
    """The outer (3.5 mm male) interface of a port adapter, where the calibration plane is."""
    sides = port_adapter_sides(rf)
    return rf.interfaces[sides[1]] if sides else None
