/* Сервер отдаёт часть времён наивной ISO-строкой по времени сервера (Europe/Moscow, фиксированные +03:00).
   Время показываем по часам смотрящего, считая от верного момента: Берлин и цех видят каждый своё верное время.
   Только дата («2026-12-08») — календарный день, а не момент: возвращается местная дата, без сдвига поясов.
   Возвращает `Date | null`: на нераспознанную строку — null, никогда не Invalid Date. */

const SERVER_OFFSET = "+03:00";
const SERVER_ZONE = "Europe/Moscow";

export function parseServerTime(value: string | null | undefined): Date | null {
  const text = (value ?? "").trim();
  if (!text) return null;
  const dateOnly = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text);
  if (dateOnly) {
    const [year, month, day] = [Number(dateOnly[1]), Number(dateOnly[2]), Number(dateOnly[3])];
    const date = new Date(year, month - 1, day);
    return date.getFullYear() === year && date.getMonth() === month - 1 && date.getDate() === day ? date : null;
  }
  const match = /^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)\s*(Z|[+-]\d{2}(?::?\d{2})?)?$/i.exec(text);
  if (!match) return null;
  const [, day, time, zone] = match;
  let offset = SERVER_OFFSET;
  if (zone) {
    if (zone.toUpperCase() === "Z") offset = "Z";
    else {
      const digits = zone.slice(1).replace(":", "");
      offset = `${zone[0]}${digits.slice(0, 2)}:${digits.length > 2 ? digits.slice(2) : "00"}`;
    }
  }
  // Микросекунды Python («.123456») Safari не принимает — оставляем миллисекунды.
  const fixed = time.replace(/\.(\d+)/, (_all, fraction: string) => `.${fraction.slice(0, 3).padEnd(3, "0")}`);
  const result = new Date(`${day}T${fixed}${offset}`);
  return Number.isNaN(result.getTime()) ? null : result;
}

const two = (value: number) => String(value).padStart(2, "0");

/** Что угодно, что обозначает момент: строка сервера, Date, миллисекунды. */
export type MomentInput = string | number | Date | null | undefined;

const DATE_ONLY = /^\d{4}-\d{2}-\d{2}$/;

/** Момент как Date: строка читается по правилам сервера (наивная — Москва), число и Date — как есть. */
export function toMoment(value: MomentInput): Date | null {
  if (value instanceof Date) return Number.isNaN(value.getTime()) ? null : value;
  if (typeof value === "number") return Number.isFinite(value) ? new Date(value) : null;
  return parseServerTime(value);
}

const FORMATS = new Map<string, Intl.DateTimeFormat>();

/** Части момента по часам смотрящего; `timeZone` не задан — пояс браузера (задают его только тесты). */
function viewerParts(date: Date, timeZone?: string): Record<string, string> {
  let format = FORMATS.get(timeZone ?? "");
  if (!format) {
    format = new Intl.DateTimeFormat("ru-RU", {
      year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone,
    });
    FORMATS.set(timeZone ?? "", format);
  }
  const parts: Record<string, string> = {};
  for (const part of format.formatToParts(date)) parts[part.type] = part.value;
  return parts;
}

const isDateOnly = (value: MomentInput) => typeof value === "string" && DATE_ONLY.test(value.trim());

/** Момент по часам смотрящего: «09.12 15:05». Только дата — календарный день как есть («09.12»); нераспознанное — как есть. */
export function formatServerMoment(value: MomentInput, timeZone?: string): string {
  const date = toMoment(value);
  if (!date) return value === null || value === undefined ? "" : String(value);
  if (isDateOnly(value)) return `${two(date.getDate())}.${two(date.getMonth() + 1)}`;
  const p = viewerParts(date, timeZone);
  return `${p.day}.${p.month} ${p.hour}:${p.minute}`;
}

/** Момент с годом по часам смотрящего: «09.12.2026 15:05». Только дата — «09.12.2026» без сдвига. */
export function formatServerDateTime(value: MomentInput, timeZone?: string): string {
  const date = toMoment(value);
  if (!date) return value === null || value === undefined ? "" : String(value);
  if (isDateOnly(value)) return `${two(date.getDate())}.${two(date.getMonth() + 1)}.${date.getFullYear()}`;
  const p = viewerParts(date, timeZone);
  return `${p.day}.${p.month}.${p.year} ${p.hour}:${p.minute}`;
}

/** Только часы и минуты момента по часам смотрящего: «15:05»; нераспознанное и «только дата» — пусто. */
export function formatServerClock(value: MomentInput, timeZone?: string): string {
  const date = toMoment(value);
  if (!date || isDateOnly(value)) return "";
  const p = viewerParts(date, timeZone);
  return `${p.hour}:${p.minute}`;
}

/** Календарный день момента по часам смотрящего: «2026-12-09»; для «только даты» — она же, без сдвига. Нераспознанное — "". */
export function viewerDay(value: MomentInput, timeZone?: string): string {
  const date = toMoment(value);
  if (!date) return "";
  if (isDateOnly(value)) return String(value).trim();
  const p = viewerParts(date, timeZone);
  return `${p.year}-${p.month}-${p.day}`;
}

/** Календарный день цеха (Москва) для момента: «2026-12-10». По нему считаются «сегодня» / «просрочено» от календарной даты
 *  (срок 11.12 — это московская дата): вечером в Берлине срок «сегодня» не становится «завтра». */
export function serverDay(value: MomentInput): string {
  return viewerDay(value, SERVER_ZONE);
}

/** Момент для поля `datetime-local` («2026-12-10T08:00») по часам смотрящего: обратное к `localInputMoment`. */
export function toLocalInput(value: MomentInput, timeZone?: string): string {
  const date = toMoment(value);
  if (!date || isDateOnly(value)) return "";
  const p = viewerParts(date, timeZone);
  return `${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}`;
}

/** Момент как наивное время сервера (Москва) «2026-10-17T10:00» — для запросов, где сервер ждёт наивную строку.
 *  Считается от верного момента, не от часов смотрящего. */
export function toServerWall(value: MomentInput): string {
  return toLocalInput(value, SERVER_ZONE);
}

/** Поле `datetime-local` («2026-12-10T08:00») — время смотрящего — в момент с его поясом: «2026-12-10T08:00:00+01:00».
 *  Нераспознанное — пусто. */
export function localInputMoment(value: string): string {
  const date = new Date(value);
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(value) || Number.isNaN(date.getTime())) return "";
  const offset = -date.getTimezoneOffset(), size = Math.abs(offset);
  return `${value}:00${offset < 0 ? "-" : "+"}${two(Math.floor(size / 60))}:${two(size % 60)}`;
}

/** Ближайший рабочий день (пн–пт) после сегодняшнего по часам смотрящего: «2026-12-10». */
export function nextLocalWorkingDay(now = new Date()): string {
  const date = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  do { date.setDate(date.getDate() + 1); } while ([0, 6].includes(date.getDay()));
  return `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())}`;
}
