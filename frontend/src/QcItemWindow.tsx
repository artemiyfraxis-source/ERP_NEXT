import { useEffect, useState } from "react";
import { ApiError, productionApi, type ProductionInstrument, type VswrTaskOverview } from "./api";
import { formatDay, formatMoment, formatNumber } from "./format";
import { PageWindow } from "./PageWindow";
import { QcRejectWindow } from "./QcRejectWindow";
import { qualityApi, type QcItemCard, type QcItemCheck, type QcVswr } from "./qualityApi";
import { VswrUploadWindow } from "./VswrSection";

const num = (value: number | null | undefined, digits = 2) => (value == null ? "" : formatNumber(value, { digits }));
const NEEDS_INSTRUMENT = new Set(["dimensions", "continuity", "insulation"]);

/** «1,27 при 11 820 МГц · годно» — строка КСВН карточки изделия. */
export function vswrLine(vswr: QcVswr): string {
  return `${num(vswr.max_vswr)} при ${num(vswr.max_vswr_mhz, 0)} МГц · ${vswr.verdict_name.toLocaleLowerCase("ru")}`;
}

/** Почему «Годен» нельзя — как на сервере: обязательная строка не «годно», КСВН не померен / не годен / на границе. */
export function acceptProblems(card: Pick<QcItemCard, "checks" | "vswr">): string[] {
  const problems: string[] = [];
  for (const check of card.checks) {
    if (!check.required || check.kind === "passport") continue;
    if (check.kind === "vswr") {
      if (!card.vswr) problems.push("КСВН не померен");
      else if (card.vswr.verdict === "border") problems.push("КСВН на границе допуска — нужен повтор");
      else if (card.vswr.verdict !== "pass") problems.push("КСВН не годен");
    } else if (check.result !== "ok") problems.push(`«${check.title}» — ${check.result === "fail" ? "не годно" : "не проверено"}`);
  }
  return problems;
}

function ResultText({ check }: { check: QcItemCheck }) {
  if (!check.result) return null;
  return <small className={check.result === "ok" ? "tone-ok" : "tone-danger"}>
    {check.result === "ok" ? "годно" : "не годно"}{check.value ? ` · ${check.value}` : ""} · {check.checked_by} {formatMoment(check.checked_at)}
  </small>;
}

/** Карточка изделия ОТК (план ОТК v2 §2.2): чек-лист из ЭТК, замер КСВН на ВАЦ, решение «Годен» / доработка / брак. */
export function QcItemWindow({ serialId, canQuality, instruments, close, onChanged }: {
  serialId: string;
  canQuality: boolean;
  instruments: ProductionInstrument[];
  close: () => void;
  onChanged: () => Promise<void> | void;
}) {
  const [card, setCard] = useState<QcItemCard | null>(null);
  const [loadError, setLoadError] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [picked, setPicked] = useState<Record<number, string>>({});
  const [values, setValues] = useState<Record<number, string>>({});
  const [returning, setReturning] = useState(false);
  const [reason, setReason] = useState("");
  const [rejecting, setRejecting] = useState(false);
  const [upload, setUpload] = useState<VswrTaskOverview | null>(null);

  async function load() {
    try {
      setCard(await qualityApi.item(serialId));
      setLoadError("");
    } catch (reasonError) {
      setLoadError(reasonError instanceof Error ? reasonError.message : "Карточка изделия не загрузилась");
    }
  }
  useEffect(() => { void load(); }, [serialId]);

  async function write(operation: () => Promise<unknown>, after?: () => void) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await operation();
      after?.();
      await load();
      await onChanged();
    } catch (reasonError) {
      if (reasonError instanceof ApiError && reasonError.status === 409) await load();
      setError(reasonError instanceof Error ? reasonError.message : "Не записано");
    } finally {
      setBusy(false);
    }
  }

  const item = card?.item;
  const number = item ? (item.factory_number || item.serial_number) : "";
  const editable = Boolean(canQuality && item?.can_check);
  const instrumentOf = (check: QcItemCheck) => picked[check.position] ?? check.instrument_id ?? check.suggested_instrument_id ?? "";
  const record = (check: QcItemCheck, result: "ok" | "fail" | null, value?: string) => {
    if (!card) return;
    const instrument = NEEDS_INSTRUMENT.has(check.kind) ? instrumentOf(check) || null : null;
    void write(() => qualityApi.check(serialId, check.position, {
      version: card.item.version, result, value: value ?? values[check.position] ?? check.value, instrument_id: instrument,
    }));
  };
  const problems = card ? acceptProblems(card) : [];

  async function openUpload() {
    if (!card) return;
    setError("");
    try { setUpload(await productionApi.vswrTask(card.item.task.id)); }
    catch (reasonError) { setError(reasonError instanceof Error ? reasonError.message : "Задание на замер не загрузилось"); }
  }

  const vswrPrefill = card?.vswr && card.vswr.verdict === "fail" ? {
    code: "4.8.16",
    description: `КСВН ${num(card.vswr.max_vswr)} при ${num(card.vswr.max_vswr_mhz, 0)} МГц > ${num(card.vswr.norm_vswr_max) || "нормы"}`,
  } : undefined;
  const uploadRow = upload?.serials.find((row) => row.serial_id === serialId);

  return <PageWindow label={`ОТК · ${number || "изделие"}`} width={1120} close={close}>
    <div className="panel qc-item">
      {!card && !loadError && <div className="empty">Загрузка карточки изделия…</div>}
      {loadError && <div className="error-banner" role="alert">{loadError}</div>}
      {card && item && <>
        <div className="manual-stock-head qc-item-head">
          <h2>ОТК · <span className="tabular">{number}</span></h2>
          <span className={`qc-item-state state-${item.state}`}>{item.state_name} · попытка {item.attempt}</span>
          <button type="button" className="secondary small" aria-label="Закрыть" onClick={close}>×</button>
        </div>
        <p className="qc-item-sub">{[item.task.project, item.task.item.split(".").pop(), item.task.name,
          card.item.etk.revision != null ? `ЭТК ред. ${card.item.etk.revision}` : "", `задание ${item.task.number}`,
          item.handed_at ? `сдано ${formatMoment(item.handed_at)}` : ""].filter(Boolean).join(" · ")}</p>
        {error && <div className="error-banner" role="alert">{error}</div>}
        {item.blocked && <p className="warning-inline" role="status">{item.blocked}</p>}
        <div className="table-wrap"><table className="grid qc-item-checks" aria-label="Чек-лист ОТК изделия">
          <thead><tr><th scope="col" className="num">№</th><th scope="col">Проверка</th><th scope="col">Критерий</th>
            <th scope="col">Основание</th><th scope="col">Чем</th><th scope="col">Результат</th></tr></thead>
          <tbody>{card.checks.map((check) => <tr key={check.position} className={check.required ? undefined : "qc-optional"}>
            <td className="num">{check.position}</td>
            <th scope="row">{check.title}{!check.required && check.kind !== "passport" && <small className="muted"> · не требуется</small>}</th>
            <td>{check.criterion}</td>
            <td><small>{check.source || "—"}</small></td>
            <td>{NEEDS_INSTRUMENT.has(check.kind) ? <select aria-label={`СИ для «${check.title}»`} value={instrumentOf(check)} disabled={!editable || busy}
              onChange={(event) => setPicked((current) => ({ ...current, [check.position]: event.target.value }))}>
              <option value="">{card.instruments.length ? "— выберите СИ —" : "нет действующих СИ"}</option>
              {card.instruments.map((entry) => <option key={entry.id} value={entry.id}>{entry.inventory_number} {entry.name} · до {formatDay(entry.verification_due)}</option>)}
            </select> : check.kind === "vswr" && card.vswr ? <small>{card.vswr.instrument}</small> : <small>{check.tools || "—"}</small>}
              {NEEDS_INSTRUMENT.has(check.kind) && !instrumentOf(check) && <small className="tone-warn"> нужно действующее СИ</small>}</td>
            <td className="qc-result">
              {check.kind === "vswr" ? (check.required ? <>
                {card.vswr ? <span className={card.vswr.verdict === "pass" ? "tone-ok" : card.vswr.verdict === "fail" ? "tone-danger" : "tone-warn"}>
                  {vswrLine(card.vswr)} · {formatMoment(card.vswr.measured_at)}</span> : check.result ? <ResultText check={check} /> : <span className="muted">не померен</span>}
                {editable && <span className="qc-result-actions">
                  <a className="secondary small button-link" href={card.machine.link}>Замерить на ВАЦ</a>
                  <button type="button" className="link-button" disabled={busy} onClick={() => void openUpload()}>Загрузить файл замера</button>
                </span>}
              </> : <span className="muted">не требуется</span>)
                : check.kind === "passport" ? <span className="muted">выпустится при «Годен»</span>
                  : <>
                    {editable && <span className="qc-result-actions">
                      {check.kind === "marking" && <input aria-label={`Скан этикетки ${number}`} placeholder="Скан этикетки" autoComplete="off" disabled={busy}
                        value={values[check.position] ?? ""} onChange={(event) => setValues((current) => ({ ...current, [check.position]: event.target.value }))}
                        onKeyDown={(event) => { if (event.key === "Enter" && (values[check.position] ?? "").trim()) { event.preventDefault(); record(check, null, values[check.position]); } }} />}
                      {check.kind === "dimensions" && <input aria-label={`Замер «${check.title}»`} placeholder="мм" inputMode="decimal" className="qc-value" disabled={busy}
                        value={values[check.position] ?? check.value} onChange={(event) => setValues((current) => ({ ...current, [check.position]: event.target.value }))} />}
                      <button type="button" className={`secondary small${check.result === "ok" ? " on" : ""}`} aria-pressed={check.result === "ok"} disabled={busy}
                        aria-label={`Годно: ${check.title}`} onClick={() => record(check, "ok")}>Годно</button>
                      <button type="button" className={`secondary small${check.result === "fail" ? " on-danger" : ""}`} aria-pressed={check.result === "fail"} disabled={busy}
                        aria-label={`Не годно: ${check.title}`} onClick={() => record(check, "fail")}>Не годно</button>
                    </span>}
                    <ResultText check={check} />
                    {!editable && !check.result && <span className="muted">—</span>}
                  </>}
            </td>
          </tr>)}</tbody>
        </table></div>
        {card.measurements.length > 0 && <details className="qc-history">
          <summary>Замеры изделия: {card.measurements.length}</summary>
          <table className="grid" aria-label="Замеры КСВН изделия"><thead><tr><th scope="col">Дата</th><th scope="col">СИ</th>
            <th scope="col" className="num">Макс. КСВН</th><th scope="col" className="num">Частота, МГц</th><th scope="col">Вердикт</th><th scope="col">Контролёр</th></tr></thead>
          <tbody>{card.measurements.map((entry) => <tr key={entry.id}><td>{formatMoment(entry.measured_at)}</td><td>{entry.instrument || "—"}</td>
            <td className="num">{num(entry.max_vswr)}</td><td className="num">{num(entry.max_vswr_mhz, 0)}</td><td>{entry.verdict_name}</td><td>{entry.inspector}</td></tr>)}</tbody></table>
        </details>}
        {card.attempts.length > 1 && <details className="qc-history">
          <summary>Попытки ОТК: {card.attempts.length}</summary>
          <ul>{card.attempts.map((entry) => <li key={entry.attempt}>Попытка {entry.attempt}: {entry.state_name}
            {entry.decided_at ? ` · ${formatMoment(entry.decided_at)} · ${entry.inspector}` : ""}{entry.reason ? ` · ${entry.reason}` : ""}
            {entry.defect_number ? ` · ${entry.defect_number} ${entry.defect_character}` : ""}{entry.disposition ? ` · решение: ${entry.disposition}` : ""}</li>)}</ul>
        </details>}
        {returning ? <form className="qc-return-form" onSubmit={(event) => { event.preventDefault();
          if (reason.trim()) void write(() => qualityApi.decide(serialId, { version: card.item.version, decision: "rework", reason: reason.trim() }), () => { setReturning(false); setReason(""); }); }}>
          <label>Что доработать<textarea name="reason" aria-label={`Причина доработки ${number}`} disabled={busy} value={reason} onChange={(event) => setReason(event.target.value)} /></label>
          <div className="form-actions">
            <button type="button" className="secondary small" disabled={busy} onClick={() => setReturning(false)}>Назад к проверке</button>
            <button type="submit" className="primary small" disabled={busy || !reason.trim()}>Вернуть на доработку</button>
          </div>
        </form> : <>
          {editable && problems.length > 0 && <small className="muted qc-problems" role="status">«Годен» — когда: {problems.join("; ")}.</small>}
          <div className="form-actions">
            {editable && <button type="button" className="secondary small" disabled={busy} onClick={() => setReturning(true)}>Вернуть на доработку…</button>}
            {editable && <button type="button" className="secondary small danger-text" disabled={busy} onClick={() => setRejecting(true)}>Брак…</button>}
            <button type="button" className="secondary small" disabled={busy} onClick={close}>Закрыть</button>
            {editable && <button type="button" className="primary small" disabled={busy || problems.length > 0}
              onClick={() => void write(() => qualityApi.decide(serialId, { version: card.item.version, decision: "accept" }))}>Годен</button>}
          </div>
        </>}
      </>}
    </div>
    {rejecting && card && <QcRejectWindow number={number} defects={card.defects} sto={card.sto} prefill={vswrPrefill} busy={busy} error={error}
      close={() => { if (!busy) setRejecting(false); }}
      submit={(character, description) => void write(() => qualityApi.decide(serialId, {
        version: card.item.version, decision: "reject", defect_character: character, defect_description: description,
      }), () => setRejecting(false))} />}
    {upload && uploadRow && <VswrUploadWindow task={upload.task} norm={upload.norm} row={uploadRow} instruments={instruments} capture={false} flow={false}
      close={() => setUpload(null)} onSaved={load} next={undefined} nextLabel="" canReject={false} onReject={() => undefined} />}
  </PageWindow>;
}
