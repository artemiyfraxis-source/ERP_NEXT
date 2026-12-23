import { useId, type ReactNode } from "react";
import type { ReceivingLine } from "./api";
import { QualityChip } from "./GrnFields";
import { formatDate, formatNumber } from "./format";
import { shopToday } from "./serverTime";
import { StatusChip } from "./StatusChip";
import "./TdIssuesPanel.css";
import "./receiving.css";

/* Общее для окон «Приёмки»: рамка окна, поле количества с подставленным числом, итог контроля одной строкой. */

/** Окно по стандарту: шапка с ×, прокручиваемая середина, строка действий внизу. × и `data-window-close` спрашивают сами
 *  (`PageWindow` `dirty`). */
export function ReceivingFrame({ title, sub, chip, close, foot, error, children }: {
  title: ReactNode; sub?: ReactNode; chip?: ReactNode; close: () => void; foot?: ReactNode;
  /** Отказ — над кнопками: виден, где бы ни стояла прокрутка. */
  error?: string; children: ReactNode;
}) {
  return <>
    <header className="rcv-head">
      <h2>{title}</h2>{sub && <span className="rcv-sub">{sub}</span>}{chip}
      <button type="button" className="td-x" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={close}>×</button>
    </header>
    <div className="rcv-body">{children}</div>
    {error && <div className="error-banner rcv-error" role="alert">{error}</div>}
    {foot && <footer className="rcv-foot">{foot}</footer>}
  </>;
}

/** «9 998» − «10 000» без шума дробей; не число — null. */
export function quantityDiff(left: string | null | undefined, right: string | null | undefined): number | null {
  const [a, b] = [left, right].map((value) => Number(String(value ?? "").trim().replace(",", ".") || NaN));
  return Number.isFinite(a) && Number.isFinite(b) ? Math.round((a - b) * 1_000_000) / 1_000_000 : null;
}

/** Количество стёрли или набрали не число: значение поля вместо числа. Пусто ("") — поле не трогали, действует подставленное. */
export const NO_QUANTITY = "—";
/** Число больше нуля — его можно записать. */
export const isQuantity = (value: string | null | undefined) => Number(String(value ?? "").trim().replace(",", ".")) > 0;

/** Введён ноль — не пустое поле и не ошибка набора. */
export const isZero = (value: string) => Boolean(value.trim()) && Number(value.trim().replace(",", ".")) === 0;

/** Количество, которое будет записано, — всегда числом. `value` — введённое человеком, пусто — действует `fallback`
 *  (по УПД, по заказу): он и показан, приглушённо. Стёртое или неверное остаётся на экране как есть и подставленным числом
 *  НЕ заменяется — ни при уходе из поля, ни при нажатии кнопки: наверх уходит `NO_QUANTITY`, экран не даёт провести. */
export function PrefilledQuantity({ value, fallback, onChange, disabled, label, describedBy, zeroHint, check }: {
  /** Прочитанное число под сомнением: поле пустое и жёлтое, число — бледно, пока его не ввели или не подтвердили. */
  check?: string;
  /** Что делать с нулём: «не пришло — снимите галочку у строки». */
  zeroHint?: string;
  value: string; fallback: string; onChange: (value: string) => void; disabled?: boolean; label: string; describedBy?: string;
}) {
  const wrong = !isQuantity(value.trim() || fallback);
  const shown = value.trim() || fallback;
  return <input type="number" min="0.000001" step="any" required inputMode="decimal" className={`${value.trim() ? "qty" : "qty auto"}${check !== undefined ? " check" : ""}`} placeholder={check ? `${check}?` : undefined}
    aria-label={label} aria-describedby={describedBy} aria-invalid={wrong || undefined} title={!wrong ? undefined : check !== undefined ? "Проверьте количество по документу" : zeroHint && isZero(shown) ? zeroHint : "Укажите количество больше нуля"}
    disabled={disabled} value={shown === NO_QUANTITY ? "" : shown}
    onFocus={(event) => event.currentTarget.select()}
    onChange={(event) => onChange(event.target.value.trim() || NO_QUANTITY)} />;
}

/** То же поле с подписью и строкой под ним: откуда число («как в заказе») или чем оно отличается. */
export function QuantityField({ caption, note, warn, bad, ...field }: Omit<Parameters<typeof PrefilledQuantity>[0], "label" | "describedBy"> & {
  caption: string; note: string; warn?: boolean; bad?: boolean;
}) {
  const id = useId();
  return <div className="rcv-qty-field">
    <span className="rcv-label" aria-hidden="true">{caption}</span>
    <PrefilledQuantity {...field} label={caption} describedBy={id} />
    <small id={id} className={bad ? "rcv-note rcv-bad" : warn ? "rcv-note rcv-warn" : "rcv-note"}>{note}</small>
  </div>;
}

const AMOUNTS = [
  { when: "Недостача", word: "недостача", of: (line: ReceivingLine) => quantityDiff(line.document_quantity, line.fact_quantity) },
  { when: "Излишек", word: "излишек", of: (line: ReceivingLine) => quantityDiff(line.fact_quantity, line.document_quantity) },
  { when: "Недовоз", word: "недовоз", of: (line: ReceivingLine) => quantityDiff(line.ordered_quantity, line.document_quantity) },
];

/** Замечания, с которыми строка всё равно годна, — коротко, для чипа. */
const REMARKS: [string, string][] = [["Отсутствие / несоответствие документа по качеству", "без документа качества"], ["Отсутствие / несоответствие УПД", "без УПД"]];

/** Несоответствия количества словами с числом: «недостача 2 м»; остальные — как есть (`rest`). */
export function lineIssues(line: ReceivingLine): { amounts: string[]; rest: string[] } {
  const amounts: string[] = [];
  const rest: string[] = [];
  for (const item of line.nonconformities) {
    const known = AMOUNTS.find((entry) => item.startsWith(entry.when));
    if (!known) { rest.push(item); continue; }
    const amount = known.of(line);
    amounts.push(amount && amount > 0 ? `${known.word} ${formatNumber(amount)} ${line.unit}` : known.word);
  }
  return { amounts, rest };
}

/** Итог контроля одним чипом: «Годен, недостача 2 м» — не зелёное «ГОДЕН» рядом с красной причиной. Без несоответствий,
 *  не «годен» и при удержании по сроку — общий `QualityChip`. */
export function LineQuality({ line, quietLegacy = false }: { line: ReceivingLine; quietLegacy?: boolean }) {
  const expired = line.grn_contract_version === 1
    && ((line.expiry_date && line.expiry_date < shopToday()) || (line.expiry_required && !line.expiry_date));
  if (line.quality_state !== "RELEASED" || expired || !line.nonconformities.length) return <QualityChip passport={line} quietLegacy={quietLegacy} />;
  const { amounts, rest } = lineIssues(line);
  return <StatusChip tone="warning" title={[...line.nonconformities, line.quality_basis].filter(Boolean).join(" · ")}>
    Годен, {[...amounts, ...new Set(rest.map((item) => REMARKS.find(([start]) => item.startsWith(start))?.[1] ?? "есть замечания"))].join(", ")}
  </StatusChip>;
}

/** «УПД-771 от 04.10.2026»: номер, уже начатый с «УПД», второй раз так не называем. */
export function updTitle(line: Pick<ReceivingLine, "document_number" | "document_date">) {
  const number = (line.document_number ?? "").trim();
  if (!number) return "";
  return `${/^упд/i.test(number) ? number : `УПД № ${number}`}${line.document_date ? ` от ${formatDate(line.document_date)}` : ""}`;
}
