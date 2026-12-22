import { useEffect, useState } from "react";
import { ProductionMachinePicker, type MachineSelection } from "./ProductionMachinePicker";
import { StageAssignWindow } from "./StageAssignWindow";
import "./stageAssign.css";
import { productionApi, type ProductionAbsence, type ProductionOperation, type ProductionOperator, type ProductionShift, type ProductionSkill, type ProductionTask } from "./api";
import { Gantt, type GanttRow } from "./Gantt";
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
import { cancelConsequences, staleWarning, type DatedVariant } from "./taskCardApi";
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
export function TaskDetail({ task, project, initialOperationId = "", tasks, operators, skills, absences, holidays, shift, week, setWeek, canEdit, canAssign = true, busy, mutate, back }: {
  task: ProductionTask;
  project?: ProjectDeadlines[string];
  initialOperationId?: string;
  tasks: ProductionTask[];
  operators: ProductionOperator[];
  skills: ProductionSkill[];
  absences?: ProductionAbsence[];
  holidays: string[];
  shift?: ProductionShift | null;
  week: number;
  setWeek: (value: number) => void;
  canEdit: boolean;
  /** «Назначить этап» открывается: календарь цеха загружен (без него шкала дня и занятость неверны). */
  canAssign?: boolean;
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
  const [planning, setPlanning] = useState(false);
  // Отмена, возврат из «Отменено» и возврат из «Выполнено» — окно ERP с последствиями, не окно браузера (PROD-14).
  const [confirming, setConfirming] = useState<"cancel" | "restore" | "reopen" | null>(null);
  const refresh = (result?: unknown) => mutate(`short:${task.id}`, async () => result);
  const nameOf = (id: string) => operators.find((operator) => operator.id === id)?.name ?? id;
  const operation = task.operations.find((item) => item.id === operationId) ?? null;
  const rows: GanttRow[] = task.operations.map((item) => {
    const processed = Number(item.fact?.processed ?? 0) > 0 || Number(item.wip?.ok ?? 0) > 0 || Number(item.wip?.closed ?? 0) > 0;
    const idle = !item.state || item.state === "не начата";
    return {
      key: item.id,
      onClick: edit && canAssign ? () => setOperationId(item.id) : undefined,
      label: <>
        <div className="tk-stage" title={item.code || undefined}><b>{item.position}</b>{" "}<span>{item.stage}</span></div>
        <div className={`tk-stage-sub${item.operator_ids.length ? "" : " none"}`}>
          {item.operator_ids.length ? item.operator_ids.map(nameOf).join(", ") : "не назначено"}
          {item.norm_seconds >= 60 ? ` · норма ${hours(item.norm_seconds)}` : ""}
          {processed ? <> · <span className="tk-fact">{factText(task, item)}</span></> : null}
          {!idle ? ` · ${item.state}` : ""}
          {feedsText(task, item) ? <> · <span className="tk-feeds">{feedsText(task, item)}</span></> : null}
        </div>
      </>,
      bars: [{
        start: item.planned_start, finish: item.planned_finish,
        title: `${windowText(item.planned_start, item.planned_finish)}${feedsText(task, item) ? ` · ${feedsText(task, item)}` : ""}`,
        text: item.operator_ids.map((id) => nameOf(id).split(" ")[0]).join(", "),
      }],
    };
  });
  function confirmed() {
    const action = confirming;
    setConfirming(null);
    if (action === "reopen") void mutate(`done:${task.id}`, () => productionApi.setDone(task.id, task.version, false));
    else if (action) void mutate(task.id, () => productionApi.cancel(task.id, task.version, action === "restore"));
  }
  return <div className="panel production-card">
    <div className="tk-head">
      <button className="secondary small" onClick={back}>← Экран мастера</button>
      <h2>{task.number} · {taskItemLabel(task)}{task.name ? ` · ${task.name}` : ""}</h2>
      <StatusChip status={task.status} />
      <div className="tk-actions">
        {!done && !cancelled && <DowntimeControl taskId={task.id} performerId="" wholeTask master={canEdit} readOnly={!canEdit} />}
        {canEdit && edit && !task.handed_to && <button className="secondary small" aria-expanded={planning} onClick={() => setPlanning((value) => !value)}>Авторасчёт плана</button>}
        {canEdit && edit && !task.handed_to && finalDone && <button className="primary small" disabled={Boolean(busy)} onClick={() => void mutate(`done:${task.id}`, () => productionApi.setDone(task.id, task.version, true))}>Отметить «Выполнено»</button>}
        {canEdit && edit && !task.handed_to && !finalDone && shortfall.good > 0 && <button className="secondary small" disabled={Boolean(busy)} onClick={() => setClosingShort(true)}>Выполнено с недостачей {shortfall.short} шт…</button>}
        {canEdit && done && <button className="secondary small" disabled={Boolean(busy)} onClick={() => setConfirming("reopen")}>Вернуть в работу</button>}
        {canEdit && !done && <button className="secondary small" disabled={Boolean(busy)} onClick={() => setConfirming(cancelled ? "restore" : "cancel")}>{cancelled ? "Вернуть в работу" : "Отменить задание"}</button>}
      </div>
    </div>
    <div className="tk-meta">
      <span>кол-во {task.quantity}</span>
      {task.deadline && <span>· срок задания {formatDay(task.deadline)}</span>}
      {project?.deadline && <span>· дедлайн проекта {formatDay(project.deadline)}</span>}
      <span>· запущено {formatMoment(task.created_at)}</span>
      {task.handed_to && <span>· отдано в {task.handed_to}</span>}
      {done && (task as ShortTask).finished_short ? <span>· закрыто с недостачей {(task as ShortTask).finished_short} шт</span> : null}
      {!done && !cancelled && <span className="task-deadlines">{deadlineChips(project, task.deadline).map((chip) => <StatusChip key={chip.kind} tone={chip.tone} title={chip.title}>{chip.text}</StatusChip>)}</span>}
    </div>
    {canEdit && edit && !task.handed_to && planning && <SchedulePlanner task={task} operators={operators} busy={Boolean(busy)} mutate={mutate} />}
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
    <div className="tk-stages"><Gantt rows={rows} labelHead="Этап" days={7} week={week} onWeekChange={setWeek} holidays={holidays} shift={shift} /></div>
    {!cancelled && <JobPanel task={task} operators={operators} canEdit={canEdit} busy={Boolean(busy)} mutate={mutate} />}
    {operation && edit && canAssign && <StageAssignWindow
      task={task} operation={operation} tasks={tasks} operators={operators} skills={skills} absences={absences}
      holidays={holidays} shift={shift} week={week} busy={Boolean(busy)} mutate={mutate}
      close={() => setOperationId("")}
    />}
  </div>;
}

// Авторасчёт (prodAutoPlanModal_): бригада до 3, варианты по передаточной партии, по умолчанию — самый ранний финиш.
function SchedulePlanner({ task, operators, busy, mutate }: {
  task: ProductionTask;
  operators: ProductionOperator[];
  busy: boolean;
  mutate: (key: string, operation: () => Promise<unknown>) => Promise<void>;
}) {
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
  }, [replan, maxCrew, task.id, task.version]);

  const variant = variants[pick];
  const machineKey = (operation: NonNullable<typeof variant>["operations"][number]) => JSON.stringify([task.id, task.version, replan, maxCrew, variant?.transfer_batch, operation.operation_id, operation.operator_ids]);
  const machinesReady = Boolean(variant && variant.operations.every((operation) => machines[operation.operation_id]?.key === machineKey(operation) && machines[operation.operation_id].ready));
  return <div className="schedule-planner">
    <div className="schedule-panel">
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
    </div>
  </div>;
}
