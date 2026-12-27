import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "./App";
import type { Principal } from "./api";

// Разделы качаются по одному; те, где ждут скан, — заранее тому, чья это работа (27.12.2026).
const fetched = vi.hoisted(() => new Set<string>());
vi.mock("./FulfillmentPage", () => { fetched.add("kitting"); return { FulfillmentPage: () => <h1>Экран комплектации</h1> }; });
vi.mock("./ProductionIntakePage", () => { fetched.add("intake"); return { ProductionIntakePage: () => <h1>Экран приёмки</h1> }; });
vi.mock("./WarehousePage", () => { fetched.add("stock"); return { WarehousePage: () => <h1>Экран склада</h1> }; });

const person = (department: string, permissions: Principal["permissions"]): Principal => ({
  user: { id: "10000000-0000-0000-0000-000000000001", email: "staff@example.test", name: "Сотрудник", department },
  roles: ["operator"], access_level: "operator", permissions,
});

function serve(principal: Principal) {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => new Response(
    JSON.stringify(String(input) === "/api/auth/me" ? principal : String(input) === "/api/auth/ui-settings" ? { views: {} } : {}),
    { status: String(input).startsWith("/api/auth/") ? 200 : 404, headers: { "Content-Type": "application/json" } }));
}

const menu = async () => within(await screen.findByRole("navigation", { name: "Основная навигация" }));

afterEach(() => { cleanup(); vi.restoreAllMocks(); window.localStorage.clear(); window.history.replaceState({}, "", "/"); });

it("«Сегодня» of a person without scanning work fetches no section", async () => {
  serve(person("КБ", { requests: "view", procurement: "view" }));
  render(<App />);
  await menu();
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect([...fetched]).toEqual([]);
});

it("a storekeeper gets the scanning sections ahead: opened, they are on screen with the click", async () => {
  serve(person("Склад", { receiving: "edit", warehouse: "edit", fulfillment: "edit", shipping_goods: "edit" }));
  render(<App />);
  const nav = await menu();
  await waitFor(() => expect([...fetched].sort()).toEqual(["intake", "kitting"]));
  fireEvent.click(nav.getByRole("button", { name: /Комплектация и выдача/ }));
  // getBy, not findBy: no «Загрузка…» in between, so the scanner's next keys meet the section's own listener.
  expect(screen.getByRole("heading", { name: "Экран комплектации" })).toBeInTheDocument();
  fireEvent.click(nav.getByRole("button", { name: /Приёмка с производства/ }));
  expect(screen.getByRole("heading", { name: "Экран приёмки" })).toBeInTheDocument();
  // Any other section comes when it is opened.
  fireEvent.click(nav.getByRole("button", { name: "Склад" }));
  expect(await screen.findByRole("heading", { name: "Экран склада" })).toBeInTheDocument();
});
