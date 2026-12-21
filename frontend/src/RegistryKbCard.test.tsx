import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { KbCardWindow, excelName, itemColumns, itemsCountText, passportText, type KbLoader } from "./RegistryKbCard";
import type { KbCard, KbPlan, KbQuery, RegistryGroup, RegistryItem } from "./productionRegistryApi";

afterEach(() => {
  vi.restoreAllMocks();
  window.sessionStorage.clear();
  window.localStorage.clear();
});

const counts = (patch: Partial<RegistryGroup["counts"]> = {}): RegistryGroup["counts"] => ({
  "В работе": 0, "Принято ОТК": 0, "Сдано на ГП": 0, "Отгружено": 0, "Брак": 0, "На доработке": 0, "Задание отменено": 0, ...patch,
});

const GROUP: RegistryGroup = {
  key: "ЛКФТ.301␟КБ7", project: "ЛКФТ.301", item: "КБ7", name: "Кабельная сборка ВЧ SMA(m)–SMA(m), 500 мм",
  tasks: [
    { id: "t1", number: "ПЗ-0101", quantity: 300, cancelled: false }, { id: "t2", number: "ПЗ-0102", quantity: 300, cancelled: false },
    { id: "t3", number: "ПЗ-0103", quantity: 400, cancelled: false },
  ],
  quantity: 1000, items: 1150, counts: counts({ "В работе": 315, "Сдано на ГП": 200, "Отгружено": 600, "Брак": 15, "На доработке": 20 }),
  numbered: 1150, measured: 625, passed: 560, accepted_qc: 560, handed_without_qc: 90, awaiting_vswr: 5, passports: 250,
  controls: ["dimensions", "vswr"], date_from: "2026-11-05", date_to: "2026-11-23", last: "2026-11-23T09:00:00+00:00", cancelled: false,
  no_serials: false, unnumbered: 0, archive: 150, no_qc: 90,
  goods: { grn: "ГРН-000777", ordered: 1200, accepted: 650, packed: 450, sent: 450, state: "Частично отгружено", shipped_at: "2026-12-05" },
};

const PLAN: KbPlan = {
  task_number: "ПЗ-0103", etk: { item_index: "КБ7", product_name: GROUP.name, revision: 1, current_revision: 1 },
  checks: [
    { kind: "dimensions", title: "Размеры", criterion: "длина 500 мм", points: ["длина 500 мм"], source: "КД", tools: "рулетка", required: true },
    { kind: "vswr", title: "КСВН", criterion: "≤ 1,35 в полосе 1 000–3 000 МГц", source: "СТО ФРАК-002-2026 п. 13.3", tools: "ВАЦ (S11, S22)", required: true },
  ],
  vswr: { mode: "all", every: null, norm: 1.35, band_mhz: [1000, 3000], norm_status: "ok", norm_reason: "", basis: null, source: "computed",
    loss_norm_db: null, loss_reason: "нет данных" },
  instruments: [], missing_instruments: [],
};

const item = (n: number, patch: Partial<RegistryItem> = {}): RegistryItem => ({
  serial_id: `s${n}`, factory_number: `FRX.ЛКФТ.301.КБ7.${n}`, position: n, project: "ЛКФТ.301", item: "КБ7", name: GROUP.name,
  task_id: "t1", task_number: "ПЗ-0101", task_cancelled: false, archive: false, etk_revision: 1, status: "Отгружено", stored_status: "Принято ОТК",
  derived: true, no_qc: false, accepted_by: "review", passport_state: "issued", date: "2026-11-05",
  checks: { dimensions: { result: "ok", value: "", checked_by: "Контролёр", checked_at: null } },
  vswr: { max_vswr: 1.2, max_vswr_mhz: 2400, norm: 1.35, verdict: "pass", verdict_name: "Годно", loss_db: null, loss_norm_db: null,
    loss_verdict: "undefined", loss_verdict_name: "без нормы", measured_at: "2026-11-05T09:00:00+03:00" },
  qc: { state: "accepted", state_name: "Годен", decided_at: "2026-11-05T10:00:00+03:00", inspector: "Контролёр", defect_number: null },
  passport: { version: 1, issued_at: "2026-11-05T10:01:00+03:00", pdf_url: `/api/production/vswr/tasks/t1/serials/${n}/passport.pdf`, public_url: "" },
  box: null, goods: null, ...patch,
});

function card(rows: RegistryItem[], patch: Partial<KbCard> = {}): KbCard {
  return { ...GROUP, shown: GROUP.items, offset: 0, limit: 200, plan: PLAN, plan_error: "", columns: ["dimensions", "vswr"], rows, ...patch };
}

function open(loadKb: KbLoader, initial?: KbQuery, group = GROUP) {
  const openItem = vi.fn();
  render(<KbCardWindow group={group} loadKb={loadKb} close={() => undefined} openItem={openItem} initial={initial} />);
  return { dialog: within(screen.getByRole("dialog", { name: `КБ ${group.item} · ${group.project}` })), openItem };
}

it("searches all items of the КБ on the server, not the loaded page, and keeps one counter", async () => {
  const loadKb = vi.fn<KbLoader>(async (_group, query, offset = 0) => query.q
    ? card([item(1100, { factory_number: "FRX.ЛКФТ.301.КБ7.1100" })], { shown: 1, offset })
    : card(Array.from({ length: 200 }, (_, index) => item(index + 1)), { offset }));
  const { dialog } = open(loadKb);
  expect(await dialog.findByText(/^Изделий 1\s150 · показано 200$/)).toBeInTheDocument();
  const search = dialog.getByRole("searchbox", { name: "Поиск изделий КБ" });
  fireEvent.change(search, { target: { value: "КБ7.1100" } });
  // Набор сам не ищет и не сужает загруженную страницу: ищет сервер по «Найти» / Enter.
  expect(loadKb).toHaveBeenCalledTimes(1);
  fireEvent.click(dialog.getByRole("button", { name: "Найти" }));
  await waitFor(() => expect(loadKb).toHaveBeenLastCalledWith(GROUP, { q: "КБ7.1100", status: "" }, 0));
  expect(await dialog.findByText("FRX.ЛКФТ.301.КБ7.1100")).toBeInTheDocument();
  expect(dialog.getByText(/^Найдено 1 из 1\s150$/)).toBeInTheDocument();
  expect(dialog.queryByText(/Показано \d/)).not.toBeInTheDocument();
  // Шапка КБ — вся КБ, не найденное.
  expect(dialog.getByText("Изделий").nextElementSibling).toHaveTextContent(/^1\s150$/);
});

it("picks a status in the card and asks the server; tabs show the whole КБ and hide empty statuses", async () => {
  const loadKb = vi.fn<KbLoader>(async (_group, query) => card([item(1, { status: query.status || "Отгружено" })], { shown: query.status ? 15 : GROUP.items }));
  const { dialog } = open(loadKb, { q: "", status: "Брак" });
  // Отбор списка, с которым открыли, — вкладкой карточки.
  await waitFor(() => expect(loadKb).toHaveBeenCalledWith(GROUP, { q: "", status: "Брак" }, 0));
  const tabs = within(dialog.getByRole("tablist", { name: "Статус изделия КБ" }));
  expect(tabs.getByRole("tab", { name: /Брак/ })).toHaveAttribute("aria-selected", "true");
  expect(tabs.queryByRole("tab", { name: /Принято ОТК/ })).not.toBeInTheDocument();
  expect(tabs.getByRole("tab", { name: /Отгружено/ }).textContent).toContain("600");
  fireEvent.click(tabs.getByRole("tab", { name: /^Все/ }));
  await waitFor(() => expect(loadKb).toHaveBeenLastCalledWith(GROUP, { q: "", status: "" }, 0));
});

it("says «принято ОТК» only by a QC decision and names what the warehouse took without QC", async () => {
  const handed = item(2, { status: "Сдано на ГП", stored_status: "В работе", no_qc: true, accepted_by: null, qc: null, passport: null, passport_state: null });
  const { dialog } = open(async () => card([handed], { passed: 999 }));
  await dialog.findByText("FRX.ЛКФТ.301.КБ7.2");
  expect(dialog.getByText("Принято ОТК").nextElementSibling).toHaveTextContent(/^560$/);
  expect(dialog.getByText("Сдано без ОТК").nextElementSibling).toHaveTextContent(/^90$/);
  expect(dialog.getByText("Ждут замера КСВН").nextElementSibling).toHaveTextContent(/^5$/);
  // «Сдано на ГП» без решения ОТК — не «Отгружено · без ОТК».
  expect(dialog.getByText("Сдано на ГП · без ОТК")).toBeInTheDocument();
  expect(dialog.queryByText("Отгружено · без ОТК")).not.toBeInTheDocument();
  // Склад ГП — в той же полосе шапки, а не после всех изделий.
  const goods = within(dialog.getByLabelText("Склад готовой продукции"));
  expect(goods.getByText("ГРН-000777")).toBeInTheDocument();
  expect(goods.getByText("Последняя отгрузка").nextElementSibling).toHaveTextContent("05.12.2026");
});

it("shows the passport state from the server: issued, can be issued, waits for a VSWR measurement", async () => {
  const rows = [
    item(1),
    item(2, { passport: null, passport_state: "ready" }),
    item(3, { passport: null, passport_state: "waiting", vswr_gap: "нет годного замера КСВН", status: "В работе", awaiting_vswr: true, vswr: null }),
  ];
  const { dialog } = open(async () => card(rows));
  const row = async (n: number) => (await dialog.findByText(`FRX.ЛКФТ.301.КБ7.${n}`)).closest("tr")!;
  expect(within(await row(1)).getByRole("link", { name: "PDF" })).toBeInTheDocument();
  expect(await row(2)).toHaveTextContent("можно выпустить");
  expect(within(await row(3)).getByText("ждёт замера КСВН")).toHaveAttribute("title", "нет годного замера КСВН");
  // Одна ревизия ЭТК на всю КБ — в шапке, не колонкой; КСВН — два знака.
  expect(dialog.queryByRole("columnheader", { name: /^ЭТК/ })).not.toBeInTheDocument();
  expect(dialog.getByText("ЭТК").nextElementSibling).toHaveTextContent("ред. 1");
  expect(await row(1)).toHaveTextContent("1,20");
});

it("opens the items first and the QC plan in its own tab with short criteria", async () => {
  const { dialog } = open(async () => card([item(1)]));
  expect(await dialog.findByRole("region", { name: "Изделия КБ КБ7" })).toBeInTheDocument();
  expect(dialog.queryByText("Критерий ЭТК")).not.toBeInTheDocument();
  fireEvent.click(dialog.getByRole("tab", { name: /План ОТК/ }));
  expect(dialog.getByRole("columnheader", { name: "Критерий ЭТК" })).toBeInTheDocument();
  expect(dialog.queryByRole("region", { name: "Изделия КБ КБ7" })).not.toBeInTheDocument();
  expect(dialog.getByText(/^каждое изделие · норма ≤ 1,35 · 1\s?000–3\s?000 МГц$/)).toHaveClass("reg-nowrap");
});

it("lists an archive-only КБ by number, status and date — «присвоен в ERP» said once above the table", async () => {
  const archived: RegistryGroup = { ...GROUP, tasks: [], quantity: 0, items: 1200, archive: 1200, numbered: 1200, passed: 0, accepted_qc: 0, passports: 0,
    counts: counts({ "Сдано на ГП": 200, "Отгружено": 1000 }) };
  const row = item(1100, { archive: true, task_id: "", task_number: "", etk_revision: null, checks: {}, vswr: null, qc: null, passport: null,
    passport_state: null, status: "Сдано на ГП" });
  const loadKb = vi.fn<KbLoader>(async () => ({ ...archived, shown: 1200, offset: 0, limit: 200, plan: null, plan_error: "", columns: [], rows: [row] }));
  const { dialog, openItem } = open(loadKb, undefined, archived);
  const table = within(await dialog.findByRole("region", { name: "Изделия КБ КБ7" }));
  expect(table.getAllByRole("columnheader").map((cell) => cell.textContent?.trim())).toEqual(["Заводской №", "Статус", "Дата"]);
  expect(table.queryByText("присвоен в ERP")).not.toBeInTheDocument();
  expect(dialog.getByText(/Номера присвоены в ERP после отгрузки/)).toBeInTheDocument();
  expect(dialog.queryByRole("tab", { name: /План ОТК/ })).not.toBeInTheDocument();
  fireEvent.click(table.getByText("FRX.ЛКФТ.301.КБ7.1100"));
  expect(openItem).not.toHaveBeenCalled();
});

it("keeps the КБ header while a new search is loading and says the loading instead of «nothing found»", async () => {
  let resolve: (value: KbCard) => void = () => undefined;
  const loadKb = vi.fn<KbLoader>((_group, query) => query.q ? new Promise<KbCard>((done) => { resolve = done; }) : Promise.resolve(card([item(1)])));
  const { dialog } = open(loadKb);
  await dialog.findByText("FRX.ЛКФТ.301.КБ7.1");
  fireEvent.change(dialog.getByRole("searchbox", { name: "Поиск изделий КБ" }), { target: { value: "55" } });
  fireEvent.click(dialog.getByRole("button", { name: "Найти" }));
  expect(await dialog.findByText("Загрузка…")).toBeInTheDocument();
  expect(dialog.getByText("Принято ОТК")).toBeInTheDocument();
  resolve(card([item(55)], { shown: 1 }));
  expect(await dialog.findByText("FRX.ЛКФТ.301.КБ7.55")).toBeInTheDocument();
});

it("words the counter and shows the ETK column only when revisions differ", () => {
  expect(itemsCountText({ rows: [item(1)], shown: 1, items: 1150 }, true)).toBe("Найдено 1 из 1\u00a0150");
  expect(itemsCountText({ rows: [item(1)], shown: 40, items: 1150 }, true)).toBe("Найдено 40 из 1\u00a0150 · показано 1");
  expect(itemsCountText({ rows: [item(1)], shown: 1, items: 1 }, false)).toBe("Изделий 1");
  expect(itemColumns(["vswr"], PLAN, false).map((column) => column.key)).not.toContain("etk");
  expect(itemColumns(["vswr"], PLAN).map((column) => column.key)).toContain("etk");
});

it("exports the whole current selection of the КБ to Excel page by page, with progress, cancel and a cap — not the 200 shown", async () => {
  let shown = 1150;
  const loadKb = vi.fn<KbLoader>(async (_group, query, offset = 0, limit = 200) =>
    card(Array.from({ length: Math.max(Math.min(limit, shown - offset), 0) }, (_, index) => item(offset + index + 1)), { shown, offset, limit }));
  const blobs: Blob[] = [];
  vi.spyOn(URL, "createObjectURL").mockImplementation((blob) => { blobs.push(blob as Blob); return "blob:x"; });
  vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
  const clicked = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) { names.push(this.download); });
  const names: string[] = [];
  const { dialog } = open(loadKb, { q: "КБ7", status: "" });
  await dialog.findByText(/^Найдено 1\s150 из 1\s150 · показано 200$/);
  fireEvent.click(dialog.getByRole("button", { name: "Excel" }));
  await waitFor(() => expect(clicked).toHaveBeenCalledTimes(1));
  // Тот же запрос карточки (её поиск), страницами по 500 — 0, 500, 1000.
  expect(loadKb.mock.calls.filter((call) => call[3] === 500).map((call) => [call[1], call[2]])).toEqual(
    [[{ q: "КБ7", status: "" }, 0], [{ q: "КБ7", status: "" }, 500], [{ q: "КБ7", status: "" }, 1000]]);
  const text = new TextDecoder("utf-16le").decode(new Uint8Array(await blobs[0].arrayBuffer()).slice(2));
  expect(text.trim().split("\r\n")).toHaveLength(1 + 1150);
  expect(names[0]).toBe("Реестр изделий ЛКФТ.301 КБ7 (отбор).xls");
  // Ход на кнопке и отмена: ответ после отмены файла не даёт.
  let release: () => void = () => undefined;
  loadKb.mockImplementation((_group, _query, offset = 0, limit = 200) => new Promise<KbCard>((done) => {
    release = () => done(card([item(offset + 1)], { shown, offset, limit }));
  }));
  fireEvent.click(dialog.getByRole("button", { name: "Excel" }));
  fireEvent.click(await dialog.findByRole("button", { name: /^Excel: 0 из 1\s150 · Отменить$/ }));
  release();
  await waitFor(() => expect(dialog.getByRole("button", { name: "Excel" })).toBeEnabled());
  expect(clicked).toHaveBeenCalledTimes(1);
  // Больше потолка — не выгружается, карточка говорит, что сузить.
  shown = 20_001;
  loadKb.mockImplementation(async (_group, _query, offset = 0, limit = 200) => card([item(1)], { shown, offset, limit }));
  fireEvent.click(dialog.getByRole("tab", { name: /^Брак/ }));
  await dialog.findByText(/^Найдено 20\s001 из 1\s150 · показано 1$/);
  fireEvent.click(dialog.getByRole("button", { name: "Excel" }));
  expect(await dialog.findByText(/Excel выгружает не больше 20\s000: сузьте отбор/)).toBeInTheDocument();
  expect(clicked).toHaveBeenCalledTimes(1);
});

it("names the Excel file by КБ, period and selection, and refuses a file when the selection changed while paging", async () => {
  expect(excelName({ project: "ЛКФТ.301", item: "КБ7" }, { q: "", status: "" })).toBe("Реестр изделий ЛКФТ.301 КБ7.xls");
  expect(excelName({ project: "ЛКФТ.301", item: "КБ7" }, { q: "55", status: "", date_from: "2026-11-01", date_to: "2026-11-30" }))
    .toBe("Реестр изделий ЛКФТ.301 КБ7 01.11.2026–30.11.2026 (отбор).xls");
  expect(excelName({ project: "ЛКФТ.301", item: "КБ7" }, { q: "", status: "Брак", date_from: "2026-11-01" }))
    .toBe("Реестр изделий ЛКФТ.301 КБ7 с 01.11.2026 (отбор).xls");
  let shown = 1150;
  const loadKb = vi.fn<KbLoader>(async (_group, _query, offset = 0, limit = 200) => {
    const page = card(Array.from({ length: Math.max(Math.min(limit, shown - offset), 0) }, (_, index) => item(offset + index + 1)), { shown, offset, limit });
    if (limit === 500) shown += 1;   // пока выгружаем, изделий КБ стало больше
    return page;
  });
  vi.spyOn(URL, "createObjectURL").mockImplementation(() => "blob:x");
  vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
  const clicked = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
  const { dialog } = open(loadKb);
  await dialog.findByText(/^Изделий 1\s150 · показано 200$/);
  fireEvent.click(dialog.getByRole("button", { name: "Excel" }));
  expect(await dialog.findByText("Данные менялись во время выгрузки — повторите")).toBeInTheDocument();
  expect(clicked).not.toHaveBeenCalled();
});

it("a passport waiting for an unread ETK says so in the row, not «ждёт замера КСВН»", () => {
  const row = { passport: null, passport_state: "waiting", passport_reason: "ETK_UNREAD", vswr_gap: "ЭТК задания не прочитана" } as unknown as RegistryItem;
  expect(passportText(row)).toBe("ждёт: ЭТК не прочитана");
  expect(passportText({ ...row, passport_reason: "VSWR" })).toBe("ждёт замера КСВН");
});

it("the KB header counts items of tasks with an unread ETK apart from the VSWR wait", async () => {
  const { dialog } = open(async () => card([item(2, {})], { awaiting_vswr: 0, etk_unread: 3, etk_unread_kinds: ["в документе нет операций"] }));
  await dialog.findByText("FRX.ЛКФТ.301.КБ7.2");
  expect(dialog.getByText("ЭТК не прочитана").nextElementSibling).toHaveTextContent(/^3 в документе нет операций$/);
  expect(dialog.queryByText("Ждут замера КСВН")).toBeNull();
});
