import { render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import type { Principal } from "./api";
import { installStaleBuildReload, isChunkLoadError, reloadOnceForStaleBuild, SectionErrorBoundary } from "./ErrorBoundary";

// A section that crashes while rendering (SHELL-01): the frame and its menu must survive.
vi.mock("./NotificationsPage", () => ({
  NotificationsPage: () => { throw new Error("сломанный раздел"); },
}));

const KEY = "erp.staleBuildReloadAt";
const STALE = "Failed to fetch dynamically imported module: https://erp.example.test/assets/MachinesPage-old.js";

afterEach(() => {
  vi.restoreAllMocks();
  window.sessionStorage.clear();
  window.history.replaceState({}, "", "/");
});

function Boom({ message }: { message: string }): never {
  throw new Error(message);
}

describe("SectionErrorBoundary", () => {
  it("shows the message with a reload button instead of a white page, logs the error, keeps what is outside", () => {
    const log = vi.spyOn(console, "error").mockImplementation(() => {});
    render(<><nav aria-label="Меню"><button>Склад</button></nav>
      <SectionErrorBoundary><Boom message="сломалось" /></SectionErrorBoundary></>);

    expect(screen.getByRole("alert")).toHaveTextContent("Раздел не открылся. Обновите страницу.");
    expect(screen.getByRole("button", { name: "Обновить страницу" })).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Меню" })).toBeInTheDocument();
    expect(log.mock.calls.some(([first]) => first === "ERP: раздел не открылся")).toBe(true);
  });

  it("clears the message when the user opens another section", () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const view = render(<SectionErrorBoundary resetKey="a"><Boom message="сломалось" /></SectionErrorBoundary>);
    expect(screen.getByRole("alert")).toBeInTheDocument();
    view.rerender(<SectionErrorBoundary resetKey="b"><p>Склад</p></SectionErrorBoundary>);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByText("Склад")).toBeInTheDocument();
  });

  it("a stale chunk after a reload in the last minute shows the message, no second reload", () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const recent = Date.now() - 5_000;
    window.sessionStorage.setItem(KEY, String(recent));
    render(<SectionErrorBoundary><Boom message={STALE} /></SectionErrorBoundary>);
    expect(screen.getByRole("alert")).toHaveTextContent("Раздел не открылся. Обновите страницу.");
    expect(window.sessionStorage.getItem(KEY)).toBe(String(recent));
  });

  it("keeps the app frame and its menu when a routed section throws", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const principal: Principal = {
      user: { id: "10000000-0000-0000-0000-000000000001", email: "staff@example.test", name: "Сотрудник", department: "КБ" },
      roles: ["operator"], access_level: "operator", permissions: { requests: "view", procurement: "view" },
    };
    window.history.replaceState({}, "", "/?section=notifications");
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const path = String(input);
      const body = path === "/api/auth/me" ? principal : path === "/api/notifications" ? { notifications: [], unread: 0 } : {};
      return new Response(JSON.stringify(body), { status: path.startsWith("/api/auth/ui") ? 404 : 200,
        headers: { "Content-Type": "application/json" } });
    });

    render(<App />);

    const main = await screen.findByRole("main");
    expect(await within(main).findByRole("alert")).toHaveTextContent("Раздел не открылся. Обновите страницу.");
    const nav = screen.getByRole("navigation", { name: "Основная навигация" });
    expect(within(nav).getAllByRole("button").length).toBeGreaterThan(0);
  });
});

describe("reload once onto the new build", () => {
  it("recognises a failed lazy chunk in Chrome, Firefox and Safari wording", () => {
    expect(isChunkLoadError(new TypeError(STALE))).toBe(true);
    expect(isChunkLoadError(new TypeError("error loading dynamically imported module: /assets/a.js"))).toBe(true);
    expect(isChunkLoadError(new TypeError("Importing a module script failed."))).toBe(true);
    expect(isChunkLoadError(new Error("Cannot read properties of undefined"))).toBe(false);
  });

  it("reloads the first time, not again within a minute, again after it", () => {
    const reload = vi.fn();
    const start = 1_800_000_000_000;
    expect(reloadOnceForStaleBuild(start, reload)).toBe(true);
    expect(reloadOnceForStaleBuild(start + 59_000, reload)).toBe(false);
    expect(reload).toHaveBeenCalledTimes(1);
    expect(reloadOnceForStaleBuild(start + 61_000, reload)).toBe(true);
    expect(reload).toHaveBeenCalledTimes(2);
  });

  it("never reloads when the tab cannot remember it did (no loop without storage)", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("blocked"); });
    const reload = vi.fn();
    expect(reloadOnceForStaleBuild(Date.now(), reload)).toBe(false);
    expect(reload).not.toHaveBeenCalled();
  });

  it("vite:preloadError reloads the tab once and lets the error reach the boundary", () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const target = new EventTarget() as unknown as Window;
    const reload = vi.fn();
    installStaleBuildReload(target, reload);
    const first = Object.assign(new Event("vite:preloadError", { cancelable: true }), { payload: new TypeError(STALE) });
    target.dispatchEvent(first);
    target.dispatchEvent(Object.assign(new Event("vite:preloadError", { cancelable: true }), { payload: new TypeError(STALE) }));
    expect(reload).toHaveBeenCalledTimes(1);
    expect(first.defaultPrevented).toBe(false);
  });
});
