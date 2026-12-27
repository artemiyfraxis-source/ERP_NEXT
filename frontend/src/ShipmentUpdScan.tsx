import { useEffect, useMemo, useRef, useState } from "react";
import { failureText, shippingApi, type Shipment, type WarehouseReceiptScan } from "./api";
import { PageWindow } from "./PageWindow";
import { ScanDeviceLine } from "./ScanAgent";
import { NOTHING, ServerSaid, serverWords, type Result } from "./ServerSaid";
import { applyUpdAnswer } from "./ShipmentData";
import { shipmentTitle } from "./shipmentTitle";
import { useConfirm } from "./useConfirm";
import { useUpdScan } from "./useUpdScan";

/* «Сканировать УПД…» карточки отправки: бумажная УПД со сканера ПК склада, несколько страниц — одним документом. Прочитанное
   (файл, №, дата, счёт из «Основания») сразу ложится в отправку; другой уже внесённый № без ответа человека не меняется.
   Файл с диска или телефона загружают в самой карточке. */
export function ShipmentUpdScan({ shipment, close, onApplied }: { shipment: Shipment; close: () => void; onApplied: (next: Shipment) => void }) {
  const title = shipmentTitle(shipment);
  // Каждая страница кладёт документ заново — поверх версии из прошлого ответа.
  const latest = useRef(shipment);
  if (shipment.version > latest.current.version) latest.current = shipment;
  const live = useRef(true);
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);
  const [applying, setApplying] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<Result>(NOTHING);
  const [confirm, confirmWindow] = useConfirm();
  const ask = (typed: string, found: string) => confirm({ title: `Заменить № УПД на «${found}»?`,
    text: `В отправке записан «${typed}», в документе «${found}». «Отмена» оставит «${typed}».`, action: `Заменить на «${found}»` });

  const apply = async (answer: WarehouseReceiptScan) => {
    const found = (answer.recognised.upd_number ?? "").trim(), typed = latest.current.upd_number.trim();
    if (!live.current) return;  // окно закрыли, пока документ читался: отправку не трогаем
    setApplying(true); setError(""); setResult(NOTHING);
    try {
      let number: "replace" | "keep" = found && typed && typed !== found && !await ask(typed, found) ? "keep" : "replace";
      if (!live.current) return;
      let saved = await applyUpdAnswer(latest.current, answer, number);
      if (saved.status === "conflict") {
        number = await ask(saved.current, saved.found) ? "replace" : "keep";
        if (!live.current) return;
        saved = await applyUpdAnswer(latest.current, answer, number);
      }
      if (saved.status === "conflict") throw new Error("Отгрузка изменилась — закройте окно и повторите");
      latest.current = saved.shipment;
      onApplied(saved.shipment);
      setResult({ done: !found ? "Скан УПД приложен, № в документе не найден — впишите его в карточке" : number === "keep" ? `Скан УПД приложен, № оставлен прежний — ${typed}`
        : `УПД № ${found} внесён${saved.invoice ? `, № счёта ${saved.invoice} — в проект` : ""}`, said: serverWords(saved) });
    } catch (reason) { setError(failureText(reason, "Не удалось приложить УПД")); }
    finally { setApplying(false); }
  };
  const answerRef = useRef(apply);
  answerRef.current = apply;
  const api = useMemo(() => shippingApi.updScan(shipment.id), [shipment.id]);
  const scan = useUpdScan(api, (answer) => void answerRef.current(answer));
  const reading = scan.scanning || applying;
  const leave = () => { scan.cancel(); close(); };

  return <PageWindow label={`Сканировать УПД · ${title}`} close={leave} size="s" replace>
    {scan.agentDialogs()}
    {confirmWindow}
    <section className="panel intake-pin">
      <header className="page-head"><h2>Сканировать УПД · {title}</h2>
        <button type="button" className="win-x" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={leave}>×</button></header>
      {error && <div className="error-banner" role="alert">{error}</div>}
      <ServerSaid done={result.done} said={result.said} />
      <ScanDeviceLine />
      {(scan.statusText || applying) && <p className={`wr-scan-status${scan.error ? " error" : ""}`} role="status">{applying ? "Вношу УПД в отправку…" : scan.statusText}</p>}
      <div className="intake-window-actions">
        {scan.status && <button type="button" className="secondary" onClick={() => scan.cancel()}>Остановить</button>}
        {scan.pages.length > 0 && <button type="button" className="secondary" disabled={reading} onClick={() => void scan.fromScanner(true)}>Сканировать заново</button>}
        <button type="button" className="primary" disabled={reading} onClick={() => void scan.fromScanner(!scan.pages.length)}>{scan.pages.length > 0 ? "+ Страница" : "Сканировать"}</button>
      </div>
    </section>
  </PageWindow>;
}
