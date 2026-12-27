import { useCallback, useEffect, useRef, useState } from "react";
import { failureText, type Principal } from "./api";
import { DataTable, type DataColumn, type DataPreset } from "./DataTable";
import { EMPTY, formatDay, formatDayMonth } from "./format";
import { openPlace, visibleNav } from "./navigation";
import { projectDeadlinesApi, type DeadlineRow, type DeadlineStep, type ProjectDeadlinesData } from "./projectDeadlinesApi";
import "./shopNow.css";

/* «Сроки проектов» (RD6, макет production 05): планировщик открывает вкладку и сразу видит, какие проекты не успевают,
   на сколько рабочих дней, что их держит, чей это шаг — и, если шаг его, делает его кнопкой в ячейке шага. Две вещи, у
   каждой одно правило сервера: «До срока» и «горит» — как в «Проектах» и на главной; «Запас» — срок минус прогноз
   «Загрузки» в рабочих днях, состояние — из него. Читается при открытии и по «Обновить», без таймера. */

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

/** Заказчик — с 1700 px (на 16″ место нужно шагу и кнопке): уже узкий экран отдаёт ширину шагу (на планшете — в «Колонках»). */
const wideScreen = () => typeof window === "undefined" || window.innerWidth >= 1700;

/** Кнопка шага — по самому шагу (что сделает человек), а не «Открыть …». */
export function stepLabel(row: Pick<DeadlineStep, "step" | "place">): string {
  switch (row.place) {
    case "techcards": return row.step.startsWith("Задать нормы") ? "Задать нормы…" : "Выпустить ТК…";
    case "procurement": return "Открыть снабжение…";
    case "kitting": return "Набрать комплект…";
    case "plan": return row.step.startsWith("Распределить") ? "Распределить…" : row.step === "Запустить в цех" ? "Запустить в цех…" : "Открыть план";
    case "quality": return "Проверить в ОТК…";
    case "intake": return "Принять на склад ГП…";
    case "project": return row.step.startsWith("Проект на") ? "Снять блокер…" : row.step.startsWith("Отгрузить") ? "Отгрузить…" : row.step.startsWith("Отправить") ? "Отправить…" : "Открыть проект";
    default: return "";
  }
}

/** Причина «нет прогноза» в одно-два слова для ячейки; полный текст — в подсказке. */
export function shortReason(reason: string): string {
  if (reason.startsWith("не распределено")) return reason;
  if (reason.startsWith("ЭТК не выдана")) return "ЭТК не выдана";
  if (reason.startsWith("нормы времени")) return "нормы не заданы";
  return "нет прогноза";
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
  const [wide] = useState(wideScreen);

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

  // Шаг — кнопкой, только если сервер сказал, что смотрящий может его сделать; иначе — кто его делает, в подсказке.
  function action(project: string, row: DeadlineStep) {
    if (!row.step) return null;
    const run: Record<string, () => void> = {
      plan: () => openPlan(project),
      kitting: () => openPlace("kitting", { q: project }),
      quality: () => openPlace("quality", { project }),
      intake: () => openPlace("intake", { q: project }),
      techcards: () => openPlace("techcards", { project }),
      procurement: () => openPlace("procurement", { project }),
      project: () => openPlace("projects", { project }),
    };
    const section = row.place === "plan" ? "production" : row.place === "project" ? "projects" : row.place;
    // Пустое место («») — шага с переходом нет: дальше не идём, чтобы не спрашивать у набора разделов пустую строку.
    if (!row.can || !section || !run[row.place] || (row.place !== "plan" && !open.has(section))) {
      return row.owner ? <span className="muted" title={`Этот шаг делает ${row.owner}`}>делает {row.owner}</span> : null;
    }
    return <button type="button" className="secondary small" onClick={run[row.place]}>{stepLabel(row)}</button>;
  }

  const columns: DataColumn<DeadlineRow>[] = [
    { key: "project", title: "Проект", value: (row) => row.project,
      render: (row) => open.has("projects")
        ? <button type="button" className="link-button" title="Карточка проекта" onClick={() => openPlace("projects", { project: row.project })}>{row.project}</button>
        : <strong>{row.project}</strong> },
    { key: "customer", title: "Заказчик", value: (row) => row.customer || null, wrap: true, width: 130, maxWidth: 170, hidden: !wide },
    { key: "deadline", title: "Срок", width: 92, value: (row) => row.deadline, render: (row) => (row.deadline ? day(row.deadline, today) : <span className="muted">{EMPTY}</span>),
      hint: "Дедлайн проекта: журнал плана → реестр проектов → срок техкарт" },
    { key: "left", title: "До срока, раб. дн.", numeric: true, width: 104, value: (row) => row.work_days_left,
      render: (row) => (row.work_days_left === null ? <span className="muted">{EMPTY}</span>
        : <span className={row.burning ? "tone-danger deadline-burning" : ""} title={row.burning ? "Горит: до срока не больше 5 рабочих дней или он прошёл — как в «Проектах» и на главной" : undefined}>
          {signedDays(row.work_days_left)}</span>),
      hint: "Рабочих дней по календарю цеха от сегодня до срока; красным — горит: не больше 5 или срок прошёл (как в «Проектах»)" },
    // Причина «нет прогноза» — в подсказке (она уже сказана в «Состоянии»), в ячейке — коротко.
    { key: "ready", title: "Прогноз", width: 130, value: (row) => row.ready ?? (row.no_forecast ? `нет прогноза: ${row.no_forecast}` : null),
      exportValue: (row) => row.ready ? `${row.ready_lower_bound ? "не раньше " : ""}${formatDay(row.ready)}` : row.no_forecast ? `нет прогноза: ${row.no_forecast}` : null,
      render: (row) => row.ready
        ? (row.ready_lower_bound ? <span title={row.no_forecast || undefined}>не раньше {day(row.ready, today)}</span> : day(row.ready, today))
        : <span className="muted" title={row.no_forecast ? (row.state === "не успевает" ? `срок прошёл, прогноза нет: ${row.no_forecast}` : row.no_forecast) : undefined}>{row.no_forecast ? shortReason(row.no_forecast) : EMPTY}</span>,
      hint: "Когда будет готово по «Загрузке»: работа по выданным ЭТК, мощность участков и календарь цеха. Нет прогноза — причина в подсказке ячейки" },
    { key: "planned", title: "По плану", width: 92, value: (row) => row.planned_finish,
      render: (row) => !row.planned_finish ? <span className="muted">{EMPTY}</span>
        : row.planned_finish < today ? <span className="tone-danger" title="План просрочен, переставьте">{day(row.planned_finish, today)}</span>
        : day(row.planned_finish, today),
      hint: "Конец плана: самое позднее окно ещё не сделанных операций, которые назначил мастер («Применить» в автораспределении). Прогноз «Загрузки» считает по мощности и может отличаться; красным — план просрочен" },
    { key: "slack", title: "Запас, раб. дн.", numeric: true, width: 96, value: (row) => row.slack_days,
      render: (row) => row.slack_days === null ? <span className="muted">{EMPTY}</span>
        : <span className={`tone-${STATE_TONE[row.state] ?? "neutral"}`} title={row.slack_basis === "план" ? "Считано от конца плана: он позже прогноза" : row.ready_lower_bound ? "Считано от «не раньше»: не всё распределено" : undefined}>{signedDays(row.slack_days)}</span>,
      hint: "Срок минус конец — позднее из прогноза и конца плана — в рабочих днях по календарю цеха: плюс — запас, минус — опоздание. Состояние — из него: меньше 0 — не успевает, 0–2 — риск, от 3 — в срок" },
    { key: "state", title: "Состояние", width: 118, value: (row) => row.state,
      render: (row) => <span className={`shop-state tone-${STATE_TONE[row.state] ?? "neutral"}`}>{row.state}</span> },
    { key: "owner", title: "Чей шаг", width: 96, wrap: true, value: (row) => row.owner || null },
    // Действие — в ячейке шага, к которому оно относится (PRINCIPLES §3, правка владельца 10.12).
    { key: "step", title: "Что держит", value: (row) => row.step || null, wrap: true, minWidth: 240, maxWidth: wide ? undefined : 280, grow: true,
      render: (row) => <>{(row.steps?.length ? row.steps : [row]).map((item) => <span className="deadline-step" key={item.step}><span>{item.step || EMPTY}</span>{action(row.project, item)}</span>)}</> },
  ];
  const presets: DataPreset<DeadlineRow>[] = [
    { label: "Горят", test: (row) => row.burning },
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
