"""Partner project bridge, T3 (coordinator plan 04.12.2026): Vasily's ERP feed → «Проекты» / techcard kitsets.

The feed is GET <PARTNER_PROJECTS_URL> with `Authorization: Bearer <PARTNER_PROJECTS_KEY>`: 200 — the full list of open
projects every time; 401 — a bad key; 503 — the partner switched the feed off. The configuration lives only in the
server env:

- `PARTNER_PROJECTS_URL` — the feed address; none → the bridge is off;
- `PARTNER_PROJECTS_KEY` — the bearer key (never logged, never echoed in an error);
- `PARTNER_PROJECTS_MODE` — `off` (default) | `report` (read and report only) | `link` (link matched projects, create
  new ones) | `full` (also overwrite the composition of linked projects).

This module is the edge: configuration, the HTTP client, one poll (`partner_projects_tick`, the worker job group
`partner_projects`) and the CLI (`python -m app.workflows.partner_projects --dry-run [--from-file feed.json]`). The feed
parsing, matching and writing are the techcards module's (T1 repository, T2 pure domain); they plug in at the seams
marked SEAM below.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
import json
import logging
import os
from pathlib import Path
import sys
from typing import Any

import httpx
from sqlalchemy.orm import Session, sessionmaker

URL_ENV = "PARTNER_PROJECTS_URL"
KEY_ENV = "PARTNER_PROJECTS_KEY"
MODE_ENV = "PARTNER_PROJECTS_MODE"
# One poll per 5 minutes (plan §1); the worker thread owns the beat.
INTERVAL_SECONDS = 300.0
TIMEOUT_SECONDS = 20.0
# The full list of open projects with their compositions: a few hundred kB today; anything far larger is not the feed.
MAX_FEED_BYTES = 20 * 1024 * 1024


class Mode(str, Enum):
    OFF = "off"
    REPORT = "report"
    LINK = "link"
    FULL = "full"


class PartnerConfigError(ValueError):
    """The env holds a value the bridge cannot work with — the run fails and the heartbeat shows it."""


@dataclass(frozen=True)
class PartnerConfig:
    url: str
    key: str = field(repr=False)
    mode: Mode

    @property
    def enabled(self) -> bool:
        return self.mode is not Mode.OFF


def load_config(env: Mapping[str, str] | None = None) -> PartnerConfig:
    """The bridge's configuration from the env. No URL → off whatever the mode says; an unknown mode, or a mode other
    than off without a key, is an error (a typo must not silently switch the bridge off or poll without a key)."""
    env = os.environ if env is None else env
    url = (env.get(URL_ENV) or "").strip()
    key = (env.get(KEY_ENV) or "").strip()
    raw = (env.get(MODE_ENV) or Mode.OFF.value).strip().lower()
    try:
        mode = Mode(raw)
    except ValueError:
        raise PartnerConfigError(
            f"{MODE_ENV}={raw!r}: допустимо {', '.join(m.value for m in Mode)}") from None
    if not url:
        return PartnerConfig(url="", key="", mode=Mode.OFF)
    if not url.startswith("https://"):
        raise PartnerConfigError(f"{URL_ENV}: нужен адрес https://")
    if mode is not Mode.OFF and not key:
        raise PartnerConfigError(f"{KEY_ENV} не задан, а {MODE_ENV}={mode.value}")
    return PartnerConfig(url=url, key=key, mode=mode)


class FeedError(RuntimeError):
    """The feed could not be read: transport, an unexpected status or a body that is not the feed."""


class FeedUnauthorized(FeedError):
    """401 — the key is wrong or revoked: a failure (the group turns red after its silence)."""


class FeedDisabled(FeedError):
    """503 — the partner switched the feed off: a warning, not a failure."""


def fetch_feed(config: PartnerConfig, *, client: httpx.Client | None = None,
               timeout: float = TIMEOUT_SECONDS) -> dict[str, Any]:
    """GET the feed and return its JSON object (`{generated_at, projects: [...]}`), checked only for shape."""
    headers = {"Authorization": f"Bearer {config.key}", "Accept": "application/json"}
    try:
        if client is not None:
            response = client.get(config.url, headers=headers, timeout=timeout)
        else:
            response = httpx.get(config.url, headers=headers, timeout=timeout)
    except httpx.HTTPError as error:  # the message names the host, never the header
        raise FeedError(f"лента партнёра недоступна: {type(error).__name__}: {error}") from None
    if response.status_code == 401:
        raise FeedUnauthorized("лента партнёра: ключ не принят (401)")
    if response.status_code == 503:
        raise FeedDisabled("лента партнёра выключена (503)")
    if response.status_code != 200:
        raise FeedError(f"лента партнёра: ответ {response.status_code}")
    if len(response.content) > MAX_FEED_BYTES:
        raise FeedError(f"лента партнёра: ответ больше {MAX_FEED_BYTES // (1024 * 1024)} МБ")
    return parse_feed_json(response.content)


def parse_feed_json(content: bytes | str) -> dict[str, Any]:
    """The feed body (or a saved file) as a JSON object with a `projects` list; anything else is a FeedError."""
    try:
        data = json.loads(content)
    except (ValueError, UnicodeDecodeError) as error:
        raise FeedError(f"лента партнёра: не JSON ({error})") from None
    if not isinstance(data, dict) or not isinstance(data.get("projects"), list):
        raise FeedError("лента партнёра: нет списка projects")
    return data


@dataclass(frozen=True)
class PollResult:
    """One poll: what was read and what the mode let it do. `report` is the human summary (the CLI prints it)."""

    mode: Mode
    projects: int = 0
    warning: str | None = None
    report: tuple[str, ...] = ()


# SEAM (T2 `techcards/partner_feed.py` + T1 repository): feed JSON → typed projects → match against ours → plan →
# (link/full) write. Until they land the poll reads and counts the feed only, whatever the mode.
Reconcile = Callable[[dict[str, Any], Mode, datetime, "sessionmaker[Session] | None", bool], tuple[str, ...]]


def _reconcile_count_only(feed: dict[str, Any], mode: Mode, now: datetime,
                          sessions: sessionmaker[Session] | None, dry_run: bool) -> tuple[str, ...]:
    return (f"проектов в ленте: {len(feed['projects'])} (сверка ещё не подключена — T1/T2)",)


def poll(now: datetime, sessions: sessionmaker[Session] | None, *, config: PartnerConfig,
         client: httpx.Client | None = None, feed: dict[str, Any] | None = None, dry_run: bool = False,
         reconcile: Reconcile = _reconcile_count_only) -> PollResult:
    """One poll of the feed. Off → nothing (no request). 503 → a result with a warning (not raised). 401 and other feed
    errors raise. `feed` given (the CLI `--from-file`) → no request. `dry_run` → report only, nothing written."""
    if not config.enabled and feed is None:
        return PollResult(mode=Mode.OFF)
    if feed is None:
        try:
            feed = fetch_feed(config, client=client)
        except FeedDisabled as warning:
            return PollResult(mode=config.mode, warning=str(warning))
    mode = Mode.REPORT if dry_run else config.mode
    lines = reconcile(feed, mode, now, sessions, dry_run or mode is Mode.REPORT)
    return PollResult(mode=mode, projects=len(feed["projects"]), report=tuple(lines))


def partner_projects_tick(now: datetime, sessions: sessionmaker[Session], *, env: Mapping[str, str] | None = None,
                          client: httpx.Client | None = None) -> PollResult:
    """The worker's job: one poll with the server env. A config error or a feed error raises (the group's heartbeat
    records it); a 503 comes back as `PollResult.warning`."""
    return poll(now, sessions, config=load_config(env), client=client)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.workflows.partner_projects",
        description="Мост проектов партнёра: пробная сверка ленты с проектами ERP (ничего не пишет)")
    parser.add_argument("--dry-run", action="store_true", required=True,
                        help="только отчёт; запись — через воркер в режиме link/full")
    parser.add_argument("--from-file", type=Path, help="лента из файла вместо запроса (JSON как у ленты)")
    args = parser.parse_args(argv)
    from app.shared.clock import moscow_now

    feed = None
    if args.from_file is not None:
        feed = parse_feed_json(args.from_file.read_bytes())
        config = PartnerConfig(url="", key="", mode=Mode.REPORT)
    else:
        config = load_config()
        if not config.enabled:
            print(f"Мост выключен: задайте {URL_ENV}, {KEY_ENV} и {MODE_ENV} (или --from-file)", file=sys.stderr)
            return 2
    sessions = None
    database_url = os.getenv("ERP_DATABASE_URL")
    if database_url:
        from app.database import build_engine

        sessions = sessionmaker(bind=build_engine(database_url), expire_on_commit=False, class_=Session)
    try:
        result = poll(moscow_now(), sessions, config=config, feed=feed, dry_run=True)
    except FeedError as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        return 1
    if result.warning:
        print(f"Предупреждение: {result.warning}")
    for line in result.report:
        print(line)
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    raise SystemExit(main())
