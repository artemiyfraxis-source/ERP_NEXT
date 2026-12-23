/** «Верно: 250 шт» — the storekeeper's word about a doubtful quantity. A click or Space only: the Enter a barcode scanner
 *  ends with must not say it for him when the key happens to have the focus. */
export function ConfirmQuantity({ text, label, disabled, onConfirm }: { text: string; label: string; disabled?: boolean; onConfirm: () => void }) {
  return <button type="button" className="secondary small" disabled={disabled} aria-label={label} onClick={onConfirm}
    onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); event.stopPropagation(); } }}>Верно: {text}</button>;
}
