import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from "react";
import {
  ApiError, failureText, kitsetsApi, productionApi,
  type BoardAssignItem, type BoardAssignResult, type BoardData, type BoardTask, type KitsetTile, type ProductionAbsence, type ProductionLaunchable, type ProductionMachineBinding,
  type ProductionOperation, type ProductionOperator, type ProductionResources, type ProductionShift, type ProductionSkill, type ProductionTask,
} from "./api";
import { boardMoveApi, rebaseSteps, versionsBefore, type BoardMoveResult } from "./boardMoveApi";
import { formatDayMonth } from "./format";
import {
  DEFAULT_SHIFT, firstFreeStart, inRange, installers, isoDay, loadWindow, mondayOf, periodLabel, rangeDays, removalChanges, requestedAt, SCALE_LABEL, scaleStep,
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
import { ResourceProjects, runProblem } from "./ResourceProjects";
import { ResourceScheme } from "./ResourceScheme";
import { DRAG_PF, type AutoplanScope, type KbRef, type PfCandidate, type PfKey, type PlanContext, type UndoStep } from "./resourceBoardTypes";
import { useBoardAutoplan } from "./useBoardAutoplan";
import { formatServerClock, serverDay, shopNow, shopToday } from "./serverTime";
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
  /** «Календарь цеха» не загружен ни разу: доска только смотрится, свободные часы не пишутся. */
  calendarMissing?: boolean;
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
/** Тост действия: «Отменить» в нём отменяет ровно `step` — шаг этого действия (нет шага — отменить нельзя, текст говорит почему). */
type Toast = { text: string; step?: UndoStep; stale?: boolean };

const REFRESH_MS = 60_000;
const STALE = "Доска изменилась — обновите";
const JUST_LAUNCHED = "КБ только что запущена — обновляю доску";
const NO_UNDO = "отменить нельзя";
const RUN_CHANGED = "Тираж изменён — посчитайте автораспределение заново";
/** Перечитать раскрытые проекты при возврате в окно — не чаще раза в 30 с. */
const FOCUS_REFRESH_MS = 30_000;


/** Подпись заданий проекта (id:версия): доска проекта перечитывается, только когда она меняется (PROD-25). */
function projectSignatures(tasks: ProductionTask[]) {
  const result = new Map<string, string[]>();
  for (const task of tasks) result.set(task.project, [...(result.get(task.project) ?? []), `${task.id}:${task.version}:${task.status}`]);
  return new Map(Array.from(result, ([project, items]) => [project, items.sort().join(",")]));
}

/** Задания ответа назначения — в доску проекта сразу, до перечитывания: созданное задание КБ заменяет её будущее задание,
 *  и следующий бросок идёт уже по id операции (PROD-08). Группа оборудования операций — от прежней строки доски. */
export function mergeAssigned(boards: Record<string, BoardData | null | undefined>, tasks: ProductionTask[]) {
  let next = boards;
  for (const task of tasks) {
    const board = next[task.project];
    if (!board) continue;
    const existing = board.tasks.find((item) => item.id === task.id);
    const template = existing ?? board.future.find((item) => item.techcard_id && item.techcard_id === task.techcard_id);
    const merged: BoardTask = {
      ...task, pending: false,
      operations: task.operations.map((op) => ({
        ...op,
        equipment: (template?.operations.find((item) => item.id === op.id) ?? template?.operations.find((item) => item.position === op.position))?.equipment
          ?? { key: "", label: "", limited: false },
      })),
    };
    next = {
      ...next,
      [task.project]: {
        ...board,
        tasks: existing ? board.tasks.map((item) => (item.id === task.id ? merged : item)) : [...board.tasks, merged],
        future: existing ? board.future : board.future.flatMap((item) => {
          if (item.techcard_id !== task.techcard_id) return [item];
          // Запущена часть остатка: будущее задание КБ остаётся на остаток (launched — уже запущено), как после перечитывания.
          const rest = item.quantity - task.quantity;
          return rest > 0 ? [{ ...item, quantity: rest, launched: (item.launched ?? 0) + task.quantity }] : [];
        }),
      },
    };
  }
  return next;
}

/** «techcard:position» ключа ПФ будущего задания. */
function cardPosition(key: PfKey): { techcardId: string; position: number } | null {
  const match = /^(.+):(\d+)$/.exec(key);
  return match ? { techcardId: match[1], position: Number(match[2]) } : null;
}

function hhmm(moment: number) {
  return formatServerClock(moment);
}

export function ResourceBoard({ tasks, operators, site: viewerSite = "", skills, absences, shift, calendarMissing = false, holidays = [], projectDeadlines = {}, canEdit, busy, mutate, openTask, openProject }: ResourceBoardProps) {
  const workShift = shift ?? DEFAULT_SHIFT;
  const [now, setNow] = useState(() => shopNow().getTime());
  const [scale, setScale] = useState<GanttScale>("week");
  const [anchor, setAnchor] = useState(() => shopToday());
  const [siteChoice, setSiteChoice] = useState("");
  const [today, setToday] = useState<ShopToday | null>(null);
  const [ready, setReady] = useState<ProductionLaunchable[]>([]);
  const [tiles, setTiles] = useState<{ items: KitsetTile[]; statuses: string[] }>({ items: [], statuses: [] });
  const urlProject = useRef(urlParam("project")).current;
  const [open, setOpen] = useState<string[]>(urlProject ? [urlProject] : []);
  const [selectedKb, setSelectedKb] = useState<{ project: string; taskId: string; techcardId?: string | null } | null>(null);
  const [boards, setBoards] = useState<Record<string, BoardData | null | undefined>>({});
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
  // Идёт проверка станков для назначения (запрос /board/resources): новый перенос ждёт её, а не отменяет.
  const [checking, setChecking] = useState(false);
  // Назначение ПФ идёт (проверка станков, окно станков, запись): подпись ПФ; блоки схемы на это время не тащатся.
  const [assigning, setAssigning] = useState("");
  // Идёт запись действия доски (а не только перечитывание страницы после неё).
  const [writing, setWriting] = useState(false);
  const busyRef = useRef(busy);
  busyRef.current = busy;
  // Задания, созданные назначениями на этой доске: техкарта → id задания и номер назначения (для переноса, начатого до ответа).
  const createdLog = useRef<Array<{ techcardId: string; taskId: string; epoch: number }>>([]);
  const assignEpoch = useRef(0);
  const dragEpoch = useRef<{ key: PfKey; epoch: number } | null>(null);
  const needReload = useRef(false);
  const [reloadAsk, setReloadAsk] = useState(0);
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
    const timer = window.setInterval(() => { setNow(shopNow().getTime()); if (!document.hidden) void loadToday(viewerSite || siteChoice); }, REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [loadToday, viewerSite, siteChoice, planVersion]);

  useEffect(() => { kitsetsApi.list("upd").then(setTiles).catch(() => setTiles({ items: [], statuses: [] })); }, []);
  // КБ к запуску меняются, когда задание появилось или ушло (не на каждую версию задания) — и когда ОТК списал штуку:
  // задания прежние, поэтому список перечитывается и при возврате в окно (`focusRefresh`).
  // Не прочиталось — прежний список остаётся: обрыв связи не убирает КБ с доски, о нём говорит строка сверху.
  const [readyAsk, setReadyAsk] = useState(0);
  const [readyError, setReadyError] = useState("");
  const launchKey = live.map((task) => task.id).sort().join(",");
  useEffect(() => {
    if (!canEdit) return;
    let alive = true;
    productionApi.launchable()
      .then((result) => { if (alive) { setReady(result.items); setReadyError(""); } })
      .catch((reason) => { if (alive) setReadyError(failureText(reason, "Список КБ к запуску не обновился")); });
    return () => { alive = false; };
  }, [canEdit, launchKey, readyAsk]);

  // Доски открытых проектов и проекта выбранной КБ: операции с выданной техкартой и будущие задания. Проект читается при
  // раскрытии и потом — только когда изменились его задания (действие → одно перечитывание одного проекта, PROD-25).
  const wanted = Array.from(new Set([...open, selectedKb?.project ?? ""].filter(Boolean)));
  const wantedKey = wanted.join("|");
  const signatures = useMemo(() => projectSignatures(tasks), [tasks]);
  const signaturesRef = useRef(signatures);
  signaturesRef.current = signatures;
  const loadedAt = useRef<Map<string, string>>(new Map());
  const boardTicket = useRef<Map<string, number>>(new Map());
  const shownProjects = useRef<Set<string>>(new Set());
  const lastRefresh = useRef(Date.now());
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const loadBoard = useCallback(async (project: string): Promise<BoardData | null> => {
    const ticket = (boardTicket.current.get(project) ?? 0) + 1;
    boardTicket.current.set(project, ticket);
    loadedAt.current.set(project, signaturesRef.current.get(project) ?? "");
    lastRefresh.current = Date.now();
    try {
      const result = await productionApi.board(project);
      const board: BoardData = { project, tasks: result.tasks ?? [], future: result.future ?? [], skipped: result.skipped ?? [] };
      if (mounted.current && boardTicket.current.get(project) === ticket) setBoards((old) => ({ ...old, [project]: board }));
      return board;
    } catch {
      if (mounted.current && boardTicket.current.get(project) === ticket) setBoards((old) => ({ ...old, [project]: null }));
      return null;
    }
  }, []);
  useEffect(() => {
    const list = wantedKey ? wantedKey.split("|") : [];
    for (const project of list) {
      const fresh = !shownProjects.current.has(project);
      if (fresh || loadedAt.current.get(project) !== (signatures.get(project) ?? "")) void loadBoard(project);
    }
    shownProjects.current = new Set(list);
  }, [wantedKey, signatures, loadBoard]);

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
    // Несколько запусков одной КБ — самый новый (созданный этим назначением; после него selectedKb держит его id).
    const launched = board?.tasks.filter((item) => item.techcard_id === card && item.status !== "Отменено")
      .sort((a, b) => b.created_at.localeCompare(a.created_at))[0];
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
  const boardTasks: BoardTask[] = useMemo(() => Object.values(boards).flatMap((board) => board?.tasks ?? []), [boards]);

  // Ключ ПФ меняется, когда будущее задание КБ стало заданием (и обратно после «Отменить»). Выбор ПФ и бросок держатся за
  // техкарту и этап: перечитывание доски посреди выбора или переноса их не теряет.
  const identities = useRef<Map<PfKey, { techcardId: string; position: number }>>(new Map());
  for (const item of [...boardTasks, ...futureTasks]) {
    if (!item.techcard_id) continue;
    for (const op of item.operations) identities.current.set(pfKey(item, op.position, op.id), { techcardId: item.techcard_id, position: op.position });
  }
  const identityOf = (key: PfKey) => identities.current.get(key) ?? cardPosition(key);
  useEffect(() => {
    if (!selectedPf || !nodes.length || nodes.some((node) => node.key === selectedPf)) return;
    const same = identityOf(selectedPf);
    const moved = same && nodes.find((node) => node.techcardId === same.techcardId && node.position === same.position);
    if (moved) setSelectedPf(moved.key);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nodes, selectedPf]);

  const colors = useMemo(() => Object.fromEntries(Array.from(new Set(live.map((task) => task.project))).sort((a, b) => a.localeCompare(b, "ru"))
    .map((project, index) => [project, (index % 8) + 1])), [live]);
  // Легенда — только проекты, у которых есть полоса в показанном периоде у показанных людей; цвета от всех заданий (не прыгают).
  const legend = useMemo(() => {
    const shown = new Set<string>();
    for (const task of live) {
      if (task.handed_to || shown.has(task.project)) continue;
      const visible = task.operations.some((op) => people.some((person) => sharesOf(op, person.id).some((share) => {
        const window = loadWindow(task, op, share, workShift);
        return Boolean(window && inRange(window.start, window.finish, days));
      })));
      if (visible) shown.add(task.project);
    }
    return Object.entries(colors).filter(([project]) => shown.has(project));
  }, [live, people, workShift, days, colors]);
  const states = useMemo(() => Object.fromEntries((today?.people ?? []).map((person) => [person.id, person.state as string])), [today]);

  /** Тост действия. Шаг с окнами — в стопку отмены, и «Отменить» тоста отменяет ровно его. Действие без шага отменить нельзя:
   *  тост говорит это словами, стопка сбрасывается — Ctrl+Z не отменит более раннее действие поверх этого (PROD-03). */
  const pushUndo = useCallback((step: UndoStep | null, text: string, reason = NO_UNDO) => {
    if (step && step.before.length) {
      setUndoStack((old) => [...old.slice(-19), step]);
      setToast({ text, step });
      return;
    }
    setUndoStack([]);
    setToast({ text: `${text} · ${reason}` });
  }, []);

  /** Введённые тиражи будущих КБ проекта, отличные от остатка (весь остаток сервер берёт сам). */
  function runsOfProject(project: string): Record<string, number> {
    return Object.fromEntries((boards[project]?.future ?? []).flatMap((item) => {
      const text = item.techcard_id ? runs[item.techcard_id] : undefined;
      const run = typedRun(item.quantity, text);
      return item.techcard_id && text !== undefined && run.valid && run.value !== item.quantity ? [[item.techcard_id, run.value]] : [];
    }));
  }
  const runsKey = (project: string) => JSON.stringify(Object.entries(runsOfProject(project)).sort());
  // Тиражи, с которыми посчитан предпросмотр: тираж проекта изменили после расчёта — предпросмотр отменяется (иначе
  // «Применить» запустил бы старый тираж).
  const draftRuns = useRef<{ project: string; key: string } | null>(null);
  const draftRunStale = (project: string) => Boolean(runProblem(boards[project], runs))
    || (draftRuns.current?.project === project && draftRuns.current.key !== runsKey(project));

  /** mutate страницы, но с отметкой «идёт запись доски»: пока она идёт, схема не даёт тащить и нажимать блоки. */
  const write: Mutate = (key, operation) => mutate(key, async () => {
    setWriting(true);
    try { return await operation(); } finally { setWriting(false); }
  });
  // Назначение, записанное, пока страница ещё перечитывала задания после прошлой записи, перечитывает их, когда она закончит.
  useEffect(() => {
    if (busy || !needReload.current) return;
    needReload.current = false;
    void mutate("board-reload", async () => ({}));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [busy, reloadAsk]);

  const deadlineOf = useCallback((project: string) => projectDeadlines[project.toLowerCase()]?.deadline ?? null, [projectDeadlines]);
  const autoplan = useBoardAutoplan({
    site: effectiveSite, deadlineOf,
    runsOf: (project) => runsOfProject(project),
    onApplied: (undo, message) => { pushUndo(undo && { ...undo, from: versionsBefore(undo.before, applyFrom.current) }, message); void write("autoplan", async () => ({})); },
  });

  function applyDraft(bindings?: Parameters<typeof autoplan.apply>[0]) {
    const current = autoplan.draft;
    if (current && draftRunStale(current.scope.project)) {
      setApplyMachines(false);
      autoplan.cancel();
      setNote({ refused: [], warnings: [RUN_CHANGED] });
      return;
    }
    applyFrom.current = new Map(versionsRef.current);
    setApplyMachines(false);
    void autoplan.apply(bindings);
  }

  function openApplyMachines() {
    setApplyChoices({});
    setApplyMachines(true);
  }

  useEffect(() => {
    const current = autoplan.draft;
    if (!current || !draftRuns.current || draftRuns.current.project !== current.scope.project) return;
    if (draftRunStale(current.scope.project)) {
      setApplyMachines(false);
      autoplan.cancel();
      setNote({ refused: [], warnings: [RUN_CHANGED] });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runs, boards, autoplan.draft]);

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
    setChecking(true);
    setNote({ refused: [], warnings: ["Проверяем станки по выданной ЭТК…"] });
    try {
      const result = await productionApi.boardResources({ operator_id: operatorId, items });
      if (sequence !== machineSequence.current) { setAssigning(""); return; }
      if (!Array.isArray(result.items) || result.items.length !== items.length || result.items.some((item, index) => item.index !== index || item.resources === undefined)) throw new Error("Не получены требования к станкам для всех операций");
      const resources = result.items.map((item) => item.resources);
      setNote(null);
      if (resources.every((item) => item === null || item.enabled === false)) { await save(items.map(() => undefined)); return; }
      setMachineRequest({ id: sequence, items, resources, operator: operatorId, start, save });
    } catch (reason) {
      setAssigning("");
      if (sequence === machineSequence.current) setNote({ refused: [reason instanceof Error ? reason.message : "Станки не загружены"], warnings: [] });
    }
    finally { if (sequence === machineSequence.current) setChecking(false); }
  }

  /** `fromFuture` — id будущего задания КБ, с которого назначали: схема переходит на созданное задание, только если мастер
   *  всё ещё на этой будущей КБ. */
  function runAssign(operatorId: string, start: string, items: BoardAssignItem[], label: string, checked = false, fromFuture = ""): Promise<unknown> {
    if (!checked) return chooseMachines(operatorId, start, items, (bindings) => runAssign(operatorId, start,
      items.map((item, index) => ({ ...item, ...(bindings[index] !== undefined ? { machine_bindings: bindings[index] } : {}) })), label, true, fromFuture));
    setNote(null);
    // Задания, что уже были на доске до броска: повтор после 409 идёт только в задание, которого тогда не было.
    const seen = new Set([...live, ...boardTasks].map((task) => task.id));
    const operation = async () => {
      const known = new Map(versionsRef.current);
      const send = (list: BoardAssignItem[]) => productionApi.boardAssign({ operator_id: operatorId, requested_start: start, items: list });
      let result: BoardAssignResult;
      try {
        try {
          result = await send(items);
        } catch (reason) {
          if (!(reason instanceof ApiError && reason.status === 409)) throw reason;
          // КБ только что запустили (первым назначением с этой доски или в другой вкладке): тот же ПФ — по заданию, один раз.
          const relaunched = await afterLaunch(items, seen);
          if (relaunched === null) throw reason;
          if ("refused" in relaunched) { setNote({ refused: [relaunched.refused], warnings: [] }); return {}; }
          setNote({ refused: [], warnings: [JUST_LAUNCHED] });
          result = await send(relaunched.items);
        }
      } catch (reason) {
        if (reason instanceof ApiError && reason.status === 409) {
          setNote({ refused: [STALE], warnings: [] });
          for (const project of projectsOf(items)) void loadBoard(project);
          return {};
        }
        throw reason;
      }
      // Ответ доски, запрошенный до назначения, не должен затереть влитое: билет проекта поднимается.
      for (const project of new Set((result.tasks ?? []).map((task) => task.project))) {
        boardTicket.current.set(project, (boardTicket.current.get(project) ?? 0) + 1);
      }
      setBoards((old) => mergeAssigned(old, result.tasks ?? []));
      const created = new Set((result.created ?? []).map((item) => item.id));
      const epoch = ++assignEpoch.current;
      for (const task of result.tasks ?? []) {
        if (created.has(task.id) && task.techcard_id) createdLog.current.push({ techcardId: task.techcard_id, taskId: task.id, epoch });
      }
      // Первое назначение создало задание КБ: схема переходит на него, если мастер всё ещё на той будущей КБ.
      setSelectedKb((old) => {
        if (!old || !fromFuture || old.taskId !== fromFuture) return old;
        const hit = (result.tasks ?? []).find((task) => created.has(task.id) && task.project === old.project && task.techcard_id && task.techcard_id === old.techcardId);
        return hit ? { ...old, taskId: hit.id } : old;
      });
      setNote({ refused: result.refused.map(refusedText), warnings: result.warnings });
      const before = (result as Partial<BoardMoveResult>).before ?? [];
      if (result.placed.length) pushUndo(before.length ? { label, before, from: versionsBefore(before, known) } : null, label);
      return {};
    };
    // Страница ещё перечитывает задания после прошлой записи (busy), а запись доски закончилась: следующее назначение
    // идёт сразу, задания страница перечитает, когда освободится.
    if (busyRef.current) {
      setWriting(true);
      return operation()
        .catch((reason) => setNote({ refused: [failureText(reason, "Не назначено")], warnings: [] }))
        .finally(() => { setWriting(false); setAssigning(""); needReload.current = true; setReloadAsk((value) => value + 1); });
    }
    return write("board-assign", operation).finally(() => setAssigning(""));
  }

  function projectOfCard(techcardId: string) {
    for (const board of Object.values(boards)) {
      if (board && [...board.tasks, ...board.future].some((item) => item.techcard_id === techcardId)) return board.project;
    }
    return pool.find((item) => item.techcard_id === techcardId)?.project ?? "";
  }

  function projectsOf(items: BoardAssignItem[]) {
    return Array.from(new Set(items.map((item) => ("task_id" in item
      ? [...pool, ...boardTasks].find((task) => task.id === item.task_id)?.project ?? ""
      : projectOfCard(item.techcard_id))).filter(Boolean)));
  }

  /** 409 на ПФ будущей КБ: доска проекта перечитывается. КБ стала заданием, которого до броска на доске не было, и будущего
   *  задания у неё больше нет — ПФ того же этапа идут по id операции этого задания. Свободный ПФ нашёлся только в более раннем
   *  задании КБ — назначать туда молча нельзя: { refused } со словами. Иначе — null: доска устарела по другой причине. */
  async function afterLaunch(items: BoardAssignItem[], seen: Set<string>): Promise<{ items: BoardAssignItem[] } | { refused: string } | null> {
    if (!items.some((item) => "techcard_id" in item)) return null;
    const fresh = new Map<string, BoardData | null>();
    for (const project of projectsOf(items)) fresh.set(project, await loadBoard(project));
    const mapped: BoardAssignItem[] = [];
    for (const item of items) {
      if (!("techcard_id" in item)) { mapped.push(item); continue; }
      const board = fresh.get(projectOfCard(item.techcard_id));
      if (!board || board.future.some((future) => future.techcard_id === item.techcard_id)) return null;
      const free = (candidate: BoardTask) => candidate.techcard_id === item.techcard_id && candidate.status !== "Отменено"
        && !candidate.handed_to && candidate.operations.some((op) => op.position === item.position && !op.operator_ids.length);
      const task = board.tasks.filter((candidate) => free(candidate) && !seen.has(candidate.id))
        .sort((a, b) => b.created_at.localeCompare(a.created_at))[0];
      if (!task) {
        const older = board.tasks.find((candidate) => free(candidate) && seen.has(candidate.id));
        if (!older) return null;
        return { refused: `${taskItemLabel(older)}: КБ уже запущена раньше (${older.number}), нового задания нет — ПФ не назначен. Выберите его на схеме этого задания.` };
      }
      const op = task.operations.find((candidate) => candidate.position === item.position)!;
      mapped.push({ task_id: task.id, task_version: task.version, operation_id: op.id, ...(item.machine_bindings ? { machine_bindings: item.machine_bindings } : {}) });
    }
    return { items: mapped };
  }

  /** Перенос начали на будущей КБ (ключ техкарты) до того, как назначение создало её задание: он идёт в это задание, пока
   *  ПФ там свободен, и никогда не запускает второе частичное задание. null — такого задания нет (обычный поиск). */
  function createdTarget(key: PfKey, startedAt: number): { task: ProductionTask; op: ProductionOperation } | { refused: string } | null {
    const card = cardPosition(key);
    if (!card) return null;
    const entry = [...createdLog.current].reverse().find((item) => item.techcardId === card.techcardId && item.epoch > startedAt);
    if (!entry) return null;
    const task = boardTasks.find((item) => item.id === entry.taskId) ?? live.find((item) => item.id === entry.taskId);
    const op = task?.operations.find((item) => item.position === card.position);
    if (!task || !op) return null;
    if (op.operator_ids.length) return { refused: `${taskItemLabel(task)} · ${operationName(op)}: уже назначен в ${task.number} — ПФ остатка тиража выберите на схеме будущей КБ заново` };
    return { task, op };
  }

  function findPf(key: PfKey): { task: ProductionTask; op: ProductionOperation } | null {
    const search: ProductionTask[] = kb ? [kb.task, ...pool, ...boardTasks] : [...pool, ...boardTasks];
    for (const task of search) {
      const op = task.operations.find((item) => pfKey(task as BoardTask, item.position, item.id) === key);
      if (op) return { task, op };
    }
    // Ключ устарел (КБ запустили или запуск отменили, пока ПФ тащили): тот же этап той же КБ, ещё свободный.
    const same = identityOf(key);
    if (!same) return null;
    for (const task of search) {
      if (task.techcard_id !== same.techcardId || task.status === "Отменено" || task.handed_to) continue;
      const op = task.operations.find((item) => item.position === same.position);
      if (op && (task.pending || !op.operator_ids.length)) return { task, op };
    }
    return null;
  }

  // Пока идёт назначение (проверка станков, окно станков, запись доски), блоки схемы не тащатся и не нажимаются; бросок,
  // начатый раньше и отпущенный сейчас, отклоняется словами и нигде не запоминается.
  const blocked = Boolean(assigning) || writing || checking || Boolean(machineRequest);

  function dropLabel(key: PfKey, personId: string) {
    const found = findPf(key);
    const name = operators.find((item) => item.id === personId)?.name ?? "монтажник";
    return `${found ? `${taskItemLabel(found.task)} · ${operationName(found.op)}` : "ПФ"} → ${name}`;
  }

  /** Бросок ПФ на человека (или щелчок по строке при выбранном ПФ). `dragged` — бросок переноса: начатый до ответа
   *  назначения перенос будущей КБ идёт в созданное этим назначением задание. */
  function placePf(key: PfKey, personId: string, moment: number, dragged = false) {
    if (!canEdit) return;
    const started = dragged && dragEpoch.current?.key === key ? dragEpoch.current.epoch : null;
    dragEpoch.current = null;
    if (blocked) {
      setNote({ refused: [assigning ? `Подождите: назначается ${assigning}` : "Подождите: идёт другое действие доски"], warnings: [] });
      return;
    }
    const early = started === null ? null : createdTarget(key, started);
    if (early && "refused" in early) { setSelectedPf(null); setNote({ refused: [early.refused], warnings: [] }); return; }
    const found = early ?? findPf(key);
    const person = people.find((item) => item.id === personId);
    setSelectedPf(null);
    const what = dropLabel(key, personId);
    if (!person) {
      setNote({ refused: [`${what}: ${operators.find((item) => item.id === personId)?.name ?? "монтажник"} не на участке ${effectiveSite || "доски"}`], warnings: [] });
      return;
    }
    if (!found) { setNote({ refused: [`${what}: этого ПФ больше нет на доске — КБ изменилась, выберите ПФ на схеме заново`], warnings: [] }); return; }
    const label = `Назначено ${taskItemLabel(found.task)} · ${operationName(found.op)} → ${person.name}`;
    setAssigning(`${taskItemLabel(found.task)} · ${operationName(found.op)}`);
    void runAssign(personId, requestedAt(moment), [boardItem(found.task, found.op)], label, false, found.task.pending ? found.task.id : "");
  }

  function moveBar(bar: { taskId: string; operationId: string; fromOperatorId: string }, personId: string, moment: number) {
    if (!canEdit || busy) return;
    if (blocked) { setNote({ refused: [assigning ? `Подождите: назначается ${assigning}` : "Подождите: идёт другое действие доски"], warnings: [] }); return; }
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
      return write(`move:${op.id}`, async () => {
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
          if (reason instanceof ApiError && reason.status === 409) { setNote({ refused: [STALE], warnings: [] }); void loadBoardIfShown(task.project); return {}; }
          throw reason;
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
    void write(op.id, async () => {
      const known = new Map(versionsRef.current);
      try {
        const result = await boardMoveApi.unassign({ task_id: task.id, task_version: task.version, operation_id: op.id, operator_id: personId });
        // Предупреждения — одной строкой каждое в заметке над Гантом; странице результат не отдаём, иначе тот же текст
        // встал бы ещё и зелёным «успехом» сверху (PROD-15).
        // «Отменить нельзя: …» сервера (доля взята в работу, у доли были станки) — причина в тосте, в заметке её не повторяем.
        const noUndo = result.warnings.find((line) => line.startsWith("Отменить нельзя"));
        setNote({ refused: [], warnings: result.warnings.filter((line) => line !== noUndo) });
        // Снятие последнего исполнителя отменило задание: before пуст — отменять нечем, тост говорит это словами.
        const cancelled = result.task?.status === "Отменено";
        const reason = noUndo ? noUndo.replace(/^Отменить нельзя/, NO_UNDO) : cancelled ? `задание отменено — ${NO_UNDO}` : NO_UNDO;
        pushUndo({ label, before: result.before, from: versionsBefore(result.before, known) }, label, reason);
        return {};
      } catch (reason) {
        if (reason instanceof ApiError && reason.status === 409) { setNote({ refused: [STALE], warnings: [] }); void loadBoardIfShown(task.project); return {}; }
        throw reason;
      }
    });
  }

  function loadBoardIfShown(project: string) {
    return shownProjects.current.has(project) ? loadBoard(project) : Promise.resolve(null);
  }

  /** Отменить верхний шаг стопки; `wanted` — шаг тоста: если он уже не верхний, ничего не делаем. */
  async function undo(wanted?: UndoStep) {
    const step = undoStack[undoStack.length - 1];
    if (!step || busy || (wanted && wanted !== step)) return;
    await write("undo", async () => {
      try {
        const result = await boardMoveApi.restore(step.before);
        // Шаг снимается только после успеха; версии заданий в более старых шагах — на новые (отмена тоже поднимает версию).
        setUndoStack((old) => rebaseSteps(old.filter((item) => item !== step), step, result.tasks));
        setToast({ text: `Отменено: ${step.label}` });
        if (result.warnings?.length) setNote({ refused: [], warnings: result.warnings });
      } catch (reason) {
        if (reason instanceof ApiError && reason.status === 409) { setToast({ text: "Доска изменилась, отменить нельзя — обновите", stale: true }); setUndoStack([]); return {}; }
        throw reason;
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
    dragEpoch.current = { key, epoch: assignEpoch.current };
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
    // Неверный тираж: автораспределение посчитало бы весь тираж КБ — не считаем, причина видна у строки проекта (PROD-01).
    const problem = runProblem(boards[scope.project], runs);
    if (problem) { setNote({ refused: [], warnings: [problem] }); return; }
    draftRuns.current = { project: scope.project, key: runsKey(scope.project) };
    setSelectedPf(null);
    void autoplan.preview(scope);
  }

  function addShare(task: ProductionTask, op: ProductionOperation, personId: string, pieces: number) {
    if (blocked) { setNote({ refused: [assigning ? `Подождите: назначается ${assigning}` : "Подождите: идёт другое действие доски"], warnings: [] }); return; }
    const slot = firstFreeStart(personId, todayIso, task, op, tasks, workShift, holidays, absences, shopNow(), skills);
    const start = requestedAt(slot?.start ?? shopNow().getTime());
    void chooseMachines(personId, start, [boardItem(task, op)], (bindings) =>
      write(op.id, () => productionApi.share(task.id, op.id, task.version, personId, pieces, start, false, bindings[0])));
  }

  function recordMade(task: ProductionTask, op: ProductionOperation, personId: string, pieces: number, fill: boolean) {
    void write(`made:${op.id}`, () => productionApi.manualOutput(task.id, op.id, pieces, personId, fill));
  }

  async function handOver(task: ProductionTask, target: string) {
    if (!target) {
      if (selectedKb?.taskId === task.id) setSelectedKb(null);
      void write(`handover:${task.id}`, () => productionApi.handOver(task.id, task.version, target));
      return;
    }
    // «Отдать в ЖУК» — из окна подтверждения: отказ сервера показывает окно (у себя), доску только перечитываем.
    try {
      await productionApi.handOver(task.id, task.version, target);
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 409) void write(`handover:${task.id}`, async () => ({}));
      throw reason;
    }
    if (selectedKb?.taskId === task.id) setSelectedKb(null);
    void write(`handover:${task.id}`, async () => ({}));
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

  // Возврат в окно: раскрытые проекты перечитываются (изменения других людей), не чаще раза в 30 с и никогда посреди
  // переноса, выбора ПФ, ожидающих переносов, действия или предпросмотра автораспределения.
  const dragging = useRef(false);
  const focusRefresh = useRef(() => {});
  focusRefresh.current = () => {
    if (Date.now() - lastRefresh.current < FOCUS_REFRESH_MS) return;
    if (dragging.current || selectedPf || blocked || busy || autoplan.draft || autoplan.busy) return;
    lastRefresh.current = Date.now();
    setReadyAsk((value) => value + 1);
    for (const project of shownProjects.current) void loadBoard(project);
  };
  useEffect(() => {
    const start = () => { dragging.current = true; };
    const end = () => { dragging.current = false; };
    const back = () => { if (!document.hidden) focusRefresh.current(); };
    window.addEventListener("dragstart", start, true);
    window.addEventListener("dragend", end, true);
    window.addEventListener("drop", end, true);
    window.addEventListener("focus", back);
    document.addEventListener("visibilitychange", back);
    return () => {
      window.removeEventListener("dragstart", start, true);
      window.removeEventListener("dragend", end, true);
      window.removeEventListener("drop", end, true);
      window.removeEventListener("focus", back);
      document.removeEventListener("visibilitychange", back);
    };
  }, []);

  const draft = autoplan.draft;
  const ghostsForGantt = draft?.ghosts ?? [];
  const ghostsForScheme = kb ? ghostsForGantt.filter((ghost) => (ghost.taskId && ghost.taskId === kb.task.id) || (ghost.techcardId && ghost.techcardId === kb.task.techcard_id)) : [];
  const pickMode = Boolean(selectedPf) && canEdit && !blocked;
  const step = scaleStep(scale);
  const removingTask = removing ? live.find((entry) => entry.id === removing.taskId) : undefined;
  const removingOp = removingTask?.operations.find((entry) => entry.id === removing?.operationId);
  const removingName = removing ? operators.find((entry) => entry.id === removing.personId)?.name ?? "Монтажник" : "";
  const toastUndo = Boolean(toast?.step && toast.step === undoStack[undoStack.length - 1]);

  return <div className="rb" ref={rootRef}>
    {(loadError || readyError) && <div className="warning-inline" role="status">{Array.from(new Set([loadError, readyError].filter(Boolean))).join(" ")}</div>}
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
          <button type="button" className="primary" disabled={autoplan.busy || Boolean(busy) || Boolean(runProblem(boards[draft.scope.project], runs))}
            onClick={() => (draft.machines.length ? openApplyMachines() : applyDraft())}>Применить</button>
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
          people={people} tasks={live} days={days} now={now} shift={workShift} hideFree={calendarMissing} holidays={holidays} absences={absences} skills={skills}
          states={states} colors={colors} ghosts={ghostsForGantt} canEdit={canEdit} busy={Boolean(busy)} pickMode={pickMode}
          focusTaskId={kb?.task.id} focusPf={focusPf} focusSeq={focusSeq} compact={Boolean(kb)}
          onPlace={(personId, moment) => { if (selectedPf) placePf(selectedPf, personId, moment); }}
          onDropPf={(personId, moment, key) => placePf(key, personId, moment, true)}
          onDropBar={moveBar}
          onRemove={(task, op, personId) => setRemoving({ taskId: task.id, operationId: op.id, personId })}
          onShowOnScheme={showOnScheme}
          onOpenTask={(task, op) => openTask(task.id, op.id)}
          onMade={recordMade}
          onAddShare={addShare}
          onHandOver={handOver} checkHandOver={(task) => productionApi.handOverCheck(task.id)}
        />
        <div className="rb-legend">
          {legend.map(([project, index]) => <span key={project}><i className={`p${index}`} />{project}</span>)}
          <span><i className="late" />затянулось</span>
          <span><i className="missed" />не начато, срок прошёл</span>
          <span><i className="group" />«N работ» — серия коротких</span>
          {kb && <span><i className="kb" />КБ на схеме ниже</span>}
          {draft && <span><i className="ghost" />предложено</span>}
        </div>
      </section>
      {kb && <div className="rb-scheme-slot">
        {assigning && <div className="rb-assigning" role="status">Назначаю {assigning}…</div>}
        <ResourceScheme kb={kb} nodes={nodes} ghosts={ghostsForScheme} selected={selectedPf} onSelect={(key) => { if (!blocked) setSelectedPf(key); }} onDragStart={startDragPf}
          candidates={candidates} onPickCandidate={(key, candidate) => placePf(key, candidate.operatorId, candidate.start)} onShowOnGantt={showOnGantt}
          onAutoplan={() => previewScope({ project: kb.task.project, kb: { taskId: kb.isFuture ? null : kb.task.id, techcardId: kb.task.techcard_id ?? null } })}
          autoplanBusy={autoplan.busy} canEdit={canEdit && !kb.task.handed_to && !blocked} onClose={closeScheme}
          calendar={{ shift: workShift, holidays }} />
      </div>}
      </div>
      <ResourceProjects
        tasks={tasks} ready={ready} tiles={tiles} projectDeadlines={projectDeadlines} stuck={today?.stuck ?? []} boards={boards} open={open}
        selected={selectedKb && kb ? { project: selectedKb.project, taskId: kb.task.id } : selectedKb} runs={runs} today={todayIso} canEdit={canEdit} busy={Boolean(busy)} autoplanBusy={autoplan.busy}
        canOpenProject={Boolean(openProject)}
        onToggle={toggleProject} onSelect={selectKb} onRun={(techcardId, text) => setRuns((old) => ({ ...old, [techcardId]: text }))}
        onAutoplan={previewScope} onRetry={(project) => void loadBoard(project)} onHandBack={(task) => handOver(task, "")} onOpenProject={(project) => openProject?.(project)}
      />
    </div>
    {!kb && <div className="rb-scheme-slot">
      <div className="panel rb-scheme-empty">Выберите КБ в панели «Проекты» — здесь появится схема её ПФ: кто что делает и когда.</div>
    </div>}

    {toast && <div className="rb-toast" role="status">
      <span>{toast.text}</span>
      {toastUndo && !toast.stale && <button type="button" onClick={() => void undo(toast.step)} disabled={Boolean(busy)}>Отменить</button>}
      <button type="button" className="rb-toast-x" aria-label="Скрыть" onClick={() => setToast(null)}>×</button>
    </div>}

    {machineRequest && <PageWindow label="Станки для назначения" size="m" close={() => { machineSequence.current++; setMachineRequest(null); setAssigning(""); }}>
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
        {sharesOf(removingOp, removing.personId)[0]?.started_at && <p className="danger-text">Отменить это действие будет нельзя: монтажник уже брал работу.</p>}
        <div className="form-actions">
          <button className="secondary" onClick={() => setRemoving(null)}>Отмена</button>
          <button className="danger" disabled={Boolean(busy)} onClick={() => unassign(removingTask, removingOp, removing.personId)}>Снять {removingName}</button>
        </div>
      </div>
    </PageWindow>}
  </div>;
}
