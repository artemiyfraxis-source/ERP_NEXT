import { useState } from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { NumInput, numberInputError } from "./GenControls";
import { TcGenerator } from "./TcGenerator";
import type { KitsetBom, ProjectTechcard } from "./api";
import { autoConfig } from "./tcGenBatch";
import { GEN_RULES_, initState, makeGen, numberRange_, updateEndpoint, updateWire, USB_CORE_STRIP_, withEndNames_, type Comp, type Endpoint, type GenData, type GenState } from "./tcGenLogic";
import { toCheck } from "./test/pressBuild";
import cutFixture from "./__fixtures__/usbStripCut.json";

/*
 * Зачистка жил USB под пайку — «3–4 мм» (владелец 26.10): генератор ставит её сам, а проверка чисел 08.12 её же не принимала — новая
 * карта USB-кабеля не сохранялась вовсе. Диапазон принимает только это поле и только когда жилы зачищают руками после роторного станка;
 * станку резки уходит одно число. У всех остальных чисел формы всё как было.
 */
type Row = Record<string, unknown>;
const WAS = (text: string) => `«${text}» — не число: введите число, например 150,5`;
const parts: Comp[] = [
  { id: "kit-0", type: "Кабель", name: "Кабель USB 4x0,1", art: "Кабель USB 4x0,1", qty: 0.2 },
  { id: "kit-1", type: "Соед", name: "USB-AM", art: "USB-AM", qty: 1 },
  { id: "kit-2", type: "Соед", name: "USB-AF", art: "USB-AF", qty: 1 },
];
const TEMPLATES = ["CUT_COAX+2strip", "CUT_WIRE+2strip", "STRIP_CABLE_usb_2.0", "SDR_USB_A_2.0"].map((code) => ({ id: code, title: `${code} | ${code}`, category: "Пайка" }));
const data = (components: Comp[] = parts, name = "Кабель USB 180мм"): GenData => ({ components, assemblyInfo: { "Индекс": "КБ1", "Наименование": name, "Кол-во": "10" },
  templates: TEMPLATES, ops: [], terRecords: [], coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [] });
const D = data();
const strips = (config: Row) => (config.ops as Row[]).filter((op) => op.type === "stripCable").map((op) => op.strip);
const with_ = (S: GenState, patch: Partial<Endpoint>, at = 0) => updateEndpoint(D, S, S.endpoints[at].id, patch);
/** Зачистка А и Б каждой резки — то, что ставят на станке. */
const cuts = (config: Row) => (config.ops as Row[]).filter((op) => op.type === "cutWireStrip").map((op) => op.strip as Row).map((strip) => [strip.lenA, strip.lenB]);
/** USB-кабель и отдельный провод на тех же разъёмах. */
const MIXED = data([parts[0], { id: "kit-3", type: "Провод", name: "МГТФ 0,12 красный", art: "МГТФ 0,12 красный", qty: 0.2 }, parts[1], parts[2]]);
/** Новая карта — по нынешним правилам и с концами «А/Б», как её открывает генератор. */
const fresh = (kit: GenData, patch: Partial<GenState> = {}): GenState => withEndNames_({ ...initState(kit), genRules: GEN_RULES_, ...patch });
const cutFixtureNow = () => ({ rotorOff: makeGen(D, fresh(D, { rotor: false })).validate().cfg, mixedWire: makeGen(MIXED, fresh(MIXED)).validate().cfg });

afterEach(() => { cleanup(); vi.restoreAllMocks(); window.localStorage.clear(); });

describe("the rule", () => {
  it.each([["3–4", "3–4"], ["3-4", "3–4"], ["3 – 4", "3–4"], [" 3 - 4 ", "3–4"], ["2,5—3", "2,5–3"]])("«%s» is a range, written «%s»", (typed, written) => {
    expect(numberInputError(typed, { range: true })).toBe("");
    expect(numberRange_(typed)).toBe(written);
  });

  it.each(["4–3", "3–", "a–b", "–4", "3–3", "3–4–5"])("«%s» is refused: a range is expected", (typed) => {
    expect(numberInputError(typed, { range: true })).toBe(`«${typed}» — ожидается число или диапазон от меньшего к большему, например 3–4`);
    expect(numberRange_(typed)).toBe("");
  });

  it("a number stays a number, a word is refused as before", () => {
    for (const ok of ["", "5", "3,5", "3.5"]) expect(numberInputError(ok, { range: true })).toBe("");
    expect(numberInputError("пять", { range: true })).toBe(WAS("пять"));
  });

  it("no other number accepts a range — the refusals are today's, word for word", () => {
    for (const typed of ["3–4", "3-4"]) {
      for (const rule of [{}, { length: true }, { min: 1 }, { max: 10 }]) expect(numberInputError(typed, rule)).toBe(WAS(typed));
      expect(numberInputError(typed, { integer: true })).toBe(`«${typed}» — не число: введите целое число`);
    }
  });
});

describe("a USB card", () => {
  it("a new one is built with the range the generator itself has put, form and batch alike", () => {
    const S = initState(D);
    expect(S.endpoints.map((ep) => ep.solderStrip)).toEqual([USB_CORE_STRIP_, USB_CORE_STRIP_]);
    const check = makeGen(D, S).validate();
    expect(check.error).toBe("");
    expect(strips(check.cfg)).toEqual([{ a: true, lenA: "", b: false, lenB: "", coreA: "3–4" }, { a: false, lenA: "", b: true, lenB: "", coreB: "3–4" }]);
    const batch = autoConfig(D);
    expect(batch.error).toBe("");
    expect(strips(batch.config!)).toEqual(strips(check.cfg));
  });

  it("however the range is typed, the card carries the seed's spelling", () => {
    const S = initState(D), cfg = JSON.stringify(makeGen(D, S).buildConfig());
    for (const typed of ["3-4", "3 – 4", " 3—4"]) {
      const gen = makeGen(D, with_(S, { solderStrip: typed }));
      expect(gen.validate().error).toBe("");
      expect(JSON.stringify(gen.buildConfig())).toBe(cfg);
    }
    expect(strips(makeGen(D, with_(S, { solderStrip: "4" })).buildConfig())[0]).toMatchObject({ coreA: "4" });
  });

  /** Карты, из которых технолог выбирает зачистку жил: полуавтомат и ручная. */
  const lib: GenData = { ...D, templates: [...TEMPLATES, ...["STRIP_WIRE", "STRIP_CABLE"].map((code) => ({ id: code, title: `${code} | Разделка`, category: "Разделка" }))] };

  it("the card decides who strips the cores: with STRIP_WIRE chosen the stripper gets one number, and the field takes no range", () => {
    const S = initState(lib), chosen: GenState = { ...S, selectedTemplates: { stripCoresA1: "STRIP_WIRE" }, manualTemplates: ["stripCoresA1"] }, gen = makeGen(lib, chosen);
    expect(gen.getActiveOps().filter((op) => op.type === "stripCable").map((op) => op.label)).toEqual(["Зачистка жил под пайку А1 (4 мм) — 4 шт", "Зачистка жил под пайку В1 (3–4 мм) — 4 шт"]);
    expect(chosen.endpoints.map((ep) => [gen.usbCores_(ep), gen.solderStripText_(ep)])).toEqual([[false, "4"], [true, "3–4"]]);
    expect(gen.validate().error).toBe("");
  });

  it("a person's sheet reads the owner's «3–4 мм» whatever the build, on a physical diagram too; only the stripper gets 4", () => {
    const S = fresh(lib), wire = S.wires.find((w) => w.compId)!.idx, ends = [0, 1, 2, 3].flatMap((unit) => (["A", "B"] as const).map((side) => ({ end: { idx: wire, unit, side }, at: { kind: "pin" as const, epId: side === "A" ? "a1" : "b1", pin: unit + 1 } })));
    const drawn: GenState = { ...S, tab: "complex", advancedLength: true, measureMode: "cut", wires: S.wires.map((w) => (w.idx === wire ? { ...w, cores: 4, length: 180 } : w)), topology: { version: 1, ends } };
    /** Зачистка жил обоих концов: название операции, число или диапазон в ней, поле «Зачистка» и вправе ли оно быть диапазоном. */
    const cores = (state: GenState, cards: Record<string, string> = {}) => { const own: GenState = { ...state, selectedTemplates: { ...state.selectedTemplates, ...cards }, manualTemplates: Object.keys(cards) }, gen = makeGen(lib, own);
      expect(gen.validate().error).toBe("");
      return [...gen.getActiveOps().filter((op) => /ores/.test(op.opKey)).map((op) => [/(\S+) мм/.exec(op.label)![1], op.strip!.lenA || op.strip!.lenB].join(" = ")), ...own.endpoints.map((ep) => `${gen.solderStripText_(ep)}${gen.usbCores_(ep) ? "" : " — число"}`)]; };
    const both = (card: string, a = "stripCoresA1", b = "stripCoresB1") => ({ [a]: card, [b]: card }), [A1, B1] = ["A.cores.a1", "B.cores.b1"].map((end) => `cable.${wire}.${end}`);
    const HAND = ["(3–4 = 3–4", "(3–4 = 3–4", "3–4", "3–4"], MACHINE = ["(4 = 4", "(4 = 4", "4 — число", "4 — число"], bare = (list: string[]) => list.map((text) => text.replace("(", ""));
    expect([cores(S), cores(S, both("STRIP_CABLE")), cores(S, both("STRIP_WIRE"))]).toEqual([HAND, HAND, MACHINE]);
    // На физической схеме карта по правилу — STRIP_WIRE; ручную выбирает технолог.
    expect([cores(drawn), cores(drawn, both("STRIP_CABLE", A1, B1)), cores(drawn, both("STRIP_CABLE_usb_2.0", A1, B1)), cores(drawn, { [A1]: "STRIP_CABLE" })])
      .toEqual([bare(MACHINE), bare(HAND), bare(HAND), ["3–4 = 3–4", "4 = 4", "3–4", "4 — число"]]);
    // Время, введённое к полуавтомату, пока в названии стоял диапазон, остаётся: прежнее название операция помнит.
    expect(makeGen(lib, { ...drawn, manualTemplates: [] }).getActiveOps().filter((op) => /ores/.test(op.opKey)).map((op) => op.was?.label)).toEqual(["А", "Б"].map((end) => `Зачистка жил кабеля 1, конец ${end} — 3–4 мм`));
  });

  it("a wrong range stops the save and names the field", () => {
    for (const typed of ["4–3", "3–", "a–b"]) {
      expect(makeGen(D, with_(initState(D), { solderStrip: typed })).validate()).toMatchObject({ field: "Зачистка А1",
        error: `Поле «Зачистка А1»: «${typed}» — ожидается число или диапазон от меньшего к большему, например 3–4.` });
    }
  });

  it("the other numbers of the same connector and cable refuse a range as before", () => {
    const S = initState(D), refused = (state: GenState, field: string) => expect(makeGen(D, state).validate()).toMatchObject({ field, error: `Поле «${field}»: ${WAS("3–4")}.` });
    refused(with_(S, { jacket: "3–4" }), "Разделка оболочки А1");
    refused(with_(S, { solderAllow: "3–4" }), "Припуск на пайку А1");
    refused(with_(S, { tutOff: false, tutLen: "3–4" }), "Длина ТУТ А1");
    refused(with_(S, { shrinkOn: true, shrinkLen: "3–4" }), "Длина термоусадки поверх разъёма А1");
    refused(updateWire(S, S.wires[0].idx, { jacket: "3–4" }), "Разделка кабеля 1");
  });

  it("without the rotor the cutting machine strips that end: one number, the larger of the range; the rotor back on — the range again", () => {
    const S = initState(D), off: GenState = { ...S, rotor: false }, gen = makeGen(D, off), check = gen.validate();
    expect(check.error).toBe("");
    expect(cuts(check.cfg)).toEqual([["4", "4"]]);
    expect(gen.getActiveOps().filter((op) => op.type === "stripCable").map((op) => op.label)).toEqual([
      "Разделка кабеля под пайку А1 (оболочка 15 мм, жилы 4 мм) — 1 конц.", "Разделка кабеля под пайку В1 (оболочка 10 мм, жилы 4 мм) — 1 конц."]);
    expect(JSON.stringify(check.cfg)).not.toContain("3–4");
    expect(off.endpoints.map((ep) => gen.solderStripText_(ep))).toEqual(["4", "4"]);
    expect(JSON.stringify(makeGen(D, { ...off, rotor: true }).buildConfig())).toBe(JSON.stringify(makeGen(D, S).buildConfig()));
    // свой диапазон — тоже большее число, а неверный по-прежнему останавливает
    expect(cuts(makeGen(D, with_(off, { solderStrip: "2,5-3" })).buildConfig())).toEqual([["3", "4"]]);
    expect(makeGen(D, with_(off, { solderStrip: "4–3" })).validate().error).toBe(`Поле «Зачистка А1»: ${WAS("4–3")}.`);
  });

  it("a separate wire on the same connector is cut with one number, and the cable's cores get the same one", () => {
    const S = initState(MIXED), check = makeGen(MIXED, S).validate();
    expect(S.wires.filter((w) => w.compId)).toHaveLength(2);
    expect(S.endpoints.map((ep) => ep.solderStrip)).toEqual([USB_CORE_STRIP_, USB_CORE_STRIP_]);
    expect(check.error).toBe("");
    expect(cuts(check.cfg)).toEqual([["15", "10"], ["4", "4"]]); // кабель: оболочку снимает роторный станок; провод: жилу — станок резки
    expect(strips(check.cfg).map((strip) => [(strip as Row).coreA, (strip as Row).coreB])).toEqual([["4", undefined], [undefined, "4"]]);
    // провод разведён только на сторону А: у конца Б одни жилы кабеля — там диапазон остаётся
    const [cable, wire] = S.wires.map((w) => w.idx), complex: GenState = { ...S, tab: "complex", advancedLength: true, wires: S.wires.map((w) => ({ ...w, length: 180 })),
      endpoints: S.endpoints.map((ep) => ({ ...ep, wireIdxs: ep.side === "A" ? [cable, wire] : [cable] })) };
    const gen = makeGen(MIXED, complex);
    expect(complex.endpoints.map((ep) => [gen.usbCores_(ep), gen.solderStripText_(ep)])).toEqual([[false, "4"], [true, "3–4"]]);
  });

  it("a coax on a USB connector is cut in one pass of the rotor, core and all: one number there, a range is refused", () => {
    const coax = { id: "kit-4", type: "Кабель", name: "РК 50-2-11", art: "РК 50-2-11", qty: 0.2 };
    const form = (kit: GenData, patch: Partial<Endpoint> = {}): GenState => { let S: GenState = { ...fresh(kit), tab: "inter" }; S.endpoints.forEach((ep, i) => { S = updateEndpoint(kit, S, ep.id, { connId: i ? "kit-2" : "kit-1", method: "solder", methodAuto: false, shieldStrip: "8", jacket: "15", ...patch }); }); return S; };
    const alone = data([coax, parts[1], parts[2]]), typed = form(alone, { solderStrip: "3–4" }), gen = makeGen(alone, typed);
    expect([gen.isCoaxWire_(typed.wires[0]), typed.endpoints.map((ep) => [ep.sdrTmpl, gen.usbEnd_(ep), gen.usbCores_(ep)])]).toEqual([true, [["SDR_USB_A_2.0", false, false], ["SDR_USB_A_2.0", false, false]]]);
    expect(gen.validate().error).toBe(`Поле «Диэлектрик А1»: ${WAS("3–4")}.`); // так поле называется у коаксиала
    // Новая карта: размеры USB-кабеля коаксиалу не засеваются — у него их задаёт технолог; форма не красная.
    expect([fresh(alone).endpoints.map((ep) => [ep.jacket || "", ep.solderStrip]), makeGen(alone, fresh(alone)).validate().error]).toEqual([[["", ""], ["", ""]], ""]);
    // Коаксиал и USB-кабель на одном разъёме: одно число и ротору, и ручной зачистке.
    const both = data([parts[0], coax, parts[1], parts[2]]), mixed = form(both, { solderStrip: "3–4" }), pair = makeGen(both, mixed), check = pair.validate();
    expect([check.error, mixed.wires.map((w) => pair.isCoaxWire_(w)), mixed.endpoints.map((ep) => [pair.usbEnd_(ep), pair.usbCores_(ep), pair.solderStripText_(ep)])]).toEqual(["", [false, true], [[true, false, "4"], [true, false, "4"]]]);
    expect((check.cfg.ops as Row[]).filter((op) => op.type === "cutWireStrip").map((op) => [(op.strip as Row).lenA, (op.strip as Row).coreA, (op.strip as Row).coreB])).toEqual([["15", undefined, undefined], ["15", "4", "4"]]);
    expect(JSON.stringify(check.cfg)).not.toContain("3–4");
  });

  /** Эти же две карты сервер проводит через лист ЭТК и разбор очереди резки: backend/tests/production/test_cutting_usb_strip.py. Обновить — записать
   *  `cutFixtureNow()` в __fixtures__/usbStripCut.json. */
  it("the cards the backend cutting test reads are the ones the generator builds (__fixtures__/usbStripCut.json)", () => {
    expect(JSON.parse(JSON.stringify(cutFixtureNow()))).toEqual(cutFixture);
  });

  it("another soldered connector and a crimped end keep one number: that length goes to the cutting machine", () => {
    const wires = data([{ id: "w", type: "Провод", name: "НВ4 1,5 красный", art: "НВ4 1,5 красный", qty: 0.4 }, { id: "x", type: "Соед", name: "XT60", art: "XT60", qty: 2 }], "Кабель 150мм");
    const xt = initState(wires);
    expect(makeGen(wires, updateEndpoint(wires, xt, xt.endpoints[0].id, { solderStrip: "3–4" })).validate().error).toBe(`Поле «Зачистка А1»: ${WAS("3–4")}.`);
    // тот же USB-разъём на одиночных проводах: жилы зачищает резка
    const loose = data([{ id: "w", type: "Провод", name: "МГТФ 0,12", art: "МГТФ 0,12", qty: 0.4 }, parts[1]], "Кабель 150мм"), usb = initState(loose);
    expect(makeGen(loose, updateEndpoint(loose, usb, usb.endpoints[0].id, { solderStrip: "3–4" })).validate().error).toBe(`Поле «Зачистка А1»: ${WAS("3–4")}.`);
    const crimp = data([wires.components[0], { id: "t", type: "Терминал", name: "НВИ 1,5-4", art: "НВИ 1,5-4", qty: 1 }], "Кабель 150мм"), lug = initState(crimp);
    expect(makeGen(crimp, updateEndpoint(crimp, lug, lug.endpoints[0].id, { otp: true, stripLen: "3–4" })).validate().error).toBe(`Поле «Зачистка А1»: ${WAS("3–4")}.`);
  });
});

describe("the field", () => {
  function Field({ range }: { range?: boolean }) {
    const [text, setText] = useState("");
    return <><NumInput unit="мм" range={range} aria-label="Зачистка А1" value={text} onChange={(event) => setText(event.target.value)} /><output data-testid="state">{text}</output></>;
  }
  const leave = (text: string) => { const input = screen.getByLabelText("Зачистка А1"); fireEvent.focus(input); fireEvent.change(input, { target: { value: text } }); fireEvent.blur(input); return input; };

  it("a hyphen typed by hand becomes the seed's dash on leaving; a wrong range is red with the reason", () => {
    render(<Field range />);
    expect(screen.getByLabelText("Зачистка А1")).toHaveAttribute("inputmode", "text"); // на цифровой клавиатуре планшета тире нет
    expect(leave("3-4")).toHaveValue("3–4");
    expect(screen.getByTestId("state")).toHaveTextContent("3–4");
    expect(leave("4–3")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByRole("alert")).toHaveTextContent("ожидается число или диапазон");
    expect(leave("1 000,5")).toHaveValue("1000,5");
  });

  it("a field without the rule refuses it as before and keeps its decimal keyboard", () => {
    render(<Field />);
    expect(leave("3-4")).toHaveAttribute("inputmode", "decimal");
    expect(screen.getByRole("alert")).toHaveTextContent(WAS("3-4"));
  });

  /** Генератор новой карты этого USB-кабеля; карты и справочники — пустые ответы сервера. */
  async function generator() {
    const kit: KitsetBom = { project: "P-1", index: "КБ1", name: "Кабель USB 180мм", run: "10", part_qty: "10", calc_source: "", calc_ops: [],
      components: parts.map((c) => ({ id: c.id, type: c.type, name: c.name, art: c.art, kd: "", qty: Number(c.qty) })) };
    const card = { id: "40000000-0000-0000-0000-000000000031", version: 1, project: "P-1", item_index: "КБ1", product_name: kit.name, source_calculation: "", deadline: null, status: "Черновик",
      revision: 0, manual_operation_keys: [], document: null, created_at: "2026-12-22T10:00:00+01:00", updated_at: "2026-12-22T10:00:00+01:00", issued_at: null } as unknown as ProjectTechcard;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const path = String(input);
      const body = path.split("?")[0] === "/api/techcards/templates" ? { metadata: null, items: TEMPLATES.map((t) => ({ ...t, code: t.id, name: "", steps: 1, tooling: 1 })) }
        : path.includes("/generator-draft") ? { draft: null } : path.includes("/assembly/drafts") ? { items: [] } : path === "/api/references/coax-cards" ? { cards: [] } : { metadata: null, columns: [], records: [], items: [] };
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    });
    const onBuild = vi.fn().mockResolvedValue(true);
    render(<TcGenerator card={card} busy={false} onBuild={onBuild} onDiscard={vi.fn()} kit={kit} />);
    return { field: await screen.findByLabelText("Зачистка А1"), onBuild };
  }
  async function save(onBuild: ReturnType<typeof vi.fn>) {
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 250)); });
    toCheck();
    fireEvent.click(await screen.findByRole("button", { name: "Сохранить черновик ЭТК" }));
    await waitFor(() => expect(onBuild).toHaveBeenCalledTimes(1));
    return onBuild.mock.calls[0][0] as Row;
  }

  it("in the generator: a new USB card opens without a red field and is saved with 3–4 мм", async () => {
    const { field, onBuild } = await generator();
    expect(field).toHaveValue("3–4");
    expect(field).not.toHaveAttribute("aria-invalid");
    expect(leave("3-4")).toHaveValue("3–4");
    expect(strips(await save(onBuild))[0]).toMatchObject({ coreA: "3–4" });
  });

  it("in the generator: without the rotor the field shows the one number the machine gets and refuses a range", async () => {
    const { field, onBuild } = await generator();
    fireEvent.click(screen.getByRole("switch", { name: /Роторный станок/ }));
    expect(field).toHaveValue("4");
    expect(field).not.toHaveAttribute("aria-invalid");
    expect(leave("3-4")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByRole("alert")).toHaveTextContent(WAS("3-4"));
    expect(leave("3")).not.toHaveAttribute("aria-invalid");
    expect(cuts(await save(onBuild))).toEqual([["3", "4"]]);
  });
});
