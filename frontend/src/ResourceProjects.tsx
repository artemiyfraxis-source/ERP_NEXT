import { useState } from "react";
import type { BoardData, BoardTask, KitsetTile, ProductionLaunchable, ProductionTask } from "./api";
import { formatDayMonth, kbLabel } from "./format";
import {
  freeOperations, opProgress, projectClosed, typedRun, waitingLaunchable, type ProjectDeadlines,
} from "./masterBoardModel";
import type { AutoplanScope, KbRef } from "./resourceBoardTypes";
import { taskItemLabel } from "./productionGraph";
import type { TodayStuck } from "./productionTodayApi";
import { StatusChip } from "./StatusChip";
import "./resourceBoard.css";

/* Правая панель «Проекты» (прототип 07.12.2026): проекты по сроку ДЛ → КБ → схема ПФ внизу доски. СТОП / ОЖИД КОМПЛ / ХОЛД —
   короткими серыми строками внизу. Доска проекта (КБ без заданий, будущие задания) читается при раскрытии. */

export interface ResourceProjectsProps {
  tasks: ProductionTask[];
  ready: ProductionLaunchable[];
  tiles: { items: KitsetTile[]; statuses: string[] };
  projectDeadlines: ProjectDeadlines;
  stuck: TodayStuck[];
  /** Доски открытых проектов: undefined — грузится, null — не загрузилась. */
  boards: Record<string, BoardData | null | undefined>;
  open: string[];
  selected: { project: string; taskId: string } | null;
  runs: Record<string, string>;
  today: string;
  canEdit: boolean;
  busy?: boolean;
  autoplanBusy?: boolean;
  canOpenProject: boolean;
  onToggle: (project: string) => void;
  onSelect: (project: string, kb: KbRef) => void;
  onRun: (techcardId: string, text: string) => void;
  onAutoplan: (scope: AutoplanScope) => void;
  /** Доска проекта не загрузилась — прочитать снова. */
  onRetry?: (project: string) => void;
  onHandBack: (task: ProductionTask) => void;
  onOpenProject: (project: string) => void;
}

export type ProjectRow = {
  project: string;
  customer: string;
  deadline: string;
  late: boolean;
  /** Не назначено ПФ и их норма, часы: из доски проекта (задания и будущие задания), пока она не загружена — из заданий. */
  free: number;
  hours: number;
  /** КБ к запуску без задания, чьи ПФ ещё не посчитаны (доска проекта не загружена): /launchable считает операции ЭТК, не ПФ. */
  newKb: number;
  /** Что стоит и почему (из «Сегодня»). */
  stuck: string[];
  /** Блокер проекта (СТОП, ОЖИД КОМПЛ…) или «ХОЛД» — строка серая, без раскрытия. */
  stopped: string;
};

const HOLD = "ХОЛД";

/** Введённый тираж будущей КБ проекта вне 1…N: автораспределение с ним не считают (подсказка — текстом). */
export function runProblem(board: BoardData | null | undefined, runs: Record<string, string>): string {
  for (const task of board?.future ?? []) {
    const run = typedRun(task.quantity, runs[task.techcard_id ?? ""]);
    if (!run.valid) return `Тираж ${taskItemLabel(task)} — от 1 до ${run.full} шт: исправьте, чтобы автораспределить`;
  }
  return "";
}

/** Не назначенные ПФ доски проекта и их норма: свободные операции заданий + все ПФ будущих заданий (как строки КБ). */
function boardFree(board: BoardData) {
  const ops = [
    ...board.tasks.flatMap((task) => freeOperations(task)),
    ...board.future.flatMap((task) => task.operations),
  ];
  return { free: ops.length, seconds: ops.reduce((sum, op) => sum + op.norm_seconds, 0) };
}

export function projectRows(props: Pick<ResourceProjectsProps, "tasks" | "ready" | "tiles" | "projectDeadlines" | "stuck" | "today"> & { boards?: ResourceProjectsProps["boards"] }): ProjectRow[] {
  const live = props.tasks.filter((task) => task.status !== "Отменено");
  const waiting = waitingLaunchable(props.ready, live);
  const now = new Date(`${props.today}T12:00:00`).getTime();
  const tileOf = (project: string) => props.tiles.items.find((item) => item.project.toLowerCase() === project.toLowerCase());
  // Отгруженный проект показываем, только если по нему ещё есть живая работа (операция с исполнителем или с отметкой).
  const hidden = new Set<string>();
  for (const project of new Set(live.map((task) => task.project))) {
    if (!projectClosed(tileOf(project), props.tiles.statuses)) continue;
    const open = live.filter((task) => task.project === project && !task.handed_to && task.status !== "Выполнено").some((task) =>
      task.operations.some((op) => op.state !== "выполнена" && (op.operator_ids.length > 0 || opProgress(task, op, now).flags.length > 0)));
    if (!open) hidden.add(project);
  }
  const projects = Array.from(new Set([
    ...live.filter((task) => task.status !== "Выполнено" && !hidden.has(task.project)).map((task) => task.project),
    ...waiting.filter((item) => !hidden.has(item.project)).map((item) => item.project),
  ]));
  const rows = projects.map((project): ProjectRow => {
    const tile = tileOf(project);
    const own = live.filter((task) => task.project === project);
    // Доска проекта загружена — счёт по ней (ровно сумма строк КБ); нет — свободные ПФ заданий и число КБ к запуску.
    const board = props.boards?.[project];
    const counted = board ? boardFree(board) : {
      free: own.reduce((sum, task) => sum + freeOperations(task).length, 0),
      seconds: own.reduce((sum, task) => sum + freeOperations(task).reduce((acc, op) => acc + op.norm_seconds, 0), 0),
    };
    const newKb = board ? 0 : waiting.filter((item) => item.project === project).length;
    const plan = props.projectDeadlines[project.toLowerCase()];
    const deadline = plan?.deadline || own.filter((task) => task.status !== "Выполнено").map((task) => task.deadline).filter(Boolean).sort()[0]
      || waiting.filter((item) => item.project === project).map((item) => item.deadline).filter(Boolean).sort()[0] || "";
    const stuck = props.stuck.filter((item) => item.project.toLowerCase() === project.toLowerCase()).map((item) => item.reason);
    const holdStatus = tile && tile.status.toUpperCase() === HOLD ? HOLD : "";
    return {
      project, customer: tile?.customer || waiting.find((item) => item.project === project && item.customer)?.customer || "",
      deadline: deadline ? deadline.slice(0, 10) : "", late: Boolean(deadline) && deadline.slice(0, 10) < props.today,
      free: counted.free, hours: counted.seconds / 3600, newKb, stuck: Array.from(new Set(stuck)), stopped: tile?.blocker || holdStatus,
    };
  });
  return rows.sort((a, b) => (a.deadline || "9999").localeCompare(b.deadline || "9999") || a.project.localeCompare(b.project, "ru"));
}

const hoursText = (value: number) => `${value.toLocaleString("ru-RU", { maximumFractionDigits: 1 })} ч`;
const hasWork = (row: ProjectRow) => row.free > 0 || row.newKb > 0;

/** «не назначено 3 ПФ · 2 ч · КБ к запуску: 1» — ПФ, часы и ещё не раскрытые КБ к запуску. */
function freeText(free: number, hours: number, newKb: number) {
  const parts = [
    ...(free ? [`не назначено ${free} ПФ${hours > 0 ? ` · ${hoursText(hours)}` : ""}`] : []),
    ...(newKb ? [`КБ к запуску: ${newKb}`] : []),
  ];
  return parts.join(" · ");
}

function deadlineClass(row: ProjectRow, today: string) {
  if (!row.deadline) return "ok";
  if (row.late) return "late";
  const days = (new Date(`${row.deadline}T00:00:00`).getTime() - new Date(`${today}T00:00:00`).getTime()) / 86_400_000;
  return days <= 3 ? "soon" : "ok";
}

export function ResourceProjects(props: ResourceProjectsProps) {
  const { boards, open, selected, runs, today, canEdit, busy, autoplanBusy } = props;
  const [onlyFree, setOnlyFree] = useState(false);
  const [query, setQuery] = useState("");
  const all = projectRows(props);
  const matches = (row: ProjectRow) => !query.trim() || row.project.toLowerCase().includes(query.trim().toLowerCase());
  const active = all.filter((row) => !row.stopped && matches(row) && (!onlyFree || hasWork(row)));
  const stopped = all.filter((row) => row.stopped && matches(row));
  const working = all.filter((row) => !row.stopped);
  const totalText = freeText(working.reduce((sum, row) => sum + row.free, 0), 0, working.reduce((sum, row) => sum + row.newKb, 0));

  function kbRows(project: string) {
    const board = boards[project];
    if (board === undefined) return <div className="rb-kbr na"><span>Загрузка…</span></div>;
    if (board === null) return <div className="rb-kbr na">
      <span className="danger-text">Не удалось загрузить КБ проекта.</span>
      {props.onRetry && <span className="rb-kb-acts"><button type="button" className="secondary small" onClick={() => props.onRetry?.(project)}>Повторить</button></span>}
    </div>;
    const items: Array<{ task: BoardTask; future: boolean }> = [
      ...board.tasks.filter((task) => task.status !== "Отменено").map((task) => ({ task, future: false })),
      ...board.future.map((task) => ({ task, future: true })),
    ];
    return <>
      {items.map(({ task, future }) => {
        const run = typedRun(task.quantity, future ? runs[task.techcard_id ?? ""] : undefined);
        const shown = future ? { ...task, quantity: run.value } : task;
        const freeCount = future ? task.operations.length : freeOperations(task).length;
        const current = selected?.project === project && selected.taskId === task.id;
        const label = taskItemLabel(task);
        const finished = !future && task.status === "Выполнено";
        const word = finished ? "выполнено" : task.handed_to ? `отдано в ${task.handed_to}` : freeCount ? `не назначено ${freeCount}` : "назначено";
        // Отданную площадке КБ здесь не назначают: схема показала бы её ПФ свободными, а назначение сервер отклонит.
        const lock = task.handed_to ? `Отдано в ${task.handed_to}: назначает площадка. Назначать здесь — после «Вернуть на распределение»` : "";
        return <div key={task.id} className={`rb-kbr${current ? " cur" : ""}${finished ? " fin" : ""}`} data-kb={task.id}>
          <button type="button" className="rb-kb-main" aria-pressed={current} title={lock || `Показать схему ПФ ${label}`} disabled={Boolean(lock)}
            onClick={() => props.onSelect(project, { task: shown, isFuture: future })}>
            <b>{label}</b><small>× {shown.quantity} шт · {task.operations.length} ПФ{future ? " · новое задание" : ""}</small>
          </button>
          <span className={`rb-kb-r${freeCount && !finished && !task.handed_to ? "" : " ok"}`}>{word}</span>
          {future && <label className="rb-run">тираж
            {canEdit
              ? <input type="number" min={1} max={run.full} step={1} inputMode="numeric" aria-label={`Тираж ${label}`} value={run.text}
                onChange={(event) => props.onRun(task.techcard_id ?? "", event.target.value)} />
              : <span>{shown.quantity}</span>}
            <span className="rb-run-of">из {run.full}</span>
            {!run.valid && <span className="danger-text">от 1 до {run.full}</span>}
          </label>}
          {future && task.warnings?.length ? <small className="rb-kb-warn">{task.warnings.join("; ")}</small> : null}
          {lock && <small className="rb-kb-lock">в {task.handed_to}: назначает площадка</small>}
          <span className="rb-kb-acts">
            {canEdit && task.handed_to && !task.delivered && <button type="button" className="secondary small" disabled={busy}
              onClick={() => props.onHandBack(task)}>Вернуть на распределение</button>}
          </span>
        </div>;
      })}
      {board.skipped.map((item) => <div key={item.techcard_id} className="rb-kbr na" title={item.reason}>
        <span><b>{kbLabel(item.project, item.index)}</b><small>{item.name ? ` ${item.name}` : ""}</small></span>
        <span className="rb-kb-r">нет ЭТК</span>
      </div>)}
      {!items.length && !board.skipped.length && <div className="rb-kbr na"><span>У проекта нет КБ с выданной техкартой.</span></div>}
    </>;
  }

  return <aside className="panel rb-projects" aria-label="Проекты">
    <div className="rb-p-head">
      <h2>Проекты</h2>
      <span className="rb-count">{totalText || "всё распределено"}</span>
    </div>
    <div className="rb-p-tools">
      <input className="rb-search" type="search" placeholder="№ проекта" aria-label="Поиск проекта" value={query} onChange={(event) => setQuery(event.target.value)} />
      <label className="rb-toggle"><input type="checkbox" checked={onlyFree} onChange={(event) => setOnlyFree(event.target.checked)} />Только с нераспределёнными</label>
    </div>
    <div className="rb-p-list">
      {!all.length && <div className="empty">Проектов с выданной техкартой пока нет.</div>}
      {active.map((row) => {
        const opened = open.includes(row.project);
        const problem = runProblem(boards[row.project], runs);
        return <div key={row.project} className="rb-pr-block">
          <div className={`rb-pr${opened ? " open" : ""}`}>
            <button type="button" className="rb-pr-main" aria-expanded={opened} aria-label={`Проект ${row.project}`} onClick={() => props.onToggle(row.project)}>
              <span className="rb-tw" aria-hidden="true">{opened ? "▾" : "▸"}</span>
              <b className="rb-pr-n">{row.project}</b>
              <span className={`rb-dl ${deadlineClass(row, today)}`} title={row.deadline ? `Дедлайн проекта ${row.deadline}` : "Дедлайна нет в производственном плане"}>
                {row.deadline ? `ДЛ ${formatDayMonth(row.deadline)}` : "ДЛ —"}
              </span>
              {row.customer && <span className="rb-cu">{row.customer}</span>}
            </button>
            <div className="rb-meta">
              {hasWork(row)
                ? <span className="rb-muted rb-free">{freeText(row.free, row.hours, row.newKb)}</span>
                : <span className="rb-ok rb-free">всё распределено</span>}
              {canEdit && hasWork(row) && <button type="button" className="secondary small rb-auto" disabled={autoplanBusy || busy || Boolean(problem)}
                title={problem || undefined} aria-label={`Автораспределить проект ${row.project}`} onClick={() => props.onAutoplan({ project: row.project })}>Автораспределить</button>}
              {props.canOpenProject && <button type="button" className="link-button rb-open" onClick={() => props.onOpenProject(row.project)}>Открыть проект</button>}
              {canEdit && problem && <span className="danger-text rb-auto-why">{problem}</span>}
            </div>
            {row.stuck.length > 0 && <div className="rb-stuck" title={row.stuck.join("\n")}>стоит: {row.stuck[0]}{row.stuck.length > 1 ? ` и ещё ${row.stuck.length - 1}` : ""}</div>}
          </div>
          {opened && kbRows(row.project)}
        </div>;
      })}
      {all.length > 0 && !active.length && <div className="empty">Нет проектов{onlyFree ? " с нераспределёнными ПФ" : ""}{query ? ` по «${query}»` : ""}.</div>}
      {stopped.map((row) => <div key={row.project} className="rb-pr stop" title={`${row.project} — ${row.stopped}`}>
        <b className="rb-pr-n">{row.project}</b>
        <StatusChip tone={row.stopped.toUpperCase().startsWith("ОЖИД") || row.stopped === HOLD ? "warning" : "danger"}>{row.stopped}</StatusChip>
      </div>)}
    </div>
  </aside>;
}
