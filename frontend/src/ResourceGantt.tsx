import { useState, type DragEvent, type MouseEvent } from "react";
import type { BoardTask, ProductionAbsence, ProductionOperation, ProductionOperator, ProductionShift, ProductionSkill, ProductionTask } from "./api";
import { formatDayMonth } from "./format";
import {
  DEFAULT_SHIFT, defaultPieces, dayHours, fractionToMoment, inRange, isoDay, loadWindow, madeLeft, opProgress, remainderOf, sharesOf,
  timeToFraction, workingDay, type LoadClock,
} from "./masterBoardModel";
import { operationName } from "./PfTaskBlocks";
import { shiftCapacity } from "./PeopleLoad";
import { taskItemLabel, windowText } from "./productionGraph";
import { DRAG_BAR, DRAG_PF, type GhostSlot, type PfKey } from "./resourceBoardTypes";
import { pfKey } from "./pfGraph";
import "./resourceBoard.css";

/* Гант по людям (владелец, 07.12.2026, прототип «Ресурсное планирование»): строка — монтажник, полосы — его доли ПФ по дням,
   цвет — проект, красная линия — сейчас. Бросок ПФ со схемы или полосы на строку человека — назначить/перенести. */

export const HANDOVER_SITE = "ЖУК";

export interface BarActions {
  /** «Снять» — окно подтверждения у доски. */
  onRemove: (task: ProductionTask, operation: ProductionOperation, personId: string) => void;
  onShowOnScheme: (task: ProductionTask, operation: ProductionOperation) => void;
  onOpenTask: (task: ProductionTask, operation: ProductionOperation) => void;
  /** «Уже сделано»: штуки мимо терминала; fill — отбить готовыми пропущенные входы. */
  onMade: (task: ProductionTask, operation: ProductionOperation, personId: string, pieces: number, fill: boolean) => void;
  /** «Добавить исполнителя по штукам». */
  onAddShare: (task: ProductionTask, operation: ProductionOperation, personId: string, pieces: number) => void;
  onHandOver: (task: ProductionTask, site: string) => void;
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
  onPlace: (personId: string, moment: number) => void;
  onDropPf: (personId: string, moment: number, key: PfKey) => void;
  onDropBar: (bar: { taskId: string; operationId: string; fromOperatorId: string }, personId: string, moment: number) => void;
}

const oneDecimal = (value: number) => value.toLocaleString("ru-RU", { maximumFractionDigits: 1 });
const hhmm = (moment: number) => new Date(moment).toTimeString().slice(0, 5);
const ROW = 46;
const HEAD = 38;
const WEEKDAY = (day: string) => new Date(`${day}T00:00:00`).toLocaleDateString("ru-RU", { weekday: "short" });

type BarModel = {
  id: string;
  task: ProductionTask;
  operation: ProductionOperation;
  personId: string;
  start: number;
  finish: number;
  state: "ghost" | "late" | "done" | "run" | "plan";
  label: string;
  title: string;
  pf: string;
  quantity: number | null;
  key: PfKey;
  ghost?: GhostSlot;
  /** Доля уже «взята» или закончена: факт не переносится на другого человека. */
  taken?: boolean;
  crew?: boolean;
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
        const state = finished ? "done" : window.overrun || window.finish < now ? "late" : share.started_at ? "run" : "plan";
        const pieces = share.quantity != null && share.quantity < task.quantity ? ` · ${share.quantity} шт` : "";
        result.push({
          id: `${task.id}|${operation.id}|${person.id}`, task, operation, personId: person.id, start: window.start, finish: window.finish, state,
          label: taskItemLabel(task), pf: `${operationName(operation)}${pieces}`, quantity: share.quantity, key: pfKey(task as BoardTask, operation.position, operation.id), taken: Boolean(share.started_at || share.finished_at),
          // Бригадную долю (без штук, в бригаде не один) сервер переносить не даёт — её не тащим.
          crew: share.quantity == null && (operation.shares?.length ?? 0) > 1,
          title: `${taskItemLabel(task)} · ${operationName(operation)} · ${windowText(share.planned_start, share.planned_finish)}${window.overrun ? " · затянулось" : ""}`,
        });
      }
    }
  }
  return result;
}

export function ResourceGantt(props: ResourceGanttProps) {
  const { people, tasks, days, now, holidays, absences, skills, states = {}, colors, ghosts = [], canEdit, busy, pickMode } = props;
  const shift = props.shift ?? DEFAULT_SHIFT;
  const [popup, setPopup] = useState<string | null>(null);
  const [dropRow, setDropRow] = useState("");
  const today = isoDay(new Date(now));
  const capacity = shiftCapacity(shift);
  const load: LoadClock = { now, holidays, absences, skills };
  const first = days[0];
  const last = days[days.length - 1];
  const nowFraction = timeToFraction(now, days, shift);
  const nowVisible = days.includes(today);
  const pct = (fraction: number) => `${(fraction * 100).toFixed(3)}%`;

  const rows = people.map((person) => {
    const bars = barsOf(person, tasks, shift, load, now).filter((bar) => inRange(bar.start, bar.finish, days));
    const ghostBars: BarModel[] = ghosts.filter((ghost) => ghost.operatorId === person.id && inRange(ghost.start, ghost.finish, days)).map((ghost) => ({
      id: `ghost|${ghost.key}|${person.id}`, task: undefined as never, operation: undefined as never, personId: person.id, start: ghost.start, finish: ghost.finish,
      state: "ghost", label: "предложено", pf: ghost.key, quantity: ghost.quantity, key: ghost.key, ghost,
      title: `Предложено автораспределением: ${hhmm(ghost.start)}–${hhmm(ghost.finish)}`,
    }));
    const away = absences.filter((item) => item.operator_id === person.id && item.from_date <= last && item.to_date >= first);
    let free = 0;
    for (const day of days) {
      const absent = absences.some((item) => item.operator_id === person.id && item.from_date <= day && day <= item.to_date);
      if (!workingDay(day, shift, holidays) || absent) continue;
      free += Math.max(0, capacity - dayHours(person.id, day, tasks, shift, load));
    }
    return { person, bars, ghostBars, away, free };
  });

  const popRow = popup ? rows.findIndex((row) => row.bars.some((bar) => bar.id === popup)) : -1;
  const popBar = popRow >= 0 ? rows[popRow].bars.find((bar) => bar.id === popup)! : null;

  function momentAt(event: { clientX: number }, lane: HTMLElement) {
    const rect = lane.getBoundingClientRect();
    const fraction = rect.width > 0 ? (event.clientX - rect.left) / rect.width : 0;
    return fractionToMoment(fraction, days, shift);
  }

  function dropOn(event: DragEvent, personId: string) {
    setDropRow("");
    if (!canEdit) return;
    const lane = (event.currentTarget as HTMLElement).querySelector<HTMLElement>(".rb-lane") ?? (event.currentTarget as HTMLElement);
    const moment = momentAt(event, lane);
    const pf = event.dataTransfer?.getData(DRAG_PF);
    if (pf) { event.preventDefault(); props.onDropPf(personId, moment, pf); return; }
    const bar = event.dataTransfer?.getData(DRAG_BAR);
    if (bar) {
      event.preventDefault();
      const [taskId, operationId, fromOperatorId] = bar.split("|");
      if (taskId && operationId && fromOperatorId) props.onDropBar({ taskId, operationId, fromOperatorId }, personId, moment);
    }
  }

  function over(event: DragEvent, personId: string) {
    if (!canEdit) return;
    const types = Array.from(event.dataTransfer?.types ?? []);
    if (types.length && !types.includes(DRAG_PF) && !types.includes(DRAG_BAR)) return;
    event.preventDefault();
    if (dropRow !== personId) setDropRow(personId);
  }

  function laneClick(event: MouseEvent, personId: string) {
    if (!pickMode || !canEdit || busy) return;
    props.onPlace(personId, momentAt(event, event.currentTarget as HTMLElement));
  }

  function barClasses(bar: BarModel) {
    const focus = !bar.ghost && ((props.focusPf && bar.key === props.focusPf) || false);
    const kb = !bar.ghost && props.focusTaskId === bar.task?.id;
    return ["rb-bar", bar.ghost ? "ghost" : `p${colors[bar.task.project] ?? 1}`, bar.state, popup === bar.id ? "sel" : "", focus ? "focus" : "", kb ? "kb" : ""].filter(Boolean).join(" ");
  }

  function barNode(bar: BarModel) {
    const start = timeToFraction(bar.start, days, shift);
    const finish = timeToFraction(bar.finish, days, shift);
    const width = Math.max(finish - start, 0.004);
    // Подпись по ширине полосы: две строки «КБ · ПФ», только КБ или пусто (подробности — в подсказке и поповере).
    const wide = width >= 0.14;
    const mid = width >= 0.045;
    const style = { left: `calc(${pct(start)} + 1px)`, width: `calc(${pct(width)} - 2px)` };
    const draggable = canEdit && !bar.ghost && bar.state !== "done" && !bar.taken && !bar.crew && !busy;
    const body = bar.ghost
      ? <span className="rb-bar-s">{wide ? "предложено" : ""}</span>
      : <>{(wide || mid) && <b>{bar.label}</b>}{wide && <span className="rb-bar-s">{bar.pf}</span>}</>;
    if (bar.ghost) return <div key={bar.id} className={barClasses(bar)} style={style} title={bar.title} data-testid="ghost-bar">{body}</div>;
    return <button type="button" key={bar.id} className={barClasses(bar)} style={style} title={bar.title} draggable={draggable}
      aria-label={`${bar.label} · ${bar.pf}`}
      onDragStart={(event) => { event.dataTransfer.setData(DRAG_BAR, bar.id); event.dataTransfer.effectAllowed = "move"; }}
      onClick={(event) => { if (pickMode) return; event.stopPropagation(); setPopup(popup === bar.id ? null : bar.id); }}>{body}</button>;
  }

  return <div className="rb-gantt" role="region" aria-label="Гант по людям">
    <div className="rb-g">
      <div className="rb-row rb-head">
        <div className="rb-name">{pickMode ? "Нажмите или перетащите на человека" : "Монтажник"}</div>
        <div className="rb-lane rb-days" style={{ gridTemplateColumns: `repeat(${days.length}, 1fr)` }}>
          {days.map((day) => {
            const off = !workingDay(day, shift, holidays);
            return <div key={day} className={`rb-day${day === today ? " today" : ""}${off ? " off" : ""}`}
              title={`${WEEKDAY(day)} ${formatDayMonth(day)}${day === today ? " · сегодня" : off ? " · выходной" : ""}`}>
              <b>{formatDayMonth(day)}</b>{WEEKDAY(day)}{day === today && days.length <= 7 ? " · сегодня" : ""}
            </div>;
          })}
        </div>
      </div>
      {rows.map(({ person, bars, ghostBars, away, free }, rowIndex) => {
        const state = away.some((item) => item.from_date <= today && today <= item.to_date) ? "отсутствует" : states[person.id] ?? "";
        return <div key={person.id} className={`rb-row${dropRow === person.id ? " dropok" : ""}${pickMode && canEdit ? " can" : ""}`} data-person={person.id}
          onDragOver={(event) => over(event, person.id)} onDragLeave={() => setDropRow("")} onDrop={(event) => dropOn(event, person.id)}>
          <div className="rb-name">
            <b title={person.name}>{person.name}</b>
            <small className={free < capacity && days.length <= 7 ? "lo" : ""}>
              свободно {oneDecimal(free)} ч{state && state !== "свободен" ? <> · <span className={`rb-state s-${state}`}>{state}</span></> : null}
            </small>
          </div>
          <div className="rb-lane" data-lane={rowIndex} onClick={(event) => laneClick(event, person.id)}>
            <div className="rb-cols" aria-hidden="true" style={{ gridTemplateColumns: `repeat(${days.length}, 1fr)` }}>
              {days.map((day) => <i key={day} className={!workingDay(day, shift, holidays) ? "off" : ""} />)}
            </div>
            {nowVisible && <>
              <div className="rb-past" style={{ width: pct(nowFraction) }} />
              <div className="rb-now" style={{ left: pct(nowFraction) }} data-testid={rowIndex === 0 ? "gantt-now" : undefined} />
              {rowIndex === 0 && <div className="rb-now-tag" style={{ left: pct(nowFraction) }}>{hhmm(now)}</div>}
            </>}
            {away.map((item) => {
              const from = days.indexOf(item.from_date < first ? first : item.from_date);
              const to = days.indexOf(item.to_date > last ? last : item.to_date);
              if (from < 0 || to < 0) return null;
              return <div key={item.id ?? `${item.from_date}:${item.kind}`} className="rb-absent" data-testid="absence"
                style={{ left: pct(from / days.length), width: pct((to - from + 1) / days.length) }}>{item.kind} до {formatDayMonth(item.to_date)}</div>;
            })}
            {[...bars, ...ghostBars].map(barNode)}
          </div>
        </div>;
      })}
      {!people.length && <div className="empty">На участке нет монтажников — отметьте «Монтажник» в карточке сотрудника.</div>}
      {popBar && <BarPopover key={popBar.id} bar={popBar} people={people} canEdit={canEdit} busy={Boolean(busy)} actions={props} close={() => setPopup(null)}
        style={{ top: HEAD + (popRow + 1) * ROW + 4, left: `calc(172px + (100% - 172px) * ${Math.min(0.55, timeToFraction(popBar.start, days, shift))})` }} now={now} />}
    </div>
  </div>;
}

function BarPopover({ bar, people, canEdit, busy, actions, close, style, now }: {
  bar: BarModel; people: ProductionOperator[]; canEdit: boolean; busy: boolean; actions: BarActions; close: () => void;
  style: { top: number; left: string }; now: number;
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
  const madeCount = Math.floor(Number(made));
  const piecesCount = Math.floor(Number(pieces));
  const free = remainderOf(task, operation);

  return <div className="rb-pop" role="dialog" aria-label={`Полоса ${bar.label} · ${bar.pf}`} style={style}>
    <button type="button" className="rb-pop-x" aria-label="Закрыть" onClick={close}>×</button>
    <h3>{bar.label} · {bar.pf}</h3>
    <div className="rb-pop-l">{person?.name ?? "Монтажник"} · {task.number} × {task.quantity} шт</div>
    <div className="rb-pop-l">План <b>{windowText(share?.planned_start ?? operation.planned_start, share?.planned_finish ?? operation.planned_finish)}</b></div>
    <div className="rb-pop-l">Факт: сдано <b>{progress.good} из {progress.required}</b>{progress.waiting > 0 ? ` · ${progress.waiting} ждут ОТК` : ""}{share?.started_at ? " · взято в работу" : ""}</div>
    {bar.state === "late" && <div className="rb-pop-warn">Затянулось — следующая работа сдвинулась</div>}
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
      {!task.handed_to && <button type="button" className="secondary small" disabled={busy} onClick={() => { actions.onHandOver(task, HANDOVER_SITE); close(); }}>Отдать в {HANDOVER_SITE}</button>}
    </div>}
    {mode === "made" && <div className="rb-pop-form" role="group" aria-label="Уже сделано без терминала">
      <label>штук<input type="number" min={1} max={left} step={1} aria-label="Готовых штук" value={made} onChange={(event) => setMade(event.target.value)} /></label>
      <span className="rb-pop-l">осталось {left}</span>
      {Boolean(operation.inputs?.length) && <label className="rb-check"><input type="checkbox" checked={fill} onChange={(event) => setFill(event.target.checked)} />отбить пропущенные входы</label>}
      <button type="button" className="primary small" disabled={busy || !(madeCount > 0) || madeCount > left}
        onClick={() => { actions.onMade(task, operation, bar.personId, madeCount, fill && Boolean(operation.inputs?.length)); close(); }}>Записать готовыми{madeCount > 0 ? ` ${madeCount} шт` : ""}</button>
    </div>}
    {mode === "add" && <div className="rb-pop-form" role="group" aria-label="Добавить исполнителя по штукам">
      <label>кто<select aria-label="Кто добавляется" value={who} onChange={(event) => { setWho(event.target.value); setPieces(String(defaultPieces(task, operation, event.target.value))); }}>
        {people.filter((item) => item.id !== bar.personId).map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select></label>
      <label>штук<input type="number" min={1} max={task.quantity} step={1} aria-label="Штук исполнителю" value={pieces} onChange={(event) => setPieces(event.target.value)} /></label>
      <span className="rb-pop-l">из {task.quantity}{free > 0 && free < task.quantity ? ` · не распределено ${free}` : ""}</span>
      <button type="button" className="primary small" disabled={busy || !who || !(piecesCount > 0) || piecesCount > task.quantity}
        onClick={() => { actions.onAddShare(task, operation, who, piecesCount); close(); }}>Добавить</button>
    </div>}
  </div>;
}
