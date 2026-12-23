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

/** Запись БД.ТЕР: артикул на катушке (REEL) и россыпью (BAG). */
type Row = { article: string; articleBag?: string };
/** Написание и ключ каждого артикула записи: сборка формы спрашивает одни и те же сотни записей на каждый конец провода. */
const KEYS = new WeakMap<Row, Array<{ own: string; key: string }>>();
const keysOf = (row: Row) => {
  const known = KEYS.get(row) ?? [row.article, row.articleBag].flatMap((art) => (art ? [{ own: spelled(art).trim(), key: terminalKey(art) }] : []));
  KEYS.set(row, known);
  return known;
};

/** Запись базы по артикулу: записанная буква в букву, а нет такой — та же, но записанная иначе. */
export function rowByArticle<T extends Row>(rows: readonly T[], art: unknown): T | undefined {
  const own = spelled(art).trim(), key = terminalKey(art);
  return key ? rows.find((row) => keysOf(row).some((x) => x.own === own)) ?? rows.find((row) => keysOf(row).some((x) => x.key === key)) : undefined;
}
