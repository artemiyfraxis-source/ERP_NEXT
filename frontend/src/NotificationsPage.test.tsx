import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { NOTIFICATIONS_CHANGED } from "./NotificationBell";
import { NotificationsPage } from "./NotificationsPage";

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const DIGEST = {
  id: "10000000-0000-0000-0000-000000000001", created_at: "2026-10-04T00:00:00", type: "digest", reference: "",
  title: "Дайджест — просрочки и Карантин", body: "Просрочено: 3\nВ Карантине: 2", read: false,
};
const STATUS = {
  id: "10000000-0000-0000-0000-000000000002", created_at: "2026-10-03T09:30:00", type: "status", reference: "SM-1",
  title: "Статус изменён", body: "Заявка передана в закупку", read: true,
};
const MYSTERY = {
  id: "10000000-0000-0000-0000-000000000003", created_at: "2026-10-02T09:30:00", type: "brand_new_kind", reference: "",
  title: "Новый вид события", body: "…", read: true,
};

type Call = { method: string; path: string };

/** Подменяет ERP: список уведомлений и ответы на удаление; все запросы остаются в `calls`. */
/** `read` — прочитанных во всём ящике (сервер); по умолчанию — среди переданных строк. */
function mockInbox(items: unknown[], answers: Record<string, () => Response> = {}, read?: number) {
  const calls: Call[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    calls.push({ method, path });
    const answer = answers[`${method} ${path}`];
    if (answer) return answer();
    if (method === "GET" && path === "/api/notifications") {
      return json({ notifications: items, unread: 1, read: read ?? items.filter((item) => (item as { read: boolean }).read).length });
    }
    throw new Error(`Unexpected request: ${method} ${path}`);
  });
  return calls;
}

afterEach(() => vi.restoreAllMocks());

it("shows Russian type labels and dates, never a raw type code", async () => {
  mockInbox([DIGEST, STATUS, MYSTERY]);

  render(<NotificationsPage />);

  expect(await screen.findByText("Дайджест — просрочки и Карантин")).toBeInTheDocument();
  expect(screen.getByText("04.10.2026 00:00")).toBeInTheDocument();
  expect(screen.getByText("03.10.2026 09:30")).toBeInTheDocument();
  const table = screen.getByRole("table");
  const badges = [...table.querySelectorAll(".status-chip")].map((badge) => badge.textContent);
  expect(badges).toEqual(["Сводка", "Статус заявки", "Событие"]); // an unknown kind falls back, not «brand_new_kind»
  for (const raw of ["digest", "status", "brand_new_kind"]) expect(table.textContent).not.toContain(raw);
  expect(screen.getByText("1 непрочитанных")).toBeInTheDocument();
});

it("marks a notification read from its row", async () => {
  const calls = mockInbox([DIGEST, STATUS], { "POST /api/notifications/read": () => json({ unread: 0 }) });

  render(<NotificationsPage />);
  const row = (await screen.findByText("Дайджест — просрочки и Карантин")).closest("tr")!;
  fireEvent.click(within(row).getByRole("button", { name: "Прочитано" }));

  await waitFor(() => expect(calls).toContainEqual({ method: "POST", path: "/api/notifications/read" }));
  await waitFor(() => expect(within(row).queryByRole("button", { name: "Прочитано" })).not.toBeInTheDocument());
});

/** SHELL-11: deleting asks in an ERP window, says how many unread are among them; the request goes only after «Удалить N». */
function confirmIn(text: RegExp | string, button: RegExp | string) {
  const window = screen.getByRole("dialog", { name: "Удалить уведомления" });
  expect(window).toHaveTextContent(text);
  fireEvent.click(within(window).getByRole("button", { name: button }));
}

it("deletes one notification from its row after the window and tells the bell the new unread count", async () => {
  const calls = mockInbox([DIGEST, STATUS], { [`DELETE /api/notifications/${DIGEST.id}?confirm=true`]: () => json({ unread: 0 }) });
  const heard: number[] = [];
  const listener = (event: Event) => heard.push((event as CustomEvent<number>).detail);
  window.addEventListener(NOTIFICATIONS_CHANGED, listener);

  try {
    render(<NotificationsPage />);
    const row = (await screen.findByText("Дайджест — просрочки и Карантин")).closest("tr")!;
    fireEvent.click(within(row).getByRole("button", { name: "Удалить" }));
    expect(calls.some((call) => call.method === "DELETE")).toBe(false); // unread: nothing goes before the window
    confirmIn("Среди них непрочитанных: 1", /^Удалить 1\sуведомление$/);

    await waitFor(() => expect(screen.queryByText("Дайджест — просрочки и Карантин")).not.toBeInTheDocument());
    expect(calls).toContainEqual({ method: "DELETE", path: `/api/notifications/${DIGEST.id}?confirm=true` });
    expect(screen.getByText("Статус изменён")).toBeInTheDocument();
    expect(heard).toEqual([0]);
    expect(screen.getByText("всё прочитано")).toBeInTheDocument();
  } finally {
    window.removeEventListener(NOTIFICATIONS_CHANGED, listener);
  }
});

it("«Удалить прочитанные» removes only the read ones, and there is no «Удалить все»", async () => {
  const calls = mockInbox([DIGEST, STATUS, MYSTERY], {
    "DELETE /api/notifications?scope=read&confirm=true": () => json({ deleted: 2, unread: 1 }),
  });

  render(<NotificationsPage />);
  fireEvent.click(await screen.findByRole("button", { name: "Удалить прочитанные (2)" }));
  expect(screen.queryByRole("button", { name: /Удалить все/ })).not.toBeInTheDocument();
  confirmIn("Удалённое не вернуть.", /^Удалить 2\sуведомления$/);

  expect(await screen.findByText("Удалено уведомлений: 2")).toBeInTheDocument();
  expect(calls).toContainEqual({ method: "DELETE", path: "/api/notifications?scope=read&confirm=true" });
  expect(calls.some((call) => call.path.includes("scope=all"))).toBe(false);
  expect(screen.getByText("Дайджест — просрочки и Карантин")).toBeInTheDocument();
  expect(screen.queryByText("Статус изменён")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Удалить прочитанные/ })).not.toBeInTheDocument();
});

it("«Отмена» in the window deletes nothing", async () => {
  const calls = mockInbox([DIGEST, STATUS]);

  render(<NotificationsPage />);
  fireEvent.click(await screen.findByRole("button", { name: "Удалить прочитанные (1)" }));
  confirmIn(/Удалить 1\sуведомление\?/, "Отмена");
  expect(screen.queryByRole("dialog", { name: "Удалить уведомления" })).not.toBeInTheDocument();
  expect(calls.some((call) => call.method === "DELETE")).toBe(false);
});

it("deletes the marked rows in one request after the window", async () => {
  const path = `/api/notifications?id=${DIGEST.id}&id=${MYSTERY.id}&confirm=true`;
  const calls = mockInbox([DIGEST, STATUS, MYSTERY], { [`DELETE ${path}`]: () => json({ deleted: 2, unread: 0 }) });

  render(<NotificationsPage />);
  await screen.findByText("Статус изменён");
  fireEvent.click(screen.getByLabelText(`Выбрать ${DIGEST.id}`));
  fireEvent.click(screen.getByLabelText(`Выбрать ${MYSTERY.id}`));
  fireEvent.click(screen.getByRole("button", { name: "Удалить отмеченные" }));
  confirmIn("Среди них непрочитанных: 1", /^Удалить 2\sуведомления$/);

  await waitFor(() => expect(screen.queryByText("Новый вид события")).not.toBeInTheDocument());
  expect(calls).toContainEqual({ method: "DELETE", path });
  expect(screen.getByText("Статус изменён")).toBeInTheDocument();
});

it("keeps the row and shows the error when the server refuses the delete", async () => {
  mockInbox([STATUS], { [`DELETE /api/notifications/${STATUS.id}`]: () => json({ detail: "Уведомление не найдено" }, 404) });

  render(<NotificationsPage />);
  const row = (await screen.findByText("Статус изменён")).closest("tr")!;
  fireEvent.click(within(row).getByRole("button", { name: "Удалить" })); // read: deleted at once

  expect(await screen.findByRole("alert")).toHaveTextContent("Уведомление не найдено");
  expect(screen.getByText("Статус изменён")).toBeInTheDocument();
});

it("a notification leads to its task: the row opens the screen and is marked read (SHELL-10)", async () => {
  const linked = { ...DIGEST, title: "Разрешения упаковки: проект 591К.3", body: "КБ3: 150",
    link: { section: "intake", params: { q: "591К.3" }, label: "Открыть 591К.3 в «Приёмке с производства»" } };
  const calls = mockInbox([linked, MYSTERY], { "POST /api/notifications/read": () => json({ unread: 0 }) });
  window.history.replaceState({}, "", "/?section=notifications");

  render(<NotificationsPage />);
  expect(await screen.findByRole("button", { name: "Открыть 591К.3 в «Приёмке с производства» →" })).toBeInTheDocument();
  expect(within(screen.getByText("Новый вид события").closest("tr")!).getByText("—")).toBeInTheDocument();
  fireEvent.click(screen.getByText("Разрешения упаковки: проект 591К.3").closest("tr")!);

  expect(window.location.search).toBe("?section=intake&q=591%D0%9A.3");
  await waitFor(() => expect(calls).toContainEqual({ method: "POST", path: "/api/notifications/read" }));
});

it("shows the body line by line, not glued with «·»", async () => {
  mockInbox([{ ...DIGEST, body: "Просрочено: 3\nВ карантине: 2" }]);

  render(<NotificationsPage />);
  const body = (await screen.findByText(/Просрочено: 3/)).closest(".notification-body");
  expect(body?.textContent).toBe("Просрочено: 3\nВ карантине: 2");
});


it("«Удалить прочитанные» names the server's count, not the rows on the page (review of #1316)", async () => {
  const calls = mockInbox([DIGEST, STATUS], { "DELETE /api/notifications?scope=read&confirm=true": () => json({ deleted: 120, unread: 1 }) }, 120);

  render(<NotificationsPage />);
  fireEvent.click(await screen.findByRole("button", { name: "Удалить прочитанные (120)" }));
  confirmIn(/Удалить 120\sуведомлений\?/, /^Удалить 120\sуведомлений$/);
  expect(await screen.findByText("Удалено уведомлений: 120")).toBeInTheDocument();
  expect(calls).toContainEqual({ method: "DELETE", path: "/api/notifications?scope=read&confirm=true" });
});

it("a read row is deleted at once, without the window and without the confirmation flag", async () => {
  const calls = mockInbox([STATUS], { [`DELETE /api/notifications/${STATUS.id}`]: () => json({ unread: 1 }) });

  render(<NotificationsPage />);
  const row = (await screen.findByText("Статус изменён")).closest("tr")!;
  fireEvent.click(within(row).getByRole("button", { name: "Удалить" }));
  await waitFor(() => expect(screen.queryByText("Статус изменён")).not.toBeInTheDocument());
  expect(calls).toContainEqual({ method: "DELETE", path: `/api/notifications/${STATUS.id}` });
});

it("reads the inbox again when the bell changes it over the page", async () => {
  const calls = mockInbox([DIGEST]);

  render(<NotificationsPage />);
  await screen.findByText("Дайджест — просрочки и Карантин");
  const before = calls.filter((call) => call.method === "GET").length;
  window.dispatchEvent(new CustomEvent(NOTIFICATIONS_CHANGED, { detail: 0 }));
  await waitFor(() => expect(calls.filter((call) => call.method === "GET").length).toBe(before + 1));
});

it("a long body opens in full with its own button, also on a tablet", async () => {
  const long = { ...STATUS, body: "Строка 1\nСтрока 2\nСтрока 3\nСтрока 4\nСтрока 5" };
  mockInbox([long]);

  render(<NotificationsPage />);
  const more = await screen.findByRole("button", { name: "▾ Весь текст" });
  expect(more).toHaveAttribute("aria-expanded", "false");
  fireEvent.click(more);
  expect(screen.getByRole("button", { name: "▴ Свернуть" })).toHaveAttribute("aria-expanded", "true");
  expect(document.querySelector(".notification-body.open")?.textContent).toBe(long.body);
});
