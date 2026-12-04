"""708К. КБ11–14: marks move from an unprinted marking tube to printed labels on tape under clear ТУТ covers.

Пакет ЭТК 04.12.2026, item 4b. The saved inputs of КБ11–14 carry marks with `markMaterial: "tube"` and no factory number,
so no operation prints or puts on the marks, and the two clear ТУТ 20 мм became joint shrinks. Coordinator decision
04.12 (binding): labels on tape like КБ1–40; the configured clear ТУТ counts as the requested cover (55 мм middle,
35 мм ends — `etk_builder.COAX_PROTECTIVE_TUT_LENGTHS`).

    # 1. dry run (default): cards, hashes, operation keys before/after and what the refresh makes of each; nothing written
    ERP_DATABASE_URL=... PYTHONPATH=backend python apply_kb11_labels.py --reissue --plan-out plan.json
    # 2. apply exactly that plan; revisions issued in the same transaction; rollback file written before the commit
    ERP_DATABASE_URL=... PYTHONPATH=backend python apply_kb11_labels.py --expect plan.json --rollback-out rollback.json --reissue --apply
    # rollback (dry run without --apply)
    ERP_DATABASE_URL=... PYTHONPATH=backend python apply_kb11_labels.py --rollback rollback.json --reissue [--apply]

Only `techcard_projects.inputs` (+ version, updated_at) of project 708К. items КБ11–КБ14 change, and only where the
config is exactly the broken shape: mode coax, marks with text, `markMaterial` tube, no factory number, no operation
carrying marks, clear BOM TUT, one plain cut/put-on/shrink TUT operation each. The transform is the generator's own
tape output (tcGenLogic `getActiveOpsCoax_`, T2 op shapes 04.12): «Печать этикеток» (PRINT_MARK_LABEL) before the TUT
cut, the cut/put-on/shrink become protective cover operations (same cards, times and tooling), «Наклейка этикеток»
(INS_MARK_LABEL) before the shrink; `coax.markMaterial` tape, `tutLength` → `tutLengths`; the generator form
(`gen_state.S`) mirrored so reopening the generator reproduces it. Template ids of the new operations come from the
database library by code. A card already on tape is skipped (idempotent); a target card of another shape is refused
and listed, never rewritten. Launched tasks keep their pinned revision; stock, serials and tasks are not written.

With --reissue the revisions are issued here through the refresh's evaluate/save (journal, automatic ТД issue) with
this script's reason, and every new document must carry PRINT_MARK_LABEL + INS_MARK_LABEL, no unprinted-marks warning
and no joint shrink — else the whole run rolls back. Without --reissue the refresh worker issues them after commit.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork
from app.modules.techcards import etk_derive
from app.modules.techcards.etk_builder import COAX_PROTECTIVE_TUT_LENGTHS
from app.modules.techcards.etk_derive import route_override
from app.modules.techcards.infrastructure import ProjectTechcardRow, RefreshRequestRow, SqlAlchemyTechcardsUnitOfWork
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.shared.project_number import normalize_project_number
from app.workflows import etk_refresh
from app.workflows.new_operation import NewOperationUnitOfWork
from app.workflows.techcard_build import load_refs

PROJECT = normalize_project_number("708К.")
TARGETS = ("КБ11", "КБ12", "КБ13", "КБ14")
AUTHOR = "Метки 708К. КБ11–14 — 04.12.2026"
REASON = "Метки КБ11–14 — этикетки на ленте под прозрачной ТУТ, как КБ1–40 (пакет ЭТК 04.12.2026)"
VISIBLE = {"revised", "refreshed"}
OUTCOMES = ("changed", "refused", "revised", "inputs_only", "kept")
# The generator's codes: print and install of tape labels, clear cover cut / put-on / shrink.
PRINT, INSTALL, CUT, PUT_ON, HEAT = "PRINT_MARK_LABEL", "INS_MARK_LABEL", "CUT_TUT_short", "INS_TUT", "HEAT_TYT_short"
# old opKey → (new opKey, operation type, card code)
COVERS = {"coaxCutTut": ("coaxProtectCut", "coaxCutTut", CUT), "coaxInsTut": ("coaxProtectIns", "coaxInsTut", PUT_ON),
          "coaxHeat": ("coaxHeat", "coaxHeat", HEAT)}
# new label opKey → (type, code, phase, the cover operation it goes right before)
LABELS = {"coaxPrintLabel": ("coaxCutTut", PRINT, "print", "coaxProtectCut"),
          "coaxInsLabel": ("coaxInsTut", INSTALL, "install", "coaxHeat")}
CLEAR = re.compile(r"прозр|бесцветн|clear|transparent", re.IGNORECASE)  # tcGenMarks.CLEAR_TUBE_RE
UNPRINTED = "Метки заданы во входе генератора"  # etk_builder._unprinted_marks_warning
JOINT = "на соединение с нахлёстом"  # etk_builder._short_heat without cover groups: the joint shrink


def actor() -> Actor:
    return Actor(id=UUID(int=0), name=AUTHOR, department="Технолог")


def inputs_hash(value) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def code_resolver(templates):
    """Saved ops name their card by template id (a DB source id; old fixtures — the code), else by opNum."""
    by_id = {card.source_id: card.code for card in templates}
    codes = set(by_id.values())

    def code_of(op) -> str:
        template_id = str(op.get("templateId") or "")
        if template_id in by_id:
            return by_id[template_id]
        return template_id if template_id in codes else str(op.get("opNum") or "")
    return code_of


def template_ids(templates) -> dict[str, str]:
    """Card code → its database template id (the first card of a code, as the generator's pick)."""
    ids: dict[str, str] = {}
    for card in templates:
        ids.setdefault(card.code, card.source_id)
    return ids


def _marks(coax) -> list:
    return [mark for mark in coax.get("marks") or () if isinstance(mark, Mapping) and str(mark.get("text") or "").strip()]


def _rename(keys, renames, inserts):
    """An opKey list (technologist's order, selected templates' keys) with the cover keys renamed and each new label key
    right before its cover; a list without the cover keys — unchanged."""
    out = []
    for key in keys:
        key = renames.get(key, key)
        out.extend([new for new, before in inserts.items() if before == key and new not in keys])
        out.append(key)
    return out


def to_labels(config, ids, code_of):
    """(copy, changes, why-not). Pure. `why-not` — empty when the config is converted; «уже …» means already done."""
    new = deepcopy(config)
    if not isinstance(new, dict) or new.get("mode") != "coax" or not isinstance(new.get("coax"), dict) \
            or not isinstance(new.get("ops"), list) or not all(isinstance(op, dict) for op in new["ops"]):
        return new, [], "не коакс-сборка"
    coax, ops = new["coax"], new["ops"]
    marks = _marks(coax)
    if not marks:
        return new, [], "нет меток"
    if coax.get("markMaterial") == "tape":
        return new, [], "уже этикетки на ленте"
    if coax.get("markMaterial") != "tube":
        return new, [], f"материал меток «{coax.get('markMaterial') or 'не задан'}», не трубка"
    if coax.get("serialMark") or coax.get("serial"):
        return new, [], "заводской номер — метки печатает своя схема"
    if any(op.get("marks") or op.get("markMaterial") or op.get("opKey") in LABELS for op in ops):
        return new, [], "метки уже несёт операция"
    if not coax.get("markProtect"):
        return new, [], "прозрачная ТУТ поверх меток выключена — решить в генераторе"
    tut_art, tut_name = str(coax.get("tutArt") or ""), str(coax.get("tutName") or "")
    if not CLEAR.search(f"{tut_art} {tut_name}"):
        return new, [], f"ТУТ состава «{tut_art or tut_name or '—'}» не прозрачная"
    found = {}
    for old, (_, kind, code) in COVERS.items():
        same = [op for op in ops if op.get("opKey") == old]
        if len(same) != 1 or same[0].get("type") != kind or same[0].get("side") or same[0].get("endTut") \
                or same[0].get("protective") or code_of(same[0]) != code:
            return new, [], f"своя операция «{old}» (ожидалась одна {code} без стороны) — пересобрать в генераторе"
        found[old] = same[0]
    if any(op.get("opKey") in {new_key for new_key, _, _ in COVERS.values()} - set(COVERS) for op in ops):
        return new, [], "защитные операции ТУТ уже есть"
    missing = [code for code in (PRINT, INSTALL) if code not in ids]
    if missing:
        return new, [], f"в библиотеке нет карт {', '.join(missing)}"
    before_keys = [str(op.get("opKey") or "") for op in ops]
    cables = int(coax.get("cables") or 1)
    units = sum(1 if mark.get("scope") == "assembly" else cables for mark in marks)
    cover = [{"art": tut_art, "name": tut_name or tut_art}]
    for old, op in found.items():
        op.update(opKey=COVERS[old][0], protective=True, shrinkMaterials=deepcopy(cover), units=units)
    for key, (kind, code, phase, before) in LABELS.items():
        at = next(index for index, op in enumerate(ops) if op.get("opKey") == before)
        ops.insert(at, {"type": kind, "opKey": key, "side": "", "units": units, "templateId": ids[code], "opNum": code,
                        "tPrep": "", "tOp": "", "tMachine": "", "marks": deepcopy(coax["marks"]),
                        "markMaterial": "tape", "markPhase": phase})
    coax["markMaterial"] = "tape"
    coax.pop("tutLength", None)
    coax["tutLengths"] = dict(COAX_PROTECTIVE_TUT_LENGTHS)
    renames = {old: spec[0] for old, spec in COVERS.items()}
    inserts = {key: spec[3] for key, spec in LABELS.items()}
    if isinstance(new.get("opOrder"), list) and new["opOrder"]:
        new["opOrder"] = [str(op.get("opKey") or "") for op in ops]  # etk_builder keeps opOrder = the ops' order
    state = (new.get("gen_state") or {}).get("S") if isinstance(new.get("gen_state"), dict) else None
    if isinstance(state, dict):
        if isinstance(state.get("coax"), dict):
            state["coax"]["markMaterial"] = "tape"
        if isinstance(state.get("selectedTemplates"), dict):
            picked = state["selectedTemplates"]
            state["selectedTemplates"] = {renames.get(key, key): value for key, value in picked.items()}
            state["selectedTemplates"].update({key: ids[spec[1]] for key, spec in LABELS.items()})
        if isinstance(state.get("times"), dict):
            state["times"] = {renames.get(key, key): value for key, value in state["times"].items()}
        if isinstance(state.get("manualTemplates"), list):
            state["manualTemplates"] = [renames.get(key, key) for key in state["manualTemplates"]]
        if isinstance(state.get("opOrder"), list) and state["opOrder"]:
            state["opOrder"] = _rename(state["opOrder"], renames, inserts)
    after_keys = [str(op.get("opKey") or "") for op in ops]
    changes = ["метки: маркировочная трубка (не печаталась) → этикетки на ленте под прозрачной ТУТ",
               f"ТУТ: {coax.get('tutLengths')} мм вместо {config['coax'].get('tutLength') or '—'} мм на стыках",
               f"операции: {' → '.join(before_keys)}  ⇒  {' → '.join(after_keys)}"]
    return new, changes, ""


def document_problems(document) -> list[str]:
    """What a converted card's ETK must not lack: the label print and install, no unprinted-marks warning, no joint
    shrink of the clear TUT. Pure."""
    operations = [op for op in (document or {}).get("operations") or () if isinstance(op, Mapping)]
    codes = {str(op.get("code") or "").strip().upper() for op in operations}
    problems = [f"нет операции {code}" for code in (PRINT, INSTALL) if code not in codes]
    problems += [str(item) for item in (document or {}).get("warnings") or () if UNPRINTED in str(item)]
    steps = [str(step.get("text") or "") for op in operations for step in ((op.get("card") or {}).get("steps") or ())
             if isinstance(step, Mapping)]
    if any(JOINT in text for text in steps):
        problems.append("прозрачная ТУТ усаживается на стык разъёма")
    return problems


def _manual(row) -> bool:
    overrides = row.overrides if isinstance(row.overrides, dict) else {}
    return bool(row.manual_operation_keys or overrides.get("operations") or overrides.get("route")
                or route_override(row.document))


def _rows(uow):
    # Legacy rows may lack project_key: read the small identity projection, lock only this project's cards.
    ids = [row.id for row in uow.session.execute(select(ProjectTechcardRow.id, ProjectTechcardRow.project))
           if normalize_project_number(row.project) == PROJECT]
    return list(uow.session.scalars(select(ProjectTechcardRow).where(ProjectTechcardRow.id.in_(ids))
                                    .order_by(ProjectTechcardRow.item_index).with_for_update()))


def _event(uow, who, now, row, event_type, details):
    uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=row.id, event_type=event_type, actor=who, occurred_at=now,
                             details=details))


def _enqueue(uow, now, payload):
    # One pending template request is enough: the refresh job takes every pending request as one batch.
    uow.session.flush()
    pending = uow.session.scalar(select(RefreshRequestRow.id).where(
        RefreshRequestRow.reason == etk_refresh.REASON_TEMPLATE, RefreshRequestRow.processed_at.is_(None)).limit(1))
    if pending is None:
        uow.session.add(RefreshRequestRow(id=uuid4(), reason=etk_refresh.REASON_TEMPLATE, payload=payload, created_at=now))


def _change_line(item) -> str:
    return f"{item.get('label') or '—'}: {item.get('field')}: «{item.get('old') or ''}» → «{item.get('new') or ''}»"


def _evaluate(uow, refs, now, rows, reason, *, reissue, check):
    """The refresh's evaluate on the new inputs; `reissue` saves it with `reason`. → {card id: status}. With `check`
    every card must come out revised (or a refreshed draft), without conflicts and with `document_problems` empty —
    otherwise ValueError and nothing is kept."""
    inner = getattr(uow, "inner", uow)
    uow.session.flush()
    metadata = uow.operation_cards.metadata() or {}
    ctx = etk_refresh.Context(
        refs=refs, templates=tuple(uow.operation_cards.list()), commit=str(metadata.get("source_commit") or ""),
        snapshot=dict(refs.snapshot) if refs.snapshot is not None else None, builder=etk_derive.builder_hash(),
        reason=etk_refresh.REASON_REFERENCE, now=now)
    statuses, refused = {}, []
    for row in rows:
        card = inner.techcards.get(row.id)
        updated, revision, result = etk_refresh.evaluate(card, ctx)
        statuses[row.id] = result.status
        print(f"  {row.item_index} [{row.id}]: {result.status}, изменения ЭТК:")
        for line in [_change_line(item) for item in result.changes] or ["—"]:
            print(f"    {line}")
        problems = document_problems(updated.document) if check and updated is not None else []
        if check and (result.status not in VISIBLE or result.conflicts or problems):
            refused.append(f"{row.item_index} [{row.id}]: {result.status}"
                           + "".join(f"; {item['message']}" for item in result.conflicts)
                           + "".join(f"; {item}" for item in problems))
            continue
        if reissue and updated is not None:
            if revision is not None:
                text = f"{reason} ({now.strftime('%d.%m.%Y')})"
                revision = replace(revision, reason=text, diff={**(revision.diff or {}), "reason": text})
            etk_refresh.save_result(inner, updated, revision, result, now)
    if refused:
        raise ValueError("ЭТК не перевыпускаются как ожидалось — запись отменена: " + "; ".join(refused))
    uow.session.flush()
    if reissue:
        again = [etk_refresh.evaluate(inner.techcards.get(row.id), ctx)[2] for row in rows]
        restless = [f"{item.label}: {item.status}" for item in again if item.status != "unchanged"]
        if restless:
            raise ValueError(f"Повторная проверка не пуста — запись отменена: {', '.join(restless)}")
    return statuses


def apply_labels(uow, *, who, now, refs=None, expect=None, reissue=False):
    """Open UoW only; never commits. → (report, plan, rollback). `expect` — the dry-run plan: exactly these cards,
    versions and input hashes, or nothing."""
    report = {key: [] for key in OUTCOMES}
    plan, rollback, changed = [], [], []
    templates = tuple(uow.operation_cards.list())
    ids, code_of = template_ids(templates), code_resolver(templates)
    for row in _rows(uow):
        label = f"{row.item_index} [{row.id}]"
        if row.item_index not in TARGETS:
            continue
        inputs, changes, why = to_labels(row.inputs if isinstance(row.inputs, dict) else {}, ids, code_of)
        if why:
            done = why.startswith("уже")
            (report["kept"] if done else report["refused"]).append(f"{label}: {why}")
            continue
        before, after = inputs_hash(row.inputs), inputs_hash(inputs)
        plan.append({"id": str(row.id), "item_index": row.item_index, "version": row.version, "revision": row.revision,
                     "before": before, "after": after, "changes": changes,
                     "ops_before": [str(op.get("opKey") or "") for op in row.inputs["ops"]],
                     "ops_after": [str(op.get("opKey") or "") for op in inputs["ops"]]})
        rollback.append({"id": str(row.id), "item_index": row.item_index, "after": after, "inputs": deepcopy(row.inputs)})
        row.inputs, row.version, row.updated_at = inputs, row.version + 1, now
        changed.append(row)
        report["changed"].append(f"{label} рев. {row.revision}: {'; '.join(changes)}"
                                 + ("; есть ручные правки операций — остаются ручными" if _manual(row) else ""))
        _event(uow, who, now, row, "techcards.coax_marks_to_labels", {"changes": changes, "reason": REASON})
    if expect is not None:
        expected = {item["id"]: item for item in expect.get("cards", [])}
        actual = {item["id"]: item for item in plan}
        if set(expected) != set(actual):
            raise ValueError(f"Состав карт изменился после пробного прогона: лишние {sorted(set(actual) - set(expected))}, "
                             f"нет {sorted(set(expected) - set(actual))}")
        for card_id, item in actual.items():
            if any(item[key] != expected[card_id][key] for key in ("version", "revision", "before", "after")):
                raise ValueError(f"Карта {item['item_index']} [{card_id}] изменилась после пробного прогона")
    if refs is not None and changed:
        statuses = _evaluate(uow, refs, now, changed, REASON, reissue=reissue, check=True)
        for row in changed:
            report["revised"].append(f"{row.item_index} [{row.id}]: {statuses[row.id]}, ревизия {row.revision}")
    if changed and not reissue:
        _enqueue(uow, now, {"reason": REASON, "cards": [item["item_index"] for item in plan]})
    uow.session.flush()
    return report, {"project": PROJECT, "cards": plan}, {"project": PROJECT, "cards": rollback}


def rollback_labels(data, uow, *, who, now, refs=None, reissue=False):
    """Restore saved inputs only where they are still exactly what this script wrote; otherwise nothing."""
    report = {key: [] for key in OUTCOMES}
    rows = {str(row.id): row for row in _rows(uow)}
    restored = []
    for item in data.get("cards", []):
        row = rows.get(item["id"])
        if row is None or inputs_hash(row.inputs) != item["after"] or inputs_hash(item["inputs"]) == item["after"]:
            raise ValueError(f"Карта {item.get('item_index')} [{item['id']}] изменилась после записи — откат не выполнен")
        row.inputs, row.version, row.updated_at = deepcopy(item["inputs"]), row.version + 1, now
        restored.append(row)
        report["changed"].append(f"{row.item_index} [{row.id}]: входные данные восстановлены")
        _event(uow, who, now, row, "techcards.coax_marks_to_labels_rolled_back", {"reason": f"Откат: {REASON}"})
    if refs is not None and restored:
        statuses = _evaluate(uow, refs, now, restored, f"Откат: {REASON}", reissue=reissue, check=False)
        for row in restored:
            visible = statuses[row.id] in VISIBLE
            report["revised" if visible else "inputs_only"].append(f"{row.item_index} [{row.id}]: {statuses[row.id]}")
    if restored and not reissue:
        _enqueue(uow, now, {"reason": f"Откат: {REASON}", "cards": [row.item_index for row in restored]})
    uow.session.flush()
    return report


def _print(title, report):
    print(title)
    names = {"changed": "Изменены", "refused": "Не тронуты — своя схема (разобрать)", "revised": "ЭТК",
             "inputs_only": "Только входные данные", "kept": "Без изменений"}
    for key in OUTCOMES:
        print(f"  {names[key]}: {len(report[key])}")
        for line in report[key]:
            print(f"    {line}")


def main(argv=None):
    from app.database import build_engine
    from app.shared.clock import moscow_now

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="записать (без флага — пробный прогон, всё откатывается)")
    parser.add_argument("--plan-out", type=Path, help="записать план пробного прогона (карты, версии, хеши, операции)")
    parser.add_argument("--expect", type=Path, help="план пробного прогона: применить ровно его")
    parser.add_argument("--rollback-out", type=Path, help="куда записать исходные inputs до записи")
    parser.add_argument("--rollback", type=Path, help="файл отката, записанный --rollback-out")
    parser.add_argument("--reissue", action="store_true", help="выпустить ревизии ЭТК в этой же транзакции")
    args = parser.parse_args(argv)
    if args.apply and not args.rollback and not (args.expect and args.rollback_out):
        parser.error("--apply требует --expect (план пробного прогона) и --rollback-out")
    if args.rollback_out and args.rollback_out.exists():
        parser.error(f"{args.rollback_out} уже есть — не перезаписываю")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sessions = sessionmaker(bind=build_engine(os.environ["ERP_DATABASE_URL"]), expire_on_commit=False, class_=Session)
    now = moscow_now()
    refs = load_refs(lambda: SqlAlchemyReferencesUnitOfWork(sessions))  # own connection, read before the transaction
    with NewOperationUnitOfWork(SqlAlchemyTechcardsUnitOfWork(sessions)) as uow:
        uow.serialise()
        if args.rollback:
            _print("Откат, метки 708К. КБ11–14:", rollback_labels(
                json.loads(args.rollback.read_text(encoding="utf-8")), uow, who=actor(), now=now, refs=refs,
                reissue=args.reissue))
        else:
            expect = json.loads(args.expect.read_text(encoding="utf-8")) if args.expect else None
            report, plan, rollback = apply_labels(uow, who=actor(), now=now, refs=refs, expect=expect,
                                                  reissue=args.reissue)
            _print("Метки 708К. КБ11–14 → этикетки на ленте:", report)
            if args.plan_out:
                args.plan_out.write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
            if args.apply:
                # Written before the commit: a committed change always has its way back.
                with args.rollback_out.open("x", encoding="utf-8", newline="\n") as handle:  # never overwrite
                    handle.write(json.dumps(rollback, ensure_ascii=False, indent=1))
        if args.apply:
            uow.commit()
            print("COMMITTED" + (" — ревизии ЭТК выпущены" if args.reissue else " — ревизии выпустит обновление ЭТК"))
        else:
            print("dry run — rolled back (входные данные, ревизии, журнал, ТД и очередь ЭТК не записаны)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
