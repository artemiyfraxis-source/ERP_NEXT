// @vitest-environment node
// @ts-ignore — типы node в проекте не подключены; пары пишутся только намеренно (TC_SHARED_ENDS_OUT)
import { writeFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import ends from "./__fixtures__/sharedContactEnds.json";
import { assignPhysicalPin, doublePin } from "./pinoutCheck";
import { cableRecFromFields, initState, makeGen, switchGenTab, updateEndpoint, type GenData, type GenState, type TerRec } from "./tcGenLogic";

/*
 * Кто с кем в одном контакте: форма говорит это серверу теми же словами, что уйдут в карту, — по проводам. Пары «запрос формы — операция карты» лежат в
 * __fixtures__/sharedContactEnds.json: сервер проверяет, что норма на оба ответа одна (backend/tests/references/test_api.py, «the form and the card»).
 * Файл пишется так: TC_SHARED_ENDS_OUT=src/__fixtures__/sharedContactEnds.json npx vitest run src/tcGenSharedContacts.test.ts
 */
const ter = (article: string): TerRec => ({ article, step: "", strip: "2,5", lPlus: "", lMinus: "", applicator: "A7", awgFrom: "", awgTo: "", mm2From: "", mm2To: "" });
const wire = (id: string, name: string) => ({ id, type: "Провод", name, art: name, qty: 0.3 });
const base = {
  assemblyInfo: { "Индекс": "КБ1" }, templates: [], ops: [], terRecords: [ter("T-1")], coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [],
};
const parts = [
  { id: "ca", type: "Соед", name: "Колодка PH 4", art: "PHR-4", qty: 1 }, { id: "cb", type: "Соед", name: "Колодка XH 4", art: "XHP-4", qty: 1 },
  { id: "ta", type: "Терминал", name: "Контакт", art: "T-1", qty: 8 },
];
const D: GenData = { ...base, components: [wire("r", "UL1007 20 AWG красный"), wire("k", "UL1007 20 AWG чёрный"), wire("w", "UL1007 22 AWG белый"), wire("g", "UL1007 20 AWG зелёный"), ...parts] };
const CABLE: GenData = { ...base, components: [{ id: "cab", type: "Кабель", name: "LiYCY 4x0,5", art: "LiYCY 4x0,5", qty: 0.3 }, ...parts],
  cableRecords: [cableRecFromFields({ "Марка": "LiYCY 4x0,5", "Число жил": "4", "Экран": "да" }, "multi")!] };

const idx = (S: GenState, id: string) => S.wires.find((w) => w.compId === id)!.idx;
function made(data: GenData, pins: Record<string, string>, patch: Partial<GenState["endpoints"][number]> = {}): GenState {
  const S = updateEndpoint(data, { ...initState(data), drawingLength: 300, sharedLengthText: "300" }, "a1", { termId: "ta", termAuto: false });
  return updateEndpoint(data, S, "a1", { pins: Object.fromEntries(Object.entries(pins).map(([id, text]) => [idx(S, id), text])), ...patch });
}
const ALONE = { r: "1", k: "2", w: "3", g: "4" };
const topology = () => {
  const S = { ...switchGenTab(made(D, ALONE), "complex"), splices: [], tails: [], topology: { version: 1 as const } };
  return assignPhysicalPin(D, S, { idx: idx(S, "k"), unit: 0, side: "A" }, "a1", 1);
};

/** Случай — форма (данные и состояние); отметка о двойном контакте есть не у всех: повтор контакта говорит сам. */
const CASES: Record<string, () => [GenData, GenState]> = {
  "двойной обжим": () => [D, made(D, {}, { double: true })],
  "двойной обжим, контакты названы": () => [D, made(D, { r: "1", k: "1", w: "2", g: "2" }, { double: true })],
  "двойной обжим поверх отметки контакта": () => [D, made(D, { r: "1", k: "1", w: "2", g: "2" }, { double: true, doublePins: [1] })],
  "двойной контакт": () => { const S = made(D, ALONE); return [D, doublePin(D, S, "a1", idx(S, "k"), 0, 1)]; },
  "контакт дважды без отметки": () => [D, made(D, { r: "1", k: "1", w: "2", g: "3" })],
  "по три в терминал": () => { const S = switchGenTab(made(D, {}), "complex"); return [D, updateEndpoint(D, S, "a1", { double: true, perTerm: 3, wireIdxs: ["r", "k", "g"].map((id) => idx(S, id)) })]; },
  "топология, контакт дважды": () => [D, topology()],
  "жилы кабеля вдвоём": () => [CABLE, made(CABLE, { cab: "1, 1, 2, 3" })],
  "экран с жилой": () => [CABLE, made(CABLE, { cab: "1, 2, 3, 4, 4" })],
};
type Op = Record<string, any>;
/** Конец: что спрашивает форма и чем станет операция карты (только то, что читает норма). */
function endOf([data, S]: [GenData, GenState]) {
  const gen = makeGen(data, S), shared = gen.sharedContacts_(S.endpoints.find((ep) => ep.id === "a1")!);
  const op = (gen.buildConfig().ops as Op[]).find((item) => item.type === "prsTerm" && item.side === "A")!;
  const { termArt, double, perTerm, doublePins } = op.ep;
  return { form: shared, card: { type: op.type, side: op.side, ep: { termArt, double, perTerm, ...(doublePins ? { doublePins } : {}) }, wires: op.wires.map(({ name, art, qty, cores }: Op) => ({ name, art, qty, ...(cores ? { cores } : {}) })),
    ...(op.pins ? { pins: op.pins } : {}) } };
}

const now = Object.fromEntries(Object.entries(CASES).map(([name, make]) => [name, endOf(make())]));
// @ts-ignore — process без типов node
const out = process.env.TC_SHARED_ENDS_OUT as string | undefined;
if (out) writeFileSync(out, `${JSON.stringify(now, null, 1)}\n`);

describe("кто с кем в контакте: форма и карта говорят одно", () => {
  it("пары «форма — карта» — те, что проверяет сервер", () => { expect(now).toEqual(ends); });

  it.each(Object.keys(CASES))("%s: провода, жилы и контакты формы — те же, что у операции карты", (name) => {
    const { form, card } = now[name];
    expect(form!.wires).toEqual(card.wires.map((item: Op) => item.art || item.name));
    expect(form!.contacts.map((item) => item.count)).toEqual(card.wires.map((item: Op) => (item.qty ?? 1) * (item.cores ?? 1)));
    expect(form!.contacts.map((item) => item.contacts.join(", "))).toEqual(card.pins ?? card.wires.map(() => ""));
    expect([form!.per, form!.doubled]).toEqual([card.ep.double ? card.ep.perTerm : 1, (card.ep.doublePins ?? []).map(String)]);
  });

  it("каждый провод в своём контакте — говорить нечего, и запрос прежний", () => {
    for (const S of [made(D, ALONE), made(D, {}), made(CABLE, { cab: "1, 2, 3, 4" }), made(CABLE, { cab: "1, 2, 3, 4, 5" })]) {
      expect(makeGen(S.wires.length > 1 ? D : CABLE, S).sharedContacts_(S.endpoints.find((ep) => ep.id === "a1")!)).toBeNull();
    }
    // Отметка осталась, а второй провод из контакта убрали: двоих там нет.
    const S = made(D, ALONE, { doublePins: [1] });
    expect(makeGen(D, S).sharedContacts_(S.endpoints.find((ep) => ep.id === "a1")!)).toBeNull();
  });
});
