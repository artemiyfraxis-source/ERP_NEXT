import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PackDecision } from "./shippingCells";
import { PackingPermissionWindow } from "./PackingPermissionWindow";
import { setRightsPrincipal } from "./rights";
afterEach(() => { setRightsPrincipal(null); vi.unstubAllGlobals(); });
const permission = { item_index: "КБ1", name: "Сборка", quantity: "10", consumed: "4", remaining: "6", physical_remaining: "8", version: 3 };
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status });
async function open() { render(<PackDecision project="П" editable />); fireEvent.click(screen.getByRole("button", { name: "Разрешить упаковку по КБ" })); }
/** Окно, открытое ради названных КБ (карточка доски, окно упаковки). */
const openFor = (items: string[]) => render(<PackingPermissionWindow project="П" items={items} editable close={vi.fn()} />);
const posted = () => JSON.parse(String(vi.mocked(fetch).mock.calls.find((call) => call[1]?.method === "POST")![1]!.body)).lines;
/** Кнопка окна: «Разрешить N шт», когда только добавляют; иначе «Сохранить разрешения · K КБ»; нечего — «Разрешить». */
const save = () => screen.getByRole("button", { name: /^(Разрешить($| \d)|Сохранить разрешения)/ });
describe("PackDecision", () => {
  it("posts only explicitly selected KB and absolute cap with CAS version", async () => {
    const fetcher = vi.fn(async (_url: unknown, _init?: RequestInit) => json({ permissions: [permission, { ...permission, item_index: "КБ2" }] }));
    vi.stubGlobal("fetch", fetcher); await open();
    const input = await screen.findByLabelText("Разрешить ещё КБ1");
    expect(save()).toBeDisabled();
    expect(screen.getByLabelText("Изменить КБ2")).not.toBeChecked();
    fireEvent.change(input, { target: { value: "8" } });
    fireEvent.click(save());
    await screen.findByText("Разрешения упаковки сохранены");
    expect(JSON.parse(String(fetcher.mock.calls[1][1]?.body))).toEqual({ project: "П", lines: [{ item_index: "КБ1", quantity: "12", version: 3 }] });
  });
  it("rejects negative remaining permission without a write", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ permissions: [permission] }))); await open();
    fireEvent.change(await screen.findByLabelText("Разрешить ещё КБ1"), { target: { value: "-2" } });
    // Отказ — под полем, сохранить нельзя: запроса на запись нет.
    expect(await screen.findByText(/не может быть меньше 0|введите число/)).toBeInTheDocument();
    expect(save()).toBeDisabled();
    expect(fetch).toHaveBeenCalledTimes(1);
  });
  it("CAS reload preserves input and uses refreshed version on retry", async () => {
    let posts = 0;
    vi.stubGlobal("fetch", vi.fn(async (_url, init) => init?.method === "POST"
      ? (++posts === 1 ? json({ detail: "Конфликт" }, 409) : json({ permissions: [{ ...permission, version: 5 }] }))
      : json({ permissions: [{ ...permission, version: posts ? 4 : 3 }] })));
    await open(); fireEvent.change(await screen.findByLabelText("Разрешить ещё КБ1"), { target: { value: "8" } });
    fireEvent.click(save());
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(3));
    expect(screen.getByLabelText("Разрешить ещё КБ1")).toHaveValue("8");
    fireEvent.click(save());
    await screen.findByText("Разрешения упаковки сохранены");
    expect(JSON.parse(String(vi.mocked(fetch).mock.calls[3][1]?.body)).lines[0].version).toBe(4);
  });
  it("failed loading invents no permission", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ detail: "Нет связи" }, 503))); await open();
    expect(await screen.findByRole("alert")).toHaveTextContent("Нет связи");
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
  });
  it("warehouse with «Отгрузка — склад» edit can edit the permission (owner 27.11)", async () => {
    setRightsPrincipal({ user: { id: "u", name: "Склад", email: "s@example.test", department: "Склад" }, roles: ["receiver"], permissions: { shipping: "view", shipping_goods: "edit" } });
    vi.stubGlobal("fetch", vi.fn(async () => json({ permissions: [permission] })));
    render(<PackDecision project="П" editable />); fireEvent.click(screen.getByRole("button", { name: "Разрешить упаковку по КБ" }));
    expect(await screen.findByLabelText("Изменить КБ1")).toBeEnabled();
  });
  it("a user with view only on both shipping sections sees permissions read-only", async () => {
    setRightsPrincipal({ user: { id: "u", name: "Склад", email: "s@example.test", department: "Склад" }, roles: ["receiver"], permissions: { shipping: "view", shipping_goods: "view" } });
    vi.stubGlobal("fetch", vi.fn(async () => json({ permissions: [permission] })));
    render(<PackDecision project="П" editable />); fireEvent.click(screen.getByRole("button", { name: "Разрешения упаковки по КБ" }));
    expect(await screen.findByLabelText("Изменить КБ1")).toBeDisabled();
    expect(screen.queryByLabelText("Разрешить ещё КБ1")).not.toBeInTheDocument();
  });
  it.each([
    { quantity: "0", consumed: "0", remaining: "0", physical_remaining: "330", expected: "330", version: 0 },
    { quantity: "24", consumed: "24", remaining: "0", physical_remaining: "476", expected: "500", version: 0 },
  ])("the КБ the window was opened for comes ticked with its remainder — one press grants it ($expected total)", async (values) => {
    const fetcher = vi.fn(async () => json({ permissions: [{ ...permission, ...values }] }));
    vi.stubGlobal("fetch", fetcher); openFor(["КБ1"]);
    expect(await screen.findByLabelText("Разрешить ещё КБ1")).toHaveValue(values.physical_remaining);
    expect(screen.getByLabelText("Изменить КБ1")).toBeChecked();
    expect(fetcher).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: `Разрешить ${values.physical_remaining} шт · КБ1` }));
    await screen.findByText("Разрешения упаковки сохранены");
    expect(posted()).toEqual([{ item_index: "КБ1", quantity: values.expected, version: 0 }]);
  });
  it("preserves unused permission above physical stock and prevents no-op success", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ permissions: [{ ...permission, quantity: "24", remaining: "20" }] })));
    await open(); expect(await screen.findByLabelText("Разрешить ещё КБ1")).toHaveValue("20");
    fireEvent.click(screen.getByLabelText("Изменить КБ1"));
    expect(screen.getByLabelText("Разрешить ещё КБ1")).toHaveValue("20");
    expect(save()).toBeDisabled();
    expect(screen.queryByText("Разрешения упаковки сохранены")).not.toBeInTheDocument();
    expect(fetch).toHaveBeenCalledTimes(1);
  });
  it("unchecking a proposed grant does not save it", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ permissions: [permission] }))); await open();
    fireEvent.click(await screen.findByLabelText("Изменить КБ1"));
    fireEvent.click(screen.getByLabelText("Изменить КБ1"));
    expect(save()).toBeDisabled();
    expect(fetch).toHaveBeenCalledTimes(1);
  });
  it("selecting a partially permitted KB does not expand its existing permission", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ permissions: [permission] }))); await open();
    fireEvent.click(await screen.findByLabelText("Изменить КБ1"));
    expect(screen.getByLabelText("Разрешить ещё КБ1")).toHaveValue("6");
    expect(save()).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Разрешить ещё КБ1"), { target: { value: "2" } });
    fireEvent.click(screen.getByLabelText("Изменить КБ1"));
    fireEvent.click(screen.getByLabelText("Изменить КБ1"));
    expect(screen.getByLabelText("Разрешить ещё КБ1")).toHaveValue("2");
  });
  /** КБ1 — разрешения не было; КБ2 — ради неё открыли; КБ3 — разрешение сняли нарочно (версия 2, остаток 0). */
  const several = () => ["КБ1", "КБ2", "КБ3"].map((item_index) => ({ ...permission, item_index, quantity: "4", remaining: "0", physical_remaining: "5", version: item_index === "КБ3" ? 2 : 0 }));
  it("only the КБ the window was opened for is granted; a withdrawn permission stays withdrawn", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ permissions: several() }))); openFor(["КБ2"]);
    await screen.findByLabelText("Разрешить ещё КБ2");
    for (const [index, ticked] of [["КБ1", false], ["КБ2", true], ["КБ3", false]] as const) expect((screen.getByLabelText(`Изменить ${index}`) as HTMLInputElement).checked).toBe(ticked);
    fireEvent.click(screen.getByRole("button", { name: "Разрешить 5 шт · КБ2" }));
    await screen.findByText("Разрешения упаковки сохранены");
    expect(posted()).toEqual([{ item_index: "КБ2", quantity: "9", version: 0 }]);
  });
  it("a named КБ whose permission was given before stays unticked with a hint and goes only when ticked by hand", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ permissions: several() }))); openFor(["КБ1", "КБ2", "КБ3"]);
    const row = async (index: string) => (await screen.findByLabelText(`Изменить ${index}`)).closest("tr")!;
    for (const [index, ticked] of [["КБ1", true], ["КБ2", true], ["КБ3", false]] as const) expect((await row(index)).querySelector("input")!.checked).toBe(ticked);
    expect(await row("КБ3")).toHaveTextContent("разрешение уже выдавалось — отметьте, если нужно ещё");
    expect(await row("КБ1")).not.toHaveTextContent("разрешение уже выдавалось");
    fireEvent.click(screen.getByRole("button", { name: "Разрешить 10 шт · 2 КБ" }));
    await screen.findByText("Разрешения упаковки сохранены");
    expect(posted().map((line: { item_index: string }) => line.item_index)).toEqual(["КБ1", "КБ2"]);
  });
  it("the only КБ named comes ticked whatever its version: the user came for it", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ permissions: several() }))); openFor(["КБ3"]);
    expect(await screen.findByLabelText("Изменить КБ3")).toBeChecked();
    for (const index of ["КБ1", "КБ2"]) expect(screen.getByLabelText(`Изменить ${index}`)).not.toBeChecked();
    expect(screen.queryByText(/разрешение уже выдавалось/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Разрешить 5 шт · КБ3" }));
    await screen.findByText("Разрешения упаковки сохранены");
    expect(posted()).toEqual([{ item_index: "КБ3", quantity: "9", version: 2 }]);
  });
  it("of two named КБ only the never-permitted one comes ticked; the other goes once ticked by hand", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ permissions: several() }))); openFor(["КБ1", "КБ3"]);
    expect(await screen.findByLabelText("Изменить КБ1")).toBeChecked();
    expect(screen.getByLabelText("Изменить КБ3")).not.toBeChecked();
    expect(screen.getByRole("button", { name: "Разрешить 5 шт · КБ1" })).toBeEnabled();
    fireEvent.click(screen.getByLabelText("Изменить КБ3"));
    fireEvent.click(screen.getByRole("button", { name: "Разрешить 10 шт · 2 КБ" }));
    await screen.findByText("Разрешения упаковки сохранены");
    expect(posted()).toEqual([{ item_index: "КБ1", quantity: "9", version: 0 }, { item_index: "КБ3", quantity: "9", version: 2 }]);
  });
  it("of two named КБ, one version 0 and one version 2: the request carries only the first", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ permissions: several() }))); openFor(["КБ1", "КБ3"]);
    fireEvent.click(await screen.findByRole("button", { name: "Разрешить 5 шт · КБ1" }));
    await screen.findByText("Разрешения упаковки сохранены");
    expect(posted()).toEqual([{ item_index: "КБ1", quantity: "9", version: 0 }]);
  });
  it("different units are not added up: the button names each total", async () => {
    const [first, second] = several();
    vi.stubGlobal("fetch", vi.fn(async () => json({ permissions: [{ ...first, unit: "м", physical_remaining: "4" }, { ...second, unit: "шт" }] }))); openFor(["КБ1", "КБ2"]);
    expect(await screen.findByRole("button", { name: "Разрешить 4 м + 5 шт · 2 КБ" })).toBeEnabled();
  });
  it("opened without a КБ (project card, «по КБ»): nothing is ticked and nothing can be sent", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ permissions: several() }))); await open();
    await screen.findByLabelText("Разрешить ещё КБ2");
    for (const index of ["КБ1", "КБ2", "КБ3"]) expect(screen.getByLabelText(`Изменить ${index}`)).not.toBeChecked();
    expect(save()).toBeDisabled();
    expect(fetch).toHaveBeenCalledTimes(1);
  });
  it("the button names the grant: several КБ are counted, a cut of the limit is «Сохранить»", async () => {
    const rows = several();
    vi.stubGlobal("fetch", vi.fn(async () => json({ permissions: [rows[0], { ...rows[1], physical_remaining: "1.5" }, { ...permission, item_index: "КБ3" }] }))); openFor(["КБ1", "КБ2"]);
    await screen.findByLabelText("Разрешить ещё КБ1");
    expect(screen.getByRole("button", { name: "Разрешить 6,5 шт · 2 КБ" })).toBeEnabled();
    fireEvent.change(screen.getByLabelText("Разрешить ещё КБ3"), { target: { value: "1" } });
    expect(screen.getByRole("button", { name: "Сохранить разрешения · 3 КБ" })).toBeEnabled();
  });
  it("read-only: nothing comes ticked", async () => {
    setRightsPrincipal({ user: { id: "u", name: "Склад", email: "s@example.test", department: "Склад" }, roles: ["receiver"], permissions: { shipping: "view", shipping_goods: "view" } });
    vi.stubGlobal("fetch", vi.fn(async () => json({ permissions: [{ ...permission, remaining: "0" }] })));
    render(<PackingPermissionWindow project="П" items={["КБ1"]} editable={false} close={vi.fn()} />);
    expect(await screen.findByLabelText("Изменить КБ1")).not.toBeChecked();
  });
  it("rejects excessive precision rather than rounding a grant", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ permissions: [permission] }))); await open();
    fireEvent.change(await screen.findByLabelText("Разрешить ещё КБ1"), { target: { value: "0.0000005" } });
    fireEvent.click(save());
    expect(await screen.findByRole("alert")).toHaveTextContent("не более 6 знаков");
    expect(fetch).toHaveBeenCalledTimes(1);
  });
  it("adds valid six-decimal permission exactly without floating-point rounding", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ permissions: [{ ...permission, consumed: "99999999999.999999", quantity: "99999999999.999999", remaining: "0" }] }))); await open();
    fireEvent.change(await screen.findByLabelText("Разрешить ещё КБ1"), { target: { value: "0.000001" } });
    fireEvent.click(save());
    await screen.findByText("Разрешения упаковки сохранены");
    expect(JSON.parse(String(vi.mocked(fetch).mock.calls[1][1]?.body)).lines[0].quantity).toBe("100000000000");
  });
  it("explicitly setting zero revokes unused permission but preserves consumed quantity", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ permissions: [permission] }))); await open();
    fireEvent.change(await screen.findByLabelText("Разрешить ещё КБ1"), { target: { value: "0" } });
    fireEvent.click(save());
    await screen.findByText("Разрешения упаковки сохранены");
    expect(JSON.parse(String(vi.mocked(fetch).mock.calls[1][1]?.body)).lines[0].quantity).toBe("4");
  });
  it("read-only context never exposes an editable grant even for an administrator", async () => {
    setRightsPrincipal({ user: { id: "u", name: "Администратор", email: "a@example.test", department: "" }, roles: ["superadmin"], permissions: { shipping: "edit" } });
    vi.stubGlobal("fetch", vi.fn(async () => json({ permissions: [permission] })));
    render(<PackDecision project="П" editable={false} />);
    fireEvent.click(screen.getByRole("button", { name: "Разрешения упаковки по КБ" }));
    expect(await screen.findByLabelText("Изменить КБ1")).toBeDisabled();
    expect(screen.queryByRole("spinbutton")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Сохранить разрешения/ })).not.toBeInTheDocument();
    expect(fetch).toHaveBeenCalledTimes(1);
  });
});
