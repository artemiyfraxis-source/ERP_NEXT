// @vitest-environment node
import { expect, it } from "vitest";
import { autoFillPinout } from "./pinoutCheck";
import { addEndpoint, GEN_RULES_GROUPS_, initState, makeGen, switchGenTab, updateEndpoint, type GenData, type GenState } from "./tcGenLogic";


// G4 (17.12): коаксиальный кабель без записи БД.ПРОВ («РК 50-2-11») пайкой в D-sub с двух сторон, оплётки — на контакты.
// Синтетические данные: 6 кабелей, вилки DHS-26M.
function data(): GenData {
  return {
    components: [
      { id: "cab", type: "Кабель", name: "РК 50-2-11", art: "РК 50-2-11", qty: 3 },
      { id: "conn", type: "Соед", name: "DHS-26M", art: "DHS-26M", qty: 2 },
      { id: "tut", type: "ТУТ", name: "ТУТ 2/1мм, черная", art: "ТУТ 2/1мм, черная", qty: 0.12 },
    ],
    assemblyInfo: { "Индекс": "КБ1", "Наименование": "Кабель" },
    templates: [
      { id: "tw", title: "TWST_SHILED | Скрутка экрана", category: "Разделка" },
      { id: "cc", title: "CUT_COAX+2strip | Резка с разделкой коаксиала", category: "Резка" },
      { id: "cw", title: "CUT_WIRE+2strip | Резка с зачисткой", category: "Резка" },
      { id: "sd", title: "SDR_DB | Пайка D-sub", category: "Пайка" },
    ],
    ops: [], terRecords: [], coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [], cableRecords: [],
  };
}
const D = data();
type Op = { type: string; opKey: string; label: string; tmplHint?: string; strip?: Record<string, unknown>; shieldNote?: string; shieldBundle?: unknown };

function state(rules: number | undefined, extra: Record<string, unknown> = {}): GenState {
  let S: GenState = { ...initState(D), rotor: true, wires: [{ idx: 0, compId: "cab", length: 500, qty: 6 }], nextWireIdx: 1 };
  if (rules) S = { ...S, genRules: rules };
  else delete (S as { genRules?: number }).genRules;
  for (const id of S.endpoints.map((e) => e.id)) {
    S = updateEndpoint(D, S, id, { connId: "conn" });
    S = updateEndpoint(D, S, id, { method: "solder", methodAuto: false, solderStrip: "3", label: id === S.endpoints[0].id ? "X1" : "X2", ...extra });
  }
  return autoFillPinout(D, S, Object.fromEntries(S.endpoints.map((e) => [e.id, 6]))).state;
}
const ops = (S: GenState) => makeGen(D, S).getActiveOps() as Op[];
const built = (S: GenState) => (makeGen(D, S).buildConfig() as { ops: Op[] }).ops;

it("before rules 3 the coax is cut as a plain wire — saved cards keep their operations", () => {
  for (const rules of [undefined, 2]) {
    const S = state(rules);
    expect(makeGen(D, S).isJacketedCable_(S.wires[0])).toBe(false);
    const cut = ops(S).find((op) => op.opKey === "cutWire")!;
    expect(cut.tmplHint).toBe("CUT_WIRE+2strip");
    expect(ops(S).some((op) => op.tmplHint === "TWST_SHILED")).toBe(false);
  }
});

it("rules 3: coax is a screened jacketed cable — rotor programme jacket / braid / dielectric, no defaults invented", () => {
  expect(GEN_RULES_GROUPS_).toBe(3); // G4 — правила 3; последняя версия (4) — длинная трубка
  const S = state(3);
  const gen = makeGen(D, S);
  expect(gen.isJacketedCable_(S.wires[0])).toBe(true);
  expect(gen.wireScreened_(S.wires[0])).toBe(true);
  const cut = ops(S).find((op) => op.opKey === "cutWire")!;
  expect(cut.tmplHint).toBe("CUT_COAX+2strip");
  // Оболочки и оплётки на форме нет — «?», а не 20 мм по умолчанию; диэлектрик — «Зачистка» разъёма.
  expect(cut.label).toContain("оболочка ? мм, оплётка ? мм, диэлектрик 3 мм");
  expect(cut.strip).toEqual({ a: true, lenA: "", b: true, lenB: "", braidA: "", coreA: "3", braidB: "", coreB: "3" });
  // Диэлектрик снимает ротор — своей «Зачистки жил» у разъёма нет.
  expect(ops(S).some((op) => op.opKey.startsWith("stripCores"))).toBe(false);
  const sized = state(3, { jacket: "15", shieldStrip: "8" });
  const cut2 = ops(sized).find((op) => op.opKey === "cutWire")!;
  expect(cut2.label).toContain("оболочка 15 мм, оплётка 8 мм, диэлектрик 3 мм");
  expect(cut2.strip).toMatchObject({ lenA: "15", braidA: "8", coreA: "3", lenB: "15", braidB: "8", coreB: "3" });
});

it("rules 3 without braid contacts: braids twisted and insulated as before, no shieldBundle", () => {
  const S = state(3);
  const shield = ops(S).filter((op) => op.tmplHint === "TWST_SHILED");
  expect(shield.map((op) => op.label)).toEqual(["Скрутка и изоляция экрана X1 — 6 шт", "Скрутка и изоляция экрана X2 — 6 шт"]);
  expect(built(S).some((op) => op.shieldBundle)).toBe(false);
  expect(makeGen(D, S).shieldMethodOpen_()).toEqual([]);
});

it("braids to contacts: list per side, the method goes to the builder; «не задано» stays open", () => {
  const open = state(3, { shieldContacts: "1, 13, 26, 13" });
  const shield = ops(open).filter((op) => op.tmplHint === "TWST_SHILED");
  expect(shield.map((op) => op.label)).toEqual([
    "Оплётки на контакты X1: 1, 13, 26 (способ не задан) — 6 шт", "Оплётки на контакты X2: 1, 13, 26 (способ не задан) — 6 шт"]);
  expect(shield[0].shieldNote).toBe("на контакты 1, 13, 26 (по 2 на контакт): не задано");
  const solder = built(open).filter((op) => op.type === "solderConn");
  expect(solder.map((op) => op.shieldBundle)).toEqual([{ contacts: [1, 13, 26], method: "не задано" }, { contacts: [1, 13, 26], method: "не задано" }]);
  expect(makeGen(D, open).shieldMethodOpen_().map((ep) => ep.label)).toEqual(["X1", "X2"]);

  const twist = state(3, { shieldContacts: "1, 13, 26", shieldMethod: "twist" });
  expect(ops(twist).filter((op) => op.tmplHint === "TWST_SHILED").map((op) => op.label)[0]).toBe("Скрутка оплёток в вывод на контакты X1: 1, 13, 26 — 6 шт");
  expect(built(twist).find((op) => op.type === "solderConn")!.shieldBundle).toEqual({ contacts: [1, 13, 26], method: "свить в вывод и паять в чашку" });
  expect(makeGen(D, twist).shieldMethodOpen_()).toEqual([]);

  const jumper = state(3, { shieldContacts: "1-2", shieldMethod: "jumper" });
  expect(ops(jumper).filter((op) => op.tmplHint === "TWST_SHILED")[0].label).toBe("Оплётки на контакты X1: 1, 2 (перемычкой) — 6 шт");
  expect(built(jumper).find((op) => op.type === "solderConn")!.shieldBundle).toEqual({ contacts: [1, 2], method: "перемычкой" });
});

it("rules 2 ignore the braid contacts saved on the form", () => {
  const S = state(2, { shieldContacts: "1, 13, 26", shieldMethod: "twist" });
  expect(built(S).some((op) => op.shieldBundle)).toBe(false);
  expect(makeGen(D, S).shieldMethodOpen_()).toEqual([]);
});

it("rules 3 in «Межплатная»: the hood row of the kit goes to the D-sub housing op (DS1045 to DHS-78M), not «вне операций»", () => {
  const hood = { ...D, components: [...D.components, { id: "hood", type: "Корпус", name: "DS1045-26PA1", art: "DS1045-26PA1", qty: 2 }] };
  const at = (rules: number | undefined) => {
    let S: GenState = { ...initState(hood), rotor: true, wires: [{ idx: 0, compId: "cab", length: 500, qty: 6 }], nextWireIdx: 1 };
    if (rules) S = { ...S, genRules: rules };
    for (const id of S.endpoints.map((e) => e.id)) {
      S = updateEndpoint(hood, S, id, { connId: "conn" });
      S = updateEndpoint(hood, S, id, { method: "solder", methodAuto: false, solderStrip: "3" });
    }
    S = autoFillPinout(hood, S, Object.fromEntries(S.endpoints.map((e) => [e.id, 6]))).state;
    return makeGen(hood, S);
  };
  const housing = (gen: ReturnType<typeof makeGen>) => (gen.buildConfig() as { ops: Array<{ type: string; housingParts?: Array<{ art: string }> }> }).ops
    .filter((op) => op.type === "insHousing").map((op) => (op.housingParts || []).map((p) => p.art).join(","));
  expect(housing(at(3))).toEqual(["DS1045-26PA1", "DS1045-26PA1"]);
  expect(at(3).validate().unusedOther || []).toEqual([]);
  // Карта версии 2 — как раньше: кожуха в операциях нет.
  expect(housing(at(2))).toEqual(["", ""]);
});

it("rules 3: a D-Sub HD by its series (DS1035-78M) solders by SDR_DH with the D-Sub hood card; labels go to the sheet", () => {
  const hd = { ...D, components: [{ ...D.components[0] }, { id: "conn", type: "Соед", name: "DS1035-78M", art: "DS1035-78M", qty: 2 },
    { id: "hood", type: "Корпус", name: "DS1045-50PA1", art: "DS1045-50PA1", qty: 2 }] };
  const at = (rules: number | undefined) => {
    let S: GenState = { ...initState(hd), rotor: true, wires: [{ idx: 0, compId: "cab", length: 500, qty: 6 }], nextWireIdx: 1 };
    if (rules) S = { ...S, genRules: rules };
    for (const id of S.endpoints.map((e) => e.id)) {
      S = updateEndpoint(hd, S, id, { connId: "conn" });
      S = updateEndpoint(hd, S, id, { method: "solder", methodAuto: false, solderStrip: "3", label: id === S.endpoints[0].id ? "X1" : "X2" });
    }
    return makeGen(hd, autoFillPinout(hd, S, Object.fromEntries(S.endpoints.map((e) => [e.id, 6]))).state);
  };
  const v3 = at(3), v2 = at(2);
  const solder = (g: ReturnType<typeof makeGen>) => g.getActiveOps().filter((op) => op.type === "solderConn").map((op) => op.tmplHint);
  expect(solder(v3)).toEqual(["SDR_DH", "SDR_DH"]);
  expect(solder(v2)).toEqual([undefined, undefined]);
  const housing = v3.getActiveOps().filter((op) => op.type === "insHousing");
  expect(housing.map((op) => [op.tmplHint, op.label])).toEqual([
    ["INS_housing_DB/DH/СНП", "Сборка корпуса после пайки X1 — DS1035-78M, DS1045-50PA1"],
    ["INS_housing_DB/DH/СНП", "Сборка корпуса после пайки X2 — DS1035-78M, DS1045-50PA1"]]);
  // Кожух D-Sub — две половины: до пайки его не надевают (своей операции «Надеть детали корпуса» нет).
  expect(v3.getActiveOps().some((op) => op.opKey === "insSleeves")).toBe(false);
  // Лист ЭТК берёт названия генератора только у карт правил 3 «Межплатной»; версия 2 — без них, как раньше.
  const labels = (g: ReturnType<typeof makeGen>) => (g.buildConfig() as { ops: Array<{ label?: string }> }).ops.map((op) => op.label);
  expect(labels(v3).every(Boolean)).toBe(true);
  // Рисунок «Надеть детали корпуса» берёт из сборки, что и на какой конец надето (только правила 3).
  const sleeves = (g: ReturnType<typeof makeGen>) => (g.buildConfig() as { ops: Array<{ opKey: string; housingOn?: unknown }> }).ops.find((op) => op.opKey === "insSleeves")?.housingOn;
  expect(sleeves(v3)).toBeUndefined();
  expect(sleeves(v2)).toBeUndefined();
  expect(labels(v2).some(Boolean)).toBe(false);
});

/** Форма «Межплатной» по правилам `rules`: кабели `wires`, концы А и В — свой разъём, способ монтажа и поля. */
function form(d: GenData, rules: number | undefined, wires: Array<{ idx: number; compId: string; length: number; qty: number }>,
  ends: { A: Record<string, unknown>; B: Record<string, unknown> }, extra: Partial<GenState> = {}): GenState {
  let S: GenState = { ...initState(d), tab: "inter", rotor: true, wires, nextWireIdx: wires.length, ...extra };
  if (rules) S = { ...S, genRules: rules }; else delete (S as { genRules?: number }).genRules;
  for (const ep of S.endpoints) {
    const own = ep.side === "A" ? ends.A : ends.B;
    S = updateEndpoint(d, S, ep.id, { connId: String(own.connId) });
    const { connId: _conn, ...rest } = own;
    S = updateEndpoint(d, S, ep.id, { methodAuto: false, label: ep.side === "A" ? "X1" : "X2", ...rest });
  }
  return S;
}
const RF = { id: "sma", type: "Соед", name: "SMA-J обжимной", art: "SMA-J-RG316", qty: 2 };

it("review 1: coax with crimped RF connectors on both ends is cut as before — no jacket strip, no screen twist", () => {
  const d = { ...D, components: [D.components[0], RF] };
  const S = form(d, 3, [{ idx: 0, compId: "cab", length: 500, qty: 2 }], { A: { connId: "sma", method: "crimp" }, B: { connId: "sma", method: "crimp" } });
  const gen = makeGen(d, S);
  expect(gen.isJacketedCable_(S.wires[0])).toBe(false);
  const keys = gen.getActiveOps().map((op) => op.opKey);
  expect(keys.some((key) => /^(stripCable|shield|stripCores)/.test(key))).toBe(false);
  const old = makeGen(d, { ...S, genRules: 2 }).buildConfig();
  expect((gen.buildConfig() as { ops: Array<Record<string, unknown>> }).ops.map(({ label: _label, ...rest }) => rest)).toEqual((old as { ops: unknown[] }).ops);
});

it("review 1: coax soldered on one end, crimped RF on the other — the coax path only at the soldered end", () => {
  const d = { ...D, components: [...D.components, RF] };
  const S = form(d, 3, [{ idx: 0, compId: "cab", length: 500, qty: 6 }], { A: { connId: "conn", method: "solder", solderStrip: "3" }, B: { connId: "sma", method: "crimp" } });
  const ops = makeGen(d, S).getActiveOps();
  const cut = ops.find((op) => op.opKey === "cutWire")!;
  expect(cut.tmplHint).toBe("CUT_COAX+1strip");
  expect(cut.strip).toEqual({ a: true, lenA: "", b: false, lenB: "", braidA: "", coreA: "3" });
  expect(ops.filter((op) => op.tmplHint === "TWST_SHILED").map((op) => op.side)).toEqual(["A"]);
  expect(ops.some((op) => /Разделка кабеля под обжим/.test(op.label))).toBe(false);
});

it("review 2: one connector with coax and a screened multi-core cable — each by its own rule, nothing invented for the coax", () => {
  const d = { ...D, components: [...D.components, { id: "mc", type: "Кабель", name: "Кабель 4x0,5 экран", art: "Кабель 4x0,5 экран", qty: 1 }] };
  const wires = [{ idx: 0, compId: "cab", length: 500, qty: 2 }, { idx: 1, compId: "mc", length: 500, qty: 1 }];
  const ends = { A: { connId: "conn", method: "solder", solderStrip: "3" }, B: { connId: "conn", method: "solder", solderStrip: "3" } };
  const hand = makeGen(d, form(d, 3, wires, ends, { rotor: false })).getActiveOps().filter((op) => op.side === "A" && /^strip(Cable|Coax)/.test(op.opKey));
  expect(hand.map((op) => [op.opKey, op.label, op.strip])).toEqual([
    ["stripCableA1", "Разделка кабеля под пайку X1 (оболочка 20 мм, жилы 3 мм) — 1 конц.", { a: true, lenA: "20", b: false, lenB: "", coreA: "3" }],
    ["stripCoaxA1", "Разделка коаксиала под пайку X1 (оболочка ? мм, оплётка ? мм, диэлектрик 3 мм) — 2 конц.", { a: true, lenA: "", b: false, lenB: "", coreA: "3", braidA: "" }],
  ]);
  // На роторе диэлектрик коаксиала снимает резка, жилы многожильного — своя зачистка у разъёма (только его 4 жилы).
  const rotor = makeGen(d, form(d, 3, wires, ends)).getActiveOps();
  expect(rotor.find((op) => op.opKey === "stripCoresA1")!.label).toBe("Зачистка жил под пайку X1 (3 мм) — 4 шт");
  expect(rotor.filter((op) => /^cutWire/.test(op.opKey)).map((op) => op.strip?.coreA ?? null)).toContain("3");
});

it("review 3: 78 braids listed to contacts and also wired in the pinout are not counted twice in soldering, cups or time", () => {
  // 78 кабелей, два конца: оплётки — списком на 8 контактов; во втором случае экраны ещё и в распиновке (по 9–10 на контакт).
  const contacts = [1, 20, 21, 39, 40, 59, 60, 78];
  const d78 = { ...D, components: [D.components[0], { id: "conn", type: "Соед", name: "DHS-78M", art: "DHS-78M", qty: 2 }, D.components[2]] };
  const ends = { A: { connId: "conn", method: "solder", solderStrip: "3", shieldContacts: contacts.join(", ") }, B: { connId: "conn", method: "solder", solderStrip: "3", shieldContacts: contacts.join(", ") } };
  const S = form(d78, 3, [{ idx: 0, compId: "cab", length: 1500, qty: 78 }], ends);
  const shieldPins = Array.from({ length: 78 }, (_, k) => contacts[k % contacts.length]).join(", ");
  const listed = { ...S, endpoints: S.endpoints.map((ep) => ({ ...ep, pins: { 0: "1-78" } })) };
  const wired = { ...S, endpoints: S.endpoints.map((ep) => ({ ...ep, pins: { 0: `1-78, ${shieldPins}` } })) };
  const solderUnits = (X: GenState) => (makeGen(d78, X).buildConfig() as { ops: Array<{ type: string; wires?: Array<{ qty: number }> }> }).ops
    .filter((op) => op.type === "solderConn").map((op) => (op.wires || []).reduce((n, w) => n + Number(w.qty), 0));
  const cups = (X: GenState) => makeGen(d78, X).getActiveOps().filter((op) => /^heatTut/.test(op.opKey)).map((op) => op.tutCount);
  expect(solderUnits(listed)).toEqual([78, 78]);
  expect(solderUnits(wired)).toEqual([78, 78]);
  expect(cups(wired)).toEqual(cups(listed));
});

it("hood construction: a D-Sub hood (two halves) is not put on before soldering; a trunk tube goes on before parts slid from the ends", () => {
  const hd = { ...D, components: [D.components[0], { id: "conn", type: "Соед", name: "DS1035-78M", art: "DS1035-78M", qty: 2 },
    { id: "hood", type: "Корпус", name: "DS1045-50PA1", art: "DS1045-50PA1", qty: 2 }] };
  const ends = { A: { connId: "conn", method: "solder", solderStrip: "3" }, B: { connId: "conn", method: "solder", solderStrip: "3" } };
  const v3 = makeGen(hd, form(hd, 3, [{ idx: 0, compId: "cab", length: 500, qty: 6 }], ends)).getActiveOps();
  expect(v3.some((op) => op.opKey === "insSleeves")).toBe(false);
  expect(v3.filter((op) => op.type === "insHousing").map((op) => op.label)).toEqual([
    "Сборка корпуса после пайки X1 — DS1035-78M, DS1045-50PA1", "Сборка корпуса после пайки X2 — DS1035-78M, DS1045-50PA1"]);
  // Круглый разъём (детали корпуса надеваются до пайки) и трубка ПВХ на весь пучок: трубка — раньше.
  const gx = { ...D, components: [{ id: "w", type: "Провод", name: "МГТФ 0,35", art: "МГТФ 0,35", qty: 1 }, { id: "conn", type: "Соед", name: "GX16-4 вилка", art: "GX16-4M", qty: 2 },
    { id: "pvc", type: "Др", name: "Трубка ТВ-40 8мм", art: "Трубка ТВ-40 8мм", qty: 1 }] };
  const wrap = { enabled: true, slots: [{ mat: "pvc", kind: "braid" as const, len: "500" }, { mat: "", kind: "tape" as const, len: "" }, { mat: "", kind: "tape" as const, len: "" }, { mat: "", kind: "tape" as const, len: "" }] };
  const order = (rules: number) => makeGen(gx, form(gx, rules, [{ idx: 0, compId: "w", length: 500, qty: 4 }], ends, { wrap })).getActiveOps().map((op) => op.opKey)
    .filter((key) => key === "insSleeves" || /^insWrap/.test(key));
  expect(order(3)).toEqual(["insWrap", "insSleeves"]);
  expect(order(2)).toEqual(["insSleeves", "insWrap"]);
});

it("review 4: a form whose only difference under rules 3 is the operation names gets no translation offer", () => {
  // Единственное исключение из «каждое отличие сборки — строка окна» (tcGenPin1217): названия операций в листе ЭТК.
  const d = { ...D, components: [{ id: "w", type: "Провод", name: "МГТФ 0,35", art: "МГТФ 0,35", qty: 1 }, RF] };
  const S = form(d, undefined, [{ idx: 0, compId: "w", length: 500, qty: 1 }], { A: { connId: "sma", method: "crimp", label: "" }, B: { connId: "sma", method: "crimp", label: "" } });
  const before = makeGen(d, S).buildConfig() as { ops: Array<Record<string, unknown>> };
  const after = makeGen(d, { ...S, genRules: 3 }).buildConfig() as { ops: Array<Record<string, unknown>>; genRules?: number };
  expect(after.ops.map(({ label: _label, ...rest }) => rest)).toEqual(before.ops);
  expect(after.ops.every((op) => !!op.label)).toBe(true);
  // Правила 7: перевод меняет ещё буквы концов — окно называет их; названия в листе — сопутствующей строкой, как раньше.
  expect(makeGen(d, S).rulesDiff_().map((r) => [r.what, r.before, r.after])).toEqual([
    ["Буквы концов провода в подписях", "А и В", "А и Б"], ["Названия операций в листе ЭТК — по форме, не по карте", "", "3 операции"]]);
});

it("high-density D-Sub is recognised before ordinary D-Sub; DB-9/15/25/37/50 stay SDR_DB", async () => {
  const { isHdDsub_, detectSolderConn_ } = await import("./tcGenLogic");
  for (const hd of ["DHS-78M", "DS1035-78M", "DHR-26F", "DH-44", "D-Sub HD 15", "HD-15 вилка", "D-Sub 26 вилка", "D-Sub повышенной плотности 62", "HDB-44"]) {
    expect([hd, isHdDsub_(hd)]).toEqual([hd, true]);
  }
  for (const db of ["DB-9 вилка", "D-Sub 15 розетка", "DB-15M", "DB-25F", "D-Sub 37", "DB-50M", "DS1033-25M", "DS1036-37F", "DS1037-15F",
    "Вилка D-Sub 25M под провод AWG26", "Вилка D-Sub 9, кожух 44 мм", "DH 100 мм", "D-Sub 9 с кабелем 26 м"]) {
    expect([db, isHdDsub_(db)]).toEqual([db, false]);
  }
  // Прежние правила не меняются: «D-Sub HD 26» по-прежнему SDR_DB, «DHS-78M» — карты нет.
  expect(detectSolderConn_("D-Sub HD 26")).toBe("SDR_DB");
  expect(detectSolderConn_("DHS-78M")).toBeNull();
  const hd = { ...D, components: [D.components[0], { id: "conn", type: "Соед", name: "D-Sub HD 26 вилка", art: "D-Sub HD 26 вилка", qty: 2 }] };
  const ends = { A: { connId: "conn", method: "solder", solderStrip: "3" }, B: { connId: "conn", method: "solder", solderStrip: "3" } };
  const solder = (rules: number) => makeGen(hd, form(hd, rules, [{ idx: 0, compId: "cab", length: 500, qty: 6 }], ends)).getActiveOps()
    .filter((op) => op.type === "solderConn" || op.type === "insHousing").map((op) => op.tmplHint).sort();
  expect(solder(3)).toEqual(["INS_housing_DB/DH/СНП", "INS_housing_DB/DH/СНП", "SDR_DH", "SDR_DH"]);
  expect(solder(2).filter((code) => /^SDR/.test(String(code)))).toEqual(["SDR_DB", "SDR_DB"]);
});

it("a high-density D-Sub with SDR_DB picked by hand earlier gets a check line naming SDR_DH", () => {
  const hd = { ...D, templates: [...D.templates, { id: "dh", title: "SDR_DH | Пайка", category: "Пайка" }],
    components: [D.components[0], { id: "conn", type: "Соед", name: "DS1035-78M", art: "DS1035-78M", qty: 2 }] };
  const ends = { A: { connId: "conn", method: "solder", solderStrip: "3" }, B: { connId: "conn", method: "solder", solderStrip: "3" } };
  const S = form(hd, 3, [{ idx: 0, compId: "cab", length: 500, qty: 6 }], ends);
  const picked = { ...S, selectedTemplates: { ...S.selectedTemplates, solderConnA1: "sd" }, manualTemplates: ["solderConnA1"] };
  const warnings = makeGen(hd, picked).housingWarnings_();
  expect(warnings.filter((w) => /SDR_DH — выберите её/.test(w))).toEqual(["Разъём X1 — D-Sub высокой плотности: у операции «Пайка разъёма X1 — DS1035-78M» выбрана карта SDR_DB, для него есть SDR_DH — выберите её."]);
  expect(makeGen(hd, S).housingWarnings_().some((w) => /SDR_DH — выберите её/.test(w))).toBe(false);
});

it("two-sided harness with hoods: under rules 3 each side heats its cups and closes its hood right after its own soldering", () => {
  const db = { ...D, components: [{ id: "w", type: "Провод", name: "МГТФ 0,35", art: "МГТФ 0,35", qty: 1 }, { id: "conn", type: "Соед", name: "DB-9M", art: "DB-9M", qty: 2 },
    { id: "tut", type: "ТУТ", name: "ТУТ 2/1мм, черная", art: "ТУТ 2/1мм, черная", qty: 0.2 }] };
  const ends = { A: { connId: "conn", method: "solder", solderStrip: "3" }, B: { connId: "conn", method: "solder", solderStrip: "3" } };
  const order = (rules: number) => makeGen(db, form(db, rules, [{ idx: 0, compId: "w", length: 500, qty: 9 }], ends)).getActiveOps()
    .filter((op) => /^(solderConn|heatTut|housing)/.test(op.opKey)).map((op) => op.opKey);
  expect(order(3)).toEqual(["solderConnA1", "heatTutA", "housingA1", "solderConnB1", "heatTutB", "housingB1"]);
  expect(order(2)).toEqual(["solderConnA1", "solderConnB1", "heatTut", "housingA1", "housingB1"]);
  const heats = makeGen(db, form(db, 3, [{ idx: 0, compId: "w", length: 500, qty: 9 }], ends)).getActiveOps().filter((op) => /^heatTut/.test(op.opKey));
  expect(heats.map((op) => [op.side, op.tutCount, op.label])).toEqual([["A", 9, "Усадка ТУТ X1 — 9 шт"], ["B", 9, "Усадка ТУТ X2 — 9 шт"]]);
});

it("review: a card chosen by hand wins over SDR_DH; the check line names SDR_DH (no template pick involved)", () => {
  const hd = { ...D, templates: [...D.templates, { id: "dh", title: "SDR_DH | Пайка", category: "Пайка" }],
    components: [D.components[0], { id: "conn", type: "Соед", name: "DS1035-78M", art: "DS1035-78M", qty: 2 }] };
  const ends = { A: { connId: "conn", method: "solder", solderStrip: "3", sdrTmpl: "SDR_DB" }, B: { connId: "conn", method: "solder", solderStrip: "3" } };
  const gen = makeGen(hd, form(hd, 3, [{ idx: 0, compId: "cab", length: 500, qty: 6 }], ends));
  expect(gen.getActiveOps().filter((op) => op.type === "solderConn").map((op) => [op.side, op.tmplHint])).toEqual([["A", "SDR_DB"], ["B", "SDR_DH"]]);
  expect(gen.housingWarnings_().filter((w) => /SDR_DH — выберите её/.test(w))).toHaveLength(1);
});

it("review: a D-Sub hood set with a bushing — the bushing goes on before soldering, the halves after; the check line says halves", () => {
  const kit = { ...D, components: [D.components[0], { id: "conn", type: "Соед", name: "DB-25M", art: "DB-25M", qty: 2 },
    { id: "hood", type: "Корпус", name: "Кожух К-25", art: "К-25", qty: 2 }, { id: "bush", type: "Корпус", name: "Втулка разъёмная В-6", art: "В-6", qty: 2 }] };
  const ends = { A: { connId: "conn", method: "solder", solderStrip: "3", housingParts: [{ art: "К-25", role: "housing" }, { art: "В-6", role: "housing" }] },
    B: { connId: "conn", method: "solder", solderStrip: "3", housingParts: [{ art: "К-25", role: "housing" }, { art: "В-6", role: "housing" }] } };
  const gen = makeGen(kit, form(kit, 3, [{ idx: 0, compId: "cab", length: 500, qty: 6 }], ends));
  const on = gen.getActiveOps().find((op) => op.opKey === "insSleeves");
  expect(on?.housingOn?.map((x) => x.art)).toEqual(["В-6", "В-6"]);
  expect(gen.getActiveOps().filter((op) => op.type === "insHousing").every((op) => op.hoodSplit)).toBe(true);
});

it("review: coax soldered on A, crimped on B — the crimp end may still be crimped on the cutting machine", () => {
  const d = { ...D, components: [...D.components, RF, { id: "term", type: "Терминал", name: "SMA-pin", art: "SMA-pin", qty: 6 }] };
  const S = form(d, 3, [{ idx: 0, compId: "cab", length: 500, qty: 6 }], { A: { connId: "conn", method: "solder", solderStrip: "3" }, B: { connId: "sma", method: "crimp", termId: "term" } });
  const gen = makeGen(d, S);
  const b = S.endpoints.find((ep) => ep.side === "B")!;
  expect(gen.crimpCutEpBlock_(b)).not.toBe("other");
  expect(gen.cableEnds_("B")).toEqual([]);
});

it("final review 1: a round connector on side A (parts put on before soldering) keeps one common shrink as before", () => {
  const gx = { ...D, components: [{ id: "w", type: "Провод", name: "МГТФ 0,35", art: "МГТФ 0,35", qty: 1 }, { id: "conn", type: "Соед", name: "GX16-4 вилка", art: "GX16-4M", qty: 2 },
    { id: "tut", type: "ТУТ", name: "ТУТ 2/1мм, черная", art: "ТУТ 2/1мм, черная", qty: 0.2 }] };
  const ends = { A: { connId: "conn", method: "solder", solderStrip: "3" }, B: { connId: "conn", method: "solder", solderStrip: "3" } };
  const keys = makeGen(gx, form(gx, 3, [{ idx: 0, compId: "w", length: 500, qty: 4 }], ends)).getActiveOps().map((op) => op.opKey).filter((key) => /^heatTut/.test(key));
  expect(keys).toEqual(["heatTut"]);
});

it("final review 3: the side shrink names only the connectors whose cup tubes it counts", () => {
  const db = { ...D, components: [{ id: "w", type: "Провод", name: "МГТФ 0,35", art: "МГТФ 0,35", qty: 1 }, { id: "conn", type: "Соед", name: "DB-9M", art: "DB-9M", qty: 3 },
    { id: "tut", type: "ТУТ", name: "ТУТ 2/1мм, черная", art: "ТУТ 2/1мм, черная", qty: 0.2 }] };
  let S = form(db, 3, [{ idx: 0, compId: "w", length: 500, qty: 9 }], { A: { connId: "conn", method: "solder", solderStrip: "3" }, B: { connId: "conn", method: "solder", solderStrip: "3" } });
  S = { ...S, endpoints: S.endpoints.map((ep) => (ep.side === "B" ? { ...ep, tutOff: true } : ep)) };
  // Сторона В без ТУТ на чашках: усадки стороны В нет, у стороны А — только X1.
  const heats = makeGen(db, S).getActiveOps().filter((op) => /^heatTut/.test(op.opKey)).map((op) => op.label);
  expect(heats.every((label) => !/X2/.test(label))).toBe(true);
});

it("final review 2: «Сложная сборка» with branches keeps one cup shrink in the soldered connector's branch, as under rules 2", () => {
  const d: GenData = { ...D, templates: [...D.templates, { id: "ht", title: "HEAT_TYT_short | Усадка", category: "Усадка" }, { id: "it", title: "INS_TUT | Монтаж", category: "Монтаж" },
    { id: "hb", title: "INS_housing_DB/DH/СНП | Монтаж корпуса", category: "Монтаж" }],
  components: [D.components[0], { id: "conn", type: "Соед", name: "DB-25M", art: "DB-25M", qty: 3 }, { id: "hood", type: "Корпус", name: "Кожух К-26", art: "К-26", qty: 3 }, D.components[2]] };
  let S: GenState = switchGenTab({ ...initState(d), rotor: true, genRules: 3 }, "complex");
  S = { ...S, wires: [{ idx: 0, compId: "cab", length: 500, qty: 2 }, { idx: 1, compId: "cab", length: 600, qty: 2 }], nextWireIdx: 2 };
  S = addEndpoint(S, "A");
  S.endpoints.forEach((ep, i) => {
    S = updateEndpoint(d, S, ep.id, { connId: "conn" });
    S = updateEndpoint(d, S, ep.id, { method: "solder", methodAuto: false, solderStrip: "3", label: `X${i + 1}`, ...(ep.side === "A" ? { shrinkOn: true } : {}),
      wireIdxs: ep.side === "B" ? [0, 1] : i === 0 ? [0] : [1] });
  });
  const block = (X: GenState) => {
    const cfg = makeGen(d, X).buildConfig() as { ops: Array<{ opKey: string }>; route: { blocks: Array<{ key: string; ops: number[] }> } };
    const heats = cfg.ops.map((op, i) => [op.opKey, i + 1] as const).filter(([key]) => /^heatTut/.test(key));
    return heats.map(([key, at]) => [key, cfg.route.blocks.find((b) => b.ops.includes(at))?.key]);
  };
  expect(block(S)).toEqual([["heatTut", "pf-A1"]]);
  expect(block(S)).toEqual(block({ ...S, genRules: 2 }));
});
