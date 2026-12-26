import { useEffect, useRef, useState } from "react";
import { ApiError, failureText, productionApi } from "./api";
import { DataTable, type DataColumn } from "./DataTable";
import { formatDateTime } from "./format";
import { PageWindow } from "./PageWindow";
import { StatusChip } from "./StatusChip";
import { useConfirmReason } from "./useConfirm";
import { isOver, VnaDeviations } from "./VnaDeviations";
import { DECISION_REASON, vnaControlApi, type VnaControlCandidate, type VnaControlPast, type VnaControlView, type VnaCurveAttempts, type VnaWaitingCurve } from "./vnaControlApi";

const byWhom = (at: string, who: string) => `${formatDateTime(at)}, ${who}`;
const portsText = (ports: string[]) => ports.map((port, index) => `порт ${index + 1} — ${port}`).join("; ");

/** Кто закрыл кривую, говорит следующее решение — новая кривая или смена перехода. */
const pastText = ({ what, number, by, reason, closed_by, closed_reason }: VnaControlPast) => what === "curve"
  ? `Кривая перехода ${number}. Утвердил ${by}: ${reason}` : `Переход ${number}. Назначил ${by}: ${reason}. Сменил ${closed_by}: ${closed_reason}`;

/** Уже второе подключение показывает, насколько оно отличается от первого: съёмку можно начинать заново, пока не понравится. Кто утверждает,
 *  должен это видеть. */
const attemptsText = ({ abandoned, disagreed, replaced }: VnaCurveAttempts) => [abandoned && `брошено незаконченными — ${abandoned}`,
  disagreed && `подключения разошлись — ${disagreed}`, replaced && `снято и переснято — ${replaced}`].filter(Boolean).join(", ");

/** Контрольный переход в карточке ВАЦ (СТО ФРАК-002, проект изм. 3, 14.1, 14.3, 14.4): чем проверяют этот ВАЦ каждую неделю, с какой кривой
 *  сравнивают и какая ждёт утверждения. Назначает, сменяет и утверждает суперадминистратор, с причиной; прежнее остаётся в истории.
 *  `onApproved` — утверждённая кривая пишет первую проверку в журнал ниже. */
export function InstrumentVnaControl({ instrumentId, refreshKey, onApproved }: { instrumentId: string; refreshKey: number; onApproved: () => void }) {
  const [view, setView] = useState<VnaControlView | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [busy, setBusy] = useState(false);
  const [picking, setPicking] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [askReason, reasonWindow] = useConfirmReason();
  const drafts = useRef(new Map<string, string>());   // набранное, пока сервер не принял
  const shownFor = useRef(instrumentId);
  shownFor.current = instrumentId;

  useEffect(() => {
    let active = true;
    setLoading(true); setError(""); setNotice("");
    vnaControlApi.get(instrumentId).then((result) => { if (active) setView(result); })
      .catch((reason) => {
        if (!active) return;
        if (reason instanceof ApiError && reason.status === 404) setView(null);   // прежний сервер этого раздела не знает
        else setError(failureText(reason, "Не удалось загрузить контрольный переход"));
      })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [instrumentId, refreshKey, attempt]);

  /** Решение с причиной; отказ — здесь же, набранная причина остаётся на следующий раз. */
  async function decide(key: string, reason: string, operation: () => Promise<VnaControlView>, done: string): Promise<boolean> {
    drafts.current.set(key, reason);
    setBusy(true); setError(""); setNotice("");
    try {
      const result = await operation();
      drafts.current.delete(key);
      if (shownFor.current === instrumentId) { setView(result); setNotice(done); }
      return true;
    } catch (failure) {
      if (shownFor.current !== instrumentId) return false;
      setError(failureText(failure, "Решение не записано"));
      // На экране могло быть уже не то, что в базе: следующая попытка — по тому, что есть.
      void vnaControlApi.get(instrumentId).then((fresh) => { if (shownFor.current === instrumentId) setView(fresh); }, () => undefined);
      return false;
    } finally { setBusy(false); }
  }

  async function approve(waiting: VnaWaitingCurve, seen: VnaControlView) {
    const reason = await askReason({
      title: "Утвердить эталонную кривую?",
      text: `С ней будут сравнивать переход ${seen.adapter?.number} каждую неделю. ${seen.curve ? "Прежняя кривая перестанет действовать. " : ""}${waiting.before && attemptsText(waiting.before) ? `Съёмок до этой: ${attemptsText(waiting.before)}. ` : ""}Третье подключение запишется в журнал первой проверкой по ней.`,
      action: "Утвердить", reason: { ...DECISION_REASON, placeholder: "например: первая кривая, меры 6650F27 в норме…", initial: drafts.current.get(waiting.series) },
    });
    if (reason !== null && await decide(waiting.series, reason, () => vnaControlApi.approve(instrumentId, waiting.series, reason, seen.curve),
      "Эталонная кривая утверждена: еженедельные проверки сравнивают с ней.")) onApproved();
  }

  async function appoint(candidate: VnaControlCandidate, seen: VnaControlView): Promise<boolean> {
    const reason = await askReason({
      title: seen.adapter ? `Сменить контрольный переход на ${candidate.number}?` : `Назначить ${candidate.number} контрольным переходом?`,
      text: seen.curve ? `Кривая перехода ${seen.adapter?.number} перестанет действовать: еженедельной проверки не будет, пока не снимут и не утвердят новую.`
        : "Дальше — снять его эталонную кривую на рабочем месте ВАЦ: без неё еженедельной проверки нет.",
      action: seen.adapter ? "Сменить" : "Назначить", reason: { ...DECISION_REASON, placeholder: "например: лучший из двух по КСВН, есть заводской паспорт…", initial: drafts.current.get(candidate.id) },
    });
    return reason !== null && decide(candidate.id, reason, () => vnaControlApi.appoint(instrumentId, candidate.id, reason, seen.adapter),
      `Контрольный переход — ${candidate.number}. Снимите его эталонную кривую на рабочем месте ВАЦ.`);
  }

  if (view ? !view.applicable : !loading && !error) return null;
  const { adapter, curve, waiting, appoint: may, approve: mayApprove, history } = view ?? { adapter: null, curve: null, waiting: null, appoint: null, approve: null, history: [] };
  const facts = adapter && [
    { label: "Переход", value: `${adapter.number} · ${adapter.name}` },
    { label: "Зав. №", value: adapter.serial_number },
    { label: "Назначен", value: byWhom(adapter.appointed_at, adapter.appointed_by) },
    { label: "Причина назначения", value: adapter.reason },
    ...(adapter.problems.length ? [{ label: "Проверять им нельзя", value: <span className="tone-danger">{adapter.problems.join("; ")}</span>, wide: true }] : []),
    ...(curve ? [
      { label: "Эталонная кривая", value: <>{curve.measured_at && `снята ${byWhom(curve.measured_at, curve.measured_by ?? "")} · `}
        <a href={productionApi.instrumentFileUrl(adapter.id, curve.file.id)} target="_blank" rel="noopener noreferrer" title={curve.file.name}>файл .s2p</a></> },
      { label: "Снята на разъёмах", value: portsText(curve.ports) },
      { label: "Утверждена", value: byWhom(curve.approved_at, curve.approved_by) },
      { label: "Причина утверждения", value: curve.reason },
    ] : [{ label: "Эталонная кривая", wide: true, value: <span className="tone-warn">{waiting ? "Ещё не утверждена" : "Ещё не снята: рабочее место ВАЦ → «Проверки ВАЦ» → «Снять кривую»"} — еженедельной проверки без неё нет</span> }]),
  ];
  return <section className="instrument-vna-control" aria-label="Контрольный переход" aria-busy={loading || busy}>
    <div className="instrument-card-section-head"><h3>Контрольный переход</h3>
      {view && !adapter && <StatusChip tone="warning">Не назначен</StatusChip>}
      {may?.refusal && <span className="muted-text">{may.refusal}</span>}
      {may && <button type="button" className="link-button instrument-section-link" disabled={busy || !may.allowed} onClick={() => setPicking(true)}>{adapter ? "Сменить…" : "Назначить…"}</button>}
    </div>
    {loading && !view && <p className="empty">Загрузка…</p>}
    {error && !picking && <div className="error-banner" role="alert">{error}</div>}
    {error && !view && !loading && <button type="button" className="secondary small" onClick={() => setAttempt((value) => value + 1)}>Повторить</button>}
    {notice && <div className="success-banner" role="status">{notice}</div>}
    {view && !adapter && <p className="muted-text">Переход 3,5 мм розетка – розетка, которым ВАЦ проверяют каждую неделю. Пока он не назначен, еженедельной проверки нет.</p>}
    {view && waiting && <div className="instrument-vna-waiting" role="group" aria-label="Кривая ждёт утверждения">
      <p><strong>{curve ? "Новая кривая ждёт утверждения" : "Кривая ждёт утверждения"}</strong> — снята {byWhom(waiting.measured_at, waiting.measured_by)}</p>
      <div className="instrument-bands-wrap"><VnaDeviations label="Подключения новой кривой" className="instrument-bands" rows={[
        { name: "Подключение 2 с первым", values: waiting.second }, { name: "Подключение 3 со средним первых двух", values: waiting.third },
        ...(waiting.change ? [{ name: "Новая кривая с действующей", values: waiting.change, note: isOver(waiting.change) ? "изменилась" : "как прежняя", mild: true }] : [])]} /></div>
      <p className="muted-text">Наибольшее отличие по полосе и предел в той же точке{view.limits_note && `. ${view.limits_note}`}</p>
      {waiting.before && (attemptsText(waiting.before) ? <p className="tone-warn">Съёмок до этой: {attemptsText(waiting.before)}.</p> : <p className="muted-text">Снята с первого раза.</p>)}
      {mayApprove && <div className="instrument-vna-decide">
        <button type="button" className="primary small" disabled={busy || !mayApprove.allowed || Boolean(waiting.problem)} onClick={() => void approve(waiting, view)}>Утвердить кривую…</button>
        {waiting.problem ? <span className="tone-warn">Сейчас нельзя: {waiting.problem}</span> : mayApprove.refusal && <span className="muted-text">{mayApprove.refusal}</span>}
      </div>}
    </div>}
    {facts && <dl className="instrument-facts">{facts.map((fact) => <div key={fact.label} className={"wide" in fact ? "wide" : undefined}><dt>{fact.label}</dt><dd>{fact.value}</dd></div>)}</dl>}
    {history.length > 0 && <div className="instrument-history">
      <button type="button" className="instrument-history-toggle" aria-expanded={historyOpen} onClick={() => setHistoryOpen((open) => !open)}>
        <span aria-hidden="true">{historyOpen ? "▾" : "▸"}</span> Прежние переходы и кривые · {history.length}</button>
      {historyOpen && history.map((past) => <p key={`${past.what}:${past.until}:${past.since}`}><span className="tnum">{formatDateTime(past.since)} – {formatDateTime(past.until)}</span> · {pastText(past)}</p>)}
    </div>}
    {picking && view && <CandidatesWindow instrumentId={instrumentId} adapter={adapter?.number} busy={busy} error={error} close={() => setPicking(false)}
      choose={async (candidate) => { if (await appoint(candidate, view)) setPicking(false); }} />}
    {reasonWindow}
  </section>;
}

function CandidatesWindow({ instrumentId, adapter, busy, error, close, choose }: {
  instrumentId: string; adapter?: string; busy: boolean; error: string; close: () => void; choose: (candidate: VnaControlCandidate) => Promise<void>;
}) {
  const [rows, setRows] = useState<VnaControlCandidate[] | null>(null);
  const [failure, setFailure] = useState("");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let active = true;
    setFailure("");
    vnaControlApi.candidates(instrumentId).then((result) => { if (active) setRows(result.candidates); })
      .catch((reason) => { if (active) setFailure(failureText(reason, "Не удалось загрузить переходы")); });
    return () => { active = false; };
  }, [instrumentId, attempt]);
  const columns: DataColumn<VnaControlCandidate>[] = [
    { key: "number", title: "№", value: (row) => row.number },
    { key: "name", title: "Переход", value: (row) => row.name, wrap: true, grow: true },
    { key: "serial", title: "Зав. №", value: (row) => row.serial_number },
    { key: "problems", title: "Почему нельзя", value: (row) => row.problems.join("; "), wrap: true,
      render: (row) => row.problems.length > 0 && <span className="tone-warn">{row.problems.join("; ")}</span> },
    { key: "action", title: "", value: () => "", export: false, render: (row) => row.current ? <span className="muted-text">назначен сейчас</span>
      : !row.problems.length && <button type="button" className="secondary small" disabled={busy} aria-label={`Назначить ${row.number}`} onClick={() => void choose(row)}>Назначить…</button> },
  ];
  const title = adapter ? "Сменить контрольный переход" : "Назначить контрольный переход";
  return <PageWindow label={title} size="l" close={close}><div className="panel instrument-window instrument-vna-candidates">
    <header className="page-head"><h2>{title}</h2><button type="button" className="secondary small" onClick={close}>Закрыть</button></header>
    {error && <div className="error-banner" role="alert">{error}</div>}
    {failure ? <div className="error-banner" role="alert">{failure} <button type="button" className="secondary small" onClick={() => setAttempt((value) => value + 1)}>Повторить</button></div>
      : <DataTable label="Переходы 3,5 мм розетка – розетка" rows={rows ?? []} columns={columns} rowKey={(row) => row.id} loading={!rows} compactBelow={20}
        emptyText="В реестре нет перехода 3,5 мм розетка – розетка. Укажите разъёмы в карточке перехода — он появится здесь." />}
  </div></PageWindow>;
}
