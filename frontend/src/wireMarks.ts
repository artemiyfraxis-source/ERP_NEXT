/*
 * Марка провода: ОДНО правило сравнения для генератора и для ЭТК (14.12.2026). Это порт backend/app/modules/references/wire_marks.py:
 * поведение должно совпадать до символа. Держат вместе ОБЩИЕ тестовые случаи — backend/tests/techcards/fixtures/wire-mark-cases.json,
 * их читают и pytest (test_wire_mark_cases.py), и vitest (wireMarks.test.ts). Меняется правило — меняются оба файла и случаи.
 *
 *  - mark_words: регистр и «ё», три знака умножения между числами (x / х / ×), десятичные запятая и точка, «мм / мм2 / мм²»
 *    после числа, знаки препинания; пробелы и дефисы не считаются;
 *  - цвет в конце названия («…, черный») отделяется (цвет палитры) и выбирает строку этого цвета;
 *  - покрытие («серебро / золото / натур / прозр») отделяется, только если у марки есть строка с таким «Цветом»;
 *  - ведущее родовое слово («Кабель RG316», «Провод ПВВС 4х0,35») не часть марки: закрытый список GENERIC_LEADING_NOUNS, слово
 *    отбрасывается с обеих сторон до сравнения;
 *  - одно перечисленное написание типа: «Силикон / Силиконовый / Силиконовый провод» + AWG;
 *  - две строки с одним нормализованным названием — не совпадение; марка, которая только добавляет слова, — «похожая», не берётся.
 */
import { PALETTE } from "./wireColors";
import { coreParts } from "./coreSchemes";

export const TYPE_SYNONYMS: Array<[RegExp, string]> = [
  [/^силикон(?:овый)?(?:\s+провод)?\s+(?=\d+\s*awg(?![\p{L}\p{N}_]))/u, "силиконовый провод "],
];

/** Родовое слово в самом начале названия: «Кабель RG316» — это марка «RG316». Закрытый список (как в wire_marks.py); слово целиком:
 *  «Кабель-канал», «Проводник» не в списке; название из одного такого слова остаётся как есть. */
export const GENERIC_LEADING_NOUNS = new Set(["кабель", "провод", "шнур"]);

const MULTIPLY = /(?<=\d)\s*[xх×]\s*(?=\d)/g;
const DECIMAL_DOT = /(?<=\d)\.(?=\d)/g;
const UNIT = /(?<=\d)\s*мм(?:2|²)?(?![\p{L}\p{N}_])/gu;
const PUNCTUATION = /(?<!\d)[,;.:]|[,;.:](?!\d)/g;

const words = (text: string): string[] => text.split(/\s+/).filter(Boolean);

/** Слова марки в едином написании: «ПВВС 4x0,35мм,» и «пввс 4×0,35» → ["пввс", "4x0,35"]. */
export function markWords(text: unknown): string[] {
  let parts = words(String(text ?? "").toLowerCase().replace(/ё/g, "е"));
  if (parts.length > 1 && GENERIC_LEADING_NOUNS.has(parts[0].replace(/[,;.:]+$/, ""))) parts = parts.slice(1);
  let value = parts.join(" ");
  for (const [pattern, spelling] of TYPE_SYNONYMS) value = value.replace(pattern, spelling);
  value = value.replace(MULTIPLY, "x").replace(DECIMAL_DOT, ",").replace(UNIT, "").replace(PUNCTUATION, " ");
  return words(value).map((item) => item.replace(/-/g, "")).filter(Boolean);
}

/** `markWords` одним ключом (пробелы не считаются). */
export const markKey = (text: unknown): string => markWords(text).join("");

/** Ключ строки справочника: нижний регистр без пробелов и дефисов (domain.cable_key). */
export const cableKey = (value: unknown): string => String(value ?? "").toLowerCase().replace(/[\s-]/g, "");

const foldColour = (text: unknown): string => String(text ?? "").toLowerCase().replace(/ё/g, "е").replace(/[.\s]+/g, " ").trim();

const SINGLE = new Map<string, string>();
for (const color of PALETTE) for (const key of [color.name, ...color.aliases]) SINGLE.set(foldColour(key), color.name);

/** Название цвета палитры («серебро» → «серебристый»); пара, PE или не цвет — null (core_colors.wire_colour_name). */
const wireColourName = (text: unknown): string | null => SINGLE.get(foldColour(text)) ?? null;

/** Цвет в конце названия провода (core_colors.is_wire_name_colour): только кириллица, слова от трёх букв, цвет палитры. */
function isWireNameColour(text: string): boolean {
  const folded = foldColour(text);
  if (folded.length < 3 || !/^[а-я]+(?:[-/ ][а-я]+)*$/.test(folded)) return false;
  return folded.split(/[-/ ]/).every((piece) => piece.length >= 3) && coreParts(folded) !== null;
}

const trimSeparators = (text: string): string => text.replace(/^[ ,;]+|[ ,;]+$/g, "");

/** (марка, цвет) названия провода: «ПВВС 4x0,35мм, черный» → ["ПВВС 4x0,35мм", "черный"]. */
export function splitColour(label: unknown): [string, string] {
  const parts = words(String(label ?? ""));
  for (const count of [2, 1]) {
    if (parts.length > count) {
      const tail = trimSeparators(parts.slice(-count).join(" "));
      if (isWireNameColour(tail)) return [parts.slice(0, -count).join(" ").replace(/[ ,;]+$/, ""), tail];
    }
  }
  return [String(label ?? "").trim(), ""];
}

export const FINISHES = new Set(["золотистый", "серебристый", "натуральный", "прозрачный"]);
const SIMILAR_LIMIT = 3;

/** Слова после марки — покрытие, которого нет «Цветом» ни у одной строки марки. */
function finishMismatch(rest: unknown, rowColours: unknown[]): boolean {
  const finish = wireColourName(trimSeparators(words(String(rest ?? "")).join(" ")));
  return finish !== null && FINISHES.has(finish) && !rowColours.some((colour) => wireColourName(colour) === finish);
}

export type WireMatch = { key: string; colour: string; similar: string[] };
const NONE: WireMatch = { key: "", colour: "", similar: [] };

/** Every word of `list` is a whole word of `rowWords`, in the same order. */
function inOrder(list: string[], rowWords: string[]): boolean {
  let at = 0;
  return list.every((word) => {
    while (at < rowWords.length) if (rowWords[at++] === word) return true;
    return false;
  });
}

const compare = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);

/** Нормализованный индекс марок (WireMarks): ключ строки (`cableKey` марки) по `markKey`, слова каждой марки — для «похожих». */
export class WireMarks {
  private byKey = new Map<string, Set<string>>();
  private wordsOf = new Map<string, { words: string[]; shown: string }>();
  private colours = new Map<string, unknown[]>();

  constructor(marks: Array<[string, string]>, colours: Record<string, unknown[]> = {}) {
    for (const [key, values] of Object.entries(colours)) this.colours.set(key, [...values]);
    for (const [key, mark] of marks) {
      if (!key) continue;
      const own = markKey(mark);
      if (!this.byKey.has(own)) this.byKey.set(own, new Set());
      this.byKey.get(own)!.add(key);
      if (!this.wordsOf.has(key)) this.wordsOf.set(key, { words: markWords(mark), shown: words(String(mark)).join(" ") });
    }
  }

  /** Индекс строк справочника ({mark, color}): ключ — `cableKey(mark)`, цвета строк одной марки собраны вместе. */
  static ofRows(rows: Array<{ mark?: string; color?: string }>): WireMarks {
    const colours: Record<string, unknown[]> = {};
    for (const row of rows) (colours[cableKey(row.mark)] ||= []).push(row.color);
    return new WireMarks(rows.map((row) => [cableKey(row.mark), String(row.mark ?? "")]), colours);
  }

  /** Ключ строки по названию провода (всё название, потом без цвета); иначе ближайшие марки, что только добавляют слова. */
  find(label: unknown): WireMatch {
    const [mark, colour] = splitColour(label);
    for (const [text, tail] of [[label, ""], [mark, colour]] as Array<[unknown, string]>) {
      const keys = [...(this.byKey.get(markKey(text)) ?? [])];
      if (keys.length === 1) {
        const key = keys[0];
        if (finishMismatch(tail, this.colours.get(key) ?? [])) return { ...NONE, similar: [this.wordsOf.get(key)!.shown] };
        return { key, colour: tail, similar: [] };
      }
      if (keys.length > 1) return { ...NONE, similar: keys.map((key) => this.wordsOf.get(key)!.shown).sort(compare).slice(0, SIMILAR_LIMIT) };
    }
    const own = markWords(mark);
    if (own.length < 2) return { ...NONE };
    const seen = new Set<string>();
    const similar: Array<[number, string]> = [];
    for (const row of this.wordsOf.values()) {
      const extra = Math.abs(row.words.length - own.length);
      const adds = row.words.length > own.length && inOrder(own, row.words);
      const leads = row.words.length < own.length && row.words.every((word, at) => word === own[at]);
      const id = `${extra}\u0000${row.shown}`;
      if ((adds || leads) && !seen.has(id)) {
        seen.add(id);
        similar.push([extra, row.shown]);
      }
    }
    similar.sort((a, b) => a[0] - b[0] || compare(a[1], b[1]));
    return { ...NONE, similar: similar.slice(0, SIMILAR_LIMIT).map((item) => item[1]) };
  }
}

/** Строка одной марки, которую берёт читатель: строка цвета `colour`, иначе первая (domain.pick_wire_row). */
export function pickWireRow<T extends { color?: string }>(rows: T[], colour: string): T | null {
  const wanted = colourKey(colour);
  if (wanted) {
    const hit = rows.find((row) => colourKey(row.color) === wanted);
    if (hit) return hit;
  }
  return rows[0] ?? null;
}

const colourKey = (value: unknown): string => words(String(value ?? "").toLowerCase().replace(/ё/g, "е")).join(" ");
