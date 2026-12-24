// @ts-ignore — типы node в проекте не подключены, таблица стилей читается напрямую из src
import { readFileSync } from "node:fs";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { LotPicker } from "./FulfillmentPage";
import { KitTable } from "./FulfillmentKitTable";
import { forgetLotPrints } from "./FulfillmentLotPrint";
import { setRightsPrincipal } from "./rights";
import { PageWindow } from "./PageWindow";
import type { FulfillmentFound, FulfillmentLine, FulfillmentLot, FulfillmentRequest, Principal } from "./api";

/* «Печать ГРН» в списке партий и подсветка набранных КБ (владелец 24.12.2026). */

const line = (id: string, more: Partial<FulfillmentLine> = {}): FulfillmentLine => ({
  id, requirement_id: id, article: "A-1", name: "Вилка", unit: "шт", requirement: "4", reserved: "0", issued: "0",
  returned_good: "0", defective_returned: "0", defective_missing: "0", consumed: "0", lot: null, ...more,
});
const lot: FulfillmentLot = { id: "lot-7", warehouse: "ЦАР", grn: "FRX.26.0000007", package: "", article: "A-1", name: "Вилка", unit: "шт", storage_location: "3B4", available: "10" };
const json = (body: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }));
const queued = (copies: number) => ({ status: "queued", reason: "Задание в очереди печати", file: "j", copies, job_id: "j" });

function server(answer: (body: { copies: number }) => Promise<Response> = (body) => json(queued(body.copies))) {
  const calls: { url: string; body: any }[] = [];
  vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
    const body = JSON.parse(String(init?.body ?? "null"));
    calls.push({ url: String(url), body });
    return answer(body);
  }));
  return calls;
}
const picker = () => {
  const onPick = vi.fn();
  render(<LotPicker line={line("a")} lots={[lot]} busy={false} onPick={onPick} />);
  return onPick;
};
const key = () => screen.getByRole("button", { name: "Печать ГРН FRX.26.0000007" });
const field = () => screen.getByRole("textbox", { name: "Этикеток FRX.26.0000007" });

afterEach(() => { cleanup(); forgetLotPrints(); setRightsPrincipal(null); vi.unstubAllGlobals(); });

it.each([1, 5])("prints %i labels of this lot through the warehouse's lot-label route and does not choose the lot", async (count) => {
  const calls = server();
  const onPick = picker();
  if (count !== 1) fireEvent.change(field(), { target: { value: String(count) } });
  fireEvent.click(key());
  expect(await screen.findByText(`отправлено на печать: ${count} · Задание в очереди печати`)).toBeInTheDocument();
  expect(calls).toHaveLength(1);
  expect(calls[0].url).toMatch(/\/api\/stock\/batches\/lot-7\/label$/);
  expect(calls[0].body).toEqual({ copies: count, idempotency_key: expect.any(String) });
  expect(onPick).not.toHaveBeenCalled();
});

it("«Выбрать» still chooses and prints nothing", () => {
  const calls = server();
  const onPick = picker();
  fireEvent.click(screen.getByRole("button", { name: "Выбрать FRX.26.0000007" }));
  expect(onPick).toHaveBeenCalledWith("lot-7");
  expect(calls).toHaveLength(0);
});

const as = (permissions: Record<string, string>) =>
  setRightsPrincipal({ user: { id: "u" }, roles: [], permissions } as unknown as Principal);

it.each([[{ warehouse: "edit" }], [{ fulfillment: "edit", warehouse: "view" }]])("the key is shown with %o", (permissions) => {
  as(permissions);
  picker();
  expect(key()).toBeInTheDocument();
});

it("without «правка» of «Склад» or «Комплектация» there is no key and no field", () => {
  as({ fulfillment: "view", warehouse: "view", handout: "edit" });
  picker();
  expect(screen.queryByRole("button", { name: /Печать ГРН/ })).not.toBeInTheDocument();
  expect(screen.queryByRole("textbox", { name: /Этикеток/ })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Выбрать FRX.26.0000007" })).toBeInTheDocument();
});

it("a row hidden by the search and shown again mid-request stays busy and sends no second job", async () => {
  let release = () => {};
  const calls = server((body) => new Promise<Response>((resolve) => { release = () => void json(queued(body.copies)).then(resolve); }));
  picker();
  const search = screen.getByRole("searchbox");
  fireEvent.click(key());
  fireEvent.change(search, { target: { value: "нет такого" } });
  expect(screen.queryByRole("button", { name: /Печать ГРН/ })).not.toBeInTheDocument();
  fireEvent.change(search, { target: { value: "" } });
  expect(key()).toBeDisabled();
  fireEvent.click(key());
  expect(calls).toHaveLength(1);
  release();
  expect(await screen.findByText(/^отправлено на печать: 1/)).toBeInTheDocument();
  expect(key()).toBeEnabled();
});

it("«⋯» of a position with a bound lot prints one label of it, once per lot", async () => {
  const calls = server();
  const taken = (id: string) => line(id, { reserved: "4", lot: { id: "lot-9", grn: "PPM.26.000010", package: "", storage_location: "1A1", warehouse: "ЦАР" } });
  const runs: Array<() => Promise<unknown>> = [];
  const pairs = ["r2", "r3"].map((id) => request(id, id, [taken(id)]));
  const found: FulfillmentFound = { ...nothing, items: [{ key: "a", article: "A-1", name: "Вилка", unit: "шт", need: "8", taken: "8", waiting: "0", take: "0",
    group: "picked", note: "", match: "", kbs: [], lots: [], line_ids: [], picked_ids: ["r2", "r3"] }] };
  render(<KitTable project="П" requests={pairs} found={found} lots={[]} busy={false} canEdit run={(operation) => runs.push(operation)} />);
  fireEvent.click(screen.getByRole("button", { name: "Ещё действия: Вилка" }));
  const items = screen.getAllByRole("menuitem", { name: /^Печать ГРН/ });
  expect(items.map((item) => item.textContent)).toEqual(["Печать ГРН PPM.26.000010"]);
  fireEvent.click(items[0]);
  await expect(runs[0]()).resolves.toEqual({ message: "PPM.26.000010: отправлено на печать: 1 · Задание в очереди печати" });
  expect(calls).toHaveLength(1);
  expect(calls[0].url).toMatch(/\/batches\/lot-9\/label$/);
  expect(calls[0].body.copies).toBe(1);
});

it("shows the server's refusal in the row", async () => {
  server(() => json({ detail: "Партия не найдена" }, 404));
  picker();
  fireEvent.click(key());
  expect(await screen.findByRole("alert")).toHaveTextContent("Партия не найдена");
});

it("a lost answer and a second press send the same retry key", async () => {
  let lost = true;
  const calls = server((body) => (lost ? Promise.reject(new TypeError("offline")) : json(queued(body.copies))));
  picker();
  fireEvent.click(key());
  await screen.findByRole("alert");
  lost = false;
  fireEvent.click(key());
  await screen.findByText(/^отправлено на печать: 1/);
  expect(calls[1].body.idempotency_key).toBe(calls[0].body.idempotency_key);
});

it("is busy while the request runs, then prints again on the next press with a new key", async () => {
  let release = () => {};
  let held = true;
  const calls = server((body) => (held ? new Promise<Response>((resolve) => { release = () => void json(queued(body.copies)).then(resolve); }) : json(queued(body.copies))));
  picker();
  fireEvent.click(key());
  expect(key()).toBeDisabled();
  fireEvent.click(key());
  expect(calls).toHaveLength(1);
  held = false;
  release();
  await screen.findByText(/^отправлено на печать: 1/);
  fireEvent.click(key());
  await waitFor(() => expect(calls).toHaveLength(2));
  expect(calls[1].body.idempotency_key).not.toBe(calls[0].body.idempotency_key);
});

it("a scan does not print: Enter in the field, Enter or a fast space on the key; the key gives up focus", () => {
  const calls = server();
  picker();
  // jsdom не нажимает кнопку по Enter сам: проверяется, что нажатие отменено (preventDefault → false).
  expect(fireEvent.keyDown(field(), { key: "Enter" })).toBe(false);
  expect(fireEvent.keyDown(key(), { key: "Enter" })).toBe(false);
  fireEvent.keyDown(key(), { key: "F" });
  expect(fireEvent.keyDown(key(), { key: " " })).toBe(false);
  expect(fireEvent.keyUp(key(), { key: " " })).toBe(false);
  // «код + Tab»: фокус не уходит на «Выбрать»
  for (const symbol of "467") fireEvent.keyDown(key(), { key: symbol });
  expect(fireEvent.keyDown(key(), { key: "Tab" })).toBe(false);
  for (const symbol of "467") fireEvent.keyDown(field(), { key: symbol });
  expect(fireEvent.keyDown(field(), { key: "Tab" })).toBe(false);
  expect(calls).toHaveLength(0);
  key().focus();
  fireEvent.click(key());
  expect(document.activeElement).not.toBe(screen.getByRole("button", { name: /Печать ГРН/ }));
});

it.each(["0", "51", "1.5", "abc", ""])("«%s» labels are refused on the screen", (value) => {
  const calls = server();
  picker();
  fireEvent.change(field(), { target: { value } });
  fireEvent.click(key());
  expect(screen.getByRole("alert")).toHaveTextContent("Этикеток — от 1 до 50");
  expect(calls).toHaveLength(0);
});

const request = (id: string, kb: string, lines: FulfillmentLine[], status = "Новая"): FulfillmentRequest => ({
  id, number: id, version: 1, created_at: "2026-12-01T10:00:00+01:00", requester: "Мастер", purpose: `П · ${kb}`, project: "П",
  deadline: null, status, kind: "main", handout_location: null, return_location: null, fully_reserved: false, lines,
});
const nothing: FulfillmentFound = { project: "П", positions: [], items: [], counts: { found: 0, similar: 0, absent: 0, picked: 0, total: 0 } };
const reserved = (id: string) => line(id, { reserved: "4", lot: { id: "l", grn: "G", package: "", storage_location: "", unit: "шт", warehouse: "ЦАР" } as unknown as FulfillmentLine["lot"] });
const board = (requests: FulfillmentRequest[]) => <KitTable project="П" requests={requests} found={nothing} lots={[]} busy={false} canEdit run={() => {}} onKb={() => {}} />;
const head = (kb: string) => screen.getByRole("button", { name: new RegExp(`^Открыть ${kb}( —|$)`) }).closest("th")!;

it("the header takes the legend's colour of its chip: picked in full — blue with «✓», issued — green; it follows the lines", () => {
  const view = render(board([
    request("r2", "КБ2", [reserved("a"), reserved("b")]),
    request("r3", "КБ3", [reserved("c"), line("d", { name: "Гайка" })]),
    request("r4", "КБ4", [reserved("e")], "КБ Выдана"),
  ]));
  expect(head("КБ2")).toHaveAttribute("data-done", "ready");
  expect(head("КБ2").textContent).toBe("КБ2\u00a0✓");
  expect(head("КБ2").title).toContain("набран полностью");
  expect(head("КБ3")).not.toHaveAttribute("data-done");
  expect(head("КБ3").textContent).toBe("КБ3");
  // выданная — зелёная, без «✓»: у её чипа стоит «закрыто»
  expect(head("КБ4")).toHaveAttribute("data-done", "issued");
  expect(head("КБ4").textContent).toBe("КБ4");
  expect(screen.getByRole("button", { name: "Открыть КБ4 — выдано" })).toBeInTheDocument();
  view.rerender(board([request("r2", "КБ2", [reserved("a"), line("b", { name: "Гайка" })]), request("r3", "КБ3", [reserved("c"), reserved("d")])]));
  expect(head("КБ2")).not.toHaveAttribute("data-done");
  expect(head("КБ3")).toHaveAttribute("data-done", "ready");
  const css = readFileSync("src/fulfillmentBoard.css", "utf-8");
  expect(css).toMatch(/th\.kit-kb\[data-done="ready"\] \{ color: var\(--chip-info-fg\); background: var\(--kb-ready-head\); \}/);
});

/* Нажатия, как у сканера и человека: знак меняет поле с фокусом, Enter отправляет форму или нажимает кнопку, если его не
   отменили. */
function press(key: string) {
  const at = document.activeElement as HTMLElement;
  if (!fireEvent.keyDown(at, { key })) return;
  if (at instanceof HTMLInputElement && key.length === 1) {
    const selected = at.selectionStart !== at.selectionEnd;
    const next = selected ? key : at.value + key;
    fireEvent.change(at, { target: { value: at.maxLength > 0 ? next.slice(0, at.maxLength) : next } });
    at.setSelectionRange?.(at.value.length, at.value.length);
  }
  if (key === "Enter") {
    if (at instanceof HTMLButtonElement) fireEvent.click(at);
    else if (at instanceof HTMLInputElement && at.form) fireEvent.submit(at.form);
  }
  fireEvent.keyUp(document.activeElement ?? at, { key });
}
const scan = (code: string, suffix = "Enter") => { for (const key of code) press(key); press(suffix); };

const taken = (id: string, more: Partial<FulfillmentLine> = {}) =>
  line(id, { reserved: "4", lot: { id: "lot-9", grn: "PPM.26.000010", package: "", storage_location: "1A1", warehouse: "ЦАР" }, ...more });
const position = (over: Partial<NonNullable<FulfillmentFound["items"]>[number]>): FulfillmentFound => ({ ...nothing, items: [{ key: "a", article: "A-1", name: "Вилка", unit: "шт",
  need: "4", taken: "4", waiting: "0", take: "0", group: "picked", note: "", match: "", kbs: [], lots: [], line_ids: [], picked_ids: ["a"], ...over }] });
const inWindow = (found: FulfillmentFound, requests: FulfillmentRequest[], lots: FulfillmentLot[], runs: Array<() => Promise<unknown>> = []) =>
  render(<PageWindow label="Набор" close={() => {}}><KitTable project="П" requests={requests} found={found} lots={lots} busy={false} canEdit
    run={(operation) => runs.push(operation)} reload={async () => {}} /></PageWindow>);
const scanField = () => screen.getByRole("searchbox", { name: "Скан ГРН или поиск по набору" });
const posts = (calls: { url: string }[]) => ({ label: calls.filter((call) => call.url.endsWith("/label")).length, scan: calls.filter((call) => !call.url.endsWith("/label")).length });
const scanAnswers = () => server((body) => (body && "copies" in body ? json(queued(body.copies)) : json({ detail: "ГРН не найден" }, 404)));

it("after «Печать ГРН» from «⋯» two scans go to the scan field and print nothing more", async () => {
  const calls = scanAnswers();
  const runs: Array<() => Promise<unknown>> = [];
  inWindow(position({}), [request("r2", "КБ2", [taken("a")])], [], runs);
  fireEvent.click(screen.getByRole("button", { name: "Ещё действия: Вилка" }));
  fireEvent.click(screen.getByRole("menuitem", { name: "Печать ГРН PPM.26.000010" }));
  expect(document.activeElement).toBe(scanField());
  await runs[0]();
  scan("FRX.26.0000098");
  scan("FRX.26.0000099");
  await waitFor(() => expect(posts(calls)).toEqual({ label: 1, scan: 2 }));
});

function openPicker() {
  const calls = scanAnswers();
  inWindow(position({ taken: "0", waiting: "4", group: "absent", picked_ids: [], line_ids: ["a"] }), [request("r2", "КБ2", [line("a")])], [lot]);
  fireEvent.click(screen.getByRole("button", { name: "Ещё действия: Вилка" }));
  fireEvent.click(screen.getByRole("menuitem", { name: "Выбрать ГРН…" }));
  return calls;
}

it("after a click on «Печать ГРН» the next scan goes to the scan field", async () => {
  const calls = openPicker();
  key().focus();
  fireEvent.click(key());
  expect(document.activeElement).toBe(scanField());
  scan("FRX.26.0000099");
  await waitFor(() => expect(posts(calls)).toEqual({ label: 1, scan: 1 }));
});

it.each(["Enter", "Tab"])("a scan ending in %s in the count field restores the number and is read by the scan field", async (suffix) => {
  const calls = openPicker();
  fireEvent.change(field(), { target: { value: "3" } });
  field().focus();
  (field() as HTMLInputElement).select();
  scan("4607001234", suffix);
  expect(document.activeElement).toBe(scanField());
  await waitFor(() => expect(posts(calls)).toEqual({ label: 0, scan: 1 }));
  // поле набора разобрало код и очистилось — строка вернулась с прежним числом
  await waitFor(() => expect(field()).toHaveValue("3"));
});

it("two typed digits and Enter are not a scan: the number stays", () => {
  openPicker();
  field().focus();
  (field() as HTMLInputElement).select();
  scan("12");
  expect(field()).toHaveValue("12");
  expect(document.activeElement).toBe(field());
});

it("a 502 keeps the retry key; after two minutes the same count is a new job", async () => {
  const calls = server(() => json({ detail: "Bad gateway" }, 502));
  picker();
  const now = vi.spyOn(Date, "now").mockReturnValue(1_000_000);
  const pressKey = async () => { fireEvent.click(key()); await waitFor(() => expect(key()).toBeEnabled()); };
  await pressKey();
  await pressKey();
  expect(calls[1].body.idempotency_key).toBe(calls[0].body.idempotency_key);
  now.mockReturnValue(1_000_000 + 121_000);
  await pressKey();
  expect(calls[2].body.idempotency_key).not.toBe(calls[0].body.idempotency_key);
  now.mockRestore();
});

it("a КБ issued in part is not marked, even picked in full", () => {
  render(board([request("r2", "КБ2", [reserved("a"), line("b", { reserved: "4", issued: "2" })], "Выдана частично")]));
  expect(head("КБ2")).not.toHaveAttribute("data-done");
  expect(head("КБ2").textContent).toBe("КБ2");
  expect(head("КБ2").title).toBe("КБ2: не полностью");
});
