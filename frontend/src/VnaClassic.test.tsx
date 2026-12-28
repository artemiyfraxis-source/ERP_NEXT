// @ts-ignore — типы node в проекте не подключены, исходники читаются напрямую из src
import { readdirSync, readFileSync, statSync } from "node:fs";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AnalyserCard } from "./AnalyserCard";
import { chosenVnaWindow, keepVnaWindow, rescanAsked } from "./vnaWindowChoice";

/* Путь назад, пока новое окно стенда не проверено на приборе: старое — рядом, на том же сеансе и калибровке. Данные выдуманные. */
declare const process: { cwd(): string };
const SRC = `${process.cwd()}/src`;
const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
const link = (reversed: boolean | null) => ({ instrument_id: "a7", number: "ВО.977", name: "Переход", text: "3,5 мм розетка – 3,5 мм розетка", article: "", serial_number: null, grn: "", reversed, turnable: true, source: "picked",
  set_at: null, confirmed: true, carried_over: false, status: null, f_max_ghz: null, resource_used: null, resource_limit: null, control_due: null, problem: null });
/** Изделие СИ, замер которого — последний в сеансе. */
const target = (number: string) => ({ kind: "instrument", instrument_id: number, number, name: "Переход", serial_number: null });
const item = (number: string) => ({ id: `i-${number}`, version: 1, target: target(number), plan: { ...PLAN }, connections_total: 1, connections: [{ no: 1, status: "passed", max_vswr: 1.1, max_mhz: 900, measured_at: "2026-12-22T09:30:00+01:00" }],
  trace: [], verdict: { code: "pass", worst_vswr: 1.1, worst_mhz: 900, norm_vswr: 1.35, uncertainty: 0.02, reason: null, final: true }, refusal: null, recorded_at: "2026-12-22T09:31:00+01:00", recorded_to: "карточка", label_instrument_id: null });
const PLAN = { screen_name: "ОТК — переход", band_mhz: [1, 6000], points: 1601, ifbw_hz: 1000, power_dbm: 0, traces: [], norm_vswr: 1.35, norm_source: "", uncertainty: 0.02, connection_hint: "", refusal: null, adapters: [] };
interface Given { links?: object[]; stored?: boolean; items?: object[]; broken?: boolean; closed?: boolean; instruments?: object[]; resolve?: () => Promise<unknown>; plan?: () => Promise<unknown> }
const bench = ({ links = [], stored = links.length > 0, items = [], broken = false, closed = false }: Given = {}): object => broken ? { ...bench(), device: null } : closed ? { ...bench(), session: null } : ({
  device: { pc_name: "ОТК-ВАЦ", agent_online: true, vna_online: true, agent_version: "2.14.0", instrument_number: "ВО.902", instrument_id: "vna", model: "Planar S50180", serial: "1", s2vna_ready: true, warmup_min: 60,
    temperatures: null, acm: null, refusal: null, read_at: null },
  calibration: { valid: true, calibrated_at: "2026-12-22T09:00:00+01:00", valid_until: "2099-12-22T19:00:00+01:00", reason: null, temperatures: null }, due: [], restore_fence: null,
  session: { id: "s1", version: 5, status: "open", state: "ready", owned: true, error: null, started_at: "2026-12-22T09:00:00+01:00", operator: "Контролёр", steps: [{ key: "calibration", status: "passed", result_text: null, refusal: null,
    finished_at: null }], command: null, items, checks: [], cables: [] },
  stand: { source: "session", ...(stored ? { stored } : {}), ports: [], links: [{ port: 1, links, unused: null }, { port: 2, links: [], unused: null }] } });
const NOTE = "Старое окно стенда — временно, до проверки нового на приборе · Новое окно";
const ADHOC = { connectors: [{ article: "SMA-C316P", name: "Вилка SMA", series: "SMA", gender: "вилка", angle: "прямой", mount: "на кабель", maker: "RUICHI", wires: ["RG-316"], cable_types: ["RG-316"], generic: false, vswr_text: "1,35", vswr: 1.35,
  max_ghz: 6 }], cables: ["RG-316"], maker_cables: [], cable_types: [{ type: "RG-316", generic: "RG-316", cards: [] }] };
const serial = (position: number) => ({ position, serial_id: `s${position}`, serial_number: `ПЗ-1-${position}`, factory_number: `FRX.990К.КБ2.${position}`, status: "В работе", attempts: 0, in_sample: true, latest: null });
const TASK = { task: { id: "t1", number: "ПЗ-1", name: "Сборка", quantity: 3, project: "990К", item: "КБ2" }, etk: null, norm: { status: "ok", reason: "", vswr_max: 1.35, band_mhz: [1, 6000], length_m: 0.3, cable: "RG316", ends: [], loss: null },
  control: { mode: "all", every: null }, required: { total: 3, measured: 0 }, serials: [serial(1), serial(2), serial(3)] };
const kb = { kind: "assembly", task_id: "t1", task_number: "ПЗ-1", position: 1, serial: "FRX.990К.КБ2.1", name: "Сборка", item: "КБ2", operation_id: "op" };
let calls: string[];
function serve(given: Given = {}) {
  calls = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    calls.push(`${init?.method ?? "GET"} ${url}`);
    if (url === "/api/production/vna-bench/state") return json(bench(given));
    if (url === "/api/production/vna-bench/resolve") return json(await (given.resolve?.() ?? { candidates: [target("ВО.950")] }));
    if (url.endsWith("/plan")) return json(await (given.plan?.() ?? PLAN));
    if (url.endsWith("/adhoc/choices")) return json(ADHOC);
    if (url.endsWith("/adhoc/norm")) return json({ status: "ok", reason: "", vswrMax: 1.85, bandMhz: [1, 6000], s21Db: 0.3, lengthM: 0.15, cable: { name: "RG-316", lossDbM: 2 }, ends: [] });
    if (url === "/api/production/instruments" && given.instruments) return json({ instruments: given.instruments });
    if (url.startsWith("/api/production/vswr/tasks/")) return json(TASK);
    if (url.includes("/vna-bench/sessions/")) return json(bench(given));
    if (url.startsWith("/api/production/vna-bench/history")) return json({ truncated: false, rows: [] });
    if (url.startsWith("/api/production/vna-bench/screens")) return json({ screens: [] });
    return json({ rows: [], tasks: [], instruments: [], targets: [], waiting_total: 0, generated_at: "" });
  });
}
const card = (otkSerial?: string) => render(<AnalyserCard row={null} benchNumber="ВО.902" canQuality otkSerial={otkSerial} close={() => {}} />);
const RESCAN = "Окно сменили — отсканируйте изделие заново";
/** Что ушло на сервер, кроме чтения. */
const sent = () => calls.filter((call) => !call.startsWith("GET "));
const isNew = () => waitFor(() => expect(document.querySelector(".vb")).not.toBeNull());
const isClassic = () => waitFor(() => { for (const css of Array.from(document.querySelectorAll("link[data-vna-classic]"))) fireEvent.load(css);   // jsdom таблиц не грузит
  expect(screen.getByRole("note")).toHaveTextContent(NOTE); expect(document.querySelector(".vnac-strip")).not.toBeNull(); expect(document.querySelector(".vb")).toBeNull(); }, { timeout: 15000 });
const old = () => screen.findByRole("button", { name: "Старое окно", hidden: true });

beforeEach(() => { window.localStorage.clear(); window.sessionStorage.clear(); window.history.replaceState({}, "", "/?section=quality&tab=vna"); });
afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); window.sessionStorage.clear(); });

/** Карточка, какой её показывает MachinesPage: номер ОТК — из адреса, новая ссылка — новая карточка. */
const fromAddress = () => { const otk = new URLSearchParams(window.location.search).get("otk_serial") ?? undefined; return <AnalyserCard key={otk ?? ""} row={null} benchNumber="ВО.902" canQuality otkSerial={otk} close={() => {}} />; };
const AGAIN = "Окно открыто заново — отсканируйте изделие";
const quiet = () => new Promise((resolve) => setTimeout(resolve, 100));
const scan = async () => {
  fireEvent.change(await screen.findByLabelText("Скан этикетки или номер"), { target: { value: "ВО.950" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
};
const notChosen = async (words: string) => {
  expect(await screen.findByText(words)).toBeInTheDocument();
  await quiet();
  expect(sent()).toEqual([]);
  expect(document.querySelector(".vb-item")?.textContent ?? "").not.toMatch(/ВО\.9[45]0/u);
};

it("switches there and back on the same session: nothing is sent to the bench, the choice stays for the next opening", async () => {
  serve();
  const { unmount } = card();
  await isNew();
  expect(document.body).not.toHaveClass("vna-classic");
  fireEvent.click(await old());
  await isClassic();   // стенд пуст — без вопроса
  expect(screen.queryByRole("dialog", { name: "Перейти в старое окно?" })).not.toBeInTheDocument();
  expect(document.body).toHaveClass("vna-classic");
  expect(document.head.querySelectorAll("link[data-vna-classic]")).toHaveLength(2);
  expect(chosenVnaWindow()).toBe("classic");
  unmount();
  expect(document.body).not.toHaveClass("vna-classic");
  expect(document.head.querySelector("link[data-vna-classic]")).toBeNull();   // старых стилей на странице не осталось
  window.history.replaceState({}, "", "/?section=quality&tab=vna");   // открыли заново из меню — адрес без выбора
  card();
  await isClassic();
  fireEvent.click(screen.getByRole("button", { name: "Новое окно" }));
  await isNew();
  expect(document.body).not.toHaveClass("vna-classic");
  expect(window.location.search).not.toContain("vna=classic");
  expect(chosenVnaWindow()).toBe("new");
  expect(calls.filter((call) => !call.startsWith("GET "))).toEqual([]);
}, 30000);

it.each([["an adapter", { links: [link(false)] }], ["a turned adapter", { links: [link(true)] }], ["nothing any more, but it is stored in the session", { stored: true }]] as [string, Given][])(
  "the stand holds %s: first what the old window cannot do; «Отмена» stays, the action goes", async (_name, given) => {
  serve(given);
  card();
  await isNew();
  fireEvent.click(await old());
  const question = await screen.findByRole("dialog", { name: "Перейти в старое окно?" });
  expect(question).toHaveTextContent("Перед переходом снимите переходы на обоих портах («Снять»), закройте сеанс и откройте новый.");
  expect(question).toHaveTextContent("Иначе заменить там переход у КБ не получится: сервер откажет до конца сеанса. Отказ из-за стороны перехода оно только покажет словами, план заново не прочитает.");
  fireEvent.click(within(question).getByRole("button", { name: "Отмена" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Перейти в старое окно?" })).not.toBeInTheDocument());
  await isNew();
  expect(chosenVnaWindow()).toBe("new");
  fireEvent.click(await old());
  fireEvent.click(await screen.findByRole("button", { name: "Перейти в старое окно" }));
  await isClassic();
}, 30000);

it("measured items and a link from ОТК: after a switch nothing is chosen, looked up or sent — the item on the cables is scanned again, both ways", async () => {
  serve({ items: [item("ВО.940")] });
  card("FRX.990К.КБ2.3");
  await isNew();
  await waitFor(() => expect(document.querySelector(".vb-item")).toHaveTextContent("ВО.950"));   // нашлось по ссылке
  await waitFor(() => expect(calls.some((call) => call.endsWith("/preview"))).toBe(true));
  calls.length = 0;
  fireEvent.click(await old());
  await isClassic();
  expect(await screen.findByText(RESCAN)).toBeInTheDocument();
  await new Promise((resolve) => setTimeout(resolve, 80));
  expect(sent()).toEqual([]);
  expect(document.querySelector(".vna-bench")).not.toHaveTextContent("ВО.950");
  expect(screen.queryByRole("button", { name: "Измерить" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Новое окно" }));
  await isNew();
  expect(await screen.findByText(RESCAN)).toBeInTheDocument();
  await new Promise((resolve) => setTimeout(resolve, 80));
  expect(sent()).toEqual([]);
  expect(document.querySelector(".vb-item")?.textContent ?? "").not.toMatch(/ВО\.9[45]0/u);
  // Скан снимает просьбу и выбирает изделие как обычно.
  fireEvent.change(screen.getByLabelText("Скан этикетки или номер"), { target: { value: "ВО.950" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  await waitFor(() => expect(document.querySelector(".vb-item")).toHaveTextContent("ВО.950"));
  expect(screen.queryByText(RESCAN)).not.toBeInTheDocument();
}, 30000);

it("a new link from ОТК after a switch opens the card anew (`key`, as MachinesPage does) and is looked up as usual", async () => {
  serve();
  const page = (otkSerial: string) => <AnalyserCard key={otkSerial} row={null} benchNumber="ВО.902" canQuality otkSerial={otkSerial} close={() => {}} />;
  const { rerender } = render(page("FRX.990К.КБ2.3"));
  await isNew();
  fireEvent.click(await old());
  await isClassic();
  calls.length = 0;
  rerender(page("FRX.990К.КБ2.4"));
  await isClassic();
  await waitFor(() => expect(calls).toContain("POST /api/production/vna-bench/resolve"));
  expect(screen.queryByText(RESCAN)).not.toBeInTheDocument();
}, 30000);

it.each(["new", "classic"] as const)("the %s window is left while its plan is on the way: the answer sends nothing — the screen of the left item does not go to the VNA", async (first) => {
  let answer: (value: unknown) => void = () => {};
  const given: Given = { plan: () => new Promise((resolve) => { answer = resolve; }) };
  serve(given);
  keepVnaWindow(first);
  card("FRX.990К.КБ2.3");
  await (first === "new" ? isNew() : isClassic());
  await waitFor(() => expect(calls.some((call) => call.endsWith("/plan"))).toBe(true));
  calls.length = 0;
  if (first === "new") { fireEvent.click(await old()); await isClassic(); }
  else { fireEvent.click(screen.getByRole("button", { name: "Новое окно" })); await isNew(); }
  answer(PLAN);
  await new Promise((resolve) => setTimeout(resolve, 100));
  expect(sent()).toEqual([]);
}, 30000);

function pick(button: HTMLElement, row: string | RegExp) {
  fireEvent.click(button);
  const list = screen.getByRole("listbox");
  const option = within(list).getAllByRole("option").find((item) => typeof row === "string"
    ? item.textContent?.startsWith(row) : row.test(item.textContent ?? ""));
  if (!option) throw new Error(`нет строки ${String(row)}`);
  fireEvent.mouseDown(option);
}
it("an own assembly is filled in and folded into its line: «Новое окно» asks first; «Отмена» keeps it", async () => {
  serve();
  keepVnaWindow("classic");
  card();
  await isClassic();
  fireEvent.click(screen.getByRole("button", { name: "Своя сборка" }));
  pick(await screen.findByRole("button", { name: /^Тип кабеля/ }), "RG-316");
  pick(screen.getByRole("button", { name: /^Изготовитель кабеля/ }), /RG-316/);
  pick(screen.getByRole("button", { name: /^Серия разъёма А/ }), "SMA");
  fireEvent.click(screen.getByRole("button", { name: "как А" }));
  fireEvent.change(screen.getByLabelText("Длина, мм"), { target: { value: "150" } });
  await screen.findByRole("button", { name: "Изменить сборку" });
  fireEvent.change(screen.getByLabelText("Заводской №"), { target: { value: "FRX.М.7" } });
  expect(document.querySelector(".vnac-pick-button")).toBeNull();   // полей больше нет — одна строка
  fireEvent.click(screen.getByRole("button", { name: "Новое окно" }));
  const question = await screen.findByRole("dialog", { name: "Перейти в новое окно?" });
  fireEvent.click(within(question).getByRole("button", { name: "Отмена" }));
  await isClassic();
  expect(screen.getByLabelText("Заводской №")).toHaveValue("FRX.М.7");
  fireEvent.click(screen.getByRole("button", { name: "Новое окно" }));
  fireEvent.click(await screen.findByRole("button", { name: "Перейти в новое окно" }));
  await isNew();
}, 30000);

it("the new window: an own assembly typed there is not dropped silently either; the stand is not spoken of when nothing stands on it", async () => {
  serve();
  card();
  await isNew();
  fireEvent.click(screen.getByRole("button", { name: "Своя сборка" }));
  pick(await screen.findByRole("button", { name: /^Тип кабеля/ }), "RG-316");
  pick(screen.getByRole("button", { name: /^Изготовитель кабеля/ }), /RG-316/);
  pick(screen.getByRole("button", { name: /^Серия разъёма А/ }), "SMA");
  fireEvent.click(await old());
  const question = await screen.findByRole("dialog", { name: "Перейти в старое окно?" });
  expect(question).toHaveTextContent("Набранное в этом окне не сохранится");
  expect(question).not.toHaveTextContent("снимите переходы");
  fireEvent.click(within(question).getByRole("button", { name: "Отмена" }));
  await isNew();
  fireEvent.click(screen.getByRole("button", { name: "как А" }));
  fireEvent.change(screen.getByLabelText("Длина, мм"), { target: { value: "150" } });
  await waitFor(() => expect(calls.some((call) => call.endsWith("/plan"))).toBe(true));   // норма посчитана — сборка на схеме
  fireEvent.click(await old());
  expect(await screen.findByRole("dialog", { name: "Перейти в старое окно?" })).toHaveTextContent("Набранное в этом окне не сохранится");
  fireEvent.click(screen.getByRole("button", { name: "Перейти в старое окно" }));
  await isClassic();
}, 30000);

const ownItem = (factory_number: string | null, recorded: boolean) => ({ ...item("x"), target: { kind: "adhoc", connector_a: "SMA-C316P", connector_b: "SMA-C316P", cable: "RG-316", length_mm: 150, name: "Сборка", factory_number }, recorded_at: recorded ? "2026-12-22T09:31:00+01:00" : null });
it.each(["new", "classic"] as const)("the %s window: the number of the last own assembly is filled in by the program — after a СИ is scanned nothing typed is lost", async (first) => {
  serve({ items: [ownItem("FRX.М.6", true)] });
  keepVnaWindow(first);
  card();
  await (first === "new" ? isNew() : isClassic());
  await scan();
  await waitFor(() => expect(document.querySelector(".vna-bench")).toHaveTextContent("ВО.950"));
  if (first === "new") { fireEvent.click(await old()); await isClassic(); }
  else { fireEvent.click(screen.getByRole("button", { name: "Новое окно" })); await isNew(); }
  expect(screen.queryByRole("dialog", { name: /^Перейти в/ })).not.toBeInTheDocument();
}, 30000);

it("adapters of a СИ taken by hand in the old window are asked about; the automatic ones are not", async () => {
  const cards = [{ id: "a8", inventory_number: "ВО.908", name: "Переход", status: "Действует", files: [{ file_name: "ВО.908.s2p" }] }];
  serve({ instruments: cards });
  keepVnaWindow("classic");
  card();
  await isClassic();
  await scan();
  const side = await screen.findByLabelText(/^Оснастка слева/);
  await waitFor(() => expect(within(side).getByRole("option", { name: /ВО\.908/ })).toBeInTheDocument());
  fireEvent.change(side, { target: { value: "a8" } });
  fireEvent.click(screen.getByRole("button", { name: "Новое окно" }));
  expect(await screen.findByRole("dialog", { name: "Перейти в новое окно?" })).toHaveTextContent("выбранные переходы");
}, 30000);

it("a reason for «Измерить заново» is typed: «Новое окно» asks; erased — it does not", async () => {
  serve({ items: [item("ВО.940")] });
  keepVnaWindow("classic");
  card();
  await isClassic();
  await waitFor(() => expect(screen.getByRole("button", { name: "Перемерить" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Перемерить" }));
  const reason = await screen.findByLabelText("Причина повторного измерения");
  fireEvent.change(reason, { target: { value: "затяжка" } });
  fireEvent.click(screen.getByRole("button", { name: "Новое окно" }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Перейти в новое окно?" })).getByRole("button", { name: "Отмена" }));
  await isClassic();
  fireEvent.change(screen.getByLabelText("Причина повторного измерения"), { target: { value: "" } });
  fireEvent.click(screen.getByRole("button", { name: "Новое окно" }));
  await isNew();
}, 30000);

it("another item of the КБ taken from the list is not typed input: no question", async () => {
  serve({ items: [{ ...item("x"), target: kb }] });
  keepVnaWindow("classic");
  card();
  await isClassic();
  await waitFor(() => expect(document.querySelector("select[name=vna-otk-serial] option[value='2']")).not.toBeNull());
  fireEvent.change(document.querySelector("select[name=vna-otk-serial]")!, { target: { value: "2" } });
  await waitFor(() => expect(document.querySelector(".vna-bench")).toHaveTextContent("FRX.990К.КБ2.2"));
  fireEvent.click(screen.getByRole("button", { name: "Новое окно" }));
  await isNew();
}, 30000);

it("no session is open: the old window asks to open it first — its scan field comes with the session", async () => {
  serve({ closed: true });
  card();
  await isNew();
  fireEvent.click(await old());
  await isClassic();
  expect(await screen.findByText("Откройте сеанс и отсканируйте изделие")).toBeInTheDocument();
  expect(screen.queryByText(RESCAN)).not.toBeInTheDocument();
}, 30000);

it.each(["new", "classic"] as const)("the %s window fell on its first render and the page is reloaded twice: neither the item of the link nor the last measured one is taken until something is scanned", async (first) => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  const given: Given = { items: [item("ВО.940")], broken: true };
  serve(given);
  keepVnaWindow(first);
  window.history.replaceState({}, "", "/?section=machines&tab=vna&otk_serial=FRX.990К.КБ2.3");
  const fallen = render(fromAddress());
  expect(await screen.findByRole("alert", {}, { timeout: 15000 })).toHaveTextContent("не открылось из-за ошибки");
  expect(window.location.search).toBe("?section=machines&tab=vna");
  fallen.unmount();   // «Обновить страницу» или F5
  given.broken = false;
  calls.length = 0;
  const once = render(fromAddress());
  await isNew();
  await notChosen(AGAIN);
  once.unmount();
  const twice = render(fromAddress());
  await isNew();
  await notChosen(AGAIN);
  await scan();
  await waitFor(() => expect(document.querySelector(".vb-item")).toHaveTextContent("ВО.950"));
  twice.unmount();
  render(fromAddress());   // выбрали — просьба снята
  await waitFor(() => expect(document.querySelector(".vb-item")).toHaveTextContent("ВО.940"));
}, 60000);

it.each(["new", "classic"] as const)("the %s window falls after another item was scanned: the reload does not go back to the last measured one", async (first) => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  const given: Given = { items: [item("ВО.940")] };
  serve(given);
  keepVnaWindow(first);
  const working = render(fromAddress());
  await (first === "new" ? isNew() : isClassic());
  await scan();
  await waitFor(() => expect(document.querySelector(".vna-bench")).toHaveTextContent("ВО.950"));
  await waitFor(() => expect(calls.some((call) => call.endsWith("/preview"))).toBe(true));
  given.broken = true;
  fireEvent.click(await screen.findByRole("button", { name: "Измерить" }));   // ответ, на котором окно падает
  expect(await screen.findByRole("alert")).toHaveTextContent("не открылось из-за ошибки");
  working.unmount();
  given.broken = false;
  calls.length = 0;
  render(fromAddress());
  await isNew();
  await notChosen(AGAIN);
}, 60000);

it.each(["new", "classic"] as const)("the %s window is left while its search is on the way: the late answer is not a choice — the request stays", async (first) => {
  let found: (value: unknown) => void = () => {};
  serve({ resolve: () => new Promise((resolve) => { found = resolve; }) });
  keepVnaWindow(first);
  card("FRX.990К.КБ2.3");
  await (first === "new" ? isNew() : isClassic());
  await waitFor(() => expect(calls.some((call) => call.endsWith("/resolve"))).toBe(true));
  if (first === "new") { fireEvent.click(await old()); await isClassic(); }
  else { fireEvent.click(screen.getByRole("button", { name: "Новое окно" })); await isNew(); }
  calls.length = 0;
  found({ candidates: [target("ВО.950")] });
  await quiet();
  expect(sent()).toEqual([]);
  expect(rescanAsked()).toBe(true);
}, 30000);

it("F5 right after an ordinary switch, and the journal opened and closed before the scan: the request stays", async () => {
  serve({ items: [item("ВО.940")] });
  const first = render(fromAddress());
  await isNew();
  fireEvent.click(await old());
  await isClassic();
  calls.length = 0;
  first.unmount();
  const reloaded = render(fromAddress());
  await isClassic();
  await notChosen(AGAIN);
  fireEvent.click(screen.getByRole("button", { name: "Журнал замеров" }));
  const journal = await screen.findByRole("dialog", { name: "Журнал замеров ВАЦ" });
  fireEvent.click(within(journal).getByRole("button", { name: "Закрыть" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Журнал замеров ВАЦ" })).not.toBeInTheDocument());
  await notChosen(AGAIN);
  reloaded.unmount();
  render(fromAddress());
  await isClassic();
  await notChosen(AGAIN);
}, 60000);

it.each([["new", "Новое окно стенда не открылось из-за ошибки", "Старое окно", "classic"], ["classic", "Старое окно стенда не открылось из-за ошибки", "Новое окно", "new"]] as const)(
  "the %s window falls on render: the other one opens from the message, and a reload does not lead back into the fallen one", async (first, message, button, other) => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  const given: Given = { broken: true };
  serve(given);
  keepVnaWindow(first);
  card();
  if (first === "classic") await waitFor(() => { const css = document.querySelectorAll("link[data-vna-classic]"); expect(css.length || screen.queryByRole("alert") ? 1 : 0).toBe(1); css.forEach((one) => fireEvent.load(one)); }, { timeout: 15000 });
  expect(await screen.findByRole("alert", {}, { timeout: 15000 })).toHaveTextContent(message);
  expect(chosenVnaWindow()).toBe("new");   // упавшее старое больше не помнится
  expect(document.body).not.toHaveClass("vna-classic");
  given.broken = false;
  fireEvent.click(screen.getByRole("button", { name: button }));
  await (other === "classic" ? isClassic() : isNew());
  expect(chosenVnaWindow()).toBe(other);
}, 40000);

it("`?vna=classic` and `?vna=new` are for this opening only: a link does not change the browser's window for good", () => {
  window.history.replaceState({}, "", "/?section=quality&tab=vna&vna=classic");
  expect(chosenVnaWindow()).toBe("classic");
  window.history.replaceState({}, "", "/?section=quality&tab=vna");
  expect(chosenVnaWindow()).toBe("new");
  window.history.replaceState({}, "", "/?section=quality&tab=vna&vna=new");
  keepVnaWindow("classic");   // выбрали кнопкой — адрес больше не указ
  expect(window.location.search).toBe("?section=quality&tab=vna");
  expect(chosenVnaWindow()).toBe("classic");
  window.history.replaceState({}, "", "/?section=quality&tab=vna&vna=new");
  expect(chosenVnaWindow()).toBe("new");
  window.history.replaceState({}, "", "/?section=quality&tab=vna");
  expect(chosenVnaWindow()).toBe("classic");
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("closed"); });
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("closed"); });
  expect(() => keepVnaWindow("classic")).not.toThrow();
  expect(chosenVnaWindow()).toBe("new");
});

const files = (dir: string): string[] => (readdirSync(dir) as string[]).flatMap((name) => statSync(`${dir}/${name}`).isDirectory() ? files(`${dir}/${name}`) : [`${dir}/${name}`]);
const read = (path: string) => readFileSync(path, "utf8") as string;

it("the old window is not in the bundle of the new one: the only way in is the import on demand", () => {
  const into = files(SRC).filter((path) => /\.tsx?$/u.test(path) && !path.includes("/vnaClassic/") && !/\.test\./u.test(path))
    // Стиль — не код: все .css приложения называет entryStyles.ts (один файл стилей, строка «← Новое окно» в нём же).
    .flatMap((path) => read(path).split("\n").filter((line) => /["']\.{1,2}\/(?:.*\/)?vnaClassic\//u.test(line) && !(path.endsWith("/entryStyles.ts") && /^import "[^"]+\.css";\r?$/u.test(line))).map((line) => `${path.slice(SRC.length + 1)}: ${line.trim()}`));
  expect(into).toEqual(['AnalyserCard.tsx: const loadClassic = () => import("./vnaClassic/VnaClassic");']);
  // И обратно: старое живёт на своих клиенте, моделях и стилях — правка нового его не меняет.
  const own = new Set((readdirSync(`${SRC}/vnaClassic`) as string[]).map((name) => name.replace(/\.tsx?$/u, "")));
  const borrowed = files(`${SRC}/vnaClassic`).filter((path) => /\.tsx?$/u.test(path) && !/\.test\./u.test(path)).flatMap((path) => [...read(path).matchAll(/["']\.\.\/([^"']+)["']/gu)].map((match) => match[1]).filter((name) => own.has(name)));
  expect(borrowed).toEqual([]);
});

/** Правила таблицы стилей: селектор и объявления (внутри @media — тоже). */
function rules(css: string): { selector: string; body: string }[] {
  const text = css.replace(/\/\*[\s\S]*?\*\//gu, ""), found: { selector: string; body: string }[] = [], open: string[] = [];
  let buffer = "";
  for (const char of text) {
    if (char === "{") { open.push(buffer.trim()); buffer = ""; }
    else if (char === "}") {
      const head = open.pop() ?? "";
      if (!head.startsWith("@")) {
        let depth = 0, one = "";
        for (const letter of `${head},`) {
          depth += letter === "(" ? 1 : letter === ")" ? -1 : 0;
          if (letter === "," && depth === 0) { found.push({ selector: one.trim().replace(/\s+/gu, " "), body: buffer.trim().replace(/\s+/gu, " ") }); one = ""; } else one += letter;
        }
      }
      buffer = "";
    } else buffer += char;
  }
  return found;
}
const SHEETS = ["VnaStand.css", "VnaWizard.css"], SCOPE = ":where(.vna-classic) ";

it("the styles do not mix: every old rule lives under `.vna-classic`, and no rule of the new window reaches the old one", () => {
  const classic = [...SHEETS, "VnaClassic.css"].flatMap((name) => rules(read(`${SRC}/vnaClassic/${name}`)));
  expect(classic.length).toBeGreaterThan(400);
  expect(classic.map((rule) => rule.selector).filter((selector) => !selector.startsWith(SCOPE) && !/^\.vna-classic-line\b/u.test(selector))).toEqual([]);
  // Правило нового окна, все классы которого есть в разметке старого, а такого же правила у старого нет.
  const markup = files(`${SRC}/vnaClassic`).filter((path) => /\.tsx$/u.test(path) && !/\.test\./u.test(path)).map(read).join("\n").replace(/\b(?:name|id|htmlFor)="[^"]*"|"vna-object"/gu, ""), words = new Set(markup.match(/[A-Za-z][\w-]+/gu)), stems = [...words].filter((word) => word.length > 4 && word.endsWith("-"));
  const known = new Set(classic.map((rule) => `${rule.selector.slice(SCOPE.length)}{${rule.body}`));
  const reaches = SHEETS.flatMap((name) => rules(read(`${SRC}/${name}`))).filter((rule) => !known.has(`${rule.selector}{${rule.body}`))
    .filter((rule) => [...rule.selector.matchAll(/\.([A-Za-z][\w-]*)/gu)].every(([, name]) => words.has(name) || stems.some((stem) => name.startsWith(stem)))).map((rule) => rule.selector);
  expect(reaches).toEqual([]);
  // Имена старых таблиц — `vnac-…`: в разметке нового окна их нет.
  expect(files(SRC).filter((path) => /\.tsx?$/u.test(path) && !path.includes("/vnaClassic/") && !/\.test\./u.test(path) && read(path).includes("vnac-"))).toEqual([]);
});
