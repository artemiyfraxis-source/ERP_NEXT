import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Principal } from "./api";
import { ShopNow, personNow, waitingWord } from "./ShopNow";
import type { ShopNow as ShopNowData, ShopNowPerson, ShopWaiting } from "./shopNowApi";

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

type Call = { path: string; method: string };

function serve(answer: (call: Call) => Response) {
  const calls: Call[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const call = { path: String(input), method: (init?.method ?? "GET").toUpperCase() };
    calls.push(call);
    return answer(call);
  });
  return calls;
}

afterEach(() => vi.restoreAllMocks());

const master: Principal = {
  user: { id: "m1", name: "Мастер", email: "m@example.test", department: "Производство" },
  roles: ["foreman"], access_level: "foreman",
  permissions: { production: "edit", myops: "edit", projects: "view", fulfillment: "view" },
} as unknown as Principal;

const ref = { task_id: "t1", task_number: "ПЗ-0001", project: "614К.1", item: "КБ1", name: "Жгут", operation_id: "o3", position: 3, stage: "Опрессовка терминалов (В)", code: "" };

function person(overrides: Partial<ShopNowPerson>): ShopNowPerson {
  return { id: "p", name: "Монтажник", state: "свободен", work: null, downtime: null, absence: null, planned: 0, done: 0, next: null, ...overrides };
}

function waiting(overrides: Partial<ShopWaiting>): ShopWaiting {
  return { kind: "input", project: "614К.1", item: "КБ1", task_id: "t1", task_number: "ПЗ-0001", operation_id: "o4", position: 4,
    stage: "Монтаж", operator_name: "Смирнова Елена", since: null, reason: "Ждёт этап 3", remaining: null, fix: "task",
    downtime_id: null, can_end: false, ...overrides };
}

function shop(overrides: Partial<ShopNowData> = {}): ShopNowData {
  return {
    today: "2026-12-10", now: "2026-12-10T15:24:00+03:00", working_day: true, shift: { start: "09:00", finish: "17:30" },
    site: "ЦАР", sites: ["ЦАР", "ЖУК"], can_switch: false, can: { assign: true, end_downtime: true },
    people: [
      person({ id: "v", name: "Волков Дмитрий", state: "работает", planned: 9, done: 6,
        work: { ...ref, since: "2026-12-10T15:11:00+03:00", paused_since: null, quantity: 60, done: 21, remaining: 39 } }),
      person({ id: "s", name: "Смирнова Елена", state: "простой",
        downtime: { id: "d1", reason_name: "Нет материала", reason: "Простой: Нет материала", since: "2026-12-10T15:13:00+03:00",
          task_number: "ПЗ-0001", project: "614К.1", item: "КБ1", task_id: "t1", can_end: true } }),
      person({ id: "f", name: "Байков", state: "свободен" }),
      person({ id: "a", name: "Яковлева", state: "отсутствует", absence: { kind: "Отпуск", from: "2026-12-08", to: "2026-12-24" } }),
    ],
    waiting: [
      waiting({ kind: "late", reason: "Плановый конец прошёл, осталось 39 шт", since: "2026-12-10T14:00:00+03:00", operation_id: "o3", position: 3 }),
      waiting({ kind: "kit", project: "716К.1", task_id: null, operation_id: null, position: null, stage: "", operator_name: "",
        reason: "Комплект КБ не набран: запроса на комплектацию нет", fix: "issues" }),
    ],
    handed: [], machines: [], machines_offline: 4,
    ...overrides,
  };
}

it("shows who does what with one word per state, numbers with units and the action in each row", async () => {
  serve(() => json(shop()));
  const openTask = vi.fn();
  const openPlan = vi.fn();
  render(<ShopNow principal={master} openTask={openTask} openPlan={openPlan} />);

  const table = await screen.findByRole("region", { name: "Люди участка" });
  const volkov = within(table).getByText("Волков Дмитрий").closest("tr")!;
  expect(within(volkov).getByText("работает")).toBeInTheDocument();
  expect(within(volkov).getByText("15:11")).toBeInTheDocument();
  expect(within(volkov).getByText("21 из 60")).toBeInTheDocument();
  expect(within(volkov).getByText("6 из 9")).toBeInTheDocument();
  fireEvent.click(within(volkov).getByRole("button", { name: "Открыть задание" }));
  expect(openTask).toHaveBeenCalledWith("t1", "o3");

  const free = within(table).getByText("Байков").closest("tr")!;
  fireEvent.click(within(free).getByRole("button", { name: "Назначить на плане" }));
  expect(openPlan).toHaveBeenCalled();

  const away = within(table).getByText("Яковлева").closest("tr")!;
  expect(within(away).getByText("отпуск до 24.12")).toBeInTheDocument();
  expect(within(away).queryByRole("button", { name: /Открыть|Назначить|Закончить/ })).toBeNull();
  expect(screen.getByText(/не подключены к ERP: 4/)).toBeInTheDocument();
});

it("ends a downtime from its row with the existing command and reads the shop again", async () => {
  let ended = false;
  const calls = serve((call) => {
    if (call.method === "POST") { ended = true; return json({ downtime: { id: "d1" } }); }
    return json(ended ? shop({ people: [person({ id: "s", name: "Смирнова Елена", state: "свободен" })], waiting: [] }) : shop());
  });
  render(<ShopNow principal={master} openTask={vi.fn()} openPlan={vi.fn()} />);

  const table = await screen.findByRole("region", { name: "Люди участка" });
  const row = within(table).getByText("Смирнова Елена").closest("tr")!;
  fireEvent.click(within(row).getByRole("button", { name: "Закончить простой" }));

  expect(await screen.findByText("Простой закончен: Смирнова Елена")).toBeInTheDocument();
  expect(calls.filter((call) => call.method === "POST").map((call) => call.path)).toEqual(["/api/production/downtime/d1/stop"]);
  await waitFor(() => expect(calls.filter((call) => call.path.startsWith("/api/production/shop-now"))).toHaveLength(2));
});

it("offers no row commands the server did not allow", async () => {
  const data = shop({ can: { assign: false, end_downtime: false } });
  data.people[1].downtime!.can_end = false;
  serve(() => json(data));
  render(<ShopNow principal={{ ...master, permissions: { production: "view" } } as Principal} openTask={vi.fn()} openPlan={vi.fn()} />);

  const table = await screen.findByRole("region", { name: "Люди участка" });
  expect(within(table).queryByRole("button", { name: "Закончить простой" })).toBeNull();
  expect(within(table).queryByRole("button", { name: "Назначить на плане" })).toBeNull();
  // Простой без права закончить — ведёт в карточку задания.
  const row = within(table).getByText("Смирнова Елена").closest("tr")!;
  expect(within(row).getByRole("button", { name: "Открыть задание" })).toBeInTheDocument();
});

it("lists late work first and sends each blocker where it is fixed", async () => {
  serve(() => json(shop()));
  render(<ShopNow principal={master} openTask={vi.fn()} openPlan={vi.fn()} />);

  const table = await screen.findByRole("region", { name: "Ждёт и стоит" });
  const rows = within(table).getAllByRole("row").slice(1);
  expect(within(rows[0]).getByText("просрочено")).toBeInTheDocument();
  expect(within(rows[1]).getByRole("button", { name: "Открыть комплектацию" })).toBeInTheDocument();
});

it("says so when the shop cannot be read and retries", async () => {
  let fail = true;
  serve(() => (fail ? json({ detail: "Нет доступа" }, 500) : json(shop())));
  render(<ShopNow principal={master} openTask={vi.fn()} openPlan={vi.fn()} />);

  fireEvent.click(await screen.findByRole("button", { name: "Повторить" }));
  fail = false;
  fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
  expect(await screen.findByRole("region", { name: "Люди участка" })).toBeInTheDocument();
});

it("names state words once and folds what occupies a person into one value", () => {
  expect(waitingWord(waiting({ kind: "task_late" }))).toBe("просрочено");
  expect(waitingWord(waiting({ kind: "downtime" }))).toBe("простой");
  expect(waitingWord(waiting({ kind: "etk" }))).toBe("стоит");
  expect(personNow(person({}))).toBe("—");
});
