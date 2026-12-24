import { pinoutRecord, restorePinout } from "./pinoutCheck";
import {
  CRIMP_BOTH_, END_LETTERS_AB_, FOLD_STRIP_MM_, JACKET_SHRINK_LEN_MM_, JACKET_STRIP_MM_, LENGTH_MAX_MM_, NO_WIRES, REF_TUBE_, SPLICE_REST_, SPLICE_STRIP_MM_, WRAP_SLOTS_, compMarkKey, emptyRework, endLetterRu_, formatCorePins_,
  cutterStrip_, NO_DATA_, numberRange_, initState, isLugConn_, isReferenceMark, isRjConn_, makeGen, opOrderFromConfig, parsePinList_, savedComplex, splMethodFromConfig, switchGenTab, withOtkFromConfig, type Comp,
  type Endpoint, type Gen, type GenData, type GenState, type HsRow, type Side, type WireEntry, type WireEnd,
} from "./tcGenLogic";
import { KD_PRINT_KEY, markRowsFromConfig, seedMarks } from "./tcGenMarks";
import { wireMarksFromDefaults, type WireMarkDefaults } from "./tcGenWireMarks";
import { lugTypeByArt } from "./tcGenLugs";
import type { TwistRow } from "./twistGroups";
import ENRICHED from "./genEnrichedKeys.json";

/*
 * Пересборка выданной ЭТК без снимка формы (TC-N01, 663К.2: 18 карт выданы до `build_config.gen_state`). Форма
 * собирается обратно из того, что хранит сама сборка: кабели и длины (`wires`), разъёмы и терминалы (`ep` операций
 * обжима, вставки, пайки), разделка (`strip`), свивка и лужение, карты и времена операций, метки, распиновка.
 *
 * Это обратный ход buildConfig, а не подбор: каждый параметр читается там, куда его пишет генератор, — разделка оболочки и жил из
 * резки и зачистки своего конца, длины трубок из отрезков их резки в том порядке, в каком он их складывает. Подгонка ниже решает
 * только то, чему в сборке есть несколько прочтений, и ничего из записанного не выбрасывает. Прочтения равны или записано то, чего
 * форма не умеет, — это пункт «не восстановлено»: форма никогда не открывается пустой или с другой сборкой молча.
 * Ничего не пишется — только состояние формы в браузере.
 */

type Row = Record<string, unknown>;
const isRow = (value: unknown): value is Row => !!value && typeof value === "object" && !Array.isArray(value);
const rows = (value: unknown): Row[] => (Array.isArray(value) ? value.filter(isRow) : []);
const text = (value: unknown) => (value == null ? "" : String(value));
const norm = (value: unknown) => text(value).trim().toLowerCase();
/** Одно и то же значение: порядок ключей не важен (в базе он свой), поле без значения — то же, что нет поля. */
const same = (a: unknown, b: unknown): boolean => a === b
  || (Array.isArray(a) && Array.isArray(b) ? a.length === b.length && a.every((x, i) => same(x, b[i]))
    : isRow(a) && isRow(b) && [...new Set([...Object.keys(a), ...Object.keys(b)])].every((key) => same(a[key], b[key])));
const SIDES: Side[] = ["A", "B"];
/** Жил в строке проводов сборки: штук × жил кабеля. */
const unitsOf = (row: Row) => Math.max(1, Math.round(Number(row.qty) || 1)) * Math.max(1, Math.round(Number(row.cores) || 1));
const artName = (row: Row) => text(row.art) || text(row.name);
/** Размер на экране — с запятой; в сборке он «3,5» или «3.5»: сверяется числом, диапазон и прочее — текстом. */
const sizeRu = (value: unknown) => text(value).trim().replace(/\./g, ",") || "—";
const sameSize = (a: unknown, b: unknown) => {
  const x = text(a).trim().replace(",", "."), y = text(b).trim().replace(",", ".");
  return x === y || (x !== "" && y !== "" && Number.isFinite(Number(x)) && Number(x) === Number(y));
};

// ── Сборка, какой её строит форма ──────────────────────────────────────────

/** Ключи, которых сервер не сравнивает (etk_derive.comparable_document) или которые форма шлёт отдельно от сборки;
 *  нормы БД.ОП, выпущенные обновлением ЭТК (`operationNormsAccepted`), и его пометка о них — не часть формы. */
const SKIP_KEYS = new Set(["gen_state", "kitNotInOperations", "operationNormsAccepted", "operationNormsFromReference"]);
/** Пишет сервер в строки проводов при сборке (techcard_build: похожие марки БД.ПРОВ и Ø базы, когда в карте другой): генератор их не знает. */
const WIRE_SERVER_KEYS = ["refSimilar", "refValue"];

/** Сборка, какой её прислал генератор: без того, что сервер дописывает из справочников при каждой сборке (нормы обжима,
 *  оборудование карт операций, времена протяжки, норма КСВН, станок по модели БД.ОБ, Ø проводов по `refOwned`…). Список —
 *  `genEnrichedKeys.json` по `with_technology` (backend/app/workflows/techcard_build.py); что каждый энричер пишет только
 *  эти ключи, проверяет backend/tests/workflows/test_enriched_keys_contract.py. */
function stripEnriched(config: Row): Row {
  const inputs = JSON.parse(JSON.stringify(config)) as Row;
  const owned = inputs.refOwned;
  ENRICHED.top.forEach((key) => { delete inputs[key]; });
  rows(inputs.ops).forEach((op) => {
    ENRICHED.op.forEach((key) => { delete op[key]; });
    if (isRow(op.machine)) {
      const machine = op.machine;
      ENRICHED.opMachine.forEach((key) => { delete machine[key]; });
      // Станок, который сервер убрал (обеспечивающее оборудование), и станок без своих полей — одно и то же.
      if (!Object.keys(machine).length) delete op.machine;
    }
  });
  const coax = isRow(inputs.coax) ? inputs.coax : null;
  if (coax) ENRICHED.coax.forEach((key) => { delete coax[key]; });
  for (const side of ["sideA", "sideB"]) {
    const end = coax?.[side];
    if (isRow(end)) ENRICHED.coaxEnd.forEach((key) => { delete end[key]; });
  }
  for (const [path, recorded] of Object.entries(isRow(owned) ? owned : {})) {
    const parts = path.split("/");
    let node: unknown = inputs;
    for (const part of parts.slice(0, -1)) node = Array.isArray(node) ? node[Number(part)] : isRow(node) ? node[part] : undefined;
    const last = parts[parts.length - 1];
    if (isRow(node) && JSON.stringify(node[last]) === JSON.stringify(recorded)) delete node[last];
  }
  [...rows(inputs.wires), ...rows(inputs.ops).flatMap((op) => rows(op.wires))].forEach((wire) => WIRE_SERVER_KEYS.forEach((key) => { delete wire[key]; }));
  return inputs;
}

/** Операции без конца (стороны), которых в сборке по одной: ключ — сам вид. */
const LONE_OPS = new Set(["cutTut", "insTut", "heatTut", "insWrap", "insMark", "twist", "tin", "splice", "seal", "foldCore", "endCap"]);
/** Ключи операций сборки, выпущенной до них (до 13.10): тем же счётом, каким их ставит генератор, — вид операции, сторона и
 *  номер конца на ней (у связей по контактам он записан: `epKey`; иначе — по порядку: опрессовка и монтаж одного разъёма — один конец). Без
 *  ключей все операции были одной: пересборка теряла обжим и монтаж. Операция, которой генератор так не назвал бы, ключа не угадывает; вторая
 *  с тем же ключом — своя операция, а не та же. */
function keyedOps(ops: Row[]): Row[] {
  const taken = new Set(ops.map((op) => text(op.opKey)).filter(Boolean)), seen = new Set<string>();
  if (taken.size === ops.length) return ops;
  const ends: Record<Side, Array<{ ord: number; own: string; kinds: Set<string> }>> = { A: [], B: [] };
  let cuts = ops.filter((op) => text(op.opKey) && /^cutWire/.test(text(op.type))).length;
  const keyOf = (op: Row): string => {
    const type = text(op.type), side = op.side === "A" || op.side === "B" ? op.side : null;
    if (/^cutWire/.test(type)) { cuts += 1; return cuts > 1 ? `cutWire${cuts - 1}` : "cutWire"; }
    if (side && isRow(op.ep) && ["prsTerm", "insTerm", "solderConn", "insHousing"].includes(type)) {
      const ep = op.ep, own = JSON.stringify([ep.connArt, ep.termArt, ep.label, ep.sdrTmpl, ep.double, rows(op.wires).map((w) => [w.art, w.length, w.qty])]);
      const known = Number(/(\d+)$/.exec(text(op.epKey))?.[1]) || 0;
      let end = ends[side].find((e) => (known ? e.ord === known : e.own === own && !e.kinds.has(type)));
      if (!end) { end = { ord: known || Math.max(0, ...ends[side].map((e) => e.ord)) + 1, own, kinds: new Set() }; ends[side].push(end); }
      end.kinds.add(type);
      return `${type === "insHousing" ? "housing" : type}${side}${end.ord}`;
    }
    if (side) return "";
    return op.harness === true && type === "insTut" ? "insSleeves" : op.harness === true && type === "heatTut" ? "heatHs" : LONE_OPS.has(type) ? type : "";
  };
  return ops.map((op) => {
    const own = text(op.opKey);
    if (own && !seen.has(own)) { seen.add(own); return op; }
    let key = own ? "" : keyOf(op);
    if (!key || taken.has(key)) { let n = 1; while (taken.has(`${text(op.type)}?${n}`)) n += 1; key = `${text(op.type)}?${n}`; }
    taken.add(key);
    return { ...op, opKey: key };
  });
}

/** Контакты операции: до 10.12 — как набраны («1-6»), теперь — списком («1, 2, 3, 4, 5, 6»). Имена контактов («V, GND») остаются текстом: форма
 *  читает только номера, и такую разницу надо назвать. */
const pinText = (value: unknown) => (/^[\d\s,;:_-]+$/.test(text(value)) ? parsePinList_(value).join(", ") : value);

/** Операция в нынешней записи: контакты списком, место метки «по чертежу» (было «по КД»), «Надеть метки» (было «маркировку»), материалы усадки —
 *  каждый один раз (список повторял трубку по числу отрезков). */
function readableOp(op: Row): Row {
  const next = { ...op };
  if (Array.isArray(op.pins)) next.pins = op.pins.map(pinText);
  if (typeof op.label === "string") next.label = op.label.replace(/^Надеть маркировку /, "Надеть метки ");
  if (Array.isArray(op.shrinkMaterials)) next.shrinkMaterials = op.shrinkMaterials.filter((x, i, all) => all.findIndex((y) => same(x, y)) === i);
  if (Array.isArray(op.marks)) next.marks = op.marks.map((mark) => (isRow(mark) && typeof mark.place === "string" ? { ...mark, place: mark.place.replace(/по КД/gi, "по чертежу") } : mark));
  return next;
}

/** Сохранённая конфигурация без того, что форма не строит: снимка формы, состава вне операций, ручной схемы ПФ (её
 *  возвращает редактор схемы — `savedRoute`), принятых предупреждений, выключенного «свода материалов» (опции больше нет). */
export function comparableConfig(config: unknown): Row {
  const out: Row = {};
  if (!isRow(config)) return out;
  for (const [key, value] of Object.entries(stripEnriched(config))) {
    if (SKIP_KEYS.has(key) || (key === "materialsSheet" && !value)) continue;
    if (key === "route" && isRow(value) && value.source !== "generated") continue;
    out[key] = value;
  }
  if (Array.isArray(out.ops) && out.ops.every(isRow)) out.ops = keyedOps(rows(out.ops));
  return out;
}

/** Что построит форма (как `typicalConfig` без снимка): конфигурация генератора и распиновка. Операция без карты в ЭТК не уходит (validate) — и не
 *  сверяется; ни у одной карты нет — форма ещё не собирается, сверяются все. */
export function formConfig(D: GenData, S: GenState): Row | null {
  try {
    const gen = makeGen(D, S);
    const cfg = gen.buildConfig(), sent = rows(cfg.ops).filter((op) => text(op.templateId));
    const pinout = S.tab === "rework" ? null : pinoutRecord(gen, S);
    return comparableConfig({ ...cfg, ...(sent.length ? { ops: sent } : {}), ...(pinout ? { pinout } : {}) });
  } catch {
    return null;
  }
}

/** Поля операций, которые генератор стал писать позже: они повторяют другие поля сборки (трубки, карта по правилу, куда экран, пары свивки, ключ
 *  связей; у надевания — метки, у опрессовки — контакты своего монтажа). В старой сборке поля нет — это не потеря: сверять не с чем. */
const laterKeys = (op: Row) => ["shrinkMaterials", "cardWant", "shieldNote", "twistPairs", "epKey", ...(op.type === "insTut" ? ["marks"] : op.type === "prsTerm" ? ["pins"] : [])];

/** Построенная и сохранённая сборки для сверки: операции — в нынешней записи (readableOp). Трубки операции (`shrinkMaterials`), которых
 *  генератор не пишет, сервер дописывает по самой операции (enrich_shrink_temperatures) — они не в счёт; поля, которых в старой сборке ещё не
 *  было (laterKeys, вкладка), — тоже; распиновка и связи сборки без записи `pinout` сверяются контактами её операций. */
function aligned(built: Row, target: Row): [Row, Row] {
  const drop = (op: Row, keys: string[]) => {
    if (!keys.some((key) => key in op)) return op;
    const copy = { ...op };
    keys.forEach((key) => { delete copy[key]; });
    return copy;
  };
  // Цвета жил кабеля — у строки «Кабели»; в строках операций старая сборка их не повторяла.
  const plainWires = (op: Row, was: Row) => (rows(op.wires).some((w) => "coreColors" in w) && !rows(was.wires).some((w) => "coreColors" in w)
    ? { ...op, wires: rows(op.wires).map(({ coreColors: _colors, ...wire }) => wire) } : op);
  const byKey = (list: unknown) => new Map(rows(list).map((op) => [text(op.opKey), readableOp(op)]));
  const mine = byKey(built.ops), theirs = byKey(target.ops);
  const stored: Row = { ...target, ...(target.ops ? { ops: [...theirs].map(([key, op]) => { const now = mine.get(key); return drop(op, ENRICHED.opWhenBuildHasNone.filter((name) => name in op && !(now && name in now))); }) } : {}) };
  const now: Row = { ...built, ...(built.ops ? { ops: [...mine].map(([key, op]) => { const was = theirs.get(key); return was ? plainWires(drop(op, laterKeys(op).filter((name) => name in op && !(name in was))), was) : op; }) } : {}) };
  if (!("tab" in target)) delete now.tab;
  // Коаксиал: число каналов и экран своей стороны генератор пишет позже (экран сборки — `shieldType`).
  if (isRow(now.coax) && isRow(target.coax)) {
    const was = target.coax, coax: Row = { ...now.coax };
    for (const side of ["sideA", "sideB"]) {
      const mine = coax[side], old = was[side];
      if (isRow(mine) && isRow(old)) coax[side] = drop(mine, ["channels", "shield"].filter((key) => !(key in old)));
    }
    now.coax = coax;
  }
  if (!("pinout" in target)) { delete now.pinout; if (!("connections" in target)) delete now.connections; }
  // Подпись проверенной распиновки (`sig`) — отпечаток того же, что в ней написано; сверяется сам флаг проверки.
  for (const side of [now, stored]) if (isRow(side.pinout)) side.pinout = { ...side.pinout, ends: rows(side.pinout.ends).map(({ sig: _sig, ...end }) => end) };
  return [now, stored];
}

// ── Расстояние между сборками ──

/** Число различающихся листьев. */
function leafDiff(a: unknown, b: unknown): number {
  if (same(a, b)) return 0;
  if (Array.isArray(a) && Array.isArray(b)) {
    let n = Math.abs(a.length - b.length) * 5;
    for (let i = 0; i < Math.min(a.length, b.length); i++) n += leafDiff(a[i], b[i]);
    return n;
  }
  if (isRow(a) && isRow(b)) return [...new Set([...Object.keys(a), ...Object.keys(b)])].reduce((n, key) => n + leafDiff(a[key], b[key]), 0);
  return 1;
}
/** Разделка отличается: по концам и слоям, «3,5» и «3.2» — разные, «3,5» и «3.5» — нет. */
const stripDiff = (a: unknown, b: unknown): string[] => {
  const x = isRow(a) ? a : {}, y = isRow(b) ? b : {};
  return ["a", "lenA", "coreA", "braidA", "b", "lenB", "coreB", "braidB"].filter((key) => (key.length === 1 ? !!x[key] !== !!y[key] : !sameSize(x[key], y[key])));
};

/** Главное в сборке — чем карта ведёт цех: набор и порядок операций, их карты, разделка, кабели и длины реза. Одно такое отличие дороже любого
 *  числа мелких: иначе подгонка выключала метки целиком, потому что десять меток с другой трубкой «отличались сильнее», чем их отсутствие. */
const CORE = 1000;
function distanceOf(built: Row, stored: Row): number {
  const [now, target] = aligned(built, stored);
  let core = 0, rest = 0;
  const mine = new Map(rows(now.ops).map((op) => [text(op.opKey), op])), theirs = new Map(rows(target.ops).map((op) => [text(op.opKey), op]));
  for (const key of new Set([...mine.keys(), ...theirs.keys()])) {
    const a = mine.get(key), b = theirs.get(key);
    if (!a || !b) { core += 3; continue; }
    core += (a.type === b.type ? 0 : 1) + (a.templateId === b.templateId ? 0 : 1) + stripDiff(a.strip, b.strip).length;
    const { strip: _a, ...own } = a, { strip: _b, ...was } = b;
    rest += leafDiff(own, was);
  }
  const order = (list: Map<string, Row>, other: Map<string, Row>) => [...list.keys()].filter((key) => other.has(key));
  if (!same(order(mine, theirs), order(theirs, mine))) core += 1;
  const a = rows(now.wires), b = rows(target.wires);
  core += Math.abs(a.length - b.length) * 3;
  a.slice(0, b.length).forEach((wire, i) => { core += leafDiff(wire, b[i]); });
  core += stripDiff(now.strip, target.strip).length;
  for (const key of new Set([...Object.keys(now), ...Object.keys(target)])) {
    if (key === "ops" || key === "wires" || key === "strip") continue;
    rest += key === "route" ? Math.min(20, leafDiff(now[key], target[key])) : leafDiff(now[key], target[key]);
  }
  return core * CORE + Math.min(CORE - 1, rest);
}

/** Бюджет подгонки: построений конфигурации и миллисекунд; что не успело — в «не восстановлено». */
type Budget = { builds: number; until: number; spent: boolean };
const newBudget = (builds: number, ms: number): Budget => ({ builds, until: Date.now() + ms, spent: false });
const over = (budget?: Budget) => {
  if (!budget) return false;
  if (budget.builds <= 0 || Date.now() > budget.until) budget.spent = true;
  return budget.spent;
};

const score = (D: GenData, S: GenState, target: Row, budget?: Budget) => {
  if (budget) budget.builds -= 1;
  const built = formConfig(D, S);
  return built ? distanceOf(built, target) : Number.MAX_SAFE_INTEGER;
};

/** Насколько форма далека от сохранённой сборки (0 — та же): из двух начальных форм открывается ближняя. */
export const restoreDistance = (D: GenData, S: GenState, config: unknown) => score(D, S, readWires(D, comparableConfig(config)).config);

// ── «Кабели»: строки сборки → строки формы ──────────────────────────────────

const END_OP = /^(prsTerm|insTerm|solderConn|housing|sealTube)([AB])(\d+)$/;
/** Концы, названные в операциях: сторона, номер (у обжима при резке его нет) и разъём с терминалом. */
const namedEnds = (config: Row): Array<{ side: Side; ord: number; ep: Row; op: Row }> => rows(config.ops).flatMap((op) => {
  const m = END_OP.exec(text(op.opKey));
  if (m && isRow(op.ep)) return [{ side: m[2] as Side, ord: Number(m[3]), ep: op.ep, op }];
  if (op.type !== "cutWireCrimp") return [];
  return [...(isRow(op.ep) ? [{ side: (op.side === "B" ? "B" : "A") as Side, ord: 0, ep: op.ep, op }] : []), ...(isRow(op.epB) ? [{ side: "B" as Side, ord: 0, ep: op.epB, op }] : [])];
});
const lettersOf = (config: Row) => config.endLetters === END_LETTERS_AB_;

/** Строки проводов операции → места в `config.wires`: тот же артикул, наименование и длина. Одинаковые провода — по порядку, пока в строке
 *  «Кабели» остаются незанятые жилы (`free`): у двух разъёмов стороны — разные провода, а не один и тот же дважды. `prefer` — какой из
 *  одинаковых ближе (известно, откуда он пришёл). */
function positionsOf(wires: Row[], list: Row[], free?: number[], prefer?: (at: number, row: number) => boolean): number[] {
  const used = new Set<number>();
  return list.map((row, i) => {
    const fits = (at: number) => !used.has(at) && norm(wires[at].art) === norm(row.art) && norm(wires[at].name) === norm(row.name);
    const length = (at: number) => Number(wires[at].length) === Number(row.length), room = (at: number) => !free || free[at] >= unitsOf(row);
    const pick = (test: (at: number) => boolean) => {
      const found = wires.map((_, at) => at).filter((at) => fits(at) && test(at));
      return (prefer ? found.find((at) => prefer(at, i)) : undefined) ?? found[0];
    };
    const at = pick((x) => length(x) && room(x)) ?? pick(length) ?? pick(room) ?? pick(() => true) ?? -1;
    if (at < 0) return -1;
    used.add(at);
    if (free) free[at] = Math.max(0, free[at] - unitsOf(row));
    return at;
  });
}

/** Сборка без строк «Кабели» `drop`: позиции кабелей в свивке, лужении, распиновке и связях пересчитаны, из операций строки ушли. */
function withoutWires(config: Row, drop: Set<number>): Row {
  if (!drop.size) return config;
  const all = rows(config.wires), moved = new Map<number, number>();
  all.forEach((_, i) => { if (!drop.has(i)) moved.set(i, moved.size); });
  const at = (value: unknown) => moved.get(Number(value)) ?? -1;
  const places = (value: unknown) => (Array.isArray(value) ? value.map(at).filter((i) => i >= 0) : value);
  const groups = (value: unknown) => (Array.isArray(value) ? value.map(places).filter((group) => Array.isArray(group) && group.length >= 2) : value);
  const kept = (value: unknown, key: string): unknown => (Array.isArray(value) ? value.flatMap((x) => (isRow(x) && at(x[key]) >= 0 ? [{ ...x, [key]: at(x[key]) }] : [])) : value);
  const next: Row = { ...config, wires: all.filter((_, i) => !drop.has(i)) };
  if (isRow(config.twist)) next.twist = { ...config.twist, pairs: groups(config.twist.pairs), wireIndices: places(config.twist.wireIndices) };
  if (isRow(config.tin)) next.tin = { ...config.tin, wireIndices: places(config.tin.wireIndices) };
  const gone = new Set([...drop].map((i) => artName(all[i])).filter((name) => !rows(next.wires).some((wire) => artName(wire) === name)));
  for (const key of ["connections", "caseLinks"]) {
    if (!Array.isArray(config[key])) continue;
    const list = rows(config[key]).filter((link) => (link.wirePos === undefined ? !gone.has(text(link.wire).split(" · ")[0]) : at(link.wirePos) >= 0))
      .map((link) => (link.wirePos === undefined ? link : { ...link, wirePos: at(link.wirePos) }));
    if (list.length) next[key] = list; else delete next[key];
  }
  if (isRow(config.pinout)) {
    const pinout: Row = { ...config.pinout };
    for (const key of ["branches", "cores", "nets", "tails"]) if (key in pinout) pinout[key] = kept(pinout[key], "pos");
    if (Array.isArray(pinout.splices)) pinout.splices = pinout.splices.map((list) => kept(list, "pos"));
    if (Array.isArray(pinout.shieldsToCase)) pinout.shieldsToCase = places(pinout.shieldsToCase);
    if (Array.isArray(pinout.ends)) pinout.ends = rows(pinout.ends).map((end) => ({ ...end, wires: kept(end.wires, "pos") }));
    next.pinout = pinout;
  }
  next.ops = rows(config.ops).map((op) => {
    const own = rows(op.wires), pos = positionsOf(all, own), stays = (_: unknown, i: number) => pos[i] === undefined || pos[i] < 0 || !drop.has(pos[i]);
    return { ...op, ...(own.length ? { wires: own.filter(stays) } : {}),
      ...(Array.isArray(op.wireSources) ? { wireSources: op.wireSources.filter(stays) } : {}), ...(Array.isArray(op.pins) ? { pins: op.pins.filter(stays) } : {}),
      ...(Array.isArray(op.twistPairs) ? { twistPairs: groups(op.twistPairs) } : {}), ...(Array.isArray(op.wireIdxs) ? { wireIdxs: places(op.wireIdxs) } : {}) };
  });
  return next;
}

type ReadWires = { config: Row; wires: WireEntry[]; notes: string[]; missing: string[]; compMarks: Record<string, string> };
const findComp = (components: Comp[], art: unknown, name?: unknown): Comp | undefined => {
  const key = norm(art), own = norm(name);
  return (key ? components.find((c) => norm(c.art) === key) || components.find((c) => norm(c.name) === key) : undefined) || (own ? components.find((c) => norm(c.name) === own) : undefined);
};

/** Строки «Кабели» по `config.wires`: строка состава — по артикулу, затем по наименованию. Наконечник, записанный кабелем
 *  (отрезан в длину и выписан метрами), кабелем не возвращается: он уже стоит на своём конце, а сборка для сверки — без этой строки. Кабель,
 *  которого в составе больше нет, остаётся строкой с длиной без позиции: её выбирает технолог. */
function readWires(D: GenData, config: Row): ReadWires {
  const all = rows(config.wires), wires: WireEntry[] = [], notes: string[] = [], missing: string[] = [], compMarks: Record<string, string> = {};
  if (config.mode === "rework") return { config, wires, notes, missing, compMarks };
  const ends = namedEnds(config), drop = new Set<number>();
  all.forEach((wire, idx) => {
    const art = artName(wire), hit = findComp(D.components, wire.art, wire.name);
    const at = ends.find(({ ep }) => [ep.connArt, ep.termArt].some((x) => x && [norm(wire.art), norm(hit?.art)].includes(norm(x))));
    // Наконечник — по правилу генератора (строкой «Кабели» он его не предлагает) или обжатый терминалом на конце этой же карты.
    if (isLugConn_(hit || { id: "", type: "", name: text(wire.name), art: text(wire.art), qty: 0 }) || ends.some(({ ep }) => ep.termArt && norm(ep.termArt) === norm(wire.art))) {
      drop.add(idx);
      const where = at ? `конца ${endLetterRu_(at.side, lettersOf(config))}${at.ord || ""}` : "";
      notes.push(`кабель ${idx + 1} «${art}» по карте — наконечник${where ? ` ${where}` : ", на каком он конце, не записано"}; в «Кабелях» формы его нет`);
      return;
    }
    if (!hit) { drop.add(idx); missing.push(art); }
    // «Взять марку из БД»: карта держит марку справочника вместо наименования состава — строка состава та же (по артикулу).
    else if (hit.art && text(wire.name) && norm(wire.name) !== norm(hit.name) && isReferenceMark(D, wire.name)) compMarks[compMarkKey(hit.art)] = text(wire.name);
    if (Number(wire.length) > LENGTH_MAX_MM_) notes.push(`кабель ${idx + 1} «${art}» — ${sizeRu(wire.length)} мм по карте, а больше ${LENGTH_MAX_MM_} мм генератор не принимает`);
    const colors = Array.isArray(wire.coreColors) ? wire.coreColors.map(text) : null;
    wires.push({ idx, compId: hit?.id || "", length: Number(wire.length) || 0, qty: Number(wire.qty) || 1,
      ...(Number(wire.cores) > 1 ? { cores: Number(wire.cores) } : {}), ...(colors ? { coreColors: colors } : {}) });
  });
  return { config: withoutWires(config, drop), wires, notes, missing, compMarks };
}

// ── Концы: разъёмы, их провода и контакты ──────────────────────────────────

/** Конец формы (`ep`), его запись в сборке, места его кабелей в `config.wires` и операции. */
type End = { ep: Endpoint; stored: Row; at: number[]; ops: Row[] };

/** Разъёмы и терминалы — по операциям концов (`prsTermA1`, `insTermB2`, `solderConnA3`): номер в ключе — порядок на стороне. Терминал без
 *  разъёма, обжатый станком при резке, своей операции не имеет — конец берётся из резки. */
function readEnds(D: GenData, config: Row, wires: WireEntry[]): { ends: End[]; notes: string[] } {
  const cfgWires = rows(config.wires), active = wires.filter((w) => w.compId), notes: string[] = [], ab = lettersOf(config);
  const found: Record<Side, Map<number, { ep: Row; ops: Row[] }>> = { A: new Map(), B: new Map() };
  const named = namedEnds(config);
  named.filter((x) => x.ord).forEach(({ side, ord, ep, op }) => {
    const was = found[side].get(ord);
    if (was) was.ops.push(op); else found[side].set(ord, { ep, ops: [op] });
  });
  named.filter((x) => !x.ord).forEach(({ side, ep, op }) => {
    if ([...found[side].values()].some((x) => x.ep.connArt === ep.connArt && x.ep.termArt === ep.termArt)) return;
    found[side].set(Math.max(0, ...found[side].keys()) + 1, { ep, ops: [op] });
  });
  const nameOf = new Map<number, string>(); // место кабеля → разъём, где он начинается (`wireSources` второго конца)
  const ends: End[] = [];
  for (const side of SIDES) {
    const free = cfgWires.map(unitsOf), taken = cfgWires.map(() => 0);
    for (let ord = 1; ord <= Math.max(0, ...found[side].keys()); ord += 1) {
      const hit = found[side].get(ord), name = `${endLetterRu_(side, ab)}${ord}`;
      const blank: Endpoint = { id: `${side.toLowerCase()}${ord}`, side, connId: "", method: "crimp", methodAuto: false, sdrTmpl: null, termId: "", termAuto: false, wireIdxs: active.length ? [NO_WIRES] : [], otp: false,
        double: false, label: "", solderStrip: "", tutLen: "" };
      if (!hit) {
        notes.push(`у конца ${name} в карте нет операций: разъём и провода не записаны`);
        ends.push({ ep: blank, stored: {}, at: [], ops: [] });
        continue;
      }
      const { ep, ops } = hit, comp = (art: unknown, title: unknown) => findComp(D.components, art, title)?.id || "";
      // Разъём или терминал, которого уже нет в составе, — пункт «не восстановлено», не молча пропавший конец.
      if (text(ep.connArt) && !comp(ep.connArt, "")) notes.push(`разъёма «${text(ep.connArt)}» нет в составе`);
      if (text(ep.termArt) && !comp(ep.termArt, "")) notes.push(`терминала «${text(ep.termArt)}» нет в составе`);
      const lead = ops.find((op) => rows(op.wires).length) || ops[0], own = rows(lead.wires), sources = Array.isArray(lead.wireSources) ? lead.wireSources.map(text) : [];
      // Экран на контакте — строкой «Экран <кабель>» после проводов: это не провод «Кабелей».
      const shield = (row: Row) => { const of = /^Экран (.+)$/.exec(artName(row))?.[1]; return of && !cfgWires.some((w) => norm(w.art) === norm(row.art)) ? cfgWires.findIndex((w) => artName(w) === of) : -1; };
      const plain = own.map((_, i) => i).filter((i) => shield(own[i]) < 0);
      const at = positionsOf(cfgWires, plain.map((i) => own[i]), free, (pos, i) => (nameOf.get(pos) ?? "") === (sources[plain[i]] ?? ""));
      at.forEach((pos, i) => { if (pos < 0) notes.push(`провода «${artName(own[plain[i]])}» конца ${name} нет среди кабелей`); });
      const pins: Record<number, string> = {};
      const pinned = ops.find((op) => Array.isArray(op.pins));
      if (pinned && !isRow(config.pinout)) {
        const list = (pinned.pins as unknown[]).map(text), cores = new Map<number, Array<number | null>>();
        own.forEach((row, i) => {
          const pos = shield(row) >= 0 ? shield(row) : at[plain.indexOf(i)], numbers = parsePinList_(list[i]);
          if (list[i]?.trim() && !numbers.length) notes.push(`контакты «${list[i].trim()}» конца ${name} — не номера, в распиновке формы их нет`);
          if (pos === undefined || pos < 0 || !numbers.length) return;
          const line = cores.get(pos) || [], from = shield(row) >= 0 ? unitsOf(cfgWires[pos]) : taken[pos];
          while (line.length < from) line.push(null);
          cores.set(pos, [...line, ...numbers]);
        });
        cores.forEach((line, pos) => { pins[active[pos].idx] = formatCorePins_(line); });
      }
      at.forEach((pos, i) => { if (pos >= 0) { taken[pos] += unitsOf(own[plain[i]]); if (!nameOf.has(pos)) nameOf.set(pos, text(ep.connName) || text(ep.connArt)); } });
      const placed = at.filter((pos) => pos >= 0), solder = ops.some((op) => op.type === "solderConn") || !!ep.sdrTmpl;
      ends.push({ at: placed, stored: ep, ops, ep: { ...blank, connId: comp(ep.connArt, ""), termId: comp(ep.termArt, ""), method: solder ? "solder" : "crimp", sdrTmpl: ep.sdrTmpl ? text(ep.sdrTmpl) : null,
        // Все кабели — пустой список, как его держит форма: новый кабель тогда тоже идёт на этот разъём.
        wireIdxs: placed.length === active.length ? [] : placed.length ? placed.map((pos) => active[pos].idx) : blank.wireIdxs, double: ep.double === true, label: text(ep.label),
        ...(ep.fold === true ? { fold: true } : {}), ...(Number(ep.perTerm) > 2 ? { perTerm: Number(ep.perTerm) } : {}),
        ...(Array.isArray(ep.doublePins) ? { doublePins: ep.doublePins.map(Number) } : {}), ...(Object.keys(pins).length ? { pins } : {}) } });
    }
  }
  return { ends, notes: [...new Set(notes)] };
}

/** Одинаковые провода, что идут от разных концов к разным: какой к какому — сборка без распиновки не хранит. Второй конец называет разъём, где
 *  провод начинается (`wireSources`): у разъёмов с разными именами спорить не о чем. */
function twinNotes(config: Row, ends: End[], S: GenState): string[] {
  if (isRow(config.pinout)) return [];
  const all = rows(config.wires), active = S.wires.filter((w) => w.compId), groups = new Map<string, number[]>();
  all.forEach((wire, at) => { const key = JSON.stringify([norm(wire.art), norm(wire.name), Number(wire.length)]); groups.set(key, [...(groups.get(key) || []), at]); });
  return [...groups.values()].filter((list) => list.length > 1).flatMap((list) => {
    const at = (side: Side) => list.map((pos) => ends.find((end) => end.ep.side === side && end.at.includes(pos)));
    const a = at("A"), b = at("B"), from = [...new Set(a)].map((end) => text(end?.stored.connName) || text(end?.stored.connArt));
    const known = (end: End | undefined, pos: number) => !!end?.ep.pins?.[active[pos].idx];
    if (from.length < 2 || new Set(b).size < 2 || list.every((pos, i) => known(a[i], pos) && known(b[i], pos))) return [];
    if (new Set(from).size === from.length && b.every((end) => end?.ops.some((op) => Array.isArray(op.wireSources)))) return [];
    return [`провода «${artName(all[list[0]])}» ${sizeRu(all[list[0]].length)} мм, ${list.length} шт: какой между какими концами, в карте не записано; в форме — по порядку`];
  });
}

// ── Разделка ────────────────────────────────────────────────────────────────

/** Длина в сборке; «⚠ НЕТ ДАННЫХ» (в базе две строки артикула) — та же пустая: своей у конца не становится. */
const lengthText = (value: unknown): string => (text(value) === NO_DATA_ ? "" : text(value));
/** Длина зачистки жил операции у разъёма: из `strip` (USB — `coreA`/`coreB`), у карт до неё — из названия («Зачистка жил под пайку А1 (3 мм)»). */
function coreStripOf(op: Row | undefined, side: Side): string {
  if (!op) return "";
  const strip = isRow(op.strip) ? op.strip : {};
  return lengthText(strip[`core${side}`]) || lengthText(strip[`len${side}`]) || /(?:\(|жилы )([\d.,]+(?:\s*[-–—]\s*[\d.,]+)?(?: \([^()]*\))?) мм\)/.exec(text(op.label))?.[1] || "";
}
/** Полуавтомат STRIP_WIRE: длину он берёт одним числом (tcGenLogic.stripsByMachine_), остальные зачистки у разъёма делает человек. */
const isStripWire = (op: Row | undefined): boolean => !!op && [op.opNum, op.templateId].some((x) => /^STRIP[_-]WIRE\b/i.test(text(x)));
/** Жилы зачищает операция у разъёма, даже когда их длина не задана («жилы ? мм»): с ОТП этой части в ней нет. */
const stripsCores = (op: Row | undefined, side: Side): boolean => (isRow(op?.strip) && `core${side}` in op.strip) || /жилы /.test(text(op?.label));
const jacketOf = (op: Row | undefined, side: Side): string =>
  (op && ((isRow(op.strip) && text(op.strip[`len${side}`])) || /оболочка ([\d.,]+) мм/.exec(text(op.label))?.[1])) || "";
/** Резка ротором (снимает оболочку кабеля): по карте, карте по правилу или названию; иначе кабель зачищали как провод. */
const isRotorCut = (op: Row) => [op.opNum, op.templateId, op.cardWant].some((x) => /^CUT[_-](?:COAX|CABLE)[+-]/i.test(text(x))) || /на роторе/.test(text(op.label));
/** Концы диапазона числами, как бы его ни записали: «3,0–3,5», «3.0 - 3.5 мм», «3,0 - 3,5 (справочно)»; не диапазон — null. */
const rangeOf = (value: string): [number, number] | null => {
  const ends = numberRange_(value.replace(/\s*\([^()]*\)\s*$/, "").replace(/\s*мм$/i, "")).split("–").map((x) => Number(x.replace(",", ".")));
  return ends.length === 2 ? [ends[0], ends[1]] : null;
};
/** Одна и та же длина зачистки: число — как число, диапазон — по своим концам. */
const sameStrip = (a: string, b: string) => { const x = rangeOf(a), y = rangeOf(b); return x && y ? same(x, y) : sameSize(a, b); };
/** Число из диапазона «5–6» — в нём; пометка базы в скобках («6,35 - 7,62 (справочно)») диапазона не меняет. */
const inRange = (value: string, range: string) => {
  const ends = rangeOf(range), n = Number(value.replace(",", "."));
  return !!ends && n >= ends[0] && n <= ends[1];
};

/** Что форма узнала о концах и что осталось спросить: `notes` — строкой, `choices` — несколько прочтений, их решает сверка со сборкой; `note` ""
 *  — сборка от выбора не меняется, говорить не о чем. */
type Choice = { note: string; options: Array<(S: GenState) => GenState> };
const patchEnd = (id: string, patch: Partial<Endpoint>) => (S: GenState): GenState => ({ ...S, endpoints: S.endpoints.map((e) => (e.id === id ? { ...e, ...patch } : e)) });

/** Разделка концов — из резки (что станок снял с конца) и зачистки жил своего разъёма. У кабеля в оболочке ротор снимает только оболочку: её
 *  размер — «Разделка» конца, а жилы — своей операцией (15 / 10 мм оболочки USB-кабеля становились зачисткой жил вместо 3–4). `target` — сборка для
 *  сверки без того, что уже названо. */
function readStrips(gen: Gen, config: Row, ends: End[], S: GenState): { S: GenState; notes: string[]; choices: Choice[]; target: Row } {
  const ops = rows(config.ops), cfgWires = rows(config.wires), active = S.wires.filter((w) => w.compId), ab = lettersOf(config);
  const notes: string[] = [], choices: Choice[] = [];
  const opOf = (key: string) => ops.find((op) => text(op.opKey) === key);
  const free = cfgWires.map(unitsOf);
  const cuts = ops.filter((op) => /^cutWire/.test(text(op.type))).flatMap((op) => { const own = rows(op.wires), at = positionsOf(cfgWires, own, free); return own.map((_, i) => ({ op, at: at[i] })); });
  const twin = (a: number, b: number) => a === b || same([norm(cfgWires[a].art), norm(cfgWires[a].name), Number(cfgWires[a].length)], [norm(cfgWires[b].art), norm(cfgWires[b].name), Number(cfgWires[b].length)]);
  /** Зачистка стороны резкой: null — станок этот конец не трогал. */
  const cutLen = (op: Row, side: Side) => (isRow(op.strip) && op.strip[side.toLowerCase()] === true ? lengthText(op.strip[`len${side}`]) : null);
  /** Длины, которыми мог быть зачищен конец кабелей `at`: своя строка резки — первой, у одинаковых проводов — и другие. */
  const lensOf = (at: number[], side: Side): Array<string | null> => {
    const lists = at.map((pos) => cuts.filter((c) => c.at >= 0 && twin(c.at, pos)).sort((a, b) => Number(b.at === pos) - Number(a.at === pos)).map((c) => cutLen(c.op, side))).filter((list) => list.length);
    return lists.length ? [...new Set(lists[0])].filter((len) => lists.every((list) => list.some((x) => x === len))) : [];
  };
  const rotor = !ops.some((op) => /^strip(?:Cable|Coax)[AB]\d+$/.test(text(op.opKey)));
  const firstCrimp = (side: Side) => ends.find((end) => end.ep.side === side && end.ep.method === "crimp")?.ep.id;
  const top = isRow(config.strip) ? config.strip : {};
  /** Кабели конца, с которых снимают оболочку: коаксиал под обжим режется как провод. */
  const cablesOf = ({ ep, at }: End) => at.filter((pos) => gen.isJacketedCable_(active[pos]) && !(gen.isCoaxWire_(active[pos]) && ep.method !== "solder"));
  const jackOpOf = (key: string) => opOf(`stripCable${key}`) || opOf(`stripCoax${key}`);
  /** Разделка оболочки кабеля у конца: ротором — в резке этого кабеля, без ротора — операцией у разъёма (одна на его кабели). */
  const jacketAt = (key: string, side: Side, pos: number): string => {
    if (!rotor) return jacketOf(jackOpOf(key), side);
    const cut = cuts.find((c) => c.at === pos)?.op;
    return cut && isRotorCut(cut) ? cutLen(cut, side) || "" : "";
  };
  // У двух кабелей одного разъёма разделка разная — размер у строки «Кабели», а не у разъёма.
  const byCable = new Map<number, string>();
  ends.forEach((end) => {
    const lens = cablesOf(end).map((pos) => [pos, jacketAt(`${end.ep.side}${end.ep.id.slice(1)}`, end.ep.side, pos)] as const);
    if (new Set(lens.map(([, len]) => len)).size > 1) lens.forEach(([pos, len]) => { if (len && len !== JACKET_STRIP_MM_ && !byCable.has(pos)) byCable.set(pos, len); });
  });
  let next: GenState = { ...S, rotor, wires: S.wires.map((w) => (byCable.has(active.indexOf(w)) ? { ...w, jacket: byCable.get(active.indexOf(w)) } : w)) }, target = config;
  ends.forEach((end) => {
    const { ep, stored: was, at } = end, side = ep.side, key = `${side}${ep.id.slice(1)}`, name = `${endLetterRu_(side, ab)}${ep.id.slice(1)}`, solder = ep.method === "solder";
    // Отметка «Без зачистки (ОТП)» записана в сборке у первого разъёма стороны; у остальных (и в сборке без этой записи) её выдаёт резка.
    const first = !solder && isRow(config.strip) && firstCrimp(side) === ep.id, flag = top[side.toLowerCase()] === true;
    const cable = cablesOf(end), plain = at.filter((pos) => !cable.includes(pos));
    const patch: Partial<Endpoint> = {};
    let core = "", coreByMachine = false;
    if (cable.length) {
      const cut = cuts.find((c) => c.at === cable[0])?.op, jackOp = jackOpOf(key), coreOp = opOf(`stripCores${key}`);
      const strip = cut && rotor ? (isRow(cut.strip) ? cut.strip : {}) : isRow(jackOp?.strip) ? jackOp.strip : {};
      const jackets = [...new Set(cable.map((pos) => jacketAt(key, side, pos)))], jacket = jackets.length === 1 ? jackets[0] : "";
      if (solder && gen.isCoaxWire_(active[cable[0]])) {
        Object.assign(patch, { jacket, shieldStrip: text(strip[`braid${side}`]) });
        core = text(strip[`core${side}`]);
      } else {
        if (jacket && cable.some((pos) => jacket !== (byCable.get(pos) || JACKET_STRIP_MM_))) patch.jacket = jacket;
        core = coreStripOf(rotor ? coreOp : jackOp, side);
        coreByMachine = isStripWire(rotor ? coreOp : jackOp);
        // Без ротора паяный конец кабеля резка зачищает той же длиной, что и жилы.
        if (!core && !rotor && solder && cut) core = cutLen(cut, side) || "";
        // Кабель, записанный одним проводом, назван отдельно — со всеми концами сразу.
        if (rotor && cut && cutLen(cut, side) && !isRotorCut(cut) && Number(cfgWires[cable[0]].cores) > 1) {
          notes.push(`у конца ${name} кабель «${artName(cfgWires[cable[0]])}» по карте зачищен как провод — ${sizeRu(cutLen(cut, side))} мм; разделка оболочки и жил не записана`);
        }
      }
      // Жилы под обжим зачищает своя операция или обжим с зачисткой (ОТП). Нет её — у первого разъёма стороны верна отметка сборки, у остальных это
      // и есть ОТП; у RJ (контакт врезной), сложенной жилы (зачищает резка) и разделки у разъёма без размеров (до 17.12) судить можно только по отметке.
      const conn = gen.getCompById(ep.connId), blind = !!ep.fold || !!(conn && isRjConn_(conn)) || (!rotor && !core && !jackets[0]);
      if (!solder && ep.termId) patch.otp = !(rotor ? coreOp : core || stripsCores(jackOp, side)) && (first ? flag : !blind);
    }
    const all = lensOf(plain, side);
    if (solder) {
      const size = (plain.length ? all[0] : "") || core;
      if (size) patch.solderStrip = size;
      if (plain.length) choices.push(...others(all, (x) => (x ? { solderStrip: x } : {}), ep, name));
    } else {
      const atCut = cuts.some(({ op, at: pos }) => op.type === "cutWireCrimp" && at.includes(pos)
        && ((op.side === side && isRow(op.ep) && op.ep.termArt === was.termArt) || (side === "B" && isRow(op.epB) && op.epB.termArt === was.termArt)));
      const pinned = ep.double || !!ep.doublePins?.length || !!ep.fold;
      // Она же выбирает разделку первого разъёма из разделок одинаковых проводов.
      const marked = first && !atCut && !pinned ? all.filter((x) => (x !== null) === flag) : [], lens = marked.length ? marked : all, len = lens[0] ?? null;
      if (plain.length && !cable.length) {
        // До 14.10 резка отмеченный конец не трогала, теперь — зачищает: верны операции карты. Резки этих проводов в карте нет — судить не по
        // чему, остаётся как записано.
        // Сложенную жилу без ОТП резка зачищает своей длиной — другая длина и есть след отметки.
        patch.otp = first ? flag && (atCut || len !== null || !cuts.some((c) => plain.includes(c.at))) : !atCut && len !== null && (!pinned || (!!ep.fold && !sameSize(len, FOLD_STRIP_MM_)));
        if (first && flag && !patch.otp) {
          notes.push(`у конца ${name} в карте отмечено «Без зачистки (OTP)», но резка его не зачищает; в форме отметки нет, операции те же`);
          target = { ...target, strip: { ...(isRow(target.strip) ? target.strip : {}), [side.toLowerCase()]: false, [`len${side}`]: "" } };
        }
      }
      const base = gen.epStripLen_({ ...ep, stripLen: "" });
      // Станок — резка или STRIP_WIRE — берёт из диапазона БД.ТЕР одно число: это тоже длина из базы. Человек зачищает жилы по самому диапазону: число
      // вместо него — уже выбор технолога, и у резки того же конца тоже.
      const fromBase = (size: string, byMachine: boolean) => sameStrip(size, base) || (byMachine && sameSize(size, cutterStrip_(base)));
      const coreTyped = !!core && !fromBase(core, coreByMachine);
      const set = (value: string | null): Partial<Endpoint> => {
        // Своей резки у конца нет — длина из общей разделки сборки: её тоже ставит станок.
        const size = value ?? (patch.otp && first ? lengthText(top[`len${side}`]) : ""), byMachine = value === null || (plain.length ? !coreTyped : coreByMachine);
        // Длина из БД.ТЕР — своей у разъёма не становится; другая — остаётся как в карте, одним числом: диапазон форма не принимает. Сложенную жилу без
        // ОТП резка зачищает своей длиной.
        return !size || (ep.fold && !patch.otp) || fromBase(size, byMachine) ? {} : { stripLen: cutterStrip_(size) };
      };
      Object.assign(patch, set(plain.length ? len : core || null));
      if (plain.length) choices.push(...others(lens, set, ep, name));
      if (patch.stripLen && base !== "—" && !inRange(patch.stripLen, base)) {
        notes.push(`зачистка у конца ${name} — ${sizeRu(patch.stripLen)} мм по карте, в БД.ТЕР у «${text(gen.getCompById(ep.termId)?.art)}» — ${sizeRu(base)} мм; в форме оставлено по карте`);
      }
      const art = text(gen.getCompById(ep.termId)?.art);
      if (patch.stripLen && base === "—" && (gen.terRivals_(art).length || gen.terRowsAt_(ep).length > 1)) {
        notes.push(`зачистка у конца ${name} — ${sizeRu(patch.stripLen)} мм по карте; в БД.ТЕР у «${art}» несколько строк, и длину из них не взять; в форме оставлено по карте`);
      }
    }
    next = patchEnd(ep.id, patch)(next);
  });
  // Концы под сростки зачищает резка: их длина — у провода, который на этой стороне ни к какому разъёму не идёт.
  const loose = SIDES.filter((side) => ends.some((end) => end.ep.side === side)).flatMap((side) => cfgWires.flatMap((_, at) =>
    (ends.some((end) => end.ep.side === side && end.at.includes(at)) ? [] : lensOf([at], side).filter((x): x is string => !!x))));
  if (loose.length && loose[0] !== SPLICE_STRIP_MM_) next = { ...next, spl: { ...next.spl, strip: loose[0] } };
  return { S: next, notes, choices, target };
}
/** Другие длины зачистки того же конца (одинаковые провода резали разными операциями): берётся та, при которой сборка совпадает. */
const others = (lens: Array<string | null>, patch: (len: string | null) => Partial<Endpoint>, ep: Endpoint, name: string): Choice[] => (lens.length < 2 ? []
  : [{ note: `зачистка у конца ${name}: одинаковые провода по карте зачищены по-разному — ${lens.map((x) => (x === null ? "без зачистки" : `${sizeRu(x)} мм`)).join(" и ")}; какие из них его, не записано`,
    options: lens.slice(1).map((len) => patchEnd(ep.id, { solderStrip: "", stripLen: undefined, ...patch(len) })) }]);

/** Обжим при резке: стороны, которые обжал станок. То же, что выбрал бы генератор сам, — без ручного выбора. */
function readCrimpCut(D: GenData, config: Row, S: GenState): GenState {
  const cut = rows(config.ops).filter((op) => op.type === "cutWireCrimp");
  const at = new Set(cut.flatMap((op) => [...(isRow(op.ep) ? [op.side === "B" ? "B" : "A"] : []), ...(isRow(op.epB) ? ["B"] : [])]));
  const want = at.size === 2 ? CRIMP_BOTH_ : [...at][0] || "";
  const auto = { ...S, crimpCut: false, crimpCutManual: false, crimpCutSide: "" }, gen = makeGen(D, auto);
  return (gen.crimpCutEnabled_() ? gen.crimpCutSideSelected_() : "") === want ? auto : { ...S, crimpCut: !!want, crimpCutManual: true, crimpCutSide: want };
}

// ── Трубки: отрезки резки → чьи они ─────────────────────────────────────────

type Piece = { art: string; len: string; count: number };
/** Предел перебора раздачи: числа, которые не сходятся ни так ни этак, не держат экран. */
const SEARCH_STEPS = 20000;
/** Кому нужны отрезки: `art` "" — трубка в операции не названа; `rest` — чашки паяных разъёмов: всё, что осталось, у каждого разъёма своя длина. */
type Need = { art: string; count: number; rest?: boolean };

/** Отрезки одной резки по тем, для кого их резали. Генератор складывает отрезки по порядку (рукава разъёмов, срез оболочки, жгут, сростки,
 *  заделка, чашки) и одинаковые считает вместе, поэтому следующий берёт или уже начатый отрезок своей трубки, или следующий по списку.
 *  Решения — номер отрезка и число на каждого; больше одного — в сборке это не различить. */
function takePieces(needs: Need[], pieces: Piece[], most = 16): Array<Array<Array<{ piece: number; count: number }>>> {
  const left = pieces.map((p) => p.count), found: Array<Array<Array<{ piece: number; count: number }>>> = [];
  const fits = (need: Need, piece: number) => !need.art || norm(need.art) === norm(pieces[piece].art);
  let steps = 0;
  const walk = (i: number, open: number, got: Array<Array<{ piece: number; count: number }>>) => {
    if (found.length >= most || (steps += 1) > SEARCH_STEPS) return;
    if (i === needs.length) { if (open === pieces.length && left.every((n) => n === 0)) found.push(got); return; }
    const need = needs[i];
    if (need.rest) {
      const own = left.flatMap((count, piece) => (count ? [{ piece, count }] : []));
      if (own.every((x) => fits(need, x.piece)) && own.reduce((n, x) => n + x.count, 0) === need.count) {
        own.forEach((x) => { left[x.piece] = 0; });
        walk(i + 1, pieces.length, [...got, own]);
        own.forEach((x) => { left[x.piece] = x.count; });
      }
      return;
    }
    for (let piece = 0; piece <= open && piece < pieces.length; piece += 1) {
      if (!fits(need, piece) || left[piece] < need.count) continue;
      left[piece] -= need.count;
      walk(i + 1, Math.max(open, piece + 1), [...got, [{ piece, count: need.count }]]);
      left[piece] += need.count;
    }
  };
  walk(0, 0, []);
  return found;
}

/** Строки, в которых вместе ровно `need` штук: первый набор по порядку и ещё один, если он есть (`most`). */
function pickSums(counts: number[], need: number, most = 2): number[][] {
  const found: number[][] = [];
  let steps = 0;
  const walk = (i: number, left: number, got: number[]) => {
    if (found.length >= most || left < 0 || (steps += 1) > SEARCH_STEPS) return;
    if (left === 0) { found.push(got); return; }
    if (i === counts.length) return;
    walk(i + 1, left - counts[i], [...got, i]);
    walk(i + 1, left, got);
  };
  walk(0, need, []);
  return found;
}

/** Раздача отрезков чашек по паяным концам: у конца все его чашки — одним отрезком (номер) или без трубок (`null`). */
function shareCups(ends: Array<{ id: string; count: number }>, cups: Array<{ count: number }>, most = 64): Array<Record<string, number | null>> {
  const left = cups.map((c) => c.count), out: Array<Record<string, number | null>> = [];
  const total = cups.reduce((n, c) => n + c.count, 0), all = ends.reduce((n, e) => n + e.count, 0);
  let steps = 0;
  const walk = (i: number, spare: number, got: Record<string, number | null>) => {
    if (out.length >= most || (steps += 1) > SEARCH_STEPS) return;
    if (i === ends.length) { if (left.every((n) => n === 0)) out.push(got); return; }
    const { id, count } = ends[i];
    cups.forEach((_, k) => { if (left[k] >= count) { left[k] -= count; walk(i + 1, spare, { ...got, [id]: k }); left[k] += count; } });
    if (spare >= count) walk(i + 1, spare - count, { ...got, [id]: null });
  };
  if (all >= total) walk(0, all - total, {});
  return out;
}

const materialOf = (op: Row | undefined) => (op ? artName(rows(op.shrinkMaterials)[0] || {}) || text(op.tutArt) || text(op.tutName) : "");
const segsOf = (op: Row): Piece[] => (rows(op.tutParts).length ? rows(op.tutParts).map((p) => ({ art: artName(p), len: text(p.len), count: Number(p.count) || 0 }))
  : rows(op.tutSegs).map((p) => ({ art: text(op.tutArt) || text(op.tutName), len: text(p.len), count: Number(p.count) || 0 })));

/** Трубки формы: рукава поверх разъёмов, срез оболочки, жгут, сростки, заделка концов и чашки паяных разъёмов — длины из отрезков их резки. */
function readTubes(D: GenData, gen: Gen, config: Row, ends: End[], S: GenState): { S: GenState; notes: string[]; choices: Choice[] } {
  const ops = rows(config.ops), ab = lettersOf(config), notes: string[] = [], choices: Choice[] = [];
  const byKey = (re: RegExp) => ops.filter((op) => re.test(text(op.opKey)));
  const compId = (art: string) => findComp(D.components, art)?.id || "";
  // Чашки паяных концов: по одной трубке на жилу (и на экран на контакте); по правилам 17.12 — одна на чашку, сколько бы проводов в ней ни было.
  const solder = S.endpoints.filter((ep) => ep.method === "solder").map((ep) => {
    const mine = gen.activeWires_().filter((w) => gen.routedWireIdxs_(ep).includes(w.idx)), pins = mine.flatMap((w) => parsePinList_(ep.pins?.[w.idx]));
    return { id: ep.id, count: mine.reduce((sum, w) => sum + gen.endUnits_(ep, w) + gen.shieldPinsAt_(ep, w).length, 0) - (gen.newRules_() ? pins.length - new Set(pins).size : 0) };
  }).filter((x) => x.count > 0);
  let next = S;
  // «Надеть трубки: ТУТ 6/3мм на место разделки А — 2 шт; ТТК 12/4 поверх разъёма А1, А2 — 2 шт»: чья трубка — в названии (усадка до 11.12
  // своей не называла). Артикул без вида трубки генератор пишет с видом впереди: «ТУТ Термоусадочная трубка».
  const worn = byKey(/^insSleevesB?$/).flatMap((op) => text(op.label).replace(/^[^:]*:\s*/, "").split("; "));
  const wornOn = (place: "на место разделки" | "поверх разъёма", ...names: string[]) => {
    const hit = worn.map((part) => new RegExp(`^(.+) ${place} (.+?)(?: — \\d+ шт)?$`).exec(part))
      .find((m) => m?.[2].split(", ").some((at) => names.some((name) => name && (at === name || at.startsWith(`${name} (`)))))?.[1] || "";
    return compId(hit) ? hit : hit.replace(/^(?:ТУТ|ТТК) /, "");
  };

  // Кто берёт трубки, в порядке генератора.
  const sleeves = ends.flatMap(({ ep }) => {
    const own = ["heatShr", "onTubes"].flatMap((kind) => ops.filter((op) => text(op.opKey) === `${kind}${ep.side}${ep.id.slice(1)}`));
    return own.length ? [{ ep, art: own.map(materialOf).find(Boolean) || wornOn("поверх разъёма", `${endLetterRu_(ep.side, ab)}${ep.id.slice(1)}`, ep.label) }] : [];
  });
  const jackets = SIDES.flatMap((side) => byKey(new RegExp(`^heatJs${side}\\d*$`)).map((op) => ({ side, art: materialOf(op) || wornOn("на место разделки", endLetterRu_(side, ab)), count: Number(op.tutCount) || 1 })));
  const trunk = byKey(/^cutHs\d+$/).length ? byKey(/^cutHs\d+$/).map((op) => ({ art: text(op.tutArt) || text(op.tutName), count: Number(op.tutCount) || 0, len: text(rows(op.tutSegs)[0]?.len) }))
    : worn.flatMap((part) => { const m = /^(.+) на (?:жгут|кабель под хвостовики RJ) — (\d+) шт$/.exec(part); return m ? [{ art: m[1], count: Number(m[2]), len: "" }] : []; });
  const splices = byKey(/^insSpl\d*$/), cap = ops.find((op) => op.opKey === "endCap"), cups = ops.find((op) => op.opKey === "insTut");
  const cupCount = cups ? Number(cups.tutCount) || 0 : 0;

  // Чьи отрезки: у «Сложной сборки» все трубки режет одна операция, у «Межплатной» — каждые своя.
  const one = byKey(/^cutTubes$/).flatMap(segsOf);
  const kinds: Array<{ needs: Need[]; pieces: Piece[]; set: (own: Piece[]) => void }> = [];
  const none: Piece = { art: "", len: "", count: 0 };
  let sleevePieces: Piece[] = [], jacketPieces: Piece[] = [], trunkLens = trunk.map((x) => x.len), splLen = "", capLen = "", cupPieces: Piece[] = [];
  const needs = {
    sleeve: sleeves.map((x): Need => ({ art: x.art, count: 1 })), jacket: jackets.map((x): Need => ({ art: x.art, count: x.count })),
    trunk: trunk.map((x): Need => ({ art: x.art, count: x.count })), splice: splices.map((op): Need => ({ art: materialOf(op), count: Number(op.tutCount) || 0 })),
    cap: cap ? [{ art: materialOf(cap), count: Number(cap.tutCount) || 0 }] : [], cups: cupCount ? [{ art: "", count: cupCount, rest: true }] : [],
  };
  const setters = {
    sleeve: (own: Piece[]) => { sleevePieces = own; }, jacket: (own: Piece[]) => { jacketPieces = own; }, trunk: (own: Piece[]) => { trunkLens = own.map((x) => x.len); },
    splice: (own: Piece[]) => { splLen = own[0]?.len || ""; }, cap: (own: Piece[]) => { capLen = own[0]?.len || ""; }, cups: () => undefined,
  };
  if (one.length) {
    const order = ["sleeve", "jacket", "trunk", "splice", "cap", "cups"] as const;
    const set = (own: Piece[]) => { let at = 0; order.forEach((kind) => { if (needs[kind].length) setters[kind](own.slice(at, at + needs[kind].length)); at += needs[kind].length; }); };
    kinds.push({ needs: order.flatMap((kind) => needs[kind]), pieces: one, set });
  } else {
    kinds.push({ needs: needs.sleeve, pieces: byKey(/^cutShr\d+$/).flatMap(segsOf), set: setters.sleeve }, { needs: needs.jacket, pieces: byKey(/^cutJs\d+$/).flatMap(segsOf), set: setters.jacket },
      { needs: needs.cap, pieces: byKey(/^cutCap$/).flatMap(segsOf), set: setters.cap }, { needs: needs.cups, pieces: byKey(/^cutTut$/).flatMap(segsOf), set: setters.cups });
  }
  kinds.filter((x) => x.needs.length && x.pieces.length).forEach(({ needs: list, pieces, set }) => {
    // Чашкам — то, что делится по паяным концам: у конца все они одним отрезком.
    const plans = takePieces(list, pieces), fair = plans.filter((plan) => !list[list.length - 1].rest || shareCups(solder, plan[list.length - 1]).length > 0), found = fair.length ? fair : plans;
    if (!found.length) return;
    set(found[0].map((own) => pieces[own[0]?.piece] || none));
    if (list[list.length - 1].rest) cupPieces = found[0][list.length - 1].map((x) => ({ ...pieces[x.piece], count: x.count }));
    if (found.length > 1) notes.push(`отрезки трубок ${[...new Set(pieces.map((p) => `${p.art} ${p.count}×${p.len ? sizeRu(p.len) : "?"} мм`))].join(", ")}: какой куда, в карте не записано; в форме — по порядку`);
  });

  // Рукав поверх разъёма.
  sleeves.forEach(({ ep, art }, i) => {
    const own = sleevePieces[i] || none;
    next = patchEnd(ep.id, { shrinkOn: true, shrinkMat: compId(art || own.art), ...(own.len ? { shrinkLen: own.len } : {}) })(next);
  });
  // Срез оболочки: у кабелей стороны, которых вместе столько же, сколько трубок; таких наборов несколько — первый, и это названо. Трубка у кабеля
  // одна на оба конца: первыми — те, у кого на другой стороне такая же.
  jackets.forEach(({ side, art, count }, i) => {
    const tube = compId(art || jacketPieces[i]?.art || ""), mm = jacketPieces[i]?.len || "";
    const mat = tube === gen.defaultJacketShrinkComp_()?.id ? "" : tube, len = mm !== JACKET_SHRINK_LEN_MM_ ? mm : "";
    const every = gen.cableEnds_(side).map((x) => x.w), pieces = (w: WireEntry) => Number(w.qty) || 1, all = every.reduce((n, w) => n + pieces(w), 0);
    const worn = (w: WireEntry) => next.wires.find((x) => x.idx === w.idx)?.jacketShrink, twin = (w: WireEntry) => { const own = worn(w); return !!own && !own[side] && own.mat === mat && own.len === len; };
    const mine = [...every.filter(twin), ...every.filter((w) => !worn(w))], sets = pickSums(mine.map(pieces), count), own = (sets[0] || []).map((at) => mine[at]);
    if (sets.length !== 1) notes.push(`трубка на срезе оболочки ${endLetterRu_(side, ab)} — на ${count} из ${all} кабелей; на каких, в карте не записано`);
    next = { ...next, wires: next.wires.map((w) => (own.some((x) => x.idx === w.idx) ? { ...w, jacketShrink: { A: false, B: false, ...w.jacketShrink, mat, len, [side]: true } } : w)) };
  });
  // Термоусадка на жгут: трубка из состава, а если её там нет — из БД.МАТ, как «Добавить трубку».
  const hsRows = trunk.map((x, i): HsRow => ({ compId: compId(x.art) || ((D.markMats || []).some((m) => m.name === x.art) ? REF_TUBE_ + x.art : ""), len: trunkLens[i], cnt: String(x.count), auto: false }));
  const hs = hsRows.length > 0 || ops.some((op) => op.opKey === "heatHs");
  next = { ...next, hs: hsRows.length ? { enabled: true, manual: true, rows: hsRows } : { ...next.hs, enabled: hs } };
  // Сростки и заделка концов.
  if (splices.length) next = { ...next, spl: { ...next.spl, tutMat: compId(materialOf(splices[0])) || next.spl.tutMat, tut: splLen } };
  else next = { ...next, spl: { ...next.spl, tut: "" } };
  next = { ...next, cap: cap ? { enabled: true, tut: compId(materialOf(cap)) || next.cap.tut, len: capLen } : { ...next.cap, enabled: false } };

  // ТУТ на чашки: у каждого паяного конца — своя трубка и длина или без трубок. По правилам 17.12 они записаны у самой пайки.
  const told = new Map(ends.flatMap(({ ep, ops: own }) => own.flatMap((op) => (isRow(op.cupTube) ? [[ep.id, op.cupTube] as const] : []))));
  const now = makeGen(D, next);
  // Трубка из состава выбирается у разъёма только по правилам 17.12 и только когда генератор взял бы другую.
  const cupPatch = (plan: Record<string, { art: string; len: string } | null>) => (state: GenState): GenState => ({ ...state, endpoints: state.endpoints.map((e) => {
    if (!(e.id in plan)) return e;
    const own = plan[e.id];
    if (!own) return { ...e, tutOff: true, tutLen: "" };
    const id = compId(own.art), on = { ...e, tutOff: false, tutLen: own.len };
    return id && now.newRules_() && now.solderTutPick_(on).comp?.id !== id ? { ...on, tutMat: id } : on;
  }) });
  if (told.size) {
    next = cupPatch(Object.fromEntries(solder.map((x) => { const cup = told.get(x.id); return [x.id, cup ? { art: text(cup.art), len: text(cup.len) } : null]; })))(next);
  } else if (!cupCount) {
    // Трубок на чашках в карте нет; без ТУТ в составе их и форма не поставит.
    if (now.bomTut_()) next = cupPatch(Object.fromEntries(solder.map((x) => [x.id, null])))(next);
  } else if (solder.length) {
    const cut = cupPieces.length ? cupPieces : [{ ...none, count: cupCount }];
    const plans = shareCups(solder, cut).map((plan) => Object.fromEntries(Object.entries(plan).map(([id, at]) => [id, at === null ? null : cut[at]])));
    if (plans.length) {
      next = cupPatch(plans[0])(next);
      const names = solder.map((x) => `${endLetterRu_(x.id[0] === "b" ? "B" : "A", ab)}${x.id.slice(1)}`).join(", ");
      if (plans.length > 1) {
        choices.push({ options: plans.slice(1).map(cupPatch), note: `ТУТ на чашки концов ${names} — ${cupPieces.map((c) => `${c.count}×${c.len ? sizeRu(c.len) : "?"} мм`).join(", ")}; у какого конца какая, в карте не записано` });
      }
    }
  }
  return { S: next, notes, choices };
}

// ── Сростки, рукава и всё остальное ─────────────────────────────────────────

/** Пары и группы свивки: `config.twist.pairs` — позиции кабелей. */
const twistRows = (pairs: unknown): TwistRow[] => (Array.isArray(pairs) ? pairs : []).filter(Array.isArray)
  .filter((group: unknown[]) => group.length >= 2)
  .map((group: unknown[]) => ({ a: String(group[0]), b: String(group[1]), ...(group.length > 2 ? { more: group.slice(2).map(String) } : {}) }));

const positions = (list: unknown, count: number): number[] | null => {
  const idx = (Array.isArray(list) ? list : []).map(Number).filter((n) => Number.isInteger(n) && n >= 0);
  return idx.length === count && idx.every((n, i) => n === i) ? null : idx;
};

/** «фиксация 8 точек с шагом 50 мм» / «спиралью по участкам 40 + 40 + 140 мм» → поля слоя (wrapFixText наоборот). */
function parseWrapFix(fix: string): Partial<GenState["wrap"]["slots"][number]> {
  if (/^фиксация/.test(fix)) {
    const points = /фиксация (\d+)/.exec(fix)?.[1] || "", step = /с шагом ([\d.,]+) мм/.exec(fix)?.[1] || "";
    return { fix: "spots", points, step };
  }
  if (/^спиралью/.test(fix)) return { fix: "spiral", segs: (/по участкам (.+) мм/.exec(fix)?.[1] || "").split(" + ").join(", ") };
  return {};
}

/** Лента и рукава: слои ствола — по операциям insWrap / insWrap2… (у них своё место), рукава ветвей — по braidA1, braidA12…: отрезок ветви —
 *  своей длиной у разъёма, а когда он — ровно доля «Длины на изделие», длиной слоя; разъём той же стороны без рукава — «0». */
function readWraps(D: GenData, config: Row, ends: End[], S: GenState): { S: GenState; notes: string[] } {
  const ops = rows(config.ops).filter((op) => op.type === "insWrap"), notes: string[] = [];
  const slots = S.wrap.slots.map((slot) => ({ ...slot, mat: "" }));
  const comp = (op: Row) => findComp(D.components, op.wrapArt, op.wrapName);
  for (const op of ops) {
    const trunk = /^insWrap(\d?)$/.exec(text(op.opKey)), at = trunk ? WRAP_SLOTS_.indexOf(trunk[1]) : -1, mat = comp(op);
    if (at < 0 || at >= slots.length || !mat) continue;
    slots[at] = { mat: mat.id, kind: op.wrapKind && op.wrapKind !== "tape" ? "braid" : "tape", len: text(op.wrapLen), ...parseWrapFix(text(op.wrapFix)) };
  }
  // «braidA12» — второй слой ветви А1 (у неё есть и первый) или первый слой А12.
  const branch = ops.flatMap((op) => {
    const m = /^braid([AB])(\d+)$/.exec(text(op.opKey));
    if (!m) return [];
    const ord = m[2].slice(0, -1), second = ord !== "" && ops.some((x) => text(x.opKey) === `braid${m[1]}${ord}`) && ends.some(({ ep }) => ep.side === m[1] && ep.id.slice(1) === ord);
    return [{ op, side: m[1] as Side, ord: second ? ord : m[2], layer: second ? Number(m[2].slice(-1)) : 1 }];
  });
  let next = S;
  if (branch.length) {
    const layers = [...new Set(branch.map((x) => x.layer))].sort((a, b) => a - b), own = new Map<string, string>();
    const on = [...new Set(branch.map((x) => `${x.side}${x.ord}`))];
    layers.forEach((layer) => {
      const list = branch.filter((x) => x.layer === layer), mat = comp(list[0].op), at = slots.findIndex((slot) => !slot.mat);
      if (!mat || at < 0) return;
      const lens = list.map((x) => text(x.op.wrapLen)), total = Number(lens[0].replace(",", ".")) * list.length;
      const shared = lens.every((len) => len === lens[0]) && Number.isFinite(total) && total > 0;
      slots[at] = { mat: mat.id, kind: "braid", len: shared ? String(Math.round(total * 100) / 100) : "" };
      // Ветви одного слоя разной длины — длиной у разъёма; она одна на все слои ветви.
      if (!shared) list.forEach((x) => {
        const key = `${x.side}${x.ord}`, len = text(x.op.wrapLen);
        if (!own.has(key)) own.set(key, len);
        else if (own.get(key) !== len) notes.push(`у рукава ветви ${endLetterRu_(x.side, lettersOf(config))}${x.ord} по карте слои разной длины — ${sizeRu(own.get(key))} и ${sizeRu(len)} мм; в форме длина одна`);
      });
    });
    ends.forEach(({ ep, at }) => {
      const key = `${ep.side}${ep.id.slice(1)}`;
      if (own.has(key)) next = patchEnd(ep.id, { braidLen: own.get(key)! })(next);
      else if (ep.connId && at.length && branch[0].side === ep.side && !on.includes(key)) next = patchEnd(ep.id, { braidLen: "0" })(next);
    });
  }
  return { S: { ...next, wrap: { enabled: slots.some((slot) => slot.mat), slots } }, notes };
}

/** Концы проводов без разъёма на стороне, где разъёмы есть: они в сростках или свободны. */
function looseEnds(gen: Gen, ends: End[], S: GenState): WireEnd[] {
  const active = S.wires.filter((w) => w.compId);
  return SIDES.filter((side) => ends.some((end) => end.ep.side === side)).flatMap((side) => active.flatMap((w, at) => {
    const taken = ends.filter((end) => end.ep.side === side && end.at.includes(at)).reduce((n, end) => n + gen.endUnits_(S.endpoints.find((e) => e.id === end.ep.id)!, w), 0);
    return Array.from({ length: Math.max(0, gen.unitCount_(w) - taken) }, (_, k): WireEnd => ({ idx: w.idx, unit: taken + k, side }));
  }));
}

/** Имена сростков в названии их операции: «Сростки X10, X9 опрессовкой гильзой — 2 шт по 3, 4 провода». */
const spliceNames = (op: Row | undefined) => (/^Сростки (.+?)(?: опрессовкой гильзой| ленточным обжимом| ультразвуковой сваркой)? — \d+ шт/.exec(text(op?.label))?.[1] || "");

/** Сростки: число — у операции, размеры и имена — в её названии (простая сборка названий не хранит). Концы в них — только в распиновке; сросток
 *  один и в нём все свободные концы — он известен и без неё. `unnamed` — имена, которым в форме негде стоять: схемы их сростков нет. */
function readSplices(D: GenData, gen: Gen, config: Row, ends: End[], S: GenState): { S: GenState; notes: string[]; unnamed: string[] } {
  const ops = rows(config.ops).filter((op) => op.type === "splice"), notes: string[] = [], unnamed: string[] = [];
  if (!ops.length) return { S: { ...S, spl: { ...S.spl, enabled: false } }, notes, unnamed };
  const count = ops.reduce((n, op) => n + (Number(op.units) || 1), 0);
  const sizeOf = (op: Row) => (/ по ([\d, ]+) провод/.exec(text(op.label))?.[1] || "").split(",").map((x) => parseInt(x, 10)).filter((n) => n > 1);
  const sized = ops.every((op) => sizeOf(op).length > 0);
  const sizes = ops.flatMap((op) => { const list = sizeOf(op), n = Number(op.units) || 1; return list.length === n ? list : Array.from({ length: n }, () => list[0] || 2); });
  const named = ops.map(spliceNames).filter(Boolean), names = named.join(", ");
  const used = ops.flatMap((op) => rows(op.sleeves)), method = splMethodFromConfig(config) ?? S.spl.method;
  const sleeves = [...new Set(used.map((x) => findComp(D.components, x.art, x.name)?.id).filter((id): id is string => !!id))];
  const drawn = (S.splices || []).filter((sp) => sp.ends.length >= 2);
  let next: GenState = { ...S, spl: { ...S.spl, enabled: true, method, count: String(count), wires: sizes.every((n) => n === sizes[0]) ? String(sizes[0]) : sizes.join(", "),
    fold: rows(config.ops).filter((op) => op.type === "foldCore").reduce((n, op) => n + (Number(op.tutCount) || 0), 0)
      - ends.filter((end) => end.ep.fold).reduce((n, end) => n + end.at.reduce((sum, at) => sum + unitsOf(rows(config.wires)[at]), 0), 0) >= sizes.reduce((n, x) => n + x, 0),
    ...(method === "band" ? { band: sleeves[0] || "" } : {}), sleeves: sleeves.length ? { [SPLICE_REST_]: sleeves[0] } : undefined } };
  if (!drawn.length) {
    const loose = looseEnds(gen, ends, S);
    if (count === 1 && loose.length > 1 && (!sized || loose.length === sizes[0])) {
      next = { ...next, splices: [{ id: "s1", ends: loose, ...(names && names !== "С1" ? { name: names } : {}) }], spl: { ...next.spl, sleeves: sleeves.length ? { s1: sleeves[0] } : undefined } };
      if (!sized) notes.push(`сколько проводов в сростке, в карте не записано; в форме сведены все свободные концы — ${loose.length}`);
    } else {
      unnamed.push(...named);
      notes.push(`какие провода сходятся в ${count > 1 ? "сростках" : "сростке"}${names ? ` ${names}` : ""}, в карте не записано; ${sized ? "число и размеры есть" : "есть только число"}, схемы нет`);
    }
  } else if (sleeves.length) next = { ...next, spl: { ...next.spl, sleeves: Object.fromEntries([...drawn.map((sp) => sp.id), SPLICE_REST_].map((id) => [id, sleeves[0]])) } };
  if (sleeves.length > 1) notes.push(`гильзы сростков ${used.map((x) => `${artName(x)} ×${text(x.count)}`).join(", ")}: какая на каком, в карте не записано`);
  return { S: next, notes, unnamed };
}

/** Хвосты: зачистка и лужение или наконечники (их концы — в распиновке; нет её — все концы без разъёма). */
function readTails(D: GenData, gen: Gen, config: Row, ends: End[], S: GenState): { S: GenState; notes: string[] } {
  const ops = rows(config.ops), strip = ops.find((op) => op.opKey === "stripTail"), tin = ops.some((op) => op.opKey === "tinTail") || !!strip || ops.some((op) => op.type === "cutWireStrip" && op.tin === true);
  const lugs = ops.filter((op) => /^prsLug/.test(text(op.opKey))), notes: string[] = [];
  let next: GenState = { ...S, tailTin: { strip: S.tailTin?.strip ?? "", enabled: tin } };
  if (!tin && !lugs.length) return { S: next, notes };
  const sizeOf = (op: Row | undefined) => (isRow(op?.strip) ? text(op.strip.lenA) || text(op.strip.lenB) : "");
  if (sizeOf(strip)) next = { ...next, tailTin: { strip: sizeOf(strip), enabled: tin } };
  if (lugs.length) {
    const active = next.wires.filter((w) => w.compId), arts: Record<string, string> = {};
    lugs.forEach((op) => positionsOf(rows(config.wires), rows(op.wires)).forEach((at) => { if (at >= 0 && isRow(op.ep)) arts[String(active[at].idx)] = text(op.ep.termArt); }));
    // Тип говорит справочник по артикулам опрессовки; нет их там — название зачистки (у разделённой по длинам в нём артикулы, а не тип).
    const types = new Set(Object.values(arts).map((art) => lugTypeByArt(D.lugRecords || [], art))), named = /наконечники ([^,(]+?) \(/.exec(text(ops.find((op) => /^stripLug/.test(text(op.opKey)))?.label))?.[1] || "";
    next = { ...next, tailLug: { enabled: true, type: (types.size === 1 && [...types][0]) || named, arts } };
  }
  if (!next.tails?.length) {
    const loose = looseEnds(gen, ends, next).filter((end) => !(next.splices || []).some((sp) => sp.ends.some((x) => same(x, end))));
    if (loose.length && !(next.spl.enabled && !next.splices?.length)) next = { ...next, tails: loose };
    else notes.push("какие свободные концы под лужение или наконечник, в карте не записано");
  }
  // «Зачистка, если нет в БД»: наконечнику без длины в справочнике — число с формы. В карте оно стоит среди длин зачистки под наконечники (у карт до 23.12 — все
  // длины одной операции через « / »).
  const plan = lugs.length ? makeGen(D, next).tailLugPlan_().filter((row) => row.lug) : [], ofBase = plan.filter((row) => row.stripFromDb);
  if (plan.length > ofBase.length) {
    const all = [...new Set(ops.filter((op) => /^stripLug/.test(text(op.opKey)) && isRow(op.strip)).flatMap((op) => [(op.strip as Row).lenA, (op.strip as Row).lenB])
      .flatMap((x) => text(x).split(" / ")).filter(Boolean))];
    const own = all.filter((x) => !ofBase.some((row) => sameStrip(x, row.stripBase) || sameSize(x, row.strip))), typed = own.length ? own : all;
    if (typed.length === 1) next = { ...next, tailTin: { strip: typed[0], enabled: tin } };
  }
  return { S: next, notes };
}

/** Кабели, которым жилы дал справочник: в сборке для сверки они с теми же жилами. */
function withCores(config: Row, cores: Map<number, number>): Row {
  const all = rows(config.wires), key = (wire: Row) => JSON.stringify([norm(wire.art), norm(wire.name), Number(wire.length)]);
  const known = new Map([...cores].map(([at, n]) => [key(all[at]), n]));
  const own = (wire: Row) => (known.has(key(wire)) && !(Number(wire.cores) > 1) ? { ...wire, cores: known.get(key(wire)) } : wire);
  return { ...config, wires: all.map(own), ops: rows(config.ops).map((op) => (Array.isArray(op.wires) ? { ...op, wires: rows(op.wires).map(own) } : op)) };
}

type Seed = { S: GenState; notes: string[]; choices: Choice[]; target: Row };

/** Начальная форма «Межплатной» / «Сложной сборки» по сборке. `target` — сборка, с которой форма сверяется: без того, что уже названо строкой
 *  (одно отличие — одна строка, а не по строке у каждой операции). */
function seedFromConfig(D: GenData, read: ReadWires, tab: "inter" | "complex"): Seed {
  const { config, wires, compMarks } = read;
  const ops = rows(config.ops), has = (pred: (op: Row) => boolean) => ops.some(pred);
  const seed = rulesFromConfig(switchGenTab(initState(D), tab), config);
  const active = wires.filter((w) => w.compId).length;
  const twist = isRow(config.twist) ? config.twist : {}, tin = isRow(config.tin) ? config.tin : {};
  const { ends, notes: endNotes } = readEnds(D, config, wires);
  const saved = isRow(config.wireMarks) ? wireMarksFromDefaults(config.wireMarks as unknown as WireMarkDefaults) : undefined;
  const selectedTemplates: Record<string, string> = {}, times: GenState["times"] = {};
  for (const op of ops) {
    const key = text(op.opKey), tmpl = text(op.templateId);
    if (!key || !tmpl) continue;
    selectedTemplates[key] = tmpl;
    times[key] = { tmpl, tPrep: text(op.tPrep), tOp: text(op.tOp), tMachine: text(op.tMachine) };
  }
  let S: GenState = {
    ...seed, tab, ...(Object.keys(compMarks).length ? { compMarks } : {}), wires: wires.length ? wires : [{ idx: 0, compId: "", length: 0, qty: 1 }],
    nextWireIdx: Math.max(0, ...wires.map((w) => w.idx)) + 1, endpoints: ends.map((end) => end.ep), nextEndpointId: ends.length + 1,
    branches: [], splices: [], tails: [], advancedLength: true, drawingLength: 0, sharedLengthText: "", lenFromCalc: false,
    twist: { ...seed.twist, enabled: twist.enabled === true, mode: twist.mode === "all" ? "all" : "pairs", pairs: twistRows(twist.pairs),
      wires: positions(twist.wireIndices, active), pitch: text(twist.pitch), dia: text(twist.wireDia), diaManual: !!text(twist.wireDia) },
    tin: { enabled: tin.enabled === true, wires: positions(tin.wireIndices, active), stripLen: text(tin.stripLen) },
    selectedTemplates, manualTemplates: [], times, ...(saved ? { wireMarks: saved } : {}),
  };
  const colors = (state: GenState): GenState => ({ ...state, wires: state.wires.map((w) => {
    const own = wires.find((x) => x.idx === w.idx)?.coreColors;
    return own ? { ...w, coreColors: own } : w;
  }) });
  S = withOtkFromConfig({ ...restorePinout(D, seedMarks(S, markSource(config)), config), opOrder: opOrderFromConfig(config) }, config);
  // Маркировка в карте есть или её нет — по операциям: бирка состава в карту без маркировки не добавляется, метки карты не пропадают.
  S = colors({ ...S, mark: S.markRows.length > 0 || has((op) => op.type === "insMark" || (op.markTube === true && op.wireMarks !== true)) });

  const gen = makeGen(D, S);
  const strips = readStrips(gen, config, ends, S);
  S = readCrimpCut(D, config, strips.S);
  // Сторона В без разъёмов: зачистку под лужение и свободных концов тоже делает резка.
  const freeB = ends.some((end) => end.ep.side === "B") || S.tin.enabled ? undefined
    : ops.find((op) => /^cutWire/.test(text(op.type)) && isRow(op.strip) && op.strip.b === true);
  S = { ...S, freeStrip: { enabled: !!freeB, len: freeB && isRow(freeB.strip) ? text(freeB.strip.lenB) : "" } };
  // Сборка корпуса паяного разъёма: своя галочка — только когда генератор решил бы иначе. Операция без карты в сборку не попадает, но след галочки
  // остаётся: детали, надетые до пайки, разъёмный кожух у самой пайки. Простая сборка названий не хранит: «Надеть трубки» без единой трубки — это
  // детали корпуса, а чьи — решает генератор.
  const sleeves = ops.filter((op) => /^insSleevesB?$/.test(text(op.opKey))), unnamed = sleeves.some((op) => !text(op.label) && !(Number(op.tutCount) > 0));
  const unseen: Choice[] = []; // чего в сборке не видно и что она может только выдать своим порядком операций
  ends.forEach(({ ep, ops: own }) => {
    if (ep.method !== "solder" || !ep.connId) return;
    const end = `${ep.side}${ep.id.slice(1)}`, worn = `детали корпуса ${endLetterRu_(ep.side, lettersOf(config))}${ep.id.slice(1)}`, auto = makeGen(D, S).housingDefault_(ep);
    const on = has((op) => [`housing${end}`, `onHousing${end}`].includes(text(op.opKey))) || own.some((op) => op.hoodSplit === true)
      || sleeves.some((op) => text(op.label).split("; ").some((part) => part.includes(worn))) || (unnamed && auto);
    if (auto !== on) S = patchEnd(ep.id, { housingOn: on })(S);
    // Среди трубок простой сборки детали корпуса не видны: выдать их может порядок операций.
    if (auto && !on && sleeves.some((op) => !text(op.label))) unseen.push({ note: "", options: [patchEnd(ep.id, { housingOn: undefined })] });
  });
  // Сторона ветвей, когда она не та, что выбрал бы генератор: рукав надевают только на ветвь; трубку, метку и детали — и на разъём, собранный
  // своим ПФ, — тут решает сверка.
  const sidesOf = (kinds: RegExp) => [...new Set(ops.flatMap((op) => { const side = kinds.exec(text(op.opKey))?.[1] as Side | undefined; return side ? [side] : []; }))];
  const braided = sidesOf(/^braid([AB])\d+$/), dressed = sidesOf(/^(?:onTubes|onMark|onHousing)([AB])\d+$/), side = (braided.length ? braided : dressed)[0];
  if (tab === "complex" && side && makeGen(D, S).newRules_() && makeGen(D, S).autoBranchSide_() !== side) {
    if (braided.length) S = { ...S, branchSide: side };
    else if (dressed.length === 1) unseen.push({ note: "", options: [(state) => ({ ...state, branchSide: side })] });
  }
  const splices = readSplices(D, gen, config, ends, S);
  const tails = readTails(D, gen, config, ends, splices.S);
  const seal = ops.find((op) => op.type === "seal");
  S = { ...tails.S, seal: seal ? { enabled: true, mat: findComp(D.components, seal.sealArt, seal.sealName)?.id || "", places: text(seal.sealPlaces) } : { ...tails.S.seal, enabled: false } };
  const wraps = readWraps(D, config, ends, S);
  const tubes = readTubes(D, makeGen(D, wraps.S), config, ends, wraps.S);
  S = tubes.S;
  // Кабель, который карта вела одним проводом, а по справочнику в нём жилы: форма берёт жилы, разделку задаёт технолог.
  const after = makeGen(D, S), cores = new Map<number, number>();
  if (S.endpoints.some((ep) => { const conn = after.getCompById(ep.connId); return !(conn && isRjConn_(conn)); })) {
    after.activeWires_().forEach((w, i) => { if (after.wireCores_(w) > 1 && !w.cores) cores.set(i, after.wireCores_(w)); });
  }
  const cables = [...cores].map(([i, n]) => `кабель ${after.activeWires_()[i].idx + 1} «${artName(rows(config.wires)[i])}» по карте — один провод, по справочнику в нём ${n} ${n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 12 || n % 100 > 14) ? "жилы" : "жил"}; проверьте разделку оболочки и жил`);
  let target = cores.size ? withCores(strips.target, cores) : strips.target;
  if (splices.unnamed.length) {
    const bare = (label: string) => splices.unnamed.reduce((rest, names) => rest.replace(` ${names}`, ""), label);
    target = { ...target, ops: rows(target.ops).map((op) => (/сростк/i.test(text(op.label)) ? { ...op, label: bare(text(op.label)) } : op)) };
  }
  return { S, notes: [...endNotes, ...cables, ...strips.notes, ...twinNotes(config, ends, S), ...splices.notes, ...tails.notes, ...wraps.notes, ...tubes.notes],
    choices: [...strips.choices, ...unseen, ...tubes.choices], target };
}

/** Операции, по которым читаются строки меток, — каждая метка один раз. Бирки — у «Маркировки» (в жгуте — у печати: установка по местам их повторяет),
 *  трубки TP80E — у своей печати (`row` — место среди строк формы), трубки состава — только у надевания, в том порядке, в каком их печатают. */
function markSource(config: Row): Row {
  const ops = rows(config.ops), of = (key: string) => ops.find((op) => op.opKey === key), cut = of("cutMark"), tp80e = of(KD_PRINT_KEY);
  const content = (mark: Row) => JSON.stringify([mark.art, mark.text, mark.target, mark.placeKind, mark.placeMm, mark.place]);
  const rowOf = new Map(rows(tp80e?.marks).map((mark) => [content(mark), Number.isInteger(mark.row) ? Number(mark.row) : -1]));
  // Место в названии печати: одинаковые надписи — по очереди.
  const seen = new Map<string, number>();
  const printed = (mark: Row) => {
    const title = `«${text(mark.text) || text(mark.target)}»`, at = text(cut?.label).indexOf(title, seen.get(title) ?? 0);
    if (at >= 0) seen.set(title, at + 1);
    return at < 0 ? Infinity : at;
  };
  const tubes: Array<{ mark: Row; after: number; order: number }> = [];
  ops.filter((op) => /^onMark(?:[AB]\d+)?$/.test(text(op.opKey))).forEach((op) => {
    let after = -1; // трубка состава стоит после тех трубок TP80E, что надевают в этой операции раньше неё
    rows(op.marks).forEach((mark) => {
      const row = rowOf.get(content(mark));
      if (row === undefined) tubes.push({ mark, after, order: printed(mark) }); else after = Math.max(after, row);
    });
  });
  if (!tubes.length) return config;
  // Свободные строки формы: трубкам — по порядку печати, остальные — биркам.
  const taken = new Set(rowOf.values()), own = new Map<number, Row>();
  let last = -1;
  tubes.sort((a, b) => a.order - b.order || 0).forEach(({ mark, after }) => {
    do last = Math.max(last, after) + 1; while (taken.has(last));
    own.set(last, mark);
  });
  const tags = [...rows((of("printMarks") || ops.find((op) => op.type === "insMark"))?.marks)], marks: Row[] = [];
  for (let i = 0; i <= last || tags.length; i += 1) {
    const mark = own.get(i) || (taken.has(i) ? undefined : tags.shift());
    if (mark) marks.push(mark);
  }
  return { ops: [{ type: "insMark", marks }, ...[tp80e, cut].filter(isRow)] };
}

/** Трубки, рукава, ленты, гильзы и герметик операций, которых в составе больше нет: по этой строке понятны пропавшие операции ниже. Трубка меток —
 *  расходник принтера, в составе её и не бывает (до 10.12 метки надевала «Надеть трубки» — вместе с трубками состава). */
function goneMaterials(D: GenData, config: Row, S: GenState): string[] {
  const ops = rows(config.ops), marks = (op: Row) => op.markTube === true || op.wireMarks === true || op.kdPrint === true || op.type === "insMark";
  const tubes = (op: Row) => [text(op.tutArt) || text(op.tutName), ...rows(op.tutParts).map(artName), ...rows(op.shrinkMaterials).map(artName)];
  const printed = new Set(ops.filter(marks).flatMap(tubes));
  const used = ops.filter((op) => !marks(op)).flatMap((op) => [...(["cutTut", "insTut", "heatTut", "endCap"].includes(text(op.type)) ? tubes(op).filter((art) => !printed.has(art)) : []),
    op.wrapArt, op.sealArt, ...rows(op.sleeves).map(artName), ...(isRow(op.material) ? [artName(op.material)] : []), ...rows(op.housingParts).map(artName)]);
  return [...new Set(used.map(text).filter(Boolean))].filter((art) => !findComp(D.components, art) && !S.hs.rows.some((row) => row.compId === REF_TUBE_ + art));
}

// ── Подгонка: только то, чему в сборке есть несколько прочтений ─────────────

/** Длина реза = своя длина + припуски (пайка, L+/L−, свивка): своя подгоняется так, чтобы рез совпал с сохранённым. */
function fitLengths(D: GenData, S: GenState, target: Row, budget?: Budget): GenState {
  const want = rows(target.wires);
  let next = S;
  for (let pass = 0; pass < 4; pass++) {
    if (budget) budget.builds -= 1;
    const built = formConfig(D, next);
    if (!built) return next;
    const got = rows(built.wires);
    let changed = false;
    const active = next.wires.filter((w) => w.compId);
    const wires = next.wires.map((w) => {
      const pos = active.indexOf(w);
      const a = Number(want[pos]?.length), b = Number(got[pos]?.length);
      if (pos < 0 || !Number.isFinite(a) || !Number.isFinite(b) || a === b) return w;
      changed = true;
      return { ...w, length: Math.round((w.length + a - b) * 100) / 100 };
    });
    if (!changed) return next;
    next = { ...next, wires };
  }
  return next;
}

/** Подгонка: из нескольких прочтений — то, при котором построенная сборка ближе к сохранённой (равны — пункт «не восстановлено»). Длины — по резу.
 *  Прочитанное не перебирается: переключатель, который «приближал» сборку, выбрасывал из формы метки и конец провода. Работа ограничена бюджетом
 *  (построений и времени): что не успело подогнаться, остаётся в списке «не восстановлено». */
function fit(D: GenData, S0: GenState, target: Row, choices: Choice[], budget: Budget): { S: GenState; notes: string[] } {
  let S = fitLengths(D, S0, target, budget);
  let best = score(D, S, target, budget);
  const notes: string[] = [];
  for (const { note, options } of choices) {
    let open = false; // есть прочтение не хуже выбранного или не проверенное: бюджет кончился
    for (const option of options) {
      if (over(budget)) { open = true; break; }
      const tried = fitLengths(D, option(S), target, budget), n = score(D, tried, target, budget);
      if (n < best) { S = tried; best = n; open = false; } else if (n === best) open = true;
    }
    if (open && note) notes.push(note);
  }
  if (best > 0) over(budget);
  // Карта, которую генератор подобрал бы по-другому, — выбор технолога в выданной сборке: закрепляется вручную. Только у той же операции: на
  // другую разделку (кабель, который карта резала как провод) прежняя карта не ставится.
  const built = formConfig(D, S);
  if (built) {
    const now = new Map(rows(built.ops).map((op) => [text(op.opKey), op]));
    const fixed = rows(target.ops).filter((op) => {
      const own = now.get(text(op.opKey));
      return !!own && text(own.templateId) !== text(op.templateId) && own.type === op.type && !stripDiff(own.strip, op.strip).length;
    }).map((op) => text(op.opKey));
    if (fixed.length) {
      const tried = { ...S, manualTemplates: [...new Set([...S.manualTemplates, ...fixed])] };
      if (score(D, tried, target) < score(D, S, target)) S = tried;
    }
  }
  return { S, notes };
}

/** Доработка: все поля формы есть в `build_config.rework`. */
function reworkFromConfig(D: GenData, config: Row): GenState {
  const r = isRow(config.rework) ? config.rework : {};
  const input = isRow(r.input) ? r.input : {};
  const comp = D.components.find((c) => c.id === text(input.id)) || D.components.find((c) => norm(c.art) && norm(c.art) === norm(input.art));
  const markOp = rows(config.ops).find((op) => op.opKey === "reworkMark");
  const seed = initState(D);
  const ends = r.ends === "B" || r.ends === "AB" ? r.ends : "A";
  const treatment = r.treatment === "strip" || r.treatment === "tin" ? r.treatment : "none";
  // Метки доработки — у операции «Маркировка изделия» (тот же вид, что у меток по КД: insMark).
  const markRows = markOp ? markRowsFromConfig({ ops: [{ ...markOp, type: "insMark" }] }) : [];
  return { ...seed, tab: "rework", rework: { ...emptyRework(), compId: comp?.id || "", length: text(r.cutLength), quantity: text(config.partQty),
    ends, treatment, stripLen: text(r.stripLength), mark: r.mark === true, markRows } };
}

export type ConfigRestore = { S: GenState; lost: string[] };

/** Подгонка формы: до FIT_BUILDS построений конфигурации и FIT_MS миллисекунд (713К.4 — самый большой жгут — укладывается). */
export const FIT_BUILDS = 1500;
export const FIT_MS = 4000;
export const FIT_STOPPED = "на подбор формы не хватило времени; что с картой не совпало — дальше по списку";

/** Сборка, которую восстанавливает stateFromConfig (коакс и «Ручная сборка» — своими путями). */
export const restorable = (config: unknown) => isRow(config) && config.mode !== "coax" && config.mode !== "manual" && rows(config.ops).length > 0;

/** Правила генератора сборки (`build_config.genRules`) — в форму; нет поля — прежние правила (поле убирается). Буквы концов
 *  «А/Б» (`endLetters`) — своим полем: метка правил может быть опущена до 3, а карта всё равно пересобирается с «Б». */
export function rulesFromConfig<T extends Pick<GenState, "genRules" | "endLetters">>(S: T, config: unknown): T {
  const v = isRow(config) && typeof config.genRules === "number" && config.genRules > 0 ? config.genRules : 0;
  const letters = isRow(config) && config.endLetters === END_LETTERS_AB_;
  if (!v && !letters && S.genRules === undefined && S.endLetters === undefined) return S;
  const next = { ...S };
  if (v) next.genRules = v; else delete next.genRules;
  if (letters) next.endLetters = END_LETTERS_AB_; else delete next.endLetters;
  return next;
}

/**
 * Форма из сборки выданной карты без снимка: «Межплатная», «Сложная сборка», «Доработка». Коакс и «Ручная сборка»
 * восстанавливаются своими путями (restoreCoaxFromConfig, manualFromConfig) — здесь только сверка (restoreCheck).
 */
export function stateFromConfig(D: GenData, config: unknown, limits: { builds?: number; ms?: number } = {}): ConfigRestore | null {
  if (!restorable(config) || !isRow(config)) return null;
  if (config.mode === "rework") {
    const S = rulesFromConfig(withOtkFromConfig(reworkFromConfig(D, config), config), config);
    return { S, lost: restoreLosses(formConfig(D, S), comparableConfig(config)) };
  }
  const read = readWires(D, comparableConfig(config));
  const budget = newBudget(limits.builds ?? FIT_BUILDS, limits.ms ?? FIT_MS);
  // Версия правил генератора — из самой сборки (1462): карта без снимка формы (пакетная) открывается по своим правилам. Вкладку сборка старше
  // `tab` не называет: из двух — та, что строит её ближе.
  const guess = savedComplex(config) ? "complex" : "inter";
  const tabs: Array<"inter" | "complex"> = config.tab ? [guess] : guess === "complex" ? ["complex", "inter"] : ["inter", "complex"];
  const seeds = tabs.map((tab) => { const seed = seedFromConfig(D, read, tab); return { ...seed, S: nameSplices(D, seed.S, seed.target) }; });
  const near = seeds.length < 2 ? 0 : seeds.map(({ S, target }) => score(D, fitLengths(D, S, target, budget), target, budget)).reduce((at, n, i, all) => (n < all[at] ? i : at), 0);
  const { target, choices, ...seed } = seeds[near];
  const { S, notes } = fit(D, seed.S, target, choices, budget);
  const { lines, renamed } = lossesOf(formConfig(D, S), target, read.config);
  const own = [...read.notes, ...read.missing.map((art) => `кабеля «${art}» нет в составе`), ...goneMaterials(D, read.config, S).filter((art) => !renamed.has(art)).map((art) => `материала «${art}» нет в составе`),
    ...seed.notes, ...notes];
  return { S, lost: [...new Set([...own, ...(budget.spent && lines.length ? [FIT_STOPPED] : []), ...lines])] };
}

/** Имена сростков по чертежу («Spl1») распиновка не хранит — они в названиях операций: у той же операции формы на их месте стоят «С1», «С2». */
function nameSplices(D: GenData, S: GenState, target: Row): GenState {
  if (!S.splices?.length || S.splices.some((sp) => sp.name)) return S;
  const names = (op: Row | undefined) => spliceNames(op).split(", ").filter(Boolean);
  const built = new Map(rows(formConfig(D, S)?.ops).filter((op) => op.type === "splice").map((op) => [text(op.opKey), names(op)]));
  const real = new Map<string, string>();
  rows(target.ops).filter((op) => op.type === "splice").forEach((op) => {
    const was = names(op), now = built.get(text(op.opKey)) || [];
    if (was.length === now.length) now.forEach((name, i) => { if (name !== was[i]) real.set(name, was[i]); });
  });
  return real.size ? { ...S, splices: S.splices.map((sp, i) => (real.has(`С${i + 1}`) ? { ...sp, name: real.get(`С${i + 1}`)! } : sp)) } : S;
}

// ── Что не восстановлено ────────────────────────────────────────────────────

/** Подписи ключей сборки. Ключ без подписи на экран кодом не выходит: «прочие параметры …», код — в консоль. */
const CONFIG_LABELS: Record<string, string> = {
  wires: "кабели", twist: "свивка", tin: "лужение", strip: "разделка концов", ops: "операции", route: "схема ПФ", pinout: "распиновка",
  connections: "соединения", caseLinks: "экран на корпус", opOrder: "порядок операций", wireMarks: "маркировка проводов", colorHex: "цвета жил",
  otkControl: "контроль ОТК", bigAssembly: "число разъёмов", assemblyName: "наименование", assemblyIndex: "индекс", partQty: "партия",
  projectNo: "проект", itemId: "изделие", coax: "параметры коаксиальной сборки", rework: "параметры доработки", mode: "вид сборки", tab: "вид сборки",
  genRules: "правила генератора", endLetters: "буквы концов", topology: "раскладка жгута", topologyVersion: "раскладка жгута", physicalConnections: "соединения", tubePlacements: "места трубок",
  serial: "заводской номер", serialMark: "заводской номер", vswrControl: "контроль КСВН", materialsSheet: "свод материалов",
};

const OP_FIELDS: Record<string, string> = {
  type: "вид операции", opKey: "вид операции", label: "название", templateId: "карта операции", tmplHint: "карта операции", cardWant: "карта операции",
  opNum: "код операции", tPrep: "время ПЗ", tOp: "время операции", tMachine: "машинное время",
  length: "длина", art: "артикул", name: "наименование", qty: "количество", cores: "жилы", coreColors: "цвета жил", outerDiameter: "Ø изоляции",
  conductorDiameter: "Ø жилы", strip: "зачистка", stripSides: "зачистка", tin: "лужение", wires: "провода", wireIdxs: "провода", wireSources: "провода",
  ep: "разъём/терминал", epB: "разъём/терминал В", epId: "разъём", epKey: "разъём", side: "сторона", branch: "ветвь", firstTerm: "порядок обжима",
  pins: "контакты", physicalEnds: "концы", units: "число сростков", sleeves: "гильзы сростков", method: "способ", spliceWeld: "способ сростков",
  harness: "трубки на жгут", tutArt: "трубка", tutName: "трубка", tutCount: "число трубок", lugArts: "наконечники", tutParts: "отрезки трубок", tutSegs: "отрезки трубок",
  shrinkMaterials: "трубки", marks: "метки", markTexts: "надписи меток", markTube: "метки на трубке", markPhase: "метки", markDist: "место меток",
  markMedia: "метки", markMaterial: "материал меток", kdPrint: "печать меток по КД", laserMark: "лазерная маркировка", wireMarks: "маркировка проводов",
  wrapArt: "лента/оплётка", wrapName: "лента/оплётка", wrapKind: "лента/оплётка", wrapLen: "длина ленты/оплётки", wrapCut: "отрезки ленты/оплётки",
  wrapFix: "фиксация ленты/оплётки", sealArt: "уплотнитель", sealName: "уплотнитель", sealPlaces: "уплотнитель", sealQty: "уплотнитель",
  machine: "станок", dependsOn: "порядок операций", twistPairs: "пары свивки", coverMm: "длина покрытия", crimpBatch: "обжим", shieldNote: "экран",
  parts: "детали", housing: "детали корпуса", housingOn: "детали корпуса", housingParts: "детали корпуса", vswrControl: "контроль КСВН",
  hoodSplit: "разъёмный кожух", hoodPlain: "разъёмный кожух", braidContacts: "оплётки на контактах", shieldBundle: "оплётки на контактах", cupTube: "ТУТ на чашки",
  stripMm: "зачистка", epIds: "концы", groupEnds: "концы", otherUnclear: "концы", tubeLen: "длина трубки", trunkGap: "отступы рукава", places: "число мест", end: "место бандажа",
  distanceMm: "место бандажа", laceNoDistance: "место бандажа", material: "материал", cover: "ТУТ поверх бандажа", spliceIds: "сростки", tubePlacement: "место трубки",
  protective: "защита меток", printedTube: "печать на трубке", endTut: "ТУТ на конце", connColor: "цвет разъёма", clampSides: "зажим", noTooling: "оснастка",
};

const COAX_FIELDS: Record<string, string> = {
  cableLength: "длина кабеля", lengthBasis: "длина готового изделия", finishedLength: "длина готового изделия", finishedLengthFrom: "длина готового изделия", lPlusA: "припуск А", lPlusB: "припуск В",
  shortCards: "короткие карты", fakraCutStrip: "резка с разделкой", markMaterial: "материал меток", markProtect: "защита меток", marks: "метки", connColor: "цвет разъёмов", labelProfile: "профиль этикетки",
  serial: "заводской номер", tutLength: "длина ТУТ", tutLengths: "длина ТУТ", coverPrintedMm: "длина ТУТ", tutArt: "ТУТ", tutName: "ТУТ", cableArt: "кабель", cableName: "кабель", cables: "число кабелей",
  cableCard: "кабель по изготовителю", sleeveArt: "втулка", sleeveName: "втулка", shieldType: "крепление экрана", sideA: "разъём А", sideB: "разъём В", vswrControl: "контроль КСВН", vswrCustomer: "норма КСВН заказчика",
};

const WIRE_FIELDS: Record<string, string> = {
  length: "длина", art: "артикул", name: "наименование", qty: "количество", cores: "жилы", coreColors: "цвета жил",
  outerDiameter: "Ø изоляции", conductorDiameter: "Ø жилы", idx: "номер кабеля",
};

const END_FIELDS: Record<string, string> = {
  connArt: "разъём", connName: "разъём", termArt: "терминал", termName: "терминал", sdrTmpl: "карта пайки разъёма", label: "обозначение разъёма",
  double: "двойной обжим", doublePins: "двойной обжим", perTerm: "проводов в терминал", fold: "складывание жилы",
};

/** Подпись поля; неизвестное — «прочие параметры …» (код — разработчику в консоль, не технологу на экран). */
function fieldLabel(labels: Record<string, string>, key: string, of: string): string {
  if (labels[key]) return labels[key];
  console.warn(`TC-N01: нет подписи для ключа сборки «${key}» (${of})`);
  return `прочие параметры ${of}`;
}
/** «3,5 → 3,2 мм»: было в карте → стало в форме; числа — с запятой, размера нет — «6 мм → нет». */
const change = (was: unknown, now: unknown) => { const [x, y] = [sizeRu(was), sizeRu(now)]; return x === "—" ? `нет → ${y} мм` : y === "—" ? `${x} мм → нет` : `${x} → ${y} мм`; };
/** Разделка по концам и слоям: «зачистка А 3,5 → 3,2 мм, жилы В 5 → 3 мм»; станок другого конца не трогает — «зачистка В есть → нет». */
function stripChanges(was: unknown, now: unknown, ab: boolean): string[] {
  const x = isRow(was) ? was : {}, y = isRow(now) ? now : {}, diff = stripDiff(x, y);
  return SIDES.flatMap((side) => {
    const end = endLetterRu_(side, ab), sizes = ([["len", "зачистка"], ["core", "зачистка жил"], ["braid", "зачистка оплётки"]] as const)
      .filter(([key]) => diff.includes(`${key}${side}`)).map(([key, word]) => `${word} ${end} ${change(x[`${key}${side}`], y[`${key}${side}`])}`);
    return sizes.length || !diff.includes(side.toLowerCase()) ? sizes : [`зачистка ${end} ${x[side.toLowerCase()] ? "есть → нет" : "нет → есть"}`];
  });
}
/** Конец операции: разъём и терминал — какой был и какой стал (наименование меняется вместе с артикулом), остальное — названием. */
function endChanges(was: unknown, now: unknown): { said: string[]; other: string[] } {
  const x = isRow(was) ? was : {}, y = isRow(now) ? now : {}, swapped = (["conn", "term"] as const).filter((part) => text(x[`${part}Art`]) !== text(y[`${part}Art`]));
  return { said: swapped.map((part) => `${END_FIELDS[`${part}Art`]} «${text(x[`${part}Art`]) || "—"}» → «${text(y[`${part}Art`]) || "—"}»`),
    other: [...new Set([...Object.keys(x), ...Object.keys(y)])].filter((key) => !same(x[key], y[key]) && !swapped.some((part) => key.startsWith(part))).map((key) => fieldLabel(END_FIELDS, key, "разъёма")) };
}
/** Поля, которые идут за картой операции: сменилась карта — сменились и они. */
const CARD_KEYS = new Set(["templateId", "opNum", "tmplHint", "cardWant", "tPrep", "tOp", "tMachine"]);
/** Что изменилось в полях: названия, длины, карты и концы — как было и как стало, остальное — «не как в карте — провода, число трубок». */
function changes(labels: Record<string, string>, was: Row, now: Row, of: string, ab: boolean): string {
  const card = of === "операции" && text(was.templateId) !== text(now.templateId);
  const fields = [...new Set([...Object.keys(was), ...Object.keys(now)])].filter((key) => !same(was[key], now[key]) && !(key === "strip" && !stripDiff(was.strip, now.strip).length) && !(card && CARD_KEYS.has(key)));
  const said = card ? [`карта операции «${text(was.opNum) || "—"}» → «${text(now.opNum) || "—"}»`] : [], other: string[] = [];
  fields.forEach((key) => {
    if (key === "ep" || key === "epB") {
      const end = endChanges(was[key], now[key]), at = key === "epB" ? ` ${endLetterRu_("B", ab)}` : "";
      said.push(...end.said.map((line) => `${line}${at}`)); other.push(...end.other.map((word) => `${word}${at}`));
      return;
    }
    const own = key === "strip" && of === "операции" ? stripChanges(was.strip, now.strip, ab)
      : key === "length" && of === "кабеля" ? [`длина ${change(was.length, now.length)}`] : key === "label" && text(now.label) ? [`теперь — «${text(now.label)}»`] : [];
    if (own.length) said.push(...own); else other.push(fieldLabel(labels, key, of).replace(/ В$/, ` ${endLetterRu_("B", ab)}`));
  });
  return [[...new Set(said)].join(", "), other.length ? `не как в карте — ${[...new Set(other)].join(", ")}` : ""].filter(Boolean).join("; ");
}

/** Списки материалов операции: отрезки, трубки усадки, метки. */
const MATERIAL_LISTS = ["tutParts", "shrinkMaterials", "marks"];
/** Материал, который те же операции называют иначе: как он записан в карте и как — в форме. */
type Renamed = Map<string, { was: Row; now: Row }>;
/** Имя трубки меток и ТУТ на чашки берутся из справочника и состава, а не из формы: одной строкой на материал — вместо «трубки, метки, отрезки
 *  трубок» у каждой операции; только когда замена везде одна и нового имени в карте не было. */
function renamedMaterials(was: Row[], now: Map<string, Row>): Renamed {
  const pairs = new Map<string, { was: Row; now: Map<string, Row> }>();
  const put = (a: Row, b: Row) => { if (artName(a) && artName(b)) { const own = pairs.get(artName(a)) || { was: a, now: new Map<string, Row>() }; own.now.set(artName(b), b); pairs.set(artName(a), own); } };
  was.forEach((op) => {
    const mine = now.get(text(op.opKey));
    if (!mine) return;
    put({ art: op.tutArt, name: op.tutName }, { art: mine.tutArt, name: mine.tutName });
    MATERIAL_LISTS.forEach((key) => { const a = rows(op[key]), b = rows(mine[key]); if (a.length === b.length) a.forEach((x, i) => put(x, b[i])); });
  });
  return new Map([...pairs].flatMap(([art, pair]) => { const [name] = pair.now.keys(); return pair.now.size === 1 && !pairs.has(name) ? [[art, { was: pair.was, now: pair.now.get(name)! }] as const] : []; }));
}
/** Операция сборки с нынешними именами заменённых материалов. */
function withMaterials(op: Row, renamed: Renamed): Row {
  if (!renamed.size) return op;
  const swap = (x: Row): Row => { const pair = renamed.get(artName(x)); return pair && text(pair.was.name) === text(x.name) ? { ...x, art: pair.now.art, name: pair.now.name } : x; };
  const { art: tutArt, name: tutName } = swap({ art: op.tutArt, name: op.tutName });
  return readableOp({ ...op, ...("tutArt" in op ? { tutArt, tutName } : {}), ...Object.fromEntries(MATERIAL_LISTS.filter((key) => Array.isArray(op[key])).map((key) => [key, rows(op[key]).map(swap)])) });
}
/** Как имя трубки пишут названия операций: артикул, наименование, коротко («ТТК 6/2») и с видом впереди («ТУТ Трубка 6/2»). */
const tubeWords = (tube: Row): string[] => [text(tube.art), text(tube.name)].filter(Boolean)
  .flatMap((word) => [word, /^.*?\d+(?:[.,]\d+)?\s*\/\s*\d+(?:[.,]\d+)?/.exec(word)?.[0].replace(/\s+/g, " ").trim() || word]).flatMap((word) => [word, `ТУТ ${word}`, `ТТК ${word}`]);
/** Два названия, где разное только имя заменённой трубки, — одно и то же. Любая другая разница в названии — разница: «Детали корпуса А1» по
 *  прежним правилам записаны только в нём. */
function sameNaming(was: unknown, now: unknown, renamed: Renamed): boolean {
  if (text(was) === text(now)) return true;
  const plain = (label: unknown, side: "was" | "now") => [...renamed.values()].flatMap((pair, i) => tubeWords(pair[side]).map((word) => [word, i] as const)).sort(([a], [b]) => b.length - a.length)
    .reduce((rest, [word, i]) => rest.split(word).join(`\u0000${i}\u0000`), text(label));
  return renamed.size > 0 && plain(was, "was") === plain(now, "now");
}

/** «Надеть трубки: маркировка «Х1»; ТТК 6/2 на жгут — 1 шт» сборок до 10.12: теперь метки (`titles`) надевает своя операция, трубки и детали корпуса
 *  (`parts`) — прежняя (`rest`; нет её — они не повторяются). */
type MarksApart = { was: Row; marks: Row; rest?: Row; parts: string[]; titles: string[] };
const MARK_PART = /^маркировка «(.*)»$/, HOUSING_PART = /^детали корпуса /;
const partsOf = (op: Row | undefined) => text(op?.label).replace(/^[^:]*:\s*/, "").split("; ").filter(Boolean);
/** Сколько трубок в частях названия: «… — 4 шт»; поверх разъёма — одна; детали корпуса — не трубки. */
const tubesIn = (parts: string[]) => parts.reduce((n, part) => n + (HOUSING_PART.test(part) ? 0 : Number(/ — (\d+) шт$/.exec(part)?.[1] ?? 1)), 0);
function marksApart(was: Row[], now: Map<string, Row>): Map<string, MarksApart> {
  const known = new Set(was.map((op) => text(op.opKey))), marks = now.get("onMark"), found = new Map<string, MarksApart>();
  if (!marks || known.has("onMark")) return found;
  was.filter((op) => /^insSleevesB?$/.test(text(op.opKey))).forEach((op) => {
    const all = partsOf(op), parts = all.filter((part) => !MARK_PART.test(part)), key = text(op.opKey), other = key === "insSleeves" ? "insSleevesB" : "insSleeves";
    if (parts.length === all.length) return;
    const rest = now.get(key) || (known.has(other) ? undefined : now.get(other));
    found.set(key, { was: op, marks, parts, titles: all.flatMap((part) => MARK_PART.exec(part)?.[1] ?? []), ...(parts.length && rest ? { rest } : {}) });
  });
  return found;
}
/** Что есть в одном списке и чего нет в другом: одинаковые — столько раз, сколько записаны. */
function minus<T>(list: T[], other: T[], equal: (a: T, b: T) => boolean): T[] {
  const left = [...other];
  return list.filter((x) => { const at = left.findIndex((y) => equal(x, y)); if (at >= 0) left.splice(at, 1); return at < 0; });
}
/** Название операции без того, что в ней перечислено: «Надеть метки — «Х1», «Х2»» → «Надеть метки». */
const shortName = (op: Row) => `«${text(op.label).split(/: | — /)[0]}»`;
/** Прежняя операция трубок и меток против двух нынешних: что из неё не повторяется, что лишнее, другая карта, время, трубки. */
function apartChanges({ was, marks, rest, parts, titles }: MarksApart, renamed: Renamed, ab: boolean): string {
  const naming = (a: string, b: string) => sameNaming(a, b, renamed), alike = (a: string, b: string) => a === b;
  const now = partsOf(rest), lost = minus(parts, now, naming), extra = minus(now, parts, (a, b) => naming(b, a));
  const marked = rows(marks.marks).map((mark) => text(mark.text) || text(mark.target)), gone = minus(titles, marked, alike), added = minus(marked, titles, alike);
  const count = [(Number(was.tutCount) || 0) - tubesIn(parts), Number(marks.tutCount) || 0], quoted = (list: string[]) => list.map((x) => `«${x}»`).join(", ");
  const own = (op: Row, keys: (key: string) => boolean) => Object.fromEntries(Object.entries(op).filter(([key]) => keys(key)));
  // Карта и время — у обеих нынешних операций те же, что были у одной; остальные поля сверяются у той, что осталась при трубках.
  const CARD = ["templateId", "opNum", "tPrep", "tOp", "tMachine"], APART = ["opKey", "label", "tutCount", "shrinkMaterials", "marks", "markTube", "cardWant"];
  const fields = [...(rest ? [[rest, (key: string) => !APART.includes(key)] as const] : []), [marks, (key: string) => CARD.includes(key)] as const]
    .map(([op, keys]) => [shortName(op), changes(OP_FIELDS, own(was, keys), own(op, keys), "операции", ab)]).filter(([, what]) => what);
  const tubes = (list: Row[]) => [...new Set(list.map((tube) => `${text(tube.art)}|${text(tube.name)}`))].sort(), worn = [...rows(rest?.shrinkMaterials), ...rows(marks.shrinkMaterials)];
  const [sleeves, housings] = [lost.filter((part) => !HOUSING_PART.test(part)), lost.filter((part) => HOUSING_PART.test(part))];
  return [`метки теперь надевает своя операция ${shortName(marks)}, а не ${shortName(was)}`, rest && shortName(rest) !== shortName(was) ? `остальное — ${shortName(rest)}` : "", gone.length ? `меток ${quoted(gone)} в ней нет` : "", added.length ? `метки ${quoted(added)} в ней лишние` : "",
    "tutCount" in was && !gone.length && !added.length && count[0] !== count[1] ? `число меток ${count.join(" → ")}` : "",
    sleeves.length ? `трубки ${quoted(sleeves)} не повторяются` : "", housings.length ? `${housings.join(", ")} не повторяются` : "", extra.length ? `лишнее — ${quoted(extra)}` : "",
    "shrinkMaterials" in was && !lost.length && !same(tubes(rows(was.shrinkMaterials)), tubes(worn)) ? "другие трубки" : "", ...fields.map(([op, what]) => `у ${op} ${what}`)].filter(Boolean).join("; ");
}
/** Схема ПФ — её ПФ и стрелки со всеми полями; операции в ПФ — ключами, а не номерами (лишняя сдвигает номера всех следующих), порядок строк не важен. */
function schemeOf(config: Row, keyOf: (op: Row) => string): string[] {
  const route = isRow(config.route) ? config.route : {}, keys = rows(config.ops).map(keyOf);
  const plain = (value: unknown): unknown => (Array.isArray(value) ? value.map(plain)
    : isRow(value) ? Object.entries(value).filter(([, x]) => x !== undefined).sort(([a], [b]) => (a < b ? -1 : 1)).map(([key, x]) => [key, plain(x)]) : value);
  return [...rows(route.blocks).map((block) => ({ ...block, ops: (Array.isArray(block.ops) ? block.ops : []).map((n) => keys[Number(n) - 1]).filter(Boolean) })), ...rows(route.edges)]
    .map((line) => JSON.stringify(plain(line))).sort();
}

/** Что не совпало: «операция «Резка…»: зачистка А 3,5 → 3,2 мм», «кабель 2 «НВ4 1,5 красный»: длина 420 → 500 мм» — по-русски, коротко, все пункты. */
export const restoreLosses = (built: Row | null, stored: Row): string[] => lossesOf(built, stored).lines;

/** `own` — та же сборка с названиями операций, как они напечатаны в карте: по ним операцию ищут в ЭТК. */
function lossesOf(built: Row | null, stored: Row, own: Row = stored): { lines: string[]; renamed: Renamed } {
  if (!built) return { lines: ["форма не собирается — проверьте поля"], renamed: new Map() };
  const [now, was] = aligned(built, stored), ab = [now, was].some(lettersOf);
  const mine = new Map(rows(now.ops).map((op) => [text(op.opKey), op])), split = marksApart(rows(was.ops), mine);
  const renamed = renamedMaterials(rows(was.ops).filter((op) => !split.has(text(op.opKey))), mine);
  const target: Row = Array.isArray(was.ops) ? { ...was, ops: rows(was.ops).map((op) => withMaterials(op, renamed)) } : was;
  const apart = marksApart(rows(target.ops), mine);
  const out = [...renamed].map(([art, pair]) => `материал «${art}» теперь — «${artName(pair.now)}»`);
  const differs = (key: string) => { out.push(`${fieldLabel(CONFIG_LABELS, key, "сборки")} — не как в карте`); };
  const titles = new Map(rows(own.ops).map((op) => [text(op.opKey), text(op.label)]));
  for (const key of new Set([...Object.keys(target), ...Object.keys(now)])) {
    if (same(now[key], target[key]) || (key === "strip" && !stripDiff(now.strip, target.strip).length)) continue;
    if (key === "ops") {
      const left = new Map(rows(target.ops).map((op) => [text(op.opKey), op])), right = mine;
      // Без своего названия операции двух концов — с одной картой: конец назван рядом.
      const name = (op: Row, title = text(op.label)) => {
        const end = /([AB])(\d*)$/.exec(text(op.opKey)), word = title || text(op.opNum) || (op.type === "coaxVswr" ? "Контроль КСВН" : "без названия");
        return `«${word}»${!title && end ? ` (${endLetterRu_(end[1], ab)}${end[2]})` : ""}`;
      };
      for (const [opKey, op] of left) {
        const parted = apart.get(opKey), form = right.get(opKey), title = `операция ${name(op, titles.get(opKey))}`;
        if (parted) {
          out.push(apartChanges(parted, renamed, ab));
          if (form && !parted.rest) out.push(`лишняя операция ${name(form)}`);
          continue;
        }
        if (!form) { out.push(`${title} не повторяется`); continue; }
        const what = changes(OP_FIELDS, sameNaming(op.label, form.label, renamed) ? { ...op, label: form.label } : op, form, "операции", ab);
        if (what) out.push(`${title}: ${what}`);
      }
      const shown = new Set([...apart.values()].flatMap((x) => [text(x.marks.opKey), text(x.rest?.opKey)]));
      for (const [opKey, op] of right) if (!left.has(opKey) && !shown.has(opKey)) out.push(`лишняя операция ${name(op)}`);
      // Порядок — среди операций, которые есть в обеих сборках (лишняя или пропавшая его не меняет).
      const order = (list: Row[], other: Map<string, Row>) => list.map((op) => text(op.opKey)).filter((k) => other.has(k));
      if (!same(order(rows(target.ops), right), order(rows(now.ops), left))) out.push("порядок операций — не как в карте");
      continue;
    }
    if (key === "strip") { out.push(`${CONFIG_LABELS.strip}: ${stripChanges(target.strip, now.strip, ab).join(", ")}`); continue; }
    if (key === "wires") {
      const a = rows(target.wires), b = rows(now.wires);
      a.forEach((wire, i) => {
        const mine = b[i];
        const name = `кабель ${i + 1} «${artName(wire)}»`;
        if (!mine) out.push(`${name} не найден в составе`);
        else if (!same(wire, mine)) out.push(`${name}: ${changes(WIRE_FIELDS, wire, mine, "кабеля", ab)}`);
      });
      if (b.length > a.length) out.push(`лишних кабелей: ${b.length - a.length}`);
      continue;
    }
    if (key === "route") {
      // Операции, которых нет в другой сборке, уже названы; метки, ушедшие в свою операцию, — та же операция.
      const moved = new Map([...apart.values()].filter((x) => !x.rest).map((x) => [text(x.was.opKey), text(x.marks.opKey)])), known = new Set(rows(target.ops).map((op) => moved.get(text(op.opKey)) || text(op.opKey)));
      const here = (op: Row) => { const opKey = text(op.opKey); return mine.has(opKey) && known.has(opKey) ? opKey : ""; };
      if (!same(schemeOf(now, here), schemeOf(target, (op) => here({ opKey: moved.get(text(op.opKey)) || op.opKey })))) differs(key);
      continue;
    }
    if (key === "coax" && isRow(now.coax) && isRow(target.coax)) { out.push(`${CONFIG_LABELS.coax}: ${changes(COAX_FIELDS, target.coax, now.coax, "коаксиальной сборки", ab)}`); continue; }
    // Выключенная свивка и выключенное лужение ничего не задают: их остаточные поля — не разница.
    if ((key === "twist" || key === "tin") && [now[key], target[key]].every((x) => isRow(x) && x.enabled === false)) continue;
    differs(key);
  }
  return { lines: [...new Set(out)], renamed };
}

/** Строка о восстановлении на «Исходных данных»: короткий список — предложениями в тексте, длинный — раскрывающимся списком ниже. */
export type RestoreNote = { text: string; items: string[]; warn: boolean };
export const NOTE_INLINE = 6;
const itemsRu = (n: number) => { const d = n % 10, dd = n % 100; return `${n} ${d === 1 && dd !== 11 ? "пункт" : d >= 2 && d <= 4 && (dd < 12 || dd > 14) ? "пункта" : "пунктов"}`; };

/** `edited` — форму с тех пор правили; `source` — чья это сборка: выданной ЭТК или ещё не выпущенной. */
export function restoreNote(lost: string[], edited = false, source: "выданной" | "собранной" = "выданной"): RestoreNote {
  const head = `Форма восстановлена из ${source} ЭТК`;
  if (!lost.length) {
    return { text: edited ? `${head}. Что изменится в ЭТК — вместе с данными справочников и нормами — покажет „Проверка“.`
      : `${head}: параметры формы совпадают. Данные справочников и нормы сверит „Проверка“.`, items: [], warn: false };
  }
  const lines = lost.map((line) => line.charAt(0).toUpperCase() + line.slice(1));
  if (lost.length <= NOTE_INLINE) return { text: `${head}. Проверьте перед выпуском: ${[lost[0], ...lines.slice(1)].map((line) => `${line}.`).join(" ")}`, items: [], warn: true };
  return { text: `${head}. Проверьте перед выпуском ${itemsRu(lost.length)} — список ниже.`, items: lines, warn: true };
}

/** Сверка формы, восстановленной другим путём (коакс, ручная сборка), с сохранённой сборкой. */
export function restoreCheck(built: Row | null, config: unknown): string[] {
  return restoreLosses(built ? comparableConfig(built) : null, comparableConfig(config));
}
