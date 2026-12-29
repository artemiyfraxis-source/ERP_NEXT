"""Тексты карт `INS_tape` и `INS_гофра_неразрез` для жгута из нескольких коаксиальных кабелей (29.12.2026).

    ERP_DATABASE_URL=... PYTHONPATH=backend python apply_texts.py                                  # пробный прогон с репетицией
    ERP_DATABASE_URL=... PYTHONPATH=backend python apply_texts.py --apply --rollback-out rb.json
    ERP_DATABASE_URL=... PYTHONPATH=backend python apply_texts.py --rollback rb.json [--apply]

Запись, отказы, откат и репетиция ревизий — скрипта прохода ЭТК 22.12 (`../operation-templates-etk-pass-1222/`), здесь
только свой `texts.json` и своё имя в журнале.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location(
    "apply_texts_cable_gland_1229", HERE.parent / "operation-templates-etk-pass-1222" / "apply_texts.py")
SCRIPT = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(SCRIPT)

SCRIPT.AUTHOR = "Тексты карт для жгута из коаксиальных кабелей — 29.12.2026"
SCRIPT.ROLLBACK_AUTHOR = "Откат текстов карт для жгута из коаксиальных кабелей — 29.12.2026"
# Имя по умолчанию у `actor()` связано при импорте чужого скрипта — без этой строки запись подписалась бы проходом 22.12.
SCRIPT.actor.__defaults__ = (SCRIPT.AUTHOR,)
SCRIPT.load_payload = lambda: json.loads((HERE / "texts.json").read_text(encoding="utf-8"))

if __name__ == "__main__":
    sys.exit(SCRIPT.main(sys.argv[1:]))
