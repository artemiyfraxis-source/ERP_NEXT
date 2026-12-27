import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { FulfillmentPage } from "./FulfillmentPage";
import { candidateTone, matchText } from "./FulfillmentBulkLots";
import type { FulfillmentRequest, Principal } from "./api";
import { capturePrintFrames } from "./testPrintFrames";
import { STAFF_PATH, staffResponse } from "./fulfillmentTestStaff";

/** Чип КБ по видимому тексту; имя вкладки кончается словом состояния («КБ1 ✓ — набрано»). */
const chip = (text: string) => new RegExp(`^${text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")} — `);

const principal: Principal = {
  user: {
    id: "10000000-0000-0000-0000-000000000001",
    email: "receiver@example.test",
    name: "Кладовщик",
    department: "Склад",
  },
  roles: ["foreman"],
  access_level: "foreman",
  permissions: { fulfillment: "edit", handout: "edit" },
};

const request: FulfillmentRequest = {
  id: "50000000-0000-0000-0000-000000000001",
  number: "FRX-ISS-26-0001",
  version: 3,
  created_at: "2026-09-22T10:00:00+02:00",
  requester: "Инженер",
  purpose: "FRX.001",
  deadline: "2026-10-01",
  status: "Новая",
  handout_location: null,
  return_location: null,
  fully_reserved: false,
  lines: [{
    id: "51000000-0000-0000-0000-000000000001",
    requirement_id: "52000000-0000-0000-0000-000000000001",
    article: "CON-001",
    name: "Разъём",
    unit: "шт",
    requirement: "4",
    reserved: "0",
    issued: "0",
    returned_good: "0",
    defective_returned: "0",
    defective_missing: "0",
    consumed: "0",
    lot: null,
  }],
};

const boundLine = {
  ...request.lines[0],
  reserved: "4",
  lot: { id: "40000000-0000-0000-0000-000000000001", warehouse: "ЦАР", grn: "FRX.26.0000001", package: "", storage_location: "1F4" },
};

const places = { racks: 3, shelves: 2, per_rack: { "2": 4 }, slots: "ABCDEFGHIJKLMNOPQRSTUVWXYZ" };

function json(body: unknown) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

async function expand(number: string) {
  fireEvent.click((await screen.findAllByText(number))[0]);
}

/** Пункт «⋯» строки заявки («Есть, не заведено…», «Нет на складе») — у строки одна главная кнопка, остальное там. */
async function lineMenu(name: string, line = "Разъём") {
  fireEvent.click(await screen.findByRole("button", { name: `Ещё действия: ${line}` }));
  fireEvent.click(await screen.findByRole("menuitem", { name }));
}
/** Ответ в окне вопроса ERP: `action` — кнопка действия или «Отмена». */
async function answer(title: string | RegExp, action: string) {
  const dialog = await screen.findByRole("dialog", { name: title });
  fireEvent.click(within(dialog).getByRole("button", { name: action }));
  return dialog;
}

/* The screen opens on the board; its table has «Все» and a chip per board column. */
async function showAll() {
  fireEvent.click((await screen.findAllByRole("button", { name: /^Все · / }))[0]);
}

/* The screen opens on the board; these tests keep their intent (actions, permissions, project card) on the table tab,
   the board has its own tests in FulfillmentBoard.test.tsx. */
beforeEach(() => {
  window.localStorage.setItem("erp.fulfillment.view", "table");
});

afterEach(() => {
  vi.restoreAllMocks();
  window.localStorage.removeItem("erp.fulfillment.view");
  window.history.replaceState({}, "", "/");
});

it("opens the lot search already filtered by the position name and binds the picked lot", async () => {
  let bindPayload: unknown;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [request], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [
      { id: "40000000-0000-0000-0000-000000000003", warehouse: "ЖУК", grn: "FRX.26.0000003", package: "", article: "", name: "Болт", unit: "шт", storage_location: "2A1", available: "9" },
      { id: "40000000-0000-0000-0000-000000000001", warehouse: "ЦАР", grn: "FRX.26.0000001", package: "", article: "CON-001", name: "Разъём", unit: "шт", storage_location: "1F4", available: "10" },
      { id: "40000000-0000-0000-0000-000000000002", warehouse: "ЦАР", grn: "FRX.26.0000002", package: "", article: "", name: "Разъём угловой", unit: "шт", storage_location: "", available: "3" },
    ] });
    if (path.endsWith("/bind") && init?.method === "POST") {
      bindPayload = JSON.parse(String(init.body));
      return json({ request });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<FulfillmentPage principal={principal} />);
  await expand("FRX-ISS-26-0001");
  fireEvent.click(await screen.findByRole("button", { name: "Выбрать ГРН…" }));

  expect(screen.getByLabelText("Поиск партии для Разъём")).toHaveValue("Разъём");
  const picks = screen.getAllByRole("button", { name: /^Выбрать FRX/ }).map((button) => button.getAttribute("aria-label"));
  expect(picks).toEqual(["Выбрать FRX.26.0000001", "Выбрать FRX.26.0000002"]);
  expect(screen.getByText("меньше нужного")).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Поиск партии для Разъём"), { target: { value: "" } });
  expect(screen.getAllByRole("button", { name: /^Выбрать FRX/ })).toHaveLength(3);
  fireEvent.change(screen.getByLabelText("Поиск партии для Разъём"), { target: { value: "угловой" } });
  fireEvent.click(screen.getByRole("button", { name: "Выбрать FRX.26.0000002" }));

  await waitFor(() => expect(bindPayload).toEqual({
    version: 3,
    lot_id: "40000000-0000-0000-0000-000000000002",
  }));
});

// Review of #1297: a lot in another unit is marked and cannot be chosen; a need in the wrong unit has its own way out.
it("a lot in another unit is marked «другая единица» and cannot be chosen; «Исправить единицу позиции» posts unit, quantity and reason", async () => {
  const posts: Array<{ path: string; body: unknown }> = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [request], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [
      { id: "40000000-0000-0000-0000-000000000001", warehouse: "ЦАР", grn: "FRX.26.0000001", package: "", article: "CON-001", name: "Разъём", unit: "Шт.", storage_location: "1F4", available: "10" },
      { id: "40000000-0000-0000-0000-000000000005", warehouse: "ЦАР", grn: "FRX.26.0000005", package: "", article: "CON-001", name: "Разъём", unit: "м", storage_location: "1F5", available: "40" },
    ] });
    if (init?.method === "POST") { posts.push({ path, body: JSON.parse(String(init.body)) }); return json({ request }); }
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<FulfillmentPage principal={principal} />);
  await expand("FRX-ISS-26-0001");
  fireEvent.click(await screen.findByRole("button", { name: "Выбрать ГРН…" }));
  expect(screen.getByRole("button", { name: "Выбрать FRX.26.0000001" })).toBeEnabled();  // «Шт.» is «шт»
  expect(screen.getByRole("button", { name: "Выбрать FRX.26.0000005" })).toBeDisabled();
  expect(screen.getByText("другая единица")).toBeInTheDocument();

  await lineMenu("Исправить единицу позиции…");
  const dialog = await screen.findByRole("dialog", { name: /Исправить единицу позиции/ });
  expect(within(dialog).getByText(/В спецификации проекта единица остаётся прежней \(«шт»\) — она берётся из расчёта/)).toBeInTheDocument();
  fireEvent.change(within(dialog).getByLabelText(/Новая единица/), { target: { value: "м" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Исправить единицу" }));
  expect(await within(dialog).findByText("Укажите количество в новой единице: единицу без количества не меняют")).toBeInTheDocument();
  expect(posts).toHaveLength(0);
  fireEvent.change(within(dialog).getByLabelText(/Количество в новой единице/), { target: { value: "2,5" } });
  fireEvent.change(within(dialog).getByLabelText(/Причина/), { target: { value: "в спецификации ошибка" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Исправить единицу" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0]).toMatchObject({ path: `/api/issues/${request.id}/lines/${request.lines[0].id}/unit`,
    body: { version: 3, unit: "м", quantity: "2.5", reason: "в спецификации ошибка" } });
});

it("does not load lots or show editing actions to a view-only grant", async () => {
  const paths: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    paths.push(String(input));
    return json({ requests: [request], next_cursor: null });
  });

  render(<FulfillmentPage principal={{
    ...principal,
    roles: ["foreman"],
    access_level: "foreman",
    permissions: { fulfillment: "view" },
  }} />);

  await expand("FRX-ISS-26-0001");
  expect(await screen.findByText("ждёт ГРН")).toBeInTheDocument();
  expect(paths).toEqual(["/api/issues"]);
  expect(screen.queryByRole("button", { name: "Выбрать ГРН…" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Ещё действия/ })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Отменить заявку" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "+ Заявка" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Удалить заявку" })).not.toBeInTheDocument();
});

// Owner 02.10.2026: the production director could not pick a kit for the storekeeper. Access levels (04.10.2026): the
// grant on the section decides, whoever holds it — here a technical lead with edit on picking and handout.
const director: Principal = { ...principal, roles: ["tech_lead"], access_level: "tech_lead", permissions: { fulfillment: "edit", handout: "edit" } };

it("lets a technical lead with edit on picking pick a kit for the storekeeper", async () => {
  const posts: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (init?.method === "POST") { posts.push(path); return json({ request }); }
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [{ ...request, status: "Недоукомплектован", lines: [boundLine], at_work: "2026-09-22T11:00:00" }], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<FulfillmentPage principal={director} />);
  await expand("FRX-ISS-26-0001");
  expect(await screen.findByRole("button", { name: "Снять резерв" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "+ Заявка" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Передать к выдаче" }));
  await answer(/^Передать к выдаче:/, "Передать к выдаче");
  await waitFor(() => expect(posts).toEqual([`/api/issues/${request.id}/complete`]));
  // Deleting stays the administrator's cleanup.
  expect(screen.queryByRole("button", { name: "Удалить заявку" })).not.toBeInTheDocument();
});

it("lets a technical lead with edit on handout hand a kit out", async () => {
  const posts: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (init?.method === "POST") { posts.push(path); return json({ request }); }
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [{ ...request, status: "Готов к выдаче", handout_location: "1B3", lines: [boundLine] }], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<FulfillmentPage principal={director} mode="all" />);
  await showAll();
  await expand("FRX-ISS-26-0001");
  fireEvent.click(await screen.findByRole("button", { name: "Выдать в цех…" }));
  const dialog = (await screen.findAllByRole("dialog")).at(-1)!;
  fireEvent.change(await within(dialog).findByLabelText("Получил"), { target: { value: "staff-1" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Выдать комплект" }));
  await waitFor(() => expect(posts).toEqual(["/api/issues/hand-out"]));
});

it("prints the issue sheet and, once something is issued, offers the return sheet too", async () => {
  const printedPaths: string[] = [];
  const open = vi.spyOn(window, "open");
  const printed = capturePrintFrames();
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    printedPaths.push(path);
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [request], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    if (path.endsWith("/print")) return json({ sheet: {
      title: "ЗАЯВКА НА ВЫДАЧУ FRX-ISS-26-0001", subtitle: "", columns: [], rows: [], note: "", sign: "",
    } });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<FulfillmentPage principal={principal} />);
  await expand("FRX-ISS-26-0001");
  expect(await screen.findByRole("button", { name: "Печать заявки" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Печать листа возврата" })).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "Печать заявки" }));

  await waitFor(() => expect(printedPaths).toContain(`/api/issues/${request.id}/print`));
  await waitFor(() => expect(printed.print).toHaveBeenCalled());
  expect(printed.html[0]).toContain("ЗАЯВКА НА ВЫДАЧУ FRX-ISS-26-0001");
  expect(open).not.toHaveBeenCalled();
  printed.restore();
});

it("records good return and both defect quantities for every issued line", async () => {
  let payload: unknown;
  const returnedRequest: FulfillmentRequest = {
    ...request,
    version: 7,
    status: "КБ Возвращена",
    return_location: "Стеллаж возврата",
    lines: [{
      ...request.lines[0],
      unit: "м", // полметра брака; штуки возвращают только целыми
      issued: "4",
      consumed: "4",
      lot: boundLine.lot,
    }],
  };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [returnedRequest], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    if (path.endsWith("/complete-return") && init?.method === "POST") {
      payload = JSON.parse(String(init.body));
      return json({ request: returnedRequest });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<FulfillmentPage principal={principal} />);
  await expand("FRX-ISS-26-0001");
  expect(await screen.findByRole("button", { name: "Печать листа возврата" })).toBeInTheDocument();
  fireEvent.change(await screen.findByLabelText("Годное Разъём"), { target: { value: "2" } });
  fireEvent.change(screen.getByLabelText("Брак возвращён Разъём"), { target: { value: "1" } });
  fireEvent.change(screen.getByLabelText("Брак не возвращён Разъём"), { target: { value: "0.5" } });
  fireEvent.change(screen.getByLabelText("Место возврата"), { target: { value: "2A1" } });
  fireEvent.click(screen.getByRole("button", { name: /^Провести: списать 1 поз\., вернуть 1/ }));

  await waitFor(() => expect(payload).toEqual({
    version: 7,
    lines: [{
      line_id: returnedRequest.lines[0].id,
      returned_good: "2",
      defective_returned: "1",
      defective_missing: "0.5",
      storage_location: null, // партия уже в 1F4: «Место возврата» — место комплекта, всю партию оно не двигает
    }],
  }));
});

it("creates a manual request from warehouse lots picked FIFO, as IssueForm", async () => {
  const posts: Array<{ body: unknown; key: string | null }> = [];
  const lot = (id: string, grn: string, available: string, warehouse = "ЦАР") => ({
    id, warehouse, grn, package: "", article: "", name: "Разъём", unit: "шт", storage_location: "1F4", available,
  });
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (path === "/api/issues" && init?.method === "POST") {
      posts.push({ body: JSON.parse(String(init.body)), key: new Headers(init.headers).get("Idempotency-Key") });
      return json({ request });
    }
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [
      lot("l3", "FRX.26.0000010", "5"),
      lot("l1", "OLD.25.0000500", "3"),
      lot("l2", "FRX.26.0000002", "2"),
      lot("l4", "FRX.26.0000001", "9", "ЖУК"),
    ] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click(await screen.findByRole("button", { name: "+ Заявка" }));
  fireEvent.change(screen.getByLabelText("Назначение"), { target: { value: "48К.13" } });
  fireEvent.change(screen.getByLabelText("Поиск по складу"), { target: { value: "разъ" } });
  const stock = screen.getByRole("table", { name: "Наименования на складе" });
  expect(within(stock).getAllByRole("cell").slice(0, 4).map((cell) => cell.textContent?.replace(/\s/g, " "))).toEqual(["1F4", "Разъём", "—", "10 шт"]);
  fireEvent.change(screen.getByLabelText("Сколько: Разъём"), { target: { value: "12" } });
  expect(within(stock).getByText(/на складе меньше: 2\s*шт останется недостающим/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Добавить: Разъём" }));
  expect(screen.getByText(/^Не хватает на складе: Разъём — 2\s*шт/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Оформить заявку (1 поз.)" }));
  expect(await screen.findByText("Укажите дедлайн")).toBeInTheDocument();
  expect(screen.getByLabelText("Дедлайн")).toHaveAttribute("aria-invalid", "true");
  expect(screen.getByRole("alert")).toHaveTextContent("Не сохранено: исправьте 1 поле");
  expect(posts).toHaveLength(0);

  fireEvent.change(screen.getByLabelText("Дедлайн"), { target: { value: "2099-10-05" } });
  fireEvent.click(screen.getByRole("button", { name: "Оформить заявку (1 поз.)" }));

  await waitFor(() => expect(posts).toHaveLength(1));
  // FIFO: the 2025 lot first, then 2026 by number; the ЖУК lot is another warehouse.
  expect(posts[0].body).toEqual({
    purpose: "48К.13",
    picked_by_hand: true,
    deadline: "2099-10-05",
    lines: [
      { article: "", name: "Разъём", unit: "шт", requirement: "3", lot_id: "l1" },
      { article: "", name: "Разъём", unit: "шт", requirement: "2", lot_id: "l2" },
      { article: "", name: "Разъём", unit: "шт", requirement: "5", lot_id: "l3" },
      // Чего на складе не хватило, остаётся в заявке строкой без партии — ждёт поставки.
      { article: "", name: "Разъём", unit: "шт", requirement: "2" },
    ],
    short_note: ["Разъём: не хватает 2 шт"],
  });
  expect(posts[0].key).toMatch(/[0-9a-f-]{36}/);
});

it("searches by number, purpose, requester and status and counts every stage in its chip", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [
      request,
      { ...request, id: "r2", number: "FRX-ISS-26-0002", purpose: "708К.4 · КБ1 · Жгут", requester: "Петров", status: "Недоукомплектован" },
      { ...request, id: "r3", number: "FRX-ISS-26-0003", status: "Готов к выдаче" },
    ], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<FulfillmentPage principal={principal} mode="all" />);
  expect(await screen.findByRole("button", { name: "Не начата · 1" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Набирается · 1" })).toBeInTheDocument();
  // «Готов к выдаче» is not a stage of its own: it counts in «К выдаче», no checkbox, no chip.
  expect(screen.getByRole("button", { name: "К выдаче · 1" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Готов к выдаче/ })).not.toBeInTheDocument();
  expect(screen.queryByLabelText("показать «Готов к выдаче»")).not.toBeInTheDocument();
  expect(await screen.findByText("FRX-ISS-26-0003")).toBeInTheDocument();

  fireEvent.change(screen.getByLabelText("Поиск: Комплектация и выдача"), { target: { value: "петров КБ1" } });
  // A request of a project is found inside its project tile.
  expect(screen.getByRole("button", { name: /^708К\.4/ })).toBeInTheDocument();
  expect(screen.queryByText("FRX-ISS-26-0001")).not.toBeInTheDocument();
  // issFilterRender_: the chips count what the search left.
  expect(screen.getByRole("button", { name: "Не начата · 0" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Набирается · 1" })).toBeInTheDocument();
});

function kitRequests() {
  return [
    request,
    { ...request, id: "r2", number: "FRX-ISS-26-0002", purpose: "708К.4 · КБ1 · Жгут", project: "708К.4", status: "Недоукомплектован" },
    { ...request, id: "r4", number: "FRX-ISS-26-0004", purpose: "708К.4 · КБ2 · Жгут", project: "708К.4", status: "Укомплектован" },
    { ...request, id: "r5", number: "FRX-ISS-26-0005", purpose: "", project: "", status: "Укомплектован" },
  ];
}

function mockKit() {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: kitRequests(), next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
}

it("the table chips are the board's columns: «Все» first, no stage preselected, «Новая» reads «Не начата», «Закрыто» last", async () => {
  mockKit();
  render(<FulfillmentPage principal={principal} mode="all" />);
  const group = await screen.findByRole("group", { name: "Быстрый отбор" });
  expect(within(group).getByRole("button", { name: "Все · 4" })).toHaveAttribute("aria-pressed", "true");
  expect(within(group).getAllByRole("button").map((button) => button.textContent)).toEqual(["Все · 4", "Не начата · 1", "Набирается · 1", "Ждёт поставки · 0", "К выдаче · 2", "Закрыто · 0"]);
  expect(screen.queryByText("Новая")).not.toBeInTheDocument();
  expect(screen.getAllByRole("button", { name: /^708К.4/ }).length).toBeGreaterThan(0);
  expect(screen.getByText("FRX-ISS-26-0001")).toBeInTheDocument();
  expect(screen.getByText("FRX-ISS-26-0005")).toBeInTheDocument();
  // The project card from the table shows every active КБ of the project, whatever the chip.
  fireEvent.click(screen.getAllByRole("button", { name: /^708К.4/ })[0]);
  expect(await screen.findByRole("tab", { name: /КБ1/ })).toBeInTheDocument();
  expect(screen.getByRole("tab", { name: /КБ2/ })).toBeInTheDocument();
});

it("«Все» and a column chip widen or narrow the table", async () => {
  mockKit();
  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click(await screen.findByRole("button", { name: "Все · 4" }));
  expect(screen.getByText("FRX-ISS-26-0005")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "К выдаче · 2" }));
  expect(screen.queryByText("FRX-ISS-26-0001")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Не начата · 1" }));
  expect(screen.queryByText("FRX-ISS-26-0005")).not.toBeInTheDocument();
  expect(screen.getByText("FRX-ISS-26-0001")).toBeInTheDocument();
});

it("the table shows what the board shows: «Готово» closed on issue within 30 days in «Закрыто», older ones only in the archive", async () => {
  const today = new Date().toISOString();
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [
      ...kitRequests(),
      { ...request, id: "d1", number: "FRX-ISS-26-0011", purpose: "35К.М.35 · КБ1 · Жгут", project: "35К.М.35", status: "Готово", at_issued: today, at_closed: today },
      { ...request, id: "d2", number: "FRX-ISS-26-0012", purpose: "115К.4 · КБ1 · Жгут", project: "115К.4", status: "Готово", at_issued: "2026-01-10T10:00:00+01:00", at_closed: "2026-01-10T10:00:00+01:00" },
    ], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click(await screen.findByRole("tab", { name: "Таблица" }));
  fireEvent.click(await screen.findByRole("button", { name: "Закрыто · 1" }));
  expect(screen.getByText("FRX-ISS-26-0011")).toBeInTheDocument();
  expect(screen.queryByText("FRX-ISS-26-0012")).not.toBeInTheDocument();
  expect(screen.queryByText("FRX-ISS-26-0001")).not.toBeInTheDocument();
});

it("opens a project with every request of it and a whole-order view", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [
      { ...request, id: "k1", number: "REQ.26.0000001", purpose: "728К.2 · КБ1 · Жгут", project: "728К.2", status: "Недоукомплектован", lines: [boundLine] },
      { ...request, id: "k2", number: "REQ.26.0000002", purpose: "728К.2 · КБ2 · Жгут", project: "728К.2" },
      { ...request, id: "k3", number: "REQ.26.0000003", purpose: "Ручная", project: "" },
    ], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    if (path.endsWith("/found")) return json({ project: "728К.2", counts: {}, positions: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click((await screen.findAllByRole("button", { name: /^728К\.2/ }))[0]);

  const tabs = screen.getByRole("tablist", { name: "Заявки проекта" });
  expect(within(tabs).getByRole("tab", { name: chip("КБ1 ✓") })).toBeInTheDocument();
  expect(within(tabs).getByRole("tab", { name: chip("КБ2 · ждут 1") })).toBeInTheDocument();
  // Один счёт с карточкой доски: позиции каждой КБ (1 из 2), а не сведённые по заказу (0 из 1).
  expect(screen.getByRole("dialog")).toHaveTextContent("КБ: 2 · набрано 1 из 2 поз. по всем КБ");
  fireEvent.click(screen.getByRole("tab", { name: chip("КБ2 · ждут 1") }));
  const window = screen.getByRole("dialog");
  expect(await within(window).findByText("REQ.26.0000002")).toBeInTheDocument();
  expect(within(window).queryByText("REQ.26.0000003")).not.toBeInTheDocument();
});

it("the board shows a manual request as its own card, opens its request card and remembers «Таблица»", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [
      { ...request, id: "k1", number: "REQ.26.0000001", purpose: "728К.2 · КБ1 · Жгут", requester: "Иванов", deadline: "2026-10-12" },
      { ...request, id: "k4", number: "REQ.26.0000004", purpose: "Ремонт стенда", requester: "Сидоров" },
    ], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  window.localStorage.removeItem("erp.fulfillment.view");

  render(<FulfillmentPage principal={principal} mode="all" />);
  expect(await screen.findByRole("button", { name: /^Открыть 728К\.2( · |$)/ })).toBeInTheDocument();
  // Заголовок «проект · КБ», номер заявки — мелко сбоку (макет 01); ручная заявка — по назначению.
  expect(screen.getByRole("button", { name: "Открыть 728К.2 · КБ1" }).closest("article")).toHaveTextContent("REQ.26.0000001");

  fireEvent.click(screen.getByRole("button", { name: "Открыть Ремонт стенда" }));
  expect(await screen.findByRole("button", { name: "Печать заявки" })).toBeInTheDocument();
  fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Закрыть" }));
  fireEvent.click(screen.getByRole("tab", { name: "Таблица" }));
  expect(screen.getByText("REQ.26.0000001")).toBeInTheDocument();
  expect(window.localStorage.getItem("erp.fulfillment.view")).toBe("table");
});

it("opens a project whose every request is closed from the «Закрыто» column", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [
      { ...request, id: "c1", number: "REQ.26.0000011", purpose: "115К.4 · КБ1 · Жгут", status: "Готово", at_closed: new Date().toISOString() },
    ], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  window.localStorage.removeItem("erp.fulfillment.view");

  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть 115К\.4( · |$)/ }));
  expect(await screen.findByRole("dialog")).toBeInTheDocument();
  expect(within(screen.getByRole("dialog")).getByText(/Набор · 115К\.4/)).toBeInTheDocument();
});

// A request every line of which got its lot before the automatic «Укомплектован» (or at creation) still has the button.
it("marks the kit complete once every line is closed and sends it to handout with another rack address", async () => {
  const calls: Array<{ path: string; body: unknown }> = [];
  let status = "Недоукомплектован";
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (init?.method === "POST") {
      calls.push({ path, body: JSON.parse(String(init.body)) });
      status = path.endsWith("/complete") ? "Укомплектован" : "Готов к выдаче";
      return json({ request });
    }
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [{ ...request, status, lines: [boundLine], at_work: "2026-09-22T11:00:00" }], next_cursor: null, places });
    if (path === "/api/issues/lots") return json({ lots: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<FulfillmentPage principal={{ ...principal, roles: ["tech_lead"], access_level: "tech_lead", permissions: { fulfillment: "edit" } }} />);
  await expand("FRX-ISS-26-0001");
  expect(await screen.findByText("Взята в работу")).toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", { name: "Передать к выдаче" }));
  await answer(/^Передать к выдаче:/, "Передать к выдаче");
  await waitFor(() => expect(calls[0]).toEqual({ path: `/api/issues/${request.id}/complete`, body: { version: 3 } }));

  // No place used at the site yet: «Зона выдачи» is offered, «Другое место» opens the form with it filled in.
  expect(await screen.findByText("Зона выдачи")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Другое место" }));
  expect(screen.getByLabelText("Место выдачи текстом")).toHaveValue("Зона выдачи");
  fireEvent.change(screen.getByLabelText("Стеллаж"), { target: { value: "2" } });
  expect(within(screen.getByLabelText("Полка")).getAllByRole("option")).toHaveLength(5);
  fireEvent.change(screen.getByLabelText("Полка"), { target: { value: "C" } });
  fireEvent.change(screen.getByLabelText("№ на полке"), { target: { value: "7" } });
  expect(screen.getByText("2C7")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Отправить" }));

  await waitFor(() => expect(calls[1]).toEqual({
    path: `/api/issues/${request.id}/ready`,
    body: { version: 3, place: { rack: "2", shelf: "C", num: "7", slot: "" } },
  }));
});

it("sends a complete kit to handout in one click with the place the server offers", async () => {
  const calls: Array<{ path: string; body: unknown }> = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (init?.method === "POST") { calls.push({ path, body: JSON.parse(String(init.body)) }); return json({ request }); }
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [{ ...request, status: "Укомплектован", handout_place: "2B3", fully_reserved: true, lines: [boundLine] }], next_cursor: null, places });
    if (path === "/api/issues/lots") return json({ lots: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);

  render(<FulfillmentPage principal={principal} />);
  await expand("FRX-ISS-26-0001");
  expect(await screen.findByText("2B3")).toBeInTheDocument();
  // The manual «Укомплектован» is gone: the last bound line completed the kit.
  expect(screen.queryByRole("button", { name: "Передать к выдаче" })).not.toBeInTheDocument();
  // «Другое место» opens the rack fields already set to the offered address.
  fireEvent.click(screen.getByRole("button", { name: "Другое место" }));
  expect(screen.getByLabelText("Стеллаж")).toHaveValue("2");
  expect(screen.getByLabelText("Полка")).toHaveValue("B");
  expect(screen.getByLabelText("№ на полке")).toHaveValue(3);
  fireEvent.click(screen.getByRole("button", { name: "Отмена" }));

  fireEvent.click(screen.getByRole("button", { name: "Отправить на выдачу" }));
  await waitFor(() => expect(calls).toEqual([{
    path: `/api/issues/${request.id}/ready`,
    body: { version: 3, handout_location: "2B3" },
  }]));
  expect(confirm).not.toHaveBeenCalled();
});

it("closes an issued request without return on the handout screen", async () => {
  let closed = "";
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (init?.method === "POST") { closed = path; return json({ request }); }
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [{ ...request, status: "КБ Выдана", lines: [{ ...boundLine, reserved: "0", issued: "4" }] }], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  const native = vi.spyOn(window, "confirm");
  render(<FulfillmentPage principal={principal} mode="all" />);
  await showAll();
  await expand("FRX-ISS-26-0001");
  // issMove_: every stage move asks first; «Отмена» in the dialog leaves the request as it is.
  fireEvent.click(await screen.findByRole("button", { name: "Отметить «Закрыто»" }));
  const asked = await answer("Закрыть заявку FRX-ISS-26-0001?", "Отмена");
  expect(asked).toHaveTextContent("через 30 дней уйдёт в архив");
  await waitFor(() => expect(screen.queryByRole("dialog", { name: /^Закрыть заявку/ })).not.toBeInTheDocument());
  expect(closed).toBe("");
  fireEvent.click(screen.getByRole("button", { name: "Отметить «Закрыто»" }));
  await answer("Закрыть заявку FRX-ISS-26-0001?", "Закрыть заявку");
  expect(native).not.toHaveBeenCalled();

  await waitFor(() => expect(closed).toBe(`/api/issues/${request.id}/close`));
});

it("warns that handing the kit out writes the stock off before it does", async () => {
  const posts: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (init?.method === "POST") { posts.push(path); return json({ request }); }
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [{ ...request, status: "Готов к выдаче", handout_location: "1B3", lines: [boundLine] }], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<FulfillmentPage principal={principal} mode="all" />);
  await showAll();
  await expand("FRX-ISS-26-0001");
  fireEvent.click(await screen.findByRole("button", { name: "Выдать в цех…" }));

  const dialog = (await screen.findAllByRole("dialog")).at(-1)!;
  expect(within(dialog).getByRole("table", { name: "Спишется со склада" })).toHaveTextContent("FRX.26.0000001");
  expect(within(dialog).getByText("Укажите, кто получил")).toBeInTheDocument();
  // Без получателя выдать нельзя.
  expect(within(dialog).getByRole("button", { name: "Выдать комплект" })).toBeDisabled();
  fireEvent.change(await within(dialog).findByLabelText("Получил"), { target: { value: "staff-2" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Выдать комплект" }));
  await waitFor(() => expect(posts).toEqual(["/api/issues/hand-out"]));
});

it("lets only the administrator delete a request", async () => {
  let deleted = "";
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (init?.method === "DELETE") { deleted = path; return json({ message: "Заявка удалена: позиций 1." }); }
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [request], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<FulfillmentPage principal={{ ...principal, roles: ["admin"], access_level: "admin" }} mode="all" />);
  await expand("FRX-ISS-26-0001");
  // Удаление — уборка: в «⋯», а не цветной кнопкой у каждой заявки; спрашивает окном ERP.
  expect(screen.queryByRole("button", { name: /Удалить заявку/ })).not.toBeInTheDocument();
  await lineMenu("Удалить заявку…", "FRX-ISS-26-0001");
  await answer("Удалить заявку FRX-ISS-26-0001?", "Удалить заявку");

  await waitFor(() => expect(deleted).toBe(`/api/issues/${request.id}`));
  expect(await screen.findByText("Заявка удалена: позиций 1.")).toBeInTheDocument();
});

it("offers «Удалить заявку» to superadmin and admin alone, never by a grant on picking", async () => {
  const mocks = () => vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [request], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  for (const level of ["commercial", "tech_lead", "foreman", "operator"]) {
    mocks();
    const view = render(<FulfillmentPage principal={{ ...principal, roles: [level], access_level: level, permissions: { fulfillment: "edit", handout: "edit" } }} mode="all" />);
    await expand("FRX-ISS-26-0001");
    await screen.findByRole("button", { name: "Выбрать ГРН…" });
    expect(screen.queryByRole("button", { name: "Ещё действия: FRX-ISS-26-0001" })).not.toBeInTheDocument();
    view.unmount();
    vi.restoreAllMocks();
  }
  mocks();
  render(<FulfillmentPage principal={{ ...principal, roles: ["superadmin"], access_level: "superadmin", permissions: {} }} mode="all" />);
  await expand("FRX-ISS-26-0001");
  fireEvent.click(await screen.findByRole("button", { name: "Ещё действия: FRX-ISS-26-0001" }));
  expect(await screen.findByRole("menuitem", { name: "Удалить заявку…" })).toBeInTheDocument();
});

it("creates a request from a calculation link: preview by warehouse, picks and «нет на складе» (IssueCalc)", async () => {
  const posts: Array<{ path: string; body: unknown }> = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (init?.method === "POST") {
      posts.push({ path, body: JSON.parse(String(init.body)) });
      if (path === "/api/issues/calc-preview") return json({ project: "591К.3", lines: [
        { name: "МГТФ 0,35", qty: "12.5", unit: "м", found: true, short: "2.5", picks: [
          { lot_id: "l1", warehouse: "ЦАР", grn: "OLD.25.0000009", package: "", article: "", name: "МГТФ 0,35", unit: "м", storage_location: "1A1", qty: "10" },
        ] },
        { name: "Разъём Molex", qty: "5", unit: "шт", found: true, short: "0", picks: [
          { lot_id: "l2", warehouse: "ЦАР", grn: "FRX.26.0000005", package: "", article: "", name: "Разъём Molex", unit: "шт", storage_location: "1F4", qty: "5", reserved: "3" },
        ] },
        { name: "DB-9M", qty: "4", unit: "шт", found: false, short: "4", picks: [] },
      ] });
      return json({ request });
    }
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click(await screen.findByRole("button", { name: "Заявка по расчёту" }));
  fireEvent.click(screen.getByRole("button", { name: "Подобрать" }));
  expect(await screen.findByText("Вставьте ссылку на расчёт")).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Ссылка на расчёт"), { target: { value: "https://docs.google.com/spreadsheets/d/X/edit" } });
  fireEvent.change(screen.getByLabelText("Склад расчёта"), { target: { value: "ЖУК" } });
  fireEvent.click(screen.getByRole("button", { name: "Подобрать" }));

  expect(await screen.findByText("Позиций: 3 · полностью: 1 · с недобором: 1 · нет на складе: 1")).toBeInTheDocument();
  expect(posts[0]).toEqual({ path: "/api/issues/calc-preview", body: { url: "https://docs.google.com/spreadsheets/d/X/edit", warehouse: "ЖУК" } });
  expect(screen.getByLabelText("Назначение по расчёту")).toHaveValue("591К.3");
  expect(screen.getByText("OLD.25.0000009: 10 м")).toBeInTheDocument();
  expect(screen.getByText("FRX.26.0000005: 5 шт (резерв под заявку 3)")).toBeInTheDocument();
  expect(screen.getByText("недобор 2,5 м")).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Дедлайн по расчёту"), { target: { value: "2099-10-05" } });
  fireEvent.click(screen.getByRole("button", { name: "Оформить заявку (3 поз.)" }));

  await waitFor(() => expect(posts).toHaveLength(2));
  expect(posts[1]).toEqual({ path: "/api/issues", body: {
    purpose: "591К.3",
    deadline: "2099-10-05",
    lines: [
      { article: "", name: "МГТФ 0,35", unit: "м", requirement: "10", lot_id: "l1" },
      { article: "", name: "МГТФ 0,35", unit: "м", requirement: "2.5" },
      { article: "", name: "Разъём Molex", unit: "шт", requirement: "5", lot_id: "l2" },
      { article: "", name: "DB-9M", unit: "шт", requirement: "4" },
    ],
    short_note: ["МГТФ 0,35: не хватает 2,5 м", "DB-9M: нет на складе — 4 шт"],
  } });
});

it("says under the counts what the calculation request leaves out, and nothing when nothing was left out", async () => {
  const note = "расходник маркиратора — в заявку не идёт: 2 строки";
  let marks = true;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (path === "/api/issues/calc-preview") return json({ project: "591К.3", ...(marks ? { note } : {}), lines: [
      { name: "DB-9M", qty: "4", unit: "шт", found: false, short: "4", picks: [] },
    ] });
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click(await screen.findByRole("button", { name: "Заявка по расчёту" }));
  fireEvent.change(screen.getByLabelText("Ссылка на расчёт"), { target: { value: "https://docs.google.com/spreadsheets/d/X/edit" } });
  fireEvent.click(screen.getByRole("button", { name: "Подобрать" }));
  expect(await screen.findByText(note)).toBeInTheDocument();

  marks = false;  // a calculation without marks, or an API that does not send the key yet
  fireEvent.click(screen.getByRole("button", { name: "Подобрать" }));
  await waitFor(() => expect(screen.queryByText(note)).not.toBeInTheDocument());
  expect(screen.getByText("Позиций: 1 · полностью: 0 · с недобором: 0 · нет на складе: 1")).toBeInTheDocument();
});

it("walks every page of requests, not only the first hundred", async () => {
  const second = { ...request, id: "second-page-id", number: "FRX-ISS-26-0101", purpose: "900К.1 · КБ2" };
  const paths: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    paths.push(path);
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [request], next_cursor: request.id });
    if (path === `/api/issues?after=${request.id}`) return json({ requests: [second], next_cursor: null });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<FulfillmentPage principal={{ ...principal, roles: ["foreman"], access_level: "foreman", permissions: { fulfillment: "view" } }} />);

  expect(await screen.findByRole("button", { name: /^900К\.1/ })).toBeInTheDocument();
  expect(screen.getByText("FRX-ISS-26-0001")).toBeInTheDocument();
  expect(paths).toEqual(["/api/issues", `/api/issues?after=${request.id}`]);
});

/* «ГРН на все КБ» and «Есть, не заведено» (owner 05.10.2026). */
const kb1 = { ...request, id: "k1", number: "REQ.26.0000001", purpose: "728К.2 · КБ1 · Жгут", project: "728К.2" };
const kb2 = { ...request, id: "k2", version: 5, number: "REQ.26.0000002", purpose: "728К.2 · КБ2 · Жгут", project: "728К.2", lines: [{ ...request.lines[0], id: "line-2" }] };
const projectLots = [
  { id: "lot-2", warehouse: "ЦАР", grn: "FRX.26.0000002", package: "", article: "CON-001", name: "Разъём", unit: "шт", storage_location: "1F5", available: "10" },
  { id: "lot-1", warehouse: "ЦАР", grn: "FRX.26.0000001", package: "", article: "CON-001", name: "Разъём", unit: "шт", storage_location: "1F4", available: "5" },
];

async function openWholeOrder() {
  render(<FulfillmentPage principal={principal} mode="all" />);
  await showAll();
  fireEvent.click((await screen.findAllByRole("button", { name: /^728К\.2/ }))[0]);
}

/* Набор одной таблицей (обход 09.12): что сервер нашёл по каждой строке проекта (`/found`); «есть, не заведено» — «набрано». */
function foundBody(requests: FulfillmentRequest[], group: "found" | "similar" | "absent" = "absent") {
  const positions = requests.flatMap((item) => item.lines.map((line) => ({
    line_id: line.id, request_id: item.id, kb: String(item.purpose).split(" · ")[1] ?? "", article: line.article, name: line.name,
    unit: line.unit, need: line.requirement, group: (line as { off_book?: boolean }).off_book ? "picked" : group, lots: [], note: "",
  })));
  // «Весь заказ»: позиция одной строкой по всем КБ (как `items` сервера: артикул, наименование, единица).
  const items = new Map<string, any>();
  for (const item of requests) for (const line of item.lines) {
    const key = `${line.article}|${line.name}|${line.unit}`;
    const kb = String(item.purpose).split(" · ")[1] ?? "";
    const off = Boolean((line as { off_book?: boolean }).off_book);
    const row = items.get(key) ?? { key, article: line.article, name: line.name, unit: line.unit, need: 0, taken: 0, waiting: 0, take: "0",
      group: group, note: "", match: "", kbs: [], lots: [], line_ids: [], picked_ids: [] };
    row.need += Number(line.requirement);
    if (off) { row.taken += Number(line.requirement); row.picked_ids.push(line.id); } else { row.waiting += Number(line.requirement); row.line_ids.push(line.id); }
    row.kbs.push({ request_id: item.id, kb, need: line.requirement, taken: off ? line.requirement : "0", waiting: off ? "0" : line.requirement, take: "0" });
    items.set(key, row);
  }
  return { project: "728К.2", counts: {}, positions, items: [...items.values()].map((row) => ({
    ...row, group: row.waiting > 0 ? group : "picked", need: String(row.need), taken: String(row.taken), waiting: String(row.waiting),
  })) };
}

/** «⋯» строки набора → пункт меню. */
async function rowMenu(item: string, nth = 0, name = "Разъём") {
  fireEvent.click((await screen.findAllByRole("button", { name: `Ещё действия: ${name}` }))[nth]);
  fireEvent.click(screen.getByRole("menuitem", { name: item }));
}

it("shows the purchased name in bold and unique read-only links across КБ and split lines", async () => {
  const first = "https://supplier.test/one";
  const second = "https://supplier.test/two";
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    if (/^\/api\/issues(\?starts=1)?$/.test(String(input))) return json({ requests: [
      { ...kb1, lines: [
        { ...kb1.lines[0], requirement: "2", links: [first] },
        { ...kb1.lines[0], id: "split", requirement: "2", links: [first] },
      ] },
      { ...kb2, lines: [{ ...kb2.lines[0], links: [first, second] }] },
    ], next_cursor: null });
    throw new Error(`Unexpected request: ${input}`);
  });
  render(<FulfillmentPage principal={{ ...principal, permissions: { fulfillment: "view" } }} mode="all" />);
  await showAll();
  fireEvent.click((await screen.findAllByRole("button", { name: /^728К\.2/ }))[0]);
  const row = screen.getByText("CON-001").closest("tr")!;
  expect(within(row).getByText("Разъём").tagName).toBe("STRONG");
  expect(within(row).getByText("CON-001").closest("strong")).toBeNull();
  expect(within(row).getAllByRole("link")).toHaveLength(2);
  expect(within(row).getAllByRole("link").map((link) => link.getAttribute("href"))).toEqual([first, second]);
  for (const link of within(row).getAllByRole("link")) {
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
  }
  expect(within(row).getByText("8 шт")).toBeInTheDocument();
  expect(within(row).queryByRole("textbox")).not.toBeInTheDocument();
  expect(screen.getByRole("tab", { name: chip("КБ1 · ждут 1") })).toBeInTheDocument();
  expect(screen.getByRole("tab", { name: chip("КБ2 · ждут 1") })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "КБ2 0 / 4" }));
  const kbRow = screen.getByText("CON-001").closest("tr")!;
  expect(within(kbRow).getByText("Разъём").tagName).toBe("STRONG");
  expect(within(kbRow).getByText("CON-001").closest("strong")).toBeNull();
  expect(within(kbRow).getAllByRole("link").map((link) => link.getAttribute("href"))).toEqual([first, second]);
  expect(within(kbRow).getByText("4 шт")).toBeInTheDocument();
  expect(within(kbRow).queryByRole("button")).not.toBeInTheDocument();
});

/* «Возможно есть» (owner 12.10.2026): the column, the row colour and the legend of the project card. */
const candidateOf = (lot: (typeof projectLots)[number], kind: "exact" | "fuzzy", available = lot.available) =>
  ({ ...lot, lot_id: lot.id, kind, match: kind === "exact" ? "exact" : "fuzzy-separators", available });

it("candidateTone: green exact and enough, yellow lookalike or too little, red nothing, neutral picked", () => {
  const exact = (available: string) => candidateOf(projectLots[0], "exact", available);
  expect(candidateTone(8, [exact("10")])).toBe("ok");
  expect(candidateTone(8, [exact("5"), candidateOf(projectLots[1], "exact", "3")])).toBe("ok");
  expect(candidateTone(8, [exact("5")])).toBe("maybe");
  expect(candidateTone(8, [candidateOf(projectLots[0], "fuzzy", "100")])).toBe("maybe");
  expect(candidateTone(8, [])).toBe("none");
  expect(candidateTone(0, [])).toBe("done");
});

it("says what the lot matched by: the position's name first, the КД article as the fallback (owner, 13.10.2026)", async () => {
  const lot = projectLots[0];
  expect(matchText({ ...candidateOf(lot, "exact"), by: "name" })).toBe("по наименованию");
  expect(matchText({ ...candidateOf(lot, "fuzzy"), by: "name" })).toBe("похоже по наименованию");
  expect(matchText({ ...candidateOf(lot, "exact"), by: "article" })).toBe("тот же артикул");
  expect(matchText(candidateOf(lot, "fuzzy"))).toBe("похожий артикул");
});

it("«Возможно есть» is for those who can pick: the viewer gets neither the column nor the request", async () => {
  const paths: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    paths.push(path);
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [{ ...kb1, status: "Недоукомплектован" }], next_cursor: null });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<FulfillmentPage principal={{ ...principal, roles: ["foreman"], access_level: "foreman", permissions: { fulfillment: "view" } }} mode="all" />);
  fireEvent.click((await screen.findAllByRole("button", { name: /^728К\.2/ }))[0]);
  await screen.findByRole("cell", { name: "CON-001" });
  expect(screen.queryByText("Возможно есть")).not.toBeInTheDocument();
  expect(paths.some((path) => path.includes("candidates"))).toBe(false);
});

it("counts a line «нет на складе» as waiting on its КБ chip and names it in the order, never as «есть»", async () => {
  const absentKb2 = { ...kb2, status: "Недоукомплектован", lines: [{ ...kb2.lines[0], absent_at: "2026-10-12T09:30:00", absent_by: "Кладовщик" }] };
  const offKb1 = { ...kb1, status: "Укомплектован", lines: [{ ...kb1.lines[0], off_book: true }] };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [offKb1, absentKb2], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    if (path.endsWith("/found")) return json(foundBody([offKb1, absentKb2]));
    throw new Error(`Unexpected request: ${path}`);
  });

  await openWholeOrder();
  const tabs = await screen.findByRole("tablist", { name: "Заявки проекта" });
  expect(within(tabs).getByRole("tab", { name: chip("КБ1 ✓") })).toBeInTheDocument();
  expect(within(tabs).getByRole("tab", { name: chip("КБ2 · ждут 1 (нет 1)") })).toBeInTheDocument();
  const rows = screen.getAllByRole("row").filter((row) => row.hasAttribute("data-kit-item"));
  // «Весь заказ» — одна строка на позицию, КБ столбцами: КБ1 взята («есть, не заведено») — набрано, КБ2 ждёт с отметкой —
  // «нет», не «есть»; примечание строки называет и то, и другое не цветом.
  expect(rows).toHaveLength(1);
  const cells = [...rows[0].querySelectorAll("td.kit-kb")];
  expect(cells.map((cell) => [cell.getAttribute("data-kb"), cell.getAttribute("aria-label")])).toEqual([
    ["ready", "КБ1: нужно 4 шт — набрано (есть, не заведено)"],
    ["none", "КБ2: нужно 4 шт — нет на складе (отмечено)"],
  ]);
  expect(within(tabs).getByRole("tab", { name: "КБ1 ✓ — набрано" })).toHaveAttribute("data-kb", "ready");
  expect(within(tabs).getByRole("tab", { name: "КБ2 · ждут 1 (нет 1) — нет" })).toHaveAttribute("data-kb", "none");
  // Брать со склада нечего — главной кнопки «Взять отмеченные (0)» нет, вместо неё сказано почему.
  expect(screen.queryByRole("button", { name: /^Взять отмеченные/ })).not.toBeInTheDocument();
  expect(screen.getByText("Со склада больше взять нечего: ждут 1 поз.")).toBeInTheDocument();
});

it("picks several lots for every КБ at once, previews the FIFO split and reports what was assigned", async () => {
  let payload: any;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [kb1, kb2], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    if (path.startsWith("/api/issues/lots?project=")) return json({ lots: projectLots });
    if (path.endsWith("/found")) return json(foundBody([kb1, kb2]));
    if (path === `/api/issues/projects/${encodeURIComponent("728К.2")}/bind-lots`) {
      payload = JSON.parse(String(init?.body));
      return json({ bound: [
        { request_id: "k1", number: "REQ.26.0000001", kb: "КБ1", line_id: "l", lot_id: "lot-1", grn: "FRX.26.0000001", quantity: "4" },
        { request_id: "k2", number: "REQ.26.0000002", kb: "КБ2", line_id: "line-2", lot_id: "lot-1", grn: "FRX.26.0000001", quantity: "1" },
        { request_id: "k2", number: "REQ.26.0000002", kb: "КБ2", line_id: "line-2", lot_id: "lot-2", grn: "FRX.26.0000002", quantity: "3" },
      ], short: 0, message: "" });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  await openWholeOrder();
  await rowMenu("Несколько ГРН…");
  const assign = screen.getByRole("button", { name: "Назначить ГРН на все КБ" });
  expect(assign).toBeDisabled();
  fireEvent.click(await screen.findByRole("checkbox", { name: "ГРН FRX.26.0000002" }));
  fireEvent.click(screen.getByRole("checkbox", { name: "ГРН FRX.26.0000001" }));

  const preview = screen.getByRole("table", { name: "Предварительная раскладка" });
  expect(within(preview).getByText("Предварительно, окончательно разложит сервер")).toBeInTheDocument();
  const rows = within(preview).getAllByRole("row");
  expect(rows[1]).toHaveTextContent("КБ1");
  expect(rows[1]).toHaveTextContent("FRX.26.0000001 4 шт");
  expect(rows[2]).toHaveTextContent("FRX.26.0000001 1 шт; FRX.26.0000002 3 шт");

  fireEvent.click(assign);
  expect(await screen.findByText("Назначено: КБ1 — ГРН FRX.26.0000001 4 шт; КБ2 — ГРН FRX.26.0000001 1 шт, ГРН FRX.26.0000002 3 шт")).toBeInTheDocument();
  expect(payload).toEqual({ article: "CON-001", name: "Разъём", unit: "шт", lot_ids: ["lot-2", "lot-1"], off_book: false, versions: { k1: 3, k2: 5 } });
});

it("says how much is still missing when the chosen lots do not cover every КБ", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [kb1, kb2], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    if (path.startsWith("/api/issues/lots?project=")) return json({ lots: projectLots });
    if (path.endsWith("/found")) return json(foundBody([kb1, kb2]));
    if (path.endsWith("/bind-lots")) return json({ bound: [{ request_id: "k1", number: "n", kb: "КБ1", line_id: "l", lot_id: "lot-1", grn: "FRX.26.0000001", quantity: "4" }, { request_id: "k2", number: "n", kb: "КБ2", line_id: "l2", lot_id: "lot-1", grn: "FRX.26.0000001", quantity: "1" }], short: "3" });
    throw new Error(`Unexpected request: ${path}`);
  });
  await openWholeOrder();
  await rowMenu("Несколько ГРН…");
  fireEvent.click(await screen.findByRole("checkbox", { name: "ГРН FRX.26.0000001" }));
  expect(within(screen.getByRole("table", { name: "Предварительная раскладка" })).getAllByRole("row")[2]).toHaveTextContent("3");
  fireEvent.click(screen.getByRole("button", { name: "Назначить ГРН на все КБ" }));
  expect(await screen.findByText(/; не хватает 3$/)).toBeInTheDocument();
});

it("reloads the requests and says so when a КБ changed under the bulk pick (409)", async () => {
  let loads = 0;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) { loads += 1; return json({ requests: [kb1, kb2], next_cursor: null }); }
    if (path === "/api/issues/lots") return json({ lots: [] });
    if (path.startsWith("/api/issues/lots?project=")) return json({ lots: projectLots });
    if (path.endsWith("/found")) return json(foundBody([kb1, kb2]));
    if (path.endsWith("/bind-lots")) return new Response(JSON.stringify({ detail: "Версия заявки устарела" }), { status: 409, headers: { "Content-Type": "application/json" } });
    throw new Error(`Unexpected request: ${path}`);
  });
  await openWholeOrder();
  await rowMenu("Несколько ГРН…");
  fireEvent.click(await screen.findByRole("checkbox", { name: "ГРН FRX.26.0000001" }));
  fireEvent.click(screen.getByRole("button", { name: "Назначить ГРН на все КБ" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Заявки изменились, пока выбирали ГРН");
  expect(loads).toBe(2);
});

it("shows a failed lot load honestly and retries it", async () => {
  let lotCalls = 0;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [kb1, kb2], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    if (path.endsWith("/found")) return json(foundBody([kb1, kb2]));
    if (path.startsWith("/api/issues/lots?project=")) {
      lotCalls += 1;
      return lotCalls === 1 ? new Response(JSON.stringify({ detail: "Склад недоступен" }), { status: 500, headers: { "Content-Type": "application/json" } }) : json({ lots: projectLots });
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  await openWholeOrder();
  await rowMenu("Несколько ГРН…");
  expect(await screen.findByRole("alert")).toHaveTextContent("Склад недоступен");
  fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
  expect(await screen.findByRole("checkbox", { name: "ГРН FRX.26.0000001" })).toBeInTheDocument();
});

it("opens the whole-order lot picker with the position's name in the search; «возможно есть» lots stay, the rest is filtered", async () => {
  const jst = { ...projectLots[0], id: "lot-jst", grn: "FRX.26.0000009", article: "XHP-4@JST", name: "XHP-4@JST" };
  const other = { ...projectLots[1], id: "lot-other", grn: "FRX.26.0000008", article: "ZZZ", name: "Прочее" };
  const named = (item: typeof kb1) => ({ ...item, status: "Недоукомплектован", lines: [{ ...item.lines[0], name: "XHP-4" }] });
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [named(kb1), named(kb2)], next_cursor: null });
    if (path.startsWith("/api/issues/lots")) return json({ lots: [jst, other] });
    if (path.endsWith("/found")) return json(foundBody([named(kb1), named(kb2)]));
    if (path.endsWith("/candidates")) return json({ positions: [{ article: "CON-001", name: "XHP-4", unit: "шт", candidates: [candidateOf(jst, "fuzzy")], more: 0 }] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click((await screen.findAllByRole("button", { name: /^728К\.2/ }))[0]);
  await rowMenu("Несколько ГРН…", 0, "XHP-4");
  const search = await screen.findByRole("searchbox", { name: "Поиск партий для XHP-4" });
  expect(search).toHaveValue("XHP-4");
  expect(screen.getByRole("checkbox", { name: "ГРН FRX.26.0000009" })).toBeInTheDocument();
  expect(screen.queryByRole("checkbox", { name: "ГРН FRX.26.0000008" })).not.toBeInTheDocument();
  fireEvent.change(search, { target: { value: "" } });
  expect(screen.getByRole("checkbox", { name: "ГРН FRX.26.0000008" })).toBeInTheDocument();
});

it("«Нет на складе на все КБ» in «⋯» of a row marks every КБ line of the position with one server command", async () => {
  const calls: Array<[string, unknown]> = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [kb1, kb2], next_cursor: null });
    if (path.startsWith("/api/issues/lots")) return json({ lots: [] });
    if (path.endsWith("/found")) return json(foundBody([kb1, kb2]));
    if (path.endsWith("/absent-items")) {
      calls.push([`${init?.method} ${path}`, JSON.parse(String(init?.body))]);
      return json({ message: "Отмечено «нет на складе»: Разъём, строк 2", changed: 2, requests: [] });
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  await openWholeOrder();
  await rowMenu("Нет на складе");
  expect(await screen.findByText("Отмечено «нет на складе»: Разъём, строк 2")).toBeInTheDocument();
  // Одна команда — всё или ничего: сбой посередине не оставит часть КБ отмеченной.
  expect(calls).toEqual([[
    "POST /api/issues/projects/728%D0%9A.2/absent-items",
    { items: [{ article: kb1.lines[0].article, name: kb1.lines[0].name, unit: kb1.lines[0].unit }], absent: true, versions: { k1: kb1.version, k2: 5 } },
  ]]);
});

function mockOffBookBulk(sent: unknown[]) {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [kb1, kb2], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    if (path.endsWith("/found")) return json(foundBody([kb1, kb2]));
    if (path.endsWith("/bind-lots")) { sent.push(JSON.parse(String(init?.body))); return json({ bound: [], short: 0, message: "Отмечено: КБ1, КБ2" }); }
    throw new Error(`Unexpected request: ${path}`);
  });
}

it("marks a whole position «есть, не заведено» for every КБ: «Сколько есть?» offers everything that waits", async () => {
  const sent: unknown[] = [];
  mockOffBookBulk(sent);
  await openWholeOrder();
  await rowMenu("Есть, не заведено…");
  const dialog = screen.getByRole("dialog", { name: "Сколько есть: Разъём" });
  const qty = within(dialog).getByRole("textbox", { name: "Сколько есть" });
  expect(qty).toHaveValue("8");
  expect(qty).toHaveFocus();
  expect(dialog).toHaveTextContent("Ждут 8 шт по 2 КБ");
  expect(sent).toEqual([]);  // nothing is marked before the quantity is confirmed
  fireEvent.submit(qty);  // Enter
  expect(await screen.findByText("Отмечено: КБ1, КБ2")).toBeInTheDocument();
  expect(sent).toEqual([{ article: "CON-001", name: "Разъём", unit: "шт", lot_ids: [], off_book: true, off_book_quantity: null, versions: { k1: 3, k2: 5 } }]);
  expect(screen.queryByRole("dialog", { name: "Сколько есть: Разъём" })).not.toBeInTheDocument();
});

it("a position the stock has nothing for carries «Есть, не заведено…» in its own row cell, not only in the «…» menu", async () => {
  const sent: unknown[] = [];
  mockOffBookBulk(sent);
  await openWholeOrder();
  fireEvent.click(await screen.findByRole("button", { name: /^Есть, не заведено: Разъём/ }));
  const dialog = screen.getByRole("dialog", { name: "Сколько есть: Разъём" });
  fireEvent.submit(within(dialog).getByRole("textbox", { name: "Сколько есть" }));
  expect(await screen.findByText("Отмечено: КБ1, КБ2")).toBeInTheDocument();
  expect(sent).toEqual([{ article: "CON-001", name: "Разъём", unit: "шт", lot_ids: [], off_book: true, off_book_quantity: null, versions: { k1: 3, k2: 5 } }]);
});

it("«Сколько есть?» sends the typed quantity (a comma is a point), refuses more than waits and closes on «Отмена»", async () => {
  const sent: unknown[] = [];
  mockOffBookBulk(sent);
  await openWholeOrder();
  await rowMenu("Есть, не заведено…");
  let dialog = screen.getByRole("dialog", { name: "Сколько есть: Разъём" });
  const qty = within(dialog).getByRole("textbox", { name: "Сколько есть" });
  const mark = within(dialog).getByRole("button", { name: "Отметить" });

  fireEvent.change(qty, { target: { value: "9" } });
  expect(within(dialog).getByRole("alert")).toHaveTextContent("Больше, чем ждут: не больше 8 шт");
  expect(mark).toBeDisabled();
  fireEvent.submit(qty);
  fireEvent.change(qty, { target: { value: "0" } });
  expect(within(dialog).getByRole("alert")).toHaveTextContent("Укажите число больше нуля");
  fireEvent.change(qty, { target: { value: "2,5" } });
  expect(within(dialog).getByRole("alert")).toHaveTextContent("В штуках — целое число");
  expect(sent).toEqual([]);

  fireEvent.click(within(dialog).getByRole("button", { name: "Отмена" }));
  expect(screen.queryByRole("dialog", { name: "Сколько есть: Разъём" })).not.toBeInTheDocument();
  expect(sent).toEqual([]);

  await rowMenu("Есть, не заведено…");
  dialog = screen.getByRole("dialog", { name: "Сколько есть: Разъём" });
  fireEvent.change(within(dialog).getByRole("textbox", { name: "Сколько есть" }), { target: { value: "5" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Отметить" }));
  expect(await screen.findByText("Отмечено: КБ1, КБ2")).toBeInTheDocument();
  expect(sent).toEqual([{ article: "CON-001", name: "Разъём", unit: "шт", lot_ids: [], off_book: true, off_book_quantity: "5", versions: { k1: 3, k2: 5 } }]);
});

it("marks one line «есть, не заведено», counts it as closed and takes the mark off", async () => {
  const calls: Array<[string, string, unknown]> = [];
  let marked = false;
  const url = `/api/issues/${request.id}/lines/${request.lines[0].id}/off-book`;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [{ ...request, version: marked ? 4 : 3, lines: [{ ...request.lines[0], off_book: marked }] }], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    if (path === url) {
      calls.push([init?.method ?? "GET", path, JSON.parse(String(init?.body))]);
      marked = init?.method === "POST";
      return json({ request });
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<FulfillmentPage principal={principal} mode="all" />);
  await expand(request.number);
  expect(await screen.findByText("Набрано 0 из 1 поз. · ждут ГРН: 1")).toBeInTheDocument();
  await lineMenu("Есть, не заведено…");
  const dialog = screen.getByRole("dialog", { name: "Сколько есть: Разъём" });
  expect(within(dialog).getByRole("textbox", { name: "Сколько есть" })).toHaveValue("4");
  fireEvent.click(within(dialog).getByRole("button", { name: "Отметить" }));
  expect(await screen.findByText("Набрано 1 из 1 поз.")).toBeInTheDocument();
  expect(screen.getByText("есть, не заведено")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Снять отметку" }));
  expect(await screen.findByText("Набрано 0 из 1 поз. · ждут ГРН: 1")).toBeInTheDocument();
  expect(calls).toEqual([["POST", url, { version: 3 }], ["DELETE", url, { version: 4 }]]);
});

it("marks only part of one line «есть, не заведено»: the quantity goes to the server, which splits the line", async () => {
  const calls: unknown[] = [];
  const url = `/api/issues/${request.id}/lines/${request.lines[0].id}/off-book`;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [request], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    if (path === url) { calls.push(JSON.parse(String(init?.body))); return json({ request }); }
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<FulfillmentPage principal={principal} mode="all" />);
  await expand(request.number);
  await lineMenu("Есть, не заведено…");
  const dialog = screen.getByRole("dialog", { name: "Сколько есть: Разъём" });
  const qty = within(dialog).getByRole("textbox", { name: "Сколько есть" });
  fireEvent.change(qty, { target: { value: "5" } });
  expect(within(dialog).getByRole("button", { name: "Отметить" })).toBeDisabled();
  fireEvent.change(qty, { target: { value: "3" } });
  fireEvent.keyDown(qty, { key: "Escape" });
  expect(screen.queryByRole("dialog", { name: "Сколько есть: Разъём" })).not.toBeInTheDocument();
  await lineMenu("Есть, не заведено…");
  fireEvent.change(screen.getByRole("textbox", { name: "Сколько есть" }), { target: { value: "3" } });
  fireEvent.submit(screen.getByRole("textbox", { name: "Сколько есть" }));
  await waitFor(() => expect(calls).toEqual([{ version: 3, quantity: "3" }]));
});

it("marks one line «нет на складе»: it stays open, shows who and when, and the mark comes off", async () => {
  const calls: Array<[string, string, unknown]> = [];
  let marked = false;
  const url = `/api/issues/${request.id}/lines/${request.lines[0].id}/absent`;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    const line = marked ? { ...request.lines[0], absent_at: "2026-10-12T09:30:00", absent_by: "Кладовщик" } : request.lines[0];
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [{ ...request, version: marked ? 4 : 3, status: marked ? "Недоукомплектован" : "Новая", lines: [line] }], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    if (path === url) {
      calls.push([init?.method ?? "GET", path, JSON.parse(String(init?.body))]);
      marked = init?.method === "POST";
      return json({ request });
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<FulfillmentPage principal={principal} mode="all" />);
  await expand(request.number);
  await lineMenu("Нет на складе");
  expect(await screen.findByText("Набрано 0 из 1 поз. · нет на складе: 1")).toBeInTheDocument();
  expect(screen.getByText("нет на складе")).toBeInTheDocument();
  expect(screen.getByText("Кладовщик · 12.10.2026 09:30")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^(Есть, не заведено|Нет на складе)/ })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Передать к выдаче" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Снять отметку" }));
  expect(await screen.findByText("Набрано 0 из 1 поз. · ждут ГРН: 1")).toBeInTheDocument();
  expect(calls).toEqual([["POST", url, { version: 3 }], ["DELETE", url, { version: 4 }]]);
});

/* Owner 06.10.2026, project 33МФ.2: КБ1 and КБ2 «Укомплектован», КБ3 «Готов к выдаче» — issue any КБ or the whole order. */
const order = (overrides: Partial<FulfillmentRequest>[]): FulfillmentRequest[] => overrides.map((item, index) => ({
  ...request,
  id: `o${index + 1}`,
  number: `REQ.26.00000${19 + index}`,
  purpose: `33МФ.2 · КБ${index + 1} · Жгут`,
  project: "33МФ.2",
  version: 5 + index,
  lines: [boundLine],
  ...item,
}));

function issueFetch(requests: FulfillmentRequest[], bodies: unknown[]) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (init?.method === "POST" && path === "/api/issues/hand-out") {
      bodies.push(JSON.parse(String(init.body)));
      return json({ requests: [], message: "Выдано: КБ1 (REQ.26.0000019). Списано со склада позиций: 1." });
    }
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests, next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    if (path.endsWith("/found")) return json({ project: "", counts: {}, positions: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
}

it("offers «Выдать комплект» on a КБ that is only «Укомплектован» and issues it in one click", async () => {
  const bodies: unknown[] = [];
  issueFetch(order([{ status: "Укомплектован", handout_place: "1B3" }, { status: "Готов к выдаче", handout_location: "1B3" }]), bodies);

  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click((await screen.findAllByRole("button", { name: /^33МФ\.2/ }))[0]);
  fireEvent.click(screen.getByRole("tab", { name: chip("КБ1 ✓") }));
  fireEvent.click(screen.getByRole("button", { name: "Выдать в цех…" }));

  const dialog = await screen.findByRole("dialog", { name: /Выдать в цех/ });
  // Нажали на вкладке КБ1 — отмечена она; вторая КБ заказа рядом, но без галочки.
  expect(within(dialog).getByLabelText("Выдать КБ1")).toBeChecked();
  expect(within(dialog).getByLabelText("Выдать КБ2")).not.toBeChecked();
  fireEvent.change(await within(dialog).findByLabelText("Получил"), { target: { value: "staff-1" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Выдать: КБ1" }));
  await waitFor(() => expect(bodies).toEqual([{ requests: [{ id: "o1", version: 5, kind: "whole" }], received_by: { staff_id: "staff-1", name: "Иванов С." } }]));
  expect(await within(dialog).findByRole("status")).toHaveTextContent("Выдано: КБ1 (REQ.26.0000019). Списано со склада позиций: 1.");
  // Итог — один раз, в самом окне: ни всплывающей строки поверх, ни строки в окне набора под ним.
  await waitFor(() => expect(screen.getAllByText(/Списано со склада позиций: 1/)).toHaveLength(1));
  expect(document.querySelector(".fb-toast")).toBeNull();
});

it("issues the ticked КБ of the whole order in one call; a КБ not picked is disabled with what is picked", async () => {
  const bodies: unknown[] = [];
  issueFetch(order([
    { status: "Укомплектован" },
    { status: "Готов к выдаче", handout_location: "1B3", at_picked: "2026-10-06T09:57:00" },
    { status: "Недоукомплектован", lines: [{ ...request.lines[0], id: "waiting" }] },
    { status: "КБ Выдана", at_issued: "2026-10-05T15:20:00", lines: [{ ...boundLine, reserved: "0", issued: "4" }] },
  ]), bodies);

  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click((await screen.findAllByRole("button", { name: /^33МФ\.2/ }))[0]);
  fireEvent.click(screen.getByRole("button", { name: /^Выдать: (КБ\d+(, КБ\d+)*|\d+ готовых КБ) · \d+ поз\.$/ }));

  const chooser = screen.getByRole("dialog", { name: "Выдать в цех · 33МФ.2" });
  expect(within(chooser).getByLabelText("Выдать КБ1")).toBeChecked();
  expect(within(chooser).getByLabelText("Выдать КБ2")).toBeChecked();
  expect(within(chooser).getByLabelText("Выдать КБ3")).toBeDisabled();
  expect(within(chooser).getByLabelText("Выдать КБ3")).not.toBeChecked();
  expect(within(chooser).getByText("набрано 0 из 1")).toBeInTheDocument();
  // Уже выданная КБ строки не занимает — она названа в шапке.
  expect(within(chooser).queryByLabelText("Выдать КБ4")).not.toBeInTheDocument();
  expect(within(chooser).getByText("можно выдать: 2 КБ из 3 · уже выдано: 1 КБ")).toBeInTheDocument();
  expect(within(chooser).getByRole("heading", { name: /^Спишется со склада: 2\s*позиции, 1\s*партия$/ })).toBeInTheDocument();

  fireEvent.click(within(chooser).getByLabelText("Выдать КБ2"));
  expect(within(chooser).getByRole("heading", { name: /^Спишется со склада: 1\s*позиция$/ })).toBeInTheDocument();
  expect(within(chooser).getByRole("button", { name: "Выдать: КБ1" })).toBeDisabled();
  fireEvent.change(await within(chooser).findByLabelText("Получил"), { target: { value: "staff-1" } });
  fireEvent.click(within(chooser).getByRole("button", { name: "Выдать: КБ1" }));

  await waitFor(() => expect(bodies).toEqual([{ requests: [{ id: "o1", version: 5, kind: "whole" }], received_by: { staff_id: "staff-1", name: "Иванов С." } }]));
  // Окно остаётся итогом: форма ушла, «Готово» закрывает.
  expect(await within(chooser).findByRole("table", { name: "Списано со склада" })).toBeInTheDocument();
  expect(within(chooser).queryByRole("combobox")).not.toBeInTheDocument();
  fireEvent.click(within(chooser).getByRole("button", { name: "Готово" }));
  expect(screen.queryByRole("dialog", { name: /33МФ\.2$/ })).toHaveAccessibleName("33МФ.2");
});

it("keeps the chooser open and names the КБ when the server refuses the batch", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (init?.method === "POST") return new Response(JSON.stringify({ detail: "КБ2 (REQ.26.0000020): заявка изменилась после загрузки — обнови экран. Ничего не выдано." }), { status: 409, headers: { "Content-Type": "application/json" } });
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: order([{ status: "Укомплектован" }, { status: "Укомплектован" }]), next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    if (path.endsWith("/found")) return json({ project: "", counts: {}, positions: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click((await screen.findAllByRole("button", { name: /^33МФ\.2/ }))[0]);
  fireEvent.click(screen.getByRole("button", { name: /^Выдать: (КБ\d+(, КБ\d+)*|\d+ готовых КБ) · \d+ поз\.$/ }));
  fireEvent.change(await screen.findByLabelText("Получил"), { target: { value: "staff-1" } });
  fireEvent.click(screen.getByRole("button", { name: "Выдать: КБ1, КБ2" }));

  expect(await screen.findByRole("alert")).toHaveTextContent("КБ2 (REQ.26.0000020): заявка изменилась после загрузки");
  expect(screen.getByRole("dialog", { name: "Выдать в цех · 33МФ.2" })).toBeInTheDocument();
});

it("a refusal whose re-read failed says so; closing the window reads the list again", async () => {
  let offline = false;
  let lists = 0;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (init?.method === "POST") {
      offline = true;
      return new Response(JSON.stringify({ detail: "КБ1 (REQ.26.0000019): заявка изменилась после загрузки — обновите экран. Ничего не выдано." }), { status: 409, headers: { "Content-Type": "application/json" } });
    }
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) {
      lists += 1;
      if (offline) return new Response(JSON.stringify({ detail: "Сервер занят" }), { status: 500, headers: { "Content-Type": "application/json" } });
      return json({ requests: order([{ status: "Укомплектован" }]), next_cursor: null });
    }
    if (path === "/api/issues/lots") return json({ lots: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click(await screen.findByRole("button", { name: /^Выдать в цех…/ }));
  const dialog = await screen.findByRole("dialog", { name: "Выдать в цех · 33МФ.2 · КБ1" });
  fireEvent.change(await within(dialog).findByLabelText("Получил"), { target: { value: "staff-1" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Выдать комплект" }));
  await waitFor(() => expect(within(dialog).getByRole("alert")).toHaveTextContent("Ничего не выдано. Список не обновился — закройте окно и откройте снова."));
  offline = false;
  const before = lists;
  fireEvent.click(within(dialog).getByRole("button", { name: "Отмена" }));
  await waitFor(() => expect(lists).toBe(before + 1));
  await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
});

it("keeps the issue button visible but disabled, with the reason, when no КБ is ready; an issued КБ says so on its chip", async () => {
  issueFetch(order([
    { status: "КБ Выдана", at_issued: "2026-10-05T15:20:00", lines: [{ ...boundLine, reserved: "0", issued: "4" }] },
    { status: "Недоукомплектован", lines: [boundLine, { ...request.lines[0], id: "waiting" }] },
  ]), []);

  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click((await screen.findAllByRole("button", { name: /^33МФ\.2/ }))[0]);
  expect(screen.getByRole("tab", { name: chip("КБ1 · закрыто") })).toBeInTheDocument();
  const issue = screen.getByRole("button", { name: "Выдать комплекты" });
  expect(issue).toBeDisabled();
  expect(issue).toHaveAttribute("title", expect.stringContaining("нечего выдавать"));
});

it("gives no issue action without the handout right", async () => {
  issueFetch(order([{ status: "Укомплектован" }, { status: "Готов к выдаче" }]), []);
  const picker: Principal = { ...principal, permissions: { fulfillment: "edit", handout: "view" } };

  render(<FulfillmentPage principal={picker} mode="all" />);
  fireEvent.click((await screen.findAllByRole("button", { name: /^33МФ\.2/ }))[0]);
  expect(screen.queryByRole("button", { name: /^Выдать: (КБ\d+(, КБ\d+)*|\d+ готовых КБ) · \d+ поз\.$/ })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("tab", { name: chip("КБ1 ✓") }));
  expect(screen.queryByRole("button", { name: "Выдать в цех" })).not.toBeInTheDocument();
});

it("the handout board puts a kit at the handout point into «К выдаче» with its place, and a legacy issued one into «Закрыто»", async () => {
  issueFetch(order([{ status: "Готов к выдаче", handout_location: "1B3" }, { status: "КБ Выдана", project: "40К.1", purpose: "40К.1 · КБ1 · Жгут" }]), []);
  window.localStorage.removeItem("erp.fulfillment.view");
  render(<FulfillmentPage principal={principal} mode="all" />);
  const toIssue = await screen.findByRole("region", { name: "К выдаче" });
  expect(await within(toIssue).findByText("1B3")).toBeInTheDocument();
  expect(within(screen.getByRole("region", { name: "Закрыто" })).getByRole("button", { name: /^Открыть 40К\.1( · |$)/ })).toBeInTheDocument();
  expect(screen.queryByText("Готов к выдаче")).not.toBeInTheDocument();
});

it("shows a kit at the handout point as «К выдаче» with its place in the table, never as «Готов к выдаче»", async () => {
  issueFetch([{ ...request, status: "Готов к выдаче", handout_location: "1B3", lines: [boundLine] }], []);
  render(<FulfillmentPage principal={principal} />);
  const badge = (await screen.findAllByText("К выдаче · 1B3"))[0];
  expect(badge).toHaveAttribute("title", "Лежит в зоне выдачи: 1B3");
  expect(screen.queryByText("Готов к выдаче")).not.toBeInTheDocument();
});

it("draws «Отменить заявку» as a danger button and asks before cancelling (К-2)", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [request], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<FulfillmentPage principal={principal} mode="all" />);
  await expand(request.number);
  const cancel = await screen.findByRole("button", { name: "Отменить заявку" });
  expect(cancel).toHaveClass("secondary", "danger");
  expect(screen.getByRole("button", { name: "Печать заявки" })).toHaveClass("secondary");
  expect(screen.getByRole("button", { name: "Печать заявки" })).not.toHaveClass("small");
  fireEvent.click(cancel);
  const asked = await answer("Отменить заявку FRX-ISS-26-0001?", "Отмена");
  expect(asked).toHaveTextContent("Резерва на партиях у заявки нет.");
});

it("shows lots other projects hold in full greyed with who holds them, not to pick", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [kb1, kb2], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    if (path.startsWith("/api/issues/lots?project=")) return json({ lots: [projectLots[1]], reserved_lots: [
      { id: "lot-9", warehouse: "ЦАР", grn: "FRX.26.0000009", package: "", article: "CON-001", name: "Разъём", unit: "шт",
        storage_location: "1F9", available: "0", reserved: "200", held_by: "591К.4 КБ2" },
    ] });
    if (path.endsWith("/found")) return json(foundBody([kb1, kb2]));
    throw new Error(`Unexpected request: ${path}`);
  });

  await openWholeOrder();
  await rowMenu("Несколько ГРН…");
  expect(await screen.findByRole("checkbox", { name: "ГРН FRX.26.0000001" })).toBeEnabled();
  expect(screen.getByRole("checkbox", { name: "ГРН FRX.26.0000009 в резерве" })).toBeDisabled();
  expect(screen.getByText("в резерве: 591К.4 КБ2")).toBeInTheDocument();
});

function customerRequests() {
  return [
    { ...request, id: "c1", number: "FRX-ISS-26-0011", purpose: "708К.4 · КБ1 · Жгут", project: "708К.4", customer: "ООО Ромашка" },
    { ...request, id: "c2", number: "FRX-ISS-26-0012", purpose: "709К.1 · КБ1 · Жгут", project: "709К.1", customer: "АО Альфа" },
    { ...request, id: "c3", number: "FRX-ISS-26-0013", purpose: "710К.1 · КБ1 · Жгут", project: "710К.1", customer: "" },
  ];
}

function mockCustomers() {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: customerRequests(), next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
}

it("«Заказчик» фильтрует таблицу, пишется в адрес и не теряется после перезагрузки", async () => {
  window.history.replaceState({}, "", "/");
  mockCustomers();
  render(<FulfillmentPage principal={principal} mode="all" />);
  const select = await screen.findByLabelText("Заказчик");
  expect(within(select).getAllByRole("option").map((option) => option.textContent)).toEqual(["Все заказчики", "АО Альфа", "ООО Ромашка", "Без заказчика"]);
  expect(await screen.findByText("FRX-ISS-26-0011")).toBeInTheDocument();

  fireEvent.change(select, { target: { value: "АО Альфа" } });
  expect(screen.queryByText("FRX-ISS-26-0011")).not.toBeInTheDocument();
  expect(screen.getByText("FRX-ISS-26-0012")).toBeInTheDocument();
  expect(new URL(window.location.href).searchParams.get("customer")).toBe("АО Альфа");

  cleanup();
  render(<FulfillmentPage principal={principal} mode="all" />);
  expect(await screen.findByText("FRX-ISS-26-0012")).toBeInTheDocument();
  expect(screen.queryByText("FRX-ISS-26-0013")).not.toBeInTheDocument();
  expect((screen.getByLabelText("Заказчик") as HTMLSelectElement).value).toBe("АО Альфа");

  fireEvent.change(screen.getByLabelText("Заказчик"), { target: { value: "Без заказчика" } });
  expect(screen.getByText("FRX-ISS-26-0013")).toBeInTheDocument();
  expect(screen.queryByText("FRX-ISS-26-0012")).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Заказчик"), { target: { value: "" } });
  expect(new URL(window.location.href).searchParams.has("customer")).toBe(false);
  window.history.replaceState({}, "", "/");
});

it("«Заказчик» на доске отбирает карточки всех колонок и сбрасывается кнопкой «Сбросить»", async () => {
  window.localStorage.setItem("erp.fulfillment.view", "tiles");
  window.history.replaceState({}, "", "/?customer=%D0%9E%D0%9E%D0%9E%20%D0%A0%D0%BE%D0%BC%D0%B0%D1%88%D0%BA%D0%B0");
  mockCustomers();
  render(<FulfillmentPage principal={principal} mode="all" />);
  expect(await screen.findByRole("button", { name: /^Открыть 708К\.4( · |$)/ })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Открыть 709К\.1( · |$)/ })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Открыть 710К\.1( · |$)/ })).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "Сбросить" }));
  expect(await screen.findByRole("button", { name: /^Открыть 709К\.1( · |$)/ })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^Открыть 710К\.1( · |$)/ })).toBeInTheDocument();
  window.history.replaceState({}, "", "/");
});

it("names the place and ГРН of a waiting line whose part lies on stock and takes it in one press (обход 09.12)", async () => {
  const takes: unknown[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [request], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    if (path === `/api/issues/${request.id}/found`) return json({ positions: [{
      line_id: request.lines[0].id, request_id: request.id, kb: "", article: request.lines[0].article, name: request.lines[0].name,
      unit: request.lines[0].unit, need: "4", group: "found", note: "",
      lots: [{ lot_id: "l-1", grn: "PPM.26.000008", package: "", free: "60", place: "2C4" }],
    }] });
    if (init?.method === "POST" && path === "/api/issues/take-lines") {
      takes.push(JSON.parse(String(init.body)));
      return json({ message: "Взято 1 из 1 поз.", taken: 1, lines: [], requests: [] });
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<FulfillmentPage principal={principal} />);
  await expand("FRX-ISS-26-0001");
  expect(await screen.findByText("2C4")).toBeInTheDocument();
  expect(screen.getByText(/есть на складе:/)).toHaveTextContent("есть на складе: PPM.26.000008");
  expect(screen.queryByText("ждёт ГРН")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Взять PPM.26.000008 · 2C4" }));
  await waitFor(() => expect(takes).toEqual([{ lines: [{ request_id: request.id, line_id: request.lines[0].id }], versions: { [request.id]: 3 } }]));
  expect(await screen.findByText("Взято 1 из 1 поз.")).toBeInTheDocument();
});

it("the КБ tab of the project window uses the project's «найдено»: no second stock pass per request (ревью RD3)", async () => {
  const paths: string[] = [];
  const kb = { ...request, id: "k1", number: "REQ.26.0000001", purpose: "728К.2 · КБ1 · Жгут", project: "728К.2", status: "Недоукомплектован" };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    paths.push(path);
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [kb], next_cursor: null });
    if (path.startsWith("/api/issues/lots")) return json({ lots: [] });
    if (path.includes("/candidates")) return json({ positions: [] });
    if (path === `/api/issues/projects/${encodeURIComponent("728К.2")}/found`) return json({ project: "728К.2", counts: {}, positions: [{
      line_id: kb.lines[0].id, request_id: "k1", kb: "КБ1", article: "CON-001", name: "Разъём", unit: "шт", need: "4", group: "found", match: "exact-name_kd",
      lots: [{ lot_id: "l-1", grn: "PPM.26.000013", package: "", free: "50", place: "2B4", warehouse: "ЦАР", take: "4", match: "exact-name_kd" }],
    }] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click((await screen.findAllByRole("button", { name: /^728К\.2/ }))[0]);
  fireEvent.click(await screen.findByRole("tab", { name: /^КБ1/ }));
  expect(await screen.findByText(/есть на складе:/)).toHaveTextContent("есть на складе: PPM.26.000013");
  expect(screen.getByText("2B4 · ЦАР")).toBeInTheDocument();
  expect(paths.filter((path) => path === "/api/issues/k1/found")).toEqual([]);
});
