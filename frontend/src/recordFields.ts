/* Поля записи «Базы данных» по группам — для окна записи (RD8, стандарт окна: «поля группами»). Порядок групп — как у
   колонок списка (владелец 23.10, «своя инфа в своём месте»): идентификация → конструкция и размеры → электрика →
   обжим (механика) → поставка → документы и источник → прочее (свои столбцы владельца, всё неузнанное). Группа поля
   узнаётся по его подписи; порядок полей внутри группы — как в записи. */

export const RECORD_GROUPS = ["Основное", "Размеры и конструкция", "Электрика", "Обжим", "Поставка", "Документы и источник", "Прочее"] as const;
export type RecordGroup = typeof RECORD_GROUPS[number];

// The first rule that matches decides: a document link before «ссылка» of supply, «артикул поставщика» before «артикул»,
// «высота обжима изоляции» before «изоляция».
const RULES: Array<[RecordGroup, RegExp]> = [
  ["Документы и источник", /datasheet|даташит|источник|документ|примечани|ссылка на (сайт|datasheet)|комментар/],
  ["Поставка", /поставщик|цена|ссылк|дата цены|закуп|ндс|наличи/],
  ["Обжим", /обжим|аппликатор|усили|отрыв|обрыв|\bhex\b|пневм|матриц|с зачисткой/],
  ["Электрика", /\bток\b|ток,|напряжени|частот|ксв|\bом\b|сопротивл|импеданс|волнов/],
  ["Размеры и конструкция", /awg|мм2|мм²|сечени|диаметр|ø|изоляц|зачистк|длин|^l[+\-−0-9]|^d[0-9]|размер|материал|покрыт|жил|проволок|оболочк|экран|температур|темп\.|клеев|слой|усадк|заглублен|кол-во|число|вес|масс/],
  ["Основное", /производител|серия|series|наименован|наменован|название|марка|тип|пол\b|артикул|группа|раздел|вид\b|исполнен|шаг|цвет|код|номер|^провод$|^кабель$/],
];

export function recordGroup(title: string): RecordGroup {
  const key = title.trim().toLowerCase().replace(/ё/g, "е");
  return RULES.find(([, pattern]) => pattern.test(key))?.[0] ?? "Прочее";
}

/** Поля по группам в порядке RECORD_GROUPS; пустые группы не возвращаются. `own` — свои столбцы владельца («Прочее»). */
export function groupRecordFields(keys: string[], title: (key: string) => string, own: ReadonlySet<string> = new Set()):
  Array<{ title: RecordGroup; fields: string[] }> {
  const byGroup = new Map<RecordGroup, string[]>();
  for (const key of keys) {
    const group = own.has(key) ? "Прочее" : recordGroup(title(key));
    byGroup.set(group, [...(byGroup.get(group) ?? []), key]);
  }
  return RECORD_GROUPS.filter((group) => byGroup.has(group)).map((group) => ({ title: group, fields: byGroup.get(group)! }));
}

/** Вид окна записи по числу полей (стандарт окон: s — 2 колонки сетки, m — 3, l — 4). */
export function recordWindowSize(fields: number): "s" | "m" | "l" {
  return fields <= 6 ? "s" : fields <= 20 ? "m" : "l";
}

/** Длинное значение (ссылка, источник, примечание, наименование) — поле на две колонки сетки. */
export function wideField(title: string): boolean {
  return /ссылк|datasheet|источник|примечани|наименован|название|комментар|материал/i.test(title);
}

/** Отказ сервера по полям: «Не записано ничего — отклонено полей: 2; От AWG: …; L1: запись уже поменяли — …» или
 *  «От AWG: укажите номер AWG …». Возвращает поле (по ключу или подписи) → причина и общий текст, если поле не узнано. */
export function refusedFields(message: string, keys: string[], title: (key: string) => string): { fields: Record<string, string>; rest: string; stale: boolean } {
  const parts = message.replace(/^Не записано ничего — отклонено полей: \d+;\s*/, "").split(/;\s+(?=[^;:]{1,80}:\s)/);
  const fields: Record<string, string> = {};
  const rest: string[] = [];
  let stale = /уже поменяли|изменили|изменена после/i.test(message);
  const norm = (text: string) => text.trim().toLowerCase().replace(/ё/g, "е").replace(/\s+/g, " ");
  for (const part of parts) {
    const at = part.indexOf(":");
    const name = at > 0 ? norm(part.slice(0, at)) : "";
    const key = name ? keys.find((item) => norm(item) === name || norm(title(item)) === name) : undefined;
    if (key) {
      const reason = part.slice(at + 1).trim();
      fields[key] = reason;
      if (/уже поменяли/i.test(reason)) stale = true;
    } else rest.push(part.trim());
  }
  return { fields, rest: rest.filter(Boolean).join("; "), stale };
}

/** «Копировать»: что новая запись НЕ берёт у исходной — всё, что опознаёт её или принадлежит ей: артикулы (ключевой,
 *  «пакет», поставщика), поставка (поставщик, цена, дата цены, ссылка — один артикул поставщика у одной строки) и
 *  аппликатор (коды аппликаторов назначает только владелец). У «Расходников» ключ — «Наименование». Ссылка на datasheet —
 *  свойство типа, остаётся. */
export function clearedInCopy(tab: string, key: string, title: string): boolean {
  const text = `${key} ${title}`.toLowerCase().replace(/ё/g, "е");
  if (/datasheet|даташит/.test(text)) return false;
  if (/артикул|article|^art(isl|sag)\b|поставщик|supplier|цен[аы]|price|ссылк|аппликатор|applicator/.test(text)) return true;
  return tab === "mat" && /^наименование$/.test(title.trim().toLowerCase());
}
