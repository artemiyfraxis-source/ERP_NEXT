import { useEffect, useRef, useState } from "react";
import { ProductionMachinePicker, type MachineSelection } from "./ProductionMachinePicker";
import { type ProductionAbsence, type ProductionOperation, type ProductionOperator, type ProductionShift, type ProductionSkill, type ProductionTask } from "./api";
import { Gantt, parseMoment, shiftSpan, weekStart, type GanttBar, type GanttRow } from "./Gantt";
import { formatMoment } from "./format";
import { addDays, daysBetween, shopMidnight, shopNow, shopWallMoment, toServerWall } from "./serverTime";
import { PageWindow } from "./PageWindow";
import { feedsText, requiredNote, taskItemLabel, windowText } from "./productionGraph";
import { hours } from "./productionShared";
import { assignChecked, noticeKind, noticeLine, startProblems, type CheckedPlan, type StartNotice } from "./taskCardApi";
import { ConfirmWindow } from "./TaskCardWindows";
import "./taskCard.css";
import "./deliveryFields.css";
import "./stageAssign.css";

// Метка допуска у оператора (prodSkillTag_): кода нет в матрице — ничего; нет допуска — красным; иначе звёзды и коэффициент.
function SkillTag({ skills, code, operatorId }: { skills: ProductionSkill[]; code: string; operatorId: string }) {
  const byCode = skills.filter((item) => item.operation_code === code);
  if (!byCode.length) return null;
  const skill = byCode.find((item) => item.operator_id === operatorId);
  if (!skill || !skill.allowed) return <small className="sa-skill none">нет допуска</small>;
  const coefficient = Number(skill.coefficient);
  return <small className="sa-skill">{"★".repeat(skill.stars)}{coefficient !== 1 ? ` ×${String(coefficient).replace(".", ",")}` : ""}</small>;
}

/** Занятость человека на показанной неделе (понедельник «2026-12-14»), секунды: окна чужих этапов по дням в пределах
 *  смены из «Календаря цеха» (от начала до конца, перерыв не вычитается — как видна полоса). */
export function weekLoadSeconds(bars: GanttBar[], monday: string, shift?: ProductionShift | null): number {
  const span = shiftSpan(shift);
  let minutes = 0;
  for (let index = 0; index < 7; index += 1) {
    const day = addDays(monday, index);
    const from = shopWallMoment(day, span.from);
    const to = shopWallMoment(day, span.to);
    for (const bar of bars) {
      const start = parseMoment(bar.start)?.getTime();
      const finish = parseMoment(bar.finish)?.getTime();
      if (start === undefined || finish === undefined) continue;
      minutes += Math.max(0, Math.min(finish, to) - Math.max(start, from)) / 60_000;
    }
  }
  return Math.round(minutes) * 60;
}

/** Окно «Назначить этап»: люди с загрузкой недели, плановый старт, Гант недели с новым окном, предупреждения сервера. */
export function StageAssignWindow({ task, operation, tasks, operators, skills, absences = [], holidays, shift, week, busy, mutate, close }: {
  task: ProductionTask;
  operation: ProductionOperation;
  tasks: ProductionTask[];
  operators: ProductionOperator[];
  skills: ProductionSkill[];
  absences?: ProductionAbsence[];
  holidays: string[];
  /** Смена из того же календаря; нет — смена по умолчанию. */
  shift?: ProductionShift | null;
  week: number;
  busy: boolean;
  mutate: (key: string, operation: () => Promise<unknown>) => Promise<void>;
  close: () => void;
}) {
  const [selected, setSelected] = useState<string[]>(operation.operator_ids);
  // Пустой старт — первое свободное время (сервер считает от «сейчас»): сохранённый старт этапа в поле не подставляем.
  const [start, setStart] = useState("");
  const [preview, setPreview] = useState<CheckedPlan | null>(null);
  // Предупреждения о старте, которые сервер вернул вместо записи: ждём «Назначить всё равно» или «Изменить».
  const [leaving, setLeaving] = useState(false);
  const [asking, setAsking] = useState<StartNotice[] | null>(null);
  const [planError, setPlanError] = useState("");
  const [machines, setMachines] = useState<MachineSelection | null>(null);
  // Неделя окна своя: листание не двигает неделю доски под окном.
  const [shown, setShown] = useState(week);
  const machineKey = JSON.stringify([task.id, task.version, operation.id, [...selected].sort()]);
  const machinesReady = !selected.length || (machines?.key === machineKey && machines.ready);
  const sequence = useRef(0);
  const jumped = useRef(false);

  useEffect(() => {
    const current = ++sequence.current;
    setPlanError("");
    if (!selected.length || !machinesReady) { setPreview(null); return; }
    const timer = window.setTimeout(() => {
      assignChecked(task.id, operation.id, task.version, selected, start ? toServerWall(start) : null, { dry: true, machineBindings: machines?.bindings })
        .then((result) => { if (current === sequence.current) setPreview(result.plan); })
        .catch((reason) => { if (current === sequence.current) { setPreview(null); setPlanError(reason instanceof Error ? reason.message : "План не рассчитан"); } });
    }, 350);
    return () => window.clearTimeout(timer);
  }, [machineKey, machinesReady, JSON.stringify(machines?.bindings), start]);

  // Первый расчёт ложится на другую неделю — окно открывается на ней, чтобы новая полоса была видна.
  useEffect(() => {
    const from = parseMoment(preview?.start);
    if (!from || jumped.current) return;
    jumped.current = true;
    const days = daysBetween(weekStart(shopNow(), 0), weekStart(from, 0));
    setShown(Math.round(days / 7));
  }, [preview]);

  const previewLines = preview ? [...new Set(startProblems(preview).map((item) => noticeLine(item)))] : [];
  // Сначала без записи (`confirm=false`): есть предупреждения о старте — окно подтверждения, иначе назначено сразу.
  function save(confirm: boolean) {
    return mutate(operation.id, async () => {
      if (!machinesReady) return undefined;
      const result = await assignChecked(task.id, operation.id, task.version, selected, start ? toServerWall(start) : null,
        { confirm, machineBindings: selected.length ? machines?.bindings : undefined });
      if (result.plan.saved === false) { setAsking(startProblems(result.plan)); return undefined; }
      close();
      return result;
    });
  }

  const monday = weekStart(shopNow(), shown);
  const weekFrom = shopMidnight(monday), weekTo = shopMidnight(addDays(monday, 7));
  const live = tasks.filter((item) => item.status !== "Отменено");
  const sites = new Set(operators.map((operator) => operator.site));
  const rows: GanttRow[] = [];
  let site: string | null = null;
  for (const operator of operators) {
    if (sites.size > 1 && operator.site !== site) {
      site = operator.site;
      rows.push({ key: `site:${site}`, label: <b className="sa-site">{site || "Без площадки"}</b>, bars: [] });
    }
    const busyBars: GanttBar[] = live.flatMap((item) => item.operations
      .filter((other) => !(item.id === task.id && other.id === operation.id) && other.operator_ids.includes(operator.id))
      .map((other) => ({
        start: other.planned_start, finish: other.planned_finish, tone: "busy" as const,
        text: `${item.number} · ${other.position}`,
        title: `${item.number} · этап ${other.position} ${other.stage}: ${windowText(other.planned_start, other.planned_finish)}${feedsText(item, other) ? ` · ${feedsText(item, other)}` : ""}`,
      })));
    const away = absences.filter((item) => item.operator_id === operator.id).map((item) => {
      const last = parseMoment(item.to_date);
      return { start: item.from_date, finish: last ? addDays(item.to_date.slice(0, 10), 1) : item.to_date,
        tone: "absent" as const, text: item.kind, title: `${item.kind}: ${item.from_date.split("-").reverse().join(".")} – ${item.to_date.split("-").reverse().join(".")}` };
    }).filter((item) => (parseMoment(item.finish)?.getTime() ?? 0) > weekFrom && (parseMoment(item.start)?.getTime() ?? 0) < weekTo);
    const bars: GanttBar[] = [...busyBars, ...away];
    const checked = selected.includes(operator.id);
    if (checked && preview?.start) {
      bars.push({ start: preview.start, finish: preview.finish, tone: "new", text: "этот этап", short: "новый", title: `Этот этап: ${formatMoment(preview.start)} – ${formatMoment(preview.finish)}` });
    }
    const load = weekLoadSeconds(busyBars, monday, shift);
    rows.push({
      key: operator.id,
      selected: checked,
      label: <>
        <label className="sa-who">
          <input type="checkbox" aria-label={`Назначить ${operator.name}`} checked={checked} onChange={(event) => setSelected((current) => event.target.checked ? [...current, operator.id] : current.filter((id) => id !== operator.id))} />
          <span className="sa-name">{operator.name}</span>
          <SkillTag skills={skills} code={operation.code} operatorId={operator.id} />
        </label>
        <span className="sa-load" title="Занято на этой неделе">{away.length && !load ? away[0].text?.toLowerCase() : load ? hours(load) : "—"}</span>
      </>,
      bars,
    });
  }

  // Выбор или время, ещё не записанные: закрытие (×, Esc, «Отмена») сначала спрашивает.
  const dirty = start !== "" || [...selected].sort().join(",") !== [...operation.operator_ids].sort().join(",");
  const leave = () => { if (busy) return; if (dirty) setLeaving(true); else close(); };
  return <PageWindow label={`Назначить этап ${operation.position} «${operation.stage}»`} size="l" close={leave}>
    <div className="panel sa-win">
      <div className="sa-top">
        <div>
        <h2>Назначить этап {operation.position} «{operation.stage}»</h2>
        <small title={operation.description || undefined}>{task.number} · {taskItemLabel(task)} × {task.quantity}{requiredNote(task, operation)}{feedsText(task, operation) ? ` · ${feedsText(task, operation)}` : ""} · норма {hours(operation.norm_seconds)} на одного</small>
        </div>
        <button type="button" className="win-x sa-x" aria-label="Закрыть" onClick={leave}>×</button>
      </div>
      <div className="sa-body">
        <Gantt rows={rows} labelHead={<><span>Люди</span><span className="sa-head-load">за неделю</span></>} week={shown} onWeekChange={setShown} holidays={holidays} shift={shift} days={7} mergeDay
          lead={<>
            <label className="sa-start">Плановый старт<input aria-label={`Старт этапа ${operation.position}`} type="datetime-local" value={start} onChange={(event) => setStart(event.target.value)} /></label>
            <span className="sa-hint" role="status">{start
              ? "время задано вами"
              : preview?.start ? `первое свободное время: ${formatMoment(preview.start)}` : "пусто — первое свободное время выбранных людей"}
              {!start && operation.planned_start ? ` · сейчас стоит ${windowText(operation.planned_start, operation.planned_finish)}` : ""}</span>
          </>} />
        {selected.length > 0 && <ProductionMachinePicker selectionKey={machineKey} taskId={task.id} operationId={operation.id}
          version={task.version} operatorIds={selected} onChange={setMachines} />}
      </div>
      <div className="sa-foot">
        <div className={`sa-plan${planError ? " err" : ""}`} role="status">
          {planError || (!selected.length
            ? `Люди не выбраны${operation.operator_ids.length ? " — «Назначить» снимет назначение." : "."}`
            : preview ? <><b>План:</b> {formatMoment(preview.start)} → {formatMoment(preview.finish)}{previewLines.length > 0 && <ul className="tc-lines warn">{previewLines.map((warning) => <li key={warning}>{warning}</li>)}</ul>}</> : "Считаю план…")}
        </div>
        <div className="form-actions">
          <button type="button" className="secondary" onClick={leave}>Отмена</button>
          <button type="button" className="primary" disabled={busy || !machinesReady} onClick={() => void save(false)}>Назначить</button>
        </div>
      </div>
      {leaving && <ConfirmWindow title="Закрыть без назначения?" subject={<b>{task.number} · этап {operation.position} · {operation.stage}</b>}
        lines={["Выбранные люди и время не сохранятся."]} confirmLabel="Закрыть без назначения" cancelLabel="Вернуться" danger
        onConfirm={() => { setLeaving(false); close(); }} close={() => setLeaving(false)} />}
      {asking && <ConfirmWindow title="Назначить с предупреждениями?" subject={<b>{task.number} · этап {operation.position} · {operation.stage}</b>}
        lines={asking.map((item) => <><span className="task-notice-kind">{noticeKind(item.kind)}</span>{noticeLine(item)}</>)} warn
        confirmLabel="Назначить всё равно" cancelLabel="Изменить" busy={busy} onConfirm={() => { setAsking(null); void save(true); }} close={() => setAsking(null)} />}
    </div>
  </PageWindow>;
}
