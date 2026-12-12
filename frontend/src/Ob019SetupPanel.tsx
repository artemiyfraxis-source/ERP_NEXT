import { useEffect, useMemo, useRef, useState } from "react";
import { ApiError, failureText } from "./api";
import { formatDate, formatMoment } from "./format";
import { PageWindow } from "./PageWindow";
import "./ob019Setup.css";
import { equipmentSetupApi, type Ob019Context, type Ob019Key, type Ob019Parameter, type Ob019LiveCard, type Ob019Proposal, type SetupViewer } from "./equipmentSetupApi";

/* Наладка ОБ.019 (владелец 18.11.2026): наладчик сначала видит, что стоит в станке, затем правит. ERP предлагает
   последний рецепт станка для провода (иначе номинал ЭТК), показывает живые значения ПЛК рядом и пишет каждую правку
   в журнал; «Сохранить версию» делает фактические значения новой версией рецепта. В станок эта часть не пишет. */

const LIVE_MS = 3000;
type Mode = "job" | "manual";

export function mmNumber(value: string | number | null | undefined): number | null {
  if (value === null || value === undefined) return null;
  const text = String(value).trim().replace(",", ".");
  if (!text) return null;
  const number = Number(text);
  return Number.isFinite(number) ? number : null;
}
/** Миллиметры как на пульте станка: два знака, запятая; пусто — «—». */
export function mm(value: string | number | null | undefined): string {
  const number = mmNumber(value);
  return number === null ? "—" : number.toFixed(2).replace(".", ",");
}
export function differs(a: string | number | null | undefined, b: string | number | null | undefined): boolean {
  const x = mmNumber(a), y = mmNumber(b);
  if (x === null || y === null) return false;
  return Math.abs(x - y) >= 0.005;
}
const linkToneOf = { ok: "success", warn: "warning", danger: "danger", info: "neutral", neutral: "neutral" } as const;
/** Скорости — 0…99 без единицы на пульте станка: так и пишем, чтобы у каждой строки была подпись величины. */
const SPEED_UNIT = "ед. 0–99";
const isSpeed = (key: string) => key.startsWith("speed_");
/** Геометрия — миллиметры с двумя знаками, скорость — целое. */
const show = (key: string, value: string | number | null | undefined) => isSpeed(key) ? (mmNumber(value) === null ? "—" : String(Math.round(mmNumber(value)!))) : mm(value);
const unitOf = (parameter: { key: string; unit: string }) => parameter.unit || (isSpeed(parameter.key) ? SPEED_UNIT : "");
const NOT_WRITTEN = "панель ничего не пишет в станок — значения вводятся на его пульте";

function useLive(machine: string) {
  const [card, setCard] = useState<Ob019LiveCard | null>(null), [error, setError] = useState("");
  const last = useRef<Ob019LiveCard | null>(null);
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined, controller: AbortController | null = null, stopped = false;
    const tick = async () => {
      if (stopped || document.visibilityState === "hidden") return;
      controller = new AbortController();
      let wait = LIVE_MS;
      try { const value = await equipmentSetupApi.ob019Live(machine, controller.signal); last.current = value; setCard(value); setError(""); }
      catch (reason) {
        if (controller.signal.aborted) return;
        // 404: моста станка в ERP ещё нет (или сервер без раздела «Станки») — спрашиваем реже.
        const missing = reason instanceof ApiError && reason.status === 404;
        if (missing) wait = LIVE_MS * 10;
        setCard(null); setError(missing ? "станок ещё не подключён к ERP" : failureText(reason, "нет связи с ERP"));
      }
      if (!stopped) timer = setTimeout(() => void tick(), wait);
    };
    const visible = () => { clearTimeout(timer); if (document.visibilityState === "hidden") controller?.abort(); else void tick(); };
    void tick();
    document.addEventListener("visibilitychange", visible);
    return () => { stopped = true; clearTimeout(timer); controller?.abort(); document.removeEventListener("visibilitychange", visible); };
  }, [machine]);
  return { card, error, lastCard: last.current };
}

export function Ob019SetupPanel({ machineId, viewer, close }: { machineId: string; viewer: SetupViewer; close: () => void }) {
  const [context, setContext] = useState<Ob019Context | null>(null), [error, setError] = useState(""), [notice, setNotice] = useState("");
  const [mode, setMode] = useState<Mode>("job"), [jobKey, setJobKey] = useState(""), [wire, setWire] = useState("");
  const [length, setLength] = useState(""), [quantity, setQuantity] = useState("");
  const [proposal, setProposal] = useState<Ob019Proposal | null>(null), [loading, setLoading] = useState(false);
  const [actual, setActual] = useState<Partial<Record<Ob019Key, string>>>({});
  const [journaled, setJournaled] = useState<Partial<Record<Ob019Key, string>>>({});
  const [savedAt, setSavedAt] = useState<Partial<Record<Ob019Key, string>>>({});
  const [busy, setBusy] = useState(false), [saveError, setSaveError] = useState("");
  const [failed, setFailed] = useState<Partial<Record<Ob019Key, string>>>({}), [speedsOpen, setSpeedsOpen] = useState(false);
  const request = useRef(0);
  const { card, error: liveError, lastCard } = useLive(machineId);
  const writable = viewer.writable;

  useEffect(() => {
    let alive = true;
    equipmentSetupApi.ob019Context(machineId).then(value => { if (alive) { setContext(value); if (!value.groups.length) setMode("manual"); } })
      .catch(reason => { if (alive) setError(failureText(reason, "Не удалось загрузить наладку ОБ.019")); });
    return () => { alive = false; };
  }, [machineId]);

  const job = context?.groups.find(item => item.key === jobKey) ?? null;
  const jobText = job ? `${job.number} · ${job.project} · ${job.wire} · ${mm(job.length_mm)} мм · ${job.quantity} шт` : "";
  const contextText = mode === "job" ? jobText : `вне проекта${quantity ? ` · ${quantity} шт` : ""}`;

  async function propose(query: { wire?: string; group_id?: string; length_mm?: string }) {
    const ticket = ++request.current;
    setLoading(true); setError(""); setNotice("");
    try {
      const value = await equipmentSetupApi.ob019Proposal(machineId, query);
      if (ticket !== request.current) return;
      const start = Object.fromEntries(value.values.map(item => [item.key, item.value === null ? "" : show(item.key, item.value)])) as Partial<Record<Ob019Key, string>>;
      setProposal(value); setActual(start); setJournaled(start); setSavedAt({}); setFailed({}); setSaveError("");
    } catch (reason) { if (ticket === request.current) { setProposal(null); setError(failureText(reason, "Не удалось получить предложение")); } }
    finally { if (ticket === request.current) setLoading(false); }
  }
  function pickJob(key: string) {
    setJobKey(key);
    const found = context?.groups.find(item => item.key === key);
    if (found) void propose({ group_id: found.group_id, length_mm: found.length_mm }); else setProposal(null);
  }
  function manual() {
    if (!wire) { setProposal(null); return; }
    void propose({ wire, length_mm: mmNumber(length) && mmNumber(length)! > 0 ? String(mmNumber(length)) : undefined });
  }

  const live = card?.live?.wire ?? null;
  const proposed = useMemo(() => Object.fromEntries((proposal?.values ?? []).map(item => [item.key, item])), [proposal]);

  async function journal(key: Ob019Key, value: string) {
    if (!writable || !proposal || !value.trim()) return;
    const number = mmNumber(value);
    if (number === null || number < 0) { setError(`${proposed[key]?.label ?? "Значение"}: нужно число не меньше нуля`); return; }
    const unchanged = mmNumber(journaled[key]) !== null && !differs(number, journaled[key] ?? null);
    if (unchanged) return;
    try {
      await equipmentSetupApi.ob019Correct(machineId, {
        parameter: key, actual: number.toFixed(2), proposed: proposed[key]?.value ?? null,
        live: live?.[key] === null || live?.[key] === undefined ? null : Number(live[key]).toFixed(2),
        wire: proposal.wire, context: contextText, quantity: mode === "manual" && mmNumber(quantity) ? Math.round(mmNumber(quantity)!) : null,
      });
      setJournaled(values => ({ ...values, [key]: mm(number) }));
      setSavedAt(values => ({ ...values, [key]: new Date().toISOString() }));
      setFailed(values => Object.fromEntries(Object.entries(values).filter(([name]) => name !== key)));
      setActual(values => ({ ...values, [key]: mm(number) }));
    } catch (reason) { const text = failureText(reason, "Правка не записана в журнал"); setError(text); setFailed(values => ({ ...values, [key]: text })); }
  }
  async function takeFromMachine() {
    if (!live || busy) return;
    setBusy(true);
    try {
      for (const parameter of context?.parameters ?? []) {
        const value = live[parameter.key];
        if (value === null || value === undefined) continue;
        if (mmNumber(actual[parameter.key]) === null || differs(value, actual[parameter.key] ?? null)) await journal(parameter.key, String(value));
      }
    } finally { setBusy(false); }
  }
  async function saveVersion() {
    if (!proposal || busy) return;
    setBusy(true); setError(""); setNotice(""); setSaveError("");
    try {
      const values = Object.fromEntries((context?.parameters ?? []).filter(item => item.in_recipe).map(item => [item.key, String(mmNumber(actual[item.key]) ?? "")]));
      const saved = await equipmentSetupApi.ob019SaveVersion(machineId, {
        ...proposal.publish, wire: proposal.wire, values, context: contextText,
        etk_strip_front_mm: proposal.etk?.strip_front_mm ?? null, etk_strip_back_mm: proposal.etk?.strip_back_mm ?? null,
      });
      setNotice(`Версия ${saved.version} сохранена: ${saved.title}. В следующий раз предложение начнётся с неё.`);
      setProposal(value => value ? { ...value, recipe: { recipe_id: saved.recipe_id, version: saved.version, title: saved.title, created_at: saved.created_at, source: "" }, publish: { recipe_id: saved.recipe_id, expected_version: saved.version } } : value);
    } catch (reason) { setSaveError(failureText(reason, "Не удалось сохранить версию")); }
    finally { setBusy(false); }
  }

  function linkStrip() {
    if (!card) {
      const seen = lastCard?.reported_at ? `Последний сигнал: ${formatMoment(lastCard.reported_at)}` : "Сигнала ещё не было";
      return { tone: "danger", title: "Нет связи со станком", state: seen, time: "",
        note: `${liveError && !/^нет связи/i.test(liveError) ? `${liveError[0].toUpperCase()}${liveError.slice(1)}. ` : ""}Значения станка не показываются; предложение и журнал правок работают. ${NOT_WRITTEN[0].toUpperCase()}${NOT_WRITTEN.slice(1)}.` };
    }
    const seen = card.reported_at ? `сигнал ${formatMoment(card.reported_at)}` : "сигнала ещё не было";
    if (linkOk) return { tone: "success", title: "На связи", state: card.live?.state.text ?? "", time: seen,
      note: `${running ? "Станок работает: его значения меняются на ходу, берите их после остановки. " : ""}${NOT_WRITTEN[0].toUpperCase()}${NOT_WRITTEN.slice(1)}.` };
    const code = card.link.code;
    return { tone: linkToneOf[card.link.tone], title: code === "port_busy" ? "Станок занят на своём ПК" : card.link.tone === "danger" ? "Нет связи со станком" : "Нет данных со станка",
      state: card.link.text, time: seen, note: `Последние значения станка показаны серым. ${NOT_WRITTEN[0].toUpperCase()}${NOT_WRITTEN.slice(1)}.` };
  }
  // Скорости необязательны (сервер сохраняет рецепт и без них): требуем только геометрию — иначе версия не сохранялась бы никогда.
  const missing = (context?.parameters ?? []).filter(item => item.in_recipe && !isSpeed(item.key) && mmNumber(actual[item.key]) === null);
  const linkOk = card?.link.code === "ok";
  const stale = Boolean(card) && !linkOk;
  // Что показать в колонке «В станке»: живое; без связи — последнее известное, серым и с временем. Решения о записи берут `live`.
  const view = card ?? lastCard, shown = view?.live?.wire ?? null;
  const running = linkOk && /работает|режет/i.test(card?.live?.state.text ?? "");
  const link = linkStrip();
  const source = !proposal ? "" : proposal.recipe ? `рецепт «${proposal.recipe.title}», версия ${proposal.recipe.version} от ${formatDate(proposal.recipe.created_at)}`
    : proposal.etk ? "номинал ЭТК — рецепта для этого провода ещё нет" : "рецепта для этого провода ещё нет";

  const parameters = context?.parameters ?? [];
  const geometry = parameters.filter(item => !isSpeed(item.key)), speeds = parameters.filter(item => isSpeed(item.key));
  const speedsInRecipe = speeds.filter(item => proposed[item.key]?.value !== null && proposed[item.key]?.value !== undefined).length;
  const showLive = shown !== null;
  const row = (parameter: Ob019Parameter) => {
    const offer = proposed[parameter.key], machine = shown?.[parameter.key] ?? null;
    const off = linkOk && differs(machine, offer?.value ?? null), changed = differs(actual[parameter.key] ?? null, offer?.value ?? null);
    const hasOffer = offer?.value !== null && offer?.value !== undefined, speed = isSpeed(parameter.key);
    const typedText = actual[parameter.key] ?? "";
    const pending = typedText.trim() !== "" && (mmNumber(journaled[parameter.key]) === null || differs(typedText, journaled[parameter.key] ?? null));
    const failure = failed[parameter.key];
    return <tr key={parameter.key} className={failure ? "ob019-failed" : off || changed ? "ob019-diff" : undefined}>
      <th scope="row" title={`Регистр станка ${parameter.register}`}>{parameter.label}</th>
      <td className="unit">{unitOf(parameter)}</td>
      <td className="num">{show(parameter.key, offer?.value)}</td>
      <td className={hasOffer || speed || !parameter.in_recipe ? "muted" : "tone-warn"}>{hasOffer ? offer?.source : speed ? "нет в рецепте" : offer?.source}</td>
      {showLive && <td className={`num live-col${off ? " tone-warn" : ""}${stale || !card ? " stale" : ""}`} title={off ? "Отличается от предложения" : undefined}>{off ? "≠ " : ""}{show(parameter.key, machine)}</td>}
      <td className="num"><input aria-label={`${parameter.label}, фактически`} name={parameter.key} inputMode="decimal" autoComplete="off"
        className={failure ? "ob019-failed-input" : changed ? "ob019-changed" : undefined} aria-invalid={failure ? true : undefined} disabled={!writable || busy} value={typedText}
        onChange={event => setActual(values => ({ ...values, [parameter.key]: event.target.value }))}
        onBlur={event => void journal(parameter.key, event.target.value)}
        onKeyDown={event => { if (event.key === "Enter") void journal(parameter.key, (event.target as HTMLInputElement).value); }} /></td>
      <td className={failure ? "tone-danger" : "muted"}>{failure ? `не записано в журнал: ${failure}` : pending ? "введено, ещё не записано" : savedAt[parameter.key] ? `правка записана ${formatMoment(savedAt[parameter.key]!)}` : "—"}</td>
    </tr>;
  };

  return <PageWindow label="Наладка ОБ.019" close={() => { if (!busy) close(); }} size="table"><div className="panel equipment-setup ob019-setup">
    <div className="page-head"><h2>{context?.machine.inventory_number || "ОБ.019"} · наладка резки и зачистки</h2><button className="secondary" disabled={busy} onClick={close}>Закрыть</button></div>
    {error && <p className="error-banner" role="alert">{error}</p>}
    {notice && <p className="success-banner" role="status">{notice}</p>}
    {!context ? !error && <p className="empty">Загрузка наладки…</p> : <>
      <div className={`ob019-link`} data-tone={link.tone} role="status" aria-live="polite">
        <h3 className="ob019-link-title">{link.title}</h3><span className="ob019-link-state">{link.state}</span><span className="ob019-link-time">{link.time}</span>
        <p className="ob019-link-note">{link.note}</p>
      </div>
      <div className="ob019-bar">
        <div className="seg-tabs" role="radiogroup" aria-label="Откуда задание">
          {([["job", "По заданию резки"], ["manual", "Вне проекта"]] as Array<[Mode, string]>).map(([value, label]) =>
            <button key={value} type="button" role="radio" aria-checked={mode === value} className={mode === value ? "on" : undefined}
              onClick={() => { if (mode !== value) { setMode(value); setProposal(null); setJobKey(""); } }}>{label}</button>)}
        </div>
      </div>
      {mode === "job" ? <div className="setup-grid ob019-pick">
        <label className="setup-wide">Задание резки (группа · проект · провод · длина · количество)
          <select name="job" value={jobKey} disabled={loading} onChange={event => pickJob(event.target.value)}>
            <option value="">{context.groups.length ? "Выберите задание" : "Нет открытых групп резки провода на площадке"}</option>
            {context.groups.map(item => <option key={item.key} value={item.key}>{`${item.number} · ${item.project} · ${item.wire} · ${mm(item.length_mm)} мм · ${item.quantity} шт`}</option>)}
          </select></label>
      </div> : <form className="setup-grid ob019-pick" onSubmit={event => { event.preventDefault(); manual(); }}>
        <label>Провод<select name="wire" value={wire} disabled={loading} onChange={event => setWire(event.target.value)}>
          <option value="">Выберите провод</option>
          {context.wires.map(item => <option key={item.label} value={item.label}>{item.label}{item.has_recipe ? " · есть рецепт" : ""}</option>)}
        </select></label>
        <label>Длина провода, мм<input name="length" inputMode="decimal" autoComplete="off" value={length} disabled={loading} onChange={event => setLength(event.target.value)} /></label>
        <label>Количество, шт<input name="quantity" inputMode="numeric" autoComplete="off" value={quantity} disabled={loading} onChange={event => setQuantity(event.target.value.replace(/\D/g, ""))} /></label>
        <div className="setup-actions ob019-pick-action"><button className="primary" disabled={!wire || loading}>Показать предложение</button></div>
      </form>}
      {loading && <p className="empty">Загрузка предложения…</p>}
      {proposal && !loading && <section>
        <p className="ob019-source"><strong>{proposal.wire}</strong> · предложение: {source}</p>
        <div className="table-wrap"><table className="ob019-table">
          <colgroup><col /><col className="c-unit" /><col className="c-num" /><col className="c-src" />{showLive && <col className="c-live" />}<col className="c-num" /><col className="c-log" /></colgroup>
          <thead><tr><th scope="col">Параметр</th><th scope="col">Ед.</th><th scope="col" className="num">Предложение</th><th scope="col">Откуда</th>
            {showLive && <th scope="col" className="num">В станке<small className="muted">{linkOk ? "сейчас" : view?.reported_at ? `на ${formatMoment(view.reported_at)}` : "устарело"}</small></th>}
            <th scope="col" className="num">Фактически</th><th scope="col">Журнал</th></tr></thead>
          <tbody>
            {geometry.map(row)}
            {speeds.length > 0 && <tr className="ob019-group"><td colSpan={showLive ? 7 : 6}>
              <button type="button" className="ob019-group-toggle" aria-expanded={speedsOpen} onClick={() => setSpeedsOpen(open => !open)}>
                <span aria-hidden="true">{speedsOpen ? "▾" : "▸"}</span> Скорости станка ({speeds.length})
                <span className="muted">· {speedsInRecipe ? `в рецепте заданы ${speedsInRecipe} из ${speeds.length}` : "в рецепте не заданы, ввод по желанию"}</span></button></td></tr>}
            {speedsOpen && speeds.map(row)}
          </tbody>
        </table></div>
        <p className="muted ob019-hint">≠ — значение станка отличается от предложения.</p>
        <div className="ob019-actions">
          {writable && <div className="ob019-action">
            <button className="secondary" disabled={busy || !live} onClick={() => void takeFromMachine()}>Взять значения со станка</button>
            {!busy && !live && <p className="ob019-reason">{card ? "Станок не передал значений — брать нечего." : "Нет связи со станком — брать нечего."}</p>}</div>}
          {writable && viewer.can_assign && <div className="ob019-action">
            <button className="primary" disabled={busy || missing.length > 0} onClick={() => void saveVersion()}>{busy ? "Сохраняю…" : `Сохранить версию ${proposal.publish.expected_version + 1}`}</button>
            {!busy && missing.length > 0 && <p className="ob019-reason">{`Версию ${proposal.publish.expected_version + 1} нельзя сохранить: не заданы ${missing.map(item => item.label.toLowerCase()).join(", ")}.`}</p>}
            {saveError && <p className="ob019-reason" role="alert">{`Версия не сохранена: ${saveError}. Введённые значения остались в таблице.`}</p>}</div>}
          {writable && !viewer.can_assign && <p className="ob019-reason">Версию рецепта сохраняет мастер площадки</p>}
          {!writable && <p className="ob019-reason">У вас доступ только на просмотр: ввод значений закрыт.</p>}
        </div>
      </section>}
    </>}
  </div></PageWindow>;
}
