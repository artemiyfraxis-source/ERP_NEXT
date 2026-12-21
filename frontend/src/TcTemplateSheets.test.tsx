import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { hasUnsaved } from "./EditSection";
import { UNSAVED_QUESTION } from "./ProjectWindow";
import { TcTemplateSheets } from "./TcTemplateSheets";

/* «Шаблоны-листы» (обход 21.12.2026, L06): каталог таблицей ERP, лист окном для чтения, правка сетки — только в окне,
   с вопросом о несохранённом, «Изменён» черновика и окнами ERP вместо окон браузера. */

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(status >= 400 ? { detail: body } : body), { status, headers: { "Content-Type": "application/json" } });
}

const LONG = "Плавно погрузить зачищенный конец провода в расплавленный припой. Внимание: не погружать провод до самой изоляции. "
  + "Оставить технологический зазор для исключения затекания припоя под оболочку. Время выдержки в припое — минимально необходимое для смачивания.";
const sheets = [
  { id: "sdr", title: "SDR_tin | Лужение", category: "Лужение", description: "", size: "35×18", updatedAt: "2026-12-18T15:40:00+03:00", savedBy: "Орлова" },
  { id: "seal", title: "SEAL | Герметизация", category: "Герметизация", description: "", size: "24×18", updatedAt: "2026-12-01T10:00:00+03:00", savedBy: "" },
  { id: "cut", title: "CUT_WIRE+1crimp | Автомат резка + опрессовка", category: "Автомат резка + опрессовка",
    description: "Шаблон ERP (в БД.ТК SUPPLYMAP его нет)", size: "37×18", updatedAt: "2026-12-01T10:00:00+03:00", savedBy: "" },
];
const library = [
  { id: "sdr", code: "SDR_tin", title: "SDR_tin | Лужение", name: "Лужение", category: "Лужение", steps: 8, tooling: 4 },
  { id: "seal", code: "SEAL", title: "SEAL | Герметизация", name: "Герметизация", category: "Герметизация", steps: 3, tooling: 0, archived: true },
  { id: "cut", code: "CUT_WIRE+1crimp", title: sheets[2].title, name: "Автомат резка + опрессовка", category: "Автомат резка + опрессовка", steps: 12, tooling: 3 },
];
const sdrCard = {
  ...library[0], raw_rows: [], version: "v1",
  document: { safety: "ВАЖНО! ТРЕБОВАНИЕ БЕЗОПАСНОСТИ: работать в перчатках", defects: "ТИПОВЫЕ ДЕФЕКТЫ: непропай", revision: "",
    steps: [{ number: "1", kind: "Операция", text: LONG, tolerance: "Время: ≤ 2,0 сек" }, { number: "2", kind: "Контроль", text: "ВИЗУАЛЬНЫЙ КОНТРОЛЬ", tolerance: "-" }],
    tooling: [{ section: "Оборудование", number: "1", name: "Ванна паяльная", inventory_number: "ОБ.060.1", program: "240 °C" }] },
};
const sdrDraft = {
  id: "d1", draftSheet: "Черновик — SDR_tin | Лужение", existingTemplateId: "sdr", title: "SDR_tin | Лужение", category: "Лужение",
  description: "", createdAt: "2026-12-21T10:00:00+03:00", createdBy: "Орлова", updatedAt: "2026-12-21T10:00:00+03:00",
  rows: [["SDR_tin | Лужение"], ["Операция", "1", "Нанести флюс"]], reopened: false, stale: false,
};

type Handler = (path: string, method: string, body: unknown) => Response | undefined;
function mockApi(extra: Handler = () => undefined, catalog: { list?: unknown[]; drafts?: unknown[] } = {}) {
  const calls: Array<{ path: string; method: string; body: unknown }> = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : null;
    calls.push({ path, method, body });
    const own = extra(path, method, body);
    if (own) return own;
    if (path === "/api/techcards/template-sheets") return json({ list: catalog.list ?? sheets, drafts: catalog.drafts ?? [] });
    if (path === "/api/techcards/templates?include_archived=true") return json({ items: library });
    if (path === "/api/techcards/templates/sdr") return json(sdrCard);
    if (path === "/api/techcards/templates/seal") return json({ ...sdrCard, ...library[1] });
    throw new Error(`Unexpected request: ${method} ${path}`);
  });
  return calls;
}

const renderSheets = (canEdit = true) => render(<TcTemplateSheets canEdit={canEdit} onBack={() => undefined} onChanged={() => undefined} />);
const tableRow = (code: string) => screen.getAllByRole("row").find((row) => row.textContent?.includes(code)) as HTMLElement;

afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); window.history.replaceState({}, "", "/"); });

it("TCT-11: the catalogue is an ERP table — Russian name first, code apart, the category as in «Операции», text buttons, archive marked", async () => {
  mockApi();
  renderSheets();
  await screen.findByText("Лужение");
  const heads = within(screen.getByRole("table")).getAllByRole("columnheader").map((cell) => cell.textContent);
  expect(heads.slice(0, 3)).toEqual(["Операция", "Код", "Категория"]);
  expect(heads).not.toContain("Размер");
  const cut = tableRow("CUT_WIRE+1crimp");
  expect(within(cut).getAllByRole("cell")[0]).toHaveTextContent(/^Автомат резка \+ опрессовка$/);
  expect(within(cut).getByText("Резка")).toBeInTheDocument(); // recordCategory, as in the operations table
  expect(within(cut).getByRole("button", { name: /^Править/ })).toHaveTextContent("Править");
  expect(within(cut).getByRole("button", { name: /^Удалить/ })).toHaveTextContent("Удалить");
  expect(screen.queryByText(/SUPPLYMAP/)).toBeNull();
  expect(screen.queryByText(/✏️|🗑|✖/u)).toBeNull();
  expect(document.body.textContent).not.toMatch(/✏️|🗑|✖/u);
  const seal = tableRow("SEAL");
  expect(within(seal).getByText("в архиве")).toBeInTheDocument();
  expect(within(seal).queryByRole("button")).toBeNull();
});

it("TCT-05: a failed load says so with «Повторить» instead of an empty catalogue, and «Повторить» reads again", async () => {
  let fail = true;
  mockApi((path) => (path === "/api/techcards/template-sheets" && fail ? json("Сбой сервера", 500) : undefined));
  renderSheets();
  const banner = await screen.findByRole("alert");
  expect(banner).toHaveTextContent("Сбой сервера");
  expect(screen.queryByText(/Всего: 0/)).toBeNull();
  expect(screen.getByText("Список не загрузился — нажмите «Повторить».")).toBeInTheDocument();
  fail = false;
  fireEvent.click(within(banner).getByRole("button", { name: "Повторить" }));
  expect(await screen.findByText("Лужение")).toBeInTheDocument();
});

it("TCT-10: a row opens the sheet read-only in a window kept in the address; an archived sheet offers no edit", async () => {
  mockApi();
  const { unmount } = renderSheets();
  fireEvent.click(within(await screen.findByRole("table")).getByText("Лужение"));
  const sheet = await screen.findByRole("dialog", { name: "Лист Лужение" });
  expect(await within(sheet).findByText(LONG)).toBeInTheDocument();
  expect(within(sheet).getByText("Время: ≤ 2,0 сек")).toBeInTheDocument();
  expect(within(sheet).getByText("Ванна паяльная")).toBeInTheDocument();
  expect(within(sheet).queryByRole("textbox")).toBeNull();
  expect(within(sheet).getByRole("button", { name: "Править в карточке" })).toBeInTheDocument();
  expect(new URLSearchParams(window.location.search).get("sheet")).toBe("sdr");

  unmount(); // reload: the address opens the same window
  renderSheets();
  expect(await screen.findByRole("dialog", { name: "Лист Лужение" })).toBeInTheDocument();
  fireEvent.click(within(screen.getByRole("dialog", { name: "Лист Лужение" })).getByRole("button", { name: "Закрыть" }));
  expect(new URLSearchParams(window.location.search).get("sheet")).toBeNull();

  fireEvent.click(within(tableRow("SEAL")).getAllByRole("cell")[0]);
  const archived = await screen.findByRole("dialog", { name: "Лист Герметизация" });
  expect(within(archived).getByText("Операция в архиве: лист только для просмотра.")).toBeInTheDocument();
  await within(archived).findByText(LONG);
  expect(within(archived).queryByRole("button", { name: "Править лист" })).toBeNull();
  expect(within(archived).queryByRole("button", { name: "Править в карточке" })).toBeNull();
  expect(within(archived).queryByRole("button", { name: "Удалить шаблон" })).toBeNull();
});

it("«Править» in a row and «Править в карточке» go to the operation card by its address", async () => {
  mockApi();
  const assign = vi.fn();
  vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, href: "http://localhost/?section=tctemplates&sheets=1", assign } as Location);
  renderSheets();
  await screen.findByText("Лужение");
  fireEvent.click(within(tableRow("SDR_tin")).getByRole("button", { name: /^Править/ }));
  expect(assign).toHaveBeenCalledWith("http://localhost/?section=tctemplates&op=SDR_tin");
});

it("Missed (broken): × with typed grid input asks the shared question; «Вернуться к правке» keeps it; nothing is written", async () => {
  const calls = mockApi((path, method) => (path === "/api/techcards/template-sheets/drafts" && method === "POST" ? json(sdrDraft, 201) : undefined));
  renderSheets();
  fireEvent.click(within(await screen.findByRole("table")).getByText("Лужение"));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Лист Лужение" })).getByRole("button", { name: "Править лист" }));
  const editor = await screen.findByRole("dialog", { name: "Правка листа" });
  expect(new URLSearchParams(window.location.search).get("draft")).toBe("d1");
  expect(hasUnsaved()).toBe(false);
  fireEvent.change(within(editor).getByLabelText("Ячейка 2:3"), { target: { value: "Нанести флюс кистью" } });
  expect(hasUnsaved()).toBe(true);

  fireEvent.click(within(editor).getByRole("button", { name: "Закрыть окно" }));
  expect(within(editor).getByText(UNSAVED_QUESTION)).toBeInTheDocument();
  fireEvent.click(within(editor).getByRole("button", { name: "Вернуться к правке" }));
  expect(within(editor).getByLabelText("Ячейка 2:3")).toHaveValue("Нанести флюс кистью");

  fireEvent.click(within(editor).getByRole("button", { name: "Отмена" }));
  fireEvent.click(within(editor).getByRole("button", { name: "Закрыть без сохранения" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Правка листа" })).toBeNull());
  expect(calls.some((call) => call.method === "PUT")).toBe(false);
  expect(hasUnsaved()).toBe(false);
});

it("a changed cell is written with the draft's «Изменён» (base_updated_at), then saved into the template", async () => {
  const calls = mockApi((path, method) => {
    if (path === "/api/techcards/template-sheets/drafts" && method === "POST") return json(sdrDraft, 201);
    if (path === "/api/techcards/template-sheets/drafts/d1" && method === "PUT") return json({ ...sdrDraft, updatedAt: "2026-12-21T10:05:00+03:00" });
    if (path === "/api/techcards/template-sheets/drafts/d1/save") return json({ action: "updated", id: "sdr", title: "SDR_tin | Лужение", sizeLabel: "2 x 7" });
    return undefined;
  });
  renderSheets();
  fireEvent.click(within(await screen.findByRole("table")).getByText("Лужение"));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Лист Лужение" })).getByRole("button", { name: "Править лист" }));
  const editor = await screen.findByRole("dialog", { name: "Правка листа" });
  fireEvent.change(within(editor).getByLabelText("Ячейка 2:3"), { target: { value: "Нанести флюс кистью" } });
  fireEvent.click(within(editor).getByRole("button", { name: "Сохранить шаблон" }));

  expect(await screen.findByText("Шаблон обновлён: SDR_tin | Лужение")).toBeInTheDocument();
  const put = calls.find((call) => call.method === "PUT")?.body as { rows: string[][]; base_updated_at: string };
  expect(put.base_updated_at).toBe("2026-12-21T10:00:00+03:00");
  expect(put.rows[1].slice(0, 3)).toEqual(["Операция", "1", "Нанести флюс кистью"]);
  expect(calls.find((call) => call.path.endsWith("/save"))?.body).toEqual({ title: "SDR_tin | Лужение", category: "Лужение", description: "" });
});

it("an untouched sheet saved writes no grid; the server's «без изменений» is shown as such", async () => {
  const calls = mockApi((path, method) => {
    if (path === "/api/techcards/template-sheets/drafts" && method === "POST") return json(sdrDraft, 201);
    if (path === "/api/techcards/template-sheets/drafts/d1/save") return json({ action: "unchanged", id: "sdr", title: "SDR_tin | Лужение", sizeLabel: "2 x 3" });
    return undefined;
  });
  renderSheets();
  fireEvent.click(within(await screen.findByRole("table")).getByText("Лужение"));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Лист Лужение" })).getByRole("button", { name: "Править лист" }));
  const editor = await screen.findByRole("dialog", { name: "Правка листа" });
  fireEvent.click(within(editor).getByRole("button", { name: "Закрыть окно" }));
  expect(within(editor).queryByText(UNSAVED_QUESTION)).toBeNull(); // nothing typed — no question
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Правка листа" })).toBeNull());
  fireEvent.click(within(screen.getByRole("table")).getByText("Лужение"));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Лист Лужение" })).getByRole("button", { name: "Править лист" }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Правка листа" })).getByRole("button", { name: "Сохранить шаблон" }));

  expect(await screen.findByText("Шаблон без изменений: SDR_tin | Лужение")).toBeInTheDocument();
  expect(calls.some((call) => call.method === "PUT")).toBe(false);
});

it("TCT-16: «Сохранить черновик» on a stale draft shows the stale banner at once, keeps the typed text and offers «Открыть лист заново»", async () => {
  const fresh = { ...sdrDraft, id: "d2", rows: [["SDR_tin | Лужение"], ["Операция", "1", "Шаг из карточки"]] };
  let opened = 0;
  const calls = mockApi((path, method) => {
    if (path === "/api/techcards/template-sheets/drafts" && method === "POST") return json(opened++ === 0 ? sdrDraft : fresh, 201);
    if (path === "/api/techcards/template-sheets/drafts/d1" && method === "PUT") return json("Шаблон «SDR_tin | Лужение» изменили после того, как открыли черновик (21.12.2026 10:03, Петров)", 409);
    if (path === "/api/techcards/template-sheets/drafts/d1" && method === "DELETE") return json({ dropped: true });
    return undefined;
  });
  renderSheets();
  fireEvent.click(within(await screen.findByRole("table")).getByText("Лужение"));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Лист Лужение" })).getByRole("button", { name: "Править лист" }));
  const editor = await screen.findByRole("dialog", { name: "Правка листа" });
  fireEvent.change(within(editor).getByLabelText("Ячейка 2:3"), { target: { value: "Моя правка" } });
  fireEvent.click(within(editor).getByRole("button", { name: "Сохранить черновик" }));

  expect(await within(editor).findByText(/Черновик открыт до изменения шаблона/)).toBeInTheDocument();
  expect(within(editor).getByText(/Петров/)).toBeInTheDocument();
  expect(within(editor).queryByText("Черновик сохранён")).toBeNull();
  expect(within(editor).getByLabelText("Ячейка 2:3")).toHaveValue("Моя правка");
  expect(within(editor).getByLabelText("Ячейка 2:3")).toHaveAttribute("readonly");
  expect(within(editor).queryByRole("button", { name: "Сохранить шаблон" })).toBeNull();
  expect(within(editor).queryByRole("button", { name: "Сохранить черновик" })).toBeNull();
  fireEvent.click(within(editor).getByRole("button", { name: "Закрыть окно" }));
  expect(within(editor).getByText(UNSAVED_QUESTION)).toBeInTheDocument(); // the kept input is still asked about
  fireEvent.click(within(editor).getByRole("button", { name: "Вернуться к правке" }));

  fireEvent.click(within(editor).getByRole("button", { name: "Открыть лист заново" }));
  expect(calls.some((call) => call.method === "DELETE")).toBe(false);
  fireEvent.click(within(editor).getByRole("button", { name: "Удалить черновик и открыть лист" }));
  expect(await screen.findByDisplayValue("Шаг из карточки")).not.toHaveAttribute("readonly");
});

it("TCT-1: a draft stale at open says so at once: the grid is read-only, «Сохранить шаблон» and «Сохранить черновик» are hidden", async () => {
  const calls = mockApi((path, method) => (path === "/api/techcards/template-sheets/drafts" && method === "POST"
    ? json({ ...sdrDraft, reopened: true, stale: true }, 201) : undefined));
  renderSheets();
  fireEvent.click(within(await screen.findByRole("table")).getByText("Лужение"));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Лист Лужение" })).getByRole("button", { name: "Править лист" }));
  const editor = await screen.findByRole("dialog", { name: "Правка листа" });
  expect(within(editor).getByText(/Черновик открыт до изменения шаблона и не может быть сохранён/)).toBeInTheDocument();
  expect(within(editor).getByLabelText("Ячейка 2:3")).toHaveAttribute("readonly");
  expect(within(editor).getByLabelText("Ячейка 2:3")).toHaveValue("Нанести флюс");
  expect(within(editor).queryByRole("button", { name: "Сохранить шаблон" })).toBeNull();
  expect(within(editor).queryByRole("button", { name: "Сохранить черновик" })).toBeNull();
  expect(within(editor).queryByRole("button", { name: "+ Строка" })).toBeNull();
  expect(within(editor).queryByText(/Открыт ваш черновик/)).toBeNull();
  expect(calls.some((call) => call.method === "PUT")).toBe(false);
});

it("a draft closed from another window (saved unchanged there) keeps the typed grid and writes it into a new draft", async () => {
  const fresh = { ...sdrDraft, id: "d7", updatedAt: "2026-12-21T10:20:00+03:00" };
  let opened = 0;
  const calls = mockApi((path, method, body) => {
    if (path === "/api/techcards/template-sheets/drafts" && method === "POST") return json(opened++ === 0 ? sdrDraft : fresh, 201);
    if (path === "/api/techcards/template-sheets/drafts/d1" && method === "PUT") return json("Черновик не найден (уже сохранён или удалён?).", 404);
    if (path === "/api/techcards/template-sheets/drafts/d7" && method === "PUT") return json({ ...fresh, rows: (body as { rows: string[][] }).rows, updatedAt: "2026-12-21T10:21:00+03:00" });
    return undefined;
  });
  renderSheets();
  fireEvent.click(within(await screen.findByRole("table")).getByText("Лужение"));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Лист Лужение" })).getByRole("button", { name: "Править лист" }));
  const editor = await screen.findByRole("dialog", { name: "Правка листа" });
  fireEvent.change(within(editor).getByLabelText("Ячейка 2:3"), { target: { value: "Ввод, который нельзя терять" } });
  fireEvent.click(within(editor).getByRole("button", { name: "Сохранить черновик" }));

  expect(await within(editor).findByText(/Черновик закрыли из другого окна/)).toBeInTheDocument();
  expect(within(editor).getByLabelText("Ячейка 2:3")).toHaveValue("Ввод, который нельзя терять");
  expect(within(editor).queryByText("Черновик сохранён")).toBeNull();
  expect(within(editor).queryByRole("button", { name: "Сохранить шаблон" })).toBeNull();
  fireEvent.click(within(editor).getByRole("button", { name: "Закрыть окно" }));
  expect(within(editor).getByText(UNSAVED_QUESTION)).toBeInTheDocument();
  fireEvent.click(within(editor).getByRole("button", { name: "Вернуться к правке" }));

  fireEvent.click(within(editor).getByRole("button", { name: "Сохранить ввод в новый черновик" }));
  await waitFor(() => expect(screen.queryByText(/Черновик закрыли из другого окна/)).toBeNull(), { timeout: 4000 });
  const next = screen.getByRole("dialog", { name: "Правка листа" });
  expect(within(next).getByLabelText("Ячейка 2:3")).not.toHaveAttribute("readonly");
  expect(within(next).getByLabelText("Ячейка 2:3")).toHaveValue("Ввод, который нельзя терять");
  const put = calls.find((call) => call.method === "PUT" && call.path.endsWith("/d7"))?.body as { rows: string[][]; base_updated_at: string };
  expect(put.base_updated_at).toBe("2026-12-21T10:20:00+03:00");
  expect(put.rows[1][2]).toBe("Ввод, который нельзя терять");
  expect(new URLSearchParams(window.location.search).get("draft")).toBe("d7");
});

it("TCT-1: a reopened draft says whose it is and stays editable", async () => {
  mockApi((path, method) => (path === "/api/techcards/template-sheets/drafts" && method === "POST"
    ? json({ ...sdrDraft, reopened: true, createdAt: "2026-12-08T14:05:00+03:00" }, 201) : undefined));
  renderSheets();
  fireEvent.click(within(await screen.findByRole("table")).getByText("Лужение"));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Лист Лужение" })).getByRole("button", { name: "Править лист" }));
  const editor = await screen.findByRole("dialog", { name: "Правка листа" });
  expect(within(editor).getByRole("status")).toHaveTextContent(/^Открыт ваш черновик от 08\.12\.2026 14:05 \(Орлова\) — правки в нём сохранены\.$/);
  expect(within(editor).getByLabelText("Ячейка 2:3")).not.toHaveAttribute("readonly");
});

it("TCT-12: dropping an open draft asks in an ERP window, not the browser's confirm", async () => {
  const confirm = vi.spyOn(window, "confirm");
  const drafts = [{ ...sdrDraft, id: "d9", draftSheet: "Черновик — PLASM | Литье пластика", title: "PLASM | Литье пластика", rows: undefined }];
  const calls = mockApi((path, method) => (path === "/api/techcards/template-sheets/drafts/d9" && method === "DELETE" ? json({ dropped: true }) : undefined), { drafts });
  renderSheets();
  const block = await screen.findByRole("region", { name: "Открытые черновики" });
  fireEvent.click(within(block).getByRole("button", { name: "Удалить черновик PLASM | Литье пластика" }));
  const ask = await screen.findByRole("dialog", { name: "Удалить черновик" });
  expect(within(ask).getByText("Удалить черновик «PLASM | Литье пластика»?")).toBeInTheDocument();
  fireEvent.click(within(ask).getByRole("button", { name: "Удалить черновик" }));
  expect(await screen.findByText("Черновик удалён: PLASM | Литье пластика")).toBeInTheDocument();
  expect(calls.some((call) => call.method === "DELETE" && call.path.endsWith("/d9"))).toBe(true);
  expect(confirm).not.toHaveBeenCalled();
});

it("TCT-10: «Новый шаблон» takes the code and the name, and the grid starts with the title and a step and a control row", async () => {
  const calls = mockApi((path, method, body) => (path === "/api/techcards/template-sheets/drafts" && method === "POST"
    ? json({ ...sdrDraft, id: "d5", existingTemplateId: "", draftSheet: `Черновик — ${(body as { title: string }).title}`, title: (body as { title: string }).title, rows: [] }, 201)
    : undefined));
  renderSheets();
  await screen.findByText("Лужение");
  fireEvent.click(screen.getByRole("button", { name: "Новый шаблон" }));
  const form = await screen.findByRole("dialog", { name: "Новый шаблон" });
  fireEvent.change(within(form).getByLabelText("Код операции"), { target: { value: "AUD_SHEET" } });
  fireEvent.change(within(form).getByLabelText("Название операции"), { target: { value: "Аудит лист" } });
  fireEvent.click(within(form).getByRole("button", { name: "Создать черновик" }));

  const editor = await screen.findByRole("dialog", { name: "Правка листа" });
  expect(calls.find((call) => call.method === "POST")?.body).toEqual({ template_id: "", title: "AUD_SHEET | Аудит лист" });
  expect(within(editor).getByLabelText("Ячейка 1:1")).toHaveValue("AUD_SHEET | Аудит лист");
  expect(within(editor).getByLabelText("Ячейка 3:1")).toHaveValue("Операция");
  expect(within(editor).getByLabelText("Ячейка 4:1")).toHaveValue("Контроль");
  expect(within(editor).getAllByLabelText(/^Ячейка 12:/)).toHaveLength(7);
  fireEvent.click(within(editor).getByRole("button", { name: "Закрыть окно" }));
  expect(within(editor).queryByText(UNSAVED_QUESTION)).toBeNull(); // the prefilled grid is not typed input
});

it("REFB-01: a template used by ETKs shows the cards and offers no delete", async () => {
  const calls = mockApi((path) => (path === "/api/techcards/template-sheets/sdr/usage" ? json({ id: "sdr", title: "SDR_tin | Лужение", cards: [
    { id: "c1", project: "708К.2", item: "КБ1", status: "Выдана" }, { id: "c2", project: "621К.2", item: "КБ1", status: "Черновик" },
  ] }) : undefined));
  renderSheets();
  await screen.findByText("Лужение");
  fireEvent.click(within(tableRow("SDR_tin")).getByRole("button", { name: /^Удалить/ }));
  const window_ = await screen.findByRole("dialog", { name: "Удалить шаблон" });
  const list = await within(window_).findByRole("list", { name: "ЭТК с этим шаблоном" });
  expect(within(list).getAllByRole("listitem").map((item) => item.textContent)).toEqual(["708К.2 КБ1 — выдана", "621К.2 КБ1 — черновик"]);
  expect(within(window_).queryByRole("button", { name: "Удалить шаблон" })).toBeNull();
  fireEvent.click(within(window_).getByRole("button", { name: "Закрыть" }));
  expect(screen.queryByRole("dialog", { name: "Удалить шаблон" })).toBeNull();
  expect(calls.some((call) => call.method === "DELETE")).toBe(false);
});

it("an unused template is deleted after the ERP window", async () => {
  let list = sheets;
  mockApi((path, method) => {
    if (path === "/api/techcards/template-sheets/cut/usage") return json({ id: "cut", title: sheets[2].title, cards: [] });
    if (path === "/api/techcards/template-sheets/cut" && method === "DELETE") { list = sheets.slice(0, 2); return json({ deleted: true, id: "cut", title: sheets[2].title }); }
    if (path === "/api/techcards/template-sheets") return json({ list, drafts: [] });
    return undefined;
  });
  renderSheets();
  await screen.findByText("Лужение");
  fireEvent.click(within(tableRow("CUT_WIRE+1crimp")).getByRole("button", { name: /^Удалить/ }));
  const window_ = await screen.findByRole("dialog", { name: "Удалить шаблон" });
  fireEvent.click(await within(window_).findByRole("button", { name: "Удалить шаблон" }));
  expect(await screen.findByText(`Шаблон удалён: ${sheets[2].title}`)).toBeInTheDocument();
  await waitFor(() => expect(screen.queryByText("CUT_WIRE+1crimp")).toBeNull());
});

it("a viewer sees the catalogue and the sheet without edit buttons", async () => {
  mockApi();
  renderSheets(false);
  await screen.findByText("Лужение");
  expect(screen.queryByRole("button", { name: "Новый шаблон" })).toBeNull();
  expect(within(tableRow("SDR_tin")).queryByRole("button")).toBeNull();
  fireEvent.click(within(screen.getByRole("table")).getByText("Лужение"));
  const sheet = await screen.findByRole("dialog", { name: "Лист Лужение" });
  expect(within(sheet).queryByRole("button", { name: "Править лист" })).toBeNull();
  expect(within(sheet).getByRole("button", { name: "Открыть карточку" })).toBeInTheDocument();
});
