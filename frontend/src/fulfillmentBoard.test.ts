import { expect, it } from "vitest";
import type { FulfillmentLine, FulfillmentRequest } from "./api";
import {
  absentPositions, arrivalLabel, buildBoard, columnOf, deadlineGroup, dueTone, isOverdue, kbRow, overReportOf, pieceRow, portionable, portionMax, portionPrimary, progressOf, requestMatches, waitingForSupply, workshopStartOf,
} from "./fulfillmentBoardModel";

/* Колонки досок «Запросы на комплектацию» / «Выдача со списанием»: колонка заявки выводится из статуса и строк. «Сегодня» — 7.12.2026. */

const NOW = new Date(2026, 11, 7, 12, 0);
const lot = { id: "lot-1", warehouse: "ЦАР", grn: "FRX.26.0000001", package: "", storage_location: "1F4" };

const line = (id: string, extra: Partial<FulfillmentLine> & Record<string, unknown> = {}): FulfillmentLine => ({
  id, requirement_id: id, article: `A-${id}`, name: `Деталь ${id}`, unit: "шт", requirement: "4", reserved: "0", issued: "0",
  returned_good: "0", defective_returned: "0", defective_missing: "0", consumed: "0", lot: null, ...extra,
});
const bound = (id: string) => line(id, { reserved: "4", lot });
const absent = (id: string) => line(id, { absent_at: "2026-12-05T10:00:00+03:00", absent_by: "Кладовщик" });

let seq = 0;
const request = (status: string, lines: FulfillmentLine[], extra: Partial<FulfillmentRequest> = {}): FulfillmentRequest => {
  seq += 1;
  return {
    id: `r-${seq}`, number: `REQ.26.${String(seq).padStart(7, "0")}`, version: 1, created_at: "2026-12-01T10:00:00+03:00", requester: "Мастер",
    purpose: `663К.1 · КБ${seq} · Жгут`, project: "663К.1", deadline: null, status, kind: "main", handout_location: null, return_location: null,
    fully_reserved: false, lines, ...extra,
  };
};
const column = (mode: "pick" | "give", r: FulfillmentRequest) => columnOf(mode, r, NOW)?.column ?? null;

it("«Запросы на комплектацию»: «Новая» without anything picked is «Не начата», with a lot or «есть, не заведено» it is «Набирается»", () => {
  expect(column("pick", request("Новая", [line("1"), line("2")]))).toBe("notStarted");
  expect(column("pick", request("Новая", [bound("1"), line("2")]))).toBe("picking");
  expect(column("pick", request("Новая", [line("1", { off_book: true }), line("2")]))).toBe("picking");
  expect(column("pick", request("Недоукомплектован", [line("1"), line("2")]))).toBe("picking");
});

it("«Ждёт поставки»: picking request whose every open line is marked «нет на складе», at least one", () => {
  expect(column("pick", request("Недоукомплектован", [bound("1"), absent("2"), absent("3")]))).toBe("waiting");
  expect(column("pick", request("Новая", [absent("1")]))).toBe("waiting");
  // one open line without a mark keeps it in «Набирается»
  expect(column("pick", request("Недоукомплектован", [bound("1"), absent("2"), line("3")]))).toBe("picking");
  // nothing open: not waiting (nothing absent either)
  expect(waitingForSupply(request("Недоукомплектован", [bound("1")]))).toBe(false);
  expect(waitingForSupply(request("Укомплектован", [absent("1")]))).toBe(false);
});

it("«Укомплектован» and «Готов к выдаче» share the last picking column, the second in its own sub-group; the rest is not on the board", () => {
  expect(columnOf("pick", request("Укомплектован", [bound("1")]), NOW)).toEqual({ column: "picked", bucket: "" });
  expect(columnOf("pick", request("Готов к выдаче", [bound("1")]), NOW)).toEqual({ column: "picked", bucket: "handout" });
  for (const status of ["КБ Выдана", "КБ Возвращена", "Готово", "Отменена"]) expect(column("pick", request(status, [bound("1")]))).toBeNull();
});

it("«Выдача со списанием»: five columns by status; picking is a context column with its three sub-groups", () => {
  expect(columnOf("give", request("Укомплектован", [bound("1")]), NOW)).toEqual({ column: "toIssue", bucket: "" });
  expect(column("give", request("Готов к выдаче", [bound("1")]))).toBe("toIssue");
  expect(column("give", request("КБ Выдана", [bound("1")]))).toBe("inShop");
  expect(column("give", request("КБ Возвращена", [bound("1")]))).toBe("returned");
  expect(column("give", request("Отменена", [bound("1")]))).toBeNull();
  expect(columnOf("give", request("Недоукомплектован", [bound("1"), line("2")]), NOW)).toEqual({ column: "picking", bucket: "part" });
  expect(columnOf("give", request("Недоукомплектован", [bound("1"), absent("2"), line("3")]), NOW)?.bucket).toBe("part");
  expect(columnOf("give", request("Недоукомплектован", [line("1"), line("2")]), NOW)).toEqual({ column: "picking", bucket: "soon" });
  expect(columnOf("give", request("Новая", [line("1"), line("2")]), NOW)).toEqual({ column: "picking", bucket: "idle" });
  // a lot on every line: nothing is waiting, so nothing to «выдать часть»
  expect(columnOf("give", request("Новая", [bound("1"), bound("2")]), NOW)?.bucket).toBe("soon");
});

it("«Закрыто» keeps «Готово» for 30 days by the close date", () => {
  expect(column("give", request("Готово", [bound("1")], { at_closed: "2026-11-20T10:00:00+03:00" }))).toBe("closed");
  expect(column("give", request("Готово", [bound("1")], { at_closed: "2026-11-07T10:00:00+03:00" }))).toBe("closed");
  expect(column("give", request("Готово", [bound("1")], { at_closed: "2026-11-06T10:00:00+03:00" }))).toBeNull();
  expect(column("give", request("Готово", [bound("1")], { at_closed: null }))).toBeNull();
});

it("a card is a project in a column: requests of one project merge, a request without a project stands alone, sub-groups do not merge", () => {
  const a = request("Новая", [line("1")], { purpose: "663К.1 · КБ2 · Жгут", deadline: "2026-12-12" });
  const b = request("Новая", [line("2")], { purpose: "663К.1 · КБ1 · Жгут", deadline: "2026-12-09" });
  const c = request("Новая", [line("3")], { purpose: "ручная заявка", project: "", deadline: "2026-12-08" });
  const d = request("Укомплектован", [bound("4")], { purpose: "663К.1 · КБ3 · Жгут" });
  const e = request("Готов к выдаче", [bound("5")], { purpose: "663К.1 · КБ4 · Жгут" });
  const board = buildBoard("pick", [a, b, c, d, e], NOW);
  const notStarted = board.notStarted;
  expect(notStarted.map((card) => card.title)).toEqual([c.number, "663К.1"]);
  expect(notStarted[1].requests.map((r) => r.id)).toEqual([b.id, a.id]); // КБ1 before КБ2
  expect(notStarted[1].deadline).toBe("2026-12-09");
  expect(board.picked.map((card) => card.bucket).sort()).toEqual(["", "handout"]);
});

it("cards of a column go by the earliest deadline, no deadline last", () => {
  const late = request("Новая", [line("1")], { project: "Б", purpose: "Б · КБ1", deadline: "2026-12-20" });
  const none = request("Новая", [line("2")], { project: "А", purpose: "А · КБ1", deadline: null });
  const soon = request("Новая", [line("3")], { project: "В", purpose: "В · КБ1", deadline: "2026-12-08T00:00:00+03:00" });
  expect(buildBoard("pick", [late, none, soon], NOW).notStarted.map((card) => card.title)).toEqual(["В", "Б", "А"]);
});

it("deadline groups: overdue, next 3 days (today included), later; no deadline is «Позже»", () => {
  expect(deadlineGroup("2026-12-06", NOW)).toBe("overdue");
  expect(deadlineGroup("2026-12-07", NOW)).toBe("near");
  expect(deadlineGroup("2026-12-10", NOW)).toBe("near");
  expect(deadlineGroup("2026-12-11", NOW)).toBe("later");
  expect(deadlineGroup(null, NOW)).toBe("later");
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

it("«Выдана частично»: in the give board it sits in «В цехе», in the pick board it is still being picked", () => {
  const partly = portioned("Выдана частично");
  expect(column("give", partly)).toBe("inShop");
  expect(column("pick", partly)).toBe("picking");
  const board = buildBoard("give", [partly, portioned("Укомплектован")], NOW);
  expect(board.inShop).toHaveLength(1);
  expect(board.toIssue).toHaveLength(1);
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
  expect(workshopStartOf([request("Новая", [line("1")], { workshop_start: start("2026-12-09T08:00:00+03:00") }),
    request("Новая", [line("1")], { workshop_start: start("2026-12-08T08:00:00+03:00") })])).toBe("2026-12-08T08:00:00+03:00");
  expect(workshopStartOf([request("Новая", [line("1")], { workshop_start: start(null) }), request("Новая", [line("1")], { workshop_start: null })])).toBe("");
});

it("«Ждёт поставки»: подпись прихода — ожидаемая дата, план, просрочка или «срок не известен»", () => {
  const source = "ЗК-7";
  expect(arrivalLabel({ date: "2026-12-15", kind: "expected", source }, NOW)).toEqual({ text: "приход ~15.12", late: false, title: "Ожидаемая поставка по ЗК-7" });
  expect(arrivalLabel({ date: "2026-12-20", kind: "planned", source: null }, NOW)).toMatchObject({ text: "план ~20.12", late: false, title: "Ожидаемая поставка" });
  expect(arrivalLabel({ date: "2026-12-05", kind: "expected", source }, NOW)).toMatchObject({ text: "приход просрочен 05.12", late: true });
  expect(arrivalLabel({ date: "2026-12-05", kind: "planned", source: null }, NOW)).toMatchObject({ text: "план просрочен 05.12", late: true });
  expect(arrivalLabel({ date: "2026-12-07", kind: "expected", source }, NOW)).toMatchObject({ late: false });
  expect(arrivalLabel(null, NOW)).toEqual({ text: "срок не известен", late: false, title: "" });
  expect(arrivalLabel(undefined, NOW).text).toBe("срок не известен");
});

it("«Ждёт поставки»: у сгруппированной позиции берётся ближайший приход, ожидаемая дата важнее плановой", () => {
  const first = line("1", { article: "X", name: "Втулка", absent_at: "2026-12-05T10:00:00+03:00", arrival: { date: "2026-12-20", kind: "expected", source: "ЗК-1" } });
  const second = line("2", { article: "X", name: "Втулка", absent_at: "2026-12-05T10:00:00+03:00", arrival: { date: "2026-12-12", kind: "expected", source: "ЗК-2" } });
  const planned = line("3", { article: "X", name: "Втулка", absent_at: "2026-12-05T10:00:00+03:00", arrival: { date: "2026-12-09", kind: "planned", source: null } });
  const none = line("4", { absent_at: "2026-12-05T10:00:00+03:00" });
  const [group, other] = absentPositions([request("Новая", [first, planned]), request("Новая", [second, none])]);
  expect(group.arrival).toEqual({ date: "2026-12-12", kind: "expected", source: "ЗК-2" });
  expect(other.arrival).toBeNull();
});
