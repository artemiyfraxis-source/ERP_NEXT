import { parseDecimal } from "./decimalInput";
import { etkDocOperations } from "./etkDocOps";
import { formatNumber } from "./format";
import { etkPressRequired, heightBounds } from "./Ob099Setup";
import { applicatorCodes, applicatorKey, nameCodes, plainKey } from "./Ob099Queue";

/** Наладка станка без связи одним окном (RD7, 10.12.2026; макет technology/03): у каждого параметра — что нужно по ЭТК
 *  задания (норма и допуск), что стоит на станке и что настроено; итог — одним словом, пока набирают. Чистые правила;
 *  экран — `MachineSetupWindow.tsx`. Допуск берётся только из ЭТК: резка — «Длина по КД» и «Допуск реза»
 *  (`lengthKd`, `cutTolerance`), пресс — высота обжима, клемма и аппликатор из записей обжима (`etkPressRequired`).
 *  Без допуска значение не судится (как на сервере: `press_setup_check` «nominal_only»). */

const EPS = 0.0005;
/** Границы без хвостов двоичной арифметики: 9,7 − 0,2 = 9,5, а не 9,4999…. */
const round = (value: number) => Math.round(value * 1e6) / 1e6;

/** Норма числом: номинал и границы (обе или одна), единица и текст «как в ЭТК». */
export interface Norm { nominal: number | null; min: number | null; max: number | null; unit: string; text: string }
/** Что требует ЭТК для одного параметра: число с допуском или имя (клемма, аппликатор). */
export type Need = { kind: "number"; norm: Norm } | { kind: "name"; text: string; applicator: boolean };

const NUMBER = "([+-]?\\d+(?:[.,]\\d+)?)";
/** Число со знаком: «+5», «-0,2», «−0,2» (parseDecimal знака не берёт). */
const number = (text: string) => {
  const plain = text.replace(/\s+/g, "").replace(/^\u2212/, "-");
  const negative = plain.startsWith("-");
  const value = parseDecimal(plain.replace(/^[+-]/, ""));
  return value === null ? null : negative ? -value : value;
};
const stripUnit = (text: string) => text.replace(/\s*(мм|mm)\.?\s*$/i, "").trim();

/** «4855мм» + «0…+5 мм» → 4855, 4855…4860; «±0,2» → ±; «2,45–2,55» и «2,50 ± 0,05» — сами по себе. Не разобрать — null. */
export function parseNorm(nominalText: string, toleranceText = "", unit = "мм"): Norm | null {
  const nominalClean = stripUnit(nominalText ?? "");
  const range = new RegExp(`^${NUMBER}\\s*[–—-]\\s*${NUMBER}$`).exec(nominalClean);
  if (range) {
    const min = number(range[1]), max = number(range[2]);
    return min === null || max === null ? null : { nominal: null, min, max, unit, text: `${nominalClean} ${unit}`.trim() };
  }
  const plusMinus = new RegExp(`^${NUMBER}\\s*±\\s*${NUMBER}$`).exec(nominalClean);
  if (plusMinus) {
    const base = number(plusMinus[1]), delta = number(plusMinus[2]);
    return base === null || delta === null ? null : { nominal: base, min: round(base - delta), max: round(base + delta), unit, text: `${nominalClean} ${unit}`.trim() };
  }
  const nominal = number(nominalClean);
  if (nominal === null) return null;
  const tolerance = stripUnit(toleranceText ?? "");
  const shown = (value: number) => formatNumber(value, { digits: 3 });
  if (!tolerance) return { nominal, min: null, max: null, unit, text: `${shown(nominal)} ${unit}`.trim() };
  const symmetric = new RegExp(`^±\\s*${NUMBER}$`).exec(tolerance);
  if (symmetric) {
    const delta = number(symmetric[1]);
    return delta === null ? null : { nominal, min: round(nominal - delta), max: round(nominal + delta), unit, text: `${shown(nominal)} ± ${shown(delta)} ${unit}`.trim() };
  }
  const span = new RegExp(`^${NUMBER}\\s*(?:…|\\.\\.\\.|\\.\\.|[–—])\\s*${NUMBER}$`).exec(tolerance);
  if (span) {
    const low = number(span[1]), high = number(span[2]);
    if (low === null || high === null) return null;
    return { nominal, min: round(nominal + low), max: round(nominal + high), unit, text: `${shown(nominal)} ${unit} (${tolerance})` };
  }
  return { nominal, min: null, max: null, unit, text: `${shown(nominal)} ${unit}` };
}

/** «4 855,0–4 860,0 мм», «от 2,45 мм», «—» без допуска. */
export function boundsText(norm: Norm): string {
  const shown = (value: number) => formatNumber(value, { digits: 3 });
  if (norm.min !== null && norm.max !== null) return `${shown(norm.min)}–${shown(norm.max)} ${norm.unit}`.trim();
  if (norm.min !== null) return `от ${shown(norm.min)} ${norm.unit}`.trim();
  if (norm.max !== null) return `до ${shown(norm.max)} ${norm.unit}`.trim();
  return "";
}

export type Verdict = "в допуске" | "вне допуска" | "совпадает" | "не совпадает" | "";

/** Итог одного поля по набранному: число — по границам (без границ не судится), имя — по списку ЭТК
 *  (аппликатор — любой код «S5/M5/A2», кириллица = латиница). Пусто или не число — без итога. */
export function judge(need: Need | null, typed: string): Verdict {
  const text = (typed ?? "").trim();
  if (!need || !text) return "";
  if (need.kind === "name") {
    if (!need.text || need.text.includes(":")) return "";
    const fits = need.applicator ? applicatorCodes(need.text).has(applicatorKey(text)) : nameCodes(need.text).has(plainKey(text));
    return fits ? "совпадает" : "не совпадает";
  }
  const value = parseDecimal(text);
  const { min, max } = need.norm;
  if (value === null || (min === null && max === null)) return "";
  return (min === null || value >= min - EPS) && (max === null || value <= max + EPS) ? "в допуске" : "вне допуска";
}

export const isBad = (verdict: Verdict) => verdict === "вне допуска" || verdict === "не совпадает";

/** Параметр модели наладки → что требует ЭТК операции `position` документа. Только то, что ЭТК говорит однозначно. */
export function needsFromEtk(document: Record<string, unknown> | null | undefined, position: number): Record<string, Need> {
  const result: Record<string, Need> = {};
  const operation = etkDocOperations(document ?? null).find((item) => item.position === position) as { fields?: Record<string, unknown> } | undefined;
  const fields = (operation?.fields ?? {}) as Record<string, unknown>;
  const lengthKd = typeof fields.lengthKd === "string" || typeof fields.lengthKd === "number" ? String(fields.lengthKd) : "";
  if (lengthKd) {
    const norm = parseNorm(lengthKd, typeof fields.cutTolerance === "string" ? fields.cutTolerance : "");
    if (norm) result.length_mm = { kind: "number", norm };
  }
  const press = etkPressRequired(document, position);
  if (press) {
    const bounds = heightBounds(press.crimpHeight);
    if (bounds) result.crimp_height_mm = { kind: "number", norm: { nominal: null, min: bounds[0], max: bounds[1], unit: "мм", text: press.crimpHeight } };
    else if (press.crimpHeight && !press.crimpHeight.includes(":")) {
      const norm = parseNorm(press.crimpHeight);
      if (norm) result.crimp_height_mm = { kind: "number", norm };
    }
    if (press.applicator && !press.applicator.includes(":")) result.applicator = { kind: "name", text: press.applicator, applicator: true };
    if (press.terminal && !press.terminal.includes(",")) result.contact = { kind: "name", text: press.terminal, applicator: false };
  }
  return result;
}

/** Отличие для «как есть»: что требовалось (с допуском), что стояло, что записано — то, что ждёт сервер. */
export interface Deviation { parameter: string; required: string; on_machine: string; recorded: string }

export function needText(need: Need): string {
  if (need.kind === "name") return need.text;
  const bounds = boundsText(need.norm);
  return bounds && need.norm.nominal !== null ? `${need.norm.text}, ${bounds}` : need.norm.text || bounds;
}
