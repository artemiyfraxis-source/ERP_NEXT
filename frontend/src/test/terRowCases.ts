/*
 * Выдуманные строки терминала и провода: ряд случайный, но от одного зерна всегда один и тот же. По нему генератор сверяется с поиском сервера: из какой строки
 * станок берёт длину зачистки, из той лист опрессовки берёт нормы. Тот же ряд строит backend/tests/references/ter_row_cases.py, там же — ответы сервера
 * (__fixtures__/terRowAnswers.json). Меняется ряд здесь — меняется и там: одинаковость держит `rowCasesHash`.
 */
export type CaseRow = { article: string; awgFrom: string; awgTo: string; mm2From: string; mm2To: string; strip: string };
export type CaseCable = { mark: string; color: string; supplier: string; awg: string; mm2: string };
export type RowCase = { asked: string; wire: string; gost: boolean; folded: boolean; rows: CaseRow[]; cables: CaseCable[] };

export const CASE_GOST: Record<string, number> = { "0.2": 24, "0.35": 22, "0.5": 20, "0.75": 18, "1": 17, "1.5": 16, "2.5": 14 };
const AWG = ["32", "30", "28", "26", "24", "22", "20", "18", "16", "14"], MM2 = ["0,05", "0.08", "0,12", "0,2", "0,35", "0.5", "0,75", "1", "1,5", "2,5"];
const STRIPS = ["2,0-2,5", "2,5", "3,0 - 3,5", "3.5 мм", "5–6", "6,35 - 7,62 (справочно)", "", "4,0"], ASKED = ["X-1.5", "x-1.5", "JST X-1.5", "X -1.5"];
const WIRES = [...AWG.map((size) => `UL1007 ${size} AWG`), ...AWG.slice(0, 6).map((size) => `UL1061 ${size}AWG красный`), ...MM2.map((size) => `МГТФ ${size}`),
  "НВ4 0,30", "ПВ-3 1,0 мм²", "Провод красный", "Провод красный", "Провод монтажный", "Провод монтажный"];

/** mulberry32: 32-битные целые, в JavaScript и в Python ряд один. */
function random(seed: number): () => number {
  let state = seed >>> 0;
  return () => { state = (state + 0x6d2b79f5) >>> 0; let t = Math.imul(state ^ (state >>> 15), 1 | state); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
}

export function rowCases(seed: number, count: number): RowCase[] {
  const next = random(seed), pick = <T,>(list: readonly T[]): T => list[Math.floor(next() * list.length)], chance = (part: number) => next() < part;
  const pair = (list: readonly string[]): [string, string] => { const from = pick(list), to = pick(list); return chance(0.3) ? [from, from] : [from, to]; };
  return Array.from({ length: count }, () => {
    const asked = pick(ASKED), exact = asked.toLowerCase() === "x-1.5";
    const rows = Array.from({ length: pick([1, 2, 2, 2, 3]) }, (): CaseRow => {
      // Записан иначе («X 1.5») — другая строка: сервер берёт её, только когда записанной буква в букву нет.
      const article = chance(0.85) ? pick(["X-1.5", "x-1.5"]) : exact ? pick(["X 1.5", "Y-2.0"]) : "Y-2.0";
      const [awgFrom, awgTo] = chance(0.7) ? pair(AWG) : ["", ""], [mm2From, mm2To] = chance(0.6) ? pair(MM2) : ["", ""];
      return { article, awgFrom, awgTo, mm2From, mm2To, strip: pick(STRIPS) };
    });
    const wire = pick(WIRES), gost = chance(0.5), folded = chance(0.15);
    const cable = (mark: string, supplier = ""): CaseCable => ({ mark, color: pick(["", "красный"]), supplier, awg: pick(["", "24", "22 AWG"]), mm2: pick(["", "0,35", "0,3", "0,75"]) });
    const kind = Math.floor(next() * 5);
    const cables = kind === 0 ? [] : kind === 1 ? [cable(wire)] : kind === 2 ? [cable(wire), cable(wire)] : kind === 3 ? [cable("Другой-7", wire.split(" ")[0])] : [cable(`${wire}-0,66`)];
    return { asked, wire, gost, folded, rows, cables };
  });
}

/** Отпечаток ряда (FNV-1a): тот же, что у ряда сервера. */
export function rowCasesHash(cases: readonly RowCase[]): string {
  let hash = 0x811c9dc5;
  for (const item of cases) {
    const text = [item.asked, item.wire, item.gost ? "1" : "0", item.folded ? "1" : "0", ...item.rows.map((row) => [row.article, row.awgFrom, row.awgTo, row.mm2From, row.mm2To, row.strip].join(";")),
      ...item.cables.map((row) => [row.mark, row.color, row.supplier, row.awg, row.mm2].join(";"))].join("|");
    for (let at = 0; at < text.length; at++) hash = Math.imul(hash ^ text.charCodeAt(at), 16777619) >>> 0;
  }
  return hash.toString(16).padStart(8, "0");
}
