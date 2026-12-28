// Длина зачистки и разделки операции: что именно лежит в `fields.strip` и какой у неё допуск. Одно место для строк «Проверить», чисел и
// чипов листа операции и его печати; новые сборки ЭТК отдельной записи не получают — они рисуются этим же правилом. Уставка станка
// (очередь резки, наладка) берёт число из полей без допуска.
type Row = Record<string, unknown>;

const obj = (value: unknown): Row => (value && typeof value === "object" && !Array.isArray(value) ? value as Row : {});

/** Допуск длины зачистки, которой карта своего не дала (владелец 28.12.2026: «1»). У длины реза так же: по умолчанию «±3 мм» (сборщик,
 *  `_length_tolerance`), своё значение технолога — как есть. */
export const STRIP_DEFAULT_TOLERANCE = "±1 мм";

/** «4», «3.5 мм» → «4 ±1 мм», «3.5 ±1 мм»; диапазон, свой допуск и всё, что не одно число («3–4», «3,2±0,2», «не менее 5»), — как в
 *  карте. Хвост в скобках остаётся: «3 мм (лужение)» → «3 ±1 мм (лужение)». */
export function withStripTolerance(value: string): string {
  const found = value.trim().match(/^(\d+(?:[.,]\d+)?)(?:\s*мм)?(\s*\([^)]*\))?$/);
  return found && Number(found[1].replace(",", ".")) > 0 ? `${found[1]} ${STRIP_DEFAULT_TOLERANCE}${found[2] ?? ""}` : value;
}

/** Что снимает операция: `wire` — изоляцию провода (`lenA`/`lenB` — зачистка); `cable` — оболочку кабеля (`lenA`/`lenB`) и, если названы,
 *  изоляцию жил (`coreA`/`coreB`); `coax` — ступени коаксиала под пайку (оболочка, оплётка, диэлектрик). */
export function etkStripKind(operation: Row): "wire" | "cable" | "coax" {
  const fields = obj(operation.fields), strip = obj(fields.strip), code = String(operation.code ?? "").trim();
  if ("braidA" in strip || "braidB" in strip) return "coax";
  if ("coreA" in strip || "coreB" in strip || /(?:CUT|STRIP)_(?:COAX|CABLE)/i.test(code)) return "cable";
  if (operation.type === "stripCable") return /^STRIP_WIRE/i.test(code) ? "wire" : "cable";
  const wires = Array.isArray(fields.wires) ? fields.wires.map(obj) : [];
  return wires.length > 0 && wires.every((wire) => Number(wire.cores) > 1) ? "cable" : "wire";
}
