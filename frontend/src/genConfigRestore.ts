import { pinoutRecord, restorePinout } from "./pinoutCheck";
import {
  END_LETTERS_AB_, SPLICE_REST_, WRAP_SLOTS_, compMarkKey, emptyRework, initState, isReferenceMark, makeGen, opOrderFromConfig, savedComplex, withOtkFromConfig, splMethodFromConfig, switchGenTab, type Comp, type Endpoint, type GenData, type GenState, type Side, type WireEntry,
} from "./tcGenLogic";
import { markRowsFromConfig, seedMarks } from "./tcGenMarks";
import { wireMarksFromDefaults, type WireMarkDefaults } from "./tcGenWireMarks";
import type { TwistRow } from "./twistGroups";
import ENRICHED from "./genEnrichedKeys.json";

/*
 * Пересборка выданной ЭТК без снимка формы (TC-N01, 663К.2: 18 карт выданы до `build_config.gen_state`). Форма
 * собирается обратно из того, что хранит сама сборка: кабели и длины (`wires`), разъёмы и терминалы (`ep` операций
 * обжима, вставки, пайки), разделка (`strip`), свивка и лужение, карты и времена операций, метки, распиновка. Затем
 * форма подгоняется по самой сборке: генератор строит конфигурацию из восстановленной формы, и каждый переключатель,
 * от которого зависит набор операций (оплётка, термоусадки, сростки, разделка у разъёма…), остаётся в том положении,
 * при котором построенная конфигурация ближе к сохранённой. Что так и не совпало, перечисляется («не восстановлено»):
 * форма никогда не открывается пустой или с другой сборкой молча. Ничего не пишется — только состояние формы в браузере.
 */

type Row = Record<string, unknown>;
const isRow = (value: unknown): value is Row => !!value && typeof value === "object" && !Array.isArray(value);
const rows = (value: unknown): Row[] => (Array.isArray(value) ? value.filter(isRow) : []);
const text = (value: unknown) => (value == null ? "" : String(value));
const norm = (value: unknown) => text(value).trim().toLowerCase();

/** Ключи, которых сервер не сравнивает (etk_derive.comparable_document) или которые форма шлёт отдельно от сборки;
 *  нормы БД.ОП, выпущенные обновлением ЭТК (`operationNormsAccepted`), и его пометка о них — не часть формы. */
const SKIP_KEYS = new Set(["gen_state", "kitNotInOperations", "operationNormsAccepted", "operationNormsFromReference"]);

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
  return inputs;
}

/** Сохранённая конфигурация без того, что форма не строит: снимка формы, состава вне операций, ручной схемы ПФ (её
 *  возвращает редактор схемы — `savedRoute`), принятых предупреждений. */
export function comparableConfig(config: unknown): Row {
  const out: Row = {};
  if (!isRow(config)) return out;
  for (const [key, value] of Object.entries(stripEnriched(config))) {
    if (SKIP_KEYS.has(key)) continue;
    if (key === "route" && isRow(value) && value.source !== "generated") continue;
    out[key] = value;
  }
  return out;
}

/** Что построит форма (как `typicalConfig` без снимка): конфигурация генератора и распиновка. */
export function formConfig(D: GenData, S: GenState): Row | null {
  try {
    const gen = makeGen(D, S);
    const cfg = gen.buildConfig();
    const pinout = S.tab === "rework" ? null : pinoutRecord(gen, S);
    return comparableConfig(pinout ? { ...cfg, pinout } : cfg);
  } catch {
    return null;
  }
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

/** Число различающихся листьев; операции сопоставляются по ключу (`opKey`), чтобы лишняя не сдвигала остальные. */
function leafDiff(a: unknown, b: unknown): number {
  if (same(a, b)) return 0;
  if (Array.isArray(a) && Array.isArray(b)) {
    const keyed = (list: unknown[]) => list.every((x) => isRow(x) && typeof x.opKey === "string");
    if (keyed(a) && keyed(b)) {
      const left = new Map(a.map((x) => [(x as Row).opKey as string, x])), right = new Map(b.map((x) => [(x as Row).opKey as string, x]));
      let n = 0;
      for (const key of new Set([...left.keys(), ...right.keys()])) n += left.has(key) && right.has(key) ? leafDiff(left.get(key), right.get(key)) : 20;
      return n + (same(a.map((x) => (x as Row).opKey), b.map((x) => (x as Row).opKey)) ? 0 : 1);
    }
    let n = Math.abs(a.length - b.length) * 5;
    for (let i = 0; i < Math.min(a.length, b.length); i++) n += leafDiff(a[i], b[i]);
    return n;
  }
  if (isRow(a) && isRow(b)) {
    let n = 0;
    for (const key of new Set([...Object.keys(a), ...Object.keys(b)])) n += leafDiff(a[key], b[key]);
    return n;
  }
  return 1;
}

/** Сохранённая сборка напротив построенной: трубки операции (`shrinkMaterials`), которых генератор не пишет, сервер
 *  дописывает по самой операции (enrich_shrink_temperatures) — при сверке они не в счёт. */
function alignTarget(built: Row, target: Row): Row {
  const mine = new Map(rows(built.ops).map((op) => [text(op.opKey), op]));
  if (!rows(target.ops).some((op) => ENRICHED.opWhenBuildHasNone.some((key) => key in op))) return target;
  return { ...target, ops: (Array.isArray(target.ops) ? target.ops : []).map((op) => {
    if (!isRow(op)) return op;
    const now = mine.get(text(op.opKey));
    const drop = ENRICHED.opWhenBuildHasNone.filter((key) => key in op && !(now && key in now));
    if (!drop.length) return op;
    const copy = { ...op };
    drop.forEach((key) => { delete copy[key]; });
    return copy;
  }) };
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
  return built ? leafDiff(built, alignTarget(built, target)) : Number.MAX_SAFE_INTEGER;
};

/** Насколько форма далека от сохранённой сборки (0 — та же): из двух начальных форм открывается ближняя. */
export const restoreDistance = (D: GenData, S: GenState, config: unknown) => score(D, S, comparableConfig(config));

/** Подписи ключей сборки. Ключ без подписи на экран кодом не выходит: «прочие параметры …», код — в консоль. */
const CONFIG_LABELS: Record<string, string> = {
  wires: "кабели", twist: "свивка", tin: "лужение", strip: "разделка концов", ops: "операции", route: "схема ПФ", pinout: "распиновка",
  connections: "соединения", caseLinks: "экран на корпус", opOrder: "порядок операций", wireMarks: "маркировка проводов", colorHex: "цвета жил",
  otkControl: "контроль ОТК", bigAssembly: "число разъёмов", assemblyName: "наименование", assemblyIndex: "индекс", partQty: "партия",
  projectNo: "проект", itemId: "изделие", coax: "параметры коаксиальной сборки", rework: "параметры доработки", mode: "вид сборки", tab: "вид сборки",
  topology: "раскладка жгута", serial: "заводской номер", serialMark: "заводской номер", vswrControl: "контроль КСВН",
};

const OP_FIELDS: Record<string, string> = {
  type: "вид операции", opKey: "вид операции", label: "название", templateId: "карта операции", tmplHint: "карта операции", cardWant: "карта операции",
  opNum: "код операции", tPrep: "время ПЗ", tOp: "время операции", tMachine: "машинное время",
  length: "длина", art: "артикул", name: "наименование", qty: "количество", cores: "жилы", coreColors: "цвета жил", outerDiameter: "Ø изоляции",
  conductorDiameter: "Ø жилы", strip: "зачистка", stripSides: "зачистка", tin: "лужение", wires: "провода", wireIdxs: "провода", wireSources: "провода",
  ep: "разъём/терминал", epB: "разъём/терминал В", epId: "разъём", epKey: "разъём", side: "сторона", branch: "ветвь", firstTerm: "порядок обжима",
  pins: "контакты", physicalEnds: "концы", units: "число сростков", sleeves: "гильзы сростков", method: "способ", spliceWeld: "способ сростков",
  harness: "трубки на жгут", tutArt: "трубка", tutName: "трубка", tutCount: "число трубок", tutParts: "отрезки трубок", tutSegs: "отрезки трубок",
  shrinkMaterials: "трубки", marks: "метки", markTexts: "надписи меток", markTube: "метки на трубке", markPhase: "метки", markDist: "место меток",
  markMedia: "метки", markMaterial: "материал меток", kdPrint: "печать меток по КД", laserMark: "лазерная маркировка", wireMarks: "маркировка проводов",
  wrapArt: "лента/оплётка", wrapName: "лента/оплётка", wrapKind: "лента/оплётка", wrapLen: "длина ленты/оплётки", wrapCut: "отрезки ленты/оплётки",
  wrapFix: "фиксация ленты/оплётки", sealArt: "уплотнитель", sealName: "уплотнитель", sealPlaces: "уплотнитель", sealQty: "уплотнитель",
  machine: "станок", dependsOn: "порядок операций", twistPairs: "пары свивки", coverMm: "длина покрытия", crimpBatch: "обжим", shieldNote: "экран",
  parts: "детали", housing: "детали корпуса",
};

const WIRE_FIELDS: Record<string, string> = {
  length: "длина", art: "артикул", name: "наименование", qty: "количество", cores: "жилы", coreColors: "цвета жил",
  outerDiameter: "Ø изоляции", conductorDiameter: "Ø жилы",
};

/** Подпись поля; неизвестное — «прочие параметры …» (код — разработчику в консоль, не технологу на экран). */
function fieldLabel(labels: Record<string, string>, key: string, of: string): string {
  if (labels[key]) return labels[key];
  console.warn(`TC-N01: нет подписи для ключа сборки «${key}» (${of})`);
  return `прочие параметры ${of}`;
}
const fieldList = (labels: Record<string, string>, keys: string[], of: string) => [...new Set(keys.map((key) => fieldLabel(labels, key, of)))].join(", ");

/** Что не совпало: «операция «Резка…»: зачистка», «кабель 2 «НВ4 1,5 красный»: длина» — по-русски, коротко, все пункты. */
export function restoreLosses(built: Row | null, stored: Row): string[] {
  if (!built) return ["форма не собирается — проверьте поля"];
  const target = alignTarget(built, stored);
  const out: string[] = [];
  for (const key of new Set([...Object.keys(target), ...Object.keys(built)])) {
    if (same(built[key], target[key])) continue;
    if (key === "ops") {
      const left = new Map(rows(target.ops).map((op) => [text(op.opKey), op])), right = new Map(rows(built.ops).map((op) => [text(op.opKey), op]));
      const name = (op: Row) => `«${text(op.label) || text(op.opNum) || "без названия"}»`;
      for (const [opKey, op] of left) {
        const now = right.get(opKey);
        if (!now) { out.push(`операция ${name(op)} не повторяется`); continue; }
        const fields = [...new Set([...Object.keys(op), ...Object.keys(now)])].filter((field) => !same(op[field], now[field]));
        if (fields.length) out.push(`операция ${name(op)}: ${fieldList(OP_FIELDS, fields, "операции")}`);
      }
      for (const [opKey, op] of right) if (!left.has(opKey)) out.push(`лишняя операция ${name(op)}`);
      // Порядок — среди операций, которые есть в обеих сборках (лишняя или пропавшая его не меняет).
      const order = (list: Row[], other: Map<string, Row>) => list.map((op) => text(op.opKey)).filter((k) => other.has(k));
      if (!same(order(rows(target.ops), right), order(rows(built.ops), left))) out.push("порядок операций");
      continue;
    }
    if (key === "wires") {
      const a = rows(target.wires), b = rows(built.wires);
      a.forEach((wire, i) => {
        const now = b[i];
        const name = `кабель ${i + 1} «${text(wire.art) || text(wire.name)}»`;
        if (!now) out.push(`${name} не найден в составе`);
        else if (!same(wire, now)) out.push(`${name}: ${fieldList(WIRE_FIELDS, Object.keys({ ...wire, ...now }).filter((f) => !same(wire[f], now[f])), "кабеля")}`);
      });
      if (b.length > a.length) out.push(`лишних кабелей: ${b.length - a.length}`);
      continue;
    }
    out.push(fieldLabel(CONFIG_LABELS, key, "сборки"));
  }
  return [...new Set(out)];
}

/** Строки «Кабели» по `config.wires`: строка состава — по артикулу, затем по наименованию; дубли — по порядку. */
function wiresFromConfig(D: GenData, config: Row): { wires: WireEntry[]; missing: string[]; compMarks: Record<string, string> } {
  const components = D.components;
  const compMarks: Record<string, string> = {};
  const used = new Map<string, number>();
  const missing: string[] = [];
  const wires: WireEntry[] = [];
  rows(config.wires).forEach((wire, idx) => {
    const art = norm(wire.art), name = norm(wire.name);
    const hit = components.find((c) => art && norm(c.art) === art) || components.find((c) => name && norm(c.name) === name)
      || components.find((c) => art && norm(c.name) === art);
    if (!hit) missing.push(text(wire.art) || text(wire.name));
    // «Взять марку из БД»: карта держит марку справочника вместо наименования состава — строка состава та же (по артикулу).
    else if (hit.art && text(wire.name) && norm(wire.name) !== norm(hit.name) && isReferenceMark(D, wire.name)) compMarks[compMarkKey(hit.art)] = text(wire.name);
    used.set(hit?.id || "", (used.get(hit?.id || "") || 0) + 1);
    const colors = Array.isArray(wire.coreColors) ? wire.coreColors.map(text) : null;
    wires.push({ idx, compId: hit?.id || "", length: Number(wire.length) || 0, qty: Number(wire.qty) || 1,
      ...(Number(wire.cores) > 1 ? { cores: Number(wire.cores) } : {}), ...(colors ? { coreColors: colors } : {}) });
  });
  return { wires, missing, compMarks };
}

const EP_OP = /^(prsTerm|insTerm|solderConn)([AB])(\d+)$/;

/** Разъёмы и терминалы — по операциям концов (`prsTermA1`, `insTermB2`, `solderConnA3`): номер в ключе — порядок на стороне. */
function endpointsFromConfig(components: Comp[], config: Row, wires: WireEntry[]): { endpoints: Endpoint[]; missing: string[] } {
  const missing = new Set<string>();
  const byArt = (art: unknown) => {
    const key = norm(art);
    return key ? components.find((c) => norm(c.art) === key) || components.find((c) => norm(c.name) === key) : undefined;
  };
  const cfgWires = rows(config.wires);
  const found = new Map<string, Endpoint>();
  for (const op of rows(config.ops)) {
    const m = EP_OP.exec(text(op.opKey));
    if (!m || !isRow(op.ep)) continue;
    const side = m[2] as Side, ord = Number(m[3]);
    const key = `${side}${ord}`;
    const ep = op.ep;
    const prev = found.get(key);
    // Провод операции — строка «Кабели» с тем же артикулом и длиной (одинаковые — по порядку, каждая один раз).
    const taken = new Set<number>();
    const wireIdxs = rows(op.wires).flatMap((w) => {
      const fits = (c: Row, i: number) => !taken.has(i) && norm(c.art) === norm(w.art) && norm(c.name) === norm(w.name);
      let pos = cfgWires.findIndex((c, i) => fits(c, i) && Number(c.length) === Number(w.length));
      if (pos < 0) pos = cfgWires.findIndex(fits);
      if (pos < 0 || !wires[pos]) return [];
      taken.add(pos);
      return [wires[pos].idx];
    });
    const solder = m[1] === "solderConn" || !!ep.sdrTmpl;
    // Разъём или терминал, которого уже нет в составе, — пункт «не восстановлено», не молча пропавший конец.
    if (text(ep.connArt) && !byArt(ep.connArt)) missing.add(`разъёма «${text(ep.connArt)}» нет в составе`);
    if (text(ep.termArt) && !byArt(ep.termArt)) missing.add(`терминала «${text(ep.termArt)}» нет в составе`);
    // Зачистка под пайку — как в резке выданной сборки (у старых карт она не в `strip` сборки, а только в резке).
    const cutStrip = rows(config.ops).filter((o) => /^cutWire/.test(text(o.type)) && isRow(o.strip)).map((o) => o.strip as Row)
      .map((st) => text(side === "A" ? st.lenA : st.lenB)).find(Boolean) || "";
    const next: Endpoint = {
      id: `${side.toLowerCase()}${ord}`, side, connId: byArt(ep.connArt)?.id || "", method: solder ? "solder" : "crimp", methodAuto: false,
      sdrTmpl: ep.sdrTmpl ? text(ep.sdrTmpl) : null, termId: byArt(ep.termArt)?.id || "", termAuto: false,
      wireIdxs: [...new Set([...(prev?.wireIdxs || []), ...wireIdxs])], otp: false, double: ep.double === true, label: text(ep.label),
      solderStrip: solder ? cutStrip : "", tutLen: "", ...(ep.fold === true ? { fold: true } : {}),
      ...(Number(ep.perTerm) > 2 ? { perTerm: Number(ep.perTerm) } : {}),
      ...(Array.isArray(ep.doublePins) ? { doublePins: ep.doublePins.map(Number) } : {}),
    };
    found.set(key, prev ? { ...next, connId: prev.connId || next.connId, termId: prev.termId || next.termId,
      method: prev.method === "solder" ? "solder" : next.method, sdrTmpl: prev.sdrTmpl ?? next.sdrTmpl } : next);
  }
  const order = (e: Endpoint) => (e.side === "A" ? 0 : 1000) + Number(e.id.slice(1));
  return { endpoints: [...found.values()].sort((a, b) => order(a) - order(b)), missing: [...missing] };
}

/** Пары и группы свивки: `config.twist.pairs` — позиции кабелей. */
const twistRows = (pairs: unknown): TwistRow[] => (Array.isArray(pairs) ? pairs : []).filter(Array.isArray)
  .filter((group: unknown[]) => group.length >= 2)
  .map((group: unknown[]) => ({ a: String(group[0]), b: String(group[1]), ...(group.length > 2 ? { more: group.slice(2).map(String) } : {}) }));

const positions = (list: unknown, count: number): number[] | null => {
  const idx = (Array.isArray(list) ? list : []).map(Number).filter((n) => Number.isInteger(n) && n >= 0);
  return idx.length === count && idx.every((n, i) => n === i) ? null : idx;
};

/** Начальная форма «Межплатной» / «Сложной сборки» по сборке. */
function seedFromConfig(D: GenData, config: Row): { S: GenState; missing: string[]; gone: string[] } {
  const tab = savedComplex(config) ? "complex" : "inter";
  const seed = switchGenTab(initState(D), tab);
  const { wires, missing, compMarks } = wiresFromConfig(D, config);
  const { endpoints, missing: gone } = endpointsFromConfig(D.components, config, wires);
  const active = wires.filter((w) => w.compId).length;
  const twist = isRow(config.twist) ? config.twist : {};
  const tin = isRow(config.tin) ? config.tin : {};
  const strip = isRow(config.strip) ? config.strip : {};
  const ops = rows(config.ops);
  const firstCrimp = (side: Side) => endpoints.find((e) => e.side === side && e.method === "crimp");
  const withStrip = endpoints.map((e) => {
    const lenKey = e.side === "A" ? "lenA" : "lenB", on = e.side === "A" ? strip.a === true : strip.b === true;
    return e === firstCrimp(e.side) && on && text(strip[lenKey]) ? { ...e, otp: true, stripLen: text(strip[lenKey]) } : e;
  });
  const selectedTemplates: Record<string, string> = {}, times: GenState["times"] = {};
  for (const op of ops) {
    const key = text(op.opKey), tmpl = text(op.templateId);
    if (!key || !tmpl) continue;
    selectedTemplates[key] = tmpl;
    times[key] = { tmpl, tPrep: text(op.tPrep), tOp: text(op.tOp), tMachine: text(op.tMachine) };
  }
  const has = (pred: (op: Row) => boolean) => ops.some(pred);
  const saved = isRow(config.wireMarks) ? wireMarksFromDefaults(config.wireMarks as unknown as WireMarkDefaults) : undefined;
  const compOf = (art: unknown) => {
    const key = norm(art);
    return key ? D.components.find((c) => norm(c.art) === key) || D.components.find((c) => norm(c.name) === key) : undefined;
  };
  // Лента и оплётка ствола: слои — по операциям insWrap / insWrap2…; оплётка ветвей — по braidA1…, отрезок ветви — её длина.
  const slots = seed.wrap.slots.map((slot) => ({ ...slot, mat: "" }));
  const wrapOps = ops.filter((o) => o.type === "insWrap");
  // Слои ствола — первыми (у них своё место), оплётка ветвей — в свободный слой.
  for (const op of [...wrapOps.filter((o) => /^insWrap/.test(text(o.opKey))), ...wrapOps.filter((o) => !/^insWrap/.test(text(o.opKey)))]) {
    const trunk = /^insWrap(\d?)$/.exec(text(op.opKey)), branch = /^braid([AB])(\d+)(\d*)$/.exec(text(op.opKey));
    const comp = compOf(op.wrapArt);
    if (!comp || (!trunk && !branch)) continue;
    const at = trunk ? WRAP_SLOTS_.indexOf(trunk[1]) : slots.findIndex((s) => s.mat === comp.id && s.kind === "braid") >= 0
      ? slots.findIndex((s) => s.mat === comp.id && s.kind === "braid") : slots.findIndex((s) => !s.mat);
    if (at < 0 || at >= slots.length) continue;
    const fix = parseWrapFix(text(op.wrapFix));
    if (trunk) slots[at] = { mat: comp.id, kind: op.wrapKind && op.wrapKind !== "tape" ? "braid" : "tape", len: text(op.wrapLen), ...fix };
    else if (slots[at].mat !== comp.id) slots[at] = { mat: comp.id, kind: "braid", len: text(op.wrapLen) };
  }
  const braidOf = (e: Endpoint) => ops.find((op) => new RegExp(`^braid${e.side}${e.id.slice(1)}$`).test(text(op.opKey)));
  const shrinkOf = (e: Endpoint) => ops.find((op) => op.opKey === `onTubes${e.side}${e.id.slice(1)}`);
  const dressed = withStrip.map((e) => {
    const braid = braidOf(e), tube = shrinkOf(e);
    return { ...e, ...(braid ? { braidLen: text(braid.wrapLen) } : {}), ...(tube ? { shrinkOn: true, shrinkMat: compOf(tube.tutArt)?.id || "" } : {}) };
  });
  const splTube = ops.find((op) => /^insSpl\d*$/.test(text(op.opKey)));
  const spliceOp = ops.find((op) => op.type === "splice");
  const sleeve = spliceOp ? rows(spliceOp.sleeves).map((s) => compOf(s.art)).find(Boolean) : undefined;
  // Метки на разъёмах (надевание onMark…, печать cutMark) — строки меток формы, как у меток по КД.
  const tubeMarks = ops.filter((op) => /^onMark[AB]\d+$/.test(text(op.opKey)) || op.opKey === "printMarks").flatMap((op) => rows(op.marks));
  const markConfig = markRowsFromConfig(config).length || !tubeMarks.length ? config : { ...config, ops: [{ type: "insMark", marks: tubeMarks }] };
  let S: GenState = {
    ...seed, tab, ...(Object.keys(compMarks).length ? { compMarks } : {}), wires: wires.length ? wires : seed.wires, nextWireIdx: Math.max(wires.length, 1),
    endpoints: dressed, nextEndpointId: dressed.length + 1,
    branches: [], splices: [], tails: [], advancedLength: true, drawingLength: 0, sharedLengthText: "", lenFromCalc: false,
    twist: { ...seed.twist, enabled: twist.enabled === true, mode: twist.mode === "all" ? "all" : "pairs", pairs: twistRows(twist.pairs),
      wires: positions(twist.wireIndices, active), pitch: text(twist.pitch), dia: text(twist.wireDia), diaManual: !!text(twist.wireDia) },
    tin: { enabled: tin.enabled === true, wires: positions(tin.wireIndices, active), stripLen: text(tin.stripLen) },
    spl: { ...seed.spl, enabled: !!spliceOp, method: splMethodFromConfig(config) ?? seed.spl.method,
      tutMat: splTube ? compOf(splTube.tutArt || rows(splTube.shrinkMaterials)[0]?.art)?.id || "" : seed.spl.tutMat, tut: splTube ? seed.spl.tut : "",
      ...(sleeve ? { sleeves: { [SPLICE_REST_]: sleeve.id } } : {}) },
    hs: { ...seed.hs, enabled: seed.hs.enabled && has((op) => /^(?:ins|heat|cut)Hs/.test(text(op.opKey))) },
    wrap: { enabled: slots.some((s) => s.mat), slots },
    seal: { ...seed.seal, enabled: has((op) => op.type === "seal") },
    cap: { ...seed.cap, enabled: has((op) => op.type === "endCap") },
    selectedTemplates, manualTemplates: [], times,
    ...(saved ? { wireMarks: saved } : {}),
  };
  S = withOtkFromConfig({ ...restorePinout(D, seedMarks(S, markConfig), config), opOrder: opOrderFromConfig(config) }, config);
  // Цвета жил — как записаны в сборке (распиновка приводит названия к палитре: «черный» → «чёрный»).
  S = { ...S, wires: S.wires.map((w) => {
    const saved = wires.find((x) => x.idx === w.idx)?.coreColors;
    return saved ? { ...w, coreColors: saved } : w;
  }) };
  return { S, missing, gone };
}

/** «фиксация 8 точек с шагом 50 мм» / «спиралью по участкам 40 + 40 + 140 мм» → поля слоя (wrapFixText наоборот). */
function parseWrapFix(fix: string): Partial<GenState["wrap"]["slots"][number]> {
  if (/^фиксация/.test(fix)) {
    const points = /фиксация (\d+)/.exec(fix)?.[1] || "", step = /с шагом ([\d.,]+) мм/.exec(fix)?.[1] || "";
    return { fix: "spots", points, step };
  }
  if (/^спиралью/.test(fix)) return { fix: "spiral", segs: (/по участкам (.+) мм/.exec(fix)?.[1] || "").split(" + ").join(", ") };
  return {};
}

/** Длины отрезков трубок одного артикула из резки трубок (`cutTubes`): кандидаты для длин, которых сборка не хранит. */
function tubeLens(config: Row, art: string): string[] {
  const parts = rows(config.ops).filter((op) => op.type === "cutTut").flatMap((op) => rows(op.tutParts));
  return [...new Set(parts.filter((p) => norm(p.art) === norm(art)).map((p) => text(p.len)))];
}

const artOf = (D: GenData, id: string) => { const c = D.components.find((x) => x.id === id); return c ? c.art || c.name : ""; };

/** Переключатели, от которых зависит набор операций: каждый проверяется по сборке (подгонка ниже). */
function toggles(D: GenData, S: GenState, config: Row): Array<(S: GenState) => GenState> {
  const flip = <K extends "hs" | "wrap" | "seal" | "cap" | "freeStrip" | "spl">(key: K) => (s: GenState) => ({ ...s, [key]: { ...s[key], enabled: !s[key].enabled } });
  const list: Array<(S: GenState) => GenState> = [
    flip("hs"), flip("wrap"), flip("seal"), flip("cap"), flip("freeStrip"), flip("spl"),
    (s) => ({ ...s, mark: !s.mark }), (s) => ({ ...s, rotor: !s.rotor }), (s) => ({ ...s, crimpCut: !s.crimpCut, crimpCutManual: true }),
    (s) => ({ ...s, tailTin: { strip: s.tailTin?.strip ?? "", enabled: !s.tailTin?.enabled } }),
  ];
  S.endpoints.forEach((ep) => {
    const patch = (fn: (e: Endpoint) => Endpoint) => (s: GenState) => ({ ...s, endpoints: s.endpoints.map((e) => (e.id === ep.id ? fn(e) : e)) });
    list.push(patch((e) => ({ ...e, otp: !e.otp })), patch((e) => ({ ...e, tutOff: !e.tutOff })), patch((e) => ({ ...e, shrinkOn: !e.shrinkOn })),
      patch((e) => ({ ...e, housingOn: !e.housingOn })), patch((e) => ({ ...e, wireIdxs: e.wireIdxs.length ? [] : S.wires.filter((w) => w.compId).map((w) => w.idx) })));
    // Длина трубки поверх разъёма в сборке не хранится — только отрезки резки трубок её артикула.
    const tube = ep.shrinkOn && ep.shrinkMat ? artOf(D, ep.shrinkMat) : "";
    if (tube) tubeLens(config, tube).forEach((len) => list.push(patch((e) => ({ ...e, shrinkLen: len }))));
  });
  // Трубка на пайке разъёма: её длина в сборке — только отрезком резки трубок (все длины резки — кандидаты, для всех концов разом).
  const solderEnds = S.endpoints.filter((e) => e.method === "solder");
  const cutLens = [...new Set(rows(config.ops).filter((op) => op.type === "cutTut").flatMap((op) => rows(op.tutParts)).map((p) => text(p.len)).filter(Boolean))];
  if (solderEnds.length) cutLens.forEach((len) => list.push((s) => ({ ...s, endpoints: s.endpoints.map((e) => (e.method === "solder" ? { ...e, tutLen: len } : e)) })));
  // Все трубки поверх разъёмов одной длины — частый случай (отрезки резки иначе не делятся по разъёмам).
  const shrunk = S.endpoints.filter((e) => e.shrinkOn && e.shrinkMat);
  new Set(shrunk.flatMap((e) => tubeLens(config, artOf(D, e.shrinkMat!)))).forEach((len) =>
    list.push((s) => ({ ...s, endpoints: s.endpoints.map((e) => (e.shrinkOn && e.shrinkMat ? { ...e, shrinkLen: len } : e)) })));
  // «Термоусадка на жгут»: длина и число отрезков строки — по резке трубок её артикула.
  S.hs.rows.forEach((row, i) => {
    const art = artOf(D, row.compId);
    const parts = rows(config.ops).filter((op) => op.type === "cutTut").flatMap((op) => rows(op.tutParts)).filter((p) => art && norm(p.art) === norm(art));
    parts.forEach((p) => list.push((s) => ({ ...s, hs: { ...s.hs, manual: true, rows: s.hs.rows.map((r, k) => (k === i ? { ...r, len: text(p.len), cnt: text(p.count), auto: false } : r)) } })));
  });
  // Ручные строки «Термоусадки на жгут»: трубки операции «Надеть трубки … на жгут» — отрезками их резки.
  const onTrunk = rows(config.ops).find((op) => op.opKey === "insSleeves" && op.harness === true);
  const trunkArts = onTrunk ? [...new Set(rows(onTrunk.shrinkMaterials).map((m) => text(m.art)))] : [];
  const cutParts = rows(config.ops).filter((op) => op.type === "cutTut").flatMap((op) => rows(op.tutParts));
  const hsRow = (art: string, p: Row) => ({ compId: D.components.find((c) => norm(c.art || c.name) === norm(art))?.id || "", len: text(p.len), cnt: text(p.count), auto: false });
  if (trunkArts.length === 1) {
    cutParts.filter((p) => norm(p.art) === norm(trunkArts[0])).forEach((p) =>
      list.push((s) => ({ ...s, hs: { enabled: true, manual: true, rows: [hsRow(trunkArts[0], p)] } })));
  } else if (trunkArts.length > 1) {
    list.push((s) => ({ ...s, hs: { enabled: true, manual: true, rows: trunkArts.flatMap((art) => {
      const p = cutParts.filter((x) => norm(x.art) === norm(art)).at(-1);
      return p ? [hsRow(art, p)] : [];
    }) } }));
  }
  const splArt = S.spl.tutMat ? artOf(D, S.spl.tutMat) : "";
  if (splArt) tubeLens(config, splArt).forEach((len) => list.push((s) => ({ ...s, spl: { ...s.spl, tut: len } })));
  return list;
}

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

/** Подгонка: переключатель остаётся там, где построенная сборка ближе к сохранённой; длины — по резу. Работа ограничена
 *  бюджетом (построений и времени): что не успело подогнаться, остаётся в списке «не восстановлено». */
function fit(D: GenData, S0: GenState, target: Row, budget: Budget): GenState {
  let S = fitLengths(D, S0, target, budget);
  let best = score(D, S, target, budget);
  for (let pass = 0; pass < 3 && best > 0 && !over(budget); pass++) {
    let improved = false;
    for (const change of toggles(D, S, target)) {
      if (over(budget)) break;
      const tried = fitLengths(D, change(S), target, budget);
      const n = score(D, tried, target, budget);
      if (n < best) { S = tried; best = n; improved = true; if (!best) break; }
    }
    if (!improved) break;
  }
  // Карта, которую генератор подобрал бы по-другому, — выбор технолога в выданной сборке: закрепляется вручную.
  const built = formConfig(D, S);
  if (built) {
    const now = new Map(rows(built.ops).map((op) => [text(op.opKey), text(op.templateId)]));
    const fixed = rows(target.ops).filter((op) => now.has(text(op.opKey)) && now.get(text(op.opKey)) !== text(op.templateId)).map((op) => text(op.opKey));
    if (fixed.length) {
      const tried = { ...S, manualTemplates: [...new Set([...S.manualTemplates, ...fixed])] };
      if (score(D, tried, target) < score(D, S, target)) S = tried;
    }
  }
  return S;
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
export const FIT_STOPPED = "подбор формы остановлен по времени — оставшиеся расхождения ниже";

/**
 * Форма из сборки выданной карты без снимка: «Межплатная», «Сложная сборка», «Доработка». Коакс и «Ручная сборка»
 * восстанавливаются своими путями (restoreCoaxFromConfig, manualFromConfig) — здесь только сверка (restoreCheck).
 */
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

export function stateFromConfig(D: GenData, config: unknown, limits: { builds?: number; ms?: number } = {}): ConfigRestore | null {
  if (!restorable(config) || !isRow(config)) return null;
  const target = comparableConfig(config);
  if (config.mode === "rework") {
    const S = rulesFromConfig(withOtkFromConfig(reworkFromConfig(D, config), config), config);
    return { S, lost: restoreLosses(formConfig(D, S), target) };
  }
  const { S: seeded0, missing, gone: parts } = seedFromConfig(D, config);
  // Версия правил генератора — из самой сборки (1462): карта без снимка формы (пакетная) открывается по своим правилам.
  const seeded = rulesFromConfig(seeded0, config);
  const budget = newBudget(limits.builds ?? FIT_BUILDS, limits.ms ?? FIT_MS);
  const S = fit(D, seeded, target, budget);
  const lost = restoreLosses(formConfig(D, S), target);
  const gone = [...missing.map((art) => `кабеля «${art}» нет в составе`), ...parts];
  // «кабель N «…» не найден в составе» — тот же пункт, что «кабеля «…» нет в составе».
  const known = (line: string) => missing.some((art) => line.endsWith(`«${art}» не найден в составе`));
  return { S, lost: [...gone, ...(budget.spent && lost.length ? [FIT_STOPPED] : []), ...lost.filter((line) => !known(line))] };
}

/** Строка о восстановлении на «Исходных данных»: короткий список — в тексте, длинный — раскрывающимся списком ниже. */
export type RestoreNote = { text: string; items: string[]; warn: boolean };
export const NOTE_INLINE = 6;

export function restoreNote(lost: string[], edited = false): RestoreNote {
  const head = edited ? "Форма восстановлена из выданной ЭТК и изменена" : "Форма восстановлена из выданной ЭТК";
  if (!lost.length) {
    return { text: edited ? `${head}. Что изменится в ЭТК — вместе с данными справочников и нормами — покажет „Проверка“.`
      : `${head}: параметры формы совпадают. Данные справочников и нормы сверит „Проверка“.`, items: [], warn: false };
  }
  const what = edited ? "при открытии не восстановлено" : "не восстановлено";
  if (lost.length <= NOTE_INLINE) return { text: `${head}; ${what}: ${lost.join("; ")} — проверьте перед выпуском.`, items: [], warn: true };
  const n = lost.length, d = n % 10, dd = n % 100;
  const word = d === 1 && dd !== 11 ? "пункт" : d >= 2 && d <= 4 && (dd < 12 || dd > 14) ? "пункта" : "пунктов";
  return { text: `${head}; ${what} — ${n} ${word} (список ниже), проверьте перед выпуском.`, items: lost, warn: true };
}

/** Сверка формы, восстановленной другим путём (коакс, ручная сборка), с сохранённой сборкой. */
export function restoreCheck(built: Row | null, config: unknown): string[] {
  return restoreLosses(built ? comparableConfig(built) : null, comparableConfig(config));
}
