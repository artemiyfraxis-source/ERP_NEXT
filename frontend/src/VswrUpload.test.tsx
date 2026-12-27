import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ApiError, productionApi, type ProductionInstrument, type VswrMeasurement, type VswrNorm, type VswrSerialRow } from "./api";
import { VswrUploadWindow } from "./VswrSection";
import { incompleteText, isIncomplete } from "./vswrIncomplete";

/* «Загрузить файл замера» изделия (обход 26.12.2026): файл FRX.….КБ1.6 записывался в КБ1.3 как «Годен 1,25» и ушёл бы в паспорт. Чей
   замер в файле, решает сервер (`vswr_file_name.py`); окно показывает отказ или спрашивает. Данные выдуманные. */
afterEach(() => vi.restoreAllMocks());

const vna = { id: "vna", inventory_number: "СИ.002", name: "Planar S50180 — ВАЦ", kind: "Средство измерений", status: "Действует", instrument_type: "ВАЦ",
  vna_app: "S2VNA", is_vna: true, verification_due: "2099-11-03T00:00:00" } as unknown as ProductionInstrument;
const norm = { status: "ok", reason: "", vswr_max: 1.35, band_mhz: [1000, 3000] } as unknown as VswrNorm;
const row = { position: 3, serial_id: "s3", serial_number: "ПЗ-0004-0003", factory_number: "FRX.591К.3.КБ1.3", status: "В работе", attempts: 0, in_sample: true, latest: null } as VswrSerialRow;
const saved = (extra: object = {}) => ({ position: 3, measurement: { id: "m", attempt: 1, max_vswr: 1.25, max_vswr_mhz: 1800, norm_vswr_max: 1.35, verdict: "pass", verdict_name: "Годно", verdict_manual: false,
  verdict_reason: "", band_mhz: [1000, 3000], trace: [], file_meta: {}, ...extra } as unknown as VswrMeasurement });
const refuse = (code: string, message: string) => code === "file_item_unconfirmed"
  ? new ApiError(`${message}. Если галочки подтверждения нет — обновите страницу (F5)`, 422, { code, question: message, message: `${message}. Если галочки подтверждения нет — обновите страницу (F5)` })
  : new ApiError(message, 422, { code, message });
const OTHER = "Файл «FRX.591К.3.КБ1.6.s2p» — замер другого изделия: в имени 591К.3.КБ1.6, а загружаете в FRX.591К.3.КБ1.3. Замер не записан";
const ASKED = "В имени файла «8.s2p» нет номера изделия FRX.591К.3.КБ1.3 — подтвердите, что это замер FRX.591К.3.КБ1.3";

function show(onSaved = vi.fn(async () => undefined), onReject = vi.fn()) {
  render(<VswrUploadWindow task={{ id: "t1", number: "ПЗ-0004", name: "", quantity: 8 }} norm={norm} row={row} instruments={[vna]} standInstrumentId="vna" capture={false} flow={false}
    close={vi.fn()} onSaved={onSaved} nextLabel="" canReject onReject={onReject} label="КБ1.3" />);
  return { onSaved, choose: (name: string) => fireEvent.change(screen.getByLabelText("Файл замера", { selector: "input" }), { target: { files: [new File(["1"], name)] } }),
    load: () => screen.getByRole("button", { name: "Загрузить замер" }) };
}

it("a file of another item is refused with both items named, nothing is stored; the right file goes through", async () => {
  const upload = vi.spyOn(productionApi, "uploadVswr").mockRejectedValueOnce(refuse("file_of_other_item", OTHER)).mockResolvedValueOnce(saved());
  const { onSaved, choose, load } = show();
  choose("FRX.591К.3.КБ1.6.s2p");
  fireEvent.click(load());
  expect(await screen.findByRole("alert")).toHaveTextContent(OTHER);
  expect(screen.queryByRole("checkbox")).toBeNull();   // обойти отказ галочкой нельзя
  expect(onSaved).not.toHaveBeenCalled();
  choose("FRX.591К.3.КБ1.3.s2p");
  expect(screen.queryByRole("alert")).toBeNull();
  fireEvent.click(load());
  await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
  expect(upload.mock.calls.map(([payload]) => "file_confirmed" in payload)).toEqual([false, false]);
});

it("a name without an item number is a question: the answer is a tick, and another file asks anew", async () => {
  const upload = vi.spyOn(productionApi, "uploadVswr").mockImplementation(async (payload) => {
    if (!(payload as { file_confirmed?: boolean }).file_confirmed) throw refuse("file_item_unconfirmed", ASKED);
    return saved();
  });
  const { onSaved, choose, load } = show();
  choose("8.s2p");
  fireEvent.click(load());
  const asked = await screen.findByRole("alert");
  expect(asked).toHaveTextContent(ASKED);
  expect(asked).not.toHaveTextContent("F5");   // совет — странице без галочки
  await waitFor(() => expect(within(asked).getByRole("checkbox")).toBeEnabled());
  expect(load()).toBeDisabled();
  fireEvent.click(within(asked).getByRole("checkbox", { name: "Это замер изделия КБ1.3" }));
  choose("9.s2p");
  expect(screen.queryByRole("checkbox")).toBeNull();   // ответ был про прежний файл
  fireEvent.click(load());
  fireEvent.click(await screen.findByRole("checkbox", { name: "Это замер изделия КБ1.3" }));
  await waitFor(() => expect(load()).toBeEnabled());
  fireEvent.click(load());
  await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
  expect(upload.mock.calls.map(([payload]) => [payload.file_name, (payload as { file_confirmed?: boolean }).file_confirmed])).toEqual([["8.s2p", undefined], ["9.s2p", undefined], ["9.s2p", true]]);
});

it("an incomplete sweep is «Неполный», says what to do and is not offered as a reject", async () => {
  vi.spyOn(productionApi, "uploadVswr").mockResolvedValue(saved({ verdict: "fail", incomplete: true, verdict_reason: "Конец А: файл не покрывает полосу нормы целиком" }));
  const { choose, load } = show();
  choose("КБ1.3.s2p");
  fireEvent.click(load());
  expect(await screen.findByText("Неполный")).toBeInTheDocument();
  expect(screen.getByText(/^Замер неполный: конец А: файл не покрывает полосу 1.000–3.000 МГц — снимите заново\. Это не брак изделия\.$/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "В брак ОТК" })).toBeNull();
});

it("says what the sweep lacks: the band in numbers, both ends in one phrase", () => {
  const band: [number, number] = [10, 900], short = "файл не покрывает полосу нормы целиком";
  expect(incompleteText(`Конец А: ${short}; Конец Б: ${short}`, band)).toBe("файл не покрывает полосу 10–900 МГц");
  expect(incompleteText("Не измерен конец Б", band)).toBe("не измерен конец Б");
  expect(incompleteText(undefined, null)).toBe("файл не покрывает полосу нормы");
});

it("tells an incomplete sweep from a reject by the server's word, on an old answer by its reason", () => {
  expect(isIncomplete({ verdict: "fail", incomplete: true })).toBe(true);
  expect(isIncomplete({ verdict: "fail", incomplete: false, verdict_reason: "Не измерен конец Б" })).toBe(false);
  expect(isIncomplete({ verdict: "fail", verdict_reason: "Не измерен конец Б" })).toBe(true);
  expect(isIncomplete({ verdict: "fail", verdict_reason: "Конец А: КСВН выше нормы; Не измерен конец Б" })).toBe(false);
  expect(isIncomplete({ verdict: "fail" })).toBe(false);
  expect(isIncomplete({ verdict: "pass", incomplete: true })).toBe(false);
  expect(isIncomplete(null)).toBe(false);
});
