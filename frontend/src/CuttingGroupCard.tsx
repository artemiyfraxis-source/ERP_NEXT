import { useEffect, useRef, useState, type ReactNode } from "react";
import { failureText, productionApi, type ProductionBox, type ProductionWorkSession } from "./api";
import { BoxLabelPanel } from "./BoxLabel";
import { CountStepper, wholePieces } from "./CountStepper";
import { DataTable, type DataColumn } from "./DataTable";
import { PageWindow } from "./PageWindow";
import { formatMoment, formatNumber } from "./format";
import { machineControlApi, type CuttingMachineRun } from "./machineControlApi";
import { windowText } from "./productionGraph";
import { cuttingLabels, cuttingRows, cuttingState, cuttingLabelsPage, cuttingLabelsTitle, cuttingKindTitle, cuttingLook, cuttingProjects, batchLines, taskRange, type CuttingKind, type CuttingLine, labelTotals, machineGood, sharesText, tubeProjectHint, tubeTotals, type CuttingGroup, type MarkingProgress, type CuttingLabel, type CuttingMember, type CuttingOutput, type CuttingSubmission, type CuttingWorkResult, type TubeTotal } from "./cuttingGroups";
import { clock, useNow, workedSeconds } from "./productionTime";
import { DOWNTIME_REASONS, refreshOpenDowntimes, useOpenDowntimes, type Downtime, type DowntimeReason } from "./downtimeApi";
import type { MarkSerialRange } from "./markSerial";
import { hasMarkSerial } from "./markSerial";
import { openPrintDocument } from "./print";
import { useCanPrint } from "./rights";
import { MarkingPrintWindow } from "./MarkingPrintWindow";
import { MarkingOutsideWindow } from "./MarkingOutsideWindow";
import { parseServerTime } from "./serverTime";
import { CuttingAssignWindow, CuttingBatchTable } from "./CuttingBatchTable";
import "./productionQueue.css";
import "./cuttingGroups.css";

const rowKey = (row: CuttingMember) => row.id;
/** Сколько ждать счётчик станка, прежде чем открыть «Готово» с остатком КБ. */
const MACHINE_WAIT_MS = 10_000;
/** Наивное время сервера — московское: план и таймер — по часам смотрящего от верного момента. */
const at = (value: string | null | undefined) => (value ? parseServerTime(value)?.toISOString() ?? value : null);
const hhmm = (value: string | null | undefined) => formatMoment(at(value)).slice(-5);
/** «КБ1, КБ2, КБ3»; больше четырёх — «КБ1…КБ12». */
const kbList = (rows: readonly CuttingMember[]) => rows.length <= 4 ? rows.map((row) => row.item).join(", ")
  : `${rows[0].item}…${rows[rows.length - 1].item}`;

/** Коробка из ответа сдачи группы для «Подпишите коробку»; ответ старого сервера без кода — только номер учёта. */
function shownBox(output: CuttingOutput): ProductionBox | undefined {
  if (output.box_code === undefined || output.quantity === undefined) return undefined;
  return {
    id: output.box_id, number: output.box_number, code: output.box_code, version: 0, task_id: "", operation_id: "",
    item: output.item ?? "", operation_position: output.operation_position ?? 0, operator_id: "", quantity: output.quantity,
    consumed: "0", reserved: "0", rejected: "0", available: output.quantity, status: "", created_at: output.closed_at ?? "",
    closed_at: output.closed_at ?? null, closed_by: null, confirmed_at: null, confirmed_by: null, return_reason: "",
  };
}

/** Открытый простой этого исполнителя на операциях группы, отмеченный до «Начать» (MYOPS-14): сессии нет, поэтому его
 *  нет в ответе группы — он виден в общем списке открытых простоев. */
function DowntimeBefore({ operations, performerId, onChange }: { operations: string[]; performerId?: string; onChange: (item: Downtime | null) => void }) {
  const { items } = useOpenDowntimes();
  const found = items?.find((item) => item.open !== false && item.operation_id !== null && operations.includes(item.operation_id)
    && (!performerId || item.operator_id === performerId)) ?? null;
  const id = found?.id ?? "";
  useEffect(() => { onChange(found); }, [id]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => onChange(null), []); // eslint-disable-line react-hooks/exhaustive-deps
  return null;
}

export function CuttingGroupCard({ group: initialGroup, readOnly, renderInstruction, mutate, onBehalfOf = "", performerId, busy = false, activeSession, canRefreshEtk = false, master = false }: {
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
  /** Полоса «Сейчас» «Моих заданий»; вид у группы один — и в полосе, и в окне из «Дальше» (редизайн 17.12). */
  now?: boolean;
}) {
  const [group, setGroup] = useState(initialGroup);
  useEffect(() => setGroup(initialGroup), [initialGroup]);
  const rows = cuttingRows(group);
  const [view, setView] = useState<"" | "submit" | "defect" | "ready" | "instruction" | "labels" | "downtime" | "remaining" | "outside" | "assign" | "materials">("");
  const [instructionId, setInstructionId] = useState(rows[0]?.id ?? "");
  const [rowQty, setRowQty] = useState<Record<string, string>>({});
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  // Без ключа у карточки (ProductionQueue) React отдаёт эту же карточку следующей группе: окна прежней группы на новую
  // не переходят (walk 17.12, MYOPS-06 — «Готово по КБ» группы, которую оператор не открывал).
  const shownId = useRef(initialGroup.id);
  useEffect(() => {
    if (shownId.current === initialGroup.id) return;
    shownId.current = initialGroup.id;
    setView(""); setRowQty({}); setError(""); setInstructionId(cuttingRows(initialGroup)[0]?.id ?? "");
  }, [initialGroup.id]); // eslint-disable-line react-hooks/exhaustive-deps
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
  const inFlight = useRef(false);
  // «Подпишите коробку» после сдачи (MYOPS-07): коробки по одной. Пока оператор их не подписал, действие не кончено —
  // очередь не перезагружается и карточка не уходит (иначе код исчез бы вместе с ней); уход со страницы отпускает.
  const [boxes, setBoxes] = useState<CuttingOutput[]>([]);
  const labelled = useRef<(() => void) | null>(null);
  useEffect(() => () => { labelled.current?.(); labelled.current = null; }, []);
  const nextBox = () => setBoxes((current) => {
    const rest = current.slice(1);
    if (!rest.length) { labelled.current?.(); labelled.current = null; }
    return rest;
  });
  const now = useNow(30_000);
  const session = group.session;
  const ownsSession = Boolean(session && (!performerId || session.operator_id === performerId));
  const disabled = busy || pending;
  const work = (action: string) => ({ onBehalfOf, key: `cut:${group.id}:${group.version}:${action}` });
  async function act(action: () => Promise<CuttingWorkResult>) {
    // Второе нажатие, пока первое не кончилось (и пока подписывают коробки), ничего не шлёт.
    if (inFlight.current || busy) return;
    inFlight.current = true;
    setPending(true);
    setError("");
    const perform = async () => {
      try {
        const result = await action();
        setGroup(result.group);
        // «Готово по КБ» остаётся открытым, пока есть что сдавать: следующую КБ сдают в том же окне.
        const open = cuttingRows(result.group).some((row) => row.state !== "done");
        setView((current) => current === "ready" && open ? current : "");
        const fresh = (result.outputs ?? []).filter((output) => output.box_number);
        if (fresh.length) await new Promise<void>((resolve) => { labelled.current = resolve; setBoxes(fresh); });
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
  // Целые штуки: «11,5» — отказ с причиной, не 115 (MYOPS-11).
  const qtyValue = (row: CuttingMember) => wholePieces(qtyOf(row), null);
  const qtyOk = (row: CuttingMember) => { const n = qtyValue(row); return n !== null && n > 0 && n <= left(row); };
  function rowDone(row: CuttingMember) {
    if (!qtyOk(row)) return;
    const result: CuttingSubmission[] = [{ member_id: row.id, good_quantity: String(qtyValue(row)), defect_quantity: "0", defect_character: "", defect_description: "" }];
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
  const done = rows.length > 0 && rows.every((row) => row.state === "done");
  // Простой до «Начать» (MYOPS-14) — из открытых простоев; у начатой группы простой приходит в ответе группы.
  const [before, setBefore] = useState<Downtime | null>(null);
  const watchBefore = !readOnly && !session && !done && !group.partial_view && rows.length > 0;
  const stoppedBefore = watchBefore ? before : null;
  const instruction = rows.find((row) => row.id === instructionId) ?? rows[0];
  if (!rows.length) return null;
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
  const badRows = (view === "ready" || view === "instruction") && perRow && !batch && working ? rows.filter((row) => row.state !== "done" && !qtyOk(row)) : [];
  const readyWhy = badRows.length > 0 ? <p className="cutting-why" role="status">«Готово» — целое число штук от 1 до остатка КБ: {badRows.map((row) => row.item).join(", ")}</p> : null;
  const doneColumns: DataColumn<CuttingMember>[] = !perRow || readOnly ? [] : [
    { key: "left", title: "Осталось, шт", numeric: true, value: (row) => left(row) },
    { key: "qty", title: "Готово, шт", numeric: true, value: (row) => qtyOf(row), render: (row) => row.state === "done" ? "—"
      : <input type="text" name={`ready-${row.id}`} autoComplete="off" inputMode="numeric" aria-label={`Сколько готово ${row.item}`}
        aria-invalid={working && !qtyOk(row) ? true : undefined} disabled={!working || disabled} value={qtyOf(row)}
        onChange={(event) => setRowQty((current) => ({ ...current, [qtyKey(row)]: event.target.value }))} /> },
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
  // Трубки группы (owner 23.11) — за «Материалы»: на полосе только работа и одна главная кнопка (MYOPS-13).
  const tubes = look === "tubes" ? tubeTotals(rows) : null;
  const tubeHint = tubes ? tubeProjectHint(rows, tubes.rows) : [];
  const tubeTotalColumns: DataColumn<TubeTotal>[] = [
    { key: "material", title: "Материал", value: (row) => row.material || "—", grow: true, wrap: true },
    { key: "length", title: "Длина, мм", numeric: true, value: (row) => row.length },
    { key: "quantity", title: "План, шт", numeric: true, value: (row) => row.quantity },
  ];
  const labelSum = look === "labels" ? labelTotals(rows, progress) : null;
  const labelHint = labelSum && labelSum.remaining > 0 && cuttingProjects(rows).length > 1 ? sharesText(labelSum.projects) : "";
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
  const kbDone = group.progress?.kb_done ?? rows.filter((row) => row.state === "done").length;
  const kbTotal = group.progress?.kb_total ?? rows.length;
  const batchTitle = `${cuttingKindTitle[batchKind]} · ${group.project} · ${rows.length} КБ`;
  const sizes = [...new Set(rows.map((row) => row.assembly_quantity))];
  const title = batch ? batchTitle : look === "mixed" ? `Резка · ${group.project} · ПФ 1 Заготовки · ${rows.length} КБ`
    : `${cuttingKindTitle[look as CuttingKind]} · ${group.project} · ${rows.length} КБ`;
  const worked = session ? clock(workedSeconds({ ...session, started_at: at(session.started_at) ?? session.started_at, pause_started_at: at(session.pause_started_at) }, now)) : "";
  const leftPieces = rows.reduce((total, row) => total + left(row), 0);
  // Полоса группы (редизайн 17.12, макет docs/design/op-group-1217): как полоса операции — что идёт, крупно сколько
  // осталось, одна главная кнопка по состоянию, ниже второстепенные парами и «Простой…» отдельной строкой.
  const stopped = session && ownsSession ? group.downtime ?? null : stoppedBefore;
  const paused = Boolean(stopped) || session?.status === "Пауза";
  const kicker = done ? "Выполнено"
    : session && !ownsSession ? `Группу ведёт ${session.operator_name || "другой сотрудник"}`
      : stopped ? `Простой · ${stopped.reason_name} · с ${hhmm(stopped.started_at)}`
        : session?.status === "Пауза" ? `Простой · ${worked}`
          : session ? `Сейчас в работе · с ${hhmm(session.started_at)} · ${worked}` : "Следующая работа";
  const canAct = !readOnly && !done && !group.partial_view;
  const startBlocked = Boolean(activeSession);
  const start = (className: string) => <button key="start" type="button" className={className} disabled={disabled || startBlocked}
    aria-describedby={startBlocked ? `cut-why-${group.id}` : undefined}
    onClick={() => void act(async () => {
      const result = await productionApi.startCuttingGroup(group.id, group.version, work("start"));
      // «Начать» заканчивает свой открытый простой (`end_own_downtime`): общий список простоев читается сразу, не через минуту.
      void refreshOpenDowntimes();
      return result;
    })}>Начать</button>;
  const stopDowntime = <button type="button" className="primary mo-now-go" disabled={disabled}
    onClick={() => void act(async () => {
      const result = await productionApi.cuttingDowntime(group.id, group.version, "stop", {}, work("downtime-stop"));
      if (!session) void refreshOpenDowntimes();
      return result;
    })}>Закончить простой</button>;
  const handIn = <button key="hand-in" type="button" className={perRow ? "secondary" : "primary mo-now-go"} disabled={disabled || !working}
    aria-haspopup="dialog" onClick={() => { setError(""); setView(perRow ? "defect" : "submit"); }}>{perRow ? "Брак…" : "Сдать…"}</button>;
  const primary = !canAct ? null
    : stopped && (!session || ownsSession) ? stopDowntime
      : !session ? start("primary mo-now-go")
        : working && perRow && !batch ? <button type="button" className="primary mo-now-go" disabled={disabled} aria-haspopup="dialog"
          onClick={() => { setError(""); setView("ready"); }}>Готово…</button>
          : working && !perRow ? handIn : null;
  const secondaries = [
    canAct && stopped && !session ? start("secondary") : null,
    canAct && working && perRow ? handIn : null,
    look === "tubes" ? <button key="materials" type="button" className="secondary" aria-haspopup="dialog" onClick={() => setView("materials")}>Материалы</button> : null,
    look === "labels" && !readOnly ? <button key="remaining" type="button" className="secondary" disabled={disabled || group.partial_view || !progress || remainingLabels <= 0}
      aria-haspopup="dialog" onClick={() => setView("remaining")}>Печатать оставшиеся</button> : null,
    look === "mixed" || look === "labels" ? <button key="labels" type="button" className="secondary" aria-haspopup="dialog" onClick={() => setView("labels")}>Этикетки группы</button> : null,
    batch && master && !readOnly && !done && !session && group.state === "open" ? <button key="assign" type="button" className="secondary" disabled={disabled}
      aria-haspopup="dialog" onClick={() => setView("assign")}>Назначить…</button> : null,
    canRefreshEtk && !readOnly && group.state === "open" && group.etk_stale ? <button key="refresh" type="button" className="secondary" disabled={disabled}
      onClick={() => void act(async () => ({ ...(await productionApi.refreshCuttingGroupEtk(group.id, group.version)), outputs: [] }))}>Обновить из ЭТК</button> : null,
    <button key="instruction" type="button" className="secondary" aria-haspopup="dialog" onClick={() => setView("instruction")}>{summary ? "Подробно" : "Инструкция"}</button>,
  ].filter(Boolean);
  const pairs = Array.from({ length: Math.ceil(secondaries.length / 2) }, (_, index) => secondaries.slice(index * 2, index * 2 + 2));
  // «Простой…» — и до «Начать» (MYOPS-14): «нет материала» чаще всего тогда; у начатой — только своей и в работе.
  const downtimeButton = canAct && !stopped && (!session || (ownsSession && session.status === "В работе"))
    ? <button type="button" className="secondary" disabled={disabled} aria-haspopup="dialog" onClick={() => { setError(""); setView("downtime"); }}>Простой…</button> : null;
  const boxPanel = boxes[0] ? <BoxLabelPanel key={boxes[0].box_id} number={boxes[0].box_number} box={shownBox(boxes[0])}
    stage={cuttingKindTitle[look === "batch" || look === "mixed" ? batchKind : look]} close={nextBox} /> : null;
  return <section className={`mo-now cutting-strip cutting-group${session && !paused ? " run" : ""}${paused ? " stopped" : ""}${done ? " done" : ""}`} aria-label={title}>
    {watchBefore && <DowntimeBefore operations={rows.map((row) => row.operation_id)} performerId={performerId} onChange={setBefore} />}
    <div className="mo-now-main">
      <div className="mo-now-kicker" role="status">{kicker}</div>
      <h2 className="mo-now-title"><button type="button" className="link-button mo-instruction-title" aria-haspopup="dialog" onClick={() => setView("instruction")}>{title}</button></h2>
      <div className="mo-now-sub"><b>{group.number}</b> · {group.site} · {kbList(rows)} · план {windowText(at(group.planned_start), at(group.planned_finish))}
        {master && <> · норма {formatNumber(group.norm_seconds / 60)} мин</>}{stopped?.comment ? ` · ${stopped.comment}` : ""}</div>
      <dl className="mo-now-facts">
        {batch && pieces ? <div><dt>{batchKind === "labels" ? "Сделано этикеток" : batchKind === "tubes" ? "Сделано трубок" : "Сделано отрезков"}</dt>
          <dd className="mo-now-big">{formatNumber(pieces.pieces_done)} из {formatNumber(pieces.pieces_total)}</dd></div>
          : look === "labels" ? <>
            <div><dt>Осталось этикеток</dt><dd className="mo-now-big">{labelSum ? `${formatNumber(labelSum.remaining)} шт` : "—"}</dd></div>
            <div><dt>Напечатано</dt><dd className="mo-now-mid">{labelSum ? `${formatNumber(labelSum.printed)} из ${formatNumber(labelSum.total)}` : "—"}</dd></div>
          </>
          : <div><dt>Осталось сделать</dt><dd className="mo-now-big">{formatNumber(leftPieces)}{" "}шт</dd></div>}
        {rows.length > 1 && <div><dt>Сдано КБ</dt><dd className="mo-now-mid">{kbDone} из {kbTotal}</dd></div>}
      </dl>
    </div>
    <div className="mo-now-actions">
      {primary}
      {pairs.map((pair, index) => <div key={index} className="mo-now-pair">{pair}</div>)}
      {downtimeButton}
      {canAct && !session && startBlocked && <small className="mo-why" id={`cut-why-${group.id}`}>Сначала сдайте начатую работу</small>}
    </div>
    <div className="cutting-strip-wide">
      {labelHint && <div className="cutting-split">Осталось по проектам: {labelHint}</div>}
      {tubes && tubes.missing.length > 0 && <div className="warning-inline">Нет трубок в ЭТК: {tubes.missing.join(", ")}</div>}
      {group.partial_view && <div className="warning-inline">Показаны только назначенные вам КБ. Этикетки — для показанных КБ.</div>}
      {(group.machine_warnings ?? []).map((warning) => <div key={warning} className="warning-inline" role="status">{warning}</div>)}
      {error && !["submit", "defect", "downtime", "ready"].includes(view) && <div className="error-banner" role="alert">{error}</div>}
      {progressError && look === "labels" && <div className="error-banner" role="alert">{progressError}</div>}
      {batch && <dl className="cutting-facts" aria-label="Сводка группы">
        <div><dt>Проект</dt><dd>{group.project}{sizes.length === 1 ? ` · партия ${formatNumber(sizes[0])} шт` : ""}</dd></div>
        <div><dt>Заказы</dt><dd>{taskRange(rows)}</dd></div>
        <div><dt>Станок</dt><dd>{group.machine?.label ?? "—"}{group.machine?.unit_label ? ` · ${group.machine.unit_label}` : ""}</dd></div>
        <div><dt>Оператор</dt><dd>{session?.operator_name || "—"}</dd></div>
      </dl>}
      {batch && <CuttingBatchTable kind={batchKind} lines={lines} canAct={!readOnly && !done} pending={disabled} waitHint={waitHint} onLine={lineDone} onLines={linesDone} />}
    </div>
    {view !== "ready" && boxPanel}
    {view === "submit" && <GroupSubmit group={group} title={title} busy={disabled} error={error} close={() => setView("")}
      submit={(values, key) => act(() => productionApi.submitCuttingGroup(group.id, group.version, values, { onBehalfOf, key }))} />}
    {view === "defect" && <GroupDefect group={group} batch={batch} busy={disabled} error={error} close={() => setView("")}
      submit={(values, key) => act(() => productionApi.submitCuttingGroup(group.id, group.version, values, { onBehalfOf, key }))} />}
    {view === "downtime" && <GroupDowntime title={`${title} · ${group.number}`} busy={disabled} error={error} close={() => setView("")}
      submit={(reason, comment, key) => act(async () => {
        const result = await productionApi.cuttingDowntime(group.id, group.version, "start", { reason, comment }, { onBehalfOf, key });
        if (!session) void refreshOpenDowntimes();
        return result;
      })} />}
    {view === "labels" && <GroupLabels key={`${group.id}:${group.version}`} group={group} close={() => setView("")}
      outside={look === "labels" && !readOnly && canPrint ? () => setView("outside") : undefined} />}
    {view === "remaining" && <MarkingPrintWindow source={{ group_id: group.id, version: group.version }} remaining title={`${group.project} · ${group.number}`}
      close={() => { setView(""); setProgressTick((tick) => tick + 1); }} />}
    {view === "assign" && <CuttingAssignWindow group={group} close={() => setView("")}
      onAssigned={setGroup}
      summary={`${group.project} · ${lines.length} строк · ${rows.length} КБ · ${formatNumber(group.progress?.pieces_total ?? 0)} шт`} />}
    {view === "outside" && <MarkingOutsideWindow group={group} close={() => setView("")} onChange={() => setProgressTick((tick) => tick + 1)} />}
    {view === "materials" && tubes && <PageWindow label="Материалы группы" size="m" close={() => setView("")}>
      <div className="panel cutting-group-instruction">
        <div className="manual-stock-head"><div><h2>Материалы</h2><small>{title} · {group.number}</small></div>
          <button type="button" className="win-x" aria-label="Закрыть" onClick={() => setView("")}>×</button></div>
        {tubes.missing.length > 0 && <div className="warning-inline">Нет трубок в ЭТК: {tubes.missing.join(", ")}</div>}
        <DataTable rows={tubes.rows} columns={tubeTotalColumns} rowKey={(row) => row.key} label="Трубки группы, итого"
          compactBelow={Infinity} pageSize={1000} phoneCards={false} emptyText="В ЭТК группы нет трубок." />
        {tubeHint.length > 0 && <div className="cutting-split">По проектам: {tubeHint.length === 1 ? tubeHint[0]
          : <ul>{tubeHint.map((line) => <li key={line}>{line}</li>)}</ul>}</div>}
      </div>
    </PageWindow>}
    {view === "ready" && <PageWindow label="Готово по КБ" size="table" close={() => { if (!disabled) setView(""); }}>
      <div className="panel cutting-group-instruction">
        <div className="manual-stock-head"><div><h2>Готово по КБ</h2><small>{title} · {group.number}</small></div>
          <button type="button" className="win-x" aria-label="Закрыть" disabled={disabled} onClick={() => setView("")}>×</button></div>
        {error && <div className="error-banner" role="alert">{error}</div>}
        {waitHint && <div className="warning-inline">{waitHint}</div>}
        <MachineState machine={machine} counted={machineCounted} />
        <DataTable rows={rows} columns={look === "mixed" ? columns : kindColumns[look as "cut" | "labels" | "tubes"]} rowKey={rowKey} label="Готово по КБ группы" compactBelow={Infinity} pageSize={1000} phoneCards={false} />
        {readyWhy}
        {boxPanel}
      </div>
    </PageWindow>}
    {view === "instruction" && instruction && <PageWindow label={summary ? "Подробно по КБ" : "Инструкция группы резки"} size="table" close={() => setView("")}>
      <div className="panel cutting-group-instruction">
      {error && <div className="error-banner" role="alert">{error}</div>}
      {progressError && look === "labels" && <div className="error-banner" role="alert">{progressError}</div>}
      {perRow && !readOnly && waitHint && <div className="warning-inline">{waitHint}</div>}
      <MachineState machine={machine} counted={machineCounted} />
      {look === "batch" ? null : look === "tubes"
        ? <DataTable rows={tubeRows} columns={tubeColumns} rowKey={(row) => row.id} label="Трубки по КБ" compactBelow={Infinity} pageSize={1000} phoneCards={false} />
        : <DataTable rows={rows} columns={look === "mixed" ? columns : kindColumns[look]} rowKey={rowKey} label={look === "labels" ? "Этикетки по КБ группы" : "КБ группы резки"} compactBelow={Infinity} pageSize={1000} phoneCards={false} />}
      {readyWhy}
      <label className="cutting-instruction-picker">КБ<select value={instruction.id} onChange={(event) => setInstructionId(event.target.value)}>
        {rows.map((row) => <option key={row.id} value={row.id}>{row.item} · {row.name}</option>)}
      </select></label>
      {renderInstruction(instruction, () => setView(""))}
      </div>
    </PageWindow>}
  </section>;
}

/** Почему строку «Сдать группу» нельзя сдать; пусто — можно. Целые штуки через `wholePieces`: «11,5» — отказ (MYOPS-11). */
export function groupRowProblem(left: number, value: { good: string; defects: string; character: string; description: string }): string {
  const good = wholePieces(value.good, null);
  const defects = wholePieces(value.defects, 0);
  if (good === null) return "годные — целое число штук";
  if (defects === null) return "брак — целое число штук";
  if (good + defects > left) return `больше остатка (${formatNumber(left)} шт)`;
  if (defects > 0 && !(value.character.trim() && value.description.trim())) return "укажите характер и описание брака";
  return "";
}

function GroupSubmit({ group, title, close, submit, busy, error }: { group: CuttingGroup; title: string; close: () => void; busy: boolean; error: string;
  submit: (rows: CuttingSubmission[], key: string) => Promise<void> }) {
  const rows = cuttingRows(group);
  const retry = useRef({ payload: "", key: crypto.randomUUID() });
  const leftOf = (row: CuttingMember) => Math.max(0, Number(row.operation_quantity) - Number(row.good) - Number(row.defects));
  const [values, setValues] = useState(() => Object.fromEntries(rows.map((row) => [row.id, {
    good: String(leftOf(row)), defects: "0", character: "", description: "",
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
  const set = (row: CuttingMember, patch: Partial<(typeof values)[string]>) => setValues((current) => ({ ...current, [row.id]: { ...current[row.id], ...patch } }));
  const problems = rows.map((row) => ({ row, problem: groupRowProblem(leftOf(row), values[row.id]) }));
  const total = (row: CuttingMember) => (wholePieces(values[row.id].good, null) ?? 0) + (wholePieces(values[row.id].defects, 0) ?? 0);
  const firstProblem = problems.find((item) => item.problem);
  const why = firstProblem ? `${firstProblem.row.item}: ${firstProblem.problem}`
    : rows.every((row) => total(row) === 0) ? "Укажите годные или брак хотя бы по одному КБ" : "";
  function save() {
    if (why || busy) return;
    const result = rows.map((row) => ({ member_id: row.id, good_quantity: String(wholePieces(values[row.id].good, null)),
      defect_quantity: String(wholePieces(values[row.id].defects, 0)),
      defect_character: values[row.id].character.trim(), defect_description: values[row.id].description.trim() }));
    const payload = JSON.stringify({ version: group.version, rows: result });
    if (retry.current.payload !== payload) retry.current = { payload, key: crypto.randomUUID() };
    void submit(result, retry.current.key);
  }
  return <PageWindow label="Сдать группу резки" size="m" close={() => { if (!busy) close(); }}>
    <div className="panel cutting-submit">
      <div className="manual-stock-head"><div><h2>Сдать группу</h2><small>{title} · {group.number}</small></div>
        <button type="button" className="win-x" aria-label="Закрыть" disabled={busy} onClick={close}>×</button></div>
      {error && <div className="error-banner" role="alert">{error}</div>}
      <MachineCounts runs={machineRuns} filled="годные заполнены, проверьте и укажите брак" />
      <div className="cutting-submit-rows">
        {problems.map(({ row, problem }) => {
          const value = values[row.id];
          const defects = wholePieces(value.defects, 0) ?? 0;
          return <div key={row.id} className="cutting-submit-row" role="group" aria-label={`Сдача ${row.item}`}>
            <div className="cutting-submit-head"><b>{row.item}</b><small>{row.name} · осталось {formatNumber(leftOf(row))} шт</small></div>
            <CountStepper label="Годные, шт" aria={`Годные ${row.item}`} stepLabel={`Годные ${row.item}`} name={`good-${row.id}`} value={value.good}
              onChange={(good) => set(row, { good })} floor={0} max={leftOf(row)} busy={busy}
              invalid={wholePieces(value.good, null) === null} describedBy={problem ? `why-${row.id}` : undefined} />
            <CountStepper label="Брак, шт" aria={`Брак ${row.item}`} stepLabel={`Брак ${row.item}`} name={`defects-${row.id}`} value={value.defects}
              onChange={(next) => set(row, { defects: next })} floor={0} max={leftOf(row)} busy={busy}
              invalid={wholePieces(value.defects, 0) === null} describedBy={problem ? `why-${row.id}` : undefined} />
            {defects > 0 && <>
              <label>Характер брака<input disabled={busy} name={`character-${row.id}`} autoComplete="off" aria-label={`Характер брака ${row.item}`} maxLength={255}
                value={value.character} onChange={(event) => set(row, { character: event.target.value })} /></label>
              <label>Описание брака<input disabled={busy} name={`description-${row.id}`} autoComplete="off" aria-label={`Описание брака ${row.item}`} maxLength={2000}
                value={value.description} onChange={(event) => set(row, { description: event.target.value })} /></label>
            </>}
            {problem && <span className="cutting-why" id={`why-${row.id}`}>{problem[0].toUpperCase() + problem.slice(1)}</span>}
          </div>;
        })}
      </div>
      <div className="win-foot">
        {why && <small className="win-why" role="status">{why}</small>}
        <button type="button" className="primary" disabled={busy || Boolean(why)} onClick={save}>{busy ? "Сохранение…" : "Сдать группу"}</button>
      </div>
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
  const count = wholePieces(quantity, null);
  const max = row ? leftOf(row) : 0;
  const why = !row ? "" : count === null ? "Брак — целое число штук" : count < 1 ? "Укажите, сколько штук в брак"
    : count > max ? `Больше остатка (${formatNumber(max)} шт)` : lines.length && !line ? "Выберите отрезок"
      : !character.trim() || !description.trim() ? "Укажите характер и описание брака" : "";
  const valid = Boolean(row) && !why;
  function save() {
    if (!row || !valid || count === null) return;
    const text = line ? `Отрезок: ${lineText(line)}. ${description.trim()}` : description.trim();
    const result: CuttingSubmission[] = [{ member_id: row.id, good_quantity: "0", defect_quantity: String(count),
      defect_character: character.trim(), defect_description: text.slice(0, 2000) }];
    const payload = JSON.stringify({ version: group.version, rows: result });
    if (retry.current.payload !== payload) retry.current = { payload, key: crypto.randomUUID() };
    void submit(result, retry.current.key);
  }
  return <PageWindow label="Брак группы резки" size="s" close={() => { if (!busy) close(); }}>
    <div className="panel cutting-defect-form">
      <div className="manual-stock-head"><div><h2>Брак</h2><small>{group.project} · {group.number}</small></div>
        <button type="button" className="win-x" aria-label="Закрыть" disabled={busy} onClick={close}>×</button></div>
      {error && <div className="error-banner" role="alert">{error}</div>}
      {!rows.length && <div className="empty">Все КБ группы сданы — брак записывать некуда.</div>}
      {rows.length > 0 && <div className="cutting-defect-fields">
        <label>КБ<select name="defect-member" disabled={busy} value={memberId}
          onChange={(event) => { setMemberId(event.target.value); setLineKey(""); }}>
          {rows.map((item) => <option key={item.id} value={item.id}>{item.item} · {item.name}</option>)}
        </select></label>
        {lines.length > 0 && <label>Отрезок<select name="defect-line" disabled={busy} value={lineKey} onChange={(event) => setLineKey(event.target.value)}>
          <option value="">Выберите отрезок…</option>
          {lines.map((item) => <option key={item.key} value={item.key}>{lineText(item)}</option>)}
        </select></label>}
        <CountStepper label={`Брак, шт · осталось сдать ${formatNumber(max)}`} aria="Брак, шт" stepLabel="Брак" name="defect-quantity" value={quantity}
          onChange={setQuantity} floor={1} max={max} busy={busy} invalid={count === null} />
        <label>Характер брака<input name="defect-character" autoComplete="off" maxLength={255} disabled={busy}
          value={character} onChange={(event) => setCharacter(event.target.value)} /></label>
        <label>Описание брака<input name="defect-description" autoComplete="off" maxLength={1700} disabled={busy}
          value={description} onChange={(event) => setDescription(event.target.value)} /></label>
      </div>}
      <div className="win-foot">
        {why && <small className="win-why" role="status">{why}</small>}
        <button type="button" className="primary" disabled={busy || !valid} onClick={save}>{busy ? "Сохранение…" : "Записать брак"}</button>
      </div>
    </div>
  </PageWindow>;
}

function GroupDowntime({ title, busy, error, close, submit }: { title: string; busy: boolean; error: string; close: () => void;
  submit: (reason: DowntimeReason, comment: string, key: string) => Promise<void> }) {
  const [reason, setReason] = useState<DowntimeReason>("no_material");
  const [comment, setComment] = useState("");
  const retry = useRef({ payload: "", key: crypto.randomUUID() });
  const why = reason === "other" && !comment.trim() ? "Для «Другое» напишите комментарий" : "";
  function save() {
    if (why || busy) return;
    const payload = JSON.stringify({ reason, comment: comment.trim() });
    if (retry.current.payload !== payload) retry.current = { payload, key: crypto.randomUUID() };
    void submit(reason, comment.trim(), retry.current.key);
  }
  return <PageWindow label="Простой группы резки" size="s" close={() => { if (!busy) close(); }}>
    <div className="panel dwn-window">
      <div className="manual-stock-head"><div><h2>Простой</h2><small>{title}</small></div>
        <button type="button" className="win-x" aria-label="Закрыть" disabled={busy} onClick={close}>×</button></div>
      {error && <div className="error-banner" role="alert">{error}</div>}
      <label>Причина<select name="reason" autoComplete="off" disabled={busy} value={reason} onChange={(event) => setReason(event.target.value as DowntimeReason)}>
        {DOWNTIME_REASONS.map((item) => <option key={item.key} value={item.key}>{item.name}</option>)}
      </select></label>
      <label className="dwn-comment-label">Комментарий<textarea name="comment" autoComplete="off" disabled={busy} maxLength={500} value={comment} onChange={(event) => setComment(event.target.value)} /></label>
      <div className="win-foot">
        {why && <small className="win-why" role="status">{why}</small>}
        <button type="button" className="primary" disabled={busy || Boolean(why)} onClick={save}>Начать простой</button>
      </div>
    </div>
  </PageWindow>;
}

function GroupLabels({ group, close, outside }: { group: CuttingGroup; close: () => void; outside?: () => void }) {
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
  return <PageWindow label="Этикетки группы" size="table" close={close}>
    <div className="panel cutting-labels">
      <div className="manual-stock-head"><h2>Этикетки группы · {group.project}</h2>
        {canPrint && <button type="button" className="primary" disabled={!labels?.length || Boolean(error) || group.partial_view} aria-haspopup="dialog" onClick={() => setPrinting(true)}>Печатать все</button>}
        {canPrint && <button type="button" className="secondary" disabled={!labels?.length || Boolean(error)} onClick={() => labels && openPrintDocument("Этикетки группы", [cuttingLabelsPage(group, labels)])}>Список / PDF</button>}
        {/* Из полосы группы сюда (MYOPS-12): на полосе одна главная кнопка, отметка печати вне ERP — у списка этикеток. */}
        {outside && <button type="button" className="secondary" disabled={group.partial_view} aria-haspopup="dialog" onClick={outside}>Отметить напечатанные вне ERP</button>}
        <button type="button" className="win-x" aria-label="Закрыть" onClick={close}>×</button>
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
