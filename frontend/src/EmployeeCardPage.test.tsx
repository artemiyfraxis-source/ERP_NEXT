import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { EmployeeCardPage } from "./EmployeeCardPage";
import type { EmployeeCard, Principal } from "./api";

const ME = "10000000-0000-0000-0000-000000000001";
const OTHER = "20000000-0000-0000-0000-000000000002";

// Access levels: the level key travels in `roles` and `access_level`; «Сотрудники» belongs to superadmin / admin alone.
function principal(permissions: Principal["permissions"] = {}, level = "operator"): Principal {
  return { user: { id: ME, email: "me@example.test", name: "Иванов Пётр", department: "Монтаж" }, roles: [level], access_level: level, permissions };
}

const FULL: EmployeeCard = {
  as_of: "2026-10-04",
  header: {
    id: ME, name: "Иванов Пётр Сергеевич", department: "Монтаж",
    roles: [{ key: "master", label: "Мастер" }], site: "ЦАР", site_label: "Москва", active: true,
  },
  subordinates: [{ id: OTHER, name: "Сидоров Олег", site: "ЦАР", department: "Монтаж" }],
  projects: [
    { project: "708К.4", roles: ["Исполнитель", "Инициатор заявок"], deadline: "2026-10-20" },
    { project: "512А.1", roles: ["Инициатор заявок"], deadline: null },
  ],
  skills: [
    { operation: "CUT_WIRE", name: "Резка провода", allowed: true, stars: 3, coefficient: "1.25" },
    { operation: "PRS_TERM", allowed: false, stars: 0, coefficient: "1" },
  ],
  absences: {
    upcoming: [
      { kind: "отпуск", from_date: "2026-10-12", to_date: "2026-10-25" },
      { kind: "больничный", from_date: "2026-11-02", to_date: "2026-11-03" },
    ],
    next_vacation: { kind: "отпуск", from_date: "2026-10-12", to_date: "2026-10-25" },
  },
  hours_this_month: { month: "2026-10", label: "октябрь 2026", hours: 126.5, sessions: 14 },
  requests: { count: 12, items: [{ id: "r1", number: "ЗК-101", name: "Провод МГТФ 0,35", status: "В работе" }] },
  tasks: {
    count: 1,
    items: [{
      id: "t1", project: "708К.4", item_index: null, module: "procurement", module_label: "Закупка", kind: "x",
      title: "Согласовать замену терминала", created_at: "2026-10-01T09:00:00+02:00",
    }],
  },
};

const EMPTY: EmployeeCard = {
  as_of: "2026-10-04",
  header: { id: ME, name: "Петров Иван", department: null, roles: [{ key: "staff", label: "Сотрудник" }], site: null, site_label: null, active: true },
  subordinates: [], projects: [], skills: [],
  absences: { upcoming: [], next_vacation: null },
  hours_this_month: { month: "2026-10", label: "октябрь 2026", hours: null, sessions: null },
  requests: { count: null, items: [] },
  tasks: { count: null, items: [] },
};

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function serve(card: EmployeeCard, seen: string[] = []) {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    seen.push(path);
    if (path.startsWith("/api/employee-card/")) return json(card);
    throw new Error(`Unexpected request: ${path}`);
  });
  return seen;
}

afterEach(() => vi.restoreAllMocks());

it("shows the own card: facts in the header, data blocks, the tasks table and the account blocks aside", async () => {
  const seen = serve(FULL);
  render(<EmployeeCardPage principal={principal()} />);

  expect(await screen.findByRole("heading", { level: 1, name: "Иванов Пётр Сергеевич" })).toBeInTheDocument();
  expect(seen[0]).toBe("/api/employee-card/me");
  expect(screen.getByText("ИП")).toBeInTheDocument();
  // Нет должности — серая подсказка, а не роль доступа вместо неё; доступ — фактом в полосе шапки.
  expect(screen.getByText("должность не указана").closest("p")).toHaveTextContent("должность не указана · Монтаж");
  const strip = screen.getByLabelText("Кадровые данные");
  expect(Array.from(strip.querySelectorAll("div")).map((fact) => fact.textContent)).toEqual(["ПлощадкаЦАР · Москва", "ДоступМастер"]);
  expect(screen.getByText("Карточка активна")).toBeInTheDocument();
  expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual(["Обзор", "Отпуска и заявления", "Документы", "Компетенции", "Рабочее время"]);
  expect(screen.getByText("Сведения на 04.10.2026")).toBeInTheDocument();

  // SH-18: «Основных данных» карточкой больше нет; разделы с данными — карточками, вход и ПИН — сбоку.
  const titles = screen.getAllByRole("heading", { level: 2 }).map((heading) => heading.firstChild?.textContent?.trim());
  expect(titles).toEqual([
    "Задачи", "Подчинённость", "Проекты", "Отпуска", "Рабочее время", "Компетенции", "Мои заявки на покупку", "Вход и пароль",
    "Разрешительный ПИН",
  ]);
  expect(screen.queryByText(/нет данных/i)).toBeNull();

  expect(within(screen.getByRole("region", { name: "Подчинённость" })).getByText("Сидоров Олег")).toBeInTheDocument();

  const projects = screen.getByRole("region", { name: "Проекты" });
  expect(within(projects).getByText("Исполнитель, Инициатор заявок")).toBeInTheDocument();
  expect(within(projects).getByText("срок 20.10.2026")).toBeInTheDocument();
  expect(within(projects).getByText("срок не задан")).toBeInTheDocument();

  const vacations = screen.getByRole("region", { name: "Отпуска" });
  expect(within(vacations).getByText(/12\.10\.2026 – 25\.10\.2026/)).toBeInTheDocument();
  expect(within(vacations).getByText("Больничный")).toBeInTheDocument();

  const hours = screen.getByRole("region", { name: "Рабочее время" });
  expect(within(hours).getByText(/126,5/)).toBeInTheDocument();
  expect(within(hours).getByText(/за октябрь 2026/)).toBeInTheDocument();

  const requests = screen.getByRole("region", { name: "Мои заявки на покупку" });
  expect(within(requests).getByText("ЗК-101")).toBeInTheDocument();
  expect(within(requests).getByText("Показаны первые 1 из 12")).toBeInTheDocument();

  const tasks = screen.getByRole("region", { name: "Задачи" });
  const row = within(tasks).getAllByRole("row")[1];
  expect(within(row).getAllByRole("cell").map((cell) => cell.textContent)).toEqual(["01.10", "708К.4", "—", "Согласовать замену терминала", "Закупка"]);
  expect(within(tasks).getByRole("button", { name: "Все задачи (1)" })).toBeInTheDocument();

  // SH-12: подписи над полями, правило строкой под ними (не в обрезанной подсказке поля).
  const password = screen.getByRole("region", { name: "Вход и пароль" });
  for (const label of ["Текущий пароль", "Новый пароль", "Повтор нового пароля"]) {
    expect(within(password).getByLabelText(label)).not.toHaveAttribute("placeholder");
    expect(within(password).getByLabelText(label)).toHaveAttribute("maxlength", "128"); // как на сервере
  }
  expect(within(password).getByLabelText("Новый пароль")).toHaveAccessibleDescription("Не короче 8 символов.");
});

it("names the competences in Russian, the allowed ones first, the code only as a hint (SH-11)", async () => {
  const seen = serve(FULL);
  render(<EmployeeCardPage principal={principal()} />);
  const skills = await screen.findByRole("region", { name: "Компетенции" });
  expect(await within(skills).findByText("Резка провода")).toBeInTheDocument();
  expect(seen).not.toContain("/api/production/skills");
  expect(within(skills).queryByText("PRS_TERM")).toBeNull();
  expect(within(skills).queryByText("CUT_WIRE")).toBeNull();
  const rows = within(skills).getAllByRole("row");
  expect(rows.map((row) => row.getAttribute("title"))).toEqual(["CUT_WIRE", "PRS_TERM"]);
  expect(rows[0]).toHaveTextContent("Резка провода");
  expect(rows[1]).toHaveTextContent("операция без названия");
  expect(rows[1]).toHaveTextContent("нет допуска");
  expect(within(skills).getByLabelText("3 из 5")).toBeInTheDocument();
  expect(within(skills).getByText("×1,25")).toBeInTheDocument();
  // Звёзды без легенды нечитаемы (аудит М-4): одна строка говорит, что они значат.
  expect(within(skills).getByText(/уровень владения операцией, от 1 до 5/)).toBeInTheDocument();
});

it("does not print «0 ч» for a month with work sessions but no counted hours", async () => {
  serve({ ...FULL, hours_this_month: { month: "2026-10", label: "октябрь 2026", hours: 0, sessions: 2 } });
  render(<EmployeeCardPage principal={principal()} />);
  const time = await screen.findByRole("region", { name: "Рабочее время" });
  expect(time).toHaveTextContent("рабочих сессий: 2, учтённых часов нет");
  expect(within(time).queryByText(/^0\s*ч$/)).toBeNull();
});

it("folds every empty section into one «Нет данных» line instead of a card each (SH-18)", async () => {
  serve(EMPTY);
  render(<EmployeeCardPage principal={principal()} />);
  await screen.findByRole("heading", { level: 1, name: "Петров Иван" });

  for (const title of ["Подчинённость", "Проекты", "Отпуска", "Рабочее время", "Компетенции", "Мои заявки на покупку", "Задачи"]) {
    expect(screen.queryByRole("region", { name: title })).toBeNull();
  }
  expect(screen.getByText(/^Нет данных:/)).toHaveTextContent(
    "Нет данных: подчинённость, проекты, отпуска, рабочее время за октябрь 2026, компетенции, заявки на покупку, задачи.",
  );
  // Площадки нет — «все площадки» фактом в шапке.
  expect(screen.getByText("все площадки")).toBeInTheDocument();
  expect(screen.queryByText(/^0$/)).toBeNull();
  expect(screen.queryByText(/NaN|undefined|null/)).toBeNull();
});

it("tells a real empty list (zero open requests and tasks) from missing data", async () => {
  const openMyRequests = vi.fn();
  serve({ ...EMPTY, requests: { count: 0, items: [] }, tasks: { count: 0, items: [] } });
  render(<EmployeeCardPage principal={principal()} openMyRequests={openMyRequests} />);
  await screen.findByRole("heading", { level: 1, name: "Петров Иван" });
  const line = screen.getByText(/^Нет данных:/);
  expect(line).not.toHaveTextContent("задачи");
  expect(line).toHaveTextContent("Открытых задач нет. Открытых заявок на покупку нет — Мои заявки");
  fireEvent.click(within(line).getByRole("button", { name: "Мои заявки" }));
  expect(openMyRequests).toHaveBeenCalled();
});

it("opens another person's card by id with the staff-directory back link and no «Мои заявки»", async () => {
  const seen = serve({ ...FULL, header: { ...FULL.header, id: OTHER, name: "Сидоров Олег" } });
  const openStaff = vi.fn();
  const openMyRequests = vi.fn();
  render(<EmployeeCardPage principal={principal({}, "admin")} userId={OTHER} openStaff={openStaff} openMyRequests={openMyRequests} />);

  expect(await screen.findByRole("heading", { level: 1, name: "Сидоров Олег" })).toBeInTheDocument();
  expect(seen[0]).toBe(`/api/employee-card/${OTHER}`);
  expect(screen.getByRole("region", { name: "Заявки на покупку" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Открыть «Мои заявки»/ })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "← Сотрудники" }));
  expect(openStaff).toHaveBeenCalled();
});

it("uses the own endpoint when the id is the signed-in person's", async () => {
  const seen = serve(FULL);
  render(<EmployeeCardPage principal={principal()} userId={ME} />);
  await screen.findByRole("heading", { level: 1, name: "Иванов Пётр Сергеевич" });
  expect(seen[0]).toBe("/api/employee-card/me");
});

it("shows «Редактировать» only to superadmin and admin, never by a grant on the staff directory", async () => {
  serve(FULL);
  for (const level of ["commercial", "tech_lead", "foreman", "operator"]) {
    const view = render(<EmployeeCardPage principal={principal({ staffdir: "edit" }, level)} openStaffEdit={vi.fn()} />);
    await screen.findByRole("heading", { level: 1, name: "Иванов Пётр Сергеевич" });
    expect(screen.queryByRole("button", { name: "Редактировать" })).toBeNull();
    view.unmount();
  }
  for (const level of ["superadmin", "admin"]) {
    const view = render(<EmployeeCardPage principal={principal({}, level)} openStaffEdit={vi.fn()} />);
    expect(await screen.findByRole("button", { name: "Редактировать" })).toBeInTheDocument();
    view.unmount();
  }
  render(<EmployeeCardPage principal={principal({}, "admin")} />);
  await screen.findByRole("heading", { level: 1, name: "Иванов Пётр Сергеевич" });
  // Без обработчика открывать нечего — кнопки нет и у администратора.
  expect(screen.queryByRole("button", { name: "Редактировать" })).toBeNull();
});

it("links a subordinate to their card only for superadmin and admin", async () => {
  serve({ ...FULL, subordinates: [{ id: OTHER, name: "Сидоров Олег", site: "ЦАР", department: "Монтаж" }] });
  const openCard = vi.fn();
  const operator = render(<EmployeeCardPage principal={principal({ staffdir: "view" })} openCard={openCard} />);
  await screen.findByText("Сидоров Олег");
  expect(screen.queryByRole("button", { name: "Сидоров Олег" })).toBeNull();
  operator.unmount();
  render(<EmployeeCardPage principal={principal({}, "superadmin")} openCard={openCard} />);
  fireEvent.click(await screen.findByRole("button", { name: "Сидоров Олег" }));
  expect(openCard).toHaveBeenCalledWith(OTHER);
});

it("opens the staff edit form on «Редактировать»", async () => {
  serve(FULL);
  const openStaffEdit = vi.fn();
  render(<EmployeeCardPage principal={principal({}, "admin")} openStaffEdit={openStaffEdit} />);
  fireEvent.click(await screen.findByRole("button", { name: "Редактировать" }));
  expect(openStaffEdit).toHaveBeenCalledWith(ME);
});

it("marks a person who no longer works", async () => {
  serve({ ...FULL, header: { ...FULL.header, active: false } });
  render(<EmployeeCardPage principal={principal()} />);
  expect(await screen.findByText("Не работает")).toBeInTheDocument();
  expect(screen.queryByText("Карточка активна")).toBeNull();
});

it("links projects, tasks and own requests to their screens", async () => {
  serve(FULL);
  const openProject = vi.fn();
  const openMyRequests = vi.fn();
  render(<EmployeeCardPage principal={principal()} openProject={openProject} openMyRequests={openMyRequests} />);
  const projects = await screen.findByRole("region", { name: "Проекты" });
  fireEvent.click(within(projects).getByRole("button", { name: "Карточка проекта 708К.4" }));
  fireEvent.click(within(screen.getByRole("region", { name: "Задачи" })).getByRole("button", { name: "Карточка проекта 708К.4" }));
  expect(openProject).toHaveBeenCalledTimes(2);
  expect(openProject).toHaveBeenCalledWith("708К.4");
  fireEvent.click(screen.getByRole("button", { name: /Открыть «Мои заявки»/ }));
  expect(openMyRequests).toHaveBeenCalled();
});

it("renders the personnel fields only when the card brings them", async () => {
  serve({
    ...FULL,
    personnel: { tab_number: "0147", position: "Мастер участка", category: "Первая", since: "2024-03-01", manager_name: "Кузнецов А. П." },
  });
  render(<EmployeeCardPage principal={principal()} />);
  expect(await screen.findByText("Мастер участка · Монтаж")).toBeInTheDocument();
  expect(screen.queryByText("должность не указана")).toBeNull();
  const strip = screen.getByLabelText("Кадровые данные");
  expect(Array.from(strip.querySelectorAll("div")).map((fact) => fact.textContent)).toEqual([
    "Таб. №0147", "ПлощадкаЦАР · Москва", "РуководительКузнецов А. П.", "ДоступМастер", "КатегорияПервая", "В должности с01.03.2024",
  ]);
});

it("never shows the access role in place of a missing position, even with a blank department", async () => {
  serve({ ...EMPTY, personnel: { tab_number: null, position: "  ", category: null, since: null, manager_name: null } });
  render(<EmployeeCardPage principal={principal()} />);
  await screen.findByRole("heading", { level: 1, name: "Петров Иван" });
  const sub = screen.getByText("должность не указана");
  expect(sub).toHaveClass("ec-nodata");
  expect(sub.closest("p")).toHaveTextContent(/^должность не указана$/);
  expect(screen.getByLabelText("Кадровые данные")).toHaveTextContent("ДоступСотрудник");
  expect(screen.getByText(/^Нет данных:/)).toHaveTextContent("Нет данных: табельный номер, руководитель, категория, в должности с, подчинённость");
});

it("shows the server's refusal instead of an empty card", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(json({ detail: "Чужая карточка открыта только с доступом к разделу «Сотрудники»." }, 403));
  render(<EmployeeCardPage principal={principal()} userId={OTHER} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Чужая карточка открыта только с доступом");
});

it("opens «Отпуска и заявления» on the own card with the count of requests waiting for a decision", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.startsWith("/api/employee-card/")) return json(FULL);
    if (path === "/api/leave-requests/waiting") return json({ count: 2 });
    if (path === "/api/leave-requests") {
      return json({ today: "2026-10-04", balance: { year: 2026, norm: 28, registered: 0, pending: 0, left: 28 }, own: [], inbox: [], journal: null, hr: false });
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<EmployeeCardPage principal={principal()} />);

  const tab = await screen.findByRole("tab", { name: /Отпуска и заявления/ });
  expect(await within(tab).findByLabelText("ждут решения: 2")).toHaveTextContent("2");
  fireEvent.click(tab);
  expect(await screen.findByText("Заявлений нет — нажмите «Новое заявление».")).toBeInTheDocument();
  expect(screen.queryByRole("region", { name: "Проекты" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("tab", { name: "Обзор" }));
  expect(screen.getByRole("region", { name: "Проекты" })).toBeInTheDocument();
});

it("offers no leave tab on someone else's card", async () => {
  serve({ ...FULL, header: { ...FULL.header, id: OTHER } });
  render(<EmployeeCardPage principal={principal({}, "admin")} userId={OTHER} />);
  await screen.findByRole("heading", { level: 1 });
  expect(screen.queryByRole("tab", { name: /Отпуска/ })).not.toBeInTheDocument();
  expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual(["Обзор", "Компетенции", "Рабочее время"]);
});

it("opens the new tabs by ?tab= and shows the unread-documents counter on «Документы»", async () => {
  window.history.pushState({}, "", "/?section=card&tab=worktime");
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/employee-card/me") return json(FULL);
    if (path === "/api/documents/pending") return json({ count: 2 });
    if (path.startsWith("/api/employee-card/me/worktime")) {
      return json({ available: false, no_data_reason: "Нет данных: нет сессий.", month: "2026-10", label: "октябрь 2026", days: [], totals: null, balance: null, source: "", note: "" });
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<EmployeeCardPage principal={principal()} />);

  expect(await screen.findByText("Нет данных: нет сессий.")).toBeInTheDocument();
  expect(screen.getByRole("tab", { name: "Рабочее время" })).toHaveAttribute("aria-selected", "true");
  expect(await screen.findByLabelText("ждут ознакомления: 2")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("tab", { name: "Компетенции" }));
  expect(screen.getByRole("region", { name: "Допуски к операциям" })).toHaveTextContent("Резка провода");
  window.history.pushState({}, "", "/");
});

const OTHER_CARD: EmployeeCard = { ...FULL, header: { ...FULL.header, id: OTHER, name: "Сидоров Олег" } };

it("admin sees the approval PIN status on another card and resets it; the card refreshes", async () => {
  const seen: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    seen.push(`${init?.method ?? "GET"} ${path}`);
    if (path.startsWith("/api/employee-card/")) return json({ ...OTHER_CARD, approval_pin_set: true, approval_pin_set_at: "2026-10-20T09:00:00+00:00" });
    if (path === `/api/auth/staff/${OTHER}/approval-pin`) return json({ reset: true, set: false, set_at: null });
    throw new Error(`Unexpected request: ${path}`);
  });
  vi.spyOn(window, "confirm").mockReturnValue(true);
  render(<EmployeeCardPage principal={principal({}, "admin")} userId={OTHER} />);

  const block = await screen.findByRole("region", { name: "Разрешительный ПИН" });
  expect(within(block).getByText("Задан")).toBeInTheDocument();
  expect(block).toHaveTextContent("с 20.10.2026");
  fireEvent.click(within(block).getByRole("button", { name: "Сбросить" }));

  expect(await within(block).findByText(/Не задан — задаёт сам сотрудник/)).toBeInTheDocument();
  expect(within(block).queryByRole("button", { name: "Сбросить" })).toBeNull();
  expect(seen).toContain(`DELETE /api/auth/staff/${OTHER}/approval-pin`);
});

it("admin sees «Не задан» without a reset button when the person has no approval PIN", async () => {
  serve({ ...OTHER_CARD, approval_pin_set: false, approval_pin_set_at: null });
  render(<EmployeeCardPage principal={principal({}, "admin")} userId={OTHER} />);

  const block = await screen.findByRole("region", { name: "Разрешительный ПИН" });
  expect(block).toHaveTextContent("Не задан — задаёт сам сотрудник в своей карточке");
  expect(within(block).queryByRole("button")).toBeNull();
});

it("a non-admin sees no approval PIN block on another card", async () => {
  serve({ ...OTHER_CARD, approval_pin_set: true, approval_pin_set_at: "2026-10-20T09:00:00+00:00" });
  render(<EmployeeCardPage principal={principal({ staffdir: "view" } as Principal["permissions"])} userId={OTHER} />);

  expect(await screen.findByRole("heading", { level: 1, name: "Сидоров Олег" })).toBeInTheDocument();
  expect(screen.queryByRole("region", { name: "Разрешительный ПИН" })).toBeNull();
});

it("keeps the open tab in the address, so F5 and Back return to it (SHELL-21)", async () => {
  window.history.replaceState({}, "", "/?section=card");
  serve(FULL);
  render(<EmployeeCardPage principal={principal()} />);
  fireEvent.click(await screen.findByRole("tab", { name: "Компетенции" }));
  expect(window.location.search).toBe("?section=card&tab=skills");
  fireEvent.click(screen.getByRole("tab", { name: "Обзор" }));
  expect(window.location.search).toBe("?section=card");
  window.history.replaceState({}, "", "/");
});

const MANY: EmployeeCard = {
  ...FULL,
  tasks: {
    count: 12,
    items: Array.from({ length: 12 }, (_, index) => ({
      id: `t${index + 1}`, project: index % 2 ? "663К.2" : "708К.4", item_index: `КБ${index + 1}`, module: "shipping",
      module_label: "Отгрузка", kind: "ship_goods", title: `Оформить отгрузку: ${index % 2 ? "663К.2" : "708К.4"} КБ${index + 1}`,
      created_at: `2026-10-${String(20 - index).padStart(2, "0")}T09:00:00+02:00`,
    })),
  },
};

it("shows the newest tasks on the overview and all of them in the «Все задачи» window (SH-10)", async () => {
  serve(MANY);
  render(<EmployeeCardPage principal={principal()} />);
  const tasks = await screen.findByRole("region", { name: "Задачи" });
  expect(within(tasks).getAllByRole("row")).toHaveLength(1 + 8);
  expect(within(tasks).getAllByRole("row")[1]).toHaveTextContent("20.10708К.4КБ1Оформить отгрузкуОтгрузка");
  expect(tasks).toHaveTextContent("ещё 4 — в окне «Все задачи» · там же «Закрыть отмеченные»");
  expect(within(tasks).queryByRole("button", { name: /^Закрыть/ })).toBeNull();

  fireEvent.click(within(tasks).getByRole("button", { name: "Все задачи (12)" }));
  const dialog = await screen.findByRole("dialog", { name: "Все задачи" });
  expect(within(dialog).getByText("КБ12")).toBeInTheDocument();
  expect(within(dialog).getByText("09.10.2026")).toBeInTheDocument();
});

function serveTasks(card: EmployeeCard, refuse: Record<string, string> = {}) {
  const calls: string[] = [];
  const closed = new Set<string>();
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    calls.push(`${init?.method ?? "GET"} ${path}`);
    const close = path.match(/^\/api\/project-tasks\/(t\d+)\/close$/);
    if (close) {
      if (refuse[close[1]]) return json({ detail: refuse[close[1]] }, 409);
      closed.add(close[1]);
      return json({ task: { id: close[1] } });
    }
    if (path === "/api/employee-card/me") {
      const items = card.tasks.items.filter((item) => !closed.has(item.id));
      return json({ ...card, tasks: { count: items.length, items } });
    }
    return json({ count: 0 });
  });
  return calls;
}

async function openAllTasks(count: number) {
  fireEvent.click(await screen.findByRole("button", { name: `Все задачи (${count})` }));
  return screen.findByRole("dialog", { name: "Все задачи" });
}

const mark = (dialog: HTMLElement, title: string) =>
  fireEvent.click(within(dialog).getByRole("checkbox", { name: `Выбрать: ${title}` }));

it("asks before closing several marked tasks, with the count per kind, and closes them (SHELL-14, SH-10)", async () => {
  const many: EmployeeCard = { ...MANY, tasks: { count: 12, items: MANY.tasks.items.map((item, index) => index === 2
    ? { ...item, kind: "launch_task", title: "Задание можно запускать: 708К.4 КБ3" } : item) } };
  const calls = serveTasks(many);
  render(<EmployeeCardPage principal={principal()} />);
  const dialog = await openAllTasks(12);

  mark(dialog, "Оформить отгрузку: 708К.4 КБ1");
  mark(dialog, "Оформить отгрузку: 663К.2 КБ2");
  mark(dialog, "Задание можно запускать: 708К.4 КБ3");
  fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть отмеченные (3)" }));

  const ask = await screen.findByRole("dialog", { name: "Закрыть задачи" });
  expect(within(ask).getByRole("heading")).toHaveTextContent("Закрыть 3 задачи? Работа по ним считается сделанной.");
  expect(within(ask).getAllByRole("listitem").map((item) => item.textContent)).toEqual(["Оформить отгрузку — 2", "Задание можно запускать — 1"]);
  expect(calls.filter((call) => call.startsWith("POST"))).toEqual([]);
  fireEvent.click(within(ask).getByRole("button", { name: "Закрыть 3 задачи" }));

  expect(await within(dialog).findByText("Закрыто задач: 3")).toBeInTheDocument();
  expect(calls).toEqual(expect.arrayContaining(["POST /api/project-tasks/t1/close", "POST /api/project-tasks/t2/close", "POST /api/project-tasks/t3/close"]));
  await waitFor(() => expect(within(dialog).queryByText("КБ1")).toBeNull());
  expect(screen.getByRole("region", { name: "Задачи" })).toHaveTextContent(/^Задачи\s*9\s*Все задачи \(9\)/);
});

it("closes nothing and keeps the marks when the question is cancelled", async () => {
  const calls = serveTasks(MANY);
  render(<EmployeeCardPage principal={principal()} />);
  const dialog = await openAllTasks(12);
  mark(dialog, "Оформить отгрузку: 708К.4 КБ1");
  mark(dialog, "Оформить отгрузку: 663К.2 КБ2");
  fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть отмеченные (2)" }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Закрыть задачи" })).getByRole("button", { name: "Отмена" }));

  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Закрыть задачи" })).toBeNull());
  expect(calls.filter((call) => call.startsWith("POST"))).toEqual([]);
  expect(within(dialog).getByRole("checkbox", { name: "Выбрать: Оформить отгрузку: 708К.4 КБ1" })).toBeChecked();
  expect(within(dialog).getByRole("button", { name: "Закрыть отмеченные (2)" })).toBeInTheDocument();
});

it("keeps the tasks that were not closed marked and says how many closed and why the rest did not", async () => {
  serveTasks(MANY, { t2: "Задача уже закрыта" });
  render(<EmployeeCardPage principal={principal()} />);
  const dialog = await openAllTasks(12);
  mark(dialog, "Оформить отгрузку: 708К.4 КБ1");
  mark(dialog, "Оформить отгрузку: 663К.2 КБ2");
  fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть отмеченные (2)" }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Закрыть задачи" })).getByRole("button", { name: "Закрыть 2 задачи" }));

  const alert = await within(dialog).findByRole("alert");
  expect(alert).toHaveTextContent("Закрыто 1, не закрыто 1");
  expect(alert).toHaveTextContent("Оформить отгрузку: 663К.2 КБ2: Задача уже закрыта");
  await waitFor(() => expect(within(dialog).queryByText("КБ1")).toBeNull());
  expect(within(dialog).getByRole("checkbox", { name: "Выбрать: Оформить отгрузку: 663К.2 КБ2" })).toBeChecked();
  expect(within(dialog).getByRole("button", { name: "Закрыть отмеченные (1)" })).toBeInTheDocument();
});

it("closes one marked task without a question; a refusal shows; nothing to close while viewing as someone", async () => {
  serveTasks(FULL, { t1: "Задача уже закрыта" });
  const view = render(<EmployeeCardPage principal={principal()} />);
  let dialog = await openAllTasks(1);
  mark(dialog, "Согласовать замену терминала");
  fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть отмеченные (1)" }));
  await waitFor(() => expect(within(dialog).getByRole("alert")).toHaveTextContent("Закрыто 0, не закрыто 1"));
  expect(within(dialog).getByRole("alert")).toHaveTextContent("Согласовать замену терминала: Задача уже закрыта");
  expect(screen.queryByRole("dialog", { name: "Закрыть задачи" })).toBeNull();
  view.unmount();

  const viewing = { ...principal({}, "admin"), viewing: { viewer: { id: OTHER, name: "Админ" } } } as unknown as Principal;
  render(<EmployeeCardPage principal={viewing} />);
  dialog = await openAllTasks(1);
  expect(within(dialog).getAllByText("Согласовать замену терминала").length).toBeGreaterThan(0);
  expect(within(dialog).queryByRole("checkbox")).toBeNull();
  expect(within(dialog).queryByRole("button", { name: /Закрыть отмеченные/ })).toBeNull();
});

it("closes the «Все задачи» window by Esc and returns the focus to its button", async () => {
  serveTasks(MANY);
  render(<EmployeeCardPage principal={principal()} />);
  const opener = await screen.findByRole("button", { name: "Все задачи (12)" });
  opener.focus();
  fireEvent.click(opener);
  await screen.findByRole("dialog", { name: "Все задачи" });
  fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Все задачи" })).toBeNull());
  expect(screen.getByRole("button", { name: "Все задачи (12)" })).toHaveFocus();
});
