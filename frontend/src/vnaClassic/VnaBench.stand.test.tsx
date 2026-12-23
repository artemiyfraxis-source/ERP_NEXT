import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { productionApi, type VswrTaskOverview } from "../api";
import { VnaBench } from "./VnaBench";
import { vnaBenchApi, type VnaBenchItem, type VnaBenchPlan, type VnaBenchSession, type VnaBenchState, type VnaBenchTarget } from "./vnaBenchApi";

/* VNA-T1: окно открывается как стенд. Данные выдуманные: номера, зав. №, ГРН — не настоящие. */

afterEach(() => vi.restoreAllMocks());
beforeEach(() => {
  vi.spyOn(vnaBenchApi, "targets").mockResolvedValue({ targets: [] });
  vi.spyOn(vnaBenchApi, "preview").mockImplementation(() => vnaBenchApi.state());
  vi.spyOn(vnaBenchApi, "history").mockResolvedValue({ rows: [{ id: "r1", measured_at: "2026-12-21T14:12:00+01:00", factory_number: "FRX.1.КБ2.2", serial_number: "x",
    product: "КБ2", item: "i", project: "p", task_number: "ПЗ-1", position: 2, attempt: 1, verdict: "pass", max_vswr: 1.19, max_vswr_mhz: 4820,
    norm_vswr_max: 1.35, operator: "О" }], truncated: false });
});

const part = (number: string) => ({ number, name: `Переход ${number}`, text: "3,5 мм вилка – 3,5 мм розетка", article: "ADP1A-35M-35F",
  serial_number: `S${number.slice(-3)}`, grn: `FRX.26.000${number.slice(-3)}` });
const stand = { source: "card" as const, ports: [
  { port: 1, cables: [part("СИ.100")], permanent: [part("СИ.106")] }, { port: 2, cables: [part("СИ.101")], permanent: [part("СИ.107")] }] };
const session = (extra: Partial<VnaBenchSession> = {}) => ({
  id: "s1", version: 3, status: "open", state: "ready", owned: true, error: null, started_at: "2026-12-21T10:00:00+01:00", operator: "Контролёр",
  steps: [{ key: "calibration", status: "passed", result_text: null, refusal: null, finished_at: "2026-12-21T10:10:00+01:00" }], command: null, items: [], checks: [],
  cables: [{ port: 1, cable: part("СИ.100"), adapter: part("СИ.106") }, { port: 2, cable: part("СИ.101"), adapter: part("СИ.107") }], ...extra }) as unknown as VnaBenchSession;
const state = (extra: Partial<VnaBenchState> = {}) => ({
  device: { pc_name: "ОТК-1", agent_online: true, vna_online: true, agent_version: "2.10.0", instrument_number: "СИ.900", instrument_id: "v", model: "Planar S50180",
    serial: "1", s2vna_ready: true, warmup_min: 95, temperatures: null, acm: null, refusal: null, read_at: null },
  calibration: { valid: true, calibrated_at: "2026-12-21T10:10:00+01:00", valid_until: "2026-12-21T23:00:00+01:00", reason: null, temperatures: null },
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
  expect(document.querySelectorAll(".vnac-strip")).toHaveLength(1);
  expect(document.querySelector(".vnac-strip")).toHaveTextContent("Сеанс не открыт");
  expect(await screen.findByText("FRX.1.КБ2.2")).toBeInTheDocument();   // «Последние замеры»
});

it("with a session and nothing chosen there is no «Измерить» button and no «выберите выше»: the tabs are there, the stand asks for a scan", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  render(<VnaBench canEdit />);
  expect(await screen.findByLabelText("Скан этикетки или номер")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Измерить" })).not.toBeInTheDocument();
  expect(screen.queryByText(/Выберите выше/)).not.toBeInTheDocument();
  expect(document.querySelector(".vnac-strip")).toHaveTextContent("Стенд готов — сканируйте изделие");
  // the way to choose without a scan: the tabs «Из ОТК / Своя сборка / СИ» are on screen at once
  expect(within(screen.getByRole("region", { name: "Что меряем" })).getByRole("button", { name: "Из ОТК" })).toBeInTheDocument();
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
  expect(document.querySelector(".vnac-strip")).toHaveTextContent("Готов к замеру");
});

it("an older answer without `stand` and `cables` still opens the window", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ cables: undefined }), stand: undefined }));
  render(<VnaBench canEdit />);
  expect(await screen.findByText("Порт 1")).toBeInTheDocument();
  expect(screen.getByText("Порт 2")).toBeInTheDocument();
});

/* ---- VNA-T1b: бюджет высоты, итог под схемой, следующее действие, отказ на звене, вкладки на месте ---- */

const pick = async (number: string) => {
  fireEvent.change(await screen.findByLabelText("Скан этикетки или номер"), { target: { value: number } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
};
const tabsOf = () => within(screen.getByRole("region", { name: "Что меряем" }));

it("puts the action row right after the chain in the DOM: «Измерить» and its reason are the next thing under the stand", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [kb] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  render(<VnaBench canEdit />);
  await pick("FRX.990К.КБ2.3");
  const action = await screen.findByRole("region", { name: "Действие" });
  expect(await within(action).findByRole("button", { name: "Измерить" })).toBeEnabled();
  expect(screen.getByRole("region", { name: "Стенд" }).nextElementSibling).toBe(action);
  // «Что меряем» is above the stand (tabs, then the stand, then the action): one place for every control
  expect(screen.getByRole("region", { name: "Что меряем" }).compareDocumentPosition(screen.getByRole("region", { name: "Стенд" }))
    & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});

const overview = (measured: number[]): VswrTaskOverview => ({
  task: { id: "t1", number: "ПЗ-0001", name: "Кабель КБ2", quantity: 3, project: "990К", item: "КБ2" },
  etk: { item_index: "990К.КБ2", revision: 1, current_revision: 1 },
  norm: { status: "ok", reason: "", vswr_max: 1.35, band_mhz: [1, 6000], length_m: 0.3, cable: "RG316", ends: [], loss: null },
  control: { mode: "all", every: null }, required: { total: 3, measured: measured.length },
  serials: [1, 2, 3, 4].map((position) => ({ position, serial_id: `s${position}`, serial_number: `ПЗ-0001-000${position}`, factory_number: `FRX.990К.КБ2.${position}`,
    status: "В работе", attempts: measured.includes(position) ? 1 : 0, in_sample: true,
    latest: measured.includes(position) ? { id: `m${position}`, verdict: "pass", max_vswr: 1.2 } as never : null })),
}) as unknown as VswrTaskOverview;
const finished = (code: "pass" | "fail", extra: Partial<VnaBenchItem> = {}): VnaBenchItem => ({
  id: "i1", version: 4, target: kb, plan, connections_total: 1, connections: [{ no: 1, status: code === "pass" ? "passed" : "failed", max_vswr: 1.2, max_mhz: 4870, measured_at: null }],
  trace: [{ mhz: 1, vswr: 1.05 }, { mhz: 4870, vswr: code === "pass" ? 1.21 : 1.62 }, { mhz: 6000, vswr: 1.1 }],
  verdict: { code, worst_vswr: code === "pass" ? 1.21 : 1.62, worst_mhz: 4870, norm_vswr: 1.35, uncertainty: 0.02, reason: null, final: true },
  refusal: null, recorded_at: "2026-12-21T12:34:00+01:00", recorded_to: "изделие FRX.990К.КБ2.3", ...extra });

it("after a pass: the verdict takes the action slot under the chain; «Измерить следующее» is primary, «Перемерить» secondary, «Записано» says when", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [finished("pass")] }) }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue(overview([1, 2, 3]));
  render(<VnaBench canEdit />);
  const result = await screen.findByRole("region", { name: "Замер" });
  expect(screen.getByRole("region", { name: "Стенд" }).nextElementSibling).toBe(result);   // the slot of the action row
  expect(screen.queryByRole("region", { name: "Действие" })).not.toBeInTheDocument();
  expect(within(result).getByText("ГОДЕН")).toBeInTheDocument();
  expect(result.querySelector(".vnac-outcome-numbers")).toHaveTextContent("КСВН 1,21 на 4 870 МГц · норма ≤ 1,35 · погрешность 0,02");
  expect(within(result).getByText(/^✓ Записано: изделие FRX\.990К\.КБ2\.3, 21\.12 \d\d:34$/)).toBeInTheDocument();
  const next = await within(result).findByRole("button", { name: "Измерить следующее: FRX.990К.КБ2.4" });
  const again = await within(result).findByRole("button", { name: "Перемерить" });
  expect(next).toHaveClass("primary");
  expect(again).toHaveClass("secondary");
  expect(next.compareDocumentPosition(again) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  // the item selector and the counter refresh from the task
  expect(await screen.findByText("3 из 4 измерено")).toBeInTheDocument();
});

it("after a pass with nothing left in the task: «Готово — выбрать другое»", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [finished("pass")] }) }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  const rows = overview([1, 2, 3]);
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue({ ...rows, serials: rows.serials.slice(0, 3).map((row, index) => index === 2 ? row : row),
    task: { ...rows.task, quantity: 3 } } as VswrTaskOverview);
  render(<VnaBench canEdit />);
  const result = await screen.findByRole("region", { name: "Замер" });
  expect(await within(result).findByRole("button", { name: /^(Готово — выбрать другое|К карточке ОТК)$/ })).toHaveClass("primary");
});

it("after a fail «Перемерить» is primary and first; a КБ result says «Записано …» from the server, never «Не записано»", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [finished("fail")] }) }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue(overview([1, 2]));
  render(<VnaBench canEdit />);
  const result = await screen.findByRole("region", { name: "Замер" });
  expect(within(result).getByText("НЕ ГОДЕН")).toBeInTheDocument();
  const again = await within(result).findByRole("button", { name: "Перемерить" });
  expect(again).toHaveClass("primary");
  const next = await within(result).findByRole("button", { name: "Измерить следующее: FRX.990К.КБ2.4" });
  expect(next).toHaveClass("secondary");
  expect(again.compareDocumentPosition(next) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(within(result).getByText(/^✓ Записано: изделие FRX\.990К\.КБ2\.3/)).toBeInTheDocument();
  expect(within(result).queryByText(/Не записано/)).not.toBeInTheDocument();
});

it("«Измерить следующее» only selects the next item: its plan is requested, no measure command is sent", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [finished("pass")] }) }));
  const planned = vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  const measure = vi.spyOn(vnaBenchApi, "measure");
  const connection = vi.spyOn(vnaBenchApi, "nextConnection");
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue(overview([1, 2, 3]));
  render(<VnaBench canEdit />);
  const result = await screen.findByRole("region", { name: "Замер" });
  fireEvent.click(await within(result).findByRole("button", { name: "Измерить следующее: FRX.990К.КБ2.4" }));
  await waitFor(() => expect(planned).toHaveBeenLastCalledWith("s1", expect.objectContaining({ kind: "assembly", task_id: "t1", position: 4 })));
  expect(measure).not.toHaveBeenCalled();
  expect(connection).not.toHaveBeenCalled();
  expect(await screen.findByRole("button", { name: "Измерить" })).toBeEnabled();   // the operator connects the next item, then measures
});

const own: VnaBenchTarget = { kind: "adhoc", connector_a: "SMA-C316P", connector_b: "SMA-C316P", cable: "RG316", length_mm: 500, name: "Сборка RG316, 500 мм", factory_number: "С-17" };

it("an own assembly result never claims «Не записано»: it says it is in the VNA journal; «Следующая сборка» opens clean fields with the cursor", async () => {
  const result = finished("fail", { target: own, recorded_at: null, recorded_to: null,
    connections: [{ no: 1, status: "failed", max_vswr: 1.62, max_mhz: 4870, measured_at: "2026-12-21T12:34:00+01:00" }] });
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [result] }) }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(vnaBenchApi, "adhocChoices").mockResolvedValue({ connectors: [], cables: [], cable_types: [] });
  const measure = vi.spyOn(vnaBenchApi, "measure");
  render(<VnaBench canEdit />);
  const shown = await screen.findByRole("region", { name: "Замер" });
  expect(within(shown).getByText(/^✓ Сохранено в журнале замеров ВАЦ, 21\.12 \d\d:34$/)).toBeInTheDocument();
  expect(within(shown).queryByText(/Не записано/)).not.toBeInTheDocument();
  fireEvent.click(within(shown).getByRole("button", { name: "Следующая сборка — выберите" }));
  // the previous assembly is no longer the target: its result is gone, the fields are open and empty, the cursor in the first one
  await waitFor(() => expect(screen.queryByText("НЕ ГОДЕН")).not.toBeInTheDocument());
  const type = await screen.findByRole("button", { name: /^Тип кабеля/ });
  await waitFor(() => expect(type).toHaveFocus());
  expect(screen.getByLabelText("Длина, мм")).toHaveValue("");
  expect(screen.getByLabelText("Заводской №")).toHaveValue("");
  expect(screen.queryByRole("button", { name: "Перемерить" })).not.toBeInTheDocument();
  expect(measure).not.toHaveBeenCalled();
});

it("«Прервать» stays in the action row while a measurement runs, even after the operator scanned the next item", async () => {
  const running = { ...finished("pass"), verdict: null, recorded_at: null, recorded_to: null,
    connections: [{ no: 1, status: "running" as const, max_vswr: null, max_mhz: null, measured_at: null }] };
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [running],
    command: { label: "замер изделия", state: "running", since: "2026-12-21T12:33:00+01:00" } }) }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue(overview([1, 2]));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [{ ...kb, position: 4, serial: "FRX.990К.КБ2.4" }] });
  render(<VnaBench canEdit />);
  expect(await screen.findByRole("button", { name: "Прервать" })).toBeEnabled();
  await pick("FRX.990К.КБ2.4");
  await waitFor(() => expect(within(screen.getByRole("group", { name: "Цепочка подключения" })).getByRole("heading", { name: /FRX\.990К\.КБ2\.4/ })).toBeInTheDocument());
  const action = screen.getByRole("region", { name: "Действие" });
  expect(within(action).getByRole("button", { name: "Прервать" })).toBeEnabled();
  expect(action).toHaveTextContent("Идёт замер FRX.990К.КБ2.3");
  expect(within(action).queryByRole("button", { name: "Измерить" })).not.toBeInTheDocument();
  const abort = vi.spyOn(vnaBenchApi, "abort").mockResolvedValue(state());
  fireEvent.click(within(action).getByRole("button", { name: "Прервать" }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Прервать сеанс?" })).getByRole("button", { name: "Прервать сеанс" }));
  await waitFor(() => expect(abort).toHaveBeenCalledWith("s1", 3, false));
});

it("a refusal naming a link: red on that link with its cause, «заменить» there, candidates as rows with «поставить»; the cause is said once", async () => {
  const si: VnaBenchTarget = { kind: "instrument", instrument_id: "si-035", number: "СИ.035", name: "Переход", serial_number: "N1",
    left: [{ instrument_id: "f27", reversed: false }] };
  const choice = (id: string, number: string) => ({ instrument_id: id, number, name: "Переход", text: "SMA вилка – SMA розетка", reversed: false, measured: true,
    article: "SMA-MF-A", serial_number: `S${number.slice(-3)}`, grn: `FRX.26.000${number.slice(-3)}` });
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [si] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, norm_vswr: null, refusal: { code: "adapter_band", message: "Переход СИ.027 годен только до 4 ГГц, а норма изделия — до 6 ГГц" },
    fixture_suggestion: { left: [{ instrument_id: "f27", reversed: false }], right: [], choices: { left: [choice("f27", "СИ.027"), choice("f41", "СИ.041")], right: [] } } } as VnaBenchPlan);
  render(<VnaBench canEdit />);
  await pick("СИ.035");
  const chain = await screen.findByRole("group", { name: "Цепочка подключения" });
  await waitFor(() => expect(chain.querySelector("[data-fault]")).not.toBeNull());
  const faulty = chain.querySelector("[data-fault]") as HTMLElement;
  expect(faulty).toHaveTextContent("СИ.027");
  expect(within(faulty).getByText("годен только до 4 ГГц, а норма изделия — до 6 ГГц")).toBeInTheDocument();
  expect(await within(faulty).findByText("заменить ▾")).toBeInTheDocument();   // выбранное ушло на сервер и с отказом плана
  const strip = document.querySelector(".vnac-strip")!;
  expect(strip).toHaveAttribute("data-tone", "danger");
  expect(strip).toHaveTextContent("Замер невозможен: переход СИ.027 не годится");
  expect(strip.textContent).not.toContain("4 ГГц");
  const action = screen.getByRole("region", { name: "Действие" });
  expect(action.textContent).not.toContain("4 ГГц");   // beside the button: what to do, not the cause again
  expect(within(action).getByRole("button", { name: "Измерить" })).toBeDisabled();
  const swap = screen.getByRole("region", { name: "Замена СИ.027" });
  expect(within(swap).getByRole("columnheader", { name: "ГРН" })).toBeInTheDocument();
  const onSide = vi.spyOn(vnaBenchApi, "plan");
  fireEvent.click(within(swap).getAllByRole("button", { name: "поставить" })[0]);
  await waitFor(() => expect(onSide).toHaveBeenLastCalledWith("s1", expect.objectContaining({ left: [{ instrument_id: "f41", reversed: false }] })));
});

it("a slot not filled yet is amber «Не хватает перехода на порту 2», not red «Замер невозможен»", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [kb] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, refusal: { code: "no_adapter", message: "На порту 2 нет перехода к стороне Б" } });
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue(overview([1, 2]));
  render(<VnaBench canEdit />);
  await pick("FRX.990К.КБ2.3");
  await waitFor(() => expect(document.querySelector(".vnac-strip")).toHaveTextContent("Не хватает перехода на порту 2"));
  expect(document.querySelector(".vnac-strip")).toHaveAttribute("data-tone", "warn");
  expect(document.querySelector(".vnac-strip")!.textContent).not.toMatch(/Замер невозможен/);
  const missing = document.querySelector(".vnac-stand-missing") as HTMLElement;
  expect(missing).toHaveTextContent("На порту 2 нет перехода к стороне Б");
  expect(missing.closest(".vnac-stand-side-2")).not.toBeNull();   // drawn on the side of port 2
  // the norm stays in the top line (from the task) while the plan is refused
  await waitFor(() => expect(screen.getByRole("region", { name: "Что меряем" })).toHaveTextContent("КСВН ≤ 1,35"));
});

it("keeps the tabs «Из ОТК / Своя сборка / СИ» in one place in every state: nothing chosen, an СИ, a refusal, a running measurement", async () => {
  const tabs = () => ["Из ОТК", "Своя сборка", "СИ (переход)"].map((name) => tabsOf().getByRole("button", { name }));
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  const { unmount } = render(<VnaBench canEdit />);
  await screen.findByRole("region", { name: "Что меряем" });
  expect(tabs()).toHaveLength(3);
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [{ kind: "instrument", instrument_id: "si-035", number: "СИ.035", name: "Переход", serial_number: null }] });
  const planned = vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, refusal: { code: "invalid", message: "Нет файла перехода" } });
  await pick("СИ.035");
  await waitFor(() => expect(planned).toHaveBeenCalled());
  expect(tabs()).toHaveLength(3);
  expect(tabsOf().getByRole("button", { name: "СИ (переход)" })).toHaveAttribute("aria-pressed", "true");
  unmount();
  read.mockResolvedValue(state({ session: session({ command: { label: "замер изделия", state: "running", since: "2026-12-21T12:33:00+01:00" },
    items: [{ ...finished("pass"), verdict: null, recorded_at: null, connections: [{ no: 1, status: "running", max_vswr: null, max_mhz: null, measured_at: null }] }] }) }));
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue(overview([1, 2]));
  render(<VnaBench canEdit />);
  await screen.findByRole("region", { name: "Что меряем" });
  expect(tabs().every((button) => (button as HTMLButtonElement).disabled)).toBe(true);   // there, locked while measuring
  // measuring: one status line, «Прервать» in the action slot, no second grey bar
  expect(await screen.findByRole("button", { name: "Прервать" })).toBeInTheDocument();
  expect(screen.getByRole("region", { name: "Действие" })).toContainElement(screen.getByRole("button", { name: "Прервать" }));
  expect(document.querySelector(".vna-bench-command")).toBeNull();
  expect(document.querySelector(".vnac-strip")).toHaveTextContent("Идёт замер FRX.990К.КБ2.3");
});

it("a viewer sees the faulty link but no pointer at a replacement table he does not have", async () => {
  const si: VnaBenchTarget = { kind: "instrument", instrument_id: "si-035", number: "СИ.035", name: "Переход", serial_number: "N1",
    left: [{ instrument_id: "f27", reversed: false }] };
  const choice = (id: string, number: string) => ({ instrument_id: id, number, name: "Переход", text: "SMA", reversed: false, measured: true });
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [si] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, refusal: { code: "adapter_band", message: "Переход СИ.027 годен только до 4 ГГц" },
    fixture_suggestion: { left: [{ instrument_id: "f27", reversed: false }], right: [], choices: { left: [choice("f27", "СИ.027"), choice("f41", "СИ.041")], right: [] } } } as VnaBenchPlan);
  render(<VnaBench canEdit={false} />);
  await pick("СИ.035");
  await waitFor(() => expect(document.querySelector("[data-fault]")).not.toBeNull());
  expect(screen.queryByText(/подходящие ниже/)).not.toBeInTheDocument();
  expect(screen.queryByRole("region", { name: "Замена СИ.027" })).not.toBeInTheDocument();
  expect(document.querySelector(".vnac-strip")).toHaveTextContent("Только просмотр");
});
