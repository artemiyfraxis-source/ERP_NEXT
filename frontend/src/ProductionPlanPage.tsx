import { useEffect, useMemo, useRef, useState } from "react";
import {
  productionApi,
  productionPlanApi,
  type Principal,
  type ProductionOperator,
  type ProductionPlanResult,
  type ProductionPlanRow,
  type ProductionTask,
} from "./api";
import { canAct, canSee, openPlace } from "./navigation";
import { MachineLoadGrid } from "./MachineLoad";
import { PeopleLoadGrid } from "./PeopleLoad";
import { PlanBaseline } from "./PlanBaseline";
import { EMPTY, formatDate, formatDayMonth } from "./format";
import { PageWindow } from "./PageWindow";
import { DowntimeReport } from "./DowntimeReport";
import { ProductionNormFact } from "./ProductionNormFact";
import { ShopWorkloadView } from "./ShopWorkload";
import { PlanLoadSheet, periodWords, type SheetMark } from "./PlanLoadSheet";
import { addDays, shopToday, weekdayOf } from "./serverTime";
import { CalendarNotice, NO_CALENDAR, readShopCalendar, type ShopCalendar } from "./shopCalendar";

const emptyPlan: ProductionPlanResult = { blockers: [], stages: [], review_values: [], rows: [] };
const WEEKDAYS = ["вс", "пн", "вт", "ср", "чт", "пт", "сб"];

const shortDate = (value: string | null) => formatDate(value) || EMPTY;

const BUSY_TEXT = "Идёт предыдущая запись — повторите через секунду.";

export function ProductionPlanPage({ principal, openProjectCard }: {
  principal: Principal;
  /** Opens the project card; absent without access. */
  openProjectCard?: (project: string) => void;
}) {
  const [data, setData] = useState(emptyPlan);
  // null — календарь ещё не пришёл: часы людей и станков по смене по умолчанию не считаем.
  const [calendar, setCalendar] = useState<ShopCalendar | null>(null);
  const [calendarFailed, setCalendarFailed] = useState(false);
  const { holidays, absences, shift } = calendar ?? NO_CALENDAR;
  const [tasks, setTasks] = useState<ProductionTask[]>([]);
  const [operators, setOperators] = useState<ProductionOperator[]>([]);
  const [loadError, setLoadError] = useState("");
  const [week, setWeek] = useState(0);
    const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [showDowntime, setShowDowntime] = useState(false);
  const canEdit = canAct(principal, "production");

  const calendarSeq = useRef(0);
  async function loadCalendar() {
    const seq = ++calendarSeq.current;
    const result = await readShopCalendar();
    if (seq !== calendarSeq.current) return;
    setCalendarFailed(!result);
    if (result) setCalendar(result);
  }

  async function reload() {
    setError("");
    void loadCalendar();
    try {
      const result = await productionPlanApi.load();
      setData(result);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Производственный план не загружен");
    } finally {
      setLoaded(true);
    }
  }

  useEffect(() => {
    void reload();
    // Загрузка по людям — из заданий «Ресурсного планирования»; без доступа к ним блок говорит об этом.
    Promise.all([productionApi.list(), productionApi.operators()])
      .then(([taskResult, operatorResult]) => { setTasks(taskResult.tasks ?? []); setOperators(operatorResult.operators ?? []); })
      .catch((reason) => setLoadError(reason instanceof Error ? reason.message : "Задания не загружены"));
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const sheetSpan = useMemo(() => {
    // Календарь листа: сегодня −7 … +60 дней; сервер присылает границы, без них считаем сами.
    const today = shopToday();
    const shift = (days: number) => addDays(today, days);
    return { today: data.today ?? shift(0), from: data.calendar_from ?? shift(-7), to: data.calendar_to ?? shift(60) };
  }, [data.today, data.calendar_from, data.calendar_to]);
  const activeCount = data.rows.filter((row) => (row.group ?? (row.terminal ? "closed" : "active")) !== "closed" && !row.terminal && row.stage !== "Отгружено").length;

  // Сетка станков перечитывает занятость, когда пришли новые задания (назначили, сдвинули).
  const planVersion = useMemo(() => tasks.map((task) => `${task.id}:${task.version}`).join(","), [tasks]);

  const unassigned = useMemo(() => {
    const live = tasks.filter((task) => task.status !== "Отменено");
    const operations = live.flatMap((task) => task.operations.filter((operation) => !operation.operator_ids.length && operation.state !== "выполнена"));
    return { operations: operations.length, tasks: live.filter((task) => task.operations.some((operation) => !operation.operator_ids.length && operation.state !== "выполнена")).length };
  }, [tasks]);

  const inflight = useRef(false);

  /** `inline` — запись из окна правки листа: отказ уходит окну (оно остаётся открытым), а не плашкой наверх. */
  async function addEvent(payload: Parameters<typeof productionPlanApi.addEvent>[0], inline = false) {
    // Окно правки не закрывается «как будто записано», пока идёт предыдущая запись.
    // Ссылка, а не `busy`: второе нажатие в том же такте видит прежнее состояние и прошло бы второй записью.
    if (busy || inflight.current) { if (inline) throw new Error(BUSY_TEXT); return; }
    inflight.current = true;
    setBusy(true);
    setError("");
    try {
      await productionPlanApi.addEvent(payload);
      await reload();
    } catch (reason) {
      if (inline) throw reason;
      setError(reason instanceof Error ? reason.message : "Запись в журнал не добавлена");
    } finally {
      inflight.current = false;
      setBusy(false);
    }
  }

  async function addMark(mark: SheetMark, inline = false) {
    await addEvent({ project: mark.project, kind: "mark", blocker: "", text: mark.text ?? "", deadline: null, field: mark.field, value: mark.value ?? "" }, inline);
  }

  function openRow(row: ProductionPlanRow) {
    if (canSee(principal, "production")) openPlace("production", { project: row.project });
  }

  return <section className="page production-plan-page">
    <header className="page-head">
      <h1>Производственный план</h1>
      {/* Как в «Проектах»: счётчик только когда есть что считать — пустой план не показывает «0». */}
      {activeCount > 0 && <span className="page-count" title="Проектов в плане, без отгруженных и закрытых">{activeCount}</span>}
    </header>
    {error && <div className="error-banner" role="alert">{error}</div>}
    {calendarFailed && <CalendarNotice calendar={calendar} without="загрузку людей и станков не посчитать" retry={() => void loadCalendar()} />}

    <section className="panel plan-projects zg-panel" aria-label="Загрузка цеха">
      <div className="plan-section-head"><h2>Загрузка цеха</h2>
        <span className="zg-span" title={`Период листа ${shortDate(sheetSpan.from)} – ${shortDate(sheetSpan.to)}`}><b>{periodWords(sheetSpan.from, sheetSpan.to)}</b> · сегодня {WEEKDAYS[weekdayOf(sheetSpan.today)]} {formatDayMonth(sheetSpan.today)}</span></div>
      {!loaded ? <div className="empty">Загрузка…</div>
        : <PlanLoadSheet userId={principal.user.id} rows={data.rows} from={sheetSpan.from} to={sheetSpan.to} today={sheetSpan.today} holidays={holidays} stages={data.stages}
          suppliedValues={data.supplied_values ?? ["НЕТ", "ДА", "Ч/Т"]}
          arrivalValues={data.arrival_values ?? ["Склад", "Ждем", "???"]} canEdit={canEdit} canCloseProjects={canAct(principal, "projects")} busy={busy}
          onStatusChanged={() => void reload()} onMark={addMark}
          onDeadline={(project, deadline, inline) => addEvent({ project, kind: "deadline", blocker: "", text: "", deadline }, inline)}
          onOpenProject={openProjectCard ? (row) => openProjectCard(row.project) : undefined} onOpenJournal={openRow} />}
    </section>

    <PlanBaseline canEdit={canEdit} />

    <section className="panel plan-load" aria-label="Загрузка по людям">
      <div className="plan-section-head"><h2>Загрузка по людям</h2>
        {unassigned.operations > 0 && <span className="plan-tag soon">Без исполнителя: {unassigned.operations} опер. в {unassigned.tasks} зад. — назначить в «Ресурсном планировании»</span>}
      </div>
      {loadError
        ? <div className="empty">Загрузка людей недоступна: {loadError}</div>
        : !calendar ? <div className="empty">{calendarFailed ? "Календарь цеха не загружен" : "Загрузка…"}</div>
        : <PeopleLoadGrid operators={operators} tasks={tasks} absences={absences} holidays={holidays} shift={shift} week={week} onWeekChange={setWeek} />}
    </section>

    <section className="panel plan-load" aria-label="Загрузка станков">
      <div className="plan-section-head"><h2>Загрузка станков</h2></div>
      {loadError
        ? <div className="empty">Загрузка станков недоступна: {loadError}</div>
        : !calendar ? <div className="empty">{calendarFailed ? "Календарь цеха не загружен" : "Загрузка…"}</div>
        : <MachineLoadGrid holidays={holidays} shift={shift} week={week} onWeekChange={setWeek} refreshKey={planVersion} />}
    </section>

    {canSee(principal, "production") && <section className="panel plan-load" aria-label="Загрузка в нормочасах">
      <div className="plan-section-head"><h2>Загрузка в нормочасах</h2></div>
      <ShopWorkloadView />
    </section>}

    {canSee(principal, "production") && <ProductionNormFact machines={canSee(principal, "production") || canSee(principal, "myops")} />}

    {canSee(principal, "production") && <section className="panel plan-load" aria-label="Простои">
      {/* Шапка как у соседних блоков: заголовок, что внутри, действие справа (обход 08.12). */}
      <div className="plan-section-head plan-section-head-last"><h2>Простои</h2>
        <span className="muted">по причинам и по сотрудникам, доля от работы — за выбранный период</span>
        <button type="button" className="secondary small plan-section-act" onClick={() => setShowDowntime(true)}>Открыть отчёт о простоях</button></div>
    </section>}
    {showDowntime && canSee(principal, "production") && <PageWindow size="table" label="Простои" dismissable close={() => setShowDowntime(false)}><DowntimeReport close={() => setShowDowntime(false)} /></PageWindow>}
  </section>;
}
