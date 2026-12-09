import { useNow, clock, workedSeconds } from "./productionTime";
import { CuttingGroupCard } from "./CuttingGroupCard";
import { cuttingRows, type CuttingGroup } from "./cuttingGroups";
import { Fragment, useState, type ReactNode } from "react";
import { productionApi, type Principal, type ProductionBox, type ProductionOperation, type ProductionTask, type ProductionWorkSession } from "./api";
import { canAct, canSee } from "./navigation";
import { etkCardsChangedNote, etkCardsNote } from "./etkCardSource";
import { PfCardBlocks, isPfOperation, operationName, pfOpsText } from "./PfTaskBlocks";
import { formatDay, formatMoment } from "./format";
import { PageWindow } from "./PageWindow";
import { DowntimeControl } from "./DowntimeControl";
import { requiredNote, requiredOf, taskItemLabel, windowText } from "./productionGraph";
import { hours, stepKey } from "./productionShared";
import { parseServerTime } from "./serverTime";
import { SubmitWorkForm, StartWorkForm, OperationEtk } from "./ProductionWorkForms";
import "./productionQueue.css";

/** Момент сервера как ISO с поясом: наивное время сервера — московское (+03:00), и `formatMoment` / `windowText`
 *  показывают его по часам смотрящего от верного момента (Берлин и цех видят каждый своё верное время). */
export function instant(value: string | null | undefined): string | null {
  if (!value) return null;
  return parseServerTime(value)?.toISOString() ?? value;
}

/** Начатая работа с временами как верные моменты — для таймера «в работе … 1:38». */
const sessionAt = (session: ProductionWorkSession): ProductionWorkSession =>
  ({ ...session, started_at: instant(session.started_at) ?? session.started_at, pause_started_at: instant(session.pause_started_at) });

const SHOP_DAY = new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Moscow", year: "numeric", month: "2-digit", day: "2-digit" });

/** День цеха «2026-12-09». Заголовки дней очереди («Сегодня», «Завтра · 09.12, среда») — по календарю цеха (Москва), а не
 *  по часам смотрящего: у владельца в Берлине после 22:00 «Сегодня» то же, что у монтажника в цехе. Только дата — тот же
 *  календарный день, без поясов. */
export function shopDay(value: string | Date | null | undefined): string | null {
  if (!value) return null;
  if (typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value.trim())) return value.trim();
  const moment = typeof value === "string" ? parseServerTime(value) : value;
  if (!moment || Number.isNaN(moment.getTime())) return null;
  const parts = Object.fromEntries(SHOP_DAY.formatToParts(moment).map((part) => [part.type, part.value]));
  return `${parts.year}-${parts.month}-${parts.day}`;
}

const dayNumber = (day: string) => Date.UTC(Number(day.slice(0, 4)), Number(day.slice(5, 7)) - 1, Number(day.slice(8, 10))) / 86_400_000;
const WEEKDAYS = ["воскресенье", "понедельник", "вторник", "среда", "четверг", "пятница", "суббота"];
const NOW_RUNNING = "Сейчас в работе";

/** Заголовок дня карточки и его место в очереди: `day` — номер дня цеха (начатая сейчас — раньше всех, без плана — в
 *  конце), `part` делит прошедший день на «Начато ранее» и «Просрочено». Одинаковый заголовок — всегда одинаковые
 *  `day` и `part`, поэтому после сортировки заголовки идут по календарю и не повторяются. */
export function queueDay(start: string | null | undefined, { running, started, today }: { running: boolean; started: boolean; today: string }): { title: string; day: number; part: number } {
  if (running) return { title: NOW_RUNNING, day: -Infinity, part: 0 };
  const day = shopDay(start ?? null);
  if (!day) return { title: "Без плана", day: Infinity, part: 0 };
  const diff = dayNumber(day) - dayNumber(today);
  const short = `${day.slice(8, 10)}.${day.slice(5, 7)}`;
  const base = `${short}, ${WEEKDAYS[new Date(dayNumber(day) * 86_400_000).getUTCDay()]}`;
  if (diff < 0) return started ? { title: `Начато ранее · ${base}`, day: diff, part: 0 } : { title: `Просрочено · план ${short}`, day: diff, part: 1 };
  return { title: diff === 0 ? `Сегодня · ${base}` : diff === 1 ? `Завтра · ${base}` : base, day: diff, part: 0 };
}

/** Можно ли начать карточку по входам: первая операция и готовые входы — 0, ждёт этап — 1. В дне сначала то, что можно
 *  начать (группы резки, которые и откроют ПФ), потом ждущее (walk 08.12: четыре серые ПФ над единственной зелёной «Начать»). */
export function startRank(operation: ProductionOperation | undefined): number {
  const state = operation?.readiness?.state;
  return !operation || operation.first || !state || state === "ready" || state === "assembly" ? 0 : 1;
}

type QueueEntry = { key: string; title: string; day: number; part: number; rank: number; start: number; render: () => ReactNode };

/** Порядок очереди: день (начатая — первой), в дне — что можно начать, затем по плановому началу; при равенстве — по
 *  ключу карточки, чтобы одинаковые не менялись местами от перечитывания к перечитыванию. */
export function orderQueue<T extends Pick<QueueEntry, "day" | "part" | "rank" | "start"> & { key?: string }>(entries: T[]): T[] {
  return [...entries].sort((left, right) => left.day - right.day || left.part - right.part || left.rank - right.rank || left.start - right.start
    || (left.key ?? "").localeCompare(right.key ?? ""));
}

// Очередь оператора (myOpsRender_): «Сейчас в работе», затем операции по дням плана — «Начато ранее / Просрочено /
// Сегодня / Завтра», в дне сначала то, что можно начать; факт «сдано X из N», «вместе с», «план истёк». Главное действие
// карточки — справа вверху, рядом с состоянием (владелец, 12.10.2026: «я не вижу старт»): «Начать», у начатой —
// «Пауза» / «Продолжить» и «Сдать…»; ЭТК — второстепенная кнопка.
export function MyQueue({ principal, tasks, cuttingGroups = [], returnedBoxes = [], onShowBox, master = false, session, busy, mutate, readOnly = false, onBehalfOf = "", onSubmitted }: {
  principal: Principal;
  tasks: ProductionTask[];
  cuttingGroups?: CuttingGroup[];
  /** Коробки, возвращённые ОТК: отметка на карточке их операции (исправляют в панели «Коробки на исправление» вверху). */
  returnedBoxes?: ProductionBox[];
  /** Показать коробку в панели «Коробки на исправление» (отметка на карточке — кнопка). */
  onShowBox?: (boxId: string) => void;
  /** Мастер видит норму, «факт/норма» и «из этапов …»; оператору они не нужны (владелец 20.11). */
  master?: boolean;
  session: ProductionWorkSession | null;
  busy: string;
  readOnly?: boolean;
  /** Работа за выбранного сотрудника: его id уходит с каждым действием, право проверяет сервер. */
  onBehalfOf?: string;
  onSubmitted: (number: string, box?: ProductionBox) => void;
  mutate: (key: string, operation: () => Promise<unknown>) => Promise<void>;
}) {
  // Раскрытая форма старта — карточки и сотрудника, за которого работают; окно «Сдать работу» — только той сессии, где
  // нажали «Сдать…»: ни то ни другое не открывается само после отмены, сдачи или работы, законченной в другом месте.
  const [starting, setStarting] = useState("");
  const [submitting, setSubmitting] = useState("");
  const [etkOpen, setEtkOpen] = useState("");
  const now = useNow(30_000);
  const today = shopDay(now) ?? "";
  const isDone = isDoneCard;
  // Код операции (PRS_TERMINAL_auto) — мастеру и технологу; монтажнику он не нужен (владелец 16.10, erp-screens §1).
  const showCodes = canSee(principal, "production") || canSee(principal, "techcards");
  const isRunning = (task: ProductionTask) => Boolean(session && session.task_id === task.id && session.operation_id === task.operations[0]?.id);
  const performerId = onBehalfOf || principal.user.id;
  // Группа идёт у этого исполнителя: его начатая работа — эта группа (у чужой сессии группы «Начать» нет — она ждёт).
  const runsGroup = (group: CuttingGroup) => Boolean(group.session && (session?.cutting_group_id === group.id || group.session.operator_id === performerId));
  const renderCard = (task: ProductionTask) => {
    const operation = task.operations[0];
    if (!operation) return null;
    // Своя доля: у раздробленной операции у монтажника свои штуки и своё время.
    const share = operation.my_share;
    const plannedStart = share?.planned_start ?? operation.planned_start;
    const plannedFinish = share?.planned_finish ?? operation.planned_finish;
    const startAt = parseServerTime(plannedStart);
    const finishAt = parseServerTime(plannedFinish);
    const running = isRunning(task) ? session : null;
    const done = isDone(task);
    const late = Boolean(finishAt && finishAt < now && !done);
    const key = `${task.id}:${operation.id}`;
    const startKey = `${onBehalfOf}|${key}`;
    const pf = isPfOperation(operation);
    const stage = operationName(operation);
    const state = cardState(operation, running, done, now);
    const fact = operation.time_fact;
    const work = { onBehalfOf };
    const paused = running?.status === "Пауза";
    // Ждёт этап-вход, а коробок нет: «Начать» серая, причина рядом (владелец 16.10: пустой выбор коробок не открывать).
    const blocked = !operation.first && (operation.readiness?.state === "waiting_stage" || operation.readiness?.state === "waiting_master");
    const own = ownPieces(task, operation);
    const norm = cardNorm(task, operation);
    // Начато раньше плана (до смены): один раз, справкой, а не запретом (владелец 16.10).
    const begun = parseServerTime(running?.started_at ?? share?.started_at);
    const early = !done && begun && startAt ? startAt.getTime() - begun.getTime() : 0;
    const handed = handedText(task, operation);
    const factParts = [
      share?.started_at ? `взял ${formatMoment(instant(share.started_at))}` : "",
      share?.finished_at ? `закончил ${formatMoment(instant(share.finished_at))}` : "",
    ].filter(Boolean);
    // Номер ПФ уже в названии («ПФ-4 · Кабель…»): в заголовках окон его не повторять.
    const where = `${task.number} · ${pf ? stage : `этап ${operation.position} · ${stage}`}`;
    // Сначала сдать начатую: на планшете подсказки нет, поэтому причина серой «Начать» — словами у кнопки.
    // Только у карточки, которую иначе можно начать: у ждущей этап причина уже названа (walk 08.12 after: строка на каждой ПФ).
    const otherRunning = !readOnly && !running && !done && !blocked && Boolean(session);
    const back = returnedBoxes.filter((box) => box.task_id === task.id && box.operation_id === operation.id);
    const stateId = `mo-state-${key}`;
    // Версия шаблона (владелец 17.10): откуда карточки операций ЭТК сейчас и не поменялись ли после первого «Начать».
    const cardNote = etkCardsNote(operation.etk_cards?.live ?? []);
    const cardChanged = etkCardsChangedNote(operation.etk_cards);
    // Версия на начале — только с датой: «на начале: по шаблону» без даты ничего не говорит.
    const startedNote = etkCardsNote(operation.etk_cards?.started ?? []);
    // Одна главная кнопка по состоянию (Начать → Сдать…) — первой; «Пауза» и «ЭТК/Инструкция» второстепенные.
    const actions = <>
            {!readOnly && !running && !done && <button className="primary" aria-expanded={starting === startKey} aria-describedby={otherRunning ? `mo-why-${key}` : blocked && state ? stateId : undefined}
              disabled={Boolean(session) || Boolean(busy) || blocked} title={session ? "Сначала сдайте начатую работу" : blocked ? state?.text : undefined}
              onClick={() => setStarting(starting === startKey ? "" : startKey)}>Начать</button>}
            {!readOnly && running && (paused
              ? <button className="primary" disabled={Boolean(busy)} onClick={() => void mutate(running.id, () => productionApi.workAction(running.id, "resume", { ...work, key: stepKey(running, "resume") }))}>Продолжить</button>
              : <button className="primary" aria-haspopup="dialog" onClick={() => setSubmitting(running.id)}>Сдать…</button>)}
            {!readOnly && running && (paused
              ? <button className="secondary" aria-haspopup="dialog" onClick={() => setSubmitting(running.id)}>Сдать…</button>
              : <button className="secondary" disabled={Boolean(busy)} onClick={() => void mutate(running.id, () => productionApi.workAction(running.id, "pause", { ...work, key: stepKey(running, "pause") }))}>Пауза</button>)}
            <button className="secondary" aria-haspopup="dialog" onClick={() => setEtkOpen(key)}>{pf ? "Инструкция" : "ЭТК"}</button>
            {otherRunning && <small className="mo-why" id={`mo-why-${key}`}>Сначала сдайте начатую работу</small>}
    </>;
    const details = <>
        {!done && <DowntimeControl taskId={task.id} operationId={operation.id} primary={firstOfTask.has(key)} taskOperationIds={visibleOps.get(task.id)} performerId={performerId} master={canAct(principal, "production")} readOnly={readOnly} onBehalfOf={onBehalfOf} />}
        {/* «Сдать…» — одно нажатие и окно подтверждения (владелец 22.10), не форма, раскрывающаяся в карточке. */}
        {!readOnly && running && submitting === running.id && <PageWindow label="Сдать работу" width={560} close={() => setSubmitting("")}>
          <div className="panel mo-submit-window">
            <div className="manual-stock-head"><div><h2>Сдать работу</h2><small>{where}</small></div></div>
            <SubmitWorkForm session={running} operation={operation} busy={Boolean(busy)} mutate={mutate} onBehalfOf={onBehalfOf} onCancel={() => setSubmitting("")}
              onSubmitted={(number, box) => { setSubmitting(""); onSubmitted(number, box); }} />
          </div>
        </PageWindow>}
        {!readOnly && !running && !done && !session && !blocked && starting === startKey && <StartWorkForm task={task} operation={operation} busy={Boolean(busy)} mutate={mutate} onBehalfOf={onBehalfOf} onStarted={() => setStarting("")} />}
        {etkOpen === key && <PageWindow label={`${pf ? "Инструкция" : "ЭТК"}: ${stage}`} width={1280} dismissable close={() => setEtkOpen("")}>
          <OperationEtk principal={principal} allowMachineLoad={!readOnly} task={task} operation={operation} title={where} close={() => setEtkOpen("")} />
        </PageWindow>}
    </>;
    return <div key={key}>
      <div className={`mo-card${late ? " late" : ""}${done ? " done" : ""}${running ? " run" : ""}${back.length ? " returned" : ""}`}>
        <div className="mo-h">
          <div className="mo-name"><button type="button" className="link-button mo-instruction-title" aria-haspopup="dialog" onClick={() => setEtkOpen(key)}>{stage}</button>{cardChanged && <span className="mo-state tone-warn">{cardChanged}</span>}{pf ? <small className="op-code">{pfOpsText(operation)}</small> : showCodes && operation.code && <small className="op-code">{operation.code}</small>}{cardNote && <small className="op-code">{cardNote}{cardChanged && /\d/.test(startedNote) ? ` · на начале: ${startedNote}` : ""}</small>}</div>
          <div className="mo-side">
            {state && <span id={stateId} className={`mo-state ${state.tone}`} role="status">{state.text}</span>}
            {actions}
          </div>
        </div>
        <div className="mo-s">{task.number} · {pf ? `ПФ-${operation.position}` : `этап ${operation.position}`} · <b>{taskItemLabel(task)}</b> × {task.quantity}{requiredNote(task, operation)}{task.name ? ` · ${task.name}` : ""}{own != null ? <> · <b className="mo-own">ваша доля {own} из {task.quantity}</b></> : null}</div>
        {/* Монтажнику — без «из этапов … ×0,142857» (коробки и их этапы — в «Получить…» и в форме старта) и без строки кодов
            карт у ПФ (операции — в «Инструкции»); владелец 20.10: «как-то сложно для восприятия». */}
        {!pf && operation.description && !operation.description.startsWith(operation.stage || stage) && <div className="mo-d">{operation.description}</div>}
        {back.map((box) => <button type="button" key={box.id} className="mo-returned" onClick={() => onShowBox?.(box.id)}>Коробку {box.number} вернули с ОТК{box.return_reason ? `: ${box.return_reason}` : ""} — показать в «Коробки на исправление» ↑</button>)}
        {/* Выполненной — без «Осталось: 0 шт» (walk 08.12: шум на каждой сданной карточке). */}
        {!done && <div className="mo-s">Осталось: {operation.remaining ?? Math.max(0, requiredOf(task, operation) - Number(operation.fact?.processed ?? 0))} шт</div>}
        <div className="mo-s mo-plan"><span className="mo-window">{startAt ? `план ${windowText(instant(plannedStart), instant(plannedFinish))}` : "время не назначено"}</span>{early >= EARLY_NOTE_MS ? <span className="mo-early tone-info"> — начато раньше на {spanText(early)}</span> : null} {master && <> · <span className="mo-norm" title="Как «Расчётное время» в «Результате» ЭТК: подготовка + время на изделие × штуки. «Время» в шапке ЭТК — на одно действие (один обжим, один рез)">{norm}</span></>}{task.deadline ? ` · срок задания ${formatDay(task.deadline)}` : ""}{operation.mates?.length ? ` · вместе с: ${operation.mates.join(", ")}` : ""}{late ? <> · <b>план истёк</b></> : null}</div>
        {(handed || factParts.length > 0 || (fact && master)) && <div className="mo-fact">{handed}{handed && factParts.length ? " · " : ""}{factParts.join(" · ")}{fact && master ? <> · <span className="mo-tf">факт {clock(fact.actual_seconds)} · норма {clock(fact.norm_seconds)}{fact.percent != null ? ` · ${fact.percent} %` : ""}</span></> : null}</div>}
        {pf && <PfCardBlocks taskId={task.id} operation={operation} onBehalfOf={onBehalfOf} showInputs={!done && !operation.first} />}
        {details}
      </div>
    </div>;
  };
  // «Сейчас в работе» — первой, невыполненное — по дням плана, в дне сначала то, что можно начать; выполненное свёрнуто
  // ниже, чтобы «Начать» не искали под сделанным.
  const grouped = new Set(cuttingGroups.flatMap((group) => cuttingRows(group).map((row) => `${row.task_id}:${row.operation_id}`)));
  const standalone = tasks.filter((task) => !task.operations.some((operation) => grouped.has(`${task.id}:${operation.id}`)));
  const active = standalone.filter((task) => !isDone(task));
  const finished = standalone.filter(isDone);
  const doneGroup = (group: CuttingGroup) => cuttingRows(group).every((row) => row.state === "done");
  const activeGroups = cuttingGroups.filter((group) => !doneGroup(group));
  const finishedGroups = cuttingGroups.filter(doneGroup);
  const planOf = (task: ProductionTask) => task.operations[0]?.my_share?.planned_start ?? task.operations[0]?.planned_start;
  const entry = (start: string | null | undefined, running: boolean, started: boolean, rank: number) => ({
    ...queueDay(start, { running, started, today }), rank, start: parseServerTime(start)?.getTime() ?? Infinity,
  });
  const activeEntries: QueueEntry[] = orderQueue([
    ...active.map((task) => {
      const operation = task.operations[0];
      const started = Number(operation?.fact?.processed ?? 0) > 0 || Boolean(operation?.my_share?.started_at);
      return { key: `${task.id}:${operation?.id}`, ...entry(planOf(task), isRunning(task), started, startRank(operation)), render: () => renderCard(task) };
    }),
    ...activeGroups.map((group) => ({
      // Начата: идёт (в том числе у другого оператора) или уже что-то сдано — прошлый день тогда «Начато ранее», не «Просрочено».
      key: `group:${group.id}`, ...entry(group.planned_start, runsGroup(group), Boolean(group.session) || cuttingRows(group).some((row) => Number(row.good || 0) > 0),
        group.session || group.partial_view ? 1 : 0),
      render: () => renderGroup(group),
    })),
  ]);
  // Простой — на задание: полоса с «Закончить простой» — на карточке операции простоя, иначе на первой карточке задания в
  // очереди; на остальных карточках задания — строка.
  const firstOfTask = new Set<string>();
  const visibleOps = new Map<string, string[]>();
  const byKey = new Map(active.map((task) => [`${task.id}:${task.operations[0]?.id}`, task]));
  for (const item of activeEntries) {
    const task = byKey.get(item.key);
    if (!task) continue;
    if (!visibleOps.has(task.id)) firstOfTask.add(item.key);
    visibleOps.set(task.id, [...(visibleOps.get(task.id) ?? []), task.operations[0]?.id ?? ""]);
  }
  const renderGroup = (group: CuttingGroup) => <CuttingGroupCard group={group} readOnly={readOnly} master={master}
    mutate={mutate} onBehalfOf={onBehalfOf} performerId={performerId} busy={Boolean(busy)} activeSession={session} canRefreshEtk={canAct(principal, "production")}
    renderInstruction={(row, close) => <OperationEtk key={row.id} principal={principal} allowMachineLoad={!readOnly} task={{ id: row.task_id }} operation={{ id: row.operation_id }} title={`${row.item} · ${row.name}`} close={close} />} />;
  // Заголовок дня и карточки — соседи со своими ключами: перечитанная очередь не пересоздаёт карточку с открытой формой.
  const renderEntries = (entries: QueueEntry[], headers: boolean) => {
    let last: string | null = null;
    return entries.map((item) => {
      const header = headers && item.title !== last ? <div className="mo-day" role="heading" aria-level={2}>{item.title}</div> : null;
      last = item.title;
      return <Fragment key={item.key}>{header}{item.render()}</Fragment>;
    });
  };
  // Выполненное — без заголовков дней (walk 08.12: «Сегодня · 08.12» повторялся внутри «Выполнено»), по плану.
  const finishedEntries: QueueEntry[] = [
    ...finished.map((task) => ({ key: `${task.id}:${task.operations[0]?.id}`, ...entry(planOf(task), false, true, 0), render: () => renderCard(task) })),
    ...finishedGroups.map((group) => ({ key: `group:${group.id}`, ...entry(group.planned_start, false, true, 0), render: () => renderGroup(group) })),
  ].sort((left, right) => left.start - right.start || left.key.localeCompare(right.key));
  const finishedCount = finishedEntries.length;
  return <div className="my-queue">
    {renderEntries(activeEntries, true)}
    {/* Идёт работа вне очереди (задание отменили) — её панель вверху страницы; «всё сдано» тогда неправда. */}
    {!activeEntries.length && !(session && !session.cutting_group_id) && finishedCount > 0 && <div className="empty">Невыполненных операций нет — все назначенные сданы.</div>}
    {finishedCount > 0 && <details className="mo-finished"><summary>Выполнено · {finishedCount}</summary>
      <div className="my-queue">{renderEntries(finishedEntries, false)}</div>
    </details>}
  </div>;
}

/** Выполнена ли карточка «Моих заданий»: операция выполнена или свою долю монтажник закончил. */
export function isDoneCard(task: ProductionTask): boolean {
  const operation = task.operations[0];
  return Boolean(operation && (operation.state === "выполнена" || operation.my_share?.finished_at));
}

/** Своя доля монтажника в штуках — только когда операция поделена между людьми (иначе «× тираж» и есть его работа). */
export function ownPieces(task: ProductionTask, operation: ProductionOperation): number | null {
  const own = operation.my_share?.quantity;
  return own != null && own < task.quantity ? own : null;
}

/** «1 мин 23 с», «6 с»: время на штуку. */
function perUnitText(seconds: number): string {
  const total = Math.round(seconds);
  return total < 60 ? `${total} с` : `${Math.floor(total / 60)} мин${total % 60 ? ` ${total % 60} с` : ""}`;
}

/** «2 ч 38 мин», «45 мин». */
export function spanText(ms: number): string {
  const total = Math.round(ms / 60_000);
  const whole = Math.floor(total / 60);
  return whole ? `${whole} ч${total % 60 ? ` ${total % 60} мин` : ""}` : `${total} мин`;
}

/** Не говорить «начато раньше» из-за пары минут. */
const EARLY_NOTE_MS = 15 * 60_000;

/** Норма карточки — «Расчётное время» ЭТК (подготовка + время на штуку × штуки), на свою долю, с разбивкой: в шапке ЭТК
 *  «Время» — время одного действия карточки операции (одного обжима), а не изделия (владелец 16.10: «два разных времени»). */
export function cardNorm(task: ProductionTask, operation: ProductionOperation): string {
  const own = ownPieces(task, operation);
  const pieces = own ?? requiredOf(task, operation);
  const setup = Number(operation.setup_seconds) || 0;
  const unit = Number(operation.seconds_per_unit) || 0;
  const seconds = own != null ? setup + unit * own : operation.norm_seconds;
  const parts = [setup ? `подготовка ${Math.round(setup / 60)} мин` : "", unit ? `${perUnitText(unit)} на изделие` : ""].filter(Boolean);
  return `норма ${hours(seconds)} на ${pieces}\u00a0шт${parts.length ? ` (${parts.join(" + ")})` : ""}`;
}

/** Строка «сдано» — только когда что-то сдано (владелец 16.10: «Ещё не сдавали» на каждой карточке — шум). У поделённой
 *  операции — своё из своей доли и всего по этапу. */
export function handedText(task: ProductionTask, operation: ProductionOperation): string {
  const good = Number(operation.fact?.good ?? 0) || 0;
  const defect = Number(operation.fact?.defect ?? 0) || 0;
  const required = requiredOf(task, operation);
  const own = ownPieces(task, operation);
  const left = Number(operation.remaining);
  const mine = own != null && operation.remaining !== undefined && Number.isFinite(left) ? Math.max(0, own - left) : null;
  if (mine != null && own != null) {
    if (!mine && !good) return "";
    return `сдано вами ${mine} из ${own} · по этапу ${good} из ${required}${defect ? `, брак ${defect}` : ""}`;
  }
  if (!good && !defect) return "";
  // Без состояния этапа: «· в работе» читалось как «работа идёт», хотя никто не работает (walk 08.12), а «· выполнена»
  // повторяло чип рядом с кнопкой. Идущая работа — в чипе «в работе с …».
  return `сдано ${good} из ${required}${defect ? ` · брак ${defect}` : ""}`;
}

/** Строка состояния карточки рядом с главной кнопкой. Готово — сколько штук можно начать (не больше своего остатка). */
function cardState(operation: ProductionOperation, running: ProductionWorkSession | null, done: boolean, now: Date): { text: string; tone: string } | null {
  if (running) {
    const since = formatMoment(instant(running.started_at));
    const sameDay = since.slice(0, 5) === formatMoment(now.toISOString()).slice(0, 5);
    const worked = clock(workedSeconds(sessionAt(running), now));
    return running.status === "Пауза"
      ? { text: `на паузе · ${worked}`, tone: "tone-warn" }
      : { text: `в работе с ${sameDay ? since.slice(6) : since} · ${worked}`, tone: "tone-ok" };
  }
  if (done) return { text: "выполнена", tone: "tone-neutral" };
  const readiness = operation.readiness;
  if (!readiness || readiness.state === "done") return null;
  const ready = readiness.state === "ready" || readiness.state === "assembly";
  const boxes = readiness.boxes.length > 0 && !operation.first ? ` · коробок: ${readiness.boxes.length}` : "";
  if (ready && !operation.first && readiness.available !== undefined) {
    const left = Number(operation.remaining);
    const can = Math.min(Number(readiness.available) || 0, Number.isFinite(left) && left > 0 ? left : Infinity);
    return { text: `${readiness.state === "assembly" ? "готово к сборке" : "можно начать"}: ${can}\u00a0шт${boxes}`, tone: "tone-ok" };
  }
  return { text: `${readiness.text}${boxes}`, tone: ready ? "tone-ok" : "tone-warn" };
}
