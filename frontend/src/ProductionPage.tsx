import { cuttingRows, type CuttingGroup } from "./cuttingGroups";
import { useEffect, useState } from "react";
import { ApiError, productionApi, productionPlanApi, type Principal, type ProductionAbsence, type ProductionBox, type ProductionOperator, type ProductionShift, type ProductionSkill, type ProductionTask, type ProductionWorkSession } from "./api";
import { canAct, canSee, hasFullAccess, openPlace, urlParam } from "./navigation";
import { PageWindow } from "./PageWindow";
import { ResourceBoard } from "./ResourceBoard";
import type { ProjectDeadlines } from "./masterBoardModel";
import { CalendarForm, SkillsForm } from "./ProductionCalendarSkills";
import { MyQueue, isDoneCard } from "./ProductionQueue";
import { TaskDetail, ownSite } from "./ProductionTaskCard";
import { OperatorExecution, ShownBox } from "./ProductionWorkForms";
export { clock, workedSeconds } from "./productionTime";
export { isDoneCard, ownPieces, spanText, cardNorm, handedText } from "./ProductionQueue";
export { etkRevisionNotice, goodPrefill } from "./ProductionWorkForms";

export function ProductionPage({ principal, mine = false }: { principal: Principal; mine?: boolean }) {
  const [tasks, setTasks] = useState<ProductionTask[]>([]);
  const [cuttingGroups, setCuttingGroups] = useState<CuttingGroup[]>([]);
  const [operators, setOperators] = useState<ProductionOperator[]>([]);
  const [viewerSite, setViewerSite] = useState("");
  const [execution, setExecution] = useState<{ session: ProductionWorkSession | null; boxes: ProductionBox[] }>({ session: null, boxes: [] });
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState("");
  const [showCalendar, setShowCalendar] = useState(false);
  const [showSkills, setShowSkills] = useState(false);
  const [holidays, setHolidays] = useState<string[]>([]);
  const [skills, setSkills] = useState<ProductionSkill[]>([]);
  const [absences, setAbsences] = useState<ProductionAbsence[]>([]);
  const [shift, setShift] = useState<ProductionShift | null>(null);
  const [selectedTaskId, setSelectedTaskId] = useState(() => mine ? "" : urlParam("task"));
  const [selectedOperationId, setSelectedOperationId] = useState("");
  const [week, setWeek] = useState(0);
  // Сотрудник: планировщик выбирает монтажника и видит его очередь и коробки как он сам. Мастер его площадки и полный
  // доступ работают за него (владелец, 12.10.2026: «мне нужен полный функционал от неё»), остальные — только смотрят.
  const [viewAs, setViewAs] = useState("");
  // За кого сервер разрешил работать (id из ответа на его очередь): пока очередь не загрузилась — только просмотр.
  const [actFor, setActFor] = useState<string | null>(null);
  const [shown, setShown] = useState<{ number: string; fixed: boolean; box?: ProductionBox } | null>(null);
  const [staff, setStaff] = useState<ProductionOperator[]>([]);
  const [staffSite, setStaffSite] = useState("");
  const canEdit = canAct(principal, "production");
  const canOverview = canSee(principal, "production");
  const selectedTask = tasks.find((task) => task.id === selectedTaskId) ?? null;
  const groupedOperations = new Set(cuttingGroups.flatMap((group) => cuttingRows(group).map((row) => `${row.task_id}:${row.operation_id}`)));
  const queueCount = tasks.filter((task) => !isDoneCard(task) && !groupedOperations.has(`${task.id}:${task.operations[0]?.id}`)).length
    + cuttingGroups.filter((group) => cuttingRows(group).some((row) => row.state !== "done")).length;

  async function reload() {
    setError("");
    try {
      const [taskResult, operatorResult, executionResult] = await Promise.all([
        mine ? productionApi.mine(viewAs) : productionApi.list(),
        mine
          ? Promise.resolve({ operators: [{ id: principal.user.id, name: principal.user.name, site: "" }] })
          : canOverview ? productionApi.operators() : Promise.resolve({ operators: [] }),
        mine ? productionApi.execution(viewAs) : Promise.resolve(null),
      ]);
      const linkedTask = mine ? "" : urlParam("task");
      if (linkedTask && !taskResult.tasks.some((task) => task.id === linkedTask)) {
        const selected = await productionApi.list(linkedTask);
        taskResult.tasks = [...taskResult.tasks, ...selected.tasks];
      }
      setTasks(taskResult.tasks);
      setCuttingGroups((taskResult as { cutting_groups?: CuttingGroup[] }).cutting_groups ?? []);
      setActFor((taskResult as { can_act?: boolean }).can_act ? viewAs : null);
      setOperators(operatorResult.operators);
      setViewerSite((operatorResult as { viewer_site?: string }).viewer_site ?? "");
      if (mine && executionResult) setExecution(executionResult);
      if (!mine && canOverview) {
        // Праздники — для подсветки Ганта, компетенции — для метки допуска в карточке назначения (prodSkillTag_).
        const [calendarResult, skillResult] = await Promise.all([
          productionApi.calendar().catch(() => ({ holidays: [] as string[], absences: [] as ProductionAbsence[], shift: null as ProductionShift | null })),
          productionApi.skills().catch(() => ({ skills: [] as ProductionSkill[] })),
        ]);
        setHolidays(calendarResult.holidays);
        setAbsences(calendarResult.absences ?? []);
        setShift(calendarResult.shift ?? null);
        setSkills(skillResult.skills);
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Не удалось загрузить производственные задания");
    } finally {
      setLoaded(true);
    }
  }

  useEffect(() => { void reload(); }, [mine, viewAs]);
  // Дедлайн проекта — из производственного плана (РП-1): у плитки и задания он подписан отдельно от срока задания.
  const [projectDeadlines, setProjectDeadlines] = useState<ProjectDeadlines>({});
  useEffect(() => {
    if (mine || !canOverview) return;
    productionPlanApi.load()
      .then((result) => setProjectDeadlines(Object.fromEntries(result.rows.map((row) => [row.project.toLowerCase(), { deadline: row.deadline, days_left: row.days_left }]))))
      .catch(() => setProjectDeadlines({}));
  }, [mine, canOverview]);
  useEffect(() => {
    if (!mine || !canOverview) return;
    productionApi.operators().then((result) => { setStaff(result.operators); setStaffSite(result.viewer_site ?? ""); }).catch(() => undefined);
  }, [mine, canOverview]);
  // Мастер площадки видит монтажников своей площадки, полный доступ — всех.
  const viewable = staff.filter((item) => hasFullAccess(principal) || !staffSite || item.site === staffSite);
  const viewedName = viewable.find((item) => item.id === viewAs)?.name ?? "";
  const acting = mine && Boolean(viewAs) && actFor === viewAs;
  const readOnly = mine && Boolean(viewAs) && !acting;
  const onBehalfOf = acting ? viewAs : "";
  const canPick = mine && canOverview && viewable.length > 0;

  async function mutate(key: string, operation: () => Promise<unknown>) {
    if (busy) return;
    setBusy(key);
    setError("");
    setNotice("");
    try {
      const result = await operation();
      if (result && typeof result === "object" && "warnings" in result && Array.isArray(result.warnings) && result.warnings.length) {
        setNotice(result.warnings.join(" "));
      }
      await reload();
    } catch (reason) {
      // Задание успело измениться (монтажник взял или сдал работу, другой мастер) — показываем свежее, чтобы
      // следующий клик прошёл.
      if (reason instanceof ApiError && reason.status === 409) await reload();
      setError(reason instanceof Error ? reason.message : "Операция с заданием не выполнена");
    } finally {
      setBusy("");
    }
  }

  return <section className="page production-page">
    <header className="page-head">
      <h1>{mine && viewAs ? "Задания" : mine ? "Мои задания" : "Ресурсное планирование"}</h1>
      {/* «Мои задания»: счётчик — невыполненные (выполненные — в «Выполнено · N»), владелец 16.10. */}
      {mine
        ? <span className="page-count" title="Невыполненных операций">{queueCount}</span>
        : <span className="page-count">{tasks.length}</span>}
      {canPick && <label className="view-as">Сотрудник
        <select aria-label="Сотрудник" style={{ width: "auto" }} value={viewAs} onChange={(event) => setViewAs(event.target.value)}>
          <option value="">Мои задания</option>
          {viewable.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select>
      </label>}
      {canOverview && !mine && canEdit && <div className="page-actions"><button className="secondary" onClick={() => setShowCalendar(true)}>Календарь цеха</button><button className="secondary" onClick={() => setShowSkills(true)}>Компетенции</button></div>}
    </header>
    {error && <div className="error-banner" role="alert">{error}</div>}
    {notice && <div className="success-banner">{notice}</div>}
    {mine && viewAs && <div className={`view-strip${acting ? " acting" : ""}`} role="status"><span>{acting ? `Работаете за сотрудника ${viewedName}` : `Вид сотрудника ${viewedName} — только просмотр`}</span><button type="button" className="secondary" onClick={() => setViewAs("")}>Вернуться к моим заданиям</button></div>}
    {showCalendar && canEdit && <PageWindow label="Календарь цеха" close={() => setShowCalendar(false)}><CalendarForm operators={operators} close={() => setShowCalendar(false)} /></PageWindow>}
    {showSkills && canEdit && <PageWindow label="Компетенции" width={1280} close={() => { setShowSkills(false); void reload(); }}><SkillsForm operators={operators} close={() => { setShowSkills(false); void reload(); }} /></PageWindow>}
    {!mine && canOverview && SHOW_TRACEABILITY && <TraceabilitySearch />}
    {/* «Коробки на подтверждение» убраны (владелец, 13.10.2026: «ОТК подтверждает и все»): сданная коробка сразу идёт
        на вход следующей операции, коробку последней операции принимает или возвращает «Очередь ОТК». */}
    {mine && <MyQueue principal={principal} tasks={tasks} cuttingGroups={cuttingGroups} master={canOverview} session={execution.session} busy={busy} mutate={mutate} readOnly={readOnly} onBehalfOf={onBehalfOf} onSubmitted={(number, box) => setShown({ number, box, fixed: false })} />}
    {mine && <OperatorExecution execution={execution} tasks={tasks} busy={Boolean(busy)} mutate={mutate} readOnly={readOnly} ownerName={viewAs ? viewedName : ""} onBehalfOf={onBehalfOf}
      onSubmitted={(number, box) => setShown({ number, box, fixed: false })} onCorrected={(number, box) => setShown({ number, box, fixed: true })} />}
    {shown && <ShownBox shown={shown} boxes={execution.boxes} tasks={tasks} close={() => setShown(null)} />}
    {!mine && selectedTask && <TaskDetail
      key={`${selectedTask.id}:${selectedTask.version}`}
      task={selectedTask}
      project={projectDeadlines[selectedTask.project.toLowerCase()]}
      initialOperationId={selectedOperationId}
      tasks={tasks}
      operators={ownSite(operators, viewerSite, selectedTask)}
      skills={skills}
      holidays={holidays}
      week={week}
      setWeek={setWeek}
      canEdit={canEdit}
      busy={busy}
      mutate={mutate}
      back={() => { setSelectedTaskId(""); setSelectedOperationId(""); }}
    />}
    {!mine && !selectedTask && loaded && canOverview && <ResourceBoard
      tasks={tasks} operators={operators} site={viewerSite} skills={skills} absences={absences}
      shift={shift} holidays={holidays} projectDeadlines={projectDeadlines}
      canEdit={canEdit} busy={busy} mutate={mutate}
      openProject={canSee(principal, "projects") ? (project) => openPlace("projects", { project }) : undefined}
      openTask={(taskId, operationId) => { setSelectedTaskId(taskId); setSelectedOperationId(operationId ?? ""); }}
    />}
    {mine && loaded && !tasks.length && !cuttingGroups.length && <div className="empty">{viewAs ? "Операции сотруднику не назначены." : canPick ? "Вам операции не назначены. Выберите сотрудника, чтобы увидеть его задания." : "Операции вам пока не назначены — мастер назначает их в «Ресурсном планировании»."}</div>}
  </section>;
}

// Поиск родословной отложен владельцем 29.09: сначала распределение задач из техкарт, прослеживаемость — потом.
// Бэкенд и данные на месте; вернуть блок — поставить true.
const SHOW_TRACEABILITY = false;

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

export function hours(seconds: number) {
  const value = (Number(seconds) || 0) / 3600;
  return `${(value < 10 ? value.toFixed(1) : String(Math.round(value))).replace(".", ",")} ч`;
}
