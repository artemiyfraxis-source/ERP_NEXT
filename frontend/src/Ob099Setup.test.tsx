import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Ob099Live, UnitSetup } from "./machinesApi";
import { etkPressRequired, heightFits, Ob099Setup, PRESS_READ_ONLY, referenceCandidates, wireTokens } from "./Ob099Setup";

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const LIVE: Ob099Live = {
  state: { text: "Готов", tone: "ok" }, alarms: [],
  job: { product: "61117-4", wire: "A", terminal: "61117-4", applicator: "A-12", equipment_no: "ТЕСТ-0001" },
  crimp: { height_mm: 1.25, tolerance_mm: 0.05, height_min_mm: 0.5, height_max_mm: 4, cfm_on: true, work_mode: true },
  counters: { total_set: 1400, batch_set: 700, total_done: 156, batch_done: 156 }, tools: [],
};

const TASK = { id: "s1", version: 1, status: "Назначена", operation: "П-118 · Жгут 1 · Опрессовка терминалов · ЭТК 3",
  planned_start: "2026-11-23T08:00:00+01:00", planned_finish: null, mine: true, can_confirm: true,
  source: { task_id: "t1", operation_id: "o1", etk_position: 3 } };

const SETUP: UnitSetup = {
  unit_id: "u99", inventory: "ОБ.099.1", name: "Пресс", model: "BZW-SF4040T", requires_setup: { code: "full", label: "полная" }, reason: "",
  parameters: [
    { key: "applicator", label: "Аппликатор", unit: "", source: "оснастка", source_field: "", register: "" },
    { key: "crimp_height_mm", label: "Высота обжима жилы", unit: "мм", source: "контакт", source_field: "", register: "" },
    { key: "ins_crimp_height_mm", label: "Высота обжима изоляции", unit: "мм", source: "контакт", source_field: "", register: "" },
  ],
  configuration: { values: { crimp_height_mm: "1.20" }, wire: "", contact: "61117-4", set_by: "Иван", set_at: "2026-11-22T12:00:00+01:00", version: 4 },
  references: [{ id: "r1", wire: "МГТФ 0,35", contact: "61117-4", version: 1, values: { ins_crimp_height_mm: "1.9" }, created_by: "Иван", created_at: "2026-11-18T10:00:00+01:00" }],
  open_tasks: [TASK], history: [], online: true,
};

const ETK = { card: { document: { operations: [{ position: 3, code: "PRS", fields: { crimpEnds: [
  { ends: ["A"], art: "61117-4", wire: "МГТФ 0,35", section: "0,35", applicator: "A-12", crimpHeight: "1,10-1,20" },
] } }] } }, focus: { position: 3, positions: [3], code: "PRS" } };

type Call = { url: string; method: string; body: unknown };

function serve({ etk = json(ETK) as Response | (() => Response) } = {}) {
  const calls: Call[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = decodeURIComponent(String(input));
    calls.push({ url, method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : null });
    if (url.endsWith("/etk")) return typeof etk === "function" ? etk() : etk.clone();
    if (url.endsWith("/configuration")) {
      return json({ ok: true, version: 5, values: {}, ...(JSON.parse(String(init?.body)).task_id ? { task_status: "Ready" } : {}) });
    }
    return json(SETUP);
  });
  return calls;
}

function mount(props: Partial<Parameters<typeof Ob099Setup>[0]> = {}, setup: UnitSetup = SETUP) {
  const reload = vi.fn(async () => undefined);
  const hint = vi.fn();
  render(<Ob099Setup inventory="ОБ.099.1" live={LIVE} fresh canWrite setup={setup} error="" reload={reload} onHint={hint} {...props} />);
  return { reload, hint };
}

const row = (name: string) => screen.getByRole("rowheader", { name: new RegExp(`^${name}`) }).closest("tr")!;

afterEach(() => { vi.restoreAllMocks(); });

it("reads what the ETK operation requires: terminal, wire, applicator and crimp height, per section when they differ", () => {
  expect(etkPressRequired(ETK.card.document, 3)).toEqual({ terminal: "61117-4", wire: "МГТФ 0,35", sections: ["0,35"], applicator: "A-12", crimpHeight: "1,10–1,20" });
  expect(etkPressRequired(ETK.card.document, 4)).toBeNull();
  // The unit stands after a number alone: «20 AWG» is a size already.
  expect(etkPressRequired({ operations: [{ position: 1, fields: { crimpEnds: [{ ends: ["A"], art: "T1", wire: "UL1007 20AWG", section: "20 AWG" }, { ends: ["B"], art: "T1", wire: "ПуГВ", section: "0,5" }] } }] }, 1))
    .toMatchObject({ wire: "UL1007 20AWG 20 AWG, ПуГВ 0,5 мм²" });
  expect(etkPressRequired({ operations: [{ position: 1, fields: { crimpEnds: [
    { ends: ["A"], art: "T1", wire: "W", section: "0,35", applicator: "A-1", crimpHeight: "0,80" },
    { ends: ["B"], art: "T1", wire: "W", section: "0,5", applicator: "A-1", crimpHeight: "0,90" }] } }] }, 1))
    .toMatchObject({ applicator: "A-1", crimpHeight: "0,35: 0,80; 0,5: 0,90" });
  // A height calculated outside the maker's table carries its mark (#1382); per section — with the section.
  const note = "расчётная: вне диапазона производителя, от 22 AWG +10 % — подтвердить на пробных образцах";
  expect(etkPressRequired({ operations: [{ position: 1, fields: { crimpEnds: [
    { ends: ["A"], art: "SYM-001T-P0.6", wire: "НВ4 0,5", section: "0,5 мм² (20 AWG)", applicator: "A7", crimpHeight: "0,99–1,10", crimpHeightNote: note }] } }] }, 1))
    .toMatchObject({ crimpHeight: "0,99–1,10", crimpNote: note });
  expect(etkPressRequired({ operations: [{ position: 1, fields: { crimpEnds: [
    { ends: ["A"], art: "SYM-001T-P0.6", wire: "НВ4 0,12", section: "0,12", applicator: "A7", crimpHeight: "0,80–0,90" },
    { ends: ["A"], art: "SYM-001T-P0.6", wire: "НВ4 0,5", section: "0,5", applicator: "A7", crimpHeight: "0,99–1,10", crimpHeightNote: note }] } }] }, 1))
    .toMatchObject({ crimpHeight: "0,12: 0,80–0,90; 0,5: 0,99–1,10", crimpNote: `0,5 — ${note}` });
  expect(etkPressRequired(ETK.card.document, 3)).not.toHaveProperty("crimpNote");
  // One wire of the step has no norm, and the ETK says why (`gap`): the height of the other is written with its section, never as the one of the step.
  const two = (gap: Record<string, string>) => ({ operations: [{ position: 1, fields: { crimpEnds: [
    { ends: ["A"], art: "T1", wire: "W1", section: "0,35", applicator: "A-1", crimpHeight: "", ...gap },
    { ends: ["A"], art: "T1", wire: "W2", section: "0,5", applicator: "A-1", crimpHeight: "0,90" }] } }] });
  expect(etkPressRequired(two({ gap: "запись о нескольких проводах" }), 1)).toMatchObject({ applicator: "A-1", crimpHeight: "0,35: —; 0,5: 0,90" });
  expect(etkPressRequired(two({}), 1)).toMatchObject({ crimpHeight: "0,90" }); // a card written before
  expect(heightFits("1,10–1,20", 1.15)).toBe(true);
  expect(heightFits("1,10–1,20", 1.25)).toBe(false);
  expect(heightFits("1,15 ± 0,05", 1.2)).toBe(true);
  // One number is compared only with a tolerance (the press's own); without one — not at all.
  expect(heightFits("1,15", 1.15)).toBeNull();
  expect(heightFits("1,15", 1.17, 0.03)).toBe(true);
  expect(heightFits("1,15", 1.2, 0.03)).toBe(false);
  expect(heightFits("0,35: 0,80; 0,5: 0,90", 0.8)).toBeNull();
});

it("compares the ETK with the live press, highlights only the difference and confirms the setup by task without any press write", async () => {
  const calls = serve();
  const { reload, hint } = mount();
  expect(screen.getByText(PRESS_READ_ONLY)).toBeTruthy();
  expect((screen.getByRole("radio", { name: /Опрессовка терминалов · ЭТК 3/ }) as HTMLInputElement).checked).toBe(true);
  await waitFor(() => expect(within(row("Высота обжима жилы")).getByText("1,10–1,20")).toBeTruthy());
  expect(row("Высота обжима жилы").className).toBe("is-diff");
  expect(within(row("Высота обжима жилы")).getByText("1,25 мм")).toBeTruthy();
  expect(within(row("Высота обжима жилы")).getByText("пределы пресса 0,50–4,00 мм")).toBeTruthy();
  expect(row("Аппликатор").className).toBe("");
  expect(row("Клемма").className).toBe("");
  // Not in the ETK: the newest эталон of the same terminal says it, with its date.
  expect(within(row("Высота обжима изоляции")).getAllByRole("cell")[0].textContent).toBe("1,9из эталона 18.11");
  // The press differs from the ETK: its value is not copied into «Настроено».
  expect((within(row("Высота обжима жилы")).getByRole("textbox") as HTMLInputElement).value).toBe("");
  await waitFor(() => expect(hint).toHaveBeenLastCalledWith({ note: "высота жилы не по ЭТК",
    hint: "Выставьте 1,10–1,20 мм на пульте и нажмите «Подтвердить наладку»" }));

  fireEvent.change(within(row("Высота обжима жилы")).getByRole("textbox"), { target: { value: "1,15" } });
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить наладку" }));
  // The press still differs: an explicit second confirmation that names what differs.
  const confirm = screen.getByRole("alertdialog", { name: "Не как требуется" });
  expect(confirm.textContent).toContain("Подтвердить, как есть: 1 параметр не как требуется — высота обжима жилы");
  expect(calls.some((call) => call.method === "POST")).toBe(false);
  // A task gives no reason of its own: «как есть» waits for one, said next to the button.
  const asIs = within(confirm).getByRole("button", { name: "Подтвердить, как есть" });
  expect(asIs).toBeDisabled();
  expect(confirm.textContent).toContain("без причины не записывается");
  fireEvent.change(within(confirm).getByRole("textbox", { name: "Причина" }), { target: { value: "проба на образцах, мастер разрешил" } });
  fireEvent.click(asIs);
  expect(await screen.findByText(/^Записано в ERP \d\d:\d\d · задание наладки готово$/)).toBeTruthy();
  const posted = calls.filter((call) => call.method !== "GET");
  expect(posted).toEqual([{ url: "/api/production/setup-model/ОБ.099.1/configuration", method: "POST", body: {
    expected_version: 4, task_id: "s1", task_version: 1, values: { applicator: "A-12", crimp_height_mm: "1,15", ins_crimp_height_mm: "1,9" },
    wire: "", contact: "61117-4", reason: "", as_is: true, as_is_reason: "проба на образцах, мастер разрешил",
    deviations: [{ parameter: "Высота обжима жилы", required: "1,10–1,20 мм (из ЭТК)", on_machine: "1,25 мм", recorded: "1,15" }] } }]);
  expect(calls.some((call) => /\/machines\/card\/|\/command|\/write|\/run/.test(call.url))).toBe(false);
  expect(reload).toHaveBeenCalled();
});

it("records a setup without a task only with a reason and fills from the press, not from stale words", async () => {
  const calls = serve();
  mount({ live: { ...LIVE, crimp: { ...LIVE.crimp, height_mm: 1.15 } } }, { ...SETUP, open_tasks: [] });
  const button = screen.getByRole("button", { name: "Записать наладку" });
  expect(button).toBeDisabled();
  expect(screen.getByText("Укажите причину наладки без задания")).toBeTruthy();
  fireEvent.change(screen.getByRole("textbox", { name: "Причина" }), { target: { value: "смена аппликатора" } });
  expect(button).not.toBeDisabled();
  fireEvent.click(button);
  await screen.findByText(/^Записано в ERP \d\d:\d\d$/);
  expect(calls.find((call) => call.method === "POST")?.body).toMatchObject({ task_id: null, reason: "смена аппликатора",
    contact: "61117-4", values: { applicator: "A-12", crimp_height_mm: "1,15" } });
  expect(calls.some((call) => call.url.endsWith("/etk"))).toBe(false);
});

it("does not prefill «Настроено» from stale press words and greys the press column", async () => {
  serve();
  mount({ fresh: false }, { ...SETUP, open_tasks: [], configuration: null, references: [] });
  expect((within(row("Высота обжима жилы")).getByRole("textbox") as HTMLInputElement).value).toBe("");
  expect(screen.getByRole("columnheader", { name: "На прессе · последние" })).toBeTruthy();
  expect(within(row("Высота обжима жилы")).getByText("1,25 мм").className).toContain("machine-muted");
});

it("says why the command waits: no right, or a task of another technician", () => {
  serve();
  mount({ canWrite: false });
  expect(screen.getByRole("button", { name: "Подтвердить наладку" })).toBeDisabled();
  expect(screen.getByText("Нет права записывать наладку")).toBeTruthy();
});

it("a task assigned to another technician cannot be confirmed here", () => {
  serve();
  mount({}, { ...SETUP, open_tasks: [{ ...TASK, mine: false, can_confirm: false }] });
  fireEvent.click(screen.getByRole("radio", { name: /Опрессовка терминалов · ЭТК 3/ }));
  expect(screen.getByRole("button", { name: "Подтвердить наладку" })).toBeDisabled();
  expect(screen.getByText("Задание наладки назначено другому наладчику")).toBeTruthy();
});

it("an unreadable ETK is said once and the эталон still gives what it knows", async () => {
  serve({ etk: () => json({ detail: "Операция не назначена сотруднику" }, 403) });
  mount({ live: { ...LIVE, job: { ...LIVE.job, wire: "МГТФ 0,35" } } });
  expect(await screen.findByText(/ЭТК задания не прочитана: Операция не назначена сотруднику/)).toBeTruthy();
  expect(within(row("Высота обжима изоляции")).getByText("1,9")).toBeTruthy();
});

it("without a setup model shows the press rows and saves them by their names", async () => {
  const calls = serve();
  mount({}, { ...SETUP, parameters: [], requires_setup: { code: null, label: "не задано" }, open_tasks: [] });
  for (const name of ["Клемма", "Провод", "Аппликатор", "Высота обжима жилы", "Высота обжима изоляции", "Окно усилия обжима", "Программа пресса"]) {
    expect(row(name)).toBeTruthy();
  }
  fireEvent.change(screen.getByRole("textbox", { name: "Причина" }), { target: { value: "проверка" } });
  fireEvent.click(screen.getByRole("button", { name: "Записать наладку" }));
  await screen.findByText(/^Записано в ERP/);
  expect(calls.find((call) => call.method === "POST")?.body).toMatchObject({ values: { "Аппликатор": "A-12", "Высота обжима жилы, мм": "1,25", "Программа пресса": "61117-4" } });
});

const REF = SETUP.references[0];

it("several эталоны of one terminal, wire and applicator are never picked silently", async () => {
  serve();
  mount({}, { ...SETUP, references: [REF, { ...REF, id: "r2", values: { ins_crimp_height_mm: "1.8" }, created_at: "2026-11-20T10:00:00+01:00" },
    { ...REF, id: "r4", values: { applicator: "A-99", ins_crimp_height_mm: "2.2" }, created_at: "2026-11-21T10:00:00+01:00" }] });
  const pick = await screen.findByRole("combobox", { name: "Несколько эталонов — выберите" });
  await waitFor(() => expect(within(row("Высота обжима жилы")).getByText("1,10–1,20")).toBeTruthy());
  expect(within(row("Высота обжима изоляции")).getAllByRole("cell")[0].textContent).toBe("—");
  expect((within(row("Высота обжима изоляции")).getByRole("textbox") as HTMLInputElement).value).toBe("");
  fireEvent.change(pick, { target: { value: "r2" } });
  expect(within(row("Высота обжима изоляции")).getAllByRole("cell")[0].textContent).toBe("1,8из эталона 20.11");
  // An эталон of another applicator is not a candidate at all.
  expect(within(pick).getAllByRole("option").map((option) => option.textContent)).toEqual(["не брать эталон", "20.11 · МГТФ 0,35", "18.11 · МГТФ 0,35"]);
});

it("an эталон for another wire size (AWG while the ETK gives mm²) is not used", async () => {
  serve();
  mount({}, { ...SETUP, references: [{ ...REF, wire: "AWG22" }, { ...REF, id: "r3", values: { applicator: "A-99", ins_crimp_height_mm: "2.2" } }] });
  await waitFor(() => expect(within(row("Высота обжима жилы")).getByText("1,10–1,20")).toBeTruthy());
  expect(within(row("Высота обжима изоляции")).getAllByRole("cell")[0].textContent).toBe("—");
  expect(screen.queryByRole("combobox", { name: /эталон/i })).toBeNull();
});

it("a double click on the command sends one request", async () => {
  const calls: string[] = [];
  let answer: (value: Response) => void = () => undefined;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    if ((init?.method ?? "GET") === "POST") { calls.push(String(input)); return new Promise<Response>((resolve) => { answer = resolve; }); }
    return json(ETK);
  });
  mount({ live: { ...LIVE, crimp: { ...LIVE.crimp, height_mm: 1.15 } } });
  await waitFor(() => expect(within(row("Высота обжима жилы")).getByText("1,10–1,20")).toBeTruthy());
  const button = screen.getByRole("button", { name: "Подтвердить наладку" });
  fireEvent.click(button);
  fireEvent.click(button);
  await waitFor(() => expect(calls).toHaveLength(1));
  answer(json({ ok: true, version: 5, values: {}, task_status: "Ready" }));
  expect(await screen.findByText(/^Записано в ERP/)).toBeTruthy();
  expect(calls).toHaveLength(1);
});

it("a single-number norm without any tolerance is neutral: no highlight, no «выставьте» hint", async () => {
  serve({ etk: () => json({ ...ETK, card: { document: { operations: [{ position: 3, fields: { crimpEnds: [
    { ends: ["A"], art: "61117-4", wire: "МГТФ 0,35", section: "0,35", applicator: "A-12", crimpHeight: "1,15" }] } }] } } }) });
  const { hint } = mount({ live: { ...LIVE, crimp: { ...LIVE.crimp, tolerance_mm: null } } });
  await waitFor(() => expect(within(row("Высота обжима жилы")).getByText("1,15")).toBeTruthy());
  expect(row("Высота обжима жилы").className).toBe("");
  await waitFor(() => expect(hint).toHaveBeenLastCalledWith({ note: "", hint: "Сверьте пресс с ЭТК и нажмите «Подтвердить наладку»" }));
});

it("matches a wire size by whole tokens: a number by value, AWG by its own token", () => {
  expect([...wireTokens("МГТФ 0,35")]).toEqual(["mm0.35"]);
  expect([...wireTokens("ПуГВ 2х0,50")]).toEqual(["mm0.5"]);
  expect([...wireTokens("AWG22")]).toEqual(["awg22"]);
  expect([...wireTokens("22 AWG")]).toEqual(["awg22"]);
  // Section labels of the ETK that say where the AWG came from (13.12.2026): the words add no token.
  expect([...wireTokens("0,35 мм² (22 AWG по справочнику)")].sort()).toEqual(["awg22", "mm0.35"]);
  expect([...wireTokens("0,35 мм² (22 AWG по сечению)")].sort()).toEqual(["awg22", "mm0.35"]);
  expect([...wireTokens("24 AWG по справочнику")]).toEqual(["awg24"]);
  const refs = ["1,5", "10,5", "0.5", "AWG 22", "A"].map((wire, index) => ({ ...REF, id: `w${index}`, wire, values: {} }));
  const ids = (wires: string[]) => referenceCandidates(refs, "61117-4", wires, "").map((item) => item.wire).sort();
  expect(ids(["1"])).toEqual([]);
  expect(ids(["0,5"])).toEqual(["0.5"]);
  expect(ids(["1,50"])).toEqual(["1,5"]);
  expect(ids(["AWG22"])).toEqual(["AWG 22"]);
  expect(ids(["A"])).toEqual(["A"]);  // a press label without a size is compared whole
});

it("a lone wire is never offered a reference recorded for several wires in one contact; otherwise as before", () => {
  const texts = ["UL1007 22 AWG", "2×UL1007 22 AWG", "2 x UL1007 22 AWG", "UL1007 22 AWG + 20 AWG", "ПуГВ 2х0,50"];
  const refs = texts.map((wire, index) => ({ ...REF, id: `w${index}`, wire, values: {} }));
  const fits = (...wires: string[]) => referenceCandidates(refs, "61117-4", wires, "").map((item) => item.wire);
  expect(fits("22 AWG", "UL1007 22 AWG")).toEqual(["UL1007 22 AWG"]);
  expect(fits("0,5")).toEqual(["ПуГВ 2х0,50"]);  // a cable of two cores is one wire
  expect(fits()).toHaveLength(texts.length);  // nothing is known of the wire: every reference of the terminal to pick from, as before
});

/** The review's cases: what the ETK has for the crimp, the references of the press → the window. */
const GAP = "для суммы сечений 0,66 мм² в ячейке нет записи — нужна запись «22+22 AWG» в справочнике терминала";
const pairOf = (over = {}) => ({ ends: ["A"], art: "61117-4", wire: "UL1007 22 AWG", section: "2×22 AWG", applicator: "A-12", crimpHeight: "", gap: GAP, ...over });
const loneOf = (over = {}) => ({ ends: ["A"], art: "61117-4", wire: "UL1007 20 AWG", section: "20 AWG", applicator: "A-12", crimpHeight: "1,00", ...over });
const etkOf = (...ends: object[]) => ({ etk: () => json({ ...ETK, card: { document: { operations: [{ position: 3, fields: { crimpEnds: ends } }] } } }) });
const refOf = (wire: string, height: string, created = "2026-11-18T10:00:00+01:00") => ({ ...REF, id: wire + created, wire, created_at: created, values: { crimp_height_mm: height, ins_crimp_height_mm: "1.9" } });
const height = () => row("Высота обжима жилы").cells[1].textContent!.replace(/\u00a0/g, " "), insulation = () => row("Высота обжима изоляции").cells[1].textContent!;

it("two wires in one contact without a norm: the reason stands where the height would, and no reference of another wire", async () => {
  serve(etkOf(pairOf()));
  mount({}, { ...SETUP, references: [refOf("UL1007 22 AWG", "0.90"), refOf("2×UL1007 20 AWG", "1.30")] });
  await waitFor(() => expect(row("Провод").textContent).toContain("2×UL1007 22 AWG"));
  expect(height()).toBe(`нормы нет: ${GAP}`);
  expect(insulation()).toBe("—");
  expect(screen.queryByText(/Эталон$|Несколько эталонов/)).toBeNull();
  expect(screen.getByText("Эталона для этих проводов вместе нет — наладьте по пробным образцам")).toBeTruthy();
});

it("what is typed into «Настроено» does not change what the card asks for: no reference of a lone wire, the reason stays", async () => {
  serve(etkOf(pairOf()));
  mount({}, { ...SETUP, references: [refOf("UL1007 22 AWG", "0.90")] });
  await waitFor(() => expect(row("Провод").textContent).toContain("2×UL1007 22 AWG"));
  fireEvent.change(within(row("Провод")).getByRole("textbox"), { target: { value: "UL1007 22 AWG" } });
  expect(height()).toBe(`нормы нет: ${GAP}`);
  expect(insulation()).toBe("—");
  expect(screen.getByText(/^Эталона для этих проводов вместе нет/)).toBeTruthy();
});

it("the recorded reference of these very wires is taken by itself, the reason stays under its number", async () => {
  serve(etkOf(pairOf()));
  mount({}, { ...SETUP, references: [refOf("UL1007 22 AWG", "0.90"), refOf("2x UL1007 22 AWG", "1.05")] });
  await waitFor(() => expect(height()).toContain("1,05"));
  expect(height()).toBe(`1,05из эталона 18.11 · допуск пресса 1,00–1,10нормы нет: ${GAP}`);
  expect(insulation()).toContain("1,9");
  expect(screen.queryByText(/^Эталона для этих проводов/)).toBeNull();
});

it("22, 22 and 20 in one operation: nobody's reference speaks for all of it, and each height is said by its wires", async () => {
  serve(etkOf(pairOf(), loneOf()));
  mount({}, { ...SETUP, references: [refOf("UL1007 20 AWG", "1.02")] });
  await waitFor(() => expect(height()).toContain("20 AWG"));
  expect(height()).toBe(`2×22 AWG — нормы нет: ${GAP}20 AWG — 1,00 мм`);
  expect(insulation()).toBe("—");  // not the 1,9 of the lone wire
  expect(screen.queryByRole("combobox", { name: /Эталон|эталон/ })).toBeNull();
  expect(screen.getByText(/^Эталона для этих проводов вместе нет/)).toBeTruthy();
});

it("the reference of the pair is offered beside a lone wire, never taken for the whole operation by itself", async () => {
  serve(etkOf(pairOf(), loneOf()));
  mount({}, { ...SETUP, references: [refOf("UL1007 20 AWG", "1.02"), refOf("2×UL1007 22 AWG", "1.05")] });
  const pick = await screen.findByRole("combobox", { name: "Эталон не для всех проводов операции — выберите" });
  expect([...pick.querySelectorAll("option")].map((item) => item.textContent)).toEqual(["не брать эталон", "18.11 · 2×UL1007 22 AWG"]);
  expect(insulation()).toBe("—");
  const heights = `2×22 AWG — нормы нет: ${GAP}20 AWG — 1,00 мм`;
  expect(height()).toBe(heights);
  fireEvent.change(pick, { target: { value: (pick as HTMLSelectElement).options[1].value } });  // chosen by a person: its height stands with the wires it was recorded for
  expect(height()).toBe(`1,05эталон 18.11 · 2×UL1007 22 AWG${heights}`);
  expect(insulation()).toContain("1,9");
});

it("without a norm and without a reference the setting is still recorded", async () => {
  const calls = serve(etkOf(pairOf()));
  mount({ live: { ...LIVE, crimp: { ...LIVE.crimp, height_mm: null } } }, { ...SETUP, references: [refOf("UL1007 22 AWG", "0.90")] });
  await screen.findByText(/^Эталона для этих проводов вместе нет/);
  fireEvent.change(within(row("Высота обжима жилы")).getByRole("textbox"), { target: { value: "1,06" } });
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить наладку" }));
  await screen.findByText(/^Записано в ERP/);
  expect(calls.find((call) => call.method === "POST")?.body).toMatchObject({ values: { crimp_height_mm: "1,06" }, wire: "2×UL1007 22 AWG", contact: "61117-4" });
});

it("«Настроено» starts with the wires of the card together, never with the lone wire of the setting before; «Сверьте с ЭТК» only when there is something to check against", async () => {
  const own = { ...LIVE, job: { ...LIVE.job, wire: "" } }, before = { ...SETUP, configuration: { ...SETUP.configuration!, wire: "НВ4 0,5" } };
  const wire = () => (within(row("Провод")).getByRole("textbox") as HTMLInputElement).value;
  serve(etkOf(pairOf({ wire: "НВ4 0,5", section: "2×0,5 мм² (20 AWG)" })));
  const { hint } = mount({ live: own }, { ...before, references: [] });
  await waitFor(() => expect(wire()).toBe("2×НВ4 0,5"));  // the comma is a part of the name
  await waitFor(() => expect(hint).toHaveBeenLastCalledWith({ note: "", hint: "Наладьте по пробным образцам и нажмите «Подтвердить наладку»" }));
  cleanup();
  const known = mount({ live: own }, { ...before, references: [refOf("2×НВ4 0,5", "1.25")] });
  await waitFor(() => expect(height()).toContain("1,25"));
  const compare = { note: "", hint: "Сверьте пресс с ЭТК и нажмите «Подтвердить наладку»" };
  await waitFor(() => expect(known.hint).toHaveBeenLastCalledWith(compare));
  cleanup();
  serve(etkOf(pairOf({ crimpHeight: "1,20–1,30", crimpHeightNote: "по сумме сечений 1 мм² — подтвердить на пробных образцах", gap: undefined })));  // a norm there is, only the reference is missing
  const summed = mount({ live: own }, { ...before, references: [] });
  await screen.findByText(/^Эталона для этих проводов вместе нет/);  // the ETK is read
  await waitFor(() => expect(summed.hint).toHaveBeenLastCalledWith(compare));
  cleanup();
  serve(etkOf(pairOf(), loneOf()));  // two crimps in one operation: nobody's name says both
  mount({ live: own }, { ...before, references: [] });
  await waitFor(() => expect(row("Провод").textContent).toContain("2×UL1007 22 AWG, UL1007 20 AWG"));
  expect(wire()).toBe("");
});

it("the wires of a pair come from the card even when the panel still names the lone wire of the job before", async () => {
  serve(etkOf(pairOf({ wire: "НВ4 0,5", section: "2×0,5 мм² (20 AWG)" })));
  mount({ live: { ...LIVE, job: { ...LIVE.job, wire: "НВ4 0,5" } } }, { ...SETUP, references: [] });
  await waitFor(() => expect(row("Провод").textContent).toContain("2×НВ4 0,5"));
  expect((within(row("Провод")).getByRole("textbox") as HTMLInputElement).value).toBe("2×НВ4 0,5");
  expect(row("Провод").textContent).toContain("НВ4 0,5");  // what the panel shows stays in its own column
});

/** One core of a cable: its name has «х» and «+», but the card says one wire in the contact. */
const CABLE = "КГ 3х2,5+1х1,5";
it("the ETK says how many wires there are, not the name: «КГ 3х2,5+1х1,5» is one core and gets its own reference", async () => {
  serve(etkOf(loneOf({ wire: CABLE, section: "2,5 мм² (14 AWG)", crimpHeight: "" })));
  mount({}, { ...SETUP, references: [refOf(CABLE, "1.95"), refOf(`2×${CABLE}`, "2.60")] });
  await waitFor(() => expect(height()).toContain("1,95"));
  expect(insulation()).toContain("1,9");
  expect(screen.queryByText(/^Эталона для/)).toBeNull();
  expect(screen.queryByRole("combobox", { name: /эталон/i })).toBeNull();  // nothing to choose from: the pair's is not offered
});

it("without an ETK the name is all there is: a typed cable finds the reference of the same name, a typed pair — the pair's", async () => {
  serve();
  mount({ live: { ...LIVE, job: { ...LIVE.job, wire: "" } } }, { ...SETUP, open_tasks: [], references: [refOf(CABLE, "1.95"), refOf("НВ4 0,5", "0.96"), refOf("2×НВ4 0,5", "1.25")] });
  const type = (value: string) => fireEvent.change(within(row("Провод")).getByRole("textbox"), { target: { value } });
  type(CABLE);
  await waitFor(() => expect(height()).toContain("1,95"));
  type("2x НВ4 0,5");
  await waitFor(() => expect(height()).toContain("1,25"));
  type("НВ4 0,5");
  await waitFor(() => expect(height()).toContain("0,96"));
});

it("«Выставьте …» names a height that is not the maker's own with its mark (1062-20-0222, two wires of 0,5 mm²)", async () => {
  const sum = "по сумме сечений 1 мм² — подтвердить на пробных образцах";
  const crimp = { ends: ["A"], art: "61117-4", wire: "НВ4 0,5", section: "2×0,5 мм² (20 AWG)", applicator: "A-12", crimpHeight: "1,22 - 1,30", crimpHeightNote: sum };
  serve(etkOf(crimp));
  const { hint } = mount({ live: { ...LIVE, crimp: { ...LIVE.crimp, height_mm: 0.96 } } });
  const button = "Подтвердить наладку";
  await waitFor(() => expect(hint).toHaveBeenLastCalledWith({ note: "высота жилы не по ЭТК", hint: `Выставьте 1,22–1,30 мм (${sum}) на пульте и нажмите «${button}»` }));
  expect(height()).toBe(`1,22–1,30из ЭТК · ${sum}`);
  const field = within(row("Высота обжима жилы")).getByRole("textbox") as HTMLInputElement;
  expect([field.value, field.placeholder]).toEqual(["", ""]);  // the number does not stand in the field without its mark either
});

it("a nominal taken into «Настроено» from the ETK says there that it is by the sum", async () => {
  const sum = "по сумме сечений 1,04 мм² — подтвердить на пробных образцах";
  serve(etkOf({ ...pairOf(), crimpHeight: "1,30", crimpHeightNote: sum, gap: undefined }));
  mount({ live: { ...LIVE, crimp: { ...LIVE.crimp, height_mm: null } } });
  await waitFor(() => expect((within(row("Высота обжима жилы")).getByRole("textbox") as HTMLInputElement).value).toBe("1,30"));
  expect(row("Высота обжима жилы").cells[row("Высота обжима жилы").cells.length - 1].textContent).toContain("из ЭТК · по сумме сечений");
});

it("a name the press holds differently stays empty, and «как есть» records what is on the press", async () => {
  const calls = serve();
  mount({ live: { ...LIVE, job: { ...LIVE.job, terminal: "99999-1", applicator: "A-77" }, crimp: { ...LIVE.crimp, height_mm: 1.15 } } });
  await waitFor(() => expect(within(row("Аппликатор")).getByText("A-12")).toBeTruthy());
  expect(row("Клемма").className).toBe("is-diff");
  expect((within(row("Клемма")).getByRole("textbox") as HTMLInputElement).value).toBe("");
  expect((within(row("Аппликатор")).getByRole("textbox") as HTMLInputElement).value).toBe("");
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить наладку" }));
  const confirm = screen.getByRole("alertdialog", { name: "Не как требуется" });
  expect(confirm.textContent).toContain("клемма (запишется как на прессе: 99999-1)");
  expect(confirm.textContent).toContain("аппликатор (запишется как на прессе: A-77)");
  fireEvent.change(within(confirm).getByRole("textbox", { name: "Причина" }), { target: { value: "другая партия клемм" } });
  fireEvent.click(within(confirm).getByRole("button", { name: "Подтвердить, как есть" }));
  await screen.findByText(/^Записано в ERP/);
  expect(calls.find((call) => call.method === "POST")?.body).toMatchObject({ contact: "99999-1", values: { applicator: "A-77", crimp_height_mm: "1,15" },
    as_is: true, as_is_reason: "другая партия клемм", deviations: [
      { parameter: "Клемма", required: "61117-4 (из ЭТК)", on_machine: "99999-1", recorded: "99999-1" },
      { parameter: "Аппликатор", required: "A-12 (из ЭТК)", on_machine: "A-77", recorded: "A-77" }] });
});

it("the confirmation closes by itself once nothing differs any more (the press was set meanwhile)", async () => {
  serve();
  const props = { inventory: "ОБ.099.1", fresh: true, canWrite: true, setup: SETUP, error: "", reload: async () => undefined };
  const { rerender } = render(<Ob099Setup {...props} live={LIVE} />);
  await waitFor(() => expect(within(row("Высота обжима жилы")).getByText("1,10–1,20")).toBeTruthy());
  fireEvent.change(within(row("Высота обжима жилы")).getByRole("textbox"), { target: { value: "1,15" } });
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить наладку" }));
  expect(screen.getByRole("alertdialog", { name: "Не как требуется" })).toBeTruthy();
  rerender(<Ob099Setup {...props} live={{ ...LIVE, crimp: { ...LIVE.crimp, height_mm: 1.15 } }} />);
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  // A new difference later does not bring the old «yes» back.
  rerender(<Ob099Setup {...props} live={LIVE} />);
  expect(screen.queryByRole("alertdialog")).toBeNull();
});

it("names a crimp height calculated outside the maker's table under «Требуется» (#1382)", async () => {
  const note = "расчётная: вне диапазона производителя, от 22 AWG +10 % — подтвердить на пробных образцах";
  serve({ etk: () => json({ ...ETK, card: { document: { operations: [{ position: 3, fields: { crimpEnds: [
    { ends: ["A"], art: "61117-4", wire: "МГТФ 0,35", section: "0,35", applicator: "A-12", crimpHeight: "0,99–1,10", crimpHeightNote: note }] } }] } } }) });
  mount({ live: { ...LIVE, crimp: { ...LIVE.crimp, height_mm: 1.12 } } });
  await waitFor(() => expect(within(row("Высота обжима жилы")).getByText("0,99–1,10")).toBeTruthy());
  expect(within(row("Высота обжима жилы")).getByText(`из ЭТК · ${note}`)).toBeTruthy();
});

it("says in words what the press holds: ✓ on a match, how far outside the tolerance, a stub wire and values it cannot report", async () => {
  serve({ etk: () => json({ ...ETK, card: { document: { operations: [{ position: 3, fields: { crimpEnds: [
    { ends: ["A"], art: "61117-4", wire: "МГТФ 0,35", section: "0,35", applicator: "A-12", crimpHeight: "2,50 ± 0,05" }] } }] } } }) });
  mount({ live: { ...LIVE, crimp: { ...LIVE.crimp, height_mm: 2.58 } } });
  await waitFor(() => expect(within(row("Высота обжима жилы")).getByText("2,50 ± 0,05")).toBeTruthy());
  const height = within(row("Высота обжима жилы"));
  expect(height.getByText("из ЭТК · допуск 2,45–2,55")).toBeTruthy();
  expect(height.getByText("выше допуска на 0,03 мм")).toBeTruthy();
  expect(height.queryByLabelText("как требуется")).toBeNull();
  expect(within(row("Клемма")).getByLabelText("как требуется")).toBeTruthy();
  expect(within(row("Аппликатор")).getByLabelText("как требуется")).toBeTruthy();
  // The stub «A» is not a wire; the press cannot report the insulation height.
  expect(within(row("Провод")).getByText("не задан на пульте")).toBeTruthy();
  expect(within(row("Высота обжима изоляции")).getByText("пресс не сообщает")).toBeTruthy();
  const bar = screen.getByLabelText("Команда наладки");
  expect(bar.textContent).toContain("2 из 3 проверяемых как требуется");
  expect(bar.textContent).toContain("Высота жилы 2,58 мм вне допуска — поправьте на пульте");
});

it("offline: «Настроено» stays empty with grey samples from the ETK and the command says to type it from the press panel", async () => {
  serve();
  mount({ fresh: false });
  await waitFor(() => expect(within(row("Высота обжима жилы")).getByText("1,10–1,20")).toBeTruthy());
  const input = within(row("Высота обжима жилы")).getByRole("textbox") as HTMLInputElement;
  expect(input.value).toBe("");
  expect(input.placeholder).toBe("1,10–1,20");
  // The ETK requires it and nothing is recorded yet: «не записано», typed from the press panel.
  expect(within(row("Аппликатор")).getByText("не записано — введите с пульта")).toBeTruthy();
  const button = screen.getByRole("button", { name: "Подтвердить наладку" });
  expect(button).toBeDisabled();
  expect(screen.getByText("Нет связи — введите «Настроено» с пульта пресса")).toBeTruthy();
  fireEvent.change(input, { target: { value: "1,15" } });
  expect(button).not.toBeDisabled();
});

it("a single ETK number takes no tolerance from the press: no ✓, no «вне допуска», the difference said plainly", async () => {
  serve({ etk: () => json({ ...ETK, card: { document: { operations: [{ position: 3, fields: { crimpEnds: [
    { ends: ["A"], art: "61117-4", wire: "МГТФ 0,35", section: "0,35", applicator: "A-12", crimpHeight: "1,15" }] } }] } } }) });
  // The panel tolerance opened to ±0,50: 1,60 would pass against it — it must not.
  mount({ live: { ...LIVE, crimp: { ...LIVE.crimp, height_mm: 1.6, tolerance_mm: 0.5 } } });
  await waitFor(() => expect(within(row("Высота обжима жилы")).getByText("1,15")).toBeTruthy());
  const height = within(row("Высота обжима жилы"));
  expect(height.getByText("из ЭТК · допуск пресса 0,65–1,65")).toBeTruthy();
  expect(height.queryByLabelText("как требуется")).toBeNull();
  expect(height.getByText("+0,45 мм от ЭТК · ЭТК допуск не задаёт").className).not.toContain("need-note");
  expect(row("Высота обжима жилы").className).toBe("");
});

it("«Без задания» with nothing typed asks for nothing in the status strip", async () => {
  serve();
  const { hint } = mount({ live: { ...LIVE, crimp: { ...LIVE.crimp, height_mm: 1.15 } } }, { ...SETUP, open_tasks: [] });
  await waitFor(() => expect(hint).toHaveBeenLastCalledWith({ note: "", hint: "" }));
  fireEvent.change(screen.getByRole("textbox", { name: "Причина" }), { target: { value: "смена аппликатора" } });
  await waitFor(() => expect(hint).toHaveBeenLastCalledWith({ note: "", hint: "Сверьте значения и нажмите «Записать наладку»" }));
});

it("crimp steps whose ETK names no press are listed by name, not hidden behind «нет операций опрессовки»", () => {
  serve();
  mount({ queue: { equipment_id: "u99", inventory: "ОБ.099.1", version: "v", rows: [],
    unnamed_crimps: [{ key: "t9:o9:2", task_number: "РЗ-0040", project: "591К.3", item: "КБ1", etk_position: 2, step: "Опрессовка" }] } },
  { ...SETUP, open_tasks: [] });
  expect(screen.getByText(/^В ЭТК не указан пресс: РЗ-0040 · 591К\.3 · КБ1 · ЭТК 2/)).toBeTruthy();
  expect(screen.queryByText(/нет операций опрессовки/)).toBeNull();
});

it("an ETK applicator list «S5/M5/A2» takes any of its codes, Cyrillic «А» as Latin; another code differs", async () => {
  serve({ etk: () => json({ ...ETK, card: { document: { operations: [{ position: 3, fields: { crimpEnds: [
    { ends: ["A"], art: "61117-4", wire: "МГТФ 0,35", section: "0,35", applicator: "S5/M5/A2", crimpHeight: "1,10-1,20" }] } }] } } }) });
  const { unmount } = render(<Ob099Setup inventory="ОБ.099.1" live={{ ...LIVE, job: { ...LIVE.job, applicator: "А2" }, crimp: { ...LIVE.crimp, height_mm: 1.15 } }}
    fresh canWrite setup={SETUP} error="" reload={async () => undefined} />);
  await waitFor(() => expect(within(row("Аппликатор")).getByText("S5/M5/A2")).toBeTruthy());
  expect(within(row("Аппликатор")).getByLabelText("как требуется")).toBeTruthy();
  expect(row("Аппликатор").className).toBe("");
  unmount();
  render(<Ob099Setup inventory="ОБ.099.1" live={{ ...LIVE, job: { ...LIVE.job, applicator: "A3" }, crimp: { ...LIVE.crimp, height_mm: 1.15 } }}
    fresh canWrite setup={SETUP} error="" reload={async () => undefined} />);
  await waitFor(() => expect(row("Аппликатор").className).toBe("is-diff"));
});

it("a value the ETK requires and «Настроено» leaves empty is «не записано» and goes the «как есть» way", async () => {
  const calls = serve();
  mount({ fresh: false });
  await waitFor(() => expect(within(row("Высота обжима жилы")).getByText("1,10–1,20")).toBeTruthy());
  fireEvent.change(within(row("Аппликатор")).getByRole("textbox"), { target: { value: "A-12" } });
  expect(within(row("Высота обжима жилы")).getByText("не записано — введите с пульта")).toBeTruthy();
  fireEvent.change(within(row("Клемма")).getByRole("textbox"), { target: { value: "61117-4" } });
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить наладку" }));
  const confirm = screen.getByRole("alertdialog", { name: "Не как требуется" });
  expect(confirm.textContent).toContain("высота обжима жилы (не записано)");
  fireEvent.change(within(confirm).getByRole("textbox", { name: "Причина" }), { target: { value: "пресс без связи" } });
  fireEvent.click(within(confirm).getByRole("button", { name: "Подтвердить, как есть" }));
  await screen.findByText(/^Записано в ERP/);
  expect(calls.find((call) => call.method === "POST")?.body).toMatchObject({ as_is: true, deviations: [
    { parameter: "Высота обжима жилы", required: "1,10–1,20 мм (из ЭТК)", recorded: "" }] });
});

it("Cyrillic look-alikes are their Latin letters; «С5» typed for an applicator is S5", async () => {
  const { plainKey, applicatorKey } = await import("./Ob099Queue");
  expect(plainKey("СМ-5 а")).toBe(plainKey("CM5A"));
  expect(applicatorKey("С5")).toBe("S5");
  expect(applicatorKey("с5")).toBe(applicatorKey("S5"));
});
