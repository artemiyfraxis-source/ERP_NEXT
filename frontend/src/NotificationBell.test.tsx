import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { NOTIFICATIONS_CHANGED, NotificationBell } from "./NotificationBell";

afterEach(() => vi.restoreAllMocks());

it("a signal during a poll queues exactly one more poll after it, never in parallel", async () => {
  const releases: Array<() => void> = [];
  const spy = vi.spyOn(globalThis, "fetch").mockImplementation(() => new Promise<Response>((resolve) => {
    releases.push(() => resolve(new Response(JSON.stringify({ unread: 2 }), { status: 200, headers: { "Content-Type": "application/json" } })));
  }));
  render(<NotificationBell open={() => {}} />);
  expect(spy).toHaveBeenCalledTimes(1);
  window.dispatchEvent(new CustomEvent(NOTIFICATIONS_CHANGED));
  window.dispatchEvent(new CustomEvent(NOTIFICATIONS_CHANGED));
  expect(spy).toHaveBeenCalledTimes(1);
  await act(async () => { releases[0](); });
  expect(spy).toHaveBeenCalledTimes(2);
  await act(async () => { releases[1](); });
  expect(spy).toHaveBeenCalledTimes(2);
});


it("opens over the screen: the latest with their links, a row opens its task, «Все уведомления» the page", async () => {
  const item = {
    id: "n-1", created_at: "2026-12-08T17:19:00", type: "ship", reference: "591К.3", read: false,
    title: "Разрешения упаковки: проект 591К.3", body: "КБ3: 150",
    link: { section: "intake", params: { q: "591К.3" }, label: "Открыть 591К.3 в «Приёмке с производства»" },
  };
  const calls: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = `${(init?.method ?? "GET").toUpperCase()} ${String(input)}`;
    calls.push(path);
    const body = path === "GET /api/notifications" ? { notifications: [item], unread: 1 } : { unread: path.startsWith("POST") ? 0 : 1 };
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  });
  window.history.replaceState({}, "", "/?section=stock");
  const all = vi.fn();
  render(<NotificationBell open={all} />);
  fireEvent.click(screen.getByRole("button", { name: /Уведомления/ }));
  const panel = await screen.findByRole("dialog", { name: "Уведомления" });
  expect(await within(panel).findByText("Открыть 591К.3 в «Приёмке с производства» →")).toBeInTheDocument();
  expect(window.location.search).toBe("?section=stock"); // over the screen, not instead of it
  fireEvent.click(within(panel).getByText("Разрешения упаковки: проект 591К.3"));
  expect(window.location.search).toBe("?section=intake&q=591%D0%9A.3");
  expect(screen.queryByRole("dialog", { name: "Уведомления" })).toBeNull();
  expect(screen.getByRole("button", { name: /Уведомления/ })).toHaveFocus(); // not <body>
  expect(calls).toContain("POST /api/notifications/read");

  fireEvent.click(screen.getByRole("button", { name: /Уведомления/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Все уведомления →" }));
  expect(all).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: /Уведомления/ }));
  await screen.findByRole("dialog", { name: "Уведомления" });
  // An Esc another layer already took (the Ctrl+K palette over the dropdown) does not close it too.
  const taken = new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true });
  taken.preventDefault();
  act(() => { document.dispatchEvent(taken); });
  expect(screen.getByRole("dialog", { name: "Уведомления" })).toBeInTheDocument();
  // A layer opened over it owns the next Esc as well.
  const over = document.createElement("div");
  over.setAttribute("data-esc-layer", "");
  document.body.appendChild(over);
  fireEvent.keyDown(document, { key: "Escape" });
  expect(screen.getByRole("dialog", { name: "Уведомления" })).toBeInTheDocument();
  over.remove();
  fireEvent.keyDown(document, { key: "Escape" });
  expect(screen.queryByRole("dialog", { name: "Уведомления" })).toBeNull();
  expect(screen.getByRole("button", { name: /Уведомления/ })).toHaveFocus();
});
