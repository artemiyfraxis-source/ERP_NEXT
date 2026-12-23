"""A КБ is corrected for its stand adapters inside its own band (coordinator 23.12.2026) — behind one server switch.

The grid of an instrument session goes to 18 ГГц, the file of a TNC adapter ends at 11: it never «covers the points of the
session» (СТО ФРАК-002-2026 п. 12.5.2, item 2), so a КБ to 11 ГГц kept the adapter in its result, with a widened U. What is not
judged need not be corrected: with the switch the file has to reach the points of the sweep inside the band of the КБ
(`adapter_band.correction_sweeps`), and the file of the result keeps those points only. No file is ever continued (item 3).

OFF until the change of the СТО is signed (пп. 12.5.2, 12.5.3): the passport of a КБ names that method. `VNA_BAND_CORRECTION=1` in
the server's `config/.env` turns it on, without a migration. Anything else — every plan, sweep and record is the one of before.
It decides what is measured from then on; a record made with it says so itself (`vswr.ITEM_BAND`) and stays what it is.
"""

from __future__ import annotations

import os

SWITCH = "VNA_BAND_CORRECTION"


def enabled() -> bool:
    return os.getenv(SWITCH, "").strip() == "1"
