/*
 * Поиск записи БД.ПРОВ по позиции состава (генератор техкарт: форма и пакетная генерация — одна функция).
 * Состав и база пишут одну марку по-разному: «НВ4 0,2 красный» ↔ «НВ-4 0,20» + Цвет «красный», «ПВВС 4x0,35» ↔ «ПВВС 4×0,35»,
 * «Силикон 28AWG белый» ↔ «Силиконовый провод 28AWG» + Цвет. Записи базы не переименовываются — искать надо терпимо.
 *
 * 14.12.2026: порядок такой же, как у ЭТК на сервере (wireMarks.ts = wire_marks.py), и поиск по вхождению убран:
 *  1) единое правило марки (`WireMarks`): регистр и «ё», x/х/×, запятая/точка, «мм/мм²», цвет в конце названия выбирает строку,
 *     «Силикон / Силиконовый / Силиконовый провод» + AWG;
 *  2) та же марка с иным написанием числа (0,2 = 0,20), дефиса и слова «провод» — `cableMatchKey` (один и тот же провод);
 *  3) «Артикул поставщика» — целым токеном (между пробелами; «RG316-S» ≠ «RG316»); 4) явный алиас владельца (CABLE_ALIASES_).
 *  Марка, что лишь входит в длинное наименование («ПВВС 2x0,35» в «ПВВС 2x0,35-0,66»), больше не берётся: ничего не найдено,
 *  а строки, чья марка только добавляет слова, — `similar` (подсказка в форме; значения из них не берутся).
 */
import { cableKey, pickWireRow, WireMarks } from "./wireMarks";

const COLOR_STEMS_ = ["красн", "черн", "бел", "син", "желт", "зелен", "коричнев", "оранжев", "фиолет", "голуб", "сер", "розов"];
// «Прозрачный» и «натуральный» — покрытие/материал, не цвет жилы (правило марки отделяет их, только когда у строки есть такой «Цвет»):
// в ключе второго шага они остаются, иначе «МС 16-13 0,35 прозрачный» молча берёт обычную строку «МС 16-13 0,35».
const COLOR_END_ = "(?:ый|ий|ой|ая|ое|ые|ие)";
const COLOR_RE_ = new RegExp(`(^|[^а-яa-z0-9])(?:${COLOR_STEMS_.join("|")})${COLOR_END_}(?=$|[^а-яa-z0-9])`, "g");
const COLOR_FIND_RE_ = new RegExp(`(?:^|[^а-яa-z0-9])(${COLOR_STEMS_.join("|")})${COLOR_END_}(?=$|[^а-яa-z0-9])`);

/** Явные соответствия «как пишут в составе» → марка базы, для которых в БД.ПРОВ нет ни такого написания, ни артикула поставщика
 *  (владелец 26.10: «Силиконовый 22AWG» — тот же провод prodiel, что UL3135 22AWG; Helukabel 15201 — LiFY 0,14).
 *  Маленькая таблица в коде, пока в базе нет столбца под другие названия; левая часть — регулярка по тексту позиции. */
export const CABLE_ALIASES_: Array<[RegExp, string]> = [
  [/^\s*силикон\S*\s+(?:провод\s+)?22\s*awg/i, "UL3135 22AWG"],
  [/helukabel[\s-]*15201|(?:^|[^\d])15201(?!\d)/i, "LiFY 0,14"],
];

const fold_ = (value: string) => String(value || "").toLowerCase().replace(/ё/g, "е");

/** Ключ марки: без регистра и «ё», без «мм²/мм2/мм», цвета, слова «провод»; «силиконовый» = «силикон»; «×/х/x/*» между числами — «x»;
 *  десятичные без добивки нулей (0,20 = 0,2 = 0.2); дефисы, пробелы и знаки выброшены («НВ4» = «НВ-4»). */
export function cableMatchKey(value: string): string {
  let s = fold_(value);
  s = s.replace(COLOR_RE_, "$1");
  s = s.replace(/(?<=\d)\s*мм\s*[²2]?|мм\^2/g, "");
  s = s.replace(/(?<=\d)\s*[×xх*]\s*(?=\d)/g, "x");
  s = s.replace(/\d+[.,]\d+/g, (n) => String(parseFloat(n.replace(",", "."))));
  s = s.replace(/силиконов\S*/g, "силикон").replace(/(^|[^а-яa-z0-9])провод(?=$|[^а-яa-z0-9])/g, "$1");
  return s.replace(/[^a-zа-я0-9.]/g, "");
}

/** Основа цвета («красный» → «красн», «чёрный» → «черн»); цвета в тексте нет — "". */
export function cableColorStem(value: string): string {
  return COLOR_FIND_RE_.exec(fold_(value))?.[1] || "";
}

export type CableMatchRec = { mark: string; color?: string; supplierCodes?: string[] };

export type CableLookup<T> = { rec: T | null; /** Марки, что только добавляют слова к названию (не взяты) — для подсказки. */ similar: string[] };

const indexes = new WeakMap<object, WireMarks>();
const indexOf = (recs: CableMatchRec[]): WireMarks => {
  let index = indexes.get(recs);
  if (!index) indexes.set(recs, (index = WireMarks.ofRows(recs)));
  return index;
};

/** Артикул поставщика в тексте — целым словом: между пробелами или краями строки; дефис и косая черта — часть слова
 *  («RG316-S» — не «RG316»), запятая и скобки в конце — нет. */
const wholeToken = (text: string, code: string): boolean => {
  const want = fold_(code).trim();
  return !!want && fold_(text).split(/\s+/).some((token) => token.replace(/^[(\[]+|[,;:.)\]]+$/g, "") === want);
};

/** Запись БД.ПРОВ позиции состава по её артикулу и наименованию (порядок — в шапке файла) и, когда записи нет, похожие марки.
 *  Записей одной марки несколько (строка на цвет) — берётся с цветом из названия, иначе первая (как `pick_wire_row`). */
export function lookupCableRec<T extends CableMatchRec>(recs: T[], texts: string[]): CableLookup<T> {
  const own = texts.map((t) => String(t || "")).filter((t) => t.trim());
  if (!recs.length || !own.length) return { rec: null, similar: [] };
  const rowsOf = (key: string) => recs.filter((r) => cableKey(r.mark) === key);
  let similar: string[] = [];
  for (const text of own) {
    const found = indexOf(recs).find(text);
    if (found.key) return { rec: pickWireRow(rowsOf(found.key), found.colour), similar: [] };
    if (!similar.length) similar = found.similar;
  }
  const keys = own.map(cableMatchKey).filter(Boolean);
  const color = own.map(cableColorStem).find(Boolean) || "";
  const pick = (list: T[]) => (list.length ? list.find((r) => color && cableColorStem(r.color || "") === color) || list[0] : null);
  const byKey = pick(recs.filter((r) => { const k = cableMatchKey(r.mark); return !!k && keys.includes(k); }));
  if (byKey) return { rec: byKey, similar: [] };
  const bySupplier = pick(recs.filter((r) => (r.supplierCodes || []).some((code) => { const k = cableMatchKey(code); return k.length >= 4 && (keys.includes(k) || own.some((t) => wholeToken(t, code))); })));
  if (bySupplier) return { rec: bySupplier, similar: [] };
  for (const [re, mark] of CABLE_ALIASES_) {
    if (!own.some((t) => re.test(t))) continue;
    const aliasKey = cableMatchKey(mark);
    const hit = pick(recs.filter((r) => cableMatchKey(r.mark) === aliasKey));
    if (hit) return { rec: hit, similar: [] };
  }
  return { rec: null, similar };
}

export const matchCableRec = <T extends CableMatchRec>(recs: T[], texts: string[]): T | null => lookupCableRec(recs, texts).rec;
