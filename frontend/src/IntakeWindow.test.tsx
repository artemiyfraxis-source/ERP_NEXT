import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { IntakeWindow, RollbackActWindow, takenReason } from "./IntakeWindow";
import type { IntakeAct, IntakeRow } from "./productionIntakeApi";

const row = (over: Partial<IntakeRow> = {}) => ({
  project: "614К.1", customer: "Заказчик", deadline: "2026-12-12", item_index: "КБ1", name: "Жгут", unit: "шт", stage: "В работе", project_stage: "В работе",
  needed: "50", launched: "50", delivered: "30", accepted: "0", packed: "0", sent: "0", remaining: "30", good_id: null, good_version: null, grn: null,
  location: "", tasks: [], ...over,
}) as unknown as IntakeRow;
let posts: Array<{ headers: Headers; body: { lines: Array<{ quantity: string }> } }>;
let refuse: boolean;

beforeEach(() => {
  posts = []; refuse = false;
  vi.stubGlobal("fetch", vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
    posts.push({ headers: new Headers(init?.headers), body: JSON.parse(String(init?.body)) });
    return new Response(JSON.stringify(refuse ? { detail: "614К.1 КБ1: приёмка закрыта" } : { replayed: false }), { status: refuse ? 422 : 200, headers: { "Content-Type": "application/json" } });
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const field = () => screen.getByLabelText("Сколько принять 614К.1 КБ1") as HTMLInputElement;
const type = (value: string) => fireEvent.change(field(), { target: { value } });
const accept = () => fireEvent.click(screen.getByRole("button", { name: /Принять на склад|Принимаем/ }));

it("«1,5» is not turned into 15: pieces are refused with a message, nothing is posted", () => {
  render(<IntakeWindow rows={[row()]} blank close={vi.fn()} onDone={vi.fn()} />);
  for (const [typed, message] of [["1,5", "штуки — только целым числом"], ["1.5", "штуки — только целым числом"], ["abc", "введите число, например 12 или 12,5"],
    ["-1", "количество должно быть больше 0"], ["0", "количество должно быть больше 0"], ["", "укажите количество"]] as const) {
    type(typed);
    accept();
    expect(field().value).toBe(typed);
    expect(screen.getByText(message)).toBeTruthy();
  }
  expect(posts).toHaveLength(0);
});

it("reads «1,», «1 000» and «2,0» as whole numbers and posts the dotted text", async () => {
  render(<IntakeWindow rows={[row({ remaining: "5000", delivered: "5000" })]} blank close={vi.fn()} onDone={vi.fn()} />);
  type("1 000");
  expect(screen.getByRole("button", { name: /^Принять на склад · 1.000 шт$/ })).toBeTruthy();
  type("2,0");
  accept();
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body.lines[0].quantity).toBe("2");
});

it("a metre quantity with a comma is 2.5, not 25", async () => {
  render(<IntakeWindow rows={[row({ unit: "м", remaining: "10", delivered: "10" })]} blank close={vi.fn()} onDone={vi.fn()} />);
  type("2,5");
  accept();
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body.lines[0].quantity).toBe("2.5");
});

it("the Idempotency-Key lives until success: a lost answer then another quantity gets the server's 409, never a second acceptance", async () => {
  const seen = new Map<string, string>();
  let accepted = 0;
  vi.stubGlobal("fetch", vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
    const key = new Headers(init?.headers).get("Idempotency-Key") ?? "";
    const body = String(init?.body);
    posts.push({ headers: new Headers(init?.headers), body: JSON.parse(body) });
    const json = (data: unknown, status: number) => new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } });
    if (seen.has(key) && seen.get(key) !== body) return json({ detail: "Этот ключ повтора уже использован для другой приёмки — обновите страницу" }, 409);
    if (!seen.has(key)) { seen.set(key, body); accepted += 1; throw new TypeError("network lost"); }
    return json({ replayed: true }, 200);
  }));
  render(<IntakeWindow rows={[row()]} blank close={vi.fn()} onDone={vi.fn()} />);
  type("10");
  accept();
  await screen.findByRole("alert");
  type("5");
  accept();
  await waitFor(() => expect(posts).toHaveLength(2));
  expect(posts[1].headers.get("Idempotency-Key")).toBe(posts[0].headers.get("Idempotency-Key"));
  await screen.findByText(/ключ повтора уже использован/);
  expect(accepted).toBe(1);
  type("10");
  accept();
  await waitFor(() => expect(posts).toHaveLength(3));
  expect(posts[2].headers.get("Idempotency-Key")).toBe(posts[0].headers.get("Idempotency-Key"));
});

it("a refusal keeps the key too and shows the server's reason under the field", async () => {
  refuse = true;
  render(<IntakeWindow rows={[row()]} blank close={vi.fn()} onDone={vi.fn()} />);
  type("5");
  accept();
  await screen.findByText(/Ничего не принято/);
  expect(screen.getAllByText(/приёмка закрыта/).length).toBeGreaterThan(1);
  accept();
  await waitFor(() => expect(posts).toHaveLength(2));
  expect(posts[1].headers.get("Idempotency-Key")).toBe(posts[0].headers.get("Idempotency-Key"));
});

it("the rollback reason separates what is shipped (cannot come back) from what is in shipments (can)", () => {
  expect(takenReason(38, 20, "шт")).toBe("Из акта 20 шт уже отгружено — отгруженное не вернуть, поэтому откатить эту приёмку нельзя (ещё 18 шт в отправках)");
  expect(takenReason(20, 25, "шт")).toContain("поэтому откатить эту приёмку нельзя");
  expect(takenReason(18, 0, "шт")).toBe("Из акта 18 шт уже в отправках — сначала верните их на склад");
});

it("INT-06: over the remainder with nothing handed over says «больше остатка заказа», no number on the button while a row is invalid", () => {
  render(<IntakeWindow rows={[row({ remaining: "100", delivered: "0" })]} blank close={vi.fn()} onDone={vi.fn()} />);
  type("100000");
  accept();
  expect(screen.getByText("больше остатка заказа: можно 100")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Принять на склад" })).toBeTruthy();
  for (const bad of ["1,5", "-3"]) {
    type(bad);
    expect(screen.getByRole("button", { name: "Принять на склад" })).toBeTruthy();
  }
  type("7");
  expect(screen.getByRole("button", { name: "Принять на склад · 7 шт" })).toBeTruthy();
});

it("INT-06: the limit is the order remainder even when the shop handed something over (handed 10, remainder 30, typed 31)", () => {
  render(<IntakeWindow rows={[row({ remaining: "30", delivered: "10" })]} close={vi.fn()} onDone={vi.fn()} />);
  type("31");
  accept();
  expect(screen.getByText("больше остатка заказа: можно 30")).toBeTruthy();
  expect(screen.queryByText(/больше сданного/)).toBeNull();
});

const esc = () => fireEvent.keyDown(screen.getAllByRole("dialog").at(-1)!, { key: "Escape" });
it("INT-08: Esc and × ask before the typed quantity, place or date is lost; an untouched window closes at once", () => {
  const close = vi.fn();
  const view = render(<IntakeWindow rows={[row()]} close={close} onDone={vi.fn()} />);
  esc();
  expect(close).toHaveBeenCalledTimes(1);
  view.unmount(); close.mockClear();
  for (const [label, value] of [["Сколько принять 614К.1 КБ1", "7"], ["Место хранения 614К.1 КБ1", "Б2"], ["Дата приёмки", "2026-11-01"]] as const) {
    const again = render(<IntakeWindow rows={[row()]} close={close} onDone={vi.fn()} />);
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
    esc();
    expect(screen.getByRole("dialog", { name: "Закрыть без сохранения?" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Остаться" }));
    expect((screen.getByLabelText(label) as HTMLInputElement).value).toBe(value);
    fireEvent.click(screen.getByRole("button", { name: "Закрыть окно" }));
    expect(close).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Закрыть без сохранения" }));
    expect(close).toHaveBeenCalledTimes(1);
    again.unmount(); close.mockClear();
  }
});

it("the window does not close while the acceptance is on its way: the late answer would act on another window", async () => {
  let answer: (value: Response) => void = () => undefined;
  vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>((resolve) => { answer = resolve; })));
  const close = vi.fn(), onDone = vi.fn();
  render(<IntakeWindow rows={[row()]} close={close} onDone={onDone} />);
  type("7");
  accept();
  await screen.findByRole("button", { name: "Принимаем…" });
  esc();
  fireEvent.click(screen.getByRole("button", { name: "Закрыть окно" }));
  expect(close).not.toHaveBeenCalled();
  expect(screen.queryByRole("dialog", { name: "Закрыть без сохранения?" })).toBeNull();
  answer(new Response(JSON.stringify({ replayed: false }), { status: 200, headers: { "Content-Type": "application/json" } }));
  await waitFor(() => expect(onDone).toHaveBeenCalledWith(7, expect.any(Number)));
});

it("INT-08: the rollback window asks about a typed reason — for Esc, × and «Отмена»", () => {
  const close = vi.fn();
  render(<RollbackActWindow row={row()} act={{ grn: "ГП.26.0000001", quantity: "5", received_at: "2026-11-08", location: "Б2" } as unknown as IntakeAct} onStock={5} close={close} onDone={vi.fn()} />);
  fireEvent.change(screen.getByLabelText("Причина отката ГП.26.0000001"), { target: { value: "лишнее" } });
  for (const leave of [esc, () => fireEvent.click(screen.getByRole("button", { name: "Закрыть окно" })), () => fireEvent.click(screen.getByRole("button", { name: "Отмена" }))]) {
    leave();
    fireEvent.click(screen.getByRole("button", { name: "Остаться" }));
  }
  expect(close).not.toHaveBeenCalled();
});

it("the button that records keeps no focus after the press: a scanner's Enter cannot accept again", () => {
  render(<IntakeWindow rows={[row()]} close={vi.fn()} onDone={vi.fn()} />);
  type("-1");
  const button = screen.getByRole("button", { name: "Принять на склад" });
  button.focus();
  fireEvent.click(button);
  expect(document.activeElement).not.toBe(button);
});

it("INT-23: every number and field of a row has its own label — on a phone the row is a card", () => {
  render(<IntakeWindow rows={[row({ name: "Кабельная сборка АБВГ.002.02.00000.203.00" }), row({ item_index: "КБ2" })]} close={vi.fn()} onDone={vi.fn()} />);
  const cells = [...document.querySelectorAll("tbody tr:first-child td")];
  expect(cells.map((cell) => cell.getAttribute("data-label"))).toEqual([null, null, "Заказано", "Принято", "Сдано, не принято", "Остаток", "Принять, шт", "Место хранения", "ОТК"]);
  expect(screen.getByText("Кабельная сборка АБВГ.002.02.00000.203.00")).toBeTruthy();
  expect(screen.getByRole("dialog", { name: "Принять на склад · 614К.1 · 2 КБ" })).toBeTruthy();
});
