import { NOTHING, ServerSaid, type Result } from "./ServerSaid";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ApiError, failureText, shippingApi, shippingFailureText } from "./api";
import { CARRIERS, isPickupShipment, needsTrack, shipmentCarrierText, termsText } from "./carriers";
import { formatDay } from "./format";
import { shortOrgName } from "./orgName";
import { normalizePhone, trackWarning } from "./phone";
import type { DispatchShipment } from "./productionIntakeApi";
import { useFieldGuard, useFocusAfterRefusal } from "./InlineField";
import { compareShipments } from "./shipmentOrder";
import { editableKeys, PartialSaveError, saveShipment, type DraftKey } from "./shipmentSaves";
import { DASH, DashButton, UPD_TYPES, filledText, updLabel } from "./ShipmentData";
import { shipmentGapCells, trackWait } from "./intakeBoard";
import { matchesShipment } from "./shipmentSearch";
import { ShipmentStageChip } from "./ShipmentStageChip";
import { shipmentTitle } from "./shipmentTitle";
import { useUpdReadings } from "./updReadings";
import { useConfirm } from "./useConfirm";
import "./intakeCardWindow.css";

/* «Данные отправок» (владелец 02.12.2026): одна строка — одна отправка, одна ячейка — одно значение. Чего не хватает —
   тёплая ячейка «внести» / «загрузить»: щелчок открывает поле прямо в ячейке, Enter сохраняет, Esc отменяет, Tab ведёт к
   следующей пустой, кнопка «—» значит «данных нет, отправляем без них» (у типа УПД — «Без УПД»). Сохраняют те же запросы,
   что окна отправки (`shipmentSaves`), с проверкой версии. */

const CONFLICT_TEXT = "Отгрузка изменилась — данные обновлены, повторите";
const TERMS_OPTIONS: Array<readonly [string, string]> = [["", "не выбран"], ["САМОВЫВОЗ", "Самовывоз"], ["ДОСТАВКА ТК", "Доставка ТК"]];
const CARRIER_OPTIONS: Array<readonly [string, string]> = [["", "не выбран"], ...CARRIERS.map((name) => [name, name] as const)];
const UPD_OPTIONS: Array<readonly [string, string]> = [["", "не выбран"], ...UPD_TYPES];

export type CellKind = "text" | "tel" | "date" | "select" | "file";

/** Ячейка с пробелом: «внести» (файл — «загрузить»); щелчок открывает поле. `dash` — что ставит кнопка «—». */
export function GapCell({ label, kind = "text", options = [], value, dash, fileLabel, onSave, onFile, onNext, autoOpen = false, empty, display, hook = false, maxLength, warn, reading = false }: {
  label: string; kind?: CellKind; options?: ReadonlyArray<readonly [string, string]>; value: string;
  /** Значение кнопки «—»; без него кнопки нет. */
  dash?: string;
  fileLabel?: string;
  onSave: (value: string) => Promise<void>;
  onFile?: (file: File) => Promise<void>;
  /** Tab: сохранить и перейти к следующей пустой ячейке. */
  onNext?: () => void;
  autoOpen?: boolean;
  /** Подпись пустой ячейки: по умолчанию тёплая «внести» («загрузить» у файла); «—» — обычная пустая, не пробел. */
  empty?: string;
  /** Внесённое значение: показывается вместо «внести», щелчок открывает поле. */
  display?: ReactNode;
  /** Скрытая «ручка» `.inline-field-pencil`: так окно отправки (главные кнопки карточки) открывает поле, не зная о ячейке. */
  hook?: boolean;
  /** Предел длины поля — как у сервера: лишнее не набирается. */
  maxLength?: number;
  /** Предупреждение под полем по набранному (не блокирует сохранение). */
  warn?: (draft: string) => string;
  /** Файл этой ячейки читается с прошлого раза: загрузили и ушли со вкладки. */
  reading?: boolean;
}) {
  const [open, setOpen] = useState(autoOpen);
  const [draft, setDraft] = useState(value);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const fileInput = useRef<HTMLInputElement>(null);
  // Esc закрывает поле раньше его blur; закрытое поле не сохраняется.
  const closed = useRef(!autoOpen);
  const text = empty ?? (kind === "file" ? "загрузить" : "внести");
  useFieldGuard(open && kind !== "file" && (Boolean(error) || (!busy && draft.trim() !== value.trim())), label);
  const field = useFocusAfterRefusal(open ? error : "");

  const close = () => { closed.current = true; setOpen(false); setError(""); };
  const send = async (next: string, after?: () => void) => {
    if (busy) return;
    if (next.trim() === value.trim() || (!next.trim() && !value.trim())) { close(); after?.(); return; }
    setBusy(true); setError("");
    try { await onSave(kind === "tel" ? normalizePhone(next) : next); closed.current = true; setOpen(false); after?.(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : String(reason)); }
    finally { setBusy(false); }
  };
  const upload = async (file: File | undefined) => {
    if (!file || !onFile) return;
    setBusy(true); setError("");
    try { await onFile(file); }
    catch (reason) { setError(reason instanceof Error ? reason.message : String(reason)); }
    finally { setBusy(false); }
  };

  if (kind === "file") return <span className="gap-cell-box">
    <button type="button" className="gap-cell-btn" disabled={busy || reading} aria-label={fileLabel ?? `${text}: ${label}`} onClick={() => fileInput.current?.click()}>{busy || reading ? "Распознаём…" : text}</button>
    <input ref={fileInput} type="file" hidden aria-label={`Файл: ${label}`} accept=".pdf,.xml,.zip,image/*,application/xml,text/xml,application/zip"
      onChange={(event) => { const chosen = event.target.files?.[0]; event.target.value = ""; void upload(chosen); }} />
    {error && <span className="inline-field-error" role="alert">{error}</span>}
  </span>;
  if (!open) {
    const edit = () => { closed.current = false; setDraft(value); setOpen(true); };
    return <span className="gap-cell-box">{display !== undefined && display !== null
      ? <button type="button" className="sd-value" aria-label={`Изменить: ${label}`} title={`Изменить: ${label}`} onClick={edit}>{display}</button>
      : <button type="button" className={text === "—" ? "sd-empty-btn" : "gap-cell-btn"} aria-label={`${text === "—" ? "Внести" : text}: ${label}`} onClick={edit}>{text}</button>}
      {hook && <button type="button" className="inline-field-pencil" hidden aria-hidden="true" tabIndex={-1} onClick={edit} />}</span>;
  }

  const keys = (event: React.KeyboardEvent<HTMLElement>) => {
    if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); if (!busy) close(); }  // ушедшее на сервер не отменить
    else if (event.key === "Enter") { event.preventDefault(); void send(draft); }
    else if (event.key === "Tab" && !event.shiftKey && onNext) { event.preventDefault(); void send(draft, onNext); }
  };
  // На время записи поле только не правится: выключенное теряет курсор, и Esc закрывал всё окно.
  const common = { ref: field, "aria-label": label, value: draft, "aria-invalid": error ? true as const : undefined, autoFocus: true, onKeyDown: keys,
    onBlur: () => { if (!closed.current && kind !== "select" && draft.trim() !== value.trim()) void send(draft); else if (!closed.current && kind !== "select") close(); } };
  return <span className="gap-cell-box gap-cell-open">
    {kind === "select"
      ? <select {...common} disabled={busy} onChange={(event) => { setDraft(event.target.value); if (event.target.value) void send(event.target.value); }}>
        {options.map(([key, name]) => <option key={key} value={key}>{name}</option>)}
        {draft && !options.some(([key]) => key === draft) && <option value={draft}>{draft}</option>}</select>
      : <input {...common} readOnly={busy} maxLength={maxLength} type={kind === "date" ? "date" : kind} onChange={(event) => { setDraft(event.target.value); setError(""); }} />}
    {dash !== undefined && <DashButton label={label} text={hook ? (dash === DASH ? "нет данных" : "без УПД") : ""} title={dash === DASH ? undefined : "УПД нет — отправляем без него"} onClick={() => void send(dash)} />}
    {!error && kind !== "select" && warn?.(draft) && <span className="inline-field-warning tone-warn" role="status">{warn(draft)}</span>}
    {error && <span className="inline-field-error" role="alert">{error}</span>}
  </span>;
}

interface Field {
  /** `title` — имя поля в подписях ячеек; `head` — короче в шапке, если имя длиннее значений (полное — в подсказке). */
  key: string; title: string; head?: string; draft: DraftKey; kind: CellKind;
  options?: ReadonlyArray<readonly [string, string]>; dash?: string;
  /** Предел длины поля на сервере. */
  maxLength?: number;
}
const FIELDS: Field[] = [
  { key: "receiver", title: "Организация", draft: "receiver", kind: "text", dash: DASH, maxLength: 512 },
  { key: "contact", title: "Получатель", draft: "contact", kind: "text", dash: DASH, maxLength: 255 },
  { key: "phone", title: "Телефон", draft: "phone", kind: "tel", dash: DASH, maxLength: 128 },
  { key: "shipping_point", title: "Адрес доставки", head: "Адрес", draft: "shipping_point", kind: "text", dash: DASH, maxLength: 1000 },
  { key: "terms", title: "Способ доставки", head: "Доставка", draft: "terms", kind: "select", options: TERMS_OPTIONS },
  { key: "carrier", title: "ТК", draft: "carrier", kind: "select", options: CARRIER_OPTIONS },
  { key: "upd_type", title: "Тип УПД", draft: "upd_type", kind: "select", options: UPD_OPTIONS, dash: "БЕЗ УПД" },
  { key: "upd_number", title: "№ УПД", draft: "upd_number", kind: "text", maxLength: 255 },
  { key: "upd_url", title: "Файл УПД", head: "Файл", draft: "upd_url", kind: "file" },
  { key: "upd_date", title: "Дата УПД", draft: "upd_date", kind: "date" },
  { key: "track_number", title: "Трек-номер", head: "Трек", draft: "track_number", kind: "text", dash: DASH, maxLength: 40 },
];

/** Какие отправки видны: где не хватает того, что вносит этот человек; все незакрытые; вместе с закрытыми. */
type View = "mine" | "open" | "all";
const VIEWS: ReadonlyArray<readonly [View, string, string]> = [
  ["mine", "Мои действия", "Отправки, где не хватает данных, которые вносите вы"],
  ["open", "Открытые", "Незакрытые отправки, сколько бы времени ни прошло"],
  ["all", "Все", "Вместе с закрытыми; без отменённых"],
];

export function ShipmentDataTable({ shipments, rights, reload, onOpen }: {
  shipments: DispatchShipment[];
  rights: { canManage: boolean; canWarehouse: boolean };
  reload: () => Promise<void> | void;
  onOpen?: (shipment: DispatchShipment) => void;
}) {
  const canEdit = rights.canManage || rights.canWarehouse;
  const [query, setQuery] = useState("");
  const [editing, setEditing] = useState<{ id: string; field: string } | null>(null);
  // Ответ сервера на правку приходит раньше перечитанного списка: до него сохраняем поверх свежей версии.
  const [local, setLocal] = useState<Record<string, DispatchShipment>>({});
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [result, setResult] = useState<Result>(NOTHING);
  // № и дата, подставленные из файла УПД: серая пометка «из файла».
  const [fromFile, setFromFile] = useState<Record<string, boolean>>({});
  // Строка, которую только что правили, не исчезает из «Моих действий», пока человек на экране: видно, что сохранилось.
  const [kept, setKept] = useState<Record<string, boolean>>({});
  const fresh = (shipment: DispatchShipment) => (local[shipment.id] && local[shipment.id].version > shipment.version ? local[shipment.id] : shipment);
  const [confirm, confirmWindow] = useConfirm();
  // Читает страница: ушли на «Доску» — чтение идёт дальше, вернулись — ячейка всё ещё «Распознаём…».
  const readings = useUpdReadings();
  const onScreen = useRef(true);
  useEffect(() => { onScreen.current = true; return () => { onScreen.current = false; }; }, []);
  /** Пробелы отправки, которые может закрыть этот человек. */
  const myGaps = (shipment: DispatchShipment) => shipmentGapCells(shipment).filter((gap) => (gap.role === "manager" ? rights.canManage : rights.canWarehouse));
  // Давняя отгрузка без файла или трека тоже ждёт: срока у незакрытой нет.
  const isOpen = (shipment: DispatchShipment) => !["Закрыта", "Отменена"].includes(shipment.status);
  const belongs = (shipment: DispatchShipment, view: View) => view === "all" ? shipment.status !== "Отменена"
    : view === "open" ? isOpen(shipment) : Boolean(kept[shipment.id]) || (isOpen(shipment) && myGaps(shipment).length > 0);
  // Внести нечего — человек сразу видит открытые отправки, а не пустую таблицу. Дальше вид выбирает он сам.
  const [view, setView] = useState<View>(() => canEdit && shipments.some((shipment) => belongs(shipment, "mine")) ? "mine" : "open");
  const inView = (shipment: DispatchShipment) => belongs(shipment, view);
  const views = VIEWS.filter(([key]) => key !== "mine" || canEdit);

  const rows = useMemo(() => {
    return shipments.map(fresh).filter((shipment) => inView(shipment) && matchesShipment(shipment, query)).sort(compareShipments);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shipments, local, kept, query, view, canEdit, rights.canManage, rights.canWarehouse]);

  // Чего не хватает — первыми колонками после «Этапа»: на 16" до них не прокручивать вбок. Колонка, ставшая первой, не
  // уезжает, когда её заполнили (видно, что сохранилось), до смены чипов; поиск порядок не меняет.
  const front = useRef({ view: "", fields: new Set<string>() });
  if (front.current.view !== view) front.current = { view, fields: new Set() };
  for (const shipment of shipments.map(fresh).filter(inView)) for (const gap of myGaps(shipment)) if (gap.field) front.current.fields.add(gap.field);
  const columns = [...FIELDS.filter((field) => front.current.fields.has(field.key)), ...FIELDS.filter((field) => !front.current.fields.has(field.key))];
  const order = columns.map((field) => field.key).join();

  /** Что правится в ячейке: ключ шапки или документов, плюс правила показа (самовывоз, БЕЗ УПД, трек). */
  const cellState = (shipment: DispatchShipment, field: Field) => {
    const keys = editableKeys(shipment, canEdit);
    const pickup = isPickupShipment(shipment);
    const noUpd = shipment.upd_type === "БЕЗ УПД";
    const gap = shipmentGapCells(shipment).some((item) => item.field === field.key);
    let editable = keys.has(field.draft);
    let hidden = "";
    if (field.key === "shipping_point" && pickup) hidden = "—";
    if (field.key === "carrier" && (pickup || (shipment.terms !== "ДОСТАВКА ТК" && !(shipment.carrier ?? "").trim()))) hidden = "—";
    if (["upd_url", "upd_number", "upd_date"].includes(field.key) && (noUpd || !shipment.upd_type)) hidden = "—";
    if (field.key === "upd_url" && shipment.upd_type === "ЭДО" && !shipment.upd_url) hidden = "—";
    if (field.key === "track_number" && !needsTrack(shipment) && !(shipment.track_number ?? "").trim()) hidden = "не нужен";
    // Трек ERP пока не примет (422) — ячейка не открывается и говорит, чего ждёт: «после УПД».
    if (field.key === "track_number" && trackWait(shipment)) hidden = trackWait(shipment);
    // Пробел, который просит доска, не прячется правилами показа: ячейка и доска говорят одно.
    if (gap) hidden = "";
    if (hidden) editable = false;
    return { editable, hidden, gap };
  };
  const targets = useMemo(() => rows.flatMap((shipment) => columns.filter((field) => {
    const state = cellState(shipment, field);
    return state.gap && state.editable && field.kind !== "file";
  }).map((field) => ({ id: shipment.id, field: field.key }))),
  // eslint-disable-next-line react-hooks/exhaustive-deps
  [rows, canEdit, order]);
  const next = (id: string, field: string) => {
    const at = targets.findIndex((item) => item.id === id && item.field === field);
    setEditing(targets[at + 1] ?? null);
  };

  const fail = async (reason: unknown): Promise<never> => {
    const cause = reason instanceof PartialSaveError ? reason.cause : reason;
    if (cause instanceof ApiError && cause.status === 409) { await reload(); throw new Error(CONFLICT_TEXT); }
    if (reason instanceof PartialSaveError && reason.saved) { setLocal((current) => ({ ...current, [reason.shipment.id]: reason.shipment })); setKept((current) => ({ ...current, [reason.shipment.id]: true })); }
    throw new Error(shippingFailureText(cause, "Не удалось сохранить отправку"));
  };
  const save = async (shipment: DispatchShipment, field: Field, value: string) => {
    setError(""); setNote(""); setResult(NOTHING);
    try {
      const saved = await saveShipment(fresh(shipment), { [field.draft]: value }, {}, (said) => setResult({ done: `${shipmentTitle(shipment)}: сохранено`, said }));
      setLocal((current) => ({ ...current, [saved.id]: saved })); setKept((current) => ({ ...current, [saved.id]: true }));
      await reload();
    } catch (reason) { await fail(reason); }
  };
  const upload = async (shipment: DispatchShipment, file: File) => {
    setError(""); setNote(""); setResult(NOTHING);
    try {
      const result = await readings.attach(fresh(shipment), [file], { open: () => onScreen.current, ask: (typed, found) => confirm({
        title: `Заменить № УПД на «${found}»?`, text: `В отправке записан «${typed}», в документе «${found}». «Отмена» оставит «${typed}».`, action: `Заменить на «${found}»` }) });
      if (!result) return;
      const saved = result.shipment as DispatchShipment;
      setLocal((current) => ({ ...current, [saved.id]: saved })); setKept((current) => ({ ...current, [saved.id]: true }));
      setFromFile((current) => ({ ...current, [saved.id]: result.fresh }));
      if (result.remark) setNote(`${shipmentTitle(saved)}: ${result.remark}`);
      else if (!result.recognised) setNote(`${shipmentTitle(saved)}: файл приложен, № и дату распознать не удалось — внесите их вручную.`);
      await reload();
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 409) { await reload(); throw new Error(CONFLICT_TEXT); }
      throw new Error(failureText(reason, "Файл УПД не загружен"));
    }
  };

  const plain = (shipment: DispatchShipment, field: Field): ReactNode => {
    const value = field.key === "terms" ? termsText(shipment.terms)
      : field.key === "upd_type" ? updLabel(shipment.upd_type)
      : field.key === "upd_date" ? formatDay(shipment.upd_date)
      : field.key === "carrier" ? shipmentCarrierText(shipment).replace(/^—$/, "")
      : field.key === "upd_url" ? "" : String(shipment[field.key as keyof DispatchShipment] ?? "");
    if (field.key === "upd_url") return shipment.upd_url
      ? <a className="link-button" href={shipment.upd_url} target="_blank" rel="noreferrer" aria-label={`Открыть файл УПД ${shipmentTitle(shipment)}`}>Открыть файл</a> : <span className="muted">—</span>;
    if (!filledText(value, field.key !== "upd_number")) return <span className="muted">—</span>;
    const auto = fromFile[shipment.id] && (field.key === "upd_number" || field.key === "upd_date");
    const warning = field.key === "track_number" ? trackWarning(value) : "";
    return <span className="sd-text" title={warning ? `${value}. ${warning}` : value}>{field.key === "receiver" ? shortOrgName(value) : value}{warning && <small className="sd-auto tone-warn">проверьте трек</small>}{auto && <small className="sd-auto">из файла</small>}</span>;
  };

  const cell = (shipment: DispatchShipment, field: Field) => {
    const state = cellState(shipment, field);
    if (state.hidden) return <td key={field.key} data-key={field.key}><span className="muted">{state.hidden}</span></td>;
    const name = `${field.title} ${shipmentTitle(shipment)}`;
    const value = field.key === "upd_type" ? shipment.upd_type ?? "" : String(shipment[field.key as keyof DispatchShipment] ?? "");
    const filled = field.kind === "file" ? Boolean(shipment.upd_url) : filledText(value, field.key !== "upd_number");
    if (state.gap && !state.editable) return <td key={field.key} data-key={field.key} className="gap-cell gap-cell-off" title="Эту ячейку на этом этапе здесь не правят">{field.kind === "file" ? "загрузить" : "внести"}</td>;
    if (!state.editable || (field.kind === "file" && filled)) return <td key={field.key} data-key={field.key}>{plain(shipment, field)}</td>;
    const open = editing?.id === shipment.id && editing.field === field.key;
    const options = field.key === "upd_type" && shipment.upd_type === "БЕЗ УПД" ? [...UPD_OPTIONS, ["БЕЗ УПД", "Без УПД"] as const] : field.options;
    return <td key={field.key} data-key={field.key} className={state.gap ? "gap-cell" : undefined}>
      <GapCell key={`${shipment.id}:${field.key}:${open}`} label={name} kind={field.kind} options={options} dash={field.dash} value={value}
        autoOpen={open} maxLength={field.maxLength} warn={field.key === "track_number" ? trackWarning : undefined} empty={state.gap ? undefined : "—"} display={filled ? plain(shipment, field) : undefined}
        onSave={(next) => save(shipment, field, next)} onFile={(file) => upload(shipment, file)} reading={field.kind === "file" && Boolean(readings.state(shipment.id))} onNext={() => next(shipment.id, field.key)} />
    </td>;
  };

  return <section className="sd-table" aria-label="Данные отправок">
    <div className="sd-tools">
      <input className="sd-search" type="search" placeholder="Проект, КБ, ГРН, PL, УПД, получатель, трек" aria-label="Поиск по данным отправок" value={query} onChange={(event) => setQuery(event.target.value)} />
      <span className="sd-views" role="group" aria-label="Какие отправки">{views.map(([key, title, hint]) => <button key={key} type="button" className={view === key ? "board-chip on" : "board-chip"}
        aria-pressed={view === key} title={hint} onClick={() => setView(key)}>{title} · {shipments.map(fresh).filter((shipment) => belongs(shipment, key)).length}</button>)}</span>
      <span className="muted sd-count">{rows.length} шт.</span>
    </div>
    <p className="sd-legend"><span className="sd-swatch" />не хватает — нажмите на ячейку и впишите, или «—», если данных нет</p>
    {error && <div className="error-banner" role="alert">{error}</div>}
    {confirmWindow}
    <ServerSaid {...result} />
    {note && <p className="sd-legend" role="status">{note}</p>}
    {rows.length === 0
      ? <div className="empty">{query.trim() ? <>Ничего не найдено · <button type="button" className="link-button" onClick={() => setQuery("")}>Сбросить поиск</button></>
        : view === "mine" ? <>Для вас внести нечего · <button type="button" className="link-button" onClick={() => setView("open")}>Показать открытые</button></>
          : view === "open" ? "Открытых отправок нет." : "Отправок нет."}</div>
      : <div className="table-scroll"><table className="sd-grid">
        <thead><tr><th className="sd-pin sd-pin-1">Проект</th><th className="sd-pin sd-pin-2">PL</th><th>Этап</th>
          {columns.map((field) => <th key={field.key} title={field.head ? field.title : undefined}>{field.head ?? field.title}</th>)}</tr></thead>
        <tbody>{rows.map((shipment) => {
          const projects = [...new Set(shipment.lines.map((line) => line.project))].join(", ");
          return <tr key={shipment.id} className={shipment.status === "Закрыта" ? "sd-closed" : undefined}>
          <td className="sd-pin sd-pin-1" title={projects || undefined}><strong>{projects || "—"}</strong></td>
          <td className="sd-pin sd-pin-2">{onOpen
            ? <button type="button" className="link-button" aria-label={`Открыть ${shipmentTitle(shipment)}`} onClick={() => onOpen(shipment)}>{shipment.pl_number || "без PL"}</button>
            : shipment.pl_number || <span className="muted">—</span>}</td>
          <td><ShipmentStageChip shipment={shipment} /></td>
          {columns.map((field) => cell(shipment, field))}
        </tr>;
        })}</tbody>
      </table></div>}
  </section>;
}
