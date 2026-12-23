import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import {
  failureText, getSto, getTdNormcontrol, getTdPrintModel, resnapshotTdIssue, setTdIssueStatus, tdFindingsOf,
} from "./api";
import { formatDay } from "./format";
import { PageWindow } from "./PageWindow";
import { useCanPrint } from "./rights";
import { getTdKit } from "./tdKitApi";
import { openRouteSheetPrint, openStoPrint, openTdKitPrint } from "./tdPrint";
import { TD_SYSTEM_ACTOR, type RouteSheetOptions, type TdFinding, type TdIssue } from "./tdTypes";
import { TdIssueWindow } from "./TdIssueWindow";
import "./TdIssues.css";
import "./TdIssuesPanel.css";

const BLOCKED_TIP = "Есть замечания, которые блокируют: исправьте их и повторите";
/** Сколько выпусков таблица показывает целиком; длиннее — аннулированные сворачиваются в «История выпусков · N». */
export const TD_HISTORY_FOLD_AFTER = 3;

/** Замечания, которые правятся по коду операции (раздел СТО, разряд в БД.ОП): у них код — серой припиской. */
const CODE_FINDINGS = new Set(["no_sto_section", "grade_missing"]);

/** Код операции из ключа замечания («код::разъём::сторона») — серой припиской после русского текста. */
function findingCode(finding: TdFinding): string {
  if (!CODE_FINDINGS.has(finding.code)) return "";
  const code = (finding.operation_key ?? "").split("::")[0].trim();
  return code && !finding.text.includes(code) ? code : "";
}

/** Сводка нормоконтроля одной строкой; список раскрыт сам, только если есть блокирующие — иначе не теснит ЭТК. */
function FindingsList({ findings }: { findings: TdFinding[] }) {
  if (!findings.length) return null;
  const blocking = findings.filter((finding) => finding.severity === "blocking").length;
  return <details className="td-findings-box" open={blocking > 0 || undefined}>
    <summary>Нормоконтроль: блокирующих {blocking}, предупреждений {findings.length - blocking}</summary>
    <ul className="td-findings" aria-label="Замечания нормоконтроля">
      {findings.map((finding, index) => {
        const code = findingCode(finding);
        return <li key={`${finding.code}-${finding.operation_key ?? ""}-${index}`}
          className={finding.severity === "blocking" ? "td-finding-blocking" : "td-finding-warning"}>
          {finding.severity === "blocking" && <strong>блокирует</strong>} {finding.text}
          {code && <span className="td-finding-op-code">{code}</span>}
        </li>;
      })}
    </ul>
  </details>;
}

/** Шапка окна: название и × справа (Esc закрывает PageWindow). */
function WindowHead({ title, close }: { title: string; close: () => void }) {
  return <div className="td-head"><h2>{title}</h2>
    <button type="button" className="td-x" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={close}>×</button></div>;
}

/** Сопроводительный лист: серийный номер, партия и количество вводятся перед печатью. */
function RouteSheetWindow({ close, onPrint }: { close: () => void; onPrint: (options: RouteSheetOptions) => void }) {
  const [serial, setSerial] = useState("");
  const [batch, setBatch] = useState("");
  const [qty, setQty] = useState("");
  const submit = (event: FormEvent) => { event.preventDefault(); onPrint({ serial: serial.trim(), batch: batch.trim(), qty: qty.trim() }); close(); };
  return <PageWindow label="Сопроводительный лист" size="s" close={close}>
    <form className="panel td-form" onSubmit={submit}>
      <WindowHead title="Сопроводительный лист" close={close} />
      <div className="td-form-top">
        <label>Заводской номер<input value={serial} onChange={(event) => setSerial(event.target.value)} /></label>
        <label>Партия<input value={batch} onChange={(event) => setBatch(event.target.value)} /></label>
        <label>Количество<input value={qty} inputMode="numeric" onChange={(event) => setQty(event.target.value)} /></label>
      </div>
      <div className="td-window-actions">
        <button type="button" className="secondary" onClick={close}>Отмена</button>
        <button type="submit" className="primary">Печать</button>
      </div>
    </form>
  </PageWindow>;
}

/** Номер изменения следующего выпуска: max по всем выпускам карты + 1, аннулированные тоже (td_issues.TdIssue.open). */
function nextChangeNo(list: TdIssue[]): number {
  return list.reduce((top, item) => Math.max(top, item.change_no), -1) + 1;
}

/** Действующего выпуска у карты не было (все аннулированы, не дойдя до утверждения), а следующий всё равно —
 *  изменение с извещением: говорим об этом прямо. */
const neverReleasedText = (next: number) =>
  `Действующего выпуска ещё не было. Следующий выпуск будет оформлен как изменение № ${next} с извещением — так устроена нумерация.`;

/** Подтверждение аннулирования — окно ERP: что произойдёт и как потом выпустить комплект заново. `everApproved` — у карты
 *  был утверждённый выпуск; `nextChange` — номер изменения следующего выпуска. */
function AnnulWindow({ issue, busy, everApproved, nextChange, close, onAnnul }: {
  issue: TdIssue; busy: boolean; everApproved: boolean; nextChange: number; close: () => void; onAnnul: () => void;
}) {
  const title = `Аннулировать выпуск ${issue.designations.vtd}${issue.change_no ? `, изм. ${issue.change_no}` : ""}?`;
  return <PageWindow label="Аннулировать выпуск" size="s" close={close}>
    <div className="panel td-form">
      <WindowHead title={title} close={close} />
      <p>{issue.status === "active"
        ? "Действующий комплект ТД перестанет действовать. Выпустить его заново можно извещением об изменении."
        : "Проект выпуска уйдёт в аннулированные и в лист регистрации изменений не попадёт."}</p>
      {issue.status !== "active" && !everApproved && <p>{neverReleasedText(nextChange)}</p>}
      <div className="td-window-actions">
        <button type="button" className="secondary" disabled={busy} onClick={close}>Отмена</button>
        <button type="button" className="primary danger" disabled={busy} onClick={onAnnul}>Аннулировать выпуск</button>
      </div>
    </div>
  </PageWindow>;
}

/** Блок «Комплект ТД (ЕСТД)» экрана ЭТК: выпуски комплекта, нормоконтроль, смена статуса и печать.
 *  Из любого состояния есть путь к действующему комплекту: нет выпусков — «Новый выпуск»; все аннулированы или ЭТК
 *  ушла вперёд действующего — «Оформить извещение»; черновик ЭТК — выпуск только после «Выдать ЭТК».
 *  `revision` — ревизия ЭТК у экрана: выдача или новая ревизия (автоматический выпуск) перечитывают блок. */
export function TdIssuesPanel({ cardId, canEdit, revision }: { cardId: string; canEdit: boolean; revision?: number }) {
  const [issues, setIssues] = useState<TdIssue[] | null>(null);
  const [etkIssued, setEtkIssued] = useState(false);
  const [selectedId, setSelectedId] = useState("");
  const [findings, setFindings] = useState<TdFinding[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState<{ issue: TdIssue | null } | null>(null);
  const [routeSheet, setRouteSheet] = useState(false);
  const [annulling, setAnnulling] = useState<TdIssue | null>(null);
  const [historyOpen, setHistoryOpen] = useState(false);
  // Ответ по прежней карте, пришедший после перехода на другую, не пишется в блок (techcards2:M1).
  const cardRef = useRef(cardId);
  cardRef.current = cardId;

  const load = useCallback(async (focusId?: string) => {
    try {
      const kit = await getTdKit(cardId);
      if (cardRef.current !== cardId) return;
      const list = Array.isArray(kit?.issues) ? kit.issues : [];
      setIssues(list);
      setEtkIssued(Boolean(kit?.etk_issued));
      setSelectedId((current) => focusId ?? (list.some((item) => item.id === current) ? current : defaultIssue(list)?.id ?? ""));
    } catch (reason) {
      if (cardRef.current !== cardId) return;
      setError(failureText(reason, "Комплект ТД не загружен")); setIssues([]);
    }
  }, [cardId]);
  useEffect(() => {
    setIssues(null); setSelectedId(""); setError(""); setHistoryOpen(false);
  }, [cardId]);
  useEffect(() => { void load(); }, [load, revision]);

  const selected = issues?.find((item) => item.id === selectedId) ?? null;
  const selectedKey = selected ? `${selected.id}:${selected.version}` : "";
  useEffect(() => {
    if (!selected) { setFindings([]); return; }
    let live = true;
    void getTdNormcontrol(selected.id).then((result) => { if (live) setFindings(result.findings); }).catch(() => { if (live) setFindings([]); });
    return () => { live = false; };
  }, [selectedKey]); // eslint-disable-line react-hooks/exhaustive-deps

  const list = issues ?? [];
  const blocking = findings.some((item) => item.severity === "blocking");
  const activeIssue = list.find((item) => item.status === "active") ?? null;
  const openIssue = list.find((item) => item.status === "draft" || item.status === "signing") ?? null;
  // Сервер откроет выпуск, только если ЭТК выдана и выпуска в работе нет (td_issues.TdIssue.open).
  const canStart = canEdit && etkIssued && !openIssue;
  // Выпуск в работе, снятый с черновика ЭТК до правила «только с выданной ревизии» (ревизия 0): подписать и пересъёмку
  // при невыданной ЭТК сервер отклонит (422) — кнопки скрыты, при выдаче ЭТК снимок обновит автоматический выпуск.
  const fromDraft = openIssue && openIssue.etk_revision < 1 ? openIssue : null;
  const staleOpen = openIssue && etkIssued && openIssue.etk_revision < openIssue.current_etk_revision ? openIssue : null;
  const everApproved = list.some((item) => Boolean(item.approved_at));
  const nextChange = nextChangeNo(list);

  const { shown, folded } = foldHistory(list, historyOpen);

  async function act(work: () => Promise<TdIssue>) {
    if (busy) return;
    setBusy(true); setError("");
    try {
      const updated = await work();
      await load(updated.id);
    } catch (reason) {
      const blockedBy = tdFindingsOf(reason);
      if (blockedBy.length) { setFindings(blockedBy); setError("Действие заблокировано замечаниями нормоконтроля."); }
      else setError(failureText(reason, "Действие не выполнено"));
    } finally { setBusy(false); }
  }
  const move = (issue: TdIssue, to: "signing" | "draft" | "active" | "annulled") => void act(() => setTdIssueStatus(issue.id, issue.version, to));

  async function printWith(open: (model: Awaited<ReturnType<typeof getTdPrintModel>>) => void) {
    if (!selected || busy) return;
    setBusy(true); setError("");
    try { open(await getTdPrintModel(selected.id)); }
    catch (reason) { setError(failureText(reason, "Печать не открыта")); }
    finally { setBusy(false); }
  }
  async function printSto() {
    setError("");
    try {
      // СТО-001 и СТО-003 одним листом печати; нет СТО-003 на сервере — только основной.
      const [main, coax] = await Promise.all([getSto(), getSto("003").catch(() => null)]);
      openStoPrint(coax ? [main, coax] : main);
    }
    catch (reason) { setError(failureText(reason, "СТО не открыты")); }
  }
  function toggleHistory() {
    const next = !historyOpen;
    setHistoryOpen(next);
    if (!next && selected?.status === "annulled" && !foldHistory(list, false).shown.includes(selected)) setSelectedId(defaultIssue(list)?.id ?? "");
  }

  const canPrint = useCanPrint();
  const mutable = selected && canEdit;
  const noticeButton = canStart && <button type="button" className="primary small" onClick={() => setForm({ issue: null })}>Оформить извещение</button>;
  return <section className="td-panel" aria-label="Комплект ТД (ЕСТД)">
    <div className="td-head">
      <strong className="td-title">Комплект ТД (ЕСТД)</strong>
      {canStart && issues && list.length === 0 && <button type="button" className="primary small" onClick={() => setForm({ issue: null })}>Новый выпуск</button>}
      {canPrint && <button type="button" className="secondary small td-sto" onClick={() => void printSto()}>Печать СТО</button>}
    </div>
    {issues && !etkIssued && !activeIssue && !openIssue && <div className="empty" role="status">
      Комплект ТД выпускается с выданной ЭТК: сначала «Выдать ЭТК».</div>}
    {issues && etkIssued && list.length === 0 && !error && <div className="empty">Комплект ТД ещё не выпущен — нажмите «Новый выпуск».</div>}
    {etkIssued && list.length > 0 && !activeIssue && !openIssue && <div className="warning-inline td-changes" role="status">
      <span>{everApproved
        ? "Действующего комплекта ТД нет: все выпуски аннулированы. Выпустите комплект заново извещением об изменении."
        : neverReleasedText(nextChange)}</span>
      {noticeButton}
    </div>}
    {activeIssue?.has_changes && !openIssue && <div className="warning-inline td-changes" role="status">
      <span>ЭТК изменилась (ревизия {activeIssue.current_etk_revision}), действующий комплект — ревизия {activeIssue.etk_revision}. Оформите извещение об изменении.</span>
      {noticeButton}
    </div>}
    {fromDraft && !etkIssued && <div className="warning-inline td-changes" role="status">
      <span>Выпуск снят с черновика ЭТК: выдайте ЭТК — снимок обновится сам.</span>
    </div>}
    {staleOpen && <div className="warning-inline td-changes" role="status">
      <span>Выпуск в работе снят с ревизии ЭТК {staleOpen.etk_revision}, ЭТК — ревизия {staleOpen.current_etk_revision}: {staleOpen.status === "signing" ? "верните его в проект и обновите снимок ЭТК" : "обновите снимок ЭТК"}.</span>
    </div>}
    {error && <div className="error-banner" role="alert">{error}</div>}
    {issues === null && <div className="empty">Загрузка…</div>}
    {list.length > 0 && <div className="table-wrap"><table className="td-table">
      <thead><tr><th>Обозначение</th><th>Изм.</th><th>Литера</th><th>Статус</th><th>Ревизия ЭТК</th><th>Утверждён</th></tr></thead>
      <tbody>{shown.map((item) => <tr key={item.id} className={item.id === selectedId ? "td-selected" : ""}
        aria-selected={item.id === selectedId} onClick={() => { setSelectedId(item.id); setError(""); }}>
        <td><strong>{item.designations.vtd}</strong>{item.created_by === TD_SYSTEM_ACTOR
          && <span className="td-auto" title="Выпуск открыт ERP при выдаче ЭТК или её новой ревизии">автоматически</span>}</td>
        <td>{item.change_no}</td>
        <td>{item.litera || "—"}</td>
        <td><span className={`td-status td-status-${item.status}`}>{item.status_label}</span></td>
        <td>{item.etk_revision}</td>
        <td>{formatDay(item.approved_local || item.approved_at) || "—"}</td>
      </tr>)}</tbody>
    </table></div>}
    {folded > 0 && <button type="button" className="secondary small td-history-toggle" aria-expanded={historyOpen} onClick={toggleHistory}>
      <span className="td-chevron" aria-hidden="true">{historyOpen ? "▾" : "▸"}</span>
      {historyOpen ? "Свернуть историю выпусков" : `История выпусков · ${folded}`}</button>}
    {selected && <div className="td-selected-block">
      <FindingsList findings={findings} />
      <div className="td-toolbar">
        {mutable && selected.status === "draft" && <>
          {selected.etk_revision >= 1 && <button type="button" className="primary small" disabled={busy || blocking} title={blocking ? BLOCKED_TIP : undefined} onClick={() => move(selected, "signing")}>Отправить на подпись</button>}
          <button type="button" className="secondary small" disabled={busy} onClick={() => setForm({ issue: selected })}>Править</button>
          {etkIssued && <button type="button" className="secondary small" disabled={busy} onClick={() => void act(() => resnapshotTdIssue(selected.id, selected.version))}>Обновить снимок ЭТК</button>}
          <button type="button" className="danger small" disabled={busy} onClick={() => setAnnulling(selected)}>Аннулировать</button>
        </>}
        {mutable && selected.status === "signing" && <>
          {selected.etk_revision >= 1 && <button type="button" className="primary small" disabled={busy} onClick={() => move(selected, "active")}>Утвердить</button>}
          <button type="button" className="secondary small" disabled={busy} onClick={() => move(selected, "draft")}>Вернуть в проект</button>
        </>}
        {mutable && selected.status === "active" && <button type="button" className="danger small" disabled={busy} onClick={() => setAnnulling(selected)}>Аннулировать</button>}
        <span className="td-spacer" />
        {/* Аннулированный выпуск не печатается: на печати он выглядел бы действующим (обход 21.12, TC-05). */}
        {canPrint && selected.status === "annulled" && <span className="muted td-no-print" role="note">Выпуск аннулирован — не печатается</span>}
        {canPrint && selected.status !== "annulled" && <>
          <button type="button" className="secondary small" disabled={busy} onClick={() => void printWith(openTdKitPrint)}>Печать комплекта ТД (ЕСТД)</button>
          <button type="button" className="secondary small" disabled={busy} onClick={() => setRouteSheet(true)}>Сопроводительный лист</button>
        </>}
      </div>
    </div>}
    {form && <TdIssueWindow cardId={cardId} issue={form.issue} previous={issues?.[0] ?? null} isFirst={!issues?.length}
      close={() => setForm(null)} onSaved={(saved) => void load(saved.id)} />}
    {annulling && <AnnulWindow issue={annulling} busy={busy} everApproved={everApproved} nextChange={nextChange} close={() => setAnnulling(null)}
      onAnnul={() => { const target = annulling; setAnnulling(null); move(target, "annulled"); }} />}
    {routeSheet && selected && <RouteSheetWindow close={() => setRouteSheet(false)}
      onPrint={(options) => void printWith((model) => openRouteSheetPrint(model, options))} />}
  </section>;
}

/** Выпуск, выбранный по умолчанию: в работе, иначе действующий, иначе последний. */
function defaultIssue(list: TdIssue[]): TdIssue | null {
  return list.find((item) => item.status === "draft" || item.status === "signing")
    ?? list.find((item) => item.status === "active") ?? list[0] ?? null;
}

/** Строки таблицы: до TD_HISTORY_FOLD_AFTER выпусков — все; длиннее — текущие (действующий, в работе; нет их —
 *  последний выпуск), аннулированные свёрнуты, пока историю не раскрыли. */
export function foldHistory(list: TdIssue[], open: boolean): { shown: TdIssue[]; folded: number } {
  if (list.length <= TD_HISTORY_FOLD_AFTER) return { shown: list, folded: 0 };
  const current = list.filter((item) => item.status !== "annulled");
  const head = current.length ? current : list.slice(0, 1);
  const folded = list.length - head.length;
  return { shown: open ? list : head, folded };
}
