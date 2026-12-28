// Длина зачистки и разделки на листе операции (экран «У станка» и печать листа): что лежит в `fields.strip` и какой у длины допуск. Одно
// место для строк «Проверить», чисел и чипов; в ЭТК ничего не пишется, поэтому новые сборки рисуются этим же правилом. Уставка станка
// (очередь резки, наладка), шаги, рисунок и комплект ТД берут число без допуска.
//
// Допуск по умолчанию ±1 мм (владелец 28.12.2026: «1») — только когда карта сама ничего другого не говорит и конец точно зачищен и всё:
// не под контакт (ни здесь, ни дальше по маршруту), не под лужение, без своего диапазона или допуска в поле, в шагах и в дефектах.
// Иначе — число карты, как было; диапазон карты для этого конца — он и есть норма.
import { etkCrimpEnds, etkCutEnds } from "./etkDraw";

type Row = Record<string, unknown>;
export type StripEnd = "A" | "B";

const obj = (value: unknown): Row => (value && typeof value === "object" && !Array.isArray(value) ? value as Row : {});
const list = (value: unknown): Row[] => (Array.isArray(value) ? value.map(obj) : []);
const str = (value: unknown) => (value == null ? "" : String(value));
const ENDS: StripEnd[] = ["A", "B"];

export const STRIP_DEFAULT_TOLERANCE = "±1 мм";

/** Одно число без своего допуска: «4», «3,5 мм», «3 мм (лужение)». */
const BARE = /^(\d+(?:[.,]\d+)?)(?:\s*мм)?(\s*\([^)]*\))?$/;
export const isBareStrip = (value: string): boolean => { const found = value.trim().match(BARE); return Boolean(found) && Number(found![1].replace(",", ".")) > 0; };

/** Что снимает операция: `wire` — изоляцию провода (`lenA`/`lenB` — зачистка); `cable` — оболочку кабеля (`lenA`/`lenB`) и, если названы,
 *  изоляцию жил (`coreA`/`coreB`); `coax` — ступени коаксиала под пайку (оболочка, оплётка, диэлектрик). */
export function etkStripKind(operation: Row): "wire" | "cable" | "coax" {
  const strip = obj(obj(operation.fields).strip), code = str(operation.code).trim();
  if ("braidA" in strip || "braidB" in strip) return "coax";
  if ("coreA" in strip || "coreB" in strip || /(?:CUT|STRIP)_(?:COAX|CABLE)/i.test(code)) return "cable";
  return operation.type === "stripCable" && !/^STRIP_WIRE/i.test(code) ? "cable" : "wire";
}

/* ── Конец по маршруту карты ─────────────────────────────────────────────────────────────────────────────────── */

const norm = (text: unknown) => str(text).trim().toLocaleLowerCase("ru-RU").replaceAll("ё", "е").replace(/\s+/g, " ");
const isCutting = (operation: Row) => /^cutWire/i.test(str(operation.type)) || operation.type === "stripCable";
/** Обжим контакта или наконечника отдельной операцией (сросток гильзой — `splice` — не контакт). */
const isPress = (operation: Row) => !isCutting(operation) && operation.type !== "splice"
  && (/^prs/i.test(str(operation.type)) || /^PRS_/i.test(str(operation.code)) || etkCrimpEnds(obj(operation.fields)).length > 0);

/** Концы, которые обжимает сама операция: записи обжима, код карты резки (+1crimp, +2crimp), сторона опрессовки. */
function crimpedHere(operation: Row): StripEnd[] {
  const entries = etkCrimpEnds(obj(operation.fields)).flatMap((entry) => entry.ends);
  if (isPress(operation) && !entries.length) return [/B$/.test(str(operation.type)) || operation.side === "B" ? "B" : "A"];
  const cut = /^cutWire/i.test(str(operation.type)) ? etkCutEnds(operation) : null;
  return ENDS.filter((end) => entries.includes(end) || cut?.[end === "B" ? "b" : "a"].kind === "crimp");
}

const wiresOf = (operation: Row): Row[] => { const wires = list(obj(operation.fields).wires); return wires.length ? wires : etkCrimpEnds(obj(operation.fields)).filter((entry) => entry.wire).map((entry): Row => ({ name: entry.wire })); };
const alike = (a: Row, b: Row) => { const x = norm(a.art || a.name), y = norm(b.art || b.name); return Boolean(x && y) && (x.startsWith(y) || y.startsWith(x)); };

/** Обжимает ли операция `press` провод операции `own`. Провод ищется среди всех резок карты: по названию и длине; длина не сошлась ни с
 *  одной — по названию; названия нет или не сошлось — неизвестно чей, то есть, может быть, и этот. */
function pressesWire(own: Row, press: Row, cuts: Row[]): boolean {
  const wires = wiresOf(press);
  if (!wires.length || !wiresOf(own).length) return true;
  return wires.some((wire) => {
    const exact = (item: Row) => alike(item, wire) && Number(item.length) > 0 && Number(item.length) === Number(wire.length);
    const by = [exact, (item: Row) => alike(item, wire)].find((test) => cuts.some((cut) => wiresOf(cut).some(test)));
    return !by || wiresOf(own).some(by);
  });
}

/** Концы, которые обжимают в контакт здесь или дальше по маршруту. Маршрута нет или операции в нём нет — `null`: неизвестно. Сборка по схеме
 *  (`tab: complex`): сторона обжима — разъёма, а не провода, поэтому обжатый где-то провод считается обжатым с обоих концов. */
function crimpedEnds(operation: Row, document: Row | null | undefined): StripEnd[] | null {
  const operations = list(obj(document).operations), complex = obj(obj(document).build_config).tab === "complex";
  if (!operations.some((other) => str(other.position) === str(operation.position) && other.type === operation.type)) return null;
  const cuts = operations.filter(isCutting);
  const later = operations.filter((other) => str(other.position) !== str(operation.position) && isPress(other) && pressesWire(operation, other, cuts));
  return [...new Set([...crimpedHere(operation), ...later.flatMap((other) => (complex ? ENDS : crimpedHere(other)))])];
}

/* ── Что о длине конца говорит сама карта ────────────────────────────────────────────────────────────────────── */

const NUMBER = String.raw`\d+(?:[.,]\d+)?`;
const RANGE = String.raw`${NUMBER}\s*[–—-]\s*${NUMBER}\s*мм(?![²³\p{L}])`;
/** Диапазон, допуск или предел в миллиметрах. */
const LIMIT = new RegExp(String.raw`${RANGE}|(?:±|\(\+/-\)|\+/-)\s*${NUMBER}\s*мм|(?:не\s+более|не\s+менее|длиннее|короче|до|≤|≥)\s*${NUMBER}\s*мм(?![²³\p{L}])`, "giu");
const END_NAME = /(?:[Сс]торон|[Кк]он[её]?ц)[а-яё]*\s+([АAВBБ])(?![\p{L}\d])/gu;
const TINNED = /луж[её]н|залуж/iu;
/** Длина зачистки; «вылет жил» — мера обжима (за край втулки), а не она. */
const ABOUT_STRIP = /зачист|зачищ|оголен|оголё/iu;
/** «Сторона В: 2–3 мм», «L зачистки стороны В — 2–3 мм» — норма конца, названная картой прямо. */
const SAID = new RegExp(String.raw`^(?:(?:сторона|конец)\s+([АAВBБ])|L\s+зачистки(?:\s+(?:стороны|конца)\s+([АAВBБ]))?)\s*[:—–-]\s*(${RANGE})$`, "iu");
const endKey = (letter: string): StripEnd => (/[АA]/i.test(letter) ? "A" : "B");

type Said = { ranges: Set<string>; speaks: boolean };

/** Диапазоны и допуски длины конца в шагах и дефектах карты. `ranges` — названные прямо; `speaks` — карта что-то о длине этого конца
 *  говорит (хотя бы и не прямо), и допуск по умолчанию спорил бы с ней. Конец у числа — ближайший названный перед ним, «лужёный конец» —
 *  тот, что лудят, без имени — оба. */
function cardSays(operation: Row): Record<StripEnd, Said> {
  const out: Record<StripEnd, Said> = { A: { ranges: new Set(), speaks: false }, B: { ranges: new Set(), speaks: false } };
  const card = obj(operation.card), cut = /^cutWire/i.test(str(operation.type)) ? etkCutEnds(operation) : null;
  const tin = ENDS.filter((end) => cut?.[end === "B" ? "b" : "a"].kind === "tin");
  const hear = (text: string) => text.split(/[;\n]|\.\s+/).forEach((part) => {
    for (const found of part.matchAll(LIMIT)) {
      const before = part.slice(0, found.index), named = [...before.matchAll(END_NAME)].at(-1)?.[1];
      if (!named && !ABOUT_STRIP.test(part) && !TINNED.test(part)) continue;
      (named ? [endKey(named)] : TINNED.test(part) && !ABOUT_STRIP.test(before) && tin.length ? tin : ENDS).forEach((end) => { out[end].speaks = true; });
    }
  });
  list(card.steps).forEach((step) => {
    const text = str(step.text), tolerance = str(step.tolerance), strip = /длин[а-яё]*(?:\s*,|\s+и)?\s+зачистк/iu.test(text);
    hear(text);
    hear(tolerance);
    // Допуск без слов («±0,5 мм») у шага о длине зачистки — её допуск; «Зазор: 0,5–1,5 мм» — другая величина, у «тестового реза» — длина реза.
    if (strip && tolerance.split(/[;\n]/).some((part) => [...part.matchAll(LIMIT)].length > 0 && !/\p{L}/u.test(part.replace(LIMIT, " ").replace(/допуск/iu, " ")))) ENDS.forEach((end) => { out[end].speaks = true; });
    if (!strip && !TINNED.test(text)) return;
    tolerance.split(/[;\n]/).forEach((part) => {
      const said = part.trim().match(SAID);
      if (!said) return;
      const letter = said[1] || said[2], range = said[3].replace(/\s*[–—-]\s*/, "–").replace(/\s*мм$/, " мм");
      (letter ? [endKey(letter)] : ENDS).forEach((end) => out[end].ranges.add(range));
    });
  });
  hear(str(card.defects));
  return out;
}

/* ── Допуск длины конца ──────────────────────────────────────────────────────────────────────────────────────── */

/** Что известно о длине конца: `norm` — диапазон, который карта назвала сама; `plain` — конец зачищен и всё, а карта о допуске молчит. */
export type StripFact = { norm: string; plain: boolean };

/** Операция со знанием карты целиком: её читают строки «Проверить», числа, чипы и печать листа. */
export function withStripFacts(operation: Row, document?: Row | null): Row {
  const crimped = crimpedEnds(operation, document), said = cardSays(operation), cut = /^cutWire/i.test(str(operation.type)) ? etkCutEnds(operation) : null;
  const fact = (end: StripEnd): StripFact => ({
    norm: said[end].ranges.size === 1 ? [...said[end].ranges][0] : "",
    plain: crimped !== null && !crimped.includes(end) && !said[end].speaks && (cut ? cut[end === "B" ? "b" : "a"].kind === "strip" : operation.type === "stripCable"),
  });
  return { ...operation, stripFacts: { A: fact("A"), B: fact("B") } };
}

const factOf = (operation: Row, end: StripEnd): StripFact => (obj(operation.stripFacts)[end] as StripFact | undefined) ?? { norm: "", plain: false };

/** Длина зачистки конца `end` с допуском: своя («3–4 мм», «3,2 ±0,2») — как в карте; ±1 мм — только простому концу; прочие — число карты.
 *  Операция без `withStripFacts` о маршруте не знает — допуска нет. */
export function stripTolerance(operation: Row, end: StripEnd, value: string): string {
  const found = value.trim().match(BARE);
  return found && isBareStrip(value) && factOf(operation, end).plain ? `${found[1]} ${STRIP_DEFAULT_TOLERANCE}${found[2] ?? ""}` : value;
}

/** Норма длины зачистки в «Проверить»: диапазон, названный картой для этого конца, иначе длина с допуском (`stripTolerance`). */
export function stripNormOf(operation: Row, end: StripEnd, value: string): string {
  return isBareStrip(value) && factOf(operation, end).norm || stripTolerance(operation, end, value);
}
