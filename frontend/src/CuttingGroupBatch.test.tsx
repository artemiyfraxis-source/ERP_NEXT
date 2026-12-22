import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { CuttingGroupCard } from "./CuttingGroupCard";
import type { CuttingGroup, CuttingLine, CuttingMember } from "./cuttingGroups";

afterEach(() => vi.restoreAllMocks());
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

export const batchLine = (member: string, item: string, key: string, extra: Partial<CuttingLine> = {}): CuttingLine => ({
  member_id: member, task_id: `t-${member}`, task_number: `ПЗ-00${member.slice(1)}`, item, item_name: "Жгут сетевого питания", key, kind: "cut",
  setup_key: "s", setup_change: false, setup_text: "", art: "HB4 0,75", name: "белый", length_mm: 220,
  strip_a: { length_mm: 6, mode: "full" }, strip_b: { length_mm: 6, mode: "full" }, text: "", place: "", plan: 4, done: 0, left: 4, warnings: [], ...extra,
});
const lines = [
  batchLine("m1", "КБ4", "1:0", { setup_change: true, setup_text: "Заправьте HB4 0,75 белый · зачистка А 6 мм / Б 6 мм", done: 4, left: 0 }),
  batchLine("m2", "КБ9", "1:0", { done: 1, left: 3, warnings: ["нет в ЭТК: режим зачистки"] }),
  batchLine("m2", "КБ9", "2:0", { setup_change: true, setup_text: "Заправьте HB4 1,5 красный · зачистка А 4 мм / Б 6 мм", art: "HB4 1,5", name: "красный", length_mm: 360 }),
];
const member = (id: string, number: number): CuttingMember => ({
  id, task_id: `t-${id}`, operation_id: `o-${id}`, task_version: 1, task_number: `ПЗ-00${number}`, project: "663К.2", item: `КБ${number}`, name: "Жгут",
  position: number, assembly_quantity: 4, blank_quantity: "8", operation_quantity: "4", cables_per_assembly: 2, cut_length_mm: 220, labels: [],
  good: "0", defects: "0", membership_state: "active", state: "assigned", operator_ids: ["operator"], planned_start: null, planned_finish: null,
  norm_seconds: 0, boxes: [], etk_url: "", lines: lines.filter((item) => item.member_id === id), kb_done: id === "m1",
});
const group: CuttingGroup = {
  id: "g3", number: "РЗ-0021", version: 5, recipe_version: 3, recipe_key: "k", kind: "cut", project: "663К.2", site: "ЦАР", state: "open",
  membership_frozen: false, planned_start: "2026-12-08T08:00:00+01:00", planned_finish: "2026-12-08T16:00:00+01:00", norm_seconds: 0,
  rows: [member("m1", 4), member("m2", 9)], lines,
  machine: { model: "ОБ.019", label: "Резка и зачистка ОБ.019", unit_id: "u1", unit_label: "№ 3" },
  progress: { kb_done: 1, kb_total: 2, pieces_done: 5, pieces_total: 12 },
  session: { id: "s1", task_id: "t-m1", operation_id: "o-m1", operator_id: "operator", operator_name: "Макарова Полина", cutting_group_id: "g3",
    started_at: new Date().toISOString(), status: "В работе", pause_started_at: null, pause_seconds: 0 } as CuttingGroup["session"],
};

it("shows the КБ on every row, separators, header facts and progress", () => {
  render(<CuttingGroupCard group={group} readOnly={false} renderInstruction={() => null} performerId="operator" />);
  const table = screen.getByRole("table", { name: "Провода по КБ" });
  expect(within(table).getByRole("columnheader", { name: "КБ" })).toBeTruthy();
  expect(within(table).getAllByText("КБ9")).toHaveLength(2);
  expect(within(table).getByText(/Заправьте HB4 1,5 красный/)).toBeTruthy();
  expect(within(table).getByText("нет в ЭТК: режим зачистки")).toBeTruthy();
  expect(screen.getByText("1 из 2")).toBeTruthy();
  expect(screen.getByText("5 из 12")).toBeTruthy();
  expect(screen.getByText("Резка и зачистка ОБ.019 · № 3")).toBeTruthy();
  expect(screen.getByText("Макарова Полина")).toBeTruthy();
  expect(screen.getByText("ПЗ-004…ПЗ-009")).toBeTruthy();
});

it("«Отметить готовыми» sends the ticked line key and the left quantity with an Idempotency-Key; «Вернуть» sends a negative one", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ group }));
  render(<CuttingGroupCard group={group} readOnly={false} renderInstruction={() => null} performerId="operator" />);
  // Редизайн 10.12 (макет 07): галочка в строке и одна кнопка над таблицей вместо колонки «Готово».
  expect(screen.queryByRole("button", { name: /^Готово КБ/ })).toBeNull();
  fireEvent.click(screen.getByRole("checkbox", { name: "Выбрать КБ9 HB4 1,5 · красный" }));
  fireEvent.click(screen.getByRole("button", { name: "Отметить готовыми · 1" }));
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(1));
  const [url, init] = fetch.mock.calls[0];
  expect(String(url)).toContain("/cutting-groups/g3/line");
  expect(JSON.parse(String(init?.body))).toEqual({ version: 5, member_id: "m2", line_key: "2:0", quantity: 4 });
  expect(new Headers(init?.headers).get("Idempotency-Key")).toBeTruthy();
  // Готовые строки — под «Все».
  fireEvent.click(screen.getByRole("button", { name: "Все · 3" }));
  fireEvent.click(screen.getByRole("button", { name: "Вернуть КБ4 HB4 0,75 · белый" }));
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
  expect(JSON.parse(String(fetch.mock.calls[1][1]?.body))).toMatchObject({ member_id: "m1", line_key: "1:0", quantity: -4 });
});

it("takes a partial quantity from the input", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockResolvedValue(json({ group }));
  render(<CuttingGroupCard group={group} readOnly={false} renderInstruction={() => null} performerId="operator" />);
  fireEvent.change(screen.getByLabelText("Сделано КБ9 HB4 0,75 · белый"), { target: { value: "2" } });
  // Нажатие на строку ставит галочку.
  fireEvent.click(screen.getByLabelText("Сделано КБ9 HB4 0,75 · белый").closest("tr")!.querySelector("td.num")!);
  fireEvent.click(screen.getByRole("button", { name: "Отметить готовыми · 1" }));
  await waitFor(() => expect(fetch).toHaveBeenCalled());
  expect(JSON.parse(String(fetch.mock.calls[0][1]?.body))).toMatchObject({ line_key: "1:0", quantity: 2 });
});

it("is read-only for someone who does not hold the session", () => {
  render(<CuttingGroupCard group={group} readOnly={false} renderInstruction={() => null} performerId="other" />);
  expect(screen.getAllByRole("checkbox").every((box) => (box as HTMLInputElement).disabled)).toBe(true);
  expect(screen.getByRole("button", { name: "Отметить готовыми" })).toBeDisabled();
  expect(screen.getByText("Группу ведёт Макарова Полина", { selector: ".warning-inline" })).toBeTruthy();
});

it("«Выбрать все» and one «Отметить готовыми · 2» mark every open line, each with the group's fresh version", async () => {
  let version = 5;
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ group: { ...group, version: ++version } }));
  render(<CuttingGroupCard group={group} readOnly={false} renderInstruction={() => null} performerId="operator" />);
  fireEvent.click(screen.getByRole("button", { name: "Выбрать все" }));
  fireEvent.click(screen.getByRole("button", { name: "Отметить готовыми · 2" }));
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
  const bodies = fetch.mock.calls.map(([, init]) => JSON.parse(String(init?.body)));
  expect(bodies).toEqual([
    { version: 5, member_id: "m2", line_key: "1:0", quantity: 3 },
    { version: 6, member_id: "m2", line_key: "2:0", quantity: 4 },
  ]);
});

it("a one-КБ group shows the КБ once in the header, not in a column", () => {
  const one = { ...group, rows: [member("m2", 9)], lines: lines.filter((line) => line.member_id === "m2") };
  render(<CuttingGroupCard group={one} readOnly={false} renderInstruction={() => null} performerId="operator" />);
  const table = screen.getByRole("table", { name: "Провода по КБ" });
  expect(within(table).queryByRole("columnheader", { name: "КБ" })).toBeNull();
  expect(within(table).queryByText("КБ9")).toBeNull();
});

it("assign window sends the operator, the date and machine_id", async () => {
  const fresh = { ...group, session: null };
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => String(input).includes("assign-options")
    ? json({ operators: [{ id: "op1", name: "Макарова Полина" }], machines: [{ id: "mach1", label: "Резка и зачистка ОБ.019", model: "ОБ.019" }], default_machine_id: "mach1" })
    : json({ group: fresh }));
  render(<CuttingGroupCard group={fresh} readOnly={false} master renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Назначить…" }));
  const dialog = await screen.findByRole("dialog", { name: "Назначить группу" });
  await waitFor(() => expect(within(dialog).getByLabelText("Станок")).toHaveValue("mach1"));
  expect(within(dialog).getByLabelText("Оператор")).toHaveValue("");
  fireEvent.change(within(dialog).getByLabelText("Дата"), { target: { value: "2026-12-08" } });
  expect(within(dialog).getByRole("button", { name: "Назначить на 08.12" })).toBeDisabled();
  fireEvent.change(within(dialog).getByLabelText("Оператор"), { target: { value: "op1" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Назначить на 08.12" }));
  await waitFor(() => expect(fetch.mock.calls.some(([url]) => String(url).endsWith("/assign"))).toBe(true));
  const call = fetch.mock.calls.find(([url]) => String(url).endsWith("/assign"))!;
  expect(JSON.parse(String(call[1]?.body))).toMatchObject({ version: 5, operator_ids: ["op1"], machine_id: "mach1", requested_start: "2026-12-08T00:00:00+01:00" });
});

it.each([
  // Весной +01:00 ещё до перевода, осенью +02:00 — тоже до него; назавтра смещение уже другое.
  ["2027-03-28", "28.03", "2027-03-28T00:00:00+01:00"], ["2027-03-29", "29.03", "2027-03-29T00:00:00+02:00"],
  ["2027-10-31", "31.10", "2027-10-31T00:00:00+02:00"], ["2027-11-01", "01.11", "2027-11-01T00:00:00+01:00"],
])("assign window around a clock change: %s goes as the shop's midnight of that day", async (date, short, sent) => {
  const fresh = { ...group, session: null, machine: null };
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => String(input).includes("assign-options")
    ? json({ operators: [{ id: "op1", name: "Макарова Полина" }], machines: [], default_machine_id: null }) : json({ group: fresh }));
  render(<CuttingGroupCard group={fresh} readOnly={false} master renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Назначить…" }));
  const dialog = await screen.findByRole("dialog", { name: "Назначить группу" });
  await within(dialog).findByRole("option", { name: "Макарова Полина" });
  fireEvent.change(within(dialog).getByLabelText("Дата"), { target: { value: date } });
  fireEvent.change(within(dialog).getByLabelText("Оператор"), { target: { value: "op1" } });
  fireEvent.click(within(dialog).getByRole("button", { name: `Назначить на ${short}` }));
  await waitFor(() => expect(fetch.mock.calls.some(([url]) => String(url).endsWith("/assign"))).toBe(true));
  const call = fetch.mock.calls.find(([url]) => String(url).endsWith("/assign"))!;
  expect(JSON.parse(String(call[1]?.body)).requested_start).toBe(sent);
});

it("«Вернуть» gives back only what is above the handed-in sets and says why it is gone", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockResolvedValue(json({ group }));
  const handed = [{ ...lines[0], returnable: 0 }, { ...lines[1], done: 4, left: 0, returnable: 2 }, lines[2]];
  render(<CuttingGroupCard group={{ ...group, lines: handed }} readOnly={false} renderInstruction={() => null} performerId="operator" />);
  fireEvent.click(screen.getByRole("button", { name: "Все · 3" }));
  expect(screen.queryByRole("button", { name: "Вернуть КБ4 HB4 0,75 · белый" })).toBeNull();
  expect(screen.getByText("сдано в КБ")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Вернуть КБ9 HB4 0,75 · белый" }));
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(1));
  expect(JSON.parse(String(fetch.mock.calls[0][1]?.body))).toMatchObject({ member_id: "m2", line_key: "1:0", quantity: -2 });
});

it("assign window without a machine model: no machine select, the current operator preselected, no machine_id", async () => {
  const fresh = { ...group, session: null, machine: null };
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => String(input).includes("assign-options")
    ? json({ operators: [{ id: "a", name: "Агеев" }, { id: "operator", name: "Макарова Полина" }], machines: [], default_machine_id: null })
    : json({ group: fresh }));
  render(<CuttingGroupCard group={fresh} readOnly={false} master renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Назначить…" }));
  const dialog = await screen.findByRole("dialog", { name: "Назначить группу" });
  await waitFor(() => expect(within(dialog).getByLabelText("Оператор")).toHaveValue("operator"));
  expect(within(dialog).queryByLabelText("Станок")).toBeNull();
  expect(within(dialog).getByText("Станок: не нужен")).toBeTruthy();
  fireEvent.change(within(dialog).getByLabelText("Дата"), { target: { value: "2026-12-08" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Назначить на 08.12" }));
  await waitFor(() => expect(fetch.mock.calls.some(([url]) => String(url).endsWith("/assign"))).toBe(true));
  const body = JSON.parse(String(fetch.mock.calls.find(([url]) => String(url).endsWith("/assign"))![1]?.body));
  expect(body).toMatchObject({ operator_ids: ["operator"] });
  expect(body).not.toHaveProperty("machine_id");
});

it("a group assigned without a machine shows the line on every load (read from the allocations)", () => {
  const warning = "КБ9, КБ12: назначено без станка (в ЭТК — ОБ.094, ОБ.095)";
  render(<CuttingGroupCard group={{ ...group, session: null, machine_warnings: [warning] }} readOnly={false} master renderInstruction={() => null} />);
  expect(screen.getByText(warning)).toHaveClass("warning-inline");
});

it("no unit of the ETK's machines on the site: assigned without a machine, the card shows the group's warning", async () => {
  const fresh = { ...group, session: null };
  const warning = "КБ9: назначено без станка (в ЭТК — ОБ.094, ОБ.095)";
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => String(input).includes("assign-options")
    ? json({ operators: [{ id: "operator", name: "Макарова Полина" }], machines: [], default_machine_id: null, machines_error: null })
    : json({ group: { ...fresh, machine_warnings: [warning] }, warnings: [] }));
  render(<CuttingGroupCard group={fresh} readOnly={false} master renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Назначить…" }));
  const dialog = await screen.findByRole("dialog", { name: "Назначить группу" });
  expect(await within(dialog).findByText("Станок: в БД.ОБ нет единиц этой модели на площадке — без станка")).toBeTruthy();
  fireEvent.change(within(dialog).getByLabelText("Дата"), { target: { value: "2026-12-08" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Назначить на 08.12" }));
  expect(await screen.findByText(warning)).toBeTruthy();
  expect(screen.queryByRole("dialog", { name: "Назначить группу" })).toBeNull();
  const body = JSON.parse(String(fetch.mock.calls.find(([url]) => String(url).endsWith("/assign"))![1]?.body));
  expect(body).not.toHaveProperty("machine_id");
});

it("assign window says why the machines of a КБ are unknown instead of an empty list", async () => {
  const fresh = { ...group, session: null };
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ operators: [{ id: "a", name: "Агеев" }], machines: [],
    default_machine_id: null, machines_error: "КБ9: Модели оборудования из ЭТК нет среди единиц БД.ОБ — пересоберите ЭТК" }));
  render(<CuttingGroupCard group={fresh} readOnly={false} master renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Назначить…" }));
  const dialog = await screen.findByRole("dialog", { name: "Назначить группу" });
  expect(await within(dialog).findByText("Станок не определён: КБ9: Модели оборудования из ЭТК нет среди единиц БД.ОБ — пересоберите ЭТК")).toBeTruthy();
  expect(within(dialog).queryByText(/нет единиц этой модели/)).toBeNull();
});

it("«Назначить…» stays off an old (version 1/2) group", () => {
  const old: CuttingGroup = { ...group, session: null, recipe_version: 1, machine: undefined, progress: undefined, lines: undefined,
    rows: group.rows.map((row) => ({ ...row, lines: undefined, kb_done: undefined })) };
  render(<CuttingGroupCard group={old} readOnly={false} master renderInstruction={() => null} />);
  expect(screen.queryByRole("button", { name: "Назначить…" })).toBeNull();
});

it("ticks stay until the server answers; a refusal mid-way keeps the rows that did not pass ticked", async () => {
  let calls = 0;
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => ++calls === 1
    ? json({ group: { ...group, version: 6 } })
    : json({ detail: "Строка уже сдана" }, 409));
  render(<CuttingGroupCard group={group} readOnly={false} renderInstruction={() => null} performerId="operator" />);
  fireEvent.click(screen.getByRole("button", { name: "Выбрать все" }));
  fireEvent.click(screen.getByRole("button", { name: "Отметить готовыми · 2" }));
  await waitFor(() => expect(calls).toBe(2));
  await waitFor(() => expect(screen.getByRole("checkbox", { name: "Выбрать КБ9 HB4 0,75 · белый" })).not.toBeChecked());
  expect(screen.getByRole("checkbox", { name: "Выбрать КБ9 HB4 1,5 · красный" })).toBeChecked();
  expect(screen.getByText("Строка уже сдана")).toBeTruthy();
});
