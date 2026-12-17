import { useEffect, useRef, useState } from "react";
import { ProductionMachinePicker, type MachineSelection } from "./ProductionMachinePicker";
import { productionApi, type ProductionOperation, type ProductionOperator, type ProductionSkill, type ProductionTask } from "./api";
import { Gantt, type GanttBar, type GanttRow } from "./Gantt";
import { formatDay, formatMoment } from "./format";
import { parseServerTime, toServerWall } from "./serverTime";
import type { ProjectDeadlines } from "./masterBoardModel";
import { DowntimeControl } from "./DowntimeControl";
import { JobPanel } from "./JobPlan";
import { StatusChip } from "./StatusChip";
import { deadlineChips, feedsText, isNetwork, requiredNote, requiredOf, taskItemLabel, windowText } from "./productionGraph";
import { hours } from "./productionShared";
import { ReworkList, ShortCloseWindow } from "./TaskShortfall";
import { taskShortfall, type ShortTask } from "./productionShortApi";
import { assignChecked, cancelConsequences, noticeKind, noticeLine, staleWarning, startProblems, type CheckedPlan, type DatedVariant, type StartNotice } from "./taskCardApi";
import { ConfirmWindow } from "./TaskCardWindows";

// Мастер площадки ставит только своих (назначенных раньше оставляем, чтобы были видны); без площадки — всех.
export function ownSite(operators: ProductionOperator[], site: string, task: ProductionTask | null) {
  if (!site) return operators;
  const assigned = new Set(task?.operations.flatMap((operation) => operation.operator_ids) ?? []);
  return operators.filter((operator) => operator.site === site || assigned.has(operator.id));
}


function factText(task: ProductionTask, operation: ProductionOperation) {
  const fact = operation.fact;
  const processed = Number(fact?.processed ?? 0);
  const main = processed ? `сдано ${fact?.good} из ${requiredOf(task, operation)}${Number(fact?.defect) ? `, брак ${fact?.defect}` : ""}` : "факта нет";
  const ok = Number(operation.wip?.ok ?? 0);
  const closed = Number(operation.wip?.closed ?? 0);
  return main + (ok || closed ? ` · в коробках ${ok}${closed ? ` + ${closed} ждут ОТК` : ""}` : "");
}

// Задание (prodRenderTask_): Гант операций с фактом, авторасчёт, отмена; клик по операции — карточка назначения.
export function TaskDetail({ task, project, initialOperationId = "", tasks, operators, skills, holidays, week, setWeek, canEdit, busy, mutate, back }: {
  task: ProductionTask;
  project?: ProjectDeadlines[string];
  initialOperationId?: string;
  tasks: ProductionTask[];
  operators: ProductionOperator[];
  skills: ProductionSkill[];
  holidays: string[];
  week: number;
  setWeek: (value: number) => void;
  canEdit: boolean;
  busy: string;
  mutate: (key: string, operation: () => Promise<unknown>) => Promise<void>;
  back: () => void;
}) {
  const [operationId, setOperationId] = useState(initialOperationId);
  const cancelled = task.status === "Отменено";
  const done = task.status === "Выполнено";
  const edit = canEdit && !cancelled && !done;
  // «Выполнено» у цеха — когда финальный этап сдал тираж (сервер проверяет то же); у площадки — по «Сдано N шт».
  const final = task.operations.find((item) => item.final) ?? task.operations[task.operations.length - 1];
  const finalDone = Boolean(final) && Number(final.fact?.good ?? 0) >= Number(final.required_quantity ?? task.quantity);
  // Финальный этап сдал часть тиража (брак выше по этапам): мастер закрывает с недостачей, подтвердив число в окне.
  const shortfall = taskShortfall(task as ShortTask);
  const [closingShort, setClosingShort] = useState(false);
  // Отмена, возврат из «Отменено» и возврат из «Выполнено» — окно ERP с последствиями, не окно браузера (PROD-14).
  const [confirming, setConfirming] = useState<"cancel" | "restore" | "reopen" | null>(null);
  const refresh = (result?: unknown) => mutate(`short:${task.id}`, async () => result);
  const nameOf = (id: string) => operators.find((operator) => operator.id === id)?.name ?? id;
  const operation = task.operations.find((item) => item.id === operationId) ?? null;
  const rows: GanttRow[] = task.operations.map((item) => ({
    key: item.id,
    onClick: edit ? () => setOperationId(item.id) : undefined,
    label: <><b>{item.position}</b> {item.stage}{item.code ? <small className="op-code">{item.code}</small> : null}</>,
    sublabel: <>{item.operator_ids.length ? item.operator_ids.map(nameOf).join(", ") : "не назначено"} · норма {hours(item.norm_seconds)}{feedsText(task, item) && <div>{feedsText(task, item)}</div>}<div>{factText(task, item)}{item.state ? ` · ${item.state}` : ""}</div></>,
    bars: [{
      start: item.planned_start, finish: item.planned_finish,
      title: `${windowText(item.planned_start, item.planned_finish)}${feedsText(task, item) ? ` · ${feedsText(task, item)}` : ""}`,
      text: item.operator_ids.map((id) => nameOf(id).split(" ")[0]).join(", "),
    }],
  }));
  function confirmed() {
    const action = confirming;
    setConfirming(null);
    if (action === "reopen") void mutate(`done:${task.id}`, () => productionApi.setDone(task.id, task.version, false));
    else if (action) void mutate(task.id, () => productionApi.cancel(task.id, task.version, action === "restore"));
  }
  return <div className="panel production-card">
    <button className="secondary small" onClick={back}>← Экран мастера</button>
    <div className="procurement-title">
      <div><strong>{task.number} · {taskItemLabel(task)}{task.name ? ` · ${task.name}` : ""}</strong><small>кол-во {task.quantity}{task.deadline ? ` · срок задания ${formatDay(task.deadline)}` : ""}{project?.deadline ? ` · дедлайн проекта ${formatDay(project.deadline)}` : ""} · запущено {formatMoment(task.created_at)}{task.handed_to ? ` · отдано в ${task.handed_to}` : ""}{done && (task as ShortTask).finished_short ? ` · закрыто с недостачей ${(task as ShortTask).finished_short} шт` : ""}{edit && !task.handed_to ? " · нажмите на операцию, чтобы назначить операторов" : ""}</small>
        {!done && !cancelled && <div className="task-deadlines">{deadlineChips(project, task.deadline).map((chip) => <StatusChip key={chip.kind} tone={chip.tone} title={chip.title}>{chip.text}</StatusChip>)}</div>}</div>
      <StatusChip status={task.status} />
    </div>
    {!done && !cancelled && <DowntimeControl taskId={task.id} performerId="" wholeTask master={canEdit} readOnly={!canEdit} />}
    {canEdit && <div className="page-actions">
      {edit && !task.handed_to && <SchedulePlanner task={task} operators={operators} busy={Boolean(busy)} mutate={mutate} />}
      {edit && !task.handed_to && finalDone && <button className="primary small" disabled={Boolean(busy)} onClick={() => void mutate(`done:${task.id}`, () => productionApi.setDone(task.id, task.version, true))}>Отметить «Выполнено»</button>}
      {edit && !task.handed_to && !finalDone && shortfall.good > 0 && <button className="secondary small" disabled={Boolean(busy)} onClick={() => setClosingShort(true)}>Выполнено с недостачей {shortfall.short} шт…</button>}
      {done && <button className="secondary small" disabled={Boolean(busy)} onClick={() => setConfirming("reopen")}>Вернуть в работу</button>}
      {!done && <button className="secondary small" disabled={Boolean(busy)} onClick={() => setConfirming(cancelled ? "restore" : "cancel")}>{cancelled ? "Вернуть в работу" : "Отменить задание"}</button>}
    </div>}
    {!cancelled && !task.handed_to && <ReworkList task={task as ShortTask} canAct={edit} refresh={refresh}
      names={Object.fromEntries(operators.map((operator) => [operator.id, operator.name]))} />}
    {confirming && <ConfirmWindow
      title={confirming === "cancel" ? "Отменить задание?" : "Вернуть задание в работу?"}
      subject={<><b>{task.number} · {taskItemLabel(task)}</b> × {task.quantity}</>}
      lines={confirming === "cancel" ? cancelConsequences(task, nameOf)
        : ["Задание снова станет «Запущено», операции и назначения на месте.", ...(confirming === "reopen" ? ["Отметка «Выполнено» снимется."] : [])]}
      confirmLabel={confirming === "cancel" ? "Отменить задание" : "Вернуть в работу"} cancelLabel={confirming === "cancel" ? "Не отменять" : "Отмена"}
      danger={confirming === "cancel"} busy={Boolean(busy)} onConfirm={confirmed} close={() => setConfirming(null)} />}
    {closingShort && <ShortCloseWindow task={task as ShortTask} close={() => setClosingShort(false)} refresh={refresh} />}
    {!cancelled && <JobPanel task={task} operators={operators} canEdit={canEdit} busy={Boolean(busy)} mutate={mutate} />}
    <Gantt rows={rows} labelHead="Операция" week={week} onWeekChange={setWeek} holidays={holidays} />
    {operation && edit && <AssignCard
      task={task} operation={operation} tasks={tasks} operators={operators} skills={skills}
      holidays={holidays} week={week} setWeek={setWeek} busy={Boolean(busy)} mutate={mutate}
      close={() => setOperationId("")}
    />}
  </div>;
}

// Метка допуска у оператора (prodSkillTag_): кода нет в матрице — ничего; нет допуска — красным; иначе звёзды и коэффициент.
function SkillTag({ skills, code, operatorId }: { skills: ProductionSkill[]; code: string; operatorId: string }) {
  const byCode = skills.filter((item) => item.operation_code === code);
  if (!byCode.length) return null;
  const skill = byCode.find((item) => item.operator_id === operatorId);
  if (!skill || !skill.allowed) return <small className="danger-text"> нет допуска</small>;
  const coefficient = Number(skill.coefficient);
  return <small> {"★".repeat(skill.stars)}{coefficient !== 1 ? ` ×${String(coefficient).replace(".", ",")}` : ""}</small>;
}

// Карточка операции (prodAssignCard_): строки Ганта — операторы с их загрузкой, превью плана считает сервер (dry).
function AssignCard({ task, operation, tasks, operators, skills, holidays, week, setWeek, busy, mutate, close }: {
  task: ProductionTask;
  operation: ProductionOperation;
  tasks: ProductionTask[];
  operators: ProductionOperator[];
  skills: ProductionSkill[];
  holidays: string[];
  week: number;
  setWeek: (value: number) => void;
  busy: boolean;
  mutate: (key: string, operation: () => Promise<unknown>) => Promise<void>;
  close: () => void;
}) {
  const [selected, setSelected] = useState<string[]>(operation.operator_ids);
  // Пустой старт — первое свободное время (сервер считает от «сейчас»): сохранённый старт этапа в поле не подставляем.
  const [start, setStart] = useState("");
  const [preview, setPreview] = useState<CheckedPlan | null>(null);
  // Предупреждения о старте, которые сервер вернул вместо записи: ждём «Назначить всё равно» или «Изменить».
  const [asking, setAsking] = useState<StartNotice[] | null>(null);
  const [planError, setPlanError] = useState("");
  const [machines, setMachines] = useState<MachineSelection | null>(null);
  const machineKey = JSON.stringify([task.id, task.version, operation.id, [...selected].sort()]);
  const machinesReady = !selected.length || (machines?.key === machineKey && machines.ready);
  const sequence = useRef(0);

  useEffect(() => {
    const current = ++sequence.current;
    setPlanError("");
    if (!selected.length || !machinesReady) { setPreview(null); return; }
    const timer = window.setTimeout(() => {
      assignChecked(task.id, operation.id, task.version, selected, start ? toServerWall(new Date(start)) : null, { dry: true, machineBindings: machines?.bindings })
        .then((result) => { if (current === sequence.current) setPreview(result.plan); })
        .catch((reason) => { if (current === sequence.current) { setPreview(null); setPlanError(reason instanceof Error ? reason.message : "План не рассчитан"); } });
    }, 350);
    return () => window.clearTimeout(timer);
  }, [machineKey, machinesReady, JSON.stringify(machines?.bindings), start]);

  const previewLines = preview ? [...new Set(startProblems(preview).map((item) => noticeLine(item)))] : [];
  // Сначала без записи (`confirm=false`): есть предупреждения о старте — окно подтверждения, иначе назначено сразу.
  function save(confirm: boolean) {
    return mutate(operation.id, async () => {
      if (!machinesReady) return undefined;
      const result = await assignChecked(task.id, operation.id, task.version, selected, start ? toServerWall(new Date(start)) : null,
        { confirm, machineBindings: selected.length ? machines?.bindings : undefined });
      if (result.plan.saved === false) { setAsking(startProblems(result.plan)); return undefined; }
      close();
      return result;
    });
  }

  const live = tasks.filter((item) => item.status !== "Отменено");
  const rows: GanttRow[] = [];
  let site: string | null = null;
  for (const operator of operators) {
    if (operator.site !== site) {
      site = operator.site;
      rows.push({ key: `site:${site}`, label: <b>{site || "Без площадки"}</b>, bars: [] });
    }
    const bars: GanttBar[] = live.flatMap((item) => item.operations
      .filter((other) => !(item.id === task.id && other.id === operation.id) && other.operator_ids.includes(operator.id))
      .map((other) => ({
        start: other.planned_start, finish: other.planned_finish, tone: "busy",
        text: `${item.number} · ${other.position}`,
        title: `${item.number} · этап ${other.position} ${other.stage}: ${formatMoment(other.planned_start)} – ${formatMoment(other.planned_finish)}${feedsText(item, other) ? ` · ${feedsText(item, other)}` : ""}`,
      })));
    if (selected.includes(operator.id) && preview?.start) {
      bars.push({ start: preview.start, finish: preview.finish, tone: "new", text: "этот этап", title: `${formatMoment(preview.start)} – ${formatMoment(preview.finish)}` });
    }
    rows.push({
      key: operator.id,
      label: <label className="pa-who"><input type="checkbox" aria-label={`Назначить ${operator.name}`} checked={selected.includes(operator.id)} onChange={(event) => setSelected((current) => event.target.checked ? [...current, operator.id] : current.filter((id) => id !== operator.id))} />{operator.name}<SkillTag skills={skills} code={operation.code} operatorId={operator.id} /></label>,
      bars,
    });
  }

  return <div className="panel assign-card">
    <div className="manual-stock-head"><div><h2>{task.number} · этап {operation.position} · {operation.stage}</h2><small>{taskItemLabel(task)} × {task.quantity}{requiredNote(task, operation)}{feedsText(task, operation) ? ` · ${feedsText(task, operation)}` : ""} · норма {hours(operation.norm_seconds)} на одного{operation.description ? ` · ${operation.description}` : ""}</small></div><button className="link-button" onClick={close}>Отмена</button></div>
    <div className="pa-ctl"><label>Плановый старт<input aria-label={`Старт этапа ${operation.position}`} type="datetime-local" value={start} onChange={(event) => setStart(event.target.value)} /></label><small className="tc-hint" role="status">{start
      ? "время задано вами"
      : preview?.start ? `первое свободное время: ${formatMoment(preview.start)}` : "пусто — первое свободное время выбранных операторов"}
      {!start && operation.planned_start ? ` · сейчас стоит ${windowText(operation.planned_start, operation.planned_finish)}` : ""}</small></div>
    <Gantt rows={rows} labelHead="Оператор" week={week} onWeekChange={setWeek} holidays={holidays} />
    {selected.length > 0 && <ProductionMachinePicker selectionKey={machineKey} taskId={task.id} operationId={operation.id}
      version={task.version} operatorIds={selected} onChange={setMachines} />}
    <div className={`pa-plan${planError ? " err" : ""}`} role="status">
      {planError || (!selected.length
        ? `Операторы не выбраны${operation.operator_ids.length ? " — «Назначить» снимет назначение." : "."}`
        : preview ? <><b>План:</b> {formatMoment(preview.start)} → {formatMoment(preview.finish)}{previewLines.length > 0 && <ul className="tc-lines warn">{previewLines.map((warning) => <li key={warning}>{warning}</li>)}</ul>}</> : "Считаю план…")}
    </div>
    <div className="form-actions"><button className="primary" disabled={busy || !machinesReady} onClick={() => void save(false)}>Назначить</button></div>
    {asking && <ConfirmWindow title="Назначить с предупреждениями?" subject={<b>{task.number} · этап {operation.position} · {operation.stage}</b>}
      lines={asking.map((item) => <><span className="task-notice-kind">{noticeKind(item.kind)}</span>{noticeLine(item)}</>)} warn
      confirmLabel="Назначить всё равно" cancelLabel="Изменить" busy={busy} onConfirm={() => { setAsking(null); void save(true); }} close={() => setAsking(null)} />}
  </div>;
}

// Авторасчёт (prodAutoPlanModal_): бригада до 3, варианты по передаточной партии, по умолчанию — самый ранний финиш.
function SchedulePlanner({ task, operators, busy, mutate }: {
  task: ProductionTask;
  operators: ProductionOperator[];
  busy: boolean;
  mutate: (key: string, operation: () => Promise<unknown>) => Promise<void>;
}) {
  const [show, setShow] = useState(false);
  const [replan, setReplan] = useState(false);
  const [maxCrew, setMaxCrew] = useState(1);
  const [variants, setVariants] = useState<DatedVariant[]>([]);
  const [machines, setMachines] = useState<Record<string, MachineSelection>>({});
  const [pick, setPick] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const names = new Map(operators.map((operator) => [operator.id, operator.name]));
  const stages = new Map(task.operations.map((operation) => [operation.position, operation.stage]));
  const feeds = new Map(task.operations.map((operation) => [operation.id, feedsText(task, operation)]));

  useEffect(() => {
    if (!show) return;
    let active = true;
    setLoading(true); setError(""); setVariants([]);
    productionApi.schedule(task.id, task.version, replan, maxCrew)
      .then((result) => {
        if (!active) return;
        let best = 0;
        result.variants.forEach((variant, index) => { if ((parseServerTime(variant.finish)?.getTime() ?? 0) < (parseServerTime(result.variants[best].finish)?.getTime() ?? 0)) best = index; });
        setVariants(result.variants); setPick(best);
      })
      .catch((reason) => { if (active) setError(reason instanceof Error ? reason.message : "Автоплан не рассчитан"); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [show, replan, maxCrew, task.id, task.version]);

  const variant = variants[pick];
  const machineKey = (operation: NonNullable<typeof variant>["operations"][number]) => JSON.stringify([task.id, task.version, replan, maxCrew, variant?.transfer_batch, operation.operation_id, operation.operator_ids]);
  const machinesReady = Boolean(variant && variant.operations.every((operation) => machines[operation.operation_id]?.key === machineKey(operation) && machines[operation.operation_id].ready));
  return <div className="schedule-planner">
    <button className="secondary small" onClick={() => setShow((value) => !value)}>Авторасчёт плана</button>
    {show && <div className="schedule-panel">
      <small>{taskItemLabel(task)} × {task.quantity}{task.deadline ? ` · срок задания ${formatDay(task.deadline)}` : ""} · {isNetwork(task) ? "этапы идут по схеме: операция начинает, как только все её входы отдали передаточную партию" : "этапы идут цепочкой: следующий начинает, как только предыдущий отдал передаточную партию"}. Операторы — из «Компетенции», по допуску и коэффициенту.</small>
      <div className="schedule-controls">
        <label>Операторов на операцию, до<select aria-label={`Максимум операторов ${task.number}`} value={maxCrew} onChange={(event) => setMaxCrew(Number(event.target.value))}>{[1, 2, 3].map((value) => <option key={value} value={value}>{value}</option>)}</select></label>
        <label><input type="checkbox" checked={replan} onChange={(event) => setReplan(event.target.checked)} />пересчитать и уже назначенные этапы</label>
      </div>
      {loading && <small>Считаю варианты…</small>}
      {error && <div className="error-banner" role="alert">{error}</div>}
      {variants.length > 0 && <table className="ap-t"><thead><tr><th></th><th>Передаточная партия</th><th>Первые изделия</th><th>Всё готово</th><th>Простой бригады</th></tr></thead><tbody>
        {variants.map((item, index) => <tr key={item.transfer_batch} className={index === pick ? "on" : ""} onClick={() => setPick(index)}>
          <td>{index === pick ? "●" : "○"}</td>
          <td>{item.transfer_batch >= task.quantity ? `целиком, ${item.transfer_batch} шт` : `${item.transfer_batch} шт`}</td>
          <td>{formatMoment(item.first_ready)}</td><td>{formatMoment(item.finish)}</td>
          <td>{(item.idle_seconds / 3600).toFixed(1).replace(".", ",")} ч</td>
        </tr>)}
      </tbody></table>}
      {variant && <table className="ap-t"><thead><tr><th>Этап</th><th>Операторы</th><th>Старт</th><th>Финиш</th></tr></thead><tbody>
        {variant.operations.map((operation) => <tr key={operation.operation_id}>
          <td><b>{operation.position}</b> {stages.get(operation.position) ?? ""}{feeds.get(operation.operation_id) ? <span className="ap-man"> {feeds.get(operation.operation_id)}</span> : null}</td>
          <td>{operation.operator_ids.map((id) => names.get(id) ?? id).join(", ")}{operation.automatic ? "" : <span className="ap-man"> назначено раньше</span>}</td>
          <td>{formatMoment(operation.start)}</td><td>{formatMoment(operation.finish)}</td>
        </tr>)}
      </tbody></table>}
      {variant?.outdated && <div className="tc-stale" role="status"><b>План устарел</b>{variant.stale_since ? ` (этап стоял до ${formatMoment(variant.stale_since)})` : ""}{replan ? "." : " — отметьте «пересчитать и уже назначенные этапы»."}</div>}
      {variant && staleWarning(variant.warnings).rest.length > 0 ? <div className="warning-inline"><ul className="tc-lines warn">{staleWarning(variant.warnings).rest.map((warning) => <li key={warning}>{warning}</li>)}</ul></div> : null}
      {variant?.operations.map((operation) => <div key={operation.operation_id}><h3>{operation.position}. {stages.get(operation.position)}</h3><ProductionMachinePicker selectionKey={machineKey(operation)}
        taskId={task.id} operationId={operation.operation_id} version={task.version} operatorIds={operation.operator_ids}
        onChange={(value) => setMachines((old) => ({ ...old, [operation.operation_id]: value }))} /></div>)}
      <button className="primary small" disabled={busy || loading || !variant || !machinesReady} onClick={() => {
        if (!variant || !machinesReady) return;
        const bindings = Object.fromEntries(variant.operations.filter((operation) => machines[operation.operation_id].bindings !== undefined)
          .map((operation) => [operation.operation_id, machines[operation.operation_id].bindings!]));
        void mutate(`schedule:${task.id}`, () => productionApi.applySchedule(task.id, task.version, replan, maxCrew, variant.transfer_batch, Object.keys(bindings).length ? bindings : undefined));
      }}>Применить</button>
    </div>}
  </div>;
}
