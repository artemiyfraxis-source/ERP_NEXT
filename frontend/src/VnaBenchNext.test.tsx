import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { productionApi, type VswrTaskOverview } from "./api";
import { VnaBench } from "./VnaBench";
import { VnaBatch } from "./VnaConsole";
import { vnaBenchApi, type VnaBenchState, type VnaBenchTarget } from "./vnaBenchApi";
import { awaitsMeasure, nextSerial, notMeasuredWord, type BenchSerial } from "./vnaNext";
import { nextSerial as oldWindowNext } from "./vnaClassic/VnaWizard";
import { nextSerial as wizardNext } from "./VnaWizard";

/* Какое изделие стенд предлагает и чьё изделие стоит на нём после позднего ответа (обход 26.12.2026). Ответы стенда подменены, прибора нет;
   данные выдуманные. */
const { queue } = vi.hoisted(() => ({ queue: { waiting_total: 2, instruments: [], generated_at: "", tasks: [] as object[] } }));
vi.mock("./vnaQueueApi", async (original) => ({ ...await original<typeof import("./vnaQueueApi")>(), loadVnaQueue: async () => queue }));

const GAP = "нужен новый замер после доработки";
const passed = { id: "m", verdict: "pass", max_vswr: 1.41 } as unknown as BenchSerial["latest"];
const failed = { id: "f", verdict: "fail", max_vswr: 1.6 } as unknown as BenchSerial["latest"];
const serial = (position: number, extra: Partial<BenchSerial> = {}): BenchSerial => ({ position, serial_id: `s${position}`, serial_number: `ПЗ-0004-000${position}`,
  factory_number: `FRX.591К.3.КБ1.${position}`, status: "В работе", attempts: 0, in_sample: true, latest: null, vswr_gap: "", ...extra });
/** КБ1 обхода: 1 измерено, 2 вернулось из доработки, 3 на стенде, 4 забраковано без замера, 5 не мерили. */
const rows = [serial(1, { latest: passed, to_measure: false }), serial(2, { vswr_gap: GAP, attempts: 1, to_measure: true }), serial(3, { to_measure: true }),
  serial(4, { status: "Брак", to_measure: false }), serial(5, { to_measure: true })];
const old = rows.map(({ to_measure: _, ...row }) => row as BenchSerial);
const overview = (serials: BenchSerial[] = rows) => ({ task: { id: "t1", number: "ПЗ-0004", name: "Сборка", quantity: serials.length, project: "591К.3", item: "КБ1" }, norm: { status: "ok", reason: "", vswr_max: 1.35, band_mhz: [1000, 3000] },
  control: { mode: "all", every: null }, required: { total: serials.length, measured: 1 }, serials }) as unknown as VswrTaskOverview;

it.each([["this server", rows], ["an old answer without `to_measure`", old]])("%s: the piece back from rework is next, the rejected one never", (_name, serials) => {
  expect(nextSerial(serials, 3)?.position).toBe(2);
  expect(nextSerial(serials, 2)?.position).toBe(3);
  expect(nextSerial(serials.filter((row) => row.position !== 2), 3)?.position).toBe(5);
  expect(nextSerial(serials.filter((row) => ![2, 5].includes(row.position)), 3)).toBeNull();
  expect(awaitsMeasure(serials[3])).toBe(false);
});

it("never measured, accepted, still at the fitter, out of the sample, failed: who waits for a measurement", () => {
  const waits = (extra: Partial<BenchSerial>) => awaitsMeasure(serial(1, extra));
  expect(waits({})).toBe(true);
  expect(waits({ status: "Принято ОТК" })).toBe(false);
  expect(waits({ status: "На доработке", vswr_gap: GAP, latest: failed })).toBe(false);   // сервер такой замер не запишет
  expect(waits({ in_sample: false })).toBe(false);
  expect(waits({ latest: failed })).toBe(true);   // негодный и неполный замер изделие не закрывает, пока ОТК не решит
  expect(waits({ latest: { ...failed, verdict: "held" } as never })).toBe(false);   // ждёт контролёра, а не замера
  expect(waits({ latest: failed, status: "Брак" })).toBe(false);
  expect(waits({ latest: passed, vswr_gap: GAP })).toBe(true);
  expect(nextSerial([], 1)).toBeNull();
  expect([notMeasuredWord(serial(1, { status: "Брак" })), notMeasuredWord(serial(1, { status: "Принято ОТК" })), notMeasuredWord(serial(1)), notMeasuredWord(serial(1, { latest: passed }))]).toEqual(["брак", "принято ОТК", "", ""]);
});

it("both windows of the bench ask the same rule", () => {
  expect(oldWindowNext).toBe(nextSerial);
  expect(wizardNext).toBe(nextSerial);
});

it("the list says «следующее» at the piece back from rework and «брак» at the rejected one; VSWR has three decimals", () => {
  render(<VnaBatch overview={overview()} error="" current={3} next={2} locked={false} onPick={vi.fn()} />);
  const line = (n: number) => screen.getByRole("button", { name: new RegExp(`КБ1\\.${n}`) });
  expect(line(1)).toHaveTextContent("1,410");
  expect(line(2)).toHaveTextContent(`следующее${GAP}`);
  expect(line(3)).toHaveTextContent("на стенде");
  expect(line(4)).toHaveTextContent("брак");
  expect(line(4)).not.toHaveTextContent(/следующее|ждёт/);
  expect(line(5)).toHaveTextContent("ждёт");
});

/* ---- окно стенда ---- */
const kb = (position: number): VnaBenchTarget => ({ kind: "assembly", task_id: "t1", task_number: "ПЗ-0004", position, serial: `FRX.591К.3.КБ1.${position}`, name: "Сборка", item: "КБ1" });
const state = (extra: object = {}, device: object = {}) => ({ device: { pc_name: "ПК", agent_online: true, vna_online: true, instrument_number: "СИ.902", instrument_id: "v", model: "Planar", serial: "1", s2vna_ready: true, warmup_min: 90,
  refusal: null, bound_agent_id: "pc", ...device }, due: [], calibration: { valid: true, calibrated_at: "2026-12-26T09:00:00+01:00", valid_until: "2099-12-26T19:00:00+01:00", reason: null, temperatures: null },
session: { id: "s1", version: 5, status: "open", state: "ready", owned: true, error: null, started_at: "2026-12-26T09:00:00+01:00", operator: "Контролёр", steps: [{ key: "calibration", status: "passed", result_text: null, refusal: null, finished_at: null }],
  command: null, items: [], checks: [], cables: [] }, ...extra }) as unknown as VnaBenchState;
const plan = { screen_name: "ОТК", band_mhz: [1000, 3000], points: 401, ifbw_hz: 1000, power_dbm: -5, traces: [], norm_vswr: 1.35, norm_source: "ЭТК", uncertainty: 0.03, connection_hint: "", refusal: null };

let measure: ReturnType<typeof vi.spyOn>;
beforeEach(() => {
  queue.tasks = [{ task_id: "t1", number: "ПЗ-0004", project: "591К.3", kb: "КБ1", name: "Сборка", state: "ok", norm_text: "≤ 1,35 до 3 ГГц", control_text: "", waiting: 2, total: 5, units_more: 0,
    units: [2, 5].map((position) => ({ serial_id: `s${position}`, position, factory_number: `FRX.591К.3.КБ1.${position}`, verdict: "none", verdict_name: "нет замера", measured_at: null })) }];
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan as never);
  vi.spyOn(vnaBenchApi, "preview").mockResolvedValue(state());
  vi.spyOn(vnaBenchApi, "targets").mockResolvedValue({ targets: [] });
  vi.spyOn(vnaBenchApi, "history").mockResolvedValue({ rows: [], truncated: false });
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] } as never);
  vi.spyOn(productionApi, "vswrTasks").mockResolvedValue({ tasks: [] });
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue(overview());
  measure = vi.spyOn(vnaBenchApi, "measure").mockResolvedValue(state());
});
afterEach(() => vi.restoreAllMocks());

const scan = async (text: string) => { fireEvent.change(await screen.findByLabelText("Скан этикетки или номер"), { target: { value: text } }); fireEvent.click(screen.getByRole("button", { name: "Найти" })); };
const onBench = () => document.querySelector(".vb-item .no dd")?.textContent;
const settle = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 30)); });

it("a late answer to an older choice from the queue does not change the item on the bench, and «Измерить» goes for the one shown", async () => {
  const answers: Record<string, () => void> = {};
  let first = true;
  vi.spyOn(productionApi, "vswrTask").mockImplementation(() => first
    ? new Promise((resolve) => { first = false; answers.old = () => resolve(overview()); }) : Promise.resolve(overview()));
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Изделия 591К.3, КБ1" }));
  fireEvent.click(screen.getByRole("button", { name: "Взять FRX.591К.3.КБ1.2" }));   // ответ задержался
  fireEvent.click(screen.getByRole("button", { name: "Взять FRX.591К.3.КБ1.5" }));
  await waitFor(() => expect(onBench()).toBe("FRX.591К.3.КБ1.5"));
  await act(async () => answers.old());
  await settle();
  expect(onBench()).toBe("FRX.591К.3.КБ1.5");
  const key = screen.getByRole("button", { name: "Измерить" });
  await waitFor(() => expect(key).toBeEnabled());
  fireEvent.click(key);
  await waitFor(() => expect(measure).toHaveBeenCalledTimes(1));
  expect(measure.mock.calls[0][2]).toMatchObject({ position: 5 });
});

it("a scan answered after another item was taken does not put the scanned one on the bench", async () => {
  let answer: (() => void) | null = null;
  vi.spyOn(vnaBenchApi, "resolve").mockImplementation(() => new Promise((resolve) => { answer = () => resolve({ candidates: [kb(3)] }); }));
  render(<VnaBench canEdit />);
  await screen.findByRole("button", { name: "Взять первое изделие 591К.3, КБ1" });
  await scan("FRX.591К.3.КБ1.3");
  fireEvent.click(screen.getByRole("button", { name: "Взять первое изделие 591К.3, КБ1" }));
  await waitFor(() => expect(onBench()).toBe("FRX.591К.3.КБ1.2"));
  await act(async () => answer!());
  await settle();
  expect(onBench()).toBe("FRX.591К.3.КБ1.2");
  expect(measure).not.toHaveBeenCalled();
});

it("two reloads in a row: the answers of the closed windows start nothing, the last one shows only its own item", async () => {
  const answers: (() => void)[] = [];
  const resolve = vi.spyOn(vnaBenchApi, "resolve").mockImplementation(() => new Promise((done) => answers.push(() => done({ candidates: [kb(3)] }))));
  const planned = vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan as never), opened = vi.spyOn(vnaBenchApi, "startSession");
  for (let reload = 0; reload < 2; reload += 1) {
    const view = render(<VnaBench canEdit otkSerial="FRX.591К.3.КБ1.3" />);
    await waitFor(() => expect(resolve).toHaveBeenCalledTimes(reload + 1));
    view.unmount();
  }
  render(<VnaBench canEdit />);
  await screen.findByRole("button", { name: "Взять первое изделие 591К.3, КБ1" });
  await act(async () => answers.forEach((answer) => answer()));
  await settle();
  expect(onBench()).toBeUndefined();
  expect(planned).not.toHaveBeenCalled();
  expect(opened).not.toHaveBeenCalled();
  expect(measure).not.toHaveBeenCalled();
});

it("a label scanned with the Russian layout is found; a number that is found as typed is not asked twice", async () => {
  const resolve = vi.spyOn(vnaBenchApi, "resolve").mockImplementation(async (text) => ({ candidates: text === "FRX.591K.3.KB1.3" || text === "ПЗ-0004-0003" ? [kb(3)] : [] }));
  render(<VnaBench canEdit />);
  await scan("АКЧю591Лю3юЛИ1ю3");
  await waitFor(() => expect(onBench()).toBe("FRX.591К.3.КБ1.3"));
  expect(resolve.mock.calls.map(([text]) => text)).toEqual(["АКЧю591Лю3юЛИ1ю3", "FRX.591K.3.KB1.3"]);
  resolve.mockClear();
  await scan("ПЗ-0004-0003");
  await waitFor(() => expect(resolve.mock.calls).toEqual([["ПЗ-0004-0003"]]));
  resolve.mockClear();
  await scan("СИ.777");
  expect(await screen.findByText(/Ничего не найдено/)).toBeInTheDocument();
  expect(resolve.mock.calls).toEqual([["СИ.777"]]);
});

it("no pair of cables on the ports: the scheme says why in the words of the server; an old answer says nothing", async () => {
  const said = "В карточке ВАЦ должно быть два тестовых кабеля — по одному на порт; сейчас их 3 (ВО.093, ВО.094, ВО.095). Лишнему поставьте «Не используется» или уберите его из карточки ВАЦ";
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: null, stand: { source: "card", ports: [], cables_problem: said } }));
  const view = render(<VnaBench canEdit />);
  expect(await screen.findByText(new RegExp("сейчас их 3 \\(ВО\\.093, ВО\\.094, ВО\\.095\\)"))).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Открыть реестр СИ" })).toHaveAttribute("href", "?section=references&tab=ob_measuring");
  view.unmount();
  read.mockResolvedValue(state({ session: null, stand: { source: "card", ports: [] } }));
  render(<VnaBench canEdit />);
  await screen.findByRole("group", { name: "Цепочка подключения" });
  expect(screen.queryByRole("link", { name: "Открыть реестр СИ" })).toBeNull();
});

it("a VNA no PC has seen yet: one line of what to do instead of steps that cannot be taken; an old answer keeps the steps", async () => {
  const refusal = { code: "station_setup", message: "ВАЦ не закреплён за этим ПК" };
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: null }, { agent_online: false, vna_online: false, bound_agent_id: null, refusal }));
  const view = render(<VnaBench canEdit />);
  const front = await screen.findByRole("region", { name: "Действие" });
  expect(await within(front).findByText(/подключите по USB к ПК с агентом ERP и запустите S2VNA/)).toBeInTheDocument();
  expect(front).not.toHaveTextContent(/закрепится за вами|не закреплён за этим ПК/);
  expect(within(front).queryByRole("list")).toBeNull();
  view.unmount();
  read.mockResolvedValue(state({ session: null }, { agent_online: false, vna_online: false, bound_agent_id: undefined, refusal }));
  render(<VnaBench canEdit />);
  expect(await within(await screen.findByRole("region", { name: "Действие" })).findByRole("list")).toBeInTheDocument();
});

it("the list calls an incomplete sweep «Неполный замер»; on an old answer — by its reason", () => {
  const short = (extra: object) => serial(1, { latest: { ...failed, max_vswr: 1.21, ...extra } as never });
  for (const extra of [{ incomplete: true }, { verdict_reason: "Конец А: файл не покрывает полосу нормы целиком" }]) {
    const view = render(<VnaBatch overview={overview([short(extra)])} error="" current={9} next={1} locked={false} onPick={vi.fn()} />);
    const line = screen.getByRole("button", { name: /КБ1\.1/ });
    expect(line).toHaveTextContent("Неполный замер");
    expect(line.querySelector(".tone-danger, [data-tone=danger]")).toBeNull();
    view.unmount();
  }
});
