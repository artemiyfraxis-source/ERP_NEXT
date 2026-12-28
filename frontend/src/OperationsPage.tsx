import { useEffect, useRef, useState } from "react";
import { failureText, operationsApi, type AuditItem, type AuditQuery, type BackgroundGroup, type BackgroundStatus, type OutboxHealth } from "./api";
import { AUDIT_MODULES, auditActorName, auditDepartmentName, auditDetails, auditEventName, auditModule, auditRows, errorSummary, eventNameSearch } from "./auditLabels";
import { DataTable, type DataColumn } from "./DataTable";
import { countLabel, formatDate, formatMoment } from "./format";
import { addDays, parseServerTime, shopToday } from "./serverTime";
import "./OperationsPage.css";
import { StatusChip } from "./StatusChip";
import type { Tone } from "./statusTone";

const EMPTY_HEALTH: OutboxHealth = { total: 0, published: 0, pending: 0, dead: 0, failures: [] };

const eventName = (event: AuditItem) => auditEventName(event.event_type, event.details);

const detailsText = (event: AuditItem) => auditDetails(event.details, event.event_type) || "—";

/** Подробности события; строки состава «было → стало» — списком по КБ: короткий открыт, длинный свёрнут. */
const ROWS_OPEN = 6;
function EventDetails({ event }: { event: AuditItem }) {
  const rows = auditRows(event.details);
  if (!rows.length) return <>{detailsText(event)}</>;
  const total = rows.reduce((sum, item) => sum + item.lines.length, 0);
  return <>{detailsText(event)}
    <details className="operations-rows" open={total <= ROWS_OPEN}>
      <summary>{countLabel(total, ["строка", "строки", "строк"])} состава: было → стало</summary>
      <dl>{rows.map((item) => <div key={item.kb}><dt>{item.kb}</dt><dd><ul>{item.lines.map((line, place) => <li key={place}>{line}</li>)}</ul></dd></div>)}</dl>
    </details></>;
}

const COLUMNS: DataColumn<AuditItem>[] = [
  { key: "at", title: "Время", value: (event) => event.occurred_at, render: (event) => formatDate(event.occurred_at) },
  {
    // Код события не выводится на экран: он в подсказке, в скрытом столбце «Объект» и в Excel.
    key: "event", title: "Событие", wrap: true, minWidth: 200, value: (event) => `${eventName(event)} ${event.event_type}`,
    render: (event) => <span className="operations-event" title={event.event_type}>{eventName(event)}</span>,
  },
  { key: "module", title: "Раздел", value: (event) => auditModule(event.event_type), filter: true },
  { key: "actor", title: "Сотрудник", value: (event) => auditActorName(event.actor), filter: true },
  { key: "department", title: "Отдел", value: (event) => auditDepartmentName(event.department), filter: true, hidden: true },
  { key: "details", title: "Подробности", wrap: true, grow: true, minWidth: 220,
    value: (event) => [detailsText(event), ...auditRows(event.details).map((item) => `${item.kb}: ${item.lines.join("; ")}`)].join(" · "),
    render: (event) => <EventDetails event={event} /> },
  { key: "object", title: "Объект", value: (event) => `${event.event_type} ${event.aggregate_id}`, hidden: true },
];

const STATUS: Record<BackgroundStatus, [label: string, tone: Tone]> = {
  ok: ["Работает", "success"],
  warn: ["Сбои", "warning"],
  red: ["Стоит", "danger"],
};

/** «3 с», «4 мин», «2 ч 05 мин» — сколько прошло. */
export function ago(seconds: number): string {
  const total = Math.max(0, Math.round(seconds));
  if (total < 60) return `${total} с`;
  const minutes = Math.floor(total / 60);
  if (minutes < 60) return `${minutes} мин`;
  return `${Math.floor(minutes / 60)} ч ${String(minutes % 60).padStart(2, "0")} мин`;
}

function runTime(ms: number): string {
  return ms < 1000 ? `${ms} мс` : `${(ms / 1000).toFixed(1).replace(".", ",")} с`;
}

function lastSuccess(group: BackgroundGroup): string {
  if (!group.success_at) return "ни разу";
  return `${formatMoment(group.success_at)} · ${ago((Date.now() - (parseServerTime(group.success_at)?.getTime() ?? Date.now())) / 1000)} назад`;
}

function BackgroundPanel({ health }: { health: OutboxHealth }) {
  const groups = health.groups ?? [];
  if (!groups.length) return null;
  const late = (health.topics ?? []).filter((topic) => topic.status === "red");
  const stopped = groups.filter((group) => group.status === "red");
  return <article className="panel operations-background" aria-label="Фоновые процессы">
    <h2>Фоновые процессы</h2>
    {(stopped.length > 0 || late.length > 0) && <div className="error-banner" role="alert">
      {stopped.length > 0 && <>Не работает: {stopped.map((group) => group.label).join(", ")}. </>}
      {late.map((topic) => `«${auditEventName(topic.topic)}» ждёт ${ago(topic.age_seconds)}`).join(", ")}
    </div>}
    <div className="operations-bg-row operations-bg-head" aria-hidden="true">
      <span>Процесс</span><span>Состояние</span><span>Последний успех</span><span>Прогон</span><span>Последняя ошибка</span>
    </div>
    {groups.map((group) => {
      const [label, tone] = STATUS[group.status];
      return <div key={group.key} className="operations-bg-row">
        <strong>{group.label}</strong>
        <span><StatusChip tone={tone}>{label}{group.failures > 0 ? ` · ${group.failures} подряд` : ""}</StatusChip></span>
        <span>{lastSuccess(group)}</span>
        <span>{group.success_at || group.failure_at ? runTime(group.duration_ms) : "—"}</span>
        <span className="operations-bg-error" title={group.error ?? undefined}>{group.error ? <>{group.failure_at ? `${formatMoment(group.failure_at)} · ` : ""}{errorSummary(group.error)}</> : "—"}</span>
      </div>;
    })}
    <p className="operations-bg-queue">
      {health.oldest_pending_seconds == null
        ? "Очередь пуста."
        : <>Дольше всех в очереди ждёт: <span className={late.length ? "tone-danger" : undefined}>{ago(health.oldest_pending_seconds)}</span>
          {" · "}{(health.topics ?? []).map((topic) => `${auditEventName(topic.topic)} — ${topic.count}`).join(", ")}</>}
    </p>
    {(health.tls_exceptions ?? []).length > 0 && <div className="warning-inline">
      Сайты поставщиков без проверки сертификата: {(health.tls_exceptions ?? []).join(", ")}
    </div>}
  </article>;
}

const PAGE = 200;
const daysAgo = (days: number) => addDays(shopToday(), -days);
const PERIODS: Array<[label: string, days: number | null]> = [["Сегодня", 0], ["7 дней", 6], ["30 дней", 29], ["Всё время", null]];
const EVENTS = ["событие", "события", "событий"] as const;

interface Filters { module: string; actor: string; q: string; from: string; to: string }

function FailuresPanel({ health, retrying, onRetry }: { health: OutboxHealth; retrying: string; onRetry: (id: string) => void }) {
  if (!health.failures.length) return null;
  return <article className="panel operations-failures"><h2>Ошибки фоновых заданий</h2>
    <div className="operations-fail-row operations-bg-head" aria-hidden="true"><span>Задание</span><span>Когда</span><span>Что случилось</span><span>Попытки</span><span /></div>
    {health.failures.map((failure) => {
      const when = failure.failed_at ?? failure.created_at;
      return <div key={failure.id} className="operations-fail-row">
        <span className="operations-fail-name"><strong>{auditEventName(failure.topic)}</strong>{failure.reference && <small className="audit-code">{failure.reference}</small>}</span>
        <span>{when ? formatMoment(when) : "—"}</span>
        <span className="operations-fail-text">{errorSummary(failure.error)}
          <details><summary>Подробнее</summary><pre>{failure.error}</pre></details></span>
        <small>{countLabel(failure.attempts, ["попытка", "попытки", "попыток"])}{failure.dead ? " · остановлено" : failure.attempts === 0 ? " · ждёт повтора" : " · будет повтор"}</small>
        {failure.dead && health.can_retry
          ? <button type="button" className="secondary small" disabled={retrying === failure.id} onClick={() => onRetry(failure.id)}>Повторить</button>
          : <span />}
      </div>;
    })}</article>;
}

export function OperationsPage() {
  const [events, setEvents] = useState<AuditItem[]>([]);
  const [total, setTotal] = useState(0);
  const [next, setNext] = useState<string | null>(null);
  const [actors, setActors] = useState<Array<{ name: string; department: string }>>([]);
  const [health, setHealth] = useState<OutboxHealth>(EMPTY_HEALTH);
  const [filters, setFilters] = useState<Filters>({ module: "", actor: "", q: "", from: daysAgo(6), to: "" });
  const [loaded, setLoaded] = useState(false);
  const [more, setMore] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [retrying, setRetrying] = useState("");
  const turn = useRef(0);

  function query(value: Filters): AuditQuery {
    const def = AUDIT_MODULES.find((item) => item.label === value.module);
    return {
      eventTypes: def?.prefixes, actor: value.actor, q: value.q, qEvents: eventNameSearch(value.q).types,
      dateFrom: value.from, dateTo: value.to, limit: PAGE,
    };
  }

  /** Первая страница под новые фильтры (и сводка фоновых заданий) — старые страницы выбрасываются. */
  async function load(value: Filters) {
    const mine = ++turn.current;
    setError("");
    setFilters(value);
    try {
      const [audit, outbox] = await Promise.all([operationsApi.audit(query(value)), operationsApi.outbox()]);
      if (mine !== turn.current) return;
      setEvents(audit.events);
      setTotal(audit.total);
      setNext(audit.next_before);
      if (audit.actors.length || !value.actor) setActors(audit.actors);
      setHealth(outbox);
    } catch (reason) {
      if (mine === turn.current) setError(reason instanceof Error ? reason.message : "Не удалось загрузить системный журнал");
    } finally {
      if (mine === turn.current) setLoaded(true);
    }
  }

  async function loadMore() {
    if (!next) return;
    const mine = ++turn.current;
    setMore(true);
    try {
      const page = await operationsApi.audit({ ...query(filters), before: next });
      if (mine !== turn.current) return;
      setEvents((rows) => [...rows, ...page.events]);
      setNext(page.next_before);
    } catch (reason) {
      if (mine === turn.current) setError(failureText(reason, "Не удалось загрузить ещё события"));
    } finally {
      setMore(false);
    }
  }

  async function retry(id: string) {
    const topic = health.failures.find((failure) => failure.id === id)?.topic ?? "";
    setRetrying(id);
    setError("");
    setNotice("");
    try {
      await operationsApi.retryOutbox(id);
      await load(filters);
      setNotice(`Задание «${auditEventName(topic)}» возвращено в очередь: воркер возьмёт его в ближайшую минуту.`);
    } catch (reason) {
      setError(failureText(reason, "Не удалось повторить задание"));
    } finally {
      setRetrying("");
    }
  }

  useEffect(() => { void load(filters); }, []);

  const nameSearch = eventNameSearch(filters.q);
  const set = (patch: Partial<Filters>) => void load({ ...filters, ...patch });
  const preset = PERIODS.find(([, days]) => days === null ? !filters.from && !filters.to : !filters.to && filters.from === daysAgo(days))?.[0];

  return <section className="page operations-page">
    <header className="page-head"><h1>Системный журнал</h1>
      <span className="page-count" title="Событий за выбранный период и отбор">{total}</span>
      <span className="operations-queue">
        Фоновые задания: выполнено {health.published} из {health.total} · в очереди {health.pending}
        {" · "}<span className={health.dead ? "tone-danger" : undefined}>остановлено {health.dead}</span>
      </span>
    </header>
    {error && <div className="error-banner" role="alert">{error}</div>}
    {notice && <div className="success-banner" role="status">{notice}</div>}
    <BackgroundPanel health={health} />
    <FailuresPanel health={health} retrying={retrying} onRetry={(id) => void retry(id)} />
    <div className="operations-filters" role="group" aria-label="Период и сотрудник">
      <div className="calendar-chips" role="group" aria-label="Период">
        {PERIODS.map(([label, days]) => <button key={label} type="button" className={`calendar-chip${preset === label ? " active" : ""}`} aria-pressed={preset === label}
          onClick={() => set({ from: days === null ? "" : daysAgo(days), to: "" })}>{label}</button>)}
      </div>
      <label>С<input type="date" value={filters.from} max={filters.to || undefined} onChange={(event) => set({ from: event.target.value })} /></label>
      <label>По<input type="date" value={filters.to} min={filters.from || undefined} onChange={(event) => set({ to: event.target.value })} /></label>
      <label>Сотрудник
        <select value={filters.actor} onChange={(event) => set({ actor: event.target.value })}>
          <option value="">Все</option>
          {actors.map((item) => <option key={item.name} value={item.name}>{auditActorName(item.name)}</option>)}
          {filters.actor && !actors.some((item) => item.name === filters.actor) && <option value={filters.actor}>{auditActorName(filters.actor)}</option>}
        </select>
      </label>
    </div>
    <div className="calendar-chips" role="group" aria-label="Раздел">
      {[{ label: "Все", prefixes: [] as string[] }, ...AUDIT_MODULES].map((item) =>
        <button key={item.label} type="button" className={`calendar-chip${(filters.module || "Все") === item.label ? " active" : ""}`}
          aria-pressed={(filters.module || "Все") === item.label} onClick={() => set({ module: item.label === "Все" ? "" : item.label })}>{item.label}</button>)}
    </div>
    {loaded && <DataTable label="Системный журнал" rows={events} columns={COLUMNS} rowKey={(event) => event.id} storageKey="operations-audit"
      exportName="Системный журнал" emptyText="Событий за этот период и отбор нет." pageSize={100000}
      countText={(count) => `Показано ${countLabel(count, EVENTS)} из ${total}${filters.from || filters.to ? " за период" : ""}`}
      searchPlaceholder="Событие, сотрудник или подробности за весь период" searchedQuery={filters.q} initialQuery={filters.q}
      onSearch={(text) => set({ q: text })} />}
    {loaded && (nameSearch.tooShort || nameSearch.truncated) && <div className="warning-inline" role="note">
      {nameSearch.tooShort ? "Введите от 3 символов для поиска по названию события: короткое слово ищется только в подробностях." : "Показаны не все совпадения по названию события: уточните слова поиска."}
    </div>}
    {!loaded && <div className="empty">Загрузка…</div>}
    {loaded && next && <div className="operations-more">
      <button type="button" className="secondary" disabled={more} onClick={() => void loadMore()}>{more ? "Загрузка…" : `Показать ещё ${Math.min(PAGE, total - events.length)}`}</button>
    </div>}
  </section>;
}
