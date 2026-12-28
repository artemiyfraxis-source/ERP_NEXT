"""Partner project bridge, T3 (coordinator plan 04.12.2026): Vasily's ERP feed → «Проекты» / techcard kitsets.

The feed is GET <PARTNER_PROJECTS_URL> with `Authorization: Bearer <PARTNER_PROJECTS_KEY>`: 200 — the full list of open
projects every time; 401 — a bad key; 503 — the partner switched the feed off. The configuration lives only in the
server env:

- `PARTNER_PROJECTS_URL` — the feed address; none → the bridge is off;
- `PARTNER_PROJECTS_KEY` — the bearer key (never logged, never echoed in an error);
- `PARTNER_PROJECTS_MODE` — `off` (default) | `report` (read and report only) | `link` (keep a link row per partner
  project, track missing ones, adopt matched unflagged projects; no kitset is written) | `full` (also apply the
  partner composition to adopted projects and create the partner-only ones the partner has invoiced).

This module is the edge: configuration, the HTTP client, one poll (`partner_projects_tick`, the worker job group
`partner_projects`), the CLI (`python -m app.workflows.partner_projects --dry-run [--from-file feed.json]`) and
`reconcile` — the feed against our kitsets and the link rows. The rules are the techcards module's (T2
`partner_feed`: parsing, matching, missing polls, the merge; T1 `partner_link_infrastructure`: link rows and the feed
state). Never deleted, never moved to another status, ETK never regenerated, launched tasks untouched. A КБ with a history
(`kb_history`: an issued ЭТК, a task, a kit request, a reserve, moved goods) is never rewritten: the partner's change of it
becomes a question in the project card (`partner_questions`), reported and journaled, whatever the feed says.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from enum import Enum
import json
import logging
import os
from pathlib import Path
import re
import sys
import time
from typing import Any
from uuid import NAMESPACE_URL, uuid4, uuid5

import httpx
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm.exc import StaleDataError

from app.modules.production.plan import normalize_project_number
from app.workflows.kb_history import KbHistory, kb_history
from app.workflows.partner_questions import (
    Guard, QuestionMark, asked_about, breakdown, close_left, compare_questions, sync_questions,
)
from app.workflows.run_journal import record_run_changes
from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
from app.modules.shipping.infrastructure import SqlAlchemyShippingUnitOfWork
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.kitsets import (
    CalcKitset, Kitset, KitsetValidationError, KitsetVersionConflict, customer_is_placeholder, project_key,
)
from app.modules.techcards.partner_feed import (
    ADDED,
    AMBIGUOUS,
    ASSEMBLY_ADDED,
    ASSEMBLY_KEPT,
    COMPOSITION_CHANGES,
    DIVERGED,
    DROPPED,
    LINKED,
    MATCHED,
    MATCHED_SHORT,
    OURS_ONLY,
    PARTNER_ONLY,
    PER_MISSING,
    HELD_NEW,
    MOVED,
    REPLACED,
    RUN,
    SPELLING,
    MatchEntry,
    MatchReport,
    MissingPoll,
    PartnerFeed,
    PartnerFeedError,
    PartnerMerge,
    PartnerProject,
    HELD_CHANGED,
    HeldKb,
    answered_rows,
    differing_rows,
    empty_articles,
    held_new,
    match_report,
    missing_per,
    missing_poll,
    pair_assemblies,
    parse_feed,
    unknown_types,
    write_from_partner,
)
from app.modules.techcards.partner_question_infrastructure import PartnerQuestionRow
from app.modules.techcards.partner_types import map_partner_type
from app.modules.techcards.partner_link_infrastructure import PartnerFeedState, PartnerProjectLink
from app.shared.advisory_lock import lock_project_run
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow

_log = logging.getLogger(__name__)

URL_ENV = "PARTNER_PROJECTS_URL"
KEY_ENV = "PARTNER_PROJECTS_KEY"
MODE_ENV = "PARTNER_PROJECTS_MODE"
EXCLUDE_ENV = "PARTNER_PROJECTS_EXCLUDE"
# One poll per 5 minutes (plan §1); the worker thread owns the beat.
INTERVAL_SECONDS = 300.0
TIMEOUT_SECONDS = 20.0
# The full list of open projects with their compositions: a few hundred kB today; anything far larger is not the feed.
MAX_FEED_BYTES = 20 * 1024 * 1024
# The whole read, not one chunk: a feed trickling bytes must not hold the worker thread.
READ_DEADLINE_SECONDS = 60.0
# A bearer key is printable ASCII without spaces; anything else would be refused by the HTTP client with the header
# (the key) in its message.
_KEY_RE = re.compile(r"[!-~]+")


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
    # Partner projects the bridge never touches (`project_key` of each number in `PARTNER_PROJECTS_EXCLUDE`).
    exclude: frozenset[str] = frozenset()

    @property
    def enabled(self) -> bool:
        return self.mode is not Mode.OFF


def load_exclude(env: Mapping[str, str] | None = None) -> frozenset[str]:
    """`PARTNER_PROJECTS_EXCLUDE`: comma-separated partner numbers → their `project_key`s (empty by default)."""
    env = os.environ if env is None else env
    return frozenset(
        key for key in (project_key(part) for part in (env.get(EXCLUDE_ENV) or "").split(",")) if key)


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
    exclude = load_exclude(env)
    if not url:
        return PartnerConfig(url="", key="", mode=Mode.OFF, exclude=exclude)
    if not url.startswith("https://"):
        raise PartnerConfigError(f"{URL_ENV}: нужен адрес https://")
    if mode is not Mode.OFF and not key:
        raise PartnerConfigError(f"{KEY_ENV} не задан, а {MODE_ENV}={mode.value}")
    if key and not _KEY_RE.fullmatch(key):
        raise PartnerConfigError(f"{KEY_ENV}: ключ содержит недопустимые символы")
    return PartnerConfig(url=url, key=key, mode=mode, exclude=exclude)


class FeedError(RuntimeError):
    """The feed could not be read: transport, an unexpected status or a body that is not the feed."""


class FeedUnauthorized(FeedError):
    """401 — the key is wrong or revoked: a failure (the group turns red after its silence)."""


class FeedDisabled(FeedError):
    """503 — the partner switched the feed off: a warning, not a failure."""


def _scrub(text: str, key: str) -> str:
    return text.replace(key, "***") if key else text


def fetch_feed(config: PartnerConfig, *, client: httpx.Client | None = None,
               timeout: float = TIMEOUT_SECONDS) -> dict[str, Any]:
    """GET the feed and return its JSON object (`{generated_at, projects: [...]}`), checked only for shape. The body is
    streamed: refused when Content-Length or the bytes read pass `MAX_FEED_BYTES`, or the whole read passes
    `READ_DEADLINE_SECONDS`. No message ever carries the key: transport errors name their type, every text is scrubbed."""
    headers = {"Authorization": f"Bearer {config.key}", "Accept": "application/json"}
    deadline = time.monotonic() + READ_DEADLINE_SECONDS
    try:
        stream = (client.stream("GET", config.url, headers=headers, timeout=timeout) if client is not None
                  else httpx.stream("GET", config.url, headers=headers, timeout=timeout))
        with stream as response:
            if response.status_code == 401:
                raise FeedUnauthorized("лента партнёра: ключ не принят (401)")
            if response.status_code == 503:
                raise FeedDisabled("лента партнёра выключена (503)")
            if response.status_code != 200:
                raise FeedError(f"лента партнёра: ответ {response.status_code}")
            too_big = FeedError(f"лента партнёра: ответ больше {MAX_FEED_BYTES // (1024 * 1024)} МБ")
            declared = response.headers.get("Content-Length", "")
            if declared.isdigit() and int(declared) > MAX_FEED_BYTES:
                raise too_big
            body = bytearray()
            for chunk in response.iter_bytes():
                body += chunk
                if len(body) > MAX_FEED_BYTES:
                    raise too_big
                if time.monotonic() > deadline:
                    raise FeedError(f"лента партнёра: чтение дольше {int(READ_DEADLINE_SECONDS)} с")
    except FeedError:
        raise
    except Exception as error:  # noqa: BLE001 — transport, protocol or a header the client refused: the type only
        raise FeedError(_scrub(f"лента партнёра недоступна: {type(error).__name__}", config.key)) from None
    return parse_feed_json(bytes(body))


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


Reconcile = Callable[[dict[str, Any], Mode, datetime, "sessionmaker[Session] | None", bool, frozenset[str]],
                     tuple[str, ...]]

PARTNER_WHO = "ERP партнёра"
PARTNER_ACTOR = Actor(uuid5(NAMESPACE_URL, "erp-next:partner-projects"), PARTNER_WHO, "ERP")
WORKED_MEANWHILE = "КБ переписана по варианту партнёра, а работа по ней записана во время опроса или сразу после"
CHANGED_EVENT = "techcards.kitset_partner_changed"
SKIPPED_EVENT = "techcards.partner_change_skipped"
NOT_APPLIED = "Не применено: КБ с историей"
# Every `match_report` flag stops adoption and creation; its notes (another КБ set, a customer written otherwise) do
# not. A repeated article in a КБ is neither: the live feed has them, the merge keeps every copy.
_MATCHED = (MATCHED, MATCHED_SHORT, LINKED)
# Merge changes reported line by line (a person reads them; nothing here stops a merge).
_MERGE_NOTES = (
    (SPELLING, "Написание артикула"),
    (DIVERGED, "Расхождение нормы (оставлено ERP)"),
    (PER_MISSING, "Нет значения у партнёра (оставлено ERP)"),
    (AMBIGUOUS, "Написание артикула подходит к нескольким строкам (не сопоставлено)"),
    (REPLACED, "Замена — строка с ГРН убрана партнёром"),
    (ASSEMBLY_KEPT, "Первый контакт: КБ только у нас (не обнулены)"),
    (MOVED, "КБ стоит у партнёра под другим номером"),
)


def _blockers(entry: MatchEntry) -> tuple[str, ...]:
    return entry.flags


def _list(values, limit: int = 20) -> str:
    values = list(values)
    shown = ", ".join(values[:limit])
    return shown + (f" и ещё {len(values) - limit}" if len(values) > limit else "")


def _rows(count: int) -> str:
    if count % 10 == 1 and count % 100 != 11:
        return f"{count} строка"
    if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        return f"{count} строки"
    return f"{count} строк"


@dataclass(frozen=True)
class _Missing:
    poll: MissingPoll
    links: dict[str, PartnerProjectLink]  # key → the link with this poll's counters (seen ones not yet refreshed)
    state: PartnerFeedState
    status: str


def _missing(feed: PartnerFeed, links: list[PartnerProjectLink], state: PartnerFeedState | None,
             now: datetime, exclude: frozenset[str] = frozenset()) -> _Missing:
    """`missing_poll` against the stored links and feed state; the new counters and state, not written yet. An
    excluded project's link is left out (never counted, never written); the excluded ones listed this poll still
    count as seen for the feed size the guard compares."""
    seen = feed.keys
    links = [link for link in links if link.project_key not in exclude]
    result = missing_poll({link.project_key: link.missing_polls for link in links}, seen,
                          previous_size=(state.previous_size or None) if state is not None else None)
    updated: dict[str, PartnerProjectLink] = {}
    for link in links:
        count = result.counts.get(link.project_key, link.missing_polls)
        if link.project_key in seen:
            updated[link.project_key] = replace(link, last_seen_at=now, missing_polls=0, missing_since=None)
        elif count > 0:
            updated[link.project_key] = replace(link, missing_polls=count, missing_since=link.missing_since or now)
        else:
            updated[link.project_key] = link
    previous = state or PartnerFeedState()
    if result.guard == "empty":
        status = "лента пустая — пропуски не считались"
    elif result.guard == "drop":
        status = f"в ленте {len(seen)} проектов, было {previous.previous_size} — пропуски не считались"
    else:
        status = f"ок: {len(seen)} проектов"
    new_state = PartnerFeedState(
        previous_size=len(seen) if seen else previous.previous_size,
        last_poll_at=now,
        last_status=status,
        last_nonempty_at=now if seen else previous.last_nonempty_at,
    )
    return _Missing(result, updated, new_state, status)


def _type_choices(projects) -> dict[tuple[str, str], int]:
    """Partner type words written otherwise than our kind → (word, kind) → rows: the mapping the bridge chose."""
    found: dict[tuple[str, str], int] = {}
    for project in projects:
        for assembly in project.assemblies:
            for component in assembly.components:
                mapped = map_partner_type(component.type)
                if mapped.known and mapped.partner != mapped.kind:
                    found[(mapped.partner, mapped.kind)] = found.get((mapped.partner, mapped.kind), 0) + 1
    return found


def _split(feed: PartnerFeed, report: MatchReport, exclude: frozenset[str]) -> tuple[PartnerFeed, MatchReport, list[str]]:
    """The feed and the report without the excluded projects, and the excluded ones' numbers."""
    if not exclude:
        return feed, report, []
    numbers = [item.number or item.key for item in [*feed.projects, *feed.rejected] if item.key in exclude]
    kept = replace(feed, projects=tuple(item for item in feed.projects if item.key not in exclude),
                   rejected=tuple(item for item in feed.rejected if item.key not in exclude))
    entries = tuple(entry for entry in report.entries if entry.status == OURS_ONLY or entry.key not in exclude)
    return kept, MatchReport(entries), numbers


AWAITING_INVOICE = "Только у партнёра, ждут счёта (не заводим)"


def _awaits_invoice(feed: PartnerFeed, key: str) -> bool:
    """A partner-only project enters our ERP once the partner has issued its invoice (owner 08.12.2026); a rejected
    one (not parsed) is reported as before."""
    project = feed.project(key)
    return project is not None and project.invoiced_at is None


def _report_lines(feed: PartnerFeed, report: MatchReport, missing: _Missing, mode: Mode, dry_run: bool,
                  excluded: list[str], listed: int) -> list[str]:
    lines = [f"проектов в ленте: {listed}, режим «{mode.value}»" + (", без записи" if dry_run else "")]
    if excluded:
        lines.append(f"исключён: {len(excluded)} — {_list(excluded)}")
    short = [f"{entry.partner} ↔ {entry.ours}" for entry in report.matched_short]
    linked = [f"{entry.partner} ↔ {entry.ours}" for entry in report.linked
              if project_key(entry.partner) != project_key(entry.ours)]
    lines.append(f"Совпали с нашими: {len(report.matched)}" + (
        f", по связи {len(report.linked)}" if report.linked else "") + (
        f", из них по короткому номеру {len(short)}: {_list(short)}" if short else "") + (
        f"; связь при другом номере: {_list(linked)}" if linked else ""))
    ready = [entry.partner or entry.key for entry in report.partner_only if not _awaits_invoice(feed, entry.key)]
    waiting = [entry.partner or entry.key for entry in report.partner_only if _awaits_invoice(feed, entry.key)]
    lines.append(f"Только у партнёра (к заведению): {len(ready)}" + (f": {_list(ready)}" if ready else ""))
    if waiting:
        lines.append(f"{AWAITING_INVOICE}: {len(waiting)}: {_list(waiting)}")
    ours_only = [entry.ours for entry in report.ours_only]
    lines.append(f"Только у нас (не трогаем): {len(ours_only)}" + (f": {_list(ours_only)}" if ours_only else ""))
    lines.append(f"С пометками: {len(report.flagged)}")
    lines += [f"  {entry.partner or entry.ours or entry.key}: {'; '.join(entry.flags)}" for entry in report.flagged]
    if report.noted:
        lines.append(f"Замечания (не мешают): {len(report.noted)}")
        lines += [f"  {entry.partner or entry.ours or entry.key}: {'; '.join(entry.notes)}" for entry in report.noted]
    choices = _type_choices(feed.projects)
    if choices:
        lines.append("Типы партнёра → наши: " + ", ".join(
            f"«{word}» → {kind} ({_rows(count)})" for (word, kind), count in sorted(choices.items())))
    unknown = unknown_types(feed.projects)
    if unknown:
        lines.append("Типы партнёра без нашего вида (записаны как есть): " + ", ".join(
            f"«{word or '(пусто)'}» — {_rows(count)}" for word, count in sorted(unknown.items())))
    no_per = missing_per(feed.projects)
    if no_per:
        lines.append(f"Без «на 1 шт» у партнёра (записано 0): {_rows(len(no_per))} — " + _list(
            f"{number} {index} «{art}»" for number, index, art in no_per))
    no_art = empty_articles(feed.projects)
    if no_art:
        lines.append(f"Без артикула (в набор не взяты): {_rows(sum(count for _, _, count in no_art))} — " + _list(
            f"{number} {index} ×{count}" for number, index, count in no_art))
    if feed.rejected:
        lines.append(f"Не разобраны: {len(feed.rejected)}")
        lines += [f"  {item.number or '(без номера)'}: {item.reason}" for item in feed.rejected]
    result = missing.poll
    if result.guard:
        lines.append(f"Пропажи не считались: {missing.status}")
    numbers = {key: link.partner_number for key, link in missing.links.items()}
    if result.became_missing:
        lines.append(f"Пропали из ленты (опросов подряд: 3): {_list(numbers.get(key, key) for key in result.became_missing)}")
    if result.returned:
        lines.append(f"Вернулись в ленту: {_list(numbers.get(key, key) for key in result.returned)}")
    if not result.guard and not result.became_missing and not result.returned:
        lines.append("Пропажи: новых нет")
    return lines


def _audit(uow, event_type: str, project: str, now: datetime, details: dict[str, str]) -> None:
    uow.audit.add(AuditEvent(
        id=uuid4(), aggregate_id=PARTNER_ACTOR.id, event_type=event_type, actor=PARTNER_ACTOR, occurred_at=now,
        details={"project": project, **details},
    ))


def _same_kitset(left: Kitset, right: Kitset) -> bool:
    return replace(left, version=right.version, updated_at=right.updated_at, updated_by=right.updated_by) == right


def _changed_kbs(merge: PartnerMerge) -> list[str]:
    return list(dict.fromkeys(change.index for change in merge.changes if change.kind in COMPOSITION_CHANGES))


def _count(merge: PartnerMerge) -> int:
    return sum(change.kind in COMPOSITION_CHANGES for change in merge.changes)


def _summary(changes) -> str:
    return "; ".join(f"{change.index} {change.article} {change.detail}".replace("  ", " ").strip() for change in changes)[:2000]


def _held_text(held: Iterable[HeldKb]) -> str:
    return ", ".join(f"{'новая ' if item.kind == HELD_NEW else ''}{item.index} ({len(item.changes)})" for item in held)


@dataclass(frozen=True)
class _Applied:
    before: Kitset
    merge: PartnerMerge
    saved: bool
    asked: tuple[HeldKb, ...]  # the changes a person is asked about since this poll


def _apply(uow, project: PartnerProject, ours: str, now: datetime, first_contact: bool) -> _Applied | None:
    """The partner composition over our kitset, saved like a calc refresh (only when it differs). A composition change is
    audited; what the partner wants of a КБ with a history becomes a question, audited as not applied. ETK and tasks are not touched.
    None — our kitset is gone.

    The project lock first, then the card and the history of its КБ: an ЭТК issued or a task launched meanwhile either is
    seen here or waits until this transaction is over."""
    lock_project_run(uow.session, ours)
    current = uow.kitsets.get(ours)
    if current is None:
        return None
    guard = _guard(uow, current)
    merge = _merged(project, current, guard, now, first_contact)
    saved = not _same_kitset(merge.kitset, current)
    if saved:
        # Only over the version the merge was computed from: a ГРН a person bound meanwhile is never overwritten
        # (`KitsetVersionConflict` — the project is retried on the next poll).
        uow.kitsets.save(merge.kitset, expected_version=current.version)
        # Тираж из ленты партнёра — запись «было → стало» в журнале проекта, в этой же транзакции (ревью #1343, B2).
        record_run_changes(uow, current, merge.kitset, reason=f"из ERP партнёра, проект {project.number}",
                           who=PARTNER_WHO, now=now)
    if merge.changed:
        _audit(uow, CHANGED_EVENT, current.project, now, {
            "partner": project.number, "version": project.version, "kbs": ", ".join(_changed_kbs(merge)),
            "changes": str(_count(merge)),
            "summary": _summary(change for change in merge.changes if change.kind in COMPOSITION_CHANGES),
        })
    return _Applied(current, merge, saved, _ask(uow, project, current, now, merge.held, guard))


def _guard(uow, kitset: Kitset, marks: Iterable[QuestionMark] | None = None) -> Guard:
    if marks is None:
        marks = uow.partner_questions.marks([kitset.project]).get(project_key(kitset.project), ())
    return Guard(kb_history(uow.session, kitset.project, kitset), tuple(marks))


def _merged(project: PartnerProject, kitset: Kitset, guard: Guard, now: datetime, first_contact: bool = False) -> PartnerMerge:
    return write_from_partner(project, kitset, who=PARTNER_WHO, now=now, first_contact=first_contact, protected=guard.protects,
                              taken=guard.takes, floor=guard.history.made)


def _ask(uow, project: PartnerProject, kitset: Kitset, now: datetime, held: tuple[HeldKb, ...], guard: Guard,
         ) -> tuple[HeldKb, ...]:
    asked = sync_questions(uow, project, kitset, held, guard, now)
    if asked:
        _audit_held(uow, project, kitset.project, now, asked, guard, kitset)
    return asked


def _held_now(uow, project: PartnerProject, kitset: Kitset, marks: Iterable[QuestionMark], now: datetime,
              ) -> tuple[tuple[HeldKb, ...], Guard] | None:
    """The difference of a partner version that has already gone over the card: a КБ worked on since, a card edited since.
    None — nothing to ask or to close. A card without a difference is not read further: that is most of them."""
    marks = tuple(marks)
    everything = write_from_partner(project, kitset, who=PARTNER_WHO, now=now, protected=lambda index: True,
                                    taken=lambda index: True).held
    # An open question is looked at every time: its КБ may have left the order, the project may have been cancelled.
    if not any(compare_questions(everything, marks)) and all(mark.decision is not None for mark in marks):
        return None
    guard = _guard(uow, kitset, marks)
    held = _merged(project, kitset, guard, now).held
    return (held, guard) if any(compare_questions(asked_about(uow, kitset, held), marks)) else None


def _ask_again(uow, project: PartnerProject, kitset: Kitset, marks: Iterable[QuestionMark], now: datetime,
               ) -> tuple[HeldKb, ...]:
    """Every poll, whatever version is applied. The card and the questions read before the poll tell whether there is
    anything to do; the project lock is taken only then, and everything is read again under it."""
    if _held_now(uow, project, kitset, marks, now) is None:
        return ()
    lock_project_run(uow.session, kitset.project)
    current = uow.kitsets.get(kitset.project)
    if current is None:
        return ()
    found = _held_now(uow, project, current,
                      uow.partner_questions.marks([current.project]).get(project_key(current.project), ()), now)
    return () if found is None else _ask(uow, project, current, now, *found)


def _audit_held(uow, project: PartnerProject, ours: str, now: datetime, held: tuple[HeldKb, ...],
                guard: Guard, kitset: Kitset | None = None) -> None:
    _audit(uow, SKIPPED_EVENT, ours, now, {
        "partner": project.number, "version": project.version, "flag": NOT_APPLIED,
        "kbs": _held_text(held), "changes": str(sum(len(item.changes) for item in held)),
        "why": "; ".join(f"{item.index}: {guard.why(item, kitset)}" for item in held)[:2000],
        "summary": _summary(change for item in held for change in item.changes),
    })


def _log_held(project: str, held: tuple[HeldKb, ...]) -> None:
    """The worker keeps no poll report: this line is what the server says about a change that was not applied."""
    _log.warning("%s: %s — КБ %d: %s", NOT_APPLIED, project, len(held), _held_text(held))


def _rewritten(before: Kitset, after: Kitset) -> tuple[str, ...]:
    """КБ whose name, run or rows a merge has changed; the partner's values noted next to ours are no change."""
    old = {item.index: item for item in before.assemblies}
    return tuple(item.index for item in after.assemblies if (was := old.get(item.index)) is None
                 or (was.name, was.run) != (item.name, item.run) or differing_rows(was, item))


def _log_worked_meanwhile(rewritten: Iterable[tuple[Kitset, tuple[str, ...]]], sessions: sessionmaker[Session]) -> None:
    """After the poll's commit and before anything it queues (a reserve of ours is a history too). None of these КБ had a
    history when the merge read it; a kit request typed by hand or a purchase takes no project lock and may be committed
    in between. Read with the card as it was: a purchase is told by the articles the КБ had. Only said, nothing is written."""
    for before, kbs in rewritten:
        try:
            with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
                history = kb_history(uow.session, before.project, before)
        except Exception:  # noqa: BLE001 — a line in the log never stops the poll
            _log.exception("partner project %s: check after the merge failed", before.project)
            continue
        late = [f"{index} ({history.why(index)})" for index in kbs if history.has(index)]
        if late:
            _log.warning("%s: %s — %s", WORKED_MEANWHILE, before.project, ", ".join(late))


def _held_by_history(uow, project: PartnerProject) -> tuple[tuple[HeldKb, ...], KbHistory]:
    """The КБ of a partner-only project that already have work here: its card was deleted, the work was not."""
    history = kb_history(uow.session, project.number)
    return tuple(held_new(item) for item in project.assemblies if history.has(item.index)), history


def _creation_held(project: PartnerProject, now: datetime, sessions: sessionmaker[Session]) -> tuple[HeldKb, ...]:
    """Not created over work of the same number and КБ. Told once per partner version: the project stays partner-only, so
    every poll comes here again."""
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        lock_project_run(uow.session, project.number)
        held, history = _held_by_history(uow, project)
        if not held:
            return ()
        told = uow.session.scalars(select(AuditEventRow.details).where(AuditEventRow.event_type == SKIPPED_EVENT))
        if not any(details.get("project") == project.number and details.get("version") == project.version for details in told):
            _audit_held(uow, project, project.number, now, held, Guard(history))
            uow.commit()
            _log_held(project.number, held)
    return held


def _first_contact_preview(report: MatchReport, feed: PartnerFeed, ours: list[Kitset],
                           links: list[PartnerProjectLink], sessions: sessionmaker[Session] | None,
                           now: datetime) -> list[str]:
    """What full mode would do on first contact (nothing written): the rows of ours it would zero. Only
    matched projects without a flag whose partner composition was never applied."""
    applied = {link.project_key for link in links if link.last_applied_version is not None}
    kitsets = {kitset.project: kitset for kitset in ours}
    todo = [
        (feed.project(entry.key), kitsets[entry.ours]) for entry in report.matched
        if not entry.flags and entry.key not in applied and entry.ours in kitsets and feed.project(entry.key)
    ]
    if not todo:
        return []
    histories: dict[str, KbHistory] = {}
    if sessions is not None:
        with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
            histories = {kitset.project: kb_history(uow.session, kitset.project, kitset) for _, kitset in todo}
    zeroed = []
    for project, kitset in todo:
        history = histories.get(kitset.project)
        merge = write_from_partner(project, kitset, who=PARTNER_WHO, now=now, first_contact=True,
                                   protected=history.has if history is not None else None,
                                   taken=history.has if history is not None else None)
        for change in merge.changes:
            if change.kind in (DROPPED, REPLACED):
                zeroed.append(f"{kitset.project} {change.index} {change.article}")
    return [f"Первый контакт (так сделает full): обнулится строк — {len(zeroed)}" + (
        f": {_list(zeroed, 50)}" if zeroed else "")]


def _answered(uow, project: PartnerProject, kitset: Kitset, guard: Guard, held: Iterable[HeldKb]) -> list[int]:
    """Per КБ nobody is asked about: rows whose number of ours stands against his one stored with the row."""
    asked = {item.index for item in held}
    pairs = pair_assemblies(kitset.assemblies, project.assemblies)
    counts = {item.index: answered_rows(item, project.assemblies[pairs[place]], guard.history.made(item.index))
              for place, item in enumerate(kitset.assemblies)
              if place in pairs and item.index not in asked and guard.protects(item.index)}
    quiet = [HeldKb(index, HELD_CHANGED, None, ()) for index, count in counts.items() if count]
    return [counts[item.index] for item in asked_about(uow, kitset, quiet)]  # not of a cancelled project or a КБ off the order


def _not_applied_preview(report: MatchReport, feed: PartnerFeed, ours: list[Kitset],
                         sessions: sessionmaker[Session] | None, now: datetime) -> list[str]:
    """What the poll would ask about and nobody has decided yet, open questions included — and in one line how many new
    questions would open and how many of these differences already stand as open questions. As after the first contact: a
    КБ only ours is asked about by the poll after it. Nothing is written; a database without the table yet (the image is
    newer than the base) has no questions."""
    if sessions is None:
        return []
    kitsets = {kitset.project: kitset for kitset in ours}
    found, asked, projects, answered, open_now = [], [], 0, [], []
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        marks = uow.partner_questions.marks() if inspect(uow.session.connection()).has_table(PartnerQuestionRow.__tablename__) else {}
        for entry in report.entries:
            project, kitset = feed.project(entry.key), kitsets.get(entry.ours)
            if project is None or entry.flags:
                continue
            if kitset is not None:
                mine = marks.get(project_key(kitset.project), ())
                guard = _guard(uow, kitset, mine)
                merged = _merged(project, kitset, guard, now)
                answered += _answered(uow, project, kitset, guard, merged.held)
                held = asked_about(uow, kitset, merged.held)
                fresh = compare_questions(held, mine)[1]
                asked += fresh
                projects += bool(fresh)
                held = compare_questions(held, [mark for mark in mine if mark.decision is not None])[1]
                if len(held) > len(fresh):  # undecided and not new: the same question is open
                    open_now.append(len(held) - len(fresh))
            elif entry.status == PARTNER_ONLY and project.invoiced_at is not None:
                held = _held_by_history(uow, project)[0]
            else:
                continue
            if held:
                found.append(f"{entry.ours or entry.partner} — {_held_text(held)}")
    return [f"Вопросов встанет: {len(asked)} по {projects} проектам; "
            f"уже открыто, ждут решения: {sum(open_now)} по {len(open_now)} проектам", f"  {breakdown(asked)}",
            f"Не спросим: наше число отличается от партнёрского у строки — строк {sum(answered)}, КБ {len(answered)}",
            *([f"{NOT_APPLIED}, проектов {len(found)}:", *(f"  {text}" for text in found)] if found else [])]


CREATED, CREATED_PARTLY, NOT_CREATED = "created", "created_partly", "not_created"


_STRAIGHT_QUOTES = re.compile(r'"([^"]*)"')


def guillemets(text: str) -> str:
    """The ERP writes names in «ёлочках»: a pair of straight double quotes from the partner becomes «…» (an unpaired
    one stays as written). New records only: stored names are never rewritten here (PRJ-26)."""
    return _STRAIGHT_QUOTES.sub(r"«\1»", text)


def _create(project: PartnerProject, now: datetime, sessions: sessionmaker[Session]) -> tuple[str, list[str]]:
    """A partner-only project through the calc path: `load_kitset` registers it, queues shipping and the names.

    `CREATED_PARTLY` — the kitset is committed but the production lock was busy for the registry or the deadline
    (`ResourcesBusy` comes only after that commit): the link stays without `last_applied_version`, so the next poll
    merges it once more and finishes the registry and the deadline then."""
    from app.modules.production.resource_claims import ResourcesBusy
    from app.workflows.kitset_names import KitsetNameQueue
    from app.workflows.project_kitset import KitsetAlreadyExists, LoadKitsetCommand, load_kitset, project_deadline

    kitset = write_from_partner(project, None, who=PARTNER_WHO, now=now).kitset
    data = CalcKitset(project=kitset.project, customer=guillemets(kitset.customer), calc_source=kitset.calc_source,
                      assemblies=kitset.assemblies)
    production = lambda: SqlAlchemyProductionUnitOfWork(sessions)  # noqa: E731
    deadline = project.deadline
    try:
        # A date the plan already holds for this number (an earlier registry import, a person) is never replaced.
        if deadline is not None and project_deadline(project.number, production) is not None:
            deadline = None
        result = load_kitset(
            LoadKitsetCommand(data=data, number=project.number, deadline=deadline, ship={},
                              actor=PARTNER_ACTOR, now=now, create_only=True),
            lambda: SqlAlchemyTechcardsUnitOfWork(sessions), production,
            lambda: SqlAlchemyShippingUnitOfWork(sessions), KitsetNameQueue(sessions).enqueue,
        )
    except KitsetAlreadyExists:
        # A person loaded it from a calc since the poll read the kitsets: never overwritten, matched next poll.
        return NOT_CREATED, [f"  {project.number}: уже заведён — сверится на следующем опросе"]
    except KitsetValidationError as error:
        return NOT_CREATED, [f"  проект {project.number}: не записан — {error}"]
    except ResourcesBusy:
        return CREATED_PARTLY, [f"  {project.number}: создан, реестр и дедлайн — на следующем опросе (производство занято)"]
    except Exception as error:  # noqa: BLE001 — one project never stops the poll
        _log.exception("partner project %s: create failed", project.number)
        return NOT_CREATED, [f"  проект {project.number}: не записан — {type(error).__name__}"]
    notes = [f"  {project.number}: {label} — {text}" for label, text in (
        ("реестр", result.erp_error), ("отгрузка", result.ship_error), ("дедлайн", result.deadline_error)) if text]
    return CREATED, notes


def _queue_shipping(kitsets: list[Kitset], now: datetime, sessions: sessionmaker[Session]) -> list[str]:
    from app.workflows.project_kitset import queue_kitset_shipping

    notes = []
    for kitset in kitsets:
        try:
            queue_kitset_shipping(kitset, PARTNER_ACTOR, now, lambda: SqlAlchemyShippingUnitOfWork(sessions))
        except Exception as error:  # noqa: BLE001 — the queue never undoes the composition, as in load_kitset
            notes.append(f"  {kitset.project}: отгрузка — {error}")
    return notes


def _unnamed_rows_added(merge: PartnerMerge) -> bool:
    """The merge added rows (or a КБ) and the kitset has a row without a name: the names queue fills it from the links,
    as after a calc load."""
    if not any(change.kind in (ADDED, ASSEMBLY_ADDED) for change in merge.changes):
        return False
    return any(not row.name.strip() for assembly in merge.kitset.assemblies for row in assembly.components)


def _enqueue_names(projects: list[str], sessions: sessionmaker[Session]) -> list[str]:
    from app.workflows.kitset_names import KitsetNameQueue

    notes = []
    for project in projects:
        try:
            KitsetNameQueue(sessions).enqueue(project)
        except Exception as error:  # noqa: BLE001 — the names queue never undoes the composition, as in load_kitset
            notes.append(f"  {project}: очередь наименований — {type(error).__name__}")
    return notes


def _register(kitsets: list[Kitset], now: datetime, sessions: sessionmaker[Session]) -> list[str]:
    """`register_project` (idempotent) after a first merge. Never fails the poll: errors become report lines."""
    from app.workflows.project_kitset import register_project

    notes = []
    for kitset in kitsets:
        try:
            register_project(kitset, PARTNER_ACTOR, now, lambda: SqlAlchemyProductionUnitOfWork(sessions))
        except Exception as error:  # noqa: BLE001 — one project never stops the poll
            _log.exception("partner project %s: registry failed", kitset.project)
            notes.append(f"  {kitset.project}: реестр — {type(error).__name__}")
    return notes


def _lock_order(project: str) -> str:
    """The key `lock_project_run` locks a project under: loops that may lock several projects in one transaction walk
    them in this order, as plan reflows, shipping and `rename_project` do — never a lock-order deadlock."""
    return normalize_project_number(project)


def _fill_deadlines(deadlines: list[tuple[str, date]], now: datetime,
                    sessions: sessionmaker[Session]) -> tuple[list[str], list[str]]:
    """The partner's deadline for a project of ours without one — the calc load's path (a «ДЛ» plan event). A deadline
    of ours (typed by a person or set earlier) is never written over. Never fails the poll: (report lines, errors)."""
    if not deadlines:
        return [], []
    from app.modules.production.plan_application import AddPlanEventCommand, add_plan_event
    from app.workflows.project_kitset import project_deadline

    factory = lambda: SqlAlchemyProductionUnitOfWork(sessions)  # noqa: E731
    notes, filled = [], []
    for project, deadline in deadlines:
        try:
            if project_deadline(project, factory) is not None:
                continue
            add_plan_event(AddPlanEventCommand(
                project=project, kind="deadline", blocker="", text="из ERP партнёра", deadline=deadline,
                known_projects=(project,), actor=PARTNER_ACTOR, now=now,
            ), factory())
            filled.append(f"{project} — {deadline.strftime('%d.%m.%Y')}")
        except Exception as error:  # noqa: BLE001 — one project never stops the poll
            _log.exception("partner project %s: deadline failed", project)
            notes.append(f"  {project}: дедлайн — {type(error).__name__}")
    return ([f"Дедлайн из ERP партнёра (у нас не было): {_list(filled)}"] if filled else []), notes


def _resync_reserves(projects: list[str], now: datetime, sessions: sessionmaker[Session]) -> list[str]:
    """After the commit, as the calc load API does after `load_kitset`: the rows holding a ГРН reserve follow the
    stored kitset (a zeroed row releases, a changed run re-counts). Never fails the poll: errors become report lines."""
    if not projects:
        return []
    from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
    from app.workflows import kitset_reserve as reserve_flow
    from app.workflows.instrument_catalog import SqlAlchemyInstrumentReferencesUnitOfWork
    from app.workflows.project_kitset import material_units, reference_records

    units = material_units(reference_records(lambda: SqlAlchemyInstrumentReferencesUnitOfWork(sessions)))
    notes = []
    for project in projects:
        error = reserve_flow.resync_project(
            project, PARTNER_ACTOR, now, lambda: SqlAlchemyTechcardsUnitOfWork(sessions),
            lambda: SqlAlchemyFulfillmentUnitOfWork(sessions), reference_units=units,
        )
        if error:
            notes.append(f"  {project}: резервы — {error}")
    return notes


def reconcile(feed_json: dict[str, Any], mode: Mode, now: datetime, sessions: sessionmaker[Session] | None,
              dry_run: bool, exclude: frozenset[str] = frozenset()) -> tuple[str, ...]:
    """One poll's feed against our kitsets and the link rows; the report lines (Russian).

    report / dry run — nothing written. link — link rows for every parsed project, the missing counters and the feed
    state, matched projects without a blocking flag adopted. full — also: an adopted project whose partner version
    moved gets the partner composition (`write_from_partner`, a person's values kept, saved like a calc refresh; an
    audit event when the composition changed; a КБ with a history is left as it is, with an audit event of its own); a
    partner-only project without a flag and with the partner's invoice (`invoiced_at`;
    owner 08.12.2026 — no invoice, not ours yet) is created through `load_kitset`. The link rows, the feed state and
    the merges are one techcards transaction; a creation commits through `load_kitset` before it (its project is adopted in that transaction, a failure there is healed by the next poll).

    A link wins over the number: a partner project whose link names our kitset (`our_project_key`) matches it after a
    rename too; adoption and creation store that key. The first merge of a project (`last_applied_version` None) never
    zeroes our КБ the partner does not list. `exclude` (keys) — never touched in any mode: no link, no counting, no
    merge, no creation; reported as «исключён» and counted as listed for the missing guard."""
    feed = parse_feed(feed_json)
    ours: list[Kitset] = []
    links: list[PartnerProjectLink] = []
    state: PartnerFeedState | None = None
    if sessions is not None:
        with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
            ours, links, state = uow.kitsets.list(), uow.partner_projects.list(), uow.partner_feed_state.get()
    our_keys = {link.project_key: link.our_project_key for link in links if link.our_project_key}
    full_feed, listed = feed, len(feed.keys)
    report = match_report(feed, ours, links=our_keys)
    feed, report, excluded = _split(feed, report, exclude)
    writes = sessions is not None and not dry_run and mode in (Mode.LINK, Mode.FULL)
    if not writes:
        lines = _report_lines(feed, report, _missing(full_feed, links, state, now, exclude), mode, True, excluded, listed)
        lines += _first_contact_preview(report, feed, ours, links, sessions, now)
        if dry_run:  # a person asked: the worker would compare every project every poll and drop the answer
            lines += _not_applied_preview(report, feed, ours, sessions, now)
        return tuple(lines)

    entries = {entry.key: entry for entry in report.entries}
    kitsets = {kitset.project: kitset for kitset in ours}
    outcome: list[str] = []
    created: set[str] = set()
    unfinished: set[str] = set()  # created, the registry / deadline left for the next poll's merge
    # Projects in lock order (`_lock_order` of our project, else the partner's number): the write transaction below
    # takes a project lock per saved card and holds them all to its commit.
    ordered = sorted(feed.projects, key=lambda item: _lock_order(entries[item.key].ours or item.number))
    if mode is Mode.FULL:
        for project in ordered:
            entry = entries[project.key]
            if entry.status != PARTNER_ONLY or _blockers(entry):
                continue
            if project.invoiced_at is None:
                continue  # no invoice yet: reported under AWAITING_INVOICE, created by the poll that sees it
            if customer_is_placeholder(project.customer):
                outcome.append(f"  {project.number}: не заведён — у партнёра не указан заказчик")
                continue
            try:
                held = _creation_held(project, now, sessions)
            except Exception as error:  # noqa: BLE001 — one project never stops the poll; not known to be free — not created
                _log.exception("partner project %s: work history failed", project.number)
                outcome.append(f"  проект {project.number}: не заведён — {type(error).__name__}")
                continue
            if held:
                outcome.append(f"  {project.number}: не заведён — по этим КБ у нас уже есть работа: {_held_text(held)}")
                continue
            status, notes = _create(project, now, sessions)
            outcome += notes
            if status != NOT_CREATED:
                created.add(project.key)
            if status == CREATED_PARTLY:
                unfinished.add(project.key)

    adopted, applied, asked, ship, names = [], [], [], [], []
    rewritten: list[tuple[Kitset, tuple[str, ...]]] = []
    merge_notes: dict[str, list[str]] = {kind: [] for kind, _ in _MERGE_NOTES}
    deadlines: list[tuple[str, date]] = []
    register: list[Kitset] = []
    resync = [feed.project(key).number for key in created]
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        standing = uow.partner_questions.marks() if mode is Mode.FULL else {}
        missing = _missing(full_feed, uow.partner_projects.list(), uow.partner_feed_state.get(), now, exclude)
        for project in ordered:
            entry = entries[project.key]
            link = missing.links.get(project.key)
            if link is None:
                link = PartnerProjectLink(
                    project_key=project.key, partner_number=project.number, version=project.version,
                    stage=project.stage, invoiced_at=project.invoiced_at, paid_at=project.paid_at, last_seen_at=now,
                    created_at=now, updated_at=now,
                )
            link = replace(link, partner_number=project.number, version=project.version, stage=project.stage,
                           invoiced_at=project.invoiced_at, paid_at=project.paid_at, last_seen_at=now, updated_at=now)
            matched = entry.status in _MATCHED and not _blockers(entry)
            if project.key in created:
                link = replace(link, adopted_at=link.adopted_at or now, our_project_key=link.our_project_key or project.key,
                               last_applied_version=None if project.key in unfinished else project.version)
                adopted.append(project.number)
            elif matched:
                if link.adopted_at is None or not link.our_project_key:
                    if link.adopted_at is None:
                        adopted.append(project.number)
                    link = replace(link, adopted_at=link.adopted_at or now, our_project_key=project_key(entry.ours))
                if mode is Mode.FULL and link.last_applied_version != project.version:
                    try:
                        # One project's failure rolls back only its own savepoint; the poll and the links go on.
                        with uow.session.begin_nested():
                            applied_now = _apply(uow, project, entry.ours, now,
                                                 first_contact=link.last_applied_version is None)
                    except (KitsetVersionConflict, StaleDataError):
                        # A person saved the card after the merge read it: nothing of this project is written (no
                        # kitset, no audit, no `last_applied_version`, no reserve resync); the next poll retries.
                        outcome.append(f"  проект {project.number}: изменён во время сверки, повтор в следующем опросе")
                        applied_now = None
                        failed = True
                    except Exception as error:  # noqa: BLE001
                        _log.exception("partner project %s: merge failed", project.number)
                        outcome.append(f"  проект {project.number}: не записан — {type(error).__name__}")
                        applied_now = None
                        failed = True
                    else:
                        failed = False
                    if applied_now is not None:
                        merge, saved = applied_now.merge, applied_now.saved
                        for change in merge.changes:
                            if change.kind in merge_notes:
                                merge_notes[change.kind].append(
                                    " ".join(part for part in (merge.kitset.project, change.index, change.article)
                                             if part) + f": {change.detail}")
                        if saved:
                            resync.append(merge.kitset.project)
                            if kbs := _rewritten(applied_now.before, merge.kitset):
                                rewritten.append((applied_now.before, kbs))
                        if applied_now.asked:
                            asked.append((merge.kitset.project, applied_now.asked))
                        if merge.changed:
                            applied.append(f"{merge.kitset.project} ({_count(merge)})")
                            if any(change.kind in (ASSEMBLY_ADDED, RUN) for change in merge.changes):
                                ship.append(merge.kitset)
                            if _unnamed_rows_added(merge):
                                names.append(merge.kitset.project)
                    if not failed:
                        if link.last_applied_version is None and applied_now is not None:
                            # The first merge finishes what `load_kitset` does after its commit (a creation the busy
                            # production lock stopped there): the plan registry, the shipping queue and the names
                            # queue — each idempotent, a project that already has them is left as it is.
                            first = applied_now.merge.kitset
                            register.append(first)
                            if all(item.project != first.project for item in ship):
                                ship.append(first)
                            if first.project not in names and any(
                                    not row.name.strip() for assembly in first.assemblies for row in assembly.components):
                                names.append(first.project)
                        # The partner's version as it is, also when КБ with a history were left out of it: the release
                        # before this rule compares by it, and after a rollback nothing skipped is applied by itself.
                        link = replace(link, last_applied_version=project.version)
                        if project.deadline is not None and applied_now is not None:
                            deadlines.append((applied_now.merge.kitset.project, project.deadline))
                elif mode is Mode.FULL and entry.ours in kitsets:
                    try:
                        with uow.session.begin_nested():
                            again = _ask_again(uow, project, kitsets[entry.ours],
                                               standing.get(project_key(entry.ours), ()), now)
                    except Exception as error:  # noqa: BLE001 — one project never stops the poll; asked on the next one
                        _log.exception("partner project %s: questions failed", project.number)
                        outcome.append(f"  проект {project.number}: вопросы — {type(error).__name__}")
                    else:
                        if again:
                            asked.append((entry.ours, again))
            uow.partner_projects.put(link)
        # Rejected projects carry no version: only a link they already have is refreshed (seen, not missing).
        for key, link in missing.links.items():
            if feed.project(key) is None:
                uow.partner_projects.put(link)
        uow.partner_feed_state.put(missing.state)
        if mode is Mode.FULL:
            uow.partner_projects.flush()
            closed = close_left(uow, standing, exclude, now)
            if closed:
                outcome.append(f"  вопросы закрыты — проекта нет в ленте: {_list(closed)}")
        uow.commit()
    _log_worked_meanwhile(rewritten, sessions)
    for name, kbs in asked:
        _log_held(name, kbs)

    lines = _report_lines(feed, report, missing, mode, False, excluded, listed)
    if mode is Mode.LINK:
        lines += _first_contact_preview(report, feed, ours, links, sessions, now)
    lines.append(f"Связей с проектами партнёра: {len(feed.projects)}; взято на ведение сейчас: {len(adopted)}" + (
        f" ({_list(adopted)})" if adopted else ""))
    if mode is Mode.FULL:
        lines.append(f"Заведены из ленты: {len(created)}" + (
            f" ({_list(feed.project(key).number for key in sorted(created))})" if created else ""))
        lines.append(f"Состав обновлён партнёром: {len(applied)}" + (f" — {_list(applied)}" if applied else ""))
        if asked:
            lines.append(f"{NOT_APPLIED}: " + _list(f"{name} — {_held_text(kbs)}" for name, kbs in asked))
        for kind, title in _MERGE_NOTES:
            if merge_notes[kind]:
                lines.append(f"{title}: {len(merge_notes[kind])}")
                lines += [f"  {text}" for text in merge_notes[kind][:50]]
                if len(merge_notes[kind]) > 50:
                    lines.append(f"  … и ещё {len(merge_notes[kind]) - 50}")
        # Each of these is one transaction per project; still walked in lock order.
        ship.sort(key=lambda kitset: _lock_order(kitset.project))
        resync.sort(key=_lock_order)
        register.sort(key=lambda kitset: _lock_order(kitset.project))
        deadlines.sort(key=lambda item: _lock_order(item[0]))
        names.sort(key=_lock_order)
        outcome += _queue_shipping(ship, now, sessions)
        outcome += _resync_reserves(resync, now, sessions)
        outcome += _register(register, now, sessions)
        filled, failed_deadlines = _fill_deadlines(deadlines, now, sessions)
        lines += filled
        outcome += failed_deadlines
        outcome += _enqueue_names(names, sessions)
    if outcome:
        lines.append("Не всё прошло:")
        lines += outcome
    return tuple(lines)


def poll(now: datetime, sessions: sessionmaker[Session] | None, *, config: PartnerConfig,
         client: httpx.Client | None = None, feed: dict[str, Any] | None = None, dry_run: bool = False,
         reconcile: Reconcile = reconcile) -> PollResult:
    """One poll of the feed. Off → nothing (no request). 503 → a result with a warning (not raised). 401, other feed
    errors and an unreadable feed (`PartnerFeedError`) raise. `feed` given (the CLI `--from-file`) → no request. `dry_run` → report only, nothing written."""
    if not config.enabled and feed is None:
        return PollResult(mode=Mode.OFF)
    if feed is None:
        try:
            feed = fetch_feed(config, client=client)
        except FeedDisabled as warning:
            return PollResult(mode=config.mode, warning=str(warning))
    mode = Mode.REPORT if dry_run else config.mode
    lines = reconcile(feed, mode, now, sessions, dry_run, config.exclude)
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
    from app.shared.clock import shop_now

    feed = None
    if args.from_file is not None:
        feed = parse_feed_json(args.from_file.read_bytes())
        config = PartnerConfig(url="", key="", mode=Mode.REPORT, exclude=load_exclude())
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
        result = poll(shop_now(), sessions, config=config, feed=feed, dry_run=True)
    except (FeedError, PartnerFeedError) as error:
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
