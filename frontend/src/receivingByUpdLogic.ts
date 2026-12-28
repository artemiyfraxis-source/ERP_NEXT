import { NO_QUANTITY } from "./ReceivingDeliveryFields";
import type { ReceivingLine, UpdConfidence, UpdProposal, UpdProposalRow } from "./api";
import type { Tone } from "./statusTone";

/** «Принять по УПД»: how a waiting line was found. */
export const CONFIDENCE: Record<Exclude<UpdConfidence, "">, { label: string; tone: Tone; title: string }> = {
  invoice: { label: "по счёту", tone: "success", title: "Счёт из «Основания передачи» УПД и позиция совпали" },
  article: { label: "по артикулу", tone: "success", title: "Совпал артикул" },
  name: { label: "по названию", tone: "info", title: "Совпало наименование — проверьте позицию" },
  weak: { label: "слабое", tone: "warning", title: "Совпало лишь часть слов — отметьте, только если это она" },
};

/** One УПД row's share on a waiting line. */
export interface UpdShare { index: number; quantity: string; check?: boolean; wire?: boolean; colors?: string[]; printed?: { article: string; name: string } }

/** What a pre-filled delivery row carries besides the hand-typed fields. */
export interface UpdRowState {
  line: ReceivingLine;
  ticked: boolean;
  document: string;
  shares: UpdShare[];
  confidence: UpdConfidence;
  warnings: string[];
  wire?: boolean;
  colors?: string[];
  says?: Array<[string, string[]]>;
  choices?: string[];
  fixed?: boolean;
  ticks?: boolean;
  /** the answer about the colour of the rows on the line now: "" — the ordered one came, else the colour that came */
  came?: string;
}

/** What `colorQuestion` and `colorAnswers` read of a delivery row. */
type Coloured = Partial<Pick<UpdRowState, "shares" | "wire" | "colors" | "says" | "choices" | "fixed" | "came">>;

/** What of a УПД row goes with its share: a wire is compared by colour wherever the row is laid. */
const ofRow = (row: UpdProposalRow | undefined): Partial<UpdShare> => row ? {
  ...(row.check ? { check: true } : {}), ...(row.wire ? { wire: true } : {}), ...(row.colors?.length ? { colors: row.colors } : {}),
  printed: { article: row.article ?? "", name: row.upd_name || row.name || "" },
} : {};

const told = (says: Array<[string, string[]]>) => says.map(([where, colors]) => colors.length ? `в ${where} — ${colors.join(", ")}` : `в ${where} цвет не указан`);
const only = (colors: string[] | undefined, one: string) => colors?.length === 1 && colors[0] === one;

/** A hookup wire the УПД names by another colour than its lot would get: «в УПД — зелёный, в заказе — чёрный — проверьте цвет»,
 *  each question once; "" — nothing to ask, or it was answered. The server asks the same (`wire_names.pair_question`). */
export function colorQuestion(row: Coloured): string {
  if (row.came !== undefined) return "";
  const says = row.says ?? [];
  const asked = (row.shares ?? []).filter((share) => {
    const printed = share.colors ?? [];
    if (!share.wire && !row.wire) return false;
    if (!printed.length && says.every(([, colors]) => !colors.length)) return false;
    return !(printed.length === 1 && only(row.colors, printed[0]) && says.every(([, colors]) => !colors.length || only(colors, printed[0])));
  }).map((share) => `${told([["УПД", share.colors ?? []], ...says]).join(", ")} — проверьте цвет`);
  return [...new Set(asked)].join("; ");
}

/** The answers: `ordered` — the colour the lot is called by without another word («» — it names none or several), `others` —
 *  what may have come instead, `printed` — the one of them the УПД names («» — none: nothing is offered as chosen). */
export function colorAnswers(row: Coloured): { ordered: string; others: string[]; printed: string } {
  const ordered = row.colors?.length === 1 ? row.colors[0] : "";
  const printed = row.fixed ? [] : (row.shares ?? []).flatMap((share) => share.colors?.length === 1 ? share.colors : []);
  const others = [...new Set([...printed, ...(row.choices ?? [])])].filter((color) => color !== ordered);
  return { ordered, others, printed: others.find((color) => printed.includes(color)) ?? "" };
}

const SCALE = 1_000_000;

function toUnits(value: string) {
  const number = Number(String(value ?? "").replace(",", ".").trim());
  return Number.isFinite(number) ? Math.round(number * SCALE) : 0;
}

/** «6» + «4» → «10», without floating noise («0.1» + «0.2» → «0.3»). */
export function sumQuantities(values: string[]) {
  const total = values.reduce((sum, value) => sum + toUnits(value), 0);
  return String(total / SCALE);
}

/** «шт.», «штук», «pcs» → «шт»: the order's unit against the УПД's. */
export function unitKey(value: string | null | undefined) {
  const text = String(value ?? "").trim().toLowerCase().replace(/ё/g, "е").replace(/\.$/, "");
  if (/^(шт|штук|штука|pcs|pc)$/.test(text)) return "шт";
  if (/^(м|метр|метра|метров|пог\.?\s?м|мп|m)$/.test(text)) return "м";
  if (/^(уп|упак|упаковка|упаковки)$/.test(text)) return "уп";
  if (/^(рул|рулон|рулона)$/.test(text)) return "рул";
  return text;
}

/** The row's quantity in the line's unit: the shelf figure, else the invoiced one when that is the line's unit. */
export function rowQuantity(row: UpdProposalRow, line: ReceivingLine) {
  const wanted = unitKey(line.unit);
  if (row.quantity && unitKey(row.unit) === wanted) return row.quantity;
  if (row.invoice_quantity && unitKey(row.invoice_unit) === wanted) return row.invoice_quantity;
  return row.quantity || row.invoice_quantity || "";
}

/** What was read of a line whose quantity is doubtful (one of its УПД rows is marked); null — an ordinary line. "" — nothing. */
export function doubtful(shares: UpdShare[] | undefined): string | null {
  if (!shares?.some((share) => share.check)) return null;
  return shares.every((share) => Number(share.quantity) > 0) ? sumQuantities(shares.map((share) => share.quantity)) : "";
}

/** «По УПД» of these rows: their sum; a doubtful one fills nothing — the storekeeper types or confirms it. */
const documentOfShares = (shares: UpdShare[]) => doubtful(shares) === null ? sumQuantities(shares.map((share) => share.quantity)) : NO_QUANTITY;

/** The rows as the proposal pre-fills them: matched lines ticked with their «По УПД». */
export function initialRows(proposal: UpdProposal): UpdRowState[] {
  const printed = new Map(proposal.rows.map((row) => [row.index, row]));
  return proposal.lines.map((item) => ({
    line: item.line,
    ticked: item.ticked,
    // An unread quantity is never shown (or sent) as the ordered one.
    document: item.check || (item.rows.length > 0 && !item.document_quantity) ? NO_QUANTITY : item.document_quantity,
    shares: item.rows.map((share) => ({ ...share, ...ofRow(printed.get(share.index)) })),
    confidence: item.confidence,
    warnings: item.warnings,
    ...(item.wire ? { wire: true } : {}),
    colors: item.colors, says: item.says, choices: item.choices, fixed: item.fixed, ticks: item.ticks,
  }));
}

/** The line ids a УПД row is on now. */
export function rowTargets<T extends { line: ReceivingLine; shares?: UpdShare[] }>(rows: T[], index: number) {
  return rows.filter((row) => (row.shares ?? []).some((share) => share.index === index)).map((row) => row.line.id);
}

/** «Принять как…»: the УПД row leaves the lines it was on (their «По УПД» drops by its share, a line left with no row
 *  is unticked) and the chosen line takes it whole and is ticked; "" — the row goes nowhere. */
export function reassignRow<T extends { line: ReceivingLine; ticked: boolean; document: string; shares?: UpdShare[]; came?: string; ticks?: boolean }>(
  rows: T[], row: UpdProposalRow, target: string,
): T[] {
  return rows.map((current) => {
    const shares = current.shares ?? [];
    const own = shares.some((share) => share.index === row.index);
    if (current.line.id === target) {
      if (own && shares.length === 1) return current;
      const next = [...shares.filter((share) => share.index !== row.index), { index: row.index, quantity: rowQuantity(row, current.line), ...ofRow(row) }];
      // another row on the line — another colour to look at: the earlier answer was not about it
      return { ...current, shares: next, document: documentOfShares(next), ticked: true, ticks: true, came: undefined };
    }
    if (!own) return current;
    const rest = shares.filter((share) => share.index !== row.index);
    return { ...current, shares: rest, document: rest.length ? documentOfShares(rest) : "", ticked: rest.length > 0 && current.ticked };
  });
}

const pluralRows = (count: number) => `${count} ${count % 10 === 1 && count % 100 !== 11 ? "строка" : count % 10 >= 2 && count % 10 <= 4 && (count % 100 < 12 || count % 100 > 14) ? "строки" : "строк"}`;

/** «Склад → Поставка»: «Эти позиции ожидаются в Приёмке (3 строки, заказы З-1, З-2)»; nothing matched — "". */
export function expectedBanner(proposal: UpdProposal | null) {
  const matched = proposal?.lines.filter((item) => item.rows.length > 0).length ?? 0;
  if (!proposal || !matched) return "";
  const orders = proposal.orders.length ? `, ${proposal.orders.length === 1 ? "заказ" : "заказы"} ${proposal.orders.join(", ")}` : "";
  return `Эти позиции ожидаются в Приёмке (${pluralRows(matched)}${orders})`;
}

/** The title of a УПД row: article · name as printed. */
export function rowTitle(row: UpdProposalRow) {
  return [...new Set([row.article, row.upd_name || row.name].map((value) => (value ?? "").trim()).filter(Boolean))].join(" · ");
}
