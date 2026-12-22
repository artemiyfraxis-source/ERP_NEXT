/* Буква конца провода на листе ЭТК — одна функция для всех видов: рисунок резки, чипы шапки, таблица «Числа этого изделия»,
   шаги, печать «У станка» и комплекта (план ETK end letters, 22.12.2026).
   Документ генератора правил 7 несёт `endLetters: "АБ"` (сборщик пишет его в `build_config` и копирует в каждую операцию):
   концы — «А» и «Б». Без ключа — прежняя буква ТОГО места, где она стоит (`legacyB`: рисунок резки писал «Б», прочие места —
   «В», где-то латиница): выданная ЭТК — контролируемый документ и выглядит, как была выдана.
   Идентификаторы не меняются: сторона операции `side` «A»/«B», поля `lenA/lenB`, ключи концов «А1/В1» генератора. */

type Row = Record<string, unknown>;

const obj = (value: unknown): Row => (value && typeof value === "object" && !Array.isArray(value) ? value as Row : {});

/** Значение ключа документа с буквами «А/Б». */
export const ETK_END_LETTERS_AB = "АБ";

/** Документ (операция, `build_config` или весь документ ЭТК) пишет концы «А/Б». */
export function etkEndLettersAB(source: unknown): boolean {
  const own = obj(source);
  return (own.endLetters ?? obj(own.build_config).endLetters) === ETK_END_LETTERS_AB;
}

/** Буква конца `side` («A»/«B», регистр не важен) для `source`; иначе — прежняя буква этого места (`legacyB`, `legacyA`). */
export function etkEndLetter(source: unknown, side: string, legacyB = "В", legacyA = "А"): string {
  const b = side === "B" || side === "b";
  if (etkEndLettersAB(source)) return b ? "Б" : "А";
  return b ? legacyB : legacyA;
}

/** Оба конца одной подписью: «А и Б» (прежние документы — «А и В»). */
export function etkBothEnds(source: unknown, legacyB = "В"): string {
  return `${etkEndLetter(source, "A", legacyB)} и ${etkEndLetter(source, "B", legacyB)}`;
}

/** Сторона по подписи из данных («A», «А», «B», «В», «Б»; регистр не важен): ключ «A»/«B», иное — "". Букву «Б» пишут
 *  документы с `endLetters`, «В» — прежние, латиницу — сборщик и генератор. */
export function etkEndSide(value: unknown): "A" | "B" | "" {
  const text = (value == null ? "" : String(value)).trim();
  return /^[AА]$/i.test(text) ? "A" : /^[BВБ]$/i.test(text) ? "B" : "";
}

/** Ключ конца генератора «А1» / «В12» (латиницей тоже), показанный людям как имя: в документе с `endLetters` — буквой конца
 *  «А1» / «Б12»; без ключа и не ключ (обозначение по КД «X1», «XS2», сросток) — как есть. Сам ключ в данных не меняется:
 *  по нему связываются концы и раскладываются схемы. */
export function etkEndKeyName(source: unknown, value: unknown): string {
  const text = value == null ? "" : String(value);
  const match = /^([AАBВ])(\d+)$/i.exec(text.trim());
  if (!match || !etkEndLettersAB(source)) return text;
  return `${etkEndLetter(source, /^[AА]$/i.test(match[1]) ? "A" : "B")}${match[2]}`;
}

/** Поле `connector` операции (часть её ключа: сборщик держит в нём прежнюю «В») — как его показать людям. Только в документе с
 *  `endLetters` и только в точных оборотах сборщика (`_typed_connector`, `_sleeve_suffix`, `_cut_terminal`, `_physical_connector`):
 *  «поверх разъёма В1», «на месте разделки В (2)», «обжим А и В … (А) / … (В)», «провод 1, жила 1, конец В», голая сторона «B».
 *  Названия разъёмов, артикулы и обозначения по чертежу — как есть. Для ключей (`operationKeyOf`) не применять. */
export function etkConnectorShown(operation: unknown, value: unknown): string {
  const text = value == null ? "" : String(value);
  if (!text || !etkEndLettersAB(operation)) return text;
  const own = obj(operation), b = etkEndLetter(operation, "B"), bare = text.trim();
  // Сторона вместо имени (`_typed_connector` без суффикса) — только когда это и есть сторона операции. У обжима, монтажа и пайки
  // разъёма с артикулом сборщик пишет сюда имя разъёма: «B» там — обозначение по чертежу.
  const named = /^(?:prsTerm|insTerm|solderConn)$/.test(String(own.type ?? "")) && String(own.connector_article ?? "").trim() !== "";
  if ((bare === "A" || bare === "B") && bare === own.side && !named) return etkEndLetter(operation, bare);
  // После буквы — только номер, пробел или конец: «поверх разъёма В-2» — обозначение по чертежу.
  const shown = text.replace(/^(\s*(?:поверх разъёма|на месте разделки) )В(?=\d*(?:\s|$))/, `$1${b}`)
    .replace(/(провод \d+, жила \d+, конец )В(?=;|\s|$)/g, `$1${b}`);
  if (!/^\s*обжим А и В(?=\s|$)/.test(shown)) return shown;
  return shown.replace(/^(\s*обжим А и )В/, `$1${b}`).replace(/ \(А\) \/ (.+) \(В\)/, ` (А) / $1 (${b})`);
}

/** Сторона операции («A», «B») в подписи разъёма: в документе с `endLetters` — буквой, в прежних — латиницей, как записана. */
export function etkSideShown(operation: unknown): string {
  const side = String(obj(operation).side ?? "").trim();
  return etkEndLettersAB(operation) && (side === "A" || side === "B") ? etkEndLetter(operation, side) : side;
}

/** Как читало подпись стороны место до `endLetters`: «A»/«А» и «B»/«В» без учёта регистра, «Б» — не сторона. */
export const ETK_LEGACY_SIDE = { a: /^(?:A|А)$/i, b: /^(?:B|В)$/i };

/** Сторона по подписи из данных документа `source`: с `endLetters` — `etkEndSide` (и «Б»); без ключа — ровно как читало это
 *  место раньше (`legacy`; `trim` — обрезало ли оно пробелы), чтобы выданный документ не изменился даже там, где прежнее
 *  чтение спорно. */
export function etkEndSideIn(source: unknown, value: unknown, legacy: { a: RegExp; b: RegExp } = ETK_LEGACY_SIDE, trim = true): "A" | "B" | "" {
  if (etkEndLettersAB(source)) return etkEndSide(value);
  const raw = value == null ? "" : String(value), text = trim ? raw.trim() : raw;
  return legacy.a.test(text) ? "A" : legacy.b.test(text) ? "B" : "";
}
