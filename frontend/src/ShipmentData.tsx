import { shipmentTitle } from "./shipmentTitle";
import { useEffect, useMemo, useRef, useState } from "react";
import { ApiError, failureText, shippingApi, type Shipment, type ShipmentHistoryField, type UpdType, type WarehouseReceiptScan } from "./api";
import { DataTable, type DataColumn } from "./DataTable";
import { ItemCorrections } from "./ItemCorrection";
import { recentShipment, SHIPPED_DAYS } from "./intakeStages";
import { PageWindow } from "./PageWindow";
import { PICKUP_CARRIER, isPickup, needsTrack } from "./carriers";
import { StatusChip } from "./StatusChip";
import { isEdoFile, useUpdScan } from "./useUpdScan";
import { ScanDeviceLine } from "./ScanAgent";
import { useCanPrint, useCanScan } from "./rights";
import { openShippingForms } from "./shippingPrint";
import { formatDate } from "./format";
import { useDirectory, withRecords } from "./CustomerPicker";
import { NOTHING, ServerSaid, serverWords, type Result } from "./ServerSaid";
import { DeliveryFields, deliveryProblems, problemSummary } from "./deliveryFields";
import { normalizePhone } from "./phone";
import { shipmentDispatchStage, type DispatchStage } from "./dispatchStage";
import { PackDecision } from "./shippingCells";
import "./dispatch.css";
import { shopNow } from "./serverTime";
import { useNotClosed } from "./useNotClosed";

/* Данные отправки (владелец 28.10.2026): упаковывает и отгружает кладовщик, данные для отгрузки — тип доставки,
   перевозчик, адрес, получатель, телефон, УПД — вносит менеджер (Ульяна) или склад на доске «Приёмка с производства».
   Кладовщик может внести их сам теми же полями. Чего не хватает — решает сервер (`missing_data`, `missing_ship`):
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

/** Файл УПД → распознавание (очередь отправки, как у «Файл…» окна отправки) → ответ; ждёт до 4 минут. */
export async function readUpdFile(shipmentId: string, file: File, signal?: { stopped: boolean }): Promise<WarehouseReceiptScan> {
  const api = shippingApi.updScan(shipmentId);
  let job = await api.scanFile(file);
  const deadline = Date.now() + 240_000;
  for (;;) {
    if (job.result) return job.result;
    if (job.status === "failed") throw new Error(job.error || "Не удалось распознать УПД");
    if (signal?.stopped || Date.now() >= deadline) throw new Error("УПД не распознан вовремя");
    await new Promise((resolve) => window.setTimeout(resolve, 1500));
    job = await api.scanJob(job.id);
  }
}

export interface AttachedUpd { shipment: Shipment; recognised: boolean; number: string; date: string; fresh: boolean }
/** «Загрузить» файл УПД: читаем, вносим файл, № и дату одним запросом. Другой уже внесённый № молча не затирается:
 *  `ask(внесённый, найденный)` — «заменить?» (сервер при гонке тоже отвечает конфликтом). Не прочиталось — файл всё равно
 *  прикладывается, № и дата остаются «внести». */
export async function attachUpdFile(shipment: Shipment, file: File, ask: (typed: string, found: string) => boolean | Promise<boolean>): Promise<AttachedUpd> {
  let answer: WarehouseReceiptScan;
  try { answer = await readUpdFile(shipment.id, file); }
  catch {
    const kept = (await shippingApi.uploadUpd(shipment.id, shipment.version, await readDataUrl(file))).shipment;
    return { shipment: kept, recognised: false, number: "", date: "", fresh: false };
  }
  const found = (answer.recognised.upd_number ?? "").trim();
  const typed = shipment.upd_number.trim();
  let number: "replace" | "keep" = found && typed && typed !== found && !await ask(typed, found) ? "keep" : "replace";
  let result = await applyUpdAnswer(shipment, answer, number, isEdoFile(file) || shipment.upd_type === "ЭДО");
  if (result.status === "conflict") {
    number = await ask(result.current, result.found) ? "replace" : "keep";
    result = await applyUpdAnswer(shipment, answer, number, isEdoFile(file) || shipment.upd_type === "ЭДО");
  }
  if (result.status === "conflict") throw new Error("Отгрузка изменилась — данные обновлены, повторите");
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


/** Самовывоз отправки в форме: условие, а у старых записей — «Самовывоз» перевозчиком. */
const deliveryOf = (shipment: Shipment): string => shipment.terms ?? (isPickup(shipment.carrier) ? "САМОВЫВОЗ" : "");

/** Окно с данными одной отправки — только поля, которые вносит менеджер. Сохранение — через правку шапки и документов
 *  отправки (проверка версии на сервере): сначала шапка, потом документы, потом файл УПД. */
export function ShipmentDataWindow({ shipment: opened, close, onSaved, stage: given, canEdit: grantedEdit = true, canCorrectHistory = false }: {
  shipment: Shipment; close: () => void; onSaved: () => Promise<void> | void;
  /** Этап на общей лестнице (29.10); без него — как у принятой на склад отправки. */
  stage?: DispatchStage | null; canEdit?: boolean; canCorrectHistory?: boolean;
}) {
  const historical = opened.status === "Отгружена" || opened.status === "Закрыта";
  const canEdit = grantedEdit && opened.status !== "Закрыта" && opened.status !== "Отменена";
  const canEditHead = canEdit && !historical;
  const [correcting, setCorrecting] = useState(false);
  const stage: DispatchStage = given ?? shipmentDispatchStage(opened, "Принято складом") ?? "accepted";
  const shipped = stage === "shipped";
  const packed = stage === "packed";
  const afterPack = stage === "to_ship" || shipped;
  const deciding = stage === "ready" || stage === "accepted";
  // Скан или файл УПД сразу кладёт документ в отправку (версия растёт), поэтому окно ведёт свою копию отправки.
  const [shipment, setShipment] = useState<Shipment>(opened);
  const [delivery, setDelivery] = useState<string>(deliveryOf(shipment));
  // Способ доставки трогали: у старой записи («Самовывоз» перевозчиком, условий нет) выбор того же, что показано, — тоже выбор.
  const [termsTouched, setTermsTouched] = useState(false);
  const [carrier, setCarrier] = useState(isPickup(shipment.carrier) ? "" : shipment.carrier ?? "");
  const [point, setPoint] = useState(shipment.shipping_point ?? "");
  const [receiver, setReceiver] = useState(shipment.receiver ?? "");
  const [contact, setContact] = useState(shipment.contact ?? "");
  const [phone, setPhone] = useState(shipment.phone ?? "");
  const [warehouseNote, setWarehouseNote] = useState(shipment.note);
  const [updType, setUpdType] = useState<string>(shipment.upd_type ?? "");
  const [updNumber, setUpdNumber] = useState(shipment.upd_number);
  const [updDate, setUpdDate] = useState(shipment.upd_date ?? "");
  // «Убрать файл»: the attached file is dropped on «Сохранить» (empty `upd_url`); «Отмена» keeps it.
  const [removedUrl, setRemovedUrl] = useState("");
  const fileShown = Boolean(shipment.upd_url) && shipment.upd_url !== removedUrl;
  const [note, setNote] = useState("");
  const [applying, setApplying] = useState(false);
  const [replacing, setReplacing] = useState<{ answer: WarehouseReceiptScan; typed: string } | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<Result>(NOTHING);
  const pickup = delivery === "САМОВЫВОЗ";
  const carrierTrip = delivery === "ДОСТАВКА ТК";
  const noUpd = updType === "БЕЗ УПД";
  const notUpd = useNotClosed(shipment);
  const edoType = updType === "ЭДО";
  const directory = useDirectory({ project: shipment.lines[0]?.project ?? "", name: shipment.customer, stored: shipment, enabled: canEditHead && !shipped });
  // Распознавание идёт долго, а его ответ приходит из замыкания кнопки: свежее состояние — через ref.
  const latest = useRef({ shipment, updNumber, edoType });
  latest.current = { shipment, updNumber, edoType };

  /** Ответ чтения ложится в отправку: файл, тип, № и дата документа, № счёта из «Основания». Другой уже внесённый № молча
   *  не затирается: сначала вопрос «Заменить?». */
  const applyAnswer = async (answer: WarehouseReceiptScan, number?: "replace" | "keep") => {
    if (!canEdit) return;
    const { shipment: current, updNumber: typedRaw, edoType: edo } = latest.current;
    const found = (answer.recognised.upd_number ?? "").trim();
    const typed = typedRaw.trim();
    if (!number && found && typed && typed !== found) { setReplacing({ answer, typed }); return; }
    setReplacing(null); setApplying(true); setError(""); setNote(""); setResult(NOTHING);
    try {
      const result = await applyUpdAnswer(current, answer, number ?? "replace", edo);
      if (result.status === "conflict") { setReplacing({ answer, typed: result.current }); return; }
      const next = result.shipment;
      setShipment(next);
      setUpdType(next.upd_type ?? "");
      if (number !== "keep" && found) { setUpdNumber(next.upd_number); setUpdDate(next.upd_date ?? ""); }
      setNote(found ? `УПД № ${found} внесён${result.invoice ? `, № счёта ${result.invoice} — в проект` : ""}` : "Файл УПД приложен, номер в документе не найден — внесите его вручную");
      try { await onSaved(); } catch { /* список обновится при следующем открытии */ }
    } catch (reason) {
      setError(failureText(reason, "Не удалось приложить УПД"));
    } finally { setApplying(false); }
  };
  const answerRef = useRef(applyAnswer);
  answerRef.current = applyAnswer;
  const scanApi = useMemo(() => shippingApi.updScan(opened.id), [opened.id]);
  const scan = useUpdScan(scanApi, (answer) => void answerRef.current(answer));
  const canScan = useCanScan();
  const canPrint = useCanPrint();
  const printPl = async () => {
    setError("");
    try { openShippingForms((await shippingApi.print(shipment.id, "pl")).forms); }
    catch (reason) { setError(failureText(reason, "Не удалось открыть упаковочный лист")); }
  };
  const coarse = typeof window.matchMedia === "function" && window.matchMedia("(pointer: coarse)").matches;
  const reading = scan.scanning || applying;

  /** Окно правит то, что сохранил сервер: запись справочника могла измениться, самовывоз — стереть ТК и адрес. */
  const adopt = (next: Shipment) => {
    directory.reset(); setShipment(next); setReceiver(next.receiver ?? ""); setContact(next.contact ?? ""); setPhone(next.phone ?? ""); setPoint(next.shipping_point ?? "");
    setDelivery(deliveryOf(next)); setTermsTouched(false); setCarrier(isPickup(next.carrier) ? "" : next.carrier ?? "");
  };
  const sendsTerms = Boolean(delivery) && (delivery !== deliveryOf(shipment) || (termsTouched && delivery !== (shipment.terms ?? "")));
  const save = async () => {
    if (!canEdit) return;
    const records = canEditHead && !shipped ? directory.changes(pickup) : {};
    const summary = canEditHead && !records.contact_id ? problemSummary(deliveryProblems({ phone }, { phone: shipment.phone })) : "";
    if (summary) { setError(summary); return; }
    setSaving(true); setError(""); setResult(NOTHING);
    try {
      let current = shipment;
      let head: Record<string, unknown> = {};
      if (canEditHead) {
        if (receiver.trim() !== (shipment.receiver ?? "").trim()) head.receiver = receiver.trim();
        if (contact.trim() !== (shipment.contact ?? "").trim()) head.contact = contact.trim();
        if (phone.trim() !== (shipment.phone ?? "").trim()) head.phone = phone.trim();
        if (warehouseNote.trim() !== shipment.note.trim()) head.note = warehouseNote.trim();
        if (sendsTerms) head.terms = delivery;
        // Самовывоз не хранит ни адреса, ни перевозчика: скрытого форма не шлёт.
        if (delivery && !pickup && (carrier ?? "").trim() !== (shipment.carrier ?? "").trim()) head.carrier = (carrier ?? "").trim();
        if (!shipped && !pickup && (point ?? "").trim() !== (shipment.shipping_point ?? "").trim()) head.shipping_point = point.trim();
        head = withRecords(head, records);
      }
      let said: string[] = [];
      if (Object.keys(head).length) { const answer = await shippingApi.head(shipment.id, { version: current.version, ...head }); current = answer.shipment; said = serverWords(answer); adopt(current); setWarehouseNote(current.note); }
      const number = noUpd ? "" : updNumber.trim();
      const day = noUpd ? "" : updDate;
      const url = removedUrl && current.upd_url === removedUrl ? "" : current.upd_url;
      if (updType !== (current.upd_type ?? "") || number !== current.upd_number || day !== (current.upd_date ?? "")
        || url !== current.upd_url) {
        const answer = await shippingApi.documents(shipment.id, {
          version: current.version, upd_type: updType || null, upd_number: number, upd_date: day || null,
          upd_url: url, track_number: current.track_number,
        });
        current = answer.shipment; said = [...said, ...serverWords(answer)];
        setShipment(current); setUpdType(current.upd_type ?? ""); setUpdNumber(current.upd_number); setUpdDate(current.upd_date ?? ""); setRemovedUrl("");
      }
      await onSaved();
      if (said.length) { setResult({ done: "Сохранено", said }); return; }  // самовывоз не хранит ТК и адрес: окно остаётся и говорит об этом
      close();
    } catch (reason) {
      directory.refused(reason);
      setError(failureText(reason, "Не удалось сохранить данные отправки"));
      // Часть полей могла сохраниться: список и версия обновятся, окно остаётся открытым.
      try { await onSaved(); } catch { /* ошибку сохранения уже видно */ }
    } finally { setSaving(false); }
  };

  /** Введено и не сохранено: Esc и × сначала спрашивают. */
  const dirty = canEdit && ([[updType, shipment.upd_type], [updNumber, shipment.upd_number], [updDate, shipment.upd_date]].some(([now, was]) => (now ?? "") !== (was ?? ""))
    || (Boolean(removedUrl) && shipment.upd_url === removedUrl)
    || (canEditHead && ([[receiver, shipment.receiver], [contact, shipment.contact], [phone, shipment.phone], [point, shipment.shipping_point],
      [warehouseNote, shipment.note], [sendsTerms ? "1" : "", ""], [delivery, deliveryOf(shipment)], [carrier, isPickup(shipment.carrier) ? "" : shipment.carrier]].some(([now, was]) => (now ?? "").trim() !== (was ?? "").trim())
      || Object.keys(directory.changes(pickup)).length > 0)));
  const gaps = shipment.missing_data;
  if (correcting && grantedEdit && canCorrectHistory && historical) return <ShipmentHistoryWindow
    shipment={shipment} close={() => setCorrecting(false)} onSaved={async () => { await onSaved(); close(); }} />;
  return <PageWindow label={`Данные отправки ${shipmentTitle(shipment)}`} size="m" close={close} dirty={dirty}>
    {canEdit && scan.agentDialogs()}
    <form className="panel ship-data" onSubmit={(event) => { event.preventDefault(); if (canEdit) void save(); }}>
      <h2>Данные отправки {shipmentTitle(shipment)}</h2>
      {shipment.delivery_snapshot_at && <p className="ship-data-sub">Доставка закреплена за этой отправкой</p>}
      {shipment.delivery_snapshot_at && canEditHead && <p className="ship-data-sub">После изменения доставки перепечатайте этикетки и документы.</p>}
      <p className="ship-data-sub">{shipment.customer || shipment.receiver}{shipment.lines.length ? ` · ${[...new Set(shipment.lines.map((line) => line.project))].join(", ")}` : ""}
        {gaps.length > 0 && <span className="tone-warn"> · не хватает: {gaps.join(", ")}</span>}</p>
      {deciding && <div className="ship-block"><h3>Упаковка</h3>
        {[...new Set(shipment.lines.map((line) => line.project))].map((name) => <PackDecision key={name} project={name} editable={canEdit} />)}</div>}
      <div className="ship-block"><h3>{shipped ? "Доставка и УПД" : "Адрес и доставка"}</h3>
        <DeliveryFields values={{ receiver, contact, phone, shipping_point: point, terms: delivery, carrier, upd_type: updType }}
          stored={{ phone: shipment.phone }} directory={directory} readOnly={!canEditHead} updLocked={!canEdit} showDash={canEditHead} noUpd={noUpd}
          hide={shipped ? ["receiver", "contact", "phone", "shipping_point"] : []}
          required={{ terms: packed && !delivery, carrier: packed && carrierTrip && !carrier, upd_type: packed && !updType }}
          onChange={(patch) => {
            if (patch.receiver !== undefined) setReceiver(patch.receiver);
            if (patch.contact !== undefined) setContact(patch.contact);
            if (patch.phone !== undefined) setPhone(patch.phone);
            if (patch.shipping_point !== undefined) setPoint(patch.shipping_point);
            if (patch.terms !== undefined) { setDelivery(patch.terms); setTermsTouched(true); }
            if (patch.carrier !== undefined && patch.carrier !== PICKUP_CARRIER) setCarrier(patch.carrier);
            if (patch.upd_type !== undefined) setUpdType(patch.upd_type);
          }} />
        {!shipped && <label className="ship-comment">Комментарий для склада<textarea aria-label="Комментарий для склада" maxLength={5000} value={warehouseNote} readOnly={!canEditHead} onChange={canEditHead ? (event) => setWarehouseNote(event.target.value) : undefined} /></label>}
      </div>
      <div className="ship-block"><h3>УПД</h3><div className="ship-form">
        {!noUpd && (canEdit || fileShown) && <div className="ship-span2 ship-upd-scan">
          {canEdit && <span className="ship-upd-buttons">
            {!edoType && canScan && (scan.pages.length > 0
              ? <button type="button" className="secondary" disabled={reading} onClick={() => void scan.fromScanner()}>+ Страница</button>
              : <button type="button" className="secondary" disabled={reading} onClick={() => void scan.fromScanner(true)}>Сканировать</button>)}
            <button type="button" className="secondary" disabled={reading} onClick={() => fileInput.current?.click()}>{edoType ? "Файл ЭДО…" : "Файл…"}</button>
            <input ref={fileInput} type="file" hidden multiple={!edoType} aria-label="Файл УПД"
              accept={edoType ? ".pdf,.xml,.zip,application/pdf,application/xml,text/xml,application/zip" : ".pdf,.xml,.zip,image/*,application/xml,text/xml,application/zip"}
              {...(coarse && !edoType ? { capture: "environment" as const } : {})}
              onChange={(event) => { const files = Array.from(event.target.files ?? []); event.target.value = ""; if (files.length) void scan.fromFiles(files); }} />
          </span>}
          {canEdit && !edoType && <ScanDeviceLine />}
          {fileShown && <span className="ship-upd-attached">
            <a className="ship-upd-link" href={shipment.upd_url} target="_blank" rel="noreferrer">{edoType ? "Файл ЭДО" : "Скан УПД"} · открыть</a>
            {canEdit && <button type="button" className="secondary small" onClick={() => setRemovedUrl(shipment.upd_url ?? "")}>Убрать файл</button>}
          </span>}
          {canEdit && !fileShown && removedUrl && shipment.upd_url === removedUrl && <span className="ship-upd-removed">Файл уберётся при сохранении ·{" "}
            <a href="#" onClick={(event) => { event.preventDefault(); setRemovedUrl(""); }}>Вернуть</a></span>}
          {canEdit && (scan.statusText || applying || note) && <p className={`wr-scan-status${scan.error ? " error" : ""}`} role="status">
            {applying ? "Вношу УПД в отправку…" : scan.statusText || note}
            {scan.status ? <> <a href="#" onClick={(event) => { event.preventDefault(); scan.cancel(); }}>Отменить</a></> : null}
          </p>}
          {canEdit && replacing && <p className="warning-inline" role="alert">
            Заменить № УПД «{replacing.typed}» на «{replacing.answer.recognised.upd_number}» из документа?
            {" "}<button type="button" className="secondary small" onClick={() => void applyAnswer(replacing.answer, "replace")}>Заменить</button>
            {" "}<button type="button" className="secondary small" onClick={() => void applyAnswer(replacing.answer, "keep")}>Оставить мой №</button></p>}
        </div>}
        {updType && !noUpd && <label>№ УПД<input aria-label="№ УПД" value={updNumber} readOnly={!canEdit} onChange={canEdit ? (event) => setUpdNumber(event.target.value) : undefined} /></label>}
        {updType && !noUpd && <label>Дата УПД<input type="date" className="ship-narrow" aria-label="Дата УПД" value={updDate} disabled={!canEdit} onChange={canEdit ? (event) => setUpdDate(event.target.value) : undefined} /></label>}
      </div>
      {packed && (!updType || !delivery) && <p className="ship-required-note">Упаковано: УПД и ТК обязательны — внесите, чтобы склад мог отгрузить</p>}
      {afterPack
        ? <p className="muted ship-track">{(needsTrack(shipment) || shipment.track_number) && <>Трек: <strong>{shipment.track_number || "—"}</strong>{" · "}</>}{shipped ? "отгружено" : "упаковано"} {formatDate(String((shipped ? shipment.shipped_at : shipment.packed_at) ?? "").slice(0, 10)) || "—"}</p>
        : (needsTrack(shipment) || shipment.track_number) && <p className="muted ship-track">{shipment.track_number ? `Трек: ${shipment.track_number}` : "трек: ждём склад"}</p>}
      {shipment.no_upd_approved_by && <p className="ship-no-upd">без УПД — разрешил {shipment.no_upd_approved_by}{shipment.no_upd_approved_at ? `, ${formatDate(String(shipment.no_upd_approved_at).slice(0, 10))}` : ""}</p>}
      </div>
      {/* Отправки старше месяца на доске нет, а «Исправить позицию…» — в её карточке: говорим, как исправить здесь. */}
      <ItemCorrections notes={opened.corrections} hint={historical && !recentShipment(opened, shopNow())
        ? `Отправка старше ${SHIPPED_DAYS} дней: позицию в ней исправляет руководитель командной строкой на сервере.` : undefined} />
      {error && <div className="error-banner" role="alert">{error}</div>}
      <ServerSaid done={result.done} said={[...new Set([...result.said, ...notUpd])]} />
      <div className="ship-actions"><span className="ship-actions-end">
        {canEditHead && <button type="button" className="secondary" disabled={saving || reading} onClick={async () => {
          setSaving(true); setError(""); setResult(NOTHING);
          try {
            const answer = await shippingApi.head(shipment.id, { version: shipment.version, refresh_delivery: true });
            adopt(answer.shipment); setUpdType(answer.shipment.upd_type ?? "");
            setResult(refreshed(answer));
            await onSaved();
          } catch (reason) { setError(failureText(reason, "Не удалось обновить доставку КБ")); }
          finally { setSaving(false); }
        }}>Взять данные КБ</button>}
        {grantedEdit && canCorrectHistory && historical && <button type="button" className="secondary" disabled={saving || reading} onClick={() => setCorrecting(true)}>Исправить историю</button>}
        {shipment.pl_number && canPrint && <button type="button" className="secondary" onClick={() => void printPl()}>Печать ПЛ · {shipment.pl_number}</button>}
        <button type="button" className="secondary" data-window-close="" onClick={close}>{result.done ? "Закрыть" : "Отмена"}</button>
        {canEdit && <button className="primary" disabled={saving || reading}>{saving ? "Сохраняем…" : "Сохранить"}</button>}
      </span></div>
    </form>
  </PageWindow>;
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

function ShipmentHistoryWindow({ shipment, close, onSaved }: { shipment: Shipment; close: () => void; onSaved: () => Promise<void> }) {
  const [state, setState] = useState({ dirty: false, busy: false });
  return <PageWindow label={`Исправление истории ${shipmentTitle(shipment)}`} size="l" close={() => { if (!state.busy) close(); }} dirty={state.dirty}>
    <ShipmentHistoryForm shipment={shipment} close={close} onSaved={onSaved} onState={setState} />
  </PageWindow>;
}

/** «Исправить историю» без своего окна: форма для карточки отправки и для окна. `onState` — есть ли несохранённое и идёт ли
 *  запись: закрывает и спрашивает тот, кто форму показывает. */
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
      <p className="ship-data-sub">{shipment.status} · дата отгрузки: {formatDate(shipment.shipped_at ?? "") || "не указана"}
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
