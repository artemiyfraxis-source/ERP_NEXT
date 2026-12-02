import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PackWindow } from "./PackWindow";
import type { DispatchShipment, IntakeRow } from "./productionIntakeApi";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });
const row = { project: "П", item_index: "КБ1", name: "Сборка", needed: "20", unit: "шт", accepted: "20", packed: "4", good_id: "g1", good_version: 2, pack_permission_remaining: "6", pack_decided: true } as IntakeRow;
const rights = { canEdit: true, canManage: false, canWarehouse: true, canUnship: false };
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const made = { id: "s1", version: 1, number: "ОТГ-1", pl_number: "", dn_number: "", status: "Собрана", lines: [{ id: "l1", project: "П", item_index: "КБ1", picked: "5", name: "Сборка", unit: "шт" }], boxes: [], created_at: "2026-12-02", missing_data: [], missing_ship: [], inherited: [] };
type Call = { url: string; method: string; body: Record<string, any> };
let calls: Call[] = [];

function stub(options: { items?: unknown[]; failAt?: string; packedBoxes?: boolean } = {}) {
  calls = [];
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const body = typeof init?.body === "string" ? JSON.parse(init.body) : {};
    calls.push({ url, method: init?.method ?? "GET", body });
    if (options.failAt && url.includes(options.failAt)) return json({ detail: "сервер отказал" }, 422);
    if (url.includes("item-addressees")) return json({ items: options.items ?? [] });
    if (url.includes("project-ship")) return json({ shipment: made, shipped: false, closed: false, why: "", replayed: false });
    if (url.endsWith("/boxes")) return json({ shipment: { ...made, version: 2, status: options.packedBoxes === false ? "Собрана" : "Упакована", pl_number: options.packedBoxes === false ? "" : "PLП-1", dn_number: options.packedBoxes === false ? "" : "DNП-1" } });
    if (url.endsWith("/head") || url.endsWith("/documents")) return json({ shipment: { ...made, version: 3, ...body, status: "Упакована", pl_number: "PLП-1", dn_number: "DNП-1" } });
    if (url.endsWith("/issue-document")) return json({ shipment: { ...made, version: 4, status: "Упакована", pl_number: "PLП-1", dn_number: "DNП-1" } });
    return json({ addressee: { version: 2 } });
  });
  vi.stubGlobal("fetch", fetcher);
  return fetcher;
}
const show = (rows = [row], shipments: DispatchShipment[] = [], extra = {}) => render(<PackWindow project="П" rows={rows} shipments={shipments} rights={rights} reload={vi.fn()} close={vi.fn()} {...extra} />);
const pick = async (value = "5") => {
  const qty = screen.getByLabelText("Сколько упаковать КБ1");
  fireEvent.change(qty, { target: { value } });
  await waitFor(() => expect(screen.getByRole("button", { name: /^Упаковать \d/ })).toBeEnabled());
};

it("shows the four steps and no «Отгрузить до», «№ УПД» or «Обновить доставку КБ»", async () => {
  stub();
  show();
  for (const name of ["Что упаковать", "Короба", "Данные отправки", "Упаковано, ждёт отгрузки"].slice(0, 3)) expect(screen.getByRole("heading", { name: new RegExp(name) })).toBeInTheDocument();
  expect(screen.queryByText("Отгрузить до")).not.toBeInTheDocument();
  expect(screen.queryByLabelText(/№ УПД/)).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Обновить доставку КБ" })).not.toBeInTheDocument();
  for (const name of ["КБ", "Наименование", "ГРН", "Заказано", "Уже упаковано", "На складе", "Упаковать", "Статус"]) expect(screen.getByRole("columnheader", { name })).toBeInTheDocument();
  expect(screen.getByText("можно паковать")).toBeInTheDocument();
});

it("caps the quantity by permission and blocks the pack button until every КБ is laid out", async () => {
  stub();
  show();
  const qty = screen.getByLabelText("Сколько упаковать КБ1");
  expect(qty).toHaveAttribute("placeholder", "до 6");
  expect(screen.getByRole("button", { name: "Упаковать 0 шт" })).toBeDisabled();
  fireEvent.change(qty, { target: { value: "7" } });
  expect(qty).toHaveAttribute("aria-invalid", "true");
  expect(screen.getByText("Можно не больше 6")).toBeInTheDocument();
  fireEvent.change(qty, { target: { value: "5" } });
  await waitFor(() => expect(screen.getByRole("button", { name: "Упаковать 5 шт · 1 место" })).toBeEnabled());
  expect(screen.getByRole("status")).toHaveTextContent("✓ Разложено: КБ1 5 из 5");
  fireEvent.change(screen.getByLabelText("КБ1 в месте 1"), { target: { value: "3" } });
  expect(screen.getByRole("status")).toHaveTextContent("КБ1 3 из 5");
  expect(screen.getByRole("button", { name: "Упаковать 5 шт · 1 место" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "+ Короб" }));
  fireEvent.click(screen.getByRole("button", { name: "Разложить поровну" }));
  expect(screen.getByLabelText("КБ1 в месте 1")).toHaveValue("3");
  expect(screen.getByLabelText("КБ1 в месте 2")).toHaveValue("2");
  expect(screen.getByRole("button", { name: "Упаковать 5 шт · 2 места" })).toBeEnabled();
});

it("packs in order: ship → boxes → head data → (PL/DN come with the boxes) and sends «—» and the typed fields", async () => {
  stub({ items: [{ item_index: "КБ1", effective: { receiver: "ООО Ромашка", contact: "", phone: "+7 900 000-00-00", shipping_point: "", terms: "ДОСТАВКА ТК", carrier: "СДЭК", upd_type: null } }] });
  show();
  await screen.findByLabelText("Организация");
  expect(screen.getByLabelText("Организация")).toHaveValue("ООО Ромашка");
  await pick();
  fireEvent.click(screen.getByRole("button", { name: "Нет данных: адрес доставки" }));
  fireEvent.click(screen.getByRole("button", { name: "Нет данных: тип УПД" }));
  expect(screen.getByLabelText("Адрес доставки")).toHaveValue("—");
  expect(within(screen.getByLabelText("Тип УПД")).getAllByRole("option").map((option) => option.textContent)).toEqual(["не выбран", "ЭДО", "Бумажный", "— нет УПД —"]);
  fireEvent.change(screen.getByLabelText("Габариты, место 1"), { target: { value: "40х30х20" } });
  fireEvent.click(screen.getByRole("button", { name: "Упаковать 5 шт · 1 место" }));
  await screen.findByText("Упаковано: П · PLП-1");
  const writes = calls.filter((call) => call.method !== "GET").map((call) => call.url.replace("/api/shipping", ""));
  expect(writes).toEqual(["/project-ship", "/shipments/s1/boxes", "/shipments/s1/head", "/shipments/s1/documents"]);
  expect(calls.find((call) => call.url.includes("project-ship"))!.body).toMatchObject({ project: "П", ship: false, lines: [{ good_id: "g1", version: 2, quantity: "5" }] });
  expect(calls.find((call) => call.url.includes("project-ship"))!.body.documents).toBeUndefined();
  expect(calls.find((call) => call.url.endsWith("/boxes"))!.body).toMatchObject({ version: 1, boxes: [{ kind: "Короб", dims: "40х30х20", items: [{ item_index: "КБ1", quantity: "5" }] }] });
  expect(calls.find((call) => call.url.endsWith("/head"))!.body).toMatchObject({ version: 2, shipping_point: "—" });
  expect(calls.find((call) => call.url.endsWith("/documents"))!.body).toMatchObject({ upd_type: "БЕЗ УПД" });
});

it("forms PL then DN itself when the boxes did not", async () => {
  stub({ packedBoxes: false });
  show();
  await pick();
  fireEvent.click(screen.getByRole("button", { name: "Упаковать 5 шт · 1 место" }));
  await screen.findByText(/^Упаковано: П/);
  const writes = calls.filter((call) => call.method !== "GET");
  expect(writes.map((call) => call.url.replace("/api/shipping", ""))).toEqual(["/project-ship", "/shipments/s1/boxes", "/shipments/s1/issue-document"]);
  expect(writes[2].body).toMatchObject({ document: "pl" });
});

it("names the failed step when something after the creation fails; the shipment is then in step 4", async () => {
  stub({ failAt: "/boxes" });
  const reload = vi.fn();
  render(<PackWindow project="П" rows={[row]} shipments={[]} rights={rights} reload={reload} close={vi.fn()} />);
  await pick();
  fireEvent.click(screen.getByRole("button", { name: "Упаковать 5 шт · 1 место" }));
  const alert = await screen.findByText(/Шаг «Короба» не выполнен/);
  expect(alert).toHaveTextContent("сервер отказал");
  expect(alert).toHaveTextContent("продолжите в блоке «Упаковано, ждёт отгрузки»");
  expect(reload).toHaveBeenCalled();
  expect(calls.some((call) => call.url.endsWith("/head"))).toBe(false);
});

it("refuses KBs with different delivery data in one shipment and keeps the typed quantities", async () => {
  stub({ items: ["КБ1", "КБ2"].map((item_index, index) => ({ item_index, effective: { receiver: "Получатель", shipping_point: index ? "Тула" : "Москва", contact: "", phone: "123", terms: "ДОСТАВКА ТК", carrier: "СДЭК", upd_type: "ЭДО" } })) });
  show([row, { ...row, item_index: "КБ2", good_id: "g2" }]);
  await screen.findByText("Доставка 2 · КБ2");
  fireEvent.change(screen.getByLabelText("Сколько упаковать КБ1"), { target: { value: "3" } });
  fireEvent.change(screen.getByLabelText("Сколько упаковать КБ2"), { target: { value: "2" } });
  await waitFor(() => expect(screen.getByRole("button", { name: /^Упаковать 5 шт/ })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: /^Упаковать 5 шт/ }));
  expect(screen.getByRole("alert")).toHaveTextContent("разные данные доставки");
  expect(screen.getByLabelText("Сколько упаковать КБ1")).toHaveValue("3");
  expect(calls.some((call) => call.url.includes("project-ship"))).toBe(false);
});

it("copies the boxes of the project's last shipment with «Как в прошлый раз»", async () => {
  stub();
  const last = { ...made, id: "old", status: "Отгружена", pl_number: "PLП-0", boxes: [
    { place: 1, kind: "Пакет", dims: "30х20х10", net: "3,1", gross: "3,3", seal: "", items: [{ item_index: "КБ1", quantity: "3" }] },
    { place: 2, kind: "Короб", dims: "40х30х20", net: "9,2", gross: "9,6", seal: "", items: [{ item_index: "КБ1", quantity: "3" }] }] } as unknown as DispatchShipment;
  show([row], [last]);
  await pick();
  fireEvent.click(screen.getByRole("button", { name: "Как в прошлый раз (PLП-0)" }));
  expect(screen.getByLabelText("Вид упаковки, место 1")).toHaveValue("Пакет");
  expect(screen.getByLabelText("Габариты, место 2")).toHaveValue("40х30х20");
  expect(screen.getByLabelText("Брутто, место 2")).toHaveValue("9,6");
  expect(screen.getByLabelText("КБ1 в месте 1")).toHaveValue("3");
  expect(screen.getByLabelText("КБ1 в месте 2")).toHaveValue("2");
});

it("step 4 lists the packed shipments with their gaps and prints; GRN is a print link when asked", async () => {
  stub();
  const print = vi.fn();
  const packed = { ...made, id: "p1", status: "Упакована", pl_number: "PLП-7", dn_number: "DNП-7", places: 2, terms: "ДОСТАВКА ТК", carrier: "СДЭК", track_number: "", missing_data: [], missing_ship: ["трек-номер"],
    missing_ship_codes: ["track_number"], ready_for_track: true, lines: [{ ...made.lines[0], picked: "40" }] } as unknown as DispatchShipment;
  const grnRow = { ...row, acts: [{ grn: "FRX.26.000014", quantity: "20", received_at: "", location: "" }] } as IntakeRow;
  show([grnRow], [packed], { onPrintLabel: print });
  fireEvent.click(screen.getByRole("button", { name: "FRX.26.000014" }));
  expect(print).toHaveBeenCalledWith("FRX.26.000014");
  expect(screen.getByRole("heading", { name: /Упаковано, ждёт отгрузки/ })).toBeInTheDocument();
  expect(screen.getByText("PLП-7")).toBeInTheDocument();
  expect(screen.getByText("40 шт")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /^вписать: Трек-номер/ }));
  fireEvent.click(screen.getByRole("button", { name: /Нет данных: Трек-номер/ }));
  await waitFor(() => expect(calls.some((call) => call.url.endsWith("/documents") && call.body.track_number === "—")).toBe(true));
});
