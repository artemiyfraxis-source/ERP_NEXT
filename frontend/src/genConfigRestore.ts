import { pinoutRecord, restorePinout } from "./pinoutCheck";
import {
  SPLICE_REST_, WRAP_SLOTS_, emptyRework, initState, makeGen, opOrderFromConfig, savedComplex, withOtkFromConfig, splMethodFromConfig, switchGenTab, type Comp, type Endpoint, type GenData, type GenState, type Side, type WireEntry,
} from "./tcGenLogic";
import { markRowsFromConfig, seedMarks } from "./tcGenMarks";
import { wireMarksFromDefaults, type WireMarkDefaults } from "./tcGenWireMarks";
import type { TwistRow } from "./twistGroups";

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

/** Ключи, которых сервер не сравнивает (etk_derive.comparable_document) или которые форма шлёт отдельно от сборки. */
const SKIP_KEYS = new Set(["gen_state", "kitNotInOperations"]);

const ENRICHED_OP_KEYS = ["terminalNorm", "terminalNormB", "markKit", "linearTiming", "shrinkRequirements"];
const ENRICHED_COAX_KEYS = ["crimpHex", "contactDepth", "d1", "d2", "d3"];

/** Сборка, какой её прислал генератор: без того, что дописал сервер из справочников (etk_inputs_backfill.strip_enriched —
 *  нормы обжима, Ø проводов по `refOwned`, времена протяжки; сервер дописывает их заново при каждой сборке). */
function stripEnriched(config: Row): Row {
  const inputs = JSON.parse(JSON.stringify(config)) as Row;
  const owned = inputs.refOwned;
  delete inputs.refOwned;
  rows(inputs.ops).forEach((op) => ENRICHED_OP_KEYS.forEach((key) => { delete op[key]; }));
  const coax = isRow(inputs.coax) ? inputs.coax : null;
  for (const side of ["sideA", "sideB"]) {
    const end = coax?.[side];
    if (isRow(end)) ENRICHED_COAX_KEYS.forEach((key) => { delete end[key]; });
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

const score = (D: GenData, S: GenState, target: Row) => {
  const built = formConfig(D, S);
  return built ? leafDiff(built, target) : Number.MAX_SAFE_INTEGER;
};

/** Насколько форма далека от сохранённой сборки (0 — та же): из двух начальных форм открывается ближняя. */
export const restoreDistance = (D: GenData, S: GenState, config: unknown) => score(D, S, comparableConfig(config));

const CONFIG_LABELS: Record<string, string> = {
  wires: "кабели", twist: "свивка", tin: "лужение", strip: "разделка концов", ops: "операции", route: "схема ПФ", pinout: "распиновка",
  connections: "соединения", caseLinks: "экран на корпус", opOrder: "порядок операций", wireMarks: "маркировка проводов", colorHex: "цвета жил",
  otkControl: "контроль ОТК", bigAssembly: "число разъёмов", assemblyName: "наименование", assemblyIndex: "индекс", partQty: "партия",
  projectNo: "проект", itemId: "изделие", coax: "параметры коаксиальной сборки", rework: "параметры доработки", mode: "вид сборки", tab: "вкладка",
};

/** Что не совпало: «операция «Резка…»: зачистка», «кабель 2 «НВ4 1,5 красный»: длина» — по-русски, коротко. */
export function restoreLosses(built: Row | null, target: Row): string[] {
  if (!built) return ["форма не собирается — проверьте поля"];
  const out: string[] = [];
  for (const key of new Set([...Object.keys(target), ...Object.keys(built)])) {
    if (same(built[key], target[key])) continue;
    if (key === "ops") {
      const left = new Map(rows(target.ops).map((op) => [text(op.opKey), op])), right = new Map(rows(built.ops).map((op) => [text(op.opKey), op]));
      const name = (op: Row) => `«${text(op.label) || text(op.opNum) || text(op.opKey)}»`;
      for (const [opKey, op] of left) {
        const now = right.get(opKey);
        if (!now) { out.push(`операция ${name(op)} не повторяется`); continue; }
        const fields = [...new Set([...Object.keys(op), ...Object.keys(now)])].filter((field) => !same(op[field], now[field]));
        if (fields.length) out.push(`операция ${name(op)}: ${fields.map((f) => OP_FIELDS[f] || f).join(", ")}`);
      }
      for (const [opKey, op] of right) if (!left.has(opKey)) out.push(`лишняя операция ${name(op)}`);
      if (!out.some((line) => line.includes("операция")) && !same(rows(target.ops).map((op) => op.opKey), rows(built.ops).map((op) => op.opKey)))
        out.push("порядок операций");
      continue;
    }
    if (key === "wires") {
      const a = rows(target.wires), b = rows(built.wires);
      a.forEach((wire, i) => {
        const now = b[i];
        const name = `кабель ${i + 1} «${text(wire.art) || text(wire.name)}»`;
        if (!now) out.push(`${name} не найден в составе`);
        else if (!same(wire, now)) out.push(`${name}: ${Object.keys({ ...wire, ...now }).filter((f) => !same(wire[f], now[f])).map((f) => OP_FIELDS[f] || f).join(", ")}`);
      });
      if (b.length > a.length) out.push(`лишних кабелей: ${b.length - a.length}`);
      continue;
    }
    out.push(CONFIG_LABELS[key] || key);
  }
  return out;
}

const OP_FIELDS: Record<string, string> = {
  length: "длина", art: "артикул", name: "наименование", qty: "количество", strip: "зачистка", wires: "провода", ep: "разъём/терминал",
  epB: "разъём/терминал В", templateId: "карта операции", opNum: "код операции", tPrep: "время ПЗ", tOp: "время операции",
  tMachine: "машинное время", label: "название", pins: "контакты", tutArt: "трубка", tutName: "трубка", tutCount: "число трубок",
  marks: "метки", markTexts: "надписи меток", cores: "жилы", coreColors: "цвета жил", shrinkMaterials: "трубки",
};

/** Строки «Кабели» по `config.wires`: строка состава — по артикулу, затем по наименованию; дубли — по порядку. */
function wiresFromConfig(components: Comp[], config: Row): { wires: WireEntry[]; missing: string[] } {
  const used = new Map<string, number>();
  const missing: string[] = [];
  const wires: WireEntry[] = [];
  rows(config.wires).forEach((wire, idx) => {
    const art = norm(wire.art), name = norm(wire.name);
    const hit = components.find((c) => art && norm(c.art) === art) || components.find((c) => name && norm(c.name) === name)
      || components.find((c) => art && norm(c.name) === art);
    if (!hit) missing.push(text(wire.art) || text(wire.name));
    used.set(hit?.id || "", (used.get(hit?.id || "") || 0) + 1);
    const colors = Array.isArray(wire.coreColors) ? wire.coreColors.map(text) : null;
    wires.push({ idx, compId: hit?.id || "", length: Number(wire.length) || 0, qty: Number(wire.qty) || 1,
      ...(Number(wire.cores) > 1 ? { cores: Number(wire.cores) } : {}), ...(colors ? { coreColors: colors } : {}) });
  });
  return { wires, missing };
}

const EP_OP = /^(prsTerm|insTerm|solderConn)([AB])(\d+)$/;

/** Разъёмы и терминалы — по операциям концов (`prsTermA1`, `insTermB2`, `solderConnA3`): номер в ключе — порядок на стороне. */
function endpointsFromConfig(components: Comp[], config: Row, wires: WireEntry[]): Endpoint[] {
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
    const next: Endpoint = {
      id: `${side.toLowerCase()}${ord}`, side, connId: byArt(ep.connArt)?.id || "", method: solder ? "solder" : "crimp", methodAuto: false,
      sdrTmpl: ep.sdrTmpl ? text(ep.sdrTmpl) : null, termId: byArt(ep.termArt)?.id || "", termAuto: false,
      wireIdxs: [...new Set([...(prev?.wireIdxs || []), ...wireIdxs])], otp: false, double: ep.double === true, label: text(ep.label),
      solderStrip: "", tutLen: "", ...(ep.fold === true ? { fold: true } : {}),
      ...(Number(ep.perTerm) > 2 ? { perTerm: Number(ep.perTerm) } : {}),
      ...(Array.isArray(ep.doublePins) ? { doublePins: ep.doublePins.map(Number) } : {}),
    };
    found.set(key, prev ? { ...next, connId: prev.connId || next.connId, termId: prev.termId || next.termId,
      method: prev.method === "solder" ? "solder" : next.method, sdrTmpl: prev.sdrTmpl ?? next.sdrTmpl } : next);
  }
  const order = (e: Endpoint) => (e.side === "A" ? 0 : 1000) + Number(e.id.slice(1));
  return [...found.values()].sort((a, b) => order(a) - order(b));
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
function seedFromConfig(D: GenData, config: Row): { S: GenState; missing: string[] } {
  const tab = savedComplex(config) ? "complex" : "inter";
  const seed = switchGenTab(initState(D), tab);
  const { wires, missing } = wiresFromConfig(D.components, config);
  const endpoints = endpointsFromConfig(D.components, config, wires);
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
    if (trunk) slots[at] = { mat: comp.id, kind: op.wrapKind === "braid" ? "braid" : "tape", len: text(op.wrapLen), ...fix };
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
    ...seed, tab, wires: wires.length ? wires : seed.wires, nextWireIdx: Math.max(wires.length, 1),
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
  return { S, missing };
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
function fitLengths(D: GenData, S: GenState, target: Row): GenState {
  const want = rows(target.wires);
  let next = S;
  for (let pass = 0; pass < 4; pass++) {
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

/** Подгонка: переключатель остаётся там, где построенная сборка ближе к сохранённой; длины — по резу. */
function fit(D: GenData, S0: GenState, target: Row): GenState {
  let S = fitLengths(D, S0, target);
  let best = score(D, S, target);
  for (let pass = 0; pass < 3 && best > 0; pass++) {
    let improved = false;
    for (const change of toggles(D, S, target)) {
      const tried = fitLengths(D, change(S), target);
      const n = score(D, tried, target);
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

/**
 * Форма из сборки выданной карты без снимка: «Межплатная», «Сложная сборка», «Доработка». Коакс и «Ручная сборка»
 * восстанавливаются своими путями (restoreCoaxFromConfig, manualFromConfig) — здесь только сверка (restoreCheck).
 */
export function stateFromConfig(D: GenData, config: unknown): ConfigRestore | null {
  if (!isRow(config) || config.mode === "coax" || config.mode === "manual" || !rows(config.ops).length) return null;
  const target = comparableConfig(config);
  if (config.mode === "rework") {
    const S = withOtkFromConfig(reworkFromConfig(D, config), config);
    return { S, lost: restoreLosses(formConfig(D, S), target) };
  }
  const { S: seeded, missing } = seedFromConfig(D, config);
  const S = fit(D, seeded, target);
  const lost = restoreLosses(formConfig(D, S), target);
  const gone = missing.map((art) => `кабеля «${art}» нет в составе`);
  return { S, lost: [...gone, ...lost.filter((line) => !gone.some((g) => line.includes(g)))] };
}

/** Строка на шаге «Исходные данные» для формы, восстановленной без снимка. */
export function restoreNote(lost: string[]): string {
  if (!lost.length) return "Форма восстановлена из выданной ЭТК: сборка совпадает с выданной.";
  const shown = lost.slice(0, 6).join("; ");
  return `Форма восстановлена из выданной ЭТК; не восстановлено: ${shown}${lost.length > 6 ? `; и ещё ${lost.length - 6}` : ""} — проверьте перед выпуском.`;
}

/** Сверка формы, восстановленной другим путём (коакс, ручная сборка), с сохранённой сборкой. */
export function restoreCheck(built: Row | null, config: unknown): string[] {
  return restoreLosses(built ? comparableConfig(built) : null, comparableConfig(config));
}
