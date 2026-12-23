import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ApiError, productionApi } from "./api";
import { VnaBench, kitHint, kitPlane } from "./VnaBench";
import {
  vnaBenchApi,
  type KitPiece,
  type KitView,
  type VnaBenchSession,
  type VnaBenchState,
  type VnaBenchStep,
  type VnaBenchTarget,
} from "./vnaBenchApi";
import { kitMainAction } from "./vnaBenchWorkflow";

/* «Характеристика мер» SMA-MF06: формы — как `_kit_view` в backend/app/workflows/vna_bench_api.py. */

afterEach(() => { vi.restoreAllMocks(); });

const passed = (key: VnaBenchStep["key"]): VnaBenchStep => ({ key, status: "passed", result_text: null, refusal: null, finished_at: "2026-11-23T10:00:00+01:00" });
const calibrated = (["calibration", "confidence", "load_port1", "load_port2"] as const).map(passed);
const capture = (current = true) => ({ command_id: "c", captured_at: "2026-11-23T10:05:00+01:00", summary: "|Γ| 0,9900…0,9900", current, fixtures: [] });

function piece(kind: KitPiece["kind"], gender: KitPiece["gender"], extra: Partial<KitPiece> = {}): KitPiece {
  const low = gender === "female" && (kind === "OPEN" || kind === "SHORT");
  return {
    id: `${kind}-${gender}`, label: `${kind}-${gender === "female" ? "F" : "M"}`, kind, gender, gender2: kind === "THRU" ? gender : null,
    name: `${kind} ${gender}`, f_min_hz: 0, f_max_hz: low ? 3e9 : 6e9, version: 2, bands: low ? ["low"] : ["low", "high"],
    fixtures_needed: gender === "female" ? 0 : kind === "THRU" ? 2 : 1, in_band: true, state: "none", active: false,
    captures: {}, preview: null, plane: "Плоскости соединения вилок SMA тестовых кабелей (АКМ-калибровка)", can_save: false,
    latest_revision: null, ...extra,
  };
}

// The server's order: female pieces (direct) first, then male ones (through fixtures).
const ALL = (["female", "male"] as const).flatMap((gender) => (["OPEN", "SHORT", "LOAD", "THRU"] as const).map((kind) => piece(kind, gender)));

function view(extra: Partial<KitView> = {}): KitView {
  return {
    kit: { id: "kit", number: "СИ.004", name: "Набор SMA-MF06", version: 9, generation: 0, hash: null, manifest: null },
    band: "low",
    bands: [{ key: "low", label: "до 3 ГГц", start_mhz: 2, stop_mhz: 3000, points: 2999, step_mhz: 1 },
      { key: "high", label: "3–6 ГГц", start_mhz: 3000, stop_mhz: 6000, points: 3001, step_mhz: 1 }],
    torque: "0,56 Н·м", pieces: ALL, missing: [], fixtures: [],
    fixture_choices: [{ instrument_id: "f8", number: "СИ.008", name: "Переход SMA" }, { instrument_id: "f9", number: "СИ.009", name: "Переход SMA" }],
    can_activate: false, activation: null, ...extra,
  };
}

const session = (kit: KitView, extra: Partial<VnaBenchSession> = {}): VnaBenchSession => ({
  id: "s1", version: 5, status: "open", state: "ready", owned: true, error: null, started_at: "2026-11-23T09:00:00+01:00",
  operator: "Контролёр", steps: calibrated, command: null, items: [], checks: [], characterization: kit, ...extra,
});

const state = (kit: KitView | null, extra: Partial<VnaBenchState> = {}): VnaBenchState => ({
  device: {
    pc_name: "ОТК-121", agent_online: true, agent_version: "2.10.0", instrument_number: "СИ.002", instrument_id: "si-002",
    model: "Planar S50180", serial: "26030095", s2vna_ready: true, warmup_min: 95,
    temperatures: { vna_c: [31.2, 30.8], acm_c: 30.9 }, acm: { model: "ACM2520", serial: "26140008" }, refusal: null, read_at: null,
  },
  calibration: { valid: true, calibrated_at: "2026-11-23T09:30:00+01:00", valid_until: "2026-11-23T13:30:00+01:00", reason: null, temperatures: null },
  due: [], session: kit ? session(kit) : null, ...extra,
});

const done = (band: "low" | "high") => ALL.map((item) => item.bands.includes(band)
  ? { ...item, captures: { ...item.captures, [band]: capture() } } : item);

it("guides the pass: female pieces directly, then the fixture of the current calibration, then the male piece", () => {
  expect(kitMainAction(state(view()), null, [null, null])).toMatchObject({ kind: "kit-capture", label: "Снять OPEN-F",
    capture: { standard_id: "OPEN-female", fixtures: [] } });
  const females = view({ pieces: ALL.map((item) => item.gender === "female" ? { ...item, captures: { low: capture() } } : item) });
  expect(kitMainAction(state(females), null, [null, null]).reason).toBe("Выберите оснастку розетка–розетка для порта 1");
  expect(kitMainAction(state(females), null, ["f8", null])).toMatchObject({ label: "Снять оснастку СИ.008", capture: { fixture_id: "f8" } });
  const fixture = view({ ...females, fixtures: [{ instrument_id: "f8", number: "СИ.008", bands: { low: { captured_at: "", summary: "", current: true } } }] });
  expect(kitMainAction(state(fixture), null, ["f8", null])).toMatchObject({ label: "Снять OPEN-M",
    capture: { standard_id: "OPEN-male", fixtures: [{ instrument_id: "f8" }] } });   // the box was not shown: the side is not said
  expect(kitMainAction(state(fixture), null, ["f8", null], [false, null])).toMatchObject({ capture: { fixtures: [{ instrument_id: "f8", reversed: false }] } });   // shown and left unticked: said
  // «Оснастка развёрнута» goes to the server as `reversed`: the stored fixture curve is then used the other way round.
  expect(kitMainAction(state(fixture), null, ["f8", null], [true, false])).toMatchObject({
    capture: { standard_id: "OPEN-male", fixtures: [{ instrument_id: "f8", reversed: true }] } });
  // The same F–F fixture on both ports is refused before the server sees it.
  const thru = view({ ...fixture, pieces: fixture.pieces.map((item) => item.kind === "THRU" && item.gender === "male" ? item : { ...item, captures: { low: capture() } }) });
  expect(kitMainAction(state(thru), null, ["f8", "f8"]).reason).toBe("На порты 1 и 2 нужны разные оснастки");
});

it("moves to the second pass, saves, activates and stops when the kit is active", () => {
  expect(kitMainAction(state(view({ pieces: done("low") })), null, ["f8", "f9"])).toMatchObject({ kind: "kit-band", band: "high",
    label: "Перейти к проходу «3–6 ГГц»" });
  const high = view({ band: "high", pieces: done("low").map((item) => ({ ...item, in_band: item.bands.includes("high") })) });
  // A new pass needs its own calibration first.
  const uncalibrated = state(high, { calibration: { valid: false, calibrated_at: null, valid_until: null, reason: null, temperatures: null } });
  uncalibrated.session = session(high, { steps: [{ ...passed("calibration"), status: "pending", finished_at: null }] });
  expect(kitMainAction(uncalibrated, null, ["f8", "f9"])).toMatchObject({ kind: "step", step: "calibration" });
  const saved = ALL.map((item) => ({ ...item, captures: { low: capture(), high: capture() }, can_save: item.id === "LOAD-male" }));
  expect(kitMainAction(state(view({ band: "high", pieces: saved })), null, ["f8", "f9"])).toMatchObject({ kind: "kit-save", pieceId: "LOAD-male" });
  const activation = { expected_kit_version: 9, revisions: {}, expected_standard_versions: {} };
  const validated = saved.map((item) => ({ ...item, can_save: false, state: "validated" as const }));
  expect(kitMainAction(state(view({ band: "high", pieces: validated, can_activate: true, activation })), null, [null, null]).kind).toBe("kit-activate");
  const active = validated.map((item) => ({ ...item, active: true, state: "active" as const }));
  expect(kitMainAction(state(view({ band: "high", pieces: active, kit: { ...view().kit, generation: 1 } })), null, [null, null]))
    .toMatchObject({ kind: "wait", label: "Набор действует" });
  expect(kitMainAction(state(view({ missing: [{ kind: "OPEN", gender: "male", name: "ХХ (вилка)", f_max_hz: 6e9 }] })), null, [null, null]))
    .toMatchObject({ kind: "wait", label: "Внесите меры набора" });
});

it("explains the connection and the reference plane with the chosen fixtures and the SMA torque", () => {
  const male = piece("THRU", "male");
  expect(kitHint(male, ["СИ.008", "СИ.009"], "0,56 Н·м")).toBe("Оснастка СИ.008: сторона 1 (маркировка) — к кабелю порта 1; "
    + "оснастка СИ.009: сторона 2 — к кабелю порта 2; THRU-M между ними (сторона 1 меры — к порту 1). SMA затягивайте ключом 0,56 Н·м.");
  expect(kitHint(male, ["СИ.008", "СИ.009"], "0,56 Н·м", [true, true])).toContain(
    "СИ.008: сторона 2 — к кабелю порта 1; оснастка СИ.009: сторона 1 (маркировка) — к кабелю порта 2");
  expect(kitHint(piece("OPEN", "male"), ["СИ.008"], "0,56 Н·м")).toContain("СИ.008: сторона 1 (маркировка) — к кабелю порта 1, OPEN-M — на её сторону 2");
  expect(kitHint(piece("OPEN", "male"), ["СИ.008"], "0,56 Н·м", [true, false])).toContain("СИ.008: сторона 2 — к кабелю порта 1, OPEN-M — на её сторону 1 (маркировка)");
  expect(kitPlane(piece("OPEN", "male"), ["СИ.008"])).toBe("внешняя розетка оснастки СИ.008 на кабеле порта 1, оснастка исключена");
  expect(kitHint(piece("OPEN", "female"), [], "0,56 Н·м")).toContain("прямо на конец кабеля порта 1");
});

it("scanning the kit opens a characterization session; the list shows states and the main action captures", async () => {
  const kitTarget: VnaBenchTarget = { kind: "instrument", instrument_id: "kit", number: "СИ.004", name: "Набор SMA-MF06", serial_number: null, kit: "SMA-MF06" };
  // Обычный сеанс, калибровка пройдена — шаг 3 «Что меряем»; набор SMA-MF06 открывает свой сеанс.
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state(null, { session: session(view(), { id: "s0", characterization: null }) }));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [kitTarget] });
  const close = vi.spyOn(vnaBenchApi, "close").mockResolvedValue(state(null));
  const plan = vi.spyOn(vnaBenchApi, "plan");
  const pieces = ALL.map((item) => item.id === "OPEN-female" ? { ...item, state: "validated" as const, captures: { low: capture() },
    latest_revision: { id: "r1", revision: 1, sha256: "a".repeat(64), valid: true, reason: null, max_residual: 1e-7, limit: 0.001,
      join_step: 0.0023, join_limit: 0.01, f_min_hz: 2e6, f_max_hz: 3e9, points: 2999, created_at: "2026-11-23T10:10:00+01:00", created_by: "Контролёр", download: "/file" },
    preview: { band: "low" as const, points: [[2, 0.99, -0.1], [1500, 0.99, -40], [3000, 0.99, -80]] as [number, number, number][] } } : item);
  const opened = state(view({ pieces }));
  const start = vi.spyOn(vnaBenchApi, "startSession").mockResolvedValue(opened);
  render(<VnaBench canEdit />);
  fireEvent.change(await screen.findByLabelText("Скан этикетки или номер"), { target: { value: "СИ.004" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  fireEvent.click(await screen.findByRole("button", { name: "Открыть сеанс «Характеристика мер»" }));
  expect(close).not.toHaveBeenCalled();   // asked first
  fireEvent.click(await screen.findByRole("button", { name: "Закрыть сеанс и открыть новый" }));
  await waitFor(() => expect(close).toHaveBeenCalledWith("s0", 5));
  await waitFor(() => expect(start).toHaveBeenCalledWith({ characterization: { kit_id: "kit" } }));
  expect(plan).not.toHaveBeenCalled();
  const panel = await screen.findByRole("region", { name: "Характеристика мер" });
  const rows = within(panel).getAllByRole("row");
  expect(rows).toHaveLength(9);
  expect(within(rows[1]).getByText("проверено")).toBeTruthy();
  expect(within(rows[2]).getByText("нет данных")).toBeTruthy();
  // The first piece without a capture in this pass is next: SHORT-F, directly on the port 1 cable end.
  const capture2 = vi.spyOn(vnaBenchApi, "kitCapture").mockResolvedValue(opened);
  const main = screen.getByRole("button", { name: "Снять SHORT-F" });
  fireEvent.click(main);
  await waitFor(() => expect(capture2).toHaveBeenCalledWith("s1", 5, { standard_id: "SHORT-female", fixtures: [] }));
  // Choosing a piece shows its revision evidence and makes it the main action.
  fireEvent.click(within(rows[1]).getByRole("button", { name: "OPEN female" }));
  expect(within(panel).getByText(/невязка середин/)).toBeTruthy();
  expect(within(panel).getByText(/скачок на стыке 3000 МГц 0,0023 ≤ 0,01/)).toBeTruthy();
  expect(screen.getByRole("button", { name: "Снять OPEN-F" })).toBeTruthy();
});

it("«Оснастка развёрнута» turns the hint around and goes with the capture", async () => {
  const fixtureCaptured = { captured_at: "2026-11-23T10:00:00+01:00", summary: "", current: true };
  const pieces = ALL.map((item) => item.gender === "female" ? { ...item, captures: { low: capture() } } : item);
  const opened = state(view({ pieces, fixtures: [{ instrument_id: "f8", number: "СИ.008", bands: { low: fixtureCaptured } }] }));
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(opened);
  render(<VnaBench canEdit />);
  const panel = await screen.findByRole("region", { name: "Характеристика мер" });
  fireEvent.change(within(panel).getByLabelText(/Оснастка розетка–розетка, порт 1/), { target: { value: "f8" } });
  expect(within(panel).getByText(/СИ\.008: сторона 1 \(маркировка\) — к кабелю порта 1, OPEN-M/)).toBeTruthy();
  fireEvent.click(within(panel).getByLabelText(/Оснастка развёрнута: к кабелю порта 1 — сторона 2/));
  expect(within(panel).getByText(/СИ\.008: сторона 2 — к кабелю порта 1, OPEN-M — на её сторону 1/)).toBeTruthy();
  const captured = vi.spyOn(vnaBenchApi, "kitCapture").mockResolvedValue(opened);
  fireEvent.click(screen.getByRole("button", { name: "Снять OPEN-M" }));
  await waitFor(() => expect(captured).toHaveBeenCalledWith("s1", 5, { standard_id: "OPEN-male", fixtures: [{ instrument_id: "f8", reversed: true }] }));
});

it("the side of the fixture is the stand's until ticked here; refused for the side, the tick is dropped, nothing is captured by itself and the next press says the stand's side", async () => {
  const fixtureCaptured = { captured_at: "2026-11-23T10:00:00+01:00", summary: "", current: true };
  const pieces = ALL.map((item) => item.gender === "female" ? { ...item, captures: { low: capture() } } : item);
  const opened = (reversed: boolean | null): VnaBenchState => ({ ...state(view({ pieces, fixtures: [{ instrument_id: "f8", number: "СИ.008", bands: { low: fixtureCaptured } }] })),
    stand: { source: "session", ports: [], stored: true, links: [{ port: 1, unused: null, links: [{ instrument_id: "f8", number: "СИ.008", name: "", text: "", reversed, turnable: true, source: "picked", set_at: null, confirmed: true,
      carried_over: false, status: null, f_max_ghz: null, resource_used: null, resource_limit: null, control_due: null, problem: null }] }, { port: 2, unused: null, links: [] }] } as VnaBenchState["stand"] });
  let now = opened(null);
  vi.spyOn(vnaBenchApi, "state").mockImplementation(async () => now);
  const text = "Переход СИ.008 на стенде стоит стороной 1 к порту 1, а на странице — стороной 2";
  const captured = vi.spyOn(vnaBenchApi, "kitCapture").mockImplementation(async () => now);
  render(<VnaBench canEdit />);
  const panel = await screen.findByRole("region", { name: "Характеристика мер" });
  fireEvent.click(screen.getByRole("button", { name: "Снять OPEN-M" }));
  await waitFor(() => expect(captured).toHaveBeenLastCalledWith("s1", 5, { standard_id: "OPEN-male", fixtures: [{ instrument_id: "f8" }] }));   // никто не говорил — и мы не говорим
  await waitFor(() => expect(screen.getByRole("button", { name: "Снять OPEN-M" })).toBeEnabled());
  const tick = () => within(panel).getByLabelText(/Оснастка развёрнута/) as HTMLInputElement;
  fireEvent.click(tick());
  expect(tick().checked).toBe(true);
  now = opened(false);
  captured.mockRejectedValueOnce(new ApiError(text, 409, { code: "stand_side_differs", message: `${text}: обновите страницу` }));
  fireEvent.click(screen.getByRole("button", { name: "Снять OPEN-M" }));
  expect(await within(panel).findByRole("alert")).toHaveTextContent(`${text}. Проверьте, как стоит переход, и повторите. Если на кабеле оснастка стоит не так, как на стенде, — нажмите «Убрать набор» и разверните её на схеме`);
  expect(screen.getByRole("button", { name: /^Убрать набор/ })).toBeEnabled();
  expect(captured).toHaveBeenLastCalledWith("s1", 5, { standard_id: "OPEN-male", fixtures: [{ instrument_id: "f8", reversed: true }] });
  expect(captured).toHaveBeenCalledTimes(2);
  expect(tick().checked).toBe(false);
  await waitFor(() => expect(screen.getByRole("button", { name: "Снять OPEN-M" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Снять OPEN-M" }));
  await waitFor(() => expect(captured).toHaveBeenLastCalledWith("s1", 5, { standard_id: "OPEN-male", fixtures: [{ instrument_id: "f8", reversed: false }] }));
  await waitFor(() => expect(within(panel).queryByRole("alert")).not.toBeInTheDocument());
});

it("«Повторить» of a lost piece refused for the side of its fixture: the tick is dropped, the reason stays, nothing is repeated by itself", async () => {
  const pieces = ALL.map((item) => item.gender === "female" ? { ...item, captures: { low: capture() } } : item);
  const kit = view({ pieces, fixtures: [{ instrument_id: "f8", number: "СИ.008", bands: { low: { captured_at: "2026-11-23T10:00:00+01:00", summary: "", current: true } } }] });
  const failure = { text: "Замер не выполнен. Нажмите «Повторить».", detail: null, go_on: true, name: "OPEN-M", capture: { standard_id: "OPEN-male", fixture_id: null, fixtures: [{ instrument_id: "f8", reversed: true }] } };
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state(kit, { session: session(kit, { state: "recovery_required", can_retry: true, failure } as unknown as Partial<VnaBenchSession>) }));
  const text = "Переход СИ.008 на стенде стоит стороной 1 к порту 1, а на странице — стороной 2";
  const retry = vi.spyOn(vnaBenchApi, "retry").mockRejectedValue(new ApiError(text, 409, { code: "stand_side_differs", message: `${text}: обновите страницу` }));
  render(<VnaBench canEdit />);
  const panel = await screen.findByRole("region", { name: "Характеристика мер" }), tick = () => within(panel).getByLabelText(/Оснастка развёрнута/) as HTMLInputElement;
  fireEvent.click(tick());
  await waitFor(() => expect(screen.getByRole("button", { name: "Повторить: OPEN-M" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Повторить: OPEN-M" }));
  expect(await within(panel).findByRole("alert")).toHaveTextContent(text);
  expect(retry.mock.calls[0][2]).toMatchObject({ capture: { fixtures: [{ instrument_id: "f8", reversed: true }] } });
  expect(tick().checked).toBe(false);
  expect(retry).toHaveBeenCalledTimes(1);
});

/* Режим набора в окне стенда: выйти можно без сеанса и калибровки в жертву, отказы и шаги видны. */
const KIT: VnaBenchTarget = { kind: "instrument", instrument_id: "kit", number: "СИ.004", name: "Набор SMA-MF06", serial_number: null, kit: "SMA-MF06" };
const read = () => document.querySelector(".vb-read") as HTMLElement;
const lamp = (text: string) => waitFor(() => expect(document.querySelector(".vb-lamp")).toHaveTextContent(text));
const scan = async (target: VnaBenchTarget) => {
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [target] });
  fireEvent.change(await screen.findByLabelText("Скан этикетки или номер"), { target: { value: target.kind === "instrument" ? target.number : "FRX.1.КБ1.1" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
};
const portsOf = (offered: boolean) => [1, 2].map((port) => ({ port, cables: [{ number: `СИ.10${port}`, name: "Кабель", text: "SMA вилка – N вилка" }], permanent: [{ number: `СИ.00${port + 5}`, name: "Переход", text: "3,5 мм розетка – 3,5 мм вилка" }],
  ...(offered ? { port_adapter: { instrument_id: `p${port}`, number: `СИ.00${port + 5}`, with: { ok: true, reason: "" }, without: { ok: true, reason: "" }, now: null } } : {}) }));

it("a kit scanned by accident in a calibrated session is taken off again: the session is not touched, the scan and «Выбрать» stay", async () => {
  const kept = portsOf(true).map((one) => ({ ...one, port_adapter: { ...one.port_adapter, with: { ok: false, reason: "сеанс уже открыт так" }, without: { ok: false, reason: "сеанс уже открыт так" }, now: "with" } }));
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state(null, { session: session(view(), { id: "s0", characterization: null }), stand: { source: "session", ports: kept } as never }));
  const [close, start] = [vi.spyOn(vnaBenchApi, "close"), vi.spyOn(vnaBenchApi, "startSession")];
  render(<VnaBench canEdit />);
  await scan(KIT);
  await screen.findByRole("button", { name: "Открыть сеанс «Характеристика мер»" });
  expect(screen.getByRole("button", { name: "Выбрать" })).toBeEnabled();
  expect(read()).toHaveTextContent("Открытый сеанс закроется, калибровку АКМ сделают заново.");
  // the scan was most likely a mistake: the main key takes the kit off, the one that costs the calibration is second and asks
  const main = () => Array.from(document.querySelectorAll<HTMLButtonElement>(".vna-bench button.primary")).map((button) => button.textContent);
  expect(main()).toEqual(["Убрать набор — вернуться к изделиям"]);
  const scheme = screen.getByRole("group", { name: "Цепочка подключения" });
  expect(scheme).toHaveTextContent("АКМ");
  expect(within(screen.getByRole("group", { name: "Калибровка порта 1: переход СИ.006" })).getByRole("button", { name: "на кабеле" })).toBeDisabled();
  expect(scheme).toHaveTextContent("С этим откроется и сеанс набора");
  fireEvent.click(screen.getByRole("button", { name: "Открыть сеанс «Характеристика мер»" }));
  const ask = await screen.findByRole("dialog", { name: /Открыть сеанс «Характеристика мер»/ });
  expect(ask).toHaveTextContent(/Сеанс \(Контролёр\) закроется, калибровка до \d\d:\d\d пропадёт\./);
  fireEvent.click(within(ask).getByRole("button", { name: "Отмена" }));
  fireEvent.click(screen.getByRole("button", { name: "Убрать набор — вернуться к изделиям" }));
  await waitFor(() => expect(screen.queryByRole("button", { name: "Открыть сеанс «Характеристика мер»" })).not.toBeInTheDocument());
  expect(screen.getByLabelText("Скан этикетки или номер")).toBeInTheDocument();
  await lamp("Стенд готов");
  expect([close, start].every((call) => call.mock.calls.length === 0)).toBe(true);
});

it("in the kit's own session the kit can be put aside and taken back", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state(view()));
  const close = vi.spyOn(vnaBenchApi, "close");
  render(<VnaBench canEdit />);
  await screen.findByRole("region", { name: "Характеристика мер" });
  fireEvent.click(screen.getByRole("button", { name: "Убрать набор — вернуться к изделиям" }));
  await waitFor(() => expect(screen.queryByRole("region", { name: "Характеристика мер" })).not.toBeInTheDocument());
  expect(read()).toHaveTextContent("Отсканируйте изделие");
  fireEvent.click(screen.getByRole("button", { name: "Вернуться к набору СИ.004" }));
  expect(await screen.findByRole("region", { name: "Характеристика мер" })).toBeInTheDocument();
  expect(close).not.toHaveBeenCalled();
});

it("without a session: the choice of the port adapters is on the scheme and in words, it goes with the request, and a refusal is read on the console", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state(null, { calibration: { valid: false, calibrated_at: null, valid_until: null, reason: null, temperatures: null }, stand: { source: "card", ports: portsOf(true) } as never }));
  const start = vi.spyOn(vnaBenchApi, "startSession").mockRejectedValue(new ApiError("Кабель порта 2 не найден", 409, { code: "station_setup", message: "Кабель порта 2 не найден" }));
  render(<VnaBench canEdit />);
  await scan(KIT);
  const key = await screen.findByRole("button", { name: "Открыть сеанс «Характеристика мер»" });
  expect(read()).toHaveTextContent("Сеанс откроется: порт 1 — с переходом СИ.006, порт 2 — с переходом СИ.007.");
  fireEvent.click(within(screen.getByRole("group", { name: "Калибровка порта 1: переход СИ.006" })).getByRole("button", { name: "снят" }));
  await waitFor(() => expect(read()).toHaveTextContent("Сеанс откроется: порт 1 — без перехода, порт 2 — с переходом СИ.007."));
  fireEvent.click(key);
  await waitFor(() => expect(start).toHaveBeenCalledWith({ characterization: { kit_id: "kit" }, without_port_adapter: [1] }));
  expect(await within(read()).findByRole("alert")).toHaveTextContent("Кабель порта 2 не найден");
});

it("the calibration of the kit's session: the timer while it runs, the reason when it fails, what to connect and whether the АКМ is there", async () => {
  const bad = { valid: false, calibrated_at: null, valid_until: null, reason: null, temperatures: null };
  const step = (status: string, refusal: object | null = null) => [{ key: "calibration", status, result_text: null, refusal, finished_at: null }] as never;
  const at = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state(null, { calibration: bad, stand: { source: "session", ports: portsOf(false) } as never, session: session(view(), { steps: step("running"), state: "running", command: { label: "калибровка", state: "running", since: new Date().toISOString() } as never }) }));
  const first = render(<VnaBench canEdit />);
  await waitFor(() => expect(read()).toHaveTextContent(/Калибровка АКМ|секунд/));
  first.unmount();
  at.mockResolvedValue(state(null, { calibration: bad, stand: { source: "session", ports: portsOf(false) } as never, session: session(view(), { steps: step("refused", { code: "refused", message: "АКМ не отвечает" }) }) }));
  render(<VnaBench canEdit />);
  await waitFor(() => expect(read()).toHaveTextContent("Калибровка не выполнена: АКМ не отвечает"));
  expect(read()).toHaveTextContent("Подключите АКМ к СИ.006 и СИ.007.");
  expect(read()).toHaveTextContent("АКМ был на связи при последнем опросе");
  expect(screen.getByRole("group", { name: "Цепочка подключения" })).toBeInTheDocument();
});

it("the plan of the item before answers after the kit was chosen from the found ones: the kit stays, nothing is planned again", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state(null, { session: session(view(), { id: "s0", characterization: null }) }));
  const other = { kind: "instrument", instrument_id: "a", number: "СИ.050", name: "П", serial_number: null } as VnaBenchTarget;
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [other, KIT] });
  let answer = () => {};
  const planned = vi.spyOn(vnaBenchApi, "plan").mockImplementation(() => new Promise((resolve) => { answer = () => resolve({ screen_name: "", band_mhz: [1, 6000], points: 1, ifbw_hz: 1, power_dbm: 0, traces: [], norm_vswr: 1.1, norm_source: "", uncertainty: 0, connection_hint: "", refusal: null,
    fixture_suggestion: { left: [{ instrument_id: "f8", reversed: false }], right: [], choices: { left: [], right: [] } } } as never); }));
  render(<VnaBench canEdit />);
  fireEvent.change(await screen.findByLabelText("Скан этикетки или номер"), { target: { value: "СИ.0" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  const found = await screen.findByRole("list", { name: "Найденные объекты" });
  fireEvent.click(within(found).getByRole("button", { name: /СИ\.050/ }));
  await waitFor(() => expect(planned).toHaveBeenCalledTimes(1));   // its plan is on the way
  fireEvent.click(within(found).getByRole("button", { name: /СИ\.004/ }));   // no scan between them
  const key = await screen.findByRole("button", { name: "Открыть сеанс «Характеристика мер»" });
  answer();
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(key).toBeInTheDocument();
  expect(planned).toHaveBeenCalledTimes(1);
});

/* Сеанс набора: первый проход снят и не сохранён, калибровка под второй сброшена. Другое изделие сеанс само не закрывает. */
const halfway = (extra: Partial<VnaBenchSession> = {}) => state(null, { calibration: { valid: false, calibrated_at: null, valid_until: null, reason: null, temperatures: null },
  session: session(view({ band: "high", pieces: done("low") }), { steps: [{ key: "calibration", status: "pending", result_text: null, refusal: null, finished_at: null }] as never, ...extra }) });
const cable = { kind: "assembly", task_id: "t1", task_number: "ПЗ-1", position: 1, serial: "FRX.1.КБ1.1", name: "Кабель", item: "КБ1" } as unknown as VnaBenchTarget;

it("a cable scanned inside the kit's session never closes it by itself; «Откалибровать под этот объект» asks and names the standards that are not saved", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(halfway());
  vi.spyOn(productionApi, "vswrTask").mockReturnValue(new Promise(() => {}));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ screen_name: "", band_mhz: [1, 6000], points: 1, ifbw_hz: 1, power_dbm: 0, traces: [], norm_vswr: 1.3, norm_source: "", uncertainty: 0, connection_hint: "", refusal: { code: "other_calibration", message: "Сеанс открыт под набор мер" } } as never);
  const close = vi.spyOn(vnaBenchApi, "close").mockImplementation(() => vnaBenchApi.state()), start = vi.spyOn(vnaBenchApi, "startSession").mockImplementation(() => vnaBenchApi.state());
  render(<VnaBench canEdit />);
  await screen.findByRole("region", { name: "Характеристика мер" });
  await scan(cable);
  const open = await screen.findByRole("button", { name: "Откалибровать под этот объект" });
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(close).not.toHaveBeenCalled();
  expect(open).toHaveClass("secondary");
  expect(screen.getByRole("button", { name: "Вернуться к набору СИ.004" })).toHaveClass("primary");
  fireEvent.click(open);
  const ask = await screen.findByRole("dialog", { name: /Откалибровать под этот объект/ });
  expect(ask).toHaveTextContent("Снятые меры прохода «до 3 ГГц» не сохранены и пропадут.");
  fireEvent.click(within(ask).getByRole("button", { name: "Отмена" }));
  await waitFor(() => expect(ask).not.toBeInTheDocument());
  expect(close).not.toHaveBeenCalled();
  fireEvent.click(open);
  fireEvent.click(await screen.findByRole("button", { name: "Закрыть сеанс и открыть новый" }));
  await waitFor(() => expect(start).toHaveBeenCalledTimes(1));
});

it("«Убрать набор» in the middle of the passes, then back: the standards are where they were", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(halfway());
  const close = vi.spyOn(vnaBenchApi, "close");
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Убрать набор — вернуться к изделиям" }));
  fireEvent.click(await screen.findByRole("button", { name: "Вернуться к набору СИ.004" }));
  expect(await screen.findByRole("region", { name: "Характеристика мер" })).toBeInTheDocument();
  expect(close).not.toHaveBeenCalled();
});
