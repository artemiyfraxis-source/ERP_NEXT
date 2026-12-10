import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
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
  references: [], open_tasks: [], history: [{ at: "2026-12-09T13:20:00+03:00", by: "Наладчик", operation: "", reason: "смена ножа", values: { length_mm: "4855" } }],
  online: false,
};
const CUT = { key: "c1", task_id: "t3", operation_id: "o3", task_number: "ПЗ-0003", project: "716К.1", item: "КБ1", group_number: null, wire: null,
  wire_name: "RTK 031", length_mm: "4855", planned: "12", done: "0", left: "12", strip_a: null, strip_a_mode: null, strip_b: null, strip_b_mode: null,
  laser_mark: null, marking_mode: null, operator_names: [], warnings: [], blocked: null, setup_change: false, setup_text: "" };
const DOCUMENT = { operations: [{ position: 1, code: "CUT_COAX+2strip", fields: { lengthKd: "4855мм", cutTolerance: "0…+5 мм" } }] };

type Post = { url: string; body: Record<string, unknown> };
function mock(posts: Post[], setup: UnitSetup = SETUP) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = decodeURIComponent(String(input));
    if (init?.method === "POST") { posts.push({ url, body: JSON.parse(String(init.body)) }); return json({ ok: true, version: 4, values: {} }); }
    if (url.includes("/setup-model/")) return json(setup);
    if (url.includes("/machine-queue")) return json({ equipment_id: "u94", inventory: "ОБ.094", version: "v", rows: [] });
    if (url.includes("/cutting-queue")) return json({ machine_id: null, version: "v", rows: [CUT] });
    if (url.includes("/etk")) return json({ card: { document: DOCUMENT }, revision: {}, focus: { position: 1, positions: [1], code: "CUT_COAX+2strip" }, serial: null });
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
  expect(screen.queryByRole("button", { name: "Записать наладку" })).toBeNull();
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
