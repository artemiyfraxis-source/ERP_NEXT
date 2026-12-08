import { useNow, clock, workedSeconds } from "./productionTime";
import { CuttingGroupCard } from "./CuttingGroupCard";
import { cuttingRows, type CuttingGroup } from "./cuttingGroups";
import { useState } from "react";
import { productionApi, type Principal, type ProductionBox, type ProductionOperation, type ProductionTask, type ProductionWorkSession } from "./api";
import { canAct, canSee } from "./navigation";
import { etkCardsChangedNote, etkCardsNote } from "./etkCardSource";
import { PfCardBlocks, isPfOperation, operationName, pfOpsText } from "./PfTaskBlocks";
import { formatDay, formatMoment } from "./format";
import { PageWindow } from "./PageWindow";
import { DowntimeControl } from "./DowntimeControl";
import { requiredNote, requiredOf, taskItemLabel, windowText } from "./productionGraph";
import { hours } from "./ProductionPage";
import { parseDate } from "./ProductionTaskCard";
import { SubmitWorkForm, StartWorkForm, OperationEtk } from "./ProductionWorkForms";

// Очередь оператора (myOpsRender_): операции по дням плана — «Сегодня / Завтра / Начато ранее», факт «сдано X из N»,
// «вместе с», «план истёк». Главное действие карточки — справа вверху, рядом с состоянием (владелец, 12.10.2026: «я не
// вижу старт»): «Начать», у начатой — «Пауза» / «Продолжить» и «Сдать…»; ЭТК — второстепенная кнопка. Начатая — первой.
export function MyQueue({ principal, tasks, cuttingGroups = [], master = false, session, busy, mutate, readOnly = false, onBehalfOf = "", onSubmitted }: {
  principal: Principal;
  tasks: ProductionTask[];
  cuttingGroups?: CuttingGroup[];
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
  const [starting, setStarting] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [etkOpen, setEtkOpen] = useState("");
  const now = useNow(30_000);
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const weekdays = ["воскресенье", "понедельник", "вторник", "среда", "четверг", "пятница", "суббота"];
  const dayTitle = (date: Date | null, started: boolean) => {
    if (!date) return "Без плана";
    const day = new Date(date.getFullYear(), date.getMonth(), date.getDate());
    const diff = Math.round((day.getTime() - today.getTime()) / 86_400_000);
    const base = `${String(date.getDate()).padStart(2, "0")}.${String(date.getMonth() + 1).padStart(2, "0")}, ${weekdays[date.getDay()]}`;
    return diff === 0 ? `Сегодня · ${base}` : diff === 1 ? `Завтра · ${base}` : diff < 0 ? (started ? `Начато ранее · ${base}` : `Просрочено · план ${base.slice(0, 5)}`) : base;
  };
  const isDone = isDoneCard;
  // Код операции (PRS_TERMINAL_auto) — мастеру и технологу; монтажнику он не нужен (владелец 16.10, erp-screens §1).
  const showCodes = canSee(principal, "production") || canSee(principal, "techcards");
  const isRunning = (task: ProductionTask) => Boolean(session && session.task_id === task.id && session.operation_id === task.operations[0]?.id);
  const renderCard = (task: ProductionTask, last: { title: string | null }) => {
    const operation = task.operations[0];
    if (!operation) return null;
    // Своя доля: у раздробленной операции у монтажника свои штуки и своё время.
    const share = operation.my_share;
    const plannedStart = share?.planned_start ?? operation.planned_start;
    const plannedFinish = share?.planned_finish ?? operation.planned_finish;
    const startAt = parseDate(plannedStart);
    const finishAt = parseDate(plannedFinish);
    const processed = Number(operation.fact?.processed ?? 0);
    const running = isRunning(task) ? session : null;
    const title = dayTitle(startAt, Boolean(running) || processed > 0 || Boolean(share?.started_at));
    const header = title !== last.title ? <div className="mo-day">{title}</div> : null;
    last.title = title;
    const done = isDone(task);
    const late = Boolean(finishAt && finishAt < now && !done);
    const key = `${task.id}:${operation.id}`;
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
    const begun = parseDate(running?.started_at ?? share?.started_at);
    const early = !done && begun && startAt ? startAt.getTime() - begun.getTime() : 0;
    const handed = handedText(task, operation);
    const factParts = [
      share?.started_at ? `взял ${formatMoment(share.started_at)}` : "",
      share?.finished_at ? `закончил ${formatMoment(share.finished_at)}` : "",
    ].filter(Boolean);
    const stateId = `mo-state-${key}`;
    // Версия шаблона (владелец 17.10): откуда карточки операций ЭТК сейчас и не поменялись ли после первого «Начать».
    const cardNote = etkCardsNote(operation.etk_cards?.live ?? []);
    const cardChanged = etkCardsChangedNote(operation.etk_cards);
    // Версия на начале — только с датой: «на начале: по шаблону» без даты ничего не говорит.
    const startedNote = etkCardsNote(operation.etk_cards?.started ?? []);
    // Одна главная кнопка по состоянию (Начать → Сдать…) — первой; «Пауза» и «ЭТК/Инструкция» второстепенные.
    const actions = <>
            {!readOnly && !running && !done && <button className="primary" aria-expanded={starting === key} aria-describedby={blocked && state ? stateId : undefined}
              disabled={Boolean(session) || Boolean(busy) || blocked} title={session ? "Сначала сдайте начатую работу" : blocked ? state?.text : undefined}
              onClick={() => setStarting(starting === key ? "" : key)}>Начать</button>}
            {!readOnly && running && (paused
              ? <button className="primary" disabled={Boolean(busy)} onClick={() => void mutate(running.id, () => productionApi.workAction(running.id, "resume", { ...work, key: stepKey(running, "resume") }))}>Продолжить</button>
              : <button className="primary" aria-haspopup="dialog" onClick={() => setSubmitting(true)}>Сдать…</button>)}
            {!readOnly && running && (paused
              ? <button className="secondary" aria-haspopup="dialog" onClick={() => setSubmitting(true)}>Сдать…</button>
              : <button className="secondary" disabled={Boolean(busy)} onClick={() => void mutate(running.id, () => productionApi.workAction(running.id, "pause", { ...work, key: stepKey(running, "pause") }))}>Пауза</button>)}
            <button className="secondary" aria-haspopup="dialog" onClick={() => setEtkOpen(key)}>{pf ? "Инструкция" : "ЭТК"}</button>
    </>;
    const details = <>
        {!done && <DowntimeControl taskId={task.id} operationId={operation.id} primary={firstOfTask.has(key)} performerId={onBehalfOf || principal.user.id} master={canAct(principal, "production")} readOnly={readOnly} onBehalfOf={onBehalfOf} />}
        {/* «Сдать…» — одно нажатие и окно подтверждения (владелец 22.10), не форма, раскрывающаяся в карточке. */}
        {!readOnly && running && submitting && <PageWindow label="Сдать работу" width={560} close={() => setSubmitting(false)}>
          <div className="panel mo-submit-window">
            <div className="manual-stock-head"><div><h2>Сдать работу</h2><small>{task.number} · {pf ? `ПФ-${operation.position}` : `этап ${operation.position}`} · {stage}</small></div></div>
            <SubmitWorkForm session={running} operation={operation} busy={Boolean(busy)} mutate={mutate} onBehalfOf={onBehalfOf} onCancel={() => setSubmitting(false)}
              onSubmitted={(number, box) => { setSubmitting(false); onSubmitted(number, box); }} />
          </div>
        </PageWindow>}
        {!readOnly && !running && !done && !session && !blocked && starting === key && <StartWorkForm task={task} operation={operation} busy={Boolean(busy)} mutate={mutate} onBehalfOf={onBehalfOf} />}
        {etkOpen === key && <PageWindow label={`${pf ? "Инструкция" : "ЭТК"}: ${stage}`} width={1280} dismissable close={() => setEtkOpen("")}>
          <OperationEtk principal={principal} allowMachineLoad={!readOnly} task={task} operation={operation} title={`${task.number} · ${pf ? `ПФ-${operation.position}` : `этап ${operation.position}`} · ${stage}`} close={() => setEtkOpen("")} />
        </PageWindow>}
    </>;
    return <div key={key}>
      {header}
      <div className={`mo-card${late ? " late" : ""}${done ? " done" : ""}${running ? " run" : ""}`}>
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
        <div className="mo-s">Осталось: {operation.remaining ?? Math.max(0, requiredOf(task, operation) - Number(operation.fact?.processed ?? 0))} шт</div>
        <div className="mo-s mo-plan"><span className="mo-window">{startAt ? `план ${windowText(plannedStart, plannedFinish)}` : "время не назначено"}</span>{early >= EARLY_NOTE_MS ? <span className="mo-early tone-info"> — начато раньше на {spanText(early)}</span> : null} {master && <> · <span className="mo-norm" title="Как «Расчётное время» в «Результате» ЭТК: подготовка + время на изделие × штуки. «Время» в шапке ЭТК — на одно действие (один обжим, один рез)">{norm}</span></>}{task.deadline ? ` · срок задания ${formatDay(task.deadline)}` : ""}{operation.mates?.length ? ` · вместе с: ${operation.mates.join(", ")}` : ""}{late ? <> · <b>план истёк</b></> : null}</div>
        {(handed || factParts.length > 0 || (fact && master)) && <div className="mo-fact">{handed}{handed && factParts.length ? " · " : ""}{factParts.join(" · ")}{fact && master ? <> · <span className="mo-tf">факт {clock(fact.actual_seconds)} · норма {clock(fact.norm_seconds)}{fact.percent != null ? ` · ${fact.percent} %` : ""}</span></> : null}</div>}
        {pf && <PfCardBlocks taskId={task.id} operation={operation} onBehalfOf={onBehalfOf} showInputs={!done && !operation.first} />}
        {details}
      </div>
    </div>;
  };
  // Начатая — первой, невыполненное — по дням плана; выполненное свёрнуто ниже, чтобы «Начать» не искали под сделанным.
  const grouped = new Set(cuttingGroups.flatMap((group) => cuttingRows(group).map((row) => `${row.task_id}:${row.operation_id}`)));
  const standalone = tasks.filter((task) => !task.operations.some((operation) => grouped.has(`${task.id}:${operation.id}`)));
  const active = standalone.filter((task) => !isDone(task)).sort((left, right) => Number(isRunning(right)) - Number(isRunning(left)));
  const finished = standalone.filter(isDone);
  // Простой — на задание: полоса с «Закончить простой» — на первой невыполненной карточке задания, на остальных — строка.
  const firstOfTask = new Set(active.filter((task, index) => active.findIndex((other) => other.id === task.id) === index).map((task) => `${task.id}:${task.operations[0]?.id}`));
  const doneGroup = (group: CuttingGroup) => cuttingRows(group).every((row) => row.state === "done");
  const activeGroups = cuttingGroups.filter((group) => !doneGroup(group));
  const finishedGroups = cuttingGroups.filter(doneGroup);
  const renderQueue = (items: ProductionTask[], groups: CuttingGroup[]) => {
    const last = { title: null as string | null };
    const assignments = [
      ...items.map((task) => ({ task, group: null, start: task.operations[0]?.my_share?.planned_start ?? task.operations[0]?.planned_start, running: isRunning(task) })),
      ...groups.map((group) => ({ task: null, group, start: group.planned_start, running: Boolean(group.session) })),
    ].sort((left, right) => Number(right.running) - Number(left.running)
      || (parseDate(left.start)?.getTime() ?? Infinity) - (parseDate(right.start)?.getTime() ?? Infinity));
    return assignments.map(({ task, group }) => {
      if (task) return renderCard(task, last);
      if (!group) return null;
      const title = dayTitle(parseDate(group.planned_start), Boolean(group.session));
      const header = title !== last.title ? <div className="mo-day">{title}</div> : null;
      last.title = title;
      return <div key={`group:${group.id}`}>{header}<CuttingGroupCard group={group} readOnly={readOnly} master={master}
        mutate={mutate} onBehalfOf={onBehalfOf} performerId={onBehalfOf || principal.user.id} busy={Boolean(busy)} activeSession={session} canRefreshEtk={canAct(principal, "production")}
        renderInstruction={(row, close) => <OperationEtk key={row.id} principal={principal} allowMachineLoad={!readOnly} task={{ id: row.task_id }} operation={{ id: row.operation_id }} title={`${row.item} · ${row.name}`} close={close} />} /></div>;
    });
  };
  const finishedCount = finished.length + finishedGroups.length;
  return <div className="my-queue">
    {renderQueue(active, activeGroups)}
    {!active.length && !activeGroups.length && finishedCount > 0 && <div className="empty">Невыполненных операций нет — все назначенные сданы.</div>}
    {finishedCount > 0 && <details className="mo-finished"><summary>Выполнено · {finishedCount}</summary>
      <div className="my-queue">{renderQueue(finished, finishedGroups)}</div>
    </details>}
  </div>;
}

// Ключ повтора действия по сессии: двойной клик по той же кнопке в том же состоянии — один и тот же ключ, сервер не
// делает действие второй раз; после паузы и продолжения состояние другое — и ключ новый.
export function stepKey(session: ProductionWorkSession, action: string): string {
  return `${session.id}:${action}:${session.pause_seconds}:${session.pause_started_at ?? ""}`;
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
  return `сдано ${good} из ${required}${defect ? ` · брак ${defect}` : ""}${operation.state ? ` · ${operation.state}` : ""}`;
}

/** Строка состояния карточки рядом с главной кнопкой. Готово — сколько штук можно начать (не больше своего остатка). */
function cardState(operation: ProductionOperation, running: ProductionWorkSession | null, done: boolean, now: Date): { text: string; tone: string } | null {
  if (running) {
    const since = formatMoment(running.started_at);
    const sameDay = since.slice(0, 5) === formatMoment(now.toISOString()).slice(0, 5);
    const worked = clock(workedSeconds(running, now));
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
