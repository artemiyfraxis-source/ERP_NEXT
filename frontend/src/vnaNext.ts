import type { VswrSerialRow } from "./api";

/* Какое изделие КБ мерить следующим — одно правило для окна стенда, прежнего окна и списка изделий (обход 26.12.2026: стенд предлагал
   забракованное КБ1.4 и пропускал вернувшееся из доработки КБ1.2). Порядок — по номеру, как в очереди «Ждут замера» и карточке задания. */

/** `to_measure` — ответ сервера (`vna_waiting.awaits_measurement`, то же у очереди ВАЦ и окна КБ): не мерили, негоден, неполный или мерили
 *  до доработки, а изделие «В работе». Старый сервер его не присылает. */
export type BenchSerial = VswrSerialRow & { to_measure?: boolean };

export function awaitsMeasure(serial: BenchSerial): boolean {
  if (serial.to_measure !== undefined) return serial.to_measure;
  const enough = serial.latest && (serial.latest.verdict === "pass" || serial.latest.verdict === "held");
  return serial.in_sample !== false && (!enough || Boolean(serial.vswr_gap)) && (!serial.status || serial.status === "В работе");
}

/** Первое по номеру изделие, которое ждёт замера, кроме текущего; null — мерить нечего. */
export function nextSerial(serials: BenchSerial[], current: number): BenchSerial | null {
  return [...serials].sort((left, right) => left.position - right.position)
    .find((serial) => serial.position !== current && awaitsMeasure(serial)) ?? null;
}

/** Слово у изделия без замера, которое сейчас не мерят: «брак», «на доработке», «принято ОТК»; ждёт замера — "". */
export const notMeasuredWord = (serial: BenchSerial): string => serial.latest || awaitsMeasure(serial) ? ""
  : serial.status && serial.status !== "В работе" ? serial.status.replace(/^[А-ЯЁ](?=[а-яё])/u, (letter) => letter.toLowerCase()) : serial.in_sample === false ? "" : "не ждёт замера";
