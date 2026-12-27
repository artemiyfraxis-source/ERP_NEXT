import { expect, it } from "vitest";
import type { FulfillmentLine, FulfillmentRequest } from "./api";
import {
  foundPositions, positionsText, startGroup, purposeTitle, absentPositions, arrivalLabel, buildBoard, columnOf, customerMatches, customerOf, customerOptions, NO_CUSTOMER, dueTone, isOverdue, kbRow, overReportOf, pieceRow, portionable, portionMax, portionPrimary, progressOf, requestMatches, stateWord, waitingForSupply, workshopStartOf,
} from "./fulfillmentBoardModel";

/* Колонки доски «Комплектация и выдача»: колонка заявки выводится из статуса и строк. «Сегодня» — 7.12.2026. */

const NOW = new Date("2026-12-07T12:00:00+01:00");
const lot = { id: "lot-1", warehouse: "ЦАР", grn: "FRX.26.0000001", package: "", storage_location: "1F4" };

const line = (id: string, extra: Partial<FulfillmentLine> & Record<string, unknown> = {}): FulfillmentLine => ({
  id, requirement_id: id, article: `A-${id}`, name: `Деталь ${id}`, unit: "шт", requirement: "4", reserved: "0", issued: "0",
  returned_good: "0", defective_returned: "0", defective_missing: "0", consumed: "0", lot: null, ...extra,
});
const bound = (id: string) => line(id, { reserved: "4", lot });
const absent = (id: string) => line(id, { absent_at: "2026-12-05T10:00:00+01:00", absent_by: "Кладовщик" });

let seq = 0;
const request = (status: string, lines: FulfillmentLine[], extra: Partial<FulfillmentRequest> = {}): FulfillmentRequest => {
  seq += 1;
  return {
    id: `r-${seq}`, number: `REQ.26.${String(seq).padStart(7, "0")}`, version: 1, created_at: "2026-12-01T10:00:00+01:00", requester: "Мастер",
    purpose: `663К.1 · КБ${seq} · Жгут`, project: "663К.1", deadline: null, status, kind: "main", handout_location: null, return_location: null,
    fully_reserved: false, lines, ...extra,
  };
};
const column = (r: FulfillmentRequest) => columnOf(r, NOW)?.column ?? null;

it("«Новая» without anything picked is «Не начата», with a lot or «есть, не заведено» it is «Набирается»", () => {
  expect(column(request("Новая", [line("1"), line("2")]))).toBe("notStarted");
  expect(column(request("Новая", [bound("1"), line("2")]))).toBe("picking");
  expect(column(request("Новая", [line("1", { off_book: true }), line("2")]))).toBe("picking");
  expect(column(request("Недоукомплектован", [line("1"), line("2")]))).toBe("picking");
});

it("«Ждёт поставки»: picking request whose every open line is marked «нет на складе», at least one", () => {
  expect(column(request("Недоукомплектован", [bound("1"), absent("2"), absent("3")]))).toBe("waiting");
  expect(column(request("Новая", [absent("1")]))).toBe("waiting");
  // one open line without a mark keeps it in «Набирается»
  expect(column(request("Недоукомплектован", [bound("1"), absent("2"), line("3")]))).toBe("picking");
  // nothing open: not waiting (nothing absent either)
  expect(waitingForSupply(request("Недоукомплектован", [bound("1")]))).toBe(false);
  expect(waitingForSupply(request("Укомплектован", [absent("1")]))).toBe(false);
});

it("«Укомплектован» and «Готов к выдаче» are «К выдаче»; «Выдана частично» stays «К выдаче»; legacy «КБ Выдана» / «КБ Возвращена» are «Закрыто»; «Отменена» is not on the board", () => {
  expect(columnOf(request("Укомплектован", [bound("1")]), NOW)).toEqual({ column: "toIssue" });
  expect(column(request("Готов к выдаче", [bound("1")]))).toBe("toIssue");
  expect(column(request("КБ Выдана", [bound("1")]))).toBe("closed");
  expect(column(request("КБ Возвращена", [bound("1")]))).toBe("closed");
  expect(column(request("Выдана частично", [bound("1")]))).toBe("toIssue");
  expect(column(request("Готово", [bound("1")], { at_closed: "2026-12-07T10:00:00+01:00" }))).toBe("closed");
  expect(column(request("Отменена", [bound("1")]))).toBeNull();
  // picking sub-groups are gone: any request still being picked sits in its column
  expect(column(request("Недоукомплектован", [bound("1"), line("2")]))).toBe("picking");
  expect(column(request("Недоукомплектован", [line("1"), line("2")]))).toBe("picking");
  expect(column(request("Новая", [bound("1"), bound("2")]))).toBe("picking");
});

it("«Закрыто» keeps «Готово» for 30 days by the close date", () => {
  expect(column(request("Готово", [bound("1")], { at_closed: "2026-11-20T10:00:00+01:00" }))).toBe("closed");
  expect(column(request("Готово", [bound("1")], { at_closed: "2026-11-07T10:00:00+01:00" }))).toBe("closed");
  expect(column(request("Готово", [bound("1")], { at_closed: "2026-11-06T10:00:00+01:00" }))).toBeNull();
  expect(column(request("Готово", [bound("1")], { at_closed: null }))).toBeNull();
});

it("a card is a project in a column: requests of one project merge, a request without a project stands alone, one column", () => {
  const a = request("Новая", [line("1")], { purpose: "663К.1 · КБ2 · Жгут", deadline: "2026-12-12" });
  const b = request("Новая", [line("2")], { purpose: "663К.1 · КБ1 · Жгут", deadline: "2026-12-09" });
  const c = request("Новая", [line("3")], { purpose: "ручная заявка", project: "", deadline: "2026-12-08" });
  const d = request("Укомплектован", [bound("4")], { purpose: "663К.1 · КБ3 · Жгут" });
  const e = request("Готов к выдаче", [bound("5")], { purpose: "663К.1 · КБ4 · Жгут" });
  const board = buildBoard([a, b, c, d, e], NOW);
  const notStarted = board.notStarted;
  // «проект · КБ» (обход 09.12); заявка без проекта — по назначению, а не номером.
  expect(notStarted.map((card) => card.title)).toEqual(["ручная заявка", "663К.1 · КБ1, КБ2"]);
  expect(notStarted[1].requests.map((r) => r.id)).toEqual([b.id, a.id]); // КБ1 before КБ2
  expect(notStarted[1].deadline).toBe("2026-12-09");
  expect(board.toIssue.map((card) => card.requests.length)).toEqual([2]); // «Укомплектован» and «Готов к выдаче» of one project are one card
});

it("cards of a column go by the earliest deadline, no deadline last", () => {
  const late = request("Новая", [line("1")], { project: "Б", purpose: "Б · КБ1", deadline: "2026-12-20" });
  const none = request("Новая", [line("2")], { project: "А", purpose: "А · КБ1", deadline: null });
  const soon = request("Новая", [line("3")], { project: "В", purpose: "В · КБ1", deadline: "2026-12-08T00:00:00+01:00" });
  expect(buildBoard([late, none, soon], NOW).notStarted.map((card) => card.title)).toEqual(["В · КБ1", "Б · КБ1", "А · КБ1"]);
});

it("the deadline chip is red when past and amber within two days", () => {
  expect(dueTone("2026-12-06", NOW)).toBe("late");
  expect(dueTone("2026-12-07", NOW)).toBe("soon");
  expect(dueTone("2026-12-09", NOW)).toBe("soon");
  expect(dueTone("2026-12-10", NOW)).toBe("");
  expect(dueTone(null, NOW)).toBe("");
  expect(isOverdue(request("Новая", [line("1")], { deadline: "2026-12-01" }), NOW)).toBe(true);
  expect(isOverdue(request("КБ Выдана", [bound("1")], { deadline: "2026-12-01" }), NOW)).toBe(false);
});

it("КБ row: closed / total, waiting for ГРН and «нет на складе» are counted apart", () => {
  const row = kbRow(request("Недоукомплектован", [bound("1"), bound("2"), line("3"), absent("4"), absent("5")]));
  expect(row).toMatchObject({ total: 5, done: 2, waiting: 1, absent: 2 });
  const progress = progressOf([request("Недоукомплектован", [bound("1"), absent("2")]), request("Недоукомплектован", [bound("3"), bound("4")])]);
  expect(progress).toEqual({ total: 4, done: 3, absent: 1 });
});

it("search finds a request by number, КБ, requester, line article or name and ГРН", () => {
  const r = request("Новая", [bound("1")], { requester: "Иванов" });
  expect(requestMatches(r, "")).toBe(true);
  expect(requestMatches(r, "иванов")).toBe(true);
  expect(requestMatches(r, "A-1")).toBe(true);
  expect(requestMatches(r, "деталь 1")).toBe(true);
  expect(requestMatches(r, "FRX.26.0000001")).toBe(true);
  expect(requestMatches(r, r.number)).toBe(true);
  expect(requestMatches(r, "нетакого")).toBe(false);
});

const portioned = (status: string, extra: Partial<FulfillmentRequest> = {}) =>
  request(status, [bound("1")], { kb_quantity: 60, pieces_issued: 20, pieces_waived: 0, pieces_covered: 40, pieces_left: 40, ready_pieces: 12, over_reported: 0, ...extra });

it("«Выдана частично» sits in «К выдаче»; the board has five columns", () => {
  const partly = portioned("Выдана частично");
  expect(column(partly)).toBe("toIssue");
  const board = buildBoard([partly, portioned("Укомплектован")], NOW);
  expect(board.toIssue).toHaveLength(1);
  expect(Object.keys(board)).toEqual(["notStarted", "picking", "waiting", "toIssue", "closed"]);
});

it("portion: pieces to issue now = covered minus issued, only for a КБ with a quantity and a status the server takes", () => {
  expect(portionMax(portioned("Укомплектован"))).toBe(20);
  expect(portionMax(portioned("Выдана частично", { pieces_covered: 20 }))).toBe(0);
  expect(portionMax(portioned("КБ Выдана"))).toBe(0);
  expect(portionMax(request("Укомплектован", [bound("1")]))).toBe(0); // no kb_quantity: only whole
  expect(portionable(portioned("Недоукомплектован"))).toBe(true);
  expect(portionPrimary(portioned("Недоукомплектован"))).toBe(false);
  expect(portionPrimary(portioned("Готов к выдаче"))).toBe(true);
  expect(portionPrimary(portioned("Выдана частично"))).toBe(true);
});

it("piece row and over-report: shown only with a КБ quantity; over-report never negative", () => {
  expect(pieceRow(request("КБ Выдана", [bound("1")]))).toBeNull();
  expect(pieceRow(portioned("Выдана частично"))).toMatchObject({ total: 60, issued: 20, covered: 40, delivered: 12 });
  expect(pieceRow(portioned("Выдана частично", { ready_pieces: null }))?.delivered).toBeNull();
  expect(overReportOf(portioned("Выдана частично", { over_reported: 3 }))).toBe(3);
  expect(overReportOf(portioned("Выдана частично", { over_reported: null }))).toBe(0);
  expect(overReportOf(portioned("Выдана частично", { over_reported: -2 }))).toBe(0);
});

it("workshopStartOf: the earliest planned start of the project's КБ; none without a task date", () => {
  const start = (planned: string | null) => ({ planned_start: planned, task_id: "t", task_number: "ПЗ-1" });
  expect(workshopStartOf([request("Новая", [line("1")], { workshop_start: start("2026-12-09T08:00:00+01:00") }),
    request("Новая", [line("1")], { workshop_start: start("2026-12-08T08:00:00+01:00") })])).toBe("2026-12-08T08:00:00+01:00");
  expect(workshopStartOf([request("Новая", [line("1")], { workshop_start: start(null) }), request("Новая", [line("1")], { workshop_start: null })])).toBe("");
});

it("«Ждёт поставки»: подпись прихода — ожидаемая дата, план, «срок прошёл» или «срок не известен»", () => {
  const source = "ЗК-7";
  expect(arrivalLabel({ date: "2026-12-15", kind: "expected", source })).toEqual({ text: "приход ~15.12", late: false, title: "Ожидаемая поставка по ЗК-7" });
  expect(arrivalLabel({ date: "2026-12-20", kind: "planned", source: null })).toMatchObject({ text: "план ~20.12", late: false, title: "Ожидаемая поставка" });
  // Просрочено — решение сервера (день цеха): пометка, не ожидание.
  expect(arrivalLabel({ date: "2026-10-21", kind: "expected", source, overdue: true })).toMatchObject({ text: "срок прошёл 21.10", late: true });
  expect(arrivalLabel({ date: "2026-10-21", kind: "planned", source: null, overdue: true })).toMatchObject({ text: "срок прошёл 21.10", late: true });
  expect(arrivalLabel(null)).toEqual({ text: "срок не известен", late: false, title: "" });
  expect(arrivalLabel(undefined).text).toBe("срок не известен");
});

it("«Ждёт поставки»: дата позиции — ближайшая не из прошлого; просроченная только если других нет; без отметки «нет на складе» не считается", () => {
  const mark = { absent_at: "2026-12-05T10:00:00+01:00" };
  const past = line("1", { article: "X", name: "Втулка", ...mark, arrival: { date: "2026-10-21", kind: "expected", source: "ЗК-0", overdue: true } });
  const future = line("2", { article: "X", name: "Втулка", ...mark, arrival: { date: "2026-12-20", kind: "expected", source: "ЗК-1" } });
  const later = line("3", { article: "X", name: "Втулка", ...mark, arrival: { date: "2026-12-25", kind: "expected", source: "ЗК-2" } });
  const unmarked = line("4", { article: "X", name: "Втулка", arrival: { date: "2026-12-09", kind: "expected", source: "ЗК-3" } });
  const olderPast = line("5", { article: "Y", name: "Гайка", ...mark, arrival: { date: "2026-09-01", kind: "expected", source: "ЗК-4", overdue: true } });
  const newerPast = line("6", { article: "Y", name: "Гайка", ...mark, arrival: { date: "2026-10-21", kind: "expected", source: "ЗК-5", overdue: true } });
  const [x, y] = absentPositions([request("Новая", [past, unmarked]), request("Новая", [later, future])].concat(request("Новая", [olderPast, newerPast])));
  expect(x.arrival).toMatchObject({ date: "2026-12-20", source: "ЗК-1" });
  expect(y.arrival).toMatchObject({ date: "2026-10-21", overdue: true });
  const [only] = absentPositions([request("Новая", [past, unmarked])]);
  expect(only.arrival).toMatchObject({ date: "2026-10-21", overdue: true });
});

it("«Заказчик»: без заказчика — отдельный пункт, список по алфавиту, выбранный остаётся; пустой выбор пропускает всё", () => {
  const a = request("Новая", [line("1")], { customer: "ООО Ромашка" });
  const b = request("Новая", [line("2")], { customer: "АО Альфа" });
  const c = request("Новая", [line("3")], { customer: "" });
  const d = request("Новая", [line("4")]);
  expect(customerOf(c)).toBe(NO_CUSTOMER);
  expect(customerOf(d)).toBe(NO_CUSTOMER);
  expect(customerOptions([a, b, c, d])).toEqual(["АО Альфа", "ООО Ромашка", NO_CUSTOMER]);
  expect(customerOptions([a], "АО Альфа")).toEqual(["АО Альфа", "ООО Ромашка"]);
  expect([a, b, c, d].filter((item) => customerMatches(item, ""))).toHaveLength(4);
  expect([a, b, c, d].filter((item) => customerMatches(item, "ООО Ромашка"))).toEqual([a]);
  expect([a, b, c, d].filter((item) => customerMatches(item, NO_CUSTOMER))).toEqual([c, d]);
});

it("«Ждёт поставки»: у сгруппированной позиции берётся ближайший приход, ожидаемая дата важнее плановой", () => {
  const first = line("1", { article: "X", name: "Втулка", absent_at: "2026-12-05T10:00:00+01:00", arrival: { date: "2026-12-20", kind: "expected", source: "ЗК-1" } });
  const second = line("2", { article: "X", name: "Втулка", absent_at: "2026-12-05T10:00:00+01:00", arrival: { date: "2026-12-12", kind: "expected", source: "ЗК-2" } });
  const planned = line("3", { article: "X", name: "Втулка", absent_at: "2026-12-05T10:00:00+01:00", arrival: { date: "2026-12-09", kind: "planned", source: null } });
  const none = line("4", { absent_at: "2026-12-05T10:00:00+01:00" });
  const [group, other] = absentPositions([request("Новая", [first, planned]), request("Новая", [second, none])]);
  expect(group.arrival).toEqual({ date: "2026-12-12", kind: "expected", source: "ЗК-2" });
  expect(other.arrival).toBeNull();
});

it("says one word for one state on the board, in the window and in the archive (обход склада 09.12)", () => {
  const word = (r: FulfillmentRequest) => stateWord(r, NOW);
  expect(word(request("Новая", [line("1")]))).toBe("Не начата");
  expect(word(request("Недоукомплектован", [bound("1"), line("2")]))).toBe("Набирается");
  expect(word(request("Недоукомплектован", [bound("1"), absent("2")]))).toBe("Ждёт поставки");
  expect(word(request("Готов к выдаче", [bound("1")]))).toBe("К выдаче");
  expect(word(request("Готово", [bound("1")], { at_closed: "2026-12-06T10:00:00+01:00" }))).toBe("Закрыто");
  // Старше 30 дней — в архиве, слово то же; старая «КБ Выдана» — тоже «Закрыто».
  expect(word(request("Готово", [bound("1")], { at_closed: "2026-09-01T10:00:00+02:00" }))).toBe("Закрыто");
  expect(word(request("КБ Выдана", [bound("1")]))).toBe("Закрыто");
  expect(word(request("Отменена", [line("1")]))).toBe("Отменена");
});

it("titles a request without a project by its purpose «проект / КБ», never by its number twice (обход 09.12)", () => {
  expect(purposeTitle(request("Новая", [line("1")], { purpose: "614К.1 / КБ2", project: "" }))).toBe("614К.1 · КБ2");
  expect(purposeTitle(request("Новая", [line("1")], { purpose: "614К.1 КБ-1", project: "" }))).toBe("614К.1 · КБ1");
  expect(purposeTitle(request("Новая", [line("1")], { purpose: "Ремонт стенда", project: "" }))).toBe("Ремонт стенда");
  const kbOnly = request("Новая", [line("1")], { purpose: "КБ1", project: "" });
  expect(purposeTitle(kbOnly)).toBe(`${kbOnly.number} · КБ1`);
  const bare = request("Новая", [line("1")], { purpose: "", project: "" });
  expect(purposeTitle(bare)).toBe(bare.number);
  // Пять КБ одного проекта — числом.
  const many = ["КБ1", "КБ2", "КБ3", "КБ4"].map((kb, index) => request("Новая", [line(String(index))], { purpose: `663К.1 · ${kb} · Жгут` }));
  expect(buildBoard(many, NOW).notStarted.map((card) => card.title)).toEqual(["663К.1 · 4 КБ"]);
});

it("the group of a card: no shop date goes by the deadline — today and in 2 days above, the rest «Дата цеха не задана» (KIT-20)", () => {
  const group = (deadline: string | null, start?: string) => startGroup(buildBoard([request("Новая", [line("1")], { deadline, workshop_start: start ? { planned_start: `${start}T08:00:00+01:00`, task_id: "t", task_number: "ПЗ-1" } : null })], NOW).notStarted[0], NOW);
  expect([group("2026-12-06"), group("2026-12-07"), group("2026-12-09"), group("2026-12-10"), group("2026-12-17"), group(null)]).toEqual(["overdue", "due", "due", "undated", "undated", "undated"]);
  // Дата цеха есть: цех ждёт — раньше срока; срок в два дня — раньше дальнего начала цеха.
  expect([group("2026-12-08", "2026-12-07"), group("2026-12-09", "2026-12-20"), group("2026-12-30", "2026-12-10"), group("2026-12-30", "2026-12-11"), group(null, "2026-12-20")]).toEqual(["wait", "due", "near", "later", "later"]);
});

it("counts are in positions: lots only when their number differs; found — full and partial positions", () => {
  const other = { ...lot, id: "lot-2" };
  const twin = { article: "A-1", name: "Деталь 1" };
  expect(positionsText([bound("1")])).toMatch(/^1\s*позиция$/);
  expect(positionsText([bound("1"), line("1b", { ...twin, lot: other })])).toMatch(/^1\s*позиция, 2\s*партии$/);
  expect(positionsText([line("1"), line("2")])).toMatch(/^2\s*позиции$/);
  const r = request("Новая", [line("1"), line("1b", twin), line("2"), line("3"), line("3b", { article: "A-3", name: "Деталь 3" }), bound("4")]);
  expect(foundPositions([r], ["1", "1b", "2", "3", "4", "чужая"])).toEqual({ full: 2, partial: 1 });
  expect(foundPositions([r], [])).toEqual({ full: 0, partial: 0 });
});
