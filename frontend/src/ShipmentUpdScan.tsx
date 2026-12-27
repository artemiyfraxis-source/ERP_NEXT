import { useEffect, useMemo, useRef, useState } from "react";
import { nextPress } from "./actionOutcomes";
import { ApiError, failureText, shippingApi, type Shipment, type WarehouseReceiptScan } from "./api";
import { PageWindow } from "./PageWindow";
import { useCanAct, useCanScan } from "./rights";
import { ScanDeviceLine } from "./ScanAgent";
import { ScanReadingLines, useScanReread } from "./scanReread";
import { NOTHING, ServerSaid, serverWords, type Result } from "./ServerSaid";
import type { Report } from "./ShipmentCard";
import { shipmentTitle } from "./shipmentTitle";
import { heldWords, laySeenAnswer, seenUpd, StaleShipment, type HeldValue } from "./updSheets";
import { useConfirm } from "./useConfirm";
import { useUpdScan } from "./useUpdScan";
import { HandKey } from "./VnaHandKey";

/* «Сканировать УПД…» карточки отправки: бумажная УПД со сканера ПК склада, несколько страниц — одним документом. Прочитанное
   (файл, №, дата, счёт из «Основания») сразу ложится в отправку; другой уже внесённый № без ответа человека не меняется.
   Файл с диска или телефона загружают в самой карточке. */
export function ShipmentUpdScan({ shipment, close, onApplied, onStale, onLate }: {
  shipment: Shipment; close: () => void; onApplied: (next: Shipment) => void;
  /** Отправку изменили на другом ПК: карточка перечитывает её сразу. */
  onStale: () => Promise<void> | void;
  /** Окно закрыли, пока УПД вносилась: чем кончилось, говорит карточка. */
  onLate: Report;
}) {
  const title = shipmentTitle(shipment);
  // Каждая страница кладёт документ заново — поверх версии из прошлого ответа.
  const latest = useRef(shipment);
  if (shipment.version > latest.current.version) latest.current = shipment;
  // С чем открыли сканирование: что с тех пор изменили на другом ПК, без ответа человека не заменяется. Меняет её только
  // удачная запись — не отказ, не «Отмена» и не следующий лист.
  const seen = useRef(seenUpd(shipment));
  const live = useRef(true);
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);
  const [applying, setApplying] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<Result>(NOTHING);
  /** Прочитанное, которое не легло не по своей вине (отправку изменили, связь пропала): вносится ещё раз без нового скана. */
  const [waiting, setWaiting] = useState<WarehouseReceiptScan | null>(null);
  /** Сервер отверг документ: к его страницам новые не подклеиваются. */
  const [refused, setRefused] = useState(false);
  const [confirm, confirmWindow] = useConfirm();
  const ask = (typed: string, found: string) => confirm({ title: `Заменить № УПД на «${found}»?`,
    text: `В отправке записан «${typed}», в документе «${found}». «Отмена» оставит «${typed}».`, action: `Заменить на «${found}»` });

  const askHeld = (changes: HeldValue[]) => confirm({ title: "Заменить то, что внесли, пока вы сканировали?",
    text: <>{changes.map((change) => <div key={change.field}>{heldWords(change)}</div>)}</>, action: "Заменить", danger: true });

  const apply = async (answer: WarehouseReceiptScan) => {
    if (!live.current) return;  // окно закрыли, пока документ читался: отправку не трогаем
    setApplying(true); setError(""); setResult(NOTHING); setWaiting(null); setRefused(false);
    const press = nextPress();
    try {
      const typed = latest.current.upd_number.trim();
      const saved = await laySeenAnswer(latest.current, answer, seen.current, ask, askHeld, () => live.current);
      if (!saved) {
        if (live.current) { setError("Скан не внесён: УПД отправки осталась как есть"); setWaiting(answer); }
        return;
      }
      latest.current = saved.shipment;
      seen.current = seenUpd(saved.shipment);
      onApplied(saved.shipment);
      const done = { done: saved.remark ? "Скан УПД приложен, № и дата не внесены" : !saved.found ? "Скан УПД приложен, № в документе не найден — впишите его в карточке" : saved.kept ? `Скан УПД приложен, № оставлен прежний — ${typed || saved.shipment.upd_number}`
        : `УПД № ${saved.found} внесён${saved.invoice ? `, № счёта ${saved.invoice} — в проект` : ""}`, said: [...serverWords(saved), ...(saved.remark ? [saved.remark] : [])] };
      if (live.current) setResult(done); else void onLate(done, press);
    } catch (reason) {
      const stale = reason instanceof StaleShipment || (reason instanceof ApiError && reason.status === 409);
      if (stale) await onStale();
      const words = stale ? new StaleShipment().message : failureText(reason, "Не удалось приложить УПД");
      if (!live.current) { void onLate({ error: `УПД со скана: ${words}` }, press); return; }
      const byServer = !stale && reason instanceof ApiError && reason.status < 500;
      setError(byServer ? `${words}. Скан не внесён: следующая страница начнёт документ заново` : words);
      if (byServer) setRefused(true); else setWaiting(answer);
    }
    finally { setApplying(false); }
  };
  const answerRef = useRef(apply);
  answerRef.current = apply;
  const api = useMemo(() => shippingApi.updScan(shipment.id), [shipment.id]);
  const scan = useUpdScan(api, (answer) => void answerRef.current(answer));
  const reread = useScanReread(api.scanJob);
  // «Прочитать заново» — право «Склад», ответ опрашивает право сканировать, как в приёмке.
  const canReread = [useCanAct("warehouse"), useCanScan()].every(Boolean);
  const lost = scan.lost;
  const pages = refused ? 0 : scan.pages.length;
  const reading = scan.scanning || applying || Boolean(reread.running);
  const leave = () => { scan.cancel(); reread.stop(); close(); };
  const start = (fresh: boolean) => { setError(""); setRefused(false); setWaiting(null); void scan.fromScanner(fresh); };
  /** Скан сохранён, ответа о нём нет: читается он же, а не новый лист. */
  const again = async () => {
    if (!lost) return;
    const answer = lost.read ?? (await reread.read(lost.file))?.answer;
    if (!answer || !live.current) return;
    if (!lost.pages) { await scan.resume([...lost.before, answer]); return; }
    scan.found();
    await answerRef.current(answer);
  };
  // Слова общего чтения написаны для приёмки: у отправки поставки нет.
  const scanWords = scan.statusText.replace(" — проведите поставку вручную", lost ? ". Скан сохранён" : "");

  return <PageWindow label={`Сканировать УПД · ${title}`} close={leave} size="s" replace>
    {scan.agentDialogs()}
    {confirmWindow}
    <section className="panel intake-pin icw-scan">
      <header className="page-head"><h2>Сканировать УПД · {title}</h2>
        <button type="button" className="win-x" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={leave}>×</button></header>
      {error && <div className="error-banner" role="alert">{error}</div>}
      <ServerSaid done={result.done} said={result.said} />
      <ScanDeviceLine />
      {(scanWords || applying) && !reread.running && <p className={`wr-scan-status${scan.error ? " error" : ""}`} role="status">{applying ? "Вношу УПД в отправку…" : scanWords}</p>}
      <ScanReadingLines reread={reread} file={lost?.file ?? ""} trouble="" others={false} />
      {lost && !canReread && <p className="wr-scan-status">Этот скан не прочитан: «{pages > 0 ? "Сканировать заново" : "Сканировать"}» или загрузите файл в карточке</p>}
      <div className="intake-window-actions">
        {scan.status && <button type="button" className="secondary" onClick={() => scan.cancel()}>Остановить</button>}
        {lost && canReread && <HandKey className="secondary" disabled={reading} onPress={() => void again()}>Прочитать заново</HandKey>}
        {waiting && <button type="button" className="secondary" disabled={reading} onClick={() => void apply(waiting)}>Внести ещё раз</button>}
        {pages > 0 && <button type="button" className="secondary" disabled={reading} onClick={() => start(true)}>Сканировать заново</button>}
        <button type="button" className="primary" disabled={reading} onClick={() => start(!pages)}>{pages > 0 ? "+ Страница" : "Сканировать"}</button>
      </div>
    </section>
  </PageWindow>;
}
