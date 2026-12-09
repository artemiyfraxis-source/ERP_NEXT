import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { TransferChoice } from "./machineControlApi";
import { Ob019Queue, stripText } from "./Ob019Queue";

afterEach(() => { vi.restoreAllMocks(); });

it("words the ETK strip the server sends as text, with a comma or a number too", () => {
  expect(stripText({ strip_front_mm: "5", strip_back_mm: "6.5" })).toBe("5 / 6,5 мм");
  expect(stripText({ strip_front_mm: "5,25", strip_back_mm: null })).toBe("5,25 / — мм");
  expect(stripText({ strip_front_mm: 4 as unknown as string, strip_back_mm: "" })).toBe("4 / — мм");
  expect(stripText({})).toBe("—");
});

it("a finished job («12 из 12») cannot be picked again and says «сделано»; one cut in part stays open", () => {
  const row = (key: string, number: string, done: number | null): TransferChoice => ({ key, group_id: key, number, project: "708К.",
    wire: "ПВАМ 0,35", length_mm: "325", quantity: "12", done, marking_mode: "none", marking_text: null, strip_front_mm: "5", strip_back_mm: "5" });
  const pick = vi.fn();
  render(<Ob019Queue choices={[row("a", "ГР-0007", 12), row("b", "ГР-0008", 5), row("c", "ГР-0009", null)]} choice="" onPick={pick} disabled={false} />);
  const done = screen.getByRole("radio", { name: /ГР-0007/ });
  expect(done).toBeDisabled();
  expect(done).toHaveAccessibleName(/сделано$/);
  expect(done.closest("label")).toHaveTextContent("12 из 12 шт · сделано");
  fireEvent.click(done);
  expect(pick).not.toHaveBeenCalled();
  expect(screen.getByRole("radio", { name: /ГР-0008/ })).toBeEnabled();
  expect(screen.getByRole("radio", { name: /ГР-0009/ })).toBeEnabled();  // count unknown: not called finished
  fireEvent.click(screen.getByRole("radio", { name: /ГР-0008/ }));
  expect(pick).toHaveBeenCalledWith("b");
});

it("an unknown machine count reads «сделано N + ?» / «?», a frozen continuation gets its own line", () => {
  const row = (key: string, number: string, extra: Partial<TransferChoice>): TransferChoice => ({ key, group_id: key, number, project: "708К.",
    wire: "ПВАМ 0,35", length_mm: "325", quantity: "12", done: 0, marking_mode: "none", marking_text: null, strip_front_mm: "5", strip_back_mm: "5", ...extra });
  render(<Ob019Queue choices={[row("a", "ГР-0007", { done: 5, done_unknown: true }), row("b", "ГР-0008", { done: 0, done_unknown: true }),
    row("c", "ГР-0009", { done: 3, frozen: 4 })]} choice="" onPick={() => {}} disabled={false} />);
  expect(screen.getByRole("radio", { name: /ГР-0007/ }).closest("label")).toHaveTextContent("5 + ? из 12 шт");
  expect(screen.getByRole("radio", { name: /ГР-0008/ }).closest("label")).toHaveTextContent("? из 12 шт");
  expect(screen.getByRole("radio", { name: /ГР-0009/ }).closest("label")).toHaveTextContent("без счёта: 4 шт");
  expect(screen.getByRole("radio", { name: /ГР-0007/ }).closest("label")).not.toHaveTextContent("без счёта");
  // «сделано ?» and «N + ?» name the next step (the server takes only a typed «Тираж» then); a known count does not.
  expect(screen.getByRole("radio", { name: /ГР-0008/ }).closest("label")).toHaveTextContent("введите тираж вручную");
  expect(screen.getByRole("radio", { name: /ГР-0007/ }).closest("label")).toHaveTextContent("введите тираж вручную");
  expect(screen.getByRole("radio", { name: /ГР-0009/ }).closest("label")).not.toHaveTextContent("введите тираж вручную");
});

it("«Исправить счёт» opens only on its own button, lists the operator's runs and sends was → became with the reason", async () => {
  const posts: { url: string; body: unknown }[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    posts.push({ url: decodeURIComponent(String(input)), body: JSON.parse(String(init?.body)) });
    return new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } });
  });
  const row: TransferChoice = { key: "a", group_id: "a", number: "ГР-0007", project: "708К.", wire: "ПВАМ 0,35", length_mm: "325", quantity: "12",
    done: 7, operator_counts: [{ run_id: "r2", count: 7, tirage: 8, closed_at: "2026-12-08T10:00:00+03:00", closed_by: "Оператор Тест" },
      { run_id: "r1", count: 4, tirage: 4, closed_at: "2026-12-07T10:00:00+03:00", closed_by: "Ваня" }] };
  const plain = { ...row, key: "b", group_id: "b", number: "ГР-0008", operator_counts: [] };
  const pick = vi.fn();
  const fixed = vi.fn();
  // A job running on the machine (only its row shown): its tirage came from the old count — no correction now.
  const { unmount } = render(<Ob019Queue choices={[row]} choice="a" only="a" onPick={pick} disabled inventory="ОБ.019" canFix onFixed={fixed} />);
  expect(screen.queryByRole("button", { name: "Исправить счёт" })).toBeNull();
  unmount();
  render(<Ob019Queue choices={[row, plain]} choice="" onPick={pick} disabled={false} inventory="ОБ.019" canFix onFixed={fixed} />);
  expect(screen.getAllByRole("button", { name: "Исправить счёт" })).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "Исправить счёт" }));
  expect(pick).not.toHaveBeenCalled();
  const window = await screen.findByRole("dialog");
  expect(within(window).getByText("7 из 8 шт")).toBeInTheDocument();
  expect(within(window).getByText("4 из 4 шт")).toBeInTheDocument();
  const send = within(window).getByRole("button", { name: "Исправить" });
  expect(send).toBeDisabled();
  fireEvent.change(within(window).getByLabelText("Новый счёт, шт"), { target: { value: "6" } });
  expect(within(window).getByText("7 → 6 шт")).toBeInTheDocument();
  expect(send).toBeDisabled();  // the reason is required
  fireEvent.change(within(window).getByLabelText("Причина исправления"), { target: { value: "пересчитали" } });
  fireEvent.click(send);
  fireEvent.click(send);
  await waitFor(() => expect(fixed).toHaveBeenCalledTimes(1));
  expect(posts).toEqual([{ url: "/api/production/machines/card/ОБ.019/runs/r2/count", body: { count: 6, expected: 7, reason: "пересчитали" } }]);
});

it("a count above the run's tirage asks «Больше тиража прогона на +E шт — подтвердить» before sending", async () => {
  const posts: unknown[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (_input, init) => {
    posts.push(JSON.parse(String(init?.body)));
    return new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } });
  });
  const row: TransferChoice = { key: "a", group_id: "a", number: "ГР-0007", project: "708К.", wire: "ПВАМ 0,35", length_mm: "325", quantity: "12",
    done: 7, operator_counts: [{ run_id: "r2", count: 7, tirage: 8, closed_at: "2026-12-08T10:00:00+03:00", closed_by: "Оператор Тест" }] };
  render(<Ob019Queue choices={[row]} choice="" onPick={() => {}} disabled={false} inventory="ОБ.019" canFix onFixed={() => {}} />);
  fireEvent.click(screen.getByRole("button", { name: "Исправить счёт" }));
  const window = await screen.findByRole("dialog", { name: "Исправить счёт" });
  fireEvent.change(within(window).getByLabelText("Новый счёт, шт"), { target: { value: "11" } });
  fireEvent.change(within(window).getByLabelText("Причина исправления"), { target: { value: "ошибся" } });
  fireEvent.click(within(window).getByRole("button", { name: "Исправить" }));
  expect(posts).toHaveLength(0);
  const over = await screen.findByRole("dialog", { name: "Больше тиража прогона" });
  expect(within(over).getByText("Больше тиража прогона на +3 шт — подтвердить")).toBeInTheDocument();
  fireEvent.click(within(over).getByRole("button", { name: "Подтвердить" }));
  await waitFor(() => expect(posts).toEqual([{ count: 11, expected: 7, reason: "ошибся", over_confirm: 3 }]));
});

it("a count below what was handed in from the run asks «N шт сданы не с этого прогона» and sends the confirmation", async () => {
  const posts: unknown[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (_input, init) => {
    const body = JSON.parse(String(init?.body));
    posts.push(body);
    return body.below_confirm === 10 ? new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } })
      : new Response(JSON.stringify({ detail: "Из прогона сдано 20 шт, по счёту 10 — 10 шт сданы не с этого прогона — подтвердите" }),
        { status: 422, headers: { "Content-Type": "application/json" } });
  });
  const row: TransferChoice = { key: "a", group_id: "a", number: "ГР-0007", project: "708К.", wire: "ПВАМ 0,35", length_mm: "325", quantity: "40",
    done: 30, operator_counts: [{ run_id: "r2", count: 30, tirage: 40, closed_at: "2026-12-09T10:00:00+03:00", closed_by: "Оператор Тест" }] };
  const fixed = vi.fn();
  render(<Ob019Queue choices={[row]} choice="" onPick={() => {}} disabled={false} inventory="ОБ.019" canFix onFixed={fixed} />);
  fireEvent.click(screen.getByRole("button", { name: "Исправить счёт" }));
  const window = await screen.findByRole("dialog", { name: "Исправить счёт" });
  fireEvent.change(within(window).getByLabelText("Новый счёт, шт"), { target: { value: "10" } });
  fireEvent.change(within(window).getByLabelText("Причина исправления"), { target: { value: "КБ1 резали вручную" } });
  fireEvent.click(within(window).getByRole("button", { name: "Исправить" }));
  const below = await screen.findByRole("dialog", { name: "Меньше сданного" });
  expect(within(below).getByText("Сдано 20 шт, по счёту 10 — подтвердить")).toBeInTheDocument();
  expect(within(below).getByText(/они могут лечь на другой прогон этой длины/)).toBeInTheDocument();
  fireEvent.click(within(below).getByRole("button", { name: "Подтвердить" }));
  await waitFor(() => expect(fixed).toHaveBeenCalledTimes(1));
  expect(posts).toEqual([{ count: 10, expected: 30, reason: "КБ1 резали вручную" },
    { count: 10, expected: 30, reason: "КБ1 резали вручную", below_confirm: 10 }]);
});

const FIXABLE: TransferChoice = { key: "a", group_id: "a", number: "ГР-0007", project: "708К.", wire: "ПВАМ 0,35", length_mm: "325", quantity: "12",
  done: 7, operator_counts: [{ run_id: "r2", count: 7, tirage: 8, closed_at: "2026-12-08T10:00:00+03:00", closed_by: "Оператор Тест" }] };

it("Esc closes «Больше тиража прогона» first, then «Исправить счёт»; the card's queue stays", async () => {
  const fetchSpy = vi.spyOn(globalThis, "fetch");
  render(<Ob019Queue choices={[FIXABLE]} choice="" onPick={() => {}} disabled={false} inventory="ОБ.019" canFix onFixed={() => {}} />);
  fireEvent.click(screen.getByRole("button", { name: "Исправить счёт" }));
  const fix = await screen.findByRole("dialog", { name: "Исправить счёт" });
  fireEvent.change(within(fix).getByLabelText("Новый счёт, шт"), { target: { value: "11" } });
  fireEvent.change(within(fix).getByLabelText("Причина исправления"), { target: { value: "ошибся" } });
  fireEvent.click(within(fix).getByRole("button", { name: "Исправить" }));
  await screen.findByRole("dialog", { name: "Больше тиража прогона" });
  fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });  // where the keyboard sends it
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Больше тиража прогона" })).toBeNull());
  expect(screen.getByRole("dialog", { name: "Исправить счёт" })).toBeInTheDocument();
  expect(within(screen.getByRole("dialog", { name: "Исправить счёт" })).getByLabelText("Новый счёт, шт")).toHaveValue("11");
  fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });  // where the keyboard sends it
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Исправить счёт" })).toBeNull());
  expect(screen.getByRole("radiogroup", { name: "Очередь станка" })).toBeInTheDocument();
  expect(fetchSpy).not.toHaveBeenCalled();
});

it.each([
  "На станке открыт прогон этого задания — сначала «Завершить», потом исправляйте счёт",
  "Счёт уже исправлен — обновите карточку",
  "Счёт не исправить: весь прогон уже сдан в «Готово…» группы резки",
])("a 409 «%s» shows inside the window, the typed values stay and the queue is read again", async (detail) => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ detail }), { status: 409, headers: { "Content-Type": "application/json" } }));
  const fixed = vi.fn();
  render(<Ob019Queue choices={[FIXABLE]} choice="" onPick={() => {}} disabled={false} inventory="ОБ.019" canFix onFixed={fixed} />);
  fireEvent.click(screen.getByRole("button", { name: "Исправить счёт" }));
  const fix = await screen.findByRole("dialog", { name: "Исправить счёт" });
  fireEvent.change(within(fix).getByLabelText("Новый счёт, шт"), { target: { value: "6" } });
  fireEvent.change(within(fix).getByLabelText("Причина исправления"), { target: { value: "пересчитали" } });
  fireEvent.click(within(fix).getByRole("button", { name: "Исправить" }));
  expect(await within(fix).findByRole("alert")).toHaveTextContent(detail);
  expect(within(fix).getByLabelText("Новый счёт, шт")).toHaveValue("6");
  expect(within(fix).getByLabelText("Причина исправления")).toHaveValue("пересчитали");
  expect(screen.getByRole("dialog", { name: "Исправить счёт" })).toBeInTheDocument();
  expect(fixed).toHaveBeenCalledTimes(1);
});
