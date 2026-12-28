import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "./App";
import type { Principal } from "./api";

// Пока кусок следующего раздела качается, прежний раздел снят, а не спрятан: скан, который никто не видит, не делает ничего.
const stage = vi.hoisted(() => {
  let open: () => void = () => {};
  const gate = new Promise<void>((resolve) => { open = resolve; });
  return { gate, open: () => open(), heard: [] as string[], listening: false };
});
vi.mock("./FulfillmentPage", async () => {
  const { useEffect } = await import("react");
  const { useScanAnywhere } = await import("./scanHandoff");
  return {
    FulfillmentPage: () => {
      useScanAnywhere((code) => stage.heard.push(code), true);
      useEffect(() => { stage.listening = true; return () => { stage.listening = false; }; }, []);
      return <h1>Экран комплектации</h1>;
    },
  };
});
vi.mock("./WarehousePage", async () => {
  await stage.gate;
  return { WarehousePage: () => <h1>Экран склада</h1> };
});

const principal: Principal = {
  user: { id: "10000000-0000-0000-0000-000000000001", email: "staff@example.test", name: "Сотрудник", department: "Склад" },
  roles: ["operator"], access_level: "operator", permissions: { warehouse: "edit", fulfillment: "edit" },
};

const scan = (code: string) => {
  for (const key of code) fireEvent.keyDown(document.activeElement ?? document.body, { key });
  fireEvent.keyDown(document.activeElement ?? document.body, { key: "Enter" });
};

afterEach(() => { cleanup(); vi.restoreAllMocks(); window.localStorage.clear(); window.history.replaceState({}, "", "/"); });

it("a scan while the next section loads reaches nothing of the previous one", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => new Response(
    JSON.stringify(String(input) === "/api/auth/me" ? principal : String(input) === "/api/auth/ui-settings" ? { views: {} } : {}),
    { status: String(input).startsWith("/api/auth/") ? 200 : 404, headers: { "Content-Type": "application/json" } }));
  window.history.replaceState({}, "", "/?section=kitting");
  render(<App />);
  // The heading is on screen before the effects that attach the listener have run.
  await waitFor(() => expect(stage.listening).toBe(true));
  scan("FRX.26.0000001");
  await waitFor(() => expect(stage.heard).toEqual(["FRX.26.0000001"]));

  fireEvent.click(within(screen.getByRole("navigation", { name: "Основная навигация" })).getAllByRole("button", { name: "Склад" }).find((button) => button.classList.contains("nav-item"))!);
  expect(screen.getByText("Загрузка…")).toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: "Экран комплектации", hidden: true })).toBeNull();
  expect(stage.listening).toBe(false);
  scan("FRX.26.0000002");
  expect(stage.heard).toEqual(["FRX.26.0000001"]);

  await act(async () => { stage.open(); });
  expect(await screen.findByRole("heading", { name: "Экран склада" })).toBeInTheDocument();
});
