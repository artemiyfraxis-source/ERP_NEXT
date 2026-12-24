import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { productionApi } from "./api";
import { VnaBench } from "./VnaBench";
import { vnaBenchApi, type VnaBenchPlan, type VnaBenchState, type VnaBenchTarget, type VnaPlanBefore } from "./vnaBenchApi";

/* Сеанс открыт: главная клавиша в трёх состояниях калибровки. План до сеанса (#1661) её не меняет: файл проходит и на окне до него. */

vi.mock("./vnaQueueApi", async (original) => ({ ...await original<typeof import("./vnaQueueApi")>(), loadVnaQueue: () => new Promise(() => {}) }));
const kb = { kind: "assembly", task_id: "t1", task_number: "ПЗ-1", position: 3, serial: "FRX.990К.КБ2.3", name: "Кабель", item: "КБ2", operation_id: "op" } as VnaBenchTarget;
const tnc = { kind: "instrument", instrument_id: "x1", number: "ВО.950", name: "Переход", serial_number: null } as VnaBenchTarget;
const FF = "3,5 мм розетка – 3,5 мм розетка", card = (id: string, number: string, text = FF) => ({ instrument_id: id, number, name: "Переход", text, article: "", serial_number: "", grn: "", reversed: false, measured: true });
const plan = (extra: object = {}) => ({ screen_name: "КБ", band_mhz: [1, 6000], points: 1601, ifbw_hz: 1000, power_dbm: 0, traces: [], norm_vswr: 1.35, norm_source: "ЭТК", uncertainty: 0.02, connection_hint: "", refusal: null, adapters: [], ...extra }) as unknown as VnaBenchPlan;
const pairPlan = plan({ adapters: null, pair_series: "TNC", pair_choices: [card("p1", "ВО.975", "SMA розетка – TNC розетка")], refusal: { code: "no_adapter", message: "нужна пара" } });
const portPlan = plan({ stand: { can_build: false, reason: "не стыкуется", ports: [{ port: 1, item_face: "SMA вилка", port_face: "3,5 мм вилка", on_port: "ВО.912", fits: false, reason: "не стыкуется", adapters: [card("a4", "ВО.914")] },
  { port: 2, item_face: "SMA розетка", port_face: "3,5 мм вилка", on_port: "ВО.913", fits: true, reason: "", adapters: [] }] }, refusal: { code: "no_adapter", message: "поставьте переход (ВО.914)" } });
const CALIBRATION = { none: { valid: false, calibrated_at: null, valid_until: null, reason: null }, valid: { valid: true, calibrated_at: "2026-12-22T09:00:00+01:00", valid_until: "2099-12-22T19:00:00+01:00", reason: null },
  expired: { valid: false, calibrated_at: "2026-12-22T09:00:00+01:00", valid_until: "2026-12-22T19:00:00+01:00", reason: "Истекли 10 часов" } };
const state = (calibration: keyof typeof CALIBRATION) => ({ device: { pc_name: "ПК", agent_online: true, vna_online: true, instrument_number: "ВО.902", instrument_id: "v", model: "Planar", serial: "1", s2vna_ready: true, warmup_min: 90, refusal: null },
  calibration: { ...CALIBRATION[calibration], temperatures: null }, due: [],
  stand: { source: "session", stored: true, links: [1, 2].map((port) => ({ port, unused: null, links: [] })), ports: [1, 2].map((port) => ({ port, cables: [{ number: `ВО.91${port + 7}`, text: "SMA вилка – N вилка" }], permanent: [{ number: `ВО.91${port + 1}`, text: "3,5 мм вилка – 3,5 мм розетка" }] })) },
  session: { id: "s1", version: 1, status: "open", state: "ready", owned: true, error: null, started_at: "2026-12-22T09:00:00+01:00", operator: "Контролёр", steps: [{ key: "calibration", status: calibration === "none" ? "pending" : "passed", result_text: null, refusal: null, finished_at: null }], command: null, items: [], checks: [],
    cables: [1, 2].map((port) => ({ port, cable: { number: `ВО.91${port + 7}` }, adapter: { number: `ВО.91${port + 1}` } })) } }) as unknown as VnaBenchState;
beforeEach(() => {
  vi.spyOn(vnaBenchApi, "targets").mockResolvedValue({ targets: [] });
  vi.spyOn(vnaBenchApi, "history").mockResolvedValue({ rows: [], truncated: false });
  vi.spyOn(productionApi, "vswrTask").mockImplementation(() => new Promise(() => {}));
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] } as never);
});
afterEach(() => { vi.restoreAllMocks(); });

it.each([
  ["not calibrated", "none", "a КБ", kb, plan(), "Откалибровать АКМ"], ["not calibrated", "none", "a СИ that needs a pair", tnc, pairPlan, "Откалибровать АКМ"], ["not calibrated", "none", "a port that needs an adapter", tnc, portPlan, "Откалибровать АКМ"],
  ["calibrated", "valid", "a КБ", kb, plan(), "Измерить"], ["calibrated", "valid", "a СИ that needs a pair", tnc, pairPlan, "Выбрать парный переход"], ["calibrated", "valid", "a port that needs an adapter", tnc, portPlan, "Поставить переход на порт 1"],
  ["expired", "expired", "a КБ", kb, plan(), "Откалибровать заново"], ["expired", "expired", "a СИ that needs a pair", tnc, pairPlan, "Откалибровать заново"], ["expired", "expired", "a port that needs an adapter", tnc, portPlan, "Откалибровать заново"],
] as const)("a session %s (%s), %s: the main key", async (_when, calibration, _what, target, answer, key) => {
  const now = state(calibration);
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(now);
  vi.spyOn(vnaBenchApi, "preview").mockResolvedValue(now);
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [target] });
  const planned = vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(answer);
  render(<VnaBench canEdit />);
  fireEvent.change(await screen.findByLabelText("Скан этикетки или номер"), { target: { value: "номер" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  await waitFor(() => expect(planned).toHaveBeenCalled());
  if (calibration !== "valid") fireEvent.click(await screen.findByLabelText(/Разъёмы осмотрены/));
  await waitFor(() => expect(Array.from(document.querySelectorAll(".vna-bench button.primary:not(:disabled)")).map((button) => button.textContent)).toEqual([key]));
  if (calibration !== "valid") expect(screen.queryByRole("button", { name: /^(Выбрать парный переход|Поставить переход на порт \d)$/ })).not.toBeInTheDocument();   // выбирают после калибровки
});

/* КБ и своя сборка: переходы до сеанса не выбирают, и всё, что уходит серверу от «Открыть сеанс» до замера, — такое же, как до #1665. */
const own = { kind: "adhoc", connector_a: "SMA-C316P", connector_b: "SMA-CR316P", cable: "RG-316", length_mm: 300, name: "Сборка" } as unknown as VnaBenchTarget;
it.each([["a КБ", kb, { assembly: { task_id: "t1", operation_id: "op" } }, {}], ["an own assembly", own, undefined, { factory_number: null }]] as const)("%s from no session to the measurement: the requests, one by one", async (_what, target, opens, numbered) => {
  const link = (id: string, number: string, carried: boolean) => ({ ...card(id, number), turnable: true, source: carried ? "carried-over" : "proposed-confirmed", set_at: "2026-12-22T09:05:00+01:00", confirmed: !carried, carried_over: carried, status: null, f_max_ghz: null, resource_used: null, resource_limit: null, control_due: null, problem: null });
  const adapters = [["a4", "ВО.914", "A"], ["a5", "ВО.915", "B"]].map(([id, number, end]) => ({ ...card(id, number), end, characterized: true, corrected: true, side_to_port: 1 }));
  const answer = plan({ adapters, chain_token: "t1", ...(target.kind === "adhoc" ? { chain: { manual: false, warnings: [], ports: [] } } : {}) });
  const at = (version: number, carried: [boolean, boolean]) => { const one = state("valid"); return { ...one, session: { ...one.session, version }, stand: { ...one.stand, links: [{ port: 1, unused: null, links: [link("a4", "ВО.914", carried[0])] }, { port: 2, unused: null, links: [link("a5", "ВО.915", carried[1])] }] } } as unknown as VnaBenchState; };
  let now = { ...state("none"), session: null, stand: { ...state("none").stand, source: "card", links: undefined } } as unknown as VnaBenchState;
  vi.spyOn(vnaBenchApi, "state").mockImplementation(async () => now);
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [target] });
  vi.spyOn(vnaBenchApi, "planBefore").mockResolvedValue({ ...answer, target_refusal: null } as unknown as VnaPlanBefore);
  const planned = vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(answer), preview = vi.spyOn(vnaBenchApi, "preview").mockImplementation(async () => now), measure = vi.spyOn(vnaBenchApi, "measure").mockImplementation(async () => now);
  const start = vi.spyOn(vnaBenchApi, "startSession").mockImplementation(async () => (now = at(1, [true, true])));
  const put = vi.spyOn(vnaBenchApi, "stand").mockImplementation(async (_id, version) => (now = at(version + 1, [false, version === 1])));
  render(<VnaBench canEdit />);
  fireEvent.change(await screen.findByLabelText("Скан этикетки или номер"), { target: { value: "номер" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  await waitFor(() => expect(document.querySelector(".vb-steps")).toHaveTextContent("Приготовить ВО.914, ВО.915"));
  fireEvent.click(screen.getByRole("button", { name: /^Открыть сеанс/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Подтвердить стенд" }));
  const key = await screen.findByRole("button", { name: "Измерить" });
  await waitFor(() => { expect(key).toBeEnabled(); expect(put).toHaveBeenCalledTimes(2); });
  fireEvent.click(screen.getByRole("button", { name: "Измерить" }));
  await waitFor(() => expect(measure).toHaveBeenCalled());
  expect(start.mock.calls).toEqual([[opens ?? {}]]);
  expect(planned.mock.calls.every((call) => call[0] === "s1" && JSON.stringify(call[1]) === JSON.stringify(target))).toBe(true);
  expect(put.mock.calls).toEqual([["s1", 1, 1, [{ instrument_id: "a4", reversed: false, source: "carried-over" }]], ["s1", 2, 2, [{ instrument_id: "a5", reversed: false, source: "carried-over" }]]]);
  expect(preview.mock.calls.every((call) => call[0] === "s1" && JSON.stringify(call[2]) === JSON.stringify(target))).toBe(true);
  expect(preview).toHaveBeenCalled();
  expect(measure.mock.calls).toEqual([["s1", 3, { ...target, ...numbered }, answer]]);
});
