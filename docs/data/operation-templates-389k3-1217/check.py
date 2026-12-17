"""Счётчики до и после записи карт 17.12.2026 (репетиция на копии прод-БД и боевой запуск). Только чтение.

    ERP_DATABASE_URL=... python check.py

До записи: новых кодов в библиотеке 0 и в БД.ОП 0; строки аналогов — с нормами из payload (иначе скрипт откажет).
После записи: кодов +5, у каждого строка БД.ОП; шаблонов всего +5, строк БД.ОП +5; прежние карты и строки те же (хеш
всех прежних карт и строк печатается — сверить с прогоном до записи); ЭТК с новыми кодами — 0.
Каждая записанная карта сверяется с payload.json рядом (шаги, оснастка, дефекты — «= payload: да»); у INS_LACE шагов про ТУТ
— 0: трубку поверх бандажа добавляет сборщик ЭТК по полю `cover` операции (17.12, G1). Карта, записанная прежним payload
(репетиция до 17.12 вечера), даёт «= payload: нет» — её откатывают файлом отката и пишут заново (README, «Порядок»).
"""
import hashlib
import json
import os
from pathlib import Path

from sqlalchemy import create_engine, text

NEW = ("INS_LACE", "POT_COMPOUND", "SDR_2RM", "INS_housing_2RM", "INS_SEAL_TUBE")
ANALOG = ("INS_стяжки", "SEAL", "SDR_GX16", "INS_housing_SA", "INS_гофра_неразрез")
AUTHOR = "Карты 389К.3 — 17.12.2026"
NORMS = ("tOp", "tPrep", "Время Чел, сек/оп; сек/м", "Время ручных работ")
PAYLOAD = {item["code"]: item["record"] for item in json.loads((Path(__file__).with_name("payload.json")).read_text(encoding="utf-8"))}
CARD_KEYS = ("name", "steps", "tooling", "defects", "safety")


def _json(value):
    return json.loads(value) if isinstance(value, str) else (value or {})


engine = create_engine(os.environ["ERP_DATABASE_URL"])
with engine.connect() as db:
    def one(sql, **params):
        return db.execute(text(sql), params).scalar()

    templates = db.execute(text("select code, raw_rows, edited, edited_by from techcard_operation_templates")).fetchall()
    rows = [_json(value) for value in db.execute(text("select fields from tech_operation_records where tab = 'op'")).scalars()]
    by_code = {str(fields.get("opNumber") or "").strip(): fields for fields in rows}
    old_templates = sorted((code, json.dumps([_json(raw), _json(edited)], ensure_ascii=False, sort_keys=True))
                           for code, raw, edited, _ in templates if code not in NEW)
    old_rows = sorted(json.dumps(fields, ensure_ascii=False, sort_keys=True) for code, fields in by_code.items()
                      if code not in NEW)
    print("шаблонов:", len(templates), "| строк БД.ОП:", len(rows))
    print("новых кодов в библиотеке:", sum(1 for code, *_ in templates if code in NEW), "из", len(NEW),
          "| со строкой БД.ОП:", len(set(by_code) & set(NEW)), "из", len(NEW))
    for code, _raw, edited, who in templates:
        if code in NEW:
            card, want = _json(edited), PAYLOAD[code]
            steps = lambda value: [{key: step.get(key) for key in ("kind", "text", "tolerance")} for step in value or []]
            same = all(card.get(key) == want.get(key) for key in CARD_KEYS if key != "steps") \
                and steps(card.get("steps")) == steps(want.get("steps"))  # номер шага карта ставит сама
            tut = sum(1 for step in card.get("steps") or [] if "ТУТ" in str(step.get("text") or "")) if code == "INS_LACE" else None
            print("  карта:", code, "| правил:", who, "| = payload:", "да" if same else "нет",
                  "" if tut is None else f"| шагов про ТУТ: {tut}")
    for code in (*NEW, *ANALOG):
        fields = by_code.get(code)
        print("  строка БД.ОП:", code, "—", "нет" if fields is None else " | ".join(f"{key} {fields.get(key)}" for key in NORMS))
    print("хеш прежних карт:", hashlib.sha256("\n".join(f"{c} {v}" for c, v in old_templates).encode()).hexdigest()[:16],
          "| хеш прежних строк БД.ОП:", hashlib.sha256("\n".join(old_rows).encode()).hexdigest()[:16])
    print("ЭТК с новыми кодами в документе:", sum(one(
        "select count(*) from techcard_projects where coalesce(cast(document as text), '') like :needle",
        needle=f'%"{code}"%') for code in NEW))
    print("события записи:", one("select count(*) from audit_events where actor_name = :author", author=AUTHOR))
    print("ожидают пересчёта ЭТК:", one("select count(*) from techcard_refresh_requests where processed_at is null"))
