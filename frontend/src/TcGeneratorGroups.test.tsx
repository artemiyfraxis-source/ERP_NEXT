import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterAll, beforeAll, beforeEach, expect, it, vi } from "vitest";
import { TcGenerator } from "./TcGenerator";
import { resetPinoutHousings } from "./PinoutDiagram";
import { resetPreviewTemplates } from "./GenDrawingPreview";
import { genSnapshot } from "./genBuildState";
import { DSA, FULL_OPS, FULL_TEMPLATES, harness } from "./tcGenRealHarness.fixture";
import type { KitsetBom, ProjectTechcard } from "./api";

vi.setConfig({ testTimeout: 150_000 });

/*
 * «Копировать разъём…» (G3, d3): число копий — разъёмы с теми же настройками в конце стороны, без проводов; форма на снимке
 * жгута 713К.4 КБ1 (черновик, как его открывает технолог).
 */
const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
const records = (rows: Array<Record<string, string>>) => ({ metadata: null, columns: [], records: rows.map((fields, i) => ({ id: `r${i}`, fields })) });

const base = { source_calculation: "", deadline: null, manual_operation_keys: [], created_at: "2026-10-17T10:00:00+02:00" };
const issued: ProjectTechcard = {
  ...base, id: "40000000-0000-0000-0000-000000000713", version: 40, project: "713К.4", item_index: "КБ1", product_name: "Кабельная сборка  Жгут НВ4",
  status: "Выдана", revision: 35, updated_at: "2026-12-10T18:35:13+01:00", issued_at: "2026-10-16T15:45:22+02:00",
  document: { build_config: { tab: "complex", gen_state: genSnapshot(DSA.components, harness(DSA), {}, {}) } } as ProjectTechcard["document"],
};
const empty: ProjectTechcard = {
  ...base, id: "40000000-0000-0000-0000-000000007131", version: 1, project: "713К.4.1", item_index: "КБ1", product_name: "Кабельная сборка Жгут НВ4",
  status: "Черновик", revision: 0, updated_at: "2026-12-09T10:00:00+01:00", issued_at: null, document: null,
};
const kit: KitsetBom = {
  project: "713К.4.1", index: "КБ1", name: empty.product_name, run: "0", part_qty: "1", calc_source: "", calc_ops: [],
  components: DSA.components.map((c) => ({ id: c.id, type: c.type, name: c.name, art: c.art, kd: "", qty: c.qty })),
};
const summary = (card: ProjectTechcard) => ({ ...card, document: null });

let reads: string[] = [];
beforeAll(() => {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
});
afterAll(() => { vi.unstubAllGlobals(); });
function mockApi(items: ProjectTechcard[]) {
  reads = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    if (path === "/api/techcards/projects") return json({ items: items.map(summary) });
    if (path.startsWith("/api/techcards/projects/")) { reads.push(path); return json(items.find((item) => path.endsWith(item.id)) ?? null); }
    if (path.split("?")[0] === "/api/techcards/templates") return json({ metadata: null, items: FULL_TEMPLATES.map((t) => ({ ...t, code: t.title.split("|")[0].trim(), side: "", name: t.category })) });
    if (path.startsWith("/api/references/tech-operations?tab=op")) return json(records(FULL_OPS.map((o) => ({ ...o }))));
    if (path.startsWith("/api/references/tech-operations?tab=ter")) return json(records(DSA.terRecords.map((t) => ({
      terArticle: t.article, terSeries: String(t.fields?.terSeries ?? ""), terApplicator: t.applicator, mm2From: t.mm2From, mm2To: t.mm2To,
      terStep: t.step, terStrip: t.strip, terLPlus: t.lPlus }))));
    if (path.includes("connector-families")) return json({ items: [], match: null });
    if (path === "/api/references/technology/resolve-terminal") return json({ applicator: "", crimp_height: "", pull_force: "", by_section: [] });
    if (path.includes("/harness/") && method === "GET") return json({ document: null, design: null, revision: null, warnings: [] });
    if (path.includes("generator-draft") && method === "GET") return json({ draft: null });
    // Перенос — только форма в браузере: на сервер уходит разве что черновик самого генератора.
    if (method !== "GET" && !path.includes("generator-draft")) throw new Error(`Unexpected write: ${method} ${path}`);
    return json({ metadata: null, items: [], columns: [], records: [] });
  });
}
beforeEach(() => { resetPinoutHousings(); resetPreviewTemplates(); window.localStorage.clear(); vi.restoreAllMocks();
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null); });


const draft: ProjectTechcard = { ...issued, status: "Черновик", issued_at: null };
it("«Копировать разъём…»: число копий, подпись будущих разъёмов, копии в конце стороны; «Отмена» ничего не меняет", async () => {
  mockApi([draft]);
  render(<TcGenerator card={draft} kit={{ ...kit, project: "713К.4" }} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} />);
  const open = await screen.findAllByRole("button", { name: "Копировать разъём…" });
  const connectors = () => document.querySelectorAll('[aria-label^="Удалить разъём"]').length;
  const before = connectors();
  fireEvent.click(open[0]);
  const strip = screen.getByRole("group", { name: /^Копировать разъём А1/ });
  const count = within(strip).getByRole("textbox", { name: /^Количество копий разъёма А1/ });
  fireEvent.change(count, { target: { value: "" } });
  expect(count).toHaveValue("");
  expect(within(strip).getByRole("button", { name: "Копировать разъём" })).toBeDisabled();
  fireEvent.change(count, { target: { value: "3" } });
  expect(strip).toHaveTextContent(/станут А\d+…А\d+/);
  fireEvent.click(within(strip).getByRole("button", { name: "Копировать разъём" }));
  expect(connectors()).toBe(before + 3);
  expect(screen.queryByRole("group", { name: /^Копировать разъём/ })).toBeNull();
  fireEvent.click(screen.getAllByRole("button", { name: "Копировать разъём…" })[0]);
  fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
  expect(connectors()).toBe(before + 3);
});
