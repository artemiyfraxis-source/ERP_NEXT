import { fireEvent, render, screen } from "@testing-library/react";
import { afterAll, beforeAll, beforeEach, expect, it, vi } from "vitest";
import { TcGenerator } from "./TcGenerator";
import { resetPinoutHousings } from "./PinoutDiagram";
import { resetPreviewTemplates } from "./GenDrawingPreview";
import { genSnapshot } from "./genBuildState";
import { copyMatchText, copySources } from "./genCopySource";
import { DSA, FULL_OPS, FULL_TEMPLATES, harness } from "./tcGenRealHarness.fixture";
import type { KitsetBom, ProjectTechcard } from "./api";

vi.setConfig({ testTimeout: 150_000 });

/*
 * Повторный заказ (владелец 10.12): 713К.4.1 КБ1 — то же изделие, что выданная 713К.4 КБ1, а карта пустая. Генератор
 * предлагает взять настройки выданной карты; до нажатия форма не меняется и ничего не пишется.
 */
const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
const records = (rows: Array<Record<string, string>>) => ({ metadata: null, columns: [], records: rows.map((fields, i) => ({ id: `r${i}`, fields })) });

const base = { source_calculation: "", deadline: null, manual_operation_keys: [], created_at: "2026-10-17T10:00:00+03:00" };
const issued: ProjectTechcard = {
  ...base, id: "40000000-0000-0000-0000-000000000713", version: 40, project: "713К.4", item_index: "КБ1", product_name: "Кабельная сборка  Жгут НВ4",
  status: "Выдана", revision: 35, updated_at: "2026-12-10T18:35:13+03:00", issued_at: "2026-10-16T15:45:22+03:00",
  document: { build_config: { tab: "complex", gen_state: genSnapshot(DSA.components, harness(DSA), {}, {}) } } as ProjectTechcard["document"],
};
const empty: ProjectTechcard = {
  ...base, id: "40000000-0000-0000-0000-000000007131", version: 1, project: "713К.4.1", item_index: "КБ1", product_name: "Кабельная сборка Жгут НВ4",
  status: "Черновик", revision: 0, updated_at: "2026-12-09T10:00:00+03:00", issued_at: null, document: null,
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

it("copySources: the same product issued in another project, newest first; own project, drafts and other names are out", () => {
  const other = { ...issued, id: "a", project: "999К.1", updated_at: "2026-12-11T10:00:00+03:00" };
  const found = copySources(empty, [issued, other, { ...issued, id: "b", project: "713К.4.1" }, { ...issued, id: "c", status: "Черновик" },
    { ...issued, id: "d", product_name: "Кабельная сборка Жгут НВ5" }]);
  expect(found.map((item) => item.id)).toEqual(["a", issued.id]);
  expect(copySources({ ...empty, product_name: " " }, [issued])).toEqual([]);
  expect(copyMatchText({ same: 28, total: 28, added: 0 })).toBe("состав совпадает: 28 из 28");
  expect(copyMatchText({ same: 26, total: 28, added: 1 })).toBe("совпадает 26 из 28 строк состава, новых строк 1");
});

it("an empty card of a repeat order offers the issued card of the same product and takes its form on the button", async () => {
  mockApi([issued, empty]);
  render(<TcGenerator card={empty} kit={kit} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} />);
  const total = DSA.components.length;
  const offer = await screen.findByText(new RegExp(`состав совпадает: ${total} из ${total}`));
  expect(offer).toHaveTextContent("Это изделие уже выпускалось: 713К.4 КБ1, ревизия 35");
  // До нажатия форма — обычный засев пустой карты: шести разъёмов жгута из снимка в ней нет.
  const connectors = () => document.querySelectorAll('[aria-label^="Удалить разъём"]').length;
  const before = connectors();
  expect(before).toBeLessThan(6);
  fireEvent.click(screen.getByRole("button", { name: "Взять настройки из 713К.4 КБ1" }));
  expect(await screen.findByText(/^Настройки взяты из 713К\.4 КБ1, ревизия 35\. Проверьте тираж и длины/)).toHaveAttribute("role", "status");
  expect(connectors()).toBe(6);
  expect(screen.queryByText(/Это изделие уже выпускалось/)).toBeNull();
});

it("no issued card of the same product — no offer, and the source card is not read", async () => {
  mockApi([{ ...issued, product_name: "Другое изделие" }, empty]);
  render(<TcGenerator card={empty} kit={kit} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} />);
  await screen.findAllByRole("tab");
  await new Promise((resolve) => setTimeout(resolve, 100));
  expect(screen.queryByText(/Это изделие уже выпускалось/)).toBeNull();
  expect(reads).toEqual([]);
});

it("a form already edited is replaced only after the person confirms", async () => {
  mockApi([issued, empty]);
  render(<TcGenerator card={empty} kit={kit} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} />);
  await screen.findByText(/Это изделие уже выпускалось/);
  const connectors = () => document.querySelectorAll('[aria-label^="Удалить разъём"]').length;
  // Правка формы: включён первый переключатель обработки.
  const sw = document.querySelector<HTMLInputElement>(".gsw input:not(:checked)")!;
  fireEvent.click(sw);
  const edited = connectors();
  expect(await screen.findByText(/В форме уже есть ваши правки — перенос заменит их/)).toBeInTheDocument();
  const ask = vi.spyOn(window, "confirm").mockReturnValue(false);
  fireEvent.click(screen.getByRole("button", { name: "Взять настройки из 713К.4 КБ1" }));
  expect(ask).toHaveBeenCalledWith(expect.stringContaining("заменят всё введённое"));
  expect(connectors()).toBe(edited);
  expect(screen.queryByText(/^Настройки взяты из/)).toBeNull();
  ask.mockReturnValue(true);
  fireEvent.click(screen.getByRole("button", { name: "Взять настройки из 713К.4 КБ1" }));
  expect(await screen.findByText(/^Настройки взяты из 713К\.4 КБ1, ревизия 35\./)).toBeInTheDocument();
  expect(connectors()).toBe(6);
});

it("the same name over a different composition is another product — no offer", async () => {
  mockApi([issued, empty]);
  const other: KitsetBom = { ...kit, components: kit.components.slice(0, 2).map((c, i) => ({ ...c, art: `OTHER-${i}`, name: `Другое ${i}` })) };
  render(<TcGenerator card={empty} kit={other} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} />);
  await screen.findAllByRole("tab");
  await new Promise((resolve) => setTimeout(resolve, 150));
  expect(screen.queryByText(/Это изделие уже выпускалось/)).toBeNull();
});
