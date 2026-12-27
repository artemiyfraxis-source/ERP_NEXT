import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Principal } from "./api";
import { PackDecision, PackingPermissionWindow } from "./PackingPermissionWindow";
import { setRightsPrincipal } from "./rights";

const person = (permissions: Principal["permissions"]) => ({ user: { id: "u1", email: "k@example.test", name: "Сотрудник", department: "Склад" },
  roles: ["storekeeper"], access_level: "storekeeper", permissions }) as Principal;
afterEach(() => { cleanup(); document.querySelector(".pack-toast")?.remove(); setRightsPrincipal(null); vi.unstubAllGlobals(); });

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
  expect(screen.getByRole("button", { name: "Разрешить 1,5 м · КБ1" })).toBeTruthy();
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

it("заголовок повторяет кнопку; сохранили — окно закрылось, итог тостом, даже если экран не перечитался", async () => {
  setRightsPrincipal(person({ shipping: "edit" }));
  const permission = { item_index: "КБ1", name: "Жгут", unit: "шт", quantity: "0", consumed: "0", remaining: "0", physical_remaining: "4", version: 0, updated_by: null, updated_at: null };
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ permissions: [permission] }))));
  const close = vi.fn();
  render(<PackingPermissionWindow project="614К.1" items={["КБ1"]} editable close={close} saved={async () => { throw new Error("нет связи"); }} />);
  expect(screen.getByRole("heading", { name: "Разрешить упаковку · 614К.1" })).toBeTruthy();
  fireEvent.click(await screen.findByRole("button", { name: "Разрешить 4 шт · КБ1" }));
  await waitFor(() => expect(close).toHaveBeenCalledTimes(1));
  expect(screen.getByRole("status").textContent).toBe("Разрешено упаковать: 4 шт · КБ1");
  expect(screen.queryByText(/не сохранены/)).toBeNull();
});

it("окно закрыли, пока сохраняется: поздний ответ ничего не закрывает — там может стоять окно другого проекта", async () => {
  setRightsPrincipal(person({ shipping: "edit" }));
  const permission = { item_index: "КБ1", name: "Жгут", unit: "шт", quantity: "0", consumed: "0", remaining: "0", physical_remaining: "4", version: 0, updated_by: null, updated_at: null };
  let answer: (value: Response) => void = () => undefined;
  vi.stubGlobal("fetch", vi.fn((_input: RequestInfo | URL, init?: RequestInit) => init?.method === "POST" ? new Promise<Response>((resolve) => { answer = resolve; })
    : Promise.resolve(new Response(JSON.stringify({ permissions: [permission] })))));
  const close = vi.fn(), saved = vi.fn(async () => undefined);
  const view = render(<PackingPermissionWindow project="П1" items={["КБ1"]} editable close={close} saved={saved} />);
  fireEvent.click(await screen.findByRole("button", { name: "Разрешить 4 шт · КБ1" }));
  view.unmount();
  answer(new Response(JSON.stringify({ permissions: [permission] })));
  await waitFor(() => expect(saved).toHaveBeenCalled());
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(close).not.toHaveBeenCalled();
});
