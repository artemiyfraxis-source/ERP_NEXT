import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { OperationsPage, ago } from "./OperationsPage";

function json(body: unknown) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

afterEach(() => vi.restoreAllMocks());

it("shows audit records and outbox failures", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.startsWith("/api/operations/audit")) return json({ events: [{
      id: "20000000-0000-0000-0000-000000000001",
      aggregate_id: "30000000-0000-0000-0000-000000000001",
      event_type: "shipping.closed",
      actor: "Администратор",
      department: "ERP",
      occurred_at: "2026-09-22T12:00:00+02:00",
      details: { number: "ОТГ-1" },
    }], total: 1, next_before: null, actors: [] });
    if (path === "/api/operations/outbox") return json({
      total: 3,
      published: 1,
      pending: 1,
      dead: 1,
      failures: [{ id: "x", topic: "warehouse.received", attempts: 5, error: "invalid payload", dead: true }],
    });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<OperationsPage />);

  expect(await screen.findByText("Отправка закрыта")).toBeInTheDocument();
  // Код события не виден на экране — только подсказка названия.
  expect(screen.queryByText("shipping.closed")).not.toBeInTheDocument();
  expect(screen.getByText("Отправка закрыта")).toHaveAttribute("title", "shipping.closed");
  expect(screen.getAllByText(/^Показано/)).toHaveLength(1);
  expect(screen.getByText("Приход на склад")).toBeInTheDocument();
  expect(screen.getByText("Задание содержит неверные данные")).toBeInTheDocument();
  expect(screen.getByText("№: ОТГ-1")).toBeInTheDocument();
  expect(screen.queryByText(/30000000-0000/)).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Повторить" })).not.toBeInTheDocument(); // not an administrator
});

it("shows the worker heartbeats, a stopped group, the old queue and retries a stopped job", async () => {
  const calls: string[] = [];
  const now = Date.now();
  const iso = (secondsAgo: number) => new Date(now - secondsAgo * 1000).toISOString();
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    calls.push(`${init?.method ?? "GET"} ${path}`);
    if (path.startsWith("/api/operations/audit")) return json({ events: [], total: 0, next_before: null, actors: [] });
    if (path === "/api/operations/outbox/m-1/retry") return json({ id: "m-1", requeued: true });
    if (path === "/api/operations/outbox") return json({
      total: 2, published: 0, pending: 1, dead: 1, ok: false, can_retry: true, tls_exceptions: ["old-shop.example"],
      failures: [{ id: "m-1", topic: "warehouse.received", attempts: 5, error: "invalid payload", dead: true }],
      groups: [
        { key: "dispatch", label: "Очередь событий модулей", status: "ok", success_at: iso(3), failure_at: null, error: null, duration_ms: 41, failures: 0, max_silence_seconds: 300 },
        { key: "autofill", label: "Автозаполнение строк закупки", status: "red", success_at: null, failure_at: iso(2), error: "autofill: boom", duration_ms: 15040, failures: 7, max_silence_seconds: 900 },
      ],
      topics: [{ topic: "receiving.expected", count: 1, oldest_at: iso(1320), age_seconds: 1320, status: "red" }],
      oldest_pending_seconds: 1320,
    });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<OperationsPage />);

  expect(await screen.findByText("Фоновые процессы")).toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent("Не работает: Автозаполнение строк закупки. «Ожидается поставка» ждёт 22 мин");
  expect(screen.getByText("Стоит · 7 подряд")).toHaveAttribute("data-tone", "danger");
  expect(screen.getByText("Работает")).toHaveAttribute("data-tone", "success");
  expect(screen.getByText("ни разу")).toBeInTheDocument();
  expect(screen.getByText("15,0 с")).toBeInTheDocument();
  expect(screen.getByText("22 мин")).toHaveClass("tone-danger");
  expect(screen.getByText(/Сайты поставщиков без проверки сертификата: old-shop.example/)).toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
  await waitFor(() => expect(calls).toContain("POST /api/operations/outbox/m-1/retry"));
  await waitFor(() => expect(calls.filter((call) => call === "GET /api/operations/outbox")).toHaveLength(2));
  expect(await screen.findByRole("status")).toHaveTextContent("Задание «Приход на склад» возвращено в очередь");
});

function event(n: number) {
  return {
    id: `20000000-0000-0000-0000-${String(n).padStart(12, "0")}`, aggregate_id: "30000000-0000-0000-0000-000000000001",
    event_type: "identity.login_succeeded", actor: "Identity", department: "System",
    occurred_at: "2026-09-22T12:00:00+02:00", details: { client_key: "client:12ca", method: "pin" },
  };
}

it("loads the journal page by page, sends the filters to the server and names system actors in Russian", async () => {
  const urls: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.startsWith("/api/operations/audit")) {
      urls.push(path);
      return json(path.includes("before=")
        ? { events: [event(3)], total: 3, next_before: null, actors: [] }
        : { events: [event(1), event(2)], total: 3, next_before: "2026-09-22T12:00:00+02:00|x", actors: [{ name: "Identity", department: "System" }] });
    }
    if (path === "/api/operations/outbox") return json({ total: 0, published: 0, pending: 0, dead: 0, failures: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<OperationsPage />);

  expect(await screen.findByText("Показано 2 события из 3 за период")).toBeInTheDocument();
  expect(urls[0]).toMatch(/date_from=\d{4}-\d{2}-\d{2}/);
  expect(screen.getAllByText("Система входа").length).toBeGreaterThan(0);
  expect(screen.queryByText(/client/)).not.toBeInTheDocument();
  expect(screen.getAllByText("способ: PIN").length).toBe(2);

  fireEvent.click(screen.getByRole("button", { name: "Показать ещё 1" }));
  expect(await screen.findByText("Показано 3 события из 3 за период")).toBeInTheDocument();
  expect(urls[1]).toContain("before=");
  expect(screen.queryByRole("button", { name: /Показать ещё/ })).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "ОТК" }));
  await waitFor(() => expect(urls.at(-1)).toContain("event_type=production.qc_"));
  fireEvent.click(screen.getByRole("button", { name: "Всё время" }));
  await waitFor(() => expect(urls.at(-1)).not.toContain("date_from"));
});

it("shows the composition rows an event keeps: a short list open, a long one folded, an old event without them", async () => {
  const event = (id: string, details: Record<string, unknown>) => ({ id, aggregate_id: id, event_type: "techcards.kitset_kb_from_snapshot",
    actor: "Технолог", department: "Цех", occurred_at: "2026-12-28T12:00:00+01:00", details: { project: "777К.2", ...details } });
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => String(input).startsWith("/api/operations/audit")
    ? json({ events: [
      event("a", { kbs: "КБ2", rows: { КБ2: ["B1: на 1 шт 0 → 1", "Z1: на 1 шт 1 → нет"] } }),
      event("b", { kbs: "КБ3, КБ4", rows: { КБ3: ["C1: 1 → 2"], КБ4: Array.from({ length: 6 }, (_, row) => `D${row}: 0 → 1`) } }),
      event("c", { kbs: "КБ5", rows: "старый вид" }),
    ], total: 3, next_before: null, actors: [] })
    : json({ total: 0, published: 0, pending: 0, dead: 0, failures: [] }));
  render(<OperationsPage />);
  const short = (await screen.findByText(/^2.строки состава: было → стало$/)).closest("details")!;
  expect(short).toHaveAttribute("open");
  expect(short).toHaveTextContent("КБ2B1: на 1 шт 0 → 1Z1: на 1 шт 1 → нет");
  const long = screen.getByText(/^7.строк состава: было → стало$/).closest("details")!;
  expect(long).not.toHaveAttribute("open");
  expect(long).toHaveTextContent("КБ3C1: 1 → 2КБ4D0: 0 → 1");
  expect(document.querySelectorAll("details.operations-rows")).toHaveLength(2);
});

it("formats how long ago", () => {
  expect([ago(3), ago(240), ago(7500)]).toEqual(["3 с", "4 мин", "2 ч 05 мин"]);
});

it("tells that a short query searches only the details and sends no event codes", async () => {
  const urls: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.startsWith("/api/operations/audit")) { urls.push(path); return json({ events: [], total: 0, next_before: null, actors: [] }); }
    if (path === "/api/operations/outbox") return json({ total: 0, published: 0, pending: 0, dead: 0, failures: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<OperationsPage />);
  const box = await screen.findByRole("searchbox");
  fireEvent.change(box, { target: { value: "о" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  expect(await screen.findByText(/Введите от 3 символов для поиска по названию события/)).toBeInTheDocument();
  await waitFor(() => expect(urls.at(-1)).toContain("q=%D0%BE"));
  expect(urls.at(-1)).not.toContain("q_event");
  fireEvent.change(box, { target: { value: "ена" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  expect(await screen.findByText(/Показаны не все совпадения по названию события/)).toBeInTheDocument();
  expect((urls.at(-1)!.match(/q_event=/g) ?? []).length).toBeLessThanOrEqual(50);
});
