import { act, render } from "@testing-library/react";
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
