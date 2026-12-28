import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { LEGACY_BORDER, QcItemPanel, QcItemWindow, acceptProblems, checkPoints, dimensionDefect, lossCriterion, lossDefectText, lossLine, measureDefects, remainingText, splitGaps, vswrDefectText, vswrLine } from "./QcItemWindow";
import { productionApi, type ProductionInstrument, type VswrTaskOverview } from "./api";
import { qualityApi, type QcItemCard, type QcItemCheck } from "./qualityApi";
import { setRightsPrincipal } from "./rights";

const check = (position: number, kind: QcItemCheck["kind"], title: string, extra: Partial<QcItemCheck> = {}): QcItemCheck => ({
  position, kind, title, criterion: `критерий ${title}`, source: "ЭТК оп. 1", tools: "визуально", required: true, result: null, value: "",
  instrument_id: null, suggested_instrument_id: null, checked_by: "", checked_at: null, ...extra,
});
const vswr = { id: "m1", attempt: 1, max_vswr: 1.27, max_vswr_mhz: 11820, norm_vswr_max: 1.99, verdict: "pass" as const, verdict_name: "Годно",
  measured_at: "2026-11-27T15:44:00+01:00", inspector: "Контролёр", instrument: "СИ.002 Planar S50180" };
const card = (extra: Partial<QcItemCard> = {}, item: Partial<QcItemCard["item"]> = {}): QcItemCard => ({
  item: {
    serial_id: "s3", position: 3, serial_number: "ПЗ-0412-0003", factory_number: "FRX.831К.КБ1.3", short: ".КБ1.3", state: "waiting",
    state_name: "Ждёт ОТК", attempt: 1, version: 0, review_version: 0, reason: "", defect_number: null, defect_character: "",
    defect_description: "", decided_at: null, inspector: "", disposition: null, act_reference: "", disposed_by: "", disposed_at: null,
    task: { id: "t1", number: "ПЗ-0412", project: "831К.", item: "831К..КБ1", name: "Кабельная сборка SMA-Male to SMA-Male RG58C/U 500mm", quantity: 4 },
    etk: { item_index: "КБ1", product_name: "", revision: 3, current_revision: 3 }, handed_at: "2026-11-27T14:10:00+01:00",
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
  defects: [{ code: "5.8.1", section: "5.8", designation: "СТО ФРАК-003-2026", defect: "КСВН вне нормы", criterion: "КСВН больше нормы", class: "Значительный" }],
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

it("shows the checklist with OTK points, the measurement strip and the VNA action of the item", async () => {
  open(card({ executor_points: ["Проверить пробные образцы: рез ровный", "Контролировать исполнителем длину через каждые 50 шт."],
    nav: { prev: { serial_id: "s2", short: ".КБ1.2" }, next: { serial_id: "s4", short: ".КБ1.4" }, index: 3, total: 4, next_waiting: { serial_id: "s4", short: ".КБ1.4" } } }));
  const dialog = await screen.findByRole("dialog", { name: "ОТК · FRX.831К.КБ1.3" });
  expect(within(dialog).getByText("Ждёт ОТК")).toBeInTheDocument();
  const facts = dialog.querySelector(".qci-facts")!;
  expect([...facts.children].map((node) => node.textContent)).toEqual(["Проект 831К.", "КБ КБ1", "Кабельная сборка SMA-Male to SMA-Male RG58C/U 500mm", "ЭТК ред. 3"]);
  expect(dialog.textContent).not.toMatch(/ПЗ-/);
  expect(within(dialog).getByText("3 из 4")).toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "Предыдущее изделие" })).toHaveTextContent("КБ1.2");
  const table = within(dialog).getByRole("table", { name: "Чек-лист ОТК изделия" });
  expect(within(table).getByRole("row", { name: /Внешний осмотр.*критерий Внешний осмотр.*Основание: ЭТК оп\. 1/ })).toBeInTheDocument();
  expect(within(table).queryByText("КСВН")).toBeNull();
  expect(within(table).getByLabelText("СИ для «Размеры»")).toHaveValue("si10");
  // КСВН и ВАЦ — полоса над таблицей, не строки: не померено → «Измерить КСВН на ВАЦ».
  expect(within(dialog).getByText("не померено")).toBeInTheDocument();
  expect(within(dialog).getByText(/норма ≤ 1,99 в полосе 1–12 400 МГц/)).toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "Измерить КСВН на ВАЦ" })).toBeInTheDocument();
  expect(within(dialog).getByRole("link", { name: "Открыть станок" })).toHaveAttribute("href", "?section=machines&tab=vna&otk_serial=FRX.831К.КБ1.3");
  // Контроль исполнителя — отдельный блок, не в таблице.
  const executor = within(dialog).getByRole("region", { name: "Контроль исполнителя в операциях" });
  expect(executor).toHaveTextContent("Проверить пробные образцы: рез ровный");
  expect(table.textContent).not.toMatch(/пробные образцы/);
  const accept = within(dialog).getByRole("button", { name: "Годно → КБ1.4" });
  expect(accept).toBeDisabled();
  expect(within(dialog).getByText("осталось: осмотр, размеры, маркировка, КСВН")).toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: "Печать паспорта" })).toBeNull();
});

it("puts one compact measurement strip right over the checklist, whose rows carry their own result buttons", async () => {
  open(card());
  const dialog = await screen.findByRole("dialog", { name: "ОТК · FRX.831К.КБ1.3" });
  const strip = dialog.querySelector(".qci-strip") as HTMLElement;
  const table = within(dialog).getByRole("table", { name: "Чек-лист ОТК изделия" });
  // Полоса одна (КСВН, затухание, ВАЦ — её клетки), сразу над чек-листом; «Годно / Не годно» — в ячейке своей строки.
  expect(strip.compareDocumentPosition(table) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(dialog.querySelectorAll(".qci-strip")).toHaveLength(1);
  expect(within(table).getByRole("button", { name: "Годно: Внешний осмотр" }).closest("tr")).toBe(within(table).getByRole("row", { name: /Внешний осмотр/ }));
  expect(table.querySelectorAll("tr.qci-row-ok, tr.qci-row-fail")).toHaveLength(0);
});

it("moves between the items of the task with the header arrows", async () => {
  vi.spyOn(qualityApi, "item").mockResolvedValue(card({ nav: { prev: { serial_id: "s2", short: ".КБ1.2" }, next: null, index: 3, total: 3, next_waiting: null } }));
  render(<QcItemWindow serialId="s3" canQuality instruments={[]} close={() => {}} onChanged={vi.fn()} />);
  fireEvent.click(await screen.findByRole("button", { name: "Предыдущее изделие" }));
  await waitFor(() => expect(qualityApi.item).toHaveBeenCalledWith("s2"));
  expect(screen.getByRole("button", { name: "Следующее изделие" })).toBeDisabled();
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
  const ok = { result: "ok" as const, checked_by: "Контролёр", checked_at: "2026-11-27T15:31:00+01:00" };
  const ready = card({ vswr, checks: card().checks.map((row) => (row.kind === "vswr" || row.kind === "passport" ? row : { ...row, ...ok })) }, { version: 4, state: "open" });
  expect(acceptProblems(card())).toEqual(["«Внешний осмотр» — не проверено", "«Размеры» — не проверено", "«Маркировка» — не проверено", "КСВН не померен"]);
  expect(acceptProblems({ ...ready, vswr: { ...vswr, verdict: "border" } })).toEqual([LEGACY_BORDER]);
  expect(LEGACY_BORDER).toBe("КСВН: старый замер «на границе» (до 04.12.2026) — нужен новый замер");
  expect(remainingText({ ...ready, vswr: { ...vswr, verdict: "border" } })).toBe("осталось: КСВН (старый замер — перемерить)");
  expect(acceptProblems({ ...ready, vswr: { ...vswr, verdict: "held" } })).toEqual(["КСВН ждёт подтверждения ОТК"]);
  expect(vswrLine(vswr)).toBe("1,27 при 11 820 МГц · годно");
  expect(remainingText(card())).toBe("осталось: осмотр, размеры, маркировка, КСВН");
  expect(remainingText(ready)).toBe("");
  open({ ...ready, vswr: { ...vswr, max_vswr: 1.6 }, loss: { verdict: "pass", verdict_name: "годно", peak_db: 1.4, peak_mhz: 5997, norm_db: 1.5, reason: "", source: "" } } as QcItemCard);
  // Как в макете: значения плиток — два знака, результат строки — решение и ниже кто/когда, у готового — «все проверки годны».
  expect(await screen.findByText("1,60")).toHaveClass("qci-value");
  expect(screen.getByText("1,40 дБ")).toBeInTheDocument();
  const visual = screen.getByRole("row", { name: /Внешний осмотр/ });
  // Решённая строка свёрнута: слово, кто и когда; «Изменить» открывает её снова — решение на нажатой кнопке, слово не повторяется.
  expect(within(visual).getByText("годно")).toBeInTheDocument();
  expect(within(visual).getByText(/^Контролёр · \d\d\.\d\d \d\d:\d\d$/)).toHaveClass("muted");
  fireEvent.click(within(visual).getByRole("button", { name: "Изменить: Внешний осмотр" }));
  const again = screen.getByRole("row", { name: /Внешний осмотр/ });
  expect(within(again).getByRole("button", { name: "Годно: Внешний осмотр", pressed: true })).toBeInTheDocument();
  expect(within(again).queryByText("годно")).toBeNull();
  expect(screen.getByText("все проверки годны")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Годно" }));
  await waitFor(() => expect(decided).toHaveBeenCalledWith("s3", { version: 4, decision: "accept" }));
});

it("after «Годно» opens the next waiting item of the task, and closes the window when none is left", async () => {
  const decided = vi.spyOn(qualityApi, "decide").mockResolvedValue({ state: "accepted", state_name: "Годен", defect_number: null, attempt: 1 });
  const ok = { result: "ok" as const, checked_by: "Контролёр", checked_at: "2026-11-27T15:31:00+01:00" };
  const checks = card().checks.map((row) => (row.kind === "vswr" || row.kind === "passport" ? row : { ...row, ...ok }));
  const next = { serial_id: "s4", short: ".КБ1.4" };
  const nav = (waiting: typeof next | null) => ({ prev: null, next, index: 3, total: 4, next_waiting: waiting });
  const item = vi.spyOn(qualityApi, "item").mockResolvedValue(card({ vswr, checks, nav: nav(next) }, { version: 4, state: "open" }));
  const close = vi.fn();
  const { unmount } = render(<QcItemWindow serialId="s3" canQuality instruments={[]} close={close} onChanged={vi.fn()} />);
  fireEvent.click(await screen.findByRole("button", { name: "Годно → КБ1.4" }));
  await waitFor(() => expect(item).toHaveBeenCalledWith("s4"));
  expect(close).not.toHaveBeenCalled();
  unmount();
  item.mockResolvedValue(card({ vswr, checks, nav: nav(null) }, { version: 4, state: "open" }));
  render(<QcItemWindow serialId="s3" canQuality instruments={[]} close={close} onChanged={vi.fn()} />);
  fireEvent.click(await screen.findByRole("button", { name: "Годно" }));
  await waitFor(() => expect(close).toHaveBeenCalled());
  expect(decided).toHaveBeenCalledTimes(2);
});

it("sends an item to rework with a reason and records a reject prefilled from a failed VSWR", async () => {
  const decided = vi.spyOn(qualityApi, "decide").mockResolvedValue({ state: "rework", state_name: "На доработке", defect_number: null, attempt: 1 });
  open(card({ vswr: { ...vswr, verdict: "fail", verdict_name: "Не годно", max_vswr: 2.31, max_vswr_mhz: 9400 } }, { version: 2, state: "open" }));
  fireEvent.click(await screen.findByRole("button", { name: "На доработку…" }));
  const rework = await screen.findByRole("dialog", { name: "На доработку · FRX.831К.КБ1.3" });
  expect(within(rework).getByText("5.8.1 КСВН вне нормы")).toBeInTheDocument();
  expect(within(rework).getByLabelText("Где дефект 1: FRX.831К.КБ1.3")).toHaveValue("КСВН 2,31 при 9 400 МГц > 1,99");
  fireEvent.click(within(rework).getByRole("button", { name: "Отправить на доработку" }));
  await waitFor(() => expect(decided).toHaveBeenCalledWith("s3", { version: 2, decision: "rework",
    defects: [{ code: "5.8.1", location: "КСВН 2,31 при 9 400 МГц > 1,99" }] }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "На доработку · FRX.831К.КБ1.3" })).not.toBeInTheDocument());

  fireEvent.click(await screen.findByRole("button", { name: "Брак…" }));
  const reject = await screen.findByRole("dialog", { name: "Брак · FRX.831К.КБ1.3" });
  expect(within(reject).getByText("5.8.1 КСВН вне нормы")).toBeInTheDocument();
  expect(within(reject).getByText(/Дефект по СТО ФРАК-003-2026/)).toBeInTheDocument();
  expect(within(reject).getByLabelText("Где дефект 1: FRX.831К.КБ1.3")).toHaveValue("КСВН 2,31 при 9 400 МГц > 1,99");
  fireEvent.click(within(reject).getByRole("button", { name: "Записать брак" }));
  await waitFor(() => expect(decided).toHaveBeenCalledWith("s3", {
    version: 2, decision: "reject", defects: [{ code: "5.8.1", location: "КСВН 2,31 при 9 400 МГц > 1,99" }] }));
});

// Обход 09.12.2026, дефект 8: «Брак…» и «На доработку…» ведут к следующему ждущему изделию, как «Годно».
it("moves to the next waiting item after «На доработку…» and «Брак…» too", async () => {
  vi.spyOn(qualityApi, "decide").mockResolvedValue({ state: "rejected", state_name: "Брак", defect_number: "Б-1", attempt: 1 });
  const nav = { prev: null, next: { serial_id: "s4", short: ".КБ1.4" }, index: 3, total: 4, next_waiting: { serial_id: "s4", short: ".КБ1.4" } };
  const failed = { ...vswr, verdict: "fail" as const, verdict_name: "Не годно", max_vswr: 2.31, max_vswr_mhz: 9400 };
  const item = vi.spyOn(qualityApi, "item").mockResolvedValue(card({ nav, vswr: failed }, { version: 2, state: "open" }));
  render(<QcItemWindow serialId="s3" canQuality instruments={[]} close={() => {}} onChanged={vi.fn()} />);
  fireEvent.click(await screen.findByRole("button", { name: "Брак…" }));
  const reject = await screen.findByRole("dialog", { name: "Брак · FRX.831К.КБ1.3" });
  fireEvent.click(within(reject).getByRole("button", { name: "Записать брак" }));
  await waitFor(() => expect(item).toHaveBeenCalledWith("s4"));
});

it("in the pane reports the recorded reject before moving on", async () => {
  vi.spyOn(qualityApi, "decide").mockResolvedValue({ state: "rework", state_name: "На доработке", defect_number: null, attempt: 1 });
  const nav = { prev: null, next: { serial_id: "s4", short: ".КБ1.4" }, index: 3, total: 4, next_waiting: { serial_id: "s4", short: ".КБ1.4" } };
  const failed = { ...vswr, verdict: "fail" as const, verdict_name: "Не годно", max_vswr: 2.31, max_vswr_mhz: 9400 };
  vi.spyOn(qualityApi, "item").mockResolvedValue(card({ nav, vswr: failed }, { version: 2, state: "open" }));
  const onDecided = vi.fn(), onNavigate = vi.fn();
  render(<QcItemPanel serialId="s3" canQuality instruments={[]} pane onChanged={vi.fn()} onNavigate={onNavigate} onDecided={onDecided} />);
  fireEvent.click(await screen.findByRole("button", { name: "На доработку…" }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "На доработку · FRX.831К.КБ1.3" })).getByRole("button", { name: "Отправить на доработку" }));
  await waitFor(() => expect(onNavigate).toHaveBeenCalledWith("s4"));
  expect(onDecided).toHaveBeenCalledWith("КБ1.3 — отправлено на доработку");
});

// Рабочее место ОТК (макет 01): решения в нижней строке, главная названа следующим изделием, «Брак…» слева и красным.
it("in the pane names the main button after the next item and keeps the decisions in one row", async () => {
  const ok = { result: "ok" as const, checked_by: "Контролёр", checked_at: "2026-11-27T15:31:00+01:00" };
  const checks = card().checks.map((row) => (row.kind === "vswr" || row.kind === "passport" ? row : { ...row, ...ok }));
  const nav = { prev: null, next: { serial_id: "s4", short: ".КБ1.4" }, index: 3, total: 8, next_waiting: { serial_id: "s6", short: ".КБ1.6" } };
  vi.spyOn(qualityApi, "item").mockResolvedValue(card({ vswr, checks, nav }, { version: 4, state: "open" }));
  const decided = vi.spyOn(qualityApi, "decide").mockResolvedValue({ state: "accepted", state_name: "Годен", defect_number: null, attempt: 1 });
  const onNavigate = vi.fn();
  render(<QcItemPanel serialId="s3" canQuality instruments={[]} pane onChanged={vi.fn()} onNavigate={onNavigate} />);
  const accept = await screen.findByRole("button", { name: "Годно → КБ1.6" });
  expect(screen.getByText("3 из 8")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Закрыть" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Предыдущее изделие" })).toBeNull();
  const foot = accept.closest(".qci-foot")!;
  expect(within(foot as HTMLElement).getAllByRole("button").map((button) => button.textContent)).toEqual(["Брак…", "На доработку…", "Годно → КБ1.6"]);
  fireEvent.click(accept);
  await waitFor(() => expect(onNavigate).toHaveBeenCalledWith("s6"));
  expect(decided).toHaveBeenCalledWith("s3", { version: 4, decision: "accept" });
});

it("in the pane takes the instrument of the previous item for the same check and reports a new pick", async () => {
  const onToolPicked = vi.fn();
  const instruments = [{ id: "si10", inventory_number: "СИ.010", name: "Рулетка", verification_due: "2027-09-01T00:00:00" },
    { id: "si11", inventory_number: "СИ.011", name: "Штангенциркуль ШЦ-150", verification_due: "2027-09-01T00:00:00" }];
  vi.spyOn(qualityApi, "item").mockResolvedValue(card({ instruments }));
  render(<QcItemPanel serialId="s3" canQuality instruments={[]} pane tools={{ dimensions: "si11" }} onToolPicked={onToolPicked} onChanged={vi.fn()} />);
  const select = await screen.findByLabelText("СИ для «Размеры»");
  expect(select).toHaveValue("si11");
  fireEvent.change(select, { target: { value: "si10" } });
  expect(onToolPicked).toHaveBeenCalledWith("dimensions", "si10");
});

// Повторный обход 10.12.2026: длину «Размеров» набирали заново у каждого изделия КБ. Ревью #1351: поле не заполняется само —
// иначе одно нажатие «Годно» записало бы изделию замер, которого у него не было. Длина прошлого изделия — кнопкой рядом.
it("in the pane offers the previous item's length as a button: the field starts empty and nothing is sent unless it is tapped", async () => {
  const posted = vi.spyOn(qualityApi, "check").mockResolvedValue({ version: 2, attempt: 1 });
  const onLengthTyped = vi.fn();
  vi.spyOn(qualityApi, "item").mockResolvedValue(card());
  render(<QcItemPanel serialId="s3" canQuality instruments={[]} pane lengths={{ "2:Размеры": "500" }} onLengthTyped={onLengthTyped} onChanged={vi.fn()} />);
  const length = await screen.findByLabelText("Замер «Размеры»");
  expect(length).toHaveValue("");
  expect(screen.getByRole("button", { name: "как у прошлого: 500 мм" })).toBeInTheDocument();
  // Без нажатия на кнопку «Годно» не несёт чужую длину: значение пустое.
  fireEvent.click(screen.getByRole("button", { name: "Годно: Размеры" }));
  await waitFor(() => expect(posted).toHaveBeenCalledWith("s3", 2, { version: 0, result: "ok", value: "", instrument_id: "si10" }));
  expect(onLengthTyped).not.toHaveBeenCalled();
  posted.mockClear();
  // Нажатие на кнопку — сознательно: длина в поле, правится; уходит взятая.
  fireEvent.click(await screen.findByRole("button", { name: "как у прошлого: 500 мм" }));
  expect(length).toHaveValue("500");
  expect(screen.queryByRole("button", { name: "как у прошлого: 500 мм" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Годно: Размеры" }));
  await waitFor(() => expect(posted).toHaveBeenCalledWith("s3", 2, { version: 0, result: "ok", value: "500", instrument_id: "si10" }));
  expect(onLengthTyped).toHaveBeenCalledWith("2:Размеры", "500");
});

it("sends a length typed over the offered one and remembers it", async () => {
  const posted = vi.spyOn(qualityApi, "check").mockResolvedValue({ version: 2, attempt: 1 });
  const onLengthTyped = vi.fn();
  vi.spyOn(qualityApi, "item").mockResolvedValue(card());
  render(<QcItemPanel serialId="s3" canQuality instruments={[]} pane lengths={{ "2:Размеры": "500" }} onLengthTyped={onLengthTyped} onChanged={vi.fn()} />);
  fireEvent.change(await screen.findByLabelText("Замер «Размеры»"), { target: { value: "502" } });
  expect(screen.queryByRole("button", { name: "как у прошлого: 500 мм" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Годно: Размеры" }));
  await waitFor(() => expect(posted).toHaveBeenCalledWith("s3", 2, { version: 0, result: "ok", value: "502", instrument_id: "si10" }));
  expect(onLengthTyped).toHaveBeenCalledWith("2:Размеры", "502");
});

it("does not carry a length over an item's own recorded value", async () => {
  vi.spyOn(qualityApi, "item").mockResolvedValue(card({ checks: card().checks.map((row) => (row.kind === "dimensions" ? { ...row, value: "498", result: "ok" as const } : row)) }));
  render(<QcItemPanel serialId="s3" canQuality instruments={[]} pane lengths={{ "2:Размеры": "500" }} onChanged={vi.fn()} />);
  // Решённая «Годно» строка рабочего места свёрнута в одну: «Изменить» открывает её с записанным значением.
  fireEvent.click(await screen.findByRole("button", { name: "Изменить: Размеры" }));
  expect(await screen.findByLabelText("Замер «Размеры»")).toHaveValue("498");
  expect(screen.queryByRole("button", { name: /как у прошлого/ })).not.toBeInTheDocument();
});

it("shows why an item cannot be checked yet and offers no actions to a viewer", async () => {
  open(card({}, { can_check: false, blocked: "Изделие ещё не сдано в ОТК: сданных изделий задания нет или все уже на проверке" }));
  expect(await screen.findByText(/Изделие ещё не сдано в ОТК/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Годно — следующее изделие" })).not.toBeInTheDocument();
  expect(screen.queryByRole("link", { name: "Открыть станок" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Измерить КСВН на ВАЦ" })).not.toBeInTheDocument();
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

it("offers the measurement files and sends the passport of an accepted item to the ОТК printer", async () => {
  setRightsPrincipal({ user: { id: "u", email: "", name: "", department: "" }, roles: ["admin"], access_level: "admin", permissions: {} });
  const queued = vi.spyOn(qualityApi, "printPassport").mockResolvedValue({ job: { id: "j1", title: "Паспорт ПС.831К.КБ1.3.pdf", pages: 2,
    printer: "Canon iR C3326", status: "pending", error: "" } });
  open(card({ measurements: [vswr] }, { state: "accepted", state_name: "Годен", can_check: false, passport_available: true, decided_at: "2026-11-27T15:50:00+01:00", inspector: "Контролёр" }));
  const history = await screen.findByRole("table", { name: "Замеры КСВН изделия" });
  expect(within(history).getByRole("link", { name: /Файл замера/ })).toHaveAttribute("href", productionApi.vswrFileUrl("m1"));
  expect(screen.getByRole("link", { name: "Открыть PDF паспорта" })).toHaveAttribute("href", productionApi.vswrPassportPdfUrl("t1", 3));
  expect(screen.getByText("двусторонняя печать")).toBeInTheDocument();
  expect(screen.getByText("Паспорт изделия")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Перемерить" })).toBeNull();
  expect(document.querySelector(".qci-tile .qci-value")).toHaveTextContent("1,27");
  expect(screen.getByText("Изделие принято 27.11 15:50 · Контролёр")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Печать паспорта" }));
  await waitFor(() => expect(queued).toHaveBeenCalledWith("t1", 3, expect.any(String)));
  expect(await screen.findByText("Паспорт отправлен на принтер «Canon iR C3326»")).toBeInTheDocument();
  setRightsPrincipal(null);
});

it("offers the passport of an accepted harness without VNA and measurements", async () => {
  setRightsPrincipal({ user: { id: "u", email: "", name: "", department: "" }, roles: ["admin"], access_level: "admin", permissions: {} });
  open(card({ checks: [check(1, "visual", "Внешний осмотр", { result: "ok" })], machine: { vna: false, analyser_id: null, link: "" } },
    { state: "accepted", state_name: "Годен", can_check: false, passport_available: true }));
  expect(await screen.findByRole("button", { name: "Печать паспорта" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Открыть PDF паспорта" })).toHaveAttribute("href", productionApi.vswrPassportPdfUrl("t1", 3));
  setRightsPrincipal(null);
});

it("offers no passport before ОТК accepted the item", async () => {
  setRightsPrincipal({ user: { id: "u", email: "", name: "", department: "" }, roles: ["admin"], access_level: "admin", permissions: {} });
  open(card({ checks: [check(1, "visual", "Внешний осмотр")], machine: { vna: false, analyser_id: null, link: "" } },
    { passport_available: false }));
  await screen.findByText("Внешний осмотр");
  expect(screen.queryByRole("button", { name: "Печать паспорта" })).not.toBeInTheDocument();
  setRightsPrincipal(null);
});

it("shows the insertion-loss tile next to the VSWR tile with the measurement's loss verdict", async () => {
  const loss = { after: 4, norm_db: 2.4, reason: "", source: "ЭТК: затухание кабеля на верхней частоте × длина + 0,1·√f дБ на разъём; СТО ФРАК-002-2026",
    peak_db: 0.62, peak_mhz: 12400, verdict: "pass" as const, verdict_name: "годно" };
  open(card({ vswr, loss }));
  const tile = (await screen.findByText(/Затухание · норма ≤ 2,4 дБ/)).closest(".qci-tile") as HTMLElement;
  expect(tile).toHaveTextContent(/0,62 дБ.*при 12\s400 МГц · годно/);
  expect(tile).toHaveAttribute("title", expect.stringContaining("0,1·√f"));
  expect(screen.getByText("1,27")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Перемерить" })).toBeInTheDocument();
  expect(lossCriterion({ ...loss, norm_db: null, reason: "нет данных: длина сборки" })).toBe("норма не задана (нет данных: длина сборки)");
  expect(lossLine({ ...loss, verdict: null })).toBe("");
});

it("a non-sample item of a sampled batch shows «Вне выборки» instead of the checklist; accepted by sample says so", async () => {
  const otk = { mode: "sample" as const, every: 50, text: "1 из 50", escalated: false, escalation_reason: "" };
  vi.spyOn(qualityApi, "item").mockResolvedValue(card({}, { otk_sample: false, otk_control: otk }));
  const { unmount } = render(<QcItemWindow serialId="s3" canQuality instruments={[]} close={() => {}} sampleOf="FRX.831К.КБ1.1" onChanged={vi.fn()} />);
  expect(await screen.findByText("Вне выборки — принимается по образцу FRX.831К.КБ1.1")).toBeInTheDocument();
  expect(screen.queryByRole("table", { name: "Чек-лист ОТК изделия" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Годно — следующее изделие" })).toBeNull();
  // «На доработку» и «Брак» остаются: они переводят партию на сплошной контроль; замера КСВН нет.
  expect(screen.getByRole("button", { name: "На доработку…" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Брак…" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Измерить КСВН на ВАЦ" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Загрузить файл замера" })).toBeNull();
  unmount();
  vi.spyOn(qualityApi, "item").mockResolvedValue(card({}, { otk_sample: false, accepted_by_sample: true, state: "accepted", state_name: "Годен", otk_control: otk }));
  render(<QcItemWindow serialId="s3" canQuality instruments={[]} close={() => {}} onChanged={vi.fn()} />);
  expect(await screen.findByText("Принято по выборке")).toBeInTheDocument();
});

it("a sample item keeps its checklist", async () => {
  open(card({}, { otk_sample: true, otk_control: { mode: "sample", every: 50, text: "1 из 50", escalated: false, escalation_reason: "" } }));
  expect(await screen.findByRole("table", { name: "Чек-лист ОТК изделия" })).toBeInTheDocument();
});

it("«Без проверки»: an item has no «Годен», but «На доработку» and «Брак» stay", async () => {
  const otk = { mode: "none" as const, every: null, text: "без проверки", escalated: false, escalation_reason: "" };
  open(card({}, { otk_sample: false, otk_control: otk }));
  expect(await screen.findByText(/Проверка не требуется/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Годно — следующее изделие" })).toBeNull();
  expect(screen.getByRole("button", { name: "На доработку…" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Брак…" })).toBeInTheDocument();
});

it("«Без проверки» with a VSWR the ETK requires and no passing measurement: the item says it needs one", async () => {
  const otk = { mode: "none" as const, every: null, text: "без проверки", escalated: false, escalation_reason: "" };
  open(card({}, { otk_sample: false, otk_control: otk, vswr_missing: true }));
  expect(await screen.findByText("Вне выборки ОТК — нужен замер КСВН")).toBeInTheDocument();
  expect(screen.getByText(/ЭТК требует замер КСВН: замерьте изделие на стенде ВАЦ/)).toBeInTheDocument();
  expect(screen.queryByText(/Проверка не требуется/)).toBeNull();
  expect(screen.queryByText(/принимается по образцу/)).toBeNull();
});

it("shows a stored criterion without repeated steps and a device value in Russian with two decimals", async () => {
  const { criterionText, resultValue } = await import("./QcItemWindow");
  expect(criterionText("Пайка под лупой; Флюса нет; Пайка под лупой")).toBe("Пайка под лупой; Флюса нет");
  expect(resultValue("1.5970")).toBe("1,60");
  expect(resultValue("1000")).toBe("1000");
  expect(resultValue("500 МОм")).toBe("500 МОм");
});

it("takes the checklist points from the server, or splits a stored criterion", () => {
  expect(checkPoints(check(1, "visual", "Внешний осмотр", { points: ["Экран без бахромы; жила цела", "Гильза не проворачивается"] })))
    .toEqual(["Экран без бахромы; жила цела", "Гильза не проворачивается"]);
  expect(checkPoints(check(1, "visual", "Внешний осмотр", { criterion: "Пайка под лупой; Флюса нет; Пайка под лупой" }))).toEqual(["Пайка под лупой", "Флюса нет"]);
});

it("shows a decided row of a read-only item as the verdict and then who and when", async () => {
  const ok = { result: "ok" as const, value: "500", checked_by: "Васильев Артемий", checked_at: "2026-12-02T17:46:00+01:00" };
  open(card({ checks: card().checks.map((row) => (row.kind === "dimensions" ? { ...row, ...ok } : row)) }, { can_check: false }));
  const row = await screen.findByRole("row", { name: /Размеры/ });
  expect(within(row).getByText("годно · 500").tagName).toBe("B");
  expect(within(row).getByText(/^Васильев Артемий · \d\d\.\d\d \d\d:\d\d$/)).toHaveClass("muted");
});

// Ревью #1261: замер до предела стенда (03.12.2026) — ОТК видит оговорку рядом с вердиктом КСВН.
it("shows «выше 18 ГГц не проверяется — предел стенда» next to the VSWR verdict", async () => {
  open(card({ vswr: { ...vswr, stand_note: "выше 18 ГГц не проверяется — предел стенда" } }, { version: 2, state: "open" }));
  expect(await screen.findByText(/годно \(выше 18 ГГц не проверяется — предел стенда\) ·/)).toBeInTheDocument();
});

// 0258, СТО ФРАК-002 п. 12.4.1: причина повторного измерения видна в таблице замеров изделия.
it("shows the re-measure reason in the item's VSWR attempts table", async () => {
  open(card({ measurements: [{ ...vswr, id: "m2", attempt: 2, remeasure_reason: "загрязнение соединителей" }, vswr] },
    { state: "accepted", state_name: "Годен", can_check: false }));
  const table = await screen.findByRole("table", { name: "Замеры КСВН изделия" });
  expect(within(table).getByText(/повторно: загрязнение соединителей/)).toBeInTheDocument();
  expect(within(table).getAllByText(/повторно:/)).toHaveLength(1);
});

// QUALITY-04: текст брака — из реальных значений замера и нормы.
it("writes the defect text from the real values: «>» only when the peak is above the norm", () => {
  const text = (...args: Parameters<typeof vswrDefectText>) => vswrDefectText(...args).replace(/[  ]/g, " ");
  expect(text({ ...vswr, max_vswr: 1.42, max_vswr_mhz: 11820, norm_vswr_max: 1.35, verdict: "fail" })).toBe("КСВН 1,42 при 11 820 МГц > 1,35");
  // 1,25 < 1,35: «>» было бы ложью — причина словами сервера, иначе — значения без сравнения.
  expect(text({ ...vswr, max_vswr: 1.25, max_vswr_mhz: 18000, norm_vswr_max: 1.35, verdict: "fail", verdict_reason: "замер не покрывает полосу нормы 1–26,5 ГГц" }))
    .toBe("КСВН 1,25 при 18 000 МГц, норма ≤ 1,35: замер не покрывает полосу нормы 1–26,5 ГГц");
  const bare = text({ ...vswr, max_vswr: 1.25, max_vswr_mhz: 18000, norm_vswr_max: 1.35, verdict: "fail", stand_note: "выше 18 ГГц не проверяется — предел стенда" });
  expect(bare).not.toContain(">");
  expect(bare).toContain("1,25");
  expect(bare).toContain("предел стенда");
});

// QUALITY-14: «Чем» — по виду проверки.
it("offers dimensional tools for «Размеры» and keeps analysers out, the rest behind «Показать все СИ»", async () => {
  const registry = [
    { id: "si10", name: "Рулетка", instrument_type: "СИ" }, { id: "vna", name: "Planar S50180", instrument_type: "ВАЦ", vna_app: "S2VNA" },
    { id: "mm", name: "Мультиметр Fluke", instrument_type: "СИ" },
  ] as ProductionInstrument[];
  const loaded = card({ instruments: [
    { id: "si10", inventory_number: "СИ.010", name: "Рулетка", verification_due: "2027-09-01T00:00:00" },
    { id: "vna", inventory_number: "СИ.002", name: "Planar S50180", verification_due: "2027-09-01T00:00:00" },
    { id: "mm", inventory_number: "СИ.020", name: "Мультиметр Fluke", verification_due: "2027-09-01T00:00:00" },
  ] });
  vi.spyOn(qualityApi, "item").mockResolvedValue(loaded);
  render(<QcItemWindow serialId="s3" canQuality instruments={registry} close={() => {}} onChanged={vi.fn()} />);
  const select = await screen.findByLabelText("СИ для «Размеры»");
  expect(within(select).getAllByRole("option").map((option) => option.textContent)).toEqual(["— выберите СИ —", expect.stringContaining("Рулетка")]);
  fireEvent.click(screen.getByRole("button", { name: "Показать все СИ (1)" }));
  const names = within(screen.getByLabelText("СИ для «Размеры»")).getAllByRole("option").map((option) => option.textContent ?? "");
  expect(names.some((text) => text.includes("Мультиметр"))).toBe(true);
  expect(names.some((text) => text.includes("Planar"))).toBe(false);   // ВАЦ — только для КСВН
});

// QUALITY-19: плитка затухания решённого изделия — из того же замера, что и КСВН.
it("shows the attenuation verdict of the same measurement on a decided item instead of a dash", async () => {
  const decided = card({
    vswr: null, measurements: [{ ...vswr, max_vswr: 1.42, verdict: "fail", verdict_name: "Брак", loss_verdict: "pass" }],
    loss: { after: 4, norm_db: 2.4, reason: "", source: "", peak_db: null, peak_mhz: null, verdict: null, verdict_name: "" },
  }, { state: "rejected", state_name: "Брак", can_check: false });
  open(decided);
  expect((await screen.findAllByText("1,42")).length).toBeGreaterThan(0);
  const tile = screen.getByText(/^Затухание · норма/).closest(".qci-tile") as HTMLElement;
  expect(within(tile).getByText("годно")).toHaveClass("tone-ok");
  expect(tile.textContent).not.toContain("—");
});

it("prints the measured VSWR with two decimals and the comma in the measurement history", async () => {
  open(card({ measurements: [{ ...vswr, max_vswr: 1.3 }] }));
  fireEvent.click(await screen.findByText("Замеры изделия: 1"));
  expect(within(screen.getByRole("table", { name: "Замеры КСВН изделия" })).getByText("1,30")).toBeInTheDocument();
});

// Реестр приборов не пришёл: замер всё равно возможен приборами задания и ВАЦ стенда, окно говорит об этом.
it("falls back to the instruments of the task and the stand analyser when the registry failed, and says so", async () => {
  vi.spyOn(qualityApi, "item").mockResolvedValue(card({ instruments: [
    { id: "si10", inventory_number: "СИ.010", name: "Рулетка", verification_due: "2027-09-01T00:00:00" },
    { id: "kit", inventory_number: "ПР.002", name: "Набор мер для ВАЦ", verification_due: null },
    { id: "vna", inventory_number: "СИ.002", name: "Planar S50180 — анализатор цепей векторный", verification_due: "2027-09-01T00:00:00" },
  ] }));
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue({
    task: { id: "t1", number: "ПЗ-0412", name: "Сборка", item: "КБ1", quantity: 4 },
    norm: { status: "ok", reason: "", vswr_max: 1.99, source: "customer", band_mhz: [1, 12400], length_m: 1 }, control: { mode: "all", every: null }, required: { measured: 0, total: 4 },
    serials: [{ position: 3, serial_id: "s3", serial_number: "ПЗ-0412-0003", status: "В работе", attempts: 0, latest: null, in_sample: true }],
  } as unknown as VswrTaskOverview);
  render(<QcItemWindow serialId="s3" canQuality instruments={[]} instrumentsError close={() => {}} onChanged={vi.fn()} />);
  fireEvent.click(await screen.findByRole("button", { name: "Загрузить файл замера" }));
  const dialog = await screen.findByRole("dialog", { name: /Замер КСВН/ });
  expect(within(dialog).getByText("Список приборов не загрузился — показаны приборы задания")).toBeInTheDocument();
  const select = within(dialog).getByLabelText("Прибор (средство измерения)");
  expect(select).toHaveValue("vna");   // ВАЦ стенда
  expect(within(select).getAllByRole("option").map((option) => option.textContent)).toEqual(["— выберите прибор —", "СИ.002 · Planar S50180"]);
  expect(within(dialog).getByText("поверка до 01.09.2027")).toBeInTheDocument();
});

it("opened from the registry, an item the registry calls shipped does not say «Ждёт ОТК»", async () => {
  vi.spyOn(qualityApi, "item").mockResolvedValue(card({}, { can_check: false, blocked: "Изделие ещё не сдано в ОТК: сданных изделий задания нет или все уже на проверке" }));
  render(<QcItemWindow serialId="s3" canQuality={false} instruments={[]} close={() => {}} onChanged={() => {}}
    regRow={{ status: "Отгружено", date: "2026-12-05", grn: "GRN.26.000001" }} />);
  const dialog = await screen.findByRole("dialog", { name: "ОТК · FRX.831К.КБ1.3" });
  expect(within(dialog).getByText(/Отгружено · 05\.12\.2026 · ГРН GRN\.26\.000001/)).toBeInTheDocument();
  expect(within(dialog).queryByText("Ждёт ОТК")).not.toBeInTheDocument();
  expect(within(dialog).queryByText(/ещё не сдано в ОТК/)).not.toBeInTheDocument();
});

it("a viewer without the ОТК right sees the recorded instrument or a dash, a read-only line with the link, and no picker or warning", async () => {
  open(card({ instruments: [{ id: "i1", inventory_number: "СИ-020", name: "Штангенциркуль", verification_due: "2027-09-01" } as QcItemCard["instruments"][number]],
    checks: [check(1, "dimensions", "Размеры", { instrument_id: "i1", result: "ok" }), check(2, "continuity", "Прозвонка")] }, { can_check: false }), false);
  const dialog = await screen.findByRole("dialog", { name: "ОТК · FRX.831К.КБ1.3" });
  expect(within(dialog).getByText(/только просмотр/)).toBeInTheDocument();
  expect(within(dialog).getByRole("link", { name: "Открыть в ОТК" })).toHaveAttribute("href", "?section=quality&item=s3");
  expect(within(dialog).queryByRole("combobox")).toBeNull();
  expect(within(dialog).queryByText(/Показать все СИ/)).toBeNull();
  expect(within(dialog).queryByText(/нужно действующее СИ/)).toBeNull();
  expect(within(dialog).getByText("СИ-020 Штангенциркуль")).toBeInTheDocument();
});

it("an accepted item whose passport has no document yet says «готов к печати», and «выпущен» only with the document time", async () => {
  setRightsPrincipal({ user: { id: "u", email: "", name: "", department: "" }, roles: ["admin"], access_level: "admin", permissions: {} });
  const accepted = { state: "accepted" as const, state_name: "Годен", can_check: false, passport_available: true, decided_at: "2026-11-27T15:50:00+01:00", inspector: "Контролёр" };
  open(card({ measurements: [vswr] }, accepted));
  expect(await screen.findByText("готов к печати")).toBeInTheDocument();
  expect(screen.queryByText(/выпущен/)).toBeNull();
  setRightsPrincipal(null);
});

it("shows «выпущен» with the document time once the passport document exists", async () => {
  setRightsPrincipal({ user: { id: "u", email: "", name: "", department: "" }, roles: ["admin"], access_level: "admin", permissions: {} });
  open(card({ measurements: [vswr] }, { state: "accepted", state_name: "Годен", can_check: false, passport_available: true,
    decided_at: "2026-11-27T15:50:00+01:00", passport_issued_at: "2026-11-27T14:10:00+01:00", passport_issued_local: "2026-11-27T16:10:00" } as Partial<QcItemCard["item"]>));
  expect(await screen.findByText("выпущен 27.11 16:10")).toBeInTheDocument();
  expect(screen.queryByText("готов к печати")).toBeNull();
  setRightsPrincipal(null);
});

it("an item the warehouse took without an ОТК decision is marked «без ОТК», not as accepted", async () => {
  vi.spyOn(qualityApi, "item").mockResolvedValue(card({}, { can_check: false }));
  render(<QcItemWindow serialId="s3" canQuality={false} instruments={[]} close={() => {}} onChanged={() => {}}
    regRow={{ status: "Сдано на ГП", date: "2026-12-05", grn: "", noQc: true }} />);
  const tag = await screen.findByText(/Сдано на ГП · 05\.12\.2026 · без ОТК/);
  expect(tag).toHaveClass("state-waiting");
  expect(tag).not.toHaveClass("state-accepted");
});

it("an item the registry calls accepted by a box is not marked «без ОТК»", async () => {
  // Принятое коробкой сервер теперь отдаёт как «Годен» (T2, 22.12), а не «Ждёт ОТК».
  vi.spyOn(qualityApi, "item").mockResolvedValue(card({}, { can_check: false, state: "accepted", state_name: "Годен", decided_at: "2026-12-04T08:00:00+01:00", inspector: "Соколова Е." }));
  render(<QcItemWindow serialId="s3" canQuality={false} instruments={[]} close={() => {}} onChanged={() => {}}
    regRow={{ status: "Сдано на ГП", date: "2026-12-05", grn: "ГРН-1042", noQc: false }} />);
  const tag = await screen.findByText(/Сдано на ГП · 05\.12\.2026 · ГРН ГРН-1042/);
  expect(screen.getByText(/Изделие принято .* · Соколова Е\./)).toBeInTheDocument();
  expect(tag).toHaveClass("state-accepted");
  expect(tag.textContent).not.toMatch(/без ОТК/);
});

it("offers «Открыть в ОТК» only to someone who sees the quality section", async () => {
  setRightsPrincipal({ user: { id: "u", email: "", name: "", department: "" }, roles: [], access_level: "user", permissions: { warehouse: "edit" } });
  open(card({}, { can_check: false }), false);
  await screen.findByText(/только просмотр/);
  expect(screen.queryByRole("link", { name: "Открыть в ОТК" })).toBeNull();
  setRightsPrincipal(null);
});

it("names the box reject as such", async () => {
  open(card({}, { can_check: false, state: "rejected_batch", state_name: "Брак — приёмка коробкой" }), false);
  expect(await screen.findByText("Брак — приёмка коробкой")).toHaveClass("state-rejected_batch");
});

it("an accepted item without the measurement the ETK requires says why there is no passport", async () => {
  open(card({}, { state: "accepted", state_name: "Годен", can_check: false, passport_available: false,
    vswr_gap: "нет годного замера КСВН" }), false);
  expect(await screen.findByText("Паспорта нет: нет годного замера КСВН")).toBeInTheDocument();
});

it("an unread ETK is said on the screen once and «Годно» is not offered as if the ETK were read", async () => {
  const text = "ЭТК задания не прочитана — паспорт не выпускается; откройте техкарту задания и проверьте её";
  open(card({}, { etk_unread: text, vswr_gap: text, passport_available: false }), true);
  expect(await screen.findByText(text)).toHaveClass("warning-inline");
  expect(screen.queryByText(/^Паспорта нет:/)).toBeNull();
  expect(screen.getByRole("button", { name: "Годно" })).toBeDisabled();
});

const witness = (over: Partial<NonNullable<QcItemCard["item"]["vswr_witness"]>> = {}) => ({ position: 3, number: "FRX.831К.КБ1.3", own: true, outcome: "fail",
  incomplete: false, other_attempt: false, passes: false, ...over });
// `vswr_gap` называет любую причину: негодный замер забракованного изделия — действующий, а не «до доработки».
it("shows the bad measurement of a rejected piece as «не годен» with the server's reason, not as one made before the rework", async () => {
  const bad = { ...vswr, max_vswr: 2.15, verdict: "fail" as const, verdict_name: "Не годно", loss_verdict: "fail" as const };
  const gap = "последний замер КСВН негоден";
  open(card({ vswr: null, measurements: [bad] }, { state: "rejected", state_name: "Брак", can_check: false, vswr_missing: true, vswr_gap: gap, vswr_witness: witness() }));
  const dialog = await screen.findByRole("dialog", { name: "ОТК · FRX.831К.КБ1.3" });
  expect(within(dialog).getByText("2,15", { selector: ".qci-value" })).toHaveClass("tone-danger");
  expect(within(dialog).getByText(/^не годно · /, { selector: ".qci-note" })).toBeInTheDocument();
  expect(within(dialog).getByText(gap.replace("последний", "Последний"))).toBeInTheDocument();
  expect(within(dialog).queryByText(/замер до доработки/)).toBeNull();
});

it("keeps the current measurement with its verdict when the server names another reason, also without the witness (old answer)", async () => {
  const gap = "последний замер КСВН ждёт подтверждения контролёра";
  open(card({ vswr }, { vswr_missing: true, vswr_gap: gap }));
  const dialog = await screen.findByRole("dialog", { name: "ОТК · FRX.831К.КБ1.3" });
  expect(within(dialog).getByText("1,27", { selector: ".qci-value" })).toHaveClass("tone-ok");
  expect(within(dialog).getByText(gap.replace("последний", "Последний"))).toBeInTheDocument();
  expect(within(dialog).queryByText(/замер до доработки/)).toBeNull();
});

// Штука сдана после доработки в коробку R (T2): решает коробка — отказ словами сервера; замер ей нужен новый, и записать его можно.
it("shows the server's reason and the measuring buttons for a piece waiting in a rework box, without its old measurement as good", async () => {
  const blocked = "Изделие сдано после доработки по браку коробки — решение принимается по коробке";
  const gap = "нужен новый замер после доработки";
  open(card({ vswr: null, measurements: [vswr] }, { state_name: "Ждёт ОТК в коробке 831К·КБ1·R", can_check: false, blocked, can_measure: true, vswr_missing: true, vswr_gap: gap,
    vswr_witness: witness({ outcome: null, other_attempt: true }) }));
  const dialog = await screen.findByRole("dialog", { name: "ОТК · FRX.831К.КБ1.3" });
  expect(within(dialog).getByText("Ждёт ОТК в коробке 831К·КБ1·R")).toBeInTheDocument();
  expect(within(dialog).getByText(blocked)).toBeInTheDocument();
  expect(within(dialog).getByText(`КСВН: ${gap}`)).toBeInTheDocument();
  // Прежние 1,27 «годно» видны, но не как годные.
  expect(within(dialog).getByText("1,27", { selector: ".qci-value" })).toHaveClass("muted");
  expect(within(dialog).getByText(/^замер до доработки — не в счёт · /)).toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "Измерить КСВН на ВАЦ" })).toBeInTheDocument();
  for (const name of [/^Годно/, /^Брак/, /^На доработку/]) expect(within(dialog).queryByRole("button", { name })).toBeNull();
});

it("offers no measuring for a piece on rework: the server would not record it", async () => {
  open(card({}, { state: "rework", state_name: "На доработке — сдать коробкой", can_check: false, can_measure: false,
    blocked: "Изделие на доработке по браку коробки — решение принимается по коробке" }));
  const dialog = await screen.findByRole("dialog", { name: "ОТК · FRX.831К.КБ1.3" });
  expect(within(dialog).getByText("Изделие на доработке по браку коробки — решение принимается по коробке")).toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: /на ВАЦ/ })).toBeNull();
});

it("groups repeated rows in the «осталось» line and warns beside a value out of tolerance without blocking", () => {
  const dims = [1, 2, 3, 4, 5].map((n) => ({ position: n, kind: "dimensions", title: `Размер: шаг ${n}`, required: true, result: n === 5 ? "ok" : null }));
  const checks = [...dims, { position: 6, kind: "marking", title: "Маркировка", required: true, result: null }, { position: 7, kind: "vswr", title: "КСВН", required: true, result: null }];
  expect(remainingText({ checks, vswr: null } as never)).toBe("осталось: 4 размера, маркировка, КСВН");
  const many = [...dims.map((check) => ({ ...check, result: null })), { position: 6, kind: "dimensions", title: "Размер: шаг 6", required: true, result: null }];
  expect(remainingText({ checks: many, vswr: null } as never)).toBe("осталось: 6 размеров");
  expect(remainingText({ checks: [dims[0]], vswr: null } as never)).toBe("осталось: размеры");
});

it("shows «вне допуска» beside a dimension value, leaves «Годно» pressable, and tolerates the field being absent", async () => {
  const base = card();
  open({ ...base, checks: base.checks.map((entry) => entry.kind === "dimensions" ? ({ ...entry, result: "ok", value: "505,6", out_of_tolerance: true } as typeof entry)
    : entry.kind === "marking" ? ({ ...entry, result: "ok", value: "" } as typeof entry) : entry) });
  const table = await screen.findByRole("table", { name: "Чек-лист ОТК изделия" });
  expect(within(table).getAllByText(/вне допуска/)).toHaveLength(1);
  expect(within(within(table).getByRole("row", { name: /Размеры/ })).getByText(/вне допуска/)).toBeInTheDocument();   // строка свёрнута — слова видны
  fireEvent.click(within(table).getByRole("button", { name: "Изменить: Размеры" }));
  expect(within(table).getAllByText(/вне допуска/)).toHaveLength(1);
  expect(within(table).getByRole("button", { name: "Годно: Размеры" })).toBeEnabled();
});

it("uses a proper plural for 11, 12 and 21 rows and a dash fallback for a kind without a form", () => {
  const rows = (count: number, kind: string) => Array.from({ length: count }, (_, index) => ({ position: index + 1, kind, title: `Размер: шаг ${index + 1}`, required: true, result: null }));
  expect(remainingText({ checks: rows(11, "dimensions"), vswr: null } as never)).toBe("осталось: 11 размеров");
  expect(remainingText({ checks: rows(12, "dimensions"), vswr: null } as never)).toBe("осталось: 12 размеров");
  expect(remainingText({ checks: rows(21, "dimensions"), vswr: null } as never)).toBe("осталось: 21 размер");
  expect(remainingText({ checks: rows(2, "vswr"), vswr: null } as never)).toBe("осталось: 2 КСВН");
  expect(remainingText({ checks: rows(2, "unknown_kind").map((entry) => ({ ...entry, title: "Герметичность" })), vswr: null } as never)).toBe("осталось: герметичность — 2");
});

it("renders an old answer (no etk_unread, passport_reason, out_of_tolerance) without «undefined»", async () => {
  open(card());
  const dialog = await screen.findByRole("dialog", { name: "ОТК · FRX.831К.КБ1.3" });
  expect(dialog.textContent).not.toMatch(/undefined|null|NaN/);
  expect(within(dialog).queryByText(/вне допуска/)).toBeNull();
});

// Ревью 22.12: шаги — «ещё N шагов», пропуски ЭТК — одной строкой, решённая «Годно» строка — одной строкой.
it("folds long steps behind «ещё N шагов», lists the gaps of the ETK once and shows nothing of them in the steps", async () => {
  expect(splitGaps(["Шаг", "Шаг три; глубина и усилие — не задано", "Шаг. критерии — не задано", "допуск — не задано"])).toEqual({
    steps: ["Шаг", "Шаг три", "Шаг", "допуск — не задано"], gaps: ["глубина и усилие", "критерии"] });
  const base = card();
  vi.spyOn(qualityApi, "item").mockResolvedValue(card({ checks: base.checks.map((row) => row.kind === "visual"
    ? { ...row, points: ["Шаг один", "Шаг два — критерий", "Шаг три; глубина — не задано", "Шаг четыре. критерии — не задано"] } : row) }));
  render(<QcItemPanel serialId="s3" canQuality instruments={[]} pane onChanged={vi.fn()} />);
  expect(await screen.findByText("Шаг один")).toBeInTheDocument();
  expect(screen.queryByText("Шаг два — критерий")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "ещё 3 шага" }));
  expect(screen.getByText("Шаг два — критерий")).toBeInTheDocument();
  expect(screen.getByText("Не задано в ЭТК: глубина; критерии")).toBeInTheDocument();
  expect(screen.getByText("Шаг три")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "свернуть" }));
  expect(screen.queryByText("Шаг два — критерий")).toBeNull();
});

it("collapses a check pressed «Годно» to one line with «Изменить», and keeps the unchecked ones with their buttons", async () => {
  const base = card();
  vi.spyOn(qualityApi, "item").mockResolvedValue(card({ checks: base.checks.map((row) => row.kind === "visual" ? { ...row, result: "ok" as const, checked_by: "Соколова Е." } : row) }));
  render(<QcItemPanel serialId="s3" canQuality instruments={[]} pane onChanged={vi.fn()} />);
  expect(await screen.findByRole("button", { name: "Изменить: Внешний осмотр" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Годно: Внешний осмотр" })).toBeNull();
  expect(screen.getByRole("button", { name: "Годно: Размеры" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Годно: Маркировка" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Изменить: Внешний осмотр" }));
  expect(screen.getByRole("button", { name: "Годно: Внешний осмотр" })).toHaveAttribute("aria-pressed", "true");
});

// КБ отгружена, решения ОТК по изделию не было: проверку не ждут, но записать задним числом можно.
const shippedItem = (props: Partial<Parameters<typeof QcItemPanel>[0]> = {}, loaded = card({ nav: { prev: null, next: null, index: 3, total: 6,
  next_waiting: { serial_id: "s4", short: ".КБ1.4" } } })) => {
  vi.spyOn(qualityApi, "item").mockResolvedValue(loaded);
  render(<QcItemPanel serialId="s3" canQuality instruments={[]} onChanged={vi.fn()} pane shippedWithoutQc {...props} />);
};

it("says «Без ОТК · отгружено» and keeps the check form closed until asked for", async () => {
  shippedItem();
  const tag = await screen.findByText("Без ОТК · отгружено");
  expect(tag).toHaveClass("qci-tag", "muted");
  expect(screen.queryByText("Ждёт ОТК")).not.toBeInTheDocument();
  expect(screen.queryByRole("table", { name: "Чек-лист ОТК изделия" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Годно/ })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Брак…" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Измерить КСВН на ВАЦ" })).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "Изделие отгружено. Записать проверку задним числом…" }));
  expect(screen.getByRole("table", { name: "Чек-лист ОТК изделия" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Брак…" })).toBeEnabled();
  expect(screen.getByRole("button", { name: "Годно: Внешний осмотр" })).toBeEnabled();
  expect(screen.getByRole("button", { name: "Измерить КСВН на ВАЦ" })).toHaveFocus();
  expect(screen.getByText("Без ОТК · отгружено")).toBeInTheDocument();
});

it("offers no backdated record to a viewer, and shows a started check as usual", async () => {
  shippedItem({ canQuality: false });
  expect(await screen.findByText("Изделие отгружено.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /задним числом/ })).not.toBeInTheDocument();
  cleanup();
  shippedItem({}, card({}, { state: "open", state_name: "Проверяется", review_version: 2, version: 2 }));
  expect(await screen.findByText("Проверяется")).toBeInTheDocument();
  expect(screen.getByRole("table", { name: "Чек-лист ОТК изделия" })).toBeInTheDocument();
  expect(screen.queryByText("Без ОТК · отгружено")).not.toBeInTheDocument();
});

const passed = () => card({ vswr, checks: card().checks.map((row) => ({ ...row, result: "ok" as const })), nav: { prev: null, next: null, index: 2, total: 6,
  next_waiting: { serial_id: "s3-shipped", short: ".КБ1.3" } } }, { serial_id: "s2", version: 4, state: "open", review_version: 4 });

it("«Годно →» goes to the piece named by the project window, not to a shipped one the server offers", async () => {
  vi.spyOn(qualityApi, "decide").mockResolvedValue({ state: "accepted", state_name: "Годен", defect_number: null, attempt: 1 });
  const onNavigate = vi.fn();
  shippedItem({ shippedWithoutQc: false, nextWaiting: { serial_id: "s5", short: ".КБ1.5" }, onNavigate }, passed());
  fireEvent.click(await screen.findByRole("button", { name: "Годно → КБ1.5" }));
  await waitFor(() => expect(onNavigate).toHaveBeenCalledWith("s5"));
  expect(onNavigate).toHaveBeenCalledTimes(1);
});

it("«Годно» stays put when every other piece is shipped", async () => {
  const decided = vi.spyOn(qualityApi, "decide").mockResolvedValue({ state: "accepted", state_name: "Годен", defect_number: null, attempt: 1 });
  const onNavigate = vi.fn();
  shippedItem({ shippedWithoutQc: false, nextWaiting: null, onNavigate }, passed());
  fireEvent.click(await screen.findByRole("button", { name: "Годно" }));
  await waitFor(() => expect(decided).toHaveBeenCalled());
  await waitFor(() => expect(qualityApi.item).toHaveBeenCalledTimes(2));
  expect(onNavigate).not.toHaveBeenCalled();
});

// ── Обход 26.12.2026, полоса F15 ──
const batchRow = (row: QcItemCheck): QcItemCheck => ({ ...row, required: false, value: "партией", result: null });
const acceptedCard = (byBatch: boolean, measurements = [{ ...vswr, max_vswr: 1.2 }]) => card({ vswr: null, measurements, checks: card().checks.map((row) =>
  row.kind === "vswr" ? { ...row, required: !byBatch, result: "ok" as const, value: "1.20" } : byBatch ? batchRow(row) : { ...row, result: "ok" as const }) },
{ state: "accepted", state_name: "Годен", can_check: false, decided_at: "2026-12-26T10:00:00+01:00" });

it.each([["one by one", false], ["by the batch", true]])("shows the VSWR of an item accepted %s in its tile", async (_name, byBatch) => {
  open(acceptedCard(byBatch));
  const dialog = await screen.findByRole("dialog", { name: "ОТК · FRX.831К.КБ1.3" });
  const tile = await waitFor(() => dialog.querySelector(".qci-strip .qci-tile") as HTMLElement);
  expect(within(tile).getByText("1,20")).toHaveClass("tone-ok");
  expect(tile).toHaveTextContent("годно · СИ.002 Planar S50180");
  expect(tile).toHaveClass("ok");
});

it("keeps the dash for an accepted item that was never measured and does not count a measurement made before the rework", async () => {
  open(acceptedCard(true, []));
  const tile = await waitFor(() => { const found = document.querySelector(".qci-strip .qci-tile"); if (!found) throw new Error("нет плитки"); return found; });
  expect(within(tile as HTMLElement).getByText("—")).toBeInTheDocument();
  cleanup();
  const old = acceptedCard(true);
  open({ ...old, item: { ...old.item, vswr_witness: { position: 3, number: "FRX.831К.КБ1.3", own: true, outcome: null, incomplete: false, other_attempt: true, passes: false } } });
  expect(await screen.findByText(/замер до доработки — не в счёт/)).toBeInTheDocument();
  expect(screen.getByText("1,20", { selector: ".qci-value" })).not.toHaveClass("tone-ok");
});

it("says «принято партией, не измерялось» for a row nobody checked by the item, and «не требуется» only for a row the ETK does not require", async () => {
  open(acceptedCard(true));
  const table = await screen.findByRole("table", { name: "Чек-лист ОТК изделия" });
  const row = within(table).getByRole("row", { name: /Размеры/ });
  expect(row).toHaveTextContent("принято партией, не измерялось");
  expect(row).not.toHaveTextContent("не требуется");
  expect(within(table).getByRole("row", { name: /Внешний осмотр/ })).toHaveTextContent("принято партией, отдельно не проверялось");
  cleanup();
  open(card({ checks: [check(1, "dimensions", "Размеры", { required: false })] }));
  expect(await screen.findByRole("row", { name: /Размеры/ })).toHaveTextContent("не требуется");
});

const failedVswr = { ...vswr, verdict: "fail" as const, verdict_name: "Не годно", max_vswr: 2.31, max_vswr_mhz: 9400 };
const failedSize = (rows = card().checks) => rows.map((row) => row.kind === "dimensions" ? { ...row, criterion: "длина 500 мм, допуск по КД", result: "fail" as const, value: "510" } : row);

it("offers a failed «Размеры» as the defect with the measured value, and next to it a failed VSWR", async () => {
  const decided = vi.spyOn(qualityApi, "decide").mockResolvedValue({ state: "rejected", state_name: "Брак", defect_number: "Б-1", attempt: 1 });
  vi.spyOn(qualityApi, "defectCatalogue").mockRejectedValue(new Error("offline"));
  open(card({ checks: failedSize(), vswr: failedVswr }, { version: 2, state: "open" }));
  fireEvent.click(await screen.findByRole("button", { name: "Брак…" }));
  const reject = await screen.findByRole("dialog", { name: "Брак · FRX.831К.КБ1.3" });
  expect(within(reject).getByLabelText("Где дефект 2: FRX.831К.КБ1.3")).toHaveValue("510 мм; требование: длина 500 мм, допуск по КД");
  fireEvent.click(within(reject).getByRole("button", { name: "Записать брак" }));
  await waitFor(() => expect(decided).toHaveBeenCalledWith("s3", { version: 2, decision: "reject", defects: [
    { code: "5.8.1", location: expect.stringMatching(/^КСВН 2,31 при .* > 1,99$/) },
    { code: null, name: "Размеры — не годно", location: "510 мм; требование: длина 500 мм, допуск по КД" }] }));
});

it("takes an STO code for a size only when the kind of size is named and the plan has the code", () => {
  const plan = ["4.1.1", "4.3.14"].map((code) => ({ code, section: "4", defect: code, criterion: "", class: "Критический" }));
  const size = (title: string, criterion: string) => ({ title, criterion, value: "510" });
  expect(dimensionDefect(size("Размеры", "длина 500 мм"), plan).code).toBe("4.1.1");
  expect(dimensionDefect(size("Размеры", "длина 500 мм"), []).code).toBeNull();
  expect(dimensionDefect(size("Размер: высота обжима", "1,14 - 1,24 мм"), plan).code).toBe("4.3.14");
  expect(dimensionDefect(size("Размеры", "длина 500 мм; высота обжима 1,2 мм"), plan).code).toBeNull();
  expect(dimensionDefect(size("Размеры", "длина зачистки 6 мм"), plan).code).toBeNull();
  // Значение не набрано — выдумывать его нечем: остаётся требование.
  expect(dimensionDefect({ title: "Размеры", criterion: "длина 500 мм", value: "" }, plan).description).toBe("требование: длина 500 мм");
});

const rejected = (extra: Partial<QcItemCard["item"]> = {}) => card({}, { state: "rejected", state_name: "Брак — решение", can_check: false, review_version: 5, defect_number: "Б-000009-1",
  defect_character: "5.8.1 КСВН вне нормы", defect_description: "разъём А, непропай", defects: [{ code: "5.8.1", name: "КСВН вне нормы", class: "Критический", location: "разъём А, непропай" }], ...extra });

it("shows the number, the defect and «Решение по браку…» of a rejected item and records the decision", async () => {
  vi.spyOn(qualityApi, "item").mockResolvedValue(rejected());
  const dispose = vi.spyOn(qualityApi, "dispose").mockResolvedValue({ disposition: "Списание", box_id: null });
  const onDecided = vi.fn(), onNavigate = vi.fn();
  render(<QcItemPanel serialId="s3" canQuality instruments={[]} pane onChanged={vi.fn()} onDecided={onDecided} onNavigate={onNavigate} />);
  expect(await screen.findByLabelText("Брак изделия")).toHaveTextContent("Б-000009-1 5.8.1 КСВН вне нормы — разъём А, непропай");
  const button = screen.getByRole("button", { name: "Решение по браку…" });
  expect(button.closest(".qci-foot")).not.toBeNull();
  fireEvent.click(button);
  const window = await screen.findByRole("dialog", { name: "Решение по браку Б-000009-1" });
  fireEvent.click(within(window).getByRole("radio", { name: /Списание/ }));
  fireEvent.change(within(window).getByLabelText("Акт для Б-000009-1"), { target: { value: "акт 7" } });
  fireEvent.click(within(window).getByRole("button", { name: "Принять решение" }));
  await waitFor(() => expect(dispose).toHaveBeenCalledWith("s3", 5, "Списание", "акт 7"));
  await waitFor(() => expect(onDecided).toHaveBeenCalledWith("КБ1.3 — решение по Б-000009-1 записано: Списание"));
  expect(onNavigate).toHaveBeenCalledWith("s3");   // окно проекта ставит фокус на строку решённого изделия
  expect(screen.queryByRole("dialog", { name: /Решение по браку/ })).not.toBeInTheDocument();
});

it("keeps the decision window with the refusal when the server refuses", async () => {
  vi.spyOn(qualityApi, "item").mockResolvedValue(rejected());
  vi.spyOn(qualityApi, "dispose").mockRejectedValue(new Error("Решение уже принято"));
  const onDecided = vi.fn();
  render(<QcItemPanel serialId="s3" canQuality instruments={[]} pane onChanged={vi.fn()} onDecided={onDecided} />);
  fireEvent.click(await screen.findByRole("button", { name: "Решение по браку…" }));
  const window = await screen.findByRole("dialog", { name: "Решение по браку Б-000009-1" });
  fireEvent.click(within(window).getByRole("radio", { name: /Списание/ }));
  fireEvent.change(within(window).getByLabelText("Акт для Б-000009-1"), { target: { value: "акт 7" } });
  fireEvent.click(within(window).getByRole("button", { name: "Принять решение" }));
  expect(await within(window).findByRole("alert")).toHaveTextContent("Решение уже принято");
  expect(onDecided).not.toHaveBeenCalled();
});

it("shows an old reject by its character and description, and only names the pending decision without the right", async () => {
  setRightsPrincipal({ user: { id: "u", email: "", name: "", department: "" }, roles: [], access_level: "user", permissions: { quality: "edit" } });
  try {
    open(rejected({ defects: undefined, defect_character: "4.8.16 КСВН вне нормы", defect_description: "КСВН 2,31" }));
    expect(await screen.findByLabelText("Брак изделия")).toHaveTextContent("Б-000009-1 4.8.16 КСВН вне нормы — КСВН 2,31");
    expect(screen.queryByRole("button", { name: "Решение по браку…" })).not.toBeInTheDocument();
    expect(screen.getByText("Ждёт решения по браку")).toBeInTheDocument();
  } finally { setRightsPrincipal(null); }
});

it("sends a label scanned in the Russian layout as the scanner printed it, and leaves a label without a factory number as typed", async () => {
  const posted = vi.spyOn(qualityApi, "check").mockResolvedValue({ version: 2, attempt: 1 });
  open(card());
  const scan = await screen.findByLabelText("Скан этикетки FRX.831К.КБ1.3");
  fireEvent.change(scan, { target: { value: "АКЧю831ЛюЛИ1ю3" } });
  fireEvent.keyDown(scan, { key: "Enter" });
  await waitFor(() => expect(posted).toHaveBeenCalledWith("s3", 3, { version: 0, result: null, value: "FRX.831K.KB1.3", instrument_id: null }));
  cleanup();
  open(card({}, { factory_number: null }));
  const old = await screen.findByLabelText("Скан этикетки № 3");
  fireEvent.change(old, { target: { value: "ПЗ-0412-0003" } });
  fireEvent.keyDown(old, { key: "Enter" });
  await waitFor(() => expect(posted).toHaveBeenLastCalledWith("s3", 3, { version: 0, result: null, value: "ПЗ-0412-0003", instrument_id: null }));
});

it("keeps the number and the decision of a former reject: «как есть» and an item handed in after the rework", async () => {
  open(rejected({ state: "accepted", state_name: "Годен", disposition: "Использовать как есть", act_reference: "акт 7" }));
  const line = await screen.findByLabelText("Брак изделия");
  expect(line).toHaveTextContent("Б-000009-1 5.8.1 КСВН вне нормы — разъём А, непропай");
  expect(line).toHaveTextContent("решение: Использовать как есть · акт 7");
  expect(line).not.toHaveClass("bad");
  expect(screen.queryByRole("button", { name: "Решение по браку…" })).not.toBeInTheDocument();
  cleanup();
  open(rejected({ state: "waiting", state_name: "Ждёт ОТК", can_check: true, disposition: "Доработка" }));
  expect(await screen.findByLabelText("Брак изделия")).toHaveTextContent("До доработки: Б-000009-1");
});

// Проверка #1716: код — по виду проверки из плана изделия; одно затухание — не «КСВН вне нормы».
const PLAN = [{ code: "5.8.2", section: "5.8", defect: "Затухание сборки выше нормы", criterion: "", class: "Критический" },
  { code: "5.8.1", section: "5.8", defect: "КСВН вне нормы", criterion: "", class: "Критический" }];
const lossOf = (verdict: "pass" | "fail") => ({ after: 4, norm_db: 1.5, reason: "", source: "", peak_db: 1.9, peak_mhz: 5997, verdict, verdict_name: "" });
const plain = (rows: ReturnType<typeof measureDefects>) => rows.map((row) => ({ code: row.code, description: row.description.replace(/\s/g, " ") }));
const VSWR_ROW = { code: "5.8.1", description: "КСВН 2,31 при 9 400 МГц > 1,99" };
const LOSS_ROW = { code: "5.8.2", description: "Затухание 1,9 дБ при 5 997 МГц > 1,5 дБ" };

it("offers the defect of the check that failed: VSWR, attenuation, or both", () => {
  const low = { ...failedVswr, max_vswr: 1.2 };
  expect(plain(measureDefects({ ...failedVswr, loss_verdict: "pass" }, lossOf("pass"), PLAN))).toEqual([VSWR_ROW]);
  expect(plain(measureDefects({ ...low, loss_verdict: "fail" }, lossOf("fail"), PLAN))).toEqual([LOSS_ROW]);
  expect(plain(measureDefects({ ...failedVswr, loss_verdict: "fail" }, lossOf("fail"), PLAN))).toEqual([VSWR_ROW, LOSS_ROW]);
  // КСВН выше нормы, но в пределах погрешности ВАЦ — годен: не прошло только затухание.
  expect(plain(measureDefects({ ...failedVswr, max_vswr: 2, loss_verdict: "fail", verdict_reason: "КСВН 2 при норме 1,99, погрешность ВАЦ ±0,02" }, lossOf("fail"), PLAN))).toEqual([LOSS_ROW]);
  expect(measureDefects({ ...failedVswr, verdict: "pass" }, lossOf("pass"), PLAN)).toEqual([]);
  expect(measureDefects(null, null, PLAN)).toEqual([]);
});

it("offers attenuation without a code when the plan has none, and reads an old answer without `loss_verdict`", () => {
  expect(measureDefects({ ...failedVswr, max_vswr: 1.2 }, lossOf("fail"), [PLAN[1]])).toEqual([{ code: null, name: "Затухание сборки выше нормы", description: lossDefectText(lossOf("fail")) }]);
  expect(plain(measureDefects(failedVswr, null, PLAN))).toEqual([VSWR_ROW]);
  expect(lossDefectText(null)).toBe("затухание выше нормы");
});

it("puts an attenuation-only failure into the reject window under its own name", async () => {
  vi.spyOn(qualityApi, "defectCatalogue").mockRejectedValue(new Error("offline"));
  open(card({ vswr: { ...failedVswr, max_vswr: 1.2, loss_verdict: "fail" }, loss: lossOf("fail"), defects: PLAN }, { version: 2, state: "open" }));
  fireEvent.click(await screen.findByRole("button", { name: "Брак…" }));
  const reject = await screen.findByRole("dialog", { name: "Брак · FRX.831К.КБ1.3" });
  const rows = within(within(reject).getByRole("list")).getAllByRole("listitem");
  expect(rows).toHaveLength(1);
  expect(rows[0]).toHaveTextContent("5.8.2 Затухание сборки выше нормы");
});

/* Одно окно изделия (27.12.2026): доска, карточка задания, ссылка и реестр открывают `QcItemWindow`, окно проекта держит то же
   изделие правой частью. Содержимое одно; отличается рамка: у окна — «×», стрелки и строка «чьё изделие». */
const verdictItem = { state: "rejected" as const, state_name: "Брак — решение", can_check: false, review_version: 5, defect_number: "Б-000009-1", inspector: "Лебедева О.", decided_at: "2026-12-26T20:54:00+01:00",
  defects: [{ code: "5.8.1", name: "КСВН вне нормы", class: "Критический", location: "разъём А" }, { code: null, name: "Царапина", class: null, location: "гайка" }] };
const nav3 = { prev: { serial_id: "s2", short: ".КБ1.2" }, next: { serial_id: "s4", short: ".КБ1.4" }, index: 3, total: 4, next_waiting: { serial_id: "s4", short: ".КБ1.4" } };

it("shows the same item in the window and in the pane: verdict, measurement, checklist and one action row; only the frame differs", async () => {
  const content = () => ["qci-why", "qci-strip", "qci-checks", "qci-foot"].map((name) => document.querySelector(`.${name}`)!.outerHTML);
  vi.spyOn(qualityApi, "item").mockImplementation(async () => card({ nav: nav3 }, verdictItem));
  const first = render(<QcItemWindow serialId="s3" canQuality instruments={[]} close={vi.fn()} onChanged={vi.fn()} />);
  await screen.findByRole("button", { name: "Решение по браку…" });
  const inWindow = content();
  expect(screen.getByRole("button", { name: "Закрыть" })).toBeInTheDocument();
  expect(document.querySelector(".qci-facts")).not.toBeNull();
  first.unmount();
  render(<QcItemPanel pane serialId="s3" canQuality instruments={[]} onChanged={vi.fn()} />);
  await screen.findByRole("button", { name: "Решение по браку…" });
  expect(content()).toEqual(inWindow);
  expect(screen.queryByRole("button", { name: "Закрыть" })).toBeNull();
  expect(document.querySelector(".qci-facts")).toBeNull();
});

it("says first why the item is bad: number, every defect with its place, class, who and when", async () => {
  open(card({}, verdictItem));
  const why = await screen.findByLabelText("Брак изделия");
  expect(why).toHaveTextContent("Б-000009-1 5.8.1 КСВН вне нормы — разъём А; Царапина — гайка");
  expect(why).toHaveTextContent("критический · Лебедева О. · 26.12 20:54");
  expect(why).toHaveClass("bad");
  expect(why.compareDocumentPosition(document.querySelector(".qci-strip")!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  cleanup();
  // На доработке без номера брака: замечание и кто отправил — здесь же, не «списано» и не «принято».
  open(card({}, { state: "rework", state_name: "На доработке", can_check: false, reason: "Переделать разъём", inspector: "Лебедева О.", decided_at: "2026-12-26T20:54:00+01:00" }));
  const rework = await screen.findByLabelText("Брак изделия");
  expect(rework).toHaveTextContent("Переделать разъём");
  expect(rework).toHaveClass("rework");
  expect(screen.getByRole("dialog")).not.toHaveTextContent(/списан|принято/i);
  cleanup();
  open(card());
  await screen.findByRole("table", { name: "Чек-лист ОТК изделия" });
  expect(screen.queryByLabelText("Брак изделия")).toBeNull();
});

it("tells the item back from rework what was wrong before, also on an old answer without the last attempt", async () => {
  const before = { defects: [{ code: null, name: "Маркировка не читается", class: null, location: "конец А" }], reason: "", defect_number: null, defect_character: "", defect_description: "",
    inspector: "Лебедева О.", decided_at: "2026-12-26T16:20:00+01:00", disposition: null, act_reference: "", disposed_by: "", disposed_at: null };
  open(card({}, { state: "open", state_name: "Проверяется", attempt: 2, defects: [], before_rework: before }));
  const why = await screen.findByLabelText("Брак изделия");
  expect(why).toHaveTextContent("До доработки: Маркировка не читается — конец А");
  expect(why).toHaveTextContent("Лебедева О. · 26.12 16:20");
  expect(why).not.toHaveClass("bad");
  cleanup();
  open(card({}, { state: "open", state_name: "Проверяется", attempt: 2, defects: [] }));
  await screen.findByRole("table", { name: "Чек-лист ОТК изделия" });
  expect(screen.queryByLabelText("Брак изделия")).toBeNull();
});

it("names whose item it is and leads to its project with this item; the deadline comes from the board", async () => {
  vi.spyOn(qualityApi, "item").mockResolvedValue(card());
  const onOpenProject = vi.fn();
  render(<QcItemWindow serialId="s3" canQuality instruments={[]} close={vi.fn()} onChanged={vi.fn()} deadlineOf={() => "2027-01-07"} onOpenProject={onOpenProject} />);
  const link = await screen.findByRole("button", { name: "831К." });
  expect(document.querySelector(".qci-facts")).toHaveTextContent("Срок отгрузки 07.01");
  fireEvent.click(link);
  expect(onOpenProject).toHaveBeenCalledExactlyOnceWith("831К.", "t1", "s3");
});

it("after a reject the window shows the next item and says what was recorded, until the next move; the focus leaves the old button", async () => {
  vi.spyOn(qualityApi, "item").mockImplementation(async (id) => card({ nav: nav3 }, { serial_id: id, short: id === "s3" ? ".КБ1.3" : ".КБ1.4", factory_number: `FRX.831К.${id === "s3" ? "КБ1.3" : "КБ1.4"}` }));
  vi.spyOn(qualityApi, "defectCatalogue").mockResolvedValue({ defects: [{ code: "5.8.1", name: "КСВН вне нормы", class: "Значительный", action: "", decision: "reject", quick: true }] });
  vi.spyOn(qualityApi, "decide").mockResolvedValue({ state: "rejected", state_name: "Брак", defect_number: "Б-1", attempt: 1 });
  render(<QcItemWindow serialId="s3" canQuality instruments={[]} close={vi.fn()} onChanged={vi.fn()} />);
  fireEvent.click(await screen.findByRole("button", { name: "Брак…" }));
  const reject = await screen.findByRole("dialog", { name: "Брак · FRX.831К.КБ1.3" });
  fireEvent.click(await within(reject).findByRole("button", { name: /КСВН вне нормы/ }));
  fireEvent.change(within(reject).getByPlaceholderText("где и что именно"), { target: { value: "разъём А" } });
  fireEvent.click(within(reject).getByRole("button", { name: "Записать брак" }));
  const next = await screen.findByRole("dialog", { name: "ОТК · FRX.831К.КБ1.4" });
  expect(within(next).getByText("КБ1.3 — брак записан")).toHaveClass("success-banner");
  expect(document.activeElement?.tagName).not.toBe("BUTTON");
  fireEvent.click(within(next).getByRole("button", { name: "Следующее изделие" }));
  await waitFor(() => expect(screen.queryByText("КБ1.3 — брак записан")).toBeNull());
});

// Поздний ответ: окно закрыли, пока решение писалось, — оно записано, но ничего не закрывает и никуда не ведёт.
it("a late answer of a decision neither closes nor navigates once the window is gone; the board still rereads", async () => {
  const ok = { result: "ok" as const, checked_by: "Контролёр", checked_at: "2026-11-27T15:31:00+01:00" };
  const checks = card().checks.map((row) => (row.kind === "vswr" || row.kind === "passport" ? row : { ...row, ...ok }));
  for (const nav of [nav3, { ...nav3, next_waiting: null }]) {
    vi.spyOn(qualityApi, "item").mockResolvedValue(card({ vswr, checks, nav }, { version: 4, state: "open" }));
    let answer: (value: Awaited<ReturnType<typeof qualityApi.decide>>) => void = () => undefined;
    vi.spyOn(qualityApi, "decide").mockReturnValue(new Promise((resolve) => { answer = resolve; }));
    const close = vi.fn(), onSerial = vi.fn(), onChanged = vi.fn();
    const { unmount } = render(<QcItemWindow serialId="s3" canQuality instruments={[]} close={close} onSerial={onSerial} onChanged={onChanged} />);
    fireEvent.click(await screen.findByRole("button", { name: /^Годно( →|$)/ }));
    unmount();
    answer({ state: "accepted", state_name: "Годен", defect_number: null, attempt: 1 });
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(close).not.toHaveBeenCalled();
    expect(onSerial).not.toHaveBeenCalled();
  }
});

it("does not call the reason of an acceptance a reject: it stands by «Изделие принято», the block only with a defect or a reject number", async () => {
  const accepted = { state: "accepted" as const, state_name: "Годен", can_check: false, reason: "принято партией 3 шт", inspector: "Лебедева О.", decided_at: "2026-12-26T20:54:00+01:00" };
  open(card({}, accepted));
  expect(await screen.findByText(/^Изделие принято/)).toHaveTextContent("Изделие принято 26.12 20:54 · Лебедева О. · принято партией 3 шт");
  expect(screen.queryByLabelText("Брак изделия")).toBeNull();
  cleanup();
  open(card({}, { ...accepted, reason: "", defect_number: "Б-7", defects: [{ code: null, name: "Царапина", class: null, location: "гайка" }], disposition: "Использовать как есть", act_reference: "акт 3" }));
  expect(await screen.findByLabelText("Брак изделия")).toHaveTextContent("Б-7 Царапина — гайка");
});

// Владелец 28.12.2026 («и так и так»): «Размеры» — числом или отметкой «Годно» с прибором; число в допуске судит сервер.
it("sends a typed length by Enter for the server to judge, and nothing for a scanned number or an unchanged record", async () => {
  const posted = vi.spyOn(qualityApi, "check").mockResolvedValue({ version: 2, attempt: 1 });
  const noTool = (extra: Partial<QcItemCheck> = {}) => card({ checks: card().checks.map((row) => (row.kind === "dimensions" ? { ...row, suggested_instrument_id: null, ...extra } : row)) });
  open(noTool());
  const length = await screen.findByLabelText("Замер «Размеры»");
  expect(screen.getByText("впишите размер или выберите СИ")).toBeInTheDocument();
  expect(screen.queryByText(/нужно действующее СИ/)).not.toBeInTheDocument();
  fireEvent.change(length, { target: { value: "FRX.831К.КБ1.3" } });
  fireEvent.keyDown(length, { key: "Enter" });
  expect(posted).not.toHaveBeenCalled();
  fireEvent.change(length, { target: { value: "499,5" } });
  expect(screen.queryByText("впишите размер или выберите СИ")).not.toBeInTheDocument();
  vi.mocked(qualityApi.item).mockResolvedValue(noTool({ value: "499,5", result: null }));
  fireEvent.keyDown(length, { key: "Enter" });
  await waitFor(() => expect(posted).toHaveBeenCalledWith("s3", 2, { version: 0, result: null, value: "499,5", instrument_id: null }));
  // Число вне допуска (или допуск не прочитан) — записано, но решения нет: окно так и говорит.
  expect(await screen.findByText("размер записан — отметьте «Годно» или «Не годно»")).toBeInTheDocument();
});

it("marks «Размеры» good with the instrument and no number, as before", async () => {
  const posted = vi.spyOn(qualityApi, "check").mockResolvedValue({ version: 2, attempt: 1 });
  open(card());
  fireEvent.click(await screen.findByRole("button", { name: "Годно: Размеры" }));
  await waitFor(() => expect(posted).toHaveBeenCalledWith("s3", 2, { version: 0, result: "ok", value: "", instrument_id: "si10" }));
});
