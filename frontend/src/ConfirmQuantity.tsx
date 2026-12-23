import { ApiError } from "./api";

/** The number the server asks to confirm for a refused line (`detail.code` «quantity_check»): what was read of the УПД,
 *  "" — nothing was. Null — another refusal. */
export function quantityAsked(reason: unknown): { read: string; lineId?: string } | null {
  const detail = reason instanceof ApiError ? reason.detail as { code?: unknown; read_quantity?: unknown; line_id?: unknown } | null | undefined : null;
  if (!detail || typeof detail !== "object" || detail.code !== "quantity_check") return null;
  return { read: String(detail.read_quantity ?? ""), ...(typeof detail.line_id === "string" ? { lineId: detail.line_id } : {}) };
}

/** «Верно: 250 шт» — the storekeeper's word about a doubtful quantity. A click or Space only: the Enter a barcode scanner
 *  ends with must not say it for him when the key happens to have the focus. */
export function ConfirmQuantity({ text, label, disabled, onConfirm }: { text: string; label: string; disabled?: boolean; onConfirm: () => void }) {
  return <button type="button" className="secondary small" disabled={disabled} aria-label={label} onClick={onConfirm}
    onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); event.stopPropagation(); } }}>Верно: {text}</button>;
}
