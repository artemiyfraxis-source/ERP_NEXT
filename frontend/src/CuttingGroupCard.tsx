import { useEffect, useRef, useState, type ReactNode } from "react";
import { failureText, productionApi, type ProductionWorkSession } from "./api";
import { DataTable, type DataColumn } from "./DataTable";
import { PageWindow } from "./PageWindow";
import { formatMoment, formatNumber } from "./format";
import { machineControlApi, type CuttingMachineRun } from "./machineControlApi";
import { windowText } from "./productionGraph";
import { cuttingLabels, cuttingRows, cuttingState, cuttingLabelsPage, cuttingLabelsTitle, cuttingKindTitle, cuttingLook, cuttingProjects, batchLines, taskRange, type CuttingKind, type CuttingLine, labelTotals, machineGood, sharesText, tubeProjectHint, tubeTotals, type CuttingGroup, type MarkingProgress, type CuttingLabel, type CuttingMember, type CuttingSubmission, type CuttingWorkResult, type TubeTotal } from "./cuttingGroups";
import { clock, useNow, workedSeconds } from "./productionTime";
import { DOWNTIME_REASONS, type DowntimeReason } from "./downtimeApi";
import type { MarkSerialRange } from "./markSerial";
import { hasMarkSerial } from "./markSerial";
import { openPrintDocument } from "./print";
import { useCanPrint } from "./rights";
import { MarkingPrintWindow } from "./MarkingPrintWindow";
import { MarkingOutsideWindow } from "./MarkingOutsideWindow";
import { parseServerTime } from "./serverTime";
import { CuttingAssignWindow, CuttingBatchTable } from "./CuttingBatchTable";
import "./cuttingGroups.css";

const rowKey = (row: CuttingMember) => row.id;
/** Сколько ждать счётчик станка, прежде чем открыть «Готово» с остатком КБ. */
const MACHINE_WAIT_MS = 10_000;
/** Наивное время сервера — московское: план и таймер — по часам смотрящего от верного момента. */
const at = (value: string | null | undefined) => (value ? parseServerTime(value)?.toISOString() ?? value : null);

export function CuttingGroupCard({ group: initialGroup, readOnly, renderInstruction, mutate, onBehalfOf = "", performerId, busy = false, activeSession, canRefreshEtk = false, master = false, now: nowStrip = false }: {
  group: CuttingGroup;
  readOnly: boolean;
  renderInstruction: (row: CuttingMember, close: () => void) => ReactNode;
  mutate?: (key: string, action: () => Promise<unknown>) => Promise<void>;
  onBehalfOf?: string;
  performerId?: string;
  busy?: boolean;
  activeSession?: ProductionWorkSession | null;
  /** Master only: re-pin the unstarted group to the current ETK revision. */
  canRefreshEtk?: boolean;
  /** Норму группы видит только мастер; оператору она не нужна (владелец 20.11). */
  master?: boolean;
  /** Полоса «Сейчас» «Моих заданий» (редизайн 10.12, макет 07): группа — текущая или следующая работа. */
  now?: boolean;
}) {
  const [group, setGroup] = useState(initialGroup);
  useEffect(() => setGroup(initialGroup), [initialGroup]);
  const rows = cuttingRows(group);
  const [view, setView] = useState<"" | "submit" | "defect" | "ready" | "instruction" | "labels" | "downtime" | "remaining" | "outside" | "assign">("");
  const look = cuttingLook(group);
  const canPrint = useCanPrint();
  // «Печать этикеток»: printed / remaining per КБ from the print queue; reloaded after the print window closes.
  const [progress, setProgress] = useState<MarkingProgress | null>(null);
  const [progressError, setProgressError] = useState("");
  const [progressTick, setProgressTick] = useState(0);
  useEffect(() => {
    if (look !== "labels") return;
    let live = true;
    productionApi.markingProgress(group.id).then((answer) => { if (live) { setProgress(answer); setProgressError(""); } })
      .catch((reason) => { if (live) setProgressError(failureText(reason, "Сколько этикеток напечатано — не загружено")); });
    return () => { live = false; };
  }, [look, group.id, group.version, progressTick]);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const inFlight = useRef(false);
  const now = useNow(30_000);
  const session = group.session;
  const ownsSession = Boolean(session && (!performerId || session.operator_id === performerId));
  const disabled = busy || pending;
  const work = (action: string) => ({ onBehalfOf, key: `cut:${group.id}:${group.version}:${action}` });
  async function act(action: () => Promise<CuttingWorkResult>) {
    if (inFlight.current || busy) return;
    inFlight.current = true;
    setPending(true);
    setError("");
    const perform = async () => {
      try {
        const result = await action();
        setGroup(result.group);
        // «Готово по КБ» остаётся открытым: следующую КБ сдают в том же окне.
        setView((current) => current === "ready" ? current : "");
        return result;
      } catch (reason) {
        setError(failureText(reason, "Действие группы не выполнено"));
        throw reason;
      }
    };
    try { if (mutate) await mutate(group.id, perform); else await perform(); }
    catch { /* The actionable error stays in the card and open form. */ }
    finally { inFlight.current = false; setPending(false); }
  }
  // «Готово» по строке (владелец 20.11): годные одной КБ уходят общей сдачей группы с одной строкой; брак — окно «Брак…».
  const batch = look === "batch";
  const perRow = look === "cut" || look === "mixed" || batch;
  const [rowQty, setRowQty] = useState<Record<string, string>>({});
  const rowRetry = useRef<Record<string, { payload: string; key: string }>>({});
  const left = (row: CuttingMember) => Math.max(0, Number(row.operation_quantity) - Number(row.good) - Number(row.defects));
  // Ключ с уже сданным: после «Готово» поле возвращается к остатку само.
  const qtyKey = (row: CuttingMember) => `${row.id}:${row.good}:${row.defects}`;
  // ОБ.019 count of a strict cut group fills «Готово» of the КБ of that length (it used to fill «Сдать группу», which
  // «Брак…» opened — walk 09.12). Keyed like the typed value: after a hand-in the field returns to the remainder.
  // Read again after every hand-in (group.version): the server takes the handed-in pieces per КБ, so the line and the
  // pre-fill never stay from before. «Готово» waits for the answer — pressed earlier it would send the whole remainder.
  const [machine, setMachine] = useState<{ state: "idle" | "loading" | "ready" | "failed"; runs: CuttingMachineRun[]; filled: Record<string, string> }>(
    { state: "idle", runs: [], filled: {} });
  const live = !readOnly && Boolean(session) && ownsSession && session?.status === "В работе" && !group.partial_view;
  const machineCounted = (view === "ready" || view === "instruction") && perRow && !batch && live;
  useEffect(() => {
    if (!machineCounted) return;
    let alive = true;
    setMachine({ state: "loading", runs: [], filled: {} });
    // A hung request must not keep «Готово» locked: after MACHINE_WAIT_MS it counts as «счётчик недоступен».
    const timer = window.setTimeout(() => {
      if (!alive) return;
      alive = false;
      setMachine({ state: "failed", runs: [], filled: {} });
    }, MACHINE_WAIT_MS);
    machineControlApi.cuttingRuns(group.id).then((answer) => {
      if (!alive) return;
      if (!Array.isArray(answer?.runs)) { setMachine({ state: "failed", runs: [], filled: {} }); return; }
      const members = cuttingRows(group);
      const byId: Record<string, string> = Object.assign({}, ...answer.runs.filter((item) => item.count !== null)
        .map((item) => machineGood(members, item.length_mm, item.count ?? 0)));
      const filled = Object.fromEntries(members.filter((row) => row.id in byId).map((row) => [qtyKey(row), byId[row.id]]));
      setMachine({ state: "ready", runs: answer.runs, filled });
    }).catch(() => { if (alive) setMachine({ state: "failed", runs: [], filled: {} }); })
      .finally(() => window.clearTimeout(timer));
    return () => { alive = false; window.clearTimeout(timer); };
  }, [machineCounted, group.id, group.version]); // eslint-disable-line react-hooks/exhaustive-deps
  const machineWait = machineCounted && machine.state !== "ready" && machine.state !== "failed";
  const qtyOf = (row: CuttingMember) => rowQty[qtyKey(row)] ?? machine.filled[qtyKey(row)] ?? String(left(row));
  const qtyOk = (row: CuttingMember) => { const n = Number(qtyOf(row)); return Number.isInteger(n) && n > 0 && n <= left(row); };
  function rowDone(row: CuttingMember) {
    if (!qtyOk(row)) return;
    const result: CuttingSubmission[] = [{ member_id: row.id, good_quantity: qtyOf(row), defect_quantity: "0", defect_character: "", defect_description: "" }];
    const payload = JSON.stringify({ version: group.version, rows: result });
    if (rowRetry.current[row.id]?.payload !== payload) rowRetry.current[row.id] = { payload, key: crypto.randomUUID() };
    const key = rowRetry.current[row.id].key;
    void act(() => productionApi.submitCuttingGroup(group.id, group.version, result, { onBehalfOf, key }));
  }
  // Combined group: «Готово» / «Вернуть» per line; the same payload retried keeps its key (a lost reply never posts twice).
  const lineRetry = useRef<Record<string, { payload: string; key: string }>>({});
  function lineDone(line: CuttingLine, quantity: number) {
    const body = { version: group.version, member_id: line.member_id, line_key: line.key, quantity };
    const payload = JSON.stringify(body);
    const id = `${line.member_id}:${line.key}`;
    if (lineRetry.current[id]?.payload !== payload) lineRetry.current[id] = { payload, key: crypto.randomUUID() };
    const key = lineRetry.current[id].key;
    void act(async () => ({ ...(await productionApi.cuttingGroupLine(group.id, body, { onBehalfOf, key })), outputs: [] }));
  }
  // «Отметить готовыми · N» (макет 07): отмеченные строки по одной, каждая со свежей версией группы; отказ на строке
  // останавливает остальные, причина — в карточке, отмеченное до неё остаётся (каждая строка — своя запись сервера).
  /** Отмеченные строки по одной; ответ — какие прошли (галочки снимаются только с них, отказ оставляет остальные). */
  async function linesDone(items: Array<{ line: CuttingLine; quantity: number }>): Promise<string[]> {
    const passed: string[] = [];
    await act(async () => {
      let version = group.version;
      let last: CuttingWorkResult | null = null;
      for (const { line, quantity } of items) {
        const body = { version, member_id: line.member_id, line_key: line.key, quantity };
        const payload = JSON.stringify(body);
        const id = `${line.member_id}:${line.key}`;
        if (lineRetry.current[id]?.payload !== payload) lineRetry.current[id] = { payload, key: crypto.randomUUID() };
        const answer = await productionApi.cuttingGroupLine(group.id, body, { onBehalfOf, key: lineRetry.current[id].key });
        version = answer.group.version;
        setGroup(answer.group);
        passed.push(id);
        last = { ...answer, outputs: [] };
      }
      return last as CuttingWorkResult;
    });
    return passed;
  }
  const [instructionId, setInstructionId] = useState(rows[0]?.id ?? "");
  const instruction = rows.find((row) => row.id === instructionId) ?? rows[0];
  if (!rows.length) return null;
  const done = rows.every((row) => row.state === "done");
  const lines = batch ? batchLines(group) : [];
  const batchKind = group.kind ?? "cut";
  const progressOf = (row: CuttingMember) => progress?.rows.find((item) => item.task_id === row.task_id);
  const working = !readOnly && !done && ownsSession && session?.status === "В работе" && !group.partial_view;
  // Почему «Готово» по строке недоступно: видна не вся группа — сдают на полной карточке; группу ведёт другой — его
  // имя; своя на простое — закончить простой; иначе — начать.
  const waitHint = working ? undefined
    : group.partial_view ? "Видна не вся группа — сдают на полной карточке группы"
    : session && !ownsSession ? `Группу ведёт ${session.operator_name || "другой сотрудник"}`
      : session?.status === "Пауза" ? "Сначала закончите простой"
        : "Сначала нажмите «Начать»";
  const doneColumns: DataColumn<CuttingMember>[] = !perRow || readOnly ? [] : [
    { key: "left", title: "Осталось, шт", numeric: true, value: (row) => left(row) },
    { key: "qty", title: "Готово, шт", numeric: true, value: (row) => qtyOf(row), render: (row) => row.state === "done" ? "—"
      : <input type="number" name={`ready-${row.id}`} autoComplete="off" min="1" max={left(row)} step="1" inputMode="numeric" aria-label={`Сколько готово ${row.item}`}
        disabled={!working || disabled} value={qtyOf(row)} onChange={(event) => setRowQty((current) => ({ ...current, [qtyKey(row)]: event.target.value }))} /> },
    { key: "act", title: "", value: () => "", render: (row) => row.state === "done" ? <span className="cutting-row-done">Сдано</span>
      : <button type="button" className="primary small" disabled={!working || disabled || !qtyOk(row) || machineWait} aria-label={`Готово ${row.item}`}
        title={waitHint ?? (machineWait ? "Читается счётчик станка…" : undefined)} onClick={() => rowDone(row)}>Готово</button> },
  ];
  const kindColumns: Record<"cut" | "labels" | "tubes", DataColumn<CuttingMember>[]> = {
    cut: [
      { key: "item", title: "КБ", value: (row) => row.item, render: (row) => <b>{row.item}</b> },
      { key: "length", title: "Длина, мм", numeric: true, value: (row) => row.cut_length_mm == null ? null : Number(row.cut_length_mm) },
      { key: "blanks", title: "Шт.", numeric: true, value: (row) => Number(row.blank_quantity) },
      ...doneColumns,
    ],
    // Label pieces per КБ, then items still without their labels (numbered labels go by item serial).
    labels: [
      { key: "item", title: "КБ", value: (row) => row.item, render: (row) => <b>{row.item}</b> },
      { key: "total", title: "Этикеток, шт", numeric: true, value: (row) => progressOf(row)?.total_labels ?? null },
      { key: "printed", title: "Напечатано, шт", numeric: true, value: (row) => progressOf(row)?.printed_labels ?? null },
      { key: "remaining", title: "Осталось, шт", numeric: true, value: (row) => progressOf(row)?.remaining_labels ?? null },
      { key: "items", title: "Изделий без этикеток", numeric: true, value: (row) => progressOf(row)?.remaining ?? null },
    ],
    tubes: [],
  };
  const tubeRows = rows.flatMap((row) => row.tubes?.length
    ? row.tubes.map((tube, index) => ({ id: `${row.id}:${index}`, item: row.item, material: tube.material, length: Number(tube.length_mm), quantity: Number(tube.quantity) }))
    : [{ id: `${row.id}:-`, item: row.item, material: "—", length: null as number | null, quantity: null as number | null }]);
  // Card face (owner 23.11): the physical work of the group, КБ detail behind «Подробно».
  const tubes = look === "tubes" ? tubeTotals(rows) : null;
  const tubeHint = tubes ? tubeProjectHint(rows, tubes.rows) : [];
  const tubeTotalColumns: DataColumn<TubeTotal>[] = [
    { key: "material", title: "Материал", value: (row) => row.material || "—", grow: true, wrap: true },
    { key: "length", title: "Длина, мм", numeric: true, value: (row) => row.length },
    { key: "quantity", title: "План, шт", numeric: true, value: (row) => row.quantity },
  ];
  const labelSum = look === "labels" ? labelTotals(rows, progress) : null;
  const labelHint = labelSum && labelSum.remaining > 0 && cuttingProjects(rows).length > 1 ? sharesText(labelSum.projects) : "";
  const doneCount = rows.filter((row) => row.state === "done").length;
  const summary = look === "labels" || look === "tubes" || batch;
  const tubeColumns: DataColumn<(typeof tubeRows)[number]>[] = [
    { key: "item", title: "КБ", value: (row) => row.item, render: (row) => <b>{row.item}</b> },
    { key: "material", title: "Материал", value: (row) => row.material, grow: true },
    { key: "length", title: "Длина, мм", numeric: true, value: (row) => row.length },
    { key: "quantity", title: "Шт.", numeric: true, value: (row) => row.quantity },
  ];
  // Fixed labels can be left after every item's numbered ones are printed: the button follows label pieces, not items.
  const remainingLabels = progress?.remaining_labels ?? 0;
  const columns: DataColumn<CuttingMember>[] = [
    { key: "item", title: "КБ", value: (row) => row.item, render: (row) => <b>{row.item}</b> },
    { key: "name", title: "Изделие", value: (row) => row.name, grow: true, wrap: true },
    { key: "length", title: "Длина реза, мм", numeric: true, value: (row) => row.cut_length_mm == null ? null : Number(row.cut_length_mm) },
    { key: "assembly", title: "Сборок", numeric: true, value: (row) => row.assembly_quantity },
    { key: "blanks", title: "Заготовок", numeric: true, value: (row) => Number(row.blank_quantity) },
    { key: "quantity", title: "План ПФ, шт", numeric: true, value: (row) => Number(row.operation_quantity) },
    { key: "good", title: "Годные", numeric: true, value: (row) => Number(row.good) },
    { key: "defects", title: "Брак", numeric: true, value: (row) => Number(row.defects) },
    { key: "state", title: "Состояние", value: (row) => cuttingState[row.state] },
    ...doneColumns,
  ];
  const pieces = group.progress;
  const kbDone = group.progress?.kb_done ?? doneCount;
  const kbTotal = group.progress?.kb_total ?? rows.length;
  const batchTitle = `${cuttingKindTitle[batchKind]} · ${group.project} · ${rows.length} КБ`;
  const sizes = [...new Set(rows.map((row) => row.assembly_quantity))];
  const title = batch ? batchTitle : look === "mixed" ? `Резка · ${group.project} · ПФ-1 Заготовки · ${rows.length} КБ`
    : `${cuttingKindTitle[look as CuttingKind]} · ${group.project} · ${rows.length} КБ`;
  const worked = session ? clock(workedSeconds({ ...session, started_at: at(session.started_at) ?? session.started_at, pause_started_at: at(session.pause_started_at) }, now)) : "";
  const since = session ? formatMoment(at(session.started_at)).slice(-5) : "";
  const leftPieces = rows.reduce((total, row) => total + left(row), 0);
  return <section className={`mo-card cutting-group${done ? " done" : ""}${nowStrip ? " mo-now-group" : ""}${nowStrip && session?.status === "Пауза" ? " paused" : ""}`} aria-label={title}>
    {nowStrip && <div className="mo-now-kicker" role="status">{session && ownsSession ? `${session.status === "Пауза" ? "Простой" : "Сейчас в работе"} · с ${since} · ${worked}`
      : session ? `Группу ведёт ${session.operator_name || "другой сотрудник"}` : done ? "Выполнено" : "Следующая работа"}</div>}
    <div className="mo-h">
      <div className="mo-name"><h2><button type="button" className="link-button mo-instruction-title" aria-haspopup="dialog" onClick={() => setView("instruction")}>{title}</button></h2><small>{group.number} · {group.site}</small></div>
      <div className="mo-side">
        {!readOnly && !done && <>
          {!session && <button type="button" className="primary" disabled={disabled || Boolean(activeSession) || group.partial_view}
            aria-describedby={activeSession ? `cut-why-${group.id}` : undefined}
            onClick={() => void act(() => productionApi.startCuttingGroup(group.id, group.version, work("start")))}>Начать</button>}
          {/* Главное действие начатой группы с «Готово» по строкам — сдать готовые КБ (walk 08.12: были только «Брак…»,
              «Простой» и «Инструкция», поле «Готово» пряталось в окне инструкции). */}
          {working && perRow && !batch && <button type="button" className="primary" disabled={disabled} aria-haspopup="dialog"
            onClick={() => { setError(""); setView("ready"); }}>Готово…</button>}
          <button type="button" className="secondary" disabled={disabled || !ownsSession || session?.status !== "В работе" || group.partial_view}
            aria-haspopup="dialog" onClick={() => { setError(""); setView(perRow ? "defect" : "submit"); }}>{perRow ? "Брак…" : "Сдать…"}</button>
          {group.downtime ? <button type="button" className="secondary" disabled={disabled || !ownsSession || group.partial_view}
            onClick={() => void act(() => productionApi.cuttingDowntime(group.id, group.version, "stop", {}, work("downtime-stop")))}>Закончить простой</button>
            : <button type="button" className="secondary" disabled={disabled || !ownsSession || group.partial_view} aria-haspopup="dialog"
              onClick={() => { setError(""); setView("downtime"); }}>Простой</button>}
        </>}
        {batch && master && !readOnly && !done && !session && group.state === "open" && <button type="button" className="secondary" disabled={disabled}
          aria-haspopup="dialog" onClick={() => setView("assign")}>Назначить…</button>}
        {canRefreshEtk && !readOnly && group.state === "open" && group.etk_stale && <button type="button" className="secondary" disabled={disabled}
          onClick={() => void act(async () => ({ ...(await productionApi.refreshCuttingGroupEtk(group.id, group.version)), outputs: [] }))}>Обновить из ЭТК</button>}
        <button type="button" className="secondary" aria-haspopup="dialog" onClick={() => setView("instruction")}>{summary ? "Подробно" : "Инструкция"}</button>
        {look === "labels" && !readOnly && <button type="button" className="primary" disabled={disabled || group.partial_view || !progress || remainingLabels <= 0}
          aria-haspopup="dialog" onClick={() => setView("remaining")}>Печатать оставшиеся</button>}
        {look === "labels" && !readOnly && canPrint && <button type="button" className="secondary" disabled={disabled || group.partial_view}
          aria-haspopup="dialog" onClick={() => setView("outside")}>Отметить напечатанные вне ERP</button>}
        {(look === "mixed" || look === "labels") && <button type="button" className="secondary" aria-haspopup="dialog" onClick={() => setView("labels")}>Этикетки группы</button>}
        {!readOnly && !done && !session && activeSession && !group.partial_view && <small className="mo-why" id={`cut-why-${group.id}`}>Сначала сдайте начатую работу</small>}
      </div>
    </div>
    {nowStrip && <dl className="mo-now-facts">
      {pieces ? <div><dt>{batchKind === "labels" ? "Сделано этикеток" : batchKind === "tubes" ? "Сделано трубок" : "Сделано отрезков"}</dt><dd className="mo-now-big">{formatNumber(pieces.pieces_done)} из {formatNumber(pieces.pieces_total)}</dd></div>
        : <div><dt>Осталось сделать</dt><dd className="mo-now-big">{formatNumber(leftPieces)}{"\u00a0"}шт</dd></div>}
      {!batch && <div><dt>Сдано КБ</dt><dd className="mo-now-mid">{kbDone} из {kbTotal}</dd></div>}
    </dl>}
    {batch && <dl className="cutting-facts" aria-label="Сводка группы">
      <div><dt>Проект</dt><dd>{group.project}{sizes.length === 1 ? ` · партия ${formatNumber(sizes[0])} шт` : ""}</dd></div>
      <div><dt>Заказы</dt><dd>{taskRange(rows)}</dd></div>
      <div><dt>Сдано КБ</dt><dd>{kbDone} из {kbTotal}</dd></div>
      {pieces && !nowStrip && <div><dt>Выполнено</dt><dd>{formatNumber(pieces.pieces_done)} из {formatNumber(pieces.pieces_total)} шт
        <progress className="cutting-bar" max={pieces.pieces_total || 1} value={pieces.pieces_done} aria-label="Выполнено штук" /></dd></div>}
      <div><dt>Станок</dt><dd>{group.machine?.label ?? "—"}{group.machine?.unit_label ? ` · ${group.machine.unit_label}` : ""}</dd></div>
      <div><dt>Оператор</dt><dd>{session?.operator_name || "—"}</dd></div>
      <div><dt>Дата</dt><dd>{windowText(at(group.planned_start), at(group.planned_finish))}</dd></div>
      <div><dt>Статус</dt><dd>{done ? "Выполнено" : session ? (session.status === "Пауза" ? "Простой" : "В работе") : cuttingState[rows[0].state]}</dd></div>
    </dl>}
    {batch && <CuttingBatchTable kind={batchKind} lines={lines} canAct={!readOnly && !done} pending={disabled} waitHint={waitHint} onLine={lineDone} onLines={linesDone} />}
    <div className="mo-s mo-plan">План {windowText(at(group.planned_start), at(group.planned_finish))} {master && <> · норма {formatNumber(group.norm_seconds / 60)} мин</>}</div>
    {!batch && <div className="mo-s">{done ? "Выполнено" : summary ? `Сдано КБ: ${doneCount} из ${rows.length}`
      : `Осталось: ${rows.reduce((total, row) => total + left(row), 0)} шт`}</div>}
    {look === "labels" && <dl className="cutting-totals" role="group" aria-label="Этикетки группы, шт">
      <div><dt>Всего этикеток, шт</dt><dd>{labelSum ? formatNumber(labelSum.total) : "—"}</dd></div>
      <div><dt>Напечатано, шт</dt><dd>{labelSum ? formatNumber(labelSum.printed) : "—"}</dd></div>
      <div><dt>Осталось, шт</dt><dd>{labelSum ? formatNumber(labelSum.remaining) : "—"}</dd></div>
    </dl>}
    {labelHint && <div className="cutting-split">Осталось по проектам: {labelHint}</div>}
    {tubes && tubes.rows.length > 0 && <DataTable rows={tubes.rows} columns={tubeTotalColumns} rowKey={(row) => row.key} label="Трубки группы, итого"
      compactBelow={Infinity} pageSize={1000} phoneCards={false} />}
    {tubes && tubes.missing.length > 0 && <div className="warning-inline">Нет трубок в ЭТК: {tubes.missing.join(", ")}</div>}
    {tubeHint.length > 0 && <div className="cutting-split">По проектам: {tubeHint.length === 1 ? tubeHint[0]
      : <ul>{tubeHint.map((line) => <li key={line}>{line}</li>)}</ul>}</div>}
    {session && <div className="mo-fact" role="status">{session.status === "Пауза" ? "Простой" : "В работе"} · время {clock(workedSeconds({ ...session, started_at: at(session.started_at) ?? session.started_at, pause_started_at: at(session.pause_started_at) }, now))}
      {group.downtime && <> · {group.downtime.reason_name}{group.downtime.comment ? ` · ${group.downtime.comment}` : ""}</>}</div>}
    {group.partial_view && <div className="warning-inline">Показаны только назначенные вам КБ. Этикетки — для показанных КБ.</div>}
    {(group.machine_warnings ?? []).map((warning) => <div key={warning} className="warning-inline" role="status">{warning}</div>)}
    {error && !["submit", "defect", "downtime", "ready"].includes(view) && <div className="error-banner" role="alert">{error}</div>}
    {progressError && look === "labels" && <div className="error-banner" role="alert">{progressError}</div>}
    {view === "submit" && <GroupSubmit group={group} busy={disabled} error={error} close={() => setView("")}
      submit={(values, key) => act(() => productionApi.submitCuttingGroup(group.id, group.version, values, { onBehalfOf, key }))} />}
    {view === "defect" && <GroupDefect group={group} batch={batch} busy={disabled} error={error} close={() => setView("")}
      submit={(values, key) => act(() => productionApi.submitCuttingGroup(group.id, group.version, values, { onBehalfOf, key }))} />}
    {view === "downtime" && <GroupDowntime busy={disabled} error={error} close={() => setView("")}
      submit={(reason, comment, key) => act(() => productionApi.cuttingDowntime(group.id, group.version, "start", { reason, comment }, { onBehalfOf, key }))} />}
    {view === "labels" && <GroupLabels key={`${group.id}:${group.version}`} group={group} close={() => setView("")} />}
    {view === "remaining" && <MarkingPrintWindow source={{ group_id: group.id, version: group.version }} remaining title={`${group.project} · ${group.number}`}
      close={() => { setView(""); setProgressTick((tick) => tick + 1); }} />}
    {view === "assign" && <CuttingAssignWindow group={group} close={() => setView("")}
      onAssigned={setGroup}
      summary={`${group.project} · ${lines.length} строк · ${rows.length} КБ · ${formatNumber(group.progress?.pieces_total ?? 0)} шт`} />}
    {view === "outside" && <MarkingOutsideWindow group={group} close={() => setView("")} onChange={() => setProgressTick((tick) => tick + 1)} />}
    {view === "ready" && <PageWindow label="Готово по КБ" width={1280} close={() => { if (!disabled) setView(""); }}>
      <div className="panel cutting-group-instruction">
        <div className="manual-stock-head"><div><h2>Готово по КБ</h2><small>{title} · {group.number}</small></div>
          <button type="button" className="secondary" disabled={disabled} onClick={() => setView("")}>Закрыть</button></div>
        {error && <div className="error-banner" role="alert">{error}</div>}
        {waitHint && <div className="warning-inline">{waitHint}</div>}
        <MachineState machine={machine} counted={machineCounted} />
        <DataTable rows={rows} columns={look === "mixed" ? columns : kindColumns[look as "cut" | "labels" | "tubes"]} rowKey={rowKey} label="Готово по КБ группы" compactBelow={Infinity} pageSize={1000} phoneCards={false} />
      </div>
    </PageWindow>}
    {view === "instruction" && instruction && <PageWindow label={summary ? "Подробно по КБ" : "Инструкция группы резки"} width={1400} close={() => setView("")}>
      <div className="panel cutting-group-instruction">
      {error && <div className="error-banner" role="alert">{error}</div>}
      {progressError && look === "labels" && <div className="error-banner" role="alert">{progressError}</div>}
      {perRow && !readOnly && waitHint && <div className="warning-inline">{waitHint}</div>}
      <MachineState machine={machine} counted={machineCounted} />
      {look === "batch" ? null : look === "tubes"
        ? <DataTable rows={tubeRows} columns={tubeColumns} rowKey={(row) => row.id} label="Трубки по КБ" compactBelow={Infinity} pageSize={1000} phoneCards={false} />
        : <DataTable rows={rows} columns={look === "mixed" ? columns : kindColumns[look]} rowKey={rowKey} label={look === "labels" ? "Этикетки по КБ группы" : "КБ группы резки"} compactBelow={Infinity} pageSize={1000} phoneCards={false} />}
      <label className="cutting-instruction-picker">КБ<select value={instruction.id} onChange={(event) => setInstructionId(event.target.value)}>
        {rows.map((row) => <option key={row.id} value={row.id}>{row.item} · {row.name}</option>)}
      </select></label>
      {renderInstruction(instruction, () => setView(""))}
      </div>
    </PageWindow>}
  </section>;
}

function GroupSubmit({ group, close, submit, busy, error }: { group: CuttingGroup; close: () => void; busy: boolean; error: string;
  submit: (rows: CuttingSubmission[], key: string) => Promise<void> }) {
  const rows = cuttingRows(group);
  const retry = useRef({ payload: "", key: crypto.randomUUID() });
  const [values, setValues] = useState(() => Object.fromEntries(rows.map((row) => [row.id, {
    good: String(Math.max(0, Number(row.operation_quantity) - Number(row.good) - Number(row.defects))), defects: "0", character: "", description: "",
  }])));
  // Pieces counted by the machine card («Выполнение задания» on ОБ.019) fill «Годные» of the КБ of that length once.
  const [machineRuns, setMachineRuns] = useState<CuttingMachineRun[]>([]);
  useEffect(() => {
    let alive = true;
    machineControlApi.cuttingRuns(group.id).then((answer) => {
      if (!alive || !Array.isArray(answer?.runs)) return;
      setMachineRuns(answer.runs);
      const filled = Object.assign({}, ...answer.runs.filter((item) => item.count !== null)
        .map((item) => machineGood(rows, item.length_mm, item.count ?? 0)));
      if (Object.keys(filled).length) {
        setValues((current) => Object.fromEntries(Object.entries(current).map(([id, value]) =>
          [id, id in filled ? { ...value, good: filled[id] } : value])));
      }
    }).catch(() => { /* no machine count: the plan stays as before */ });
    return () => { alive = false; };
  }, [group.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const valid = rows.every((row) => {
    const v = values[row.id];
    return v.good !== "" && v.defects !== "" && Number.isInteger(Number(v.good)) && Number.isInteger(Number(v.defects)) && Number(v.good) >= 0 && Number(v.defects) >= 0
      && Number(v.good) + Number(v.defects) <= Number(row.operation_quantity) - Number(row.good) - Number(row.defects)
      && (Number(v.defects) === 0 || Boolean(v.character.trim() && v.description.trim()));
  }) && rows.some((row) => Number(values[row.id].good) + Number(values[row.id].defects) > 0);
  function save() {
    const result = rows.map((row) => ({ member_id: row.id, good_quantity: values[row.id].good, defect_quantity: values[row.id].defects,
      defect_character: values[row.id].character.trim(), defect_description: values[row.id].description.trim() }));
    const payload = JSON.stringify({ version: group.version, rows: result });
    if (retry.current.payload !== payload) retry.current = { payload, key: crypto.randomUUID() };
    void submit(result, retry.current.key);
  }
  const field = (row: CuttingMember, kind: "good" | "defects") => <input type="number" name={`${kind}-${row.id}`} autoComplete="off" min="0" step="1" inputMode="numeric"
    disabled={busy} aria-label={`${kind === "good" ? "Годные" : "Брак"} ${row.item}`} value={values[row.id][kind]}
    onChange={(event) => setValues((current) => ({ ...current, [row.id]: { ...current[row.id], [kind]: event.target.value } }))} />;
  return <PageWindow label="Сдать группу резки" width={1280} close={() => { if (!busy) close(); }}>
    <div className="panel cutting-submit">
      <h2>Сдать группу · {group.project} · {rows.length} КБ</h2>
      {error && <div className="error-banner" role="alert">{error}</div>}
      <MachineCounts runs={machineRuns} filled="годные заполнены, проверьте и укажите брак" />
      <DataTable rows={rows} rowKey={rowKey} label="Сдача по КБ" compactBelow={Infinity} pageSize={1000} columns={[
        { key: "item", title: "КБ", value: (row) => row.item },
        { key: "name", title: "Изделие", value: (row) => row.name, grow: true },
        { key: "quantity", title: "План ПФ, шт", numeric: true, value: (row) => Number(row.operation_quantity) },
        { key: "good", title: "Годные, шт ПФ", numeric: true, value: (row) => values[row.id].good, render: (row) => field(row, "good") },
        { key: "defects", title: "Брак, шт ПФ", numeric: true, value: (row) => values[row.id].defects, render: (row) => field(row, "defects") },
        { key: "reason", title: "Характер и описание брака", value: (row) => values[row.id].description, render: (row) => Number(values[row.id].defects) > 0 ? <div className="cutting-defect">
          <input disabled={busy} name={`character-${row.id}`} autoComplete="off" aria-label={`Характер брака ${row.item}`} placeholder="Характер…" maxLength={255} value={values[row.id].character}
            onChange={(event) => setValues((current) => ({ ...current, [row.id]: { ...current[row.id], character: event.target.value } }))} />
          <input disabled={busy} name={`description-${row.id}`} autoComplete="off" aria-label={`Описание брака ${row.item}`} placeholder="Описание…" maxLength={2000} value={values[row.id].description}
            onChange={(event) => setValues((current) => ({ ...current, [row.id]: { ...current[row.id], description: event.target.value } }))} />
        </div> : "—" },
      ]} />
      <div className="form-actions"><button type="button" className="secondary" disabled={busy} onClick={close}>Закрыть</button>
        <button type="button" className="primary" disabled={busy || !valid} onClick={save}>{busy ? "Сохранение…" : "Сдать группу"}</button></div>
    </div>
  </PageWindow>;
}

/** Closed ОБ.019 runs of the group not yet handed in: the count per wire length, or why it must be typed by hand. */
function MachineCounts({ runs, filled }: { runs: CuttingMachineRun[]; filled: string }) {
  return <>{runs.map((item) => <p key={item.run_id} className={item.count === null || item.unknown ? "warning-inline" : "cutting-machine-count"} role="status">
    {item.count === null
      ? `${item.inventory}: счётчик станка сброшен — введите годные длины ${item.length_mm.replace(".", ",")} мм вручную`
      : `Счётчик ${item.inventory}: ${formatNumber(item.count)} шт провода ${item.length_mm.replace(".", ",")} мм`
        + `${item.runs > 1 ? `, прогонов: ${item.runs}` : ""} (последний — ${formatMoment(at(item.closed_at))}) — ${filled}`
        + `${item.unknown ? "; часть прогонов без счётчика станка — добавьте их вручную" : ""}`}
  </p>)}</>;
}

/** The ОБ.019 count in «Готово по КБ» / «Инструкция»: the runs once read; unavailable — said, nothing pre-filled. */
function MachineState({ machine, counted }: { machine: { state: string; runs: CuttingMachineRun[] }; counted: boolean }) {
  if (!counted) return null;
  if (machine.state === "failed") return <p className="warning-inline" role="status">Счётчик станка недоступен — «Готово» заполнено остатком КБ, проверьте количество</p>;
  if (machine.state !== "ready") return <p className="cutting-machine-wait" role="status">Читается счётчик станка…</p>;
  return <MachineCounts runs={machine.runs} filled="«Готово» заполнено, проверьте" />;
}

const lineText = (line: CuttingLine) => [[...new Set([line.art, line.name, line.text].filter(Boolean))].join(" "),
  line.length_mm == null ? "" : `${formatNumber(line.length_mm)} мм`].filter(Boolean).join(" · ");

/** «Брак…» of a group with per-row / per-line «Готово» (walk 09.12): records a defect only — one КБ, which cut, how many
 *  sets, its character and description. Good is handed in by «Готово»; this window never hands in good. */
function GroupDefect({ group, batch, close, submit, busy, error }: { group: CuttingGroup; batch: boolean; close: () => void;
  busy: boolean; error: string; submit: (rows: CuttingSubmission[], key: string) => Promise<void> }) {
  const leftOf = (row: CuttingMember) => Math.max(0, Number(row.operation_quantity) - Number(row.good) - Number(row.defects));
  const rows = cuttingRows(group).filter((row) => leftOf(row) > 0);
  const [memberId, setMemberId] = useState(rows[0]?.id ?? "");
  const [lineKey, setLineKey] = useState("");
  const [quantity, setQuantity] = useState("1");
  const [character, setCharacter] = useState("");
  const [description, setDescription] = useState("");
  const retry = useRef({ payload: "", key: crypto.randomUUID() });
  const row = rows.find((item) => item.id === memberId);
  const lines = batch ? batchLines(group).filter((line) => line.member_id === memberId) : [];
  const line = lines.find((item) => item.key === lineKey);
  const count = Number(quantity);
  const max = row ? leftOf(row) : 0;
  const valid = Boolean(row) && Number.isInteger(count) && count > 0 && count <= max && Boolean(character.trim())
    && Boolean(description.trim()) && (!lines.length || Boolean(line));
  function save() {
    if (!row || !valid) return;
    const text = line ? `Отрезок: ${lineText(line)}. ${description.trim()}` : description.trim();
    const result: CuttingSubmission[] = [{ member_id: row.id, good_quantity: "0", defect_quantity: String(count),
      defect_character: character.trim(), defect_description: text.slice(0, 2000) }];
    const payload = JSON.stringify({ version: group.version, rows: result });
    if (retry.current.payload !== payload) retry.current = { payload, key: crypto.randomUUID() };
    void submit(result, retry.current.key);
  }
  return <PageWindow label="Брак группы резки" width={640} close={() => { if (!busy) close(); }}>
    <div className="panel cutting-defect-form">
      <h2>Брак · {group.project} · {group.number}</h2>
      {error && <div className="error-banner" role="alert">{error}</div>}
      {!rows.length && <div className="empty">Все КБ группы сданы — брак записывать некуда.</div>}
      {rows.length > 0 && <div className="form-grid">
        <label className="wide">КБ<select name="defect-member" disabled={busy} value={memberId}
          onChange={(event) => { setMemberId(event.target.value); setLineKey(""); }}>
          {rows.map((item) => <option key={item.id} value={item.id}>{item.item} · {item.name}</option>)}
        </select></label>
        {lines.length > 0 && <label className="wide">Отрезок<select name="defect-line" disabled={busy} value={lineKey} onChange={(event) => setLineKey(event.target.value)}>
          <option value="">Выберите отрезок…</option>
          {lines.map((item) => <option key={item.key} value={item.key}>{lineText(item)}</option>)}
        </select></label>}
        <label>Брак, шт ПФ<input type="number" name="defect-quantity" autoComplete="off" min="1" max={max} step="1" inputMode="numeric"
          disabled={busy} value={quantity} onChange={(event) => setQuantity(event.target.value)} /></label>
        <label>Осталось сдать, шт ПФ<output className="num">{formatNumber(max)}</output></label>
        <label className="wide">Характер брака<input name="defect-character" autoComplete="off" maxLength={255} disabled={busy}
          value={character} onChange={(event) => setCharacter(event.target.value)} /></label>
        <label className="wide">Описание брака<input name="defect-description" autoComplete="off" maxLength={1700} disabled={busy}
          value={description} onChange={(event) => setDescription(event.target.value)} /></label>
      </div>}
      <div className="form-actions"><button type="button" className="secondary" disabled={busy} onClick={close}>Закрыть</button>
        <button type="button" className="primary" disabled={busy || !valid} onClick={save}>{busy ? "Сохранение…" : "Записать брак"}</button></div>
    </div>
  </PageWindow>;
}

function GroupDowntime({ busy, error, close, submit }: { busy: boolean; error: string; close: () => void;
  submit: (reason: DowntimeReason, comment: string, key: string) => Promise<void> }) {
  const [reason, setReason] = useState<DowntimeReason>("no_material");
  const [comment, setComment] = useState("");
  const retry = useRef({ payload: "", key: crypto.randomUUID() });
  function save() {
    const payload = JSON.stringify({ reason, comment: comment.trim() });
    if (retry.current.payload !== payload) retry.current = { payload, key: crypto.randomUUID() };
    void submit(reason, comment.trim(), retry.current.key);
  }
  return <PageWindow label="Простой группы резки" width={560} close={() => { if (!busy) close(); }}>
    <div className="panel"><h2>Простой группы резки</h2>
      {error && <div className="error-banner" role="alert">{error}</div>}
      <label>Причина<select name="reason" autoComplete="off" disabled={busy} value={reason} onChange={(event) => setReason(event.target.value as DowntimeReason)}>
        {DOWNTIME_REASONS.map((item) => <option key={item.key} value={item.key}>{item.name}</option>)}
      </select></label>
      <label>Комментарий<textarea name="comment" autoComplete="off" disabled={busy} maxLength={500} value={comment} onChange={(event) => setComment(event.target.value)} /></label>
      <div className="form-actions"><button className="secondary" disabled={busy} onClick={close}>Закрыть</button>
        <button className="primary" disabled={busy || (reason === "other" && !comment.trim())} onClick={save}>Начать простой</button></div>
    </div>
  </PageWindow>;
}

function GroupLabels({ group, close }: { group: CuttingGroup; close: () => void }) {
  const [printing, setPrinting] = useState(false);
  const canPrint = useCanPrint();
  const [labels, setLabels] = useState<CuttingLabel[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    async function load() {
      const rows = cuttingRows(group);
      const ranges: Record<string, MarkSerialRange> = {};
      // ETK reads can register label issuance. Fetch only on demand, with bounded concurrency.
      const numbered = rows.filter((row) => row.labels.some((mark) => hasMarkSerial(String(mark.text ?? ""))));
      for (let i = 0; i < numbered.length; i += 4) {
        if (!live) return;
        await Promise.all(numbered.slice(i, i + 4).map(async (row) => {
          const result = await productionApi.operationEtk(row.task_id, row.operation_id);
          if (result.serial) ranges[row.id] = result.serial;
        }));
      }
      const result = cuttingLabels(group, ranges);
      if (live) setLabels(result);
    }
    void load().catch((reason) => { if (live) setError(failureText(reason, "Этикетки группы не загружены")); });
    return () => { live = false; };
  }, [group]);
  return <PageWindow label="Этикетки группы" width={1280} close={close}>
    <div className="panel cutting-labels">
      <div className="manual-stock-head"><h2>Этикетки группы · {group.project}</h2>
        {canPrint && <button type="button" className="primary" disabled={!labels?.length || Boolean(error) || group.partial_view} aria-haspopup="dialog" onClick={() => setPrinting(true)}>Печатать все</button>}
        {canPrint && <button type="button" className="secondary" disabled={!labels?.length || Boolean(error)} onClick={() => labels && openPrintDocument("Этикетки группы", [cuttingLabelsPage(group, labels)])}>Список / PDF</button>}
        <button type="button" className="secondary" onClick={close}>Закрыть</button>
      </div>
      {error && <div className="error-banner" role="alert">{error}</div>}
      {!labels && !error && <div className="empty" role="status">Загрузка…</div>}
      {labels && <>
        <p className="num" role="status">{cuttingLabelsTitle(labels)}</p>
        <DataTable rows={labels} rowKey={(row) => row.id} label="Общий список этикеток" compactBelow={Infinity} pageSize={10000} emptyText="В выданных инструкциях группы нет этикеток." columns={[
          { key: "item", title: "КБ", value: (row) => row.item },
          { key: "text", title: "Надпись", value: (row) => row.text, grow: true, wrap: true },
          { key: "material", title: "Материал", value: (row) => row.material },
          { key: "place", title: "Место", value: (row) => row.place },
          { key: "length", title: "Длина, мм", value: (row) => row.length, align: "right" },
          { key: "quantity", title: "Количество", numeric: true, value: (row) => row.quantity, render: (row) => `× ${formatNumber(row.quantity)}` },
        ]} />
      </>}
      {printing && <MarkingPrintWindow source={{ group_id: group.id, version: group.version }} title={`${group.project} · ${group.number}`} close={() => setPrinting(false)} />}
    </div>
  </PageWindow>;
}
