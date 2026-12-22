import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterAll, beforeAll, beforeEach, expect, it, vi } from "vitest";
import { TcGenerator } from "./TcGenerator";
import { resetPinoutHousings } from "./PinoutDiagram";
import type { KitsetBom, ProjectTechcard } from "./api";

vi.setConfig({ testTimeout: 30_000 });

// 14.12.2026: провод находится в БД.ПРОВ по тому же правилу марки, что в ЭТК; строка, чья марка только добавляет слова, —
// «похожая строка»: подсказка в строке кабеля и действие «Взять марку из БД» (решает технолог), значения из неё не берутся.
const card: ProjectTechcard = {
  id: "40000000-0000-0000-0000-000000000078", version: 1, project: "100К.1", item_index: "КБ1", product_name: "Кабель патч",
  source_calculation: "", deadline: null, status: "Черновик", revision: 0, document: null, manual_operation_keys: [],
  created_at: "2026-12-14T10:00:00+01:00", updated_at: "2026-12-14T10:00:00+01:00", issued_at: null,
};
const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
const PROV = [
  { id: "p1", tab: "cab_lan", cable_kind: "lan", fields: { "Марка": "ParLan Patch U/UTP Cat5e PVC 4х2х0,60", "Число жил": "8", "Наружный диаметр, мм": "5,6" } },
  { id: "p2", tab: "prov", cable_kind: "wire", fields: { "Марка": "ПВВС 4×0,35", "Число жил": "1" } },
];

beforeAll(() => {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
});
afterAll(() => { vi.unstubAllGlobals(); });
beforeEach(() => {
  resetPinoutHousings();
  window.localStorage.clear();
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    if (path.startsWith("/api/references/tech-operations?tab=prov")) return json({ metadata: null, columns: [], records: PROV });
    if (path.startsWith("/api/techcards/connector-families")) return json({ items: [], match: null });
    if (path === "/api/references/technology/resolve-terminal") return json({ applicator: "", crimp_height: "", pull_force: "", by_section: [] });
    if (path.includes("/harness/") && method === "GET") return json({ document: null, design: null, revision: null, warnings: [] });
    if (method !== "GET") throw new Error(`Unexpected write: ${method} ${path}`);
    return json({ metadata: null, items: [], columns: [], records: [] });
  });
});

const kitOf = (wire: string): KitsetBom => ({
  project: "100К.1", index: "КБ1", name: card.product_name, run: "10", part_qty: "10", calc_source: "", calc_ops: [],
  components: ([["Провод", wire, 1]] as Array<[string, string, number]>).map(([type, art, qty], i) => ({ id: `kit-${i}`, kd: "", type, name: art, art, qty })),
});

it("похожая строка: подсказка у кабеля, «Взять марку из БД» ставит марку в название и подсказка уходит", async () => {
  render(<TcGenerator card={card} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kitOf("ParLan Patch U/UTP Cat5e 4x2x0,60")} />);
  const hint = await screen.findByText("«ParLan Patch U/UTP Cat5e 4x2x0,60» не найден в БД; похожая строка: «ParLan Patch U/UTP Cat5e PVC 4х2х0,60»");
  expect(hint).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Кабель 1: взять марку «ParLan Patch U/UTP Cat5e PVC 4х2х0,60» в название" }));
  await waitFor(() => expect(screen.queryByText(/не найден в БД/)).toBeNull());
  expect(screen.getByText("В карте «ParLan Patch U/UTP Cat5e 4x2x0,60» уйдёт под маркой из БД: «ParLan Patch U/UTP Cat5e PVC 4х2х0,60»")).toBeInTheDocument();
  // Технолог передумал: название снова как в составе, подсказка вернулась.
  fireEvent.click(screen.getByRole("button", { name: "Кабель 1: вернуть название из состава" }));
  expect(await screen.findByText(/не найден в БД; похожая строка/)).toBeInTheDocument();
});

it("найденный провод (другое написание той же марки) — без подсказки; нет ни записи, ни похожей — тоже", async () => {
  const { unmount } = render(<TcGenerator card={card} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kitOf("ПВВС 4x0,35мм")} />);
  expect(await screen.findByLabelText("Жил в кабеле 1")).toBeInTheDocument();
  expect(screen.queryByText(/не найден в БД/)).toBeNull();
  unmount();
  render(<TcGenerator card={card} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kitOf("Кабель Z 9x9")} />);
  expect(await screen.findByLabelText("Кол-во кабеля 1")).toBeInTheDocument();
  expect(screen.queryByText(/не найден в БД/)).toBeNull();
});
