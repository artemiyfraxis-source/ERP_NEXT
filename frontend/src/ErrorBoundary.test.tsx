import { fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import type { Principal } from "./api";
import { isChunkLoadError, reloadOnceForStaleBuild, SectionErrorBoundary, STALE_BUILD_EVENT, watchStaleBuild } from "./ErrorBoundary";

// A section that crashes while rendering (SHELL-01): the frame and its menu must survive.
vi.mock("./NotificationsPage", () => ({
  NotificationsPage: () => { throw new Error("сломанный раздел"); },
}));

const KEY = "erp.staleBuildReloadAt";
const STALE = "Failed to fetch dynamically imported module: https://erp.example.test/assets/MachinesPage-old.js";

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.sessionStorage.clear();
  window.history.replaceState({}, "", "/");
});

function Boom({ message }: { message: string }): never {
  throw new Error(message);
}

function stubReload() {
  const reload = vi.fn();
  vi.stubGlobal("location", { ...window.location, reload });
  return reload;
}

// Vite's preload helper (vite/dist/node/chunks/node.js, handlePreloadError): the event first, then the error
// goes to the caller unless a listener called preventDefault.
async function vitePreload<T>(load: () => Promise<T>): Promise<T> {
  try {
    return await load();
  } catch (error) {
    const event = Object.assign(new Event("vite:preloadError", { cancelable: true }), { payload: error });
    window.dispatchEvent(event);
    if (!event.defaultPrevented) throw error;
    return undefined as T;
  }
}

describe("SectionErrorBoundary", () => {
  it("a bug in a section: the error, its time and «Сообщите в техотдел»; the reload is only a secondary action", () => {
    const log = vi.spyOn(console, "error").mockImplementation(() => {});
    const reload = stubReload();
    render(<><nav aria-label="Меню"><button>Склад</button></nav>
      <SectionErrorBoundary><Boom message="сломалось" /></SectionErrorBoundary></>);

    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Раздел не открылся из-за ошибки. Сообщите в техотдел");
    expect(alert.textContent).toMatch(/время ошибки \d{2}\.\d{2} \d{2}:\d{2}:\d{2}/);
    expect(screen.getByRole("button", { name: "Обновить страницу" })).toHaveClass("secondary");
    expect(screen.getByRole("navigation", { name: "Меню" })).toBeInTheDocument();
    expect(reload).not.toHaveBeenCalled();
    expect(log.mock.calls.some(([first]) => first === "ERP: раздел не открылся")).toBe(true);
  });

  it("a stale chunk of a lazy section reloads the tab once onto the new build", () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const reload = stubReload();
    render(<SectionErrorBoundary><Boom message={STALE} /></SectionErrorBoundary>);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("a stale chunk again within a minute: «Обновите страницу», no second reload", () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const reload = stubReload();
    window.sessionStorage.setItem(KEY, String(Date.now() - 5_000));
    render(<SectionErrorBoundary><Boom message={STALE} /></SectionErrorBoundary>);
    expect(screen.getByRole("alert")).toHaveTextContent("Раздел не открылся. Обновите страницу.");
    expect(screen.getByRole("alert")).not.toHaveTextContent("техотдел");
    expect(screen.getByRole("button", { name: "Обновить страницу" })).toHaveClass("primary");
    expect(reload).not.toHaveBeenCalled();
  });

  it("clears the message when the user opens another section", () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const view = render(<SectionErrorBoundary resetKey="a"><Boom message="сломалось" /></SectionErrorBoundary>);
    expect(screen.getByRole("alert")).toBeInTheDocument();
    view.rerender(<SectionErrorBoundary resetKey="b"><p>Склад</p></SectionErrorBoundary>);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByText("Склад")).toBeInTheDocument();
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
    expect(await within(main).findByRole("alert")).toHaveTextContent("Раздел не открылся из-за ошибки. Сообщите в техотдел");
    const nav = screen.getByRole("navigation", { name: "Основная навигация" });
    expect(within(nav).getAllByRole("button").length).toBeGreaterThan(0);
  });
});

describe("a failed chunk outside a section", () => {
  it("an import() in a button handler: no reload, the caller's own error shows, the tab learns of the new build", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const reload = stubReload();
    const stale = vi.fn();
    window.addEventListener(STALE_BUILD_EVENT, stale);
    const stop = watchStaleBuild(window);
    function Generator() {
      const [error, setError] = useState("");
      const [name, setName] = useState("");
      const generate = async () => {
        try {
          await vitePreload(() => Promise.reject(new TypeError(STALE)));
        } catch {
          setError("Генератор не загрузился — данные формы сохранены");
        }
      };
      return <><input aria-label="Изделие" value={name} onChange={(event) => setName(event.target.value)} />
        <button onClick={() => void generate()}>Сформировать</button>{error && <p role="alert">{error}</p>}</>;
    }
    render(<Generator />);
    fireEvent.change(screen.getByLabelText("Изделие"), { target: { value: "713К.4" } });
    fireEvent.click(screen.getByRole("button", { name: "Сформировать" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Генератор не загрузился");
    expect(screen.getByLabelText("Изделие")).toHaveValue("713К.4");
    expect(reload).not.toHaveBeenCalled();
    expect(stale).toHaveBeenCalledTimes(1);
    stop();
    window.removeEventListener(STALE_BUILD_EVENT, stale);
  });

  it("never cancels Vite's error: the caller's catch always runs", () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const target = new EventTarget() as unknown as Window;
    watchStaleBuild(target);
    const event = Object.assign(new Event("vite:preloadError", { cancelable: true }), { payload: new TypeError(STALE) });
    target.dispatchEvent(event);
    expect(event.defaultPrevented).toBe(false);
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
});
