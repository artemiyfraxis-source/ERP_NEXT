import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { productionApi } from "./api";
import * as passportPrint from "./coaxPassportPrint";
import { QcTaskWindow, nextToMeasure, normText } from "./QcTaskWindow";
import { qualityApi, type QcItemCard, type QcTaskCard } from "./qualityApi";
import { setRightsPrincipal } from "./rights";
import { vnaBenchApi, type VnaBenchSession, type VnaBenchState, type VnaBenchTarget } from "./vnaBenchApi";

const task = { id: "t1", number: "ПЗ-0412", project: "831К.", item: "831К..КБ1", name: "Кабельная сборка SMA-Male to SMA-Male RG58C/U 500mm", quantity: 4 };
const vswr = { id: "m1", attempt: 1, max_vswr: 1.27, max_vswr_mhz: 11820, norm_vswr_max: 1.99, verdict: "pass" as const, verdict_name: "Годно",
  measured_at: "2026-11-27T15:44:00+01:00", inspector: "Контролёр", instrument: "СИ.002 Planar S50180" };
const tile = (position: number, state: QcTaskCard["items"][number]["state"], extra: Partial<QcTaskCard["items"][number]> = {}): QcTaskCard["items"][number] => ({
  serial_id: `s${position}`, position, serial_number: `ПЗ-0412-000${position}`, factory_number: `FRX.831К.КБ1.${position}`, short: `.КБ1.${position}`,
  state, state_name: { waiting: "Ждёт ОТК", open: "Проверяется", rework: "На доработке", rejected: "Брак — решение", rejected_batch: "Брак — приёмка коробкой", accepted: "Годен", scrapped: "Списан", idle: "Не сдано в ОТК" }[state],
  attempt: 1, version: 0, review_version: 2, reason: "", defect_number: state === "rejected" ? "Б-000004-2" : null, defect_character: "4.8.16 КСВН вне нормы",
  defect_description: "КСВН 2,31 > 1,99", decided_at: null, inspector: "", disposition: null, act_reference: "", disposed_by: "", disposed_at: null,
  in_qc: state !== "idle", in_sample: true, vswr: null, ...extra,
});
const card: QcTaskCard = {
  task, etk: { item_index: "КБ1", product_name: "", revision: 3, current_revision: 3 }, control: "КСВН каждое · паспорт",
  handed_at: "2026-11-27T14:10:00+01:00", items_mode: true,
  norm: { vswr_max: 1.99, band_mhz: [1, 12400], status: "ok", reason: "", basis: "по комплектующим: SMA-C58P ≤ 1,398 ×2", source: "components" },
  vswr: { mode: "all", every: null, total: 4, measured: 2, failed: 1, norm_vswr_max: 1.99 },
  items: [tile(1, "accepted", { vswr, passport_available: true }), tile(2, "rejected", { vswr: { ...vswr, id: "m2", max_vswr: 2.31, verdict: "fail", verdict_name: "Не годно" } }),
    tile(3, "waiting"), tile(4, "idle")],
  without_numbers: 0,
  measurements: [{ ...vswr, serial_id: "s1", number: "FRX.831К.КБ1.1" }],
};
const itemCard = {
  item: { ...tile(3, "waiting"), task, etk: card.etk, handed_at: card.handed_at, status: "В работе", can_check: true, blocked: "", state_label: "Ждёт ОТК" },
  checks: [], vswr: null, measurements: [], attempts: [], instruments: [], defects: [], sto: { designation: "СТО ФРАК-001-2026", revision: "3", title: "" },
  machine: { vna: true, analyser_id: null, link: "?section=machines&tab=vna&otk_serial=FRX.831К.КБ1.3" },
} as unknown as QcItemCard;
const session = (extra: Partial<VnaBenchSession> = {}): VnaBenchSession => ({
  id: "bench-1", version: 2, status: "open", state: "ready", owned: true, error: null, started_at: "2026-11-27T14:00:00+01:00",
  operator: "Контролёр", steps: [{ key: "calibration", status: "pending", result_text: null, refusal: null, finished_at: null }],
  command: null, items: [], checks: [], ...extra,
});
const bench = (extra: Partial<VnaBenchState> = {}): VnaBenchState => ({
  device: { pc_name: "ОТК-121", agent_online: true, agent_version: "2.13.5", instrument_number: "СИ.002", instrument_id: "si-002", model: "Planar S50180",
    serial: "26030095", s2vna_ready: true, warmup_min: 95, temperatures: null, acm: null, refusal: null, read_at: "2026-11-27T14:20:00+01:00" },
  calibration: { valid: false, calibrated_at: null, valid_until: null, reason: "калибровка не выполнена", temperatures: null },
  due: [], session: null, ...extra,
});
const target: VnaBenchTarget = { kind: "assembly", task_id: "t1", task_number: "ПЗ-0412", position: 3, serial: "FRX.831К.КБ1.3", name: "Кабельная сборка", item: "831К..КБ1" };
const plan = { screen_name: "ОТК — кабельная сборка", band_mhz: [1, 12400] as [number, number], points: 1601, ifbw_hz: 1000, power_dbm: 0, traces: [],
  norm_vswr: 1.99, norm_source: null, uncertainty: 0.02, connection_hint: null, refusal: null };

beforeEach(() => {
  localStorage.clear();
  vi.spyOn(qualityApi, "task").mockResolvedValue(card);
  vi.spyOn(qualityApi, "item").mockResolvedValue(itemCard);
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [target] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(qualityApi, "taskVnaSessions").mockResolvedValue({ sessions: [{ id: "bench-1", mine: true, task_id: "t1", for_task: true, characterization: false }] });
});
afterEach(() => { vi.restoreAllMocks(); setRightsPrincipal(null); });

function open(props: Partial<Parameters<typeof QcTaskWindow>[0]> = {}) {
  render(<QcTaskWindow taskId="t1" canQuality canDecide instruments={[]} close={() => {}} onChanged={() => {}} onOpenBatch={() => {}} {...props} />);
}

it("shows the task as «831К. · КБ1» with the norm, the progress and items as tiles, never the ПЗ number", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(bench({ session: session() }));
  setRightsPrincipal({ user: { id: "u", email: "", name: "", department: "" }, roles: ["admin"], access_level: "admin", permissions: {} });
  open();
  const dialog = await screen.findByRole("dialog", { name: "ОТК · 831К. · КБ1" });
  expect(within(dialog).getByText(/КСВН ≤ 1,99 в полосе 1–12 400 МГц · по комплектующим/)).toBeInTheDocument();
  expect(within(dialog).getByText(/померено 2 из 4 · брак 1/)).toBeInTheDocument();
  const tiles = within(dialog).getByRole("list", { name: "Изделия задания" });
  expect(within(tiles).getAllByRole("listitem")).toHaveLength(4);
  expect(within(tiles).getByRole("button", { name: "FRX.831К.КБ1.1 — годен" })).toHaveTextContent("КСВН 1,27");
  expect(within(tiles).getByRole("button", { name: "Паспорт FRX.831К.КБ1.1" })).toBeInTheDocument();
  expect(within(tiles).getByRole("button", { name: "FRX.831К.КБ1.4 — не сдано" })).toHaveTextContent("Не сдано в ОТК");
  expect(within(dialog).getByText("Следующее:").parentElement).toHaveTextContent("Следующее: FRX.831К.КБ1.3");
  const history = within(dialog).getByRole("region", { name: "Замеры КСВН задания" });
  expect(within(history).getByRole("link", { name: /Файл замера FRX\.831К\.КБ1\.1/ })).toHaveAttribute("href", productionApi.vswrFileUrl("m1"));
  expect(within(history).getByRole("button", { name: /Excel/ })).toBeInTheDocument();
  expect(dialog.textContent).not.toMatch(/ПЗ-/);
});

it("the session for the task carries the version of the port cables the card was read with", async () => {
  const cables = { version: 3, stated_at: null, stated_by: "Контролёр", notice: null, cables: [], adapters: null };
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(bench({ stand: { source: "card", ports: [], port_cables: cables } }));
  const started = vi.spyOn(vnaBenchApi, "startSession").mockResolvedValue(bench({ session: session() }));
  open();
  fireEvent.click(await screen.findByRole("button", { name: "Настроить ВАЦ под задание" }));
  await waitFor(() => expect(started).toHaveBeenCalledExactlyOnceWith({ assembly: { task_id: "t1" }, cables_version: 3 }));
});

it("never takes the VNA by itself: one button prepares it for the task, then AKM calibration and the next item", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(bench());
  const started = vi.spyOn(vnaBenchApi, "startSession").mockResolvedValue(bench({ session: session() }));
  const calibrated = vi.spyOn(vnaBenchApi, "runStep").mockResolvedValue(bench({
    session: session({ version: 3, steps: [{ key: "calibration", status: "passed", result_text: null, refusal: null, finished_at: "2026-11-27T14:30:00+01:00" }] }),
    calibration: { valid: true, calibrated_at: "2026-11-27T14:30:00+01:00", valid_until: "2026-11-27T18:30:00+01:00", reason: null, temperatures: null },
  }));
  const measured = vi.spyOn(vnaBenchApi, "measure").mockResolvedValue(bench({ session: session({ version: 4 }) }));
  open();
  const prepare = await screen.findByRole("button", { name: "Настроить ВАЦ под задание" });
  expect(started).not.toHaveBeenCalled();
  fireEvent.click(prepare);
  await waitFor(() => expect(started).toHaveBeenCalledWith({ assembly: { task_id: "t1" } }));
  fireEvent.click(await screen.findByRole("button", { name: "Откалибровать АКМ" }));
  await waitFor(() => expect(calibrated).toHaveBeenCalledWith("bench-1", 2, "calibration"));
  const press = await screen.findByRole("button", { name: "Измерить: FRX.831К.КБ1.3" });
  await waitFor(() => expect(press).toBeEnabled());   // the plan first
  fireEvent.click(press);
  await waitFor(() => expect(measured).toHaveBeenCalledWith("bench-1", 3, target, plan));
  expect(vnaBenchApi.resolve).toHaveBeenCalledWith("FRX.831К.КБ1.3");
});

it("leaves a session opened by someone else alone and lets the master decide an item reject in the card", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(bench({ session: session({ owned: false, operator: "Иванов" }) }));
  vi.mocked(qualityApi.taskVnaSessions).mockResolvedValue({ sessions: [{ id: "bench-1", mine: false, task_id: "t1", for_task: true, characterization: false }] });
  const started = vi.spyOn(vnaBenchApi, "startSession");
  const disposed = vi.spyOn(qualityApi, "dispose").mockResolvedValue({ disposition: "Списание", box_id: null });
  open();
  expect(await screen.findByText(/Сеанс ВАЦ открыл Иванов/)).toBeInTheDocument();
  expect(started).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Решение по браку FRX.831К.КБ1.2" }));
  const dialog = await screen.findByRole("dialog", { name: "Решение по браку Б-000004-2" });
  fireEvent.click(within(dialog).getByRole("radio", { name: /Списание/ }));
  fireEvent.change(within(dialog).getByLabelText("Акт для Б-000004-2"), { target: { value: "Акт 01" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Принять решение" }));
  await waitFor(() => expect(disposed).toHaveBeenCalledWith("s2", 2, "Списание", "Акт 01"));
});

it("prints the passport of an accepted item and picks what to measure next", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(bench({ session: session() }));
  setRightsPrincipal({ user: { id: "u", email: "", name: "", department: "" }, roles: ["admin"], access_level: "admin", permissions: {} });
  const job = { id: "j1", title: "Паспорт", pages: 2, printer: "Canon iR C3326", status: "pending", error: "" };
  const one = vi.spyOn(qualityApi, "printPassport").mockResolvedValue({ job });
  const all = vi.spyOn(qualityApi, "printTaskPassports").mockResolvedValue({ jobs: [job], items: ["FRX.831К.КБ1.1"] });
  const printed = vi.spyOn(passportPrint, "printCoaxPassport").mockImplementation(() => undefined);
  open();
  fireEvent.click(await screen.findByRole("button", { name: "Паспорт FRX.831К.КБ1.1" }));
  await waitFor(() => expect(one).toHaveBeenCalledWith("t1", 1, expect.any(String)));
  expect(await screen.findByText("Паспорт FRX.831К.КБ1.1 отправлен на принтер «Canon iR C3326»")).toBeInTheDocument();
  expect(printed).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: /Печать паспортов задания · 1 шт/ }));
  await waitFor(() => expect(all).toHaveBeenCalledWith("t1", expect.any(String)));
  expect(await screen.findByText("Паспорта отправлены на принтер «Canon iR C3326»: 1 шт")).toBeInTheDocument();
  expect(nextToMeasure(card, "s1")?.serial_id).toBe("s3");
  expect(nextToMeasure({ ...card, items_mode: false }, "")?.serial_id).toBe("s3");
  expect(normText({ ...card.norm!, status: "undefined", vswr_max: null, reason: "нет нормы" })).toBe("КСВН: норма не установлена (нет нормы)");
});

it("issues the factory numbers of a task without them and then shows them on the tiles", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(bench({ session: session() }));
  const bare = { ...card, task: { ...task, version: 4 }, without_numbers: 2,
    items: card.items.map((item) => ({ ...item, factory_number: null, short: `№ ${item.position}` })) };
  vi.mocked(qualityApi.task).mockResolvedValueOnce(bare).mockResolvedValue(card);
  const issued = vi.spyOn(productionApi, "issueFactoryNumbers").mockResolvedValue({ task_id: "t1", issued: 4, serials: [
    { position: 1, serial_number: "ПЗ-0412-0001", factory_number: "FRX.831К.КБ1.1" }, { position: 4, serial_number: "ПЗ-0412-0004", factory_number: "FRX.831К.КБ1.4" }] });
  open();
  const tiles = await screen.findByRole("list", { name: "Изделия задания" });
  expect(within(tiles).getByRole("button", { name: "№ 3 — ждёт" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Выдать заводские номера" }));
  await waitFor(() => expect(issued).toHaveBeenCalledWith("t1", 4));
  expect(await screen.findByText("Заводские номера выданы: FRX.831К.КБ1.1 … FRX.831К.КБ1.4")).toBeInTheDocument();
  expect(await within(tiles).findByRole("button", { name: "FRX.831К.КБ1.3 — ждёт" })).toHaveTextContent("позиция 3");
  expect(screen.queryByRole("button", { name: "Выдать заводские номера" })).not.toBeInTheDocument();
});

it("closes a calibrated session only after naming what is lost, and drops an untouched one it opened when the card closes", async () => {
  const calibrated = bench({ session: session({ steps: [{ key: "calibration", status: "passed", result_text: null, refusal: null, finished_at: "2026-11-27T14:30:00+01:00" }] }),
    calibration: { valid: true, calibrated_at: "2026-11-27T14:30:00+01:00", valid_until: "2026-11-27T18:30:00+01:00", reason: null, temperatures: null } });
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(calibrated);
  const closed = vi.spyOn(vnaBenchApi, "close").mockResolvedValue(bench());
  open();
  fireEvent.click(await screen.findByRole("button", { name: "Закрыть сеанс" }));
  const ask = await screen.findByRole("dialog", { name: "Закрыть сеанс ВАЦ?" });
  expect(ask).toHaveTextContent(/Будет потеряно: калибровка АКМ от 27\.11 14:30/);
  fireEvent.click(within(ask).getByRole("button", { name: "Отмена" }));
  await waitFor(() => expect(ask).not.toBeInTheDocument());
  expect(closed).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Закрыть сеанс" }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Закрыть сеанс ВАЦ?" })).getByRole("button", { name: "Закрыть сеанс" }));
  await waitFor(() => expect(closed).toHaveBeenCalledWith("bench-1", 2));
});

it("an untouched session opened from the card is closed with the card", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(bench());
  vi.spyOn(vnaBenchApi, "startSession").mockResolvedValue(bench({ session: session({ id: "bench-1" }) }));
  const closed = vi.spyOn(vnaBenchApi, "close").mockResolvedValue(bench());
  const { unmount } = render(<QcTaskWindow taskId="t1" canQuality canDecide instruments={[]} close={() => {}} onChanged={() => {}} onOpenBatch={() => {}} />);
  fireEvent.click(await screen.findByRole("button", { name: "Настроить ВАЦ под задание" }));
  await screen.findByRole("button", { name: "Откалибровать АКМ" });
  unmount();
  await waitFor(() => expect(closed).toHaveBeenCalledWith("bench-1", 2));
});

it("a sampled batch task measures its sample from the tiles and prints passports of units outside it", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(bench({ session: null }));
  setRightsPrincipal({ user: { id: "u", email: "", name: "", department: "" }, roles: ["admin"], access_level: "admin", permissions: {} });
  const batch: QcTaskCard = { ...card, items_mode: false, vswr: { mode: "sample", every: 2, total: 2, measured: 1, failed: 0, norm_vswr_max: 1.99 },
    items: [tile(1, "idle", { vswr }), tile(2, "idle", { in_sample: false }), tile(3, "idle"), tile(4, "idle", { in_sample: false })] };
  vi.mocked(qualityApi.task).mockResolvedValue(batch);
  open();
  const tiles = await screen.findByRole("list", { name: "Изделия задания" });
  expect(within(tiles).getByRole("button", { name: "Снять с ВАЦ FRX.831К.КБ1.3" })).toBeInTheDocument();
  expect(within(tiles).getByRole("button", { name: "Замер из файла FRX.831К.КБ1.3" })).toBeInTheDocument();
  expect(within(tiles).queryByRole("button", { name: "Снять с ВАЦ FRX.831К.КБ1.2" })).not.toBeInTheDocument();
  // Паспорт — только принятому ОТК изделию: ни годный замер образца (КБ1.1), ни замер выборки (КБ1.2) его до приёмки не дают.
  expect(within(tiles).queryByRole("button", { name: "Паспорт FRX.831К.КБ1.1" })).not.toBeInTheDocument();
  expect(within(tiles).queryByRole("button", { name: "Паспорт FRX.831К.КБ1.2" })).not.toBeInTheDocument();
  expect(within(tiles).queryByRole("button", { name: "Паспорт FRX.831К.КБ1.3" })).not.toBeInTheDocument();
  expect(nextToMeasure(batch, "")?.serial_id).toBe("s3");
});

it("a harness accepted as a batch opens the passport PDF of each accepted item, no VSWR", async () => {
  setRightsPrincipal({ user: { id: "u", email: "", name: "", department: "" }, roles: ["admin"], access_level: "admin", permissions: {} });
  const opened = vi.spyOn(window, "open").mockReturnValue(null);
  const harness: QcTaskCard = { ...card, items_mode: false, control: "", norm: null, vswr: null, measurements: [],
    items: [tile(1, "idle", { passport_available: true }), tile(2, "idle", { passport_available: false })] };
  vi.mocked(qualityApi.task).mockResolvedValue(harness);
  open();
  const tiles = await screen.findByRole("list", { name: "Изделия задания" });
  expect(within(tiles).queryByRole("button", { name: "Паспорт FRX.831К.КБ1.2" })).not.toBeInTheDocument();
  fireEvent.click(within(tiles).getByRole("button", { name: "Паспорт FRX.831К.КБ1.1" }));
  expect(opened).toHaveBeenCalledWith(productionApi.vswrPassportPdfUrl("t1", 1), "_blank", "noopener");
});

// Выборочный контроль ОТК (03.12): образец, покрытые изделия, «Принять по выборке», паспорт на партию.
const sampleCard = (extra: Partial<QcTaskCard> = {}): QcTaskCard => ({
  ...card, items_mode: true,
  otk_control: { mode: "sample", every: 2, text: "1 из 2", escalated: false, escalation_reason: "" },
  can_accept_batch: true, accept_batch_count: 2,
  batch_passport: { number: "ПС.831К.КБ1.П1", available: true, quantity: 1, pdf_url: "/api/production/qc/tasks/t1/batch-passport.pdf" },
  items: [tile(1, "accepted", { otk_sample: true, vswr }), tile(2, "waiting", { otk_sample: false, sample_of: "FRX.831К.КБ1.1", in_sample: false }),
    tile(3, "accepted", { otk_sample: false, sample_of: "FRX.831К.КБ1.1", in_sample: false, accepted_by_sample: true }), tile(4, "waiting", { otk_sample: true })],
  ...extra,
});

it("sample mode: marks the sample tile, shows «по образцу», accepts the batch once and offers the batch passport instead of item passports", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(bench());
  vi.spyOn(qualityApi, "task").mockResolvedValue(sampleCard());
  const accept = vi.spyOn(qualityApi, "acceptBatch").mockResolvedValue({ accepted: 2, serial_ids: ["s2", "s3"], passport: "" });
  const printBatch = vi.spyOn(qualityApi, "printBatchPassport").mockResolvedValue({ job: { id: "j", title: "", pages: 2, printer: "Canon ОТК", status: "queued", error: "" } });
  setRightsPrincipal({ user: { id: "u", email: "", name: "", department: "" }, roles: ["admin"], access_level: "admin", permissions: {} });
  open();
  const dialog = await screen.findByRole("dialog", { name: "ОТК · 831К. · КБ1" });
  expect(within(dialog).getByText(/ОТК: 1 из 2/)).toBeInTheDocument();
  const tiles = within(dialog).getByRole("list", { name: "Изделия задания" });
  expect(within(tiles).getAllByText("образец")).toHaveLength(2);
  expect(within(tiles).getByText("по образцу FRX.831К.КБ1.1")).toBeInTheDocument();
  expect(within(tiles).getByText("Принято по выборке")).toBeInTheDocument();
  expect(within(tiles).queryByRole("button", { name: /^Паспорт/ })).toBeNull();
  expect(within(dialog).getByText("Паспорт на партию ПС.831К.КБ1.П1")).toBeInTheDocument();
  expect(within(dialog).getByRole("link", { name: "Открыть PDF" })).toHaveAttribute("href", "/api/production/qc/tasks/t1/batch-passport.pdf");
  fireEvent.click(within(dialog).getByRole("button", { name: "Печать на принтер ОТК" }));
  expect(await within(dialog).findByText("Паспорт ПС.831К.КБ1.П1 отправлен на принтер «Canon ОТК» — принято 2 из 4")).toBeInTheDocument();
  expect(printBatch).toHaveBeenCalledWith("t1", expect.any(String));
  fireEvent.click(within(dialog).getByRole("button", { name: "Принять по выборке · 2 шт" }));
  expect(await within(dialog).findByText("Принято по выборке: 2 шт")).toBeInTheDocument();
  expect(accept).toHaveBeenCalledWith("t1", undefined);
});

it("«без проверки» words the accept button, the escalation shows its reason, no button when nothing to accept", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(bench());
  vi.spyOn(qualityApi, "task").mockResolvedValue(sampleCard({ otk_control: { mode: "none", every: null, text: "без проверки", escalated: false, escalation_reason: "" } }));
  setRightsPrincipal({ user: { id: "u", email: "", name: "", department: "" }, roles: ["admin"], access_level: "admin", permissions: {} });
  const view = render(<QcTaskWindow taskId="t1" canQuality canDecide instruments={[]} close={() => {}} onChanged={() => {}} onOpenBatch={() => {}} />);
  expect(await screen.findByRole("button", { name: "Принять партию без проверки · 2 шт" })).toBeInTheDocument();
  view.unmount();

  vi.spyOn(qualityApi, "task").mockResolvedValue(sampleCard({ can_accept_batch: false, accept_batch_count: 0, batch_passport: null,
    otk_control: { mode: "sample", every: 2, text: "сплошной — выборка не прошла", escalated: true, escalation_reason: "образец FRX.831К.КБ1.1 забракован" } }));
  open();
  expect(await screen.findByText("Выборка не прошла — сплошной контроль: образец FRX.831К.КБ1.1 забракован")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Принять по выборке|Принять партию/ })).toBeNull();
});

// Ревью #1261: замер до предела стенда (03.12.2026) — оговорка на плитке изделия рядом с КСВН.
it("shows the stand-limit note on the item tile next to its VSWR", async () => {
  vi.mocked(qualityApi.task).mockResolvedValue({ ...card, items: card.items.map((item, index) => index === 0 && item.vswr
    ? { ...item, vswr: { ...item.vswr, stand_note: "выше 18 ГГц не проверяется — предел стенда" } } : item) });
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(bench({ session: session() }));
  open();
  const tiles = await screen.findByRole("list", { name: "Изделия задания" });
  expect(within(tiles).getByRole("button", { name: "FRX.831К.КБ1.1 — годен" })).toHaveTextContent("выше 18 ГГц не проверяется — предел стенда");
});

it("offers a passport only for an item accepted by the OTK, also when the server reports passport_available only after acceptance", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(bench({ session: null }));
  setRightsPrincipal({ user: { id: "u", email: "", name: "", department: "" }, roles: ["admin"], access_level: "admin", permissions: {} });
  const batch: QcTaskCard = { ...card, items_mode: false, vswr: { mode: "all", every: null, total: 3, measured: 3, failed: 0, norm_vswr_max: 1.99 },
    items: [tile(1, "idle", { vswr, passport_available: true }), tile(2, "accepted", { vswr, accepted_by_sample: true, passport_available: true }), tile(3, "accepted", { vswr, passport_available: false }),
      tile(4, "accepted", { vswr })] };
  vi.mocked(qualityApi.task).mockResolvedValue(batch);
  open();
  const tiles = await screen.findByRole("list", { name: "Изделия задания" });
  expect(within(tiles).queryByRole("button", { name: "Паспорт FRX.831К.КБ1.1" })).not.toBeInTheDocument();   // годный замер, но не принят
  expect(within(tiles).getByRole("button", { name: "Паспорт FRX.831К.КБ1.2" })).toBeInTheDocument();
  expect(within(tiles).queryByRole("button", { name: "Паспорт FRX.831К.КБ1.3" })).not.toBeInTheDocument();   // сервер: паспорта нет
  expect(within(tiles).queryByRole("button", { name: "Паспорт FRX.831К.КБ1.4" })).not.toBeInTheDocument();   // ответ без признака
});

// Доработка брака коробки (T2): мерить можно то, что запишет сервер (`can_measure`), — и штуку в коробке R.
it("suggests a piece waiting in the rework box for a new measurement, not one the server would refuse", () => {
  const gap = "нужен новый замер после доработки";
  const items = [tile(1, "rework", { can_measure: false, vswr_gap: gap }), tile(2, "idle", { can_measure: true, in_qc: false }),
    tile(3, "waiting", { can_measure: true, in_qc: false, vswr, vswr_gap: gap }), tile(4, "waiting", { can_measure: false, in_qc: true })];
  expect(nextToMeasure({ ...card, items }, "")?.serial_id).toBe("s3");
  expect(nextToMeasure({ ...card, items_mode: false, items: [items[0], items[2]] }, "")?.serial_id).toBe("s3");
  expect(nextToMeasure({ ...card, items: [items[0], items[1], items[3]] }, "")).toBeNull();
});

it("prints no passport for a piece whose measurement predates its rework, whatever else the tile says", async () => {
  setRightsPrincipal({ user: { id: "u", email: "", name: "", department: "" }, roles: ["admin"], access_level: "admin", permissions: {} });
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(bench({ session: session() }));
  vi.mocked(qualityApi.task).mockResolvedValue({ ...card, items: [tile(1, "accepted", { vswr, passport_available: true }),
    tile(2, "accepted", { vswr, passport_available: true, vswr_gap: "нужен новый замер после доработки" }), tile(3, "accepted", { vswr, passport_available: false })] });
  open();
  const tiles = await screen.findByRole("list", { name: "Изделия задания" });
  expect(within(tiles).getAllByRole("button", { name: /^Паспорт / }).map((node) => node.getAttribute("aria-label"))).toEqual(["Паспорт FRX.831К.КБ1.1"]);
  setRightsPrincipal(null);
});

// Обход 26.12.2026 (716К.1): «померены» — только когда это правда.
it("says why there is nothing to measure from what the data prove", async () => {
  const { nothingToMeasure } = await import("./QcTaskWindow");
  const idle = { ...card, items: [tile(1, "idle"), tile(2, "idle")], vswr: { ...card.vswr!, total: 12, measured: 0 } };
  expect(nothingToMeasure(idle)).toBe("Изделия ещё не сданы в ОТК · померено 0 из 12");
  expect(nothingToMeasure({ ...card, items: [tile(1, "accepted", { vswr }), tile(2, "idle")] })).toBe("Все сданные изделия задания померены.");
  // Забракованное без замера: мерить нечего, но «все померены» — неправда.
  expect(nothingToMeasure({ ...card, items: [tile(1, "accepted", { vswr }), tile(2, "rejected")] })).toBe("Ждущих замера изделий нет · померено 2 из 4");
  expect(nothingToMeasure({ ...card, vswr: null, items: [] })).toBe("Изделия ещё не сданы в ОТК");
  vi.spyOn(qualityApi, "task").mockResolvedValue(idle);
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(bench({ session: session() }));
  open();
  expect(await screen.findByText("Изделия ещё не сданы в ОТК · померено 0 из 12")).toBeInTheDocument();
  await screen.findByRole("button", { name: "Закрыть сеанс" });   // панель ВАЦ второй раз причину не повторяет
  expect(screen.queryByText(/Все сданные изделия задания померены/)).not.toBeInTheDocument();
});

it("colours the VSWR of a tile by the measurement, not by the state of the item", async () => {
  const bad = { ...vswr, id: "m9", max_vswr: 1.42, verdict: "fail" as const, verdict_name: "Не годно" };
  vi.spyOn(qualityApi, "task").mockResolvedValue({ ...card, items: [tile(1, "rejected", { vswr: { ...vswr, max_vswr: 1.2 } }), tile(2, "waiting", { vswr: bad }),
    tile(3, "waiting", { vswr: { ...vswr, max_vswr: 1.3, verdict: "held", verdict_name: "Ждёт подтверждения" } })] });
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(bench());
  open();
  expect(await screen.findByText("КСВН 1,20")).toHaveClass("tone-ok");
  expect(screen.getByText("КСВН 1,42")).toHaveClass("tone-danger");
  expect(screen.getByText("КСВН 1,30")).toHaveClass("tone-warn");
});

// Одно окно изделия: плитка открывает его на месте карточки, оно же ведёт обратно (27.12.2026; раньше — длинный блок под плитками).
it("opens the item window from a tile in place of the card, follows its item and comes back to the same tile", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(bench({ session: session() }));
  vi.mocked(qualityApi.item).mockImplementation(async (id) => { const at = Number(id.slice(1)); return { ...itemCard, item: { ...itemCard.item, ...tile(at, "waiting"), can_check: true },
    nav: { prev: { serial_id: `s${at - 1}`, short: `.КБ1.${at - 1}` }, next: { serial_id: `s${at + 1}`, short: `.КБ1.${at + 1}` }, index: at, total: 4, next_waiting: null } }; });
  open({ deadlineOf: () => "2027-01-07" });
  expect(await screen.findByRole("list", { name: "Изделия задания" })).toBeInTheDocument();
  expect(screen.queryByRole("dialog", { name: /ОТК · FRX/ })).toBeNull();   // карточка сама окно не открывает
  fireEvent.click(screen.getByRole("button", { name: "FRX.831К.КБ1.2 — брак" }));
  const item = await screen.findByRole("dialog", { name: "ОТК · FRX.831К.КБ1.2" });
  expect(document.querySelectorAll("[data-page-window]:not([hidden])")).toHaveLength(1);   // карточка спрятана, не закрыта
  expect(item).toHaveTextContent("Срок отгрузки 07.01");
  fireEvent.click(within(item).getByRole("button", { name: "Следующее изделие" }));
  const next = await screen.findByRole("dialog", { name: "ОТК · FRX.831К.КБ1.3" });
  fireEvent.click(within(next).getByRole("button", { name: "Закрыть" }));
  expect(screen.queryByRole("dialog", { name: /ОТК · FRX/ })).toBeNull();
  expect(screen.getByRole("button", { name: "FRX.831К.КБ1.3 — ждёт" })).toHaveAttribute("aria-pressed", "true");
});

it("measures from the item window on the VNA of the card: the window closes and the card targets this item", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(bench({ session: session() }));
  vi.mocked(qualityApi.item).mockResolvedValue({ ...itemCard, item: { ...itemCard.item, can_measure: true },
    checks: [{ position: 1, kind: "vswr", title: "КСВН", criterion: "≤ 1,99", source: "", tools: "", required: true, result: null, value: "", instrument_id: null, suggested_instrument_id: null, checked_by: "", checked_at: null }] });
  const scrolled = vi.fn();
  const before = Object.getOwnPropertyDescriptor(Element.prototype, "scrollIntoView");
  Object.defineProperty(Element.prototype, "scrollIntoView", { configurable: true, value: function (this: Element) { scrolled(this.className); } });
  try {
    open({ initialSerial: "s3" });   // ссылка с изделием — сразу его окном
    fireEvent.click(await screen.findByRole("button", { name: "Измерить КСВН на ВАЦ" }));
    expect(screen.queryByRole("dialog", { name: /ОТК · FRX/ })).toBeNull();
    expect(scrolled).toHaveBeenCalledWith(expect.stringContaining("qc-vna"));
    expect(screen.getByText("ВАЦ запишет замер изделию:").parentElement).toHaveTextContent("FRX.831К.КБ1.3");
  } finally {
    if (before) Object.defineProperty(Element.prototype, "scrollIntoView", before); else delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
  }
});

it("a tile of a КБ accepted by boxes only picks what to measure: there is no item decision to open", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(bench());
  vi.mocked(qualityApi.task).mockResolvedValue({ ...card, items_mode: false });
  open({ initialSerial: "s3" });
  const picked = await screen.findByRole("button", { name: "FRX.831К.КБ1.1 — годен" });
  fireEvent.click(picked);
  expect(picked).toHaveAttribute("aria-pressed", "true");
  expect(screen.queryByRole("dialog", { name: /ОТК · FRX/ })).toBeNull();
  expect(qualityApi.item).not.toHaveBeenCalled();
});

// Ревью #1750, п. 3: решённое изделие в очереди замера не стоит — раньше «Перемерить» у него целилось в следующее.
it.each([[1, "accepted", "Годен"], [2, "rejected", "Брак — решение"]] as const)("aims the VNA at item %i (%s) whose window asked to measure, not at the next one in the queue, and names it before the measurement", async (position, state, word) => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(bench({
    session: session({ steps: [{ key: "calibration", status: "passed", result_text: null, refusal: null, finished_at: "2026-11-27T14:30:00+01:00" }] }),
    calibration: { valid: true, calibrated_at: "2026-11-27T14:30:00+01:00", valid_until: "2026-11-27T18:30:00+01:00", reason: null, temperatures: null } }));
  const own: VnaBenchTarget = { ...target, position, serial: `FRX.831К.КБ1.${position}` };
  vi.mocked(vnaBenchApi.resolve).mockImplementation(async (text) => ({ candidates: [text === own.serial ? own : target] }));
  const measured = vi.spyOn(vnaBenchApi, "measure").mockResolvedValue(bench({ session: session({ version: 4 }) }));
  vi.mocked(qualityApi.item).mockResolvedValue({ ...itemCard, item: { ...itemCard.item, ...tile(position, state), can_check: false, can_measure: true }, vswr: null, measurements: [vswr],
    checks: [{ position: 1, kind: "vswr", title: "КСВН", criterion: "≤ 1,99", source: "", tools: "", required: true, result: null, value: "", instrument_id: null, suggested_instrument_id: null, checked_by: "", checked_at: null }] });
  open();
  expect((await screen.findByText("Следующее:")).parentElement).toHaveTextContent("FRX.831К.КБ1.3");
  fireEvent.click(screen.getByRole("button", { name: new RegExp(`^FRX\\.831К\\.КБ1\\.${position} — `) }));
  fireEvent.click(await screen.findByRole("button", { name: /^(Перемерить|Измерить КСВН на ВАЦ)$/ }));
  expect(screen.getByText("ВАЦ запишет замер изделию:").parentElement).toHaveTextContent(`${own.serial} · ${word}`);
  const press = await screen.findByRole("button", { name: `Измерить: ${own.serial}` });
  await waitFor(() => expect(press).toBeEnabled());
  fireEvent.click(press);
  await waitFor(() => expect(measured).toHaveBeenCalledWith("bench-1", 2, own, plan));
});

/* Правило координатора 27.12.2026: цель из окна изделия держится, пока её не уведёт человек, — ни запись замера, ни перечитанная
   карточка, ни число замеров её не снимают: на кабелях может стоять именно это изделие. */
const vswrCheck = { position: 1, kind: "vswr" as const, title: "КСВН", criterion: "≤ 1,99", source: "", tools: "", required: true, result: null, value: "", instrument_id: null, suggested_instrument_id: null, checked_by: "", checked_at: null };
const targetOf = (position: number): VnaBenchTarget => ({ ...target, position, serial: `FRX.831К.КБ1.${position}` });
const calibrated = { session: { steps: [{ key: "calibration" as const, status: "passed" as const, result_text: null, refusal: null, finished_at: "2026-11-27T14:30:00+01:00" }] },
  calibration: { valid: true, calibrated_at: "2026-11-27T14:30:00+01:00", valid_until: "2026-11-27T18:30:00+01:00", reason: null, temperatures: null } };
/** Замер изделия в сеансе стенда: идёт или закончен. */
const benchItemOf = (position: number, finished: boolean) => ({ id: `i${position}`, version: finished ? 3 : 2, target: targetOf(position), plan, connections_total: 1,
  connections: [{ no: 1, status: finished ? "passed" : "running", max_vswr: finished ? 1.27 : null, max_mhz: 9000, measured_at: null }], trace: [], refusal: null, recorded_at: null, recorded_to: null,
  verdict: finished ? { code: "pass", worst_vswr: 1.27, worst_mhz: 9000, norm_vswr: 1.99, uncertainty: 0.02, reason: null, final: true } : null }) as unknown as VnaBenchSession["items"][number];
const benchWith = (items: VnaBenchSession["items"]) => bench({ calibration: calibrated.calibration, session: session({ steps: calibrated.session.steps, items }) });
/** Карточки изделий: какие открыли, такие и пришли; ВАЦ находит изделие по его номеру. */
function serveItems() {
  vi.mocked(vnaBenchApi.resolve).mockImplementation(async (text) => ({ candidates: [targetOf(Number(text.split(".").at(-1)))] }));
  vi.mocked(qualityApi.item).mockImplementation(async (id) => {
    const found = card.items.find((one) => one.serial_id === id)!;
    return { ...itemCard, item: { ...itemCard.item, ...found, can_check: false, can_measure: true, passport_available: false }, checks: [vswrCheck],
      nav: { prev: null, next: { serial_id: "s3", short: ".КБ1.3" }, index: found.position, total: 4, next_waiting: null } } as QcItemCard;
  });
}
const aimLine = () => screen.getByText(/^ВАЦ запишет замер изделию:/);
async function askFrom(position: number) {
  fireEvent.click(await screen.findByRole("button", { name: new RegExp(`^FRX\\.831К\\.КБ1\\.${position} — `) }));
  fireEvent.click(await screen.findByRole("button", { name: /^(Перемерить|Измерить КСВН на ВАЦ)$/ }));
}
const measurementOf = (position: number, at: string) => ({ ...vswr, id: `m-${position}-${at}`, measured_at: at, serial_id: `s${position}`, number: `FRX.831К.КБ1.${position}` });

// Сценарий проверяющего: замер изделия закончился, пока цель стояла на другом, — карточка о нём не знает; «Перемерить» в его
// окне находит готовый результат, карточка перечитывается, и раньше цель уходила на следующее в очереди.
it.each([[1, "accepted"], [2, "rejected"]] as const)("keeps the VNA on item %i (%s) when its earlier result reaches a stale card right after «Перемерить»", async (position, _state) => {
  const stale = { ...card, measurements: [] };
  const read = vi.mocked(qualityApi.task).mockResolvedValue(stale);
  serveItems();
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(benchWith([benchItemOf(position, true)]));
  open();
  await screen.findByText("Следующее:");
  const before = read.mock.calls.length;
  read.mockResolvedValue({ ...card, measurements: [measurementOf(position, "2026-11-27T16:02:00+01:00")] });
  await askFrom(position);
  await waitFor(() => expect(read.mock.calls.length).toBeGreaterThan(before));   // панель нашла готовый результат — карточка перечитана
  await waitFor(() => expect(aimLine()).toHaveTextContent("последний замер: 27.11 16:02, КСВН 1,27"));
  expect(aimLine()).toHaveTextContent(`FRX.831К.КБ1.${position}`);
  expect(await screen.findByRole("button", { name: `Измерить заново: FRX.831К.КБ1.${position}` })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Измерить: / })).toBeNull();   // кнопки замера другого изделия нет
});

it.each([[1, "accepted"], [2, "rejected"], [3, "waiting"]] as const)("stays on item %i (%s) after its asked measurement is recorded and says so; only «Дальше по очереди» resumes the queue", async (position, _state) => {
  const queue = position === 3 ? 4 : 3;
  const base: QcTaskCard = { ...card, measurements: [], items: card.items.map((one) => (one.serial_id === "s4" ? tile(4, "waiting") : one)) };
  const read = vi.mocked(qualityApi.task).mockResolvedValue(base);
  serveItems();
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(benchWith([]));
  vi.spyOn(vnaBenchApi, "measure").mockImplementation(async () => {
    read.mockResolvedValue({ ...base, measurements: [measurementOf(position, "2026-11-27T16:10:00+01:00")],
      items: base.items.map((one) => (one.serial_id === `s${position}` && position === 3 ? { ...one, state: "accepted" as const, state_name: "Годен", vswr } : one)) });
    return benchWith([benchItemOf(position, true)]);
  });
  open();
  await askFrom(position);
  const press = await screen.findByRole("button", { name: `Измерить: FRX.831К.КБ1.${position}` });
  await waitFor(() => expect(press).toBeEnabled());
  expect(aimLine()).not.toHaveTextContent("последний замер");   // замеров ещё нет — сказать нечего
  fireEvent.click(press);
  await waitFor(() => expect(aimLine()).toHaveTextContent(`FRX.831К.КБ1.${position}`));
  await waitFor(() => expect(aimLine()).toHaveTextContent("последний замер: 27.11 16:10, КСВН 1,27"));
  expect(screen.queryByText("Следующее:")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: `Дальше по очереди: FRX.831К.КБ1.${queue}` }));
  expect(screen.queryByText(/^ВАЦ запишет замер изделию:/)).toBeNull();
  expect(screen.getByText("Следующее:").parentElement).toHaveTextContent(`FRX.831К.КБ1.${queue}`);
  expect(await screen.findByRole("button", { name: `Измерить: FRX.831К.КБ1.${queue}` })).toBeInTheDocument();
  expect(screen.queryByRole("dialog", { name: /ОТК · FRX/ })).toBeNull();   // очередь идёт дальше одним нажатием, без окна изделия
});

it("lets the target go when a person opens another item, by its tile or by the arrow of the window, and not when the same one is opened again", async () => {
  serveItems();
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(benchWith([]));
  open();
  const shut = async () => fireEvent.click(within(await screen.findByRole("dialog", { name: /ОТК · FRX/ })).getByRole("button", { name: "Закрыть" }));
  await askFrom(2);
  fireEvent.click(screen.getByRole("button", { name: "FRX.831К.КБ1.2 — брак" }));
  await shut();
  expect(aimLine()).toHaveTextContent("FRX.831К.КБ1.2");
  fireEvent.click(screen.getByRole("button", { name: "FRX.831К.КБ1.3 — ждёт" }));
  await shut();
  expect(screen.queryByText(/^ВАЦ запишет замер изделию:/)).toBeNull();
  await askFrom(2);
  fireEvent.click(screen.getByRole("button", { name: "FRX.831К.КБ1.2 — брак" }));
  fireEvent.click(await screen.findByRole("button", { name: "Следующее изделие" }));
  await screen.findByRole("dialog", { name: "ОТК · FRX.831К.КБ1.3" });
  await shut();
  expect(screen.queryByText(/^ВАЦ запишет замер изделию:/)).toBeNull();
  expect(screen.getByText("Следующее:").parentElement).toHaveTextContent("FRX.831К.КБ1.3");
});

// Окно изделия после «Годно» само открывает следующее ждущее — это не выбор человека: на кабелях всё ещё то, что просили измерить.
it("holds the target when the window itself moves to the next item after «Годно»", async () => {
  serveItems();
  const items = card.items.map((one) => (one.serial_id === "s4" ? tile(4, "waiting") : one));
  vi.mocked(qualityApi.task).mockResolvedValue({ ...card, items });
  vi.mocked(qualityApi.item).mockImplementation(async (id) => ({ ...itemCard, item: { ...itemCard.item, ...items.find((one) => one.serial_id === id)!, can_check: true, can_measure: true }, vswr, checks: [vswrCheck],
    nav: { prev: null, next: { serial_id: "s4", short: ".КБ1.4" }, index: 3, total: 4, next_waiting: id === "s3" ? { serial_id: "s4", short: ".КБ1.4" } : null } }) as QcItemCard);
  const decided = vi.spyOn(qualityApi, "decide").mockResolvedValue({ state: "accepted", state_name: "Годен", defect_number: null, attempt: 1 });
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(benchWith([]));
  open();
  await askFrom(3);
  fireEvent.click(screen.getByRole("button", { name: "FRX.831К.КБ1.3 — ждёт" }));
  fireEvent.click(await screen.findByRole("button", { name: "Годно → КБ1.4" }));
  const moved = await screen.findByRole("dialog", { name: "ОТК · FRX.831К.КБ1.4" });
  expect(decided).toHaveBeenCalledWith("s3", { version: 0, decision: "accept" });
  fireEvent.click(within(moved).getByRole("button", { name: "Закрыть" }));
  expect(screen.getByRole("button", { name: "FRX.831К.КБ1.4 — ждёт" })).toHaveAttribute("aria-pressed", "true");   // окно ушло на КБ1.4 …
  expect(aimLine()).toHaveTextContent("FRX.831К.КБ1.3");   // … а ВАЦ — на КБ1.3
  expect(await screen.findByRole("button", { name: "Измерить: FRX.831К.КБ1.3" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Измерить: FRX.831К.КБ1.4" })).toBeNull();
});
