import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { PageWindow, SCAN_PAUSE_MS, SCAN_TAIL_MS } from "./PageWindow";
import { RowActionMenu } from "./RowActionMenu";
import { CardMenu } from "./IntakeBoardView";
import { RowActions } from "./ProcurementRowMenu";
import { InstrumentCard } from "./InstrumentCard";
import { FulfillmentPage } from "./FulfillmentPage";
import { KitTable } from "./FulfillmentKitTable";
import { forgetLotPrints } from "./FulfillmentLotPrint";
import type { FulfillmentFound, FulfillmentLine, FulfillmentRequest, Principal, ProductionInstrument } from "./api";

/* Меню «⋯» открыто, а сканер печатает код и Enter: ни один пункт не нажимается (владелец склада, 24.12.2026). */

/* Нажатия, как у сканера и человека: Enter и пробел нажимают кнопку в фокусе, если их не отменили. */
function press(key: string) {
  const at = document.activeElement as HTMLElement;
  const down = fireEvent.keyDown(at, { key });
  if (down && at instanceof HTMLInputElement && key.length === 1) fireEvent.change(at, { target: { value: at.value + key } });
  if (down && key === "Enter") {
    if (at instanceof HTMLButtonElement) fireEvent.click(at);
    else if (at instanceof HTMLInputElement && at.form) fireEvent.submit(at.form);
  }
  const up = fireEvent.keyUp(document.activeElement ?? at, { key });
  if (down && up && key === " " && at instanceof HTMLButtonElement) fireEvent.click(at);
}
const CODE = "FRX.26 0000012";
const scan = (suffix = "Enter", code = CODE) => { for (const key of code) press(key); press(suffix); };
/** Код для набора: поле набора принимает ГРН без пробела. */
const GRN = "FRX.26.0000099";
const inWindow = (children: React.ReactNode, field: (value: string) => void = () => {}) => render(<PageWindow label="Окно" close={() => {}}>
  <form onSubmit={(event) => { event.preventDefault(); field((event.currentTarget.elements[0] as HTMLInputElement).value); }}>
    <input data-kit-scan="" aria-label="Скан" /></form>{children}</PageWindow>);
const open = async (name: string | RegExp) => {
  const button = await screen.findByRole("button", { name });
  await waitFor(() => expect(button).toBeEnabled());
  fireEvent.click(button);
  await waitFor(() => expect(document.activeElement).toHaveAttribute("role", "menuitem"));
};
const closed = () => expect(screen.queryByRole("menu")).not.toBeInTheDocument();

afterEach(() => { vi.useRealTimers(); cleanup(); forgetLotPrints(); vi.restoreAllMocks(); vi.unstubAllGlobals(); window.localStorage.clear(); window.history.replaceState({}, "", "/"); });

const menus = [
  ["RowActionMenu", (run: () => void) => <RowActionMenu label="Ещё" items={[{ label: "Удалить", run }, { label: "Снять", run }]} />],
  ["CardMenu", (run: () => void) => <CardMenu label="Ещё" items={[{ label: "Удалить", run }, { label: "Снять", run }]} />],
] as const;

it.each(menus)("%s: a scan activates nothing, closes the menu and goes to the scan field", async (_name, menu) => {
  const run = vi.fn();
  const field = vi.fn();
  inWindow(menu(run), field);
  for (const suffix of ["Enter", "Tab"]) {
    await open(/Ещё/);
    scan(suffix);
    closed();
    await waitFor(() => expect(field).toHaveBeenLastCalledWith(CODE));
    expect(document.activeElement).toBe(screen.getByRole("textbox", { name: "Скан" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Скан" }), { target: { value: "" } });
  }
  expect(run).not.toHaveBeenCalled();
});

it.each(menus)("%s: a scan with the «⋯» button focused does not open the menu; Enter and space by hand still press", async (_name, menu) => {
  const run = vi.fn();
  inWindow(menu(run));
  screen.getByRole("button", { name: /Ещё/ }).focus();
  scan();
  closed();
  await new Promise((resolve) => setTimeout(resolve, SCAN_TAIL_MS + 1));  // хвост скана прошёл
  await open(/Ещё/);
  press("Enter");
  expect(run).toHaveBeenCalledTimes(1);
  await open(/Ещё/);
  press(" ");
  expect(run).toHaveBeenCalledTimes(2);
});

it("a page without a window: nothing is pressed and the focus leaves the menu", async () => {
  const run = vi.fn();
  render(<RowActionMenu label="Ещё" items={[{ label: "Удалить", run }]} />);
  await open("Ещё");
  scan();
  press("Enter");
  closed();
  expect(document.activeElement).toBe(document.body);
  expect(run).not.toHaveBeenCalled();
});

it("«Ещё» of a procurement row on a touch screen", async () => {
  vi.stubGlobal("matchMedia", () => ({ matches: true, addEventListener: () => {}, removeEventListener: () => {} }));
  const run = vi.fn();
  inWindow(<RowActions label="Позиция" items={["а", "б", "Удалить", "Отменить"].map((label) => ({ label, run }))} />);
  await open("Ещё: Позиция");
  scan();
  closed();
  expect(run).not.toHaveBeenCalled();
});

const json = (body: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }));
function server(answers: (path: string) => Promise<Response> | null = () => null) {
  const writes: string[] = [];
  vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
    const path = String(url);
    if (init?.method && init.method !== "GET") writes.push(path);
    return answers(path) ?? json({ detail: "нет" }, 404);
  }));
  return writes;
}

const line = (id: string, more: Partial<FulfillmentLine> = {}): FulfillmentLine => ({
  id, requirement_id: id, article: "A-1", name: "Вилка", unit: "шт", requirement: "4", reserved: "0", issued: "0",
  returned_good: "0", defective_returned: "0", defective_missing: "0", consumed: "0", lot: null, ...more,
});
const taken = (id: string, more: Partial<FulfillmentLine> = {}) =>
  line(id, { reserved: "4", lot: { id: "lot-9", grn: "PPM.26.000010", package: "", storage_location: "1A1", warehouse: "ЦАР" }, ...more });
const request = (lines: FulfillmentLine[], project = "П"): FulfillmentRequest => ({
  id: "r1", number: "REQ.26.0000001", version: 1, created_at: "2026-12-01T10:00:00+01:00", requester: "Мастер", purpose: "П · КБ1", project,
  deadline: null, status: "Новая", kind: "main", handout_location: null, return_location: null, fully_reserved: false, lines,
});

const kit = (run: () => void, busy = false) => {
  const found: FulfillmentFound = { project: "П", positions: [], counts: { found: 0, similar: 0, absent: 0, picked: 1, total: 1 },
    items: [{ key: "a", article: "A-1", name: "Вилка", unit: "шт", need: "4", taken: "4", waiting: "0", take: "0", group: "picked", note: "", match: "",
      kbs: [], lots: [], line_ids: [], picked_ids: ["a"] }] };
  return render(<PageWindow label="Набор" close={() => {}}><KitTable project="П" requests={[request([taken("a")])]} found={found} lots={[]} busy={busy} canEdit run={run} reload={async () => {}} /></PageWindow>);
};
const kitField = () => screen.getByRole("searchbox", { name: "Скан ГРН или поиск по набору" });

it("the kit window: a scan into the open row menu releases nothing and is read by the scan field", async () => {
  const run = vi.fn();
  const writes = server();
  kit(run);
  await open("Ещё действия: Вилка");
  scan("Enter", GRN);
  closed();
  await waitFor(() => expect(writes.some((path) => path.includes("scan-grn"))).toBe(true));
  expect(run).not.toHaveBeenCalled();
});

it("the kit window: «Печать ГРН» is last in the menu; two scans after it print nothing more", async () => {
  const runs: Array<() => Promise<unknown>> = [];
  const writes = server((path) => (path.endsWith("/label") ? json({ status: "queued", reason: "В очереди принтера.", file: "j", copies: 1, job_id: "j" }) : null));
  kit(((operation: () => Promise<unknown>) => runs.push(operation)) as unknown as () => void);
  await open("Ещё действия: Вилка");
  const items = screen.getAllByRole("menuitem");
  expect(items[items.length - 1]).toHaveTextContent("Печать ГРН PPM.26.000010");
  fireEvent.click(items[items.length - 1]);
  expect(document.activeElement).toBe(kitField());
  await expect(runs[0]()).resolves.toEqual({ message: "PPM.26.000010: отправлено на печать: 1 · В очереди принтера." });
  scan("Enter", GRN);
  scan("Enter", GRN);
  await waitFor(() => expect(writes.filter((path) => path.includes("scan-grn")).length).toBeGreaterThan(0));
  expect(writes.filter((path) => path.endsWith("/label"))).toEqual(["/api/stock/batches/lot-9/label"]);
});

const principal: Principal = { user: { id: "1", email: "a@b.test", name: "Кладовщик", department: "Склад" },
  roles: ["foreman"], access_level: "admin", permissions: { fulfillment: "edit" } };

async function requestWindow(lines: FulfillmentLine[]) {
  window.localStorage.setItem("erp.fulfillment.view", "table");
  const writes = server((path) => (/^\/api\/issues(\?starts=1)?$/.test(path) ? json({ requests: [{ ...request(lines, ""), purpose: "Ремонт" }], next_cursor: null })
    : path === "/api/issues/lots" ? json({ lots: [] }) : null));
  render(<FulfillmentPage principal={principal} />);
  fireEvent.click((await screen.findAllByText("REQ.26.0000001"))[0]);
  return writes;
}

it.each([["a waiting line", line("a"), "Ещё действия: Вилка"], ["a line with a lot", taken("a"), "Ещё действия: Вилка"],
  ["the request footer", line("a"), "Ещё действия: REQ.26.0000001"]])("the request window, %s: a scan into the open menu does nothing", async (_name, row, menu) => {
  const writes = await requestWindow([row]);
  await open(menu);
  const before = writes.length;
  scan();
  press("Enter");
  closed();
  expect(writes.slice(before)).toEqual([]);
  expect(screen.getAllByRole("dialog")).toHaveLength(1);
});

it("the request window: «Печать ГРН» is last, also for an issued line", async () => {
  await requestWindow([taken("a", { issued: "4" })]);
  await open("Ещё действия: Вилка");
  expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual(["Печать ГРН PPM.26.000010"]);
});

it("the instrument card: a scan into «⋯» does not archive or delete", async () => {
  const writes = server((path) => json(path ? {} : {}));
  const record = { id: "i1", version: 1, inventory_number: "СИ.900", name: "Мультиметр", instrument_type: "тип", kind: "Средство измерений",
    category: "СИ", parent_id: null, serial_number: "1", manufacturer: "М", doc_designation: "", quantity: 1, storage_location: "", warehouse_grn: "",
    verification_number: "С-1", verified_at: "2026-12-20", verification_due: "2026-12-25", status: "Действует", files: [] } as unknown as ProductionInstrument;
  render(<InstrumentCard record={record} onRecord={vi.fn()} source="production" canEditIdentity canEdit referenceFields={false} customColumns={[]}
    revision={0} close={vi.fn()} onChanged={vi.fn()} onAccessory={vi.fn()} onEdit={vi.fn()} />);
  await open("Ещё действия");
  scan();
  press("Enter");
  closed();
  expect(writes).toEqual([]);
});

it("the kit window: «Печать ГРН» is off while another action of the window runs", async () => {
  server();
  kit(() => {}, true);
  await open("Ещё действия: Вилка");
  expect(screen.getByRole("menuitem", { name: "Печать ГРН PPM.26.000010" })).toBeDisabled();
});

/* Человек и хвост скана — по часам: паузы между нажатиями настоящие для счёта набранного. */
const wait = (ms: number) => act(() => { vi.advanceTimersByTime(ms); });
const trigger = () => screen.getByRole("button", { name: /Ещё/ });

it.each(menus)("%s: a letter, a pause and Enter press the item; Enter on «⋯» opens; Escape closes; a lone Tab is not swallowed", (_name, menu) => {
  vi.useFakeTimers();
  const run = vi.fn();
  inWindow(menu(run));
  trigger().focus();
  press("Enter");
  expect(screen.getByRole("menu")).toBeInTheDocument();
  press("ф");
  wait(SCAN_PAUSE_MS + 1);
  press("Enter");
  expect(run).toHaveBeenCalledTimes(1);
  fireEvent.click(trigger());
  fireEvent.keyDown(document.activeElement!, { key: "Escape" });
  closed();
  fireEvent.click(trigger());
  expect(fireEvent.keyDown(document.activeElement!, { key: "Tab" })).toBe(true);
});

it("CardMenu: arrows and Enter press the chosen item, typed letters before the arrow forgotten", () => {
  vi.useFakeTimers();
  const first = vi.fn();
  const second = vi.fn();
  inWindow(<CardMenu label="Ещё" items={[{ label: "Удалить", run: first }, { label: "Снять", run: second }]} />);
  fireEvent.click(trigger());
  press("ф");
  press("ArrowDown");
  press("Enter");
  expect(second).toHaveBeenCalledTimes(1);
  expect(first).not.toHaveBeenCalled();
});

it.each(menus)("%s: one stray letter and Enter press nothing and leave the scan field as it was", (_name, menu) => {
  vi.useFakeTimers();
  const run = vi.fn();
  const field = vi.fn();
  inWindow(menu(run), field);
  fireEvent.change(screen.getByRole("textbox", { name: "Скан" }), { target: { value: "вилка" } });
  fireEvent.click(trigger());
  press("ф");
  press("Enter");
  wait(SCAN_TAIL_MS);
  closed();
  expect(run).not.toHaveBeenCalled();
  expect(field).not.toHaveBeenCalled();
  expect(screen.getByRole("textbox", { name: "Скан" })).toHaveValue("вилка");
  expect(document.activeElement).toBe(trigger());
});

it.each([["Enter", "Tab"], ["Tab", "Enter"]])("a scanner ending in %s and %s: the second key moves nothing", (first, second) => {
  vi.useFakeTimers();
  const field = vi.fn();
  inWindow(<CardMenu label="Ещё" items={[{ label: "Удалить", run: () => {} }]} />, field);
  fireEvent.click(trigger());
  scan(first);
  const input = screen.getByRole("textbox", { name: "Скан" });
  expect(document.activeElement).toBe(input);
  expect(fireEvent.keyDown(input, { key: second })).toBe(false);
  wait(SCAN_TAIL_MS);
  expect(document.activeElement).toBe(input);
  expect(field).toHaveBeenCalledTimes(1);
  expect(fireEvent.keyDown(input, { key: "Tab" })).toBe(true);
});
