import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { GeneratorPane } from "./ProjectEtk";
import { kitsetsApi, type KitsetBom, type Principal, type ProjectTechcard } from "./api";

/* Первая правка после открытия формы пропадала в любом поле («35» становилось «5»): окно-обёртка помечало форму тронутой
   прямо в обработчике ввода, и React терял сам ввод. Правка проходит с первого раза, у уже заведённой и у ещё не заведённой карточки. */

const card: ProjectTechcard = {
  id: "40000000-0000-0000-0000-000000000031", version: 1, project: "P-31", item_index: "КБ1", product_name: "Жгут",
  source_calculation: "", deadline: null, status: "Черновик", revision: 0, document: null, manual_operation_keys: [],
  created_at: "2026-12-18T10:00:00+03:00", updated_at: "2026-12-18T10:00:00+03:00", issued_at: null,
};
const kit: KitsetBom = {
  project: "P-31", index: "КБ1", name: "Жгут", run: "1", part_qty: "1", calc_source: "", calc_ops: [],
  components: [
    { id: "kit-0", kd: "", type: "Провод", name: "МГТФ 0,12", art: "МГТФ 0,12", qty: 0.3 },
    { id: "kit-1", kd: "", type: "Терминал", name: "Контакт XH", art: "SXH-001T-P0.6", qty: 4 },
    { id: "kit-2", kd: "", type: "Соед", name: "Колодка XH 2", art: "XHP-2", qty: 2 },
  ],
};
const principal = { user: { id: "u1", name: "Т" }, roles: [], access_level: "user", permissions: { techcards: "edit", tcgen: "edit", projects: "edit" } } as unknown as Principal;

const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });

function mock() {
  window.localStorage.clear();
  vi.spyOn(kitsetsApi, "bom").mockResolvedValue(kit);
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.startsWith("/api/techcards/generator-draft")) return json({ draft: null });
    if (path === "/api/techcards/templates") return json({ metadata: null, items: [
      { id: "cut", code: "CUT_WIRE_auto", side: "", title: "CUT_WIRE_auto | Резка", name: "Резка", category: "Резка", steps: 1, tooling: 1 },
      { id: "prsA", code: "PRS", side: "A", title: "PRS_TERMINAL | Опрессовка терминалов (А)", name: "", category: "Опрессовка терминалов", steps: 1, tooling: 1 },
    ] });
    if (path.startsWith("/api/references/tech-operations?") && path.includes("tab=ter")) return json({ metadata: null, columns: [], records: [
      { id: "t1", tab: "ter", display_text: "XH", source_sheet: "", fields: { terArticle: "SXH-001T-P0.6", terLPlus: "5", terStep: "2.50", terApplicator: "S12" } }] });
    if (path.includes("/assembly/drafts")) return json({ items: [] });
    if (path === "/api/references/technology/resolve-terminal") return json({ applicator: "", crimp_height: "", pull_force: "", by_section: [{ section: "0,12 мм²", crimp_height: "0,8", pull_force: "", applicator: "S12", range_only: false, found: true }] });
    return json({ metadata: null, columns: [], records: [] });
  });
}
afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); });

it("первая правка поля формы применяется с первого раза (карточка заведена)", async () => {
  mock();
  render(<GeneratorPane card={card} principal={principal} onChange={vi.fn()} />);
  const length = await screen.findByLabelText("Длина по чертежу");
  (length as HTMLInputElement).focus();
  fireEvent.keyDown(length, { key: "3" });
  fireEvent.input(length, { target: { value: "3" } });
  fireEvent.keyDown(length, { key: "5" });
  fireEvent.input(length, { target: { value: "35" } });
  expect(length).toHaveValue("35");
});

it("первая правка применяется и у ещё не заведённой карточки", async () => {
  mock();
  const made = vi.fn().mockResolvedValue({ ...card, id: "40000000-0000-0000-0000-000000000032" });
  render(<GeneratorPane card={{ ...card, id: "pending:P-31:КБ1" }} principal={principal} onChange={vi.fn()} ensureCard={made} />);
  const length = await screen.findByLabelText("Длина по чертежу");
  fireEvent.change(length, { target: { value: "35" } });
  expect(length).toHaveValue("35");
  // Отметка «тронуто» ставится после события (таймер) и перерисовывает родителя; правка после этого тоже не теряется.
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 50)); });
  expect(length).toHaveValue("35");
  fireEvent.change(length, { target: { value: "350" } });
  expect(length).toHaveValue("350");
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 1500)); });
  expect(length).toHaveValue("350");
  fireEvent.change(length, { target: { value: "3500" } });
  expect(length).toHaveValue("3500");
  expect(made.mock.calls.length).toBeLessThanOrEqual(1);
});
