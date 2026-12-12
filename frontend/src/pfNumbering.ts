// Единый номер ПФ (TC-E, 12.12): «ПФ N» — один и тот же номер в ЭТК, на схеме, в задании (`ПФ-N`, позиция операции
// задания) и в документах ПФ (`pf_documents.number`). Сервер нумерует блоки по порядку `route.blocks`, а этот порядок
// всегда «по первой операции» (`_ordered` в techcards/domain/route.py; запись схемы идёт только через `route_json`).
// Здесь номер считается тем же правилом, поэтому он совпадает с индексом блока в любой схеме из API и остаётся верным
// у схемы, которую правят на экране до сохранения. Уровни («2.1») остаются только колонками схемы и ключом для чтения
// старых текстов, где сервер ещё пишет «ПФ 2.1» (`pfSourceText`).

type NumberedBlock = { key: string; ops: readonly number[] };
type NumberedRoute = { blocks: readonly NumberedBlock[] };
type LevelRoute = NumberedRoute & { edges: ReadonlyArray<{ from: string; to: string }> };

const firstOp = (ops: readonly number[]) => (ops.length ? Math.min(...ops) : Number.MAX_SAFE_INTEGER);

/** Блоки в порядке номеров ПФ: по первой операции, при равенстве — по ключу (как `sorted(..., key=(min(ops), key))`). */
export function pfOrdered<T extends NumberedBlock>(blocks: readonly T[]): T[] {
  return [...blocks].sort((a, b) => firstOp(a.ops) - firstOp(b.ops) || (a.key < b.key ? -1 : a.key > b.key ? 1 : 0));
}

/** Номер каждого блока: 1…N. */
export function pfNumbers(route: NumberedRoute): Map<string, number> {
  return new Map(pfOrdered(route.blocks).map((block, index) => [block.key, index + 1]));
}

/** «ПФ 3» — подпись блока; блока нет — пусто. */
export function pfTitle(numbers: Map<string, number>, key: string): string {
  const number = numbers.get(key);
  return number ? `ПФ ${number}` : "";
}

export interface PfLevel {
  /** Уровень схемы: самый длинный путь от начального блока (начальные — 1, изделие — последний). */
  level: number;
  /** Старая метка уровня, как её пишет сервер: «N», когда на уровне один блок, «N.k», когда несколько. */
  levelLabel: string;
}

/** Уровень каждого блока (колонка схемы) и его старая метка — тем же расчётом, что `route_levels` на сервере. */
export function pfLevels(route: LevelRoute): Map<string, PfLevel> {
  const level = new Map(route.blocks.map((block) => [block.key, 1]));
  for (let pass = 0; pass < route.blocks.length; pass += 1) {
    let changed = false;
    route.edges.forEach((edge) => {
      const from = level.get(edge.from), to = level.get(edge.to);
      if (from != null && to != null && from + 1 > to) { level.set(edge.to, from + 1); changed = true; }
    });
    if (!changed) break;
  }
  const members = new Map<number, string[]>();
  pfOrdered(route.blocks).forEach((block) => {
    const at = level.get(block.key)!;
    members.set(at, [...(members.get(at) ?? []), block.key]);
  });
  const result = new Map<string, PfLevel>();
  members.forEach((keys, at) => keys.forEach((key, index) =>
    result.set(key, { level: at, levelLabel: keys.length === 1 ? String(at) : `${at}.${index + 1}` })));
  return result;
}

/** Текст сервера с «ПФ 1.2» / «ПФ 3» (источник комплектующих в ЭТК, `etk_builder` пишет метку уровня) — с номерами ПФ.
 *  Только для текстов сервера: метка уровня переводится по карте «метка → блок» этой схемы; неизвестная метка остаётся
 *  как есть. Сохранённое не меняется — перевод только на чтении. «ПФ-3» (номер задания) не трогается. */
export function pfSourceText(text: string, route: LevelRoute | null | undefined): string {
  if (!route || !text || !text.includes("ПФ")) return text;
  const numbers = pfNumbers(route);
  const byLabel = new Map([...pfLevels(route)].map(([key, value]) => [value.levelLabel, numbers.get(key)!]));
  return text.replace(/ПФ(\s+)(\d+(?:\.\d+)?)(?![\d.,]*\d)/g, (whole, space: string, label: string) => {
    const number = byLabel.get(label);
    return number ? `ПФ${space}${number}` : whole;
  });
}
