/*
 * Ключ артикула терминала — тот же, по которому терминал находит сервер (`_article_key` в references/technology.py, `mark_fractions` в shared/article_key.py):
 * любое тире — «-», кириллическая буква-двойник рядом с латинской — латинская, знак дроби — часть ключа («НВИ 2.5-4» — не «НВИ 25-4»), остальные разделители и регистр не
 * в счёт. Только для сравнения: в базе и на экране артикул остаётся как записан. Правило одно на двоих: ответы сервера — в __fixtures__/terminalKeys.json, их пишет и сверяет
 * backend/tests/references/terminal_key_cases.py; другое правило там — другое и здесь.
 */

/** Кириллица, неотличимая от латиницы, — буква в букву. */
const CYRILLIC = "асеорхукмтвнАСЕОРХУКМТВН", LATIN = "aceopxykmtbhACEOPXYKMTBH";
const TWINS = new Map([...CYRILLIC].map((letter, at) => [letter, LATIN[at]]));

/** Написание, каким артикул читает ключ: «SСZH–003T» → «SCZH-003T»; без единой латинской буквы («НВИ», «ТМ») буквы остаются своими. */
export function oneSpelling(article: string | null | undefined): string {
  const text = String(article ?? "").replace(/[\u2010-\u2015\u2212]/g, "-");
  return /[A-Za-z]/.test(text) ? text.replace(/[а-я]/gi, (letter) => TWINS.get(letter) ?? letter) : text;
}

// Пробелы, цифры и буквы — как их понимает `re` Python: у JavaScript `\s` без U+001C–001F и U+0085, но с U+FEFF, а `\d` и `\w` — только ASCII.
const SPACE = "\\t-\\r\\x1c-\\x20\\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000", D = "\\p{Nd}", W = "\\p{L}\\p{N}";
const DOT = "щжщ", COMMA = "щжжщ", BOUNDARY = "жщж", LEADING = "ж";
const SPACES = new RegExp(`[${SPACE}]+`, "gu"), EDGES = new RegExp(`^[${SPACE}]+|[${SPACE}]+$`, "gu");
/** Знак дроби: перед ним одна-две цифры (или ничего), после — не больше трёх: «2.5», «P0,6», «.5». */
const SIGN = new RegExp(`(?:(?<!${D})(${D}{1,2})[${SPACE}]?([.,])[${SPACE}]?|(?<![${W}_.,])(?<!${D}[${SPACE}])(\\.[${SPACE}]?|,))(?=${D}{1,3}(?!${D}))`, "gu");
const MARKED = `(?:${DOT}|${COMMA})${D}+`, NUMBER = `(?:${D}+(?:${MARKED})+|${LEADING}${MARKED}|${D}+)`;
const NEIGHBOURS = new RegExp(`(?<!${D})(?<!${DOT})(?<!${COMMA})(${NUMBER})([^${W}]+)(?=(${NUMBER}))`, "gu"), WHOLE = new RegExp(`^${D}+$`, "u");
const DROPPED = new RegExp(`[${SPACE}./()_-]`, "gu");

/** Дроби буквами, а граница дроби и соседнего числа — меткой (`mark_fractions`): «2.5-4» — не «2.54» и не «25-4». */
function markFractions(text: string): string {
  const signed = text.replace(SPACES, " ").replace(EDGES, "")
    .replace(SIGN, (_all, before: string | undefined, sign: string | undefined, leading: string | undefined) => (before ?? LEADING) + ((sign ?? leading!).includes(".") ? DOT : COMMA));
  return signed.replace(NEIGHBOURS, (all, one: string, _between: string, next: string) => (WHOLE.test(one) && WHOLE.test(next) ? all : all + BOUNDARY));
}
/** `str.casefold`: регистр не в счёт, «ß» — «ss», «µ» — «μ». */
const folded = (text: string) => [...text].map((letter) => (letter === "ı" ? letter : letter.toLowerCase().toUpperCase().toLowerCase())).join("");

const known = new Map<string, string>();
/** Ключ терминала. Пусто — артикула нет; короче трёх знаков по ключу не ищут (`TERMINAL_KEY_MIN`). */
export function terminalKey(article: string | null | undefined): string {
  const text = String(article ?? "");
  let key = known.get(text);
  if (key === undefined) {
    key = folded(markFractions(oneSpelling(text))).replace(DROPPED, "");
    if (known.size > 20_000) known.clear();
    known.set(text, key);
  }
  return key;
}
export const TERMINAL_KEY_MIN = 3;
