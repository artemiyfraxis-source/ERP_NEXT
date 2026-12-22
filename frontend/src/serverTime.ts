/* Часы цеха (владелец 22.12.2026: «все ПК что есть надо переводить на Берлин»). Цех живёт по одному поясу — SHOP_ZONE,
   Europe/Berlin с летним временем; сервер называет его в `GET /api/clock` ({zone, now, today}). Всё, что экран
   показывает и печатает, и всё «сегодня» / «сейчас» — по часам цеха, на ЛЮБОМ ПК, какой бы пояс ни стоял в браузере.
   Сервер отдаёт часть времён наивной ISO-строкой — это стенное время цеха: момент из неё считается через Intl в
   SHOP_ZONE (летом +02:00, зимой +01:00; в день перевода часов — по правилам пояса).
   Только дата («2026-12-08») — календарный день, а не момент. Разбор возвращает `Date | null`: на нераспознанную
   строку — null, никогда не Invalid Date. */

/** Пояс цеха, пока сервер не назвал свой (или сервер ещё без `/api/clock`). */
export const DEFAULT_SHOP_ZONE = "Europe/Berlin";
/** Пояс цеха: из `/api/clock`, до ответа — DEFAULT_SHOP_ZONE. */
export let SHOP_ZONE = DEFAULT_SHOP_ZONE;
/** Насколько часы сервера впереди часов браузера, мс (часы ПК могут быть неверны). */
let clockOffsetMs = 0;

const DAY_MS = 86_400_000;
const two = (value: number) => String(value).padStart(2, "0");

/** «Сейчас» по часам сервера: часы браузера, поправленные на расхождение с сервером. */
export function shopNow(): Date {
  return new Date(Date.now() + clockOffsetMs);
}

/** «Сегодня» цеха: «2026-12-22». */
export function shopToday(): string {
  return serverDay(shopNow());
}

const ZONE_FORMATS = new Map<string, Intl.DateTimeFormat>();

function zoneFormat(zone: string): Intl.DateTimeFormat {
  let format = ZONE_FORMATS.get(zone);
  if (!format) {
    // en-GB — 24 часа и там, где hourCycle не знают (Chrome 70 на ТСД).
    format = new Intl.DateTimeFormat("en-GB", {
      timeZone: zone, hourCycle: "h23",
      year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit",
    });
    ZONE_FORMATS.set(zone, format);
  }
  return format;
}

/** Есть ли такой пояс у браузера. */
export function knownZone(zone: string): boolean {
  try {
    zoneFormat(zone);
    return true;
  } catch {
    return false;
  }
}

export interface WallParts { year: number; month: number; day: number; hour: number; minute: number; second: number }

/** Стенные часы момента в поясе (по умолчанию — цеха). */
// Доска и Гант спрашивают одни и те же моменты тысячи раз за отрисовку: ответы Intl запоминаются (с потолком).
const CACHE_LIMIT = 20_000;
const WALL_CACHE = new Map<string, WallParts>();
const MOMENT_CACHE = new Map<string, number>();
function remember<T>(cache: Map<string, T>, key: string, value: T): T {
  if (cache.size >= CACHE_LIMIT) cache.clear();
  cache.set(key, value);
  return value;
}

export function wallParts(moment: number | Date, zone: string = SHOP_ZONE): WallParts {
  const time = typeof moment === "number" ? moment : moment.getTime();
  const key = `${zone}|${Math.floor(time / 1000)}`;
  const known = WALL_CACHE.get(key);
  if (known) return known;
  const parts: Record<string, string> = {};
  for (const part of zoneFormat(zone).formatToParts(time)) parts[part.type] = part.value;
  return remember(WALL_CACHE, key, {
    year: Number(parts.year), month: Number(parts.month), day: Number(parts.day),
    // Старые движки без hourCycle пишут полночь как «24».
    hour: Number(parts.hour) % 24, minute: Number(parts.minute), second: Number(parts.second),
  });
}

/** Смещение пояса от UTC в момент, мс (Берлин зимой — 3 600 000). */
export function zoneOffsetMs(moment: number, zone: string = SHOP_ZONE): number {
  const p = wallParts(moment, zone);
  return Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second) - Math.floor(moment / 1000) * 1000;
}

/** Момент стенного времени пояса (по умолчанию — цеха). Час, который повторяется осенью, — первый (летний), час,
 *  которого нет весной, — по смещению до перевода (02:30 → 03:30 летнего): так же читает наивное время Python. */
export function zonedMoment(year: number, month: number, day: number, hour = 0, minute = 0, second = 0, ms = 0,
  zone: string = SHOP_ZONE): number {
  const wall = Date.UTC(year, month - 1, day, hour, minute, second, ms);
  const key = `${zone}|${wall}`;
  const known = MOMENT_CACHE.get(key);
  if (known !== undefined) return known;
  const before = wall - zoneOffsetMs(wall - DAY_MS, zone);
  const after = wall - zoneOffsetMs(wall + DAY_MS, zone);
  const fits = (moment: number) => moment + zoneOffsetMs(moment, zone) === wall;
  return remember(MOMENT_CACHE, key, fits(before) ? before : fits(after) ? after : before);
}

const DAY_PARTS = /^(\d{4})-(\d{2})-(\d{2})$/;

/** Полночь цеха, с которой начинается день «2026-12-22». */
export function shopMidnight(day: string): number {
  const [, year, month, date] = DAY_PARTS.exec(day.trim()) ?? [];
  return zonedMoment(Number(year), Number(month), Number(date));
}

/** Момент цеха: день и минуты от его полуночи по часам цеха («2026-12-22», 540 → 09:00 цеха). */
export function shopWallMoment(day: string, minutesOfDay: number): number {
  const [, year, month, date] = DAY_PARTS.exec(day.trim()) ?? [];
  return zonedMoment(Number(year), Number(month), Number(date), Math.floor(minutesOfDay / 60), minutesOfDay % 60);
}

/** Минуты от полуночи цеха для момента. */
export function shopMinutes(moment: number | Date): number {
  const p = wallParts(moment);
  return p.hour * 60 + p.minute;
}

// ── Календарные дни строкой «ГГГГ-ММ-ДД»: арифметика по UTC-полуночи — от пояса и перевода часов не зависит.
const dayUtc = (day: string) => {
  const [, year, month, date] = DAY_PARTS.exec(day.trim()) ?? [];
  return Date.UTC(Number(year), Number(month) - 1, Number(date));
};
const utcDay = (moment: number) => {
  const date = new Date(moment);
  return `${date.getUTCFullYear()}-${two(date.getUTCMonth() + 1)}-${two(date.getUTCDate())}`;
};

/** День через `count` дней: «2026-12-31», 1 → «2027-01-01». */
export function addDays(day: string, count: number): string {
  return utcDay(dayUtc(day) + count * DAY_MS);
}

/** День недели дня: 0 — воскресенье … 6 — суббота (как Date.getDay). */
export function weekdayOf(day: string): number {
  return new Date(dayUtc(day)).getUTCDay();
}

const SHORT_WEEKDAYS = ["вс", "пн", "вт", "ср", "чт", "пт", "сб"];

/** Короткое имя дня недели дня «2026-12-22» → «вт». */
export function shortWeekday(day: string): string {
  return SHORT_WEEKDAYS[weekdayOf(day)] ?? "";
}

/** Понедельник недели дня. */
export function mondayOf(day: string): string {
  return addDays(day, -((weekdayOf(day) + 6) % 7));
}

/** Сколько календарных дней от `from` до `to` (может быть меньше нуля). */
export function daysBetween(from: string, to: string): number {
  return Math.round((dayUtc(to) - dayUtc(from)) / DAY_MS);
}

/** Первое число месяца дня. */
export function monthStartOf(day: string): string {
  return `${day.slice(0, 8)}01`;
}

// ── Часы цеха с сервера: `/api/clock` при старте и раз в 10 минут.
export const CLOCK_REFRESH_MS = 10 * 60_000;

export interface ShopClockAnswer { zone?: unknown; now?: unknown; today?: unknown }

/** Принять ответ `/api/clock`: пояс (если браузер его знает) и расхождение часов сервера с браузером. `browserAt` —
 *  момент браузера, когда сервер прочёл свои часы (середина запроса). */
export function applyShopClock(answer: ShopClockAnswer, browserAt: number = Date.now()): void {
  if (typeof answer.zone === "string" && answer.zone.trim() && knownZone(answer.zone.trim())) SHOP_ZONE = answer.zone.trim();
  const server = typeof answer.now === "string" ? parseServerTime(answer.now) : null;
  if (server && !isDateOnly(answer.now as string)) clockOffsetMs = server.getTime() - browserAt;
}

/** Прочитать `/api/clock`. Сервер без него (старый релиз) или без связи — остаётся Берлин и часы браузера. */
export async function syncShopClock(load: typeof fetch = fetch): Promise<boolean> {
  try {
    const sent = Date.now();
    const response = await load("/api/clock", { credentials: "include", headers: { Accept: "application/json" } });
    const received = Date.now();
    if (!response.ok) return false;
    applyShopClock(await response.json() as ShopClockAnswer, (sent + received) / 2);
    return true;
  } catch {
    return false;
  }
}

/** Часы цеха на всё время работы страницы (main.tsx). Возвращает остановку. */
export function startShopClock(load: typeof fetch = fetch): () => void {
  void syncShopClock(load);
  const timer = setInterval(() => { void syncShopClock(load); }, CLOCK_REFRESH_MS);
  return () => clearInterval(timer);
}

/** Только для тестов: вернуть часы цеха к началу. */
export function resetShopClock(zone: string = DEFAULT_SHOP_ZONE, offsetMs = 0): void {
  SHOP_ZONE = zone;
  clockOffsetMs = offsetMs;
}

// ── Строки сервера.
export function parseServerTime(value: string | null | undefined): Date | null {
  const text = (value ?? "").trim();
  if (!text) return null;
  const dateOnly = DAY_PARTS.exec(text);
  if (dateOnly) {
    const [year, month, day] = [Number(dateOnly[1]), Number(dateOnly[2]), Number(dateOnly[3])];
    const check = new Date(Date.UTC(year, month - 1, day));
    if (check.getUTCFullYear() !== year || check.getUTCMonth() !== month - 1 || check.getUTCDate() !== day) return null;
    // Начало дня цеха: сравнения с моментами («срок прошёл») идут от полуночи цеха, а не браузера.
    return new Date(zonedMoment(year, month, day));
  }
  const match = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?\s*(Z|[+-]\d{2}(?::?\d{2})?)?$/i.exec(text);
  if (!match) return null;
  const [, y, mo, d, h, mi, s, fraction, zone] = match;
  const parts = [Number(y), Number(mo), Number(d), Number(h), Number(mi), Number(s ?? 0)];
  // Микросекунды Python («.123456») — до миллисекунд.
  const ms = fraction ? Number(fraction.slice(0, 3).padEnd(3, "0")) : 0;
  const [year, month, day, hour, minute, second] = parts;
  const probe = new Date(Date.UTC(year, month - 1, day, hour, minute, second));
  if (probe.getUTCFullYear() !== year || probe.getUTCMonth() !== month - 1 || probe.getUTCDate() !== day
    || probe.getUTCHours() !== hour || probe.getUTCMinutes() !== minute) return null;
  let moment: number;
  if (!zone) moment = zonedMoment(year, month, day, hour, minute, second, ms);
  else if (zone.toUpperCase() === "Z") moment = probe.getTime() + ms;
  else {
    const digits = zone.slice(1).replace(":", "");
    const offset = (Number(digits.slice(0, 2)) * 60 + Number(digits.slice(2) || 0)) * 60_000;
    moment = probe.getTime() + ms - (zone[0] === "-" ? -offset : offset);
  }
  return Number.isFinite(moment) ? new Date(moment) : null;
}

/** Что угодно, что обозначает момент: строка сервера, Date, миллисекунды. */
export type MomentInput = string | number | Date | null | undefined;

/** Момент как Date: строка читается по правилам сервера (наивная — время цеха), число и Date — как есть. */
export function toMoment(value: MomentInput): Date | null {
  if (value instanceof Date) return Number.isNaN(value.getTime()) ? null : value;
  if (typeof value === "number") return Number.isFinite(value) ? new Date(value) : null;
  return parseServerTime(value);
}

const isDateOnly = (value: MomentInput) => typeof value === "string" && DAY_PARTS.test(value.trim());
/** Части «только даты» — из самой строки, без поясов. */
const dateOnlyParts = (value: string) => {
  const [, year, month, day] = DAY_PARTS.exec(value.trim()) ?? [];
  return { year, month, day };
};

/** Части момента для показа: по часам цеха; `timeZone` задают только тесты и проверки другого пояса. */
function shownParts(date: Date, timeZone?: string) {
  const p = wallParts(date, timeZone ?? SHOP_ZONE);
  return { year: String(p.year), month: two(p.month), day: two(p.day), hour: two(p.hour), minute: two(p.minute) };
}

/** Момент по часам цеха: «09.12 15:05». Только дата — календарный день как есть («09.12»); нераспознанное — как есть. */
export function formatServerMoment(value: MomentInput, timeZone?: string): string {
  const date = toMoment(value);
  if (!date) return value === null || value === undefined ? "" : String(value);
  if (isDateOnly(value)) { const d = dateOnlyParts(value as string); return `${d.day}.${d.month}`; }
  const p = shownParts(date, timeZone);
  return `${p.day}.${p.month} ${p.hour}:${p.minute}`;
}

/** Момент с годом по часам цеха: «09.12.2026 15:05». Только дата — «09.12.2026» без сдвига. */
export function formatServerDateTime(value: MomentInput, timeZone?: string): string {
  const date = toMoment(value);
  if (!date) return value === null || value === undefined ? "" : String(value);
  if (isDateOnly(value)) { const d = dateOnlyParts(value as string); return `${d.day}.${d.month}.${d.year}`; }
  const p = shownParts(date, timeZone);
  return `${p.day}.${p.month}.${p.year} ${p.hour}:${p.minute}`;
}

/** Только часы и минуты момента по часам цеха: «15:05»; нераспознанное и «только дата» — пусто. */
export function formatServerClock(value: MomentInput, timeZone?: string): string {
  const date = toMoment(value);
  if (!date || isDateOnly(value)) return "";
  const p = shownParts(date, timeZone);
  return `${p.hour}:${p.minute}`;
}

/** Календарный день момента по часам цеха: «2026-12-09»; для «только даты» — она же, без сдвига. Нераспознанное — "". */
export function viewerDay(value: MomentInput, timeZone?: string): string {
  const date = toMoment(value);
  if (!date) return "";
  if (isDateOnly(value)) return String(value).trim();
  const p = shownParts(date, timeZone);
  return `${p.year}-${p.month}-${p.day}`;
}

/** Календарный день цеха для момента: «2026-12-10». По нему считаются «сегодня» / «просрочено» от календарной даты:
 *  на ПК в другом поясе срок «сегодня» не становится «завтра». */
export function serverDay(value: MomentInput): string {
  return viewerDay(value);
}

/** Календарный день, который сервер хранит моментом (срок и дата поверки прибора): новый сервер отдаёт дату
 *  («2026-12-09») — она как есть; прежний отдавал полночь своего пояса (UTC+3) моментом (в UTC —
 *  «2026-12-08T21:00:00Z»), новый может хранить полночь или полдень цеха. День цеха момента + 6 ч даёт записанный день
 *  для всех трёх (полночь на 1–2 ч восточнее — 22:00–23:00 цеха накануне, полдень — 18:00). Нераспознанное — "". */
export function recordedDay(value: string | null | undefined): string {
  const date = parseServerTime(value);
  if (!date) return "";
  if (isDateOnly(value)) return String(value).trim();
  return serverDay(date.getTime() + 6 * 3_600_000);
}

/** Момент для поля `datetime-local` («2026-12-10T08:00») по часам цеха: обратное к `localInputMoment`. */
export function toLocalInput(value: MomentInput, timeZone?: string): string {
  const date = toMoment(value);
  if (!date || isDateOnly(value)) return "";
  const p = shownParts(date, timeZone);
  return `${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}`;
}

/** Дата-время для сервера: стенное время цеха С поясом цеха в этот момент — «2026-12-23T10:00:00+01:00», летом «+02:00».
 *  Единственный способ отправить серверу момент: время без пояса прежний сервер читал бы в своём поясе (UTC+3), новый —
 *  в поясе цеха; момент со смещением оба переводят в часы цеха одинаково. Повторный осенний час различается смещением
 *  (02:30+02:00 и 02:30+01:00). Только дата («2026-12-23») уходит датой, без этого помощника. Нераспознанное — "". */
export function toServerWall(value: MomentInput): string {
  const date = toMoment(value);
  if (!date || isDateOnly(value)) return "";
  return `${toLocalInput(date)}:00${offsetText(zoneOffsetMs(date.getTime()))}`;
}

/** Смещение пояса строкой: «+01:00», «-05:00». */
export function offsetText(offsetMs: number): string {
  const minutes = Math.round(offsetMs / 60_000), size = Math.abs(minutes);
  return `${minutes < 0 ? "-" : "+"}${two(Math.floor(size / 60))}:${two(size % 60)}`;
}

/** Поле `datetime-local` («2026-12-10T08:00») — время цеха — в момент с поясом цеха: «2026-12-10T08:00:00+01:00».
 *  Нераспознанное — пусто. */
export function localInputMoment(value: string): string {
  return /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(value) ? toServerWall(value) : "";
}

/** Ближайший рабочий день (пн–пт) после сегодняшнего по часам цеха: «2026-12-10». */
export function nextLocalWorkingDay(now: MomentInput = shopNow()): string {
  let day = serverDay(now);
  do { day = addDays(day, 1); } while ([0, 6].includes(weekdayOf(day)));
  return day;
}
