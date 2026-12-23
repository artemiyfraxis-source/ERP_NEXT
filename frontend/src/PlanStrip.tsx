import type { ProductionPlanRow, ShopWorkload } from "./api";
import { formatDayMonth, formatNumber } from "./format";
import { EXCEPTIONS, matchesException, weekLoad, type ExceptionKind, type Forecast } from "./planExceptions";
import "./productionPlan.css";

/** Полоса над листом плана (P3): сколько проектов требуют решения и загрузка недели. Число — отбор строк листа;
 *  загрузка открывает вкладку «Загрузка». Прогноз не пришёл — его числа не показаны нулями, а названы. */
export function PlanExceptionsStrip({ rows, today, forecast, workload, workloadError, quiet = false, onRetry, picked, onPick, onOpenLoad, total }: {
  /** Открытые проекты листа, которые проходят поиск: число равно строкам, что откроет нажатие. */
  rows: ProductionPlanRow[];
  today: string;
  forecast: Forecast;
  /** undefined — прогноза у этого пользователя нет (без доступа к «Ресурсному планированию»); null — ещё не пришёл. */
  workload: ShopWorkload | null | undefined;
  workloadError: string;
  /** Отказ уже назван в самом листе — вторую такую же строку не показываем. */
  quiet?: boolean;
  onRetry: () => void;
  picked: ExceptionKind | null;
  onPick: (kind: ExceptionKind | null) => void;
  onOpenLoad: () => void;
  total: number;
}) {
  const load = weekLoad(workload ?? null);
  const unread = !workload;
  return <div className="plp-strip" role="group" aria-label="Требуют решения">
    {EXCEPTIONS.filter(({ kind }) => kind !== "late" || workload !== undefined).map(({ kind, label, hint }) => {
      const unknown = kind === "late" && unread;
      const count = rows.filter((row) => matchesException(row, kind, today, forecast)).length;
      const on = picked === kind;
      return <button key={kind} type="button" className={`plp-ex${on ? " on" : ""}`} data-tone={unknown || !count ? "none" : kind === "overdue" || kind === "late" ? "danger" : "warning"}
        aria-pressed={on} disabled={!on && (unknown || !count)} title={unknown ? "Прогноз загрузки ещё не получен" : `${hint}. ${on ? "Нажмите, чтобы показать все" : "Нажмите, чтобы показать только их"}`}
        onClick={() => onPick(on ? null : kind)}>{label} <b>{unknown ? (workloadError ? "—" : "…") : count}</b></button>;
    })}
    {workload !== undefined && <button type="button" className="plp-ex plp-week" disabled={unread} onClick={onOpenLoad}
      data-tone={load && (load.demand > load.capacity) ? "danger" : "none"}
      title={load ? `Неделя ${formatDayMonth(load.start)}–${formatDayMonth(load.end)}: к срокам нужно ${formatNumber(load.demand, { digits: 1 })} ч, мощность цеха ${formatNumber(load.capacity, { digits: 1 })} ч. Открыть «Загрузку»` : "Прогноз загрузки ещё не получен"}>
      Загрузка недели <b>{unread ? (workloadError ? "—" : "…") : !load ? "—" : load.percent === null ? (load.demand > 0 ? "нет мощности" : "нерабочая") : `${load.percent} %`}</b> <span aria-hidden="true">→</span></button>}
    {picked && <button type="button" className="link-button plp-all" onClick={() => onPick(null)}>Показать все {total}</button>}
    {workloadError && !quiet && <span className="plp-fail" role="alert">{unread ? "Прогноз не загружен" : "Прогноз не обновился, показан прежний"}: {workloadError} <button type="button" className="secondary small" onClick={onRetry}>Повторить</button></span>}
  </div>;
}
