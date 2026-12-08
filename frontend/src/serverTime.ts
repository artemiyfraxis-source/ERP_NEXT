/* Сервер отдаёт часть времён наивной ISO-строкой по времени сервера (Europe/Moscow, фиксированные +03:00).
   Время показываем по часам смотрящего, считая от верного момента: Берлин и цех видят каждый своё верное время. */

const SERVER_OFFSET = "+03:00";

/** Строка без пояса считается московской (+03:00); с «Z» или смещением — как есть; только дата — полночь +03:00. */
export function parseServerTime(value: string): Date {
  const text = value.trim();
  if (/^\d{4}-\d{2}-\d{2}$/.test(text)) return new Date(`${text}T00:00:00${SERVER_OFFSET}`);
  const hasZone = /(Z|[+-]\d{2}(:?\d{2})?)$/i.test(text.slice(10));
  return new Date(hasZone ? text : `${text.replace(" ", "T")}${SERVER_OFFSET}`);
}
