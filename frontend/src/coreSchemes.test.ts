// @vitest-environment node
import { expect, it } from "vitest";
import { CORE_SCHEMES, DIN_47100, coreName, parseCoreList, schemeOf, schemesFor } from "./coreSchemes";
import { withCoreColors } from "./etkCoreColors";
import { autoFillPinout, coreColor, pinoutRecord, pinUnits, resetCableCoreColors, restorePinout, setCableCoreColors, setShieldTo } from "./pinoutCheck";
import { cableRecFromFields, changeWireComp, initState, makeGen, type CableRec, type GenData, type GenState } from "./tcGenLogic";

// 10.12.2026, 713К.4 (владелец: «цвета многожильного провода не могу настроить»): цвета жил из «Цвета жил» записи
// многожильного кабеля, типовые схемы, двухцветные жилы, экран на корпус, смена провода на кабель.

it("DIN 47100 gives the standard sequence and stops where two-colour rings end (44)", () => {
  expect(DIN_47100.slice(0, 10)).toEqual(["белый", "коричневый", "зелёный", "жёлтый", "серый", "розовый", "синий", "красный", "чёрный", "фиолетовый"]);
  expect(DIN_47100[10]).toBe("серый/розовый");
  expect(DIN_47100).toHaveLength(44);
  expect(DIN_47100.every((name) => coreName(name) === name)).toBe(true);
  const din = CORE_SCHEMES.find((scheme) => scheme.id === "din47100")!;
  expect(din.colors(7)).toEqual(["белый", "коричневый", "зелёный", "жёлтый", "серый", "розовый", "синий"]);
  expect(din.colors(45)).toBeNull();
});

it("the schemes on N cores: red/black only for 2, ГОСТ 31947 only for 3–5, numbered black for any", () => {
  expect(schemesFor(2).map((s) => s.id)).toEqual(["din47100", "numbered", "red-black"]);
  expect(schemesFor(4).map((s) => s.id)).toEqual(["din47100", "numbered", "shop", "gost31947-pe", "gost31947"]);
  expect(schemesFor(7).map((s) => s.id)).toEqual(["din47100", "numbered"]);
  expect(schemesFor(5).find((s) => s.id === "gost31947-pe")!.list).toEqual(["жёлто-зелёный", "синий", "коричневый", "чёрный", "серый"]);
  expect(schemesFor(5).find((s) => s.id === "gost31947")!.list).toEqual(["синий", "коричневый", "чёрный", "серый", "чёрный"]);
  expect(schemesFor(3).find((s) => s.id === "numbered")!.list).toEqual(["чёрный №1", "чёрный №2", "чёрный №3"]);
  expect(schemeOf(["белый", "коричневый", "зелёный", "жёлтый"])?.title).toBe("DIN 47100");
  expect(schemeOf(["белый", "коричневый", "", "жёлтый"])).toBeNull();
  expect(schemeOf(["белый", "синий"])).toBeNull();
});

it("two-colour and numbered cores: one name «белый/синий» from any spelling, hex and stripe for the painters", () => {
  expect(coreName("бело-синий")).toBe("белый/синий");
  expect(coreName("белый/синий")).toBe("белый/синий");
  expect(coreName("Белый / синий")).toBe("белый/синий");
  expect(coreName("жёлто-зелёный")).toBe("жёлто-зелёный");
  expect(coreName("чёрный №03")).toBe("чёрный №3");
  expect(coreName("болотный")).toBeNull();
  expect(coreColor("белый/синий")).toMatchObject({ name: "белый/синий", baseName: "белый", hex: "#ffffff", stripe: "#2b5fd9" });
  expect(coreColor("чёрный №3")).toMatchObject({ name: "чёрный №3", hex: "#222222", stripe: null, label: "3" });
  expect(coreColor("жёлто-зелёный")).toMatchObject({ hex: "#f2c200", stripe: "#2e9e4f" });
  // Ячейка справочника: порядок и повторы остаются, незнакомое — как набрано.
  expect(parseCoreList("белый, бело-синий; чёрный, чёрный, болотный")).toEqual(["белый", "белый/синий", "чёрный", "чёрный", "болотный"]);
});

// LiYCY 4x0,5 с «Цвета жил» в записи и экраном; провод НВ-4 ×4 — для смены провода на кабель.
const LIYCY = cableRecFromFields({ "Марка": "LiYCY 4x0,5", "Число жил": "4", "Цвета": "серый (RAL 7032)",
  "Цвета жил": "белый, коричневый, зелёный, белый/синий", "Экран": "оплётка луж. медь" }, "multi")!;
const NV: CableRec = { mark: "НВ-4 0,2", cores: 1, colors: [], screen: "", kind: "wire" };
function data(recs: CableRec[] = [LIYCY, NV]): GenData {
  return {
    components: [
      { id: "cab", type: "Кабель", name: "LiYCY 4x0,5", art: "LiYCY 4x0,5", qty: 0.3 },
      { id: "nv", type: "Провод", name: "НВ-4 0,2", art: "НВ-4 0,2", qty: 1.2 },
      { id: "ca", type: "Соед", name: "DF1B-4DS-2.5RC", art: "DF1B-4DS-2.5RC", qty: 1 },
      { id: "cb", type: "Соед", name: "DF1B-4EP-2.5RC", art: "DF1B-4EP-2.5RC", qty: 1 },
      { id: "ta", type: "Терминал", name: "DF1B-2428SCFA", art: "DF1B-2428SCFA", qty: 4 },
      { id: "tb", type: "Терминал", name: "DF1-PD2428SCFB", art: "DF1-PD2428SCFB", qty: 4 },
    ],
    assemblyInfo: { "Индекс": "КБ1", "Наименование": "Кабель LiYCY" },
    templates: [], ops: [], terRecords: [], coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [], cableRecords: recs,
  };
}
const D = data();
const cableOnly = (d: GenData = D): GenState => {
  const S = { ...initState(d), rotor: false };
  return { ...S, wires: S.wires.filter((w) => w.compId === "cab") };
};

it("the reference «Цвета жил» fill the cores with no typing; a card's own colours sit on top and «Вернуть» clears them", () => {
  expect(LIYCY.coreColors).toEqual(["белый", "коричневый", "зелёный", "белый/синий"]);
  const S = cableOnly();
  const g = makeGen(D, S), w = S.wires[0];
  expect(g.wireCores_(w)).toBe(4);
  expect(g.refCoreColors_(w)).toEqual(["белый", "коричневый", "зелёный", "белый/синий"]);
  expect(g.coreColors_(w)).toEqual(["белый", "коричневый", "зелёный", "белый/синий"]);
  expect(g.coreColorWarnings_()).toEqual([]);
  const own = setCableCoreColors(D, S, w.idx, { 0: "красный" });
  expect(makeGen(D, own).coreColors_(own.wires[0])).toEqual(["красный", "коричневый", "зелёный", "белый/синий"]);
  const back = resetCableCoreColors(own, w.idx);
  expect(back.wires[0].coreColors).toBeUndefined();
  expect(makeGen(D, back).coreColors_(back.wires[0])[0]).toBe("белый");
});

it("cores without a colour are a warning of the build, not a silent «?»", () => {
  const bare = data([{ ...LIYCY, coreColors: undefined }, NV]);
  const S = cableOnly(bare);
  expect(makeGen(bare, S).coreColorWarnings_()).toEqual(["Кабель 1 (LiYCY 4x0,5): цвета жил заданы 0 из 4 — задайте их в строке «Кабели» («Цвета жил»)."]);
  const din = setCableCoreColors(bare, S, S.wires[0].idx, Object.fromEntries(DIN_47100.slice(0, 4).map((c, k) => [k, c])));
  expect(makeGen(bare, din).coreColorWarnings_()).toEqual([]);
});

it("a two-colour core reaches the pinout, the connection table and the ETK mount operation with its stripe", () => {
  const S = autoFillPinout(D, cableOnly(), { a1: 4, b1: 4 }).state;
  const g = makeGen(D, S);
  expect(pinUnits(g, S).slice(0, 4).map((u) => [u.colorName, u.stripe])).toEqual([["белый", null], ["коричневый", null], ["зелёный", null], ["белый/синий", "#2b5fd9"]]);
  expect(g.connections_().list.map((l) => l.wire).slice(0, 4)).toEqual(["LiYCY 4x0,5 · белый", "LiYCY 4x0,5 · коричневый", "LiYCY 4x0,5 · зелёный", "LiYCY 4x0,5 · белый/синий"]);
  // Выданная ЭТК: старое «бело-синий» из build_config читается и называется «белый/синий», полоса — coreStripe.
  const document = { build_config: { wires: [{ art: "LiYCY 4x0,5", name: "LiYCY 4x0,5", cores: 4, coreColors: ["белый", "", "", "бело-синий"] }] } };
  const [op] = withCoreColors([{ fields: { wires: [{ art: "LiYCY 4x0,5", name: "LiYCY 4x0,5", pins: [1, 2, 3, 4] }] } }], document);
  const wire = (op.fields as { wires: Array<Record<string, unknown>> }).wires[0];
  expect(wire.coreColors).toEqual(["белый", "", "", "белый/синий"]);
  expect(wire.coreStripe).toEqual(["", "", "", "#2b5fd9"]);
});

it("the shield: «на корпус» changes the ETK operation text and survives a reload; without it — twist and insulate", () => {
  const S = autoFillPinout(D, cableOnly(), { a1: 4, b1: 4 }).state;
  const labels = (state: GenState) => makeGen(D, state).getActiveOps().filter((op) => op.tmplWant === "TWST_SHILED").map((op) => op.label);
  expect(labels(S)).toEqual(["Скрутка и изоляция экрана А1 — 1 шт", "Скрутка и изоляция экрана В1 — 1 шт"]);
  const toCase = setShieldTo(S, S.wires[0].idx, "case");
  expect(labels(toCase)).toEqual(["Скрутка экрана в вывод на корпус А1 — 1 шт", "Скрутка экрана в вывод на корпус В1 — 1 шт"]);
  expect(pinUnits(makeGen(D, toCase), toCase).find((u) => u.shield)).toMatchObject({ shieldTo: "case" });
  // В ЭТК — строкой «Экран» в параметрах операции (etk_builder fields.shield.note).
  const notes = (state: GenState) => ((makeGen(D, state).buildConfig() as { ops: Array<{ shieldNote?: string }> }).ops).flatMap((op) => (op.shieldNote ? [op.shieldNote] : []));
  expect(notes(S)).toEqual(["скрутить и изолировать", "скрутить и изолировать"]);
  expect(notes(toCase)).toEqual(["скрутить в вывод, на корпус", "скрутить в вывод, на корпус"]);
  const record = pinoutRecord(makeGen(D, toCase), toCase);
  expect(record?.shieldsToCase).toEqual([0]);
  const back = restorePinout(D, cableOnly(), { pinout: record });
  expect(back.wires[0].shieldTo).toBe("case");
  // Старая карта без поля — как раньше.
  expect(restorePinout(D, cableOnly(), { pinout: { ...record, shieldsToCase: undefined } }).wires[0].shieldTo).toBeUndefined();
});

it("B04: a wire row ×4 changed to a 4-core cable becomes 1 cable (4 cores, not 16); back to the wire — 4 wires", () => {
  const S0 = { ...initState(D), rotor: false };
  const wire = { idx: 90, compId: "nv", length: 0, qty: 4, coreColors: ["красный", "чёрный", "белый", "зелёный"] };
  const S = { ...S0, wires: [wire], nextWireIdx: 91 };
  const cable = changeWireComp(D, S, 90, "cab");
  expect(cable.wires[0]).toMatchObject({ compId: "cab", qty: 1 });
  expect(cable.wires[0].coreColors).toBeUndefined();
  expect(makeGen(D, cable).unitCount_(cable.wires[0])).toBe(4);
  const six = changeWireComp(D, { ...S, wires: [{ ...wire, qty: 6 }] }, 90, "cab");
  expect(six.wires[0].qty).toBe(2);
  const again = changeWireComp(D, cable, 90, "nv");
  expect(again.wires[0]).toMatchObject({ compId: "nv", qty: 4 });
  // Тот же кабель — ничего не меняется.
  expect(changeWireComp(D, cable, 90, "cab")).toBe(cable);
});

it("B06: the multicore cable on the rotor asks for its own cutting card CUT_CABLE+…, the coax card stays only as a stand-in", () => {
  const S = { ...autoFillPinout(D, cableOnly(), { a1: 4, b1: 4 }).state, rotor: true };
  const cut = makeGen(D, S).getActiveOps().find((op) => op.type === "cutWireStrip")!;
  expect(cut.tmplWant).toMatch(/^CUT_CABLE\+\dstrip$/);
  expect(cut.tmplHint).toMatch(/^CUT_COAX\+\dstrip$/);
  const withCard = { ...D, templates: [{ id: "cc", title: `${cut.tmplWant} | Резка с разделкой многожильного кабеля`, category: "Резка" }] };
  expect(makeGen(withCard, S).getActiveOps().find((op) => op.type === "cutWireStrip")!.tmplHint).toBe(cut.tmplWant);
});
