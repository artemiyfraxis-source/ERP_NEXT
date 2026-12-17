import type { MarkLabelSource, MarkLabel, MarkSerialRange } from "./markSerial";
import { hasMarkSerial, markLabelList } from "./markSerial";
import { countLabel, formatNumber } from "./format";
import type { PrintPage } from "./print";
import type { ProductionWorkSession } from "./api";

export interface CuttingMember {
  id: string;
  task_id: string;
  operation_id: string;
  task_version: number;
  task_number: string;
  project: string;
  item: string;
  name: string;
  position: number;
  assembly_quantity: number;
  blank_quantity: string;
  operation_quantity: string;
  cables_per_assembly: string | number;
  cut_length_mm: string | number | null;
  labels: MarkLabelSource[];
  good: string;
  defects: string;
  membership_state: "active" | "split" | "cancelled";
  state: "waiting" | "assigned" | "started" | "done" | "split" | "cancelled";
  operator_ids: string[];
  planned_start: string | null;
  planned_finish: string | null;
  norm_seconds: number;
  boxes: { id: string; number: string; quantity: string }[];
  etk_url: string;
  /** Tube cuts of this КБ (group kind «tubes»): material, cut length, pieces. */
  tubes?: CuttingTube[];
  /** Combined group (recipe_version 3): this КБ's own lines and whether all of them are done. */
  lines?: CuttingLine[];
  kb_done?: boolean;
}

export interface CuttingStrip { length_mm: number | null; mode: string }

/** One piece type of a КБ in a combined group (wire / tube / mark): what to cut or print, how many, how many are done. */
export interface CuttingLine {
  member_id: string; task_id: string; task_number: string; item: string; item_name: string;
  key: string; kind: CuttingKind;
  setup_key: string; setup_change: boolean; setup_text: string;
  art: string; name: string;
  length_mm: number | null;
  strip_a: CuttingStrip | null; strip_b: CuttingStrip | null;
  text: string; place: string;
  plan: number; done: number; left: number;
  /** Pieces «Вернуть» may take back: done above what the КБ already handed in (good + defects); 0 — nothing. */
  returnable?: number;
  warnings: string[];
}

export interface CuttingMachine { model: string; label: string; unit_id: string | null; unit_label: string | null }
export interface CuttingProgress { kb_done: number; kb_total: number; pieces_done: number; pieces_total: number }
export interface CuttingAssignOptions {
  operators: { id: string; name: string }[];
  machines: { id: string; label: string; model: string }[];
  default_machine_id: string | null;
  /** Why the machines of some КБ could not be read («КБ9: …»); null — all read. */
  machines_error?: string | null;
}

export interface CuttingTube { material: string; length_mm: string | number; quantity: string | number }

export type CuttingKind = "cut" | "labels" | "tubes";

export interface CuttingGroup {
  id: string;
  number: string;
  version: number;
  /** «КБ9, КБ12: назначено без станка (в ЭТК — ОБ.094, ОБ.095)»: read from the allocations on every load. */
  machine_warnings?: string[];
  recipe_version: number;
  recipe_key: string;
  /** Kind of the preparation PF (owner 20.11); missing in old groups. */
  kind?: CuttingKind;
  kind_name?: string;
  project: string;
  site: string;
  state: "open" | "frozen" | "cancelled";
  membership_frozen: boolean;
  partial_view?: boolean;
  /** Some active member is pinned to an older ETK revision than the issued one. */
  etk_stale?: boolean;
  planned_start: string | null;
  planned_finish: string | null;
  norm_seconds: number;
  rows: CuttingMember[];
  /** Combined group (recipe_version 3) only; old groups lack them. */
  machine?: CuttingMachine | null;
  progress?: CuttingProgress;
  lines?: CuttingLine[];
  session?: ProductionWorkSession | null;
  downtime?: { id: string; reason: string; reason_name: string; comment: string; started_at: string } | null;
}

export interface CuttingSubmission {
  member_id: string;
  good_quantity: string;
  defect_quantity: string;
  defect_character: string;
  defect_description: string;
}

/** Новая коробка сдачи группы; код, количество, КБ и этап — для «Подпишите коробку» (нет у ответа старого сервера). */
export interface CuttingOutput {
  member_id: string; output_id: string; box_id: string; box_number: string;
  box_code?: string | null; quantity?: string; item?: string; operation_position?: number; closed_at?: string | null;
}

export interface CuttingWorkResult {
  group: CuttingGroup;
  outputs: CuttingOutput[];
}

export const cuttingState: Record<CuttingMember["state"], string> = {
  waiting: "Не назначено", assigned: "Назначено", started: "В работе", done: "Выполнено", split: "Выдано отдельно", cancelled: "Отменено",
};

/** Printed / remaining labels per КБ: `GET /api/production/marking/progress?group_id=…`. `printed`/`remaining` count
 *  items (serials); `remaining_labels` — label pieces still to print, numbered and fixed («Печатать оставшиеся»);
 *  `total_labels` / `printed_labels` — label pieces in all and printed (owner 23.11; missing from older servers). */
export interface MarkingProgressRow { task_id: string; task_number: string; item: string; quantity: number; printed: number; remaining: number; remaining_labels: number;
  total_labels?: number; printed_labels?: number }
export interface MarkingProgress { rows: MarkingProgressRow[]; printed: number; remaining: number; remaining_labels: number; total_labels?: number; printed_labels?: number }

/** Distinct projects of the shown КБ, in member order: a split hint appears only when there are several. */
export function cuttingProjects(rows: readonly CuttingMember[]): string[] {
  return [...new Set(rows.map((row) => row.project))];
}

export interface ProjectShare { project: string; quantity: number }

function shares(entries: readonly ProjectShare[]): ProjectShare[] {
  const sum = new Map<string, number>();
  for (const entry of entries) sum.set(entry.project, (sum.get(entry.project) ?? 0) + entry.quantity);
  return [...sum].map(([project, quantity]) => ({ project, quantity }));
}

/** «708К.: 50 шт; 709К.: 30 шт». */
export function sharesText(items: readonly ProjectShare[]): string {
  return items.map((item) => `${item.project}: ${formatNumber(item.quantity)} шт`).join("; ");
}

/** One physical tube cut of the group: material × length, planned pieces over the shown КБ (owner 23.11). */
export interface TubeTotal { key: string; material: string; length: number | null; quantity: number; projects: ProjectShare[] }

/** Tube pieces of the shown КБ summed by exact material and normalized length («15», «15,0», 15 → one row), sorted by
 *  material, then length. `row.tubes` are full-run requirements: the sum is «План», never «Осталось». `missing` — КБ
 *  without tube data or with a quantity that is not a number: they are named, not counted as zero. */
export function tubeTotals(rows: readonly CuttingMember[]): { rows: TubeTotal[]; missing: string[] } {
  const totals = new Map<string, { material: string; length: string; parts: ProjectShare[] }>();
  const missing: string[] = [];
  for (const row of rows) {
    const tubes = row.tubes ?? [];
    const bad = !tubes.length || tubes.some((tube) => !Number.isFinite(Number(tube.quantity)) || Number(tube.quantity) < 0 || String(tube.quantity).trim() === "");
    if (bad) { missing.push(row.item); continue; }
    for (const tube of tubes) {
      const material = String(tube.material ?? "").trim();
      const length = lengthKey(tube.length_mm);
      const key = `${material}\u0000${length}`;
      const total = totals.get(key) ?? { material, length, parts: [] };
      total.parts.push({ project: row.project, quantity: Number(tube.quantity) });
      totals.set(key, total);
    }
  }
  const result = [...totals].map(([key, total]) => ({
    key, material: total.material, length: total.length === "" ? null : Number(total.length),
    quantity: total.parts.reduce((sum, part) => sum + part.quantity, 0), projects: shares(total.parts),
  }));
  result.sort((a, b) => a.material.localeCompare(b.material, "ru") || (a.length ?? Infinity) - (b.length ?? Infinity));
  return { rows: result, missing };
}

/** How many tube pieces go to each project; one line per cut when the group has several sizes. Empty — one project. */
export function tubeProjectHint(rows: readonly CuttingMember[], totals: readonly TubeTotal[]): string[] {
  if (cuttingProjects(rows).length < 2 || !totals.length) return [];
  if (totals.length === 1) return [sharesText(totals[0].projects)];
  return totals.map((total) => `${total.material || "—"} · ${total.length == null ? "—" : `${formatNumber(total.length)} мм`} — ${sharesText(total.projects)}`);
}

/** Label pieces of the shown КБ (owner 23.11): total / printed / remaining, plus what is left per project. Null —
 *  progress not loaded, or a shown КБ has no progress row or no label counts (older server): unknown, never zero. */
export interface LabelTotals { total: number; printed: number; remaining: number; projects: ProjectShare[] }

export function labelTotals(rows: readonly CuttingMember[], progress: MarkingProgress | null): LabelTotals | null {
  if (!progress) return null;
  const byTask = new Map(progress.rows.map((item) => [item.task_id, item]));
  const seen = new Set<string>();
  const parts: { project: string; total: number; printed: number; remaining: number }[] = [];
  for (const row of rows) {
    if (seen.has(row.task_id)) continue;
    seen.add(row.task_id);
    const item = byTask.get(row.task_id);
    if (!item || typeof item.total_labels !== "number" || typeof item.printed_labels !== "number") return null;
    parts.push({ project: row.project, total: item.total_labels, printed: item.printed_labels, remaining: item.remaining_labels });
  }
  return {
    total: parts.reduce((sum, part) => sum + part.total, 0),
    printed: parts.reduce((sum, part) => sum + part.printed, 0),
    remaining: parts.reduce((sum, part) => sum + part.remaining, 0),
    projects: shares(parts.map((part) => ({ project: part.project, quantity: part.remaining }))),
  };
}

export const cuttingKindTitle: Record<CuttingKind, string> = { cut: "Резка кабеля", labels: "Печать этикеток", tubes: "Резка трубок" };

/** The card look: a kind group shows only its own table; an old mixed group (no kind, or a cut group that still carries
 *  label layouts from the pre-split «Заготовки» PF) keeps the single wide table with the label block. */
export function cuttingLook(group: CuttingGroup): CuttingKind | "mixed" | "batch" {
  if (group.recipe_version === 3) return "batch";
  if (group.kind === "labels" || group.kind === "tubes") return group.kind;
  if (group.kind === "cut" && cuttingRows(group).every((row) => !row.labels?.length)) return "cut";
  return "mixed";
}

export function cuttingRows(group: CuttingGroup): CuttingMember[] {
  return group.rows.filter((row) => row.membership_state === "active").sort((a, b) => a.position - b.position);
}

/** Lines of a combined group in server order (order_lines) — the group's flat list, else the active members' own. */
export function batchLines(group: CuttingGroup): CuttingLine[] {
  const active = new Set(cuttingRows(group).map((row) => row.id));
  const all = group.lines ?? group.rows.flatMap((row) => row.lines ?? []);
  return all.filter((line) => active.has(line.member_id));
}

export type BatchItem =
  | { type: "setup"; key: string; text: string; pieces: number; positions: number }
  | { type: "line"; key: string; line: CuttingLine };

/** Table rows of the batch: a separator before each setup block (a line with `setup_change`), then its lines. The
 *  filter «только невыполненные» and the search (КБ number, wire / tube / label text) keep a block's separator only
 *  while some of its lines are shown; the separator counts the shown lines. */
export function batchItems(lines: readonly CuttingLine[], options: { onlyOpen?: boolean; query?: string } = {}): BatchItem[] {
  const words = (options.query ?? "").toLowerCase().split(/\s+/).filter(Boolean);
  const blocks: CuttingLine[][] = [];
  for (const line of lines) {
    if (!blocks.length || line.setup_change) blocks.push([]);
    blocks[blocks.length - 1].push(line);
  }
  const items: BatchItem[] = [];
  for (const block of blocks) {
    const shown = block.filter((line) => (!options.onlyOpen || line.left > 0) && words.every((word) =>
      [line.item, line.art, line.name, line.text, line.item_name].join(" ").toLowerCase().includes(word)));
    if (!shown.length) continue;
    const head = block[0];
    if ((head.setup_change || !items.length) && head.setup_text) items.push({ type: "setup", key: `setup:${head.member_id}:${head.key}`, text: head.setup_text,
      pieces: shown.reduce((sum, line) => sum + line.plan, 0), positions: shown.length });
    for (const line of shown) items.push({ type: "line", key: `${line.member_id}:${line.key}`, line });
  }
  return items;
}

/** «ПЗ-0085…ПЗ-0101» by task number order; one number when the group has one КБ. */
export function taskRange(rows: readonly CuttingMember[]): string {
  const numbers = rows.map((row) => row.task_number).sort((a, b) => a.localeCompare(b, "ru", { numeric: true }));
  return numbers.length < 2 ? numbers[0] ?? "" : `${numbers[0]}…${numbers[numbers.length - 1]}`;
}

/** Длина реза одной записью: «325», «325,00», 325 → «325». */
export function lengthKey(value: string | number | null | undefined): string {
  const number = Number(String(value ?? "").replace(",", ".").replace(/\s/g, ""));
  return value === null || value === undefined || String(value).trim() === "" || !Number.isFinite(number) ? "" : String(number);
}

/** Счёт станка за прогон этой длины (штук провода) → «Годные» по КБ той же длины (штук ПФ), по порядку, не больше
 *  остатка КБ (владелец 19.11.2026: «Сдать группу» заполняется числом станка, подтверждает оператор). → {КБ: штук}. */
export function machineGood(rows: CuttingMember[], lengthMm: string, count: number): Record<string, string> {
  const result: Record<string, string> = {};
  let left = count;
  for (const row of rows) {
    if (lengthKey(row.cut_length_mm) !== lengthKey(lengthMm)) continue;
    const planned = Number(row.operation_quantity);
    // Проводов на ПФ — как сервер считает сдачу (`cables_per_assembly`), не заготовки ÷ ПФ: у КБ с несколькими ПФ на
    // изделие это дало бы больше годных, чем нарезано. Нет поля (ответ старого сервера) — прежний расчёт, не 1.
    const served = Number(row.cables_per_assembly);
    const perUnit = served > 0 ? served : planned > 0 ? Number(row.blank_quantity) / planned || 1 : 1;
    const remaining = Math.max(0, planned - Number(row.good) - Number(row.defects));
    const units = Math.max(0, Math.min(remaining, Math.floor(left / perUnit + 1e-9)));
    result[row.id] = String(units);
    left -= units * perUnit;
  }
  return result;
}

export type CuttingLabel = MarkLabel & { id: string; item: string; task: string };

/** Use the original KB's issued serial range; never invent a group numbering sequence. */
export function cuttingLabels(group: CuttingGroup, ranges: Readonly<Record<string, MarkSerialRange | undefined>>): CuttingLabel[] {
  return cuttingRows(group).flatMap((row) => {
    const range = ranges[row.id];
    if (row.labels.some((mark) => hasMarkSerial(String(mark.text ?? ""))) && (!range
      || !Number.isSafeInteger(range.first) || !Number.isSafeInteger(range.last) || range.first < 1
      || range.last - range.first + 1 !== row.assembly_quantity)) {
      throw new Error(`Нет номеров изделий для ${row.item} — откройте инструкцию задания`);
    }
    return markLabelList(row.labels, range ?? { first: 1, last: row.assembly_quantity }).map((label, index) => ({
      ...label, id: `${row.id}:${index}`, item: row.item, task: row.task_number,
    }));
  });
}

export function cuttingLabelsTitle(labels: readonly CuttingLabel[]): string {
  return `Этикетки: ${countLabel(labels.length, ["вид", "вида", "видов"])}, ${formatNumber(labels.reduce((sum, label) => sum + label.quantity, 0))} шт.`;
}

export function cuttingLabelsPage(group: CuttingGroup, labels: readonly CuttingLabel[]): PrintPage {
  return {
    title: "Этикетки группы",
    subtitle: `${group.project} · ${group.number} · ${cuttingLabelsTitle(labels)}`,
    blocks: [{ table: { columns: ["КБ", "Задание", "Надпись", "Материал", "Место", "Длина, мм", "Количество, шт"],
      rows: labels.map((label) => [label.item, label.task, label.text, label.material, label.place, label.length, String(label.quantity)]) } }],
    sign: "Напечатал: ____________ / ________ Дата: ______    Проверил: ____________ / ________ Дата: ______",
  };
}
