"""Счётчики до и после записи карт резки кабеля (репетиция на копии базы и боевой запуск). Только чтение.

    ERP_DATABASE_URL=... python check.py

Записано верно: карт и строк стало на 2 больше, оба хеша прежних — те же, что до записи, у обеих карт «= payload: да» и станков 2,
нормы новых строк равны строкам CUT_COAX, ЭТК с новыми кодами — 0 (до патча «cable-card» пересборки выданных ЭТК).
«Многожильный кабель на карте коаксиала» — сколько операций ждут этого патча. «Запросов пересчёта ЭТК в очереди» — патч запускать, когда 0.
"""

import hashlib
import json
import os
import sys
from pathlib import Path

from sqlalchemy import create_engine, text

PAYLOAD = {item["code"]: item for item in json.loads(Path(__file__).with_name("payload.json").read_text(encoding="utf-8"))}
NORMS = ("tOp", "tPrep", "tMachine")


def _json(value):
    return json.loads(value) if isinstance(value, str) else (value or {})


def _same(card: dict, want: dict) -> bool:
    def view(record, group, keys):
        return [{key: str(item.get(key) or "") for key in keys} for item in record.get(group) or []]
    return (all(card.get(key) == want[key] for key in ("name", "safety", "defects"))
            and all(view(card, group, keys) == view(want, group, keys) for group, keys in (
                ("steps", ("kind", "text", "tolerance")), ("tooling", ("section", "name", "inventory_number")))))


def _hash(lines) -> str:
    return hashlib.sha256("\n".join(sorted(lines)).encode("utf-8")).hexdigest()[:16]


def _cores(op: dict) -> bool:
    values = [str(wire.get("cores") or "1").replace(",", ".") for wire in op.get("wires") or [] if isinstance(wire, dict)]
    return any(float(value) > 1 for value in values if value.replace(".", "", 1).isdigit())


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
with create_engine(os.environ["ERP_DATABASE_URL"]).connect() as db:
    cards = db.execute(text("select id, code, raw_rows, edited from techcard_operation_templates")).all()
    rows = [_json(value) for value in db.execute(text("select fields from tech_operation_records where tab = 'op'")).scalars()]
    code_of = lambda fields: str(fields.get("opNumber") or "").strip()  # noqa: E731
    print(f"карт: {len(cards)} | строк БД.ОП: {len(rows)}")
    print("хеш прежних карт:", _hash(json.dumps([code, _json(raw), _json(edited)], ensure_ascii=False, sort_keys=True)
                                     for _id, code, raw, edited in cards if code not in PAYLOAD),
          "| хеш прежних строк БД.ОП:", _hash(json.dumps(fields, ensure_ascii=False, sort_keys=True)
                                              for fields in rows if code_of(fields) not in PAYLOAD))
    for code, item in PAYLOAD.items():
        own = [(card_id, _json(edited)) for card_id, card_code, _raw, edited in cards if card_code == code]
        machines = sum(db.execute(text("select count(*) from equipment_template_tools where template_id = :id and model_id is not null"),
                                  {"id": card_id}).scalar() for card_id, _edited in own)
        same = "да" if own and _same(own[0][1], item["record"]) else "нет"
        print(f"{code}: карт {len(own)}, = payload: {same}, станков {machines}")
        for row_code in (code, item["analog"]):
            found = [fields for fields in rows if code_of(fields) == row_code]
            print(f"  БД.ОП {row_code}:", "нет" if not found else " | ".join(f"{key} {found[0].get(key)}" for key in NORMS))
    new = waiting = 0
    for value in db.execute(text("select document from techcard_projects where document is not null")).scalars():
        document = _json(value)
        operations = [op for op in document.get("operations") or [] if isinstance(op, dict)]
        recipe = [op for op in (document.get("build_config") or {}).get("ops") or [] if isinstance(op, dict)]
        new += any(str(op.get("code") or "").strip() in PAYLOAD for op in operations)
        if len(recipe) == len(operations):
            waiting += sum(str(op.get("code") or "").startswith("CUT_COAX+") and source.get("type") == "cutWireStrip" and _cores(source)
                           for op, source in zip(operations, recipe))
    print(f"ЭТК с новыми картами: {new} | многожильный кабель на карте коаксиала: {waiting} операций")
    queue = db.execute(text("select count(*) from techcard_refresh_requests where processed_at is null")).scalar()
    print(f"запросов пересчёта ЭТК в очереди: {queue}")
