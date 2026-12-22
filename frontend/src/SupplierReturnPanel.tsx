import { useEffect, useMemo, useState, type FormEvent } from "react";
import { AutoTextarea } from "./AutoTextarea";
import { failureText, receivingApi, type SupplierReturnCandidate } from "./api";
import { useUnsavedGuard } from "./EditSection";
import { formatNumber } from "./format";
import { PageWindow } from "./PageWindow";
import { PrefilledQuantity, ReceivingFrame, isQuantity } from "./ReceivingDeliveryFields";
import { sumQuantities } from "./receivingByUpdLogic";
import { useConfirm } from "./useConfirm";

const title = (line: SupplierReturnCandidate) => line.name || line.article;
/** Сколько вернуть, если число не меняли: вся принятая позиция. */
const wholeOf = (line: SupplierReturnCandidate) => line.fact_quantity ?? line.accepted_quantity ?? "";

/** RC-6 «Возврат поставщику» (SUPPLYMAP SupplierReturn.gs): принятые позиции одной поставки уходят
 *  поставщику с общей причиной; по каждой, что лежит на складе, ставится списание. */
export function SupplierReturnPanel({ onDone, onClose }: { onDone: () => void; onClose: () => void }) {
  const [lines, setLines] = useState<SupplierReturnCandidate[] | null>(null);
  const [reasons, setReasons] = useState<string[]>([]);
  const [modes, setModes] = useState<Record<string, string>>({});
  const [picked, setPicked] = useState<Record<string, string>>({});
  const [filter, setFilter] = useState("");
  const [reason, setReason] = useState("");
  const [mode, setMode] = useState<"wait" | "close">("close");
  const [claim, setClaim] = useState("");
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [error, setError] = useState("");
  const [report, setReport] = useState("");
  const [confirm, confirmWindow] = useConfirm();

  async function load() {
    setLoadError("");
    try {
      const result = await receivingApi.supplierReturnCandidates();
      setLines(result.lines);
      setReasons(result.reasons);
      setModes(result.modes);
    } catch (failure) {
      setLoadError(failureText(failure, "Не удалось загрузить принятые позиции"));
    }
  }

  useEffect(() => { void load(); }, []);

  const shown = useMemo(() => {
    const words = filter.trim().toLowerCase().split(/\s+/).filter(Boolean);
    if (!lines || !words.length) return lines ?? [];
    return lines.filter((line) => {
      const text = [line.legacy_id, line.name, line.article, line.supplier, line.order_number, line.grn ?? ""].join(" ").toLowerCase();
      return words.every((word) => text.includes(word));
    });
  }, [lines, filter]);

  const chosen = (lines ?? []).filter((line) => line.id in picked);
  const quantityOf = (line: SupplierReturnCandidate) => picked[line.id]?.trim() || wholeOf(line);
  const unknown = chosen.filter((line) => !isQuantity(quantityOf(line)));
  const dirty = chosen.length > 0 || Boolean(reason || claim.trim() || comment.trim());
  useUnsavedGuard(dirty, "Возврат поставщику");
  // Что спишется со склада, по единицам: «20 шт, 5 м».
  const units = new Map<string, string[]>();
  for (const line of chosen) if (line.stock_balance !== null && isQuantity(quantityOf(line))) units.set(line.unit, [...(units.get(line.unit) ?? []), quantityOf(line)]);
  const writeOff = [...units].map(([unit, values]) => `${formatNumber(sumQuantities(values))} ${unit}`).join(", ");

  function toggle(line: SupplierReturnCandidate, checked: boolean) {
    setReport("");
    setPicked((current) => {
      const next = { ...current };
      if (checked) next[line.id] = "";
      else delete next[line.id];
      return next;
    });
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || unknown.length) return;
    if (!chosen.length) { setError("Не выбрано ни одной позиции."); return; }
    if (!reason) { setError("Укажите причину возврата."); return; }
    setError("");
    if (!await confirm({
      title: `Вернуть поставщику ${chosen.length} поз.?`, action: `Вернуть ${chosen.length} поз.`, danger: true,
      text: `${writeOff ? `Со склада спишется ${writeOff}. ` : ""}${modes[mode] ?? ""}`,
    })) return;
    setBusy(true);
    try {
      const items = chosen.map((line) => ({ id: line.id, version: line.version, quantity: quantityOf(line) }));
      const result = await receivingApi.returnToSupplier({ items, reason, mode, claim: claim.trim(), comment: comment.trim() });
      setReport(result.message);
      setPicked({}); setReason(""); setClaim(""); setComment("");
      await load();
      onDone();
    } catch (failure) {
      setError(failureText(failure, "Возврат не оформлен"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <PageWindow label="Возврат поставщику" size="table" dirty={dirty} close={onClose}>
      <form className="panel rcv-win" onSubmit={(event) => void submit(event)}>
        <ReceivingFrame title="Возврат поставщику" sub="Отметьте, что уходит. Один акт — одна позиция, причина общая." close={onClose} error={error} foot={<>
          <p className="rcv-foot-note">{unknown.length > 0 && <span className="rcv-bad">не указано количество у <b>{unknown.length}</b>{writeOff ? " · " : ""}</span>}{writeOff && <>спишется со склада: <b>{writeOff}</b></>}</p>
          <button type="button" className="secondary" data-window-close="" disabled={busy} onClick={onClose}>Отмена</button>
          <button type="submit" className="primary danger" disabled={busy || !chosen.length || unknown.length > 0}>{busy ? "Оформляем…" : chosen.length ? `Вернуть ${chosen.length} поз.` : "Вернуть"}</button>
        </>}>
          {report && <div className="success-banner" role="status">{report}</div>}
          {loadError ? <div className="error-banner" role="alert">{loadError} <button type="button" className="secondary small" onClick={() => void load()}>Повторить</button></div>
            : !lines ? <div className="empty">Загрузка…</div>
            : !lines.length ? <div className="empty">Принятых позиций нет — возвращать нечего.</div> : <>
              <label className="rcv-search">Поиск<input value={filter} placeholder="заказ, поставщик, ГРН, наименование" onChange={(event) => setFilter(event.target.value)} /></label>
              <table className="rcv-table">
                <thead><tr><th /><th>Наименование</th><th>Поставщик</th><th>Заказ</th><th>ГРН</th><th>Склад</th><th className="num">Есть</th><th className="num">Вернуть</th><th className="fill" aria-hidden="true" /></tr></thead>
                <tbody>
                  {shown.map((line) => (
                    <tr key={line.id}>
                      <td className="pick"><input type="checkbox" aria-label={`Вернуть: ${title(line)}, ${line.legacy_id}`} checked={line.id in picked} disabled={busy} onChange={(event) => toggle(line, event.target.checked)} /></td>
                      <td className="name" title={line.legacy_id}><span>{title(line)}</span></td>
                      <td className="supplier" data-label="Поставщик">{line.supplier}</td>
                      <td className="nowrap" data-label="Заказ">{line.order_number || "—"}</td>
                      <td className="nowrap" data-label="ГРН">{line.grn ?? "—"}</td>
                      <td className="nowrap" data-label="Склад">{line.stock_balance !== null ? line.stock_warehouse : "не разложена"}</td>
                      <td className="num" data-label="Есть">{formatNumber(line.stock_balance ?? wholeOf(line))} {line.unit}</td>
                      <td className="num" data-label="Вернуть">{line.id in picked && <PrefilledQuantity label={`Количество: ${title(line)}, ${line.legacy_id}`} zeroHint="не возвращаете — снимите галочку у строки" value={picked[line.id]} fallback={wholeOf(line)} disabled={busy} onChange={(value) => setPicked((current) => ({ ...current, [line.id]: value }))} />}</td>
                      <td className="fill" aria-hidden="true" />
                    </tr>
                  ))}
                  {!shown.length && <tr><td colSpan={9}>По этому поиску ничего нет.</td></tr>}
                </tbody>
              </table>
              <h3 className="rcv-sec">Причина и заказ</h3>
              <div className="rcv-fields">
                <label className="w2">Причина *<select aria-label="Причина" value={reason} disabled={busy} aria-invalid={error && !reason ? true : undefined} onChange={(event) => setReason(event.target.value)}><option value="">Выберите…</option>{reasons.map((item) => <option key={item}>{item}</option>)}</select></label>
                <label>№ претензии<input value={claim} disabled={busy} onChange={(event) => setClaim(event.target.value)} /></label>
                <label>Комментарий<AutoTextarea value={comment} disabled={busy} onChange={setComment} /></label>
                <fieldset className="rcv-checks w4" aria-label="Что с заказом">
                  {Object.entries(modes).map(([value, label]) => (
                    <label key={value}><input type="radio" name="supplier-return-mode" checked={mode === value} onChange={() => setMode(value as "wait" | "close")} />{label}</label>
                  ))}
                </fieldset>
              </div>
            </>}
        </ReceivingFrame>
      </form>
      {confirmWindow}
    </PageWindow>
  );
}
