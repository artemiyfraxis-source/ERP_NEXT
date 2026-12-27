import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ProjectAddressee, Shipment } from "./api";
import { shipmentStageLabel } from "./dispatchStage";
import { dataGaps, grnText, IntakePositions, roomLayout, stageGaps } from "./IntakePositionsWindow";
import { forgetPersonalViews } from "./personalViews";
import type { IntakeRow } from "./productionIntakeApi";
import { setRightsPrincipal } from "./rights";

const take = (project: string, over: Partial<IntakeRow> = {}) => ({
  project, customer: `Заказчик ${project}`, deadline: "2026-12-02", item_index: "КБ1", name: "Жгут", unit: "шт", stage: "В работе", project_stage: "В работе",
  needed: "10", launched: "10", delivered: "0", accepted: "0", packed: "0", sent: "0", remaining: "10", good_id: null, good_version: null, grn: null, location: "", tasks: [], ...over,
}) as unknown as IntakeRow;
const shipment = (over: Record<string, unknown> = {}) => ({
  id: "s1", number: "ОТГ-20261124-01", version: 3, created_at: "2026-11-05T09:00:00", status: "Упакована", customer: "ООО «НТЦ Альбатрос»", receiver: "", shipping_point: "",
  contact: "", phone: "", terms: null, carrier: "", deadline: "2026-12-02", upd_type: null, upd_number: "", upd_date: null, upd_url: "", pl_number: "PL828К.-1", dn_number: "DN828К.-1",
  track_number: "", packed_at: "2026-11-05", shipped_at: null, manager: "", note: "", tk_note: "", places: 1, weight: "", boxes: [], inherited: [],
  missing_data: ["способ доставки", "адрес"], missing_ship: ["способ доставки", "адрес", "тип УПД"],
  lines: [{ id: "l1", good_id: "g1", project: "828К.", item_index: "КБ3", article: "", name: "Жгут для ТМЛР", requested: "45", picked: "45", shortage: "0", unit: "шт", grn: "ГП.26.0000126" }], ...over,
}) as unknown as Shipment;
const complete = shipment({ id: "s2", pl_number: "PL711К.3-1", dn_number: "DN711К.3-1", terms: "САМОВЫВОЗ", carrier: "Самовывоз", phone: "+7 900", receiver: "АО «Радиоком»", upd_type: "ЭДО", upd_number: "5",
  missing_data: [], missing_ship: [], lines: [{ id: "l2", good_id: "g2", project: "711К.3", item_index: "КБ1", article: "", name: "Кабель", requested: "5", picked: "5", shortage: "0", unit: "шт", grn: "" }] });
const cancelled = shipment({ id: "s3", status: "Отменена", pl_number: "PL999К.-1", lines: [{ id: "l3", good_id: "g3", project: "999К.", item_index: "КБ9", article: "", name: "Отменённая", requested: "1", picked: "0", shortage: "1", unit: "шт", grn: "" }] });

const props = (over: Record<string, unknown> = {}) => ({
  shipments: [shipment(), complete, cancelled], intake: [take("600К.1")],
  addressees: [{ project: "600К.1", terms: null, carrier: "", dispatch_gaps: ["условия доставки", "телефон получателя"] }] as unknown as ProjectAddressee[],
  itemAddressees: {}, forecasts: { "600К.1": { ready: "2026-12-30", status: "не успевает", slack_days: -3 } },
  canEdit: true, onOpen: vi.fn(), onEditDelivery: vi.fn(), ...over,
});

/** Строка КБ проекта: открывается щелчком вся, своей кнопки у неё нет. */
const rowOf = (project: string, kb: string) => (screen.getAllByRole("row") as HTMLElement[]).find((row) => [project, kb].every((text) => [...row.querySelectorAll("td")].some((cell) => cell.textContent === text))) ?? null;

beforeEach(() => { window.localStorage.clear(); forgetPersonalViews(); setRightsPrincipal(null); });
afterEach(() => { cleanup(); setRightsPrincipal(null); vi.restoreAllMocks(); });

describe("«Все позиции»", () => {
  it("одна таблица со строками КБ проектов и отправок, без «ОТГ» и без отменённых", () => {
    render(<IntakePositions {...props()} />);
    const dialog = within(screen.getByRole("region", { name: "Все позиции" }));
    expect(dialog.getAllByRole("table")).toHaveLength(1);
    expect(rowOf("600К.1", "КБ1")).not.toBeNull();
    expect(rowOf("828К.", "КБ3")).not.toBeNull();
    expect(rowOf("711К.3", "КБ1")).not.toBeNull();
    expect(rowOf("999К.", "КБ9")).toBeNull();
    expect(dialog.getByText("PL711К.3-1")).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/ОТГ-\d/);
    // Колонки бывших двух экранов: этап, срок, прогноз, доставка, УПД, документы; «Excel» есть.
    for (const title of ["Этап", "Срок", "Прогноз готовности", "Доставка", "№ УПД", "PL"]) {
      expect(dialog.getAllByText(title).length).toBeGreaterThan(0);
    }
    expect(dialog.getByRole("button", { name: /Excel/ })).toBeInTheDocument();
  });

  it("прогноз готовности — красным, если цех не успевает", () => {
    render(<IntakePositions {...props()} />);
    expect(screen.getByText("30.12.2026")).toHaveClass("tone-danger");
  });

  it("«Только с пробелами» оставляет строки, которым чего-то не хватает", () => {
    render(<IntakePositions {...props()} />);
    fireEvent.click(screen.getByRole("button", { name: "Только с пробелами" }));
    expect(rowOf("600К.1", "КБ1")).not.toBeNull();
    expect(rowOf("828К.", "КБ3")).not.toBeNull();
    expect(rowOf("711К.3", "КБ1")).toBeNull();
  });

  it("щелчок по строке: отправку открывает её карточкой, КБ без отправки — доставкой этой КБ; кнопки «Изменить» в каждой строке нет", () => {
    const onOpen = vi.fn(), onEditDelivery = vi.fn();
    const item = { item_index: "КБ1", effective: {} };
    render(<IntakePositions {...props({ onOpen, onEditDelivery, itemAddressees: { "600К.1": [item] } })} />);
    expect(screen.queryByRole("button", { name: /^(Изменить|Открыть)/ })).toBeNull();
    expect(screen.queryByRole("columnheader", { name: "Действие" })).toBeNull();
    fireEvent.click(rowOf("828К.", "КБ3")!);
    expect(onOpen.mock.calls[0][0].shipment.id).toBe("s1");
    fireEvent.click(rowOf("600К.1", "КБ1")!);
    expect(onEditDelivery).toHaveBeenCalledWith("600К.1", [item]);
    expect(onOpen).toHaveBeenCalledTimes(1);
    cleanup();
    // Без права правки та же строка показывает данные проекта — только для чтения.
    render(<IntakePositions {...props({ canEdit: false, onOpen, onEditDelivery, itemAddressees: { "600К.1": [item] } })} />);
    fireEvent.click(rowOf("600К.1", "КБ1")!);
    expect(onOpen.mock.calls[1][0]).toMatchObject({ project: "600К.1", shipment: null });
    expect(onEditDelivery).toHaveBeenCalledTimes(1);
  });

  it("этап отправки — слово и цвет доски, статус записи — в подсказке", () => {
    const ready = shipment({ id: "s8", status: "Собрана", ready_to_ship: true, lines: [{ ...shipment().lines[0], id: "l8", project: "777К.1" }] });
    render(<IntakePositions {...props({ shipments: [shipment(), ready] })} />);
    const chip = (project: string) => rowOf(project, "КБ3")!.querySelector(".status-chip")!;
    expect([chip("828К.").textContent, chip("828К.").getAttribute("data-tone")]).toEqual(["Упаковано", "info"]);
    expect(chip("828К.").getAttribute("title")).toContain("«Упакована»");
    expect(chip("777К.1").textContent).toBe("На отгрузку");
    cleanup();
    const empty = shipment({ id: "s9", status: "Новая", pl_number: "", dn_number: "", lines: [{ ...shipment().lines[0], id: "l9", project: "778К.1", picked: "0", shortage: "45" }] });
    render(<IntakePositions {...props({ shipments: [empty] })} />);
    expect(chip("778К.1").textContent).toBe(shipmentStageLabel(empty));
  });
});

describe("«По позициям» на узком экране", () => {
  const heads = () => screen.getAllByRole("columnheader").map((head) => head.textContent ?? "");
  const shown = (title: string) => heads().some((text) => text.startsWith(title));

  it("1366 (страница 1058 px): «№ УПД» и «PL» на виду, ТК и трек — в «Колонках»; широкий экран и телефон — все колонки", () => {
    render(<IntakePositions {...props({ room: 1058 })} />);
    expect(["Доставка", "Организация", "№ УПД", "PL"].every(shown)).toBe(true);
    expect(["ТК", "Трек"].some(shown)).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Колонки" }));
    expect(screen.getByRole("checkbox", { name: "ТК" })).not.toBeChecked();
    cleanup();
    render(<IntakePositions {...props({ room: 2252 })} />);
    expect(["Доставка", "ТК", "Трек", "№ УПД", "PL"].every(shown)).toBe(true);
    expect(roomLayout(360).hidden).toEqual([]);
  });

  it("скрытые ТК и трек есть в Excel, а поиск по номеру трека находит строку", async () => {
    let blob: Blob | undefined;
    vi.spyOn(URL, "createObjectURL").mockImplementation((value) => { blob = value as Blob; return "blob:positions"; });
    vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    const sent = shipment({ terms: "ДОСТАВКА ТК", carrier: "СДЭК", track_number: "10480000031" });
    render(<IntakePositions {...props({ room: 1058, shipments: [sent, complete] })} />);
    expect(["ТК", "Трек"].some(shown)).toBe(false);
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "10480000031" } });
    expect(rowOf("828К.", "КБ3")).not.toBeNull();
    expect(rowOf("711К.3", "КБ1")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Excel" }));
    const [header, record] = new TextDecoder("utf-16le").decode(await blob!.arrayBuffer()).trim().split("\r\n").map((line) => line.split("\t"));
    expect(header).toEqual(expect.arrayContaining(["ТК", "Трек"]));
    expect([record[header.indexOf("ТК")], record[header.indexOf("Трек")]]).toEqual(["СДЭК", "10480000031"]);
  });

  it("окно перетащили на другой монитор: колонки идут за шириной, своя настройка каждой ширины и слово в поиске остаются", () => {
    const width = vi.spyOn(HTMLElement.prototype, "clientWidth", "get");
    const resize = (value: number) => act(() => { width.mockReturnValue(value); window.dispatchEvent(new Event("resize")); });
    render(<IntakePositions {...props({ room: 1058 })} />);
    fireEvent.input(screen.getByRole("searchbox"), { target: { value: "828К." } });
    fireEvent.click(screen.getByRole("button", { name: "Колонки" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Срок" }));
    expect(shown("Срок")).toBe(false);
    resize(2252);
    expect(["Срок", "ТК", "Трек"].every(shown)).toBe(true);
    expect(screen.getByRole("searchbox")).toHaveValue("828К.");
    expect(rowOf("711К.3", "КБ1")).toBeNull();
    resize(1058);
    expect(["Срок", "ТК", "Трек"].some(shown)).toBe(false);
  });

  it("настройка колонок с большого экрана не ломает 1366 и остаётся на большом экране", () => {
    window.localStorage.setItem("erp-table:intake-positions:v1", JSON.stringify({ hidden: ["terms"], known: ["terms", "carrier"] }));
    render(<IntakePositions {...props({ room: 1058 })} />);
    expect(shown("ТК")).toBe(false);
    expect(shown("Доставка")).toBe(true);
    cleanup();
    render(<IntakePositions {...props()} />);
    expect(shown("Доставка")).toBe(false);
    expect(shown("ТК")).toBe(true);
  });
});

describe("помощники", () => {
  it("dataGaps: уехавшей отправке «не хватает» не считается; stageGaps прячет УПД на ранних этапах", () => {
    expect(dataGaps(shipment())).toEqual(["способ доставки", "адрес"]);
    expect(dataGaps(shipment({ status: "Отгружена" }))).toEqual([]);
    expect(stageGaps("production", ["адрес", "№ УПД"])).toEqual(["адрес"]);
    expect(stageGaps("accepted", ["адрес", "№ УПД"])).toEqual(["адрес", "№ УПД"]);
  });
  it("grnText: ГРН строки отправки; без партии — ГРН строки", () => {
    const row = { id: "s1:l1", shipment: shipment(), grn: "", project: "828К.", item_index: "КБ3" } as never;
    expect(grnText(row)).toBe("ГП.26.0000126");
  });
});

describe("«Все позиции» → Excel", () => {
  it("даты по-русски, файл УПД полной ссылкой, кнопки «Изменить» / «Открыть» в файле нет", async () => {
    let blob: Blob | undefined;
    vi.spyOn(URL, "createObjectURL").mockImplementation((value) => { blob = value as Blob; return "blob:positions"; });
    vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    const paper = shipment({ upd_type: "БУМАГА", upd_number: "17", upd_date: "2026-11-06", upd_url: "/api/shipping/files/f1", shipped_at: "2026-11-07T10:15:00" });
    render(<IntakePositions {...props({ shipments: [paper] })} />);
    fireEvent.click(screen.getByRole("button", { name: "Excel" }));
    const text = new TextDecoder("utf-16le").decode(await blob!.arrayBuffer());
    const [header, ...records] = text.trim().split("\r\n").map((line) => line.split("\t"));
    expect(header).not.toContain("Действие");
    expect(text).not.toMatch(/Изменить|Открыть/);
    const record = records.find((line) => line[header.indexOf("КБ")] === "КБ3")!;
    for (const [title, value] of Object.entries({ Создана: "05.11.2026", Отгружена: "07.11.2026", Срок: "02.12.2026", "Дата УПД": "06.11.2026",
      "Файл УПД": new URL("/api/shipping/files/f1", window.location.origin).href })) {
      expect(record[header.indexOf(title)], title).toBe(value);
    }
  });
});

describe("показ в «Все позиции»", () => {
  it("прогноз цеха не показывается у упакованного и отгруженного; у самовывоза ТК — «—»", () => {
    const packed = shipment({ id: "s9", status: "Упакована", terms: "САМОВЫВОЗ", carrier: "", pl_number: "PL600К.1-1", lines: [{ id: "l9", good_id: "g9", project: "600К.1", item_index: "КБ2", article: "", name: "Жгут", requested: "5", picked: "5", shortage: "0", unit: "шт", grn: "" }] });
    render(<IntakePositions {...props({ shipments: [packed], intake: [] })} />);
    expect(screen.queryByText("30.12.2026")).toBeNull();
    const row = rowOf("600К.1", "КБ2")!;
    expect(within(row).getByText("Самовывоз")).toBeInTheDocument();
    expect(row.textContent).not.toMatch(/СДЭК/);
  });
  it("«Только с пробелами» — переключатель-чип", () => {
    render(<IntakePositions {...props()} />);
    const chip = screen.getByRole("button", { name: "Только с пробелами" });
    expect(chip).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(chip);
    expect(chip).toHaveAttribute("aria-pressed", "true");
  });
});

describe("«Все позиции»: Excel и трек", () => {
  it("в Excel — и скрытые по умолчанию колонки; ТК пустой у самовывоза и у строки без ТК, а не «—»", async () => {
    let blob: Blob | undefined;
    vi.spyOn(URL, "createObjectURL").mockImplementation((value) => { blob = value as Blob; return "blob:positions"; });
    vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    const pickup = shipment({ id: "s5", terms: "САМОВЫВОЗ", carrier: "", pl_number: "PL1-1", lines: [{ id: "l5", good_id: "g5", project: "601К.1", item_index: "КБ1", article: "", name: "Жгут", requested: "5", picked: "5", shortage: "0", unit: "шт", grn: "" }] });
    const bare = shipment({ id: "s6", terms: "ДОСТАВКА ТК", carrier: "", pl_number: "PL2-1", lines: [{ id: "l6", good_id: "g6", project: "602К.1", item_index: "КБ1", article: "", name: "Жгут", requested: "5", picked: "5", shortage: "0", unit: "шт", grn: "" }] });
    render(<IntakePositions {...props({ shipments: [pickup, bare], intake: [] })} />);
    expect(screen.queryByRole("columnheader", { name: "Адрес" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Excel" }));
    const text = new TextDecoder("utf-16le").decode(await blob!.arrayBuffer());
    const [header, ...records] = text.trim().split("\r\n").map((line) => line.split("\t"));
    for (const title of ["Заказчик", "Адрес", "Телефон", "DN", "УПД"]) expect(header, title).toContain(title);
    for (const kb of ["601К.1", "602К.1"]) {
      const record = records.find((line) => line[header.indexOf("Проект")] === kb)!;
      expect(record[header.indexOf("ТК")], kb).toBe("");
    }
  });
  it("трек 0000 помечен «проверьте трек»", () => {
    const short = shipment({ id: "s7", terms: "ДОСТАВКА ТК", carrier: "СДЭК", track_number: "0000", pl_number: "PL3-1", lines: [{ id: "l7", good_id: "g7", project: "603К.1", item_index: "КБ1", article: "", name: "Жгут", requested: "5", picked: "5", shortage: "0", unit: "шт", grn: "" }] });
    render(<IntakePositions {...props({ shipments: [short], intake: [] })} />);
    expect(rowOf("603К.1", "КБ1")!).toHaveTextContent("проверьте трек");
  });
  it("сохранённый порядок колонок с прежней «Действие» таблицу не ломает: первая — «Проект»", () => {
    window.localStorage.setItem("erp-table:intake-positions:v1", JSON.stringify({ order: ["open", "project", "kb", "name"], known: ["open", "project"] }));
    render(<IntakePositions {...props()} />);
    expect(screen.getAllByRole("columnheader")[0]).toHaveTextContent("Проект");
  });
});
