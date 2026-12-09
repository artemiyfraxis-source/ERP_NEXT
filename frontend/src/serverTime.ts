/* Сервер отдаёт часть времён наивной ISO-строкой по времени сервера (Europe/Moscow, фиксированные +03:00).
   Время показываем по часам смотрящего, считая от верного момента: Берлин и цех видят каждый своё верное время.
   Только дата («2026-12-08») — календарный день, а не момент: возвращается местная дата, без сдвига поясов.
   Возвращает `Date | null`: на нераспознанную строку — null, никогда не Invalid Date. */

const SERVER_OFFSET = "+03:00";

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

/** Момент сервера по часам смотрящего: «09.12 15:05»; нераспознанное — как есть. */
export function formatServerMoment(value: string | null | undefined): string {
  const date = parseServerTime(value);
  return date ? `${two(date.getDate())}.${two(date.getMonth() + 1)} ${two(date.getHours())}:${two(date.getMinutes())}` : String(value ?? "");
}

/** Только часы и минуты момента сервера по часам смотрящего: «15:05»; нераспознанное — пусто. */
export function formatServerClock(value: string | null | undefined): string {
  const date = parseServerTime(value);
  return date ? `${two(date.getHours())}:${two(date.getMinutes())}` : "";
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
