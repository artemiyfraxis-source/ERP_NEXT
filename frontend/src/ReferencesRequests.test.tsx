import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ReferencesPage } from "./ReferencesPage";
import type { Principal, TechOperationRecord } from "./api";
import type { DbTab } from "./referenceTabs";
import { listHeads } from "./test/blocks";
import { openDbTab } from "./test/dbTabs";

/* «База данных»: what is read when the section opens and after every kind of edit (27.12.2026). The base is ~32 lists, 7 MB:
   no successful edit of a row reads it whole again, and the screen shows what the server stored. */

const admin: Principal = {
  user: { id: "10000000-0000-0000-0000-000000000001", email: "admin@example.test", name: "Администратор", department: "ERP" },
  roles: ["admin"], access_level: "admin", permissions: { erpref: "edit", erptctpl: "edit", procurement: "edit" },
};
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

const REEL = "Артикул контакта (REEL)";
const STRIP = "Длина зачистки, мм";
type Row = TechOperationRecord & { archived?: boolean; card?: unknown; group?: string; group_order?: number };
const record = (id: string, tab: string, fields: Record<string, string>): Row => ({ id, tab: tab as Row["tab"], display_text: Object.values(fields)[0], source_sheet: "", fields });
const COLUMNS: Record<string, string[]> = {
  ter: ["Производитель", "Series", REEL, STRIP], lug: ["Product Name", REEL, STRIP], coax: ["Артикул", "Тип/Серия", "Провод", "Производитель", "Ссылка"],
  mat: ["Наименование", "Группа", "Поставщик"], ob: ["Тип", "Инв. номер", "Наименование"],
};

/** A small base that stores what is written, as the server does. */
function base() {
  const rows: Row[] = [
    record("t1", "ter", { Производитель: "JST", Series: "EHR", [REEL]: "SEH-1", [STRIP]: "2,2" }), record("t2", "ter", { Производитель: "JST", Series: "EHR", [REEL]: "SEH-2", [STRIP]: "2,2" }),
    record("l1", "lug", { "Product Name": "НКИ", [REEL]: "НКИ 1.5-4", [STRIP]: "6" }),
    record("c1", "coax", { Артикул: "S-1", "Тип/Серия": "SMA male", Провод: "RG316", Производитель: "Завод", Ссылка: "" }), record("c2", "coax", { Артикул: "S-1", "Тип/Серия": "SMA male", Провод: "RG58", Производитель: "Завод", Ссылка: "" }),
    record("m1", "mat", { Наименование: "Припой ПОС61", Группа: "припой/флюс", Поставщик: "Альфа" }), record("m2", "mat", { Наименование: "Флюс ЛТИ", Группа: "припой/флюс", Поставщик: "Гамма" }),
    record("o1", "ob", { Тип: "Оборудование", "Инв. номер": "ОБ.104", Наименование: "Станок" }),
    record("k1", "cab_multi", { Марка: "КМ 4x0,2", "Число жил": "4" }),
  ];
  const db = { rows, asked: [] as string[], hold: "", refuse: "", held: [] as Array<() => void> };
  let made = 0;
  const shown = (row: Row, whole: boolean): Row => ({ ...structuredClone(row),
    ...(row.tab === "ter" || row.tab === "lug" ? { card: { article: row.fields[REEL], maker: row.fields["Производитель"] ?? "", series: row.fields.Series ?? "", strip: row.fields[STRIP] } } : {}),
    // the groups of the contacts are built over the lugs too (terminal_groups.py): here a lug's strip length names them
    ...(row.tab === "ter" && whole ? { group: `JST ${row.fields.Series}${rows.some((item) => item.tab === "lug" && item.fields[STRIP] === "7") ? " новая" : ""}`, group_order: 0 } : {}) });
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = new URL(String(input), "http://erp");
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : null;
    db.asked.push(`${method} ${url.pathname.replace("/api/", "")}${decodeURIComponent(url.search)}`);
    const answer = () => {
      const [, id, action] = /^\/api\/references\/tech-operations\/([^/]+)(?:\/(.+))?$/.exec(url.pathname) ?? [];
      const row = db.rows.find((item) => item.id === id);
      if (row && method === "PATCH") {
        const mine = body.edits.every((edit: { field: string; old: string }) => (row.fields[edit.field] ?? "") === edit.old);
        if (!mine) return json({ detail: "запись уже поменяли" }, 409);
        for (const edit of body.edits) {
          row.fields[edit.field] = edit.value;
          // a property of a coax connector goes to every row of its article (application.py `_same_article`)
          if (row.tab === "coax" && edit.field !== "Ссылка") for (const other of db.rows) if (other.tab === "coax" && other.fields["Артикул"] === row.fields["Артикул"]) other.fields[edit.field] = edit.value;
        }
        return json(row);
      }
      if (row && action === "archive" && method === "POST") { row.archived = true; return json({ id, tab: row.tab, archived: true, reason: body.reason }); }
      if (row && action === "unarchive" && method === "POST") { row.archived = false; return json({ id, tab: row.tab, archived: false, reason: body.reason }); }
      if (action === "usage") return json({ places: [], total: 0, complete: true });
      if (action === "return-plan") return json({ brought: [] });
      if (action === "reissue") return json({ cards: [], total: 0, checked: 0, more: 0, twin: "", auto: true, touches: false });
      if (url.pathname === "/api/references/tech-operations" && method === "POST") {
        const fresh = record(`new${++made}`, body.tab, body.fields);
        db.rows.push(fresh);
        return json(fresh, 201);
      }
      if (url.pathname === "/api/references/tech-operations") {
        const tab = url.searchParams.get("tab")!;
        const word = url.searchParams.get("q") ?? "";
        const own = db.rows.filter((item) => item.tab === tab && Object.values(item.fields).join(" ").includes(word));
        const listed = own.filter((item) => url.searchParams.has("include_archived") || !item.archived);
        return json({ metadata: null, columns: COLUMNS[tab] ?? [], archived_count: own.filter((item) => item.archived).length, records: listed.map((item) => shown(item, !word)) });
      }
      if (url.pathname === "/api/references/cables") {
        const cables = db.rows.filter((item) => item.tab === "cab_multi" && !item.archived);
        return json({ columns: ["Марка", "Число жил"], gauges: [], counts: { coax: 0, wire: 0, multi: cables.length, lan: 0 },
          archived_counts: { multi: db.rows.filter((item) => item.tab === "cab_multi" && item.archived).length },
          rows: cables.map((item) => ({ id: item.id, kind: "multi", auto_kind: "multi", reason: "", manual: false, cable: item.fields["Марка"], dia: null, dia_hint: null, record: item })) });
      }
      if (url.pathname.endsWith("/equipment-number")) return json({ inventory: "ОБ.105", row: "1" });
      if (url.pathname === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [], can_edit: { suppliers: true } });
      if (url.pathname === "/api/references/coverings") return json({ rows: [], titles: {}, kinds: {} });
      if (url.pathname === "/api/references/instruments") return json({ instruments: [], count: 0, quantity: 0, custom_columns: [] });
      return json({ bases: [], views: {}, can_edit: false, items: [], series: [], match: null, records: [], owners: {}, by_code: {}, models: [], screen_groups: [], ids: [], technician_ids: [], entries: [], rows: [], links: [] });
    };
    if (db.refuse && method !== "GET" && url.pathname.includes(db.refuse)) return json({ detail: "Не записано ничего — отклонено полей: 1; запись уже поменяли — откройте её заново" }, 409);
    if (db.hold && `${method} ${url.pathname}${url.search}`.includes(db.hold)) return new Promise<Response>((resolve) => { const ready = answer(); db.held.push(() => resolve(ready)); });
    return answer();
  });
  return db;
}

const pause = (ms: number) => act(() => new Promise<void>((resolve) => { setTimeout(resolve, ms); }));
const loaded = () => waitFor(() => expect(screen.queryByText("Загрузка базы…")).toBeNull());
afterEach(() => { cleanup(); vi.restoreAllMocks(); window.localStorage.clear(); window.history.replaceState({}, "", "/"); });

const rowOf = (text: string) => screen.getAllByText(text)[0].closest("tr")!;
const cellOf = (text: string, column: string) => within(rowOf(text)).getAllByRole("cell")[listHeads().map((head) => head.textContent?.trim()).indexOf(column)] as HTMLElement;
function typeInCell(cell: HTMLElement, value: string) {
  fireEvent.click(cell);
  fireEvent.keyDown(cell, { key: "Enter" });
  const input = within(cell).getByRole("textbox");
  fireEvent.change(input, { target: { value } });
  fireEvent.keyDown(input, { key: "Enter" });
}
function pasteInto(cell: HTMLElement, text: string) {
  fireEvent.click(cell);
  const paste = new Event("paste", { bubbles: true, cancelable: true }) as Event & { clipboardData: { getData: () => string } };
  Object.defineProperty(paste, "clipboardData", { value: { getData: () => text } });
  fireEvent(cell, paste);
}
const letGo = (db: ReturnType<typeof base>) => act(async () => { db.hold = ""; db.held.splice(0).forEach((answer) => answer()); });
const dialog = () => screen.getByRole("dialog");
const type = (label: string | RegExp, value: string) => fireEvent.change(within(dialog()).getByRole("textbox", { name: label }), { target: { value } });
const press = (name: string | RegExp) => fireEvent.click(within(dialog()).getByRole("button", { name }));
async function archive(text: string) {
  fireEvent.click(screen.getAllByText(text)[0]);
  fireEvent.click(await screen.findByRole("button", { name: "В архив…" }));
  fireEvent.change(await screen.findByLabelText("Причина"), { target: { value: "дубль" } });
  await pause(30);
  fireEvent.click(screen.getByRole("button", { name: "В архив" }));
  await screen.findByText(/перенесена в архив/);
}

// What each kind of edit reads after it is taken, exactly: nothing where the answer says all; the rows of the article; the
// table's own list where the server alone knows the rest (a new row, the archive, the groups, the cables). Never the base.
type Kind = [name: string, tab: DbTab, before: string, run: () => Promise<void> | void, reads: string[], after: () => void];
const LIST = (tab: string) => `GET references/tech-operations?tab=${tab}&limit=5000`;
const ROWS = (tab: string, article: string) => `GET references/tech-operations?tab=${tab}&q=${article}&limit=200`;
const BASES = "GET references/bases";
const CABLES = "GET references/cables";
// the numbers of the equipment tabs are counted from the family, not from «bases»
const EQUIPMENT = [LIST("ob"), "GET references/tech-operations?tab=ob&limit=5000&family=true", "GET references/tech-operations?tab=op&include_archived=true&limit=5000",
  "GET references/equipment-models", "GET references/equipment-links/report", "GET references/equipment-shown", "GET references/equipment-setup-by", "GET references/tech-operations/crimp-codes"];

const KINDS: Kind[] = [
  ["a cell of a terminal", "ter", "SEH-1", () => typeInCell(cellOf("SEH-1", STRIP), "3,1"), [ROWS("ter", "SEH-1")], () => expect(cellOf("SEH-1", STRIP)).toHaveTextContent("3,1")],
  ["the window of a terminal", "ter", "SEH-1", () => { fireEvent.click(screen.getByText("SEH-1")); type(STRIP, "3,1"); press(/^Сохранить 1/); }, [ROWS("ter", "SEH-1")],
    () => expect(cellOf("SEH-1", STRIP)).toHaveTextContent("3,1")],
  ["the series of a terminal (its group is the server's)", "ter", "SEH-1", () => { fireEvent.click(screen.getByText("SEH-1")); type("Серия", "XHP"); press(/^Сохранить 1/); }, [LIST("ter")],
    () => expect(screen.getByRole("button", { name: /JST XHP/ })).toBeInTheDocument()],
  ["a new terminal", "ter", "SEH-1", () => { fireEvent.click(screen.getByRole("button", { name: "+ Запись" })); type(/^Серия/, "EHR"); type(/катушка/, "SEH-3"); press("Сохранить запись"); }, [BASES, LIST("ter")],
    () => expect(screen.getByText("SEH-3")).toBeInTheDocument()],
  ["a terminal into the archive", "ter", "SEH-1", () => archive("SEH-1"), [BASES, LIST("ter")], () => expect(screen.queryByText("SEH-1")).toBeNull()],
  ["a cell of a lug", "lug", "НКИ 1.5-4", () => typeInCell(cellOf("НКИ 1.5-4", STRIP), "7"), [ROWS("lug", "НКИ+1.5-4")], () => expect(cellOf("НКИ 1.5-4", STRIP)).toHaveTextContent("7")],
  ["a connector's own cell", "coax", "RG316", () => { fireEvent.click(screen.getByText("RG316")); type("Ссылка", "https://example.test/1"); press(/^Сохранить 1/); }, [],
    () => { fireEvent.click(screen.getByText("RG316")); expect(within(dialog()).getByRole("textbox", { name: "Ссылка" })).toHaveValue("https://example.test/1"); }],
  ["a connector's property: the server writes it to every row of the article", "coax", "RG316", () => { fireEvent.click(screen.getByText("RG316")); type("Производитель", "Другой"); press(/^Сохранить 1/); }, [ROWS("coax", "S-1")],
    () => expect(screen.getAllByText("Другой")).toHaveLength(2)],
  ["a cell of a consumable", "mat_use", "Припой ПОС61", () => typeInCell(cellOf("Припой ПОС61", "Поставщик"), "Бета"), [], () => expect(cellOf("Припой ПОС61", "Поставщик")).toHaveTextContent("Бета")],
  ["a new consumable", "mat_use", "Припой ПОС61", () => { fireEvent.click(screen.getByRole("button", { name: "+ Запись" })); type(/^Наименование/, "Флюс ФКСп"); press("Сохранить запись"); }, [BASES, LIST("mat")],
    () => expect(screen.getByText("Флюс ФКСп")).toBeInTheDocument()],
  ["a cell of a cable", "cab_multi", "КМ 4x0,2", () => typeInCell(cellOf("КМ 4x0,2", "Число жил"), "57"), [CABLES], () => expect(cellOf("КМ 4x0,2", "Число жил")).toHaveTextContent("57")],
  ["a new cable", "cab_multi", "КМ 4x0,2", () => { fireEvent.click(screen.getByRole("button", { name: "+ Запись" })); type(/^Марка/, "КМ 5x0,2"); press("Сохранить запись"); }, [CABLES],
    () => expect(screen.getByText("КМ 5x0,2")).toBeInTheDocument()],
  ["a cable into the archive", "cab_multi", "КМ 4x0,2", () => archive("КМ 4x0,2"), [CABLES], () => expect(screen.queryByText("КМ 4x0,2")).toBeNull()],
  ["a new machine", "ob", "ОБ.104", async () => { fireEvent.click(screen.getByRole("button", { name: "+ Запись" })); await waitFor(() => expect(within(dialog()).getByLabelText("Инв. номер")).toHaveValue("ОБ.105"));
    fireEvent.change(within(dialog()).getByLabelText("Наименование"), { target: { value: "Пресс" } }); press("Сохранить запись"); }, EQUIPMENT, () => expect(screen.getByText("Пресс")).toBeInTheDocument()],
];
// what a window reads about its own record before anything is written
const OWN = /references\/(stock-links|tech-operations\/[^/]+\/(usage|return-plan|reissue))|equipment-number/;

it.each(KINDS)("%s: only its own table is read, the screen shows the stored value", async (_name, tab, before, run, reads, after) => {
  const db = base();
  render(<ReferencesPage principal={admin} initialTab={tab} />);
  await screen.findAllByText(before);
  await loaded();
  const from = db.asked.length;
  await run();
  await waitFor(() => expect(db.asked.slice(from).filter((path) => !path.startsWith("GET"))).toHaveLength(1));
  await pause(900);
  const asked = db.asked.slice(from).filter((path) => path.startsWith("GET") && !OWN.test(path)).map((path) => path.replace(/ (?=1\.5-4&)/, "+"));
  expect([...asked].sort()).toEqual([...reads].sort());
  after();
}, 15_000);

/* A list is patched from an answer and kept for the next visit only while it knows of every write of its table. */

it.each([
  ["a consumable added", "mat_use", "Флюс ЛТИ", "Поставщик", "mat", () => { fireEvent.click(screen.getByRole("button", { name: "+ Запись" })); type(/^Наименование/, "Припой новый"); press("Сохранить запись"); },
    () => expect(screen.getByText("Припой новый")).toBeInTheDocument()],
  ["a consumable archived", "mat_use", "Флюс ЛТИ", "Поставщик", "mat", () => archive("Припой ПОС61"), () => expect(screen.queryByText("Припой ПОС61")).toBeNull()],
  ["a terminal added", "ter", "SEH-2", STRIP, "ter", () => { fireEvent.click(screen.getByRole("button", { name: "+ Запись" })); type(/^Серия/, "EHR"); type(/катушка/, "SEH-3"); press("Сохранить запись"); },
    () => expect(screen.getByText("SEH-3")).toBeInTheDocument()],
  ["a terminal archived", "ter", "SEH-2", STRIP, "ter", () => archive("SEH-1"), () => expect(screen.queryByText("SEH-1")).toBeNull()],
] as Array<[string, DbTab, string, string, string, () => Promise<void> | void, () => void]>)("%s, and a cell edited while the list is on its way: both are there, also after another tab", async (_name, tab, text, column, table, first, after) => {
  const db = base();
  render(<ReferencesPage principal={admin} initialTab={tab} />);
  await screen.findByText(text);
  await loaded();
  db.hold = `GET /api/references/tech-operations?tab=${table}&limit=5000`;
  await first();
  await waitFor(() => expect(db.held).toHaveLength(1)); // asked for before the next save
  typeInCell(cellOf(text, column), "5,5");
  await waitFor(() => expect(cellOf(text, column)).toHaveTextContent("5,5"));
  await letGo(db);
  await pause(900);
  after();
  expect(cellOf(text, column)).toHaveTextContent("5,5");
  openDbTab(/^Наконечники/);
  await screen.findByText("НКИ 1.5-4");
  openDbTab(tab === "ter" ? /^Терминалы/ : /^Расходники|^Припо/);
  await screen.findByText(text);
  after();
  expect(cellOf(text, column)).toHaveTextContent("5,5");
}, 15_000);

it("a connector added, and another edited in its window while the list is on its way: both are there", async () => {
  const db = base();
  render(<ReferencesPage principal={admin} initialTab="coax" />);
  await screen.findByText("RG316");
  await loaded();
  db.hold = "GET /api/references/tech-operations?tab=coax&limit=5000";
  fireEvent.click(screen.getByRole("button", { name: "+ Запись" }));
  type(/^Артикул/, "S-9");
  press("Сохранить запись");
  await waitFor(() => expect(db.held).toHaveLength(1));
  fireEvent.click(screen.getByText("RG316"));
  type("Ссылка", "https://example.test/1");
  press(/^Сохранить 1/);
  await waitFor(() => expect(db.asked.some((path) => path.startsWith("PATCH"))).toBe(true));
  await letGo(db);
  await pause(900);
  expect(screen.getByText("S-9")).toBeInTheDocument();
  openDbTab(/^Терминалы/);
  await screen.findByText("SEH-1");
  openDbTab(/^Коаксиальные разъёмы/);
  expect(await screen.findByText("S-9")).toBeInTheDocument();
});

it("a column pasted over a colleague's change: the refused cell shows his value, the others are written, nothing old is kept", async () => {
  const db = base();
  render(<ReferencesPage principal={admin} initialTab="mat_use" />);
  await screen.findByText("Припой ПОС61");
  await loaded();
  db.rows.find((item) => item.id === "m1")!.fields["Поставщик"] = "Коллега"; // the first of the two cells
  const from = db.asked.length;
  pasteInto(cellOf("Припой ПОС61", "Поставщик"), "Бета\r\nДельта\r\n");
  expect(await screen.findByText(/Не записано 1 из 2/)).toBeInTheDocument();
  await pause(600);
  expect(db.asked.slice(from)).toContain(LIST("mat"));
  const both = () => { expect(cellOf("Припой ПОС61", "Поставщик")).toHaveTextContent("Коллега"); expect(cellOf("Флюс ЛТИ", "Поставщик")).toHaveTextContent("Дельта"); };
  both();
  openDbTab(/^Наконечники/);
  await screen.findByText("НКИ 1.5-4");
  openDbTab(/^Расходники|^Припо/);
  await screen.findByText("Припой ПОС61");
  both();
});

it("a lug's save answered while «Терминалы» are being read: the groups are the new ones", async () => {
  const db = base();
  render(<ReferencesPage principal={admin} initialTab="ter" />);
  await screen.findByText("SEH-1");
  await loaded();
  openDbTab(/^Наконечники/);
  await screen.findByText("НКИ 1.5-4");
  db.hold = "PATCH";
  typeInCell(cellOf("НКИ 1.5-4", STRIP), "7");
  await waitFor(() => expect(db.held).toHaveLength(1));
  // the server has not written it yet for the reading below
  const lug = db.rows.find((item) => item.id === "l1")!;
  lug.fields[STRIP] = "6";
  openDbTab(/^Терминалы/);
  await screen.findByRole("button", { name: /JST EHR/ });
  lug.fields[STRIP] = "7";
  await letGo(db);
  expect(await screen.findByRole("button", { name: /JST EHR новая/ }, { timeout: 3000 })).toBeInTheDocument();
});

it.each([
  ["a terminal's cell", "ter", "SEH-1", () => typeInCell(cellOf("SEH-1", STRIP), "3,1"), LIST("ter")],
  ["a terminal's window", "ter", "SEH-1", () => { fireEvent.click(screen.getByText("SEH-1")); type(STRIP, "3,1"); press(/^Сохранить 1/); }, LIST("ter")],
  ["a lug's cell", "lug", "НКИ 1.5-4", () => typeInCell(cellOf("НКИ 1.5-4", STRIP), "8"), LIST("lug")],
  ["a consumable's cell", "mat_use", "Припой ПОС61", () => typeInCell(cellOf("Припой ПОС61", "Поставщик"), "Бета"), LIST("mat")],
  ["a consumable's window", "mat_use", "Припой ПОС61", () => { fireEvent.click(screen.getByText("Припой ПОС61")); type("Поставщик", "Бета"); press(/^Сохранить 1/); }, LIST("mat")],
  ["a connector's window", "coax", "RG316", () => { fireEvent.click(screen.getByText("RG316")); type("Производитель", "Бета"); press(/^Сохранить 1/); }, LIST("coax")],
  ["a cable's cell", "cab_multi", "КМ 4x0,2", () => typeInCell(cellOf("КМ 4x0,2", "Число жил"), "57"), CABLES],
  ["a cable's window", "cab_multi", "КМ 4x0,2", () => { fireEvent.click(screen.getByText("КМ 4x0,2")); type("Число жил", "57"); press(/^Сохранить 1/); }, CABLES],
] as Array<[string, DbTab, string, () => void, string]>)("409 on %s: the list is read again", async (_name, tab, text, run, list) => {
  const db = base();
  render(<ReferencesPage principal={admin} initialTab={tab} />);
  await screen.findAllByText(text);
  await loaded();
  db.refuse = "/tech-operations/";
  const from = db.asked.length;
  run();
  await waitFor(() => expect(db.asked.slice(from)).toContain(list), { timeout: 3000 });
  await pause(600);
  expect(db.asked.slice(from).filter((path) => path === list)).toHaveLength(1); // once
});

it("cables: the answer asked for before a newer save does not take the newer rows back", async () => {
  const db = base();
  render(<ReferencesPage principal={admin} initialTab="cab_multi" />);
  await screen.findByText("КМ 4x0,2");
  await loaded();
  db.hold = "GET /api/references/cables";
  typeInCell(cellOf("КМ 4x0,2", "Число жил"), "57");
  await waitFor(() => expect(db.held).toHaveLength(1));
  const early = db.held.shift()!; // holds «57»
  db.rows.find((item) => item.id === "k1")!.fields["Число жил"] = "58"; // the next save, answered first
  db.hold = "";
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "+ Запись" })); });
  type(/^Марка/, "КМ 5x0,2");
  press("Сохранить запись");
  await screen.findByText("КМ 5x0,2");
  await act(async () => { early(); });
  await pause(50);
  expect(screen.getByText("КМ 5x0,2")).toBeInTheDocument();
  expect(cellOf("КМ 4x0,2", "Число жил")).toHaveTextContent("58");
});

it("«Вернуть из архива» reads the table and its archive, not the base", async () => {
  const db = base();
  db.rows[0].archived = true;
  render(<ReferencesPage principal={admin} initialTab="ter" />);
  await screen.findByText("SEH-2");
  await loaded();
  fireEvent.click(screen.getByRole("button", { name: "Архив · 1" }));
  fireEvent.click(await screen.findByRole("button", { name: "Вернуть из архива" }));
  fireEvent.change(await screen.findByLabelText("Причина"), { target: { value: "нужна" } });
  await pause(30);
  const from = db.asked.length;
  fireEvent.click(within(dialog()).getByRole("button", { name: "Вернуть из архива" }));
  await screen.findByText(/возвращена из архива/);
  await pause(900);
  expect(db.asked.slice(from).filter((path) => path.startsWith("GET")).sort()).toEqual([BASES, "GET references/tech-operations?tab=ter&include_archived=true&limit=5000", LIST("ter")]);
  fireEvent.click(screen.getByRole("button", { name: /^Архив · 0/ }));
  expect(await screen.findByText("SEH-1")).toBeInTheDocument();
});

it("a refused save reads the list again and shows the colleague's value", async () => {
  const db = base();
  render(<ReferencesPage principal={admin} initialTab="ter" />);
  await screen.findByText("SEH-1");
  await loaded();
  db.rows[0].fields[STRIP] = "9,9";
  const from = db.asked.length;
  typeInCell(cellOf("SEH-1", STRIP), "3,1");
  expect(await screen.findByText(/Ячейку уже поменяли/)).toBeInTheDocument();
  expect(db.asked.slice(from)).toContain(LIST("ter"));
  fireEvent.keyDown(within(cellOf("SEH-1", STRIP)).getByRole("textbox"), { key: "Escape" });
  await waitFor(() => expect(cellOf("SEH-1", STRIP)).toHaveTextContent("9,9"));
});

it("a tab left before its saved row was read opens with the stored rows, card and all", async () => {
  const db = base();
  render(<ReferencesPage principal={admin} initialTab="ter" />);
  await screen.findByText("SEH-1");
  await loaded();
  typeInCell(cellOf("SEH-1", STRIP), "3,1");
  await waitFor(() => expect(cellOf("SEH-1", STRIP)).toHaveTextContent("3,1"));
  openDbTab(/^Наконечники/); // before the 400 ms of the row's own reading
  await screen.findByText("НКИ 1.5-4");
  const from = db.asked.length;
  openDbTab(/^Терминалы/);
  await screen.findByText("SEH-1");
  await pause(500);
  expect(cellOf("SEH-1", STRIP)).toHaveTextContent("3,1");
  // the list came whole with this visit or was already read in the background: never the half-known one
  expect(db.asked.slice(0).filter((path) => path === LIST("ter")).length).toBe(2);
  expect(db.asked.slice(from).filter((path) => path.includes("&q="))).toEqual([]);
});

it("the open tab's lists are read alone and first; a tab opened meanwhile does not wait for them", async () => {
  const db = base();
  db.hold = "/api/references/cables";
  render(<ReferencesPage principal={admin} initialTab="cab_wire" />);
  await pause(60);
  expect(db.asked.filter((path) => !path.includes("column-views")).sort()).toEqual([BASES, CABLES]);
  openDbTab(/^Терминалы/);
  expect(await screen.findByText("SEH-1")).toBeInTheDocument();
  expect(screen.getByText("Загрузка базы…")).toBeInTheDocument();
  db.held.splice(0).forEach((answer) => answer());
  await loaded();
  const counts = new Map<string, number>();
  for (const path of db.asked) counts.set(path, (counts.get(path) ?? 0) + 1);
  expect([...counts].filter(([, count]) => count > 1)).toEqual([]); // and every list once
});
