import { useEffect, useState } from "react";
import { failureText, instrumentConcessionApi, type InstrumentConcessionState } from "./api";
import { formatDateTime, formatDay, formatNumber } from "./format";

const ghz = (value: number | null | undefined) => value === null || value === undefined ? "" : formatNumber(value, { digits: 2 });
const vswr = (value: number | null | undefined) => value === null || value === undefined ? "" : formatNumber(value, { digits: 3 });

/** «Применение» в карточке СИ: диапазон по замеру, на каком порту ВАЦ стояли стороны, и «Допустить с отклонением…»
 *  (решение администратора; замер и его вывод не меняются). */
export function InstrumentConcession({ instrumentId, refreshKey }: { instrumentId: string; refreshKey: number }) {
  const [state, setState] = useState<InstrumentConcessionState | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [open, setOpen] = useState(false);
  const [fmax, setFmax] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");

  useEffect(() => {
    let active = true;
    setLoading(true); setError("");
    instrumentConcessionApi.get(instrumentId).then((result) => { if (active) setState(result); })
      .catch((reason) => { if (active) setError(failureText(reason, "Не удалось загрузить применение СИ")); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [instrumentId, refreshKey]);

  const value = Number(fmax.replace(",", "."));
  const valid = fmax.trim() !== "" && Number.isFinite(value) && value > 0;
  useEffect(() => {
    if (!open || !valid) return;
    let active = true;
    const timer = window.setTimeout(() => {
      instrumentConcessionApi.get(instrumentId, value).then((result) => { if (active) setState(result); })
        .catch((reason) => { if (active) setError(failureText(reason, "Не удалось проверить границу допуска")); });
    }, 250);
    return () => { active = false; window.clearTimeout(timer); };
  }, [instrumentId, open, valid, value]);

  if (!state && !loading && !error) return null;
  // Nothing measured and no two sides to tell apart (a VNA, a tool): the card needs no «Применение».
  if (state && !error && !state.measured && !state.unrecorded && !state.orientation && !state.active) return null;
  const measured = state?.measured;
  const preview = open && valid && state?.preview?.fmax_ghz === value ? state.preview : null;

  async function act(action: () => Promise<InstrumentConcessionState>, done: string) {
    setBusy(true); setError(""); setNotice("");
    try {
      setState(await action());
      setNotice(done); setOpen(false); setFmax("");
    } catch (reason) {
      setError(failureText(reason, "Не удалось сохранить решение"));
    } finally {
      setBusy(false);
    }
  }

  return <section className="instrument-concession" aria-label="Применение СИ" aria-busy={loading}>
    <h3>Применение</h3>
    {loading && !state && <p className="empty">Загрузка…</p>}
    {error && <div className="error-banner" role="alert">{error}</div>}
    {notice && <div className="success-banner" role="status">{notice}</div>}
    {state && <dl className="instrument-concession-facts">
      {measured && <><dt>По замеру {formatDay(measured.measured_on)}</dt><dd>{measured.range_line}</dd></>}
      {!measured && state.unrecorded && <><dt>Замер {formatDay(state.unrecorded.measured_on)}</dt>
        <dd>{state.unrecorded.range_line} <span className="tone-warn">— не записан в карточку</span></dd></>}
      {!measured && !state.unrecorded && <><dt>Замер</dt><dd className="muted-text">не проведён</dd></>}
      {measured?.norm && <><dt>Норма</dt><dd>{measured.norm}</dd></>}
      {state.active && <><dt>Допуск</dt><dd>
        <strong className={state.active.current ? "tone-ok" : "tone-neutral"}>{state.active.line}</strong>
        <span className="muted-text"> · {state.active.granted_by}, {formatDateTime(state.active.granted_at)}</span>
        {!state.active.current && <span className="tone-warn"> — не действует: в карточке новый замер. Решение владельца относится к прежнему замеру — отзовите или выдайте заново</span>}
      </dd></>}
      {state.ports && <><dt>Порты ВАЦ</dt><dd>{state.ports}</dd></>}
      {state.orientation && <><dt>Подключение</dt><dd>{state.orientation}
        {state.orientation_mark && <span className="tone-warn"> · стороны одинаковые — отметьте сторону 1 точкой маркера</span>}</dd></>}
    </dl>}
    {state?.can_grant && measured && <div className="form-actions">
      {!state.active && !open && <button type="button" className="secondary small" disabled={busy}
        onClick={() => { setOpen(true); setNotice(""); }}>Допустить с отклонением…</button>}
      {state.active && <button type="button" className="secondary small" disabled={busy}
        onClick={() => { if (window.confirm("Отозвать допуск? Применение вернётся к результату замера.")) void act(() => instrumentConcessionApi.withdraw(instrumentId), "Допуск отозван"); }}>
        Отозвать допуск</button>}
    </div>}
    {open && state?.can_grant && <form className="instrument-concession-form" onSubmit={(event) => {
      event.preventDefault();
      if (preview?.allowed) void act(() => instrumentConcessionApi.grant(instrumentId, value), `Допущен до ${ghz(value)} ГГц`);
    }}>
      <label>Допустить до, ГГц<input inputMode="decimal" autoFocus value={fmax} onChange={(event) => setFmax(event.target.value)}
        placeholder={measured ? ghz(Math.min(measured.top_ghz, 18)) : ""} /></label>
      <p className="muted-text">Превышение нормы — не больше +{formatNumber(state.margin, { digits: 2 })} по КСВН; выше этой частоты точки не учитываются.</p>
      {preview && !preview.allowed && <p className="warning-inline" role="alert">{preview.refusal}</p>}
      {preview?.allowed && <p className="instrument-concession-preview">
        Худшая точка: КСВН {vswr(preview.worst_vswr)} на {ghz(preview.worst_vswr_ghz)} ГГц
        {preview.norm_at_worst ? ` при норме ≤ ${vswr(preview.norm_at_worst)}` : ""}
        {(preview.excess ?? 0) > 0 ? `; наибольшее превышение +${vswr(preview.excess)} на ${ghz(preview.excess_ghz)} ГГц` : ""}
        ; потери ≤ {formatNumber(preview.max_loss_db ?? 0, { digits: 3 })} дБ на {ghz(preview.max_loss_ghz)} ГГц
      </p>}
      <div className="form-actions">
        <button type="submit" className="primary small" disabled={busy || !preview?.allowed}>{valid ? `Допустить до ${ghz(value)} ГГц` : "Допустить"}</button>
        <button type="button" className="secondary small" disabled={busy} onClick={() => { setOpen(false); setFmax(""); }}>Отмена</button>
      </div>
    </form>}
  </section>;
}
