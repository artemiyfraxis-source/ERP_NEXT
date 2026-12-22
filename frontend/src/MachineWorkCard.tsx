import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";
import { ApiError, failureText } from "./api";
import { etkFailure } from "./machinesApi";
import { cuttingQueueApi, type CuttingQueue as CuttingQueueData, type CuttingQueueRow } from "./cuttingQueueApi";
import { EMPTY, formatNumber } from "./format";
import { formatServerClock, formatServerMoment, serverDay } from "./serverTime";
import { machineQueueApi, type MachineQueue, type MachineQueueRow } from "./machineQueueApi";
import { machinesApi, type MachineRow, type MachineTaskContext, type UnitSetup } from "./machinesApi";
import { identityVerdict, lastRecord, lineNeeds, nextLine, plus, queueLines, setupVerdict, verdictText, verdictWord, type LineEtk, type QueueLine } from "./machineWorkModel";
import { StartForm } from "./ManualJobWindow";
import { manualJobsApi, type DowntimeReasonOption, type ManualJob, type ManualJobOptions, type ManualJobsList } from "./manualJobsApi";
import { PageWindow } from "./PageWindow";
import "./machineWork.css";

/** Рабочая карточка станка без связи с ERP — «счёт вручную» (план T4 21.11.2026; переделка RD7 10.12.2026 по макету
 *  technology/02): рабочее место оператора у станка. Сверху вниз: шапка (название, «Журнал», ×) → одна строка
 *  состояния («Свободен» / «Работает» / «Простой») с одной кнопкой справа → строка наладки (последняя записанная и
 *  подходит ли она следующей работе) → «Сейчас» (идущая работа: что, сколько из скольких, «+1 / +10», «Закончить…») →
 *  «Очередь станка» одной таблицей: шаги ЭТК станка с «Взять в работу» в строке и строки резки с «Готово» в строке →
 *  «Работа без задания…» и свёрнутое «Подключение».
 *  Команды прежние: «Взять в работу» = начать работу по строке (`manual-jobs`, источник — строка очереди), «Готово» —
 *  выпуск резки (`cutting-queue/done`), «+1 / +10» и «Записать» — итог «Сделано», «Завершить» — годные и брак. */

export const QUEUE_REFRESH_MS = 60_000;
const OTHER_REASON = "other";
const SOURCE_MATERIAL = "Материал из задания";
const MARKING = { full: "по всей длине", ends: "по краям" } as const;
/** Маркировка строки резки (как в «Очереди резки»): лазер по всей длине / по краям; у ОБ.019 без агента — подсказка. */
const marking = (row: CuttingQueueRow) => (row.marking_mode ? MARKING[row.marking_mode] : row.laser_mark ? "лазер" : "");

/** 403: раздела нет у сотрудника — не «ошибка загрузки» и не «очередь пуста». */
const denied = (reason: unknown) => reason instanceof ApiError && reason.status === 403;
const today = () => serverDay(new Date());
const num = (value: string | number | null | undefined) => formatNumber(value, { digits: 2 }) || EMPTY;
const pieces = (value: string | number | null | undefined) => Math.max(0, Math.trunc(Number(value) || 0));
const whole = (value: string) => (/^\d+$/.test(value.trim()) ? Number(value.trim()) : null);
const titleOf = (row: MachineRow) => [row.inventory, row.name].filter(Boolean).join(" · ");
// Times by the viewer's clock, as «Сейчас» on the same card (09.12.2026: «Сейчас 13:03» next to «Простой с 15:03»).
const clock = (value: string | null | undefined) => formatServerClock(value) || EMPTY;
/** Зачистка: размеры; полная разделка — обычный режим и словами не повторяется, частичная — исключение, её видно сразу. */
function StripCell({ value, mode }: { value: string | null; mode: string | null }) {
  return <td className="mw-nowrap" title={mode === "full" ? "полная разделка" : mode === "partial" ? "частичная разделка" : undefined}>{value || EMPTY}
    {mode === "partial" && <span className="tone-warn"> · частичная</span>}</td>;
}
/** Следующая работа словами для строки состояния: «716К.1 КБ1 · RTK 031 · 4 855 мм · 12 шт». */
function nextText(line: QueueLine): string {
  const what = line.kind === "cut" ? [line.row.wire_name || line.row.wire, line.row.length_mm ? `${num(line.row.length_mm)} мм` : ""] : [line.row.step];
  return [`${line.row.project} ${line.row.item}`, ...what, `${num(line.row.left)} шт`].filter(Boolean).join(" · ");
}

export function MachineWorkCard({ row, canWrite, close, openSetup, incoming, openJournal }: {
  row: MachineRow; canWrite: boolean; close: () => void; openSetup: () => void; incoming?: MachineTaskContext; openJournal?: () => void;
}) {
  const source = incoming?.action.source?.kind === "generic" ? incoming.action.source : null;
  const equipmentId = row.equipment_id ?? "";
  const [queue, setQueue] = useState<MachineQueue | null>(null);
  const [queueError, setQueueError] = useState("");
  const [list, setList] = useState<ManualJobsList | null>(null);
  const [error, setError] = useState("");
  // Отказ команды карточки: остаётся на экране, пока оператор не нажмёт следующую команду (перезагрузка очереди его не стирает).
  const [actionError, setActionError] = useState<{ head: string; why: string; tail: string } | null>(null);
  const [queueDenied, setQueueDenied] = useState(false);
  const [cutDenied, setCutDenied] = useState(false);
  const [cutQueue, setCutQueue] = useState<CuttingQueueData | null>(null);
  const [cutError, setCutError] = useState("");
  const [setup, setSetup] = useState<UnitSetup | null>(null);
  const [picked, setPicked] = useState("");
  const [optionsError, setOptionsError] = useState("");
  const [options, setOptions] = useState<ManualJobOptions | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [stopForm, setStopForm] = useState(false);
  const [manual, setManual] = useState(false);
  // ЭТК следующей строки резки: допуск длины и программа зачистки по слоям (для «подходит ли наладка»).
  const [etks, setEtks] = useState<Record<string, LineEtk | null>>({});
  const [etkErrors, setEtkErrors] = useState<Record<string, string>>({});
  const [etkTry, setEtkTry] = useState(0);
  const ticket = useRef(0);

  const reload = useCallback(async () => {
    if (!equipmentId) return;
    const mine = ++ticket.current;
    const date = today();
    const [jobs, rows, cut, unit] = await Promise.allSettled([manualJobsApi.list(date, date, equipmentId), machineQueueApi.queue(equipmentId),
      cuttingQueueApi.queueOfUnit(equipmentId), row.inventory ? machinesApi.setup(row.inventory) : Promise.resolve(null)]);
    if (mine !== ticket.current) return;
    if (jobs.status === "fulfilled") { setList(jobs.value); setError(""); }
    else setError(failureText(jobs.reason, "Нет связи с ERP"));
    if (rows.status === "fulfilled") { setQueue(rows.value); setQueueError(""); }
    else { setQueueError(failureText(rows.reason, "Очередь станка не загрузилась")); setQueueDenied(denied(rows.reason)); }
    if (rows.status === "fulfilled") setQueueDenied(false);
    if (cut.status === "fulfilled") { setCutQueue(cut.value); setCutError(""); }
    else { setCutError(failureText(cut.reason, "Строки резки не загрузились")); setCutDenied(denied(cut.reason)); }
    if (cut.status === "fulfilled") setCutDenied(false);
    // Наладка — подсказка, не условие работы: без ответа строка наладки молчит.
    if (unit.status === "fulfilled") setSetup(unit.value);
  }, [equipmentId, row.inventory]);

  useEffect(() => {
    void reload();
    const timer = window.setInterval(() => { if (!document.hidden) void reload(); }, QUEUE_REFRESH_MS);
    return () => { window.clearInterval(timer); ticket.current += 1; };
  }, [reload]);

  const loadOptions = useCallback(() => {
    if (options) return;
    setOptionsError("");
    manualJobsApi.options().then(setOptions).catch((reason) => setOptionsError(failureText(reason, "Не удалось загрузить справочники")));
  }, [options]);
  useEffect(() => { if (canWrite) loadOptions(); }, [canWrite, loadOptions]);

  const job: ManualJob | null = list?.rows.find((item) => item.status === "running" && item.equipment_id === equipmentId) ?? null;
  const downtime = list?.downtimes?.find((item) => item.open && item.equipment_id === equipmentId) ?? null;
  const editable = canWrite && list?.can_edit !== false;
  const steps = useMemo(() => queue?.rows ?? [], [queue]);
  const cuts = useMemo(() => cutQueue?.rows ?? [], [cutQueue]);
  const lines = useMemo(() => queueLines(steps, cuts), [steps, cuts]);
  const running = job ? steps.find((item) => item.job?.id === job.id) : undefined;
  // Строка из инструкции выбрана точно; иначе — выбранная щелчком, иначе идущая.
  const sourceKey = source ? source.queue_kind === "cutting"
    ? (() => { const found = cuts.filter((item) => item.task_id === source.task_id && item.operation_id === source.operation_id); return found.length === 1 ? `cut:${found[0].key}` : ""; })()
    : (() => { const found = steps.filter((item) => item.task_id === source.task_id && item.operation_id === source.operation_id && item.etk_position === source.etk_position); return found.length === 1 ? `step:${found[0].key}` : ""; })()
    : "";
  const loaded = source?.queue_kind === "cutting" ? Boolean(cutQueue) : Boolean(queue);
  const sourceMissing = Boolean(incoming && (!source || (loaded && !sourceKey)));
  const selectedKey = picked || (incoming ? sourceKey : running ? `step:${running.key}` : "");
  const selected = lines.find((line) => line.key === selectedKey) ?? null;
  const showCut = cuts.length > 0;
  // Следующая работа станка — первая строка, которую можно взять (не начатая, не заблокированная сервером).
  const next = nextLine(lines);
  const configuration = setup?.configuration ?? null;
  const keys = useMemo(() => (setup ? new Set((setup.parameters ?? []).map((item) => item.key)) : null), [setup]);
  const record = lastRecord(setup?.history);
  const nextCut = next?.kind === "cut" ? next.row : null;
  const nextEtkKey = nextCut ? `${nextCut.task_id}:${nextCut.operation_id}` : "";
  useEffect(() => {
    if (!nextCut || nextEtkKey in etks) return;
    let alive = true;
    machinesApi.etk(row.inventory, nextCut.task_id, nextCut.operation_id)
      .then((answer) => { if (alive) setEtks((known) => ({ ...known, [nextEtkKey]: { document: answer.card.document as Record<string, unknown>, position: answer.focus?.position ?? null } })); })
      // ЭТК не прочитана — сравниваем без допуска (только номинал), разделку коакса по слоям не подтверждаем; причину видно.
      .catch((reason) => { if (alive) { setEtks((known) => ({ ...known, [nextEtkKey]: null })); setEtkErrors((known) => ({ ...known, [nextEtkKey]: etkFailure(reason) })); } });
    return () => { alive = false; };
    // The key names the row; the row object is rebuilt on every queue refresh.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nextEtkKey, etkTry]);
  const nextPending = Boolean(nextCut) && !(nextEtkKey in etks);
  const verdictOf = (line: QueueLine) => line.key === next?.key
    ? setupVerdict(lineNeeds(line, keys, nextCut ? etks[nextEtkKey] ?? null : null), configuration, record)
    : identityVerdict(lineNeeds(line, keys), configuration);
  // Открытое задание наладки этого станка всегда «ждёт наладки»; без него — счёт строки списка (станки с «Кто налаживает: Наладчик»).
  const pendingSetup = (setup?.open_tasks ?? []).length || row.pending_setup || 0;

  /** `fallback` — что НЕ записано, словами оператора («Готово не записано»); за ним — причина отказа от сервера и `tail`:
   *  что делать дальше именно после этой команды. */
  async function act(work: () => Promise<unknown>, done: string, fallback: string, tail = "Повторите команду."): Promise<boolean> {
    setBusy(true);
    setNotice("");
    setActionError(null);
    try {
      await work();
      setNotice(done);
      setError("");
      await reload();
      return true;
    } catch (reason) {
      setActionError({ head: fallback, why: failureText(reason, ""), tail });
      await reload();
      return false;
    } finally { setBusy(false); }
  }

  /** «Взять в работу»: та же команда, что «Начать работу» по строке очереди (источник — строка, план — остаток). */
  const take = (item: MachineQueueRow) => act(() => manualJobsApi.start({ equipment_id: equipmentId, purpose: [item.project, item.item, item.step].filter(Boolean).join(" · "),
    wire: "", contact: "", length_mm: "", quantity_planned: pieces(item.left) || null, reference_id: null,
    source: { task_id: item.task_id, operation_id: item.operation_id, etk_position: item.etk_position } }), "Работа начата", "Работа не начата", "Обновите очередь и возьмите строку ещё раз.");

  const cutRetry = useRef<{ payload: string; key: string } | null>(null);
  const cutDone = (item: CuttingQueueRow, quantity: number) => {
    const payload = `${item.task_id}:${item.operation_id}:${quantity}`;
    if (cutRetry.current?.payload !== payload) cutRetry.current = { payload, key: crypto.randomUUID() };
    return act(async () => {
      await cuttingQueueApi.done(item.task_id, item.operation_id, quantity, cutRetry.current!.key, "", equipmentId);
      cutRetry.current = null;
    }, `Готово: ${item.project} · ${item.item} · ${quantity} шт`, "Готово не записано", "Исправьте число и нажмите ещё раз — набранное сохранено.");
  };

  // Оба чтения очереди отказали с 403: нет раздела «Задания» — об очереди сказать нечего (не «пуста», не «следующая»).
  const noAccess = queueDenied && cutDenied && !lines.length;
  const state = downtime
    ? { tone: "warn", word: "Простой", text: `${downtime.reason_name}${downtime.comment ? ` · ${downtime.comment}` : ""} · с ${clock(downtime.started_at)}` }
    : job
      ? { tone: "ok", word: "Работает", text: `${job.number} · ${job.source?.label || job.purpose} · с ${clock(job.started_at)} · ${job.operator}` }
      : { tone: "neutral", word: "Свободен", text: noAccess ? "очередь станка вам не открыта" : next ? `следующая: ${nextText(next)}` : "очередь пуста" };
  const nextVerdict = next && !nextPending && setup ? verdictOf(next) : null;
  // Когда записана наладка — по журналу наладки (его время верно и на SQLite стенда), иначе по самой записи.
  const setupAt = [...(setup?.history ?? [])].map((item) => item.at).sort().pop() ?? configuration?.set_at ?? null;
  const setupLast = configuration
    ? [configuration.wire, configuration.contact, configuration.values?.applicator].filter(Boolean).join(" · ") || "записана"
    : "";

  return <PageWindow label={titleOf(row)} close={close} size="table">
    <section className="panel mw-card">
      <header className="mw-head">
        <h2>{titleOf(row)}</h2>
        <span className="mw-sub">{[row.article, row.site].filter(Boolean).join(" · ")}</span>
        <span className="mw-spacer" />
        {openJournal && <button type="button" className="secondary" onClick={openJournal}>Журнал</button>}
        <button type="button" className="secondary mw-x" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={close}>×</button>
      </header>
      {incoming && <p className={sourceMissing ? "error-banner" : "mw-hint"} role={sourceMissing ? "alert" : "status"}>
        {sourceMissing ? "Задание из инструкции больше не найдено в очереди — откройте инструкцию заново" : `Операция ЭТК ${incoming.action.etk_position} · из задания`}</p>}
      <div className={`mw-status tone-bar-${state.tone}`} role="status" aria-label="Состояние станка">
        <span className={`mw-dot tone-${state.tone}`} aria-hidden="true" />
        <strong className="mw-state">{state.word}</strong>
        <span className="mw-state-text">{state.text}</span>
        <span className="mw-sub">счёт вручную</span>
        {editable && <span className="mw-status-act">
          {downtime ? <button type="button" className="secondary" disabled={busy}
            onClick={() => void act(() => manualJobsApi.stopDowntime(downtime.id), "Простой закончен", "Простой не закончен", "Нажмите «Закончить простой» ещё раз.")}>Закончить простой</button>
            : <button type="button" className="secondary" disabled={busy} aria-expanded={stopForm}
              onClick={() => { setStopForm((open) => !open); loadOptions(); }}>Простой…</button>}
        </span>}
      </div>
      {stopForm && !downtime && editable && <DowntimeForm reasons={options?.reasons ?? []} busy={busy} cancel={() => setStopForm(false)}
        submit={async (reason, comment) => { if (await act(() => manualJobsApi.startDowntime(equipmentId, reason, comment), "Простой начат", "Простой не начат", "Проверьте причину и повторите.")) setStopForm(false); }} />}
      <div className={`mw-setup${nextVerdict && nextVerdict.kind !== "fits" && nextVerdict.kind !== "none" ? " is-needed" : ""}`} role="group" aria-label="Наладка станка">
        <span className="mw-setup-label">Наладка</span>
        <span className="mw-setup-body"><span className="mw-setup-text">{configuration
          ? <>{setupLast} · {configuration.set_by || EMPTY}{setupAt ? `, ${formatServerMoment(setupAt)}` : ""}</>
          : "на станке ещё не записана"}</span>
        {nextPending && <span className="mw-setup-verdict mw-sub">для следующей: сверяю с ЭТК…</span>}
        {nextEtkKey && etkErrors[nextEtkKey] && <span className="mw-setup-verdict tone-warn" role="alert">{etkErrors[nextEtkKey]}
          {etkErrors[nextEtkKey].endsWith("повторить") && <button type="button" className="secondary small" onClick={() => {
            setEtks(({ [nextEtkKey]: _gone, ...rest }) => rest); setEtkErrors(({ [nextEtkKey]: _old, ...rest }) => rest); setEtkTry((value) => value + 1); }}>Повторить</button>}</span>}
        {nextVerdict && nextVerdict.kind !== "none" && <span className={`mw-setup-verdict${nextVerdict.kind === "fits" ? "" : " tone-warn"}`}>
          для следующей: {verdictText(nextVerdict, record ? formatServerMoment(record.at) : "")}</span>}
        {pendingSetup > 0 && <span className="mw-setup-verdict tone-warn">ждёт наладки{pendingSetup > 1 ? ` · ${pendingSetup}` : ""}</span>}</span>
        <button type="button" className="secondary" onClick={openSetup}>Наладка…</button>
      </div>
      {error && <p className="error-banner" role="alert">{error}</p>}
      {actionError && <div className="error-banner mw-action-error" role="alert">
        <span><b>{actionError.head}.</b> {actionError.why}{actionError.why && !/[.!]$/.test(actionError.why) ? "." : ""} {actionError.tail}</span>
        <button type="button" className="secondary small" onClick={() => setActionError(null)}>Понятно</button></div>}
      {notice && <p className="success-banner" role="status">{notice}</p>}

      {job && <NowBlock key={`${job.id}:${job.version}`} job={job} row={running} editable={editable} busy={busy}
        record={(total, done) => void act(() => manualJobsApi.progress(job.id, job.version, total), done, "«Сделано» не записано", "Исправьте число и повторите — набранное сохранено.")}
        finish={(good, defect, reason) => void act(() => manualJobsApi.finish(job.id, {
          version: job.version, good, defect, defect_reason: reason, material: job.source ? "not_issued" : "pending",
          material_note: job.source ? SOURCE_MATERIAL : "" }), `Работа ${job.number} завершена`, "Работа не завершена", "Проверьте годные и брак и повторите — набранное сохранено.")}
        cancel={(reason) => void act(() => manualJobsApi.cancel(job.id, job.version, reason), `Работа ${job.number} отменена`, "Работа не отменена", "Работа продолжается — повторите отмену с причиной.")} />}

      <section className="mw-queue" aria-label="Очередь станка">
        <h3 className="mw-h">Очередь станка {!noAccess && <span className="mw-sub">· {lines.length} {lines.length === 1 ? "строка" : lines.length > 1 && lines.length < 5 ? "строки" : "строк"}{showCut ? " · шаги ЭТК и резка вместе" : ""}</span>}</h3>
        {noAccess ? <p className="warning-inline" role="status">Очередь станка вам не открыта — нужен раздел «Задания».</p> : <>
          {queueError && !queueDenied && <p className="error-banner" role="alert">{queueError}</p>}
          {cutError && !cutDenied && <p className="error-banner" role="alert">{cutError}</p>}</>}
        {noAccess ? null : !queue && !queueError ? <p className="empty">Загрузка…</p>
          : !lines.length ? <p className="empty">В очереди станка пусто — задания с операциями для этого станка появятся здесь.</p>
            : <div className="table-wrap mw-table-wrap"><table className="grid mw-table">
              <thead><tr><th>Проект · КБ</th><th>Провод или операция</th><th className="num">Длина, мм</th>
                {showCut && <><th>Зачистка А, мм</th><th>Зачистка Б, мм</th><th>Маркировка</th></>}
                <th className="num">Осталось, шт</th><th>Наладка</th><th>{editable ? "Действие" : "Состояние"}</th></tr></thead>
              <tbody>{lines.map((line) => <QueueRow key={line.key} line={line} current={line.key === selected?.key} next={line.key === next?.key} showCut={showCut}
                verdict={line.key === next?.key && nextPending ? "сверяю…" : verdictWord(verdictOf(line))} editable={editable} busy={busy} runningNumber={job?.number ?? ""}
                pick={() => setPicked(line.key)} take={take} done={cutDone} />)}</tbody>
            </table></div>}
      </section>

      {selected?.kind === "step" && !selected.row.job && <section className="mw-etk" aria-label="Режим по ЭТК">
        <h3 className="mw-h">Режим по ЭТК <span className="mw-sub">{[selected.row.project, selected.row.item, selected.row.step].filter(Boolean).join(" · ")}</span></h3>
        {selected.row.etk?.length ? <ul className="mw-chips">{selected.row.etk.map((chip, index) => <li key={`${index}:${chip.label}`} className={chip.value ? "" : "is-missing"}>
          <span className="mw-chip-label">{chip.label}</span> {chip.value ? <b>{chip.value}</b> : <b>не задано</b>}
          {chip.value && chip.source === "etk" && <span className="mw-sub"> · из ЭТК</span>}</li>)}</ul>
          : <p className="mw-hint">В ЭТК для шага нет режима станка</p>}
      </section>}

      <div className="mw-foot">
        {editable && list && !job && <button type="button" className="secondary" aria-expanded={manual} onClick={() => setManual((open) => !open)}>Работа без задания…</button>}
        <details className="mw-fold">
          <summary>Подключение</summary>
          <dl className="mw-facts">{([["Артикул", row.article], ["Участок", row.site], ["Операции", (row.operations ?? []).join(", ")], ["Связь", row.link.text]] as [string, string][])
            .map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value || EMPTY}</dd></div>)}</dl>
        </details>
      </div>
      {manual && editable && !job && <section aria-label="Работа без задания">
        {!options ? optionsError ? <><p className="error-banner" role="alert">{optionsError}</p><button type="button" className="secondary" onClick={loadOptions}>Повторить</button></> : <p className="empty">Загрузка…</p>
          : <StartForm key={equipmentId} options={{ ...options, machines: options.machines.map((machine) => machine.id === equipmentId ? { ...machine, running: null } : machine) }}
            equipmentId={equipmentId} inventory={row.inventory} onStarted={() => { setManual(false); setNotice("Работа начата"); void reload(); }} />}
      </section>}
    </section>
  </PageWindow>;
}

function QueueRow({ line, current, next, showCut, verdict, editable, busy, runningNumber, pick, take, done }: {
  line: QueueLine; current: boolean; next: boolean; showCut: boolean; verdict: string; editable: boolean; busy: boolean; runningNumber: string;
  pick: () => void; take: (row: MachineQueueRow) => void; done: (row: CuttingQueueRow, quantity: number) => Promise<boolean>;
}) {
  const [typed, setTyped] = useState<string | null>(null);
  // Итог последней «Готово» этой строки и отказ: рядом с кнопкой, пока оператор не набрал новое число.
  const [recorded, setRecorded] = useState<number | null>(null);
  const [failed, setFailed] = useState(false);
  const left = pieces(line.row.left);
  const warnings = line.row.warnings ?? [];
  const what = line.kind === "cut" ? line.row.wire_name || line.row.wire || EMPTY : line.row.step;
  const quantity = whole(typed ?? String(left));
  let action: ReactNode;
  if (line.kind === "step") {
    action = line.row.job ? <span className="mw-badge">в работе {line.row.job.number}</span>
      : editable ? <><button type="button" className="primary" disabled={busy || Boolean(runningNumber)} aria-describedby={runningNumber ? `${line.key}-why` : undefined}
        onClick={(event) => { event.stopPropagation(); take(line.row); }}>Взять в работу</button>
        {runningNumber && <span id={`${line.key}-why`} className="mw-why mw-why-busy">идёт другое задание: {runningNumber}</span>}</>
        : <span className="mw-sub">ждёт</span>;
  } else {
    const blocked = line.row.blocked;
    action = blocked ? <span className="mw-why tone-warn" title={blocked}>{blocked}</span>
      : editable ? <form className="mw-done" aria-label={`Готово · ${line.row.project} · ${line.row.item}`} onClick={(event) => event.stopPropagation()}
        onSubmit={(event) => { event.preventDefault(); if (quantity && quantity > 0) void done(line.row, quantity).then((ok) => {
          setFailed(!ok);
          // Частичная сдача: поле остаётся пустым — второе нажатие не отправит весь остаток; итог — рядом с кнопкой.
          if (ok) { setRecorded(quantity); setTyped(""); }
        }); }}>
        <input type="text" inputMode="numeric" autoComplete="off" aria-label="Сколько готово, шт" value={typed ?? String(left)} placeholder={recorded ? "ещё" : undefined}
          aria-invalid={failed || undefined} onChange={(event) => { setTyped(event.target.value); setRecorded(null); setFailed(false); }} />
        <button type="submit" className="primary" disabled={busy || !quantity}>Готово{quantity ? ` · ${quantity} шт` : ""}</button>
        {failed && <span className="mw-done-result tone-danger" role="status">не записано</span>}
        {!failed && recorded !== null && <span className="mw-done-result tone-ok" role="status">записано {recorded} шт</span>}
      </form> : <span className="mw-sub">ждёт</span>;
  }
  return <tr className={`${current ? "mw-current" : ""}${line.kind === "step" && line.row.job ? " mw-running" : ""}`} aria-current={current ? "true" : undefined} onClick={pick}>
    <td className="mw-nowrap"><b>{line.row.project}</b> {line.row.item}</td>
    <td className="mw-what" title={warnings.join("\n") || undefined}>{what}{next && <span className="mw-next">следующая</span>}
      {warnings.map((text) => <div key={text} className="mw-warn">{text}</div>)}</td>
    <td className="num">{line.kind === "cut" ? num(line.row.length_mm) : EMPTY}</td>
    {showCut && (line.kind === "cut" ? <><StripCell value={line.row.strip_a} mode={line.row.strip_a_mode} /><StripCell value={line.row.strip_b} mode={line.row.strip_b_mode} />
      <td className="mw-nowrap">{marking(line.row) || EMPTY}</td></>
      : <><td>{EMPTY}</td><td>{EMPTY}</td><td>{EMPTY}</td></>)}
    <td className="num"><b>{num(line.row.left)}</b></td>
    <td className={verdict.startsWith("нужна") || verdict.startsWith("проверить") ? "tone-warn" : "mw-sub"}>{verdict || EMPTY}</td>
    <td className="mw-act">{action}</td>
  </tr>;
}

/** «Сейчас»: что делаем, сколько из скольких, «+1 / +10» (сразу записывают итог), «Закончить…» → годные и брак. */
function NowBlock({ job, row, editable, busy, record, finish, cancel }: {
  job: ManualJob; row?: MachineQueueRow; editable: boolean; busy: boolean;
  record: (total: number, done: string) => void; finish: (good: number, defect: number, reason: string) => void; cancel: (reason: string) => void;
}) {
  const planned = job.quantity_planned;
  const progress = job.progress_quantity ?? 0;
  const [typed, setTyped] = useState(String(progress));
  const [mode, setMode] = useState<"count" | "finish" | "cancel">("count");
  const value = whole(typed);
  const over = planned !== null && value !== null && value > planned;
  const facts: [string, string][] = [
    ["Провод", job.wire], ["Контакт", job.contact], ["Длина, мм", job.length_mm ? num(job.length_mm) : ""],
    ...(row?.etk ?? []).filter((chip) => chip.value && !/^[-–—]$/.test(chip.value.trim())).map((chip): [string, string] => [chip.label, chip.value]),
  ].filter(([, text]) => text) as [string, string][];
  return <section className="mw-now" aria-label="Сейчас">
    <div className="mw-now-what">
      <h3>{job.source?.label || job.purpose}</h3>
      <span className="mw-sub">{job.number} · с {clock(job.started_at)} · {job.operator}</span>
      {facts.length > 0 && <dl className="mw-now-facts">{facts.map(([label, text]) => <div key={label}><dt>{label}</dt><dd>{text}</dd></div>)}</dl>}
      {job.source && <p className="mw-hint">Сдать ПФ — в «Заданиях»</p>}
    </div>
    {!editable ? <p className="mw-count"><b>{progress}</b>{planned !== null && <span> из {planned} шт</span>}</p>
      : mode === "count" ? <div className="mw-counter">
        <label className="mw-count-field"><span className="mw-sub">Сделано, шт</span>
          <input type="text" inputMode="numeric" autoComplete="off" value={typed} aria-label="Сделано, шт" aria-invalid={value === null || undefined}
            onChange={(event) => setTyped(event.target.value)} /></label>
        {planned !== null && <span className="mw-plan">из {planned} шт</span>}
        {value !== null && value !== progress
          ? <button type="button" className="secondary" disabled={busy} onClick={() => record(value, `Записано: сделано ${value}`)}>Записать {value}</button>
          : <>
            <button type="button" className="secondary" disabled={busy} onClick={() => record(plus(progress, 1), `Записано: сделано ${plus(progress, 1)}`)}>+1</button>
            <button type="button" className="secondary" disabled={busy} onClick={() => record(plus(progress, 10), `Записано: сделано ${plus(progress, 10)}`)}>+10</button>
          </>}
        <span className="mw-spacer" />
        <button type="button" className="primary mw-main-act" disabled={busy} onClick={() => setMode("finish")}>Закончить…</button>
      </div>
        : mode === "finish" ? <FinishInline job={job} typed={progress} busy={busy} back={() => setMode("count")} submit={finish} />
          : <CancelInline busy={busy} back={() => setMode("count")} submit={cancel} />}
    {editable && mode === "count" && (over || job.progress_over_plan) && <p className="warning-inline">{over ? `Больше плана (${planned}) — запись принимается` : "Записано больше плана"}</p>}
    {editable && value === null && mode === "count" && <p className="mw-field-error">Сделано — целое число штук</p>}
    {editable && mode === "count" && <p className="mw-cancel"><button type="button" className="secondary mw-danger" onClick={() => setMode("cancel")}>Отменить работу…</button></p>}
  </section>;
}

function DowntimeForm({ reasons, busy, submit, cancel }: {
  reasons: DowntimeReasonOption[]; busy: boolean; submit: (reason: string, comment: string) => void; cancel: () => void;
}) {
  const [reason, setReason] = useState(""), [comment, setComment] = useState("");
  const chosen = reason || reasons[0]?.key || "";
  const need = chosen === OTHER_REASON && !comment.trim();
  const send = (event: FormEvent) => { event.preventDefault(); if (chosen && !need) submit(chosen, comment.trim()); };
  return <form className="mw-inline" onSubmit={send} aria-label="Простой станка">
    <label>Причина <select value={chosen} onChange={(event) => setReason(event.target.value)} disabled={!reasons.length}>
      {reasons.map((item) => <option key={item.key} value={item.key}>{item.name}</option>)}</select></label>
    <label>Комментарий <input value={comment} maxLength={300} onChange={(event) => setComment(event.target.value)} /></label>
    <button type="button" className="secondary" onClick={cancel}>Отмена</button>
    <button type="submit" className="primary" disabled={busy || !chosen || need}>Начать простой</button>
    {need && <span className="mw-field-error">Для «Другое» нужен комментарий</span>}
  </form>;
}

function FinishInline({ job, typed, busy, back, submit }: { job: ManualJob; typed: number; busy: boolean; back: () => void; submit: (good: number, defect: number, reason: string) => void }) {
  const [good, setGood] = useState(String(typed)), [defect, setDefect] = useState("0"), [reason, setReason] = useState("");
  const g = whole(good), d = whole(defect);
  const problem = g === null ? "Годные — целое число" : d === null ? "Брак — целое число" : d > 0 && !reason.trim() ? "Укажите причину брака" : "";
  // Правило владельца: количество этапа и КБ сверх плана предупреждает, не запрещает (жёсткий предел — тираж КБ на сервере).
  const over = job.quantity_planned !== null && g !== null && d !== null ? g + d - job.quantity_planned : 0;
  const send = (event: FormEvent) => { event.preventDefault(); if (!problem && g !== null && d !== null) submit(g, d, reason.trim()); };
  return <form className="mw-inline mw-finish" onSubmit={send} aria-label={`Завершить ${job.number}`}>
    <label>Годные, шт <input type="text" inputMode="numeric" autoComplete="off" value={good} onChange={(event) => setGood(event.target.value)} /></label>
    <label>Брак, шт <input type="text" inputMode="numeric" autoComplete="off" value={defect} onChange={(event) => setDefect(event.target.value)} /></label>
    {d !== null && d > 0 && <label>Причина <input value={reason} maxLength={300} onChange={(event) => setReason(event.target.value)} /></label>}
    <span className="mw-spacer" />
    <button type="button" className="secondary" onClick={back}>Отмена</button>
    <button type="submit" className="primary mw-main-act" disabled={busy || Boolean(problem)}>Завершить работу{g !== null ? ` · ${g} шт` : ""}</button>
    {problem && <span className="mw-field-error">{problem}</span>}
    {!problem && over > 0 && <p className="warning-inline mw-over" role="status">больше плана на {over} шт — запишется с предупреждением</p>}
  </form>;
}

function CancelInline({ busy, submit, back }: { busy: boolean; submit: (reason: string) => void; back: () => void }) {
  const [reason, setReason] = useState("");
  return <form className="mw-inline" aria-label="Отменить работу" onSubmit={(event) => { event.preventDefault(); if (reason.trim()) submit(reason.trim()); }}>
    <label>Причина отмены <input value={reason} maxLength={300} onChange={(event) => setReason(event.target.value)} /></label>
    <span className="mw-spacer" />
    <button type="button" className="secondary" onClick={back}>Не отменять</button>
    <button type="submit" className="primary mw-danger-fill" disabled={busy || !reason.trim()}>Отменить работу</button>
  </form>;
}
