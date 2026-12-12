import { useEffect, useRef, useState } from "react";
import { failureText } from "./api";
import { formatMoment } from "./format";
import { equipmentSetupApi, type RecipeField, type SetupRecipe, type SetupTask, type SetupTrial } from "./equipmentSetupApi";

/* Пробы наладки строятся от рецепта: проверяется параметр, у которого в рецепте есть число и «Допуск ±». Наладчик вводит
   только «Получилось»; отклонение и итог считаются здесь, словами и цветом. Пробы вне допуска никогда не считаются
   пройденными — готовность тогда подтверждается отдельным, честно названным действием. */

export const TRIAL_MAX = 1_000_000;
export const TRIAL_DECIMALS = 6;

/** «6,5» / «+6.50» → «6.5»; не число → null. */
export function plainNumber(text: string | undefined | null): string | null {
  const value = String(text ?? "").trim().replace(/\s/g, "").replace(",", ".");
  return /^[+-]?\d+(\.\d+)?$/.test(value) ? value.replace(/^\+/, "") : null;
}
const decimals = (value: string) => (value.split(".")[1] ?? "").length;
const ruNumber = (value: number, digits: number) => value.toFixed(digits).replace(".", ",");

export interface CheckedParameter { label: string; unit: string; nominal: string; tolerance: string }

/** Параметры рецепта, которые проверяются пробой: число и допуск ≥ 0 (остальные поля рецепта — просто настройки). */
export function checkedParameters(recipe: Pick<SetupRecipe, "geometry" | "panel_settings"> | null): CheckedParameter[] {
  if (!recipe) return [];
  const result: CheckedParameter[] = [];
  for (const field of [...recipe.geometry, ...recipe.panel_settings] as RecipeField[]) {
    const nominal = plainNumber(field.value), tolerance = plainNumber(field.tolerance);
    if (nominal !== null && tolerance !== null && !tolerance.startsWith("-")) result.push({ label: field.label, unit: field.unit, nominal, tolerance });
  }
  return result;
}

/** «+0.20» → «+0,20», «-0.10» → «−0,10» (вердикт и отклонение считает сервер; здесь только вид). */
export const showDeviation = (value: string | null | undefined) => (value ?? "").replace(".", ",").replace(/^-/, "−");

/** Последняя проба по каждому параметру (список приходит от новых к старым). */
export function latestByLabel(trials: SetupTrial[]): Map<string, SetupTrial> {
  const result = new Map<string, SetupTrial>();
  for (const trial of [...trials].sort((a, b) => Date.parse(b.measured_at) - Date.parse(a.measured_at))) {
    const key = trial.label.trim().toLowerCase();
    if (!result.has(key)) result.set(key, trial);
  }
  return result;
}

export interface Readiness { total: number; ok: number; bad: number; missing: number }
/** Итог по последней пробе каждого проверяемого параметра — по вердиктам сервера, не пересчётом на экране. */
export function readiness(parameters: CheckedParameter[], trials: SetupTrial[]): Readiness {
  const latest = latestByLabel(trials);
  let ok = 0, bad = 0;
  for (const parameter of parameters) {
    const verdict = latest.get(parameter.label.trim().toLowerCase())?.verdict;
    if (verdict === "ok") ok += 1; else if (verdict === "bad") bad += 1;
  }
  return { total: parameters.length, ok, bad, missing: parameters.length - ok - bad };
}

/** Что читает проверяющий под таблицей и можно ли подтверждать: нет проб — нельзя; вне допуска — только осознанно. */
export function readinessText(state: Readiness) {
  if (!state.total) return { summary: "проверяемых параметров нет", warn: "", needsTrial: false, outOfTolerance: false };
  const parts = [`в допуске ${state.ok} из ${state.total}`, ...(state.bad ? [`вне допуска ${state.bad}`] : []), ...(state.missing ? [`не измерено ${state.missing}`] : [])];
  return {
    summary: parts.join(", "), needsTrial: state.ok + state.bad === 0, outOfTolerance: state.bad > 0,
    warn: state.ok + state.bad === 0 ? "Подтвердить готовность можно после первой пробы." : state.bad ? "Есть параметры вне допуска — станок не готов." : "",
  };
}

export function EquipmentSetupTrials({ task, recipe, canRecord, canConfirm, confirmBusy = false, onConfirm, changed, readyNote = "" }: {
  task: SetupTask; recipe: SetupRecipe | null; canRecord: boolean; canConfirm: boolean; confirmBusy?: boolean; onConfirm: (override?: string) => void; changed: () => void; readyNote?: string;
}) {
  const [rows, setRows] = useState<SetupTrial[]>([]), [loaded, setLoaded] = useState(false), [more, setMore] = useState(false);
  const [error, setError] = useState(""), [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState(false), [why, setWhy] = useState("");
  const [typed, setTyped] = useState<Record<string, string>>({}), [refused, setRefused] = useState<Record<string, string>>({});
  const attempts = useRef(new Map<string, string>());
  const parameters = checkedParameters(recipe);
  const active = task.status === "InProgress";
  useEffect(() => {
    let alive = true; setLoaded(false); setError("");
    equipmentSetupApi.trials(task.id).then(result => { if (alive) { setRows(result.items); setMore(result.items.length === result.limit); } }).catch(reason => { if (alive) setError(failureText(reason, "Не удалось загрузить пробы")); }).finally(() => { if (alive) setLoaded(true); });
    return () => { alive = false; };
  }, [task.id, task.version]);
  const latest = latestByLabel(rows);
  const state = readiness(parameters, rows), words = readinessText(state);
  const filled = parameters.filter(parameter => (typed[parameter.label] ?? "").trim() !== "");

  async function record() {
    if (busy || !filled.length) return;
    const problems: Record<string, string> = {};
    for (const parameter of filled) {
      const exact = plainNumber(typed[parameter.label]);
      if (exact === null) problems[parameter.label] = "Введите число";
      else if (Math.abs(Number(exact)) > TRIAL_MAX) problems[parameter.label] = "Не больше 1 000 000";
      else if (decimals(exact) > TRIAL_DECIMALS) problems[parameter.label] = `Не больше ${TRIAL_DECIMALS} знаков после запятой`;
    }
    setRefused(problems); setError("");
    if (Object.keys(problems).length) return;
    setBusy(true);
    let done = 0;
    try {
      for (const parameter of filled) {
        const exact = plainNumber(typed[parameter.label])!;
        const key = JSON.stringify([task.id, parameter.label, exact]);
        if (!attempts.current.has(key)) attempts.current.set(key, crypto.randomUUID());
        try {
          // Каждая проба двигает версию задания на единицу; тот же ключ при повторе не запишет её второй раз.
          await equipmentSetupApi.recordTrial({ ...task, version: task.version + done }, attempts.current.get(key)!, { label: parameter.label, value: exact, unit: parameter.unit || "—" });
        } catch (reason) {
          // Отказ остаётся на экране, пока наладчик не поправит: введённое не теряется, записанное уходит из полей.
          const text = failureText(reason, "Не удалось записать пробу");
          setRefused(current => ({ ...current, [parameter.label]: text })); setError(`${parameter.label}: ${text}`);
          return;
        }
        done += 1;
        setTyped(current => { const next = { ...current }; delete next[parameter.label]; return next; });
        attempts.current.delete(key);
      }
    } finally { setBusy(false); if (done) changed(); }
  }

  const verdictWord = (verdict: SetupTrial["verdict"] | undefined) => verdict === "ok" ? "В допуске" : verdict === "bad" ? "Вне допуска" : "нет в рецепте";
  const confirmLabel = words.outOfTolerance ? "Подтвердить готовность, несмотря на выход за допуск" : "Подтвердить готовность наладки";
  return <section className="setup-trials"><h3>Пробы по рецепту</h3>
    {error && <div className="error-banner" role="alert">{error} <button className="secondary small" disabled={busy} onClick={changed}>Обновить задание</button></div>}
    {!loaded ? <p className="empty">Загрузка проб…</p> : !parameters.length ? <p className="empty">В рецепте нет параметров с допуском. Допуск ± задают в рецепте — тогда пробы сверяются с ним.</p> : <>
      <div className="table-wrap"><table className="setup-trial-table"><thead><tr><th>Параметр</th><th className="num">Нужно</th><th className="num">Допуск ±</th><th>Ед.</th><th className="num">Получилось</th><th className="num">Отклонение</th><th>Итог</th>{canRecord && active && <th className="num">Новая проба</th>}</tr></thead>
        <tbody>{parameters.map(parameter => {
          const trial = latest.get(parameter.label.trim().toLowerCase()), verdict = trial?.verdict ?? null;
          const cell = { text: verdict ? verdictWord(verdict) : "не измерено", tone: verdict === "ok" ? "ok" : verdict === "bad" ? "bad" : "dash" };
          return <tr key={parameter.label}>
            <th scope="row">{parameter.label}</th><td className="num">{parameter.nominal.replace(".", ",")}</td><td className="num">{parameter.tolerance.replace(".", ",")}</td><td>{parameter.unit}</td>
            <td className="num">{trial ? trial.value.replace(".", ",") : <span className="dash">—</span>}</td>
            <td className={`num trial-${cell.tone}`}>{verdict ? showDeviation(trial?.deviation) : <span className="dash">—</span>}</td>
            <td className={`trial-${cell.tone}`}>{cell.text}</td>
            {canRecord && active && <td className="num"><input name={`trial-${parameter.label}`} aria-label={`Новая проба: ${parameter.label}`} aria-invalid={Boolean(refused[parameter.label])} autoComplete="off" inputMode="decimal" maxLength={40} value={typed[parameter.label] ?? ""} disabled={busy}
              onChange={event => { setTyped({ ...typed, [parameter.label]: event.target.value }); if (refused[parameter.label]) setRefused({ ...refused, [parameter.label]: "" }); }}
              onKeyDown={event => { if (event.key === "Enter") { event.preventDefault(); void record(); } }} />{refused[parameter.label] && <span className="trial-bad trial-note">{refused[parameter.label]}</span>}</td>}
          </tr>;
        })}</tbody></table></div>
      {canRecord && active && <div className="setup-trial-foot"><span className="muted">Допуск ± — из рецепта. В строке последняя проба по параметру, все пробы — в журнале ниже. Enter в поле записывает всё введённое.</span>
        <button className="primary" disabled={busy || !filled.length} onClick={() => void record()}>{busy ? "Записываю…" : filled.length ? `Записать пробы (${filled.length})` : "Записать пробы"}</button></div>}
    </>}
    {loaded && ["New", "InProgress", "Blocked"].includes(task.status) && <div className={`setup-ready${words.outOfTolerance ? " is-warn" : ""}`}>
      <div><div className="setup-ready-sum"><b>Готовность</b> · {words.summary}</div>{(words.warn || !active) && <div className={`setup-ready-why${words.outOfTolerance ? " trial-bad" : ""}`}>{!active ? "Подтвердить готовность можно во время наладки." : words.warn}</div>}</div>
      {canConfirm && !asking && <button className={words.outOfTolerance ? "secondary" : "primary"} disabled={confirmBusy || busy || !active || words.needsTrial}
        onClick={() => words.outOfTolerance ? setAsking(true) : onConfirm()}>{confirmLabel}</button>}
    </div>}
    {asking && active && words.outOfTolerance && <form className="setup-override" onSubmit={event => { event.preventDefault(); if (why.trim()) onConfirm(why.trim()); }}>
      <label>Причина выхода за допуск<input name="override-reason" autoComplete="off" required maxLength={300} value={why} disabled={confirmBusy} placeholder="Коротко: почему станок всё равно готов" onChange={event => setWhy(event.target.value)} /></label>
      <button className="primary" disabled={confirmBusy || !why.trim()}>Подтвердить с выходом за допуск</button>
      <button type="button" className="secondary" disabled={confirmBusy} onClick={() => setAsking(false)}>Не менять</button>
    </form>}
    {loaded && rows.length > 0 && <><h3 className="setup-journal-title">Журнал проб</h3>
      <div className="table-wrap"><table className="setup-trial-table"><thead><tr><th>Время</th><th>Параметр</th><th className="num">Получилось</th><th>Ед.</th><th className="num">Отклонение</th><th>Итог</th></tr></thead>
        <tbody>{rows.map(row => <tr key={row.id}>
          <td>{formatMoment(row.measured_at)}</td><td>{row.label}</td><td className="num">{row.value.replace(".", ",")}</td><td>{row.unit}</td>
          <td className={`num ${row.verdict ? (row.verdict === "ok" ? "trial-ok" : "trial-bad") : ""}`}>{row.verdict ? showDeviation(row.deviation) : "—"}</td>
          <td className={row.verdict ? (row.verdict === "ok" ? "trial-ok" : "trial-bad") : "dash"}>{verdictWord(row.verdict)}</td></tr>)}</tbody></table></div>
      {readyNote && <p className="setup-ready-note">{readyNote}</p>}
      {more && <button className="secondary" disabled={busy} onClick={async () => {
        setBusy(true); try { const next = await equipmentSetupApi.trials(task.id, rows.length); setRows([...rows, ...next.items]); setMore(next.items.length === next.limit); }
        catch (reason) { setError(failureText(reason, "Не удалось загрузить пробы")); } finally { setBusy(false); }
      }}>Показать ещё пробы</button>}</>}
  </section>;
}
