import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Principal } from "./api";
import { PackDecision, PackingPermissionWindow } from "./PackingPermissionWindow";
import { setRightsPrincipal } from "./rights";

const person = (permissions: Principal["permissions"]) => ({ user: { id: "u1", email: "k@example.test", name: "Сотрудник", department: "Склад" },
  roles: ["storekeeper"], access_level: "storekeeper", permissions }) as Principal;
afterEach(() => { cleanup(); setRightsPrincipal(null); vi.unstubAllGlobals(); });

it("«Отгрузка — склад» на правку даёт редактируемое решение упаковки; просмотр и чужой раздел — нет", () => {
  const label = (permissions: Principal["permissions"], editable = true) => {
    setRightsPrincipal(person(permissions));
    const view = render(<PackDecision project="П" editable={editable} />);
    const text = screen.getByRole("button").textContent;
    view.unmount();
    return text;
  };
  expect(label({ shipping_goods: "edit", shipping: "view" })).toBe("Разрешить упаковку по КБ");
  expect(label({ shipping: "edit" })).toBe("Разрешить упаковку по КБ");
  expect(label({ shipping_goods: "view", shipping: "view" })).toBe("Разрешения упаковки по КБ");
  expect(label({ shipping_goods: "edit" }, false)).toBe("Разрешения упаковки по КБ");
});

it("«Разрешить ещё»: «1,5» читается как 1,5, а не 15; не число и минус — отказ под полем, сервер получает точку", async () => {
  setRightsPrincipal(person({ shipping_goods: "edit", shipping: "view" }));
  const permission = { item_index: "КБ1", name: "Жгут", unit: "м", quantity: "10", consumed: "10", remaining: "0", physical_remaining: "4", version: 2, updated_by: null, updated_at: null };
  const bodies: Array<{ permissions?: unknown; lines?: unknown }> = [];
  vi.stubGlobal("fetch", vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method && init.method !== "GET") bodies.push(JSON.parse(String(init.body)));
    return new Response(JSON.stringify({ permissions: [permission] }), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
  render(<PackingPermissionWindow project="П1" editable close={vi.fn()} />);
  const input = await screen.findByLabelText("Разрешить ещё КБ1") as HTMLInputElement;
  for (const [typed, message] of [["abc", "введите число, например 12 или 12,5"], ["-1", "количество не может быть меньше 0"], ["1,1234567", "не более 6 знаков после запятой"]] as const) {
    fireEvent.change(input, { target: { value: typed } });
    expect(input.value).toBe(typed);
    expect(screen.getByText(message)).toBeTruthy();
  }
  fireEvent.change(input, { target: { value: "1,5" } });
  expect(screen.getByText("Общий лимит: 11.5")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: /^(Разрешить|Сохранить разрешения)/ }));
  await waitFor(() => expect(bodies).toHaveLength(1));
  expect(JSON.stringify(bodies[0])).toContain("11.5");
});

it("КБ в штуках: «1,5» — отказ под полем, «Сохранить» недоступна и запрос не уходит", async () => {
  setRightsPrincipal(person({ shipping_goods: "edit", shipping: "view" }));
  const permission = { item_index: "КБ1", name: "Жгут", unit: "шт", quantity: "10", consumed: "10", remaining: "0", physical_remaining: "4", version: 2, updated_by: null, updated_at: null };
  const writes: unknown[] = [];
  vi.stubGlobal("fetch", vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method && init.method !== "GET") writes.push(init.body);
    return new Response(JSON.stringify({ permissions: [permission] }), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
  render(<PackingPermissionWindow project="П1" editable close={vi.fn()} />);
  const input = await screen.findByLabelText("Разрешить ещё КБ1");
  fireEvent.change(input, { target: { value: "1,5" } });
  expect(screen.getByText("штуки — только целым числом")).toBeTruthy();
  expect((screen.getByRole("button", { name: /^(Разрешить|Сохранить разрешения)/ }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: /^(Разрешить|Сохранить разрешения)/ }));
  expect(writes).toHaveLength(0);
});
