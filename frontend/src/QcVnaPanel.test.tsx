import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiError } from "./api";
import { qualityApi } from "./qualityApi";
import { QcVnaPanel, sessionLosses } from "./QcVnaPanel";
import { vnaBenchApi, type VnaBenchItem, type VnaBenchPlan, type VnaBenchState, type VnaBenchTarget } from "./vnaBenchApi";

// 0258, СТО ФРАК-002 п. 12.4.1 (ревью #1273): панель ВАЦ в окне изделия ОТК — «Измерить заново» только с причиной, та же
// форма, что на пульте; отказ сервера `remeasure_reason` открывает форму, а не оставляет тупик.

const target: VnaBenchTarget = { kind: "assembly", task_id: "t1", task_number: "ПЗ-0412", position: 3, serial: "FRX.831К.КБ1.3",
  name: "Кабельная сборка", item: "831К..КБ1" };
const plan: VnaBenchPlan = { screen_name: "ОТК — кабельная сборка", band_mhz: [1, 12400], points: 1601, ifbw_hz: 1000, power_dbm: 0,
  traces: [], norm_vswr: 1.99, norm_source: null, uncertainty: 0.02, connection_hint: null, refusal: null };
const done = (): VnaBenchItem => ({
  id: "i1", version: 4, target, plan, connections_total: 1,
  connections: [{ no: 1, status: "failed", max_vswr: 2.3, max_mhz: 9000, measured_at: null }],
  trace: [{ mhz: 10, vswr: 1.1 }, { mhz: 9000, vswr: 2.3 }],
  verdict: { code: "fail", worst_vswr: 2.3, worst_mhz: 9000, norm_vswr: 1.99, uncertainty: 0.02, reason: null, final: true },
  refusal: null, recorded_at: null, recorded_to: null,
});
const bench = (items: VnaBenchItem[]): VnaBenchState => ({
  device: { pc_name: "ОТК-121", agent_online: true, agent_version: "2.15.2", instrument_number: "СИ.002", instrument_id: "si-002",
    model: "Planar S50180", serial: "26030095", s2vna_ready: true, warmup_min: 95, temperatures: null, acm: null, refusal: null, read_at: null },
  calibration: { valid: true, calibrated_at: "2026-12-08T10:00:00+01:00", valid_until: "2026-12-08T14:00:00+01:00", reason: null, temperatures: null },
  due: [],
  session: { id: "bench-1", version: 2, status: "open", state: "ready", owned: true, error: null, started_at: "2026-12-08T09:50:00+01:00",
    operator: "Контролёр", steps: [{ key: "calibration", status: "passed", result_text: null, refusal: null, finished_at: "2026-12-08T10:00:00+01:00" }],
    command: null, items, checks: [] },
} as unknown as VnaBenchState);

beforeEach(() => {
  vi.spyOn(qualityApi, "taskVnaSessions").mockResolvedValue({ sessions: [{ id: "bench-1", mine: true, task_id: "t1", for_task: true, characterization: false }] });
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [target] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
});
afterEach(() => { vi.restoreAllMocks(); });

const open = () => render(<QcVnaPanel taskId="t1" canEdit onMeasured={() => {}}
  target={{ serialId: "s3", number: "FRX.831К.КБ1.3", label: "FRX.831К.КБ1.3" }} />);

it("asks the reason before «Измерить заново» and sends it with the measurement", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(bench([done()]));
  const measure = vi.spyOn(vnaBenchApi, "measure").mockResolvedValue(bench([done()]));
  open();
  const again = await screen.findByRole("button", { name: "Измерить заново: FRX.831К.КБ1.3" });
  await waitFor(() => expect(again).toBeEnabled());
  fireEvent.click(again);
  expect(measure).not.toHaveBeenCalled();
  const form = await screen.findByRole("form", { name: "Повторное измерение" });
  fireEvent.click(within(form).getByRole("button", { name: "Загрязнение" }));
  fireEvent.click(within(form).getByRole("button", { name: "Измерить заново" }));
  await waitFor(() => expect(measure).toHaveBeenCalledWith("bench-1", 2, target, plan, "Загрязнение соединителей"));
  await waitFor(() => expect(screen.queryByRole("form", { name: "Повторное измерение" })).not.toBeInTheDocument());
});

it("opens the reason form on the server's «only with a reason» refusal and keeps the typed text", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(bench([]));
  const refusal = new ApiError("Повторное измерение — только с причиной", 409,
    { code: "remeasure_reason", message: "Повторное измерение — только с причиной (СТО ФРАК-002 п. 12.4.1)" });
  const measure = vi.spyOn(vnaBenchApi, "measure").mockRejectedValueOnce(refusal).mockRejectedValueOnce(refusal)
    .mockResolvedValue(bench([done()]));
  open();
  const press = await screen.findByRole("button", { name: "Измерить: FRX.831К.КБ1.3" });
  await waitFor(() => expect(press).toBeEnabled());   // no measurement before its plan: the plan carries the chain token
  fireEvent.click(press);
  const form = await screen.findByRole("form", { name: "Повторное измерение" });
  fireEvent.change(within(form).getByLabelText("Причина повторного измерения"), { target: { value: "не тот переход" } });
  fireEvent.click(within(form).getByRole("button", { name: "Измерить заново" }));
  await waitFor(() => expect(measure).toHaveBeenCalledTimes(2));
  // Refused again (a race): the form and the text stay; the next try sends the same reason.
  expect(within(await screen.findByRole("form", { name: "Повторное измерение" })).getByLabelText("Причина повторного измерения"))
    .toHaveValue("не тот переход");
  fireEvent.click(screen.getByRole("button", { name: "Измерить заново" }));
  await waitFor(() => expect(measure).toHaveBeenLastCalledWith("bench-1", 2, target, plan, "не тот переход"));
});

it.each([["chain_changed", "Состав переходов изменился после показа плана: порт 1: СИ.050 → СИ.055", ""],
  ["stand_side_differs", "Переход СИ.055 на стенде стоит стороной 2 к порту 1, а на странице — стороной 1", ": обновите страницу"],
  ["not_mating", "СИ.055 на стенде стоит стороной 2 (SMA розетка) к порту 1 — разверните переход и отметьте это на стенде", ""]])("%s since the plan: the server's sentence, a new plan, and no repeat by itself (VNA-T4c)", async (code, text, tail) => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(bench([]));
  const planned = vi.mocked(vnaBenchApi.plan).mockResolvedValueOnce({ ...plan, chain_token: "old" }).mockResolvedValue({ ...plan, chain_token: "new" });
  const measure = vi.spyOn(vnaBenchApi, "measure").mockRejectedValueOnce(new ApiError(text, 409, { code, message: text + tail })).mockResolvedValue(bench([done()]));
  open();
  const button = await screen.findByRole("button", { name: "Измерить: FRX.831К.КБ1.3" });
  await waitFor(() => expect(button).toBeEnabled());
  fireEvent.click(button);
  expect(await screen.findByText(text, { exact: false })).toBeInTheDocument();
  await waitFor(() => expect(planned).toHaveBeenCalledTimes(2));
  expect(measure).toHaveBeenCalledExactlyOnceWith("bench-1", 2, target, expect.objectContaining({ chain_token: "old" }));
  await waitFor(() => expect(button).toBeEnabled());
  fireEvent.click(button);
  await waitFor(() => expect(measure).toHaveBeenLastCalledWith("bench-1", 2, target, expect.objectContaining({ chain_token: "new" })));
});

it("a check of the VNA that waits is finished at the bench: the panel says so and measures nothing over it", async () => {
  const waits = bench([]);
  waits.session!.checks = [{ id: "c1", version: 3, kind: "monthly", status: "pending", phases: [{ key: "open_p1", label: "OPEN", status: "pending", connection_no: 1, connections_total: 3, result_text: null }],
    result_text: null, refusal: null, started_at: "2026-12-08T10:05:00+01:00", finished_at: null }];
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(waits);
  open();
  expect(await screen.findByText("Проверка ВАЦ не закончена. Закончите её в окне стенда: «Продолжить проверку ВАЦ».")).toBeInTheDocument();
  await waitFor(() => expect(vnaBenchApi.plan).toHaveBeenCalled());
  expect(screen.getAllByRole("button").map((button) => button.textContent)).toEqual(["Закрыть сеанс"]);
});

it("what a check has left on the cables is said off at the bench: the panel names it and measures nothing", async () => {
  const left = bench([]);
  left.session!.checks = [{ id: "c1", version: 3, kind: "weekly", status: "passed", phases: [], on_cables: { text: "Снимите ВО.004 с кабелей", press: "p1" }, result_text: null, refusal: null, started_at: "2026-12-08T10:05:00+01:00", finished_at: "2026-12-08T10:06:00+01:00" }];
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(left);
  open();
  expect(await screen.findByText("Снимите ВО.004 с кабелей и подтвердите это в окне стенда: «Снято — к изделиям».")).toBeInTheDocument();
  await waitFor(() => expect(vnaBenchApi.plan).toHaveBeenCalled());
  expect(screen.getAllByRole("button").map((button) => button.textContent)).toEqual(["Закрыть сеанс"]);
});

it("a failed check with its piece still on the cables: the panel sends to the checks and measures nothing", async () => {
  const failed = bench([]);
  failed.due = [{ kind: "weekly", due_at: null, last_at: "2026-12-08T10:06:00+01:00", status: "failed" }];
  failed.session!.checks = [{ id: "c1", version: 3, kind: "weekly", status: "failed", phases: [], on_cables: { text: "Снимите ВО.004 с кабелей", press: "p1" }, result_text: null, refusal: null, started_at: "2026-12-08T10:05:00+01:00",
    finished_at: "2026-12-08T10:06:00+01:00" }];
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(failed);
  open();
  expect(await screen.findByText("Проверка ВАЦ не пройдена — замеры остановлены. Что делать — в окне стенда: «Проверить ВАЦ».")).toBeInTheDocument();
  await waitFor(() => expect(vnaBenchApi.plan).toHaveBeenCalled());
  expect(screen.getAllByRole("button").map((button) => button.textContent)).toEqual(["Закрыть сеанс"]);
});

it("names what closing the session would lose: the calibration, each check, a reference curve that is being measured", () => {
  const state = bench([]), check = (kind: "weekly" | "reference", id: string) => ({ id, version: 3, kind, status: "pending" as const, phases: [], result_text: null, refusal: null,
    started_at: "2026-12-08T10:05:00+01:00", finished_at: null });
  state.session!.checks = [check("weekly", "a"), check("reference", "b"), check("reference", "c")];
  expect(sessionLosses(state, state.session!).slice(1)).toEqual(["еженедельная проверка ВАЦ", "съёмка эталонной кривой ВАЦ"]);
});
