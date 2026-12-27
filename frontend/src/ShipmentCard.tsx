import { nextPress, type About, type Printing } from "./actionOutcomes";
import { NOTHING, ServerSaid, serverWords, type Result } from "./ServerSaid";
import { shipmentTitle } from "./shipmentTitle";
import { useEffect, useMemo, useRef, useState } from "react";
import { ApiError, failureText, shippingApi, type Shipment } from "./api";
import { shopToday } from "./serverTime";
import { PageWindow } from "./PageWindow";
import { intakeApi, type DispatchShipment, type NoUpdApprover } from "./productionIntakeApi";
import { useCanPrint } from "./rights";
import { useUnsavedGuard } from "./EditSection";
import { addBox, blankBox, boxesBody, boxesState, changeBox, filled, MAX_BOXES, removeBox, spread, type BoxDraft, type PackItem } from "./boxLayout";
import { BoxTable, LaidLine } from "./BoxTable";
import { fetchBoxLabels, openBoxLabels, openShippingForms } from "./shippingPrint";
import { useConfirm } from "./useConfirm";
import "./shipping.css";

/* Общее для окон отправки на «Приёмке с производства»: срок, готовность к отгрузке, печать, окна «Отметить
   отгруженной без данных» и «Разрешить без УПД», сетка коробов. Саму отправку смотрят и правят в одном месте — окне
   карточки доски (`IntakeCardWindow`, INT-12, 21.12.2026); прежние «Действия…» с формой документов убраны. */

/** Сообщение после действия: строка — успех (слова сервера из ответа окно добавит само), `Result` — успех и слова сервера, `{ partial }` — сделано не всё (как ошибка). */
export type Outcome = string | (Result & { docs?: About }) | { partial: string };
export type Mutate = (key: string, operation: () => Promise<unknown>, message: string | ((result: unknown) => Outcome)) => Promise<boolean>;

export const ACTIVE = ["Новая", "Собрана", "Упакована"];
const num = (value: string | number | null | undefined) => {
  const parsed = Number(String(value ?? "").replace(",", "."));
  return Number.isFinite(parsed) ? parsed : 0;
};
const round2 = (value: number) => Math.round(value * 100) / 100;
const today = () => shopToday();
export const withoutUpd = (shipment: Shipment) => shipment.upd_type === "БЕЗ УПД";

/** Чем кончилось действие маленького окна, когда самого окна уже нет, — в хранилище итогов экрана (`actionOutcomes.tsx`). */
export type Report = (outcome: Result | { error: string }, press: number) => Promise<void> | void;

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

/** Сам лист печати; отказ — исключением: где его сказать, решает экран. */
export async function printShipment(id: string, document: "pl" | "dn" | "labels"): Promise<void> {
  try {
    if (document === "labels") openBoxLabels((await fetchBoxLabels(id)).labels);
    else openShippingForms((await shippingApi.print(id, document)).forms);
  } catch (reason) { throw new Error(failureText(reason, document === "labels" ? "Не удалось подготовить этикетки" : "Не удалось подготовить печать"), { cause: reason }); }
}

/** Печать PL, DN и этикеток коробов отправки: общая у карточки и окна «Документы». DN печатается, когда внесены данные
 *  (слова сервера `missing_data`). `told` — итоги печати пишет хранилище экрана; без него отказ — в `printError`. */
export function useShipmentPrint(shipment: Shipment, told?: { printing: Printing; report: (document: "pl" | "dn" | "labels", error: string, press: number) => void }) {
  const [printError, setPrintError] = useState("");
  const canPrintDocs = useCanPrint();
  const dnGaps = ACTIVE.includes(shipment.status) ? shipment.missing_data ?? [] : [];
  const print = async (document: "pl" | "dn" | "labels") => {
    setPrintError("");
    const press = nextPress();
    const printed = told?.printing(shipment.id);
    let error = "";
    try { await printShipment(shipment.id, document); printed?.(); } catch (reason) { error = (reason as Error).message; }
    if (told) told.report(document, error, press); else setPrintError(error);
  };
  const printLabels = () => print("labels");
  return { print, printLabels, printError, canPrintDocs, dnGaps };
}

/** Отказ маленького окна — его же словами: отправку изменили — экран перечитывает её сразу, и повторяют уже поверх свежей. */
async function refusalOf(reason: unknown, fallback: string, onStale?: () => Promise<void> | void): Promise<string> {
  if (!(onStale && reason instanceof ApiError && reason.status === 409)) return failureText(reason, fallback);
  await onStale();
  return "Отгрузка изменилась — данные обновлены, проверьте и повторите";
}

export interface CardRights { canManage: boolean; canWarehouse: boolean; canEdit: boolean; canUnship: boolean }

/** «Отгрузить без данных…» (владелец 18.11): груз уехал, а данных доставки нет — отправка становится «Отгружена»,
 *  пробелы остаются «не заполнено» и вносятся позже; закроется сама, когда всё внесено. Только полный доступ. */
export function ShipWithoutDataWindow({ shipment, gaps, close, report, onStale }: { shipment: DispatchShipment; gaps: string[]; close: () => void; report: Report; onStale?: () => Promise<void> | void }) {
  const [reason, setReason] = useState("");
  const [start] = useState(shopToday);
  const [day, setDay] = useState(start);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const live = useRef(true);
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);
  const noUpd = Boolean(shipment.no_upd_offered);
  const ready = Boolean(reason.trim() && day) && !busy;
  async function submit() {
    if (!ready) return;
    setBusy(true); setError("");
    // Отказ — здесь, где нажали: под этим окном сообщений не видно. Успех — у того, кто открыл: окно закрывается.
    const press = nextPress();
    let answer: { closed?: boolean };
    try { answer = await shippingApi.shipWithoutData(shipment.id, shipment.version, reason.trim(), day) as { closed?: boolean }; }
    catch (failure) {
      // Окно закрыли, пока ждали ответ: отказ показывает тот, кто открыл.
      if (!live.current) { await report({ error: failureText(failure, "отправка не отмечена") }, press); return; }
      setError(await refusalOf(failure, "Отправка не отмечена", onStale)); setBusy(false); return;
    }
    if (live.current) close();  // закрыли раньше — на его месте уже может стоять другое окно
    await report({ done: answer.closed ? `Отгружено и закрыто: ${shipmentTitle(shipment)}` : `Отмечена отгруженной без данных: ${shipmentTitle(shipment)}. Не заполнено: ${gaps.join(", ")}`, said: serverWords(answer) }, press);
  }
  // INT-10: одно название в меню, заголовке и кнопке; запись разрешения без УПД на ваше имя — предупреждением над кнопкой.
  return <PageWindow label={`Отметить отгруженной без данных · ${shipmentTitle(shipment)}`} close={close} size="s" dirty={Boolean(reason.trim()) || day !== start}>
    <form className="panel intake-pin" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
      <header className="page-head"><h2>Отметить отгруженной без данных · {shipmentTitle(shipment)}</h2>
        <button type="button" className="win-x" data-window-close="" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={close}>×</button></header>
      {error && <div className="error-banner" role="alert">{error}</div>}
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
export function NoUpdWindow({ shipment, close, report, onStale }: { shipment: DispatchShipment; close: () => void; report: Report; onStale?: () => Promise<void> | void }) {
  const [approvers, setApprovers] = useState<NoUpdApprover[] | null>(null);
  const [approver, setApprover] = useState("");
  const [pin, setPin] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const open = useRef(true);
  useEffect(() => { open.current = true; return () => { open.current = false; }; }, []);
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
    const press = nextPress();
    let result: unknown;
    try { result = await intakeApi.approveNoUpd(shipment.id, { version: shipment.version, approver_id: approver, pin: pin.trim() }); }
    catch (reason) {
      if (!open.current) { await report({ error: failureText(reason, "разрешение не принято") }, press); return; }
      setPin(""); setError(await refusalOf(reason, "Разрешение не принято", onStale)); setBusy(false); return;
    }
    setBusy(false);
    if (open.current) close();
    await report({ done: `Отгрузка без УПД разрешена: ${shipmentTitle(shipment)} — ${name}`, said: serverWords(result) }, press);
  }
  return <PageWindow label={`Отгрузка без УПД · ${shipmentTitle(shipment)}`} close={close} size="s">
    <form className="panel intake-pin" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
      <header className="page-head"><h2>Отгрузка без УПД · {shipmentTitle(shipment)}</h2>
        <button type="button" className="win-x" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={close}>×</button></header>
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

/** Раскладка упакованного по местам и примечания для ТК: «Сформировать» — PL и DN, «Перевыпустить» — заново. */
export function BoxesEditor({ shipment, busy, mutate, onDone, onDirty }: { shipment: Shipment; busy: string; mutate: Mutate; onDone: () => void;
  /** Раскладку меняли и не сохранили: окно, которое держит её, спросит перед закрытием. */
  onDirty?: (dirty: boolean) => void }) {
  const packed = useMemo(() => {
    const order: PackItem[] = [];
    for (const line of shipment.lines) {
      if (!(num(line.picked) > 0)) continue;
      const found = order.find((item) => item.index === line.item_index);
      if (found) found.qty = round2(found.qty + num(line.picked)); else order.push({ index: line.item_index, name: line.name, qty: num(line.picked), unit: line.unit });
    }
    return order;
  }, [shipment]);
  const [initial] = useState<BoxDraft[]>(() => (shipment.boxes ?? []).length
    ? shipment.boxes.map((box) => ({ kind: box.kind, dims: box.dims, net: box.net, gross: box.gross, seal: box.seal, q: Object.fromEntries(box.items.map((item) => [item.item_index, String(item.quantity).replace(".", ",")])) }))
    : [blankBox()]);
  const [draft, setDraft] = useState(initial);
  const [tkNote, setTkNote] = useState(shipment.tk_note);
  const [confirm, confirmWindow] = useConfirm();
  const boxes = filled(draft, packed);
  const state = boxesState(boxes, packed, shipment.boxes ?? []);
  const dirty = !busy && (tkNote !== shipment.tk_note || JSON.stringify(boxes) !== JSON.stringify(filled(initial, packed)));
  const title = `${shipment.pl_number ? "Перевыпустить документы" : "Отгрузочные документы"} · ${shipmentTitle(shipment)}`;
  useUnsavedGuard(dirty, title, shipment.id);
  useEffect(() => { onDirty?.(dirty); return () => onDirty?.(false); }, [dirty, onDirty]);
  const cancel = async () => {
    if (dirty && !await confirm({ title: "Закрыть без сохранения?", text: "Раскладка по местам пропадёт.", action: "Закрыть без сохранения", danger: true })) return;
    onDone();
  };
  const submit = async () => {
    if (!state.ok) return;
    if (shipment.pl_number && !await confirm({ title: `Перевыпустить ${[shipment.pl_number, shipment.dn_number].filter(Boolean).join(" и ")}?`,
      text: "Прежние документы и этикетки станут недействительны — их придётся перепечатать.", action: "Перевыпустить" })) return;
    const saved = await mutate(`boxes:${shipment.id}`, () => shippingApi.boxes(shipment.id, { version: shipment.version, tk_note: tkNote, boxes: boxesBody(boxes, packed) }),
      shipment.pl_number ? `Перевыпущены: ${shipment.pl_number} и ${shipment.dn_number}` : "Отгрузочные документы сформированы");
    if (saved) onDone();
  };
  return <div className="pack-editor">
    <h3 className="pack-step">{title}<span className="pack-step-acts">
      <button type="button" className="secondary small" disabled={boxes.length < 2} onClick={() => setDraft(spread(boxes, packed))}>Разложить поровну</button>
      <button type="button" className="secondary small" disabled={boxes.length >= MAX_BOXES} onClick={() => setDraft(addBox(boxes, packed))}>+ Короб</button></span></h3>
    <BoxTable boxes={boxes} items={packed} state={state} onRemove={(at) => setDraft(removeBox(boxes, at, packed))}
      onChange={(at, patch) => setDraft(changeBox(draft, at, patch))} />
    <LaidLine state={state} />
    <label className="pack-tk">Примечания для ТК<textarea rows={2} value={tkNote} onChange={(event) => setTkNote(event.target.value)} /></label>
    <div className="pack-foot pack-foot-inline">
      <span className="pack-sum">{state.wrong.length > 0 && <span className="tone-danger">Исправьте: {state.wrong.join(", ")}</span>}</span>
      <button type="button" className="secondary" disabled={Boolean(busy)} onClick={() => void cancel()}>Отмена</button>
      <button type="button" className="primary" disabled={Boolean(busy) || !state.ok} onClick={() => void submit()}>{shipment.pl_number ? "Перевыпустить" : "Сформировать"}</button></div>
    {confirmWindow}
  </div>;
}
