import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { TcGenerator } from "./TcGenerator";
import type { KitsetBom, ProjectTechcard } from "./api";
import { toCheck } from "./test/pressBuild";

/* Открытая сохранённая карта с введённым вручную временем: время не пропадает при открытии (автоподбор терминалов и справочники
   его отпечаток не меняют); время без отпечатка принимается молча, только пока состав КБ тот же, что в снимке. */

const card: ProjectTechcard = {
  id: "40000000-0000-0000-0000-000000000041", version: 1, project: "P-41", item_index: "КБ1", product_name: "Жгут XHP 150мм",
  source_calculation: "", deadline: null, status: "Черновик", revision: 0, document: null, manual_operation_keys: [],
  created_at: "2026-12-18T10:00:00+03:00", updated_at: "2026-12-18T10:00:00+03:00", issued_at: null,
};
const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
const kitOf = (extra: KitsetBom["components"] = []): KitsetBom => ({
  project: "P-41", index: "КБ1", name: "Жгут XHP 150мм", run: "1", part_qty: "1", calc_source: "", calc_ops: [],
  components: [
    { id: "kit-0", kd: "", type: "Провод", name: "МГТФ 0,12", art: "МГТФ 0,12", qty: 0.3 },
    { id: "kit-1", kd: "", type: "Терминал", name: "Контакт XH", art: "SXH-001T-P0.6", qty: 4 },
    { id: "kit-2", kd: "", type: "Соед", name: "Колодка XH 2", art: "XHP-2", qty: 2 },
    ...extra,
  ],
});

function mock() {
  window.localStorage.clear();
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.startsWith("/api/techcards/generator-draft")) return json({ draft: null });
    if (path.startsWith("/api/techcards/templates")) return json({ metadata: null, items: [
      { id: "cut", code: "CUT_WIRE_auto", side: "", title: "CUT_WIRE_auto | Резка", name: "Резка", category: "Резка", steps: 1, tooling: 1 },
      { id: "prsA", code: "PRS", side: "A", title: "PRS_TERMINAL | Опрессовка терминалов (А)", name: "", category: "Опрессовка терминалов", steps: 1, tooling: 1 },
    ] });
    if (path.startsWith("/api/references/tech-operations?") && path.includes("tab=op")) return json({ metadata: null, columns: [], records: [
      { id: "o2", tab: "op", display_text: "", source_sheet: "", fields: { opNumber: "PRS_TERMINAL", opName: "Опрессовка", tPrep: "30", tOp: "5", tMachine: "" } }] });
    if (path.startsWith("/api/references/tech-operations?") && path.includes("tab=ter")) return json({ metadata: null, columns: [], records: [
      { id: "t1", tab: "ter", display_text: "XH", source_sheet: "", fields: { terArticle: "SXH-001T-P0.6", terLPlus: "5", terStep: "2.50", terApplicator: "S12" } }] });
    if (path === "/api/references/technology/resolve-terminal") return json({ applicator: "S12", crimp_height: "0,8", pull_force: "", by_section: [{ section: "0,12 мм²", crimp_height: "0,8", pull_force: "", applicator: "S12", range_only: false, found: true }] });
    if (path.includes("/assembly/drafts")) return json({ items: [] });
    return json({ metadata: null, columns: [], records: [] });
  });
}
afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); });

const prs = () => screen.getByLabelText(/^Подготовка, сек: Опрессовка терминалов А1/) as HTMLInputElement;
const settle = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 300)); });

/** Собранная карта: форма с временем 77 у опрессовки, как её записывает «Сохранить черновик ЭТК». */
async function savedConfig(): Promise<Record<string, unknown>> {
  const onBuild = vi.fn().mockResolvedValue(true);
  const first = render(<TcGenerator card={card} busy={false} onBuild={onBuild} onDiscard={vi.fn()} kit={kitOf()} />);
  fireEvent.click(await screen.findByRole("tab", { name: "Межплатная" }));
  await waitFor(() => expect(prs()).toHaveValue("30"));
  fireEvent.change(prs(), { target: { value: "77" } });
  toCheck();
  fireEvent.click(screen.getByRole("button", { name: "Сохранить черновик ЭТК" }));
  await waitFor(() => expect(onBuild).toHaveBeenCalledTimes(1));
  first.unmount();
  return onBuild.mock.calls[0][0] as Record<string, unknown>;
}
const withTimes = (config: Record<string, unknown>, edit: (entry: Record<string, unknown>) => void) => {
  const copy = JSON.parse(JSON.stringify(config));
  const times = copy.gen_state.S.times as Record<string, Record<string, unknown>>;
  Object.values(times).forEach(edit);
  return copy;
};
const saved = (config: Record<string, unknown>): ProjectTechcard => ({ ...card, document: { kit: {}, operations: [], warnings: [], build_config: config } as never });

it("сохранённая карта с отпечатком: время 77 после открытия и подбора терминалов на месте, без пометок", async () => {
  mock();
  const config = await savedConfig();
  expect(Object.values((config.gen_state as { S: { times: Record<string, { fp?: string }> } }).S.times)[0].fp).toBeTruthy();
  render(<TcGenerator card={saved(config)} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kitOf()} />);
  await waitFor(() => expect(prs()).toHaveValue("77"));
  await settle();
  expect(prs()).toHaveValue("77");
  expect(screen.queryByText(/введённое снято/)).not.toBeInTheDocument();
  expect(screen.queryByText(/проверьте/)).not.toBeInTheDocument();
});

it("время без отпечатка (старый снимок), состав тот же — принимается молча и получает отпечаток", async () => {
  mock();
  const config = withTimes(await savedConfig(), (entry) => { delete entry.fp; });
  const onBuild = vi.fn().mockResolvedValue(true);
  render(<TcGenerator card={saved(config)} busy={false} onBuild={onBuild} onDiscard={vi.fn()} kit={kitOf()} />);
  await waitFor(() => expect(prs()).toHaveValue("77"));
  await settle();
  expect(prs()).toHaveValue("77");
  expect(screen.queryByText(/проверьте/)).not.toBeInTheDocument();
  toCheck();
  fireEvent.click(screen.getByRole("button", { name: "Сохранить черновик ЭТК" }));
  await waitFor(() => expect(onBuild).toHaveBeenCalledTimes(1));
  expect(Object.values((onBuild.mock.calls[0][0] as { gen_state: { S: { times: Record<string, { fp?: string }> } } }).gen_state.S.times)[0].fp).toBeTruthy();
});

it("время без отпечатка, а состав КБ с тех пор изменился — остаётся с пометкой «проверьте» до «Верно»", async () => {
  mock();
  const config = withTimes(await savedConfig(), (entry) => { delete entry.fp; });
  render(<TcGenerator card={saved(config)} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kitOf([{ id: "kit-3", kd: "", type: "Др", name: "Нитки", art: "Нитки", qty: 1 }])} />);
  await waitFor(() => expect(prs()).toHaveValue("77"));
  await settle();
  expect(prs()).toHaveValue("77");
  expect(screen.getByText(/время введено раньше — проверьте/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Верно" }));
  expect(screen.queryByText(/время введено раньше — проверьте/)).not.toBeInTheDocument();
  expect(prs()).toHaveValue("77");
});

it("отпечаток из другой сессии не сходится с операцией — время снимается с подписью", async () => {
  mock();
  const config = withTimes(await savedConfig(), (entry) => { entry.fp = "[\"другая операция\"]"; });
  render(<TcGenerator card={saved(config)} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kitOf()} />);
  expect(await screen.findByText(/изменились разъём, терминал или число/)).toBeInTheDocument();
  await waitFor(() => expect(prs()).toHaveValue("30"));
});

/** Карта, собранная по правилам 6, с временем 88, введённым у операции конца В («Опрессовка терминалов В1»). */
async function savedOldRules(): Promise<Record<string, unknown>> {
  const fresh = await savedConfig();
  const old = JSON.parse(JSON.stringify(fresh)) as Record<string, unknown> & { gen_state: { S: Record<string, unknown> } };
  old.genRules = 6; delete old.endLetters;
  old.gen_state.S.genRules = 6; old.gen_state.S.times = {};
  const onBuild = vi.fn().mockResolvedValue(true);
  const form = render(<TcGenerator card={saved(old)} busy={false} onBuild={onBuild} onDiscard={vi.fn()} kit={kitOf()} />);
  const field = await screen.findByLabelText("Подготовка, сек: Опрессовка терминалов В1");
  await waitFor(() => expect(field).toHaveValue("30"));
  fireEvent.change(field, { target: { value: "88" } });
  toCheck();
  fireEvent.click(await screen.findByRole("button", { name: /^(Сохранить черновик ЭТК|Пересобрать)/ }));
  await waitFor(() => expect(onBuild).toHaveBeenCalledTimes(1));
  form.unmount();
  return onBuild.mock.calls[0][0] as Record<string, unknown>;
}

it("перевод карты на правила 7 («В1» → «Б1» в названии операции) не снимает введённое время; «Вернуть прежние» — тоже", async () => {
  mock();
  const config = await savedOldRules();
  expect(config).not.toHaveProperty("endLetters");
  render(<TcGenerator card={saved(config)} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kitOf()} />);
  await waitFor(() => expect(screen.getByLabelText("Подготовка, сек: Опрессовка терминалов В1")).toHaveValue("88"));
  fireEvent.click(screen.getByRole("button", { name: /Перевести на новые/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Перевести" }));
  await waitFor(() => expect(screen.getByLabelText("Подготовка, сек: Опрессовка терминалов Б1")).toBeInTheDocument());
  await settle();
  expect(screen.getByLabelText("Подготовка, сек: Опрессовка терминалов Б1")).toHaveValue("88");
  expect(screen.queryByText(/введённое снято/)).not.toBeInTheDocument();
  // Время, введённое уже по правилам 7, переживает и возврат к прежним.
  fireEvent.change(screen.getByLabelText("Подготовка, сек: Опрессовка терминалов Б1"), { target: { value: "99" } });
  await settle();
  fireEvent.click(screen.getByRole("button", { name: "Вернуть прежние" }));
  await waitFor(() => expect(screen.getByLabelText("Подготовка, сек: Опрессовка терминалов В1")).toHaveValue("99"));
  await settle();
  expect(screen.getByLabelText("Подготовка, сек: Опрессовка терминалов В1")).toHaveValue("99");
  expect(screen.queryByText(/введённое снято/)).not.toBeInTheDocument();
});
