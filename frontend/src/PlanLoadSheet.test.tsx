import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useState } from "react";
import { identityApi, type ProductionPlanRow } from "./api";
import { MIN_VISIBLE_DAYS, MIN_VISIBLE_DAYS_TOUCH, PlanLoadSheet, SAVED_COLUMNS_WAIT, popoverPlace, arrivalShort, autoHiddenColumns, blockerSign, columnsOutOfView, columnsWord, hintsLeft, readyError, sheetCustomer, sheetCustomers, sheetLayout, statusColumnWidth, statusMarks, groupSheetRows, statusKeys, withWritten, type ColumnKey } from "./PlanLoadSheet";
import { planStatusApi } from "./ProjectStatus";
import { forgetPersonalViews, SAVE_DELAY, setPersonalViewsUser } from "./personalViews";

const view = "production-plan.load";
const storageKey = (user = "a") => `erp-zg-columns:user:${user}`;
const row: ProductionPlanRow = {
  project: "708К.4", customer: "Заказчик", opened_on: null, deadline: "2026-11-03", days_left: 1,
  stage: "В работе", stage_manual: false, terminal: false, kits: [], supply: { total: 0, stock: 0, transit: 0, buying: 0, request: 0, customer_supplied: 0, customer_supplied_stock: 0, eta: "" },
  plan: { tasks: 0, assigned: 0, total: 0, start: null, finish: null }, blocker: null, last: null, events: [],
  sheet: { comment: { value: "Примечание", auto: "", manual: true }, test_sb: { value: "да", auto: "нет", manual: true } },
};
const props = {
  userId: "a", rows: [row], from: "2026-11-02", to: "2026-11-04", today: "2026-11-02", holidays: [],
  stages: ["В работе", "Отгружено"], suppliedValues: [], arrivalValues: [], canEdit: true, busy: false,
  onStatusChanged: vi.fn(), onMark: vi.fn(), onDeadline: vi.fn(), onOpenProject: vi.fn(), onOpenJournal: vi.fn(),
};
const headers = () => Array.from(document.querySelectorAll("th.zg-col-head")).map((head) => head.textContent);
const chooser = () => {
  fireEvent.click(screen.getByRole("button", { name: "Колонки" }));
  return within(screen.getByRole("group", { name: "Показывать колонки" }));
};
const settle = async () => { await act(async () => { await Promise.resolve(); }); };
function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => { resolve = done; });
  return { promise, resolve };
}

beforeEach(() => {
  window.localStorage.clear();
  setPersonalViewsUser("a");
  vi.spyOn(identityApi, "uiSettings").mockResolvedValue({ views: {} });
  vi.spyOn(identityApi, "saveUiSetting").mockImplementation(async (view, value) => ({ view, value }));
});
afterEach(() => { cleanup(); forgetPersonalViews(); vi.restoreAllMocks(); vi.useRealTimers(); window.localStorage.clear(); });

it("opens the project card from the customer as well as the number; the journal only without access to «Проекты»", async () => {
  const onOpenProject = vi.fn();
  const onOpenJournal = vi.fn();
  const mounted = render(<PlanLoadSheet {...props} onOpenProject={onOpenProject} onOpenJournal={onOpenJournal} />);
  await settle();
  const customer = screen.getByRole("button", { name: "Заказчик" });
  expect(customer).toHaveAttribute("title", "Заказчик — карточка проекта");
  fireEvent.click(customer);
  expect(onOpenProject).toHaveBeenCalledWith(row);
  expect(onOpenJournal).not.toHaveBeenCalled();

  mounted.rerender(<PlanLoadSheet {...props} onOpenProject={undefined} onOpenJournal={onOpenJournal} />);
  fireEvent.click(screen.getByRole("button", { name: "Заказчик" }));
  expect(onOpenJournal).toHaveBeenCalledWith(row);
});

it("uses the stock chooser; hides and reorders headers, cells, widths and frozen offsets, then restores from the server on another device", async () => {
  vi.useFakeTimers();
  const mounted = render(<PlanLoadSheet {...props} />);
  await settle();
  const menu = chooser();
  expect(screen.getByRole("group", { name: "Показывать колонки" })).toHaveClass("column-popover");
  expect(menu.getByLabelText("Проект")).toBeDisabled();
  fireEvent.click(menu.getByLabelText("Рабочих дней до дедлайна"));
  const up = menu.getByRole("button", { name: "Выше: Дедлайн" });
  up.focus();
  fireEvent.click(up);
  expect(up).toHaveFocus();
  const comment = menu.getByLabelText("Комментарий").closest("li")!;
  const customer = menu.getByLabelText("Заказчик").closest("li")!;
  const dataTransfer = { effectAllowed: "", setData: vi.fn() };
  fireEvent.dragStart(comment.querySelector("[draggable]")!, { dataTransfer });
  fireEvent.dragOver(customer, { dataTransfer });
  fireEvent.drop(customer, { dataTransfer });
  expect(headers().slice(0, 4)).toEqual(["Проект", "Комментарий", "Заказчик", "Статус"]);
  expect(headers().indexOf("Дедлайн")).toBeLessThan(headers().indexOf("Тестовая сборка"));
  const cells = Array.from(document.querySelectorAll<HTMLTableCellElement>("tr[data-project] > td.zg-freeze"));
  expect(cells.slice(0, 3).map((cell) => cell.textContent)).toEqual(["708К.4", "Примечание", "Заказчик"]);
  const widths = Array.from(document.querySelectorAll<HTMLTableColElement>(".zg-table colgroup col")).slice(0, cells.length).map((col) => parseFloat(col.style.width));
  let left = 0;
  for (const [index, cell] of cells.entries()) {
    expect(cell.style.getPropertyValue("--zg-left")).toBe(`${left}px`);
    expect(document.querySelectorAll<HTMLElement>("th.zg-col-head")[index].style.getPropertyValue("--zg-left")).toBe(`${left}px`);
    left += widths[index];
  }
  expect(document.querySelectorAll("th.zg-day-head")).toHaveLength(3);
  expect(cells.at(-1)).toHaveClass("zg-edge");
  expect(document.querySelector(".zg-col-test_sb button")).toHaveTextContent("✓");
  expect(document.querySelector(".zg-col-test_sb")).toHaveClass("zg-manual");
  await act(() => vi.advanceTimersByTimeAsync(SAVE_DELAY));
  const saved = JSON.parse(window.localStorage.getItem(storageKey())!);
  expect(identityApi.saveUiSetting).toHaveBeenLastCalledWith(view, saved);
  const names = headers();
  mounted.unmount();
  forgetPersonalViews();
  window.localStorage.clear();
  setPersonalViewsUser("a");
  vi.mocked(identityApi.uiSettings).mockResolvedValue({ views: { [view]: saved } });
  render(<PlanLoadSheet {...props} />);
  await settle();
  expect(headers()).toEqual(names);
  expect(JSON.parse(window.localStorage.getItem(storageKey())!)).toEqual(saved);
});

const ownSet = { order: ["project", "deadline"], hidden: ["customer"], autoFit: false };

it("waits for the person's saved columns when this browser has no copy: the first header is already theirs", async () => {
  const answer = deferred<Awaited<ReturnType<typeof identityApi.uiSettings>>>();
  vi.mocked(identityApi.uiSettings).mockReturnValue(answer.promise);
  render(<PlanLoadSheet {...props} />);
  expect(headers()).toEqual([]);
  expect(screen.getByRole("status", { name: "Загрузка…" })).toBeInTheDocument();
  const seen: (string | null)[][] = [];
  const watch = new MutationObserver(() => { if (headers().length) seen.push(headers()); });
  watch.observe(document.body, { childList: true, subtree: true, characterData: true });
  await act(async () => answer.resolve({ views: { [view]: ownSet } }));
  watch.disconnect();
  expect(seen.length).toBeGreaterThan(0);
  for (const names of seen) {
    expect(names.slice(0, 2)).toEqual(["Проект", "Дедлайн"]);
    expect(names).not.toContain("Заказчик");
  }
  expect(headers().slice(0, 2)).toEqual(["Проект", "Дедлайн"]);
  expect(screen.queryByRole("status", { name: "Загрузка…" })).not.toBeInTheDocument();
  expect(JSON.parse(window.localStorage.getItem(storageKey())!)).toMatchObject({ hidden: expect.arrayContaining(["customer"]) });
  expect(identityApi.saveUiSetting).not.toHaveBeenCalled();
});

it("does not hold the sheet for a slow read: the default columns after the limit, then the saved set", async () => {
  vi.useFakeTimers();
  const late = deferred<Awaited<ReturnType<typeof identityApi.uiSettings>>>();
  vi.mocked(identityApi.uiSettings).mockReturnValue(late.promise);
  render(<PlanLoadSheet {...props} />);
  await act(() => vi.advanceTimersByTimeAsync(SAVED_COLUMNS_WAIT - 1));
  expect(headers()).toEqual([]);
  await act(() => vi.advanceTimersByTimeAsync(1));
  expect(headers().slice(0, 3)).toEqual(["Проект", "Заказчик", "Статус"]);
  expect(window.localStorage.getItem(storageKey())).toBeNull();
  await act(async () => late.resolve({ views: { [view]: ownSet } }));
  expect(headers().slice(0, 2)).toEqual(["Проект", "Дедлайн"]);
});

it("a failed read shows the default columns at once and leaves them; the read is not repeated", async () => {
  vi.useFakeTimers();
  vi.mocked(identityApi.uiSettings).mockRejectedValue(new Error("offline"));
  render(<PlanLoadSheet {...props} />);
  await settle();
  const names = headers();
  expect(names.slice(0, 3)).toEqual(["Проект", "Заказчик", "Статус"]);
  await act(() => vi.advanceTimersByTimeAsync(SAVED_COLUMNS_WAIT * 4));
  expect(headers()).toEqual(names);
  expect(identityApi.uiSettings).toHaveBeenCalledOnce();
  expect(window.localStorage.getItem(storageKey())).toBeNull();
});

it("opened again on the same page, the sheet does not wait for an answer it already has", async () => {
  const mounted = render(<PlanLoadSheet {...props} />);
  await settle();
  const names = headers();
  mounted.unmount();
  render(<PlanLoadSheet {...props} />);
  expect(headers()).toEqual(names);
  expect(identityApi.uiSettings).toHaveBeenCalledOnce();
});

it("with a copy in this browser the sheet does not wait for the read", () => {
  vi.mocked(identityApi.uiSettings).mockReturnValue(deferred<Awaited<ReturnType<typeof identityApi.uiSettings>>>().promise);
  window.localStorage.setItem(storageKey(), JSON.stringify(ownSet));
  render(<PlanLoadSheet {...props} />);
  expect(headers().slice(0, 2)).toEqual(["Проект", "Дедлайн"]);
});

it("keeps a newer local edit when the initial server answer arrives late", async () => {
  vi.useFakeTimers();
  const late = deferred<Awaited<ReturnType<typeof identityApi.uiSettings>>>();
  vi.mocked(identityApi.uiSettings).mockReturnValue(late.promise);
  render(<PlanLoadSheet {...props} />);
  await act(() => vi.advanceTimersByTimeAsync(SAVED_COLUMNS_WAIT));
  fireEvent.click(chooser().getByLabelText("Комментарий"));
  await act(async () => late.resolve({ views: { [view]: { order: [], hidden: ["ready"], autoFit: false } } }));
  expect(headers()).not.toContain("Комментарий");
  expect(headers()).toContain("Готовность, %");
});

it("keeps a saved edit across remount when an older initial GET completes after its PUT", async () => {
  vi.useFakeTimers();
  const late = deferred<Awaited<ReturnType<typeof identityApi.uiSettings>>>();
  vi.mocked(identityApi.uiSettings).mockReturnValue(late.promise);
  const mounted = render(<PlanLoadSheet {...props} />);
  await act(() => vi.advanceTimersByTimeAsync(SAVED_COLUMNS_WAIT));
  fireEvent.click(chooser().getByLabelText("Комментарий"));
  await act(() => vi.advanceTimersByTimeAsync(SAVE_DELAY));
  expect(identityApi.saveUiSetting).toHaveBeenCalledOnce();
  await act(async () => late.resolve({ views: { [view]: { order: [], hidden: ["ready"], autoFit: false }, untouched: { hidden: ["other"] } } }));
  mounted.unmount();
  render(<PlanLoadSheet {...props} />);
  await settle();
  expect(headers()).not.toContain("Комментарий");
  expect(headers()).toContain("Готовность, %");
  expect(JSON.parse(window.localStorage.getItem(storageKey())!)).toMatchObject({ hidden: ["comment"] });
});

it("isolates accounts immediately and cancels A's pending save and late load before B's settings arrive", async () => {
  vi.useFakeTimers();
  const a = deferred<Awaited<ReturnType<typeof identityApi.uiSettings>>>();
  const b = deferred<Awaited<ReturnType<typeof identityApi.uiSettings>>>();
  vi.mocked(identityApi.uiSettings).mockReturnValueOnce(a.promise).mockReturnValueOnce(b.promise);
  window.localStorage.setItem("erp-zg-columns", JSON.stringify(["customer"]));
  const mounted = render(<PlanLoadSheet {...props} />);
  await act(() => vi.advanceTimersByTimeAsync(SAVED_COLUMNS_WAIT));
  fireEvent.click(chooser().getByLabelText("Комментарий"));
  setPersonalViewsUser("b");
  mounted.rerender(<PlanLoadSheet {...props} userId="b" />);
  expect(headers()).toEqual([]); // no copy of B's columns here: neither A's set nor a guess
  await act(() => vi.advanceTimersByTimeAsync(SAVED_COLUMNS_WAIT));
  expect(headers()).toContain("Комментарий");
  expect(headers()).toContain("Заказчик");
  await act(async () => a.resolve({ views: { [view]: { order: [], hidden: ["status"], autoFit: false } } }));
  expect(headers()).toContain("Статус");
  await act(async () => b.resolve({ views: { [view]: { order: ["project", "deadline"], hidden: ["customer"], autoFit: false } } }));
  expect(headers().slice(0, 2)).toEqual(["Проект", "Дедлайн"]);
  expect(headers()).not.toContain("Заказчик");
  await act(() => vi.advanceTimersByTimeAsync(SAVE_DELAY));
  expect(identityApi.saveUiSetting).not.toHaveBeenCalled();
  expect(window.localStorage.getItem("erp-zg-columns")).toBe(JSON.stringify(["customer"]));
  expect(JSON.parse(window.localStorage.getItem(storageKey("a"))!)).toMatchObject({ hidden: ["comment"] });
});

it("falls back to this account's local layout during server failure, including after reload, and saves the auto-fit reset intent", async () => {
  vi.useFakeTimers();
  vi.mocked(identityApi.uiSettings).mockRejectedValue(new Error("offline"));
  vi.mocked(identityApi.saveUiSetting).mockRejectedValue(new Error("offline"));
  window.localStorage.setItem(storageKey(), JSON.stringify({ order: ["project", "deadline"], hidden: ["customer"], autoFit: false }));
  const mounted = render(<PlanLoadSheet {...props} />);
  await settle();
  expect(headers().slice(0, 2)).toEqual(["Проект", "Дедлайн"]);
  fireEvent.click(chooser().getByLabelText("Комментарий"));
  await act(() => vi.advanceTimersByTimeAsync(SAVE_DELAY));
  mounted.unmount();
  forgetPersonalViews();
  setPersonalViewsUser("a");
  render(<PlanLoadSheet {...props} />);
  await settle();
  expect(headers()).not.toContain("Комментарий");
  fireEvent.click(chooser().getByRole("button", { name: "По ширине экрана" }));
  expect(headers().slice(0, 3)).toEqual(["Проект", "Заказчик", "Статус"]);
  expect(headers()).toContain("Комментарий");
  await act(() => vi.advanceTimersByTimeAsync(SAVE_DELAY));
  expect(identityApi.saveUiSetting).toHaveBeenLastCalledWith(view, expect.objectContaining({ autoFit: true, hidden: [] }));
});

it("normalizes unknown/duplicate columns, keeps project visible and first, and offers all new columns", async () => {
  vi.mocked(identityApi.uiSettings).mockResolvedValue({ views: { [view]: { order: ["deadline", "deadline", "missing", "project"], hidden: ["project", "customer", "customer", "missing"], autoFit: false } } });
  render(<PlanLoadSheet {...props} />);
  await settle();
  expect(headers().slice(0, 2)).toEqual(["Проект", "Дедлайн"]);
  expect(new Set(headers()).size).toBe(16);
  const menu = chooser();
  expect(menu.getAllByRole("checkbox")).toHaveLength(19);
  // Свой набор собран до новых колонок: они в нём есть, но выключены — лист прежний.
  expect(menu.getByLabelText("Что решить")).not.toBeChecked();
  expect(menu.getByLabelText("Готовность к запуску")).not.toBeChecked();
  expect(menu.getByLabelText("Проект")).toBeChecked();
  expect(menu.getByRole("button", { name: "Выше: Дедлайн" })).toBeDisabled();
  expect(menu.getByLabelText("Комплект проверен · ручная отметка")).toBeChecked();
  expect(menu.getByLabelText("Техкарта выдана")).toBeChecked();
  fireEvent.keyDown(menu.getByLabelText("Заказчик"), { key: "Escape" });
  expect(screen.queryByRole("group", { name: "Показывать колонки" })).toBeNull();
  expect(screen.getByRole("button", { name: "Колонки" })).toHaveFocus();
});

it("works without browser storage and restores the saved reset from the server", async () => {
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("blocked"); });
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
  vi.spyOn(Storage.prototype, "removeItem").mockImplementation(() => { throw new Error("blocked"); });
  vi.mocked(identityApi.uiSettings).mockResolvedValue({ views: { [view]: { order: [], hidden: [], autoFit: true } } });
  render(<PlanLoadSheet {...props} />);
  await settle();
  const menu = chooser();
  fireEvent.click(menu.getByLabelText("Заказчик"));
  expect(headers()).not.toContain("Заказчик");
  fireEvent.click(menu.getByRole("button", { name: "По ширине экрана" }));
  expect(headers()).toHaveLength(19);
});

// ── Проверка плана 08.12 (пакет A): окна правки, дедлайн в прошлом, просроченный приход, клавиатура, «Статус» ──
const cellOf = (key: string) => document.querySelector<HTMLElement>(`tr[data-project="708К.4"] td.zg-col-${key}`)!;

it("«Готовность, %»: Enter checks exactly like the button, keeps the window and shows the server refusal inside it (F5)", async () => {
  const onMark = vi.fn(async () => { throw new Error("Готовность — число от 0 до 100."); });
  render(<PlanLoadSheet {...props} rows={[{ ...row, sheet: { ...row.sheet, ready: { value: "50", auto: "50", manual: false } } }]} onMark={onMark} />);
  await settle();
  expect([readyError("150"), readyError("1e2"), readyError("55,5"), readyError("100"), readyError("0"), readyError("")])
    .toEqual(["Готовность — целое число от 0 до 100.", "Готовность — целое число от 0 до 100.", "Готовность — целое число от 0 до 100.", "", "", ""]);
  fireEvent.click(cellOf("ready"));
  const input = screen.getByLabelText("Процент готовности");
  for (const bad of ["150", "1e2", "55,5"]) {
    fireEvent.change(input, { target: { value: bad } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(screen.getByRole("alert")).toHaveTextContent("целое число от 0 до 100");
    expect(screen.getByRole("button", { name: /^Записать/ })).toBeDisabled();
  }
  expect(onMark).not.toHaveBeenCalled();
  fireEvent.change(input, { target: { value: "55" } });
  fireEvent.keyDown(input, { key: "Enter" });
  await settle();
  expect(onMark).toHaveBeenCalledWith({ project: "708К.4", field: "ready", value: "55", text: "" }, true);
  expect(screen.getByRole("dialog", { name: "Правка: 708К.4" })).toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent("Готовность — число от 0 до 100.");
  expect(screen.getByLabelText("Процент готовности")).toHaveValue("55");
});

it("closes the window only after a successful write and returns the focus to the cell (F5, F18)", async () => {
  const onMark = vi.fn(async () => {});
  render(<PlanLoadSheet {...props} rows={[{ ...row, sheet: { ...row.sheet, ready: { value: "50", auto: "50", manual: false } } }]} onMark={onMark} />);
  await settle();
  const cell = cellOf("ready");
  cell.focus();
  fireEvent.keyDown(cell, { key: "Enter" });
  fireEvent.change(screen.getByLabelText("Процент готовности"), { target: { value: "70" } });
  fireEvent.click(screen.getByRole("button", { name: "Записать 70%" }));
  await settle();
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(document.activeElement).toBe(cell);
  fireEvent.keyDown(cell, { key: "Enter" });
  fireEvent.keyDown(window, { key: "Escape" });
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(document.activeElement).toBe(cell);
});

it("a deadline in the past asks before saving; the deadline can be removed (F9)", async () => {
  const onDeadline = vi.fn(async () => {});
  const journalRow = { ...row, deadline_source: "journal", deadline_fallback: { date: "2026-12-23", source: "registry" } } as ProductionPlanRow;
  render(<PlanLoadSheet {...props} rows={[journalRow]} onDeadline={onDeadline} />);
  await settle();
  fireEvent.click(cellOf("deadline"));
  fireEvent.change(screen.getByLabelText("Дата дедлайна"), { target: { value: "2020-01-01" } });
  fireEvent.click(screen.getByRole("button", { name: "Поставить дедлайн 01.01.2020" }));
  expect(onDeadline).not.toHaveBeenCalled();
  expect(screen.getByRole("alert")).toHaveTextContent("Срок в прошлом (01.01.2020) — сохранить?");
  fireEvent.click(screen.getByRole("button", { name: "Исправить дату" }));
  expect(screen.queryByText(/Срок в прошлом/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Поставить дедлайн 01.01.2020" }));
  fireEvent.click(screen.getByRole("button", { name: "Да, сохранить 01.01.2020" }));
  await settle();
  expect(onDeadline).toHaveBeenCalledWith("708К.4", "2020-01-01", true);

  fireEvent.click(cellOf("deadline"));
  fireEvent.change(screen.getByLabelText("Дата дедлайна"), { target: { value: "2026-12-01" } });
  fireEvent.click(screen.getByRole("button", { name: "Поставить дедлайн 01.12.2026" }));
  await settle();
  expect(onDeadline).toHaveBeenLastCalledWith("708К.4", "2026-12-01", true);
  fireEvent.click(cellOf("deadline"));
  expect(screen.getByText("После снятия останется срок из реестра проектов: 23.12.2026.")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Убрать дедлайн" }));
  await settle();
  expect(onDeadline).toHaveBeenLastCalledWith("708К.4", null, true);
  // Окно остаётся и говорит, какой срок остался и откуда.
  expect(screen.getByRole("status")).toHaveTextContent("Дедлайн убран — останется срок из реестра проектов: 23.12.2026.");
  expect(screen.queryByRole("button", { name: "Убрать дедлайн" })).toBeNull();
});

it("offers «Убрать дедлайн» only for a journal deadline and says where another one comes from (review #1279)", async () => {
  const of = (source: string, fallback: { date: string; source: string } | null = null) =>
    ({ ...row, deadline_source: source, deadline_fallback: fallback }) as ProductionPlanRow;
  const mounted = render(<PlanLoadSheet {...props} rows={[of("registry")]} />);
  await settle();
  fireEvent.click(cellOf("deadline"));
  expect(screen.queryByRole("button", { name: "Убрать дедлайн" })).toBeNull();
  expect(screen.getByRole("note")).toHaveTextContent("Срок из реестра проектов. Свой дедлайн здесь его перекроет.");
  fireEvent.keyDown(window, { key: "Escape" });

  mounted.rerender(<PlanLoadSheet {...props} rows={[of("techcard")]} />);
  fireEvent.click(cellOf("deadline"));
  expect(screen.getByRole("note")).toHaveTextContent("меняется в техкарте");
  fireEvent.keyDown(window, { key: "Escape" });

  mounted.rerender(<PlanLoadSheet {...props} rows={[of("partner")]} />);
  fireEvent.click(cellOf("deadline"));
  expect(screen.getByRole("note")).toHaveTextContent("вернётся со следующей версией проекта партнёра");
  expect(screen.getByRole("button", { name: "Убрать дедлайн" })).toBeInTheDocument();
  expect(screen.getByText("После снятия дедлайна у проекта не будет.")).toBeInTheDocument();
});

it("keeps the window open when a save is refused because another one is still running (review #1279)", async () => {
  const onMark = vi.fn(async () => {});
  render(<PlanLoadSheet {...props} busy rows={[{ ...row, sheet: { ...row.sheet, ready: { value: "50", auto: "50", manual: false } } }]} onMark={onMark} />);
  await settle();
  fireEvent.click(cellOf("comment"));
  fireEvent.change(screen.getByLabelText("Комментарий"), { target: { value: "новый" } });
  fireEvent.keyDown(screen.getByLabelText("Комментарий"), { key: "Enter" });
  await settle();
  expect(onMark).not.toHaveBeenCalled();
  expect(screen.getByRole("dialog", { name: "Правка: 708К.4" })).toBeInTheDocument();
});

it("highlights a past arrival date while the kit is not in stock (F6)", async () => {
  const arrival = (present: string) => ({ ...row, sheet: { ...row.sheet, kit_arrival: { value: "2026-11-01", auto: "2026-11-01", manual: false }, kit_present: { value: present, auto: present, manual: false } } });
  const mounted = render(<PlanLoadSheet {...props} rows={[arrival("нет")]} />);
  await settle();
  expect(cellOf("kit_arrival")).toHaveClass("zg-late-text");
  expect(cellOf("kit_arrival")).toHaveAttribute("title", "Приход ожидался 01.11.2026 — комплекта на складе нет");
  mounted.rerender(<PlanLoadSheet {...props} rows={[arrival("да")]} />);
  expect(cellOf("kit_arrival")).not.toHaveClass("zg-late-text");
});

it("tells a picked kit from one in stock and one still awaited; open requests stay in the hint (F7)", async () => {
  const kitRow = (arrival: string, present: string, kit: NonNullable<ProductionPlanRow["kit_supply"]>): ProductionPlanRow => ({
    ...row, deadline: "2027-01-31", supply: { ...row.supply!, total: 7, stock: 4 }, kit_supply: kit,
    sheet: { ...row.sheet, kit_arrival: { value: arrival, auto: arrival, manual: false }, kit_present: { value: present, auto: present, manual: false } },
  });
  const picked = kitRow("Набран", "да", { state: "picked", open: 0, eta: null, overdue: false, picked_kbs: 2, kbs: 2 });
  const mounted = render(<PlanLoadSheet {...props} rows={[picked]} />);
  await settle();
  expect(cellOf("kit_arrival")).toHaveTextContent(/^Набран$/);
  expect(cellOf("kit_arrival")).toHaveClass("zg-arrival-picked");
  expect(cellOf("kit_arrival")).toHaveAttribute("title", "Комплект КБ набран — комплектующие уже в наборе");
  expect(screen.getByRole("button", { name: "Комплект на складе · 708К.4: да" })).toHaveTextContent("✓");
  expect(cellOf("kit_present")).toHaveAttribute("title", expect.stringContaining("Комплект КБ набран"));

  // Набран частично (выдан частью, докупка в пути): без ✓, честный текст; приход прошёл — тон просрочки на ячейке.
  const partial = (overdue: boolean) => kitRow("Набран частично · ждём 3", "нет", { state: "picked", open: 3, eta: "2026-11-01", overdue, picked_kbs: 2, kbs: 2 });
  mounted.rerender(<PlanLoadSheet {...props} rows={[partial(false)]} />);
  // В ячейке — «частично · 3» одной строкой обычным размером (PP-17), полный текст — в подсказке.
  expect(cellOf("kit_arrival")).toHaveTextContent(/^частично · 3$/);
  expect(cellOf("kit_arrival").getAttribute("title")).toMatch(/^Набран частично · ждём 3\. Комплект КБ набран частично/);
  expect(cellOf("kit_arrival")).toHaveClass("zg-arrival-wait");
  expect(cellOf("kit_arrival")).not.toHaveClass("zg-late-text");
  expect(screen.getByRole("button", { name: "Комплект на складе · 708К.4: нет" })).toHaveTextContent("—");
  mounted.rerender(<PlanLoadSheet {...props} rows={[partial(true)]} />);
  expect(cellOf("kit_arrival")).toHaveClass("zg-late-text");
  expect(cellOf("kit_arrival")).toHaveAttribute("title",
    "Набран частично · ждём 3. Комплект КБ набран частично — часть позиций ещё в пути; по заявкам ещё ждём 3 поз. — приход 01.11.2026, срок прошёл");

  mounted.rerender(<PlanLoadSheet {...props} rows={[kitRow("Склад", "да", { state: "stock", open: 0, eta: null, overdue: false, picked_kbs: 0, kbs: 2 })]} />);
  expect(cellOf("kit_arrival")).toHaveTextContent(/^Склад$/);
  expect(cellOf("kit_arrival")).toHaveClass("zg-arrival-stock");
  expect(cellOf("kit_arrival")).toHaveAttribute("title", "Все комплектующие на складе, КБ ещё не набраны");

  mounted.rerender(<PlanLoadSheet {...props} rows={[kitRow("2026-12-29", "нет", { state: "waiting", open: 3, eta: "2026-12-29", overdue: false, picked_kbs: 1, kbs: 2 })]} />);
  expect(cellOf("kit_arrival")).toHaveTextContent("29.12");
  expect(cellOf("kit_arrival")).toHaveAttribute("title", "На складе 4 из 7 поз.; по заявкам ещё ждём 3 поз. — приход 29.12.2026; набрано КБ: 1 из 2");
  expect(screen.getByRole("button", { name: "Комплект на складе · 708К.4: нет" })).toHaveTextContent("—");
});

it("reaches the calendar from the keyboard: one Tab stop per row on today, arrows move, Enter opens the day mark (F18)", async () => {
  render(<PlanLoadSheet {...props} />);
  await settle();
  const days = Array.from(document.querySelectorAll<HTMLElement>('tr[data-project="708К.4"] td.zg-day'));
  expect(days.map((day) => day.tabIndex)).toEqual([0, -1, -1]);
  days[0].focus();
  fireEvent.keyDown(days[0], { key: "ArrowRight" });
  expect(document.activeElement).toBe(days[1]);
  fireEvent.keyDown(days[1], { key: "Enter" });
  expect(screen.getByLabelText("Отметка дня")).toBeInTheDocument();
  fireEvent.keyDown(window, { key: "Escape" });
  expect(document.activeElement).toBe(days[1]);
});

it("«Статус» holds the stage only while the ТК / КБ columns are shown; a hidden column puts a sign there when the mark needs attention", async () => {
  // Колонки отметок видны — в «Статусе» один этап.
  const mounted = render(<PlanLoadSheet {...props} rows={[{ ...row, tc_ready: false, kit_picked: true, kit_manual: "да" }]} />);
  await settle();
  expect(cellOf("status").textContent).toBe("В работе▾");
  expect(statusColumnWidth([{ stage: "В работе", blocker: null }])).toBe(statusColumnWidth([{ stage: "В работе", blocker: { type: "СТОП", text: "", since: "", who: "" } }]));
  mounted.unmount();

  // Человек скрыл обе колонки («По ширине экрана» выключено): «ТК» — нет, «КБ» — да вручную; готовое по фактам не шумит.
  window.localStorage.setItem(storageKey(), JSON.stringify({ order: [], hidden: ["tc_ready", "kit_picked"], autoFit: false }));
  const second = render(<PlanLoadSheet {...props} rows={[{ ...row, tc_ready: false, kit_picked: true, kit_manual: "да" }]} />);
  await settle();
  const signs = Array.from(cellOf("status").querySelectorAll<HTMLElement>(".zg-mark"));
  expect(signs.map((sign) => [sign.textContent, sign.title, sign.className])).toEqual([
    ["ТК", "Техкарта выдана: нет (колонка скрыта)", "zg-mark"],
    ["КБ", "Комплект набран: да — вручную (колонка скрыта)", "zg-mark on manual"],
  ]);
  fireEvent.click(screen.getByRole("button", { name: "Обозначения" }));
  expect(screen.getByRole("list", { name: "Обозначения" })).toHaveTextContent("ТККБнет или вручную");
  second.unmount();
  render(<PlanLoadSheet {...props} rows={[{ ...row, tc_ready: true, kit_picked: true }]} />);
  await settle();
  expect(cellOf("status").querySelectorAll(".zg-mark")).toHaveLength(0);
  expect(statusMarks({ tc_ready: true, kit_picked: false, kit_manual: null }, { tc: true, kit: true }).map((mark) => mark.label)).toEqual(["КБ"]);
  expect(statusMarks({ tc_ready: false }, { tc: false, kit: true })).toEqual([]);
});

it("keeps a manual «КБ: да» on screen at 16″ and at 27″ with «По ширине экрана» («Готовность к запуску» or a sign, never neither)", async () => {
  const manual = { ...row, stage: "Принято складом", tc_ready: true, tc_manual: "да" as const, kit_picked: true, kit_manual: "да" as const,
    sheet: { ...row.sheet, tc_ready: { value: "да", auto: "нет", manual: true }, kit_picked: { value: "да", auto: "нет", manual: true } } };
  for (const [sheet, day] of [[1022, 16], [2216, 24]]) {
    const width = vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(sheet);
    const rect = vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue({ width: day, height: 20, top: 0, left: 0, right: day, bottom: 20, x: 0, y: 0, toJSON: () => ({}) } as DOMRect);
    const mounted = render(<PlanLoadSheet {...props} rows={[manual]} />);
    await settle();
    const signs = Array.from(cellOf("status").querySelectorAll(".zg-mark")).map((sign) => sign.textContent);
    if (sheet === 1022) {
      expect(headers()).not.toContain("Готовность к запуску");
      expect(signs).toEqual(["ТК", "КБ"]);
    } else {
      expect(signs).toEqual([]);
      expect(Array.from(cellOf("launch").querySelectorAll(".zg-mark")).map((sign) => [sign.textContent, sign.className])).toEqual([
        ["ТК", "zg-mark on manual"], ["КБ", "zg-mark on manual"], ["Закуплено", "zg-mark"], ["Склад", "zg-mark"], ["Проверен", "zg-mark"], ["Тест", "zg-mark on manual"], ["План", "zg-mark"]]);
      // P7: ни одна показанная колонка не уезжает под соседей — меток «‹ N колонок» нет.
      expect(document.querySelectorAll("th.zg-col-head.zg-scroll")).toHaveLength(0);
    }
    mounted.unmount();
    width.mockRestore();
    rect.mockRestore();
  }
});

it("a blocker written just after midnight of the shop is dated by the shop day, not by UTC", async () => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-22T23:30:00Z") });      // 00:30 двадцать третьего в цехе
  try {
    const [written] = withWritten([row], { project: row.project, kind: "block", blocker: "СТОП", text: "Ждём" });
    const { container } = render(<PlanLoadSheet {...props} rows={[written]} />);
    await settle();
    expect(container.innerHTML).toContain("с 23.12.2026");
    expect(container.innerHTML).not.toContain("22.12.2026");
  } finally {
    vi.useRealTimers();
  }
});

it("shows the blocker as a sign in its own narrow column, the word and reason in the hint; hidden column puts the chip back in «Статус»", async () => {
  const held = { ...row, blocker: { type: "ОЖИД КОМПЛ", text: "Нет вилок DB-25", since: "2026-11-01T09:00:00", who: "Мастер" } };
  const mounted = render(<PlanLoadSheet {...props} rows={[held]} />);
  await settle();
  expect(headers().slice(0, 4)).toEqual(["Проект", "Заказчик", "Статус", "Блокер"]);
  const sign = within(cellOf("blocker")).getByRole("button", { name: "Блокер ОЖИД КОМПЛ: Нет вилок DB-25" });
  expect(sign).toHaveTextContent("К");
  expect(sign.querySelector(".zg-block")).toHaveAttribute("data-tone", "warning");
  // На планшете подсказки нет: нажатие открывает окошко со словом, причиной, кем и с какого числа; Esc — фокус обратно.
  fireEvent.click(sign);
  expect(sign).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByRole("dialog", { name: "Блокер проекта 708К.4" })).toHaveTextContent("ОЖИД КОМПЛНет вилок DB-25Мастер · с 01.11.2026");
  fireEvent.keyDown(document, { key: "Escape" });
  expect(screen.queryByRole("dialog", { name: "Блокер проекта 708К.4" })).toBeNull();
  expect(sign).toHaveFocus();
  fireEvent.click(sign);
  fireEvent.mouseDown(document.body);
  expect(screen.queryByRole("dialog", { name: "Блокер проекта 708К.4" })).toBeNull();
  expect(cellOf("blocker")).toHaveAttribute("title", "Блокер ОЖИД КОМПЛ: Нет вилок DB-25 · Мастер · с 01.11.2026");
  expect(cellOf("status").querySelectorAll(".status-chip")).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "Обозначения" }));
  expect(screen.getByRole("list", { name: "Обозначения" })).toHaveTextContent("■?Кблокер");
  mounted.unmount();

  window.localStorage.setItem(storageKey(), JSON.stringify({ order: [], hidden: ["blocker"], autoFit: false }));
  render(<PlanLoadSheet {...props} rows={[held]} />);
  await settle();
  expect(headers()).not.toContain("Блокер");
  expect(Array.from(cellOf("status").querySelectorAll(".status-chip")).map((chip) => chip.textContent)).toEqual(["В работе▾", "ОЖИД КОМПЛ"]);
  expect(blockerSign("СТОП")).toBe("■");
  expect(blockerSign("ОЖИД ИНФ")).toBe("?");
  expect(blockerSign("Новый вид")).toBe("!");
  expect(blockerSign("ХОЛД")).toBe("!");
});

it("a saved column order without «Блокер» gets it right after «Статус», the rest of the order kept", async () => {
  const saved = ["project", "deadline", "status", "ready", "customer", "in_plan", "customer_supplied", "zkp", "kit_arrival", "kit_present", "kit_checked", "tc_ready", "kit_picked", "test_sb", "days_left", "comment"];
  window.localStorage.setItem(storageKey(), JSON.stringify({ order: saved, hidden: [], autoFit: false }));
  render(<PlanLoadSheet {...props} />);
  await settle();
  expect(headers().slice(0, 6)).toEqual(["Проект", "Дедлайн", "Статус", "Блокер", "Готовность, %", "Заказчик"]);
  expect(headers()).toHaveLength(17);
});

it("names the customer without the legal form and quotes so companies differ from the first letters", async () => {
  expect(sheetCustomer("ООО «Радиоэлектронные системы»")).toBe("Радиоэлектронные системы");
  expect(sheetCustomer("Общество с ограниченной ответственностью «Научно-производственное предприятие Северный Прибор»")).toBe("НПП Северный Прибор");
  expect(sheetCustomer("АО «Завод «Вектор»")).toBe("«Завод «Вектор»");
  expect(sheetCustomer("АО «Научно-производственное предприятие «Прибор»")).toBe("«НПП «Прибор»");
  expect(sheetCustomer("ИП Серебряков А. В.")).toBe("Серебряков А. В.");
  expect(sheetCustomer("Контроллер")).toBe("Контроллер");
  expect(sheetCustomer("")).toBe("");
  expect(arrivalShort("Набран частично · ждём 12")).toBe("частично · 12");
  expect(arrivalShort("Набран частично · ждём 12", 5)).toBe("частично · 5");
  expect(arrivalShort("Склад")).toBe("Склад");
  // Без поля ответа число берётся из текста сервера: формулировка — константа KIT_ARRIVAL_PARTIAL в plan_sheet.py.
  // Текст сервера читается из самого plan_sheet.py (тесты идут под Node из frontend/), чтобы проверка шла по его формулировке.
  const fs = await import(/* @vite-ignore */ ["node", "fs"].join(":")) as { readFileSync: (path: string, encoding: string) => string };
  const node = globalThis as unknown as { process: { cwd: () => string } };
  const planSheetPy = fs.readFileSync(`${node.process.cwd()}/../backend/app/modules/production/plan_sheet.py`, "utf8");
  const template = planSheetPy.match(/^KIT_ARRIVAL_PARTIAL = "(.+)"$/m)?.[1];
  expect(template).toBe("Набран частично · ждём {open}");
  expect(arrivalShort(template!.replace("{open}", "7"))).toBe("частично · 7");
  // Совпавшие без формы имена разных компаний сохраняют короткую форму.
  const names = sheetCustomers(["ООО «Ромашка»", "АО «Ромашка»", "Открытое акционерное общество «Вектор»", "ООО «Техносвязь»"]);
  expect([...names.values()]).toEqual(["ООО «Ромашка»", "АО «Ромашка»", "Вектор", "Техносвязь"]);
});

// Ширины колонок по умолчанию на прод-подобных данных: этап «Принято складом» — самый длинный.
const longStage = [{ stage: "Принято складом", blocker: null }];
function visibleDays(available: number, dayWidth: number, coarse: boolean, minVisible: number) {
  const status = statusColumnWidth(longStage);
  const hidden = autoHiddenColumns(available, dayWidth, coarse, status, minVisible);
  const order = ["project", "customer", "status", "blocker", "reason", "ready", "launch", "in_plan", "customer_supplied", "zkp", "kit_arrival", "kit_present", "kit_checked", "tc_ready", "kit_picked", "test_sb", "deadline", "days_left", "comment"] as ColumnKey[];
  const layout = sheetLayout(hidden, order, coarse, status, available, dayWidth, undefined, hidden.includes("customer"));
  return { days: Math.floor((available - layout.frozenWidth) / dayWidth), layout };
}

it("on a laptop «Что решить» stays beside three weeks of calendar, on a tablet four weeks and «Блокер»; everything shown is frozen (P3)", () => {
  const laptop = visibleDays(1022, 16, false, MIN_VISIBLE_DAYS);
  expect(laptop.layout.columns.map((column) => column.key)).toEqual(["project", "status", "reason", "deadline"]);
  expect(laptop.days).toBeGreaterThanOrEqual(21);
  const wide = visibleDays(1192, 16, false, MIN_VISIBLE_DAYS);
  expect(wide.days).toBeGreaterThanOrEqual(28);
  const tablet = visibleDays(1328, 26, true, MIN_VISIBLE_DAYS_TOUCH);
  expect(tablet.days).toBeGreaterThanOrEqual(21);
  const portrait = visibleDays(952, 26, true, MIN_VISIBLE_DAYS_TOUCH);
  expect(portrait.layout.columns.map((column) => column.key)).toEqual(["project", "status", "blocker", "deadline"]);
  for (const { layout } of [laptop, wide, tablet, portrait]) expect(layout.frozenCount).toBe(layout.columns.length);
});

it("a project without a card opens the journal from № and customer, with the honest title (PP-03)", async () => {
  const onOpenProject = vi.fn();
  const onOpenJournal = vi.fn();
  const bare = { ...row, has_card: false } as ProductionPlanRow;
  render(<PlanLoadSheet {...props} rows={[bare]} onOpenProject={onOpenProject} onOpenJournal={onOpenJournal} />);
  await settle();
  const number = screen.getByRole("button", { name: "708К.4" });
  expect(number.title).toContain("Карточки проекта в ERP нет — открыть журнал");
  fireEvent.click(number);
  fireEvent.click(screen.getByRole("button", { name: "Заказчик" }));
  expect(onOpenJournal).toHaveBeenCalledTimes(2);
  expect(onOpenProject).not.toHaveBeenCalled();
});

it("draws overdue work on today's cell with the stage and dates in the title (PP-05)", async () => {
  const late = { ...row, calendar: { work: [], starts: {}, notes: {}, overdue: [{ task: "ЗД-5", stage: "Пайка", planned_start: "2026-10-28", planned_finish: "2026-10-30", days_late: 3 }] } } as ProductionPlanRow;
  render(<PlanLoadSheet {...props} rows={[late]} />);
  await settle();
  const mark = document.querySelector("td.zg-today .zg-overdue");
  expect(mark).not.toBeNull();
  const title = mark!.closest("td")!.getAttribute("title")!;
  expect(title).toContain("просрочено 3 дн");
  expect(title).toContain("Пайка");
  expect(title).toContain("28.10.2026");
});

it("a kit cell set from the manual «Комплект набран» mark shows the corner and the hint (PP-06)", async () => {
  const picked = { ...row, sheet: { ...row.sheet, kit_present: { value: "да", auto: "да", manual: false, source: "mark" } } } as ProductionPlanRow;
  render(<PlanLoadSheet {...props} rows={[picked]} />);
  await settle();
  expect(cellOf("kit_present").className).toContain("zg-manual");
  expect(cellOf("kit_present").title).toContain("по ручной отметке «Комплект набран»");
});

it("Enter in an unchanged comment only closes the window, nothing is written (PP-08)", async () => {
  const onMark = vi.fn(async () => {});
  render(<PlanLoadSheet {...props} onMark={onMark} />);
  await settle();
  fireEvent.click(cellOf("comment"));
  fireEvent.keyDown(screen.getByLabelText("Комментарий"), { key: "Enter" });
  await settle();
  expect(onMark).not.toHaveBeenCalled();
  expect(screen.queryByRole("dialog", { name: "Правка: 708К.4" })).toBeNull();
});

it("Esc with typed text asks before dropping it; «Вернуться» keeps the text (PP-09)", async () => {
  render(<PlanLoadSheet {...props} />);
  await settle();
  fireEvent.click(cellOf("comment"));
  fireEvent.change(screen.getByLabelText("Комментарий"), { target: { value: "новый текст" } });
  fireEvent.keyDown(window, { key: "Escape" });
  expect(screen.getByRole("alert")).toHaveTextContent("Закрыть без сохранения? Введённое пропадёт.");
  fireEvent.click(screen.getByRole("button", { name: "Вернуться" }));
  expect(screen.getByLabelText("Комментарий")).toHaveValue("новый текст");
  fireEvent.click(document.querySelector(".zg-scrim")!);
  fireEvent.click(screen.getByRole("button", { name: "Закрыть без сохранения" }));
  expect(screen.queryByRole("dialog", { name: "Правка: 708К.4" })).toBeNull();
});

it("Esc without changes closes at once (PP-09)", async () => {
  render(<PlanLoadSheet {...props} />);
  await settle();
  fireEvent.click(cellOf("comment"));
  fireEvent.keyDown(window, { key: "Escape" });
  expect(screen.queryByRole("dialog", { name: "Правка: 708К.4" })).toBeNull();
});

it("the day mark shows a counter and the hint instead of cutting silently (PP-10)", async () => {
  render(<PlanLoadSheet {...props} />);
  await settle();
  fireEvent.click(document.querySelector("tr[data-project=\"708К.4\"] td.zg-day")!);
  fireEvent.change(screen.getByLabelText("Отметка дня"), { target: { value: "Пайка разъём" } });
  expect(screen.getByText("12/16")).toBeInTheDocument();
  expect(screen.getByText(/Длинный текст — в «Комментарий»/)).toBeInTheDocument();
});

it("two saves from the window in the same tick write once (PP-01)", async () => {
  const gate = deferred<void>();
  const onMark = vi.fn(() => gate.promise);
  render(<PlanLoadSheet {...props} onMark={onMark} />);
  await settle();
  fireEvent.click(cellOf("comment"));
  fireEvent.change(screen.getByLabelText("Комментарий"), { target: { value: "новый" } });
  const save = screen.getByRole("button", { name: "Записать" });
  fireEvent.click(save);
  fireEvent.click(save);
  expect(onMark).toHaveBeenCalledTimes(1);
  gate.resolve();
  await settle();
});

it("with every column on, the frozen part stays within 55 % of the sheet and the calendar is reachable (PP-02)", () => {
  const all = ["project", "customer", "status", "ready", "in_plan", "customer_supplied", "zkp", "kit_arrival", "kit_present", "kit_checked", "tc_ready", "kit_picked", "test_sb", "deadline", "days_left", "comment"] as ColumnKey[];
  const layout = sheetLayout([], all, false, 150, 1192);
  expect(layout.columns.length).toBe(16);
  expect(layout.frozenWidth).toBeLessThanOrEqual(1192 * 0.55);
  expect(layout.frozenCount).toBeGreaterThanOrEqual(3);
  expect(layout.frozenCount).toBeLessThan(16);
  expect(1192 - layout.frozenWidth).toBeGreaterThan(24);
  expect(sheetLayout([], all, false, 150, 0).frozenCount).toBe(16);
});

it("counts the chosen columns scrolled under the frozen part and words them in Russian (marker at the frozen edge)", () => {
  const all = ["project", "customer", "status", "ready", "in_plan", "customer_supplied", "zkp", "kit_arrival", "kit_present", "kit_checked", "tc_ready", "kit_picked", "test_sb", "deadline", "days_left", "comment"] as ColumnKey[];
  const layout = sheetLayout([], all, false, 150, 1192);
  const hidden = layout.columns.length - layout.frozenCount;
  expect(columnsOutOfView(layout, 0)).toBe(0);
  expect(columnsOutOfView(layout, layout.width - layout.frozenWidth)).toBe(hidden);
  expect(columnsOutOfView(layout, layout.lefts[layout.frozenCount + 1] - layout.frozenWidth + 5)).toBe(2);
  expect([1, 2, 5, 8, 11, 21].map(columnsWord)).toEqual(["1 колонка", "2 колонки", "5 колонок", "8 колонок", "11 колонок", "21 колонка"]);
});

it("on a sheet too narrow for the core and seven calendar days only «Проект» stays frozen; the markers stay inside the sheet", () => {
  const all = ["project", "customer", "status", "ready", "in_plan", "customer_supplied", "zkp", "kit_arrival", "kit_present", "kit_checked", "tc_ready", "kit_picked", "test_sb", "deadline", "days_left", "comment"] as ColumnKey[];
  const narrow = sheetLayout([], all, false, 150, 420, 16);
  expect(narrow.frozenCount).toBe(1);
  expect(narrow.frozenWidth).toBe(80);
  // 7 days of 16 px = 112 px stay beside the frozen part.
  const roomy = sheetLayout([], all, false, 150, 1000, 16);
  expect(roomy.frozenCount).toBeGreaterThanOrEqual(3);
  expect(1000 - roomy.frozenWidth).toBeGreaterThanOrEqual(7 * 16);
  expect(hintsLeft(600, 420)).toBe(230);
  expect(hintsLeft(80, 420)).toBe(88);
  expect(hintsLeft(80, 100)).toBe(8);
  expect(hintsLeft(300, 0)).toBe(308);
});

it("«Вернуться» in the unsaved-text question puts the focus back into the field with the caret at the end", async () => {
  render(<PlanLoadSheet {...props} />);
  await settle();
  fireEvent.click(cellOf("comment"));
  const field = screen.getByLabelText("Комментарий") as HTMLTextAreaElement;
  fireEvent.change(field, { target: { value: "новый текст" } });
  fireEvent.keyDown(window, { key: "Escape" });
  const back = screen.getByRole("button", { name: "Вернуться" });
  back.focus();
  fireEvent.click(back);
  expect(document.activeElement).toBe(field);
  expect(field.selectionStart).toBe("новый текст".length);
  expect(field.selectionEnd).toBe("новый текст".length);
});

const markEvent = (field: string, value: string, who: string, occurred_at: string) => ({
  id: `${field}-${occurred_at}`, project: "708К.4", occurred_at, who, kind: "Отметка плана", blocker: "", text: "",
  deadline: null, item_index: "", field, value,
});
const flagRow = (cells: ProductionPlanRow["sheet"], events: ProductionPlanRow["events"] = []): ProductionPlanRow => ({ ...row, sheet: cells, events });
const choice = () => screen.getByRole("dialog", { name: "Правка: 708К.4" });

it("one click on a mark cell writes nothing: it opens «Да / Нет / Отмена», and only the choice writes (critique P1)", async () => {
  const onMark = vi.fn(async () => {});
  render(<PlanLoadSheet {...props} onMark={onMark} rows={[flagRow({ zkp: { value: "нет", auto: "нет", manual: false } })]} />);
  await settle();
  const flag = () => screen.getByRole("button", { name: "Закуплено · 708К.4: нет" });
  fireEvent.click(flag());
  expect(onMark).not.toHaveBeenCalled();
  expect(choice()).toHaveTextContent("Сейчас нет — расчёт ERP");
  expect(within(choice()).getByRole("button", { name: "Нет" })).toBeDisabled();
  expect(within(choice()).queryByRole("button", { name: "Убрать отметку" })).toBeNull();
  // Фокус — на «Отмена»: повторное нажатие ничего не пишет.
  expect(within(choice()).getByRole("button", { name: "Отмена" })).toHaveFocus();
  fireEvent.click(within(choice()).getByRole("button", { name: "Отмена" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(onMark).not.toHaveBeenCalled();
  expect(flag()).toHaveFocus();
  // Щелчок мимо и Esc — тоже без записи.
  fireEvent.click(flag());
  fireEvent.click(document.querySelector(".zg-scrim")!);
  fireEvent.click(flag());
  fireEvent.keyDown(window, { key: "Escape" });
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(onMark).not.toHaveBeenCalled();

  fireEvent.click(flag());
  fireEvent.click(within(choice()).getByRole("button", { name: "Да" }));
  await settle();
  expect(onMark).toHaveBeenCalledTimes(1);
  expect(onMark).toHaveBeenCalledWith({ project: "708К.4", field: "zkp", value: "да", text: "" }, true);
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("a manual mark says who and when and «Убрать отметку» restores the ERP fact (critique P1)", async () => {
  const onMark = vi.fn(async () => {});
  const events = [markEvent("kit_present", "да", "Петров П.", "2026-11-01T14:30:00+01:00"), markEvent("kit_present", "авто", "Сидоров С.", "2026-10-01T10:00:00+02:00")];
  render(<PlanLoadSheet {...props} onMark={onMark} rows={[flagRow({ kit_present: { value: "да", auto: "нет", manual: true } }, events)]} />);
  await settle();
  expect(cellOf("kit_present").title).toMatch(/^Отмечено вручную — Петров П\., .*01\.11.*Расчёт ERP: нет$/);
  fireEvent.click(screen.getByRole("button", { name: "Комплект на складе · 708К.4: да" }));
  expect(choice()).toHaveTextContent("Сейчас да — отмечено вручную");
  expect(choice()).toHaveTextContent("Петров П.");
  expect(choice()).toHaveTextContent("расчёт ERP: нет");
  fireEvent.click(within(choice()).getByRole("button", { name: "Убрать отметку" }));
  await settle();
  expect(onMark).toHaveBeenCalledWith({ project: "708К.4", field: "kit_present", value: "авто", text: "" }, true);
});

it("a cell filled by the ERP says so; a column the ERP does not compute says that; an old mark without its record still reads (critique P1)", async () => {
  const cells = { in_plan: { value: "да", auto: "да", manual: false }, kit_checked: { value: "нет", auto: "нет", manual: false }, test_sb: { value: "да", auto: "нет", manual: true } };
  // Ответ без `events` (старый сервер или кэш) — отметка читается, автор не выдуман.
  render(<PlanLoadSheet {...props} rows={[flagRow(cells, undefined as unknown as ProductionPlanRow["events"])]} />);
  await settle();
  expect(cellOf("in_plan").title).toBe("В плане — на проект назначены операции. Расчёт ERP: да");
  expect(cellOf("kit_checked").title).toBe("Комплект проверен — только ручная отметка, ERP это не считает");
  expect(cellOf("test_sb").title).toBe("Отмечено вручную. ERP это не считает");
  fireEvent.click(screen.getByRole("button", { name: "Тестовая сборка · 708К.4: да" }));
  expect(choice()).toHaveTextContent("Кто и когда — в истории проекта");
  expect(choice()).not.toHaveTextContent("расчёт ERP: нет");
});

it("without the right to edit a mark cell opens nothing (critique P1)", async () => {
  render(<PlanLoadSheet {...props} canEdit={false} />);
  await settle();
  const flag = screen.getByRole("button", { name: "Тестовая сборка · 708К.4: да" });
  expect(flag).toBeDisabled();
  fireEvent.click(flag);
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("the choice near the bottom edge opens above its cell, never over it (critique P1)", async () => {
  render(<PlanLoadSheet {...props} />);
  await settle();
  const flag = screen.getByRole("button", { name: "Тестовая сборка · 708К.4: да" });
  flag.getBoundingClientRect = () => ({ top: window.innerHeight - 40, bottom: window.innerHeight - 12, left: 20, right: 80, width: 60, height: 28, x: 20, y: 0, toJSON: () => ({}) });
  fireEvent.click(flag);
  expect(choice().style.bottom).toBe("42px");
  expect(choice().style.top).toBe("");
});

it("keeps the legend behind «?»: closed at first, opens on press, Esc closes it and returns focus (critique P8)", async () => {
  render(<PlanLoadSheet {...props} />);
  await settle();
  expect(screen.queryByRole("list", { name: "Обозначения" })).toBeNull();
  const help = screen.getByRole("button", { name: "Обозначения" });
  fireEvent.click(help);
  expect(help).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByRole("list", { name: "Обозначения" })).toHaveTextContent("срок до дедлайна");
  fireEvent.keyDown(document, { key: "Escape" });
  expect(screen.queryByRole("list", { name: "Обозначения" })).toBeNull();
  expect(help).toHaveFocus();
});

it("a refused write keeps the choice window open with the reason; the cell does not change (critique P1)", async () => {
  const onMark = vi.fn(async () => { throw new Error("Нет права на отметку плана."); });
  render(<PlanLoadSheet {...props} onMark={onMark} rows={[flagRow({ zkp: { value: "нет", auto: "нет", manual: false } })]} />);
  await settle();
  fireEvent.click(screen.getByRole("button", { name: "Закуплено · 708К.4: нет" }));
  fireEvent.click(within(choice()).getByRole("button", { name: "Да" }));
  await settle();
  expect(within(choice()).getByRole("alert")).toHaveTextContent("Нет права на отметку плана.");
  expect(onMark).toHaveBeenCalledTimes(1);
  expect(screen.getByRole("button", { name: "Закуплено · 708К.4: нет" })).toHaveTextContent("—");
  expect(cellOf("zkp")).not.toHaveClass("zg-manual");
});

it("a row without the sheet cell claims no ERP value, in the hint and in the window (old answer)", async () => {
  const onMark = vi.fn(async () => {});
  render(<PlanLoadSheet {...props} onMark={onMark} rows={[{ ...row, sheet: undefined }]} />);
  await settle();
  expect(cellOf("zkp").title).not.toContain("Расчёт ERP");
  expect(cellOf("zkp").title).toContain("Закуплено");
  fireEvent.click(screen.getByRole("button", { name: "Закуплено · 708К.4: нет" }));
  expect(choice()).toHaveTextContent("Сейчас нет — расчёт не получен");
  expect(within(choice()).queryByRole("button", { name: "Убрать отметку" })).toBeNull();
  fireEvent.click(within(choice()).getByRole("button", { name: "Да" }));
  await settle();
  expect(onMark).toHaveBeenCalledTimes(1);
  expect(onMark).toHaveBeenCalledWith({ project: "708К.4", field: "zkp", value: "да", text: "" }, true);
});

it("the second click of a double click lands on the dimmer: the window closes, nothing is written (critique P1)", async () => {
  const onMark = vi.fn(async () => {});
  render(<PlanLoadSheet {...props} onMark={onMark} />);
  await settle();
  fireEvent.click(screen.getByRole("button", { name: "Тестовая сборка · 708К.4: да" }), { detail: 1 });
  fireEvent.click(document.querySelector(".zg-scrim")!, { detail: 2 });
  await settle();
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(onMark).not.toHaveBeenCalled();
});

it("Tab and Shift+Tab stay inside the choice window (critique P1)", async () => {
  render(<PlanLoadSheet {...props} />);
  await settle();
  fireEvent.click(screen.getByRole("button", { name: "Тестовая сборка · 708К.4: да" }));
  const cancel = within(choice()).getByRole("button", { name: "Отмена" });
  const cross = within(choice()).getByRole("button", { name: "Закрыть" });
  expect(choice()).toHaveAttribute("aria-modal", "true");
  expect(cancel).toHaveFocus();
  // Последняя кнопка: Tab уходит на первую, а не на страницу под затемнением.
  expect(fireEvent.keyDown(cancel, { key: "Tab" })).toBe(false);
  expect(cross).toHaveFocus();
  expect(fireEvent.keyDown(cross, { key: "Tab", shiftKey: true })).toBe(false);
  expect(cancel).toHaveFocus();
  // Внутри окна Tab работает как обычно.
  const no = within(choice()).getByRole("button", { name: "Нет" });
  no.focus();
  expect(fireEvent.keyDown(no, { key: "Tab" })).toBe(true);
  // Фокус ушёл из окна (щелчок по его тексту) — следующий Tab возвращает внутрь.
  no.blur();
  expect(fireEvent.keyDown(document.body, { key: "Tab" })).toBe(false);
  expect(cross).toHaveFocus();
});

it("returns focus to the same project and column when the write moved the row to another group", async () => {
  const start = flagRow({ zkp: { value: "нет", auto: "нет", manual: false } });
  function Harness() {
    const [rows, setRows] = useState([start]);
    const onMark = async () => { setRows([{ ...start, stage: "Новый", sheet: { zkp: { value: "да", auto: "нет", manual: true } } }]); };
    return <PlanLoadSheet {...props} stages={["Новый", "В работе", "Отгружено"]} rows={rows} onMark={onMark} />;
  }
  render(<Harness />);
  await settle();
  const before = screen.getByRole("button", { name: "Закуплено · 708К.4: нет" });
  fireEvent.click(before);
  fireEvent.click(within(choice()).getByRole("button", { name: "Да" }));
  await settle();
  const after = screen.getByRole("button", { name: "Закуплено · 708К.4: да" });
  expect(before.isConnected).toBe(false);
  expect(screen.getByText("Новый · 1")).toBeInTheDocument();
  expect(after).toHaveFocus();
});

it("a second deadline write before the re-read keeps the row in its place; «Отменён» stays in place too (review #1608)", () => {
  const rows = [1, 5, 9].map((days) => ({ ...row, project: `70${days}К.1`, days_left: days, work_days_left: days }));
  const write = { project: "705К.1", kind: "deadline", deadline: "2027-01-01" };
  const twice = withWritten(withWritten(rows, write), { ...write, deadline: "2027-02-01" });
  const order = (list: ProductionPlanRow[]) => groupSheetRows(list, ["В работе"]).flatMap((group) => group.rows.map((item) => item.project));
  expect(order(twice)).toEqual(["701К.1", "705К.1", "709К.1"]);
  const cancelled = withWritten(rows, { project: "705К.1", kind: "status", value: "Отменён" });
  expect(order(cancelled)).toEqual(order(rows));
  expect(cancelled[1].sheet?.status?.value).toBe("Отменён");
  expect(statusKeys("705К.1")).toContain("705К.1|status");
});

it("an answer for one project's window does not close the window opened after it (review #1608)", async () => {
  const gate = deferred<void>();
  const onMark = vi.fn(() => gate.promise);
  const other = { ...row, project: "709К.1" };
  render(<PlanLoadSheet {...props} onMark={onMark} rows={[row, other]} />);
  await settle();
  fireEvent.click(screen.getByRole("button", { name: "Закуплено · 708К.4: нет" }));
  fireEvent.click(within(choice()).getByRole("button", { name: "Да" }));
  fireEvent.click(within(choice()).getByRole("button", { name: "Отмена" }));
  fireEvent.click(screen.getByRole("button", { name: "Закуплено · 709К.1: нет" }));
  const second = screen.getByRole("dialog", { name: "Правка: 709К.1" });
  gate.resolve();
  await settle();
  expect(second).toBeInTheDocument();
  expect(within(second).getByRole("button", { name: "Отмена" })).toHaveFocus();
});

// ── Критика 22.12 (L4) ──
it("all marks of a project open in one window from «Готовность к запуску»; only an explicit choice writes (P7, P1)", async () => {
  const onMark = vi.fn(async () => {});
  const marked = { ...row, sheet: { ...row.sheet, tc_ready: { value: "нет", auto: "нет", manual: false }, zkp: { value: "да", auto: "нет", manual: true } } };
  render(<PlanLoadSheet {...props} rows={[marked]} onMark={onMark} />);
  await settle();
  const button = screen.getByRole("button", { name: "Готовность к запуску · 708К.4: нет: техкарта выдана, комплект набран, комплект на складе, комплект проверен, в плане" });
  fireEvent.click(button);
  const card = screen.getByRole("dialog", { name: "Правка: 708К.4" });
  expect(within(card).getAllByRole("group").map((item) => item.getAttribute("aria-label"))).toEqual([
    "Техкарта выдана: нет", "Комплект набран: нет", "Закуплено: да", "Комплект на складе: нет", "Комплект проверен: нет", "Тестовая сборка: да", "В плане: нет"]);
  expect(onMark).not.toHaveBeenCalled();
  const done = within(card).getByRole("button", { name: "Готово" });
  expect(done).toHaveFocus();
  // Несколько отметок подряд: окно остаётся, фокус — на «Готово», а не на следующей кнопке записи.
  fireEvent.click(within(card).getByRole("button", { name: "Закуплено: убрать отметку" }));
  await settle();
  expect(onMark).toHaveBeenCalledExactlyOnceWith({ project: "708К.4", field: "zkp", value: "авто", text: "" }, true);
  expect(done).toHaveFocus();
  fireEvent.click(within(card).getByRole("button", { name: "Комплект набран: да" }));
  await settle();
  expect(onMark).toHaveBeenLastCalledWith({ project: "708К.4", field: "kit_picked", value: "да", text: "" }, true);
  fireEvent.click(done);
  expect(screen.queryByRole("dialog", { name: "Правка: 708К.4" })).toBeNull();
  expect(button).toHaveFocus();
});

it("colour means planned work or lateness only: no work — no project colour, work past the deadline is red (P6)", async () => {
  const work = { ...row, calendar: { work: ["2026-11-02", "2026-11-04"], starts: {}, notes: {} } };
  render(<PlanLoadSheet {...props} rows={[work, { ...row, project: "709К.1" }]} />);
  await settle();
  const line = (project: string) => document.querySelector<HTMLElement>(`tr[data-project="${project}"]`)!;
  expect(line("708К.4")).toHaveClass("zg-has-work");
  expect(line("709К.1")).not.toHaveClass("zg-has-work");
  const days = Array.from(line("708К.4").querySelectorAll("td.zg-day"));
  expect(days.map((day) => day.classList.contains("zg-work-late"))).toEqual([false, false, true]);
  expect(days[2].getAttribute("title")).toContain("плановые работы позже дедлайна");
});

it("a chosen exception shows its rows even in a collapsed stage and puts the reason beside the number on a narrow sheet (P3)", async () => {
  window.localStorage.setItem("erp-zg-collapsed", JSON.stringify(["В работе"]));
  const width = vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(326);
  const rect = vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue({ width: 26, height: 20, top: 0, left: 0, right: 26, bottom: 20, x: 0, y: 0, toJSON: () => ({}) } as DOMRect);
  const late = { ...row, deadline: "2026-10-30", days_left: -3, work_days_left: -1 };
  render(<PlanLoadSheet {...props} rows={[late, { ...row, project: "709К.1", deadline: "2026-11-30" }]} picked="overdue" />);
  await settle();
  expect(Array.from(document.querySelectorAll("tr[data-project]")).map((line) => line.getAttribute("data-project"))).toEqual(["708К.4"]);
  expect(headers().slice(0, 2)).toEqual(["Проект, заказчик", "Что решить"]);
  width.mockRestore();
  rect.mockRestore();
});

it("without the right to edit the reason stays, the buttons that write do not", async () => {
  render(<PlanLoadSheet {...props} canEdit={false} rows={[{ ...row, deadline: null }]} />);
  await settle();
  expect(cellOf("reason").textContent).toBe("Срока нет");
  expect(within(cellOf("reason")).queryByRole("button")).toBeNull();
  expect(cellOf("launch").querySelector("button") === null || (cellOf("launch").querySelector("button") as HTMLButtonElement).disabled).toBe(true);
});

it("a chosen exception stays readable at every width: beside the calendar on a laptop and a tablet, right after the number on a phone (P3)", async () => {
  const late = { ...row, deadline: "2026-10-30", days_left: -3, work_days_left: -1 };
  for (const [sheet, day, order] of [[1022, 16, ["Проект, заказчик", "Статус", "Что решить", "Дедлайн"]], [952, 26, ["Проект, заказчик", "Статус", "Что решить", "Дедлайн"]], [326, 26, ["Проект, заказчик", "Что решить", "Статус", "Дедлайн"]]] as const) {
    const width = vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(sheet);
    const rect = vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue({ width: day, height: 20, top: 0, left: 0, right: day, bottom: 20, x: 0, y: 0, toJSON: () => ({}) } as DOMRect);
    const mounted = render(<PlanLoadSheet {...props} rows={[late]} picked="overdue" />);
    await settle();
    expect(headers().slice(0, 4)).toEqual([...order]);
    mounted.unmount();
    width.mockRestore();
    rect.mockRestore();
  }
});

it("at 27″ every column the owner defined is on screen: its own column or a sign named exactly so (owner 04.10)", async () => {
  const width = vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(2216);
  const rect = vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue({ width: 24, height: 20, top: 0, left: 0, right: 24, bottom: 20, x: 0, y: 0, toJSON: () => ({}) } as DOMRect);
  render(<PlanLoadSheet {...props} rows={[{ ...row, stage: "Готово к отгрузке" }]} />);
  await settle();
  const signs = Array.from(cellOf("launch").querySelectorAll<HTMLElement>(".zg-mark")).map((sign) => sign.title.split(": ")[0]);
  const OWNER = ["В плане", "Давальческое", "Закуплено", "Приход комплектующих", "Комплект на складе", "Комплект проверен", "Техкарта выдана", "Комплект набран", "Тестовая сборка", "Блокер", "Готовность, %", "Дедлайн"];
  expect(OWNER.filter((name) => !headers().includes(name) && !signs.includes(name))).toEqual([]);
  // «Колонки» называет каждую её именем, даже когда она знаком.
  const names = Array.from(document.body.querySelectorAll("li[data-column]"));
  expect(names).toHaveLength(0);
  const menu = chooser();
  for (const name of OWNER) expect(menu.getAllByRole("checkbox").some((box) => box.parentElement?.textContent?.split(" · ")[0].trim() === name)).toBe(true);
  width.mockRestore();
  rect.mockRestore();
});

it("on a laptop the customer stands under the number and leads to the same card; a saved column set is left as it was (P3)", async () => {
  const width = vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(1022);
  const rect = vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue({ width: 16, height: 20, top: 0, left: 0, right: 16, bottom: 20, x: 0, y: 0, toJSON: () => ({}) } as DOMRect);
  const onOpenProject = vi.fn();
  const long = { ...row, customer: "ООО «Радиоэлектронные системы»" };
  const auto = render(<PlanLoadSheet {...props} rows={[long]} onOpenProject={onOpenProject} />);
  await settle();
  expect(cellOf("project").querySelector(".zg-under")?.textContent).toBe("Радиоэлектронные системы");
  expect(cellOf("project").querySelector("button")!.title).toContain("ООО «Радиоэлектронные системы»");
  fireEvent.click(cellOf("project").querySelector("button")!);
  expect(onOpenProject).toHaveBeenCalledTimes(1);
  auto.unmount();
  // Свой набор без «Заказчика»: колонки нет — и под номер она сама не встаёт.
  const order = ["project", "customer", "status", "blocker", "ready", "in_plan", "customer_supplied", "zkp", "kit_arrival", "kit_present", "kit_checked", "tc_ready", "kit_picked", "test_sb", "deadline", "days_left", "comment"];
  window.localStorage.setItem(storageKey(), JSON.stringify({ order, hidden: ["customer", "comment"], autoFit: false }));
  render(<PlanLoadSheet {...props} rows={[long]} />);
  await settle();
  expect(headers()).toEqual(["Проект", "Статус", "Блокер", "Готовность, %", "В плане", "Давальческое", "Закуплено", "Приход комплектующих", "Комплект на складе", "Комплект проверен", "Техкарта выдана", "Комплект набран", "Тестовая сборка", "Дедлайн", "Рабочих дней до дедлайна"]);
  expect(cellOf("project").querySelector(".zg-under")).toBeNull();
  width.mockRestore();
  rect.mockRestore();
});

// ── Ревью #1640 ──
it("a read-only sheet has no handlers: a click on any cell or day opens nothing and writes nothing (review #1640)", async () => {
  const onMark = vi.fn(); const onDeadline = vi.fn();
  const full = { ...row, deadline: null, blocker: { type: "СТОП", text: "оплата", since: "2026-11-01T09:00:00", who: "Мастер" }, sheet: { ...row.sheet, ready: { value: "50", auto: "50", manual: false }, kit_arrival: { value: "2026-11-05", auto: "2026-11-05", manual: false } } };
  render(<PlanLoadSheet {...props} canEdit={false} rows={[full]} onMark={onMark} onDeadline={onDeadline} />);
  await settle();
  for (const cell of Array.from(document.querySelectorAll<HTMLElement>("tr[data-project] > td"))) {
    fireEvent.click(cell);
    fireEvent.keyDown(cell, { key: "Enter" });
    expect(screen.queryByRole("dialog", { name: /^Правка/ })).toBeNull();
  }
  expect(document.querySelectorAll("tr[data-project] > td[tabindex]")).toHaveLength(0);
  expect(onMark).not.toHaveBeenCalled();
  expect(onDeadline).not.toHaveBeenCalled();
});

it("a deadline today is not overdue: no reason in the row, not in the filter (review #1640)", async () => {
  const onTime = { ...row, project: "709К.1", deadline: "2026-11-02", days_left: 0, work_days_left: 0 };
  const passed = { ...row, project: "710К.1", deadline: "2026-11-01", days_left: -1, work_days_left: 0 };
  const mounted = render(<PlanLoadSheet {...props} rows={[onTime, passed]} />);
  await settle();
  const reason = (project: string) => document.querySelector(`tr[data-project="${project}"] td.zg-col-reason`)!;
  expect(reason("709К.1").textContent).toBe("—");
  // Срок прошёл в выходной: рабочих дней ноль, поэтому названа дата.
  expect(reason("710К.1").querySelector(".zg-why-text")?.textContent).toBe("Срок прошёл 01.11");
  mounted.rerender(<PlanLoadSheet {...props} rows={[onTime, passed]} picked="overdue" />);
  expect(Array.from(document.querySelectorAll("tr[data-project]")).map((line) => line.getAttribute("data-project"))).toEqual(["710К.1"]);
});

it("shipped and closed projects have nothing to decide (review #1640)", async () => {
  const past = { ...row, deadline: "2026-10-01", days_left: -30, work_days_left: -20 };
  render(<PlanLoadSheet {...props} rows={[{ ...past, project: "711К.1", stage: "Отгружено" }, { ...past, project: "712К.1", terminal: true, stage: "Отменён" }]} />);
  await settle();
  fireEvent.click(screen.getByLabelText("Показать отгруженные · 1"));
  fireEvent.click(screen.getByRole("button", { name: "Отгружено · 1" }));
  fireEvent.click(screen.getByLabelText("Закрытые проекты · 1"));
  const cells = Array.from(document.querySelectorAll<HTMLElement>("tr[data-project] td.zg-col-reason"));
  expect(cells.map((cell) => [cell.textContent, cell.querySelector("button")])).toEqual([["—", null], ["—", null]]);
});

it("«Снять блокер…» works from its own window even when «Статус» is hidden; the reason goes with it (review #1640)", async () => {
  window.localStorage.setItem(storageKey(), JSON.stringify({ order: ["project", "reason", "launch", "customer", "status"], hidden: ["status", "blocker"], autoFit: false }));
  const sent = vi.spyOn(planStatusApi, "setStatus").mockRejectedValueOnce(new Error("Нет связи с ERP")).mockResolvedValue(null);
  const onStatusChanged = vi.fn(); const release = vi.fn();
  const held = { ...row, deadline: "2026-11-20", blocker: { type: "ОЖИД ИНФ", text: "ждём чертёж", since: "2026-11-01T09:00:00", who: "Мастер" } };
  render(<PlanLoadSheet {...props} rows={[held]} onStatusChanged={onStatusChanged} onStatusWriting={() => release} />);
  await settle();
  expect(document.querySelector(".proj-status-btn")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Снять блокер… · 708К.4" }));
  const card = screen.getByRole("dialog", { name: "Правка: 708К.4" });
  expect(card).toHaveTextContent("ОЖИД ИНФ: ждём чертёж");
  expect(card).toHaveTextContent("Мастер · с 01.11.2026");
  expect(within(card).getByRole("button", { name: "Отмена" })).toHaveFocus();
  expect(sent).not.toHaveBeenCalled();
  fireEvent.change(within(card).getByLabelText("Почему снимаем блокер"), { target: { value: "чертёж получен" } });
  // Отказ — в самом окне, набранное на месте.
  fireEvent.click(within(card).getByRole("button", { name: "Снять ОЖИД ИНФ" }));
  await settle();
  expect(within(card).getByRole("alert")).toHaveTextContent("Нет связи с ERP");
  expect(onStatusChanged).not.toHaveBeenCalled();
  fireEvent.click(within(card).getByRole("button", { name: "Снять ОЖИД ИНФ" }));
  await settle();
  expect(sent).toHaveBeenLastCalledWith("708К.4", { action: "unblock", text: "чертёж получен" });
  expect(onStatusChanged).toHaveBeenCalledExactlyOnceWith("708К.4", { project: "708К.4", kind: "unblock" });
  expect(release).toHaveBeenCalledTimes(2);
  expect(screen.queryByRole("dialog", { name: "Правка: 708К.4" })).toBeNull();
});

it("a window with writing buttons never covers its own cell and always fits the screen, whatever its real height (review #1640)", () => {
  const widths = { launch: 490, blocker: 290, zkp: 290, deadline: 290 } as const;
  for (const view of [{ width: 1366, height: 768 }, { width: 1024, height: 1366 }, { width: 390, height: 844 }]) {
    // Настоящая высота: короткое окно, как задумано, и причина блокера в 5000 знаков или отметки с кнопками под палец.
    for (const real of [180, 410, 620, 3000]) for (const [field, wide] of Object.entries(widths)) for (let top = 40; top < view.height - 30; top += 20) for (const left of [8, 120, 292, 600, 860].filter((x) => x + 60 < view.width)) {
      const width = Math.min(wide, view.width - 16);
      const rect = { top, bottom: top + 28, left, right: Math.min(left + 324, view.width - 8) };
      const place = popoverPlace(rect, field, view);
      const tall = Math.min(real, place.maxHeight);
      const box = { top: place.top ?? view.height - place.bottom! - tall, left: place.left };
      const over = box.top < rect.bottom && box.top + tall > rect.top && box.left < rect.right && box.left + width > rect.left;
      expect([field, view.width, real, top, left, over]).toEqual([field, view.width, real, top, left, false]);
      expect(box.top).toBeGreaterThanOrEqual(0);
      expect(box.top + tall).toBeLessThanOrEqual(view.height);
      expect(box.left + width).toBeLessThanOrEqual(view.width);
      // Места хватает хотя бы на шапку, одну строку и кнопки.
      expect(place.maxHeight).toBeGreaterThanOrEqual(200);
    }
  }
});

it("the undo key keeps its place when there is no mark: «Да» and «Нет» stay where they were pressed (review #1640)", async () => {
  const state = (manual: boolean) => ({ ...row, sheet: { ...row.sheet, zkp: { value: manual ? "да" : "нет", auto: "нет", manual } } });
  const mounted = render(<PlanLoadSheet {...props} rows={[state(false)]} onMark={vi.fn(async () => {})} />);
  await settle();
  fireEvent.click(cellOf("launch").querySelector("button")!);
  const line = () => screen.getByRole("dialog", { name: "Правка: 708К.4" }).querySelector("[aria-label^='Закуплено:']")!;
  const keys = () => Array.from(line().querySelectorAll("button"));
  const before = keys();
  // Кнопки «Убрать отметку» для чтения с экрана нет, а место под неё — той же ширины — есть.
  expect(before.map((key) => key.textContent)).toEqual(["Да", "Нет", "Убрать отметку"]);
  expect(before[2]).toHaveClass("zg-launch-none");
  expect(before[2]).toBeDisabled();
  expect(within(line() as HTMLElement).queryByRole("button", { name: "Закуплено: убрать отметку" })).toBeNull();
  fireEvent.click(before[0]);
  await settle();
  mounted.rerender(<PlanLoadSheet {...props} rows={[state(true)]} />);
  // Те же три кнопки на тех же местах: проявилась третья, ни одна не добавилась.
  expect(keys()).toEqual(before);
  expect(before[2]).not.toHaveClass("zg-launch-none");
  expect(before[2]).toBeEnabled();
  // Второй щелчок по «Да»: кнопка уже выбрана и погашена.
  expect(before[0]).toBeDisabled();
});

it("a refused mark is told beside «Готово», not above the list: the keys do not move (review #1640)", async () => {
  render(<PlanLoadSheet {...props} rows={[row]} onMark={vi.fn(async () => { throw new Error("Нет связи с ERP"); })} />);
  await settle();
  fireEvent.click(cellOf("launch").querySelector("button")!);
  const card = screen.getByRole("dialog", { name: "Правка: 708К.4" });
  fireEvent.click(within(card).getByRole("button", { name: "Закуплено: да" }));
  await settle();
  const alert = within(card).getByRole("alert");
  expect(alert).toHaveTextContent("Нет связи с ERP");
  expect(alert.parentElement).toHaveClass("zg-pop-acts");
});

it("a sign filled from the manual «Комплект набран» keeps the corner it has as a column (review #1640)", async () => {
  const picked = { value: "да", auto: "да", manual: false, source: "mark" };
  render(<PlanLoadSheet {...props} rows={[{ ...row, sheet: { ...row.sheet, kit_present: picked, zkp: picked } }]} />);
  await settle();
  const signs = Array.from(cellOf("launch").querySelectorAll<HTMLElement>(".zg-mark.manual")).map((sign) => sign.title);
  expect(signs).toEqual(["Закуплено: да — по ручной отметке «Комплект набран»", "Комплект на складе: да — по ручной отметке «Комплект набран»", "Тестовая сборка: да — вручную"]);
});

it("changing «Колонки» while a filter is on does not save «Что решить» for ever (review #1640)", async () => {
  window.localStorage.setItem(storageKey(), JSON.stringify({ order: [], hidden: ["comment"], autoFit: false }));
  const mounted = render(<PlanLoadSheet {...props} rows={[{ ...row, deadline: null }]} picked="nodate" />);
  await settle();
  expect(headers()).toContain("Что решить");
  fireEvent.click(chooser().getByLabelText("Приход комплектующих"));
  const saved = JSON.parse(window.localStorage.getItem(storageKey())!);
  expect(saved.hidden).toEqual(expect.arrayContaining(["comment", "kit_arrival", "reason", "launch"]));
  mounted.rerender(<PlanLoadSheet {...props} rows={[{ ...row, deadline: null }]} picked={null} />);
  expect(headers()).not.toContain("Что решить");
});

it("a finished project past its deadline says «Готово, не отгружено» calmly and offers no «Перенести срок» (review #1640)", async () => {
  const past = { ...row, deadline: "2026-10-01", days_left: -32, work_days_left: -23 };
  const made = [["711К.1", "Готово"], ["712К.1", "Принято складом"], ["713К.1", "Упаковано"]];
  const rows = [...made.map(([project, stage]) => ({ ...past, project, stage })), { ...past, project: "714К.1", stage: "В работе" }];
  const stages = ["В работе", "Готово", "Принято складом", "Упаковано", "Отгружено"];
  const mounted = render(<PlanLoadSheet {...props} stages={stages} rows={rows} />);
  await settle();
  const line = (project: string) => document.querySelector<HTMLElement>(`tr[data-project="${project}"]`)!;
  for (const [project] of made) {
    const text = line(project).querySelector<HTMLElement>(".zg-why-text")!;
    expect([text.textContent, text.dataset.tone]).toEqual(["Готово, не отгружено · срок прошёл 23 раб. дня", "warning"]);
    expect(line(project).querySelector(".zg-col-reason button")).toBeNull();
  }
  expect(line("714К.1").querySelector(".zg-why-text")?.textContent).toBe("Срок прошёл: 23 раб. дня");
  expect(within(line("714К.1")).getByRole("button", { name: "Перенести срок · 714К.1" })).toBeInTheDocument();
  // Сам дедлайн правится, как и раньше.
  fireEvent.click(line("712К.1").querySelector(".zg-col-deadline")!);
  expect(screen.getByRole("dialog", { name: "Правка: 712К.1" })).toHaveTextContent("Дедлайн");
  fireEvent.keyDown(window, { key: "Escape" });
  // Отбор «Просрочено» показывает и их: главная считает такие проекты в «Сроки горят».
  mounted.rerender(<PlanLoadSheet {...props} stages={stages} rows={rows} picked="overdue" />);
  expect(document.querySelectorAll("tr[data-project]")).toHaveLength(4);
});
