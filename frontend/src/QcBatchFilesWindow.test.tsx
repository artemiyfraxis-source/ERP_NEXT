import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiError, productionApi, type ProductionInstrument, type VswrTaskOverview } from "./api";
import { QcBatchFilesWindow, matchFile, numberKey } from "./QcBatchFilesWindow";

const serial = (position: number, extra: Record<string, unknown> = {}) => ({
  position, serial_id: `s${position}`, serial_number: `ПЗ-0004-000${position}`, factory_number: `FRX.830К.1.КБ1.${position}`,
  status: "ждёт ОТК", attempts: 0, in_sample: true, latest: null, ...extra,
});
const rows = [1, 2, 3, 4, 5, 6, 7, 8, 10].map((position) => serial(position));

it("matches a file to an item only by a whole number in its name", () => {
  expect(matchFile("FRX.830К.1.КБ1.5.s2p", rows)).toBe(5);
  expect(matchFile("frx.830k.1.kb1.6.s1p", rows)).toBe(6);          // латиница и регистр
  expect(matchFile("КБ1.7.csv", rows)).toBe(7);                      // хвост заводского номера
  expect(matchFile("FRX.830К.1.КБ1.10.s2p", rows)).toBe(10);         // «КБ1.1» внутри «КБ1.10» — не совпадение
  expect(matchFile("ПЗ-0004-0003 замер.csv", rows)).toBe(3);
  expect(matchFile("Изделие 8 (2).s2p", rows)).toBeNull();            // номера нет — не угадываем
  expect(matchFile("КБ1.2 и КБ1.3.csv", rows)).toBe("ambiguous");
  expect(numberKey("FRX.830K.1.KB1.6")).toBe(numberKey("FRX.830К.1.КБ1.6"));
});

const vna = { id: "vna", inventory_number: "СИ.002", name: "Planar S50180 — анализатор цепей векторный", kind: "Средство измерений", status: "Действует",
  verification_due: "2027-11-03T00:00:00", instrument_type: "ВАЦ", vna_app: "S2VNA", is_vna: true } as unknown as ProductionInstrument;
const caliper = { ...vna, id: "cal", inventory_number: "ИНВ-0143", name: "Штангенциркуль ШЦ-150", instrument_type: "Штангенциркуль", vna_app: "", is_vna: false } as unknown as ProductionInstrument;
const overview = { task: { id: "t1", number: "ПЗ-0004", name: "", quantity: 8 }, norm: { status: "ok", reason: "", vswr_max: 1.35, band_mhz: [1000, 18000] },
  control: {}, required: { total: 8, measured: 0 }, serials: rows.slice(0, 8) } as unknown as VswrTaskOverview;
const file = (name: string) => new File(["# MHz S RI R 50\n1000 0.05 0 0.8 0 0.8 0 0.05 0\n"], name, { type: "text/plain" });
const preview = (position: number, max: number, verdict: "pass" | "fail") => ({ position, recorded: false, measurement: {
  serial_id: `s${position}`, attempt: 1, band_mhz: [1000, 18000], max_vswr: max, max_vswr_mhz: 6200, norm_vswr_max: 1.35, verdict,
  verdict_name: verdict === "pass" ? "Годно" : "Не годно", awaits_confirmation: false, verdict_reason: "", file_name: "" } }) as Awaited<ReturnType<typeof productionApi.previewVswr>>;

beforeEach(() => { localStorage.clear(); vi.spyOn(productionApi, "vswrTask").mockResolvedValue(overview); });
afterEach(() => { vi.restoreAllMocks(); });

function show(onSaved = vi.fn(), close = vi.fn()) {
  render(<QcBatchFilesWindow taskId="t1" label="830К.1 · КБ1" instruments={[vna, caliper]} close={close} onSaved={onSaved} />);
  return { onSaved, close };
}
async function addFiles(names: string[]) {
  const input = await screen.findByLabelText("Файлы замеров партии");
  await waitFor(() => expect(productionApi.vswrTask).toHaveBeenCalled());
  await screen.findByText(/норма ≤ 1,35/);
  fireEvent.change(input, { target: { files: names.map(file) } });
}

it("checks every matched file on the server before writing, lists the unmatched one and writes only the checked", async () => {
  const previewed = vi.spyOn(productionApi, "previewVswr").mockImplementation(async (payload) =>
    payload.position === 6 ? preview(6, 1.48, "fail") : preview(payload.position, 1.24, "pass"));
  const uploaded = vi.spyOn(productionApi, "uploadVswr").mockResolvedValue({ measurement: {} as never, position: 0 });
  const { onSaved, close } = show();
  const dialog = await screen.findByRole("dialog", { name: "Замеры КСВН партии · 830К.1 · КБ1" });
  // Только ВАЦ, и ни один не выбран сам.
  const instrument = within(dialog).getByRole("combobox", { name: "Прибор" });
  expect(within(instrument).getAllByRole("option").map((option) => option.textContent)).toEqual(["— выберите ВАЦ —", "СИ.002 · Planar S50180"]);
  expect(instrument).toHaveValue("");
  await addFiles(["FRX.830К.1.КБ1.5.s2p", "FRX.830К.1.КБ1.6.s2p", "Изделие 8 (2).s2p"]);
  expect(await within(dialog).findAllByText("выберите прибор")).toHaveLength(2);
  expect(previewed).not.toHaveBeenCalled();
  fireEvent.change(instrument, { target: { value: "vna" } });
  await waitFor(() => expect(previewed).toHaveBeenCalledTimes(2));
  expect(previewed.mock.calls.map(([payload]) => [payload.position, payload.instrument_id, payload.band_from_mhz, payload.band_to_mhz]))
    .toEqual(expect.arrayContaining([[5, "vna", 1000, 18000], [6, "vna", 1000, 18000]]));
  const table = within(dialog).getByRole("table", { name: "Файлы замеров партии" });
  const bad = within(table).getByRole("row", { name: /КБ1\.6\.s2p/ });
  expect(await within(bad).findByText("не годно")).toBeInTheDocument();
  expect(bad).toHaveTextContent("1,48");
  expect(bad).toHaveTextContent("решение «Брак…» — в карточке изделия");
  expect(within(table).getByRole("row", { name: /Изделие 8/ })).toHaveTextContent("номера изделия в имени файла нет — выберите изделие");
  expect(within(dialog).getByRole("status")).toHaveTextContent("3 файла · сопоставлено 2 · годных 1 · не годных 1 · не запишется 1");
  fireEvent.click(within(dialog).getByRole("button", { name: "Записать 2 замера" }));
  await waitFor(() => expect(uploaded).toHaveBeenCalledTimes(2));
  expect(uploaded.mock.calls.map(([payload]) => payload.position).sort()).toEqual([5, 6]);
  await waitFor(() => expect(onSaved).toHaveBeenCalledWith("Записано 2 замера КСВН · 830К.1 · КБ1"));
  expect(close).not.toHaveBeenCalled();   // несопоставленный файл остался — окно не закрывается
  expect(localStorage.getItem("erp-quality-batch-vna")).toBe("vna");
});

it("shows the server refusal of a file in its row and does not count it", async () => {
  localStorage.setItem("erp-quality-batch-vna", "vna");
  vi.spyOn(productionApi, "previewVswr").mockRejectedValue(new ApiError("Поверка СИ.002 просрочена", 422));
  show();
  await addFiles(["FRX.830К.1.КБ1.4.s2p"]);
  expect(await screen.findByText("не запишется: Поверка СИ.002 просрочена")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Записать" })).toBeDisabled();
});

it("does not write two files for one item until one is moved or removed, and closes after writing everything", async () => {
  localStorage.setItem("erp-quality-batch-vna", "vna");
  vi.spyOn(productionApi, "previewVswr").mockImplementation(async (payload) => preview(payload.position, 1.2, "pass"));
  vi.spyOn(productionApi, "uploadVswr").mockResolvedValue({ measurement: {} as never, position: 0 });
  const { close } = show();
  await addFiles(["FRX.830К.1.КБ1.4.s2p", "КБ1.4 повтор.csv"]);
  expect(await screen.findAllByText("второй файл на это изделие — выберите другое или уберите строку")).toHaveLength(2);
  expect(screen.getByRole("button", { name: "Записать" })).toBeDisabled();
  fireEvent.change(screen.getByRole("combobox", { name: "Изделие для файла КБ1.4 повтор.csv" }), { target: { value: "7" } });
  fireEvent.click(await screen.findByRole("button", { name: "Записать 2 замера" }));
  await waitFor(() => expect(close).toHaveBeenCalled());
});

it("asks before closing with files that are not written", async () => {
  localStorage.setItem("erp-quality-batch-vna", "vna");
  vi.spyOn(productionApi, "previewVswr").mockImplementation(async (payload) => preview(payload.position, 1.2, "pass"));
  const { close } = show();
  await addFiles(["FRX.830К.1.КБ1.4.s2p"]);
  fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
  const confirm = await screen.findByRole("dialog", { name: "Закрыть без записи?" });
  expect(close).not.toHaveBeenCalled();
  fireEvent.click(within(confirm).getByRole("button", { name: "Закрыть без записи" }));
  expect(close).toHaveBeenCalled();
});
