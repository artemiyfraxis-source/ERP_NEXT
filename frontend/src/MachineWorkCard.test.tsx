import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { MachineQueueRow } from "./machineQueueApi";
import type { MachineRow, MachineTaskContext } from "./machinesApi";
import { MachineWorkCard } from "./MachineWorkCard";
import type { MachineDowntime, ManualJob } from "./manualJobsApi";

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}
afterEach(() => { vi.restoreAllMocks(); });

const ROW: MachineRow = {
  key: "machine:u71", kind: "machine", equipment_id: "u71", inventory: "ОБ.071.1", name: "Паяльная станция", pc: "", ip: "", service: "",
  version: "", link: { code: "not_connected", text: "Нет подключения", tone: "neutral" }, last_seen: null, device: "",
  state: { text: "—", tone: "neutral" }, card: false, others: "", article: "T21", site: "ЦАР", operations: ["Пайка"], family: "Пайка и усадка",
  controlled: false, setup: { code: "none", label: "нет" }, pending_setup: 0,
};
const QROW: MachineQueueRow = {
  key: "q1", task_id: "t1", operation_id: "o1", task_number: "ПЗ-1", project: "708К.", item: "КБ3", pf: "ПФ-3", etk_position: 4,
  step: "Пайка", planned: "40", done: "3", left: "37",
  etk: [{ label: "Жало", value: "T21-BC2", source: "etk" }, { label: "Температура", value: "", source: "missing" }],
  warnings: ["нет в ЭТК: температура"], job: null,
};
const JOB: ManualJob = {
  id: "j1", number: "Р-000123", plc_number: "R-000123", equipment_id: "u71", inventory: "ОБ.071.1", machine: "Паяльная станция", status: "running",
  status_text: "Идёт", tone: "info", purpose: "708К. · КБ3 · Пайка", wire: "", contact: "", length_mm: null, quantity_planned: 40, reference_id: null,
  count_source: "manual", count_text: "вручную", good: null, defect: null, defect_reason: "", machine_count: null, material: "pending",
  material_text: "", material_tone: "neutral", material_note: "", cancel_reason: "", operator: "Петров", finished_by: "",
  started_at: "2026-11-21T10:12:00+03:00", finished_at: null, version: 2, progress_quantity: 18, progress_at: null, progress_over_plan: false,
  source: { task_id: "t1", operation_id: "o1", etk_position: 4, label: "708К. · КБ3 · Пайка" },
};
const DOWNTIME: MachineDowntime = {
  id: "d1", equipment_id: "u71", machine: "ОБ.071.1", reason: "no_material", reason_name: "Нет материала", comment: "",
  started_at: "2026-11-21T11:40:00+03:00", started_by: "Петров", ended_at: null, ended_by: "", open: true, seconds: 60,
};

interface Setup { etkDenied?: boolean; postRefused?: string; denied?: boolean; rows?: MachineQueueRow[]; jobs?: ManualJob[]; downtimes?: MachineDowntime[]; cut?: number; canEdit?: boolean; queueStatus?: number;
  cuts?: ReturnType<typeof cutRow>[]; parameters?: { key: string; label: string; unit: string }[]; history?: unknown[]; etk?: unknown;
  configuration?: { values: Record<string, string>; wire: string; contact: string; set_by: string; set_at: string | null; version: number } | null }
type Post = { url: string; body: unknown };

function cutRow(index: number) {
  return { key: `c${index}`, task_id: "t", operation_id: `o${index}`, task_number: "", project: "801К.", item: "КБ1", group_number: null, wire: null,
    wire_name: index === 0 ? "RTK 031" : "ПВАМ 0,5", length_mm: "100", planned: "10", done: "0", left: "10", strip_a: null as string | null, strip_a_mode: null as "full" | "partial" | null, strip_b: null as string | null, strip_b_mode: null as "full" | "partial" | null,
    laser_mark: null, marking_mode: null as "full" | "ends" | null, operator_names: [], warnings: [], blocked: null as string | null, setup_change: false, setup_text: "" };
}

function mock(setup: Setup = {}, posts: Post[] = []) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = decodeURIComponent(String(input));
    if (init?.method === "POST") {
      posts.push({ url, body: init.body ? JSON.parse(String(init.body)) : null });
      if (setup.postRefused) return json({ detail: setup.postRefused }, 422);
      return json(url.endsWith("/downtime") ? { downtime: DOWNTIME } : JOB);
    }
    if (url.includes("/setup-model/") && !url.includes("/etk")) {
      return json({ unit_id: "u71", inventory: "ОБ.071.1", parameters: setup.parameters ?? [], configuration: setup.configuration ?? null, references: [], open_tasks: [],
        history: setup.history ?? [] });
    }
    if (url.includes("/etk")) {
      if (setup.etkDenied) return json({ detail: "ЭТК этой работы вам не открыта" }, 403);
      return setup.etk ? json(setup.etk) : json({ detail: "нет ЭТК" }, 404);
    }
    if (setup.denied && (url.includes("/machine-queue") || url.includes("/cutting-queue"))) return json({ detail: "Раздел «Задания» вам не открыт." }, 403);
    if (url.includes("/machine-queue")) {
      return setup.queueStatus ? json({ detail: "Нет справочников" }, setup.queueStatus)
        : json({ equipment_id: "u71", inventory: "ОБ.071.1", version: "v", rows: setup.rows ?? [] });
    }
    if (url.includes("/cutting-queue")) {
      return json({ machine_id: null, version: "v", rows: setup.cuts ?? Array.from({ length: setup.cut ?? 0 }, (_, index) => cutRow(index)) });
    }
    if (url.includes("/manual-jobs/options")) {
      return json({ machines: [{ id: "u71", inventory: "ОБ.071.1", name: "Паяльная станция", running: null }], wires: [], contacts: [],
        references: [], can_edit: true, reasons: [{ key: "no_material", name: "Нет материала" }, { key: "other", name: "Другое" }] });
    }
    if (url.includes("/manual-jobs")) {
      return json({ date_from: "", date_to: "", rows: setup.jobs ?? [], can_edit: setup.canEdit ?? true, downtimes: setup.downtimes ?? [] });
    }
    return json({});
  });
}
const open = (canWrite = true, row = ROW) => render(<MachineWorkCard row={row} canWrite={canWrite} close={() => undefined} openSetup={() => undefined} />);
const incoming: MachineTaskContext = { taskId: "t1", operationId: "o1", loadRequested: true, action: {
  etk_position: 4, equipment_id: "u71", inventory_number: "ОБ.071.1", display_name: "Пайка", model: null, card_kind: "generic",
  connectivity: { state: "unsupported", fresh: false, last_seen: null }, open_permitted: true, load_permitted: false, can_open: true, can_load: false, blocker: null,
  source: { kind: "generic", task_id: "t1", operation_id: "o1", etk_position: 4, queue_kind: "machine" } } };
const status = () => screen.getByRole("status", { name: "Состояние станка" });

it("incoming operation/ETK position selects the exact non-first queue row; opening and selection never start work", async () => {
  const posts: Post[] = [];
  mock({ rows: [{ ...QROW, key: "q2", etk_position: 3, item: "КБ другая" }, QROW] }, posts);
  render(<MachineWorkCard row={ROW} canWrite close={() => undefined} openSetup={() => undefined} incoming={incoming} />);
  await screen.findByText("КБ3");
  expect(screen.getByText("КБ3").closest("tr")).toHaveAttribute("aria-current", "true");
  expect(screen.getByText("КБ другая").closest("tr")).not.toHaveAttribute("aria-current");
  fireEvent.click(screen.getByText("КБ3"));
  expect(posts).toEqual([]);
  fireEvent.click(within(screen.getByText("КБ3").closest("tr")!).getByRole("button", { name: "Взять в работу" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body).toMatchObject({ source: { task_id: "t1", operation_id: "o1", etk_position: 4 } });
});

it("missing incoming queue source shows an error without selecting the first or running row", async () => {
  const posts: Post[] = [];
  mock({ rows: [{ ...QROW, etk_position: 3, job: { id: "j1", number: "Р-1", progress_quantity: 0 } }] }, posts);
  render(<MachineWorkCard row={ROW} canWrite close={() => undefined} openSetup={() => undefined} incoming={incoming} />);
  expect(await screen.findByText(/Задание из инструкции больше не найдено/)).toBeVisible();
  expect(screen.getByText("КБ3").closest("tr")).not.toHaveAttribute("aria-current");
  expect(screen.queryByRole("region", { name: "Режим по ЭТК" })).not.toBeInTheDocument();
  expect(posts).toEqual([]);
});

it("incoming cutting work focuses its row; only an explicit «Готово» in that row records it on this unit", async () => {
  const posts: Post[] = [];
  mock({ cut: 1 }, posts);
  render(<MachineWorkCard row={ROW} canWrite close={() => undefined} openSetup={() => undefined} incoming={{ ...incoming,
    action: { ...incoming.action, source: { kind: "generic", task_id: "t", operation_id: "o0", etk_position: 1, queue_kind: "cutting" } } }} />);
  const row = (await screen.findByText("RTK 031")).closest("tr")!;
  await waitFor(() => expect(row).toHaveAttribute("aria-current", "true"));
  expect(posts).toEqual([]);
  fireEvent.change(within(row).getByRole("textbox", { name: "Сколько готово, шт" }), { target: { value: "4" } });
  fireEvent.click(within(row).getByRole("button", { name: "Готово · 4 шт" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0]).toEqual({ url: "/api/production/cutting-queue/done", body: { task_id: "t", operation_id: "o0", quantity: 4, equipment_id: "u71" } });
});

it("free machine: «Свободен», one queue table with warnings, the row's ETK mode and no «Закрыть» button", async () => {
  mock({ rows: [QROW] });
  open();
  await screen.findByText("708К.");
  expect(status().textContent).toContain("Свободен");
  expect(status().textContent).toContain("счёт вручную");
  expect(screen.queryByRole("tab")).toBeNull();
  expect(screen.queryByRole("button", { name: "Закрыть" })).toBeNull();
  expect(screen.getByRole("button", { name: "Закрыть окно" }).textContent).toBe("×");
  expect(screen.getByText("нет в ЭТК: температура")).toBeTruthy();
  expect(screen.getByText("следующая")).toBeTruthy();
  fireEvent.click(screen.getByText("708К."));
  const etk = screen.getByRole("region", { name: "Режим по ЭТК" });
  expect(within(etk).getByText("T21-BC2")).toBeTruthy();
  const missing = within(etk).getByText("не задано").closest("li")!;
  expect(missing.className).toContain("is-missing");
});

it("«Взять в работу» in the row starts a manual job with the queue row as its source and planned = left", async () => {
  const posts: Post[] = [];
  mock({ rows: [QROW] }, posts);
  open();
  fireEvent.click(await screen.findByRole("button", { name: "Взять в работу" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].url).toBe("/api/production/manual-jobs");
  expect(posts[0].body).toEqual({ equipment_id: "u71", purpose: "708К. · КБ3 · Пайка", wire: "", contact: "", length_mm: "", quantity_planned: 37,
    reference_id: null, source: { task_id: "t1", operation_id: "o1", etk_position: 4 } });
});

it("running job: «Сейчас» block, «+10» records the total at once, a typed total is «Записать N», «Закончить…» finishes without a material issue", async () => {
  const posts: Post[] = [];
  mock({ rows: [{ ...QROW, job: { id: "j1", number: "Р-000123", progress_quantity: 18 } }, { ...QROW, key: "q9", item: "КБ9" }], jobs: [JOB] }, posts);
  open();
  await screen.findByText("в работе Р-000123");
  expect(status().textContent).toContain("Работает");
  expect(status().textContent).toContain("Р-000123 · 708К. · КБ3 · Пайка · с 10:12 · Петров");
  const now = screen.getByRole("region", { name: "Сейчас" });
  expect(within(now).getByText("из 40 шт")).toBeTruthy();
  expect(within(now).getByText("Сдать ПФ — в «Заданиях»")).toBeTruthy();
  // Another row cannot be taken while a job runs: the reason is in the row.
  const other = screen.getByText("КБ9").closest("tr")!;
  expect(within(other).getByRole("button", { name: "Взять в работу" })).toBeDisabled();
  expect(within(other).getByText("идёт другое задание: Р-000123")).toBeTruthy();
  fireEvent.click(within(now).getByRole("button", { name: "+10" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0]).toEqual({ url: "/api/production/manual-jobs/j1/progress", body: { version: 2, quantity: 28 } });
  const field = within(now).getByRole("textbox", { name: "Сделано, шт" });
  fireEvent.change(field, { target: { value: "45" } });
  expect(within(now).getByText(/Больше плана \(40\)/)).toBeTruthy();
  fireEvent.click(within(now).getByRole("button", { name: "Записать 45" }));
  await waitFor(() => expect(posts).toHaveLength(2));
  expect(posts[1]).toEqual({ url: "/api/production/manual-jobs/j1/progress", body: { version: 2, quantity: 45 } });
  fireEvent.click(within(now).getByRole("button", { name: "Закончить…" }));
  const form = await screen.findByRole("form", { name: "Завершить Р-000123" });
  fireEvent.change(within(form).getByLabelText("Брак, шт"), { target: { value: "2" } });
  expect(within(form).getByText("Укажите причину брака")).toBeTruthy();
  expect(within(form).getByRole("button", { name: /Завершить работу/ })).toBeDisabled();
  fireEvent.change(within(form).getByLabelText("Причина"), { target: { value: "перегрев" } });
  expect(within(form).queryByText(/больше плана/)).toBeNull();
  // Good + defect over the plan (40) warns before sending; it is not a block (the КБ run is the server's hard limit).
  fireEvent.change(within(form).getByLabelText("Годные, шт"), { target: { value: "40" } });
  expect(within(form).getByText("больше плана на 2 шт — запишется с предупреждением")).toBeTruthy();
  expect(within(form).getByRole("button", { name: "Завершить работу · 40 шт" })).toBeEnabled();
  fireEvent.change(within(form).getByLabelText("Годные, шт"), { target: { value: "18" } });
  fireEvent.click(within(form).getByRole("button", { name: "Завершить работу · 18 шт" }));
  await waitFor(() => expect(posts).toHaveLength(3));
  expect(posts[2].url).toBe("/api/production/manual-jobs/j1/finish");
  expect(posts[2].body).toEqual({ version: 2, good: 18, defect: 2, defect_reason: "перегрев", material: "not_issued", material_note: "Материал из задания" });
});

it("downtime: the status says why and since when; «Закончить простой» stops it", async () => {
  const posts: Post[] = [];
  mock({ downtimes: [DOWNTIME] }, posts);
  open();
  await waitFor(() => expect(status().textContent).toContain("Нет материала · с 11:40"));
  expect(status().textContent).toContain("Простой");
  fireEvent.click(screen.getByRole("button", { name: "Закончить простой" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].url).toBe("/api/production/manual-jobs/downtime/d1/stop");
});

it("a downtime reason «Другое» needs a comment", async () => {
  const posts: Post[] = [];
  mock({}, posts);
  open();
  await screen.findByText("В очереди станка пусто", { exact: false });
  fireEvent.click(screen.getByRole("button", { name: "Простой…" }));
  const form = await screen.findByRole("form", { name: "Простой станка" });
  await within(form).findByRole("option", { name: "Другое" });
  fireEvent.change(within(form).getByLabelText("Причина"), { target: { value: "other" } });
  const submit = within(form).getByRole("button", { name: "Начать простой" }) as HTMLButtonElement;
  expect(submit.disabled).toBe(true);
  expect(within(form).getByText("Для «Другое» нужен комментарий")).toBeTruthy();
  fireEvent.change(within(form).getByLabelText("Комментарий"), { target: { value: "ждём наладчика" } });
  expect(submit.disabled).toBe(false);
  fireEvent.click(submit);
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body).toEqual({ equipment_id: "u71", reason: "other", comment: "ждём наладчика" });
});

it("a viewer sees the queue without write buttons; a queue error is shown", async () => {
  mock({ rows: [QROW], canEdit: false });
  const { unmount } = open(false);
  await screen.findByText("708К.");
  expect(screen.queryByRole("button", { name: "Взять в работу" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Простой…" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Работа без задания…" })).toBeNull();
  unmount();
  vi.restoreAllMocks();
  mock({ queueStatus: 503 });
  open();
  expect((await screen.findAllByRole("alert"))[0].textContent).toContain("Нет справочников");
});

it("cutting rows sit in the same table with strips and marking; the setup line says whether the last setup fits the next job", async () => {
  mock({ cut: 2, configuration: { values: {}, wire: "ПВАМ 0.5", contact: "", set_by: "Наладчик", set_at: "2026-12-09T13:20:00+03:00", version: 3 } });
  open(true, { ...ROW, family: "Резка" });
  const first = (await screen.findByText("RTK 031")).closest("tr")!;
  expect(screen.getByRole("columnheader", { name: "Зачистка А, мм" })).toBeTruthy();
  expect(screen.getByRole("columnheader", { name: "Маркировка" })).toBeTruthy();
  const setup = screen.getByRole("group", { name: "Наладка станка" });
  await waitFor(() => expect(setup.textContent).toContain("нужна наладка: Провод RTK 031 (стоит ПВАМ 0.5)"));
  expect(within(first).getByText("нужна: провод")).toBeTruthy();
  expect(setup.textContent).toContain("ПВАМ 0.5 · Наладчик");
});

const CUTTER_PARAMS = [{ key: "length_mm", label: "Длина реза", unit: "мм" }, { key: "jacket_strip_mm", label: "Снятие оболочки", unit: "мм" }];
const CUTTER_SET = { values: { length_mm: "4857.5", jacket_strip_mm: "9.7" }, wire: "RTK 031", contact: "", set_by: "Наладчик", set_at: null, version: 3 };
const coaxCut = (over: Partial<ReturnType<typeof cutRow>> = {}) => ({ ...cutRow(0), length_mm: "4855", strip_a: "9,7", strip_a_mode: "full" as const, strip_b: null, marking_mode: "ends" as const, ...over });
/** ЭТК резки коакса: допуск длины и программа зачистки одним слоем (оболочка 9,7 ± 0,4). */
const etkOf = (tolerance: string) => ({ card: { document: { operations: [{ position: 2, fields: { cutTolerance: tolerance,
  coax: { stripProgram: { boundaries: [{ layer: "jacket", value: "9,7", tolerance: "±0,4" }] } } } }] } }, focus: { position: 2, code: "" } });
const JOURNAL = [{ at: "2026-12-10T08:00:00Z", by: "Наладчик", operation: "", reason: "под работу", values: {} }];

it("a blocked first cutting row is not «следующая»: it shows its reason, the next takeable row is judged with its ETK tolerance", async () => {
  mock({ cuts: [{ ...coaxCut(), key: "b", operation_id: "ob", blocked: "группа начата" }, coaxCut({ key: "n", operation_id: "on" })], parameters: CUTTER_PARAMS,
    configuration: CUTTER_SET, history: [{ at: "2026-12-10T08:00:00Z", by: "Наладчик", operation: "", reason: "под работу", values: {} }], etk: etkOf("0…+5 мм") });
  open(true, { ...ROW, family: "Резка" });
  const rows = (await screen.findAllByText("RTK 031")).map((cell) => cell.closest("tr")!);
  expect(within(rows[0]).getByText("группа начата")).toBeTruthy();
  expect(within(rows[0]).queryByText("следующая")).toBeNull();
  expect(within(rows[1]).getByText("следующая")).toBeTruthy();
  expect(within(rows[1]).getByText("по краям")).toBeTruthy();
  const setup = screen.getByRole("group", { name: "Наладка станка" });
  await waitFor(() => expect(setup.textContent).toMatch(/для следующей: наладка от 10\.12 \d\d:00 — подходит, новая не нужна/));
  expect(within(rows[1]).getByText("подходит")).toBeTruthy();
});

it("the same wire but a setup accepted «как есть» or a length out of tolerance is never «подходит»", async () => {
  const history = [{ at: "2026-12-10T08:00:00Z", by: "Наладчик", operation: "", reason: "под работу", values: {}, as_is: true, as_is_reason: "нет ножа" }];
  mock({ cuts: [coaxCut()], parameters: CUTTER_PARAMS, configuration: CUTTER_SET, history, etk: etkOf("0…+5 мм") });
  const { unmount } = open(true, { ...ROW, family: "Резка" });
  const setup = screen.getByRole("group", { name: "Наладка станка" });
  await waitFor(() => expect(setup.textContent).toContain("последняя наладка принята «как есть» — проверьте длину и разделку: 4\u202f855 мм, 9,7"));
  unmount();
  vi.restoreAllMocks();
  mock({ cuts: [coaxCut()], parameters: CUTTER_PARAMS, configuration: { ...CUTTER_SET, values: { ...CUTTER_SET.values, length_mm: "4850" } }, history: JOURNAL, etk: etkOf("0…+5 мм") });
  open(true, { ...ROW, family: "Резка" });
  const again = screen.getByRole("group", { name: "Наладка станка" });
  await waitFor(() => expect(again.textContent).toContain("провод тот же — проверьте длину: 4\u202f855 мм"));
  expect(screen.getByText("проверить: длину")).toBeTruthy();
});

it("«Работа без задания…» opens the start form with typed parameters and the card machine fixed", async () => {
  const posts: Post[] = [];
  mock({ rows: [QROW] }, posts);
  open();
  fireEvent.click(await screen.findByRole("button", { name: "Работа без задания…" }));
  const form = await screen.findByRole("form", { name: "Новая работа" });
  expect(within(form).getByRole("combobox", { name: "Станок" })).toBeDisabled();
  expect(within(form).queryByRole("combobox", { name: "Задание" })).toBeNull();
  fireEvent.change(within(form).getByLabelText("Зачем"), { target: { value: "Проверка образца" } });
  fireEvent.change(within(form).getByLabelText("Провод"), { target: { value: "ПВАМ" } });
  fireEvent.change(within(form).getByLabelText("Количество, шт"), { target: { value: "2" } });
  fireEvent.click(within(form).getByRole("button", { name: "Начать работу" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body).toMatchObject({ equipment_id: "u71", purpose: "Проверка образца", wire: "ПВАМ", quantity_planned: 2 });
  expect(posts[0].body).not.toHaveProperty("source");
});

it("a refused «Готово» stays on the card with the server's reason after the reload, and the typed number is kept", async () => {
  const posts: Post[] = [];
  mock({ cut: 1, postRefused: "Этап 1: уже сдано 0 из 10, осталось 10." }, posts);
  open();
  const field = await screen.findByLabelText("Сколько готово, шт");
  fireEvent.change(field, { target: { value: "99999" } });
  fireEvent.click(screen.getByRole("button", { name: "Готово · 99999 шт" }));
  const alert = await screen.findByText(/Готово не записано/);
  expect(alert.closest("[role=alert]")?.textContent).toContain("осталось 10");
  // The queue was re-read after the refusal; the message and the number are still there.
  await waitFor(() => expect(posts).toHaveLength(1));
  await new Promise((resolve) => setTimeout(resolve, 30));
  expect(screen.getByText(/Готово не записано/)).toBeTruthy();
  expect((screen.getByLabelText("Сколько готово, шт") as HTMLInputElement).value).toBe("99999");
  expect(screen.getByText("не записано")).toBeTruthy();
});

it("after a partial «Готово» the field is empty and the button needs a number; the recorded count is shown beside it", async () => {
  const posts: Post[] = [];
  mock({ cut: 1 }, posts);
  open();
  fireEvent.change(await screen.findByLabelText("Сколько готово, шт"), { target: { value: "2" } });
  fireEvent.click(screen.getByRole("button", { name: "Готово · 2 шт" }));
  await screen.findByText("записано 2 шт");
  expect((screen.getByLabelText("Сколько готово, шт") as HTMLInputElement).value).toBe("");
  expect((screen.getByRole("button", { name: "Готово" }) as HTMLButtonElement).disabled).toBe(true);
  expect(posts).toHaveLength(1);
});

it("a role without the «Задания» section sees one notice instead of «очередь пуста» and two errors", async () => {
  mock({ denied: true });
  open();
  expect(await screen.findByText(/Очередь станка вам не открыта — нужен раздел/)).toBeTruthy();
  expect(screen.queryByText(/очередь пуста/)).toBeNull();
  expect(screen.queryByText(/В очереди станка пусто/)).toBeNull();
  expect(screen.queryByText(/Раздел «Задания» вам не открыт/)).toBeNull();
  expect(screen.getByRole("status", { name: "Состояние станка" }).textContent).toContain("очередь станка вам не открыта");
});

it("«ждёт наладки» follows the machine row's pending_setup, like the tile", async () => {
  mock();
  open(true, { ...ROW, pending_setup: 2 });
  expect(await screen.findByText(/ждёт наладки · 2/)).toBeTruthy();
});

it("the refusal tail fits the command: a refused downtime does not promise a kept number; the work card says when the ETK is closed to the reader", async () => {
  const posts: Post[] = [];
  mock({ postRefused: "Простой уже идёт", cut: 1, etkDenied: true }, posts);
  open();
  expect(await screen.findByText("Нет доступа к ЭТК этой операции")).toBeTruthy();
  fireEvent.click(await screen.findByRole("button", { name: "Простой…" }));
  fireEvent.click(await screen.findByRole("button", { name: "Начать простой" }));
  const alert = await screen.findByText(/Простой не начат/);
  expect(alert.closest("[role=alert]")?.textContent).toContain("Проверьте причину и повторите");
  expect(alert.closest("[role=alert]")?.textContent).not.toContain("набранное сохранено");
});
