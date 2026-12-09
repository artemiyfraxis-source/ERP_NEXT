import { afterEach, expect, it, vi } from "vitest";
import {
  ApiError,
  CONNECTION_RESTORED_EVENT,
  NO_CONNECTION,
  NetworkError,
  SESSION_CHECK_EVENT,
  api,
  failureText,
  parkedReads,
  setSessionUser,
  settleParked,
} from "./api";

/* The shell's session guard in api.ts (walk 08.12: SHELL-03, SHELL-04, SHELL-05). */

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

afterEach(() => {
  setSessionUser(null);
  vi.restoreAllMocks();
});

it("names the shown person on every request", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ ok: true }));
  await api("/api/stock");
  expect(new Headers(fetch.mock.calls[0][1]?.headers).has("X-ERP-User")).toBe(false);
  setSessionUser("user-a");
  await api("/api/stock", { method: "POST", body: "{}" });
  expect(new Headers(fetch.mock.calls[1][1]?.headers).get("X-ERP-User")).toBe("user-a");
});

it("a read refused with 401 waits for the sign-in and goes again for the same person (SHELL-03)", async () => {
  setSessionUser("user-a");
  let signedIn = false;
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => signedIn ? json({ lots: 11 }) : json({ detail: "Требуется вход в ERP" }, 401));
  const read = api<{ lots: number }>("/api/warehouse/lots");
  await flush();
  expect(parkedReads()).toBe(1);
  signedIn = true;
  settleParked(true);
  await expect(read).resolves.toEqual({ lots: 11 });
  expect(parkedReads()).toBe(0);
});

it("a waiting read fails when someone else signs in or the person signs out", async () => {
  setSessionUser("user-a");
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ detail: "Требуется вход в ERP" }, 401));
  const first = api("/api/warehouse/lots");
  await flush();
  settleParked(false);
  await expect(first).rejects.toMatchObject({ status: 401 });
  const second = api("/api/warehouse/lots");
  await flush();
  setSessionUser(null);
  await expect(second).rejects.toBeInstanceOf(ApiError);
});

it("a waiting read is dropped when its screen cancels it", async () => {
  setSessionUser("user-a");
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ detail: "Требуется вход в ERP" }, 401));
  const controller = new AbortController();
  const read = api("/api/warehouse/lots", { signal: controller.signal });
  await flush();
  controller.abort();
  await expect(read).rejects.toMatchObject({ name: "AbortError" });
  expect(parkedReads()).toBe(0);
});

it("writes and «who am I» never wait: the form keeps its input and shows the refusal", async () => {
  setSessionUser("user-a");
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ detail: "Требуется вход в ERP" }, 401));
  await expect(api("/api/warehouse/lots", { method: "POST", body: "{}" })).rejects.toMatchObject({ status: 401 });
  await expect(api("/api/auth/me")).rejects.toMatchObject({ status: 401 });
  expect(parkedReads()).toBe(0);
});

it("a request for a person the session no longer holds asks the shell to check (SHELL-04)", async () => {
  setSessionUser("user-a");
  const check = vi.fn();
  window.addEventListener(SESSION_CHECK_EVENT, check);
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ detail: { code: "session_changed", message: "Вошёл другой" } }, 409));
  const write = api("/api/warehouse/move", { method: "POST", body: "{}" });
  await expect(write).rejects.toMatchObject({ status: 409, message: "Вошёл другой" });
  const read = api("/api/warehouse/lots");
  await flush();
  expect(check).toHaveBeenCalledTimes(2);
  expect(parkedReads()).toBe(1);
  settleParked(false);
  await expect(read).rejects.toBeInstanceOf(ApiError);
  window.removeEventListener(SESSION_CHECK_EVENT, check);
});

it("no connection is said in Russian, and the next answer says the server is back (SHELL-05)", async () => {
  const restored = vi.fn();
  window.addEventListener(CONNECTION_RESTORED_EVENT, restored);
  const fetch = vi.spyOn(globalThis, "fetch").mockRejectedValueOnce(new TypeError("Failed to fetch"));
  const failure = await api("/api/warehouse/lots").catch((reason: unknown) => reason);
  expect(failure).toBeInstanceOf(NetworkError);
  expect(failure).toBeInstanceOf(TypeError);
  expect((failure as Error).message).toBe(NO_CONNECTION);
  expect(failureText(failure, "")).toBe(NO_CONNECTION);
  expect(restored).not.toHaveBeenCalled();
  fetch.mockResolvedValueOnce(json({ unread: 0 }));
  await api("/api/notifications/unread");
  expect(restored).toHaveBeenCalledTimes(1);
  fetch.mockResolvedValueOnce(json({ unread: 0 }));
  await api("/api/notifications/unread");
  expect(restored).toHaveBeenCalledTimes(1);
  window.removeEventListener(CONNECTION_RESTORED_EVENT, restored);
});

it("a read the server keeps refusing fails after a few sign-ins instead of going round forever", async () => {
  setSessionUser("user-a");
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ detail: { code: "session_changed", message: "Вошёл другой" } }, 409));
  const read = api("/api/warehouse/lots");
  for (let round = 0; round < 3; round += 1) {
    await flush();
    expect(parkedReads()).toBe(1);
    settleParked(true);
  }
  await expect(read).rejects.toMatchObject({ status: 409 });
});
