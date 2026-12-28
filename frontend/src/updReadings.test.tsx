import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { hasUnsaved, useLeaveAsk } from "./EditSection";
import { IntakeShipmentInfo } from "./IntakeShipmentInfo";
import { nextPress } from "./actionOutcomes";
import type { DispatchShipment } from "./productionIntakeApi";
import { KeptUpds, UpdReadingsProvider, usePageUpdReadings, type Landed } from "./updReadings";

/* Файл УПД читается минутами: окно, из которого его загрузили, могут закрыть раньше. Прочитанное ложится в отправку один раз, чужую
   правку без вопроса не заменяет, а после ухода со страницы не делается ничего. */

const base = {
  id: "s1", number: "ОТГ-1", version: 3, created_at: "2026-11-20", status: "Упакована", customer: "Заказчик", receiver: "Организация", shipping_point: "Москва", contact: "", phone: "+7 900",
  terms: "ДОСТАВКА ТК", carrier: "СДЭК", deadline: null, upd_type: "БУМАГА", upd_number: "", upd_date: null, upd_url: "", pl_number: "PL1", dn_number: "DN1", track_number: "", packed_at: "2026-11-20",
  shipped_at: null, manager: "", note: "", tk_note: "", places: 1, weight: "", boxes: [], lines: [], inherited: [], missing_data: [], missing_ship: ["№ УПД", "файл УПД"],
} as unknown as DispatchShipment;
type Call = { path: string; body: Record<string, unknown> };
let calls: Call[];
/** Прочитано ли уже; какой стала отправка на сервере; что ответит запись. */
let read: "" | "done" | "failed"; let onServer: DispatchShipment; let apply: (body: Record<string, unknown>) => unknown;
/** Связь пропала: отправку не прочитать. */
let offline: boolean;
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const landed = vi.fn<(id: string, landed: Landed, press: number) => void>();
/** Ответ записи «отправку изменили». */
const STALE = Symbol("409"), REFUSED = Symbol("422"), SIGNED_OUT = Symbol("401");
const job = () => ({ id: "j1", status: read || "recognising", error: read === "failed" ? "не читается" : "", ...(read === "done" ? { result: { scan_file: "scan.pdf", recognised: { upd_number: "498", upd_date: "2026-11-28", invoice_number: "" } } } : {}) });

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  calls = []; read = ""; onServer = base; offline = false; landed.mockClear();
  apply = () => ({ status: "applied", invoice: "", shipment: { ...onServer, version: onServer.version + 1, upd_number: "498", upd_url: "/f/1" } });
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input), body = typeof init?.body === "string" ? JSON.parse(init.body) : {};
    calls.push({ path, body });
    if (path.startsWith("/api/shipping/shipments?shipment=")) { if (offline) throw new TypeError("Failed to fetch"); return json({ shipments: [onServer] }); }
    if (path.endsWith("/upd-scan/file") || path.includes("/upd-scan/jobs/")) return json(job());
    if (path.endsWith("/upd-scan/merge")) return json({ ...job(), id: "m1" });
    if (path.endsWith("/upd-scan/apply")) { const said = apply(body); return said === STALE ? json({ detail: "Отгрузка изменилась после загрузки формы" }, 409) : said === SIGNED_OUT ? json({ detail: "Войдите в ERP" }, 401) : said === REFUSED ? json({ detail: "Отправка закрыта" }, 422) : json(said); }
    if (path.endsWith("/upd-files")) return json({ shipment: { ...onServer, version: onServer.version + 1, upd_url: "/f/2" } });
    return json({});
  }));
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

const left = vi.fn();
let setCard: (open: boolean) => void;
function Page({ shipments = [base] }: { shipments?: DispatchShipment[] }) {
  const [open, setOpen] = useState(true);
  setCard = setOpen;
  const [readings, question] = usePageUpdReadings({ onShipment: () => undefined, report: (shipment, outcome, press) => { landed(shipment.id, outcome, press); } });
  const [leave, leaveWindow] = useLeaveAsk();
  return <UpdReadingsProvider value={readings}>{open && shipments.map((shipment) => <IntakeShipmentInfo key={shipment.id} shipment={shipment} rights={{ canEdit: true, canHistory: false }} pl="" dn=""
    onShipment={() => undefined} onHistory={() => undefined} onConflict={() => undefined} />)}
    <KeptUpds readings={readings} except={open ? "s1" : undefined} /><button onClick={() => leave(left)}>Другой раздел</button><input aria-label="Другое поле" />{leaveWindow}{question}</UpdReadingsProvider>;
}
const pdf = (name = "upd.pdf") => new File(["%PDF"], name, { type: "application/pdf" });
const choose = (...files: File[]) => fireEvent.change(screen.getByLabelText("Файл УПД PL1"), { target: { files } });
const count = (part: string) => calls.filter((call) => call.path.includes(part)).length;
const pass = (ms = 1600) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
/** Загрузили файл и закрыли карточку, пока он читается. */
const chooseAndClose = async (...files: File[]) => {
  choose(...(files.length ? files : [pdf()]));
  await waitFor(() => expect(count("/upd-scan/file")).toBe(1));
  await pass(10);
  act(() => setCard(false));
};
const button = () => screen.getByRole("button", { name: "Загрузить файл УПД PL1" });

it("карточку закрыли, пока файл читается: прочитанное ложится поверх нынешней отправки один раз, итог говорит страница", async () => {
  render(<Page />);
  await chooseAndClose();
  onServer = { ...base, version: 7, phone: "+7 901" } as DispatchShipment;  // за это время правили другое поле
  await pass(); expect(count("/upd-scan/apply")).toBe(0);
  read = "done"; await pass();
  await waitFor(() => expect(landed).toHaveBeenCalledTimes(1));
  expect(calls.filter((call) => call.path.endsWith("/apply")).map((call) => call.body)).toEqual([expect.objectContaining({ version: 7, scan_file: "scan.pdf", upd_number: "498", seen: { upd_type: "БУМАГА", upd_number: "", upd_date: null, upd_url: "" } })]);
  expect(landed.mock.calls[0].slice(0, 2)).toEqual(["s1", { result: expect.objectContaining({ recognised: true, fresh: true, number: "498" }) }]);
  await pass(300_000);
  expect(count("/upd-scan/apply")).toBe(1);
  expect(landed).toHaveBeenCalledTimes(1);
});

it("карточку закрыли и открыли снова: файл всё ещё читается, второй раз его не загрузить", async () => {
  render(<Page />);
  await chooseAndClose();
  act(() => setCard(true));
  expect(button()).toBeDisabled();
  expect(button()).toHaveTextContent("Распознаём…");
  read = "done"; await pass();
  await waitFor(() => expect(button()).toBeEnabled());
  expect(landed).toHaveBeenCalledTimes(1);  // спросило то окно, которого уже нет: говорит страница
});

const HELD = "Заменить то, что внесли, пока читался файл УПД?";
/** На сервере уже чужой № и файл: без `agreed` запись только спрашивает. */
const heldBy = (number: string, version: number) => {
  onServer = { ...base, version, upd_number: number } as DispatchShipment;
  apply = (body) => body.version !== onServer.version ? STALE : body.agreed ? { status: "applied", invoice: "", shipment: { ...onServer, version: version + 1 } }
    : { status: "held", changes: [{ field: "number", before: onServer.upd_number, after: "498", changed: true, by: "Ульяна", at: null }] };
};
const applied = () => calls.filter((call) => call.path.endsWith("/apply"));
const again = () => screen.getByRole("button", { name: "Внести ещё раз" });
/** Вопрос принимает ответ не сразу: сперва его должны успеть увидеть. */
const answer = async (name: string) => { await screen.findByRole("dialog", { name: HELD }); await pass(450); fireEvent.click(within(await screen.findByRole("dialog", { name: HELD })).getByRole("button", { name })); await pass(10); };

it("пока читали, № внесли на другом ПК: «было → станет» с именем отправки, «Заменить» — пишет", async () => {
  render(<Page />);
  await chooseAndClose();
  heldBy("У-7", 8);
  read = "done"; await pass();
  const dialog = await screen.findByRole("dialog", { name: HELD });
  expect(dialog).toHaveTextContent("PL1");
  expect(dialog).toHaveTextContent("№: У-7 → 498 · изменено, последняя правка — Ульяна");
  expect(landed).not.toHaveBeenCalled();
  await answer("Заменить");
  await waitFor(() => expect(landed).toHaveBeenCalledTimes(1));
  expect(applied().map((call) => [call.body.version, Boolean(call.body.agreed)])).toEqual([[8, false], [8, true]]);
});

it("«Отмена» прочитанного не бросает: «Внести ещё раз» — без нового чтения; × — убрать совсем", async () => {
  render(<Page />);
  await chooseAndClose();
  heldBy("У-7", 8);
  read = "done"; await pass();
  await answer("Отмена");
  expect(landed).not.toHaveBeenCalled();
  expect(applied().some((call) => call.body.agreed)).toBe(false);
  expect(again().parentElement).toHaveTextContent("Загрузить УПД · PL1: УПД № 498 прочитана, но не внесена — документы отправки остались как есть");
  fireEvent.click(again()); await pass(10);
  await answer("Отмена");
  fireEvent.click(again()); await pass(10);
  await answer("Заменить");
  await waitFor(() => expect(landed).toHaveBeenCalledTimes(1));
  expect(count("/upd-scan/file")).toBe(1);  // прочитано один раз
  expect(screen.queryByRole("button", { name: "Внести ещё раз" })).toBeNull();
  cleanup();
  render(<Page />);
  calls = []; read = "";
  await chooseAndClose(); heldBy("У-7", 8); read = "done"; await pass(); await answer("Отмена");
  fireEvent.click(screen.getByRole("button", { name: "Не вносить УПД: PL1" }));
  expect(screen.queryByRole("button", { name: "Внести ещё раз" })).toBeNull();
});

it("ждущее прочитанное видно и в открытой снова карточке — один раз", async () => {
  render(<Page />);
  await chooseAndClose();
  heldBy("У-7", 8);
  read = "done"; await pass();
  await answer("Отмена");
  act(() => setCard(true));
  expect(screen.getAllByRole("button", { name: "Внести ещё раз" })).toHaveLength(1);
  expect(again().closest(".intake-info")).not.toBeNull();
});

it("отправку изменили, пока стоял вопрос (409 после «Заменить»): спрашивает заново — уже о новом", async () => {
  render(<Page />);
  await chooseAndClose();
  heldBy("У-7", 8);
  read = "done"; await pass();
  await screen.findByRole("dialog", { name: HELD });
  onServer = { ...onServer, version: 9, upd_number: "У-8" } as DispatchShipment;
  await answer("Заменить");
  await waitFor(() => expect(screen.getByRole("dialog", { name: HELD })).toHaveTextContent("№: У-8 → 498"));
  expect(landed).not.toHaveBeenCalled();
  await answer("Заменить");
  await waitFor(() => expect(landed).toHaveBeenCalledTimes(1));
  expect(landed.mock.calls[0][1].result).toBeDefined();
  expect(applied().map((call) => [call.body.version, Boolean(call.body.agreed)])).toEqual([[8, false], [8, true], [9, false], [9, true]]);
});

it("отправку всё время меняют, а человека не спрашивают: попытки кончаются, прочитанное ждёт", async () => {
  render(<Page />);
  await chooseAndClose();
  apply = () => STALE;
  read = "done"; await pass();
  await waitFor(() => expect(again()).toBeInTheDocument());
  expect(applied()).toHaveLength(5);
  expect(landed).not.toHaveBeenCalled();
});

it("вопрос встал, пока человек печатал: Enter — его и сканера — ничего не нажимает, ни одна кнопка не в фокусе", async () => {
  render(<Page />);
  await chooseAndClose();
  act(() => screen.getByLabelText("Другое поле").focus());
  heldBy("У-7", 8);
  read = "done"; await pass();
  const dialog = await screen.findByRole("dialog", { name: HELD });
  await waitFor(() => expect(dialog).toHaveFocus());
  const press = (key: string) => { const at = document.activeElement!; if (fireEvent.keyDown(at, { key }) && key === "Enter" && at instanceof HTMLButtonElement) fireEvent.click(at); };
  press("Enter");
  for (const key of [..."FRX.26.0000001", "Enter"]) press(key);
  expect(screen.getByRole("dialog", { name: HELD })).toBeInTheDocument();
  expect(applied()).toHaveLength(1);
  expect(screen.queryByRole("button", { name: "Внести ещё раз" })).toBeNull();
});

it("сеанс кончился (401): прочитанное ждёт, и после входа вносится", async () => {
  render(<Page />);
  await chooseAndClose();
  apply = () => SIGNED_OUT;
  read = "done"; await pass();
  await waitFor(() => expect(again()).toBeInTheDocument());
  expect(landed).not.toHaveBeenCalled();
  apply = () => ({ status: "applied", invoice: "", shipment: { ...base, version: 4 } });
  fireEvent.click(again());
  await waitFor(() => expect(landed).toHaveBeenCalledTimes(1));
  expect(count("/upd-scan/file")).toBe(1);
});

it.each([["Приложить файл, № оставить", "keep"], ["Заменить на «498»", "replace"], ["Отмена", null]] as const)("другой № уже стоял до загрузки: «%s»", async (name, number) => {
  const typed = { ...base, upd_number: "У-1" } as DispatchShipment;
  render(<Page shipments={[typed]} />);
  await chooseAndClose();
  onServer = typed;
  apply = (body) => body.number ? { status: "applied", invoice: "", shipment: { ...typed, version: 4, upd_url: "/f/1", ...(body.number === "replace" ? { upd_number: "498" } : {}) } } : { status: "conflict", current: "У-1", found: "498" };
  read = "done"; await pass();
  const dialog = await screen.findByRole("dialog", { name: "Заменить № УПД на «498»?" });
  expect(within(dialog).getAllByRole("button").map((button) => button.textContent)).toEqual(["Приложить файл, № оставить", "Отмена", "Заменить на «498»"]);
  await pass(450);
  fireEvent.click(within(dialog).getByRole("button", { name }));
  if (!number) {
    await waitFor(() => expect(again().parentElement).toHaveTextContent("в отправке остался № У-1"));
    expect(applied()).toHaveLength(1);
    return;
  }
  await waitFor(() => expect(landed).toHaveBeenCalledTimes(1));
  expect(applied().at(-1)!.body).toMatchObject({ number, asked: "У-1" });
  expect(landed.mock.calls[0][1].result).toMatchObject({ recognised: true, fresh: number === "replace" });
  expect(screen.queryByRole("button", { name: "Внести ещё раз" })).toBeNull();
});

it("две отправки ждут ответа: двойной щелчок по «Заменить» отвечает только первой", async () => {
  const second = { ...base, id: "s2", pl_number: "PL2" } as DispatchShipment;
  const plain = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (input, init) => String(input).startsWith("/api/shipping/shipments?shipment=s2") ? json({ shipments: [{ ...second, version: 8, upd_number: "У-9" }] }) : plain(input, init));
  render(<Page shipments={[base, second]} />);
  choose(pdf());
  fireEvent.change(screen.getByLabelText("Файл УПД PL2"), { target: { files: [pdf()] } });
  await waitFor(() => expect(count("/upd-scan/file")).toBe(2));
  await pass(10);
  act(() => setCard(false));
  heldBy("У-7", 8);
  read = "done"; await pass(); await pass(450);
  const first = screen.getByRole("dialog", { name: HELD }), whose = first.textContent!.includes("PL1") ? "s1" : "s2";
  fireEvent.click(within(first).getByRole("button", { name: "Заменить" }), { detail: 1 });
  await pass(10);
  const next = screen.getByRole("dialog", { name: HELD });
  expect(next).toHaveTextContent(whose === "s1" ? "PL2" : "PL1");  // следующий вопрос — на том же месте экрана
  fireEvent.click(within(next).getByRole("button", { name: "Заменить" }), { detail: 2 });
  fireEvent.click(within(next).getByRole("button", { name: "Заменить" }), { detail: 1 });  // палец: счёта щелчков нет, есть только время
  await pass(50);
  expect(screen.getByRole("dialog", { name: HELD })).toBeInTheDocument();
  expect(applied().filter((call) => call.body.agreed).map((call) => call.path.split("/")[4])).toEqual([whose]);
  await pass(450);
  fireEvent.click(within(next).getByRole("button", { name: "Заменить" }), { detail: 1 });
  await waitFor(() => expect(landed).toHaveBeenCalledTimes(2));
  expect(applied().filter((call) => call.body.agreed).map((call) => call.path.split("/")[4]).sort()).toEqual(["s1", "s2"]);
});

it("прочитанное ждёт, а загрузили другой файл: не вошёл — ждёт он один, вошёл — не ждёт ничего", async () => {
  render(<Page />);
  await chooseAndClose();
  heldBy("У-7", 8);
  read = "done"; await pass(); await answer("Отмена");
  expect(again()).toBeInTheDocument();
  for (const [reply, waits] of [["Отмена", 1], ["Заменить", 0]] as const) {
    calls = []; read = "";
    act(() => setCard(true));
    await chooseAndClose();
    expect(screen.getAllByRole("button", { name: /Внести ещё раз|Распознаём/ })).toHaveLength(1);  // прежнее цело, пока новый читается
    read = "done"; await pass(); await answer(reply);
    await waitFor(() => expect(screen.queryAllByRole("button", { name: "Внести ещё раз" })).toHaveLength(waits));
  }
  expect(landed).toHaveBeenCalledTimes(1);
});

it("нет связи, когда прочитали: так и сказано, прочитанное ждёт; связь вернулась — вносится", async () => {
  render(<Page />);
  await chooseAndClose();
  offline = true;
  read = "done"; await pass();
  await waitFor(() => expect(again().parentElement).toHaveTextContent(/не внесена — Нет связи с ERP/));
  expect(again().parentElement).not.toHaveTextContent(/изменили/);
  expect(applied()).toHaveLength(0);
  offline = false;
  fireEvent.click(again());
  await waitFor(() => expect(landed).toHaveBeenCalledTimes(1));
  expect(count("/upd-scan/file")).toBe(1);
});

it("сервер отказал самой отправке (закрыта): повторять незачем — строка отказа без «Внести ещё раз»", async () => {
  render(<Page />);
  await chooseAndClose();
  apply = () => REFUSED;
  read = "done"; await pass();
  await waitFor(() => expect(landed).toHaveBeenCalledTimes(1));
  expect(landed.mock.calls[0][1].error).toBe("Отправка закрыта");
  expect(screen.queryByRole("button", { name: "Внести ещё раз" })).toBeNull();
});

it("скан внесли, пока стоял вопрос старого чтения: «Заменить» нажато позже — и номер нажатия позже", async () => {
  render(<Page />);
  await chooseAndClose();
  heldBy("У-7", 8);
  read = "done"; await pass();
  await screen.findByRole("dialog", { name: HELD });
  const scanned = nextPress();
  await answer("Заменить");
  await waitFor(() => expect(landed).toHaveBeenCalledTimes(1));
  expect(landed.mock.calls[0][2]).toBeGreaterThan(scanned);
});

it("карточка на экране, а отправку изменили, пока читали: прочитанное вносится поверх свежей, а не читается заново", async () => {
  render(<Page />);
  choose(pdf());
  await waitFor(() => expect(count("/upd-scan/file")).toBe(1));
  heldBy("У-7", 8);
  read = "done"; await pass();
  await answer("Заменить");
  await waitFor(() => expect(applied().at(-1)!.body).toMatchObject({ version: 8, agreed: true }));
  expect(count("/upd-scan/file")).toBe(1);
  expect(landed).not.toHaveBeenCalled();  // отвечает карточка
});

it("вопрос при уходе говорит, что теряется: читается — «чтение прервётся», прочитано — «пропадёт»; закрыть карточку он не мешает", async () => {
  left.mockClear();
  render(<Page />);
  await chooseAndClose();
  const go = () => fireEvent.click(screen.getByRole("button", { name: "Другой раздел" }));
  go();
  let dialog = screen.getByRole("dialog", { name: "Файл УПД по PL1 ещё читается — уйти?" });
  expect(dialog).toHaveTextContent("Чтение прервётся, файл придётся загрузить заново.");
  expect(dialog).not.toHaveTextContent("несохранённые правки");
  fireEvent.click(within(dialog).getByRole("button", { name: "Остаться" }));
  heldBy("У-7", 8);
  read = "done"; await pass(); await answer("Отмена");
  go();
  dialog = screen.getByRole("dialog", { name: "УПД по PL1 прочитана, но не внесена — уйти?" });
  expect(left).not.toHaveBeenCalled();
  fireEvent.click(within(dialog).getByRole("button", { name: "Уйти" }));
  expect(left).toHaveBeenCalledTimes(1);
});

it.each(["пока читается", "пока стоит вопрос"])("со страницы ушли, %s: ни запросов, ни записи, ни строки", async (when) => {
  apply = () => ({ status: "held", changes: [{ field: "number", before: "У-7", after: "498", changed: true, by: "", at: null }] });
  const view = render(<Page />);
  await chooseAndClose();
  if (when === "пока стоит вопрос") { read = "done"; await pass(); await screen.findByRole("dialog"); }
  view.unmount();
  const before = calls.length;
  read = "done";
  await pass(300_000);
  expect(calls.length).toBe(before);
  expect(landed).not.toHaveBeenCalled();
});

it("ушли со страницы, а карточка открыта: готовое чтение никто не спрашивает и не пишет", async () => {
  const view = render(<Page />);
  choose(pdf());
  await waitFor(() => expect(count("/upd-scan/file")).toBe(1));
  read = "done";
  await pass(1000);  // до следующего вопроса серверу ещё полсекунды
  view.unmount();
  await pass(5000);
  expect(count("/upd-scan/apply")).toBe(0);
  expect(count("/upd-files")).toBe(0);
});

it("пока файл читается, уход со страницы — несохранённое; закрыть карточку это не мешает", async () => {
  render(<Page />);
  await chooseAndClose();
  expect(hasUnsaved()).toBe(true);
  expect(hasUnsaved("s1")).toBe(false);
  expect(hasUnsaved("")).toBe(false);
  read = "done"; await pass();
  await waitFor(() => expect(hasUnsaved()).toBe(false));
});

const SHIPPED = { ...base, status: "Отгружена", shipped_at: "2026-11-21", upd_url: "/f/старый" } as DispatchShipment;
it.each([
  ["ничего не изменилось", base, { version: 3 }, ""],
  ["правили другое поле", base, { version: 6, phone: "+7 901" }, ""],
  ["отправку закрыли", SHIPPED, { version: 9, status: "Закрыта", upd_number: "У-7" }, "отправка уже «Закрыта»"],
  ["отправку отменили", base, { version: 9, status: "Отменена" }, "отправка уже «Отменена»"],
  ["поставили «Без УПД»", base, { version: 6, upd_type: "БЕЗ УПД" }, "тип УПД — Без УПД"],
  ["внесли №", base, { version: 6, upd_number: "У-7" }, "№ — У-7"],
  ["внесли дату", base, { version: 6, upd_date: "2026-11-25" }, "дата — 25.11.2026"],
  ["приложили другой файл", base, { version: 6, upd_url: "/f/чужой" }, "приложен другой файл"],
  ["отгрузили", base, { version: 6, status: "Отгружена" }, "этап стал «Отгружена»"],
] as const)("не прочиталось, карточки нет; %s", async (_name, before, now, why) => {
  render(<Page shipments={[before]} />);
  await chooseAndClose();
  onServer = { ...before, ...now } as unknown as DispatchShipment;
  read = "failed"; await pass();
  await waitFor(() => expect(landed).toHaveBeenCalledTimes(1));
  expect(count("/upd-files")).toBe(why ? 0 : 1);
  if (why) expect(landed.mock.calls[0][1].error).toBe(`файл не прочитан и не приложен: пока он читался, ${why}`);
  else expect(calls.find((call) => call.path.endsWith("/upd-files"))!.body).toMatchObject({ shipment_id: "s1", version: now.version });
  expect(screen.queryByRole("button", { name: "Внести ещё раз" })).toBeNull();  // прочитанного нет
});

it("листы: карточку закрыли на чтении первого — склеиваются и ложатся целым документом; ушли со страницы — не склеиваются", async () => {
  for (const leave of [false, true]) {
    calls = []; read = ""; landed.mockClear();
    const view = render(<Page />);
    await chooseAndClose(pdf("1.pdf"), pdf("2.pdf"));
    if (leave) view.unmount();
    read = "done";
    await pass(20_000);
    expect(count("/upd-scan/merge")).toBe(leave ? 0 : 1);
    expect(count("/upd-scan/apply")).toBe(leave ? 0 : 1);
    expect(landed).toHaveBeenCalledTimes(leave ? 0 : 1);
    cleanup();
  }
});

it("карточка на экране — всё как раньше: отвечает она, странице сказать нечего", async () => {
  read = "done";
  render(<Page />);
  choose(pdf());
  await waitFor(() => expect(count("/upd-scan/apply")).toBe(1));
  expect(calls.find((call) => call.path.endsWith("/apply"))!.body).toEqual({ version: 3, scan_file: "scan.pdf", upd_number: "498", upd_date: "2026-11-28", invoice_number: "", number: "replace" });
  await waitFor(() => expect(button()).toBeEnabled());
  expect(landed).not.toHaveBeenCalled();
});
