import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { VnaBench } from "./VnaBench";
import { vnaBenchApi, type VnaBenchPlan, type VnaBenchSession, type VnaBenchState, type VnaBenchTarget } from "./vnaBenchApi";

/* VNA-T1: окно открывается как стенд. Данные выдуманные: номера, зав. №, ГРН — не настоящие. */

afterEach(() => vi.restoreAllMocks());
beforeEach(() => {
  vi.spyOn(vnaBenchApi, "targets").mockResolvedValue({ targets: [] });
  vi.spyOn(vnaBenchApi, "preview").mockImplementation(() => vnaBenchApi.state());
  vi.spyOn(vnaBenchApi, "history").mockResolvedValue({ rows: [{ id: "r1", measured_at: "2026-12-21T14:12:00+03:00", factory_number: "FRX.1.КБ2.2", serial_number: "x",
    product: "КБ2", item: "i", project: "p", task_number: "ПЗ-1", position: 2, attempt: 1, verdict: "pass", max_vswr: 1.19, max_vswr_mhz: 4820,
    norm_vswr_max: 1.35, operator: "О" }], truncated: false });
});

const part = (number: string) => ({ number, name: `Переход ${number}`, text: "3,5 мм вилка – 3,5 мм розетка", article: "ADP1A-35M-35F",
  serial_number: `S${number.slice(-3)}`, grn: `FRX.26.000${number.slice(-3)}` });
const stand = { source: "card" as const, ports: [
  { port: 1, cables: [part("СИ.100")], permanent: [part("СИ.106")] }, { port: 2, cables: [part("СИ.101")], permanent: [part("СИ.107")] }] };
const session = (extra: Partial<VnaBenchSession> = {}) => ({
  id: "s1", version: 3, status: "open", state: "ready", owned: true, error: null, started_at: "2026-12-21T10:00:00+03:00", operator: "Контролёр",
  steps: [{ key: "calibration", status: "passed", result_text: null, refusal: null, finished_at: "2026-12-21T10:10:00+03:00" }], command: null, items: [], checks: [],
  cables: [{ port: 1, cable: part("СИ.100"), adapter: part("СИ.106") }, { port: 2, cable: part("СИ.101"), adapter: part("СИ.107") }], ...extra }) as unknown as VnaBenchSession;
const state = (extra: Partial<VnaBenchState> = {}) => ({
  device: { pc_name: "ОТК-1", agent_online: true, vna_online: true, agent_version: "2.10.0", instrument_number: "СИ.900", instrument_id: "v", model: "Planar S50180",
    serial: "1", s2vna_ready: true, warmup_min: 95, temperatures: null, acm: null, refusal: null, read_at: null },
  calibration: { valid: true, calibrated_at: "2026-12-21T10:10:00+03:00", valid_until: "2026-12-21T23:00:00+03:00", reason: null, temperatures: null },
  due: [], session: session(), stand, ...extra }) as unknown as VnaBenchState;

const kb: VnaBenchTarget = { kind: "assembly", task_id: "t1", task_number: "ПЗ-0001", position: 3, serial: "FRX.990К.КБ2.3", name: "Кабель КБ2", item: "990К.КБ2", operation_id: "op" };
const plan = { screen_name: "КБ", band_mhz: [1, 6000], points: 1601, ifbw_hz: 1000, power_dbm: 0, traces: [], norm_vswr: 1.35, norm_source: "ЭТК", uncertainty: 0.01,
  connection_hint: "Порт 1 — сторона А", refusal: null, adapters: [{ end: "A", instrument_id: "a1", number: "СИ.008", name: "n", text: "3,5 мм розетка – розетка",
    characterized: true, article: "ADP1A-35F-35F", serial_number: "A8", grn: "FRX.26.000008" }] } as unknown as VnaBenchPlan;

it("opens as the stand without a session: cables from the card, «Открыть сеанс», recent measures, one status line", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: null }));
  render(<VnaBench canEdit />);
  const chain = await screen.findByRole("group", { name: "Цепочка подключения" });
  expect(chain).toHaveTextContent("СИ.100");
  expect(chain).toHaveTextContent("зав. № S106");
  expect(chain).toHaveTextContent("ГРН FRX.26.000106");
  expect(within(chain).getByRole("heading", { name: "Сканируйте изделие или СИ" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Открыть сеанс" })).toBeInTheDocument();
  expect(document.querySelectorAll(".vna-strip")).toHaveLength(1);
  expect(document.querySelector(".vna-strip")).toHaveTextContent("Сеанс не открыт");
  expect(await screen.findByText("FRX.1.КБ2.2")).toBeInTheDocument();   // «Последние замеры»
});

it("with a session and nothing chosen there is no «Измерить» button; the reason stands beside the place of the action", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  render(<VnaBench canEdit />);
  expect(await screen.findByLabelText("Скан этикетки или номер")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Измерить" })).not.toBeInTheDocument();
  expect(screen.getByText(/Выберите выше, что меряем/)).toBeInTheDocument();
  expect(document.querySelector(".vna-strip")).toHaveTextContent("Стенд готов — сканируйте изделие");
  expect(screen.getByRole("button", { name: "выбрать без скана" })).toBeInTheDocument();   // the way to choose without a scan stays
  expect(screen.getByRole("region", { name: "Последние замеры" })).toBeInTheDocument();
});

it("an item chosen: its title is the middle of the stand, the adapters of the plan are drawn, «Измерить» appears", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [kb] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  render(<VnaBench canEdit />);
  fireEvent.change(await screen.findByLabelText("Скан этикетки или номер"), { target: { value: "FRX.990К.КБ2.3" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  const chain = await screen.findByRole("group", { name: "Цепочка подключения" });
  await waitFor(() => expect(chain).toHaveTextContent("СИ.008"));
  expect(within(chain).getByRole("heading", { name: "FRX.990К.КБ2.3 · Кабель КБ2" })).toBeInTheDocument();
  expect(chain).toHaveTextContent("ADP1A-35F-35F");
  expect(await screen.findByRole("button", { name: "Измерить" })).toBeInTheDocument();
  expect(document.querySelector(".vna-strip")).toHaveTextContent("Готов к замеру");
});

it("an older answer without `stand` and `cables` still opens the window", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ cables: undefined }), stand: undefined }));
  render(<VnaBench canEdit />);
  expect(await screen.findByText("Порт 1")).toBeInTheDocument();
  expect(screen.getByText("Порт 2")).toBeInTheDocument();
});
