import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiError, productionApi, type ProductionInstrument, type VswrTaskOverview } from "./api";
import { QcBatchFilesWindow, matchFile, numberKey, projectOf, vswrFilesRefusal } from "./QcBatchFilesWindow";
import { qualityApi, type QcTaskCard } from "./qualityApi";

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

// Ревью #1326: годный файл чужого изделия принял бы это изделие и напечатал паспорт без замера — номер проекта в имени
// обязывает к полному номеру, хвост «КБ1.5» — только в имени без номера проекта.
it("never takes the tail of a number of another project or another КБ", () => {
  expect(matchFile("FRX.831К.1.КБ1.5.s2p", rows)).toBeNull();      // другой проект, тот же хвост
  expect(matchFile("FRX.830К.2.КБ1.5.s2p", rows)).toBeNull();      // другой номер проекта
  expect(matchFile("FRX.830К.1.КБ2.5.s2p", rows)).toBeNull();      // тот же проект, другая КБ
  expect(matchFile("830К.1 КБ1.5.s2p", rows)).toBeNull();          // номер проекта без FRX — тоже только полный номер
  expect(matchFile("КБ1.50.s2p", rows)).toBeNull();                // «КБ1.5» не внутри «КБ1.50»
  expect(matchFile("FRX.830К.1.КБ1.5 повтор.s2p", rows)).toBe(5);  // полный номер — да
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

/** Ответ записи замера: вердикт сервера по записи. */
const written = (position: number, verdict: "pass" | "fail") => ({ position, measurement: { verdict } as never });
/** Карточка задания после записи: состояние ОТК изделий (`accepted` — принято по годному замеру). */
const taskCard = (states: Record<string, string>) => ({ items: Object.entries(states).map(([serial_id, state]) => ({ serial_id, state })) }) as unknown as QcTaskCard;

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
  await addFiles(["FRX.830К.1.КБ1.5.s2p", "FRX.830К.1.КБ1.6.s2p", "Изделие 8 (2).s2p", "FRX.831К.1.КБ1.5.s2p"]);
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
  expect(within(table).getByRole("row", { name: /831К/ })).toHaveTextContent("в имени номер изделия не из этой КБ");
  expect(within(dialog).getByRole("status")).toHaveTextContent("4 файла · сопоставлено 2 · годных 1 · не годных 1 · не запишется 2");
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

it("does not write two files for one item until one is moved or removed; after writing shows the result and «Готово»", async () => {
  localStorage.setItem("erp-quality-batch-vna", "vna");
  vi.spyOn(productionApi, "previewVswr").mockImplementation(async (payload) => preview(payload.position, 1.2, "pass"));
  vi.spyOn(productionApi, "uploadVswr").mockImplementation(async (payload) => written(payload.position, "pass"));
  vi.spyOn(qualityApi, "task").mockResolvedValue(taskCard({ s4: "accepted", s7: "accepted" }));
  const { close } = show();
  await addFiles(["FRX.830К.1.КБ1.4.s2p", "КБ1.4 повтор.csv"]);
  expect(await screen.findAllByText("второй файл на это изделие — выберите другое или уберите строку")).toHaveLength(2);
  expect(screen.getByRole("button", { name: "Записать" })).toBeDisabled();
  fireEvent.change(screen.getByRole("combobox", { name: "Изделие для файла КБ1.4 повтор.csv" }), { target: { value: "7" } });
  // Изделие выбрано руками — галочку ставит сам контролёр.
  const tick = screen.getByRole("checkbox", { name: "Записать КБ1.4 повтор.csv" });
  await waitFor(() => expect(tick).toBeEnabled());
  expect(tick).not.toBeChecked();
  fireEvent.click(tick);
  fireEvent.click(await screen.findByRole("button", { name: "Записать 2 замера" }));
  const result = await screen.findByRole("status", { name: "Итог записи" });
  await waitFor(() => expect(result).toHaveTextContent("Годных 2: принято в ОТК по замеру — 2"));
  expect(close).not.toHaveBeenCalled();
  expect(screen.queryByRole("button", { name: "Отмена" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Готово" }));
  expect(close).toHaveBeenCalled();
});

// Повторный обход 10.12.2026: после записи единственной кнопкой была «Отмена» — читалась как отмена записанного.
it("after writing tells how many are written, accepted by the measurement and waiting for «Годно», with «Готово» primary", async () => {
  localStorage.setItem("erp-quality-batch-vna", "vna");
  vi.spyOn(productionApi, "previewVswr").mockImplementation(async (payload) =>
    payload.position === 6 ? preview(6, 1.48, "fail") : preview(payload.position, 1.2, "pass"));
  vi.spyOn(productionApi, "uploadVswr").mockImplementation(async (payload) => written(payload.position, payload.position === 6 ? "fail" : "pass"));
  const cardRead = vi.spyOn(qualityApi, "task").mockResolvedValue(taskCard({ s4: "accepted", s5: "waiting", s6: "waiting" }));
  const onSaved = vi.fn();
  show(onSaved);
  await addFiles(["КБ1.4.csv", "КБ1.5.csv", "КБ1.6.csv", "без номера.csv"]);
  expect(await screen.findByRole("button", { name: "Отмена" })).toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", { name: "Записать 3 замера" }));
  const result = await screen.findByRole("status", { name: "Итог записи" });
  expect(result).toHaveTextContent("Записано 3 замера КСВН.");
  expect(result).toHaveTextContent("Не годных 1: решение «Брак…» — в карточке изделия.");
  await waitFor(() => expect(result).toHaveTextContent("Годных 2: принято в ОТК по замеру — 1; ждут «Годно» в карточке изделия — 1"), { timeout: 5000 });
  expect(cardRead).toHaveBeenCalledWith("t1");
  expect(onSaved).toHaveBeenCalledWith("Записано 3 замера КСВН · 830К.1 · КБ1");
  // Строка без изделия осталась: «Готово» главная, «Загрузить ещё файлы» рядом, «Отмены» больше нет.
  expect(screen.queryByRole("button", { name: "Отмена" })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Готово" })).toHaveClass("primary");
  fireEvent.click(screen.getByRole("button", { name: "Загрузить ещё файлы" }));
  expect(screen.queryByRole("row", { name: /КБ1\.4\.csv/ })).not.toBeInTheDocument();
  expect(screen.getByRole("row", { name: /без номера/ })).toBeInTheDocument();
  expect(result).toHaveTextContent("Записано 3 замера КСВН.");
}, 10000);

// Повторный обход 10.12.2026: файл другого проекта, изделие которому выбрано руками, писался без слова.
it("warns in the row when a file of another project is given an item by hand and writes it only once ticked", async () => {
  localStorage.setItem("erp-quality-batch-vna", "vna");
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue({ ...overview, task: { ...overview.task, project: "830К.1" } } as unknown as VswrTaskOverview);
  vi.spyOn(productionApi, "previewVswr").mockImplementation(async (payload) => preview(payload.position, 1.2, "pass"));
  const uploaded = vi.spyOn(productionApi, "uploadVswr").mockResolvedValue({ measurement: {} as never, position: 0 });
  vi.spyOn(qualityApi, "task").mockResolvedValue(taskCard({}));
  show();
  await addFiles(["FRX.831К.1.КБ1.5.s2p", "КБ1.2.csv"]);
  const row = await screen.findByRole("row", { name: /831К/ });
  expect(row).toHaveTextContent("в имени номер изделия не из этой КБ");
  fireEvent.change(within(row).getByRole("combobox", { name: "Изделие для файла FRX.831К.1.КБ1.5.s2p" }), { target: { value: "3" } });
  await waitFor(() => expect(row).toHaveTextContent("в имени файла проект 831К.1, вы выбрали изделие FRX.830К.1.КБ1.3 — проверьте и отметьте галочку"));
  const tick = within(row).getByRole("checkbox", { name: "Записать FRX.831К.1.КБ1.5.s2p" });
  await waitFor(() => expect(tick).toBeEnabled());
  expect(tick).not.toBeChecked();
  expect(screen.getByRole("button", { name: "Записать 1 замер" })).toBeInTheDocument();   // только КБ1.2
  fireEvent.click(tick);
  expect(row).toHaveTextContent("файл другого изделия — отмечен вами");
  fireEvent.click(screen.getByRole("button", { name: "Записать 2 замера" }));
  await waitFor(() => expect(uploaded).toHaveBeenCalledTimes(2));
  expect(uploaded.mock.calls.map(([payload]) => payload.position).sort()).toEqual([2, 3]);
});

it("names the project of a file or a factory number", () => {
  expect(projectOf("FRX.716К.1.КБ1.3.s2p")).toBe("716К.1");
  expect(projectOf("frx.831k.1.kb1.5.s2p")).toBe("831К.1");
  expect(projectOf("830К.1 КБ1.5.s2p")).toBe("830К.1");
  expect(projectOf("FRX.831К.КБ4.2")).toBe("831К");
  expect(projectOf("КБ1.5.csv")).toBe("");
});

// Повторный обход 10.12.2026 (716К.1 FAKRA): окно говорило «Укажите полосу замера», а поля полосы нет. Решение: файлы КБ без
// нормы, без её полосы или с «КСВН не проверять» по ЭТК не грузятся вовсе — причина и ссылка на ЭТК, ни приёмки, ни паспорта.
it("refuses batch files when the ETK does not check VSWR, has no norm or no band", () => {
  const band: [number, number] = [1000, 3000];
  expect(vswrFilesRefusal({ status: "ok", band_mhz: band }, "none")).toBe("по ЭТК КСВН не проверяется");
  expect(vswrFilesRefusal({ status: "undefined", reason: "у 59K13o-1M4A4 нет КСВ в БД.КОАКС", band_mhz: [1, null] }, "all"))
    .toBe("норма КСВН в ЭТК не установлена (у 59K13o-1M4A4 нет КСВ в БД.КОАКС)");
  expect(vswrFilesRefusal({ status: "ok", band_mhz: null }, "all")).toBe("в норме КСВН ЭТК нет полосы замера");
  expect(vswrFilesRefusal({ status: "ok", band_mhz: [1000, null] }, "sample")).toBe("в норме КСВН ЭТК нет полосы замера");
  expect(vswrFilesRefusal({ status: "ok", band_mhz: band }, "all")).toBe("");
});

it("shows the reason and the ETK link instead of the file picker for a КБ without a norm", async () => {
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue({ ...overview, task: { ...overview.task, project: "716К.1" }, control: { mode: "all", every: null },
    norm: { status: "undefined", reason: "у 59K13o-1M4A4 нет КСВ в БД.КОАКС", vswr_max: null, band_mhz: [1, null] } } as unknown as VswrTaskOverview);
  const previewed = vi.spyOn(productionApi, "previewVswr");
  show();
  const dialog = await screen.findByRole("dialog", { name: "Замеры КСВН партии · 830К.1 · КБ1" });
  expect(await within(dialog).findByText(/Замеры файлами не загружаются:/)).toBeInTheDocument();
  expect(dialog).toHaveTextContent("норма КСВН в ЭТК не установлена (у 59K13o-1M4A4 нет КСВ в БД.КОАКС)");
  expect(within(dialog).getByRole("link", { name: "Открыть ЭТК 716К.1" })).toHaveAttribute("href", "?section=techcards&project=716%D0%9A.1");
  expect(within(dialog).queryByLabelText("Файлы замеров партии")).not.toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: /^Записать/ })).not.toBeInTheDocument();
  expect(dialog).not.toHaveTextContent("Укажите полосу");
  expect(previewed).not.toHaveBeenCalled();
});

it("asks before closing with files that are not written", async () => {
  localStorage.setItem("erp-quality-batch-vna", "vna");
  vi.spyOn(productionApi, "previewVswr").mockImplementation(async (payload) => preview(payload.position, 1.2, "pass"));
  const { close } = show();
  await addFiles(["FRX.830К.1.КБ1.4.s2p"]);
  fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
  const confirm = await screen.findByRole("dialog", { name: "Закрыть без записи?" });
  expect(close).not.toHaveBeenCalled();
  // Опасное — слева и красным; «Вернуться» справа (стандарт окон §3).
  const [first, last] = within(confirm).getAllByRole("button");
  expect(first).toHaveTextContent("Закрыть без записи");
  expect(first).toHaveClass("danger");
  expect(last).toHaveTextContent("Вернуться");
  fireEvent.click(within(confirm).getByRole("button", { name: "Закрыть без записи" }));
  expect(close).toHaveBeenCalled();
});

it("previews a row again only when its own inputs change, the reason only for items measured before, two at a time", async () => {
  localStorage.setItem("erp-quality-batch-vna", "vna");
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue({ ...overview, serials: [serial(1, { attempts: 1 }), ...rows.slice(1, 8)] } as unknown as VswrTaskOverview);
  let open = 0, most = 0;
  const previewed = vi.spyOn(productionApi, "previewVswr").mockImplementation(async (payload) => {
    open += 1; most = Math.max(most, open);
    await new Promise((resolve) => setTimeout(resolve, 5));
    open -= 1;
    return preview(payload.position, 1.2, "pass");
  });
  show();
  await addFiles(["КБ1.1.csv", "КБ1.2.csv", "КБ1.3.csv", "КБ1.4.csv", "КБ1.5.csv"]);
  await waitFor(() => expect(previewed).toHaveBeenCalledTimes(5));
  expect(most).toBeLessThanOrEqual(2);
  // Набор причины по буквам не гоняет проверки; по уходу из поля — одна, и только у изделия с прежним замером.
  const field = screen.getByLabelText(/Причина повторного измерения/);
  for (const text of ["п", "пе", "пер", "перемер"]) fireEvent.change(field, { target: { value: text } });
  expect(previewed).toHaveBeenCalledTimes(5);
  fireEvent.blur(field);
  await waitFor(() => expect(previewed).toHaveBeenCalledTimes(6));
  expect(previewed.mock.calls[5][0]).toMatchObject({ position: 1, remeasure_reason: "перемер" });
});

it("writes only the ticked rows", async () => {
  localStorage.setItem("erp-quality-batch-vna", "vna");
  vi.spyOn(productionApi, "previewVswr").mockImplementation(async (payload) => preview(payload.position, 1.2, "pass"));
  const uploaded = vi.spyOn(productionApi, "uploadVswr").mockResolvedValue({ measurement: {} as never, position: 0 });
  show();
  await addFiles(["КБ1.4.csv", "КБ1.5.csv"]);
  const tick = await screen.findByRole("checkbox", { name: "Записать КБ1.5.csv" });
  await waitFor(() => expect(tick).toBeChecked());
  expect(screen.getByText(/Годных замеров к записи: 2/)).toBeInTheDocument();
  fireEvent.click(tick);
  fireEvent.click(screen.getByRole("button", { name: "Записать 1 замер" }));
  await waitFor(() => expect(uploaded).toHaveBeenCalledTimes(1));
  expect(uploaded.mock.calls[0][0]).toMatchObject({ position: 4 });
});

// Ревью #1351: файл без номера, изделие которому выбрано руками, ставился на запись сразу, а файл другого проекта — нет.
// Одна строгость: любой файл с изделием, выбранным руками, пишется только с галочкой контролёра.
it("writes a file without a number given an item by hand only once ticked", async () => {
  localStorage.setItem("erp-quality-batch-vna", "vna");
  vi.spyOn(productionApi, "previewVswr").mockImplementation(async (payload) => preview(payload.position, 1.2, "pass"));
  const uploaded = vi.spyOn(productionApi, "uploadVswr").mockImplementation(async (payload) => written(payload.position, "pass"));
  vi.spyOn(qualityApi, "task").mockResolvedValue(taskCard({}));
  show();
  await addFiles(["Изделие 8 (2).s2p"]);
  const row = await screen.findByRole("row", { name: /Изделие 8/ });
  fireEvent.change(within(row).getByRole("combobox", { name: "Изделие для файла Изделие 8 (2).s2p" }), { target: { value: "8" } });
  const tick = within(row).getByRole("checkbox", { name: "Записать Изделие 8 (2).s2p" });
  await waitFor(() => expect(tick).toBeEnabled());
  expect(tick).not.toBeChecked();
  expect(row).toHaveTextContent("изделие выбрано вручную — проверьте и отметьте галочку");
  expect(screen.getByRole("button", { name: "Записать" })).toBeDisabled();
  fireEvent.click(tick);
  fireEvent.click(screen.getByRole("button", { name: "Записать 1 замер" }));
  await waitFor(() => expect(uploaded).toHaveBeenCalledTimes(1));
  expect(uploaded.mock.calls[0][0]).toMatchObject({ position: 8 });
});

// Обход 26.12.2026: КСВН 1,21 при норме 1,35 читался как «не годно · решение „Брак…“» — файл всего лишь не покрыл полосу.
it("calls a sweep that does not cover the band incomplete, not a reject, and does not tick it by itself", async () => {
  localStorage.setItem("erp-quality-batch-vna", "vna");
  const short = "Конец А: файл не покрывает полосу нормы целиком";
  vi.spyOn(productionApi, "previewVswr").mockImplementation(async (payload) => {
    const answer = preview(payload.position, payload.position === 6 ? 1.48 : 1.21, "fail");
    return { ...answer, measurement: { ...answer.measurement, verdict_reason: payload.position === 6 ? "Конец А: КСВН выше нормы" : short,
      ...(payload.position === 5 ? {} : { incomplete: payload.position === 4 }) } };   // изделие 5 — ответ старого сервера, без поля
  });
  const uploaded = vi.spyOn(productionApi, "uploadVswr").mockImplementation(async (payload) => ({ position: payload.position, measurement: { verdict: "fail", incomplete: payload.position === 4 } as never }));
  vi.spyOn(qualityApi, "task").mockResolvedValue(taskCard({}));
  show();
  await addFiles(["КБ1.4.csv", "КБ1.5.csv", "КБ1.6.csv"]);
  for (const name of ["КБ1.4", "КБ1.5"]) {
    const row = await screen.findByRole("row", { name: new RegExp(name.replace(".", "\\.")) });
    await waitFor(() => expect(row).toHaveTextContent(/замер неполный: конец А: файл не покрывает полосу 1.000–18.000 МГц — снимите заново/));
    expect(within(row).getByText("неполный")).toBeInTheDocument();
    expect(row).not.toHaveTextContent(/не годно|Брак/);
    expect(within(row).getByRole("checkbox")).not.toBeChecked();
  }
  expect(screen.getByRole("row", { name: /КБ1\.6/ })).toHaveTextContent("не годнозамер, попытка 1 · Конец А: КСВН выше нормы · решение «Брак…» — в карточке изделия");
  fireEvent.click(screen.getByRole("checkbox", { name: "Записать КБ1.4.csv" }));
  fireEvent.click(screen.getByRole("button", { name: "Записать 2 замера" }));
  await waitFor(() => expect(uploaded).toHaveBeenCalledTimes(2));
  const result = await screen.findByRole("status", { name: "Итог записи" });
  expect(result).toHaveTextContent("Не годных 1: решение «Брак…»");
  expect(result).toHaveTextContent("Неполных 1: файл не покрыл полосу нормы — снимите замер заново.");
});

it("a verdict without a reason (an old answer) stays a plain reject", async () => {
  localStorage.setItem("erp-quality-batch-vna", "vna");
  vi.spyOn(productionApi, "previewVswr").mockImplementation(async (payload) => { const answer = preview(payload.position, 1.2, "fail");
    delete (answer.measurement as { verdict_reason?: string }).verdict_reason; return answer; });
  show();
  await addFiles(["КБ1.4.csv"]);
  await waitFor(() => expect(screen.getByRole("row", { name: /КБ1\.4/ })).toHaveTextContent("не годнозамер, попытка 1 · решение «Брак…» — в карточке изделия"));
});

it("after everything is written the footer says so, not «0 файлов · сопоставлено 0»", async () => {
  localStorage.setItem("erp-quality-batch-vna", "vna");
  vi.spyOn(productionApi, "previewVswr").mockImplementation(async (payload) => preview(payload.position, 1.2, "pass"));
  vi.spyOn(productionApi, "uploadVswr").mockImplementation(async (payload) => written(payload.position, "pass"));
  vi.spyOn(qualityApi, "task").mockResolvedValue(taskCard({ s4: "accepted", s5: "accepted" }));
  show();
  await addFiles(["КБ1.4.csv", "КБ1.5.csv"]);
  fireEvent.click(await screen.findByRole("button", { name: "Записать 2 замера" }));
  expect(await screen.findByText("все файлы записаны: 2 замера")).toBeInTheDocument();
  expect(screen.queryByText(/0 файлов/)).toBeNull();
});

// Решает сервер (`vswr_file_name.py`): чужое изделие — отказ только этому файлу; имя без номера — запись с подтверждением.
it("twenty files, one of another item: the refusal is its alone, the rest are written without a question", async () => {
  localStorage.setItem("erp-quality-batch-vna", "vna");
  const serials = Array.from({ length: 20 }, (_, index) => serial(index + 1));
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue({ ...overview, serials } as unknown as VswrTaskOverview);
  const refusal = "Файл «КБ1.99.csv» — замер другого изделия: в имени КБ1.99, а загружаете в FRX.830К.1.КБ1.20";
  vi.spyOn(productionApi, "previewVswr").mockImplementation(async (payload) => {
    if (payload.file_name === "КБ1.99.csv") throw new ApiError(refusal, 422, { code: "file_of_other_item", message: refusal });
    return preview(payload.position, 1.2, "pass");
  });
  const uploaded = vi.spyOn(productionApi, "uploadVswr").mockImplementation(async (payload) => written(payload.position, "pass"));
  vi.spyOn(qualityApi, "task").mockResolvedValue(taskCard({}));
  show();
  await addFiles([...serials.slice(0, 19).map((row) => `${row.factory_number}.s2p`), "КБ1.99.csv"]);
  const other = await screen.findByRole("row", { name: /КБ1\.99/ });
  fireEvent.change(within(other).getByRole("combobox"), { target: { value: "20" } });
  await waitFor(() => expect(other).toHaveTextContent(`не запишется: ${refusal}`));
  expect(within(other).getByRole("checkbox")).toBeDisabled();
  fireEvent.click(await screen.findByRole("button", { name: "Записать 19 замеров" }));
  await waitFor(() => expect(uploaded).toHaveBeenCalledTimes(19));
  expect(uploaded.mock.calls.some(([payload]) => payload.position === 20 || "file_confirmed" in payload)).toBe(false);
});

it("a file the server does not recognise is written only ticked, and the tick goes with it", async () => {
  localStorage.setItem("erp-quality-batch-vna", "vna");
  vi.spyOn(productionApi, "previewVswr").mockImplementation(async (payload) => ({ ...preview(payload.position, 1.2, "pass"),
    ...(payload.file_name.startsWith("8") ? { file_question: "В имени файла «8.csv» нет номера изделия FRX.830К.1.КБ1.8 — подтвердите, что это замер FRX.830К.1.КБ1.8" } : {}) }));
  const uploaded = vi.spyOn(productionApi, "uploadVswr").mockImplementation(async (payload) => written(payload.position, "pass"));
  vi.spyOn(qualityApi, "task").mockResolvedValue(taskCard({}));
  show();
  await addFiles(["8.csv", "КБ1.4.csv"]);
  fireEvent.change(await screen.findByRole("combobox", { name: "Изделие для файла 8.csv" }), { target: { value: "8" } });
  const tick = screen.getByRole("checkbox", { name: "Записать 8.csv" });
  await waitFor(() => expect(tick).toBeEnabled());
  expect(tick).not.toBeChecked();
  fireEvent.click(tick);
  fireEvent.click(screen.getByRole("button", { name: "Записать 2 замера" }));
  await waitFor(() => expect(uploaded).toHaveBeenCalledTimes(2));
  expect(uploaded.mock.calls.map(([payload]) => [payload.position, (payload as { file_confirmed?: boolean }).file_confirmed])).toEqual(expect.arrayContaining([[8, true], [4, undefined]]));
});

it("the window is gone: a late answer starts neither another check nor another write", async () => {
  localStorage.setItem("erp-quality-batch-vna", "vna");
  const answers: (() => void)[] = [];
  const previewed = vi.spyOn(productionApi, "previewVswr").mockImplementation((payload) => new Promise((resolve) => answers.push(() => resolve(preview(payload.position, 1.2, "pass")))));
  const uploaded = vi.spyOn(productionApi, "uploadVswr");
  const view = render(<QcBatchFilesWindow taskId="t1" label="830К.1 · КБ1" instruments={[vna]} close={vi.fn()} onSaved={vi.fn()} />);
  await addFiles(["КБ1.1.csv", "КБ1.2.csv", "КБ1.3.csv", "КБ1.4.csv"]);
  await waitFor(() => expect(previewed).toHaveBeenCalledTimes(2));
  view.unmount();
  answers.forEach((answer) => answer());
  await new Promise((resolve) => setTimeout(resolve, 30));
  expect(previewed).toHaveBeenCalledTimes(2);
  expect(uploaded).not.toHaveBeenCalled();
});

// Ревью #1351: итог — по тому, что сервер записал и как судил, а не по предпросмотру.
it("counts the result by the verdicts of the write, not of the preview", async () => {
  localStorage.setItem("erp-quality-batch-vna", "vna");
  vi.spyOn(productionApi, "previewVswr").mockImplementation(async (payload) => preview(payload.position, 1.2, "pass"));
  vi.spyOn(productionApi, "uploadVswr").mockImplementation(async (payload) => written(payload.position, payload.position === 5 ? "fail" : "pass"));
  vi.spyOn(qualityApi, "task").mockResolvedValue(taskCard({ s4: "accepted" }));
  show();
  await addFiles(["КБ1.4.csv", "КБ1.5.csv"]);
  fireEvent.click(await screen.findByRole("button", { name: "Записать 2 замера" }));
  const result = await screen.findByRole("status", { name: "Итог записи" });
  expect(result).toHaveTextContent("Не годных 1: решение «Брак…» — в карточке изделия.");
  await waitFor(() => expect(result).toHaveTextContent("Годных 1: принято в ОТК по замеру — 1"));
});
