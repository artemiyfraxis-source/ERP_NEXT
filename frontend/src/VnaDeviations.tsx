import { formatNumber } from "./format";
import type { VnaWeeklyValues } from "./vnaBenchApi";

/* Отличие замера контрольного перехода от того, с чем его сравнивают, и предел в той же точке (СТО ФРАК-002, проект изм. 3, 14.1.3, 14.3.2) —
   одними словами и числами на рабочем месте ВАЦ и в его карточке. */

const shown = (value: number, digits: number) => formatNumber(value, { digits, minDigits: digits });

/** «0,0021 ≤ 0,0150»; в узкой колонке знак уходит на вторую строку вместе с пределом. Превышение меньше последнего знака видно по
 *  следующим: «0,10040 > 0,10000», а не «0,100 > 0,100». */
export function deviationText(deviation: number | null | undefined, limit: number | null | undefined, digits: number): string {
  if (deviation == null || limit == null) return "";
  const above = deviation > limit, last = above && shown(deviation, digits) === shown(limit, digits) ? digits + 2 : digits;
  return `${shown(deviation, last)} ${above ? ">" : "≤"}\u00a0${shown(limit, last)}`;
}

/** Строка таблицы. Нет чисел — ещё не снято или сравнивать не с чем; `note` — итог словами вместо «в пределах» и «больше предела»;
 *  `mild` — превышение здесь не ошибка (новая кривая и должна отличаться от прежней). */
export interface Deviation { name: string; values: Partial<VnaWeeklyValues>; note?: string; mild?: boolean; current?: boolean }

const over = (deviation?: number | null, limit?: number | null) => deviation != null && limit != null && deviation > limit;
export const isOver = (values: Partial<VnaWeeklyValues>) => over(values.vswr_dev, values.vswr_limit) || over(values.s21_dev_db, values.s21_limit_db);

export function VnaDeviations({ label, rows, className }: { label: string; rows: Deviation[]; className?: string }) {
  return <table className={className} aria-label={label}>
    <thead><tr><th scope="col">Что сравнивают</th><th scope="col" className="num">КСВН</th><th scope="col" className="num">S21, дБ</th><th scope="col">Итог</th></tr></thead>
    <tbody>{rows.map(({ name, values, note, mild, current }) => {
      const tone = (bad: boolean) => bad ? mild ? "tone-warn" : "tone-danger" : "", above = isOver(values);
      return <tr key={name} className={current ? "current" : undefined} aria-current={current ? "step" : undefined}>
        <th scope="row">{name}</th>
        <td className={`num ${tone(over(values.vswr_dev, values.vswr_limit))}`}>{deviationText(values.vswr_dev, values.vswr_limit, 4)}</td>
        <td className={`num ${tone(over(values.s21_dev_db, values.s21_limit_db))}`}>{deviationText(values.s21_dev_db, values.s21_limit_db, 3)}</td>
        <td className={tone(above)}>{note ?? (values.vswr_dev == null ? "" : above ? "больше предела" : "в пределах")}</td>
      </tr>;
    })}</tbody>
  </table>;
}
