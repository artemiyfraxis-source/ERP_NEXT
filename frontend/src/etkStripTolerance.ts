// Допуск длины зачистки по умолчанию на листе операции (владелец 28.12.2026). Одно место для строк «Проверить», «Чисел этого изделия» и чипов
// экрана «У станка» и для печати листа; в ЭТК ничего не пишется, поэтому выданные карты и новые сборки рисуются одинаково. «Печать
// комплекта», листы ТД, шаги, рисунок и уставка станка берут число без допуска.
//
//   простой конец (свободный, под пайку, в сросток без карты PRS_)   ±1 мм     («1»)
//   конец под контакт                                              ±0,2 мм   («там +-0.2 но все зависит от размера контакта»);
//                                                                  у контакта в БД.ТЕР свой диапазон — он и есть норма
//   лужёный конец, оболочка кабеля, ступени коаксиала              нет
//
// Допуск появляется, только когда вся карта — эта и другие операции — о длине зачистки сама ничего не говорит, а маршрут карты точно знает, что с концом будет.
// Сомнение — число карты без допуска, как было.
import { crimpText, etkCrimpEnds, etkCutEnds } from "./etkDraw";
import { etkConfigOp } from "./etkPfArt";
import { etkStripKind } from "./etkStrip";

type Row = Record<string, unknown>;
export type StripEnd = "A" | "B";

const obj = (value: unknown): Row => (value && typeof value === "object" && !Array.isArray(value) ? value as Row : {});
const list = (value: unknown): Row[] => (Array.isArray(value) ? value.map(obj) : []);
const str = (value: unknown) => (value == null ? "" : String(value));
const number = (value: unknown) => Number(str(value).replace(",", "."));
const ENDS: StripEnd[] = ["A", "B"];

export const STRIP_PLAIN_TOLERANCE = "±1 мм";
export const STRIP_CRIMP_TOLERANCE = "±0,2 мм";

/** Одно число без своего допуска: «4», «3,5 мм», «3 мм (лужение)»; «3–4», «3,2 ±0,2», «не менее 5» — не оно. */
const BARE = /^(\d+(?:[.,]\d+)?)(?:\s*мм)?(\s*\([^)]*\))?$/;
const bare = (value: string): string => { const found = value.trim().match(BARE); return found && number(found[1]) > 0 ? found[1] : ""; };
export const isBareStrip = (value: string): boolean => Boolean(bare(value));

const RANGE = /^(\d+(?:[.,]\d+)?)\s*[–—-]\s*(\d+(?:[.,]\d+)?)(?:\s*мм)?$/;
/** «3,00 - 3,50», «6,35 - 7,62 (справочно)» → «3,00–3,50 мм», «6,35–7,62 мм»; не диапазон — пусто. */
const rangeText = (value: string): string => { const found = value.trim().replace(/\s*\([^)]*\)$/, "").match(RANGE); return found && number(found[1]) < number(found[2]) ? `${found[1]}–${found[2]} мм` : ""; };
const inside = (value: string, range: string): boolean => { const found = range.match(RANGE); return Boolean(found) && number(value) >= number(found![1]) && number(value) <= number(found![2]); };

/* ── Что будет с концом по маршруту карты ────────────────────────────────────────────────────────────────────── */

/** `plain` — зачищен и всё; `crimp` — под контакт; `none` — лужение, не зачищен или маршрут не говорит. */
type EndFate = "plain" | "crimp" | "none";

const norm = (text: unknown) => str(text).trim().toLocaleLowerCase("ru-RU").replaceAll("ё", "е").replace(/\s+/g, " ");
const isWireCut = (operation: Row) => /^cutWire/i.test(str(operation.type));
/** Обжим отдельной операцией: опрессовка контакта, наконечника, сростка гильзой (`PRS_НШВИ`, `PRS_COPPER`); сросток без карты PRS_ — нет. */
const isPress = (operation: Row) => !isWireCut(operation) && (/^prs/i.test(str(operation.type)) || /^PRS_/i.test(str(operation.code).trim()) || etkCrimpEnds(obj(operation.fields)).length > 0);
/** Лужение отдельной операцией. Какой конец лудят, она не говорит. */
const isTinning = (operation: Row) => !isWireCut(operation) && (/^tin/i.test(str(operation.type)) || /(?:^|[_+])TIN(?:$|[_+])/i.test(str(operation.code)));

const wiresOf = (operation: Row): Row[] => list(obj(operation.fields).wires).filter((wire) => norm(wire.art || wire.name));
const sameName = (a: Row, b: Row) => norm(a.art || a.name) === norm(b.art || b.name);
const sameWire = (a: Row, b: Row) => sameName(a, b) && number(a.length) > 0 && number(a.length) === number(b.length);

/** Тот ли провод берёт операция `other`: `yes` — единственный провод карты с этим названием и длиной; `no` — у неё другие провода; `maybe` —
 *  проводов не названо, такого среди резок карты нет или их несколько. */
function takes(other: Row, wire: Row, cuts: Row[]): "yes" | "no" | "maybe" {
  const own = wiresOf(other);
  if (!own.length) return "maybe";
  let doubt = false;
  for (const item of own) {
    const found = cuts.filter((candidate) => sameWire(candidate, item)), named = found.length ? found : cuts.filter((candidate) => sameName(candidate, item));
    if (named.includes(wire) && found.length === 1) return "yes";
    if (!named.length || named.includes(wire)) doubt = true;
  }
  return doubt ? "maybe" : "no";
}

/** Концы, которые обжимает сама операция; сторона не названа (сросток гильзой) — пусто. */
function pressedEnds(operation: Row): StripEnd[] {
  const entries = etkCrimpEnds(obj(operation.fields)).flatMap((entry) => entry.ends);
  if (entries.length) return ENDS.filter((end) => entries.includes(end));
  if (!/^prs/i.test(str(operation.type))) return [];
  return /B$/.test(str(operation.type)) || operation.side === "B" ? ["B"] : /A$/.test(str(operation.type)) || operation.side === "A" ? ["A"] : [];
}

type Route = { fate: EndFate; presses: Row[] };

/** Что будет с концом `end` каждого провода операции; у проводов по-разному — `none`. */
function routeOf(operation: Row, document: Row | null | undefined, end: StripEnd): Route {
  const nothing: Route = { fate: "none", presses: [] }, config = obj(obj(document).build_config), operations = list(obj(document).operations);
  const same = (other: Row) => str(other.position) === str(operation.position);
  if (!Object.keys(config).length || !operations.some((other) => same(other) && other.type === operation.type)) return nothing;
  const cut = isWireCut(operation) ? etkCutEnds(operation)[end === "B" ? "b" : "a"].kind : null;
  if (cut === "crimp" || (isPress(operation) && pressedEnds(operation).includes(end))) return { fate: "crimp", presses: [operation] };
  if (cut !== "strip") return nothing; // ручная разделка отдельной операцией: откуда её провод, маршрут не говорит
  // Провода берутся из самой карты, чтобы сравнивать одни и те же строки.
  const own = wiresOf(operations.find(same)!), cuts = operations.filter(isWireCut).flatMap(wiresOf), others = operations.filter((other) => !same(other) && (isPress(other) || isTinning(other)));
  if (!own.length || own.some((wire) => !cuts.includes(wire))) return nothing;
  const routes = own.map((wire): Route => {
    const presses: Row[] = [];
    for (const other of others) {
      const taken = takes(other, wire, cuts);
      if (taken === "no") continue;
      const ends = pressedEnds(other);
      // Чей провод или какой конец, не ясно; сборка по схеме — сторона у обжима разъёма, а не провода; лужение конца не называет.
      if (taken === "maybe" ? !ends.length || ends.includes(end) || config.tab === "complex" || isTinning(other) : isTinning(other) || !ends.length || config.tab === "complex") return nothing;
      if (taken === "yes" && ends.includes(end)) presses.push(other);
    }
    return { fate: presses.length ? "crimp" : "plain", presses };
  });
  return routes.every((route) => route.fate === routes[0].fate) ? { fate: routes[0].fate, presses: [...new Set(routes.flatMap((route) => route.presses))] } : nothing;
}

/** Зачистка контакта из БД.ТЕР для проводов операции: строка сборки (`terminalNorm.bySection`), в которой назван каждый провод, и запись
 *  обжима этого конца. Диапазон — он; одно число или пустая ячейка — пусто (допуск ±0,2 мм); строки с нашим проводом нет, ячейки зачистки в
 *  ней нет, в ячейке не число и не диапазон, у проводов по-разному — `null`: неизвестно. */
function contactRange(operation: Row, presses: Row[], end: StripEnd, document: Row | null | undefined): string | null {
  const configOf = etkConfigOp(document), found = new Set<string | null>();
  const read = (value: unknown): string | null => { const text = crimpText(value); return rangeText(text) || (!text || bare(text) ? "" : null); };
  for (const press of presses) {
    const config = configOf(press), second = end === "B" && config.terminalNormB ? obj(config.terminalNormB) : null;
    const terminal = second ?? ((config.side === "B" ? "B" : "A") === end ? obj(config.terminalNorm) : {}), sections = list(terminal.bySection);
    // Запись обжима несёт число станка вместо ячейки контакта, поэтому из неё берётся только диапазон.
    etkCrimpEnds(obj(press.fields)).filter((entry) => entry.ends.includes(end)).map((entry) => rangeText(crimpText(entry.strip))).filter(Boolean).forEach((range) => found.add(range));
    for (const wire of wiresOf(operation)) {
      const mine = sections.filter((row) => Array.isArray(row.wires) && row.wires.some((name) => [norm(wire.art), norm(wire.name)].includes(norm(name))));
      if (!mine.length) found.add(null);
      mine.forEach((row) => found.add("strip" in row ? read(row.strip) : null));
    }
  }
  return found.size === 1 ? [...found][0] : null;
}

/* ── Что о длине конца говорит сама карта ────────────────────────────────────────────────────────────────────── */

const MM = /(\d+(?:[.,]\d+)?)(?:\s*[–—-]\s*(\d+(?:[.,]\d+)?))?\s*мм(?![²³2\p{L}])/gu;
/** Отклонение со знаком («±0,5», «+0,5/−0», «(+/-) 0,2») и слова предела — ограничивают и то же число, что в карте («не более 5 мм»). */
const SIGNED = /(?:±|\+\s*\/\s*[-−–]|[+−]\s*\d|\/\s*[-−–]\s*\d)/u;
const BOUND = /не\s+(?:более|менее|выше|ниже|больше|меньше|длиннее|короче)|превыша|превыси|(?:бол(?:ее|ьше)|мен(?:ее|ьше)|свыше|длиннее|короче|максимум|минимум|предел|отклонени|допуск|min|max|до|от)(?![а-яёa-z])|[≤≥<>]/iu;
/** Длина зачистки: «длину зачистки», «длина, зачистка», «L зачистки»; о конце — «зачищенный», «оголённый», «лужёный», «сторона В». */
const STRIP_LENGTH = /длин[а-яё]*(?:\s*,|\s+и)?\s+зачистк|L\s+зачистк/iu;
const ABOUT_END = /зачист|зачищ|огол[её]н|луж[её]н|залуж|(?:сторон|кон[её]?ц)[а-яё]*\s+[АAВBБ](?!\p{L})/iu;
/** «Сторона В: 2–3 мм», «L зачистки стороны В — 2–3 мм» — диапазон конца, названный прямо. */
const SAID = /^(?:(?:сторона|конец)\s+([АAВBБ])|L\s+зачистки(?:\s+(?:стороны|конца)\s+([АAВBБ]))?)\s*[:—–-]\s*(\d[^;]*)$/iu;

/** Числа длин самой карты: зачистка концов и жил, длины проводов. Они в шаге — значения, а не пределы. */
function ownNumbers(operation: Row): Set<number> {
  const fields = obj(operation.fields), strip = obj(fields.strip);
  return new Set([strip.lenA, strip.lenB, strip.coreA, strip.coreB, ...etkCrimpEnds(fields).map((entry) => entry.strip), ...list(fields.wires).map((wire) => wire.length)].map(number).filter((value) => value > 0));
}

/** Есть ли в тексте предел в миллиметрах: диапазон, отклонение, чужое число или слово предела при числе. */
function limits(text: string, own: Set<number>): boolean {
  const found = [...text.matchAll(MM)];
  if (SIGNED.test(text) && /\d/.test(text)) return true;
  return found.length > 0 && (BOUND.test(text) || found.some(([, from, to]) => Boolean(to) || !own.has(number(from))));
}

/** Слова о зачистке: «зачистить», «зачищенный», «снять изоляцию». */
const STRIP_WORD = /зачи[сщ]|сня(?:т|ти)[а-яё]*\s+изоляци|изоляци[а-яё]*\s+сня/iu, STRIPPED = /зачи[сщ]|огол[её]н|сня(?:т|ти)[а-яё]*\s+изоляци/iu;
/** Другие величины у шагов со словом о зачистке — весь список из библиотеки карт: вылет жилы (PRS_TERMINAL_*), зазор до чашки и нелужёный участок
 *  (SDR_*), оголённый участок сварки (US_WELD), нахлёст трубки, высота обжима, длина от края оболочки (INS_RJ). Нет в списке — предел зачистки. */
const OTHER_SIZE = /вылет|зазор|нахл[её]ст|высот|нелуж[её]н|огол[её]нн[а-яё]*\s+участ|от\s+(?:края\s+|среза\s+|торца\s+)?оболочк/iu;

const NUMBER = "\\d+(?:[.,]\\d+)?", SIGN = "(?:±|\\+\\s*/\\s*[-−–]|[+−]|/\\s*[-−–])";
/** Размер целиком: «5–6 мм», «10±2 мм», «+0,5/−0», «±0,5». */
const SIZE = new RegExp(`(?:${SIGN}\\)?\\s*)?${NUMBER}(?:\\s*\\(?(?:${SIGN}\\)?|[–—-]|\\.{2,}|…)\\s*${NUMBER})*(\\s*мм(?![²³2\\p{L}]))?`, "gu");
/** Конец фразы: «;», строка, точка. Точка сокращения («п. 4.2», «табл. 1») и точка между цифрами фразу не рвут. */
const PHRASE_END = /[;\n]|(?<!(?:^|[^\p{L}])(?:пп?|табл|разд|рис|прил|ред|см|гл|ч))(?:(?<!\d)\.\s|\.\s(?!\s*\d))/iu;
const FILLER = /при\s+отсутствии(?:\s+в\s+(?:КД|ДИ))?|по\s+(?:КД|ДИ|чертежу|документации\s+изготовителя)/giu;
const wordless = (text: string) => !/\p{L}{2,}/u.test(text.replace(FILLER, " ").replace(new RegExp(BOUND.source, "giu"), " ").replace(/(?<!\p{L})(?:не|на|мм)(?!\p{L})/giu, " "));

/** Допуск без единицы: «5–6», «не более 5», «длина 5–6»; число самой карты без слова предела и номер пункта — не предел. */
function nakedLimit(phrase: string, own: Set<number>): boolean {
  if (/\d\.\d+\.\d/.test(phrase) || !wordless(phrase.replace(/(?:длин|зачи[сщ]|сторон|кон[её]?ц)[а-яё]*/giu, " "))) return false;
  return [...phrase.matchAll(SIZE)].some(([size]) => BOUND.test(phrase) || !own.has(number(size.replace(/\s*мм$/, ""))));
}
const limitsTolerance = (tolerance: string, own: Set<number>): boolean => limits(tolerance, own) || tolerance.split(PHRASE_END).some((phrase) => nakedLimit(phrase, own));

/** Название размера — ближайшие слова перед ним в той же фразе: «Вылет жилы — по ДИ, не более 1,5 мм» → «Вылет жилы — по ДИ». */
const sizeName = (before: string): string => before.split(/[,(:]/).reverse().find((part) => !wordless(part)) ?? "";
/** Предел, который не назван другой величиной из списка: без названия, с незнакомым названием или словом о зачистке — предел длины зачистки. */
function limitsUnknown(text: string, own: Set<number>, tolerance = false): boolean {
  return text.split(PHRASE_END).some((phrase) => {
    const naked = tolerance && nakedLimit(phrase, own);
    if (!naked && !limits(phrase, own)) return false;
    const sizes = [...phrase.matchAll(SIZE)].filter(([size, unit]) => naked || Boolean(unit) || SIGNED.test(size));
    let from = 0;
    const names = sizes.map((size) => { const name = sizeName(phrase.slice(from, size.index)); from = size.index + size[0].length; return name; });
    return !names.length || names.some((name) => !OTHER_SIZE.test(name) || STRIP_WORD.test(name));
  });
}

/** Допуск тестового реза: сборщик ставит его из допуска длины реза этой операции — это длина реза, а не зачистки. */
const isTestCut = (operation: Row, text: string, tolerance: string) => {
  const cut = str(obj(operation.fields).cutTolerance).replace(/\s+/g, "");
  return Boolean(cut) && tolerance.replace(/\s+/g, "") === cut && /тестов[а-яё]*\s+рез/iu.test(text) && !STRIP_LENGTH.test(text);
};

/** Шаг или дефект любой операции карты, который говорит о зачистке и называет предел: «длина зачистки» — любой предел в тексте или допуске;
 *  прочие слова о зачистке — предел, не названный другой величиной (`OTHER_SIZE`). Чей это конец и провод, не разбирается: сомнение — число
 *  карты у всей карты. */
function limitsStrip(operation: Row): boolean {
  const card = obj(operation.card), own = ownNumbers(operation);
  return list(card.steps).some((step) => {
    const text = str(step.text), tolerance = str(step.tolerance), whole = `${text}\n${tolerance}`;
    if (!STRIP_WORD.test(whole)) return false;
    if (isTestCut(operation, text, tolerance)) return limitsUnknown(text, own);
    if (STRIP_LENGTH.test(whole)) return limits(text, own) || limitsTolerance(tolerance, own);
    return limitsUnknown(text, own) || limitsUnknown(tolerance, own, true);
  }) || str(card.defects).split("\n").some((line) => STRIP_WORD.test(line) && limitsUnknown(line, own));
}

/** Пределы самой операции: сверх `limitsStrip` — любой предел в допуске шага, где есть «зачист…», и предел рядом со словом о зачищенном,
 *  лужёном или названном конце. */
function limitsHere(operation: Row): boolean {
  const card = obj(operation.card), own = ownNumbers(operation);
  const lines = (text: string) => text.split(/\n/).some((line) => ABOUT_END.test(line) && limits(line, own));
  return list(card.steps).some((step) => {
    const text = str(step.text), tolerance = str(step.tolerance);
    if (lines(text) || lines(tolerance)) return true;
    return STRIPPED.test(text) && limitsTolerance(tolerance, own) && !isTestCut(operation, text, tolerance);
  }) || lines(str(card.defects));
}

/** Говорит ли карта о длине зачистки сама — эта операция или любая другая: тогда допуска по умолчанию нет. */
const cardLimits = (operation: Row, document: Row | null | undefined): boolean =>
  limitsHere(operation) || [operation, ...list(obj(document).operations)].some(limitsStrip);

/** Диапазон, который шаг о длине зачистки прямо назвал для конца; назван и другой — пусто. Шаг о высоте обжима — не о зачистке. */
function saidRange(operation: Row, end: StripEnd): string {
  const ranges = new Set<string>();
  list(obj(operation.card).steps).forEach((step) => {
    if (!STRIP_LENGTH.test(str(step.text)) || /высот/i.test(str(step.text))) return;
    str(step.tolerance).split(/[;\n]/).forEach((part) => {
      const found = part.trim().match(SAID), letter = found?.[1] || found?.[2];
      if (found && (!letter || (/[АA]/i.test(letter) ? "A" : "B") === end)) ranges.add(rangeText(found[3]));
    });
  });
  return ranges.size === 1 ? [...ranges][0] : "";
}

/* ── Допуск длины конца ──────────────────────────────────────────────────────────────────────────────────────── */

/** `norm` — диапазон конца: названный картой или контакта; `tolerance` — допуск по умолчанию; пусто — нет. */
export type StripFact = { norm: string; tolerance: string };

/** Операция со знанием карты целиком: её читают строки «Проверить», числа, чипы и печать листа. */
export function withStripFacts(operation: Row, document?: Row | null): Row {
  const silent = etkStripKind(operation) !== "coax" && !cardLimits(operation, document);
  const fact = (end: StripEnd): StripFact => {
    const said = saidRange(operation, end);
    if (said || !silent) return { norm: said, tolerance: "" };
    const { fate, presses } = routeOf(operation, document, end);
    if (fate !== "crimp") return { norm: "", tolerance: fate === "plain" ? STRIP_PLAIN_TOLERANCE : "" };
    const range = contactRange(operation, presses, end, document);
    return { norm: range ?? "", tolerance: range === "" ? STRIP_CRIMP_TOLERANCE : "" };
  };
  return { ...operation, stripFacts: { A: fact("A"), B: fact("B") } };
}

const factOf = (operation: Row, end: StripEnd): StripFact => (obj(operation.stripFacts)[end] as StripFact | undefined) ?? { norm: "", tolerance: "" };

/** Длина зачистки конца с допуском — «Числа» и чипы: «4 ±1 мм», «3,2 ±0,2 мм». Свой допуск или диапазон поля, диапазон контакта и операция
 *  без `withStripFacts` — число как в карте. */
export function stripTolerance(operation: Row, end: StripEnd, value: string): string {
  const own = bare(value), { tolerance } = factOf(operation, end);
  return own && tolerance ? `${own} ${tolerance}${value.trim().match(BARE)?.[2] ?? ""}` : value;
}

/** Норма длины зачистки конца в «Проверить»: диапазон карты или контакта, когда число карты в нём, иначе — как `stripTolerance`. */
export function stripNorm(operation: Row, end: StripEnd, value: string): string {
  const own = bare(value), range = factOf(operation, end).norm;
  return own && range && inside(own, range) ? range : stripTolerance(operation, end, value);
}
