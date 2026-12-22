"""Командная строка «Исправить позицию» — то, чем случай 22.12.2026 репетируют на копии базы и правят на сервере: проверка,
запись, отмена, запись заново; отчёт до и после, отказы словами и коды выхода."""

from __future__ import annotations

import re
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

import app.main  # noqa: F401 — вся схема
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.shipping.infrastructure import FinishedGoodsItemCorrectionRow
from app.shared.persistence import create_schema
from app.workflows.goods_item_correction_cli import main
from tests.workflows.item_correction_case import PROJECT, real_case

ACTOR = "head@example.test"
BASE = ("--project", PROJECT, "--from", "КБ7", "--to", "КБ5", "--quantity", "58", "--receipt-date", "2026-12-15",
        "--reason", "приняли КБ5 как КБ7")


@pytest.fixture()
def case(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{(tmp_path / 'erp.db').as_posix()}"
    engine = create_engine(url)
    create_schema(engine)
    case = real_case(engine, sessionmaker(bind=engine, expire_on_commit=False, class_=Session))
    with case.shop.sessions.begin() as session:
        for login, active in (("head", True), ("gone", False)):
            session.add(IdentityUserRow(id=uuid4(), login=login, email=f"{login}@example.test", name="Руководитель", department="ERP",
                                        role="admin", access_level="admin", active=active))
    monkeypatch.setenv("ERP_DATABASE_URL", url)
    yield case
    engine.dispose()


def _run(capsys, *args: str) -> tuple[int, str, str]:
    code = main(list(args))
    out = capsys.readouterr()
    return code, out.out, out.err


def _corrections(case) -> list[FinishedGoodsItemCorrectionRow]:
    with case.shop.sessions() as session:
        return list(session.scalars(select(FinishedGoodsItemCorrectionRow).order_by(FinishedGoodsItemCorrectionRow.created_at)))


def test_dry_run_apply_undo_apply_as_the_rehearsal_runs_it(case, capsys):
    shop = case.shop
    before = shop.rows()
    code, out, _ = _run(capsys, *BASE, "--dry-run")
    assert code == 0 and out.startswith("Проверка: ничего не записано.") and shop.rows() == before and _corrections(case) == []
    for line in (
        f"Исправление позиции · проект {PROJECT} · КБ7 → КБ5 · 58 шт · акт {case.wrong}, принят 15.12.2026",
        "  КБ7: заказано 60; принято 60 → 2; упаковано 60 → 2; отгружено 60 → 2",
        "  КБ5: заказано 60; принято 2 → 60; упаковано 2 → 60; отгружено 2 → 60",
        f"  Акт {case.wrong} (КБ7): осталось 58 → 0",
        "Отправка PL900К.2-1 · Закрыта · мест 16",
        "  короб 5: КБ9 5, КБ7 15 → КБ9 5, КБ5 15", "  короб 6: КБ7 15, КБ9 5 → КБ5 15, КБ9 5",
        "  короб 7: КБ10 4, КБ7 14 → КБ10 4, КБ5 14", "  короб 8: КБ7 14, КБ10 6 → КБ5 14, КБ10 6",
        "Разрешено упаковать: КБ7 60 → 2; КБ5 2 → 60", "Журнал готовой продукции, ходов: 6",
        "  КБ7: Отгружено → Упаковано, 58 — КБ7 → КБ5, 58 шт: приняли КБ5 как КБ7",
        "Журнал системы: shipping.item_corrected, shipping.shipment_item_corrected",
        "  УПД — вложенный файл, не меняется: проверьте его",
    ):
        assert line in out, line
    assert "  строка КБ7: заказано 60 → 2; набрано 60 → 2; ГРН " in out and "  строка КБ5: заказано 2 → 60; набрано 2 → 60; ГРН " in out
    assert "короб 1:" not in out and "может быть другим" in out and "Сверка: " in out

    code, out, _ = _run(capsys, *BASE, "--apply", "--actor", ACTOR)
    assert code == 0 and out.startswith("Записано.")
    assert (shop.counters("КБ5"), shop.counters("КБ7")) == ((60, 60, 60), (2, 2, 2)) and shop.broken() == {}
    # Та же команда второй раз ничего не переносит.
    code, out, _ = _run(capsys, *BASE, "--apply", "--actor", ACTOR)
    assert code == 0 and "повтор ничего не изменил" in out and len(_corrections(case)) == 1

    code, out, _ = _run(capsys, "--project", PROJECT, "--list")
    [row] = _corrections(case)
    assert code == 0 and str(row.id) in out and "КБ7 → КБ5 · 58" in out and row.actor == "Руководитель"
    code, out, _ = _run(capsys, "--undo", str(row.id), "--reason", "проверяем отмену", "--dry-run")
    assert code == 0 and out.startswith("Проверка: ничего не записано.") and "принято 2 → 60" in out and shop.counters("КБ5") == (60, 60, 60)
    code, out, _ = _run(capsys, "--undo", str(row.id), "--reason", "проверяем отмену", "--apply", "--actor", "HEAD")
    assert code == 0 and out.startswith("Отмена записана.") and shop.rows() == before and shop.broken() == {}

    code, out, _ = _run(capsys, *BASE, "--apply", "--actor", ACTOR)
    assert code == 0 and out.startswith("Записано.") and len(_corrections(case)) == 2
    assert (shop.counters("КБ5"), shop.counters("КБ7")) == ((60, 60, 60), (2, 2, 2)) and shop.broken() == {}
    _, out, _ = _run(capsys, "--project", PROJECT, "--list")
    assert len(out.strip().splitlines()) == 2 and "отменено" in out.splitlines()[0]


def test_named_boxes(case, capsys):
    code, out, _ = _run(capsys, *BASE, "--boxes", "5=15, 6=15,7=14,8=14", "--dry-run")
    assert code == 0 and "короб 8: КБ7 14, КБ10 6 → КБ5 14, КБ10 6" in out
    code, _, err = _run(capsys, *BASE, "--boxes", "5=15,6=15,7=14", "--dry-run")
    assert code == 1 and err.strip() == (
        "Отказ: По местам выбрано 44 шт, а исправляется 58 — количества должны совпасть. Ничего не записано.")
    assert _run(capsys, *BASE, "--boxes", "5=15,6=15,7=14,8=14", "--shipment", "PL900К.2-1", "--dry-run")[0] == 0
    for boxes, words in (("5", "короб=штук"), ("5=1,5=2", "указан дважды"), ("5=x", "Не число")):
        code, _, err = _run(capsys, *BASE, "--boxes", boxes, "--dry-run")
        assert code == 2 and words in err
    code, _, err = _run(capsys, *BASE, "--boxes", "5=58", "--shipment", "PL1", "--dry-run")
    assert code == 2 and "нет штук акта" in err


@pytest.mark.parametrize(("args", "words"), [
    ((*BASE,), "Укажите одно из двух"),
    ((*BASE, "--dry-run", "--apply"), "Укажите одно из двух"),
    ((*BASE, "--apply"), "Для записи укажите --actor"),
    ((*BASE, "--apply", "--actor", "nobody@example.test"), "сотрудник не найден"),
    ((*BASE, "--apply", "--actor", "gone"), "сотрудник не найден"),  # уволенный
    ((*BASE[:-2], "--dry-run"), "Укажите --reason"),
    (("--project", PROJECT, "--reason", "r", "--dry-run"), "Не хватает: --from, --to, --quantity, --receipt-date или --grn"),
    ((*BASE[:8], "--receipt-date", "2026-12-16", "--reason", "r", "--dry-run"), "такой приёмки нет, укажите --grn"),
    (("--project", "111К.1", *BASE[2:], "--dry-run"), "111К.1: КБ7 нет в готовой продукции"),
    (("--undo", "abc", "--reason", "r", "--dry-run"), "нужен id исправления"),
    (("--undo", "00000000-0000-0000-0000-000000000001", "--reason", "r", "--dry-run"), "такого исправления нет"),
    (("--list",), "--list нужен вместе с --project"),
])
def test_unclear_parameters_stop_before_anything(case, capsys, args, words):
    before = case.shop.rows()
    code, out, err = _run(capsys, *args)
    assert code == 2 and words in err and out == "" and case.shop.rows() == before


def test_two_receipts_of_one_day_ask_for_the_grn(case, capsys):
    shop = case.shop
    shop.register("КБ20", 50)
    shop.accept(("КБ20", 3)), shop.accept(("КБ20", 4))
    day = f"{shop.clock:%Y-%m-%d}"
    args = ("--project", PROJECT, "--from", "кб 20", "--to", "КБ5", "--reason", "r", "--dry-run", "--receipt-date", day)
    code, _, err = _run(capsys, *args, "--quantity", "4")
    assert code == 2 and "приёмок несколько" in err
    [grn] = [found for found, count in re.findall(r"(FRX\.26\.\d{6}) от \S+ — (\d+) шт", err) if count == "4"]
    assert _run(capsys, *args, "--quantity", "4", "--grn", grn)[0] == 0


def test_without_a_database_it_says_so(monkeypatch, capsys):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    assert main([*BASE, "--dry-run"]) == 2 and "ERP_DATABASE_URL" in capsys.readouterr().err
