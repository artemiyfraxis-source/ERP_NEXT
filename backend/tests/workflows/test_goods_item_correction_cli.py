"""Командная строка «Исправить позицию» — то, чем случай 22.12.2026 репетируют на копии базы и правят на сервере: проверка,
запись, отмена, запись заново; отчёт до и после, отказы словами и коды выхода."""

from __future__ import annotations

import re
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm.exc import StaleDataError

import app.main  # noqa: F401 — вся схема
from app import db_integrity
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.shipping.infrastructure import (
    FinishedGoodRow, FinishedGoodsItemCorrectionRow, FinishedGoodsItemCorrectionShipmentRow, ShipmentLineLotRow, ShipmentLineRow,
)
from app.shared.persistence import create_schema
from app.workflows import goods_item_correction_cli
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
        "Журнал действий: позиция исправлена; позиция исправлена в отправке",
        "  УПД — вложенный файл, не меняется: проверьте его",
    ):
        assert line in out, line
    assert "  строка КБ7: заказано 60 → 2; набрано 60 → 2; ГРН " in out and "  строка КБ5: заказано 2 → 60; набрано 2 → 60; ГРН " in out
    assert "короб 1:" not in out and "может быть другим" in out and "Сверка: " in out
    assert "shipping." not in out  # слова, а не коды событий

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


def test_a_repeated_command_with_named_boxes_says_it_is_already_done(case, capsys):
    """После записи в этих коробах КБ7 уже нет: повтор отвечает записанным, а не «такого короба нет»."""
    args = (*BASE, "--boxes", "5=15,6=15,7=14,8=14", "--shipment", "PL900К.2-1", "--apply", "--actor", ACTOR)
    assert _run(capsys, *args)[0] == 0
    after = case.shop.rows()
    code, out, err = _run(capsys, *args)
    assert (code, err) == (0, "") and out.startswith("Уже записано раньше — повтор ничего не изменил.")
    assert "принято 60 → 2" in out and case.shop.rows() == after and len(_corrections(case)) == 1


def test_undoing_another_correction_does_not_let_a_repeat_write_twice(case, capsys):
    """Два исправления одного акта; второе отменили. Повтор первой команды — всё ещё повтор: те же 20 шт второй раз не
    уйдут."""
    def command(target: str, quantity: str) -> tuple[str, ...]:
        return ("--project", PROJECT, "--from", "КБ7", "--to", target, "--quantity", quantity, "--receipt-date", "2026-12-15",
                "--reason", "приняли не ту", "--apply", "--actor", ACTOR)

    assert _run(capsys, *command("КБ5", "20"))[0] == 0 and _run(capsys, *command("КБ6", "10"))[0] == 0
    [first, second] = _corrections(case)
    assert _run(capsys, "--undo", str(second.id), "--reason", "не КБ6", "--apply", "--actor", ACTOR)[0] == 0
    code, out, _ = _run(capsys, *command("КБ5", "20"))
    assert code == 0 and out.startswith("Уже записано раньше") and str(first.id) in out
    assert case.shop.counters("КБ5") == (22, 22, 22) and len(_corrections(case)) == 2
    # Отменённая команда исправляет заново — новым исправлением, и её повтор снова повтор.
    assert _run(capsys, *command("КБ6", "10"))[1].startswith("Записано.")
    assert _run(capsys, *command("КБ6", "10"))[1].startswith("Уже записано раньше")
    assert case.shop.counters("КБ6") == (20, 20, 20) and len(_corrections(case)) == 3 and case.shop.broken() == {}


def test_a_later_receipt_of_the_same_day_is_not_taken_by_a_repeat(case, capsys):
    """Акт исправили целиком, потом в тот же день приняли ещё столько же КБ7. Прежняя команда просит `--grn`, а не берёт
    новую приёмку: второй раз ничего не уходит."""
    from tests.workflows.item_correction_case import DAY

    shop = case.shop
    assert _run(capsys, *BASE, "--apply", "--actor", ACTOR)[0] == 0
    shop.clock = DAY.replace(day=15, hour=20)
    shop.accept(("КБ7", 58))
    later = shop.acts("КБ7")[-1]
    assert (later.received_at.isoformat(), int(later.net)) == ("2026-12-15", 58)
    before = shop.rows()
    code, out, err = _run(capsys, *BASE, "--apply", "--actor", ACTOR)
    assert (code, out) == (2, "") and "приёмок несколько, укажите --grn" in err
    assert f"{case.wrong} от 15.12.2026 — 0 шт" in err and f"{later.grn} от 15.12.2026 — 58 шт" in err
    assert shop.rows() == before and len(_corrections(case)) == 1
    # С номером акта — тот же повтор, что и был.
    code, out, _ = _run(capsys, *BASE, "--grn", case.wrong, "--apply", "--actor", ACTOR)
    assert code == 0 and out.startswith("Уже записано раньше") and len(_corrections(case)) == 1


def test_a_second_identical_correction_is_named_a_repeat_before_it_is_written(case, capsys):
    """Проверка не обещает переноса, которого запись не сделает, и говорит, как исправить ещё столько же."""
    twenty = ("--project", PROJECT, "--from", "КБ7", "--to", "КБ5", "--quantity", "20", "--receipt-date", "2026-12-15", "--reason")
    assert _run(capsys, *twenty, "первые двадцать", "--apply", "--actor", ACTOR)[0] == 0
    before = case.shop.rows()
    hint = "Нужно исправить ещё столько же штук этого акта — та же команда с другой причиной (--reason)."
    code, out, _ = _run(capsys, *twenty, "первые двадцать", "--dry-run")
    assert code == 0 and out.startswith("Проверка: такое исправление уже записано — повтор ничего не изменит.") and out.strip().endswith(hint)
    code, out, _ = _run(capsys, *twenty, "первые двадцать", "--apply", "--actor", ACTOR)
    assert code == 0 and out.startswith("Уже записано раньше — повтор ничего не изменил.") and out.strip().endswith(hint)
    assert case.shop.rows() == before and case.shop.counters("КБ5") == (22, 22, 22)
    code, out, _ = _run(capsys, *twenty, "ещё двадцать", "--dry-run")
    assert code == 0 and out.startswith("Проверка: ничего не записано.") and "принято 22 → 42" in out
    assert _run(capsys, *twenty, "ещё двадцать", "--apply", "--actor", ACTOR)[1].startswith("Записано.")
    assert case.shop.counters("КБ5") == (42, 42, 42) and case.shop.broken() == {}


def test_the_integrity_command_names_every_finished_goods_finding(case, capsys, monkeypatch):
    """`python -m app.db_integrity goods`: 0 — сходится, 1 — расхождения словами, 2 — нет базы. Каждую проверку портим
    одной строкой мимо команд приложения."""
    def goods() -> tuple[int, str]:
        code = db_integrity.main(["goods", "--database-url", str(case.shop.engine.url)])
        return code, capsys.readouterr().out

    assert _run(capsys, *BASE, "--apply", "--actor", ACTOR)[0] == 0
    code, out = goods()
    assert code == 0 and out.startswith("Готовая продукция сходится")
    [act] = case.shop.acts("КБ2")
    [correction] = _corrections(case)
    with case.shop.sessions.begin() as session:
        session.scalar(select(FinishedGoodRow).where(FinishedGoodRow.item_index == "КБ1")).sent = Decimal(9)
        session.scalar(select(ShipmentLineLotRow).where(ShipmentLineLotRow.act_id == act.id)).quantity = Decimal(11)
        session.get(FinishedGoodsItemCorrectionRow, correction.id).quantity = Decimal(57)
        session.scalar(select(ShipmentLineRow).where(ShipmentLineRow.item_index == "КБ3")).picked = Decimal(9)
    code, out = goods()
    assert code == 1 and out.splitlines() == [
        f"{PROJECT} КБ3: «упаковано» 10 (из них до ERP 0), а в отправках набрано 9.",
        f"{PROJECT} КБ1: «отгружено» 9 (из них до ERP 0), а в уехавших отправках 10.",
        f"{PROJECT} КБ3: «отгружено» 10 (из них до ERP 0), а в уехавших отправках 9.",
        f"{PROJECT} КБ2: из акта {act.grn} отправки взяли 11, а в нём 10.",
        *sorted((f"{PROJECT} КБ5: по исправлениям позиции 57, а в журнале ГП 58.",
                 f"{PROJECT} КБ7: по исправлениям позиции -57, а в журнале ГП -58."), key=lambda line: _good_id(case, line)),
        f"{PROJECT} КБ7: исправлено 57, а по отправкам 58."]
    counts = db_integrity.take_snapshot(case.shop.engine)["counts"]
    assert {key: counts[key] for key in ("goods_packed_mismatch", "goods_sent_mismatch", "goods_acts_over_taken",
                                         "item_corrections_moves_mismatch", "item_corrections_shipments_over")} == {
        "goods_packed_mismatch": 1, "goods_sent_mismatch": 2, "goods_acts_over_taken": 1, "item_corrections_moves_mismatch": 2,
        "item_corrections_shipments_over": 1}
    with case.shop.sessions() as session:
        assert session.scalar(select(FinishedGoodsItemCorrectionShipmentRow)).quantity == 58
    monkeypatch.delenv("ERP_DATABASE_URL")
    assert db_integrity.main(["goods"]) == 2


def _good_id(case, line: str) -> str:
    return str(case.shop.get(line.split()[1].rstrip(":")).id)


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


class _Refused(Exception):
    def __init__(self, sqlstate: str):
        super().__init__(sqlstate)
        self.sqlstate = sqlstate


@pytest.mark.parametrize("failure", [
    IntegrityError("INSERT", {}, Exception("unique")), StaleDataError("0 строк вместо одной"), OperationalError("UPDATE", {}, _Refused("40P01")),
], ids=["unique", "version", "deadlock"])
def test_a_lost_race_is_a_refusal_in_words_not_a_traceback(case, capsys, monkeypatch, failure):
    def lost(*_args, **_options):
        raise failure

    monkeypatch.setattr(goods_item_correction_cli, "correct", lost)
    code, out, err = _run(capsys, *BASE, "--apply", "--actor", ACTOR)
    assert (code, out) == (1, "") and err.strip().endswith("Ничего не записано — повторите команду.") and "sqlalche" not in err


def test_another_database_failure_stays_visible(case, monkeypatch):
    def broken(*_args, **_options):
        raise OperationalError("SELECT", {}, _Refused("57P01"))

    monkeypatch.setattr(goods_item_correction_cli, "correct", broken)
    with pytest.raises(OperationalError):
        main([*BASE, "--dry-run"])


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
