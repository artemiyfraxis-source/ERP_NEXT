import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TcGenerator } from "./TcGenerator";
import type { KitsetBom, ProjectTechcard } from "./api";
import { formConfig, stateFromConfig } from "./genConfigRestore";
import { CRIMP_BOTH_, cutterStrip_, GEN_RULES_, initState, makeGen, terFromFields, updateEndpoint, withEndNames_, type Comp, type Endpoint, type GenData, type GenState, type TerRec } from "./tcGenLogic";
import { checkList, toCheck } from "./test/pressBuild";
import cutFixture from "./__fixtures__/terStripCut.json";

/*
 * БД.ТЕР пишет длину зачистки диапазоном с чертежа изготовителя («3,0 - 3,5», «5–6»), а станок резки ставит одно число — большее (владелец 07.12: «5–6» под
 * наконечник → 6). Диапазон уходил в резку текстом: в очереди резки было «нет в ЭТК: длина зачистки». Человеку, который зачищает жилы руками, — диапазон.
 * База выдуманная; состав пишет «НВИ 2,5-4», база — «НВИ 2.5-4».
 */
type Row = Record<string, unknown>;
const TEMPLATES = ([["Резка", ["CUT_WIRE_auto", "CUT_WIRE+1strip", "CUT_WIRE+2strip", "CUT_WIRE+1crimp", "CUT_WIRE+2crimp", "CUT_COAX+2strip"]], ["Разделка", ["STRIP_WIRE", "STRIP_CABLE"]], ["Опрессовка терминалов", ["PRS_TERMINAL_auto"]], ["Опрессовка наконечников", ["PRS_HKИ/НВИ/РПИ"]],
  ["Монтаж терминалов", ["INS_terminal_2.50"]], ["Пайка", ["SDR_DB"]]] as const).flatMap(([category, codes]) => codes.map((code) => ({ id: code, title: `${code} | ${code}`, category })));
const row = (article: string, strip: string, applicator = ""): TerRec => terFromFields(article, { terArticle: article, terStrip: strip, terApplicator: applicator, terStep: "2,5" });
const BASE = [row("НВИ 2.5-4", "5–6", "M32"), row("КТ-1.5", "2,0 - 2,5", "S11/A7"), row("КТ-20", "3,0 - 3,5", "S1/A2"), row("КТ-30", "6,35 - 7,62 (справочно)"), row("КТ-40", "2,8")];
const wire = (id: string, art: string): Comp => ({ id, type: "Провод", name: art, art, qty: 0.18 });
const WIRES = [wire("red", "МГТФ 0,2 красный"), wire("black", "МГТФ 0,2 черный")], CABLE: Comp = { id: "cab", type: "Кабель", name: "LiYY 2x0,25", art: "LiYY 2x0,25", qty: 0.18 };
const data = (wires: Comp[], a: string, b: string, terRecords = BASE): GenData => ({ components: [...wires, { id: "hub", type: "Соед", name: "Колодка К-2", art: "Колодка К-2", qty: 1 }, { id: "plug", type: "Соед", name: "Вилка В-2", art: "Вилка В-2", qty: 1 },
  { id: "ta", type: "Терминал", name: a, art: a, qty: 2 }, { id: "tb", type: "Терминал", name: b, art: b, qty: 2 }], assemblyInfo: { "Индекс": "КБ1", "Наименование": "Жгут опытный 180мм", "Кол-во": "10" }, projectNo: "П-1", itemIndex: "КБ1", partQty: 10,
  templates: TEMPLATES, ops: [], terRecords, coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [] });
/** Новая карта: терминал `a` у «А», `b` у «Б»; `ends` — отметки обоих концов. */
function form(D: GenData, ends: Partial<Endpoint> = {}, patch: Partial<GenState> = {}): GenState {
  let S: GenState = { ...withEndNames_({ ...initState(D), genRules: GEN_RULES_ }), ...patch };
  S.endpoints.forEach((ep) => { S = updateEndpoint(D, S, ep.id, { method: "crimp", connId: ep.side === "A" ? "hub" : "plug", termId: ep.side === "A" ? "ta" : "tb", ...ends }); });
  return S;
}
const PATHS: Array<[keyof typeof cutFixture, GenData, (D: GenData) => GenState, [string, string]]> = [
  ["crimpAtCut", data(WIRES, "КТ-1,5", "КТ-20"), (D) => form(D, {}, { crimpCut: true, crimpCutManual: true, crimpCutSide: CRIMP_BOTH_ }), ["2,5", "3,5"]],
  ["otp", data(WIRES, "НВИ 2,5-4", "КТ-20"), (D) => form(D, { otp: true }), ["6", "3,5"]],
  ["double", data(WIRES, "КТ-30", "КТ-20"), (D) => form(D, { double: true }), ["7,62", "3,5"]],
  // Кабель без роторного станка: сама резка — без зачистки, длины «Без зачистки (ОТП)» — в общей разделке сборки.
  ["common", data([CABLE], "КТ-30", "КТ-20"), (D) => form(D, { otp: true }, { rotor: false }), ["7,62", "3,5"]],
];
const cutFixtureNow = () => Object.fromEntries(PATHS.map(([name, D, make]) => [name, makeGen(D, make(D)).validate().cfg]));
/** Что получит станок: зачистка своей операции резки, а нет её — общая разделка сборки. */
const cutOf = (cfg: Row) => { const strip = ((cfg.ops as Row[]).find((op) => /^cutWire/.test(String(op.type)))!.strip ?? cfg.strip) as Row; return [strip.lenA, strip.lenB]; };

afterEach(() => { cleanup(); vi.restoreAllMocks(); window.localStorage.clear(); });

describe("one number for the cutting machine", () => {
  it.each([["3,0 - 3,5", "3,5"], ["5–6", "6"], ["2,50—3,50", "3,50"], ["6,35 - 7,62 (справочно)", "7,62"], ["3 - 3", "3"], ["3,5 - 3,0", "3,5"], ["2.9 - 3.4 мм", "3.4"], ["2,8", "2,8"], ["2,8 (справочно)", "2,8"], ["—", "—"], ["", ""],
    ["по месту", "по месту"], ["3 - 4 - 5", "3 - 4 - 5"]])("«%s» → «%s»", (text, number) => expect(cutterStrip_(text)).toBe(number));

  it.each(PATHS)("%s: the larger end of each range", (_name, D, make, numbers) => {
    const S = make(D), check = makeGen(D, S).validate();
    expect([check.error, cutOf(check.cfg)]).toEqual(["", numbers]);
    // Ни одного диапазона базы во всей сборке: ни в разделке, ни в названиях.
    expect(BASE.map((rec) => rec.strip).filter((strip) => /[-–]/.test(strip) && JSON.stringify(check.cfg).includes(strip))).toEqual([]);
  });

  it("a number typed at the connector goes as typed; a plain number of the base goes as the base writes it", () => {
    const D = data(WIRES, "КТ-40", "КТ-20");
    let S = form(D, { otp: true });
    expect(cutOf(makeGen(D, S).validate().cfg)).toEqual(["2,8", "3,5"]);
    S = updateEndpoint(D, S, S.endpoints.find((ep) => ep.side === "B")!.id, { stripLen: "3,2" });
    expect(cutOf(makeGen(D, S).validate().cfg)).toEqual(["2,8", "3,2"]);
  });

  it("the cores of a jacketed cable are stripped by a person: the range stays there, and the jacket is one number", () => {
    const D = data([CABLE], "КТ-30", "КТ-20");
    const hand = (rotor: boolean) => { const S = form(D, {}, { rotor }), gen = makeGen(D, S); return { labels: gen.getActiveOps().filter((op) => op.type === "stripCable").map((op) => op.label), machine: S.endpoints.map(gen.cutterStrips_) }; };
    expect(hand(true)).toEqual({ machine: [false, false], labels: ["Зачистка жил под обжим А1 (6,35 - 7,62 (справочно) мм) — 2 шт", "Зачистка жил под обжим Б1 (3,0 - 3,5 мм) — 2 шт"] });
    expect(hand(false).labels).toEqual(["Разделка кабеля под обжим А1 (оболочка 20 мм, жилы 6,35 - 7,62 (справочно) мм) — 1 конц.", "Разделка кабеля под обжим Б1 (оболочка 20 мм, жилы 3,0 - 3,5 мм) — 1 конц."]);
  });

  /** Эти же карты сервер проводит через лист ЭТК, очередь резки и номинал ОБ.019: backend/tests/production/test_cutting_ter_strip.py. Обновить — записать
   *  `cutFixtureNow()` в __fixtures__/terStripCut.json. */
  it("the cards the backend cutting test reads are the ones the generator builds (__fixtures__/terStripCut.json)", () => {
    expect(JSON.parse(JSON.stringify(cutFixtureNow()))).toEqual(cutFixture);
  });
});

describe("«Проверить» lets no word into a number the machine takes", () => {
  const bad = (text: string) => `Поле «Зачистка А1»: «${text}» — не число: введите число, например 150,5.`;
  const D = (strip: string, wires = WIRES) => data(wires, "КТ-9", "КТ-20", [...BASE, row("КТ-9", strip, "A9")]);

  it.each(PATHS.map(([name, base, make]) => [name, base, make] as const))("%s: the base has words where the length should be", (_name, base, make) => {
    const wires = base.components.filter((c) => c.type === "Провод" || c.type === "Кабель"), broken = D("по месту", wires), check = makeGen(broken, make(broken)).validate();
    expect([check.field, check.error]).toEqual(["Зачистка А1", bad("по месту")]);
    // Своё число у разъёма решает дело.
    const S = make(broken), typed = updateEndpoint(broken, S, S.endpoints[0].id, { stripLen: "4" });
    expect(makeGen(broken, typed).validate().error).toBe("");
  });

  it("where no machine takes it, the same words hold nobody back: the press strips a wire itself, a person strips the cores", () => {
    expect(makeGen(D("по месту"), form(D("по месту"))).validate().error).toBe("");
    const cable = D("по месту", [CABLE]);
    expect(makeGen(cable, form(cable, {}, { rotor: true })).validate().error).toBe("");
  });

  it("a length typed at an end that lost its terminal, and the jacket at a crimped end, are checked too: the cut takes both", () => {
    const wires = data(WIRES, "КТ-1,5", "КТ-20"), lone = form(wires, { otp: true, termId: "", stripLen: "3,5," });
    expect(makeGen(wires, lone).validate().error).toBe(bad("3,5,"));
    const cable = data([CABLE], "КТ-1,5", "КТ-20"), jacket = form(cable, { jacket: "15,," });
    expect(makeGen(cable, jacket).validate().error).toBe("Поле «Разделка оболочки А1»: «15,,» — не число: введите число, например 150,5.");
  });

  it("the layers of a coax have their own fields: the braid is checked and each is called as on the form", () => {
    const coax: Comp = { id: "cab", type: "Кабель", name: "РК 50-2-11", art: "РК 50-2-11", qty: 0.18 }, kit = data([coax], "КТ-1,5", "КТ-20");
    const problem = (patch: Partial<Endpoint>) => {
      let S: GenState = { ...form(kit), tab: "inter" };
      S.endpoints.forEach((ep) => { S = updateEndpoint(kit, S, ep.id, { method: "solder", jacket: "15", shieldStrip: "8", solderStrip: "4", ...patch }); });
      const gen = makeGen(kit, S), check = gen.validate();
      return [S.wires.map(gen.isCoaxWire_), check.field ?? check.error];
    };
    expect([problem({}), problem({ shieldStrip: "8–9" }), problem({ solderStrip: "3-4" })]).toEqual([[[true], ""], [[true], "Оплётка А1"], [[true], "Диэлектрик А1"]]);
  });
});

describe("a card without a saved form", () => {
  it("the number the machine took from the base is the base's own length, not a typed one; a typed one stays typed", () => {
    for (const [, D, make] of PATHS) {
      const S = make(D), config = formConfig(D, S)!, back = stateFromConfig(D, config, { ms: Infinity })!;
      expect([back.lost, back.S.endpoints.map((ep) => ep.stripLen || ""), formConfig(D, back.S)]).toEqual([[], ["", ""], config]);
    }
    const [, D, make] = PATHS[1], typed = updateEndpoint(D, make(D), "b1", { stripLen: "3,2" }), back = stateFromConfig(D, formConfig(D, typed), { ms: Infinity })!;
    expect([back.lost, back.S.endpoints.map((ep) => ep.stripLen || "")]).toEqual([[], ["", "3,2"]]);
  });

  it("a card built with the range in its cut opens without a red field and rebuilds with the number", () => {
    const [, D, make] = PATHS[1], config = JSON.parse(JSON.stringify(formConfig(D, make(D)))) as Row;
    const old = { a: true, b: true, lenA: "5–6", lenB: "3,0 - 3,5" };
    Object.assign((config.ops as Row[])[0].strip as Row, old); Object.assign(config.strip as Row, old);
    const back = stateFromConfig(D, config, { ms: Infinity })!, check = makeGen(D, back.S).validate();
    expect([back.S.endpoints.map((ep) => ep.stripLen || ""), check.error, cutOf(check.cfg)]).toEqual([["", ""], "", ["6", "3,5"]]);
    // Диапазон был другой, чем в базе сейчас, — остаётся длина карты, одним числом, и об этом сказано.
    Object.assign((config.ops as Row[])[0].strip as Row, { lenB: "4,0 - 4,5" }); Object.assign(config.strip as Row, { lenB: "4,0 - 4,5" });
    const other = stateFromConfig(D, config, { ms: Infinity })!;
    expect([other.S.endpoints.map((ep) => ep.stripLen || ""), makeGen(D, other.S).validate().error, other.lost.filter((line) => line.startsWith("зачистка у конца Б1"))]).toEqual([["", "4,5"], "",
      ["зачистка у конца Б1 — 4,5 мм по карте, в БД.ТЕР у «КТ-20» — 3,0 - 3,5 мм; в форме оставлено по карте"]]);
  });

  it("the cores a person strips keep the number the technologist gave instead of the base's range", () => {
    const D = data([CABLE], "КТ-30", "КТ-20"), S = updateEndpoint(D, form(D), "b1", { stripLen: "3,5" }), config = formConfig(D, S)!, back = stateFromConfig(D, config, { ms: Infinity })!;
    expect([back.S.endpoints.map((ep) => ep.stripLen || ""), formConfig(D, back.S)]).toEqual([["", "3,5"], config]);
  });
});

describe("on the form", () => {
  /** Генератор новой карты; в базе — «КТ-1.5», в составе — «КТ-1,5». Что записано в базу, — в `sent`. */
  async function open(strip: string, cable: Comp = WIRES[0]) {
    const sent: string[] = [], fields = { terArticle: "КТ-1.5", terStrip: strip, terLPlus: "4", terApplicator: "S19", terStep: "2,5" };
    vi.spyOn(window, "confirm").mockImplementation((text) => { sent.push(`вопрос: ${text}`); return true; });
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const path = String(input), method = init?.method ?? "GET";
      let body: unknown = { metadata: null, columns: [], records: [], items: [], series: [], cards: [], by_section: [], applicator: "", crimp_height: "", pull_force: "" };
      if (path.split("?")[0] === "/api/techcards/templates") body = { metadata: null, items: TEMPLATES.map((t) => ({ ...t, code: t.id, side: "", name: t.id, steps: 1, tooling: 1 })) };
      if (path.startsWith("/api/references/tech-operations")) {
        if (method !== "GET") sent.push(`${method} ${path.split("/").at(-1)} ${init!.body}`);
        body = method === "PATCH" ? { id: "t1", tab: "ter", display_text: "", source_sheet: "", fields: { ...fields, terLMinus: "3" } }
          : { metadata: null, columns: [], records: /tab=ter(&|$)/.test(path) ? [{ id: "t1", tab: "ter", display_text: "", source_sheet: "", fields }] : [] };
      }
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    });
    const kit: KitsetBom = { project: "P-1", index: "КБ1", name: "Жгут опытный 180мм", run: "10", part_qty: "10", calc_source: "", calc_ops: [],
      components: [cable, { id: "ta", type: "Терминал", name: "КТ-1,5", art: "КТ-1,5", qty: 2 }, { id: "hub", type: "Соед", name: "Колодка К-2", art: "Колодка К-2", qty: 2 }].map((c) => ({ ...c, kd: "" }) as KitsetBom["components"][number]) };
    const card = { id: "40000000-0000-0000-0000-000000000071", version: 1, project: "P-1", item_index: "КБ1", product_name: kit.name, source_calculation: "", deadline: null, status: "Черновик", revision: 0, manual_operation_keys: [], document: null,
      created_at: "2026-12-23T10:00:00+01:00", updated_at: "2026-12-23T10:00:00+01:00", issued_at: null } as unknown as ProjectTechcard;
    render(<TcGenerator card={card} busy={false} onBuild={vi.fn().mockResolvedValue(true)} onDiscard={vi.fn()} kit={kit} />);
    const end = within(await screen.findByLabelText("Нормы терминала А1"));
    return { sent, end, field: () => screen.getByLabelText("Зачистка А1") };
  }
  const preStripped = () => fireEvent.click(screen.getAllByLabelText(/^Без зачистки \(OTP\)/)[0]);

  it("the field shows the number the machine will be set to, with the base's range beside it", async () => {
    const { field, end } = await open("2,0 - 2,5");
    expect(screen.queryByText(/нет в БД\.ТЕР/)).not.toBeInTheDocument();
    // Провод зачищает пресс — длина, какой её пишет база.
    expect([field().getAttribute("placeholder"), end.getByText("из БД").textContent]).toEqual(["2,0 - 2,5", "из БД"]);
    preStripped();
    expect([field().getAttribute("placeholder"), end.getByText("из БД 2,0–2,5").closest("label")!.title]).toEqual(["2,5", "В БД.ТЕР — 2,0–2,5 мм. Станок резки ставит одно число: большее."]);
    // Число из базы — не своя длина: писать его поверх диапазона не предлагается.
    expect(end.queryByRole("button", { name: "Записать в БД" })).not.toBeInTheDocument();
    fireEvent.change(field(), { target: { value: "3" } });
    expect(end.queryByText(/^из БД/)).not.toBeInTheDocument();
  });

  it("«Записать в БД» changes the row the base has, whatever sign it is written with, and adds no second one", async () => {
    const { sent, end } = await open("2,0 - 2,5");
    fireEvent.change(end.getByLabelText("L− А1"), { target: { value: "3" } });
    fireEvent.click(end.getByRole("button", { name: "Записать в БД" }));
    await end.findByText(/^Записано в БД\.ТЕР/);
    expect(sent).toEqual([`PATCH t1 ${JSON.stringify({ edits: [{ field: "terLMinus", old: "", value: "3" }] })}`]);
  });

  it("words instead of a length stop «Проверить ЭТК» at the field; a number typed there lets it go", async () => {
    const { field } = await open("по месту");
    preStripped();
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 250)); });
    toCheck();
    expect(checkList()).toHaveTextContent("Поле «Зачистка А1»: «по месту» — не число: введите число, например 150,5.");
    fireEvent.click(within(checkList()).getByRole("button", { name: "Исправить…" }));
    await waitFor(() => expect(field()).toHaveFocus());
    fireEvent.change(field(), { target: { value: "4" } });
    toCheck();
    expect(checkList()).not.toHaveTextContent("не число");
  });

  it("a wrong number left from before the terminal was taken off, or from soldering, still has its field to be corrected in", async () => {
    const { field } = await open("2,0 - 2,5", CABLE), jacket = () => screen.getByLabelText("Разделка оболочки А1");
    const fix = async (text: string, get: () => HTMLElement) => {
      toCheck();
      expect(checkList()).toHaveTextContent(text);
      fireEvent.click(within(checkList()).getAllByRole("button", { name: /^(К полю|Исправить…)$/ })[0]);
      await waitFor(() => expect(get()).toHaveFocus());
      fireEvent.change(get(), { target: { value: "" } });
      expect(get()).toBeInTheDocument(); // пока поле пустое, оно не пропадает из-под рук
      fireEvent.change(get(), { target: { value: "15" } });
    };
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 250)); });
    fireEvent.change(screen.getByLabelText("Кабель 1"), { target: { value: "cab" } });
    // Своей разделки оболочки у обжимного конца нет — поля тоже.
    expect(screen.queryByLabelText("Разделка оболочки А1")).not.toBeInTheDocument();
    const method = within(screen.getByRole("radiogroup", { name: "Монтаж А1" }));
    fireEvent.click(method.getByRole("radio", { name: "Пайка" }));
    fireEvent.change(jacket(), { target: { value: "15,," } });
    fireEvent.click(method.getByRole("radio", { name: "Обжим" }));
    await fix("Поле «Разделка оболочки А1»: «15,,» — не число", jacket);

    preStripped();
    fireEvent.change(field(), { target: { value: "3,5," } });
    fireEvent.change(screen.getByLabelText("Терминал А1"), { target: { value: "" } });
    await fix("Поле «Зачистка А1»: «3,5,» — не число", field);
    toCheck();
    expect(checkList()).not.toHaveTextContent("не число");
  });
});
