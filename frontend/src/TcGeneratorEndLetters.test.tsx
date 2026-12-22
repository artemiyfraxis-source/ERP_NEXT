import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { TcGenerator, resetGeneratorRefs } from "./TcGenerator";
import { WireMarks } from "./GenWireMarks";
import { resetPinoutHousings } from "./PinoutDiagram";
import { PinEndLetter } from "./PinoutTable";
import { genSnapshot } from "./genBuildState";
import { COMPONENTS_663, harness663 } from "./tcGenComplex663.fixture";
import { initState, makeGen, updateEndpoint, type GenData, type GenState } from "./tcGenLogic";
import { newMarkRow } from "./tcGenMarks";
import type { WireMarkRow } from "./tcGenWireMarks";
import type { KitsetBom, ProjectTechcard } from "./api";

/* Форма карты по правилам 7 (`endLetters: "АБ"`) пишет конец «Б» и там, где подпись стоит в разметке; карта по прежним — «В». */
const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
const kit: KitsetBom = { project: "663К.1", index: "КБ2", name: "Жгут", run: "1", part_qty: "1", calc_source: "", calc_ops: [], components: COMPONENTS_663.map((c) => ({ ...c, kd: "" })) };
beforeEach(() => {
  resetGeneratorRefs(); resetPinoutHousings(); window.localStorage.clear();
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ items: [], metadata: null, records: [], columns: [], by_section: [], applicator: "", crimp_height: "", pull_force: "" }));
});
afterEach(() => { cleanup(); window.localStorage.clear(); vi.restoreAllMocks(); });

async function table(rules: { genRules?: number; endLetters?: string }) {
  const card = { id: "letters-card", version: 1, project: kit.project, item_index: kit.index, product_name: kit.name, status: "Черновик", manual_operation_keys: [],
    document: { build_config: { tab: "complex", ...rules, gen_state: genSnapshot(COMPONENTS_663, harness663(), {}, {}) } } } as unknown as ProjectTechcard;
  render(<TcGenerator card={card} kit={kit} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} userId="letters-user" />);
  return within(await screen.findByRole("region", { name: "Распиновка и сростки" }));
}

it.each([["Б", { genRules: 3, endLetters: "АБ" }], ["В", { genRules: 6 }]])("«Распиновка и сростки»: столбец «Конец %s»; у конца с наконечником «не задан» не пишется", async (letter, rules) => {
  const view = await table(rules);
  expect(view.getAllByRole("columnheader").map((th) => th.textContent)).toEqual(["№", "Провод", "Длина, мм", "Конец А", `Конец ${letter}`]);
  const missing = `Конец ${letter} не задан: выберите контакт, сросток или свободный конец`;
  fireEvent.change(view.getByLabelText(`Конец ${letter} провода № 3`), { target: { value: "" } });
  expect(view.getByText(missing)).toBeInTheDocument();
  fireEvent.change(view.getByLabelText(`Конец ${letter} провода № 3`), { target: { value: "lug" } });
  expect(view.getByLabelText(`Зачистка: Наконечник № 3, конец ${letter}`)).toBeInTheDocument();
  expect(view.queryByText(missing)).toBeNull();
}, 30000);

it("«Метка на проводе»: конец В — буквой карты, без формы (прежние карты) — «В»", () => {
  const row = { key: "0.0", num: "1", textA: "a", textB: "b", autoA: "a", autoB: "b" } as unknown as WireMarkRow;
  const block = <WireMarks cfg={{ enabled: true, kind: "laser", mat: "", len: "", dist: "" }} onChange={vi.fn()} rows={[row]} skipped={[]} tubes={[]} autoTube="" />;
  const { unmount } = render(block);
  const seen = (letter: string) => {
    expect(screen.getByRole("columnheader", { name: `Метка на конце ${letter}` })).toBeInTheDocument();
    expect(screen.getByLabelText(`Метка конца ${letter}, провод 1`)).toHaveValue("b");
    expect(screen.getByLabelText(`Лазер: от торца ${letter}`)).toBeInTheDocument();
    expect(screen.getByText(`От торца ${letter}`)).toBeInTheDocument();
  };
  seen("В");
  unmount();
  render(<PinEndLetter.Provider value={(side) => (side === "A" ? "А" : "Б")}>{block}</PinEndLetter.Provider>);
  seen("Б");
});

// ── «Перевести» / «Вернуть прежние» с метками; черновик на сервере ──
const XH: KitsetBom = { project: "P-7", index: "КБ1", name: "Жгут XHP 150мм", run: "1", part_qty: "1", calc_source: "", calc_ops: [], components: [
  { id: "kit-0", kd: "", type: "Провод", name: "МГТФ 0,12", art: "МГТФ 0,12", qty: 0.3 }, { id: "kit-1", kd: "", type: "Терминал", name: "Контакт XH", art: "SXH-001T-P0.6", qty: 4 },
  { id: "kit-2", kd: "", type: "Соед", name: "Колодка XH 2", art: "XHP-2", qty: 2 }, { id: "kit-3", kd: "", type: "Маркировка", name: "Маркировка", art: "Маркировка", qty: 2 }] };
const XH_D: GenData = { components: XH.components.map((c) => ({ id: c.id, type: c.type || "", name: c.name || "", art: c.art || "", qty: c.qty })), assemblyInfo: { "Индекс": "КБ1", "Наименование": XH.name, "Кол-во": "1" },
  projectNo: "P-7", itemIndex: "КБ1", partQty: 1, templates: [{ id: "cut", title: "CUT_WIRE_auto | Резка", category: "Резка" }], ops: [], terRecords: [], coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [] };
const TYPED = [newMarkRow({ target: "Разъём В1 (XHP-2)", text: "В1", material: "Маркировка", place: "conn", qty: "1" }), newMarkRow({ target: "Разъём В1 (XHP-2)", text: "Б1", material: "Маркировка", place: "conn", qty: "1" })];

/** Карта, собранная по правилам `rules` этой же формой, со снимком. */
function xhCard(rules: 6 | 7, markRows = TYPED): ProjectTechcard {
  let S: GenState = { ...initState(XH_D), tab: "inter", genRules: rules, mark: true, markRows };
  for (const e of S.endpoints.slice()) S = updateEndpoint(XH_D, S, e.id, { connId: "kit-2" });
  const config = makeGen(XH_D, S).buildConfig();
  return { id: `xh-${rules}`, version: 2, project: "P-7", item_index: "КБ1", product_name: XH.name, status: "Черновик", manual_operation_keys: [], updated_at: "2026-12-22T10:00:00+03:00",
    document: { kit: {}, operations: [], warnings: [], build_config: { ...config, gen_state: genSnapshot(XH_D.components, S, {}, {}) } } } as unknown as ProjectTechcard;
}
let serverDraft: Record<string, unknown> | null = null;
function xhApi(design?: unknown) {
  serverDraft = null;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input), method = init?.method ?? "GET";
    if (path.startsWith("/api/techcards/generator-draft")) {
      if (method === "PUT") {
        const body = JSON.parse(String(init?.body));
        serverDraft = { project: "P-7", item_index: "КБ1", payload: body.payload, build_fingerprint: body.build_fingerprint, version: Number(serverDraft?.version ?? 0) + 1, created_at: "2026-12-22T10:00:00+03:00", updated_at: "2026-12-22T10:00:00+03:00" };
        return json(serverDraft);
      }
      if (method === "DELETE") { serverDraft = null; return json({ deleted: true }); }
      return json({ draft: serverDraft });
    }
    if (path.split("?")[0] === "/api/techcards/templates") return json({ metadata: null, items: [{ id: "cut", code: "CUT_WIRE_auto", side: "", title: "CUT_WIRE_auto | Резка", name: "Резка", category: "Резка", steps: 1, tooling: 1 }] });
    if (path.includes("/harness/")) return json({ document: null, version: "v1", warnings: [], design: design ?? null });
    return json({ items: [], metadata: null, records: [], columns: [], by_section: [], applicator: "", crimp_height: "", pull_force: "" });
  });
}
const openXh = (card: ProjectTechcard) => render(<TcGenerator card={card} kit={XH} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} userId="letters-user" />);
const marks = () => screen.getAllByLabelText(/^Что маркируем \d+$/).map((el, i) => [(el as HTMLInputElement).value, (screen.getByLabelText(`Надпись ${i + 1}`) as HTMLTextAreaElement).value]);
const settle = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 200)); });
const convert = async () => {
  fireEvent.click(await screen.findByRole("button", { name: /Перевести на новые/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Перевести" }));
  await screen.findByRole("region", { name: "Сторона Б" });
};
const BEFORE = [["Разъём В1 (XHP-2)", "В1"], ["Разъём В1 (XHP-2)", "Б1"]];

it("«Перевести» → «Вернуть прежние»: метки как были, и набранная «Б1»; «По разъёмам» между ними на трубке «Б1» не оставляет", async () => {
  xhApi();
  openXh(xhCard(6));
  await screen.findByRole("region", { name: "Сторона В" });
  expect(marks()).toEqual(BEFORE);
  await convert();
  expect(marks()).toEqual([["Разъём Б1 (XHP-2)", "Б1"], ["Разъём Б1 (XHP-2)", "Б1"]]);
  fireEvent.click(screen.getByRole("button", { name: "Вернуть прежние" }));
  await screen.findByRole("region", { name: "Сторона В" });
  expect(marks()).toEqual(BEFORE);
  cleanup();
  openXh(xhCard(6, [newMarkRow({ target: "Жгут целиком", text: "Ж", material: "Маркировка", qty: "1" })]));
  await convert();
  fireEvent.click(screen.getByRole("button", { name: "По разъёмам" }));
  expect(marks().map(([, text]) => text)).toEqual(["Ж", "А1", "Б1"]);
  fireEvent.click(screen.getByRole("button", { name: "Вернуть прежние" }));
  await screen.findByRole("region", { name: "Сторона В" });
  expect(marks()).toEqual([["Жгут целиком", "Ж"], ["Разъём А1 (XHP-2)", "А1"], ["Разъём В1 (XHP-2)", "В1"]]);
}, 30000);

it("перевод, перезагрузка (черновик с сервера), «Вернуть прежние» — метки как были до перевода", async () => {
  xhApi();
  const first = openXh(xhCard(6));
  await convert();
  await settle();
  first.unmount();
  await waitFor(() => expect(serverDraft).not.toBeNull());
  window.localStorage.clear();
  openXh(xhCard(6));
  await screen.findByRole("region", { name: "Сторона Б" });
  expect(marks()).toEqual([["Разъём Б1 (XHP-2)", "Б1"], ["Разъём Б1 (XHP-2)", "Б1"]]);
  fireEvent.click(await screen.findByRole("button", { name: "Вернуть прежние" }));
  await screen.findByRole("region", { name: "Сторона В" });
  expect(marks()).toEqual(BEFORE);
}, 30000);

it("новая карта по правилам 7, сохранённая с меткой 3 (нет INS_TUT_long): «Вернуть прежние» не предлагается ни сразу после сохранения, ни после открытия", async () => {
  xhApi();
  const fresh = { ...xhCard(7), document: null } as ProjectTechcard;
  const { rerender } = render(<TcGenerator card={fresh} kit={XH} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} userId="letters-user" />);
  await screen.findByRole("region", { name: "Сторона Б" });
  const saved = { ...xhCard(7), id: fresh.id, version: 3 } as ProjectTechcard;
  expect(saved.document!.build_config).toMatchObject({ genRules: 3, endLetters: "АБ" });
  // Карту сохранили, форма открыта та же: в ней выбраны правила 7, в сборке — метка 3.
  rerender(<TcGenerator card={saved} kit={XH} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} userId="letters-user" />);
  await settle();
  expect(screen.queryByRole("button", { name: "Вернуть прежние" })).toBeNull();
  expect(screen.getByRole("region", { name: "Сторона Б" })).toBeInTheDocument();
  cleanup();
  openXh(saved);
  await screen.findByRole("region", { name: "Сторона Б" });
  expect(screen.queryByRole("button", { name: "Вернуть прежние" })).toBeNull();
}, 30000);

it("«Из чертежа жгута» второй раз на карте с «А/Б» не двоит строку с обозначением «В1»", async () => {
  xhApi({ connectors: [{ id: "x1", designation: "В1", partNumber: "XHP-2" }], wires: [] });
  openXh(xhCard(7, [newMarkRow({ target: "Жгут целиком", text: "Ж", material: "Маркировка", qty: "1" })]));
  await screen.findByRole("region", { name: "Сторона Б" });
  for (let press = 0; press < 2; press++) {
    fireEvent.click(screen.getByRole("button", { name: "Из чертежа жгута" }));
    await settle();
    expect(marks()).toEqual([["Жгут целиком", "Ж"], ["Разъём Б1 (XHP-2)", "В1"]]);
  }
}, 30000);
