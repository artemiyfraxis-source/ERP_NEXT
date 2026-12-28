import { shipmentTitle } from "./shipmentTitle";
import { useEffect, useRef, useState } from "react";
import { ApiError, failureText, shippingApi, type Shipment, type ShipmentHistoryField, type UpdType, type WarehouseReceiptScan } from "./api";
import { DataTable, type DataColumn } from "./DataTable";
import { isPickup, needsTrack } from "./carriers";
import { StatusChip } from "./StatusChip";
import { isEdoFile } from "./useUpdScan";
import { formatDate } from "./format";
import { ServerSaid, serverWords, type Result } from "./ServerSaid";
import { normalizePhone } from "./phone";
import { ShipmentStageChip } from "./ShipmentStageChip";
import "./dispatch.css";  // подсказка доставки и разрешение упаковки в карточке проекта берут стили отсюда

/* Данные отправки (владелец 28.10.2026): упаковывает и отгружает кладовщик, данные для отгрузки — тип доставки,
   перевозчик, адрес, получатель, телефон, УПД — вносит менеджер (Ульяна) или склад на доске «Приёмка с производства».
   Кладовщик может внести их сам в той же карточке (`IntakeCardWindow`). Чего не хватает — решает сервер (`missing_data`, `missing_ship`):
   экран только показывает его слова. */

/** В выпадашках только ЭДО и бумажный (владелец 02.12.2026); «Без УПД» ставится ссылкой «без УПД» (в таблице — «—») у типа УПД. */
export const UPD_TYPES: Array<[UpdType, string]> = [["ЭДО", "ЭДО"], ["БУМАГА", "Бумажный"]];
export const updLabel = (value: string | null | undefined) => (value === "БЕЗ УПД" ? "Без УПД" : UPD_TYPES.find(([key]) => key === value)?.[1] ?? "");

/** «—» в текстовом поле значит «данных нет, отправляем без них» (владелец 02.12.2026) и считается внесённым. */
export const DASH = "—";
const PLACEHOLDER = /^[\s\-\u2010-\u2015\u2212_.]*$/;
/** Как `filled` сервера: пусто и прочерки «-», «–», «_», «.» — не внесено; буквальный «—» — внесено. */
export const filledText = (value: string | null | undefined, dash = true) => {
  const text = String(value ?? "").trim();
  return (dash && text === DASH) || !PLACEHOLDER.test(text);
};

/** Коды пробелов отправки: слова сервера главнее (`missing_ship_codes`, затем `missing_data_codes`); без них — по полям, по тем же
 *  правилам, что `dispatch_gap_codes`: условия, организация, телефон, ТК доставки, адрес не самовывозу, тип УПД, файл и № УПД, трек. */
export interface GapSource {
  terms: string | null; receiver: string; phone: string; carrier: string; shipping_point: string; upd_type: string | null;
  upd_number: string; upd_url: string; track_number: string; status?: string; track_required?: boolean;
  missing_ship_codes?: string[]; missing_data_codes?: string[];
}
export function gapCodes(source: GapSource): string[] {
  if (source.status && ["Закрыта", "Отменена"].includes(source.status)) return [];
  if (source.missing_ship_codes) return source.missing_ship_codes;
  if (source.missing_data_codes) return source.missing_data_codes;
  const pickup = source.terms === "САМОВЫВОЗ" || isPickup(source.carrier);
  const codes: string[] = [];
  if (!source.terms) codes.push("terms");
  if (!filledText(source.receiver)) codes.push("receiver");
  if (!filledText(source.phone)) codes.push("phone");
  if (source.terms === "ДОСТАВКА ТК" && !pickup && !filledText(source.carrier)) codes.push("carrier");
  if (!pickup && !filledText(source.shipping_point)) codes.push("shipping_point");
  if (!source.upd_type) codes.push("upd_type");
  else if (source.upd_type !== "БЕЗ УПД") {
    if (!filledText(source.upd_number, false)) codes.push("upd_number");
    if (source.upd_type !== "ЭДО" && !source.upd_url) codes.push("upd_file");
  }
  if (needsTrack(source) && !filledText(source.track_number)) codes.push("track_number");
  return codes;
}
/** Что вносит менеджер, а что склад (кроме трека — всё менеджер); DN и разрешение «без УПД» — не ячейки данных. */
export const WAREHOUSE_GAPS = ["track_number"];
export const MANAGER_GAPS = ["terms", "receiver", "phone", "carrier", "shipping_point", "upd_type", "upd_file", "upd_number"];

/** Прочитанный УПД ложится в отправку: файл, тип, № и дата документа, № счёта из «Основания» (`number` — что делать с другим
 *  уже внесённым №). Один запрос на всех: окно отправки, таблица «Данные отправок» и карточка. */
export const applyUpdAnswer = (shipment: Pick<Shipment, "id" | "version">, answer: WarehouseReceiptScan, number: "replace" | "keep", edo = false) =>
  shippingApi.applyUpdScan(shipment.id, {
    version: shipment.version, scan_file: answer.scan_file, upd_number: (answer.recognised.upd_number ?? "").trim(), upd_date: answer.recognised.upd_date || null,
    invoice_number: (answer.recognised.invoice_number ?? "").trim(), number, ...(edo ? { edo } : {}),
  });

/** Страницы, которая ждала чтения, больше нет: сервер не спрашиваем и в отправку не пишем. */
export class ReadingDropped extends Error {}
/** Пауза между вопросами «прочитали?». Таймер — у страницы (`signal`): ушли с неё — его нет, и дальше ничего не делается. */
export const pause = (ms: number, signal?: AbortSignal) => new Promise<void>((resolve, reject) => {
  if (signal?.aborted) { reject(new ReadingDropped()); return; }
  const drop = () => { clearTimeout(timer); reject(new ReadingDropped()); };
  const timer = setTimeout(() => { signal?.removeEventListener("abort", drop); resolve(); }, ms);
  signal?.addEventListener("abort", drop, { once: true });
});

/** Файл УПД → распознавание (очередь отправки, как у «Файл…» окна отправки) → ответ; ждёт до 4 минут. */
export async function readUpdFile(shipmentId: string, file: File, signal?: AbortSignal): Promise<WarehouseReceiptScan> {
  const api = shippingApi.updScan(shipmentId);
  let job = await api.scanFile(file);
  const deadline = Date.now() + 240_000;
  for (;;) {
    if (signal?.aborted) throw new ReadingDropped();
    if (job.result) return job.result;
    if (job.status === "failed") throw new Error(job.error || "Не удалось распознать УПД");
    if (Date.now() >= deadline) throw new Error("УПД не распознан вовремя");
    await pause(1500, signal);
    job = await api.scanJob(job.id);
  }
}

export interface AttachedUpd { shipment: Shipment; recognised: boolean; number: string; date: string; fresh: boolean;
  /** Среди листов — не УПД: файл приложен, № и дату сервер не внёс — его словами, почему. */
  remark?: string }
/** Прочитанное после того, как окно, из которого загрузили, закрыли: вносит страница — поверх нынешней отправки и со своими вопросами. */
export interface LateUpd {
  lay: (answer: WarehouseReceiptScan, edo: boolean) => Promise<AttachedUpd>;
  /** Не прочиталось: файл прикладывается, № и дата остаются «внести». */
  keep: (file: { name: string; type: string; base64: string }) => Promise<Shipment>;
}
/** Хозяин чтения (`updReadings.tsx`): `takeOver` — окна уже нет, дальше ведёт страница; `null` — окно на месте, всё как без неё.
 *  `read` — прочитано: дальше что бы ни случилось, второй раз не читаем. */
export interface ReadingOwner { signal: AbortSignal; takeOver: () => LateUpd | null; read?: (answer: WarehouseReceiptScan, edo: boolean) => void }
/** Среди листов документа есть не УПД (`foreign` ответа чтения): № и даты из него не будет, спрашивать о них не о чем. */
export const hasForeign = (answer: WarehouseReceiptScan) => Boolean((answer as { foreign?: unknown }).foreign);
/** «Загрузить» файл УПД: читаем, вносим файл, № и дату одним запросом. Другой уже внесённый № молча не затирается:
 *  `ask(внесённый, найденный)` — «заменить?» (сервер при гонке тоже отвечает конфликтом). Не прочиталось — файл всё равно
 *  прикладывается, № и дата остаются «внести». */
export async function attachUpdFile(shipment: Shipment, file: File, ask: (typed: string, found: string) => boolean | Promise<boolean>, owner?: ReadingOwner): Promise<AttachedUpd> {
  let answer: WarehouseReceiptScan;
  try { answer = await readUpdFile(shipment.id, file, owner?.signal); }
  catch (reason) {
    if (reason instanceof ReadingDropped) throw reason;
    const data = await readDataUrl(file);
    if (owner?.signal.aborted) throw new ReadingDropped();
    const late = owner?.takeOver();
    const kept = late ? await late.keep(data) : (await shippingApi.uploadUpd(shipment.id, shipment.version, data)).shipment;
    return { shipment: kept, recognised: false, number: "", date: "", fresh: false };
  }
  owner?.read?.(answer, isEdoFile(file) || shipment.upd_type === "ЭДО");
  const late = owner?.takeOver();
  if (late) return late.lay(answer, isEdoFile(file) || shipment.upd_type === "ЭДО");
  const found = (answer.recognised.upd_number ?? "").trim();
  const typed = shipment.upd_number.trim();
  let number: "replace" | "keep" = hasForeign(answer) || found && typed && typed !== found && !await ask(typed, found) ? "keep" : "replace";
  let result = await applyUpdAnswer(shipment, answer, number, isEdoFile(file) || shipment.upd_type === "ЭДО");
  if (result.status === "conflict") {
    number = await ask(result.current, result.found) ? "replace" : "keep";
    result = await applyUpdAnswer(shipment, answer, number, isEdoFile(file) || shipment.upd_type === "ЭДО");
  }
  if (result.status === "conflict") throw new Error("Отгрузка изменилась — данные обновлены, повторите");
  if (result.remark) return { shipment: result.shipment, recognised: false, number: "", date: "", fresh: false, remark: result.remark };
  const taken = number === "replace" && Boolean(found);
  return { shipment: result.shipment, recognised: true, number: taken ? found : "", date: taken ? answer.recognised.upd_date ?? "" : "", fresh: taken };
}
const readDataUrl = (file: File) => new Promise<{ name: string; type: string; base64: string }>((resolve, reject) => {
  const reader = new FileReader();
  reader.onload = () => resolve({ name: file.name, type: file.type || "application/octet-stream", base64: String(reader.result ?? "").split(",")[1] ?? "" });
  reader.onerror = () => reject(new Error("Не удалось прочитать файл"));
  reader.readAsDataURL(file);
});

/** «Взять данные КБ»: слова сервера о бумагах; прежний сервер молчит — общая просьба перепечатать. */
export const refreshed = (answer: unknown): Result => {
  const said = serverWords(answer);
  return { done: "Доставка обновлена", said: said.length ? said : ["Перепечатайте этикетки и документы"] };
};

/** Кнопка «—»: «данных нет, отправляем без них». */
export function DashButton({ onClick, label, on = false, title = "Данных нет — отправляем без них", disabled = false, text = "" }: {
  onClick: () => void; label: string; on?: boolean; title?: string; disabled?: boolean;
  /** Словами вместо «—»: там, где рядом нет легенды таблицы. */
  text?: string;
}) {
  return <button type="button" className={text ? "link-button" : on ? "dashbtn on" : "dashbtn"} title={title} aria-label={`Нет данных: ${label}`} disabled={disabled}
    onMouseDown={(event) => event.preventDefault()} onClick={onClick}>{text || "—"}</button>;
}

/** «Ждёт данных: адрес доставки, № УПД» или «Готова к отгрузке»; `ship` — со списком для «Отгрузить» (с треком ТК). */
export function DataChip({ shipment, ship = false }: { shipment: Shipment; ship?: boolean }) {
  const missing = ship ? shipment.missing_ship : shipment.missing_data;
  if (!missing.length) return <StatusChip tone="success" title="Все данные внесены">Готова к отгрузке</StatusChip>;
  return <span className="ship-gaps"><StatusChip tone="warning" title={`Не хватает: ${missing.join(", ")}`}>Ждёт данных</StatusChip>
    <span className="ship-gaps-list" title={missing.join(", ")}>{missing.join(", ")}</span></span>;
}

/* Один итог готовности и фактический список недостающих данных; общий для склада и менеджера. */
export interface ReadinessItem { label: string; ok: boolean }
interface ReadinessSource {
  receiver: string; phone: string; shipping_point: string; carrier: string; terms: string | null; upd_type: string | null;
  upd_number?: string; upd_url?: string; track_number?: string;
  ready_to_ship?: boolean; missing_ship?: string[];
  track_required?: boolean;
}

export function readinessItems(source: ReadinessSource, withTrack = false): ReadinessItem[] {
  const pickup = source.terms === "САМОВЫВОЗ" || isPickup(source.carrier);
  const way = source.terms || source.carrier ? [source.terms === "ДОСТАВКА ТК" ? "Доставка ТК" : pickup ? "Самовывоз" : "", !pickup ? source.carrier : ""].filter(Boolean).join(" · ") : "";
  const items: ReadinessItem[] = [
    (source.receiver ?? "").trim() ? { label: "Организация", ok: true } : { label: "нет организации", ok: false },
    way ? { label: way, ok: true } : { label: "нет условий доставки", ok: false },
  ];
  if (!pickup) items.push((source.shipping_point ?? "").trim() ? { label: "Адрес", ok: true } : { label: "нет адреса", ok: false });
  items.push((source.phone ?? "").trim() ? { label: "Телефон", ok: true } : { label: "нет телефона", ok: false });
  if (!source.upd_type) items.push({ label: "тип УПД не выбран", ok: false });
  else if (source.upd_type === "БЕЗ УПД") items.push({ label: "Без УПД", ok: true });
  else {
    const label = [updLabel(source.upd_type), source.upd_number ? `№ ${source.upd_number}` : ""].filter(Boolean).join(" ");
    items.push(source.upd_number === undefined || source.upd_number ? { label, ok: true } : { label: `${label} · нет №`, ok: false });
  }
  if (withTrack && needsTrack(source)) items.push(source.track_number?.trim() ? { label: "Трек", ok: true } : { label: "нет трека", ok: false });
  return items;
}

/** `gaps` — слова сервера для отправки (они главнее); для карточки проекта считаем незаполненные поля. */
export function Readiness({ source, gaps, withTrack = false }: { source: ReadinessSource; gaps?: string[]; withTrack?: boolean }) {
  const items = readinessItems(source, withTrack);
  const allMissing = gaps ?? items.filter((item) => !item.ok).map((item) => item.label);
  const missing = allMissing.filter((gap) => gap !== "трек-номер" && gap !== "нет трека");
  const trackMissing = allMissing.includes("трек-номер") || allMissing.includes("нет трека") || source.missing_ship?.includes("трек-номер")
    || (withTrack && items.some((item) => item.label === "нет трека"));
  const warehouse = source.ready_to_ship === false || Boolean(source.missing_ship?.length) || trackMissing;
  return <span className="ship-ready" aria-label="Готовность данных отправки">
    {missing.length === 0
      ? warehouse
        ? <StatusChip tone="warning" title={`Не хватает: ${(source.missing_ship ?? allMissing).join(", ") || "готовность склада"}`}>
          {trackMissing ? "Ждёт трек от склада" : "Ждёт склад"}</StatusChip>
        : <StatusChip tone="success" title="Все данные внесены">{source.ready_to_ship === true ? "Готово к отгрузке" : "Данные внесены"}</StatusChip>
      : <StatusChip tone="warning" title={`Не хватает: ${missing.join(", ")}`}>Ждёт данных менеджера</StatusChip>}
    {missing.length > 0 && <span className="ship-gaps-list">{missing.join(", ")}</span>}
  </span>;
}

const HISTORY_FIELDS: Array<{ key: ShipmentHistoryField; label: string; max: number }> = [
  { key: "receiver", label: "Организация", max: 512 }, { key: "contact", label: "Получатель", max: 255 },
  { key: "phone", label: "Телефон", max: 128 }, { key: "shipping_point", label: "Адрес доставки", max: 5000 },
  { key: "carrier", label: "Перевозчик", max: 255 }, { key: "track_number", label: "Трек-номер", max: 255 },
];
type HistoryChange = { key: ShipmentHistoryField; label: string; before: string; after: string };
const HISTORY_COLUMNS: DataColumn<HistoryChange>[] = [
  { key: "field", title: "Поле", value: (row) => row.label, wrap: true },
  { key: "before", title: "Было", value: (row) => row.before || "Не указано", wrap: true },
  { key: "after", title: "Станет", value: (row) => row.after || "Будет очищено", wrap: true },
];

/** У самовывоза ни адреса, ни перевозчика: вписать их в историю нельзя (сервер откажет), и полей нет. */
const historyFields = (shipment: Shipment) => HISTORY_FIELDS.filter(({ key }) => shipment.terms !== "САМОВЫВОЗ" || (key !== "shipping_point" && key !== "carrier"));

/** «Исправить историю» — форма в карточке отправки. `onState` — есть ли несохранённое и идёт ли запись: закрывает и
 *  спрашивает тот, кто форму показывает. */
export function ShipmentHistoryForm({ shipment: opened, close, onSaved, onState }: {
  shipment: Shipment; close: () => void; onSaved: () => Promise<void>; onState?: (state: { dirty: boolean; busy: boolean }) => void;
}) {
  const [shipment, setShipment] = useState(opened);
  const [selected, setSelected] = useState<ShipmentHistoryField[]>([]);
  const [values, setValues] = useState<Partial<Record<ShipmentHistoryField, string>>>({});
  const [reason, setReason] = useState("");
  const [source, setSource] = useState("");
  const [reviewing, setReviewing] = useState(false);
  const [conflict, setConflict] = useState(false);
  const [saved, setSaved] = useState(false);
  const [said, setSaid] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const reasonInput = useRef<HTMLTextAreaElement>(null);
  const sourceInput = useRef<HTMLInputElement>(null);
  const fields = historyFields(shipment);
  const dirty = !saved && (selected.length > 0 || Boolean(reason.trim() || source.trim()));
  const report = useRef(onState);
  report.current = onState;
  useEffect(() => { report.current?.({ dirty, busy }); }, [dirty, busy]);
  const changes: HistoryChange[] = fields.filter(({ key }) => selected.includes(key))
    .map(({ key, label }) => ({ key, label, before: shipment[key], after: (values[key] ?? shipment[key]).trim() }))
    .filter(({ before, after }) => before !== after);
  const reload = async () => {
    if (busy) return;
    setBusy(true); setError("");
    try {
      const latest = (await shippingApi.shipments()).shipments.find((item) => item.id === shipment.id);
      if (!latest) throw new Error("Отправка не найдена в списке. Закройте окно и откройте её заново.");
      if (!["Отгружена", "Закрыта"].includes(latest.status)) throw new Error("Статус отправки изменился. Закройте окно и проверьте отправку.");
      setShipment(latest); setValues({}); setSelected([]); setReason(""); setSource("");
      setReviewing(false); setConflict(false);
    } catch (failure) { setError(failureText(failure, "Не удалось загрузить отправку")); }
    finally { setBusy(false); }
  };
  const submit = async () => {
    if (busy || conflict || saved) return;
    setError("");
    if (!changes.length) { setError("Выберите поля и внесите исправления."); return; }
    if (!reason.trim()) { setError("Укажите причину исправления."); reasonInput.current?.focus(); return; }
    if (!source.trim()) { setError("Укажите источник правильных данных."); sourceInput.current?.focus(); return; }
    if (!reviewing) { setReviewing(true); return; }
    setBusy(true);
    try {
      const answer = await shippingApi.correctHistory(shipment.id, {
        version: shipment.version, reason: reason.trim(), source: source.trim(),
        ...Object.fromEntries(changes.map(({ key, after }) => [key, after])),
      });
      setSaid(serverWords(answer));
      setSaved(true);
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 409) {
        setConflict(true); setError("Отправка изменилась. Загрузите актуальные данные и проверьте исправление заново.");
      } else setError(failureText(failure, "Не удалось исправить историю"));
      setBusy(false); return;
    }
    try { await onSaved(); }
    catch (failure) { setError(failureText(failure, "Исправление сохранено, но список не обновлён. Закройте окно и обновите страницу.")); }
    finally { setBusy(false); }
  };
  return <form className="panel ship-data" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
      <h2>Исправление истории {shipmentTitle(shipment)}</h2>
      <p className="ship-data-sub"><ShipmentStageChip shipment={shipment} /> · дата отгрузки: {formatDate(shipment.shipped_at ?? "") || "не указана"}
        {" · "}{shipment.customer || shipment.receiver}</p>
      {reviewing ? <>
        <h3>Проверьте изменения</h3>
        <DataTable rows={changes} columns={HISTORY_COLUMNS} rowKey={(row) => row.key} compactBelow={7} />
        <p style={{ overflowWrap: "anywhere" }}><strong>Причина:</strong> {reason.trim()}</p>
        <p style={{ overflowWrap: "anywhere" }}><strong>Источник:</strong> {source.trim()}</p>
      </> : <>
        <div className="ship-form">
          {fields.map(({ key, label, max }) => <div key={key}>
            <label className="check-inline"><input type="checkbox" name={`change-${key}`} checked={selected.includes(key)} disabled={busy || conflict}
              aria-label={`Исправить ${label}`} onChange={(event) => setSelected(event.target.checked ? [...selected, key] : selected.filter((item) => item !== key))} />{label}</label>
            <input name={key} autoComplete="off" type={key === "phone" ? "tel" : "text"} aria-label={`Новое значение: ${label}`}
              value={values[key] ?? shipment[key]} maxLength={max} disabled={!selected.includes(key) || busy || conflict}
              onChange={(event) => setValues({ ...values, [key]: event.target.value })}
              onBlur={key === "phone" ? (event) => setValues({ ...values, phone: normalizePhone(event.target.value) }) : undefined} />
            {selected.includes(key) && <button type="button" className="secondary small" disabled={busy || conflict}
              aria-label={`Очистить ${label}`} onClick={() => setValues({ ...values, [key]: "" })}>Очистить</button>}
          </div>)}
          <label className="ship-span2">Причина исправления<textarea ref={reasonInput} name="reason" autoComplete="off" maxLength={2000} required
            value={reason} disabled={busy || conflict} onChange={(event) => setReason(event.target.value)} /></label>
          <label className="ship-span2">Источник правильных данных<input ref={sourceInput} name="source" autoComplete="off" maxLength={2000} required
            value={source} disabled={busy || conflict} onChange={(event) => setSource(event.target.value)} /></label>
        </div>
      </>}
      <ServerSaid done={saved ? "Исправление истории сохранено." : ""} said={said} />
      {error && <div className="error-banner" role="alert">{error}</div>}
      <div className="ship-actions"><span className="ship-actions-end">
        <button type="button" className="secondary" data-window-close="" disabled={busy} onClick={close}>{saved ? "Закрыть" : "Отмена"}</button>
        {reviewing && !conflict && !saved && <button type="button" className="secondary" disabled={busy} onClick={() => setReviewing(false)}>Вернуться к правке</button>}
        {conflict && <button type="button" className="secondary" disabled={busy} onClick={() => void reload()}>Загрузить актуальную отправку</button>}
        {!saved && <button className="primary" disabled={busy || conflict}>{busy ? "Сохраняем…" : reviewing ? "Записать исправление" : "Проверить исправление"}</button>}
      </span></div>
    </form>;
}
