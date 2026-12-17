/** Схема ПФ из данных доски: блоки (операции-ПФ) со входами, уровни сети, «кому быстрее всего». Чистые функции, без React.
 *  Время — миллисекунды эпохи; расчёт окон — те же функции, что у доски мастера (loadWindow / firstFreeStart / workFinish). */
import type { BoardTask, EtkRoute, ProductionShare, ProductionSkill } from "./api";
import { formatServerMoment } from "./serverTime";
import { addDays, dayMoment, firstFreeStart, loadWindow, shopDay, workFinish, workingDay, workSpans, type LoadClock } from "./masterBoardModel";
import type { PfCandidate, PfKey, PfNode, PfSlot, PfState, PlanContext } from "./resourceBoardTypes";

/** Ключ ПФ операции задания (id операции) или будущего задания (`techcard_id:position`). */
export function pfKey(task: BoardTask, position: number, operationId?: string | null): PfKey {
  return operationId && !task.pending ? operationId : `${task.techcard_id ?? task.id}:${position}`;
}

const pad = (value: number) => String(value).padStart(2, "0");

/** «08.12 09:00» — день.месяц и время по часам смотрящего (как плановые окна на Ганте). */
export function momentText(value: number): string {
  return formatServerMoment(value);
}

const isoDay = (date: Date) => `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;

type Op = BoardTask["operations"][number];

function loadClock(plan: PlanContext): LoadClock {
  return { now: plan.now, holidays: plan.holidays, absences: plan.absences, skills: plan.skills };
}

/** «Резка · Зачистка · Обжим» — операции ЭТК внутри ПФ (подряд идущие повторы схлопнуты); нет их — пусто. */
function opsLine(operation: Op): string {
  const names: string[] = [];
  for (const item of operation.etk_ops ?? []) {
    const name = (item.stage || "").trim();
    if (name && names[names.length - 1] !== name) names.push(name);
  }
  return names.join(" · ");
}

function stateOf(operation: Op): PfState {
  const shares = operation.shares ?? [];
  // Одно правило с сервером (`stage_done`): закрыта, все доли закрыты или сдано (годные + брак) не меньше нужного.
  const required = Number(operation.required_quantity) || 0;
  if (operation.state === "выполнена" || (shares.length > 0 && shares.every((share) => share.finished_at))
    || (required > 0 && Number(operation.fact?.processed ?? 0) >= required)) return "done";
  if (operation.state === "в работе" || shares.some((share) => share.started_at && !share.finished_at)) return "progress";
  return shares.length > 0 ? "assigned" : "free";
}

function slotOf(task: BoardTask, operation: Op, share: ProductionShare, plan: PlanContext): PfSlot | null {
  const window = loadWindow(task, operation, share, plan.shift, loadClock(plan));
  if (!window) return null;
  const person = plan.operators.find((item) => item.id === share.operator_id);
  return { operatorId: share.operator_id, operatorName: person?.name ?? "—", start: window.start, finish: window.finish, quantity: share.quantity };
}

/** Блоки схемы КБ по операциям задания и их `inputs`, с уровнем сети и окнами людей. */
export function pfNodes(task: BoardTask, plan: PlanContext): PfNode[] {
  const operations = [...task.operations].sort((left, right) => left.position - right.position);
  const keyById = new Map(operations.map((item) => [item.id, pfKey(task, item.position, item.id)]));
  // Ответ без входов операций — цепочка: каждая операция берёт выход предыдущей.
  const chain = operations.every((item) => !item.inputs);
  const nodes = operations.map((operation, index): PfNode => {
    const inputs = chain
      ? (index > 0 ? [keyById.get(operations[index - 1].id)!] : [])
      : (operation.inputs ?? []).map((item) => keyById.get(item.operation_id)).filter((value): value is PfKey => Boolean(value));
    return {
      key: keyById.get(operation.id)!,
      taskId: task.pending ? null : task.id,
      techcardId: task.techcard_id ?? null,
      position: operation.position,
      title: (operation.stage || operation.description || `Этап ${operation.position}`).trim(),
      ops: opsLine(operation),
      seconds: Number(operation.norm_seconds) || 0,
      inputs,
      final: Boolean(operation.final),
      level: 0,
      state: stateOf(operation),
      slots: (operation.shares ?? []).map((share) => slotOf(task, operation, share, plan)).filter((item): item is PfSlot => item !== null)
        .sort((left, right) => left.start - right.start),
    };
  });
  // Уровень — самый длинный путь от источников; цикл в данных не должен вешать экран.
  const byKey = new Map(nodes.map((item) => [item.key, item]));
  const levels = new Map<PfKey, number>();
  const visiting = new Set<PfKey>();
  const levelOf = (key: PfKey): number => {
    const known = levels.get(key);
    if (known !== undefined) return known;
    if (visiting.has(key)) return 0;
    visiting.add(key);
    const inputs = byKey.get(key)?.inputs ?? [];
    const value = inputs.length ? 1 + Math.max(...inputs.map(levelOf)) : 0;
    visiting.delete(key);
    levels.set(key, value);
    return value;
  };
  for (const node of nodes) node.level = levelOf(node.key);
  return nodes;
}

/** Допуск: нет строк допусков по коду — можно всем (как на доске); есть — только допущенному. */
function skillGap(skills: ProductionSkill[], codes: string[], operatorId: string): boolean {
  return codes.some((code) => skills.some((item) => item.operation_code === code)
    && !skills.some((item) => item.operator_id === operatorId && item.operation_code === code && item.allowed));
}

function rateOf(skills: ProductionSkill[], code: string, operatorId: string): number {
  const skill = code ? skills.find((item) => item.operator_id === operatorId && item.operation_code === code) : undefined;
  return skill?.allowed && Number(skill.coefficient) > 0 ? Number(skill.coefficient) : 1;
}

/** Все ПФ, чей полуфабрикат доходит до этого (входы, их входы, …) — то же множество, что `upstream_ids` на сервере. */
export function pfUpstream(key: PfKey, nodes: PfNode[]): Set<PfKey> {
  const byKey = new Map(nodes.map((node) => [node.key, node]));
  const found = new Set<PfKey>();
  const pending = [...(byKey.get(key)?.inputs ?? [])];
  while (pending.length) {
    const current = pending.pop()!;
    if (current === key || found.has(current)) continue;
    found.add(current);
    pending.push(...(byKey.get(current)?.inputs ?? []));
  }
  return found;
}

/** Календарь для расчёта партий: смена и праздники доски (`PlanContext.shift` / `holidays`). */
export type PfCalendar = Pick<PlanContext, "shift" | "holidays">;

function spansOf(day: string, calendar: PfCalendar): Array<[number, number]> {
  return workingDay(day, calendar.shift, calendar.holidays)
    ? workSpans(calendar.shift).map(([from, to]) => [dayMoment(day, from), dayMoment(day, to)] as [number, number]) : [];
}

/** Секунды смены на часах между моментами (перерывы и выходные не считаются) — `domain.clock_between`. */
function clockBetween(start: number, finish: number, calendar: PfCalendar): number {
  if (finish <= start) return 0;
  let total = 0;
  let day = shopDay(start);
  for (let guard = 0; guard < 800 && dayMoment(day, 0) < finish; guard += 1, day = addDays(day, 1)) {
    for (const [from, to] of spansOf(day, calendar)) total += Math.max(0, Math.min(to, finish) - Math.max(from, start));
  }
  return Math.round(total / 1000);
}

/** Момент через `seconds` секунд смены на часах с первого рабочего момента — `domain.advance_clock`. */
function advanceClock(moment: number, seconds: number, calendar: PfCalendar): number {
  let rest = Math.max(0, seconds) * 1000;
  let day = shopDay(moment);
  for (let guard = 0; guard < 400; guard += 1, day = addDays(day, 1)) {
    for (const [from, to] of spansOf(day, calendar)) {
      const a = Math.max(moment, from);
      if (to <= a) continue;
      if (rest <= to - a) return a + rest;
      rest -= to - a;
    }
  }
  return moment;
}

/** Момент за `seconds` секунд смены на часах до moment — `domain.rewind_clock`. */
function rewindClock(moment: number, seconds: number, calendar: PfCalendar): number {
  let rest = Math.max(0, seconds) * 1000;
  if (!rest) return moment;
  let day = shopDay(moment);
  for (let guard = 0; guard < 400; guard += 1, day = addDays(day, -1)) {
    for (const [from, to] of [...spansOf(day, calendar)].reverse()) {
      const b = Math.min(moment, to);
      if (b <= from) continue;
      if (rest <= b - from) return b - rest;
      rest -= b - from;
    }
  }
  return moment;
}

/** Самый ранний старт потребителя по стрелке — `dispatch.ready_by_input`: первая передаточная партия входа (партия ребра,
 *  иначе задание целиком) готова и последняя партия потребителя не обгоняет конец входа. Партия целиком — «после конца
 *  входа» и календарь не нужен. null — партия меньше штук входа, а календаря нет: решить нельзя. */
export function readyByInput(consumer: PfSlot, taskQuantity: number, edgeBatch: number | null, inputs: PfSlot[], calendar?: PfCalendar): number | null {
  const batch = edgeBatch != null ? Math.max(1, Math.ceil(edgeBatch)) : taskQuantity;
  const piecesOf = (slot: PfSlot) => slot.quantity || taskQuantity;
  const last = Math.max(...inputs.map((slot) => slot.finish));
  if (inputs.every((slot) => batch >= piecesOf(slot))) return last;
  if (!calendar) return null;
  const first = Math.min(...inputs.map((slot) => batch >= piecesOf(slot) ? slot.finish
    : advanceClock(slot.start, Math.ceil(batch * clockBetween(slot.start, slot.finish, calendar) / piecesOf(slot)), calendar)));
  const own = clockBetween(consumer.start, consumer.finish, calendar);
  const pieces = piecesOf(consumer);
  const tail = own - Math.ceil(Math.min(batch, pieces) * own / pieces);
  return Math.max(first, rewindClock(last, tail, calendar));
}

export interface PfOrderNote { input: number; text: string }

/** Порядок ПФ: блок раньше входа по правилу планировщика (`readyByInput`) или при входе без плана — для метки «раньше входа
 *  ПФ N» на схеме и заметки на доске. Слова те же, что в предупреждениях сервера (board.precedence_notes). Вход готов,
 *  когда он «сделано» (`state`: закрыт или сдано не меньше нужного). Партия ребра — `inputs[].transfer_batch` задания. */
export function pfPrecedence(nodes: PfNode[], task: BoardTask, calendar?: PfCalendar): Map<PfKey, PfOrderNote[]> {
  const ordered = [...nodes].sort((left, right) => left.position - right.position);
  const number = new Map(ordered.map((node, index) => [node.key, index + 1]));
  const byKey = new Map(nodes.map((node) => [node.key, node]));
  const operations = new Map((task.operations ?? []).map((operation) => [pfKey(task, operation.position, operation.id), operation]));
  const keyById = new Map((task.operations ?? []).map((operation) => [operation.id, pfKey(task, operation.position, operation.id)]));
  const result = new Map<PfKey, PfOrderNote[]>();
  for (const node of ordered) {
    if (!node.slots.length || node.state === "done") continue;
    const notes: PfOrderNote[] = [];
    for (const edge of operations.get(node.key)?.inputs ?? []) {
      const input = keyById.get(edge.operation_id);
      const source = input ? byKey.get(input) : undefined;
      if (!input || !source || source.state === "done") continue;
      const label = number.get(input)!;
      if (!source.slots.length) { notes.push({ input: label, text: `Вход ПФ ${label} ещё не назначен — ПФ ${number.get(node.key)} может встать раньше входа` }); continue; }
      const batch = edge.transfer_batch != null && edge.transfer_batch !== "" ? Number(edge.transfer_batch) : null;
      const early = node.slots.some((slot) => {
        const ready = readyByInput(slot, task.quantity, batch, source.slots, calendar);
        return ready != null && slot.start < ready;
      });
      if (early) {
        const ready = Math.max(...node.slots.map((slot) => readyByInput(slot, task.quantity, batch, source.slots, calendar) ?? 0));
        notes.push({ input: label, text: `ПФ ${number.get(node.key)} раньше входа: ПФ ${label} будет готов ${momentText(ready)}` });
      }
    }
    if (notes.length) result.set(node.key, notes);
  }
  return result;
}

/** Топ-3 человека, кто раньше всех закончит ПФ (допуск, отсутствие, вход готов не раньше конца входов); без допуска —
 *  серым в конце списка с причиной. */
export function fastestFor(key: PfKey, nodes: PfNode[], task: BoardTask, plan: PlanContext): PfCandidate[] {
  const node = nodes.find((item) => item.key === key);
  const operation = node ? task.operations.find((item) => pfKey(task, item.position, item.id) === key) : undefined;
  if (!node || !operation) return [];
  const byKey = new Map(nodes.map((item) => [item.key, item]));
  // Начать можно, когда готовы все входы: конец последнего окна каждого входного ПФ.
  // Как на сервере (scheduling.upstream_ids): все ПФ выше по схеме, не только прямые входы.
  const ready = Math.max(plan.now, ...[...pfUpstream(key, nodes)].map((input) => Math.max(0, ...(byKey.get(input)?.slots ?? []).map((slot) => slot.finish))));
  const codes = [...new Set([operation.code, ...(operation.etk_ops ?? []).map((item) => item.code)].filter(Boolean))];
  const fits: PfCandidate[] = [];
  const blocked: PfCandidate[] = [];
  for (const person of plan.operators) {
    if (skillGap(plan.skills, codes, person.id)) {
      blocked.push({ operatorId: person.id, operatorName: person.name, start: ready, finish: ready, blocked: "нет допуска" });
      continue;
    }
    // «Сейчас» для расчёта — момент готовности входов: не раньше него ставится окно (firstFreeStart округляет до 15 минут).
    const at = new Date(ready);
    const free = firstFreeStart(person.id, isoDay(at), task, operation, plan.tasks, plan.shift, plan.holidays, plan.absences, at, plan.skills);
    if (!free) {
      blocked.push({ operatorId: person.id, operatorName: person.name, start: ready, finish: ready, blocked: "нет места на 60 дней" });
      continue;
    }
    const seconds = (node.seconds || Number(operation.setup_seconds) + Number(operation.seconds_per_unit) * task.quantity)
      / rateOf(plan.skills, operation.code, person.id);
    fits.push({ operatorId: person.id, operatorName: person.name, start: free.start, finish: workFinish(free.start, seconds, plan.shift, plan.holidays) });
  }
  const order = (left: PfCandidate, right: PfCandidate) => left.finish - right.finish || left.operatorName.localeCompare(right.operatorName, "ru");
  return [...fits.sort(order).slice(0, 3), ...blocked.sort((left, right) => left.operatorName.localeCompare(right.operatorName, "ru"))];
}

/** Операция списка схемы: блок планирования — одна «операция» (его название). */
export interface PfPlanOperation { title: string; position?: number }

/** Маршрут и список для общей схемы `PfScheme`: блок на узел, номер «ПФ N» — индекс по порядку операций задания
 *  (тот же, что в ЭТК и в задании); стрелки — входы узла; минуты на изделие — норма узла на тираж / тираж. */
export function pfSchemeInput(nodes: PfNode[], quantity: number, kits: ReadonlySet<PfKey> = new Set(), setups: ReadonlyMap<PfKey, number> = new Map()): { route: EtkRoute; list: PfPlanOperation[] } {
  const ordered = [...nodes].sort((left, right) => left.position - right.position);
  const known = new Set(ordered.map((node) => node.key));
  const finalNode = ordered.find((node) => node.final) ?? ordered[ordered.length - 1];
  const blocks = ordered.map((node, index): EtkRoute["blocks"][number] => {
    // Норма задания = наладка + штучное × тираж: на штуку — без наладки, иначе при меньшем тираже штука «дешевеет».
    const minutes = quantity > 0 ? Math.max(0, node.seconds - (setups.get(node.key) ?? 0)) / 60 / quantity : 0;
    return {
      key: node.key, name: node.title, ops: [index + 1], final: node.key === finalNode?.key, ...(kits.has(node.key) ? { kit: true } : {}), components: [], outputs: 1, inputs: node.inputs.length,
      minutes, unit_minutes: minutes, rolled_minutes: minutes, rolled_ops: 1,
    };
  });
  const edges = ordered.flatMap((node) => node.inputs.filter((input) => known.has(input) && input !== node.key)
    .map((input) => ({ from: input, to: node.key, per_unit: 1 })));
  return {
    route: { source: "derived", final: finalNode?.key ?? "", blocks, edges },
    list: ordered.map((node) => ({ title: node.title, position: node.position })),
  };
}

/** Блоки-комплекты по данным задания. Признака комплекта в операции нет; запуск записывает доли комплекта во входы
 *  потребителей (`set_shares`: штук комплекта на одно изделие потребителя, доли одного набора дают в сумме 1). Значит
 *  источник, у которого два и больше потребителя и все доли меньше единицы, а сумма — единица (с запасом на округление до
 *  6 знаков), — комплект. Комплект с одним потребителем от обычного блока по заданию не отличить: рисуется обычным. */
export function pfKits(task: BoardTask): Set<PfKey> {
  const operations = [...(task.operations ?? [])].sort((left, right) => left.position - right.position);
  const keyById = new Map(operations.map((item) => [item.id, pfKey(task, item.position, item.id)]));
  const shares = new Map<PfKey, number[]>();
  for (const operation of operations) {
    for (const input of operation.inputs ?? []) {
      const source = keyById.get(input.operation_id);
      const value = Number(input.per_unit);
      if (source && Number.isFinite(value)) shares.set(source, [...(shares.get(source) ?? []), value]);
    }
  }
  const kits = new Set<PfKey>();
  shares.forEach((values, key) => {
    if (values.length >= 2 && values.every((value) => value > 0 && value < 1) && Math.abs(values.reduce((sum, value) => sum + value, 0) - 1) <= 0.001) kits.add(key);
  });
  return kits;
}

/** Блоки без входов, из которых что-то идёт дальше (резка, комплектация — первая колонка). Доли комплекта с одним потребителем
 *  равны единице и от обычной стрелки в задании не отличаются; такие блоки рисуются лёгкой связью комплекта, чтобы десятки
 *  стрелок первой колонки не сливались в жгут. Признак «комплект» они не получают на словах: легенда о комплектах — только
 *  когда комплект найден по долям (`pfKits`). */
export function pfSources(nodes: PfNode[]): Set<PfKey> {
  const used = new Set(nodes.flatMap((node) => node.inputs));
  return new Set(nodes.filter((node) => node.inputs.length === 0 && used.has(node.key)).map((node) => node.key));
}
