// @vitest-environment node
import { expect, it } from "vitest";
import { autoFillPinout } from "./pinoutCheck";
import { GEN_RULES_, initState, makeGen, updateEndpoint, type GenData, type GenState } from "./tcGenLogic";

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
  expect(GEN_RULES_).toBe(3);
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

it("rules 3: a D-Sub HD by its series (DS1035-78M) solders by SDR_DB with the D-Sub hood card; labels go to the sheet", () => {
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
  expect(solder(v3)).toEqual(["SDR_DB", "SDR_DB"]);
  expect(solder(v2)).toEqual([undefined, undefined]);
  const housing = v3.getActiveOps().filter((op) => op.type === "insHousing");
  expect(housing.map((op) => [op.tmplHint, op.label])).toEqual([
    ["INS_housing_DB/DH/СНП", "Сборка корпуса после пайки X1 — DS1035-78M, DS1045-50PA1"],
    ["INS_housing_DB/DH/СНП", "Сборка корпуса после пайки X2 — DS1035-78M, DS1045-50PA1"]]);
  expect(v3.getActiveOps().find((op) => op.opKey === "insSleeves")!.label).toBe("Надеть детали корпуса (стороны А и В): DS1045-50PA1 на X1; DS1045-50PA1 на X2");
  // Лист ЭТК берёт названия генератора только у карт правил 3 «Межплатной»; версия 2 — без них, как раньше.
  const labels = (g: ReturnType<typeof makeGen>) => (g.buildConfig() as { ops: Array<{ label?: string }> }).ops.map((op) => op.label);
  expect(labels(v3).every(Boolean)).toBe(true);
  // Рисунок «Надеть детали корпуса» берёт из сборки, что и на какой конец надето (только правила 3).
  const sleeves = (g: ReturnType<typeof makeGen>) => (g.buildConfig() as { ops: Array<{ opKey: string; housingOn?: unknown }> }).ops.find((op) => op.opKey === "insSleeves")?.housingOn;
  expect(sleeves(v3)).toEqual([{ art: "DS1045-50PA1", end: "X1", side: "A" }, { art: "DS1045-50PA1", end: "X2", side: "B" }]);
  expect(sleeves(v2)).toBeUndefined();
  expect(labels(v2).some(Boolean)).toBe(false);
});
