import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
// «Оборудование» App грузит лениво: первый такой переход иначе переводит весь модуль внутри 5-секундного findBy* и под
// нагрузкой не укладывается. Импорт заранее — это время уходит в загрузку файла тестов.
import "./MachinesPage";
import { AUTH_REQUIRED_EVENT, type Principal } from "./api";
import { forgetPersonalViews, loadPersonalViews, SAVE_DELAY, savePersonalView } from "./personalViews";
import { forgetScanDevice, loadScanDevice } from "./ScanAgent";
import { openPlace } from "./navigation";
import { useUnsavedGuard } from "./EditSection";
import { machineLink } from "./ProjectEtk";

const principal: Principal = {
  user: {
    id: "10000000-0000-0000-0000-000000000001",
    email: "staff@example.test",
    name: "Сотрудник",
    department: "КБ",
  },
  roles: ["operator"],
  access_level: "operator",
  permissions: { requests: "view", procurement: "view" },
};

// Access levels (owner 04.10.2026): the level key travels in `roles` and `access_level`; the screens read sections only.
const as = (level: string, permissions: Principal["permissions"], extra: Partial<Principal> = {}): Principal =>
  ({ ...principal, roles: [level], access_level: level, permissions, ...extra });

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

afterEach(() => {
  // First unmount the app: its cleanup puts back the `history.pushState/replaceState` it captured at mount. Left for the
  // setup file's `cleanup()` (which runs after this hook) it would put back the spy of THIS test after `restoreAllMocks`
  // restored the original — the next test's `spyOn` then reused that spy with the previous test's calls.
  cleanup();
  forgetPersonalViews();
  forgetScanDevice();
  vi.useRealTimers();
  vi.restoreAllMocks();
  window.localStorage.clear();
  window.history.replaceState({}, "", "/");
});

function serveCollapsibleSidebar(person = principal) {
  vi.spyOn(globalThis, "fetch").mockImplementation(async input => {
    if (String(input) === "/api/auth/me") return json(person);
    if (String(input) === "/api/auth/ui-settings") return json({ views: {} });
    return json({}, 404);
  });
}

it("collapses sidebar blocks and restores the viewer's preference after remount", async () => {
  serveCollapsibleSidebar();
  const first = render(<App />);
  const nav = await screen.findByRole("navigation", { name: "Основная навигация" });
  const supply = within(nav).getByRole("button", { name: "Снабжение" });
  expect(supply).toHaveAttribute("aria-expanded", "true");
  fireEvent.click(supply);
  expect(supply).toHaveAttribute("aria-expanded", "false");
  expect(within(nav).queryByRole("button", { name: "Первичная документация" })).toBeNull();
  expect(within(nav).queryByRole("button", { name: "Документация" })).toBeNull();
  first.unmount();
  render(<App />);
  const restored = await screen.findByRole("navigation", { name: "Основная навигация" });
  const toggle = within(restored).getByRole("button", { name: "Снабжение" });
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  fireEvent.click(toggle);
  expect(within(restored).getByRole("button", { name: "Первичная документация" })).toBeVisible();
});

it.each(["/?section=primarydocs&tab=upd&upd=u42", "/?block=supply"])
  ("forces the current sidebar block open for %s without overwriting the saved collapse", async address => {
    window.localStorage.setItem(`erp-sidebar-open:${principal.user.id}`, '[]');
    window.history.replaceState({}, "", address);
    serveCollapsibleSidebar();
    render(<App />);
    const nav = await screen.findByRole("navigation", { name: "Основная навигация" });
    const supply = within(nav).getByRole("button", { name: "Снабжение" });
    expect(supply).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(supply);
    expect(supply).toHaveAttribute("aria-expanded", "true");
    expect(within(nav).getByRole("button", { name: "Первичная документация" })).toBeVisible();
    if (address.includes("upd=")) expect(new URLSearchParams(window.location.search).get("upd")).toBe("u42");
    fireEvent.click(within(nav).getByRole("button", { name: "Главная" }));
    expect(supply).toHaveAttribute("aria-expanded", "false");
  });

it("keeps commands searchable through Ctrl+K while their sidebar block is collapsed", async () => {
  serveCollapsibleSidebar();
  render(<App />);
  const nav = await screen.findByRole("navigation", { name: "Основная навигация" });
  fireEvent.click(within(nav).getByRole("button", { name: "Снабжение" }));
  fireEvent.keyDown(document.body, { key: "k", code: "KeyK", ctrlKey: true });
  const search = await screen.findByRole("dialog", { name: "Поиск" });
  fireEvent.change(within(search).getByRole("combobox"), { target: { value: "Первичная документация" } });
  expect(await within(search).findByRole("option", { name: /Первичная документация/ })).toBeInTheDocument();
});

it("keeps sidebar preferences separate when another employee signs in", async () => {
  window.localStorage.setItem(`erp-sidebar-collapsed:${principal.user.id}`, '["supply"]');
  serveCollapsibleSidebar({ ...principal, user: { ...principal.user, id: "other-viewer" } });
  render(<App />);
  const nav = await screen.findByRole("navigation", { name: "Основная навигация" });
  expect(within(nav).getByRole("button", { name: "Снабжение" })).toHaveAttribute("aria-expanded", "true");
});

const journalGrants = [undefined, "view", "edit"] as const;
it.each(journalGrants.flatMap(production => journalGrants.flatMap(myops => journalGrants.map(warehouse => ({ production, myops, warehouse })))))
  ("replaces the authenticated legacy journal route for grants %j", async grants => {
    const person = as("operator", Object.fromEntries(Object.entries(grants).filter(([, mode]) => mode)) as Principal["permissions"]);
    const calls: string[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async input => {
      const path = String(input); calls.push(path);
      if (path === "/api/auth/me") return json(person);
      if (path.includes("/manual-jobs?")) return json({ rows: [], can_edit: false, can_issue: false, can_decide: false, waiting_count: 0 });
      if (path === "/api/production/machines") return json({ rows: [], now: "2026-11-23T10:00:00+01:00" });
      return json({}, 404);
    });
    window.history.replaceState({}, "", "/?section=manualjobs&equipment_id=u19&date_from=2026-10-01&date_to=2026-10-31&waiting=false&q=Проба");
    const replace = vi.spyOn(window.history, "replaceState");
    const push = vi.spyOn(window.history, "pushState");
    render(<App />);
    const destination = grants.production || grants.myops ? "machines" : grants.warehouse ? "stock" : null;
    if (!destination) {
      expect(await screen.findByRole("alert")).toHaveTextContent("Журнал работ вам не открыт.");
      expect(new URLSearchParams(window.location.search).get("section")).toBe("manualjobs");
      expect(calls.some(path => path.includes("/manual-jobs"))).toBe(false);
      expect(replace).not.toHaveBeenCalled();
    } else {
      await screen.findByRole("heading", { name: destination === "machines" ? "Оборудование" : "Материал работ" });
      const params = new URLSearchParams(window.location.search);
      expect(params.get("section")).toBe(destination);
      expect(params.get("view")).toBe(destination === "machines" ? "journal" : "work-materials");
      expect(params.get("equipment_id")).toBe("u19");
      expect(params.get("date_from")).toBe("2026-10-01");
      expect(params.get("date_to")).toBe("2026-10-31");
      expect(params.get("waiting")).toBe("false");
      expect(params.get("q")).toBe("Проба");
      expect(replace).toHaveBeenCalled();
    }
    expect(push).not.toHaveBeenCalled();
    expect(vi.mocked(globalThis.fetch).mock.calls.every(([, init]) => !init?.method || init.method === "GET")).toBe(true);
    expect(screen.queryByRole("button", { name: "Ручная работа" })).not.toBeInTheDocument();
  });

it.each(["admin", "superadmin"])("replaces legacy journal links for full access %s", async level => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async input => String(input) === "/api/auth/me"
    ? json(as(level, {})) : json({}, 404));
  window.history.replaceState({}, "", "/?section=manualjobs");
  render(<App />);
  await screen.findByRole("heading", { name: "Оборудование" });
  expect(new URLSearchParams(window.location.search).get("view")).toBe("journal");
});

it("waits for authentication before resolving a legacy journal link", async () => {
  let authenticate!: (response: Response) => void;
  vi.spyOn(globalThis, "fetch").mockImplementation(async input => String(input) === "/api/auth/me"
    ? new Promise<Response>(resolve => { authenticate = resolve; }) : json({}, 404));
  window.history.replaceState({}, "", "/?section=manualjobs");
  render(<App />);
  expect(new URLSearchParams(window.location.search).get("section")).toBe("manualjobs");
  await act(async () => authenticate(json(as("operator", { myops: "view" }))));
  await screen.findByRole("heading", { name: "Оборудование" });
  expect(new URLSearchParams(window.location.search).get("view")).toBe("journal");
});

it("resolves a legacy link reached through Back without pushing a new history entry", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async input => String(input) === "/api/auth/me"
    ? json(as("operator", { warehouse: "view" }))
    : String(input).includes("/manual-jobs?") ? json({ rows: [], can_edit: false }) : json({}, 404));
  render(<App />);
  await screen.findByText("Добрый день, Сотрудник");
  window.history.replaceState({}, "", "/?section=manualjobs");
  const push = vi.spyOn(window.history, "pushState");
  fireEvent(window, new PopStateEvent("popstate"));
  await screen.findByRole("heading", { name: "Материал работ" });
  expect(new URLSearchParams(window.location.search).get("view")).toBe("work-materials");
  expect(push).not.toHaveBeenCalled();
});

it("preserves exact equipment source parameters on reload and popstate, and clears them on menu navigation", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async input => {
    if (String(input) === "/api/auth/me") return json(as("operator", { myops: "view" }));
    if (String(input) === "/api/production/machines") return json({ rows: [], now: "2026-11-23T10:00:00+01:00" });
    return json({}, 404);
  });
  const action: Parameters<typeof machineLink>[0] = { equipment_id: "u19", task_id: "t1", operation_id: "o1", etk_position: 2,
    inventory_number: "ОБ.019", display_name: "Резка", model: null, card_kind: "ob019", source: null,
    connectivity: { state: "ok", fresh: true, last_seen: null }, open_permitted: true, load_permitted: true,
    can_open: true, can_load: true, blocker: null };
  window.history.replaceState({}, "", machineLink(action, true));
  render(<App />);
  await screen.findByRole("heading", { name: "Оборудование" });
  expect(new URLSearchParams(window.location.search).get("etk_position")).toBe("2");
  const params = new URLSearchParams(machineLink({ ...action, equipment_id: "u99", task_id: "t2", operation_id: "o2", etk_position: 7 }, true));
  params.delete("section");
  const source = { ...Object.fromEntries(params), group_id: "g2", member_id: "m2" };
  act(() => openPlace("machines", source));
  for (const [key, value] of Object.entries(source)) expect(new URLSearchParams(window.location.search).get(key)).toBe(value);
  expect(fetch.mock.calls.every(([, init]) => !init?.method || init.method === "GET")).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Главная" }));
  for (const key of Object.keys(source)) expect(new URLSearchParams(window.location.search).has(key)).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "Оборудование" }));
  await screen.findByRole("heading", { name: "Оборудование" });
  expect(screen.queryByText("Ссылка на задание неполная — откройте станок из инструкции заново")).not.toBeInTheDocument();
  for (const key of Object.keys(source)) expect(new URLSearchParams(window.location.search).has(key)).toBe(false);
});

it.each([404, 403, 503])("explains unavailable setup deep links (%s) without fetching task data", async (status) => {
  const requests: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async input => {
    const path = String(input); requests.push(path);
    if (path === "/api/auth/me") return json({ ...principal, permissions: { ...principal.permissions, eqsetup: "edit" } });
    if (path.endsWith("/equipment-setup/viewer")) return json({ detail: "Сервис временно недоступен" }, status);
    return json({}, 404);
  });
  window.history.replaceState({}, "", "/?section=equipmentsetup");
  render(<App />);
  const text = status === 404 ? "Наладка оборудования ещё не включена." : status === 403 ? "Наладка недоступна этому сотруднику." : "Сервис временно недоступен";
  expect(await screen.findByText(text)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Наладка оборудования" })).not.toBeInTheDocument();
  expect(requests.some(path => path.endsWith("/equipment-setup/tasks"))).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "Проверить снова" }));
  await waitFor(() => expect(requests.filter(path => path.endsWith("/equipment-setup/viewer"))).toHaveLength(2));
});

it("does not ask the server about setup without «Наладка оборудования» (eqsetup)", async () => {
  const requests: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async input => {
    const path = String(input); requests.push(path);
    if (path === "/api/auth/me") return json(principal);
    return json({}, 404);
  });
  window.history.replaceState({}, "", "/?section=equipmentsetup");
  render(<App />);
  expect(await screen.findByText("Наладка недоступна этому сотруднику.")).toBeInTheDocument();
  expect(requests.some(path => path.includes("/equipment-setup/"))).toBe(false);
});

it("opens «Оборудование» for the old setup link of a person who sees it", async () => {
  const viewed = as("admin", {}, { viewing: { viewer: { id: "v", name: "Другой сотрудник" }, until: null } });
  vi.spyOn(globalThis, "fetch").mockImplementation(async input => {
    const path = String(input);
    if (path === "/api/auth/me") return json(viewed);
    if (path.endsWith("/equipment-setup/viewer")) return json({ actor_id: principal.user.id, site: "ЖУК", can_assign: true, writable: false });
    if (path.includes("/equipment-setup/tasks") || path.includes("/equipment-setup/machines")) return json({ items: [], limit: 200, offset: 0 });
    if (path === "/api/production/tasks") return json({ tasks: [], next_cursor: null });
    return json({}, 404);
  });
  window.history.replaceState({}, "", "/?section=equipmentsetup");
  render(<App />);
  // «Наладка оборудования» is the tab «Запросы на наладку» of «Оборудование» (owner 19.11.2026): its old link opens it.
  expect(await screen.findByRole("heading", { name: "Оборудование" })).toBeInTheDocument();
  const tab = await screen.findByRole("tab", { name: "Запросы на наладку" });
  expect(tab).toHaveAttribute("aria-selected", "true");
  expect(await screen.findByText(/Нет заданий наладки\. Мастер назначает наладку/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Наладка оборудования" })).not.toBeInTheDocument();
});

it("discards setup discovery from the previous principal when admin mode changes", async () => {
  const base = as("operator", { eqsetup: "edit" }, { can_admin_mode: true, admin_mode: false });
  let releaseOld!: (value: Response) => void;
  const oldViewer = new Promise<Response>(resolve => { releaseOld = resolve; });
  let calls = 0;
  vi.spyOn(globalThis, "fetch").mockImplementation(async input => {
    const path = String(input);
    if (path === "/api/auth/me") return json(base);
    if (path === "/api/auth/admin-mode") return json({ ...base, admin_mode: true });
    if (path.endsWith("/equipment-setup/viewer")) return ++calls === 1 ? oldViewer : json({ detail: "Недоступно" }, 403);
    return json({}, 404);
  });
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Режим админа" }));
  await waitFor(() => expect(calls).toBe(2));
  await act(async () => releaseOld(json({ actor_id: base.user.id, site: "ЦАР", can_assign: true, writable: true })));
  expect(screen.queryByRole("button", { name: "Наладка оборудования" })).not.toBeInTheDocument();
});

it("binds personal settings to the authenticated account and cancels pending writes before logout changes the cookie", async () => {
  let finishLogout!: (response: Response) => void;
  const logout = new Promise<Response>((resolve) => { finishLogout = resolve; });
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(principal);
    if (path === "/api/auth/logout") return logout;
    if (path === "/api/auth/login-staff") return json({ staff: [] });
    if (path === "/api/auth/ui-settings") return json({ views: { plan: { hidden: [] } } });
    return json({}, 404);
  });
  render(<App />);
  await screen.findByText("Добрый день, Сотрудник");
  expect(await loadPersonalViews(principal.user.id)).toEqual({ plan: { hidden: [] } });
  vi.useFakeTimers();
  savePersonalView("plan", { hidden: ["customer"] }, SAVE_DELAY, principal.user.id);
  fireEvent.click(screen.getByRole("button", { name: "Выйти" }));
  await act(() => vi.advanceTimersByTimeAsync(SAVE_DELAY));
  expect(fetch.mock.calls.filter(([input, init]) => String(input).startsWith("/api/auth/ui-settings/") && init?.method === "PUT")).toHaveLength(0);
  expect(await loadPersonalViews(principal.user.id)).toBeNull();
  await act(async () => finishLogout(new Response(null, { status: 204 })));
});

it("returns to login when an active session is rejected", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(principal);
    if (path === "/api/auth/login-staff") return json({ staff: [] });
    if (path.startsWith("/api/requests")) {
      return json({ detail: "Требуется вход в ERP" }, 401);
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  // «Заявки» is no menu item next to «Снабжение» (Витя's edit 3): the register opens by its address.
  window.history.replaceState({}, "", "/?section=requests");
  render(<App />);

  expect(await screen.findByRole("button", { name: "Войти" }, { timeout: 5000 })).toBeInTheDocument();
});

it.each(["logout", "expired"])("binds the scanner to B after A's %s without reloading the page", async (mode) => {
  const other = { ...principal, user: { ...principal.user, id: "20000000-0000-0000-0000-000000000002", name: "Другой сотрудник" } };
  const aChoice = { agent_id: "pc-a", scanner_id: "scanner-a" };
  const bChoice = { agent_id: "pc-b", scanner_id: "scanner-b" };
  let current = principal;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(current);
    if (path === "/api/auth/logout") return new Response(null, { status: 204 });
    if (path === "/api/auth/login") { current = other; return json(other); }
    if (path === "/api/auth/ui-settings") return json({ views: { "scan.device": current === principal ? aChoice : bChoice } });
    if (path === "/api/notifications/unread") return json({ unread: 0 });
    return json({}, 404);
  });
  render(<App />); await screen.findByText("Добрый день, Сотрудник");
  expect(await loadScanDevice()).toEqual(aChoice);
  if (mode === "logout") fireEvent.click(screen.getByRole("button", { name: "Выйти" }));
  else act(() => window.dispatchEvent(new Event(AUTH_REQUIRED_EVENT)));
  await screen.findByRole("button", { name: "Войти" });
  expect(await loadScanDevice()).toBeNull();
  fireEvent.change(screen.getByLabelText("Логин"), { target: { value: "b" } });
  fireEvent.change(screen.getByLabelText("Пароль"), { target: { value: "password-b" } });
  fireEvent.click(screen.getByRole("button", { name: "Войти" }));
  await screen.findByText("Добрый день, Другой сотрудник");
  expect(await loadScanDevice()).toEqual(bChoice);
});

const sidebar = () => within(screen.getByRole("navigation", { name: "Основная навигация" }));

it.each(["/", "/?section=cabinet"])("keeps %s as Главная with the personal card only in the footer and notifications in the bell", async (address) => {
  window.history.replaceState({}, "", address);
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) =>
    String(input) === "/api/auth/me" ? json(principal) : json({ detail: "нет в тесте" }, 404));
  render(<App />);
  await screen.findByText("Добрый день, Сотрудник");
  expect(sidebar().getByRole("button", { name: "Главная" })).toBeInTheDocument();
  expect(sidebar().queryByRole("button", { name: "Личный кабинет" })).toBeNull();
  expect(sidebar().queryByRole("button", { name: "Уведомления" })).toBeNull();
  expect(sidebar().queryByRole("button", { name: "Моя карточка" })).toBeNull();
  expect(screen.getByRole("button", { name: "Моя карточка" }).closest(".side-foot")).not.toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Уведомления" }));
  // The bell opens over the screen (PRINCIPLES §5); the page is «Все уведомления» in it.
  fireEvent.click(await screen.findByRole("button", { name: "Все уведомления →" }));
  expect(await screen.findByRole("heading", { name: "Уведомления", level: 1 })).toBeInTheDocument();
  expect(new URL(window.location.href).searchParams.get("section")).toBe("notifications");
});

// Витя's edit 4: the old «Лист закупки» tabs moved out; bookmarks and links land in the new places (MOVED_TABS).
describe("old «Лист закупки» links", () => {
  const cases: Array<[string, string, string]> = [
    ["directory", "purchasingrefs", "Закупка"], ["items", "purchasingrefs", "Закупка"],
    ["catalog", "purchasingrefs", "Закупка"], ["settings", "purchasingrefs", "Закупка"],
    ["upd", "primarydocs", "Первичная документация"], ["invoices", "primarydocs", "Первичная документация"],
    ["chain", "primarydocs", "Первичная документация"], ["docsearch", "primarydocs", "Первичная документация"],
  ];
  it.each(cases)("?section=procurement&tab=%s opens «%s»", async (tab, section, heading) => {
    window.history.replaceState({}, "", `/?section=procurement&tab=${tab}&q=Ромашка`);
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) =>
      String(input) === "/api/auth/me" ? json(principal) : json({ detail: "нет в тесте" }, 404));

    render(<App />);

    expect(await screen.findByRole("heading", { name: heading, level: 1 })).toBeInTheDocument();
    const params = new URL(window.location.href).searchParams;
    // The address says the new place; the tab and its filters stay.
    expect([params.get("section"), params.get("tab"), params.get("q")]).toEqual([section, tab, "Ромашка"]);
    expect(screen.getByRole("tab", { selected: true })).toBeInTheDocument();
  });

  it("keeps the work tabs where they were", async () => {
    window.history.replaceState({}, "", "/?section=procurement&tab=orders");
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) =>
      String(input) === "/api/auth/me" ? json(principal) : json({ detail: "нет в тесте" }, 404));

    render(<App />);

    expect(await screen.findByRole("heading", { name: "Счета и поставки", level: 1 })).toBeInTheDocument();
    // The menu lights the item of the open tab.
    expect(sidebar().getByRole("button", { name: "Счета и поставки" })).toHaveClass("active");
    expect(sidebar().getByRole("button", { name: "Запросы КП" })).not.toHaveClass("active");
    expect(new URL(window.location.href).searchParams.get("section")).toBe("procurement");
  });
});

it("opens procurement by the section grant alone: the level's name decides nothing", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(json(principal));

  render(<App />);

  expect(await screen.findByText("Добрый день, Сотрудник")).toBeInTheDocument();
  expect(sidebar().getByRole("button", { name: "Статистика" })).toBeInTheDocument();
  expect(sidebar().getByRole("button", { name: "Запросы КП" })).toBeInTheDocument();
  // Витя's edits 2–3: the register and own requests leave the menu; the same key opens the moved tabs' sections.
  expect(sidebar().getAllByRole("button", { name: "Заявки" })).toHaveLength(1); // the tab of «Снабжение»; the register opens from it
  expect(sidebar().getByRole("button", { name: "Первичная документация" })).toBeInTheDocument();
  expect(sidebar().getAllByRole("button", { name: "Закупка" })).toHaveLength(2); // the buying tab and the reference book
});

const TODAY_ROWS = [
  { key: "receiving_wait", group: "Приёмка", label: "Принять поставку", count: 2, forms: ["позиция", "позиции", "позиций"],
    date: "2026-12-11", date_label: "ждём", overdue: false, hint: "ЧипДип, Компэл", extra: "", section: "receiving", params: {}, action: "Принять" },
  { key: "kit_issue", group: "Комплектация и выдача", label: "Выдать в цех", count: 1, forms: ["заявка", "заявки", "заявок"],
    date: "2026-12-09", date_label: "срок", overdue: true, hint: "614К.1 · КБ2", extra: "", section: "kitting", params: {}, action: "Выдать" },
  { key: "receiving_quarantine", group: "Приёмка", label: "Решить по карантину", count: 0, forms: ["позиция", "позиции", "позиций"],
    date: null, date_label: "", overdue: false, hint: "", extra: "", section: "receiving", params: {}, action: "Открыть" },
];

it("RD5a: home is «Мои дела» — one row per waiting thing, its date and the action to the exact screen", async () => {
  const storekeeper = as("storekeeper", { receiving: "edit", warehouse: "edit", fulfillment: "edit", handout: "edit", shipping_goods: "edit" });
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(storekeeper);
    if (path === "/api/today") return json({ today: "2026-12-10", rows: TODAY_ROWS });
    if (path === "/api/notifications") return json({ unread: 1, notifications: [
      { id: "n1", created_at: "2026-12-08T17:19:00", type: "x", reference: "", title: "Разрешения упаковки: 614К.1", body: "КБ2 — 20 шт.", read: false },
    ] });
    return json({}, 404);
  });

  render(<App />);

  const deeds = await screen.findByRole("region", { name: /Мои дела/ });
  await within(deeds).findByText("2 позиции");
  // No block tiles any more: the menu has the blocks.
  expect(document.querySelector(".block-tile")).toBeNull();
  // Rows grouped, the group with the earliest date first; the overdue date in red; empty kinds in one line.
  const groups = [...deeds.querySelectorAll(".home-group th")].map((cell) => cell.textContent);
  expect(groups).toEqual(["Комплектация и выдача · 1\u00a0дело", "Приёмка · 1\u00a0дело"]);
  expect(within(deeds).getByText("2 позиции")).toBeInTheDocument();
  expect(within(deeds).getByText("09.12")).toHaveClass("tone-danger");
  expect(within(deeds).getByText("ЧипДип, Компэл")).toBeInTheDocument();
  expect(within(deeds).getByText("Пусто: решить по карантину.")).toBeInTheDocument();
  expect(await screen.findByText("Разрешения упаковки: 614К.1")).toBeInTheDocument();
  // «Быстрый переход» is gone: the «Моя работа» menu already lists the same screens.
  expect(screen.queryByRole("region", { name: "Быстрый переход" })).toBeNull();

  fireEvent.click(within(deeds).getByRole("button", { name: "Принять: ЧипДип, Компэл" }));
  expect(await screen.findByRole("heading", { name: "Приёмка", level: 1 })).toBeInTheDocument();
  expect(window.location.search).toBe("?section=receiving");
});

it("RD5a: a notification on the home screen opens its own place, like the bell", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(as("pm", { projects: "edit", shipping: "edit", shipping_goods: "view" }));
    if (path === "/api/today") return json({ today: "2026-12-10", rows: [] });
    if (path === "/api/notifications") return json({ unread: 1, read: 0, notifications: [
      { id: "n1", created_at: "2026-12-08T17:19:00", type: "x", reference: "", title: "Разрешения упаковки: 614К.1", body: "КБ2 — 20 шт.",
        read: false, link: { section: "intake", params: { q: "614К.1" }, label: "Открыть доску отгрузки" } },
    ] });
    if (path === "/api/notifications/read") return json({ unread: 0 });
    return json({}, 404);
  });

  render(<App />);

  const changed = vi.fn();
  window.addEventListener("erp:notifications-changed", changed);
  fireEvent.click(await screen.findByRole("button", { name: /Разрешения упаковки: 614К\.1/ }));
  await waitFor(() => expect(window.location.search).toBe("?section=intake&q=614%D0%9A.1"));
  // The bell learns the new unread count, as from its own list.
  await waitFor(() => expect(changed).toHaveBeenCalledWith(expect.objectContaining({ detail: 0 })));
  window.removeEventListener("erp:notifications-changed", changed);
});

it("RD5a: «Моя работа» leads the menu with the counts, its screens leave their blocks, the other blocks fold", async () => {
  const foreman = as("foreman", { newrequest: "edit", myrequests: "edit", production: "edit", myops: "edit", receiving: "edit",
    warehouse: "edit", fulfillment: "edit", handout: "edit", shipping_goods: "edit", procurement: "view", quality: "view" });
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(foreman);
    if (path === "/api/today") return json({ today: "2026-12-10", rows: TODAY_ROWS });
    return json({}, 404);
  });

  render(<App />);

  const nav = await screen.findByRole("navigation", { name: "Основная навигация" });
  const work = within(nav).getByRole("group", { name: "Моя работа" });
  await within(work).findByLabelText("дел: 2");
  expect(within(work).getAllByRole("button").map((button) => button.querySelector("span")?.textContent))
    .toEqual(["Приёмка", "Склад", "Комплектация и выдача", "Приёмка с производства"]);
  expect(within(work).getByRole("button", { name: /Комплектация и выдача/ })).toHaveTextContent("1");
  // Not repeated in «Склад»: the block holds nothing else, so it is gone; the rest fold with their item count.
  expect(within(nav).queryByRole("button", { name: "Склад", expanded: false })).toBeNull();
  const production = within(nav).getByRole("button", { name: "Производство" });
  expect(production).toHaveAttribute("aria-expanded", "false");
  expect(production).toHaveTextContent("Производство · 5");
  expect(within(nav).getAllByRole("heading", { level: 4 }).map((heading) => heading.textContent?.replace(/^[▾▸]/, "").replace(/ · \d+$/, "")))
    .toEqual(["Моя работа", "Производство", "Снабжение", "Менеджмент", "Справочники"]);

  // A screen of «Моя работа» is lit there and unfolds no block.
  fireEvent.click(within(work).getAllByRole("button")[0]);
  await screen.findByRole("heading", { name: "Приёмка", level: 1 });
  expect(within(work).getAllByRole("button")[0]).toHaveClass("active");
  expect(production).toHaveAttribute("aria-expanded", "false");
});

it("RD5a: in «Моя работа» only the open screen is lit, not the section it opens inside", async () => {
  window.history.replaceState({}, "", "/?section=techcards");
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(as("tech_lead", { projects: "edit", techcards: "edit", erpref: "edit" }));
    return json({}, 404);
  });

  render(<App />);

  const work = await screen.findByRole("group", { name: "Моя работа" });
  expect(within(work).getAllByRole("button").filter((button) => button.classList.contains("active")).map((button) => button.textContent))
    .toEqual(["Техкарты проектов"]);
});

it("RD5a: the project rows come after the rest of the home; their failure leaves the rest", async () => {
  let finish: (value: Response) => void = () => undefined;
  const projects = new Promise<Response>((resolve) => { finish = resolve; });
  const shipData = { ...TODAY_ROWS[0], key: "ship_data", group: "Отгрузка", label: "Внести данные отправки", section: "intake", action: "Внести" };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(as("pm", { projects: "edit", production: "view", shipping: "edit" }));
    if (path === "/api/today") return json({ today: "2026-12-10", rows: [shipData], later: ["projects"] });
    if (path === "/api/today/projects") return projects;
    return json({}, 404);
  });

  render(<App />);

  const deeds = await screen.findByRole("region", { name: /Мои дела/ });
  expect(await within(deeds).findByText("Внести данные отправки")).toBeInTheDocument();
  expect(within(deeds).getByText("Проекты — считаю…")).toBeInTheDocument();
  finish(json({ today: "2026-12-10", rows: [{ ...TODAY_ROWS[0], key: "deadlines_hot", group: "Проекты", label: "Сроки горят",
    section: "prodplan", action: "Открыть", hint: "713К.4" }] }));
  expect(await within(deeds).findByText("Сроки горят")).toBeInTheDocument();
  expect(within(deeds).queryByText(/считаю/)).toBeNull();
});

it("RD5a: when the project rows fail, the rest of the home stays", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(as("pm", { projects: "edit", shipping: "edit" }));
    if (path === "/api/today") return json({ today: "2026-12-10", later: ["projects"], rows: [{ ...TODAY_ROWS[0], key: "ship_data",
      group: "Отгрузка", label: "Внести данные отправки", section: "intake", action: "Внести" }] });
    if (path === "/api/today/projects") return json({ detail: "Ошибка" }, 500);
    return json({}, 404);
  });

  render(<App />);

  const deeds = await screen.findByRole("region", { name: /Мои дела/ });
  expect(await within(deeds).findByText(/Проекты — не посчитано/)).toBeInTheDocument();
  expect(within(deeds).getByText("Внести данные отправки")).toBeInTheDocument();
  expect(within(deeds).getByRole("button", { name: "Повторить" })).toBeInTheDocument();
});

const BUYER_ROW = { ...TODAY_ROWS[0], key: "buy_rfq", group: "Снабжение", label: "Запросить КП", count: 5, date: null, section: "procurement",
  params: { tab: "today" }, action: "Запросить КП", more: 2, items: ["614К.1", "708К.2", "591К.3"].map((title) => ({
    title, detail: "4 позиции · ждёт 6 дней", date: null, overdue: false, section: "procurement", params: { tab: "requests", project: `project:${title}` } })) };
const buyer: Principal = { ...as("tech_lead", { procurement: "edit" }), user: { ...principal.user, department: "Снабжение" } };

it("a deed's button opens the very object of its row, «все N» — the work screen", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(buyer);
    if (path === "/api/today") return json({ today: "2026-12-10", rows: [BUYER_ROW] });
    return json({}, 404);
  });

  render(<App />);

  const deeds = await screen.findByRole("region", { name: /Мои дела/ });
  fireEvent.click(await within(deeds).findByRole("button", { name: "Запросить КП: 708К.2" }));
  expect(Object.fromEntries(new URLSearchParams(window.location.search))).toEqual({ section: "procurement", tab: "requests", project: "project:708К.2" });
  fireEvent.click(screen.getByRole("button", { name: "Главная" }));
  fireEvent.click(await screen.findByRole("button", { name: "Запросить КП: все 5" }));
  expect(Object.fromEntries(new URLSearchParams(window.location.search))).toEqual({ section: "procurement", tab: "today" });
});

it("«дел нет» is said only after a successful answer: a failed load says so and is repeated on demand", async () => {
  let fail = true;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(buyer);
    if (path === "/api/today") return fail ? json({ detail: "База недоступна" }, 503) : json({ today: "2026-12-10", rows: [] });
    return json({}, 404);
  });

  render(<App />);

  const deeds = await screen.findByRole("region", { name: /Мои дела/ });
  const retry = await within(deeds).findByRole("button", { name: "Повторить" });
  expect(within(deeds).queryByText(/дел .*нет/)).toBeNull();
  fail = false;
  fireEvent.click(retry);
  expect(await within(deeds).findByText("На сегодня дел нет.")).toBeInTheDocument();
  expect(within(deeds).queryByText(/Пусто/)).toBeNull();
});

it("one module's failure is said in its own group and repeated from there; the rest stays", async () => {
  let broken = true;
  const kit = { ...BUYER_ROW, key: "kit_pick", group: "Комплектация и выдача", label: "Набрать комплект", section: "kitting", action: "Набрать", count: 1, more: 0,
    items: [{ ...BUYER_ROW.items[0], title: "614К.1 · КБ2", section: "kitting", params: { q: "REQ.26.0000002" } }] };
  const storekeeper = as("storekeeper", { receiving: "edit", warehouse: "edit", fulfillment: "edit" });
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(storekeeper);
    if (path === "/api/today") return json({ today: "2026-12-10", rows: broken ? [kit] : [kit, TODAY_ROWS[0]], failed: broken ? [{ group: "Приёмка", sections: ["receiving"] }] : [] });
    if (path === "/api/notifications") return json({ unread: 0, notifications: [] });
    return json({}, 404);
  });

  render(<App />);

  const deeds = await screen.findByRole("region", { name: /Мои дела/ });
  expect(await within(deeds).findByRole("button", { name: "Набрать: 614К.1 · КБ2" })).toBeInTheDocument();
  expect(within(deeds).getByText("«Приёмка»: дела не посчитаны")).toBeInTheDocument();
  broken = false;
  fireEvent.click(within(deeds).getByRole("button", { name: "Повторить" }));
  expect(await within(deeds).findByText("ЧипДип, Компэл")).toBeInTheDocument();
  expect(within(deeds).queryByText(/не посчитаны/)).toBeNull();
});

it("a single row the server could not count is named; only waiting rows — nothing to do yet", async () => {
  const wait = { ...BUYER_ROW, key: "buy_arrive", label: "Скоро приедет", action: "", count: 1, more: 0, items: [{ ...BUYER_ROW.items[0], title: "ООО «ЧипДип» · заказ PO-002" }] };
  let failed: unknown[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(buyer);
    if (path === "/api/today") return json({ today: "2026-12-10", rows: [wait], failed });
    return json({}, 404);
  });

  const first = render(<App />);
  expect(await screen.findByText("Делать пока нечего — ниже то, чего ждём.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "ООО «ЧипДип» · заказ PO-002" })).toBeInTheDocument();
  expect(screen.queryByText(/дел нет/)).toBeNull();
  first.unmount();

  failed = [{ group: "Снабжение", sections: ["procurement"], label: "Скоро приедет" }];
  render(<App />);
  expect(await screen.findByText("«Скоро приедет» — не посчитано")).toBeInTheDocument();
  expect(screen.queryByText(/Делать пока нечего/)).toBeNull();
});

it("after «Повторить» the second request waits for the first: its rows are not lost and «считаю…» does not hang", async () => {
  let quick = 0;
  let answer: (value: Response) => void = () => undefined;
  const calls: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    calls.push(path);
    if (path === "/api/auth/me") return json(MANAGER);
    if (path === "/api/today") {
      quick += 1;
      if (quick === 1) return json({ today: "2026-12-10", rows: [], later: ["projects"] });
      if (quick === 2) return json({ detail: "База недоступна" }, 503);
      return new Promise<Response>((resolve) => { answer = resolve; });
    }
    if (path === "/api/today/projects") return json({ today: "2026-12-10", rows: [{ ...TODAY_ROWS[0], key: "deadlines_hot", group: "Проекты", label: "Сроки горят", section: "prodplan", hint: "713К.4" }] });
    return json({}, 404);
  });

  render(<App />);
  await screen.findByText("Сроки горят");
  // Возврат на главную перечитывает обе части; быстрая не ответила — «Повторить».
  fireEvent.click(screen.getByRole("button", { name: "Главная" }));
  const deeds = await screen.findByRole("region", { name: /Мои дела/ });
  const retry = await within(deeds).findByRole("button", { name: "Повторить" });
  await waitFor(() => expect(count(calls, "/api/today/projects")).toBeGreaterThan(0));
  const before = count(calls, "/api/today/projects");
  fireEvent.click(retry);
  await waitFor(() => expect(quick).toBe(3));
  expect(count(calls, "/api/today/projects")).toBe(before);  // первый ещё не ответил — второй не ушёл
  answer(json({ today: "2026-12-10", rows: [], later: ["projects"] }));
  expect(await within(deeds).findByText("Сроки горят")).toBeInTheDocument();
  expect(within(deeds).queryByText(/считаю/)).toBeNull();
  expect(count(calls, "/api/today/projects")).toBe(before + 1);
});

it("a fitter whose only work today is a cutting group sees it as work", async () => {
  const group = { id: "g1", number: "ГР-0001", version: 1, recipe_version: 2, recipe_key: "k", kind: "cut", project: "614К.1", site: "ЦАР", state: "open", membership_frozen: false,
    planned_start: "2026-12-10T08:00:00", planned_finish: "2026-12-10T10:00:00", norm_seconds: 0, session: null,
    rows: [{ id: "m1", task_id: "t1", operation_id: "o1", position: 1, state: "waiting", membership_state: "active" }] };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json({ ...as("operator", { myops: "edit" }), user: { ...principal.user, department: "Монтажный участок" } });
    if (path === "/api/today") return json({ today: "2026-12-10", rows: [], failed: [], later: [] });
    if (path === "/api/production/my") return json({ tasks: [], cutting_groups: [group] });
    if (path === "/api/production/my/execution") return json({ session: null, boxes: [] });
    return json({}, 404);
  });

  render(<App />);

  const work = await screen.findByRole("region", { name: "Мои операции на сегодня" });
  expect(await within(work).findByText("Резка кабеля · группа ГР-0001 · 1 КБ")).toBeInTheDocument();
  expect(within(work).queryByText(/операций нет/)).toBeNull();
  fireEvent.click(within(work).getByRole("button", { name: "Начать" }));
  expect(Object.fromEntries(new URLSearchParams(window.location.search))).toMatchObject({ section: "myops" });
});

it("a master without operations of their own is not told to wait for a master", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json({ ...as("foreman", { production: "edit", myops: "edit" }), user: { ...principal.user, department: "Производство" } });
    if (path === "/api/today") return json({ today: "2026-12-10", rows: [], later: ["projects"] });
    if (path === "/api/today/projects") return json({ today: "2026-12-10", rows: [{ ...BUYER_ROW, key: "shop_unassigned", group: "Цех", label: "Назначить исполнителя",
      section: "production", action: "Назначить", items: [{ ...BUYER_ROW.items[0], section: "production", params: { project: "614К.1" } }], more: 0 }] });
    if (path === "/api/production/my") return json({ tasks: [] });
    if (path === "/api/production/my/execution") return json({ session: null, boxes: [] });
    return json({}, 404);
  });

  render(<App />);

  const deeds = await screen.findByRole("region", { name: /Мои дела/ });
  expect(within(deeds).queryByText(/дел на сегодня нет/)).toBeNull();
  expect(await within(deeds).findByRole("button", { name: "Назначить: 614К.1" })).toBeInTheDocument();
  expect(screen.queryByText(/следующие назначит мастер/)).toBeNull();
});

function serveToday(person: Principal) {
  const calls: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    calls.push(path);
    if (path === "/api/auth/me") return json(person);
    if (path === "/api/today") return json({ today: "2026-12-10", rows: TODAY_ROWS, later: ["projects"] });
    if (path === "/api/today/projects") return json({ today: "2026-12-10", rows: [] });
    return json({}, 404);
  });
  return calls;
}
const MANAGER = as("pm", { projects: "edit", production: "view", shipping: "edit" });
const count = (calls: string[], path: string) => calls.filter((call) => call === path).length;

it("RD5a: the first home view reads «Мои дела» once, the project rows once", async () => {
  const calls = serveToday(MANAGER);
  render(<App />);
  await screen.findByRole("region", { name: /Мои дела/ });
  await waitFor(() => expect(count(calls, "/api/today/projects")).toBe(1));
  expect(count(calls, "/api/today")).toBe(1);
});

it("RD5a: off the home screen the timer reads only the quick part; a hidden tab reads nothing", async () => {
  window.history.replaceState({}, "", "/?section=projects");
  vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
  const calls = serveToday(MANAGER);
  render(<App />);
  await screen.findByRole("navigation", { name: "Основная навигация" });
  await waitFor(() => expect(count(calls, "/api/today")).toBe(1));
  act(() => { vi.advanceTimersByTime(120_000); });
  act(() => { vi.advanceTimersByTime(120_000); });
  await waitFor(() => expect(count(calls, "/api/today")).toBe(3));
  expect(count(calls, "/api/today/projects")).toBe(0);

  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
  act(() => { vi.advanceTimersByTime(120_000); });
  act(() => { vi.advanceTimersByTime(120_000); });
  await act(async () => { await Promise.resolve(); });
  expect(count(calls, "/api/today")).toBe(3);
  // Back in sight: one catch-up read, still no project rows away from the home screen.
  hidden.mockReturnValue(false);
  act(() => { document.dispatchEvent(new Event("visibilitychange")); });
  await waitFor(() => expect(count(calls, "/api/today")).toBe(4));
  expect(count(calls, "/api/today/projects")).toBe(0);
});

it("RD5a: the opened blocks are kept as a list, so gaining «Моя работа» flips nothing", async () => {
  window.localStorage.setItem(`erp-sidebar-open:${principal.user.id}`, '["prod"]');
  serveToday(as("pm", { projects: "edit", production: "view", shipping: "edit", warehouse: "view", erpref: "view" }));
  render(<App />);
  const nav = await screen.findByRole("navigation", { name: "Основная навигация" });
  const toggles = within(nav).getAllByRole("button", { expanded: true }).concat(within(nav).getAllByRole("button", { expanded: false }));
  expect(toggles.filter((button) => button.getAttribute("aria-expanded") === "true").map((button) => button.textContent?.replace(/^[▾▸]/, "")))
    .toEqual(["Производство"]);
  expect(toggles.length).toBeGreaterThan(1);
});

it("RD5a: with nothing waiting the home says so", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(as("pm", { projects: "edit" }));
    if (path === "/api/today") return json({ today: "2026-12-10", rows: [TODAY_ROWS[2]] });
    return json({}, 404);
  });

  render(<App />);

  const deeds = await screen.findByRole("region", { name: /Мои дела/ });
  expect(await within(deeds).findByText("На сегодня дел нет.")).toBeInTheDocument();
});

it("closes procurement without a grant on it, whatever the level", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(json({ ...principal, permissions: { requests: "view" } }));

  render(<App />);

  expect(await screen.findByText("Добрый день, Сотрудник")).toBeInTheDocument();
  expect(sidebar().queryByRole("button", { name: "Статистика" })).not.toBeInTheDocument();
  // Without «Снабжение» the register is the only way in: it stays in the menu.
  expect(sidebar().getByRole("button", { name: "Заявки" })).toBeInTheDocument();
});

it("ID-6: a view grant opens procurement, receiving and stock read-only", async () => {
  window.history.replaceState({}, "", "/login?section=stock");
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json({
      ...as("commercial", { procurement: "view", receiving: "view", warehouse: "view" }),
    });
    if (path.split("?")[0] === "/api/stock") return json({ lots: [], total: 0, truncated: 0, next_cursor: null });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<App />);

  expect(await screen.findByText("Склад открыт вам только на просмотр.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "+ Внести позиции" })).not.toBeInTheDocument();
  expect(sidebar().getByRole("button", { name: "Статистика" })).toBeInTheDocument();
  expect(sidebar().queryByRole("button", { name: "Сегодня" })).not.toBeInTheDocument(); // the buyer's own list is closed to a reader
  expect(screen.getByRole("button", { name: "Приёмка" })).toBeInTheDocument();
});

it("ID-6: a storekeeper keeps the edit controls", async () => {
  window.history.replaceState({}, "", "/login?section=stock");
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(as("foreman", { warehouse: "edit" }));
    if (path.split("?")[0] === "/api/stock") return json({ lots: [], total: 0, truncated: 0, next_cursor: null });
    if (path === "/api/stock/item-types") return json({ types: [], choices: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<App />);

  expect(await screen.findByRole("button", { name: "+ Внести позиции" })).toBeInTheDocument();
  expect(screen.queryByText("Склад открыт вам только на просмотр.")).not.toBeInTheDocument();
});

it("opens the native warehouse at the live ERP stock route", async () => {
  window.history.replaceState({}, "", "/login?section=stock");
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(as("foreman", { warehouse: "edit" }));
    if (path.split("?")[0] === "/api/stock") {
      return json({ lots: [], total: 0, truncated: 0, next_cursor: null });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<App />);

  expect(await screen.findByRole("heading", { name: "Склад", level: 1 })).toBeInTheDocument();
  expect(screen.getAllByText("Склад").length).toBeGreaterThan(1);
});

it("opens native production fulfillment at the issues route", async () => {
  window.history.replaceState({}, "", "/login?section=issues");
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(as("foreman", { fulfillment: "view" }));
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [], next_cursor: null });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<App />);

  expect(await screen.findByRole("heading", { name: "Комплектация и выдача", level: 1 })).toBeInTheDocument();
  expect(await screen.findByText("Новых заявок, где ничего не набрано, нет.")).toBeInTheDocument();
});

it("opens «Цех сейчас» first at the production route and reads only its own data", async () => {
  window.history.replaceState({}, "", "/login?section=production");
  const requested: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    requested.push(path);
    if (path === "/api/auth/me") return json(as("tech_lead", { production: "view" }));
    if (path === "/api/production/shop-now") return json({
      today: "2026-12-10", now: "2026-12-10T12:00:00+01:00", working_day: true, shift: { start: "09:00", finish: "18:00" },
      site: "ЦАР", sites: ["ЦАР", "ЖУК"], can_switch: false, can: { assign: false, end_downtime: false },
      people: [], waiting: [], handed: [], machines: [], machines_offline: 0,
    });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<App />);

  expect(await screen.findByRole("heading", { name: "Ресурсное планирование", level: 1 })).toBeInTheDocument();
  expect(await screen.findByText(/На участке ЦАР нет монтажников/)).toBeInTheDocument();
  expect(screen.getByRole("tab", { name: "Цех сейчас" })).toHaveAttribute("aria-selected", "true");
  // Доска (задания, люди, календарь, план) на этой вкладке не читается.
  expect(requested).not.toContain("/api/production/tasks");
});

it("opens native resource planning at the production route", async () => {
  window.history.replaceState({}, "", "/login?section=production&view=plan");
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(as("tech_lead", { production: "view" }));
    if (path === "/api/production/tasks") return json({ tasks: [], next_cursor: null });
    if (path === "/api/production/operators") return json({ operators: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<App />);

  expect(await screen.findByRole("heading", { name: "Ресурсное планирование", level: 1 })).toBeInTheDocument();
  expect(await screen.findByText("Проектов с выданной техкартой пока нет.")).toBeInTheDocument();
});

it("opens the ОТК section at the quality route for an edit grant on «ОТК»", async () => {
  window.history.replaceState({}, "", "/login?section=quality");
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(as("foreman", { quality: "edit", production: "view" }));
    if (path === "/api/production/tasks") return json({ tasks: [], next_cursor: null });
    if (path === "/api/production/boxes") return json({ boxes: [] });
    if (path === "/api/production/instruments") return json({ instruments: [] });
    if (path === "/api/production/qc/board") return json({ groups: [], workshop_defects: 0, expired_instruments: 0, accepted_days: 30, projects: [], today: { checked: 0, rejected: 0 }, batch_history: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<App />);

  expect(await screen.findByRole("heading", { name: "ОТК", level: 1 })).toBeInTheDocument();
  expect(await screen.findByText(/Сейчас проверять нечего/)).toBeInTheDocument();
  expect(screen.queryByRole("tab", { name: "Средства измерения" })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "ОТК" })).toBeInTheDocument();
});

it("preserves the scanned inventory link through login and opens its passport card in «База данных» (ОТК sees only that tab)", async () => {
  window.history.replaceState({}, "", "/?section=quality&tab=instruments&si=" + encodeURIComponent("СИ.034"));
  const adapter = { id: "adapter", version: 1, inventory_number: "СИ.034", name: "Переходник SMA", instrument_type: "Переходник",
    kind: "Принадлежность", parent_id: null, serial_number: "ADP-ss-26-034", manufacturer: "", doc_designation: "S-322",
    quantity: 1, storage_location: "ОТК", warehouse_grn: "", verification_number: null, verified_at: null, verification_due: null,
    status: "Действует", files: [] };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json({ detail: "Требуется вход" }, 401);
    if (path === "/api/auth/login-staff") return json({ staff: [] });
    if (path === "/api/auth/login") return json(as("foreman", { quality: "edit" }));
    if (path === "/api/production/tasks") return json({ tasks: [], next_cursor: null });
    if (path === "/api/production/boxes") return json({ boxes: [] });
    if (path === "/api/production/instruments") return json({ instruments: [adapter] });
    if (path === "/api/references/instruments") return json({ instruments: [adapter], count: 1, quantity: "1", custom_columns: [], can_edit_identity: true, can_edit_custom: false });
    if (path === "/api/production/vswr/tasks") return json({ tasks: [] });
    if (path.endsWith("/matings")) return json({ instrument_id: "x", resource: null, status: "unknown", has_connectors: false, ends: [{ end: "A", total: 0, version: 0, percent_used: null, status: "unknown", initial_recorded: false, can_initialize: true }], events: [] });
    if (path.endsWith("/vna-checks")) return json({ instrument_id: "x", applicable: false, due: [], records: [] });
    if (path.endsWith("/rf-interfaces")) return json({ rf: { version: 0, interfaces: [], role: "unknown", confirmed: false, source: "", f_min_ghz: null } });
    if (path === "/api/notifications/unread") return json({ unread: 0 });
    return json({}, 404);
  });
  render(<App />);
  await screen.findByRole("button", { name: "Войти" });
  expect(new URLSearchParams(window.location.search).get("si")).toBe("СИ.034");
  fireEvent.change(screen.getByLabelText("Логин"), { target: { value: "preview" } });
  fireEvent.change(screen.getByLabelText("Пароль"), { target: { value: "example-password" } });
  fireEvent.click(screen.getByRole("button", { name: "Войти" }));
  const card = await screen.findByRole("dialog", { name: "Средство измерений: Переходник SMA" });
  expect(within(card).getByRole("link", { name: "Паспорт (PDF)" })).toHaveAttribute("href", "/api/production/instruments/adapter/passport.pdf");
  // The old ОТК address was redirected, and a person with only «ОТК» sees the one tab of the database.
  const query = new URLSearchParams(window.location.search);
  expect(query.get("section")).toBe("references");
  expect(query.get("tab")).toBe("ob_measuring");
  const tabs = within(screen.getByRole("navigation", { name: "Вкладки группы" })).getAllByRole("button");
  expect(tabs).toHaveLength(1);
  expect(tabs[0]).toHaveTextContent("Средства измерений");
});

it("does not open the ОТК section without the quality key, even with edit on planning", async () => {
  window.history.replaceState({}, "", "/login?section=quality");
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(as("foreman", { production: "edit", myops: "edit" }));
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<App />);

  expect(await screen.findByText("Добрый день, Сотрудник")).toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: "ОТК", level: 1 })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "ОТК" })).not.toBeInTheDocument();
});

it("opens the native production plan at the prodplan route", async () => {
  window.history.replaceState({}, "", "/login?section=prodplan");
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(as("tech_lead", { production: "view" }));
    if (path === "/api/production/plan") return json({ blockers: [], stages: [], rows: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<App />);

  expect(await screen.findByRole("heading", { name: "Производственный план", level: 1 })).toBeInTheDocument();
  expect(await screen.findByText("Проектов в плане нет — заведите проект в «Проектах».")).toBeInTheDocument();
});

it("lands an old «Отгрузка» link on «Приёмка с производства» (экран «Отгрузка» убран 29.10)", async () => {
  window.history.replaceState({}, "", "/login?section=shipping&tab=shipments");
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(as("foreman", { shipping_goods: "edit" }));
    if (path === "/api/shipping/intake") return json({ rows: [] });
    if (path === "/api/shipping/goods") return json({ goods: [] });
    if (path === "/api/shipping/shipments") return json({ shipments: [] });
    if (path === "/api/shipping/project-addressees") return json({ addressees: [] });
    if (path === "/api/production/finished-goods-ready") return json({ boxes: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<App />);

  expect(await screen.findByRole("heading", { name: "Приёмка с производства", level: 1 })).toBeInTheDocument();
  expect(new URLSearchParams(window.location.search).get("section")).toBe("intake");
  // Доска без вкладок: старая ссылка «shipments» подсвечивает колонку «Упаковано».
  expect(await screen.findByRole("region", { name: "Упаковано" })).toHaveClass("is-picked");
  expect(screen.queryByRole("heading", { name: "Отгрузка", level: 1 })).not.toBeInTheDocument();
});

it.each(["", "&q=PL828"])("old «Данные отправок» link (%s) opens the board with «Только с пробелами», whatever view was left open, and keeps a search in the address", async (search) => {
  window.history.replaceState({}, "", `/login?section=shipdata${search}`);
  const reader = as("foreman", { shipping_goods: "edit" });
  window.localStorage.setItem(`erp-intake-view:${reader.user.id}`, JSON.stringify({ view: "journal", journal: "positions" }));
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(as("foreman", { shipping_goods: "edit" }));
    if (path === "/api/shipping/intake") return json({ rows: [] });
    if (path === "/api/shipping/goods") return json({ goods: [] });
    if (path === "/api/shipping/shipments") return json({ shipments: [] });
    if (path === "/api/shipping/project-addressees") return json({ addressees: [] });
    if (path === "/api/production/finished-goods-ready") return json({ boxes: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<App />);

  expect(await screen.findByRole("heading", { name: "Приёмка с производства", level: 1 })).toBeInTheDocument();
  expect(new URLSearchParams(window.location.search).get("section")).toBe("intake");
  const params = new URLSearchParams(window.location.search);
  expect([params.get("filter"), params.get("q")]).toEqual(["gaps", search ? "PL828" : null]);
  expect(await screen.findByRole("tab", { name: "Доска" })).toHaveAttribute("aria-selected", "true");
  expect(await screen.findByRole("region", { name: "Упаковано" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Только с пробелами" })).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByRole("searchbox", { name: "Поиск по доске" })).toHaveValue(search ? "PL828" : "");
});

it("opens native references at the references route", async () => {
  window.history.replaceState({}, "", "/login?section=references");
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json({
      ...principal,
      permissions: { erpref: "view" },
    });
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, records: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<App />);

  expect(await screen.findByRole("heading", { name: "База данных", level: 1 })).toBeInTheDocument();
  expect(await screen.findByText("Записей нет.")).toBeInTheDocument();
});

it("opens the personal notification inbox for every authenticated user", async () => {
  window.history.replaceState({}, "", "/login?section=notifications");
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(principal);
    if (path === "/api/notifications") return json({ notifications: [], unread: 0 });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<App />);

  expect(await screen.findByRole("heading", { name: "Уведомления", level: 1 })).toBeInTheDocument();
  expect(await screen.findByText("Новых событий пока нет.")).toBeInTheDocument();
});

const CARD = {
  as_of: "2026-10-04",
  header: { id: principal.user.id, name: "Сотрудник Первый", department: "КБ", roles: [{ key: "staff", label: "Сотрудник" }], site: null, site_label: null, active: true },
  subordinates: [], projects: [], skills: [],
  absences: { upcoming: [], next_vacation: null },
  hours_this_month: { month: "2026-10", label: "октябрь 2026", hours: null, sessions: null },
  requests: { count: null, items: [] },
  tasks: { count: null, items: [] },
};

it("opens the own card from «Моя карточка» in the sidebar profile and keeps the menu free of it", async () => {
  const paths: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    paths.push(path);
    if (path === "/api/auth/me") return json(principal);
    if (path === "/api/employee-card/me") return json(CARD);
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<App />);
  await screen.findByText("Добрый день, Сотрудник");
  expect(screen.queryAllByRole("button", { name: "Личная карточка" })).toHaveLength(0);
  fireEvent.click(screen.getByRole("button", { name: "Моя карточка" }));

  expect(await screen.findByRole("heading", { name: "Сотрудник Первый", level: 1 })).toBeInTheDocument();
  expect(window.location.search).toBe("?section=card");
  expect(paths).toContain("/api/employee-card/me");
});

it("opens someone else's card from ?section=card&user= and edits through the staff form", async () => {
  const other = "20000000-0000-0000-0000-000000000002";
  window.history.replaceState({}, "", `/login?section=card&user=${other}`);
  const admin = as("admin", { staffdir: "edit" });
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(admin);
    if (path === `/api/employee-card/${other}`) return json({ ...CARD, header: { ...CARD.header, id: other, name: "Сидоров Олег" } });
    if (path === "/api/auth/staff") return json({
      users: [{ id: other, login: "o@example.test", email: "o@example.test", name: "Сидоров Олег", department: "КБ", access_level: "operator", site: "", active: true, shop_worker: false, site_master: false, pin_set: false }],
      departments: ["КБ"], levels: [{ key: "operator", label: "Оператор", full: false }], sites: [],
    });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<App />);
  expect(await screen.findByRole("heading", { name: "Сидоров Олег", level: 1 })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Редактировать" }));

  expect(await screen.findByRole("heading", { name: "Правка: Сидоров Олег" })).toBeInTheDocument();
  expect(window.location.search).toBe(`?section=staff&user=${other}`);
});

it("opens the restricted operations journal by the operations key", async () => {
  window.history.replaceState({}, "", "/login?section=operations");
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(as("tech_lead", { operations: "view" }));
    if (path.startsWith("/api/operations/audit")) return json({ events: [], total: 0, next_before: null, actors: [] });
    if (path === "/api/operations/outbox") return json({ total: 0, published: 0, pending: 0, dead: 0, failures: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<App />);

  expect(await screen.findByRole("heading", { name: "Системный журнал", level: 1 })).toBeInTheDocument();
  expect(await screen.findByText("Событий за этот период и отбор нет.")).toBeInTheDocument();
});

it("does not pretend to log out when the server cannot revoke the session", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    if (String(input) === "/api/auth/me") return json(principal);
    if (String(input) === "/api/auth/logout") throw new TypeError("network offline");
    throw new Error(`Unexpected request: ${String(input)}`);
  });

  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Выйти" }));

  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Выход не выполнен: нет связи с ERP",
  );
  expect(screen.getByText("Добрый день, Сотрудник")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Войти" })).not.toBeInTheDocument();
});

it("NAV-1: an old block link still shows the block's section cards in order", async () => {
  window.history.replaceState({}, "", "/?block=supply");
  vi.spyOn(globalThis, "fetch").mockResolvedValue(json({
    ...principal,
    permissions: {
      newrequest: "edit", myrequests: "edit", requests: "edit", receiving: "view", warehouse: "view", production: "view",
      erpref: "view",
    },
  }));

  render(<App />);

  expect(await screen.findByRole("heading", { name: /Снабжение/, level: 1 })).toBeInTheDocument();
  expect(within(screen.getByRole("main")).getAllByRole("button").map((button) => button.getAttribute("aria-label")))
    .toEqual([null, "Оформить заявку", "Заявки"]); // «Мои заявки» open from the personal card
  // Sidebar groups agree with the blocks.
  const nav = screen.getByRole("navigation", { name: "Основная навигация" });
  expect(within(nav).getAllByRole("heading", { level: 4 }).map((heading) => heading.querySelector("button")?.textContent?.replace(/^[▾▸]/, "")))
    .toEqual(["Производство", "Склад", "Снабжение", "Менеджмент", "Справочники"]);
});

it("NAV-1: a block URL the principal cannot open falls back to home", async () => {
  window.history.replaceState({}, "", "/?block=stock");
  vi.spyOn(globalThis, "fetch").mockResolvedValue(json({ ...principal, permissions: { requests: "view" } }));

  render(<App />);

  expect(await screen.findByText("Добрый день, Сотрудник")).toBeInTheDocument();
  expect(within(screen.getByRole("main")).queryByRole("button", { name: "Склад" })).not.toBeInTheDocument();
});

describe("frame navigation (SHELL-12, 15, 16, 20)", () => {
  const serve = (person: Principal) => vi.spyOn(globalThis, "fetch").mockImplementation(async input => {
    if (String(input) === "/api/auth/me") return json(person);
    if (String(input) === "/api/auth/ui-settings") return json({ views: {} });
    return json({}, 404);
  });

  it.each([
    ["/?section=prodplan", "Нет доступа к разделу «Производственный план» — обратитесь к администратору."],
    ["/?section=customers", "Нет доступа к разделу «Заказчики» — обратитесь к администратору."],
    ["/?block=admin", "Нет доступа к блоку «Администрирование» — обратитесь к администратору."],
    ["/?section=nonsense", "Такого раздела в ERP нет («nonsense») — открыта главная."],
  ])("a link to %s says why home opened and corrects the address", async (address, text) => {
    window.history.replaceState({}, "", address);
    serve({ ...principal, permissions: { requests: "view" } });

    render(<App />);

    expect(await screen.findByRole("alert")).toHaveTextContent(text);
    expect(screen.getByText("Добрый день, Сотрудник")).toBeInTheDocument();
    expect(window.location.search).toBe("");
    // The title follows in a later effect than the «denied» line: under CI load it may still name the old screen.
    await waitFor(() => expect(document.title).toBe("Главная — Fraxis ERP"));
    // The line belongs to that link only: the next screen opened from the menu has no trace of it.
    fireEvent.click(within(screen.getByRole("navigation", { name: "Основная навигация" })).getByRole("button", { name: "Главная" }));
    await waitFor(() => expect(screen.queryByText(text)).not.toBeInTheDocument());
    expect(screen.queryByText(/Справочник пуст/)).not.toBeInTheDocument();
  });

  it("menu navigation leaves the previous screen's parameters behind and names the tab", async () => {
    window.history.replaceState({}, "", "/?section=procurement&tab=rfq&rfq=r1&filter=gaps");
    serve(as("buyer", { procurement: "view", requests: "view" }));

    render(<App />);
    await screen.findByRole("navigation", { name: "Основная навигация" });
    await waitFor(() => expect(document.title).toBe("Запросы КП — Fraxis ERP"));
    fireEvent.click(within(screen.getByRole("navigation", { name: "Основная навигация" })).getByRole("button", { name: "Заявки" }));

    expect(window.location.search).toBe("?section=procurement&tab=requests");
    await waitFor(() => expect(document.title).toBe("Заявки — Fraxis ERP"));
  });

  it("a second click on the open item adds no step to «Назад»", async () => {
    serve(principal);
    render(<App />);
    const nav = await screen.findByRole("navigation", { name: "Основная навигация" });
    const before = window.history.length;

    fireEvent.click(within(nav).getByRole("button", { name: "Главная" }));
    fireEvent.click(within(nav).getByRole("button", { name: "Главная" }));

    expect(window.history.length).toBe(before);
  });

  it("Esc closes the drawer unless a popup over the page owns it", async () => {
    serve(principal);
    render(<App />);
    const toggle = await screen.findByRole("button", { name: "Меню" });
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");

    const popup = document.body.appendChild(Object.assign(document.createElement("div"), { role: "dialog" }));
    popup.setAttribute("role", "dialog");
    fireEvent.keyDown(window, { key: "Escape" });
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    popup.remove();

    fireEvent.keyDown(window, { key: "Escape" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
  });
});

it("NAV-1: handout is its own route and shows only requests waiting for the shop", async () => {
  window.history.replaceState({}, "", "/?section=handout");
  const base = { id: "i1", version: 1, number: "FRX-ISS-1", purpose: "КБ1", requester: "Инженер", lines: [] };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(as("foreman", { handout: "view" }));
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [
      { ...base, id: "i1", number: "FRX-ISS-1", status: "Новая" },
      // The handout screen opens on «Укомплектован» + «КБ Возвращена» (owner, 10.10.2026).
      { ...base, id: "i2", number: "FRX-ISS-2", status: "Укомплектован" },
    ], next_cursor: null });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<App />);

  expect(await screen.findByRole("heading", { name: "Комплектация и выдача", level: 1 })).toBeInTheDocument();
  // The board: the picked kit is a card «К выдаче»; a «Новая» one waits folded in «Набирается» → «Не начата».
  const toIssue = await screen.findByRole("region", { name: "К выдаче" });
  expect(within(toIssue).getByRole("button", { name: "Открыть FRX-ISS-2 · КБ1" })).toBeInTheDocument();
  // One board: the old `section=handout` link lands here, and a «Новая» kit is in «Не начата», not in «К выдаче».
  expect(within(toIssue).queryByRole("button", { name: "Открыть FRX-ISS-1 · КБ1" })).not.toBeInTheDocument();
  expect(within(screen.getByRole("region", { name: "Не начата" })).getByRole("button", { name: "Открыть FRX-ISS-1 · КБ1" })).toBeInTheDocument();
  expect(screen.getByText("только просмотр")).toBeInTheDocument();
});

it("shows the unread bell on every screen and opens the inbox, which clears it", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(principal);
    if (path === "/api/notifications/unread") return json({ unread: 3 });
    if (path === "/api/notifications") return json({
      notifications: [{ id: "n1", created_at: "2026-09-29T09:00:00", type: "digest", reference: "", title: "Дайджест — просрочки и Карантин", body: "…", read: false }],
      unread: 3,
    });
    if (path === "/api/notifications/read" && init?.method === "POST") return json({ unread: 0 });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<App />);

  expect(await screen.findByTestId("notif-badge")).toHaveTextContent("3");
  fireEvent.click(screen.getByTitle("Уведомления: 3 непрочитанных"));
  fireEvent.click(await screen.findByRole("button", { name: "Все уведомления →" }));
  expect(await screen.findByRole("heading", { name: "Уведомления", level: 1 })).toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", { name: "Прочитать все" }));
  expect(await screen.findByTitle("Уведомления")).toBeInTheDocument();
  expect(screen.queryByTestId("notif-badge")).not.toBeInTheDocument();
});

it("switches «Режим админа» for the allowed account and shows it in the menu (portalToggleAdmin)", async () => {
  const victor = { ...as("commercial", {}), role_label: "Коммерческое руководство", can_admin_mode: true, admin_mode: false };
  const lifted = { ...victor, ...as("admin", { staffdir: "edit" }), role_label: "Администратор · режим", admin_mode: true };
  const bodies: unknown[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(victor);
    if (path === "/api/auth/admin-mode") {
      bodies.push(JSON.parse(String(init?.body)));
      return json(lifted);
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<App />);
  expect(await screen.findByText("Коммерческое руководство")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Режим админа" }));

  expect(await screen.findByText("Администратор · режим")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Выйти из админа" })).toBeInTheDocument();
  expect(bodies).toEqual([{ on: true }]);
});

it("offers no admin mode to other accounts", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(json({ ...principal, can_admin_mode: false }));
  render(<App />);
  expect(await screen.findByText("Добрый день, Сотрудник")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Режим админа" })).not.toBeInTheDocument();
});

function navigationOf() {
  return within(screen.getByRole("navigation", { name: "Основная навигация" }));
}

it("shows superadmin «Доступы» and «Сотрудники» in the menu, whatever the permissions map holds", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(json(as("superadmin", {})));

  render(<App />);
  await screen.findByText("Добрый день, Сотрудник");

  expect(navigationOf().getByRole("button", { name: "Доступы" })).toBeInTheDocument();
  expect(navigationOf().getByRole("button", { name: "Сотрудники" })).toBeInTheDocument();
  expect(navigationOf().getByRole("button", { name: "Системный журнал" })).toBeInTheDocument();
  expect(screen.getByText("Суперадминистратор")).toBeInTheDocument();
});

it("hides «Доступы» and «Сотрудники» from every other level, even with an edit grant on the directory", async () => {
  for (const level of ["commercial", "tech_lead", "foreman", "operator"]) {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(json(as(level, { staffdir: "edit", requests: "view" })));
    const view = render(<App />);
    await screen.findByText("Добрый день, Сотрудник");
    expect(navigationOf().queryByRole("button", { name: "Доступы" })).not.toBeInTheDocument();
    expect(navigationOf().queryByRole("button", { name: "Сотрудники" })).not.toBeInTheDocument();
    view.unmount();
    vi.restoreAllMocks();
  }
});

it("shows an operator «Задания» only with the myops grant", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(json(as("operator", { newrequest: "edit", myrequests: "edit", production: "edit" })));
  const without = render(<App />);
  await screen.findByText("Добрый день, Сотрудник");
  expect(navigationOf().queryByRole("button", { name: "Задания" })).not.toBeInTheDocument();
  without.unmount();
  vi.restoreAllMocks();

  vi.spyOn(globalThis, "fetch").mockResolvedValue(json(as("operator", { newrequest: "edit", myrequests: "edit", myops: "edit" })));
  render(<App />);
  await screen.findByText("Добрый день, Сотрудник");
  expect(navigationOf().getByRole("button", { name: "Задания" })).toBeInTheDocument();
});

it("marks a card «только просмотр» when every key that opens it is a view grant, «Приёмка с производства» included", async () => {
  window.history.replaceState({}, "", "/?block=stock");
  vi.spyOn(globalThis, "fetch").mockResolvedValue(json(as("commercial", { warehouse: "edit", shipping: "view", shipping_goods: "view", receiving: "view" })));

  render(<App />);
  await screen.findByRole("heading", { name: /Склад/, level: 1 });

  const tile = (name: string) => within(screen.getByRole("main")).getByRole("button", { name });
  expect(within(tile("Приёмка с производства")).getByText("только просмотр")).toBeInTheDocument();
  expect(within(tile("Приёмка")).getByText("только просмотр")).toBeInTheDocument();
  expect(within(tile("Склад")).queryByText("только просмотр")).not.toBeInTheDocument();
});

it("marks no card «только просмотр» for a level with full access", async () => {
  window.history.replaceState({}, "", "/?block=stock");
  vi.spyOn(globalThis, "fetch").mockResolvedValue(json(as("admin", { shipping: "view" })));

  render(<App />);
  await screen.findByRole("heading", { name: /Склад/, level: 1 });

  expect(within(screen.getByRole("main")).queryByText("только просмотр")).not.toBeInTheDocument();
});

it("names the level under the user from `access_level` when the payload has no role_label", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(json(as("foreman", { requests: "view" })));
  render(<App />);
  await screen.findByText("Добрый день, Сотрудник");
  expect(screen.getByText("Бригадир")).toBeInTheDocument();
});

describe("the update-failure banner", () => {
  const failure = { ok: false, kind: "update", reason: "обновление не собралось" };
  const serve = (me: Principal) => vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(me);
    if (path === "/update-status.json") return json(failure);
    if (path === "/version.json") return json({ version: "1" });
    throw new Error(`Unexpected request: ${path}`);
  });

  it("is shown to someone who edits more than their own work, and to full access", async () => {
    for (const me of [as("foreman", { warehouse: "edit" }), as("commercial", { requests: "edit" }), as("admin", {})]) {
      serve(me);
      const view = render(<App />);
      expect(await screen.findByText(/обновление не собралось/)).toBeInTheDocument();
      view.unmount();
      vi.restoreAllMocks();
    }
  });

  it("is not shown to an operator whose edit rights are their own tasks and requests", async () => {
    serve(as("operator", { newrequest: "edit", myrequests: "edit", myops: "edit", warehouse: "view" }));
    render(<App />);
    await screen.findByText("Добрый день, Сотрудник");
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.queryByText(/обновление не собралось/)).not.toBeInTheDocument();
  });
});

function DirtyScreen() { useUnsavedGuard(true, "Тестовый блок"); return null; }

describe("leaving a screen with unsaved edits", () => {
  const serve = (person = as("admin", {})) => vi.spyOn(globalThis, "fetch").mockImplementation(async input =>
    String(input) === "/api/auth/me" ? json(person) : String(input).includes("/auth/logout") ? json({}) : json({}, 404));
  const qs = (name: string) => new URLSearchParams(window.location.search).get(name);
  const settle = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 60)); });
  // A started history: [/?section=stock, /?section=access&tab=levels→(replaced) &tab=users], the screen on the last one.
  async function onAccess() {
    serve();
    window.history.replaceState({}, "", "/?section=stock");
    render(<App />);
    await screen.findByText("Добрый день, Сотрудник").catch(() => undefined);
    act(() => openPlace("access"));
    await settle();
    window.history.replaceState({}, "", "/?section=access&tab=users");
  }
  const addDirty = () => render(<DirtyScreen />);

  it("asks before openPlace (Ctrl+K, bell, home) and moves only after «Уйти без сохранения»", async () => {
    serve();
    render(<><App /><DirtyScreen /></>);
    await screen.findByText("Добрый день, Сотрудник");
    const before = window.location.href;
    act(() => openPlace("stock"));
    await screen.findByText("Уйти без сохранения?");
    expect(window.location.href).toBe(before);
    fireEvent.click(screen.getByRole("button", { name: "Вернуться к правкам" }));
    expect(window.location.href).toBe(before);
    act(() => openPlace("stock"));
    fireEvent.click(await screen.findByRole("button", { name: "Уйти без сохранения" }));
    expect(qs("section")).toBe("stock");
  });

  it("Back: the question, «Вернуться к правкам» brings back the exact address (replaced tab included), history intact", async () => {
    await onAccess();
    addDirty();
    const here = window.location.href, length = window.history.length;
    window.history.back(); await settle();
    await screen.findByText("Уйти без сохранения?");
    fireEvent.click(screen.getByRole("button", { name: "Вернуться к правкам" }));
    await settle();
    expect(window.location.href).toBe(here);
    expect(window.history.length).toBe(length);
    // the forward entry is still there: Back again, «Уйти», Forward lands on the same address
    window.history.back(); await settle();
    fireEvent.click(await screen.findByRole("button", { name: "Уйти без сохранения" }));
    expect(qs("section")).toBe("stock");
    expect(window.history.length).toBe(length);
  });

  it("Back twice while the question is open: one question, both steps undone on «Вернуться»", async () => {
    await onAccess();
    window.history.pushState({}, "", "/?section=access&tab=users&x=2");
    fireEvent(window, new PopStateEvent("popstate"));
    addDirty();
    const here = window.location.href;
    window.history.back(); await settle();
    window.history.back(); await settle();
    expect(screen.getAllByText("Уйти без сохранения?")).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Вернуться к правкам" }));
    await settle();
    expect(window.location.href).toBe(here);
  });

  it("Forward with unsaved edits asks too", async () => {
    await onAccess();
    window.history.back(); await settle();
    addDirty();
    window.history.forward(); await settle();
    await screen.findByText("Уйти без сохранения?");
  });

  it("a pure #hash change does not ask", async () => {
    await onAccess();
    addDirty();
    window.history.pushState({}, "", `${window.location.pathname}${window.location.search}#a`);
    window.history.pushState({}, "", `${window.location.pathname}${window.location.search}#b`);
    window.history.back(); await settle();
    expect(screen.queryByText("Уйти без сохранения?")).toBeNull();
  });

  it("a #hash change keeps the screen mounted (no new visit)", async () => {
    serve();
    window.history.replaceState({}, "", "/?section=stock");
    render(<App />);
    const heading = await screen.findByRole("heading", { level: 1, name: /Склад/ });
    window.history.pushState({}, "", `${window.location.pathname}${window.location.search}#a`);
    window.history.pushState({}, "", `${window.location.pathname}${window.location.search}#b`);
    window.history.back(); await settle();
    expect(screen.getByRole("heading", { level: 1, name: /Склад/ })).toBe(heading);
  });

  it("a step forward that does nothing does not swallow the next real Back", async () => {
    await onAccess();
    addDirty();
    const go = vi.spyOn(window.history, "go").mockImplementation(() => undefined);
    window.history.back(); await settle();
    fireEvent.click(await screen.findByRole("button", { name: "Вернуться к правкам" }));
    expect(go).toHaveBeenCalledWith(1);
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 400)); });
    go.mockRestore();
    window.history.pushState({}, "", "/?section=access&tab=users&y=1");
    fireEvent(window, new PopStateEvent("popstate"));
    window.history.back(); await settle();
    await screen.findByText("Уйти без сохранения?");
  });

  it("changes nothing without unsaved edits", async () => {
    serve();
    render(<App />);
    await screen.findByText("Добрый день, Сотрудник");
    act(() => openPlace("stock"));
    expect(qs("section")).toBe("stock");
    expect(screen.queryByText("Уйти без сохранения?")).toBeNull();
  });

  it("asks before «Выйти» and logs out only after «Уйти без сохранения»", async () => {
    const fetch = serve();
    render(<><App /><DirtyScreen /></>);
    await screen.findByText("Добрый день, Сотрудник");
    fireEvent.click(screen.getByRole("button", { name: "Выйти" }));
    await screen.findByText("Уйти без сохранения?");
    expect(fetch.mock.calls.some(([url]) => String(url).includes("/auth/logout"))).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Уйти без сохранения" }));
    await waitFor(() => expect(fetch.mock.calls.some(([url]) => String(url).includes("/auth/logout"))).toBe(true));
  });

  it("view-as switch asks first (the banner's «Вернуться к себе»)", async () => {
    const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async input => {
      if (String(input) === "/api/auth/me") return json(as("admin", {}, { viewing: { viewer: { id: "v", name: "Админ" }, until: null } }));
      return json({}, 404);
    });
    render(<><App /><DirtyScreen /></>);
    fireEvent.click(await screen.findByRole("button", { name: "Вернуться к себе" }));
    await screen.findByText("Уйти без сохранения?");
    expect(fetch.mock.calls.some(([url]) => String(url).includes("view-as"))).toBe(false);
  });
});
