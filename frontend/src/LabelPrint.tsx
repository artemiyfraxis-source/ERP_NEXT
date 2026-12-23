import { useEffect, useRef, useState, type FormEvent } from "react";
import "./labelPrint.css";
import { AgentInstallWindow } from "./AgentInstall";
import { ApiError, api, failureText, type WarehouseJournal } from "./api";
import { RepeatConfirm, repeatAsk, type PrintSource, type RepeatAsk } from "./LabelRepeat";
import { useInstallsAgents } from "./rights";
import { parseServerTime } from "./serverTime";

/* «Печать этикеток ГРН», ported from Roller_Buyer `components/LabelPrint.tsx`: the printer settings card, a lot's label
   (preview exactly as the printer gets it, copies, «Печать») and the labels of what receiving has just put on stock.
   Printing goes only through the server queue: the print agent on the warehouse PC takes a job and prints it. */


export type LabelCodeType = "qr" | "code128" | "both";
export type PrintSettings = {
  printer_name: string;
  gap_mm: number;
  density: number;
  speed: number;
  width_mm: number;
  height_mm: number;
  dpi: number;
  code_type: LabelCodeType;
  offset_x_mm: number;
  offset_y_mm: number;
};
export type PrintResult = { status: "queued" | "printed" | "saved" | "failed"; reason: string | null; file: string; copies: number; job_id?: string };
export type AgentStatus = {
  last_seen: string | null; host: string; printer: string; queue: number; last_error: string;
  last_job: { status: string; finished_at: string | null; error: string } | null;
  /** Почему сервер не принимает ключ агента этого ПК; нет поля — принимает (или прежний сервер). */
  key_problem?: "expired" | "revoked" | "issuer_closed";
};
type SettingsAnswer = { settings: PrintSettings; code_types: Record<LabelCodeType, string>; copies_max: number };

/** The label formats (owner, 22.10.2026), width × height in mm; the backend refuses any other pair. */
export const LABEL_SIZES: [number, number][] = [[58, 30], [58, 40], [100, 50]];
const sizeKey = (width: number, height: number) => `${width}x${height}`;
const sizeText = (width: number, height: number) => `${width} × ${height} мм`;

const CODE_TYPES: [LabelCodeType, string][] = [["both", "QR и Code128"], ["qr", "QR-код"], ["code128", "Штрихкод Code128"]];
export const COPIES_MAX = 50;

export const labelsApi = {
  settings: () => api<SettingsAnswer>("/api/stock/labels/settings"),
  save: (settings: PrintSettings) => api<{ settings: PrintSettings }>("/api/stock/labels/settings", { method: "PUT", body: JSON.stringify(settings) }),
  agentStatus: () => api<AgentStatus>("/api/stock/labels/agent/status"),
  test: () => api<PrintResult>("/api/stock/labels/test", { method: "POST", body: "{}" }),
  /** `key` — the retry key: a repeat with it after a lost answer gets the same job, never a second print; `repeat` —
   *  «Ещё раз…», journaled as a reprint. */
  printLot: (lotId: string, copies: number, key?: string, repeat = false, source?: PrintSource) =>
    api<PrintResult>(`/api/stock/batches/${encodeURIComponent(lotId)}/label`, { method: "POST",
      body: JSON.stringify({ copies, ...(key ? { idempotency_key: key } : {}), ...(repeat ? { repeat: true } : {}),
        ...(source ? { source } : {}) }) }),
  /** How many label print jobs the lot has, whichever screen made them. */
  /** The lot's earlier prints that have no journal record, as history rows (read when the lot's history is opened). */
  lotHistory: (lotId: string) => api<{ rows: WarehouseJournal["rows"] }>(`/api/stock/batches/${encodeURIComponent(lotId)}/label/history`),
  lotPrints: (lotId: string) => api<{ prints: number }>(`/api/stock/batches/${encodeURIComponent(lotId)}/label/prints`),
  findLot: (warehouse: string, grn: string, packageName: string) =>
    api<{ lot_id: string }>(`/api/stock/labels/lot?${new URLSearchParams({ warehouse, grn, package: packageName })}`),
};

export const lotLabelUrl = (lotId: string, stamp: number | string = 0) => `/api/stock/batches/${encodeURIComponent(lotId)}/label.png?t=${stamp}`;

/** Roller_Buyer's toast words: printed, or why not and the saved job's file name. */
export function printResultText(result: PrintResult) {
  if (result.status === "queued") return result.reason ?? "В очереди принтера.";
  return result.status === "printed"
    ? `Отправлено на принтер: ${result.copies} шт.`
    : `${result.reason ?? "Не напечатано."} Задание: ${result.file.split(/[\\/]/).pop()}`;
}

const AGENT_DOCS = "https://github.com/artemiyfraxis-source/ERP_NEXT/tree/main/tools/print-agent";
export const AGENT_POLL_MS = 10_000;

/** Whole minutes since `iso`; null when the moment is unknown. */
export function minutesSince(iso: string | null, now = Date.now()): number | null {
  const at = parseServerTime(iso)?.getTime() ?? NaN;
  return Number.isNaN(at) ? null : Math.max(0, Math.floor((now - at) / 60_000));
}

/** The agent's status, asked again every 10 s while `active`. */
export function useAgentStatus(active = true) {
  const [status, setStatus] = useState<AgentStatus | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!active) return;
    let cancelled = false;
    const load = () => labelsApi.agentStatus().then(
      (loaded) => { if (!cancelled) { setStatus(loaded); setFailed(false); } },
      () => { if (!cancelled) setFailed(true); },
    );
    void load();
    const timer = window.setInterval(() => void load(), AGENT_POLL_MS);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [active]);
  return { status, failed };
}

function copiesOf(value: string) {
  const number = Math.trunc(Number(value));
  return number >= 1 && number <= COPIES_MAX ? number : null;
}

/** The outcome of a print, where the toast would be in Roller_Buyer. */
export function PrintOutcome({ result, error }: { result: PrintResult | null; error: string }) {
  // A queued job is followed until the agent reports a job finished after it was queued.
  const [queuedAt, setQueuedAt] = useState(0);
  useEffect(() => { setQueuedAt(result?.status === "queued" ? Date.now() - 5000 : 0); }, [result]);
  const { status } = useAgentStatus(queuedAt > 0);
  if (error) return <div className="error-banner" role="alert">{error}</div>;
  if (!result) return null;
  if (result.status === "queued") {
    const job = status?.last_job;
    if (job?.finished_at && (parseServerTime(job.finished_at)?.getTime() ?? 0) >= queuedAt) {
      return job.status === "printed"
        ? <div className="success-banner" role="status">Напечатано</div>
        : <div className="error-banner" role="alert">{job.error || "Не напечатано"}</div>;
    }
    return <div className="success-banner" role="status">{printResultText(result)}</div>;
  }
  return <div className={result.status === "printed" ? "success-banner" : "error-banner"} role="status">{printResultText(result)}</div>;
}

/** A lot's label as the printer gets it, copies and «Печать». `readOnly` — preview only (view mode). */
export function LotLabel({ lotId, grn = "", readOnly = false, onPrinted }: { lotId: string; grn?: string; readOnly?: boolean; onPrinted?: (result: PrintResult) => void }) {
  const [copies, setCopies] = useState("1");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<PrintResult | null>(null);
  const [error, setError] = useState("");
  // How many prints the lot has (any screen's): from the second one the button is «Ещё раз…» and asks first.
  const [prints, setPrints] = useState(0);
  const [ask, setAsk] = useState<RepeatAsk | null>(null);
  // The retry key stays until a definite answer: a lost answer and a retry get the same job, never a second print.
  const retry = useRef<{ request: string; key: string } | null>(null);
  // The balance may change between two prints: the preview is asked again after each one.
  const [stamp, setStamp] = useState(() => Date.now());
  useEffect(() => {
    let live = true;
    labelsApi.lotPrints(lotId).then((answer) => { if (live) setPrints(answer.prints); }, () => undefined);
    return () => { live = false; };
  }, [lotId]);

  async function send(count: number, repeat: boolean) {
    const request = `${lotId}:${count}:${repeat}`;
    if (retry.current?.request !== request) retry.current = { request, key: crypto.randomUUID() };
    const key = retry.current.key;
    setBusy(true);
    setError("");
    setResult(null);
    try {
      const done = await labelsApi.printLot(lotId, count, key, repeat, "lot_card");
      retry.current = null;
      setResult(done);
      setPrints((current) => current + 1);
      setStamp(Date.now());
      onPrinted?.(done);
    } catch (reason) {
      // a refusal is an answer (no job): the next press is a new request; no answer — the same key goes again
      if (reason instanceof ApiError) retry.current = null;
      setError(failureText(reason, "Этикетка не напечатана"));
    } finally {
      setBusy(false);
    }
  }

  async function print(event: FormEvent) {
    event.preventDefault();
    const count = copiesOf(copies);
    if (count === null) { setError(`Копий — от 1 до ${COPIES_MAX}`); return; }
    let now = prints;
    try { now = (await labelsApi.lotPrints(lotId)).prints; setPrints(now); } catch { /* the server decides the ordinal anyway */ }
    if (now > 0) { setAsk(repeatAsk(now, count, grn || "этой партии", () => void send(count, true))); return; }
    await send(count, false);
  }

  return <div className="label-print">
    <img className="label-preview" src={lotLabelUrl(lotId, stamp)} alt="Этикетка партии" />
    {!readOnly && <form className="label-print-form" onSubmit={(event) => void print(event)}>
      <label>Копий<input className="label-copies" aria-label="Копий" inputMode="numeric" value={copies} onChange={(event) => setCopies(event.target.value)} /></label>
      <button className="primary" disabled={busy}>{busy ? "Печатаю…" : prints > 0 ? "Ещё раз…" : "Печать"}</button>
    </form>}
    <PrintOutcome result={result} error={error} />
    <RepeatConfirm ask={ask} close={() => setAsk(null)} />
  </div>;
}

/** «Настройка печати» → «Принтер» (moved from «Оборудование», owner 23.10): label size, code, gap from the calibration,
 *  heat, speed, offset; the preview of a sample label refreshes after «Сохранить»; «Пробная этикетка» prints it.
 *  `onSettings` — the settings as loaded and as saved (the window marks the format in use). */
export function PrinterSettingsCard({ readOnly = false, onSettings }: { readOnly?: boolean; onSettings?: (settings: PrintSettings) => void }) {
  const [answer, setAnswer] = useState<SettingsAnswer | null>(null);
  const [form, setForm] = useState<Record<keyof PrintSettings, string> | null>(null);
  const [stamp, setStamp] = useState(0);
  const [busy, setBusy] = useState<"" | "save" | "test">("");
  const [error, setError] = useState("");
  const [saved, setSaved] = useState("");
  const [result, setResult] = useState<PrintResult | null>(null);
  const report = useRef(onSettings);
  report.current = onSettings;

  useEffect(() => {
    let cancelled = false;
    labelsApi.settings().then((loaded) => {
      if (cancelled) return;
      setAnswer(loaded);
      setForm(asForm(loaded.settings));
      report.current?.(loaded.settings);
    }, (reason) => { if (!cancelled) setError(failureText(reason, "Настройки печати не загрузились")); });
    return () => { cancelled = true; };
  }, []);

  if (!form || !answer) return <section className="printer-card" aria-label="Печать этикеток ГРН">
    {error ? <div className="error-banner" role="alert">{error}</div> : <p className="page-sub">Загрузка…</p>}
  </section>;

  const set = (key: keyof PrintSettings) => (event: { target: { value: string } }) => setForm({ ...form, [key]: event.target.value });

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!form) return;
    setBusy("save");
    setError("");
    setSaved("");
    setResult(null);
    try {
      const { settings } = await labelsApi.save(fromForm(form));
      setForm(asForm(settings));
      report.current?.(settings);
      setStamp(Date.now());
      setSaved("Настройки сохранены");
    } catch (reason) {
      setError(failureText(reason, "Настройки не сохранились"));
    } finally {
      setBusy("");
    }
  }

  async function test() {
    setBusy("test");
    setError("");
    setSaved("");
    setResult(null);
    try {
      setResult(await labelsApi.test());
    } catch (reason) {
      setError(failureText(reason, "Пробная этикетка не напечатана"));
    } finally {
      setBusy("");
    }
  }

  return <section className="printer-card" aria-label="Печать этикеток ГРН">
    <AgentBlock />
    <form className="printer-settings" onSubmit={(event) => void save(event)}>
      <fieldset className="printer-fields" disabled={readOnly}>
        <label>Код
          <select value={form.code_type} onChange={set("code_type")}>
            {CODE_TYPES.map(([key, label]) => <option key={key} value={key}>{answer.code_types[key] ?? label}</option>)}
          </select>
        </label>
        <label>Формат
          <select value={sizeKey(Number(form.width_mm), Number(form.height_mm))}
            onChange={(event) => { const [width, height] = event.target.value.split("x"); setForm({ ...form, width_mm: width, height_mm: height }); }}>
            {!LABEL_SIZES.some(([width, height]) => width === Number(form.width_mm) && height === Number(form.height_mm))
              && <option value={sizeKey(Number(form.width_mm), Number(form.height_mm))}>{sizeText(Number(form.width_mm), Number(form.height_mm))}</option>}
            {LABEL_SIZES.map(([width, height]) => <option key={sizeKey(width, height)} value={sizeKey(width, height)}>{sizeText(width, height)}</option>)}
          </select>
        </label>
        <label>dpi
          <select value={form.dpi} onChange={set("dpi")}>
            <option value="300">300 (TSC MB341)</option>
            <option value="203">203</option>
          </select>
        </label>
        <label>Зазор, мм<input inputMode="decimal" value={form.gap_mm} onChange={set("gap_mm")} /></label>
        <label>Нагрев 0–15<input inputMode="numeric" value={form.density} onChange={set("density")} /></label>
        <label>Скорость<input inputMode="numeric" value={form.speed} onChange={set("speed")} /></label>
        <label>Сдвиг X / Y, мм
          <span className="printer-pair">
            <input aria-label="Сдвиг X, мм" inputMode="decimal" value={form.offset_x_mm} onChange={set("offset_x_mm")} />
            <span>/</span>
            <input aria-label="Сдвиг Y, мм" inputMode="decimal" value={form.offset_y_mm} onChange={set("offset_y_mm")} />
          </span>
        </label>
      </fieldset>
      <div className="label-print">
        <img className="label-preview" src={`/api/stock/labels/sample.png?t=${stamp}`} alt="Пробная этикетка" />
        {!readOnly && <div className="header-actions">
          <button className="primary" disabled={Boolean(busy)}>{busy === "save" ? "Сохраняю…" : "Сохранить"}</button>
          <button type="button" className="secondary" disabled={Boolean(busy)} onClick={() => void test()}>{busy === "test" ? "Печатаю…" : "Пробная этикетка"}</button>
        </div>}
      </div>
    </form>
    {saved && <div className="success-banner" role="status">{saved}</div>}
    <PrintOutcome result={result} error={error} />
    <p className="page-sub">
      Зазор между этикетками покажет встроенная калибровка принтера (зажать кнопку FEED при включении). Если оттиск съехал — поправьте
      сдвигом, макет трогать не нужно. Предпросмотр — ровно те точки, что уйдут в принтер; он обновляется после «Сохранить».
    </p>
  </section>;
}

const KEY_PROBLEM = { expired: "ключ истёк", revoked: "ключ отозван", issuer_closed: "ключ не принимается" };

/** «Агент печати»: is the warehouse PC's agent alive, its printer and queue; when it never came — how to install it, for
 *  the administrator who can (`useInstallsAgents`, the server's own rule), one line for everyone else. */
function AgentBlock() {
  const { status, failed } = useAgentStatus();
  const administrator = useInstallsAgents();
  const [installing, setInstalling] = useState(false);
  if (!status) return <p className="page-sub">{failed ? "Агент печати: состояние не загрузилось" : "Агент печати: загрузка…"}</p>;
  const minutes = minutesSince(status.last_seen);
  if (minutes === null) {
    return <div className="agent-block tone-warn" role="status" aria-label="Агент печати">
      {administrator ? <>
        <p><b>Агент печати:</b> ещё не подключался — установите агент (<a href={AGENT_DOCS} target="_blank" rel="noreferrer">инструкция</a>)</p>
        <ol className="agent-howto">
          <li>Подключите принтер TSC к ПК и поставьте его драйвер: принтер виден в «Принтеры и сканеры» Windows.</li>
          <li>Нажмите «Установить агент» и выпустите команду на этот ПК.</li>
          <li>Выполните её в PowerShell на том ПК — принтер агент найдёт сам.</li>
        </ol>
        <p><button type="button" className="secondary small" onClick={() => setInstalling(true)}>Установить агент</button></p>
        {installing && <AgentInstallWindow close={() => setInstalling(false)} />}
      </> : <p><b>Агент печати:</b> ещё не подключался. Установку агента печати выполняет администратор</p>}
      {status.queue > 0 && <p>В очереди: {status.queue}</p>}
    </div>;
  }
  const tone = minutes >= 10 ? "tone-danger" : minutes >= 1 ? "tone-warn" : "tone-ok";
  const where = `${status.host ? `ПК ${status.host}` : "ПК склада"}${status.printer ? `, принтер ${status.printer}` : ""}`;
  return <div className={`agent-block ${tone}`} role="status" aria-label="Агент печати">
    <p><b>Агент печати:</b> {minutes < 1 ? `на связи · ${where}, был только что` : `не на связи ${minutes} мин · ${where}${status.key_problem ? ` — ${KEY_PROBLEM[status.key_problem]}, позовите администратора` : ""}`}</p>
    <p>В очереди: {status.queue}</p>
    {status.last_error && <p className="tone-danger">Ошибка агента: {status.last_error}</p>}
  </div>;
}

function asForm(settings: PrintSettings): Record<keyof PrintSettings, string> {
  return Object.fromEntries(Object.entries(settings).map(([key, value]) => [key, String(value)])) as Record<keyof PrintSettings, string>;
}

function fromForm(form: Record<keyof PrintSettings, string>): PrintSettings {
  const number = (value: string) => Number(value.replace(",", ".").trim());
  return {
    printer_name: form.printer_name,
    code_type: form.code_type as LabelCodeType,
    width_mm: number(form.width_mm),
    height_mm: number(form.height_mm),
    dpi: number(form.dpi),
    gap_mm: number(form.gap_mm),
    density: number(form.density),
    speed: number(form.speed),
    offset_x_mm: number(form.offset_x_mm),
    offset_y_mm: number(form.offset_y_mm),
  };
}

/** One GRN lot that receiving has just put on stock (or is putting): the lot is looked up by ГРН + пакет, since the
 *  warehouse takes the receipt a moment later in the background. */
export type ReceiptLot = { key: string; warehouse: string; grn: string; package: string; title: string; quantity: string };

/** «Печать этикеток» right after receiving: copies per lot, «Печать» per lot or for all, a preview on demand. */
export function ReceiptLabels({ lots, onClose }: { lots: ReceiptLot[]; onClose?: () => void }) {
  const [copies, setCopies] = useState<Record<string, string>>({});
  // ГРН + пакет → lot id, once found (a ref: «Печать всех» runs several lookups in one go).
  const found = useRef<Record<string, string>>({});
  const [shown, setShown] = useState("");
  const [stamp, setStamp] = useState(0);
  const [busy, setBusy] = useState("");
  const [outcome, setOutcome] = useState<Record<string, { result?: PrintResult; error?: string }>>({});
  // How many prints each lot has (any screen's); above zero the button is «Ещё раз…» and asks first.
  const [prints, setPrints] = useState<Record<string, number>>({});
  const [ask, setAsk] = useState<RepeatAsk | null>(null);
  // The retry key stays on the lot until a definite answer.
  const retry = useRef<Record<string, { request: string; key: string }>>({});

  async function lotIdOf(lot: ReceiptLot) {
    const known = found.current[lot.key];
    if (known) return known;
    const { lot_id } = await labelsApi.findLot(lot.warehouse, lot.grn, lot.package);
    found.current[lot.key] = lot_id;
    return lot_id;
  }

  const lotKeys = lots.map((lot) => lot.key).join("|");
  useEffect(() => {
    let live = true;
    for (const lot of lots) {
      void lotIdOf(lot).then((id) => labelsApi.lotPrints(id)).then(
        (answer) => { if (live) setPrints((current) => ({ ...current, [lot.key]: answer.prints })); }, () => undefined);
    }
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lotKeys]);

  async function preview(lot: ReceiptLot) {
    if (shown === lot.key) { setShown(""); return; }
    try {
      await lotIdOf(lot);
      setShown(lot.key);
    } catch (reason) {
      setOutcome((current) => ({ ...current, [lot.key]: { error: failureText(reason, "Партия не найдена") } }));
    }
  }

  async function printOne(lot: ReceiptLot, repeat: boolean) {
    const count = copiesOf(copies[lot.key] ?? "1");
    if (count === null) {
      setOutcome((current) => ({ ...current, [lot.key]: { error: `Копий — от 1 до ${COPIES_MAX}` } }));
      return;
    }
    try {
      const id = await lotIdOf(lot);
      const request = `${id}:${count}:${repeat}`;
      if (retry.current[lot.key]?.request !== request) retry.current[lot.key] = { request, key: crypto.randomUUID() };
      let result: PrintResult;
      try {
        result = await labelsApi.printLot(id, count, retry.current[lot.key].key, repeat, "receipt");
      } catch (reason) {
        if (reason instanceof ApiError) delete retry.current[lot.key];
        throw reason;
      }
      delete retry.current[lot.key];
      setOutcome((current) => ({ ...current, [lot.key]: { result } }));
      setPrints((current) => ({ ...current, [lot.key]: (current[lot.key] ?? 0) + 1 }));
      setStamp(Date.now());
    } catch (reason) {
      setOutcome((current) => ({ ...current, [lot.key]: { error: failureText(reason, "Этикетка не напечатана") } }));
    }
  }

  async function run(key: string, targets: ReceiptLot[]) {
    if (busy) return;
    // the server's count, fresh: the lot may have been printed from another screen since this window opened
    const fresh: Record<string, number> = { ...prints };
    await Promise.all(targets.map(async (lot) => {
      try { fresh[lot.key] = (await labelsApi.lotPrints(await lotIdOf(lot))).prints; } catch { /* no lot yet: nothing to repeat */ }
    }));
    setPrints(fresh);
    const again = targets.filter((lot) => (fresh[lot.key] ?? 0) > 0);
    const go = async () => {
      setBusy(key);
      try {
        for (const lot of targets) await printOne(lot, (fresh[lot.key] ?? 0) > 0);
      } finally {
        setBusy("");
      }
    };
    if (!again.length) { await go(); return; }
    const first = again[0];
    const names = again.map((lot) => `${lot.grn}${lot.package ? ` / ${lot.package}` : ""}`);
    const one = repeatAsk(fresh[first.key], copiesOf(copies[first.key] ?? "1") ?? 1, names[0], () => void go());
    setAsk(again.length === 1 ? one : {
      ...one,
      text: `Эти партии уже печатались: ${again.map((lot, index) => `${names[index]} (будет ${fresh[lot.key] + 1}-я печать)`).join("; ")}. Напечатать этикетки ещё раз?`,
      yes: "Напечатать ещё раз",
    });
  }

  if (!lots.length) return null;
  return <section className="receipt-labels" aria-label="Печать этикеток">
    <div className="receipt-labels-head">
      <h3>Печать этикеток</h3>
      <div className="header-actions">
        {lots.length > 1 && <button type="button" className="primary small" disabled={Boolean(busy)} onClick={() => void run("all", lots)}>{busy === "all" ? "Печатаю…" : `Печать всех (${lots.length})`}</button>}
        {onClose && <button type="button" className="link-button" onClick={onClose}>Скрыть</button>}
      </div>
    </div>
    <RepeatConfirm ask={ask} close={() => setAsk(null)} />
    <div className="table-wrap">
      <table className="grid compact receipt-labels-table">
        <thead><tr><th>ГРН</th><th className="grow">Позиция</th><th>Принято</th><th>Копий</th><th /></tr></thead>
        <tbody>
          {lots.map((lot) => {
            const done = outcome[lot.key];
            return [
              <tr key={lot.key}>
                <td className="mono">{lot.grn}{lot.package ? ` / ${lot.package}` : ""}</td>
                <td className="grow">{lot.title}</td>
                <td className="num">{lot.quantity}</td>
                <td><input className="label-copies" aria-label={`Копий: ${lot.grn}${lot.package ? ` / ${lot.package}` : ""}`} inputMode="numeric"
                  value={copies[lot.key] ?? "1"} onChange={(event) => setCopies((current) => ({ ...current, [lot.key]: event.target.value }))} /></td>
                <td className="receipt-labels-actions">
                  <button type="button" className="secondary small" onClick={() => void preview(lot)}>{shown === lot.key ? "Скрыть" : "Этикетка"}</button>
                  <button type="button" className="primary small" disabled={Boolean(busy)} onClick={() => void run(lot.key, [lot])}>{busy === lot.key ? "Печатаю…" : (prints[lot.key] ?? 0) > 0 ? "Ещё раз…" : "Печать"}</button>
                </td>
              </tr>,
              shown === lot.key || done ? <tr key={`${lot.key}:more`} className="receipt-labels-more"><td colSpan={5}>
                {shown === lot.key && found.current[lot.key] && <img className="label-preview" src={lotLabelUrl(found.current[lot.key], stamp)} alt={`Этикетка ${lot.grn}`} />}
                {done && <PrintOutcome result={done.result ?? null} error={done.error ?? ""} />}
              </td></tr> : null,
            ];
          })}
        </tbody>
      </table>
    </div>
  </section>;
}
