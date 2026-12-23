import type { EtkCardVersion } from "./api";
import { formatDayMonth } from "./format";
import { serverDay, toMoment } from "./serverTime";

/* Откуда карточка операции ЭТК (владелец 17.10: «если карта берётся без изменений — она должна идти из базы данных, а не
   копией»): backend etk_live отдаёт у операции `card_source` и дату `card_changed_at`. */
// Прежний сервер писал правку операции стенным временем своего пояса (UTC+3, без летнего времени): строкой «21.12.2026
// 15:25» в `edited.at`, а `card_changed_at` / `changed_at` правки — той же строкой в виде ISO без пояса. Новый сервер
// пишет момент с поясом. Отметка без пояса — всегда прежняя.
const OLD_TEXT = /^(\d{2})\.(\d{2})\.(\d{4})\s+(\d{2}):(\d{2})$/;
const OLD_ISO = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::\d{2}(?:\.\d+)?)?$/;
/** Смещение прежнего сервера от UTC, минут. */
const OLD_SERVER_OFFSET_MIN = 180;

/** Момент правки операции ЭТК из любой записи сервера; не момент (только дата, текст, пусто) — null. */
export function etkEditMoment(value: unknown): Date | null {
  const text = String(value ?? "").trim();
  const old = OLD_TEXT.exec(text), iso = OLD_ISO.exec(text);
  const parts = old ? [old[3], old[2], old[1], old[4], old[5]] : iso ? iso.slice(1, 6) : null;
  if (!parts) return text.includes("T") || text.includes(" ") ? toMoment(text) : null;
  const [year, month, day, hour, minute] = parts.map(Number);
  return toMoment(Date.UTC(year, month - 1, day, hour, minute) - OLD_SERVER_OFFSET_MIN * 60_000);
}

/** Момент, с которого карточка такая: правка в ТК — по правилу правок, шаблон — момент сервера. */
const changedMoment = (source: string | undefined, value: string | null | undefined) =>
  source === "edited" ? etkEditMoment(value) : toMoment(value);

/** «21.12» — день цеха этого момента; не момент — дата, как записана. */
function changedDay(source: string | undefined, value: string | null | undefined): string {
  const moment = changedMoment(source, value);
  return formatDayMonth(moment ? serverDay(moment) : value);
}

export type EtkCardSource = "template" | "edited" | "snapshot";

export type EtkCardSourceFields = { card_source?: string; card_changed_at?: string };

/** Серая строка под названием операции, на экране и в печати: «правлена в ТК 17.10»,
 *  «копия на момент сборки» (шаблона в базе нет). Своя операция ручной сборки и старый ответ — без `card_source`, пусто. */
export function etkCardSourceNote(operation: EtkCardSourceFields): string {
  const day = operation.card_changed_at ? changedDay(operation.card_source, operation.card_changed_at) : "";
  switch (operation.card_source) {
    // «По шаблону» — состояние по умолчанию, его не пишут: видна только правка вручную и копия без шаблона.
    case "edited": return day ? `правлена в ТК ${day}` : "правлена в ТК";
    case "snapshot": return "копия на момент сборки";
    default: return "";
  }
}

const SOURCE_ORDER = ["template", "edited", "snapshot"];

/** Одна строка на все операции ЭТК задания («Мои задания»): «по шаблону от 15.10» (разные даты — через запятую),
 *  «правлена в ТК 16.10», «копия на момент сборки», через « · ». Нет операций с источником — пусто. */
export function etkCardsNote(cards: EtkCardVersion[]): string {
  return SOURCE_ORDER.map((source) => {
    const rows = cards.filter((item) => item.source === source);
    if (!rows.length) return "";
    const days = [...new Set(rows.map((item) => changedDay(source, item.changed_at)).filter(Boolean))].join(", ");
    switch (source) {
      case "template": return days ? `по шаблону от ${days}` : "по шаблону";
      case "edited": return days ? `правлена в ТК ${days}` : "правлена в ТК";
      default: return "копия на момент сборки";
    }
  }).filter(Boolean).join(" · ");
}

/** Тот же ли момент: сервер мог записать его на начале с одним смещением, а сейчас отдать с другим — это одна и та же
 *  версия карточки. */
function sameMoment(source: string, a: string, b: string): boolean {
  const [x, y] = [changedMoment(source, a), changedMoment(source, b)];
  return x && y ? x.getTime() === y.getTime() : a === b;
}

/** Изменилась ли карточка операции ЭТК после первого «Начать»: записанная на начале версия той же операции ЭТК
 *  расходится с нынешней. «шаблон изменён после начала» / «правлена в ТК после начала»; не начинали, на начале ЭТК не
 *  было или всё как было — пусто. */
export function etkCardsChangedNote(cards?: { live: EtkCardVersion[]; started: EtkCardVersion[] | null }): string {
  if (!cards?.started) return "";
  const started = new Map(cards.started.map((item) => [item.position, item]));
  const changed = cards.live.filter((item) => {
    const was = started.get(item.position);
    return was && (was.source !== item.source || !sameMoment(item.source, was.changed_at, item.changed_at));
  });
  if (!changed.length) return "";
  return changed.some((item) => item.source === "template") ? "шаблон изменён после начала" : "правлена в ТК после начала";
}

/** Подтверждение «Сохранить также в шаблон»: правка шаблона видна во всех ЭТК с этой операцией. */
export const ETK_TO_TEMPLATE_CONFIRM =
  "Сохранить правку и в шаблон операции? Изменение сразу увидят все ЭТК с этой операцией, кроме операций, правленных в своей ТК.";
