import { NOTHING, ServerSaid, serverWords, type Result } from "./ServerSaid";
import { shipmentTitle } from "./shipmentTitle";
import { useEffect, useMemo, useState } from "react";
import { failureText, shippingApi, type Shipment } from "./api";
import { shopToday } from "./serverTime";
import { PageWindow } from "./PageWindow";
import { intakeApi, type DispatchShipment, type NoUpdApprover } from "./productionIntakeApi";
import { useCanPrint } from "./rights";
import { parseDecimal } from "./decimalInput";
import { checkQuantity, isQuantityError } from "./shipQuantity";
import { fetchBoxLabels, openBoxLabels, openShippingForms } from "./shippingPrint";
import { StatusChip as SharedChip } from "./StatusChip";
import { useConfirm } from "./useConfirm";
import "./shipping.css";

/* Общее для окон отправки на «Приёмке с производства»: статус, срок, готовность к отгрузке, печать, окна «Отметить
   отгруженной без данных» и «Разрешить без УПД», сетка коробов. Саму отправку смотрят и правят в одном месте — окне
   карточки доски (`IntakeCardWindow`, INT-12, 21.12.2026); прежние «Действия…» с формой документов убраны. */

/** Сообщение после действия: строка — успех (слова сервера из ответа окно добавит само), `Result` — успех и слова сервера, `{ partial }` — сделано не всё (как ошибка). */
export type Outcome = string | Result | { partial: string };
export type Mutate = (key: string, operation: () => Promise<unknown>, message: string | ((result: unknown) => Outcome)) => Promise<boolean>;

export const ACTIVE = ["Новая", "Собрана", "Упакована"];
const num = (value: string | number | null | undefined) => {
  const parsed = Number(String(value ?? "").replace(",", "."));
  return Number.isFinite(parsed) ? parsed : 0;
};
const round2 = (value: number) => Math.round(value * 100) / 100;
const today = () => shopToday();
export const withoutUpd = (shipment: Shipment) => shipment.upd_type === "БЕЗ УПД";

/** Ошибки, сообщение и «занято» одного окна: окно поверх страницы, её баннеров не видно. */
export function useMutate(reload: () => Promise<void> | void) {
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [result, setResult] = useState<Result>(NOTHING);
  const mutate: Mutate = async (key, operation, message) => {
    if (busy) return false;
    setBusy(key); setError(""); setResult(NOTHING);
    try {
      const answer = await operation();
      const outcome = typeof message === "function" ? message(answer) : message;
      const partial = typeof outcome === "object" && "partial" in outcome;
      if (partial) setError(outcome.partial); else setResult(typeof outcome === "string" ? { done: outcome, said: serverWords(answer) } : outcome);
      await reload();
      return !partial;
    } catch (reason) { setError(failureText(reason, "Операция не выполнена")); return false; }
    finally { setBusy(""); }
  };
  return { busy, error, notice: result.done, said: result.said, mutate, setError };
}

export function Banners({ error, notice, said }: { error: string; notice: string; said: string[] }) {
  return <>{error && <div className="error-banner" role="alert">{error}</div>}<ServerSaid done={notice} said={said} /></>;
}

/** Срок прошёл, а груз ещё не уехал. */
export function overdue(shipment: Shipment) {
  return Boolean(shipment.deadline) && String(shipment.deadline) < today() && ACTIVE.includes(shipment.status);
}

const STATUS_HINT: Record<string, string> = {
  "Новая": "заявка — ничего не набрано", "Собрана": "набрана, PL и DN не сформированы", "Упакована": "упакована, PL и DN готовы",
  "Отгружена": "уехала, не закрыта", "Закрыта": "уехала, документы на месте", "Отменена": "отменена, набранное вернулось на склад",
};
export function ShipStatus({ status }: { status: string }) {
  return <SharedChip status={status} title={STATUS_HINT[status]} />;
}

/** УПД без файла отгрузить нельзя, кроме ЭДО и «Без УПД» (сервер, `mark_shipped`). */
export const needsUpdFile = (shipment: Shipment) => !["ЭДО", "БЕЗ УПД"].includes(shipment.upd_type ?? "") && !shipment.upd_url;
/** Что держит отгрузку из-за УПД; у «Без УПД» сервер пишет «разрешение на отгрузку без УПД», пока его не дали. */
const UPD_GAPS = ["тип УПД", "№ УПД", "файл УПД", "разрешение на отгрузку без УПД"];
/** Отгружают набранное: собранную (самовывоз) или упакованную отправку. */
const SHIPPABLE = ["Собрана", "Упакована"];
const picked = (shipment: Shipment) => shipment.lines.some((line) => num(line.picked) > 0);

/** Отгрузить можно: слово сервера `ready_to_ship` (собрана или упакована, что-то набрано, всего хватает). */
export const readyToShip = (shipment: DispatchShipment) =>
  shipment.ready_to_ship ?? (SHIPPABLE.includes(shipment.status) && picked(shipment) && (shipment.missing_ship ?? []).length === 0);
/** Трек вписать можно: слово сервера `ready_for_track`; без него — не хватает только трека. */
export const readyForTrack = (shipment: DispatchShipment) =>
  shipment.ready_for_track ?? ((shipment.missing_ship ?? []).length > 0 && (shipment.missing_ship ?? []).every((gap) => gap === "трек-номер"));
/** Самого УПД нет: тип не выбран, «Без УПД» или бумажная без номера и файла (запасной путь для старого ответа без
 *  `no_upd_offered`; сервер с 20.11 предлагает «Без УПД…» и ЭДО без №). */
export function updAbsent(shipment: Shipment) {
  if (!shipment.upd_type || withoutUpd(shipment)) return true;
  if (shipment.upd_type === "ЭДО") return false;
  return !shipment.upd_number.trim() && !shipment.upd_url;
}
/** Держит только УПД, и его нет совсем (и трек, который без УПД не вписать) — можно разрешить отгрузку без УПД по ПИН.
 *  Решает сервер (`no_upd_offered`); без этого поля (старый ответ) — по словам `missing_ship` и самому УПД. */
export function onlyUpdBlocks(shipment: DispatchShipment) {
  if (shipment.no_upd_offered !== undefined) return shipment.no_upd_offered && !shipment.no_upd_approved_by;
  if (!SHIPPABLE.includes(shipment.status) || !picked(shipment) || readyToShip(shipment) || shipment.no_upd_approved_by || !updAbsent(shipment)) return false;
  const gaps = shipment.missing_ship ?? [];
  return gaps.some((gap) => UPD_GAPS.includes(gap)) && gaps.every((gap) => UPD_GAPS.includes(gap) || gap === "трек-номер");
}

/** Печать PL, DN и этикеток коробов отправки: общая у карточки и окна «Документы». DN печатается, когда внесены данные
 *  (слова сервера `missing_data`). */
export function useShipmentPrint(shipment: Shipment) {
  const [printError, setPrintError] = useState("");
  const canPrintDocs = useCanPrint();
  const dnGaps = ACTIVE.includes(shipment.status) ? shipment.missing_data ?? [] : [];
  const print = async (document: "pl" | "dn") => {
    setPrintError("");
    try { openShippingForms((await shippingApi.print(shipment.id, document)).forms); }
    catch (reason) { setPrintError(failureText(reason, "Не удалось подготовить печать")); }
  };
  const printLabels = async () => {
    setPrintError("");
    try { openBoxLabels((await fetchBoxLabels(shipment.id)).labels); }
    catch (reason) { setPrintError(failureText(reason, "Не удалось подготовить этикетки")); }
  };
  return { print, printLabels, printError, canPrintDocs, dnGaps };
}

export interface CardRights { canManage: boolean; canWarehouse: boolean; canEdit: boolean; canUnship: boolean }

/** «Отгрузить без данных…» (владелец 18.11): груз уехал, а данных доставки нет — отправка становится «Отгружена»,
 *  пробелы остаются «не заполнено» и вносятся позже; закроется сама, когда всё внесено. Только полный доступ. */
export function ShipWithoutDataWindow({ shipment, gaps, close, mutate }: { shipment: DispatchShipment; gaps: string[]; close: () => void; mutate: Mutate }) {
  const [reason, setReason] = useState("");
  const [day, setDay] = useState(shopToday());
  const [busy, setBusy] = useState(false);
  const noUpd = Boolean(shipment.no_upd_offered);
  const ready = Boolean(reason.trim() && day) && !busy;
  async function submit() {
    if (!ready) return;
    setBusy(true);
    const saved = await mutate(`shipbare:${shipment.id}`, () => shippingApi.shipWithoutData(shipment.id, shipment.version, reason.trim(), day),
      (result) => {
        const outcome = result as { closed?: boolean };
        return outcome.closed ? `Отгружено и закрыто: ${shipmentTitle(shipment)}` : `Отмечена отгруженной без данных: ${shipmentTitle(shipment)}. Не заполнено: ${gaps.join(", ")}`;
      });
    setBusy(false);
    if (saved) close();
  }
  // INT-10: одно название в меню, заголовке и кнопке; запись разрешения без УПД на ваше имя — предупреждением над кнопкой.
  return <PageWindow label={`Отметить отгруженной без данных · ${shipmentTitle(shipment)}`} close={close} size="s">
    <form className="panel intake-pin" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
      <header className="page-head"><h2>Отметить отгруженной без данных · {shipmentTitle(shipment)}</h2>
        <button type="button" className="secondary small" onClick={close}>Закрыть</button></header>
      <p className="muted">Груз уже уехал. Не заполнено — останется видно и вносится позже:</p>
      <ul aria-label="Не заполнено">{gaps.map((gap) => <li key={gap} className="tone-warn">{gap}</li>)}</ul>
      <div className="form-grid intake-pin-grid">
        <label className="ship-span2">Почему без данных<input aria-label="Почему без данных" maxLength={2000} placeholder="например: данные внесём после отпуска менеджера" value={reason} onChange={(event) => setReason(event.target.value)} /></label>
        <label>Дата отгрузки<input aria-label="Дата отгрузки" type="date" max={shopToday()} value={day} onChange={(event) => setDay(event.target.value)} /></label>
      </div>
      {noUpd && <div className="warning-inline" role="status">Без УПД — разрешение запишется на ваше имя</div>}
      <div className="intake-window-actions">
        <button type="submit" className="primary" disabled={!ready}>{busy ? "Отмечаем…" : "Отметить отгруженной"}</button>
      </div>
    </form>
  </PageWindow>;
}

/** «Разрешить без УПД» (владелец 29.10): уполномоченный (Артемий, Зингер, Касаточкин) выбирает себя и вводит ПИН на
 *  экране кладовщика своим разрешительным ПИН (задаётся в личной карточке, не PIN входа) — разрешение на одну эту
 *  отправку. Неверный ПИН, «не задан» и блокировку объясняет сервер. */
export function NoUpdWindow({ shipment, close, mutate }: { shipment: DispatchShipment; close: () => void; mutate: Mutate }) {
  const [approvers, setApprovers] = useState<NoUpdApprover[] | null>(null);
  const [approver, setApprover] = useState("");
  const [pin, setPin] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let live = true;
    intakeApi.noUpdApprovers()
      .then((list) => { if (live) { setApprovers(list); if (list.length === 1) setApprover(list[0].id); } })
      .catch((reason) => { if (live) { setApprovers([]); setError(failureText(reason, "Не удалось загрузить список уполномоченных")); } });
    return () => { live = false; };
  }, []);
  const name = approvers?.find((item) => item.id === approver)?.name ?? "";
  const nobody = approvers !== null && !approvers.length;
  async function submit() {
    if (busy || !approver || !pin.trim()) return;
    setBusy(true); setError("");
    // Неверный ПИН и блокировку показывает само окно словами сервера; успех — сообщение окна отправок и перезагрузка.
    let result: unknown;
    try { result = await intakeApi.approveNoUpd(shipment.id, { version: shipment.version, approver_id: approver, pin: pin.trim() }); }
    catch (reason) { setPin(""); setError(failureText(reason, "Разрешение не принято")); setBusy(false); return; }
    setBusy(false);
    close();
    await mutate(`noupd:${shipment.id}`, async () => result, `Отгрузка без УПД разрешена: ${shipmentTitle(shipment)} — ${name}`);
  }
  return <PageWindow label={`Отгрузка без УПД · ${shipmentTitle(shipment)}`} close={close} size="s">
    <form className="panel intake-pin" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
      <header className="page-head"><h2>Отгрузка без УПД · {shipmentTitle(shipment)}</h2>
        <button type="button" className="td-x" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={close}>×</button></header>
      {!nobody && <p className="muted">Разрешение на одну эту отправку. Уполномоченный выбирает себя и вводит свой разрешительный ПИН (не PIN входа).</p>}
      {error && <div className="error-banner" role="alert">{error}</div>}
      {nobody && !error && <div className="warning-inline" role="status">Разрешить некому: ни у одного уполномоченного не задан разрешительный ПИН. Его задаёт сам сотрудник в личном кабинете.</div>}
      {!nobody && <><div className="form-grid intake-pin-grid">
        <label>Кто разрешает<select aria-label="Кто разрешает" value={approver} disabled={!approvers} onChange={(event) => setApprover(event.target.value)}>
          <option value="">{!approvers ? "загрузка…" : "выберите"}</option>
          {(approvers ?? []).map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
        <label>Разрешительный ПИН<input aria-label="Разрешительный ПИН" type="password" inputMode="numeric" autoComplete="off" maxLength={12} value={pin} onChange={(event) => setPin(event.target.value)} /></label>
      </div>
      <div className="intake-window-actions">
        <button type="submit" className="primary" disabled={busy || !approver || !pin.trim()}>{busy ? "Проверяем…" : "Разрешить отгрузку без УПД"}</button>
      </div></>}
    </form>
  </PageWindow>;
}

interface BoxDraft { kind: string; dims: string; net: string; gross: string; seal: string; q: Record<string, string> }

/** Сетка «КБ × BXN», характеристики каждого места и примечания для ТК: «Сформировать» — PL и DN, «Перевыпустить» — заново. */
export function BoxesEditor({ shipment, busy, mutate, onDone }: { shipment: Shipment; busy: string; mutate: Mutate; onDone: () => void }) {
  const packed = useMemo(() => {
    const order: Array<{ index: string; name: string; qty: number; unit: string }> = [];
    for (const line of shipment.lines) {
      if (!(num(line.picked) > 0)) continue;
      const found = order.find((item) => item.index === line.item_index);
      if (found) found.qty = round2(found.qty + num(line.picked)); else order.push({ index: line.item_index, name: line.name, qty: num(line.picked), unit: line.unit });
    }
    return order;
  }, [shipment]);
  const blank = (): BoxDraft => ({ kind: "Короб", dims: "", net: "", gross: "", seal: "", q: {} });
  const [boxes, setBoxes] = useState<BoxDraft[]>(() => (shipment.boxes ?? []).length
    ? shipment.boxes.map((box) => ({ kind: box.kind, dims: box.dims, net: box.net, gross: box.gross, seal: box.seal, q: Object.fromEntries(box.items.map((item) => [item.item_index, item.quantity])) }))
    : [{ ...blank(), q: Object.fromEntries(packed.map((item) => [item.index, String(item.qty)])) }]);
  const [tkNote, setTkNote] = useState(shipment.tk_note);
  const [confirm, confirmWindow] = useConfirm();
  const resize = (wanted: number) => {
    const count = Math.max(1, Math.min(30, Math.floor(wanted) || 1));
    setBoxes((current) => {
      const next = current.map((box) => ({ ...box, q: { ...box.q } }));
      while (next.length < count) next.push(blank());
      // Убранные короба не теряют количество: оно возвращается в последний оставшийся.
      while (next.length > count) {
        const gone = next.pop()!; const last = next[next.length - 1];
        for (const item of packed) last.q[item.index] = String(round2(num(last.q[item.index]) + num(gone.q[item.index])) || "");
      }
      return next;
    });
  };
  const change = (index: number, patch: Partial<BoxDraft>) => setBoxes((current) => current.map((box, position) => position === index ? { ...box, ...patch } : box));
  /** Количество в месте — через `parseDecimal`: «1 000» — тысяча, «abc» — отказ под полем (раньше молча 0). */
  const boxProblem = (box: BoxDraft, item: { index: string; unit: string }): string => {
    const text = box.q[item.index];
    if (text === undefined || text.trim() === "") return "";
    const checked = checkQuantity(text, { unit: item.unit, allowZero: true });
    return isQuantityError(checked) ? checked.error : "";
  };
  const hasBoxProblem = boxes.some((box) => packed.some((item) => boxProblem(box, item)));
  const submit = async () => {
    if (hasBoxProblem) return;
    if (shipment.pl_number && !await confirm({ title: `Перевыпустить ${[shipment.pl_number, shipment.dn_number].filter(Boolean).join(" и ")}?`,
      text: "Прежние документы и этикетки станут недействительны — их придётся перепечатать.", action: "Перевыпустить" })) return;
    send();
  };
  const send = () => void mutate(`boxes:${shipment.id}`, () => shippingApi.boxes(shipment.id, {
    version: shipment.version, tk_note: tkNote,
    boxes: boxes.map((box) => ({ kind: box.kind, dims: box.dims, net: box.net, gross: box.gross, seal: box.seal,
      items: packed.map((item) => ({ item_index: item.index, quantity: String(parseDecimal(box.q[item.index]) ?? 0) })).filter((item) => num(item.quantity) > 0) })),
  }), shipment.pl_number ? `Перевыпущены: ${shipment.pl_number} и ${shipment.dn_number}` : "Отгрузочные документы сформированы").then((saved) => { if (saved) onDone(); });
  const fields: Array<[keyof BoxDraft, string, string]> = [["kind", "Вид упаковки", "Короб"], ["dims", "Габариты ШхДхВ, см", "30х30х30"], ["net", "Вес нетто, кг", "13,6"], ["gross", "Вес брутто, кг", "14,2"], ["seal", "Пломба №", ""]];
  return <div className="ship-boxes">
    <div className="ship-boxes-head"><strong>{shipment.pl_number ? "Перевыпустить документы" : "Отгрузочные документы"} · {shipmentTitle(shipment)}</strong>
      <label className="ship-inline">Коробов<input aria-label="Коробов" type="number" min="1" max="30" value={boxes.length} onChange={(event) => resize(Number(event.target.value))} /></label></div>
    <div className="table-scroll"><table className="ship-lines"><thead><tr><th>КБ</th><th className="num">Упак.</th>{boxes.map((_, index) => <th key={index}>BXN {index + 1}</th>)}</tr></thead><tbody>
      {packed.map((item) => <tr key={item.index}><td><strong>{item.index}</strong><small>{item.name}</small></td><td className="num">{item.qty}</td>{boxes.map((box, index) => <td key={index}><input className={boxProblem(box, item) ? "ship-qty invalid" : "ship-qty"} aria-invalid={boxProblem(box, item) ? true : undefined} type="text" inputMode="decimal" autoComplete="off" aria-label={`${item.index} в BXN ${index + 1}`} value={box.q[item.index] ?? ""} onChange={(event) => change(index, { q: { ...box.q, [item.index]: event.target.value } })} />{boxProblem(box, item) && <small className="tone-danger ship-row-error" role="alert">{boxProblem(box, item)}</small>}</td>)}</tr>)}
      {fields.map(([key, label, placeholder]) => <tr key={key}><td colSpan={2}>{label}</td>{boxes.map((box, index) => <td key={index}><input aria-label={`${label} BXN ${index + 1}`} placeholder={placeholder} value={String(box[key] ?? "")} onChange={(event) => change(index, { [key]: event.target.value })} /></td>)}</tr>)}
    </tbody></table></div>
    <label>Примечания для ТК<textarea rows={2} value={tkNote} onChange={(event) => setTkNote(event.target.value)} /></label>
    <div className="ship-actions"><button type="button" className="primary" disabled={Boolean(busy) || hasBoxProblem} onClick={() => void submit()}>{shipment.pl_number ? "Перевыпустить" : "Сформировать"}</button><button type="button" className="secondary" onClick={onDone}>Отмена</button></div>
    {confirmWindow}
  </div>;
}
