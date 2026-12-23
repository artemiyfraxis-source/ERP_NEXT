/*
 * Артикул, как бы его ни записали. Состав пишет «НВИ 2,5-4», база — «НВИ 2.5-4»: это один наконечник. Регистр, пробелы, «/ ( ) _ -» и точки ничего не
 * значат, но знак между цифрами остаётся, и запятая с точкой — один знак: «НШВ 1,0-12» — не «НШВ 10-12», сечение там в десять раз меньше.
 *
 * Тот же ключ у сервера — `terminal_key` в references/technology.py. Написания, на которых обе стороны сходятся, — backend/tests/fixtures/article-keys.json.
 */
const spelled = (art: unknown) => String(art ?? "").toLowerCase();

/** Артикул без незначащих знаков: сравнить написания одного и того же. Пустой или из одних таких знаков — "". */
export const bareArticle = (art: unknown): string => spelled(art).replace(/(\d)[.,](?=\d)/g, "$1,").replace(/[\s./()_-]/g, "");

/** По чему наконечник или контакт узнают в БД.ТЕР. Короче трёх знаков — только он сам: регистр и пробелы не в счёт. */
export const terminalKey = (art: unknown): string => {
  const bare = bareArticle(art);
  return bare.length >= 3 ? bare : spelled(art).replace(/\s+/g, "");
};

/** Он же без «(N)» в конце: у JST это другая катушка того же контакта. */
const contactKey = (art: unknown) => terminalKey(String(art ?? "").replace(/\(\s*n\s*\)\s*$/i, ""));

/** Запись БД.ТЕР: артикул на катушке (REEL) и россыпью (BAG); `archived` — «В архиве». */
type Row = { article: string; articleBag?: string; archived?: boolean };
type Name = { text: string; own: string; key: string; contact: string };
const nameOf = (art: string): Name => ({ text: art.trim(), own: spelled(art).replace(/\s+/g, ""), key: terminalKey(art), contact: contactKey(art) });
/** Написание и ключи каждого артикула записи: сборка формы спрашивает одни и те же сотни записей на каждый конец провода. */
const NAMES = new WeakMap<Row, Name[]>();
const namesOf = (row: Row) => {
  const known = NAMES.get(row) ?? [row.article, row.articleBag].flatMap((art) => (art?.trim() ? [nameOf(art)] : []));
  NAMES.set(row, known);
  return known;
};

/** Запись базы по артикулу — тем же правилом, что у сервера (`match_terminal`). Действующая главнее архивной, как бы артикул ни был записан; архивная — только
 *  когда действующей нет. Две действующие записи одного артикула, записанного по-разному, — ни одна: чья это длина, сказать нельзя. Тогда `rivals` — оба
 *  написания. Записанные одинаково — один и тот же терминал. `rows` — все, из чего выбирали. */
export function matchArticle<T extends Row>(rows: readonly T[], art: unknown): { row?: T; rivals: string[]; rows: T[] } {
  const asked = nameOf(String(art ?? ""));
  const by = (same: (name: Name) => boolean) => rows.flatMap((row) => { const name = namesOf(row).find(same); return name ? [{ row, name }] : []; });
  const found = asked.key ? by((name) => name.key === asked.key) : [];
  let pool = found.filter(({ row }) => !row.archived);
  if (found.length && !pool.length) {
    pool = by((name) => name.contact === asked.contact).filter(({ row }) => !row.archived);
    if (!pool.length) pool = found.filter(({ name }) => name.own === asked.own);
    if (!pool.length) pool = found;
  }
  const spellings = new Map(pool.map(({ name }) => [name.own, name.text])), twice = spellings.size > 1;
  return { ...(twice ? {} : { row: pool[0]?.row }), rivals: twice ? [...spellings.values()].sort() : [], rows: pool.map(({ row }) => row) };
}

/** Несколько артикулов в тексте: «НВИ 2.5-4», «НВИ 2,5-4». */
export const quotedArts = (arts: readonly string[]) => arts.map((art) => `«${art}»`).join(", ");
