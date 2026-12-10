import type { CuttingQueueRow } from "./cuttingQueueApi";
import type { MachineQueueRow } from "./machineQueueApi";
import type { UnitSetup } from "./machinesApi";
import { applicatorCodes, applicatorKey } from "./Ob099Queue";

/** Карточка станка «счёт вручную» (RD7, 10.12.2026): одна очередь — шаги ЭТК станка и строки резки вместе — и ответ
 *  «подходит ли последняя наладка следующей работе». Чистые правила; экран — `MachineWorkCard.tsx`. */

export type QueueLine =
  | { kind: "step"; key: string; row: MachineQueueRow }
  | { kind: "cut"; key: string; row: CuttingQueueRow };

/** Шаги очереди станка по плановому началу (без даты — в конце, порядок сервера), за ними строки резки в порядке
 *  сервера (он ставит их по наладке: один провод подряд). */
export function queueLines(steps: MachineQueueRow[], cuts: CuttingQueueRow[]): QueueLine[] {
  const ordered = steps.map((row, index) => ({ row, index })).sort((a, b) => {
    const left = a.row.planned_start ?? "", right = b.row.planned_start ?? "";
    if (left && right && left !== right) return left < right ? -1 : 1;
    if (Boolean(left) !== Boolean(right)) return left ? -1 : 1;
    return a.index - b.index;
  });
  return [
    ...ordered.map(({ row }): QueueLine => ({ kind: "step", key: `step:${row.key}`, row })),
    ...cuts.map((row): QueueLine => ({ kind: "cut", key: `cut:${row.key}`, row })),
  ];
}

/** «ПВАМ  0.35» и «пвам 0,35» — один провод (как `setup_model.material_key` на сервере). */
export const materialKey = (text: string | null | undefined) => (text ?? "").split(/\s+/).filter(Boolean).join(" ").toLocaleLowerCase("ru").replace(/\./g, ",");

const distinct = (values: (string | null | undefined)[]) => [...new Set(values.map((value) => (value ?? "").trim()).filter(Boolean))];

/** Что строке нужно от наладки станка: провод, клемма, аппликатор (только однозначные — несколько разных не сравниваются). */
export interface LineNeeds { wire: string; contact: string; applicator: string }

export function needsOf(line: QueueLine): LineNeeds {
  if (line.kind === "cut") return { wire: (line.row.wire_name || line.row.wire || "").trim(), contact: "", applicator: "" };
  const crimp = line.row.crimp ?? [];
  const one = (values: string[]) => (values.length === 1 ? values[0] : "");
  return {
    wire: one(distinct(crimp.map((item) => item.wire))),
    contact: one(distinct(crimp.map((item) => item.terminal))),
    applicator: one(distinct(crimp.map((item) => item.applicator))),
  };
}

/** Одно отличие: что нужно и что стоит сейчас («» — на станке не записано). */
export interface SetupDifference { label: string; need: string; now: string }

export type SetupVerdict =
  | { kind: "none" }                                  // строке нечего сравнивать (нет провода, клеммы, аппликатора)
  | { kind: "fits" }                                  // последняя наладка подходит — новая не нужна
  | { kind: "needed"; differences: SetupDifference[] }; // нужна наладка: что отличается

/** Подходит ли записанная наладка станка (`configuration`) строке: тот же провод, та же клемма, аппликатор из списка ЭТК.
 *  Без записанной наладки всё нужное — отличие. Ничего не нужно — сравнивать не с чем. */
export function setupVerdict(needs: LineNeeds, configuration: UnitSetup["configuration"]): SetupVerdict {
  if (!needs.wire && !needs.contact && !needs.applicator) return { kind: "none" };
  const held = configuration ?? null;
  const differences: SetupDifference[] = [];
  if (needs.wire && materialKey(needs.wire) !== materialKey(held?.wire)) differences.push({ label: "Провод", need: needs.wire, now: held?.wire ?? "" });
  if (needs.contact && materialKey(needs.contact) !== materialKey(held?.contact)) differences.push({ label: "Клемма", need: needs.contact, now: held?.contact ?? "" });
  const applicator = held?.values?.applicator ?? "";
  if (needs.applicator && !(applicator && applicatorCodes(needs.applicator).has(applicatorKey(applicator))))
    differences.push({ label: "Аппликатор", need: needs.applicator, now: applicator });
  return differences.length ? { kind: "needed", differences } : { kind: "fits" };
}

/** Короткие слова для ячейки «Наладка»: «подходит» / «нужна: провод, клемма» / «». */
export function verdictWord(verdict: SetupVerdict): string {
  if (verdict.kind === "fits") return "подходит";
  if (verdict.kind === "needed") return `нужна: ${verdict.differences.map((item) => item.label.toLocaleLowerCase("ru")).join(", ")}`;
  return "";
}

/** Строка для полосы наладки: «нужна наладка: Провод RTK 031 (стоит ПВАМ 0,5)». */
export function verdictText(verdict: SetupVerdict): string {
  if (verdict.kind === "fits") return "наладка подходит — новая не нужна";
  if (verdict.kind === "needed") return `нужна наладка: ${verdict.differences
    .map((item) => `${item.label} ${item.need}${item.now ? ` (стоит ${item.now})` : ""}`).join("; ")}`;
  return "";
}

/** Сделано после «+N»: от записанного итога, не ниже нуля. */
export const plus = (recorded: number | null | undefined, step: number) => Math.max(0, (recorded ?? 0) + step);
