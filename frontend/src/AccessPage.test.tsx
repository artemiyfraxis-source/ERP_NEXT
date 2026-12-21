import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { AccessPage, levelModes } from "./AccessPage";
import { hasUnsaved, useLeaveAsk } from "./EditSection";
import type { AccessOverview } from "./api";

const LEVELS = [
  { key: "superadmin", label: "Суперадминистратор", full: true },
  { key: "commercial", label: "Коммерческое руководство", full: false },
  { key: "tech_lead", label: "Технический руководитель", full: false },
  { key: "pm", label: "Менеджер по проектам", full: false },
  { key: "storekeeper", label: "Кладовщик", full: false },
  { key: "foreman", label: "Бригадир", full: false },
  { key: "operator", label: "Оператор", full: false },
];
const SECTIONS = [
  { key: "requests", label: "Заявки" }, { key: "warehouse", label: "Склад" }, { key: "myops", label: "Задания" },
  { key: "quality", label: "ОТК" }, { key: "shipping_goods", label: "Приёмка с производства — складские действия" },
];
const FULL_ROW = Object.fromEntries(SECTIONS.map((section) => [section.key, "edit" as const]));

// superadmin is always full (`full` in the answer, nothing stored for it); the other six levels are driven by
// the stored matrix, an empty cell is closed. Бригадир holds a stored «закрыт» on the warehouse.
const OVERVIEW: AccessOverview = {
  sections: SECTIONS,
  levels: LEVELS,
  defaults: { superadmin: FULL_ROW, commercial: {}, tech_lead: {}, pm: {}, storekeeper: {}, foreman: {}, operator: {} },
  seed: { foreman: { myops: "edit" } },
  matrix: {
    commercial: { requests: "edit" },
    foreman: { warehouse: "none", myops: "edit", shipping_goods: "edit" },
  },
  users: [
    { id: "u1", login: "boss", name: "Директоров", access_level: "superadmin", active: true, access: {} },
    { id: "u2", login: "brig", name: "Бригадиров", access_level: "foreman", active: true, access: { quality: "view" } },
    { id: "u3", login: "oper", name: "Операторов", access_level: "operator", active: false, access: {} },
  ],
};

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function serve(overview: AccessOverview = OVERVIEW) {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    if (String(input) === "/api/auth/access") return json(overview);
    throw new Error(`Unexpected request: ${String(input)}`);
  });
}

afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); });

it("persists collapsed matrix groups for the viewer and keeps unsaved cells visible in their header", async () => {
  serve();
  const first = render(<AccessPage viewerId="viewer-a" />);
  await screen.findByLabelText("Склад · Бригадир");
  fireEvent.change(screen.getByLabelText("Склад · Бригадир"), { target: { value: "view" } });
  fireEvent.change(screen.getByLabelText("Склад · Оператор"), { target: { value: "edit" } });
  const group = screen.getByRole("button", { name: /^Склад ·/ });
  expect(group).toHaveAttribute("aria-expanded", "true");
  expect(group).toHaveTextContent("2 не сохранено");
  fireEvent.click(group);
  expect(group).toHaveAttribute("aria-expanded", "false");
  expect(group).toHaveTextContent("2 не сохранено");
  expect(screen.queryByLabelText("Склад · Бригадир")).toBeNull();
  expect(screen.getByRole("button", { name: "Сохранить доступы уровней" })).toBeEnabled();
  fireEvent.click(group);
  expect(screen.getByLabelText("Склад · Бригадир")).toHaveValue("view");
  fireEvent.click(group);
  fireEvent.click(screen.getByRole("button", { name: "Отменить правки" }));
  expect(group).not.toHaveTextContent("не сохранено");
  first.unmount();
  const second = render(<AccessPage viewerId="viewer-a" />);
  expect(await screen.findByRole("button", { name: /^Склад ·/ })).toHaveAttribute("aria-expanded", "false");
  expect(screen.queryByLabelText("Склад · Бригадир")).toBeNull();
  second.unmount();
  render(<AccessPage viewerId="viewer-b" />);
  expect(await screen.findByRole("button", { name: /^Склад ·/ })).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByLabelText("Склад · Бригадир")).toBeVisible();
});

it("saves changed permissions in collapsed groups with complete untouched rows", async () => {
  let saved: unknown;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    if (init?.method === "PUT") { saved = JSON.parse(String(init.body)); return json({}); }
    return json(OVERVIEW);
  });
  render(<AccessPage viewerId="viewer-a" />);
  fireEvent.change(await screen.findByLabelText("Склад · Бригадир"), { target: { value: "view" } });
  fireEvent.click(screen.getByRole("button", { name: /^Склад ·/ }));
  fireEvent.click(screen.getByRole("button", { name: "Сохранить доступы уровней" }));
  await waitFor(() => expect(saved).toEqual({ matrix: {
    ...OVERVIEW.matrix, foreman: { ...OVERVIEW.matrix.foreman, warehouse: "view" },
  } }));
});

it.each(["levels", "people"])("keeps print/scan out of the matrix rows and preserves their complete %s save payload", async (tab) => {
  const saved: unknown[] = [];
  const overview: AccessOverview = {
    ...OVERVIEW,
    sections: [...SECTIONS, { key: "print", label: "Печать документов" }, { key: "scan", label: "Сканирование документов" },
      { key: "future_section", label: "Новый раздел сервера" }],
    defaults: { ...OVERVIEW.defaults, foreman: { print: "edit", scan: "view" } },
    matrix: { ...OVERVIEW.matrix, foreman: { ...OVERVIEW.matrix.foreman, print: "none", scan: "edit", future_section: "view" } },
    users: OVERVIEW.users.map((user) => user.id === "u2"
      ? { ...user, access: { ...user.access, print: "edit", scan: "none", future_section: "view" } } : user),
  };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    if (init?.method === "PUT") { saved.push(JSON.parse(String(init.body))); return json({ access: {} }); }
    if (String(input) === "/api/auth/access") return json(overview);
    throw new Error(`Unexpected request: ${String(input)}`);
  });
  render(<AccessPage viewerId="viewer-a" />);
  await screen.findByLabelText("Склад · Бригадир");
  if (tab === "people") {
    fireEvent.click(screen.getByRole("button", { name: "Исключения по сотрудникам" }));
    fireEvent.change(screen.getByLabelText("Сотрудник"), { target: { value: "u2" } });
  }
  const main = screen.getByRole("region", { name: tab === "people" ? "Исключения: Бригадиров" : "Матрица доступов" });
  expect(within(main).queryByText("Печать документов и маркировки")).toBeNull();
  expect(within(main).queryByText("Сканирование документов")).toBeNull();
  expect(screen.getAllByText("Печать документов и маркировки")).toHaveLength(1); // only in the block of their own
  expect(screen.getByText("Новый раздел сервера")).toBeInTheDocument();
  expect(levelModes(overview, "foreman")).toMatchObject({ scan: "edit", future_section: "view" });
  expect(levelModes(overview, "foreman")).not.toHaveProperty("print");
  fireEvent.change(screen.getByLabelText(tab === "people" ? "Исключение: Склад" : "Склад · Бригадир"), { target: { value: "view" } });
  fireEvent.click(screen.getByRole("button", { name: tab === "people" ? "Сохранить исключения" : "Сохранить доступы уровней" }));
  await waitFor(() => expect(saved).toHaveLength(1));
  expect(saved[0]).toEqual(tab === "people"
    ? { access: { ...overview.users[1].access, warehouse: "view" } }
    : { matrix: { ...overview.matrix, foreman: { ...overview.matrix.foreman, warehouse: "view" } } });
});

it("groups existing permission keys by navigation and lists their shared screens once", async () => {
  serve({ ...OVERVIEW, sections: [
    { key: "production", label: "Планирование и производственный план" },
    { key: "procurement", label: "Снабжение" },
    { key: "operations", label: "Системный журнал" },
  ] });
  render(<AccessPage viewerId="viewer-a" />);
  expect(await screen.findByText("Планирование и производственный план")).toBeInTheDocument();
  expect(screen.getByText("Снабжение · Первичная документация · Закупка")).toBeInTheDocument();
  const table = screen.getByRole("table");
  for (const group of ["Производство", "Снабжение", "Администрирование"]) {
    expect(within(table).getByText(group, { selector: "strong" })).toBeInTheDocument();
  }
  expect(within(table).getAllByRole("combobox")).toHaveLength(3 * (LEVELS.length - 1));
});

it("shows the setter's rights under their own names right after the section they narrow", async () => {
  // The server lists them next to their sections (identity/domain.py LEVEL_SECTION_LABELS, owner 20.11.2026).
  serve({ ...OVERVIEW, sections: [
    { key: "projects", label: "Проекты" }, { key: "techcards", label: "Техкарты проектов" },
    { key: "etksizes", label: "ЭТК: правка размеров" }, { key: "erpref", label: "Справочник" },
    { key: "erprefadd", label: "Справочник: добавление (без переименования и удаления)" },
    { key: "production", label: "Планирование и производственный план" }, { key: "eqsetup", label: "Наладка оборудования" },
  ] });
  render(<AccessPage viewerId="viewer-a" />);
  await screen.findByText("ЭТК: правка размеров");
  const rows = screen.getAllByRole("row").map((row) => row.textContent ?? "");
  const at = (text: string) => rows.findIndex((row) => row.startsWith(text));
  expect(at("ЭТК: правка размеров")).toBe(at("Техкарты проектов") + 1);
  expect(at("Справочник: добавление (без переименования и удаления)")).toBe(at("База данных — справочники") + 1);
  expect(at("Наладка оборудования")).toBeGreaterThan(at("Ресурсное планирование"));
  expect(at("Наладка оборудования")).toBeGreaterThan(-1);
});

it("computes a level's sections as what it has with nothing stored plus the stored row", () => {
  expect(levelModes(OVERVIEW, "foreman")).toEqual({ myops: "edit", shipping_goods: "edit" });
  expect(levelModes({ ...OVERVIEW, matrix: { foreman: { requests: "view", myops: "none" } } }, "foreman"))
    .toEqual({ requests: "view" });
  expect(levelModes(OVERVIEW, "superadmin")).toEqual(FULL_ROW);
  expect(levelModes(OVERVIEW, "operator")).toEqual({});
});

it("«Уровни × разделы»: one column per level with the owner's names, in the owner's order, no «Администратор»", async () => {
  serve();
  render(<AccessPage viewerId="viewer-a" />);
  await screen.findByLabelText("Склад · Бригадир");
  expect(screen.getByRole("button", { name: "Уровни × разделы" })).toHaveClass("active");
  expect(screen.queryByText("Роли × разделы")).toBeNull();
  const table = screen.getByRole("table");
  expect(within(table).getAllByRole("columnheader").map((header) => header.textContent)).toEqual([
    "Раздел", "Суперадминистратор", "Коммерческое руководство", "Технический руководитель", "Менеджер по проектам",
    "Кладовщик", "Бригадир", "Оператор",
  ]);
  expect(within(table).queryByRole("columnheader", { name: "Администратор" })).toBeNull();
});

it("the existing sections have one editable row for the six matrix levels", async () => {
  serve();
  render(<AccessPage viewerId="viewer-a" />);
  await screen.findByLabelText("Склад · Бригадир");
  const table = screen.getByRole("table");
  for (const name of ["Задания (мои операции)", "ОТК · Реестр изделий", "Отгрузка — складские действия"]) {
    const row = within(table).getByText(name).closest("tr") as HTMLElement;
    expect(within(row).getAllByRole("combobox")).toHaveLength(6);
    for (const level of ["Коммерческое руководство", "Технический руководитель", "Менеджер по проектам", "Кладовщик", "Бригадир", "Оператор"]) {
      expect(screen.getByLabelText(`${name} · ${level}`)).toBeInTheDocument();
    }
  }
  expect((screen.getByLabelText("Задания (мои операции) · Бригадир") as HTMLSelectElement).value).toBe("edit");
  expect((screen.getByLabelText("Отгрузка — складские действия · Оператор") as HTMLSelectElement).value).toBe("");
});

it("superadmin is fixed «полный» with a drawn padlock and a tooltip, never an editable cell", async () => {
  serve();
  render(<AccessPage viewerId="viewer-a" />);
  expect(await screen.findByText("всегда полный доступ")).toBeInTheDocument();
  for (const level of ["Суперадминистратор"]) {
    for (const section of SECTIONS) expect(screen.queryByLabelText(`${section.label} · ${level}`)).toBeNull();
    expect(screen.getByRole("columnheader", { name: level })).toHaveAttribute("title", `${level} — всегда полный доступ`);
  }
  const locked = screen.getAllByTitle("Всегда полный доступ");
  expect(locked).toHaveLength(SECTIONS.length);
  for (const cell of locked) {
    expect(cell).toHaveTextContent(/^полный$/);
    expect(cell.querySelector("svg.access-lock")).not.toBeNull();
    expect(cell).toHaveClass("tone-ok");
  }
  expect(document.body.textContent).not.toContain("🔒");
  expect(screen.getByRole("columnheader", { name: "Бригадир" })).toHaveAttribute("title", "Бригадир");
});

it("keeps the screen short: no explanation paragraph, a one-line legend with a «?» tooltip, plain section names", async () => {
  serve();
  const { container } = render(<AccessPage viewerId="viewer-a" />);
  await screen.findByLabelText("Склад · Бригадир");
  expect(container.querySelector("p.page-sub")).toBeNull();
  const legend = screen.getByRole("group", { name: "Обозначения" });
  expect(within(legend).getByText("не сохранено")).toBeInTheDocument();
  expect(within(legend).getByRole("note", { name: "Подсказка" }))
    .toHaveAttribute("title", expect.stringContaining("Исключение по сотруднику сильнее уровня"));
  expect(container.querySelector(".access-matrix .cell-wrap strong")).toBeNull(); // section names are regular weight
});

it("shows each cell as a chip in the tone of its mode; an empty or stored «закрыт» cell is the same pale «закрыт»", async () => {
  serve();
  render(<AccessPage viewerId="viewer-a" />);
  await screen.findByLabelText("Склад · Бригадир");
  const chip = (label: string) => screen.getByLabelText(label).parentElement as HTMLElement;
  expect(chip("Задания (мои операции) · Бригадир")).toHaveTextContent(/^полный/);
  expect(chip("Задания (мои операции) · Бригадир")).toHaveClass("tone-ok", "access-set");
  // Склад: a stored «none» and Заявки: nothing stored both read as a closed section, and neither is a change.
  for (const label of ["Склад · Бригадир", "Заявки · Бригадир"]) {
    expect(chip(label)).toHaveTextContent(/^закрыт/);
    expect(chip(label)).toHaveClass("access-default", "access-none");
    expect(chip(label)).not.toHaveClass("access-changed");
    expect((screen.getByLabelText(label) as HTMLSelectElement).value).toBe("");
  }
  const options = within(screen.getByLabelText("Склад · Бригадир")).getAllByRole("option").map((option) => option.textContent);
  expect(options).toEqual(["закрыт", "просмотр", "полный"]);
  fireEvent.change(screen.getByLabelText("Склад · Бригадир"), { target: { value: "view" } });
  expect(chip("Склад · Бригадир")).toHaveTextContent(/^просмотр/);
  expect(chip("Склад · Бригадир")).toHaveClass("tone-info", "access-set", "access-changed");
});

it("saves the whole level matrix to /access/levels, without the rows that open nothing", async () => {
  const saved: unknown[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/auth/access/levels" && init?.method === "PUT") {
      saved.push(JSON.parse(String(init.body)));
      return json({ matrix: {} });
    }
    if (path === "/api/auth/access") return json(OVERVIEW);
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<AccessPage viewerId="viewer-a" />);
  await screen.findByLabelText("Склад · Бригадир");
  const save = screen.getByRole("button", { name: "Сохранить доступы уровней" });
  expect(save).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Заявки · Коммерческое руководство"), { target: { value: "" } }); // the only cell of the row
  fireEvent.change(screen.getByLabelText("ОТК · Реестр изделий · Технический руководитель"), { target: { value: "view" } });
  fireEvent.change(screen.getByLabelText("Склад · Бригадир"), { target: { value: "edit" } });
  fireEvent.change(screen.getByLabelText("Задания (мои операции) · Оператор"), { target: { value: "edit" } });
  expect(save).toBeEnabled();
  fireEvent.click(save);

  await waitFor(() => expect(saved).toEqual([{
    matrix: {
      tech_lead: { quality: "view" },
      foreman: { warehouse: "edit", myops: "edit", shipping_goods: "edit" },
      operator: { myops: "edit" },
    },
  }]));
  expect(await screen.findByText(/Доступы уровней сохранены/)).toBeInTheDocument();
});

it("shows the server's refusal of a save in the error banner", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/auth/access/levels" && init?.method === "PUT") {
      return json({ detail: "Неизвестный раздел «чужой»." }, 422);
    }
    if (path === "/api/auth/access") return json(OVERVIEW);
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<AccessPage viewerId="viewer-a" />);
  fireEvent.change(await screen.findByLabelText("Склад · Оператор"), { target: { value: "view" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить доступы уровней" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Неизвестный раздел «чужой».");
  expect(screen.getByRole("button", { name: "Сохранить доступы уровней" })).toBeEnabled(); // the edits are still there
});

it("highlights unsaved cells, shows the note and takes the changes back", async () => {
  serve();
  render(<AccessPage viewerId="viewer-a" />);
  const warehouse = await screen.findByLabelText("Склад · Бригадир");
  const save = screen.getByRole("button", { name: "Сохранить доступы уровней" });
  const cancel = screen.getByRole("button", { name: "Отменить правки" });
  expect(screen.queryByText("Есть несохранённые правки")).toBeNull();
  expect(warehouse.parentElement).not.toHaveClass("access-changed");
  expect(save).toBeDisabled();
  expect(cancel).toBeDisabled();

  fireEvent.change(warehouse, { target: { value: "edit" } });
  expect(warehouse.parentElement).toHaveClass("access-changed", "tone-ok");
  expect(screen.getByLabelText("Заявки · Бригадир").parentElement).not.toHaveClass("access-changed");
  expect(screen.getByText("Есть несохранённые правки")).toBeInTheDocument();
  expect(save).toBeEnabled();

  fireEvent.click(cancel);
  expect(warehouse.parentElement).not.toHaveClass("access-changed");
  expect(warehouse.parentElement).toHaveTextContent(/^закрыт/);
  expect(screen.queryByText("Есть несохранённые правки")).toBeNull();
  expect(save).toBeDisabled();
});

it("a cell set and set back is no change (the row left empty equals the row never stored)", async () => {
  serve();
  render(<AccessPage viewerId="viewer-a" />);
  const requests = await screen.findByLabelText("Заявки · Оператор");
  fireEvent.change(requests, { target: { value: "view" } });
  expect(screen.getByText("Есть несохранённые правки")).toBeInTheDocument();
  fireEvent.change(requests, { target: { value: "" } });
  expect(screen.queryByText("Есть несохранённые правки")).toBeNull();
  expect(screen.getByRole("button", { name: "Сохранить доступы уровней" })).toBeDisabled();
});

it("edits one person's exceptions against what the level gives", async () => {
  const saved: unknown[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/auth/access/users/u2" && init?.method === "PUT") {
      saved.push(JSON.parse(String(init.body)));
      return json({ user_id: "u2", access: { warehouse: "view" } });
    }
    if (path === "/api/auth/access") return json(OVERVIEW);
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<AccessPage viewerId="viewer-a" />);
  fireEvent.click(await screen.findByRole("button", { name: "Исключения по сотрудникам" }));
  const person = screen.getByLabelText("Сотрудник");
  expect(within(person).getByRole("option", { name: "Бригадиров · Бригадир · исключений: 1" })).toBeInTheDocument();
  expect(within(person).getByRole("option", { name: "Операторов · Оператор · отключён" })).toBeInTheDocument();
  fireEvent.change(person, { target: { value: "u2" } });

  const table = within(screen.getByRole("region", { name: "Исключения: Бригадиров" })).getByRole("table");
  expect(within(table).getAllByRole("columnheader").map((header) => header.textContent)).toEqual([
    "Раздел", "У уровня «Бригадир»", "Исключение",
  ]);
  const warehouseRow = within(table).getByText("Склад", { selector: ".cell-wrap" }).closest("tr")!;
  expect(within(warehouseRow).getByText("закрыт", { selector: "span" })).toBeInTheDocument(); // the level's row has it closed
  expect((screen.getByLabelText("Исключение: ОТК · Реестр изделий") as HTMLSelectElement).value).toBe("view");
  expect((screen.getByLabelText("Исключение: Склад") as HTMLSelectElement).value).toBe("");
  expect(within(screen.getByLabelText("Исключение: Склад")).getAllByRole("option").map((option) => option.textContent))
    .toEqual(["как у уровня", "закрыт", "просмотр", "полный"]);

  fireEvent.change(screen.getByLabelText("Исключение: Склад"), { target: { value: "view" } });
  fireEvent.change(screen.getByLabelText("Исключение: ОТК · Реестр изделий"), { target: { value: "" } });
  fireEvent.change(screen.getByLabelText("Исключение: Задания (мои операции)"), { target: { value: "none" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить исключения" }));

  await waitFor(() => expect(saved).toEqual([{ access: { warehouse: "view", myops: "none" } }]));
  expect(await screen.findByText("Исключения сохранены: Бригадиров")).toBeInTheDocument();
});

it("a person of a full level has only the padlock: nothing to edit, nothing to save", async () => {
  serve();
  const { container } = render(<AccessPage viewerId="viewer-a" />);
  fireEvent.click(await screen.findByRole("button", { name: "Исключения по сотрудникам" }));
  expect(container.querySelector("p.page-sub")).not.toBeNull(); // the empty state says what to do next
  fireEvent.change(screen.getByLabelText("Сотрудник"), { target: { value: "u1" } });
  expect(screen.queryByLabelText("Исключение: Склад")).toBeNull();
  expect(screen.getAllByTitle("Всегда полный доступ")).toHaveLength(SECTIONS.length);
  expect(screen.queryByRole("button", { name: "Сохранить исключения" })).toBeNull();
});

it("names the two kitting rights and the shared-screen rights by what they allow, never by a repeated screen name", async () => {
  const sections = [
    { key: "fulfillment", label: "Запросы на комплектацию (набор)" }, { key: "handout", label: "Выдача со списанием" },
    { key: "myops", label: "Задания" }, { key: "production", label: "Планирование и производственный план" },
    { key: "shipping", label: "Отгрузка" },
  ];
  serve({ ...OVERVIEW, sections, matrix: {}, defaults: { ...OVERVIEW.defaults, superadmin: {} } });
  render(<AccessPage viewerId="viewer-names" />);
  await screen.findByLabelText("Комплектация — набор (резерв) · Бригадир");
  for (const name of ["Выдача и возвраты со списанием", "Задания (мои операции)", "Планирование и производственный план"]) {
    expect(screen.getByLabelText(`${name} · Бригадир`)).toBeInTheDocument();
  }
  const labels = screen.getAllByLabelText(/ · Бригадир$/).map((element) => element.getAttribute("aria-label"));
  expect(new Set(labels).size).toBe(labels.length);
});

it("asks in an ERP window before leaving an access matrix with unsaved cells, not after cancelling", async () => {
  serve();
  function Shell() {
    const [leave, leaveWindow] = useLeaveAsk();
    const [left, setLeft] = useState(false);
    return <><button onClick={() => leave(() => setLeft(true))}>Меню</button>{left && <p>ушли</p>}{leaveWindow}<AccessPage viewerId="viewer-guard" /></>;
  }
  render(<Shell />);
  await screen.findByLabelText("Склад · Бригадир");
  const confirm = vi.spyOn(window, "confirm");
  fireEvent.click(screen.getByRole("button", { name: "Меню" }));
  expect(screen.getByText("ушли")).toBeInTheDocument(); // nothing unsaved: no question
  cleanup();
  render(<Shell />);
  await screen.findByLabelText("Склад · Бригадир");
  fireEvent.change(screen.getByLabelText("Склад · Оператор"), { target: { value: "edit" } });
  fireEvent.click(screen.getByRole("button", { name: "Меню" }));
  expect(screen.queryByText("ушли")).toBeNull();
  fireEvent.click(await screen.findByRole("button", { name: "Вернуться к правкам" }));
  expect(screen.queryByText("ушли")).toBeNull();
  expect(screen.queryByRole("button", { name: "Уйти без сохранения" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Меню" }));
  fireEvent.click(await screen.findByRole("button", { name: "Уйти без сохранения" }));
  expect(screen.getByText("ушли")).toBeInTheDocument();
  expect(confirm).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Отменить правки" }));
  expect(hasUnsaved()).toBe(false);
});

it("asks in a window when another employee is chosen over changed exceptions", async () => {
  serve();
  render(<AccessPage viewerId="viewer-person" />);
  fireEvent.click(await screen.findByRole("button", { name: "Исключения по сотрудникам" }));
  const select = screen.getByLabelText("Сотрудник");
  fireEvent.change(select, { target: { value: "u2" } });
  fireEvent.change(await screen.findByLabelText("Исключение: Склад"), { target: { value: "edit" } });
  fireEvent.change(select, { target: { value: "u3" } });
  fireEvent.click(await screen.findByRole("button", { name: "Вернуться к правкам" }));
  expect((select as HTMLSelectElement).value).toBe("u2");
  fireEvent.change(select, { target: { value: "u3" } });
  fireEvent.click(await screen.findByRole("button", { name: "Уйти без сохранения" }));
  expect((select as HTMLSelectElement).value).toBe("u3");
});

// ── ADM-03 / ADM-10 / ADM-13 (проход 21.12): блок «Документы: печать и сканирование», имена прав отгрузки ──

const WITH_DOCS: AccessOverview = {
  ...OVERVIEW,
  sections: [
    ...SECTIONS,
    { key: "shipping", label: "Приёмка с производства" },
    { key: "print", label: "Печать документов" }, { key: "scan", label: "Сканирование документов" },
  ],
  matrix: { ...OVERVIEW.matrix, pm: { print: "edit", scan: "edit" }, operator: { print: "edit" } },
};

it("shows print and scan as a block of their own under the matrix, not among its rows", async () => {
  serve(WITH_DOCS);
  render(<AccessPage viewerId="viewer-a" />);
  await screen.findByLabelText("Печать документов и маркировки · Оператор");
  expect(screen.getByRole("heading", { name: "Документы: печать и сканирование" })).toBeInTheDocument();
  const matrix = screen.getByRole("region", { name: "Матрица доступов" });
  expect(within(matrix).queryByText("Печать документов и маркировки")).toBeNull();
  expect(within(matrix).queryByText("Сканирование документов")).toBeNull();
  const block = screen.getByRole("region", { name: "Печать и сканирование документов" });
  expect(within(block).getAllByRole("row")).toHaveLength(3); // header + print + scan
  expect((screen.getByLabelText("Печать документов и маркировки · Оператор") as HTMLSelectElement).value).toBe("edit");
  expect((screen.getByLabelText("Сканирование документов · Оператор") as HTMLSelectElement).value).toBe("");
  expect((screen.getByLabelText("Сканирование документов · Менеджер по проектам") as HTMLSelectElement).value).toBe("edit");
  expect(screen.queryByLabelText("Печать документов и маркировки · Суперадминистратор")).toBeNull();
});

it("saves print and scan in the same level matrix and counts them as unsaved changes", async () => {
  const saved: unknown[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/auth/access/levels" && init?.method === "PUT") { saved.push(JSON.parse(String(init.body))); return json({ matrix: {} }); }
    if (path === "/api/auth/access") return json(WITH_DOCS);
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<AccessPage viewerId="viewer-a" />);
  await screen.findByLabelText("Печать документов и маркировки · Оператор");
  const save = screen.getByRole("button", { name: "Сохранить доступы уровней" });
  expect(save).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Печать документов и маркировки · Оператор"), { target: { value: "" } });
  fireEvent.change(screen.getByLabelText("Сканирование документов · Оператор"), { target: { value: "view" } });
  expect(save).toBeEnabled();
  fireEvent.click(save);
  await waitFor(() => expect(saved).toEqual([{ matrix: {
    commercial: { requests: "edit" },
    foreman: { warehouse: "none", myops: "edit", shipping_goods: "edit" },
    pm: { print: "edit", scan: "edit" },
    operator: { scan: "view" },
  } }]));
});

it("lists print and scan in the exceptions of a person as a block of their own", async () => {
  const saved: unknown[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/auth/access/users/u2" && init?.method === "PUT") { saved.push(JSON.parse(String(init.body))); return json({ user_id: "u2", access: { print: "none" } }); }
    if (path === "/api/auth/access") return json(WITH_DOCS);
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<AccessPage viewerId="viewer-a" />);
  fireEvent.click(await screen.findByRole("button", { name: "Исключения по сотрудникам" }));
  fireEvent.change(screen.getByLabelText("Сотрудник"), { target: { value: "u2" } });
  expect(screen.getByRole("heading", { name: "Документы: печать и сканирование" })).toBeInTheDocument();
  const block = screen.getByRole("region", { name: "Исключения, документы: Бригадиров" });
  expect(within(block).getByText("Печать документов и маркировки")).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Исключение: Печать документов и маркировки"), { target: { value: "none" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить исключения" }));
  await waitFor(() => expect(saved).toEqual([{ access: { quality: "view", print: "none" } }]));
});

it("names the two shipping rights apart and gives the cells a touch size class", async () => {
  serve(WITH_DOCS);
  render(<AccessPage viewerId="viewer-a" />);
  const manager = await screen.findByLabelText("Отгрузка — данные отправок (менеджер) · Бригадир");
  expect(screen.getByLabelText("Отгрузка — складские действия · Бригадир")).toBeInTheDocument();
  expect(screen.queryByText("Приёмка с производства")).toBeNull();
  expect(manager.closest(".access-cell")).not.toBeNull();
  expect(manager.closest(".access-page")).not.toBeNull();
});

it("shows no print/scan block when the server lists none of them", async () => {
  serve();
  render(<AccessPage viewerId="viewer-a" />);
  await screen.findByLabelText("Склад · Бригадир");
  expect(screen.queryByRole("heading", { name: "Документы: печать и сканирование" })).toBeNull();
});
