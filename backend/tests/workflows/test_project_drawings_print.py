"""«Печать чертежей…» из карточки проекта (владелец 09.12.2026): выбранные PDF КБ уходят в очередь печати документов
склада по порядку КБ1 → КБn, делятся по пределам очереди, ключ повтора не печатает дважды, права не расширены."""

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
from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork
from app.modules.warehouse.label_jobs import LabelAgentRow
from app.modules.warehouse.scan_agents import ScanAgentRow
from app.shared.clock import moscow_now
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import create_schema
from tests.factories import Actor

NOW = datetime(2026, 12, 9, 14, 0)
PROJECT = "663К.2"
URL = f"/api/techcards/kitsets/{PROJECT}/print-drawings"
STATE = ("production_uow_factory", "techcards_uow_factory", "warehouse_uow_factory")
A3 = (1190.55, 841.89)
A4 = (595.28, 841.89)
WAREHOUSE, OTK = "pc-sklad", "pc-otk"


def _pdf(*sizes) -> bytes:
    writer = PdfWriter()
    for width, height in sizes:
        writer.add_blank_page(width, height)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def _principal(permissions):
    return lambda: Principal(actor=Actor(id=UUID("40000000-0000-0000-0000-000000000009"), name="Мастер",
                                         department="Производство"),
                             email="master@example.test", roles=frozenset({"engineer"}), permissions=permissions)


@pytest.fixture()
def stand():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    app.state.production_uow_factory = lambda: SqlAlchemyProductionUnitOfWork(sessions)
    app.state.techcards_uow_factory = lambda: SqlAlchemyTechcardsUnitOfWork(sessions)
    app.state.warehouse_uow_factory = lambda: SqlAlchemyWarehouseUnitOfWork(sessions)
    app.dependency_overrides[authenticated_principal] = _principal({"projects": "view", "scan": "edit"})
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


def test_the_window_lists_kb_in_order_with_pages_sizes_and_online_printers(stand):
    client, _sessions = stand
    _attach("КБ10", "Б.pdf", _pdf(A4))
    _attach("КБ1", "СБ.pdf", _pdf(A3, A4))
    _attach("КБ1", "Б.pdf", _pdf(A4))
    _attach("КБ2", "схема.dwg", b"AC1027 not a pdf", "application/octet-stream")
    view = client.get(URL)
    assert view.status_code == 200, view.text
    data = view.json()
    assert [item["index"] for item in data["assemblies"]] == ["КБ1", "КБ2", "КБ10"]
    kb1 = data["assemblies"][0]["files"]
    assert [(item["name"], item["pages"], item["sizes"]) for item in kb1] == [("Б.pdf", 1, "А4"), ("СБ.pdf", 2, "А3 · А4")]
    dwg = data["assemblies"][1]["files"][0]
    assert dwg["printable"] is False and "PDF" in dwg["reason"]
    assert {(item["pc"], item["printer"]) for item in data["printers"]} == {("SKLAD-PC", "Pantum -Printer"),
                                                                            ("OTK-PC", "Canon LBP")}
    assert data["default"] == {"machine_id": WAREHOUSE, "printer": "Pantum -Printer"}, "склад — ПК принтера этикеток"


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
    with sessions() as session:
        notes = list(session.scalars(select(ProductionPlanEventRow.text).where(ProductionPlanEventRow.project == PROJECT)))
    assert len(notes) == 1 and "Печать чертежей: 2 файл., 3 л." in notes[0]

    assert _print(client, [first]).status_code == 409, "тот же ключ для другой печати — отказ, не новая печать"
    assert client.get(URL).json()["default"] == {"machine_id": WAREHOUSE, "printer": "Pantum -Printer"}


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


def test_a_page_over_the_queue_limit_refuses_the_whole_print(stand, monkeypatch):
    client, sessions = stand
    one = _attach("КБ1", "СБ.pdf", _pdf(A4, A4))
    monkeypatch.setattr(document_print, "PDF_LIMIT", 10)
    answer = _print(client, [one])
    assert answer.status_code == 422 and "больше 20 МБ" in answer.json()["detail"]
    assert _jobs(sessions) == []


def test_offline_printer_foreign_file_and_rights(stand):
    client, sessions = stand
    one = _attach("КБ1", "СБ.pdf", _pdf(A4))
    assert _print(client, [one], printer="Нет такого").status_code == 422
    assert _print(client, [str(uuid4())], idempotency_key="k2").status_code == 422
    app.dependency_overrides[authenticated_principal] = _principal({"projects": "view"})
    refused = client.get(URL)
    assert refused.status_code == 403 and "Сканирование документов" in refused.json()["detail"]
    assert _print(client, [one], idempotency_key="k3").status_code == 403
    app.dependency_overrides[authenticated_principal] = _principal({"scan": "edit"})
    assert client.get(URL).status_code == 403, "без «Проектов» карточка не открывается"
    assert _jobs(sessions) == []
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(ProductionPlanEventRow)) == 0
