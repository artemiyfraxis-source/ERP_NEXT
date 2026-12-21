/* Буква конца провода или кабеля — одна на все виды ЭТК и печать (ETK-MACHINE, 22.12.2026). Рабочий читает «А» и «Б»
   (U+0410, U+0411), как на рисунке резки и у стенда ВАЦ. Сторона операции хранится ключом "A" / "B" (латиница, `op.side`,
   `crimpEnds[].ends`); буквы на экран дают только эти две функции.

   Генератор и сборщик ЭТК (правила 1–6) пишут конец Б в названиях и строках буквой «В» (U+0412 — на экране не отличить
   от латинской B), кое-где латинской B. Выданные документы не переписываются: `etkEndText` приводит букву стороны в
   тексте, который сделала система (название операции, ПФ, шаги, собранные из полей), только там, где перед ней слово
   стороны («сторона В», «конец B», «(ст. В)»), она в паре «А и В» или одна в скобках «(В)». Текст, набранный технологом
   в «Править операцию», показывается как написан — его этой функцией не пропускают. */

export const ETK_END_A = "\u0410";
export const ETK_END_B = "\u0411";

/** «А» / «Б» по ключу стороны: "A" / "B" (и строчные), прежние буквы «А», «В», «Б»; не сторона — "". */
export function etkEndLetter(side: unknown): string {
  const key = typeof side === "string" ? side.trim() : "";
  if (/^[aA\u0410\u0430]$/.test(key)) return ETK_END_A;
  if (/^[bB\u0411\u0431\u0412\u0432]$/.test(key)) return ETK_END_B;
  return "";
}

// Буква стороны в тексте: латинская A/B, русские А, Б, В. Стоит отдельно — ни буквы, ни цифры вплотную («В1», «AWG» не трогаем).
const LETTER = "[AB\u0410\u0411\u0412]";
const NOT_WORD = "[^0-9A-Za-z\u0400-\u04FF]";
const AFTER = `(?=$|${NOT_WORD})`;
const fix = (letter: string) => etkEndLetter(letter) || letter;

// «сторона В», «стороны А и В», «конца B», «(ст. В)», «у конца В»: слово стороны или конца, пробел, буква (и вторая через «и»).
const SIDE_WORD = new RegExp(`(^|${NOT_WORD})((?:[Сс]торон(?:а|ы|е|у|ой|ам|ами|ах)?|[Кк]он(?:ец|ца|цу|цом|це|цы|цов|цам|цами|цах)|ст\\.)\\s+)(${LETTER})(?:(\\s+и\\s+)(${LETTER}))?${AFTER}`, "g");
// «Резка с обжимом А и В», «(А и В)»: пара — сначала А, потом Б-конец.
const PAIR = new RegExp(`(^|${NOT_WORD})([A\u0410])(\\s+и\\s+)([B\u0411\u0412])${AFTER}`, "g");
// «Опрессовка терминалов (В)», «(А) и зачисткой (В)»: одна буква в скобках.
const PAREN = new RegExp(`\\((${LETTER})\\)`, "g");
// «обжим В», «разделка В, пайка А»: шаг маршрута и буква в конце фразы (дальше конец строки, знак или «и»).
const STEP = new RegExp(`(^|${NOT_WORD})((?:[Оо]бжим(?:а|ом)?|[Рр]азделк(?:а|и|у|ой|е)|[Зз]ачистк(?:а|и|у|ой|е)|[Пп]айк(?:а|и|у|ой|е))\\s+)(${LETTER})(?=\\s*(?:$|[,;:.)»—–]|\\s+и\\s))`, "g");

/** Текст системы (название операции, ПФ, шаги из полей) с буквой стороны «А» / «Б»; прочие слова и числа — как были. */
export function etkEndText(text: string): string {
  if (!text || !/[AB\u0410\u0411\u0412]/.test(text)) return text;
  return text
    .replace(SIDE_WORD, (_all, lead: string, word: string, first: string, and?: string, second?: string) => `${lead}${word}${fix(first)}${and && second ? `${and}${fix(second)}` : ""}`)
    .replace(PAIR, (_all, lead: string, first: string, and: string, second: string) => `${lead}${fix(first)}${and}${fix(second)}`)
    .replace(PAREN, (_all, letter: string) => `(${fix(letter)})`)
    .replace(STEP, (_all, lead: string, word: string, letter: string) => `${lead}${word}${fix(letter)}`);
}

/** Текст карты операции (шаги, проверки) на листе и в печати: буква конца — «А» / «Б»; операцию правил технолог
 *  («Править операцию» — `edited`, `card_source: "edited"`) — его текст как написан. */
export function etkCardText(operation: Record<string, unknown>): (text: string) => string {
  return operation.edited || String(operation.card_source ?? "") === "edited" ? (text) => text : etkEndText;
}
