"""«Реестр изделий» держит заказ на 350 000 шт (владелец 08.12.2026): КБ с 350 000 архивных номеров и КБ с 50 000
изделий заданий — список, глубокая страница карточки и поиск по номеру читаются сводом SQL и индексами, без строк в
Python. Время печатается (`-s`)."""

from datetime import UTC, datetime
import time
import tracemalloc
from uuid import uuid4

from sqlalchemy import text

from app.workflows import production_registry_api as registry
from tests.production.test_archive_numbers import _archive, _engine, _factory, _good, _launch

ARCHIVE_PIECES, SERIALS = 350_000, 50_000
NOW = datetime(2026, 12, 8, 9, tzinfo=UTC)


def _serials(engine, factory) -> str:
    """Задание КБ на 50 000 изделий: одно запущено как в цехе, остальные — одним INSERT … SELECT по ряду чисел."""
    task = _launch(factory, "901К.1", "901К.1.КБ1", "volume")
    with engine.begin() as connection:
        number, designation, task_number = connection.execute(text(
            "SELECT s.factory_number, s.product_designation, t.number FROM production_serials s"
            " JOIN production_tasks t ON t.id = s.task_id WHERE s.task_id = :task AND s.position = 1"),
            {"task": task.id.hex}).one()
        prefix = number[:-1]
        connection.execute(text("DELETE FROM production_serials WHERE task_id = :task"), {"task": task.id.hex})
        connection.execute(text(
            "WITH RECURSIVE series(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM series WHERE n < :pieces) "
            "INSERT INTO production_serials (id, serial_number, task_id, position, status, item_serial,"
            " product_designation, factory_number) SELECT lower(hex(randomblob(16))), :number || '-' || n, :task, n,"
            " CASE WHEN n <= 20000 THEN 'Принято ОТК' WHEN n % 1000 = 0 THEN 'Брак' ELSE 'В работе' END,"
            " n, :designation, :prefix || n FROM series"),
            {"pieces": SERIALS, "number": task_number, "task": task.id.hex, "designation": designation, "prefix": prefix})
        connection.execute(text("UPDATE production_tasks SET quantity = :pieces WHERE id = :task"),
                           {"pieces": SERIALS, "task": task.id.hex})
        _good(connection, "901К.1", "901К.1.КБ1", 30_000, 25_000)
        # Несколько решений ОТК с проверками у изделий «в работе».
        for position in (20_001, 20_002, 30_003, 49_999):
            review = uuid4()
            connection.execute(text(
                "INSERT INTO production_qc_reviews (id, serial_id, attempt, state, version, opened_at, inspector_id,"
                " inspector_name, decided_at, reason, defect_character, defect_description, disposed_by, act_reference)"
                " SELECT :id, id, 1, 'accepted', 1, :now, :inspector, 'Контролёр', :now, '', '', '', '', ''"
                " FROM production_serials WHERE task_id = :task AND position = :position"),
                {"id": review.hex, "now": NOW.replace(tzinfo=None), "inspector": uuid4().hex, "task": task.id.hex,
                 "position": position})
            connection.execute(text(
                "INSERT INTO production_qc_review_checks (review_id, position, kind, title, criterion, source, tools,"
                " required, result, value, checked_by, checked_at) VALUES (:id, 1, 'visual', 'Осмотр', '', '', '', 1,"
                " 'ok', '', 'Контролёр', :now)"), {"id": review.hex, "now": NOW.replace(tzinfo=None)})
    return prefix


def _timed(call):
    started = time.perf_counter()
    result = call()
    return result, time.perf_counter() - started


def test_registry_lists_pages_and_finds_a_350k_order(tmp_path, monkeypatch):
    engine = _engine(f"sqlite+pysqlite:///{(tmp_path / 'registry.db').as_posix()}")
    factory = _factory(engine)
    with engine.begin() as connection:
        _archive(connection, "900К.1", "КБ1", ARCHIVE_PIECES, shipped=300_000)
    prefix = _serials(engine, factory)
    monkeypatch.setattr(registry, "_plan", lambda *_args: None)   # план ОТК из ЭТК здесь не проверяется

    def listing(**params):
        return registry.production_registry(None, factory, **params)

    def card(project, item, **params):
        return registry.production_registry_kb(None, factory, None, None, NOW, project=project, item=item, **params)

    tracemalloc.start()
    body, list_time = _timed(listing)
    _current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    page, page_time = _timed(lambda: card("900К.1", "КБ1", offset=340_000, limit=200))
    serial_page, serial_page_time = _timed(lambda: card("901К.1", "901К.1.КБ1", offset=45_000, limit=200))
    found, search_time = _timed(lambda: listing(q="frx.900k.1.кб1.0123456"))
    serial_found, serial_search_time = _timed(lambda: listing(q=f"{prefix}31234"))
    part, part_time = _timed(lambda: listing(q="кб1.12345"))   # часть номера: LIKE по номерам изделий и архива
    part_card, part_card_time = _timed(lambda: card("900К.1", "КБ1", q="кб1.12345"))
    print(f"\nregistry 350 000 archive + 50 000 serials: list {list_time:.2f} s (peak {peak / 2**20:.1f} MiB), "
          f"archive card page {page_time * 1000:.0f} ms, serial card page {serial_page_time * 1000:.0f} ms, "
          f"archive number search {search_time * 1000:.0f} ms, serial number search {serial_search_time * 1000:.0f} ms, "
          f"part of a number: list {part_time * 1000:.0f} ms, archive card {part_card_time * 1000:.0f} ms")

    archived = next(group for group in body["groups"] if group["project"] == "900К.1")
    assert archived["archive"] == ARCHIVE_PIECES and archived["numbered"] == ARCHIVE_PIECES and not archived["no_serials"]
    assert archived["counts"]["Отгружено"] == 300_000 and archived["counts"]["Сдано на ГП"] == 50_000
    made = next(group for group in body["groups"] if group["project"] == "901К.1")
    assert made["items"] == SERIALS and made["counts"]["Брак"] == 30 and made["counts"]["Отгружено"] == 25_000
    assert made["counts"]["Сдано на ГП"] == 5_000 and made["passed"] == 20_004 and made["measured"] == 4
    # Без ОТК — и отгружено, и сдано на ГП без решения ОТК: 5 000 + 5 000, минус 4 изделия с решением ОТК (склад берёт их первыми).
    assert made["no_qc"] == 9_996 and made["handed_without_qc"] == 9_996 and made["controls"] == ["visual"]
    assert body["counts"]["Отгружено"] == 325_000
    assert page["shown"] == ARCHIVE_PIECES and [row["position"] for row in page["rows"]] == list(range(340_001, 340_201))
    assert all(row["archive"] and row["status"] == "Сдано на ГП" for row in page["rows"])
    assert serial_page["shown"] == SERIALS and [row["position"] for row in serial_page["rows"]] == list(range(45_001, 45_201))
    assert [group["project"] for group in found["groups"]] == ["900К.1"]
    assert [group["project"] for group in serial_found["groups"]] == ["901К.1"]
    # «КБ1.12345»: архив — 12345 и 123450–123459, изделия задания — 12345 (их всего 50 000).
    assert {group["project"]: group["items"] for group in part["groups"]} == {"900К.1": 11, "901К.1": 1}
    assert part_card["shown"] == 11 and [row["position"] for row in part_card["rows"]][:2] == [12_345, 123_450]
    # Пороги — с запасом ×3 к замерам на загруженном ПК (поиск по номеру изделия задания: 0,3 с без нагрузки, до 1,6 с
    # на занятом раннере CI): ловят построчный обход в Python (секунды и десятки секунд), а не шум раннера. Главная
    # защита от чтения строк в Python — потолок памяти ниже, он от нагрузки не зависит.
    assert part_time < 3 and part_card_time < 3
    # Страница изделий задания на занятом раннере CI доходила до 4,0 с (21.12.2026, два прогона подряд): порог 8 с
    # по-прежнему ловит построчный обход (десятки секунд), но не падает от шума раннера.
    assert list_time < 6 and page_time < 3 and serial_page_time < 8 and search_time < 1.5 and serial_search_time < 3
    assert peak < 32 * 2**20   # строки изделий в Python не читаются
