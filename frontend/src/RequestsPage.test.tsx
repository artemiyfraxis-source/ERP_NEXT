import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RequestsPage } from "./RequestsPage";
import type { Principal, RequestRow, RequestSchema } from "./api";
import type { RequestListRow } from "./requestsApi";

const principal: Principal = {
  user: {
    id: "10000000-0000-0000-0000-000000000001",
    email: "buyer@example.test",
    name: "Закупщик",
    department: "Закупки",
  },
  roles: ["tech_lead"],
  access_level: "tech_lead",
  permissions: { newrequest: "edit", myrequests: "edit", requests: "edit", procurement: "edit" },
};

const schema: RequestSchema = {
  required: ["purpose", "delivery_point", "name"],
  purposes: ["RND"],
  delivery_points: ["Москва"],
  units: ["шт"],
  categories: ["Общепром", "ИП", "ОП"],
};

const row: RequestRow = {
  id: "20000000-0000-0000-0000-000000000001",
  legacy_id: "REQ-1",
  designation: "D-1",
  status: "Новый",
  stage: "Новый",
  created_at: "2026-09-16T10:00:00",
  initiator: "Закупщик",
  department: "Закупки",
  purpose: "RND",
  project_reference: null,
  delivery_point: "Москва",
  name: "Разъём",
  item_type: "Комплектующие",
  category: "Общепром",
  quantity: "1",
  unit: "шт",
  priority: "Обычный",
  planned_date: "2026-09-30",
};

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/* RQ-09: «Заявки» are a server page with chip counts over every request. */
const counts = { new: 0, in_work: 0, awaiting_invoice: 0, to_pay: 0, done: 0, cancelled: 0 };
function page(requests: RequestListRow[], extra: Record<string, unknown> = {}) {
  return json({ requests, total: requests.length, all: requests.length, counts: { ...counts, new: requests.length }, limit: 100, offset: 0, ...extra });
}
const isList = (path: string) => path.startsWith("/api/requests?");

afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); }); // выбранный чип таблицы запоминается

describe("RequestsPage", () => {
  it("ends a hung read of «Мои заявки» with the message and a working «Повторить» (U01)", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let answer = false;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const path = String(input);
      if (path.startsWith("/api/requests/mine")) {
        return answer ? json({ requests: [row], total: 1 }) : new Promise<Response>(() => undefined);
      }
      throw new Error(`Unexpected request: ${path}`);
    });
    try {
      render(<RequestsPage principal={principal} view="mine" />);
      expect(await screen.findByText("Загружаю…")).toBeInTheDocument();
      await act(async () => { await vi.advanceTimersByTimeAsync(20_000); });
      expect(await screen.findByRole("alert")).toHaveTextContent("ERP не ответила за 20 с");
      expect(screen.queryByText("Загружаю…")).not.toBeInTheDocument();
      const retry = screen.getByRole("button", { name: "Повторить" });
      expect(retry).toBeEnabled();
      answer = true;
      fireEvent.click(retry);
      expect(await screen.findByText("REQ-1")).toBeInTheDocument();
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("hands a new request to procurement", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const path = String(input);
      if (path === "/api/requests/schema") return json(schema);
      if (isList(path)) return page([row]);
      if (path === "/api/requests/handoff" && init?.method === "POST") {
        return json({ accepted: [row.id] });
      }
      throw new Error(`Unexpected request: ${path}`);
    });

    render(<RequestsPage principal={principal} />);
    fireEvent.click(await screen.findByRole("button", { name: "В закупку" }));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/requests/handoff",
      expect.objectContaining({ method: "POST" }),
    ));
    expect(await screen.findByText("Заявка передана в закупку: строка в блоке «В работе» на странице «Закупка»")).toBeInTheDocument();
  });

  it("re-transfers only the uncovered quantity, naming the stage and quantity in the confirmation (RQ-03)", async () => {
    const inWork = {
      ...row, status: "В работе", stage: "Отменено", quantity: "200", unit: "м",
      retransfer_quantity: "200", procurement_lines: "«Отменено» 200 м",
    };
    const bought = { ...row, id: "bought", legacy_id: "REQ-2", status: "В работе", stage: "Готово", retransfer_quantity: null, retransfer_reason: "уже в закупке" };
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const path = String(input);
      if (path === "/api/requests/schema") return json(schema);
      if (isList(path)) return page([inWork, bought]);
      if (path === "/api/requests/handoff" && init?.method === "POST") {
        return json({ accepted: [row.id] });
      }
      throw new Error(`Unexpected request: ${path}`);
    });
    const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);

    render(<RequestsPage principal={principal} />);
    expect(screen.queryByRole("button", { name: "В закупку" })).not.toBeInTheDocument();
    await screen.findByText("REQ-2");
    expect(screen.getAllByRole("button", { name: "Повторно в закупку" })).toHaveLength(1); // not on the bought one
    const button = screen.getByRole("button", { name: "Повторно в закупку" });
    fireEvent.click(button);
    expect(fetchMock).not.toHaveBeenCalledWith("/api/requests/handoff", expect.anything());
    fireEvent.click(button);

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/requests/handoff",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ request_ids: [row.id], retransfer: true, replace_failed: false }) }),
    ));
    expect(confirm).toHaveBeenCalledTimes(2);
    expect(confirm.mock.calls[0][0]).toContain("Сейчас в закупке: «Отменено» 200 м.");
    expect(confirm.mock.calls[0][0]).toContain("Новой строкой уйдёт: 200 м.");
    expect(await screen.findByText("Повторно в закупку ушло 200 м: в закупке новая строка")).toBeInTheDocument();
  });

  it("a repeat over a failed earlier transfer says so and confirms closing it (RQ-03)", async () => {
    const failed = {
      ...row, status: "В работе", stage: "В работе", quantity: "5", unit: "шт", retransfer_quantity: "5",
      procurement_lines: null, retransfer_failed: "прежняя передача от 21.12 12:40 не дошла до закупки (ошибка фонового задания) — при повторе она будет закрыта",
    };
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const path = String(input);
      if (path === "/api/requests/schema") return json(schema);
      if (isList(path)) return page([failed]);
      if (path === "/api/requests/handoff" && init?.method === "POST") return json({ accepted: [row.id] });
      throw new Error(`Unexpected request: ${path}`);
    });
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);

    render(<RequestsPage principal={principal} />);
    fireEvent.click(await screen.findByRole("button", { name: "Повторно в закупку" }));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/requests/handoff", expect.objectContaining({
      body: JSON.stringify({ request_ids: [row.id], retransfer: true, replace_failed: true }),
    })));
    expect(confirm.mock.calls[0][0]).toContain("Внимание: прежняя передача от 21.12 12:40 не дошла до закупки");
    expect(confirm.mock.calls[0][0]).toContain("Сейчас в закупке: строк нет.");
  });

  it("shows the server's chip counts over every request and asks the server for the chosen chip (RQ-09)", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const path = String(input);
      if (path === "/api/requests/schema") return json(schema);
      return page([row], {
        total: 412, all: 2140,
        counts: { new: 412, in_work: 300, awaiting_invoice: 301, to_pay: 300, done: 300, cancelled: 300 },
      });
    });

    render(<RequestsPage principal={principal} />);
    expect(await screen.findByRole("button", { name: "Ждут переноса · 412" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Все · 2140" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Ждут счёта · 301" })).toBeInTheDocument();
    expect(screen.getAllByText("Показано 1 из 412").length).toBeGreaterThan(0);
    expect(fetchMock).toHaveBeenCalledWith("/api/requests?preset=new&limit=100&offset=0", expect.anything());
    fireEvent.click(screen.getByRole("button", { name: "Выполнены · 300" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/requests?preset=done&limit=100&offset=0", expect.anything()));
    expect(screen.getByRole("button", { name: "Показать ещё" })).toBeInTheDocument();
  });

  it("an answer without the totals (older API, cached answer) does not crash: the chips count the rows at hand", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const path = String(input);
      if (path === "/api/requests/schema") return json(schema);
      return json({ requests: [row, { ...row, id: "w", legacy_id: "REQ-2", status: "В работе", stage: "Жду счет" }] });
    });

    render(<RequestsPage principal={principal} />);
    expect(await screen.findByText("REQ-2")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Все · 2" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Ждут переноса · 1" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Ждут счёта · 1" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Показать ещё" })).not.toBeInTheDocument();
  });

  it("a failed load of «Мои заявки» shows the error, not «Ваших заявок пока нет» and a zero (RQ-11)", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ detail: "Сервер недоступен" }, 500));

    render(<RequestsPage principal={principal} view="mine" />);
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.queryByText("Ваших заявок пока нет.")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Оформить первую заявку" })).not.toBeInTheDocument();
    expect(screen.getByText("—")).toBeInTheDocument();
  });

  it("«Мои заявки» show the priority; the deadline it follows is in the window (RQ-08, L21)", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({
      requests: [{ ...row, priority: "Очень срочно", procurement_deadline: "2999-12-21" }], total: 1,
    }));

    render(<RequestsPage principal={principal} view="mine" />);
    expect((await screen.findAllByText("Очень срочно")).length).toBeGreaterThan(0);
    expect(screen.getByRole("columnheader", { name: /Приоритет/ })).toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: /^Срок/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByText("Разъём"));
    expect(within(await screen.findByRole("dialog")).getByText("21.12.2999")).toBeInTheDocument();
  });

  it("keeps view-only users read-only and hides the hand-off to procurement", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      if (String(input) === "/api/requests/schema") return json(schema);
      return page([row]);
    });

    render(
      <RequestsPage
        principal={{
          ...principal,
          roles: ["operator"],
          access_level: "operator",
          permissions: { requests: "view", procurement: "view" },
        }}
      />,
    );

    expect(await screen.findByText("Все заявки")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Оформить" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "В закупку" })).not.toBeInTheDocument();
  });

  it("offers «В закупку» by the edit grant on procurement, whatever the level is called", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      if (String(input) === "/api/requests/schema") return json(schema);
      return page([row]);
    });

    render(<RequestsPage principal={{ ...principal, roles: ["operator"], access_level: "operator", permissions: { requests: "view", procurement: "edit" } }} />);

    expect(await screen.findByRole("button", { name: "В закупку" })).toBeInTheDocument();
  });

  it("«В закупку» is everyone's (owner 23.10): «Заявки» on edit hands any new request, «Повторно» stays the buyer's", async () => {
    const inWork = { ...row, id: "in-work", legacy_id: "REQ-2", status: "В работе" };
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      if (String(input) === "/api/requests/schema") return json(schema);
      return page([row, { ...inWork, retransfer_quantity: "1" }]);
    });

    render(<RequestsPage principal={{ ...principal, roles: ["commercial"], access_level: "operator", permissions: { requests: "edit", procurement: "view" } }} />);

    expect(await screen.findByRole("button", { name: "В закупку" })).toBeInTheDocument();
    expect(screen.getByText("REQ-2")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Повторно в закупку" })).not.toBeInTheDocument();
  });

  it("«Мои заявки»: one's own new request goes to procurement from the row", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const path = String(input);
      if (path === "/api/requests/schema") return json(schema);
      if (path.startsWith("/api/requests/mine")) return json({ requests: [row], total: 1, limit: 50, offset: 0 });
      if (path === "/api/requests/handoff" && init?.method === "POST") return json({ accepted: [row.id] });
      throw new Error(`Unexpected request: ${path}`);
    });

    render(<RequestsPage principal={{ ...principal, roles: ["employee"], access_level: "operator", permissions: { myrequests: "view", newrequest: "edit" } }} view="mine" />);
    fireEvent.click(await screen.findByRole("button", { name: "В закупку" }));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/requests/handoff",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ request_ids: [row.id], retransfer: false }) }),
    ));
  });

  it("RQ-MINE: «Мои заявки» loads the server-side mine endpoint, not the shared list, and shows the stage", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const path = String(input);
      if (path.startsWith("/api/requests/mine")) {
        return json({ requests: [{ ...row, status: "В работе", stage: "Жду счет" }], total: 1, limit: 50, offset: 0 });
      }
      throw new Error(`Unexpected request: ${path}`);
    });

    render(<RequestsPage principal={principal} view="mine" />);

    expect(await screen.findByText("REQ-1")).toBeInTheDocument();
    expect(screen.getAllByText("Ждёт счёта").find((element) => element.closest("td"))).toHaveClass("tone-warn"); // L21: one vocabulary, not the server's «Жду счет»
    expect(screen.getByRole("heading", { name: "Мои заявки", level: 1 })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Оформить" })).not.toBeInTheDocument();
    // Server-side filter by actor id: the shared /api/requests list is never fetched for this view.
    expect(fetchMock.mock.calls.some(([input]) => String(input) === "/api/requests")).toBe(false);
    expect(fetchMock).toHaveBeenCalledWith("/api/requests/mine?limit=50&offset=0", expect.anything());
  });

  it("СН-6: пустые «Мои заявки» предлагают «Оформить заявку» и ведут в раздел", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const path = String(input);
      if (path.startsWith("/api/requests/mine")) return json({ requests: [], total: 0, limit: 50, offset: 0 });
      throw new Error(`Unexpected request: ${path}`);
    });
    const popped = vi.fn();
    window.addEventListener("popstate", popped);

    render(<RequestsPage principal={{ ...principal, permissions: { ...principal.permissions, newrequest: "edit" } }} view="mine" />);
    fireEvent.click(await screen.findByRole("button", { name: "Оформить первую заявку" }));

    expect(new URL(window.location.href).searchParams.get("section")).toBe("newrequest");
    expect(popped).toHaveBeenCalled();
    window.removeEventListener("popstate", popped);
  });

  it("RQ-MINE: «Показать ещё» loads the next page and appends it", async () => {
    const firstPage = { ...row };
    const secondPage = { ...row, id: "second", legacy_id: "REQ-2" };
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const path = String(input);
      if (path === "/api/requests/mine?limit=50&offset=0") {
        return json({ requests: [firstPage], total: 2, limit: 50, offset: 0 });
      }
      if (path === "/api/requests/mine?limit=50&offset=1") {
        return json({ requests: [secondPage], total: 2, limit: 50, offset: 1 });
      }
      throw new Error(`Unexpected request: ${path}`);
    });

    render(<RequestsPage principal={principal} view="mine" />);
    expect(await screen.findByText("REQ-1")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Показать ещё" }));

    expect(await screen.findByText("REQ-2")).toBeInTheDocument();
    expect(screen.getByText("REQ-1")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Показать ещё" })).not.toBeInTheDocument();
  });

  it("NAV-1: «Оформить заявку» shows the form without the request table", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const path = String(input);
      if (path === "/api/requests/schema") return json(schema);
      if (isList(path)) return page([row]);
      throw new Error(`Unexpected request: ${path}`);
    });

    // NAV-SECTIONS: `newrequest` alone opens the form; the shared list (`requests`) is not even asked for.
    render(<RequestsPage principal={{ ...principal, roles: ["operator"], access_level: "operator", permissions: { newrequest: "edit" } }} view="create" />);

    expect(await screen.findByRole("button", { name: "Оформить" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Оформить заявку", level: 1 })).toBeInTheDocument();
    expect(screen.queryByText("REQ-1")).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([input]) => isList(String(input)))).toBe(false);
  });

  it("NAV-SECTIONS: «Заявки» is the list only — a request is made in «Оформить заявку»", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const path = String(input);
      if (path === "/api/requests/schema") return json(schema);
      if (isList(path)) return page([row]);
      throw new Error(`Unexpected request: ${path}`);
    });

    render(<RequestsPage principal={{ ...principal, roles: ["tech_lead"], access_level: "tech_lead", permissions: { requests: "edit" } }} />);

    expect(await screen.findByText("Все заявки")).toBeInTheDocument();
    expect(screen.queryByText("Новая заявка")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Оформить" })).not.toBeInTheDocument();
  });

  it("RQ-IMPORT-UI: «Вставить из Excel» reports unrecognized headers instead of silently dropping them", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      if (String(input) === "/api/requests/schema") return json(schema);
      if (isList(String(input))) return page([]);
      throw new Error(`Unexpected request: ${String(input)}`);
    });

    render(<RequestsPage principal={principal} view="create" />);
    await screen.findByRole("button", { name: "Оформить" });
    fireEvent.click(screen.getByRole("button", { name: "Вставить из Excel" }));
    fireEvent.change(screen.getByPlaceholderText(/Вставьте сюда диапазон из Excel/), {
      target: { value: "Наименование\tЦвет\nРазъём\tкрасный" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Распознать" }));

    expect(await screen.findByText(/Не распознаны \(пропущены\): Цвет/)).toBeInTheDocument();
  });

  it("RQ-IMPORT-UI: «Из расчёта» reads the calculation by its Google link and creates the selected positions", async () => {
    const preview = {
      project: "591К.3",
      items: [
        {
          item_type: "Разъём",
          name: "DB-9M",
          quantity: "4",
          price: null,
          price_with_vat: null,
          link: null,
          country: null,
          unit: "шт",
          quality_document: "",
          planned_date: null,
        },
      ],
    };
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const path = String(input);
      if (path === "/api/requests/schema") return json(schema);
      if (isList(path)) return page([]);
      if (path === "/api/requests/import/calc" && init?.method === "POST") {
        return json({ ...preview, warnings: ["Проект «591К.3» не найден в реестре открытых проектов — импорт не заблокирован (переходный период)"] });
      }
      if (path === "/api/requests/import" && init?.method === "POST") {
        return json({ requests: [row], warnings: [] }, 201);
      }
      throw new Error(`Unexpected request: ${path}`);
    });

    render(<RequestsPage principal={principal} view="create" />);
    await screen.findByRole("button", { name: "Оформить" });
    fireEvent.click(screen.getByRole("button", { name: "Из расчёта" }));

    fireEvent.click(screen.getByRole("button", { name: "Загрузить" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Вставьте ссылку на расчёт");
    fireEvent.change(screen.getByLabelText("Ссылка на расчёт"), {
      target: { value: "https://docs.google.com/spreadsheets/d/1AbC/edit" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Загрузить" }));

    expect(await screen.findByDisplayValue("DB-9M")).toBeInTheDocument();
    const [, loadInit] = fetchMock.mock.calls.find(([reqInput]) => String(reqInput) === "/api/requests/import/calc")!;
    expect(JSON.parse(String(loadInit?.body))).toEqual({ url: "https://docs.google.com/spreadsheets/d/1AbC/edit" });
    expect(screen.getByText(/не найден в реестре открытых проектов/)).toBeInTheDocument();
    expect(screen.getByLabelText("Ед., строка 1")).toHaveValue("шт");
    expect(screen.getByLabelText("Док. качества, строка 1")).toHaveValue("Нет");
    fireEvent.change(screen.getByLabelText("Категория, строка 1"), { target: { value: "ОП" } });
    expect(screen.getByLabelText("Док. качества, строка 1")).toHaveValue("Да");
    expect(screen.getByLabelText("Док. качества, строка 1")).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Ед., строка 1"), { target: { value: "компл" } });
    fireEvent.change(screen.getByLabelText("Срок закупки (на всю пачку) *"), { target: { value: "2026-10-01" } });
    fireEvent.change(screen.getByLabelText(/Склад \(куда доставить, на всю пачку\)/), { target: { value: "Москва" } });
    fireEvent.change(screen.getByLabelText(/План. дата — всем/), { target: { value: "2026-10-20" } });
    fireEvent.click(screen.getByRole("button", { name: "Оформить 1 позицию" }));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/requests/import",
      expect.objectContaining({ method: "POST" }),
    ));
    const [, init] = fetchMock.mock.calls.find(([reqInput]) => String(reqInput) === "/api/requests/import")!;
    const body = JSON.parse(String(init?.body));
    // RQ-07: a customer project's calculation buys for «Коммерческий проект» (the purpose select is fixed to it).
    expect(body).toMatchObject({ project: "591К.3", purpose: "Коммерческий проект", delivery_point: "Москва", procurement_deadline: "2026-10-01" });
    expect(body.items[0]).toMatchObject({ name: "DB-9M", unit: "компл", category: "ОП", quality_document: "Да", planned_date: "2026-10-20" });
    expect(await screen.findByText(/Создано заявок из расчёта: 1/)).toBeInTheDocument();
  });

  it("opens «Из расчёта» from the project card with the link and project number filled in", async () => {
    window.history.replaceState({}, "", "/?section=newrequest&calc_url=https%3A%2F%2Fdocs.google.com%2Fspreadsheets%2Fd%2F1AbC%2Fedit&calc_project=708%D0%9A.4");
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const path = String(input);
      if (path === "/api/requests/schema") return json(schema);
      if (path === "/api/requests/import/calc" && init?.method === "POST") {
        return json({ project: "", items: [{ item_type: "Разъём", name: "DB-9M", quantity: "4", price: null, price_with_vat: null,
          link: null, country: null, unit: "шт", quality_document: "", planned_date: null }] });
      }
      throw new Error(`Unexpected request: ${path}`);
    });

    render(<RequestsPage principal={principal} view="create" />);

    expect(await screen.findByDisplayValue("DB-9M")).toBeInTheDocument();
    expect(screen.getByLabelText("Ссылка на расчёт")).toHaveValue("https://docs.google.com/spreadsheets/d/1AbC/edit");
    const [, loadInit] = fetchMock.mock.calls.find(([reqInput]) => String(reqInput) === "/api/requests/import/calc")!;
    expect(JSON.parse(String(loadInit?.body))).toEqual({ url: "https://docs.google.com/spreadsheets/d/1AbC/edit" });
    expect(screen.getByText("708К.4")).toBeInTheDocument();
    expect(window.location.search).toBe("?section=newrequest");
    window.history.replaceState({}, "", "/");
  });

  it("«Из расчёта» fallback: the pasted ЗКП range still goes through /import/parse", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const path = String(input);
      if (path === "/api/requests/schema") return json(schema);
      if (path === "/api/requests/import/parse" && init?.method === "POST") {
        return json({ project: "", items: [{ item_type: "Кабель", name: "МГТФ", quantity: "2", price: null, price_with_vat: null, link: null, country: null, unit: "м", quality_document: "", planned_date: null }] });
      }
      throw new Error(`Unexpected request: ${path}`);
    });

    render(<RequestsPage principal={principal} view="create" />);
    await screen.findByRole("button", { name: "Оформить" });
    fireEvent.click(screen.getByRole("button", { name: "Из расчёта" }));
    fireEvent.change(screen.getByLabelText("Проект"), { target: { value: "614К.1" } });
    fireEvent.change(screen.getByPlaceholderText(/Вставьте сюда диапазон листа ЗКП/), {
      target: { value: "Тип\tОбозначение\tНа проект\tБез НДС\nКабель\tМГТФ\t2\t10" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Распознать" }));

    expect(await screen.findByDisplayValue("МГТФ")).toBeInTheDocument();
    const [, init] = fetchMock.mock.calls.find(([reqInput]) => String(reqInput) === "/api/requests/import/parse")!;
    expect(JSON.parse(String(init?.body)).grid[1]).toEqual(["Кабель", "МГТФ", "2", "10"]);
    expect(JSON.parse(String(init?.body)).project).toBe("614К.1"); // RQ-07: the fallback names its project
  });

  it("«Из расчёта»: a calculation of printed marks only says what was left out next to «Позиций не найдено»", async () => {
    const note = "расходник маркиратора — в заявку не идёт: 1 строка (Маркировка кабеля)";
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const path = String(input);
      if (path === "/api/requests/schema") return json(schema);
      if (path === "/api/requests/import/parse") return json({ project: "", items: [], warnings: [note] });
      if (isList(path)) return page([]);
      throw new Error(`Unexpected request: ${path}`);
    });
    render(<RequestsPage principal={principal} view="create" />);
    await screen.findByRole("button", { name: "Оформить" });
    fireEvent.click(screen.getByRole("button", { name: "Из расчёта" }));
    fireEvent.change(screen.getByPlaceholderText(/Вставьте сюда диапазон листа ЗКП/), {
      target: { value: "Тип\tОбозначение\tНа проект\tБез НДС\nДр\tМаркировка кабеля\t2\t10" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Распознать" }));
    expect(await screen.findByText("Позиций не найдено")).toBeInTheDocument();
    expect(screen.getByText(`Предупреждение: ${note}`)).toBeInTheDocument();
  });

  it("«Из расчёта»: an empty план. дата is marked in its cell and «1 200,50» goes as a number (RQ-05/RQ-06)", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const path = String(input);
      if (path === "/api/requests/schema") return json(schema);
      if (path === "/api/requests/import/parse") {
        return json({ project: "", items: [{ item_type: "Кабель", name: "МГТФ", quantity: "2", price: "1 200,50", price_with_vat: "1 440,60", link: null, country: null, unit: "м", quality_document: "", planned_date: null }] });
      }
      if (path === "/api/requests/import" && init?.method === "POST") return json({ requests: [row], warnings: [] }, 201);
      if (isList(path)) return page([]);
      throw new Error(`Unexpected request: ${path}`);
    });

    render(<RequestsPage principal={principal} view="create" />);
    await screen.findByRole("button", { name: "Оформить" });
    fireEvent.click(screen.getByRole("button", { name: "Из расчёта" }));
    fireEvent.change(screen.getByPlaceholderText(/Вставьте сюда диапазон листа ЗКП/), {
      target: { value: "Тип\tОбозначение\tНа проект\tБез НДС\nКабель\tМГТФ\t2\t10" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Распознать" }));
    await screen.findByDisplayValue("МГТФ");
    fireEvent.change(screen.getByLabelText(/Склад \(куда доставить, на всю пачку\)/), { target: { value: "Москва" } });
    fireEvent.click(screen.getByRole("button", { name: "Оформить 1 позицию" }));

    await waitFor(() => expect(screen.getByLabelText(/План. дата, строка 1/)).toHaveAttribute("title", "Укажите план. дату"));
    expect(fetchMock.mock.calls.some(([input]) => String(input) === "/api/requests/import")).toBe(false);
    fireEvent.change(screen.getByLabelText(/План. дата — всем/), { target: { value: "2027-01-20" } });
    fireEvent.click(screen.getByRole("button", { name: "Оформить 1 позицию" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/requests/import", expect.objectContaining({ method: "POST" })));
    const [, init] = fetchMock.mock.calls.find(([reqInput]) => String(reqInput) === "/api/requests/import")!;
    expect(JSON.parse(String(init?.body)).items[0]).toMatchObject({ price: "1200.50", price_with_vat: "1440.60", planned_date: "2027-01-20" });
  });
  it("T7: Enter moves down, on the last row it adds a row; copy and remove work per row", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      if (String(input) === "/api/requests/schema") return json(schema);
      throw new Error(`Unexpected request: ${String(input)}`);
    });
    render(<RequestsPage principal={principal} view="create" />);
    await screen.findByRole("button", { name: "Оформить" });

    const first = screen.getByLabelText("Наименование, строка 1");
    fireEvent.change(first, { target: { value: "Разъём" } });
    fireEvent.keyDown(first, { key: "Enter" });
    const second = await screen.findByLabelText("Наименование, строка 2");
    await waitFor(() => expect(second).toHaveFocus());
    fireEvent.change(second, { target: { value: "Кабель" } });
    fireEvent.click(screen.getByRole("button", { name: "Копия строки 1" }));
    expect(screen.getByLabelText("Наименование, строка 2")).toHaveValue("Разъём");
    expect(screen.getByLabelText("Наименование, строка 3")).toHaveValue("Кабель");
    fireEvent.click(screen.getByRole("button", { name: "Убрать строку 1" }));
    expect(screen.getByLabelText("Наименование, строка 1")).toHaveValue("Разъём");
    expect(screen.getAllByLabelText(/^Наименование, строка/)).toHaveLength(2);
  });

  it("Excel template: copies the headers and offers the .csv; recognizes SUPPLYMAP headers and dd.mm.yyyy dates", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      if (String(input) === "/api/requests/schema") return json(schema);
      throw new Error(`Unexpected request: ${String(input)}`);
    });
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);

    render(<RequestsPage principal={principal} view="create" />);
    await screen.findByRole("button", { name: "Оформить" });
    fireEvent.click(screen.getByRole("button", { name: "Вставить из Excel" }));
    fireEvent.click(screen.getByRole("button", { name: "Скопировать заголовки" }));
    await waitFor(() => expect(writeText).toHaveBeenCalled());
    // RQ-19: the template is the grid's columns; project, warehouse, deadline and категория are the header's
    expect(writeText.mock.calls[0][0]).toBe("Наименование *\tТип\tАртикул КД\tКоличество *\tЕдиница *\tДокумент качества\tПлан. дата\tСсылка\tЦена\tЦена с НДС\tПримечание");
    expect(await screen.findByText(/Заголовки скопированы/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Скачать шаблон (.csv)" }));
    expect(click).toHaveBeenCalled();

    fireEvent.change(screen.getByPlaceholderText(/Вставьте сюда диапазон из Excel/), {
      target: { value: "НАИМЕНОВАНИЕ *\tКОЛ-ВО *\tАРТИКУЛ КД\tССЫЛКА\tЦЕНА\tПЛАН. ДАТА\nРазъём\t3\tАБВ.1\thttps://x.test\t10\t05.11.2026" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Распознать" }));

    expect(await screen.findByDisplayValue("АБВ.1")).toBeInTheDocument();
    expect(screen.getByDisplayValue("https://x.test")).toBeInTheDocument();
    expect(screen.getByLabelText("План. дата, строка 1")).toHaveValue("2026-11-05");
  });

  it("«Мои заявки» shows the purchase columns: buyer, supplier, order, expected date, sum", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const path = String(input);
      if (path.startsWith("/api/requests/mine")) {
        return json({
          requests: [{ ...row, status: "В работе", stage: "В пути", buyer: "Петров", supplier: "ООО Ромашка", order_number: "З-17", expected_arrival: "2026-10-03", procurement_sum: "1500.00" }],
          total: 1,
          limit: 50,
          offset: 0,
        });
      }
      throw new Error(`Unexpected request: ${path}`);
    });

    render(<RequestsPage principal={principal} view="mine" />);

    // RQ-14 / L21: the list keeps the expected delivery; buyer, supplier, order and sum are in the request window.
    expect(await screen.findByText("03.10.2026")).toBeInTheDocument();
    fireEvent.click(screen.getByText("Разъём"));
    const window = await screen.findByRole("dialog", { name: "Заявка REQ-1" });
    expect(within(window).getByText("Петров")).toBeInTheDocument();
    expect(within(window).getByText("ООО Ромашка")).toBeInTheDocument();
    expect(within(window).getByText("З-17")).toBeInTheDocument();
    expect(within(window).getByText("1\u202f500,00 ₽", { normalizer: (text) => text })).toBeInTheDocument();
    expect(within(window).getByText(/исправить или отозвать её нельзя/)).toBeInTheDocument();
    expect(within(window).queryByRole("button", { name: "Сохранить" })).not.toBeInTheDocument();
    fireEvent.click(within(window).getByRole("button", { name: "Закрыть окно" }));

    fireEvent.change(screen.getByLabelText("Искать во всех моих заявках"), { target: { value: "кабель" } });
    fireEvent.click(screen.getByRole("button", { name: "Найти" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/requests/mine?limit=50&offset=0&q=%D0%BA%D0%B0%D0%B1%D0%B5%D0%BB%D1%8C", expect.anything()));
  });

  it("«Заявки»: selected new requests go to procurement in one handoff", async () => {
    const second = { ...row, id: "20000000-0000-0000-0000-000000000002", legacy_id: "REQ-2", name: "Кабель" };
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const path = String(input);
      if (path === "/api/requests/schema") return json(schema);
      if (isList(path)) return page([row, second]);
      if (path === "/api/requests/handoff" && init?.method === "POST") return json({ accepted: [row.id, second.id] });
      throw new Error(`Unexpected request: ${path}`);
    });

    render(<RequestsPage principal={principal} />);
    await screen.findByText("REQ-2");
    fireEvent.click(screen.getByLabelText("Выбрать все показанные"));
    fireEvent.click(screen.getByRole("button", { name: "Перенести в закупку" }));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/requests/handoff",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ request_ids: [row.id, second.id], retransfer: false }) }),
    ));
    expect(await screen.findByText("Передано в закупку: 2 — строки в блоке «В работе» на странице «Закупка»")).toBeInTheDocument();
  });
});
