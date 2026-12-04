"""Operation templates: every СТО defect row into the class group СТО ФРАК-001-2026 ред. 4 gives it, one guarded transaction.

    # 1. dry run (default): every template, its content hash and what would move; nothing is written
    ERP_DATABASE_URL=... PYTHONPATH=backend python apply_sto_class.py --plan-out sto-class-plan.json
    # 2. apply exactly that plan (its hash is printed by the dry run); the rollback file is written before the commit
    ERP_DATABASE_URL=... PYTHONPATH=backend python apply_sto_class.py --expect <plan hash> --rollback-out sto-class-rollback.json --apply
    # rollback (dry run without --apply)
    ERP_DATABASE_URL=... PYTHONPATH=backend python apply_sto_class.py --rollback sto-class-rollback.json [--apply]

ред. 4 gives 4.7.2 «Детали кожуха не надеты до заделки» and 4.11.1 «Заливка или герметизация до приёмки пайки» the class
«Критический»; the delivered templates list them under «Значительные» (the apply_sto_r4 plan, `classes`). The standard
decides (coordinator, 04.12.2026): a row moves into the group of its class.

A TRANSFORM over the current text (record edit over the sheet, as the ETK builder reads it), the same machinery as
../operation-templates-sto-r4/apply_sto_r4.py (imported, not copied: hashes, plan, guarded write, rollback columns):
- only a row whose class in the СТО (backend/data/sto-frak-00*.json, frozen in sto-codes.json) is one class and differs
  from its group's class moves; a «Критический / Значительный» row is never moved;
- it moves within its own «ТИПОВЫЕ ДЕФЕКТЫ — по …» block into the group of its class, in code order; a missing class
  group is created in the order Критические → Значительные → Малозначительные, a group left empty goes, the groups of
  that block are renumbered. Every other line of the text stays byte for byte;
- a person's wording of the row (not a name the СТО gave the code) is not moved, nor is any row of an unexpected shape
  (a row outside a class group, an unknown group title, two groups of one class, broken group numbers, 4.7.2 / 4.11.1
  in free text): the plan lists them under «check», outcome «check» when nothing else moves.

Guards as apply_sto_r4: --apply needs --expect (the dry-run plan hash, recomputed under row locks); ERP seed sheets
without a record edit are reported («seed»), not overwritten; every write is a record edit signed AUTHOR and queues the
standard ETK refresh (issued ETKs get revisions only through that job and ETK_AUTO_REVISION).
"""

from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime
import importlib.util
import json
import os
from pathlib import Path
import re
import sys

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.modules.techcards.application import ERP_TEMPLATE_AUTHOR
from app.modules.techcards.infrastructure import OperationCardTemplateRow, SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.operation_cards import normalize_record_edit
from app.workflows import etk_refresh  # noqa: F401 - the template write queues the ETK refresh in this transaction
from app.workflows.new_operation import NewOperationUnitOfWork

FOLDER = Path(__file__).resolve().parent
R4_FILE = FOLDER.parent / "operation-templates-sto-r4" / "apply_sto_r4.py"


def _load_r4():
    spec = importlib.util.spec_from_file_location("apply_sto_r4_for_class_1204", R4_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


r4 = _load_r4()

AUTHOR = "СТО ФРАК-001 ред. 4: классы дефектов — 04.12.2026"
ROLLBACK_AUTHOR = "Откат: классы дефектов СТО ФРАК-001 ред. 4 — 04.12.2026"
REASON = "СТО ФРАК-001-2026 ред. 4: строка дефекта переложена в группу своего класса (4.7.2, 4.11.1 — «Критический»)"
EVENT = "techcards.operation_template_sto_class"
OUTCOMES = ("changed", "unchanged", "check", "seed", "error")
CLASSES = ("Критический", "Значительный", "Малозначительный")
TITLES = {"Критический": "Критические — не допускаются:", "Значительный": "Значительные — не допускаются:",
          "Малозначительный": "Малозначительные — допускаются только перечисленные:"}
WATCH = ("4.7.2", "4.11.1")  # the rows of this decision: named in free text → check
NUMBERED = re.compile(r"^(\d+)\. ")


def actor(name: str = AUTHOR):
    return r4.actor(name)


def load_codes():
    return r4.load_codes()


class Notes:
    def __init__(self):
        self.moves: list[str] = []
        self.check: list[str] = []

    def counts(self) -> dict:
        return {"moved": len(self.moves), "check": len(self.check)}


def _key(code: str) -> list[int]:
    return [int(part) for part in code.split(".")]


def _group_class(title: str | None) -> str | None:
    return r4.GROUP_CLASS.get((title or "").split(" ", 1)[0])


def _parse_block(body: list[str]) -> list[dict]:
    groups: list[dict] = []
    for line in body:
        group = r4.GROUP.match(line)
        if group:
            groups.append({"title": group.group(1), "number": int(NUMBERED.match(line).group(1)), "parts": []})
            continue
        if not groups:
            groups.append({"title": None, "number": None, "parts": []})
        items = r4._split_items(line) if r4.ITEMS.match(line) else None
        groups[-1]["parts"].append(["items", items, line.endswith(".")] if items else ["text", line, None])
    return groups


def _regroup_block(doc: str, body: list[str], codes, notes: Notes) -> list[str] | None:
    """The block's new body lines, or None when nothing in it moves (it then stays exactly as written)."""
    groups = _parse_block(body)
    rows = codes.rows.get(doc, {})
    moves = []
    for group in groups:
        have = _group_class(group["title"])
        for part in group["parts"]:
            if part[0] != "items":
                continue
            for code, name in part[1]:
                expected = (rows.get(code) or {}).get("class")
                if expected not in CLASSES or have == expected:
                    continue  # unknown code, a two-class row («Критический / Значительный») or already in place
                if have is None:
                    notes.check.append(f"{code} {name}: строка вне группы класса («{group['title'] or 'без группы'}»), "
                                       f"в ред. 4 класс «{expected}» — проверить")
                elif not codes.ours(code, name):
                    notes.check.append(f"{code} «{name}»: ручная правка, в ред. 4 класс «{expected}», в карте группа "
                                       f"«{group['title']}» — не переложена, проверить")
                else:
                    moves.append((group, part, code, name, expected))
    if not moves:
        return None
    titled = [group for group in groups if group["title"] is not None]
    if [group["number"] for group in titled] != list(range(1, len(titled) + 1)):
        notes.check.append(f"{doc}: нумерация групп дефектов нарушена — строки не переложены, проверить")
        return None
    if any(_group_class(group["title"]) is None for group in titled):
        notes.check.append(f"{doc}: группа дефектов без класса в заголовке — строки не переложены, проверить")
        return None
    for expected in {move[4] for move in moves}:
        targets = [group for group in groups if _group_class(group["title"]) == expected]
        if len(targets) > 1 or (targets and sum(part[0] == "items" for part in targets[0]["parts"]) > 1):
            notes.check.append(f"{doc}: группа «{expected}» не одна или в ней несколько строк кодов — строки не "
                               "переложены, проверить")
            return None
    for group, part, code, name, expected in moves:
        part[1] = [item for item in part[1] if item[0] != code]
        target = next((g for g in groups if _group_class(g["title"]) == expected), None)
        if target is None:
            target = {"title": TITLES[expected], "number": None, "parts": []}
            rank = CLASSES.index(expected)
            at = next((index for index, g in enumerate(groups)
                       if g["title"] is not None and CLASSES.index(_group_class(g["title"])) > rank), len(groups))
            groups.insert(at, target)
        line = next((p for p in target["parts"] if p[0] == "items"), None)
        if line is None:
            line = ["items", [], True]
            target["parts"].insert(0, line)
        if all(item[0] != code for item in line[1]):
            at = next((index for index, item in enumerate(line[1]) if _key(item[0]) > _key(code)), len(line[1]))
            line[1].insert(at, (code, name))
        notes.moves.append(f"{code}: «{group['title']}» → «{target['title']}»")
    out, number = [], 0
    for group in groups:
        group["parts"] = [part for part in group["parts"] if part[0] == "text" or part[1]]
        if group["title"] is not None and not group["parts"]:
            continue
        if group["title"] is not None:
            number += 1
            out.append(f"{number}. {group['title']}")
        for kind, value, dot in group["parts"]:
            out.append(value if kind == "text" else "; ".join(f"{code} {name}" for code, name in value) + ("." if dot else ""))
    return out


def regroup_defects(text: str, codes, notes: Notes) -> str:
    lines = text.split("\n")
    heads = []
    end = len(lines)
    for index, line in enumerate(lines):
        if r4.TRAILER.match(line):
            end = index
            break
        header = r4.HEADER.match(line)
        if header:
            heads.append((index, header.group(1)))
    if not heads:
        for code in WATCH:
            if re.search(rf"(?<![\d.]){re.escape(code)}(?![\d.]*\d)", text):
                notes.check.append(f"строка {code} в свободном тексте (без групп классов) — проверить")
        return text
    out = lines[:heads[0][0]]
    for number, (start, doc) in enumerate(heads):
        stop = heads[number + 1][0] if number + 1 < len(heads) else end
        body = lines[start + 1:stop]
        new = _regroup_block(doc, body, codes, notes)
        out += [lines[start], *(body if new is None else new)]
    out += lines[end:]
    return "\n".join(out)


def regroup_record(record: dict, codes) -> tuple[dict, Notes]:
    notes = Notes()
    new = deepcopy(record)
    new["defects"] = regroup_defects(record["defects"], codes, notes)
    return new, notes


# ── the guarded write (hashes, plan and rollback columns of apply_sto_r4) ──

def apply_sto_class(uow, *, who, now, codes=None, expect: str | None = None, lock: bool = False):
    """Open UoW only; never commits. → (result, plan, rollback). `expect` — the dry-run plan hash: exactly that plan or
    nothing is written. `lock` — row locks on the templates (the real write)."""
    codes = load_codes() if codes is None else codes
    result = {key: [] for key in OUTCOMES}
    totals = {"templates": 0, "moved": 0, "check": 0}
    plan, writes = [], []
    query = select(OperationCardTemplateRow).order_by(OperationCardTemplateRow.code, OperationCardTemplateRow.id)
    for row in uow.session.scalars(query.with_for_update() if lock else query):
        card = uow.operation_cards.get(row.id)
        label = f"{row.code} [{row.id}]"
        try:
            before = normalize_record_edit(r4.card_record(card)).as_json()
            after, notes = regroup_record(before, codes)
            after = normalize_record_edit(after).as_json()
        except ValueError as error:
            result["error"].append(f"{label}: {error}")
            plan.append({"code": row.code, "template": row.id, "outcome": "error", "error": str(error)})
            continue
        totals["check"] += len(notes.check)
        if after == before:
            if notes.check:
                result["check"].append(f"{label}: " + "; ".join(notes.check))
                plan.append({"code": row.code, "template": row.id, "outcome": "check",
                             "before_hash": r4.record_hash(before), "check": notes.check})
            else:
                result["unchanged"].append(label)
            continue
        seed = row.saved_by == ERP_TEMPLATE_AUTHOR and not (row.edited and row.edited_at)
        outcome = "seed" if seed else "changed"
        entry = {"code": row.code, "template": row.id, "outcome": outcome,
                 "before_hash": r4.record_hash(before), "after_hash": r4.record_hash(after),
                 "edited_by": row.edited_by, "edited_at": r4._iso(row.edited_at),
                 "saved_by": row.saved_by, "saved_at": r4._iso(row.saved_at),
                 "counts": notes.counts(), "moves": notes.moves, "check": notes.check,
                 "changes": r4._changes(before, after)}
        plan.append(entry)
        if seed:
            result["seed"].append(f"{label}: лист поставки ERP без правки записи — правится сидом "
                                  "techcard-library-erp.json, не скриптом")
            continue
        totals["templates"] += 1
        totals["moved"] += len(notes.moves)
        result["changed"].append(f"{label}: " + "; ".join(notes.moves)
                                 + (f"; проверить {len(notes.check)}" if notes.check else ""))
        writes.append((row, after, entry))
    plan = {"templates": plan, "totals": totals}
    digest = r4.plan_hash(plan)
    if expect is not None and expect != digest:
        raise ValueError("Шаблоны изменились после пробного прогона (хеш плана другой) — запустите пробный прогон заново")
    rollback = []
    for row, after, entry in writes:
        rollback.append({"code": row.code, "template": row.id, "after_hash": entry["after_hash"], "columns": r4._columns(row)})
        uow.operation_cards.edit(row.code, normalize_record_edit(after), changed_at=now, changed_by=who.name)
        uow.session.flush()
        if r4.card_hash(uow.operation_cards.get(row.id)) != entry["after_hash"]:
            raise ValueError(f"{row.code}: после записи содержимое не равно плану")
        r4._event(uow, who, now, EVENT, {"code": row.code, "before": entry["before_hash"], "after": entry["after_hash"],
                                         "moved": "; ".join(entry["moves"]), "reason": REASON})
    uow.session.flush()
    return result, plan, {"plan_hash": digest, "templates": rollback}


def rollback_sto_class(data, uow, *, who, now):
    """Restore the template columns only while every template is still exactly what this script wrote."""
    restored = []
    for item in data.get("templates", []):
        row = uow.session.get(OperationCardTemplateRow, item["template"], with_for_update=True)
        if row is None or r4.card_hash(uow.operation_cards.get(row.id)) != item["after_hash"]:
            raise ValueError(f"{item['code']} [{item['template']}] изменился после записи — откат не выполнен")
        for key, value in item["columns"].items():
            setattr(row, key, deepcopy(value))
        row.edited_at = datetime.fromisoformat(item["columns"]["edited_at"]) if item["columns"]["edited_at"] else None
        r4._event(uow, who, now, f"{EVENT}_rolled_back", {"code": item["code"], "reason": REASON})
        restored.append(item["code"])
    uow.session.flush()
    return restored


def main(argv=None):
    from app.database import build_engine
    from app.shared.clock import moscow_now

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="записать (без флага — пробный прогон, всё откатывается)")
    parser.add_argument("--plan-out", type=Path, help="записать план пробного прогона (хеши, перекладки, «проверить»)")
    parser.add_argument("--expect", help="хеш плана пробного прогона: применить ровно его")
    parser.add_argument("--rollback-out", type=Path, help="куда записать прежние колонки шаблонов до записи")
    parser.add_argument("--rollback", type=Path, help="файл отката, записанный --rollback-out")
    args = parser.parse_args(argv)
    if args.apply and not args.rollback and not (args.expect and args.rollback_out):
        parser.error("--apply требует --expect (хеш плана пробного прогона) и --rollback-out")
    if args.rollback_out and args.rollback_out.exists():
        parser.error(f"{args.rollback_out} уже есть — не перезаписываю")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sessions = sessionmaker(bind=build_engine(os.environ["ERP_DATABASE_URL"]), expire_on_commit=False, class_=Session)
    now = moscow_now()
    with NewOperationUnitOfWork(SqlAlchemyTechcardsUnitOfWork(sessions)) as uow:
        uow.serialise()
        if args.rollback:
            restored = rollback_sto_class(json.loads(args.rollback.read_text(encoding="utf-8")), uow,
                                          who=actor(ROLLBACK_AUTHOR), now=now)
            print(f"Откат: {len(restored)} шаблонов — {', '.join(restored)}")
        else:
            result, plan, rollback = apply_sto_class(uow, who=actor(), now=now, expect=args.expect, lock=args.apply)
            r4._print("Шаблоны операций — классы дефектов СТО ФРАК-001 ред. 4:", result, plan["totals"])
            print(f"Хеш плана: {rollback['plan_hash']}")
            if args.plan_out:
                args.plan_out.write_text(json.dumps({**plan, "plan_hash": rollback["plan_hash"]}, ensure_ascii=False,
                                                    indent=1), encoding="utf-8", newline="\n")
            if args.apply:
                with args.rollback_out.open("x", encoding="utf-8", newline="\n") as handle:  # never overwrite
                    handle.write(json.dumps(rollback, ensure_ascii=False, indent=1))
        if args.apply:
            uow.commit()
            print("COMMITTED — шаблоны записаны; обновление ЭТК поставлено в очередь шаблонов")
        else:
            print("dry run — rolled back (включая шаблоны, журнал и очередь ЭТК)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
