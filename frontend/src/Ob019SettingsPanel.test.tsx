import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { productionApi } from "./api";
import type { MachineTaskContext } from "./machinesApi";
import { afterEach, expect, it, vi } from "vitest";
import type { MachineCommand, MachineControl, MachineRun, MachineWindow, TransferPlan } from "./machineControlApi";
import { Ob019SettingsPanel, pullFor, pullMode, SELECT_WAIT_MS, sourceText } from "./Ob019SettingsPanel";
import { wireZones } from "./Ob019WireDrawing";

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const field = (label: string, key: string | null, value: number | boolean | string | null, unit = "мм", kind = "u32") =>
  ({ label, value, unit, read: true, key, kind });
function machineWindow(): MachineWindow {
  return {
    inventory: "ОБ.019",
    settings: [
      { title: "Задание", fields: [
        { label: "Режим", value: 2, unit: "", read: true, key: "mode", kind: "mode", text: "Автомат" },
        field("Тираж", "total_set", 300, "шт"),
      ] },
      { title: "Провод и зачистка", fields: [
        field("Длина провода", "length_mm", 325), field("Зачистка начала", "strip_front_mm", 5), field("Стягивание начала", "pull_front_mm", 5),
        field("Зачистка конца", "strip_back_mm", 5), field("Стягивание конца", "pull_back_mm", 5), field("Диаметр провода", "diameter_mm", 0.8),
        field("Отвод ножа", "knife_back_mm", 0.1),
      ] },
      { title: "Скорости", fields: [field("Нож", null, 5, "", "u16"), field("Подъём подающих роликов", "feed_wheel", false, "", "bit0")] },
    ],
  };
}
// Stored offsets are what the plan rows add on top of their nominal (strip front +0,40 here and there).
const OFFSETS = ([["length_mm", "Длина провода", "0,00"], ["strip_front_mm", "Зачистка начала", "0,40"], ["strip_back_mm", "Зачистка конца", "0,00"]] as const)
  .map(([key, label, offset]) => ({ key, label, offset, reason: "", updated_by: "", updated_at: null, etk: key !== "length_mm" }));
const CONTROL: MachineControl = { problem: "", state: 102, commands: [], offsets: OFFSETS, can_edit: true };
const CONFIRMATION = { expected_source: { group_id: "g1", version: 4, length_mm: "325", plan_hash: "a".repeat(64) },
  expected_active_run_id: null };
const PLAN: TransferPlan = {
  ...CONFIRMATION,
  group_id: "g1", number: "ГР-0007", wire: "ПВАМ 0,35", length_mm: "325,00", quantity: 12,
  rows: [
    { key: "length_mm", label: "Длина провода", unit: "мм", nominal: "325,00", source: "Задание", offset: "0,00", value: "325,00", live: "325,00" },
    { key: "strip_front_mm", label: "Зачистка начала", unit: "мм", nominal: "5,00", source: "ЭТК", offset: "0,40", value: "5,40", live: "5,00" },
    { key: "knife_back_mm", label: "Отвод ножа", unit: "мм", nominal: "0,10", source: "Рецепт, версия 2", offset: null, value: "0,10", live: "0,10" },
  ],
  job: { total_set: 12, order_quantity: 12, order_number: "GR-0007", product: "PVAM 0,35 L325,00" }, missing: [], blocking: [],
};
const WIRE_PLAN: TransferPlan = {
  group_id: null, number: null, wire: "ПВАМ 0,50", length_mm: "325,00", quantity: null,
  rows: [
    { key: "length_mm", label: "Длина провода", unit: "мм", nominal: "325,00", source: "Задание", offset: "0,00", value: "325,00", live: "325,00" },
    { key: "diameter_mm", label: "Диаметр провода", unit: "мм", nominal: "0,79", source: "Ø жилы + 0,15", offset: "0,00", value: "0,79", live: "0,80" },
  ],
  job: { total_set: null, order_quantity: null, order_number: "", product: "PVAM 0,50 L325,00" }, missing: [], blocking: [],
};
const WIRES = [{ label: "ПВАМ 0,35", conductor_mm: "0,52", has_recipe: true }, { label: "ПВАМ 0,50", conductor_mm: "0,64", has_recipe: false }];

/** A fake machine: a write is taken at once and read back into the window on the next poll. */
function server({ control = CONTROL, plan = PLAN, wirePlan = WIRE_PLAN, refuse = "", refuseTransfer = "", live = {}, run = null, runOpens = false, noReadBack = false, refuseRun = null }: {
  control?: MachineControl; plan?: TransferPlan; wirePlan?: TransferPlan; refuse?: string; refuseTransfer?: string; live?: Record<string, number>;
  run?: MachineRun | null;
  /** A transfer of the job opens its run on the machine (what the real server does). */
  runOpens?: boolean;
  /** The command is done but the machine window keeps the old values (the poll has not caught up). */
  noReadBack?: boolean;
  /** The start of the run is refused with this status and detail. */
  refuseRun?: { status: number; detail: string } | null;
} = {}) {
  const posts: { url: string; body: Record<string, unknown> }[] = [];
  const gets: string[] = [];
  const window = machineWindow();
  for (const group of window.settings) for (const item of group.fields) if (item.key && item.key in live) item.value = live[item.key];
  const commands: MachineCommand[] = [];
  const state = { plan, wirePlan, run };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = decodeURIComponent(String(input));
    if (init?.method === "POST") {
      const body = JSON.parse(String(init.body));
      posts.push({ url, body });
      if (url.endsWith("/corrections")) {
        const command: MachineCommand = { id: "correction-1", status: "queued", status_text: "Ждёт агента станка", tone: "info",
          purpose: "settings", summary: "Поправка длины", fields: [], error: "", created_by: "Оператор Тест",
          created_at: "2026-11-23T10:00:00+03:00", finished_at: null };
        commands.unshift(command);
        return json({ items: [{ offset: null, etk: [], written: "325,00", measured: "320,00", command }] });
      }
      if (url.endsWith("/versions")) return json({ recipe_id: "r1", version: 3, title: "ПВАМ 0,35", created_at: "2026-11-19T14:05:00+01:00" });
      if (refuse) return json({ detail: refuse }, 409);
      if (refuseRun && url.endsWith("/run")) return json({ detail: refuseRun.detail }, refuseRun.status);
      if (refuseTransfer && url.endsWith("/run")) return json({ detail: refuseTransfer }, 409);
      if (url.endsWith("/run") && body.kind === "cutting" && (JSON.stringify(body.expected_source) !== JSON.stringify(state.plan.expected_source)
        || body.expected_active_run_id !== state.plan.expected_active_run_id)) return json({ detail: "План загрузки изменился" }, 409);
      const id = `c${posts.length}`;
      if (runOpens && url.endsWith("/run") && body.kind === "cutting") {
        state.run = { ...OPEN_RUN, id: "w9", group_id: body.group_id, length_mm: body.length_mm, quantity: 12, done: 0, counter: 100, stage: "ready" };
      }
      // «Передать на станок» writes the job's plan; a write — its values.
      const values = (body.values ?? Object.fromEntries([...state.plan.rows.filter((row) => row.value !== null).map((row) => [row.key, row.value]),
        ["total_set", String(state.plan.job.total_set)]])) as Record<string, string>;
      if (!noReadBack) for (const group of window.settings) for (const item of group.fields) {
        if (item.key && item.key in values) item.value = item.kind === "bit0" ? values[item.key] === "1" : Number(values[item.key].replace(",", "."));
      }
      commands.unshift({ id, status: "done", status_text: "Записано", tone: "ok", purpose: "settings", summary: "Запись", fields: [], error: "",
        created_by: "Оператор Тест", created_at: "2026-11-19T10:00:00+03:00", finished_at: "2026-11-19T10:00:02+03:00" });
      return json({ ...commands[0], status: "queued", status_text: "Ждёт агента станка" });
    }
    gets.push(url);
    if (url.endsWith("/run")) return json({ run: state.run, expected_active_run_id: state.run?.id ?? null, manual: null, link_ok: true, problem: "", can_edit: true, can_control: true });
    if (url.endsWith("/control")) return json({ ...control, commands });
    if (url.includes("/proposal")) return json({ wire: "ПВАМ 0,35", recipe: { recipe_id: "r1", version: 2, title: "ПВАМ 0,35", created_at: "2026-11-18T12:00:00+01:00", source: "" },
      publish: { recipe_id: "r1", expected_version: 2 }, etk: null, values: [] });
    if (url.includes("/transfer?wire=")) return json(state.wirePlan);
    if (url.includes("/transfer?")) return json(state.plan);
    if (url.endsWith("/transfer")) return json({ choices: [{ key: "g1:325", group_id: "g1", number: "ГР-0007", project: "708К.",
      wire: "ПВАМ 0,35", length_mm: "325", quantity: "12", done: 4, marking_mode: "none", marking_text: null, strip_front_mm: "5", strip_back_mm: "6.5" }],
      wires: WIRES });
    return json(window);
  });
  return { posts, gets, state, window };
}

async function confirmLoad() {
  const dialog = await screen.findByRole("dialog", { name: "Загрузить в станок" }, { timeout: 4000 });
  const button = within(dialog).getByRole("button", { name: "Подтвердить загрузку" });
  await waitFor(() => expect(button).toBeEnabled(), { timeout: 4000 });
  fireEvent.click(button);
}

/** The typed tirage is above what the fake queue row (12, done 4) still needs: confirm «Сверх задания». */
async function confirmOver() {
  const over = await screen.findByRole("dialog", { name: "Сверх задания" });
  fireEvent.click(within(over).getByRole("button", { name: "Подтвердить" }));
}

/** A row of the machine queue is picked: its values stand on the drawing as a draft; «Записать в станок…» opens the old → new
 *  confirmation; `confirm` presses it. Nothing goes to the machine before that. */
async function pickJob(confirm = true) {
  const row = await screen.findByRole("radio", { name: /ГР-0007/ });
  fireEvent.click(row);
  const write = screen.getByRole("button", { name: "Записать в станок…" });
  await waitFor(() => expect(write).toBeEnabled(), { timeout: 4000 });
  fireEvent.click(write);
  if (confirm) await confirmLoad();
  return row;
}

/** «Записать в станок…» of a batch (no job to start): the old → new confirmation, then «Подтвердить запись». */
async function confirmWrite() {
  const dialog = await screen.findByRole("dialog", { name: "Записать в станок" });
  fireEvent.click(within(dialog).getByRole("button", { name: "Подтвердить запись" }));
}
async function writeBatch() {
  const write = await screen.findByRole("button", { name: "Записать в станок…" });
  await waitFor(() => expect(write).toBeEnabled(), { timeout: 4000 });
  fireEvent.click(write);
  await confirmWrite();
}
/** Types a value into a field and accepts it (Enter): a draft until «Записать в станок…». */
function type(label: string, value: string) {
  const input = screen.getByLabelText(label);
  fireEvent.change(input, { target: { value } });
  fireEvent.keyDown(input, { key: "Enter" });
  return input;
}
const openWireTab = () => fireEvent.click(screen.getByRole("tab", { name: "Провод вручную" }));
const writeBar = () => screen.getByLabelText("Запись в станок");

afterEach(() => { vi.restoreAllMocks(); vi.useRealTimers(); });

const incoming: MachineTaskContext = {
  taskId: "t1", operationId: "o1", loadRequested: true,
  action: { etk_position: 2, equipment_id: "u19", inventory_number: "ОБ.019", display_name: "Резка", model: null, card_kind: "ob019",
    connectivity: { state: "ok", fresh: true, last_seen: null }, open_permitted: true, load_permitted: true, can_open: true, can_load: true, blocker: null,
    source: { kind: "ob019", group_id: "g1", version: 4, length_mm: "325", members: [
      { task_id: "t1", operation_id: "o1", item: "КБ1", quantity: "7" }, { task_id: "t2", operation_id: "o2", item: "КБ2", quantity: "5" }] } },
};
const incomingActions = () => ({ task_id: "t1", operation_id: "o1", task_version: 3, actions: [structuredClone(incoming.action)] });

it("incoming group/length only preview; load=1 requires confirmation with changed values and group quantities", async () => {
  const { posts } = server();
  vi.spyOn(productionApi, "operationMachineActions").mockResolvedValue(incomingActions());
  render(<Ob019SettingsPanel inventory="ОБ.019" equipmentId="u19" incoming={incoming} />);
  const dialog = await screen.findByRole("dialog", { name: "Загрузить в станок" });
  expect(await screen.findByRole("radio", { name: /ГР-0007/ })).toBeChecked();
  expect(within(dialog).getByText("КБ1 · 7 шт")).toBeVisible();
  expect(within(dialog).getByText("КБ2 · 5 шт")).toBeVisible();
  expect(within(dialog).getByRole("table", { name: "Изменённые значения" })).toHaveTextContent("5,40 мм");
  expect(within(dialog).queryByRole("rowheader", { name: "Длина провода" })).not.toBeInTheDocument();
  await act(() => new Promise(resolve => setTimeout(resolve, SELECT_WAIT_MS + 50)));
  expect(posts).toEqual([]);
  fireEvent.click(within(dialog).getByRole("button", { name: "Подтвердить загрузку" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0]).toEqual({ url: "/api/production/machines/card/ОБ.019/run", body: { kind: "cutting", group_id: "g1", length_mm: "325", ...CONFIRMATION, confirm_state: 102 } });
  expect(productionApi.operationMachineActions).toHaveBeenCalledWith("t1", "o1");
});

it.each([
  { value: "6", blocker: "В ЭТК не задано: Зачистка конца", permitted: true, sends: true },
  { value: "5", blocker: "В ЭТК не задано: Зачистка конца", permitted: true, sends: true },
  { value: "6", blocker: "Нет связи", permitted: true, sends: false },
  { value: "6", blocker: "Нет права загрузки задания в станок", permitted: false, sends: false },
])("stages an incoming missing strip size ($value); readiness: $blocker", async ({ value, blocker, permitted, sends }) => {
  const plan: TransferPlan = { ...PLAN, rows: [...PLAN.rows, { key: "strip_back_mm", label: "Зачистка конца", unit: "мм",
    nominal: null, source: "Нет данных", offset: "0,00", value: null, live: "5,00" }], blocking: ["Зачистка конца"] };
  const { posts } = server({ plan });
  vi.spyOn(productionApi, "operationMachineActions").mockResolvedValue({ ...incomingActions(), actions: [
    { ...incoming.action, can_load: false, load_permitted: permitted, blocker }] });
  render(<Ob019SettingsPanel inventory="ОБ.019" equipmentId="u19" incoming={incoming} />);
  const initial = await screen.findByRole("dialog", { name: "Загрузить в станок" });
  expect(within(initial).getByRole("button", { name: "Подтвердить загрузку" })).toBeDisabled();
  fireEvent.click(within(initial).getByRole("button", { name: "Отмена" }));
  const back = screen.getByLabelText("Зачистка конца");
  fireEvent.change(back, { target: { value } });
  fireEvent.keyDown(back, { key: "Enter" });
  const dialog = await screen.findByRole("dialog", { name: "Загрузить в станок" });
  const row = within(dialog).getByRole("rowheader", { name: "Зачистка конца" }).closest("tr")!;
  expect(within(row).getAllByRole("cell")[1]).toHaveTextContent(`${value} мм`);
  expect(posts).toEqual([]);
  fireEvent.click(within(dialog).getByRole("button", { name: "Отмена" }));
  expect(posts).toEqual([]);
  fireEvent.click(screen.getByRole("button", { name: "Загрузить в станок" }));
  const reopened = await screen.findByRole("dialog", { name: "Загрузить в станок" });
  const stagedRow = within(reopened).getByRole("rowheader", { name: "Зачистка конца" }).closest("tr")!;
  expect(within(stagedRow).getAllByRole("cell")[1]).toHaveTextContent(`${value} мм`);
  await confirmLoad();
  if (sends) {
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toMatchObject({ url: "/api/production/machines/card/ОБ.019/run", body: {
      kind: "cutting", group_id: "g1", length_mm: "325", values: { strip_back_mm: value, total_set: "12" }, ...CONFIRMATION } });
  } else {
    expect(await within(reopened).findByText(blocker)).toBeVisible();
    expect(posts).toEqual([]);
  }
});

it("incoming selection, cancellation and reopening never write; missing group never selects a different job", async () => {
  const { posts } = server();
  const first = render(<Ob019SettingsPanel inventory="ОБ.019" equipmentId="u19" incoming={incoming} />);
  const dialog = await screen.findByRole("dialog", { name: "Загрузить в станок" });
  fireEvent.click(within(dialog).getByRole("button", { name: "Отмена" }));
  await act(() => new Promise(resolve => setTimeout(resolve, SELECT_WAIT_MS + 50)));
  first.unmount();
  render(<Ob019SettingsPanel inventory="ОБ.019" equipmentId="u19" incoming={{ ...incoming, loadRequested: false,
    action: { ...incoming.action, source: { ...incoming.action.source!, kind: "ob019", group_id: "missing", version: 4, length_mm: "325", members: [] } } }} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("больше недоступно");
  expect(screen.queryByRole("radio", { name: /ГР-0007/, checked: true })).toBeNull();
  expect(screen.queryByRole("dialog", { name: "Загрузить в станок" })).not.toBeInTheDocument();
  expect(posts).toEqual([]);
});

it.each(["source", "active run"])("409 after a changed %s refreshes the preview and requires a new click without retrying", async (change) => {
  const { posts, gets, state } = server();
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  await pickJob(false);
  const fresh = change === "source"
    ? { ...PLAN, quantity: 9, job: { ...PLAN.job, total_set: 9 }, expected_source: { ...CONFIRMATION.expected_source, version: 5, plan_hash: "b".repeat(64) } }
    : { ...PLAN, expected_active_run_id: "new-run" };
  state.plan = fresh;
  await confirmLoad();
  const dialog = await screen.findByRole("dialog", { name: "Загрузить в станок" });
  await within(dialog).findByText(/План загрузки изменился.*подтвердите загрузку ещё раз/);
  expect(gets.filter((url) => url.includes("/transfer?group_id"))).toHaveLength(2);
  expect(posts).toHaveLength(1);
  expect(posts[0].body).toMatchObject(CONFIRMATION);
  expect(within(dialog).getByText(change === "source" ? /ГР-0007.*9 шт$/ : /Задание на станке: Открытое задание/)).toBeVisible();
  await act(() => new Promise(resolve => setTimeout(resolve, SELECT_WAIT_MS + 50)));
  expect(posts).toHaveLength(1);
  await confirmLoad();
  await waitFor(() => expect(posts).toHaveLength(2));
  expect(posts[1].body).toMatchObject({ expected_source: fresh.expected_source, expected_active_run_id: fresh.expected_active_run_id });
});

it("legacy selection cancelled or missing atomic guards never writes", async () => {
  const { posts, state } = server();
  const view = render(<Ob019SettingsPanel inventory="ОБ.019" />);
  await pickJob(false);
  fireEvent.click(within(screen.getByRole("dialog", { name: "Загрузить в станок" })).getByRole("button", { name: "Отмена" }));
  await act(() => new Promise(resolve => setTimeout(resolve, SELECT_WAIT_MS + 50)));
  expect(posts).toEqual([]);
  state.plan = { ...PLAN, expected_source: undefined, expected_active_run_id: undefined };
  view.unmount();
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  await pickJob(false);
  const dialog = await screen.findByRole("dialog", { name: "Загрузить в станок" });
  expect(within(dialog).getByRole("button", { name: "Подтвердить загрузку" })).toBeDisabled();
  expect(posts).toEqual([]);
});

it("incoming confirmation detects a new hash even when the displayed numeric values are unchanged", async () => {
  const { posts, state } = server();
  vi.spyOn(productionApi, "operationMachineActions").mockResolvedValue(incomingActions());
  render(<Ob019SettingsPanel inventory="ОБ.019" equipmentId="u19" incoming={incoming} />);
  await screen.findByRole("dialog", { name: "Загрузить в станок" });
  state.plan = { ...PLAN, expected_source: { ...CONFIRMATION.expected_source, plan_hash: "b".repeat(64) } };
  await confirmLoad();
  await within(screen.getByRole("dialog", { name: "Загрузить в станок" })).findByText(/Параметры задания изменились/);
  expect(posts).toEqual([]);
  await confirmLoad();
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body.expected_source).toEqual(state.plan.expected_source);
});

it("a stale incoming source is rejected at confirmation without writing", async () => {
  const { posts } = server();
  vi.spyOn(productionApi, "operationMachineActions").mockResolvedValue({ ...incomingActions(), actions: [{ ...incoming.action, source: null, can_load: false, blocker: "Группа изменилась" }] });
  render(<Ob019SettingsPanel inventory="ОБ.019" equipmentId="u19" incoming={incoming} />);
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Загрузить в станок" })).getByRole("button", { name: "Подтвердить загрузку" }));
  expect(await screen.findByText("Группа изменилась")).toBeVisible();
  expect(posts).toEqual([]);
});

it.each(["Back", "cancel"])("%s while confirmation validation is pending cancels loading before any write", async (way) => {
  const { posts } = server();
  let finish!: (value: ReturnType<typeof incomingActions>) => void;
  vi.spyOn(productionApi, "operationMachineActions").mockImplementation(() => new Promise(resolve => { finish = resolve; }));
  const view = render(<Ob019SettingsPanel inventory="ОБ.019" equipmentId="u19" incoming={incoming} />);
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Загрузить в станок" })).getByRole("button", { name: "Подтвердить загрузку" }));
  if (way === "Back") view.unmount();
  else fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
  await act(async () => { finish(incomingActions()); });
  expect(posts).toEqual([]);
});

it("readiness recovers after opening offline, and a changed preview requires a second confirmation", async () => {
  const { posts, state } = server();
  vi.spyOn(productionApi, "operationMachineActions").mockResolvedValue(incomingActions());
  render(<Ob019SettingsPanel inventory="ОБ.019" equipmentId="u19" incoming={{ ...incoming, action: { ...incoming.action, can_load: false, blocker: "Нет связи" } }} />);
  const dialog = await screen.findByRole("dialog", { name: "Загрузить в станок" });
  const button = within(dialog).getByRole("button", { name: "Подтвердить загрузку" });
  expect(button).toBeEnabled();
  state.plan = { ...PLAN, quantity: 11, job: { ...PLAN.job, total_set: 11 } };
  fireEvent.click(button);
  await within(dialog).findByText(/Параметры задания изменились/);
  expect(posts).toEqual([]);
  fireEvent.click(button);
  await waitFor(() => expect(posts).toHaveLength(1));
});

it("scales the stripped ends with their size but keeps room for the fields", () => {
  const zones = (strip: number | null, pull: number | null) => wireZones({ strip_front: strip, pull_front: pull, strip_back: 0, pull_back: 0 });
  expect(zones(0, 0).front).toBe(20);
  expect(zones(5, 0).front).toBe(25);
  expect(zones(80, 0).front).toBe(30);
  expect(zones(null, null).back).toBe(20);
  expect(zones(5, 0).slugFront).toBe(0);
  expect(zones(5, 2.5).slugFront).toBe(0.5);
  expect(zones(5, 4.9).slugFront).toBe(0.25);
});

it("says where each planned value comes from", () => {
  const row = (source: string, value: string, nominal: string | null, offset: string | null) =>
    ({ key: "k", label: "L", unit: "мм", source, value, nominal, offset, live: null });
  expect(sourceText(row("Ø жилы + 0,15", "0,79", "0,79", "0,00"), "0,64", null)).toBe("0,79 = Ø жилы 0,64 + 0,15");
  // With a machine correction on top the sum still names the base; the correction is shown apart (not «0,62 = 0,52 + 0,15»).
  expect(sourceText(row("Ø жилы + 0,15", "0,62", "0,67", "-0,05"), "0,52", null)).toBe("0,67 = Ø жилы 0,52 + 0,15 + поправка -0,05");
  expect(sourceText(row("Рецепт, версия 2", "5,00", "5,00", null), null, "2026-11-18T12:00:00+01:00")).toBe("из настройки 18.11");
  expect(sourceText(row("ЭТК", "5,00", "5,00", "0,00"), null, null)).toBe("из ЭТК");
  expect(sourceText(row("ЭТК", "5,40", "5,00", "0,40"), null, null)).toBe("ЭТК 5,00 + поправка +0,40");
});

it("is built in the owner's order: what to cut, parameters with the drawing, the trial table and collapsed groups", async () => {
  server();
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  const drawing = screen.getByRole("region", { name: "Провод: длина и зачистка" });
  await waitFor(() => expect(within(drawing).getByLabelText("Длина провода")).toHaveValue("325,00"));
  expect(within(drawing).getByLabelText("Диаметр провода")).toHaveValue("0,80");
  // «Тираж» is pieces in this job (target − counter): no live counter in this render, so it is unknown, not D22 = 300.
  expect(screen.getByLabelText("Тираж")).toHaveValue("");
  expect(screen.queryByText(/счётчик станка|цель/)).toBeNull();  // no raw counter / target under «Тираж»
  expect(screen.queryByText(/на станке —/)).toBeNull();
  expect(screen.queryByRole("button", { name: /Записать на станок/ })).toBeNull();
  const what = screen.getByRole("region", { name: "Что режем" });
  expect(within(what).getByRole("tab", { name: /Очередь станка/ })).toHaveAttribute("aria-selected", "true");
  expect(await within(what).findByRole("radiogroup", { name: "Очередь станка" })).toBeVisible();
  expect(screen.getByRole("region", { name: "Проба и поправка" })).toBeVisible();
  // Nothing to write yet: one grey button says so.
  expect(within(writeBar()).getByRole("button", { name: "Нечего записывать" })).toBeDisabled();
  // Expert groups are folds with a short summary; the journal is the last one.
  expect(screen.getByText("Журнал станка", { selector: "summary" })).toBeVisible();
  expect(document.querySelectorAll("details[open]")).toHaveLength(0);
});

it("the queue lists the machine's cutting groups with strip, marking and pieces done", async () => {
  server();
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  const row = await screen.findByRole("radio", { name: /ГР-0007 · 708К\. · ПВАМ 0,35/ });
  const label = row.closest("label")!;
  expect(label).toHaveTextContent("5 / 6,5 мм");
  expect(label).toHaveTextContent("без маркировки");
  expect(label).toHaveTextContent("4 из 12 шт");
  expect(within(label).getByRole("progressbar", { name: "Сделано по группе" })).toHaveAttribute("aria-valuenow", "4");
  expect(row).not.toBeChecked();
});

it("an edited field is a draft: yellow with the machine value, listed old → new, nothing sent until «Записать в станок…»", async () => {
  const { posts } = server();
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  const length = await screen.findByLabelText("Длина провода");
  await waitFor(() => expect(length).toHaveValue("325,00"));
  expect(screen.getAllByText("✓ на станке").length).toBeGreaterThan(0);
  fireEvent.change(length, { target: { value: "326" } });
  expect(posts).toEqual([]);
  fireEvent.keyDown(length, { key: "Enter" });
  expect(posts).toEqual([]);
  expect(length).toHaveValue("326");
  expect(length.closest(".machine-input")).toHaveClass("is-diff");
  expect(within(length.closest(".machine-input") as HTMLElement).getByText("на станке 325,00")).toHaveClass("differs");
  expect(writeBar()).toHaveTextContent("Запишется в станок 1 изменение:");
  expect(writeBar()).toHaveTextContent("Длина провода 325,00 → 326,00 мм");
  // One write: the confirmation lists old → new, then the batch goes out as one command.
  fireEvent.click(within(writeBar()).getByRole("button", { name: "Записать в станок…" }));
  const dialog = await screen.findByRole("dialog", { name: "Записать в станок" });
  expect(within(dialog).getByRole("table", { name: "Изменённые значения" })).toHaveTextContent("325,00 мм");
  expect(within(dialog).getByRole("table", { name: "Изменённые значения" })).toHaveTextContent("326 мм");
  expect(posts).toEqual([]);
  fireEvent.click(within(dialog).getByRole("button", { name: "Подтвердить запись" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0]).toEqual({ url: "/api/production/machines/card/ОБ.019/write", body: { values: { length_mm: "326" }, confirm_state: 102 } });
  expect(await screen.findByText(/✓ Записано \d\d:\d\d и прочитано обратно/, {}, { timeout: 4000 })).toBeInTheDocument();
  expect(within(writeBar()).getByRole("button", { name: "Нечего записывать" })).toBeDisabled();
  await waitFor(() => expect(length).toHaveValue("326,00"), { timeout: 4000 });
});

it("a finished write stays closed until the machine shows the values: a second press cannot write twice, and it reopens after the wait", async () => {
  const { posts } = server({ noReadBack: true });
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  const length = await screen.findByLabelText("Длина провода");
  await waitFor(() => expect(length).toHaveValue("325,00"));
  fireEvent.change(length, { target: { value: "326" } });
  fireEvent.keyDown(length, { key: "Enter" });
  fireEvent.click(within(writeBar()).getByRole("button", { name: "Записать в станок…" }));
  await confirmWrite();
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(await screen.findByText("Ждём, пока станок покажет записанные значения", {}, { timeout: 4000 })).toBeInTheDocument();
  const button = within(writeBar()).getByRole("button", { name: "Записать в станок…" });
  expect(button).toBeDisabled();
  fireEvent.click(button);
  expect(screen.queryByRole("dialog", { name: "Записать в станок" })).toBeNull();
  expect(posts).toHaveLength(1);
  // The machine never shows the values: after the wait the normal diff is writable again.
  const now = Date.now();
  vi.spyOn(Date, "now").mockReturnValue(now + 16000);
  await waitFor(() => expect(within(writeBar()).getByRole("button", { name: "Записать в станок…" })).toBeEnabled(), { timeout: 4000 });
});

it("reports the number of unwritten differences, and a value restored to the machine's is no difference", async () => {
  server();
  const pending = vi.fn();
  render(<Ob019SettingsPanel inventory="ОБ.019" onPending={pending} />);
  const length = await screen.findByLabelText("Длина провода");
  await waitFor(() => expect(length).toHaveValue("325,00"));
  expect(pending).toHaveBeenLastCalledWith(0);
  type("Длина провода", "326");
  type("Диаметр провода", "0,82");
  await waitFor(() => expect(pending).toHaveBeenLastCalledWith(2));
  expect(writeBar()).toHaveTextContent("Запишется в станок 2 изменения:");
  type("Длина провода", "325");
  await waitFor(() => expect(pending).toHaveBeenLastCalledWith(1));
  type("Диаметр провода", "0,80");
  await waitFor(() => expect(pending).toHaveBeenLastCalledWith(0));
  expect(within(writeBar()).getByRole("button", { name: "Нечего записывать" })).toBeDisabled();
});

it("a typed value is not accepted while typing, only on Enter or leaving the field; one equal to the machine's is no change", async () => {
  const { posts } = server();
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  const strip = await screen.findByLabelText("Зачистка начала");
  await waitFor(() => expect(strip).toHaveValue("5,00"));
  fireEvent.change(strip, { target: { value: "5" } });
  fireEvent.blur(strip);
  expect(within(writeBar()).getByRole("button", { name: "Нечего записывать" })).toBeDisabled();
  fireEvent.change(strip, { target: { value: "5,5" } });
  expect(strip).toHaveValue("5,5");
  expect(within(writeBar()).getByRole("button", { name: "Нечего записывать" })).toBeDisabled();
  fireEvent.blur(strip);
  await writeBatch();
  await waitFor(() => expect(posts.map((post) => post.body)).toEqual([{ values: { strip_front_mm: "5,5", pull_front_mm: "7,50" }, confirm_state: 102 }]));
});

it("a refused write says why in the confirmation and keeps the draft", async () => {
  server({ refuse: "Открыт пульт станка на ПК — запись из ERP недоступна" });
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  const length = await screen.findByLabelText("Длина провода");
  await waitFor(() => expect(length).toHaveValue("325,00"));
  type("Длина провода", "400");
  await writeBatch();
  expect(await screen.findByText("Открыт пульт станка на ПК — закройте его, чтобы ERP могла управлять станком", { selector: ".error-banner" })).toBeInTheDocument();
  fireEvent.click(within(screen.getByRole("dialog", { name: "Записать в станок" })).getByRole("button", { name: "Отмена" }));
  expect(length).toHaveValue("400");
  expect(writeBar()).toHaveTextContent("Длина провода 325,00 → 400,00 мм");
});

it("the − / + buttons change the draft at once; the machine gets one write", async () => {
  const { posts } = server();
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  const diameter = await screen.findByLabelText("Диаметр провода");
  await waitFor(() => expect(diameter).toHaveValue("0,80"));
  fireEvent.click(screen.getByRole("button", { name: "Диаметр провода: меньше" }));
  fireEvent.click(screen.getByRole("button", { name: "Диаметр провода: меньше" }));
  expect(diameter).toHaveValue("0,78");
  expect(posts).toEqual([]);
  await writeBatch();
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body).toEqual({ values: { diameter_mm: "0,78" }, confirm_state: 102 });
});

it("picking an ETK job stands its values on the drawing and writes only after confirmation, telling where each comes from", async () => {
  const { posts } = server();
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  await pickJob(false);
  expect(posts).toEqual([]);
  await confirmLoad();
  await waitFor(() => expect(posts).toHaveLength(1));
  // The job goes as a run of the machine (production/machine_runs.py): only such a run opens «Пуск».
  expect(posts[0]).toEqual({ url: "/api/production/machines/card/ОБ.019/run",
    body: { kind: "cutting", group_id: "g1", length_mm: "325", ...CONFIRMATION, confirm_state: 102 } });
  expect(screen.queryByRole("button", { name: /Передать на станок|Записать на станок/ })).toBeNull();
  expect(await screen.findByText("ЭТК 5,00 + поправка +0,40", {}, { timeout: 3000 })).toBeInTheDocument();
});

it("a picked job not yet on the machine counts as one pending write even when every value matches", async () => {
  server({ live: { length_mm: 325, strip_front_mm: 5.4 } });
  const pending = vi.fn();
  // The machine aims at 12 more (target − counter), as the job asks: no value differs, «Тираж» included.
  render(<Ob019SettingsPanel inventory="ОБ.019" onPending={pending} live={{ ...LIVE, state: { code: 102, text: "Готов, ждёт пуска", tone: "ok" as const } }} />);
  await waitFor(() => expect(screen.getByLabelText("Тираж")).toHaveValue("12"));
  fireEvent.click(await screen.findByRole("radio", { name: /ГР-0007/ }));
  await waitFor(() => expect(writeBar()).toHaveTextContent("Задание ГР-0007 · ПВАМ 0,35 · 325,00 мм будет передано"));
  expect(writeBar()).toHaveTextContent("Задание будет передано на станок:");
  expect(writeBar()).not.toHaveTextContent("→");
  expect(pending).toHaveBeenLastCalledWith(1);
});

const LIVE = { state: { code: 107, text: "Тираж готов", tone: "ok" as const }, alarm: { code: 5, text: "Тираж готов", tone: "info" as const },
  mode: { code: 2, text: "Автомат" }, job: { total_set: 582, total_finished: 570, batch_set: 0, batch_finished: 0, uph: 0, program: 1,
    order_quantity: null, order_finished: null, order_number: null, product: null, order_running: false },
  wire: { length_mm: 325, strip_front_mm: 5, pull_front_mm: 0, strip_back_mm: 5, pull_back_mm: 0, diameter_mm: 0.8, knife_back_mm: 0.1 } };

it("takes «Тираж» without an open job as pieces left to the target (target − counter), no raw counter under it", async () => {
  const { posts } = server();
  render(<Ob019SettingsPanel inventory="ОБ.019" live={LIVE} />);
  expect(await screen.findByText("Тираж", { selector: "label" })).toBeInTheDocument();
  expect(screen.queryByText(/счётчик станка|цель/)).toBeNull();
  const tirazh = screen.getByLabelText("Тираж");
  await waitFor(() => expect(tirazh).toHaveValue("12"));
  type("Тираж", "12");  // the machine already aims at 12 more: nothing to write
  expect(within(writeBar()).getByRole("button", { name: "Нечего записывать" })).toBeDisabled();
  type("Тираж", "20");
  await writeBatch();
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0]).toEqual({ url: "/api/production/machines/card/ОБ.019/write", body: { values: { total_set: "20" }, confirm_state: 102 } });
});

it("a «Тираж» edit with a job picked goes as that job's run, so «Пуск» stays allowed", async () => {
  const { posts } = server();
  render(<Ob019SettingsPanel inventory="ОБ.019" live={{ ...LIVE, state: { code: 102, text: "Готов, ждёт пуска", tone: "ok" as const } }} />);
  await pickJob();
  await waitFor(() => expect(posts).toHaveLength(1));
  await waitFor(() => expect(screen.queryByText("записывается…")).toBeNull(), { timeout: 4000 });
  type("Тираж", "8");  // the group still needs 12 − 4 = 8: not above the remainder
  fireEvent.click(await screen.findByRole("button", { name: "Записать в станок…" }));
  await confirmLoad();
  await waitFor(() => expect(posts).toHaveLength(2), { timeout: 4000 });
  expect(posts[1]).toEqual({ url: "/api/production/machines/card/ОБ.019/run",
    body: { kind: "cutting", group_id: "g1", length_mm: "325", values: { total_set: "8" }, ...CONFIRMATION, confirm_state: 102 } });
}, 10000);

it("a tirage above what the job still needs asks «Сверх задания +E шт — подтвердить»; Cancel sends nothing, Confirm sends over_confirm", async () => {
  const { posts } = server();
  render(<Ob019SettingsPanel inventory="ОБ.019" live={{ ...LIVE, state: { code: 102, text: "Готов, ждёт пуска", tone: "ok" as const } }} />);
  await pickJob();
  await waitFor(() => expect(posts).toHaveLength(1));
  await waitFor(() => expect(screen.queryByText("записывается…")).toBeNull(), { timeout: 4000 });
  type("Тираж", "30");  // 12 − 4 = 8 left: +22 over
  fireEvent.click(await screen.findByRole("button", { name: "Записать в станок…" }));
  await confirmLoad();
  const over = await screen.findByRole("dialog", { name: "Сверх задания" });
  expect(within(over).getByText("Сверх задания +22 шт — подтвердить")).toBeInTheDocument();
  fireEvent.click(within(over).getByRole("button", { name: "Отмена" }));
  expect(screen.queryByRole("dialog", { name: "Сверх задания" })).toBeNull();
  expect(posts).toHaveLength(1);
  fireEvent.click(await screen.findByRole("button", { name: "Подтвердить загрузку" }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Сверх задания" })).getByRole("button", { name: "Подтвердить" }));
  await waitFor(() => expect(posts).toHaveLength(2), { timeout: 4000 });
  expect(posts[1].body).toEqual({ kind: "cutting", group_id: "g1", length_mm: "325", values: { total_set: "30" }, ...CONFIRMATION,
    over_confirm: 22, confirm_state: 102 });
}, 15000);

it("the server's «По станку уже сделано N из M» is shown and the queue is reloaded", async () => {
  const text = "По станку уже сделано 12 из 12 — завершите задание";
  const { gets } = server({ refuseRun: { status: 422, detail: text } });
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  const queueReads = () => gets.filter((url) => url.endsWith("/transfer")).length;
  const row = await screen.findByRole("radio", { name: /ГР-0007/ });
  fireEvent.click(row);
  const write = screen.getByRole("button", { name: "Записать в станок…" });
  await waitFor(() => expect(write).toBeEnabled(), { timeout: 4000 });
  fireEvent.click(write);
  const before = queueReads();
  await confirmLoad();
  expect((await screen.findAllByText(new RegExp(text), {}, { timeout: 4000 })).length).toBeGreaterThan(0);
  await waitFor(() => expect(queueReads()).toBeGreaterThan(before), { timeout: 4000 });
}, 15000);

/** Job 12: 4 counted by the machine and a run without a count — the plan asks 8, but that could cut the unknown run's
 *  pieces again (the server refuses it: 422 «Счёт станка неизвестен — введите тираж»). */
const UNKNOWN_PLAN: TransferPlan = { ...PLAN, quantity: 8, planned: 12, done: 4, done_unknown: true,
  job: { ...PLAN.job, total_set: 8, order_quantity: 8 } };

it("a job whose «сделано» is unknown: the tirage starts empty, «Записать» waits for it, only the typed one goes with typed_tirage", async () => {
  const { posts } = server({ plan: UNKNOWN_PLAN });
  render(<Ob019SettingsPanel inventory="ОБ.019" live={{ ...LIVE, state: { code: 102, text: "Готов, ждёт пуска", tone: "ok" as const } }} />);
  await waitFor(() => expect(screen.getByLabelText("Тираж")).toHaveValue("12"));
  fireEvent.click(await screen.findByRole("radio", { name: /ГР-0007/ }));
  expect(await screen.findByText("счёт станка неизвестен — введите тираж", {}, { timeout: 4000 })).toHaveClass("tone-warn");
  expect(screen.getByLabelText("Тираж")).toHaveValue("");
  expect(writeBar()).toHaveTextContent("Счёт станка неизвестен — введите тираж");
  const write = within(writeBar()).getByRole("button", { name: "Записать в станок…" });
  expect(write).toBeDisabled();
  fireEvent.click(write);
  expect(screen.queryByRole("dialog", { name: "Загрузить в станок" })).toBeNull();
  // The machine's own «осталось» is no tirage either: equal to it, it is still the operator's and goes.
  type("Тираж", "8");
  await waitFor(() => expect(write).toBeEnabled(), { timeout: 4000 });
  expect(screen.queryByText("счёт станка неизвестен — введите тираж")).toBeNull();
  fireEvent.click(write);
  await confirmLoad();
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].url).toBe("/api/production/machines/card/ОБ.019/run");
  expect(posts[0].body).toEqual(expect.objectContaining({ kind: "cutting", group_id: "g1", typed_tirage: true,
    values: expect.objectContaining({ total_set: "8" }) }));
}, 15000);

it("a job whose «сделано» is unknown never sends the plan's tirage, also when the drawing was edited", async () => {
  const { posts } = server({ plan: UNKNOWN_PLAN });
  render(<Ob019SettingsPanel inventory="ОБ.019" live={{ ...LIVE, state: { code: 102, text: "Готов, ждёт пуска", tone: "ok" as const } }} />);
  fireEvent.click(await screen.findByRole("radio", { name: /ГР-0007/ }));
  await screen.findByText("счёт станка неизвестен — введите тираж", {}, { timeout: 4000 });
  type("Диаметр провода", "0,82");  // a size edited: the job would go with values (the plan's tirage used to ride along)
  const write = within(writeBar()).getByRole("button", { name: "Записать в станок…" });
  expect(write).toBeDisabled();
  type("Тираж", "10");  // 12 − 4 known = at most 8 still needed: +2 over that bound needs the confirmation
  await waitFor(() => expect(write).toBeEnabled(), { timeout: 4000 });
  fireEvent.click(write);
  await confirmLoad();
  const over = await screen.findByRole("dialog", { name: "Сверх задания" });
  expect(within(over).getByText("Сверх задания +2 шт — подтвердить")).toBeInTheDocument();
  fireEvent.click(within(over).getByRole("button", { name: "Подтвердить" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body).toEqual(expect.objectContaining({ typed_tirage: true, over_confirm: 2,
    values: expect.objectContaining({ total_set: "10", diameter_mm: "0,82" }) }));
}, 15000);

it("picking a wire stands a fresh quantity on the drawing and confirms a standalone run", async () => {
  const { posts, gets } = server();
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  await waitFor(() => expect(screen.getByLabelText("Длина провода")).toHaveValue("325,00"));
  openWireTab();
  const picker = screen.getByRole("combobox", { name: "Провод" });
  fireEvent.focus(picker);
  fireEvent.change(picker, { target: { value: "0.5" } });
  const options = within(screen.getByRole("listbox", { name: "Провода" })).getAllByRole("option");
  expect(options).toHaveLength(1);
  fireEvent.click(options[0]);
  await waitFor(() => expect(gets.some((url) => url.endsWith("/transfer?wire=ПВАМ 0,50&length_mm=325"))).toBe(true));
  await waitFor(() => expect(screen.getByLabelText("Диаметр провода")).toHaveValue("0,79"));
  expect(posts).toEqual([]);
  expect(screen.getByLabelText("Тираж")).toHaveValue("0");
  // Length and quantity must be positive before the wire can be sent.
  expect(writeBar()).toHaveTextContent("Провод ПВАМ 0,50 будет передан");
  type("Тираж", "8");
  fireEvent.click(within(writeBar()).getByRole("button", { name: "Записать в станок…" }));
  await confirmLoad();
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0]).toMatchObject({ url: "/api/production/machines/card/ОБ.019/run", body: {
    kind: "wire", wire: "ПВАМ 0,50", expected_active_run_id: null, values: { diameter_mm: "0,79", total_set: "8", length_mm: "325,00" }, confirm_state: 102 } });
});

it("lists the wires with a saved setting first and marks them", async () => {
  server();
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  await screen.findByRole("radio", { name: /ГР-0007/ });
  openWireTab();
  const picker = await screen.findByRole("combobox", { name: "Провод" });
  fireEvent.focus(picker);
  const options = within(screen.getByRole("listbox", { name: "Провода" })).getAllByRole("option");
  expect(options[0]).toHaveTextContent("ПВАМ 0,35");
  expect(options[0]).toHaveTextContent("есть настройка");
  expect(options[1]).not.toHaveTextContent("есть настройка");
});

it("an ETK job without a size cannot be written until the size is typed, then goes as one run with every value", async () => {
  const plan: TransferPlan = { ...PLAN, rows: [...PLAN.rows, { key: "strip_back_mm", label: "Зачистка конца", unit: "мм",
    nominal: null, source: "Нет данных", offset: "0,00", value: null, live: "5,00" }], blocking: ["Зачистка конца"] };
  const { posts } = server({ plan });
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  fireEvent.click(await screen.findByRole("radio", { name: /ГР-0007/ }));
  expect(await screen.findByText(/В ЭТК не задано: Зачистка конца — введите на чертеже/)).toBeInTheDocument();
  expect(screen.getByText("в ЭТК не задано — введите")).toBeInTheDocument();
  // Another edit waits with the draft: the old machine value must not stand in for the missing size.
  type("Длина провода", "326");
  expect(await screen.findByText("Не заданы параметры: Зачистка конца")).toBeInTheDocument();
  expect(within(writeBar()).getByRole("button", { name: "Записать в станок…" })).toBeDisabled();
  expect(posts).toEqual([]);
  type("Зачистка конца", "6");
  await waitFor(() => expect(within(writeBar()).getByRole("button", { name: "Записать в станок…" })).toBeEnabled());
  expect(posts).toEqual([]);
  fireEvent.click(within(writeBar()).getByRole("button", { name: "Записать в станок…" }));
  await confirmLoad();
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0]).toEqual({ url: "/api/production/machines/card/ОБ.019/run", body: { kind: "cutting", group_id: "g1", length_mm: "325",
    values: { strip_front_mm: "5,40", length_mm: "326", strip_back_mm: "6", pull_back_mm: "8,00", total_set: "12" }, ...CONFIRMATION, confirm_state: 102 } });
});

it("fields are read-only with one reason while the machine runs; the busy console is named in operator words", async () => {
  server({ control: { ...CONTROL, problem: "Открыт пульт станка на ПК — запись из ERP недоступна", state: 103 } });
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  expect(await screen.findByText("Изменения не записываются: Открыт пульт станка на ПК — закройте его, чтобы ERP могла управлять станком")).toBeInTheDocument();
  expect(screen.getByLabelText("Длина провода")).toBeDisabled();
});

it("«Запомнить для провода» is explicit: nothing is saved by itself, the button waits for a finished write", async () => {
  const { posts } = server({ runOpens: true });
  render(<Ob019SettingsPanel inventory="ОБ.019" equipmentId="u19" />);
  await pickJob();
  await waitFor(() => expect(posts).toHaveLength(1));
  await waitFor(() => expect(screen.getByRole("radio", { name: /ГР-0007/ })).toBeDisabled(), { timeout: 4000 });  // the run is on the machine now
  const remember = () => screen.getByRole("button", { name: "Запомнить для ПВАМ 0,35" });
  await waitFor(() => expect(screen.queryByText("записывается…")).toBeNull(), { timeout: 4000 });
  expect(await screen.findByText("сейчас: версия 2 от 18.11")).toBeInTheDocument();
  type("Диаметр провода", "0,82");
  // An unwritten difference: «Запомнить» is closed and says why.
  expect(remember()).toBeDisabled();
  expect(screen.getByText("сначала «Записать в станок»")).toBeInTheDocument();
  await writeBatch();
  await waitFor(() => expect(posts).toHaveLength(2));
  await waitFor(() => expect(screen.getByLabelText("Диаметр провода")).toHaveValue("0,82"), { timeout: 4000 });
  await waitFor(() => expect(remember()).toBeEnabled(), { timeout: 4000 });
  expect(posts.map((post) => post.url)).not.toContain("/api/production/equipment-setup/ob019/u19/versions");
  fireEvent.click(remember());
  await waitFor(() => expect(posts.map((post) => post.url)).toContain("/api/production/equipment-setup/ob019/u19/versions"), { timeout: 4000 });
  const saved = posts.find((post) => post.url.endsWith("/versions"))!;
  expect(saved.body).toMatchObject({ recipe_id: "r1", expected_version: 2, wire: "ПВАМ 0,35",
    values: { strip_front_mm: "5.4", pull_front_mm: "5", strip_back_mm: "5", pull_back_mm: "5", diameter_mm: "0.82", knife_back_mm: "0.1" } });
  expect(await screen.findByText(/Настройка провода ПВАМ 0,35 сохранена \d\d:\d\d/)).toBeInTheDocument();
  expect(await screen.findByText("сейчас: версия 3 от 19.11")).toBeInTheDocument();
}, 15000);

it("queues machine length correction in one batch and never writes a recalculated D32 even if a stale plan has an ERP offset", async () => {
  const { posts, state } = server({ control: { ...CONTROL, length_correction: { value: "0,40", register: "D54", legacy_offset: "0,00" } } });
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  await pickJob();
  await waitFor(() => expect(posts).toHaveLength(1));
  state.plan = { ...PLAN, rows: PLAN.rows.map((row) => row.key === "length_mm" ? { ...row, offset: "5,00", value: "330,00" } : row) };
  fireEvent.change(await screen.findByLabelText("Длина: получилось, мм"), { target: { value: "320" } });
  fireEvent.click(screen.getByRole("button", { name: "Записать поправку · 1" }));
  await waitFor(() => expect(posts.map((post) => post.url.split("/").pop())).toEqual(["run", "corrections"]));
  expect(posts[1].body).toEqual({ items: [{ parameter: "length_mm", case: "machine", measured: "320", seen: "325,00", seen_correction: "0,40" }] });
  expect(await screen.findByText("Поправка длины: отправлено…")).toBeInTheDocument();
  expect(screen.getByLabelText("Длина провода")).toHaveValue("325,00");
  expect(posts.filter((post) => post.url.endsWith("/write"))).toHaveLength(0);
});

it("a strip correction stands the new strip on the drawing as a draft that waits for «Записать в станок…»", async () => {
  const { posts, state } = server({ runOpens: true });
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  await pickJob();
  await waitFor(() => expect(posts).toHaveLength(1));
  await waitFor(() => expect(screen.getByLabelText("Зачистка начала")).toHaveValue("5,40"), { timeout: 4000 });
  const answers = vi.mocked(globalThis.fetch).getMockImplementation()!;
  vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => {
    if (init?.method === "POST" && String(input).endsWith("/corrections")) return json({ items: [{ offset: "0,80", etk: [], written: "5,40", measured: "5,00" }] });
    return answers(input, init);
  });
  // The server's plan after the correction: ETK 5,00 + the new offset 0,80.
  state.plan = { ...PLAN, rows: PLAN.rows.map((row) => row.key === "strip_front_mm" ? { ...row, offset: "0,80", value: "5,80" } : row) };
  fireEvent.change(await screen.findByLabelText("Зачистка начала: получилось, мм"), { target: { value: "4,6" } });
  fireEvent.click(screen.getByRole("button", { name: "Записать поправку · 1" }));
  expect(await screen.findByText(/Зачистка начала: поправка \+0,80 мм/)).toHaveTextContent("Зачистка начала 5,80 мм ждёт записи в станок");
  expect(screen.getByLabelText("Зачистка начала")).toHaveValue("5,80");
  expect(writeBar()).toHaveTextContent("Запишется в станок 1 изменение:");
  expect(writeBar()).toHaveTextContent("Зачистка начала 5,40 → 5,80 мм");
  expect(posts.filter((post) => post.url.endsWith("/write"))).toHaveLength(0);
  await writeBatch();
  await waitFor(() => expect(posts.filter((post) => post.url.endsWith("/write"))).toHaveLength(1));
  expect(posts.find((post) => post.url.endsWith("/write"))!.body.values).toEqual({ strip_front_mm: "5,80" });
});

it("a strip measured equal to the machine drops the older draft with the offset: 5,40 is never written over the reset", async () => {
  const { posts, state } = server();
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  await pickJob(false);  // picked, not written: the plan stands 5,00 + 0,40 = 5,40 as a draft
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Загрузить в станок" })).getByRole("button", { name: "Отмена" }));
  await waitFor(() => expect(screen.getByLabelText("Зачистка начала")).toHaveValue("5,40"));
  const answers = vi.mocked(globalThis.fetch).getMockImplementation()!;
  vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => {
    if (init?.method === "POST" && String(input).endsWith("/corrections")) {
      posts.push({ url: String(input), body: JSON.parse(String(init.body)) });
      return json({ items: [{ offset: "0,00", etk: [], written: "5,00", measured: "5,00" }] });
    }
    return answers(input, init);
  });
  // The server's plan after the offset went back to 0: ETK 5,00 — what the machine holds.
  state.plan = { ...PLAN, rows: PLAN.rows.map((row) => row.key === "strip_front_mm" ? { ...row, offset: "0,00", value: "5,00" } : row) };
  fireEvent.change(await screen.findByLabelText("Зачистка начала: получилось, мм"), { target: { value: "5" } });
  fireEvent.click(screen.getByRole("button", { name: "Записать поправку · 1" }));
  expect(await screen.findByText("Зачистка начала: поправка 0,00 мм")).toBeInTheDocument();
  await waitFor(() => expect(screen.getByLabelText("Зачистка начала")).toHaveValue("5,00"));
  expect(writeBar()).not.toHaveTextContent("5,40");
  fireEvent.click(screen.getByRole("button", { name: "Записать в станок…" }));
  await confirmLoad();
  await waitFor(() => expect(posts.filter((post) => post.url.endsWith("/run"))).toHaveLength(1));
  expect(JSON.stringify(posts.find((post) => post.url.endsWith("/run"))!.body)).not.toContain("5,40");
});

it("after «Завершить» the finished job is not offered again: nothing stays picked and the queue is read again", async () => {
  const { posts, gets, state } = server({ runOpens: true });
  render(<Ob019SettingsPanel inventory="ОБ.019" equipmentId="u19" />);
  await pickJob();
  await waitFor(() => expect(posts).toHaveLength(1));
  const row = () => screen.getByRole("radio", { name: /ГР-0007/ });
  await waitFor(() => expect(row()).toBeDisabled(), { timeout: 4000 });  // the run is on the machine
  const reads = () => gets.filter((url) => url.endsWith("/transfer")).length;
  const before = reads();
  // The machine cut some: the run's poll reads the queue («сделано X из N») again.
  state.run = { ...state.run!, done: 5, counter: 105, stage: "running" };
  await waitFor(() => expect(reads()).toBeGreaterThan(before), { timeout: 5000 });
  state.run = { ...state.run!, done: 12, counter: 112, stage: "closed", closed_at: "2026-11-20T02:00:00+01:00", machine_count: 12 };
  const closedAt = reads();
  await waitFor(() => expect(row()).toBeEnabled(), { timeout: 5000 });
  await waitFor(() => expect(reads()).toBeGreaterThan(closedAt), { timeout: 5000 });
  expect(row()).not.toBeChecked();
  expect(screen.queryByText(/будет передано/)).toBeNull();
  expect(screen.getByRole("button", { name: "Нечего записывать" })).toBeDisabled();
  expect(screen.getByText("выберите задание или провод")).toBeInTheDocument();
}, 20000);

it("«Запомнить для провода» of a job from an instruction waits for «Загрузить в станок»: the machine holds another wire", async () => {
  server();
  vi.spyOn(productionApi, "operationMachineActions").mockResolvedValue(incomingActions());
  render(<Ob019SettingsPanel inventory="ОБ.019" equipmentId="u19" incoming={{ ...incoming, loadRequested: false }} />);
  await screen.findByText(/ГР-0007 · ПВАМ 0,35 · длина/);
  const remember = await screen.findByRole("button", { name: "Запомнить для ПВАМ 0,35" });
  expect(remember).toBeDisabled();
  expect(screen.getByText("сначала «Загрузить в станок»")).toBeInTheDocument();
});

it("a row whose plan failed to load can be picked again to retry", async () => {
  const { gets } = server();
  const answers = vi.mocked(globalThis.fetch).getMockImplementation()!;
  let fail = true;
  vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => {
    if (fail && String(input).includes("/transfer?")) { fail = false; gets.push(decodeURIComponent(String(input))); return json({ detail: "Сервер недоступен" }, 503); }
    return answers(input, init);
  });
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  const row = await screen.findByRole("radio", { name: /ГР-0007/ });
  fireEvent.click(row);
  expect(await screen.findByText(/Сервер недоступен/)).toBeInTheDocument();
  fireEvent.click(row);
  await waitFor(() => expect(gets.filter((url) => url.includes("/transfer?"))).toHaveLength(2));
  await waitFor(() => expect(screen.getByRole("button", { name: "Записать в станок…" })).toBeEnabled(), { timeout: 4000 });
});

it("derives the pull-off mode from the machine values and gives the pull-off for a mode", () => {
  expect(pullMode(5, 5)).toBe("full");
  expect(pullMode(5, 6)).toBe("full");
  expect(pullMode(5, 2.5)).toBe("half");
  expect(pullMode(5, 0)).toBe("none");
  expect(pullMode(5, null)).toBeNull();
  expect(pullFor("full", 5)).toBe(7);
  expect(pullMode(5, 7)).toBe("full");
  expect(pullFor("half", 4.15)).toBe(2.08);
  expect(pullFor("none", 5)).toBe(0);
});

it("rounds half a strip like the server (0,005 up) and caps the full pull-off at 655,35; other values are the operator's own", () => {
  expect(pullFor("half", 4.05)).toBe(2.03);  // 2,025 -> 2,03 (server ROUND_HALF_UP)
  expect(pullFor("half", 0.05)).toBe(0.03);
  expect(pullFor("half", 1.15)).toBe(0.58);  // 1,15 x 0,5 in floats is 0,574999...
  expect(pullFor("full", 654)).toBe(655.35);
  expect(pullMode(4.05, 2.03)).toBe("half");
  expect(pullMode(4.05, 2.02)).toBe("own");
  expect(pullMode(5, 3)).toBe("own");
  expect(pullMode(5, 4.99)).toBe("own");
  expect(pullMode(null, 3)).toBe("own");
});

it("an own pull-off is shown as «своё» and a strip edit leaves it as it is", async () => {
  const { posts } = server({ live: { pull_front_mm: 3 } });
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  const front = await screen.findByRole("radiogroup", { name: "Стягивание начала" });
  await waitFor(() => expect(screen.getByText("своё: 3,00 мм")).toBeInTheDocument());
  expect(within(front).getAllByRole("radio").filter((radio) => radio.getAttribute("aria-checked") === "true")).toEqual([]);
  type("Зачистка начала", "6");
  await writeBatch();
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body).toEqual({ values: { strip_front_mm: "6" }, confirm_state: 102 });
});

it("shows each end's pull-off as a three-way switch read from the machine; a click is a draft, both go in one write", async () => {
  const { posts } = server({ live: { pull_back_mm: 0 } });
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  const front = await screen.findByRole("radiogroup", { name: "Стягивание начала" });
  await waitFor(() => expect(within(front).getByRole("radio", { name: "Полностью" })).toHaveAttribute("aria-checked", "true"));
  const back = screen.getByRole("radiogroup", { name: "Стягивание конца" });
  expect(within(back).getByRole("radio", { name: "Не стягивать" })).toHaveAttribute("aria-checked", "true");
  expect(screen.queryByLabelText("Стягивание начала")).toBe(front);
  expect(screen.getAllByText("5,00 мм").length).toBeGreaterThan(0);
  fireEvent.click(within(front).getByRole("radio", { name: "Наполовину" }));
  expect(within(front).getByRole("radio", { name: "Наполовину" })).toHaveAttribute("aria-checked", "true");
  expect(await screen.findByText("2,50 мм")).toBeInTheDocument();
  // «Полностью» pulls past the strip: strip + 2,00.
  fireEvent.click(within(back).getByRole("radio", { name: "Полностью" }));
  expect(posts).toEqual([]);
  expect(writeBar()).toHaveTextContent("Запишется в станок 2 изменения:");
  await writeBatch();
  await waitFor(() => expect(posts).toHaveLength(1), { timeout: 3000 });
  expect(posts[0].body).toEqual({ values: { pull_front_mm: "2,50", pull_back_mm: "7,00" }, confirm_state: 102 });
});

it("a strip edit takes that end's pull-off with it by the current mode, and the write bar names only the strip", async () => {
  const { posts } = server({ live: { pull_front_mm: 2.5, pull_back_mm: 0 } });
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  const front = await screen.findByLabelText("Зачистка начала");
  await waitFor(() => expect(front).toHaveValue("5,00"));
  type("Зачистка начала", "6");
  // «Без» stays 0: only the strip is a change at that end.
  type("Зачистка конца", "7");
  expect(writeBar()).toHaveTextContent("Запишется в станок 2 изменения:");
  expect(writeBar()).toHaveTextContent("Зачистка начала 5,00 → 6,00 мм");
  expect(writeBar()).not.toHaveTextContent("Стягивание");
  await writeBatch();
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body).toEqual({ values: { strip_front_mm: "6", pull_front_mm: "3,00", strip_back_mm: "7" }, confirm_state: 102 });
});

/** A machine whose write stays «taken» until `release()` and shows up in the control poll one poll late — the order
 *  the real queue gives. The server keeps one open write per machine and refuses a second. */
function slowServer() {
  const posts: { url: string; body: Record<string, unknown> }[] = [];
  const window = machineWindow();
  const commands: (MachineCommand & { values: Record<string, string>; shownFrom: number })[] = [];
  let polls = 0;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = decodeURIComponent(String(input));
    if (init?.method === "POST") {
      const body = JSON.parse(String(init.body));
      posts.push({ url, body });
      if (commands.some((row) => row.status === "taken")) return json({ detail: "На станок уже идёт запись — дождитесь её результата" }, 409);
      commands.unshift({ id: `c${posts.length}`, status: "taken", status_text: "Записывается", tone: "info", purpose: "settings", summary: "Запись",
        fields: [], error: "", created_by: "Оператор Тест", created_at: "2026-11-19T10:00:00+03:00", finished_at: null, values: body.values, shownFrom: polls + 2 });
      return json({ ...commands[0], status: "queued" });
    }
    if (url.endsWith("/control")) {
      polls += 1;
      return json({ ...CONTROL, commands: commands.filter((row) => row.shownFrom <= polls) });
    }
    if (url.endsWith("/transfer")) return json({ choices: [], wires: [] });
    return json(window);
  });
  const release = () => {
    for (const row of commands) {
      if (row.status !== "taken") continue;
      row.status = "done";
      row.finished_at = "2026-11-19T10:00:02+03:00";
      for (const group of window.settings) for (const item of group.fields) {
        if (item.key && item.key in row.values) item.value = Number(row.values[item.key].replace(",", "."));
      }
    }
  };
  return { posts, release };
}

it("while a write is on its way the next one waits: «Записать» is closed until the poll shows it finished", async () => {
  const { posts, release } = slowServer();
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  const length = await screen.findByLabelText("Длина провода");
  await waitFor(() => expect(length).toHaveValue("325,00"));
  type("Длина провода", "326");
  await writeBatch();
  await waitFor(() => expect(posts).toHaveLength(1));
  type("Диаметр провода", "0,82");
  // The first write is on its way: the button is closed, and the bar does not call the new value «written».
  const write = within(writeBar()).getByRole("button", { name: "Записать в станок…" });
  expect(write).toBeDisabled();
  expect(posts).toHaveLength(1);
  release();
  await waitFor(() => expect(write).toBeEnabled(), { timeout: 5000 });
  await writeBatch();
  await waitFor(() => expect(posts).toHaveLength(2), { timeout: 4000 });
  expect(posts[1].body).toEqual({ values: { diameter_mm: "0,82" }, confirm_state: 102 });
  expect(screen.queryByText(/отказ/)).toBeNull();
}, 20000);

it("picking a row only previews: the values stand as a draft, one plan is fetched, nothing goes out before the write", async () => {
  const { posts, gets } = server();
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  const row = await screen.findByRole("radio", { name: /ГР-0007/ });
  fireEvent.click(row);
  await waitFor(() => expect(row).toBeChecked());
  await waitFor(() => expect(writeBar()).toHaveTextContent("Запишется в станок"));
  expect(gets.filter((url) => url.includes("/transfer?group_id"))).toHaveLength(1);
  expect(screen.getByLabelText("Зачистка начала")).toHaveValue("5,40");
  expect(screen.getByLabelText("Зачистка начала").closest(".machine-input")).toHaveClass("is-diff");
  expect(posts).toEqual([]);
  expect(screen.queryByRole("dialog")).toBeNull();
  fireEvent.click(within(writeBar()).getByRole("button", { name: "Записать в станок…" }));
  await confirmLoad();
  await waitFor(() => expect(posts).toHaveLength(1), { timeout: 3000 });
  expect(posts[0].url).toBe("/api/production/machines/card/ОБ.019/run");
});

it("segmented PLC modes are drafts: the last choice goes out once, with the write", async () => {
  const { posts } = server();
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  const mode = await screen.findByRole("radiogroup", { name: "Режим" });
  expect(within(mode).getAllByRole("radio").map((button) => button.textContent)).toEqual(["Пошаговый", "Один цикл", "Автомат"]);
  fireEvent.click(within(mode).getByRole("radio", { name: "Один цикл" }));
  fireEvent.click(within(mode).getByRole("radio", { name: "Пошаговый" }));
  expect(within(mode).getByRole("radio", { name: "Пошаговый" })).toHaveAttribute("aria-checked", "true");
  expect(writeBar()).toHaveTextContent("Режим Автомат → Пошаговый");
  expect(posts).toEqual([]);
  await writeBatch();
  await waitFor(() => expect(posts).toHaveLength(1), { timeout: 3000 });
  expect(posts[0].body).toEqual({ values: { mode: "0" }, confirm_state: 102 });
});

it("nothing saves the wire's setting by itself: only the «Запомнить» button does", async () => {
  const { posts } = server();
  render(<Ob019SettingsPanel inventory="ОБ.019" equipmentId="u19" />);
  await pickJob();
  await waitFor(() => expect(posts).toHaveLength(1));
  await waitFor(() => expect(screen.queryByText("записывается…")).toBeNull(), { timeout: 4000 });
  type("Тираж", "20");
  const write = within(writeBar()).getByRole("button", { name: "Записать в станок…" });
  await waitFor(() => expect(write).toBeEnabled(), { timeout: 4000 });
  fireEvent.click(write);
  await confirmLoad();
  await new Promise((resolve) => setTimeout(resolve, 500));
  expect(posts.map((post) => post.url)).not.toContain("/api/production/equipment-setup/ob019/u19/versions");
});

it("a refused transfer of the job is said in the confirmation and the drafts stay", async () => {
  const { posts } = server({ refuseTransfer: "Станок не в ожидании" });
  render(<Ob019SettingsPanel inventory="ОБ.019" equipmentId="u19" />);
  await pickJob();
  await waitFor(() => expect(posts).toHaveLength(1));
  expect((await screen.findAllByText(/Станок не в ожидании/)).length).toBeGreaterThan(0);
  fireEvent.click(within(screen.getByRole("dialog", { name: "Загрузить в станок" })).getByRole("button", { name: "Отмена" }));
  expect(screen.getByLabelText("Зачистка начала")).toHaveValue("5,40");
  expect(posts.map((post) => post.url)).not.toContain("/api/production/equipment-setup/ob019/u19/versions");
}, 15000);

it("while the machine cuts the drawing is closed with one reason, not a refusal per field", async () => {
  const { posts } = server({ control: { ...CONTROL, state: 103,
    problem: "Записывать можно, когда станок готов и ждёт пуска или тираж готов; сейчас: Работает" } });
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  expect(await screen.findByText("Станок режет — правка после остановки")).toBeInTheDocument();
  expect(screen.getAllByText("Станок режет — правка после остановки")).toHaveLength(1);
  expect(screen.queryByText(/Записывать можно, когда/)).toBeNull();
  expect(screen.getByLabelText("Длина провода")).toBeDisabled();
  expect(screen.getByLabelText("Диаметр провода")).toBeDisabled();
  expect(within(screen.getByRole("radiogroup", { name: "Стягивание начала" })).getByRole("radio", { name: "Наполовину" })).toBeDisabled();
  // The trial table gives way to one line with the reason.
  expect(screen.queryByRole("table", { name: "Проба" })).toBeNull();
  expect(screen.getByText(/когда станок стоит: отрежьте 1–3 шт/)).toBeInTheDocument();
  expect(posts).toEqual([]);
});

it("the card's own live state closes the drawing before this panel's poll sees the run", async () => {
  server();
  const live = { state: { code: 103, text: "Работает", tone: "ok" } } as unknown as Parameters<typeof Ob019SettingsPanel>[0]["live"];
  render(<Ob019SettingsPanel inventory="ОБ.019" live={live} />);
  expect(await screen.findByText("Станок режет — правка после остановки")).toBeInTheDocument();
  await waitFor(() => expect(screen.getByLabelText("Длина провода")).toHaveValue("325,00"));
  expect(screen.getByLabelText("Длина провода")).toBeDisabled();
});

const OPEN_RUN: MachineRun = { id: "w1", kind: "cutting", label: "ГР-0007 · ПВАМ 0,35 · 325,00 мм", group_id: "g9", length_mm: "150",
  job_id: null, quantity: 120, write: { status: "done", status_text: "Записано", tone: "ok", error: "" },
  verified_at: "2026-11-20T01:30:00+01:00", closed_at: null, closed_why: "", machine_count: null, closed_reset: false,
  created_by: "Оператор Тест", created_at: "2026-11-20T01:30:00+01:00", stage: "ready", counter_start: 523, counter: 570, done: 47,
  reset: false, state: 102, alarm: 0, total_set: 643 };

it("the queue is closed while a job is on the machine: the job changes after «Новый тираж»", async () => {
  server({ run: OPEN_RUN });
  render(<Ob019SettingsPanel inventory="ОБ.019" equipmentId="u19" />);
  expect(await screen.findByText("сменить задание — после «Стоп по сети» и «Новый тираж»")).toBeInTheDocument();
  const queue = await screen.findByRole("radiogroup", { name: "Очередь станка" });
  for (const radio of within(queue).getAllByRole("radio")) expect(radio).toBeDisabled();
});

it("a different active run blocks confirmation and offers its card", async () => {
  const { posts } = server({ run: OPEN_RUN });
  render(<Ob019SettingsPanel inventory="ОБ.019" equipmentId="u19" incoming={incoming} />);
  const dialog = await screen.findByRole("dialog", { name: "Загрузить в станок" });
  expect(within(dialog).getByText(`На станке идёт задание ${OPEN_RUN.label} — сначала завершите или прервите его`)).toBeVisible();
  expect(within(dialog).getByRole("button", { name: "Подтвердить загрузку" })).toBeDisabled();
  expect(posts).toEqual([]);
  fireEvent.click(within(dialog).getByRole("button", { name: "К заданию на станке" }));
  expect(screen.queryByRole("dialog", { name: "Загрузить в станок" })).not.toBeInTheDocument();
  expect(screen.getByLabelText("Текущее задание")).toHaveFocus();
  expect(screen.getByRole("button", { name: "Завершить" })).toBeVisible();
});

it.each([false, true])("incoming same-job quantity sends the remaining pieces and keeps raw staged edits (marking: %s)", async (withMarking) => {
  const run = { ...OPEN_RUN, group_id: "g1", length_mm: "325" };
  const confirmation = { ...CONFIRMATION, expected_active_run_id: run.id };
  const plan: TransferPlan = { ...PLAN, ...confirmation, marking: withMarking ? { mode: "none", mode_label: "Без",
    source: "ЭТК", rows: [{ key: "marking", label: "Маркировка", value: "Выкл" }], warnings: [], blocking: [] } : null };
  const { posts, window } = server({ run, plan, live: { length_mm: 326 } });
  if (withMarking) window.settings.push({ title: "Маркировка", fields: [field("Маркировка", "marking", true, "", "bit0")] });
  vi.spyOn(productionApi, "operationMachineActions").mockResolvedValue(incomingActions());
  render(<Ob019SettingsPanel inventory="ОБ.019" equipmentId="u19" incoming={incoming} />);
  const initial = await screen.findByRole("dialog", { name: "Загрузить в станок" });
  fireEvent.click(within(initial).getByRole("button", { name: "Отмена" }));
  const total = screen.getByLabelText("Тираж");
  fireEvent.change(total, { target: { value: "150" } });
  fireEvent.keyDown(total, { key: "Enter" });
  const preview = await screen.findByRole("dialog", { name: "Загрузить в станок" });
  expect(within(preview).queryByRole("rowheader", { name: "Длина провода" })).toBeNull();
  expect(within(preview).queryByRole("rowheader", { name: "Зачистка начала" })).toBeNull();
  fireEvent.click(within(preview).getByRole("button", { name: "Отмена" }));
  const back = screen.getByLabelText("Зачистка конца");
  fireEvent.change(back, { target: { value: "6" } });
  fireEvent.keyDown(back, { key: "Enter" });
  expect(posts).toEqual([]);
  await confirmLoad();
  await confirmOver();
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body).toMatchObject({ kind: "cutting", group_id: "g1", length_mm: "325",
    values: { total_set: "103", strip_back_mm: "6" }, ...confirmation, over_confirm: 95 });
  expect(posts[0].body.values).toEqual({ total_set: "103", strip_back_mm: "6", pull_back_mm: "8,00",
    ...(withMarking ? { marking: "0" } : {}) });
});

it.each([
  { label: "Тираж", staged: "150", restored: "120", values: { total_set: "73" }, over: 65 },
  { label: "Длина провода", staged: "330", restored: "326", values: { length_mm: "326" }, over: 0 },
  { label: "Зачистка начала", staged: "6", restored: "5", values: { strip_front_mm: "5", pull_front_mm: "7,00" }, over: 0 },
])("restoring staged $label to its live value rebuilds the pending same-job request", async ({ label, staged, restored, values, over }) => {
  const run = { ...OPEN_RUN, group_id: "g1", length_mm: "325" };
  const confirmation = { ...CONFIRMATION, expected_active_run_id: run.id };
  const { posts } = server({ run, plan: { ...PLAN, ...confirmation }, live: { length_mm: 326, pull_front_mm: 7 } });
  vi.spyOn(productionApi, "operationMachineActions").mockResolvedValue(incomingActions());
  render(<Ob019SettingsPanel inventory="ОБ.019" equipmentId="u19" incoming={incoming} />);
  const initial = await screen.findByRole("dialog", { name: "Загрузить в станок" });
  fireEvent.click(within(initial).getByRole("button", { name: "Отмена" }));
  const input = screen.getByLabelText(label);
  fireEvent.change(input, { target: { value: staged } });
  fireEvent.keyDown(input, { key: "Enter" });
  const preview = await screen.findByRole("dialog", { name: "Загрузить в станок" });
  fireEvent.click(within(preview).getByRole("button", { name: "Отмена" }));
  fireEvent.change(input, { target: { value: restored } });
  fireEvent.keyDown(input, { key: "Enter" });
  await screen.findByRole("dialog", { name: "Загрузить в станок" });
  expect(input).toHaveValue(restored);
  expect(posts).toEqual([]);
  await confirmLoad();
  if (over) await confirmOver();
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body).toEqual({ kind: "cutting", group_id: "g1", length_mm: "325", values,
    ...confirmation, ...(over ? { over_confirm: over } : {}), confirm_state: 102 });
});

it("with a job open «Тираж» requires confirmation of the pieces left and the active run", async () => {
  const confirmation = { expected_source: { ...CONFIRMATION.expected_source, group_id: "g9", length_mm: "150" }, expected_active_run_id: "w1" };
  const { posts } = server({ run: OPEN_RUN, plan: { ...PLAN, group_id: "g9", length_mm: "150", ...confirmation } });
  render(<Ob019SettingsPanel inventory="ОБ.019" live={{ ...LIVE, state: { code: 102, text: "Готов, ждёт пуска", tone: "ok" as const } }} />);
  const tirazh = await screen.findByLabelText("Тираж");
  await waitFor(() => expect(tirazh).toHaveValue("120"));
  expect(screen.getByText("сделано 47 · осталось 73")).toBeInTheDocument();
  fireEvent.change(tirazh, { target: { value: "40" } });
  fireEvent.keyDown(tirazh, { key: "Enter" });
  expect(await screen.findByText("отказ: уже сделано 47 — тираж больше")).toBeInTheDocument();
  fireEvent.change(tirazh, { target: { value: "150" } });
  fireEvent.keyDown(tirazh, { key: "Enter" });
  expect(posts).toEqual([]);
  fireEvent.click(await screen.findByRole("button", { name: "Записать в станок…" }));
  await confirmLoad();
  await waitFor(() => expect(posts).toHaveLength(1));
  // Nothing picked after the card was opened: the edit goes as the open job's run (its target follows, «Пуск» stays
  // allowed). 150 for the job, 47 done: the machine is asked for 103 more (target = counter + 103 = start + 150).
  expect(posts[0]).toEqual({ url: "/api/production/machines/card/ОБ.019/run",
    body: { kind: "cutting", group_id: "g9", length_mm: "150", values: { total_set: "103" }, ...confirmation, confirm_state: 102 } });
});

it("a «Тираж» of the open job without the machine counter is not written: how many are done is unknown", async () => {
  const { posts } = server({ run: { ...OPEN_RUN, stage: "nolink", done: null, counter: null } });
  render(<Ob019SettingsPanel inventory="ОБ.019" live={{ ...LIVE, state: { code: 102, text: "Готов, ждёт пуска", tone: "ok" as const } }} />);
  const tirazh = await screen.findByLabelText("Тираж");
  await waitFor(() => expect(tirazh).toHaveValue("120"));
  fireEvent.change(tirazh, { target: { value: "150" } });
  fireEvent.keyDown(tirazh, { key: "Enter" });
  fireEvent.click(await screen.findByRole("button", { name: "Записать в станок…" }));
  expect(await screen.findByText("Счётчик станка не прочитан — повторите, когда станок на связи")).toBeInTheDocument();
  expect(posts).toEqual([]);
});

it.each([false, true])("same-run confirmation keeps supplied sizes; a conflict refresh revalidates missing sizes (%s)", async (conflict) => {
  const plan: TransferPlan = { ...PLAN, group_id: "g9", length_mm: "150", expected_active_run_id: OPEN_RUN.id,
    expected_source: { ...CONFIRMATION.expected_source, group_id: "g9", length_mm: "150" },
    rows: [...PLAN.rows, { key: "strip_back_mm", label: "Зачистка конца", unit: "мм", nominal: null,
      value: null, live: "6,00", offset: "0,00", source: "Нет данных" }], blocking: ["Зачистка конца"] };
  const { posts, state } = server({ run: OPEN_RUN, plan, live: { length_mm: 326 } });
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  const total = await screen.findByLabelText("Тираж");
  await waitFor(() => expect(total).toHaveValue("120"));
  fireEvent.change(total, { target: { value: "150" } });
  fireEvent.keyDown(total, { key: "Enter" });
  fireEvent.click(await screen.findByRole("button", { name: "Записать в станок…" }));
  const dialog = await screen.findByRole("dialog", { name: "Загрузить в станок" });
  expect(within(dialog).queryByRole("rowheader", { name: "Длина провода" })).toBeNull();
  expect(within(dialog).queryByRole("rowheader", { name: "Зачистка начала" })).toBeNull();
  expect(posts).toEqual([]);
  if (conflict) state.plan = { ...plan, expected_source: { ...plan.expected_source!, plan_hash: "b".repeat(64) } };
  await confirmLoad();
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body.values).toEqual({ total_set: "103" });
  if (conflict) {
    await within(dialog).findByText(/План загрузки изменился.*подтвердите загрузку ещё раз/);
    expect(within(dialog).getByText("Не заданы параметры: Зачистка конца")).toBeVisible();
    expect(within(dialog).getByRole("button", { name: "Подтвердить загрузку" })).toBeDisabled();
    expect(posts).toHaveLength(1);
  }
});

it("a submitted load cannot be dismissed before the POST result settles", async () => {
  const { posts } = server();
  const base = vi.mocked(globalThis.fetch).getMockImplementation()!;
  let release!: () => void;
  vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => {
    if (init?.method === "POST" && String(input).endsWith("/run")) await new Promise<void>(resolve => { release = resolve; });
    return base(input, init);
  });
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  await pickJob(false);
  await confirmLoad();
  const dialog = screen.getByRole("dialog", { name: "Загрузить в станок" });
  expect(within(dialog).getByRole("button", { name: "Отмена" })).toBeDisabled();
  fireEvent.keyDown(dialog, { key: "Escape" });
  expect(dialog).toBeVisible();
  await act(async () => release());
  await waitFor(() => expect(posts).toHaveLength(1));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Загрузить в станок" })).toBeNull());
});

it("the hand-wire picker is closed while a job is open: a wire over it would be counted into the job", async () => {
  const { posts } = server({ run: OPEN_RUN });
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  await screen.findByRole("radiogroup", { name: "Очередь станка" });
  openWireTab();
  expect(await screen.findByText("Сменить провод — «Новый тираж»")).toBeInTheDocument();
  expect(screen.getByRole("combobox", { name: "Провод" })).toBeDisabled();
  expect(posts).toEqual([]);
});

it("a «Тираж» typed while the job waits for a missing size goes with the job instead of the job's own quantity", async () => {
  const plan: TransferPlan = { ...PLAN, rows: [...PLAN.rows, { key: "strip_back_mm", label: "Зачистка конца", unit: "мм",
    nominal: null, source: "Нет данных", offset: "0,00", value: null, live: "5,00" }], blocking: ["Зачистка конца"] };
  const { posts } = server({ plan });
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  fireEvent.click(await screen.findByRole("radio", { name: /ГР-0007/ }));
  await screen.findByText(/В ЭТК не задано: Зачистка конца/);
  type("Тираж", "20");
  type("Зачистка конца", "6");
  await waitFor(() => expect(within(writeBar()).getByRole("button", { name: "Записать в станок…" })).toBeEnabled());
  fireEvent.click(within(writeBar()).getByRole("button", { name: "Записать в станок…" }));
  await confirmLoad();
  await confirmOver();
  await waitFor(() => expect(posts).toHaveLength(1));
  expect((posts[0].body.values as Record<string, string>).total_set).toBe("20");
});

it("without a link a draft can be prepared, but the write is closed with one reason and the trial waits for the link", async () => {
  const { posts } = server();
  render(<Ob019SettingsPanel inventory="ОБ.019" old pult />);
  await waitFor(() => expect(screen.getByLabelText("Длина провода")).toHaveValue("325,00"));
  expect(screen.queryByText("✓ на станке")).toBeNull();
  type("Длина провода", "330");
  expect(within(screen.getByLabelText("Длина провода").closest(".machine-input") as HTMLElement).getByText("было 325,00")).toBeInTheDocument();
  expect(writeBar()).toHaveTextContent("Запишется в станок 1 изменение:");
  expect(within(writeBar()).getByRole("button", { name: "Записать в станок…" })).toBeDisabled();
  expect(within(writeBar()).getByText("Запись — когда станок на связи")).toBeInTheDocument();
  expect(screen.getByText(/когда станок на связи: поправка считается/)).toBeInTheDocument();
  expect(posts).toEqual([]);
});

it("known speed fields remain on the main card and unknown registers stay hidden", async () => {
  const { window, posts } = server();
  window.settings.find((group) => group.title === "Скорости")!.fields.push(field("Подача провода", "speed_feed", 25, "", "u16"));
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  const speed = await screen.findByLabelText("Подача провода");
  expect(speed.closest("details")).not.toBeNull();
  fireEvent.click(screen.getByText(/Скорости/, { selector: "summary" }));
  type("Подача провода", "30");
  await writeBatch();
  await waitFor(() => expect(posts[0].body.values).toEqual({ speed_feed: "30" }));
  expect(screen.queryByText("только просмотр")).toBeNull();
});

it("clamps an overrun to zero and requires confirmation before a new batch", async () => {
  const { posts } = server();
  render(<Ob019SettingsPanel inventory="ОБ.019" live={{ ...LIVE, job: { ...LIVE.job, total_set: 2050, total_finished: 2056 } }} />);
  await waitFor(() => expect(screen.getByLabelText("Тираж")).toHaveValue("0"));
  expect(screen.queryByText(/−6|-6/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Новый тираж" }));
  const dialog = await screen.findByRole("dialog", { name: "Новый тираж" });
  expect(within(dialog).getByText(/Общий счётчик станка сохранится/)).toBeVisible();
  expect(posts).toEqual([]);
  fireEvent.click(within(dialog).getByRole("button", { name: "Отмена" }));
  expect(posts).toEqual([]);
  fireEvent.click(screen.getByRole("button", { name: "Новый тираж" }));
  fireEvent.click(within(screen.getByRole("dialog", { name: "Новый тираж" })).getByRole("button", { name: "Подтвердить новый тираж" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0]).toEqual({ url: "/api/production/machines/card/ОБ.019/run/reset", body: { expected_active_run_id: null, confirm_state: 102 } });
});

it("new batch offers zeroing the counter in the same single confirmation", async () => {
  const { posts } = server();
  render(<Ob019SettingsPanel inventory="ОБ.019" live={{ ...LIVE, job: { ...LIVE.job, total_set: 2058, total_finished: 2056, batch_finished: 6 } }} />);
  fireEvent.click(await screen.findByRole("button", { name: "Новый тираж" }));
  const dialog = await screen.findByRole("dialog", { name: "Новый тираж" });
  const zero = within(dialog).getByRole("checkbox", { name: /^Обнулить счётчик \(сделано 2\D?056\)$/ });
  expect(zero).not.toBeChecked();
  fireEvent.click(zero);
  expect(within(dialog).getByText("Сделано 2056 → 0, пучок 6 → 0")).toBeVisible();
  expect(within(dialog).queryByText(/Общий счётчик станка сохранится/)).toBeNull();
  expect(posts).toEqual([]);
  fireEvent.click(within(dialog).getByRole("button", { name: "Подтвердить новый тираж" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0]).toEqual({ url: "/api/production/machines/card/ОБ.019/run/reset", body: {
    expected_active_run_id: null, confirm_state: 102, reset_counters: true, seen_total: 2056, seen_batch: 6 } });
});

it("new-batch confirmation stays bound to the run shown when opened", async () => {
  const current = { ...OPEN_RUN };
  const originalId = current.id;
  const { posts } = server({ run: current });
  render(<Ob019SettingsPanel inventory="ОБ.019" />);
  await screen.findByRole("status", { name: "Задание на станке" });
  fireEvent.click(screen.getByRole("button", { name: "Новый тираж" }));
  const dialog = await screen.findByRole("dialog", { name: "Новый тираж" });
  const originalText = within(dialog).getByText(/Результат сохранится в журнале/).textContent;
  current.id = "another-run";
  current.label = "Другое задание";
  await waitFor(() => expect(screen.getByRole("status", { name: "Задание на станке" })).toHaveTextContent("Другое задание"), { timeout: 4000 });
  expect(within(dialog).getByText(/Результат сохранится в журнале/).textContent).toBe(originalText);
  fireEvent.click(within(dialog).getByRole("button", { name: "Подтвердить новый тираж" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body.expected_active_run_id).toBe(originalId);
});

const IDLE = { ...LIVE, state: { code: 102, text: "Готов, ждёт пуска", tone: "ok" as const } };

it("a «Тираж» change of an already open wire run goes as pieces (total − done), not as the total", async () => {
  const wireRun: MachineRun = { ...OPEN_RUN, kind: "wire", wire: "ПВАМ 0,50", group_id: null, length_mm: "325", quantity: 120 };
  const { posts } = server({ run: wireRun });
  render(<Ob019SettingsPanel inventory="ОБ.019" live={IDLE} />);
  const tirazh = await screen.findByLabelText("Тираж");
  await waitFor(() => expect(tirazh).toHaveValue("120"));
  type("Тираж", "150");
  fireEvent.click(await screen.findByRole("button", { name: "Записать в станок…" }));
  await confirmLoad();
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body).toMatchObject({ kind: "wire", wire: "ПВАМ 0,50" });
  expect((posts[0].body.values as Record<string, string>).total_set).toBe("103");
}, 10000);

it("a plan value reverted to the machine's is sent as the machine's, not overridden by the plan", async () => {
  const { posts } = server({ live: { strip_front_mm: 4 } });
  render(<Ob019SettingsPanel inventory="ОБ.019" live={IDLE} />);
  fireEvent.click(await screen.findByRole("radio", { name: /ГР-0007/ }));
  await waitFor(() => expect(screen.getByLabelText("Зачистка начала")).toHaveValue("5,40"), { timeout: 4000 });
  type("Зачистка начала", "4");
  await waitFor(() => expect(screen.getByLabelText("Зачистка начала")).toHaveValue("4"));
  const write = screen.getByRole("button", { name: "Записать в станок…" });
  await waitFor(() => expect(write).toBeEnabled(), { timeout: 4000 });
  fireEvent.click(write);
  const dialog = await screen.findByRole("dialog", { name: "Загрузить в станок" }, { timeout: 4000 });
  expect(within(dialog).queryByText("Зачистка начала")).toBeNull();  // not a difference to show
  await confirmLoad();
  await waitFor(() => expect(posts).toHaveLength(1));
  expect((posts[0].body.values as Record<string, string>).strip_front_mm).toBe("4");
}, 10000);

it("once the open run holds the typed «Тираж», the draft is spent and does not hold «Пуск»", async () => {
  const pending = vi.fn();
  const { posts, state } = server({ run: OPEN_RUN });
  render(<Ob019SettingsPanel inventory="ОБ.019" live={IDLE} onPending={pending} />);
  const tirazh = await screen.findByLabelText("Тираж");
  await waitFor(() => expect(tirazh).toHaveValue("120"));
  type("Тираж", "150");
  fireEvent.click(await screen.findByRole("button", { name: "Записать в станок…" }));
  await confirmLoad();
  await waitFor(() => expect(posts).toHaveLength(1));
  state.run = { ...OPEN_RUN, quantity: 150 };
  await waitFor(() => expect(pending).toHaveBeenLastCalledWith(0), { timeout: 8000 });
}, 15000);
