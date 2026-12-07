import { Fragment, useEffect, useRef, useState } from "react";
import { ApiError, productionApi, type ProductionInstrument, type VswrTaskOverview } from "./api";
import { formatDay, formatMoment, formatNumber } from "./format";
import { PageWindow } from "./PageWindow";
import { QcRejectWindow, vswrDefectCode } from "./QcRejectWindow";
import { qualityApi, type QcItemCard, type QcItemCheck, type QcLoss, type QcVswr } from "./qualityApi";
import { VswrUploadWindow } from "./VswrSection";
import { useCanPrint } from "./rights";

const num = (value: number | null | undefined, digits = 2) => (value == null ? "" : formatNumber(value, { digits }));
const NEEDS_INSTRUMENT = new Set(["dimensions", "continuity", "insulation"]);

/** «1,27 при 11 820 МГц · годно» — строка КСВН карточки изделия. */
export function vswrLine(vswr: QcVswr): string {
  return `${num(vswr.max_vswr)} при ${num(vswr.max_vswr_mhz, 0)} МГц · ${vswr.verdict_name.toLocaleLowerCase("ru")}`;
}

/** «≤ 2,4 дБ» — критерий строки «Затухание»; нормы нет (в замере или в ЭТК) — «норма не задана (причина)». */
export function lossCriterion(loss: QcLoss): string {
  return loss.norm_db != null ? `≤ ${num(loss.norm_db, 1)} дБ` : `норма не задана${loss.reason ? ` (${loss.reason})` : ""}`;
}

/** «0,62 дБ при 3 000 МГц · годно» — результат строки «Затухание»; без замера — пусто. */
export function lossLine(loss: QcLoss): string {
  if (!loss.verdict) return "";
  const peak = loss.peak_db != null ? `${num(loss.peak_db)} дБ${loss.peak_mhz != null ? ` при ${num(loss.peak_mhz, 0)} МГц` : ""} · ` : "";
  return `${peak}${loss.verdict_name}`;
}

/** Что ответить после «Годен»: паспорт ушёл на принтер ОТК сам (`printed`) — так и сказать. */
export const acceptedText = (passport?: string) => passport === "printed" ? "Годен · паспорт отправлен на принтер ОТК" : "";

/** Почему «Годен» нельзя — как на сервере: обязательная строка не «годно», КСВН не померен / не годен / на границе. */
export function acceptProblems(card: Pick<QcItemCard, "checks" | "vswr">): string[] {
  const problems: string[] = [];
  for (const check of card.checks) {
    if (!check.required || check.kind === "passport") continue;
    if (check.kind === "vswr") {
      if (!card.vswr) problems.push("КСВН не померен");
      else if (card.vswr.verdict === "held") problems.push("КСВН ждёт подтверждения ОТК");
      else if (card.vswr.verdict === "border") problems.push("КСВН на границе допуска — нужен повтор");
      else if (card.vswr.verdict !== "pass") problems.push("КСВН не годен");
    } else if (check.result !== "ok") problems.push(`«${check.title}» — ${check.result === "fail" ? "не годно" : "не проверено"}`);
  }
  return problems;
}

/** Критерий без повторов: в записанных раньше проверках пункты двух концов сборки стоят дважды через «; ». */
export function criterionText(text: string): string {
  return [...new Set(text.split(/;\s+/).map((part) => part.trim()).filter(Boolean))].join("; ");
}

/** Значение результата: дробь с прибора («1.5970») — по-русски, два знака («1,60»); целые и текст — как есть. */
export function resultValue(value: string): string {
  return /^-?\d+\.\d+$/.test(value.trim()) ? formatNumber(Number(value), { digits: 2, minDigits: 2 }) : value;
}

function ResultText({ check }: { check: QcItemCheck }) {
  if (!check.result) return null;
  return <small className={check.result === "ok" ? "tone-ok" : "tone-danger"}>
    {check.result === "ok" ? "годно" : "не годно"}{check.value ? ` · ${resultValue(check.value)}` : ""} · {check.checked_by} {formatMoment(check.checked_at)}
  </small>;
}

/** Подпись изделия на экранах ОТК: заводской номер, без него — «№ 3» (номер задания ПЗ на экран не выводится). */
export const itemNumber = (item: { factory_number: string | null; position: number }) => item.factory_number || `№ ${item.position}`;

/** Карточка изделия ОТК отдельным окном (ссылка `?section=quality&item=…`, скан без задания). */
export function QcItemWindow(props: Omit<Parameters<typeof QcItemPanel>[0], "onLabel" | "embedded"> & { close: () => void }) {
  const [label, setLabel] = useState("ОТК · изделие");
  return <PageWindow label={label} width={1120} close={props.close}>
    <QcItemPanel {...props} onLabel={setLabel} />
  </PageWindow>;
}

/** Изделие ОТК (план ОТК v2 §2.2): чек-лист из ЭТК, замер КСВН, решение «Годен» / доработка / брак. `embedded` — внутри
 *  карточки задания: замер на ВАЦ ведёт панель ВАЦ задания (`onMeasure`), окно не закрывается само. */
export function QcItemPanel({ serialId, canQuality, instruments, flow = false, close, onChanged, onLabel, embedded = false, onMeasure, refreshKey = 0, sampleOf = "" }: {
  serialId: string;
  canQuality: boolean;
  /** «Поток»: замер на ВАЦ открывается сразу, после него — назад к скану следующего. */
  flow?: boolean;
  instruments: ProductionInstrument[];
  close?: () => void;
  onChanged: () => Promise<void> | void;
  onLabel?: (label: string) => void;
  embedded?: boolean;
  /** Карточка задания: «Замерить на ВАЦ» — её панель ВАЦ на это изделие. */
  onMeasure?: () => void;
  /** Обновить замер (панель ВАЦ записала новый): меняется — карточка перечитывается. */
  refreshKey?: number;
  /** Карточка задания: номер образца, по которому принимается это изделие (выборочный контроль ОТК). */
  sampleOf?: string;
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
  const [upload, setUpload] = useState<{ overview: VswrTaskOverview; capture: boolean } | null>(null);
  const [notice, setNotice] = useState("");
  const canPrint = useCanPrint();
  const flowStarted = useRef(false);

  async function load() {
    try {
      setCard(await qualityApi.item(serialId));
      setLoadError("");
    } catch (reasonError) {
      setLoadError(reasonError instanceof Error ? reasonError.message : "Карточка изделия не загрузилась");
    }
  }
  useEffect(() => { void load(); }, [serialId, refreshKey]);

  async function write(operation: () => Promise<unknown>, after?: () => void) {
    if (busy) return;
    setBusy(true);
    setError("");
    setNotice("");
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
  const number = item ? itemNumber(item) : "";
  useEffect(() => { if (number) onLabel?.(`ОТК · ${number}`); }, [number]);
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
  // Выборочный контроль: изделие вне выборки не проверяется — партия принимается по образцу (одним действием на карточке задания).
  const outside = Boolean(item && item.otk_control && item.otk_control.mode !== "all" && item.otk_sample === false);
  // «Без проверки», но ЭТК велит мерить КСВН этого изделия (координатор 03.12.2026): без замера партию не принять.
  const needsVswr = Boolean(item && item.otk_control?.mode === "none" && item.vswr_missing);
  // «Печать паспорта» принятого изделия: в строке «Паспорт» чек-листа, без неё (ЭТК без «Паспорта по ВАЦ») — внизу.
  const passportActions = card ? <span className="qc-result-actions">
    <button type="button" className="secondary small" disabled={busy} onClick={() => void printPassport()}>Печать паспорта</button>
    <a className="link-button" href={productionApi.vswrPassportPdfUrl(card.item.task.id, card.item.position)} target="_blank" rel="noreferrer">Открыть PDF</a>
    <small className="muted">двусторонняя печать</small>
  </span> : null;
  const passportBelow = Boolean(card && canPrint && card.item.state === "accepted" && card.item.passport_available
    && !card.checks.some((check) => check.kind === "passport"));

  async function openUpload(capture: boolean) {
    if (!card) return;
    setError("");
    try { setUpload({ overview: await productionApi.vswrTask(card.item.task.id), capture }); }
    catch (reasonError) { setError(reasonError instanceof Error ? reasonError.message : "Задание на замер не загрузилось"); }
  }
  /** «Печать паспорта»: PDF паспорта — на принтер ОТК через ERP (агент печатает двусторонний цветной лист). */
  async function printPassport() {
    if (!card || busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const { job } = await qualityApi.printPassport(card.item.task.id, card.item.position, crypto.randomUUID());
      setNotice(`Паспорт отправлен на принтер «${job.printer}»`);
    } catch (reasonError) {
      setError(reasonError instanceof Error ? reasonError.message : "Паспорт не отправлен на печать");
    } finally {
      setBusy(false);
    }
  }
  // «Поток»: изделие без замера — сразу съём трассы с ВАЦ (агент выбирается в окне замера).
  useEffect(() => {
    if (!flow || embedded || !card || flowStarted.current || !canQuality || !card.item.can_check) return;
    flowStarted.current = true;
    if (card.checks.some((check) => check.kind === "vswr" && check.required) && !card.vswr) void openUpload(true);
  }, [flow, card]);

  const vswrPrefill = card?.vswr && card.vswr.verdict === "fail" ? {
    code: vswrDefectCode(card.defects),
    description: `КСВН ${num(card.vswr.max_vswr)} при ${num(card.vswr.max_vswr_mhz, 0)} МГц > ${num(card.vswr.norm_vswr_max) || "нормы"}`,
  } : undefined;
  const uploadRow = upload?.overview.serials.find((row) => row.serial_id === serialId);

  return <>
    <div className={`panel qc-item${embedded ? " qc-item-embedded" : ""}`}>
      {!card && !loadError && <div className="empty">Загрузка карточки изделия…</div>}
      {loadError && <div className="error-banner" role="alert">{loadError}</div>}
      {card && item && <>
        <div className="manual-stock-head qc-item-head">
          {embedded ? <h3 className="tabular">{number}</h3> : <h2>ОТК · <span className="tabular">{number}</span></h2>}
          <span className={`qc-item-state state-${item.state}`}>{item.state_name} · попытка {item.attempt}</span>
          {close && <button type="button" className="secondary small" aria-label="Закрыть" onClick={close}>×</button>}
        </div>
        {!embedded && <p className="qc-item-sub" title={`Задание ${item.task.number}`}>{[item.task.project, item.task.item.split(".").pop(), item.task.name,
          card.item.etk.revision != null ? `ЭТК ред. ${card.item.etk.revision}` : "",
          item.handed_at ? `сдано ${formatMoment(item.handed_at)}` : ""].filter(Boolean).join(" · ")}</p>}
        {error && <div className="error-banner" role="alert">{error}</div>}
        {notice && <div className="success-banner" role="status">{notice}</div>}
        {item.blocked && <p className="warning-inline" role="status">{item.blocked}</p>}
        {outside && <div className="qc-otk-outside" role="status">
          <b>{item.accepted_by_sample ? "Принято по выборке" : needsVswr ? "Вне выборки ОТК — нужен замер КСВН"
            : `Вне выборки — принимается по образцу${sampleOf ? ` ${sampleOf}` : ""}`}</b>
          <span className="muted">{item.accepted_by_sample ? `Контроль ОТК: ${item.otk_control?.text}${sampleOf ? ` · образец ${sampleOf}` : ""}`
            : needsVswr ? "Чек-лист ОТК не нужен, но ЭТК требует замер КСВН: замерьте изделие на стенде ВАЦ — без годного замера партию не принять и паспорт не выдать."
            : item.otk_control?.mode === "none" ? "Проверка не требуется — партию принимает кнопка «Принять партию без проверки» в карточке задания."
              : `Контроль ОТК: ${item.otk_control?.text}. Изделие примет кнопка «Принять по выборке» в карточке задания, когда образец годен.`}</span>
        </div>}
        {!outside && <div className="table-wrap"><table className="grid qc-item-checks" aria-label="Чек-лист ОТК изделия">
          <thead><tr><th scope="col" className="num">№</th><th scope="col">Проверка</th><th scope="col">Критерий</th>
            <th scope="col">Основание</th><th scope="col">Чем</th><th scope="col">Результат</th></tr></thead>
          <tbody>{card.checks.map((check) => <Fragment key={check.position}><tr className={check.required ? undefined : "qc-optional"}>
            <td className="num">{check.position}</td>
            <th scope="row">{check.title}{!check.required && check.kind !== "passport" && <small className="muted"> · не требуется</small>}</th>
            <td>{criterionText(check.criterion)}</td>
            <td><small>{check.source || "—"}</small></td>
            <td>{NEEDS_INSTRUMENT.has(check.kind) ? <select aria-label={`СИ для «${check.title}»`} value={instrumentOf(check)} disabled={!editable || busy}
              onChange={(event) => setPicked((current) => ({ ...current, [check.position]: event.target.value }))}>
              <option value="">{card.instruments.length ? "— выберите СИ —" : "нет действующих СИ"}</option>
              {card.instruments.filter((entry) => !entry.without_verification || check.kind === "dimensions").map((entry) => <option key={entry.id} value={entry.id}>{entry.inventory_number} {entry.name} · {entry.without_verification ? "средство контроля, поверка не требуется" : `до ${formatDay(entry.verification_due)}`}</option>)}
            </select> : check.kind === "vswr" && card.vswr ? <small>{card.vswr.instrument}</small> : <small>{check.tools || "—"}</small>}
              {NEEDS_INSTRUMENT.has(check.kind) && !instrumentOf(check) && <small className="tone-warn"> нужно действующее СИ</small>}</td>
            <td className="qc-result">
              {check.kind === "vswr" ? (check.required ? <>
                {card.vswr ? <span className={card.vswr.verdict === "pass" ? "tone-ok" : card.vswr.verdict === "fail" ? "tone-danger" : "tone-warn"}>
                  {vswrLine(card.vswr)} · {formatMoment(card.vswr.measured_at)}</span> : check.result ? <ResultText check={check} /> : <span className="muted">не померен</span>}
                {editable && <span className="qc-result-actions">
                  {onMeasure ? <button type="button" className="secondary small" disabled={busy} onClick={onMeasure}>Замерить на ВАЦ</button> : <>
                    <button type="button" className="secondary small" disabled={busy} onClick={() => void openUpload(true)}>Снять с ВАЦ</button>
                    <a className="link-button" href={card.machine.link}>Открыть станок</a>
                  </>}
                  <button type="button" className="link-button" disabled={busy} onClick={() => void openUpload(false)}>Загрузить файл замера</button>
                </span>}
              </> : <span className="muted">не требуется</span>)
                : check.kind === "passport" ? (item.state === "accepted" && canPrint
                  ? passportActions
                  : <span className="muted">{item.state === "accepted" ? "печать — с правом печати" : "после «Годен»"}</span>)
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
          </tr>
          {card.loss && card.loss.after === check.position && <LossRow loss={card.loss} tools={card.vswr?.instrument || check.tools} />}
          </Fragment>)}</tbody>
        </table></div>}
        {!outside && card.measurements.length > 0 && <details className="qc-history">
          <summary>Замеры изделия: {card.measurements.length}</summary>
          <table className="grid" aria-label="Замеры КСВН изделия"><thead><tr><th scope="col">Дата</th><th scope="col">СИ</th>
            <th scope="col" className="num">Макс. КСВН</th><th scope="col" className="num">Частота, МГц</th><th scope="col">Вердикт</th><th scope="col">Контролёр</th><th scope="col">Файл</th></tr></thead>
          <tbody>{card.measurements.map((entry) => <tr key={entry.id}><td>{formatMoment(entry.measured_at)}</td><td>{entry.instrument || "—"}</td>
            <td className="num">{num(entry.max_vswr)}</td><td className="num">{num(entry.max_vswr_mhz, 0)}</td><td>{entry.verdict_name}</td><td>{entry.inspector}</td>
            <td><a className="link-button" href={productionApi.vswrFileUrl(entry.id)} download aria-label={`Файл замера ${formatMoment(entry.measured_at)}`}>Файл</a></td></tr>)}</tbody></table>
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
          {editable && !outside && problems.length > 0 && <small className="muted qc-problems" role="status">«Годен» — когда: {problems.join("; ")}.</small>}
          <div className="form-actions">
            {passportBelow && !outside && passportActions}
            {editable && <button type="button" className="secondary small" disabled={busy} onClick={() => setReturning(true)}>Вернуть на доработку…</button>}
            {editable && <button type="button" className="secondary small danger-text" disabled={busy} onClick={() => setRejecting(true)}>Брак…</button>}
            {close && <button type="button" className="secondary small" disabled={busy} onClick={close}>Закрыть</button>}
            {/* Вне выборки «Годен» нет (примет образец); «На доработку» и «Брак» остаются — они переводят партию на сплошной контроль. */}
            {editable && !outside && <button type="button" className="primary small" disabled={busy || problems.length > 0}
              onClick={() => { let printed = ""; void write(async () => { printed = acceptedText((await qualityApi.decide(serialId, { version: card.item.version, decision: "accept" })).passport); },
                () => { if (printed) setNotice(printed); }); }}>Годен</button>}
          </div>
        </>}
      </>}
    </div>
    {rejecting && card && <QcRejectWindow number={number} defects={card.defects} sto={card.sto} prefill={vswrPrefill} busy={busy} error={error}
      close={() => { if (!busy) setRejecting(false); }}
      submit={(character, description) => void write(() => qualityApi.decide(serialId, {
        version: card.item.version, decision: "reject", defect_character: character, defect_description: description,
      }), () => setRejecting(false))} />}
    {upload && uploadRow && <VswrUploadWindow task={upload.overview.task} norm={upload.overview.norm} row={uploadRow} instruments={instruments}
      capture={upload.capture} flow={flow} close={() => setUpload(null)} onSaved={async () => { await load(); await onChanged(); }}
      label={number} onPassport={undefined} next={flow && close ? () => { setUpload(null); close(); } : undefined} nextLabel={flow ? "Сканировать следующий" : ""}
      canReject={false} onReject={() => undefined} />}
  </>;
}

/** «Затухание ≤ N дБ» — за строкой «КСВН»: норма вносимых потерь и решение замера (затухание выше нормы — брак, 0226). */
function LossRow({ loss, tools }: { loss: QcLoss; tools: string }) {
  const tone = loss.verdict === "pass" ? "tone-ok" : loss.verdict === "fail" ? "tone-danger" : "muted";
  return <tr className="qc-loss">
    <td className="num" />
    <th scope="row">Затухание</th>
    <td>{lossCriterion(loss)}</td>
    <td><small>{loss.source}</small></td>
    <td><small>{tools || "—"}</small></td>
    <td className="qc-result">{loss.verdict ? <span className={tone}>{lossLine(loss)}</span> : <span className="muted">не померено</span>}</td>
  </tr>;
}
