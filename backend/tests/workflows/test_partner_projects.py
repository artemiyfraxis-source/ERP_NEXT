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


@pytest.mark.parametrize("key", ["secret\nkey", "secret key", "секрет-123"])
def test_a_key_with_a_newline_space_or_non_ascii_is_a_config_error_that_never_shows_it(key):
    with pytest.raises(pp.PartnerConfigError, match="ключ содержит недопустимые символы") as caught:
        pp.load_config({**ENV, pp.KEY_ENV: key})
    assert key not in str(caught.value)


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


def test_a_transport_error_carrying_the_key_is_reported_by_type_only():
    def handler(request):
        raise httpx.LocalProtocolError(f"Illegal header value b'Bearer {KEY}'")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(pp.FeedError) as caught:
        pp.fetch_feed(pp.load_config(ENV), client=client)
    assert KEY not in str(caught.value) and "LocalProtocolError" in str(caught.value)
    assert caught.value.__cause__ is None and caught.value.__suppress_context__


def test_a_streamed_body_past_the_cap_is_refused_while_reading(monkeypatch):
    monkeypatch.setattr(pp, "MAX_FEED_BYTES", 100)
    read = []

    def chunks():
        for _ in range(50):
            read.append(1)
            yield b"x" * 30

    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, content=chunks())))
    with pytest.raises(pp.FeedError, match="больше"):
        pp.fetch_feed(pp.load_config(ENV), client=client)
    assert len(read) < 10  # aborted, not read to the end


def test_a_read_past_the_deadline_is_refused(monkeypatch):
    clock = iter([0.0, 30.0, 61.0, 90.0])
    monkeypatch.setattr(pp.time, "monotonic", lambda: next(clock))
    client = httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, content=iter([b"{", b"}", b" "]))))
    with pytest.raises(pp.FeedError, match="дольше 60 с"):
        pp.fetch_feed(pp.load_config(ENV), client=client)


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

    def reconcile(feed, mode, now, sessions, dry_run, exclude=frozenset()):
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
    out = capsys.readouterr().out
    assert "проектов в ленте: 2" in out and "Только у партнёра (к заведению): 2" in out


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

    import app.main  # noqa: F401 — every module's tables, so the full schema is created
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
    assert beat.success_at is not None and beat.failures == 0 and "выключена" in beat.error
    assert _health(beat) == "warn"


def test_a_failure_after_a_warning_counts_one_failure(sessions, monkeypatch):
    _tick_with(monkeypatch, _client(status=503))
    outbox_worker.run_partner_projects_job(sessions)
    _tick_with(monkeypatch, _client(status=401))
    outbox_worker.run_partner_projects_job(sessions)
    beat = _beat(sessions)
    assert beat.failures == 1 and "401" in beat.error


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


# ── reconcile: the feed against our kitsets and the link rows ──

from dataclasses import replace  # noqa: E402
from decimal import Decimal  # noqa: E402

from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork  # noqa: E402
from app.modules.techcards.partner_link_infrastructure import skipped_version  # noqa: E402
from app.modules.techcards.kitsets import KitAssembly, KitComponent, Kitset  # noqa: E402

D = Decimal
LATER = datetime(2026, 12, 4, 12, 5)


def _row(art, per, type_="Провод", tolling=None):
    row = {"type": type_, "name": f"Имя {art}", "art": art, "per": per, "scrap": None, "link": "", "supplier": "",
           "in_kp": "да"}
    if tolling is not None:
        row["tolling"] = tolling
    return row


def _project(number, version, assemblies, customer="АО «Заказчик»"):
    return {"project": number, "customer": customer, "stage": "Производство", "invoiced_at": "2026-11-20",
            "paid_at": None, "version": version, "assemblies": assemblies}


def _kb(index, *rows, run=10):
    return {"index": index, "name": f"Жгут {index}", "run": run, "components": list(rows)}


def _feed(v591="v1", a_per=2, b_per=5, extra=(), f_per=1):
    return {"generated_at": "2026-12-04T09:00:00", "projects": [
        # exact match; КБ2 only ours (zeroed), КБ3 only the partner's (added); C dropped; E an unknown type; T tolling
        _project("591К.3", v591, [
            _kb("КБ1", _row("A", a_per), _row("B", b_per), _row("E", 1, type_="Загадка"), _row("T", 1, tolling=True)),
            _kb("КБ3", _row("F", f_per)),
        ]),
        _project("708К.", "w1", [_kb("КБ1", _row("X", 1))]),  # short form: ours is 708К.1
        # a repeated article, a row without «на 1 шт», a row without an article (live feed, 04.12.2026)
        _project("800К.1", "n1", [_kb("КБ1", _row("P", 2), _row("Q", 1, tolling=True), _row("P", 3),
                                      _row("MK", None, type_="Маркировка"), {**_row("", 1), "type": None})],
                 customer="АО «Новый»"),
        _project("99999К.1", "t1", [_kb("КБ1", _row("Y", 1))], customer="Тестовый контрагент"),
        # ours is ООО «Альфа»: another customer is a note, never a flag (round 4, C)
        _project("650К.1", "c1", [_kb("КБ1", _row("Y", 1))], customer="ООО «Бета»"),
        _project("000К.1", "z1", [_kb("КБ1", _row("Z", 1))]),  # a number against the rules
        _project("660К.1", "d1", [_kb("КБ1", _row("R", "много"))]),  # unreadable
        *extra,
    ]}


def _kitset(project, customer, *assemblies):
    return Kitset(project=project, customer=customer, calc_source="https://docs.google.com/spreadsheets/d/x",
                  assemblies=tuple(assemblies), updated_at=NOW, updated_by="Технолог", created_at=NOW)


def _seed(sessions):
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        uow.kitsets.save(_kitset("591К.3", "АО «Заказчик»", KitAssembly("КБ1", "Жгут КБ1", D(10), (
            KitComponent("A", "Провод", per_unit=D(2)), KitComponent("B", "Провод", per_unit=D(3)),
            KitComponent("C", "Провод", per_unit=D(1)), KitComponent("M", "Провод", per_unit=D(1), manual=True),
        )), KitAssembly("КБ2", "Жгут КБ2", D(5), (KitComponent("D", "Провод", per_unit=D(4)),))))
        uow.kitsets.save(_kitset("708К.1", "АО «Заказчик»", KitAssembly("КБ1", "Жгут КБ1", D(10), (
            KitComponent("X", "Провод", per_unit=D(1)),))))
        uow.kitsets.save(_kitset("100К.1", "АО «Свой»", KitAssembly("КБ1", "Жгут", D(1), ())))
        uow.kitsets.save(_kitset("650К.1", "ООО «Альфа»", KitAssembly("КБ1", "Жгут", D(10), (
            KitComponent("Y", "Провод", per_unit=D(1)),))))
        uow.commit()


def _reconcile(sessions, feed, mode, now=NOW, dry_run=False):
    return "\n".join(pp.reconcile(feed, mode, now, sessions, dry_run))


def _state(sessions):
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        return (
            {kitset.project: kitset for kitset in uow.kitsets.list()},
            {link.project_key: link for link in uow.partner_projects.list()},
            uow.partner_feed_state.get(),
        )


def _events(sessions, event_type=pp.CHANGED_EVENT):
    from app.shared.persistence import AuditEventRow

    with sessions() as session:
        return [row.details for row in session.query(AuditEventRow).filter_by(event_type=event_type)]


def _per(kitset, index, art):
    return next(row for row in kitset.assembly(index).components if row.article == art).per_unit


@pytest.mark.parametrize("mode, dry_run", [(pp.Mode.REPORT, True), (pp.Mode.FULL, True), (pp.Mode.LINK, True)])
def test_report_and_dry_run_write_nothing_and_name_every_category(sessions, mode, dry_run):
    _seed(sessions)
    before = _state(sessions)
    text = _reconcile(sessions, _feed(), mode, dry_run=dry_run)
    assert _state(sessions) == before and before[1] == {} and before[2] is None
    assert _events(sessions) == [] and _events(sessions, "techcards.kitset_loaded") == []
    assert "Совпали с нашими: 3, из них по короткому номеру 1: 708К. ↔ 708К.1" in text
    assert "Только у партнёра (к заведению): 4: 000К.1, 660К.1, 800К.1, 99999К.1" in text
    assert "Только у нас (не трогаем): 1: 100К.1" in text
    assert "С пометками: 3" in text and "99999К.1: тестовый заказчик «Тестовый контрагент»" in text
    assert "Замечания (не мешают): 2" in text
    assert "650К.1: заказчик: у партнёра «ООО «Бета»», у нас «ООО «Альфа»»" in text
    assert "000К.1: номер «000К.1» не по правилам" in text
    assert "591К.3: КБ: только у партнёра КБ3; только у нас КБ2" in text
    assert "Типы партнёра без нашего вида (записаны как есть): «Загадка» — 1 строка" in text
    assert "Не разобраны: 1" in text and "660К.1: КБ1, строка 1: per» — не число" in text.replace("«КБ1", "КБ1")
    assert "Без «на 1 шт» у партнёра (записано 0): 1 строка — 800К.1 КБ1 «MK»" in text
    assert "Без артикула (в набор не взяты): 1 строка — 800К.1 КБ1 ×1" in text
    assert "Пропажи: новых нет" in text


def test_link_mode_links_every_parsed_project_and_adopts_only_the_unflagged_matched(sessions):
    _seed(sessions)
    kitsets_before = _state(sessions)[0]
    text = _reconcile(sessions, _feed(), pp.Mode.LINK)
    kitsets, links, state = _state(sessions)
    assert kitsets == kitsets_before
    assert sorted(links) == ["000К.1", "591К.3", "650К.1", "708К.1", "800К.1", "99999К.1"]
    assert {key for key, link in links.items() if link.adopted_at} == {"591К.3", "650К.1", "708К.1"}
    assert {key: link.our_project_key for key, link in links.items() if link.our_project_key} == {
        "591К.3": "591К.3", "650К.1": "650К.1", "708К.1": "708К.1"}
    assert all(link.last_applied_version is None and link.last_seen_at == NOW for link in links.values())
    assert links["708К.1"].partner_number == "708К." and links["591К.3"].version == "v1"
    assert links["591К.3"].stage == "Производство" and str(links["591К.3"].invoiced_at) == "2026-11-20"
    assert state.previous_size == 7 and state.last_poll_at == NOW and state.last_nonempty_at == NOW
    assert "взято на ведение сейчас: 3 (591К.3, 650К.1, 708К.)" in text  # in lock order
    assert _events(sessions) == []


def test_full_mode_merges_the_adopted_composition_and_a_second_poll_changes_nothing(sessions):
    _seed(sessions)
    text = _reconcile(sessions, _feed(), pp.Mode.FULL)
    kitsets, links, _ = _state(sessions)
    ours = kitsets["591К.3"]
    assert ours.version == 2 and ours.calc_source == "partner:591К.3" and ours.updated_by == pp.PARTNER_WHO
    assert _per(ours, "КБ1", "A") == 2  # the same value
    # First contact: ours set and differing — ours kept, the partner's value stored for the next poll.
    assert _per(ours, "КБ1", "B") == 3
    assert next(row for row in ours.assembly("КБ1").components if row.article == "B").src_per == 5
    assert _per(ours, "КБ1", "C") == 0  # first contact: a row of ours the partner does not list, no ГРН/reserve
    assert _per(ours, "КБ1", "M") == 1  # added by a technologist: kept
    assert _per(ours, "КБ2", "D") == 4  # first contact: a КБ only ours is reported, never zeroed
    assert _per(ours, "КБ3", "F") == 1 and _per(ours, "КБ1", "E") == 1  # a new КБ, a new row
    assert next(row for row in ours.assembly("КБ1").components if row.article == "T").tolling is True
    assert ours.assembly("КБ1").calc_ops == () and ours.assembly("КБ3").calc_ops == ()  # never a Google read
    assert links["591К.3"].last_applied_version == "v1" and links["708К.1"].last_applied_version == "w1"
    assert links["650К.1"].last_applied_version == "c1" and kitsets["650К.1"].customer == "ООО «Альфа»"
    assert kitsets["100К.1"].version == 1
    [event] = _events(sessions)
    assert event["project"] == "591К.3" and event["version"] == "v1" and "КБ3" in event["kbs"]
    assert "flag" not in event and "КБ2" not in event["kbs"]
    assert "Состав обновлён партнёром: 1 — 591К.3" in text
    assert "Расхождение нормы (оставлено ERP): 1" in text and "Первый контакт: КБ только у нас (не обнулены): 1" in text

    versions = {project: kitset.version for project, kitset in kitsets.items()}
    loaded = len(_events(sessions, "techcards.kitset_loaded"))
    _reconcile(sessions, _feed(), pp.Mode.FULL, now=LATER)
    kitsets, links, state = _state(sessions)
    assert {project: kitset.version for project, kitset in kitsets.items()} == versions
    assert len(_events(sessions)) == 1 and len(_events(sessions, "techcards.kitset_loaded")) == loaded
    assert links["591К.3"].last_seen_at == LATER and state.last_poll_at == LATER

    # A person changes A in ERP; the partner's next version moves A, B and F: A is kept (a person's value), B is
    # kept (ours differs from the partner's stored value), F follows the partner; КБ2 is zeroed now (no first contact).
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        current = uow.kitsets.get("591К.3")
        edited, _ = current.with_edits([{"index": "КБ1", "art": "A", "per": "7"}], who="Технолог", now=LATER)
        uow.kitsets.save(edited)
        uow.commit()
    _reconcile(sessions, _feed(v591="v2", a_per=9, b_per=6, f_per=4), pp.Mode.FULL, now=LATER)
    kitsets, links, _ = _state(sessions)
    assert _per(kitsets["591К.3"], "КБ1", "A") == 7 and _per(kitsets["591К.3"], "КБ1", "B") == 3
    assert _per(kitsets["591К.3"], "КБ3", "F") == 4 and _per(kitsets["591К.3"], "КБ2", "D") == 0
    assert links["591К.3"].last_applied_version == "v2" and len(_events(sessions)) == 2


def test_full_mode_creates_a_partner_only_project_through_the_calc_path_and_adopts_it(sessions):
    from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
    from app.modules.shipping.infrastructure import SqlAlchemyShippingUnitOfWork
    from app.workflows.kitset_names import KitsetNameQueue

    _seed(sessions)
    text = _reconcile(sessions, _feed(), pp.Mode.FULL)
    kitsets, links, _ = _state(sessions)
    created = kitsets["800К.1"]
    assert created.customer == "АО «Новый»" and created.calc_source == "partner:800К.1"
    assert _per(created, "КБ1", "P") == 2
    assert next(row for row in created.assembly("КБ1").components if row.article == "Q").tolling is True
    assert links["800К.1"].adopted_at == NOW and links["800К.1"].last_applied_version == "n1"
    assert "000К.1" not in kitsets and "660К.1" not in kitsets  # flagged / rejected: only reported
    assert "99999К.1" not in kitsets  # the partner's test customer
    assert [(row.article, row.per_unit) for row in created.assembly("КБ1").components] == [
        ("P", 2), ("Q", 1), ("P", 3), ("MK", 0)]  # both P kept, MK at 0, the row without an article left out
    assert "000К.1" in links and "660К.1" not in links
    with SqlAlchemyProductionUnitOfWork(sessions) as uow:
        assert "800К.1" in {project.project for project in uow.plan_projects.list()}
    with SqlAlchemyShippingUnitOfWork(sessions) as uow:
        goods = {(good.project, good.item_index) for good in uow.goods.list(limit=100)}
    assert ("800К.1", "КБ1") in goods
    assert ("591К.3", "КБ3") in goods  # a КБ the partner added to an adopted project is queued too
    # The created project through `load_kitset`; 591К.3 — the merge added rows and it has rows without a name.
    assert KitsetNameQueue(sessions).items() == ["800К.1", "591К.3"]
    assert [event["project"] for event in _events(sessions, "techcards.kitset_loaded")] == ["800К.1"]
    assert "Заведены из ленты: 1 (800К.1)" in text


def test_a_kb_with_an_issued_tk_or_a_launched_task_is_left_as_it_is_and_the_rest_of_the_feed_applies(sessions):
    from app.modules.production.application import LaunchProductionCommand, launch_production
    from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
    from tests.production.test_network_execution import _op

    _seed(sessions)
    card = _issue(sessions, "591К.3", "КБ1")
    task = launch_production(LaunchProductionCommand(
        idempotency_key="partner-1", project="591К.3", item="КБ2", name="Жгут", quantity=5,
        fulfillment_request_id=None, deadline=None, operations=(_op(1, "Резка"),), actor=pp.PARTNER_ACTOR, now=NOW,
        techcard_id=card.id, techcard_revision=1,
    ), SqlAlchemyProductionUnitOfWork(sessions))
    before = _state(sessions)[0]["591К.3"]

    text = _reconcile(sessions, _feed(), pp.Mode.FULL)
    kitsets, links, _ = _state(sessions)
    ours = kitsets["591К.3"]
    assert ours.assembly("КБ1") == before.assembly("КБ1") and ours.assembly("КБ2") == before.assembly("КБ2")
    assert _per(ours, "КБ3", "F") == 1 and ours.calc_source == before.calc_source  # the new КБ is added as before
    [changed] = _events(sessions)
    assert changed["kbs"] == "КБ3"
    [event] = _events(sessions, pp.SKIPPED_EVENT)  # КБ2: only ours — the first contact asks nothing of it
    assert event["flag"] == pp.NOT_APPLIED and event["kbs"] == "КБ1 (3)" and event["changes"] == "3"
    assert event["why"] == "КБ1: ЭТК выдана" and "C на 1 шт: 1 → 0" in event["summary"]
    assert "Не применено: КБ с историей: 591К.3 — КБ1 (3)" in text and "применено не целиком: 1 — 591К.3" in text
    assert links["591К.3"].last_applied_version == skipped_version("v1") and links["708К.1"].last_applied_version == "w1"

    # The same version again: nothing is merged, written or journaled twice, but the poll still says it.
    text = _reconcile(sessions, _feed(), pp.Mode.FULL, now=LATER)
    assert _state(sessions)[0]["591К.3"] == ours and len(_events(sessions, pp.SKIPPED_EVENT)) == 1
    assert "Не применено: КБ с историей" not in text and "применено не целиком: 1 — 591К.3" in text

    # Not the first contact now: the partner without КБ2 empties it — not a КБ with a launched task.
    text = _reconcile(sessions, _feed(v591="v2"), pp.Mode.FULL, now=LATER)
    assert _state(sessions)[0]["591К.3"].assembly("КБ2") == before.assembly("КБ2")
    event = _events(sessions, pp.SKIPPED_EVENT)[-1]
    assert event["kbs"] == "КБ1 (3), КБ2 (2)" and "КБ2: есть задание цеха" in event["why"]
    assert "КБ2 партнёр убрал КБ; КБ2 D на 1 шт: 4 → 0" in event["summary"]
    with SqlAlchemyProductionUnitOfWork(sessions) as uow:
        stored = uow.production.get(task.id)
    assert (stored.techcard_revision, stored.version) == (1, task.version)
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        assert uow.techcards.get(card.id).revision == 1


def _issue(sessions, project, index):
    from app.modules.techcards.project_cards import ProjectTechcard, TechcardStatus

    card = replace(ProjectTechcard.create(project=project, item_index=index, product_name="Жгут", source_calculation="",
                                          deadline=None, now=NOW), status=TechcardStatus.ISSUED, revision=1,
                   document={"operations": []})
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        uow.techcards.save(card)
        uow.commit()
    return card


def _small(*numbers):
    return {"projects": [_project(number, "v", [_kb("КБ1", _row("A", 1))]) for number in numbers]}


def test_missing_polls_mark_after_three_and_a_returned_project_resets(sessions):
    numbers = ["101К.1", "102К.1", "103К.1", "104К.1"]
    _reconcile(sessions, _small(*numbers), pp.Mode.LINK)
    for minute in (1, 2, 3):
        text = _reconcile(sessions, _small(*numbers[:3]), pp.Mode.LINK, now=datetime(2026, 12, 4, 12, minute))
    _, links, state = _state(sessions)
    assert (links["104К.1"].missing_polls, links["104К.1"].missing_since) == (3, datetime(2026, 12, 4, 12, 1))
    assert links["104К.1"].last_seen_at == NOW and links["101К.1"].missing_polls == 0
    assert "Пропали из ленты (опросов подряд: 3): 104К.1" in text and state.previous_size == 3

    text = _reconcile(sessions, _small(*numbers), pp.Mode.LINK, now=LATER)
    _, links, _ = _state(sessions)
    assert (links["104К.1"].missing_polls, links["104К.1"].missing_since, links["104К.1"].last_seen_at) == (0, None, LATER)
    assert "Вернулись в ленту: 104К.1" in text


def test_an_empty_feed_marks_nothing(sessions):
    _reconcile(sessions, _small("101К.1", "102К.1"), pp.Mode.LINK)
    text = _reconcile(sessions, {"projects": []}, pp.Mode.LINK, now=LATER)
    _, links, state = _state(sessions)
    assert all(link.missing_polls == 0 for link in links.values())
    assert state.previous_size == 2 and state.last_nonempty_at == NOW and state.last_poll_at == LATER
    assert "лента пустая" in text and "лента пустая" in state.last_status


def test_a_drop_over_30_percent_marks_nothing_and_the_next_poll_counts(sessions):
    numbers = ["101К.1", "102К.1", "103К.1"]
    _reconcile(sessions, _small(*numbers), pp.Mode.LINK)
    text = _reconcile(sessions, _small("101К.1"), pp.Mode.LINK, now=LATER)
    _, links, state = _state(sessions)
    assert all(link.missing_polls == 0 for link in links.values()) and state.previous_size == 1
    assert "Пропажи не считались" in text
    _reconcile(sessions, _small("101К.1"), pp.Mode.LINK, now=datetime(2026, 12, 4, 12, 10))
    _, links, _ = _state(sessions)
    assert links["102К.1"].missing_polls == 1 and links["103К.1"].missing_polls == 1


def test_the_cli_dry_run_reads_the_links_from_the_database_and_writes_nothing(tmp_path, monkeypatch, capsys):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session, sessionmaker

    import app.main  # noqa: F401
    from app.shared.persistence import create_schema

    url = f"sqlite+pysqlite:///{(tmp_path / 'erp.db').as_posix()}"
    engine = create_engine(url)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    _reconcile(sessions, _small("101К.1", "102К.1"), pp.Mode.LINK)
    before = _state(sessions)
    path = tmp_path / "feed.json"
    path.write_text(json.dumps(_small("101К.1"), ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("ERP_DATABASE_URL", url)
    assert pp.main(["--dry-run", "--from-file", str(path)]) == 0
    out = capsys.readouterr().out
    assert "режим «report», без записи" in out and "Пропажи не считались" in out
    assert _state(sessions) == before
    engine.dispose()


def test_the_worker_tick_in_full_mode_applies_the_feed_end_to_end(sessions):
    _seed(sessions)
    seen = []
    result = pp.partner_projects_tick(NOW, sessions, env={**ENV, pp.MODE_ENV: "full"}, client=_client(body=_feed(), seen=seen))
    assert result.mode is pp.Mode.FULL and result.projects == 7 and len(seen) == 1
    kitsets, links, state = _state(sessions)
    assert kitsets["591К.3"].calc_source == "partner:591К.3" and "800К.1" in kitsets
    assert links["591К.3"].last_applied_version == "v1" and state.previous_size == 7
    assert any("Состав обновлён партнёром: 1" in line for line in result.report)


def test_an_unreadable_feed_fails_the_run():
    from app.modules.techcards.partner_feed import PartnerFeedError

    with pytest.raises(PartnerFeedError):
        pp.reconcile({"projects": "x"}, pp.Mode.REPORT, NOW, None, True)


def test_reserves_are_resynced_after_a_changed_merge_and_a_creation_but_not_after_an_unchanged_poll(sessions, monkeypatch):
    from app.workflows import kitset_reserve

    calls = []
    real = kitset_reserve.resync_project

    def spy(project, actor, now, techcards_uow, fulfillment_uow, *, reference_units=None):
        calls.append((project, actor, reference_units is not None))
        return real(project, actor, now, techcards_uow, fulfillment_uow, reference_units=reference_units)

    monkeypatch.setattr(kitset_reserve, "resync_project", spy)
    _seed(sessions)
    text = _reconcile(sessions, _feed(), pp.Mode.FULL)
    assert sorted(project for project, _, _ in calls) == ["591К.3", "650К.1", "708К.1", "800К.1"]
    assert all(actor == pp.PARTNER_ACTOR and units for _, actor, units in calls) and "резервы" not in text
    calls.clear()
    _reconcile(sessions, _feed(), pp.Mode.FULL, now=LATER)
    assert calls == []
    _reconcile(sessions, _feed(v591="v2", b_per=6), pp.Mode.FULL, now=LATER)
    assert [project for project, _, _ in calls] == ["591К.3"]


def test_a_bad_project_is_rejected_and_the_others_are_still_linked(sessions):
    _seed(sessions)
    feed = _feed(extra=(
        _project("901К.1", "v" * 256, [_kb("КБ1", _row("A", 1))]),
        {**_project("902К.1", "x", [_kb("КБ1", _row("A", 1))]), "stage": "с" * 256},
        _project("903К.1", "x", [_kb("КБ1", _row("A", "1e1000000"))]),
    ))
    text = _reconcile(sessions, feed, pp.Mode.FULL)
    _, links, _ = _state(sessions)
    assert {"591К.3", "708К.1", "800К.1"} <= set(links) and not {"901К.1", "902К.1", "903К.1"} & set(links)
    assert "901К.1: «version» длиннее 255" in text and "902К.1: «stage» длиннее 255" in text
    assert "903К.1: КБ1, строка 1: per» — недопустимое число" in text.replace("«КБ1", "КБ1")


def test_an_exception_in_one_merge_leaves_the_others_written(sessions, monkeypatch):
    _seed(sessions)
    real = pp._apply

    def broken(uow, project, ours, now, first_contact, reserved=None):
        if project.number == "591К.3":
            uow.kitsets.save(replace(uow.kitsets.get(ours), customer="испорчено"))
            uow.session.flush()
            raise RuntimeError("boom")
        return real(uow, project, ours, now, first_contact, reserved)

    monkeypatch.setattr(pp, "_apply", broken)
    text = _reconcile(sessions, _feed(), pp.Mode.FULL)
    kitsets, links, state = _state(sessions)
    assert "проект 591К.3: не записан — RuntimeError" in text
    assert kitsets["591К.3"].customer == "АО «Заказчик»" and kitsets["591К.3"].version == 1  # its savepoint undone
    assert links["591К.3"].adopted_at == NOW and links["591К.3"].last_applied_version is None  # retried next poll
    assert links["708К.1"].last_applied_version == "w1" and "800К.1" in kitsets and state.last_poll_at == NOW


def test_a_project_loaded_by_a_person_meanwhile_is_never_overwritten(sessions, monkeypatch):
    from app.workflows import project_kitset

    _seed(sessions)
    real = project_kitset.load_kitset

    def person_first(command, techcards_uow, *rest):
        if command.number == "800К.1":  # a person loads 800К.1 from a calc after the poll read the kitsets
            with techcards_uow() as uow:
                uow.kitsets.save(_kitset("800К.1", "АО «Новый»", KitAssembly("КБ1", "Жгут", D(3), (
                    KitComponent("P", "Провод", per_unit=D(9)),))))
                uow.commit()
        return real(command, techcards_uow, *rest)

    monkeypatch.setattr(project_kitset, "load_kitset", person_first)
    text = _reconcile(sessions, _feed(), pp.Mode.FULL)
    kitsets, links, _ = _state(sessions)
    assert "800К.1: уже заведён — сверится на следующем опросе" in text
    assert kitsets["800К.1"].calc_source.startswith("https://") and _per(kitsets["800К.1"], "КБ1", "P") == 9
    assert links["800К.1"].adopted_at is None


def test_rows_a_merge_adds_without_a_name_go_to_the_names_queue(sessions):
    from app.workflows.kitset_names import KitsetNameQueue

    _seed(sessions)
    _reconcile(sessions, _feed(), pp.Mode.FULL)
    with sessions() as session:
        from app.workflows.kitset_names import QUEUE_KEY
        from app.modules.operations.infrastructure import OperationsJobMarkRow

        session.delete(session.get(OperationsJobMarkRow, QUEUE_KEY))
        session.commit()
    _reconcile(sessions, _feed(v591="v2"), pp.Mode.FULL, now=LATER)  # same composition: nothing added
    assert KitsetNameQueue(sessions).items() == []
    unnamed = {**_row("N", 1), "name": ""}
    feed = _feed(v591="v3")
    feed["projects"][0]["assemblies"][0]["components"].append(unnamed)
    _reconcile(sessions, feed, pp.Mode.FULL, now=LATER)
    assert KitsetNameQueue(sessions).items() == ["591К.3"]


def test_a_repeated_article_blocks_nothing_and_both_copies_are_written(sessions):
    _seed(sessions)
    feed = _feed()
    feed["projects"][0]["assemblies"][0]["components"].append(_row("A", 4))
    text = _reconcile(sessions, feed, pp.Mode.FULL)
    kitsets, links, _ = _state(sessions)
    assert links["591К.3"].adopted_at == NOW and links["591К.3"].last_applied_version == "v1"
    assert [row.per_unit for row in kitsets["591К.3"].assembly("КБ1").components if row.article == "A"] == [2, 4]
    assert "591К.3: КБ: только у партнёра КБ3; только у нас КБ2" in text  # a note, not a flag



# ── round 4: the link wins over the number, the exclusion list ──


def test_a_renamed_project_of_ours_keeps_its_link_and_the_next_full_poll_creates_nothing(sessions):
    from app.workflows.rename_project import rename_project

    _seed(sessions)
    _reconcile(sessions, _feed(), pp.Mode.FULL)
    _, links_before, _ = _state(sessions)
    assert links_before["591К.3"].our_project_key == "591К.3"
    rename_project(sessions.kw["bind"], "591К.3", "592К.3", apply=True, now=LATER)
    loaded = len(_events(sessions, "techcards.kitset_loaded"))
    text = _reconcile(sessions, _feed(v591="v2", f_per=7), pp.Mode.FULL, now=LATER)
    kitsets, links, _ = _state(sessions)
    assert "591К.3" not in kitsets and "Заведены из ленты: 0" in text
    assert len(_events(sessions, "techcards.kitset_loaded")) == loaded
    assert (links["591К.3"].partner_number, links["591К.3"].our_project_key) == ("591К.3", "592К.3")
    assert links["591К.3"].last_applied_version == "v2" and set(links) == set(links_before)
    assert _per(kitsets["592К.3"], "КБ3", "F") == 7  # the composition update went to the renamed project
    assert "Совпали с нашими: 4, по связи 4; связь при другом номере: 591К.3 ↔ 592К.3" in text


def test_an_excluded_project_is_never_touched_in_full_mode(sessions):
    _seed(sessions)
    feed = _feed(extra=(_project("810К.1", "e1", [_kb("КБ1", _row("A", 1))], customer="АО «Новый»"),))
    text = "\n".join(pp.reconcile(feed, pp.Mode.FULL, NOW, sessions, False,
                                   pp.load_exclude({pp.EXCLUDE_ENV: " 591К.3 , 810К.1"})))
    kitsets, links, state = _state(sessions)
    # 591К.3 matched ours, 810К.1 only the partner's: neither linked, merged nor created.
    assert "591К.3" not in links and "810К.1" not in links and "810К.1" not in kitsets
    assert kitsets["591К.3"].version == 1 and kitsets["591К.3"].calc_source.startswith("https://")
    assert all(event["project"] != "591К.3" for event in _events(sessions))
    # The others proceed.
    assert links["708К.1"].last_applied_version == "w1" and "800К.1" in kitsets
    assert "исключён: 2 — 591К.3, 810К.1" in text and state.previous_size == 8  # listed: counted for the guard
    assert "591К.3" not in text.split("исключён")[0] and "Только у нас (не трогаем): 1: 100К.1" in text

    # An excluded project that already has a link: the link is neither refreshed nor counted as missing.
    _reconcile(sessions, _small("101К.1", "102К.1", "103К.1", "104К.1"), pp.Mode.LINK, now=LATER)
    before = _state(sessions)[1]["101К.1"]
    for minute in (1, 2, 3):
        pp.reconcile(_small("102К.1", "103К.1", "104К.1"), pp.Mode.LINK, datetime(2026, 12, 4, 13, minute), sessions,
                     False, frozenset({"101К.1"}))
    assert _state(sessions)[1]["101К.1"] == before


def test_the_exclusion_list_is_read_from_the_env_through_project_key():
    config = pp.load_config({**ENV, pp.EXCLUDE_ENV: "708К., 591к.3,, "})
    assert config.exclude == frozenset({"708К.1", "591К.3"})
    assert pp.load_config({}).exclude == frozenset() and pp.load_config(ENV).exclude == frozenset()


def test_a_p_number_is_flagged_and_never_created(sessions):
    text = _reconcile(sessions, _small("П2599-1.1"), pp.Mode.FULL)
    kitsets, links, _ = _state(sessions)
    assert kitsets == {} and links["П2599-1.1"].adopted_at is None
    assert "П2599-1.1: номер «П2599-1.1» не формата проекта ERP" in text


def test_a_partner_only_project_without_an_invoice_waits_and_is_created_once_invoiced(sessions):
    # Owner 08.12.2026: a partner project enters our ERP once its invoice is issued.
    _seed(sessions)
    waiting = {**_project("820К.1", "i1", [_kb("КБ1", _row("A", 1))], customer="АО «Новый»"), "invoiced_at": None}
    text = _reconcile(sessions, _feed(extra=(waiting,)), pp.Mode.FULL)
    kitsets, links, _ = _state(sessions)
    assert "820К.1" not in kitsets and links["820К.1"].adopted_at is None
    assert "800К.1" in kitsets  # an invoiced partner-only project is still created
    assert f"{pp.AWAITING_INVOICE}: 1: 820К.1" in text and "Заведены из ленты: 1 (800К.1)" in text
    report = _reconcile(sessions, _feed(extra=(waiting,)), pp.Mode.REPORT, now=LATER, dry_run=True)
    assert f"{pp.AWAITING_INVOICE}: 1: 820К.1" in report

    invoiced = {**waiting, "invoiced_at": "2026-12-08"}
    text = _reconcile(sessions, _feed(extra=(invoiced,)), pp.Mode.FULL, now=LATER)
    kitsets, links, _ = _state(sessions)
    assert "820К.1" in kitsets and links["820К.1"].adopted_at == LATER
    assert "Заведены из ленты: 1 (820К.1)" in text and pp.AWAITING_INVOICE not in text


def test_the_partner_deadline_fills_only_an_empty_one_and_in_kp_dash_is_customer_material(sessions):
    from datetime import date

    from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
    from app.modules.production.plan_application import AddPlanEventCommand, add_plan_event
    from app.workflows.project_kitset import project_deadline

    _seed(sessions)
    production = lambda: SqlAlchemyProductionUnitOfWork(sessions)  # noqa: E731
    add_plan_event(AddPlanEventCommand(
        project="708К.1", kind="deadline", blocker="", text="вручную", deadline=date(2026, 12, 31),
        known_projects=("708К.1",), actor=pp.PARTNER_ACTOR, now=NOW,
    ), production())
    feed = _feed()
    for number, day in (("591К.3", "2026-12-20"), ("708К.", "2026-12-21"), ("800К.1", "2026-12-22")):
        project = next(item for item in feed["projects"] if item["project"] == number)
        project["deadline"] = day
    feed["projects"][2]["assemblies"][0]["components"][0]["in_kp"] = "—"  # 800К.1 КБ1 P (first copy)
    text = _reconcile(sessions, feed, pp.Mode.FULL)
    assert project_deadline("591К.3", production) == date(2026, 12, 20)  # ours was empty: filled
    assert project_deadline("708К.1", production) == date(2026, 12, 31)  # a person's date: never written over
    assert project_deadline("800К.1", production) == date(2026, 12, 22)  # created with it
    assert "Дедлайн из ERP партнёра (у нас не было): 591К.3 — 20.12.2026" in text
    kitsets, _, _ = _state(sessions)
    assert [row.tolling for row in kitsets["800К.1"].assembly("КБ1").components] == [True, True, False, False]


def test_a_feed_without_the_optional_fields_writes_no_deadline(sessions):
    from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
    from app.workflows.project_kitset import project_deadline

    _seed(sessions)
    text = _reconcile(sessions, _feed(), pp.Mode.FULL)
    production = lambda: SqlAlchemyProductionUnitOfWork(sessions)  # noqa: E731
    assert all(project_deadline(number, production) is None for number in ("591К.3", "708К.1", "800К.1"))
    assert "Дедлайн" not in text


# ── round 5: a creation the busy production lock left half done, a plan date kept, no calc reads ──


def test_a_busy_production_lock_after_the_kitset_commit_is_created_and_finished_on_the_next_poll(sessions, monkeypatch):
    from datetime import date

    from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
    from app.modules.production.resource_claims import ResourcesBusy
    from app.workflows import project_kitset

    _seed(sessions)
    real = project_kitset.register_project
    calls = []

    def busy_once(kitset, *rest):
        calls.append(kitset.project)
        if kitset.project == "800К.1" and calls.count("800К.1") == 1:
            raise ResourcesBusy("busy")
        return real(kitset, *rest)

    monkeypatch.setattr(project_kitset, "register_project", busy_once)
    from app.modules.shipping.infrastructure import SqlAlchemyShippingUnitOfWork
    from app.workflows.kitset_names import KitsetNameQueue

    def goods():
        with SqlAlchemyShippingUnitOfWork(sessions) as uow:
            return sorted((good.project, good.item_index) for good in uow.goods.list(limit=100))

    feed = _feed()
    feed["projects"][2]["deadline"] = "2026-12-22"
    feed["projects"][2]["assemblies"][0]["components"][3]["name"] = ""  # MK without a name: the names queue
    text = _reconcile(sessions, feed, pp.Mode.FULL)
    kitsets, links, _ = _state(sessions)
    assert "800К.1: создан, реестр и дедлайн — на следующем опросе (производство занято)" in text
    assert "не записан" not in text and "800К.1" in kitsets
    assert links["800К.1"].adopted_at == NOW and links["800К.1"].last_applied_version is None
    # `load_kitset` stopped at the registry: no shipping and no names for 800К.1 yet.
    assert ("800К.1", "КБ1") not in goods() and "800К.1" not in KitsetNameQueue(sessions).items()
    composition = kitsets["800К.1"].assemblies

    production = lambda: SqlAlchemyProductionUnitOfWork(sessions)  # noqa: E731
    text = _reconcile(sessions, feed, pp.Mode.FULL, now=LATER)
    kitsets, links, _ = _state(sessions)
    assert links["800К.1"].last_applied_version == "n1"
    with production() as uow:
        assert "800К.1" in {item.project for item in uow.plan_projects.list()}
    assert project_kitset.project_deadline("800К.1", production) == date(2026, 12, 22)
    assert ("800К.1", "КБ1") in goods() and "800К.1" in KitsetNameQueue(sessions).items()
    assert kitsets["800К.1"].assemblies == composition  # the second poll finished, it changed no composition

    # A third poll is a full no-op.
    versions = {project: kitset.version for project, kitset in kitsets.items()}
    events = (len(_events(sessions)), len(_events(sessions, "techcards.kitset_loaded")))
    shipped = goods()
    _reconcile(sessions, feed, pp.Mode.FULL, now=datetime(2026, 12, 4, 12, 10))
    kitsets, _, _ = _state(sessions)
    assert {project: kitset.version for project, kitset in kitsets.items()} == versions
    assert (len(_events(sessions)), len(_events(sessions, "techcards.kitset_loaded"))) == events
    assert goods() == shipped and len(shipped) == len(set(shipped))


def test_a_date_the_plan_already_holds_is_not_sent_with_a_creation(sessions):
    from datetime import date

    from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
    from app.modules.production.plan_application import AddPlanEventCommand, add_plan_event
    from app.workflows.project_kitset import project_deadline

    production = lambda: SqlAlchemyProductionUnitOfWork(sessions)  # noqa: E731
    add_plan_event(AddPlanEventCommand(
        project="800К.1", kind="deadline", blocker="", text="вручную", deadline=date(2026, 12, 31),
        known_projects=("800К.1",), actor=pp.PARTNER_ACTOR, now=NOW,
    ), production())
    feed = _feed()
    feed["projects"][2]["deadline"] = "2026-12-22"
    _reconcile(sessions, feed, pp.Mode.FULL)
    assert project_deadline("800К.1", production) == date(2026, 12, 31)


def test_a_partner_calc_source_never_reaches_the_google_reader():
    from app.workflows.project_kitset import assembly_calc_ops, read_calc_ops

    def reader():
        raise AssertionError("Google must not be read for a partner project")

    kitset = _kitset("800К.1", "АО «Новый»", KitAssembly("КБ1", "Жгут", D(1), (), calc_ops=None))
    kitset = replace(kitset, calc_source="partner:800К.1")
    assert read_calc_ops("partner:800К.1", ["КБ1"], reader) == {}
    assert assembly_calc_ops(kitset, kitset.assemblies[0], reader, techcards_uow=None) == []


# ── first contact (owner rule via the coordinator, 04.12): no double purchase ──


def _with_bound_row(sessions):
    """591К.3 КБ1 gains G bound to a ГРН (the partner does not list G)."""
    from app.modules.techcards.kitsets import KitLot

    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        current = uow.kitsets.get("591К.3")
        kb1 = current.assembly("КБ1")
        bound = KitComponent("G", "Провод", per_unit=D(2), lot=KitLot(lot_id=None, warehouse="ЦАР", grn="ГРН-77"))
        uow.kitsets.save(replace(current, version=current.version + 1, assemblies=tuple(
            replace(item, components=(*item.components, bound)) if item.index == kb1.index else item
            for item in current.assemblies)))
        uow.commit()


@pytest.mark.parametrize("mode", [pp.Mode.REPORT, pp.Mode.FULL])
def test_report_and_dry_run_show_the_first_contact_rows_full_would_zero_and_keep_and_write_nothing(sessions, mode):
    _seed(sessions)
    _with_bound_row(sessions)
    before = _state(sessions)
    text = _reconcile(sessions, _feed(), mode, dry_run=True)
    assert _state(sessions) == before and _events(sessions) == []
    assert "Первый контакт (так сделает full): обнулится строк без ГРН и резерва — 1: 591К.3 КБ1 C" in text
    assert "Первый контакт (так сделает full): оставлено строк с ГРН или резервом — 1" in text
    assert "591К.3 КБ1 G: замена: наша строка с ГРН ГРН-77 оставлена" in text


def test_link_mode_shows_the_first_contact_preview_and_merges_nothing(sessions):
    _seed(sessions)
    kitsets_before = _state(sessions)[0]
    text = _reconcile(sessions, _feed(), pp.Mode.LINK)
    assert _state(sessions)[0] == kitsets_before
    assert "обнулится строк без ГРН и резерва — 1: 591К.3 КБ1 C" in text


def test_full_first_contact_zeroes_a_free_row_and_keeps_one_bound_to_a_grn(sessions):
    _seed(sessions)
    _with_bound_row(sessions)
    text = _reconcile(sessions, _feed(), pp.Mode.FULL)
    ours = _state(sessions)[0]["591К.3"]
    rows = [item.article for item in ours.assembly("КБ1").components]
    assert rows.index("C") == 2 and rows.index("G") == 4  # places (kit-N) kept, partner rows after them
    assert _per(ours, "КБ1", "C") == 0 and _per(ours, "КБ1", "G") == 2
    assert next(item for item in ours.assembly("КБ1").components if item.article == "G").lot.grn == "ГРН-77"
    assert "Первый контакт: замена — наша строка с ГРН или резервом оставлена: 1" in text
    assert "591К.3 КБ1 G: замена: наша строка с ГРН ГРН-77 оставлена" in text


def test_full_first_contact_keeps_a_row_holding_a_reserve_without_a_grn(sessions):
    from app.modules.fulfillment.application import HoldKitReserveCommand, hold_kit_reserve
    from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
    from app.modules.warehouse.domain import StockLot

    _seed(sessions)
    stock = StockLot.create(
        warehouse="ЦАР", grn="FRX.26.0000901", package="", name="Провод C", item_type="Комплектующие",
        purpose="Склад", unit="шт", quantity=D(100), storage_location="1A1", source_receiving_ids=("receiving-c",),
        article="C",
    )
    with SqlAlchemyFulfillmentUnitOfWork(sessions) as uow:
        uow.warehouse.add(stock)
        hold_kit_reserve(HoldKitReserveCommand(
            project="591К.3", item_index="КБ1", article="C", lot_id=stock.id, quantity=D(10), unit="шт",
            actor=pp.PARTNER_ACTOR, now=NOW,
        ), uow)
        uow.commit()
    before = _state(sessions)[0]["591К.3"].assembly("КБ1")
    text = _reconcile(sessions, _feed(), pp.Mode.FULL)
    assert _state(sessions)[0]["591К.3"].assembly("КБ1") == before  # the reserve keeps the whole КБ, not only its row
    assert "Не применено: КБ с историей: 591К.3 — КБ1 (" in text


# ── optimistic check: the bridge writes a card only over the version its merge was computed from ──


def test_the_repository_saves_over_the_expected_version_only(sessions):
    from app.modules.techcards.kitsets import KitsetVersionConflict

    _seed(sessions)
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        current = uow.kitsets.get("708К.1")
        with pytest.raises(KitsetVersionConflict):
            uow.kitsets.save(replace(current, version=current.version + 1), expected_version=current.version + 5)
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        current = uow.kitsets.get("708К.1")
        uow.kitsets.save(replace(current, version=current.version + 1, customer="АО «Другой»"),
                         expected_version=current.version)
        uow.commit()
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        stored = uow.kitsets.get("708К.1")
        assert (stored.version, stored.customer) == (2, "АО «Другой»")
        with pytest.raises(KitsetVersionConflict):  # a card that does not exist is no expected version either
            uow.kitsets.save(replace(stored, project="999К.1"), expected_version=1)


def test_a_card_a_person_saves_during_the_poll_is_skipped_and_retried_on_the_next_poll(sessions, monkeypatch):
    from app.modules.techcards.kitset_infrastructure import SqlAlchemyKitsetRepository
    from app.modules.techcards.kitsets import KitLot

    _seed(sessions)
    _reconcile(sessions, _feed(), pp.Mode.LINK)  # adopted, nothing applied yet
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        stale = uow.kitsets.get("591К.3")
    # A person binds a ГРН to A after the bridge read the card (the stale snapshot is what the merge sees).
    lot = KitLot(lot_id=None, warehouse="ЦАР", grn="ГРН-55")
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        current = uow.kitsets.get("591К.3")
        kb1 = current.assembly("КБ1")
        uow.kitsets.save(replace(current, version=current.version + 1, updated_by="Технолог", assemblies=tuple(
            replace(item, components=tuple(
                replace(row, lot=lot) if row.article == "A" else row for row in item.components))
            if item.index == kb1.index else item for item in current.assemblies)))
        uow.commit()
    real_get = SqlAlchemyKitsetRepository.get
    served = []

    def get(self, project):
        if project == "591К.3" and not served:
            served.append(project)
            return stale
        return real_get(self, project)

    monkeypatch.setattr(SqlAlchemyKitsetRepository, "get", get)
    text = _reconcile(sessions, _feed(), pp.Mode.FULL, now=LATER)
    kitsets, links, _ = _state(sessions)
    assert served == ["591К.3"]
    assert "проект 591К.3: изменён во время сверки, повтор в следующем опросе" in text
    ours = kitsets["591К.3"]
    assert ours.version == 2 and ours.updated_by == "Технолог"  # the person's save stands
    assert next(row for row in ours.assembly("КБ1").components if row.article == "A").lot == lot
    assert links["591К.3"].last_applied_version is None and _events(sessions) == []
    assert links["708К.1"].last_applied_version == "w1"  # the others in the same poll apply

    text = _reconcile(sessions, _feed(), pp.Mode.FULL, now=datetime(2026, 12, 4, 12, 10))
    kitsets, links, _ = _state(sessions)
    ours = kitsets["591К.3"]
    assert "изменён во время сверки" not in text and links["591К.3"].last_applied_version == "v1"
    assert ours.version == 3 and ours.updated_by == pp.PARTNER_WHO
    assert next(row for row in ours.assembly("КБ1").components if row.article == "A").lot == lot  # ГРН kept
    assert [event["project"] for event in _events(sessions)] == ["591К.3"]



def test_one_poll_takes_the_project_locks_of_its_merges_in_sorted_order(sessions, monkeypatch):
    """The write transaction holds a `project-kb-run` lock per saved card to its commit: taken in feed order they
    could deadlock against plan reflows, shipping and `rename_project`, which lock in sorted order."""
    from app.modules.techcards import kitset_infrastructure

    _seed(sessions)
    locked = []
    real = kitset_infrastructure.lock_project_run

    def record(session, project):
        locked.append(project)
        return real(session, project)

    monkeypatch.setattr(kitset_infrastructure, "lock_project_run", record)
    feed = _feed()
    feed["projects"].reverse()  # the feed order must not matter
    _reconcile(sessions, feed, pp.Mode.FULL)
    merged = [project for project in locked if project in {"591К.3", "650К.1", "708К.1"}]
    assert merged == ["591К.3", "650К.1", "708К.1"]
