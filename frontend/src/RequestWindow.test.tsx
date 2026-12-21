import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RequestsPage } from "./RequestsPage";
import { RequestWindow, quantityText } from "./RequestWindow";
import type { Principal, RequestSchema } from "./api";
import type { RequestListRow } from "./requestsApi";

/* RQ-10 / RQ-13 / RQ-14 / RQ-19 (walk 21.12.2026): the request window and the lists that open it. */

const MSK = "г. Москва, ул. 6-я Радиальная, д. 17";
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
  delivery_points: [MSK, RAM],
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
  delivery_point: MSK,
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

afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); });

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

  it("a window opened on an older version shows the server's refusal and stays open", async () => {
    mine([row], (path, init) => (path === "/api/requests/r-1" && init?.method === "PUT"
      ? json({ detail: "Заявку SM-20261221-41 уже изменили (статус «В работе») — закройте окно и откройте её снова" }, 409)
      : undefined));
    render(<RequestsPage principal={principal} view="mine" />);
    fireEvent.click(await screen.findByText(row.name));
    const window = await screen.findByRole("dialog");
    fireEvent.change(within(window).getByLabelText(/Кол-во/), { target: { value: "15" } });
    fireEvent.click(within(window).getByRole("button", { name: "Сохранить" }));
    expect(await within(window).findByRole("alert")).toHaveTextContent("уже изменили");
    expect(screen.getByRole("dialog", { name: "Заявка SM-20261221-41" })).toBeInTheDocument();
  });

  it("refuses an obviously wrong quantity and a planned date before the deadline before asking the server", async () => {
    const fetchMock = mine([row]);
    render(<RequestsPage principal={principal} view="mine" />);
    fireEvent.click(await screen.findByText(row.name));
    const window = await screen.findByRole("dialog");
    fireEvent.change(within(window).getByLabelText(/Кол-во/), { target: { value: "0" } });
    fireEvent.click(within(window).getByRole("button", { name: "Сохранить" }));
    expect(await within(window).findByRole("alert")).toHaveTextContent("Кол-во — число больше нуля");
    fireEvent.change(within(window).getByLabelText(/Кол-во/), { target: { value: "2" } });
    fireEvent.change(within(window).getByLabelText(/План. дата/), { target: { value: "2026-12-01" } });
    fireEvent.click(within(window).getByRole("button", { name: "Сохранить" }));
    expect(await within(window).findByRole("alert")).toHaveTextContent("План. дата не может быть раньше срока закупки");
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === "PUT")).toBe(false);
  });

  it("«Отозвать заявку» asks first, then the request is «Отменено»", async () => {
    const fetchMock = mine([row], (path, init) => (path === "/api/requests/r-1/withdraw" && init?.method === "POST"
      ? json({ ...row, version: 2, status: "Отменено", stage: "Отменено" }) : undefined));
    render(<RequestsPage principal={principal} view="mine" />);
    fireEvent.click(await screen.findByText(row.name));
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Отозвать заявку" }));
    const confirm = await screen.findByRole("dialog", { name: "Отозвать заявку" });
    expect(confirm).toHaveTextContent("1,5 м");
    fireEvent.click(within(confirm).getByRole("button", { name: "Отозвать" }));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/requests/r-1/withdraw",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ version: 1 }) })));
    expect(await screen.findByText("Заявка SM-20261221-41 отозвана: статус «Отменено»")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "В закупку" })).not.toBeInTheDocument();
  });

  it("a handed-over or withdrawn request only shows; someone else's new request too, without «Заявки» on edit", () => {
    const close = vi.fn();
    const { rerender } = render(<RequestWindow row={{ ...row, status: "Отменено", stage: "Отменено" }} schema={schema} canChange close={close} onChanged={vi.fn()} />);
    expect(screen.getByText("Заявка отозвана — в закупку она не уйдёт.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Сохранить" })).not.toBeInTheDocument();
    expect(screen.getByLabelText("Кол-во")).toBeDisabled();

    rerender(<RequestWindow row={row} schema={schema} canChange={false} close={close} onChanged={vi.fn()} />);
    expect(screen.getByText("Исправить или отозвать заявку может её инициатор.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Отозвать заявку" })).not.toBeInTheDocument();

    // An older API answer without `version`: nothing to save against — the window only shows.
    rerender(<RequestWindow row={{ ...row, version: undefined }} schema={null} canChange close={close} onChanged={vi.fn()} />);
    expect(screen.queryByRole("button", { name: "Сохранить" })).not.toBeInTheDocument();
    expect(screen.getByLabelText("Ед. изм.")).toHaveValue("м");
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
    for (const title of ["Ед.", "Склад", "Срок закупки", "Закупщик", "Ожид. дата"]) {
      expect(screen.getByRole("columnheader", { name: title })).toBeInTheDocument();
    }
    expect(screen.queryByRole("columnheader", { name: "Тип" })).not.toBeInTheDocument();
    const codes = within(nameCell.closest("tbody") as HTMLElement);
    expect(codes.getAllByText("ЦАР")[0]).toHaveAttribute("title", MSK);
    expect(codes.getAllByText("ЖУК").length).toBeGreaterThan(0);
  });

  it("«В закупку» is a plain button in the row, not one that shows only under the mouse; the list says what is left (RQ-13)", async () => {
    mine([row, { ...row, id: "r-3", legacy_id: "SM-3", status: "В работе", stage: "В работе", name: "Кабель" }]);
    render(<RequestsPage principal={principal} view="mine" />);
    const button = await screen.findByRole("button", { name: "В закупку" });
    expect(button).not.toHaveClass("row-action");
    expect(screen.getAllByRole("button", { name: "В закупку" })).toHaveLength(1);
    expect(screen.getByRole("status")).toHaveTextContent("1 новая заявка ещё не в закупке — закупщик увидит их после «В закупку».");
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
    expect(within(point).getByRole("option", { name: `ЦАР — ${MSK}` })).toBeInTheDocument();
    expect(within(point).getByRole("option", { name: "Выберите склад" })).toBeInTheDocument();
    expect(screen.getByLabelText(/Срок закупки \(на всю пачку\)/)).toBeInTheDocument();
    expect(screen.queryByText(/выбери|Вставь сюда/)).not.toBeInTheDocument();
  });

  it("quantityText keeps six decimals and Russian digits", () => {
    expect(quantityText("1.500000")).toBe("1,5");
    expect(quantityText("1200")).toBe("1\u202f200");
    expect(quantityText("")).toBe("");
  });
});
