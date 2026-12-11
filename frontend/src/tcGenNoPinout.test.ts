import { expect, it } from "vitest";
import { pinoutHold } from "./tcGenBatch";
import { initState, makeGen, updateEndpoint, updateWire, type GenData } from "./tcGenLogic";

const COMPONENTS = [
  { id: "w", type: "Провод", name: "НВ4 0,2 белый", art: "НВ4 0,2 белый", qty: 0.35 },
  { id: "k", type: "Провод", name: "НВ4 0,2 чёрный", art: "НВ4 0,2 чёрный", qty: 0.35 },
  { id: "ca", type: "Соед", name: "Колодка XH 2", art: "XHP-2", qty: 1 },
  { id: "cb", type: "Соед", name: "Колодка XH 2", art: "XHP-2", qty: 1 },
  { id: "ta", type: "Терминал", name: "Контакт XH", art: "SXH-001T-P0.6", qty: 4 },
];
const D: GenData = {
  components: COMPONENTS, assemblyInfo: { "Индекс": "КБ1", "Наименование": "Жгут" },
  templates: [], ops: [], terRecords: [], coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [],
};

it("warns about a connector whose wires have no cavity numbers, and says how many", () => {
  const S = initState(D);
  const warnings = makeGen(D, S).pinoutWarnings_();
  expect(warnings.length).toBeGreaterThan(0);
  expect(warnings[0]).toMatch(/^Нет распиновки — разъём А1 \(XHP-2\): провода без номеров гнёзд \(2 из 2\)/);
});

it("warns about a partly pinned connector", () => {
  const S0 = initState(D);
  const S = updateEndpoint(D, S0, "a1", { pins: { [S0.wires[0].idx]: "1" } });
  expect(makeGen(D, S).pinoutWarnings_()[0]).toContain("(1 из 2)");
});

it("is silent when every wire has its cavity", () => {
  const S0 = initState(D);
  const pins = { [S0.wires[0].idx]: "1", [S0.wires[1].idx]: "2" };
  const S = updateEndpoint(D, updateEndpoint(D, S0, "a1", { pins }), "b1", { pins });
  expect(makeGen(D, S).pinoutWarnings_()).toEqual([]);
});

it("holds the batch card that has the warning, and only that one", () => {
  const warnings = makeGen(D, initState(D)).pinoutWarnings_();
  expect(pinoutHold(warnings)).toMatch(/^Нет распиновки у разъёма А1 \(XHP-2\), В1 \(XHP-2\) — откройте в генераторе и задайте гнёзда$/);
  expect(pinoutHold(["Что-то другое"])).toBe("");
});

it("is silent for a power pair of thick wires and for a single wire", () => {
  const power: GenData = { ...D, components: [
    { id: "w", type: "Провод", name: "ПВАМ 1,5 белый", art: "ПВАМ 1,5 белый", qty: 0.35 },
    { id: "k", type: "Провод", name: "ПВАМ 1,5 чёрный", art: "ПВАМ 1,5 чёрный", qty: 0.35 },
    ...COMPONENTS.slice(2)] };
  expect(makeGen(power, initState(power)).pinoutWarnings_()).toEqual([]);
  const single: GenData = { ...D, components: [COMPONENTS[0], ...COMPONENTS.slice(2)] };
  const one = updateWire(initState(single), 0, { qty: 1 });
  expect(makeGen(single, one).pinoutWarnings_()).toEqual([]);
});

it("judges an AWG wire by its mm² section, not by the AWG number", () => {
  const awg: GenData = { ...D, components: [
    { id: "w", type: "Провод", name: "Провод в силиконе 30 AWG 0,055 мм² (красный)", art: "AWG30 красный", qty: 0.35 },
    { id: "k", type: "Провод", name: "Провод в силиконе 30 AWG 0,055 мм² (чёрный)", art: "AWG30 чёрный", qty: 0.35 },
    ...COMPONENTS.slice(2)] };
  expect(makeGen(awg, initState(awg)).pinoutWarnings_().length).toBeGreaterThan(0);
});
