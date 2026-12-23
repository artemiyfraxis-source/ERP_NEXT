import { useEffect, useRef, useState } from "react";
import { failureText, vnaChecksApi, type VnaCheckDue, type VnaCheckRecord, type VnaChecksSnapshot } from "./api";
import { DataTable, type DataColumn } from "./DataTable";
import { formatDateTime, formatDay, formatNumber, toleranceShare } from "./format";
import { viewerDay } from "./serverTime";
import { useConfirmReason } from "./useConfirm";

const dueTone = (due: VnaCheckDue) => due.status === "ok" ? "tone-ok" : due.status === "failed" ? "tone-danger" : "tone-warn";
const localDay = (value: string | null) => value ? formatDay(viewerDay(value)) : "";
const num = (value: number | null, digits: number) => value === null ? "" : formatNumber(value, { digits, minDigits: digits });
const shareOf = (row: VnaCheckRecord) => row.kit_ratio === null ? "" : toleranceShare(row.kit_ratio);
const confidenceText = (row: VnaCheckRecord) => row.confidence_passed === null ? "" : row.confidence_passed ? "Годен" : "Не годен";
const kindShort: Record<VnaCheckRecord["kind"], string> = {
  session: "Калибровка АКМ", flex: "Изгиб тракта", control_standard: "Контрольная мера", kit_standards: "Меры 6650F27",
};

/** Меньше сервер не примет (`ANNULMENT_REASON_MIN`, `REASON_MAX`). */
const REASON = { label: "Причина", min: 10, max: 500, placeholder: "например: предел перемычки не учитывал её потерь…" };

/** «Аннулирована: кто, когда — почему»: проверка остаётся непройденной, но замеры больше не держит. */
const annulmentText = ({ annulment }: VnaCheckRecord) =>
  annulment ? `Аннулирована: ${annulment.by}, ${formatDateTime(annulment.at)} — ${annulment.reason}` : "";

/** Чем именно проверка не пройдена — перед решением о ней. */
const failedBy = (row: VnaCheckRecord) => row.kind === "kit_standards" ? `худшая доля допуска ${shareOf(row)}`
  : `КСВН ${num(row.vswr_dev, 4)} при U ${num(row.vswr_limit, 4)}, S21 ${num(row.s21_dev_db, 3)} дБ при U ${num(row.s21_limit_db, 2)} дБ`;

const columns: DataColumn<VnaCheckRecord>[] = [
  { key: "performed_at", title: "Дата", value: (row) => row.performed_at, render: (row) => formatDateTime(row.performed_at), width: 140 },
  { key: "kind", title: "Проверка", value: (row) => kindShort[row.kind], filter: true, width: 230 },
  { key: "passed", title: "Итог", value: (row) => row.passed ? "Годен" : "Не годен", filter: true, width: 90,
    render: (row) => <span className={row.passed ? "tone-ok" : row.annulment ? "muted-text" : "tone-danger"}>{row.passed ? "Годен" : "Не годен"}</span> },
  { key: "confidence", title: "Довер. тест", value: (row) => confidenceText(row), render: (row) => confidenceText(row), width: 96 },
  { key: "confidence_tx", title: "Тест: передача, дБ", value: (row) => row.confidence_tx_dev_db, numeric: true, width: 112, render: (row) => num(row.confidence_tx_dev_db, 3) },
  { key: "confidence_rx", title: "Тест: отражение, дБ", value: (row) => row.confidence_rx_dev_db, numeric: true, width: 118, render: (row) => num(row.confidence_rx_dev_db, 3) },
  { key: "load_p1", title: "LOAD порт 1, КСВН", value: (row) => row.load_p1_vswr, numeric: true, width: 112, render: (row) => num(row.load_p1_vswr, 3) },
  { key: "load_p2", title: "LOAD порт 2, КСВН", value: (row) => row.load_p2_vswr, numeric: true, width: 112, render: (row) => num(row.load_p2_vswr, 3) },
  { key: "standard", title: "Мера", value: (row) => row.standard_inventory ?? "", render: (row) => row.standard_inventory ?? "", width: 84 },
  { key: "vswr_dev", title: "Откл. КСВН", value: (row) => row.vswr_dev, numeric: true, width: 92, render: (row) => num(row.vswr_dev, 4) },
  { key: "vswr_limit", title: "U КСВН", value: (row) => row.vswr_limit, numeric: true, width: 80, render: (row) => num(row.vswr_limit, 4) },
  { key: "s21_dev", title: "Откл. S21, дБ", value: (row) => row.s21_dev_db, numeric: true, width: 96, render: (row) => num(row.s21_dev_db, 3) },
  { key: "kit_ratio", title: "Доля допуска", value: (row) => row.kit_ratio, numeric: true, width: 96, render: shareOf },
  { key: "vna_t", title: "Т ВАЦ, °C", value: (row) => row.vna_temperature_c, numeric: true, width: 80, render: (row) => num(row.vna_temperature_c, 1), hidden: true },
  { key: "acm_t", title: "Т АКМ, °C", value: (row) => row.acm_temperature_c, numeric: true, width: 80, render: (row) => num(row.acm_temperature_c, 1), hidden: true },
  { key: "acm", title: "АКМ, зав. №", value: (row) => row.acm_serial, width: 100, hidden: true },
  { key: "profile", title: "Профиль", value: (row) => row.profile, width: 220, hidden: true },
  { key: "reference", title: "Эталонная кривая", value: (row) => row.reference, width: 220, hidden: true },
  { key: "operator", title: "Оператор", value: (row) => row.operator, width: 110 },
  { key: "actor", title: "Записал", value: (row) => row.actor, width: 130, hidden: true },
  { key: "note", title: "Примечание", value: (row) => row.note, grow: true, minWidth: 160, wrap: true },
];

/** «Журнал проверок ВАЦ» в карточке прибора (СТО ФРАК-002-2026, разд. 14, форма В.1). Строки пишут рабочее место ВАЦ и программа
 *  замера; непройденную, которая держит замеры, аннулирует суперадминистратор — причиной, а строка остаётся как была. */
export function InstrumentVnaChecks({ instrumentId, refreshKey }: { instrumentId: string; refreshKey: number }) {
  const [snapshot, setSnapshot] = useState<VnaChecksSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [askReason, reasonWindow] = useConfirmReason();
  const drafts = useRef(new Map<string, string>());   // набранное, пока сервер не принял
  const shownFor = useRef(instrumentId);
  shownFor.current = instrumentId;

  useEffect(() => {
    let active = true;
    setLoading(true); setError(""); setNotice("");
    vnaChecksApi.get(instrumentId).then((result) => {
      if (!Array.isArray(result?.due) || !Array.isArray(result?.records)) throw new Error("Журнал проверок ВАЦ не получен");
      if (active) setSnapshot(result);
    }).catch((reason) => { if (active) setError(failureText(reason, "Не удалось загрузить журнал проверок ВАЦ")); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [instrumentId, refreshKey, attempt]);

  async function annul(row: VnaCheckRecord) {
    const reason = await askReason({
      title: "Аннулировать результат проверки?",
      text: <div className="instrument-vna-facts">
        <p>{row.kind_label}, {formatDateTime(row.performed_at)}: не годен, {failedBy(row)}.</p>
        {row.note && <p className="muted-text">{row.note}</p>}
        <p>{row.annul?.lifts ? "Замеры этим ВАЦ снова будут разрешены. Проверку проведите заново: аннулирование её не заменяет."
          : "Замеры останутся остановлены: есть ещё одна непройденная проверка."} Строка останется в журнале непройденной, с вашим именем и
          причиной. Отменить аннулирование нельзя.</p>
      </div>,
      action: "Аннулировать", danger: true, reason: { ...REASON, initial: drafts.current.get(row.id) },
    });
    if (reason === null) return;
    drafts.current.set(row.id, reason);
    setBusy(true); setError(""); setNotice("");
    try {
      const result = await vnaChecksApi.annul(instrumentId, row.id, reason);
      drafts.current.delete(row.id);
      if (shownFor.current !== instrumentId) return;
      setSnapshot(result);
      setNotice(result.due.some((due) => due.status === "failed") ? "Проверка аннулирована. Замеры остановлены: есть ещё одна непройденная."
        : "Проверка аннулирована, замеры этим ВАЦ снова разрешены.");
    } catch (failure) {
      if (shownFor.current === instrumentId) setError(failureText(failure, "Проверка не аннулирована"));
    } finally { setBusy(false); }
  }

  if (snapshot && !snapshot.applicable && !loading && !error) return null;
  const decisions: DataColumn<VnaCheckRecord> = { key: "annulment", title: "Аннулирование", value: annulmentText, wrap: true, maxWidth: 300,
    render: (row) => row.annulment ? annulmentText(row) : row.annul ? <span className="instrument-vna-annul">
      <button type="button" className="secondary small" disabled={busy || !row.annul.allowed} onClick={() => void annul(row)}>Аннулировать…</button>
      {row.annul.refusal && <span className="muted-text">{row.annul.refusal}</span>}
    </span> : null };
  // Колонка — рядом с итогом и только там, где есть что в ней показать: у большинства ВАЦ её не будет никогда.
  const shownColumns = snapshot?.records.some((row) => row.annulment || row.annul)
    ? columns.flatMap((column) => column.key === "passed" ? [column, decisions] : [column]) : columns;
  return <section className="instrument-vna-checks" aria-label="Журнал проверок ВАЦ" aria-busy={loading}>
    <h3>Журнал проверок ВАЦ</h3>
    {loading && <p className="empty">Загрузка журнала проверок…</p>}
    {error && <div className="error-banner" role="alert">{error}</div>}
    {error && !loading && <button type="button" className="secondary small" onClick={() => setAttempt((value) => value + 1)}>Обновить журнал</button>}
    {notice && <div className="success-banner" role="status">{notice}</div>}
    {reasonWindow}
    {snapshot && !loading && <>
      <div className="instrument-vna-due">
        {snapshot.due.map((due) => <div className="instrument-vna-due-item" key={due.kind}>
          <strong>{due.label}</strong>
          <span className={dueTone(due)}>{due.status === "ok" ? `В срок, до ${localDay(due.due_at)}` : due.status_label}</span>
          {due.last_at && <span className="muted-text">{due.annulled ? "Действует: " : "Последняя: "}{formatDateTime(due.last_at)}{due.annulled && ", последняя аннулирована"}</span>}
        </div>)}
      </div>
      <DataTable label="Записи журнала проверок ВАЦ" rows={snapshot.records} columns={shownColumns} rowKey={(row) => row.id} pageSize={50}
        storageKey="instrument-vna-checks"
        emptyText="Проверок ещё нет — выполните калибровку и проверки в программе замера (пункты 2, 3, 11–13)." />
    </>}
  </section>;
}
