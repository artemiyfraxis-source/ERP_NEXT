import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type DragEvent, type MouseEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";
import type { BoardTask, HandOverCheck as ApiHandOverCheck, ProductionAbsence, ProductionOperation, ProductionOperator, ProductionShift, ProductionSkill, ProductionTask } from "./api";
import { parseDecimal } from "./decimalInput";
import { formatDayMonth } from "./format";
import {
  DEFAULT_SHIFT, absenceOver, defaultPieces, fractionToMoment, handOverLoss, inRange, loadWindow, localClock, madeLeft, momentsText,
  opProgress, packLanes, planWindowText, remainderOf, sharesOf, shiftHours, shopDay, timeToFraction, windowDayHours, windowsOf, workingDay, type LoadClock, type PackedItem,
} from "./masterBoardModel";
import { PageWindow } from "./PageWindow";
import { operationName } from "./PfTaskBlocks";
import { shiftCapacity } from "./PeopleLoad";
import { taskItemLabel } from "./productionGraph";
import { DRAG_BAR, DRAG_PF, type GhostSlot, type PfKey } from "./resourceBoardTypes";
import { pfKey } from "./pfGraph";
import "./resourceBoard.css";
import "./resourceGantt.css";

/* Гант по людям (владелец, 07.12.2026, прототип «Ресурсное планирование»): строка — монтажник, полосы — его доли ПФ по дням,
   цвет — проект, красная линия — сейчас. Бросок ПФ со схемы или полосы на строку человека — назначить/перенести.
   Walk 08.12 (PB-A): пересекающиеся полосы — подстроками; работа в дни отсутствия — красной рамкой с подписью у отсутствия;
   окно полосы — поверх страницы (Esc и щелчок мимо закрывают); «Отдать в ЖУК» — с окном подтверждения, отданное видно
   списком под Гантом с «Вернуть на распределение». Время — настоящие моменты (часы цеха), подписи — по часам смотрящего. */

export const HANDOVER_SITE = "ЖУК";

/** Группа резки, где строки задания ещё стоят (GET /tasks/{id}/handover, PB-BOARD): пока она есть, передача на другую площадку откажет. */
export interface HandOverCuttingGroup { id: string; number: string; kind_name?: string; site?: string; state?: string }
export type HandOverCheck = ApiHandOverCheck & { cutting_groups?: HandOverCuttingGroup[] };

export interface BarActions {
  /** «Снять» — окно подтверждения у доски. */
  onRemove: (task: ProductionTask, operation: ProductionOperation, personId: string) => void;
  onShowOnScheme: (task: ProductionTask, operation: ProductionOperation) => void;
  onOpenTask: (task: ProductionTask, operation: ProductionOperation) => void;
  /** «Уже сделано»: штуки мимо терминала; fill — отбить готовыми пропущенные входы. */
  onMade: (task: ProductionTask, operation: ProductionOperation, personId: string, pieces: number, fill: boolean) => void;
  /** «Добавить исполнителя по штукам». */
  onAddShare: (task: ProductionTask, operation: ProductionOperation, personId: string, pieces: number) => void;
  /** Отдать площадке (после окна подтверждения) или вернуть на распределение (site ""). */
  /** Отдать площадке / вернуть на распределение. Промис отказа (409, 422) — окно подтверждения показывает ошибку у себя. */
  onHandOver: (task: ProductionTask, site: string) => void | Promise<void>;
  /** Окно «Отдать в ЖУК» спрашивает: начатая работа (держит передачу), выдан ли комплект. Нет — без проверки. */
  checkHandOver?: (task: ProductionTask) => Promise<HandOverCheck>;
}

export interface ResourceGanttProps extends BarActions {
  people: ProductionOperator[];
  tasks: ProductionTask[];
  days: string[];
  now: number;
  shift?: ProductionShift | null;
  holidays: string[];
  absences: ProductionAbsence[];
  skills: ProductionSkill[];
  /** Состояние человека сегодня (из «Сегодня»): работает / простой / свободен… */
  states?: Record<string, string>;
  /** Проект → номер цвета 1..8. */
  colors: Record<string, number>;
  ghosts?: GhostSlot[];
  canEdit: boolean;
  busy?: boolean;
  /** На схеме выбран ПФ: щелчок по строке человека назначает его туда. */
  pickMode: boolean;
  /** Выделить полосы этого задания (КБ на схеме) и, если задан, одну операцию («Показать на Ганте»). */
  focusTaskId?: string;
  focusPf?: PfKey | null;
  /** Каждое «На Ганте» — новый номер: повторное нажатие на тот же блок снова прокручивает к полосе. */
  focusSeq?: number;
  /** Сжатые строки (30 px вместо 46): выбрана КБ, Гант делит экран со схемой и листается внутри. На касании не действует. */
  compact?: boolean;
  onPlace: (personId: string, moment: number) => void;
  onDropPf: (personId: string, moment: number, key: PfKey) => void;
  onDropBar: (bar: { taskId: string; operationId: string; fromOperatorId: string }, personId: string, moment: number) => void;
}

const oneDecimal = (value: number) => value.toLocaleString("ru-RU", { maximumFractionDigits: 1 });
const WEEKDAY = (day: string) => new Date(`${day}T00:00:00`).toLocaleDateString("ru-RU", { weekday: "short" });
const works = (count: number) => {
  const tens = count % 100;
  const last = count % 10;
  const word = tens >= 11 && tens <= 14 ? "работ" : last === 1 ? "работа" : last >= 2 && last <= 4 ? "работы" : "работ";
  return `${count} ${word}`;
};

/** Геометрия строки: одна подстрока — полоса 34 px (на касании 40); несколько — по 26 px (на касании 44, цель ≥ 40 px).
 *  Над полосами — полоса подписи отсутствия, если оно есть в окне. */
const GEOMETRY = { fine: { single: 34, step: 26, minPx: 12 }, compact: { single: 22, step: 24, minPx: 12 }, coarse: { single: 40, step: 44, minPx: 40 } };
const PAD = 6;
const PAD_COMPACT = 4;
/** Край окна Ганта, у которого перетаскивание листает строки, и наибольший шаг за один кадр dragover. */
const EDGE_PX = 36;
const EDGE_STEP = 18;
const ABSENT_LABEL = 14;
/** Больше трёх наложенных полос в одном месте — одна полоса «N работ» со списком (шириной не меньше 28 px). */
const MAX_LANES = 3;
const CLUSTER_PX = 28;
/** Короткая полоса (< 64 px) и зазор до следующей той же КБ (≤ 48 px): такие подряд — одна подписанная полоса «КБ · N работ». */
const SHORT_PX = 64;
const GROUP_GAP_PX = 48;
const GROUP_PX = 104;
const TOUCH_PX = 12;
/** Подпись — целиком или никакой: номер проекта (или КБ) не режется до «7…»; ширина текста 11 px жирным ≈ 6,6 px на знак + поля. */
export const textPx = (text: string) => Math.ceil(text.length * 6.6) + 14;
const STATE_WORD: Record<BarModel["state"], string> = { done: "сделано", late: "затянулось", missed: "не начато, срок прошёл", run: "в работе", plan: "план", ghost: "предложено" };

type BarModel = {
  id: string;
  task: ProductionTask;
  operation: ProductionOperation;
  personId: string;
  start: number;
  finish: number;
  state: "ghost" | "late" | "missed" | "done" | "run" | "plan";
  label: string;
  title: string;
  pf: string;
  quantity: number | null;
  key: PfKey;
  ghost?: GhostSlot;
  /** Доля уже «взята» или закончена: факт не переносится на другого человека. */
  taken?: boolean;
  crew?: boolean;
  /** Несделанная работа в дни отсутствия человека. */
  away?: ProductionAbsence;
};

function barsOf(person: ProductionOperator, tasks: ProductionTask[], shift: ProductionShift, load: LoadClock, now: number): BarModel[] {
  const result: BarModel[] = [];
  for (const task of tasks) {
    if (task.status === "Отменено" || task.handed_to) continue;
    for (const operation of task.operations) {
      for (const share of sharesOf(operation, person.id)) {
        const window = loadWindow(task, operation, share, shift, load);
        if (!window) continue;
        const finished = operation.state === "выполнена" || Boolean(share.finished_at);
        // «Затянулось» — взято и не уложилось (владелец 22.10); срок прошёл, а работу не брали — «не начато».
        const started = Boolean(share.started_at);
        const state = finished ? "done" : window.overrun || (started && window.finish < now) ? "late" : window.finish < now ? "missed" : started ? "run" : "plan";
        const pieces = share.quantity != null && share.quantity < task.quantity ? ` · ${share.quantity} шт` : "";
        const away = finished ? undefined : absenceOver(person.id, window.start, window.finish, load.absences);
        result.push({
          id: `${task.id}|${operation.id}|${person.id}`, task, operation, personId: person.id, start: window.start, finish: window.finish, state,
          label: taskItemLabel(task), pf: `${operationName(operation)}${pieces}`, quantity: share.quantity, key: pfKey(task as BoardTask, operation.position, operation.id), taken: Boolean(share.started_at || share.finished_at),
          // Бригадную долю (без штук, в бригаде не один) сервер переносить не даёт — её не тащим.
          crew: share.quantity == null && (operation.shares?.length ?? 0) > 1,
          away,
          title: `${taskItemLabel(task)} · ${operationName(operation)} · ${planWindowText(share.planned_start, share.planned_finish)}${state === "late" ? " · затянулось" : state === "missed" ? " · не начато, срок прошёл" : ""}${away ? ` · в отсутствие (${away.kind} до ${formatDayMonth(away.to_date)})` : ""}`,
        });
      }
    }
  }
  return result;
}

function usesTouch() {
  return typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia("(pointer: coarse)").matches;
}

/** Единицы строки: короткие (< 64 px) полосы одной КБ подряд — одна единица; сделанное и несделанное не смешивается, затянувшиеся
 *  остаются своими полосами (красное не прячется в группе). Индексы единиц — по порядку начала. Ширина полосы неизвестна — по одной. */
function groupShort(all: BarModel[], spans: Array<{ start: number; width: number }>, laneWidth: number): number[][] {
  const order = all.map((_, index) => index).sort((a, b) => spans[a].start - spans[b].start || a - b);
  const units: number[][] = [];
  const ends: number[] = [];
  const keys: string[] = [];
  for (const index of order) {
    const bar = all[index];
    const end = spans[index].start + spans[index].width;
    const mergeable = laneWidth > 0 && !bar.ghost && bar.state !== "late" && spans[index].width * laneWidth < SHORT_PX;
    const key = mergeable ? `${bar.state === "done"}` : "";
    const at = units.length - 1;
    // Одной КБ — зазор до 48 px; разных КБ — только вплотную (≤ 12 px): их берёт общая кучка «N работ».
    const sameKb = at >= 0 && units[at].every((other) => all[other].task?.id === bar.task?.id);
    if (key && at >= 0 && keys[at] === key && (spans[index].start - ends[at]) * laneWidth <= (sameKb ? GROUP_GAP_PX : TOUCH_PX)) {
      units[at].push(index);
      ends[at] = Math.max(ends[at], end);
    } else {
      units.push([index]);
      ends.push(end);
      keys.push(key);
    }
  }
  return units;
}

/** «Свободно N ч»: только время впереди — от «сейчас» до конца периода, минус окна планов в этом отрезке (часы и дни позади не считаются). */
function freeHours(personId: string, days: string[], now: number, tasks: ProductionTask[], shift: ProductionShift, load: LoadClock,
  absences: ProductionAbsence[], holidays: string[]) {
  const windows = windowsOf(personId, tasks, shift, "", load);
  let free = 0;
  for (const day of days) {
    const absent = absences.some((item) => item.operator_id === personId && item.from_date <= day && day <= item.to_date);
    if (!workingDay(day, shift, holidays) || absent) continue;
    const left = windowDayHours(now, Infinity, day, shift);
    if (left <= 0) continue;
    const busy = windows.reduce((sum, window) => sum + windowDayHours(Math.max(window.start, now), window.finish, day, shift), 0);
    free += Math.max(0, left - busy);
  }
  return free;
}

/** Ширина полосы времени (px): по ней минимальная ширина полосы в долях — 12 px мышью, 40 px пальцем. */
function useLaneWidth() {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    const measure = () => setWidth(node.getBoundingClientRect().width);
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
  return { ref, width };
}

export function ResourceGantt(props: ResourceGanttProps) {
  const { people, tasks, days, now, holidays, absences, skills, states = {}, colors, ghosts = [], canEdit, busy, pickMode } = props;
  const shift = props.shift ?? DEFAULT_SHIFT;
  const [popup, setPopup] = useState<string | null>(null);
  const [handing, setHanding] = useState<string | null>(null);
  const [dropRow, setDropRow] = useState("");
  const [dragging, setDragging] = useState<{ taskId: string; operationId: string; personId: string } | null>(null);
  const barNodes = useRef(new Map<string, HTMLElement>());
  const scroller = useRef<HTMLDivElement>(null);
  const lane = useLaneWidth();
  const [touch] = useState(usesTouch);
  const dense = Boolean(props.compact) && !touch;
  const geometry = touch ? GEOMETRY.coarse : dense ? GEOMETRY.compact : GEOMETRY.fine;
  const pad = dense ? PAD_COMPACT : PAD;
  const minWidth = lane.width > 0 ? Math.min(0.5, geometry.minPx / lane.width) : 0.004;
  const today = shopDay(now);
  const capacity = shiftCapacity(shift);
  const load: LoadClock = { now, holidays, absences, skills };
  const first = days[0];
  const last = days[days.length - 1];
  const nowFraction = timeToFraction(now, days, shift);
  const nowVisible = days.includes(today);
  const hours = days.length === 1 ? shiftHours(days[0], shift) : [];
  const pct = (fraction: number) => `${(fraction * 100).toFixed(3)}%`;

  const rows = people.map((person) => {
    const bars = barsOf(person, tasks, shift, load, now).filter((bar) => inRange(bar.start, bar.finish, days));
    const ghostBars: BarModel[] = ghosts.filter((ghost) => ghost.operatorId === person.id && inRange(ghost.start, ghost.finish, days)).map((ghost) => ({
      id: `ghost|${ghost.key}|${person.id}`, task: undefined as never, operation: undefined as never, personId: person.id, start: ghost.start, finish: ghost.finish,
      state: "ghost", label: "предложено", pf: ghost.key, quantity: ghost.quantity, key: ghost.key, ghost,
      title: `Предложено автораспределением: ${localClock(ghost.start)}–${localClock(ghost.finish)}`,
    }));
    const all = [...bars, ...ghostBars];
    // Отрезки в долях ширины с минимальной шириной. Короткие подряд работы одной КБ — одна единица (полоса «КБ · N работ»),
    // остальное — по одной; по единицам строятся подстроки, плотные кучки — «N работ».
    const raw = all.map((bar) => {
      const start = timeToFraction(bar.start, days, shift);
      return { start, width: Math.max(timeToFraction(bar.finish, days, shift) - start, minWidth) };
    });
    const units = groupShort(all, raw, lane.width);
    const spans = units.map((unit) => {
      const first = raw[unit[0]];
      const last = unit.reduce((end, index) => Math.max(end, raw[index].start + raw[index].width), 0);
      const width = Math.max(last - first.start, unit.length > 1 && lane.width > 0 ? GROUP_PX / lane.width : 0, minWidth);
      const start = Math.max(0, Math.min(first.start, 1 - width));
      return { start, finish: start + width };
    });
    const { items, count } = packLanes(spans, MAX_LANES, Math.max(minWidth, lane.width > 0 ? CLUSTER_PX / lane.width : 0.01), (index) => all[units[index][0]].state !== "done");
    const away = absences.filter((item) => item.operator_id === person.id && item.from_date <= last && item.to_date >= first);
    const free = freeHours(person.id, days, now, tasks, shift, load, absences, holidays);
    const top = pad + (away.length ? ABSENT_LABEL : 0);
    const barHeight = count === 1 ? geometry.single : geometry.step - 2;
    const height = top + (count === 1 ? barHeight : count * geometry.step - 2) + pad;
    return { person, bars, all, units: units.map((unit) => unit.map((index) => all[index])), items, count, away, free, top, barHeight, height };
  });

  const popBar = popup ? rows.flatMap((row) => row.bars).find((bar) => bar.id === popup) ?? null : null;
  const popCluster = popup?.startsWith("cluster|") ? rows.flatMap((row) => row.items.map((item) => ({ item, row, bars: item.members.flatMap((index) => row.units[index]) }))
    .filter((entry) => entry.bars.length > 1)
    .map((entry) => ({ id: clusterId(row.person.id, entry.bars[0].id), bars: entry.bars, group: new Set(entry.bars.map((bar) => bar.task.id)).size === 1 })))
    .find((item) => item.id === popup) ?? null : null;
  const handingTask = handing ? tasks.find((item) => item.id === handing && !item.handed_to && item.status === "Запущено") : undefined;
  const handed = tasks.filter((item) => item.handed_to && item.status === "Запущено");

  useEffect(() => { if (popup && !popBar && !popCluster) setPopup(null); }, [popup, popBar, popCluster]);

  // «На Ганте»: после того как Гант перешёл на нужную неделю, строка человека показывается в окне, и только потом полоса подсвечена.
  const focusBar = props.focusPf ? rows.flatMap((row) => row.all).find((bar) => !bar.ghost && bar.key === props.focusPf) : undefined;
  useEffect(() => {
    if (focusBar) barNodes.current.get(focusBar.id)?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [props.focusPf, props.focusSeq, focusBar?.id]);

  function momentAt(event: { clientX: number }, laneNode: HTMLElement) {
    const rect = laneNode.getBoundingClientRect();
    const fraction = rect.width > 0 ? (event.clientX - rect.left) / rect.width : 0;
    return fractionToMoment(fraction, days, shift);
  }

  /** Человек уже в этой операции (бригада или своя доля): перенос на него сервер отклонит — строка бросок не принимает. */
  function alreadyOn(personId: string, taskId: string, operationId: string, fromId: string) {
    if (personId === fromId) return false;
    const operation = tasks.find((item) => item.id === taskId)?.operations.find((item) => item.id === operationId);
    return Boolean(operation && (operation.operator_ids.includes(personId) || operation.shares?.some((share) => share.operator_id === personId)));
  }

  function dropOn(event: DragEvent, personId: string) {
    setDropRow("");
    setDragging(null);
    if (!canEdit) return;
    const laneNode = (event.currentTarget as HTMLElement).querySelector<HTMLElement>(".rb-lane") ?? (event.currentTarget as HTMLElement);
    const moment = momentAt(event, laneNode);
    const pf = event.dataTransfer?.getData(DRAG_PF);
    if (pf) { event.preventDefault(); props.onDropPf(personId, moment, pf); return; }
    const bar = event.dataTransfer?.getData(DRAG_BAR);
    if (bar) {
      event.preventDefault();
      const [taskId, operationId, fromOperatorId] = bar.split("|");
      if (!taskId || !operationId || !fromOperatorId || alreadyOn(personId, taskId, operationId, fromOperatorId)) return;
      props.onDropBar({ taskId, operationId, fromOperatorId }, personId, moment);
    }
  }

  function over(event: DragEvent, personId: string) {
    if (!canEdit) return;
    const types = Array.from(event.dataTransfer?.types ?? []);
    if (types.length && !types.includes(DRAG_PF) && !types.includes(DRAG_BAR)) return;
    if (dragging && alreadyOn(personId, dragging.taskId, dragging.operationId, dragging.personId)) {
      if (dropRow !== `no:${personId}`) setDropRow(`no:${personId}`);
      return;
    }
    event.preventDefault();
    if (dropRow !== personId) setDropRow(personId);
  }

  /** Перетаскивание у верхнего/нижнего края окна листает строки людей: dragover идёт непрерывно, пока рука на месте. */
  function edgeScroll(event: DragEvent) {
    const box = scroller.current;
    if (!box || box.scrollHeight <= box.clientHeight + 1) return;
    const rect = box.getBoundingClientRect();
    // Под липкой шапкой дат (≈34 px) верхняя зона начинается ниже неё.
    const head = box.querySelector<HTMLElement>(".rb-head")?.offsetHeight ?? 0;
    const up = rect.top + head + EDGE_PX - event.clientY;
    const down = event.clientY - (rect.bottom - EDGE_PX);
    if (up > 0 && event.clientY >= rect.top) box.scrollTop -= Math.ceil(Math.min(1, up / EDGE_PX) * EDGE_STEP);
    else if (down > 0 && event.clientY <= rect.bottom) box.scrollTop += Math.ceil(Math.min(1, down / EDGE_PX) * EDGE_STEP);
  }

  function laneClick(event: MouseEvent, personId: string) {
    if (!pickMode || !canEdit || busy) return;
    props.onPlace(personId, momentAt(event, event.currentTarget as HTMLElement));
  }

  function barClasses(bar: BarModel, thin: boolean) {
    const focus = !bar.ghost && ((props.focusPf && bar.key === props.focusPf) || false);
    const kb = !bar.ghost && props.focusTaskId === bar.task?.id;
    return ["rb-bar", bar.ghost ? "ghost" : `p${colors[bar.task.project] ?? 1}`, bar.state, bar.away ? "away" : "", thin ? "thin" : "",
      popup === bar.id ? "sel" : "", focus ? "focus" : "", kb ? "kb" : ""].filter(Boolean).join(" ");
  }

  function place(row: (typeof rows)[number], item: PackedItem): CSSProperties {
    return {
      left: `calc(${pct(item.start)} + 1px)`, width: `calc(${pct(item.finish - item.start)} - 2px)`,
      top: row.top + item.lane * geometry.step, height: row.barHeight,
    };
  }

  function remember(ids: string[], node: HTMLElement | null) {
    for (const id of ids) {
      if (node) barNodes.current.set(id, node);
      else barNodes.current.delete(id);
    }
  }

  function itemNode(row: (typeof rows)[number], item: PackedItem) {
    const bars = item.members.flatMap((index) => row.units[index]);
    if (bars.length > 1) return clusterNode(row, item, bars);
    const bar = bars[0];
    const width = item.finish - item.start;
    const thin = row.count > 1;
    // Подпись по ширине полосы: две строки «КБ · ПФ», только КБ или пусто (подробности — в подсказке и окне полосы).
    const px = lane.width > 0 ? width * lane.width : 0;
    const wide = width >= 0.14 && !thin;
    // Подпись КБ целиком, иначе только номер проекта целиком, иначе без текста (подсказка и окно остаются). Ширина неизвестна — как раньше.
    const shown = bar.ghost ? "" : px <= 0 ? (width >= 0.045 ? bar.label : "") : px >= textPx(bar.label) ? bar.label : px >= textPx(bar.task.project) ? bar.task.project : "";
    const style = place(row, item);
    const draggable = canEdit && !bar.ghost && bar.state !== "done" && !bar.taken && !bar.crew && !busy;
    const body = bar.ghost
      ? <span className="rb-bar-s">{wide ? "предложено" : ""}</span>
      : <>{shown && <b>{shown}</b>}{wide && shown === bar.label && <span className="rb-bar-s">{bar.pf}</span>}</>;
    if (bar.ghost) return <div key={bar.id} className={barClasses(bar, thin)} style={style} title={bar.title} data-testid="ghost-bar">{body}</div>;
    return <button type="button" key={bar.id} className={barClasses(bar, thin)} style={style} title={bar.title} draggable={draggable}
      ref={(node) => remember([bar.id], node)}
      aria-label={`${bar.label} · ${bar.pf}${bar.away ? " · в отсутствие" : ""}`} aria-haspopup="dialog" aria-expanded={popup === bar.id}
      onDragStart={(event) => {
        event.dataTransfer.setData(DRAG_BAR, bar.id); event.dataTransfer.effectAllowed = "move";
        setDragging({ taskId: bar.task.id, operationId: bar.operation.id, personId: bar.personId });
      }}
      onDragEnd={() => { setDragging(null); setDropRow(""); }}
      onClick={(event) => { if (pickMode) return; event.stopPropagation(); setPopup(popup === bar.id ? null : bar.id); }}>{body}</button>;
  }

  /** Несколько работ одной полосой. Короткие подряд работы одной КБ — «999К.3 КБ1 · 6 работ» (подпись КБ и число); плотная кучка
   *  наложенных (в т.ч. разных КБ) — «N работ». По щелчку — список. */
  function clusterNode(row: (typeof rows)[number], item: PackedItem, bars: BarModel[]) {
    const id = clusterId(row.person.id, bars[0].id);
    const projects = new Set(bars.map((bar) => bar.task.project));
    const sameKb = new Set(bars.map((bar) => bar.task.id)).size === 1;
    const state = bars.some((bar) => bar.state === "late") ? "late" : bars.some((bar) => bar.state === "missed") ? "missed"
      : bars.every((bar) => bar.state === "done") ? "done" : bars.some((bar) => bar.state === "run") ? "run" : "plan";
    const width = item.finish - item.start;
    const classes = ["rb-bar", "rb-cluster", sameKb ? "group" : "", projects.size === 1 ? `p${colors[bars[0].task.project] ?? 1}` : "mix", state, row.count > 1 ? "thin" : "",
      bars.some((bar) => bar.away) ? "away" : "", popup === id || bars.some((bar) => bar.id === popup) ? "sel" : ""].filter(Boolean).join(" ");
    const kb = bars[0].label;
    const fits = (text: string) => (lane.width > 0 ? width * lane.width >= textPx(text) : width >= 0.045);
    return <button type="button" key={id} className={classes} style={place(row, item)} ref={(node) => remember([id, ...bars.map((bar) => bar.id)], node)}
      title={`${sameKb ? `${kb} · ` : ""}${works(bars.length)}: ${bars.map((bar) => sameKb ? bar.pf : `${bar.label} · ${bar.pf}`).join("; ")}`}
      aria-label={sameKb ? `${kb} · ${works(bars.length)}` : `${works(bars.length)} в одно время`} aria-haspopup="dialog" aria-expanded={popup === id}
      onClick={(event) => { if (pickMode) return; event.stopPropagation(); setPopup(popup === id ? null : id); }}>
      {sameKb
        ? <><b>{fits(kb) ? kb : bars.length}</b>{fits(kb) && fits(row.count > 1 ? `${kb} · ${works(bars.length)}` : works(bars.length)) && <span className="rb-bar-s">{works(bars.length)}</span>}</>
        : <b>{fits(works(bars.length)) ? works(bars.length) : bars.length}</b>}
    </button>;
  }

  return <>
    <div ref={scroller} className="rb-gantt" role="region" aria-label="Гант по людям" onDragOver={edgeScroll}>
      <div className="rb-g">
        <div className="rb-row rb-head">
          <div className="rb-name">{pickMode ? "Нажмите или перетащите на человека" : "Монтажник"}</div>
          <div ref={lane.ref} className="rb-lane rb-days" style={{ gridTemplateColumns: `repeat(${days.length}, 1fr)` }}>
            {days.map((day) => {
              const off = !workingDay(day, shift, holidays);
              return <div key={day} className={`rb-day${day === today ? " today" : ""}${off ? " off" : ""}${hours.length ? " one" : ""}`}
                title={`${WEEKDAY(day)} ${formatDayMonth(day)}${day === today ? " · сегодня" : off ? " · выходной" : ""}`}>
                <b>{formatDayMonth(day)}</b>{WEEKDAY(day)}{day === today && days.length <= 7 ? " · сегодня" : ""}
              </div>;
            })}
            {hours.map((hour, index) => {
              const at = timeToFraction(hour.moment, days, shift);
              return <span key={hour.moment} className={`rb-hour-l${index === 0 ? " first" : at > 0.97 ? " last" : ""}`} style={{ left: pct(at) }}>{hour.label}</span>;
            })}
          </div>
        </div>
        {rows.map((row, rowIndex) => {
          const { person, away, free } = row;
          const state = away.some((item) => item.from_date <= today && today <= item.to_date) ? "отсутствует" : states[person.id] ?? "";
          const refused = dropRow === `no:${person.id}`;
          return <div key={person.id} className={`rb-row${dropRow === person.id ? " dropok" : ""}${refused ? " dropno" : ""}${pickMode && canEdit ? " can" : ""}`} data-person={person.id}
            onDragOver={(event) => over(event, person.id)} onDragLeave={() => setDropRow("")} onDrop={(event) => dropOn(event, person.id)}>
            <div className="rb-name">
              <b title={person.name}>{person.name}</b>
              <small className={free < capacity && days.length <= 7 ? "lo" : ""}>
                {dense ? "" : "свободно "}{oneDecimal(free)} ч{state && state !== "свободен" ? <> · <span className={`rb-state s-${state}`}>{state}</span></> : null}
              </small>
            </div>
            <div className="rb-lane" data-lane={rowIndex} style={{ height: row.height }} onClick={(event) => laneClick(event, person.id)}>
              <div className="rb-cols" aria-hidden="true" style={{ gridTemplateColumns: `repeat(${days.length}, 1fr)` }}>
                {days.map((day) => <i key={day} className={!workingDay(day, shift, holidays) ? "off" : ""} />)}
              </div>
              {hours.map((hour) => <i key={hour.moment} className="rb-hour" aria-hidden="true" style={{ left: pct(timeToFraction(hour.moment, days, shift)) }} />)}
              {nowVisible && <>
                <div className="rb-past" style={{ width: pct(nowFraction) }} />
                <div className="rb-now" style={{ left: pct(nowFraction) }} data-testid={rowIndex === 0 ? "gantt-now" : undefined} />
                {rowIndex === 0 && <div className="rb-now-tag" style={{ left: pct(nowFraction) }}>{localClock(now)}</div>}
              </>}
              {away.map((item) => {
                const from = days.indexOf(item.from_date < first ? first : item.from_date);
                const to = days.indexOf(item.to_date > last ? last : item.to_date);
                if (from < 0 || to < 0) return null;
                const clash = row.bars.filter((bar) => bar.away === item).length;
                // Узкая полоса (день в «Неделе» на 16″): число работ не режется — короткой формой, вид и дата — с «…».
                const narrow = lane.width > 0 && lane.width * (to - from + 1) / days.length < 240;
                return <div key={item.id ?? `${item.from_date}:${item.kind}`} className="rb-absent" data-testid="absence"
                  style={{ left: pct(from / days.length), width: pct((to - from + 1) / days.length) }}>
                  <span className="rb-absent-l" title={`${item.kind} до ${formatDayMonth(item.to_date)}${clash ? ` · ${works(clash)} в отсутствие` : ""}`}>
                    <span className="rb-absent-k">{item.kind} до {formatDayMonth(item.to_date)}</span>
                    {clash ? <b>{` · ${works(clash)}${narrow ? "" : " в отсутствие"}`}</b> : null}</span>
                </div>;
              })}
              {row.items.map((item) => itemNode(row, item))}
              {refused && <span className="rb-drop-no" role="status">уже в этой операции</span>}
            </div>
          </div>;
        })}
        {!people.length && <div className="empty">На участке нет монтажников — отметьте «Монтажник» в карточке сотрудника.</div>}
      </div>
    </div>
    {handed.length > 0 && <div className="rb-handed" role="group" aria-label={`Отдано в ${HANDOVER_SITE}`}>
      <b className="rb-handed-h">Отдано в {Array.from(new Set(handed.map((item) => item.handed_to))).join(", ")}</b>
      {handed.map((item) => <span key={item.id} className="rb-handed-i">
        <b>{taskItemLabel(item)}</b> {item.number} × {item.quantity} шт{item.deadline ? ` · срок ${formatDayMonth(item.deadline)}` : ""}
        {canEdit && !item.delivered && <button type="button" className="secondary small" disabled={busy}
          aria-label={`Вернуть на распределение ${item.number}`} onClick={() => props.onHandOver(item, "")}>Вернуть на распределение</button>}
      </span>)}
    </div>}
    {popCluster && <ClusterPopover key={popCluster.id} bars={popCluster.bars} group={popCluster.group} anchor={barNodes.current.get(popCluster.id) ?? null}
      close={() => setPopup(null)} open={(bar) => setPopup(bar.id)} />}
    {popBar && <BarPopover key={popBar.id} bar={popBar} anchor={barNodes.current.get(popBar.id) ?? null} people={people} canEdit={canEdit} busy={Boolean(busy)}
      actions={props} close={() => setPopup(null)} now={now} onHandOver={(task) => setHanding(task.id)} />}
    {handingTask && <HandOverWindow task={handingTask} people={people} busy={Boolean(busy)} close={() => setHanding(null)} load={props.checkHandOver}
      confirm={async () => { await props.onHandOver(handingTask, HANDOVER_SITE); setHanding(null); }} />}
  </>;
}

const clusterId = (personId: string, firstBar: string) => `cluster|${personId}|${firstBar}`;

/** Всплывающее окно у полосы — поверх страницы (не обрезается панелью Ганта): под полосой, а если не влезает — над ней, в
 *  пределах экрана; Esc и щелчок мимо закрывают, Esc и × возвращают фокус на полосу. `data-esc-layer`: окно под ним
 *  (PageWindow) от этого Esc не закрывается. layoutKey — содержимое поменяло высоту, пересчитать место. */
function Floating({ anchor, label, close, layoutKey, children }: {
  anchor: HTMLElement | null; label: string; close: () => void; layoutKey?: string; children: ReactNode;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [place, setPlace] = useState<CSSProperties>({ top: 0, left: 0, visibility: "hidden" });
  const closeRef = useRef(close);
  closeRef.current = close;

  useLayoutEffect(() => {
    function position() {
      const node = box.current;
      if (!node) return;
      const rect = anchor?.getBoundingClientRect() ?? { top: 0, bottom: 0, left: 0 };
      const margin = 8;
      const gap = 6;
      const width = node.offsetWidth;
      const height = node.scrollHeight;
      const viewWidth = window.innerWidth;
      const viewHeight = window.innerHeight;
      const left = Math.max(margin, Math.min(rect.left, viewWidth - width - margin));
      let top = rect.bottom + gap;
      let maxHeight: number | undefined;
      if (top + height > viewHeight - margin) {
        const above = rect.top - gap - height;
        if (above >= margin) top = above;
        else if (height <= viewHeight - 2 * margin) top = viewHeight - height - margin;
        else { top = margin; maxHeight = viewHeight - 2 * margin; }
      }
      setPlace({ top, left, maxHeight });
    }
    position();
    window.addEventListener("resize", position);
    window.addEventListener("scroll", position, true);
    return () => { window.removeEventListener("resize", position); window.removeEventListener("scroll", position, true); };
  }, [anchor, layoutKey]);

  useEffect(() => {
    box.current?.focus({ preventScroll: true });
    function onKey(event: KeyboardEvent) {
      if (event.key !== "Escape" || event.defaultPrevented || event.isComposing) return;
      event.preventDefault();
      closeRef.current();
      anchor?.focus({ preventScroll: true });
    }
    function onDown(event: Event) {
      const target = event.target instanceof Node ? event.target : null;
      if (!target || box.current?.contains(target) || anchor?.contains(target)) return;
      closeRef.current();
    }
    document.addEventListener("keydown", onKey);
    document.addEventListener("pointerdown", onDown, true);
    return () => { document.removeEventListener("keydown", onKey); document.removeEventListener("pointerdown", onDown, true); };
  }, [anchor]);

  return createPortal(<div ref={box} className="rb-pop" role="dialog" data-esc-layer="" tabIndex={-1} aria-label={label} style={place}>
    <button type="button" className="rb-pop-x" aria-label="Закрыть" onClick={() => { close(); anchor?.focus({ preventScroll: true }); }}>×</button>
    {children}
  </div>, document.body);
}

/** Список полос кучки «N работ»: каждая строка открывает окно своей полосы. */
function ClusterPopover({ bars, group, anchor, close, open }: { bars: BarModel[]; group: boolean; anchor: HTMLElement | null; close: () => void; open: (bar: BarModel) => void }) {
  const title = group ? `${bars[0].label} · ${works(bars.length)}` : `${works(bars.length)} в одно время`;
  return <Floating anchor={anchor} label={title} close={close}>
    <h3>{title}</h3>
    <ul className="rb-pop-list">
      {bars.map((bar) => <li key={bar.id}>
        <button type="button" className={`link-button${bar.away ? " danger-text" : ""}`} onClick={() => open(bar)}>
          {group ? bar.pf : `${bar.label} · ${bar.pf}`}
        </button>
        <span className="rb-pop-l">{momentsText(bar.start, bar.finish)} · {STATE_WORD[bar.state]}{bar.away ? " · в отсутствие" : ""}</span>
      </li>)}
    </ul>
  </Floating>;
}

/** Окно полосы: план, факт и действия. */
function BarPopover({ bar, anchor, people, canEdit, busy, actions, close, now, onHandOver }: {
  bar: BarModel; anchor: HTMLElement | null; people: ProductionOperator[]; canEdit: boolean; busy: boolean; actions: BarActions; close: () => void;
  now: number; onHandOver: (task: ProductionTask) => void;
}) {
  const { task, operation } = bar;
  const progress = opProgress(task, operation, now);
  const person = people.find((item) => item.id === bar.personId);
  const [mode, setMode] = useState<"" | "made" | "add">("");
  const left = madeLeft(task, operation);
  const [made, setMade] = useState(String(left));
  const [fill, setFill] = useState(true);
  const [who, setWho] = useState(people.find((item) => item.id !== bar.personId)?.id ?? "");
  const [pieces, setPieces] = useState(String(defaultPieces(task, operation, who || undefined)));
  const done = operation.state === "выполнена";
  const share = sharesOf(operation, bar.personId)[0];
  // Штуки — целые: «2,5» не превращается в 25 (parseDecimal), дробное — не число штук.
  const whole = (text: string) => { const value = parseDecimal(text); return value !== null && Number.isInteger(value) ? value : null; };
  const madeCount = whole(made);
  const piecesCount = whole(pieces);
  const madeOk = madeCount !== null && madeCount > 0 && madeCount <= left;
  const piecesOk = piecesCount !== null && piecesCount > 0 && piecesCount <= task.quantity;
  const free = remainderOf(task, operation);
  return <Floating anchor={anchor} label={`Полоса ${bar.label} · ${bar.pf}`} close={close} layoutKey={mode}>
    <h3>{bar.label} · {bar.pf}</h3>
    <div className="rb-pop-l">{person?.name ?? "Монтажник"} · {task.number} × {task.quantity} шт</div>
    <div className="rb-pop-l">План <b>{planWindowText(share?.planned_start ?? operation.planned_start, share?.planned_finish ?? operation.planned_finish)}</b></div>
    <div className="rb-pop-l">Факт: сдано <b>{progress.good} из {progress.required}</b>{progress.waiting > 0 ? ` · ${progress.waiting} ждут ОТК` : ""}{share?.started_at ? " · взято в работу" : ""}</div>
    {bar.state === "late" && <div className="rb-pop-warn">Затянулось — взяли в работу, но не уложились в план; следующая работа сдвинулась</div>}
    {bar.state === "missed" && <div className="rb-pop-warn">Не начато, срок прошёл — монтажник работу не брал</div>}
    {bar.away && <div className="rb-pop-warn">{person?.name ?? "Монтажник"}: {bar.away.kind.toLowerCase()} до {formatDayMonth(bar.away.to_date)} — работа в дни отсутствия, перенесите её</div>}
    {done && <div className="rb-pop-ok">Сделано</div>}
    {!done && !canEdit && <div className="rb-pop-l">Перенести — перетащите полосу на другой день или человека</div>}
    <div className="rb-pop-acts">
      {canEdit && !done && !share?.finished_at && <button type="button" className="secondary small" disabled={busy} onClick={() => { actions.onRemove(task, operation, bar.personId); close(); }}>Снять</button>}
      <button type="button" className="secondary small" onClick={() => { actions.onShowOnScheme(task, operation); close(); }}>Показать на схеме</button>
      <button type="button" className="secondary small" onClick={() => { actions.onOpenTask(task, operation); close(); }}>Открыть задание</button>
    </div>
    {canEdit && !done && <div className="rb-pop-acts">
      {left > 0 && <button type="button" className="secondary small" aria-pressed={mode === "made"} onClick={() => setMode(mode === "made" ? "" : "made")}>Уже сделано</button>}
      {people.length > 1 && <button type="button" className="secondary small" aria-pressed={mode === "add"} onClick={() => setMode(mode === "add" ? "" : "add")}>Добавить исполнителя по штукам</button>}
      {!task.handed_to && <button type="button" className="secondary small" disabled={busy} onClick={() => { close(); onHandOver(task); }}>Отдать в {HANDOVER_SITE}…</button>}
    </div>}
    {mode === "made" && <div className="rb-pop-form" role="group" aria-label="Уже сделано без терминала">
      <label>штук<input type="text" inputMode="numeric" aria-label="Готовых штук" aria-invalid={!madeOk} value={made} onChange={(event) => setMade(event.target.value)} /></label>
      <span className="rb-pop-l">осталось {left}</span>
      {!madeOk && made.trim() !== "" && <span className="danger-text rb-pop-hint">целое от 1 до {left}</span>}
      {Boolean(operation.inputs?.length) && <label className="rb-check"><input type="checkbox" checked={fill} onChange={(event) => setFill(event.target.checked)} />отбить пропущенные входы</label>}
      <button type="button" className="primary small" disabled={busy || !madeOk}
        onClick={() => { if (madeOk) { actions.onMade(task, operation, bar.personId, madeCount, fill && Boolean(operation.inputs?.length)); close(); } }}>Записать готовыми{madeOk ? ` ${madeCount} шт` : ""}</button>
    </div>}
    {mode === "add" && <div className="rb-pop-form" role="group" aria-label="Добавить исполнителя по штукам">
      <label>кто<select aria-label="Кто добавляется" value={who} onChange={(event) => { setWho(event.target.value); setPieces(String(defaultPieces(task, operation, event.target.value))); }}>
        {people.filter((item) => item.id !== bar.personId).map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select></label>
      <label>штук<input type="text" inputMode="numeric" aria-label="Штук исполнителю" aria-invalid={!piecesOk} value={pieces} onChange={(event) => setPieces(event.target.value)} /></label>
      <span className="rb-pop-l">из {task.quantity}{free > 0 && free < task.quantity ? ` · не распределено ${free}` : ""}</span>
      {!piecesOk && pieces.trim() !== "" && <span className="danger-text rb-pop-hint">целое от 1 до {task.quantity}</span>}
      <button type="button" className="primary small" disabled={busy || !who || !piecesOk}
        onClick={() => { if (piecesOk) { actions.onAddShare(task, operation, who, piecesCount); close(); } }}>Добавить</button>
    </div>}
  </Floating>;
}

/** «Отдать в ЖУК»: что снимется (все назначения и план по часам задания), что останется (сданное) и как вернуть.
 *  Начатая и не сданная работа держит передачу (сервер ответит 409); окно закрывается только после ответа «отдано»,
 *  отказ сервера — здесь же, а не общей строкой доски. */
function HandOverWindow({ task, people, busy, close, confirm, load }: {
  task: ProductionTask; people: ProductionOperator[]; busy: boolean; close: () => void; confirm: () => Promise<void>;
  load?: (task: ProductionTask) => Promise<HandOverCheck>;
}) {
  const loss = handOverLoss(task, people);
  const label = `Отдать ${task.number} в ${HANDOVER_SITE}`;
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const [check, setCheck] = useState<HandOverCheck | null>(null);
  const [checking, setChecking] = useState(Boolean(load));
  const loadRef = useRef(load);
  loadRef.current = load;
  useEffect(() => {
    const ask = loadRef.current;
    if (!ask) return;
    let live = true;
    setChecking(true);
    // Не проверилось — передачу всё равно держит сервер (409); окно говорит, что проверки не было.
    ask(task).then((value) => { if (live) setCheck(value); },
      () => { if (live) setError("Не удалось проверить начатую работу — сервер проверит при передаче"); })
      .finally(() => { if (live) setChecking(false); });
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- перепроверка — на смену задания или его версии
  }, [task.id, task.version]);
  const open = check?.open_work ?? [];
  const groups = (check?.cutting_groups ?? []).filter((item) => item.state !== "cancelled");
  const blocked = open.length > 0 || groups.length > 0;
  async function send() {
    setSending(true);
    setError("");
    try {
      await confirm();
    } catch (reason) {
      // 409 — задание успело измениться: доска перечитывается, кнопка снова активна — пусть мастер посмотрит и повторит.
      const stale = (reason as { status?: unknown } | null)?.status === 409;
      const text = reason instanceof Error && reason.message ? reason.message : `Не удалось отдать в ${HANDOVER_SITE}`;
      setError(stale ? `${text} — проверьте и повторите` : text);
      setSending(false);
    }
  }
  return <PageWindow label={label} size="m" dismissable close={close}>
    <div className="panel mb-remove rb-handover">
      <div className="manual-stock-head"><h2>Отдать {task.number} в {HANDOVER_SITE}?</h2></div>
      <p><b>{taskItemLabel(task)}</b> × {task.quantity} шт{task.deadline ? ` · срок ${formatDayMonth(task.deadline)}` : ""} — задание уходит целиком: все этапы, все люди.</p>
      <ul>
        <li>{loss.shares
          ? <>Снимутся все назначения: <b>{loss.shares}</b> ({loss.people.join(", ")}).</>
          : "Назначений у задания нет."}</li>
        {loss.from != null && <li>Сотрётся план по часам: <b>{momentsText(loss.from, loss.to)}</b>.</li>}
        {!blocked && loss.taken.length > 0 && <li>Уже взяли в работу: {loss.taken.join("; ")}.</li>}
        {check?.kit_issued && <li><b>Комплект уже выдан в ЦАР — передайте его в {HANDOVER_SITE} физически.</b></li>}
        {loss.made.length > 0 && <li>Сданное остаётся в задании: {loss.made.join("; ")}.</li>}
        <li>Задание останется видно под Гантом и в панели «Проекты» с отметкой «отдано в {HANDOVER_SITE}». «Вернуть на распределение»
          вернёт его на доску, но назначения и план не восстановятся — их нужно будет расставить заново.</li>
      </ul>
      {open.length > 0 && <p className="danger-text rb-handover-block">Сначала завершите или отмените начатую работу:{" "}
        {open.map((item) => `${item.operator_name || "монтажник"} — этап ${item.position} «${item.stage}»`).join("; ")}.</p>}
      {groups.length > 0 && <div className="danger-text rb-handover-block" role="alert">
        Передача на другую площадку невозможна, пока строки стоят в группе резки:
        <ul className="rb-handover-groups">
          {groups.map((item) => <li key={item.id}>В группе резки <b>{item.number}</b>{item.kind_name ? ` (${item.kind_name.toLowerCase()})` : ""} — отделите строку в{" "}
            <a href="?section=myops" target="_blank" rel="noopener">«Резка»</a>.</li>)}
        </ul>
      </div>}
      {error && <p className="danger-text" role="alert">{error}</p>}
      <div className="form-actions">
        <button type="button" className="secondary" disabled={sending} onClick={close}>Отмена</button>
        <button type="button" className="danger" disabled={busy || sending || checking || blocked} aria-busy={sending || checking}
          onClick={() => void send()}>{sending ? "Отдаю…" : checking ? "Проверяю…" : `Отдать в ${HANDOVER_SITE}`}</button>
      </div>
    </div>
  </PageWindow>;
}
