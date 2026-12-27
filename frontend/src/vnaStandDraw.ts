/* Рисунок тракта ВАЦ: какой конец детали куда смотрит и сколько места достаётся каждой колонке. Без вёрстки и без React.
   Сервер присылает концы одной строкой («3,5 мм розетка – SMA вилка») — отдельных полей серии и пола в ответе ещё нет. */

/** Конец детали: серия как её видит человек, вилка или розетка, угловой. */
export interface Face { series: string; male: boolean; angled: boolean }

/** Серия словами человека: в реестре «3.5mm», на экране «3,5 мм» (то же, что `series_text` сервера). */
const seriesText = (series: string): string => {
  const plain = series.toUpperCase().replace(",", ".").replace("ММ", "MM").replace(/\s/gu, "");
  return plain === "3.5MM" ? "3,5 мм" : plain === "2.92MM" ? "2,92 мм" : series;
};
export function parseFace(text: string | null | undefined): Face | null {
  const match = /^(.+?)\s+(вилка|розетка)(.*)$/u.exec((text ?? "").trim());
  return match ? { series: seriesText(match[1]), male: match[2] === "вилка", angled: /углов/u.test(match[3]) } : null;
}
/** Два конца по порядку реестра (сторона 1, сторона 2); не читаются — null. */
export function parseFaces(text: string | null | undefined, faces?: string[] | null): [Face, Face] | null {
  const parts = faces?.length === 2 ? faces : (text ?? "").split(/\s+–\s+/u).map((part) => part.replace(/,\s.*$/u, ""));
  if (parts.length !== 2) return null;
  const one = parseFace(parts[0]), two = parseFace(parts[1]);
  return one && two ? [one, two] : null;
}

/** SMA, 3,5 мм и 2,92 мм стыкуются между собой (то же правило, что у сервера: `mating_key`). */
const matingKey = (series: string): string => /^(3,5 мм|2,92 мм|SMA)$/u.test(series) ? "SMA" : series;
/** Конец серии портов ВАЦ (SMA / 3,5 мм): остальные серии подключают через переход или в паре. */
export const isPortSeries = (face: Face | null | undefined): boolean => Boolean(face && matingKey(face.series) === "SMA");
export const mates = (a: Face | null | undefined, b: Face | null | undefined): boolean =>
  Boolean(a && b && matingKey(a.series) === matingKey(b.series) && a.male !== b.male);
export const sameFace = (a: Face, b: Face): boolean => a.series === b.series && a.male === b.male;

/** Деталь на схеме: какой конец смотрит к порту ВАЦ (`inner`), какой к изделию (`outer`); `side` — номер стороны перехода у порта. */
export interface Placed { inner: Face | null; outer: Face | null; side: 1 | 2 | null }

/** Снимаемый переход: стыкуется только одной стороной — ею и стоит; одинаковые концы — как объявил оператор (правило сервера). */
export function placeLink(faces: [Face, Face] | null, before: Face | null, port: 1 | 2, reversed: boolean | null | undefined): Placed {
  const declared: 1 | 2 | null = reversed == null ? null : (port === 1) !== reversed ? 1 : 2;   // null — сторону никто не называл: и мы не называем
  if (!faces) return { inner: null, outer: null, side: declared };
  const one = mates(before, faces[0]), two = mates(before, faces[1]);
  const side = one !== two ? (one ? 1 : 2) : declared, at = side ?? (port === 1 ? 1 : 2);
  return { inner: faces[at - 1], outer: faces[2 - at], side };
}
/** Сторона звена словами сервера: у порта 1 «как измерен» — стороной 1 к ВАЦ, у порта 2 — стороной 2. */
export const reversedOf = (placed: Pick<Placed, "side">, port: 1 | 2): boolean | null => placed.side === null ? null : (port === 1) !== (placed.side === 1);
/** Чем порт кончается, если снять всё съёмное: концом постоянного перехода, без него — концом кабеля. */
export function planeOf(cable: [Face, Face] | null, adapter: [Face, Face] | null, hasAdapter: boolean): Face | null {
  const fixed = placeFixed(cable, adapter);
  return hasAdapter ? fixed.adapter.outer : fixed.cable.outer;
}
/** Стыковка сторону не определяет (подходят обе или ни одна, концы неизвестны) — её решает оператор. */
export const sideOpen = (faces: [Face, Face] | null, before: Face | null): boolean => !faces || mates(before, faces[0]) === mates(before, faces[1]);
/** Старый сервер не говорит, можно ли развернуть переход (`turnable`): тогда — если концы одинаковы. */
export const turnable = (faces: [Face, Face] | null): boolean => !faces || sameFace(faces[0], faces[1]);

/** Кабель и постоянный переход порта: к изделию смотрит конец, которым деталь не держится за соседнюю. */
export function placeFixed(cable: [Face, Face] | null, adapter: [Face, Face] | null): { cable: Placed; adapter: Placed } {
  const none: Placed = { inner: null, outer: null, side: 1 };
  const as = (faces: [Face, Face] | null, inner: 0 | 1): Placed => faces ? { inner: faces[inner], outer: faces[1 - inner], side: inner === 0 ? 1 : 2 } : none;
  if (!cable || !adapter) {
    // Порты ВАЦ — N: у порта тот конец кабеля, что серии N; иначе порядок реестра.
    return { cable: as(cable, cable && cable[1].series === "N" && cable[0].series !== "N" ? 1 : 0), adapter: as(adapter, adapter && adapter[0].male && !adapter[1].male ? 1 : 0) };
  }
  for (const out of [1, 0] as const) for (const inner of [0, 1] as const) {
    if (mates(cable[out], adapter[inner])) return { cable: as(cable, out === 1 ? 0 : 1), adapter: as(adapter, inner) };
  }
  return { cable: as(cable, 0), adapter: as(adapter, 0) };
}

/** Ширины колонок схемы, px. `fold`: 0 — всё полностью; 1 — кабель свёрнут до номера; 2 — кабель и постоянный переход — одни номера.
 *  Место для второго и третьего перехода берётся сначала у того, что внутри калибровки: его оператор не трогает. */
export interface SchemeColumns { fold: 0 | 1 | 2; label: number; cable: number; adapter: number; plane: number; link: number; item: number; end: number; needs: number }
export function schemeColumns(width: number, row: number, one: number, two: number, nut = 22, named = false): SchemeColumns {
  const links = one + two, unit = row / 13;   // текст мерится кеглем строки, рисунок — размером гайки
  const base = { label: Math.max(58 * unit, nut * 2.65), plane: nut * 0.62, end: nut * 2.25 };
  const own = 107 * unit ** 1.5, tight = 102 * unit ** 1.5, room = Math.max(148 * unit, nut * 5.9);   // «ADP1A-35M-35F» целиком и просвет до соседнего артикула (рядом свёрнутый кабель — без просвета); обе стороны изделия рядом
  const keys = named ? 188 * unit : 0;   // под изделием рядом «+ На порт 1» и «+ На порт 2» целиком
  interface Step { fold: 0 | 1 | 2; cable: number; adapter: number; least: number; item: number }
  const steps: Step[] = [
    { fold: 0, cable: nut * 5.5, adapter: Math.max(own, nut * 4.3), least: nut * 6.2, item: room },
    { fold: 0, cable: nut * 4.6, adapter: Math.max(own, nut * 3.7), least: links > 2 ? nut * 4.6 : nut * 6.2, item: room },
    { fold: 1, cable: nut * 2.35, adapter: Math.max(tight, nut * 3.6), least: 98 * unit, item: Math.max(144 * unit, nut * 5.6) },
    { fold: 2, cable: 0, adapter: nut * 2.8, least: 98 * unit, item: nut * 5 }];
  const needs = (step: Step) => base.label + base.end + 2 * (step.cable + step.adapter + base.plane) + links * step.least + Math.max(step.item, keys);
  const step = width > 0 ? steps.find((one) => needs(one) <= width) ?? steps[3] : steps[0];
  const link = links ? Math.min(links > 2 ? Math.max(104 * unit, nut * 4.8) : Math.max(137 * unit, nut * 6.26), step.least + Math.max(0, width - needs(step)) / links) : 0;
  return { ...base, fold: step.fold, cable: step.cable, adapter: step.adapter, link, item: Math.max(step.item, keys), needs: needs(step) };
}
