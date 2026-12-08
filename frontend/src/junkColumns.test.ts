import { expect, it } from "vitest";
import type { DataColumn } from "./DataTable";
import { dropJunkColumns } from "./junkColumns";

type Row = Record<string, string>;
const column = (key: string, title = key, extra: Partial<DataColumn<Row>> = {}): DataColumn<Row> => ({ key, title, value: (row) => row[key] ?? "", ...extra });
const rows: Row[] = Array.from({ length: 40 }, (_, index) => ({ name: `М${index}`, empty: "", place: "ЦАР", rare: index === 0 ? "x" : "", used: index % 2 ? "а" : "б", Цена: "" }));
const titles = (columns: DataColumn<Row>[]) => columns.map((item) => item.key);

it("drops empty, one-value and ≤5 % columns; keeps the rest", () => {
  const all = [column("name"), column("empty"), column("place"), column("rare"), column("used")];
  expect(titles(dropJunkColumns(all, rows))).toEqual(["name", "used"]);
});

it("keeps asked keys, the owner's own columns and any filled supply column; drops an entirely empty supply one", () => {
  const all = [column("name"), column("place"), column("own", "Своё", { remove: () => undefined }), column("Цена", "Цена"), column("empty", "Ссылка на покупку")];
  expect(titles(dropJunkColumns(all, rows, { keep: ["place"] }))).toEqual(["name", "place", "own"]);
  const priced: Row[] = rows.map((row, index) => ({ ...row, Цена: index === 0 ? "10" : "" }));
  expect(titles(dropJunkColumns(all, priced))).toEqual(["name", "own", "Цена"]);
});

it("keeps everything while there are no rows", () => {
  expect(titles(dropJunkColumns([column("empty")], []))).toEqual(["empty"]);
});

it("a one-value column of fewer than three rows stays (nothing to compare)", () => {
  expect(titles(dropJunkColumns([column("place")], rows.slice(0, 2)))).toEqual(["place"]);
});
