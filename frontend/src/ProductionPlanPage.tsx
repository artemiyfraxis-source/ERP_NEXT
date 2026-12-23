import { useEffect, useMemo, useRef, useState } from "react";
import {
  failureText,
  productionApi,
  productionPlanApi,
  type Principal,
  type ProductionAbsence,
  type ProductionOperator,
  type ProductionPlanEvent,
  type ProductionShift,
  type ProductionPlanResult,
  type ProductionPlanRow,
  type ProductionTask,
} from "./api";
import { canAct, canSee, openPlace } from "./navigation";
import { statusKeys, type SheetWrite } from "./PlanLoadSheet";
import { MachineLoadGrid } from "./MachineLoad";
import { PeopleLoadGrid } from "./PeopleLoad";
import { PlanBaseline } from "./PlanBaseline";
import { LoadFailure, LoadSkeleton } from "./PlanLoadStates";
import { EMPTY, formatDate, formatDayMonth } from "./format";
import { PageWindow } from "./PageWindow";
import { DowntimeReport } from "./DowntimeReport";
import { ProductionNormFact } from "./ProductionNormFact";
import { ShopWorkloadView } from "./ShopWorkload";
import { PlanLoadSheet, periodWords, withWritten, writtenKeys, type SheetMark } from "./PlanLoadSheet";
import { addDays, shopToday, weekdayOf } from "./serverTime";
import { CALENDAR_STALE } from "./shopCalendar";

const emptyPlan: ProductionPlanResult = { blockers: [], stages: [], review_values: [], rows: [] };
const WEEKDAYS = ["вс", "пн", "вт", "ср", "чт", "пт", "сб"];

const shortDate = (value: string | null) => formatDate(value) || EMPTY;

const BUSY_TEXT = "Идёт предыдущая запись — повторите через секунду.";
// Лист плана — только даты: без календаря он рисуется, с предупреждением. Сеткам людей и станков нужна смена: пока
// календарь ни разу не пришёл, по смене по умолчанию их не рисуем — часы были бы неверны.
const CALENDAR_FAILED = "Календарь не загружен — отсутствия и праздники не показаны";
const SHIFT_UNKNOWN = "Календарь не загружен — смена, отсутствия и праздники неизвестны";
const NOTHING_UNREAD: ReadonlySet<string> = new Set();
type Unshown = { write?: SheetWrite; event?: ProductionPlanEvent; keys: string[]; label: string };

export function ProductionPlanPage({ principal, openProjectCard }: {
  principal: Principal;
  /** Opens the project card; absent without access. */
  openProjectCard?: (project: string) => void;
}) {
  const [data, setData] = useState(emptyPlan);
  const [holidays, setHolidays] = useState<string[]>([]);
  const [shift, setShift] = useState<ProductionShift | undefined>(undefined);
  const [absences, setAbsences] = useState<ProductionAbsence[]>([]);
  const [tasks, setTasks] = useState<ProductionTask[]>([]);
  const [operators, setOperators] = useState<ProductionOperator[]>([]);
  const [loadError, setLoadError] = useState("");
  const [week, setWeek] = useState(0);
  // `loaded` — план хоть раз получен: без него лист не рисуется и «проектов нет» не говорит (критика 22.12, P2).
  const [loaded, setLoaded] = useState(false);
  const [planFailure, setPlanFailure] = useState("");
  const [peopleLoaded, setPeopleLoaded] = useState(false);
  // Пока календарь не ответил, загрузка людей не рисуется: без отсутствий отпускник выглядел бы свободным.
  const [calendar, setCalendar] = useState<"loading" | "ready" | "stale" | "failed">("loading");
  // Запись прошла, а перечитать план не вышло: что записано и какие ячейки показаны из записи.
  const [written, setWritten] = useState("");
  const [unread, setUnread] = useState(NOTHING_UNREAD);
  const [error, setError] = useState("");
  // Незаконченные записи (отправка и перечитывание после неё). Счётчик, а не флаг: конец одной не открывает другую.
  const [writes, setWrites] = useState(0);
  const writing = useRef(0);
  const busy = writes > 0;
  // Ответ старого чтения плана (и его отказ) не ложится поверх более нового.
  const reads = useRef(0);
  // Записано, а плана, прочитанного после записи, ещё не было.
  const unshown = useRef<Unshown[]>([]);
  const [showDowntime, setShowDowntime] = useState(false);
  const canEdit = canAct(principal, "production");

  async function reload() {
    const mine = ++reads.current;
    setError("");
    setPlanFailure("");
    try {
      const result = await productionPlanApi.load();
      if (mine !== reads.current) return;
      unshown.current = [];
      setData(result);
      setLoaded(true);
      setWritten("");
      setUnread(NOTHING_UNREAD);
    } catch (reason) {
      if (mine !== reads.current) return;
      // Свежего плана нет: строки показывают записанное с пометкой «не перечитано».
      const missed = unshown.current;
      unshown.current = [];
      if (missed.length) {
        setData((current) => ({ ...current, rows: missed.reduce((rows, item) => item.write ? withWritten(rows, item.write, item.event) : rows, current.rows) }));
        setUnread((current) => new Set([...current, ...missed.flatMap((item) => item.keys)]));
        setWritten(missed[missed.length - 1].label);
      }
      setPlanFailure(failureText(reason, "Производственный план не загружен"));
    }
  }

  /** Начата запись; возвращает «запись кончилась». */
  function beginWrite() {
    writing.current += 1;
    setWrites(writing.current);
    return () => { writing.current -= 1; setWrites(writing.current); };
  }

  function loadCalendar() {
    // Календарь только затеняет шкалу и даёт отсутствия: без него план работает.
    productionApi.calendar()
      .then((result) => { setHolidays(result.holidays ?? []); setAbsences(result.absences ?? []); setShift(result.shift); setCalendar("ready"); })
      // Однажды полученный календарь остаётся на экране: повторный отказ его не стирает.
      // и экран говорит, что он прежний.
      .catch(() => setCalendar((current) => current === "ready" || current === "stale" ? "stale" : "failed"));
  }

  function loadPeople() {
    setLoadError("");
    // Загрузка по людям — из заданий «Ресурсного планирования»; без доступа к ним блок говорит об этом.
    Promise.all([productionApi.list(), productionApi.operators()])
      .then(([taskResult, operatorResult]) => { setTasks(taskResult.tasks ?? []); setOperators(operatorResult.operators ?? []); setPeopleLoaded(true); })
      .catch((reason) => setLoadError(failureText(reason, "Задания не загружены")));
  }

  function loadAll() {
    void reload();
    loadCalendar();
    loadPeople();
  }

  // «Повторить» в блоках людей и станков: им нужны и задания, и календарь (отсутствия, праздники, смена).
  function loadShop() {
    loadPeople();
    loadCalendar();
  }

  const calendarFailure = calendar === "failed" || calendar === "stale"
    ? <LoadFailure text={calendar === "stale" ? CALENDAR_STALE : CALENDAR_FAILED} onRetry={loadCalendar} /> : null;
  const shiftUnknown = calendar === "failed" ? <LoadFailure text={SHIFT_UNKNOWN} onRetry={loadCalendar} /> : null;

  useEffect(loadAll, []); // eslint-disable-line react-hooks/exhaustive-deps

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

  /** `inline` — запись из окна правки листа: отказ уходит окну (оно остаётся открытым), а не плашкой наверх. */
  async function addEvent(payload: Parameters<typeof productionPlanApi.addEvent>[0], inline = false) {
    // Окно правки не закрывается «как будто записано», пока идёт предыдущая запись.
    // Ссылка, а не `busy`: второе нажатие в том же такте видит прежнее состояние и прошло бы второй записью.
    if (writing.current) { if (inline) throw new Error(BUSY_TEXT); setError(BUSY_TEXT); return; }
    const done = beginWrite();
    setError("");
    try {
      const answer = await productionPlanApi.addEvent(payload);
      unshown.current.push({ write: payload, event: answer?.event, keys: writtenKeys(payload), label: payload.kind === "deadline" ? "Дедлайн записан" : "Отметка записана" });
      await reload();
    } catch (reason) {
      if (inline) throw reason;
      setError(reason instanceof Error ? reason.message : "Запись в журнал не добавлена");
    } finally {
      done();
    }
  }

  /** Меню статуса уже записало: пока план перечитывается, отметки и меню не нажимаются; не перечитался — строка
   *  показывает записанное, а меню этой строки закрыто, чтобы не нажать «Снять» или блокер второй раз. */
  async function statusChanged(project: string, write?: SheetWrite) {
    const done = beginWrite();
    unshown.current.push({ write, keys: statusKeys(project), label: "Изменение записано" });
    try {
      await reload();
    } finally {
      done();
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

    <section className="panel plan-projects zg-panel" aria-label="Загрузка цеха">
      <div className="plan-section-head"><h2>Загрузка цеха</h2>
        <span className="zg-span" title={`Период листа ${shortDate(sheetSpan.from)} – ${shortDate(sheetSpan.to)}`}><b>{periodWords(sheetSpan.from, sheetSpan.to)}</b> · сегодня {WEEKDAYS[weekdayOf(sheetSpan.today)]} {formatDayMonth(sheetSpan.today)}</span></div>
      {planFailure && <LoadFailure text={written ? `${written}, но план не перечитан` : loaded ? `${planFailure}. Показаны прежние данные.` : planFailure} onRetry={loadAll} />}
      {loaded && calendarFailure}
      {!loaded ? !planFailure && <LoadSkeleton rows={6} />
        : <PlanLoadSheet userId={principal.user.id} rows={data.rows} from={sheetSpan.from} to={sheetSpan.to} today={sheetSpan.today} holidays={holidays} stages={data.stages}
          suppliedValues={data.supplied_values ?? ["НЕТ", "ДА", "Ч/Т"]}
          arrivalValues={data.arrival_values ?? ["Склад", "Ждем", "???"]} canEdit={canEdit} canCloseProjects={canAct(principal, "projects")} busy={busy} unread={unread} onStatusWriting={beginWrite}
          onStatusChanged={(project, write) => void statusChanged(project, write)} onMark={addMark}
          onDeadline={(project, deadline, inline) => addEvent({ project, kind: "deadline", blocker: "", text: "", deadline }, inline)}
          onOpenProject={openProjectCard ? (row) => openProjectCard(row.project) : undefined} onOpenJournal={openRow} />}
    </section>

    <PlanBaseline canEdit={canEdit} />

    <section className="panel plan-load" aria-label="Загрузка по людям">
      <div className="plan-section-head"><h2>Загрузка по людям</h2>
        {unassigned.operations > 0 && <span className="plan-tag soon">Без исполнителя: {unassigned.operations} опер. в {unassigned.tasks} зад. — назначить в «Ресурсном планировании»</span>}
      </div>
      {loadError
        ? <LoadFailure text={`Загрузка людей недоступна: ${loadError}`} onRetry={loadShop} />
        : !peopleLoaded || calendar === "loading" ? <LoadSkeleton />
        : shiftUnknown ?? <>{calendarFailure}<PeopleLoadGrid operators={operators} tasks={tasks} absences={absences} holidays={holidays} shift={shift} week={week} onWeekChange={setWeek} /></>}
    </section>

    <section className="panel plan-load" aria-label="Загрузка станков">
      <div className="plan-section-head"><h2>Загрузка станков</h2></div>
      {loadError
        ? <LoadFailure text={`Загрузка станков недоступна: ${loadError}`} onRetry={loadShop} />
        : calendar === "loading" ? <LoadSkeleton />
        : shiftUnknown ?? <>{calendarFailure}<MachineLoadGrid holidays={holidays} shift={shift} week={week} onWeekChange={setWeek} refreshKey={planVersion} /></>}
    </section>

    {canSee(principal, "production") && <section className="panel plan-load" aria-label="Загрузка в нормочасах">
      <div className="plan-section-head"><h2>Загрузка в нормочасах</h2></div>
      <ShopWorkloadView openProject={openProjectCard} />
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
