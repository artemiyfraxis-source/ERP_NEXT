/* Stored purposes stay as they are (GRN prefixes depend on them); only the screen shows full words. */
const LABELS: Record<string, string> = {
  RND: "НИОКР (опытный образец)",
  FRX: "Собственные нужды компании",
  "Хоз деятельность": "Хозяйственная деятельность",
  "Коммерческий проект": "Коммерческий проект (заказ клиента)",
};

/** Full words for a stored purpose; a text that is not a purpose (a project number) comes back as written.
 *  «RND · 48К.13» is read part by part. */
export function purposeLabel(value: string | null | undefined): string {
  const text = String(value ?? "");
  return text.split(" · ").map((part) => LABELS[part.trim()] ?? part).join(" · ");
}

/** The stored purpose of words typed or picked on screen: a full label goes back to its code, part by part; anything
 *  else (a project number, «Склад») stays as written. */
export function purposeCode(value: string): string {
  const codes = new Map(Object.entries(LABELS).map(([code, label]) => [label.toLocaleLowerCase("ru"), code]));
  return value.split(" · ").map((part) => codes.get(part.trim().toLocaleLowerCase("ru")) ?? part.trim()).join(" · ");
}

/** The full words of every coded purpose, for pick lists. */
export const PURPOSE_LABELS: readonly string[] = Object.values(LABELS);

/** Label function for components. */
export function usePurposeLabel(): (value: string | null | undefined) => string {
  return purposeLabel;
}
