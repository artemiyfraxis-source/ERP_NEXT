// Ход производства по блокам схемы ПФ (TC-E T3a, макет 04): «сделано / в работе / ждёт / не назначен», «18 из 40»,
// кто и с какого дня. Считается по операциям заданий карточки (`stage_key` операции = ключ блока схемы), нового API нет.
//
// Правило для нескольких заданий одной карточки:
//  • окно открыто из задания (`taskId`) — считается только это задание (даже выполненное: о нём и спросили);
//  • иначе (лист ТК — это документ, а не состояние прошлой работы) — только действующие задания карточки
//    (`activeTasks`: статус «Запущено»); нет действующих — хода нет совсем. По блоку берутся его операции, которые
//    ещё не выполнены, и штуки суммируются; все операции блока выполнены — блок «сделано» (штуки — сумма по ним).
//  Отменённое задание не учитывается никогда.
//
// Статусы задания в API (`production/domain.py` `ProductionStatus`): «Запущено» — действующее; «Отменено» и
// «Выполнено» — нет. Других значений сервер не отдаёт; незнакомый статус на листе ТК тоже не считается действующим.
import type { ProductionOperation, ProductionTask } from "./api";
import { formatDayMonth } from "./format";
import type { PfBlockProgress } from "./PfScheme";

export interface PfProgressOptions {
  /** Задание, из которого открыто окно: считается только оно. */
  taskId?: string;
  /** Имена исполнителей по id; нет имени — человек в подписи не называется. */
  names?: Readonly<Record<string, string>>;
}

const toNumber = (value: unknown): number => {
  if (value === null || value === undefined) return 0;
  const parsed = Number(String(value ?? "").replace(",", "."));
  return Number.isFinite(parsed) ? parsed : 0;
};

/** «Смирнова Елена Петровна» → «Смирнова Е.»; одно слово — как есть. */
export function shortName(name: string): string {
  const [last, first] = name.trim().split(/\s+/);
  return first ? `${last} ${first[0].toUpperCase()}.` : last ?? "";
}

function required(task: ProductionTask, operation: ProductionOperation): number {
  const value = toNumber(operation.required_quantity);
  return value > 0 ? value : toNumber(task.quantity);
}

function processed(operation: ProductionOperation): number {
  const fact = operation.fact;
  if (!fact) return 0;
  const done = toNumber(fact.processed);
  return done > 0 ? done : toNumber(fact.good) + toNumber(fact.defect);
}

const isComplete = (operation: ProductionOperation) => operation.state === "выполнена";

function assignedIds(operation: ProductionOperation): string[] {
  const ids = [...(operation.shares ?? []).map((share) => share?.operator_id), ...(operation.operator_ids ?? [])];
  return ids.filter((id, at): id is string => Boolean(id) && ids.indexOf(id) === at);
}

/** Подпись «кто · с какого дня»: «Смирнова Е. · с 11.12», несколько человек — «Смирнова Е. +2». */
function whoOf(entries: ProductionOperation[], state: PfBlockProgress["state"], names: Readonly<Record<string, string>>): string {
  if (state === "none") return "";
  const people: string[] = [];
  let since = "";
  for (const operation of entries) {
    const shares = (operation.shares ?? []).filter(Boolean);
    // В работе — кто взял и ещё не закончил; иначе — все назначенные.
    const active = state === "work" ? shares.filter((share) => share.started_at && !share.finished_at) : [];
    const ids = active.length ? active.map((share) => share.operator_id) : assignedIds(operation);
    ids.forEach((id) => { if (!people.includes(id)) people.push(id); });
    const days = (active.length ? active.map((share) => share.started_at) : shares.map((share) => share.planned_start ?? share.finished_at))
      .concat(state === "wait" || state === "done" ? [operation.planned_start] : []).filter((value): value is string => typeof value === "string" && value !== "");
    days.forEach((day) => { if (!since || day < since) since = day; });
  }
  const named = people.map((id) => names[id]).filter(Boolean).map(shortName);
  const text = named.length > 1 ? `${named[0]} +${named.length - 1}` : named[0] ?? "";
  const from = state === "done" ? "" : since ? `с ${formatDayMonth(since)}` : "";
  return [text, from].filter(Boolean).join(" · ");
}

/** Действующие задания карточки для листа ТК: только «Запущено», без будущих заданий доски (`pending`). */
export function activeTasks(tasks: readonly ProductionTask[]): ProductionTask[] {
  return tasks.filter((task) => task && task.status === "Запущено" && !task.pending);
}

/** Состояние каждого блока, у которого есть операция в заданиях карточки; блока без задания в ответе нет. */
export function pfProgress(tasks: readonly ProductionTask[], options: PfProgressOptions = {}): Record<string, PfBlockProgress> {
  const names = options.names ?? {};
  const byBlock = new Map<string, Array<{ task: ProductionTask; operation: ProductionOperation }>>();
  tasks.forEach((task) => {
    if (!task || task.status === "Отменено" || task.pending) return;
    if (options.taskId && task.id !== options.taskId) return;
    (task.operations ?? []).forEach((operation) => {
      if (!operation?.stage_key) return;
      byBlock.set(operation.stage_key, [...(byBlock.get(operation.stage_key) ?? []), { task, operation }]);
    });
  });
  const result: Record<string, PfBlockProgress> = {};
  byBlock.forEach((items, key) => {
    const open = items.filter((item) => !isComplete(item.operation));
    const used = open.length ? open : items;
    const total = used.reduce((sum, item) => sum + required(item.task, item.operation), 0);
    const sumDone = used.reduce((sum, item) => sum + (isComplete(item.operation) ? required(item.task, item.operation) : processed(item.operation)), 0);
    const operations = used.map((item) => item.operation);
    let state: PfBlockProgress["state"];
    if (!open.length) state = "done";
    else if (operations.some((operation) => operation.state === "в работе" || processed(operation) > 0)) state = "work";
    else if (operations.some((operation) => assignedIds(operation).length > 0)) state = "wait";
    else state = "none";
    const who = whoOf(operations, state, names);
    result[key] = { state, done: Math.min(sumDone, total), total, ...(who ? { who } : {}) };
  });
  return result;
}

/** «сделано 2 из 6 ПФ · в работе 1 · ждёт 3» — над схемой; пусто, пока ход известен не по всем блокам.
 *  С `tasks` (действующие задания) строка называет их: «Задание ПЗ-0101: …», «Задания ПЗ-0101, ПЗ-0104 (всего 80 шт): …». */
export function pfProgressSummary(progress: Readonly<Record<string, PfBlockProgress>>, blocks: number, tasks: readonly ProductionTask[] = []): string {
  const states = Object.values(progress);
  if (!blocks || states.length < blocks) return "";
  const count = (...wanted: Array<PfBlockProgress["state"]>) => states.filter((item) => wanted.includes(item.state)).length;
  const parts = [`сделано ${count("done")} из ${blocks} ПФ`];
  if (count("work")) parts.push(`в работе ${count("work")}`);
  if (count("wait", "none")) parts.push(`ждёт ${count("wait", "none")}`);
  const text = parts.join(" · ");
  if (!tasks.length) return text;
  const numbers = tasks.map((task) => task.number).join(", ");
  if (tasks.length === 1) return `Задание ${numbers}: ${text}`;
  const total = tasks.reduce((sum, task) => sum + toNumber(task.quantity), 0);
  return `Задания ${numbers} (всего ${total} шт): ${text}`;
}
