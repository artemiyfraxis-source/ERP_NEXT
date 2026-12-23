"""Время цеха (владелец 22.12.2026: Берлин): пояс из ERP_SHOP_TZ, «сегодня» и границы дня, летнее время, /api/clock и
запрет Москвы в коде сервера."""

from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
import re

from fastapi.testclient import TestClient
import pytest

from app.main import app
from app.shared import clock
from app.shared.clock import (DEFAULT_SHOP_TZ, SHOP_TZ, as_utc, shop_day, shop_midnight, shop_moment, shop_now,
                              shop_today, shop_zone)

APP = Path(__file__).resolve().parents[2] / "app"


def test_the_shop_zone_is_berlin_by_default_and_a_wrong_name_stops_the_start():
    assert DEFAULT_SHOP_TZ == "Europe/Berlin" and SHOP_TZ.key == "Europe/Berlin"
    assert shop_zone(None).key == shop_zone("").key == shop_zone("  ").key == "Europe/Berlin"
    assert shop_zone("Europe/Lisbon").key == "Europe/Lisbon"
    for wrong in ("Europe/Atlantis", "../etc/passwd", "+01:00"):
        with pytest.raises(RuntimeError, match="ERP_SHOP_TZ"):
            shop_zone(wrong)


def test_today_and_the_day_of_a_moment_are_taken_in_the_shop_zone_not_in_utc_or_the_process_zone():
    late = datetime(2026, 12, 22, 23, 30, tzinfo=UTC)               # 00:30 23-го по Берлину
    assert shop_day(late) == date(2026, 12, 23) and shop_today(late) == date(2026, 12, 23)
    assert shop_day(datetime(2026, 12, 22, 23, 30)) == date(2026, 12, 22)   # без пояса — уже время цеха
    assert shop_moment(datetime(2026, 12, 22, 23, 30)) == datetime(2026, 12, 22, 23, 30, tzinfo=SHOP_TZ)
    assert shop_now().tzinfo is SHOP_TZ and shop_today() == shop_day(shop_now())


@pytest.mark.parametrize("day,hours", [
    (date(2027, 3, 28), 23),   # переход на летнее: 02:00 → 03:00
    (date(2027, 10, 31), 25),  # переход на зимнее: 03:00 → 02:00
    (date(2027, 3, 29), 24), (date(2026, 12, 22), 24),
])
def test_a_shop_day_lasts_23_24_or_25_hours(day, hours):
    start, end = shop_midnight(day), shop_midnight(day + timedelta(days=1))
    assert (start.time(), end.time()) == (time(0), time(0))
    assert as_utc(end) - as_utc(start) == timedelta(hours=hours)
    # «+ 24 ч» в UTC промахивается мимо полуночи в эти два дня
    assert (as_utc(start) + timedelta(hours=24) == as_utc(end)) is (hours == 24)


def test_the_deprecated_names_are_the_same_objects_for_one_release():
    assert clock.MOSCOW is SHOP_TZ and clock.moscow_now is shop_now and clock.moscow_today is shop_today
    from app.modules.production import downtime
    from app.modules.techcards import generator_drafts
    assert downtime.moscow is shop_moment and generator_drafts.moscow_time is shop_moment


def test_the_clock_endpoint_gives_the_zone_now_and_today_without_a_login():
    app.dependency_overrides[shop_now] = lambda: datetime(2027, 3, 28, 1, 30, tzinfo=UTC)   # 03:30 летнего времени
    try:
        response = TestClient(app).get("/api/clock")
    finally:
        app.dependency_overrides.pop(shop_now, None)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert response.json() == {"zone": "Europe/Berlin", "now": "2027-03-28T03:30:00.000+02:00", "today": "2027-03-28"}


def test_the_deprecated_now_override_moves_the_clock_too():
    app.dependency_overrides[clock.moscow_now] = lambda: datetime(2026, 12, 31, 23, 30, tzinfo=UTC)
    try:
        body = TestClient(app).get("/api/clock").json()
    finally:
        app.dependency_overrides.pop(clock.moscow_now, None)
    assert body["today"] == "2027-01-01" and body["now"] == "2027-01-01T00:30:00.000+01:00"


# Москва в коде сервера (владелец 22.12.2026: «то что москва зашита это ошибка»): ни пояса, ни смещения +3, ни «МСК»,
# ни «по Москве» в тексте. Город в адресах и площадка ЦАР — не время, их правило не трогает.
FORBIDDEN = re.compile(
    r"Europe/Moscow|hours\s*=\s*3\b|МСК|\bMSK\b|по Москве|[Мм]осковск\w*\s+(?:врем|дат|день|дн|календар|час|сутк|полноч)"
    r"|врем\w*\s+Москвы|\bMoscow\b|\+03:00")
# Английское «Moscow» — только площадка в импорте кадров и история перехода в `done_for`.
PLACES = {("modules/identity/import_staff.py", "# ЦАР — the nine installers of the Moscow participok."),
          ("workflows/owner_alerts.py", "moves west (Moscow → Berlin, 22.12.2026, between 22:00 and 24:00 Berlin) — `==` would send that day twice. A mark")}
# Устаревшие имена живут один релиз только здесь, как ссылки на помощники времени цеха.
DEPRECATED = re.compile(r"\b(?:MOSCOW|_MOSCOW|moscow_now|moscow_today|moscow_time|_moscow\w*)\b|\bmoscow\s*(?:=|\()")
ALLOWED = {
    ("shared/clock.py", "MOSCOW = SHOP_TZ"), ("shared/clock.py", "moscow_now = shop_now"),
    ("shared/clock.py", "moscow_today = shop_today"),
    ("modules/production/downtime.py", "moscow = shop_moment"),
    ("modules/techcards/generator_drafts.py", "moscow_time = shop_moment"),
}


def test_no_moscow_time_in_the_server_code():
    found = []
    for path in sorted(APP.rglob("*.py")):
        rel = path.relative_to(APP).as_posix()
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if (FORBIDDEN.search(line) and (rel, line.strip()) not in PLACES) or (DEPRECATED.search(line) and (rel, line.strip()) not in ALLOWED):
                found.append(f"{rel}:{number}: {line.strip()}")
    assert not found, "\n".join(found)


def test_the_scripts_outside_the_app_do_not_use_the_deprecated_names():
    """Старое имя молча значит пояс цеха: сценарий переноса загрузил бы чужое время со сдвигом. Пояс источника — аргументом."""
    scripts = APP.parents[1] / "scripts"
    found = [f"{path.relative_to(scripts).as_posix()}:{number}" for path in sorted(scripts.rglob("*.py"))
             for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1) if DEPRECATED.search(line)]
    assert (scripts / "sqlite_to_postgres.py").exists() and not found, found


def test_no_business_date_from_the_process_zone():
    naive = re.compile(r"datetime\.now\(\s*\)|date\.today\(\s*\)|datetime\.today\(\s*\)|datetime\.utcnow\(")
    found = [f"{path.relative_to(APP).as_posix()}:{number}" for path in sorted(APP.rglob("*.py"))
             for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
             if naive.search(line) and not line.lstrip().startswith("#") and "process zone" not in line]
    assert not found, found
