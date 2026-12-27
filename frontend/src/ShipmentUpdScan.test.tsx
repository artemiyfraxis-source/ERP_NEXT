import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { Shipment, WarehouseReceiptScan } from "./api";
import { setRightsPrincipal } from "./rights";
import { forgetUnanswered } from "./scanReread";
import type { Report } from "./ShipmentCard";
import { ShipmentUpdScan } from "./ShipmentUpdScan";

/* Сам сканер, опрос и склейка страниц — useUpdScan (проверен у приёмки); здесь — что делает карточка отправки с ответом. */
const scan = vi.hoisted(() => ({ answer: (_: unknown) => undefined as void, cancel: vi.fn(), from: vi.fn(), found: vi.fn(), resume: vi.fn(), pages: [] as string[], lost: null as unknown, statusText: "" }));
vi.mock("./useUpdScan", () => ({ isEdoFile: () => false, useUpdScan: (_api: unknown, onAnswer: (answer: unknown) => void) => {
  scan.answer = onAnswer;
  return { scanning: false, status: "", error: "", statusText: scan.statusText, lost: scan.lost, found: scan.found, resume: scan.resume, pages: scan.pages, fromScanner: scan.from, cancel: scan.cancel, agentDialogs: () => null };
} }));

const shipment = (over: Record<string, unknown> = {}) => ({ id: "s1", version: 5, status: "Отгружена", created_at: "2026-12-10T09:00:00", pl_number: "PL900К.1-1", upd_type: "БУМАГА", upd_number: "", upd_url: "",
  lines: [{ id: "l1", project: "900К.1", item_index: "КБ2", picked: "5" }], ...over }) as unknown as Shipment;
const read = (upd_number = "77", scan_file = "f.pdf") => ({ scan_file, recognised: { upd_number, upd_date: "2026-12-26", invoice_number: "" }, lines: [] }) as unknown as WarehouseReceiptScan;
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
let applied: Array<Record<string, unknown>>;
let reply: () => Response | Promise<Response>;
let rereads: unknown[];
beforeEach(() => {
  applied = []; scan.pages = []; scan.lost = null; scan.statusText = ""; forgetUnanswered();
  for (const spy of [scan.cancel, scan.from, scan.found, scan.resume]) spy.mockClear();
  rereads = [];
  reply = () => json({ status: "applied", invoice: "", shipment: shipment({ version: 5 + applied.length, upd_number: "77", upd_url: "/f" }) });
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    if (String(input).endsWith("/scan-reread")) { rereads.push(JSON.parse(String(init!.body))); return json({ id: "j9", status: "done", scan_file: "f.pdf", result: read("77") }); }
    if (!String(input).endsWith("/upd-scan/apply")) return json({});
    applied.push(JSON.parse(String(init!.body)));
    return reply();
  }));
});
afterEach(() => { cleanup(); setRightsPrincipal(null); vi.unstubAllGlobals(); });
const show = (value = shipment()) => { 
  const onApplied = vi.fn(), close = vi.fn(), onStale = vi.fn(), onLate = vi.fn<Report>();
  const view = (next: Shipment) => <ShipmentUpdScan shipment={next} close={close} onApplied={onApplied} onStale={onStale} onLate={onLate} />;
  const { rerender } = render(view(value));
  return { onApplied, close, onStale, onLate, update: (next: Shipment) => rerender(view(next)) };
};
const arrives = (answer: WarehouseReceiptScan) => act(async () => { scan.answer(answer); });

it("прочитанное ложится в отправку с её версией; следующая страница — уже поверх новой; слова сервера видны", async () => {
  const { onApplied } = show();
  await arrives(read());
  expect(await screen.findByText("УПД № 77 внесён")).toHaveClass("success-banner");
  reply = () => json({ status: "applied", invoice: "", shipment: { ...shipment({ version: 7, upd_number: "77" }), not_closed_why: "Нельзя закрыть: файл — не УПД" } });
  await arrives(read("77", "f12.pdf"));
  expect(applied.map(({ version, scan_file, number }) => [version, scan_file, number])).toEqual([[5, "f.pdf", undefined], [6, "f12.pdf", undefined]]);
  expect(screen.getByText("Нельзя закрыть: файл — не УПД").closest(".warning-inline")).toBeInTheDocument();
  expect(onApplied).toHaveBeenCalledTimes(2);
});

it("другой уже внесённый № без ответа человека не меняется: «Отмена» оставляет прежний, «Заменить» уходит с показанным №", async () => {
  for (const [button, sent] of [["Отмена", { number: "keep", asked: "12" }], ["Заменить на «77»", { number: "replace", asked: "12" }]] as const) {
    applied = [];
    show(shipment({ upd_number: "12" }));
    reply = () => applied.length === 1 ? json({ status: "conflict", current: "12", found: "77" }) : json({ status: "applied", invoice: "", shipment: shipment({ version: 7 }) });
    await arrives(read());
    const question = await screen.findByRole("dialog", { name: "Заменить № УПД на «77»?" });
    expect(applied).toHaveLength(1);
    expect(applied[0]).not.toHaveProperty("number");
    fireEvent.click(within(question).getByRole("button", { name: button }));
    expect(await screen.findByText(button === "Отмена" ? "Скан УПД приложен, № оставлен прежний — 12" : "УПД № 77 внесён")).toBeInTheDocument();
    expect(applied[1]).toMatchObject(sent);
    cleanup();
  }
});

it("закрытая отправка: отказ без единого вопроса", async () => {
  show(shipment({ upd_number: "12" }));
  reply = () => json({ detail: "Отправка закрыта или отменена: УПД в неё не внести" }, 422);
  await arrives(read());
  expect(await screen.findByRole("alert")).toHaveTextContent("Отправка закрыта или отменена");
  expect(screen.queryByRole("dialog", { name: /^Заменить/ })).toBeNull();
  expect(applied).toHaveLength(1);
});

it("№ в отправке другой, а коллега за это время внёс дату, равную документу: про № всё равно спрошено", async () => {
  const { update } = show(shipment({ upd_number: "771" }));
  reply = () => json({ detail: "Отгрузка изменилась после загрузки формы" }, 409);
  await arrives(read("772"));
  await screen.findByText("Отгрузка изменилась — данные обновлены, повторите");
  update(shipment({ version: 9, upd_number: "771", upd_date: "2026-12-26" }));
  reply = () => applied.length === 2 ? json({ status: "conflict", current: "771", found: "772" }) : json({ status: "applied", invoice: "", shipment: shipment({ version: 10, upd_number: "771" }) });
  fireEvent.click(screen.getByRole("button", { name: "Внести ещё раз" }));
  const question = await screen.findByRole("dialog", { name: "Заменить № УПД на «772»?" });
  for (const sent of applied) expect(sent).not.toHaveProperty("number"); // «заменить» без вопроса не уходит
  fireEvent.click(within(question).getByRole("button", { name: "Отмена" }));
  expect(await screen.findByText("Скан УПД приложен, № оставлен прежний — 771")).toBeInTheDocument();
  expect(applied[2]).toMatchObject({ number: "keep", asked: "771" });
});

it.each(["+ Страница", "Сканировать заново"])("после чужой правки «%s» не забывает, с чем начали: коллегу всё равно спросят", async (press) => {
  scan.pages = ["a.pdf"];
  const { update } = show(shipment({ upd_date: "2026-12-01" }));
  const started = { upd_type: "БУМАГА", upd_number: "", upd_date: "2026-12-01", upd_url: "" };
  reply = () => json({ detail: "Отгрузка изменилась после загрузки формы" }, 409);
  await arrives(read());
  await screen.findByText("Отгрузка изменилась — данные обновлены, повторите");
  update(shipment({ version: 9, upd_number: "12", upd_date: "2026-12-05", upd_url: "/f-olga" }));
  // «Отмена» в вопросе — тоже не запись
  reply = () => json(HELD);
  fireEvent.click(screen.getByRole("button", { name: "Внести ещё раз" }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: /^Заменить то, что внесли/ })).getByRole("button", { name: "Отмена" }));
  await screen.findByText("Скан не внесён: УПД отправки осталась как есть");
  fireEvent.click(screen.getByRole("button", { name: press }));
  await arrives(read("77", "f12.pdf"));
  expect(await screen.findByRole("dialog", { name: /^Заменить то, что внесли/ })).toBeInTheDocument();
  expect(applied.map((sent) => sent.seen)).toEqual([started, started, started]);
  expect(applied[2]).toMatchObject({ version: 9, scan_file: "f12.pdf" });
  expect(applied[2]).not.toHaveProperty("agreed");
});

const HELD = { status: "held", changes: [
  { field: "type", before: "БЕЗ УПД", after: "БУМАГА", changed: true, by: "Ольга", at: "2026-12-26T14:30:00" },
  { field: "number", before: "12", after: "77", changed: true, by: "Ольга", at: "2026-12-26T14:30:00" },
  { field: "date", before: "2026-12-01", after: "2026-12-26", changed: false, by: "", at: null },
  { field: "file", before: "/f-olga", after: null, changed: true, by: "Пётр", at: "2026-12-26T14:35:00" },
] };

it("«Внести ещё раз» после чужой правки: один вопрос называет каждое значение, кто и когда; «Отмена» ничего не пишет", async () => {
  const { update } = show(shipment({ upd_date: "2026-12-01" }));
  reply = () => json({ detail: "Отгрузка изменилась после загрузки формы" }, 409);
  await arrives(read());
  await screen.findByText("Отгрузка изменилась — данные обновлены, повторите");
  update(shipment({ version: 9, upd_number: "12", upd_date: "2026-12-01", upd_url: "/f-olga" }));
  reply = () => json(HELD);
  fireEvent.click(screen.getByRole("button", { name: "Внести ещё раз" }));
  const question = await screen.findByRole("dialog", { name: "Заменить то, что внесли, пока вы сканировали?" });
  expect(screen.queryByRole("dialog", { name: /Заменить № УПД/ })).toBeNull();
  expect(question).toHaveTextContent("Тип УПД: БЕЗ УПД → БУМАГА · изменено, последняя правка — Ольга, 26.12 14:30");
  expect(question).toHaveTextContent("№: 12 → 77 · изменено, последняя правка — Ольга, 26.12 14:30");
  expect(question).toHaveTextContent("Дата: 01.12.2026 → 26.12.2026Файл"); // эту дату никто не трогал — без имени
  expect(question).toHaveTextContent("Файл: приложенный → этот скан · изменено, последняя правка — Пётр, 26.12 14:35");
  // сервер сверяет с тем, что было, когда начали сканировать
  expect(applied[1]).toMatchObject({ version: 9, seen: { upd_number: "", upd_date: "2026-12-01", upd_url: "" } });
  expect(applied[1]).not.toHaveProperty("agreed");
  fireEvent.click(within(question).getByRole("button", { name: "Отмена" }));
  expect(await screen.findByText("Скан не внесён: УПД отправки осталась как есть")).toBeInTheDocument();
  expect(applied).toHaveLength(2);
  fireEvent.click(screen.getByRole("button", { name: "Внести ещё раз" }));
  reply = () => applied.length === 4 ? json({ status: "applied", invoice: "", shipment: shipment({ version: 10, upd_number: "77" }) }) : json(HELD);
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Заменить то, что внесли, пока вы сканировали?" })).getByRole("button", { name: "Заменить" }));
  expect(await screen.findByText("УПД № 77 внесён")).toBeInTheDocument();
  expect(applied[3]).toMatchObject({ version: 9, agreed: true, number: "replace" });
});

it("вопрос о чужих правках открыт, а окно закрыли: ничего не вносится", async () => {
  const { close } = show();
  reply = () => json(HELD);
  await arrives(read());
  await screen.findByRole("dialog", { name: "Заменить то, что внесли, пока вы сканировали?" });
  cleanup();
  await act(async () => { await Promise.resolve(); });
  expect(applied).toHaveLength(1);
  expect(close).not.toHaveBeenCalled();
});

it("следующая страница: сверяется с тем, что внесла прошлая, а не с пустой отправкой", async () => {
  show();
  await arrives(read());
  await screen.findByText("УПД № 77 внесён");
  await arrives(read("77", "f12.pdf"));
  await waitFor(() => expect(applied).toHaveLength(2));
  expect(applied[1]).toMatchObject({ seen: { upd_number: "77", upd_url: "/f" } });
});

it("среди листов — не УПД: файл приложен, № и дата нет, сказано почему", async () => {
  show(shipment({ upd_number: "12" }));
  const remark = "Лист 2 «счёт.pdf» — не УПД: файл приложен целиком, № и дата из него не внесены";
  reply = () => json({ status: "applied", invoice: "", shipment: shipment({ version: 6, upd_number: "12", upd_url: "/f" }), remark });
  await arrives({ ...read(), foreign: { words: "Лист 2 «счёт.pdf» — не УПД" } } as never);
  expect(await screen.findByText("Скан УПД приложен, № и дата не внесены")).toHaveClass("success-banner");
  expect(screen.getByText(remark).closest(".warning-inline")).toBeInTheDocument();
  expect(screen.queryByText(/№ 77 внесён/)).toBeNull();
  expect(applied).toHaveLength(1);
});

it("окно закрыли, пока документ читался: сканирование остановлено, поздний ответ отправку не трогает", async () => {
  const { close, onApplied } = show();
  fireEvent.click(screen.getByRole("button", { name: "Закрыть окно" }));
  expect(scan.cancel).toHaveBeenCalledOnce();
  expect(close).toHaveBeenCalledOnce();
  cleanup();
  await arrives(read());
  expect(applied).toEqual([]);
  expect(onApplied).not.toHaveBeenCalled();
});

it("409: карточка перечитывает отправку сразу, прочитанное вносится ещё раз поверх свежей версии, без нового скана", async () => {
  const { onStale, update } = show();
  reply = () => json({ detail: "Отгрузка изменилась после загрузки формы" }, 409);
  await arrives(read());
  expect(await screen.findByRole("alert")).toHaveTextContent("Отгрузка изменилась — данные обновлены, повторите");
  expect(onStale).toHaveBeenCalledOnce();
  update(shipment({ version: 9 }));
  reply = () => json({ status: "applied", invoice: "", shipment: shipment({ version: 10, upd_number: "77" }) });
  fireEvent.click(screen.getByRole("button", { name: "Внести ещё раз" }));
  expect(await screen.findByText("УПД № 77 внесён")).toBeInTheDocument();
  expect(applied.map(({ version }) => version)).toEqual([5, 9]);
  expect(screen.queryByRole("button", { name: "Внести ещё раз" })).toBeNull();
});

it("окно закрыли во время «Вношу УПД…»: чем кончилось, говорит карточка — и отказ, и успех", async () => {
  for (const [answer, outcome] of [
    [json({ detail: "Это не файл УПД" }, 422), { error: "УПД со скана: Это не файл УПД" }],
    [json({ status: "applied", invoice: "", shipment: shipment({ version: 6, upd_number: "77" }) }), { done: "УПД № 77 внесён", said: [] }],
  ] as const) {
    let finish: (value: Response) => void = () => undefined;
    reply = () => new Promise<Response>((resolve) => { finish = resolve; });
    const { onLate } = show();
    await arrives(read());
    expect(screen.getByText("Вношу УПД в отправку…")).toBeInTheDocument();
    cleanup();
    finish(answer);
    await waitFor(() => expect(onLate).toHaveBeenCalledWith(outcome, expect.any(Number)));
  }
});

it("сервер отверг документ: его страницы сброшены, «+ Страница» к ним не подклеит; связь пропала — вносим то же ещё раз", async () => {
  scan.pages = ["bad.jpg"];
  show();
  expect(screen.getByRole("button", { name: "+ Страница" })).toBeInTheDocument();
  reply = () => json({ detail: "Это не файл УПД" }, 422);
  await arrives(read());
  expect(await screen.findByRole("alert")).toHaveTextContent("Это не файл УПД. Скан не внесён: следующая страница начнёт документ заново");
  expect(screen.queryByRole("button", { name: "+ Страница" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Сканировать" }));
  expect(scan.from).toHaveBeenCalledWith(true);
  cleanup();
  show();
  reply = () => json({ detail: "сбой" }, 503);
  await arrives(read());
  expect(await screen.findByRole("button", { name: "Внести ещё раз" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "+ Страница" }));
  expect(scan.from).toHaveBeenLastCalledWith(false);
});

it("ответа о скане нет: «Прочитать заново» читает тот же скан, слов приёмки «проведите поставку вручную» нет", async () => {
  scan.lost = { file: "f.pdf", before: [], pages: ["a.pdf", "f.pdf"] };
  scan.statusText = "УПД не распознан за 4 мин — проведите поставку вручную";
  show();
  expect(screen.getByText("УПД не распознан за 4 мин. Скан сохранён")).toBeInTheDocument();
  expect(document.body.textContent).not.toContain("поставку");
  fireEvent.click(screen.getByRole("button", { name: "Прочитать заново" }));
  expect(await screen.findByText("УПД № 77 внесён")).toBeInTheDocument();
  expect(rereads).toEqual([{ file: "f.pdf" }]);
  expect(scan.found).toHaveBeenCalledOnce();
  cleanup();
  // Потерян один лист из начатого документа — он встаёт на своё место среди прочитанных.
  const first = read("77", "a.pdf");
  scan.lost = { file: "f.pdf", before: [first] };
  show();
  fireEvent.click(screen.getByRole("button", { name: "Прочитать заново" }));
  await waitFor(() => expect(scan.resume).toHaveBeenCalledWith([first, expect.objectContaining({ scan_file: "f.pdf" })]));
});

it("без права «Склад» кнопки нет: сказано, что человек может сделать здесь сам", () => {
  setRightsPrincipal({ user: { id: "u", name: "Менеджер", email: "m@test", department: "Продажи" }, roles: [], permissions: { shipping: "edit", scan: "edit" } } as never);
  scan.lost = { file: "f.pdf", before: [] };
  show();
  expect(screen.queryByRole("button", { name: "Прочитать заново" })).toBeNull();
  expect(screen.getByText("Этот скан не прочитан: «Сканировать» или загрузите файл в карточке")).toBeInTheDocument();
  expect(document.body.textContent).not.toContain("кладовщик");
  cleanup();
  scan.pages = ["a.pdf"];
  show();
  expect(screen.getByText("Этот скан не прочитан: «Сканировать заново» или загрузите файл в карточке")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Сканировать заново" })).toBeEnabled();
});
