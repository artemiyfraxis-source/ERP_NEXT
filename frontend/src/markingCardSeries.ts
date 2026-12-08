/** «Свой текст» карточки маркировки: ряд номеров и понятные оператору тексты ошибок печати.
 *  Число в конце надписи — первый номер, «по №» — последний; строка раскрывается в надписи prefix+N … prefix+last,
 *  ведущие нули сохраняются (X01 → X12). Раскрытие — на клиенте: на сервер уходят обычные строки без {№}. */

export const MAX_LABELS = 500;
const MAX_DIGITS = 9;

export interface SeriesInput { text: string; last: string; copies: string }
export interface SeriesRange { prefix: string; suffix: string; first: string; last: string }
export interface SeriesRow {
  /** Надписи строки (пусто — строка пуста, с ошибкой или слишком длинный ряд). */
  texts: string[]; copies: number;
  /** Сколько этикеток даст строка (с копиями); 0 — строка пуста или с ошибкой. */
  count: number;
  /** Текст ошибки для этой строки по-русски; пусто — строка в порядке. */
  error: string;
  /** Разбор числа: что в тексте меняется (null — число не меняется). */
  range: SeriesRange | null;
}

/** Последняя группа цифр в тексте: «КБ4.1 мм» → {prefix «КБ4.», digits «1», suffix « мм»}. */
export function numberPart(text: string): { prefix: string; digits: string; suffix: string } | null {
  const match = /(\d+)(?!.*\d)/s.exec(text);
  return match ? { prefix: text.slice(0, match.index), digits: match[1], suffix: text.slice(match.index + match[1].length) } : null;
}

const padded = (value: number, width: number) => String(value).padStart(width, "0");

export function analyseRow(input: SeriesInput): SeriesRow {
  const text = input.text.trim();
  const copiesText = input.copies.trim();
  const copies = Number(copiesText);
  const empty: SeriesRow = { texts: [], copies: 1, count: 0, error: "", range: null };
  if (!text) return empty;
  if (copiesText === "" || !Number.isInteger(copies) || copies < 1) return { ...empty, error: "Копий — целое число не меньше 1" };
  if (copies > MAX_LABELS) return { ...empty, copies, error: `Копий — не больше ${MAX_LABELS}` };
  const lastText = input.last.trim();
  if (!lastText) return { texts: [text], copies, count: copies, error: "", range: null };
  const part = numberPart(text);
  if (!part) return { ...empty, copies, error: "В надписи нет числа — «по №» не нужен" };
  if (!/^\d+$/.test(lastText)) return { ...empty, copies, error: "«по №» — целое число" };
  if (part.digits.length > MAX_DIGITS || lastText.length > MAX_DIGITS) return { ...empty, copies, error: "Номер слишком длинный" };
  const first = Number(part.digits), last = Number(lastText);
  if (last < first) return { ...empty, copies, error: `«по №» меньше первого номера (${part.digits})` };
  const size = last - first + 1;
  const range: SeriesRange = { prefix: part.prefix, suffix: part.suffix, first: part.digits, last: padded(last, part.digits.length) };
  // Слишком длинный ряд не раскрываем: общий предел проверяет карточка по count.
  if (size * copies > MAX_LABELS) return { texts: [], copies, count: size * copies, error: "", range };
  const texts = Array.from({ length: size }, (_, index) => `${part.prefix}${padded(first + index, part.digits.length)}${part.suffix}`);
  return { texts, copies, count: size * copies, error: "", range };
}

/** Подсказка под надписью: «КБ4.1, КБ4.2 … КБ4.4 — номер меняется сам». */
export function seriesHint(row: SeriesRow): string {
  if (!row.range || row.count === 0 && !row.texts.length) return "";
  const { prefix, suffix, first, last } = row.range;
  const tag = prefix.slice(-4).split(/\s/).pop() ?? "";
  const at = (value: string) => `${tag}${value}${suffix}`;
  const width = first.length;
  const [a, z] = [Number(first), Number(last)];
  if (z === a) return "";
  const second = padded(a + 1, width);
  return `${at(first)}, ${at(second)}${z > a + 1 ? ` … ${at(last)}` : ""} — номер меняется сам`;
}

/** Строки вставки: «Надпись\t3» (из Excel), «Надпись × 3» или просто надпись. Пустые отбрасываются. */
export function splitPasted(text: string): { text: string; copies: string }[] {
  return text.split(/\r?\n/).map((line) => line.replace(/\s+$/, "")).filter((line) => line.trim()).map((line) => {
    const cells = line.split("\t");
    if (cells.length > 1) {
      const copies = cells[cells.length - 1].trim();
      if (/^\d+$/.test(copies)) return { text: cells.slice(0, -1).join(" ").trim(), copies };
      return { text: cells.join(" ").trim(), copies: "1" };
    }
    const match = /\s+[×*]\s*(\d+)\s*$/.exec(line);
    return match ? { text: line.slice(0, match.index).trim(), copies: match[1] } : { text: line.trim(), copies: "1" };
  }).filter((row) => row.text);
}

const WIDTH = /([\d.,]+)\s*[–—-]\s*([\d.,]+)\s*мм/;

/** Ошибка печати агента — словами оператора. */
export function operatorPrintError(raw: string): string {
  const text = (raw ?? "").trim();
  if (!text) return "";
  if (/Raster ink outside printable bounds/i.test(text)) {
    const printable = new RegExp(`печатает по ширине\\s*${WIDTH.source}`, "i").exec(text);
    const ink = new RegExp(`краска по ширине\\s*${WIDTH.source}`, "i").exec(text);
    const advice = "уменьшите текстовую зону в «Наладке»";
    return printable && ink
      ? `Надпись выходит за край печати: принтер печатает по ширине ${printable[1]}–${printable[2]} мм, текст до ${ink[2]} мм — ${advice}`
      : `Надпись выходит за край печати — ${advice}`;
  }
  const stripped = text.replace(/^Исключение при вызове\s+"[^"]*"\s+с\s+"?\d+"?\s+аргументами:\s*/i, "").replace(/"/g, "").trim();
  return stripped || text;
}
