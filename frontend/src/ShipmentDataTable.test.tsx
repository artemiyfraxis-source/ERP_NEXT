import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { DispatchShipment } from "./productionIntakeApi";
import { ShipmentDataTable } from "./ShipmentDataTable";

const ship = (over: Partial<DispatchShipment> = {}) => ({
  id: "s1", number: "ОТГ-1", version: 3, created_at: "2026-11-20", status: "Упакована", customer: "Заказчик", receiver: "ООО Ромашка",
  shipping_point: "Москва", contact: "Иванов", phone: "+7 900 000-00-00", terms: "ДОСТАВКА ТК", carrier: "СДЭК", deadline: null,
  upd_type: "БУМАГА", upd_number: "", upd_date: null, upd_url: "", pl_number: "PL663К.1-5", dn_number: "DN663К.1-5", track_number: "",
  packed_at: "2026-11-20", shipped_at: null, manager: "", note: "", tk_note: "", places: 1, weight: "", boxes: [], inherited: [],
  lines: [{ id: "l1", project: "663К.1", item_index: "КБ1", picked: "5" }], missing_data: [], missing_ship: ["№ УПД", "файл УПД", "трек-номер"], ...over,
}) as unknown as DispatchShipment;

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
type Call = { url: string; method: string; body: Record<string, unknown> };
let calls: Call[] = [];
let scanOk = true;
beforeEach(() => {
  calls = []; scanOk = true;
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const body = typeof init?.body === "string" ? JSON.parse(init.body) : {};
    calls.push({ url, method: init?.method ?? "GET", body });
    if (url.endsWith("/upd-scan/file")) return scanOk ? json({ id: "j", status: "done", result: { scan_file: "f.pdf", recognised: { upd_number: "498", upd_date: "2026-11-28", invoice_number: "" } } }) : json({ detail: "не читается" }, 422);
    if (url.endsWith("/upd-scan/apply")) return json({ status: "applied", invoice: "", shipment: ship({ version: 4, upd_url: "/api/shipping/files/f1", upd_number: "498", upd_date: "2026-11-28", missing_ship: ["трек-номер"], missing_data: [] }) });
    if (url.endsWith("/upd-files")) return json({ shipment: ship({ version: 4, upd_url: "/api/shipping/files/f1" }) });
    if (url.endsWith("/head")) return json({ shipment: ship({ version: 4, ...body }) });
    return json({ shipment: ship({ version: Number(body.version) + 1, ...body }) });
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

const manager = { canManage: true, canWarehouse: false };
const chip = (name: string) => screen.getByRole("button", { name: new RegExp(`^${name} · \\d+$`) });
const cellOf = (name: string) => screen.getByRole("button", { name: new RegExp(`^${name}`) });

it("columns follow the mock, no «Срок»; empty required cells are «внести» / «загрузить»", () => {
  render(<ShipmentDataTable shipments={[ship()]} rights={manager} reload={vi.fn()} />);
  const heads = screen.getAllByRole("columnheader").map((head) => head.textContent);
  // Чего не хватает этому человеку — сразу после «Этапа»: «№ УПД» и «Файл» рядом.
  expect(heads).toEqual(["Проект", "PL", "Этап", "№ УПД", "Файл", "Организация", "Получатель", "Телефон", "Адрес", "Доставка", "ТК", "Тип УПД", "Дата УПД", "Трек"]);
  // Короткая шапка — полное имя поля в подсказке; «Проект» и «PL» закреплены слева при прокрутке вбок.
  expect(screen.getByRole("columnheader", { name: "Адрес" })).toHaveAttribute("title", "Адрес доставки");
  expect(screen.getByRole("columnheader", { name: "Проект" })).toHaveClass("sd-pin");
  expect(screen.getByRole("columnheader", { name: "PL" })).toHaveClass("sd-pin");
  expect(cellOf("загрузить: Файл УПД")).toHaveTextContent("загрузить");
  expect(cellOf("внести: № УПД")).toHaveTextContent("внести");
});

const heads = () => screen.getAllByRole("columnheader").map((head) => head.textContent);

/** УПД есть, не хватает только трека: ERP его примет — это работа склада. */
const onlyTrack = () => ship({ upd_number: "У-1", upd_url: "/f", missing_ship: ["трек-номер"], ready_for_track: true } as Partial<DispatchShipment>);
it("INT-13: until ERP takes the track it is nobody's gap: the storekeeper has nothing to fill, the manager has the УПД", () => {
  const view = render(<ShipmentDataTable shipments={[ship()]} rights={{ canManage: false, canWarehouse: true }} reload={vi.fn()} />);
  expect(chip("Открытые")).toHaveAttribute("aria-pressed", "true");
  expect(document.querySelector('td.gap-cell[data-key="track_number"]')).toBeNull();
  view.unmount();
  render(<ShipmentDataTable shipments={[ship()]} rights={manager} reload={vi.fn()} />);
  expect(heads().slice(3, 5)).toEqual(["№ УПД", "Файл"]);
});

it("INT-13: the empty track cell does not open while the track must wait and says why; it opens once ERP takes the track", () => {
  const early = (over: Partial<DispatchShipment>) => ship({ ready_for_track: false, ...over } as Partial<DispatchShipment>);
  const cell = () => document.querySelector<HTMLElement>('td[data-key="track_number"]')!;
  const both = { canManage: true, canWarehouse: true };
  for (const [shipment, why] of [[early({}), "после УПД"], [early({ upd_number: "У-1", upd_url: "/f", missing_ship: ["адрес доставки", "трек-номер"] }), "после данных отправки"],
    [early({ status: "Собрана" }), "после упаковки"]] as const) {
    const view = render(<ShipmentDataTable shipments={[shipment]} rights={both} reload={vi.fn()} />);
    expect(cell()).toHaveTextContent(new RegExp(`^${why}$`));
    fireEvent.click(cell());
    expect(cell().querySelector("button, input")).toBeNull();
    view.unmount();
  }
  const view = render(<ShipmentDataTable shipments={[onlyTrack()]} rights={both} reload={vi.fn()} />);
  expect(within(cell()).getByRole("button", { name: /^внести: Трек-номер/ })).toBeInTheDocument();
  view.unmount();
  // Записанный трек виден как есть, даже если остальное ещё не внесено.
  render(<ShipmentDataTable shipments={[early({ track_number: "1048237716" })]} rights={both} reload={vi.fn()} />);
  expect(cell()).toHaveTextContent("1048237716");
});

it("the columns a person has to fill come first: the storekeeper's «Трек», nothing moved for a viewer without rights", () => {
  render(<ShipmentDataTable shipments={[onlyTrack()]} rights={{ canManage: false, canWarehouse: true }} reload={vi.fn()} />);
  expect(heads().slice(0, 4)).toEqual(["Проект", "PL", "Этап", "Трек"]);
  cleanup();
  render(<ShipmentDataTable shipments={[ship()]} rights={{ canManage: false, canWarehouse: false }} reload={vi.fn()} />);
  expect(heads().slice(9, 14)).toEqual(["Тип УПД", "№ УПД", "Файл", "Дата УПД", "Трек"]);
});

it("a filled column does not jump away until the chips change", () => {
  const address = (missing: string[], version = 3) => ship({ version, missing_ship: missing, shipping_point: missing.length ? "" : "Москва" });
  const phone = ship({ id: "s2", phone: "", missing_ship: ["телефон получателя"], pl_number: "PL2-1" });
  const view = render(<ShipmentDataTable shipments={[address(["адрес доставки"]), phone]} rights={manager} reload={vi.fn()} />);
  expect(heads().slice(3, 5)).toEqual(["Телефон", "Адрес"]);
  view.rerender(<ShipmentDataTable shipments={[address([], 4), phone]} rights={manager} reload={vi.fn()} />);
  expect(heads().slice(3, 5)).toEqual(["Телефон", "Адрес"]);
  fireEvent.click(chip("Все"));
  expect(heads().slice(3, 5)).toEqual(["Телефон", "Организация"]);
});

it.each([["Отмена", "keep"], ["Заменить на «498»", "replace"]] as const)("a typed № that differs from the file asks in an ERP window: «%s» → %s", async (answer, number) => {
  const native = vi.spyOn(window, "confirm");
  render(<ShipmentDataTable shipments={[ship({ upd_number: "У-1", missing_ship: ["файл УПД"] })]} rights={manager} reload={vi.fn()} />);
  fireEvent.change(screen.getByLabelText(/^Файл: Файл УПД/), { target: { files: [new File(["x"], "upd.xml", { type: "text/xml" })] } });
  const question = await screen.findByRole("dialog", { name: "Заменить № УПД на «498»?" });
  expect(question).toHaveTextContent("В отправке записан «У-1»");
  expect(calls.some((call) => call.url.endsWith("/upd-scan/apply"))).toBe(false);
  fireEvent.click(within(question).getByRole("button", { name: answer }));
  await waitFor(() => expect(calls.find((call) => call.url.endsWith("/upd-scan/apply"))?.body).toMatchObject({ number }));
  expect(native).not.toHaveBeenCalled();
});

it("click opens the editor, Enter saves through the head with the version, Esc cancels", async () => {
  const reload = vi.fn();
  render(<ShipmentDataTable shipments={[ship({ shipping_point: "", missing_ship: ["адрес доставки"] })]} rights={manager} reload={reload} />);
  fireEvent.click(cellOf("внести: Адрес доставки"));
  const input = screen.getByRole("textbox", { name: /Адрес доставки/ });
  fireEvent.change(input, { target: { value: "Тула" } });
  fireEvent.keyDown(input, { key: "Escape" });
  expect(screen.queryByRole("textbox", { name: /Адрес доставки/ })).not.toBeInTheDocument();
  expect(calls).toHaveLength(0);
  fireEvent.click(cellOf("внести: Адрес доставки"));
  const again = screen.getByRole("textbox", { name: /Адрес доставки/ });
  fireEvent.change(again, { target: { value: "Тула, ул. Мира 1" } });
  fireEvent.keyDown(again, { key: "Enter" });
  await waitFor(() => expect(calls).toHaveLength(1));
  expect(calls[0]).toMatchObject({ url: "/api/shipping/shipments/s1/head", method: "PUT", body: { version: 3, shipping_point: "Тула, ул. Мира 1" } });
  await waitFor(() => expect(reload).toHaveBeenCalled());
});

it("«—» stores the dash; on the УПД type it sets «Без УПД»", async () => {
  render(<ShipmentDataTable shipments={[ship({ phone: "", upd_type: null, missing_ship: ["телефон получателя", "тип УПД"] })]} rights={manager} reload={vi.fn()} />);
  fireEvent.click(cellOf("внести: Телефон"));
  fireEvent.click(screen.getByRole("button", { name: /Нет данных: Телефон/ }));
  await waitFor(() => expect(calls[0]?.body).toMatchObject({ phone: "—" }));
  fireEvent.click(cellOf("внести: Тип УПД"));
  expect(within(screen.getByRole("combobox", { name: /Тип УПД/ })).getAllByRole("option").map((option) => option.textContent)).toEqual(["не выбран", "ЭДО", "Бумажный"]);
  fireEvent.click(screen.getByRole("button", { name: /Нет данных: Тип УПД/ }));
  await waitFor(() => expect(calls.some((call) => call.url.endsWith("/documents") && call.body.upd_type === "БЕЗ УПД")).toBe(true));
});

it("слова сервера о бумагах после правки ячейки видны, с номером отправки", async () => {
  const base = globalThis.fetch;
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const response = await base(input, init);
    return String(input).endsWith("/head") ? json({ ...await response.json(), warnings: ["Данные доставки изменены: перепечатайте PL1"] }) : response;
  }));
  render(<ShipmentDataTable shipments={[ship({ phone: "", missing_ship: ["телефон получателя"] })]} rights={manager} reload={vi.fn()} />);
  fireEvent.click(cellOf("внести: Телефон"));
  fireEvent.click(screen.getByRole("button", { name: /Нет данных: Телефон/ }));
  expect((await screen.findByText("Данные доставки изменены: перепечатайте PL1")).closest(".warning-inline")).toBeInTheDocument();
  expect(screen.getByText(/: сохранено$/)).toHaveClass("success-banner");
});

it("Tab saves the cell and opens the next empty one", async () => {
  render(<ShipmentDataTable shipments={[ship({ phone: "", shipping_point: "", missing_ship: ["телефон получателя", "адрес доставки"] })]} rights={manager} reload={vi.fn()} />);
  fireEvent.click(cellOf("внести: Телефон"));
  const input = screen.getByRole("textbox", { name: /Телефон/ });
  fireEvent.change(input, { target: { value: "+7 900 111-22-33" } });
  fireEvent.keyDown(input, { key: "Tab" });
  expect(await screen.findByRole("textbox", { name: /Адрес доставки/ })).toBeInTheDocument();
  expect(calls[0].body).toMatchObject({ phone: "+7 900 111-22-33" });
});

it("a УПД file is read: № and date appear with the grey «из файла»; a different typed № asks first", async () => {
  const native = vi.spyOn(window, "confirm");
  render(<ShipmentDataTable shipments={[ship()]} rights={manager} reload={vi.fn()} />);
  fireEvent.change(screen.getByLabelText(/^Файл: Файл УПД/), { target: { files: [new File(["x"], "upd.xml", { type: "text/xml" })] } });
  await screen.findAllByText("из файла");
  expect(screen.getByText("498")).toBeInTheDocument();
  expect(screen.getByText(/28\.11/)).toBeInTheDocument();
  expect(calls.map((call) => call.url)).toEqual(["/api/shipping/shipments/s1/upd-scan/file", "/api/shipping/shipments/s1/upd-scan/apply"]);
  expect(calls[1].body).toMatchObject({ version: 3, scan_file: "f.pdf", upd_number: "498", upd_date: "2026-11-28", number: "replace", edo: true });
  expect(screen.getByRole("link", { name: /Открыть файл УПД/ })).toHaveAttribute("href", "/api/shipping/files/f1");
});

it("слова прошлого сохранения не остаются над новым файлом: «файл — не УПД» было о другой отправке", async () => {
  const why = "Нельзя закрыть: приложенный файл — не УПД";
  const answer = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (input, init) => String(input).endsWith("/s9/documents")
    ? json({ shipment: { ...ship({ id: "s9", version: 4, status: "Отгружена", upd_number: "77", upd_url: "/f" }), not_closed_why: why } }) : answer(input, init));
  const left = ship({ id: "s9", pl_number: "PL9-1", upd_url: "/f", track_number: "T", missing_ship: ["№ УПД"] });
  render(<ShipmentDataTable shipments={[ship({ upd_number: "1" }), left]} rights={manager} reload={vi.fn()} />);
  fireEvent.click(cellOf("внести: № УПД"));
  const input = screen.getByRole("textbox", { name: /№ УПД/ });
  fireEvent.change(input, { target: { value: "77" } });
  fireEvent.keyDown(input, { key: "Enter" });
  expect((await screen.findByText(why)).closest(".warning-inline")).toBeInTheDocument();
  fireEvent.change(await screen.findByLabelText(/^Файл: Файл УПД/), { target: { files: [new File(["x"], "upd.pdf", { type: "application/pdf" })] } });
  await waitFor(() => expect(screen.queryByText(why)).toBeNull());
});

it("среди листов файла — не УПД: сказано, почему № не внесён, а не «распознать не удалось»", async () => {
  const remark = "Стр. 2 — не УПД: файл приложен целиком, № и дата из него не внесены";
  const answer = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (input, init) => {
    const url = String(input);
    if (url.endsWith("/upd-scan/file")) return json({ id: "j", status: "done", result: { scan_file: "f.pdf", recognised: { upd_number: "498", upd_date: "", invoice_number: "" }, foreign: { words: "Стр. 2 — не УПД" } } });
    if (url.endsWith("/upd-scan/apply")) return json({ status: "applied", invoice: "", remark, shipment: ship({ version: 4, upd_url: "/f" }) });
    return answer(input, init);
  });
  render(<ShipmentDataTable shipments={[ship()]} rights={manager} reload={vi.fn()} />);
  fireEvent.change(screen.getByLabelText(/^Файл: Файл УПД/), { target: { files: [new File(["x"], "upd.pdf", { type: "application/pdf" })] } });
  expect(await screen.findByText(new RegExp(remark))).toBeInTheDocument();
  expect(screen.queryByText(/распознать не удалось/)).toBeNull();
});

it("when the file cannot be read it is still attached and № / дата stay «внести»", async () => {
  scanOk = false;
  render(<ShipmentDataTable shipments={[ship()]} rights={manager} reload={vi.fn()} />);
  fireEvent.change(screen.getByLabelText(/^Файл: Файл УПД/), { target: { files: [new File(["x"], "upd.pdf", { type: "application/pdf" })] } });
  expect(await screen.findByRole("status")).toHaveTextContent("распознать не удалось");
  expect(calls.at(-1)?.url).toBe("/api/shipping/upd-files");
  expect(cellOf("внести: № УПД")).toBeInTheDocument();
});

it("«Мои действия» keeps rows with gaps of my role, «Открытые» adds the rest, «Все» adds closed ones; search finds by PL and project", () => {
  const clean = ship({ id: "s2", pl_number: "PL1-1", lines: [{ id: "l2", project: "111К.1", item_index: "КБ1", picked: "1" }] as never, missing_ship: [], upd_number: "5", upd_url: "/f", track_number: "T" });
  const closed = ship({ id: "s3", pl_number: "PL9-1", status: "Закрыта", lines: [{ id: "l3", project: "999К.1", item_index: "КБ1", picked: "1" }] as never });
  const warehouse = { canManage: false, canWarehouse: true };
  const view = render(<ShipmentDataTable shipments={[ship(), clean, closed]} rights={manager} reload={vi.fn()} />);
  expect(screen.getByText("PL663К.1-5")).toBeInTheDocument();
  expect(screen.queryByText("PL1-1")).not.toBeInTheDocument();
  fireEvent.click(chip("Открытые"));
  expect(screen.getByText("PL1-1")).toBeInTheDocument();
  expect(screen.queryByText("PL9-1")).not.toBeInTheDocument();
  fireEvent.click(chip("Все"));
  expect(screen.getByText("PL9-1")).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Поиск по данным отправок"), { target: { value: "111К" } });
  expect(screen.queryByText("PL9-1")).not.toBeInTheDocument();
  expect(screen.getByText("PL1-1")).toBeInTheDocument();
  view.rerender(<ShipmentDataTable shipments={[onlyTrack()]} rights={warehouse} reload={vi.fn()} />);
  fireEvent.change(screen.getByLabelText("Поиск по данным отправок"), { target: { value: "" } });
  expect(screen.getByText("PL663К.1-5")).toBeInTheDocument(); // у склада есть пустой трек
  expect(screen.getByRole("button", { name: /^внести: Трек-номер/ })).toBeInTheDocument();
});

it("shipped with only the УПД file missing: in «Мои действия», only the file cell is highlighted, no «не внесено»", () => {
  const shipped = ship({ status: "Отгружена", shipped_at: new Date().toISOString().slice(0, 10), upd_number: "498", track_number: "T1", receiver: "", phone: "", shipping_point: "", missing_data: [], missing_ship: [] });
  render(<ShipmentDataTable shipments={[shipped]} rights={manager} reload={vi.fn()} />);
  expect(screen.getByText("PL663К.1-5")).toBeInTheDocument();
  expect(cellOf("загрузить: Файл УПД")).toHaveTextContent("загрузить");
  expect(screen.queryByRole("button", { name: /^внести:/ })).not.toBeInTheDocument();
  expect(document.querySelectorAll("td.gap-cell")).toHaveLength(1);
  expect(screen.queryByText("не внесено")).not.toBeInTheDocument();
});

it("legacy «-» shows as a muted «—»; a non-gap empty cell is a plain «—»", () => {
  render(<ShipmentDataTable shipments={[ship({ contact: "-", missing_ship: ["№ УПД"] })]} rights={manager} reload={vi.fn()} />);
  expect(screen.queryByText("-")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^Внести: Получатель/ })).toHaveTextContent("—");
  expect(document.querySelectorAll("td.gap-cell")).toHaveLength(1);
});

it("самовывоз с пустой строкой или null в ТК и адресе не ломает вкладку: ТК и адрес — «—»", () => {
  for (const value of ["", null]) {
    const pickup = ship({ terms: "САМОВЫВОЗ", carrier: value, shipping_point: value, track_number: null, missing_ship: [] } as unknown as Partial<DispatchShipment>);
    render(<ShipmentDataTable shipments={[pickup]} rights={manager} reload={vi.fn()} />);
    fireEvent.click(chip("Открытые"));
    const row = screen.getAllByRole("row")[1];
    expect(within(row).getByText("Самовывоз")).toBeInTheDocument();
    for (const key of ["carrier", "shipping_point"]) expect(row.querySelector(`td[data-key="${key}"]`)).toHaveTextContent("—");
    expect(row.querySelector('td[data-key="track_number"]')).toHaveTextContent("не нужен");
    cleanup();
  }
});

it("прежний «Самовывоз» в ТК у отправки с условиями ДОСТАВКА ТК тоже показывается как «—»", () => {
  render(<ShipmentDataTable shipments={[ship({ carrier: "Самовывоз", terms: "ДОСТАВКА ТК" })]} rights={manager} reload={vi.fn()} />);
  fireEvent.click(chip("Открытые"));
  expect(screen.getAllByRole("row")[1].querySelector('td[data-key="carrier"]')).toHaveTextContent("—");
});

it("трек 0000 — предупреждение под полем при вводе и у внесённого значения; поле не длиннее 40 знаков", () => {
  const warehouseRights = { canManage: false, canWarehouse: true };
  render(<ShipmentDataTable shipments={[ship({ track_number: "", missing_ship: ["трек-номер"] })]} rights={warehouseRights} reload={vi.fn()} />);
  fireEvent.click(cellOf("внести: Трек-номер"));
  const input = screen.getByRole("textbox", { name: /^Трек-номер/ });
  expect(input).toHaveAttribute("maxlength", "40");
  fireEvent.change(input, { target: { value: "0000" } });
  expect(screen.getByRole("status")).toHaveTextContent("Короткий трек");
  cleanup();
  render(<ShipmentDataTable shipments={[ship({ track_number: "000000", missing_ship: [] })]} rights={manager} reload={vi.fn()} />);
  fireEvent.click(chip("Открытые"));
  expect(screen.getByText("проверьте трек")).toBeInTheDocument();
});

it("организация в ячейке — с сокращённой формой, в подсказке полностью", () => {
  render(<ShipmentDataTable shipments={[ship({ receiver: "Общество с ограниченной ответственностью «Радиоком»" })]} rights={manager} reload={vi.fn()} />);
  fireEvent.click(chip("Открытые"));
  const cell = screen.getAllByRole("row")[1].querySelector('td[data-key="receiver"] .sd-text')!;
  expect(cell).toHaveTextContent("ООО «Радиоком»");
  expect(cell).toHaveAttribute("title", "Общество с ограниченной ответственностью «Радиоком»");
});

const storekeeper = { canManage: false, canWarehouse: true };
const LONG_AGO = "2026-01-10";

it("INT-10: a storekeeper with nothing to enter sees the open shipments at once; each view says how many it holds and shows them", () => {
  const waitsManager = ship({ missing_ship: ["№ УПД"] });
  const closed = ship({ id: "s3", pl_number: "PL9-1", status: "Закрыта", shipped_at: LONG_AGO });
  const old = ship({ id: "s4", pl_number: "PL8-1", status: "Отгружена", shipped_at: LONG_AGO, upd_number: "1", track_number: "T" });
  const cancelled = ship({ id: "s5", pl_number: "PL7-1", status: "Отменена" });
  render(<ShipmentDataTable shipments={[waitsManager, closed, old, cancelled]} rights={storekeeper} reload={vi.fn()} />);
  expect(chip("Открытые")).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByText("PL663К.1-5")).toBeInTheDocument();
  for (const [name, count] of [["Мои действия", 0], ["Открытые", 2], ["Все", 3]] as const) {
    fireEvent.click(chip(name));
    expect(chip(name)).toHaveTextContent(`${name} · ${count}`);
    expect(screen.queryAllByRole("row").length).toBe(count ? count + 1 : 0);
  }
  expect(screen.queryByText("PL7-1")).toBeNull();
  fireEvent.click(chip("Мои действия"));
  fireEvent.click(screen.getByRole("button", { name: "Показать открытые" }));
  expect(screen.getByText("PL663К.1-5")).toBeInTheDocument();
});

it("INT-10: with own actions the table starts on them; a viewer has no «Мои действия»", () => {
  const view = render(<ShipmentDataTable shipments={[onlyTrack()]} rights={storekeeper} reload={vi.fn()} />);
  expect(chip("Мои действия")).toHaveAttribute("aria-pressed", "true");
  view.unmount();
  render(<ShipmentDataTable shipments={[ship()]} rights={{ canManage: false, canWarehouse: false }} reload={vi.fn()} />);
  expect(screen.queryByRole("button", { name: /^Мои действия/ })).toBeNull();
  expect(chip("Открытые")).toHaveAttribute("aria-pressed", "true");
});

it("INT-12: a shipment without a PL opens too, and «Новая» is among the open ones", () => {
  const onOpen = vi.fn();
  const fresh = ship({ status: "Новая", pl_number: "", dn_number: "", missing_ship: [] });
  render(<ShipmentDataTable shipments={[fresh]} rights={manager} reload={vi.fn()} onOpen={onOpen} />);
  expect(document.querySelector(".sd-grid .status-chip")).toHaveTextContent("Принято");  // 5 шт набрано
  const link = screen.getByRole("button", { name: /^Открыть 663К\.1/ });
  expect(link).toHaveTextContent("без PL");
  fireEvent.click(link);
  expect(onOpen).toHaveBeenCalledWith(fresh);
});

it("INT-16: finds what the board finds — КБ, ГРН, перевозчик, телефон, этап; nothing found is said so and can be reset", () => {
  const one = ship({ phone: "+7 900 555-01-14", lines: [{ id: "l1", project: "663К.1", item_index: "КБ2", name: "Жгут", picked: "5", grn: "FRX.26.000001" }] as never });
  render(<ShipmentDataTable shipments={[one, ship({ id: "s2", pl_number: "PL2-1", carrier: "ПЭК" })]} rights={manager} reload={vi.fn()} />);
  const search = screen.getByLabelText("Поиск по данным отправок");
  for (const [query, count] of [["КБ2", 1], ["сдэк", 1], ["555-01", 1], ["FRX.26", 1], ["упаковано", 2], ["663К.1 пэк", 1]] as const) {
    fireEvent.change(search, { target: { value: query } });
    expect([query, screen.queryAllByRole("row").length - 1]).toEqual([query, count]);
  }
  fireEvent.change(search, { target: { value: "zzz" } });
  expect(screen.getByText(/^Ничего не найдено/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Сбросить поиск" }));
  expect(screen.getAllByRole("row")).toHaveLength(3);
});

it("INT-17: «Этап» is the board's word as a chip, the record status — in its hint", () => {
  render(<ShipmentDataTable shipments={[ship(), ship({ id: "s2", pl_number: "PL2-1", ready_to_ship: true, missing_ship: [] })]} rights={manager} reload={vi.fn()} />);
  fireEvent.click(chip("Открытые"));
  expect([...document.querySelectorAll(".sd-grid .status-chip")].map((item) => item.textContent).sort()).toEqual(["На отгрузку", "Упаковано"]);
  expect(document.querySelector(".sd-grid .status-chip")).toHaveAttribute("title", expect.stringContaining("Статус «Упакована»"));
});

it("INT-09: a refused edit keeps the cursor in the field; Esc cancels the field only, and an answer in flight is not cancelled", async () => {
  const seen = vi.fn(), outside = (event: KeyboardEvent) => { if (event.key === "Escape") seen(); };
  document.addEventListener("keydown", outside);
  let refuse = () => undefined as void;
  vi.mocked(fetch).mockImplementation(() => new Promise((resolve) => { refuse = () => resolve(json({ detail: "Телефон не похож на номер" }, 422)); }));
  render(<ShipmentDataTable shipments={[ship({ phone: "", missing_ship: ["телефон получателя"] })]} rights={manager} reload={vi.fn()} />);
  fireEvent.click(cellOf("внести: Телефон"));
  const input = screen.getByRole("textbox", { name: /Телефон/ });
  fireEvent.change(input, { target: { value: "+7 900 111-22-33" } });
  fireEvent.keyDown(input, { key: "Enter" });
  await waitFor(() => expect(input).toHaveAttribute("readonly"));
  fireEvent.keyDown(input, { key: "Escape" });
  expect(input).toBeInTheDocument();
  refuse();
  expect(await screen.findByRole("alert")).toHaveTextContent("Телефон не похож на номер");
  expect(input).toHaveFocus();
  expect(input).not.toHaveAttribute("readonly");
  fireEvent.keyDown(input, { key: "Escape" });
  expect(screen.queryByRole("textbox", { name: /Телефон/ })).toBeNull();
  expect(seen).not.toHaveBeenCalled();
  document.removeEventListener("keydown", outside);
});

it("the УПД file link wears the app's style", () => {
  render(<ShipmentDataTable shipments={[ship({ upd_url: "/api/shipping/files/f1" })]} rights={manager} reload={vi.fn()} />);
  expect(screen.getByRole("link", { name: /Открыть файл УПД/ })).toHaveClass("link-button");
});

it("a shipment that left long ago and still has gaps stays in «Мои действия» of whoever fills them, and among the open ones", () => {
  const old = ship({ status: "Отгружена", shipped_at: LONG_AGO, upd_number: "1", track_number: "T" });
  render(<ShipmentDataTable shipments={[old, ship({ id: "s2", pl_number: "PL2-1", status: "Закрыта", shipped_at: LONG_AGO })]} rights={manager} reload={vi.fn()} />);
  expect(chip("Мои действия")).toHaveTextContent("Мои действия · 1");
  expect(cellOf("загрузить: Файл УПД")).toBeInTheDocument();
  expect(chip("Открытые")).toHaveTextContent("Открытые · 1");
});

it("an empty request is «Не набрано» here too, not a green «Принято»", () => {
  render(<ShipmentDataTable shipments={[ship({ status: "Новая", pl_number: "", missing_ship: [], lines: [{ id: "l1", project: "663К.1", item_index: "КБ1", picked: "0" }] as never })]} rights={manager} reload={vi.fn()} />);
  const word = document.querySelector(".sd-grid .status-chip")!;
  expect([word.textContent, word.getAttribute("data-tone")]).toEqual(["Не набрано", "neutral"]);
});
