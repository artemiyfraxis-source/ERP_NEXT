import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { UpdateBanner, UpdateFailure } from "./UpdateBanner";
import { DraftProvider, DraftStore } from "./formDrafts";
import { formatServerDateTime } from "./serverTime";

function serve(versions: Array<object | null>) {
  const queue = [...versions];
  const fetchMock = vi.fn(async () => {
    const body = queue.length > 1 ? queue.shift() : queue[0];
    return body ? new Response(JSON.stringify(body), { status: 200 }) : new Response("", { status: 404 });
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("UpdateBanner", () => {
  beforeEach(() => window.localStorage.clear());
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("lists what changed since the version this browser saw last, until dismissed", async () => {
    window.localStorage.setItem("erp.seenVersion", "old");
    serve([{ version: "new", date: "29.09.2026 22:00", news: ["#104 Что нового", "#103 Отгруженные"] }]);
    render(<UpdateBanner />);
    expect(await screen.findByText("Обновлено: 29.09.2026 22:00")).toBeInTheDocument();
    expect(screen.getByText("#104 Что нового")).toBeInTheDocument();
    fireEvent.click(screen.getByText("Понятно"));
    expect(screen.queryByRole("status")).toBeNull();
    expect(window.localStorage.getItem("erp.seenVersion")).toBe("new");
  });

  it("shows nothing without version.json (dev server, server deploy)", async () => {
    const fetchMock = serve([null]);
    render(<UpdateBanner />);
    await act(async () => { await Promise.resolve(); });
    expect(fetchMock).toHaveBeenCalled();
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("reloads an open tab on a new version once the user is idle", async () => {
    vi.useFakeTimers();
    const reload = vi.fn();
    vi.stubGlobal("location", { ...window.location, reload });
    window.localStorage.setItem("erp.seenVersion", "v1");
    serve([{ version: "v1", news: [] }, { version: "v2", news: ["#105 Новое"] }]);
    render(<UpdateBanner pollMs={1000} idleMs={3000} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(1500); });
    expect(reload).not.toHaveBeenCalled();
    await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
    expect(reload).toHaveBeenCalled();
  });

  it("never reloads under an open window; says why and reloads once the window is closed and the user idle", async () => {
    vi.useFakeTimers();
    const reload = vi.fn();
    vi.stubGlobal("location", { ...window.location, reload });
    serve([{ version: "v1", news: [] }, { version: "v2", news: [] }]);
    const windowLayer = document.createElement("div");
    windowLayer.setAttribute("data-page-window", "");
    document.body.append(windowLayer);
    render(<UpdateBanner pollMs={1000} idleMs={3000} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
    expect(reload).not.toHaveBeenCalled();
    expect(screen.getByRole("status")).toHaveTextContent("Доступна новая версия — страница обновится, когда вы закроете окно");
    fireEvent.click(screen.getByRole("button", { name: "Обновить сейчас" }));
    expect(reload).toHaveBeenCalledTimes(1);
    reload.mockClear();

    windowLayer.remove();
    await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
    expect(reload).toHaveBeenCalled();
  });

  it("waits 2 minutes without actions by default", async () => {
    vi.useFakeTimers();
    const reload = vi.fn();
    vi.stubGlobal("location", { ...window.location, reload });
    serve([{ version: "v1", news: [] }, { version: "v2", news: [] }]);
    render(<UpdateBanner pollMs={1000} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(100_000); });
    expect(reload).not.toHaveBeenCalled();
    expect(screen.getByRole("status")).toHaveTextContent("когда вы прервётесь на 2 минуты");
    await act(async () => { await vi.advanceTimersByTimeAsync(25_000); });
    expect(reload).toHaveBeenCalled();
  });

  it("waits while a form holds an unsent draft and reloads once it is empty", async () => {
    vi.useFakeTimers();
    const reload = vi.fn();
    vi.stubGlobal("location", { ...window.location, reload });
    serve([{ version: "v1", news: [] }, { version: "v2", news: [] }]);
    const store = new DraftStore();
    store.set("u1", "requests:form-v2", { creationKey: "k", header: {}, lines: [{ name: "Несохранённая позиция" }] });
    render(<DraftProvider store={store} userId="u1"><UpdateBanner pollMs={1000} idleMs={3000} /></DraftProvider>);
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
    expect(reload).not.toHaveBeenCalled();
    expect(screen.getByRole("status")).toHaveTextContent("когда вы закончите ввод");
    store.delete("u1", "requests:form-v2");
    await act(async () => { await vi.advanceTimersByTimeAsync(6000); });
    expect(reload).toHaveBeenCalled();
  });

  it("never reloads while a write is on its way, even when the user is idle", async () => {
    vi.useFakeTimers();
    const reload = vi.fn();
    vi.stubGlobal("location", { ...window.location, reload });
    const versions = [{ version: "v1", news: [] }, { version: "v2", news: [] }];
    let saved: (response: Response) => void = () => {};
    vi.stubGlobal("fetch", vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === "POST") return new Promise<Response>((resolve) => { saved = resolve; });
      return new Response(JSON.stringify(versions.length > 1 ? versions.shift() : versions[0]), { status: 200 });
    }));
    render(<UpdateBanner pollMs={1000} />);
    void window.fetch("/api/issues", { method: "POST" });
    await act(async () => { await vi.advanceTimersByTimeAsync(200_000); });
    expect(reload).not.toHaveBeenCalled();
    expect(screen.getByRole("status")).toHaveTextContent("когда вы закончите ввод");

    await act(async () => { saved(new Response("{}")); await vi.advanceTimersByTimeAsync(2_000); });
    expect(reload).toHaveBeenCalled();
  });

  it("a failed chunk of the old build (erp:stale-build) makes the reload pending before the next version poll", async () => {
    vi.useFakeTimers();
    const reload = vi.fn();
    vi.stubGlobal("location", { ...window.location, reload });
    serve([{ version: "v1", news: [] }, { version: "v2", news: [] }]);
    render(<UpdateBanner pollMs={60_000} idleMs={3000} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    act(() => { window.dispatchEvent(new Event("erp:stale-build")); });
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
    expect(reload).toHaveBeenCalled();
  });

  it("a chunk that failed while the server still serves this build: no «new version», no reload", async () => {
    vi.useFakeTimers();
    const reload = vi.fn();
    vi.stubGlobal("location", { ...window.location, reload });
    serve([{ version: "v1", news: [] }]);
    render(<UpdateBanner pollMs={60_000} idleMs={3000} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    act(() => { window.dispatchEvent(new Event("erp:stale-build")); });
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
    expect(reload).not.toHaveBeenCalled();
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("a chunk that failed for want of a connection does not reload into the browser's error page", async () => {
    vi.useFakeTimers();
    const reload = vi.fn();
    vi.stubGlobal("location", { ...window.location, reload });
    serve([{ version: "v1", news: [] }]);
    render(<UpdateBanner pollMs={60_000} idleMs={3000} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch"); }));
    act(() => { window.dispatchEvent(new Event("erp:stale-build")); });
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
    expect(reload).not.toHaveBeenCalled();
    expect(screen.queryByRole("status")).toBeNull();
  });
});

describe("UpdateFailure", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("shows why the auto-update failed and the tail of its log", async () => {
    const fetchMock = serve([{
      ok: false, kind: "update", at: "30.09.2026 14:05", retry: "повтор в 14:15",
      reason: "миграции базы: sqlite3.OperationalError: database is locked — база возвращена из копии",
      log: ["== Останавливаю API на порту 8022", "sqlite3.OperationalError: database is locked"],
    }]);
    render(<UpdateFailure />);
    expect(await screen.findByText("Обновление не установилось 30.09.2026 14:05:")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("database is locked — база возвращена из копии");
    expect(screen.getByRole("alert")).toHaveTextContent("повтор в 14:15");
    expect(screen.getByText(/== Останавливаю API на порту 8022/)).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith("/update-status.json", { cache: "no-store" });
  });

  it("prints the moment the server finished (UTC) as every other time of the ERP, not the server's own clock", async () => {
    serve([{ ok: false, kind: "update", at: "22.12.2026 04:00", finished_at: "2026-12-22T01:00:07Z", reason: "сборка" }]);
    render(<UpdateFailure />);
    const shown = formatServerDateTime("2026-12-22T01:00:07Z");
    expect(shown).toMatch(/^2\d\.12\.2026 \d\d:\d\d$/);
    expect(await screen.findByText(`Обновление не установилось ${shown}:`)).toBeInTheDocument();
    expect(screen.getByRole("alert").querySelector("pre")).toBeNull(); // the server's log is not in the answer
  });

  it("falls back to `at` when the finish time is missing or unreadable", async () => {
    serve([{ ok: false, at: "30.09.2026 14:05", finished_at: "?", reason: "сборка" }]);
    render(<UpdateFailure />);
    expect(await screen.findByText("Обновление не установилось 30.09.2026 14:05:")).toBeInTheDocument();
  });

  it("says so when updates do not download at all", async () => {
    serve([{ ok: false, kind: "fetch", reason: "обновления не скачиваются с GitHub больше 30 мин", log: "fatal: unable to access" }]);
    render(<UpdateFailure />);
    expect(await screen.findByText("Обновления не скачиваются:")).toBeInTheDocument();
    expect(screen.getByText("fatal: unable to access")).toBeInTheDocument();
  });

  it("shows nothing when there is no failure file or the last update went fine", async () => {
    const fetchMock = serve([null]);
    const { unmount } = render(<UpdateFailure />);
    await act(async () => { await Promise.resolve(); });
    expect(fetchMock).toHaveBeenCalled();
    expect(screen.queryByRole("alert")).toBeNull();
    unmount();
    serve([{ ok: true }]);
    render(<UpdateFailure />);
    await act(async () => { await Promise.resolve(); });
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("appears on the next poll when an update fails while the page is open", async () => {
    vi.useFakeTimers();
    serve([null, { ok: false, reason: "обновление не собралось (npm ci: EPERM)" }]);
    render(<UpdateFailure pollMs={1000} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(10); });
    expect(screen.queryByRole("alert")).toBeNull();
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    expect(screen.getByRole("alert")).toHaveTextContent("npm ci: EPERM");
    vi.useRealTimers();
  });
});
