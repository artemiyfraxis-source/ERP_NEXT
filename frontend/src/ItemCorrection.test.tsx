import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { ItemCorrectionNote } from "./api";
import { correctionsOfActs, ItemCorrections, ItemCorrectionWindow, UndoCorrectionWindow } from "./ItemCorrection";

/* «Исправить позицию…» (0272): случай 22.12.2026 на выдуманном проекте 900К.2 — 58 шт КБ5 приняли, упаковали и отгрузили как
   КБ7. Числа окна считает сервер (`/preview`), здесь он — заглушка, которая отвечает так же: места по умолчанию, отказы
   словами, 409 `code: "stale"`. */

const ACT = "FRX.26.000009";
const NEW = "FRX.26.000018";
const SHIP = "s1";
type Share = { shipment_id: string | null; place: number | null; quantity: string };
const good = (item: string, name: string, count: string) => ({ good_id: `good-${item}`, project: "900К.2", item_index: item, name, unit: "шт", ordered: "60", accepted: count, packed: count, sent: count });
const KB7 = good("КБ7", "Жгут стойки питания, 7 жил", "60"), KB5 = good("КБ5", "Жгут стойки питания, 5 жил", "2"), KB10 = good("КБ10", "Жгут датчика", "10");
const place = (box: number, quantity: string) => ({ title: "PL900К.2-1", status: "Закрыта", shipment_id: SHIP, place: box, quantity, of_act: "58" });
const seen = (over: Record<string, unknown> = {}) => ({
  act: { grn: ACT, quantity: "58", available: "58", received_at: "2026-12-15", actor: "Кладовщик", location: "" }, available_note: "",
  source: KB7, targets: [KB10, KB5], places: [place(1, "2"), place(5, "15"), place(6, "15"), place(7, "14"), place(8, "14")],
  blocked: "", corrections: [], ...over,
});
const PROPOSED: Share[] = [5, 6, 7, 8].map((box, index) => ({ shipment_id: SHIP, place: box, quantity: ["15", "15", "14", "14"][index] }));
const counters = (count: string) => ({ accepted: count, packed: count, sent: count });
const change = (item: typeof KB7, before: string, after: string) => ({ good_id: item.good_id, project: item.project, item_index: item.item_index, name: item.name, unit: "шт", ordered: "60", before: counters(before), after: counters(after) });
function result(quantity: string, places: Share[], over: Record<string, unknown> = {}) {
  const left = String(60 - Number(quantity)), came = String(2 + Number(quantity));
  return {
    id: null, version: 1, applied: false, undo: false, replayed: false, undone: false, token: `token-${quantity}-${places.map((item) => `${item.place}=${item.quantity}`).join(",")}`,
    project: "900К.2", quantity, unit: "шт", reason: "проверка", source: change(KB7, "60", left), target: change(KB5, "2", came),
    source_act: { grn: ACT, before: "58", after: String(58 - Number(quantity)) }, target_act: { grn: null, quantity }, on_stock: "0",
    places: places.map((item) => ({ ...item, after: [{ item_index: "КБ9", quantity: "5" }, { item_index: "КБ5", quantity: item.quantity }] })),
    shipments: [{ id: SHIP, title: "PL900К.2-1", status: "Закрыта", places: 16,
      lines: [{ item_index: "КБ7", before: { requested: "60", picked: "60", grns: [ACT] }, after: { requested: left, picked: left, grns: [] } },
        { item_index: "КБ5", before: { requested: "2", picked: "2", grns: [] }, after: { requested: came, picked: came, grns: [NEW] } }],
      boxes: places.map((item) => ({ place: item.place, before: [{ item_index: "КБ7", quantity: item.quantity }], after: [{ item_index: "КБ9", quantity: "5" }, { item_index: "КБ5", quantity: item.quantity }] })) }],
    limits: [{ item_index: "КБ7", before: "60", after: left }, { item_index: "КБ5", before: "2", after: came }],
    warnings: ["УПД — вложенный файл, не меняется: проверьте его"], standing: [], ...over,
  };
}

type Call = { url: string; method: string; body: Record<string, unknown> | undefined; key: string | null };
type Answer = Response | Promise<Response>;
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
let calls: Call[];
let window_: () => Answer;
let preview: (body: { quantity: string; places?: Share[]; to_good_id: string }) => Answer;
let write: (body: Record<string, unknown>) => Answer;
let undo: (body: Record<string, unknown>, dry: boolean) => Answer;

beforeEach(() => {
  calls = [];
  window_ = () => json(seen());
  preview = (body) => json(result(body.quantity, body.places ?? PROPOSED));
  write = (body) => json(result(String(body.quantity), body.places as Share[], { id: "c1", applied: true, target_act: { grn: NEW, quantity: body.quantity } }));
  undo = (_body, dry) => json(result("58", PROPOSED, { id: "c1", applied: !dry, undo: true, undone: true, source: change(KB7, "2", "60"), target: change(KB5, "60", "2"),
    source_act: { grn: ACT, before: "0", after: "58" }, target_act: { grn: NEW, quantity: "58" },
    limits: [{ item_index: "КБ7", before: "2", after: "60" }, { item_index: "КБ5", before: "60", after: "2" }] }));
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input), body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ url, method: init?.method ?? "GET", body, key: new Headers(init?.headers).get("Idempotency-Key") });
    if (url.endsWith("/undo/preview")) return undo(body, true);
    if (url.endsWith("/undo")) return undo(body, false);
    if (url.endsWith("/preview")) return preview(body);
    return init?.method === "POST" ? write(body) : window_();
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const plain = (value: string | null | undefined) => (value ?? "").replace(/[\u00a0\u202f\u2009]/g, " ");
const cells = (row: HTMLElement) => within(row).getAllByRole("cell").map((cell) => plain(cell.textContent));
const previews = () => calls.filter((call) => call.url.endsWith("/item-corrections/preview"));
const writes = () => calls.filter((call) => call.method === "POST" && call.url.endsWith("/item-corrections"));
const kb = () => screen.findByRole("combobox", { name: "На самом деле это" });
const amount = () => screen.getByRole<HTMLInputElement>("textbox", { name: "Сколько, шт" });
const reason = () => screen.getByRole<HTMLInputElement>("textbox", { name: "Причина" });
const box = (number: number) => screen.getByRole<HTMLInputElement>("textbox", { name: `Исправить, шт: PL900К.2-1, короб ${number}` });
const go = () => screen.getByRole<HTMLButtonElement>("button", { name: /^Исправ/ });
const type = (field: HTMLElement, value: string) => fireEvent.change(field, { target: { value } });

const fixAct = (grn: string, quantity: string, item = "КБ7") => ({ grn, quantity, unit: "шт", item });
function open(acts = [fixAct(ACT, "58")], shipmentId?: string) {
  const close = vi.fn(), onDone = vi.fn();
  render(<ItemCorrectionWindow title="900К.2 КБ7" acts={acts} shipmentId={shipmentId} close={close} onDone={onDone} />);
  return { close, onDone };
}
async function ready() {
  const spies = open();
  type(await kb(), KB5.good_id);
  await waitFor(() => expect(go()).toBeEnabled());
  return spies;
}

it("верная КБ не выбрана заранее: проверки нет, кнопка недоступна; КБ — по порядку номеров, со счётом принятого", async () => {
  open();
  const select = await kb();
  expect(within(select).getAllByRole("option").map((option) => plain(option.textContent))).toEqual([
    "выберите КБ", "КБ5 · Жгут стойки питания, 5 жил · принято 2 из 60", "КБ10 · Жгут датчика · принято 10 из 60"]);
  expect(select).toHaveValue("");
  expect(screen.getByText("Выберите верную КБ — покажем, что изменится")).toBeInTheDocument();
  expect(go()).toBeDisabled();
  expect(plain(go().textContent)).toBe("Исправить 58 шт");
  expect(previews()).toEqual([]);
  expect(screen.getByText("Кладовщик")).toBeInTheDocument();
  expect(screen.getByText("15.12.2026")).toBeInTheDocument();
});

it("показывает то же, что проверка сервера: обе КБ до и после, акты, строки отправки, короба и предупреждения", async () => {
  await ready();
  expect(previews().map((call) => call.body)).toEqual([{ grn: ACT, to_good_id: KB5.good_id, quantity: "58" }]);  // места предлагает сервер
  const [goods, places] = screen.getAllByRole("table");
  expect(within(goods).getAllByRole("row").slice(1).map(cells)).toEqual([
    ["КБ7", "Жгут стойки питания, 7 жил", "60", "60 → 2", "60 → 2", "60 → 2", "60 → 2", ACT, "58 → 0"],
    ["КБ5", "Жгут стойки питания, 5 жил", "60", "2 → 60", "2 → 60", "2 → 60", "2 → 60", "новый", "0 → 58"]]);
  expect(cells(within(places).getAllByRole("row")[1])).toEqual(["PL900К.2-1 · Отгружено · в отправке: КБ7 60 → 2; КБ5 2 → 60"]);
  expect(cells(box(1).closest("tr")!)).toEqual(["Короб 1", "2", "", "без изменений"]);
  expect(cells(box(5).closest("tr")!)).toEqual(["Короб 5", "15", "", "КБ9 — 5, КБ5 — 15"]);
  expect([1, 5, 6, 7, 8].map((number) => box(number).value)).toEqual(["0", "15", "15", "14", "14"]);
  expect(screen.getByText("УПД — вложенный файл, не меняется: проверьте его")).toBeInTheDocument();
  expect(screen.getByText("КБ5 получит новый акт и ГРН. Этикетки не печатаются.")).toBeInTheDocument();
  expect(plain(go().textContent)).toBe("Исправить 58 шт: КБ7 → КБ5");
});

it("без причины ничего не записывается: ошибка под полем и фокус на нём; с причиной уходит увиденное — места и отпечаток", async () => {
  const { onDone } = await ready();
  fireEvent.click(go());
  expect(await screen.findByText("укажите причину: она останется в журнале")).toBeInTheDocument();
  expect(reason()).toHaveAttribute("aria-invalid", "true");
  expect(reason()).toHaveFocus();
  expect(writes()).toEqual([]);
  type(reason(), "  приняли КБ5 как КБ7 ");
  expect(screen.queryByText("укажите причину: она останется в журнале")).toBeNull();
  fireEvent.click(go());
  await waitFor(() => expect(onDone).toHaveBeenCalledOnce());
  expect(writes()).toHaveLength(1);
  expect(writes()[0].body).toEqual({ grn: ACT, to_good_id: KB5.good_id, quantity: "58", places: PROPOSED, reason: "приняли КБ5 как КБ7", token: "token-58-5=15,6=15,7=14,8=14" });
  expect(plain(onDone.mock.calls[0][0])).toBe(`Исправлено: КБ7 → КБ5, 58 шт. Новый ГРН КБ5 — ${NEW}`);
});

it("ответ потерялся: повтор — тот же ключ, вторая запись невозможна; другая причина — уже другой ключ", async () => {
  await ready();
  type(reason(), "приняли КБ5 как КБ7");
  write = () => { throw new TypeError("Failed to fetch"); };
  fireEvent.click(go());
  await screen.findByRole("alert");
  await waitFor(() => expect(go()).toBeEnabled());
  fireEvent.click(go());
  await waitFor(() => expect(writes()).toHaveLength(2));
  await waitFor(() => expect(go()).toBeEnabled());
  expect(writes()[0].key).toBeTruthy();
  expect(writes()[1].key).toBe(writes()[0].key);
  type(reason(), "перепутали КБ5 и КБ7");
  fireEvent.click(go());
  await waitFor(() => expect(writes()).toHaveLength(3));
  expect(writes()[2].key).not.toBe(writes()[0].key);
});

it("данные изменились после проверки: окно перечитывает акт и проверяет заново, набранное остаётся", async () => {
  const { onDone } = await ready();
  type(reason(), "приняли КБ5 как КБ7");
  write = () => json({ detail: "Данные изменились после проверки — посмотрите, что изменится теперь, и повторите", code: "stale" }, 409);
  preview = (body) => json(result(body.quantity, body.places ?? PROPOSED, { token: "свежий" }));
  fireEvent.click(go());
  expect(await screen.findByText(/Данные изменились после проверки/)).toBeInTheDocument();
  await waitFor(() => expect(previews()).toHaveLength(2));
  await waitFor(() => expect(go()).toBeEnabled());
  expect(calls.filter((call) => call.method === "GET")).toHaveLength(2);
  expect(reason()).toHaveValue("приняли КБ5 как КБ7");
  expect(onDone).not.toHaveBeenCalled();
  write = (body) => json(result(String(body.quantity), body.places as Share[], { applied: true, target_act: { grn: NEW, quantity: "58" } }));
  fireEvent.click(go());
  await waitFor(() => expect(onDone).toHaveBeenCalledOnce());
  expect(writes()[1].body?.token).toBe("свежий");
});

it("отказ сервера — его словами, прежних чисел не остаётся, записать нельзя", async () => {
  await ready();
  preview = () => json({ detail: "КБ10: единица другая — количество не переносится" }, 422);
  type(await kb(), KB10.good_id);
  expect(await screen.findByText("КБ10: единица другая — количество не переносится")).toBeInTheDocument();
  expect(screen.queryByRole("table")).toBeNull();
  expect(go()).toBeDisabled();
});

it("отказ при записи (не устаревание) остаётся в окне: набранное цело, список не обновляется", async () => {
  const { onDone, close } = await ready();
  type(reason(), "приняли КБ5 как КБ7");
  write = () => json({ detail: "Исправление нарушило бы учёт — ничего не записано" }, 409);
  fireEvent.click(go());
  expect(await screen.findByText("Исправление нарушило бы учёт — ничего не записано")).toBeInTheDocument();
  expect(calls.filter((call) => call.method === "GET")).toHaveLength(1);  // перечитывать нечего
  expect(reason()).toHaveValue("приняли КБ5 как КБ7");
  expect(onDone).not.toHaveBeenCalled();
  expect(close).not.toHaveBeenCalled();
});

it("число у короба правит руководитель: сколько всего — сумма мест, и на сервер уходят именно они", async () => {
  await ready();
  type(box(8), "4");
  expect(amount()).toHaveValue("48");
  await waitFor(() => expect(previews()).toHaveLength(2));
  expect(previews()[1].body).toEqual({ grn: ACT, to_good_id: KB5.good_id, quantity: "48", places: [
    { shipment_id: SHIP, place: 5, quantity: "15" }, { shipment_id: SHIP, place: 6, quantity: "15" }, { shipment_id: SHIP, place: 7, quantity: "14" }, { shipment_id: SHIP, place: 8, quantity: "4" }] });
  await waitFor(() => expect(plain(go().textContent)).toBe("Исправить 48 шт: КБ7 → КБ5"));
  type(box(8), "");  // стёрли — ноль: короб не трогаем
  expect(amount()).toHaveValue("44");
  // Сколько всего набрали сами — места снова предлагает сервер.
  type(amount(), "58");
  await waitFor(() => expect(previews().at(-1)?.body).toEqual({ grn: ACT, to_good_id: KB5.good_id, quantity: "58" }));
  await waitFor(() => expect(box(8)).toHaveValue("14"));
});

it("«Станет» — слова сервера: со штуками верной КБ, которые там уже лежат; больше, чем там штук этого акта, не набрать", async () => {
  const shelf = { shipment_id: null, place: null }, bare = { shipment_id: SHIP, place: null };
  window_ = () => json(seen({ places: [{ ...shelf, title: "На складе", status: "", quantity: "20", of_act: "10" }, { ...bare, title: "PL900К.2-1", status: "Собрана", quantity: "60", of_act: "58" }] }));
  preview = (body) => json(result(body.quantity, [{ ...bare, quantity: "58" }], { places: [{ ...bare, quantity: "58", after: [{ item_index: "КБ7", quantity: "2" }, { item_index: "КБ5", quantity: "60" }] }] }));
  await ready();
  const cell = (name: RegExp) => cells(screen.getByRole("textbox", { name }).closest("tr")!);
  expect(cell(/без раскладки/)).toEqual(["Без раскладки по коробам", "60", "", "КБ7 — 2, КБ5 — 60"]);
  expect(cell(/на складе/)).toEqual(["На складе", "20", "", "без изменений"]);
  type(screen.getByRole("textbox", { name: /на складе/ }), "11");
  expect(await screen.findByText("больше допустимого: не более 10")).toBeInTheDocument();
});

it("открыли из отправки: подставлены её штуки акта, а не весь акт со складом, и предлагаются сначала они", async () => {
  window_ = () => json(seen({ act: { grn: ACT, quantity: "60", available: "60", received_at: "2026-12-15", actor: "Кладовщик", location: "" } }));
  const { onDone } = open([fixAct(ACT, "40")], SHIP);
  type(await kb(), KB5.good_id);
  await waitFor(() => expect(go()).toBeEnabled());
  expect(amount()).toHaveValue("40");
  expect(previews()[0].body).toEqual({ grn: ACT, to_good_id: KB5.good_id, quantity: "40", shipment_id: SHIP });
  type(reason(), "не та КБ");
  fireEvent.click(go());
  await waitFor(() => expect(onDone).toHaveBeenCalledOnce());
  expect(writes()[0].body).not.toHaveProperty("shipment_id");
  expect(writes()[0].body?.places).toEqual(PROPOSED);
  type(amount(), "60");  // весь акт — можно, если набрать самому
  expect(screen.queryByText(/больше допустимого/)).toBeNull();
});

it("неверное число — ошибка под своим полем, без запроса; прежний ответ сервера погашен и записать нельзя", async () => {
  await ready();
  for (const [value, words] of [["59", "больше допустимого: не более 58"], ["2,5", "штуки — только целым числом"], ["0", "количество должно быть больше 0"], ["много", "введите число, например 12 или 12,5"]]) {
    type(amount(), value);
    expect(await screen.findByText(words)).toBeInTheDocument();
    expect(amount()).toHaveAttribute("aria-invalid", "true");
    expect(go()).toBeDisabled();
  }
  type(amount(), "58");
  await waitFor(() => expect(go()).toBeEnabled());
  const before = previews().length;
  type(box(5), "16");
  expect(await screen.findByText("больше допустимого: не более 15")).toBeInTheDocument();
  expect(box(5)).toHaveAttribute("aria-invalid", "true");
  expect(go()).toBeDisabled();
  await new Promise((done) => setTimeout(done, 320));
  expect(previews()).toHaveLength(before);
});

it("опоздавший ответ проверки не заменяет свежий", async () => {
  await ready();
  let late: (value: Response) => void = () => undefined;
  preview = (body) => body.quantity === "10" ? new Promise<Response>((done) => { late = done; }) : json(result(body.quantity, body.places ?? PROPOSED));
  type(amount(), "10");
  await waitFor(() => expect(previews().at(-1)?.body?.quantity).toBe("10"));
  type(amount(), "20");
  await waitFor(() => expect(cells(screen.getAllByRole("row")[1])[3]).toBe("60 → 40"));
  late(json(result("10", PROPOSED)));
  await new Promise((done) => setTimeout(done, 30));
  expect(cells(screen.getAllByRole("row")[1])[3]).toBe("60 → 40");
  expect(plain(go().textContent)).toBe("Исправить 20 шт: КБ7 → КБ5");
});

it("акт исправить нельзя — причина словами, без полей и кнопки; можно не весь — сколько и почему", async () => {
  window_ = () => json(seen({ blocked: `${ACT} — сдача коробки цеха: изделия записаны на КБ7 и в производстве, одной готовой продукции исправить мало` }));
  open();
  expect(await screen.findByText(/сдача коробки цеха/)).toBeInTheDocument();
  expect(screen.queryByRole("combobox")).toBeNull();
  expect(screen.queryByRole("button", { name: /^Исправить/ })).toBeNull();
  cleanup();
  window_ = () => json(seen({ act: { grn: ACT, quantity: "60", available: "58", received_at: "2026-12-15", actor: "Кладовщик", location: "" },
    available_note: "КБ7: на 2 шт выданы архивные заводские номера, они остаются у своей КБ — исправить можно не больше 58 шт" }));
  open();
  await kb();
  expect(amount()).toHaveValue("58");
  expect(screen.getByText(/исправить можно не больше 58 шт/)).toBeInTheDocument();
  type(amount(), "60");
  expect(await screen.findByText("больше допустимого: не более 58")).toBeInTheDocument();
});

it("в строке несколько актов: выбирают явно, у каждого — день приёмки; день не пришёл — номер и штуки; другой акт — всё сначала", async () => {
  window_ = () => calls.at(-1)?.url.endsWith("FRX.26.000002") ? json({ detail: "Акт приёмки не найден" }, 404) : json(seen());
  open([fixAct("FRX.26.000002", "2"), fixAct(ACT, "58")]);
  const act = screen.getByRole("combobox", { name: "Акт приёмки" });
  const options = () => within(act).getAllByRole("option").map((option) => plain(option.textContent));
  expect(options()).toEqual(["выберите акт", "FRX.26.000002 · 2 шт", `${ACT} · 58 шт`]);
  await waitFor(() => expect(options()).toEqual(["выберите акт", "FRX.26.000002 · 2 шт", `15.12.2026 · ${ACT} · 58 шт`]));
  expect(act).toHaveValue("");
  expect(screen.queryByRole("alert")).toBeNull();
  expect(previews()).toEqual([]);
  expect(screen.getByText("Выберите акт приёмки, в котором ошибка")).toBeInTheDocument();
  window_ = () => json(seen());
  type(act, ACT);
  type(await kb(), KB5.good_id);
  await waitFor(() => expect(go()).toBeEnabled());
  expect(previews()[0].body?.grn).toBe(ACT);
  type(act, "FRX.26.000002");
  expect(screen.queryByRole("table")).toBeNull();
  expect(await kb()).toHaveValue("");
});

it("из «⋯» отправки: позиция не выбрана, КБ в списке первой; день — только там, где у КБ приёмок несколько", async () => {
  open([fixAct("FRX.26.000001", "2", "КБ5"), fixAct("FRX.26.000002", "2"), fixAct(ACT, "58")]);
  const act = screen.getByRole("combobox", { name: "Позиция и акт приёмки" });
  await waitFor(() => expect(within(act).getAllByRole("option").map((option) => plain(option.textContent))).toEqual([
    "выберите позицию", "КБ5 · FRX.26.000001 · 2 шт", "КБ7 · 15.12.2026 · FRX.26.000002 · 2 шт", `КБ7 · 15.12.2026 · ${ACT} · 58 шт`]));
  expect(calls.map((call) => call.url)).toEqual(["/api/shipping/item-corrections?grn=FRX.26.000002", `/api/shipping/item-corrections?grn=${ACT}`]);
  expect(act).toHaveValue("");
  expect(screen.getByText("Выберите позицию, в которой ошибка")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Исправить/ })).toBeNull();
  type(act, ACT);
  type(await kb(), KB5.good_id);
  await waitFor(() => expect(plain(go().textContent)).toBe("Исправить 58 шт: КБ7 → КБ5"));
});

it("закрыть с набранным — вопрос «Уйти без сохранения?»; нетронутое окно закрывается сразу", async () => {
  const first = open();
  await kb();
  fireEvent.click(screen.getByRole("button", { name: "Закрыть окно" }));
  expect(first.close).toHaveBeenCalledOnce();
  cleanup();
  const { close } = await ready();
  fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
  expect(close).not.toHaveBeenCalled();
  fireEvent.click(await screen.findByRole("button", { name: "Уйти без сохранения" }));
  await waitFor(() => expect(close).toHaveBeenCalledOnce());
});

it("прежние расхождения учёта названы отдельно; сервер без новых полей окно не роняет", async () => {
  preview = (body) => json(result(body.quantity, PROPOSED, { standing: ["900К.2 КБ5: «упаковано» и журнал ГП: расходится на 1"] }));
  await ready();
  expect(screen.getByText(/Учёт расходился и до исправления.*расходится на 1/)).toBeInTheDocument();
  cleanup();
  window_ = () => json({ ...seen({ act: { grn: ACT, quantity: "58", received_at: "2026-12-15", actor: "", location: "" } }), available_note: undefined, corrections: undefined });
  preview = (body) => json(result(body.quantity, PROPOSED, { standing: undefined, limits: undefined }));
  await ready();
  expect(amount()).toHaveValue("58");
  expect(screen.queryByRole("columnheader", { name: "Разрешено упаковать" })).toBeNull();
});

/* ── Отмена и записи ── */

const note = (over: Partial<ItemCorrectionNote> = {}): ItemCorrectionNote => ({
  id: "c1", version: 1, from: "КБ7", to: "КБ5", from_grn: ACT, to_grn: NEW, quantity: "58", total: "58", unit: "шт", reason: "приняли КБ5 как КБ7",
  actor: "Руководитель", created_at: "2026-12-22T12:10:00+01:00", undone_at: null, undone_by: "", undo_reason: "", ...over,
});

it("отмена: сначала показывает, что вернётся; без причины не уходит; с причиной — версия и причина", async () => {
  const onDone = vi.fn();
  render(<UndoCorrectionWindow note={note()} close={vi.fn()} onDone={onDone} />);
  const table = await screen.findByRole("table");
  expect(within(table).getAllByRole("row").slice(1).map(cells)).toEqual([
    ["КБ7", "Жгут стойки питания, 7 жил", "60", "2 → 60", "2 → 60", "2 → 60", "2 → 60", ACT, "0 → 58"],
    ["КБ5", "Жгут стойки питания, 5 жил", "60", "60 → 2", "60 → 2", "60 → 2", "60 → 2", NEW, "58 → 0"]]);
  expect(calls[0]).toMatchObject({ url: "/api/shipping/item-corrections/c1/undo/preview", body: { version: 1 } });
  const confirm = screen.getByRole("button", { name: /^Отменить исправление 58/ });
  fireEvent.click(confirm);
  expect(await screen.findByText("укажите причину: она останется в журнале")).toBeInTheDocument();
  expect(calls).toHaveLength(1);
  type(screen.getByRole("textbox", { name: "Почему отменяете" }), "выбрали не ту КБ");
  fireEvent.click(confirm);
  await waitFor(() => expect(onDone).toHaveBeenCalledOnce());
  expect(calls[1]).toMatchObject({ url: "/api/shipping/item-corrections/c1/undo", body: { version: 1, reason: "выбрали не ту КБ" } });
  expect(plain(onDone.mock.calls[0][0])).toBe("Исправление отменено: КБ7 → КБ5, 58 шт. Всё снова как до него");
});

it("отменить уже нельзя — отказ сервера словами, кнопки отмены нет", async () => {
  undo = () => json({ detail: `Штуки акта ${NEW} после исправления ушли дальше (набраны или возвращены) — отменить нельзя, исправьте обратно новым исправлением: ${NEW}` }, 409);
  render(<UndoCorrectionWindow note={note()} close={vi.fn()} onDone={vi.fn()} />);
  expect(await screen.findByText(/ушли дальше.*исправьте обратно новым исправлением/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Отменить исправление/ })).toBeNull();
  expect(screen.queryByRole("textbox")).toBeNull();
});

it("исправление тем временем изменили: список перечитан, проверка отмены — заново", async () => {
  const onStale = vi.fn(async () => undefined);
  render(<UndoCorrectionWindow note={note()} close={vi.fn()} onDone={vi.fn()} onStale={onStale} />);
  await screen.findByRole("table");
  undo = (_body, dry) => dry ? json({ detail: "Исправление уже отменено" }, 409) : json({ detail: "Исправление изменилось — обновите окно", code: "stale" }, 409);
  type(screen.getByRole("textbox", { name: "Почему отменяете" }), "не то");
  fireEvent.click(screen.getByRole("button", { name: /^Отменить исправление 58/ }));
  expect(await screen.findByText("Исправление уже отменено")).toBeInTheDocument();
  expect(onStale).toHaveBeenCalledOnce();
});

it("«Исправления позиций»: новые сверху, часть в этой отправке — «30 из 58», отменённое — кем и почему; нет исправлений — ничего", () => {
  const onUndo = vi.fn();
  const older = note({ id: "c0", to: "КБ6", to_grn: "FRX.26.000017", created_at: "2026-12-22T11:52:00+01:00", undone_at: "2026-12-22T12:02:00+01:00", undone_by: "Руководитель", undo_reason: "выбрали не ту КБ" });
  const { container, rerender } = render(<ItemCorrections notes={[older, note({ quantity: "30" })]} onUndo={onUndo} />);
  const rows = within(screen.getByRole("table")).getAllByRole("row").slice(1);
  expect(rows.map((row) => cells(row).slice(0, 5))).toEqual([
    ["КБ7 → КБ5", "30 из 58 шт", NEW, ACT, "приняли КБ5 как КБ7"], ["КБ7 → КБ6", "58 шт", "FRX.26.000017", ACT, "приняли КБ5 как КБ7"]]);
  expect(cells(rows[1])[7]).toMatch(/^отменено .*, Руководитель: выбрали не ту КБ$/);
  expect(within(rows[1]).queryByRole("button")).toBeNull();
  fireEvent.click(within(rows[0]).getByRole("button", { name: `Отменить исправление КБ7 → КБ5, ${NEW}` }));
  expect(onUndo).toHaveBeenCalledWith(expect.objectContaining({ id: "c1" }));
  rerender(<ItemCorrections notes={[note()]} />);
  expect(screen.queryByRole("button")).toBeNull();  // без права — только запись
  for (const empty of [undefined, []]) { rerender(<ItemCorrections notes={empty} />); expect(container).toBeEmptyDOMElement(); }
  rerender(<ItemCorrections notes={undefined} hint="исправляют на сервере" />);  // кнопки нет — говорим, как исправить
  expect(screen.getByRole("region", { name: "Исправления позиций" })).toHaveTextContent("исправляют на сервере");
  expect(screen.queryByRole("table")).toBeNull();
});

it("одно исправление стоит у двух актов — в карточке остатка показано раз", () => {
  expect(correctionsOfActs([{ acts: [{ corrections: [note()] }, {}] }, { acts: [{ corrections: [note(), note({ id: "c2" })] }] }, {}]).map((item) => item.id)).toEqual(["c1", "c2"]);
});

it("место в отправке названо этапом экрана: он знает, что ей всего хватает; без него — этап по статусу записи", async () => {
  const packed = { ...place(1, "58"), status: "Упакована" };
  window_ = () => json(seen({ places: [packed] }));
  const head = async (stageOf?: (id: string) => string | undefined) => {
    render(<ItemCorrectionWindow title="900К.2 КБ7" acts={[fixAct(ACT, "58")]} shipmentId={SHIP} close={vi.fn()} onDone={vi.fn()} stageOf={stageOf} />);
    type(await kb(), KB5.good_id);
    return (await screen.findByText(/^PL900К\.2-1 · /)).textContent;
  };
  expect(await head()).toContain("PL900К.2-1 · Упаковано");
  cleanup();
  expect(await head((id) => id === SHIP ? "На отгрузку" : undefined)).toContain("PL900К.2-1 · На отгрузку");
});
