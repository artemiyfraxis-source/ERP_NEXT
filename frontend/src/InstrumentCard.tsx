import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  failureText, instrumentConcessionApi, instrumentMatingsApi, productionApi, referencesApi, rfInterfacesApi,
  type InstrumentConcessionState, type InstrumentFile, type InstrumentFileKind, type InstrumentMatingsSnapshot,
  type InstrumentMeasurement, type InstrumentRfDetails, type ProductionInstrument, type RfInterface,
} from "./api";
import { formatDateTime, formatDay, formatMoment, formatNumber, formatRecordedDay } from "./format";
import { InstrumentConcession } from "./InstrumentConcession";
import { InstrumentLabelPrint } from "./InstrumentLabelPrint";
import { matingTone } from "./InstrumentMatings";
import { InstrumentVnaChecks } from "./InstrumentVnaChecks";
import { InstrumentVnaControl } from "./InstrumentVnaControl";
import {
  errorText, evidenceWords, fileBase64, instrumentCategory, instrumentCategoryTitles, InstrumentStockWindow, PreviousNumbers,
} from "./InstrumentWindow";
import { PageWindow } from "./PageWindow";
import { RowActionMenu, type RowAction } from "./RowActionMenu";
import { StatusChip } from "./StatusChip";

/* Статус в карточке тот же, что в списке: у действующего — «Просрочена» / «До 30 дней» по сроку, который считает сервер. */
const dueTones: Record<string, "danger" | "warning"> = { "Просрочена": "danger", "До 30 дней": "warning" };

type History = Awaited<ReturnType<typeof referencesApi.instrumentHistory>>;
type MeasurementRow = InstrumentFile & { measurement?: InstrumentMeasurement; reference: boolean };

const verdictWords: Record<NonNullable<InstrumentMeasurement["verdict"]>, [string, string]> = {
  pass: ["Годен", "tone-ok"], fail: ["Не годен", "tone-danger"], border: ["Годен", "tone-ok"], not_judged: ["Не оценён", ""],
};
/** Замер этого СИ; эталонная кривая ВАЦ, снятая с перехода (`vna_control_api`), — документ: норме перехода её не судили. */
const isMeasurement = (file: InstrumentFile) => /\.s2p$/i.test(file.file_name) && !/^Эталонная кривая ВАЦ/i.test(file.file_name);
const limit = (value: number | null) => value === null ? ">2" : formatNumber(value, { digits: 2, minDigits: 2 });
const ghz = (value: number | null | undefined) => value === null || value === undefined ? "" : formatNumber(value, { digits: 3 });

/** Наименование без артикула, если он записан отдельно (владелец 04.12.2026: «артикул сидит в наименовании»). */
function shownName(name: string, article: string | undefined): string {
  const code = article?.trim();
  if (!code) return name;
  const escaped = code.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const stripped = name.replace(new RegExp(`(^|\\s)${escaped}(?=\\s|$)`), " ").replace(/\s+/g, " ").trim().replace(/[\s,–—-]+$/, "");
  return stripped || name;
}

/** Разъём по-русски: род — по центральному контакту; SMA с несовпадающими корпусом и контактом — RP-SMA. */
function connectorName(port: RfInterface): string {
  const reverse = port.series === "SMA" && port.body && port.center && (port.body === "вилка") !== (port.center === "штырь");
  const gender = port.center === "штырь" ? "вилка" : port.center === "гнездо" ? "розетка" : port.body;
  return [reverse ? "RP-SMA" : port.series || "Серия не указана", gender, port.center ? `(${port.center})` : ""].filter(Boolean).join(" ");
}

function applicationChip(state: InstrumentConcessionState | null): { text: string; tone: "success" | "warning" } | null {
  if (!state) return null;
  if (state.active?.current) return { text: `Допущен до ${ghz(state.active.fmax_ghz)} ГГц`, tone: "success" };
  if (state.measured) return { text: state.measured.range_line, tone: state.measured.applicable_ghz ? "success" : "warning" };
  if (state.unrecorded) return { text: "Замер не записан в карточку", tone: "warning" };
  return null;
}

/** «Переход» / «Переходник» в наименовании — переход без роли в карточке (как `rf_interfaces.is_adapter_name`). */
const ADAPTER_WORD = /(?<![\p{L}\p{N}_])переход(?:ник)?(?![\p{L}\p{N}_])/iu;

/** Карточка СИ для просмотра (владелец 04.12.2026: «пустота… дизайн карточки шакальный»): сведения сеткой, разъёмы,
 *  применение по замеру, замеры на ВАЦ с эталоном, справа этикетка, контроль и документы. Правка — окном «Изменить». */

export function InstrumentCard({ record, onRecord, source, canEditIdentity, canEdit, referenceFields, customColumns, revision,
  close, onChanged, onAccessory, onEdit, saved = null,
}: {
  record: ProductionInstrument;
  onRecord: (record: ProductionInstrument) => void;
  source: "production" | "references";
  canEditIdentity: boolean;
  canEdit: boolean;
  referenceFields: boolean;
  customColumns: string[];
  /** Растёт, когда закрылось окно правки: карточка перечитывает разъёмы, сочленения и применение. */
  revision: number;
  close: () => void;
  onChanged: () => Promise<void>;
  onAccessory: (parentId: string) => void;
  onEdit: () => void;
  /** «Запись сохранена» из окна правки — показывается в карточке, куда окно вернуло. */
  saved?: { text: string; at: number } | null;
}) {
  const production = source === "production";
  const actions = production && canEditIdentity;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [application, setApplication] = useState<InstrumentConcessionState | null>(null);
  const [rf, setRf] = useState<InstrumentRfDetails | null>(null);
  const [matings, setMatings] = useState<InstrumentMatingsSnapshot | null>(null);
  const [loading, setLoading] = useState(production);
  const [loadError, setLoadError] = useState("");
  const [reload, setReload] = useState(0);
  const [journal, setJournal] = useState(0);   // перечитать только журнал проверок ВАЦ
  const [labels, setLabels] = useState(false);
  const [stock, setStock] = useState(false);
  const [concession, setConcession] = useState(false);
  const [picking, setPicking] = useState(false);
  const [history, setHistory] = useState<History | null>(null);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState("");
  const [historyOpen, setHistoryOpen] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const uploadKind = useRef<InstrumentFileKind>("Паспорт");
  const category = instrumentCategory(record);
  const words = evidenceWords(category);
  const accessory = record.kind === "Принадлежность";
  const noVerification = accessory || record.kind === "Средство контроля" || category === "ВО";

  useEffect(() => { if (saved) { setNotice(saved.text); setError(""); } }, [saved]);
  useEffect(() => {
    if (!production) return;
    let active = true;
    setLoading(true); setLoadError("");
    void Promise.allSettled([instrumentConcessionApi.get(record.id), rfInterfacesApi.get(record.id), instrumentMatingsApi.get(record.id)])
      .then(([applied, ports, mated]) => {
        if (!active) return;
        setApplication(applied.status === "fulfilled" ? applied.value : null);
        setRf(ports.status === "fulfilled" ? ports.value.rf ?? null : null);
        setMatings(mated.status === "fulfilled" && Array.isArray(mated.value?.ends) ? mated.value : null);
        const failed = [applied, ports, mated].find((result) => result.status === "rejected");
        setLoadError(failed?.status === "rejected" ? failureText(failed.reason, "Не удалось загрузить сведения карточки") : "");
        setLoading(false);
      });
    return () => { active = false; };
  }, [production, record.id, revision, reload]);

  async function run(operation: () => Promise<void>) {
    if (busy) return;
    setBusy(true); setError(""); setNotice("");
    try { await operation(); }
    catch (reason) { setError(errorText(reason)); }
    finally { setBusy(false); }
  }
  async function refresh() {
    const fresh = (await productionApi.instruments()).instruments.find((item) => item.id === record.id);
    if (!fresh) throw new Error("Запись не найдена — обновите реестр");
    onRecord(fresh);
    setReload((value) => value + 1);
    await onChanged();
  }

  const menu: RowAction[] = actions ? [
    ...(!accessory ? [{ label: "Добавить принадлежность", run: () => onAccessory(record.id) },
      { label: "Принадлежность со склада", run: () => setStock(true) }] : []),
    ...(accessory && record.warehouse_writeoff_id && record.status === "Действует" ? [{ label: "Вернуть на склад", run: () => {
      if (!window.confirm("Вернуть принадлежность на склад и отметить «Не используется»?")) return;
      void run(async () => {
        const result = await productionApi.returnInstrumentToStock(record.id, record.version);
        onRecord(result.instrument); setNotice("Принадлежность возвращена на склад"); await onChanged();
      });
    } }] : []),
    ...(record.status !== "Не используется" ? [{ label: "Списать / не используется", danger: true, run: () => {
      if (!window.confirm("Списать прибор / отметить «Не используется»?")) return;
      void run(async () => {
        const result = await productionApi.updateInstrument(record.id, { version: record.version, status: "Не используется" });
        onRecord(result.instrument); setNotice("Прибор не используется"); await onChanged();
      });
    } }] : []),
  ] : [];

  const chip = applicationChip(application);
  const name = shownName(record.name, record.article);
  const shown = record.display_status ?? record.status;
  const fileUrl = (file: InstrumentFile) => (production ? productionApi : referencesApi).instrumentFileUrl(record.id, file.id);
  const missing = (label: string) => <><span className="tone-warn instrument-missing">{label}</span>
    {canEditIdentity && <> <button type="button" className="link-button instrument-fill" onClick={onEdit}>указать</button></>}</>;
  const facts: Array<{ label: string; value: ReactNode; wide?: boolean }> = [
    { label: "Инв. №", value: record.inventory_number },
    { label: "Категория", value: instrumentCategoryTitles[category] },
    { label: "Тип", value: record.instrument_type || "—" },
    { label: "Статус", value: <StatusChip status={shown} tone={dueTones[shown]} title={record.status}>{shown === "Поверка не подтверждена" ? words.pending : shown}</StatusChip> },
    ...(referenceFields ? [{ label: "Артикул", value: record.article?.trim() || missing("не указан") }] : []),
    { label: "Изготовитель", value: record.manufacturer.trim() || missing("не указан") },
    { label: "Зав. №", value: record.serial_number.trim() || missing("не указан") },
    { label: "ГРН", value: record.warehouse_grn || "—" },
    ...(record.doc_designation.trim() ? [{ label: "Обозначение для документов", value: record.doc_designation }] : []),
    ...(record.measurement_category?.trim() ? [{ label: "Категория измерений", value: record.measurement_category }] : []),
    ...(!noVerification && record.verified_at ? [{ label: category === "ИО" ? "Дата аттестации" : "Дата поверки", value: formatRecordedDay(record.verified_at) }] : []),
    ...(!noVerification && record.verification_due ? [{ label: words.due, value: formatRecordedDay(record.verification_due) }] : []),
    ...(!noVerification && record.verification_number ? [{ label: words.number, value: record.verification_number }] : []),
    ...(Number(record.quantity) !== 1 ? [{ label: "Количество, шт", value: formatNumber(record.quantity) }] : []),
    ...(record.vna_app ? [{ label: "Программа ВАЦ", value: record.vna_app }] : []),
    ...customColumns.filter((column) => record.custom_fields?.[column]?.trim()).map((column) => ({ label: column, value: record.custom_fields?.[column] ?? "" })),
    ...(record.notes?.trim() ? [{ label: "Примечание", value: record.notes, wide: true }] : []),
  ];

  const ports = rf?.interfaces ?? [];
  const showPorts = production && (ports.length > 0 || Boolean(matings?.has_connectors));
  const portsWarning = !rf || !ports.length ? "Разъёмы не указаны" : !rf.confirmed ? "Разъёмы не подтверждены"
    : ports.some((port) => !port.f_confirmed || port.impedance_ohm === null) ? "Рабочая полоса не подтверждена" : "";
  const resource = matings?.resource ?? rf?.mating_resource ?? null;

  const measured = application?.measured ?? null;
  // Лист контроля на ВАЦ — у перехода и тестового кабеля (или уже измеренной записи); у анализатора, штангенциркуля,
  // мультиметра PDF — карточка с поверкой (QUALITY-10, сервер: `instrument_passport_sheet.vna_controlled`).
  const vnaSheet = Boolean(measured) || (record.files ?? []).some(isMeasurement) || ["adapter", "test_cable"].includes(rf?.role ?? "")
    || ((!rf || rf.role === "unknown") && (ports.length === 2 || ADAPTER_WORD.test(record.name)));
  const reference = application?.reference ?? null;
  const measurementRows: MeasurementRow[] = (record.files ?? []).filter(isMeasurement)
    .sort((a, b) => b.uploaded_at.localeCompare(a.uploaded_at))
    .map((file) => ({ ...file, measurement: application?.measurements?.find((item) => item.file_id === file.id),
      reference: reference ? reference.file_id === file.id : Boolean(file.is_reference) }));
  const canDeleteMeasurement = actions && measurementRows.some((row) => row.deletable !== false);
  function removeFile(file: InstrumentFile) {
    if (window.confirm(`Удалить файл «${file.file_name}»?`)) void run(async () => {
      await productionApi.deleteInstrumentFile(record.id, file.id); setNotice("Файл удалён"); await refresh();
    });
  }
  function upload(kind: InstrumentFileKind) { uploadKind.current = kind; fileInput.current?.click(); }

  const documents = (record.files ?? []).filter((file) => !isMeasurement(file));
  const documentRow = (kind: InstrumentFileKind, title: string, empty: ReactNode, extra?: ReactNode) => {
    const files = documents.filter((file) => file.kind === kind);
    return <li key={kind}><span className="instrument-doc-title">{title}</span>
      <span className="instrument-doc-files">{extra}{files.map((file) => <span key={file.id} className="instrument-doc-file">
        <a href={fileUrl(file)} target="_blank" rel="noopener noreferrer" title={`${file.file_name} · ${formatDay(file.uploaded_at)} · ${file.uploaded_by_name}`}>{file.file_name}</a>
        {actions && file.deletable !== false && <button type="button" className="instrument-doc-remove" disabled={busy}
          aria-label={`Удалить файл ${file.file_name}`} onClick={() => removeFile(file)}>×</button>}
      </span>)}{!files.length && !extra && <span className="muted-text">{empty}</span>}</span>
      {actions && <button type="button" className="link-button instrument-doc-upload" disabled={busy} aria-label={`Загрузить: ${title}`}
        onClick={() => upload(kind)}>загрузить</button>}
    </li>;
  };
  const control = matings?.control ?? null;

  return <PageWindow label={`Средство измерений: ${record.name}`} size="table" close={close}>
    <div className="panel instrument-window instrument-card" aria-busy={busy || loading}>
      <header className="instrument-card-head">
        <div className="instrument-card-title">
          <h2>{record.inventory_number} · {name}<PreviousNumbers item={record} /></h2>
          <p className="muted-text">{[instrumentCategoryTitles[category], record.article?.trim() && `артикул ${record.article.trim()}`,
            record.serial_number.trim() && `зав. № ${record.serial_number.trim()}`].filter(Boolean).join(" · ")}</p>
        </div>
        {chip && <StatusChip tone={chip.tone} className="instrument-card-chip">{chip.text}</StatusChip>}
        <div className="header-actions">
          {production && <a className="primary small instrument-passport" href={productionApi.instrumentPassportUrl(record.id)}
            target="_blank" rel="noopener noreferrer">{vnaSheet ? "Паспорт (PDF)" : "Карточка (PDF)"}</a>}
          {production && <button type="button" className="secondary small" disabled={busy} onClick={() => setLabels(true)}>Печать этикетки</button>}
          {canEdit && <button type="button" className="secondary small" disabled={busy} onClick={onEdit}>Изменить</button>}
          {menu.length > 0 && <RowActionMenu label="Ещё действия" items={menu} disabled={busy} />}
          <button type="button" className="secondary small" onClick={close}>Закрыть</button>
        </div>
      </header>
      {error && <div className="error-banner" role="alert">{error}</div>}
      {notice && <div className="success-banner" role="status">{notice}</div>}
      {loadError && <div className="error-banner" role="alert">{loadError}
        <button type="button" className="secondary small" onClick={() => setReload((value) => value + 1)}>Повторить</button></div>}
      <div className="instrument-card-body">
        <div className="instrument-card-main">
          <section aria-label="Сведения"><h3>Сведения</h3>
            <dl className="instrument-facts">{facts.map((fact) => <div key={fact.label} className={fact.wide ? "wide" : undefined}>
              <dt>{fact.label}</dt><dd>{fact.value}</dd></div>)}</dl>
          </section>

          {showPorts && <section aria-label="Разъёмы">
            <div className="instrument-card-section-head"><h3>Разъёмы</h3>
              {portsWarning && <StatusChip tone="warning">{portsWarning}</StatusChip>}
              {portsWarning && canEditIdentity && <button type="button" className="link-button instrument-section-link" onClick={onEdit}>
                {ports.length ? "подтвердить" : "указать"}</button>}
            </div>
            {ports.length > 0 && <div className="instrument-ports">{ports.slice(0, 2).map((port, index) => {
              const side = index === 0 ? "A" : "B";
              const end = matings?.ends.find((item) => item.end === side);
              const used = end?.percent_used ?? (end && resource ? (end.total / resource) * 100 : 0);
              return <div className="instrument-port" key={side}>
                <strong className="instrument-port-title">Сторона {side} · {connectorName(port)}</strong>
                <span className={`instrument-port-count ${end ? matingTone(end.status) : ""}`}>
                  <span><b>{end ? formatNumber(end.total) : "—"}</b>{resource !== null && <> / {formatNumber(resource)}</>}</span><small>сочленений</small>
                </span>
                <span className="muted-text instrument-port-detail">{[port.impedance_ohm === null ? "Ом не указаны" : `${formatNumber(port.impedance_ohm)} Ом`,
                  port.f_max_ghz === null ? "частота не указана" : `до ${ghz(port.f_max_ghz)} ГГц`].join(" · ")}</span>
                <span className="instrument-port-bar" aria-hidden="true"><i style={{ width: `${Math.min(100, Math.max(used, end?.total ? 1 : 0))}%` }} /></span>
              </div>;
            })}</div>}
            {application?.orientation && <p className="muted-text instrument-orientation">{application.orientation}
              {application.orientation_mark && <span className="tone-warn"> · стороны одинаковые — отметьте сторону 1 точкой маркера</span>}</p>}
          </section>}

          {production && application && (measured || application.unrecorded || application.active) && <section aria-label="Применение">
            <div className="instrument-card-section-head">
              <h3>{measured ? `Применение по замеру ${formatDay(measured.measured_on)}` : "Применение"}</h3>
              {measured?.norm && <span className="muted-text instrument-norm">норма: {measured.norm}</span>}
              {(application.can_grant || application.active) && measured && <button type="button" className="link-button instrument-section-link"
                onClick={() => setConcession(true)}>{application.active ? "Допуск с отклонением…" : "Допустить с отклонением…"}</button>}
            </div>
            {measured?.bands?.length ? <div className="instrument-bands-wrap"><table className="instrument-bands">
              <thead><tr><th scope="row">Частота до, ГГц</th>{measured.bands.map((band) => <th key={band.stop_ghz} scope="col">{ghz(band.stop_ghz)}</th>)}</tr></thead>
              <tbody>
                <tr><th scope="row"><b>КСВН ≤</b> (на этикетке)</th>{measured.bands.map((band) => <td key={band.stop_ghz}>{limit(band.vswr)}</td>)}</tr>
                {measured.bands.some((band) => band.norm_vswr !== null) && <tr className="instrument-bands-norm"><th scope="row">норма КСВН</th>
                  {measured.bands.map((band) => <td key={band.stop_ghz}>{band.norm_vswr === null ? "" : formatNumber(band.norm_vswr, { digits: 2, minDigits: 2 })}</td>)}</tr>}
                <tr><th scope="row"><b>Потери, дБ ≤</b></th>{measured.bands.map((band) => <td key={band.stop_ghz}>{limit(band.loss_db)}</td>)}</tr>
              </tbody></table></div>
              : measured && <p>{measured.range_line}</p>}
            {!measured && application.unrecorded && <p>Замер {formatDay(application.unrecorded.measured_on)}: {application.unrecorded.range_line}
              <span className="tone-warn"> — не записан в карточку</span></p>}
            {application.active && <p className={application.active.current ? "tone-ok" : "tone-warn"}>{application.active.line}
              <span className="muted-text"> · {application.active.granted_by}, {formatDateTime(application.active.granted_at)}</span>
              {!application.active.current && " — не действует: в карточке новый замер"}</p>}
          </section>}

          {production && measurementRows.length > 0 && <section aria-label="Замеры на ВАЦ">
            <div className="instrument-card-section-head"><h3>Замеры на ВАЦ</h3>
              <span className="muted-text">{reference?.auto === false ? "эталон отмечен в карточке" : "эталон — последний годный замер, выбирается сам"}</span>
            </div>
            <div className="instrument-bands-wrap"><table className="instrument-measurements" aria-label="Замеры на ВАЦ">
              <thead><tr><th scope="col">Дата</th><th scope="col">Эталон</th><th scope="col">ВАЦ</th><th scope="col" className="num">КСВН наиб.</th>
                <th scope="col" className="num">МГц</th><th scope="col">Итог</th><th scope="col">Оператор</th><th scope="col">Файл</th>
                {canDeleteMeasurement && <th scope="col"><span className="visually-hidden-text">Удаление</span></th>}</tr></thead>
              <tbody>{measurementRows.map((row) => {
                const verdict = row.measurement?.verdict ? verdictWords[row.measurement.verdict] : null;
                return <tr key={row.id} className={row.reference ? "instrument-reference-row" : undefined}>
                  <td>{formatDateTime(row.uploaded_at)}</td>
                  <td>{row.reference && <span className="instrument-reference-tag">эталон</span>}</td>
                  <td>{row.measurement?.vna ?? ""}</td>
                  <td className="num">{row.measurement?.worst_vswr == null ? "" : formatNumber(row.measurement.worst_vswr, { digits: 3, minDigits: 3 })}</td>
                  <td className="num">{row.measurement?.worst_mhz == null ? "" : formatNumber(row.measurement.worst_mhz, { digits: 0 })}</td>
                  <td>{verdict && <span className={verdict[1]}>{verdict[0]}</span>}</td>
                  <td>{row.uploaded_by_name}</td>
                  <td className="instrument-measurement-file"><a href={fileUrl(row)} target="_blank" rel="noopener noreferrer" title={row.file_name}
                    aria-label={`Открыть файл ${row.file_name}`}>{fileExtension(row.file_name)}</a></td>
                  {canDeleteMeasurement && <td>{row.deletable !== false && <button type="button" className="secondary small" disabled={busy}
                    aria-label={`Удалить файл ${row.file_name}`} onClick={() => removeFile(row)}>Удалить</button>}</td>}
                </tr>;
              })}</tbody></table></div>
            {((measured && measured.connections > 1) || (actions && measurementRows.length > 1)) && <p className="instrument-measurements-foot muted-text">
              {measured && measured.connections > 1 && <span>{formatNumber(measured.connections)} подключения одного замера
                {measured.vswr_spread != null && ` · разброс КСВН ${formatNumber(measured.vswr_spread, { digits: 3, minDigits: 3 })}`}</span>}
              {actions && measurementRows.length > 1 && <button type="button" className="link-button instrument-section-link" disabled={busy}
                onClick={() => setPicking(true)}>Сделать эталоном другой замер</button>}
            </p>}
          </section>}

          {production && record.vna_app === "S2VNA" && <InstrumentVnaControl instrumentId={record.id} refreshKey={revision + reload}
            onApproved={() => setJournal((value) => value + 1)} />}
          {production && <InstrumentVnaChecks instrumentId={record.id} refreshKey={revision + reload + journal} />}

          {referenceFields && <section className="instrument-history" aria-label="История изменений">
            <button type="button" className="instrument-history-toggle" aria-expanded={historyOpen} onClick={() => {
              setHistoryOpen((value) => !value);
              if (history || historyLoading) return;
              setHistoryLoading(true); setHistoryError("");
              void referencesApi.instrumentHistory(record.id).then(setHistory)
                .catch((reason) => setHistoryError(failureText(reason, "Не удалось загрузить историю")))
                .finally(() => setHistoryLoading(false));
            }}><span aria-hidden="true">{historyOpen ? "▾" : "▸"}</span> История изменений{history ? ` · ${formatNumber(history.events.length)}` : ""}</button>
            {historyOpen && <>
              {historyLoading && <p className="empty">Загрузка…</p>}
              {historyError && <p className="error-banner" role="alert">{historyError}</p>}
              {history && <div aria-live="polite">{history.events.length ? history.events.map((event) => <p key={event.id}>
                <span className="tnum">{formatMoment(event.occurred_at)}</span> · {event.actor_name || "Сотрудник"} · Изменение записи
              </p>) : <p className="muted-text">Изменений нет</p>}</div>}
            </>}
          </section>}
        </div>

        <aside className="instrument-card-side" aria-label="Этикетка, контроль и документы">
          {production && <div><h3>Этикетка</h3>
            <img className="instrument-label-preview" src={productionApi.instrumentLabelUrl(record.id, `${record.version}-${revision}-${reload}`)}
              alt={`Этикетка ${record.inventory_number}`} />
          </div>}
          {control && <div className={`instrument-next-control${control.overdue ? " tone-danger" : ""}`}>
            <span className="muted-text">Следующий контроль</span>
            <b>{control.overdue ? "Контроль просрочен" : control.due_on ? `до ${formatDay(control.due_on)}` : "—"}</b>
            {control.matings_left !== null && <span className="muted-text">или через {formatNumber(control.matings_left)} сочленений — что раньше</span>}
          </div>}
          <div><h3>Документы</h3>
            {!production && <p className="muted-text">Документы СИ загружает контролёр ОТК.</p>}
            <ul className="instrument-docs">
              {documentRow("Паспорт", "Паспорт", "нет", production ? <a className="instrument-doc-file" href={productionApi.instrumentPassportUrl(record.id)}
                target="_blank" rel="noopener noreferrer">PDF</a> : undefined)}
              {documentRow("Свидетельство о поверке", category === "ИО" ? "Аттестат" : "Свидетельство о поверке",
                noVerification ? `не требуется (${category})` : "нет")}
              {documentRow("Руководство", "Руководство изготовителя", "нет")}
              {(documents.some((file) => file.kind === "Прочее") || actions) && documentRow("Прочее", "Прочее", "нет")}
            </ul>
            <input ref={fileInput} type="file" hidden aria-label="Загрузить файл" disabled={busy} onChange={(event) => {
              const file = event.target.files?.[0]; event.target.value = "";
              if (file) void run(async () => {
                await productionApi.uploadInstrumentFile(record.id, { kind: uploadKind.current, file_name: file.name, content_base64: await fileBase64(file) });
                setNotice("Файл загружен"); await refresh();
              });
            }} />
          </div>
        </aside>
      </div>
    </div>
    {labels && <InstrumentLabelPrint instruments={[record]} close={() => setLabels(false)} />}
    {stock && <InstrumentStockWindow parent={record} close={() => setStock(false)} onChanged={onChanged} />}
    {concession && <PageWindow label="Допуск с отклонением" size="m" close={() => { setConcession(false); setReload((value) => value + 1); }}>
      <div className="panel instrument-window"><header className="page-head"><h2>Допуск с отклонением · {record.inventory_number}</h2>
        <button type="button" className="secondary small" onClick={() => { setConcession(false); setReload((value) => value + 1); }}>Закрыть</button></header>
        <InstrumentConcession instrumentId={record.id} refreshKey={reload} />
      </div>
    </PageWindow>}
    {picking && <ReferencePicker rows={measurementRows} busy={busy} close={() => setPicking(false)} choose={(row) => void run(async () => {
      await productionApi.setInstrumentReferenceCurve(record.id, row.id);
      setPicking(false); setNotice("Эталон назначен"); await refresh();
    })} />}
  </PageWindow>;
}

/** «Замер ВАЦ …, СИ.057.s2p» → «.s2p»: имя полностью — в подсказке, в строке хватает типа файла. */
function fileExtension(name: string): string {
  const dot = name.lastIndexOf(".");
  return dot >= 0 ? name.slice(dot) : name;
}

function ReferencePicker({ rows, busy, close, choose }: {
  rows: MeasurementRow[]; busy: boolean; close: () => void; choose: (row: MeasurementRow) => void;
}) {
  const [picked, setPicked] = useState(() => rows.find((row) => row.reference)?.id ?? rows[0]?.id ?? "");
  const current = rows.find((row) => row.reference);
  const row = rows.find((item) => item.id === picked);
  return <PageWindow label="Эталон — другой замер" size="m" close={() => { if (!busy) close(); }}>
    <form className="panel instrument-window" onSubmit={(event) => { event.preventDefault(); if (row && row.id !== current?.id) choose(row); }}>
      <header className="page-head"><h2>Сделать эталоном другой замер</h2></header>
      <p className="muted-text">Выбранный замер остаётся эталоном до следующего записанного годного замера.</p>
      <fieldset className="instrument-fields instrument-reference-pick" disabled={busy} aria-label="Замер">
        {rows.map((item) => <label key={item.id}><input type="radio" name="reference" value={item.id} checked={picked === item.id}
          onChange={() => setPicked(item.id)} />
          <span className="tnum">{formatDateTime(item.uploaded_at)}</span>
          <span>{item.measurement?.verdict ? verdictWords[item.measurement.verdict][0] : ""}</span>
          <span className="instrument-reference-name" title={item.file_name}>{item.file_name}</span>
          {item.reference && <span className="instrument-reference-tag">эталон</span>}
        </label>)}
      </fieldset>
      <div className="form-actions">
        <button type="submit" className="primary small" disabled={busy || !row || row.id === current?.id}>Сделать эталоном</button>
        <button type="button" className="secondary small" disabled={busy} onClick={close}>Отмена</button>
      </div>
    </form>
  </PageWindow>;
}
