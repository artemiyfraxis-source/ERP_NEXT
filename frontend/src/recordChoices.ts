/* Списки выбора и замки полей окна записи — по самой записи, как у щелчка по её строке («Терминалы», «Наконечники»,
   «Термоусадка», «Оболочки»). Ими окно, открытое по «Открыть …», строится для открытой записи, а не для той, что отказала.
   «Тип контакта» и да/нет — те же, что в ReferencesPage.tsx (тест держит да/нет равными). */
import type { TechOperationRecord } from "./api";
import { headerKey, valueLabel } from "./referenceLabels";
import { isIdentityField } from "./referenceTabs";

export type Choice = { value: string; label: string };

const CONTACT_TYPES: Choice[] = [{ value: "", label: "—" }, ...["Female", "Male", "Male (tab)"].map((value) => ({ value, label: valueLabel("Тип контакта", value) }))];
const YES_NO_FIELDS = new Set(["пневма автомат", "отр", "с зачисткой"]);
const YES_NO: Choice[] = [{ value: "", label: "—" }, { value: "TRUE", label: "да" }, { value: "FALSE", label: "нет" }];
export function yesNoWords(stored: string): Choice[] {
  const text = stored.trim();
  const folded = text.toLowerCase();
  if (text && ["да", "true", "yes"].includes(folded)) return YES_NO.map((choice) => (choice.value === "TRUE" ? { value: stored, label: "да" } : choice));
  if (text && ["нет", "false", "no"].includes(folded)) return YES_NO.map((choice) => (choice.value === "FALSE" ? { value: stored, label: "нет" } : choice));
  return YES_NO;
}

/** Ручной раздел оболочки — ячейка записи (пусто — «Авто»); слова — как у сервера (`coverings.OVERRIDE_CHOICES`). */
export const GROUP_FIELD = "Раздел оболочек";
export const GROUP_CHOICES: Choice[] = [
  { value: "", label: "Авто" }, ...["ТУТ", "ТТК", "Кембрик", "Гофра", "Оплётки", "Ленты", "Прочее"].map((value) => ({ value, label: value })),
];
export const SHRINK_KIND_FIELD = "Вид температуры усадки";
export const SHRINK_KIND_CHOICES: Choice[] = [
  { value: "", label: "Не задан" }, ...["рекомендуемая", "диапазон", "минимальная", "оптимальная"].map((value) => ({ value, label: value })),
];
/** Закупки и последняя цена считаются из закупок: эти базы их столбцами не ведут, в окне они только читаются. */
export const fromPurchases = (field: string) => field === "Закупок" || /^Цена посл/i.test(field);

const covering = (record: TechOperationRecord) => record.tab === "heat_shrink" || record.tab === "cov";

export function recordOptions(record: TechOperationRecord, fieldTitle: (field: string) => string): (field: string) => Choice[] | undefined {
  const terminal = record.tab === "ter" || record.tab === "lug";
  return (field) => {
    if (headerKey(fieldTitle(field)) === "тип контакта") return CONTACT_TYPES;
    if (terminal && YES_NO_FIELDS.has(headerKey(fieldTitle(field)))) return yesNoWords(record.fields[field] ?? "");
    if (covering(record)) return field === GROUP_FIELD ? GROUP_CHOICES : field === SHRINK_KIND_FIELD ? SHRINK_KIND_CHOICES : undefined;
    return undefined;
  };
}

/** `addOnly` — «Справочник: добавление»: имя записи не меняется (сервер тоже отказывает). */
export function recordLocked(record: TechOperationRecord, addOnly: boolean): (field: string) => boolean {
  return (field) => (addOnly && isIdentityField(field)) || (covering(record) && fromPurchases(field));
}
