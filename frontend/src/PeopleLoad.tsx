import { useLayoutEffect, useMemo, useState, type ReactNode } from "react";
import type { ProductionAbsence, ProductionOperation, ProductionOperator, ProductionShare, ProductionShift, ProductionTask, ShopWorkload } from "./api";
import { formatNumber, kbLabel, plural } from "./format";
import { DEFAULT_SHIFT, loadWindow, serverMoment, sharesOf, windowDayHours, workingDay, type LoadClock } from "./masterBoardModel";
import { periodWords } from "./PlanLoadSheet";
import { openPlace } from "./navigation";
import { PageWindow } from "./PageWindow";
import { feedsText } from "./productionGraph";
import { weekCell } from "./ShopWorkload";
import { addDays, formatServerClock, mondayOf, serverDay, shopNow, shopToday, shopWallMoment, shortWeekday } from "./serverTime";

/** Дней в сетке: две недели, на широком блоке (27") — четыре, как шкала листа цеха над ней. */
export const LOAD_DAYS = 14;
export const LOAD_DAYS_WIDE = 28;
/** Ширина блока, с которой сетка показывает четыре недели. */
const WIDE_FROM = 1600;

export type LoadItem = {
  key: string;
  pz: string;
  operation: string;
  feeds: string;
  start: number;
  finish: number;
  done: boolean;
  late: boolean;
  /** Взята, план истёк, не сдана — окно от «сейчас» на остаток (loadWindow). */
  overrun: boolean;
  deadline: string | null;
  quantity: number | null;
  task: ProductionTask;
  op: ProductionOperation;
  share: ProductionShare;
};

export type PersonLoad = {
  operator: ProductionOperator;
  items: LoadItem[];
  total: number;
  hoursByDay: Record<string, number>;
};

/** Календарный день цеха момента «2026-12-08». */
export const isoOf = (date: Date) => serverDay(date);
const dayMonth = (day: string) => `${day.slice(8, 10)}.${day.slice(5, 7)}`;
const oneDecimal = (value: number) => value.toLocaleString("ru-RU", { maximumFractionDigits: 1 });

/** «708К.4 · КБ1»: сборка задания отдельно от номера проекта (ПП-12). */
function itemKb(task: ProductionTask) {
  const glued = task.item.toUpperCase().startsWith(task.project.toUpperCase());
  return glued ? task.item.slice(task.project.length) : task.item.toUpperCase();
}
const itemId = (task: ProductionTask) => kbLabel(task.project, itemKb(task));

export function loadDays(week: number, now: Date = shopNow(), count = LOAD_DAYS): string[] {
  const monday = addDays(mondayOf(serverDay(now)), 7 * week);
  return Array.from({ length: count }, (_, index) => addDays(monday, index));
}

/* Загрузка смены — одна шкала для «Производственного плана» и «Ресурсного планирования» (аудит 10.10, ПП-9):
   частично — меньше 85 % смены, смена занята — 85–105 %, перегруз — больше 105 %. Смена — её реальная длина
   (`effective_hours`), а не постоянные 7 ч. */
export type LoadLevel = "free" | "low" | "full" | "over";
export const LOAD_THRESHOLDS = { full: 0.85, over: 1.05 } as const;

/** Часов в смене: эффективные часы смены цеха; без них — 7. */
export function shiftCapacity(shift?: Pick<ProductionShift, "effective_hours"> | null) {
  const hours = Number(shift?.effective_hours);
  return Number.isFinite(hours) && hours > 0 ? hours : 7;
}

/** Уровень загрузки дня по доле смены. */
export function loadLevel(hours: number, capacity: number): LoadLevel {
  if (hours <= 0.05) return "free";
  const share = capacity > 0 ? hours / capacity : Infinity;
  if (share < LOAD_THRESHOLDS.full) return "low";
  if (share <= LOAD_THRESHOLDS.over) return "full";
  return "over";
}

/** «5,6/8» — часы дня из часов смены. */
export function hoursText(hours: number, capacity: number) {
  return `${oneDecimal(hours)}/${oneDecimal(capacity)}`;
}

/** Пороги уровней словами — подсказка легенды. */
export function loadThresholdsText(capacity: number) {
  const full = oneDecimal(capacity * LOAD_THRESHOLDS.full);
  const over = oneDecimal(capacity * LOAD_THRESHOLDS.over);
  return `Смена ${oneDecimal(capacity)} ч. Частично — меньше ${full} ч (85 % смены); смена занята — ${full}–${over} ч (85–105 %); перегруз — больше ${over} ч`;
}

/** Ячейка загрузки дня: цвет — уровень, текст — «часы/смена», отсутствие — словом; с `onClick` — кнопка дня. */
export function LoadCell({ hours, capacity, working, absence, late, today, picked, title, label, onClick, children }: {
  hours: number;
  capacity: number;
  /** Рабочий день по смене и праздникам цеха. */
  working: boolean;
  /** Вид отсутствия («Отпуск», «Больничный»), если человека нет. */
  absence?: string;
  late?: boolean;
  today?: boolean;
  picked?: boolean;
  title: string;
  /** Доступное имя кнопки дня. */
  label?: string;
  onClick?: () => void;
  children?: ReactNode;
}) {
  const level = loadLevel(working && !absence ? hours : 0, capacity);
  const text = absence ? absenceLabel(absence) : !working || level === "free" ? "" : hoursText(hours, capacity);
  const className = ["mb-cell", absence ? "absent" : !working ? "off" : level, late && "late", today && "today", picked && "picked"].filter(Boolean).join(" ");
  return <td className={className}>{onClick
    ? <button title={title} aria-label={label} aria-expanded={picked} onClick={onClick}>{text}{late ? <i className="pl-late" aria-hidden>!</i> : null}{children}</button>
    : <span title={title}>{text}{children}</span>}</td>;
}

/** Легенда загрузки: примеры — из реальной смены («4/8», а не «/7»), пороги словами — в подсказке. */
export function LoadLegend({ capacity, late = true, off = true }: { capacity: number; late?: boolean; off?: boolean }) {
  const sample = (share: number) => hoursText(Math.round(capacity * share * 2) / 2, capacity);
  return <div className="mb-legend pl-legend" title={loadThresholdsText(capacity)}>
    <span className="mb-cell free">&nbsp;</span> свободен
    <span className="mb-cell low">{sample(0.5)}</span> частично, до 85 %
    <span className="mb-cell full">{sample(1)}</span> смена занята
    <span className="mb-cell over">{sample(1.25)}</span> перегруз, больше 105 %
    <span className="mb-cell absent">отпуск</span> отсутствует
    {off && <><span className="mb-cell off">&nbsp;</span> выходной</>}
    {late && <><span className="mb-cell low late">!</span> есть позже дедлайна</>}
  </div>;
}

// Полночь дня по часам цеха: окна долей — моменты из времени сервера, граница дня — в тех же часах (сутки перевода
// часов — 23 или 25 часов, поэтому конец дня — следующая полночь, а не +24 ч).
const dayStart = (day: string) => serverMoment(day) ?? Number.NaN;
const dayEnd = (day: string) => dayStart(addDays(day, 1));
// Конец дня ДЛ — следующая полночь цеха («позже дедлайна» сравнивает с окнами в моментах цеха).
const deadlineEnd = (deadline: string | null | undefined) => {
  const day = /^(\d{4}-\d{2}-\d{2})/.exec(deadline ?? "")?.[1];
  return day ? dayEnd(day) : null;
};
const itemsOnDay = (items: LoadItem[], day: string) => items.filter((item) => item.finish > dayStart(day) && item.start < dayEnd(day));

/** Загрузка человека по дням: часы пересечения окон его долей со сменой (как «Монтажники» в Ресурсном планировании);
 *  с clock затянувшаяся доля идёт от «сейчас» на остаток (loadWindow — то же правило, что на доске мастера). */
export function peopleLoad(operators: ProductionOperator[], tasks: ProductionTask[], days: string[], shift: ProductionShift, clock?: LoadClock): PersonLoad[] {
  const live = tasks.filter((task) => task.status !== "Отменено" && !task.handed_to);
  const rows = operators.map((operator) => {
    const items: LoadItem[] = [];
    for (const task of live) {
      for (const op of task.operations) {
        for (const share of sharesOf(op, operator.id)) {
          const done = op.state === "выполнена" || Boolean(share.finished_at);
          const window = loadWindow(task, op, share, shift, done ? undefined : clock);
          if (!window) continue;
          const { start, finish, overrun } = window;
          const end = deadlineEnd(task.deadline);
          items.push({
            key: `${task.id}-${op.id}-${items.length}`, pz: `${task.number} · ${itemId(task)}`, operation: `${op.position}. ${op.stage || op.description}`,
            feeds: feedsText(task, op), start, finish, done, overrun,
            late: Boolean(!done && end != null && finish > end), deadline: task.deadline, quantity: share.quantity, task, op, share,
          });
        }
      }
    }
    const hoursByDay: Record<string, number> = {};
    let total = 0;
    for (const day of days) {
      let sum = 0;
      for (const item of itemsOnDay(items, day)) sum += windowDayHours(item.start, item.finish, day, shift);
      if (sum > 0.05) { hoursByDay[day] = sum; total += sum; }
    }
    return { operator, items, total, hoursByDay };
  });
  return rows.sort((a, b) => Number(b.total > 0) - Number(a.total > 0) || a.operator.name.localeCompare(b.operator.name, "ru"));
}

const ABSENCE_SHORT: Record<string, string> = { "Больничный": "больн.", "Командировка": "командир." };
export const absenceLabel = (kind: string) => ABSENCE_SHORT[kind] ?? kind.toLowerCase();

const minuteOf = (value: string) => { const [h, m] = value.split(":").map(Number); return (h || 0) * 60 + (m || 0); };
const clockOf = (value: number) => formatServerClock(value);

/** Часть окна операции внутри смены этого дня; «продолжение»/«с» — день, куда или откуда окно уходит за смену. */
export function dayPart(item: LoadItem, day: string, shift: ProductionShift) {
  const from = shopWallMoment(day, minuteOf(shift.start));
  const to = shopWallMoment(day, minuteOf(shift.finish));
  const start = Math.max(item.start, from);
  const finish = Math.min(item.finish, to);
  const ok = finish > start;
  const weekdayOf = (value: number) => shortWeekday(serverDay(value));
  return {
    start: ok ? start : item.start, finish: ok ? finish : item.finish,
    continues: item.finish > to ? weekdayOf(item.finish) : "", resumed: item.start < from ? weekdayOf(item.start) : "",
  };
}

const dayLabel = (day: string) => shortWeekday(day);

/** Ширина блока: по ней сетка решает, две недели показывать или четыре. */
function useBlockWidth() {
  // Узел появляется не сразу (пока сотрудников нет, блок — строка «пусто»), поэтому ref-функция, а не useRef.
  const [node, ref] = useState<HTMLDivElement | null>(null);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    if (!node) return;
    setWidth(node.clientWidth);
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => setWidth(node.clientWidth));
    observer.observe(node);
    return () => observer.disconnect();
  }, [node]);
  return { ref, width };
}

/** Площадка сотрудника; не указана — первая площадка цеха, как считает мощность сервер. */
const siteOf = (operator: ProductionOperator, sites: string[]) => sites.includes(operator.site) ? operator.site : sites[0] ?? "";

export function PeopleLoadGrid({ operators: everyone, tasks, absences, holidays, shift, week, onWeekChange, site = "", workload = null }: {
  /** Выбранный участок («Все» — пусто): люди только его площадки. */
  site?: string;
  /** Расчёт загрузки: строка «Не распределено» — часы без исполнителей против свободного времени людей (P5). */
  workload?: ShopWorkload | null;
  operators: ProductionOperator[];
  tasks: ProductionTask[];
  absences: ProductionAbsence[];
  holidays: string[];
  shift?: ProductionShift | null;
  week: number;
  onWeekChange: (week: number) => void;
}) {
  const [onlyBusy, setOnlyBusy] = useState(true);
  const operators = useMemo(() => site && workload ? everyone.filter((operator) => siteOf(operator, workload.sites) === site) : everyone, [everyone, site, workload]);
  const [open, setOpen] = useState<{ id: string; day: string } | null>(null);
  const { ref, width } = useBlockWidth();
  const workShift = shift && shift.weekdays ? shift : DEFAULT_SHIFT;
  const capacity = shiftCapacity(workShift);
  const count = width >= WIDE_FROM ? LOAD_DAYS_WIDE : LOAD_DAYS;
  const days = useMemo(() => loadDays(week, shopNow(), count), [week, count]);
  const today = shopToday();
  const people = useMemo(() => peopleLoad(operators, tasks, days, workShift, { now: shopNow().getTime(), holidays, absences }),
    [operators, tasks, days, workShift, holidays, absences]);
  // Отсутствие в периоде (отпуск, больничный) — тоже нагрузка на плане: такого человека сетка не прячет (отпуск виден в ячейках).
  const absentIds = useMemo(() => new Set(absences.filter((item) => item.from_date <= days[days.length - 1] && item.to_date >= days[0])
    .map((item) => item.operator_id)), [absences, days]);
  const shown = onlyBusy ? people.filter((person) => person.total > 0.05 || absentIds.has(person.operator.id)) : people;
  const period = `${dayMonth(days[0])}–${dayMonth(days[days.length - 1])}`;
  const weeks = Math.round(days.length / 7);
  // Никто в периоде не назначен: сетка из одних «свободен» ничего не говорит (PP-19) — одна строка и ход к назначению.
  const nobody = people.every((person) => person.total <= 0.05 && !absentIds.has(person.operator.id));
  // Операции без исполнителя: с плановым окном в периоде — отдельно от тех, у которых плана ещё нет.
  const { inPeriod, unplanned } = useMemo(() => {
    const first = days[0];
    const last = days[days.length - 1];
    let planned = 0;
    let none = 0;
    for (const task of tasks) {
      if (task.status !== "Запущено" || task.handed_to) continue;
      for (const op of task.operations) {
        if (op.operator_ids.length > 0 || op.state === "выполнена") continue;
        if (!op.planned_start) none += 1;
        else if (op.planned_start.slice(0, 10) <= last && (op.planned_finish ?? op.planned_start).slice(0, 10) >= first) planned += 1;
      }
    }
    return { inPeriod: planned, unplanned: none };
  }, [tasks, days]);
  const opsWord = (count: number) => `${count} ${plural(count, ["операция", "операции", "операций"])}`;
  const unassignedText = [inPeriod > 0 ? `${opsWord(inPeriod)} без исполнителя в этом периоде` : "", unplanned > 0 ? `${opsWord(unplanned)} без исполнителя ещё не запланированы` : ""]
    .filter(Boolean).join(", ");
  const detail = open ? people.find((person) => person.operator.id === open.id) : undefined;

  // Недели сетки и расчёта начинаются с понедельника: ячейка «Не распределено» — на всю неделю, те же числа, что в неделях цеха.
  const loose = workload && !site ? Array.from({ length: weeks }, (_, index) => {
    const start = days[index * 7];
    const found = workload.weeks.find((item) => item.start === start);
    return { start, cell: found ? weekCell(workload, found, workload.unassigned) : null };
  }) : [];
  const looseShown = loose.some((item) => item.cell && item.cell.demand > 0);
  const waiting = inPeriod + unplanned;

  if (!everyone.length) return <div className="empty">Сотрудников цеха пока нет.</div>;
  if (!operators.length) return <div className="empty">На участке {site} сотрудников нет.</div>;

  return <div className="pl" ref={ref}>
    <div className="pl-head">
      <span className="pl-period" title={`Период загрузки ${period}`}><b>{periodWords(days[0], days[days.length - 1])}</b> · {weeks} нед.</span>
      <label className="pl-only"><input type="checkbox" checked={onlyBusy} onChange={(event) => setOnlyBusy(event.target.checked)} /> Только занятые</label>
      <div className="mb-week-nav">
        <button className="secondary small" onClick={() => onWeekChange(week - 1)}>← неделя</button>
        <button className="secondary small" onClick={() => onWeekChange(0)} disabled={week === 0}>Сегодня</button>
        <button className="secondary small" onClick={() => onWeekChange(week + 1)}>неделя →</button>
      </div>
    </div>
    {nobody ? <div className="empty pl-nobody">На {period} никто не назначен{unassignedText ? ` — ${unassignedText}` : ""}. <button type="button" className="link-button"
        onClick={() => openPlace("production")}>Назначить в «Ресурсном планировании» →</button></div> : null}
    {(!nobody || looseShown) && <table className="mb-week pl-table">
      <thead><tr>
        <th scope="col">Сотрудник</th>
        {days.map((day) => {
          const working = workingDay(day, workShift, holidays);
          return <th key={day} scope="col" className={`${working ? "" : "off"}${day === today ? " today" : ""}`}
            title={`${dayLabel(day)} ${dayMonth(day)}${day === today ? " · сегодня" : working ? "" : " · выходной"}`}><b>{dayMonth(day)}</b><span>{dayLabel(day)}</span></th>;
        })}
      </tr></thead>
      <tbody>{(nobody ? [] : shown).map((person) => {
        const free = person.total <= 0.05;
        return <tr key={person.operator.id} className={free ? "pl-free" : ""}>
          <th scope="row"><b>{person.operator.name}</b>
            <small>{person.operator.site ? `${person.operator.site} · ` : ""}{free ? "свободен" : `${oneDecimal(person.total)} ч за ${weeks} нед.`}</small></th>
          {days.map((day) => {
            const absent = absences.find((item) => item.operator_id === person.operator.id && item.from_date <= day && day <= item.to_date);
            const working = workingDay(day, workShift, holidays);
            const load = working && !absent ? person.hoursByDay[day] ?? 0 : 0;
            const inDay = itemsOnDay(person.items, day);
            const late = inDay.some((item) => item.late);
            const title = `${person.operator.name}, ${dayMonth(day)}: ${absent ? absent.kind : !working ? "нерабочий день" : `${oneDecimal(load)} из ${oneDecimal(capacity)} ч${late ? " · есть позже дедлайна" : ""}`}`;
            const picked = open?.id === person.operator.id && open.day === day;
            return <LoadCell key={day} hours={load} capacity={capacity} working={working} absence={absent?.kind} late={late}
              today={day === today} picked={picked} title={title} label={`Загрузка ${person.operator.name} ${dayMonth(day)}`}
              onClick={!absent && inDay.length > 0 ? () => setOpen(picked ? null : { id: person.operator.id, day }) : undefined} />;
          })}
        </tr>;
      })}
      {looseShown && <tr className="pl-loose">
        <th scope="row"><b>Не распределено</b>
          <small>{waiting > 0 ? `${opsWord(waiting)} без исполнителя` : "часы ЭТК без заданий"} · <button type="button" className="link-button" onClick={() => openPlace("production")}>Назначить</button></small></th>
        {loose.map(({ start, cell }) => {
          const over = Boolean(cell && cell.demand > cell.capacity);
          const words = cell ? `${formatNumber(cell.demand, { digits: 1 })} ч · у людей свободно ${formatNumber(cell.capacity, { digits: 0 })} ч` : "";
          return <td key={start} colSpan={7} className={`pl-loose-week${over ? " over" : ""}`} title={cell ? `Неделя с ${dayMonth(start)}: к срокам нужно ${words}` : "Расчёта на эту неделю нет"}>{words || "—"}</td>;
        })}
      </tr>}</tbody>
    </table>}
    {open && detail && <DayDetail person={detail} day={open.day} capacity={capacity} shift={workShift} onClose={() => setOpen(null)} />}
    {(!nobody || looseShown) && <LoadLegend capacity={capacity} />}
  </div>;
}

/** Состояние операции в дне — одним словом, тревожное важнее. */
function itemState(item: LoadItem): { word: string; tone: "danger" | "" } {
  if (item.done) return { word: "выполнена", tone: "" };
  if (item.late) return { word: "позже дедлайна", tone: "danger" };
  if (item.overrun) return { word: "затянулась", tone: "danger" };
  return { word: item.op.state === "в работе" || item.share.started_at ? "в работе" : "не начата", tone: "" };
}

/** Окно дня (P11: не раскрывающийся блок под сеткой): сначала открытая работа, выполненная — ниже. */
function DayDetail({ person, day, capacity, shift, onClose }: { person: PersonLoad; day: string; capacity: number; shift: ProductionShift; onClose: () => void }) {
  const items = itemsOnDay(person.items, day).sort((a, b) => a.start - b.start);
  const open = items.filter((item) => !item.done);
  const done = items.filter((item) => item.done);
  const stamp = (value: number) => `${dayMonth(isoOf(new Date(value)))} ${clockOf(value)}`;
  const load = person.hoursByDay[day] ?? 0;
  const over = load > capacity * LOAD_THRESHOLDS.over;
  // Операция на несколько дней: рядом с часами этого дня — всё её окно.
  const longer = (item: LoadItem) => isoOf(new Date(item.start)) !== isoOf(new Date(item.finish));
  const spans = items.some(longer);
  const columns = spans ? 9 : 8;
  const line = (item: LoadItem) => {
    const part = dayPart(item, day, shift);
    const state = itemState(item);
    return <tr key={item.key} className={item.done ? "is-done" : undefined}>
      <td>{item.task.number}</td><td><b>{item.task.project}</b></td><td>{itemKb(item.task)}</td>
      <td className="pl-day-op">{item.operation}{item.feeds && <small> ({item.feeds})</small>}</td>
      <td className="num">{clockOf(part.start)}–{clockOf(part.finish)}</td>
      {spans && <td className="num">{longer(item) ? `${stamp(item.start)} – ${stamp(item.finish)}` : "—"}</td>}
      <td className="num">{item.quantity != null ? formatNumber(item.quantity) : "—"}</td>
      <td className={item.late ? "num danger-text" : "num"}>{item.deadline ? dayMonth(item.deadline) : "—"}</td>
      <td className={state.tone === "danger" ? "danger-text" : undefined}>{state.word}</td>
    </tr>;
  };
  return <PageWindow size="table" label={`Что в дне: ${person.operator.name}, ${dayMonth(day)}`} dismissable close={onClose}>
    <section className="panel wl-window">
      <div className="wl-window-head">
        <h2>{person.operator.name} · {dayLabel(day)} {dayMonth(day)}</h2>
        <span className={over ? "danger-text" : "muted"}>{oneDecimal(load)} из {oneDecimal(capacity)} ч{over ? ` — перегруз ${oneDecimal(load - capacity)} ч` : ""}</span>
        <button type="button" className="td-x" aria-label="Закрыть день" title="Закрыть (Esc)" onClick={onClose}>×</button>
      </div>
      <div className="wl-window-scroll"><table className="grid pl-day">
        <thead><tr><th>Задание</th><th>Проект</th><th>КБ</th><th>Операция</th><th className="num">Время</th>{spans && <th className="num">Вся операция</th>}<th className="num">Штук</th><th className="num">Дедлайн</th><th>Состояние</th></tr></thead>
        <tbody>
          <tr className="pl-day-part"><th colSpan={columns} scope="colgroup">Открытая работа · {open.length}</th></tr>
          {open.map(line)}
          {done.length > 0 && <tr className="pl-day-part"><th colSpan={columns} scope="colgroup">Выполнено · {done.length}</th></tr>}
          {done.map(line)}
        </tbody>
      </table></div>
      <div className="wl-window-acts"><button type="button" className="primary" onClick={() => openPlace("production", open.length || done.length ? { project: (open[0] ?? done[0]).task.project } : {})}>Открыть «Ресурсное планирование»</button></div>
    </section>
  </PageWindow>;
}
