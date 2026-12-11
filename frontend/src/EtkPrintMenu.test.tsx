import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { Principal, ProjectTechcard } from "./api";
import { EtkSheet } from "./ProjectEtk";

const print = vi.hoisted(() => ({ document: vi.fn(), sheets: vi.fn() }));
vi.mock("./print", async (original) => ({ ...(await original<typeof import("./print")>()), openPrintDocument: print.document }));
vi.mock("./etkPrintStation", async (original) => ({ ...(await original<typeof import("./etkPrintStation")>()), printStationSheets: print.sheets }));

const card = {
  id: "t1", version: 1, project: "999К.1", item_index: "КБ1", product_name: "Жгут", status: "Выдана", revision: 1,
  issued_at: "2026-12-01T10:00:00", updated_at: "2026-12-09T10:00:00",
  document: { kit: { part_quantity: "4" }, operations: [{ position: 1, code: "CUT_WIRE_auto", type: "cutWire", title: "Резка" }] },
} as unknown as ProjectTechcard;
const principal: Principal = { user: { id: "u", email: "t@x.ru", name: "Технолог", department: "" }, roles: [], permissions: {} };

beforeEach(() => {
  window.localStorage.clear();
  vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
    new Response(JSON.stringify({ items: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); print.document.mockClear(); print.sheets.mockClear(); });

it("one «Печать ▾» menu holds both print actions; its items call the handlers of the former buttons", async () => {
  render(<EtkSheet card={card} principal={principal} onChange={() => undefined} />);
  const trigger = await screen.findByRole("button", { name: "Печать ▾" });
  expect(screen.queryByRole("button", { name: "Листы операций" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Печать / PDF" })).toBeNull();
  fireEvent.click(trigger);
  expect(trigger).toHaveAttribute("aria-expanded", "true");
  fireEvent.click(screen.getByRole("menuitem", { name: "Комплект ТД (полный)" }));
  expect(print.document).toHaveBeenCalledTimes(1);
  expect(trigger).toHaveAttribute("aria-expanded", "false");
  fireEvent.click(trigger);
  fireEvent.click(screen.getByRole("menuitem", { name: "Листы операций" }));
  expect(print.sheets).toHaveBeenCalledTimes(1);
});

it("keyboard: ↓ opens on the first item, arrows move, Escape closes and returns focus to the button", async () => {
  render(<EtkSheet card={card} principal={principal} onChange={() => undefined} />);
  const trigger = await screen.findByRole("button", { name: "Печать ▾" });
  trigger.focus();
  fireEvent.keyDown(trigger, { key: "ArrowDown" });
  const items = screen.getAllByRole("menuitem");
  expect(items.map((item) => item.textContent)).toEqual(["Комплект ТД (полный)", "Листы операций"]);
  expect(items[0]).toHaveFocus();
  fireEvent.keyDown(items[0], { key: "ArrowDown" });
  expect(items[1]).toHaveFocus();
  fireEvent.keyDown(items[1], { key: "ArrowDown" });
  expect(items[0]).toHaveFocus();
  fireEvent.keyDown(items[0], { key: "Escape" });
  expect(screen.queryByRole("menu")).toBeNull();
  expect(trigger).toHaveFocus();
});

it("the host's button goes into the head's action group next to «Печать ▾» and calls its handler", async () => {
  const open = vi.fn();
  const { container } = render(<EtkSheet card={card} principal={principal} onChange={() => undefined}
    headActions={<button type="button" onClick={open}>Открыть лист ТК</button>} />);
  const button = await screen.findByRole("button", { name: "Открыть лист ТК" });
  const actions = container.querySelector(".etk-sheet-head-actions") as HTMLElement;
  expect(actions).toContainElement(button);
  expect(actions).toContainElement(screen.getByRole("button", { name: "Печать ▾" }));
  fireEvent.click(button);
  expect(open).toHaveBeenCalledTimes(1);
});
