import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { StaffPage } from "./StaffPage";
import type { StaffDirectory } from "./api";
import { formatServerClock, formatServerMoment } from "./serverTime";

const BLANK = { personnel_number: "", job_title: "", qualification: "", job_since: null, manager_id: null };
const NO_FLAGS = { shop_worker: false, site_master: false };
const LEVELS = [
  { key: "superadmin", label: "Суперадминистратор", full: true },
  { key: "commercial", label: "Коммерческое руководство", full: false },
  { key: "tech_lead", label: "Технический руководитель", full: false },
  { key: "pm", label: "Менеджер по проектам", full: false },
  { key: "storekeeper", label: "Кладовщик", full: false },
  { key: "foreman", label: "Бригадир", full: false },
  { key: "operator", label: "Оператор", full: false },
];
const DIRECTORY: StaffDirectory = {
  users: [
    { id: "u1", login: "admin", email: "admin@example.test", name: "Админов", department: "ИТ", access_level: "superadmin", site: "", active: true, pin_set: true, ...NO_FLAGS, ...BLANK },
    { id: "u2", login: "buyer@example.test", email: "buyer@example.test", name: "Закупкин", department: "Снабжение", access_level: "tech_lead", site: "ЦАР", active: true, pin_set: false, ...NO_FLAGS, ...BLANK },
  ],
  departments: ["ИТ", "Снабжение"],
  department_heads: {},
  levels: LEVELS,
  sites: [{ code: "ЦАР", city: "Москва" }, { code: "ЖУК", city: "Раменское" }],
};
// The session in «Режим админа»: full access, but not a superadministrator.
const ME_ADMIN = { user: { id: "u1", email: "admin@example.test", name: "Админов", department: "ИТ" }, roles: ["admin"], permissions: {}, access_level: "admin" };
const ME_SUPERADMIN = { ...ME_ADMIN, roles: ["superadmin"], access_level: "superadmin" };

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

afterEach(() => { vi.restoreAllMocks(); vi.useRealTimers(); });

/** Действие строки: меню «⋯» сотрудника, затем пункт. */
async function rowAction(action: string, person: string) {
  fireEvent.click(await screen.findByRole("button", { name: `Действия: ${person}` }));
  fireEvent.click(await screen.findByRole("menuitem", { name: action }));
}


/** Mocks the directory and the session; `handler` answers anything else (PUT / POST / DELETE), a throw is a failure. */
function serve(directory: StaffDirectory, handler: (path: string, init?: RequestInit) => Response | undefined = () => undefined, me = ME_ADMIN) {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    const answer = handler(path, init);
    if (answer) return answer;
    if (path === "/api/auth/me") return json(me);
    if (path === "/api/auth/staff") return json(directory);
    throw new Error(`Unexpected request: ${path}`);
  });
}

it("lists employees with the access level label and creates a new one with a level, the two flags and a password", async () => {
  let created: Record<string, unknown> | null = null;
  serve(DIRECTORY, (path, init) => {
    if (path === "/api/auth/staff" && init?.method === "POST") {
      created = JSON.parse(String(init.body));
      return json({ user: { ...DIRECTORY.users[1], id: "u3", login: "new@example.test", name: "Новиков" }, pin: "654321" }, 201);
    }
  });

  render(<StaffPage />);
  const list = await screen.findByRole("region", { name: "Сотрудники" });
  expect(within(list).getByRole("cell", { name: "Технический руководитель" })).toBeInTheDocument();
  expect(within(list).getByRole("cell", { name: "Суперадминистратор" })).toBeInTheDocument();
  expect(within(list).queryByRole("cell", { name: "Администратор" })).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: "+ Сотрудник" }));
  fireEvent.change(screen.getByLabelText("E-mail"), { target: { value: "new@example.test" } });
  fireEvent.change(screen.getByLabelText("ФИО"), { target: { value: "Новиков" } });
  fireEvent.change(screen.getByLabelText("Отдел"), { target: { value: "Снабжение" } });
  fireEvent.change(screen.getByLabelText("Площадка"), { target: { value: "ЖУК" } });
  expect(screen.getByLabelText("Уровень доступа")).toHaveValue("operator"); // the lowest level until someone picks another
  fireEvent.change(screen.getByLabelText("Уровень доступа"), { target: { value: "foreman" } });
  fireEvent.click(screen.getByLabelText("Монтажник (работает в цеху)"));
  fireEvent.change(screen.getByLabelText("Пароль"), { target: { value: "first-password" } });
  fireEvent.click(screen.getByRole("button", { name: "Завести сотрудника" }));

  await waitFor(() => expect(created).toEqual({
    login: "", email: "new@example.test", name: "Новиков", department: "Снабжение", access_level: "foreman", site: "ЖУК",
    password: "first-password", pin: "", shop_worker: true, site_master: false, ...BLANK,
  }));
  expect(created).not.toHaveProperty("role");
  expect(await screen.findByText(
    "Сотрудник Новиков заведён, вход — new@example.test, пароль — тот, что вы задали; PIN для ТСД — 654321 (запишите, больше не покажем)",
  )).toBeInTheDocument();
});

it("edits an employee, keeps the password when the field is empty and shows the last-admin refusal", async () => {
  const updates: unknown[] = [];
  serve(DIRECTORY, (path, init) => {
    if (path === "/api/auth/staff/u1" && init?.method === "PUT") {
      updates.push(JSON.parse(String(init.body)));
      return json({ detail: "Нужен хотя бы один активный суперадминистратор или администратор — иначе некому будет вернуть права." }, 409);
    }
  }, ME_SUPERADMIN);

  render(<StaffPage />);
  await rowAction("Править", "Админов");
  fireEvent.click(screen.getByLabelText("Вход разрешён"));
  fireEvent.click(screen.getByRole("button", { name: "Сохранить сотрудника" }));

  // The flags were not touched, so they are not sent and the server keeps them (KEEP).
  await waitFor(() => expect(updates).toEqual([
    { name: "Админов", department: "ИТ", access_level: "superadmin", site: "", active: false, password: null, pin: null, ...BLANK },
  ]));
  expect(await screen.findByRole("alert")).toHaveTextContent("Нужен хотя бы один активный суперадминистратор");
});

it("saves the department list and renames a department", async () => {
  const calls: Array<{ path: string; body: unknown }> = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (init?.method === "PUT" || init?.method === "POST") {
      const body = JSON.parse(String(init.body));
      calls.push({ path, body });
      if (path === "/api/auth/departments") return json({ departments: ["ИТ", "Снабжение", "Цех"] });
      if (path === "/api/auth/departments/rename") return json({ departments: ["ИТ", "Отдел снабжения"], users: 1 });
    }
    if (path === "/api/auth/staff") return json(DIRECTORY);
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<StaffPage />);
  fireEvent.change(await screen.findByLabelText("Список отделов"), { target: { value: "ИТ\nСнабжение\nЦех" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить отделы" }));
  expect(await screen.findByText("Список отделов сохранён")).toBeInTheDocument();

  fireEvent.change(screen.getByLabelText("Переименовать отдел"), { target: { value: "Снабжение" } });
  fireEvent.change(screen.getByLabelText("Новое название отдела"), { target: { value: "Отдел снабжения" } });
  fireEvent.click(screen.getByRole("button", { name: "Переименовать" }));
  expect(await screen.findByText("Отдел переименован, сотрудников перенесено: 1")).toBeInTheDocument();
  expect(calls).toEqual([
    { path: "/api/auth/departments", body: { departments: ["ИТ", "Снабжение", "Цех"] } },
    { path: "/api/auth/departments/rename", body: { source: "Снабжение", target: "Отдел снабжения" } },
  ]);
});

it("sets a new PIN from the employee form (portalStaffSave pin)", async () => {
  const updates: unknown[] = [];
  serve(DIRECTORY, (path, init) => {
    if (path === "/api/auth/staff/u2" && init?.method === "PUT") {
      updates.push(JSON.parse(String(init.body)));
      return json({ user: { ...DIRECTORY.users[1], pin_set: true } });
    }
  });

  render(<StaffPage />);
  await rowAction("Править", "Закупкин");
  fireEvent.change(screen.getByLabelText("Новый PIN"), { target: { value: "7654321" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить сотрудника" }));

  await waitFor(() => expect(updates).toEqual([
    { name: "Закупкин", department: "Снабжение", access_level: "tech_lead", site: "ЦАР", active: true, password: null, pin: "7654321", ...BLANK },
  ]));
  expect(await screen.findByText("Сохранено: Закупкин, PIN назначен, прежние входы закрыты")).toBeInTheDocument();
});

it("«Разрешительный ПИН» in the form: only set / not set with the date, and the administrator only resets it", async () => {
  const resets: string[] = [];
  const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValue(true);
  const withPin: StaffDirectory = { ...DIRECTORY, users: DIRECTORY.users.map((user) => user.id === "u2" ? { ...user, approval_pin_set: true, approval_pin_set_at: "2026-10-29T07:00:00+00:00" } : user) };
  serve(withPin, (path, init) => {
    if (path === "/api/auth/staff/u2/approval-pin" && init?.method === "DELETE") {
      resets.push(path);
      return json({ reset: true, set: false, set_at: null });
    }
  });

  render(<StaffPage />);
  await rowAction("Править", "Закупкин");
  const block = await screen.findByRole("group", { name: "Разрешительный ПИН" });
  expect(within(block).getByText("задан")).toBeInTheDocument();
  expect(within(block).getByText(/^· с 29.10.2026/)).toBeInTheDocument();
  expect(within(block).queryByRole("textbox")).not.toBeInTheDocument();  // never entered or shown here
  const reset = within(block).getByRole("button", { name: "Сбросить разрешительный ПИН" });

  fireEvent.click(reset);  // the confirmation was declined
  expect(confirm).toHaveBeenCalledWith(expect.stringContaining("Сбросить разрешительный ПИН сотрудника Закупкин?"));
  expect(resets).toEqual([]);
  fireEvent.click(reset);

  expect(await within(block).findByText("Разрешительный ПИН сброшен")).toBeInTheDocument();
  expect(resets).toEqual(["/api/auth/staff/u2/approval-pin"]);
  expect(within(block).getByText("не задан — сотрудник задаёт его сам в своей карточке")).toBeInTheDocument();
  expect(within(block).queryByRole("button", { name: "Сбросить разрешительный ПИН" })).not.toBeInTheDocument();
});

it("a person without an approval PIN shows «не задан» and no reset button; a new employee's form has no block", async () => {
  serve(DIRECTORY);
  render(<StaffPage />);
  await rowAction("Править", "Закупкин");
  const block = await screen.findByRole("group", { name: "Разрешительный ПИН" });
  expect(within(block).getByText("не задан — сотрудник задаёт его сам в своей карточке")).toBeInTheDocument();
  expect(within(block).queryByRole("button")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
  fireEvent.click(await screen.findByRole("button", { name: "+ Сотрудник" }));
  expect(screen.queryByRole("group", { name: "Разрешительный ПИН" })).not.toBeInTheDocument();
});

it("deletes an employee after confirmation and hides switched-off ones until asked", async () => {
  let directory: StaffDirectory = DIRECTORY;
  const deleted: string[] = [];
  vi.spyOn(window, "confirm").mockReturnValue(true);
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/auth/staff/u2" && init?.method === "DELETE") {
      deleted.push(path);
      directory = { ...DIRECTORY, users: DIRECTORY.users.map((user) => user.id === "u2" ? { ...user, active: false } : user) };
      return json({ user: { ...DIRECTORY.users[1], active: false }, deleted: false });
    }
    if (path === "/api/auth/staff") return json(directory);
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<StaffPage />);
  await rowAction("Удалить", "Закупкин");

  expect(await screen.findByText("Сотрудник Закупкин отключён и скрыт: за ним есть история работы")).toBeInTheDocument();
  expect(deleted).toEqual(["/api/auth/staff/u2"]);
  expect(screen.queryByText("Закупкин")).not.toBeInTheDocument();
  fireEvent.click(screen.getByLabelText("Показать отключённых (1)"));
  expect(screen.getByText("Закупкин")).toBeInTheDocument();
});

it("opens the personal card of a row and, when sent from a card, the edit form of that person at once", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    if (String(input) === "/api/auth/staff") return json(DIRECTORY);
    throw new Error(`Unexpected request: ${String(input)}`);
  });
  const openCard = vi.fn();
  const view = render(<StaffPage openCard={openCard} />);
  await rowAction("Открыть карточку", "Закупкин");
  expect(openCard).toHaveBeenCalledWith("u2");
  expect(screen.queryByRole("heading", { name: "Правка: Закупкин" })).not.toBeInTheDocument();
  view.unmount();

  render(<StaffPage openUserId="u2" />);
  expect(await screen.findByRole("heading", { name: "Правка: Закупкин" })).toBeInTheDocument();
});

// «Личная карточка»: Мастеров reports to Закупкин, Отключенов is switched off.
const TEAM: StaffDirectory = {
  ...DIRECTORY,
  users: [
    ...DIRECTORY.users,
    { id: "u3", login: "master", email: "master@example.test", name: "Мастеров", department: "Цех", access_level: "foreman", site: "ЖУК", active: true, shop_worker: false, site_master: true, ...BLANK, personnel_number: "FRX-0003", job_title: "Мастер участка", qualification: "5 разряд", manager_id: "u2" },
    { id: "u4", login: "off", email: "off@example.test", name: "Отключенов", department: "Цех", access_level: "operator", site: "", active: false, shop_worker: true, site_master: false, ...BLANK },
  ],
  departments: ["ИТ", "Снабжение", "Цех"],
  department_heads: { "ИТ": "u1" },
};

it("edits personnel fields and picks the manager from a searchable list without self, subordinates or switched-off people", async () => {
  const updates: unknown[] = [];
  serve(TEAM, (path, init) => {
    if (path === "/api/auth/staff/u2" && init?.method === "PUT") {
      updates.push(JSON.parse(String(init.body)));
      return json({ user: { ...TEAM.users[1], pin_set: false } });
    }
  });

  render(<StaffPage />);
  const staffTable = await screen.findByRole("region", { name: "Сотрудники" });
  expect(within(staffTable).getByText("FRX-0003")).toBeInTheDocument();
  expect(within(staffTable).getByText("Мастер участка")).toBeInTheDocument();
  expect(within(staffTable).getByText("5 разряд")).toBeInTheDocument();

  await rowAction("Править", "Закупкин");
  fireEvent.change(screen.getByLabelText("Табельный номер"), { target: { value: "FRX-0017" } });
  fireEvent.change(screen.getByLabelText("Должность"), { target: { value: "Специалист по снабжению" } });
  fireEvent.change(screen.getByLabelText("Категория / квалификация"), { target: { value: "1 категория" } });
  fireEvent.change(screen.getByLabelText("В должности с"), { target: { value: "2024-03-01" } });
  const manager = screen.getByRole("combobox", { name: "Руководитель" });
  fireEvent.focus(manager);
  const suggestions = screen.getByRole("listbox", { name: "Варианты: Руководитель" });
  expect(within(suggestions).getAllByRole("option").map((option) => option.textContent)).toEqual(["Админов · ИТ"]);
  fireEvent.mouseDown(screen.getByRole("option", { name: "Админов · ИТ" }));
  fireEvent.click(screen.getByRole("button", { name: "Сохранить сотрудника" }));

  await waitFor(() => expect(updates).toEqual([{
    name: "Закупкин", department: "Снабжение", access_level: "tech_lead", site: "ЦАР", active: true, password: null, pin: null,
    personnel_number: "FRX-0017", job_title: "Специалист по снабжению", qualification: "1 категория",
    job_since: "2024-03-01", manager_id: "u1",
  }]));
});

it("splits the form into «Кадры» and «Доступ в ERP», each with its own fields in a fixed order", async () => {
  serve(TEAM);
  const fieldsOf = (block: HTMLElement) => Array.from(block.querySelectorAll("[aria-label]")).map((field) => field.getAttribute("aria-label"));

  render(<StaffPage />);
  await rowAction("Править", "Закупкин");
  const form = document.getElementById("staff-edit-form") as HTMLElement;
  expect(within(form).getAllByRole("heading", { level: 3 }).map((heading) => heading.textContent)).toEqual(["Кадры", "Доступ в ERP"]);
  expect(fieldsOf(screen.getByRole("region", { name: "Кадры" }))).toEqual([
    "ФИО", "Должность", "Категория / квалификация", "Отдел", "Руководитель", "Табельный номер", "В должности с",
  ]);
  expect(fieldsOf(screen.getByRole("region", { name: "Доступ в ERP" }))).toEqual([
    "Уровень доступа", "Площадка", "Новый пароль", "Новый PIN", "Разрешительный ПИН", "Монтажник (работает в цеху)", "Мастер площадки", "Вход разрешён",
  ]);
  // The old mixed labels are gone: the access level is never called just «Роль» or «Роль доступа».
  expect(screen.queryByLabelText("Роль")).toBeNull();
  expect(screen.queryByLabelText("Роль доступа")).toBeNull();
  expect(screen.queryByLabelText("Место работы")).toBeNull();
});

it("puts the e-mail and login of a new employee into the access block, before the level", async () => {
  serve(DIRECTORY);
  render(<StaffPage />);
  fireEvent.click(await screen.findByRole("button", { name: "+ Сотрудник" }));
  const access = screen.getByRole("region", { name: "Доступ в ERP" });
  expect(Array.from(access.querySelectorAll("[aria-label]")).map((field) => field.getAttribute("aria-label"))).toEqual([
    "E-mail", "Логин", "Уровень доступа", "Площадка", "Пароль", "PIN", "Монтажник (работает в цеху)", "Мастер площадки",
  ]);
  expect(within(screen.getByRole("region", { name: "Кадры" })).queryByLabelText("E-mail")).toBeNull();
});

it("explains the level, the site and the two flags in tooltips", async () => {
  serve(DIRECTORY);
  render(<StaffPage />);
  await rowAction("Править", "Закупкин");
  expect(screen.getByLabelText("Уровень доступа").closest("label")).toHaveAttribute(
    "title", "что сотрудник может открывать и править в ERP; должность — в блоке «Кадры»",
  );
  expect(screen.getByLabelText("Площадка").closest("label")).toHaveAttribute(
    "title", "ЦАР / ЖУК — площадка, на которой работает сотрудник; пусто — все площадки",
  );
  expect(screen.getByLabelText("Монтажник (работает в цеху)").closest("label")).toHaveAttribute(
    "title", "Исполнитель операций в цеху: ему назначают задания производства",
  );
  expect(screen.getByLabelText("Мастер площадки").closest("label")).toHaveAttribute(
    "title", "Руководит монтажниками площадки: они видны в его личной карточке",
  );
});

it("offers the seven levels with the owner's names, no «Администратор»; «Суперадминистратор» is shut below a superadministrator", async () => {
  serve(DIRECTORY);
  render(<StaffPage />);
  await rowAction("Править", "Закупкин");
  const select = screen.getByLabelText("Уровень доступа");
  expect(select).toHaveValue("tech_lead");
  expect(within(select).getAllByRole("option").map((option) => option.textContent)).toEqual([
    "Суперадминистратор", "Коммерческое руководство", "Технический руководитель", "Менеджер по проектам", "Кладовщик",
    "Бригадир", "Оператор",
  ]);
  expect(within(select).getAllByRole("option").map((option) => (option as HTMLOptionElement).value)).toEqual([
    "superadmin", "commercial", "tech_lead", "pm", "storekeeper", "foreman", "operator",
  ]);
  await waitFor(() => expect(within(select).getByRole("option", { name: "Суперадминистратор" })).toBeDisabled());
  expect(within(select).getByRole("option", { name: "Суперадминистратор" })).toHaveAttribute(
    "title", "Уровень «Суперадминистратор» выдаёт и снимает только суперадминистратор",
  );
  for (const name of ["Коммерческое руководство", "Технический руководитель", "Менеджер по проектам", "Кладовщик", "Бригадир", "Оператор"]) {
    expect(within(select).getByRole("option", { name })).toBeEnabled();
  }
});

it("a superadministrator can give any level, an administrator cannot move a holder of a full level", async () => {
  serve(DIRECTORY, () => undefined, ME_SUPERADMIN);
  const view = render(<StaffPage />);
  await rowAction("Править", "Закупкин");
  await waitFor(() => expect(within(screen.getByLabelText("Уровень доступа")).getByRole("option", { name: "Суперадминистратор" })).toBeEnabled());
  expect(within(screen.getByLabelText("Уровень доступа")).getByRole("option", { name: "Кладовщик" })).toBeEnabled();
  fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
  await rowAction("Править", "Админов");
  expect(screen.getByLabelText("Уровень доступа")).toBeEnabled();
  view.unmount();
  vi.restoreAllMocks();

  serve(DIRECTORY); // the session is in «Режим админа»
  render(<StaffPage />);
  await rowAction("Править", "Админов");
  const select = screen.getByLabelText("Уровень доступа");
  expect(select).toHaveValue("superadmin");
  expect(select).toBeDisabled();
  expect(select.closest("label")).toHaveAttribute("title", expect.stringContaining("только суперадминистратор"));
});

it("sends a flag only when its switch was touched (the rest is KEEP) and shows the server's refusal in the banner", async () => {
  const updates: Array<Record<string, unknown>> = [];
  serve(TEAM, (path, init) => {
    if (path === "/api/auth/staff/u3" && init?.method === "PUT") {
      updates.push(JSON.parse(String(init.body)));
      return updates.length === 1
        ? json({ detail: "Уровень «Суперадминистратор» выдаёт и снимает только суперадминистратор." }, 403)
        : json({ user: { ...TEAM.users[2], shop_worker: true, site_master: false } });
    }
  });

  render(<StaffPage />);
  await rowAction("Править", "Мастеров");
  expect(screen.getByLabelText("Монтажник (работает в цеху)")).not.toBeChecked();
  expect(screen.getByLabelText("Мастер площадки")).toBeChecked();
  expect(screen.getByLabelText("Мастер площадки")).toHaveAttribute("role", "switch");

  // Nothing touched: no flag in the request.
  fireEvent.click(screen.getByRole("button", { name: "Сохранить сотрудника" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("выдаёт и снимает только суперадминистратор");
  expect(updates[0]).not.toHaveProperty("shop_worker");
  expect(updates[0]).not.toHaveProperty("site_master");
  expect(updates[0]).toMatchObject({ access_level: "foreman" });

  // Both switches turned: both flags are sent, as booleans.
  fireEvent.click(screen.getByLabelText("Монтажник (работает в цеху)"));
  fireEvent.click(screen.getByLabelText("Мастер площадки"));
  fireEvent.click(screen.getByRole("button", { name: "Сохранить сотрудника" }));
  await waitFor(() => expect(updates).toHaveLength(2));
  expect(updates[1]).toMatchObject({ shop_worker: true, site_master: false });

  // A switch turned and turned back is untouched again.
  await rowAction("Править", "Мастеров");
  fireEvent.click(screen.getByLabelText("Монтажник (работает в цеху)"));
  fireEvent.click(screen.getByLabelText("Монтажник (работает в цеху)"));
  fireEvent.click(screen.getByRole("button", { name: "Сохранить сотрудника" }));
  await waitFor(() => expect(updates).toHaveLength(3));
  expect(updates[2]).not.toHaveProperty("shop_worker");
});

it("keeps the position and the access level in separate table columns", async () => {
  serve(TEAM);
  render(<StaffPage />);
  const table = await screen.findByRole("region", { name: "Сотрудники" });
  const headers = within(table).getAllByRole("columnheader").map((header) => header.textContent);
  // E-mail waits in «Колонки» (ADMIN-05: «Вход» and «⋯» fit 1366 px).
  expect(headers.slice(0, 9)).toEqual(["ФИО", "Таб. №", "Должность", "Логин", "Отдел", "Площадка", "Доступ", "PIN", "Вход"]);
  const cell = (name: string, column: string) => {
    const row = within(table).getByText(name).closest("tr") as HTMLElement;
    return within(row).getAllByRole("cell")[headers.indexOf(column)];
  };
  // The position column carries the position and the qualification, never the access level.
  expect(cell("Мастеров", "Должность")).toHaveTextContent("Мастер участка5 разряд");
  expect(cell("Мастеров", "Доступ")).toHaveTextContent("Бригадир");
  expect(cell("Закупкин", "Должность")).toHaveTextContent("—");
  expect(cell("Закупкин", "Должность")).not.toHaveTextContent("Технический руководитель");
  expect(cell("Закупкин", "Доступ")).toHaveTextContent("Технический руководитель");
  expect(cell("Админов", "Доступ")).toHaveTextContent("Суперадминистратор");
  expect(cell("Админов", "Логин")).toHaveTextContent(/^admin$/);
  expect(cell("Закупкин", "Логин")).toHaveTextContent(/^buyer@example.test$/);
});

it("shows the current manager and refuses a name typed but not picked from the list", async () => {
  const updates: unknown[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (init?.method === "PUT") updates.push(path);
    if (path === "/api/auth/staff") return json(TEAM);
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<StaffPage />);
  await rowAction("Править", "Мастеров");
  const manager = screen.getByRole("combobox", { name: "Руководитель" });
  expect(manager).toHaveValue("Закупкин · Снабжение");
  expect(screen.getByLabelText("Табельный номер")).toHaveValue("FRX-0003");

  fireEvent.change(manager, { target: { value: "Кто-то" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить сотрудника" }));

  expect(await screen.findByRole("alert")).toHaveTextContent("Руководитель «Кто-то» не найден — выберите из списка");
  expect(updates).toEqual([]);
});

it("opened from the card, the form already names the manager", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    if (String(input) === "/api/auth/staff") return json(TEAM);
    throw new Error(`Unexpected request: ${String(input)}`);
  });

  render(<StaffPage openUserId="u3" />);

  expect(await screen.findByRole("heading", { name: "Правка: Мастеров" })).toBeInTheDocument();
  expect(screen.getByRole("combobox", { name: "Руководитель" })).toHaveValue("Закупкин · Снабжение");
});

it("assigns and removes a department head", async () => {
  const calls: unknown[] = [];
  let heads: Record<string, string> = { "ИТ": "u1" };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/auth/departments/head" && init?.method === "PUT") {
      const body = JSON.parse(String(init.body));
      calls.push(body);
      heads = body.head_id ? { ...heads, [body.department]: body.head_id } : { "ИТ": "u1" };
      return json({ departments: TEAM.departments, department_heads: heads });
    }
    if (path === "/api/auth/staff") return json(TEAM);
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<StaffPage />);
  const headsTable = await screen.findByRole("table", { name: "Руководители отделов" });
  expect(within(headsTable).getByText("Админов")).toBeInTheDocument();

  fireEvent.change(screen.getByLabelText("Отдел для руководителя"), { target: { value: "Снабжение" } });
  fireEvent.change(screen.getByRole("combobox", { name: "Руководитель отдела" }), { target: { value: "Закупкин · Снабжение" } });
  fireEvent.click(screen.getByRole("button", { name: "Назначить руководителя" }));
  expect(await screen.findByText("Руководитель отдела «Снабжение» — Закупкин")).toBeInTheDocument();
  expect(within(headsTable).getByText("Закупкин")).toBeInTheDocument();

  fireEvent.change(screen.getByRole("combobox", { name: "Руководитель отдела" }), { target: { value: "" } });
  fireEvent.click(screen.getByRole("button", { name: "Снять руководителя" }));
  expect(await screen.findByText("У отдела «Снабжение» больше нет руководителя")).toBeInTheDocument();
  expect(calls).toEqual([{ department: "Снабжение", head_id: "u2" }, { department: "Снабжение", head_id: null }]);
});

it("opens the card by a click on the whole row; edit and delete sit in the row menu, delete last and in red", async () => {
  serve(DIRECTORY);
  const openCard = vi.fn();
  render(<StaffPage openCard={openCard} />);
  const list = await screen.findByRole("region", { name: "Сотрудники" });
  expect(within(list).queryByRole("button", { name: /^(Править|Удалить|Карточка)/ })).not.toBeInTheDocument();

  fireEvent.click(within(list).getByText("Закупкин"));
  expect(openCard).toHaveBeenCalledWith("u2");
  expect(screen.queryByRole("heading", { name: "Правка: Закупкин" })).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "Действия: Закупкин" }));
  const items = screen.getAllByRole("menuitem");
  expect(items.map((item) => item.textContent)).toEqual(["Открыть карточку", "Править", "Удалить"]);
  expect(items[2]).toHaveClass("danger");
  expect(openCard).toHaveBeenCalledTimes(1); // the menu itself does not open the card
  fireEvent.keyDown(document, { key: "Escape" });
  expect(screen.queryByRole("menu")).not.toBeInTheDocument();
});

it("without a card handler a click on the row opens the edit form", async () => {
  serve(DIRECTORY);
  render(<StaffPage />);
  const list = await screen.findByRole("region", { name: "Сотрудники" });
  fireEvent.click(within(list).getByText("Закупкин"));
  expect(await screen.findByRole("heading", { name: "Правка: Закупкин" })).toBeInTheDocument();
});

// ── Walk 08.12 (ADMIN-05/06/08/11/17, SHELL-17) ───────────────────────────────────────────────────────────────────────

/** Noon: the end of a lock a few minutes away is the same day whenever the tests run. */
const atNoon = () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(2026, 11, 22, 12, 0));
};

it("shows the PIN state and a sign-in lock, and the administrator lifts the lock from the row menu", async () => {
  atNoon();
  const until = new Date(Date.now() + 7 * 60_000).toISOString(); // an answer that knows no devices
  const released: string[] = [];
  const locked: StaffDirectory = { ...DIRECTORY, users: [DIRECTORY.users[0], { ...DIRECTORY.users[1], login_locked_until: until }] };
  serve(locked, (path, init) => {
    if (path === "/api/auth/staff/u2/login-lock/release" && init?.method === "POST") { released.push(path); return json({ released: 1 }); }
  });
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
  render(<StaffPage />);
  const list = await screen.findByRole("region", { name: "Сотрудники" });
  expect(within(list).getByRole("columnheader", { name: /PIN/ })).toBeInTheDocument();
  const buyerRow = within(list).getByText("Закупкин").closest("tr") as HTMLElement;
  expect(within(buyerRow).getByText("не задан")).toBeInTheDocument();
  const time = new Date(until).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
  expect(within(buyerRow).getByText(`закрыт до ${time}`)).toBeInTheDocument();
  // An unlocked employee has no such item.
  fireEvent.click(screen.getByRole("button", { name: "Действия: Админов" }));
  expect(screen.queryByRole("menuitem", { name: "Снять блокировку входа" })).toBeNull();
  fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
  await rowAction("Снять блокировку входа", "Закупкин");
  expect(confirm).toHaveBeenCalledWith(expect.stringContaining("Снять блокировку входа сотрудника Закупкин?"));
  expect(await screen.findByText("Блокировка входа снята: Закупкин")).toBeInTheDocument();
  expect(released).toEqual(["/api/auth/staff/u2/login-lock/release"]);
  expect(within(buyerRow).getByText("активен")).toBeInTheDocument();
});

it("tells a sign-in closed for new devices from a locked one, and dates a lock that lasts till tomorrow", async () => {
  atNoon();
  const soon = new Date(Date.now() + 4 * 60_000).toISOString();
  const tomorrow = new Date(Date.now() + 24 * 60 * 60_000).toISOString();
  const locked: StaffDirectory = { ...DIRECTORY, users: [
    { ...DIRECTORY.users[0], pin_sign_in: false, login_locked_until: tomorrow, login_locks: [
      { what: "пароль", until: soon, sign_in: true, new_devices: false }, { what: "пароль", until: tomorrow, sign_in: true, new_devices: true },
    ] },
    { ...DIRECTORY.users[1], pin_sign_in: true, login_locked_until: tomorrow, login_locks: [
      { what: "пароль", until: soon, sign_in: true, new_devices: true }, { what: "PIN", until: tomorrow, sign_in: true, new_devices: true },
    ] },
  ] };
  serve(locked, (path) => path === "/api/auth/staff/u2/login-lock/release" ? json({ released: 2 }) : undefined);
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
  render(<StaffPage />);
  const list = await screen.findByRole("region", { name: "Сотрудники" });
  const clock = (iso: string) => formatServerClock(iso);
  const boss = within(within(list).getByText("Админов").closest("tr") as HTMLElement);
  // Nowhere to sign in: it opens again when their own device does.
  expect(boss.getByText(`закрыт до ${clock(soon)}`).closest(".status-chip")).toHaveAttribute("data-tone", "danger");
  expect(boss.getByText("закрыт")).toHaveClass("staff-lock-short"); // the word a laptop shows: not the colour alone
  const pin = boss.getByText("не нужен"); // a PIN does not sign an administrator in
  expect(pin).toHaveAttribute("data-tone", "neutral");
  expect(pin).toHaveAttribute("title", "Администраторы входят только по логину и паролю");
  const buyer = within(within(list).getByText("Закупкин").closest("tr") as HTMLElement);
  const chip = buyer.getByText(`закрыт для новых до ${formatServerMoment(tomorrow)}`).closest(".status-chip");
  expect(buyer.getByText("частично")).toHaveClass("staff-lock-short");
  expect(chip).toHaveAttribute("data-tone", "warning");
  const what = `PIN — до ${formatServerMoment(tomorrow)} (на новых устройствах); пароль — до ${clock(soon)} (на новых устройствах)`;
  expect(chip).toHaveAttribute("title", expect.stringContaining(what));
  await rowAction("Снять блокировку входа", "Закупкин");
  expect(confirm).toHaveBeenCalledWith(`Снять блокировку входа сотрудника Закупкин? Закрыто после неверных попыток: ${what}.`);
  expect(await buyer.findByText("активен")).toBeInTheDocument();
});

it("«Вход» is red only when the sign-in itself is closed; everything closed is in the tooltip and is lifted together", async () => {
  atNoon();
  const at = (minutes: number) => new Date(Date.now() + minutes * 60_000).toISOString();
  const clock = (minutes: number) => formatServerClock(at(minutes));
  const signature = { what: "подтверждение паролем или PIN", until: at(50), sign_in: false, new_devices: false };
  const cases = [
    // A signature or an approval typed wrong: the employee signs in as ever.
    { locks: [signature], text: `закрыто подтверждение до ${clock(50)}`, tone: "warning", short: "частично",
      what: `подтверждение паролем или PIN — до ${clock(50)}` },
    // One terminal: they sign in on the others.
    { locks: [{ what: "PIN", until: at(5), sign_in: true, new_devices: false }], text: `закрыт на устройстве до ${clock(5)}`, tone: "warning",
      short: "частично", what: `PIN — до ${clock(5)} (на знакомом устройстве)` },
    // The word and the time are the sign-in's, not the signature's that lasts longer.
    { locks: [signature, { what: "PIN", until: at(15), sign_in: true, new_devices: true }], text: `закрыт для новых до ${clock(15)}`, tone: "warning",
      short: "частично", what: `подтверждение паролем или PIN — до ${clock(50)}; PIN — до ${clock(15)} (на новых устройствах)` },
    // The password on their own device and the PIN on new ones: each is still open somewhere.
    { locks: [{ what: "пароль", until: at(5), sign_in: true, new_devices: false }, { what: "PIN", until: at(15), sign_in: true, new_devices: true }],
      text: `закрыт для новых до ${clock(15)}`, tone: "warning", short: "частично",
      what: `PIN — до ${clock(15)} (на новых устройствах); пароль — до ${clock(5)} (на знакомом устройстве)` },
    { locks: [signature, { what: "PIN", until: at(5), sign_in: true, new_devices: false }, { what: "PIN", until: at(15), sign_in: true, new_devices: true }],
      text: `закрыт до ${clock(5)}`, tone: "danger", short: "закрыт",
      what: `подтверждение паролем или PIN — до ${clock(50)}; PIN — до ${clock(15)} (на новых устройствах); PIN — до ${clock(5)} (на знакомом устройстве)` },
  ];
  for (const { locks, text, tone, short, what } of cases) {
    serve({ ...DIRECTORY, users: [{ ...DIRECTORY.users[1], login_locked_until: null, login_locks: locks }] });
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    render(<StaffPage />);
    const row = within((await screen.findByText("Закупкин")).closest("tr") as HTMLElement);
    const chip = row.getByText(text).closest(".status-chip");
    expect(chip).toHaveAttribute("data-tone", tone);
    expect(row.getByText(short)).toHaveClass("staff-lock-short");
    expect(chip).toHaveAttribute("title", `Неверные попытки входа: ${what}. «⋯» → «Снять блокировку входа»`);
    await rowAction("Снять блокировку входа", "Закупкин");
    expect(confirm).toHaveBeenCalledWith(`Снять блокировку входа сотрудника Закупкин? Закрыто после неверных попыток: ${what}.`);
    cleanup();
    vi.restoreAllMocks();
  }
});

it("in «Режим админа» the password and PIN of a superadministrator are closed", async () => {
  serve(DIRECTORY);
  render(<StaffPage />);
  await rowAction("Править", "Админов");
  expect(screen.getByLabelText("Новый пароль")).toBeDisabled();
  expect(screen.getByLabelText("Новый PIN")).toBeDisabled();
  // The field itself says why: a tooltip is not there on a touch screen.
  expect(screen.getByLabelText("Новый пароль")).toHaveAttribute("placeholder", "меняет суперадминистратор");
  expect(screen.getByLabelText("Новый PIN")).toHaveAttribute("placeholder", "меняет суперадминистратор");
  cleanup();
  vi.restoreAllMocks();
  serve(DIRECTORY, () => undefined, ME_SUPERADMIN);
  render(<StaffPage />);
  await rowAction("Править", "Админов");
  await waitFor(() => expect(screen.getByLabelText("Новый пароль")).toBeEnabled());
  expect(screen.getByLabelText("Новый PIN")).toBeEnabled();
});

it("a superadministrator is created without a PIN: the banner and the copy name only the password", async () => {
  const copied: string[] = [];
  vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText: async (text: string) => { copied.push(text); } } });
  serve(DIRECTORY, (path, init) => {
    if (path === "/api/auth/staff" && init?.method === "POST") {
      return json({ user: { ...DIRECTORY.users[0], id: "u3", login: "direktorov", name: "Директоров", pin_set: false, pin_sign_in: false }, pin: "", generated_password: "Qx7mK2pLw9Zt" }, 201);
    }
  }, ME_SUPERADMIN);
  render(<StaffPage />);
  fireEvent.click(await screen.findByRole("button", { name: "+ Сотрудник" }));
  fireEvent.change(screen.getByLabelText("ФИО"), { target: { value: "Директоров" } });
  expect(screen.getByLabelText("PIN")).toHaveAttribute("placeholder", "6–8 цифр, пусто — сгенерируем и покажем");
  fireEvent.change(screen.getByLabelText("Уровень доступа"), { target: { value: "superadmin" } });
  expect(screen.getByLabelText("PIN")).toHaveAttribute("placeholder", "не нужен: вход только по паролю");
  fireEvent.click(screen.getByRole("button", { name: "Завести сотрудника" }));
  expect(await screen.findByText("Сотрудник Директоров заведён, вход — direktorov, пароль — Qx7mK2pLw9Zt (запишите, больше не покажем)")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Скопировать" }));
  await waitFor(() => expect(copied).toEqual(["Логин: direktorov\nПароль: Qx7mK2pLw9Zt"]));
  vi.unstubAllGlobals();
});

it("offers «Снять все блокировки входа» while devices are locked", async () => {
  let devices = 2;
  serve(DIRECTORY, (path, init) => {
    if (path === "/api/auth/staff" && !init?.method) return json({ ...DIRECTORY, locked_devices: devices });
    if (path === "/api/auth/login-locks/release" && init?.method === "POST") { devices = 0; return json({ released: 3 }); }
  });
  vi.spyOn(window, "confirm").mockReturnValue(true);
  render(<StaffPage />);
  expect(await screen.findByText(/Вход закрыт с устройств после неверных попыток: 2/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Снять все блокировки входа" }));
  expect(await screen.findByText("Все блокировки входа сняты")).toBeInTheDocument();
  expect(screen.queryByText(/Вход закрыт с устройств/)).toBeNull();
});

it("hides the empty «Таб. №» column until someone has a number", async () => {
  serve(DIRECTORY);
  render(<StaffPage />);
  const list = await screen.findByRole("region", { name: "Сотрудники" });
  expect(within(list).queryByRole("columnheader", { name: /Таб\. №/ })).toBeNull();
});

it("asks before a filled form is closed, and closes an untouched one at once", async () => {
  serve(DIRECTORY);
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
  render(<StaffPage />);
  fireEvent.click(await screen.findByRole("button", { name: "+ Сотрудник" }));
  fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
  expect(confirm).not.toHaveBeenCalled();
  expect(screen.queryByLabelText("ФИО")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "+ Сотрудник" }));
  fireEvent.change(screen.getByLabelText("ФИО"), { target: { value: "Новиков" } });
  fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
  expect(confirm).toHaveBeenCalledWith("Закрыть без сохранения? Введённое в форме пропадёт.");
  expect(screen.getByLabelText("ФИО")).toHaveValue("Новиков");
});

it("warns before a namesake is created", async () => {
  let created = 0;
  serve(DIRECTORY, (path, init) => {
    if (path === "/api/auth/staff" && init?.method === "POST") { created += 1; return json({ user: { ...DIRECTORY.users[1], id: "u3" }, pin: "654321" }, 201); }
  });
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
  render(<StaffPage />);
  fireEvent.click(await screen.findByRole("button", { name: "+ Сотрудник" }));
  fireEvent.change(screen.getByLabelText("ФИО"), { target: { value: " закупкин " } });
  fireEvent.click(screen.getByRole("button", { name: "Завести сотрудника" }));
  await waitFor(() => expect(confirm).toHaveBeenCalledWith("Сотрудник «Закупкин» уже есть (Снабжение). Завести ещё одного с тем же ФИО?"));
  expect(created).toBe(0);
});

/** Opens «+ Сотрудник» with a name filled, the way most of the cases below start. */
function openNewForm(name = "Проверкин") {
  fireEvent.click(screen.getByRole("button", { name: "+ Сотрудник" }));
  fireEvent.change(screen.getByLabelText("ФИО"), { target: { value: name } });
}

it("shows the server's refusal inside the employee window, not in the page banner under the overlay (ADM-01)", async () => {
  serve(DIRECTORY, (path, init) => {
    if (path === "/api/auth/staff" && init?.method === "POST") return json({ detail: "Табельный номер «FRX-0100» уже занят." }, 409);
  });
  render(<StaffPage />);
  await screen.findByRole("region", { name: "Сотрудники" });
  openNewForm();
  fireEvent.click(screen.getByRole("button", { name: "Завести сотрудника" }));

  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Табельный номер «FRX-0100» уже занят.");
  expect(screen.getByRole("dialog").contains(alert)).toBe(true);
  expect(screen.getAllByRole("alert")).toHaveLength(1);
  // The window stays open for a fix; the next attempt clears the old text.
  expect(screen.getByLabelText("ФИО")).toHaveValue("Проверкин");
});

it("blocks the save until the name, PIN and password pass the server's rules, and says why (ADM-11)", async () => {
  const sent: unknown[] = [];
  serve(DIRECTORY, (path, init) => {
    if (path === "/api/auth/staff" && init?.method === "POST") sent.push(JSON.parse(String(init.body)));
  });
  render(<StaffPage />);
  await screen.findByRole("region", { name: "Сотрудники" });
  fireEvent.click(screen.getByRole("button", { name: "+ Сотрудник" }));
  const save = screen.getByRole("button", { name: "Завести сотрудника" });
  expect(save).toBeDisabled();
  expect(screen.getByText("Укажите ФИО")).toBeInTheDocument();

  fireEvent.change(screen.getByLabelText("ФИО"), { target: { value: "Проверкин" } });
  expect(save).toBeEnabled();
  fireEvent.change(screen.getByLabelText("PIN"), { target: { value: "12345" } });
  expect(save).toBeDisabled();
  expect(screen.getByText("PIN — 6–8 цифр")).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("PIN"), { target: { value: "123456" } });
  fireEvent.change(screen.getByLabelText("Пароль"), { target: { value: "short" } });
  expect(save).toBeDisabled();
  expect(screen.getByText("Пароль — от 8 до 128 символов")).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Пароль"), { target: { value: "long-enough-1" } });
  expect(save).toBeEnabled();
  expect(sent).toEqual([]);
});

it("names the server's field ids in Russian in a refusal (ADM-11)", async () => {
  serve(DIRECTORY, (path, init) => {
    if (path === "/api/auth/staff" && init?.method === "POST") {
      return json({ detail: [{ loc: ["body", "name"], msg: "String should have at least 1 character", type: "string_too_short" }] }, 422);
    }
  });
  render(<StaffPage />);
  await screen.findByRole("region", { name: "Сотрудники" });
  openNewForm();
  fireEvent.click(screen.getByRole("button", { name: "Завести сотрудника" }));
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).not.toMatch(/«name»/);
});

it("shows the server-generated password once with the PIN for a new employee left without one (ADM-02)", async () => {
  let created: Record<string, unknown> = {};
  serve(DIRECTORY, (path, init) => {
    if (path === "/api/auth/staff" && init?.method === "POST") {
      created = JSON.parse(String(init.body));
      return json({ user: { ...DIRECTORY.users[1], id: "u3", login: "novikov", name: "Новиков" }, pin: "654321", generated_password: "Qx7mK2pLw9Zt" }, 201);
    }
  });
  render(<StaffPage />);
  await screen.findByRole("region", { name: "Сотрудники" });
  openNewForm("Новиков");
  fireEvent.click(screen.getByRole("button", { name: "Завести сотрудника" }));

  const banner = await screen.findByText(/заведён, вход — novikov/);
  expect(banner).toHaveTextContent("пароль — Qx7mK2pLw9Zt; PIN для ТСД — 654321");
  expect(created.password).toBe(""); // the browser generates nothing: the server does
  expect(created.pin).toBe("");
});

it("a switched-off employee's menu offers «Включить вход», not «Удалить» (ADM-12)", async () => {
  const off = { ...DIRECTORY.users[1], active: false };
  const updates: Array<Record<string, unknown>> = [];
  let directory: StaffDirectory = { ...DIRECTORY, users: [DIRECTORY.users[0], off] };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(ME_ADMIN);
    if (path === "/api/auth/staff/u2" && init?.method === "PUT") {
      updates.push(JSON.parse(String(init.body)));
      directory = DIRECTORY;
      return json({ user: DIRECTORY.users[1] });
    }
    if (path === "/api/auth/staff") return json(directory);
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<StaffPage />);
  fireEvent.click(await screen.findByLabelText("Показать отключённых (1)"));
  fireEvent.click(await screen.findByRole("button", { name: "Действия: Закупкин" }));
  expect(screen.queryByRole("menuitem", { name: "Удалить" })).toBeNull();
  fireEvent.click(screen.getByRole("menuitem", { name: "Включить вход" }));
  expect(await screen.findByText("Вход включён: Закупкин")).toBeInTheDocument();
  expect(updates[0]).toMatchObject({ active: true, name: "Закупкин", access_level: "tech_lead" });
});

function serveCreate(afterCreate: () => Response | undefined = () => undefined) {
  let created = false;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(ME_ADMIN);
    if (path === "/api/auth/staff" && init?.method === "POST") {
      created = true;
      return json({ user: { ...DIRECTORY.users[1], id: "u3", login: "novikov", name: "Новиков" }, pin: "654321", generated_password: "Qx7mK2pLw9Zt" }, 201);
    }
    if (path === "/api/auth/staff") return (created && afterCreate()) || json(DIRECTORY);
    throw new Error(`Unexpected request: ${path}`);
  });
}

it("shows the credentials even when the list reload after creating fails, and says so separately", async () => {
  serveCreate(() => json({ detail: "Сервер недоступен" }, 503));
  render(<StaffPage />);
  await screen.findByRole("region", { name: "Сотрудники" });
  openNewForm("Новиков");
  fireEvent.click(screen.getByRole("button", { name: "Завести сотрудника" }));
  expect(await screen.findByText(/пароль — Qx7mK2pLw9Zt; PIN для ТСД — 654321/)).toBeInTheDocument();
  expect(await screen.findByRole("alert")).toHaveTextContent("заведён, но список не обновился");
  expect(screen.getByRole("alert")).not.toHaveTextContent("Qx7mK2pLw9Zt");
});

it("hides the credentials by «Скрыть», after copying and after two minutes; they do not outlive the page, nor reach any storage", async () => {
  const writeText = vi.fn(async () => undefined);
  Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
  serveCreate();
  const view = render(<StaffPage />);
  await screen.findByRole("region", { name: "Сотрудники" });
  const create = async () => {
    openNewForm("Новиков");
    fireEvent.change(screen.getByLabelText("Пароль"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Завести сотрудника" }));
    await screen.findByText(/пароль — Qx7mK2pLw9Zt/);
  };
  await create();
  // Typing in the form never writes the secrets to a storage.
  expect(JSON.stringify([sessionStorage, localStorage])).not.toMatch(/Qx7mK2pLw9Zt|654321/);
  fireEvent.click(screen.getByRole("button", { name: "Скрыть" }));
  expect(screen.queryByText(/Qx7mK2pLw9Zt/)).toBeNull();

  await create();
  fireEvent.click(screen.getByRole("button", { name: "Скопировать" }));
  await waitFor(() => expect(screen.queryByText(/Qx7mK2pLw9Zt/)).toBeNull());
  expect(writeText).toHaveBeenCalledWith(expect.stringContaining("Пароль: Qx7mK2pLw9Zt"));

  // The two-minute clock: catch the timer the page sets for the banner and fire it.
  const real = window.setTimeout.bind(window);
  const clocks: Array<{ run: () => void; ms: number }> = [];
  const spy = vi.spyOn(window, "setTimeout").mockImplementation(((run: () => void, ms?: number) => {
    if (ms === 120_000) { clocks.push({ run, ms }); return 0; }
    return real(run, ms);
  }) as typeof window.setTimeout);
  await create();
  expect(screen.getByText(/Qx7mK2pLw9Zt/)).toBeInTheDocument();
  expect(clocks.length).toBeGreaterThan(0);
  act(() => clocks.forEach((clock) => clock.run()));
  expect(screen.queryByText(/Qx7mK2pLw9Zt/)).toBeNull();
  spy.mockRestore();

  // A page left and opened again starts without the credentials.
  await create();
  view.unmount();
  render(<StaffPage />);
  await screen.findByRole("region", { name: "Сотрудники" });
  expect(screen.queryByText(/Qx7mK2pLw9Zt/)).toBeNull();
});

it("never writes the typed password or PIN of the staff form to sessionStorage / localStorage", async () => {
  serve(DIRECTORY);
  render(<StaffPage />);
  await screen.findByRole("region", { name: "Сотрудники" });
  openNewForm("Проверкин");
  fireEvent.change(screen.getByLabelText("Пароль"), { target: { value: "typed-secret-77" } });
  fireEvent.change(screen.getByLabelText("PIN"), { target: { value: "482913" } });
  await new Promise((resolve) => setTimeout(resolve, 50));
  const stored = JSON.stringify([Object.entries(sessionStorage), Object.entries(localStorage)]);
  expect(stored).not.toContain("typed-secret-77");
  expect(stored).not.toContain("482913");
});

it("counts the password length in code points like the server", async () => {
  serve(DIRECTORY);
  render(<StaffPage />);
  await screen.findByRole("region", { name: "Сотрудники" });
  openNewForm("Проверкин");
  const save = screen.getByRole("button", { name: "Завести сотрудника" });
  fireEvent.change(screen.getByLabelText("Пароль"), { target: { value: "😀😀😀😀" } }); // 4 code points, 8 UTF-16 units
  expect(save).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Пароль"), { target: { value: "😀😀😀😀😀😀😀😀" } });
  expect(save).toBeEnabled();
});

it("re-reads the employee before «Включить вход» and sends the fresh values, not the stale row", async () => {
  const stale = { ...DIRECTORY.users[1], active: false, job_title: "Старая должность" };
  const fresh = { ...stale, job_title: "Новая должность" };
  const updates: Array<Record<string, unknown>> = [];
  let reads = 0;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(ME_ADMIN);
    if (path === "/api/auth/staff/u2" && init?.method === "PUT") { updates.push(JSON.parse(String(init.body))); return json({ user: { ...fresh, active: true } }); }
    if (path === "/api/auth/staff") { reads += 1; return json({ ...DIRECTORY, users: [DIRECTORY.users[0], reads === 1 ? stale : fresh] }); }
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<StaffPage />);
  fireEvent.click(await screen.findByLabelText("Показать отключённых (1)"));
  fireEvent.click(await screen.findByRole("button", { name: "Действия: Закупкин" }));
  fireEvent.click(screen.getByRole("menuitem", { name: "Включить вход" }));
  expect(await screen.findByText("Вход включён: Закупкин")).toBeInTheDocument();
  expect(updates[0]).toMatchObject({ active: true, job_title: "Новая должность" });
});

it("shows the server's refusal when switching a login on is not allowed", async () => {
  const off = { ...DIRECTORY.users[1], active: false };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/auth/me") return json(ME_ADMIN);
    if (path === "/api/auth/staff/u2" && init?.method === "PUT") return json({ detail: "Уровень «Суперадминистратор» выдаёт и снимает только суперадминистратор." }, 403);
    if (path === "/api/auth/staff") return json({ ...DIRECTORY, users: [DIRECTORY.users[0], off] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<StaffPage />);
  fireEvent.click(await screen.findByLabelText("Показать отключённых (1)"));
  fireEvent.click(await screen.findByRole("button", { name: "Действия: Закупкин" }));
  fireEvent.click(screen.getByRole("menuitem", { name: "Включить вход" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("только суперадминистратор");
  expect(screen.queryByText(/Вход включён/)).toBeNull();
});
