import { expect, it } from "vitest";
import type { FulfillmentLine, FulfillmentRequest } from "./api";
import cases from "./fulfillmentColumn.cases.json";
import { buildBoard, columnOf, countedOf } from "./fulfillmentBoardModel";
import type { ShortageLine } from "./fulfillmentShortageApi";
import { restOf, shortageFit, shortageTable, shortageText } from "./fulfillmentShortageModel";

/* Общий список «Ждёт поставки»: сложить строки сервера по детали и проекту. «Сегодня» — 7.12.2026. */
const NOW = new Date("2026-12-07T12:00:00+01:00");
const request = (id: string, project: string, deadline: string | null, extra: Partial<FulfillmentRequest> = {}) => ({
  id, number: `REQ.26.000000${id}`, version: 1, created_at: "2026-12-01T10:00:00+01:00", purpose: `${project} · КБ${id} · Жгут`, project, deadline, status: "Недоукомплектован", kind: "main", lines: [], ...extra,
}) as unknown as FulfillmentRequest;
const lacks = (request_id: string, article: string, quantity: string, extra: Partial<ShortageLine> = {}): ShortageLine => ({
  request_id, line_id: `${request_id}-${article}`, item: `${article}|${extra.colour ?? ""}|${extra.unit ?? "шт"}`, article, name: `Деталь ${article}`, colour: "", unit: "шт", quantity, ...extra });

it.each(cases)("the column of a request and whether the list counts it, as the server does: $name", ({ status, lines, column, counted }) => {
  const own = (lines as Array<{ lot?: boolean; off_book?: boolean; absent?: boolean }>).map((line, index) => ({
    id: String(index), article: "A", name: "A", unit: "шт", requirement: "1", reserved: line.lot ? "1" : "0", issued: "0", off_book: line.off_book ?? false,
    absent_at: line.absent ? "2026-12-01T10:00:00+01:00" : null, lot: line.lot ? { id: "l", warehouse: "ЦАР", grn: "FRX.26.0000001", package: "", storage_location: "" } : null })) as unknown as FulfillmentLine[];
  const one = request("1", "1К.1", null, { status, lines: own });
  expect(columnOf(one, NOW)?.column).toBe(column);
  expect(countedOf(buildBoard([one], NOW))).toEqual(counted ? [one] : []);
});

const requests = [request("1", "713К.4", "2026-12-20"), request("2", "614К.1", "2026-12-01"), request("3", "708К.2", "2026-12-09"), request("4", "713К.4", "2026-12-12"), request("5", "9К.1", null)];

it("projects stand by the earliest deadline, no deadline last; a project's requests are one column, its first one is opened", () => {
  const table = shortageTable([lacks("2", "SMA", "70"), lacks("3", "SMA", "50"), lacks("4", "SMA", "30"), lacks("1", "SMA", "50"), lacks("5", "SMA", "1,5".replace(",", "."))], requests, NOW);
  expect(table.projects.map((item) => [item.title, item.day, item.tone])).toEqual([
    ["614К.1", "2026-12-01", "late"], ["708К.2", "2026-12-09", "soon"], ["713К.4", "2026-12-12", ""], ["9К.1", "", ""]]);
  const [row] = table.rows;
  expect([row.total, [...row.cells].map(([key, cell]) => [key, cell.quantity, cell.request.id])]).toEqual([
    201.5, [["614К.1", 70, "2"], ["708К.2", 50, "3"], ["713К.4", 80, "4"], ["9К.1", 1.5, "5"]]]);
});

it("rows: a unit's rows together, more lacking first; colours and units are never summed; what is not on the board is left out", () => {
  const { rows } = shortageTable([
    lacks("1", "НВ-4 0,5", "400", { colour: "красный", unit: "м" }), lacks("1", "НВ-4 0,5", "90", { colour: "синий", unit: "м" }),
    lacks("1", "PHR-6", "20"), lacks("2", "PHR-6", "100"), lacks("2", "SMA", "200"), lacks("2", "XHP-10", "20"), lacks("2", "XHP-4", "20"), lacks("gone", "SMA", "7"), lacks("2", "НОЛЬ", "0")], requests, NOW);
  expect(rows.map((row) => [row.article, row.colour, row.total, row.unit])).toEqual([
    ["SMA", "", 200, "шт"], ["PHR-6", "", 120, "шт"], ["XHP-4", "", 20, "шт"], ["XHP-10", "", 20, "шт"], ["НВ-4 0,5", "красный", 400, "м"], ["НВ-4 0,5", "синий", 90, "м"]]);
});

it("a request without a project is a column by its purpose", () => {
  const manual = request("6", "", "2026-12-20", { purpose: "708К.9 / КБ1" });
  expect(shortageTable([lacks("6", "SMA", "1")], [manual], NOW).projects.map((item) => item.title)).toEqual(["708К.9"]);
});

it("the copied text is a table: every project, a comma in decimals, an empty cell where nothing lacks, no line breaks inside", () => {
  const table = shortageTable([lacks("2", "SMA", "70", { name: "Разъём\tSMA\n вилка" }), lacks("5", "НВ4", "4.5", { unit: "м", name: "Провод" })], requests, NOW);
  expect(shortageText(table, "поиск «614»,\tПросрочено").split("\n")).toEqual(["Отбор: поиск «614», Просрочено", ...shortageText(table).split("\n")]);
  expect(shortageText(table)).toBe([
    "Артикул\tНаименование\tЕд.\tВсего\t614К.1 (01.12)\t9К.1", "НВ4\tПровод\tм\t4,5\t\t4,5", "SMA\tРазъём SMA вилка\tшт\t70\t70\t"].join("\n"));
});

/* «Прочие»: строка складывается в «Всего» на глаз при любой ширине. */
const grid = (projects: number) => {
  const many = Array.from({ length: projects }, (_, index) => request(String(index), `${700 + index}К.${index % 5}`, `2027-01-${String(index + 1).padStart(2, "0")}`));
  return shortageTable(many.flatMap((item, index) => ["SMA", "PHR", "НВ4"].filter((_, row) => (index * 7 + row * 5) % 3).map((article) => lacks(item.id, article, String(10 + index * 3.5)))), many, NOW);
};
it.each([330, 346, 396, 528, 748, 1200])("a block of %i px: everything fits without a sideways scroll, visible cells and «прочие» make «Всего»", (box) => {
  for (const count of [1, 2, 3, 5, 6, 7, 12]) {
    const table = grid(count);
    const fit = shortageFit(box, table, false);
    const hidden = table.projects.slice(fit.shown);
    expect(fit.shown).toBeLessThanOrEqual(6);
    expect(fit.shown).toBeGreaterThan(0);
    expect(fit.item).toBeGreaterThanOrEqual(Math.max(126, Math.floor(box * 0.34)));
    expect(fit.item + fit.total + fit.column * (fit.shown + (hidden.length ? 1 : 0))).toBeLessThanOrEqual(box);
    for (const row of table.rows) expect(table.projects.slice(0, fit.shown).reduce((sum, project) => sum + (row.cells.get(project.key)?.quantity ?? 0), restOf(row, hidden))).toBeCloseTo(row.total, 6);
    // Раскрыто: все проекты, столбцы целые.
    const open = shortageFit(box, table, true);
    expect(open.shown).toBe(count);
    const slots = (box - open.item - open.total) / open.column;
    if (slots < count) expect(slots - Math.floor(slots + 0.001)).toBeLessThan(0.02);
  }
});

it("columns are as wide as their longest number or project, a long title is cut and does not push the others out", () => {
  const wide = shortageTable([lacks("6", "SMA", "123456.5"), lacks("1", "SMA", "2")], [request("6", "", "2026-12-20", { purpose: "Ремонт стенда измерений" }), requests[0]], NOW);
  expect(shortageFit(748, wide, false)).toMatchObject({ column: 92, total: 94 });
  expect(shortageFit(748, grid(2), false)).toMatchObject({ column: 51, total: 64 });
});
