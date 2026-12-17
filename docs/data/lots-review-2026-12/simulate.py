"""Read-only check of the lots-review CSVs against production (no writes anywhere).

Runs inside a one-off api container with a read-only session (PGOPTIONS=-c default_transaction_read_only=on):
loads every lot, then in MEMORY applies step0.csv, changes.csv and the merges (merges.json: lot id → new article /
name) with the CLI's own `apply_changes` over a fake unit of work, so «было»/skip rules are exactly those of
`lot_names_refresh --apply --from`. Then `plan_changes` (no model) on the result shows what the generator would still
change or send to review. Usage (files under /tmp in the container):

    python simulate.py /tmp/step0.csv /tmp/changes.csv /tmp/merges.json /tmp/out [/tmp/refs.json]

refs.json (optional) — the reference-rows.md corrections applied to the records in memory before the run.
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from dataclasses import replace
from pathlib import Path
from uuid import UUID

from app.database import (
    build_engine,
    build_purchasing_uow_factory,
    build_references_uow_factory,
    build_warehouse_uow_factory,
)
from app.modules.warehouse.reference_fields import item_types
from app.shared.clock import moscow_now
from app.shared.identity import Actor
from app.workflows import lot_names_refresh as lnr
from app.workflows.item_names import reference_records
from app.workflows.stock_receipt import purchasing_item


class _Repo:
    def __init__(self, lots: dict[UUID, object]):
        self.lots = lots

    def get(self, lot_id):
        return self.lots.get(lot_id)

    def add(self, lot):
        self.lots[lot.id] = lot


class _Audit:
    def add(self, event):
        pass


class _Uow:
    def __init__(self, lots):
        self.warehouse, self.audit = _Repo(lots), _Audit()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def commit(self):
        pass


def main(step0: str, changes: str, merges: str, out: str, refs: str = "") -> int:
    out_dir = Path(out)
    out_dir.mkdir(parents=True, exist_ok=True)
    engine = build_engine(os.environ["ERP_DATABASE_URL"])
    try:
        warehouse = build_warehouse_uow_factory(engine)
        types = item_types(warehouse())
        with warehouse() as uow:
            lots = {lot.id: lot for lot in uow.warehouse.every()}
        purchasing = build_purchasing_uow_factory(engine)
        records = reference_records(build_references_uow_factory(engine))
        catalog = lnr.Catalog(records, lambda article: purchasing_item(purchasing, article))
        before = lnr.plan_changes(list(lots.values()), catalog, types, None)
        print(f"СЕЙЧАС: партий {before.lots}, на проверку {len(before.review)}, изменений генератора {len(before.changes)}")
        # reference-rows.md corrections, in memory: [{"id": record uuid, "set": {field: value}}]
        fixes = {UUID(item["id"]): item["set"] for item in json.loads(Path(refs).read_text(encoding="utf-8"))} if refs else {}
        if fixes:
            records = [replace(record, fields={**record.fields, **fixes[record.id]}) if record.id in fixes else record
                       for record in records]
            catalog = lnr.Catalog(records, lambda article: purchasing_item(purchasing, article))
            print(f"СПРАВОЧНИК: поправлено строк {sum(record.id in fixes for record in records)} из {len(fixes)}")
        actor = Actor(id=uuid.uuid4(), name="симуляция", department="")
        for label, path in (("ШАГ 0", step0), ("ПРАВКИ", changes)):
            result = lnr.apply_changes(lnr.read_csv(Path(path)), lambda: _Uow(lots), actor, moscow_now(), types)
            print(f"{label} ({path}): " + lnr.format_applied(result))
        for item in json.loads(Path(merges).read_text(encoding="utf-8")):
            lot = lots[UUID(item["id"])]
            print(f"СЛИЯНИЕ: {lot.grn} «{lot.article}» → «{item['article']}»: версия перед PUT {lot.version} "
                  f"(сейчас в базе {item.get('version', '?')}), имя «{lot.name}»")
            lots[lot.id] = replace(lot, article=item["article"], version=lot.version + 1)
        print(f"СЛИЯНИЯ: партий {len(json.loads(Path(merges).read_text(encoding='utf-8')))}")
        after = lnr.plan_changes(list(lots.values()), catalog, types, None)
    finally:
        engine.dispose()
    print(f"ПОСЛЕ: на проверку {len(after.review)}, изменений генератора {len(after.changes)} "
          f"(наименование {sum(c.field == 'name' for c in after.changes)})")
    lnr.write_csv(out_dir / "after-changes.csv", after.changes)
    lnr.write_review_csv(out_dir / "after-review.csv", after.review)
    for item in after.changes:
        if item.field == "name":
            print(f"  имя после: {item.grn} | {item.article} | «{item.was}» → «{item.now}» | {item.source}")
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:6]))
