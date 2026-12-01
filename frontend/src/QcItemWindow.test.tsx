import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { QcItemWindow, acceptProblems, vswrLine } from "./QcItemWindow";
import { productionApi, type VswrTaskOverview } from "./api";
import * as passportPrint from "./coaxPassportPrint";
import { qualityApi, type QcItemCard, type QcItemCheck } from "./qualityApi";
import { setRightsPrincipal } from "./rights";

const check = (position: number, kind: QcItemCheck["kind"], title: string, extra: Partial<QcItemCheck> = {}): QcItemCheck => ({
  position, kind, title, criterion: `критерий ${title}`, source: "ЭТК оп. 1", tools: "визуально", required: true, result: null, value: "",
  instrument_id: null, suggested_instrument_id: null, checked_by: "", checked_at: null, ...extra,
});
const vswr = { id: "m1", attempt: 1, max_vswr: 1.27, max_vswr_mhz: 11820, norm_vswr_max: 1.99, verdict: "pass" as const, verdict_name: "Годно",
  measured_at: "2026-11-27T15:44:00+03:00", inspector: "Контролёр", instrument: "СИ.002 Planar S50180" };
const card = (extra: Partial<QcItemCard> = {}, item: Partial<QcItemCard["item"]> = {}): QcItemCard => ({
  item: {
    serial_id: "s3", position: 3, serial_number: "ПЗ-0412-0003", factory_number: "FRX.831К.КБ1.3", short: ".КБ1.3", state: "waiting",
    state_name: "Ждёт ОТК", attempt: 1, version: 0, review_version: 0, reason: "", defect_number: null, defect_character: "",
    defect_description: "", decided_at: null, inspector: "", disposition: null, act_reference: "", disposed_by: "", disposed_at: null,
    task: { id: "t1", number: "ПЗ-0412", project: "831К.", item: "831К..КБ1", name: "Кабельная сборка SMA-Male to SMA-Male RG58C/U 500mm", quantity: 4 },
    etk: { item_index: "КБ1", product_name: "", revision: 3, current_revision: 3 }, handed_at: "2026-11-27T14:10:00+03:00",
    status: "В работе", can_check: true, blocked: "", state_label: "Ждёт ОТК", ...item,
  },
  checks: [
    check(1, "visual", "Внешний осмотр"),
    check(2, "dimensions", "Размеры", { suggested_instrument_id: "si10", tools: "рулетка" }),
    check(3, "marking", "Маркировка"),
    check(4, "vswr", "КСВН", { criterion: "≤ 1,99 в полосе 1–12 400 МГц", source: "по комплектующим" }),
    check(5, "passport", "Паспорт", { required: false }),
  ],
  vswr: null, measurements: [], attempts: [],
  instruments: [{ id: "si10", inventory_number: "СИ.010", name: "Рулетка", verification_due: "2027-09-01T00:00:00" }],
  defects: [{ code: "4.8.16", section: "4.8", defect: "КСВН вне нормы", criterion: "КСВН больше нормы", class: "Значительный" }],
  sto: { designation: "СТО ФРАК-001-2026", revision: "3", title: "" },
  machine: { vna: true, analyser_id: "vna", link: "?section=machines&tab=vna&otk_serial=FRX.831К.КБ1.3" },
  ...extra,
});

afterEach(() => { vi.restoreAllMocks(); });

function open(loaded: QcItemCard, canQuality = true) {
  vi.spyOn(qualityApi, "item").mockResolvedValue(loaded);
  const onChanged = vi.fn();
  render(<QcItemWindow serialId="s3" canQuality={canQuality} instruments={[]} close={() => {}} onChanged={onChanged} />);
  return onChanged;
}

it("shows the checklist with criteria, sources and the VNA machine link for the item", async () => {
  open(card());
  const dialog = await screen.findByRole("dialog", { name: "ОТК · FRX.831К.КБ1.3" });
  expect(within(dialog).getByText("Ждёт ОТК · попытка 1")).toBeInTheDocument();
  expect(within(dialog).getByText(/831К\. · КБ1 · Кабельная сборка .* · ЭТК ред\. 3 · сдано/)).toBeInTheDocument();
  expect(dialog.textContent).not.toMatch(/ПЗ-/);
  const table = within(dialog).getByRole("table", { name: "Чек-лист ОТК изделия" });
  expect(within(table).getByRole("row", { name: /КСВН.*≤ 1,99 в полосе 1–12 400 МГц.*по комплектующим/ })).toBeInTheDocument();
  expect(within(table).getByRole("link", { name: "Открыть станок" })).toHaveAttribute("href", "?section=machines&tab=vna&otk_serial=FRX.831К.КБ1.3");
  expect(within(table).getByRole("button", { name: "Снять с ВАЦ" })).toBeInTheDocument();
  expect(within(table).getByText("после «Годен»")).toBeInTheDocument();
  expect(within(table).getByLabelText("СИ для «Размеры»")).toHaveValue("si10");
  expect(within(dialog).getByRole("button", { name: "Годен" })).toBeDisabled();
});

it("records a check with the chosen instrument and the label scan, then reloads", async () => {
  const posted = vi.spyOn(qualityApi, "check").mockResolvedValue({ version: 2, attempt: 1 });
  const onChanged = open(card());
  await screen.findByRole("table", { name: "Чек-лист ОТК изделия" });
  fireEvent.change(screen.getByLabelText("Замер «Размеры»"), { target: { value: "501" } });
  fireEvent.click(screen.getByRole("button", { name: "Годно: Размеры" }));
  await waitFor(() => expect(posted).toHaveBeenCalledWith("s3", 2, { version: 0, result: "ok", value: "501", instrument_id: "si10" }));
  await waitFor(() => expect(onChanged).toHaveBeenCalled());
  const scan = screen.getByLabelText("Скан этикетки FRX.831К.КБ1.3");
  fireEvent.change(scan, { target: { value: "FRX.831K.KB1.3" } });
  fireEvent.keyDown(scan, { key: "Enter" });
  await waitFor(() => expect(posted).toHaveBeenCalledWith("s3", 3, { version: 0, result: null, value: "FRX.831K.KB1.3", instrument_id: null }));
});

it("accepts only when every required row is ok and the VSWR passed", async () => {
  const decided = vi.spyOn(qualityApi, "decide").mockResolvedValue({ state: "accepted", state_name: "Годен", defect_number: null, attempt: 1 });
  const ok = { result: "ok" as const, checked_by: "Контролёр", checked_at: "2026-11-27T15:31:00+03:00" };
  const ready = card({ vswr, checks: card().checks.map((row) => (row.kind === "vswr" || row.kind === "passport" ? row : { ...row, ...ok })) }, { version: 4, state: "open" });
  expect(acceptProblems(card())).toEqual(["«Внешний осмотр» — не проверено", "«Размеры» — не проверено", "«Маркировка» — не проверено", "КСВН не померен"]);
  expect(acceptProblems({ ...ready, vswr: { ...vswr, verdict: "border" } })).toEqual(["КСВН на границе допуска — нужен повтор"]);
  expect(vswrLine(vswr)).toBe("1,27 при 11 820 МГц · годно");
  open(ready);
  fireEvent.click(await screen.findByRole("button", { name: "Годен" }));
  await waitFor(() => expect(decided).toHaveBeenCalledWith("s3", { version: 4, decision: "accept" }));
});

it("sends an item to rework with a reason and records a reject prefilled from a failed VSWR", async () => {
  const decided = vi.spyOn(qualityApi, "decide").mockResolvedValue({ state: "rework", state_name: "На доработке", defect_number: null, attempt: 1 });
  open(card({ vswr: { ...vswr, verdict: "fail", verdict_name: "Не годно", max_vswr: 2.31, max_vswr_mhz: 9400 } }, { version: 2, state: "open" }));
  fireEvent.click(await screen.findByRole("button", { name: "Вернуть на доработку…" }));
  expect(screen.getByRole("button", { name: "Вернуть на доработку" })).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Причина доработки FRX.831К.КБ1.3"), { target: { value: "усадка ТУТ с пузырём" } });
  fireEvent.click(screen.getByRole("button", { name: "Вернуть на доработку" }));
  await waitFor(() => expect(decided).toHaveBeenCalledWith("s3", { version: 2, decision: "rework", reason: "усадка ТУТ с пузырём" }));

  fireEvent.click(await screen.findByRole("button", { name: "Брак…" }));
  const reject = await screen.findByRole("dialog", { name: "Брак · FRX.831К.КБ1.3" });
  expect(within(reject).getByRole("combobox")).toHaveValue("4.8.16");
  expect(within(reject).getByLabelText("Описание")).toHaveValue("КСВН 2,31 при 9 400 МГц > 1,99");
  fireEvent.click(within(reject).getByRole("button", { name: "Записать брак" }));
  await waitFor(() => expect(decided).toHaveBeenCalledWith("s3", {
    version: 2, decision: "reject", defect_character: "4.8.16 КСВН вне нормы", defect_description: "КСВН 2,31 при 9 400 МГц > 1,99" }));
});

it("shows why an item cannot be checked yet and offers no actions to a viewer", async () => {
  open(card({}, { can_check: false, blocked: "Изделие ещё не сдано в ОТК: сданных изделий задания нет или все уже на проверке" }));
  expect(await screen.findByText(/Изделие ещё не сдано в ОТК/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Годен" })).not.toBeInTheDocument();
  expect(screen.queryByRole("link", { name: "Открыть станок" })).not.toBeInTheDocument();
});

const overview = {
  task: { id: "t1", number: "ПЗ-0412", name: "Сборка", quantity: 4 }, norm: { status: "ok", reason: "", vswr_max: 1.99, band_mhz: [1, 12400] },
  control: { mode: "all", every: null }, required: { total: 4, measured: 0 },
  serials: [{ position: 3, serial_id: "s3", serial_number: "ПЗ-0412-0003", status: "В работе", attempts: 0, in_sample: true, latest: null }],
} as unknown as VswrTaskOverview;

it("flow mode opens the VNA capture at once for an unmeasured item", async () => {
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue(overview);
  vi.spyOn(qualityApi, "item").mockResolvedValue(card());
  render(<QcItemWindow serialId="s3" canQuality flow instruments={[]} close={() => {}} onChanged={() => {}} />);
  expect(await screen.findByRole("dialog", { name: "Замер КСВН FRX.831К.КБ1.3" })).toBeInTheDocument();
  expect(productionApi.vswrTask).toHaveBeenCalledWith("t1");
});

it("offers the measurement files and prints the passport of an accepted item", async () => {
  setRightsPrincipal({ user: { id: "u", email: "", name: "", department: "" }, roles: ["admin"], access_level: "admin", permissions: {} });
  const document = { serial_number: "FRX.831К.КБ1.3" } as unknown as Awaited<ReturnType<typeof productionApi.vswrPassport>>;
  vi.spyOn(productionApi, "vswrPassport").mockResolvedValue(document);
  const printed = vi.spyOn(passportPrint, "printCoaxPassport").mockImplementation(() => undefined);
  open(card({ measurements: [vswr] }, { state: "accepted", state_name: "Годен", can_check: false }));
  const history = await screen.findByRole("table", { name: "Замеры КСВН изделия" });
  expect(within(history).getByRole("link", { name: /Файл замера/ })).toHaveAttribute("href", productionApi.vswrFileUrl("m1"));
  fireEvent.click(screen.getByRole("button", { name: "Паспорт" }));
  await waitFor(() => expect(productionApi.vswrPassport).toHaveBeenCalledWith("t1", 3));
  await waitFor(() => expect(printed).toHaveBeenCalledWith(document));
  setRightsPrincipal(null);
});
