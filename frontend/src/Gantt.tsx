import { useEffect, useRef, useState, type ReactNode } from "react";
import type { ProductionShift } from "./api";
import { DEFAULT_SHIFT, minutes } from "./masterBoardModel";
import { addDays, daysBetween, mondayOf, parseServerTime, serverDay, shopMidnight, shopMinutes, shopNow, weekdayOf } from "./serverTime";
import { textPx } from "./textPx";
import "./stageAssign.css";

// Shared timeline (SUPPLYMAP PortalApp prodGantt_ / prodWeekNav_ / prodX_): a 21-day scale from the
// Monday of the shown week, the shift of the shop calendar fills its whole cell, weekends and holidays are
// shaded, today has a left edge. Used by the production plan; the resource-planning task and
// operation Gantts reuse it with their own rows. The scale stretches to the width of the screen (a day is at
// least `dayWidth` px, then the grid scrolls sideways). Days, hours and «now» are the shop's (serverTime.SHOP_ZONE) on any
// PC: a day column is a calendar day of the shop, a day of 23 or 25 hours (clock change) still fills one column.

export type GanttTone = "default" | "late" | "partial" | "busy" | "new" | "done" | "absent";

export interface GanttBar {
  /** ISO date or date-time; a bar without both ends is not drawn. */
  start: string | null;
  finish: string | null;
  tone?: GanttTone;
  text?: string;
  /** Shown when `text` does not fit the bar: a whole label or none, never a clipped one (rule of ResourceGantt, #1483). */
  short?: string;
  title?: string;
}

export interface GanttRow {
  key: string;
  label: ReactNode;
  sublabel?: ReactNode;
  bars: GanttBar[];
  /** ISO date: red line at the end of that day; a bar finishing later is drawn as «позже дедлайна». */
  deadline?: string | null;
  note?: ReactNode;
  dim?: boolean;
  selected?: boolean;
  onClick?: () => void;
}

export interface GanttProps {
  rows: GanttRow[];
  labelHead: ReactNode;
  /** ISO dates (YYYY-MM-DD) of non-working days besides weekends — GET /api/production/calendar. */
  holidays?: string[];
  /** The shift of the same calendar: its hours are the scale of a day. */
  shift?: ProductionShift | null;
  days?: number;
  /** Minimal day width in px; wider screens stretch the scale to their full width. */
  dayWidth?: number;
  /** One plaque per row and day: short bars of one day merge into «3 опер. · …» (people load). */
  mergeDay?: boolean;
  /** Week offset from the current one; omit to let the component keep it. */
  week?: number;
  onWeekChange?: (week: number) => void;
  /** Injected clock for tests. */
  now?: Date;
  empty?: ReactNode;
  /** Extra controls on the left of the week navigation (the stage window puts the start field there). */
  lead?: ReactNode;
}

const DAY_NAMES = ["вс", "пн", "вт", "ср", "чт", "пт", "сб"];
/** «2026-12-08» → «08.12». */
const dayMonth = (day: string) => `${day.slice(8, 10)}.${day.slice(5, 7)}`;

/** Начало и конец смены из «Календаря цеха», минуты от полуночи цеха; календарь ещё не пришёл — смена по умолчанию. */
export function shiftSpan(shift?: Pick<ProductionShift, "start" | "finish"> | null): { from: number; to: number } {
  const span = { from: minutes(shift?.start ?? ""), to: minutes(shift?.finish ?? "") };
  return span.to > span.from ? span : { from: minutes(DEFAULT_SHIFT.start), to: minutes(DEFAULT_SHIFT.finish) };
}

/** A server string as a moment; a plain date («2026-12-08») is the start of that shop day. */
export function parseMoment(value: string | null | undefined): Date | null {
  return value ? parseServerTime(value) : null;
}

/** The shop's calendar day of a moment: «2026-12-08». */
export function isoDay(value: Date | number) {
  return serverDay(value);
}

/** Monday («2026-12-07») of the shop's current week shifted by `week` weeks (prodDay0_). */
export function weekStart(now: Date | number, week: number): string {
  return addDays(mondayOf(serverDay(now)), 7 * week);
}

/** Moment → fractional day on the scale (prodX_): the shop day's column, inside it the shift's hours. */
export function dayOffset(moment: Date | number, day0: string, shift?: Pick<ProductionShift, "start" | "finish"> | null) {
  const days = daysBetween(day0, serverDay(moment));
  const { from, to } = shiftSpan(shift);
  return days + Math.min(1, Math.max(0, (shopMinutes(moment) - from) / (to - from)));
}

/** End of the deadline day — the next shop midnight: the moment after which a finish is «позже дедлайна». */
export function deadlineEnd(deadline: string | null | undefined) {
  const day = parseMoment(deadline);
  return day ? new Date(shopMidnight(addDays(serverDay(day), 1))) : null;
}

export function finishesLate(bar: GanttBar, deadline: string | null | undefined) {
  const end = deadlineEnd(deadline);
  const finish = parseMoment(bar.finish);
  return Boolean(end && finish && finish > end);
}

const TONE_RANK: Record<string, number> = { late: 3, partial: 2, new: 2, busy: 1, default: 1, "": 1, done: 0 };

/** People load: bars of one row that start and finish on the same day become one plaque over that whole day
 *  («9 оп. · 2 ч · …», worst tone wins), so a day of short operations is readable; the exact windows stay
 *  in the tooltip. Multi-day bars and absences are kept as they are. */
function timeRange(bar: GanttBar) {
  const hm = (value: string | null) => {
    const moment = parseMoment(value);
    if (!moment) return "";
    const minutes = shopMinutes(moment);
    return `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, "0")}`;
  };
  return `${hm(bar.start)}–${hm(bar.finish)}`;
}

export function mergeDayBars(bars: GanttBar[]): GanttBar[] {
  const out: GanttBar[] = [];
  const days = new Map<string, GanttBar[]>();
  for (const bar of bars) {
    const from = parseMoment(bar.start), to = parseMoment(bar.finish);
    if (!from || !to || bar.tone === "absent" || bar.tone === "new" || isoDay(from) !== isoDay(new Date(to.getTime() - 1))) { out.push(bar); continue; }
    const key = isoDay(from);
    if (!days.has(key)) days.set(key, []);
    days.get(key)!.push(bar);
  }
  for (const [key, group] of days) {
    const next = addDays(key, 1);
    const tone = group.reduce<GanttTone>((worst, bar) => (TONE_RANK[bar.tone ?? ""] > TONE_RANK[worst] ? bar.tone ?? "default" : worst), "done");
    const texts = [...new Set(group.map((bar) => bar.text).filter(Boolean))];
    const minutes = group.reduce((sum, bar) => sum + (parseMoment(bar.finish)!.getTime() - parseMoment(bar.start)!.getTime()) / 60_000, 0);
    const hours = `${String(Number((minutes / 60).toFixed(1))).replace(".", ",")} ч`;
    const title = group.map((bar) => `${timeRange(bar)} ${bar.title || bar.text || ""}`.trim()).join("\n");
    out.push({
      start: key, finish: next, tone, title,
      text: group.length === 1 ? `${texts[0] ?? ""} · ${hours}` : `${group.length} оп. · ${hours} · ${texts.join(", ")}`,
      short: group.length === 1 ? hours : `${group.length} оп. · ${hours}`,
    });
  }
  return out;
}

export function Gantt({
  rows, labelHead, holidays = [], shift, days = 21, dayWidth = 34, mergeDay = false, week, onWeekChange, now, empty, lead,
}: GanttProps) {
  const [ownWeek, setOwnWeek] = useState(0);
  const shown = week ?? ownWeek;
  const setWeek = (next: number) => { if (week === undefined) setOwnWeek(next); onWeekChange?.(next); };
  const clock = now ?? shopNow();
  const today = serverDay(clock);
  const day0 = weekStart(clock, shown);
  const off = new Set(holidays);
  const scale = Array.from({ length: days }, (_, index) => addDays(day0, index));
  const width = days * dayWidth;
  // Ширина дорожки: подпись полосы — целиком или никакой.
  const lane = useRef<HTMLDivElement>(null);
  const [laneWidth, setLaneWidth] = useState(0);
  const hasRows = rows.length > 0;
  useEffect(() => {
    const node = lane.current;
    if (!node) return;
    const measure = () => setLaneWidth(node.getBoundingClientRect().width);
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, [hasRows]);
  // Positions in % of the track: the track fills the free width, never narrower than days × dayWidth.
  const pct = (value: number) => `${(value / days) * 100}%`;
  const background = scale.map((day, index) => {
    const holiday = weekdayOf(day) === 0 || weekdayOf(day) === 6 || off.has(day);
    if (!holiday) return null;
    return <i key={index} className="gantt-bg off"
      data-day={day} style={{ left: pct(index), width: pct(1) }} />;
  });

  function drawBar(bar: GanttBar, index: number, deadline: string | null | undefined) {
    const from = parseMoment(bar.start);
    const to = parseMoment(bar.finish);
    if (!from || !to) return null;
    const a = Math.max(0, dayOffset(from, day0, shift));
    const z = Math.min(days, dayOffset(to, day0, shift));
    if (z <= 0 || a >= days || z < a) return null;
    const late = finishesLate(bar, deadline);
    const tone = late ? "late" : bar.tone && bar.tone !== "default" ? bar.tone : "";
    const title = `${bar.title ?? ""}${late ? " · позже дедлайна" : ""}`;
    const fraction = (z - a) / days;
    const fits = (text: string) => (laneWidth > 0 ? fraction * laneWidth >= textPx(text) : fraction >= 0.045);
    const text = bar.text ?? "";
    const shown = !text || fits(text) ? text : bar.short && fits(bar.short) ? bar.short : "";
    return <span key={index} className={`gantt-bar ${tone}`.trim()} title={title || (shown === text ? undefined : text)}
      style={{ left: pct(a), width: `max(4px, ${pct(z - a)})` }}>{shown}</span>;
  }

  // «Сейчас» — по часам внутри дня, в той же шкале, что и полосы (смена календаря цеха на всю ширину дня).
  const nowAt = dayOffset(clock, day0, shift);
  const nowMinutes = shopMinutes(clock);
  const nowLine = nowAt >= 0 && nowAt <= days && daysBetween(day0, today) >= 0 && daysBetween(day0, today) < days
    ? <i className="gantt-now" data-testid="gantt-now" title={`Сейчас ${String(Math.floor(nowMinutes / 60)).padStart(2, "0")}:${String(nowMinutes % 60).padStart(2, "0")}`} style={{ left: pct(nowAt) }} /> : null;

  function drawDeadline(deadline: string | null | undefined) {
    const end = deadlineEnd(deadline);
    if (!end) return null;
    const x = dayOffset(end, day0, shift);
    if (x <= 0 || x > days) return null;
    return <span className="gantt-mark" data-testid="gantt-deadline" title={`Дедлайн ${dayMonth(serverDay(parseMoment(deadline)!))}`} style={{ left: `calc(${pct(x)} - 2px)` }} />;
  }

  return <div className="gantt">
    <div className="gantt-nav" role="group" aria-label="Неделя">
      {lead}
      <span className="gantt-period">{dayMonth(scale[0])}–{dayMonth(scale[scale.length - 1])}</span>
      <button type="button" className="secondary small" onClick={() => setWeek(shown - 1)}>← неделя</button>
      <button type="button" className="secondary small" onClick={() => setWeek(0)} disabled={shown === 0}>Сегодня</button>
      <button type="button" className="secondary small" onClick={() => setWeek(shown + 1)}>неделя →</button>
    </div>
    {rows.length ? <div className="gantt-wrap"><div className="gantt-grid">
      <div className="gantt-row gantt-head">
        <div className="gantt-label">{labelHead}</div>
        <div ref={lane} className="gantt-track" style={{ minWidth: width }}>{background}{scale.map((day, index) => (
          <span key={index} className={`gantt-day${day === today ? " now" : ""}`} style={{ left: pct(index), width: pct(1) }}>
            {DAY_NAMES[weekdayOf(day)]}<br />{dayMonth(day)}
          </span>
        ))}</div>
      </div>
      {rows.map((row) => {
        const late = row.bars.some((bar) => finishesLate(bar, row.deadline));
        return <div key={row.key} data-testid="gantt-row"
          className={`gantt-row${row.onClick ? " clickable" : ""}${row.dim ? " dim" : ""}${row.selected ? " selected" : ""}`}
          onClick={row.onClick} role={row.onClick ? "button" : undefined} tabIndex={row.onClick ? 0 : undefined}
          onKeyDown={row.onClick ? (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); row.onClick?.(); } } : undefined}>
          <div className="gantt-label">
            {row.label}
            {row.sublabel && <div className="gantt-sub">{row.sublabel}</div>}
            {late && <span className="gantt-late">позже дедлайна</span>}
            {row.note && <div className="gantt-note">{row.note}</div>}
          </div>
          <div className="gantt-track" style={{ minWidth: width }}>
            {background}{nowLine}
            {(mergeDay ? mergeDayBars(row.bars) : row.bars).map((bar, index) => drawBar(bar, index, row.deadline))}
            {drawDeadline(row.deadline)}
          </div>
        </div>;
      })}
    </div></div> : empty ?? null}
  </div>;
}
