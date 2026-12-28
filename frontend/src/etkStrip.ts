// Что лежит в `fields.strip` операции: одно место для строк «Проверить», шагов, чисел и чипов листа операции и его печати.
type Row = Record<string, unknown>;

const obj = (value: unknown): Row => (value && typeof value === "object" && !Array.isArray(value) ? value as Row : {});

/** Что снимает операция: `wire` — изоляцию провода (`lenA`/`lenB` — зачистка); `cable` — оболочку кабеля (`lenA`/`lenB`) и, если названы,
 *  изоляцию жил (`coreA`/`coreB`); `coax` — ступени коаксиала под пайку (оболочка, оплётка, диэлектрик). */
export function etkStripKind(operation: Row): "wire" | "cable" | "coax" {
  const strip = obj(obj(operation.fields).strip), code = String(operation.code ?? "").trim();
  if ("braidA" in strip || "braidB" in strip) return "coax";
  if ("coreA" in strip || "coreB" in strip || /(?:CUT|STRIP)_(?:COAX|CABLE)/i.test(code)) return "cable";
  return operation.type === "stripCable" && !/^STRIP_WIRE/i.test(code) ? "cable" : "wire";
}
