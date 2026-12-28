import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { Suspense, useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { READ_DEADLINE_MS, type Principal } from "./api";
import { isChunkLoadError, rememberBuild, reloadOnceForStaleBuild, SectionErrorBoundary, STALE_BUILD_EVENT, watchStaleBuild } from "./ErrorBoundary";
import { DraftProvider, DraftStore } from "./formDrafts";
import { lazySection } from "./lazySection";

// A section whose chunk is gone: its import rejects with the browser's own words.
vi.mock("./OperationsPage", () => ({
  get OperationsPage(): never { throw new TypeError("Failed to fetch dynamically imported module: /assets/OperationsPage-old.js"); },
}));
vi.mock("./HarnessPage", () => ({
  get HarnessPage(): never { throw new TypeError("Failed to fetch dynamically imported module: /assets/HarnessPage-old.js"); },
}));
// A section that crashes while rendering (SHELL-01): the frame and its menu must survive.
vi.mock("./NotificationsPage", () => ({
  NotificationsPage: () => { throw new Error("сломанный раздел"); },
}));

const KEY = "erp.staleBuildReloadAt";
const STALE = "Failed to fetch dynamically imported module: https://erp.example.test/assets/MachinesPage-old.js";

/** `/version.json` of the server: a build, or no connection at all. */
function serveVersion(version: string | null) {
  vi.stubGlobal("fetch", vi.fn(async () => {
    if (version === null) throw new TypeError("Failed to fetch");
    return new Response(JSON.stringify({ version }), { status: 200 });
  }));
}

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  Reflect.deleteProperty(window.navigator, "onLine");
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

  it("a stale chunk of a lazy section reloads the tab once onto the new build", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    serveVersion("v2");
    const reload = stubReload();
    render(<SectionErrorBoundary><Boom message={STALE} /></SectionErrorBoundary>);
    await waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
  });

  it("a stale chunk again within a minute: «Вышла новая версия», no second reload, the button reloads", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    serveVersion("v2");
    rememberBuild("v1");
    const reload = stubReload();
    window.sessionStorage.setItem(KEY, String(Date.now() - 5_000));
    render(<SectionErrorBoundary><Boom message={STALE} /></SectionErrorBoundary>);
    expect(await screen.findByRole("alert")).toHaveTextContent("Вышла новая версия — обновите страницу");
    expect(screen.getByRole("alert")).not.toHaveTextContent("техотдел");
    expect(reload).not.toHaveBeenCalled();
    const button = screen.getByRole("button", { name: "Обновить страницу" });
    expect(button).toHaveClass("primary");
    fireEvent.click(button);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("a rejected dynamic import of a section: the message and its button, not a white page", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    serveVersion("v2");
    stubReload();
    window.sessionStorage.setItem(KEY, String(Date.now()));
    const Gone = lazySection(() => Promise.reject(new TypeError(STALE)), (module: { Page: () => null }) => module.Page);
    render(<><nav aria-label="Меню"><button>Склад</button></nav>
      <SectionErrorBoundary><Suspense fallback={<p className="empty">Загрузка…</p>}><Gone /></Suspense></SectionErrorBoundary></>);
    expect(screen.getByText("Загрузка…")).toBeInTheDocument();
    expect(await screen.findByRole("alert")).toHaveTextContent("Вышла новая версия — обновите страницу");
    expect(screen.getByRole("button", { name: "Обновить страницу" })).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Меню" })).toBeInTheDocument();
  });

  it("no connection: says so and does not reload into the browser's error page", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    serveVersion(null);
    const reload = stubReload();
    render(<SectionErrorBoundary><Boom message={STALE} /></SectionErrorBoundary>);
    expect(await screen.findByRole("alert")).toHaveTextContent("ERP не отвечает. Когда связь вернётся, откройте раздел ещё раз или обновите страницу.");
    expect(screen.getByRole("alert")).not.toHaveTextContent("новая версия");
    expect(reload).not.toHaveBeenCalled();
  });

  it("a hung connection: «Загрузка…» only until a read's deadline, then «ERP не отвечает» and no reload", async () => {
    vi.useFakeTimers();
    vi.spyOn(console, "error").mockImplementation(() => {});
    let signal: AbortSignal | undefined;
    vi.stubGlobal("fetch", vi.fn((_url: string, init?: RequestInit) => { signal = init?.signal ?? undefined; return new Promise<Response>(() => {}); }));
    const reload = stubReload();
    render(<SectionErrorBoundary><Boom message={STALE} /></SectionErrorBoundary>);
    await act(async () => { await vi.advanceTimersByTimeAsync(READ_DEADLINE_MS - 1); });
    expect(screen.getByText("Загрузка…")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
    await act(async () => { await vi.advanceTimersByTimeAsync(1); });
    expect(screen.getByRole("alert")).toHaveTextContent("ERP не отвечает");
    expect(signal?.aborted).toBe(true);
    expect(reload).not.toHaveBeenCalled();
  });

  it("the server still serves this tab's build: a failed load, not a «new version»", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    serveVersion("v1");
    rememberBuild("v1");
    stubReload();
    window.sessionStorage.setItem(KEY, String(Date.now()));
    render(<SectionErrorBoundary><Boom message={STALE} /></SectionErrorBoundary>);
    expect(await screen.findByRole("alert")).toHaveTextContent("Раздел не загрузился. Обновите страницу.");
  });

  it("an unsent form in the shell: no reload by itself, the person decides", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    serveVersion("v2");
    const reload = stubReload();
    const store = new DraftStore();
    store.set("u1", "requests:form-v2", { creationKey: "k", header: {}, lines: [{ name: "Несохранённая позиция" }] });
    render(<DraftProvider store={store} userId="u1"><SectionErrorBoundary><Boom message={STALE} /></SectionErrorBoundary></DraftProvider>);
    expect(await screen.findByText("Вышла новая версия — обновите страницу")).toBeInTheDocument();
    expect(screen.getByText(/Есть неотправленный ввод: при обновлении страницы он может пропасть/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Обновить страницу" })).toHaveClass("secondary");
    expect(reload).not.toHaveBeenCalled();
  });

  it("the warning about unsent input stands next to the button before the server has answered", () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(() => {})));
    const store = new DraftStore();
    store.set("u1", "spec-unsaved:614К.1", [{ name: "строка" }]);
    // The shell is up before a section is opened.
    const shell = (node: React.ReactNode) => <DraftProvider store={store} userId="u1"><SectionErrorBoundary>{node}</SectionErrorBoundary></DraftProvider>;
    const view = render(shell(<p>Главная</p>));
    view.rerender(shell(<Boom message={STALE} />));
    expect(screen.getByRole("alert")).toHaveTextContent("Есть неотправленный ввод");
    expect(screen.getByRole("button", { name: "Обновить страницу" })).toBeInTheDocument();
  });

  const frame = (key: string, node: React.ReactNode) =>
    <SectionErrorBoundary resetKey={key}><Suspense fallback={<p className="empty">Загрузка…</p>}>{node}</Suspense></SectionErrorBoundary>;
  const Page = () => <h1>Склад открылся</h1>;

  it("a failed section asks again the next time it is opened, once — no reload and no loop", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    serveVersion("v1");
    rememberBuild("v1");
    window.sessionStorage.setItem(KEY, String(Date.now()));
    const load = vi.fn<() => Promise<{ Page: typeof Page }>>().mockRejectedValueOnce(new TypeError(STALE)).mockResolvedValue({ Page });
    const Section = lazySection(load, (module) => module.Page);
    const view = render(frame("a", <Section />));
    expect(await screen.findByRole("alert")).toHaveTextContent("Раздел не загрузился. Обновите страницу.");
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(load).toHaveBeenCalledTimes(1);
    view.rerender(frame("b", <Section />));
    expect(await screen.findByRole("heading")).toHaveTextContent("Склад открылся");
    expect(load).toHaveBeenCalledTimes(2);
  });

  it("without a connection the chunk is not asked for at all (the browser would remember the failure)", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    serveVersion(null);
    const reload = stubReload();
    Object.defineProperty(window.navigator, "onLine", { configurable: true, get: () => false });
    const load = vi.fn(async () => ({ Page }));
    const Section = lazySection(load, (module) => module.Page);
    const view = render(frame("a", <Section />));
    expect(await screen.findByRole("alert")).toHaveTextContent("ERP не отвечает");
    expect(load).not.toHaveBeenCalled();
    expect(reload).not.toHaveBeenCalled();
    Object.defineProperty(window.navigator, "onLine", { configurable: true, get: () => true });
    view.rerender(frame("b", <Section />));
    expect(await screen.findByRole("heading")).toHaveTextContent("Склад открылся");
    expect(load).toHaveBeenCalledTimes(1);
  });

  it("the harness screen sees the shell's unsent form: a missing chunk does not reload it away", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const principal: Principal = {
      user: { id: "10000000-0000-0000-0000-000000000001", email: "staff@example.test", name: "Сотрудник", department: "КБ" },
      roles: ["operator"], access_level: "operator", permissions: { projects: "edit" },
    };
    window.sessionStorage.setItem(`erp.drafts:${principal.user.id}`, JSON.stringify({ build: "x", entries: {
      "requests:form-v2": { schema: "1", value: { creationKey: "k", header: {}, lines: [{ name: "Несохранённая позиция" }] } },
    } }));
    window.history.replaceState({}, "", "/?section=projects&project=614&harness=1");
    const reload = stubReload();  // a snapshot of the address: after the move to the harness
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const path = String(input);
      return new Response(JSON.stringify(path === "/api/auth/me" ? principal : path === "/version.json" ? { version: "v2" } : {}),
        { status: path.startsWith("/api/auth/ui") ? 404 : 200, headers: { "Content-Type": "application/json" } });
    });
    render(<App />);
    expect(await screen.findByText("Вышла новая версия — обновите страницу")).toBeInTheDocument();
    expect(screen.getByText(/Есть неотправленный ввод/)).toBeInTheDocument();
    expect(reload).not.toHaveBeenCalled();
  });

  it("an answer that comes after another section was opened reloads nothing", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    let answer: (response: Response) => void = () => {};
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>((resolve) => { answer = resolve; })));
    const reload = stubReload();
    const view = render(<SectionErrorBoundary resetKey="a"><Boom message={STALE} /></SectionErrorBoundary>);
    view.rerender(<SectionErrorBoundary resetKey="b"><p>Склад</p></SectionErrorBoundary>);
    await act(async () => { answer(new Response(JSON.stringify({ version: "v2" }), { status: 200 })); });
    expect(reload).not.toHaveBeenCalled();
    expect(screen.getByText("Склад")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("the menu stays when the chunk of the section opened in the app is gone", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    window.sessionStorage.setItem(KEY, String(Date.now()));
    const principal: Principal = {
      user: { id: "10000000-0000-0000-0000-000000000001", email: "staff@example.test", name: "Сотрудник", department: "КБ" },
      roles: ["admin"], access_level: "admin", permissions: { operations: "edit" },
    };
    window.history.replaceState({}, "", "/?section=operations");
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const path = String(input);
      const body = path === "/api/auth/me" ? principal : path === "/api/notifications" ? { notifications: [], unread: 0 }
        : path === "/version.json" ? { version: "v2" } : {};
      return new Response(JSON.stringify(body), { status: path.startsWith("/api/auth/ui") ? 404 : 200,
        headers: { "Content-Type": "application/json" } });
    });

    render(<App />);

    const main = await screen.findByRole("main");
    expect(await within(main).findByRole("alert")).toHaveTextContent("Вышла новая версия — обновите страницу");
    expect(within(main).getByRole("button", { name: "Обновить страницу" })).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Основная навигация" })).toBeInTheDocument();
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

  it("and in the legacy bundle's SystemJS wording (ТСД, Chrome 70)", () => {
    const doc = "https://github.com/systemjs/systemjs/blob/main/docs/errors.md";
    expect(isChunkLoadError(new Error(`/assets/a-legacy.js (SystemJS ${doc}#3)`))).toBe(true);
    expect(isChunkLoadError(new Error(`404, Not Found, /assets/a-legacy.js (SystemJS ${doc}#7)`))).toBe(true);
    expect(isChunkLoadError(new Error(`Module did not instantiate (SystemJS ${doc}#2)`))).toBe(false);
    expect(isChunkLoadError(new Error(`(SystemJS ${doc}#31)`))).toBe(false);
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
