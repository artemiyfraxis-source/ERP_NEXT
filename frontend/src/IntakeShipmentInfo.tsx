import { notClosed, ServerSaid } from "./ServerSaid";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { ApiError, failureText, shippingApi, shippingFailureText } from "./api";
import { CARRIERS, isPickupShipment, needsTrack, termsText } from "./carriers";
import { useDirectory, type Directory, type RecordIds } from "./CustomerPicker";
import { DELIVERY_FIELD_LABELS, DeliveryFields, type DeliveryDraft, type DeliveryKey } from "./deliveryFields";
import { EditSection, useSection } from "./EditSection";
import { formatDay, formatNumber } from "./format";
import { daysUntil } from "./productionGraph";
import { overdue } from "./ShipmentCard";
import { InlineField } from "./InlineField";
import { trackWait } from "./intakeBoard";
import type { DispatchShipment } from "./productionIntakeApi";
import { DASH, UPD_TYPES, gapCodes, updLabel } from "./ShipmentData";
import { KeptUpds, useUpdReadings } from "./updReadings";
import { StaleShipment } from "./updSheets";
import { trackWarning } from "./phone";
import { GapCell } from "./ShipmentDataTable";
import { shipmentTitle } from "./shipmentTitle";
import { editableKeys, PartialSaveError, saveShipment, storedValue, type DraftKey, type ShipmentDraft } from "./shipmentSaves";

/* Данные одной отправки на экране «Приёмка с производства» (владелец 26.11, v2): блоки «Документы», «Доставка»,
   «Получатель» и полоса «Срок · комментарии». Каждое поле с правкой сервера правится на месте (карандаш) или всем блоком
   («Редактировать»); вычисляемое (PL/DN, даты отгрузки) — только чтение. «Получатель» правится целиком: адрес и получатель
   выбираются из справочника заказчика, а организация и телефон идут вместе с ними.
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
const conflicted = (reason: unknown) => reason instanceof StaleShipment || (reason instanceof ApiError && reason.status === 409);

interface ShipmentInfoProps {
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
}

/** Другая отправка — другой блок: ни набранное, ни «перепечатайте PL…» прежней к ней не переходят. */
export function IntakeShipmentInfo(props: ShipmentInfoProps) { return <ShipmentInfo key={props.shipment.id} {...props} />; }

function ShipmentInfo({ shipment, rights, pl, dn, deliveryButton, onShipment, onHistory, onConflict }: ShipmentInfoProps) {
  const name = shipmentTitle(shipment);
  const editable = editableKeys(shipment, rights.canEdit);
  const can = (key: DraftKey) => editable.has(key);
  const [fileBusy, setFileBusy] = useState(false);
  const [fileError, setFileError] = useState("");
  // Читает страница: карточку закрыли — чтение идёт дальше, открыли снова — кнопка всё ещё «Распознаём…».
  const readings = useUpdReadings();
  const reading = readings.state(shipment.id);
  const onScreen = useRef(true);
  useEffect(() => { onScreen.current = true; return () => { onScreen.current = false; }; }, []);
  const fileInput = useRef<HTMLInputElement>(null);
  const historical = ["Отгружена", "Закрыта"].includes(shipment.status);
  const places = shipment.places || shipment.boxes?.length || 0;
  const pickup = isPickupShipment(shipment);
  const noUpd = shipment.upd_type === "БЕЗ УПД";

  const [said, setSaid] = useState<string[]>([]);
  // Почему отгруженная не закрылась, карточка говорит вверху, пока файл не заменят: здесь — остальное.
  const told = said.filter((text) => !notClosed(shipment).includes(text));
  /** Одна правка: шапка → документы → «Для перевозчика»; что успело сохраниться — в экран, отказ — словами сервера. */
  const save = async (draft: ShipmentDraft, records: RecordIds = {}) => {
    setSaid([]);
    try { onShipment(await saveShipment(shipment, draft, records, setSaid)); }
    catch (reason) {
      const cause = reason instanceof PartialSaveError ? reason.cause : reason;
      if (conflicted(cause)) { await onConflict(); throw new Error(CONFLICT_TEXT, { cause }); }
      if (reason instanceof PartialSaveError) {
        if (reason.saved) onShipment(reason.shipment);
        throw new Error(shippingFailureText(reason.cause, "Не удалось сохранить отправку") + (reason.saved ? " Часть полей сохранена." : ""), { cause });
      }
      throw new Error(shippingFailureText(reason, "Не удалось сохранить отправку"), { cause });
    }
  };
  const one = (key: DraftKey) => (value: string) => save({ [key]: value });
  const values = (keys: DraftKey[]) => Object.fromEntries(keys.map((key) => [key, storedValue(shipment, key)]));
  const codes = gapCodes(shipment);
  /** Пустое обязательное поле: тёплая «внести» открывает поле прямо здесь, «—» — «данных нет». */
  const GAP_CODE: Partial<Record<DraftKey, string>> = { terms: "terms", carrier: "carrier",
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

  const upload = async (files: File[]) => {
    if (!files.length) return;
    setFileBusy(true); setFileError(""); setSaid([]);
    try {
      // Файл читается: № и дата документа встают в отправку сами; не прочиталось — файл приложен, № и дата «внести».
      // Несколько файлов — листы одной УПД: сервер склеивает их в один документ.
      const result = await readings.attach(shipment, files, { open: () => onScreen.current, ask: (typed, found) =>
        window.confirm(`Заменить № УПД «${typed}» на «${found}» из документа?
ОК — заменить, Отмена — оставить мой №.`) });
      if (!result) return;
      onShipment(result.shipment as DispatchShipment);
      if (result.remark) setSaid([result.remark]);
      else if (!result.recognised) setFileError("Файл приложен, № и дату распознать не удалось — внесите их вручную.");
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
        ? <a className="link-button" href={shipment.upd_url} target="_blank" rel="noreferrer" aria-label={`Открыть файл УПД ${name}`}>Открыть файл</a>
        : noUpd || !shipment.upd_type ? dash : fileGap && canFile ? null : <span className="muted">файл не приложен</span>}
      {canFile && <>
        <button type="button" className={fileGap && !shipment.upd_url ? "gap-cell-btn" : "link-button"} disabled={fileBusy || Boolean(reading)} aria-label={`${shipment.upd_url ? "Заменить" : "Загрузить"} файл УПД ${name}`}
          onClick={() => fileInput.current?.click()}>{fileBusy || reading ? reading || "Распознаём…" : shipment.upd_url ? "Заменить" : fileGap ? "загрузить" : "Загрузить"}</button>
        {shipment.upd_url && <button type="button" className="link-button" disabled={fileBusy || Boolean(reading)} aria-label={`Убрать файл УПД ${name}`}
          onClick={() => void removeFile()}>Убрать</button>}
        <input ref={fileInput} type="file" hidden multiple={shipment.upd_type !== "ЭДО"} accept=".pdf,.xml,.zip,image/*,application/xml,text/xml,application/zip" aria-label={`Файл УПД ${name}`}
          onChange={(event) => { const chosen = Array.from(event.target.files ?? []); event.target.value = ""; void upload(chosen); }} />
      </>}
    </span>
    {fileError && <span className="inline-field-error" role="alert">{fileError}</span>}
  </div>;

  const updTypeOptions: Array<readonly [string, string]> = [["", shipment.delivery_snapshot_at ? "не выбран" : "из карточки проекта"], ...UPD_TYPES, ...(noUpd ? [["БЕЗ УПД", "Без УПД"] as const] : [])];
  const track = (shipment.track_number ?? "").trim();
  const trackWarn = trackWarning(track);
  /** Пока ERP трек не примет — не поле, а когда его впишут: «после УПД». */
  const wait = trackWait(shipment);
  const trackDisplay = track || (wait ? <span className="muted">{wait}</span> : needsTrack(shipment) ? dash : <span className="muted">не нужен</span>);
  const historyButton = historical && rights.canHistory
    ? <button type="button" className="link-button" aria-label={`Исправить историю ${name}`} onClick={onHistory}>Исправить историю…</button> : null;

  const docKeys: DraftKey[] = ["upd_type", "upd_number", "upd_date"];
  const deliveryKeys: DraftKey[] = ["terms", "carrier", "track_number"];
  const stripKeys: DraftKey[] = ["deadline", "note", "tk_note"];
  const any = (keys: DraftKey[]) => keys.some(can);

  return <div className="intake-info">
    <KeptUpds readings={readings} only={shipment.id} />
    {told.length > 0 && <ServerSaid done="Сохранено" said={told} />}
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
          {field("track_number", "Трек-номер", { wide: true, dataLabel: "Трек", display: trackDisplay, editable: can("track_number") && !wait && (needsTrack(shipment) || Boolean(track)),
            maxLength: 40,
            after: track ? <>{trackWarn && <small className="tone-warn" role="status" title={trackWarn}>проверьте трек</small>}<CopyButton text={track} label="трек-номер" /></> : null })}
          {/* Места и вес (прежняя шапка «Действия…»): считаются при упаковке, здесь — только для чтения. */}
          {places > 0 && readOnly("Мест", formatNumber(places))}
          {places > 0 && readOnly("Вес брутто, кг", (shipment.weight ?? "").trim() || dash)}
        </div>
      </EditSection>
      <RecipientSection shipment={shipment} editable={any([...RECIPIENT_KEYS])} gaps={codes} onSave={save} extra={historyButton} />
    <EditSection scope={shipment.id} title="Срок и комментарии" className="intake-panel intake-strip-section" editable={any(stripKeys)} values={values(stripKeys)} onSave={save}>
      <div className="intake-strip">
        {field("deadline", "Срок", { kind: "date", display: shipment.deadline ? <DeadlineText shipment={shipment} /> : undefined })}
        {shipment.packed_at && readOnly("Упакована", formatDay(shipment.packed_at))}
        {historical && <div className="intake-field"><span className="intake-field-label">Отгружена</span><span className="intake-field-value" data-label="Отгружена">
          {shipment.shipped_at ? formatDay(shipment.shipped_at) : dash}</span></div>}
        {field("note", "Комментарий для склада", { kind: "textarea", maxLength: 5000, dataLabel: "Комментарий для склада" })}
        {field("tk_note", "Для перевозчика", { kind: "textarea", maxLength: 5000 })}
      </div>
    </EditSection>
    </div>
  </div>;
}

const RECIPIENT_KEYS = ["receiver", "contact", "phone", "shipping_point"] as const;
type RecipientKey = typeof RECIPIENT_KEYS[number];

/** Блок «Получатель»: «Редактировать», карандаш и «внести» открывают весь блок — те же поля, что в остальных окнах доставки. */
function RecipientSection({ shipment, editable, gaps, onSave, extra }: {
  shipment: DispatchShipment; editable: boolean; gaps: string[]; onSave: (draft: ShipmentDraft, records: RecordIds) => Promise<void>; extra: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const pickup = isPickupShipment(shipment);
  const directory = useDirectory({ project: shipment.lines[0]?.project ?? "", name: shipment.customer, stored: shipment, enabled: open, prefill: false });
  const records = directory.changes(pickup);
  const stored = Object.fromEntries(RECIPIENT_KEYS.map((key) => [key, storedValue(shipment, key)])) as Record<RecipientKey, string>;
  return <EditSection scope={shipment.id} title="Получатель" editable={editable} values={stored} extra={extra} pending={Object.keys(records).length > 0}
    onEditing={(editing) => { setOpen(editing); directory.reset(); }} onSave={(draft) => onSave(draft, records).catch((reason: unknown) => { directory.refused(reason); throw reason; })}>
    <RecipientFields shipment={shipment} stored={stored} editable={editable} gaps={gaps} pickup={pickup} directory={directory} />
  </EditSection>;
}

function RecipientFields({ shipment, stored, editable, gaps, pickup, directory }: {
  shipment: DispatchShipment; stored: Record<RecipientKey, string>; editable: boolean; gaps: string[]; pickup: boolean; directory: Directory;
}) {
  const section = useSection()!;
  const box = useRef<HTMLDivElement>(null);
  const wanted = useRef<RecipientKey | null>(null);
  const idle = () => !document.activeElement || document.activeElement === document.body;
  // Открыли с одного поля — курсор в нём (когда справочник ответил и вид полей ясен); закрыли — обратно на его карандаш.
  useEffect(() => {
    const key = wanted.current;
    if (!key || !(section.editing ? directory.ready : true) || !idle()) return;
    if (section.editing) (box.current?.querySelector<HTMLElement>(`:is(input, button)[aria-label="${DELIVERY_FIELD_LABELS[key]}"], [aria-label="${DELIVERY_FIELD_LABELS[key]}"] button`))?.focus();
    else { box.current?.querySelector<HTMLElement>(`[data-key="${key}"] :is(.gap-cell-btn, .inline-field-pencil:not([hidden]))`)?.focus(); wanted.current = null; }
  }, [section.editing, directory.ready]);
  if (section.editing) return <div ref={box}><DeliveryFields className="delivery-panel" directory={directory} stored={{ phone: stored.phone }} showDash
    values={{ ...stored, terms: shipment.terms ?? (pickup ? "САМОВЫВОЗ" : ""), carrier: "", upd_type: "", ...section.draft } as DeliveryDraft} hide={["terms", "carrier", "upd_type"]}
    onChange={(patch) => { for (const key of RECIPIENT_KEYS) if (patch[key as DeliveryKey] !== undefined) section.set(key, patch[key as DeliveryKey]!); }} /></div>;
  const begin = (key: RecipientKey) => { wanted.current = key; section.start(); };
  const show = (key: RecipientKey, label: string, { wide = false, copy = "", linked = false } = {}) => {
    const text = stored[key].trim();
    const gap = editable && gaps.includes(key);
    return <div data-key={key} className={`intake-field ${gap ? "gap-field" : "inline-field"}${wide ? " wide" : ""}`}>
      <span className="intake-field-label">{label}{linked && text && <> <span className="delivery-mark">из справочника</span></>}</span>
      <span className="intake-field-value" data-label={label}>
        {/* Скрытая «ручка» — как у `GapCell hook`: главная кнопка карточки открывает первое пустое поле через неё. */}
        {gap ? <><button type="button" className="gap-cell-btn" aria-label={`внести: ${label}`} onClick={() => begin(key)}>внести</button>
          <button type="button" className="inline-field-pencil" hidden aria-hidden="true" tabIndex={-1} onClick={() => begin(key)} /></> : <>
          {key === "shipping_point" && pickup ? <span className="muted">самовывоз</span> : text || dash}
          {copy && text && !(key === "shipping_point" && pickup) && <CopyButton text={text} label={copy} />}
          {editable && <button type="button" className="inline-field-pencil" aria-label={`Изменить: ${label}`} title={`Изменить: ${label}`} onClick={() => begin(key)} />}</>}
      </span></div>;
  };
  return <div ref={box} className="intake-fields">
    {show("receiver", "Организация")}
    {show("contact", "Получатель", { linked: Boolean(shipment.contact_id) })}
    {show("phone", "Телефон", { copy: "телефон" })}
    {show("shipping_point", "Адрес", { wide: true, copy: "адрес", linked: Boolean(shipment.address_id) && !pickup })}
  </div>;
}
