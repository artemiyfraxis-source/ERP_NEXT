// Схемы ПФ на 3, 6 и 17 блоков по макету TC-MOCK (demo.js / route.html, 10.12) — чистые данные для тестов раскладки,
// печати и экранов схемы. Изделия выдуманы (999К.x, «демо»): репозиторий публичный — ни заказчиков, ни данных с прода.
import type { EtkRoute, EtkRouteBlock, EtkRouteEdge } from "./api";

export interface PfFixture {
  project: string;
  kb: string;
  name: string;
  /** Тираж, шт. */
  run: number;
  route: EtkRoute;
  /** Названия операций ЭТК по позиции (1-based: `operations[position - 1]`). */
  operations: string[];
}

type Spec = { key: string; name: string; ops: Array<[number, string]>; minutes: number; kit?: boolean; final?: boolean };

function fixture(head: Omit<PfFixture, "route" | "operations">, specs: Spec[], links: Array<[string, string, number?, string?]>): PfFixture {
  const operations: string[] = [];
  specs.forEach((spec) => spec.ops.forEach(([position, title]) => { operations[position - 1] = title; }));
  const blocks = specs.map((spec): EtkRouteBlock => ({
    key: spec.key, name: spec.name, ops: spec.ops.map(([position]) => position), final: spec.final === true,
    components: [], outputs: 1, inputs: 0, minutes: spec.minutes * head.run, unit_minutes: spec.minutes,
    rolled_minutes: 0, rolled_ops: 0, ...(spec.kit ? { kit: true } : {}),
  }));
  const edges = links.map(([from, to, perUnit, item]): EtkRouteEdge => ({ from, to, per_unit: perUnit ?? 1, ...(item ? { item } : {}) }));
  const incoming = (key: string) => edges.filter((edge) => edge.to === key);
  const rolled = (key: string, seen = new Set<string>()): { minutes: number; ops: number } => {
    const block = blocks.find((item) => item.key === key)!;
    if (seen.has(key)) return { minutes: 0, ops: 0 };
    return incoming(key).reduce((sum, edge) => {
      const part = rolled(edge.from, new Set([...seen, key]));
      return { minutes: sum.minutes + part.minutes * edge.per_unit, ops: sum.ops + part.ops };
    }, { minutes: block.unit_minutes, ops: block.ops.length });
  };
  blocks.forEach((block) => {
    const total = rolled(block.key);
    block.inputs = incoming(block.key).reduce((sum, edge) => sum + edge.per_unit, 0);
    block.rolled_minutes = Math.round(total.minutes * 100) / 100;
    block.rolled_ops = total.ops;
  });
  const final = blocks.find((block) => block.final)?.key ?? "";
  return { ...head, route: { source: "manual", final, blocks, edges }, operations };
}

/** 3 блока: кабель К3 — нарезанные провода → колодка X1 → изделие. */
export const PF_FIXTURE_3 = fixture(
  { project: "999К.2", kb: "КБ1", name: "Кабель К3, открытые концы (демо)", run: 500 },
  [
    { key: "cut", name: "Нарезанные провода", kit: true, minutes: 0.2, ops: [[1, "Резка, обжим и лужение"]] },
    { key: "x1", name: "Колодка X1 собрана", minutes: 0.9, ops: [[2, "Монтаж терминалов в X1"], [3, "Усадка трубки на X1"]] },
    { key: "end", name: "Кабель К3", final: true, minutes: 0.5, ops: [[4, "Проверка цепей"], [5, "Упаковка"]] },
  ],
  [["cut", "x1", 3, "3 провода"], ["x1", "end"]],
);

/** 6 блоков деревом: два комплекта → сросток → две ветви → жгут (комплект 2 питает и ветви, и изделие). */
export const PF_FIXTURE_6 = fixture(
  { project: "999К.1", kb: "КБ1", name: "Жгут датчиков ЖД-1 (демо)", run: 40 },
  [
    { key: "wires", name: "Нарезанные провода", kit: true, minutes: 1.2, ops: [[1, "Резка и обжим 6 проводов"], [2, "Резка с лужением провода W6"]] },
    { key: "parts", name: "Трубки, оплётка, метки", kit: true, minutes: 0.8, ops: [[3, "Резка трубок ТУТ"], [4, "Резка оплётки 120 мм"], [5, "Печать меток A6, B3"]] },
    { key: "s1", name: "Сросток С1", minutes: 2.6, ops: [[6, "Опрессовка гильзы С1"], [7, "Усадка ТУТ на С1"]] },
    { key: "a6", name: "Ветвь A6", minutes: 2.1, ops: [[8, "Монтаж терминалов в X1"], [9, "Надеть и усадить метку A6"]] },
    { key: "b3", name: "Ветвь B3", minutes: 2.0, ops: [[10, "Монтаж терминалов в X2"], [11, "Надеть и усадить метку B3"]] },
    { key: "end", name: "Жгут ЖД-1", final: true, minutes: 3.4, ops: [[12, "Оплётка на ствол"], [13, "Наконечник GND"], [14, "Проверка цепей"]] },
  ],
  [
    ["wires", "s1", 6, "6 проводов"], ["parts", "s1", 1, "трубки ТУТ"], ["s1", "a6"], ["s1", "b3"],
    ["parts", "a6", 1, "метка A6"], ["parts", "b3", 1, "метка B3"], ["parts", "end", 1, "оплётка"], ["a6", "end"], ["b3", "end"],
  ],
);

const BRANCHES = ["A1", "A2", "A3", "A4", "B1", "B2", "B3", "B4"];
const SPLICES: Array<[string, string, string]> = [["С1", "A1", "A2"], ["С2", "A3", "A4"], ["С3", "B1", "B2"], ["С4", "B3", "B4"]];

/** 17 блоков: комплект → 8 ветвей → 4 сростка → 2 ствола → жгут → изделие. */
export const PF_FIXTURE_17 = fixture(
  { project: "999К.3", kb: "КБ1", name: "Жгут ЖД-8 (демо)", run: 24 },
  [
    { key: "kit", name: "Провода, трубки, метки", kit: true, minutes: 4.8, ops: [[1, "Резка и обжим 22 проводов"], [2, "Резка трубок и оплётки"], [3, "Печать меток A1–B4"]] },
    ...BRANCHES.map((branch, index): Spec => ({
      key: `br${branch}`, name: `Ветвь ${branch}`, minutes: 1.9,
      ops: [[4 + index * 2, `Монтаж в X${index + 1}`], [5 + index * 2, `Метка ${branch}`]],
    })),
    ...SPLICES.map(([splice], index): Spec => ({
      key: `sp${index + 1}`, name: `Сросток ${splice}`, minutes: 2.4,
      ops: [[20 + index * 2, `Опрессовка гильзы ${splice}`], [21 + index * 2, `Усадка ТУТ на ${splice}`]],
    })),
    { key: "trA", name: "Ствол A", minutes: 3.1, ops: [[28, "Оплётка ствола A"], [29, "Усадка ТУТ на развилке"]] },
    { key: "trB", name: "Ствол B", minutes: 3.1, ops: [[30, "Оплётка ствола B"], [31, "Усадка ТУТ на развилке"]] },
    { key: "joined", name: "Жгут собран", minutes: 2.2, ops: [[32, "Соединение стволов"], [33, "Обмотка лентой"]] },
    { key: "end", name: "Жгут ЖД-8", final: true, minutes: 4.0, ops: [[34, "Проверка цепей"], [35, "Маркировка изделия"], [36, "Упаковка"]] },
  ],
  [
    ...BRANCHES.map((branch): [string, string] => ["kit", `br${branch}`]),
    ...SPLICES.flatMap(([, a, b], index): Array<[string, string]> => [[`br${a}`, `sp${index + 1}`], [`br${b}`, `sp${index + 1}`]]),
    ["sp1", "trA"], ["sp2", "trA"], ["sp3", "trB"], ["sp4", "trB"], ["trA", "joined"], ["trB", "joined"], ["joined", "end"],
  ],
);

export const PF_FIXTURES = { 3: PF_FIXTURE_3, 6: PF_FIXTURE_6, 17: PF_FIXTURE_17 } as const;
