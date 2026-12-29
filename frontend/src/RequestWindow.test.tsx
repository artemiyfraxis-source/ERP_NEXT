import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { RequestsPage } from "./RequestsPage";
import { RequestWindow, quantityText } from "./RequestWindow";
import { auditDetails, auditEventName } from "./auditLabels";
import type { Principal, RequestSchema } from "./api";
import {
  REQUEST_PRESETS, requestPriority, requestPriorityGroup, requestPrioritySort, requestStateText, requestStates, type RequestListRow,
} from "./requestsApi";

/* RQ-10 / RQ-13 / RQ-14 / RQ-19 (walk 21.12.2026): the request window and the lists that open it. */

const CAR_POINT = "г. Москва, ул. 6-я Радиальная, д. 17";
const RAM = "г. Раменское, ул. 100-й Свирской Дивизии, д. 52";

const principal: Principal = {
  user: { id: "u-orlova", email: "orlova@example.test", name: "Орлова Анна", department: "КБ" },
  roles: ["engineer"],
  access_level: "engineer",
  permissions: { newrequest: "edit", myrequests: "edit" },
};

const schema: RequestSchema = {
  required: ["purpose", "name", "quantity", "unit"],
  purposes: ["RND"],
  delivery_points: [CAR_POINT, RAM],
  units: ["шт", "м"],
  categories: ["Общепром", "ИП", "ОП"],
  item_types: ["Комплектующие"],
};

const row: RequestListRow = {
  id: "r-1",
  version: 1,
  legacy_id: "SM-20261221-41",
  designation: "614К.1.002",
  status: "Новый",
  stage: "Новый",
  created_at: "2026-12-21T10:00:00",
  initiator: "Орлова Анна",
  initiator_id: "u-orlova",
  department: "КБ",
  purpose: "Коммерческий проект",
  project_reference: "614К.1",
  delivery_point: CAR_POINT,
  name: "Провод МГТФ 0,12 мм² белый",
  item_type: "Комплектующие",
  category: "Общепром",
  quantity: "1.5",
  unit: "м",
  priority: "Срочно",
  planned_date: "2027-01-04",
  procurement_deadline: "2026-12-28",
  quality_document: "Нет",
  price_with_vat: "38.00",
  line_sum: "57.00",
};

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

// «Сегодня» — до срока закупки из `row` (28.12.2026): подпись срочности считается от него. Подменяется только Date.
beforeEach(() => { vi.useFakeTimers({ toFake: ["Date"] }); vi.setSystemTime(new Date("2026-12-22T10:00:00+01:00")); });
afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); window.localStorage.clear(); });

function mine(rows: RequestListRow[], handle?: (path: string, init?: RequestInit) => Response | undefined) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    const answer = handle?.(path, init);
    if (answer) return answer;
    if (path === "/api/requests/schema") return json(schema);
    if (path.startsWith("/api/requests/mine")) return json({ requests: rows, total: rows.length, limit: 50, offset: 0 });
    throw new Error(`Unexpected request: ${path}`);
  });
}

describe("request window", () => {
  it("a row opens the window — by a click and by Enter", async () => {
    mine([row]);
    render(<RequestsPage principal={principal} view="mine" />);
    const cell = await screen.findByText(row.name);
    fireEvent.click(cell);
    const window = await screen.findByRole("dialog", { name: "Заявка SM-20261221-41" });
    expect(within(window).getByText("614К.1.002")).toBeInTheDocument();
    expect(within(window).getByText("57,00 ₽")).toBeInTheDocument();
    fireEvent.click(within(window).getByRole("button", { name: "Закрыть окно" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    const tableRow = screen.getByText(row.name).closest("tr") as HTMLElement;
    tableRow.focus();
    fireEvent.keyDown(tableRow, { key: "Enter" });
    expect(await screen.findByRole("dialog", { name: "Заявка SM-20261221-41" })).toBeInTheDocument();
  });

  it("«Сохранить» sends the whole line with the version and a quantity typed with a comma", async () => {
    const fetchMock = mine([row], (path, init) => (path === "/api/requests/r-1" && init?.method === "PUT"
      ? json({ ...row, version: 2, quantity: "15" }) : undefined));
    render(<RequestsPage principal={principal} view="mine" />);
    fireEvent.click(await screen.findByText(row.name));
    const window = await screen.findByRole("dialog");
    const save = within(window).getByRole("button", { name: "Сохранить" });
    expect(save).toBeDisabled(); // nothing changed yet
    expect(within(window).getByLabelText(/Кол-во/)).toHaveValue("1,5");
    fireEvent.change(within(window).getByLabelText(/Кол-во/), { target: { value: "15,0" } });
    fireEvent.change(within(window).getByLabelText(/Склад \(куда доставить\)/), { target: { value: RAM } });
    fireEvent.click(save);

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/requests/r-1", expect.objectContaining({ method: "PUT" })));
    const call = fetchMock.mock.calls.find(([path, init]) => path === "/api/requests/r-1" && init?.method === "PUT");
    const body = JSON.parse(String(call?.[1]?.body));
    expect(body).toMatchObject({ version: 1, quantity: "15.0", delivery_point: RAM, unit: "м", procurement_deadline: "2026-12-28", price_with_vat: "38.00" });
    expect(body).not.toHaveProperty("purpose");
    expect(body).not.toHaveProperty("project_reference");
    expect(await screen.findByText("Заявка SM-20261221-41 исправлена")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByText("15")).toBeInTheDocument();
  });

  it("a window opened on an older version keeps the input: «Обновить и оставить мой ввод» re-reads and marks clashes", async () => {
    // Meanwhile someone changed the quantity (to 3) and the comment; the person typed 15 and a new link.
    const changed = { ...row, version: 2, quantity: "3", comment: "срочно", priority: "Очень срочно" };
    const fetchMock = mine([row], (path, init) => {
      if (path === "/api/requests/r-1" && init?.method === "PUT") {
        return JSON.parse(String(init.body)).version === 1
          ? json({ detail: "Заявку SM-20261221-41 уже изменили (статус «Новый»)" }, 409)
          : json({ ...changed, version: 3, quantity: "15" });
      }
      if (path === "/api/requests/r-1") return json(changed);
      return undefined;
    });
    render(<RequestsPage principal={principal} view="mine" />);
    fireEvent.click(await screen.findByText(row.name));
    const window = await screen.findByRole("dialog");
    fireEvent.change(within(window).getByLabelText(/Кол-во/), { target: { value: "15" } });
    fireEvent.change(within(window).getByLabelText("Ссылка"), { target: { value: "https://x.test" } });
    fireEvent.click(within(window).getByRole("button", { name: "Сохранить" }));

    expect(await within(window).findByRole("alert")).toHaveTextContent("Заявку изменили, пока вы правили.");
    expect(within(window).getByLabelText(/Кол-во/)).toHaveValue("15"); // the input is still there
    expect(within(window).getByRole("button", { name: "Сохранить" })).toBeDisabled();
    fireEvent.click(within(window).getByRole("button", { name: "Обновить и оставить мой ввод" }));

    await waitFor(() => expect(within(window).queryByRole("alert")).not.toBeInTheDocument());
    expect(within(window).getByLabelText(/Кол-во/)).toHaveValue("15");
    expect(within(window).getByLabelText(/Кол-во/)).toHaveAccessibleDescription("Изменено и в заявке: 3 — оставлен ваш ввод");
    expect(within(window).getByLabelText("Ссылка")).toHaveValue("https://x.test");
    expect(within(window).getByLabelText("Комментарий")).toHaveValue("срочно"); // the server's change is taken
    expect(within(window).getByText("Очень срочно")).toBeInTheDocument();
    expect(within(window).getByText(/Проверьте поля, изменённые и в заявке: кол-во/)).toBeInTheDocument();
    fireEvent.click(within(window).getByRole("button", { name: "Сохранить" }));

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    const puts = fetchMock.mock.calls.filter(([path, init]) => path === "/api/requests/r-1" && init?.method === "PUT");
    expect(JSON.parse(String(puts[1][1]?.body))).toMatchObject({ version: 2, quantity: "15", comment: "срочно", link: "https://x.test" });
  });

  it("refuses an obviously wrong quantity before asking the server", async () => {
    const fetchMock = mine([row]);
    render(<RequestsPage principal={principal} view="mine" />);
    fireEvent.click(await screen.findByText(row.name));
    const window = await screen.findByRole("dialog");
    fireEvent.change(within(window).getByLabelText(/Кол-во/), { target: { value: "0" } });
    fireEvent.click(within(window).getByRole("button", { name: "Сохранить" }));
    expect(await within(window).findByRole("alert")).toHaveTextContent("Кол-во — число больше нуля");
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === "PUT")).toBe(false);
  });

  it("an old request with the planned date before the deadline: the field is marked and says what to fix", () => {
    render(<RequestWindow row={{ ...row, planned_date: "2026-12-20" }} schema={schema} canChange close={vi.fn()} onChanged={vi.fn()} />);
    const planned = screen.getByLabelText(/Плановая дата/);
    expect(planned).toHaveAttribute("aria-invalid", "true");
    expect(planned).toHaveAccessibleDescription("Раньше срока закупки — поставьте 28.12.2026 или позже");
    expect(screen.getByText("Заявка не сохранится, пока не исправлено: плановая дата.")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/Кол-во/), { target: { value: "15" } });
    expect(screen.getByRole("button", { name: "Сохранить" })).toBeDisabled();
    fireEvent.change(planned, { target: { value: "2027-01-04" } });
    expect(planned).not.toHaveAttribute("aria-invalid");
    expect(screen.getByRole("button", { name: "Сохранить" })).toBeEnabled();
  });

  it("«Отозвать заявку» asks for a reason, then the request is «Отменено»", async () => {
    const shown: RequestListRow[] = [row];
    const fetchMock = mine(shown, (path, init) => {
      if (path !== "/api/requests/r-1/withdraw" || init?.method !== "POST") return undefined;
      shown[0] = { ...row, version: 2, status: "Отменено", stage: "Отменено", withdraw_reason: "Ошиблась проектом" };
      return json(shown[0]);
    });
    render(<RequestsPage principal={principal} view="mine" />);
    fireEvent.click(await screen.findByText(row.name));
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Отозвать заявку" }));
    const confirm = await screen.findByRole("dialog", { name: "Отозвать заявку" });
    expect(confirm).toHaveTextContent("1,5 м");
    expect(confirm).toHaveTextContent("Отозванную заявку вернуть нельзя — подайте новую.");
    fireEvent.click(within(confirm).getByRole("button", { name: "Отозвать" }));
    expect(within(confirm).getByLabelText(/Причина отзыва/)).toHaveAccessibleDescription("Укажите причину отзыва");
    expect(fetchMock.mock.calls.some(([path]) => String(path).endsWith("/withdraw"))).toBe(false);
    fireEvent.change(within(confirm).getByLabelText(/Причина отзыва/), { target: { value: "Ошиблась проектом" } });
    fireEvent.click(within(confirm).getByRole("button", { name: "Отозвать" }));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/requests/r-1/withdraw",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ version: 1, reason: "Ошиблась проектом" }) })));
    expect(await screen.findByText("Заявка SM-20261221-41 отозвана: статус «Отменено»")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "В закупку" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByText(row.name));
    expect(within(await screen.findByRole("dialog")).getByText(
      "Заявка отозвана: Ошиблась проектом. Отозванную заявку вернуть нельзя — подайте новую.")).toBeInTheDocument();
  });

  it("a handed-over or withdrawn request only shows; someone else's new request too, without «Заявки» on edit", () => {
    const close = vi.fn();
    const first = render(<RequestWindow row={{ ...row, status: "Отменено", stage: "Отменено", withdraw_reason: "Дубль" }} schema={schema} canChange close={close} onChanged={vi.fn()} />);
    expect(screen.getByText("Заявка отозвана: Дубль. Отозванную заявку вернуть нельзя — подайте новую.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Сохранить" })).not.toBeInTheDocument();
    // read only: values as text, dates in Russian, empty fields left out — no greyed-out inputs
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    const fields = within(screen.getByRole("dialog")).getByLabelText("Поля заявки");
    expect(fields).toHaveTextContent("Кол-во1,5 м");
    expect(fields).toHaveTextContent("Плановая дата04.01.2027");
    expect(within(fields).queryByText("Артикул КД")).not.toBeInTheDocument();
    expect(screen.getByText("Отозвана")).toHaveClass("status-chip");
    first.unmount();

    const second = render(<RequestWindow row={row} schema={schema} canChange={false} close={close} onChanged={vi.fn()} />);
    expect(screen.getByText("Исправить или отозвать заявку могут её инициатор и сотрудник с правом правки «Заявок».")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Отозвать заявку" })).not.toBeInTheDocument();
    second.unmount();

    // An older API answer without `version`: nothing to save against — the window only shows.
    render(<RequestWindow row={{ ...row, version: undefined }} schema={null} canChange close={close} onChanged={vi.fn()} />);
    expect(screen.queryByRole("button", { name: "Сохранить" })).not.toBeInTheDocument();
    expect(screen.getByLabelText("Поля заявки")).toHaveTextContent("Кол-во1,5 м");
  });

  it("closing an edited window asks before the changes are lost", async () => {
    const close = vi.fn();
    render(<RequestWindow row={row} schema={schema} canChange close={close} onChanged={vi.fn()} />);
    fireEvent.change(screen.getByLabelText(/Кол-во/), { target: { value: "15" } });
    fireEvent.click(screen.getByRole("button", { name: "Закрыть окно" }));
    const ask = await screen.findByRole("dialog", { name: "Несохранённая заявка" });
    expect(close).not.toHaveBeenCalled();
    fireEvent.click(within(ask).getByRole("button", { name: "Закрыть без сохранения" }));
    expect(close).toHaveBeenCalled();
  });

  it("category ОП sets and locks «Док. качества: Да»", () => {
    render(<RequestWindow row={row} schema={schema} canChange close={vi.fn()} onChanged={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Категория"), { target: { value: "ОП" } });
    expect(screen.getByLabelText(/Док. качества/)).toHaveValue("Да");
    expect(screen.getByLabelText(/Док. качества/)).toBeDisabled();
  });
});

describe("request lists", () => {
  it("one value per cell: ID alone, Тип and Назначение apart, quantity with a comma, unit and warehouse code (RQ-14)", async () => {
    mine([row, { ...row, id: "r-2", legacy_id: "SM-20261221-42", quantity: "0.000001", unit: "шт", delivery_point: RAM, name: "Метка" }]);
    render(<RequestsPage principal={principal} view="mine" />);
    const idCell = (await screen.findByText("SM-20261221-41")).closest("td") as HTMLElement;
    expect(idCell).toHaveTextContent(/^SM-20261221-41$/);
    const nameCell = screen.getByText(row.name).closest("td") as HTMLElement;
    expect(nameCell).toHaveTextContent(new RegExp(`^${row.name}$`));
    expect(screen.getByText("1,5")).toBeInTheDocument();
    expect(screen.getByText("0,000001")).toBeInTheDocument();
    expect(screen.queryByText("1.5 м")).not.toBeInTheDocument();
    for (const title of ["№", "Проект", "Ед.", "Склад", "Приоритет", "Ожид. поставка"]) {
      expect(screen.getByRole("columnheader", { name: title })).toBeInTheDocument();
    }
    expect(screen.queryByRole("columnheader", { name: "Тип" })).not.toBeInTheDocument();
    const codes = within(nameCell.closest("tbody") as HTMLElement);
    expect(codes.getAllByText("ЦАР")[0]).toHaveAttribute("title", CAR_POINT);
    expect(codes.getAllByText("ЖУК").length).toBeGreaterThan(0);
  });

  it("«В закупку» is a plain button in the row, not one that shows only under the mouse; the list says what is left (RQ-13)", async () => {
    mine([row, { ...row, id: "r-3", legacy_id: "SM-3", status: "В работе", stage: "В работе", name: "Кабель" }]);
    render(<RequestsPage principal={principal} view="mine" />);
    const button = await screen.findByRole("button", { name: "В закупку" });
    expect(button).not.toHaveClass("row-action");
    expect(screen.getAllByRole("button", { name: "В закупку" })).toHaveLength(1);
    expect(screen.getByRole("status")).toHaveTextContent(
      "1 заявка не передана в закупку — закупщик увидит их после «В закупку». Щелчок по строке — исправить или отозвать.");
  });

  it("«В закупку» in a row hands the request over without opening its window", async () => {
    const fetchMock = mine([row], (path, init) => (path === "/api/requests/handoff" && init?.method === "POST"
      ? json({ accepted: [row.id] }) : undefined));
    render(<RequestsPage principal={principal} view="mine" />);
    fireEvent.click(await screen.findByRole("button", { name: "В закупку" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/requests/handoff", expect.objectContaining({ method: "POST" })));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("«Из расчёта» names the warehouse as everywhere: «Склад (куда доставить…)» with ЦАР / ЖУК (RQ-19)", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      if (String(input) === "/api/requests/schema") return json(schema);
      throw new Error(`Unexpected request: ${String(input)}`);
    });
    render(<RequestsPage principal={principal} view="create" />);
    fireEvent.click(await screen.findByRole("button", { name: "Из расчёта" }));
    const point = screen.getByLabelText(/Склад \(куда доставить, на всю пачку\)/);
    expect(within(point).getByRole("option", { name: `ЦАР — ${CAR_POINT}` })).toBeInTheDocument();
    expect(within(point).getByRole("option", { name: "Выберите склад" })).toBeInTheDocument();
    expect(screen.getByLabelText(/Срок закупки \(на всю пачку\)/)).toBeInTheDocument();
    expect(screen.queryByText(/выбери|Вставь сюда/)).not.toBeInTheDocument();
  });

  it("quantityText keeps six decimals and Russian digits", () => {
    expect(quantityText("1.500000")).toBe("1,5");
    expect(quantityText("1200")).toBe("1\u202f200");
    expect(quantityText("")).toBe("");
  });

  it("the journal reads an edit and a withdrawal in words", () => {
    expect(auditEventName("requests.request_updated")).toBe("Заявка исправлена");
    expect(auditDetails({ legacy_id: "SM-1", changes: "Кол-во: 1,5 → 15; Склад: ЦАР → ЖУК", fields: { "Кол-во": "1,5 → 15" } },
      "requests.request_updated")).toContain("изменения: Кол-во: 1,5 → 15; Склад: ЦАР → ЖУК");
    expect(auditDetails({ legacy_id: "SM-1", reason: "Ошиблась проектом" }, "requests.request_withdrawn"))
      .toContain("причина: Ошиблась проектом");
  });

  it("one vocabulary: not handed over, the purchase stages and a withdrawal never share a word (L21, copy of production)", () => {
    const state = (status: string, stage: string, extra = {}) => requestStateText({ status, stage, ...extra });
    expect(state("Новый", "Новый")).toBe("Не передана в закупку");
    expect(state("В работе", "Новый")).toBe("В закупке: не начата");
    expect(state("В работе", "Готов к запросу")).toBe("В закупке: готова к запросу");
    expect(state("В работе", "В работе")).toBe("В закупке: в работе");
    expect(state("В работе", "Жду счет / В оплату")).toBe("Ждёт счёта / Ждёт оплаты");
    expect(state("В работе", "В пути")).toBe("В пути");
    expect(state("В работе", "Готово")).toBe("Выполнена");
    expect(state("В работе", "Отменено")).toBe("Отменена");
    expect(state("Отменено", "Отменено")).toBe("Отменена");
    expect(state("Отменено", "Отменено", { withdraw_reason: "Дубль" })).toBe("Отозвана");
    expect(requestStates({ status: "В работе", stage: "Жду счет" })[0].tone).toBe("warning");
    // each chip is named with the words of the rows it covers
    expect(REQUEST_PRESETS.map((item) => item.label)).toEqual(
      ["Ждут переноса", "В закупке", "Ждут счёта", "Ждут оплаты", "Выполнены", "Отменены"]);
    expect(REQUEST_PRESETS.find((item) => item.key === "awaiting_invoice")?.covers).toBe("Ждёт счёта");
  });

  it("priority: overdue says how late, a closed request has none, otherwise the live priority", () => {
    const today = new Date("2026-12-22T00:00:00+01:00");
    const base = { status: "В работе", stage: "Жду счет", priority: "Очень срочно" };
    expect(requestPriority({ ...base, procurement_deadline: "2026-12-10" }, today)).toEqual({ label: "Просрочена на 12 дн.", tone: "danger", days: 12 });
    expect(requestPriority({ ...base, procurement_deadline: "2026-12-22" }, today)).toEqual({ label: "Очень срочно", tone: null, days: 0 });
    expect(requestPriority({ ...base, stage: "Готово", procurement_deadline: "2026-01-01" }, today).label).toBe("—");
    expect(requestPriority({ ...base, status: "Отменено", stage: "Отменено", procurement_deadline: "2026-01-01" }, today).label).toBe("—");
  });

  it("«Заявки» open on «В закупке» when nothing waits, else «Все»; an empty chip offers all (L21)", async () => {
    const counts = { new: 0, in_work: 3, awaiting_invoice: 0, to_pay: 0, done: 0, cancelled: 0 };
    const inWork = { ...row, status: "В работе", stage: "Новый" };
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const path = String(input);
      if (path === "/api/requests/schema") return json(schema);
      const preset = new URL(path, "http://x").searchParams.get("preset");
      const rows = preset === "in_work" || !preset ? [inWork] : [];
      return json({ requests: rows, total: rows.length, all: 3, counts, limit: 100, offset: 0 });
    });
    render(<RequestsPage principal={{ ...principal, permissions: { requests: "edit" } }} />);
    expect(await screen.findByRole("button", { name: "В закупке · 3" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getAllByText("В закупке: не начата").some((element) => element.closest("td"))).toBe(true);
    expect(fetchMock).toHaveBeenCalledWith("/api/requests?preset=in_work&limit=100&offset=0", expect.anything());
    expect(screen.getByRole("button", { name: "В закупке · 3" })).toHaveAttribute("title", expect.stringContaining("не начата"));

    fireEvent.click(screen.getByRole("button", { name: "Ждут переноса · 0" }));
    expect(await screen.findByText("Новых заявок нет — всё передано в закупку.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Показать все 3" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/requests?limit=100&offset=0", expect.anything()));
  });

  it("the window footer: «Отозвать заявку» far left in red, «В закупку» and «Сохранить» on the right; the final «Отозвать» is red", async () => {
    const handOver = vi.fn().mockResolvedValue(undefined);
    const close = vi.fn();
    render(<RequestWindow row={row} schema={schema} canChange close={close} onChanged={vi.fn()} onHandoff={handOver} />);
    const buttons = screen.getAllByRole("button").filter((button) => button.closest(".form-actions"));
    expect(buttons.map((button) => button.textContent)).toEqual(["Отозвать заявку", "В закупку", "Сохранить"]);
    expect(buttons[0]).toHaveClass("danger");
    fireEvent.click(buttons[0]);
    expect(within(await screen.findByRole("dialog", { name: "Отозвать заявку" })).getByRole("button", { name: "Отозвать" }))
      .toHaveClass("primary", "danger");
    fireEvent.click(screen.getByRole("button", { name: "Вернуться к заявке" }));
    fireEvent.click(screen.getByRole("button", { name: "В закупку" }));
    await waitFor(() => expect(handOver).toHaveBeenCalledWith(expect.objectContaining({ id: "r-1" })));
    expect(close).toHaveBeenCalled();
  });

  it("«Статус» and «Приоритет» never wrap — only the name does (rows stay one line on real data)", async () => {
    mine([{ ...row, status: "В работе", stage: "Готов к запросу", procurement_deadline: "2020-01-01" }, row]);
    render(<RequestsPage principal={principal} view="mine" />);
    const ready = (await screen.findAllByText("В закупке: готова к запросу")).find((element) => element.closest("td"));
    const waiting = screen.getAllByText("Не передана в закупку").find((element) => element.closest("td"));
    const late = screen.getAllByText(/^Просрочена на \d+ дн\.$/).find((element) => element.closest("td"));
    for (const cell of [ready, waiting, late]) expect(cell).toHaveStyle({ whiteSpace: "nowrap" });
    expect(late).toHaveClass("tone-danger");
    expect(screen.getAllByText(row.name)[0]).not.toHaveStyle({ whiteSpace: "nowrap" });
  });

  it("days late come from the server's Moscow day: 23:30 in Berlin the day after the deadline is already 2 days", () => {
    const berlinEvening = new Date("2026-10-21T23:30:00+02:00"); // what this computer's clock says
    const late = { status: "В работе", stage: "Жду счет", priority: "Очень срочно", procurement_deadline: "2026-10-20" };
    expect(requestPriority({ ...late, overdue_days: 2 }, berlinEvening).label).toBe("Просрочена на 2 дн.");
    expect(requestPriority({ ...late, overdue_days: 0 }, berlinEvening).label).toBe("Очень срочно"); // server: not late
    expect(requestPriority(late, berlinEvening).label).toBe("Просрочена на 1 дн."); // only an older answer: own clock
  });

  it("«Приоритет» filters by kind and sorts by days late, then urgency, closed last", async () => {
    const rows: RequestListRow[] = [
      { ...row, id: "a", legacy_id: "A", status: "В работе", stage: "Жду счет", overdue_days: 9, name: "Девять" },
      { ...row, id: "b", legacy_id: "B", status: "В работе", stage: "Жду счет", overdue_days: 29, name: "Двадцать девять" },
      { ...row, id: "c", legacy_id: "C", status: "В работе", stage: "Новый", overdue_days: 0, priority: "Не срочно", name: "Не срочно" },
      { ...row, id: "d", legacy_id: "D", status: "В работе", stage: "Готово", overdue_days: null, name: "Готово" },
      { ...row, id: "e", legacy_id: "E", status: "В работе", stage: "Новый", overdue_days: 0, priority: "Срочно", name: "Срочно" },
    ];
    expect(rows.map((item) => requestPriorityGroup(item))).toEqual(["Просрочена", "Просрочена", "Не срочно", "—", "Срочно"]);
    mine(rows);
    render(<RequestsPage principal={principal} view="mine" />);
    await screen.findByText("Девять");
    fireEvent.click(screen.getByRole("button", { name: /^Фильтры/ }));
    const filter = screen.getByRole("combobox", { name: "Фильтр: Приоритет" });
    const options = within(filter).getAllByRole("option").map((option) => option.textContent);
    expect(options).toEqual(expect.arrayContaining(["Просрочена", "Срочно", "Не срочно", "—"]));
    expect(options.some((option) => /дн\./.test(option ?? ""))).toBe(false);
    fireEvent.click(within(screen.getByRole("columnheader", { name: /Приоритет/ })).getByRole("button"));
    const order = () => screen.getAllByRole("row").slice(1).map((tr) => tr.querySelectorAll("td")[0]?.textContent);
    await waitFor(() => expect(order()).toEqual(["B", "A", "E", "C", "D"]));
    expect(requestPrioritySort(rows[1])).toBeLessThan(requestPrioritySort(rows[0]) as number);
  });

  it("«В закупку» from the window sends the version it shows; a changed request answers with the 409 flow", async () => {
    const fetchMock = mine([row], (path, init) => (path === "/api/requests/handoff" && init?.method === "POST"
      ? json({ detail: "Заявку SM-20261221-41 уже изменили (статус «Новый») — обновите её" }, 409) : undefined));
    render(<RequestsPage principal={principal} view="mine" />);
    fireEvent.click(await screen.findByText(row.name));
    const window = await screen.findByRole("dialog");
    fireEvent.click(within(window).getByRole("button", { name: "В закупку" }));
    expect(await within(window).findByText(/Заявку изменили, пока вы правили/)).toBeInTheDocument();
    const call = fetchMock.mock.calls.find(([path]) => path === "/api/requests/handoff");
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({ request_ids: ["r-1"], retransfer: false, versions: { "r-1": 1 } });
  });

  it("handed over meanwhile: the typed input stays in view, read only, marked «не сохранено»", async () => {
    const handed = { ...row, version: 2, status: "В работе", stage: "Новый", buyer: "Петров Сергей" };
    mine([row], (path, init) => {
      if (path === "/api/requests/r-1" && init?.method === "PUT") return json({ detail: "Заявку уже изменили" }, 409);
      if (path === "/api/requests/r-1") return json(handed);
      return undefined;
    });
    render(<RequestsPage principal={principal} view="mine" />);
    fireEvent.click(await screen.findByText(row.name));
    const window = await screen.findByRole("dialog");
    fireEvent.change(within(window).getByLabelText(/Кол-во/), { target: { value: "15" } });
    fireEvent.click(within(window).getByRole("button", { name: "Сохранить" }));
    fireEvent.click(await within(window).findByRole("button", { name: "Обновить и оставить мой ввод" }));

    expect(await within(window).findByText("Заявка уже в закупке — ваш ввод не сохранён. Напишите закупщику: Петров Сергей."))
      .toBeInTheDocument();
    const kept = within(window).getByLabelText("Ваш ввод — не сохранён");
    expect(kept).toHaveTextContent("Кол-во — не сохранено15");
    expect(within(window).queryByRole("button", { name: "Сохранить" })).not.toBeInTheDocument();
    expect(within(window).queryByRole("textbox")).not.toBeInTheDocument();
  });
});
