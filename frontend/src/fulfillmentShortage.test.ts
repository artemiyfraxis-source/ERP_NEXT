import { expect, it } from "vitest";
import type { FulfillmentLine, FulfillmentRequest } from "./api";
import cases from "./fulfillmentColumn.cases.json";
import { columnOf } from "./fulfillmentBoardModel";
import type { ShortageLine } from "./fulfillmentShortageApi";
import { shortageTable, shortageText } from "./fulfillmentShortageModel";

/* Общий список «Ждёт поставки»: сложить строки сервера по детали и проекту. «Сегодня» — 7.12.2026. */
const NOW = new Date("2026-12-07T12:00:00+01:00");
const request = (id: string, project: string, deadline: string | null, extra: Partial<FulfillmentRequest> = {}) => ({
  id, number: `REQ.26.000000${id}`, version: 1, created_at: "2026-12-01T10:00:00+01:00", purpose: `${project} · КБ${id} · Жгут`, project, deadline, status: "Недоукомплектован", kind: "main", lines: [], ...extra,
}) as unknown as FulfillmentRequest;
const lacks = (request_id: string, article: string, quantity: string, extra: Partial<ShortageLine> = {}): ShortageLine => ({
  request_id, line_id: `${request_id}-${article}`, item: `${article}|${extra.colour ?? ""}|${extra.unit ?? "шт"}`, article, name: `Деталь ${article}`, colour: "", unit: "шт", quantity, ...extra });

it.each(cases)("the column of a request: $name (the server's list takes «picking» and «waiting»)", ({ status, lines, column }) => {
  const own = (lines as Array<{ lot?: boolean; off_book?: boolean; absent?: boolean }>).map((line, index) => ({
    id: String(index), article: "A", name: "A", unit: "шт", requirement: "1", reserved: line.lot ? "1" : "0", issued: "0", off_book: line.off_book ?? false,
    absent_at: line.absent ? "2026-12-01T10:00:00+01:00" : null, lot: line.lot ? { id: "l", warehouse: "ЦАР", grn: "FRX.26.0000001", package: "", storage_location: "" } : null })) as unknown as FulfillmentLine[];
  expect(columnOf(request("1", "1К.1", null, { status, lines: own }), NOW)?.column).toBe(column);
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
  expect(shortageText(table)).toBe([
    "Артикул\tНаименование\tЕд.\tВсего\t614К.1 (01.12)\t9К.1", "НВ4\tПровод\tм\t4,5\t\t4,5", "SMA\tРазъём SMA вилка\tшт\t70\t70\t"].join("\n"));
});
