import { useEffect, useState } from "react";
import "./warehouseReceipt.css";
import { api, failureText } from "./api";
import { PageWindow } from "./PageWindow";
import { plural } from "./format";

/* «Закрыть поставку…» (owner 10.12.2026): a delivery whose read УПД scan has lines that will never be accepted (a line
   taken elsewhere, a miscounted scan) is closed with a reason; it is no longer offered or joined, no stock moves. */

export type Unaccepted = { lines: number; accepted: number; missing: string[]; finished?: boolean };

export const closeDeliveryApi = {
  unaccepted: (id: string) => api<Unaccepted>(`/api/stock/receipts/${encodeURIComponent(id)}/unaccepted`),
  close: (id: string, reason: string) =>
    api<{ id: string }>(`/api/stock/receipts/${encodeURIComponent(id)}/close`, { method: "POST", body: JSON.stringify({ reason }) }),
};

/** «из 5 строк скана принято 4; не принята: …» — what the confirmation names. */
export function unacceptedText(state: Unaccepted): string {
  if (!state.lines) return "Скан УПД не прочитан — сколько строк в поставке, неизвестно.";
  const rest = state.missing.length;
  return `Из ${state.lines} ${plural(state.lines, ["строки", "строк", "строк"])} скана принято ${state.accepted}`
    + (rest ? `; ${plural(rest, ["не принята", "не приняты", "не приняты"])}: ${state.missing.join("; ")}.` : ".");
}

export function CloseDeliveryWindow({ id, title, warning = "", onClose, onDone }: { id: string; title: string; warning?: string; onClose: () => void; onDone: () => void }) {
  const [state, setState] = useState<Unaccepted | null>(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    closeDeliveryApi.unaccepted(id).then((answer) => { if (live) setState(answer); },
      (reason_) => { if (live) setError(failureText(reason_, "Не удалось прочитать, что не принято")); });
    return () => { live = false; };
  }, [id]);

  async function close() {
    setBusy(true);
    setError("");
    try {
      await closeDeliveryApi.close(id, reason.trim());
      onDone();
    } catch (failure) {
      setError(failureText(failure, "Поставка не закрыта"));
      setBusy(false);
    }
  }

  return <PageWindow label="Закрыть поставку" width={560} close={onClose}>
    <div className="panel wr-ask">
      <h2>Закрыть поставку?</h2>
      <p className="wr-close-what">{title}</p>
      {state ? <p>{unacceptedText(state)}</p> : error ? null : <p className="empty">Загрузка…</p>}
      {warning && <p className="warning-inline" role="alert">{warning}</p>}
      <p>Закрытая поставка больше не предлагается, в неё нельзя принимать строки; склад не меняется. Чтобы принять оставшееся, начните новую поставку с тем же УПД.</p>
      <label className="wr-close-reason">Причина (обязательно)
        <textarea aria-label="Причина закрытия" rows={3} maxLength={500} value={reason} disabled={busy}
          onChange={(event) => setReason(event.target.value)} />
      </label>
      {error && <p className="error-banner" role="alert">{error}</p>}
      <div className="wr-ask-actions wr-ask-split">
        <button type="button" className="danger" disabled={busy || !reason.trim() || !state || state.finished === true} onClick={() => void close()}>Закрыть поставку</button>
        <button type="button" className="secondary" autoFocus disabled={busy} onClick={onClose}>Вернуться</button>
      </div>
    </div>
  </PageWindow>;
}
