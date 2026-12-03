"""Operation templates after СТО ФРАК-001-2026 ред. 4 and the new СТО ФРАК-003-2026 (coax), one guarded transaction.

    # 1. dry run (default): every template, its content hash and what would change; nothing is written
    ERP_DATABASE_URL=... PYTHONPATH=backend python apply_sto_r4.py --plan-out sto-r4-plan.json
    # 2. apply exactly that plan (its hash is printed by the dry run); the rollback file is written before the commit
    ERP_DATABASE_URL=... PYTHONPATH=backend python apply_sto_r4.py --expect <plan hash> --rollback-out sto-r4-rollback.json --apply
    # rollback (dry run without --apply)
    ERP_DATABASE_URL=... PYTHONPATH=backend python apply_sto_r4.py --rollback sto-r4-rollback.json [--apply]

A TRANSFORM, not a payload: each template's current text (record edit over the sheet, as the ETK builder reads it) is
rewritten deterministically, so whatever production edited by hand since the 23.10 / 23.11 deliveries stays.

Rules (sto-codes.json — frozen ред. 3, ред. 4 and the current 001 / 003 rows):
1. «по СТО ФРАК-001-2026, ред. N, разд. X» → «по СТО ФРАК-001-2026, разд. X» everywhere (also «…, ред. N;» in the
   closing line): the printed header carries the revision live, a future revision no longer re-issues every card.
2. Defect rows «4.x.y Name» of the moved coax codes → «5.x.y Name» under their own header «по СТО ФРАК-003-2026,
   разд. 5.y «…»» after the 001 rows (same class groups). Only coax operations (COAX_OPERATIONS, the td_sto mapping)
   keep them: a wire / tube / sleeve card cited the coax rows only as a copy of its whole 001 section, so they go.
   Merged codes (4.4.2.9 → 4.4.2.8, 4.5.13 → 4.5.2) take their target once; 4.6.9 rows go.
3. A row whose name is the ред. 3 or ред. 4 name of its code gets the current name; any other name is a person's
   wording — the code changes, the text stays, and the plan lists it under «check» («ручная правка — проверить»).
4. «СТО ФРАК-001-2026, 4.8.1» in steps / tolerances → «СТО ФРАК-003-2026, 5.6.1» (merged / moved codes alike).

Guards: --apply needs --expect, the hash of the dry-run plan; the plan is recomputed under row locks and anything
different (a template edited, re-signed or added since) refuses the whole run before a write. ERP seed sheets without a
record edit are not overwritten (outcome «seed»: fix backend/data/techcard-library-erp.json instead). Every write is a
record edit signed AUTHOR; the rollback file keeps the template columns that edit touches and restores them only while
each template is still exactly what this script wrote.

Not passive: a template write queues the standard ETK refresh (app.workflows.etk_refresh); issued ETKs get revisions
only through that job and ETK_AUTO_REVISION, launched tasks stay pinned to their revision.
"""

from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.modules.techcards.application import ERP_TEMPLATE_AUTHOR
from app.modules.techcards.infrastructure import OperationCardTemplateRow, SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.operation_cards import normalize_record_edit
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.workflows import etk_refresh  # noqa: F401 - the template write queues the ETK refresh in this transaction
from app.workflows.new_operation import LIBRARY_AGGREGATE, NewOperationUnitOfWork

AUTHOR = "СТО ФРАК-001 ред. 4 и СТО ФРАК-003 — 03.12.2026"
ROLLBACK_AUTHOR = "Откат СТО ФРАК-001 ред. 4 и СТО ФРАК-003 — 03.12.2026"
REASON = ("СТО ФРАК-001-2026 ред. 4: коаксиальные строки перенесены в СТО ФРАК-003-2026, строки 4.4.2.9, 4.5.13 слиты, "
          "4.6.9 исключена; ссылка на редакцию из текста шаблона убрана")
FOLDER = Path(__file__).resolve().parent
CODES = FOLDER / "sto-codes.json"
STO1, STO3 = "СТО ФРАК-001-2026", "СТО ФРАК-003-2026"
OUTCOMES = ("changed", "unchanged", "seed", "error")
# The columns OperationCardRepository.edit writes; a rollback restores exactly these.
COLUMNS = ("name", "document", "edited", "edited_at", "edited_by")

# Coax operations → their СТО ФРАК-003-2026 section (td_sto mapping of the same release; CUT / STRIP / INS_SLEEVE also
# keep their 001 section). Only these cards keep the moved coax rows.
COAX_OPERATIONS = (
    (re.compile(r"^INS_housing_COAX"), "5.6"), (re.compile(r"^PRS_CAP_COAX$"), "5.6"),
    (re.compile(r"^SDR_COAX"), "5.5"), (re.compile(r"^PRS_MHF"), "5.4"), (re.compile(r"^PRS_SLEEVE_coax$"), "5.3"),
    (re.compile(r"^CUT_COAX"), "5.1"), (re.compile(r"^STRIP_COAX"), "5.2"), (re.compile(r"^INS_SLEEVE_coax$"), "5.7"),
    (re.compile(r"^(PRS_(FAKRA|HFM)_|PRS_PIN_coax$)", re.I), "5.3"), (re.compile(r"^STRIP_(FAKRA|HFM)", re.I), "5.2"),
    (re.compile(r"^SDR_(FAKRA|HFM)", re.I), "5.5"), (re.compile(r"^INS_(FAKRA|HFM)_", re.I), "5.6"),
)

CODE = r"\d+\.\d+\.\d+(?:\.\d+)?"
HEADER = re.compile(r"^ТИПОВЫЕ ДЕФЕКТЫ — по (СТО ФРАК-00[13]-2026)(?:, ред\. \d+)?, (разд\. .+):$")
SECTION = re.compile(r"разд\. (\d+(?:\.\d+)*) «([^»]*)»")
GROUP = re.compile(r"^\d+\. (.+:)$")
ITEMS = re.compile(rf"^{CODE} \S")
ITEM = re.compile(rf"^({CODE}) (.+)$")
TRAILER = re.compile(r"^(Критерии, метод контроля и действие — по )СТО ФРАК-00[13]-2026(?:, ред\. \d+)?"
                     r"(?: и СТО ФРАК-003-2026)?(;.*)$")
REVISION = re.compile(r"(СТО ФРАК-00[13]-2026), ред\. \d+")
REFERENCE = re.compile(rf"СТО ФРАК-001-2026, ({CODE}(?:, {CODE})*)(?![\d.]*\d)")
SECTION_REFERENCE = re.compile(r"СТО ФРАК-001-2026,? (?:разд\.|раздел|подраздел|подразделы) (\d+(?:\.\d+)*)")
GROUP_CLASS = {"Критические": "Критический", "Значительные": "Значительный", "Малозначительные": "Малозначительный"}


def actor(name: str = AUTHOR) -> Actor:
    return Actor(id=UUID(int=0), name=name, department="Технолог")


def is_coax(code: str) -> bool:
    return any(pattern.search(code) for pattern, _ in COAX_OPERATIONS)


def coax_section(code: str) -> str | None:
    return next((section for pattern, section in COAX_OPERATIONS if pattern.search(code)), None)


class Codes:
    """The frozen СТО rows: where an old code lives now and which names are «ours» (ред. 3 / ред. 4 / current)."""

    def __init__(self, data: dict):
        self.moved: dict[str, str] = data["moved_codes"]
        self.retired: dict[str, str] = data["retired_codes"]
        self.rev3 = data["rev3_rows"]
        self.rev4: dict[str, str] = data["rev4_names"]
        self.rows = {STO1: data["sto001_rows"], STO3: data["sto003_rows"]}
        self.sections = {STO1: data["sto001_sections"], STO3: data["sto003_sections"]}
        self.rev3_sections: dict[str, str] = data["rev3_sections"]
        # 001 sections whose every ред. 3 row moved to 003 (4.4.5, 4.8): they leave the 001 header.
        self.moved_sections = {section for section in self.rev3_sections
                               if (rows := [code for code in self.rev3 if code.startswith(section + ".")])
                               and all(code in self.moved for code in rows)}

    def target(self, code: str) -> tuple[str | None, str | None]:
        """(document, code) of an old or current code; (None, None) — the row is gone (4.6.9); (None, code) — unknown."""
        if code in self.moved:
            return STO3, self.moved[code]
        if code in self.retired:
            new = self.retired[code]
            return (STO1, new) if new else (None, None)
        for doc in (STO1, STO3):
            if code in self.rows[doc]:
                return doc, code
        return None, code

    def ours(self, code: str, name: str) -> bool:
        """The name is one the СТО itself gave this code (ред. 3, ред. 4 or now) — not a person's wording."""
        doc, new = self.target(code)
        known = {(self.rev3.get(code) or {}).get("defect"), self.rev4.get(code)}
        if doc and new:
            known.add(self.rows[doc][new]["defect"])
        return name.strip() in known - {None}

    def name(self, doc: str, code: str) -> str:
        return self.rows[doc][code]["defect"]

    def section_of(self, doc: str, code: str) -> str | None:
        found = [section for section in self.sections[doc] if code.startswith(section + ".")]
        return max(found, key=len) if found else None


def load_codes(path: Path = CODES) -> Codes:
    return Codes(json.loads(path.read_text(encoding="utf-8")))


# ── text transform ──

class Notes:
    def __init__(self):
        self.remapped = self.refreshed = self.dropped = 0
        self.check: list[str] = []
        self.classes: list[str] = []

    def counts(self) -> dict:
        return {"remapped": self.remapped, "refreshed": self.refreshed, "dropped": self.dropped,
                "check": len(self.check)}


def rewrite_references(text: str, codes: Codes, notes: Notes, where: str) -> str:
    """Rules 1 and 4 in free text: no revision after the СТО designation; «СТО ФРАК-001-2026, <codes>» follow the code."""
    text = REVISION.sub(r"\1", text)

    def replace(match):
        by_doc: dict[str, list[str]] = {}
        for code in match.group(1).split(", "):
            doc, new = codes.target(code)
            if doc is None:
                notes.check.append(f"{where}: «СТО ФРАК-001-2026, {code}» — строки нет в ред. 4; ручная правка — проверить")
                return match.group(0)
            if new != code:
                notes.remapped += 1
            if new not in by_doc.setdefault(doc, []):
                by_doc[doc].append(new)
        return "; ".join(f"{doc}, {', '.join(found)}" for doc, found in by_doc.items())

    text = REFERENCE.sub(replace, text)
    for match in SECTION_REFERENCE.finditer(text):
        if match.group(1) in codes.moved_sections:
            notes.check.append(f"{where}: «{match.group(0)}» — раздел перенесён в СТО ФРАК-003-2026; ручная правка — проверить")
    return text


def _split_items(line: str) -> list[tuple[str, str]] | None:
    body = line[:-1] if line.endswith(".") else line
    items = []
    for part in re.split(rf"; (?={CODE} )", body):
        match = ITEM.match(part)
        if not match:
            return None
        items.append((match.group(1), match.group(2)))
    return items


def _parse(text: str):
    """→ (preamble, blocks, trailer, tail) or None when the text has no СТО defect header (free text only)."""
    lines = text.split("\n")
    if not any(HEADER.match(line) for line in lines):
        return None
    preamble, blocks, trailer, tail = [], [], None, []
    for line in lines:
        header = HEADER.match(line)
        if trailer is not None:
            tail.append(line)
        elif header:
            parts = re.split(r"; (?=разд\. )", header.group(2))
            sections = [SECTION.fullmatch(part) for part in parts]
            blocks.append({"doc": header.group(1), "raw": header.group(2), "groups": [],
                           "sections": [(m.group(1), m.group(2)) for m in sections] if all(sections) else None})
        elif TRAILER.match(line):
            trailer = TRAILER.match(line)
        elif not blocks:
            preamble.append(line)
        elif GROUP.match(line):
            blocks[-1]["groups"].append({"title": GROUP.match(line).group(1), "parts": []})
        else:
            if not blocks[-1]["groups"]:
                blocks[-1]["groups"].append({"title": None, "parts": []})
            items = _split_items(line) if ITEMS.match(line) else None
            blocks[-1]["groups"][-1]["parts"].append(("items", items) if items else ("text", line))
    return preamble, blocks, trailer, tail


def _group_class(title: str | None) -> str | None:
    return GROUP_CLASS.get((title or "").split(" ", 1)[0])


def rewrite_defects(text: str, operation: str, codes: Codes, notes: Notes) -> str:
    parsed = _parse(text)
    if parsed is None:
        result = rewrite_references(text, codes, notes, "дефекты")
        for code in sorted({*codes.moved, *codes.retired}, key=len, reverse=True):
            if STO1 in result and re.search(rf"(?<![\d.]){re.escape(code)}(?![\d.]*\d)", result):
                notes.check.append(f"дефекты: строка {code} в свободном тексте — перенесена / исключена в ред. 4; "
                                   "ручная правка — проверить")
        return result
    preamble, blocks, trailer, tail = parsed
    coax = is_coax(operation)
    # Codes the card names itself (not through a retired code): a merged code whose target is already there just goes.
    present = {(doc, new) for block in blocks for group in block["groups"] for kind, items in group["parts"]
               if kind == "items" for code, _ in items if code not in codes.retired
               for doc, new in [codes.target(code)] if doc}
    moved_block = next((block for block in blocks if block["doc"] == STO3), None)
    if moved_block is None:
        moved_block = {"doc": STO3, "raw": "", "sections": [], "groups": []}
    seen: set[tuple[str, str]] = set()
    # The 003 block first (a rerun finds it), so rows moved into it below are not taken again.
    for block in [moved_block] + [block for block in blocks if block is not moved_block]:
        for group in list(block["groups"]):
            parts = []
            for kind, value in group["parts"]:
                if kind == "text":
                    parts.append((kind, rewrite_references(value, codes, notes, "дефекты")))
                    continue
                kept = []
                for code, name in value:
                    doc, new = codes.target(code)
                    if doc is None and new is None or (code in codes.retired and (doc, new) in present):
                        notes.dropped += 1  # 4.6.9, or a merged code whose target the card already lists
                        continue
                    if doc is None:
                        notes.check.append(f"дефекты: {code} {name} — кода нет в СТО; ручная правка — проверить")
                        kept.append((code, name))
                        continue
                    if doc == STO3 and block["doc"] == STO1 and not coax:
                        notes.dropped += 1  # a coax row copied into a non-coax card with its whole 001 section
                        if not codes.ours(code, name):  # a person's line is never dropped silently
                            notes.check.append(f"дефекты: {code} {name} — строка перенесена в СТО ФРАК-003-2026 и убрана "
                                               "из не-коаксиальной карты; ручная правка — проверить")
                        continue
                    if (doc, new) in seen:
                        notes.dropped += 1
                        continue
                    seen.add((doc, new))
                    if codes.ours(code, name):
                        fresh = codes.name(doc, new)
                        notes.refreshed += fresh != name
                    else:
                        fresh = name
                        notes.check.append(f"дефекты: {code} → {new} «{name}» — ручная правка — проверить")
                    notes.remapped += new != code
                    expected = codes.rows[doc][new]["class"]
                    if expected in GROUP_CLASS.values() and _group_class(group["title"]) not in (None, expected):
                        notes.classes.append(f"{new}: в ред. 4 класс «{expected}», в карте группа «{group['title']}»")
                    if doc == block["doc"]:
                        kept.append((new, fresh))
                    else:  # 001 → 003: the same class group in the 003 block
                        target = next((g for g in moved_block["groups"] if g["title"] == group["title"]), None)
                        if target is None:
                            target = {"title": group["title"], "parts": []}
                            moved_block["groups"].append(target)
                        if not target["parts"] or target["parts"][-1][0] != "items":
                            target["parts"].append(("items", []))
                        target["parts"][-1][1].append((new, fresh))
                if kept:
                    parts.append(("items", kept))
            group["parts"] = parts
    out = [rewrite_references(line, codes, notes, "дефекты") for line in preamble]
    written = []
    for block in [block for block in blocks if block is not moved_block] + [moved_block]:
        groups = [group for group in block["groups"] if group["parts"]]
        items = [code for group in groups for kind, value in group["parts"] if kind == "items" for code, _ in value]
        if not groups or (block is moved_block and not items):
            continue
        written.append(block["doc"])
        out.append(f"ТИПОВЫЕ ДЕФЕКТЫ — по {block['doc']}, {_sections(block, items, codes)}:")
        number = 0
        for group in groups:
            if group["title"] is not None:
                number += 1
                out.append(f"{number}. {group['title']}")
            for kind, value in group["parts"]:
                out.append(value if kind == "text" else "; ".join(f"{code} {name}" for code, name in value) + ".")
    if trailer is not None:
        docs = " и ".join(dict.fromkeys(written)) or STO1
        out.append(f"{trailer.group(1)}{docs}{trailer.group(2)}")
    out.extend(rewrite_references(line, codes, notes, "дефекты") for line in tail)
    return "\n".join(out)


def _sections(block, items, codes: Codes) -> str:
    doc = block["doc"]
    if doc == STO3:  # derived from the rows: the 003 header is always the sections the card cites
        sections = sorted({codes.section_of(doc, code) for code in items} - {None},
                          key=lambda value: [int(part) for part in value.split(".")])
        return "; ".join(f"разд. {section} «{codes.sections[doc][section]}»" for section in sections)
    if block["sections"] is None:
        return block["raw"]
    kept = []
    for section, title in block["sections"]:
        if section in codes.moved_sections:
            continue
        if title == codes.rev3_sections.get(section) and section in codes.sections[doc]:
            title = codes.sections[doc][section]
        kept.append((section, title))
    if not kept:  # every cited section moved, yet 001 rows stay: name their own sections
        found = sorted({codes.section_of(doc, code) for code in items} - {None},
                       key=lambda value: [int(part) for part in value.split(".")])
        kept = [(section, codes.sections[doc][section]) for section in found]
    if not kept:  # only free text is left: keep the header as written (it carries no «ред. N»), so a rerun parses it
        return block["raw"]
    return "; ".join(f"разд. {section} «{title}»" for section, title in kept)


def rewrite_record(record: dict, operation: str, codes: Codes) -> tuple[dict, Notes]:
    notes = Notes()
    new = deepcopy(record)
    new["defects"] = rewrite_defects(record["defects"], operation, codes, notes)
    for key in ("name", "safety", "revision"):
        new[key] = rewrite_references(record[key], codes, notes, key)
    for step in new["steps"]:
        for field in ("text", "tolerance"):
            step[field] = rewrite_references(step[field], codes, notes, f"шаг {step['number']}")
    return new, notes


# ── hashes and the guarded write ──

def record_hash(record) -> str:
    value = normalize_record_edit(record).as_json()
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def card_record(card) -> dict:
    return {"name": card.name, "safety": card.safety, "defects": card.defects, "revision": card.revision,
            "steps": [dict(step.__dict__) for step in card.steps], "tooling": [dict(tool.__dict__) for tool in card.tooling]}


def card_hash(card) -> str:
    return record_hash(card_record(card))


def plan_hash(plan: dict) -> str:
    return hashlib.sha256(json.dumps(plan["templates"], ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _changes(before: dict, after: dict) -> list[dict]:
    found = [{"field": key, "before": before[key], "after": after[key]}
             for key in ("name", "safety", "defects", "revision") if before[key] != after[key]]
    for old, new in zip(before["steps"], after["steps"]):
        for field in ("text", "tolerance"):
            if old[field] != new[field]:
                found.append({"field": f"шаг {old['number']}: {field}", "before": old[field], "after": new[field]})
    return found


def _columns(row) -> dict:
    columns = {key: deepcopy(getattr(row, key)) for key in COLUMNS}
    columns["edited_at"] = _iso(columns["edited_at"])
    return columns


def _event(uow, who, now, event_type, details):
    uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=LIBRARY_AGGREGATE, event_type=event_type, actor=who,
                             occurred_at=now, details=details))


def apply_sto_r4(uow, *, who, now, codes: Codes | None = None, expect: str | None = None, lock: bool = False):
    """Open UoW only; never commits. → (result, plan, rollback). `expect` — the dry-run plan hash: exactly that plan or
    nothing is written. `lock` — row locks on the templates (the real write)."""
    codes = load_codes() if codes is None else codes
    result = {key: [] for key in OUTCOMES}
    totals = {"templates": 0, "remapped": 0, "refreshed": 0, "dropped": 0, "check": 0}
    plan, writes = [], []
    query = select(OperationCardTemplateRow).order_by(OperationCardTemplateRow.code, OperationCardTemplateRow.id)
    for row in uow.session.scalars(query.with_for_update() if lock else query):
        card = uow.operation_cards.get(row.id)
        label = f"{row.code} [{row.id}]"
        try:
            before = normalize_record_edit(card_record(card)).as_json()
            after, notes = rewrite_record(before, row.code, codes)
            after = normalize_record_edit(after).as_json()
        except ValueError as error:
            result["error"].append(f"{label}: {error}")
            plan.append({"code": row.code, "template": row.id, "outcome": "error", "error": str(error)})
            continue
        if after == before:
            result["unchanged"].append(label)
            continue
        seed = row.saved_by == ERP_TEMPLATE_AUTHOR and not (row.edited and row.edited_at)
        outcome = "seed" if seed else "changed"
        entry = {"code": row.code, "template": row.id, "outcome": outcome,
                 "before_hash": record_hash(before), "after_hash": record_hash(after),
                 "edited_by": row.edited_by, "edited_at": _iso(row.edited_at),
                 "saved_by": row.saved_by, "saved_at": _iso(row.saved_at),
                 "counts": notes.counts(), "check": notes.check, "classes": notes.classes,
                 "changes": _changes(before, after)}
        plan.append(entry)
        if seed:
            result["seed"].append(f"{label}: лист поставки ERP без правки записи — правится сидом "
                                  "techcard-library-erp.json, не скриптом")
            continue
        totals["templates"] += 1
        for key, value in notes.counts().items():
            totals[key] += value
        result["changed"].append(f"{label}: строк перенесено {notes.remapped}, обновлено {notes.refreshed}, "
                                 f"снято {notes.dropped}, проверить {len(notes.check)}")
        writes.append((row, after, entry))
    plan = {"templates": plan, "totals": totals}
    digest = plan_hash(plan)
    if expect is not None and expect != digest:
        raise ValueError("Шаблоны изменились после пробного прогона (хеш плана другой) — запустите пробный прогон заново")
    rollback = []
    for row, after, entry in writes:
        rollback.append({"code": row.code, "template": row.id, "after_hash": entry["after_hash"], "columns": _columns(row)})
        uow.operation_cards.edit(row.code, normalize_record_edit(after), changed_at=now, changed_by=who.name)
        uow.session.flush()
        if card_hash(uow.operation_cards.get(row.id)) != entry["after_hash"]:
            raise ValueError(f"{row.code}: после записи содержимое не равно плану")
        _event(uow, who, now, "techcards.operation_template_sto_r4", {
            "code": row.code, "before": entry["before_hash"], "after": entry["after_hash"],
            "remapped": str(entry["counts"]["remapped"]), "reason": REASON})
    uow.session.flush()
    return result, plan, {"plan_hash": digest, "templates": rollback}


def rollback_sto_r4(data, uow, *, who, now):
    """Restore the template columns only while every template is still exactly what this script wrote."""
    restored = []
    for item in data.get("templates", []):
        row = uow.session.get(OperationCardTemplateRow, item["template"], with_for_update=True)
        if row is None or card_hash(uow.operation_cards.get(row.id)) != item["after_hash"]:
            raise ValueError(f"{item['code']} [{item['template']}] изменился после записи — откат не выполнен")
        for key, value in item["columns"].items():
            setattr(row, key, deepcopy(value))
        row.edited_at = datetime.fromisoformat(item["columns"]["edited_at"]) if item["columns"]["edited_at"] else None
        _event(uow, who, now, "techcards.operation_template_sto_r4_rolled_back", {"code": item["code"], "reason": REASON})
        restored.append(item["code"])
    uow.session.flush()
    return restored


def _print(title, result, totals=None):
    print(title)
    for key, values in result.items():
        print(f"  {key}: {len(values)}")
        for value in values if key != "unchanged" else ():
            print(f"    {value}")
    if totals:
        print("  итого: " + ", ".join(f"{key} {value}" for key, value in totals.items()))


def main(argv=None):
    from app.database import build_engine
    from app.shared.clock import moscow_now

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="записать (без флага — пробный прогон, всё откатывается)")
    parser.add_argument("--plan-out", type=Path, help="записать план пробного прогона (хеши, правки, «проверить»)")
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
            restored = rollback_sto_r4(json.loads(args.rollback.read_text(encoding="utf-8")), uow,
                                       who=actor(ROLLBACK_AUTHOR), now=now)
            print(f"Откат: {len(restored)} шаблонов — {', '.join(restored)}")
        else:
            result, plan, rollback = apply_sto_r4(uow, who=actor(), now=now, expect=args.expect, lock=args.apply)
            _print("Шаблоны операций — СТО ФРАК-001 ред. 4 / СТО ФРАК-003:", result, plan["totals"])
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
