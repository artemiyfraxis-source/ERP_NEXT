import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { productionApi, type VswrTaskListItem, type VswrTaskOverview } from "./api";
import { qualityApi } from "./qualityApi";
import { VnaBench } from "./VnaBench";
import { VnaBatch } from "./VnaConsole";
import { VerdictBoard, nextSerial } from "./VnaWizard";
import { vnaBenchApi, type VnaBenchItem, type VnaBenchPlan, type VnaBenchSession, type VnaBenchState, type VnaBenchTarget } from "./vnaBenchApi";

/* Рабочее место ВАЦ без шагов (владелец 02.12.2026): сеанс → «Что меряем» сверху → одна главная кнопка по состоянию
   («Открыть сеанс» → «Откалибровать АКМ» → «Измерить» → «Измерить следующее» / «Паспорт») → результат с графиком. */

/* Очередь стенда — свой блок со своим тестом (VnaQueue.test.tsx): здесь она пуста. */
vi.mock("./vnaQueueApi", () => ({ loadVnaQueue: async () => ({ generated_at: "", waiting_total: 0, tasks: [], instruments: [] }) }));
const lamp = (text: string) => waitFor(() => expect(document.querySelector(".vb-lamp")).toHaveTextContent(text));
afterEach(() => { vi.restoreAllMocks(); });
beforeEach(() => {
  vi.spyOn(vnaBenchApi, "targets").mockResolvedValue({ targets: [] });
  // Selecting an object puts its screen on the VNA (preview): by default it answers the state as it is.
  vi.spyOn(vnaBenchApi, "preview").mockImplementation(() => vnaBenchApi.state());
});

const passed = [{ key: "calibration" as const, status: "passed" as const, result_text: null, refusal: null, finished_at: "2026-12-01T10:00:00+01:00" }];
const pending = [{ ...passed[0], status: "pending" as const, finished_at: null }];
const profile = { kind: "adapter", start_mhz: 1, stop_mhz: 18000, points: 2001, power_dbm: -5, ifbw_hz: 1000 };
const session = (extra: Partial<VnaBenchSession> = {}): VnaBenchSession => ({
  id: "s1", version: 7, status: "open", state: "ready", owned: true, error: null, started_at: "2026-12-01T09:50:00+01:00",
  operator: "Контролёр", steps: passed, command: null, items: [], checks: [], profile, ...extra,
});
const noCalibration = { valid: false, calibrated_at: null, valid_until: null, reason: null, temperatures: null };
const state = (extra: Partial<VnaBenchState> = {}): VnaBenchState => ({
  device: {
    pc_name: "ОТК-121", agent_online: true, agent_version: "2.10.0", instrument_number: "СИ.002", instrument_id: "si-002",
    model: "Planar S50180", serial: "26030095", s2vna_ready: true, warmup_min: 95, temperatures: null,
    acm: { model: "ACM2520", serial: "26140008" }, refusal: null, read_at: null,
  },
  calibration: { valid: true, calibrated_at: "2026-12-01T10:00:00+01:00", valid_until: "2026-12-01T14:00:00+01:00", reason: null, temperatures: null },
  due: [{ kind: "weekly", due_at: null, last_at: null, status: "due" }],
  session: session(),
  ...extra,
});
const kb: VnaBenchTarget = { kind: "assembly", task_id: "t1", task_number: "ПЗ-0083", position: 3, serial: "FRX.831К.КБ1.3",
  name: "Кабельная сборка SMA-Male to SMA-Male RG58C/U 500mm", item: "КБ1" };
const plan: VnaBenchPlan = {
  screen_name: "ОТК — кабельная сборка", band_mhz: [10, 6000], points: 667, ifbw_hz: 1000, power_dbm: -5, traces: [],
  norm_vswr: 1.45, norm_source: "ЭТК 831К.КБ1", uncertainty: 0.03, connection_hint: "Изделие FRX.831К.КБ1.3: сторона А — к порту 1, сторона Б — к порту 2",
  refusal: null,
};
const task: VswrTaskListItem = { id: "t1", number: "ПЗ-0083", name: kb.name, item: "КБ1", project: "831К.", quantity: 4, status: "Запущено",
  norm: { status: "ok", vswr_max: 1.45, source: "ЭТК" }, control: { mode: "all", every: null }, required: { total: 4, measured: 2 } };
const serial = (position: number, measured: boolean) => ({
  position, serial_id: `sr${position}`, serial_number: `ПЗ-0083-000${position}`, factory_number: `FRX.831К.КБ1.${position}`,
  status: "В работе", attempts: measured ? 1 : 0, in_sample: true, passport_available: measured,
  latest: measured ? { id: `m${position}`, verdict: "pass", max_vswr: 1.4 } as unknown as VswrTaskOverview["serials"][number]["latest"] : null,
});
const overview: VswrTaskOverview = {
  task: { id: "t1", number: "ПЗ-0083", name: kb.name, quantity: 4, project: "831К.", item: "КБ1" },
  etk: { item_index: "831К.КБ1", revision: 2, current_revision: 2 },
  norm: { status: "ok", reason: "", vswr_max: 1.45, band_mhz: [10, 6000], length_m: 1, cable: "RG-58 C/U",
    ends: [{ side: "A", article: "SMA-C58P" }, { side: "B", article: "SMA-C58P" }], loss: { status: "ok", loss_max_db: 2.3 } },
  control: { mode: "all", every: null }, required: { total: 4, measured: 2 },
  serials: [serial(1, true), serial(2, true), serial(3, false), serial(4, false)],
};
/** Изделие № 3 (его и меряет стенд) принято ОТК: сервер выдаёт его паспорт. */
const issued: VswrTaskOverview = { ...overview, serials: overview.serials.map((row) => row.position === 3 ? { ...row, passport_available: true } : row) };
const border = (decision: boolean): VnaBenchItem => ({
  id: "i1", version: 7, target: kb, plan, connections_total: 2,
  connections: [{ no: 1, status: "passed", max_vswr: 1.46, max_mhz: 4890, measured_at: null },
    { no: 2, status: decision ? "passed" : "pending", max_vswr: decision ? 1.47 : null, max_mhz: decision ? 4900 : null, measured_at: null }],
  trace: [{ mhz: 10, vswr: 1.02 }, { mhz: 4890, vswr: 1.46 }, { mhz: 6000, vswr: 1.3 }],
  verdict: { code: "border", worst_vswr: 1.47, worst_mhz: 4900, norm_vswr: 1.45, uncertainty: 0.03, reason: null, final: false,
    decision_needed: decision },
  refusal: null, recorded_at: null, recorded_to: null,
});
const passedItem = (target: VnaBenchTarget = kb): VnaBenchItem => ({ ...border(false), target, connections: [border(false).connections[0]],
  verdict: { code: "pass", worst_vswr: 1.31, worst_mhz: 4890, norm_vswr: 1.45, uncertainty: 0.03, reason: "Соответствует норме ЭТК", final: true } });

/** Choices for «Своя сборка» as the server gives them (02.12.2026): kinds of connectors, cable types with the type card. */
const ADHOC_CHOICES = {
  connectors: [
    { article: "SMA-male (общий стандарт)", name: "", series: "SMA", gender: "вилка", angle: "прямой", mount: "на кабель", maker: "общий стандарт",
      wires: [], cable_types: [], generic: true, vswr_text: "", vswr: null, max_ghz: 12.4 },
    { article: "SMA-C316P", name: "Вилка SMA", series: "SMA", gender: "вилка", angle: "прямой", mount: "на кабель", maker: "RUICHI",
      wires: ["RG-316"], cable_types: ["RG-316"], generic: false, vswr_text: "1,35", vswr: 1.35, max_ghz: 6 },
    { article: "SMA-C174P", name: "Вилка SMA", series: "SMA", gender: "вилка", angle: "прямой", mount: "на кабель", maker: "RUICHI",
      wires: ["RG-174"], cable_types: ["RG-174"], generic: false, vswr_text: "1,35", vswr: 1.35, max_ghz: 6 },
  ], cables: ["RG-174", "RG-316"], maker_cables: ["RG-316 Baltic Signal BS3036"],
  cable_types: [{ type: "RG-174", generic: "RG-174", cards: [] },
    { type: "RG-316", generic: "RG-316", cards: [{ name: "RG-316 Baltic Signal BS3036", maker: "Baltic Signal", article: "BS3036" }] }],
};

/** Opens a picker and chooses the row whose text matches. */
function pick(button: HTMLElement, row: string | RegExp) {
  fireEvent.click(button);
  const list = screen.getByRole("listbox");
  const option = within(list).getAllByRole("option").find((item) => typeof row === "string"
    ? item.textContent?.startsWith(row) : row.test(item.textContent ?? ""));
  if (!option) throw new Error(`нет строки ${String(row)}`);
  fireEvent.mouseDown(option);
}

it("finds the next unmeasured item of the task, round the end", () => {
  expect(nextSerial(overview.serials, 3)?.position).toBe(4);
  expect(nextSerial(overview.serials, 4)?.position).toBe(3);
});

it("after the session the one main button calibrates, before anything is chosen; the console says how to connect the АКМ", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: pending }), calibration: noCalibration }));
  const run = vi.spyOn(vnaBenchApi, "runStep").mockResolvedValue(state());
  render(<VnaBench canEdit />);
  expect(await screen.findByRole("region", { name: "Что меряем" })).toBeInTheDocument();
  expect(screen.queryByRole("list", { name: "Шаги работы на ВАЦ" })).not.toBeInTheDocument();
  const action = screen.getByRole("region", { name: "Действие" });
  await lamp("Нужна калибровка");
  expect(within(action).getByText(/Подключите АКМ к концам обоих кабелей/)).toBeInTheDocument();
  expect(within(action).getByText(/Сетка 1–18 000 МГц · 2 001 точек · −5 дБм/)).toBeInTheDocument();
  fireEvent.click(screen.getByLabelText("Разъёмы осмотрены и почищены"));
  fireEvent.click(within(action).getByRole("button", { name: "Откалибровать АКМ" }));
  await waitFor(() => expect(run).toHaveBeenCalledWith("s1", 7, "calibration"));
});

it("picks an ОТК item by project, КБ and factory number in one row; then shows the ETK profile and the item picker", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  vi.spyOn(productionApi, "vswrTasks").mockResolvedValue({ tasks: [task, { ...task, id: "t9", project: "708К.", control: { mode: "none", every: null } }] });
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue(overview);
  const planned = vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Из ОТК" }));
  const project = await screen.findByLabelText("Проект");
  // 708К. без контроля КСВН в выборе нет.
  expect(within(project).getAllByRole("option").map((option) => option.textContent)).toEqual(["Выберите проект", "831К."]);
  fireEvent.change(project, { target: { value: "831К." } });
  fireEvent.change(screen.getByLabelText("КБ"), { target: { value: "t1" } });
  await waitFor(() => expect(screen.getByLabelText("Изделие")).toBeEnabled());
  fireEvent.change(screen.getByLabelText("Изделие"), { target: { value: "3" } });
  await waitFor(() => expect(planned).toHaveBeenCalledWith("s1", { ...kb, item: "КБ1" }));
  await waitFor(() => expect(document.querySelector(".vb-item")).toHaveTextContent(/Проект831К\.КБКБ1Норма КСВН≤ 1,45Полоса10–6 000 МГцИзмерено2 из 4/));
  // what the field row has no room for stays in the settings
  for (const text of ["КабельRG-58 C/U, 1,0 м", "Норма поЭТК 831К.КБ1", "Затухание≤ 2,3 дБ"]) expect(document.querySelector(".vna-settings-row")).toHaveTextContent(text);
  expect(screen.queryByRole("region", { name: "Что меряем" })).not.toBeInTheDocument();   // chosen: the chart takes its place
  const action = screen.getByRole("region", { name: "Действие" });
  expect(within(action).getByRole("button", { name: "Измерить" })).toBeEnabled();
  expect(within(action).getByRole("table")).toHaveTextContent(/А.+1Б.+2$/);   // side, what to screw it on, port
  expect(document.querySelector(".vb-facts")).toHaveTextContent("Калибровкадо 14:00");
});

// 08.12.2026 (ревью #1260): одна запись — одни слова. Старый «на границе» (до 04.12.2026) в выборе изделия, на плитках КБ и в
// «Прошлый замер» — по состоянию серии (`vswrLegacyBorder`): открыта — «нужен новый замер», перемер тоже на границе — «ждёт
// решения контролёра»; «годен» и «на границе» для такой серии не пишутся.
it("words a legacy border item by the state of its series in the item picker, the КБ tiles and «Прошлый замер»", async () => {
  const legacy = (position: number, repeat: boolean) => ({ ...serial(position, true), attempts: repeat ? 2 : 1,
    latest: { id: `m${position}`, verdict: "border", max_vswr: 1.46, max_vswr_mhz: 4890, repeat_of: repeat ? "m0" : null,
      measured_at: "2026-12-01T10:00:00+01:00" } as unknown as VswrTaskOverview["serials"][number]["latest"] });
  const withLegacy: VswrTaskOverview = { ...overview, serials: [serial(1, true), legacy(2, true), legacy(3, false), serial(4, false)] };
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  vi.spyOn(productionApi, "vswrTasks").mockResolvedValue({ tasks: [task] });
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue(withLegacy);
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Из ОТК" }));
  fireEvent.change(await screen.findByLabelText("Проект"), { target: { value: "831К." } });
  fireEvent.change(screen.getByLabelText("КБ"), { target: { value: "t1" } });
  await waitFor(() => expect(screen.getByLabelText("Изделие")).toBeEnabled());
  const options = within(screen.getByLabelText("Изделие")).getAllByRole("option").map((option) => option.textContent ?? "");
  expect(options.find((text) => text.includes("КБ1.2"))).toMatch(/ждёт решения контролёра, КСВН 1,46/);
  expect(options.find((text) => text.includes("КБ1.3"))).toMatch(/нужен новый замер, КСВН 1,46/);
  fireEvent.change(screen.getByLabelText("Изделие"), { target: { value: "3" } });
  const tiles = await screen.findByRole("region", { name: "Изделия КБ1" });
  expect(within(tiles).getByText("Нужен новый замер")).toHaveClass("tone-warn");
  expect(within(tiles).getByText("Ждёт решения контролёра")).toHaveClass("tone-warn");
  expect(within(tiles).getAllByText("Годен")).toHaveLength(1);   // only the pass of position 1
  expect(await screen.findByText(/^Прошлый замер: Нужен новый замер, КСВН 1,46/)).toBeInTheDocument();
  expect(screen.queryByText(/на границе/i)).not.toBeInTheDocument();
});

it("preselects «Из ОТК» from the ОТК link with the profile by the ETK and offers the calibration", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: pending }), calibration: noCalibration }));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [kb] });
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue(overview);
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  render(<VnaBench canEdit otkSerial="FRX.831К.КБ1.3" />);
  await waitFor(() => expect(document.querySelector(".vb-item")).toHaveTextContent("Проект831К."));
  const piece = within(await screen.findByRole("region", { name: "Изделия КБ1" })).getByRole("button", { name: /^FRX\.831К\.КБ1\.3/ });
  expect(piece).toHaveAttribute("aria-pressed", "true");
  expect(piece).toHaveTextContent("на стенде");
  expect(screen.getByRole("button", { name: "Откалибровать АКМ" })).toBeInTheDocument();
});

it("builds an own assembly with the two-step pickers: the norm line, picked without a button, then «Измерить»", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  vi.spyOn(vnaBenchApi, "adhocChoices").mockResolvedValue(ADHOC_CHOICES);
  const norm = vi.spyOn(vnaBenchApi, "adhocNorm").mockResolvedValue({ status: "ok", reason: "", vswrMax: 1.85, bandMhz: [1, 6000],
    s21Db: 0.3, lengthM: 0.15, cable: { name: "RG-316", lossDbM: 2 }, ends: [
      { side: "A", article: "SMA-C316P", vswrText: "1,35", vswr: 1.35, maxGhz: 6 },
      { side: "B", article: "SMA-C316P", vswrText: "1,35", vswr: 1.35, maxGhz: 6 }] });
  const planned = vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, band_mhz: [1, 6000], norm_vswr: 1.85 });
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Своя сборка" }));
  expect(document.querySelector("datalist")).toBeNull();   // no raw browser list (owner 02.12.2026)
  pick(await screen.findByRole("button", { name: /^Тип кабеля/ }), "RG-316");
  pick(screen.getByRole("button", { name: /^Изготовитель кабеля/ }), /Изготовитель неизвестен — общий стандарт RG-316/);
  pick(screen.getByRole("button", { name: /^Серия разъёма А/ }), "SMA");   // the one SMA plug for RG-316 is preselected
  expect(screen.getByRole("button", { name: /^Разъём А: SMA-C316P/ })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "как А" }));
  expect(screen.getByText("Укажите длину сборки, мм")).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Длина, мм"), { target: { value: "150" } });
  await waitFor(() => expect(norm).toHaveBeenCalledWith({ connector_a: "SMA-C316P", connector_b: "SMA-C316P", cable: "RG-316", length_mm: 150 }));
  await waitFor(() => expect(planned).toHaveBeenCalledWith("s1", { kind: "adhoc", connector_a: "SMA-C316P", connector_b: "SMA-C316P",
    cable: "RG-316", length_mm: 150 }));
  // Picked — the item is fields above the scheme; the pickers come back with «Выбрать», filled.
  await waitFor(() => expect(document.querySelector(".vb-item")).toHaveTextContent(/НаименованиеSMA-C316P – SMA-C316PКабельRG-316Длина150 ммНорма КСВН≤ 1,85Полоса1–6 000 МГц/));
  expect(await screen.findByRole("button", { name: "Измерить" })).toBeEnabled();
  fireEvent.click(screen.getByRole("button", { name: "Выбрать" }));
  expect(await screen.findByText("КСВН ≤ 1,85 · 1 МГц–6 ГГц")).toBeInTheDocument();   // the norm by the components, as before
});

it("measures an own assembly the base has no norm for: the reason stays on the screen, the controller decides (17.12.2026)", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  vi.spyOn(vnaBenchApi, "adhocChoices").mockResolvedValue(ADHOC_CHOICES);
  vi.spyOn(vnaBenchApi, "adhocNorm").mockResolvedValue({ status: "undefined", reason: "затухание кабеля опубликовано до 1000 МГц", vswrMax: null,
    bandMhz: [1, 3000], s21Db: null, lengthM: 10, cable: { name: "RG-316", lossDbM: null }, ends: [] });
  const planned = vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, band_mhz: [1, 3000], norm_vswr: null,
    no_norm_reason: "Норма КСВН не определена — решает контролёр" });
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Своя сборка" }));
  pick(await screen.findByRole("button", { name: /^Тип кабеля/ }), "RG-316");
  pick(screen.getByRole("button", { name: /^Изготовитель кабеля/ }), /Изготовитель неизвестен — общий стандарт RG-316/);
  pick(screen.getByRole("button", { name: /^Серия разъёма А/ }), "SMA");
  fireEvent.click(screen.getByRole("button", { name: "как А" }));
  fireEvent.change(screen.getByLabelText("Длина, мм"), { target: { value: "10000" } });
  await waitFor(() => expect(planned).toHaveBeenCalledWith("s1", { kind: "adhoc", connector_a: "SMA-C316P", connector_b: "SMA-C316P",
    cable: "RG-316", length_mm: 10000 }));
  expect(await screen.findByRole("button", { name: "Измерить" })).toBeEnabled();
  // The console keeps the plan's reason; the reason by the components is with the pickers.
  expect(await screen.findByText("Норма КСВН не определена — решает контролёр")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Выбрать" }));
  expect(await screen.findByText(/Норма не определена — затухание кабеля опубликовано до 1000 МГц\. Измерить можно/)).toBeInTheDocument();
});

it("on «на границе» asks to re-measure first; a second «на границе» is decided; then «Измерить следующее» and «Паспорт»", async () => {
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue(issued);
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [border(false)] }) }));
  const next = vi.spyOn(vnaBenchApi, "nextConnection").mockResolvedValue(state({ session: session({ items: [border(true)] }) }));
  const { unmount } = render(<VnaBench canEdit />);
  // 08.12.2026: слова старой серии — по её состоянию (`vswrLegacyBorder`), не «НА ГРАНИЦЕ».
  await lamp("Нужен новый замер");
  expect(screen.queryByText(/^на границе$/i)).not.toBeInTheDocument();
  expect(screen.getByText("Перемерьте: отключите изделие, поверните разъём на 120° и подключите снова. Кабели не двигайте.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Принять" })).not.toBeInTheDocument();
  await waitFor(() => expect(screen.getByRole("button", { name: "Перемерить" })).toBeEnabled());   // план прочитан
  fireEvent.click(screen.getByRole("button", { name: "Перемерить" }));
  await waitFor(() => expect(next).toHaveBeenCalledWith("s1", "i1", 7, plan));
  unmount();

  read.mockResolvedValue(state({ session: session({ items: [border(true)] }) }));
  const decided = state({ session: session({ items: [{ ...border(true),
    verdict: { ...border(true).verdict!, code: "pass", final: true, decision_needed: false, reason: "Решение контролёра: принято" } }] }) });
  // Deterministic in the full run (#1101): after the decision every later read (a poll, a late preview) is the decided state.
  const decide = vi.spyOn(vnaBenchApi, "decide").mockImplementation(async () => { read.mockResolvedValue(decided); return decided; });
  render(<VnaBench canEdit />);
  expect(await screen.findByText("Перемер тоже на границе допуска — решите: принять или брак.")).toBeInTheDocument();
  await lamp("Ждёт решения контролёра");
  expect(screen.queryByRole("button", { name: "Перемерить" })).not.toBeInTheDocument();
  // The item's screen goes onto the VNA first (preview); the decision waits until that action is over.
  await waitFor(() => expect(vnaBenchApi.preview).toHaveBeenCalled());
  await waitFor(() => expect(screen.getByRole("button", { name: "Принять" })).toBeEnabled());
  expect(screen.getByRole("button", { name: "Брак" })).toBeEnabled();
  fireEvent.click(screen.getByRole("button", { name: "Принять" }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Принять изделие как годное?" })).getByRole("button", { name: "Принять" }));
  await waitFor(() => expect(decide).toHaveBeenCalledWith("s1", "i1", 7, "accept"));
  await lamp("Годен");
  const result = screen.getByRole("region", { name: "Замер" });
  expect(await within(result).findByRole("button", { name: "Измерить следующее: FRX.831К.КБ1.4" })).toBeInTheDocument();
  expect(within(result).getByRole("button", { name: "Открыть паспорт" })).toBeInTheDocument();
  expect(within(result).getByRole("button", { name: "Перемерить" })).toBeInTheDocument();
  expect(screen.queryByRole("region", { name: "Действие" })).not.toBeInTheDocument();
});

it("holds a pass through an unconfirmed adapter: «Требует подтверждения контролёра», a reason, then «Годен» and «Паспорт»", async () => {
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue(issued);
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  const why = "замер через переход СИ.054 без подтверждённых данных производителя — план «Требуется согласование метода»";
  const held = { ...passedItem(), verdict: { ...passedItem().verdict!, confirmation_needed: true, confirmation_text: why } };
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [held] }) }));
  const confirmed = state({ session: session({ items: [{ ...held, verdict: { ...held.verdict, confirmation_needed: false,
    confirmation_text: null, confirmed_by: { name: "Контролёр", reason: "Подтверждение контролёра: проверен по паспорту" } } }] }) });
  const confirmPass = vi.spyOn(vnaBenchApi, "confirmPass").mockImplementation(async () => { read.mockResolvedValue(confirmed); return confirmed; });
  render(<VnaBench canEdit />);
  await lamp("Ждёт контролёра");
  expect(screen.getByText("Паспорт и приёмка — после подтверждения с причиной.")).toBeInTheDocument();
  expect(screen.getByText(`Годен по замеру, но ${why}`)).toBeInTheDocument();
  const action = screen.getByRole("region", { name: "Замер" });
  expect(screen.queryByRole("button", { name: "Открыть паспорт" })).not.toBeInTheDocument();
  await waitFor(() => expect(vnaBenchApi.preview).toHaveBeenCalled());
  const button = within(action).getByRole("button", { name: "Подтвердить годность" });
  expect(button).toBeDisabled();   // no reason — no confirmation
  fireEvent.change(within(action).getByLabelText("Причина подтверждения"), { target: { value: "проверен по паспорту" } });
  await waitFor(() => {
    if (!confirmPass.mock.calls.length) fireEvent.click(within(action).getByRole("button", { name: "Подтвердить годность" }));
    expect(confirmPass).toHaveBeenCalledWith("s1", "i1", 7, "проверен по паспорту");
  });
  await lamp("Годен");
  expect(screen.getByText("Подтверждение контролёра: проверен по паспорту — Контролёр")).toBeInTheDocument();
  expect(await within(screen.getByRole("region", { name: "Замер" })).findByRole("button", { name: "Открыть паспорт" })).toBeInTheDocument();
});

it("sends to the ОТК card when every item of the КБ is measured", async () => {
  const all: VswrTaskOverview = { ...overview, serials: issued.serials.map((row) => ({ ...row, latest: serial(1, true).latest })) };
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue(all);
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [passedItem()] }) }));
  render(<VnaBench canEdit />);
  const result = await screen.findByRole("region", { name: "Замер" });
  expect(await within(result).findByRole("button", { name: "К карточке ОТК" })).toBeInTheDocument();
  expect(within(result).queryByRole("button", { name: /Измерить следующее/ })).not.toBeInTheDocument();
  expect(within(result).getByRole("button", { name: "Открыть паспорт" })).toBeInTheDocument();
});

// Паспорт решает сервер (`passport_available` своей строки), а не итог замера: годный замер ещё не приёмка ОТК.
it("offers no passport after a passed measurement while the server does not issue it for this item", async () => {
  const { passport_available: _omitted, ...old } = serial(3, true);   // старый ответ — без ключа
  for (const row of [{ ...serial(3, true), passport_available: false }, old]) {
    vi.spyOn(productionApi, "vswrTask").mockResolvedValue({ ...overview, serials: [serial(1, true), serial(2, true), row, serial(4, false)] });
    vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
    vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [passedItem()] }) }));
    const view = render(<VnaBench canEdit />);
    const result = await screen.findByRole("region", { name: "Замер" });
    expect(await within(result).findByRole("button", { name: "Измерить следующее: FRX.831К.КБ1.4" })).toBeInTheDocument();
    expect(within(result).queryByRole("button", { name: "Открыть паспорт" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Паспорт FRX.831К.КБ1.3" })).toBeNull();
    expect(screen.getByRole("button", { name: "Паспорт FRX.831К.КБ1.1" })).toBeInTheDocument();
    view.unmount();
  }
});

it("says why the calibration does not serve the chosen КБ and recalibrates on the finer grid it needs", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [kb] });
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue(overview);
  const message = "Шаг калибровки сеанса 11,2494 МГц крупнее шага по прил. А.2 для этой КБ 9,8 МГц — нужна калибровка на более частой сетке";
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, traces: [], norm_vswr: null, grid_step_mhz: 9.8,
    refusal: { code: "other_calibration", message } });
  const close = vi.spyOn(vnaBenchApi, "close").mockResolvedValue(state({ session: null }));
  const start = vi.spyOn(vnaBenchApi, "startSession").mockResolvedValue(state({ session: session({ id: "s2", steps: pending }), calibration: noCalibration }));
  render(<VnaBench canEdit otkSerial="FRX.831К.КБ1.3" />);
  const action = await screen.findByRole("region", { name: "Действие" });
  expect(await within(action).findByText(message)).toBeInTheDocument();
  expect(close).not.toHaveBeenCalled();   // a valid calibration is never dropped by itself
  fireEvent.click(within(action).getByRole("button", { name: "Откалибровать на частой сетке" }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Откалибровать на частой сетке?" })).getByRole("button", { name: "Закрыть сеанс и открыть новый" }));
  await waitFor(() => expect(close).toHaveBeenCalledWith("s1", 7));
  await waitFor(() => expect(start).toHaveBeenCalledWith({ step_mhz: 9.8 }));
});

it("reopens a not yet calibrated session for the chosen КБ by itself — there is no calibration to lose", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: pending }), calibration: noCalibration }));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [kb] });
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue(overview);
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValueOnce({ ...plan, refusal: { code: "other_calibration",
    message: "Сеанс откалиброван на сетке перехода — для КБ откройте сеанс с заданием" } }).mockResolvedValue(plan);
  const close = vi.spyOn(vnaBenchApi, "close").mockResolvedValue(state({ session: null }));
  const start = vi.spyOn(vnaBenchApi, "startSession").mockResolvedValue(state({ session: session({ id: "s2", steps: pending }), calibration: noCalibration }));
  render(<VnaBench canEdit otkSerial="FRX.831К.КБ1.3" />);
  await waitFor(() => expect(close).toHaveBeenCalledWith("s1", 7));
  await waitFor(() => expect(start).toHaveBeenCalledExactlyOnceWith({ assembly: { task_id: "t1", operation_id: null } }));
});

it("puts the plan's adapter on the port by one declaration; the plan of the same object is made again by the stand", async () => {
  const adhoc: VnaBenchTarget = { kind: "adhoc", connector_a: "N-C58F", connector_b: "N-C58F", cable: "RG-58 C/U", length_mm: 1000, name: "Сборка" };
  const links = (ids: string[]) => ({ source: "session" as const, ports: [], stored: ids.length > 0, links: [{ port: 1, unused: null, links: ids.map((id) => ({ instrument_id: id, number: "СИ.008", name: "Переход",
    text: "SMA розетка – N вилка", reversed: false, source: "proposed-confirmed" as const, set_at: null, confirmed: true, carried_over: false, status: null, f_max_ghz: null, resource_used: null,
    resource_limit: null, control_due: null, problem: null })) }, { port: 2, unused: null, links: [] }] });
  // The last measured assembly comes back as the choice with an adapter of its own (an old run): the stand decides, not it.
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [{ ...passedItem({ ...adhoc, port1: "si-old" }), verdict: null, connections: [], trace: [], refusal: { code: "refused", message: "развёртка не выполнена" } }] }), stand: links([]) }));
  vi.spyOn(vnaBenchApi, "adhocChoices").mockResolvedValue({ connectors: [], cables: [] });
  const planned = vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan,
    adapters: [{ end: "A", instrument_id: "si-008", number: "СИ.008", name: "Переход", text: "SMA розетка – N вилка", characterized: true }] });
  render(<VnaBench canEdit />);
  const put = await screen.findByRole("button", { name: "Подтвердить установку" });
  expect(planned).toHaveBeenLastCalledWith("s1", adhoc);
  await lamp("Соберите стенд");
  const after = state({ session: session({ version: 8, items: [] }), stand: links(["si-008"]) });
  const declared = vi.spyOn(vnaBenchApi, "stand").mockImplementation(async () => { vi.mocked(vnaBenchApi.state).mockResolvedValue(after); return after; });
  const calls = planned.mock.calls.length;
  await waitFor(() => expect(put).toBeEnabled());
  fireEvent.click(put);
  await waitFor(() => expect(declared).toHaveBeenCalledExactlyOnceWith("s1", 7, 1, [{ instrument_id: "si-008", source: "proposed-confirmed" }]));
  await waitFor(() => expect(planned.mock.calls.length).toBeGreaterThan(calls));
  expect(planned).toHaveBeenLastCalledWith("s1", adhoc);
  await waitFor(() => expect(screen.queryByRole("button", { name: "Подтвердить установку" })).not.toBeInTheDocument());
});

it("opens the methodology page from the action row", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Методика проверки" }));
  // Тот же текст СТО ФРАК-002-2026, что «ОТК → Методики» (владелец 02.12.2026): оглавление и «Печать» выпущенного PDF.
  const sto = await screen.findByRole("dialog", { name: "СТО ФРАК-002-2026 — методика измерения КСВН" });
  expect(await within(sto).findByRole("navigation", { name: "Оглавление" })).toBeInTheDocument();
  expect(within(sto).getByRole("heading", { level: 2, name: "13 Обработка результатов измерений и критерии соответствия" })).toBeInTheDocument();
  expect(within(sto).getByRole("link", { name: "Печать" }).getAttribute("href")).toMatch(/sto-frak-002-2026.*\.pdf/);
  fireEvent.click(within(sto).getByRole("button", { name: "Кратко: шаги на стенде" }));
  const page = await screen.findByRole("dialog", { name: "Методика проверки КСВН кабельных сборок" });
  expect(within(page).getByRole("heading", { name: "Методика проверки КСВН кабельных сборок" })).toBeInTheDocument();
  // Короткая инструкция: каждый шаг со ссылкой на пункт СТО, без меток «уточнить».
  expect(within(page).getAllByText(/^СТО (разд\.|п\.)/).length).toBeGreaterThanOrEqual(9);
  expect(within(page).queryByText(/уточнить/)).not.toBeInTheDocument();
  fireEvent.click(within(page).getByRole("button", { name: "Закрыть" }));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

it("names the adapters to the stand's SMA cables, blocks an uncharacterized one and jumps to measuring it", async () => {
  const adapter = { end: "A", instrument_id: "si-031", number: "СИ.031", name: "Переходник SMA male–SMA male", text: "SMA вилка – SMA вилка", characterized: false };
  const adhoc = { kind: "adhoc" as const, connector_a: "SMA-C174P", connector_b: "SMA-C316F", cable: "RG-316", length_mm: 150 };
  const item: VnaBenchItem = { id: "i1", version: 7, target: { ...adhoc, name: "Сборка SMA-C174P – SMA-C316F, RG-316, 150 мм" },
    plan, connections_total: 1, connections: [], trace: [], verdict: null, refusal: null, recorded_at: null, recorded_to: null };
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [item] }) }));
  vi.spyOn(vnaBenchApi, "adhocChoices").mockResolvedValue({ connectors: [], cables: [] });
  const planned = vi.spyOn(vnaBenchApi, "plan").mockResolvedValueOnce({ ...plan, adapters: [adapter], adapter_to_measure: adapter,
    refusal: { code: "adapter_uncharacterized", message: "Сначала померьте переход СИ.031 (SMA вилка – SMA вилка) — без его файла поправку не учесть" } })
    .mockResolvedValue({ ...plan, screen_name: "ОТК — переход" });
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  render(<VnaBench canEdit />);
  expect(await screen.findByText(/^Сначала померьте переход СИ\.031/)).toBeInTheDocument();
  const chain = screen.getByRole("group", { name: "Цепочка подключения" });
  expect(within(chain).getByText("СИ.031")).toBeInTheDocument();
  expect(Array.from(chain.querySelectorAll(".ends")).map((node) => node.textContent)).toContain("SMAвилкаSMAвилка");
  expect(screen.getByRole("button", { name: "Измерить" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Померить переход СИ.031" }));
  await waitFor(() => expect(planned).toHaveBeenLastCalledWith("s1", { kind: "instrument", instrument_id: "si-031", number: "СИ.031",
    name: "Переходник SMA male–SMA male", serial_number: null }));
  expect(await screen.findByRole("heading", { name: "СИ.031 · Переходник SMA male–SMA male" })).toBeInTheDocument();
});

it("says the adapter correction is taken into account when every adapter has its file", async () => {
  const adapter = { end: "B", instrument_id: "si-034", number: "СИ.034", name: "Переходник SMA female–SMA female", text: "SMA розетка – SMA розетка", characterized: true };
  const item: VnaBenchItem = { id: "i1", version: 7, target: { kind: "adhoc", connector_a: "A", connector_b: "B", cable: "RG-316", length_mm: 100, name: "Сборка A – B" },
    plan, connections_total: 1, connections: [], trace: [], verdict: null, refusal: null, recorded_at: null, recorded_to: null };
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [item] }) }));
  vi.spyOn(vnaBenchApi, "adhocChoices").mockResolvedValue({ connectors: [], cables: [] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, adapters: [adapter] });
  render(<VnaBench canEdit />);
  expect(await screen.findByText("✓ Поправка на переходы СИ.034 учтена")).toBeInTheDocument();
  expect(screen.getByRole("group", { name: "Цепочка подключения" })).toHaveTextContent("СИ.034");
});

it("shows the adapter by its number, article, factory number and ГРН with the real 3,5 мм series (a server without the stand table)", async () => {
  const full = { end: "A", instrument_id: "vo-901", number: "ВО.901", name: "Переход коаксиальный", article: "ADP1A-35F-35F", serial_number: "ZZ-0001",
    grn: "TST.26.000001", text: "3,5 мм розетка – 3,5 мм розетка", characterized: true };
  const bare = { end: "B", instrument_id: "vo-903", number: "ВО.903", name: "Переход", text: "SMA вилка – N вилка", characterized: true };
  const adhoc: VnaBenchTarget = { kind: "adhoc", connector_a: "A", connector_b: "B", cable: "RG-316", length_mm: 100, name: "Сборка A – B" };
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [passedItem(adhoc)] }) }));
  vi.spyOn(vnaBenchApi, "adhocChoices").mockResolvedValue({ connectors: [], cables: [] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, adapters: [full, bare] });
  render(<VnaBench canEdit />);
  const chain = await screen.findByRole("group", { name: "Цепочка подключения" });
  await waitFor(() => expect(chain).toHaveTextContent("ВО.901"));   // the stand is drawn at once; the adapters come with the plan
  // The drawing is the table: under each part its article, factory number and ГРН; an empty ГРН is a flaw to fix, an empty number «—».
  const cells = Array.from(chain.querySelectorAll(".c")).map((node) => node.textContent);
  for (const text of ["ADP1A-35F-35F", "ZZ-0001", "TST.26.000001", "не задан"]) expect(cells).toContain(text);
  expect(Array.from(chain.querySelectorAll(".ends")).map((node) => node.textContent).join(" ")).toMatch(/3,5 мм.*розетк/);
});

it("explains a plan refusal from the registry in plain words next to the main button", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [kb] });
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue(overview);
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, refusal: { code: "invalid",
    message: "План замера КБ не готов: Нет доступного подтверждённого АКМ или полного 6650F27 на всю полосу нормы" } });
  render(<VnaBench canEdit otkSerial="FRX.831К.КБ1.3" />);
  const action = await screen.findByRole("region", { name: "Действие" });
  expect(await within(action).findByText(/Нет доступного подтверждённого АКМ.*Проверьте карточку АКМ в реестре СИ/)).toBeInTheDocument();
  expect(within(action).getByRole("button", { name: "Измерить" })).toBeDisabled();
});

it("offers only the items of the OTK sample (in_sample) as the next to measure", () => {
  const serials = [1, 2, 3, 4].map((position) => ({ ...overview.serials[0], position, serial_id: `s${position}`, latest: null, in_sample: position === 1 || position === 4 }));
  expect(nextSerial(serials, 1)?.position).toBe(4);
  expect(nextSerial(serials, 4)?.position).toBe(1);
});

it("shows the cross-check of the S2VNA adapter correction under the verdict: calm when it agrees, a warning when not", () => {
  const agrees = "Сверка с поправкой ВАЦ: расхождение КСВН ≤ 0,002 (на 12,4 ГГц), затухания ≤ 0,01 дБ (на 15,0 ГГц) — сходится";
  const item = passedItem();
  const { rerender } = render(<VerdictBoard item={{ ...item, verdict: { ...item.verdict!, instrument_check: { status: "ok", line: agrees } } }}
    plan={plan} running={false} />);
  expect(screen.getByText(agrees).className).not.toContain("tone-warn");
  const off = "Сверка с поправкой ВАЦ не сходится: расходится КСВН S22 на 0,012 (на 7,3 ГГц, допуск 0,005) — проверьте переход на порту 2";
  rerender(<VerdictBoard item={{ ...item, verdict: { ...item.verdict!, instrument_check: { status: "warn", line: off } } }}
    plan={plan} running={false} />);
  expect(screen.getByText(off).className).toContain("tone-warn");
  expect(screen.getByText("ГОДЕН")).toBeTruthy();   // the verdict stays ERP's
  rerender(<VerdictBoard item={item} plan={plan} running={false} />);
  expect(screen.queryByText(/Сверка с поправкой ВАЦ/)).toBeNull();
});

// 0258, СТО ФРАК-002 п. 12.4.1 (ревью #1273): КБ, у изделия которой замер уже записан, — вместо «Измерить» форма причины;
// пробелы — не причина; причина уходит с замером и не переходит на следующее изделие серии; «Отмена» снимает выбор изделия.
it("asks the reason for a КБ item already on record, sends it, and starts the next item clean", async () => {
  const onRecord: VswrTaskOverview = { ...overview, serials: [serial(1, true), serial(2, true), serial(3, true), serial(4, true)] };
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  vi.spyOn(productionApi, "vswrTasks").mockResolvedValue({ tasks: [task] });
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue(onRecord);
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  const measure = vi.spyOn(vnaBenchApi, "measure").mockResolvedValue(state());
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Из ОТК" }));
  fireEvent.change(await screen.findByLabelText("Проект"), { target: { value: "831К." } });
  fireEvent.change(screen.getByLabelText("КБ"), { target: { value: "t1" } });
  await waitFor(() => expect(screen.getByLabelText("Изделие")).toBeEnabled());
  fireEvent.change(screen.getByLabelText("Изделие"), { target: { value: "3" } });
  const action = await screen.findByRole("region", { name: "Действие" });
  const form = await within(action).findByRole("form", { name: "Повторное измерение" });
  expect(within(action).queryByRole("button", { name: "Измерить" })).not.toBeInTheDocument();
  fireEvent.change(within(form).getByLabelText("Причина повторного измерения"), { target: { value: "   " } });
  expect(within(form).getByRole("button", { name: "Измерить заново" })).toBeDisabled();
  fireEvent.change(within(form).getByLabelText("Причина повторного измерения"), { target: { value: "загрязнение соединителей" } });
  fireEvent.click(within(form).getByRole("button", { name: "Измерить заново" }));
  await waitFor(() => expect(measure).toHaveBeenCalledWith("s1", 7, { ...kb, item: "КБ1" }, expect.anything(), "загрязнение соединителей"));
  // The next item of the series starts with an empty reason.
  fireEvent.click(within(screen.getByRole("region", { name: "Изделия КБ1" })).getByRole("button", { name: /^FRX\.831К\.КБ1\.4/ }));
  expect(await screen.findByLabelText("Причина повторного измерения")).toHaveValue("");
  // «Отмена» on a КБ on record: the item is unselected, nothing is measured.
  fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
  await waitFor(() => expect(screen.queryByRole("form", { name: "Повторное измерение" })).not.toBeInTheDocument());
  expect(measure).toHaveBeenCalledTimes(1);
});

// «Заводской №» своей сборки (владелец 17.12.2026): необязательный, как набран; после замера — в окне, до выдачи паспорта.
it("sends the factory number typed in «Что меряем» with «Измерить», trimmed; empty — no number", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  vi.spyOn(vnaBenchApi, "adhocChoices").mockResolvedValue(ADHOC_CHOICES);
  vi.spyOn(vnaBenchApi, "adhocNorm").mockResolvedValue({ status: "ok", reason: "", vswrMax: 1.85, bandMhz: [1, 6000],
    s21Db: 0.3, lengthM: 0.15, cable: { name: "RG-316", lossDbM: 2 }, ends: [] });
  const planned = vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, band_mhz: [1, 6000], norm_vswr: 1.85 });
  const measured = vi.spyOn(vnaBenchApi, "measure").mockImplementation(() => vnaBenchApi.state());
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Своя сборка" }));
  pick(await screen.findByRole("button", { name: /^Тип кабеля/ }), "RG-316");
  pick(screen.getByRole("button", { name: /^Изготовитель кабеля/ }), /Изготовитель неизвестен — общий стандарт RG-316/);
  pick(screen.getByRole("button", { name: /^Серия разъёма А/ }), "SMA");
  fireEvent.click(screen.getByRole("button", { name: "как А" }));
  fireEvent.change(screen.getByLabelText("Длина, мм"), { target: { value: "150" } });
  await waitFor(() => expect(planned).toHaveBeenCalled());
  // Picked: «Что меряем» is one line, the factory number stays in it.
  const number = await screen.findByLabelText("Заводской №");
  expect(number).toHaveValue("");
  fireEvent.change(number, { target: { value: "  FRX.M.x.SMSF.1 " } });
  fireEvent.click(await screen.findByRole("button", { name: "Измерить" }));
  await waitFor(() => expect(measured).toHaveBeenCalledWith("s1", 7, expect.objectContaining({ kind: "adhoc", factory_number: "FRX.M.x.SMSF.1" }), expect.objectContaining({ refusal: null })));
  // The plan never carries the number: typing it does not re-plan nor re-send the screen to the VNA.
  expect(planned.mock.calls.every(([, target]) => !("factory_number" in target))).toBe(true);
  fireEvent.change(number, { target: { value: "   " } });
  fireEvent.click(screen.getByRole("button", { name: "Измерить" }));
  await waitFor(() => expect(measured).toHaveBeenLastCalledWith("s1", 7, expect.objectContaining({ factory_number: null }), expect.objectContaining({ refusal: null })));
});

const ownAssembly = { kind: "adhoc" as const, connector_a: "SMA-C174P", connector_b: "SMA-C316F", cable: "RG-316", length_mm: 150,
  name: "Сборка SMA-C174P – SMA-C316F, RG-316, 150 мм" };

it("names a measured own assembly later in its own window and warns about the same number on another measurement", async () => {
  const item: VnaBenchItem = { ...passedItem({ ...ownAssembly, factory_number: null }), same_number: [] };
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [item] }) }));
  vi.spyOn(vnaBenchApi, "adhocChoices").mockResolvedValue({ connectors: [], cables: [] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  const named: VnaBenchItem = { ...item, target: { ...ownAssembly, factory_number: "FRX.M.x.SMSF.1" },
    same_number: [{ kind: "adhoc", measured_at: "2026-12-16T12:42:00Z", name: ownAssembly.name }] };
  const saved = vi.spyOn(vnaBenchApi, "setFactoryNumber").mockResolvedValue(state({ session: session({ items: [named] }) }));
  render(<VnaBench canEdit />);
  expect(await screen.findByText("не указан")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "указать" }));
  const window_ = await screen.findByRole("dialog", { name: "Заводской № сборки" });
  fireEvent.change(within(window_).getByLabelText("Заводской №"), { target: { value: " FRX.M.x.SMSF.1 " } });
  fireEvent.click(within(window_).getByRole("button", { name: "Сохранить" }));
  await waitFor(() => expect(saved).toHaveBeenCalledWith("s1", "i1", 7, "FRX.M.x.SMSF.1"));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  const result = screen.getByRole("region", { name: "Замер" });
  expect(within(result).getByText("FRX.M.x.SMSF.1")).toBeInTheDocument();
  expect(within(result).getByText(/Этот номер уже есть: замер 16\.12.* — Сборка SMA-C174P – SMA-C316F, RG-316, 150 мм/)).toBeInTheDocument();
  expect(within(result).getByRole("button", { name: "изменить" })).toBeInTheDocument();
  expect(document.querySelector(".vb-item")).toHaveTextContent("Своя сборкаFRX.M.x.SMSF.1");
});

it("locks the number once the passport is issued and prints it through the issuing request", async () => {
  const item: VnaBenchItem = { ...passedItem({ ...ownAssembly, factory_number: "FRX.M.x.SMSF.1" }),
    passport_issued: { at: "2026-12-17T07:20:00Z", by: "Иванов И." }, same_number: [] };
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [item] }) }));
  vi.spyOn(vnaBenchApi, "adhocChoices").mockResolvedValue({ connectors: [], cables: [] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  render(<VnaBench canEdit />);
  expect(await screen.findByText(/паспорт выдан 17\.12.* — номер не меняется/)).toBeInTheDocument();
  const result = screen.getByRole("region", { name: "Замер" });
  expect(within(result).queryByRole("button", { name: "изменить" })).not.toBeInTheDocument();
  expect(within(result).queryByText(/Этот номер уже есть/)).not.toBeInTheDocument();
});

it("an own assembly of an old item (no number key) shows «не указан» and nothing else changes", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [passedItem(ownAssembly)] }) }));
  vi.spyOn(vnaBenchApi, "adhocChoices").mockResolvedValue({ connectors: [], cables: [] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  render(<VnaBench canEdit />);
  expect(await screen.findByText("не указан")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Паспорт" })).toBeInTheDocument();
});

it("«Паспорт» of an own assembly: «Посмотреть» opens the PDF, «Выдать и напечатать» queues one job and refreshes", async () => {
  const item: VnaBenchItem = { ...passedItem({ ...ownAssembly, factory_number: "FRX.M.x.SMSF.1" }), same_number: [] };
  const states = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [item] }) }));
  vi.spyOn(vnaBenchApi, "adhocChoices").mockResolvedValue({ connectors: [], cables: [] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(qualityApi, "passportQueue").mockResolvedValue({ waiting: 0, printer: "Принтер ОТК", pc: "ОТК-ПК", online: true });
  const printed = vi.spyOn(vnaBenchApi, "printAdhocPassport").mockResolvedValue({ job: { id: "j1", title: "Паспорт", printer: "Принтер ОТК", status: "pending", error: "" } });
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Паспорт" }));
  const window_ = await screen.findByRole("dialog", { name: "Паспорт сборки" });
  expect(within(window_).getByText("Паспорт № FRX.M.x.SMSF.1")).toBeInTheDocument();
  expect(within(window_).getByText("После выдачи номер не изменить.")).toBeInTheDocument();
  expect(within(window_).getByRole("link", { name: "Посмотреть" })).toHaveAttribute("href", "/api/production/vna-bench/sessions/s1/items/i1/passport.pdf");
  expect(await within(window_).findByText(/Печать на «Принтер ОТК»/)).toBeInTheDocument();
  const before = states.mock.calls.length;
  fireEvent.click(within(window_).getByRole("button", { name: "Выдать и напечатать" }));
  await waitFor(() => expect(printed).toHaveBeenCalledWith("s1", "i1", expect.any(String), true));
  expect(await within(window_).findByText("в очереди")).toBeInTheDocument();
  await waitFor(() => expect(states.mock.calls.length).toBeGreaterThan(before));
});

it("an issued own assembly offers «Напечатать» at once, a printed one «Напечатать ещё раз»; no printer — the setting link", async () => {
  const issued = { at: "2026-12-17T07:20:00Z", by: "Иванов И." };
  const item: VnaBenchItem = { ...passedItem({ ...ownAssembly, factory_number: "FRX.M.x.SMSF.1" }), same_number: [], passport_issued: issued };
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [item] }) }));
  vi.spyOn(vnaBenchApi, "adhocChoices").mockResolvedValue({ connectors: [], cables: [] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(qualityApi, "passportQueue").mockResolvedValue({ waiting: 0, printer: null, pc: null, online: false });
  const printed = vi.spyOn(vnaBenchApi, "printAdhocPassport").mockRejectedValue(new Error("Принтер паспортов ОТК не выбран — выберите его в «Оборудование» → МФУ ПК ОТК"));
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Паспорт" }));
  const window_ = await screen.findByRole("dialog", { name: "Паспорт сборки" });
  expect(within(window_).getByRole("link", { name: "Открыть PDF" })).toBeInTheDocument();
  expect(await within(window_).findByRole("link", { name: /выбрать в «Оборудование»/ })).toHaveAttribute("href", "?section=machines");
  fireEvent.click(within(window_).getByRole("button", { name: "Напечатать" }));
  await waitFor(() => expect(printed).toHaveBeenCalledWith("s1", "i1", expect.any(String), false));
  expect(await within(window_).findByRole("alert")).toHaveTextContent("Принтер паспортов ОТК не выбран");
});

it("a failed own assembly has no «Паспорт»", async () => {
  const failed: VnaBenchItem = { ...passedItem(ownAssembly), verdict: { ...passedItem().verdict!, code: "fail", reason: "Выше нормы" } };
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [failed] }) }));
  vi.spyOn(vnaBenchApi, "adhocChoices").mockResolvedValue({ connectors: [], cables: [] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  render(<VnaBench canEdit />);
  expect(await screen.findByRole("button", { name: "Следующая сборка — выберите" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Паспорт" })).not.toBeInTheDocument();
});

// Ручная цепочка своей сборки (владелец 17.12.2026: «нужна функция ручной смены и исключения»).
const option = (id: string, number: string, usable = true) => ({ instrument_id: id, number, name: `Переход ${number}`, text: "SMA розетка – SMA вилка",
  serial_number: "11", characterized: usable, usable, fits: true });
const chainPlan = (manual: boolean, port2: string[], warnings: string[] = []): VnaBenchPlan => ({
  ...plan, refusal: manual || !port2.includes("a47") ? null : { code: "adapter_uncharacterized",
    message: "Сначала померьте переход ВО.047 (SMA розетка – SMA вилка) — без его файла поправку не учесть" },
  adapter_to_measure: manual || !port2.includes("a47") ? null : { end: "B", instrument_id: "a47", number: "ВО.047", name: "Переход", text: "SMA розетка – SMA вилка", characterized: false },
  adapters: [{ end: "A", instrument_id: "a03", number: "ВО.003", name: "", text: "", characterized: true, corrected: true },
    ...port2.map((id) => ({ end: "B", instrument_id: id, number: id === "a04" ? "ВО.004" : "ВО.047", name: "", text: "", characterized: id === "a04", corrected: id === "a04" }))],
  chain: { manual, warnings, ports: [
    { port: 1, side: "left", end: "A", manual, plane: "ВО.001", item: "сторона А · SMA-C174P вилка", add_options: [],
      adapters: [{ ...option("a03", "ВО.003"), corrected: true, reversed: false, options: [option("a03", "ВО.003")] }] },
    { port: 2, side: "right", end: "B", manual, plane: "ВО.002", item: "сторона Б · SMA-C316F розетка", add_options: [option("a04", "ВО.004")],
      adapters: port2.map((id) => ({ ...option(id, id === "a04" ? "ВО.004" : "ВО.047", id === "a04"), corrected: id === "a04", reversed: false,
        options: [option("a47", "ВО.047", false), option("a48", "ВО.048")] })) },
  ] },
});

it("a lost own assembly: «Вернуть автоподбор» is another connection, and the server learns of it at once", async () => {
  const own: VnaBenchTarget = { kind: "adhoc", connector_a: "SMA-C174P", connector_b: "SMA-C316F", cable: "RG-174", length_mm: 10000, name: "Сборка",
    factory_number: "FRX.M.1", chain1: ["a03"], chain2: ["a04"] };
  const failed = state({ session: session({ state: "recovery_required", can_retry: true, can_recover: true, failure: { text: "ВАЦ не ответил.", detail: null, go_on: true,
    name: "FRX.M.1", target: own, through: "через ВО.003 (порт 1), ВО.004 (порт 2)", chain_token: null, capture: null, check_id: null } }) });
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(failed);
  vi.spyOn(vnaBenchApi, "plan").mockImplementation(async (_session, target) => chainPlan((target as { chain1?: string[] | null }).chain1 != null, ["a04"]));
  const preview = vi.spyOn(vnaBenchApi, "preview").mockResolvedValue(failed);
  render(<VnaBench canEdit />);
  await waitFor(() => expect(preview).toHaveBeenLastCalledWith("s1", expect.any(Number), expect.objectContaining({ chain1: ["a03"], chain2: ["a04"] })));
  fireEvent.click(await screen.findByRole("button", { name: "Вернуть автоподбор" }));
  // Выбор человека, а не «переходы неизвестны»: на приборе нужен экран автоподбора, а прежнее подключение закончилось.
  await waitFor(() => expect(preview.mock.calls.at(-1)?.[2]).not.toHaveProperty("chain1"));
  const back = await screen.findByRole("button", { name: "Вернуть переходы потерянного шага" });
  expect(screen.getByRole("button", { name: "Повторить: FRX.M.1" })).toBeDisabled();
  await waitFor(() => expect(back).toBeEnabled());
  fireEvent.click(back);
  await waitFor(() => expect(preview).toHaveBeenLastCalledWith("s1", expect.any(Number), expect.objectContaining({ chain1: ["a03"], chain2: ["a04"] })));
});

it("changes, excludes and restores the adapters of an own assembly right from the refusal; confirms the warnings", async () => {
  const own = { kind: "adhoc" as const, connector_a: "SMA-C174P", connector_b: "SMA-C316F", cable: "RG-174", length_mm: 10000, name: "Сборка" };
  // The last attempt was refused for the adapter without a file: the person is stuck right here.
  const item: VnaBenchItem = { id: "i1", version: 7, target: own, plan, connections_total: 1, connections: [], trace: [], verdict: null,
    refusal: { code: "adapter_uncharacterized", message: "без файла перехода" }, recorded_at: null, recorded_to: null };
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [item] }) }));
  vi.spyOn(vnaBenchApi, "adhocChoices").mockResolvedValue({ connectors: [], cables: [] });
  const warning = "Обычный SMA на прецизионный ВО.002: износ перехода";
  const planned = vi.spyOn(vnaBenchApi, "plan").mockImplementation(async (_session, target) => {
    const chain2 = (target as { chain2?: string[] | null }).chain2;
    return chain2 === undefined ? chainPlan(false, ["a04", "a47"]) : chainPlan(true, chain2 ?? [], chain2?.length ? [] : [warning]);
  });
  const measured = vi.spyOn(vnaBenchApi, "measure").mockImplementation(() => vnaBenchApi.state());
  render(<VnaBench canEdit />);
  expect(await screen.findByText(/^Сначала померьте переход ВО\.047/)).toBeInTheDocument();
  const editor = screen.getByRole("region", { name: "Переходы по портам" });
  expect(within(editor).getByText("автоподбор", { exact: false })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Исключить ВО.047" }));   // right at the refusal
  await waitFor(() => expect(planned).toHaveBeenLastCalledWith("s1", expect.objectContaining({ chain1: ["a03"], chain2: ["a04"] })));
  // Exclude the last one of port 2 in the editor: a direct connection, with the precision warning.
  const port2 = within(screen.getByRole("region", { name: "Переходы по портам" })).getByRole("group", { name: "Порт 2" });
  fireEvent.click(within(port2).getByRole("button", { name: "Исключить" }));
  await waitFor(() => expect(planned).toHaveBeenLastCalledWith("s1", expect.objectContaining({ chain2: [] })));
  expect(await screen.findByText("напрямую к ВО.002")).toBeInTheDocument();
  expect(screen.getByText(warning)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Измерить" }));
  const ask = await screen.findByRole("dialog", { name: "Подключить всё равно?" });
  expect(ask).toHaveTextContent(`${warning}.`);
  fireEvent.click(within(ask).getByRole("button", { name: "Отмена" }));
  await waitFor(() => expect(ask).not.toBeInTheDocument());
  expect(measured).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Измерить" }));
  fireEvent.click(await screen.findByRole("button", { name: "Подключить и измерить" }));
  await waitFor(() => expect(measured).toHaveBeenCalledWith("s1", 7, expect.objectContaining({ chain2: [], chain_confirmed: true }), expect.objectContaining({ chain: expect.objectContaining({ manual: true }) })));
  fireEvent.click(screen.getByRole("button", { name: "Вернуть автоподбор" }));
  await waitFor(() => expect(planned.mock.calls.at(-1)?.[1]).not.toHaveProperty("chain1"));
});

// В этом окне переходы СИ меняют на стенде (это само закрывает потерянный шаг); руками на схеме — только цепочку своей сборки.
it("a lost sweep of an own assembly: another chain on the scheme turns «Повторить» off, its own button brings the lost chain back, both ports go with the retry", async () => {
  const own = { kind: "adhoc" as const, connector_a: "SMA-C174P", connector_b: "SMA-C316F", cable: "RG-174", length_mm: 10000, name: "Сборка", factory_number: "FRX.1" };
  const target = { ...own, chain1: ["a03"], chain2: ["a04"] };
  const item: VnaBenchItem = { id: "i1", version: 7, target, plan, connections_total: 1, connections: [], trace: [], verdict: null, refusal: { code: "x", message: "не выполнен" }, recorded_at: null, recorded_to: null };
  const lost = { state: "recovery_required" as const, can_retry: true, items: [item],
    failure: { text: "Замер не выполнен.", detail: null, go_on: true, name: "FRX.1", target, through: "через ВО.003 (порт 1), ВО.004 (порт 2)", chain_token: "a03+a04.w", capture: null, check_id: null } };
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session(lost) }));
  vi.spyOn(vnaBenchApi, "adhocChoices").mockResolvedValue({ connectors: [], cables: [] });
  const planned = vi.spyOn(vnaBenchApi, "plan").mockImplementation(async (_session, next) => { const [one, two] = [(next as typeof target).chain1 ?? [], (next as typeof target).chain2 ?? []];
    return { ...chainPlan(true, two), chain_token: `${[...one, ...two].join("+")}.w` }; });
  const retry = vi.spyOn(vnaBenchApi, "retry").mockImplementation(() => vnaBenchApi.state());
  render(<VnaBench canEdit />);
  const key = await screen.findByRole("button", { name: "Повторить: FRX.1" });
  await waitFor(() => expect(key).toBeEnabled());
  const port2 = within(await screen.findByRole("region", { name: "Переходы по портам" })).getByRole("group", { name: "Порт 2" });
  fireEvent.click(within(port2).getByRole("button", { name: "Исключить" }));
  await waitFor(() => expect(planned).toHaveBeenLastCalledWith("s1", expect.objectContaining({ chain2: [] })));
  expect(key).toBeDisabled();
  expect(key.closest("[role=alert]")).toHaveTextContent("«Повторить» снимет FRX.1 через ВО.003 (порт 1), ВО.004 (порт 2). Измерьте заново — или верните прежние переходы.");
  fireEvent.click(screen.getByRole("button", { name: "Вернуть переходы потерянного шага" }));
  await waitFor(() => expect(key).toBeEnabled());
  expect(screen.queryByRole("button", { name: "Вернуть переходы потерянного шага" })).not.toBeInTheDocument();
  fireEvent.click(key);
  await waitFor(() => expect(retry).toHaveBeenCalledTimes(1));
  expect(retry.mock.calls[0][2]).toMatchObject({ target: { chain1: ["a03"], chain2: ["a04"], factory_number: "FRX.1" }, chain_token: "a03+a04.w" });
});

it("a chain put by hand before the loss is forgotten: scanned again after it, the assembly comes with the adapters of the lost step", async () => {
  const own = { kind: "adhoc" as const, connector_a: "SMA-C174P", connector_b: "SMA-C316F", cable: "RG-174", length_mm: 10000, name: "Сборка" };
  const through = { ...own, factory_number: null, chain1: ["a03"], chain2: ["a04"] };
  let now = state();
  vi.spyOn(vnaBenchApi, "state").mockImplementation(async () => now); vi.spyOn(vnaBenchApi, "preview").mockImplementation(async () => now);
  vi.spyOn(vnaBenchApi, "adhocChoices").mockResolvedValue({ connectors: [], cables: [] });
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [own as VnaBenchTarget] });
  const planned = vi.spyOn(vnaBenchApi, "plan").mockImplementation(async (_session, next) => { const two = (next as typeof through).chain2; return { ...chainPlan(two !== undefined, two ?? ["a04"]), chain_token: `${(two ?? ["a04"]).join("+")}.w` }; });
  const measure = vi.spyOn(vnaBenchApi, "measure").mockImplementation(async () => (now = state({ session: session({ version: 8, state: "recovery_required", can_retry: true,
    failure: { text: "Замер не выполнен.", detail: null, go_on: true, name: "Сборка", target: through, through: "через ВО.003 (порт 1), ВО.004 (порт 2)", chain_token: "a04.w", capture: null, check_id: null } }) })));
  render(<VnaBench canEdit />);
  const scan = async () => { const before = planned.mock.calls.length; fireEvent.change(await screen.findByLabelText("Скан этикетки или номер"), { target: { value: "сборка" } }); fireEvent.click(screen.getByRole("button", { name: "Найти" }));
    await waitFor(() => expect(planned.mock.calls.length).toBeGreaterThan(before)); };
  await scan();
  const port2 = () => within(screen.getByRole("region", { name: "Переходы по портам" })).getByRole("group", { name: "Порт 2" });
  await waitFor(() => expect(within(port2()).getByRole("button", { name: "Исключить" })).toBeEnabled());
  fireEvent.click(within(port2()).getByRole("button", { name: "Исключить" }));                      // by hand: direct on port 2
  await waitFor(() => expect(planned).toHaveBeenLastCalledWith("s1", expect.objectContaining({ chain2: [] })));
  await scan();                                                                                    // nothing lost yet: the plan picks again
  expect(planned.mock.calls.at(-1)![1]).not.toHaveProperty("chain2");
  const press = await screen.findByRole("button", { name: "Измерить" });
  await waitFor(() => expect(press).toBeEnabled());
  fireEvent.click(press);
  await waitFor(() => expect(measure).toHaveBeenCalledTimes(1));
  const key = await screen.findByRole("button", { name: "Повторить: Сборка" });
  await scan();
  expect(planned).toHaveBeenLastCalledWith("s1", expect.objectContaining({ chain1: ["a03"], chain2: ["a04"] }));
  await waitFor(() => expect(key).toBeEnabled());
  expect(screen.queryByRole("button", { name: "Вернуть переходы потерянного шага" })).not.toBeInTheDocument();
});

it("a quick action never leaves one adapter on both ports: another free one of that place, else direct (review #1480)", async () => {
  const { validLists } = await import("./VnaBench");
  const shape = (options: ReturnType<typeof option>[]) => chainPlan(false, ["a03", "a47"]).chain!.ports.map((port) => port.port === 2
    ? { ...port, adapters: [{ ...option("a03", "ВО.003"), corrected: true, reversed: false, options }, port.adapters[1]] } : port);
  const real = { manual: false, warnings: [], ports: shape([option("a03", "ВО.003"), option("a04", "ВО.004")]) };
  // Автоподбор поставил ВО.003 на оба порта; «Исключить ВО.047» — на порту 2 встаёт свободный ВО.004.
  expect(validLists(real, [["a03", "a50"], ["a03"]])).toEqual([["a03", "a50"], ["a04"]]);
  const none = { manual: false, warnings: [], ports: shape([option("a03", "ВО.003"), option("a04", "ВО.004", false)]) };
  expect(validLists(none, [["a03", "a50"], ["a03"]])).toEqual([["a03", "a50"], []]);   // без свободного — напрямую
});

it("an own assembly with loss above its norm says so next to the verdict and offers no «Паспорт»", async () => {
  const base = passedItem(ownAssembly);
  const item: VnaBenchItem = { ...base, verdict: { ...base.verdict!, loss_fail: "затухание 21,3 дБ выше нормы 19,8 дБ" } };
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [item] }) }));
  vi.spyOn(vnaBenchApi, "adhocChoices").mockResolvedValue({ connectors: [], cables: [] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  render(<VnaBench canEdit />);
  expect(await screen.findByText("Паспорт не выдаётся: затухание 21,3 дБ выше нормы 19,8 дБ")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Паспорт" })).not.toBeInTheDocument();
});

it("«Измерить» with a manual chain waits for its plan and says «считаю цепочку…» (review #1485)", async () => {
  const own = { kind: "adhoc" as const, connector_a: "SMA-C174P", connector_b: "SMA-C316F", cable: "RG-174", length_mm: 10000, name: "Сборка" };
  const item: VnaBenchItem = { id: "i1", version: 7, target: own, plan, connections_total: 1, connections: [], trace: [], verdict: null,
    refusal: { code: "adapter_uncharacterized", message: "без файла перехода" }, recorded_at: null, recorded_to: null };
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [item] }) }));
  vi.spyOn(vnaBenchApi, "adhocChoices").mockResolvedValue({ connectors: [], cables: [] });
  let release: (value: VnaBenchPlan) => void = () => undefined;
  vi.spyOn(vnaBenchApi, "plan").mockImplementation(async (_session, target) => {
    const chain2 = (target as { chain2?: string[] | null }).chain2;
    if (chain2 === undefined) return chainPlan(false, ["a04", "a47"]);
    return new Promise<VnaBenchPlan>((resolve) => { release = resolve; });
  });
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Мерить без поправки на ВО.047" }));
  const button = await screen.findByRole("button", { name: "Измерить" });
  expect(button).toBeDisabled();
  expect(screen.getByText("считаю цепочку…")).toBeInTheDocument();
  release(chainPlan(true, ["a04", "a47"], ["Поправка на ВО.047 не учтена"]));
  await waitFor(() => expect(screen.getByRole("button", { name: "Измерить" })).toBeEnabled());
});

// Замер, сделанный до доработки (`vswr_gap`), — не в «измерено», не «годно» и без паспорта (владелец: нет паспорта без действующего замера).
const reworked = { ...serial(2, true), status: "На доработке", vswr_gap: "нужен новый замер после доработки" };
it("does not count or print a measurement made before the rework in the list of the КБ", () => {
  render(<VnaBatch overview={{ ...overview, serials: [serial(1, true), reworked, serial(3, false)] }} error="" current={1} next={3} locked={false} onPick={vi.fn()} />);
  expect(screen.getAllByRole("button", { name: /^Паспорт / }).map((node) => node.getAttribute("aria-label"))).toEqual(["Паспорт FRX.831К.КБ1.1"]);
  const row = screen.getByRole("button", { name: /FRX\.831К\.КБ1\.2/ });
  expect(row).toHaveTextContent("нужен новый замер после доработки");
  expect(row).not.toHaveTextContent(/годен|1,40/i);
});

it("does not send the КБ to ОТК as measured while a piece needs a new measurement after its rework", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [passedItem()] }) }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue({ ...overview, serials: [serial(1, true), reworked, serial(3, true), serial(4, true)] });
  render(<VnaBench canEdit />);
  const result = await screen.findByRole("region", { name: "Замер" });
  await waitFor(() => expect(document.querySelector(".vb-item")).toHaveTextContent("Измерено3 из 4"));
  expect(screen.getByRole("button", { name: /FRX\.831К\.КБ1\.2/ })).toHaveTextContent("нужен новый замер после доработки");
  expect(within(result).queryByRole("button", { name: "К карточке ОТК" })).toBeNull();
});

it("adds the gap to «Прошлый замер» of a piece measured before its rework", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(productionApi, "vswrTasks").mockResolvedValue({ tasks: [task] });
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue({ ...overview, serials: [serial(1, true), reworked, serial(3, false)] });
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Из ОТК" }));
  fireEvent.change(await screen.findByLabelText("Проект"), { target: { value: "831К." } });
  fireEvent.change(screen.getByLabelText("КБ"), { target: { value: "t1" } });
  await waitFor(() => expect(screen.getByLabelText("Изделие")).toBeEnabled());
  fireEvent.change(screen.getByLabelText("Изделие"), { target: { value: "1" } });
  expect((await screen.findByText(/Прошлый замер:/)).textContent).not.toContain("нужен новый замер");
  fireEvent.click(screen.getByRole("button", { name: /^FRX\.831К\.КБ1\.2/ }));
  await waitFor(() => expect(screen.getByText(/Прошлый замер:/)).toHaveTextContent(/КСВН 1,40.*нужен новый замер после доработки/));
});
