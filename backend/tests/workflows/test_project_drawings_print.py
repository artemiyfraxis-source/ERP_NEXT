"""«Печать чертежей…» из карточки проекта (владелец 09.12.2026): выбранные PDF КБ уходят в очередь печати документов
склада по порядку КБ1 → КБn, делятся по пределам очереди одной транзакцией, общий потолок 600 листов / 10 заданий,
ключ повтора не печатает дважды, право — «Проекты» просмотр + «Печать документов» правка."""

import io
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.production.infrastructure import ProductionPlanEventRow, SqlAlchemyProductionUnitOfWork
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.kitsets import KitAssembly, KitDocument, Kitset
from app.modules.warehouse import document_print
from app.modules.warehouse.devices import PrinterRow
from app.modules.warehouse.document_print import DocumentPrintJobRow
from app.modules.warehouse.domain import WarehouseValidationError
from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork
from app.modules.warehouse.label_jobs import LabelAgentRow
from app.modules.warehouse.scan_agents import ScanAgentRow
from app.shared.clock import moscow_now
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import create_schema
from app.workflows import project_drawings_print as flow
from tests.factories import Actor

NOW = datetime(2026, 12, 9, 14, 0)
PROJECT = "663К.2"
URL = f"/api/techcards/kitsets/{PROJECT}/print-drawings"
STATE = ("production_uow_factory", "techcards_uow_factory", "warehouse_uow_factory")
A3 = (1190.55, 841.89)
A4 = (595.28, 841.89)
WAREHOUSE, OTK = "pc-sklad", "pc-otk"
MASTER = UUID("40000000-0000-0000-0000-000000000009")
RIGHTS = {"projects": "view", "print": "edit"}


def _pdf(*sizes, owner_lock: bool = False) -> bytes:
    writer = PdfWriter()
    for width, height in sizes:
        writer.add_blank_page(width, height)
    if owner_lock:
        writer.encrypt(user_password="", owner_password="vendor", algorithm="RC4-128")
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def _as(permissions, actor_id: UUID = MASTER):
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=actor_id, name="Мастер", department="Производство"), email="master@example.test",
        roles=frozenset({"engineer"}), permissions=permissions)


@pytest.fixture()
def stand():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    app.state.production_uow_factory = lambda: SqlAlchemyProductionUnitOfWork(sessions)
    app.state.techcards_uow_factory = lambda: SqlAlchemyTechcardsUnitOfWork(sessions)
    app.state.warehouse_uow_factory = lambda: SqlAlchemyWarehouseUnitOfWork(sessions)
    _as(RIGHTS)
    app.dependency_overrides[moscow_now] = lambda: NOW
    with app.state.techcards_uow_factory() as uow:
        uow.kitsets.save(Kitset(project=PROJECT, customer="Заказчик", calc_source="", updated_at=NOW, updated_by="Тест",
                                created_at=NOW, assemblies=tuple(KitAssembly(index=index, name=f"Жгут {index}", run=Decimal(1))
                                                                 for index in ("КБ10", "КБ2", "КБ1"))))
        uow.commit()
    with sessions() as session:
        for machine, pc in ((WAREHOUSE, "SKLAD-PC"), (OTK, "OTK-PC")):
            session.add(ScanAgentRow(machine_id=machine, pc_name=pc, first_seen=NOW, last_seen=NOW, legacy=False))
        session.flush()
        session.add(PrinterRow(machine_id=WAREHOUSE, name="Pantum -Printer", driver="Pantum BM2300", port="USB001",
                               kind="document", present=True, last_seen=NOW))
        session.add(PrinterRow(machine_id=OTK, name="Canon LBP", driver="Canon LBP", port="USB002", kind="document",
                               present=True, last_seen=NOW))
        session.add(LabelAgentRow(id=1, last_seen=NOW, host="sklad-pc", printer="TSC"))
        session.commit()
    yield TestClient(app), sessions
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(moscow_now, None)
    for name in STATE:
        delattr(app.state, name)
    engine.dispose()


def _attach(index: str, name: str, content: bytes, content_type: str = "application/pdf") -> str:
    document_id = uuid4()
    with app.state.techcards_uow_factory() as uow:
        uow.kitsets.add_document(KitDocument(id=document_id, project=PROJECT, item_index=index, file_name=name,
                                             content_type=content_type, size=len(content), uploaded_at=NOW,
                                             uploaded_by="Тест"), content)
        uow.commit()
    return str(document_id)


def _print(client, ids, **fields):
    body = {"document_ids": ids, "machine_id": WAREHOUSE, "printer": "Pantum -Printer", "idempotency_key": "k1", **fields}
    return client.post(URL, json=body)


def _jobs(sessions) -> list[DocumentPrintJobRow]:
    with sessions() as session:
        return list(session.scalars(select(DocumentPrintJobRow).order_by(DocumentPrintJobRow.created_at,
                                                                         DocumentPrintJobRow.id)))


def _notes(sessions) -> list[str]:
    with sessions() as session:
        return list(session.scalars(select(ProductionPlanEventRow.text).where(ProductionPlanEventRow.project == PROJECT)))


def test_the_window_lists_kb_in_order_with_pages_sizes_and_online_printers(stand):
    client, _sessions = stand
    _attach("КБ10", "Б.pdf", _pdf(A4))
    _attach("КБ1", "СБ.pdf", _pdf(A3, A4))
    _attach("КБ1", "Б.pdf", _pdf(A4, owner_lock=True))
    _attach("КБ2", "схема.dwg", b"AC1027 not a pdf", "application/octet-stream")
    view = client.get(URL)
    assert view.status_code == 200, view.text
    data = view.json()
    assert [item["index"] for item in data["assemblies"]] == ["КБ1", "КБ2", "КБ10"]
    kb1 = data["assemblies"][0]["files"]
    assert [(item["name"], item["pages"], item["sizes"], item["printable"]) for item in kb1] == [
        ("Б.pdf", 1, "А4", True), ("СБ.pdf", 2, "А3 · А4", True)], "PDF с паролем только на правку печатается"
    dwg = data["assemblies"][1]["files"][0]
    assert dwg["printable"] is False and "PDF" in dwg["reason"]
    assert {(item["pc"], item["printer"]) for item in data["printers"]} == {("SKLAD-PC", "Pantum -Printer"),
                                                                            ("OTK-PC", "Canon LBP")}
    assert data["default"] == {"machine_id": WAREHOUSE, "printer": "Pantum -Printer"}, "склад — ПК принтера этикеток"
    assert data["limits"]["sheets"] == 600 and data["limits"]["jobs"] == 10


def test_selection_becomes_jobs_in_kb_order_fitted_to_a4_and_journaled_once(stand):
    client, sessions = stand
    late = _attach("КБ10", "СБ.pdf", _pdf(A4))
    first = _attach("КБ1", "СБ.pdf", _pdf(A3, A4))
    _attach("КБ2", "СБ.pdf", _pdf(A4))  # не выбран
    answer = _print(client, [late, first])
    assert answer.status_code == 200, answer.text
    assert (answer.json()["files"], answer.json()["sheets"], len(answer.json()["jobs"])) == (2, 3, 1)
    [job] = _jobs(sessions)
    assert (job.title, job.pages, job.copies, job.color, job.status) == (f"Чертежи {PROJECT} · КБ1–КБ10", 3, 1, False, "pending")
    with sessions() as session:
        pdf = session.scalar(select(DocumentPrintJobRow.pdf))
    sizes = [(round(float(page.mediabox.width)), round(float(page.mediabox.height))) for page in PdfReader(io.BytesIO(pdf)).pages]
    assert sizes == [(842, 595), (595, 842), (595, 842)], "А3 уменьшен на альбомный А4, порядок КБ1 → КБ10"

    again = _print(client, [late, first])
    assert again.status_code == 200 and [item["id"] for item in again.json()["jobs"]] == [str(job.id)]
    assert len(_jobs(sessions)) == 1, "повторный клик тем же ключом ничего не печатает"
    notes = _notes(sessions)
    assert len(notes) == 1 and "Печать чертежей: 2 файл., 3 л." in notes[0] and "SKLAD-PC · Pantum -Printer" in notes[0]

    assert _print(client, [first]).status_code == 409, "тот же ключ для другой печати — отказ, не новая печать"
    assert client.get(URL).json()["default"] == {"machine_id": WAREHOUSE, "printer": "Pantum -Printer"}


def test_a4_fit_keeps_a_5_mm_margin_so_the_gost_frame_is_printed():
    margin = 5 / (25.4 / 72)
    target_w, target_h, scale, x, y = flow.a4_placement(*A3)
    assert (round(target_w), round(target_h)) == (842, 595)
    assert x >= margin - 0.01 and y >= margin - 0.01
    assert x + A3[0] * scale <= target_w - margin + 0.01 and y + A3[1] * scale <= target_h - margin + 0.01
    assert min(x, y) == pytest.approx(margin, abs=0.01), "лист прижат к полям 5 мм по одной из сторон"
    assert flow.a4_placement(300, 400)[2] == 1.0, "меньший лист не увеличивается"


def test_original_paper_keeps_the_sheet_and_jobs_split_by_queue_limits_without_losing_pages(stand):
    client, sessions = stand
    big = _attach("КБ1", "СБ.pdf", _pdf(*[A3] * 70))
    more = _attach("КБ2", "СБ.pdf", _pdf(*[A4] * 50))
    answer = _print(client, [big, more], paper="original", copies=3)
    assert answer.status_code == 200, answer.text
    jobs = _jobs(sessions)
    assert [job.pages for job in jobs] == [33, 33, 33, 21] and all(job.copies == 3 for job in jobs)
    assert [job.title for job in jobs][0] == f"Чертежи {PROJECT} · КБ1 · часть 1 из 4"
    assert [job.title for job in jobs][2:] == [f"Чертежи {PROJECT} · КБ1–КБ2 · часть 3 из 4", f"Чертежи {PROJECT} · КБ2 · часть 4 из 4"]
    assert len({job.created_at for job in jobs}) == 4, "агент берёт части по порядку постановки"
    with sessions() as session:
        first = session.scalar(select(DocumentPrintJobRow.pdf).where(DocumentPrintJobRow.id == jobs[0].id))
    assert round(float(PdfReader(io.BytesIO(first)).pages[0].mediabox.width)) == 1191, "«как в файле» — А3 остаётся А3"

    claimed = document_print.claim(app.state.warehouse_uow_factory(), machine_id=WAREHOUSE, token_id=uuid4(),
                                   printers=["Pantum -Printer"], now=NOW + timedelta(seconds=1))
    assert claimed["id"] == str(jobs[0].id), "фальшивый агент получает первую часть первой"


def test_more_than_600_sheets_per_request_is_refused_before_anything_is_queued(stand):
    client, sessions = stand
    many = _attach("КБ1", "СБ.pdf", _pdf(*[A4] * 61))
    answer = _print(client, [many], copies=10)
    assert answer.status_code == 422
    assert answer.json()["detail"] == "Слишком много за один раз: 610 листов. Печатайте частями до 600 листов (например, по КБ)"
    assert _jobs(sessions) == [] and _notes(sessions) == []


def test_a_part_refused_between_parts_queues_nothing_and_the_retry_prints_and_journals_once(stand, monkeypatch):
    """Принтер пропал / часть 2 из 2 отказана: часть 1 не должна уже печататься — всё или ничего."""
    client, sessions = stand
    big = _attach("КБ1", "СБ.pdf", _pdf(*[A4] * 120))
    real = document_print.pdf_pages
    calls = []

    def second_refused(content):
        calls.append(1)
        if len(calls) == 2:
            raise WarehouseValidationError("МФУ сейчас не на связи — проверьте, что МФУ и ПК включены")
        return real(content)

    monkeypatch.setattr(document_print, "pdf_pages", second_refused)
    refused = _print(client, [big], paper="original")
    assert refused.status_code == 422 and "не на связи" in refused.json()["detail"]
    assert _jobs(sessions) == [] and _notes(sessions) == [], "часть 1 не осталась в очереди"
    monkeypatch.setattr(document_print, "pdf_pages", real)
    retried = _print(client, [big], paper="original")
    assert retried.status_code == 200 and [job["pages"] for job in retried.json()["jobs"]] == [100, 20]
    assert len(_notes(sessions)) == 1


def test_printer_gone_refuses_the_whole_print(stand):
    client, sessions = stand
    big = _attach("КБ1", "СБ.pdf", _pdf(*[A4] * 120))
    with sessions() as session:
        session.get(PrinterRow, (WAREHOUSE, "Pantum -Printer")).present = False
        session.commit()
    assert _print(client, [big]).status_code == 422
    assert _jobs(sessions) == []


def test_a_twin_click_with_the_same_key_answers_the_winners_jobs_without_a_second_journal_note(stand, monkeypatch):
    client, sessions = stand
    one = _attach("КБ1", "СБ.pdf", _pdf(A4, A4))
    first = _print(client, [one])
    assert first.status_code == 200
    real = flow._queued_before
    seen = []

    def late_twin(*args):  # the twin read «nothing queued yet» before the winner committed
        seen.append(1)
        return [] if len(seen) == 1 else real(*args)

    monkeypatch.setattr(flow, "_queued_before", late_twin)
    twin = _print(client, [one])
    assert twin.status_code == 200 and [job["id"] for job in twin.json()["jobs"]] == [job["id"] for job in first.json()["jobs"]]
    assert len(_jobs(sessions)) == 1 and len(_notes(sessions)) == 1


def test_a_page_over_the_queue_limit_refuses_the_whole_print(stand, monkeypatch):
    client, sessions = stand
    one = _attach("КБ1", "СБ.pdf", _pdf(A4, A4))
    monkeypatch.setattr(document_print, "PDF_LIMIT", 10)
    answer = _print(client, [one])
    assert answer.status_code == 422 and "больше 20 МБ" in answer.json()["detail"]
    assert _jobs(sessions) == []


def test_a_project_manager_with_print_rights_prints_polls_and_cancels_only_own_jobs(stand):
    client, sessions = stand
    one = _attach("КБ1", "СБ.pdf", _pdf(A4))
    _as({"projects": "view", "print": "edit"})  # без «Сканирования документов»
    [job] = _print(client, [one]).json()["jobs"]
    assert client.get(f"{URL}/jobs/{job['id']}").json()["status"] == "pending"
    assert client.get(f"/api/stock/devices/prints/{job['id']}").status_code == 403, "карточка МФУ ему не открыта"
    _as({"projects": "view", "print": "edit"}, actor_id=uuid4())
    assert client.get(f"{URL}/jobs/{job['id']}").status_code == 404, "чужое задание не видно"
    assert client.delete(f"{URL}/jobs/{job['id']}").status_code == 404
    _as({"projects": "view", "print": "edit"})
    assert client.delete(f"{URL}/jobs/{job['id']}").json()["status"] == "cancelled"


def test_a_job_that_vanishes_between_the_check_and_the_read_is_404_and_foreign_keys_are_not_own(stand):
    client, sessions = stand
    one = _attach("КБ1", "СБ.pdf", _pdf(A4))
    [job] = _print(client, [one]).json()["jobs"]
    from unittest.mock import patch

    with patch.object(document_print, "job", side_effect=KeyError("gone")):
        assert client.get(f"{URL}/jobs/{job['id']}").status_code == 404
    with patch.object(document_print, "cancel", side_effect=KeyError("gone")):
        assert client.delete(f"{URL}/jobs/{job['id']}").status_code == 404
    with sessions() as session:  # the title no longer decides: a job with another project's key is not this project's
        session.query(DocumentPrintJobRow).update({DocumentPrintJobRow.idempotency_key: "drawings:ДРУГОЙ|k1#1"})
        session.commit()
    assert client.get(f"{URL}/jobs/{job['id']}").status_code == 404


def test_offline_printer_foreign_file_and_rights(stand):
    client, sessions = stand
    one = _attach("КБ1", "СБ.pdf", _pdf(A4))
    assert _print(client, [one], printer="Нет такого").status_code == 422
    assert _print(client, [str(uuid4())], idempotency_key="k2").status_code == 422
    _as({"projects": "view", "scan": "edit"})
    assert client.get(URL).status_code == 403, "«Сканирование документов» печать чертежей не даёт"
    _as({"projects": "view"})
    assert client.get(URL).status_code == 403
    assert _print(client, [one], idempotency_key="k3").status_code == 403
    _as({"print": "edit"})
    assert client.get(URL).status_code == 403, "без «Проектов» карточка не открывается"
    assert _jobs(sessions) == []
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(ProductionPlanEventRow)) == 0


def test_more_pages_than_one_job_takes_names_the_page_limit_not_copies():
    with pytest.raises(WarehouseValidationError, match="В одном задании не больше 100 страниц"):
        document_print.enqueue_all(None, machine_id="m", printer="p", parts=[(_pdf(*[A4] * 101), "t", "k", "f")],
                                   source="upload", copies=1, actor=None, now=datetime(2026, 12, 9), color=False)


def test_an_excluded_kb_is_not_offered_for_printing(stand):
    client, _sessions = stand
    _attach("КБ1", "СБ.pdf", _pdf(A4))
    gone = _attach("КБ2", "СБ2.pdf", _pdf(A4))
    with app.state.techcards_uow_factory() as uow:
        card = uow.kitsets.get(PROJECT)
        uow.kitsets.save(card.excluded("КБ2", reason="Заказчик отказался", who="Технолог", now=NOW))
        uow.commit()
    data = client.get(URL).json()
    assert [item["index"] for item in data["assemblies"]] == ["КБ1", "КБ10"]
    assert _print(client, [gone]).status_code >= 400
