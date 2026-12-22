import { useNow, clock, workedSeconds } from "./productionTime";
import { CuttingGroupCard } from "./CuttingGroupCard";
import { cuttingKindTitle, cuttingLook, cuttingRows, type CuttingGroup, type CuttingKind } from "./cuttingGroups";
import { Fragment, useEffect, useRef, useState, type ReactNode } from "react";
import { ApiError, failureText, productionApi, type Principal, type ProductionBox, type ProductionOperation, type ProductionTask, type ProductionWorkSession } from "./api";
import { canAct, canSee, setUrlParam, urlParam } from "./navigation";
import { etkCardsChangedNote, etkCardsNote } from "./etkCardSource";
import { MyRework, PfCardBlocks, isPfOperation, operationName, pfOpsText } from "./PfTaskBlocks";
import { formatDay, formatMoment } from "./format";
import { PageWindow } from "./PageWindow";
import { useNarrow } from "./EtkSheetShell";
import { DowntimeControl, StopDowntimeButton } from "./DowntimeControl";
import { useOpenDowntimes, type Downtime } from "./downtimeApi";
import { isFirst, requiredNote, requiredOf, taskItemLabel, windowText } from "./productionGraph";
import { lastHandedAt } from "./taskCardApi";
import { hours, stepKey } from "./productionShared";
import { parseServerTime, serverDay } from "./serverTime";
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

/** День цеха «2026-12-09». Заголовки дней очереди («Сегодня», «Завтра · 09.12, среда») — по календарю цеха (Москва), а не
 *  по часам смотрящего: у владельца в Берлине после 22:00 «Сегодня» то же, что у монтажника в цехе. Только дата — тот же
 *  календарный день, без поясов. */
export function shopDay(value: string | Date | null | undefined): string | null {
  if (!value) return null;
  if (typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value.trim())) return value.trim();
  return serverDay(value) || null;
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

type QueueEntry = { key: string; title: string; day: number; part: number; rank: number; start: number; order?: string; position?: number; render: () => ReactNode };

/** Порядок очереди: день (начатая — первой), в дне — что можно начать, затем по плановому началу; при равенстве — по
 *  заданию (`order` — номер ПЗ) и месту операции в нём (`position`: ПФ 4, 5, 6, 7 по порядку, обход 17.12 MYOPS-16), в
 *  последнюю очередь — по ключу карточки, чтобы одинаковые не менялись местами от перечитывания к перечитыванию. */
export function orderQueue<T extends Pick<QueueEntry, "day" | "part" | "rank" | "start"> & { key?: string; order?: string; position?: number }>(entries: T[]): T[] {
  return [...entries].sort((left, right) => left.day - right.day || left.part - right.part || left.rank - right.rank || left.start - right.start
    || (left.order ?? "").localeCompare(right.order ?? "", "ru", { numeric: true }) || (left.position ?? 0) - (right.position ?? 0)
    || (left.key ?? "").localeCompare(right.key ?? ""));
}

/** Окно плана нулевой длины (норма операции не задана — «время: нет в карте»): «план истёк» сразу после назначения
 *  неправда (обход 17.12, MYOPS-18). */
export function zeroWindow(start: string | null | undefined, finish: string | null | undefined): boolean {
  const from = parseServerTime(start ?? null), to = parseServerTime(finish ?? null);
  return Boolean(from && to && to.getTime() <= from.getTime());
}

// Очередь оператора (редизайн 10.12, макет «Мои задания на планшете»): сверху полоса «Сейчас» — начатая работа или та,
// что идёт следующей, крупно «осталось N шт» и ОДНА главная кнопка («Начать» → «Сдать…»); ниже — плотная таблица «Дальше»:
// строка — одна работа, одно значение в колонке, одно действие в строке. Нажатие на строку открывает ЭТК с подробностями
// (план, срок задания, «вместе с», версия шаблона — то, что раньше стояло строками в карточке). Выполненное свёрнуто.
export function MyQueue({ principal, tasks, cuttingGroups = [], returnedBoxes = [], onShowBox, master = false, session, busy, mutate, readOnly = false, onBehalfOf = "", onSubmitted }: {
  principal: Principal;
  tasks: ProductionTask[];
  cuttingGroups?: CuttingGroup[];
  /** Коробки, возвращённые ОТК: отметка в строке их операции (исправляют в панели «Коробки на исправление» вверху). */
  returnedBoxes?: ProductionBox[];
  /** Показать коробку в панели «Коробки на исправление» (отметка в строке — кнопка). */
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
  // Окно «Начать работу» (коробок несколько), «Сдать работу» и ЭТК — по ключу работы; ни одно не открывается само после
  // отмены, сдачи или работы, законченной в другом месте.
  const [starting, setStarting] = useState("");
  const [submitting, setSubmitting] = useState("");
  const [etkOpen, setEtkOpen] = useState("");
  // Телефон (макет 05): в нижней строке окна ЭТК одна главная кнопка, «Простой…» — в «⋯» шапки окна.
  const phone = useNarrow(701);
  const [groupOpen, setGroupOpen] = useState("");
  // Отказ «Начать» (коробки не загрузились) — у той работы, которую начинали, а не в полосе чужой работы.
  const [startError, setStartError] = useState<{ key: string; text: string } | null>(null);
  // Ключ повтора «Начать» — один на работу и исполнителя, пока сервер не ответил определённо: повтор после обрыва
  // связи возвращает уже начатую работу, а не «Сначала завершите текущую работу».
  const startKeys = useRef<Record<string, string>>({});
  // Окно «Простой» из строки действий окна ЭТК: ЭТК закрывается, окно простоя — своё (не окно на окне).
  const [downtimeFor, setDowntimeFor] = useState("");
  // Esc / «×» окна «Сдать работу»: форма сама решает — закрыть или спросить «Закрыть без сдачи?».
  const [closeAsk, setCloseAsk] = useState(0);
  const now = useNow(30_000);
  const today = shopDay(now) ?? "";
  const isDone = isDoneCard;
  const { items: downtimes } = useOpenDowntimes();
  // Код операции (PRS_TERMINAL_auto) — мастеру и технологу; монтажнику он не нужен (владелец 16.10, erp-screens §1).
  const showCodes = canSee(principal, "production") || canSee(principal, "techcards");
  const isRunning = (task: ProductionTask) => Boolean(session && session.task_id === task.id && session.operation_id === task.operations[0]?.id);
  const performerId = onBehalfOf || principal.user.id;
  const work = { onBehalfOf };
  // Группа идёт у этого исполнителя: его начатая работа — эта группа (у чужой сессии группы «Начать» нет — она ждёт).
  const runsGroup = (group: CuttingGroup) => Boolean(group.session && (session?.cutting_group_id === group.id || group.session.operator_id === performerId));
  const grouped = new Set(cuttingGroups.flatMap((group) => cuttingRows(group).map((row) => `${row.task_id}:${row.operation_id}`)));
  const standalone = tasks.filter((task) => !task.operations.some((operation) => grouped.has(`${task.id}:${operation.id}`)));
  const keyOf = (task: ProductionTask) => `${task.id}:${task.operations[0]?.id}`;
  const taskByKey = new Map(standalone.map((task) => [keyOf(task), task]));
  // `&operation=` (кнопка работы на главной): окно этой работы или её группы резки один раз; чужой или неизвестный номер —
  // очередь как есть (как и группа, что уже стоит в «Сейчас»).
  const linked = useRef(urlParam("operation"));
  useEffect(() => {
    if (!linked.current || !(tasks.length + cuttingGroups.length)) return;
    const task = tasks.find((item) => item.operations[0]?.id === linked.current);
    const group = cuttingGroups.find((item) => cuttingRows(item).some((row) => row.operation_id === linked.current));
    linked.current = "";
    setUrlParam("operation", null);
    if (group) { if (nowEntry?.group?.id !== group.id) setGroupOpen(group.id); } else if (task) setEtkOpen(keyOf(task));
  }, [tasks, cuttingGroups]); // eslint-disable-line react-hooks/exhaustive-deps
  const downtimeOf = (task: ProductionTask) => downtimes?.find((item) => item.task_id === task.id) ?? null;

  /** Всё, что нужно строке, полосе и окну одной работы. */
  const jobOf = (task: ProductionTask) => {
    const operation = task.operations[0];
    const share = operation.my_share;
    const plannedStart = share?.planned_start ?? operation.planned_start;
    const plannedFinish = share?.planned_finish ?? operation.planned_finish;
    const running = isRunning(task) ? session : null;
    const done = isDone(task);
    const finishAt = parseServerTime(plannedFinish);
    const noNorm = zeroWindow(plannedStart, plannedFinish);
    const pf = isPfOperation(operation);
    // Ждёт этап-вход, а коробок нет: «Начать» нет, причина в колонке «Состояние» (владелец 16.10).
    const blocked = !operation.first && (operation.readiness?.state === "waiting_stage" || operation.readiness?.state === "waiting_master");
    const left = operation.remaining !== undefined && Number.isFinite(Number(operation.remaining))
      ? Number(operation.remaining) : Math.max(0, requiredOf(task, operation) - Number(operation.fact?.processed ?? 0));
    return {
      task, operation, key: keyOf(task), share, plannedStart, plannedFinish, running, done, pf, blocked, left, noNorm,
      startAt: parseServerTime(plannedStart), late: Boolean(finishAt && finishAt < now && !done && !noNorm),
      stage: operationName(operation), state: cardState(operation, running, done, now),
      canStart: !readOnly && !running && !done && !session && !blocked,
      back: returnedBoxes.filter((box) => box.task_id === task.id && box.operation_id === operation.id),
      // Номер ПФ уже в названии («ПФ 4 · Кабель…»): в заголовках окон его не повторять.
      where: `${task.number} · ${pf ? operationName(operation) : `этап ${operation.position} · ${operationName(operation)}`}`,
    };
  };
  type Job = ReturnType<typeof jobOf>;

  // «Начать» — одно нажатие (макет 01): одна готовая коробка на каждый вход (или первая операция без выданных партий)
  // — работа начинается сразу; коробок несколько или есть партии комплекта — окно «Начать работу» с выбором.
  function startWith(job: Job, inputs: string[]) {
    const { task, operation } = job;
    const slot = `${performerId}|${job.key}`;
    startKeys.current[slot] ??= crypto.randomUUID();
    const key = startKeys.current[slot];
    return mutate(job.key, async () => {
      try {
        const result = await productionApi.startWork(task.id, operation.id, inputs, [], { ...work, key });
        delete startKeys.current[slot];
        return result;
      } catch (reason) {
        // Сервер ответил (отказ) — следующий «Начать» новый; обрыв связи — повтор тем же ключом.
        if (reason instanceof ApiError) delete startKeys.current[slot];
        // Окно ЭТК остаётся открытым после «Начать»: отказ показываем в его строке действий, а не только за затемнением.
        if (etkOpen === job.key) setStartError({ key: job.key, text: failureText(reason, "Работа не начата") });
        throw reason;
      }
    });
  }
  /** true — открылось окно выбора коробок (тогда ЭТК закрывают: окно на окне не бывает); false — работа началась или отказ. */
  async function start(job: Job): Promise<boolean> {
    const { task, operation } = job;
    setStartError(null);
    const chips = operation.readiness?.boxes ?? [];
    const single = chips.length > 0 && new Set(chips.map((box) => box.operation_position)).size === chips.length;
    const first = isFirst(operation);
    if (!first && single) {
      await startWith(job, chips.map((box) => box.number ?? ""));
      return false;
    }
    if (first) {
      try {
        const inputs = await productionApi.inputs(task.id, operation.id, onBehalfOf);
        if (!inputs.materials.length) {
          await startWith(job, []);
          return false;
        }
      } catch (reason) {
        setStartError({ key: job.key, text: failureText(reason, "Коробки не загружены") });
        return false;
      }
    }
    setStarting(job.key);
    return true;
  }

  /** Подробности работы — в окне ЭТК, над картой (то, что раньше было строками карточки). */
  const facts = (job: Job) => {
    const { task, operation, share, running, done, pf } = job;
    const own = ownPieces(task, operation);
    const norm = cardNorm(task, operation);
    const fact = operation.time_fact;
    const begun = parseServerTime(running?.started_at ?? share?.started_at);
    const early = !done && begun && job.startAt ? job.startAt.getTime() - begun.getTime() : 0;
    const handed = handedText(task, operation);
    const factParts = [
      share?.started_at ? `взял ${formatMoment(instant(share.started_at))}` : "",
      share?.finished_at ? `закончил ${formatMoment(instant(share.finished_at))}` : "",
    ].filter(Boolean);
    // Версия шаблона (владелец 17.10): откуда карточки операций ЭТК сейчас и не поменялись ли после первого «Начать».
    const cardNote = etkCardsNote(operation.etk_cards?.live ?? []);
    const cardChanged = etkCardsChangedNote(operation.etk_cards);
    const startedNote = etkCardsNote(operation.etk_cards?.started ?? []);
    return <div className="mo-job-facts">
      <div className="mo-s">{task.number} · {pf ? `ПФ ${operation.position}` : `этап ${operation.position}`} · <b>{taskItemLabel(task)}</b> × {task.quantity}{requiredNote(task, operation)}{task.name ? ` · ${task.name}` : ""}{own != null ? <> · <b className="mo-own">ваша доля {own} из {task.quantity}</b></> : null}</div>
      {(cardChanged || cardNote || (pf && pfOpsText(operation)) || (showCodes && !pf && operation.code)) && <div className="mo-s">
        {cardChanged && <span className="mo-state tone-warn">{cardChanged} </span>}
        {pf ? <small className="op-code">{pfOpsText(operation)}</small> : showCodes && operation.code && <small className="op-code">{operation.code}</small>}
        {cardNote && <small className="op-code">{cardNote}{cardChanged && /\d/.test(startedNote) ? ` · на начале: ${startedNote}` : ""}</small>}
      </div>}
      {!pf && operation.description && !operation.description.startsWith(operation.stage || job.stage) && <div className="mo-d">{operation.description}</div>}
      <div className="mo-s mo-plan"><span className="mo-window">{job.startAt ? `план ${windowText(instant(job.plannedStart), instant(job.plannedFinish))}` : "время не назначено"}</span>{early >= EARLY_NOTE_MS ? <span className="mo-early tone-info"> — начато раньше на {spanText(early)}</span> : null} {master && <> · <span className="mo-norm" title="Как «Расчётное время» в «Результате» ЭТК: подготовка + время на изделие × штуки. «Время» в шапке ЭТК — на одно действие (один обжим, один рез)">{norm}</span></>}{task.deadline ? ` · срок задания ${formatDay(task.deadline)}` : ""}{operation.mates?.length ? ` · вместе с: ${operation.mates.join(", ")}` : ""}{job.late ? <> · <b>план истёк</b></> : null}</div>
      {(handed || factParts.length > 0 || (fact && master)) && <div className="mo-fact">{handed}{handed && factParts.length ? " · " : ""}{factParts.join(" · ")}{fact && master ? <> · <span className="mo-tf">факт {clock(fact.actual_seconds)} · норма {clock(fact.norm_seconds)}{fact.percent != null ? ` · ${fact.percent} %` : ""}</span></> : null}</div>}
      {pf && <PfCardBlocks taskId={task.id} operation={operation} onBehalfOf={onBehalfOf} showInputs={!done && !operation.first} />}
    </div>;
  };

  /** Полоса «Сейчас»: работа крупно, «осталось N шт», одна главная кнопка и под ней «Пауза», «ЭТК», «Простой…». */
  const renderNow = (job: Job, day: string) => {
    const { task, operation, running } = job;
    const paused = running?.status === "Пауза";
    const stopped = downtimeOf(task);
    const own = ownPieces(task, operation);
    const good = Number(operation.fact?.good ?? 0) || 0;
    const scrap = Number(operation.fact?.defect ?? 0) || 0;
    // «из 97»: сколько этап может сдать, если брак выше не вернётся (то же число, от которого сервер считает «осталось»).
    const reachable = reachableOf(task, operation);
    const losses = operation.readiness?.losses ?? "";
    const boxes = running?.input_boxes ?? [];
    const since = running ? formatMoment(instant(running.started_at)) : "";
    const worked = running ? clock(workedSeconds(sessionAt(running), now)) : "";
    const clockSince = (value: string) => {
      const moment = formatMoment(instant(value));
      return moment.slice(0, 5) === formatMoment(now.toISOString()).slice(0, 5) ? moment.slice(6) : moment;
    };
    // Идёт простой — полоса говорит «Простой», а не «Сейчас в работе»; главная кнопка — «Закончить простой» (одно состояние — одно слово).
    const canStopDowntime = Boolean(stopped && !readOnly && (canAct(principal, "production") || stopped.operator_id === performerId));
    const kicker = stopped ? `Простой · ${stopped.reason_name} · с ${clockSince(stopped.started_at)}`
      : running ? (paused ? `Пауза · ${worked}` : `Сейчас в работе · с ${since.slice(0, 5) === formatMoment(now.toISOString()).slice(0, 5) ? since.slice(6) : since} · ${worked}`)
      : job.done ? "Выполнено" : `Следующая работа · ${day}`;
    const submitButton = (className: string) => <button className={className} aria-haspopup="dialog" onClick={() => setSubmitting(running?.id ?? "")}>Сдать…</button>;
    const resumeButton = (className: string) => running && <button className={className} disabled={Boolean(busy)} onClick={() => void mutate(running.id, () => productionApi.workAction(running.id, "resume", { ...work, key: stepKey(running, "resume") }))}>Продолжить</button>;
    const primary = readOnly ? null
      : canStopDowntime && stopped ? <StopDowntimeButton downtime={stopped} onBehalfOf={onBehalfOf} />
      : running ? (paused ? resumeButton("primary mo-now-go") : submitButton("primary mo-now-go"))
      : job.canStart ? <button className="primary mo-now-go" disabled={Boolean(busy)} onClick={() => void start(job)}>Начать</button>
      : null;
    // Пока простой открыт, прежняя главная кнопка («Сдать…», «Продолжить», «Начать») встаёт рядом второй.
    const demoted = canStopDowntime && !readOnly;
    return <section className={`mo-now${running ? " run" : ""}${paused ? " paused" : ""}${stopped ? " stopped" : ""}`} aria-label="Сейчас">
      <div className="mo-now-main">
        <div className="mo-now-kicker" role="status">{kicker}</div>
        <h2 className="mo-now-title"><button type="button" className="link-button mo-instruction-title" aria-haspopup="dialog" onClick={() => setEtkOpen(job.key)}>{job.stage}</button></h2>
        <div className="mo-now-sub"><b>{taskItemLabel(task)}</b>{task.name ? ` · ${task.name}` : ""} · {task.number}, {job.pf ? `ПФ ${operation.position}` : `этап ${operation.position}`}{requiredNote(task, operation)}</div>
        <dl className="mo-now-facts">
          <div><dt>{own != null ? "Осталось сделать" : "Осталось по этапу"}</dt><dd className="mo-now-big">{job.left}{" "}шт</dd></div>
          {/* «Осталось» = нужно − (годные + брак): брак показан отдельно, чтобы числа сходились. */}
          {own != null
            ? <div><dt>Сдано вами (годные и брак)</dt><dd className="mo-now-mid">{ownHanded(operation)} из {own}</dd></div>
            : <div><dt>Сдано годных</dt><dd className="mo-now-mid">{good} из {reachable}</dd></div>}
          {own == null && scrap > 0 && <div><dt>Брак</dt><dd className="mo-now-mid tone-warn">{scrap} шт</dd></div>}
          {boxes.length > 0 && <div><dt>{boxes.length > 1 ? "Коробки" : "Коробка"}</dt><dd className="mo-now-box">{boxes.join(", ")}</dd></div>}
          {!running && job.state && <div><dt>Состояние</dt><dd className={`mo-now-state ${job.state.tone}`}>{job.state.text}</dd></div>}
        </dl>
        {losses && <div className="mo-now-loss tone-warn" role="note">{losses}</div>}
        {job.back.map((box) => <button type="button" key={box.id} className="mo-returned" onClick={() => onShowBox?.(box.id)}>Коробку {box.number} вернули с ОТК{box.return_reason ? `: ${box.return_reason}` : ""} — показать в «Коробки на исправление» ↑</button>)}
        {stopped && <DowntimeControl hideStop={canStopDowntime} taskId={task.id} operationId={operation.id} primary performerId={performerId} master={canAct(principal, "production")} readOnly={readOnly} onBehalfOf={onBehalfOf} />}
        {startError?.key === job.key && <div className="error-banner" role="alert">{startError.text}</div>}
      </div>
      <div className="mo-now-actions">
        {primary}
        <div className="mo-now-pair">
          {demoted && (running ? (paused ? resumeButton("secondary") : submitButton("secondary")) : job.canStart && <button className="secondary" disabled={Boolean(busy)} onClick={() => void start(job)}>Начать</button>)}
          {!readOnly && running && (paused
            ? submitButton("secondary")
            : <button className="secondary" disabled={Boolean(busy)} onClick={() => void mutate(running.id, () => productionApi.workAction(running.id, "pause", { ...work, key: stepKey(running, "pause") }))}>Пауза</button>)}
          <button className="secondary" aria-haspopup="dialog" onClick={() => setEtkOpen(job.key)}>{job.pf ? "Инструкция" : "ЭТК"}</button>
        </div>
        {!stopped && !job.done && <DowntimeControl windowed title={job.where} taskId={task.id} operationId={operation.id} performerId={performerId} master={canAct(principal, "production")} readOnly={readOnly} onBehalfOf={onBehalfOf} />}
      </div>
    </section>;
  };

  const renderGroup = (group: CuttingGroup, now = false) => <CuttingGroupCard group={group} readOnly={readOnly} master={master} now={now}
    mutate={mutate} onBehalfOf={onBehalfOf} performerId={performerId} busy={Boolean(busy)} activeSession={session} canRefreshEtk={canAct(principal, "production")}
    renderInstruction={(row, close) => <OperationEtk key={row.id} principal={principal} allowMachineLoad={!readOnly} task={{ id: row.task_id }} operation={{ id: row.operation_id }} title={`${row.item} · ${row.name}`} close={close} />} />;

  // «Сейчас в работе» — первой, невыполненное — по дням плана, в дне сначала то, что можно начать.
  const active = standalone.filter((task) => !isDone(task));
  const finished = standalone.filter(isDone);
  const doneGroup = (group: CuttingGroup) => cuttingRows(group).every((row) => row.state === "done");
  const activeGroups = cuttingGroups.filter((group) => !doneGroup(group));
  const finishedGroups = cuttingGroups.filter(doneGroup);
  const planOf = (task: ProductionTask) => task.operations[0]?.my_share?.planned_start ?? task.operations[0]?.planned_start;
  const entry = (start: string | null | undefined, running: boolean, started: boolean, rank: number) => ({
    ...queueDay(start, { running, started, today }), rank, start: parseServerTime(start)?.getTime() ?? Infinity,
  });
  type Entry = QueueEntry & { task?: ProductionTask; group?: CuttingGroup };
  const activeEntries: Entry[] = orderQueue<Entry>([
    ...active.map((task) => {
      const operation = task.operations[0];
      const started = Number(operation?.fact?.processed ?? 0) > 0 || Boolean(operation?.my_share?.started_at);
      return { key: keyOf(task), task, order: task.number, position: operation?.position, ...entry(planOf(task), isRunning(task), started, startRank(operation)), render: () => null };
    }),
    ...activeGroups.map((group) => ({
      // Начата: идёт (в том числе у другого оператора) или уже что-то сдано — прошлый день тогда «Начато ранее», не «Просрочено».
      key: `group:${group.id}`, group, order: group.number, ...entry(group.planned_start, runsGroup(group), Boolean(group.session) || cuttingRows(group).some((row) => Number(row.good || 0) > 0),
        group.session || group.partial_view ? 1 : 0),
      render: () => null,
    })),
  ]);
  // В полосе «Сейчас»: начатая работа; иначе работа с моим открытым простоем (полоса жёлтая, «Закончить простой» в ней);
  // иначе первая, которую можно начать; иначе первая в очереди.
  const startable = (item: Entry) => item.task ? jobOf(item.task).canStart : Boolean(item.group && !item.group.session && !item.group.partial_view && !session && !readOnly);
  // Простой группы резки, начатый до «Начать», записан на задания её КБ: сначала ищем группу по операции простоя — иначе
  // «Сейчас» уходило к чужому ПФ того же задания (OP-GROUP, #1468). Затем — простой своей работы по заданию, как прежде.
  const myDowntimes = (downtimes ?? []).filter((down) => down.operator_id === performerId);
  const nowEntry = activeEntries.find((item) => item.title === NOW_RUNNING)
    ?? activeEntries.find((item) => item.group && myDowntimes.some((down) => isGroupDowntime(down, item.group as CuttingGroup)))
    ?? activeEntries.find((item) => item.task && myDowntimes.some((down) => down.task_id === item.task?.id))
    ?? activeEntries.find(startable) ?? activeEntries[0];
  const nextEntries = activeEntries.filter((item) => item !== nowEntry);
  // Выполненное — по времени сдачи (факт «закончил»), сданное позже — ниже; без факта — по плану.
  const finishedEntries: Entry[] = orderQueue<Entry>([
    ...finished.map((task) => ({ key: keyOf(task), task, order: task.number, position: task.operations[0]?.position,
      ...entry(planOf(task), false, true, 0), day: 0, part: 0,
      start: parseServerTime(task.operations[0]?.my_share?.finished_at ?? lastHandedAt(task.operations[0]) ?? null)?.getTime() ?? parseServerTime(planOf(task))?.getTime() ?? Infinity, render: () => null })),
    ...finishedGroups.map((group) => ({ key: `group:${group.id}`, group, order: group.number, ...entry(group.planned_start, false, true, 0), day: 0, part: 0, render: () => null })),
  ]);

  /** Строка «Дальше»: план · операция · КБ · осталось · состояние · одно действие. Нажатие на строку — ЭТК (группа — её
   *  карточка). Строка «Выполнено»: когда сдано (факт, «дд.мм чч:мм») · операция · КБ · сдано годных · брак. */
  const renderRow = (item: Entry, finishedTable: boolean) => {
    if (item.group) {
      const group = item.group;
      const rows = cuttingRows(group);
      const left = group.progress ? Math.max(0, group.progress.pieces_total - group.progress.pieces_done) : rows.reduce((sum, row) => sum + Math.max(0, Number(row.operation_quantity) - Number(row.good) - Number(row.defects)), 0);
      const done = doneGroup(group);
      const noNorm = zeroWindow(group.planned_start, group.planned_finish);
      const late = !done && !noNorm && Boolean(parseServerTime(group.planned_finish ?? null) && (parseServerTime(group.planned_finish ?? null) as Date) < now);
      const state = done ? { text: "выполнена", tone: "tone-neutral" } : group.session
        ? { text: runsGroup(group) ? (group.session.status === "Пауза" ? "простой" : "в работе") : `ведёт ${group.session.operator_name || "другой сотрудник"}`, tone: runsGroup(group) ? "tone-ok" : "tone-warn" }
        : group.partial_view ? { text: "видна часть группы", tone: "tone-warn" } : { text: "можно начать", tone: session ? "tone-neutral" : "tone-ok" };
      const open = () => setGroupOpen(group.id);
      const title = <td className="mo-col-op"><button type="button" className="link-button" aria-haspopup="dialog" onClick={(event) => { event.stopPropagation(); open(); }}>{cuttingTitle(group)}</button></td>;
      if (finishedTable) {
        const sum = (field: "good" | "defects") => rows.reduce((total, row) => total + (Number(row[field]) || 0), 0);
        return <tr key={item.key} className="mo-row done" onClick={open}>
          <td className="mo-col-time">—</td>{title}<td className="mo-col-kb">{group.project}</td>
          <td className="mo-col-qty" data-label="Сдано годных, шт">{sum("good")}</td><td className="mo-col-qty" data-label="Брак, шт">{sum("defects") || "—"}</td>
        </tr>;
      }
      return <tr key={item.key} className={`mo-row${late ? " late" : ""}${done ? " done" : ""}`} onClick={open}>
        <td className="mo-col-time">{clockOf(group.planned_start)}{noNorm && <small className="mo-no-norm">норма не задана</small>}</td>
        {title}
        <td className="mo-col-kb">{group.project}</td>
        <td className="mo-col-qty" data-label="Осталось, шт">{done ? "—" : left}</td>
        <td className={`mo-col-state ${state.tone}`}><span className="mo-state-text">{state.text}</span></td>
        <td className="mo-col-act">{startable(item) && <button type="button" className="secondary" disabled={Boolean(busy)} onClick={(event) => {
          event.stopPropagation();
          void mutate(group.id, () => productionApi.startCuttingGroup(group.id, group.version, { onBehalfOf, key: `cut:${group.id}:${group.version}:start` }));
        }}>Начать</button>}</td>
      </tr>;
    }
    const job = jobOf(item.task as ProductionTask);
    const stopped = downtimeOf(job.task);
    const open = () => setEtkOpen(job.key);
    const title = <td className="mo-col-op"><button type="button" className="link-button" aria-haspopup="dialog" onClick={(event) => { event.stopPropagation(); open(); }}>{job.stage}</button></td>;
    if (finishedTable) {
      const defect = Number(job.operation.fact?.defect ?? 0) || 0;
      // Время — факт «закончил» доли, с датой (обход 17.12, MYOPS-17: показывалось начало плана 08.12 без даты).
      return <tr key={item.key} className="mo-row done" onClick={open}>
        <td className="mo-col-time">{momentOf(job.share?.finished_at ?? lastHandedAt(job.operation))}</td>{title}<td className="mo-col-kb">{taskItemLabel(job.task)}</td>
        <td className="mo-col-qty" data-label="Сдано годных, шт">{Number(job.operation.fact?.good ?? 0) || 0}</td><td className="mo-col-qty" data-label="Брак, шт">{defect || "—"}</td>
      </tr>;
    }
    const stateText = stopped ? `простой: ${stopped.reason_name.toLowerCase()}` : job.state?.text ?? "";
    return <tr key={item.key} className={`mo-row${job.late ? " late" : ""}${job.done ? " done" : ""}${job.blocked ? " waiting" : ""}${job.back.length ? " returned" : ""}`} onClick={open}>
      <td className="mo-col-time">{clockOf(job.plannedStart)}{job.noNorm && <small className="mo-no-norm">норма не задана</small>}</td>
      {title}
      <td className="mo-col-kb">{taskItemLabel(job.task)}</td>
      <td className="mo-col-qty" data-label="Осталось, шт">{job.done ? "—" : job.left}</td>
      {/* Пока идёт другая работа, «можно начать» не зелёное: начать сейчас нельзя (причина — над таблицей). Длинная
          причина — не больше двух строк, целиком — в подсказке и в окне ЭТК (MYOPS-10). */}
      <td className={`mo-col-state ${stopped ? "tone-warn" : session && !job.running && job.state?.tone === "tone-ok" ? "tone-neutral" : job.state?.tone ?? ""}`}>
        <span className="mo-state-text" title={stateText}>{stateText}</span>
        {startError?.key === job.key && job.key !== nowEntry?.key && <span className="mo-row-error" role="alert">{startError.text}</span>}
        {job.back.map((box) => <button type="button" key={box.id} className="mo-returned-chip" onClick={(event) => { event.stopPropagation(); onShowBox?.(box.id); }}>вернули коробку {box.number} ↑</button>)}
      </td>
      <td className="mo-col-act">{job.canStart && <button type="button" className="secondary" disabled={Boolean(busy)} onClick={(event) => { event.stopPropagation(); void start(job); }}>Начать</button>}</td>
    </tr>;
  };
  const renderTable = (entries: Entry[], label: string, days: boolean) => {
    let last: string | null = null;
    const head = days
      ? <tr><th className="mo-col-time">План</th><th className="mo-col-op">Операция</th><th className="mo-col-kb">КБ</th><th className="mo-col-qty">Осталось, шт</th><th className="mo-col-state">Состояние</th><th className="mo-col-act" aria-label="Действие" /></tr>
      : <tr><th className="mo-col-time mo-col-when">Сдано</th><th className="mo-col-op">Операция</th><th className="mo-col-kb">КБ</th><th className="mo-col-qty">Сдано годных, шт</th><th className="mo-col-qty">Брак, шт</th></tr>;
    return <div className="mo-table-wrap"><table className={`mo-table${days ? "" : " mo-table-done"}`} aria-label={label}>
      <thead>{head}</thead>
      <tbody>{entries.map((item) => {
        const header = days && item.title !== last ? <tr key={`day:${item.key}`} className="mo-day-row"><th colSpan={6} scope="rowgroup" role="heading" aria-level={3} className="mo-day">{item.title}</th></tr> : null;
        last = item.title;
        return <Fragment key={item.key}>{header}{renderRow(item, !days)}</Fragment>;
      })}</tbody>
    </table></div>;
  };
  // Окна — одно на очередь: ЭТК с подробностями, «Начать работу» (выбор коробок), «Сдать работу», карточка группы.
  const etkJob = etkOpen && taskByKey.get(etkOpen) ? jobOf(taskByKey.get(etkOpen) as ProductionTask) : null;
  const downtimeJob = downtimeFor && taskByKey.get(downtimeFor) ? jobOf(taskByKey.get(downtimeFor) as ProductionTask) : null;
  const downtimeButton = etkJob && !readOnly && !etkJob.done && !downtimeOf(etkJob.task) ? <button type="button" className="secondary" aria-haspopup="dialog"
    onClick={() => { setEtkOpen(""); setDowntimeFor(etkJob.key); }}>Простой…</button> : null;
  const startJob = starting && taskByKey.get(starting) ? jobOf(taskByKey.get(starting) as ProductionTask) : null;
  const submitTask = submitting && session?.id === submitting ? standalone.find(isRunning) : undefined;
  const submitJob = submitTask ? jobOf(submitTask) : null;
  const openGroup = groupOpen ? cuttingGroups.find((group) => group.id === groupOpen) : undefined;
  const nowGroup = nowEntry?.group;
  const finishedCount = finishedEntries.length;
  // Доработка — вверху и сразу видна: её задание обычно уже в свёрнутом «Выполнено». Сервер отвечает за спросившего, поэтому
  // в очереди другого сотрудника блока нет (а «Смотреть как сотрудник» спрашивает от его имени). Очередь ещё не пришла
  // (`tasks` пуст) — не спрашиваем: иначе при открытии экрана чтений было бы два.
  return <div className="my-queue">
    {tasks.length > 0 && !onBehalfOf && (!readOnly || Boolean(principal.viewing)) && <MyRework refresh={tasks} readOnly={readOnly} />}
    {nowEntry?.task && renderNow(jobOf(nowEntry.task), nowEntry.title)}
    {nowGroup && renderGroup(nowGroup, true)}
    {nextEntries.length > 0 && <section className="mo-next" aria-label="Дальше">
      <div className="mo-next-head"><h2>Дальше</h2>
        {!readOnly && session && nextEntries.some((item) => item.task ? !jobOf(item.task).blocked : !item.group?.session) && <span className="mo-why">{nextHint(session, cuttingGroups)}</span>}</div>
      {renderTable(nextEntries, "Дальше", true)}
    </section>}
    {/* Идёт работа вне очереди (задание отменили) — её панель вверху страницы; «всё сдано» тогда неправда. */}
    {!activeEntries.length && !(session && !session.cutting_group_id) && finishedCount > 0 && <div className="empty">Невыполненных операций нет — все назначенные сданы.</div>}
    {finishedCount > 0 && <details className="mo-finished"><summary>Выполнено · {finishedCount}</summary>
      {renderTable(finishedEntries, "Выполнено", false)}
    </details>}
    {etkJob && <PageWindow label={`${etkJob.pf ? "Инструкция" : "ЭТК"}: ${etkJob.stage}`} size="table" dismissable close={() => setEtkOpen("")}>
      <OperationEtk principal={principal} allowMachineLoad={!readOnly} task={etkJob.task} operation={etkJob.operation} close={() => setEtkOpen("")} bench
        title={etkJob.stage} menuExtra={downtimeButton}
        subtitle={phone ? `${etkJob.pf ? `ПФ ${etkJob.operation.position}` : `этап ${etkJob.operation.position}`} · ${taskItemLabel(etkJob.task)} · ${etkJob.task.quantity} шт`
          : `${etkJob.task.number} · ${etkJob.pf ? `ПФ ${etkJob.operation.position}` : `этап ${etkJob.operation.position}`} · ${taskItemLabel(etkJob.task)}${etkJob.task.name ? ` · ${etkJob.task.name}` : ""}`}
        footer={<>
          {etkJob.state && <small className={`win-why ${etkJob.state.tone}`}>{etkJob.state.text}</small>}
          {startError?.key === etkJob.key && <small className="win-why tone-danger" role="alert">{startError.text}</small>}
          {!phone && downtimeButton}
          {/* Та же главная кнопка, что в полосе «Сейчас»: окно ЭТК закрывается и открывается следующее — не окно на окне. */}
          {!readOnly && etkJob.running && etkJob.running.status !== "Пауза" && <button type="button" className="primary" aria-haspopup="dialog"
            onClick={() => { const id = etkJob.running?.id ?? ""; setEtkOpen(""); setSubmitting(id); }}>Сдать…</button>}
          {!readOnly && etkJob.running?.status === "Пауза" && <button type="button" className="primary" disabled={Boolean(busy)}
            onClick={() => { const running = etkJob.running as ProductionWorkSession; void mutate(running.id, () => productionApi.workAction(running.id, "resume", { ...work, key: stepKey(running, "resume") })); }}>Продолжить</button>}
          {etkJob.canStart && <button type="button" className="primary" disabled={Boolean(busy)} onClick={() => { void start(etkJob).then((choice) => { if (choice) setEtkOpen(""); }); }}>Начать</button>}
        </>}
        aside={downtimeOf(etkJob.task) ? <DowntimeControl taskId={etkJob.task.id} operationId={etkJob.operation.id} primary performerId={performerId} master={canAct(principal, "production")} readOnly={readOnly} onBehalfOf={onBehalfOf} /> : null}>
        {facts(etkJob)}
      </OperationEtk>
    </PageWindow>}
    {downtimeJob && <DowntimeControl windowed formOpen onFormClose={() => setDowntimeFor("")} title={downtimeJob.where} taskId={downtimeJob.task.id} operationId={downtimeJob.operation.id}
      performerId={performerId} master={canAct(principal, "production")} readOnly={readOnly} onBehalfOf={onBehalfOf} />}
    {/* «Сдать…» — одно нажатие и окно (владелец 22.10), не форма, раскрывающаяся в карточке. */}
    {!readOnly && submitJob?.running && <PageWindow label="Сдать работу" size="s" initialFocus='input[name="good"]' close={() => setCloseAsk((count) => count + 1)}>
      <div className="panel mo-submit-window">
        <div className="manual-stock-head"><div><h2>Сдать работу</h2><small>{submitJob.where}</small></div>
          <button type="button" className="win-x" aria-label="Закрыть" onClick={() => setCloseAsk((count) => count + 1)}>×</button></div>
        <SubmitWorkForm session={submitJob.running} operation={submitJob.operation} busy={Boolean(busy)} mutate={mutate} onBehalfOf={onBehalfOf} onCancel={() => setSubmitting("")} closeAsk={closeAsk}
          onSubmitted={(number, box) => { setSubmitting(""); onSubmitted(number, box); }} />
      </div>
    </PageWindow>}
    {!readOnly && startJob && startJob.canStart && <PageWindow label="Начать работу" size="s" close={() => { if (!busy) setStarting(""); }}>
      <div className="panel mo-start-window">
        <div className="manual-stock-head"><div><h2>Начать работу</h2><small>{startJob.where}</small></div>
          <button type="button" className="win-x" aria-label="Закрыть" onClick={() => { if (!busy) setStarting(""); }}>×</button></div>
        <StartWorkForm task={startJob.task} operation={startJob.operation} busy={Boolean(busy)} mutate={mutate} onBehalfOf={onBehalfOf} onStarted={() => setStarting("")} onCancel={() => setStarting("")} />
      </div>
    </PageWindow>}
    {/* Окно группы — как окно ЭТК: заголовок и × в шапке (обход 17.12, MYOPS-12: закрывалось только Esc и щелчком мимо). */}
    {openGroup && <PageWindow label={cuttingTitle(openGroup)} size="table" dismissable close={() => setGroupOpen("")}>
      <div className="panel mo-group-window">
        <div className="manual-stock-head"><div><h2>{cuttingTitle(openGroup)}</h2><small>{openGroup.project}{openGroup.site ? ` · ${openGroup.site}` : ""}{openGroup.planned_start ? ` · план ${windowText(instant(openGroup.planned_start), instant(openGroup.planned_finish))}` : ""}</small></div>
          <button type="button" className="win-x" aria-label="Закрыть" onClick={() => setGroupOpen("")}>×</button></div>
        {renderGroup(openGroup)}
      </div>
    </PageWindow>}
  </div>;
}

/** Простой этой группы резки: записан на одну из её строк (операцию КБ) или — если КБ с этой строкой уже вышла из группы —
 *  узнаётся по самой группе: сервер пишет простой группы с `item` «Группа резки» и номером группы в `task_number`. */
export function isGroupDowntime(down: Pick<Downtime, "operation_id" | "item" | "task_number">, group: CuttingGroup): boolean {
  if (down.item === "Группа резки" && down.task_number === group.number) return true;
  return Boolean(down.operation_id && cuttingRows(group).some((row) => row.operation_id === down.operation_id));
}

/** «09:06» — время плана в строке; день — в заголовке дня таблицы. */
function clockOf(value: string | null | undefined): string {
  const text = formatMoment(instant(value ?? null));
  return text ? text.slice(-5) : "—";
}

/** «17.12 12:10» — момент с датой (в «Выполнено» заголовков дней нет); нет момента — «—». */
function momentOf(value: string | null | undefined): string {
  return formatMoment(instant(value ?? null)) || "—";
}

/** Подсказка над «Дальше», пока идёт работа: какую кнопку нажать, чтобы начать следующую. У группы резки по КБ главная
 *  кнопка — «Готово…», у этикеток и трубок — «Сдать…», у сводной группы строки отмечают в её таблице. */
export function nextHint(session: Pick<ProductionWorkSession, "cutting_group_id">, groups: readonly CuttingGroup[]): string {
  const group = session.cutting_group_id ? groups.find((item) => item.id === session.cutting_group_id) : undefined;
  if (!group) return "Следующую работу можно начать после «Сдать…»";
  const look = cuttingLook(group);
  if (look === "batch") return "Следующую работу можно начать, когда группа будет сделана";
  return `Следующую работу можно начать после «${look === "cut" || look === "mixed" ? "Готово…" : "Сдать…"}» в группе`;
}

/** «из 97»: сколько этап может сдать, если брак выше по графу не вернётся (сервер, `reachable_quantity`); нет поля — нужное. */
export function reachableOf(task: ProductionTask, operation: ProductionOperation): number {
  const value = Number(operation.reachable_quantity);
  return operation.reachable_quantity !== undefined && operation.reachable_quantity !== "" && Number.isFinite(value) ? value : requiredOf(task, operation);
}

/** Сдано самим монтажником по его доле (годные + брак) — число сервера `my_share.output`, а не «доля − остаток»
 *  (обход 17.12, MYOPS-02: «Сдано вами 3 из 40» у того, кто ничего не сдавал). */
export function ownHanded(operation: ProductionOperation): number {
  return Number(operation.my_share?.output ?? 0) || 0;
}

/** Название группы резки в строке очереди: вид работы, группа, сколько КБ. */
export function cuttingTitle(group: CuttingGroup): string {
  const rows = cuttingRows(group);
  const look = cuttingLook(group);
  const kind = look === "batch" ? cuttingKindTitle[group.kind ?? "cut"] : look === "mixed" ? "Резка" : cuttingKindTitle[look as CuttingKind];
  return `${kind} · группа ${group.number} · ${rows.length} КБ`;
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
  const mine = own != null ? ownHanded(operation) : null;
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
      ? { text: `пауза · ${worked}`, tone: "tone-warn" }
      : { text: `в работе с ${sameDay ? since.slice(6) : since} · ${worked}`, tone: "tone-ok" };
  }
  if (done) return { text: "выполнена", tone: "tone-neutral" };
  const readiness = operation.readiness;
  if (!readiness || readiness.state === "done") return null;
  const ready = readiness.state === "ready" || readiness.state === "assembly";
    if (ready && !operation.first && readiness.available !== undefined) {
    const can = Number(readiness.available) || 0;
    // Не «осталось 40» рядом с «можно начать 37» без пояснения: второе число — сколько лежит на входе (владелец-проход 10.12).
    const count = readiness.boxes.length;
    const where = count === 1 ? "в коробке на входе" : count > 1 ? `в ${count}\u00a0коробках на входе` : "на входе";
    return { text: `${readiness.state === "assembly" ? "готово к сборке" : "можно начать"} · ${where} ${can}\u00a0шт`, tone: "tone-ok" };
  }
  return { text: `${readiness.text}${readiness.boxes.length > 0 && !operation.first ? ` · коробок: ${readiness.boxes.length}` : ""}`, tone: ready ? "tone-ok" : "tone-warn" };
}
