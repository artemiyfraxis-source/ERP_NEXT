import { useCallback, useEffect, useRef, useState } from "react";
import { failureText, type Principal } from "./api";
import { DataTable, type DataColumn, type DataPreset } from "./DataTable";
import { EMPTY, formatDay, formatDayMonth } from "./format";
import { openPlace, visibleNav } from "./navigation";
import { projectDeadlinesApi, type DeadlineRow, type ProjectDeadlinesData } from "./projectDeadlinesApi";
import "./shopNow.css";

/* «Сроки проектов» (RD6, макет production 05): планировщик открывает вкладку и сразу видит, какие проекты не успевают,
   на сколько рабочих дней, что их держит, чей это шаг — и переходит туда, где этот шаг делают. Прогноз — тот же, что у
   «Загрузки» производственного плана; без прогноза — причина словами. Читается при открытии и по «Обновить», без
   таймера. */

export interface ProjectDeadlinesProps {
  principal: Principal;
  /** «План по людям» с выбранным проектом (назначение, автораспределение). */
  openPlan: (project: string) => void;
}

const STATE_TONE: Record<string, string> = {
  "не успевает": "danger", риск: "warn", "нет прогноза": "neutral", "в срок": "ok", "без срока": "neutral",
};

/** Дата коротко, с годом — только если он не текущий. */
function day(value: string | null, today: string): string {
  if (!value) return "";
  return value.slice(0, 4) === today.slice(0, 4) ? formatDayMonth(value) : formatDay(value);
}

/** Рабочие дни со знаком: «+4», «−3», «0». */
export function signedDays(value: number | null): string {
  if (value === null) return "";
  return value > 0 ? `+${value}` : value < 0 ? `−${Math.abs(value)}` : "0";
}

export function ProjectDeadlines({ principal, openPlan }: ProjectDeadlinesProps) {
  const [data, setData] = useState<ProjectDeadlinesData | null>(null);
  const [loadError, setLoadError] = useState("");
  const [loading, setLoading] = useState(false);
  const seq = useRef(0);
  const open = new Set(visibleNav(principal).map((item) => item.id));

  const load = useCallback(async () => {
    const mine = ++seq.current;
    setLoading(true);
    try {
      const result = await projectDeadlinesApi.load();
      if (mine !== seq.current) return;
      setData(result);
      setLoadError("");
    } catch (reason) {
      if (mine === seq.current) setLoadError(failureText(reason, "Не удалось загрузить сроки проектов"));
    } finally {
      if (mine === seq.current) setLoading(false);
    }
  }, []);
  useEffect(() => { void load(); }, [load]);

  if (!data) {
    return <div className="shop-now">
      {loadError
        ? <div className="error-banner load-error" role="alert"><span>{loadError}</span><button type="button" className="secondary" onClick={() => void load()}>Повторить</button></div>
        : <div className="empty">Загрузка…</div>}
    </div>;
  }
  const today = data.today;

  function action(row: DeadlineRow) {
    const button = (label: string, run: () => void) => <button type="button" className="secondary small" onClick={run}>{label}</button>;
    if (row.place === "plan") return button(row.owner === "мастер" ? "Распределить" : "Открыть план", () => openPlan(row.project));
    if (row.place === "kitting" && open.has("kitting")) return button("Открыть комплектацию", () => openPlace("kitting", { q: row.project }));
    if (row.place === "quality" && open.has("quality")) return button("Открыть ОТК", () => openPlace("quality", { project: row.project }));
    if (row.place === "intake" && open.has("intake")) return button("Открыть приёмку", () => openPlace("intake", { q: row.project }));
    if (open.has("projects")) return button("Открыть проект", () => openPlace("projects", { project: row.project }));
    return null;
  }

  const columns: DataColumn<DeadlineRow>[] = [
    { key: "project", title: "Проект", value: (row) => row.project,
      render: (row) => open.has("projects")
        ? <button type="button" className="link-button" title="Карточка проекта" onClick={() => openPlace("projects", { project: row.project })}>{row.project}</button>
        : <strong>{row.project}</strong> },
    { key: "customer", title: "Заказчик", value: (row) => row.customer || null, wrap: true, maxWidth: 180, hidden: true },
    { key: "deadline", title: "ДЛ", value: (row) => row.deadline, render: (row) => (row.deadline ? day(row.deadline, today) : <span className="muted">{EMPTY}</span>),
      hint: "Дедлайн проекта: журнал плана → реестр проектов → срок техкарт" },
    { key: "left", title: "До ДЛ, раб. дн.", numeric: true, value: (row) => row.work_days_left, hidden: true,
      render: (row) => (row.work_days_left === null ? <span className="muted">{EMPTY}</span> : signedDays(row.work_days_left)) },
    { key: "ready", title: "Прогноз", value: (row) => row.ready ?? (row.no_forecast ? `нет прогноза: ${row.no_forecast}` : null), wrap: true, maxWidth: 170,
      render: (row) => row.ready ? day(row.ready, today) : <span className="muted">{row.no_forecast ? `нет прогноза: ${row.no_forecast}` : EMPTY}</span>,
      hint: "Когда будет готово по «Загрузке»: работа по выданным ЭТК, мощность участков и календарь цеха" },
    { key: "slack", title: "Запас, раб. дн.", numeric: true, value: (row) => row.slack_days,
      render: (row) => row.slack_days === null ? <span className="muted">{EMPTY}</span>
        : <span className={row.slack_days < 0 ? "tone-danger" : row.slack_days < 3 ? "tone-warn" : ""}>{signedDays(row.slack_days)}</span>,
      hint: "Рабочих дней по календарю цеха между прогнозом и дедлайном: плюс — запас, минус — опоздание" },
    { key: "state", title: "Состояние", value: (row) => row.state,
      render: (row) => <span className={`shop-state tone-${STATE_TONE[row.state] ?? "neutral"}`}>{row.state}</span> },
    { key: "owner", title: "Чей шаг", value: (row) => row.owner || null },
    // Действие — в ячейке шага, к которому оно относится (PRINCIPLES §3, правка владельца 10.12).
    { key: "step", title: "Что держит", value: (row) => row.step || null, wrap: true, minWidth: 340,
      render: (row) => <span className="deadline-step"><span>{row.step || EMPTY}</span>{action(row)}</span> },
  ];
  const presets: DataPreset<DeadlineRow>[] = [
    { label: "Не успевают", test: (row) => row.state === "не успевает" },
    { label: "Риск", test: (row) => row.state === "риск" },
    { label: "Нет прогноза", test: (row) => row.state === "нет прогноза" },
    { label: "В срок", test: (row) => row.state === "в срок" },
  ];

  return <div className="shop-now">
    <div className="shop-now-head">
      <strong>Проекты по сроку</strong>
      <span className="muted">{data.rows.length}</span>
      <span className="muted">прогноз «Загрузки» на {formatDay(today)}</span>
      <button type="button" className="secondary small" disabled={loading} onClick={() => void load()}>{loading ? "Обновляю…" : "Обновить"}</button>
    </div>
    {loadError && <div className="error-banner load-error" role="alert"><span>{loadError}</span><button type="button" className="secondary" onClick={() => void load()}>Повторить</button></div>}
    <div className="deadlines-table"><DataTable label="Сроки проектов" rows={data.rows} columns={columns} rowKey={(row) => row.project} presets={presets}
      searchPlaceholder="№ проекта или заказчик" exportName={`Сроки проектов ${formatDay(today)}`} phoneCards={false} renderAll
      emptyText="Открытых проектов в производственном плане нет." /></div>
  </div>;
}
