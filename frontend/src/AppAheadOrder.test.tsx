import { cleanup, render } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "./App";
import type { Principal } from "./api";
import { lazyParts } from "./test/lazyParts";

// Сначала разделы, где ждут скан, и только когда они пришли (или не пришли) — окно «ЭТК» (#1785).
lazyParts.ahead = false;

/** Каждый модуль «качается», пока тест не отпустит его: пришёл или оборвалось. */
const loads = vi.hoisted(() => {
  const asked: string[] = [];
  const gates = new Map<string, { come: () => void; fail: () => void }>();
  const hold = (name: string) => new Promise<void>((resolve, reject) => {
    asked.push(name);
    gates.set(name, { come: resolve, fail: () => reject(new TypeError("Failed to fetch")) });
  });
  return { asked, gates, hold };
});
vi.mock("./FulfillmentPage", async () => { await loads.hold("kitting"); return { FulfillmentPage: () => null }; });
vi.mock("./ProductionIntakePage", async () => { await loads.hold("intake"); return { ProductionIntakePage: () => null }; });
vi.mock("./OperationEtk", async () => { await loads.hold("etk"); return { OperationEtk: () => null }; });

const principal: Principal = {
  user: { id: "10000000-0000-0000-0000-000000000001", email: "staff@example.test", name: "Сотрудник", department: "КБ" },
  roles: ["operator"], access_level: "operator",
  permissions: { myops: "edit", requests: "edit", projects: "edit", warehouse: "view", fulfillment: "view", shipping: "view" },
};

afterEach(() => { cleanup(); vi.restoreAllMocks(); window.localStorage.clear(); });

/** Longer than the idle fallback: what was going to start has started. */
const settle = () => new Promise((resolve) => setTimeout(resolve, 500));
const asked = () => [...loads.asked].sort();

it("the ЭТК window is asked for only after both scan sections settled, whatever the outcome", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => new Response(
    JSON.stringify(String(input) === "/api/auth/me" ? principal : String(input) === "/api/auth/ui-settings" ? { views: {} } : {}),
    { status: String(input).startsWith("/api/auth/") ? 200 : 404, headers: { "Content-Type": "application/json" } }));
  render(<App />);
  await vi.waitFor(() => expect(asked()).toEqual(["intake", "kitting"]), { timeout: 5000 });
  await settle();
  expect(asked()).toEqual(["intake", "kitting"]);
  loads.gates.get("kitting")!.fail();
  await settle();
  expect(asked()).toEqual(["intake", "kitting"]);  // the other one is still on its way
  loads.gates.get("intake")!.come();
  await vi.waitFor(() => expect(asked()).toEqual(["etk", "intake", "kitting"]), { timeout: 5000 });
});
