import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { TcGenerator, opFingerprint } from "./TcGenerator";
import type { KitsetBom, ProjectTechcard } from "./api";
import coaxCard from "./fixtures/coaxSmaRg316Rev1.json";
import { toCheck } from "./test/pressBuild";
import { formConfig } from "./genConfigRestore";
import { genSnapshot } from "./genBuildState";
import { generatorData, refsFromRecords } from "./tcGenBatch";
import { acceptedEntries, collectChecks, openDocumentWarnings, opWithoutCardWarning, splitFormWarnings, wiringWarnings } from "./tcGenCheck";
import { addEndpoint, complexByHand, GEN_RULES_LETTERS_, initState, makeGen, switchGenTab, toggleLengthMode, updateEndpoint, withEndNames_, type GenData, type GenState } from "./tcGenLogic";
import { assignPinJoined } from "./tcGenSplices";
import { rebuildRefs, runRebuild, timeFingerprint, type RebuildItem, type RebuildRefs, type RebuildResult } from "./tcGenRebuild";

/* Пересборка выданной ЭТК без браузера обязана отправить ровно то, что отправила бы форма, открытая на этой карте: здесь
   форма настоящая (TcGenerator), справочники и карты — выдуманные. */

type Row = Record<string, unknown>;
const refs: RebuildRefs = {
  templates: [
    { id: "cut", title: "CUT_WIRE_auto | Резка", category: "Резка" },
    { id: "strip2", title: "CUT_WIRE+2strip | Резка с разделкой", category: "Резка" },
    { id: "crimp2", title: "CUT_WIRE+2crimp | Резка с обжимом", category: "Резка" },
    { id: "prs", title: "PRS_TERMINAL_auto | Опрессовка терминалов", category: "Опрессовка терминалов" },
    { id: "press", title: "PRS_TERMINAL_press | Опрессовка терминалов без зачистки", category: "Опрессовка терминалов" },
    { id: "ins", title: "INS_terminal_2.50 | Монтаж терминалов", category: "Монтаж терминалов" },
    ...["CUT_COAX_auto", "STRIP_COAX_auto", "SDR_COAX_pin", "PRS_SLEEVE_coax", "INS_SLEEVE_coax", "INS_housing_COAX", "CUT_TUT_short", "INS_TUT", "HEAT_TYT_short", "CTRL_VSWR_coax"]
      .map((code) => ({ id: code.toLowerCase(), title: `${code} | ${code}`, category: "Коакс" })),
  ],
  op: [
    { opNumber: "CUT_WIRE_auto", opName: "Резка", tOp: "3,5", tPrep: "180", tMachine: "3,5" },
    { opNumber: "CUT_WIRE+2strip", opName: "Резка с разделкой", tOp: "6,5", tPrep: "600", tMachine: "6,5" },
    { opNumber: "CUT_WIRE+2crimp", opName: "Резка с обжимом", tOp: "4,8", tPrep: "900", tMachine: "4,8" },
    { opNumber: "PRS_TERMINAL_auto", opName: "Опрессовка", tOp: "6", tPrep: "1800", tMachine: "3" },
    { opNumber: "INS_terminal_2.50", opName: "Монтаж", tOp: "8", tPrep: "120", tMachine: "" },
  ],
  ter: [{ id: "t1", fields: { terArticle: "SXH-001T-P0.6", terLPlus: "5", terLMinus: "2,75", terStep: "2.50", terApplicator: "S12", terStrip: "2,5" }, ter_kind: "contact" },
    { id: "t2", fields: { terArticle: "SYM-001T-P0.6", terLPlus: "4", terLMinus: "2", terStep: "2.50", terApplicator: "A7", terStrip: "2,5" }, ter_kind: "contact" }],
  coax: [], kab_coax: [], wire_dia: [{ AWG: "26", "ГОСТ": "0,12", "Ø жилы": "0,41", UL1061: "—", "МГТФ": "0,9" }], prov: [], mat: [], coax_cards: [],
};
const kit = (extra: KitsetBom["components"] = [], index = "КБ1"): KitsetBom => ({
  project: "900К.", index, name: "Жгут XHP 150мм", run: "10", part_qty: "10", calc_source: "", calc_ops: [],
  components: [
    Object.assign({ id: "kit-0", kd: "", type: "Провод", name: "МГТФ 0,12", art: "МГТФ 0,12", qty: 0.3 }, { unit: "м" }), // единицу строки отдаёт сервер
    { id: "kit-1", kd: "", type: "Терминал", name: "Контакт XH", art: "SXH-001T-P0.6", qty: 4 },
    { id: "kit-2", kd: "", type: "Соед", name: "Колодка XH 2", art: "XHP-2", qty: 2 },
    ...extra,
  ],
});
const card = (build_config: Row | null, operations: Row[] = []): ProjectTechcard => ({
  id: "40000000-0000-0000-0000-000000000090", version: 3, project: "900К.", item_index: "КБ1", product_name: "Жгут XHP 150мм", source_calculation: "", deadline: null,
  status: build_config ? "Выдана" : "Черновик", revision: build_config ? 2 : 0, manual_operation_keys: [],
  document: build_config ? { kit: {}, operations, warnings: [], build_config } : null,
  created_at: "2026-12-18T08:00:00+01:00", updated_at: "2026-12-18T08:00:00+01:00", issued_at: build_config ? "2026-12-18T08:00:00+01:00" : null,
});
const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
const plain = <T,>(value: T): T => JSON.parse(JSON.stringify(value)) as T;

/** Справочники, которые форме отдаёт сервер. */
let library: RebuildRefs = refs;
beforeEach(() => {
  library = refs;
  window.localStorage.clear();
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/techcards/templates") return json({ metadata: null, items: library.templates.map((t) => ({ ...t, code: t.title.split(" | ")[0], name: "", steps: 1, tooling: 1 })) });
    if (path.startsWith("/api/references/tech-operations?")) {
      const tab = new URLSearchParams(path.split("?")[1]).get("tab");
      const rows = tab === "ter" ? library.ter : tab === "op" ? library.op.map((fields, i) => ({ id: `op${i}`, fields })) : [];
      return json({ metadata: null, columns: [], records: rows.map((row) => ({ tab, display_text: "", source_sheet: "", ...row })) });
    }
    if (path === "/api/references/wire-dia") return json({ columns: [], series: [], records: refs.wire_dia.map((fields, i) => ({ id: `w${i}`, display_text: "", source_sheet: "", fields })) });
    if (path === "/api/references/technology/resolve-terminal") return json({ applicator: "S12", crimp_height: "", pull_force: "", by_section: [] });
    if (path === "/api/references/coax-cards") return json({ cards: [] });
    if (path.includes("/generator-draft")) return json({ draft: null });
    if (path.includes("/assembly/drafts")) return json({ items: [] });
    return json({ metadata: null, columns: [], records: [], items: [] });
  });
});
afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); });

/** Что отправит настоящая форма, открытая на карте и сразу отправленная на сохранение (`edit` — правка до отправки). */
async function formSends(shown: ProjectTechcard, bom: KitsetBom, edit?: () => Promise<void>): Promise<Row> {
  const onBuild = vi.fn().mockResolvedValue(true);
  const view = render(createElement(TcGenerator, { card: { ...shown, status: "Черновик" }, busy: false, onBuild, onDiscard: vi.fn(), kit: bom }));
  await screen.findByRole("button", { name: "Проверить ЭТК" });
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 250)); });
  if (edit) await edit();
  toCheck();
  fireEvent.click(screen.getByRole("button", { name: "Сохранить черновик ЭТК" }));
  await waitFor(() => expect(onBuild).toHaveBeenCalledTimes(1));
  view.unmount();
  return plain(onBuild.mock.calls[0][0] as Row);
}
const replay = (shown: ProjectTechcard, bom: KitsetBom, given: RebuildRefs = refs): RebuildResult =>
  plain(runRebuild({ mode: "rebuild", refs: given, items: [{ key: "1", item_index: shown.item_index, bom: bom as RebuildItem["bom"], document: shown.document as Row }] }).items[0]);

const opKeys = (config: Row | null) => ((config?.ops as Row[]) || []).map((op) => op.opKey);

const data = () => generatorData(refsFromRecords(refs), kit() as never);
/** «Сложная сборка»: провод 420 мм, терминалы на обоих концах, обозначения по чертежу. */
function harness(): GenState {
  const D = data();
  let S = complexByHand(switchGenTab(initState(D), "complex"));
  if (!S.endpoints.some((e) => e.side === "A")) S = addEndpoint(S, "A");
  if (!S.endpoints.some((e) => e.side === "B")) S = addEndpoint(S, "B");
  const [a, b] = [S.endpoints.find((e) => e.side === "A")!, S.endpoints.find((e) => e.side === "B")!];
  S = updateEndpoint(D, S, a.id, { label: "X1", connId: "kit-2", termId: "kit-1", termAuto: false, otp: true, stripLen: "2,5" });
  S = updateEndpoint(D, S, b.id, { label: "X2", connId: "", termId: "kit-1", termAuto: false, otp: true, stripLen: "2,5" });
  return { ...toggleLengthMode({ ...S, wires: [{ idx: 0, compId: "kit-0", length: 420, qty: 2 }], nextWireIdx: 1 }, 0), mark: false, markRows: [] };
}

describe("пересборка выданной ЭТК повторяет форму", () => {
  it("карта со снимком формы: та же сборка, введённое время на месте с отпечатком", async () => {
    const prs = () => screen.getByLabelText(/^Подготовка, сек: Опрессовка терминалов А1/) as HTMLInputElement;
    const built = await formSends(card(null), kit(), async () => {
      fireEvent.click(screen.getByRole("tab", { name: "Межплатная" }));
      await waitFor(() => expect(prs()).toHaveValue("1800"));
      fireEvent.change(prs(), { target: { value: "77" } });
    });
    const issued = card(built);
    const result = replay(issued, kit());
    expect(result).toMatchObject({ from: "form", error: "", lost: [], dropped: [] });
    expect(result.config).toEqual(await formSends(issued, kit()));
    expect((result.config!.ops as Row[]).find((op) => op.opKey === "prsTermA1")).toMatchObject({ tPrep: "77" });
  });

  it("время без отпечатка принимается, чужой отпечаток снимает время — как в форме", async () => {
    const built = await formSends(card(null), kit(), async () => {
      fireEvent.click(screen.getByRole("tab", { name: "Межплатная" }));
      fireEvent.change(await screen.findByLabelText(/^Подготовка, сек: Опрессовка терминалов А1/), { target: { value: "77" } });
    });
    const with_ = (edit: (entry: Row) => void) => {
      const copy = plain(built);
      Object.values((copy.gen_state as { S: { times: Record<string, Row> } }).S.times).forEach(edit);
      return card(copy);
    };
    const old = with_((entry) => { delete entry.fp; });
    expect(replay(old, kit()).config).toEqual(await formSends(old, kit()));
    const foreign = with_((entry) => { entry.fp = "другая операция"; });
    const dropped = replay(foreign, kit());
    expect(dropped.config).toEqual(await formSends(foreign, kit()));
    expect(dropped.dropped).toEqual([expect.stringMatching(/изменились разъём, терминал или число — введённое время снято/)]);
    expect((dropped.config!.ops as Row[]).find((op) => op.opKey === "prsTermA1")).toMatchObject({ tPrep: "1800" });
  });

  it("«Сложная сборка» со снимком и карта без него: то, что отправила бы форма", async () => {
    const S = harness();
    const config = formConfig(data(), S)!;
    const withForm = card({ ...config, gen_state: genSnapshot(data().components, S, {}, {}) });
    const result = replay(withForm, kit());
    expect(result.from).toBe("form");
    expect(result.config).toEqual(await formSends(withForm, kit()));

    const bare = card(plain(config));
    const restored = replay(bare, kit());
    expect(restored.from).not.toBe("form");
    expect(restored.config).toEqual(await formSends(bare, kit()));
    expect(opKeys(restored.config)).toEqual(opKeys(config));
  });

  it("коаксиальная карта: контроль КСВН и состав — из её сборки", async () => {
    const config = plain((coaxCard as { document: { build_config: Row } }).document.build_config);
    const coax = config.coax as Row, a = coax.sideA as Row;
    const bom: KitsetBom = { ...kit(), name: "Коаксиальный кабель 100мм", components: [
      { id: "kit-0", kd: "", type: "Кабель", name: String(coax.cableName || coax.cableArt), art: String(coax.cableArt), qty: 0.1 },
      { id: "kit-1", kd: "", type: "Соед", name: String(a.connName || a.article), art: String(a.article), qty: 2 },
    ] };
    const issued = card(config);
    const result = replay(issued, bom);
    expect(result.error).toBe("");
    expect(result.config).toEqual(await formSends(issued, bom));
    expect((result.config!.coax as Row).cableLength).toBe(coax.cableLength);
  });
});

describe("введённое время у конца «Б» (правила 7) одинаково видят форма и пересборка", () => {
  type Time = { tPrep: string; fp?: string };
  const timeOf = (config: unknown) => ((config as Row).gen_state as { S: { times: Record<string, Time> } }).S.times.prsTermB1;
  const prepOf = (config: Row | null) => (config!.ops as Row[]).find((op) => op.opKey === "prsTermB1")!.tPrep;
  /** Карта, выпущенная формой: подготовка опрессовки Б1 введена руками — 77 с вместо 1800. `edit` — запись введённого времени до выпуска. */
  async function issuedAtB(edit: (time: Time) => void = () => undefined): Promise<ProjectTechcard> {
    const built = await formSends(card(null), kit(), async () => {
      fireEvent.click(screen.getByRole("tab", { name: "Межплатная" }));
      fireEvent.change(await screen.findByLabelText(/^Подготовка, сек: Опрессовка терминалов Б1/), { target: { value: "77" } });
    });
    edit(timeOf(built));
    return card(built);
  }

  it("введено в форме — пересборка не снимает, запись времени та же", async () => {
    const issued = await issuedAtB(), result = replay(issued, kit());
    expect(result).toMatchObject({ from: "form", error: "", lost: [], dropped: [] });
    expect(result.config).toEqual(await formSends(issued, kit()));
    expect([prepOf(result.config), timeOf(result.config)]).toEqual(["77", timeOf(issued.document!.build_config)]);
  });

  it("отпечаток поставила пересборка — форма не снимает", async () => {
    const stamped = timeOf((await issuedAtB()).document!.build_config).fp;
    const old = await issuedAtB((time) => { delete time.fp; }), result = replay(old, kit());
    expect([result.dropped, prepOf(result.config), timeOf(result.config).fp]).toEqual([[], "77", stamped]);
    const again = card(result.config);
    expect(await formSends(again, kit())).toEqual(result.config);
    expect(replay(again, kit())).toMatchObject({ dropped: [], config: result.config });
  });

  /** Карты правил 7 с операциями, где буква конца стоит в названии иначе: ключ операции, её название, состав и сборка. */
  type Other = { key: string; label: string; bom: KitsetBom; config: Row };
  const saved = (bom: KitsetBom, form: (D: GenData) => GenState): Row => {
    const D = generatorData(refsFromRecords(refs), bom as never), S = form(D);
    return { ...formConfig(D, S)!, gen_state: genSnapshot(D.components, S, {}, {}) };
  };
  const others: Array<[string, () => Other]> = [
    ["группа одинаковых концов «× N»", () => ({ key: "prsTermB1G", label: "Опрессовка терминалов Б1, Б2 × 2", bom: kit(), config: saved(kit(), (D) => {
      let S = complexByHand(switchGenTab(initState(D), "complex"));
      for (const side of ["A", "B", "B"] as const) S = addEndpoint(S, side);
      const [a, b1, b2] = [S.endpoints.find((e) => e.side === "A")!, ...S.endpoints.filter((e) => e.side === "B")];
      S = { ...S, genRules: 7, endpoints: [a, b1, b2], wires: [{ idx: 0, compId: "kit-0", length: 420, qty: 2 }], nextWireIdx: 1, mark: false, markRows: [] };
      for (const ep of [a, b1, b2]) S = updateEndpoint(D, S, ep.id, { connId: "kit-2", termId: "kit-1", termAuto: false, method: "crimp" });
      return [[a, 0, 1], [a, 1, 2], [b1, 0, 1], [b2, 1, 1]].reduce((form, [ep, unit, pin]) => assignPinJoined(D, form, (ep as typeof a).id, 0, unit as number, pin as number), S);
    }) })],
    ["операция обоих концов", () => {
      const bom = { ...kit(), components: kit().components.map((c) => (c.id === "kit-1" ? { ...c, name: "Контакт SYM", art: "SYM-001T-P0.6" } : c)) };
      return { key: "cutWire", label: "Резка с обжимом А и Б (SYM-001T-P0.6) — МГТФ 0,12", bom, config: saved(bom, (D) => {
        const S: GenState = { ...switchGenTab(initState(D), "inter"), genRules: 7, crimpCut: true, crimpCutManual: true };
        return S.endpoints.reduce((form, ep) => updateEndpoint(D, form, ep.id, { connId: "kit-2", termId: "kit-1", method: "crimp" }), S);
      }) };
    }],
    ["коаксиал", () => {
      const config = plain((coaxCard as { document: { build_config: Row } }).document.build_config), coax = config.coax as Row, a = coax.sideA as Row;
      return { key: "coaxPinB", label: "Пайка центрального контакта (Б)", config: { ...config, genRules: 7, endLetters: "АБ" }, bom: { ...kit(), name: "Коаксиальный кабель 100мм", components: [
        { id: "kit-0", kd: "", type: "Кабель", name: String(coax.cableName || coax.cableArt), art: String(coax.cableArt), qty: 0.1 },
        { id: "kit-1", kd: "", type: "Соед", name: String(a.connName || a.article), art: String(a.article), qty: 2 },
      ] } };
    }],
  ];
  it.each(others)("%s: в обе стороны", async (_name, made) => {
    const { key, label, bom, config } = made(), op = (built: Row | null) => (built!.ops as Row[]).find((item) => item.opKey === key)!;
    const typed = await formSends(card(config), bom, async () => { fireEvent.change(await screen.findByLabelText(`Подготовка, сек: ${label}`), { target: { value: "77" } }); });
    const times = (typed.gen_state as { S: { times: Record<string, Time> } }).S.times;
    expect([Object.keys(times), op(typed).tPrep]).toEqual([[key], "77"]);
    expect(times[key].fp).not.toContain("Б");
    const result = replay(card(typed), bom);
    expect([result.error, result.dropped]).toEqual(["", []]);
    expect(result.config).toEqual(await formSends(card(typed), bom));
    // Без отпечатка: его ставит пересборка — слово в слово, как форма.
    const bare = plain(typed);
    delete (bare.gen_state as { S: { times: Record<string, Time> } }).S.times[key].fp;
    expect(replay(card(bare), bom)).toMatchObject({ dropped: [], config: result.config });
  });

  it("терминал был другой — время снимают обе", async () => {
    const issued = await issuedAtB((time) => { expect(time.fp).toContain('"kit-1"'); time.fp = time.fp!.replace('"kit-1"', '"kit-9"'); }), result = replay(issued, kit());
    expect(result.dropped).toEqual(["«Опрессовка терминалов Б1»: изменились разъём, терминал или число — введённое время снято"]);
    expect([prepOf(result.config), timeOf(result.config)]).toEqual(["1800", undefined]);
    expect(await formSends(issued, kit())).toEqual(result.config);
  });

  it("карта по прежним правилам, у которой этот конец и в названии «В1», — как была", async () => {
    const D = data(), S: GenState = { ...switchGenTab(initState(D), "inter"), genRules: 6 }, spec = makeGen(D, S).getActiveOps().find((op) => op.opKey === "prsTermB1")!;
    expect(spec.label).toBe("Опрессовка терминалов В1");
    const issued = card({ ...formConfig(D, S)!, gen_state: genSnapshot(D.components, { ...S,
      times: { prsTermB1: { tmpl: "prs", tPrep: "77", tOp: "6", tMachine: "3", fp: timeFingerprint(spec, S.endpoints) } as never } }, {}, {}) });
    const result = replay(issued, kit());
    expect([result.error, result.dropped, prepOf(result.config)]).toEqual(["", [], "77"]);
    expect(await formSends(issued, kit())).toEqual(result.config);
  });
});

describe("провод без контакта и двойной обжим с одним проводом (#1812)", () => {
  /** «Межплатная», два провода одной строкой, контакт — у первого, на А1 — двойной обжим. */
  const issuedWith = (pins: string) => {
    const D = data();
    let S: GenState = { ...switchGenTab(initState(D), "inter"), wires: [{ idx: 0, compId: "kit-0", length: 180, qty: 2 }], nextWireIdx: 1, mark: false, markRows: [] };
    for (const ep of S.endpoints) S = updateEndpoint(D, S, ep.id, { connId: "kit-2", termId: "kit-1", termAuto: false, method: "crimp", pins: { 0: pins }, ...(ep.side === "A" && pins === "1" ? { double: true } : {}) });
    const items = collectChecks({ wiring: wiringWarnings(makeGen(D, S).wiringGaps_()) }), accepted = Object.fromEntries(items.map((item) => [item.id, "опытный образец"]));
    // Так карту выпускает форма: строки — в `formWarnings` и предупреждениях ЭТК, принятое — рядом.
    const sent = splitFormWarnings({ ...formConfig(D, S)!, gen_state: genSnapshot(D.components, S, {}, {}) }, acceptedEntries(accepted, items));
    const { formWarnings = [], ...recipe } = sent.config as Row & { formWarnings?: string[] };
    return { issued: card(recipe), formWarnings, accepted: sent.accepted };
  };

  it("пересборка называет те же строки, что записала форма, — слово в слово: они остаются в карте, и принятие при них", () => {
    const { issued, formWarnings, accepted } = issuedWith("1"), result = replay(issued, kit());
    expect(formWarnings).toEqual(["Провод не подключён: № 1.2 МГТФ 0,12 — на схеме нет контакта ни на одном разъёме",
      expect.stringMatching(/^Двойной обжим с одним проводом: А1 \(XHP-2\), контакт 1 — /)]);
    expect([result.error, result.lost, result.warnings.filter((text) => formWarnings.includes(text))]).toEqual(["", [], formWarnings]);
    expect(openDocumentWarnings({ warnings: result.warnings.filter((text) => formWarnings.includes(text)), accepted_warnings: accepted })).toEqual([]);
    // В самой сборке их нет — она та же, что у формы.
    expect(JSON.stringify(result.config)).not.toMatch(/не подключён|с одним проводом/);
  });

  it("разводка полная — пересборка ничего не добавляет", () => {
    const { issued, formWarnings } = issuedWith("1, 2"), result = replay(issued, kit());
    expect([formWarnings, result.error, result.warnings.filter((text) => /не подключ|с одним проводом/.test(text))]).toEqual([[], "", []]);
  });
});

describe("терминал, похожий на строку базы (29.12)", () => {
  it("пересборка не берёт от похожей строки ничего и называет её теми же словами, что форма; по другому знаку дроби — находит", () => {
    const bom = kit(), D = data(), made = (art: string) => ({ ...bom, components: bom.components.map((c) => (c.id === "kit-1" ? { ...c, art } : c)) });
    const S: GenState = { ...switchGenTab(initState(D), "inter"), wires: [{ idx: 0, compId: "kit-0", length: 180, qty: 1 }], nextWireIdx: 1, mark: false, markRows: [] };
    const form = S.endpoints.reduce((state, ep) => updateEndpoint(D, state, ep.id, { connId: "kit-2", termId: "kit-1", termAuto: false, method: "crimp", otp: true }), S);
    const issued = (kitNow: KitsetBom) => { const now = generatorData(refsFromRecords(refs), kitNow as never); return replay(card({ ...formConfig(now, form)!, gen_state: genSnapshot(now.components, form, {}, {}) }), kitNow); };
    const strip = (result: RebuildResult) => ((result.config!.ops as Row[]).find((op) => /^cutWire/.test(String(op.type)))!.strip as Row).lenA, said = (result: RebuildResult) => result.warnings.filter((text) => /нет в БД\.ТЕР, похож/.test(text));
    const [close, comma, own] = ["SXH-001T-P06", "SXH-001T-P0,6", "SXH-001T-P0.6"].map((art) => issued(made(art)));
    expect([strip(close), said(close)]).toEqual(["", ["«SXH-001T-P06» нет в БД.ТЕР, похоже на «SXH-001T-P0.6» — исправьте артикул"]]);
    expect([strip(comma), said(comma), strip(own), said(own)]).toEqual(["2,5", [], "2,5", []]);
  });
});

describe("одна длина станку (23.12)", () => {
  /** «SXH-001T-P0.6» с длиной `strip`: в базе одна строка этого артикула или несколько (`rows`). */
  const base = (strip: string, rows = 1): RebuildRefs => ({ ...refs,
    templates: [...refs.templates, { id: "rotor", title: "CUT_COAX+2strip | Резка с разделкой", category: "Резка" }, { id: "sw", title: "STRIP_WIRE | Разделка", category: "Разделка" }],
    op: [...refs.op, { opNumber: "STRIP_WIRE", opName: "Зачистка", tPrep: "120", tOp: "5", tMachine: "2" }],
    ter: Array.from({ length: rows }, (_, i) => ({ ...refs.ter[0], id: `t${i}`, fields: { ...refs.ter[0].fields, terArticle: "SXH-001T-P0.6", terStrip: strip } })) });
  const crimped = (D: GenData, patch: Parameters<typeof updateEndpoint>[3]): GenState => {
    let S: GenState = { ...withEndNames_({ ...initState(D), genRules: GEN_RULES_LETTERS_ }), tab: "inter" };
    S.endpoints.forEach((ep) => { S = updateEndpoint(D, S, ep.id, { method: "crimp", connId: "kit-2", termId: "kit-1", ...patch }); });
    return S;
  };

  it("время зачистки жил, введённое, пока в её названии стоял диапазон базы, остаётся — и в форме, и в пересборке", async () => {
    library = base("3,0 - 3,5");
    const bom: KitsetBom = { ...kit(), components: [{ id: "kit-0", kd: "", type: "Кабель", name: "LiYY 2x0,25", art: "LiYY 2x0,25", qty: 0.15 }, ...kit().components.slice(1)] };
    const D = generatorData(refsFromRecords(library), bom as never), S = crimped(D, {}), spec = makeGen(D, S).getActiveOps().find((op) => op.opKey === "stripCoresA1")!;
    expect(spec.label).toBe("Зачистка жил под обжим А1 (3,5 мм) — 2 шт");
    // Отпечаток — какой форма ставила прежней операции: с диапазоном.
    const saved = (label: string) => card({ ...formConfig(D, S)!, gen_state: genSnapshot(D.components, { ...S,
      times: { stripCoresA1: { tmpl: "sw", tPrep: "77", tOp: "5", tMachine: "2", fp: timeFingerprint({ ...spec, label }, S.endpoints) } as never } }, {}, {}) });
    const time = (config: Row | null) => ((config!.ops as Row[]).find((op) => op.opKey === "stripCoresA1") as Row).tPrep;
    for (const label of ["Зачистка жил под обжим А1 (3,0 - 3,5 мм) — 2 шт", "Зачистка жил под обжим А1 (3,5 мм) — 2 шт"]) {
      const result = replay(saved(label), bom, library);
      expect([result.error, result.dropped, time(result.config)]).toEqual(["", [], "77"]);
      expect(result.config).toEqual(await formSends(saved(label), bom));
    }
    const other = replay(saved("Зачистка жил под обжим А1 (4,0 мм) — 2 шт"), bom, library);
    expect([other.dropped.length, time(other.config)]).toEqual([1, "120"]);
  });

  it("диапазоны двух терминалов с одним верхним числом — одна наладка станка: двух резок больше нет, есть одна; время, введённое к ним, снято, и это сказано", async () => {
    /** Два терминала стороны А с диапазонами `one` и `two`: пока станок получал их текстом, резок было две. */
    const pair = (one: string, two: string): RebuildRefs => ({ ...refs, templates: [...refs.templates, { id: "strip1", title: "CUT_WIRE+1strip | Резка с разделкой", category: "Резка" }],
      op: [...refs.op, { opNumber: "CUT_WIRE+1strip", opName: "Резка с разделкой", tOp: "5", tPrep: "600", tMachine: "5" }],
      ter: refs.ter.map((record, i) => ({ ...record, fields: { ...record.fields, terStrip: i ? two : one } as Record<string, string> })) });
    const bom = kit([{ id: "kit-3", kd: "", type: "Терминал", name: "Контакт SYM", art: "SYM-001T-P0.6", qty: 2 }, { id: "kit-4", kd: "", type: "Провод", name: "МГТФ 0,12 красный", art: "МГТФ 0,12 красный", qty: 0.3 }]);
    const form = (given: RebuildRefs): [GenData, GenState] => {
      const D = generatorData(refsFromRecords(given), bom as never);
      let S = complexByHand(switchGenTab(initState(D), "complex"));
      for (const side of ["A", "A", "B"] as const) S = addEndpoint(S, side);
      S = { ...S, endpoints: [...S.endpoints.filter((e) => e.side === "A").slice(-2), S.endpoints.filter((e) => e.side === "B").slice(-1)[0]], wires: ["kit-0", "kit-4"].map((compId, idx) => ({ idx, compId, length: 200, qty: 1 })), nextWireIdx: 2, mark: false, markRows: [] };
      const [a1, a2, b] = S.endpoints.map((e) => e.id);
      for (const [id, termId, otp] of [[a1, "kit-1", true], [a2, "kit-3", true], [b, "kit-1", false]] as const) S = updateEndpoint(D, S, id, { connId: "kit-2", termId, termAuto: false, method: "crimp", otp });
      return [D, ([[a1, 0, 1], [a2, 1, 1], [b, 0, 1], [b, 1, 2]] as const).reduce((state, [id, idx, pin]) => assignPinJoined(D, state, id, idx, 0, pin), S)];
    };
    const cuts = (config: Row) => (config.ops as Row[]).filter((op) => /^cutWire/.test(String(op.type))).map((op) => [op.opKey, (op.strip as Row).lenA, op.tPrep, op.tOp, (op.wires as Row[]).length]);
    // Разные числа в базе — разные наладки, резок две: столько же давали два текста диапазонов. Время к обеим введено руками.
    const [D, S] = form(pair("1,70", "1,80")), specs = makeGen(D, S).getActiveOps().filter((op) => op.type === "cutWireStrip");
    expect(specs.map((op) => op.opKey)).toEqual(["cutWire", "cutWire1"]);
    const typed = Object.fromEntries(specs.map((spec, i) => [spec.opKey, { tmpl: "strip1", tPrep: String(700 + i), tOp: "9", tMachine: "9", fp: timeFingerprint(spec, S.endpoints) } as never])), T: GenState = { ...S, times: typed };
    const issued = card({ ...formConfig(D, T)!, gen_state: genSnapshot(D.components, T, {}, {}) });
    expect(cuts(issued.document!.build_config as Row)).toEqual([["cutWire", "1,70", "700", "9", 1], ["cutWire1", "1,80", "701", "9", 1]]);

    library = pair("1,30 - 1,80", "1,50 - 1,80");
    const result = replay(issued, bom, library);
    expect([result.error, cuts(result.config!)]).toEqual(["", [["cutWire", "1,80", "600", "5", 2]]]);
    expect((result.config!.ops as Row[]).length).toBe((issued.document!.build_config as { ops: Row[] }).ops.length - 1);
    expect(result.dropped).toEqual([expect.stringMatching(/^«Резка с разделкой .+»: изменились разъём, терминал или число — введённое время снято$/), "«cutWire1»: операции больше нет — введённое время снято"]);
    // Форма делает то же и говорит об этом над списком операций.
    const sent = await formSends(issued, bom, async () => { expect(screen.getByText(/изменились разъём, терминал или число — время взято из БД\.ОП, введённое снято.*операции больше нет в сборке — введённое время снято/)).toBeInTheDocument(); });
    expect(cuts(sent)).toEqual(cuts(result.config!));
  });

  it("строк терминала на разные сечения несколько, и сечение провода не называет ни одной: пересборка карту не трогает и говорит почему; нашлась строка — собирает по ней", () => {
    const D = generatorData(refsFromRecords(base("2,5")), kit() as never), S = crimped(D, { otp: true }), wire = String(D.components[0].art);
    const withForm = card({ ...formConfig(D, S)!, gen_state: genSnapshot(D.components, S, {}, {}) });
    const rows = (first: Row, second: Row): RebuildRefs => { const own = base("2,5", 2); return { ...own, ter: own.ter.map((record, i) => ({ ...record, fields: { ...record.fields, awgFrom: "", awgTo: "", ...(i ? second : first) } as Record<string, string> })) }; };
    const open = replay(withForm, kit(), rows({ mm2From: "0,2", mm2To: "0,35", terStrip: "2,5" }, { mm2From: "1", mm2To: "1,5", terStrip: "4" }));
    expect([open.config, open.error]).toEqual([null, `Поле «Зачистка А1»: в БД.ТЕР несколько строк «SXH-001T-P0.6» (0,2–0,35 мм² — 2,5 мм; 1–1,5 мм² — 4 мм), и какая из них для провода «${wire}», по сечению не определить. Введите длину в это поле — или поправьте сечения строк в базе, лишнюю уберите в архив и обновите страницу.`]);
    const taken = replay(withForm, kit(), rows({ mm2From: "0,2", mm2To: "0,35", terStrip: "2,5" }, { mm2From: "0,08", mm2To: "0,14", terStrip: "4" }));
    expect([taken.error, taken.lost, ((taken.config!.ops as Row[])[0].strip as Row).lenA]).toEqual(["", [], "4"]);
  });
});

describe("чего форма не вернула — сказано, а не потеряно", () => {
  const issued = () => { const S = harness(); return card({ ...formConfig(data(), S)!, gen_state: genSnapshot(data().components, S, {}, {}) }); };

  it("состав изменился после сборки — строкой", () => {
    const more = kit([{ id: "kit-3", kd: "", type: "Терминал", name: "Контакт", art: "SPH-002T", qty: 2 }]);
    expect(replay(issued(), more).lost).toEqual(["Состав изменился: добавлено 1, убрано 0 — проверьте"]);
    const less = { ...kit(), components: kit().components.filter((c) => c.id !== "kit-1") };
    expect(replay(issued(), less).lost).toEqual(["Состав изменился: добавлено 0, убрано 1 — проверьте"]);
  });

  it("операция, которой форма не умеет, у карты без снимка — в списке потерянного", () => {
    const config = formConfig(data(), harness())!;
    const result = replay(card({ ...plain(config), ops: [...(config.ops as Row[]), { type: "custom", opKey: "own1", label: "Своя операция" }] }), kit());
    expect(result.from).toBe("recipe");
    expect(result.lost).toContain("операция «Своя операция» не повторяется");
  });

  it("схема ПФ, правленная руками, едет с пересборкой, пока подходит к операциям; не подходит — названа", () => {
    const base = issued(), config = base.document!.build_config as Row, ops = config.ops as Row[];
    const operations = ops.map((op, i) => ({ position: i + 1, type: op.type }));
    const route = { blocks: [{ key: "a", name: "Свой ПФ", ops: ops.map((_, i) => i + 1), final: true }], edges: [] };
    const fits = replay(card({ ...config, route }, operations), kit());
    expect(fits.lost).toEqual([]);
    expect(fits.config!.route).toEqual(route);
    const stale = replay(card({ ...config, route: { ...route, blocks: [{ ...route.blocks[0], ops: [1] }] } }, operations), kit());
    expect(stale.lost).toEqual(["схема ПФ, правленная вручную"]);
  });

  it("форма не собирается — причина вместо сборки; поломка одной карты не роняет остальные", () => {
    const S = { ...harness(), wires: [{ idx: 0, compId: "kit-0", length: 200000, qty: 2 }] };
    const long = card({ ...formConfig(data(), harness())!, gen_state: genSnapshot(data().components, S, {}, {}) });
    const items = [long, issued()].map((c, i) => ({ key: String(i), bom: (i ? kit() : { ...kit() }) as RebuildItem["bom"], document: c.document as Row }));
    const broken = { key: "x", bom: { ...kit(), components: null } as never, document: issued().document as Row };
    const [first, bad, last] = runRebuild({ mode: "rebuild", refs, items: [items[0], broken, items[1]] }).items;
    expect(first).toMatchObject({ config: null, error: "Поле «Длина кабеля 1»: «200000» — не больше 50000." });
    expect(bad.error).toMatch(/^генератор не справился: /);
    expect(last.error).toBe("");
  });

  it("операция без карточки не войдёт в ЭТК — предупреждение словами экрана", () => {
    const labels = makeGen(data(), harness()).getActiveOps().filter((spec) => spec.type === "insTerm").map((spec) => spec.label || "");
    const bare = (given: RebuildRefs) => replay(issued(), kit(), given).warnings.filter((text) => text.startsWith("Операция без карточки"));
    expect(labels.length).toBeGreaterThan(0);
    expect(bare({ ...refs, templates: refs.templates.filter((t) => t.id !== "ins") })).toEqual(labels.map(opWithoutCardWarning));
    expect(bare(refs)).toEqual([]);
  });

  it("архивная операция остаётся карте, в которой она уже стоит", () => {
    const archived = { templateIds: ["prs"], codes: ["prs_terminal_auto"] };
    const issuedCard = issued(), codes = (issuedCard.document!.build_config as Row).ops as Row[];
    const operations = codes.map((op) => ({ code: op.opNum, template_id: op.templateId }));
    const kept = replay(card(issuedCard.document!.build_config as Row, operations), kit(), { ...refs, archived });
    expect((kept.config!.ops as Row[]).map((op) => op.templateId)).toEqual(codes.map((op) => op.templateId));
  });
});

it("архивные материалы и наконечники приходят с отметкой, после действующих, — как у формы", () => {
  const tube = (name: string) => ({ "Наименование": name, "Группа": "ТУТ", "Ед. изм.": "м" });
  const lug = (id: string, archived?: boolean) => ({ id, fields: { terArticle: id, terType: "НКИ" }, ter_kind: "lug", ...(archived ? { archived } : {}) });
  const read = rebuildRefs({ ...refs, mat: [tube("ТУТ 4/2")], mat_archived: [tube("ТУТ 6/3")], ter: [lug("НКИ-1"), lug("НКИ-2", true)] });
  expect(read.markMats.map((item) => [item.name, item.archived ?? false])).toEqual([["ТУТ 4/2", false], ["ТУТ 6/3", true]]);
  expect(read.lugRecords!.map((item) => [item.article, item.archived ?? false])).toEqual([["НКИ-1", false], ["НКИ-2", true]]);
});

it("отпечаток времени — тот же, что у формы", () => {
  const S = harness(), ops = makeGen(data(), S).getActiveOps();
  expect(ops.length).toBeGreaterThan(2);
  for (const spec of [...ops, { ...ops[0], epIds: ["a1", "b1"], units: 3, parts: [{ art: "X", name: "X", qty: 2 }] as never }]) {
    expect(timeFingerprint(spec, S.endpoints)).toBe(opFingerprint(spec, S.endpoints));
  }
});
