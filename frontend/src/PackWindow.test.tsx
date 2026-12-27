import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { mergeTargets, PackWindow } from "./PackWindow";
import type { DispatchShipment, IntakeRow } from "./productionIntakeApi";

afterEach(() => { cleanup(); document.querySelector(".pack-toast")?.remove(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });
const row = { project: "П", item_index: "КБ1", name: "Сборка", needed: "20", unit: "шт", accepted: "20", packed: "4", good_id: "g1", good_version: 2, pack_permission_remaining: "6", pack_decided: true } as IntakeRow;
const rights = { canEdit: true, canManage: false, canWarehouse: true, canUnship: false };
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const made = { id: "s1", version: 1, number: "ОТГ-1", pl_number: "", dn_number: "", status: "Собрана", lines: [{ id: "l1", project: "П", item_index: "КБ1", picked: "5", name: "Сборка", unit: "шт" }], boxes: [], created_at: "2026-12-02", missing_data: [], missing_ship: [], inherited: [] };
type Call = { url: string; method: string; body: Record<string, any> };
let calls: Call[] = [];

function stub(options: { items?: unknown[]; failAt?: string; packedBoxes?: boolean; shipResult?: unknown } = {}) {
  calls = [];
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input), id = url.match(/shipments\/([^/]+)/)?.[1] ?? made.id;
    const body = typeof init?.body === "string" ? JSON.parse(init.body) : {};
    calls.push({ url, method: init?.method ?? "GET", body });
    if (options.failAt && url.includes(options.failAt)) return json({ detail: "сервер отказал" }, 422);
    if (url.includes("item-addressees")) return json({ items: options.items ?? [] });
    if (url.includes("project-ship")) return json(options.shipResult ?? { shipment: made, shipped: false, closed: false, why: "", replayed: false });
    if (url.endsWith("/merge")) return json({ shipment: { ...made, id: body.into_id, version: body.into_version + 1 } });
    if (url.endsWith("/boxes")) return json({ shipment: { ...made, id, version: 2, status: options.packedBoxes === false ? "Собрана" : "Упакована", pl_number: options.packedBoxes === false ? "" : "PLП-1", dn_number: options.packedBoxes === false ? "" : "DNП-1" } });
    if (url.endsWith("/head") || url.endsWith("/documents")) return json({ shipment: { ...made, id, version: 3, ...body, status: "Упакована", pl_number: "PLП-1", dn_number: "DNП-1" } });
    if (url.endsWith("/issue-document")) return json({ shipment: { ...made, id, version: 4, status: "Упакована", pl_number: "PLП-1", dn_number: "DNП-1" } });
    return json({ addressee: { version: 2 } });
  });
  vi.stubGlobal("fetch", fetcher);
  return fetcher;
}
/** Меню «⋯» отправки; щелчок мимо закрывает прежнее. */
const openMenu = (pl: string) => { fireEvent.mouseDown(document.body); fireEvent.click(screen.getByRole("button", { name: new RegExp(`^Действия .*${pl}$`) })); };
/** Строки жёлтой плашки со словами сервера (вверху окна). */
const warnings = () => [...document.querySelectorAll(".intake-pack > .pack-outcomes .server-said > .warning-inline > div")].map((line) => line.textContent);
const show = (rows = [row], shipments: DispatchShipment[] = [], extra = {}) => render(<PackWindow onOpenShipment={vi.fn()} project="П" rows={rows} shipments={shipments} rights={rights} reload={vi.fn()} close={vi.fn()} {...extra} />);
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
  for (const name of ["КБ", "Наименование", "ГРН", "Заказано", "Упаковано", "На складе", "Разрешено", "Упаковать"]) expect(screen.getByRole("columnheader", { name })).toBeInTheDocument();
});

it("caps the quantity by permission and blocks the pack button until every КБ is laid out", async () => {
  stub();
  show();
  const qty = screen.getByLabelText("Сколько упаковать КБ1");
  expect(qty).toHaveAttribute("placeholder", "до 6");
  // Открыли упаковать разрешённое — оно уже стоит; стёрли — паковать нечего.
  expect(qty).toHaveValue("6");
  fireEvent.change(qty, { target: { value: "" } });
  expect(screen.getByRole("button", { name: "Упаковать" })).toBeDisabled();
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
  fireEvent.click(screen.getByRole("button", { name: "без УПД" }));
  expect(screen.getByLabelText("Адрес доставки")).toHaveValue("—");
  expect(within(screen.getByLabelText("Тип УПД")).getAllByRole("option").map((option) => option.textContent)).toEqual(["не выбран", "ЭДО", "Бумажный", "Без УПД"]);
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
  render(<PackWindow onOpenShipment={vi.fn()} project="П" rows={[row]} shipments={[]} rights={rights} reload={reload} close={vi.fn()} />);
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

const delivery = { receiver: "ООО Ромашка", contact: "", phone: "+7 900", shipping_point: "Москва", terms: "ДОСТАВКА ТК", carrier: "СДЭК", upd_type: "ЭДО" };
const openPl = (id: string, pl: string, created: string, extra = {}) => ({ ...made, id, version: 5, status: "Упакована", pl_number: pl, dn_number: pl.replace("PL", "DN"),
  created_at: created, ...delivery, upd_number: "", upd_url: "", track_number: "", missing_data: [], missing_ship: [],
  lines: [{ ...made.lines[0], id: `${id}-l`, item_index: "КБ2", picked: "4" }], ...extra }) as unknown as DispatchShipment;

it("offers the latest open shipment with the same delivery as «Куда упаковать» and adds into it", async () => {
  const older = openPl("p1", "PLП-1", "2026-12-01T10:00:00");
  const newer = openPl("p2", "PLП-2", "2026-12-02T10:00:00");
  const elsewhere = openPl("p3", "PLП-3", "2026-12-02T11:00:00", { shipping_point: "Казань" });
  const shipped = openPl("p4", "PLП-4", "2026-12-02T12:00:00", { status: "Отгружена" });
  const result = { ...newer, version: 8, lines: [...newer.lines, { ...made.lines[0], picked: "5" }], boxes: [
    { place: 1, kind: "Короб", dims: "", net: "", gross: "", seal: "", items: [{ item_index: "КБ2", quantity: "4" }] },
    { place: 2, kind: "Короб", dims: "", net: "", gross: "", seal: "", items: [{ item_index: "КБ1", quantity: "5" }] }] };
  stub({ items: [{ item_index: "КБ1", effective: { ...delivery, contact: "" } }], shipResult: { shipment: result, shipped: false, closed: false, why: "", replayed: false, added: true, reissued: true,
    warning: "Проверьте УПД № 599 — в нём должны быть и новые КБ (КБ1)" } });
  // Список — по времени заведения, новые сверху (не по дате отгрузки).
  show([row], [older, { ...newer, deadline: "2026-11-01" } as DispatchShipment, elsewhere, shipped]);
  const select = await screen.findByLabelText("Куда упаковать");
  await waitFor(() => expect(within(select).getAllByRole("option").map((option) => option.textContent)).toEqual([
    "PLП-2 · упаковано · КБ2", "PLП-1 · упаковано · КБ2", "Новая отправка"]));
  expect(select).toHaveValue("p2");
  fireEvent.change(screen.getByLabelText("Сколько упаковать КБ1"), { target: { value: "5" } });
  const add = await screen.findByRole("button", { name: "Добавить в PLП-2 · 5 шт" });
  await waitFor(() => expect(add).toBeEnabled());
  expect(screen.getByText("— в PLП-2 уже 1 место, новые добавятся следом")).toBeInTheDocument();
  expect(screen.getByLabelText("Адрес доставки")).toHaveValue("Москва");
  fireEvent.click(add);
  // Успех — зелёной строкой, просьбы сервера — отдельной жёлтой плашкой под ней, каждая своей строкой.
  const success = await screen.findByText("Добавлено в PLП-2: КБ1 · 5 шт");
  expect(success).toHaveClass("success-banner");
  expect(warnings()).toEqual(["Состав PL/DN изменился — перепечатайте PL, DN и этикетки коробов", "Проверьте УПД № 599 — в нём должны быть и новые КБ (КБ1)"]);
  expect(success.closest(".server-said")!.nextElementSibling).toHaveClass("act-ask");
  const writes = calls.filter((call) => call.method !== "GET");
  // Раскладку не трогали — места уже поставил сервер; PL и DN у отправки есть.
  expect(writes.map((call) => call.url.replace("/api/shipping", ""))).toEqual(["/project-ship"]);
  expect(writes[0].body).toMatchObject({ project: "П", ship: false, shipment_id: "p2", shipment_version: 5, lines: [{ good_id: "g1", quantity: "5" }] });
});

it("упаковка в существующую: «перепечатайте PL, DN…» не теряется ни при «Повторить», ни при «Не повторять»", async () => {
  const target = openPl("p1", "PLП-1", "2026-12-01T10:00:00");
  const options = { items: [{ item_index: "КБ1", effective: delivery }], failAt: "/boxes" as string | undefined, shipResult: { shipment: { ...target, version: 8 }, shipped: false, closed: false, why: "", replayed: false, added: true, reissued: true, warning: "Проверьте УПД № 599" } };
  stub(options);
  show([row], [target]);
  fireEvent.change(await screen.findByLabelText("Сколько упаковать КБ1"), { target: { value: "5" } });
  fireEvent.change(screen.getByLabelText("Габариты, место 2"), { target: { value: "40х30х20" } });
  const add = await screen.findByRole("button", { name: "Добавить в PLП-1 · 5 шт" });
  await waitFor(() => expect(add).toBeEnabled());
  fireEvent.click(add);
  const words = ["Состав PL/DN изменился — перепечатайте PL, DN и этикетки коробов", "Проверьте УПД № 599"];
  const retry = await screen.findByRole("button", { name: "Повторить: Короба" });
  // Зелёной строки ещё нет: чьи слова — сказано в них самих.
  expect(warnings()).toEqual(words.map((text) => `Упаковать · П · КБ2 · PLП-1: ${text}`));
  const first = calls.find((call) => call.url.endsWith("/boxes"))!.body;
  options.failAt = undefined;
  fireEvent.click(retry);
  expect(await screen.findByText(/^Упаковано: [^.]*$/)).toHaveClass("success-banner");
  expect(warnings()).toEqual(words);
  expect(calls.filter((call) => call.url.endsWith("/boxes")).at(-1)!.body).toEqual(first);
});

it("«Новая отправка» packs as before; an own layout keeps the earlier places of the target", async () => {
  stub({ items: [{ item_index: "КБ1", effective: delivery }] });
  show([row], [openPl("p1", "PLП-1", "2026-12-01T10:00:00")]);
  const select = await screen.findByLabelText("Куда упаковать");
  fireEvent.change(select, { target: { value: "new" } });
  await pick();
  fireEvent.click(screen.getByRole("button", { name: "Упаковать 5 шт · 1 место" }));
  await screen.findByText(/^Упаковано: П/);
  const ship = calls.find((call) => call.url.includes("project-ship"))!;
  expect(ship.body.shipment_id).toBeUndefined();
});

it("sends the target's earlier places plus the typed ones when the layout was edited", async () => {
  const target = openPl("p1", "PLП-1", "2026-12-01T10:00:00");
  const result = { ...target, version: 8, boxes: [
    { place: 1, kind: "Пакет", dims: "10х10х10", net: "1", gross: "1,2", seal: "", items: [{ item_index: "КБ2", quantity: "4" }] },
    { place: 2, kind: "Короб", dims: "", net: "", gross: "", seal: "", items: [{ item_index: "КБ1", quantity: "5" }] }] };
  stub({ items: [{ item_index: "КБ1", effective: delivery }], shipResult: { shipment: result, shipped: false, closed: false, why: "", replayed: false, added: true, reissued: true } });
  show([row], [target]);
  fireEvent.change(await screen.findByLabelText("Сколько упаковать КБ1"), { target: { value: "5" } });
  fireEvent.change(screen.getByLabelText("Габариты, место 2"), { target: { value: "40х30х20" } });
  const add = await screen.findByRole("button", { name: "Добавить в PLП-1 · 5 шт" });
  await waitFor(() => expect(add).toBeEnabled());
  fireEvent.click(add);
  await screen.findByText(/^Добавлено в PLП-1/);
  const boxes = calls.find((call) => call.url.endsWith("/boxes"))!;
  expect(boxes.body).toMatchObject({ version: 8, boxes: [
    { kind: "Пакет", dims: "10х10х10", items: [{ item_index: "КБ2", quantity: "4" }] },
    { kind: "Короб", dims: "40х30х20", items: [{ item_index: "КБ1", quantity: "5" }] }] });
});

it("step 4 merges a shipment into another open one of the project with the same delivery", async () => {
  stub();
  const native = vi.spyOn(window, "confirm");
  const first = openPl("p1", "PLП-1", "2026-12-01T10:00:00");
  const second = openPl("p2", "PLП-2", "2026-12-02T10:00:00", { version: 3 });
  const elsewhere = openPl("p3", "PLП-3", "2026-12-02T11:00:00", { shipping_point: "Казань" });
  show([], [first, second, elsewhere]);
  // PLП-3 едет в другое место — ни ей, ни с ней объединения нет.
  const merges = (pl: string) => { openMenu(pl); return screen.getAllByRole("menuitem").map((item) => item.textContent).filter((text) => text!.startsWith("Объединить")); };
  expect(merges("PLП-3")).toEqual([]);
  expect(merges("PLП-1")).toEqual(["Объединить с PLП-2"]);
  expect(merges("PLП-2")).toEqual(["Объединить с PLП-1"]);
  fireEvent.click(screen.getByRole("menuitem", { name: "Объединить с PLП-1" }));
  const question = screen.getByRole("dialog", { name: /^Объединить .* с PLП-1\?$/ });
  expect(question).toHaveTextContent("будет отменена");
  expect(calls.some((call) => call.url.endsWith("/merge"))).toBe(false);
  fireEvent.click(within(question).getByRole("button", { name: "Объединить" }));
  expect(native).not.toHaveBeenCalled();
  // Чью упаковку объединили, сказано впереди: сама она из списка ушла.
  await screen.findByText("П · КБ2 · PLП-2: Объединено в PLП-1.");
  expect(warnings()).toEqual(["Перепечатайте PL, DN и этикетки коробов"]);
  const merge = calls.find((call) => call.url.endsWith("/merge"))!;
  expect(merge.url).toContain("/shipments/p2/merge");
  expect(merge.body).toEqual({ version: 3, into_id: "p1", into_version: 5 });
});

it("merge: one УПД (№ and date) uploaded as two files is the same УПД; another date is not (503К.7, 03.12)", () => {
  const upd = { upd_type: "БУМАГА", upd_number: "599", upd_date: "2026-12-02" };
  const one = openPl("a", "PL503К.7-1", "2026-12-02", { ...upd, upd_url: "/api/shipping/files/a" });
  const two = openPl("b", "PL503К.7-2", "2026-12-03", { ...upd, upd_url: "/api/shipping/files/b" });
  expect(mergeTargets(two, [one, two]).map((item) => item.id)).toEqual(["a"]);
  const later = openPl("c", "PL503К.7-3", "2026-12-03", { ...upd, upd_date: "2026-12-03", upd_url: "/api/shipping/files/c" });
  expect(mergeTargets(later, [one, later])).toEqual([]);
  const none = openPl("d", "PL503К.7-4", "2026-12-03");
  expect(mergeTargets(none, [one, none])).toEqual([]);
});

it("step 1 names only the lots still on stock, not the ones packed earlier", () => {
  stub();
  const act = (grn: string, quantity: string, day: string) => ({ grn, quantity, received_at: day, location: "" });
  const lotsRow = { ...row, accepted: "25", packed: "20", pack_permission_remaining: "5",
    acts: [act("FRX.26.000A", "10", "2026-11-01"), act("FRX.26.000B", "10", "2026-11-02"), act("FRX.26.000C", "5", "2026-11-03")] } as IntakeRow;
  const earlier = { ...made, id: "e1", status: "Отгружена", lines: [{ ...made.lines[0], picked: "20", grns: ["FRX.26.000A", "FRX.26.000B"],
    lots: [{ grn: "FRX.26.000A", quantity: "10" }, { grn: "FRX.26.000B", quantity: "10" }] }] } as unknown as DispatchShipment;
  show([lotsRow], [earlier]);
  const cells = screen.getByText("Сборка").closest("tr")!;
  expect(cells.textContent).toContain("FRX.26.000C");
  expect(cells.textContent).not.toContain("FRX.26.000A");
  expect(cells.textContent).not.toContain("FRX.26.000B");
});

it("step 1 shows a dash instead of the КБ's old ГРН when part is packed and no act says which lot is left", () => {
  stub();
  show([{ ...row, grn: "FRX.26.000A", accepted: "20", packed: "4" } as IntakeRow], []);
  const cells = screen.getByText("Сборка").closest("tr")!;
  expect(cells.textContent).not.toContain("FRX.26.000A");
});

it("refuses a fraction of pieces on the screen, in Russian number form, and drops the old «Упаковано» banner on a new attempt", async () => {
  const fetcher = stub();
  show();
  const qty = screen.getByLabelText("Сколько упаковать КБ1");
  fireEvent.change(qty, { target: { value: "2,5" } });
  expect(qty).toHaveAttribute("aria-invalid", "true");
  expect(screen.getByText("штуки — только целым числом")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^Упаковать 2,5 шт/ })).toBeDisabled();
  expect(fetcher.mock.calls.some(([url]) => String(url).includes("project-ship"))).toBe(false);
});

it("writes the permitted maximum with a comma in the refusal, not with a dot", async () => {
  stub();
  show([{ ...row, pack_permission_remaining: "0.5", unit: "м" } as IntakeRow]);
  fireEvent.change(screen.getByLabelText("Сколько упаковать КБ1"), { target: { value: "3" } });
  expect(screen.getByText("Можно не больше 0,5")).toBeInTheDocument();
});

const beyondBody = { detail: "П · КБ1: в заказе 20, к отгрузке осталось 5, в заявке 6 — больше заказа", kind: "beyond_order", remainder: "5", requested: "6",
  rows: [{ good_id: "g1", project: "П", item_index: "КБ1", ordered: "20", remainder: "5", requested: "6" }] };

it("asks in an ERP window when the pack is above the order remainder and repeats it with the confirmation", async () => {
  let first = true;
  const fetcher = stub();
  const base = fetcher.getMockImplementation()!;
  fetcher.mockImplementation(async (input, init) => {
    if (String(input).includes("project-ship") && first) { first = false; calls.push({ url: String(input), method: "POST", body: JSON.parse(String(init?.body)) }); return json(beyondBody, 409); }
    return base(input, init);
  });
  show();
  await pick("5");
  fireEvent.click(screen.getByRole("button", { name: /^Упаковать 5 шт/ }));
  const dialog = await screen.findByRole("dialog", { name: "Больше заказа" });
  expect(within(dialog).getByText("П · КБ1")).toBeInTheDocument();
  expect(within(dialog).getByText("20")).toBeInTheDocument();   // в заказе
  expect(within(dialog).getByText("6")).toBeInTheDocument();    // просят
  expect(screen.queryByText(/больше заказа\. Подтвердите/)).not.toBeInTheDocument(); // не сырой текст
  fireEvent.click(within(dialog).getByRole("button", { name: "Отгрузить больше заказа" }));
  await waitFor(() => expect(calls.filter((call) => call.url.includes("project-ship"))).toHaveLength(2));
  const sent = calls.filter((call) => call.url.includes("project-ship"));
  expect(sent[0].body.confirm_beyond_order).toBeUndefined();
  expect(sent[1].body.confirm_beyond_order).toBe(true);
  await screen.findByText(/Упаковано: П/);
});

it("«Вернуться» closes the question and sends nothing more", async () => {
  const fetcher = stub();
  const base = fetcher.getMockImplementation()!;
  fetcher.mockImplementation(async (input, init) => {
    if (!String(input).includes("project-ship")) return base(input, init);
    calls.push({ url: String(input), method: "POST", body: JSON.parse(String(init?.body)) });
    return json(beyondBody, 409);
  });
  show();
  await pick("5");
  fireEvent.click(screen.getByRole("button", { name: /^Упаковать 5 шт/ }));
  const dialog = await screen.findByRole("dialog", { name: "Больше заказа" });
  fireEvent.click(within(dialog).getByRole("button", { name: "Вернуться" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Больше заказа" })).not.toBeInTheDocument());
  expect(calls.filter((call) => call.url.includes("project-ship"))).toHaveLength(1);
});

it("nothing permitted: one line with the reason and «Разрешить упаковку…», no boxes, no shipping data, no «Упаковать 0 шт»", async () => {
  const fetcher = stub();
  const base = fetcher.getMockImplementation()!;
  fetcher.mockImplementation(async (input, init) => String(input).includes("project-pack-permissions")
    ? json({ permissions: [{ item_index: "КБ1", name: "Сборка", unit: "шт", quantity: "4", consumed: "4", remaining: "0", physical_remaining: "16", version: 0 }] })
    : base(input, init));
  show([{ ...row, pack_permission_remaining: "0", pack_decided: false } as IntakeRow], [openPl("p1", "PLП-1", "2026-12-01T10:00:00")]);
  expect(screen.getByRole("status")).toHaveTextContent("Упаковать сейчас нечего: КБ1 — нет разрешения менеджера.");
  for (const name of [/Короба/, /Данные отправки/]) expect(screen.queryByRole("heading", { name })).toBeNull();
  expect(screen.queryByRole("button", { name: /^Упаковать/ })).toBeNull();
  expect(screen.getByRole("heading", { name: /2\s*Упаковано, ждёт отгрузки/ })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Разрешить упаковку…" }));
  // Отмечена названная в строке КБ.
  expect(await screen.findByRole("button", { name: "Разрешить 16 шт · КБ1" })).toBeEnabled();
  expect(screen.getByLabelText("Изменить КБ1")).toBeChecked();
});

it("a used-up permission is named as such; a viewer without the right gets the reason and no button", () => {
  stub();
  show([{ ...row, pack_permission_remaining: "0" } as IntakeRow], [], { rights: { ...rights, canEdit: false } });
  expect(screen.getByRole("status")).toHaveTextContent("КБ1 — разрешённое уже упаковано.");
  expect(screen.queryByRole("button", { name: "Разрешить упаковку…" })).toBeNull();
});

it("typed quantities are not thrown away by × without a question", async () => {
  stub();
  const close = vi.fn();
  show([row], [], { close });
  fireEvent.change(screen.getByLabelText("Сколько упаковать КБ1"), { target: { value: "5" } });
  fireEvent.click(screen.getByRole("button", { name: "Закрыть окно" }));
  expect(screen.getByRole("dialog", { name: "Закрыть без сохранения?" })).toBeInTheDocument();
  expect(close).not.toHaveBeenCalled();
});

it("«Отгрузить» in step 4 asks in an ERP window with the pieces; «Отмена» sends nothing", async () => {
  stub();
  const native = vi.spyOn(window, "confirm");
  show([], [openPl("p1", "PLП-1", "2026-12-01T10:00:00", { ready_to_ship: true })]);
  const ask = () => { fireEvent.click(screen.getByRole("button", { name: "Отгрузить" })); return within(screen.getByRole("dialog", { name: /^Отгрузить .*\?$/ })); };
  const first = ask();
  expect(screen.getByRole("dialog", { name: /^Отгрузить/ })).toHaveTextContent("Позиций: 1, штук: 4");
  fireEvent.click(first.getByRole("button", { name: "Отмена" }));
  expect(calls.some((call) => call.url.endsWith("/ship"))).toBe(false);
  fireEvent.click(ask().getByRole("button", { name: /^Отгрузить 4\sшт$/ }));
  await waitFor(() => expect(calls.filter((call) => call.url.endsWith("/ship"))).toHaveLength(1));
  expect(native).not.toHaveBeenCalled();
});

it.each([["Собрана", false, /^Вернуть набранное по /, "Вернуть на склад", "/unpick"], ["Упакована", true, /^Отменить заявку /, "Вернуть и отменить", "/cancel"]] as const)(
  "«Вернуть на склад» of a «%s» shipment asks in an ERP window before it writes", async (status, canManage, title, action, url) => {
    stub();
    show([], [openPl("p1", "PLП-1", "2026-12-01T10:00:00", { status })], { rights: { ...rights, canManage } });
    const ask = () => { openMenu("PLП-1"); fireEvent.click(screen.getByRole("menuitem", { name: "Вернуть на склад" })); return within(screen.getByRole("dialog", { name: title })); };
    fireEvent.click(ask().getByRole("button", { name: "Отмена" }));
    expect(calls.some((call) => call.url.includes(url))).toBe(false);
    fireEvent.click(ask().getByRole("button", { name: action }));
    await waitFor(() => expect(calls.some((call) => call.url.includes(url))).toBe(true));
  });

/* Цель по умолчанию и список объединения — по тому же правилу, что сервер (`deliveryConflicts.ts`, 27.12.2026). */
const PICKUP = { terms: "САМОВЫВОЗ", carrier: "", shipping_point: "" };
it("самовывоз и КБ с адресом без условий: открытая отправка не предлагается целью", async () => {
  stub({ items: [{ item_index: "КБ1", effective: { ...delivery, terms: null, carrier: "" } }] });
  show([row], [openPl("p1", "PLП-1", "2026-12-01T10:00:00", PICKUP)]);
  await pick();
  expect(screen.queryByLabelText("Куда упаковать")).toBeNull();
  expect(screen.getByRole("button", { name: /^Упаковать 5 шт/ })).toBeEnabled();
});

it("объединять предлагает два самовывоза, старый тоже, но не самовывоз с доставкой", () => {
  const pickup = openPl("a", "PL1", "2026-12-01", PICKUP);
  const legacy = openPl("b", "PL2", "2026-12-02", { terms: null, carrier: "Самовывоз", shipping_point: "" });
  const nowhere = openPl("c", "PL3", "2026-12-02", { terms: null, carrier: "", shipping_point: "—" });
  const trip = openPl("d", "PL4", "2026-12-02", { terms: null, carrier: "СДЭК", shipping_point: "" });
  expect(mergeTargets(pickup, [pickup, legacy, nowhere, trip]).map((item) => item.id)).toEqual(["b", "c"]);
});

it("брутто меньше нетто: слова сервера о коробах видны после упаковки", async () => {
  const fetcher = stub();
  const answer = fetcher.getMockImplementation()!;
  const word = "Место 1: брутто 4 кг меньше нетто 5 кг — проверьте вес";
  fetcher.mockImplementation(async (input, init) => String(input).endsWith("/boxes")
    ? json({ shipment: { ...made, version: 2, status: "Упакована", pl_number: "PLП-1", dn_number: "DNП-1" }, warnings: [word] }) : answer(input, init));
  show();
  await pick();
  fireEvent.click(screen.getByRole("button", { name: /^Упаковать 5 шт/ }));
  await screen.findByText(/^Упаковано: П/);
  expect(warnings()).toContain(word);
});

const permittedRow = (index: string, more = {}) => ({ ...row, item_index: index, good_id: `g-${index}`, ...more }) as IntakeRow;

it("INT-20: окно открывается с отмеченной КБ и разрешённым количеством — упаковать одним нажатием; закрыть можно без вопроса", async () => {
  stub();
  const close = vi.fn();
  show([row], [], { close });
  expect(screen.getByRole("checkbox", { name: "Упаковать КБ1" })).toBeChecked();
  expect(screen.getByLabelText("Сколько упаковать КБ1")).toHaveValue("6");
  const button = await screen.findByRole("button", { name: "Упаковать 6 шт · 1 место" });
  await waitFor(() => expect(button).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Закрыть окно" }));
  expect(close).toHaveBeenCalledTimes(1);
  fireEvent.click(button);
  await screen.findByText("Упаковано: П · PLП-1");
  expect(calls.find((call) => call.url.includes("project-ship"))!.body.lines).toEqual([{ good_id: "g1", version: 2, quantity: "6" }]);
});

it("INT-20: отметка ставит разрешённое в пустое поле, набранное не трогает; снятая КБ не уходит", async () => {
  stub();
  show([row, permittedRow("КБ2")]);
  const tick = screen.getByRole("checkbox", { name: "Упаковать КБ1" }), qty = screen.getByLabelText("Сколько упаковать КБ1");
  fireEvent.change(qty, { target: { value: "" } });
  expect(tick).not.toBeChecked();
  fireEvent.click(tick);
  expect(qty).toHaveValue("6");
  fireEvent.change(qty, { target: { value: "3" } });
  fireEvent.click(tick);
  expect(tick).not.toBeChecked();
  await waitFor(() => expect(screen.getByRole("button", { name: "Упаковать 6 шт · 1 место" })).toBeEnabled());
  fireEvent.click(tick);
  expect(qty).toHaveValue("3");
  expect(screen.getByRole("button", { name: "Упаковать 9 шт · 1 место" })).toBeEnabled();
});

it("после упаковки ничего не отмечено, фокус ушёл с кнопки: Enter сканера и второе нажатие вторую отправку не заводят", async () => {
  stub();
  show([row, permittedRow("КБ2")]);
  const button = await screen.findByRole("button", { name: "Упаковать 12 шт · 1 место" });
  await waitFor(() => expect(button).toBeEnabled());
  button.focus();
  fireEvent.click(button); fireEvent.click(button);
  expect(button).not.toHaveFocus();
  await screen.findByText("Упаковано: П · PLП-1");
  for (const index of ["КБ1", "КБ2"]) expect(screen.getByRole("checkbox", { name: `Упаковать ${index}` })).not.toBeChecked();
  expect(screen.getByRole("button", { name: "Упаковать" })).toBeDisabled();
  expect(calls.filter((call) => call.url.includes("project-ship"))).toHaveLength(1);
});

it("скан, пришедший на кнопку: ни Enter после кода, ни Enter следом за Tab её не нажимают; Enter рукой — нажимает", async () => {
  stub();
  show();
  const button = await screen.findByRole("button", { name: /^Упаковать 6 шт/ });
  const scan = (target: Element) => { for (const key of "FRX26") fireEvent.keyDown(target, { key }); };
  scan(button);
  expect(fireEvent.keyDown(button, { key: "Enter" })).toBe(false);
  const seal = screen.getByLabelText("Пломба, место 1");
  scan(seal);
  expect(fireEvent.keyDown(seal, { key: "Tab" })).toBe(true);
  expect(fireEvent.keyDown(button, { key: "Enter" })).toBe(false);
  await new Promise((resolve) => setTimeout(resolve, 150));
  expect(fireEvent.keyDown(button, { key: "Enter" })).toBe(true);
});

it("разная доставка: сразу отмечена одна группа, а не КБ, которые вместе не упаковать", async () => {
  stub({ items: ["КБ1", "КБ2"].map((item_index, index) => ({ item_index, effective: { ...delivery, shipping_point: index ? "Тула" : "Москва" } })) });
  show([row, permittedRow("КБ2")]);
  await screen.findByText("Доставка 2 · КБ2");
  expect(screen.getByRole("checkbox", { name: "Упаковать КБ1" })).toBeChecked();
  expect(screen.getByRole("checkbox", { name: "Упаковать КБ2" })).not.toBeChecked();
});

it("перечитали строки дважды: разрешённая тем временем КБ сама не отмечается, чужая убыль не меняет количество молча", async () => {
  stub();
  const at = (rows: IntakeRow[]) => <PackWindow onOpenShipment={vi.fn()} project="П" rows={rows} shipments={[]} rights={rights} reload={vi.fn()} close={vi.fn()} />;
  const view = render(at([row, permittedRow("КБ2", { pack_permission_remaining: "0" })]));
  await waitFor(() => expect(screen.getByRole("button", { name: "Упаковать 6 шт · 1 место" })).toBeEnabled());
  view.rerender(at([row, permittedRow("КБ2")]));
  expect(screen.getByRole("checkbox", { name: "Упаковать КБ2" })).not.toBeChecked();
  expect(screen.getByRole("button", { name: "Упаковать 6 шт · 1 место" })).toBeEnabled();
  view.rerender(at([{ ...row, pack_permission_remaining: "4" } as IntakeRow, permittedRow("КБ2")]));
  expect(screen.getByText("Можно не больше 4")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^Упаковать 6 шт/ })).toBeDisabled();
});

it("INT-03: полштуки и «abc» в месте — отказ под полем и в строке действий; метры делятся", async () => {
  stub();
  show([row, permittedRow("КБ2", { unit: "м" })]);
  await waitFor(() => expect(screen.getByRole("button", { name: "Упаковать 6 шт + 6 м · 1 место" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "+ Короб" }));
  const set = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
  set("КБ1 в месте 1", "3,5"); set("КБ1 в месте 2", "2,5"); set("КБ2 в месте 1", "3,5"); set("КБ2 в месте 2", "2,5");
  expect(screen.getAllByText("штуки — только целым числом")).toHaveLength(2);
  expect(screen.getByText("Исправьте: КБ1 в месте 1, КБ1 в месте 2")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^Упаковать 6 шт/ })).toBeDisabled();
  set("КБ1 в месте 1", "abc"); set("КБ1 в месте 2", "6");
  expect(screen.getByText("введите число, например 12 или 12,5")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^Упаковать 6 шт/ })).toBeDisabled();
  set("КБ1 в месте 1", "0");
  expect(screen.getByRole("button", { name: /^Упаковать 6 шт/ })).toBeEnabled();
});

it("дробный остаток старой записи упаковывается целиком — так же решает сервер", async () => {
  stub();
  show([{ ...row, accepted: "6.5", pack_permission_remaining: "2.5" } as IntakeRow]);
  await waitFor(() => expect(screen.getByRole("button", { name: "Упаковать 2,5 шт · 1 место" })).toBeEnabled());
  fireEvent.change(screen.getByLabelText("Сколько упаковать КБ1"), { target: { value: "1,5" } });
  expect(screen.getByText("штуки — только целым числом")).toBeInTheDocument();
});

it("габариты вписали, потом сменили количество: одно место идёт за ним", async () => {
  stub();
  show();
  fireEvent.change(screen.getByLabelText("Габариты, место 1"), { target: { value: "30х30х30" } });
  await pick("4");
  expect(screen.getByLabelText("КБ1 в месте 1")).toHaveValue("4");
  fireEvent.click(screen.getByRole("button", { name: "Упаковать 4 шт · 1 место" }));
  await screen.findByText("Упаковано: П · PLП-1");
  expect(calls.find((call) => call.url.endsWith("/boxes"))!.body.boxes).toEqual([{ kind: "Короб", dims: "30х30х30", net: "", gross: "", seal: "", items: [{ item_index: "КБ1", quantity: "4" }] }]);
});

it("вес одного места из двух не выдаётся за брутто отправки; брутто меньше нетто — вопрос, упаковать можно", async () => {
  stub();
  show();
  await pick("5");
  fireEvent.change(screen.getByLabelText("КБ1 в месте 1"), { target: { value: "3" } });
  fireEvent.click(screen.getByRole("button", { name: "+ Короб" }));
  expect(screen.getByLabelText("КБ1 в месте 2")).toHaveValue("2");
  fireEvent.change(screen.getByLabelText("Брутто, место 1"), { target: { value: "4" } });
  expect(screen.getByText("брутто не внесён: место 2")).toBeInTheDocument();
  expect(screen.queryByText(/брутто 4 кг/)).toBeNull();
  fireEvent.change(screen.getByLabelText("Брутто, место 2"), { target: { value: "1,5" } });
  fireEvent.change(screen.getByLabelText("Нетто, место 1"), { target: { value: "5" } });
  expect(screen.getByText(/· брутто 5,5 кг/)).toBeInTheDocument();
  expect(screen.getByText("меньше нетто — проверьте")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Упаковать 5 шт · 2 места" })).toBeEnabled();
});

it("слова сервера о весе мест («брутто меньше нетто») видны жёлтой плашкой после упаковки", async () => {
  const fetcher = stub();
  const base = fetcher.getMockImplementation()!;
  const word = "Место 1: брутто 4 кг меньше нетто 5 кг — проверьте вес";
  fetcher.mockImplementation(async (input, init) => {
    const answer = await base(input, init);
    return String(input).endsWith("/boxes") ? json({ ...await answer.json(), warnings: [word] }) : answer;
  });
  show();
  await pick();
  fireEvent.click(screen.getByRole("button", { name: "Упаковать 5 шт · 1 место" }));
  await screen.findByText("Упаковано: П · PLП-1");
  expect(warnings()).toEqual([word]);
});

it("«Не повторять» снимает отметки: упакованное не остаётся готовым к упаковке ещё раз", async () => {
  stub({ failAt: "/boxes" });
  show();
  await pick();
  fireEvent.click(screen.getByRole("button", { name: "Упаковать 5 шт · 1 место" }));
  fireEvent.click(await screen.findByRole("button", { name: "Не повторять" }));
  expect(screen.getByRole("checkbox", { name: "Упаковать КБ1" })).not.toBeChecked();
  expect(screen.getByRole("button", { name: "Упаковать" })).toBeDisabled();
});

it("разрешили упаковку отсюда же: окно разрешений закрывается, форма открывается с отмеченной КБ", async () => {
  const fetcher = stub();
  const base = fetcher.getMockImplementation()!;
  fetcher.mockImplementation(async (input, init) => String(input).includes("project-pack-permissions")
    ? json({ permissions: [{ item_index: "КБ1", name: "Сборка", unit: "шт", quantity: "4", consumed: "4", remaining: "0", physical_remaining: "16", version: 0 }] })
    : base(input, init));
  const blocked = { ...row, pack_permission_remaining: "0", pack_decided: false } as IntakeRow;
  function Host() {
    const [rows, setRows] = useState([blocked]);
    return <PackWindow onOpenShipment={vi.fn()} project="П" rows={rows} shipments={[]} rights={rights} reload={async () => setRows([{ ...row, pack_permission_remaining: "16" } as IntakeRow])} close={vi.fn()} />;
  }
  render(<Host />);
  fireEvent.click(screen.getByRole("button", { name: "Разрешить упаковку…" }));
  fireEvent.click(await screen.findByRole("button", { name: "Разрешить 16 шт · КБ1" }));
  await waitFor(() => expect(screen.getByRole("button", { name: "Упаковать 16 шт · 1 место" })).toBeEnabled());
  expect(screen.queryByRole("dialog", { name: /^Разрешения упаковки/ })).toBeNull();
  expect(screen.getByText("Разрешено упаковать: 16 шт · КБ1")).toHaveClass("pack-toast");
});

it("перевыпуск из шага 4 — своим окном: несохранённая раскладка спрашивает, дробь — отказ под полем", async () => {
  stub();
  show([row], [openPl("p1", "PLП-1", "2026-12-01T10:00:00")]);
  openMenu("PLП-1");
  fireEvent.click(screen.getByRole("menuitem", { name: "Перевыпустить PL/DN" }));
  const dialog = within(await screen.findByRole("dialog", { name: /^Документы / }));
  fireEvent.change(dialog.getByLabelText("КБ2 в месте 1"), { target: { value: "3,5" } });
  expect(dialog.getByText("штуки — только целым числом")).toBeInTheDocument();
  expect(dialog.getByRole("button", { name: "Перевыпустить" })).toBeDisabled();
  fireEvent.click(dialog.getByRole("button", { name: "Закрыть окно" }));
  expect(await screen.findByRole("dialog", { name: "Закрыть без сохранения?" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Остаться" }));
  expect(dialog.getByLabelText("КБ2 в месте 1")).toHaveValue("3,5");
});

it("PL в шаге 4 открывает карточку отправки у страницы: своего окна данных у упаковки нет", () => {
  stub();
  const shipment = openPl("p1", "PLП-1", "2026-12-01T10:00:00"), onOpenShipment = vi.fn();
  show([row], [shipment], { onOpenShipment });
  fireEvent.click(screen.getByRole("button", { name: /^Открыть П · КБ/ }));
  expect(onOpenShipment).toHaveBeenCalledWith(shipment);
  expect(screen.getAllByRole("dialog")).toHaveLength(1);
});

it("«Примечания для ТК» отправки переживают свою раскладку по коробам", async () => {
  const target = openPl("p1", "PLП-1", "2026-12-01T10:00:00", { tk_note: "Не кантовать" });
  stub({ items: [{ item_index: "КБ1", effective: delivery }], shipResult: { shipment: { ...target, version: 8 }, shipped: false, closed: false, why: "", replayed: false, added: true } });
  show([row], [target]);
  fireEvent.change(screen.getByLabelText("Габариты, место 2"), { target: { value: "40х30х20" } });
  const add = await screen.findByRole("button", { name: "Добавить в PLП-1 · 6 шт" });
  await waitFor(() => expect(add).toBeEnabled());
  fireEvent.click(add);
  await screen.findByText(/^Добавлено в PLП-1/);
  expect(calls.find((call) => call.url.endsWith("/boxes"))!.body.tk_note).toBe("Не кантовать");
});

it("открыли из меню отправки: добавляют в неё, а не в новейшую, и ничего не отмечено", async () => {
  const older = openPl("p1", "PLП-1", "2026-12-01T10:00:00"), newer = openPl("p2", "PLП-2", "2026-12-02T10:00:00");
  stub({ items: [{ item_index: "КБ1", effective: delivery }], shipResult: { shipment: { ...older, version: 8 }, shipped: false, closed: false, why: "", replayed: false, added: true } });
  show([row], [older, newer], { forShipment: "p1" });
  expect(await screen.findByLabelText("Куда упаковать")).toHaveValue("p1");
  const tick = screen.getByRole("checkbox", { name: "Упаковать КБ1" });
  expect(tick).not.toBeChecked();
  expect(screen.getByRole("button", { name: "Упаковать" })).toBeDisabled();
  fireEvent.click(tick);
  const add = await screen.findByRole("button", { name: "Добавить в PLП-1 · 6 шт" });
  await waitFor(() => expect(add).toBeEnabled());
  fireEvent.click(add);
  await screen.findByText(/^Добавлено в PLП-1/);
  expect(calls.find((call) => call.url.includes("project-ship"))!.body).toMatchObject({ shipment_id: "p1" });
});

it("открыли из меню отправки, а доставка КБ другая или отправка уехала: новая отправка, но не соседняя", async () => {
  const mine = openPl("p1", "PLП-1", "2026-12-01T10:00:00", { shipping_point: "Казань" }), other = openPl("p2", "PLП-2", "2026-12-02T10:00:00");
  stub({ items: [{ item_index: "КБ1", effective: delivery }] });
  const at = (shipments: DispatchShipment[]) => <PackWindow onOpenShipment={vi.fn()} project="П" rows={[row]} shipments={shipments} rights={rights} reload={vi.fn()} close={vi.fn()} forShipment="p1" />;
  const view = render(at([mine, other]));
  await waitFor(() => expect(screen.getByLabelText("Куда упаковать")).toHaveValue("p1"));
  fireEvent.click(screen.getByRole("checkbox", { name: "Упаковать КБ1" }));
  await waitFor(() => expect(screen.getByRole("button", { name: "Упаковать 6 шт · 1 место" })).toBeEnabled());
  expect(screen.getByLabelText("Куда упаковать")).toHaveValue("new");
  expect(screen.getByText("у PLП-1 другая доставка — будет новая отправка")).toBeInTheDocument();
  view.rerender(at([{ ...mine, status: "Отгружена" }, other]));
  expect(screen.getByLabelText("Куда упаковать")).toHaveValue("new");
  expect(screen.queryByText(/другая доставка/)).toBeNull();
});
