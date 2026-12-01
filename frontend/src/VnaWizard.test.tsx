import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { productionApi, type VswrTaskListItem, type VswrTaskOverview } from "./api";
import { VnaBench } from "./VnaBench";
import { nextSerial, wizardStep } from "./VnaWizard";
import { vnaBenchApi, type VnaBenchItem, type VnaBenchPlan, type VnaBenchSession, type VnaBenchState, type VnaBenchTarget } from "./vnaBenchApi";

/* Рабочее место ВАЦ по шагам (владелец 01.12.2026): 1 Сеанс → 2 Калибровка АКМ → 3 Что меряем → 4 Замер → 5 Паспорт. */

afterEach(() => { vi.restoreAllMocks(); });
beforeEach(() => { vi.spyOn(vnaBenchApi, "targets").mockResolvedValue({ targets: [] }); });

const passed = [{ key: "calibration" as const, status: "passed" as const, result_text: null, refusal: null, finished_at: "2026-12-01T10:00:00+03:00" }];
const session = (extra: Partial<VnaBenchSession> = {}): VnaBenchSession => ({
  id: "s1", version: 7, status: "open", state: "ready", owned: true, error: null, started_at: "2026-12-01T09:50:00+03:00",
  operator: "Контролёр", steps: passed, command: null, items: [], checks: [], ...extra,
});
const state = (extra: Partial<VnaBenchState> = {}): VnaBenchState => ({
  device: {
    pc_name: "ОТК-121", agent_online: true, agent_version: "2.10.0", instrument_number: "СИ.002", instrument_id: "si-002",
    model: "Planar S50180", serial: "26030095", s2vna_ready: true, warmup_min: 95, temperatures: null,
    acm: { model: "ACM2520", serial: "26140008" }, refusal: null, read_at: null,
  },
  calibration: { valid: true, calibrated_at: "2026-12-01T10:00:00+03:00", valid_until: "2026-12-01T14:00:00+03:00", reason: null, temperatures: null },
  due: [{ kind: "weekly", due_at: null, last_at: null, status: "due" }],
  session: session(),
  ...extra,
});
const kb: VnaBenchTarget = { kind: "assembly", task_id: "t1", task_number: "ПЗ-0083", position: 3, serial: "FRX.831К.КБ1.3",
  name: "Кабельная сборка SMA-Male to SMA-Male RG58C/U 500mm", item: "КБ1" };
const plan: VnaBenchPlan = {
  screen_name: "ОТК — кабельная сборка", band_mhz: [1, 12400], points: 1240, ifbw_hz: 1000, power_dbm: 0, traces: [],
  norm_vswr: 1.99, norm_source: "ЭТК 831К.КБ1", uncertainty: 0.03, connection_hint: "Изделие ПЗ-0083 № 3: сторона А — к порту 1, сторона Б — к порту 2",
  refusal: null,
};
const task: VswrTaskListItem = { id: "t1", number: "ПЗ-0083", name: kb.name, item: "КБ1", project: "831К", quantity: 4, status: "Запущено",
  norm: { status: "ok", vswr_max: 1.99, source: "ЭТК" }, control: { mode: "all", every: null }, required: { total: 4, measured: 2 } };
const serial = (position: number, measured: boolean) => ({
  position, serial_id: `sr${position}`, serial_number: `ПЗ-0083-000${position}`, factory_number: `FRX.831К.КБ1.${position}`,
  status: "В работе", attempts: measured ? 1 : 0, in_sample: true,
  latest: measured ? { id: `m${position}`, verdict: "pass", max_vswr: 1.4 } as unknown as VswrTaskOverview["serials"][number]["latest"] : null,
});
const overview: VswrTaskOverview = {
  task: { id: "t1", number: "ПЗ-0083", name: kb.name, quantity: 4, project: "831К", item: "КБ1" },
  norm: { status: "ok" } as unknown as VswrTaskOverview["norm"], control: { mode: "all", every: null }, required: { total: 4, measured: 2 },
  serials: [serial(1, true), serial(2, true), serial(3, false), serial(4, false)],
};
const border = (decision: boolean): VnaBenchItem => ({
  id: "i1", version: 7, target: kb, plan, connections_total: 2,
  connections: [{ no: 1, status: "passed", max_vswr: 2.0, max_mhz: 9890, measured_at: null },
    { no: 2, status: decision ? "passed" : "pending", max_vswr: decision ? 2.01 : null, max_mhz: decision ? 9900 : null, measured_at: null }],
  trace: [{ mhz: 1, vswr: 1.02 }, { mhz: 9890, vswr: 2.0 }, { mhz: 12400, vswr: 1.5 }],
  verdict: { code: "border", worst_vswr: 2.01, worst_mhz: 9900, norm_vswr: 1.99, uncertainty: 0.03, reason: null, final: false,
    decision_needed: decision },
  refusal: null, recorded_at: null, recorded_to: null,
});

it("computes the step: session, then calibration, then the choice, the measurement and the passport", () => {
  expect(wizardStep({ session: false, calibrated: false, chosen: true, final: false })).toBe(1);
  expect(wizardStep({ session: true, calibrated: false, chosen: true, final: false })).toBe(2);
  expect(wizardStep({ session: true, calibrated: true, chosen: false, final: false })).toBe(3);
  expect(wizardStep({ session: true, calibrated: true, chosen: true, final: false })).toBe(4);
  expect(wizardStep({ session: true, calibrated: true, chosen: true, final: true })).toBe(5);
  expect(nextSerial(overview.serials, 3)?.position).toBe(4);
  expect(nextSerial(overview.serials, 4)?.position).toBe(3);
});

it("shows no measuring before the calibration: the session step leads to «Калибровать АКМ» only", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: [{ ...passed[0], status: "pending", finished_at: null }] }),
    calibration: { valid: false, calibrated_at: null, valid_until: null, reason: null, temperatures: null } }));
  render(<VnaBench canEdit />);
  expect(await screen.findByRole("region", { name: "Шаг 2. Калибровка АКМ" })).toBeInTheDocument();
  expect(screen.getByRole("list", { name: "Шаги работы на ВАЦ" })).toHaveTextContent("2. Калибровка АКМ");
  expect(screen.queryByRole("group", { name: "Что меряем" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Замерить" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Методика проверки" })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Калибровать АКМ" })).toBeInTheDocument();
  // Прогрев и сроки проверок — одна строка подсказки, без отдельных плашек «Нужна калибровка».
  expect(screen.getByText("прогрет")).toBeInTheDocument();
  expect(screen.queryByText("Нужна калибровка")).not.toBeInTheDocument();
});

it("offers three choices after the calibration; the СИ list appears only behind its choice", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  render(<VnaBench canEdit />);
  const choices = await screen.findByRole("group", { name: "Что меряем" });
  expect(within(choices).getAllByRole("button").map((button) => button.querySelector("strong")?.textContent))
    .toEqual(["Изделие по заданию (ОТК)", "Собрать сборку из базы", "СИ / переходник из реестра"]);
  expect(screen.queryByRole("region", { name: "СИ для замера" })).not.toBeInTheDocument();
  fireEvent.click(within(choices).getByRole("button", { name: /СИ \/ переходник/ }));
  expect(await screen.findByRole("region", { name: "СИ для замера" })).toBeInTheDocument();
});

it("picks an item of an ОТК task by project, КБ and factory number and plans its measurement", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  vi.spyOn(productionApi, "vswrTasks").mockResolvedValue({ tasks: [task, { ...task, id: "t9", project: "708К", control: { mode: "none", every: null } }] });
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue(overview);
  const planned = vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: /Изделие по заданию \(ОТК\)/ }));
  const project = await screen.findByLabelText("Проект");
  // 708К. без контроля КСВН в выборе нет.
  expect(within(project).getAllByRole("option").map((option) => option.textContent)).toEqual(["Выберите проект", "831К"]);
  fireEvent.change(project, { target: { value: "831К" } });
  fireEvent.click(await screen.findByRole("button", { name: /^КБ1/ }));
  expect(await screen.findByText("КБ1: 2 из 4 измерено")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /FRX\.831К\.КБ1\.3/ }));
  await waitFor(() => expect(planned).toHaveBeenCalledWith("s1", { ...kb, item: "КБ1" }));
  expect(await screen.findByRole("region", { name: "Шаг 4. Замер" })).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "FRX.831К.КБ1.3" })).toBeInTheDocument();
  expect(screen.getByText(/сторона А — к порту 1/)).toBeInTheDocument();
});

it("builds an assembly from the references and shows its norm by the generator rule", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  vi.spyOn(vnaBenchApi, "adhocChoices").mockResolvedValue({
    connectors: [
      { article: "SMA-C174P", name: "Вилка SMA", series: "SMA", wires: ["RG-174"], vswr_text: "1,35", vswr: 1.35, max_ghz: 6 },
      { article: "SMA-C316F", name: "Розетка SMA", series: "SMA", wires: ["RG-316"], vswr_text: "≤1,35", vswr: 1.35, max_ghz: 6 },
    ], cables: ["RG-174", "RG-316"] });
  const norm = vi.spyOn(vnaBenchApi, "adhocNorm").mockResolvedValue({ status: "ok", reason: "", vswrMax: 1.85, bandMhz: [1, 6000],
    s21Db: 0.3, lengthM: 0.15, cable: { name: "RG-316", lossDbM: 2 }, ends: [
      { side: "A", article: "SMA-C174P", vswrText: "1,35", vswr: 1.35, maxGhz: 6 },
      { side: "B", article: "SMA-C316F", vswrText: "≤1,35", vswr: 1.35, maxGhz: 6 }] });
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: /Собрать сборку из базы/ }));
  fireEvent.change(await screen.findByLabelText(/Разъём А/), { target: { value: "SMA-C174P" } });
  expect(screen.getByText("Вилка SMA · КСВ 1,35 · до 6 ГГц")).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText(/Разъём Б/), { target: { value: "SMA-C316F" } });
  fireEvent.change(screen.getByLabelText("Кабель"), { target: { value: "RG-316" } });
  expect(screen.getByText("Укажите длину сборки, мм")).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Длина, мм"), { target: { value: "150" } });
  expect(await screen.findByText("КСВН ≤ 1,85 в 1–6 000 МГц")).toBeInTheDocument();
  expect(norm).toHaveBeenCalledWith({ connector_a: "SMA-C174P", connector_b: "SMA-C316F", cable: "RG-316", length_mm: 150 });
  // Запись замера без задания ждёт обновления базы — кнопка честно закрыта и говорит почему.
  expect(screen.getByRole("button", { name: "Замерить" })).toBeDisabled();
  expect(screen.getByText(/Замер сборки без задания пока не сохраняется/)).toBeInTheDocument();
});

it("on «на границе» asks to re-measure first; a second «на границе» is decided by the controller", async () => {
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue(overview);
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [border(false)] }) }));
  const next = vi.spyOn(vnaBenchApi, "nextConnection").mockResolvedValue(state({ session: session({ items: [border(true)] }) }));
  const { unmount } = render(<VnaBench canEdit />);
  expect(await screen.findByText("НА ГРАНИЦЕ")).toBeInTheDocument();
  expect(screen.getByText("Перемерьте: отключите изделие, поверните разъём на 120° и подключите снова. Кабели не двигайте.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Принять" })).not.toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", { name: "Перемерить" }));
  await waitFor(() => expect(next).toHaveBeenCalledWith("s1", "i1", 7));
  unmount();

  read.mockResolvedValue(state({ session: session({ items: [border(true)] }) }));
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
  const decide = vi.spyOn(vnaBenchApi, "decide").mockResolvedValue(state({ session: session({ items: [{ ...border(true),
    verdict: { ...border(true).verdict!, code: "pass", final: true, decision_needed: false, reason: "Решение контролёра: принято" } }] }) }));
  render(<VnaBench canEdit />);
  expect(await screen.findByText("Перемер тоже на границе допуска — решите: принять или брак.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Перемерить" })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Брак" })).toBeEnabled();
  fireEvent.click(screen.getByRole("button", { name: "Принять" }));
  expect(confirm).toHaveBeenCalledOnce();
  await waitFor(() => expect(decide).toHaveBeenCalledWith("s1", "i1", 7, "accept"));
  expect(await screen.findByText("ГОДЕН")).toBeInTheDocument();
  expect(screen.getByRole("region", { name: "Шаг 5. Паспорт" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Паспорт" })).toBeInTheDocument();
  expect(await screen.findByRole("button", { name: "Следующее изделие: FRX.831К.КБ1.4" })).toBeInTheDocument();
});

it("opens the methodology page from the choice step", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Методика проверки" }));
  const page = await screen.findByRole("dialog", { name: "Методика проверки КСВН кабельных сборок" });
  expect(within(page).getByRole("heading", { name: "Методика проверки КСВН кабельных сборок" })).toBeInTheDocument();
  for (const section of ["1. Назначение и область", "2. Оборудование", "3. Условия и прогрев", "4. Калибровка по АКМ",
    "5. Подключение и затяжка", "6. Замер", "7. Критерии приёмки", "8. Запись и паспорт"]) {
    expect(within(page).getByRole("heading", { name: section })).toBeInTheDocument();
  }
  expect(within(page).getAllByText(/^уточнить/).length).toBeGreaterThan(5);
  fireEvent.click(within(page).getByRole("button", { name: "Закрыть" }));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});
