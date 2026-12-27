import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { hasUnsaved } from "./EditSection";
import { ReferencesPage } from "./ReferencesPage";
import type { Principal, ReferenceMaps, ReferencePair, TechOperationRecord } from "./api";
import { fieldTitle } from "./referenceLabels";
import { terminalColumns } from "./terminalColumns";
import { blockLines, listHeads } from "./test/blocks";
import { openDbTab } from "./test/dbTabs";

/* «База данных», обход 26.12.2026 (F18): сохранённое видно сразу, одна правка не перечитывает всю базу, «Соответствия»
   вдвоём, окно оборудования, артикул первым. */

const admin: Principal = {
  user: { id: "10000000-0000-0000-0000-000000000001", email: "admin@example.test", name: "Администратор", department: "ERP" },
  roles: ["admin"], access_level: "admin", permissions: { erpref: "edit", erptctpl: "edit", procurement: "edit" },
};
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

const REEL = "Артикул\n контакта (REEL)";
const BAG = "Артикул\n контакта (BAG)";
const STRIP = "Длина зачистки, мм";
const CRIMP = "Высота обжима проводника , мм";
const COLUMNS = ["Производитель", "Product Name", "Series", "Шаг разьема", "Тип\n контакта", REEL, BAG, "Аппликатор", STRIP, CRIMP, "От AWG", "До AWG"];
const CABLE_COLUMNS = ["Марка", "Число жил", "Производитель"];
const row = (id: string, article: string, more: Record<string, string> = {}) => ({ id, tab: "ter", display_text: article, source_sheet: "", group: "JST EH", group_order: 0,
  fields: { Производитель: "JST", "Product Name": "EH", Series: "EHR", "Шаг разьема": "2,5", "Тип\n контакта": "Female", [REEL]: article, [BAG]: "", Аппликатор: "", [STRIP]: "2,2", [CRIMP]: "30 AWG: 0,58–0,62", "От AWG": "30", "До AWG": "22", ...more } as Record<string, string> });

/** The stored base; `gate` holds the terminals' answers, each with the rows as they were when it was asked. */
function serve(rows = [row("t1", "SEH-1"), row("t2", "SEH-2")], maps: ReferenceMaps = { suppliers: [], countries: [], gost_awg: [] }) {
  const db = { rows: structuredClone(rows), maps: structuredClone(maps), refuse: "", asked: [] as string[], puts: [] as unknown[], hold: false, holdSave: false, fail: "", own: [] as string[], held: [] as Array<() => void>, view: {} as Record<string, unknown> };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : null;
    db.asked.push(`${method} ${path}`);
    if (db.fail && method === "GET" && path.startsWith(db.fail)) return json({ detail: "База занята" }, 503);
    if (method === "PATCH") {
      const found = db.rows.find((item) => path.endsWith(`/${item.id}`));
      if (!found) return json({ detail: "запись уже поменяли" }, 409);
      for (const edit of body.edits) {
        if ((found.fields[edit.field] ?? "") !== edit.old) return json({ detail: "Не записано ничего — отклонено полей: 1; запись уже поменяли" }, 409);
        found.fields[edit.field] = edit.value;
      }
      const { group: _group, group_order: _order, ...answer } = found; // the answer names no group (api.py `_record_json`)
      const saved = json({ ...answer, fields: { ...answer.fields, [CRIMP]: "30 AWG: 0,58 - 0,62" } }); // …and the crimp as stored
      return db.holdSave ? new Promise<Response>((resolve) => { db.held.push(() => resolve(saved)); }) : saved;
    }
    if (path === "/api/references/maps" && method === "PUT") {
      db.puts.push(body);
      const stored = db.maps.suppliers;
      const loaded: ReferencePair[] = body.loaded.suppliers;
      const changed = [...stored.filter((item) => loaded.find((was) => was.key === item.key)?.value !== item.value)
        .map((item) => ({ map: "supplier", key: item.key, was: loaded.find((was) => was.key === item.key)?.value ?? null, now: item.value }))];
      if (changed.length) return json({ detail: "Пока таблица была открыта, её изменили", code: "maps_changed", changed }, 409);
      db.maps = { ...db.maps, suppliers: body.suppliers.filter((item: ReferencePair) => item.key) };
      return json({ ...db.maps, can_edit: { suppliers: true } });
    }
    if (path === "/api/references/tech-operations" && method === "POST") return json({ detail: "Наименование: заполните — без него запись не найти" }, 422);
    if (path === "/api/references/maps") return json({ ...db.maps, can_edit: { suppliers: true } });
    if (path === "/api/references/column-views") return json({ views: db.view, can_edit: false });
    if (path === "/api/references/bases") return json({ bases: [], tabs: { ter: db.rows.length } });
    if (path.startsWith("/api/references/coverings?")) return json({ rows: [], titles: {}, kinds: {} });
    if (path === "/api/references/cables") return json({ columns: CABLE_COLUMNS, counts: { coax: 0, wire: 0, multi: 1, lan: 0 }, gauges: [], rows: [
      { id: "k1", kind: "multi", auto_kind: "multi", reason: "", manual: false, cable: "КМ 4x0,2", dia: null, dia_hint: null,
        record: { id: "k1", tab: "cab_multi", display_text: "КМ 4x0,2", source_sheet: "", fields: { Марка: "КМ 4x0,2", "Число жил": "4", Производитель: "Завод" } } }] });
    if (path === "/api/references/instruments") return json({ instruments: [], count: 0, quantity: 0, custom_columns: [] });
    if (path === "/api/references/tech-operations?tab=ter&limit=5000") {
      const answer = json({ metadata: null, columns: [...COLUMNS, ...db.own], custom_columns: db.own, records: structuredClone(db.rows) });
      return db.hold ? new Promise<Response>((resolve) => { db.held.push(() => resolve(answer)); }) : answer;
    }
    const article = new URL(path, "http://erp").searchParams.get("q");
    if (article && path.includes("tab=ter")) { // the rows of an article: no groups with them (api.py `tech_operations`)
      const answer = json({ metadata: null, columns: COLUMNS, records: structuredClone(db.rows).filter((item) => item.fields[REEL].includes(article)).map(({ group: _group, group_order: _order, ...item }) => item) });
      return db.hold ? new Promise<Response>((resolve) => { db.held.push(() => resolve(answer)); }) : answer;
    }
    if (path === "/api/references/tech-operations?tab=lug&limit=5000") return json({ metadata: null, columns: ["Product Name", REEL, STRIP], records: [
      { id: "l1", tab: "lug", display_text: "НКИ 1.5-4", source_sheet: "", fields: { "Product Name": "НКИ", [REEL]: "НКИ 1.5-4", [STRIP]: "6" } }] });
    if (path.startsWith("/api/references/tech-operations/equipment-number")) return json({ inventory: "ОБ.105", row: "1" });
    if (/tab=ob(&|$)/.test(path)) return json({ metadata: null, columns: ["Тип", "Инв. номер", "Артикул", "Наименование"], records: [
      { id: "o1", tab: "ob", display_text: "Станок", source_sheet: "", fields: { Тип: "Оборудование", "Инв. номер": "ОБ.104", Наименование: "Станок", Артикул: "С-1" } }] });
    if (path.startsWith("/api/references/stock-links")) return json({ entries: [], items: [], rows: [], links: [] });
    if (path.startsWith("/api/techcards/")) return json({ items: [], series: [], match: null, series_count: 0 });
    return json({ metadata: null, records: [], owners: {}, by_code: {}, models: [], screen_groups: [], ids: [], technician_ids: [] });
  });
  return db;
}
const loaded = () => waitFor(() => expect(screen.queryByText("Загрузка базы…")).toBeNull());
const pause = (ms: number) => act(() => new Promise<void>((resolve) => { setTimeout(resolve, ms); }));

afterEach(() => { cleanup(); vi.restoreAllMocks(); window.localStorage.clear(); window.history.replaceState({}, "", "/"); });

const heads = () => listHeads().map((head) => head.textContent?.trim() ?? "");
const cellOf = (article: string, column: string) => within(screen.getByText(article).closest("tr")!).getAllByRole("cell")[heads().indexOf(column)] as HTMLElement;
function typeInCell(cell: HTMLElement, value: string) {
  fireEvent.click(cell);
  fireEvent.keyDown(cell, { key: "Enter" });
  const input = within(cell).getByRole("textbox");
  fireEvent.change(input, { target: { value } });
  fireEvent.keyDown(input, { key: "Enter" });
}
async function saveStrip(value: string) {
  fireEvent.change(await screen.findByRole("textbox", { name: STRIP }), { target: { value } });
  fireEvent.click(screen.getByRole("button", { name: /^Сохранить 1\sправку$/ }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
}

it("REF-W10: a record reopened right after saving shows the saved value and saves again, while the list is still on its way", async () => {
  const db = serve();
  render(<ReferencesPage principal={admin} initialTab="ter" />);
  await screen.findByText("SEH-1");
  await loaded();
  db.hold = true;
  fireEvent.click(screen.getByText("SEH-1"));
  await saveStrip("1,1");
  expect(blockLines()[0]).toMatch(/^JST EH/); // the answer has no group: the row stays in its own
  fireEvent.click(screen.getByText("SEH-1"));
  expect(await screen.findByRole("textbox", { name: STRIP })).toHaveValue("1,1");
  await saveStrip("1,2");
  expect(db.rows[0].fields[STRIP]).toBe("1,2");
  expect(cellOf("SEH-1", STRIP)).toHaveTextContent("1,2");

  // a late answer asked for before the last save does not take the row back
  await waitFor(() => expect(db.held.length).toBeGreaterThan(0));
  fireEvent.click(screen.getByText("SEH-1"));
  await saveStrip("1,3");
  db.held.shift()!();
  await pause(50);
  expect(cellOf("SEH-1", STRIP)).toHaveTextContent("1,3");
  fireEvent.click(screen.getByText("SEH-1"));
  expect(await screen.findByRole("textbox", { name: STRIP })).toHaveValue("1,3");
  db.hold = false;
  await waitFor(() => { db.held.splice(0).forEach((answer) => answer()); expect(db.asked.filter((path) => path.startsWith("GET /api/references/tech-operations?tab=ter")).length).toBeGreaterThan(2); }, { timeout: 3000 });
  await pause(100);
  // the list came: the open window says nothing about a colleague, the crimp nobody edited reads as before
  expect(screen.queryByText(/Запись изменили/)).toBeNull();
  expect(screen.getByRole("textbox", { name: STRIP })).toHaveValue("1,3");
});

it("REF-W11: one edited cell reads its own row again, nothing else; the other tabs stay read", async () => {
  const db = serve();
  render(<ReferencesPage principal={admin} initialTab="ter" />);
  await screen.findByText("SEH-1");
  await loaded();
  const before = db.asked.length;
  typeInCell(cellOf("SEH-1", STRIP), "3,1");
  await waitFor(() => expect(db.asked.slice(before)).toHaveLength(2), { timeout: 3000 });
  await pause(900);
  expect(db.asked.slice(before).sort()).toEqual(["GET /api/references/tech-operations?tab=ter&q=SEH-1&limit=200", "PATCH /api/references/tech-operations/t1"]);
  expect(blockLines()[0]).toMatch(/^JST EH/); // the row read apart keeps its group
  // a burst of ten: ten writes, the row alone
  const burst = db.asked.length;
  for (let at = 41; at < 51; at += 1) {
    typeInCell(cellOf("SEH-2", STRIP), `4,${at}1`);
    await waitFor(() => expect(db.rows[1].fields[STRIP]).toBe(`4,${at}1`));
    await waitFor(() => expect(cellOf("SEH-2", STRIP)).toHaveTextContent(`4,${at}1`));
  }
  await pause(900);
  const reads = db.asked.slice(burst).filter((path) => path.startsWith("GET"));
  expect(db.asked.slice(burst).filter((path) => path.startsWith("PATCH"))).toHaveLength(10);
  expect(new Set(reads)).toEqual(new Set(["GET /api/references/tech-operations?tab=ter&q=SEH-2&limit=200"]));

  // another tab opens from what is already read; only what the edited contacts feed is asked for again
  const switched = db.asked.length;
  for (const label of [/^Коаксиальные разъёмы/, /^Монтажные провода/, /^Оболочки/, /^Средства измерений/, /^Аппликаторы/, /^Операции/]) {
    openDbTab(label);
    await pause(20);
    expect(screen.queryByText("Загрузка…"), String(label)).toBeNull();
  }
  await pause(600);
  expect(db.asked.slice(switched).sort()).toEqual(["GET /api/references/bases", "GET /api/references/tech-operations/crimp-codes", "GET /api/references/tech-operations/crimp-targets",
    "GET /api/techcards/connector-series"]);
});

it("REF-W11: leaving the section stops the reading of the base; a write after that reads nothing", async () => {
  const db = serve();
  const view = render(<ReferencesPage principal={admin} initialTab="ter" />);
  await waitFor(() => expect(db.asked.length).toBeGreaterThan(3));
  view.unmount();
  const left = db.asked.length;
  await pause(500);
  expect(db.asked.length).toBeLessThanOrEqual(left + 1); // at most what was already on its way
});

it("a save answered after another tab was opened does not stop that tab's list and touches none of its rows", async () => {
  const db = serve();
  render(<ReferencesPage principal={admin} initialTab="ter" />);
  await screen.findByText("SEH-1");
  await loaded();
  db.holdSave = true;
  typeInCell(cellOf("SEH-1", STRIP), "3,1");
  await waitFor(() => expect(db.held).toHaveLength(1));
  openDbTab(/^Наконечники/); // its list is read anew: the write forgot the reads
  await act(async () => { db.held.shift()!(); });
  await waitFor(() => expect(screen.queryByText("Загрузка…")).toBeNull());
  await pause(500);
  expect(screen.queryByText("SEH-1")).toBeNull();
  openDbTab(/^Терминалы/);
  await screen.findByText("SEH-1");
  await waitFor(() => expect(cellOf("SEH-1", STRIP)).toHaveTextContent("3,1"));
});

it("a refused cell shows the fresh value at once and keeps what was typed", async () => {
  const db = serve();
  render(<ReferencesPage principal={admin} initialTab="ter" />);
  await screen.findByText("SEH-1");
  await loaded();
  db.rows[0].fields[STRIP] = "9,9";
  typeInCell(cellOf("SEH-1", STRIP), "3,1");
  expect(await screen.findByText(/Ячейку уже поменяли/)).toBeInTheDocument();
  expect(within(cellOf("SEH-1", STRIP)).getByRole("textbox")).toHaveValue("3,1");
  fireEvent.keyDown(within(cellOf("SEH-1", STRIP)).getByRole("textbox"), { key: "Escape" });
  await waitFor(() => expect(cellOf("SEH-1", STRIP)).toHaveTextContent("9,9"));
});

it("REF-W11: a cable's cell reads the cables again (they carry their counts), not the terminals nor the equipment", async () => {
  const db = serve();
  render(<ReferencesPage principal={admin} initialTab="cab_multi" />);
  await screen.findByText("КМ 4x0,2");
  await loaded();
  const before = db.asked.length;
  typeInCell(cellOf("КМ 4x0,2", "Число жил"), "57");
  await pause(900);
  expect(db.asked.slice(before).sort()).toEqual(["GET /api/references/cables", "PATCH /api/references/tech-operations/k1"]);
});

it("a saved cell whose list does not come back says the list is the old one; the next good read takes the words away", async () => {
  const db = serve();
  render(<ReferencesPage principal={admin} initialTab="ter" />);
  await screen.findByText("SEH-1");
  await loaded();
  db.fail = "/api/references/tech-operations?tab=ter";
  typeInCell(cellOf("SEH-1", STRIP), "3,1");
  expect(await screen.findByText(/Список не перечитан, на экране прежний: База занята/)).toBeInTheDocument();
  expect(cellOf("SEH-1", STRIP)).toHaveTextContent("3,1"); // what was saved stays on the screen
  db.fail = "";
  typeInCell(cellOf("SEH-1", STRIP), "3,2");
  await waitFor(() => expect(screen.queryByText(/Список не перечитан/)).toBeNull(), { timeout: 3000 });
  expect(cellOf("SEH-1", STRIP)).toHaveTextContent("3,2");
});

it("an edited lug reads «Терминалы» again when that tab is opened: their groups are built over the lugs too", async () => {
  const db = serve();
  render(<ReferencesPage principal={admin} initialTab="lug" />);
  await screen.findByText("НКИ 1.5-4");
  await loaded();
  const before = db.asked.length;
  typeInCell(cellOf("НКИ 1.5-4", STRIP), "3,1");
  await pause(900);
  expect(db.asked.slice(before).filter((path) => path.includes("tab=ter"))).toEqual([]);
  openDbTab(/^Терминалы/);
  await screen.findByText("SEH-1");
  expect(db.asked.slice(before).filter((path) => path.includes("tab=ter"))).toHaveLength(1);
});

it("a list that does not come after a refusal leaves the one on the screen with its columns, and says so", async () => {
  const db = serve();
  render(<ReferencesPage principal={admin} initialTab="cab_multi" />);
  await screen.findByText("КМ 4x0,2");
  await loaded();
  const before = heads();
  expect(before.length).toBeGreaterThan(1);
  db.fail = "/api/references/cables";
  typeInCell(cellOf("КМ 4x0,2", "Число жил"), "57"); // refused: 409, then the list is asked for and fails
  expect(await screen.findByText(/Кабели и провода не прочитаны: База занята/)).toBeInTheDocument();
  expect(heads()).toEqual(before);
  expect(screen.getByText("КМ 4x0,2")).toBeInTheDocument();
  expect(screen.getByDisplayValue("57")).toBeInTheDocument();
  fireEvent.keyDown(screen.getByDisplayValue("57"), { key: "Escape" });

  // the record window of the terminals: the typed value and every field stay
  openDbTab(/^Терминалы/);
  fireEvent.click(await screen.findByText("SEH-1"));
  const fields = screen.getAllByRole("textbox").length;
  db.rows[0].fields[STRIP] = "9,9";
  db.fail = "/api/references/tech-operations?tab=ter";
  fireEvent.change(screen.getByRole("textbox", { name: STRIP }), { target: { value: "3,1" } });
  fireEvent.click(screen.getByRole("button", { name: /^Сохранить 1\sправку$/ }));
  expect(await screen.findByText(/Список не перечитан, на экране прежний: База занята/)).toBeInTheDocument();
  expect(screen.getAllByRole("textbox")).toHaveLength(fields);
  expect(screen.getByRole("textbox", { name: STRIP })).toHaveValue("3,1");
});

const pairs = (...list: Array<[string, string]>): ReferenceMaps => ({ suppliers: list.map(([key, value]) => ({ key, value })), countries: [], gost_awg: [] });

it("MISS-1: a save over a colleague's rows keeps the typed ones, takes the fresh rows under them and saves both", async () => {
  const db = serve([], pairs(["a.ru", "А"], ["b.ru", "Б"]));
  render(<ReferencesPage principal={admin} initialTab="suppliers" />);
  await screen.findByText("a.ru");
  db.maps = pairs(["a.ru", "АА"], ["b.ru", "Б"], ["чужой.рф", "Чужой"]); // the second tab
  typeInCell(screen.getByText("А", { selector: "td" }), "А2");
  typeInCell(screen.getByText("Б", { selector: "td" }), "Б2");
  fireEvent.click(screen.getByRole("button", { name: /^Сохранить 2\sправки/ }));
  const refusal = await screen.findByText("Не сохранено: пока вы правили, таблицу изменили.");
  expect(refusal.closest("[role=alert]")).toHaveTextContent("«a.ru»: было «А», стало «АА»");
  expect(refusal.closest("[role=alert]")).toHaveTextContent("добавлено «чужой.рф» → «Чужой»");
  expect(screen.getByText("Б2", { selector: "td" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^Сохранить/ })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Взять свежие строки, мои правки оставить" }));
  expect(await screen.findByText("чужой.рф")).toBeInTheDocument();
  expect(screen.getByText(/у коллеги «АА», у вас «А2»/)).toBeInTheDocument();
  expect(db.puts).toHaveLength(1); // the person saves, not the merge
  fireEvent.click(screen.getByRole("button", { name: /^Сохранить 2\sправки/ }));
  expect(await screen.findByText("Справочники сохранены целиком")).toBeInTheDocument();
  expect(db.maps.suppliers).toEqual(pairs(["a.ru", "А2"], ["b.ru", "Б2"], ["чужой.рф", "Чужой"]).suppliers);
  expect(hasUnsaved()).toBe(false);
});

it("MISS-1: the typed rows go only when the person says so", async () => {
  const db = serve([], pairs(["a.ru", "А"]));
  render(<ReferencesPage principal={admin} initialTab="suppliers" />);
  await screen.findByText("a.ru");
  db.maps = pairs(["a.ru", "АА"]);
  typeInCell(screen.getByText("А", { selector: "td" }), "А2");
  fireEvent.click(screen.getByRole("button", { name: /^Сохранить/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Отбросить мои правки" }));
  expect(await screen.findByText("АА", { selector: "td" })).toBeInTheDocument();
  expect(screen.queryByText("А2")).toBeNull();
  expect(screen.queryByRole("button", { name: /^Сохранить/ })).toBeNull();
});

it("REF-W16: «+ Запись» opens the new row's first cell, also under a search; a half-filled row is refused by its name", async () => {
  const db = serve([], pairs(["a.ru", "А"], ["b.ru", "Б"]));
  const seen = vi.fn();
  Element.prototype.scrollIntoView = seen;
  render(<ReferencesPage principal={admin} initialTab="suppliers" />);
  await screen.findByText("a.ru");
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "b.ru" } });
  await waitFor(() => expect(screen.queryByText("a.ru")).toBeNull());
  fireEvent.click(screen.getByRole("button", { name: "+ Запись" }));
  const input = await waitFor(() => screen.getAllByRole("row").at(-1)!.querySelector("td input") as HTMLInputElement);
  expect(input).not.toBeNull();
  expect(input).toHaveFocus();
  expect(seen).toHaveBeenCalled();
  fireEvent.change(input, { target: { value: "nokey.ru" } });
  fireEvent.keyDown(input, { key: "Enter" });
  await screen.findByText("nokey.ru");
  fireEvent.click(screen.getByRole("button", { name: /^Сохранить 1\sправку/ }));
  expect(await screen.findByRole("alert")).toHaveTextContent("строка «nokey.ru»: не заполнено «Поставщик»");
  expect(screen.getByText("nokey.ru").closest("tr")).toHaveClass("rf-row-half");
  expect(db.puts).toEqual([]);
  typeInCell(within(screen.getByText("nokey.ru").closest("tr")!).getAllByRole("cell")[1], "Поставщик Н");
  await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  fireEvent.click(screen.getByRole("button", { name: /^Сохранить/ }));
  await waitFor(() => expect(db.puts).toHaveLength(1));
});

it("REF-W12 / REF-W04: the equipment form says the refusal in its window and asks before it drops the input", async () => {
  serve();
  render(<ReferencesPage principal={admin} initialTab="ob" />);
  fireEvent.click(await screen.findByRole("button", { name: "+ Запись" }));
  const form = () => screen.getByRole("dialog", { name: "Правка оборудования" });
  await waitFor(() => expect(within(form()).getByLabelText("Инв. номер")).toHaveValue("ОБ.105"));
  expect(within(form()).getAllByRole("button").map((button) => button.textContent).filter((text) => /Отмена|Сохранить/.test(text ?? ""))).toEqual(["Отмена", "Сохранить запись"]);
  fireEvent.click(within(form()).getByRole("button", { name: "Сохранить запись" }));
  expect(await within(form()).findByRole("alert")).toHaveTextContent("Не сохранено: Наименование: заполните");
  expect(screen.getAllByRole("alert")).toHaveLength(1); // not in the banner of the page too
  // nothing typed (the number is the server's proposal): it closes at once, the refusal goes with it
  fireEvent.click(within(form()).getByRole("button", { name: "Отмена" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: "+ Запись" }));
  expect(within(form()).queryByRole("alert")).toBeNull();
  fireEvent.change(within(form()).getByLabelText("Наименование"), { target: { value: "Новый станок" } });
  expect(hasUnsaved()).toBe(true);
  fireEvent.keyDown(form(), { key: "Escape" });
  expect(await screen.findByText("Уйти без сохранения?")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Вернуться к правкам" }));
  expect(within(form()).getByLabelText("Наименование")).toHaveValue("Новый станок");
  fireEvent.click(within(form()).getByRole("button", { name: "Отмена" }));
  fireEvent.click(await screen.findByRole("button", { name: "Уйти без сохранения" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(hasUnsaved()).toBe(false);
});

it("REF-W13: the article first, the maker, series and pitch once in the heading; a contact sold by the bag is named by the bag article", async () => {
  serve([row("t1", "SEH-1"), row("t2", "", { [BAG]: "BEH-2", [STRIP]: "" })]);
  render(<ReferencesPage principal={admin} initialTab="ter" />);
  await screen.findByText("SEH-1");
  expect(heads().slice(0, 6)).toEqual(["Артикул контакта (катушка)", "Тип контакта", "Аппликатор", STRIP, "AWG", "Обжим: AWG │ по жиле, мм │ по изоляции, мм │ отрыв, Н"]);
  expect(blockLines()).toEqual(["JST EH серия EHR · шаг 2,5 мм · 2"]);
  expect(screen.getByText("пакет").closest("td")).toHaveTextContent("BEH-2 пакет");
  // an empty cell is «—» in every column (REF-W24)
  expect(within(screen.getByText("пакет").closest("tr")!).getAllByRole("cell").slice(0, 4).map((cell) => cell.textContent)).toEqual(["BEH-2 пакет", "гнездо", "—", "—"]);
});

it("the maker, name, series and pitch leave the screen, not the Excel file", () => {
  const plain = COLUMNS.map((key) => ({ key, title: fieldTitle(key), value: (record: TechOperationRecord) => record.fields[key] }));
  const made = terminalColumns(plain, COLUMNS);
  expect(made.filter((column) => column.hidden && column.export).map((column) => column.key)).toEqual(["Производитель", "Product Name", "Series", "Шаг разьема"]);
  // a list with no article column keeps them on the screen: nothing else names its rows
  expect(terminalColumns(plain.filter((column) => column.key !== REEL), COLUMNS.filter((key) => key !== REEL)).find((column) => column.key === "Series")?.hidden).toBeUndefined();
});

const OLD_HIDDEN = [CRIMP, "От AWG", "До AWG", "__source"];
const stored = (view: object) => window.localStorage.setItem("erp-table:db:ter", JSON.stringify(view));

it("REF-W13: a copy of the old default gives way to the new one; a view a person set stays, column by column", async () => {
  serve();
  const known = [...COLUMNS, "__crimp", "__awg", "__source"];
  stored({ hidden: OLD_HIDDEN, known, sort: null, preset: "", foldedBlocks: ["JST GH"] });
  const first = render(<ReferencesPage principal={admin} initialTab="ter" />);
  await screen.findByText("SEH-1");
  expect(heads()).not.toContain("Производитель");
  expect(JSON.parse(window.localStorage.getItem("erp-table:db:ter")!).foldedBlocks).toEqual(["JST GH"]);
  first.unmount();

  // «Производитель» turned on afterwards is a choice: it is not taken for the old default at the next opening
  stored({ hidden: OLD_HIDDEN, known, layout: "article-first" });
  const second = render(<ReferencesPage principal={admin} initialTab="ter" />);
  await screen.findByText("SEH-1");
  expect(heads()).toContain("Производитель");
  second.unmount();

  // an order of one's own, or another set of columns
  for (const own of [{ hidden: OLD_HIDDEN, known, order: ["Производитель", ...known.filter((key) => key !== "Производитель")] }, { hidden: [...OLD_HIDDEN, STRIP], known }]) {
    stored(own);
    const view = render(<ReferencesPage principal={admin} initialTab="ter" />);
    await screen.findByText("SEH-1");
    expect(heads()).toContain("Производитель");
    expect(heads().includes(STRIP)).toBe(!own.hidden.includes(STRIP));
    if ("order" in own) expect(heads()[0]).toBe("Производитель");
    view.unmount();
  }
});

it("REF-W13: one rare column switched on in «Колонки» is the person's view: it stays on; the untouched copy gives way", async () => {
  // 21 contacts, the bag article in one of them: the table hides such a column by itself
  serve(Array.from({ length: 21 }, (_, at) => row(`t${at}`, `SEH-${at + 100}`, { [BAG]: at === 0 ? "BEH-1" : "" })));
  const known = [...COLUMNS, "__crimp", "__awg", "__source"];
  const open = async () => { const view = render(<ReferencesPage principal={admin} initialTab="ter" />); await screen.findByText("SEH-100"); return view; };
  stored({ hidden: OLD_HIDDEN, known });
  const own = await open();
  expect(heads()).toContain("Артикул контакта (пакет)");
  expect(heads()).toContain("Производитель");
  own.unmount();
  stored({ hidden: [...OLD_HIDDEN, BAG], known });
  await open();
  expect(heads()).not.toContain("Артикул контакта (пакет)");
  expect(heads()).not.toContain("Производитель");
});

it("REF-W13: a rare own column is hidden by the table only for a person who may not remove it: his view is told from the old default by that", async () => {
  const reader: Principal = { ...admin, roles: ["foreman"], access_level: "foreman", permissions: { erpref: "view" } };
  const db = serve(Array.from({ length: 21 }, (_, at) => row(`t${at}`, `SEH-${at + 100}`, { Полка: at === 0 ? "А-1" : "" })));
  db.own = ["Полка"];
  const known = [...COLUMNS, "Полка", "__crimp", "__awg", "__source"];
  const shown = async (principal: Principal, hidden: string[]) => {
    stored({ hidden, known });
    const view = render(<ReferencesPage principal={principal} initialTab="ter" />);
    await screen.findByText("SEH-100");
    const found = heads();
    view.unmount();
    return ["Производитель", "Полка"].filter((title) => found.includes(title));
  };
  expect(await shown(reader, [...OLD_HIDDEN, "Полка"])).toEqual([]); // untouched: the new default
  expect(await shown(reader, OLD_HIDDEN)).toEqual(["Производитель", "Полка"]); // he switched it on: his view stays
  expect(await shown(admin, OLD_HIDDEN)).toEqual(["Полка"]); // the table never hid it from the editor: untouched
  expect(await shown(admin, [...OLD_HIDDEN, "Полка"])).toEqual(["Производитель"]); // the editor switched it off: his view
});

it("REF-W13: the view saved for everybody stands as it was saved, its order and its columns", async () => {
  const db = serve();
  const order = ["Производитель", "Шаг разьема", REEL, "До AWG", "От AWG", "__crimp"];
  db.view = { ter: [...order.map((key) => ({ key, visible: true })), ...COLUMNS.filter((key) => !order.includes(key)).map((key) => ({ key, visible: false })), { key: "__awg", visible: false }] };
  render(<ReferencesPage principal={admin} initialTab="ter" />);
  await screen.findByText("SEH-1");
  await waitFor(() => expect(heads()).toEqual(["Производитель", "Шаг разъёма, мм", "Артикул контакта (катушка)", "До AWG", "От AWG", "Обжим: AWG │ по жиле, мм │ по изоляции, мм │ отрыв, Н"]));
});
