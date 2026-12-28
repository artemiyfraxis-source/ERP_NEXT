import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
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
  type ShopWorkload,
} from "./api";
import { canAct, canSee, openPlace, useUrlChoice } from "./navigation";
import { EXCEPTIONS, forecastOf, isOpenRow, outsideProjects, type ExceptionKind } from "./planExceptions";
import { PlanExceptionsStrip } from "./PlanStrip";
import { statusKeys, type SheetWrite } from "./PlanLoadSheet";
import { MachineLoadGrid } from "./MachineLoad";
import { PeopleLoadGrid } from "./PeopleLoad";
import { PlanBaseline } from "./PlanBaseline";
import { LoadFailure, LoadSkeleton } from "./PlanLoadStates";
import { plural } from "./format";
import { PageWindow } from "./PageWindow";
import { DowntimeReport } from "./DowntimeReport";
import { ProductionNormFact } from "./ProductionNormFact";
import { ShopWorkloadView, useWorkload } from "./ShopWorkload";
import { PlanLoadSheet, readSavedColumns, withWritten, writtenKeys, type SheetMark } from "./PlanLoadSheet";
import { addDays, shopToday } from "./serverTime";
import { matchesWords } from "./DataTable";
import { CALENDAR_STALE } from "./shopCalendar";
import "./productionPlan.css";

const emptyPlan: ProductionPlanResult = { blockers: [], stages: [], review_values: [], rows: [] };
/** Вкладки плана (P4): что решить сегодня, хватает ли мощности, как идёт против снимка, отчёты о прошлом. */
type PlanTab = "plan" | "load" | "fact" | "reports";
const TABS: ReadonlyArray<[PlanTab, string]> = [["plan", "План"], ["load", "Загрузка"], ["fact", "План и факт"], ["reports", "Отчёты"]];
const PICKS: ReadonlyArray<ExceptionKind | ""> = ["", ...EXCEPTIONS.map(({ kind }) => kind)];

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
  const seesShop = canSee(principal, "production");
  // Вкладка и отбор — в адресе: F5, «Назад» и ссылка возвращают тот же вид.
  const tabs = seesShop ? TABS : TABS.filter(([key]) => key !== "reports");
  const [tab, setTab] = useUrlChoice<PlanTab>("tab", tabs.map(([key]) => key), "plan");
  const [show, setPicked] = useUrlChoice<ExceptionKind | "">("show", PICKS, "");
  // Без «Ресурсного планирования» прогноза нет — отбор «Не успевают» из чужой ссылки не действует.
  const picked: ExceptionKind | null = !show || (show === "late" && !seesShop) ? null : show;
  const [search, setSearch] = useState("");
  /** Проект, чьи часы открыть во вкладке «Загрузка» («Часы проекта» в строке листа). */
  const [hoursOf, setHoursOf] = useState("");
  /** «Загрузка» открыта со строки под листом: таблица проектов — с отбором «Нет в реестре». */
  const [onlyOutside, setOnlyOutside] = useState(false);
  // Расчёт загрузки один на экран: числа полосы над листом и вкладка «Загрузка» не расходятся (P5).
  const workload = useWorkload(seesShop);

  function tabKeys(event: KeyboardEvent<HTMLElement>) {
    const at = tabs.findIndex(([key]) => key === tab);
    const next = event.key === "ArrowRight" ? at + 1 : event.key === "ArrowLeft" ? at - 1 : event.key === "Home" ? 0 : event.key === "End" ? tabs.length - 1 : null;
    if (next === null) return;
    event.preventDefault();
    const [key] = tabs[(next + tabs.length) % tabs.length];
    openTab(key);
    event.currentTarget.querySelector<HTMLElement>(`#plan-tab-${key}`)?.focus();
  }

  function openTab(next: PlanTab) {
    setOnlyOutside(false);
    setTab(next);
  }

  function showHours(project: string) {
    setHoursOf(project);
    openTab("load");
  }

  function showOutside() {
    setTab("load");
    setOnlyOutside(true);
  }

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
    if (tab === "load") loadPeople();
    if (workload.error) workload.retry();
  }

  // «Повторить» в блоках людей и станков: им нужны и задания, и календарь (отсутствия, праздники, смена).
  function loadShop() {
    loadPeople();
    loadCalendar();
  }

  const calendarFailure = calendar === "failed" || calendar === "stale"
    ? <LoadFailure text={calendar === "stale" ? CALENDAR_STALE : CALENDAR_FAILED} onRetry={loadCalendar} /> : null;
  const shiftUnknown = calendar === "failed" ? <LoadFailure text={SHIFT_UNKNOWN} onRetry={loadCalendar} /> : null;

  useEffect(() => { void reload(); loadCalendar(); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  // Свои колонки листа — вместе с планом, а не после него.
  useEffect(() => { void readSavedColumns(principal.user.id); }, [principal.user.id]);
  // Задания и сотрудники нужны только «Загрузке»: читаются, когда её открыли, и заново при каждом возвращении на неё.
  useEffect(() => { if (tab === "load") loadPeople(); }, [tab]);

  const sheetSpan = useMemo(() => {
    // Календарь листа: сегодня −7 … +60 дней; сервер присылает границы, без них считаем сами.
    const today = shopToday();
    const shift = (days: number) => addDays(today, days);
    return { today: data.today ?? shift(0), from: data.calendar_from ?? shift(-7), to: data.calendar_to ?? shift(60) };
  }, [data.today, data.calendar_from, data.calendar_to]);
  // Лист, шапка и полоса — проекты реестра; часы проектов вне реестра учтены только в загрузке, о них строка под листом.
  const planOpen = useMemo(() => data.rows.filter((row) => isOpenRow(row, data.stages[data.stages.length - 1])), [data.rows, data.stages]);
  const outside = useMemo(() => outsideProjects(workload.data), [workload.data]);
  // Числа полосы — по тем же строкам, что покажет нажатие: поиск листа действует и на них.
  const searched = useMemo(() => planOpen.filter((row) => matchesWords([row.project, row.customer], search)), [planOpen, search]);
  // «Не успевают» без прогноза — не «проектов нет»: ждём или называем отказ (P2).
  const waiting = picked === "late" && !workload.data
    ? workload.error ? <LoadFailure text={`Прогноз не загружен: ${workload.error}`} onRetry={workload.retry} /> : <span role="status">Считаю прогноз…</span>
    : undefined;
  const forecast = useMemo(() => forecastOf(workload.data), [workload.data]);

  // Сетка станков перечитывает занятость, когда пришли новые задания (назначили, сдвинули).
  const planVersion = useMemo(() => tasks.map((task) => `${task.id}:${task.version}`).join(","), [tasks]);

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
      // Новый срок меняет прогноз: иначе проект ушёл бы из «Просрочено», но остался в «Не успевают» со старой датой.
      if (payload.kind === "deadline" && seesShop) workload.retry();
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
      // Этап, отмена и возврат меняют, чьи часы в расчёте.
      if (seesShop) workload.retry();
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

  const plan = <section className="panel plan-projects zg-panel" aria-label="Загрузка цеха">
    {planFailure && <LoadFailure text={written ? `${written}, но план не перечитан` : loaded ? `${planFailure}. Показаны прежние данные.` : planFailure} onRetry={loadAll} />}
    {loaded && calendarFailure}
    {!loaded ? !planFailure && <LoadSkeleton rows={6} />
      : <PlanLoadSheet userId={principal.user.id} rows={data.rows} from={sheetSpan.from} to={sheetSpan.to} today={sheetSpan.today} holidays={holidays} stages={data.stages}
        suppliedValues={data.supplied_values ?? ["НЕТ", "ДА", "Ч/Т"]}
        arrivalValues={data.arrival_values ?? ["Склад", "Ждем", "???"]} canEdit={canEdit} canCloseProjects={canAct(principal, "projects")} busy={busy} unread={unread} onStatusWriting={beginWrite}
        picked={picked} waiting={waiting} forecast={forecast} horizon={workload.data?.horizon_to} onShowHours={seesShop ? showHours : undefined} search={search} onSearch={setSearch}
        onStatusChanged={(project, write) => void statusChanged(project, write)} onMark={addMark}
        onDeadline={(project, deadline, inline) => addEvent({ project, kind: "deadline", blocker: "", text: "", deadline }, inline)}
        onOpenProject={openProjectCard ? (row) => openProjectCard(row.project) : undefined} onOpenJournal={openRow} />}
    {loaded && outside.count > 0 && <button type="button" className="link-button plp-outside" onClick={showOutside}
      title="Проекты с выданной ЭТК, которых нет в реестре «Проекты»: в листе их нет, часы — в загрузке цеха">
      В листе {planOpen.length} {plural(planOpen.length, ["проект", "проекта", "проектов"])}. Ещё {outside.count} {plural(outside.count, ["проект", "проекта", "проектов"])} вне реестра {plural(outside.count, ["учтён", "учтены", "учтены"])} в загрузке{outside.late > 0 && `, из них не успевают: ${outside.late}`} →</button>}
  </section>;

  const people = (site: string, shop: ShopWorkload | null) => <>
    <section className="panel wl-panel" aria-label="Загрузка по людям">
      <h2>Загрузка по людям</h2>
      {loadError
        ? <LoadFailure text={`Загрузка людей недоступна: ${loadError}`} onRetry={loadShop} />
        : !peopleLoaded || calendar === "loading" ? <LoadSkeleton />
        : shiftUnknown ?? <>{calendarFailure}<PeopleLoadGrid operators={operators} tasks={tasks} absences={absences} holidays={holidays} shift={shift} week={week} onWeekChange={setWeek} site={site} workload={shop} /></>}
    </section>
    <section className="panel wl-panel" aria-label="Загрузка станков">
      <h2>Загрузка станков</h2>
      {loadError
        ? <LoadFailure text={`Загрузка станков недоступна: ${loadError}`} onRetry={loadShop} />
        : calendar === "loading" ? <LoadSkeleton />
        : shiftUnknown ?? <>{calendarFailure}<MachineLoadGrid holidays={holidays} shift={shift} week={week} onWeekChange={setWeek} refreshKey={planVersion} site={site} /></>}
    </section>
  </>;

  return <section className={`page production-plan-page${tab === "plan" ? " is-sheet" : ""}`}>
    <header className="page-head plp-head">
      <h1>Производственный план</h1>
      {/* Как в «Проектах»: счётчик только когда есть что считать — пустой план не показывает «0». */}
      {planOpen.length > 0 && <span className="page-count" title={`Проектов в плане, без отгруженных и закрытых${outside.count ? `. Ещё ${outside.count} вне реестра учтены в загрузке` : ""}`}>{planOpen.length}</span>}
      <div className="seg-tabs plp-tabs" role="tablist" aria-label="Разделы плана" onKeyDown={tabKeys}>
        {tabs.map(([key, label]) => <button key={key} type="button" role="tab" id={`plan-tab-${key}`} aria-controls="plan-panel" aria-selected={tab === key} tabIndex={tab === key ? 0 : -1}
          className={tab === key ? "on" : undefined} onClick={() => openTab(key)}>{label}</button>)}
      </div>
    </header>
    {error && <div className="error-banner" role="alert">{error}</div>}
    <div className="plp-body" role="tabpanel" id="plan-panel" aria-labelledby={`plan-tab-${tab}`}>
      {tab === "plan" && <>
        {/* Сначала исключения (P3): что требует решения и чем занята неделя. Плана нет — нет и чисел: только отказ и «Повторить». */}
        {loaded && <PlanExceptionsStrip rows={searched} total={searched.length} today={sheetSpan.today} forecast={forecast} workload={seesShop ? workload.data : undefined} workloadError={seesShop ? workload.error : ""} quiet={Boolean(waiting)} onRetry={workload.retry}
          picked={picked} onPick={(kind) => setPicked(kind ?? "")} onOpenLoad={() => openTab("load")} />}
        {plan}
      </>}
      {tab === "load" && planFailure && <LoadFailure onRetry={loadAll} text={loaded ? `${planFailure}. Проекты без часов — по прежнему плану.` : `План не загружен: ${planFailure} Проекты без часов показаны не все.`} />}
      {tab === "load" && (seesShop
        ? <ShopWorkloadView openProject={openProjectCard} source={workload} planRows={loaded ? planOpen : undefined} focus={hoursOf} onlyOutside={onlyOutside} onFocusClose={() => setHoursOf("")}>{people}</ShopWorkloadView>
        : <div className="wl">{people("", null)}</div>)}
      {tab === "fact" && <PlanBaseline canEdit={canEdit} />}
      {tab === "reports" && <>
        <ProductionNormFact machines />
        <section className="panel plan-load" aria-label="Простои">
          {/* Шапка как у соседних блоков: заголовок, что внутри, действие справа (обход 08.12). */}
          <div className="plan-section-head plan-section-head-last"><h2>Простои</h2>
            <span className="muted">по причинам и по сотрудникам, доля от работы — за выбранный период</span>
            <button type="button" className="secondary small plan-section-act" onClick={() => setShowDowntime(true)}>Открыть отчёт о простоях</button></div>
        </section>
      </>}
    </div>
    {showDowntime && seesShop && <PageWindow size="table" label="Простои" dismissable close={() => setShowDowntime(false)}><DowntimeReport close={() => setShowDowntime(false)} /></PageWindow>}
  </section>;
}
