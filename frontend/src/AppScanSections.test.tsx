import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "./App";
import type { Principal } from "./api";
import { lazyParts } from "./test/lazyParts";

// Ничего не скачано заранее: тест смотрит, что скачает сама оболочка.
lazyParts.ahead = false;

// Разделы качаются по одному; те, где ждут скан, — заранее всем, у кого они в меню (27.12.2026). Модули в файле
// качаются один раз: сначала случаи, где качать нечего.
const fetched = vi.hoisted(() => new Set<string>());
vi.mock("./FulfillmentPage", () => { fetched.add("kitting"); return { FulfillmentPage: () => <h1>Экран комплектации</h1> }; });
vi.mock("./ProductionIntakePage", () => { fetched.add("intake"); return { ProductionIntakePage: () => <h1>Экран приёмки</h1> }; });
vi.mock("./WarehousePage", () => { fetched.add("stock"); return { WarehousePage: () => <h1>Экран склада</h1> }; });
vi.mock("./OperationEtk", () => { fetched.add("etk"); return { OperationEtk: () => null }; });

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

/** Longer than the idle fallback: a preload that was going to start has started. */
const settle = () => new Promise((resolve) => setTimeout(resolve, 500));

it("a person without the scanning sections in the menu fetches neither", async () => {
  serve(person("КБ", { requests: "view", procurement: "view" }));
  render(<App />);
  await menu();
  await settle();
  expect([...fetched]).toEqual([]);
});

it("the ТСД fetches no ЭТК window either, even for a person with «Задания»", async () => {
  window.history.replaceState({}, "", "/?section=tsd");
  serve(person("Склад", { myops: "edit", warehouse: "edit" }));
  render(<App />);
  await waitFor(() => expect(document.title).toBe("ТСД склада — Fraxis ERP"));
  await settle();
  expect([...fetched]).toEqual([]);
});

it("the ТСД has its own screen and fetches neither, whatever the rights", async () => {
  window.history.replaceState({}, "", "/?section=tsd");
  serve(person("Склад", { warehouse: "edit", fulfillment: "edit", shipping_goods: "edit" }));
  render(<App />);
  await waitFor(() => expect(document.title).toBe("ТСД склада — Fraxis ERP"));
  await settle();
  expect([...fetched]).toEqual([]);
});

it("whoever has them in the menu gets them ahead, own work or not: opened, they are on screen with the click", async () => {
  // Not this person's «Моя работа»: the rights only let them look.
  serve(person("КБ", { requests: "edit", projects: "edit", techcards: "edit", warehouse: "view", fulfillment: "view", shipping: "view" }));
  render(<App />);
  const nav = await menu();
  await waitFor(() => expect([...fetched].sort()).toEqual(["intake", "kitting"]));
  await settle();  // the modules are asked for; let both arrive
  for (const toggle of nav.queryAllByRole("button", { expanded: false })) fireEvent.click(toggle);
  fireEvent.click(nav.getByRole("button", { name: /Комплектация и выдача/ }));
  // getBy, not findBy: no «Загрузка…» in between, so the scanner's next keys meet the section's own listener.
  expect(screen.getByRole("heading", { name: "Экран комплектации" })).toBeInTheDocument();
  fireEvent.click(nav.getByRole("button", { name: /Приёмка с производства/ }));
  expect(screen.getByRole("heading", { name: "Экран приёмки" })).toBeInTheDocument();
  // Any other section comes when it is opened.
  fireEvent.click(nav.getAllByRole("button", { name: "Склад" }).find((button) => button.classList.contains("nav-item"))!);
  expect(await screen.findByRole("heading", { name: "Экран склада" })).toBeInTheDocument();
});

it("a fitter with «Задания» in the menu gets the ЭТК window ahead", async () => {
  serve(person("Монтажный участок", { myops: "edit" }));
  render(<App />);
  await menu();
  await waitFor(() => expect([...fetched]).toContain("etk"));
});
