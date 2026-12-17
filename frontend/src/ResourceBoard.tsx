import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from "react";
import {
  ApiError, failureText, kitsetsApi, productionApi,
  type BoardAssignItem, type BoardData, type BoardTask, type KitsetTile, type ProductionAbsence, type ProductionLaunchable, type ProductionMachineBinding,
  type ProductionOperation, type ProductionOperator, type ProductionResources, type ProductionShift, type ProductionSkill, type ProductionTask,
} from "./api";
import { boardMoveApi, rebaseSteps, versionsBefore, type BoardMoveResult } from "./boardMoveApi";
import { formatDayMonth } from "./format";
import {
  DEFAULT_SHIFT, firstFreeStart, installers, isoDay, mondayOf, periodLabel, rangeDays, removalChanges, requestedAt, SCALE_LABEL, scaleStep,
  typedRun, withRun, addDays, sharesOf, shopDay, type GanttScale, type ProjectDeadlines,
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
import { formatServerClock, serverDay } from "./serverTime";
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
  return formatServerClock(moment);
}

export function ResourceBoard({ tasks, operators, site: viewerSite = "", skills, absences, shift, holidays = [], projectDeadlines = {}, canEdit, busy, mutate, openTask, openProject }: ResourceBoardProps) {
  const workShift = shift ?? DEFAULT_SHIFT;
  const [now, setNow] = useState(() => Date.now());
  const [scale, setScale] = useState<GanttScale>("week");
  const [anchor, setAnchor] = useState(() => serverDay(new Date()));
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
  const [focusSeq, setFocusSeq] = useState(0);
  const rootRef = useRef<HTMLDivElement>(null);
  const [note, setNote] = useState<{ refused: string[]; warnings: string[] } | null>(null);
  const [undoStack, setUndoStack] = useState<UndoStep[]>([]);
  const [toast, setToast] = useState<Toast | null>(null);
  const [removing, setRemoving] = useState<{ taskId: string; operationId: string; personId: string } | null>(null);
  const [machineRequest, setMachineRequest] = useState<MachineRequest | null>(null);
  const [machineChoices, setMachineChoices] = useState<Record<number, MachineSelection>>({});
  const machineSequence = useRef(0);
  // Версии живых заданий «сейчас»: шаг отмены помнит, с какой версии начался (UndoStep.from).
  const versionsRef = useRef<Map<string, number>>(new Map());
  const applyFrom = useRef<Map<string, number>>(new Map());
  const [applyMachines, setApplyMachines] = useState(false);
  const [applyChoices, setApplyChoices] = useState<Record<string, MachineSelection>>({});
  const todayRequest = useRef(0);
  const [loadError, setLoadError] = useState("");

  const live = useMemo(() => tasks.filter((task) => task.status !== "Отменено"), [tasks]);
  versionsRef.current = new Map(live.map((task) => [task.id, task.version]));
  const planVersion = tasks.map((item) => `${item.id}:${item.version}`).join(",");
  const effectiveSite = viewerSite || siteChoice || today?.site || "";
  const people = useMemo(() => installers(operators).filter((person) => !effectiveSite || person.site === effectiveSite), [operators, effectiveSite]);
  const todayIso = serverDay(now);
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
    let alive = true;
    productionApi.launchable().then((result) => { if (alive) setReady(result.items); }).catch(() => { if (alive) setReady([]); });
    return () => { alive = false; };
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
    onApplied: (undo, message) => { pushUndo(undo && { ...undo, from: versionsBefore(undo.before, applyFrom.current) }, message); setBoardTick((value) => value + 1); void mutate("autoplan", async () => ({})); },
  });

  function applyDraft(bindings?: Parameters<typeof autoplan.apply>[0]) {
    applyFrom.current = new Map(versionsRef.current);
    setApplyMachines(false);
    void autoplan.apply(bindings);
  }

  function openApplyMachines() {
    setApplyChoices({});
    setApplyMachines(true);
  }

  function toggleProject(project: string) {
    setOpen((old) => (old.includes(project) ? old.filter((item) => item !== project) : [...old, project]));
  }

  /** Закрыть схему: Гант на всю доску, выбор ПФ и подсветка «На Ганте» сняты, предпросмотр автораспределения отменён. */
  function closeScheme() {
    setSelectedKb(null);
    setSelectedPf(null);
    setFocusPf(null);
    autoplan.cancel();
  }

  function selectKb(project: string, item: KbRef) {
    // Щелчок по уже выбранной КБ закрывает схему.
    if (kb && selectedKb?.project === project && kb.task.id === item.task.id) { closeScheme(); return; }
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
      const known = new Map(versionsRef.current);
      try {
        const result = await productionApi.boardAssign({ operator_id: operatorId, requested_start: start, items });
        setNote({ refused: result.refused.map(refusedText), warnings: result.warnings });
        const before = (result as Partial<BoardMoveResult>).before ?? [];
        if (result.placed.length) pushUndo({ label, before, from: versionsBefore(before, known) }, label);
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
    const own = sharesOf(op, bar.fromOperatorId)[0];
    const label = `Перенос ${taskItemLabel(task)} · ${operationName(op)} на ${person.name}`;
    if (own?.started_at || own?.finished_at) {
      setNote({ refused: [`${taskItemLabel(task)} · ${operationName(op)}: уже взял(а) работу — переносить нельзя`], warnings: [] });
      return;
    }
    const start = requestedAt(moment);
    const run = (bindings?: ProductionMachineBinding[]) => {
      setNote(null);
      return mutate(`move:${op.id}`, async () => {
        const known = new Map(versionsRef.current);
        try {
          const result = await boardMoveApi.move({
            operation_id: op.id, task_id: task.id, task_version: task.version, from_operator_id: bar.fromOperatorId, to_operator_id: personId, requested_start: start,
            ...(bindings ? { machine_bindings: bindings } : {}),
          });
          setNote({ refused: result.refused.map(refusedText), warnings: result.warnings });
          pushUndo({ label, before: result.before, from: versionsBefore(result.before, known) }, label);
          return {};
        } catch (reason) {
          if (reason instanceof ApiError && reason.status === 409) { setNote({ refused: [STALE], warnings: [] }); return {}; }
          throw reason;
        } finally {
          setBoardTick((value) => value + 1);
        }
      });
    };
    // Тот же человек — время сдвигается, станки остаются; другой человек — станки выбирают заново (как при назначении).
    if (personId === bar.fromOperatorId) { void run(); return; }
    void chooseMachines(personId, start, [boardItem(task, op)], (bindings) => run(bindings[0]));
  }

  // «Снять»: окно подтверждения с тем, что изменится; сервер возвращает окна до снятия (снятая доля и сдвинутые у бригады).
  function unassign(task: ProductionTask, op: ProductionOperation, personId: string) {
    setRemoving(null);
    const name = operators.find((item) => item.id === personId)?.name ?? "Монтажник";
    const label = `Снят ${name}: ${taskItemLabel(task)} · ${operationName(op)}`;
    setNote(null);
    void mutate(op.id, async () => {
      const known = new Map(versionsRef.current);
      try {
        const result = await boardMoveApi.unassign({ task_id: task.id, task_version: task.version, operation_id: op.id, operator_id: personId });
        setNote({ refused: [], warnings: result.warnings });
        // Снятие последнего исполнителя отменило задание: before пуст — отменять нечем.
        pushUndo({ label, before: result.before, from: versionsBefore(result.before, known) }, label);
        return result;
      } catch (reason) {
        if (reason instanceof ApiError && reason.status === 409) { setNote({ refused: [STALE], warnings: [] }); return {}; }
        throw reason;
      } finally {
        setBoardTick((value) => value + 1);
      }
    });
  }

  async function undo() {
    const step = undoStack[undoStack.length - 1];
    if (!step || busy) return;
    await mutate("undo", async () => {
      try {
        const result = await boardMoveApi.restore(step.before);
        // Шаг снимается только после успеха; версии заданий в более старых шагах — на новые (отмена тоже поднимает версию).
        setUndoStack((old) => rebaseSteps(old.filter((item) => item !== step), step, result.tasks));
        setToast({ text: `Отменено: ${step.label}` });
        if (result.warnings?.length) setNote({ refused: [], warnings: result.warnings });
      } catch (reason) {
        if (reason instanceof ApiError && reason.status === 409) { setToast({ text: "Доска изменилась, отменить нельзя — обновите", stale: true }); setUndoStack([]); return {}; }
        throw reason;
      } finally {
        setBoardTick((value) => value + 1);
      }
      return {};
    });
  }
  // Окно поверх доски (станки, «Снять», любое диалоговое окно) — Ctrl+Z не трогает доску под ним.
  const modalOpen = Boolean(machineRequest || removing || applyMachines);
  const modalRef = useRef(false);
  modalRef.current = modalOpen;
  const escRef = useRef({ pick: false, kb: false, draft: false, close: () => {} });
  const undoRef = useRef(undo);
  undoRef.current = undo;
  escRef.current = { pick: Boolean(selectedPf), kb: Boolean(kb), draft: Boolean(autoplan.draft), close: closeScheme };
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      const target = event.target as HTMLElement | null;
      if (modalRef.current || document.querySelector('[role="dialog"][aria-modal="true"]')) return;
      if (target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.tagName === "SELECT" || target.isContentEditable)) return;
      if ((event.ctrlKey || event.metaKey) && !event.shiftKey && (event.code === "KeyZ" || event.key.toLowerCase() === "z")) {
        event.preventDefault();
        void undoRef.current();
      } else if (event.key === "Escape") {
        // Первый Esc снимает выбор ПФ; закрывает схему только когда нет выбора, окна Ганта и предпросмотра автораспределения.
        const state = escRef.current;
        if (state.pick) setSelectedPf(null);
        else if (state.kb && !state.draft && !document.querySelector("[data-esc-layer]")) state.close();
      }
    }
    // Захват: Esc видит выбор ПФ до того, как схема сама его сняла (иначе первый Esc снял бы выбор и сразу закрыл схему).
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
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

  /** «На Ганте»: Гант переходит к дню окна ПФ (если окна нет в показанных днях), потом строка человека прокручивается в вид
   *  (ResourceGantt) и полоса подсвечивается. Окно ПФ — любое из окон людей; то, что уже на экране, не двигает Гант. */
  function showOnGantt(key: PfKey) {
    const slots = nodes.find((node) => node.key === key)?.slots ?? [];
    const first = days[0];
    const last = days[days.length - 1];
    if (slots.length && !slots.some((slot) => shopDay(slot.finish) >= first && shopDay(slot.start) <= last)) {
      const target = shopDay(slots[0].start);
      setAnchor(scale === "day" ? target : mondayOf(target));
    }
    setFocusSeq((value) => value + 1);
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

  async function handOver(task: ProductionTask, target: string) {
    if (!target) {
      if (selectedKb?.taskId === task.id) setSelectedKb(null);
      void mutate(`handover:${task.id}`, () => productionApi.handOver(task.id, task.version, target));
      return;
    }
    // «Отдать в ЖУК» — из окна подтверждения: отказ сервера показывает окно (у себя), доску только перечитываем.
    try {
      await productionApi.handOver(task.id, task.version, target);
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 409) void mutate(`handover:${task.id}`, async () => ({}));
      throw reason;
    }
    if (selectedKb?.taskId === task.id) setSelectedKb(null);
    void mutate(`handover:${task.id}`, async () => ({}));
  }

  // Выбранная КБ видна в списке проектов: при выборе и при переходе доски в раскладку «split» (список стал ниже) список —
  // только он, не страница — прокручивается к её строке.
  const boardReady = Boolean(selectedKb && boards[selectedKb.project]);
  useEffect(() => {
    const list = rootRef.current?.querySelector<HTMLElement>(".rb-p-list");
    const rowNode = list?.querySelector<HTMLElement>(".rb-kbr.cur");
    if (!list || !rowNode) return;
    const box = list.getBoundingClientRect();
    const rect = rowNode.getBoundingClientRect();
    if (rect.top < box.top || rect.bottom > box.bottom) list.scrollTop += rect.top - box.top - Math.max(0, (box.height - rect.height) / 2);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedKb?.taskId, boardReady, Boolean(kb)]);

  const draft = autoplan.draft;
  const ghostsForGantt = draft?.ghosts ?? [];
  const ghostsForScheme = kb ? ghostsForGantt.filter((ghost) => (ghost.taskId && ghost.taskId === kb.task.id) || (ghost.techcardId && ghost.techcardId === kb.task.techcard_id)) : [];
  const pickMode = Boolean(selectedPf) && canEdit;
  const step = scaleStep(scale);
  const removingTask = removing ? live.find((entry) => entry.id === removing.taskId) : undefined;
  const removingOp = removingTask?.operations.find((entry) => entry.id === removing?.operationId);
  const removingName = removing ? operators.find((entry) => entry.id === removing.personId)?.name ?? "Монтажник" : "";
  const toastUndo = undoStack.length > 0;

  return <div className="rb" ref={rootRef}>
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
          <button type="button" className="primary" disabled={autoplan.busy || Boolean(busy)} onClick={() => (draft.machines.length ? openApplyMachines() : applyDraft())}>Применить</button>
        </>
        : <span className="danger-text">{autoplan.error}</span>}
    </div>}
    <div className={`rb-layout${kb ? " split" : ""}`}>
      <div className="rb-left">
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
          focusTaskId={kb?.task.id} focusPf={focusPf} focusSeq={focusSeq} compact={Boolean(kb)}
          onPlace={(personId, moment) => { if (selectedPf) placePf(selectedPf, personId, moment); }}
          onDropPf={(personId, moment, key) => placePf(key, personId, moment)}
          onDropBar={moveBar}
          onRemove={(task, op, personId) => setRemoving({ taskId: task.id, operationId: op.id, personId })}
          onShowOnScheme={showOnScheme}
          onOpenTask={(task, op) => openTask(task.id, op.id)}
          onMade={recordMade}
          onAddShare={addShare}
          onHandOver={handOver} checkHandOver={(task) => productionApi.handOverCheck(task.id)}
        />
        <div className="rb-legend">
          {Object.entries(colors).map(([project, index]) => <span key={project}><i className={`p${index}`} />{project}</span>)}
          <span><i className="late" />затянулось</span>
          {kb && <span><i className="kb" />КБ на схеме ниже</span>}
          {draft && <span><i className="ghost" />предложено</span>}
        </div>
      </section>
      {kb && <div className="rb-scheme-slot">
        <ResourceScheme kb={kb} nodes={nodes} ghosts={ghostsForScheme} selected={selectedPf} onSelect={setSelectedPf} onDragStart={startDragPf}
          candidates={candidates} onPickCandidate={(key, candidate) => placePf(key, candidate.operatorId, candidate.start)} onShowOnGantt={showOnGantt}
          onAutoplan={() => previewScope({ project: kb.task.project, kb: { taskId: kb.isFuture ? null : kb.task.id, techcardId: kb.task.techcard_id ?? null } })}
          autoplanBusy={autoplan.busy} canEdit={canEdit && !kb.task.handed_to} onClose={closeScheme} />
      </div>}
      </div>
      <ResourceProjects
        tasks={tasks} ready={ready} tiles={tiles} projectDeadlines={projectDeadlines} stuck={today?.stuck ?? []} boards={boards} open={open}
        selected={selectedKb && kb ? { project: selectedKb.project, taskId: kb.task.id } : selectedKb} runs={runs} today={todayIso} canEdit={canEdit} busy={Boolean(busy)} autoplanBusy={autoplan.busy}
        canOpenProject={Boolean(openProject)}
        onToggle={toggleProject} onSelect={selectKb} onRun={(techcardId, text) => setRuns((old) => ({ ...old, [techcardId]: text }))}
        onAutoplan={previewScope} onHandBack={(task) => handOver(task, "")} onOpenProject={(project) => openProject?.(project)}
      />
    </div>
    {!kb && <div className="rb-scheme-slot">
      <div className="panel rb-scheme-empty">Выберите КБ в панели «Проекты» — здесь появится схема её ПФ: кто что делает и когда.</div>
    </div>}

    {toast && <div className="rb-toast" role="status">
      <span>{toast.text}</span>
      {toastUndo && !toast.stale && <button type="button" onClick={() => void undo()} disabled={Boolean(busy)}>Отменить</button>}
      <button type="button" className="rb-toast-x" aria-label="Скрыть" onClick={() => setToast(null)}>×</button>
    </div>}

    {machineRequest && <PageWindow label="Станки для назначения" size="m" close={() => { machineSequence.current++; setMachineRequest(null); }}>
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
    {applyMachines && draft && <PageWindow label="Станки для автораспределения" size="m" close={() => setApplyMachines(false)}>
      <div className="panel"><h2>Станки для автораспределения</h2>
        <p>Выберите станки по выданной ЭТК для операций, где они нужны: без них автораспределение не применится.</p>
        {draft.machines.map((item) => <div key={item.operationId}><h3>{item.label}</h3>
          <ProductionMachinePicker selectionKey={`${draft.fingerprint}:${item.operationId}`} resources={item.resources} version={item.version}
            onChange={(value) => setApplyChoices((old) => ({ ...old, [item.operationId]: value }))} /></div>)}
        <button className="primary" disabled={Boolean(busy) || autoplan.busy || !draft.machines.every((item) => applyChoices[item.operationId]?.key === `${draft.fingerprint}:${item.operationId}` && applyChoices[item.operationId].ready)}
          onClick={() => applyDraft(Object.fromEntries(draft.machines.flatMap((item) => {
            const picked = applyChoices[item.operationId]?.bindings;
            return picked ? [[item.operationId, picked]] : [];
          })))}>Применить с выбранными станками</button>
      </div>
    </PageWindow>}
    {removing && removingTask && removingOp && <PageWindow label={`Снять ${removingName} с этапа`} size="confirm" dismissable close={() => setRemoving(null)}>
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
