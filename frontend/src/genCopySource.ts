import type { ProjectTechcard } from "./api";

/*
 * Повторный заказ (владелец 10.12: «мы же на КБ1 нормально сидели, ТК надо было только подшлифовать»): то же изделие уже
 * выпускалось в другом проекте (713К.4 КБ1 → 713К.4.1 КБ1), а карта нового проекта пустая. Выданная карта того же
 * изделия — источник настроек генератора: её снимок формы сверяется с нынешним составом набора, как при пересборке.
 * Изделие узнаётся по названию; совпадение состава показывается до переноса.
 */

type Summary = Pick<ProjectTechcard, "id" | "project" | "item_index" | "product_name" | "status" | "revision" | "updated_at" | "issued_at">;

const norm = (text: string | null | undefined) => (text || "").toLowerCase().replace(/ё/g, "е").replace(/\s+/g, " ").trim();

/** Выданные карты того же изделия в других проектах; последняя изменённая — первой. */
export function copySources<T extends Summary>(card: Pick<ProjectTechcard, "id" | "project" | "product_name">, items: T[]): T[] {
  const name = norm(card.product_name);
  if (!name) return [];
  return items
    .filter((item) => item.id !== card.id && item.project !== card.project && item.status === "Выдана" && norm(item.product_name) === name)
    .sort((a, b) => (b.updated_at || "").localeCompare(a.updated_at || ""));
}

/** «состав совпадает: 28 из 28» / «совпадает 26 из 28 строк состава, новых строк 1». */
export function copyMatchText(match: { same: number; total: number; added: number }): string {
  if (match.same === match.total && !match.added) return `состав совпадает: ${match.same} из ${match.total}`;
  return `совпадает ${match.same} из ${match.total} строк состава${match.added ? `, новых строк ${match.added}` : ""}`;
}
