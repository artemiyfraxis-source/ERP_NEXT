import { sharedContact, withMark } from "./crimpContact";
import { parseDecimal } from "./decimalInput";
import { etkDocOperations } from "./etkDocOps";
import { formatNumber } from "./format";
import { lineNeeds, type LineEtk, type Need, type QueueLine } from "./machineWorkModel";
import { etkPressRequired, togetherOf, type PressRequired } from "./Ob099Setup";
import { applicatorCodes, applicatorKey, nameCodes, plainKey } from "./Ob099Queue";
import { etalonsOf, etalonsTogether, recordedTogether, sameWires, type Etalon } from "./pressEtalons";
import { boundsText, inBounds, parseNorm } from "./setupTolerance";

/** Наладка станка без связи одним окном (RD7, 10.12.2026; макет technology/03): у каждого параметра — что нужно
 *  выбранной работе (норма и допуск), что стоит на станке и что настроено; итог — одним словом, пока набирают. Чистые
 *  правила; экран — `MachineSetupWindow.tsx`. «Нужно» — от строки очереди (провод, клемма, длина, разделка А/Б, диаметры
 *  слоёв, высота обжима — `lineNeeds`, то же, что сверяет карточка станка), допуск — из ЭТК её операции; без строки
 *  (задание наладки) — из самой ЭТК. Разбор допуска — общий с сервером (`setupTolerance.ts`). Без допуска число не
 *  судится (как на сервере: «только номинал»), но пустое там, где норма есть, — «не записано» (сервер считает так же). */

export { boundsText, parseNorm } from "./setupTolerance";
export type { Need } from "./machineWorkModel";

/** Что требует ЭТК операции `position` сама по себе (задание наладки без строки очереди): длина реза с допуском,
 *  у пресса — высота обжима, клемма и аппликатор из записей обжима, провода одного контакта. Только однозначное. */
export function needsFromEtk(document: Record<string, unknown> | null | undefined, position: number | null): Record<string, Need> {
  const result: Record<string, Need> = {};
  if (position === null) return result;
  const operation = etkDocOperations((document ?? null) as never).find((item) => item.position === position) as { fields?: Record<string, unknown> } | undefined;
  const fields = (operation?.fields ?? {}) as Record<string, unknown>;
  const lengthKd = typeof fields.lengthKd === "string" || typeof fields.lengthKd === "number" ? String(fields.lengthKd) : "";
  if (lengthKd) {
    const norm = parseNorm(lengthKd, typeof fields.cutTolerance === "string" ? fields.cutTolerance : "");
    if (norm) result.length_mm = { kind: "number", norm };
  }
  const press = etkPressRequired(document, position);
  if (press) {
    if (press.crimpHeight && !press.crimpHeight.includes(":")) {
      const norm = parseNorm(press.crimpHeight);
      if (norm) result.crimp_height_mm = { kind: "number", norm, ...(press.crimpNote ? { note: press.crimpNote } : {}) };
    }
    if (press.applicator && !press.applicator.includes(":")) result.applicator = { kind: "name", text: press.applicator, applicator: true };
    if (press.terminal && !press.terminal.includes(",")) result.contact = { kind: "name", text: press.terminal, applicator: false };
    if (press.together?.wire) result.wire = { kind: "name", text: press.together.wire, applicator: false, together: true };
  }
  return result;
}

/** «Нужно» выбранной работы: от строки очереди (с допуском из ЭТК), чего строка не задаёт — из ЭТК операции. */
export function sourceNeeds(line: QueueLine | null, keys: ReadonlySet<string>, etk: LineEtk | null): Record<string, Need> {
  return { ...needsFromEtk(etk?.document, etk?.position ?? null), ...lineNeeds(line, keys, etk).needs };
}

/** Работа обжимает несколько проводов в одном контакте: записи обжима строки очереди (нет строки или записей в ней — ЭТК операции) и высота каждой словами. null — таких контактов у неё нет. */
export function sourceTogether(line: QueueLine | null, etk: LineEtk | null): PressRequired["together"] | null {
  const crimps = line?.kind === "step" ? line.row.crimp ?? [] : [];
  if (!crimps.length) return etkPressRequired(etk?.document, etk?.position ?? -1)?.together ?? null;
  return !crimps.some((crimp) => sharedContact(crimp.section ?? "")) ? null
    : togetherOf(crimps.map((crimp) => ({ wire: crimp.wire, section: crimp.section, height: crimp.crimp_height, note: crimp.crimp_height_note, gap: crimp.gap })));
}

/** Имена проводов работы — у строки очереди, без неё — в ЭТК: по ним кабель узнаёт свой эталон, даже если в имени есть «х» и «+». */
export function sourceWires(line: QueueLine | null, etk: LineEtk | null): string[] {
  if (line?.kind === "cut") return [line.row.wire_name ?? "", line.row.wire ?? ""];
  const crimps = line?.row.crimp ?? [];
  return crimps.length ? crimps.map((crimp) => `${crimp.wire ?? ""} ${crimp.section ?? ""}`) : [etkPressRequired(etk?.document, etk?.position ?? -1)?.wire ?? ""];
}

/** Эталон, чьё число окно показывает там, где у работы своей нормы нет. Один провод в контакте — последний эталон станка, как раньше, но не записанный для нескольких вместе; у нескольких — только
 *  записанный ровно для них: за всю операцию (`etalon`) — когда она обжимает только их, иначе (`partly`) — строкой со своими проводами; `missing` — чего нет, строкой окна (клемма ещё не
 *  известна — ничего). */
export function sourceEtalon<T extends Etalon>(references: T[], together: PressRequired["together"] | null, contact: string, applicator: string, wires: string[] = []): { etalon: T | null; partly: T | null; missing: string } {
  if (!together) return { etalon: [...references].sort((a, b) => b.created_at.localeCompare(a.created_at)).find((item) => !recordedTogether(item, wires)) ?? null, partly: null, missing: "" };
  const own = etalonsTogether(etalonsOf(references, contact, applicator), together.crimps), last = own?.offered[0] ?? null;
  return { etalon: own?.whole ? last : null, partly: own?.whole ? null : last, missing: (contact && own?.missing) || "" };
}

export type Verdict = "в допуске" | "вне допуска" | "совпадает" | "не совпадает" | "не записано" | "";

/** Параметр, у которого сервер считает пустое при номинале без допуска отличием (`press_setup_check`: высота обжима). */
const REQUIRED_NOMINAL = new Set(["crimp_height_mm"]);

/** Итог одного поля по набранному: число — по границам (без границ не судится), имя — по списку ЭТК (аппликатор — любой
 *  код «S5/M5/A2», кириллица = латиница). Пусто там, где у этой работы есть норма (допуск или имя), — «не записано»;
 *  пусто при одном номинале (диаметры слоёв и т. п.) — не обязательно, кроме высоты обжима пресса (как на сервере);
 *  не число — без итога. `key` — параметр модели. */
export function judge(need: Need | null, typed: string, key = ""): Verdict {
  const text = (typed ?? "").trim();
  if (!need) return "";
  if (need.kind === "name" && (!need.text || need.text.includes(":"))) return "";
  if (!text) return need.kind === "number" && need.norm.min === null && need.norm.max === null && !REQUIRED_NOMINAL.has(key) ? "" : "не записано";
  if (need.kind === "name") {
    const fits = need.applicator ? applicatorCodes(need.text).has(applicatorKey(text)) : need.together ? sameWires(need.text, text) : nameCodes(need.text).has(plainKey(text));
    return fits ? "совпадает" : "не совпадает";
  }
  const value = parseDecimal(text);
  const { min, max } = need.norm;
  if (value === null || (min === null && max === null)) return "";
  return inBounds(value, min, max) ? "в допуске" : "вне допуска";
}

export const isBad = (verdict: Verdict) => verdict === "вне допуска" || verdict === "не совпадает" || verdict === "не записано";

/** Отличие для «как есть»: что требовалось (с допуском), что стояло, что записано — то, что ждёт сервер. */
export interface Deviation { parameter: string; required: string; on_machine: string; recorded: string }

export function needText(need: Need): string {
  if (need.kind === "name") return need.text;
  const bounds = boundsText(need.norm);
  return withMark(bounds && need.norm.nominal !== null ? `${need.norm.text}, ${bounds}` : need.norm.text || bounds, need.note);
}

/** Нужно по ЭТК в ячейке: номинал числом («4 855 мм») или как в ЭТК («2,45–2,55 мм»), имя — как есть. */
export function needShown(need: Need): string {
  if (need.kind === "name") return need.text;
  return need.norm.nominal !== null ? `${formatNumber(need.norm.nominal, { digits: 3 })} ${need.norm.unit}`.trim() : need.norm.text;
}

/** Порядок строк таблицы (ревью 10.12): сначала то, что нужно выбранной работе, потом то, что стоит на станке; без
 *  нормы и без значения — свёрнуто внизу («Ещё параметры · N»), если сверху есть что-то кроме одной строки. Внутри групп —
 *  порядок модели наладки. */
export function orderRows<T extends { key: string }>(rows: T[], hasNeed: (row: T) => boolean, hasValue: (row: T) => boolean): { shown: T[]; more: T[] } {
  const needed = rows.filter(hasNeed);
  const valued = rows.filter((row) => !hasNeed(row) && hasValue(row));
  const rest = rows.filter((row) => !hasNeed(row) && !hasValue(row));
  // Ни нормы, ни значения ни у одного параметра (новый станок, наладка без задания) — сворачивать нечего: форма целиком.
  if (needed.length + valued.length <= 1) return { shown: rows, more: [] };
  return { shown: [...needed, ...valued], more: rest };
}

/** Почему «Записать» недоступна при отличиях: «1 вне допуска: длина реза — поправьте и сделайте пробную». */
export function badText(bad: { label: string; verdict: Verdict }[]): string {
  if (!bad.length) return "";
  const kinds = new Set(bad.map((item) => item.verdict));
  const head = kinds.size === 1 ? `${bad.length} ${bad[0].verdict}` : `${bad.length} не по ЭТК`;
  const list = bad.map((item) => `${item.label.toLocaleLowerCase("ru")}${kinds.size > 1 ? ` (${item.verdict})` : ""}`).join(", ");
  const what = kinds.has("не записано") && kinds.size === 1 ? "впишите" : "поправьте и сделайте пробную";
  return `${head}: ${list} — ${what}`;
}
