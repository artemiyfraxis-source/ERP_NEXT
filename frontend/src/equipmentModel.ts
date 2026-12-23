import type { CrimpSeries, EquipmentRole, TechOperationRecord } from "./api";
import { formatRecordedDay } from "./format";

export function instrumentFieldValue(key: string, passport: TechOperationRecord["instrument_passport"], bound = false): string | undefined {
  if (!bound && !passport) return undefined;
  if (["Заводской номер", "Серийный номер"].includes(key)) return passport?.serial_number || "—";
  if (key === "Поверка") return passport ? passport.verification_number || passport.status : "Связь требует проверки";
  if (key === "Дата поверки") return passport ? formatRecordedDay(passport.verified_at) : "—";
  return undefined;
}

/** БД.ОБ as models: units of one machine («ОБ.070.1…8») are one row of the list and one card (owner 12.10.2026).
    Backend twin of the numbering: `references/equipment.py`. */

export const CRIMP_TOOL_TYPE = "Обжимной инструмент";
export const MATRIX_TYPE = "Матрицы";
// «Аппликаторы» (owner 29.10.2026): every БД.ТЕР «Аппликатор» code is an applicator of one of three kinds —
// M: ОТП format, pre-stripped wires only; A: for automatic machines; S: crimps unstripped wires.
export const APPLICATOR_TYPE = "Аппликаторы";
export const MEASURING_TYPE = "Средства измерений";
export const SUPPORTING_TYPE = "Обеспечивающее оборудование";
export const CRIMP_TYPES = [CRIMP_TOOL_TYPE, MATRIX_TYPE, APPLICATOR_TYPE];
/** All three M/S/A code kinds of БД.ТЕР belong to applicators. */
export const crimpTypeOfCode = (_code: string) => APPLICATOR_TYPE;
const APPLICATOR_KINDS: Record<string, string> = { M: "ОТП", A: "Автомат", S: "С зачисткой" };
/** The applicator kind by the code's letter, as in the old terminal sheet («Пневма Автомат» / «ОТР» / «С зачисткой»): «M10» → «ОТП»; no code — empty. */
export const applicatorKindOf = (code: string) => APPLICATOR_KINDS[code.trim().charAt(0).toUpperCase()] ?? "";
export const codeOf = (model: EquipmentModel) => model.items.map((item) => pick(item.fields, CODE_KEY)).find(Boolean) ?? "";
export const NAME_KEYS = ["Наменование", "Наименование", "Полное наименование ", "Полное наименование"];
export const CODE_KEY = "Код в базе терминалов";
export const TOOL_KEY = "Для инструмента";
export const TARGETS_KEY = "Обжимает (серии разъёмов)";
export const INV_KEY = "Инв. номер";

export const pick = (fields: Record<string, string>, ...keys: string[]) => {
  for (const key of keys) {
    const value = String(fields[key] ?? "").trim();
    if (value) return value;
  }
  return "";
};
export const typeOf = (record: TechOperationRecord) => {
  const type = pick(record.fields, "Тип", "obType") || "Без типа";
  return type === "Инструмент" && pick(record.fields, "Подтип") === CRIMP_TOOL_TYPE ? CRIMP_TOOL_TYPE : type;
};
export const nameOf = (record: TechOperationRecord) => pick(record.fields, ...NAME_KEYS, "baseValue");
export const baseOf = (record: TechOperationRecord) => pick(record.fields, "Для базы", "baseValue");
/** «Для базы» for the screen: the stored value is «артикул/наименование» (a match key — never rewritten), the label reads
    «Наименование (артикул)», an empty part dropped («/Станок намоточный» → «Станок намоточный»). */
export function baseLabel(base: string): string {
  const text = String(base ?? "").trim();
  const at = text.indexOf("/");
  if (at < 0) return text;
  const article = text.slice(0, at).trim();
  const name = text.slice(at + 1).trim();
  return article && name ? `${name} (${article})` : name || article;
}
export const invOf =(record: TechOperationRecord) => typeOf(record) === APPLICATOR_TYPE
  ? pick(record.fields, CODE_KEY).replace(/\s+/g, "").toUpperCase() : pick(record.fields, INV_KEY);
export const articleOf = (record: TechOperationRecord) => pick(record.fields, "Артикул");
export const makerOf = (record: TechOperationRecord) => pick(record.fields, "Производитель").replace(/^-+$/, "");
export const placeOf = (record: TechOperationRecord) => pick(record.fields, "Расположение");
export const norm = (value: string) => value.trim().toLocaleLowerCase("ru-RU").replace(/\s+/g, " ");

export interface Inventory { prefix: string; base: number; baseText: string; suffix: string }
export function parseInventory(value: string): Inventory | null {
  const code = /^\s*([AMSams])(\d{1,3})(?:\.(\d+))?\s*$/.exec(value);
  if (code) return { prefix: code[1].toUpperCase(), base: Number(code[2]), baseText: code[2], suffix: code[3] ?? "" };
  const match = /^\s*([A-Za-zА-Яа-яЁё]+)\.\s*(\d+)(?:\.(\d+|[A-Za-zА-Яа-яЁё]))?\s*$/.exec(value);
  return match ? { prefix: `${match[1].toUpperCase()}.`, base: Number(match[2]), baseText: match[2], suffix: (match[3] ?? "").toUpperCase() } : null;
}
/** Sort key of an inventory number: prefix, model, unit («ОБ.79.10» after «ОБ.79.9»); the unnumbered ones last. */
export function inventoryOrder(a: string, b: string): number {
  const x = parseInventory(a), y = parseInventory(b);
  if (!x || !y) return x ? -1 : y ? 1 : a.localeCompare(b, "ru");
  const unit = (item: Inventory) => (item.suffix === "" ? 0 : /^\d+$/.test(item.suffix) ? Number(item.suffix) : 9999);
  return x.prefix.localeCompare(y.prefix, "ru") || x.base - y.base || unit(x) - unit(y);
}

/** «ОБ.070.1–8» for a run of units, «ОБ.044» for one, «ОБ.025, ОБ.026» for two numbers of different models. */
export function inventoryRange(numbers: string[]): string {
  const sorted = [...new Set(numbers.filter(Boolean))].sort(inventoryOrder);
  if (sorted.length <= 1) return sorted[0] ?? "";
  const first = parseInventory(sorted[0]), last = parseInventory(sorted[sorted.length - 1]);
  if (first && last && first.prefix === last.prefix && first.base === last.base && /^\d+$/.test(last.suffix)) {
    return sorted.length === 2 ? sorted.join(", ") : `${sorted[0]}–${last.suffix}`;
  }
  return sorted.length === 2 ? sorted.join(", ") : `${sorted[0]} … ${sorted[sorted.length - 1]}`;
}

export interface EquipmentModel {
  key: string;
  /** Stable id of the model (БД.ОБ `equipment_model_id`); empty for records the server did not tag. */
  id: string;
  role: EquipmentRole;
  /** Код «Группы на экране» (БД.ОБ); null — «авто» (по названию и операциям). */
  screenGroup: string | null;
  items: TechOperationRecord[]; // units, by inventory number
  name: string;
  article: string;
  maker: string;
  type: string;
  places: string[];
  base: string;
}

/** One model = the server's `equipment_model_id` (owner 05.11.2026: links by id, not by name + article + maker).
    A record without an id (old payload, tests) falls back to name + article + maker; a nameless one stands alone. */
export function groupModels(records: TechOperationRecord[]): EquipmentModel[] {
  const byKey = new Map<string, TechOperationRecord[]>();
  for (const record of records) {
    const name = nameOf(record);
    const key = record.equipment_model_id ? `m:${record.equipment_model_id}`
      : name ? `${norm(name)}|${norm(articleOf(record))}|${norm(makerOf(record))}` : `#${record.id}`;
    byKey.set(key, [...(byKey.get(key) ?? []), record]);
  }
  return [...byKey.entries()].map(([key, items]) => {
    const sorted = [...items].sort((a, b) => inventoryOrder(invOf(a), invOf(b)));
    const first = sorted[0];
    return {
      key, id: first.equipment_model_id ?? "", role: sorted.find((item) => item.equipment_role)?.equipment_role ?? "operational",
      screenGroup: sorted.find((item) => item.equipment_screen_group)?.equipment_screen_group ?? null,
      items: sorted, name: nameOf(first), article: articleOf(first), maker: makerOf(first), type: typeOf(first),
      places: [...new Set(sorted.map(placeOf).filter(Boolean))], base: baseOf(first),
    };
  });
}

export const ROLE_LABELS: Record<EquipmentRole, string> = { operational: "Операционное", supporting: "Обеспечивающее" };

/** Rows of the БД.ОП that name a model in the column that suits its type. */
export function operationField(type: string): string {
  if (type === MATRIX_TYPE) return "Апликаторы / модули";
  if (type === "Инструмент" || type === CRIMP_TOOL_TYPE) return "Инструмент";
  return "Машина";
}
export const OP_LINK_COLUMNS = ["Машина", "Инструмент", "Апликаторы / модули"];

/** The operations of a model: by the ids of their cells (`equipment_links`); only a list the server did not tag
    (no operation carries `equipment_links`) falls back to the «Для базы» text. */
export function operationsOfModel(model: EquipmentModel, operations: TechOperationRecord[]): TechOperationRecord[] {
  if (model.role === "supporting") return [];
  if (model.id && operations.some((op) => op.equipment_links)) {
    return operations.filter((op) => op.equipment_links?.some((link) => link.model_id === model.id));
  }
  const base = norm(model.base);
  if (!base) return [];
  return operations.filter((op) => OP_LINK_COLUMNS.some((column) => norm(op.fields[column] ?? "") === base));
}

/** Units a supporting unit serves, as records (unknown ids dropped). */
export function servedUnits(unit: TechOperationRecord, records: TechOperationRecord[]): TechOperationRecord[] {
  const ids = new Set(unit.serves_unit_ids ?? []);
  return records.filter((record) => ids.has(record.id)).sort((a, b) => inventoryOrder(invOf(a), invOf(b)));
}
/** Supporting units that serve this unit (the reverse of «Обслуживает»). */
export function servedBy(unit: TechOperationRecord, records: TechOperationRecord[]): TechOperationRecord[] {
  return records.filter((record) => record.serves_unit_ids?.includes(unit.id)).sort((a, b) => inventoryOrder(invOf(a), invOf(b)));
}

/** The crimp-tool record of a model: the unit that owns the code, else the first one. */
export function crimpRecord(model: EquipmentModel): TechOperationRecord {
  return model.items.find((item) => pick(item.fields, CODE_KEY)) ?? model.items[0];
}

export function parseTargets(value: string): Array<{ kind: string; key: string; label: string }> {
  try {
    const items = JSON.parse(value || "[]") as Array<Record<string, string>>;
    return Array.isArray(items) ? items.filter((item) => item?.key).map((item) => ({ kind: item.kind ?? "", key: item.key, label: item.label ?? item.key })) : [];
  } catch { return []; }
}

/** Contact articles across all linked series; series/manual labels only when there are no articles. */
export function crimpLines(model: EquipmentModel, byCode: Record<string, CrimpSeries[]>) {
  const articles = new Map<string, boolean>();
  const series = new Map<string, boolean>();
  const covered = new Set<string>();
  const normalized = (text: string) => text.trim().replace(/\s+/g, " ").toLocaleLowerCase();
  for (const item of model.items) {
    for (const link of byCode[pick(item.fields, CODE_KEY).toUpperCase()] ?? []) {
      for (const raw of link.articles) {
        const article = raw.trim();
        if (article) articles.set(article, (articles.get(article) ?? true) && link.doubtful);
      }
      const label = link.series.trim();
      if (label) series.set(label, (series.get(label) ?? true) && link.doubtful);
      for (const name of [label, ...label.split(/[,;]/)].map((value) => value.trim()).filter(Boolean)) {
        covered.add(normalized(name));
        covered.add(normalized([link.maker, name].filter(Boolean).join(" ")));
      }
    }
  }
  const parts = (entries: Map<string, boolean>) => [...entries].map(([text, doubtful]) => ({ text: text + (doubtful ? "?" : ""), doubtful }));
  if (articles.size) return parts(new Map([...articles].sort(([a], [b]) => a.localeCompare(b, "ru", { numeric: true }))));
  const lines = parts(series);
  const manual = new Set<string>();
  for (const item of model.items) for (const target of parseTargets(item.fields[TARGETS_KEY])) {
    const label = target.label.trim() || target.key;
    const key = normalized(label);
    if (manual.has(key) || (target.kind === "series" && covered.has(key))) continue;
    manual.add(key);
    lines.push({ text: label, doubtful: false });
  }
  return lines;
}

/** Tokens of a БД.ТЕР «Аппликатор» cell: a code is a whole token (S1 is not S10); a word like «возможно» makes the
    codes after it doubtful. Twin of `equipment.tokens`. */
export function applicatorTokens(value: string): Array<{ code: string; doubtful: boolean }> {
  const out: Array<{ code: string; doubtful: boolean }> = [];
  let noise = false;
  for (const piece of value.split(/[/,;\s]+/).filter(Boolean)) {
    const code = piece.toUpperCase();
    if (/^[A-Z]\d{1,3}$/.test(code)) out.push({ code, doubtful: noise }); else noise = true;
  }
  return out;
}
