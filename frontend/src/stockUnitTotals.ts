import { formatQty, unitLabel } from "./format";

/* Итог над складом по единицам (обход склада 09.12.2026: «свободно 5696.5 шт» складывал метры, штуки и упаковки).
   Каждая единица — своя сумма: «в резерве 80 шт · свободно 5 200 м, 480 шт, 16 уп». */

export type UnitAmounts = { unit: string; reserved: string | number; available: string | number };

const ORDER = ["м", "шт"];
const round = (value: number) => Math.round(value * 1_000_000) / 1_000_000;

function byUnit(rows: UnitAmounts[]) {
  const sums = new Map<string, { reserved: number; available: number }>();
  for (const row of rows) {
    const key = unitLabel(row.unit) || "без ед.";
    const sum = sums.get(key) ?? { reserved: 0, available: 0 };
    sum.reserved += Number(row.reserved) || 0;
    sum.available += Number(row.available) || 0;
    sums.set(key, sum);
  }
  const rank = (unit: string) => (ORDER.includes(unit) ? ORDER.indexOf(unit) : ORDER.length);
  return [...sums.entries()]
    .map(([unit, sum]) => ({ unit, reserved: round(sum.reserved), available: round(sum.available) }))
    .sort((left, right) => rank(left.unit) - rank(right.unit) || left.unit.localeCompare(right.unit, "ru"));
}

const amounts = (list: Array<{ unit: string; value: number }>) =>
  list.map(({ unit, value }) => (unit === "без ед." ? `${formatQty(value)} без ед.` : formatQty(value, unit))).join(", ");

/** «в резерве 80 шт · свободно 5 200 м, 480 шт»; без резерва — только «свободно 5 200 м, 480 шт» (обход 17.12: строка
 *  «свободно» пропадала у склада, где ничего не зарезервировано). Пусто — только когда строк нет. */
export function stockUnitTotalsText(rows: UnitAmounts[]): string {
  const units = byUnit(rows);
  if (!units.length) return "";
  const free = `свободно ${amounts(units.map((item) => ({ unit: item.unit, value: item.available })))}`;
  const reserved = units.filter((item) => item.reserved > 0);
  if (!reserved.length) return free;
  return `в резерве ${amounts(reserved.map((item) => ({ unit: item.unit, value: item.reserved })))} · ${free}`;
}
