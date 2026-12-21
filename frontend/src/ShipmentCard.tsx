import { shipmentTitle } from "./shipmentTitle";
import { canonicalTrack, trackProblem, trackWarning } from "./phone";
import { useEffect, useMemo, useState } from "react";
import { AutoTextarea } from "./AutoTextarea";
import { failureText, shippingApi, type Shipment } from "./api";
import { PICKUP_CARRIER, isPickup, needsTrack, termsFor, termsText } from "./carriers";
import { DeliveryFields, deliveryProblems, type DeliveryKey } from "./deliveryFields";
import { lineGrns } from "./dispatchPositionRows";
import { readFile } from "./DispatchCard";
import { formatDate, formatDay } from "./format";
import { shipmentDateKind, shipmentDay } from "./shipmentOrder";
import { isoDay } from "./Gantt";
import { serverDay } from "./serverTime";
import { PageWindow } from "./PageWindow";
import { daysUntil } from "./productionGraph";
import { intakeApi, type DispatchShipment, type NoUpdApprover } from "./productionIntakeApi";
import { useCanPrint } from "./rights";
import { parseDecimal } from "./decimalInput";
import { checkQuantity, isQuantityError } from "./shipQuantity";
import { DataChip, Readiness, UPD_TYPES, updLabel } from "./ShipmentData";
import { fetchBoxLabels, openBoxLabels, openShippingForms } from "./shippingPrint";
import { StatusChip as SharedChip } from "./StatusChip";
import "./shipping.css";

/* Карточка отправки (владелец 29.10.2026: всё на «Приёмке с производства», экран «Отгрузка» убран) — открывается в
   окнах «Упаковано» и «Отгружено». Набор, PL/DN и короба, этикетки, УПД и трек, «Отгрузить», откат.
   Отгрузить — когда упакована и есть УПД, ТК и трек (`ready_to_ship` сервера); без УПД — по ПИН уполномоченного. */

/** Сообщение после действия: строка — успех, `{ warning }` — сделано не всё (показывается как ошибка). */
export type Outcome = string | { warning: string };
export type Mutate = (key: string, operation: () => Promise<unknown>, message: string | ((result: unknown) => Outcome)) => Promise<boolean>;

export const ACTIVE = ["Новая", "Собрана", "Упакована"];
const num = (value: string | number | null | undefined) => {
  const parsed = Number(String(value ?? "").replace(",", "."));
  return Number.isFinite(parsed) ? parsed : 0;
};
const round2 = (value: number) => Math.round(value * 100) / 100;
const today = () => serverDay(new Date());
export const withoutUpd = (shipment: Shipment) => shipment.upd_type === "БЕЗ УПД";

/** Ошибки, сообщение и «занято» одного окна: окно поверх страницы, её баннеров не видно. */
export function useMutate(reload: () => Promise<void> | void) {
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const mutate: Mutate = async (key, operation, message) => {
    if (busy) return false;
    setBusy(key); setError(""); setNotice("");
    try {
      const result = await operation();
      const outcome = typeof message === "function" ? message(result) : message;
      if (typeof outcome === "string") setNotice(outcome); else setError(outcome.warning);
      await reload();
      return typeof outcome === "string";
    } catch (reason) { setError(failureText(reason, "Операция не выполнена")); return false; }
    finally { setBusy(""); }
  };
  return { busy, error, notice, mutate, setError };
}

export function Banners({ error, notice }: { error: string; notice: string }) {
  return <>{error && <div className="error-banner" role="alert">{error}</div>}{notice && <div className="success-banner" role="status">{notice}</div>}</>;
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

/** Срок одной строкой: «16.10.2026 · просрочено на 3 дн.»; срок раньше заведения — подсказка проверить дату. */
export function Due({ day, late, since }: { day: string | null; late: boolean; since?: string | null }) {
  if (!day) return <span className="muted">—</span>;
  const behind = late ? Math.max(1, -daysUntil(day)) : 0;
  const odd = late && Boolean(since) && day < String(since).slice(0, 10);
  const title = odd ? `Просрочено на ${behind} дн.: срок раньше даты заведения ${formatDate(String(since).slice(0, 10))} — похоже на опечатку в дате` : undefined;
  return <span className={late ? "ship-due tone-danger" : "ship-due"} title={title}>{formatDate(day)}
    {late && <span className="ship-due-late">{odd ? " · проверьте дату" : ` · просрочено на ${behind} дн.`}</span>}</span>;
}

const TERMS_LABEL: Record<string, string> = { "САМОВЫВОЗ": "Самовывоз", "ДОСТАВКА ТК": "Доставка ТК" };
const sameWords = (text: string) => text.toLowerCase().replace(/[«»"'“”]/g, "").replace(/\s+/g, " ").trim();

/** «Кому · куда» без повторов: получатель, адрес, условия, ТК — каждое слово один раз. */
export function destination(shipment: Pick<Shipment, "receiver" | "shipping_point" | "terms" | "carrier">): string {
  const parts: string[] = [];
  const terms = shipment.terms ? TERMS_LABEL[shipment.terms] ?? shipment.terms : "";
  for (const raw of [shipment.receiver, shipment.shipping_point, terms, shipment.carrier]) {
    const text = String(raw ?? "").trim();
    if (!text) continue;
    const twin = parts.findIndex((part) => sameWords(part) === sameWords(text));
    if (twin < 0) parts.push(text);
    else if (parts[twin] === parts[twin].toLowerCase() && text !== text.toLowerCase()) parts[twin] = text;
  }
  return parts.join(" · ");
}

/** «591К.3: КБ1, КБ2; 600К.1: КБ7». */
export function projectsOf(shipment: Shipment) {
  const byProject = new Map<string, string[]>();
  for (const line of shipment.lines) {
    const items = byProject.get(line.project) ?? [];
    if (!items.includes(line.item_index)) items.push(line.item_index);
    byProject.set(line.project, items);
  }
  return [...byProject].map(([project, items]) => `${project}: ${items.join(", ")}`).join("; ");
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
  shipment.ready_to_ship ?? (SHIPPABLE.includes(shipment.status) && picked(shipment) && shipment.missing_ship.length === 0);
/** Трек вписать можно: слово сервера `ready_for_track`; без него — не хватает только трека. */
export const readyForTrack = (shipment: DispatchShipment) =>
  shipment.ready_for_track ?? (shipment.missing_ship.length > 0 && shipment.missing_ship.every((gap) => gap === "трек-номер"));
/** Трек нужен доставке ТК; самовывоз уезжает без него. */
export { needsTrack } from "./carriers";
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
  const gaps = shipment.missing_ship;
  return gaps.some((gap) => UPD_GAPS.includes(gap)) && gaps.every((gap) => UPD_GAPS.includes(gap) || gap === "трек-номер");
}

/** Почему отгруженная отправка не закрылась: «Нельзя закрыть: не хватает — файл УПД» → «Не закрыта — не хватает: файл УПД». */
function notClosed(why: string | undefined) {
  const text = String(why || "").replace(/^Нельзя закрыть:\s*/, "");
  const missing = /^не хватает\s*—\s*/.exec(text);
  return missing ? `Не закрыта — не хватает: ${text.slice(missing[0].length)}` : `Не закрыта — ${text || "не хватает данных"}`;
}

/** Печать PL, DN и этикеток коробов отправки: общая у карточки и окна «Документы». DN печатается, когда внесены данные
 *  (слова сервера `missing_data`). */
export function useShipmentPrint(shipment: Shipment) {
  const [printError, setPrintError] = useState("");
  const canPrintDocs = useCanPrint();
  const dnGaps = ACTIVE.includes(shipment.status) ? shipment.missing_data : [];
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

/** Отправка целиком: строки, набор и возврат, PL/DN и короба, этикетки, УПД и трек, отгрузка, откат. */
export function ShipmentCard({ shipment, rights, busy, mutate, openData }: {
  shipment: DispatchShipment; rights: CardRights; busy: string; mutate: Mutate; openData: () => void;
}) {
  const { canManage, canWarehouse, canEdit, canUnship } = rights;
  const [documents, setDocuments] = useState({ upd_type: shipment.inherited.includes("upd_type") ? "" : shipment.upd_type ?? "", upd_number: shipment.upd_number, upd_date: shipment.upd_date ?? "", track_number: shipment.track_number ?? "" });
  const [requested, setRequested] = useState<Record<string, string>>({});
  const [requestedProblems, setRequestedProblems] = useState<Record<string, string>>({});
  const [layout, setLayout] = useState(false);
  const [rollback, setRollback] = useState<string | null>(null);
  const [approving, setApproving] = useState(false);
  const [shippingBare, setShippingBare] = useState(false);
  const action = (name: "pick" | "pack" | "ship" | "cancel", message: string | ((result: unknown) => string)) => mutate(`${name}:${shipment.id}`, () => shippingApi.action(shipment.id, name, shipment.version), message);
  const got = shipment.lines.some((line) => num(line.picked) > 0);
  const open = !["Закрыта", "Отменена"].includes(shipment.status);
  const shipped = ["Отгружена", "Закрыта"].includes(shipment.status);
  const active = ACTIVE.includes(shipment.status);
  const { print, printLabels, printError, canPrintDocs, dnGaps } = useShipmentPrint(shipment);
  const uploadUpd = (file: File | undefined) => {
    if (!file) return;
    void mutate(`upd:${shipment.id}`, async () => shippingApi.uploadUpd(shipment.id, shipment.version, await readFile(file)), "УПД приложена");
  };
  /** «Заказано»: «2,5» — два с половиной (через `parseDecimal`); не число / 0 / дробные штуки — отказ под полем, запрос не уходит. */
  const saveRequested = (lineId: string, current: string, unit: string) => {
    const value = requested[lineId];
    if (value === undefined) return;
    const checked = checkQuantity(value, { unit });
    if (isQuantityError(checked)) { setRequestedProblems({ ...requestedProblems, [lineId]: checked.error }); return; }
    setRequestedProblems({ ...requestedProblems, [lineId]: "" });
    if (checked.value === num(current)) { setRequested({ ...requested, [lineId]: current }); return; }
    void mutate(`qty:${lineId}`, () => shippingApi.setRequested(shipment.id, shipment.version, lineId, checked.text), "Заказанное количество сохранено");
  };
  const pickedLines = shipment.lines.filter((line) => num(line.picked) > 0);
  const pickedUnits = round2(pickedLines.reduce((sum, line) => sum + num(line.picked), 0));
  const ship = () => {
    const projects = [...new Set(pickedLines.map((line) => line.project))];
    const text = `Отгрузить ${shipmentTitle(shipment)}? Позиций: ${pickedLines.length}, штук: ${pickedUnits}.${projects.length > 1 ? ` В отправке КБ проектов: ${projects.join(", ")}.` : ""} Откатить отгрузку может только руководитель.`;
    if (window.confirm(text)) shipNow();
  };
  const shipNow = () => void action("ship", (result) => {
    const outcome = result as { closed?: boolean; why?: string };
    return outcome.closed ? `Отгружено и закрыто: ${shipmentTitle(shipment)}` : `Отгружено: ${shipmentTitle(shipment)}. ${notClosed(outcome.why)}`;
  });
  const unship = () => {
    const reason = (rollback ?? "").trim();
    if (!reason) return;
    void mutate(`unship:${shipment.id}`, () => shippingApi.unship(shipment.id, shipment.version, reason), `Отгрузка откатена: ${shipmentTitle(shipment)} снова на складе, упакована`)
      .then((saved) => { if (saved) setRollback(null); });
  };
  const disabled = Boolean(busy);
  // Слова сервера: чего не хватает, чтобы напечатать DN (`missing_data`) и чтобы отгрузить (`missing_ship`, ещё и трек ТК).
  const shipGaps = shipment.missing_ship;
  const canShip = readyToShip(shipment);
  const shippable = SHIPPABLE.includes(shipment.status);
  const printActions = Boolean((shipment.pl_number || shipment.dn_number) && got);
  const mainActions = (canWarehouse && got && shippable) || (canUnship && got && shippable && !canShip && shipGaps.length > 0) || (canWarehouse && shipment.status === "Новая");
  const documentsActions = (canEdit && open) || (canWarehouse && onlyUpdBlocks(shipment));
  const extraActions = (canEdit && got && (active || Boolean(shipment.pl_number && shipment.status === "Отгружена"))) || (canEdit && open) || (canUnship && shipped) || (canManage && active);
  const trackOpen = readyForTrack(shipment) || Boolean(shipment.track_number);
  const trackError = documents.track_number.trim() && documents.track_number.trim() !== (shipment.track_number ?? "") ? trackProblem(documents.track_number) : "";
  return <article className={`ship-card${shipment.status === "Отменена" ? " cancelled" : ""}`} aria-label={`Отправка ${shipmentTitle(shipment)}`}>
    <div className="ship-card-head">
      <strong>{shipmentTitle(shipment)}</strong><ShipStatus status={shipment.status} />
      <span>{formatDay(shipmentDay(shipment))} · {shipmentDateKind(shipment)}</span>
      <span>{(shipment.shipping_point ?? "").trim() ? destination({ ...shipment, receiver: shipment.receiver || shipment.customer })
        : <><span className={["Новая", "Собрана"].includes(shipment.status) ? "muted" : "tone-danger"}>адрес не указан</span>{` · ${shipment.receiver || shipment.customer}`}</>}</span>
      {shipment.deadline && <span>срок <Due day={shipment.deadline} late={overdue(shipment)} since={shipment.created_at} /></span>}
      {shipment.pl_number && <span className="muted">{shipment.pl_number} · {shipment.dn_number}</span>}
      {shipment.places > 0 && <span className="muted">мест {shipment.places}{shipment.weight ? ` · ${shipment.weight} кг` : ""}</span>}
      {shipment.shipped_at ? <span className="muted">отгружена {formatDate(shipment.shipped_at)}</span> : shipment.packed_at && <span className="muted">упакована {formatDate(shipment.packed_at)}</span>}
      {withoutUpd(shipment) ? <span className="muted">Без УПД</span>
        : shipment.upd_url ? <a href={shipment.upd_url} target="_blank" rel="noreferrer">УПД{shipment.upd_number ? ` № ${shipment.upd_number}` : ""}</a> : <span className="muted" title={needsUpdFile(shipment) ? "Без файла не отгрузить" : "Файл понадобится, чтобы закрыть отправку"}>файл УПД не приложен</span>}
      {shipment.track_number && <span>трек <strong>{shipment.track_number}</strong></span>}
      {shipment.no_upd_approved_by && <span className="tone-warn" title="Отгрузку без УПД разрешил уполномоченный по ПИН">без УПД разрешил {shipment.no_upd_approved_by}{shipment.no_upd_approved_at ? `, ${formatDate(shipment.no_upd_approved_at)}` : ""}</span>}
      {shipment.note && <span className="ship-note" title="Комментарий отправки">{shipment.note}</span>}
      {shipment.status !== "Упакована" && active && shipment.pl_number && <DataChip shipment={shipment} ship />}
    </div>
    {shipment.status === "Упакована" && <div className="ship-card-ready"><Readiness source={shipment} gaps={shipGaps} withTrack /></div>}
    <div className="table-scroll"><table className="ship-lines">
      <thead><tr><th>Позиция</th><th>Наименование</th><th className="num">Заказано</th><th className="num">Упаковано</th><th className="num">Недобор</th><th>ГРН</th>{canWarehouse && <th aria-label="Возврат" />}</tr></thead>
      <tbody>{shipment.lines.map((line) => <tr key={line.id}>
        <td><strong>{line.project} · {line.item_index}</strong></td><td className="ship-name">{line.name}</td>
        <td className="num">{canEdit && open ? <><input className={requestedProblems[line.id] ? "ship-qty invalid" : "ship-qty"} aria-label={`Заказано ${line.item_index}`} aria-invalid={requestedProblems[line.id] ? true : undefined} type="text" inputMode="decimal" autoComplete="off" value={requested[line.id] ?? line.requested} onChange={(event) => { setRequested({ ...requested, [line.id]: event.target.value }); setRequestedProblems({ ...requestedProblems, [line.id]: "" }); }} onBlur={() => saveRequested(line.id, line.requested, line.unit)} />{requestedProblems[line.id] && <small className="tone-danger ship-row-error" role="alert">{requestedProblems[line.id]}</small>}</> : `${line.requested} ${line.unit}`}</td>
        <td className="num">{line.picked}</td><td className={num(line.shortage) > 0 ? "num tone-warn" : "num"}>{line.shortage}</td><td>{lineGrns(line).join(", ")}</td>
        {canWarehouse && <td>{num(line.picked) > 0 && ["Новая", "Собрана"].includes(shipment.status) && <button type="button" className="danger small" disabled={disabled} onClick={() => { if (window.confirm(`Вернуть на склад ${line.item_index} (${line.picked} ${line.unit})? Набранное снимется с отправки.`)) void mutate(`unpick:${line.id}`, () => shippingApi.unpick(shipment.id, shipment.version, line.id), "Позиция возвращена на склад"); }}>Вернуть на склад</button>}</td>}
      </tr>)}</tbody>
    </table></div>
    {printError && <div className="error-banner" role="alert">{printError}</div>}
    <div className="ship-groups">
      {mainActions && <div className="ship-group ship-group-main" role="group" aria-label="Отгрузка"><h4 className="ship-group-title">Отгрузка</h4><div className="ship-actions">
        {canWarehouse && got && SHIPPABLE.includes(shipment.status) && <button type="button" className="primary ship-primary" disabled={disabled || !canShip}
          title={canShip ? undefined : `Отгрузить можно, когда упаковано и есть УПД, ТК и трек. Не хватает: ${shipGaps.join(", ") || "данных"}`} onClick={ship}>Отгрузить</button>}
        {canUnship && got && SHIPPABLE.includes(shipment.status) && !canShip && shipGaps.length > 0 && <button type="button" className="secondary" disabled={disabled} title="Груз уже уехал, данные внесём позже — только руководитель" onClick={() => setShippingBare(true)}>Отгрузить без данных…</button>}
        {canWarehouse && shipment.status === "Новая" && <button type="button" className="secondary" disabled={disabled} onClick={() => void action("pick", "Заявка набрана из доступного остатка")}>Набрать со склада</button>}
      </div></div>}
      {documentsActions && <div className="ship-group" role="group" aria-label="Документы"><h4 className="ship-group-title">Документы</h4>
        {canEdit && open && <div className="ship-docs">
          <label>Тип УПД<select aria-label={`Тип УПД ${shipmentTitle(shipment)}`} value={documents.upd_type} onChange={(event) => setDocuments({ ...documents, upd_type: event.target.value })}><option value="">{`из карточки проекта${shipment.inherited.includes("upd_type") && shipment.upd_type ? `: ${updLabel(shipment.upd_type)}` : ""}`}</option>{UPD_TYPES.map(([value, text]) => <option key={value} value={value}>{text}</option>)}</select></label>
          <label>№ УПД<input value={documents.upd_number} onChange={(event) => setDocuments({ ...documents, upd_number: event.target.value })} /></label>
          <label>Дата УПД<input type="date" value={documents.upd_date} onChange={(event) => setDocuments({ ...documents, upd_date: event.target.value })} /></label>
          <label>Трек-номер<input aria-label={`Трек-номер ${shipmentTitle(shipment)}`} disabled={!trackOpen} title={trackOpen ? undefined : "Трек вносится, когда есть УПД и ТК"} value={documents.track_number} aria-invalid={trackError ? true : undefined}
            onChange={(event) => setDocuments({ ...documents, track_number: event.target.value })} onBlur={() => setDocuments({ ...documents, track_number: canonicalTrack(documents.track_number) ?? documents.track_number.trim() })} />
            {trackError && <span className="field-error tone-danger" role="alert">{trackError}</span>}
            {!trackError && documents.track_number.trim() !== (shipment.track_number ?? "") && trackWarning(documents.track_number) && <span className="field-error tone-warn" role="status">{trackWarning(documents.track_number)}</span>}</label>
        </div>}
        <div className="ship-actions">
          {canEdit && open && !withoutUpd(shipment) && <label className="secondary file-button">Загрузить УПД<input type="file" accept=".pdf,image/*" aria-label={`Загрузить УПД ${shipmentTitle(shipment)}`} hidden onChange={(event) => { uploadUpd(event.target.files?.[0]); event.target.value = ""; }} /></label>}
          {canEdit && open && <button type="button" className="secondary" disabled={disabled || Boolean(trackError)} onClick={() => void mutate(`docs:${shipment.id}`, () => shippingApi.documents(shipment.id, { version: shipment.version, ...documents, track_number: canonicalTrack(documents.track_number) ?? documents.track_number, upd_url: shipment.upd_url, upd_type: documents.upd_type || null, upd_date: documents.upd_date || null }), "Данные УПД и доставки сохранены")}>Сохранить документы</button>}
          {canWarehouse && onlyUpdBlocks(shipment) && <button type="button" className="secondary" disabled={disabled} onClick={() => setApproving(true)}>Разрешить без УПД</button>}
        </div>
      </div>}
      {printActions && <div className="ship-group" role="group" aria-label="Печать"><h4 className="ship-group-title">Печать</h4><div className="ship-actions">
        {canPrintDocs && shipment.pl_number && <button type="button" className="secondary" onClick={() => void print("pl")}>Печать PL</button>}
        {canPrintDocs && shipment.dn_number && <button type="button" className="secondary" disabled={dnGaps.length > 0} title={dnGaps.length ? `DN печатается, когда внесены данные. Не хватает: ${dnGaps.join(", ")}` : undefined} onClick={() => void print("dn")}>Печать DN</button>}
        {shipment.pl_number && <button type="button" className="secondary" onClick={() => void printLabels()}>Печать этикеток</button>}
      </div></div>}
      {extraActions && <div className="ship-group" role="group" aria-label="Дополнительно"><h4 className="ship-group-title">Дополнительно</h4><div className="ship-actions">
        {canEdit && got && (active || (shipment.pl_number && shipment.status === "Отгружена")) && !layout && <button type="button" className="secondary" disabled={disabled} onClick={() => setLayout(true)}>{shipment.pl_number ? "Перевыпустить" : "Сформировать отгрузочные"}</button>}
        {canEdit && open && <button type="button" className="secondary" disabled={disabled} onClick={openData}>Данные отправки</button>}
        {canUnship && shipped && rollback === null && <button type="button" className="danger small" disabled={disabled} onClick={() => setRollback("")}>Откатить отгрузку</button>}
        {canManage && active && <button type="button" className="danger small" disabled={disabled} onClick={() => { if (window.confirm(`Отменить заявку ${shipmentTitle(shipment)}? Набранное вернётся на склад.`)) void action("cancel", "Заявка отменена, набранное вернулось на склад"); }}>Отменить заявку</button>}
      </div></div>}
    </div>
    {canUnship && shipped && rollback !== null && <div className="ship-rollback" role="group" aria-label={`Откат отгрузки ${shipmentTitle(shipment)}`}>
      <label className="ship-span2">Причина отката<input aria-label={`Причина отката ${shipmentTitle(shipment)}`} placeholder="например: нажали «Отгрузить» по ошибке, груз на складе" value={rollback} onChange={(event) => setRollback(event.target.value)} /></label>
      <button type="button" className="danger" disabled={disabled || !rollback.trim()} onClick={unship}>Откатить в «Упакована»</button>
      <button type="button" className="secondary" onClick={() => setRollback(null)}>Не откатывать</button>
    </div>}
    {layout && <BoxesEditor shipment={shipment} busy={busy} mutate={mutate} onDone={() => setLayout(false)} />}
    <details className="ship-more"><summary>Организация, получатель и адрес этой отправки</summary>
      {canEdit && active
        ? <ShipmentHead shipment={shipment} busy={busy} mutate={mutate} />
        : <dl className="ship-form">{[...HEAD_FIELDS, ["carrier", "ТК"], ["terms", "Условия"], ["deadline", "Срок отгрузки"], ["note", "Комментарий"]].map(([key, title]) =>
          <div key={key} className={key === "shipping_point" || key === "note" ? "ship-span2" : undefined}><dt>{title}</dt><dd>{key === "deadline" ? formatDate(shipment.deadline) || "—" : key === "terms" ? termsText(shipment.terms) || "—" : String(shipment[key as keyof Shipment] || "—")}</dd></div>)}</dl>}
    </details>
    {shippingBare && <ShipWithoutDataWindow shipment={shipment} gaps={shipGaps} close={() => setShippingBare(false)} mutate={mutate} />}
    {approving && <NoUpdWindow shipment={shipment} close={() => setApproving(false)} mutate={mutate} />}
  </article>;
}

/** «Отгрузить без данных…» (владелец 18.11): груз уехал, а данных доставки нет — отправка становится «Отгружена»,
 *  пробелы остаются «не заполнено» и вносятся позже; закроется сама, когда всё внесено. Только полный доступ. */
export function ShipWithoutDataWindow({ shipment, gaps, close, mutate }: { shipment: DispatchShipment; gaps: string[]; close: () => void; mutate: Mutate }) {
  const [reason, setReason] = useState("");
  const [day, setDay] = useState(serverDay(new Date()));
  const [busy, setBusy] = useState(false);
  const noUpd = Boolean(shipment.no_upd_offered);
  const ready = Boolean(reason.trim() && day) && !busy;
  async function submit() {
    if (!ready) return;
    setBusy(true);
    const saved = await mutate(`shipbare:${shipment.id}`, () => shippingApi.shipWithoutData(shipment.id, shipment.version, reason.trim(), day),
      (result) => {
        const outcome = result as { closed?: boolean };
        return outcome.closed ? `Отгружено и закрыто: ${shipmentTitle(shipment)}` : `Отгружено без данных: ${shipmentTitle(shipment)}. Не заполнено: ${gaps.join(", ")}`;
      });
    setBusy(false);
    if (saved) close();
  }
  return <PageWindow label={`Отгрузить без данных · ${shipmentTitle(shipment)}`} close={close} size="s">
    <form className="panel intake-pin" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
      <header className="page-head"><h2>Отгрузить без данных · {shipmentTitle(shipment)}</h2>
        <button type="button" className="secondary small" onClick={close}>Закрыть</button></header>
      <p className="muted">Не заполнено — останется видно и вносится позже:</p>
      <ul aria-label="Не заполнено">{gaps.map((gap) => <li key={gap} className="tone-warn">{gap}</li>)}</ul>
      {noUpd && <p className="tone-warn">Без УПД — разрешение запишется на ваше имя</p>}
      <div className="form-grid intake-pin-grid">
        <label className="ship-span2">Почему без данных<input aria-label="Почему без данных" placeholder="например: данные внесём после отпуска менеджера" value={reason} onChange={(event) => setReason(event.target.value)} /></label>
        <label>Дата отгрузки<input aria-label="Дата отгрузки" type="date" max={serverDay(new Date())} value={day} onChange={(event) => setDay(event.target.value)} /></label>
      </div>
      <div className="intake-window-actions">
        <button type="submit" className="primary" disabled={!ready}>{busy ? "Отгружаем…" : "Отгрузить"}</button>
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
      <p className="muted">Разрешение на одну эту отправку. Уполномоченный выбирает себя и вводит свой разрешительный ПИН (не PIN входа).</p>
      {error && <div className="error-banner" role="alert">{error}</div>}
      {approvers && !approvers.length && !error && <div className="warning-inline" role="status">Разрешить некому: ни у одного уполномоченного не задан разрешительный ПИН. Его задаёт сам сотрудник в личном кабинете.</div>}
      <div className="form-grid intake-pin-grid">
        <label>Кто разрешает<select aria-label="Кто разрешает" value={approver} disabled={!approvers} onChange={(event) => setApprover(event.target.value)}>
          <option value="">{!approvers ? "загрузка…" : approvers.length ? "выберите" : "никого нет"}</option>
          {(approvers ?? []).map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
        <label>Разрешительный ПИН<input aria-label="Разрешительный ПИН" type="password" inputMode="numeric" autoComplete="off" maxLength={12} value={pin} onChange={(event) => setPin(event.target.value)} /></label>
      </div>
      <div className="intake-window-actions">
        <button type="submit" className="primary" disabled={busy || !approver || !pin.trim()}>{busy ? "Проверяем…" : "Разрешить отгрузку без УПД"}</button>
      </div>
    </form>
  </PageWindow>;
}

const HEAD_KEYS = ["receiver", "contact", "phone", "shipping_point", "carrier", "terms"] as const;
const HEAD_FIELDS: Array<[keyof Shipment & string, string]> = [
  ["receiver", "Организация"], ["contact", "Получатель"], ["phone", "Телефон"], ["shipping_point", "Адрес доставки"],
];

/** Fields save on blur. Only legacy shipments inherit cleared delivery fields from the project. */
export function ShipmentHead({ shipment, busy, mutate }: {
  shipment: Shipment; busy: string;
  mutate: (key: string, operation: () => Promise<unknown>, message: string) => Promise<boolean>;
}) {
  const initial = (): Record<string, string> => ({
    ...Object.fromEntries(HEAD_FIELDS.map(([key]) => [key, String(shipment[key] ?? "")])),
    deadline: shipment.deadline ?? "", note: shipment.note,
  });
  const [draft, setDraft] = useState(initial);
  useEffect(() => setDraft(initial()), [shipment.version]); // eslint-disable-line react-hooks/exhaustive-deps
  const inherited = (key: string) => shipment.inherited.includes(key);
  const save = (key: string) => {
    const value = draft[key].trim();
    const stored = key === "terms" ? shipment.terms ?? "" : key === "deadline" ? shipment.deadline ?? "" : String(shipment[key as keyof Shipment] ?? "");
    if (value === stored.trim() || (value === "" && inherited(key))) return;
    const sent = value === "" && (key === "terms" || key === "deadline") ? null : value;
    void mutate(`head:${shipment.id}:${key}`, () => shippingApi.head(shipment.id, { version: shipment.version, [key]: sent }), "Отправка сохранена");
  };
  // ТК выбирается из списка, условия выводятся из него и уходят в той же правке (владелец 22.10).
  const changeCarrier = (carrier: string) => {
    if (carrier === (shipment.carrier ?? "").trim()) return;
    const terms = termsFor(carrier);
    void mutate(`head:${shipment.id}:carrier`, () => shippingApi.head(shipment.id, { version: shipment.version, carrier, ...(terms && terms !== shipment.terms ? { terms } : {}) }), "Отправка сохранена");
  };
  const snapshot = Boolean(shipment.delivery_snapshot_at);
  const mark = (key: string) => inherited(key) ? <small className="ship-inherited">из карточки проекта</small> : null;
  const hint = (key: string) => key === "receiver" ? "как в документах" : key === "contact" ? "ФИО, кому передать груз" : snapshot
    ? "пусто — оставить пустым"
    : inherited(key) ? "" : "пусто — из карточки проекта";
  const title = shipmentTitle(shipment);
  const phoneProblem = deliveryProblems({ phone: draft.phone }, { phone: shipment.phone }).phone;
  const saveText = (key: DeliveryKey) => {
    if (key === "phone") { if (phoneProblem) return; }
    save(key);
  };
  return <div className="ship-form">
    <div className="ship-span2"><DeliveryFields className="wide-grid" suffix={` ${title}`} disabled={Boolean(busy)} hide={["upd_type"]}
      values={{ receiver: draft.receiver, contact: draft.contact, phone: draft.phone, shipping_point: draft.shipping_point, terms: shipment.terms ?? "", carrier: isPickup(shipment.carrier) ? "" : shipment.carrier, upd_type: "" }}
      stored={{ phone: shipment.phone }} placeholders={Object.fromEntries(HEAD_FIELDS.map(([key]) => [key, hint(key)]))} hints={Object.fromEntries(HEAD_KEYS.map((key) => [key, mark(key)]))}
      onFieldBlur={(key) => { if (key === "receiver" || key === "contact" || key === "phone" || key === "shipping_point") saveText(key); }}
      onChange={(patch) => {
        const text = Object.fromEntries(Object.entries(patch).filter(([key]) => key === "receiver" || key === "contact" || key === "phone" || key === "shipping_point"));
        if (Object.keys(text).length) setDraft({ ...draft, ...text });
        if (patch.terms !== undefined) {
          const carrier = patch.carrier === PICKUP_CARRIER ? PICKUP_CARRIER : patch.carrier ?? shipment.carrier;
          if (patch.terms !== (shipment.terms ?? "")) void mutate(`head:${shipment.id}:terms`, () => shippingApi.head(shipment.id, { version: shipment.version, terms: patch.terms || null, ...(carrier !== shipment.carrier ? { carrier } : {}) }), "Отправка сохранена");
        } else if (patch.carrier !== undefined) changeCarrier(patch.carrier);
      }} /></div>
    <label>Срок отгрузки<input type="date" aria-label={`Дедлайн ${shipmentTitle(shipment)}`} disabled={Boolean(busy)} value={draft.deadline} onChange={(event) => setDraft({ ...draft, deadline: event.target.value })} onBlur={() => save("deadline")} /></label>
    <label className="ship-span2">Комментарий<AutoTextarea aria-label={`Комментарий ${shipmentTitle(shipment)}`} disabled={Boolean(busy)} value={draft.note} onChange={(note) => setDraft({ ...draft, note })} onBlur={() => save("note")} /></label>
    {snapshot && <div className="ship-span2">
      <button type="button" className="secondary" disabled={Boolean(busy)} onClick={() => void mutate(
        `head:${shipment.id}:refresh`, () => shippingApi.head(shipment.id, { version: shipment.version, refresh_delivery: true }),
        "Доставка обновлена. Перепечатайте этикетки и документы.",
      )}>Взять данные КБ</button>
    </div>}
  </div>;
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
  const [boxes, setBoxes] = useState<BoxDraft[]>(() => shipment.boxes.length
    ? shipment.boxes.map((box) => ({ kind: box.kind, dims: box.dims, net: box.net, gross: box.gross, seal: box.seal, q: Object.fromEntries(box.items.map((item) => [item.item_index, item.quantity])) }))
    : [{ ...blank(), q: Object.fromEntries(packed.map((item) => [item.index, String(item.qty)])) }]);
  const [tkNote, setTkNote] = useState(shipment.tk_note);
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
  const submit = () => {
    if (hasBoxProblem) return;
    if (shipment.pl_number && !window.confirm(`Перевыпустить ${[shipment.pl_number, shipment.dn_number].filter(Boolean).join(" и ")}? Прежние документы и этикетки станут недействительны — их придётся перепечатать.`)) return;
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
    <div className="ship-actions"><button type="button" className="primary" disabled={Boolean(busy) || hasBoxProblem} onClick={submit}>{shipment.pl_number ? "Перевыпустить" : "Сформировать"}</button><button type="button" className="secondary" onClick={onDone}>Отмена</button></div>
  </div>;
}
