// Одно читаемое время для людей — на экране и в печати ТК: «48 с», «3 мин 20 с», «48 мин», «9 ч 10 мин».
// Правила округления и единицы — в etkRoute.formatDuration (ЭТК и схема ПФ уже печатают так); здесь только вход в секундах,
// неразрывный пробел между числом и единицей и пустая строка там, где времени в карте нет (0, пусто, не число).
import { formatDuration } from "./etkRoute";

const NBSP = " ";

/** Время в минутах; пусто для null / NaN / ≤ 0 (никаких выдуманных значений). */
export function minutesText(minutes: number | string | null | undefined): string {
  const value = typeof minutes === "string" ? Number(minutes.trim().replace(",", ".")) : minutes;
  if (typeof value !== "number" || !Number.isFinite(value) || value <= 0) return "";
  return formatDuration(value).replace(/ /g, NBSP);
}

/** Время в секундах (в карте — `times.operation_seconds`); пусто для null / NaN / ≤ 0. */
export function secondsText(seconds: number | string | null | undefined): string {
  const value = typeof seconds === "string" ? Number(seconds.trim().replace(",", ".")) : seconds;
  return typeof value === "number" && Number.isFinite(value) && value > 0 ? minutesText(value / 60) : "";
}
