import type {
  ProductionAbsence, ProductionOperation, ProductionOperator, ProductionShare, ProductionShift, ProductionSkill, ProductionTask, KitsetTile,
} from "./api";
import { formatDayMonth } from "./format";
import { operationName } from "./PfTaskBlocks";
import { taskItemLabel, upstreamIds, windowText } from "./productionGraph";
import { parseServerTime } from "./serverTime";

// Чистая модель доски «Ресурсное планирование»: окна долей, свободное время людей, правила назначения и снятия.
// Раньше жила в MasterBoard.tsx; считает ровно то же, что сервер (dispatch.place / overrun_window).

// Список монтажников отбирает сервер (/operators: активный «Сотрудник» с площадкой или из отдела «Монтаж»).
export function installers(operators: ProductionOperator[]) {
  return operators;
}

export function itemId(task: { project: string; item: string }) {
  return task.item.toUpperCase().startsWith(task.project.toUpperCase()) ? task.item : `${task.project}${task.item.toUpperCase()}`;
}

export function hours(seconds: number) {
  return `${(seconds / 3600).toLocaleString("ru-RU", { maximumFractionDigits: 1, minimumFractionDigits: 1 })} ч`;
}

export const formatDay = (value: string | null | undefined) => formatDayMonth(value);

/** Дедлайн проекта из производственного плана: ключ — номер проекта строчными. */
export type ProjectDeadlines = Record<string, { deadline: string | null; days_left: number | null }>;

export function isoDay(date: Date) {
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

// ── Часы цеха (walk 08.12, PB-A). Смена, дни Ганта и наивные времена плана с сервера — московские (+03:00, без перехода
// на летнее). Модель считает в настоящих моментах: окно плана — момент из parseServerTime, день и смена — моменты цеха,
// «сейчас» — Date.now(). Показ — по часам смотрящего (Берлин видит свои 07:00–15:30 той же смены 09:00–17:30 МСК).
const SHOP_OFFSET_MS = 3 * 3_600_000;
const SHOP_ZONE = "+03:00";

/** Момент из времени сервера (наивное — время цеха); пусто или не разобралось — null. */
export function serverMoment(value: string | null | undefined): number | null {
  const date = parseServerTime(value);
  return date ? date.getTime() : null;
}

/** Календарный день цеха, в который попадает момент. */
export function shopDay(moment: number) {
  return new Date(moment + SHOP_OFFSET_MS).toISOString().slice(0, 10);
}

/** Минуты от полуночи цеха для момента. */
export function shopMinutes(moment: number) {
  const date = new Date(moment + SHOP_OFFSET_MS);
  return date.getUTCHours() * 60 + date.getUTCMinutes();
}

// Подписи — по часам смотрящего (timeZone не задан — пояс браузера; задан — для проверки другого пояса).
const viewerFormats = new Map<string, Intl.DateTimeFormat>();
function viewerParts(moment: number, timeZone?: string) {
  let format = viewerFormats.get(timeZone ?? "");
  if (!format) {
    format = new Intl.DateTimeFormat("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone });
    viewerFormats.set(timeZone ?? "", format);
  }
  return Object.fromEntries(format.formatToParts(moment).map((part) => [part.type, part.value])) as Record<string, string>;
}

/** Время момента по часам смотрящего: «14:30». */
export function localClock(moment: number, timeZone?: string) {
  const parts = viewerParts(moment, timeZone);
  return `${parts.hour}:${parts.minute}`;
}

/** Момент по часам смотрящего: «08.12 14:30». */
export function localMoment(moment: number, timeZone?: string) {
  const parts = viewerParts(moment, timeZone);
  return `${parts.day}.${parts.month} ${parts.hour}:${parts.minute}`;
}

/** Окно плана с сервера по часам смотрящего: «08.12 09:00–12:00», «08.12 15:00 – 09.12 11:00». */
export function planWindowText(from: string | null | undefined, to: string | null | undefined, timeZone?: string) {
  return momentsText(serverMoment(from), serverMoment(to), timeZone);
}

/** То же для моментов. */
export function momentsText(start: number | null, finish: number | null, timeZone?: string) {
  const a = start == null ? "" : localMoment(start, timeZone);
  const b = finish == null ? "" : localMoment(finish, timeZone);
  if (!a || !b) return a || b;
  if (a === b) return a;
  return a.slice(0, 5) === b.slice(0, 5) ? `${a}–${b.slice(6)}` : `${a} – ${b}`;
}

export const done = (operation: ProductionOperation) => operation.state === "выполнена";

// Прогресс операции для мастера (владелец, 05.10: «мастер видит, что сдано и что просрочено»). Всё считается из полей,
// которые API уже отдаёт: fact.good, wip.closed (ждут ОТК или исправления), required_quantity, планы и дедлайн задания.
export type OpFlag = "late" | "wait" | "over";
export const FLAG_TEXT: Record<OpFlag, string> = { late: "не начато, план истёк", wait: "ждёт ОТК", over: "позже срока задания" };
export type OpProgress = { required: number; good: number; waiting: number; percent: number; flags: OpFlag[] };

export function opProgress(task: ProductionTask, operation: ProductionOperation, now: number = Date.now()): OpProgress {
  const required = Number(operation.required_quantity ?? task.quantity) || 0;
  const good = Number(operation.fact?.good ?? 0) || 0;
  const waiting = Number(operation.wip?.closed ?? 0) || 0;
  const percent = required > 0 ? Math.min(100, Math.round((good / required) * 100)) : 0;
  const flags: OpFlag[] = [];
  if (!done(operation)) {
    const started = Number(operation.fact?.processed ?? 0) > 0 || (operation.shares ?? []).some((share) => share.started_at);
    if (!started && (serverMoment(operation.planned_start) ?? Infinity) < now) flags.push("late");
    if (waiting > 0) flags.push("wait");
    if (task.deadline && operation.planned_finish && operation.planned_finish.slice(0, 10) > task.deadline.slice(0, 10)) flags.push("over");
  }
  return { required, good, waiting, percent, flags };
}

export function progressTone(progress: OpProgress, finished: boolean) {
  if (progress.flags.includes("late") || progress.flags.includes("over")) return "danger";
  if (progress.flags.includes("wait")) return "warn";
  if (finished) return "ok";
  return progress.good > 0 ? "info" : "neutral";
}

// Доля монтажника в операции (владелец, 30.09: «дробить операцию между людьми»): у раздробленной — свои штуки и своё
// окно. Ответ без долей (старый) — окно всей операции.
export function sharesOf(operation: ProductionOperation, personId: string): ProductionShare[] {
  if (operation.shares) return operation.shares.filter((share) => share.operator_id === personId);
  return operation.operator_ids.includes(personId)
    ? [{ operator_id: personId, quantity: null, planned_start: operation.planned_start, planned_finish: operation.planned_finish, started_at: null, finished_at: null }]
    : [];
}

// Сколько ещё можно записать готовыми на этап: нужно этапу минус сданное (годные + брак).
export function madeLeft(task: ProductionTask, operation: ProductionOperation) {
  const required = Number(operation.required_quantity ?? task.quantity) || 0;
  return Math.max(0, Math.round(required - (Number(operation.fact?.processed ?? 0) || 0)));
}

export const shareDone = (operation: ProductionOperation, share: ProductionShare) => done(operation) || Boolean(share.finished_at);

// Норма доли: подготовка + штучное время на свои штуки; бригада делит норму всей операции поровну.
export function shareSeconds(operation: ProductionOperation, share: ProductionShare) {
  if (share.quantity == null) return operation.norm_seconds / Math.max(1, operation.operator_ids.length);
  return Number(operation.setup_seconds) + Number(operation.seconds_per_unit) * share.quantity;
}

// Нераспределённые штуки: у бригады и «всей операции» — ноль, у раздробленной — задание минус доли.
export function remainderOf(task: ProductionTask, operation: ProductionOperation) {
  const shares = operation.shares ?? [];
  if (!shares.length && !operation.operator_ids.length) return task.quantity;
  if (!shares.some((share) => share.quantity != null)) return 0;
  return Math.max(0, task.quantity - shares.reduce((sum, share) => sum + (share.quantity ?? 0), 0));
}

// Штуки по умолчанию (как на сервере): своя доля (у бригады — поровну), иначе нераспределённое,
// иначе поровну с уже назначенными — новый человек добавляется к операции, а не вытесняет назначенных.
export function defaultPieces(task: ProductionTask, operation: ProductionOperation, personId?: string) {
  const shares = operation.shares ?? [];
  const own = personId ? shares.find((share) => share.operator_id === personId) : undefined;
  if (own) return own.quantity ?? Math.ceil(task.quantity / Math.max(1, shares.length));
  return remainderOf(task, operation) || Math.ceil(task.quantity / (shares.length + 1));
}

// «· 1500 шт» — только у раздробленной операции; одна доля на всё задание — это просто «вся операция».
export function pieceLabel(task: ProductionTask, operation: ProductionOperation, share: ProductionShare) {
  if (share.quantity == null || (share.quantity >= task.quantity && (operation.shares ?? []).length <= 1)) return "";
  return ` · ${share.quantity} шт`;
}

export type InstallerLoad = { operations: number; seconds: number; until: string | null; absent: string };

// Загрузка монтажника: его невыполненные доли в живых заданиях.
export function installerLoad(operatorId: string, tasks: ProductionTask[], absences: ProductionAbsence[], today: string): InstallerLoad {
  let operations = 0;
  let seconds = 0;
  let until: string | null = null;
  for (const task of tasks) {
    if (task.status === "Отменено") continue;
    for (const operation of task.operations) {
      for (const share of sharesOf(operation, operatorId)) {
        if (shareDone(operation, share)) continue;
        operations += 1;
        seconds += shareSeconds(operation, share);
        if (share.planned_finish && (!until || share.planned_finish > until)) until = share.planned_finish;
      }
    }
  }
  const absence = absences.find((item) => item.operator_id === operatorId && item.from_date <= today && today <= item.to_date);
  return { operations, seconds, until, absent: absence ? `${absence.kind} до ${formatDay(absence.to_date)}` : "" };
}

export const HANDOVER_SITE = "ЖУК";
export const DEFAULT_SHIFT: ProductionShift = { weekdays: [0, 1, 2, 3, 4], start: "09:00", finish: "17:30", breaks: [["13:00", "13:30"]], effective_hours: "7" };
export const WEEK_DAYS = 7;
/** Ширина доски, с которой видно две недели (27"); уже — одна. */
export const TWO_WEEKS_FROM = 1500;

export function addDays(day: string, count: number) {
  const date = new Date(`${day}T00:00:00`);
  date.setDate(date.getDate() + count);
  return isoDay(date);
}

export function minutes(value: string) {
  const [h, m] = value.split(":").map(Number);
  return (h || 0) * 60 + (m || 0);
}

export function workingDay(day: string, shift: ProductionShift, holidays: string[]) {
  const weekday = (new Date(`${day}T00:00:00`).getDay() + 6) % 7;
  return shift.weekdays.includes(weekday) && !holidays.includes(day);
}

// Рабочие отрезки смены без перерывов (обеда), в минутах от полуночи.
export function workSpans(shift: ProductionShift): [number, number][] {
  let spans: [number, number][] = [[minutes(shift.start), minutes(shift.finish)]];
  for (const [a, b] of shift.breaks ?? []) {
    const x = minutes(a), y = minutes(b);
    spans = spans.flatMap(([from, to]): [number, number][] => y <= from || x >= to ? [[from, to]] : [
      ...(from < x ? [[from, Math.min(to, x)] as [number, number]] : []),
      ...(y < to ? [[Math.max(from, y), to] as [number, number]] : []),
    ]);
  }
  return spans;
}

// Доля чистой работы: обед вычтен, остальные перерывы (туалет, перекуры) размазаны по смене — как на сервере.
export function workRate(shift: ProductionShift) {
  const available = workSpans(shift).reduce((sum, [from, to]) => sum + to - from, 0) / 60;
  return available > 0 ? Math.min(1, Number(shift.effective_hours || 7) / available) : 1;
}

/** «Сейчас» для загрузки: по нему затянувшаяся доля занимает монтажника после своего плана (loadWindow). */
export type LoadClock = { now: number; holidays: string[]; absences: ProductionAbsence[]; skills?: ProductionSkill[] };
/** Затянувшаяся работа держит монтажника не меньше часа его работы (сервер: dispatch.OVERRUN_FLOOR_SECONDS). */
export const OVERRUN_FLOOR_SECONDS = 3600;

export type LoadWindow = { start: number; finish: number; overrun: boolean };

// Окно, которое доля занимает у монтажника (то же правило, что dispatch.overrun_window на сервере). Взятая и не сданная
// доля, чей план истёк («затянулось», владелец 22.10), идёт от «сейчас» на норму несданных штук (у бригады — всей
// операции), не меньше часа, по смене, праздникам и отсутствиям; пауза не освобождает. Иначе — свой план.
// Без load — только план. План в задании не меняется.
export function loadWindow(task: ProductionTask, operation: ProductionOperation, share: ProductionShare,
  shift: ProductionShift, load?: LoadClock): LoadWindow | null {
  if (!share.planned_start || !share.planned_finish) return null;
  const plannedStart = serverMoment(share.planned_start);
  const plannedFinish = serverMoment(share.planned_finish);
  if (plannedStart == null || plannedFinish == null) return null;
  const planned = { start: plannedStart, finish: plannedFinish, overrun: false };
  if (!load || task.status === "Отменено" || task.handed_to || done(operation)) return planned;
  const group = share.quantity == null
    ? (operation.shares ?? [share]).filter((item) => item.quantity == null && item.planned_start && item.planned_finish)
    : [share];
  if (!group.some((item) => item.started_at && !item.finished_at)) return planned;
  if (Math.max(...group.map((item) => serverMoment(item.planned_finish) ?? 0)) >= load.now) return planned;
  const required = Number(operation.required_quantity ?? task.quantity) || 0;
  const processed = Number(operation.fact?.processed ?? 0) || 0;
  if (processed >= required) return planned;
  // Штуки операции: доля в изделиях × штук на изделие минус сданное ею; бригада — всё, что не сдано по операции.
  const pieces = share.quantity == null ? required - processed
    : share.quantity * (task.quantity > 0 ? required / task.quantity : 1) - (Number(share.output ?? 0) || 0);
  if (!(pieces > 0)) return planned;
  const rate = group.reduce((sum, item) => sum + rateOf(load.skills ?? [], operation.code, item.operator_id), 0) || 1;
  const seconds = Math.max(OVERRUN_FLOOR_SECONDS, Math.ceil((Number(operation.seconds_per_unit) || 0) * pieces / rate));
  const people = new Set(group.map((item) => item.operator_id));
  const dayAfter = (day: string) => dayMoment(addDays(day, 1), 0);
  let start = workFinish(load.now, 0, shift, load.holidays);
  for (let guard = 0; guard < 200; guard += 1) {
    const finish = workFinish(start, seconds, shift, load.holidays);
    const away = load.absences.filter((item) => people.has(item.operator_id)
      && dayMoment(item.from_date, 0) < finish && start < dayAfter(item.to_date));
    if (!away.length) return { start, finish, overrun: true };
    start = workFinish(Math.max(...away.map((item) => dayAfter(item.to_date))), 0, shift, load.holidays);
  }
  return planned;
}

export type Window = { task: ProductionTask; operation: ProductionOperation; share: ProductionShare; start: number; finish: number; overrun: boolean };

// Окна невыполненных долей монтажника (loadWindow; skip — выбранная операция: её можно переставить).
export function windowsOf(operatorId: string, tasks: ProductionTask[], shift: ProductionShift, skip = "", load?: LoadClock): Window[] {
  const result: Window[] = [];
  for (const task of tasks) {
    if (task.status === "Отменено" || task.handed_to) continue;
    for (const operation of task.operations) {
      if (operation.id === skip) continue;
      for (const share of sharesOf(operation, operatorId)) {
        if (shareDone(operation, share)) continue;
        const window = loadWindow(task, operation, share, shift, load);
        if (window) result.push({ task, operation, share, ...window });
      }
    }
  }
  return result;
}

// Часы окна в день: пересечение с рабочими отрезками смены, приведённое к чистому времени (как считает сервер).
export function windowDayHours(start: number, finish: number, day: string, shift: ProductionShift) {
  let total = 0;
  for (const [from, to] of workSpans(shift)) {
    const a = Math.max(dayMoment(day, from), start);
    const b = Math.min(dayMoment(day, to), finish);
    if (b > a) total += (b - a) / 3_600_000;
  }
  return total * workRate(shift);
}

// Часы монтажника в день: окна его невыполненных долей (затянувшаяся — от «сейчас») в рабочих отрезках смены.
export function dayHours(operatorId: string, day: string, tasks: ProductionTask[], shift: ProductionShift, load?: LoadClock) {
  return windowsOf(operatorId, tasks, shift, "", load).reduce((sum, window) => sum + windowDayHours(window.start, window.finish, day, shift), 0);
}

// Затянувшиеся доли монтажника в этот день — подписью ячейки: «затянулось: ПФ-12 · Ветвь … · 708К.4 · КБ1».
export function overrunsOn(operatorId: string, day: string, tasks: ProductionTask[], shift: ProductionShift, load?: LoadClock) {
  return windowsOf(operatorId, tasks, shift, "", load)
    .filter((window) => window.overrun && windowDayHours(window.start, window.finish, day, shift) > 0)
    .map((window) => `${operationName(window.operation)} · ${taskItemLabel(window.task)}`);
}

// Самое раннее начало доли монтажника: не раньше «сейчас» (с округлением вверх до 15 минут — по сетке, а не 09:47)
// и не раньше конца его же этапов этой сборки, чей полуфабрикат доходит до операции по схеме (сервер ставит так же,
// dispatch.place). Ответ без входов операций — цепочка: все меньшие номера.
export function earliestStart(operatorId: string, task: ProductionTask, operation: ProductionOperation, now: Date) {
  const quarter = 15 * 60_000;
  let result = Math.ceil(now.getTime() / quarter) * quarter;
  const upstream = upstreamIds(task, operation);
  for (const item of task.operations) {
    if (upstream ? !upstream.has(item.id) : item.position >= operation.position) continue;
    for (const share of sharesOf(item, operatorId)) {
      if (!shareDone(item, share) && share.planned_finish) result = Math.max(result, serverMoment(share.planned_finish) ?? result);
    }
  }
  return result;
}

/** Момент цеха: день и минуты от полуночи по часам цеха. */
export function dayMoment(day: string, value: number) {
  return Date.parse(`${day}T${clock(value)}:00${SHOP_ZONE}`);
}

// Рабочий момент не раньше time в этот день: из перерыва — на его конец; после смены — null.
export function workingMoment(day: string, time: number, shift: ProductionShift) {
  for (const [from, to] of workSpans(shift)) {
    const a = dayMoment(day, from), b = dayMoment(day, to);
    if (time < b) return Math.max(time, a);
  }
  return null;
}

// «Назначить на день»: после уже запланированной на этот день работы монтажника — ничего из неё не двигается,
// хвост уходит на следующие дни. null — после работы в этот день места нет.
export function appendStart(operatorId: string, day: string, tasks: ProductionTask[], shift: ProductionShift, skip: string, earliest: number, load?: LoadClock) {
  const dayStart = dayMoment(day, minutes(shift.start));
  const dayEnd = dayMoment(day, minutes(shift.finish));
  let time = Math.max(dayStart, earliest);
  for (const window of windowsOf(operatorId, tasks, shift, skip, load)) {
    if (window.start < dayEnd && window.finish > dayStart) time = Math.max(time, window.finish);
  }
  time = Math.ceil(time / 60_000) * 60_000;  // план — в минутах, как на сервере
  return time < dayEnd ? workingMoment(day, time, shift) : null;
}

// Конец работы с момента start: норма растягивается на мелкие перерывы, обед и нерабочие дни пропускаются
// (как add_work_seconds на сервере) — чтобы мастер видел, куда уйдёт хвост.
export function workFinish(start: number, seconds: number, shift: ProductionShift, holidays: string[]) {
  const rate = workRate(shift);
  let rest = rate < 1 ? Math.ceil(seconds / rate / 60) * 60_000 : seconds * 1000;
  let day = shopDay(start);
  let time = start;
  for (let guard = 0; guard < 400; guard += 1) {
    if (workingDay(day, shift, holidays)) {
      for (const [from, to] of workSpans(shift)) {
        const a = Math.max(time, dayMoment(day, from)), b = dayMoment(day, to);
        if (b <= a) continue;
        if (rest <= b - a) return a + rest;
        rest -= b - a;
      }
    }
    day = addDays(day, 1);
    time = dayMoment(day, 0);
  }
  return time;
}

// «Назначить только …»: ближайший с дня from рабочий день монтажника (не отпуск), где после его работы есть место, и
// момент начала — как «Назначить на день» (appendStart). null — за 60 дней места нет.
export function firstFreeStart(operatorId: string, from: string, task: ProductionTask, operation: ProductionOperation,
  tasks: ProductionTask[], shift: ProductionShift, holidays: string[], absences: ProductionAbsence[], now: Date = new Date(),
  skills: ProductionSkill[] = []) {
  const earliest = earliestStart(operatorId, task, operation, now);
  const load: LoadClock = { now: now.getTime(), holidays, absences, skills };
  for (let index = 0; index < 60; index += 1) {
    const day = addDays(from, index);
    if (!workingDay(day, shift, holidays)) continue;
    if (absences.some((item) => item.operator_id === operatorId && item.from_date <= day && day <= item.to_date)) continue;
    const start = appendStart(operatorId, day, tasks, shift, operation.id, earliest, load);
    if (start != null) return { day, start };
  }
  return null;
}

// Почему весь этап одному не отдать: штуки начатых и законченных долей сервер не забирает (dispatch.split_shares).
export function onlyBlocker(operation: ProductionOperation, operatorId: string, operators: ProductionOperator[]) {
  const nameOf = (id: string) => operators.find((item) => item.id === id)?.name ?? "Монтажник";
  const own = (operation.shares ?? []).find((share) => share.operator_id === operatorId);
  if (own && (own.started_at || own.finished_at)) return `${nameOf(operatorId)} уже взял(а) этап — время идёт по факту`;
  const locked = (operation.shares ?? []).find((share) => share.operator_id !== operatorId && (share.started_at || share.finished_at));
  return locked ? `${nameOf(locked.operator_id)} уже ${locked.finished_at ? "сделал(а) свою часть" : "взял(а) этап"} — его штуки не забрать` : "";
}

// Снимают последнего исполнителя задания, по которому работы не было (никто не брал, ничего не сдано): сервер отменит
// задание, его тираж снова станет новым заданием КБ (владелец 22.10: «если поставили и убрали, то оно уже не запущено»).
export function cancelsTask(task: ProductionTask, operation: ProductionOperation, operatorId: string) {
  const others = task.operations.some((op) => op.operator_ids.some((id) => op.id !== operation.id || id !== operatorId));
  const worked = task.operations.some((op) => (op.state && op.state !== "не начата") || Number(op.fact?.processed ?? 0) > 0
    || (op.shares ?? []).some((share) => share.started_at || share.finished_at));
  return !others && !worked && !task.handed_to && task.status === "Запущено";
}

// Что изменится, если снять монтажника с этапа (окно подтверждения у «×»): то же, что делает сервер (_remove_share).
export function removalChanges(operation: ProductionOperation, operatorId: string, operators: ProductionOperator[], task?: ProductionTask): string[] {
  const nameOf = (id: string) => operators.find((item) => item.id === id)?.name ?? "Монтажник";
  const own = sharesOf(operation, operatorId)[0];
  const rest = operation.operator_ids.filter((id) => id !== operatorId);
  const lines: string[] = [];
  if (own?.planned_start) lines.push(`План ${nameOf(operatorId)} ${windowText(own.planned_start, own.planned_finish)} освободится.`);
  if (!rest.length) lines.push("Этап останется без исполнителя — его нужно будет назначить заново.");
  else if (own?.quantity != null) lines.push(`${own.quantity} шт станут нераспределёнными — отдайте их другому монтажнику (${rest.map(nameOf).join(", ")} остаются со своими штуками).`);
  else lines.push(`Этап сделают ${rest.map(nameOf).join(", ")}: окно пересчитается на меньший состав, их работа после этапа сдвинется.`);
  if (own?.started_at) lines.push(`${nameOf(operatorId)} уже брал(а) этап в работу ${formatDay(own.started_at.slice(0, 10))}.`);
  if (task && cancelsTask(task, operation, operatorId)) {
    lines.push(`Других исполнителей у задания нет и работы по нему не было — задание ${task.number} отменится, ${task.quantity} шт снова станут новым заданием КБ.`);
  }
  return lines;
}

// Коэффициент монтажника по операции (prodSkillOf_): нет строк по коду — 1; есть — допущенный со своим коэффициентом.
export function rateOf(skills: ProductionSkill[], code: string, operatorId: string) {
  const skill = code ? skills.find((item) => item.operator_id === operatorId && item.operation_code === code) : undefined;
  return skill?.allowed && Number(skill.coefficient) > 0 ? Number(skill.coefficient) : 1;
}

export function clock(value: number) {
  return `${String(Math.floor(value / 60)).padStart(2, "0")}:${String(value % 60).padStart(2, "0")}`;
}

export interface DaySlot { start: string; finish: string; rest: boolean; busy: string[]; own: boolean; pause?: string }

// Раскладка дня монтажника по часам смены: что занято (операция · сборка) и где перерыв.
export function daySlots(operatorId: string, day: string, tasks: ProductionTask[], shift: ProductionShift, skip = "", load?: LoadClock): DaySlot[] {
  const slots: DaySlot[] = [];
  const end = minutes(shift.finish);
  const windows = windowsOf(operatorId, tasks, shift, skip, load);
  // Выбранная операция у этого монтажника не занятость (её можно передвинуть), но видна в своих часах.
  const mine = skip ? windowsOf(operatorId, tasks, shift, "", load).filter((window) => window.operation.id === skip) : [];
  for (let from = minutes(shift.start); from < end; from += 60) {
    const to = Math.min(end, from + 60);
    const a = dayMoment(day, from);
    const b = dayMoment(day, to);
    const busy = windows.filter((window) => window.start < b && a < window.finish)
      .map((window) => `${window.overrun ? "затянулось: " : ""}${operationName(window.operation)} · ${taskItemLabel(window.task)}${pieceLabel(window.task, window.operation, window.share)}`);
    const rest = (shift.breaks ?? []).some(([x, y]) => minutes(x) <= from && to <= minutes(y));
    // Перерыв внутри часа (обед 13:00–13:30) — подписью в ячейке: работы в этом часу меньше.
    const inside = (shift.breaks ?? []).find(([x, y]) => minutes(x) < to && from < minutes(y));
    const own = mine.some((window) => window.start < b && a < window.finish);
    slots.push({ start: clock(from), finish: clock(to), rest, busy, own, pause: !rest && inside ? (minutes(inside[0]) <= from ? `обед до ${inside[1]}` : `обед с ${inside[0]}`) : undefined });
  }
  return slots;
}

// Тираж нового задания (владелец 22.10: «Запустить задание» убран — задание создаёт первое действие из окна проекта):
// мастер может запустить меньше тиража КБ. Нормы и штуки будущего задания пересчитываются пропорционально — сервер
// построит задание на этот тираж тем же расчётом.
export function withRun<T extends ProductionTask>(task: T, run: number): T {
  if (!task.pending || run === task.quantity || task.quantity <= 0) return task;
  const ratio = run / task.quantity;
  return {
    ...task, quantity: run,
    operations: task.operations.map((op) => {
      const setup = Number(op.setup_seconds) || 0;
      return {
        ...op,
        required_quantity: op.required_quantity == null ? op.required_quantity : String(Math.round(Number(op.required_quantity) * ratio)),
        norm_seconds: Math.round(setup + Math.max(0, op.norm_seconds - setup) * ratio),
      };
    }),
  } as T;
}

export function oneDecimal(value: number) {
  return value.toLocaleString("ru-RU", { maximumFractionDigits: 1 });
}
/** Проект закрыт: этап проекта или все его КБ — «Отгружено» и дальше («Отменён» стоит после «Отгружено»). */
export function projectClosed(tile: KitsetTile | undefined, statuses: string[]): boolean {
  const shipped = statuses.indexOf("Отгружено");
  if (!tile || shipped < 0) return false;
  const closed = (status: string) => statuses.indexOf(status) >= shipped;
  return closed(tile.status) || (tile.kb_stages.length > 0 && tile.kb_stages.every((kb) => closed(kb.status)));
}

// ── Ось времени Ганта: календарные дни подряд, внутри дня — только часы смены (ночь схлопнута в границу дня).
export type GanttScale = "day" | "week" | "two";
export const SCALE_DAYS: Record<GanttScale, number> = { day: 1, week: 7, two: 14 };
export const SCALE_LABEL: Record<GanttScale, string> = { day: "День", week: "Неделя", two: "2 недели" };

export function mondayOf(day: string) {
  const weekday = (new Date(`${day}T00:00:00`).getDay() + 6) % 7;
  return addDays(day, -weekday);
}

/** Дни окна Ганта: неделя и две недели начинаются с понедельника, день — с выбранного числа. */
export function rangeDays(scale: GanttScale, anchor: string): string[] {
  const first = scale === "day" ? anchor : mondayOf(anchor);
  return Array.from({ length: SCALE_DAYS[scale] }, (_, index) => addDays(first, index));
}

/** Шаг кнопок ‹ ›: день, неделя, две недели. */
export const scaleStep = (scale: GanttScale) => SCALE_DAYS[scale];

function dayBounds(day: string, shift: ProductionShift) {
  return { from: dayMoment(day, minutes(shift.start)), to: dayMoment(day, minutes(shift.finish)) };
}

/** Доля ширины Ганта (0..1) для момента: внутри дня — по часам смены, до окна — 0, после — 1. */
export function timeToFraction(moment: number, days: string[], shift: ProductionShift): number {
  if (!days.length) return 0;
  const day = shopDay(moment);
  const index = days.indexOf(day);
  if (index < 0) return moment < dayMoment(days[0], 0) ? 0 : 1;
  const { from, to } = dayBounds(day, shift);
  const inside = to > from ? Math.min(1, Math.max(0, (moment - from) / (to - from))) : 0;
  return (index + inside) / days.length;
}

/** Пересекает ли отрезок окно Ганта. */
export function inRange(start: number, finish: number, days: string[]) {
  if (!days.length) return false;
  return finish > dayMoment(days[0], 0) && start < dayMoment(addDays(days[days.length - 1], 1), 0);
}

/** Момент для доли ширины (клик или бросок на строку человека): рабочий момент смены, округлённый до 15 минут. */
export function fractionToMoment(fraction: number, days: string[], shift: ProductionShift): number {
  const scaled = Math.min(0.9999, Math.max(0, fraction)) * days.length;
  const index = Math.min(days.length - 1, Math.floor(scaled));
  const { from, to } = dayBounds(days[index], shift);
  const raw = from + (scaled - index) * (to - from);
  const quarter = 15 * 60_000;
  return Math.round(raw / quarter) * quarter;
}

/** Момент как время для строки запроса сервера — по часам цеха, без пояса (так сервер читает наивное): 2026-12-07T14:30. */
export function requestedAt(moment: number) {
  return `${shopDay(moment)}T${clock(shopMinutes(moment))}`;
}

/** Период словами: «Неделя 07.12–13.12», «День 07.12 пн». */
export function periodLabel(scale: GanttScale, days: string[]) {
  if (!days.length) return "";
  if (scale === "day") return `День ${formatDay(days[0])} ${new Date(`${days[0]}T00:00:00`).toLocaleDateString("ru-RU", { weekday: "short" })}`;
  return `${SCALE_LABEL[scale]} ${formatDay(days[0])}–${formatDay(days[days.length - 1])}`;
}

// ── Проекты доски: что к запуску, сколько не назначено, тираж нового задания.
/** Номер КБ задания как у «Задания» (проект уже в номере — не повторяется). */

/** КБ к запуску: остаток тиража больше нуля (тираж − запущенное не отменёнными заданиями), без тиража — пока заданий нет. */
export function waitingLaunchable<T extends { project: string; index: string; launched: number; run: string }>(ready: T[], live: ProductionTask[]): T[] {
  const launchedQty = new Map<string, number>();
  for (const task of live) {
    const key = `${task.project.toLowerCase()}|${itemId(task).toUpperCase()}`;
    launchedQty.set(key, (launchedQty.get(key) ?? 0) + task.quantity);
  }
  return ready.filter((item) => {
    const launched = Math.max(item.launched, launchedQty.get(`${item.project.toLowerCase()}|${itemId({ project: item.project, item: item.index }).toUpperCase()}`) ?? 0);
    const run = Number(item.run);
    return Number.isInteger(run) && run > 0 ? launched < run : !launched;
  });
}

/** Тираж нового задания, как ввёл мастер: от 1 до остатка тиража КБ, иначе весь остаток. */
export function typedRun(full: number, text: string | undefined) {
  const typed = Number(text);
  const ok = Number.isInteger(typed) && typed >= 1 && typed <= full;
  return { full, text: text ?? String(full), valid: text === undefined || ok, value: ok ? typed : full };
}

/** Не назначенные ПФ задания (операции без исполнителя, не сделанные). */
export function freeOperations(task: ProductionTask) {
  if (task.handed_to || task.status === "Отменено" || task.status === "Выполнено") return [];
  return task.operations.filter((op) => !done(op) && !op.operator_ids.length);
}

// ── Гант по людям (walk 08.12, PB-A): подстроки для пересекающихся полос, отсутствие под работой, часы смены, «Отдать в ЖУК».

/** Пересекающиеся по времени полосы одного человека — по подстрокам (жадно, по началу): каждая видна и нажимается.
 *  items — отрезки в долях ширины, уже с минимальной шириной полосы. */
export function subLanes(items: Array<{ start: number; finish: number }>): { lane: number[]; count: number } {
  const order = items.map((_, index) => index).sort((a, b) => items[a].start - items[b].start || items[a].finish - items[b].finish);
  const ends: number[] = [];
  const lane = items.map(() => 0);
  for (const index of order) {
    let free = ends.findIndex((end) => end <= items[index].start + 1e-9);
    if (free < 0) { free = ends.length; ends.push(0); }
    ends[free] = items[index].finish;
    lane[index] = free;
  }
  return { lane, count: Math.max(1, ends.length) };
}

export type PackedItem = { members: number[]; start: number; finish: number; lane: number };

/** Раскладка строки: группы наложенных полос, которым хватает maxLanes подстрок, идут подстроками; в группе плотнее
 *  сливаемые полосы (сделанное) — одной полосой «N работ» (members — её полосы) шириной не меньше clusterWidth, остальные
 *  (keep: план, в работе, затянулось, предложения) — каждая своей подстрокой. */
export function packLanes(spans: Array<{ start: number; finish: number }>, maxLanes: number, clusterWidth: number,
  keep: (index: number) => boolean = () => false): { items: PackedItem[]; count: number } {
  const order = spans.map((_, index) => index).sort((a, b) => spans[a].start - spans[b].start || spans[a].finish - spans[b].finish);
  const groups: number[][] = [];
  let end = -Infinity;
  for (const index of order) {
    if (groups.length && spans[index].start < end - 1e-9) {
      groups[groups.length - 1].push(index);
      end = Math.max(end, spans[index].finish);
    } else {
      groups.push([index]);
      end = spans[index].finish;
    }
  }
  const units: Array<{ members: number[]; start: number; finish: number }> = [];
  for (const group of groups) {
    const merged = group.filter((index) => !keep(index));
    if (subLanes(group.map((index) => spans[index])).count <= maxLanes || merged.length < 2) {
      for (const index of group) units.push({ members: [index], ...spans[index] });
      continue;
    }
    for (const index of group) if (keep(index)) units.push({ members: [index], ...spans[index] });
    const from = Math.min(...merged.map((index) => spans[index].start));
    const width = Math.min(1, Math.max(Math.max(...merged.map((index) => spans[index].finish)) - from, clusterWidth));
    const start = Math.max(0, Math.min(from, 1 - width));
    units.push({ members: [...merged].sort((a, b) => spans[a].start - spans[b].start || a - b), start, finish: start + width });
  }
  const layout = subLanes(units);
  return { items: units.map((unit, index) => ({ ...unit, lane: layout.lane[index] })), count: layout.count };
}

/** Отсутствие человека, на дни которого попадает окно работы (нулевое окно — его момент). */
export function absenceOver(personId: string, start: number, finish: number, absences: ProductionAbsence[]): ProductionAbsence | undefined {
  return absences.find((item) => item.operator_id === personId
    && dayMoment(item.from_date, 0) < Math.max(finish, start + 1) && start < dayMoment(addDays(item.to_date, 1), 0));
}

/** Целые часы смены цеха в день — отметки шкалы «День», подписанные по часам смотрящего. */
export function shiftHours(day: string, shift: ProductionShift, timeZone?: string): Array<{ moment: number; label: string }> {
  const from = Math.ceil(minutes(shift.start) / 60);
  const to = Math.floor(minutes(shift.finish) / 60);
  const result: Array<{ moment: number; label: string }> = [];
  for (let hour = from; hour <= to; hour += 1) {
    const moment = dayMoment(day, hour * 60);
    result.push({ moment, label: localClock(moment, timeZone) });
  }
  return result;
}

export type HandOverLoss = {
  /** Назначений (долей) снимется и у кого. */
  shares: number;
  people: string[];
  /** Период плана по часам, который сотрётся. */
  from: number | null;
  to: number | null;
  /** Взято в работу и не сдано: «Волков — этап 3 «Опрессовка»». */
  taken: string[];
  /** Сданное по этапам остаётся в задании: «этап 1 — 100 из 100». */
  made: string[];
};

/** Что снимет «Отдать в ЖУК» (сервер: ProductionTask.hand_over — доли и план по часам всех этапов; сданное остаётся). */
export function handOverLoss(task: ProductionTask, operators: ProductionOperator[]): HandOverLoss {
  const nameOf = (id: string) => operators.find((item) => item.id === id)?.name ?? "Монтажник";
  const people = new Set<string>();
  const taken: string[] = [];
  const made: string[] = [];
  let shares = 0;
  let from: number | null = null;
  let to: number | null = null;
  for (const operation of task.operations) {
    const list = operation.shares ?? operation.operator_ids.flatMap((id) => sharesOf(operation, id));
    for (const share of list) {
      shares += 1;
      people.add(nameOf(share.operator_id));
      const start = serverMoment(share.planned_start);
      const finish = serverMoment(share.planned_finish);
      if (start != null) from = from == null ? start : Math.min(from, start);
      if (finish != null) to = to == null ? finish : Math.max(to, finish);
      if (share.started_at && !share.finished_at && !done(operation)) taken.push(`${nameOf(share.operator_id)} — этап ${operation.position} «${operationName(operation)}»`);
    }
    const good = Number(operation.fact?.good ?? 0) || 0;
    if (good > 0) made.push(`этап ${operation.position} — ${good} из ${Number(operation.required_quantity ?? task.quantity) || task.quantity}`);
  }
  return { shares, people: Array.from(people), from, to, taken, made };
}
