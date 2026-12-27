import { shipmentTitle } from "./shipmentTitle";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { Shipment } from "./api";
import { forgetPersonalViews } from "./personalViews";
import { setRightsPrincipal } from "./rights";
import { JournalView, journalRows } from "./ShipmentJournal";

const shipment: Shipment = {
  id: "s1", number: "ОТГ-1", version: 1, created_at: "2026-11-01T12:00:00", shipped_at: "2026-11-10", deadline: "2026-11-08",
  status: "Отгружена", customer: "Заказчик", receiver: "Организация", shipping_point: "Тула", phone: "+7 123", contact: "Контакт",
  terms: "ДОСТАВКА ТК", carrier: "СДЭК", track_number: "12345", upd_type: "ЭДО", upd_number: "5", upd_date: "2026-11-01", upd_url: "/file",
  pl_number: "PL-1", dn_number: "DN-1", packed_at: "2026-11-01", manager: "Менеджер", note: "Примечание", tk_note: "Осторожно", places: 1, weight: "7.75",
  boxes: [{ place: 1, kind: "Короб", dims: "20×30×40", net: "2", gross: "3", seal: "Пломба-77", items: [{ item_index: "КБ1", quantity: "2" }] }],
  lines: [
    { id: "l1", good_id: "g1", project: "100К.1", item_index: "КБ1", article: "АРТ-1", name: "Жгут", requested: "4", picked: "2", shortage: "2", unit: "шт", grn: "ГП-1", grns: ["ГП-1", "ГП-2"] },
    { id: "l2", good_id: "g2", project: "100К.1", item_index: "КБ2", article: "АРТ-2", name: "Кабель", requested: "5", picked: "5", shortage: "0", unit: "м", grn: "ГП-3" },
  ], inherited: [], missing_data: [], missing_ship: [],
};

beforeEach(() => {
  localStorage.clear(); forgetPersonalViews(); setRightsPrincipal(null);
  vi.stubGlobal("fetch", vi.fn(async () => new Response("{}")));
});
afterEach(() => { cleanup(); setRightsPrincipal(null); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

const positions = () => screen.getAllByRole("row").filter((row) => !row.classList.contains("group-row") && row.querySelector('td[data-label="КБ"]'));
const shipmentRows = () => screen.getAllByRole("row").filter((row) => row.classList.contains("dt-group-cells"));
const cell = (row: HTMLElement, title: string) => row.querySelector(`td[data-label="${title}"]`)!;
let opened: ReturnType<typeof vi.fn<(shipment: Shipment) => void>>;
const show = (shipments = [shipment]) => { opened = vi.fn(); return render(<JournalView shipments={shipments} onOpen={opened} />); };
/** Включить колонки, скрытые по умолчанию («Колонки»). */
const reveal = (...titles: string[]) => {
  fireEvent.click(screen.getByRole("button", { name: "Колонки" }));
  for (const title of titles) fireEvent.click(screen.getByRole("checkbox", { name: title }));
};

it("shows one immediately visible row per position with separate shipping values and the normal Excel export", () => {
  show();
  reveal("Получатель", "Телефон", "Адрес", "ТК", "PL", "DN", "Отгружено", "Недогруз");
  const rows = positions();
  expect(rows).toHaveLength(2);
  expect(cell(rows[0], "КБ")).toHaveTextContent("КБ1");
  expect(cell(rows[1], "КБ")).toHaveTextContent("КБ2");
  for (const [label, text] of Object.entries({ Организация: "Организация", Получатель: "Контакт", Телефон: "+7 123", Адрес: "Тула", ТК: "СДЭК", Трек: "12345", "№ УПД": "5", PL: "PL-1", DN: "DN-1" })) {
    expect(cell(shipmentRows()[0], label).textContent).toBe(text);
    expect(cell(shipmentRows()[0], label).querySelector("small")).toBeNull();
    expect(cell(rows[0], label).textContent).toBe("");
    expect(cell(rows[1], label).textContent).toBe("");
  }
  expect(cell(rows[0], "Отгружено").textContent).toBe("2");
  expect(cell(rows[0], "Недогруз").textContent).toBe("2");
  expect(rows.every((row) => !row.hasAttribute("aria-expanded"))).toBe(true);
  expect(screen.queryByRole("button", { name: /раскрыть|Excel по позициям/i })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Excel" })).toBeInTheDocument();
  // Одна ссылка на карточку у отправки (её название в строке отправки), у позиций кнопок нет.
  expect(within(rows[0]).queryByRole("button")).toBeNull();
  expect(screen.queryByRole("button", { name: "Данные" })).not.toBeInTheDocument();
});

it("keeps the shipment breakdown per position: lots, places and seals in their own columns", () => {
  const lots = { ...shipment, lines: [{ ...shipment.lines[0], lots: [{ grn: "ГП-1", quantity: "1", act_id: null }, { grn: "ГП-2", quantity: "1", act_id: null }] }, shipment.lines[1]] };
  show([lots]);
  reveal("Партии, шт", "Места", "Пломбы");
  const [first, second] = positions();
  expect(cell(first, "Партии, шт").textContent).toBe("ГП-1: 1; ГП-2: 1");
  expect(cell(first, "Места").textContent).toBe("№1: 2");
  expect(cell(first, "Пломбы").textContent).toBe("Пломба-77");
  expect(cell(second, "Места").textContent).toBe("—");
});

it("filters partial shipments per position and keeps separate waiting and shipped presets", () => {
  const waiting = { ...shipment, id: "s2", number: "ОТГ-2", status: "Упакована", shipped_at: null,
    lines: [{ ...shipment.lines[0], id: "wait", item_index: "КБ3" }] };
  show([shipment, waiting]);
  reveal("Отгружено");
  fireEvent.click(screen.getByRole("button", { name: /Частичные/ }));
  expect(positions()).toHaveLength(1);
  expect(cell(positions()[0], "КБ")).toHaveTextContent("КБ1");
  fireEvent.click(screen.getByRole("button", { name: /Не уехали/ }));
  expect(positions()).toHaveLength(1);
  expect(cell(positions()[0], "КБ")).toHaveTextContent("КБ3");
  expect(cell(positions()[0], "Отгружено").textContent).toBe("—");
  fireEvent.click(screen.getByRole("button", { name: /Отгружены/ }));
  expect(positions()).toHaveLength(2);
});

it("keeps newest groups first and chronological sequence after search and preset filtering", () => {
  const latest = { ...shipment, id: "s2", number: "ОТГ-2", shipped_at: "2026-11-12", lines: [shipment.lines[1]], note: "Особая заметка" };
  show([shipment, latest]);
  expect(cell(shipmentRows()[0], "Наименование")).toHaveTextContent("100К.1 · КБ2 · PL-1");
  expect(cell(shipmentRows()[0], "КБ")).toHaveTextContent("Отгрузка 2 из 2");
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "Особая заметка" } });
  expect(positions()).toHaveLength(1);
  expect(cell(shipmentRows()[0], "КБ")).toHaveTextContent("Отгрузка 2 из 2");
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "Пломба-77" } });
  expect(positions()).toHaveLength(3);
  fireEvent.click(screen.getByRole("button", { name: /Частичные/ }));
  expect(positions()).toHaveLength(1);
  expect(cell(shipmentRows()[0], "КБ")).toHaveTextContent("Отгрузка 1 из 2");
});

it("searches a position article without retaining its sibling position", () => {
  show();
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "АРТ-1" } });
  expect(positions()).toHaveLength(1);
  expect(cell(positions()[0], "КБ")).toHaveTextContent("КБ1");
});

it("shows missing required tracking in its shipment cell and opens with the key register columns only", () => {
  show([{ ...shipment, track_number: "" }]);
  expect(cell(shipmentRows()[0], "Трек")).toHaveTextContent("не заполнено");
  expect(cell(shipmentRows()[0], "Трек").querySelector(".tone-warn")).not.toBeNull();
  expect(cell(positions()[0], "Трек")).toBeEmptyDOMElement();
  // Статус, дата, № УПД и трек — сразу на виду, без прокрутки вбок (владелец, обход 08.12).
  const headers = screen.getAllByRole("columnheader").map((header) => header.textContent ?? "").filter(Boolean);
  expect(headers).toEqual(["КБ", "Наименование", "Этап", "Отгружена", "Кол-во", "ГРН", "№ УПД", "Трек", "Организация"]);
  // Редкие и повторяющиеся колонки — в «Колонках».
  fireEvent.click(screen.getByRole("button", { name: "Колонки" }));
  for (const title of ["В заказе", "Отгружено", "Недогруз", "Места", "Пломбы", "Получатель", "Телефон", "Адрес", "УПД", "Дата УПД", "Файл УПД", "PL", "DN", "Создана", "Срок"]) {
    expect(screen.getByRole("checkbox", { name: title })).not.toBeChecked();
  }
  expect(screen.queryByRole("checkbox", { name: "Действие" })).not.toBeInTheDocument();
});

it("shows the position quantity with its unit and marks a short shipment", () => {
  show();
  const [short, full] = positions();
  expect(cell(short, "Кол-во").textContent).toBe("2\u00a0шт");
  expect(cell(short, "Кол-во").querySelector(".tone-warn")).toHaveAttribute("title", "В заказе 4\u00a0шт");
  expect(cell(full, "Кол-во").querySelector(".tone-warn")).toBeNull();
});

it("the shipment's name opens its card on the page: the journal has no window of its own", () => {
  show();
  fireEvent.click(within(shipmentRows()[0]).getByRole("button", { name: "Открыть 100К.1 · КБ1, КБ2 · PL-1" }));
  expect(opened).toHaveBeenCalledWith(shipment);
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("«Этап» — the word and the colour of the board; the record status stays in its own hidden column and in Excel", () => {
  const packed = { ...shipment, id: "s2", pl_number: "PL-2", shipped_at: null, status: "Упакована" };
  show([packed, { ...packed, id: "s3", pl_number: "PL-3", ready_to_ship: true }, { ...shipment, id: "s4", pl_number: "PL-4", status: "Закрыта" }]);
  const stage = Object.fromEntries(shipmentRows().map((row) => [cell(row, "Наименование").textContent!.split(" · ").at(-1), cell(row, "Этап").textContent]));
  expect(stage).toEqual({ "PL-2": "Упаковано", "PL-3": "На отгрузку", "PL-4": "Отгружено" });
  expect(screen.getByRole("table").textContent).not.toMatch(/Упакована|Закрыта/);
  reveal("Статус отправки");
  expect(shipmentRows().map((row) => cell(row, "Статус отправки").textContent).sort()).toEqual(["Закрыта", "Упакована", "Упакована"]);
});

it("the chips count shipments, not their positions", () => {
  show([shipment, { ...shipment, id: "s2", status: "Упакована", shipped_at: null }]);
  for (const name of ["Все · 2", "Не уехали · 1", "Отгружены · 1", "Частичные · 1"]) expect(screen.getByRole("button", { name })).toBeInTheDocument();
});

it("a linked shipment is shown alone with its status, no invented position, and a way back to the whole journal", () => {
  const showAll = vi.fn();
  const empty = { ...shipment, status: "Отменена", lines: [] };
  render(<JournalView shipments={[empty]} selectedShipment={empty} onShowAll={showAll} onOpen={vi.fn()} />);
  expect(screen.getByText("PL-1")).toBeInTheDocument();
  expect(screen.getByText("Отменена", { selector: ".status-chip" })).toBeInTheDocument();
  expect(screen.getByText(/В отгрузке нет позиций/)).toBeInTheDocument();
  expect(screen.queryByText("КБ1")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Показать все отправки" }));
  expect(showAll).toHaveBeenCalled();
});

it("disables incomplete active DN and respects print permissions", () => {
  const active = { ...shipment, status: "Упакована", shipped_at: null, missing_data: ["файл УПД"] };
  const rendered = show([active]);
  reveal("PL", "DN");
  expect(within(shipmentRows()[0]).getByRole("button", { name: "Печать DN DN-1" })).toBeDisabled();
  expect(within(shipmentRows()[0]).getByRole("button", { name: "Печать PL PL-1" })).toBeEnabled();
  rendered.unmount();
  setRightsPrincipal({ user: { id: "u", name: "Склад", email: "u@test", department: "Склад" }, roles: [], permissions: { shipping_goods: "view" } });
  show(); // колонки PL и DN уже включены выше — выбор колонок запоминается
  expect(screen.queryByRole("button", { name: /Печать/ })).not.toBeInTheDocument();
  expect(cell(shipmentRows()[0], "PL")).toHaveTextContent("PL-1");
});

it("keeps journal row quantities and box totals without counting unshipped goods as shipped", () => {
  const [partial, complete] = journalRows([shipment]);
  expect(partial).toMatchObject({ project: "100К.1", ordered: 4, shipped: 2, partial: true, weight: "3", dims: "20×30×40" });
  expect(complete).toMatchObject({ ordered: 5, shipped: 5, partial: false });
  expect(journalRows([{ ...shipment, status: "Упакована", shipped_at: null }])[0]).toMatchObject({ shipped: "", partial: false });
});

it("groups two shipments once under their project and keeps full totals when a single KB is found", () => {
  const newer = { ...shipment, id: "s2", number: "ОТГ-2", shipped_at: "2026-11-12", carrier: "ПЭК", lines: [...shipment.lines].reverse() };
  show([shipment, newer]);
  reveal("ТК");
  expect(document.querySelectorAll(".dt-parent-row")).toHaveLength(1);
  expect(document.querySelector(".dt-parent-row")).toHaveTextContent("100К.1");
  expect(document.querySelector(".dt-parent-row")).toHaveTextContent("Заказчик");
  expect(shipmentRows()).toHaveLength(2);
  expect(cell(shipmentRows()[0], "Наименование")).toHaveTextContent("100К.1 · КБ2, КБ1 · PL-1");
  expect(cell(shipmentRows()[0], "Кол-во")).toHaveTextContent("5 м, 2 шт");
  expect(positions().map((row) => cell(row, "КБ").textContent)).toEqual(["КБ1", "КБ2", "КБ1", "КБ2"]);
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "АРТ-1" } });
  expect(positions()).toHaveLength(2);
  expect(shipmentRows()).toHaveLength(2);
  expect(cell(shipmentRows()[0], "Кол-во")).toHaveTextContent("5 м, 2 шт");
  expect(positions().every((row) => cell(row, "ТК").textContent === "")).toBe(true);
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "ПЭК" } });
  expect(positions()).toHaveLength(2);
  expect(shipmentRows()).toHaveLength(1);
});

it("preserves non-field authorization blockers without repeating missing field names", () => {
  show([{ ...shipment, status: "Упакована", upd_type: "БЕЗ УПД", receiver: "", missing_data: ["организация", "разрешение на отгрузку без УПД"], missing_ship: ["организация", "разрешение на отгрузку без УПД", "трек-номер"] }]);
  reveal("Ждём для трека");
  expect(cell(shipmentRows()[0], "Ждём для трека").textContent).toBe("разрешение на отгрузку без УПД");
  expect(cell(shipmentRows()[0], "Организация")).toHaveTextContent("не заполнено");
  expect(cell(positions()[0], "Ждём для трека").textContent).toBe("");
});

it("requires an attachment for paper UPD and permits EDO without a file", () => {
  const paper: Shipment = { ...shipment, id: "paper", pl_number: "PL-2", upd_type: "БУМАГА", upd_url: "", missing_data: ["файл УПД"] };
  const rendered = show([{ ...shipment, upd_url: "" }, paper]);
  reveal("Файл УПД");
  const edoRow = shipmentRows().find((row) => cell(row, "Наименование").textContent === shipmentTitle(shipment))!;
  const paperRow = shipmentRows().find((row) => cell(row, "Наименование").textContent === shipmentTitle(paper))!;
  expect(cell(edoRow, "Файл УПД").querySelector(".tone-warn")).toBeNull();
  expect(cell(paperRow, "Файл УПД").querySelector(".tone-warn")).toHaveTextContent("не заполнено");
  rendered.unmount();
});

it("keeps optional metadata available and moves number and ordinal into their columns without duplicates", () => {
  show();
  fireEvent.click(screen.getByRole("button", { name: "Колонки" }));
  for (const title of ["Отправка", "Отгрузка", "Создана", "Срок"]) fireEvent.click(screen.getByRole("checkbox", { name: title }));
  expect(cell(shipmentRows()[0], "Отправка")).toHaveTextContent("100К.1 · КБ1, КБ2 · PL-1");
  expect(cell(shipmentRows()[0], "Отгрузка")).toHaveTextContent("Отгрузка 1 из 1");
  expect(cell(shipmentRows()[0], "Наименование")).toBeEmptyDOMElement();
  expect(cell(shipmentRows()[0], "КБ")).toBeEmptyDOMElement();
  expect(cell(positions()[0], "Отправка")).toBeEmptyDOMElement();
});

it("exports one populated record per KB including hidden project and shipment fields, with Russian dates and a full file link", async () => {
  let blob: Blob | undefined;
  vi.spyOn(URL, "createObjectURL").mockImplementation((value) => { blob = value as Blob; return "blob:journal"; });
  vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
  show();
  fireEvent.click(screen.getByRole("button", { name: "Excel" }));
  const text = new TextDecoder("utf-16le").decode(await blob!.arrayBuffer());
  const [header, ...records] = text.trim().split("\r\n").map((line) => line.split("\t"));
  expect(records).toHaveLength(2);
  // Кнопки — не данные: «Действие» / «Данные отправки» в файл не попадают.
  expect(header).not.toContain("Действие");
  expect(text).not.toContain("Данные отправки");
  expect(records.map((record) => [record[header.indexOf("Этап")], record[header.indexOf("Статус отправки")]])).toEqual([["Отгружено", "Отгружена"], ["Отгружено", "Отгружена"]]);
  for (const record of records) {
    for (const [title, value] of Object.entries({ Проект: "100К.1", Заказчик: "Заказчик", Отправка: "100К.1 · КБ1, КБ2 · PL-1", Организация: "Организация", ТК: "СДЭК", Телефон: " +7 123", Адрес: "Тула",
      Создана: "01.11.2026", Срок: "08.11.2026", Отгружена: "10.11.2026", "Дата УПД": "01.11.2026", "Дата упаковки": "01.11.2026", "Файл УПД": new URL("/file", window.location.origin).href })) {
      expect(record[header.indexOf(title)], title).toBe(value);
    }
  }
});

it("never shows the internal ОТГ number in the journal", () => {
  show();
  expect(document.body.textContent).not.toContain("ОТГ-");
});

it("keeps the way into the shipment card when both «Наименование» and «Отправка» are hidden", () => {
  show();
  reveal("Наименование");
  expect(cell(shipmentRows()[0], "Наименование")).toBeNull();
  fireEvent.click(within(shipmentRows()[0]).getByRole("button", { name: "Открыть 100К.1 · КБ1, КБ2 · PL-1" }));
  expect(opened).toHaveBeenCalledOnce();
});

it("is a view of the page, not a window: a region with its table, no «×»", () => {
  show();
  expect(screen.getByRole("region", { name: "Журнал отгрузок" })).toBeInTheDocument();
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Закрыть/ })).not.toBeInTheDocument();
});
