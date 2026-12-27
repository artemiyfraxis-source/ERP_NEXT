import { CrimpCell, CRIMP_COLUMN_TITLE, crimpText } from "./CrimpCell";
import { readSaved, writeSaved, type DataColumn, type Saved } from "./DataTable";
import { takeColumns } from "./lugList";
import { fieldTitle, headerKey } from "./referenceLabels";
import type { TechOperationRecord } from "./api";
import type { TerminalRow } from "./TerminalCard";

/* The columns of «Терминалы» (REF-W13): the article first (the pinned column), then what the crimp is read by — the contact's
   gender, applicator, strip length, AWG, crimp heights and pull force — inside 1366 px; the maker, name, series and pitch are said
   once in the block's heading and stay in «Колонки». */

const FIRST = ["артикул контакта (катушка)", "артикул контакта", "тип контакта", "аппликатор", "длина зачистки, мм"];
const NEXT = ["от мм2", "до мм2", "сечение от, мм²", "сечение до, мм²"];
const IN_HEADING = new Set(["производитель", "наименование", "серия", "шаг разъёма, мм", "шаг"]);
// Столбцы БД.ТЕР, нужные редко (ссылка, источник, материал, диаметры изоляции, пневма): в «Колонках», по умолчанию скрыты —
// остальные (артикулы, шаг, обжим) укладываются в ширину ноутбука (аудит БД-3).
// «Тип разъёма» («Обжимной контакт» / «Обжимная клемма») скрыт тоже: строки и так идут группами по серии, а на 16"
// (1536 px) без него «Обжим» виден без прокрутки вбок (16.10).
export const TER_RARE = new Set(["тип разъема", "пневма автомат", "отр", "диаметр изоляции от, мм", "диаметр изоляции до, мм", "материал контакта", "ссылка на datasheet на сайте производителя", "источник высоты обжима"]);

/** Колонки бывают под заголовком листа («Высота обжима проводника , мм») или под ключом схемы (terCrimpHeight). */
function crimpFieldsOf(fields: string[]) {
  const find = (test: (key: string) => boolean) => fields.find((field) => test(headerKey(fieldTitle(field))) || test(field.toLowerCase()));
  return {
    conductor: find((key) => key.startsWith("высота обжима проводника")),
    insulation: find((key) => key.startsWith("высота обжима изоляции")),
    pull: find((key) => key.startsWith("усилие обрыва") && !key.startsWith("усилие обрыва до")),
    pullMax: find((key) => key.startsWith("усилие обрыва до") || key === "terpullforcemax"),
    awgFrom: find((key) => key === "от awg" || key === "awgfrom"),
    awgTo: find((key) => key === "до awg" || key === "awgto"),
  };
}
const isArticle = (field: string) => ["артикул контакта (катушка)", "артикул контакта"].includes(headerKey(fieldTitle(field)));
const bagOf = (record: TechOperationRecord) => {
  const field = Object.keys(record.fields).find((key) => ["артикул контакта (пакет)", "артикул bag (россыпь)"].includes(headerKey(fieldTitle(key))) && record.fields[key]?.trim());
  return (field ? record.fields[field] : (record as TerminalRow).card?.article_bag ?? "").trim();
};

export function terminalColumns(columns: DataColumn<TechOperationRecord>[], fields: string[]): DataColumn<TechOperationRecord>[] {
  const { conductor, insulation, pull, pullMax, awgFrom, awgTo } = crimpFieldsOf(fields);
  const crimpFields = [conductor, insulation, pull, pullMax].filter((field): field is string => Boolean(field));
  const get = (record: TechOperationRecord, field?: string) => (field ? record.fields[field] ?? "" : "");
  const pullText = (record: TechOperationRecord) => {
    const low = get(record, pull).trim();
    const high = get(record, pullMax).trim();
    return high && low && high !== low && !low.includes(":") ? `${low}–${high}` : low || high;
  };
  const crimpValues = (record: TechOperationRecord) => ({ conductor: get(record, conductor), insulation: get(record, insulation), pull: pullText(record) });
  const awgText = (record: TechOperationRecord) => {
    const from = get(record, awgFrom).trim();
    const to = get(record, awgTo).trim();
    return from && to && from !== to ? `${from}–${to}` : from || to;
  };
  const merged: DataColumn<TechOperationRecord>[] = [
    ...(awgFrom || awgTo ? [{ key: "__awg", title: "AWG", value: awgText, render: (record: TechOperationRecord) => awgText(record) || "—" }] : []),
    ...(crimpFields.length ? [{
      // the four columns of the crimp table (`.crimp-row`: 11ch 10ch 13ch 10ch and the gaps): its width is set, not
      // measured from the text (the list in blocks measures texts, this cell draws a table)
      key: "__crimp", title: CRIMP_COLUMN_TITLE, width: 384, value: (record: TechOperationRecord) => crimpText(crimpValues(record)),
      render: (record: TechOperationRecord) => <CrimpCell values={crimpValues(record)} />,
    }] : []),
  ];
  const folded = new Set([...crimpFields, awgFrom, awgTo].filter(Boolean) as string[]);
  const hasArticle = columns.some((column) => isArticle(column.key));
  const rest = columns.map((column) => {
    if (folded.has(column.key)) return { ...column, hidden: true };
    // the sheet in Excel has no block headings: there they stay columns
    if (hasArticle && !column.remove && IN_HEADING.has(headerKey(fieldTitle(column.key)))) return { ...column, hidden: true, export: true };
    // A contact sold by the bag only has no reel article: the pinned cell names it by the bag one, and says so.
    if (isArticle(column.key)) return { ...column, render: (record: TechOperationRecord) => {
      const reel = (record.fields[column.key] ?? "").trim();
      const bag = reel ? "" : bagOf(record);
      return reel || (bag ? <span title="Артикул катушки не указан — это артикул пакета">{bag} <small className="ter-bag">пакет</small></span> : <span className="cell-empty">—</span>);
    } };
    // a word or two («штырь (плоский)»): a note of 77 letters in one row must not push the crimp away from the article
    if (headerKey(fieldTitle(column.key)) === "тип контакта") return { ...column, width: 124 };
    return column;
  });
  const [first, others] = takeColumns(rest, FIRST);
  const [next, last] = takeColumns(others, NEXT);
  return [...first, ...merged, ...next, ...last];
}

const LAYOUT = "article-first";
/** The columns the old table hid by itself: the fixed ones and, in a list of 20 rows or more, the almost empty ones (the
 *  rule of `DataTable` `frame`: filled in under 5 % of the rows; never a supply column, the first one or a `removable` one —
 *  an own column of a person who may remove it; for anybody else the table hides a rare own column like the rest). */
function oldDefaultHidden(fields: string[], records: TechOperationRecord[], own: string[], removable: string[]): Set<string> {
  const filled = (field: string) => records.filter((record) => !["", "—", "-"].includes((record.fields[field] ?? "").trim())).length;
  const rare = records.length < 20 ? [] : fields.filter((field, index) => index > 0 && !removable.includes(field)
    && !/поставщик|ссылк|цена/i.test(fieldTitle(field)) && filled(field) > 0 && filled(field) / records.length < 0.05);
  return new Set([...fields.filter((field) => !own.includes(field) && TER_RARE.has(headerKey(field))),
    ...Object.values(crimpFieldsOf(fields)).filter((field): field is string => Boolean(field)), ...rare, "__source"]);
}

/** The table writes the columns hidden by default into the browser as if the person had hidden them. A copy that is exactly
 *  the default before the article came first — nothing more hidden, nothing less — is nobody's choice: it is dropped once,
 *  so the new default shows. Any view a person or the shop set (an order, a width, a caption, one column switched on or
 *  off, the shared view) stays as it is. */
export function adoptArticleFirst(storageKey: string, fields: string[], records: TechOperationRecord[], own: string[] = [], removable: string[] = own): void {
  const saved = readSaved(storageKey) as Saved & { layout?: string };
  if (saved.layout === LAYOUT || !records.length) return;
  const next = { ...saved, layout: LAYOUT };
  if (saved.hidden && !saved.order && !saved.widths && !saved.titles && !saved.sharedSig) {
    const before = oldDefaultHidden(fields, records, own, removable);
    const hidden = new Set(saved.hidden);
    const known = new Set(saved.known ?? []); // a column the table had not seen then could not be hidden
    if ([...before].every((key) => hidden.has(key) || !known.has(key)) && saved.hidden.every((key) => before.has(key))) {
      delete next.hidden;
      delete next.known;
    }
  }
  writeSaved(storageKey, next);
}
