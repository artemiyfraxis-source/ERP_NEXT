import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from "react";
import {
  ApiError, failureText, kitsetsApi, productionApi,
  type BoardAssignItem, type BoardData, type BoardTask, type KitsetTile, type ProductionAbsence, type ProductionLaunchable, type ProductionMachineBinding,
  type ProductionOperation, type ProductionOperator, type ProductionResources, type ProductionShift, type ProductionSkill, type ProductionTask,
} from "./api";
import { boardMoveApi, type BoardMoveResult, type BoardWindowBefore } from "./boardMoveApi";
import { formatDayMonth } from "./format";
import {
  DEFAULT_SHIFT, firstFreeStart, installers, isoDay, mondayOf, periodLabel, rangeDays, removalChanges, requestedAt, SCALE_LABEL, scaleStep,
  typedRun, withRun, addDays, cancelsTask, sharesOf, type GanttScale, type ProjectDeadlines,
} from "./masterBoardModel";
import { PageWindow } from "./PageWindow";
import { operationName } from "./PfTaskBlocks";
import { fastestFor, pfKey, pfNodes } from "./pfGraph";
import { ProductionMachinePicker, type MachineSelection } from "./ProductionMachinePicker";
import { productionTodayApi, type ShopToday } from "./productionTodayApi";
import { taskItemLabel, windowText } from "./productionGraph";
import { urlParam } from "./navigation";
import { ResourceGantt } from "./ResourceGantt";
import { ResourceProjects } from "./ResourceProjects";
import { ResourceScheme } from "./ResourceScheme";
import { DRAG_PF, type AutoplanScope, type KbRef, type PfCandidate, type PfKey, type PlanContext, type UndoStep } from "./resourceBoardTypes";
import { useBoardAutoplan } from "./useBoardAutoplan";
import "./resourceBoard.css";

/* «Ресурсное планирование» мастера (владелец 07.12.2026, прототип): Гант по людям слева, проекты справа, схема ПФ выбранной КБ
   внизу. Мастер раздаёт работу по ПФ разным людям: бросок ПФ или щелчок на человека, «Кому быстрее всего», «Автораспределить».
   Каждое действие отменяется («Отменить» / Ctrl+Z → boardMoveApi.restore). Время всех окон считает сервер. */

type Mutate = (key: string, operation: () => Promise<unknown>) => Promise<void>;

export interface ResourceBoardProps {
  tasks: ProductionTask[];
  operators: ProductionOperator[];
  /** Площадка мастера: пусто — не привязан, доска переключает ЦАР / ЖУК. */
  site?: string;
  skills: ProductionSkill[];
  absences: ProductionAbsence[];
  shift?: ProductionShift | null;
  holidays?: string[];
  projectDeadlines?: ProjectDeadlines;
  canEdit: boolean;
  busy: string;
  mutate: Mutate;
  openTask: (taskId: string, operationId?: string) => void;
  /** «Открыть проект» → раздел «Проекты»; без доступа не передаётся. */
  openProject?: (project: string) => void;
}

type MachineRequest = {
  id: number; items: BoardAssignItem[]; resources: Array<ProductionResources | null>; operator: string; start: string;
  save: (bindings: Array<ProductionMachineBinding[] | undefined>) => Promise<unknown>;
};
type Toast = { text: string; stale?: boolean };

const REFRESH_MS = 60_000;
const STALE = "Доска изменилась — обновите";

function hhmm(moment: number) {
  return new Date(moment).toTimeString().slice(0, 5);
}

export function ResourceBoard({ tasks, operators, site: viewerSite = "", skills, absences, shift, holidays = [], projectDeadlines = {}, canEdit, busy, mutate, openTask, openProject }: ResourceBoardProps) {
  const workShift = shift ?? DEFAULT_SHIFT;
  const [now, setNow] = useState(() => Date.now());
  const [scale, setScale] = useState<GanttScale>("week");
  const [anchor, setAnchor] = useState(() => isoDay(new Date()));
  const [siteChoice, setSiteChoice] = useState("");
  const [today, setToday] = useState<ShopToday | null>(null);
  const [ready, setReady] = useState<ProductionLaunchable[]>([]);
  const [tiles, setTiles] = useState<{ items: KitsetTile[]; statuses: string[] }>({ items: [], statuses: [] });
  const urlProject = useRef(urlParam("project")).current;
  const [open, setOpen] = useState<string[]>(urlProject ? [urlProject] : []);
  const [selectedKb, setSelectedKb] = useState<{ project: string; taskId: string; techcardId?: string | null } | null>(null);
  const [boards, setBoards] = useState<Record<string, BoardData | null | undefined>>({});
  const [boardTick, setBoardTick] = useState(0);
  const [runs, setRuns] = useState<Record<string, string>>({});
  const [selectedPf, setSelectedPf] = useState<PfKey | null>(null);
  const [focusPf, setFocusPf] = useState<PfKey | null>(null);
  const [note, setNote] = useState<{ refused: string[]; warnings: string[] } | null>(null);
  const [undoStack, setUndoStack] = useState<UndoStep[]>([]);
  const [toast, setToast] = useState<Toast | null>(null);
  const [removing, setRemoving] = useState<{ taskId: string; operationId: string; personId: string } | null>(null);
  const [machineRequest, setMachineRequest] = useState<MachineRequest | null>(null);
  const [machineChoices, setMachineChoices] = useState<Record<number, MachineSelection>>({});
  const machineSequence = useRef(0);
  const todayRequest = useRef(0);
  const [loadError, setLoadError] = useState("");

  const live = useMemo(() => tasks.filter((task) => task.status !== "Отменено"), [tasks]);
  const planVersion = tasks.map((item) => `${item.id}:${item.version}`).join(",");
  const effectiveSite = viewerSite || siteChoice || today?.site || "";
  const people = useMemo(() => installers(operators).filter((person) => !effectiveSite || person.site === effectiveSite), [operators, effectiveSite]);
  const todayIso = isoDay(new Date(now));
  const days = useMemo(() => rangeDays(scale, anchor), [scale, anchor]);

  // «Сегодня» участка: состояние людей и «стоит и почему»; раз в минуту и после каждого изменения заданий.
  const loadToday = useCallback(async (wanted: string) => {
    const ticket = ++todayRequest.current;
    try {
      const result = await productionTodayApi.load(wanted);
      if (ticket !== todayRequest.current) return;
      setToday(result);
      setLoadError("");
    } catch (reason) {
      if (ticket === todayRequest.current) setLoadError(failureText(reason, "«Сегодня» не загрузилось"));
    }
  }, []);
  useEffect(() => {
    void loadToday(viewerSite || siteChoice);
    const timer = window.setInterval(() => { setNow(Date.now()); if (!document.hidden) void loadToday(viewerSite || siteChoice); }, REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [loadToday, viewerSite, siteChoice, planVersion]);

  useEffect(() => { kitsetsApi.list("upd").then(setTiles).catch(() => setTiles({ items: [], statuses: [] })); }, []);
  useEffect(() => {
    if (!canEdit) return;
    productionApi.launchable().then((result) => setReady(result.items)).catch(() => setReady([]));
  }, [canEdit, tasks, boardTick]);

  // Доски открытых проектов и проекта выбранной КБ: операции с выданной техкартой и будущие задания.
  const wanted = Array.from(new Set([...open, selectedKb?.project ?? ""].filter(Boolean)));
  const wantedKey = wanted.join("|");
  useEffect(() => {
    let alive = true;
    for (const project of wantedKey ? wantedKey.split("|") : []) {
      productionApi.board(project)
        .then((result) => { if (alive) setBoards((old) => ({ ...old, [project]: { project, tasks: result.tasks ?? [], future: result.future ?? [], skipped: result.skipped ?? [] } })); })
        .catch(() => { if (alive) setBoards((old) => ({ ...old, [project]: null })); });
    }
    return () => { alive = false; };
  }, [wantedKey, planVersion, boardTick]);

  // Выбранная КБ: задание или будущее задание доски (тираж — как ввёл мастер).
  const futureTasks: BoardTask[] = useMemo(() => Object.values(boards).flatMap((board) => board?.future ?? [])
    .map((item) => withRun(item, typedRun(item.quantity, runs[item.techcard_id ?? ""]).value)), [boards, runs]);
  const kb: KbRef | null = useMemo(() => {
    if (!selectedKb) return null;
    const board = boards[selectedKb.project];
    const task = board?.tasks.find((item) => item.id === selectedKb.taskId);
    if (task) return { task, isFuture: false };
    const future = futureTasks.find((item) => item.id === selectedKb.taskId);
    if (future) return { task: future, isFuture: true };
    // После «Применить» / первого назначения будущая КБ стала заданием, после «Отменить» — снова будущей: та же техкарта.
    const card = selectedKb.techcardId;
    if (!card) return null;
    const launched = board?.tasks.find((item) => item.techcard_id === card);
    if (launched) return { task: launched, isFuture: false };
    const again = futureTasks.find((item) => item.techcard_id === card);
    return again ? { task: again, isFuture: true } : null;
  }, [selectedKb, boards, futureTasks]);
  const pool: ProductionTask[] = useMemo(() => [...live, ...futureTasks], [live, futureTasks]);
  const fullRun = useMemo(() => new Map(Object.values(boards).flatMap((board) => board?.future ?? []).map((item) => [item.id, item.quantity])), [boards]);

  const plan: PlanContext = useMemo(() => ({ operators: people, tasks: live, shift: workShift, holidays, absences, skills, now }),
    [people, live, workShift, holidays, absences, skills, now]);
  const nodes = useMemo(() => (kb ? pfNodes(kb.task, plan) : []), [kb, plan]);
  const candidates: PfCandidate[] = useMemo(() => (kb && selectedPf ? fastestFor(selectedPf, nodes, kb.task, plan) : []), [kb, selectedPf, nodes, plan]);

  const colors = useMemo(() => Object.fromEntries(Array.from(new Set(live.map((task) => task.project))).sort((a, b) => a.localeCompare(b, "ru"))
    .map((project, index) => [project, (index % 8) + 1])), [live]);
  const states = useMemo(() => Object.fromEntries((today?.people ?? []).map((person) => [person.id, person.state as string])), [today]);

  const pushUndo = useCallback((step: UndoStep | null, text: string) => {
    setToast({ text });
    if (step && step.before.length) setUndoStack((old) => [...old.slice(-19), step]);
  }, []);

  const deadlineOf = useCallback((project: string) => projectDeadlines[project.toLowerCase()]?.deadline ?? null, [projectDeadlines]);
  const autoplan = useBoardAutoplan({
    site: effectiveSite, deadlineOf,
    onApplied: (undo, message) => { pushUndo(undo, message); setBoardTick((value) => value + 1); void mutate("autoplan", async () => ({})); },
  });

  function toggleProject(project: string) {
    setOpen((old) => (old.includes(project) ? old.filter((item) => item !== project) : [...old, project]));
  }

  function selectKb(project: string, item: KbRef) {
    setSelectedKb({ project, taskId: item.task.id, techcardId: item.task.techcard_id ?? null });
    setSelectedPf(null);
    autoplan.cancel();
  }

  // ── Назначение: станки по выданной ЭТК → одна транзакция сервера (создаёт будущее задание КБ при первом назначении).
  const runParam = (item: ProductionTask) => item.pending && item.quantity !== fullRun.get(item.id) ? { run: item.quantity } : {};
  const launchedParam = (item: ProductionTask) => {
    const launched = (item as BoardTask).launched;
    return item.pending && launched != null ? { launched } : {};
  };
  function boardItem(item: ProductionTask, op: ProductionOperation): BoardAssignItem {
    return item.pending
      ? { techcard_id: item.techcard_id ?? "", techcard_version: item.techcard_version ?? 0, position: op.position, ...runParam(item), ...launchedParam(item) }
      : { task_id: item.id, task_version: item.version, operation_id: op.id };
  }
  const machineTarget = (item: BoardAssignItem) => "task_id" in item
    ? pool.find((candidate) => candidate.id === item.task_id)
    : pool.find((candidate) => candidate.pending && candidate.techcard_id === item.techcard_id);
  const machineStale = Boolean(machineRequest && (!canEdit || !people.some((person) => person.id === machineRequest.operator) || machineRequest.items.some((item) => {
    const current = machineTarget(item);
    return !current || ("task_id" in item ? current.version !== item.task_version
      : current.techcard_version !== item.techcard_version || (item.launched !== undefined && (current as BoardTask).launched !== item.launched));
  })));

  function refusedText(entry: { task_id: string | null; techcard_id: string | null; operation_id: string | null; position: number | null; reason: string }) {
    const owner = pool.find((item) => (entry.task_id && item.id === entry.task_id) || (entry.techcard_id && item.techcard_id === entry.techcard_id));
    const op = owner?.operations.find((item) => item.id === entry.operation_id || item.position === entry.position);
    return `${owner ? taskItemLabel(owner) : "Операция"}${op ? ` · ${operationName(op)}` : ""}: ${entry.reason}`;
  }

  async function chooseMachines(operatorId: string, start: string, items: BoardAssignItem[],
    save: (bindings: Array<ProductionMachineBinding[] | undefined>) => Promise<unknown>): Promise<unknown> {
    const sequence = ++machineSequence.current;
    setMachineRequest(null); setMachineChoices({});
    setNote({ refused: [], warnings: ["Проверяем станки по выданной ЭТК…"] });
    try {
      const result = await productionApi.boardResources({ operator_id: operatorId, items });
      if (sequence !== machineSequence.current) return;
      if (!Array.isArray(result.items) || result.items.length !== items.length || result.items.some((item, index) => item.index !== index || item.resources === undefined)) throw new Error("Не получены требования к станкам для всех операций");
      const resources = result.items.map((item) => item.resources);
      setNote(null);
      if (resources.every((item) => item === null || item.enabled === false)) { await save(items.map(() => undefined)); return; }
      setMachineRequest({ id: sequence, items, resources, operator: operatorId, start, save });
    } catch (reason) { if (sequence === machineSequence.current) setNote({ refused: [reason instanceof Error ? reason.message : "Станки не загружены"], warnings: [] }); }
  }

  function runAssign(operatorId: string, start: string, items: BoardAssignItem[], label: string, checked = false): Promise<unknown> {
    if (!checked) return chooseMachines(operatorId, start, items, (bindings) => runAssign(operatorId, start,
      items.map((item, index) => ({ ...item, ...(bindings[index] !== undefined ? { machine_bindings: bindings[index] } : {}) })), label, true));
    setNote(null);
    return mutate("board-assign", async () => {
      try {
        const result = await productionApi.boardAssign({ operator_id: operatorId, requested_start: start, items });
        setNote({ refused: result.refused.map(refusedText), warnings: result.warnings });
        const before = (result as Partial<BoardMoveResult>).before ?? [];
        if (result.placed.length) pushUndo({ label, before }, label);
        return {};
      } catch (reason) {
        if (reason instanceof ApiError && reason.status === 409) { setNote({ refused: [STALE], warnings: [] }); return {}; }
        throw reason;
      } finally {
        setBoardTick((value) => value + 1);
      }
    });
  }

  function findPf(key: PfKey): { task: ProductionTask; op: ProductionOperation } | null {
    const search = kb ? [kb.task, ...pool] : pool;
    for (const task of search) {
      const op = task.operations.find((item) => pfKey(task as BoardTask, item.position, item.id) === key);
      if (op) return { task, op };
    }
    return null;
  }

  function placePf(key: PfKey, personId: string, moment: number) {
    if (!canEdit || busy) return;
    const found = findPf(key);
    const person = people.find((item) => item.id === personId);
    setSelectedPf(null);
    if (!found || !person) { setNote({ refused: [STALE], warnings: [] }); return; }
    const label = `Назначено ${taskItemLabel(found.task)} · ${operationName(found.op)} → ${person.name}`;
    void runAssign(personId, requestedAt(moment), [boardItem(found.task, found.op)], label);
  }

  function moveBar(bar: { taskId: string; operationId: string; fromOperatorId: string }, personId: string, moment: number) {
    if (!canEdit || busy) return;
    const task = live.find((item) => item.id === bar.taskId);
    const op = task?.operations.find((item) => item.id === bar.operationId);
    const person = people.find((item) => item.id === personId);
    if (!task || !op || !person) return;
    const label = `Перенос ${taskItemLabel(task)} · ${operationName(op)} на ${person.name}`;
    setNote(null);
    void mutate(`move:${op.id}`, async () => {
      try {
        const result = await boardMoveApi.move({
          operation_id: op.id, task_id: task.id, task_version: task.version, from_operator_id: bar.fromOperatorId, to_operator_id: personId, requested_start: requestedAt(moment),
        });
        setNote({ refused: result.refused.map(refusedText), warnings: result.warnings });
        pushUndo({ label, before: result.before }, label);
        return {};
      } catch (reason) {
        if (reason instanceof ApiError && reason.status === 409) { setNote({ refused: [STALE], warnings: [] }); return {}; }
        throw reason;
      } finally {
        setBoardTick((value) => value + 1);
      }
    });
  }

  // «Снять»: окно подтверждения с тем, что изменится; после — отмена тем же restore (кроме снятия, отменившего задание).
  function unassign(task: ProductionTask, op: ProductionOperation, personId: string) {
    setRemoving(null);
    const own = sharesOf(op, personId)[0];
    const cancels = cancelsTask(task, op, personId);
    const name = operators.find((item) => item.id === personId)?.name ?? "Монтажник";
    const label = `Снят ${name}: ${taskItemLabel(task)} · ${operationName(op)}`;
    void mutate(op.id, async () => {
      const result = await productionApi.share(task.id, op.id, task.version, personId, null, null, true);
      const before: BoardWindowBefore[] = own && !cancels ? [{
        task_id: task.id, task_version: result.task.version, operation_id: op.id, operator_id: personId, remove_operator_id: null,
        start: own.planned_start, finish: own.planned_finish, quantity: own.quantity,
      }] : [];
      pushUndo({ label, before }, label);
      setBoardTick((value) => value + 1);
      return result;
    });
  }

  async function undo() {
    const step = undoStack[undoStack.length - 1];
    if (!step || busy) return;
    setUndoStack((old) => old.slice(0, -1));
    await mutate("undo", async () => {
      try {
        await boardMoveApi.restore(step.before);
        setToast({ text: `Отменено: ${step.label}` });
      } catch (reason) {
        if (reason instanceof ApiError && reason.status === 409) { setToast({ text: "Доска изменилась, отменить нельзя — обновите", stale: true }); setUndoStack([]); return {}; }
        throw reason;
      } finally {
        setBoardTick((value) => value + 1);
      }
      return {};
    });
  }
  const undoRef = useRef(undo);
  undoRef.current = undo;
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      const target = event.target as HTMLElement | null;
      if (target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.tagName === "SELECT" || target.isContentEditable)) return;
      if ((event.ctrlKey || event.metaKey) && !event.shiftKey && (event.code === "KeyZ" || event.key.toLowerCase() === "z")) {
        event.preventDefault();
        void undoRef.current();
      } else if (event.key === "Escape") { setSelectedPf(null); }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(null), 20_000);
    return () => window.clearTimeout(timer);
  }, [toast]);

  function startDragPf(key: PfKey, event: DragEvent) {
    event.dataTransfer.setData(DRAG_PF, key);
    event.dataTransfer.effectAllowed = "move";
    setSelectedPf(key);
  }

  function showOnGantt(key: PfKey) {
    setFocusPf(key);
    window.setTimeout(() => setFocusPf((current) => (current === key ? null : current)), 6000);
  }

  function showOnScheme(task: ProductionTask, op: ProductionOperation) {
    setOpen((old) => (old.includes(task.project) ? old : [...old, task.project]));
    setSelectedKb({ project: task.project, taskId: task.id, techcardId: task.techcard_id ?? null });
    setSelectedPf(null);
    showOnGantt(pfKey(task as BoardTask, op.position, op.id));
  }

  function previewScope(scope: AutoplanScope) {
    setSelectedPf(null);
    void autoplan.preview(scope);
  }

  function addShare(task: ProductionTask, op: ProductionOperation, personId: string, pieces: number) {
    const slot = firstFreeStart(personId, todayIso, task, op, tasks, workShift, holidays, absences, new Date(), skills);
    const start = requestedAt(slot?.start ?? Date.now());
    void chooseMachines(personId, start, [boardItem(task, op)], (bindings) =>
      mutate(op.id, () => productionApi.share(task.id, op.id, task.version, personId, pieces, start, false, bindings[0])));
  }

  function recordMade(task: ProductionTask, op: ProductionOperation, personId: string, pieces: number, fill: boolean) {
    void mutate(`made:${op.id}`, () => productionApi.manualOutput(task.id, op.id, pieces, personId, fill));
  }

  function handOver(task: ProductionTask, target: string) {
    if (selectedKb?.taskId === task.id) setSelectedKb(null);
    void mutate(`handover:${task.id}`, () => productionApi.handOver(task.id, task.version, target));
  }

  const draft = autoplan.draft;
  const ghostsForGantt = draft?.ghosts ?? [];
  const ghostsForScheme = kb ? ghostsForGantt.filter((ghost) => (ghost.taskId && ghost.taskId === kb.task.id) || (ghost.techcardId && ghost.techcardId === kb.task.techcard_id)) : [];
  const pickMode = Boolean(selectedPf) && canEdit;
  const step = scaleStep(scale);
  const removingTask = removing ? live.find((entry) => entry.id === removing.taskId) : undefined;
  const removingOp = removingTask?.operations.find((entry) => entry.id === removing?.operationId);
  const removingName = removing ? operators.find((entry) => entry.id === removing.personId)?.name ?? "Монтажник" : "";
  const toastUndo = undoStack.length > 0;

  return <div className="rb">
    {loadError && <div className="warning-inline" role="status">{loadError}</div>}
    {note && (note.refused.length > 0 || note.warnings.length > 0) && <div className="warning-inline rb-note" role="status">
      {note.refused.map((line) => <div key={`r:${line}`}>Не назначено: {line}</div>)}
      {note.warnings.map((line) => <div key={`w:${line}`}>{line}</div>)}
    </div>}
    {(draft || autoplan.error) && <div className="rb-autobar" role="status">
      {draft
        ? <>
          <b>Автораспределение {draft.scope.kb ? "КБ" : draft.scope.project}</b>
          <span>{draft.ghosts.length} ПФ{draft.finish ? ` · готово ${formatDayMonth(isoDay(new Date(draft.finish)))} ${hhmm(draft.finish)}` : ""}</span>
          {draft.meetsDeadline === true && <span className="rb-ok">успевает к ДЛ</span>}
          {draft.meetsDeadline === false && <span className="rb-bad">не успевает к ДЛ</span>}
          {draft.unplaced.length > 0 && <span className="rb-bad" title={draft.unplaced.map((item) => item.reason).join("\n")}>не встало: {draft.unplaced.length}</span>}
          {draft.warnings.length > 0 && <span className="rb-warn" title={draft.warnings.join("\n")}>предупреждений: {draft.warnings.length}</span>}
          <span className="rb-sp" />
          <button type="button" className="secondary" onClick={autoplan.cancel}>Отмена</button>
          <button type="button" className="primary" disabled={autoplan.busy || Boolean(busy)} onClick={() => void autoplan.apply()}>Применить</button>
        </>
        : <span className="danger-text">{autoplan.error}</span>}
    </div>}
    <div className="rb-layout">
      <section className="panel rb-gantt-panel" aria-label="Монтажники">
        <div className="rb-toolbar">
          <h2>Монтажники</h2>
          {viewerSite || (today && !today.can_switch)
            ? <b className="rb-site">Участок {effectiveSite}</b>
            : today?.sites.length
              ? <div className="seg-tabs mini" role="radiogroup" aria-label="Участок">
                {today.sites.map((name) => <button type="button" role="radio" key={name} aria-checked={effectiveSite === name}
                  className={effectiveSite === name ? "on" : undefined} onClick={() => setSiteChoice(name)}>{name}</button>)}
              </div>
              : null}
          <span className="rb-count">{people.length}</span>
          <span className="rb-sp" />
          <span className="rb-period" aria-live="polite">{periodLabel(scale, days)}</span>
          <div className="seg-tabs mini" role="radiogroup" aria-label="Масштаб">
            {(["day", "week", "two"] as GanttScale[]).map((value) => <button type="button" role="radio" key={value} aria-checked={scale === value}
              className={scale === value ? "on" : undefined} onClick={() => setScale(value)}>{SCALE_LABEL[value]}</button>)}
          </div>
          <button type="button" className="secondary small" aria-label="Назад" onClick={() => setAnchor(addDays(scale === "day" ? anchor : mondayOf(anchor), -step))}>‹</button>
          <button type="button" className="secondary small" onClick={() => setAnchor(todayIso)}>Сегодня</button>
          <button type="button" className="secondary small" aria-label="Вперёд" onClick={() => setAnchor(addDays(scale === "day" ? anchor : mondayOf(anchor), step))}>›</button>
        </div>
        <ResourceGantt
          people={people} tasks={live} days={days} now={now} shift={workShift} holidays={holidays} absences={absences} skills={skills}
          states={states} colors={colors} ghosts={ghostsForGantt} canEdit={canEdit} busy={Boolean(busy)} pickMode={pickMode}
          focusTaskId={kb?.task.id} focusPf={focusPf}
          onPlace={(personId, moment) => { if (selectedPf) placePf(selectedPf, personId, moment); }}
          onDropPf={(personId, moment, key) => placePf(key, personId, moment)}
          onDropBar={moveBar}
          onRemove={(task, op, personId) => setRemoving({ taskId: task.id, operationId: op.id, personId })}
          onShowOnScheme={showOnScheme}
          onOpenTask={(task, op) => openTask(task.id, op.id)}
          onMade={recordMade}
          onAddShare={addShare}
          onHandOver={handOver}
        />
        <div className="rb-legend">
          {Object.entries(colors).map(([project, index]) => <span key={project}><i className={`p${index}`} />{project}</span>)}
          <span><i className="late" />затянулось</span>
          {kb && <span><i className="kb" />КБ на схеме ниже</span>}
          {draft && <span><i className="ghost" />предложено</span>}
        </div>
      </section>
      <ResourceProjects
        tasks={tasks} ready={ready} tiles={tiles} projectDeadlines={projectDeadlines} stuck={today?.stuck ?? []} boards={boards} open={open}
        selected={selectedKb && kb ? { project: selectedKb.project, taskId: kb.task.id } : selectedKb} runs={runs} today={todayIso} canEdit={canEdit} busy={Boolean(busy)} autoplanBusy={autoplan.busy}
        canOpenProject={Boolean(openProject)}
        onToggle={toggleProject} onSelect={selectKb} onRun={(techcardId, text) => setRuns((old) => ({ ...old, [techcardId]: text }))}
        onAutoplan={previewScope} onHandBack={(task) => handOver(task, "")} onOpenProject={(project) => openProject?.(project)}
      />
    </div>
    <div className="rb-scheme-slot">
      {kb
        ? <ResourceScheme kb={kb} nodes={nodes} ghosts={ghostsForScheme} selected={selectedPf} onSelect={setSelectedPf} onDragStart={startDragPf}
          candidates={candidates} onPickCandidate={(key, candidate) => placePf(key, candidate.operatorId, candidate.start)} onShowOnGantt={showOnGantt}
          onAutoplan={() => previewScope({ project: kb.task.project, kb: { taskId: kb.isFuture ? null : kb.task.id, techcardId: kb.task.techcard_id ?? null } })}
          autoplanBusy={autoplan.busy} canEdit={canEdit} />
        : <div className="panel rb-scheme-empty">Выберите КБ в панели «Проекты» — здесь появится схема её ПФ: кто что делает и когда.</div>}
    </div>

    {toast && <div className="rb-toast" role="status">
      <span>{toast.text}</span>
      {toastUndo && !toast.stale && <button type="button" onClick={() => void undo()} disabled={Boolean(busy)}>Отменить</button>}
      <button type="button" className="rb-toast-x" aria-label="Скрыть" onClick={() => setToast(null)}>×</button>
    </div>}

    {machineRequest && <PageWindow label="Станки для назначения" width={900} close={() => { machineSequence.current++; setMachineRequest(null); }}>
      <div className="panel"><h2>Станки для назначения</h2>
        <p>{operators.find((person) => person.id === machineRequest.operator)?.name ?? "Монтажник"} · {windowText(machineRequest.start, machineRequest.start)}</p>
        {machineStale && <div role="alert" className="error-banner">Задание или монтажник изменились. Закройте окно и повторите назначение.</div>}
        {machineRequest.resources.map((resources, index) => {
          const item = machineRequest.items[index];
          const target = machineTarget(item);
          const op = target?.operations.find((candidate) => "operation_id" in item ? candidate.id === item.operation_id : candidate.position === item.position);
          return <div key={index}><h3>{target ? taskItemLabel(target) : "Задание"} · {op ? operationName(op) : "Операция"}</h3>
            <ProductionMachinePicker selectionKey={`${machineRequest.id}:${index}:${machineStale}`}
              resources={resources} version={"task_version" in item ? item.task_version : undefined}
              onChange={(value) => setMachineChoices((old) => ({ ...old, [index]: value }))} /></div>;
        })}
        <button className="primary" disabled={Boolean(busy) || machineStale || !machineRequest.items.every((_, index) => machineChoices[index]?.key === `${machineRequest.id}:${index}:false` && machineChoices[index].ready)}
          onClick={() => {
            const request = machineRequest;
            if (machineStale || !request.items.every((_, index) => machineChoices[index]?.key === `${request.id}:${index}:false` && machineChoices[index].ready)) return;
            setMachineRequest(null);
            void request.save(request.items.map((_, index) => machineChoices[index].bindings));
          }}>Назначить с выбранными станками</button>
      </div>
    </PageWindow>}
    {removing && removingTask && removingOp && <PageWindow label={`Снять ${removingName} с этапа`} width={560} dismissable close={() => setRemoving(null)}>
      <div className="panel mb-remove">
        <div className="manual-stock-head"><h2>Снять {removingName} с этапа?</h2></div>
        <p><b>{removingTask.number} · {taskItemLabel(removingTask)}</b> · {operationName(removingOp)}</p>
        <ul>{removalChanges(removingOp, removing.personId, operators, removingTask).map((line) => <li key={line}>{line}</li>)}</ul>
        <div className="form-actions">
          <button className="secondary" onClick={() => setRemoving(null)}>Отмена</button>
          <button className="danger" disabled={Boolean(busy)} onClick={() => unassign(removingTask, removingOp, removing.personId)}>Снять {removingName}</button>
        </div>
      </div>
    </PageWindow>}
  </div>;
}
