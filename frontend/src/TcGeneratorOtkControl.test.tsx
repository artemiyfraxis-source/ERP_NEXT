import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { TcGenerator } from "./TcGenerator";
import type { KitsetBom, ProjectTechcard } from "./api";
import { pressBuild } from "./test/pressBuild";

/* «Норма заказчика (КД)» на вкладке КОАКС под «Контролем КСВН» (владелец 23.10: «норма заказчика — на этапе ТК; я
   главный на производстве по технологии, я задаю»). */

const card: ProjectTechcard = {
  id: "40000000-0000-0000-0000-000000000009", version: 2, project: "P-100", item_index: "КБ1", product_name: "Сборка RG316 150mm",
  source_calculation: "", deadline: null, status: "Выдана", revision: 1, manual_operation_keys: [],
  created_at: "2026-10-23T10:00:00+03:00", updated_at: "2026-10-23T10:00:00+03:00", issued_at: "2026-10-23T10:00:00+03:00",
  document: {
    operations: [],
    build_config: { mode: "coax", tab: "coax", ops: [], coax: {
      sideA: { article: "SMA-J" }, sideB: { article: "SMA-K" }, vswrControl: { mode: "all", every: null },
    }, otkControl: { mode: "sample", every: 20 } },
    coaxVswrNorm: { status: "ok", vswrMax: 1.5, bandMhz: [700, 2700], source: "customer", basis: "ТУ 16-505.123, п. 3.4",
      components: { status: "ok", vswrMax: 2.06, bandMhz: [1, 6000] } },
  },
};

const kit: KitsetBom = {
  project: "P-100", index: "КБ1", name: "Сборка RG316 150mm", run: "1", part_qty: "1", calc_source: "", calc_ops: [],
  components: [
    { id: "k", kd: "", type: "Кабель", name: "RG316", art: "RG316", qty: 0.2 },
    { id: "a", kd: "", type: "Соед", name: "SMA", art: "SMA-J", qty: 1 },
    { id: "b", kd: "", type: "Соед", name: "SMA", art: "SMA-K", qty: 1 },
  ],
};

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function mockApi() {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/techcards/templates") return json({ metadata: null, items: [
      { id: "cut", code: "CUT_WIRE_auto", side: "", title: "CUT_WIRE_auto | Резка", name: "Резка", category: "Резка", steps: 1, tooling: 1 },
      { id: "vswr", code: "CTRL_VSWR_coax", side: "", title: "CTRL_VSWR_coax | Контроль КСВН", name: "Контроль КСВН", category: "Контроль", steps: 1, tooling: 1 },
    ] });
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, columns: [], records: [] });
    if (path.startsWith("/api/techcards/kitsets/") || path.startsWith("/api/techcards/assembly/")) return json({ items: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
}

afterEach(() => vi.restoreAllMocks());

const otk = () => screen.findByRole("radiogroup", { name: "Контроль ОТК" });

it("a built card reopens with its «Контроль ОТК» and sends the changed mode to the build", async () => {
  mockApi();
  const onBuild = vi.fn();
  render(<TcGenerator card={card} busy={false} onBuild={onBuild} onDiscard={vi.fn()} kit={kit} />);

  const seg = await otk();
  await waitFor(() => expect(within(screen.getByRole("radiogroup", { name: "Контроль ОТК" })).getByRole("radio", { name: "1 из N" })).toBeChecked());
  expect(screen.getByLabelText("Выборка ОТК: одно изделие из")).toHaveValue("20");

  fireEvent.change(screen.getByLabelText("Выборка ОТК: одно изделие из"), { target: { value: "40" } });
  vi.spyOn(window, "confirm").mockReturnValue(true);
  pressBuild("Пересобрать");
  await waitFor(() => expect(onBuild).toHaveBeenCalled());
  expect(onBuild.mock.calls[0][0].otkControl).toEqual({ mode: "sample", every: 40 });
});

it("«Каждое изделие» leaves no otkControl in the config; «Без проверки» and «1 шт. на партию» are offered", async () => {
  mockApi();
  const onBuild = vi.fn();
  render(<TcGenerator card={card} busy={false} onBuild={onBuild} onDiscard={vi.fn()} kit={kit} />);

  const seg = await otk();
  expect(within(seg).getByRole("radio", { name: "1 шт. на партию" })).toBeInTheDocument();
  expect(within(seg).getByRole("radio", { name: "Без проверки" })).toBeInTheDocument();
  fireEvent.click(within(seg).getByRole("radio", { name: "Каждое изделие" }));
  expect(screen.queryByLabelText("Выборка ОТК: одно изделие из")).toBeNull();
  vi.spyOn(window, "confirm").mockReturnValue(true);
  pressBuild("Пересобрать");
  await waitFor(() => expect(onBuild).toHaveBeenCalled());
  expect(onBuild.mock.calls[0][0]).not.toHaveProperty("otkControl");
});

/* Ручная сборка: сохранённый «Контроль ОТК» лежит в конфиге ручной сборки — решает форма, а не он. */
const manualCard: ProjectTechcard = {
  ...card, item_index: "КБ2", product_name: "Жгут 300мм",
  document: {
    kit: { part_quantity: "1", mode: "manual" }, operations: [], warnings: [],
    build_config: {
      mode: "manual", assemblyIndex: "КБ2", assemblyName: "Жгут 300мм", partQty: 1,
      ops: [{ type: "customOp", seq: 1, label: "Пайка", qty: "1", tPrep: "60", tOp: "30", steps: [], tooling: [] }],
      route: { blocks: [{ key: "b1", name: "Жгут", ops: [1], final: true }], edges: [] },
      otkControl: { mode: "sample", every: 20 },
    },
  },
};
const manualKit: KitsetBom = { ...kit, index: "КБ2", name: "Жгут 300мм", components: [
  { id: "w", kd: "", type: "Провод", name: "НВ4 0,2 красный", art: "НВ4 0,2 красный", qty: 0.35 },
] };

function mockManualApi() {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/techcards/templates") return json({ metadata: null, items: [] });
    if (path.startsWith("/api/references/")) return json({ metadata: null, columns: [], records: [] });
    if (path.startsWith("/api/techcards/connector-families")) return json({ items: [], match: null });
    if (path === "/api/techcards/harness-components") return json([]);
    if (path.startsWith("/api/techcards/assembly/drafts?")) return json({ items: [] });
    if (path.startsWith("/api/techcards/kitsets/") || path.startsWith("/api/techcards/assembly/")) return json({ items: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
}

it.each([
  ["Каждое изделие", undefined],
  ["1 шт. на партию", { mode: "batch", every: null }],
] as const)("on the manual tab the form's «%s» wins over the saved otkControl", async (choice, expected) => {
  mockManualApi();
  const onBuild = vi.fn();
  render(<TcGenerator card={manualCard} busy={false} onBuild={onBuild} onDiscard={vi.fn()} kit={manualKit} />);
  expect(await screen.findByText("Ручная сборка", { selector: "[role=tab][aria-selected=true]" }, { timeout: 10000 })).toBeInTheDocument();
  const seg = await otk();
  await waitFor(() => expect(within(seg).getByRole("radio", { name: "1 из N" })).toBeChecked());
  fireEvent.click(within(seg).getByRole("radio", { name: choice }));
  vi.spyOn(window, "confirm").mockReturnValue(true);
  pressBuild("Пересобрать");
  await waitFor(() => expect(onBuild).toHaveBeenCalled());
  const config = onBuild.mock.calls[0][0];
  expect(config.mode).toBe("manual");
  if (expected) expect(config.otkControl).toEqual(expected);
  else expect(config).not.toHaveProperty("otkControl");
});
