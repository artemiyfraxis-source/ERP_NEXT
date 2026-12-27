import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { identityApi, referencesApi, type CableKind, type CableRow, type CablesResult } from "./api";
import { numberProblems } from "./cableNumbers";
import { CableTable, kindSelect } from "./CableTables";
import { GaugeTable, HookupWireTable } from "./CableStructure";

/* Окно записи кабеля и провода (REF-W01, W04, W09, W14, MISS-references-2/3): одна запись — один запрос; отказ любой
   части оставляет окно с введённым и ошибкой у поля; Esc, × и «Отмена» спрашивают, когда что-то введено. */

const COLUMNS = ["Марка", "Тип провода", "AWG", "Число жил", "Наружный диаметр, мм", "Производители", "Ссылка на datasheet"];
const row = (id: string, kind: CableKind, fields: Record<string, string>, more: Partial<CableRow> = {}): CableRow => ({
  id, kind, auto_kind: kind, reason: "по типу", manual: false, cable: fields["Марка"], dia: null, dia_hint: null,
  record: { id, tab: "prov", display_text: fields["Марка"], source_sheet: "БД.ПРОВ", fields }, ...more });
const dia = { id: "d1", cable: "ТЕСТ-316", D1: "0,5", D2: "1,5", D3: "2" };
const hookup = { series: "ПРОБА", gauge_id: "g20", insulation: "ПВХ", outer_d_mm: 1.6, voltage_v: 300, temp_min_c: -40, temp_max_c: 80 };
const GAUGES = [{ id: "g20", awg: "20", section_mm2: 0.5, conductor_d_mm: 0.8, strands: "", label: "20 AWG · 0,5 мм²", wires: 1 },
  { id: "g07", awg: "", section_mm2: 0.07, conductor_d_mm: null, strands: "", label: "0,07 мм²", wires: 0 },
  { id: "g22", awg: "22", section_mm2: 0.35, conductor_d_mm: 0.64, strands: "", label: "22 AWG · 0,35 мм²", wires: 0 }];
const G20 = "20 AWG · 0,5 мм² · жила Ø 0,8 мм"; // the window holds «Сечение» by its words, the id goes to the server
const START: CableRow[] = [
  row("c1", "coax", { "Марка": "ТЕСТ-316", "Тип провода": "коаксиальный", "Наружный диаметр, мм": "2,5", "Производители": "Завод" }, { dia }),
  row("m1", "multi", { "Марка": "ТЕСТ 4x0,5", "Тип провода": "многожильный", "AWG": "22", "Число жил": "4", "Наружный диаметр, мм": "", "Производители": "Завод",
    "Ссылка на datasheet": "https://example.test/d.pdf" }),
  row("l1", "lan", { "Марка": "ТЕСТ Cat5e", "Тип провода": "витая пара (LAN)", "AWG": "24", "Категория": "Cat5e" }),
  row("w2", "wire", { "Марка": "ПРОБА 1,0", "Тип провода": "монтажный", "Цвет": "", "Производители": "" }, { hookup: { ...hookup, gauge_id: "g22" } }),
  row("w1", "wire", { "Марка": "ПРОБА 0,5", "Тип провода": "монтажный", "Цвет": "белый", "Производители": "Завод" }, { hookup }),
];
type Refusal = { status: number; body: Record<string, unknown> };
type Call = { path: string; method: string; body: Record<string, any> }; // eslint-disable-line @typescript-eslint/no-explicit-any
let calls: Call[];
let answers: Array<Refusal | Record<string, unknown>>;

beforeEach(() => {
  window.localStorage.clear();
  calls = []; answers = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    calls.push({ path: String(input), method: init?.method ?? "GET", body: JSON.parse(String(init?.body ?? "{}")) });
    const next = answers.shift() ?? { id: "x", fields: {} };
    const refused = "status" in next;
    return new Response(JSON.stringify(refused ? (next as Refusal).body : next), { status: refused ? (next as Refusal).status : 200, headers: { "Content-Type": "application/json" } });
  });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });
const refuse = (detail: string, status = 422, more: Record<string, unknown> = {}) => answers.push({ status, body: { detail, ...more } });

/** Экран страницы: список перечитывается через `onSaved`; `reload` — что отдаст следующее чтение. */
function Host({ kind, reload, sizes, canEdit = true }: { kind: CableKind; reload?: (rows: CableRow[]) => CableRow[]; sizes?: typeof GAUGES; canEdit?: boolean }) {
  const [rows, setRows] = useState(START);
  const [gauges, setGauges] = useState(GAUGES);
  const [said, setSaid] = useState("");
  const data = { columns: COLUMNS, counts: { coax: 1, wire: 1, multi: 1, lan: 1 }, rows, gauges,
    columns_by_kind: { coax: [...COLUMNS, "Темп. от, °C"], multi: [...COLUMNS, "Цвета жил"], lan: [...COLUMNS, "Категория"], wire: ["Марка", "Цвет", "Тип провода", "Производители"] },
  } as unknown as CablesResult;
  const onSaved = async (message: string) => { if (message) setSaid(message); if (reload) setRows(reload); if (sizes) setGauges(sizes); };
  return <><p data-testid="said">{said}</p>{kind === "wire"
    ? <HookupWireTable data={data} canEdit={canEdit} onSaved={onSaved} kindSelect={kindSelect} />
    : <CableTable kind={kind} data={data} canEdit={canEdit} onSaved={onSaved} />}</>;
}
const box = () => within(screen.getAllByRole("dialog")[0]);
const type = (label: string | RegExp, value: string) => fireEvent.change(box().getByLabelText(label), { target: { value } });
const press = (name: string | RegExp) => fireEvent.click(box().getByRole("button", { name }));
const openRow = (mark: string) => fireEvent.click(screen.getByText(mark, { selector: "td.key strong" }));
const add = () => fireEvent.click(screen.getByRole("button", { name: "+ Запись" }));
const error = (label: string | RegExp) => document.getElementById(box().getByLabelText(label).getAttribute("aria-describedby") ?? "")?.textContent;

describe("a new record with one bad field: one request, the window stays with the input, the error is at the field", () => {
  it("coax: D1–D3 go along with the row", async () => {
    render(<Host kind="coax" />);
    add();
    type(/^Марка/, "НОВЫЙ-316"); type("D1 жила, мм", "77");
    refuse("D1: укажите диаметр меньше наружного");
    press("Сохранить запись");
    await waitFor(() => expect(error("D1 жила, мм")).toMatch(/меньше наружного/));
    expect(calls).toHaveLength(1);
    expect(calls[0]).toMatchObject({ path: "/api/references/tech-operations", method: "POST", body: { tab: "cab_coax",
      fields: { "Марка": "НОВЫЙ-316", "Тип провода": "коаксиальный", "Число жил": "1" }, diameters: { dia_id: null, value: { D1: "77", D2: "", D3: "" } } } });
    expect(calls[0].body.fields).not.toHaveProperty("D1");
    expect(box().getByLabelText(/^Марка/)).toHaveValue("НОВЫЙ-316");
    expect(box().getByLabelText("D1 жила, мм")).toHaveValue("77");
    // corrected — the same window saves and closes
    type("D1 жила, мм", "0,5"); press("Сохранить запись");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(calls).toHaveLength(2);
    expect(screen.getByTestId("said")).toHaveTextContent("«НОВЫЙ-316» добавлен");
  });

  it("coax named like a row of the D table: a field left empty keeps that row's diameter", async () => {
    render(<Host kind="coax" />);
    add();
    type(/^Марка/, "тест 316"); type("D1 жила, мм", "0,6"); press("Сохранить запись");
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0].body.diameters).toEqual({ dia_id: "d1", old: { D1: "0,5", D2: "1,5", D3: "2" }, value: { D1: "0,6", D2: "1,5", D3: "2" } });
  });

  it("multi-core: the colours of the cores do not match their number", async () => {
    render(<Host kind="multi" />);
    add();
    type(/^Марка/, "НОВЫЙ 4x0,5"); type("Число жил", "4"); type("Цвета жил", "белый, синий");
    refuse("Цвета жил: цветов 2, а «Число жил» — 4; нужен цвет на каждую жилу по порядку");
    press("Сохранить запись");
    await waitFor(() => expect(error("Цвета жил")).toMatch(/нужен цвет на каждую жилу/));
    expect(calls.map((call) => [call.method, call.body.tab])).toEqual([["POST", "cab_multi"]]);
    expect(calls[0].body).not.toHaveProperty("diameters");
    expect(box().getByLabelText(/^Марка/)).toHaveValue("НОВЫЙ 4x0,5");
    expect(box().getByLabelText("Цвета жил")).toHaveValue("белый, синий");
  });

  it("монтажный wire: the structure and the colour go along with the row", async () => {
    render(<Host kind="wire" />);
    add();
    type(/^Марка/, "НОВЫЙ 0,5"); type(/^Серия/, "НОВЫЙ"); type(/^Сечение/, G20); type("Ø наружный, мм", "99");
    press("красный");
    refuse("Наружный Ø, мм: укажите число больше нуля");
    press("Сохранить запись");
    await waitFor(() => expect(error("Ø наружный, мм")).toBe("укажите число больше нуля"));
    expect(calls).toHaveLength(1);
    expect(calls[0]).toMatchObject({ method: "POST", body: { tab: "prov", fields: { "Марка": "НОВЫЙ 0,5", "Цвет": "красный", "Тип провода": "монтажный" },
      hookup: { series: "НОВЫЙ", gauge_id: "g20", outer_d_mm: "99", old: null } } });
    expect(box().getByLabelText(/^Серия/)).toHaveValue("НОВЫЙ");
    expect(box().getByRole("button", { name: "красный" })).toHaveAttribute("aria-pressed", "true");
  });

  it("another colour of a structured mark does not empty the mark's structure", async () => {
    render(<Host kind="wire" />);
    add();
    type(/^Марка/, "ПРОБА 0,5"); type(/^Серия/, "ПРОБА"); type(/^Сечение/, G20); press("красный");
    // the window says it: the new colour does not lose the values silently
    expect(box().getByText(/Ø, напряжение и температура — от марки, если её строение уже записано/)).toBeInTheDocument();
    press("Сохранить запись");
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0].body).not.toHaveProperty("hookup"); // voltage, Ø and temperature left empty are not a change of the mark
  });

  it.each([["multi", "cab_multi"], ["lan", "cab_lan"]] as const)("%s: a mark that is there already is refused at «Марка»", async (kind, tab) => {
    render(<Host kind={kind} />);
    add();
    type(/^Марка/, "ТЕСТ 4×0,5");
    refuse("Кабель «ТЕСТ 4x0,5» уже есть в базе — вторую такую запись не создаю, откройте имеющуюся", 422, { existing: { id: "m1", tab: "cab_multi", article: "ТЕСТ 4x0,5", archived: false } });
    press("Сохранить запись");
    await waitFor(() => expect(error(/^Марка/)).toMatch(/уже есть в базе/));
    expect(calls.map((call) => [call.method, call.body.tab])).toEqual([["POST", tab]]);
    expect(box().getByLabelText(/^Марка/)).toHaveValue("ТЕСТ 4×0,5");
  });
});

it.each(["coax", "multi", "lan", "wire"] as const)("%s: «Марка» is marked as required, without it nothing is sent (REF-W09)", async (kind) => {
  render(<Host kind={kind} />);
  add();
  expect(box().getByLabelText(/^Марка/)).toHaveAttribute("aria-required", "true");
  expect(box().getByRole("button", { name: "Сохранить запись" })).toBeDisabled();
  type("Тип провода", "какой-то"); press("Сохранить запись");
  await waitFor(() => expect(error(/^Марка/)).toMatch(/Обязательное поле/));
  expect(calls).toEqual([]);
});

describe("an edit: everything in one request, a refusal writes nothing and keeps the input", () => {
  it("wire: a cell and a bad Ø together (MISS-references-2)", async () => {
    render(<Host kind="wire" />);
    openRow("ПРОБА 0,5");
    type("Тип провода", "силовой"); type("Ø наружный, мм", "99");
    refuse("Наружный Ø, мм: укажите число больше нуля");
    press(/^Сохранить 2/);
    await waitFor(() => expect(error("Ø наружный, мм")).toBe("укажите число больше нуля"));
    const old = { series: "ПРОБА", gauge_id: "g20", insulation: "ПВХ", outer_d_mm: "1,6", voltage_v: "300", temp_min_c: "-40", temp_max_c: "80" };
    expect(calls).toEqual([{ path: "/api/references/tech-operations/w1", method: "PATCH", body: {
      edits: [{ field: "Тип провода", old: "монтажный", value: "силовой" }], hookup: { ...old, outer_d_mm: "99", old } } }]);
    expect(box().getByLabelText("Тип провода")).toHaveValue("силовой");
  });

  it("wire: an emptied size is refused here, the server is not asked", async () => {
    render(<Host kind="wire" />);
    openRow("ПРОБА 0,5");
    type("Сечение", ""); press(/^Сохранить 1/);
    expect(await box().findByText("выберите сечение из списка")).toHaveClass("rw-error");
    expect(calls).toEqual([]);
  });

  it("coax: cells and diameters together", async () => {
    render(<Host kind="coax" />);
    openRow("ТЕСТ-316"); press("Править");
    type("Наружный диаметр, мм", "2,6"); type("D2 диэлектрик, мм", "77");
    refuse("D2: укажите диаметр меньше наружного");
    press(/^Сохранить 2/);
    await waitFor(() => expect(error("D2 диэлектрик, мм")).toMatch(/меньше наружного/));
    expect(calls).toEqual([{ path: "/api/references/tech-operations/c1", method: "PATCH", body: {
      edits: [{ field: "Наружный диаметр, мм", old: "2,5", value: "2,6" }],
      diameters: { dia_id: "d1", old: { D1: "0,5", D2: "1,5", D3: "2" }, value: { D1: "0,5", D2: "77", D3: "2" } } } }]);
    expect(box().getByLabelText("Наружный диаметр, мм")).toHaveValue("2,6");
  });

  it.each([["coax", "ТЕСТ-316"], ["multi", "ТЕСТ 4x0,5"], ["lan", "ТЕСТ Cat5e"], ["wire", "ПРОБА 0,5"]] as const)("%s unchanged: nothing to save, no request", (kind, mark) => {
    render(<Host kind={kind} />);
    openRow(mark);
    if (kind === "coax") press("Править");
    expect(box().getByRole("button", { name: "Сохранить" })).toBeDisabled();
    expect(calls).toEqual([]);
  });

  it("«Категория» of an Ethernet cable is its Cat as text, of a multi-core one — a choice", () => {
    render(<Host kind="lan" />);
    openRow("ТЕСТ Cat5e");
    expect(box().getByRole("textbox", { name: "Категория" })).toHaveValue("Cat5e");
  });
});

describe("Esc, × and «Отмена» (REF-W04)", () => {
  const esc = () => fireEvent.keyDown(screen.getAllByRole("dialog")[0], { key: "Escape" });
  it.each([["Esc", esc], ["×", () => press("Закрыть окно")], ["«Отмена»", () => press("Отмена")]] as const)("coax by %s: without changes back to the card, with changes asks", async (_name, leave) => {
    render(<Host kind="coax" />);
    openRow("ТЕСТ-316"); press("Править");
    leave();
    expect(screen.getByRole("dialog", { name: "Карточка кабеля ТЕСТ-316" })).toBeInTheDocument();
    press("Править");
    type("D1 жила, мм", "0,7");
    leave();
    const question = await screen.findByRole("dialog", { name: "Несохранённые правки" });
    fireEvent.click(within(question).getByRole("button", { name: "Вернуться к правкам" }));
    expect(box().getByLabelText("D1 жила, мм")).toHaveValue("0,7");
  });

  it("a colour picked in the window is a change too", async () => {
    render(<Host kind="wire" />);
    openRow("ПРОБА 0,5"); press("красный"); press("Отмена");
    expect(await screen.findByRole("dialog", { name: "Несохранённые правки" })).toBeInTheDocument();
  });

  it("the card of a coax cable closes by ×, it has no «Закрыть» button", () => {
    render(<Host kind="coax" />);
    openRow("ТЕСТ-316");
    expect(box().queryByRole("button", { name: "Закрыть" })).toBeNull();
    press("Закрыть карточку");
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("the server's answer about a mark (MISS-references-3)", () => {
  it("a mark somebody names is not changed: the refusal and the whole list stay in the window", async () => {
    render(<Host kind="coax" />);
    openRow("ТЕСТ-316"); press("Править"); type("Марка", "ТЕСТ-316 Б");
    const places = ["ЭТК 100К.1 КБ1", "ЭТК 100К.2 КБ1", "ЭТК 100К.3 КБ1", "ЭТК 100К.4 КБ1", "ЭТК 100К.5 КБ1", "набор КБ 100К.6"];
    refuse("Марка: «ТЕСТ-316» не меняется на «ТЕСТ-316 Б» — эту марку называют ЭТК 100К.1 КБ1 и ещё 5: после замены они не нашли бы кабель. Заведите новую запись под новой маркой",
      422, { places, connectors: [{ id: "k1", article: "SMA-X", wire: "ТЕСТ-316" }] });
    press(/^Сохранить 1/);
    await waitFor(() => expect(error("Марка")).toMatch(/эту марку называют 7\sмест/));
    for (const place of [...places, "Все разъёмы (1): «SMA-X»"]) expect(box().getByText(place)).toBeInTheDocument();
    expect(box().getByText(/Заведите новую запись под новой маркой/)).toBeInTheDocument();
    expect(box().getByLabelText("Марка")).toHaveValue("ТЕСТ-316 Б");
  });

  it("after a rename the card says which D1–D3 the cable has now and which connectors still name the old mark", async () => {
    render(<Host kind="coax" />);
    openRow("ТЕСТ-316"); press("Править"); type("Марка", "ТЕСТ-317");
    answers.push({ id: "c1", fields: {}, mark_change: { old: "ТЕСТ-316", new: "ТЕСТ-317", dia: { ...dia, cable: "ТЕСТ-317" }, connectors: [{ id: "k1", article: "SMA-X", wire: "ТЕСТ-316" }] } });
    press(/^Сохранить 1/);
    expect(await screen.findByText("Марка «ТЕСТ-316» изменена на «ТЕСТ-317». D1 · D2 · D3 кабеля: 0,5 · 1,5 · 2 мм")).toBeInTheDocument();
    expect(screen.getByText(/Прежнюю марку «ТЕСТ-316» называют разъёмы: «SMA-X»/)).toBeInTheDocument();
  });

  it("an answer without `mark_change` (an older server) shows the card as usual", async () => {
    render(<Host kind="coax" />);
    openRow("ТЕСТ-316"); press("Править"); type("Марка", "ТЕСТ-317"); press(/^Сохранить 1/);
    expect(await screen.findByRole("dialog", { name: "Карточка кабеля ТЕСТ-316" })).toBeInTheDocument();
    expect(screen.queryByText(/изменена на/)).toBeNull();
  });
});

describe("a colleague changed the record meanwhile", () => {
  const change = (id: string, fields: Record<string, string>, more: Partial<CableRow> = {}) => (rows: CableRow[]) =>
    rows.map((item) => item.id === id ? { ...item, ...more, record: { ...item.record!, fields: { ...item.record!.fields, ...fields } } } : item);

  it("the structure of a wire: the window reads it again, keeps what was typed, the next save carries the new old values", async () => {
    render(<Host kind="wire" reload={change("w1", {}, { hookup: { ...hookup, voltage_v: 600, insulation: "ФЭП" } })} />);
    openRow("ПРОБА 0,5"); type("Ø наружный, мм", "1,7");
    refuse("Провод уже поменяли — откройте его заново", 409);
    press(/^Сохранить 1/);
    expect(await screen.findByRole("status", { name: "Что изменилось" })).toHaveTextContent("Напряжение, В: «300» → «600»");
    expect(box().getByLabelText("Ø наружный, мм")).toHaveValue("1,7");
    press(/^Сохранить 1/);
    await waitFor(() => expect(calls).toHaveLength(2));
    expect(calls[1].body.hookup).toMatchObject({ outer_d_mm: "1,7", voltage_v: "600", insulation: "ФЭП", old: { outer_d_mm: "1,6", voltage_v: "600", insulation: "ФЭП" } });
  });

  it("two changes in a row: each time the window takes the fresh values and keeps what was typed", async () => {
    let voltage = 500;
    render(<Host kind="wire" reload={(rows) => { voltage += 100; return change("w1", {}, { hookup: { ...hookup, voltage_v: voltage } })(rows); }} />);
    openRow("ПРОБА 0,5"); type("Ø наружный, мм", "1,7");
    for (const [was, now] of [["300", "600"], ["600", "700"]]) {
      refuse("Провод уже поменяли — откройте его заново", 409);
      press(/^Сохранить 1/);
      expect(await screen.findByText(`Напряжение, В: «${was}» → «${now}»`)).toBeInTheDocument();
    }
    expect(box().getByLabelText("Ø наружный, мм")).toHaveValue("1,7");
    press(/^Сохранить 1/);
    await waitFor(() => expect(calls).toHaveLength(3));
    expect(calls[2].body.hookup).toMatchObject({ outer_d_mm: "1,7", voltage_v: "700", old: { voltage_v: "700" } });
  });

  it("while the answer is on its way the window neither closes nor sends again", async () => {
    let release: () => void = () => undefined;
    const fetchMock = vi.mocked(globalThis.fetch); const answer = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (input, init) => { await new Promise<void>((resolve) => { release = resolve; }); return answer(input, init); });
    render(<Host kind="multi" />);
    openRow("ТЕСТ 4x0,5"); type("AWG", "24"); press(/^Сохранить 1/);
    expect(box().getByRole("button", { name: "Сохраняем…" })).toBeDisabled();
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    fireEvent.submit(screen.getByRole("dialog").querySelector("form")!);
    expect(screen.getByRole("dialog", { name: "Запись ТЕСТ 4x0,5" })).toBeInTheDocument();
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(fetchMock).toHaveBeenCalledTimes(1);
    release();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(calls).toHaveLength(1);
  });

  it("«Сечение» changed by both: the notice and the choice name the sizes, never their ids; the ids go to the server", async () => {
    render(<Host kind="wire" reload={change("w1", {}, { hookup: { ...hookup, gauge_id: "g07" } })} />);
    openRow("ПРОБА 0,5"); type("Сечение", "22 AWG · 0,35 мм² · жила Ø 0,64 мм");
    refuse("Провод уже поменяли — откройте его заново", 409);
    press(/^Сохранить 1/);
    expect(await screen.findByRole("alert", { name: "Что изменилось" })).toHaveTextContent(`Сечение: «${G20}» → «0,07 мм²»`);
    expect(box().getByText(/у коллеги: «0,07 мм²» · у вас: «22 AWG · 0,35 мм² · жила Ø 0,64 мм»/)).toBeInTheDocument();
    expect(screen.getByRole("dialog").textContent).not.toMatch(/g07|g20|g22/);
    press("Сохранить поверх чужих правок (1)");
    await waitFor(() => expect(calls).toHaveLength(2));
    expect(calls[0].body.hookup).toMatchObject({ gauge_id: "g22", old: { gauge_id: "g20" } });
    expect(calls[1].body.hookup).toMatchObject({ gauge_id: "g22", old: { gauge_id: "g07" } });
  });

  it("the picked size itself was edited meanwhile: its new words, the same row of the table", async () => {
    render(<Host kind="wire" reload={change("w1", {}, { hookup: { ...hookup, voltage_v: 600 } })}
      sizes={GAUGES.map((gauge) => gauge.id === "g22" ? { ...gauge, conductor_d_mm: 0.7 } : gauge)} />);
    openRow("ПРОБА 0,5"); type("Сечение", "22 AWG · 0,35 мм² · жила Ø 0,64 мм");
    refuse("Провод уже поменяли — откройте его заново", 409);
    press(/^Сохранить 1/);
    await screen.findByRole("status", { name: "Что изменилось" });
    press(/^Сохранить 1/);
    await waitFor(() => expect(calls).toHaveLength(2));
    expect(calls[1].body.hookup).toMatchObject({ gauge_id: "g22", old: { gauge_id: "g20" } });
  });

  it("the same «Производители»: nothing goes over the colleague until the person chooses", async () => {
    render(<Host kind="multi" reload={change("m1", { "Производители": "Другой" })} />);
    openRow("ТЕСТ 4x0,5"); press("Убрать Завод");
    refuse("Не записано ничего — отклонено полей: 1; Производители: запись уже поменяли — откройте её заново", 409);
    press(/^Сохранить 1/);
    expect(await screen.findByText(/у коллеги: «Другой» · у вас: «—»/)).toBeInTheDocument();
    expect(box().getByRole("button", { name: /^Сохранить/ })).toBeDisabled();
    press("оставить моё"); press(/^Сохранить 1/);
    await waitFor(() => expect(calls).toHaveLength(2));
    expect(calls[1].body.edits).toEqual([{ field: "Производители", old: "Другой", value: "" }]);
  });

  it("the row left the list while the window was read again: the window stays with the input and says so", async () => {
    render(<Host kind="multi" reload={(rows) => rows.filter((item) => item.id !== "m1")} />);
    openRow("ТЕСТ 4x0,5"); type("AWG", "24");
    refuse("Не записано ничего — отклонено полей: 1; AWG: запись уже поменяли — откройте её заново", 409);
    press(/^Сохранить 1/);
    expect(await screen.findByText(/Записи больше нет в этом списке/)).toBeInTheDocument();
    expect(box().getByLabelText("AWG")).toHaveValue("24");
  });

  it("«Запись занята» is the server's words, not «читаем её заново»", async () => {
    render(<Host kind="multi" />);
    openRow("ТЕСТ 4x0,5"); type("AWG", "24");
    refuse("Запись занята другой правкой или загрузкой — повторите через минуту. Ничего не записано", 409);
    press(/^Сохранить 1/);
    expect(await screen.findByText(/Запись занята другой правкой/)).toBeInTheDocument();
    expect(screen.queryByText(/читаем её заново/)).toBeNull();
  });
});

it("empty cells are «—» and a datasheet is «открыть» in the lists and the read-only card (REF-W24)", () => {
  render(<Host kind="multi" canEdit={false} />);
  const line = screen.getByText("ТЕСТ 4x0,5", { selector: "td.key strong" }).closest("tr")!;
  expect([...line.querySelectorAll("td:not(.dt-fill)")].filter((cell) => !cell.textContent?.trim())).toEqual([]);
  expect(within(line).getByRole("link", { name: "Открыть даташит ТЕСТ 4x0,5" })).toHaveTextContent(/^открыть$/);
  openRow("ТЕСТ 4x0,5");
  expect(box().getByRole("link")).toHaveTextContent(/^открыть$/);
});

describe("«Сечения AWG ↔ мм²» in the same window", () => {
  it("a refusal stays at its field; a deletion asks in an ERP window", async () => {
    render(<GaugeTable gauges={GAUGES} canEdit onSaved={() => undefined} />);
    fireEvent.click(screen.getByTitle(/^Только ГОСТ/));
    type("AWG", "20");
    refuse("Такой AWG уже есть в таблице сечений");
    press(/^Сохранить 1/);
    await waitFor(() => expect(error("AWG")).toBe("такой уже есть в таблице сечений"));
    type("AWG", ""); calls.length = 0;
    press("Удалить сечение…");
    const question = await screen.findByRole("dialog", { name: "Удалить сечение 0,07 мм²?" });
    expect(calls).toEqual([]);
    fireEvent.click(within(question).getByRole("button", { name: "Удалить сечение" }));
    await waitFor(() => expect(calls[0]).toMatchObject({ method: "DELETE", path: "/api/references/wire-gauges/g07" }));
  });
});

describe("a wire renamed into a mark that has its own structure", () => {
  it("together with a structure edit: the true reason at «Марка», nothing is sent, the input stays", async () => {
    render(<Host kind="wire" />);
    openRow("ПРОБА 0,5"); type("Марка", "проба 1,0"); type("Ø наружный, мм", "1,7");
    press(/^Сохранить 2/);
    await waitFor(() => expect(error("Марка")).toBe("«проба 1,0» уже есть в списке со своим строением (22 AWG · 0,35 мм² · жила Ø 0,64 мм). Ничего не записано: откройте её или добавьте ей этот цвет новой записью"));
    expect(calls).toEqual([]);
    expect(box().getByLabelText("Ø наружный, мм")).toHaveValue("1,7");
    type("Марка", "ПРОБА 0,5 А"); press(/^Сохранить 2/); // a free mark goes with the structure
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0].body).toMatchObject({ edits: [{ field: "Марка", value: "ПРОБА 0,5 А" }], hookup: { outer_d_mm: "1,7" } });
  });

  it("the rename alone: the server's «изменён конкурентно» is said as it is", async () => {
    render(<Host kind="wire" />);
    openRow("ПРОБА 0,5"); type("Марка", "ПРОБА 1,0");
    refuse("Справочник изменён конкурентно", 409);
    press(/^Сохранить 1/);
    await waitFor(() => expect(error("Марка")).toMatch(/уже есть в списке со своим строением/));
    expect(calls).toHaveLength(1);
  });

  it("the mark got its structure after the list was read: the list is read again, the next try says the true reason", async () => {
    const other = (rows: CableRow[]) => rows.some((item) => item.id === "w9") ? rows
      : [...rows, row("w9", "wire", { "Марка": "ПРОБА 2,0", "Тип провода": "монтажный", "Цвет": "", "Производители": "" }, { hookup })];
    render(<Host kind="wire" reload={other} />);
    openRow("ПРОБА 0,5"); type("Марка", "ПРОБА 2,0"); type("Ø наружный, мм", "1,7");
    refuse("Провод уже поменяли — откройте его заново", 409);
    press(/^Сохранить 2/);
    await waitFor(() => expect(error("Марка")).toMatch(/поменял коллега — список перечитан/));
    expect(screen.queryByText(/читаем её заново/)).toBeNull();
    press(/^Сохранить 2/);
    await waitFor(() => expect(error("Марка")).toMatch(/уже есть в списке со своим строением/));
    expect(calls.filter((call) => call.method !== "GET")).toHaveLength(1); // one save; the read of the archive is a GET
  });
});

describe("text in a numeric field is marked before anything is sent", () => {
  it.each([
    ["multi", "AWG", "abc"], ["multi", "Наружный диаметр, мм", "-1"], ["lan", "AWG", "24.5"], ["coax", "D1 жила, мм", "abc"], ["coax", "Наружный диаметр, мм", "толстый"],
    ["wire", "Ø наружный, мм", "-1"], ["wire", "Напряжение, В", "много"], ["wire", "Темп. от, °C", "мороз"],
  ] as const)("%s, %s «%s»", async (kind, label, text) => {
    render(<Host kind={kind} />);
    add();
    type(/^Марка/, "НОВЫЙ 1"); type(label, text);
    if (kind === "wire") { type(/^Серия/, "НОВЫЙ"); type(/^Сечение/, G20); }
    press("Сохранить запись");
    await waitFor(() => expect(error(label)).toContain(`а не «${text}»`));
    expect(calls).toEqual([]);
    expect(box().getByLabelText(label)).toHaveValue(text);
  });

  it("every bad field at once, on an edit too", async () => {
    render(<Host kind="multi" />);
    openRow("ТЕСТ 4x0,5"); type("AWG", "abc"); type("Наружный диаметр, мм", "x"); press(/^Сохранить 2/);
    await waitFor(() => expect(error("AWG")).toMatch(/номер AWG/));
    expect(error("Наружный диаметр, мм")).toMatch(/число больше нуля/);
    expect(calls).toEqual([]);
  });

  it.each([["−55", "U+2212"], ["–55", "en dash"]])("a minus of a datasheet «%s» (%s) goes as a plain one, in a wire and in a cable", async (typed) => {
    render(<Host kind="wire" />);
    openRow("ПРОБА 0,5"); type("Темп. от, °C", typed); press(/^Сохранить 1/);
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0].body.hookup).toMatchObject({ temp_min_c: "-55", old: { temp_min_c: "-40" } });
    cleanup(); calls.length = 0;
    render(<Host kind="coax" />);
    add();
    type(/^Марка/, "НОВЫЙ 2"); type("Темп. от, °C", typed); press("Сохранить запись");
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0].body.fields["Темп. от, °C"]).toBe("-55");
    cleanup(); calls.length = 0;
    render(<Host kind="coax" />);
    openRow("ТЕСТ-316"); press("Править"); type("Темп. от, °C", typed); press(/^Сохранить 1/);
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0].body.edits).toEqual([{ field: "Темп. от, °C", old: "", value: "-55" }]);
  });

  it("takes what the base really holds: a flat cable, a voltage with its condition, «8 (4 пары)», 1/0", () => {
    const of = (field: string, ...values: string[]) => values.flatMap((value) => numberProblems([{ field, value }]));
    expect(of("Наружный диаметр, мм", "4,8×2,34", "6×4 (овал)", "3,9 x 6,2", "2.45", "")).toEqual([]);
    expect(of("Наружный диаметр, мм", "4,8±0,2", "4,8 ± 0,2", "4,8×2,3 ±0,1", "4,8±0,2 (овал)")).toEqual([]);
    expect(of("Наружный диаметр, мм", "±0,2", "4,8±", "4,8±x")).toHaveLength(3);
    expect(of("Напряжение, В", "48 (ном.) / 1000 (испыт.)", "300/500", "250")).toEqual([]);
    expect(of("Число жил", "8 (4 пары)", "3 (вкл. PE)", "5 коакс. + 4 доп.")).toEqual([]);
    expect([...of("AWG", "22", "1/0"), ...of("Темп. от, °C", "-60", "+5"), ...of("D1", "0"), ...of("Волновое сопротивление, Ом", "100 ±15")]).toEqual([]);
    expect(of("Марка", "abc")).toEqual([]);
    expect(of("Наружный диаметр, мм", "0", "0×4", "-1", "abc")).toHaveLength(4);
  });
});

/* Leftovers of the record windows (27.12.2026). */
const group = (name: string) => within(box().getByRole("region", { name }));
const makerField = () => box().getByLabelText("Производители: добавить");

describe("the hookup-wire window: «Цвет» and «Производители» are in «Основное»", () => {
  it.each([["a new wire", () => add()], ["a wire of the list", () => openRow("ПРОБА 0,5")]] as const)("%s", (_name, open) => {
    render(<Host kind="wire" />);
    open();
    const main = group("Основное");
    const color = main.getByRole("group", { name: "Цвет" });
    expect(main.getByRole("group", { name: "Производители" })).toBeInTheDocument();
    expect(color.compareDocumentPosition(main.getByLabelText(/^Марка/)) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(box().getAllByRole("group", { name: "Цвет" })).toHaveLength(1);
  });

  it("no colour chosen is said in words, not by a stray dash", () => {
    render(<Host kind="wire" />);
    add();
    const color = within(group("Основное").getByRole("group", { name: "Цвет" }));
    expect(color.getByText("цвет не выбран")).toHaveClass("muted");
    expect(color.queryByText("—")).toBeNull();
    fireEvent.click(color.getByRole("button", { name: "красный" }));
    expect(color.queryByText("цвет не выбран")).toBeNull();
  });

  it("the other cable windows keep «Производители» under the fields", () => {
    render(<Host kind="multi" />);
    openRow("ТЕСТ 4x0,5");
    expect(box().getByRole("group", { name: "Производители" }).closest(".rw-extra")).not.toBeNull();
  });
});

describe("«Сечение» is never an internal id", () => {
  const moved = (id: string) => (rows: CableRow[]) => rows.map((item) => item.id === "w1" ? { ...item, hookup: { ...hookup, gauge_id: id, voltage_v: 600 } } : item);
  const clash = async (reload: (rows: CableRow[]) => CableRow[]) => {
    render(<Host kind="wire" reload={reload} sizes={[]} />);
    openRow("ПРОБА 0,5"); type("Ø наружный, мм", "1,7");
    refuse("Провод уже поменяли — откройте его заново", 409);
    press(/^Сохранить 1/);
    return screen.findByRole("status", { name: "Что изменилось" });
  };

  it("the sizes did not come with the read: the stored words stay", async () => {
    const note = await clash(moved("g20"));
    expect(note).not.toHaveTextContent("Сечение:");
    expect(box().getByLabelText("Сечение")).toHaveValue(G20);
    expect(screen.getByRole("dialog").textContent).not.toMatch(/g20/);
  });

  it("a size nobody has seen is «сечение не прочитано», and the id still goes to the server", async () => {
    const note = await clash(moved("9f1c-unknown"));
    expect(note).toHaveTextContent(`Сечение: «${G20}» → «сечение не прочитано»`);
    expect(box().getByLabelText("Сечение")).toHaveValue("сечение не прочитано");
    expect(screen.getByRole("dialog").textContent).not.toMatch(/unknown/);
    press(/^Сохранить 1/);
    await waitFor(() => expect(calls).toHaveLength(2));
    expect(calls[1].body.hookup).toMatchObject({ gauge_id: "9f1c-unknown", old: { gauge_id: "9f1c-unknown" } });
  });
});

describe("a mark whose structure is on the server and whose wires are all in the archive", () => {
  const WHY = "строение этой марки уже записано, все её провода в архиве — верните один из архива";
  const shelved = row("w7", "wire", { "Марка": "ПРОБА 2,0", "Цвет": "" }, { hookup });
  const list = (rows: unknown[]) => answers.push({ rows });

  it("a rename into it: the true reason at «Марка», again on the next try", async () => {
    render(<Host kind="wire" />);
    openRow("ПРОБА 0,5"); type("Марка", "проба-2,0");
    for (let attempt = 0; attempt < 2; attempt += 1) {
      refuse("Справочник изменён конкурентно", 409);
      list([{ ...shelved, archived: true }]);
      press(/^Сохранить 1/);
      await waitFor(() => expect(error("Марка")).toBe(WHY));
    }
    expect(calls.map((call) => [call.method, call.path])).toContainEqual(["GET", "/api/references/cables?include_archived=true"]);
    expect(box().getByLabelText("Марка")).toHaveValue("проба-2,0");
  });

  it("a new wire of it: the same words, not «читаем её заново» for ever", async () => {
    render(<Host kind="wire" />);
    add();
    type(/^Марка/, "ПРОБА 2,0"); type(/^Серия/, "ПРОБА"); type(/^Сечение/, G20);
    refuse("Провод уже поменяли — откройте его заново", 409);
    list([{ ...shelved, archived: true }]);
    press("Сохранить запись");
    await waitFor(() => expect(error(/^Марка/)).toBe(WHY));
    expect(screen.queryByText(/читаем её заново/)).toBeNull();
    expect(box().getByLabelText(/^Марка/)).toHaveValue("ПРОБА 2,0");
  });

  it.each([
    ["an active wire of the mark is there", [shelved]],
    ["one colour is in the archive, one is not", [{ ...shelved, archived: true }, { ...shelved, id: "w8" }]],
    ["the list answers with nothing of the mark", []],
  ] as const)("%s: a colleague's change, the list is read again", async (_name, rows) => {
    render(<Host kind="wire" />);
    add();
    type(/^Марка/, "ПРОБА 2,0"); type(/^Серия/, "ПРОБА"); type(/^Сечение/, G20);
    refuse("Провод уже поменяли — откройте его заново", 409);
    list([...rows]);
    press("Сохранить запись");
    await waitFor(() => expect(error(/^Марка/)).toBe("строение «ПРОБА 2,0» поменял коллега — список перечитан, проверьте и сохраните ещё раз"));
  });
});

describe("«Открыть …» under a duplicate refusal of a cable", () => {
  const there = (id: string, tab: string, article: string) => ({ existing: { id, tab, article, archived: false } });
  beforeEach(() => { vi.spyOn(identityApi, "me").mockResolvedValue({ permissions: { erpref: "edit" } } as never); });

  it.each([
    ["multi", "m1", "cab_multi", "ТЕСТ 4x0,5", "Многожильные кабели", "Кабель «ТЕСТ 4x0,5» уже есть в базе — вторую такую запись не создаю, откройте имеющуюся"],
    ["wire", "w1", "prov", "ПРОБА 0,5", "Монтажные провода", "Провод «ПРОБА 0,5» цвета «белый» уже есть — у каждого цвета марки одна строка"],
  ] as const)("%s: opens that record over the typed one", async (kind, id, tab, mark, crumb, detail) => {
    const record = START.find((item) => item.id === id)!.record!;
    const read = vi.spyOn(referencesApi, "techOperations").mockResolvedValue({ metadata: null, records: [{ ...record, tab }] });
    render(<Host kind={kind} />);
    add();
    type(/^Марка/, mark.toLowerCase());
    if (kind === "wire") { type(/^Серия/, "ПРОБА"); type(/^Сечение/, G20); }
    refuse(detail, 422, there(id, tab, mark));
    press("Сохранить запись");
    await waitFor(() => expect(error(/^Марка/)).toContain("уже есть"));
    press(`Открыть ${mark}`);
    const other = await screen.findByRole("dialog", { name: `Запись: ${mark}` });
    expect(within(other).getByText(`База данных · ${crumb}`)).toBeInTheDocument();
    expect(within(other).getByLabelText(/^Марка/)).toHaveValue(mark);
    expect(read).toHaveBeenCalledWith(tab, "", 5000, false, false);
    fireEvent.click(within(other).getByRole("button", { name: "Отмена" }));
    expect(box().getByLabelText(/^Марка/)).toHaveValue(mark.toLowerCase());
  });

  it("a server that names no row leaves the words alone", async () => {
    render(<Host kind="multi" />);
    add();
    type(/^Марка/, "тест 4x0,5");
    refuse("Кабель «ТЕСТ 4x0,5» уже есть в базе — вторую такую запись не создаю, откройте имеющуюся");
    press("Сохранить запись");
    expect(await box().findByText(/уже есть в базе/)).toBeInTheDocument();
    expect(box().queryByRole("button", { name: /^Открыть/ })).toBeNull();
  });
});

describe("a maker typed and not yet added is unsaved input (REF-W04)", () => {
  const esc = (element: Element) => fireEvent.keyDown(element, { key: "Escape" });

  it.each([["multi", "ТЕСТ 4x0,5"], ["wire", "ПРОБА 0,5"]] as const)("%s: Esc in the field asks, the text stays; «Сохранить» takes it", async (kind, mark) => {
    render(<Host kind={kind} />);
    openRow(mark);
    fireEvent.change(makerField(), { target: { value: "Новый завод" } });
    esc(makerField());
    const question = await screen.findByRole("dialog", { name: "Несохранённые правки" });
    fireEvent.click(within(question).getByRole("button", { name: "Вернуться к правкам" }));
    expect(makerField()).toHaveValue("Новый завод");
    fireEvent.blur(makerField()); // the press on the button moves the focus first
    press(/^Сохранить 1/);
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0].body.edits).toEqual([{ field: "Производители", old: "Завод", value: "Завод, Новый завод" }]);
  });

  it("a maker the record already has is no input: Esc closes at once", () => {
    render(<Host kind="multi" />);
    openRow("ТЕСТ 4x0,5");
    fireEvent.change(makerField(), { target: { value: "завод" } });
    expect(box().getByRole("button", { name: "Сохранить" })).toBeDisabled();
    esc(makerField());
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("typed and erased again: nothing to ask about", () => {
    render(<Host kind="multi" />);
    openRow("ТЕСТ 4x0,5");
    fireEvent.change(makerField(), { target: { value: "Но" } });
    fireEvent.change(makerField(), { target: { value: "" } });
    esc(makerField());
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("Esc in «+ другой» colour drops that field alone, not the window", () => {
    render(<Host kind="wire" />);
    openRow("ПРОБА 0,5"); press("+ другой");
    fireEvent.change(box().getByLabelText("Другой цвет"), { target: { value: "хаки" } });
    esc(box().getByLabelText("Другой цвет"));
    expect(screen.getByRole("dialog", { name: "Провод ПРОБА 0,5" })).toBeInTheDocument();
    expect(box().queryByLabelText("Другой цвет")).toBeNull();
    expect(box().getByRole("button", { name: "Сохранить" })).toBeDisabled();
  });
});
