/*
 * Артикул, как бы его ни записали. Состав пишет «НВИ 2,5-4», база — «НВИ 2.5-4»: это один наконечник. Регистр, пробелы, «/ ( ) _ -» и точки ничего не
 * значат, но знак между цифрами остаётся, и запятая с точкой — один знак: «НШВ 1,0-12» — не «НШВ 10-12», сечение там в десять раз меньше.
 *
 * Сервер (references/technology.py) читает числа артикула так же, но вторым проходом — `_decimal_article`. Первый, `_normalized_article`, точку выбрасывает, а
 * запятую оставляет: рядом с другими строками он для «НВИ 2,5-4» берёт строку «НВИ 2,54», а для «НВИ 2.5-4» — «НВИ 25-4». Генератор их не берёт. Написания, по
 * которым единственную строку находят обе стороны, — __fixtures__/articleKeys.json.
 */
const spelled = (art: unknown) => String(art ?? "").toLowerCase();

/** Артикул без незначащих знаков: сравнить написания одного и того же. Знак дробного числа — «·», а конец одного числа и начало другого рядом с дробным —
 *  «|»: «НВИ 2,5-4» — не «НВИ 2.54». Без дробных чисел граница ничего не значит: «43030-0001» и «430300001» — один контакт. Пустой — "". */
export const bareArticle = (art: unknown): string => {
  const text = spelled(art).replace(/(\d)[.,](?=\d)/g, "$1·");
  return (text.includes("·") ? text.replace(/(\d)[\s./()_-]+(?=\d)/g, "$1|") : text).replace(/[\s./()_-]/g, "");
};

/** По чему наконечник или контакт узнают в БД.ТЕР. Короче трёх знаков — только он сам: регистр и пробелы не в счёт. */
export const terminalKey = (art: unknown): string => {
  const bare = bareArticle(art);
  return bare.length >= 3 ? bare : spelled(art).replace(/\s+/g, "");
};

/** Запись БД.ТЕР: артикул на катушке (REEL) и россыпью (BAG); `archived` — «В архиве». */
type Row = { article: string; articleBag?: string; archived?: boolean };
type Name = { text: string; own: string; key: string };
const nameOf = (art: string): Name => ({ text: art.trim(), own: spelled(art).replace(/\s+/g, ""), key: terminalKey(art) });
/** Написание и ключ каждого артикула записи: сборка формы спрашивает одни и те же сотни записей на каждый конец провода. */
const NAMES = new WeakMap<Row, Name[]>();
const namesOf = (row: Row) => {
  const known = NAMES.get(row) ?? [row.article, row.articleBag].flatMap((art) => (art?.trim() ? [nameOf(art)] : []));
  NAMES.set(row, known);
  return known;
};

/** Запись базы по артикулу — откуда генератор берёт длину станку. Действующая главнее архивной, как бы артикул ни был записан; архивная — только когда
 *  действующей нет. Две действующие записи одного артикула, записанного по-разному, — ни одна, даже записанная как в составе: чья это длина, сказать
 *  нельзя. Тогда `rivals` — оба написания. Записанные одинаково — один терминал: `row` — первая из них, а длину и припуски берут из той, что под сечение
 *  провода (tcGenLogic.terRows_). `rows` — все, из чего выбирали. */
export function matchArticle<T extends Row>(rows: readonly T[], art: unknown): { row?: T; rivals: string[]; rows: T[] } {
  const asked = nameOf(String(art ?? ""));
  const found = asked.key ? rows.flatMap((row) => { const name = namesOf(row).find((own) => own.key === asked.key); return name ? [{ row, name }] : []; }) : [];
  const live = found.filter(({ row }) => !row.archived), own = found.filter(({ name }) => name.own === asked.own);
  const pool = live.length ? live : own.length ? own : found;
  const spellings = new Map(pool.map(({ name }) => [name.own, name.text])), twice = spellings.size > 1;
  return { ...(twice ? {} : { row: pool[0]?.row }), rivals: twice ? [...spellings.values()].sort() : [], rows: pool.map(({ row }) => row) };
}

/** Несколько артикулов в тексте: «НВИ 2.5-4», «НВИ 2,5-4». */
export const quotedArts = (arts: readonly string[]) => arts.map((art) => `«${art}»`).join(", ");
