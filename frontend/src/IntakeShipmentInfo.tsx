import { useRef, useState, type ReactNode } from "react";
import { ApiError, failureText, shippingApi, shippingFailureText } from "./api";
import { CARRIERS, isPickupShipment, needsTrack, termsText } from "./carriers";
import { EditSection } from "./EditSection";
import { formatDay, formatNumber } from "./format";
import { daysUntil } from "./productionGraph";
import { overdue } from "./ShipmentCard";
import { InlineField } from "./InlineField";
import type { DispatchShipment } from "./productionIntakeApi";
import { DASH, UPD_TYPES, attachUpdFile, gapCodes, updLabel } from "./ShipmentData";
import { trackWarning } from "./phone";
import { GapCell } from "./ShipmentDataTable";
import { shipmentTitle } from "./shipmentTitle";
import { editableKeys, PartialSaveError, saveShipment, storedValue, type DraftKey, type ShipmentDraft } from "./shipmentSaves";

/* Данные одной отправки на экране «Приёмка с производства» (владелец 26.11, v2): блоки «Документы», «Доставка»,
   «Получатель» и полоса «Ждём · Срок · комментарии · Организация». Каждое поле с правкой сервера правится на месте
   (карандаш) или всем блоком («Редактировать»); вычисляемое («Ждём», PL/DN, даты отгрузки) — только чтение.
   После отгрузки шапка — только «Исправить историю…» (руководитель), документы — дополнить. */

const dash = <span className="muted">—</span>;

/** Срок с пометкой (прежняя шапка «Действия…», INT-CARD): «24.12.2026 · просрочено на 3 дн.»; срок раньше заведения
 *  отправки — «проверьте дату» (похоже на опечатку). Просрочено — пока отправка не уехала. */
function DeadlineText({ shipment }: { shipment: DispatchShipment }) {
  const day = shipment.deadline;
  if (!day) return null;
  const late = overdue(shipment);
  const behind = late ? Math.max(1, -daysUntil(day)) : 0;
  const since = String(shipment.created_at ?? "").slice(0, 10);
  const odd = late && Boolean(since) && day < since;
  return <>{formatDay(day)}{late && <span className="tone-danger" title={odd ? `Срок раньше даты заведения ${formatDay(since)} — похоже на опечатку в дате` : undefined}>
    {odd ? " · проверьте дату" : ` · просрочено на ${behind} дн.`}</span>}</>;
}
const readOnly = (label: string, value: ReactNode) => <div className="intake-field"><span className="intake-field-label">{label}</span>
  <span className="intake-field-value" data-label={label}>{value}</span></div>;
const TERMS_OPTIONS: Array<readonly [string, string]> = [["", "не выбран"], ["САМОВЫВОЗ", "Самовывоз"], ["ДОСТАВКА ТК", "Доставка ТК"]];
const CARRIER_OPTIONS: Array<readonly [string, string]> = [["", "не выбран"], ...CARRIERS.map((name) => [name, name] as const)];

export function CopyButton({ text, label }: { text: string; label: string }) {
  return <button type="button" className="intake-copy" title={`Скопировать: ${label}`} aria-label={`Скопировать ${label}`}
    onClick={(event) => { event.stopPropagation(); try { void navigator.clipboard?.writeText(text); } catch { /* буфер недоступен — копировать вручную */ } }} />;
}

export interface ShipmentInfoRights {
  /** Правка данных отправки («Отгрузка» или «Отгрузка — склад»). */
  canEdit: boolean;
  /** «Исправить историю…» отгруженной отправки (руководитель). */
  canHistory: boolean;
}

/** Отказ 409: отправку уже изменили — экран перечитывает данные, а человек повторяет правку на свежей версии. */
export const CONFLICT_TEXT = "Отгрузка изменилась — данные обновлены, повторите";
const conflicted = (reason: unknown) => reason instanceof ApiError && reason.status === 409;

export function IntakeShipmentInfo({ shipment, rights, pl, dn, deliveryButton, onShipment, onHistory, onConflict }: {
  shipment: DispatchShipment;
  rights: ShipmentInfoRights;
  /** Прежнее «Ждём» убрано (02.12.2026): пустое поле само светится «внести». Параметр оставлен, чтобы экраны не менялись. */
  gaps?: string[];
  pl: ReactNode;
  dn: ReactNode;
  /** «Доставка КБ» — окно доставки КБ этой отправки. */
  deliveryButton?: ReactNode;
  /** Отправка из ответа сервера после правки — экран заменяет её у себя. */
  onShipment: (next: DispatchShipment) => void;
  onHistory: () => void;
  /** 409 «Отгрузка изменилась»: перечитать отправку (данные экрана). */
  onConflict: () => Promise<void> | void;
}) {
  const name = shipmentTitle(shipment);
  const editable = editableKeys(shipment, rights.canEdit);
  const can = (key: DraftKey) => editable.has(key);
  const [fileBusy, setFileBusy] = useState(false);
  const [fileError, setFileError] = useState("");
  const fileInput = useRef<HTMLInputElement>(null);
  const historical = ["Отгружена", "Закрыта"].includes(shipment.status);
  const places = shipment.places || shipment.boxes?.length || 0;
  const pickup = isPickupShipment(shipment);
  const noUpd = shipment.upd_type === "БЕЗ УПД";

  /** Одна правка: шапка → документы → «Для перевозчика»; что успело сохраниться — в экран, отказ — словами сервера. */
  const save = async (draft: ShipmentDraft) => {
    try { onShipment(await saveShipment(shipment, draft)); }
    catch (reason) {
      const cause = reason instanceof PartialSaveError ? reason.cause : reason;
      if (conflicted(cause)) { await onConflict(); throw new Error(CONFLICT_TEXT); }
      if (reason instanceof PartialSaveError) {
        if (reason.saved) onShipment(reason.shipment);
        throw new Error(shippingFailureText(reason.cause, "Не удалось сохранить отправку") + (reason.saved ? " Часть полей сохранена." : ""));
      }
      throw new Error(shippingFailureText(reason, "Не удалось сохранить отправку"));
    }
  };
  const one = (key: DraftKey) => (value: string) => save({ [key]: value });
  const values = (keys: DraftKey[]) => Object.fromEntries(keys.map((key) => [key, storedValue(shipment, key)]));
  const codes = gapCodes(shipment);
  /** Пустое обязательное поле: тёплая «внести» открывает поле прямо здесь, «—» — «данных нет». */
  const GAP_CODE: Partial<Record<DraftKey, string>> = { receiver: "receiver", phone: "phone", shipping_point: "shipping_point", terms: "terms", carrier: "carrier",
    upd_type: "upd_type", upd_number: "upd_number", track_number: "track_number" };
  const field = (key: DraftKey, label: string, extra: Partial<Parameters<typeof InlineField>[0]> = {}) => {
    const code = GAP_CODE[key];
    const editable = extra.editable ?? can(key);
    if (code && codes.includes(code) && editable) {
      const kind = extra.kind === "select" ? "select" : extra.kind === "tel" ? "tel" : "text";
      return <div className="intake-field gap-field"><span className="intake-field-label">{label}</span>
        <span className="intake-field-value" data-label={extra.dataLabel ?? label}>
          <GapCell hook label={label} kind={kind} maxLength={extra.maxLength} warn={key === "track_number" ? trackWarning : undefined} options={extra.options} value={storedValue(shipment, key)} onSave={one(key)}
            dash={kind === "select" ? (key === "upd_type" ? "БЕЗ УПД" : undefined) : (key === "upd_number" ? undefined : DASH)} /></span></div>;
    }
    return <InlineField name={key} label={label} value={storedValue(shipment, key)} editable={can(key)} onSave={one(key)} {...extra} />;
  };

  const upload = async (file: File | undefined) => {
    if (!file) return;
    setFileBusy(true); setFileError("");
    try {
      // Файл читается: № и дата документа встают в отправку сами; не прочиталось — файл приложен, № и дата «внести».
      const result = await attachUpdFile(shipment, file, (typed, found) =>
        window.confirm(`Заменить № УПД «${typed}» на «${found}» из документа?
ОК — заменить, Отмена — оставить мой №.`));
      onShipment(result.shipment as DispatchShipment);
      if (!result.recognised) setFileError("Файл приложен, № и дату распознать не удалось — внесите их вручную.");
    } catch (reason) {
      if (conflicted(reason)) { await onConflict(); setFileError(CONFLICT_TEXT); }
      else setFileError(failureText(reason, "Файл УПД не загружен"));
    }
    finally { setFileBusy(false); }
  };
  const removeFile = async () => {
    if (!window.confirm(`Убрать файл УПД из отправки ${name}?`)) return;
    setFileBusy(true); setFileError("");
    try { await save({ upd_url: "" }); }
    catch (reason) { setFileError(reason instanceof Error ? reason.message : String(reason)); }
    finally { setFileBusy(false); }
  };
  const canFile = can("upd_url") && !noUpd;
  const fileGap = codes.includes("upd_file");
  const file = <div className="intake-field">
    <span className="intake-field-label">Файл УПД</span>
    <span className="intake-field-value intake-file" data-label="Файл УПД">
      {shipment.upd_url
        ? <a href={shipment.upd_url} target="_blank" rel="noreferrer" aria-label={`Открыть файл УПД ${name}`}>Открыть файл</a>
        : noUpd || !shipment.upd_type ? dash : fileGap && canFile ? null : <span className="muted">файл не приложен</span>}
      {canFile && <>
        <button type="button" className={fileGap && !shipment.upd_url ? "gap-cell-btn" : "link-button"} disabled={fileBusy} aria-label={`${shipment.upd_url ? "Заменить" : "Загрузить"} файл УПД ${name}`}
          onClick={() => fileInput.current?.click()}>{fileBusy ? "Распознаём…" : shipment.upd_url ? "Заменить" : fileGap ? "загрузить" : "Загрузить"}</button>
        {shipment.upd_url && <button type="button" className="link-button" disabled={fileBusy} aria-label={`Убрать файл УПД ${name}`}
          onClick={() => void removeFile()}>Убрать</button>}
        <input ref={fileInput} type="file" hidden accept=".pdf,.xml,.zip,image/*,application/xml,text/xml,application/zip" aria-label={`Файл УПД ${name}`}
          onChange={(event) => { const chosen = event.target.files?.[0]; event.target.value = ""; void upload(chosen); }} />
      </>}
    </span>
    {fileError && <span className="inline-field-error" role="alert">{fileError}</span>}
  </div>;

  const updTypeOptions: Array<readonly [string, string]> = [["", shipment.delivery_snapshot_at ? "не выбран" : "из карточки проекта"], ...UPD_TYPES, ...(noUpd ? [["БЕЗ УПД", "Без УПД"] as const] : [])];
  const track = (shipment.track_number ?? "").trim();
  const trackWarn = trackWarning(track);
  const trackDisplay = track || (needsTrack(shipment) ? dash : <span className="muted">не нужен</span>);
  const historyButton = historical && rights.canHistory
    ? <button type="button" className="link-button" aria-label={`Исправить историю ${name}`} onClick={onHistory}>Исправить историю…</button> : null;

  const docKeys: DraftKey[] = ["upd_type", "upd_number", "upd_date"];
  const deliveryKeys: DraftKey[] = ["terms", "carrier", "track_number"];
  const recipientKeys: DraftKey[] = ["contact", "phone", "shipping_point"];
  const stripKeys: DraftKey[] = ["deadline", "note", "tk_note", "receiver"];
  const any = (keys: DraftKey[]) => keys.some(can);

  return <div className="intake-info">
    <div className="intake-panels">
      <EditSection scope={shipment.id} title="Документы" editable={any(docKeys)} values={values(docKeys)} onSave={save}>
        <div className="intake-fields">
          {field("upd_type", "УПД", { kind: "select", options: updTypeOptions, dataLabel: "УПД",
            display: shipment.upd_type ? <>{updLabel(shipment.upd_type)}{shipment.inherited.includes("upd_type") && <small className="muted"> · из карточки</small>}</> : undefined })}
          {field("upd_number", "№ УПД", { editable: can("upd_number") && !noUpd })}
          {field("upd_date", "Дата УПД", { kind: "date", editable: can("upd_date") && !noUpd, display: shipment.upd_date ? formatDay(shipment.upd_date) : undefined })}
          {file}
          <div className="intake-field"><span className="intake-field-label">PL</span><span className="intake-field-value" data-label="PL">{pl}</span></div>
          <div className="intake-field"><span className="intake-field-label">DN</span><span className="intake-field-value" data-label="DN">{dn}</span></div>
        </div>
      </EditSection>
      <EditSection scope={shipment.id} title="Доставка" editable={any(deliveryKeys)} values={values(deliveryKeys)} onSave={save} extra={deliveryButton}>
        <div className="intake-fields">
          {field("terms", "Способ доставки", { kind: "select", options: TERMS_OPTIONS, display: (pickup ? "Самовывоз" : termsText(shipment.terms)) || undefined })}
          {field("carrier", "Перевозчик", { kind: "select", options: CARRIER_OPTIONS, dataLabel: "ТК", display: pickup ? dash : undefined })}
          {field("track_number", "Трек-номер", { wide: true, dataLabel: "Трек", display: trackDisplay, editable: can("track_number") && (needsTrack(shipment) || Boolean(track)),
            maxLength: 40,
            after: track ? <>{trackWarn && <small className="tone-warn" role="status" title={trackWarn}>проверьте трек</small>}<CopyButton text={track} label="трек-номер" /></> : null })}
          {/* Места и вес (прежняя шапка «Действия…»): считаются при упаковке, здесь — только для чтения. */}
          {places > 0 && readOnly("Мест", formatNumber(places))}
          {places > 0 && readOnly("Вес брутто, кг", (shipment.weight ?? "").trim() || dash)}
        </div>
      </EditSection>
      <EditSection scope={shipment.id} title="Получатель" editable={any(recipientKeys)} values={values(recipientKeys)} onSave={save} extra={historyButton}>
        <div className="intake-fields">
          {field("contact", "Получатель", { maxLength: 255 })}
          {field("phone", "Телефон", { kind: "tel", maxLength: 128, after: (shipment.phone ?? "").trim() ? <CopyButton text={shipment.phone.trim()} label="телефон" /> : null })}
          {field("shipping_point", "Адрес", { wide: true, maxLength: 1000, display: pickup ? <span className="muted">самовывоз</span> : undefined,
            after: !pickup && (shipment.shipping_point ?? "").trim() ? <CopyButton text={shipment.shipping_point.trim()} label="адрес" /> : null })}
        </div>
      </EditSection>
    <EditSection scope={shipment.id} title="Срок и комментарии" className="intake-panel intake-strip-section" editable={any(stripKeys)} values={values(stripKeys)} onSave={save}>
      <div className="intake-strip">
        {field("deadline", "Срок", { kind: "date", display: shipment.deadline ? <DeadlineText shipment={shipment} /> : undefined })}
        {shipment.packed_at && readOnly("Упакована", formatDay(shipment.packed_at))}
        {historical && <div className="intake-field"><span className="intake-field-label">Отгружена</span><span className="intake-field-value" data-label="Отгружена">
          {shipment.shipped_at ? formatDay(shipment.shipped_at) : dash}</span></div>}
        {field("note", "Комментарий для склада", { kind: "textarea", maxLength: 5000, dataLabel: "Комментарий для склада" })}
        {field("tk_note", "Для перевозчика", { kind: "textarea", maxLength: 5000 })}
        {field("receiver", "Организация", { maxLength: 512 })}
      </div>
    </EditSection>
    </div>
  </div>;
}
