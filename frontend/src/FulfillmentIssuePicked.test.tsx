import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { FulfillmentPage, partlyIssuable } from "./FulfillmentPage";
import type { FulfillmentLine, FulfillmentRequest, Principal } from "./api";
import { STAFF_PATH, staffResponse } from "./fulfillmentTestStaff";

/* «Выдать набранное…» (owner 17.11.2026): a kit still being picked hands out what is picked, the rest goes to «Довыдача». */

const principal: Principal = {
  user: { id: "10000000-0000-0000-0000-000000000001", email: "receiver@example.test", name: "Кладовщик", department: "Склад" },
  roles: ["foreman"],
  access_level: "foreman",
  permissions: { fulfillment: "edit", handout: "edit" },
};

const line = (id: string, article: string, name: string, extra: Partial<FulfillmentLine> & Record<string, unknown> = {}): FulfillmentLine => ({
  id, requirement_id: id, article, name, unit: "шт", requirement: "4", reserved: "0", issued: "0",
  returned_good: "0", defective_returned: "0", defective_missing: "0", consumed: "0", lot: null, ...extra,
});

const lot = { id: "lot-1", warehouse: "ЦАР", grn: "FRX.26.0000001", package: "", storage_location: "1F4" };

const kit: FulfillmentRequest = {
  id: "kit-7", number: "REQ.26.0000100", version: 6, created_at: "2026-11-17T10:00:00+01:00", requester: "Мастер",
  purpose: "663К.1 · КБ7 · Жгут", project: "663К.1", deadline: "2026-11-20", status: "Недоукомплектован", kind: "main",
  handout_location: null, handout_place: "1B3", return_location: null, fully_reserved: false,
  lines: [
    line("l-bound", "CON-001", "Разъём", { requirement: "2", reserved: "2", lot }),
    line("l-off", "TER-002", "Клемма", { off_book: true }),
    line("l-absent", "BUS-003", "Втулка", { requirement: "3", absent_at: "2026-11-17T12:00:00+01:00", absent_by: "Кладовщик" }),
    line("l-wait", "SLV-004", "Гильза", { requirement: "1" }),
  ],
};

function json(body: unknown) {
  return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
}

/* The «Выдача» screen opens a project by its kits at «Укомплектован»: КБ1 of the same order is one. */
const kb1: FulfillmentRequest = {
  ...kit, id: "kit-1", number: "REQ.26.0000099", purpose: "663К.1 · КБ1 · Жгут", status: "Укомплектован", fully_reserved: true,
  lines: [line("k1-bound", "CON-001", "Разъём", { requirement: "2", reserved: "2", lot })],
};

function mockApi(kits: FulfillmentRequest[], bodies: Array<{ path: string; body: unknown }>, staff: () => Response = staffResponse) {
  const requests = [kb1, ...kits];
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staff();
    if (init?.method === "POST" && path === "/api/issues/hand-out") {
      bodies.push({ path, body: JSON.parse(String(init.body)) });
      return json({
        requests: [{ ...kit, status: "Готово", version: 7 }], extras: [{ ...kit, id: "extra-1", kind: "extra" }],
        message: "Выдано позиций: 2 (КБ7 (REQ.26.0000100)). Остальное (2 поз.) — в довыдаче REQ.26.0000101.",
      });
    }
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests, next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    if (path.includes("/candidates")) return json({ positions: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
}

async function openKit(principalUsed: Principal = principal) {
  render(<FulfillmentPage principal={principalUsed} mode="all" />);
  // The board offers «Выдать набранное…» in the «⋯» menu of the kit's own card.
  await within(await screen.findByRole("region", { name: "Набирается" })).findByRole("button", { name: /Ещё действия/ });
}

async function chooseIssuePicked() {
  fireEvent.click(within(screen.getByRole("region", { name: "Набирается" })).getByRole("button", { name: /Ещё действия/ }));
  fireEvent.click(await screen.findByRole("menuitem", { name: "Выдать набранное…" }));
}

afterEach(() => {
  vi.restoreAllMocks();
});

it("partlyIssuable: a main kit being picked with something picked and something waiting", () => {
  expect(partlyIssuable(kit)).toBe(true);
  expect(partlyIssuable({ ...kit, status: "Новая" })).toBe(true);
  expect(partlyIssuable({ ...kit, kind: "extra" })).toBe(false);
  expect(partlyIssuable({ ...kit, status: "Укомплектован" })).toBe(false);
  expect(partlyIssuable({ ...kit, lines: kit.lines.slice(2) })).toBe(false); // nothing picked
  expect(partlyIssuable({ ...kit, lines: kit.lines.slice(0, 2) })).toBe(false); // nothing waits
});

it("lists what is issued and what moves to «Довыдача», then sends the kit's version", async () => {
  const bodies: Array<{ path: string; body: unknown }> = [];
  mockApi([kit], bodies);
  await openKit();

  await chooseIssuePicked();

  const dialog = screen.getByRole("dialog", { name: "Выдать в цех · 663К.1" });
  const given = within(within(dialog).getByRole("table", { name: "Спишется со склада" }));
  expect(given.getAllByRole("row").slice(1).map((row) => row.textContent)).toEqual([
    "1F4 · ЦАРРазъёмCON-001FRX.26.00000012 штшт",
    "—КлеммаTER-002есть, не заведенобез списания штшт",
  ]);
  const moved = within(within(dialog).getByRole("table", { name: "В довыдачу" }));
  expect(moved.getAllByRole("row").slice(1).map((row) => row.textContent)).toEqual([
    "ВтулкаBUS-003нет на складе3 штшт",
    "ГильзаSLV-004ждёт ГРН1 штшт",
  ]);
  expect(within(dialog).getByRole("heading", { name: /^Спишется со склада: 1\s*позиция · без списания: 1\s*позиция$/ })).toBeInTheDocument();
  // Другая КБ заказа рядом, но её никто не просил выдавать.
  expect(within(dialog).getByLabelText("Выдать КБ1")).not.toBeChecked();

  // Заявка без `executor` (бэкенд пока его не присылает): получатель не выбран, и кнопка выключена, пока его не укажут.
  expect(within(dialog).getByRole("button", { name: "Выдать: КБ7 — набранное" })).toBeDisabled();
  fireEvent.change(await within(dialog).findByLabelText("Получил"), { target: { value: "staff-2" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Выдать: КБ7 — набранное" }));

  await waitFor(() => expect(bodies).toEqual([{ path: "/api/issues/hand-out", body: { requests: [{ id: "kit-7", version: 6, kind: "picked" }], received_by: { staff_id: "staff-2", name: "Петров А." } } }]));
  expect(await within(dialog).findByRole("status")).toHaveTextContent("Остальное (2 поз.) — в довыдаче REQ.26.0000101.");
  expect(within(dialog).queryByRole("table", { name: "В довыдачу" })).not.toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole("button", { name: "Готово" }));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

it("«Получил» defaults to the executor only when the request carries `executor` (the backend does not send it yet)", async () => {
  mockApi([{ ...kit, executor: { staff_id: "staff-1", name: "Иванов С." } }], []);
  await openKit();
  await chooseIssuePicked();
  const dialog = screen.getByRole("dialog");
  await waitFor(() => expect(within(dialog).getByLabelText("Получил")).toHaveValue("staff-1"));
  expect(within(dialog).getByRole("button", { name: "Выдать: КБ7 — набранное" })).toBeEnabled();
});

it("«Другой (вписать)…» sends the typed name without a staff id", async () => {
  const bodies: Array<{ path: string; body: unknown }> = [];
  mockApi([kit], bodies);
  await openKit();
  await chooseIssuePicked();
  const dialog = screen.getByRole("dialog");
  const issue = within(dialog).getByRole("button", { name: "Выдать: КБ7 — набранное" });

  await within(dialog).findByRole("option", { name: "Петров А. — Монтаж" });
  fireEvent.change(within(dialog).getByLabelText("Получил"), { target: { value: "__other__" } });
  expect(issue).toBeDisabled();
  fireEvent.change(within(dialog).getByLabelText("Фамилия получателя"), { target: { value: "  Сидоров   В. " } });
  expect(issue).toBeEnabled();
  fireEvent.click(issue);

  await waitFor(() => expect(bodies).toEqual([{ path: "/api/issues/hand-out", body: { requests: [{ id: "kit-7", version: 6, kind: "picked" }], received_by: { name: "Сидоров В." } } }]));
});

it("a staff list that failed to load says so and falls back to typing the name", async () => {
  const bodies: Array<{ path: string; body: unknown }> = [];
  mockApi([kit], bodies, () => new Response(JSON.stringify({ detail: "нет" }), { status: 500, headers: { "Content-Type": "application/json" } }));
  await openKit();
  await chooseIssuePicked();
  const dialog = screen.getByRole("dialog");

  expect(await within(dialog).findByText("Список сотрудников не загрузился — впишите фамилию")).toBeInTheDocument();
  expect(within(dialog).queryByRole("combobox")).not.toBeInTheDocument();
  const issue = within(dialog).getByRole("button", { name: "Выдать: КБ7 — набранное" });
  expect(issue).toBeDisabled();
  fireEvent.change(within(dialog).getByLabelText("Получил"), { target: { value: "Сидоров В." } });
  fireEvent.click(issue);

  await waitFor(() => expect(bodies).toEqual([{ path: "/api/issues/hand-out", body: { requests: [{ id: "kit-7", version: 6, kind: "picked" }], received_by: { name: "Сидоров В." } } }]));
});

it("an empty staff list also falls back to typing the name", async () => {
  mockApi([kit], [], () => new Response(JSON.stringify({ staff: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
  await openKit();
  await chooseIssuePicked();
  const dialog = screen.getByRole("dialog");

  expect(await within(dialog).findByText("Список сотрудников пуст — впишите фамилию")).toBeInTheDocument();
  fireEvent.change(within(dialog).getByLabelText("Получил"), { target: { value: "Сидоров В." } });
  expect(within(dialog).getByRole("button", { name: "Выдать: КБ7 — набранное" })).toBeEnabled();
});

it("«Отмена» closes the window without a call", async () => {
  const bodies: Array<{ path: string; body: unknown }> = [];
  mockApi([kit], bodies);
  await openKit();

  await chooseIssuePicked();
  fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Отмена" }));

  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(bodies).toEqual([]);
});

it("follows the server's «набрано»: a lot holding less than the need is not issued, it moves with its reserve", () => {
  const short = { ...kit, lines: [kit.lines[0], line("l-short", "WIR-005", "Провод", { requirement: "10", reserved: "4", lot })] };
  expect(partlyIssuable(short)).toBe(true);
  expect(partlyIssuable({ ...short, lines: [short.lines[1]] })).toBe(false); // the short lot alone is nothing picked
});

it("a short reserve stays in the new «Довыдача» with its ГРН", async () => {
  mockApi([{ ...kit, lines: [...kit.lines, line("l-short", "WIR-005", "Провод", { requirement: "10", reserved: "4", lot })] }], []);
  await openKit();

  await chooseIssuePicked();

  const dialog = screen.getByRole("dialog");
  const moved = within(within(dialog).getByRole("table", { name: "В довыдачу" }));
  expect(moved.getAllByRole("row").at(-1)?.textContent).toBe("ПроводWIR-005часть на FRX.26.0000001: 4 шт10 штшт");
});

it("shows no «Выдать набранное…» without the handout right, with nothing picked or on an extra", async () => {
  const picker: Principal = { ...principal, permissions: { fulfillment: "edit", handout: "view" } };
  const cases: Array<[FulfillmentRequest, Principal]> = [
    [kit, picker],
    [{ ...kit, lines: kit.lines.slice(2) }, principal],
    [{ ...kit, kind: "extra" }, principal],
  ];
  for (const [shown, who] of cases) {
    mockApi([shown], []);
    const view = render(<FulfillmentPage principal={who} mode="all" />);
    const titles = await screen.findAllByRole("button", { name: /^Открыть 663К\.1( · |$)/ });
    expect(screen.queryByRole("button", { name: "Выдать набранное…" })).not.toBeInTheDocument();
    for (const menu of screen.queryAllByRole("button", { name: /Ещё действия/ })) {
      fireEvent.click(menu);
      expect(screen.queryByRole("menuitem", { name: "Выдать набранное…" })).not.toBeInTheDocument();
    }
    fireEvent.click(titles[0]);
    fireEvent.click(screen.getByRole("tab", { name: /^КБ7/ }));
    expect(screen.queryByRole("button", { name: "Выдать набранное…" })).not.toBeInTheDocument();
    view.unmount();
    vi.restoreAllMocks();
  }
});