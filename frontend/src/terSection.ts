/*
 * Строка терминала под провод. Один артикул в БД.ТЕР бывает записан несколькими действующими строками — на разные сечения, у каждой своя длина зачистки.
 * На лист опрессовки сервер берёт строку по сечению провода; генератор берёт длину станку из неё же. Правила сервера — `wire_section`,
 * `row_wire_section`, `fold_wire_section` и `terminal_record_for_section` в references/technology.py, `wire_row_finder` в workflows/techcard_build.py. Общие
 * примеры — __fixtures__/terSections.json, их читают terSection.test.ts и backend/tests/references/test_ter_sections.py.
 */
import { cableKey, pickWireRow, WireMarks } from "./wireMarks";

/** Сечение провода: AWG и мм²; 0 — не известно. */
export type Section = { awg: number; mm2: number };
type Sized = { awgFrom: string; awgTo: string; mm2From: string; mm2To: string };

/** Медь по AWG, мм² (сервер: WIRE_AWG_MM2). */
const AWG_MM2 = new Map([[30, 0.05], [28, 0.08], [26, 0.13], [24, 0.2], [22, 0.33], [20, 0.52], [18, 0.82], [16, 1.31], [14, 2.08], [12, 3.31], [10, 5.26]]);
const num = (value: unknown): number => { const n = Number(String(value ?? "").trim().replace(",", ".")); return Number.isFinite(n) ? n : 0; };
const nearestAwg = (mm2: number): number => {
  const [awg, gap] = [...AWG_MM2].map(([size, own]): [number, number] => [size, Math.abs(Math.log(own / mm2))]).reduce((best, next) => (next[1] < best[1] ? next : best));
  return gap < 0.35 ? awg : 0;
};
/** Сечение по ГОСТ → AWG цеха; 1 мм² обжимают как 18 AWG. */
const awgTable = (gostAwg: Record<string, number> | null | undefined) => new Map([...Object.entries(gostAwg || {}).map(([mm2, awg]): [number, number] => [num(mm2), awg]), [1, 18]]);

function ofName(name: string, table: Map<number, number>): Section {
  const awg = /(\d{1,2})\s*AWG/i.exec(name);
  if (awg) return { awg: Number(awg[1]), mm2: AWG_MM2.get(Number(awg[1])) ?? 0 };
  const mm2 = num(/(\d+(?:[.,]\d+)?)\s*мм[2²]/i.exec(name)?.[1])
    || name.split(/\s+/).filter((word) => /^\d+(?:[.,]\d+)?$/.test(word)).map(num).find((n) => n >= 0.03 && n <= 16) || 0;
  return { awg: mm2 ? table.get(mm2) ?? nearestAwg(mm2) : 0, mm2 };
}
function ofRow(row: { awg?: string; mm2?: string } | null, table: Map<number, number>): Section {
  const awg = /^\s*(\d{1,2})\s*(?:AWG)?\s*$/i.exec(row?.awg ?? ""), mm2 = Math.max(0, num(row?.mm2));
  return awg ? { awg: Number(awg[1]), mm2: mm2 || (AWG_MM2.get(Number(awg[1])) ?? 0) } : { awg: table.get(mm2) ?? 0, mm2 };
}

/** Строка базы проводов, по которой сервер узнаёт сечение провода без сечения в названии: только с его маркой — всё название или название без цвета в конце (цвет выбирает
 *  строку). Похожая марка и артикул поставщика строки не дают. */
export function wireRowFinder<T extends { mark: string; color?: string }>(rows: readonly T[]): (name: string) => T | null {
  const byKey = new Map<string, T[]>();
  for (const row of rows) { const key = cableKey(row.mark); if (key) byKey.set(key, [...(byKey.get(key) ?? []), row]); }
  const marks = new WireMarks([...byKey].map(([key, own]) => [key, own[0].mark]), Object.fromEntries([...byKey].map(([key, own]) => [key, own.map((row) => row.color)])));
  return (name) => { const found = marks.find(name); return found.key ? pickWireRow(byKey.get(found.key)!, found.colour) : null; };
}

/** Сечение провода: по названию, нет его там — по строке базы проводов. `folded` — жила сложена под контактом: сечение вдвое больше. */
export function sectionOf(name: string, row: { awg?: string; mm2?: string } | null, gostAwg: Record<string, number> | null | undefined, folded = false): Section {
  const table = awgTable(gostAwg), named = ofName(name, table), own = named.awg || named.mm2 ? named : ofRow(row, table);
  const copper = own.mm2 || (AWG_MM2.get(own.awg) ?? 0);
  if (!folded || !copper) return own;
  const mm2 = Math.round(copper * 2000) / 1000;
  return { awg: own === named && own.awg ? nearestAwg(mm2) : table.get(mm2) ?? 0, mm2 };
}

/** Входит ли провод в строку. Мм² сервер сверяет с допуском 10 %; 1e-9 — двоичная запись дробей, у него они десятичные. */
function fits(row: Sized, { awg, mm2 }: Section): boolean {
  const [awgFrom, awgTo, from, to] = [row.awgFrom, row.awgTo, row.mm2From, row.mm2To].map(num);
  if (awg && awgFrom && awgTo) return awg >= Math.min(awgFrom, awgTo) && awg <= Math.max(awgFrom, awgTo);
  return !!mm2 && !!from && !!to && mm2 >= Math.min(from, to) * 0.9 - 1e-9 && mm2 <= Math.max(from, to) * 1.1 + 1e-9;
}
const oneSize = (from: string, to: string) => !!num(from) && num(from) === num(to);

/** Строки, в которые провод входит; есть среди них строка ровно на одно сечение — только такие. Сервер берёт из них первую. Ни одной — пусто. */
export function rowsForSection<T extends Sized>(rows: readonly T[], section: Section): T[] {
  const fitting = rows.filter((row) => fits(row, section)), exact = fitting.filter((row) => oneSize(row.awgFrom, row.awgTo) || oneSize(row.mm2From, row.mm2To));
  return exact.length ? exact : fitting;
}

/** На какие провода строка: «30–26 AWG», «0,5–1,5 мм²»; не записано — «сечение не записано». */
export function rowSizes(row: Sized): string {
  const text = (...ends: string[]) => [...new Set(ends.map((end) => (end || "").trim()).filter(Boolean))].join("–");
  const awg = text(row.awgFrom, row.awgTo), mm2 = text(row.mm2From, row.mm2To);
  return awg ? `${awg} AWG` : mm2 ? `${mm2} мм²` : "сечение не записано";
}
