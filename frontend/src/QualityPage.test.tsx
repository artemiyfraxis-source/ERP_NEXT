import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { QualityPage, boxAcceptedText, operationName } from "./QualityPage";
import { type Principal, type ProductionInstrument, type ProductionOperation, type ProductionTask, type QcPlan } from "./api";
import type { QcBoardGroup } from "./qualityApi";
import { normalizeProjectNumber } from "./projectNumber";

const user = { id: "10000000-0000-0000-0000-000000000001", email: "u@example.test", name: "Сотрудник", department: "Производство" };
// Access levels: the section «ОТК» (`quality`) holds the inspection and the instrument registry, «Ресурсное планирование»
// (`production`) the decisions on rejects; the reads of both come with a view of `production`.
const as = (level: string, permissions: Principal["permissions"]): Principal => ({ user, roles: [level], access_level: level, permissions });
const qc = as("foreman", { quality: "edit", production: "view" });
const master = as("foreman", { production: "edit", quality: "view" });
const admin = as("admin", {});

const cutA = "71000000-0000-0000-0000-0000000000a1";
const cutB = "71000000-0000-0000-0000-0000000000b2";
const assembly = "71000000-0000-0000-0000-0000000000c3";
const stageOp = (id: string, position: number, stage: string, extra: Partial<ProductionOperation>): ProductionOperation => ({
  id, position, code: `OP-0${position}`, stage, description: "", seconds_per_unit: "60", setup_seconds: "0", norm_seconds: 600,
  operator_ids: [], planned_start: null, planned_finish: null, assigned_by: "Мастер", ...extra,
});
// Сетевой график: две нарезки идут в сборку, сборка — финал.
const branched: ProductionTask = {
  id: "70000000-0000-0000-0000-000000000001", number: "ПЗ-0001", version: 2, created_at: "2026-09-22T09:00:00+02:00",
  project: "591K.3", item: "591K.3.КБ1", name: "Жгут", quantity: 10, fulfillment_request_id: null, deadline: "2026-10-01",
  status: "Запущено", launched_by: "Мастер", planned_start: null, planned_finish: null, assigned: 0,
  operations: [
    stageOp(cutA, 1, "Нарезка А", { inputs: [], first: true, final: false, required_quantity: "10" }),
    stageOp(cutB, 2, "Нарезка Б", { inputs: [], first: true, final: false, required_quantity: "20" }),
    stageOp(assembly, 3, "Сборка", {
      inputs: [
        { operation_id: cutA, position: 1, per_unit: "1", transfer_batch: null },
        { operation_id: cutB, position: 2, per_unit: "2", transfer_batch: null },
      ],
      first: false, final: true, required_quantity: "10",
    }),
  ],
};

const box = (number: string, position: number, operationId: string) => ({
  id: `74000000-0000-0000-0000-00000000010${position}`, number, version: 1, task_id: branched.id, operation_id: operationId, item: branched.item,
  operation_position: position, operator_id: "10000000-0000-0000-0000-000000000002", quantity: "5", consumed: "0", reserved: "0", rejected: "0",
  available: "5", status: "Подтверждена", created_at: "2026-09-22T09:00:00+02:00", closed_at: null, closed_by: null,
  confirmed_at: "2026-09-22T10:00:00+02:00", confirmed_by: "Мастер", return_reason: "",
});

const micrometer: ProductionInstrument = {
  id: "75000000-0000-0000-0000-000000000001", version: 1, inventory_number: "СИ-014", name: "Микрометр МК-25",
  instrument_type: "Микрометр", verification_number: "П-2026/118", verified_at: "2026-09-01T09:00:00",
  verification_due: "2027-09-01T09:00:00", status: "Действует",
  kind: "Средство измерений", parent_id: null, serial_number: "МК-25-14", manufacturer: "", doc_designation: "", quantity: 1, storage_location: "ОТК", warehouse_grn: "", files: [],
};
const unverifiedInstrument: ProductionInstrument = {
  ...micrometer, id: "unverified", inventory_number: "СИ-099", name: "Тестовый прибор",
  status: "Поверка не подтверждена", verification_number: null, verified_at: null, verification_due: null,
};

const vna = { ...micrometer, id: "75000000-0000-0000-0000-0000000000aa", inventory_number: "СИ-020", name: "Анализатор цепей", instrument_type: "ВАЦ" };

const rejection = {
  id: "73000000-0000-0000-0000-000000000001", box_id: "74000000-0000-0000-0000-000000000001", box_number: "000002-4", item: "591K.3.КБ1",
  inspected_at: "2026-09-22T09:00:00+02:00", rejected: 1, defect_number: "Б-000001-7", defect_character: "Обрыв",
  defect_description: "Нет контакта", status: "Ожидает решения", decision: null,
};

const defect = {
  id: "76000000-0000-0000-0000-000000000001", number: "Б-000009-1", version: 1, created_at: "2026-09-22T09:00:00+02:00",
  output_id: "77000000-0000-0000-0000-000000000001", source_box_id: "74000000-0000-0000-0000-000000000001", task_id: branched.id,
  operation_id: cutA, operator_id: "10000000-0000-0000-0000-000000000002", quantity: "2", character: "Царапина",
  description: "Повреждена изоляция", status: "Ожидает решения", replaced_by_output_id: null,
};

function json(body: unknown) {
  return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
}

interface Data {
  boxes?: unknown[];
  instruments?: ProductionInstrument[];
  rejections?: unknown[];
  defects?: unknown[];
  vswrTasks?: unknown[];
  /** Ответ окна ОТК `/qc/plan/…`: план или готовый ответ (ошибка); по умолчанию — ЭТК без проверок. */
  plan?: QcPlan | Response;
  get?: (path: string) => Response | null;
}

const emptyPlan: QcPlan = {
  task: { id: "", number: "ПЗ-0001", project: "591K.3", item: "591K.3.КБ1", name: "Жгут", quantity: 10 },
  etk: { item_index: "КБ1", product_name: "Жгут", revision: 3, current_revision: 3 },
  checks: [], instruments: [], missing_instruments: [], vswr: null, defects: [],
  sto: { designation: "СТО ФРАК-001-2026", revision: "3", title: "Типовые дефекты" },
};
// План трёхоперационной ЭТК коаксиальной сборки — как его собирает сервер (test_qc_plan_api).
const richPlan: QcPlan = {
  ...emptyPlan,
  checks: [
    { kind: "visual", title: "Внешний осмотр", method: "СТО ФРАК-001-2026, разд. 4.1, 4.4.5", tools: ["Лупа 4×", "Визуально"],
      items: [{ operation: "2. Пайка центрального контакта", text: "Галтель ровная, без наплывов", tolerance: "" }] },
    { kind: "dimensions", title: "Размеры", method: "СТО ФРАК-001-2026, разд. 4.1", tools: ["Штангенциркуль"],
      items: [{ operation: "1. Резка кабеля", text: "Длина отрезка по ЭТК", tolerance: "500 ± 5 мм" }] },
    { kind: "vswr", title: "КСВН", method: "СТО ФРАК-002-2026; СТО ФРАК-001-2026, разд. 4.8", tools: ["ВАЦ (S11, S22)"], required: true,
      items: [{ operation: "3. Контроль КСВН", text: "Измерить КСВН с двух концов", tolerance: "≤ 1,35" }] },
    { kind: "continuity", title: "Прозвонка", method: "СТО ФРАК-001-2026, разд. 4.4.5", tools: ["Тестер цепей"], items: [] },
  ],
  instruments: [{ id: "75000000-0000-0000-0000-000000000001", inventory_number: "СИ-014", name: "Микрометр МК-25", purpose: "Размеры" }],
  missing_instruments: [{ tool: "Тестер цепей", purpose: "Прозвонка" }],
  vswr: { mode: "all", every: null, total: 20, measured: 12, failed: 1, max_vswr: 1.42, norm_vswr_max: 1.35, band_mhz: [1000, 3000],
    norm_status: "ok", norm_reason: "", units: [
      { position: 1, serial_number: "ПЗ-0001-0001", verdict: "pass", verdict_name: "Годно", max_vswr: 1.2, instrument_id: "vna", passport_available: true },
      { position: 5, serial_number: "ПЗ-0001-0005", verdict: "fail", verdict_name: "Не годно", max_vswr: 1.42, instrument_id: "vna" },
    ] },
  defects: [
    { code: "4.1.17", section: "4.1", designation: "СТО ФРАК-001-2026", defect: "Длина вне допуска", criterion: "Длина не по КД", class: "Значительный" },
    { code: "5.8.1", section: "5.8", designation: "СТО ФРАК-003-2026", defect: "КСВН вне нормы", criterion: "КСВН сборки больше нормы КД", class: "Критический" },
  ],
};

const queued = new Set(["Закрыта оператором", "Подтверждена"]);
const taskRef = { id: branched.id, number: branched.number, project: branched.project, item: branched.item, name: branched.name, quantity: branched.quantity };
/** Доска, как её собирает сервер (qc_items_api): коробки финальной операции партией, брак цеха и брак ОТК коробок. */
function board(data: Data) {
  const groups: QcBoardGroup[] = [
    ...((data.boxes ?? []) as Array<ReturnType<typeof box> & { kb_shipped?: boolean }>)
      .filter((item) => item.operation_id === assembly && queued.has(item.status) && !item.kb_shipped)
      .map((item) => ({ key: `box:${item.id}`, column: "waiting" as const, kind: "batch" as const, task: taskRef, control: "", vswr: null,
        handed_at: item.closed_at ?? item.created_at, items: [], box: { ...item, code: null } as unknown as QcBoardGroup["box"] })),
    ...((data.defects ?? []) as Array<typeof defect>).map((item) => ({ key: `defect:${item.id}`, column: "rejected" as const, kind: "defect" as const,
      task: taskRef, control: "", vswr: null, handed_at: item.created_at, items: [],
      defect: { id: item.id, number: item.number, version: item.version, quantity: Number(item.quantity), character: item.character, description: item.description, operator: "Оператор" } })),
    ...((data.rejections ?? []) as Array<typeof rejection>).map((item) => ({ key: `inspection:${item.id}`, column: "rejected" as const, kind: "box_reject" as const,
      task: taskRef, control: "", vswr: null, handed_at: item.inspected_at, items: [],
      rejection: { id: item.id, defect_number: item.defect_number, rejected: item.rejected, character: item.defect_character, description: item.defect_description, box: item.box_number } })),
  ];
  // Проект 591K.3 на доске: КБ1 партией — по коробкам, ждущим ОТК (как строит сервер: projects + today).
  const waiting = groups.filter((group) => group.kind === "batch");
  const counts = { items: 10, idle: 0, waiting: waiting.length ? 10 : 0, rework: 0, rejected: 0, accepted: 0, scrapped: 0 };
  const projects = waiting.length ? [{ key: normalizeProjectNumber(branched.project), project: branched.project, customer: "Заказчик", deadline: "2026-10-01", last_handed_at: waiting[0].handed_at, active: true, counts,
    kbs: [{ task_id: branched.id, task_number: branched.number, kb: "КБ1", item: branched.item, name: branched.name, quantity: 10, handed_at: waiting[0].handed_at,
      control: "1 шт. на партию", escalated: false, vswr_mode: "none" as const, vswr_norm: null, batch: true, counts, last_accepted_at: null, done: false }] }] : [];
  return { groups, workshop_defects: (data.defects ?? []).length, expired_instruments: 0, accepted_days: 30, projects, today: { checked: 0, rejected: 0 }, batch_history: [] };
}

function qualityFetch(data: Data = {}, post: (path: string, body: unknown) => Response | null = () => null) {
  const requested: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    requested.push(path);
    if (init?.method === "POST") {
      const handled = post(path, JSON.parse(String(init.body)));
      if (handled) return handled;
      throw new Error(`Unexpected request: POST ${path}`);
    }
    if (path === "/api/production/qc/board") return json(board(data));
    if (path.startsWith("/api/production/qc/tasks/")) return json({ task: taskRef, etk: { item_index: "КБ1", product_name: "", revision: 3, current_revision: 3 },
      control: "", handed_at: null, items_mode: false, norm: null, vswr: null, items: [], without_numbers: 0, measurements: [] });
    if (path === "/api/production/tasks") return json({ tasks: [branched], next_cursor: null });
    if (path === "/api/production/operators") return json({ operators: [{ id: "10000000-0000-0000-0000-000000000002", name: "Оператор", site: "ЦАР" }] });
    if (path === "/api/production/boxes") return json({ boxes: data.boxes ?? [] });
    if (path === "/api/production/instruments/next-number") return json({ inventory_number: "СИ.004" });
    if (path === "/api/production/instruments") return json({ instruments: data.instruments ?? [] });
    if (path === "/api/production/qc/rejections") return json({ rejections: data.rejections ?? [] });
    if (path === "/api/production/defects") return json({ defects: data.defects ?? [] });
    if (path === "/api/production/vswr/tasks") return json({ tasks: data.vswrTasks ?? [] });
    if (path.startsWith("/api/production/qc/plan/")) return data.plan instanceof Response ? data.plan.clone() : json(data.plan ?? emptyPlan);
    const handled = data.get?.(path);
    if (handled) return handled;
    throw new Error(`Unexpected request: ${path}`);
  });
  return requested;
}

beforeEach(() => { window.history.replaceState({}, "", "/?section=quality"); localStorage.clear(); });
afterEach(() => { vi.restoreAllMocks(); });

/** Решение по коробке партией: строка проекта на доске → рабочее место проекта → строка коробки → решение справа. */
async function openBox(number: string) {
  fireEvent.click(await screen.findByRole("row", { name: "591K.3" }));
  const project = await screen.findByRole("dialog", { name: "ОТК · проект 591K.3" });
  const row = (await within(project).findByText(number)).closest("tr") as HTMLElement;
  fireEvent.click(row);
  return within(project).findByRole("form", { name: `Коробка ${number}` });
}
function decide(dialog: HTMLElement, accepted: string, rejected: string) {
  const number = within(dialog).getByLabelText(/^Годные ОТК/).getAttribute("aria-label")!.replace("Годные ОТК ", "");
  fireEvent.change(within(dialog).getByLabelText(`Годные ОТК ${number}`), { target: { value: accepted } });
  fireEvent.change(within(dialog).getByLabelText(`Брак ОТК ${number}`), { target: { value: rejected } });
}

it("gives the QC actions only with edit on «ОТК»: a view grant on it shows no queue and no registry", async () => {
  const requested = qualityFetch({ boxes: [box("000003-4", 3, assembly)], instruments: [micrometer] });
  render(<QualityPage principal={as("foreman", { quality: "view", production: "view" })} />);

  expect(await screen.findByText("ОТК открыт вам только на просмотр.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Принять/ })).not.toBeInTheDocument();
  expect(screen.queryByRole("region", { name: "Ждут ОТК" })).not.toBeInTheDocument();
  expect(requested).not.toContain("/api/production/qc/board");
  expect(requested).not.toContain("/api/production/instruments");
});

it("gives the QC actions by edit on «ОТК» whatever the level is called", async () => {
  qualityFetch({ boxes: [box("000003-4", 3, assembly)] });
  render(<QualityPage principal={as("operator", { quality: "edit", production: "view" })} />);
  await openBox("000003-4");
  expect(screen.getByRole("button", { name: "Принять … шт" })).toBeInTheDocument();
});

// «Методики» внутри ОТК (владелец 02.12.2026): СТО ФРАК-002 и ФРАК-001 рядом с доской; `&tab=methods` — сразу там.
it("opens the methodologies tab next to the board and keeps it in the address", async () => {
  qualityFetch();
  render(<QualityPage principal={qc} />);
  expect(await screen.findByText(/Сейчас проверять нечего/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("tab", { name: "Методики" }));
  expect(await screen.findByRole("tab", { name: /СТО ФРАК-002-2026/ })).toHaveAttribute("aria-selected", "true");
  expect(screen.getByRole("tab", { name: /СТО ФРАК-001-2026/ })).toBeInTheDocument();
  expect(screen.queryByText(/Сейчас проверять нечего/)).not.toBeInTheDocument();
  expect(window.location.search).toContain("tab=methods");
  fireEvent.click(screen.getByRole("tab", { name: "Доска" }));
  expect(await screen.findByText(/Сейчас проверять нечего/)).toBeInTheDocument();
  expect(window.location.search).not.toContain("tab=");
});

it("tells the QC inspector when no box waits for inspection", async () => {
  qualityFetch();
  render(<QualityPage principal={qc} />);
  expect(await screen.findByText(/Сейчас проверять нечего/)).toBeInTheDocument();
});

// Подтверждает только ОТК (13.10.2026): сданная монтажником коробка последней операции — сразу на доске.
const handed = (number: string, position: number, operationId: string) => ({
  ...box(number, position, operationId), status: "Закрыта оператором", confirmed_at: null, confirmed_by: null,
});

it("returns a handed box to its fitter from the OTK window with a reason", async () => {
  let returned: { path: string; body: unknown } | null = null;
  qualityFetch({ boxes: [handed("000003-4", 3, assembly)] }, (path, body) => {
    if (path.endsWith("/return")) { returned = { path, body }; return json({ box: { ...handed("000003-4", 3, assembly), status: "Возвращена" } }); }
    return null;
  });
  render(<QualityPage principal={qc} />);
  const dialog = await openBox("000003-4");

  fireEvent.click(within(dialog).getByRole("button", { name: "Вернуть монтажнику…" }));
  const send = within(dialog).getByRole("button", { name: "Вернуть монтажнику" });
  expect(send).toBeDisabled();
  fireEvent.change(within(dialog).getByLabelText("Причина возврата 000003-4"), { target: { value: " Пересчитать " } });
  fireEvent.click(send);

  await waitFor(() => expect(returned).toEqual({
    path: "/api/production/boxes/74000000-0000-0000-0000-000000000103/return", body: { version: 1, reason: "Пересчитать" },
  }));
  expect(await screen.findAllByText(/^Коробка 000003-4 (принята|возвращена)/)).not.toHaveLength(0);
});

// Коробка после доработки брака коробки (шаг T2): «вернуть» её сервер не даст — на том же месте «Отменить сдачу после
// доработки» с причиной, по версии коробки; изделия снова «На доработке».
it("offers to cancel the hand-in of a rework box where a handed box is returned", async () => {
  let cancelled: { path: string; body: unknown } | null = null;
  qualityFetch({ boxes: [{ ...handed("000003-4", 3, assembly), rework_of: ["Б-0047"] }] }, (path, body) => {
    if (path.endsWith("/cancel")) { cancelled = { path, body }; return json({ inspection_id: "r47", box_id: "b", serial_ids: [], pieces: 1, version: "v2" }); }
    return null;
  });
  render(<QualityPage principal={qc} />);
  const dialog = await openBox("000003-4");
  expect(within(dialog).queryByRole("button", { name: "Вернуть монтажнику…" })).toBeNull();
  fireEvent.click(within(dialog).getByRole("button", { name: "Отменить сдачу после доработки…" }));
  fireEvent.change(within(dialog).getByLabelText("Причина возврата 000003-4"), { target: { value: " Сдал не те штуки " } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Отменить сдачу после доработки" }));
  await waitFor(() => expect(cancelled).toEqual({
    path: "/api/production/qc/rework-boxes/74000000-0000-0000-0000-000000000103/cancel", body: { version: 1, reason: "Сдал не те штуки" },
  }));
});

it("shows what to check from the ETK with the methodology, the VSWR status and passports, and fills the planned instruments", async () => {
  qualityFetch({ boxes: [box("000003-4", 3, assembly)], instruments: [micrometer, vna], plan: richPlan });
  render(<QualityPage principal={admin} />);
  const dialog = await openBox("000003-4");

  // Текст ЭТК — ниже решения, свёрнут по видам проверки (макет 02): «Размеры · 1 пункт · Штангенциркуль».
  const dims = await within(dialog).findByRole("table", { name: "Проверки ОТК по ЭТК: Размеры" });
  const section = dims.closest("details")!;
  expect(section).not.toHaveAttribute("open");
  expect(within(section).getByText(/1 пункт · Штангенциркуль/)).toBeInTheDocument();
  expect(within(section).getByText("Методика: СТО ФРАК-001-2026, разд. 4.1")).toBeInTheDocument();
  expect(within(dims).getByText("1. Резка кабеля")).toBeInTheDocument();
  expect(within(dims).getByText("500 ± 5 мм")).toBeInTheDocument();
  expect(within(within(dialog).getByRole("table", { name: "Проверки ОТК по ЭТК: Прозвонка" })).getByText("Цепи и подключение экрана")).toBeInTheDocument();
  expect(within(dialog).getByText(/4 вида · 4 пункта/)).toBeInTheDocument();
  // Решение — над текстом ЭТК, «Брак» уже ноль.
  expect(within(dialog).getByLabelText("Брак ОТК 000003-4")).toHaveValue(0);
  expect(within(dialog).getByRole("group", { name: "Решение ОТК" }).compareDocumentPosition(dims) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(within(dialog).getByText("померено 12 из 20 · брак 1 · макс. КСВН 1,42 при норме ≤ 1,35")).toHaveClass("tone-danger");
  expect(await within(dialog).findByRole("button", { name: "№ 1" })).toHaveAttribute("title", "Паспорт изделия № 1");
  expect(within(dialog).getByRole("button", { name: "Убрать СИ-014 Микрометр МК-25" })).toBeInTheDocument();
  expect(within(dialog).getByText(/Нет действующего СИ в реестре: тестер цепей \(прозвонка\)/)).toBeInTheDocument();
  // Годные не подставлены: контролёр вводит оба числа.
  expect(within(dialog).getByLabelText("Годные ОТК 000003-4")).toHaveValue(null);
  expect(within(dialog).getByRole("button", { name: "Принять … шт" })).toBeDisabled();
});

it("accepts a box at QC against the registered instruments that are still valid", async () => {
  let payload: unknown;
  qualityFetch(
    { boxes: [box("000003-4", 3, assembly)], instruments: [micrometer, unverifiedInstrument, { ...micrometer, id: "accessory", name: "Переходник", kind: "Принадлежность", parent_id: micrometer.id }, { ...micrometer, id: "75000000-0000-0000-0000-000000000002", inventory_number: "СИ-015", name: "Штангенциркуль", status: "Не используется" }] },
    (path, body) => { if (path.endsWith("/qc")) { payload = body; return json({ box: box("000003-4", 3, assembly), inspection_id: "1", defect_number: null, serials: [] }); } return null; },
  );
  render(<QualityPage principal={qc} />);
  const dialog = await openBox("000003-4");

  const picker = await within(dialog).findByLabelText("Средства измерения 000003-4");
  expect(within(picker).getAllByRole("button")).toHaveLength(1);
  expect(within(picker).getByText("не выбраны")).toBeInTheDocument();
  fireEvent.click(within(picker).getByRole("button", { name: "+ СИ" }));
  const popup = screen.getByRole("dialog", { name: "Выбрать СИ · 000003-4" });
  expect(within(popup).getAllByRole("checkbox")).toHaveLength(1);
  const toggle = within(popup).getByRole("checkbox", { name: "СИ-014 Микрометр МК-25" });
  fireEvent.click(toggle);
  expect(within(picker).getByRole("button", { name: "Убрать СИ-014 Микрометр МК-25" })).toHaveAttribute("title", expect.stringContaining("поверка до 01.09.2027"));
  fireEvent.keyDown(toggle, { key: "Escape" });
  decide(dialog, "5", "0");
  fireEvent.click(within(dialog).getByRole("button", { name: "Принять 5 шт" }));

  await waitFor(() => expect(payload).toMatchObject({ version: 1, accepted: 5, rejected: 0, defect_character: "", instrument_ids: [micrometer.id] }));
  expect(await screen.findAllByText(/^Коробка 000003-4 (принята|возвращена)/)).not.toHaveLength(0);
});

it("removes a selected chip and restores the empty selection with focus on the add button", async () => {
  localStorage.setItem("erp-quality-last-instruments", JSON.stringify([micrometer.id]));
  qualityFetch({ boxes: [box("000003-4", 3, assembly)], instruments: [micrometer] });
  render(<QualityPage principal={qc} />);
  await openBox("000003-4");
  fireEvent.click(await screen.findByRole("button", { name: "Убрать СИ-014 Микрометр МК-25" }));
  expect(screen.queryByRole("button", { name: /^Убрать/ })).not.toBeInTheDocument();
  expect(screen.getByText("не выбраны")).toBeInTheDocument();
  const add = screen.getByRole("button", { name: "+ СИ" });
  expect(add).toHaveFocus();
  fireEvent.click(add);
  expect(within(screen.getByRole("dialog", { name: /Выбрать СИ/ })).getByRole("checkbox")).not.toBeChecked();
  expect(screen.queryByRole("searchbox", { name: "Найти СИ" })).not.toBeInTheDocument();
});

it("searches more than eight active instruments, preserves selection across searches and returns focus on Escape", async () => {
  const instruments = Array.from({ length: 9 }, (_, index) => ({ ...micrometer, id: `si-${index}`, inventory_number: `СИ.${index + 1}`, name: `Микрометр ${index + 1} · полное наименование` }));
  qualityFetch({ boxes: [box("000003-4", 3, assembly)], instruments });
  render(<QualityPage principal={qc} />);
  await openBox("000003-4");
  const add = await screen.findByRole("button", { name: "+ СИ" });
  fireEvent.click(add);
  const search = screen.getByRole("searchbox", { name: "Найти СИ" });
  expect(search).toHaveFocus();
  expect(add).toHaveAttribute("aria-expanded", "true");
  expect(within(screen.getByRole("dialog", { name: /Выбрать СИ/ })).getAllByRole("checkbox")).toHaveLength(9);
  fireEvent.change(search, { target: { value: "микрометр 9" } });
  expect(within(screen.getByRole("dialog", { name: /Выбрать СИ/ })).getAllByRole("checkbox")).toHaveLength(1);
  fireEvent.click(within(screen.getByRole("dialog", { name: /Выбрать СИ/ })).getByRole("checkbox"));
  expect(screen.getByRole("button", { name: "Убрать СИ.9 Микрометр 9 · полное наименование" })).toHaveTextContent("СИ.9 Микрометр 9×");
  fireEvent.change(search, { target: { value: "СИ.1" } });
  fireEvent.click(within(screen.getByRole("dialog", { name: /Выбрать СИ/ })).getByRole("checkbox"));
  fireEvent.change(search, { target: { value: "нет такого прибора" } });
  expect(screen.getByText("СИ не найдены")).toBeInTheDocument();
  fireEvent.keyDown(search, { key: "Escape" });
  expect(screen.queryByRole("dialog", { name: /Выбрать СИ/ })).not.toBeInTheDocument();
  expect(add).toHaveFocus();
  expect(add).toHaveAttribute("aria-expanded", "false");
  expect(screen.getAllByRole("button", { name: /^Убрать/ })).toHaveLength(2);
  fireEvent.click(add);
  expect(screen.getByRole("searchbox", { name: "Найти СИ" })).toHaveValue("");
  expect(screen.getByRole("checkbox", { name: "СИ.9 Микрометр 9 · полное наименование" })).toBeChecked();
  fireEvent.click(screen.getByRole("button", { name: "Закрыть выбор СИ" }));
  expect(add).toHaveFocus();
});

it("dismisses the instrument popup on outside pointer or focus and offers an honest empty list", async () => {
  qualityFetch({ boxes: [box("000003-4", 3, assembly)] });
  render(<QualityPage principal={qc} />);
  await openBox("000003-4");
  const add = await screen.findByRole("button", { name: "+ СИ" });
  fireEvent.click(add);
  expect(screen.getByText("Нет действующих СИ")).toBeInTheDocument();
  fireEvent.pointerDown(document.body);
  expect(screen.queryByRole("dialog", { name: /Выбрать СИ/ })).not.toBeInTheDocument();
  fireEvent.click(add);
  fireEvent.focusIn(screen.getByLabelText("Годные ОТК 000003-4"));
  expect(screen.queryByRole("dialog", { name: /Выбрать СИ/ })).not.toBeInTheDocument();
});

it("shows the load failure instead of a blank section", async () => {
  vi.spyOn(globalThis, "fetch").mockRejectedValue(new Error("Нет связи с ERP"));
  render(<QualityPage principal={qc} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Нет связи с ERP");
});

it("validates quantities, takes the reject reason from the STO list and sends its details", async () => {
  let payload: unknown;
  qualityFetch({ boxes: [box("000003-4", 3, assembly)], plan: richPlan }, (path, body) => {
    if (!path.endsWith("/qc")) return null;
    payload = body; return json({ box: box("000003-4", 3, assembly) });
  });
  render(<QualityPage principal={qc} />);
  const dialog = await openBox("000003-4");
  await within(dialog).findByRole("table", { name: "Проверки ОТК по ЭТК: Размеры" });
  decide(dialog, "", "1");
  expect(within(dialog).getByRole("button", { name: "Принять … шт" })).toBeDisabled();
  expect(within(dialog).getByText(/Введите число годных/)).toBeInTheDocument();
  decide(dialog, "3", "1");
  expect(within(dialog).getByText(/Годные и брак вместе — 5 шт, сейчас 4/)).toBeInTheDocument();
  expect(within(dialog).getByText("не распределено 1 шт")).toBeInTheDocument();
  decide(dialog, "4", "1");
  const reason = within(dialog).getByLabelText(/Причина брака \(СТО ФРАК-001-2026, СТО ФРАК-003-2026\)/);
  expect(within(reason).getByRole("group", { name: "СТО ФРАК-003-2026, раздел 5.8" })).toBeInTheDocument();
  fireEvent.change(reason, { target: { value: "5.8.1" } });
  // Выбранная причина видна целиком над списком (на планшете название в самом списке обрезалось).
  expect(dialog.querySelector(".qc-reason-shown")).toHaveTextContent(/^5\.8\.1 КСВН вне нормы · /);
  // Обход 21.12 Q6: причина не пишет описание за контролёра — критерий СТО подсказкой, описание пустое и обязательное.
  expect(within(dialog).getByLabelText("Описание брака")).toHaveValue("");
  expect(within(dialog).getByLabelText("Описание брака")).toHaveAttribute("placeholder", "где и что именно");
  expect(within(dialog).getByText("Критерий СТО: КСВН сборки больше нормы КД")).toBeInTheDocument();
  expect(within(dialog).getByText(/Опишите брак/)).toBeInTheDocument();
  // Числа сошлись — кнопка их называет; недоступна, пока нет описания (его требует и сервер).
  expect(within(dialog).getByRole("button", { name: "Принять 4 шт · брак 1" })).toBeDisabled();
  fireEvent.change(within(dialog).getByLabelText("Описание брака"), { target: { value: "Изделие 0005: КСВН 1,42" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Принять 4 шт · брак 1" }));
  await waitFor(() => expect(payload).toMatchObject({ accepted: 4, rejected: 1, defect_character: "5.8.1 КСВН вне нормы", defect_description: "Изделие 0005: КСВН 1,42" }));
  expect(await screen.findAllByText(/^Коробка 000003-4 (принята|возвращена)/)).not.toHaveLength(0);
});

it("takes another reject reason by hand when the STO list has none", async () => {
  let payload: unknown;
  qualityFetch({ boxes: [box("000003-4", 3, assembly)] }, (path, body) => (path.endsWith("/qc") ? (payload = body, json({})) : null));
  render(<QualityPage principal={qc} />);
  const dialog = await openBox("000003-4");
  decide(dialog, "4", "1");
  fireEvent.change(within(dialog).getByLabelText(/Причина брака/), { target: { value: "other" } });
  fireEvent.change(within(dialog).getByLabelText("Характер брака"), { target: { value: "Обрыв" } });
  fireEvent.change(within(dialog).getByLabelText("Описание брака"), { target: { value: "Нет контакта" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Принять 4 шт · брак 1" }));
  await waitFor(() => expect(payload).toMatchObject({ accepted: 4, rejected: 1, defect_character: "Обрыв", defect_description: "Нет контакта" }));
});

it("remembers successfully accepted instruments and ignores inactive saved IDs", async () => {
  localStorage.setItem("erp-quality-last-instruments", JSON.stringify([micrometer.id, unverifiedInstrument.id]));
  qualityFetch({ boxes: [box("000003-4", 3, assembly)], instruments: [micrometer, unverifiedInstrument] }, (path) => path.endsWith("/qc") ? json({}) : null);
  render(<QualityPage principal={qc} />);
  const dialog = await openBox("000003-4");
  expect(await within(dialog).findByRole("button", { name: "Убрать СИ-014 Микрометр МК-25" })).toBeInTheDocument();
  decide(dialog, "5", "0");
  fireEvent.click(within(dialog).getByRole("button", { name: "Принять 5 шт" }));
  await waitFor(() => expect(JSON.parse(localStorage.getItem("erp-quality-last-instruments")!)).toEqual([micrometer.id]));
});

it("accepts a box when browser storage is unavailable", async () => {
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("Storage disabled"); });
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("Storage disabled"); });
  let payload: unknown;
  qualityFetch({ boxes: [box("000003-4", 3, assembly)], instruments: [micrometer] }, (path, body) => {
    if (!path.endsWith("/qc")) return null;
    payload = body; return json({});
  });
  render(<QualityPage principal={qc} />);
  const dialog = await openBox("000003-4");
  fireEvent.click(await within(dialog).findByRole("button", { name: "+ СИ" }));
  fireEvent.click(screen.getByRole("checkbox", { name: "СИ-014 Микрометр МК-25" }));
  fireEvent.keyDown(document, { key: "Escape" });
  decide(dialog, "5", "0");
  fireEvent.click(within(dialog).getByRole("button", { name: "Принять 5 шт" }));
  await waitFor(() => expect(payload).toMatchObject({ accepted: 5, rejected: 0, instrument_ids: [micrometer.id] }));
  expect(await screen.findAllByText(/^Коробка 000003-4 (принята|возвращена)/)).not.toHaveLength(0);
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

it("keeps a failed rejection in the open OTK window", async () => {
  qualityFetch({ boxes: [box("000003-4", 3, assembly)] }, (path) => path.endsWith("/qc") ? new Response(JSON.stringify({ detail: "Коробка изменена" }), { status: 400 }) : null);
  render(<QualityPage principal={qc} />);
  const dialog = await openBox("000003-4");
  decide(dialog, "4", "1");
  fireEvent.change(within(dialog).getByLabelText(/Причина брака/), { target: { value: "other" } });
  fireEvent.change(within(dialog).getByLabelText("Характер брака"), { target: { value: "Обрыв" } });
  fireEvent.change(within(dialog).getByLabelText("Описание брака"), { target: { value: "Нет контакта" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Принять 4 шт · брак 1" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("Коробка изменена");
  expect(dialog).toBeInTheDocument();
});

it("says so when the checks cannot be loaded, and still lets the inspector decide", async () => {
  qualityFetch({ boxes: [box("000003-4", 3, assembly)], plan: new Response(JSON.stringify({ detail: "ЭТК недоступна" }), { status: 500 }) });
  render(<QualityPage principal={qc} />);
  const dialog = await openBox("000003-4");
  expect(await within(dialog).findByText(/ЭТК недоступна — проверьте по ЭТК задания/)).toBeInTheDocument();
  decide(dialog, "5", "0");
  expect(within(dialog).getByRole("button", { name: "Принять 5 шт" })).toBeEnabled();
});

// Макет 02 (обход 09.12.2026): «Брак» стоит нулём, годные вводит контролёр (владелец 19.11), кнопка «Принять 5 шт»;
// после приёмки окно проекта пишет итог зелёной строкой.
it("accepts a box with only the good count typed and reports the result in the project window", async () => {
  let payload: unknown;
  qualityFetch({ boxes: [box("000003-4", 3, assembly)] }, (path, body) => (path.endsWith("/qc") ? (payload = body, json({})) : null));
  render(<QualityPage principal={qc} />);
  const dialog = await openBox("000003-4");
  expect(within(dialog).getByLabelText("Годные ОТК 000003-4")).toHaveFocus();
  expect(within(dialog).getByText("Введите число годных")).toHaveClass("muted");
  fireEvent.change(within(dialog).getByLabelText("Годные ОТК 000003-4"), { target: { value: "5" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Принять 5 шт" }));
  await waitFor(() => expect(payload).toMatchObject({ accepted: 5, rejected: 0 }));
  const project = screen.getByRole("dialog", { name: "ОТК · проект 591K.3" });
  expect((await within(project).findAllByText("Коробка 000003-4 принята: 5 шт"))[0]).toHaveClass("success-banner");
});

it("drops the result line of the accepted box when the next box is opened", async () => {
  qualityFetch({ boxes: [box("000003-4", 3, assembly), box("000004-2", 4, assembly)] }, (path) => (path.endsWith("/qc") ? json({ warnings: ["Паспорт в очереди печати"] }) : null));
  render(<QualityPage principal={qc} />);
  const dialog = await openBox("000003-4");
  fireEvent.change(within(dialog).getByLabelText("Годные ОТК 000003-4"), { target: { value: "5" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Принять 5 шт" }));
  const project = screen.getByRole("dialog", { name: "ОТК · проект 591K.3" });
  expect((await within(project).findAllByText(/^Коробка 000003-4 принята: 5 шт/))[0]).toHaveTextContent("Паспорт в очереди печати");
  fireEvent.click((await within(project).findByText("000004-2")).closest("tr") as HTMLElement);
  await within(project).findByRole("form", { name: "Коробка 000004-2" });
  expect(screen.queryByText(/^Коробка 000003-4 принята/)).not.toBeInTheDocument();
});

// Ревью #1324: отказ сервера по коробке А не стоит над кнопками коробки Б.
it("drops the refusal of one box when the inspector picks another", async () => {
  qualityFetch({ boxes: [box("000003-4", 3, assembly), box("000004-2", 4, assembly)] },
    (path) => (path.endsWith("/qc") ? new Response(JSON.stringify({ detail: "Коробка 000003-4: КСВН не измерен" }), { status: 409 }) : null));
  render(<QualityPage principal={qc} />);
  const dialog = await openBox("000003-4");
  decide(dialog, "5", "0");
  fireEvent.click(within(dialog).getByRole("button", { name: "Принять 5 шт" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("КСВН не измерен");
  const project = screen.getByRole("dialog", { name: "ОТК · проект 591K.3" });
  fireEvent.click((await within(project).findByText("000004-2")).closest("tr") as HTMLElement);
  const other = await within(project).findByRole("form", { name: "Коробка 000004-2" });
  expect(within(other).queryByRole("alert")).not.toBeInTheDocument();
});

it("keeps a server refusal of the box acceptance in words above the action row", async () => {
  qualityFetch({ boxes: [box("000003-4", 3, assembly)] }, (path) => path.endsWith("/qc")
    ? new Response(JSON.stringify({ detail: "Изделие FRX.591К.3.КБ1.2: КСВН не измерен — коробку принять нельзя" }), { status: 409 }) : null);
  render(<QualityPage principal={qc} />);
  const dialog = await openBox("000003-4");
  decide(dialog, "5", "0");
  fireEvent.click(within(dialog).getByRole("button", { name: "Принять 5 шт" }));
  const alert = await within(dialog).findByRole("alert");
  expect(alert).toHaveTextContent("КСВН не измерен — коробку принять нельзя");
  expect(alert.nextElementSibling).toHaveClass("qcw-foot");
});

it("names an ETK operation in Russian without its operation code", () => {
  expect(operationName("1. CUT_WIRE+1crimp | Автомат резка + опрессовка")).toBe("1. Автомат резка + опрессовка");
  expect(operationName("2. Пайка центрального контакта")).toBe("2. Пайка центрального контакта");
  expect(operationName("")).toBe("");
});


it("lets the master decide a QC box reject and a shop defect from the «Брак и доработка» table", async () => {
  const posted: Array<{ path: string; body: unknown }> = [];
  const requested = qualityFetch({ rejections: [rejection], defects: [defect] }, (path, body) => {
    posted.push({ path, body });
    return json({ decision: {} });
  });
  render(<QualityPage principal={master} />);

  fireEvent.click(await screen.findByRole("tab", { name: /Брак и доработка/ }));
  const column = screen.getByRole("table", { name: "Брак и доработка" });
  expect(requested).not.toContain("/api/production/instruments");
  fireEvent.click(within(within(column).getByRole("row", { name: /^Брак Б-000001-7/ })).getByRole("button", { name: "Решение…" }));
  let dialog = await screen.findByRole("dialog", { name: "Решение по браку Б-000001-7" });
  // Брак коробки без кода СТО: «как есть» нельзя (класс не определён) — вариант недоступен и сказано почему; у брака
  // штуками — свои подсказки.
  expect(within(dialog).getByRole("radio", { name: /Использовать как есть/ })).toBeDisabled();
  expect(within(dialog).getByText("Нельзя: нет кода дефекта СТО")).toHaveClass("tone-danger");
  expect(within(dialog).getByText(/штуки списаны и выбывают из тиража КБ/)).toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole("radio", { name: /Доработка/ }));
  fireEvent.change(within(dialog).getByLabelText("Акт для Б-000001-7"), { target: { value: "Акт НС-12" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Принять решение" }));
  await waitFor(() => expect(posted).toContainEqual({
    path: "/api/production/qc/rejections/73000000-0000-0000-0000-000000000001/decide",
    body: { disposition: "Доработка", act_reference: "Акт НС-12" },
  }));
  // Строка уходит из списка — итог словами (обход 21.12 Q5).
  expect(await screen.findByText("Решение по Б-000001-7 записано: Доработка")).toBeInTheDocument();

  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  fireEvent.click(within(within(column).getByRole("row", { name: /^Брак Б-000009-1/ })).getByRole("button", { name: "Решение…" }));
  dialog = await screen.findByRole("dialog", { name: "Решение по браку Б-000009-1" });
  expect(within(dialog).getByRole("button", { name: "Принять решение" })).toBeDisabled();
  fireEvent.click(within(dialog).getByRole("radio", { name: /Списание/ }));
  fireEvent.change(within(dialog).getByLabelText("Акт для Б-000009-1"), { target: { value: "Акт Б-9" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Принять решение" }));
  await waitFor(() => expect(posted).toContainEqual({
    path: "/api/production/defects/76000000-0000-0000-0000-000000000001/decide",
    body: { version: 1, disposition: "Списание", act_reference: "Акт Б-9" },
  }));
});

it("gives the inspector no reject decisions and the master no item actions", async () => {
  qualityFetch({ rejections: [rejection], boxes: [box("000003-4", 3, assembly)] });
  render(<QualityPage principal={qc} />);
  expect(await screen.findByRole("row", { name: "591K.3" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("tab", { name: /Брак и доработка/ }));
  expect(screen.getByRole("row", { name: /^Брак Б-000001-7/ })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Решение…" })).not.toBeInTheDocument();
  expect(screen.getByLabelText("Скан или номер изделия или коробки")).toBeInTheDocument();
});

it("opens the board for the old VSWR tab link with the not-yet-handed КСВН tasks switched on", async () => {
  window.history.replaceState({}, "", "/?section=quality&tab=vswr");
  qualityFetch({ boxes: [box("000003-4", 3, assembly)] });
  render(<QualityPage principal={qc} />);
  expect(await screen.findByLabelText("Показать задания КСВН, ещё не сданные в ОТК")).toBeChecked();
});

it("opens the project card from the ?project= link", async () => {
  window.history.replaceState({}, "", "/?section=quality&project=591K.3");
  qualityFetch({ boxes: [box("000003-4", 3, assembly)] });
  render(<QualityPage principal={qc} />);
  expect(await screen.findByRole("dialog", { name: "ОТК · проект 591K.3" })).toBeInTheDocument();
});

// «Паспорта» переехали из «Ресурсного планирования» (владелец 07.12.2026): третья вкладка ОТК, `&tab=passports`.
it("opens the passports tab by click and from the address, and keeps it in the address", async () => {
  qualityFetch({ get: (path) => path === "/api/production/passports" ? json({ projects: [] }) : null });
  const first = render(<QualityPage principal={qc} />);
  expect(await screen.findByText(/Сейчас проверять нечего/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("tab", { name: "Паспорта" }));
  expect(await screen.findByText(/Паспортов пока нет/)).toBeInTheDocument();
  expect(screen.getByRole("tab", { name: "Паспорта" })).toHaveAttribute("aria-selected", "true");
  expect(window.location.search).toContain("tab=passports");
  fireEvent.click(screen.getByRole("tab", { name: "Доска" }));
  expect(await screen.findByText(/Сейчас проверять нечего/)).toBeInTheDocument();
  expect(window.location.search).not.toContain("tab=");
  first.unmount();
  window.history.replaceState({}, "", "/?section=quality&tab=passports");
  render(<QualityPage principal={qc} />);
  expect(await screen.findByText(/Паспортов пока нет/)).toBeInTheDocument();
  expect(screen.getByRole("tab", { name: "Паспорта" })).toHaveAttribute("aria-selected", "true");
});

// Владелец: нет паспорта без годного действующего замера. Изделия 1 и 2 мерили до доработки и сдали снова в коробку R,
// 3 мерено заново, но ОТК ещё не приняло, 4 принято — паспорт только у него.
it("offers passports only where the server issues them: not on a measurement made before the rework, not before acceptance", async () => {
  const unit = (position: number, extra: object = {}) => ({ position, serial_number: `ПЗ-1-${position}`, verdict: "pass" as const, verdict_name: "Годно", max_vswr: 1.2, instrument_id: "vna", ...extra });
  const gap = "нужен новый замер после доработки";
  const requested = qualityFetch({ boxes: [{ ...handed("000003-4", 3, assembly), rework_of: ["Б-0047"] }], instruments: [vna],
    plan: { ...richPlan, vswr: { ...richPlan.vswr!, total: 2, measured: 0, failed: 0, max_vswr: null, units: [unit(1, { vswr_gap: gap, passport_available: false }), unit(2, { vswr_gap: gap, passport_available: true }),
      unit(3, { passport_available: false }), unit(4, { passport_available: true }), unit(5)] } } });   // 5 — ответ без ключа
  render(<QualityPage principal={admin} />);
  const dialog = await openBox("000003-4");
  expect(await within(dialog).findByRole("button", { name: "№ 4" })).toBeInTheDocument();
  expect(within(dialog).getByText(/померено 0 из 2/)).toBeInTheDocument();
  for (const name of ["№ 1", "№ 2", "№ 3", "№ 5"]) expect(within(dialog).queryByRole("button", { name })).toBeNull();
  expect(requested.some((path) => path.includes("/qc/tasks/"))).toBe(false);   // хватает ответа плана
});

it("says that a linked project has nothing in ОТК and leads to the registry", async () => {
  window.history.replaceState({}, "", `/?section=quality&project=${encodeURIComponent("614К.1")}`);
  qualityFetch({ boxes: [box("000003-4", 3, assembly)] });
  render(<QualityPage principal={qc} />);
  expect(await screen.findByText(/614К\.1: в ОТК дел нет/)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Реестр изделий" })).toHaveAttribute("href", `/?section=registry&project=${encodeURIComponent("614К.1")}`);
  fireEvent.click(screen.getByRole("button", { name: "Убрать сообщение" }));
  expect(screen.queryByText(/в ОТК дел нет/)).not.toBeInTheDocument();
});

it("opens the box back from rework with its defect, by the number alone from an old answer", async () => {
  const back = { ...handed("000003-4", 3, assembly), rework_of: ["Б-0047"] };
  qualityFetch({ boxes: [{ ...back, rework_defects: [{ number: "Б-0047", character: "4.2.3 Обрыв жилы", description: "у разъёма X2" }] }] });
  const view = render(<QualityPage principal={qc} />);
  expect(within(await openBox("000003-4")).getByRole("note")).toHaveTextContent("После доработкиБ-0047 4.2.3 Обрыв жилы — у разъёма X2");
  view.unmount();
  vi.restoreAllMocks();
  qualityFetch({ boxes: [back] });
  render(<QualityPage principal={qc} />);
  expect(within(await openBox("000003-4")).getByRole("note")).toHaveTextContent(/^После доработкиБ-0047$/);
});

it("names a box with no good pieces as rejected, with the defect number", () => {
  const named = { code: "614К.1·КБ2·26.12·С01·3", number: "000001-8" };
  expect(boxAcceptedText(named, 0, 1, "Б-000002-7")).toBe("Коробка 614К.1·КБ2·26.12·С01·3 забракована: 1 шт, Б-000002-7");
  expect(boxAcceptedText(named, 3, 1, "Б-000002-7")).toBe("Коробка 614К.1·КБ2·26.12·С01·3 принята: 3 шт, брак 1 шт, Б-000002-7");
  expect(boxAcceptedText(named, 0, 1)).toBe("Коробка 614К.1·КБ2·26.12·С01·3 забракована: 1 шт");
  expect(boxAcceptedText(named, 50, 0)).toBe("Коробка 614К.1·КБ2·26.12·С01·3 принята: 50 шт");
});

// Одно окно изделия на все входы (27.12.2026): строка «Брак и доработка», карточка задания, ссылка — и правая часть окна проекта.
it("opens one and the same item view from the board, the task card, the link and the project window", async () => {
  const task = { id: "t9", number: "ПЗ-0009", project: "591К.3", item: "591К.3.КБ1", name: "Сборка SMA", quantity: 1 };
  const counts = { items: 1, idle: 0, waiting: 0, rework: 0, rejected: 1, accepted: 0, scrapped: 0 };
  const item = { serial_id: "s1", position: 1, serial_number: "ПЗ-0009-0001", factory_number: "FRX.591К.3.КБ1.1", short: ".КБ1.1", state: "rejected", state_name: "Брак — решение", attempt: 1, version: 0,
    review_version: 1, reason: "", defect_number: "Б-000004-2", defect_character: "", defect_description: "", defects: [{ code: null, name: "Царапина", class: null, location: "гайка" }],
    decided_at: "2026-12-26T20:54:00+01:00", inspector: "Лебедева О.", disposition: null, act_reference: "", disposed_by: "", disposed_at: null };
  const other = { ...item, serial_id: "s2", position: 2, factory_number: "FRX.591К.3.КБ1.2", short: ".КБ1.2", defect_number: "Б-000005-9" };
  const etk = { item_index: "КБ1", product_name: "", revision: 1, current_revision: 1 };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/production/qc/board") return json({ workshop_defects: 0, expired_instruments: 0, accepted_days: 30, today: { checked: 0, rejected: 0 }, batch_history: [],
      groups: [{ key: "t9:rejected", column: "rejected", kind: "items", task, control: "", handed_at: null, vswr: null, items: [item] }],
      projects: [{ key: normalizeProjectNumber(task.project), project: task.project, customer: "", deadline: "2027-01-07", last_handed_at: null, active: true, counts,
        kbs: [{ task_id: "t9", task_number: task.number, kb: "КБ1", item: task.item, name: task.name, quantity: 1, handed_at: null, control: "", escalated: false, vswr_mode: "none", vswr_norm: null, batch: false,
          counts, last_accepted_at: null, done: false }] }] });
    if (path.startsWith("/api/production/qc/items/")) return json({ item: { ...(path.endsWith("/s2") ? other : item), task, etk, handed_at: null, status: "Брак", can_check: false, blocked: "", state_label: "Брак" }, checks: [], vswr: null, measurements: [],
      attempts: [], instruments: [], defects: [], sto: { designation: "СТО ФРАК-001-2026", revision: "3", title: "" }, machine: { vna: false, analyser_id: null, link: "" } });
    if (path === "/api/production/qc/tasks/t9") return json({ task, etk, control: "", handed_at: null, items_mode: true, norm: null, vswr: null, items: [item, other].map((one) => ({ ...one, in_qc: true, in_sample: false, vswr: null })),
      without_numbers: 0, measurements: [] });
    if (path === "/api/production/qc/rejections") return json({ rejections: [] });
    if (path === "/api/production/instruments") return json({ instruments: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  const why = (scope: HTMLElement) => within(scope).findByLabelText("Брак изделия");
  const WHY = "Б-000004-2 Царапина — гайкаЛебедева О. · 26.12 20:54";
  const itemWindow = () => screen.findByRole("dialog", { name: "ОТК · FRX.591К.3.КБ1.1" });

  render(<QualityPage principal={{ ...qc, permissions: { ...qc.permissions, production: "edit" } }} />);
  fireEvent.click(await screen.findByRole("tab", { name: /Брак и доработка/ }));
  fireEvent.click(await screen.findByRole("row", { name: "Брак Б-000004-2 · Брак — решение" }));
  let shown = await itemWindow();
  expect(await why(shown)).toHaveTextContent(WHY);
  expect(shown).toHaveTextContent("Срок отгрузки 07.01");
  // Из окна изделия — в окно его проекта: то же изделие правой частью.
  fireEvent.click(within(shown).getByRole("button", { name: "591К.3" }));
  const project = await screen.findByRole("dialog", { name: "ОТК · проект 591К.3" });
  expect(await why(project)).toHaveTextContent(WHY);
  expect(screen.queryByRole("dialog", { name: "ОТК · FRX.591К.3.КБ1.1" })).toBeNull();
  // Контролёр взял в окне проекта другое изделие — дальше «Проект» обязан вернуть к тому, из чьего окна нажат.
  fireEvent.click(within(project).getByRole("row", { name: /КБ1\.2/ }));
  await waitFor(() => expect(project).toHaveTextContent("Б-000005-9"));
  // Из карточки задания — тем же окном на её месте.
  fireEvent.click(within(project).getByRole("button", { name: "Карточка задания КБ1" }));
  fireEvent.click(await screen.findByRole("button", { name: "FRX.591К.3.КБ1.1 — брак" }));
  shown = await itemWindow();
  expect(await why(shown)).toHaveTextContent(WHY);
  fireEvent.click(within(shown).getByRole("button", { name: "591К.3" }));
  const again = await screen.findByRole("dialog", { name: "ОТК · проект 591К.3" });
  expect(within(again).getByRole("row", { name: /КБ1\.1/ })).toHaveAttribute("aria-selected", "true");
  expect(await why(again)).toHaveTextContent(WHY);
  expect(again).not.toHaveTextContent("Б-000005-9");
  cleanup();
  window.history.replaceState({}, "", "/?section=quality&item=s1");
  render(<QualityPage principal={qc} />);
  expect(await why(await itemWindow())).toHaveTextContent(WHY);
});
