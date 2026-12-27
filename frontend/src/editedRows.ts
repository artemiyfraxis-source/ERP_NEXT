import type { TechOperationRecord, TechOperationTab } from "./api";
import { fieldTitle, headerKey } from "./referenceLabels";

/* What the server's answer to a saved cell leaves unsaid about the open list. The answer is the row as it is stored; the
   list shows more: the contact card and the crimp in one spelling («Терминалы», «Наконечники»), the connector series of a
   contact, the other rows of a coax connector the server writes together with this one. Those rows are read by their
   article — a few kilobytes instead of the list. */

const TITLES = {
  article: new Set(["артикул контакта (катушка)", "артикул контакта (пакет)", "артикул контакта", "артикул bag (россыпь)", "артикул"]),
  // with the article they decide which connector series a contact stands in, and so its neighbours (terminal_groups.py,
  // connector_series.py `terminals_for`: by the series or by the component)
  series: new Set(["производитель", "серия", "наименование", "комплектующая"]),
  // «Коаксиальные разъёмы»: the row's own cells (application.py `COAX_ROW_OWN`); any other cell goes to every row of the article
  coaxOwn: new Set(["наименование", "ссылка", "цена, ₽", "дата цены", "примечание", "источник данных"]),
};
const ARTICLE = ["terArticle", "terArticleBag", "coaxArticle"];
const title = (field: string) => headerKey(fieldTitle(field));

/** The article a row is found by in its table; "" — it has none. */
export function articleOf(record: TechOperationRecord): string {
  const named = [...ARTICLE, ...Object.keys(record.fields).filter((field) => TITLES.article.has(title(field)))];
  return named.map((field) => (record.fields[field] ?? "").trim()).find((text) => text && text !== "—" && text !== "-") ?? "";
}

/** The articles to read the changed rows by after a save; "" among them — the whole list; none — the answer said all. */
export function editNeeds(tab: TechOperationTab, row: TechOperationRecord | undefined, answer: TechOperationRecord | null | undefined, edited: string[]): string[] {
  if (!row || answer?.id !== row.id || answer.tab !== tab || !answer.fields) return [""]; // moved to another table, or no answer to speak of
  const names = edited.map(title);
  if (tab === "mat") return [];
  if (tab === "coax") {
    if (names.every((name) => TITLES.coaxOwn.has(name))) return [];
    return names.some((name) => TITLES.article.has(name)) ? [""] : [articleOf(row)]; // "" — a row with no article
  }
  if (tab === "ter" || tab === "lug") {
    return names.some((name) => TITLES.article.has(name) || (tab === "ter" && TITLES.series.has(name))) ? [""] : [articleOf(row)];
  }
  return [""];
}

/** The list with the rows read by their articles in place of the old ones (the series and its place stay: they come with the
 *  whole list only); null — an article found none of its rows, so the list has to be read. */
export function rowsRead(rows: TechOperationRecord[], found: TechOperationRecord[], articles: string[]): TechOperationRecord[] | null {
  const byId = new Map(found.map((record) => [record.id, record]));
  if (articles.some((article) => !rows.some((row) => articleOf(row) === article && byId.has(row.id)))) return null;
  return rows.map((row) => {
    const fresh = byId.get(row.id);
    if (!fresh) return row;
    const { group, group_order: order } = row as { group?: string; group_order?: number };
    return { ...fresh, ...(group === undefined ? {} : { group, group_order: order }) };
  });
}
