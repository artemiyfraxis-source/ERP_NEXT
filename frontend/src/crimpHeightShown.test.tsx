import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { AutoplanContext, AutoplanPreview, Principal, ProjectTechcard } from "./api";
import { AutoplanPanel } from "./AutoplanPanel";
import type { MachineQueueRow } from "./machineQueueApi";
import type { Ob099MachineCard, UnitSetup } from "./machinesApi";
import { Ob099CardView } from "./Ob099Card";
import { EtkSheet } from "./ProjectEtk";

/* Высота не из таблицы производителя на трёх экранах, где её текст собирают вдали от листа ЭТК (координатор 26.12.2026): наладка в автоплане, подсказка карточки пресса, строка журнала ревизий.
   Случай — из ревью: два провода 0,5 мм² в контакте 1062-20-0222. Строки плана и журнала — слово в слово те, что пишет сервер (`backend/tests/workflows/test_crimp_height_shown.py`). */

const MARK = "(по сумме сечений 1 мм² — подтвердить на пробных образцах)";
const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
const serve = (answer: (url: string) => unknown) => vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => json(answer(decodeURIComponent(String(input)))));
afterEach(() => vi.restoreAllMocks());

it("автоплан: наладка называет высоту вместе с пометкой", async () => {
  const label = `Опрессовка терминалов: терминал 1062-20-0222, аппликатор A12, высота обжима 1,22 - 1,30 мм ${MARK}`;
  const operator = "10000000-0000-0000-0000-00000000000a";
  const context = { period: { start: "2026-12-28T09:00:00+01:00", last_day: "2026-12-30", auto: true }, max_days: 56, new: [], projects: [{ project: "999К.1", deadline: "2026-12-30", tasks: 1, new: 0 }],
    tasks: [{ id: "t1", number: "РЗ-0001", project: "999К.1", item: "КБ1", name: "Жгут", deadline: "2026-12-30" }], fitters: [{ id: operator, name: "Иванов И.", site: "ЦАР", free_seconds: 36_000 }] } as unknown as AutoplanContext;
  const plan = { period: context.period, scope: { tasks: 1, new: 0, fitters: 1 }, new_tasks: [], batches: [], unplaced: [], warnings: [], fingerprint: "f",
    stats: { changeovers: 1, changeovers_naive: 1, saved_seconds: 0 },
    proposals: [{ task_id: "t1", task_version: 1, task_number: "РЗ-0001", operation_id: "o1", position: 1, stage: "Опрессовка терминалов", code: "PRS", operator_id: operator, operator_name: "Иванов И.",
      start: "2026-12-28T09:00:00+01:00", finish: "2026-12-28T10:00:00+01:00", machine: "Пресс", setup_label: label, changeover_seconds: 0, setup_seconds: 600, batched: false, new: false }] } as unknown as AutoplanPreview;
  serve((url) => (url.endsWith("/context") ? context : url.endsWith("/preview") ? plan : { leftovers: [] }));
  render(<AutoplanPanel close={() => undefined} onApplied={() => undefined} />);
  fireEvent.click(await screen.findByRole("button", { name: /^Предложить план/ }));
  expect((await screen.findByText(/^Наладка: Опрессовка терминалов/)).textContent).toBe(`Наладка: ${label} — 1 операция из 1 ПЗ`);
  expect(screen.getByRole("checkbox", { name: `Наладка: ${label}` })).toBeInTheDocument();
});

it("пресс: «Выставьте …» в строке состояния карточки — вместе с пометкой", async () => {
  const note = MARK.slice(1, -1), crimp = { terminal: "1062-20-0222", wire: "НВ4 0,5", section: "2×0,5 мм² (20 AWG)", applicator: "A12", crimp_height: "1,22 - 1,30", crimp_height_note: note, pull_force: null };
  const row = { key: "t1:o1:1", task_id: "t1", operation_id: "o1", task_number: "РЗ-0001", project: "999К.1", item: "КБ1", pf: "", etk_position: 1, step: "Опрессовка", planned: "10", done: "0", left: "10", etk: [], warnings: [],
    job: null, planned_start: null, crimp: [crimp] } as MachineQueueRow;
  const etk = { card: { document: { operations: [{ position: 1, code: "PRS", fields: { crimpEnds: [{ ends: ["A"], art: crimp.terminal, wire: crimp.wire, section: crimp.section, applicator: "A12", crimpHeight: "1,22 - 1,30", crimpHeightNote: note }] } }] } } };
  const setup = { unit_id: "u99", inventory: "ОБ.099.1", name: "Пресс", model: "BZW-SF4040T", requires_setup: { code: "full", label: "полная" }, reason: "", configuration: null, references: [], online: true, history: [],
    parameters: [{ key: "crimp_height_mm", label: "Высота обжима жилы", unit: "мм", source: "контакт", source_field: "", register: "" }],
    open_tasks: [{ id: "s1", version: 1, status: "Назначена", operation: "Опрессовка", planned_start: null, planned_finish: null, mine: true, can_confirm: true, source: { task_id: "t1", operation_id: "o1", etk_position: 1 } }] } as unknown as UnitSetup;
  const card = { kind: "ob099_fins", equipment_id: "u99", inventory: "ОБ.099.1", name: "Пресс", pc: "ПК", ip: "192.0.2.10", service: "Агент ERP", service_version: "FINS/UDP", bridge_version: "1", link: { code: "ok", text: "На связи", tone: "ok" },
    reported_at: "2026-12-28T10:00:00+01:00", age_seconds: 2, error: "", today: { day: "2026-12-28", total: 0, ok: 0, ng: 0, ng_pct: 0, ng_reasons: [], last: null, alarms: [] },
    live: { state: { text: "Готов", tone: "ok" }, alarms: [], job: { product: "", wire: "A", terminal: crimp.terminal, applicator: "A12", equipment_no: "" }, tools: [], counters: { total_set: 0, batch_set: 0, total_done: 0, batch_done: 0 },
      crimp: { height_mm: 0.96, tolerance_mm: 0.05, height_min_mm: 0.5, height_max_mm: 4, cfm_on: true, work_mode: true } } } as unknown as Ob099MachineCard;
  serve((url) => (url.includes("/setup-model/") ? setup : url.includes("machine-queue") ? { equipment_id: "u99", inventory: "ОБ.099.1", version: "v1", rows: [row] } : url.endsWith("/etk") ? etk
    : url.includes("manual-jobs") ? { date_from: "", date_to: "", rows: [], can_edit: false } : card));
  render(<Ob099CardView card={card} canWrite header={{ title: "ОБ.099.1", close: () => undefined }} />);
  const strip = screen.getByRole("status", { name: "Состояние пресса" });
  await waitFor(() => expect(strip.textContent).toContain(`Выставьте 1,22–1,30 мм ${MARK} на пульте и нажмите`));
});

it("журнал ревизий: было и стало — с пометкой у той высоты, чья она", async () => {
  const diff = [{ operation_key: "PRS::A::A", label: "Операция 1 «Опрессовка терминалов (А)»", field: "Параметры операции: высота обжима", old: "0,92 - 1,00 мм", new: `1,22 - 1,30 мм ${MARK}` }];
  serve((url) => (url.includes("/revisions") ? { items: [{ id: "r2", revision: 2, reason: "Изменена карта", actor_name: "система", occurred_at: "2026-12-26T02:00:00", source: "auto", diff, document: {} }] } : { items: [] }));
  const card = { id: "t", version: 2, project: "999К.1", item_index: "КБ1", product_name: "Жгут", revision: 2, status: "Выдана", manual_operation_keys: [], review_note: null, document: { kit: { part_quantity: "10" }, operations: [
    { position: 1, code: "PRS", connector: "A", side: "A", type: "prsTerm", title: "Опрессовка", template_id: "prs", card: { name: "Опрессовка", safety: "", defects: "", steps: [], tooling: [] }, components: [], semis: [], result: [], time: [] }] } } as unknown as ProjectTechcard;
  render(<EtkSheet card={card} principal={{ user: { id: "u", email: "", name: "Технолог", department: "" }, roles: [], permissions: { techcards: "view" } } as unknown as Principal} onChange={() => undefined} />);
  fireEvent.click(await screen.findByRole("tab", { name: /^Журнал\s*1$/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Что изменилось" }));
  const changes = screen.getByRole("region", { name: "Что изменилось в ревизии 2" });
  expect(within(changes).getByText(`1,22 - 1,30 мм ${MARK}`)).toBeInTheDocument();
  expect(within(changes).getByText("0,92 - 1,00 мм")).toBeInTheDocument();
});
