"""Чем кончается пересчёт заявки (`FulfillmentRequest.resized`) у КОДА MAIN на входах `test_kit_rename_sequences.py`.

kit_rename_recount_as_main.json хранит вход каждой ячейки перебора (`needs`, `lines`) и ответ main (`recount`). Тест сверяет
с ним и вход, и ответ ветки. Обновлять — только после намеренной правки `resized`, уже попавшей в main, из `backend`:

    KIT_RENAME_RECOUNTS=входы.jsonl python -m pytest tests/workflows/test_kit_rename_sequences.py -n 0   # снять входы
    python tests/workflows/fixtures/kit_rename_recount.py входы.jsonl origin/main                          # ответы main

Ответы считает код указанного коммита в отдельном процессе (`git archive`), не рабочая папка; коммит не из origin/main —
отказ: иначе тест подтверждал бы сам себя."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile

FIXTURE = Path(__file__).with_name("kit_rename_recount_as_main.json")
REFRESH = "Ответы кода main; как обновить — tests/workflows/fixtures/kit_rename_recount.py. Руками и с ветки не менять."


def recount(cell: dict):
    """В процессе с кодом main на пути импорта."""
    from dataclasses import replace
    from datetime import date, datetime
    from decimal import Decimal
    from uuid import uuid4

    from app.modules.fulfillment import domain

    lines = []
    for article, name, need, issued, off_book, grn in cell["lines"]:
        item = domain.FulfillmentLine.create(article=article, name=name, unit="шт", requirement=Decimal(need))
        lot = domain.LotSnapshot(uuid4(), "ЦАР", grn, "", "1F4") if grn else None
        lines.append(replace(item, issued=Decimal(issued), off_book=off_book, lot=lot,
                             reserved=Decimal(need) if lot else Decimal("0")))
    kit = domain.FulfillmentRequest.create(
        number="N", source_idempotency_key="k", source_fingerprint="f", requester="Т", purpose="1К.1 · КБ1", kb_quantity=10,
        deadline=date(2026, 12, 30), created_at=datetime(2026, 12, 24),
        lines=(domain.FulfillmentLine.create(article="x", name="x", unit="шт", requirement=Decimal(1)),))
    kit = replace(kit, lines=tuple(lines), status=domain.FulfillmentStatus.UNDERFILLED)
    try:
        after = kit.resized([domain.ItemNeed(a, n, unit, Decimal(need)) for a, n, unit, need in cell["needs"]], 10)
    except domain.FulfillmentValidationError as error:
        assert "сначала снимите ГРН" in str(error), error
        return "отказ"
    return [f"{item.name} {item.requirement.normalize():f} "
            + ("выдано" if item.issued else item.lot.grn if item.lot else "ждёт") for item in after.lines]


def main(inputs: str, ref: str) -> None:
    commit = subprocess.run(["git", "rev-parse", f"{ref}^{{commit}}"], capture_output=True, text=True, check=True).stdout.strip()
    if subprocess.run(["git", "merge-base", "--is-ancestor", commit, "origin/main"]).returncode:
        sys.exit(f"{ref} — не из origin/main: ожидания снимают только с кода main")
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, encoding="utf-8", check=True)
    with tempfile.TemporaryDirectory() as folder:
        archive = Path(folder, "main.tar")
        subprocess.run(["git", "-C", top.stdout.strip(), "archive", "-o", str(archive), commit, "backend/app"], check=True)
        subprocess.run([sys.executable, "-c", "import sys, tarfile; tarfile.open(sys.argv[1]).extractall(sys.argv[2], filter='data')",
                        str(archive), folder], check=True)
        done = subprocess.run([sys.executable, "-X", "utf8", str(Path(__file__).resolve()), "--worker", str(Path(folder, "backend")),
                               str(Path(inputs).resolve())], cwd=folder, capture_output=True, text=True, encoding="utf-8")
        if done.returncode:
            sys.exit(done.stderr)
    cells = json.loads(done.stdout)
    rows = ",\n".join(f"  {json.dumps(cell, ensure_ascii=False)}: {json.dumps(cells[cell], ensure_ascii=False)}" for cell in cells)
    head = f'{{\n "_": {json.dumps(REFRESH, ensure_ascii=False)},\n "main": "{commit}",\n "cells": {{\n'
    FIXTURE.write_text(f"{head}{rows}\n }}\n}}\n", encoding="utf-8", newline="")
    print(f"ячеек {len(cells)}, код main {commit[:9]}")


def worker(backend: str, inputs: str) -> None:
    sys.path.insert(0, backend)
    import app
    assert Path(next(iter(app.__path__))).resolve().parent == Path(backend).resolve()
    rows = [json.loads(text) for text in Path(inputs).read_text(encoding="utf-8").splitlines()]
    print(json.dumps({row.pop("cell"): {**row, "recount": recount(row)} for row in rows}, ensure_ascii=False))


if __name__ == "__main__":
    worker(*sys.argv[2:]) if sys.argv[1] == "--worker" else main(*sys.argv[1:])
