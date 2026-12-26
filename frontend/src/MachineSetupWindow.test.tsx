import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { CuttingQueueRow } from "./cuttingQueueApi";
import type { MachineRow, UnitSetup } from "./machinesApi";
import { MachineSetupWindow } from "./MachineSetupWindow";

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}
afterEach(() => { vi.restoreAllMocks(); });

const ROW: MachineRow = {
  key: "machine:u94", kind: "machine", equipment_id: "u94", inventory: "ОБ.094", name: "Станок резки", pc: "", ip: "", service: "",
  version: "", link: { code: "not_installed", text: "Нет агента", tone: "neutral" }, last_seen: null, device: "",
  state: { text: "—", tone: "neutral" }, card: false, others: "", article: "BZW-886+Q2", site: "ЦАР", operations: ["Резка"], family: "Резка",
  controlled: false, setup: { code: "full", label: "полная" }, pending_setup: 0,
};
const SETUP: UnitSetup = {
  unit_id: "u94", inventory: "ОБ.094", name: "Станок резки", model: "BZW-886+Q2", requires_setup: { code: "full", label: "полная" }, reason: "",
  parameters: [{ key: "length_mm", label: "Длина реза", unit: "мм", source: "ЭТК", source_field: "Длина реза", register: "" },
    { key: "blades", label: "Ножи", unit: "", source: "оснастка", source_field: "", register: "" }],
  configuration: { values: { length_mm: "4855", blades: "под RTK 031" }, wire: "RTK 031", contact: "", set_by: "Наладчик", set_at: null, version: 3 },
  references: [], open_tasks: [], history: [{ at: "2026-12-09T13:20:00+01:00", by: "Наладчик", operation: "", reason: "смена ножа", values: { length_mm: "4855" } }],
  online: false,
};
const CUT: CuttingQueueRow = { key: "c1", task_id: "t3", operation_id: "o3", task_number: "ПЗ-0003", project: "716К.1", item: "КБ1", group_number: null, wire: null,
  wire_name: "RTK 031", length_mm: "4855", planned: "12", done: "0", left: "12", strip_a: null, strip_a_mode: null, strip_b: null, strip_b_mode: null,
  laser_mark: null, marking_mode: null, operator_names: [], warnings: [], blocked: null, setup_change: false, setup_text: "" };
const DOCUMENT = { operations: [{ position: 1, code: "CUT_COAX+2strip", fields: { lengthKd: "4855мм", cutTolerance: "0…+5 мм" } }] };

type Post = { url: string; body: Record<string, unknown> };
function mock(posts: Post[], setup: UnitSetup = SETUP, options: { cuts?: CuttingQueueRow[]; steps?: unknown[]; etk?: "ok" | "missing" | "pending" | "denied" | "network"; document?: object } = {}) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = decodeURIComponent(String(input));
    if (init?.method === "POST") { posts.push({ url, body: JSON.parse(String(init.body)) }); return json({ ok: true, version: 4, values: {} }); }
    if (url.includes("/setup-model/") && !url.includes("/etk")) return json(setup);
    if (url.includes("/machine-queue")) return json({ equipment_id: "u94", inventory: "ОБ.094", version: "v", rows: options.steps ?? [] });
    if (url.includes("/cutting-queue")) return json({ machine_id: null, version: "v", rows: options.cuts ?? [CUT] });
    if (url.includes("/etk")) {
      if (options.etk === "pending") return new Promise<Response>(() => undefined);
      if (options.etk === "denied") return json({ detail: "ЭТК этой работы вам не открыта" }, 403);
      if (options.etk === "network") throw new TypeError("Failed to fetch");
      if (options.etk === "missing") return json({ detail: "нет выданной ЭТК" }, 404);
      return json({ card: { document: options.document ?? DOCUMENT }, revision: {}, focus: { position: 1, positions: [1], code: "CUT_COAX+2strip" }, serial: null });
    }
    return json({});
  });
}
const open = (canWrite = true, close = () => undefined) => render(<MachineSetupWindow row={ROW} canWrite={canWrite} close={close} />);

it("one window: the next job is chosen, its ETK gives the norm and the tolerance next to the field, the verdict is one word as typed", async () => {
  const posts: Post[] = [];
  mock(posts);
  open();
  const length = await screen.findByRole("row", { name: /Длина реза/ });
  await waitFor(() => expect(within(length).getByText(/^4.855–4.860 мм$/)).toBeTruthy());
  expect(within(length).getByText(/^4.855 мм$/)).toBeTruthy();
  expect((screen.getByRole("combobox", { name: "Для чего" }) as HTMLSelectElement).value).toBe("cut:c1");
  expect(screen.getByRole("option", { name: "Следующая · Под работу · 716К.1 КБ1 · RTK 031 · 4\u202f855 мм" })).toBeTruthy();
  const field = within(length).getByRole("textbox", { name: "Длина реза, настроено" }) as HTMLInputElement;
  expect(field.value).toBe("");  // measured with a ruler, never pre-filled
  fireEvent.change(field, { target: { value: "4857,5" } });
  expect(within(length).getByText("в допуске")).toBeTruthy();
  fireEvent.change(field, { target: { value: "48х" } });
  expect(within(length).getByText("нужно число, мм")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Записать наладку" })).toBeDisabled();
  fireEvent.change(field, { target: { value: "4857,5" } });
  fireEvent.click(screen.getByRole("button", { name: "Записать наладку" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0]).toEqual({ url: "/api/production/setup-model/ОБ.094/configuration", body: { expected_version: 3, task_id: null,
    values: { length_mm: "4857,5", blades: "под RTK 031" }, wire: "RTK 031", contact: "", reason: "под работу ПЗ-0003 · резка 716К.1 КБ1 · RTK 031 · 4 855 мм" } });
});

it("out of tolerance cannot be recorded as fitting: only «Подтвердить, как есть» with own reason and each deviation", async () => {
  const posts: Post[] = [];
  mock(posts);
  open();
  const length = await screen.findByRole("row", { name: /Длина реза/ });
  await waitFor(() => expect(within(length).getByText(/^4.855–4.860 мм$/)).toBeTruthy());
  fireEvent.change(within(length).getByRole("textbox", { name: "Длина реза, настроено" }), { target: { value: "4853,5" } });
  expect(within(length).getByText("вне допуска")).toBeTruthy();
  expect(screen.getByRole("status", { name: "Состояние наладки" }).textContent).toContain("1 вне допуска");
  // The acceptance of a deviation is not the recommended action: the main button stays, disabled, with the reason under it.
  const main = screen.getByRole("button", { name: "Записать наладку" });
  expect(main).toBeDisabled();
  expect(main.className).toContain("primary");
  expect(screen.getByText("1 вне допуска: длина реза — поправьте и сделайте пробную")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Подтвердить, как есть…" }).className).not.toContain("primary");
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить, как есть…" }));
  const group = screen.getByRole("group", { name: "Подтвердить, как есть" });
  const confirm = screen.getByRole("button", { name: "Подтвердить, как есть" });
  expect(confirm).toBeDisabled();
  expect(within(group).getByText("без причины не записывается")).toBeTruthy();
  fireEvent.change(within(group).getByRole("textbox", { name: "Почему принимаете" }), { target: { value: "ОТК согласовал" } });
  fireEvent.click(confirm);
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body).toMatchObject({ as_is: true, as_is_reason: "ОТК согласовал",
    deviations: [{ parameter: "Длина реза", required: "4 855 мм (0…+5), 4 855–4 860 мм", on_machine: "4855", recorded: "4853,5" }] });
});

it("without a job a reason is required under the field; unsaved input asks before leaving; a viewer cannot record", async () => {
  const posts: Post[] = [];
  mock(posts);
  const close = vi.fn();
  const { unmount } = open(true, close);
  const select = await screen.findByRole("combobox", { name: "Для чего" });
  fireEvent.change(select, { target: { value: "manual" } });
  expect(screen.getByText("без причины наладка без задания не записывается")).toBeTruthy();
  fireEvent.change(screen.getByRole("textbox", { name: "Длина реза, настроено" }), { target: { value: "4856" } });
  expect(screen.getByRole("button", { name: "Записать наладку" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Закрыть окно" }));
  expect(close).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Уйти без записи" }));
  expect(close).toHaveBeenCalledTimes(1);
  unmount();
  open(false);
  await screen.findByRole("row", { name: /Длина реза/ });
  expect(screen.queryByRole("button", { name: /Записать|Настроено|Подтвердить/ })).toBeNull();
  expect(posts).toEqual([]);
});

it("a setup task of this technician is chosen first and recorded by task", async () => {
  const posts: Post[] = [];
  mock(posts, { ...SETUP, open_tasks: [{ id: "s1", version: 2, status: "В работе", operation: "716К.1 · КБ1 · Резка", planned_start: null, planned_finish: null,
    mine: true, can_confirm: true, source: { task_id: "t3", operation_id: "o3", etk_position: 1 } }] });
  open();
  const length = await screen.findByRole("row", { name: /Длина реза/ });
  await waitFor(() => expect(within(length).getByText(/^4.855–4.860 мм$/)).toBeTruthy());
  fireEvent.change(within(length).getByRole("textbox", { name: "Длина реза, настроено" }), { target: { value: "4855" } });
  fireEvent.click(screen.getByRole("button", { name: "Настроено по заданию" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body).toMatchObject({ task_id: "s1", task_version: 2, reason: "" });
});

it("while the job's ETK is read nothing can be recorded — a quick value cannot pass as an ordinary setup", async () => {
  const posts: Post[] = [];
  mock(posts, SETUP, { etk: "pending" });
  open();
  const length = await screen.findByRole("row", { name: /Длина реза/ });
  expect(screen.getByText("Читаю ЭТК работы…")).toBeTruthy();
  fireEvent.change(within(length).getByRole("textbox", { name: "Длина реза, настроено" }), { target: { value: "4853" } });
  const main = screen.getByRole("button", { name: "Записать наладку" });
  expect(main).toBeDisabled();
  expect(screen.getByText("читаю ЭТК…")).toBeTruthy();
  fireEvent.click(main);
  expect(posts).toEqual([]);
});

it("ETK not readable: said in the window, the length is not carried from «стоит сейчас», the record is marked «не сверено с ЭТК»", async () => {
  const posts: Post[] = [];
  mock(posts, SETUP, { etk: "missing" });
  open();
  await screen.findByText(/нет выданной ЭТК — допуск не показан/);
  const length = screen.getByRole("row", { name: /Длина реза/ });
  const field = within(length).getByRole("textbox", { name: "Длина реза, настроено" }) as HTMLInputElement;
  expect(field.value).toBe("");
  // The row's nominal stays the need, but without a tolerance known it is not judged and an empty value is optional.
  expect(within(length).queryByText("не записано")).toBeNull();
  fireEvent.change(field, { target: { value: "4856" } });
  fireEvent.click(screen.getByRole("button", { name: "Записать наладку" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body).toMatchObject({ values: { length_mm: "4856", blades: "под RTK 031" }, wire: "RTK 031" });
  expect(String(posts[0].body.reason)).toMatch(/^под работу ПЗ-0003 · резка .* · не сверено с ЭТК: /);
});

it("«Нужно» comes from the chosen row: wire and strips fill the column; the wire to confirm is the row's, measured fields start empty", async () => {
  const posts: Post[] = [];
  const setup: UnitSetup = { ...SETUP, parameters: [...SETUP.parameters, { key: "strip_front_mm", label: "Зачистка начала", unit: "мм", source: "ЭТК", source_field: "", register: "" },
    { key: "strip_back_mm", label: "Зачистка конца", unit: "мм", source: "ЭТК", source_field: "", register: "" }],
  configuration: { values: { length_mm: "3200", blades: "под ПВАМ", strip_front_mm: "4" }, wire: "ПВАМ 0,5", contact: "", set_by: "Наладчик", set_at: null, version: 3 } };
  mock(posts, setup, { cuts: [{ ...CUT, strip_a: "6", strip_b: "5" }] });
  open();
  const strip = await screen.findByRole("row", { name: /Зачистка начала/ });
  await waitFor(() => expect(within(strip).getAllByText(/^6 мм$/).length).toBeGreaterThan(0));
  expect((within(strip).getByRole("textbox") as HTMLInputElement).value).toBe("");
  const wire = screen.getByRole("row", { name: /Провод/ });
  expect(within(wire).getAllByText("RTK 031").length).toBeGreaterThan(0);
  expect(within(wire).getByText("ПВАМ 0,5")).toBeTruthy();
  expect((within(wire).getByRole("textbox") as HTMLInputElement).value).toBe("RTK 031");
  expect(within(wire).getByText("совпадает")).toBeTruthy();
  fireEvent.change(within(wire).getByRole("textbox"), { target: { value: "ПВАМ 0,5" } });
  expect(within(wire).getByText("не совпадает")).toBeTruthy();
});

/** Шаг опрессовки с записями обжима, как их отдаёт очередь станка, и пресс без связи с эталонами. */
const crimpOf = (section: string, over: object = {}) => ({ terminal: "T-1", wire: "НВ4 0,5", section, applicator: null, crimp_height: null, pull_force: null, crimp_height_note: null, ...over });
const stepOf = (...crimp: object[]) => ({ key: "s1", task_id: "t4", operation_id: "o4", task_number: "", project: "999К.1", item: "КБ1", pf: "", etk_position: 1, step: "Опрессовка", planned: "10", done: "0", left: "10", etk: [], warnings: [], job: null, crimp, planned_start: null });
const etalonOf = (wire: string, height: string, created = "2026-12-20T10:00:00+01:00") => ({ id: wire, wire, contact: "T-1", version: 1, values: { crimp_height_mm: height, dies: "20-16" }, created_by: "Иван", created_at: created });
const pressOf = (...references: ReturnType<typeof etalonOf>[]): UnitSetup => ({ ...SETUP, configuration: null, history: [], references,
  parameters: [{ key: "crimp_height_mm", label: "Высота обжима жилы", unit: "мм", source: "ЭТК", source_field: "", register: "" }, { key: "dies", label: "Матрица", unit: "", source: "оснастка", source_field: "", register: "" }] });
const REASON = "для суммы сечений 1 мм² в ячейке нет записи — нужна запись «0,5+0,5 мм²» в справочнике терминала";
const MISSING = "Эталона для этих проводов вместе нет — наладьте по пробным образцам";
const needed = (name: RegExp) => (screen.getByRole("row", { name }) as HTMLTableRowElement).cells[1].textContent!.replace(/\u00a0/g, " ");

it("two wires in one contact without a norm: the reason, not the last reference of the machine — which is of another wire", async () => {
  const posts: Post[] = [];
  const before = { values: { crimp_height_mm: "0.96", dies: "20-16" }, wire: "НВ4 0,5", contact: "T-1", set_by: "Наладчик", set_at: null, version: 3 };
  mock(posts, { ...pressOf(etalonOf("НВ4 0,5", "0.96"), etalonOf("2×НВ4 0,75", "1.52", "2026-12-21T10:00:00+01:00")), configuration: before }, { cuts: [], steps: [stepOf(crimpOf("2×0,5 мм² (20 AWG)", { gap: REASON }))] });
  open();
  await screen.findByText(MISSING);
  expect(needed(/Высота обжима жилы/)).toBe(`нормы нет: ${REASON}`);
  expect(needed(/Матрица/)).toBe("—");  // nor any other number of a foreign reference
  // the window says so and lets the setting be written
  expect(within(screen.getByRole("row", { name: /Провод/ })).getByText("совпадает")).toBeTruthy();  // «2×НВ4 0,5»: the comma is a part of the name
  const typed = screen.getByRole("textbox", { name: "Высота обжима жилы, настроено" }) as HTMLInputElement;
  expect([typed.value, typed.placeholder]).toEqual(["", "с линейки"]);  // the 0,96 on the machine is of the lone wire set before
  fireEvent.change(typed, { target: { value: "1,24" } });
  fireEvent.click(screen.getByRole("button", { name: "Записать наладку" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body).toMatchObject({ wire: "2×НВ4 0,5", contact: "T-1", values: { crimp_height_mm: "1,24", dies: "20-16" } });
  expect(posts[0].body).not.toHaveProperty("as_is");
});

it("a reference of these very wires together is shown above the reason", async () => {
  mock([], pressOf(etalonOf("2x НВ4 0,5", "1.26"), etalonOf("НВ4 0,5", "0.96", "2026-12-22T10:00:00+01:00")), { cuts: [], steps: [stepOf(crimpOf("2×0,5 мм² (20 AWG)", { gap: REASON }))] });
  open();
  await screen.findByText("1,26 · эталон");
  expect(needed(/Высота обжима жилы/)).toBe(`1,26 · эталоннормы нет: ${REASON}`);
  expect(needed(/Матрица/)).toBe("20-16 · эталон");
  expect(screen.queryByText(MISSING)).toBeNull();
});

it("a pair beside a lone wire: each height by its wires, and nobody's reference for the whole operation", async () => {
  mock([], pressOf(etalonOf("НВ4 0,75", "1.10"), etalonOf("2×НВ4 0,5", "1.26")), { cuts: [], steps: [stepOf(crimpOf("2×0,5 мм² (20 AWG)", { gap: REASON }), crimpOf("0,75 мм² (18 AWG)", { wire: "НВ4 0,75", crimp_height: "1,17–1,25" }))] });
  open();
  await waitFor(() => expect(needed(/Высота обжима жилы/)).toBe(`2×0,5 мм² (20 AWG) — нормы нет: ${REASON}0,75 мм² (18 AWG) — 1,17–1,25 ммэталон 2×НВ4 0,5 — 1,26 мм`));
  expect(needed(/Матрица/)).toBe("—");
  expect(screen.queryByText(/^Эталона для/)).toBeNull();  // it is there, for the pair, and says whose it is
});

/** Наладка прежней работы — одним проводом; задание наладки без строки очереди: о проводах говорит только ЭТК. */
const LONE = { values: { crimp_height_mm: "0.96", dies: "20-16" }, wire: "НВ4 0,5", contact: "T-1", set_by: "Наладчик", set_at: null, version: 3 };
const TASK = { id: "s1", version: 2, status: "В работе", operation: "999К.1 · КБ1 · Опрессовка", planned_start: null, planned_finish: null, mine: true, can_confirm: true, source: { task_id: "t4", operation_id: "o4", etk_position: 1 } };
const etkEnds = (...ends: object[]) => ({ operations: [{ position: 1, code: "PRS_TERMINAL_auto", type: "prsTerm", fields: { crimpEnds: ends.map((end) => ({ ends: ["A"], art: "T-1", wire: "НВ4 0,5", crimpHeight: "", ...end })) } }] });
const wireField = () => screen.getByRole("textbox", { name: "Провод, настроено" }) as HTMLInputElement;

it("a setup task without a queue row: the wires of a pair come from the ETK, and its height goes into the journal under their name", async () => {
  const posts: Post[] = [];
  mock(posts, { ...pressOf(), configuration: LONE, open_tasks: [TASK] }, { cuts: [], document: etkEnds({ section: "2×0,5 мм² (20 AWG)", gap: REASON }) });
  open();
  await screen.findByText(MISSING);
  expect([needed(/Провод/), wireField().value]).toEqual(["2×НВ4 0,5", "2×НВ4 0,5"]);  // not the «НВ4 0,5» of the setup before
  fireEvent.change(screen.getByRole("textbox", { name: "Высота обжима жилы, настроено" }), { target: { value: "1,24" } });
  fireEvent.click(screen.getByRole("button", { name: "Настроено по заданию" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body).toMatchObject({ task_id: "s1", wire: "2×НВ4 0,5", contact: "T-1", values: { crimp_height_mm: "1,24" } });
});

it.each(["строка очереди", "только ЭТК"])("a pair beside a lone wire (%s): the wire is typed by the person, the window names both and fills in neither the old one", async (from) => {
  const posts: Post[] = [], pair = { section: "2×0,5 мм² (20 AWG)", gap: REASON }, lone = { section: "0,75 мм² (18 AWG)", wire: "НВ4 0,75" };
  const row = from === "строка очереди";
  mock(posts, { ...pressOf(), configuration: LONE, open_tasks: row ? [] : [TASK] }, { cuts: [], steps: row ? [stepOf(crimpOf(pair.section, pair), crimpOf(lone.section, lone))] : [], document: etkEnds(pair, lone) });
  open();
  await screen.findByText(MISSING);
  expect([needed(/Провод/), wireField().value]).toEqual(["2×НВ4 0,5НВ4 0,75", ""]);
  fireEvent.change(wireField(), { target: { value: "2×НВ4 0,5" } });
  fireEvent.click(screen.getByRole("button", { name: row ? "Записать наладку" : "Настроено по заданию" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body).toMatchObject({ wire: "2×НВ4 0,5" });
});

it("a cable whose name reads like several wires is one wire: its own reference is shown, a pair's is not", async () => {
  const name = "КГ 3х2,5+1х1,5", crimp = crimpOf("2,5 мм² (14 AWG)", { wire: name });
  mock([], pressOf(etalonOf(name, "1.95"), etalonOf(`2×${name}`, "2.60", "2026-12-22T10:00:00+01:00")), { cuts: [], steps: [stepOf(crimp)] });
  open();
  await screen.findByText("1,95 · эталон");
  expect(screen.queryByText(/2,6|^Эталона для/)).toBeNull();
});

it("a reference of a cutting machine names a cable, whatever its name looks like: the last one, as before", async () => {
  mock([], { ...SETUP, references: [{ ...etalonOf("RTK 031", "0"), contact: "", values: { blades: "под RTK 031" } }, { ...etalonOf("2х0,5", "0", "2026-12-22T10:00:00+01:00"), contact: "", values: { blades: "под 2х0,5" } }] });
  open();
  await screen.findByText("под 2х0,5 · эталон");
});

it("while the ETK is read, a pair known from the queue row gets neither the wire of the setup before nor a word on references", async () => {
  mock([], { ...pressOf(etalonOf("НВ4 0,5", "0.96"), etalonOf("2×НВ4 0,5", "1.26")), configuration: LONE }, { cuts: [], etk: "pending", steps: [stepOf(crimpOf("2×0,5 мм² (20 AWG)", { gap: REASON }))] });
  open();
  await screen.findByText("Читаю ЭТК работы…");
  expect([wireField().value, needed(/Высота обжима жилы/)]).toEqual(["", `нормы нет: ${REASON}`]);
  expect(screen.queryByText(/эталон$|^Эталона для/)).toBeNull();
});

it("a lone wire: the last reference of the machine as before, but never one recorded for a pair", async () => {
  mock([], pressOf(etalonOf("НВ4 0,5", "0.96"), etalonOf("2×НВ4 0,5", "1.26", "2026-12-22T10:00:00+01:00")), { cuts: [], steps: [stepOf(crimpOf("0,5 мм² (20 AWG)"))] });
  open();
  await screen.findByText("0,96 · эталон");
  expect(screen.queryByText(/1,26|^Эталона для/)).toBeNull();
});

it("a crimp height of two wires in one contact stands with its mark, and goes with it into the journal", async () => {
  const posts: Post[] = [], sum = "по сумме сечений 1,04 мм² — подтвердить на пробных образцах";
  const setup: UnitSetup = { ...SETUP, configuration: null, history: [], parameters: [{ key: "crimp_height_mm", label: "Высота обжима жилы", unit: "мм", source: "ЭТК", source_field: "", register: "" }] };
  const crimp = { terminal: "T-1", wire: "UL1007 20 AWG", section: "2×20 AWG", applicator: null, crimp_height: "1,30", pull_force: "60", crimp_height_note: sum };
  const step = { key: "s1", task_id: "t4", operation_id: "o4", task_number: "", project: "999К.1", item: "КБ1", pf: "", etk_position: 1, step: "Опрессовка", planned: "10", done: "0", left: "10", etk: [], warnings: [], job: null, crimp: [crimp], planned_start: null };
  mock(posts, setup, { cuts: [], steps: [step] });
  open();
  const height = await screen.findByRole("row", { name: /Высота обжима жилы/ });
  await waitFor(() => expect(within(height).getByText(sum)).toBeTruthy());
  expect(within(height).getByText("1,3 мм")).toBeTruthy();
  expect(within(screen.getByRole("row", { name: /Провод/ })).getByRole("textbox")).toHaveProperty("value", "2×UL1007 20 AWG");
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить, как есть…" }));
  fireEvent.change(screen.getByRole("textbox", { name: "Почему принимаете" }), { target: { value: "высоту снимут на пробных" } });
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить, как есть" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body).toMatchObject({ wire: "2×UL1007 20 AWG", deviations: [{ parameter: "Высота обжима жилы", required: `1,3 мм (${sum})`, recorded: "" }] });
});

it("an empty value with a norm for this row is «не записано» and in the deviations; an empty nominal-only value is optional", async () => {
  const posts: Post[] = [];
  const setup: UnitSetup = { ...SETUP, parameters: [...SETUP.parameters, { key: "strip_front_mm", label: "Зачистка начала", unit: "мм", source: "ЭТК", source_field: "", register: "" }] };
  mock(posts, setup, { cuts: [{ ...CUT, strip_a: "6", strip_b: null }] });
  open();
  const length = await screen.findByRole("row", { name: /Длина реза/ });
  await waitFor(() => expect(within(length).getByText(/^4.855–4.860 мм$/)).toBeTruthy());
  const strip = screen.getByRole("row", { name: /Зачистка начала/ });
  expect(within(strip).queryByText("не записано")).toBeNull();  // 6 мм without a tolerance — optional
  expect(within(length).getByText("не записано")).toBeTruthy();
  expect(screen.getByText("1 не записано: длина реза — впишите")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить, как есть…" }));
  fireEvent.change(screen.getByRole("textbox", { name: "Почему принимаете" }), { target: { value: "длину проверит ОТК" } });
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить, как есть" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body).toMatchObject({ as_is: true, deviations: [{ parameter: "Длина реза", required: "4\u202f855 мм (0…+5), 4\u202f855–4\u202f860 мм", recorded: "" }] });
});

it("«Для чего» lists every row that can be taken, the card's «следующая» first; a blocked row is not offered", async () => {
  const cuts = Array.from({ length: 8 }, (_, index) => ({ ...CUT, key: `k${index}`, operation_id: `o${index}`, item: `КБ${index + 1}`, blocked: index === 0 ? "группа начата" : null }));
  mock([], SETUP, { cuts });
  open();
  const select = await screen.findByRole("combobox", { name: "Для чего" });
  const options = within(select).getAllByRole("option").map((item) => item.textContent);
  expect(options[0]).toMatch(/^Следующая · Под работу · 716К.1 КБ2/);
  expect(options.filter((text) => text?.includes("Под работу"))).toHaveLength(7);
  expect(options.some((text) => text?.includes("КБ1 "))).toBe(false);
  expect(options[options.length - 1]).toBe("Без задания — нужна причина");
});

it("parameters without a norm and without a value fold under «Ещё параметры»", async () => {
  const setup: UnitSetup = { ...SETUP, parameters: [...SETUP.parameters, { key: "jacket_od_mm", label: "Ø по оболочке", unit: "мм", source: "провод", source_field: "", register: "" },
    { key: "conductor_d_mm", label: "Ø центральной жилы", unit: "мм", source: "провод", source_field: "", register: "" }] };
  mock([], setup);
  open();
  const more = await screen.findByText("Ещё параметры");
  expect(more.closest("summary")?.textContent).toContain("· 2");
  const rows = screen.getAllByRole("row").map((item) => item.querySelector("th[scope=row]")?.textContent).filter(Boolean);
  expect(rows.slice(0, 3)).toEqual(["Провод", "Длина реза, мм", "Ножи"]);
});

it("the job's ETK is read through the setup-model route of this machine, not the operator-only «my tasks» route", async () => {
  const spy = mock([]);
  open();
  await screen.findByRole("row", { name: /Длина реза/ });
  await waitFor(() => expect(spy.mock.calls.some(([url]) => decodeURIComponent(String(url)).includes("/setup-model/ОБ.094/etk?task_id=t3&operation_id=o3"))).toBe(true));
  expect(spy.mock.calls.some(([url]) => String(url).includes("/my/tasks/"))).toBe(false);
});

it("a machine without parameters says to write the wire or the clamp, and a wire alone is recorded", async () => {
  const posts: Post[] = [];
  mock(posts, { ...SETUP, parameters: [], configuration: null, history: [] }, { cuts: [] });
  open();
  expect(await screen.findByText(/запишите провод или клемму/)).toBeTruthy();
  fireEvent.change(screen.getByRole("combobox", { name: "Для чего" }), { target: { value: "manual" } });
  fireEvent.change(screen.getByRole("textbox", { name: "Провод, настроено" }), { target: { value: "RTK 031" } });
  fireEvent.change(screen.getByRole("textbox", { name: "Причина" }), { target: { value: "смена ножа" } });
  fireEvent.click(screen.getByRole("button", { name: "Записать наладку" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body).toMatchObject({ wire: "RTK 031", values: {}, reason: "смена ножа" });
});

it("an ETK refused to the reader says «Нет доступа», a lost connection says «повторить» and retries — never a silent «не сверено»", async () => {
  mock([], SETUP, { etk: "denied" });
  const first = open();
  expect(await screen.findByText(/ЭТК этой работы вам не открыта — допуск не показан|Нет доступа к ЭТК этой операции — допуск не показан/)).toBeTruthy();
  first.unmount();
  mock([], SETUP, { etk: "network" });
  open();
  expect(await screen.findByText(/ЭТК не прочитана — повторить — допуск не показан/)).toBeTruthy();
  expect(screen.getByRole("button", { name: "Повторить" })).toBeTruthy();
});
