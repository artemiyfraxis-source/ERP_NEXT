import { useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError, failureText } from "./api";
import { DataTable, type DataColumn } from "./DataTable";
import { EMPTY, formatMoment } from "./format";
import { LoadFailure, LoadSkeleton } from "./PlanLoadStates";
import { StatusChip } from "./StatusChip";
import "./plan-baseline.css";

/* «План и факт» производственного плана: «Зафиксировать базовый план» — неизменяемый снимок сроков и тиражей
   запущенных заданий; таблица — отклонения факта от последнего снимка (начато позже, закончено позже, недодано).
   Идея базового плана — PRODUCTION_PLANNER Василия (перенесено с разрешения автора). */

export interface BaselineRow {
  task_id: string;
  task_number: string;
  project: string;
  item: string;
  quantity: number;
  planned_start: string;
  planned_finish: string;
  status: string | null;
  started_at: string | null;
  finished_at: string | null;
  done_quantity: string;
  start_delay_minutes: number | null;
  finish_delay_minutes: number | null;
  late_start: boolean;
  late_finish: boolean;
  shortfall: string;
  short: boolean;
  started: boolean;
  finished: boolean;
  /** Закрыто по отгрузке: дата — отгрузка, а не конец производства; с планом не сравнивается. */
  closed_by_shipment?: boolean;
}

export interface BaselineHeader {
  id: string;
  number: number;
  created_at: string;
  created_by: string;
  skipped: number;
  tasks: number;
  outside: number;
}

export interface BaselineResult {
  tolerance_minutes: number;
  baseline: BaselineHeader | null;
  rows: BaselineRow[];
  summary?: { total: number; late_start: number; late_finish: number; short: number; on_plan: number };
}

const BASELINE_URL = "/api/production/plan/baseline";

/** Ответ без снимка или чужой формы (заглушка теста) — «не зафиксирован», а не падение экрана. */
export function readBaseline(value: unknown): BaselineResult {
  const body = (value ?? {}) as Partial<BaselineResult>;
  const header = body.baseline && typeof body.baseline === "object" && typeof body.baseline.number === "number" ? body.baseline : null;
  const rows = header && Array.isArray(body.rows) ? body.rows.filter((row) => row && typeof row.task_id === "string") : [];
  return { tolerance_minutes: Number(body.tolerance_minutes) || 60, baseline: header, rows, summary: header ? body.summary : undefined };
}

/** Опоздание словами: «на 40 мин», «на 3 ч», «на 2 дн 4 ч». */
export function delayText(minutes: number | null): string {
  if (minutes === null || minutes <= 0) return "";
  if (minutes < 60) return `на ${minutes} мин`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `на ${hours} ч`;
  const days = Math.floor(hours / 24);
  const rest = hours % 24;
  return rest ? `на ${days} дн ${rest} ч` : `на ${days} дн`;
}

/** «1 новое задание», «5 новых заданий». */
function outsideWord(count: number) {
  const rest = count % 100 >= 11 && count % 100 <= 14 ? 0 : count % 10;
  return rest === 1 ? "новое задание" : rest >= 2 && rest <= 4 ? "новых задания" : "новых заданий";
}

const deviates = (row: BaselineRow) => row.late_start || row.late_finish || row.short;

function startWord(row: BaselineRow) {
  if (!row.late_start) return "";
  return `${row.started ? "Начато позже" : "Не начато, опоздание"} ${delayText(row.start_delay_minutes)}`;
}

function finishWord(row: BaselineRow) {
  if (!row.late_finish) return "";
  return `${row.finished ? "Закончено позже" : "Не закончено, опоздание"} ${delayText(row.finish_delay_minutes)}`;
}

function DeviationMarks({ row }: { row: BaselineRow }) {
  if (row.status === "Отменено") return <StatusChip tone="danger">Отменено · недодано {row.shortfall} шт</StatusChip>;
  if (!deviates(row)) return row.closed_by_shipment ? <StatusChip tone="neutral">Закрыто по отгрузке</StatusChip> : <StatusChip tone="success">По плану</StatusChip>;
  return <span className="baseline-marks">
    {row.late_start && <StatusChip tone="warning">{startWord(row)}</StatusChip>}
    {row.late_finish && <StatusChip tone="danger">{finishWord(row)}</StatusChip>}
    {row.short && <StatusChip tone="danger">Недодано {row.shortfall} шт</StatusChip>}
    {row.closed_by_shipment && <StatusChip tone="neutral">Закрыто по отгрузке</StatusChip>}
  </span>;
}

/** Момент одной колонкой (F10: план и факт — в разных колонках); опоздавший факт — цветом отклонения. */
function Moment({ value, late = false, tone }: { value: string | null; late?: boolean; tone?: "warning" | "danger" }) {
  return value ? <span className={late ? `baseline-time is-late is-${tone}` : "baseline-time"}>{formatMoment(value)}</span> : <span className="baseline-time muted">{EMPTY}</span>;
}

const columns: DataColumn<BaselineRow>[] = [
  { key: "task", title: "Задание", value: (row) => row.task_number, render: (row) => <b>{row.task_number}</b> },
  { key: "project", title: "Проект", value: (row) => row.project, filter: true },
  { key: "item", title: "Изделие", value: (row) => row.item },
  { key: "start_plan", title: "Начало по плану", value: (row) => row.planned_start, render: (row) => <Moment value={row.planned_start} /> },
  { key: "start_fact", title: "Начато", value: (row) => row.started_at ?? "",
    render: (row) => <Moment value={row.started_at} late={row.late_start} tone="warning" /> },
  { key: "finish_plan", title: "Конец по плану", value: (row) => row.planned_finish, render: (row) => <Moment value={row.planned_finish} /> },
  { key: "finish_fact", title: "Закончено", value: (row) => row.finished_at ?? "",
    render: (row) => <Moment value={row.finished_at} late={row.late_finish} tone="danger" /> },
  { key: "quantity", title: "План, шт", numeric: true, value: (row) => row.quantity },
  { key: "done", title: "Сдано, шт", numeric: true, value: (row) => Number(row.done_quantity),
    render: (row) => <span className={row.short ? "baseline-qty is-short" : "baseline-qty"}>{row.done_quantity}</span> },
  { key: "deviation", title: "Отклонение", grow: true,
    value: (row) => row.status === "Отменено" ? "Отменено" : deviates(row) ? [startWord(row), finishWord(row), row.short ? `Недодано ${row.shortfall} шт` : ""].filter(Boolean).join(", ") : row.closed_by_shipment ? "Закрыто по отгрузке" : "По плану",
    render: (row) => <DeviationMarks row={row} /> },
];

export function PlanBaseline({ canEdit }: { canEdit: boolean }) {
  const [data, setData] = useState<BaselineResult>(() => readBaseline(null));
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState("");
  // Отказ чтения — не «не зафиксирован»: пока ответа нет, блок не предлагает фиксировать (критика 22.12, P2).
  const [failure, setFailure] = useState("");
  const [busy, setBusy] = useState(false);
  // Два быстрых щелчка до перерисовки: состояние ещё старое, а запрос уже ушёл — защита синхронная (PP-11).
  const inFlight = useRef(false);

  function load() {
    setFailure("");
    api<unknown>(BASELINE_URL)
      .then((result) => { setData(readBaseline(result)); setLoaded(true); })
      .catch((reason) => setFailure(failureText(reason, "Базовый план не загружен")));
  }

  useEffect(load, []);

  async function fix() {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setError("");
    try {
      setData(readBaseline(await api<unknown>(BASELINE_URL, { method: "POST" })));
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 409) {
        // Снимок уже сделан (другая вкладка или повтор): не ошибка — показываем актуальный.
        try { setData(readBaseline(await api<unknown>(BASELINE_URL))); } catch (again) { setError(failureText(again, "Базовый план не загружен")); }
      } else setError(failureText(reason, "Базовый план не зафиксирован"));
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  const header = data.baseline;
  const summary = useMemo(() => {
    const rows = data.rows;
    return {
      lateStart: rows.filter((row) => row.late_start).length,
      lateFinish: rows.filter((row) => row.late_finish).length,
      short: rows.filter((row) => row.short).length,
      onPlan: rows.filter((row) => !deviates(row)).length,
    };
  }, [data.rows]);

  // Всё закрыто (выполнено или отменено) и отклонений не осталось — таблица не нужна; панель с заголовком остаётся (F10):
  // одна строка о снимке и «Зафиксировать новый базовый план».
  const settled = loaded && header !== null && data.rows.every((row) => row.status !== "Запущено" && !deviates(row));
  // Короткая подпись — шапка с итогами помещается в одну строку на 1366; полное имя — для чтения с экрана и в подсказке.
  const fixName = settled ? "Зафиксировать новый план" : "Зафиксировать план";
  const fixButton = canEdit && !failure && <button type="button" className="secondary small baseline-fix" disabled={busy || !loaded} onClick={() => void fix()}
    aria-label={busy ? undefined : fixName} title={`${fixName}: снимок сроков и тиражей запущенных заданий на сейчас; прежние снимки остаются`}>
    {busy ? "Фиксирую…" : "Зафиксировать"}
  </button>;
  if (settled && header) {
    return <section className="panel plan-baseline" aria-label="План и факт">
      <div className="plan-section-head">
        <h2>План и факт</h2>
        <span className="baseline-meta">
          <span>Базовый план №{header.number} от <b>{formatMoment(header.created_at)}</b>: {header.outside > 0
            ? `задания снимка закрыты; ${header.outside} ${outsideWord(header.outside)} вне базового плана — зафиксируйте новый`
            : "все задания закрыты, отклонений нет"}</span>
        {header.outside > 0 && <span className="plan-tag soon" title="Запущены или получили сроки после фиксации — в снимке их нет">вне базового плана: {header.outside}</span>}
        </span>
        {fixButton}
      </div>
      {error && <div className="error-banner" role="alert">{error}</div>}
    </section>;
  }

  return <section className="panel plan-baseline" aria-label="План и факт">
    <div className="plan-section-head">
      <h2>План и факт</h2>
      {header && <span className="baseline-meta">
        Базовый план №{header.number} от <b>{formatMoment(header.created_at)}</b> · {header.created_by} · заданий: {header.tasks}
        {header.outside > 0 && <span className="plan-tag soon" title="Запущены или получили сроки после фиксации — в снимке их нет">вне базового плана: {header.outside}</span>}
      </span>}
      {header && data.rows.length > 0 && <span className="baseline-summary" aria-label="Итог отклонений">
        <StatusChip tone={summary.lateStart ? "warning" : "neutral"}>Начато позже: {summary.lateStart}</StatusChip>
        <StatusChip tone={summary.lateFinish ? "danger" : "neutral"}>Закончено позже: {summary.lateFinish}</StatusChip>
        <StatusChip tone={summary.short ? "danger" : "neutral"}>Недодано: {summary.short}</StatusChip>
        <StatusChip tone="success">По плану: {summary.onPlan}</StatusChip>
      </span>}
      {fixButton}
    </div>
    {error && <div className="error-banner" role="alert">{error}</div>}
    {failure ? <LoadFailure text={failure} onRetry={load} />
      : !loaded ? <LoadSkeleton />
      : !header ? <div className="empty">Базовый план не зафиксирован — {canEdit ? "нажмите «Зафиксировать», и факт заданий сравнится с этим снимком" : "его фиксирует мастер планирования"}.</div>
        : <DataTable rows={data.rows} columns={columns} rowKey={(row) => row.task_id} label="Отклонения от базового плана"
          storageKey="production:baseline" presets={[{ label: "С отклонениями", test: deviates }]} defaultPreset="С отклонениями"
          rowClassName={(row) => deviates(row) ? "baseline-row-off" : ""} exportName={`План и факт №${header.number}`}
          emptyText="Отклонений нет: задания идут по базовому плану" compactBelow={15} />}
  </section>;
}
