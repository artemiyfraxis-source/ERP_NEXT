/* Столбцы списка «Базы данных», которые ничего не говорят (владелец 23.10.2026, память module-reference-db): заполнены
   у ≤ 5 % строк или одинаковы во всех строках. Из списка и из «Колонок» они уходят сами, значения остаются в записи и
   в карточке. Снабжение (поставщик, ссылка, цена) остаётся всегда; столбец, который человек сам включил в «Колонках», —
   тоже. */
import { readSaved, type DataColumn } from "./DataTable";

const SUPPLY = /поставщик|ссылк|цена|дата цены/i;
const MIN_ROWS_FOR_CONSTANT = 3;
const SPARSE_SHARE = 0.05;

const filled = (text: unknown) => { const value = String(text ?? "").trim(); return value !== "" && value !== "—"; };

/** Столбец включён человеком: по умолчанию он скрыт, а в сохранённом виде показан. */
function turnedOn<T>(column: DataColumn<T>, storageKey?: string): boolean {
  if (!storageKey || !column.hidden) return false;
  const saved = readSaved(storageKey);
  return Boolean(saved.hidden && saved.known?.includes(column.key) && !saved.hidden.includes(column.key));
}

/** Сколько строк заполнено и одинаковы ли они все. */
function profile<T>(column: DataColumn<T>, rows: T[]) {
  const values = rows.map((row) => String(column.value(row) ?? "").trim()).map((text) => (filled(text) ? text : ""));
  return { count: values.filter(Boolean).length, same: new Set(values).size === 1 };
}

/** Пустой, почти пустой или одинаковый во всех строках столбец. Снабжение (поставщик, ссылка, цена) уходит, только если пусто совсем. */
export function isJunkColumn<T>(column: DataColumn<T>, rows: T[]): boolean {
  if (!rows.length) return false;
  const { count, same } = profile(column, rows);
  if (count === 0) return true;
  if (SUPPLY.test(column.title)) return false;
  return count / rows.length <= SPARSE_SHARE || (rows.length >= MIN_ROWS_FOR_CONSTANT && same);
}

/** Список без пустых и одинаковых столбцов. `keep` — ключи, которые остаются всегда; свой столбец («+ Столбец») тоже. */
// A column once shown in a list stays for the page's life: a fill-down that makes it «одинаковый» must not hide it under
// the hand that is editing it. Keyed by the list's view key.
const shownOnce = new Map<string, Set<string>>();

export function dropJunkColumns<T>(columns: DataColumn<T>[], rows: T[], options: { storageKey?: string; keep?: Iterable<string> } = {}): DataColumn<T>[] {
  const keep = new Set(options.keep ?? []);
  const seen = options.storageKey ? shownOnce.get(options.storageKey) ?? new Set<string>() : new Set<string>();
  const shown = columns.filter((column) => keep.has(column.key) || column.remove || seen.has(column.key)
    || turnedOn(column, options.storageKey) || !isJunkColumn(column, rows));
  if (options.storageKey && rows.length) {
    for (const column of shown) seen.add(column.key);
    shownOnce.set(options.storageKey, seen);
  }
  return shown;
}
