import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "./App";
import { AUTH_REQUIRED_EVENT, SESSION_CHECK_EVENT, setSessionUser, type Principal } from "./api";
import { NOTIFICATIONS_CHANGED } from "./NotificationBell";

/* The application frame and the sign-in (walk 08.12): SHELL-03 the screen under «Сессия истекла» reloads its data,
   SHELL-04 another person signed in in another tab, SHELL-05 sign-out without a connection. */

const staffer: Principal = {
  user: { id: "10000000-0000-0000-0000-000000000001", email: "staff@example.test", name: "Сотрудник", department: "КБ" },
  roles: ["operator"],
  access_level: "operator",
  permissions: { requests: "view" },
};
const other: Principal = { ...staffer, user: { ...staffer.user, id: "20000000-0000-0000-0000-000000000002", name: "Смирнова Елена" } };
const admin: Principal = { ...staffer, roles: ["superadmin"], access_level: "superadmin", permissions: {} };

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const DIRECTORY = {
  users: [{
    id: "30000000-0000-0000-0000-000000000003", login: "smirnova", email: "smirnova@example.test", name: "Смирнова Елена",
    department: "Склад", access_level: "storekeeper", site: "ЦАР", active: true, shop_worker: false, site_master: false,
    pin_set: true, personnel_number: "", job_title: "Кладовщик", qualification: "", job_since: null, manager_id: null,
  }],
  departments: ["Склад"], department_heads: {}, levels: [{ key: "storekeeper", label: "Кладовщик", full: false }], sites: [],
};

afterEach(() => {
  setSessionUser(null);
  vi.restoreAllMocks();
  window.history.replaceState({}, "", "/");
});

it("SHELL-03: after «Сессия истекла» and a sign-in the screen under the dialog shows its data", async () => {
  let signedIn = true;
  let staffReads = 0;
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return signedIn ? json(admin) : json({ detail: "Требуется вход в ERP" }, 401);
    if (path === "/api/auth/staff") {
      staffReads += 1;
      // The cookie is gone by the time the screen reads its list.
      if (staffReads === 1) { signedIn = false; return json({ detail: "Требуется вход в ERP" }, 401); }
      return signedIn ? json(DIRECTORY) : json({ detail: "Требуется вход в ERP" }, 401);
    }
    if (path === "/api/auth/login") { signedIn = true; return json(admin); }
    if (path === "/api/notifications/unread") return json({ unread: 0 });
    return json({}, 404);
  });
  window.history.replaceState({}, "", "/?section=staff");
  render(<App />);

  expect(await screen.findByRole("heading", { name: "Сессия истекла" })).toBeInTheDocument();
  expect(screen.getByLabelText("Логин")).toHaveFocus();
  fireEvent.change(screen.getByLabelText("Логин"), { target: { value: "admin" } });
  fireEvent.change(screen.getByLabelText("Пароль"), { target: { value: "admin-password" } });
  fireEvent.click(screen.getByRole("button", { name: "Войти" }));

  expect(await screen.findByText("Смирнова Елена")).toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: "Сессия истекла" })).not.toBeInTheDocument();
  expect(screen.queryByText("Требуется вход в ERP")).not.toBeInTheDocument();
  const staffCall = fetch.mock.calls.find(([input]) => String(input) === "/api/auth/staff");
  expect(new Headers(staffCall?.[1]?.headers).get("X-ERP-User")).toBe(admin.user.id);
});

function serve(person: () => Principal | null, unread: (init?: RequestInit) => Response = () => json({ unread: 0 })) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/auth/me") {
      const who = person();
      return who ? json(who) : json({ detail: "Требуется вход в ERP" }, 401);
    }
    if (path === "/api/notifications/unread") return unread(init);
    if (path === "/api/auth/ui-settings") return json({ views: {} });
    return json({}, 404);
  });
}

it("SHELL-04: a refused request shows who signed in in another tab, and «Продолжить как …» opens their shell", async () => {
  let current = staffer;
  // The server refuses a request naming someone other than the session's person (middleware `X-ERP-User`).
  serve(() => current, (init) => new Headers(init?.headers).get("X-ERP-User") === current.user.id
    ? json({ unread: 0 })
    : json({ detail: { code: "session_changed", message: "В этом браузере вошёл другой сотрудник" } }, 409));
  render(<App />);
  await screen.findByText("Добрый день, Сотрудник");

  current = other; // tab 1 signed Смирнова in; this tab still shows «Сотрудник»
  act(() => { window.dispatchEvent(new Event(NOTIFICATIONS_CHANGED)); }); // the bell asks — refused with 409
  expect(await screen.findByRole("heading", { name: "Вошёл другой сотрудник" })).toBeInTheDocument();
  expect(screen.getByRole("dialog")).toHaveTextContent("В этом браузере выполнен вход: Смирнова Елена");
  fireEvent.click(screen.getByRole("button", { name: "Продолжить как Смирнова Елена" }));
  expect(await screen.findByText("Добрый день, Смирнова Елена")).toBeInTheDocument();
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

it("SHELL-04: the same person signed in again in another tab closes the expiry dialog by itself", async () => {
  let session: Principal | null = staffer;
  serve(() => session);
  render(<App />);
  await screen.findByText("Добрый день, Сотрудник");
  // Пока сессии нет, «кто вошёл» отвечает 401: любая проверка до входа (сообщение другой вкладки — в тестах и другого
  // файла: BroadcastChannel общий на потоки, — фокус окна) иначе закрывала диалог раньше, чем тест его увидел.
  session = null;
  act(() => { window.dispatchEvent(new Event(AUTH_REQUIRED_EVENT)); });
  expect(await screen.findByRole("heading", { name: "Сессия истекла" })).toBeInTheDocument();
  session = staffer;
  act(() => { window.dispatchEvent(new Event(SESSION_CHECK_EVENT)); });
  await waitFor(() => expect(screen.queryByRole("heading", { name: "Сессия истекла" })).not.toBeInTheDocument());
  expect(screen.getByText("Добрый день, Сотрудник")).toBeInTheDocument();
});

it("SHELL-05: «Выход не выполнен» without a connection says so in Russian and goes away when the server answers", async () => {
  let online = false;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(staffer);
    if (!online) throw new TypeError("Failed to fetch");
    if (path === "/api/notifications/unread") return json({ unread: 0 });
    return json({}, 404);
  });
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Выйти" }));
  const alert = await screen.findByText(/Выход не выполнен/);
  expect(alert).toHaveTextContent("Выход не выполнен: нет связи с ERP. Нажмите «Выйти» ещё раз, когда связь вернётся.");
  expect(alert.textContent).not.toContain("Failed to fetch");
  online = true;
  act(() => { window.dispatchEvent(new Event(NOTIFICATIONS_CHANGED)); });
  await waitFor(() => expect(screen.queryByText(/Выход не выполнен/)).not.toBeInTheDocument());
  expect(screen.getByText("Добрый день, Сотрудник")).toBeInTheDocument();
});

it("SHELL-04: B signed in and A back within seconds — the refused read goes on, no dialog", async () => {
  let refused = 0;
  serve(() => staffer, () => {
    // The first ask after the switch is refused (B held the cookie then); by the check A is back.
    if (refused === 1) { refused = 2; return json({ detail: { code: "session_changed", message: "Вошёл другой" } }, 409); }
    return json({ unread: refused === 2 ? 5 : 0 });
  });
  render(<App />);
  await screen.findByText("Добрый день, Сотрудник");
  refused = 1;
  act(() => { window.dispatchEvent(new Event(NOTIFICATIONS_CHANGED)); });
  expect(await screen.findByTestId("notif-badge")).toHaveTextContent("5");
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

it("a re-read after the password change shows «Режим админа» off at once", async () => {
  let current: Principal = { ...staffer, can_admin_mode: true, admin_mode: true, role_label: "Администратор · режим" };
  serve(() => current);
  render(<App />);
  expect(await screen.findByRole("button", { name: "Выйти из админа" })).toBeInTheDocument();
  current = { ...current, admin_mode: false, role_label: "Оператор" };
  act(() => { window.dispatchEvent(new Event(SESSION_CHECK_EVENT)); });
  expect(await screen.findByRole("button", { name: "Режим админа" })).toBeInTheDocument();
});
