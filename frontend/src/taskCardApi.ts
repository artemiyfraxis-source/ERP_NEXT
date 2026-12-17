import { api, type ProductionAssignPlan, type ProductionMachineBinding, type ProductionOperation, type ProductionScheduleVariant, type ProductionTask } from "./api";
import { formatMoment } from "./format";
import { formatServerMoment } from "./serverTime";

/* Карточка задания: поля ответа сервера (PB-PAST, обход 17.12), которых ещё нет в общих типах `api.ts`. */

/** Чем плох явный старт этапа: «past» — раньше «сейчас», «overlap» — занятое время человека, «before_previous» — раньше
 *  готовности входа. */
export interface StartNotice {
  kind: "past" | "overlap" | "before_previous" | "warning";
  /** Строка сервера в часовом поясе цеха — для старых клиентов; экран строит свою из полей ниже (`noticeLine`). */
  text: string;
  /** ISO-моменты (время цеха): старт этапа или чужая работа, «сейчас», конец чужой работы, готовность входа. */
  start?: string; now?: string; until?: string; ready?: string;
  who?: string; label?: string; stage?: number; stage_name?: string;
}

export type CheckedPlan = ProductionAssignPlan & { notices?: StartNotice[]; saved?: boolean };

/** Назначение этапа. `confirm`: false — при предупреждениях о старте ничего не писать, а вернуть их (`plan.saved === false`);
 *  true — мастер подтвердил, сохранить; не задан — просмотр (`dry`). */
export function assignChecked(
  taskId: string, operationId: string, version: number, operatorIds: string[], requestedStart: string | null,
  options: { dry?: boolean; confirm?: boolean; machineBindings?: ProductionMachineBinding[] } = {},
) {
  return api<{ task: ProductionTask; warnings: string[]; plan: CheckedPlan; dry: boolean }>(`/api/production/tasks/${taskId}/operations/${operationId}/assign`, {
    method: "POST",
    body: JSON.stringify({
      version, operator_ids: operatorIds, requested_start: requestedStart, dry: options.dry ?? false,
      ...(options.confirm !== undefined ? { confirm: options.confirm } : {}),
      ...(options.machineBindings !== undefined ? { machine_bindings: options.machineBindings } : {}),
    }),
  });
}

/** Вариант авторасчёта: `outdated` — несданный этап должен был кончиться раньше «сейчас», `stale_since` — когда. */
export type DatedVariant = ProductionScheduleVariant & { outdated?: boolean; stale_since?: string | null };

const KIND_NAMES: Record<StartNotice["kind"], string> = { past: "Старт в прошлом", overlap: "Люди заняты", before_previous: "Вход не готов", warning: "Предупреждение" };
export const noticeKind = (kind: string) => KIND_NAMES[kind as StartNotice["kind"]] ?? "Предупреждение";

/** Строка предупреждения с временем в часовом поясе смотрящего — в том же, что поле «Плановый старт». Нет нужных полей
 *  (старый ответ) — строка сервера как есть. */
export function noticeLine(item: StartNotice, timeZone?: string): string {
  const m = (value: string) => formatServerMoment(value, timeZone);
  if (item.kind === "past" && item.start && item.now) return `Старт ${m(item.start)} — в прошлом (сейчас ${m(item.now)})`;
  if (item.kind === "overlap" && item.who && item.label && item.start && item.until) return `${item.who} занят(а): ${item.label}, ${m(item.start)}–${m(item.until)}`;
  if (item.kind === "before_previous" && item.stage && item.ready) return `Старт раньше окончания этапа ${item.stage}${item.stage_name ? ` «${item.stage_name}»` : ""} (${m(item.ready)})`;
  return item.text;
}

/** Всё, о чём сервер предупредил при `confirm=false`: разобранные предупреждения о старте и остальные строки плана. */
export function startProblems(plan: CheckedPlan): StartNotice[] {
  const notices = plan.notices ?? [];
  const known = new Set(notices.map((item) => item.text));
  return [...notices, ...plan.warnings.filter((text) => !known.has(text)).map((text) => ({ kind: "warning" as const, text }))];
}

/** Время последней сдачи этапа (null — сдач не было). */
export function lastHandedAt(operation: ProductionOperation): string | null {
  return (operation as ProductionOperation & { last_handed_at?: string | null }).last_handed_at ?? null;
}

const DONE_LINE = /^(Записано |Отбиты готовыми|Снята открытая работа)/;
const MOVED_LINE = /^(Сдвинуто|…и ещё сдвинуто)/;

/** Ответ сервера по строкам: сделано (записано), сдвинуто («Сдвинуто: …»), предупреждения. Каждое — своей строкой. */
export interface PageNotice { done: string[]; moved: string[]; warnings: string[] }

export function splitNotice(lines: readonly string[]): PageNotice {
  const result: PageNotice = { done: [], moved: [], warnings: [] };
  for (const raw of lines) {
    const line = String(raw).trim();
    if (!line) continue;
    if (MOVED_LINE.test(line)) result.moved.push(line.replace(/^Сдвинуто:\s*/, ""));
    else if (DONE_LINE.test(line)) result.done.push(line);
    else result.warnings.push(line);
  }
  return result;
}

export const noticeEmpty = (notice: PageNotice) => !notice.done.length && !notice.moved.length && !notice.warnings.length;
export const NO_NOTICE: PageNotice = { done: [], moved: [], warnings: [] };

/** «План устарел …» из предупреждений плана задания: строка и «расчёт от» без неё. */
export function staleWarning(warnings: readonly string[]): { stale: string | null; rest: string[] } {
  const stale = warnings.find((line) => line.startsWith("План устарел")) ?? null;
  return { stale, rest: warnings.filter((line) => line !== stale) };
}

/** Что затронет отмена задания: идущая работа, штуки в коробках, люди, сданное. */
export function cancelConsequences(task: ProductionTask, nameOf: (id: string) => string): string[] {
  const lines: string[] = [];
  const running = task.operations.filter((item) => item.state === "в работе");
  if (running.length) lines.push(`Работа идёт: ${running.map((item) => `этап ${item.position} «${item.stage}»`).join(", ")} — её придётся остановить.`);
  const boxed = task.operations.map((item) => ({ item, ok: Number(item.wip?.ok ?? 0), closed: Number(item.wip?.closed ?? 0) })).filter((row) => row.ok || row.closed);
  if (boxed.length) lines.push(`Штуки в коробках: ${boxed.map(({ item, ok, closed }) => `этап ${item.position} — ${ok}${closed ? ` + ${closed} ждут ОТК` : ""}`).join("; ")}.`);
  const people = [...new Set(task.operations.flatMap((item) => item.operator_ids))].map(nameOf);
  if (people.length) lines.push(`Назначены люди: ${people.join(", ")} — их окна освободятся.`);
  else lines.push("Людей на операции не назначено.");
  const final = task.operations.find((item) => item.final) ?? task.operations[task.operations.length - 1];
  const good = Number(final?.fact?.good ?? 0);
  if (good) lines.push(`Сдано по заданию: ${good} из ${task.quantity} шт — сданное остаётся.`);
  lines.push("Операции и назначения останутся в истории; задание можно вернуть в работу.");
  return lines;
}

/** Строка «когда сдано» для «Выполнено»: последняя сдача этапа, иначе пусто. */
export const handedMoment = (operation: ProductionOperation) => formatMoment(lastHandedAt(operation));

/** Открытое задание в адресе: `&task=<id>` пишется с новой записью истории (Назад закрывает карточку), пусто — убирает. */
export function writeTaskParam(taskId: string) {
  const url = new URL(window.location.href);
  if (taskId) url.searchParams.set("task", taskId); else url.searchParams.delete("task");
  if (url.search === window.location.search) return;
  window.history.pushState(window.history.state, "", url);
}
