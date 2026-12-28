import { cuttingRows, type CuttingGroup } from "./cuttingGroups";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { refreshOpenDowntimes } from "./downtimeApi";
import { ApiError, failureText, productionApi, productionPlanApi, type Principal, type ProductionBox, type ProductionOperator, type ProductionSkill, type ProductionTask, type ProductionWorkSession } from "./api";
import { canAct, canSee, hasFullAccess, openPlace, setUrlParam, urlParam, useUrlChoice } from "./navigation";
import { ShopNow } from "./ShopNow";
import { ProjectDeadlines as DeadlinesTab } from "./ProjectDeadlines";
import type { ProjectDeadlines } from "./masterBoardModel";
import { MyQueue, isDoneCard } from "./ProductionQueue";
import { ownSite } from "./ownSite";
import { LazyPart, lazyPart } from "./lazySection";
import { PageWindow } from "./PageWindow";
import { NO_NOTICE, splitNotice, writeTaskParam, type PageNotice } from "./taskCardApi";
import { PageNoticeView } from "./TaskCardWindows";
import { OperatorExecution, ShownBox } from "./ProductionWorkForms";
import { LoadFailure } from "./PlanLoadStates";
import { CALENDAR_STALE, NO_CALENDAR, readShopCalendar, type ShopCalendar } from "./shopCalendar";
export { clock, workedSeconds } from "./productionTime";
export { isDoneCard, ownPieces, spanText, cardNorm, handedText } from "./ProductionQueue";
export { etkRevisionNotice, goodPrefill } from "./ProductionWorkForms";

// Доска «План по людям», карточка задания и окна календаря и компетенций — по щелчку: «Цех сейчас» и «Задания» их не ждут.
const ResourceBoard = lazyPart(() => import("./ResourceBoard"), (module) => module.ResourceBoard);
const TaskDetail = lazyPart(() => import("./ProductionTaskCard"), (module) => module.TaskDetail);
const CalendarForm = lazyPart(() => import("./ProductionCalendarSkills"), (module) => module.CalendarForm);
const SkillsForm = lazyPart(() => import("./ProductionCalendarSkills"), (module) => module.SkillsForm);

export function ProductionPage({ principal, mine = false }: { principal: Principal; mine?: boolean }) {
  const [tasks, setTasks] = useState<ProductionTask[]>([]);
  const [cuttingGroups, setCuttingGroups] = useState<CuttingGroup[]>([]);
  const [operators, setOperators] = useState<ProductionOperator[]>([]);
  const [viewerSite, setViewerSite] = useState("");
  const [execution, setExecution] = useState<{ session: ProductionWorkSession | null; boxes: ProductionBox[] }>({ session: null, boxes: [] });
  const [loaded, setLoaded] = useState(false);
  // Очередь загрузилась для этого сотрудника: до того — ни счётчика, ни «операций нет» (walk 08.12: при обрыве связи
  // монтажнику говорили, что работы нет). Ошибка загрузки отдельно от отказа действия: перечитывание её снимает.
  const [loadedFor, setLoadedFor] = useState<string | null>(null);
  const [loadError, setLoadError] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState<PageNotice>(NO_NOTICE);
  const [busy, setBusy] = useState("");
  const [showCalendar, setShowCalendar] = useState(false);
  const [showSkills, setShowSkills] = useState(false);
  const [skills, setSkills] = useState<ProductionSkill[]>([]);
  // «Календарь цеха»: праздники, отсутствия и смена. null — ни разу не загрузился: шкала дня неизвестна, поэтому доска
  // только смотрится, а «Назначить этап» закрыт (старт с шкалы ушёл бы по смене по умолчанию). Обрыв при перечитывании
  // прежний календарь не стирает.
  const [calendar, setCalendar] = useState<ShopCalendar | null>(null);
  const [calendarFailed, setCalendarFailed] = useState(false);
  const { holidays, absences, shift } = calendar ?? NO_CALENDAR;
  const [selectedTaskId, setSelectedTaskId] = useState(() => mine ? "" : urlParam("task"));
  const [selectedOperationId, setSelectedOperationId] = useState("");
  const [week, setWeek] = useState(0);
  // Вкладки «Ресурсного планирования» (RD6): «Цех сейчас» — то, что мастер видит при открытии; «План по людям» — доска.
  // Ссылка на проект или задание (`&project=`, `&task=`) по-прежнему открывает доску.
  const [boardFallback] = useState<ResourceView>(() => (urlParam("project") || urlParam("task") ? "plan" : "now"));
  const [view, setView] = useUrlChoice<ResourceView>("view", RESOURCE_VIEWS, boardFallback);
  // Сотрудник: планировщик выбирает монтажника и видит его очередь и коробки как он сам. Мастер его площадки и полный
  // доступ работают за него (владелец, 12.10.2026: «мне нужен полный функционал от неё»), остальные — только смотрят.
  // Выбор живёт в адресе (?operator=<id>): после F5 и по ссылке открывается очередь того же сотрудника.
  const [viewAs, setViewAs] = useState(() => mine && canSee(principal, "production") ? urlParam("operator") : "");
  function pickOperator(id: string) {
    setViewAs(id);
    const url = new URL(window.location.href);
    if (id) url.searchParams.set("operator", id); else url.searchParams.delete("operator");
    window.history.replaceState(window.history.state, "", url);
  }
  // За кого сервер разрешил работать (id из ответа на его очередь): пока очередь не загрузилась — только просмотр.
  const [actFor, setActFor] = useState<string | null>(null);
  const [shown, setShown] = useState<{ number: string; fixed: boolean; box?: ProductionBox } | null>(null);
  const [staff, setStaff] = useState<ProductionOperator[]>([]);
  const [staffSite, setStaffSite] = useState("");
  // Список сотрудников: пришёл — полоса с именем; не пришёл (обрыв) — не «Сотрудник не найден», а ошибка с «Повторить»,
  // очередь сотрудника при этом видна. До ответа полосу не рисуем (имя ещё неизвестно).
  const [staffState, setStaffState] = useState<"" | "ok" | "failed">("");
  // Отметка «коробку вернули» на карточке операции открывает её коробку в панели «Коробки на исправление».
  const [boxFocus, setBoxFocus] = useState<{ id: string; seq: number } | null>(null);
  const canEdit = canAct(principal, "production");
  const canOverview = canSee(principal, "production");
  const selectedTask = tasks.find((task) => task.id === selectedTaskId) ?? null;
  const groupedOperations = new Set(cuttingGroups.flatMap((group) => cuttingRows(group).map((row) => `${row.task_id}:${row.operation_id}`)));
  const returnedBoxes = execution.boxes.filter((box) => box.status === "Возвращена");
  // Коробки на исправление — тоже работа оператора: в счётчике вместе с невыполненными операциями.
  const queueCount = tasks.filter((task) => !isDoneCard(task) && !groupedOperations.has(`${task.id}:${task.operations[0]?.id}`)).length
    + cuttingGroups.filter((group) => cuttingRows(group).some((row) => row.state !== "done")).length + returnedBoxes.length;
  // В шапке «Ресурсного планирования» — только живые задания, с подписью (walk 08.12: голое «81» вместе с выполненными).
  const liveTasks = tasks.filter((task) => task.status === "Запущено").length;
  // Последняя загрузка: ответ более старого запроса (другой сотрудник, медленная сеть) не перетирает свежий.
  const loadSeq = useRef(0);
  const loading = useRef(false);

  async function reload() {
    const seq = ++loadSeq.current;
    loading.current = true;
    try {
      // Календарь — вместе с заданиями: полосы сразу встают на смену цеха, а не на смену по умолчанию с последующим скачком.
      const [taskResult, operatorResult, executionResult, calendarResult] = await Promise.all([
        mine ? productionApi.mine(viewAs) : productionApi.list(),
        mine
          ? Promise.resolve({ operators: [{ id: principal.user.id, name: principal.user.name, site: "" }] })
          : canOverview ? productionApi.operators() : Promise.resolve({ operators: [] }),
        mine ? productionApi.execution(viewAs) : Promise.resolve(null),
        !mine && canOverview ? readShopCalendar() : Promise.resolve(null),
      ]);
      const linkedTask = mine ? "" : urlParam("task");
      if (linkedTask && !taskResult.tasks.some((task) => task.id === linkedTask)) {
        const selected = await productionApi.list(linkedTask);
        taskResult.tasks = [...taskResult.tasks, ...selected.tasks];
      }
      if (seq !== loadSeq.current) return;
      setLoadError("");
      setLoadedFor(viewAs);
      if (!mine && canOverview) {
        setCalendarFailed(!calendarResult);
        if (calendarResult) setCalendar(calendarResult);
      }
      setTasks(taskResult.tasks);
      setCuttingGroups((taskResult as { cutting_groups?: CuttingGroup[] }).cutting_groups ?? []);
      setActFor((taskResult as { can_act?: boolean }).can_act ? viewAs : null);
      setOperators(operatorResult.operators);
      setViewerSite((operatorResult as { viewer_site?: string }).viewer_site ?? "");
      if (mine && executionResult) setExecution(executionResult);
      if (!mine && canOverview) {
        // Компетенции — для метки допуска в карточке назначения (prodSkillTag_).
        const skillResult = await productionApi.skills().catch(() => ({ skills: [] as ProductionSkill[] }));
        if (seq === loadSeq.current) setSkills(skillResult.skills);
      }
    } catch (reason) {
      if (seq === loadSeq.current) setLoadError(failureText(reason, "Не удалось загрузить производственные задания"));
    } finally {
      if (seq === loadSeq.current) { loading.current = false; setLoaded(true); }
    }
  }

  // Задания, людей, календарь и компетенции читает только то, что их показывает: «Цех сейчас» читает своё одним запросом.
  const needBoard = mine || !canOverview || view === "plan" || Boolean(selectedTaskId) || showCalendar || showSkills;
  useEffect(() => {
    // Другой сотрудник — чужие карточки не показываем, пока не пришла его очередь.
    if (mine) { setTasks([]); setCuttingGroups([]); setExecution({ session: null, boxes: [] }); setLoadedFor(null); setError(""); }
    if (needBoard) void reload();
  }, [mine, viewAs, needBoard]); // eslint-disable-line react-hooks/exhaustive-deps
  // Планшет весь день открыт на «Моих заданиях»: очередь перечитывается раз в минуту и при возврате на вкладку, но не
  // посреди действия (walk 08.12: вчерашние назначения висели до F5).
  const busyRef = useRef(busy);
  busyRef.current = busy;
  useEffect(() => {
    if (!mine) return;
    const refresh = () => {
      if (document.visibilityState !== "visible" || busyRef.current || loading.current) return;
      void reload();
    };
    const timer = window.setInterval(refresh, QUEUE_REFRESH_MS);
    const back = () => { if (document.visibilityState === "visible") { refresh(); void refreshOpenDowntimes(); } };
    document.addEventListener("visibilitychange", back);
    window.addEventListener("focus", back);
    return () => { window.clearInterval(timer); document.removeEventListener("visibilitychange", back); window.removeEventListener("focus", back); };
  }, [mine, viewAs]); // eslint-disable-line react-hooks/exhaustive-deps
  // Дедлайн проекта — из производственного плана (РП-1): у плитки и задания он подписан отдельно от срока задания.
  const [projectDeadlines, setProjectDeadlines] = useState<ProjectDeadlines>({});
  useEffect(() => {
    if (mine || !canOverview || !needBoard) return;
    productionPlanApi.load()
      .then((result) => setProjectDeadlines(Object.fromEntries(result.rows.map((row) => [row.project.toLowerCase(), { deadline: row.deadline, days_left: row.days_left }]))))
      .catch(() => setProjectDeadlines({}));
  }, [mine, canOverview, needBoard]);
  function loadStaff() {
    productionApi.operators()
      .then((result) => { setStaff(result.operators); setStaffSite(result.viewer_site ?? ""); setStaffState("ok"); })
      .catch(() => setStaffState("failed"));
  }
  useEffect(() => {
    if (!mine || !canOverview) return;
    loadStaff();
  }, [mine, canOverview]); // eslint-disable-line react-hooks/exhaustive-deps
  // Мастер площадки видит монтажников своей площадки, полный доступ — всех.
  const viewable = staff.filter((item) => hasFullAccess(principal) || !staffSite || item.site === staffSite);
  const viewedName = viewable.find((item) => item.id === viewAs)?.name ?? "";
  // ?operator= с чужим или устаревшим id: не «Вид сотрудника  — только просмотр» с пустым именем, а «не найден».
  const viewedMissing = mine && Boolean(viewAs) && staffState === "ok" && !viewedName;
  const viewedWho = viewedName ? ` ${viewedName}` : "";
  const acting = mine && Boolean(viewAs) && actFor === viewAs;
  // «Смотреть как сотрудник» (сеанс): сервер отказывает любой записи — кнопки выключены сразу.
  const readOnly = mine && ((Boolean(viewAs) && !acting) || Boolean(principal.viewing));
  const onBehalfOf = acting ? viewAs : "";
  const canPick = mine && canOverview && viewable.length > 0;

  // Открытое задание живёт в адресе (`&task=`): запись истории на открытие и закрытие, Назад закрывает карточку.
  function openTask(taskId: string, operationId?: string) {
    setSelectedTaskId(taskId); setSelectedOperationId(operationId ?? "");
    writeTaskParam(taskId);
  }
  function closeTask() {
    setSelectedTaskId(""); setSelectedOperationId("");
    writeTaskParam("");
  }
  const tasksRef = useRef(tasks);
  tasksRef.current = tasks;
  useEffect(() => {
    if (mine) return;
    const onPop = () => {
      const id = urlParam("task");
      setSelectedTaskId(id); setSelectedOperationId("");
      if (id && !tasksRef.current.some((item) => item.id === id)) void reload();
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, [mine]); // eslint-disable-line react-hooks/exhaustive-deps
  // Ответ сервера (предупреждения, «Сдвинуто») относится к тому, что на экране: другая вкладка или окно — он снимается.
  useEffect(() => { setNotice(NO_NOTICE); }, [view, selectedTaskId, showCalendar, showSkills]);

  async function mutate(key: string, operation: () => Promise<unknown>) {
    if (busy) return;
    setBusy(key);
    setError("");
    setNotice(NO_NOTICE);
    try {
      const result = await operation();
      if (result && typeof result === "object" && "warnings" in result && Array.isArray(result.warnings) && result.warnings.length) {
        setNotice(splitNotice(result.warnings as string[]));
      }
      await reload();
    } catch (reason) {
      // Сервер отказал (409 — задание успело измениться; 422 — например, работу уже сдали или отменили в другой вкладке):
      // показываем свежее, чтобы карточка не держала «в работе» то, чего уже нет, и следующий клик прошёл.
      if (reason instanceof ApiError && reason.status >= 400 && reason.status < 500) await reload();
      setError(failureText(reason, "Операция с заданием не выполнена"));
    } finally {
      setBusy("");
    }
  }

  return <section className="page production-page">
    <header className="page-head">
      <h1>{mine && viewAs ? "Задания" : mine ? "Мои задания" : "Ресурсное планирование"}</h1>
      {!mine && canOverview && <div className="seg-tabs resource-tabs" role="tablist" aria-label="Ресурсное планирование">
        {RESOURCE_TABS.map(([key, label]) => <button key={key} type="button" role="tab" aria-selected={view === key && !selectedTask}
          className={view === key && !selectedTask ? "on" : ""}
          onClick={() => { if (selectedTask) closeTask(); setView(key); }}>{label}</button>)}
      </div>}
      {/* «Мои задания»: счётчик — невыполненные (выполненные — в «Выполнено · N»), владелец 16.10. */}
      {mine
        ? loadedFor === viewAs && <span className="page-count" title="Невыполненные операции и коробки на исправление">к выполнению: {queueCount}</span>
        : loaded && view === "plan" && <span className="page-count" title="Запущенные задания, без выполненных и отменённых">заданий в работе: {liveTasks}</span>}
      {canPick && <label className="view-as">Сотрудник
        <select aria-label="Сотрудник" style={{ width: "auto" }} value={viewAs} onChange={(event) => pickOperator(event.target.value)}>
          <option value="">Мои задания</option>
          {viewedMissing && <option value={viewAs} disabled>Сотрудник не найден</option>}
          {viewable.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select>
      </label>}
      {canOverview && !mine && canEdit && <div className="page-actions"><button className="secondary" onClick={() => setShowCalendar(true)}>Календарь цеха</button><button className="secondary" onClick={() => setShowSkills(true)}>Компетенции</button></div>}
    </header>
    {/* Планшет: без «Повторить» после обрыва красная полоса висела бы на пустой странице до следующей минуты. */}
    {loadError && !viewedMissing && <div className="error-banner load-error" role="alert"><span>{loadError}</span><button type="button" className="secondary" onClick={() => void reload()}>Повторить</button></div>}
    {error && error !== loadError && <div className="error-banner" role="alert">{error}</div>}
    {!mine && calendarFailed && (selectedTask || view === "plan") && <LoadFailure
      text={calendar ? CALENDAR_STALE : "Календарь цеха не загружен — назначать и переносить работу пока нельзя"} onRetry={() => void reload()} />}
    <PageNoticeView notice={notice} close={() => setNotice(NO_NOTICE)} />
    {mine && canOverview && staffState === "failed" && <div className="error-banner load-error" role="alert"><span>Не удалось загрузить список сотрудников</span><button type="button" className="secondary" onClick={loadStaff}>Повторить</button></div>}
    {mine && viewAs && staffState !== "" && <div className={`view-strip${acting ? " acting" : ""}`} role="status">
      <span>{viewedMissing ? "Сотрудник не найден" : acting ? `Работаете за сотрудника${viewedWho}` : `Вид сотрудника${viewedWho} — только просмотр`}</span>
      <span className="view-strip-actions">
        {viewedMissing && <a className="link-button" href="?section=production" onClick={(event) => {
          if (event.ctrlKey || event.metaKey || event.shiftKey || event.button !== 0) return;
          event.preventDefault();
          window.history.pushState({}, "", "?section=production");
          window.dispatchEvent(new PopStateEvent("popstate"));
        }}>Экран мастера</a>}
        <button type="button" className="secondary" onClick={() => pickOperator("")}>Вернуться к моим заданиям</button>
      </span></div>}
    {/* Сохранённый календарь сразу на доске: отгул и свободные часы — без F5 (walk 08.12). */}
    {showCalendar && canEdit && loaded && <LazyPart frame={windowFrame("Календарь цеха", () => setShowCalendar(false))}>
      <CalendarForm operators={operators} close={() => { setShowCalendar(false); void reload(); }} /></LazyPart>}
    {showSkills && canEdit && loaded && <LazyPart frame={windowFrame("Компетенции", () => setShowSkills(false))}>
      <SkillsForm operators={operators} close={() => { setShowSkills(false); void reload(); }} /></LazyPart>}
    {!mine && canOverview && SHOW_TRACEABILITY && <TraceabilitySearch />}
    {/* «Коробки на подтверждение» убраны (владелец, 13.10.2026: «ОТК подтверждает и все»): сданная коробка сразу идёт
        на вход следующей операции, коробку последней операции принимает или возвращает «Очередь ОТК». */}
    {/* Идущая работа вне очереди и коробки, которые вернули с ОТК, — срочное: над очередью, а не под «Выполнено»
        (walk 08.12: панель начиналась на 868 px из 900 на планшете). */}
    {/* key: у другого сотрудника — своя очередь с нуля (открытая форма «Начать» чужой карточки не переезжает к своим). */}
    {mine && !viewedMissing && <OperatorExecution key={`run:${viewAs}`} focusBox={boxFocus} execution={execution} tasks={tasks} busy={Boolean(busy)} mutate={mutate} readOnly={readOnly} ownerName={viewAs ? viewedName : ""} onBehalfOf={onBehalfOf}
      onSubmitted={(number, box) => setShown({ number, box, fixed: false })} onCorrected={(number, box) => setShown({ number, box, fixed: true })} />}
    {mine && !viewedMissing && <MyQueue key={`queue:${viewAs}`} onShowBox={(id) => setBoxFocus((current) => ({ id, seq: (current?.seq ?? 0) + 1 }))} principal={principal} tasks={tasks} cuttingGroups={cuttingGroups} returnedBoxes={returnedBoxes} master={canOverview} session={execution.session} busy={busy} mutate={mutate} readOnly={readOnly} onBehalfOf={onBehalfOf} onSubmitted={(number, box) => setShown({ number, box, fixed: false })} />}
    {shown && <ShownBox shown={shown} boxes={execution.boxes} tasks={tasks} close={() => setShown(null)} />}
    {!mine && selectedTask && <LazyPart key={selectedTask.id}><TaskDetail
      key={`${selectedTask.id}:${selectedTask.version}`}
      task={selectedTask}
      project={projectDeadlines[selectedTask.project.toLowerCase()]}
      initialOperationId={selectedOperationId}
      tasks={tasks}
      operators={ownSite(operators, viewerSite, selectedTask)}
      skills={skills}
      absences={absences}
      holidays={holidays}
      shift={shift}
      week={week}
      setWeek={setWeek}
      canEdit={canEdit}
      canAssign={calendar !== null}
      busy={busy}
      mutate={mutate}
      back={closeTask}
    /></LazyPart>}
    {!mine && !selectedTask && canOverview && view === "now" && <ShopNow principal={principal}
      openTask={openTask}
      openPlan={() => setView("plan")} openSkills={canEdit ? () => setShowSkills(true) : undefined} />}
    {!mine && !selectedTask && canOverview && view === "deadlines" && <DeadlinesTab principal={principal}
      openPlan={(project) => { setUrlParam("project", project); setView("plan"); }} />}
    {!mine && !selectedTask && loaded && canOverview && view === "plan" && <LazyPart><ResourceBoard
      tasks={tasks} operators={operators} site={viewerSite} skills={skills} absences={absences}
      shift={shift} calendarMissing={calendar === null} holidays={holidays} projectDeadlines={projectDeadlines}
      canEdit={canEdit && calendar !== null} busy={busy} mutate={mutate}
      openProject={canSee(principal, "projects") ? (project) => openPlace("projects", { project }) : undefined}
      openTask={openTask}
    /></LazyPart>}
    {mine && !viewedMissing && loadedFor === viewAs && !loadError && !tasks.length && !cuttingGroups.length && !(execution.session && !execution.session.cutting_group_id) && !returnedBoxes.length && <div className="empty">{viewAs ? "Операции сотруднику не назначены." : canPick ? "Вам операции не назначены. Выберите сотрудника, чтобы увидеть его задания." : "Операции вам пока не назначены — мастер назначает их в «Ресурсном планировании»."}</div>}
  </section>;
}

type ResourceView = "now" | "plan" | "deadlines";
const RESOURCE_VIEWS: readonly ResourceView[] = ["now", "plan", "deadlines"];
const RESOURCE_TABS: ReadonlyArray<readonly [ResourceView, string]> = [
  ["now", "Цех сейчас"], ["plan", "План по людям"], ["deadlines", "Сроки проектов"],
];

// Поиск родословной отложен владельцем 29.09: сначала распределение задач из техкарт, прослеживаемость — потом.
// Бэкенд и данные на месте; вернуть блок — поставить true.
const SHOW_TRACEABILITY = false;

/** Как часто открытая очередь перечитывается сама. */
const QUEUE_REFRESH_MS = 60_000;

function TraceabilitySearch() {
  const [query, setQuery] = useState("");
  const [result, setResult] = useState<Awaited<ReturnType<typeof productionApi.traceability>> | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function search() {
    if (!query.trim()) return;
    setBusy(true); setError("");
    try { setResult(await productionApi.traceability(query.trim())); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "Родословная не найдена"); }
    finally { setBusy(false); }
  }
  const labels = new Map(result?.nodes.map((node) => [node.key, node.label]) ?? []);
  return <div className="panel traceability-search">
    <div className="manual-stock-head"><div><h2>Прослеживаемость</h2><small>Серийный номер, коробка, входной ГРН или ГРН готовой продукции</small></div></div>
    <div className="search-row"><input aria-label="Поиск родословной" value={query} onChange={(event) => setQuery(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") void search(); }} placeholder="Например, 104233-2" /><button className="secondary" disabled={busy || !query.trim()} onClick={() => void search()}>Найти цепочку</button></div>
    {error && <div className="error-banner" role="alert">{error}</div>}
    {result && !result.nodes.length && <div className="empty">Связей по этому номеру не найдено.</div>}
    {result && result.nodes.length > 0 && <div className="genealogy-result">
      <div className="box-grid">{result.nodes.map((node) => <div className="production-box" key={node.key}><strong>{node.label}</strong><span className="status">{({ material: "Материал", box: "Коробка", serial: "Серийный номер", finished_goods: "Готовая продукция" } as Record<string, string>)[node.kind] ?? node.kind}</span><small>{node.details}</small></div>)}</div>
      <div className="genealogy-edges">{result.edges.map((edge, index) => <div key={`${edge.source}:${edge.target}:${index}`}><strong>{labels.get(edge.source) ?? edge.source}</strong><span>→ {edge.relation} · {edge.quantity} →</span><strong>{labels.get(edge.target) ?? edge.target}</strong></div>)}</div>
    </div>}
  </div>;
}

function duration(seconds: number) {
  if (seconds < 60) return `${seconds} сек`;
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.ceil((seconds % 3600) / 60);
  return hours ? `${hours} ч ${minutes} мин` : `${minutes} мин`;
}

/** Рамка окна, пока его код качается: то же имя и «×». */
const windowFrame = (label: string, close: () => void) => (content: ReactNode) =>
  <PageWindow label={label} size="table" close={close}><div className="panel">
    <div className="manual-stock-head"><div><h2>{label}</h2></div><button type="button" className="win-x" aria-label="Закрыть" onClick={close}>×</button></div>
    {content}</div></PageWindow>;
