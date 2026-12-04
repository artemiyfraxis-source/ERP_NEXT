"""Partner project bridge T3: configuration, the HTTP client, one poll, the CLI and the worker job group."""

from __future__ import annotations

from datetime import datetime
import json

import httpx
import pytest

from app import outbox_worker
from app.workflows import partner_projects as pp

NOW = datetime(2026, 12, 4, 12, 0)
URL = "https://partner.example/api/integration/production/projects"
KEY = "secret-key-123"
FEED = {"generated_at": "2026-12-04T09:00:00Z", "projects": [
    {"project": "708К.1", "customer": "Заказчик", "stage": "Производство", "invoiced_at": "2026-11-20", "paid_at": None,
     "version": "abc", "assemblies": [{"index": "КБ1", "name": "Сборка", "run": 10, "components": []}]},
    {"project": "716К.1", "customer": "Заказчик", "stage": "Производство", "invoiced_at": "2026-11-21",
     "paid_at": "2026-11-25T10:00:00", "version": "def", "assemblies": []},
]}
ENV = {pp.URL_ENV: URL, pp.KEY_ENV: KEY, pp.MODE_ENV: "report"}


def _client(status=200, body=FEED, seen=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        content = body if isinstance(body, bytes) else json.dumps(body).encode()
        return httpx.Response(status, content=content)

    return httpx.Client(transport=httpx.MockTransport(handler))


# ── configuration ──


def test_no_url_means_off_whatever_the_mode_says():
    assert pp.load_config({}).mode is pp.Mode.OFF
    assert pp.load_config({pp.MODE_ENV: "full", pp.KEY_ENV: KEY}).mode is pp.Mode.OFF


def test_a_full_config_is_read_and_the_key_is_not_in_its_repr():
    config = pp.load_config({**ENV, pp.MODE_ENV: " Link "})
    assert (config.url, config.key, config.mode) == (URL, KEY, pp.Mode.LINK)
    assert KEY not in repr(config)


@pytest.mark.parametrize("env, text", [
    ({**ENV, pp.MODE_ENV: "ful"}, "допустимо off, report, link, full"),
    ({**ENV, pp.KEY_ENV: ""}, "PARTNER_PROJECTS_KEY не задан"),
    ({**ENV, pp.URL_ENV: "http://partner.example/feed"}, "нужен адрес https://"),
])
def test_a_typo_or_a_missing_key_is_an_error_not_a_silent_off(env, text):
    with pytest.raises(pp.PartnerConfigError, match=text):
        pp.load_config(env)


def test_mode_off_with_a_url_and_no_key_is_allowed():
    assert pp.load_config({pp.URL_ENV: URL, pp.MODE_ENV: "off"}).enabled is False


# ── the HTTP client ──


def test_fetch_sends_the_bearer_key_and_returns_the_feed():
    seen = []
    feed = pp.fetch_feed(pp.load_config(ENV), client=_client(seen=seen))
    assert len(feed["projects"]) == 2
    assert seen[0].headers["Authorization"] == f"Bearer {KEY}" and str(seen[0].url) == URL


@pytest.mark.parametrize("status, error, text", [
    (401, pp.FeedUnauthorized, "ключ не принят"),
    (503, pp.FeedDisabled, "выключена"),
    (500, pp.FeedError, "ответ 500"),
])
def test_fetch_maps_the_partner_statuses(status, error, text):
    with pytest.raises(error, match=text) as caught:
        pp.fetch_feed(pp.load_config(ENV), client=_client(status=status, body={"detail": "x"}))
    assert KEY not in str(caught.value)


@pytest.mark.parametrize("body, text", [(b"<html>", "не JSON"), ({"items": []}, "нет списка projects"), ([], "нет списка")])
def test_a_body_that_is_not_the_feed_is_refused(body, text):
    with pytest.raises(pp.FeedError, match=text):
        pp.fetch_feed(pp.load_config(ENV), client=_client(body=body))


def test_a_transport_error_never_carries_the_key():
    def handler(request):
        raise httpx.ConnectError("connection refused", request=request)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(pp.FeedError, match="недоступна: ConnectError") as caught:
        pp.fetch_feed(pp.load_config(ENV), client=client)
    assert KEY not in str(caught.value)


def test_an_oversized_answer_is_refused(monkeypatch):
    monkeypatch.setattr(pp, "MAX_FEED_BYTES", 10)
    with pytest.raises(pp.FeedError, match="больше"):
        pp.fetch_feed(pp.load_config(ENV), client=_client())


# ── one poll ──


def test_off_makes_no_request():
    seen = []
    result = pp.poll(NOW, None, config=pp.load_config({}), client=_client(seen=seen))
    assert result.mode is pp.Mode.OFF and seen == []


def test_a_switched_off_feed_is_a_warning_not_an_error():
    result = pp.poll(NOW, None, config=pp.load_config(ENV), client=_client(status=503))
    assert result.warning == "лента партнёра выключена (503)" and result.projects == 0


def test_a_bad_key_raises():
    with pytest.raises(pp.FeedUnauthorized):
        pp.poll(NOW, None, config=pp.load_config(ENV), client=_client(status=401))


def test_the_poll_hands_the_feed_and_the_mode_to_the_reconcile_seam_and_dry_run_forces_report():
    calls = []

    def reconcile(feed, mode, now, sessions, dry_run):
        calls.append((len(feed["projects"]), mode, dry_run))
        return ("ok",)

    config = pp.load_config({**ENV, pp.MODE_ENV: "full"})
    assert pp.poll(NOW, None, config=config, client=_client(), reconcile=reconcile).report == ("ok",)
    pp.poll(NOW, None, config=config, client=_client(), reconcile=reconcile, dry_run=True)
    pp.poll(NOW, None, config=pp.load_config(ENV), client=_client(), reconcile=reconcile)
    assert calls == [(2, pp.Mode.FULL, False), (2, pp.Mode.REPORT, True), (2, pp.Mode.REPORT, True)]


# ── the CLI ──


def test_the_cli_reads_a_saved_feed_without_a_request_or_a_database(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "feed.json"
    path.write_text(json.dumps(FEED, ensure_ascii=False), encoding="utf-8")
    assert pp.main(["--dry-run", "--from-file", str(path)]) == 0
    assert "проектов в ленте: 2" in capsys.readouterr().out


def test_the_cli_without_a_file_and_with_the_bridge_off_says_what_to_set(monkeypatch, capsys):
    for name in (pp.URL_ENV, pp.KEY_ENV, pp.MODE_ENV):
        monkeypatch.delenv(name, raising=False)
    assert pp.main(["--dry-run"]) == 2
    assert "PARTNER_PROJECTS_URL" in capsys.readouterr().err


def test_the_cli_refuses_to_run_without_dry_run():
    with pytest.raises(SystemExit):
        pp.main([])


# ── the worker job group ──


@pytest.fixture()
def sessions():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session, sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.shared.persistence import create_schema

    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    engine.dispose()


def _beat(sessions):
    from app.modules.operations.infrastructure import WorkerHeartbeatRow

    with sessions() as session:
        return session.get(WorkerHeartbeatRow, "partner_projects")


def _health(beat):
    from app.modules.operations.background import Heartbeat, assess
    from app.shared.clock import as_utc

    now = as_utc(beat.started_at)
    beats = {"partner_projects": Heartbeat(
        "partner_projects", started_at=as_utc(beat.started_at),
        success_at=as_utc(beat.success_at) if beat.success_at else None,
        failure_at=as_utc(beat.failure_at) if beat.failure_at else None,
        error=beat.error, failures=beat.failures)}
    return next(g for g in assess(beats, [], now).groups if g.key == "partner_projects").status


def _tick_with(monkeypatch, client):
    monkeypatch.setattr(outbox_worker, "partner_projects_tick",
                        lambda now, sessions: pp.poll(now, sessions, config=pp.load_config(ENV), client=client))


def test_the_job_stamps_a_success_when_the_feed_is_read(sessions, monkeypatch):
    _tick_with(monkeypatch, _client())
    assert outbox_worker.run_partner_projects_job(sessions) == 2
    beat = _beat(sessions)
    assert beat.failures == 0 and beat.success_at is not None and _health(beat) == "ok"


def test_the_job_stamps_a_switched_off_feed_as_a_warning(sessions, monkeypatch):
    _tick_with(monkeypatch, _client(status=503))
    assert outbox_worker.run_partner_projects_job(sessions) == 0
    beat = _beat(sessions)
    assert beat.success_at is not None and beat.failures == 1 and "выключена" in beat.error
    assert _health(beat) == "warn"


def test_the_job_stamps_a_bad_key_as_a_failure_and_never_raises(sessions, monkeypatch):
    _tick_with(monkeypatch, _client(status=401))
    assert outbox_worker.run_partner_projects_job(sessions) == 0
    beat = _beat(sessions)
    assert beat.success_at is None and beat.failures == 1 and "401" in beat.error and KEY not in beat.error
    assert _health(beat) == "red"


def test_the_job_with_the_bridge_off_is_a_quiet_success(sessions, monkeypatch):
    for name in (pp.URL_ENV, pp.KEY_ENV, pp.MODE_ENV):
        monkeypatch.delenv(name, raising=False)
    assert outbox_worker.run_partner_projects_job(sessions) == 0
    assert _beat(sessions).failures == 0


def test_the_job_runs_on_its_own_thread_once_per_beat(monkeypatch):
    calls = []
    monkeypatch.setattr(outbox_worker, "run_partner_projects_job", lambda sessions: calls.append(sessions) or 0)
    monkeypatch.setattr(outbox_worker, "_last_partner_projects", float("-inf"))
    monkeypatch.setattr(outbox_worker, "_partner_projects_thread", None)
    clock = iter([1000.0, 1000.0, 1100.0, 1300.0, 1300.0])
    monkeypatch.setattr(outbox_worker.time, "monotonic", lambda: next(clock))
    assert outbox_worker.start_partner_projects_job("s") is True
    outbox_worker._partner_projects_thread.join()
    assert outbox_worker.start_partner_projects_job("s") is False  # 100 s < 300 s
    assert outbox_worker.start_partner_projects_job("s") is True
    outbox_worker._partner_projects_thread.join()
    assert calls == ["s", "s"]
