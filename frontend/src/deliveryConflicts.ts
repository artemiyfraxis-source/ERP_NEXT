import { DELIVERY_FIELDS } from "./api";
import { isPickupShipment } from "./carriers";

/* Чем расходятся данные доставки двух отправок (или отправки и КБ) — то же правило, что `delivery_conflicts` сервера: окно
   упаковки не должно само выбрать отправку, которую сервер отвергнет. Сверяет их одна таблица случаев —
   `__fixtures__/deliveryConflicts.json`: её проходят и этот файл, и сервер (`test_pickup_every_path.py`). */

const key = (value: unknown) => String(value ?? "").split(/\s+/).filter(Boolean).join(" ").toLowerCase();
type Values = Record<string, unknown>;

/** Самовывоз — и условием, и старой записью «Самовывоз» перевозчиком; адреса и перевозчика у него нет, даже если остались. */
const shown = (values: Values): Values => isPickupShipment({ terms: String(values.terms ?? ""), carrier: String(values.carrier ?? "") })
  ? { ...values, terms: "САМОВЫВОЗ", carrier: "", shipping_point: "" } : values;
/** «—» — «данных нет», а не адрес. */
const goesSomewhere = (values: Values) => ["shipping_point", "carrier"].some((name) => !["", "—"].includes(key(values[name])));

/** Поле расходится, когда внесено с обеих сторон и по-разному (регистр и лишние пробелы не важны); пустое с одной стороны —
 *  не расхождение. Самовывоз с одной стороны, адрес или перевозчик с другой — расходится способ доставки. */
export function deliveryConflicts(a: object, b: object, keys: readonly string[] = DELIVERY_FIELDS): string[] {
  const left = shown(a as Values), right = shown(b as Values);
  const away = [[left, right], [right, left]].some(([one, other]) => one.terms === "САМОВЫВОЗ" && goesSomewhere(other));
  return keys.filter((name) => (away && name === "terms") || (key(left[name]) && key(right[name]) && key(left[name]) !== key(right[name])));
}
