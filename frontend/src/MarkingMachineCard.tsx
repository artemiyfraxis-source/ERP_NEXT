import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, failureText, productionApi } from "./api";
import { cuttingLook, cuttingRows, type CuttingGroup } from "./cuttingGroups";
import { EMPTY, formatMoment, formatNumber } from "./format";
import { usePolled, type MachineRow } from "./machinesApi";
import { MarkingOutsideWindow } from "./MarkingOutsideWindow";
import { MarkingBatchProgress, MarkingPrintWindow } from "./MarkingPrintWindow";
import { MarkingSetupWindow } from "./MarkingSetupWindow";
import {
  boundPrinter, formatSize, markingApi, type MarkingBatch, type MarkingCatalog, type MarkingManualRequest,
  markingProblem, type MarkingOrder, type MarkingPreview, type MarkingRequest, type MarkingSource, type MarkingSourceProgress,
  parseWireMm, sizeMatches,
} from "./markingApi";
import { analyseRow, MAX_LABELS, numberPart, seriesHint, splitPasted } from "./markingCardSeries";
import { PageWindow } from "./PageWindow";
import { useCanAct, useCanPrint, useCurrentUserId } from "./rights";
import "./marking.css";

/** Карточка принтера маркировки — один пульт (Godex ОБ.101 флажки, ОБ.102 намотка; макет владельца 08.12.2026).
 *  Сверху — одна полоса состояния; слева «Что печатаем» («Из заданий» / «Свой текст» с рядом номеров «по №»), справа
 *  «Этикетка» (размер, откалибрована, одна крупная этикетка, следующие); внизу — панель действий: порядок, итог, «Пробная»,
 *  «Печатать N». Журнал печати и «Подключение» свёрнуты. «Наладка» (профили, калибровка, привязка) — отдельным окном. */

type Tab = "jobs" | "text";
type Job = { key: string; title: string; detail: string; planned: string | null; source: MarkingSource;
  progressOf: { group_id: string } | { task_id: string; operation_id: string }; progress: MarkingSourceProgress | null;
  /** Группа печати этикеток: из неё «Отметить напечатанные вне ERP». */
  group?: CuttingGroup };
type ManualRow = { id: number; text: string; last: string; copies: string };

const MARK_OPERATION = /^(INS_MARK_AUTO|PRINT_MARK_LABEL)/i;
const NEXT_SHOWN = 5;

const labelsWord = (count: number) => {
  const tail = count % 100, last = count % 10;
  return tail >= 11 && tail <= 14 ? "этикеток" : last === 1 ? "этикетку" : last >= 2 && last <= 4 ? "этикетки" : "этикеток";
};
const labelsNominative = (count: number) => labelsWord(count).replace("этикетку", "этикетка");
const printText = (count: number) => `Печатать ${formatNumber(count)} ${labelsWord(count)}`;
/** Сервер отказал в предпросмотре по существу (422: зона за краем печати и т. п.) — этикетка с этим макетом не напечатается. */
const refusedLayout = (problem: unknown) => problem instanceof ApiError && problem.status === 422;
const sizeText = (size: { width_mm: number; height_mm: number }) => `${formatSize(size)} мм`;
const clock = (value: string | null | undefined) => formatMoment(value).split(" ")[1] ?? "";
const dayMonth = (value: string | null | undefined) => formatMoment(value).split(" ")[0] ?? "";
const remember = (key: string, value: string | null) => {
  try { if (value === null) sessionStorage.removeItem(key); else sessionStorage.setItem(key, value); } catch { /* только удобство */ }
};
const recall = (key: string) => { try { return sessionStorage.getItem(key); } catch { return null; } };

async function loadJobs(signal: AbortSignal): Promise<Job[]> {
  let groups: CuttingGroup[] | null = null;
  try { groups = (await markingApi.cuttingGroups(signal)).groups; }
  catch (problem) { if (!(problem instanceof ApiError && problem.status === 403)) throw problem; }
  let mine: Awaited<ReturnType<typeof productionApi.mine>> | null = null;
  try { mine = await productionApi.mine(); }
  catch (problem) { if (!(problem instanceof ApiError && problem.status === 403)) throw problem; }
  const jobs: Job[] = [];
  const grouped = new Set<string>();
  for (const group of groups ?? mine?.cutting_groups ?? []) {
    const rows = cuttingRows(group);
    rows.forEach((row) => grouped.add(row.operation_id));
    const look = cuttingLook(group);
    if (group.state !== "open" || !(look === "labels" || (look === "mixed" && rows.some((row) => row.labels?.length)))) continue;
    jobs.push({ key: `group:${group.id}`, title: `${group.project} · ${group.number}`,
      detail: `${group.kind_name || "Печать этикеток"} · КБ: ${formatNumber(rows.length)}`, planned: group.planned_start,
      source: { group_id: group.id, version: group.version }, progressOf: { group_id: group.id }, progress: null, group });
  }
  for (const task of mine?.tasks ?? []) {
    for (const operation of task.operations.filter((item) => MARK_OPERATION.test(item.code) && !grouped.has(item.id) && item.state !== "выполнена")) {
      jobs.push({ key: `task:${task.id}:${operation.id}`, title: `${task.project} · ${task.item}`,
        detail: `${operation.stage || "Маркировка"} · ${task.name}`, planned: operation.planned_start,
        source: { task_id: task.id, operation_id: operation.id, version: task.version },
        progressOf: { task_id: task.id, operation_id: operation.id }, progress: null });
    }
  }
  const progress = await Promise.allSettled(jobs.slice(0, 40).map((job) => markingApi.progress(job.progressOf, signal)));
  progress.forEach((result, index) => { if (result.status === "fulfilled") jobs[index].progress = result.value; });
  // Сначала то, что осталось напечатать, раньше по плану.
  return jobs.sort((a, b) => Number((b.progress?.remaining_labels ?? 1) > 0) - Number((a.progress?.remaining_labels ?? 1) > 0)
    || (a.planned ?? "9").localeCompare(b.planned ?? "9") || a.title.localeCompare(b.title, "ru", { numeric: true }));
}

export function MarkingMachineCard({ row, close, canWrite, incoming }: { row: MachineRow; close: () => void; canWrite: boolean;
  incoming?: import("./machinesApi").MachineTaskContext; openJournal?: () => void }) {
  const incomingSource = incoming?.action.source?.kind === "marking" ? incoming.action.source : null;
  const [incomingError, setIncomingError] = useState("");
  const appliedIncoming = useRef(false);
  const active = useRef(true);
  useEffect(() => { active.current = true; return () => { active.current = false; }; }, []);
  const equipmentId = row.equipment_id ?? "";
  const userId = useCurrentUserId();
  const storage = `marking-card:${userId ?? "local"}:${equipmentId}`;
  const canPrint = useCanPrint();
  const canConfigure = useCanAct("erpref");
  const canCancel = useCanAct("production");
  const stateLoad = useCallback((signal: AbortSignal) => markingApi.machineState(row.inventory, signal), [row.inventory]);
  const { data: state, error: stateError } = usePolled(stateLoad, 5000, "Нет связи с ERP");
  const [catalog, setCatalog] = useState<MarkingCatalog | null>(null);
  const [catalogError, setCatalogError] = useState("");
  const [reload, setReload] = useState(0);
  const [tab, setTab] = useState<Tab>("jobs");
  const [jobs, setJobs] = useState<Job[] | null>(null), [jobsError, setJobsError] = useState("");
  const [chosenJob, setChosenJob] = useState("");
  const [printing, setPrinting] = useState<Job | null>(null);
  const [profileId, setProfileId] = useState(() => recall(`${storage}:profile`) ?? "");
  const nextRow = useRef(1);
  const [manualRows, setManualRows] = useState<ManualRow[]>([{ id: 0, text: "", last: "", copies: "1" }]);
  const [order, setOrder] = useState<MarkingOrder>("listed");
  const rowInputs = useRef(new Map<number, HTMLInputElement>());
  // Предпросмотр помнит запрос, для которого получен: «Печатать» уходит с хэшем показанного, а не свежего.
  const [shown, setShown] = useState<{ key: string; result: MarkingPreview } | null>(null), [previewError, setPreviewError] = useState(""), [previewBad, setPreviewBad] = useState(false);
  const [refreshTick, setRefreshTick] = useState(0);
  const inflight = useRef("");
  const [batch, setBatch] = useState<MarkingBatch | null>(null);
  const [startedAt, setStartedAt] = useState<string | null>(null);
  const [busy, setBusy] = useState(false), [error, setError] = useState(""), [notice, setNotice] = useState("");
  // «Отменить оставшиеся»: причина и подтверждение здесь же, в панели действий; remount хода партии после отмены.
  const [cancel, setCancel] = useState<{ reason: string } | null>(null), [cancelTick, setCancelTick] = useState(0);
  // «Наладка» — окно по кнопке; «· ждёт» на кнопке говорит о наладке, само окно не открывается (владелец 21.11).
  const [setupOpen, setSetupOpen] = useState(false);
  const [outside, setOutside] = useState<CuttingGroup | null>(null);
  // «Из заданий»: порядок «Через КБ по проводу», причина отступления от ЭТК, предпросмотр оставшихся выбранного задания.
  const [interleave, setInterleave] = useState(false), [reason, setReason] = useState("");
  const [jobShown, setJobShown] = useState<{ key: string; result: MarkingPreview } | null>(null), [jobPreviewError, setJobPreviewError] = useState(""), [jobPreviewBad, setJobPreviewBad] = useState(false);
  const [jobTick, setJobTick] = useState(0);
  const [wire, setWire] = useState("");
  const keys = useRef<Record<string, { payload: string; key: string }>>({});

  useEffect(() => {
    const controller = new AbortController();
    setCatalogError("");
    markingApi.machines(controller.signal).then((result) => { if (!controller.signal.aborted) setCatalog(result); })
      .catch((problem) => { if (!controller.signal.aborted) setCatalogError(failureText(problem, "Не удалось загрузить профили принтера")); });
    return () => controller.abort();
  }, [reload]);
  useEffect(() => {
    const controller = new AbortController();
    setJobsError("");
    loadJobs(controller.signal).then((result) => { if (!controller.signal.aborted) setJobs(result); })
      .catch((problem) => { if (!controller.signal.aborted) { setJobs([]); setJobsError(failureText(problem, "Не удалось загрузить задания")); } });
    return () => controller.abort();
  }, [reload]);
  // Партия, начатая в этой карточке, — её ход виден и после повторного открытия.
  useEffect(() => {
    const saved = recall(`${storage}:batch`);
    if (!saved) return;
    const controller = new AbortController();
    markingApi.batch(saved, controller.signal).then((result) => { if (!controller.signal.aborted) setBatch(result); })
      .catch(() => remember(`${storage}:batch`, null));
    return () => controller.abort();
  }, [storage]);

  const machine = catalog?.machines.find((item) => item.equipment_id === equipmentId);
  const profiles = machine?.profiles ?? [];
  const calibrated = profiles.filter((item) => item.calibrated);
  const profile = profiles.find((item) => item.id === profileId) ?? (calibrated.length ? calibrated[0] : undefined);
  const printer = catalog ? boundPrinter(catalog, machine) : undefined;

  // «Свой текст»: строка = надпись (+ ряд номеров «по №») × копий; на сервер уходят обычные строки без {№}.
  const analysed = useMemo(() => manualRows.map((item) => analyseRow(item)), [manualRows]);
  const rowProblem = analysed.findIndex((item) => item.error);
  const count = analysed.reduce((sum, item) => sum + (item.error ? 0 : item.count), 0);
  const totalError = count > MAX_LABELS ? `За один раз — не более ${formatNumber(MAX_LABELS)} этикеток. Уменьшите копии или диапазон номеров` : "";
  const lines = useMemo(() => count > MAX_LABELS ? [] : analysed.flatMap((item) => item.texts.map((text) => ({ text, quantity: item.copies }))), [analysed, count]);
  const wireMm = parseWireMm(wire);
  const wireError = wireMm === undefined ? "Ø провода — число от 0,1 до 60 мм" : "";
  const request: MarkingManualRequest | null = profile && lines.length && rowProblem < 0 && !wireError && !totalError ? {
    profile_id: profile.id, profile_version: profile.version, lines, order, numbering: null, ...(wireMm != null ? { wire_mm: wireMm } : {}),
  } : null;
  const requestText = request ? JSON.stringify(request) : "";

  // Предпросмотр «Своего текста» — сам, через полсекунды после правки. Прошлый запрос отменяется (сервер рисует
  // каждую надпись), по тому же тексту второй не стартует, пока первый в пути.
  useEffect(() => {
    setShown(null); setPreviewError(""); setPreviewBad(false);
    if (!requestText || tab !== "text") return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      if (inflight.current === requestText) return;
      inflight.current = requestText;
      markingApi.manualPreview(JSON.parse(requestText) as MarkingManualRequest, controller.signal)
        .then((result) => { if (!controller.signal.aborted) setShown({ key: requestText, result }); })
        .catch((problem) => { if (!controller.signal.aborted) { setPreviewError(markingProblem(problem, "Предпросмотр не получен")); setPreviewBad(refusedLayout(problem)); } })
        .finally(() => { if (inflight.current === requestText) inflight.current = ""; });
    }, 500);
    return () => { controller.abort(); clearTimeout(timer); if (inflight.current === requestText) inflight.current = ""; };
  }, [requestText, tab, refreshTick]);
  const preview = shown && shown.key === requestText ? shown.result : null;

  const job = jobs?.find((item) => item.key === chosenJob) ?? null;
  const etkSize = job?.progress?.label_size ?? null;
  // Ø провода — только из /progress (предпросмотр его не несёт): общий список задания, иначе — по строкам КБ.
  const wireList = job?.progress ? (job.progress.wire_mm?.length ? job.progress.wire_mm
    : [...new Set((job.progress.rows ?? []).flatMap((item) => item.wire_mm ?? []))].sort((a, b) => a - b)) : [];
  const jobLeft = job?.progress ? job.progress.remaining_labels : null;
  const jobRequest: MarkingRequest | null = job && profile && jobLeft !== 0 ? { profile_id: profile.id, profile_version: profile.version,
    source: job.source, selected: incomingSource?.selected ?? [], remaining: true, ...(interleave ? { interleave: true } : {}) } : null;
  const jobRequestText = jobRequest ? JSON.stringify(jobRequest) : "";
  // Выбрал задание (профиль, порядок) — предпросмотр оставшихся сам; «Печатать» уходит с хэшем показанного.
  useEffect(() => {
    setJobShown(null); setJobPreviewError(""); setJobPreviewBad(false);
    if (!jobRequestText || tab !== "jobs") return;
    const controller = new AbortController();
    markingApi.preview(JSON.parse(jobRequestText) as MarkingRequest, controller.signal)
      .then((result) => { if (!controller.signal.aborted) setJobShown({ key: jobRequestText, result }); })
      .catch((problem) => { if (!controller.signal.aborted) { setJobPreviewError(markingProblem(problem, "Предпросмотр не получен")); setJobPreviewBad(refusedLayout(problem)); } });
    return () => controller.abort();
  }, [jobRequestText, tab, jobTick]);
  const jobPreview = jobShown && jobShown.key === jobRequestText ? jobShown.result : null;
  // Сервер сверяет профиль с размером из ЭТК; не совпал — партия (и пробная) только с причиной.
  const needsReason = jobPreview?.profile_matches === false;
  const reasonMissing = needsReason && !reason.trim();
  // Причина — к выбранному профилю: сменили профиль — причину пишут заново; итог прошлой постановки к новому не относится.
  useEffect(() => { setReason(""); setNotice(""); }, [profile?.id]);

  // Ход текущей партии. «Печатает» — есть ушедшие в работу/ждущие этикетки и нет сбоя; партия с ошибкой и ждущей
  // этикеткой — «остановилась»: причина словами и «Отменить оставшиеся», а не вечное «Дождитесь конца».
  const batchJobs = batch?.jobs ?? [];
  const pendingJobs = batchJobs.filter((item) => item.status === "pending").length;
  const takenJobs = batchJobs.filter((item) => item.status === "taken").length;
  const pendingCount = batch?.pending ?? pendingJobs;
  const failedJobs = batchJobs.filter((item) => item.status === "failed" || item.print_state === "error");
  const inWork = pendingCount + takenJobs > 0;
  const stalled = inWork && takenJobs === 0 && pendingCount > 0 && (failedJobs.length > 0 || Boolean(batch?.halted));
  const running = inWork && !stalled;
  const spooledJobs = batchJobs.filter((item) => item.status === "spooled").length;
  const printedCount = batch ? (batch.progress_label ? batch.printed ?? 0 : spooledJobs) : 0;
  // Operator words on the face; the printer's own text of the same reasons in the tooltip, for the setter.
  const failureReasons = [...new Set(failedJobs.map((item) => item.message).filter(Boolean))].map((text) => ({ text,
    raw: [...new Set(failedJobs.filter((item) => item.message === text).map((item) => item.message_raw).filter((raw) => raw && raw !== text))].join(String.fromCharCode(10)) }));
  const currentJob = batchJobs.find((item) => item.status === "taken") ?? batchJobs.find((item) => item.status === "pending");

  // Одно правило для полосы состояния и для блокировки печати (прежде «Готов» сверху и «Принтер не на связи» внизу).
  const printerLive = Boolean(printer?.present && printer.online) && state?.marking?.present !== false;
  const hardware: { word: string; block: string; next: string } | null = stateError
    ? { word: "Нет связи с ERP", block: "Нет связи с ERP — проверьте сеть; состояние обновится автоматически", next: "Проверьте сеть — состояние обновится само" }
    : catalog && !machine?.binding
      ? { word: "Принтер не привязан", block: "Принтер не привязан — «Наладка» → «Профили и принтер»", next: "Привяжите принтер: «Наладка» → «Профили и принтер»" }
      : state && state.connection.link.code !== "ok"
        ? { word: "Нет связи с ПК принтера", block: "Нет связи с ПК принтера — включите ПК и запустите агент печати", next: "Включите ПК принтера и запустите агент печати" }
        : catalog && state && !printerLive
          ? { word: "Принтер не на связи", block: "Принтер не на связи — проверьте питание, кабель и агент печати на ПК принтера",
            next: "Включите принтер и проверьте USB-кабель — карточка обновится сама" }
          : null;
  const profileBlock = !profile ? "Нет откалиброванного профиля — «Наладка» → «Профили и принтер»"
    : !profile.calibrated ? "Профиль не откалиброван — «Наладка» → «Профили и принтер»" : "";
  const loadingBlock = catalogError || (!catalog ? "Загрузка профилей принтера…" : !state ? "Проверяем связь с принтером…" : "");
  const holdBlock = printer?.hold ? "Маркировка на паузе" : "";
  const blocker = !canPrint ? "Печать маркировки вам не открыта" : hardware?.block || loadingBlock || profileBlock || holdBlock;
  const batchBlock = stalled ? `Партия остановилась из-за ошибки печати — отмените оставшиеся (${formatNumber(pendingCount)}) и печатайте заново`
    : running ? "Идёт печать — дождитесь конца текущей партии" : "";

  function updateManualRow(id: number, changes: Partial<ManualRow>) {
    setManualRows((rows) => rows.map((item) => item.id === id ? { ...item, ...changes } : item));
  }
  function addManualRow() {
    const id = nextRow.current++;
    setManualRows((rows) => [...rows, { id, text: "", last: "", copies: "1" }]);
    requestAnimationFrame(() => rowInputs.current.get(id)?.focus());
  }
  /** Вставка нескольких строк (например, из Excel) в ячейку «Надпись» — сразу списком строк. */
  function pasteRows(event: React.ClipboardEvent<HTMLInputElement>, index: number) {
    const pasted = splitPasted(event.clipboardData.getData("text"));
    if (pasted.length < 2) return;
    event.preventDefault();
    const added = pasted.map((item) => ({ id: nextRow.current++, text: item.text, last: "", copies: item.copies }));
    setManualRows((rows) => {
      const current = rows[index];
      const keep = current && !current.text.trim() ? rows.filter((_, position) => position !== index) : rows;
      const at = current && !current.text.trim() ? index : index + 1;
      return [...keep.slice(0, at), ...added, ...keep.slice(at)];
    });
    requestAnimationFrame(() => rowInputs.current.get(added[0].id)?.focus());
  }

  /** Другая вкладка — итог и ошибка прошлой постановки к ней не относятся. */
  function switchTab(next: Tab) { if (next !== tab) { setTab(next); setNotice(""); setError(""); } }

  function chooseProfile(id: string) { setProfileId(id); remember(`${storage}:profile`, id); }

  /** Выбор задания: профиль — тот, что по размеру как в ЭТК (если такой откалиброван). */
  function chooseJob(item: Job) {
    if (incoming && !matchesIncoming(item)) return;
    if (item.key === chosenJob) return;
    setChosenJob(item.key); setReason(""); setError(""); setNotice("");
    const size = item.progress?.label_size;
    const fit = size ? calibrated.find((candidate) => sizeMatches(candidate.geometry, size)) : undefined;
    if (fit) setProfileId(fit.id);
  }

  function matchesIncoming(item: Job): boolean {
    const wanted = incomingSource?.source;
    return Boolean(wanted && item.source.version === wanted.version
      && ("group_id" in wanted ? "group_id" in item.source && item.source.group_id === wanted.group_id
        : "task_id" in item.source && item.source.task_id === wanted.task_id && item.source.operation_id === wanted.operation_id));
  }
  useEffect(() => {
    if (!incoming || !jobs || !catalog) return;
    const matches = jobs.filter(matchesIncoming);
    if (matches.length !== 1) {
      setChosenJob("");
      setIncomingError("Задание маркировки из инструкции изменилось или больше недоступно — откройте инструкцию заново");
      return;
    }
    if (appliedIncoming.current) return;
    appliedIncoming.current = true;
    setTab("jobs");
    chooseJob(matches[0]);
  }, [incoming, jobs, catalog]); // eslint-disable-line react-hooks/exhaustive-deps

  /** После постановки: остаток задания с сервера и свежий предпросмотр (поставленные в очередь уже не «осталось»). */
  async function refreshJob(target: Job) {
    try {
      const progress = await markingApi.progress(target.progressOf);
      setJobs((list) => list?.map((item) => item.key === target.key ? { ...item, progress } : item) ?? list);
    } catch { /* остаток в списке прежний — обновится при следующем открытии */ }
    setJobTick((tick) => tick + 1);
  }

  const queued = (result: MarkingBatch, trial: boolean) => {
    setBatch(result); remember(`${storage}:batch`, result.id); setStartedAt(new Date().toISOString()); setCancel(null);
    const when = clock(new Date().toISOString());
    return trial ? `Пробная этикетка поставлена в очередь ${when}` : `Поставлено в очередь ${when} · ${formatNumber(result.total)} ${labelsNominative(result.total)}`;
  };

  async function printJob(trial: boolean) {
    if (!job || !jobRequest || !jobPreview || busy || blocker || batchBlock || reasonMissing) return;
    // «Пробная» — первая из оставшихся настоящих этикеток: тратит свой номер и считается напечатанной.
    const body: MarkingRequest = { ...jobRequest, ...(trial ? { limit: 1 } : {}) };
    const extra = needsReason ? { reason: reason.trim() } : {};
    const payload = JSON.stringify({ ...body, ...extra });
    const slot = trial ? "job-trial" : "job-print";
    if (keys.current[slot]?.payload !== payload) keys.current[slot] = { payload, key: crypto.randomUUID() };
    setBusy(true); setError(""); setNotice("");
    try {
      let hash = jobPreview.manifest_hash, send = extra;
      if (trial) {
        // Хэш пробной — из своего предпросмотра на 1 этикетку: печатаем, только если это та же первая этикетка, что на экране.
        const fresh = await markingApi.preview(body);
        if (!active.current) return;
        const [seen, next] = [jobPreview.labels[0], fresh.labels[0]];
        if (!seen || !next || seen.key !== next.key || seen.serial !== next.serial || seen.text !== next.text
          || (fresh.profile_matches !== false) !== (jobPreview.profile_matches !== false)) {
          setJobTick((tick) => tick + 1);
          setNotice("Предпросмотр изменился — проверьте и нажмите ещё раз");
          return;
        }
        hash = fresh.manifest_hash;
        send = fresh.profile_matches === false ? { reason: reason.trim() } : {};
      }
      const result = await markingApi.enqueue({ ...body, ...send, manifest_hash: hash, idempotency_key: keys.current[slot].key });
      keys.current[slot] = { payload: "", key: "" };
      setNotice(queued(result, trial) + (trial ? " — проверьте её на проводе" : ""));
      void refreshJob(job);
    } catch (problem) {
      if (problem instanceof ApiError && problem.status === 409) {
        // Кто-то напечатал раньше или задание изменилось: свежие версии заданий, остаток и предпросмотр — иначе каждый
        // следующий щелчок повторит тот же отказ.
        setError(`${markingProblem(problem, "Задание изменилось")} — задания и предпросмотр обновлены, проверьте и нажмите ещё раз`);
        setReload((value) => value + 1);
        void refreshJob(job);
      } else setError(markingProblem(problem, "Печать не поставлена в очередь"));
    }
    finally { setBusy(false); }
  }

  async function printManual(trial: boolean) {
    if (!request || busy || blocker || batchBlock || catalogError) return;
    const body = { ...request, ...(trial ? { trial: true } : {}) };
    // «Печатать» — по предпросмотру на экране; если запрос изменился после него, сначала обновить и нажать ещё раз.
    if (!trial && !preview) {
      if (!inflight.current) setRefreshTick((tick) => tick + 1);
      setError(""); setNotice("Предпросмотр обновляется — проверьте этикетки и нажмите «Печатать» ещё раз");
      return;
    }
    const payload = JSON.stringify(body);
    const slot = trial ? "trial" : "print";
    // Тот же запрос после потерянного ответа — тот же ключ: сервер вернёт уже созданную партию.
    if (keys.current[slot]?.payload !== payload) keys.current[slot] = { payload, key: crypto.randomUUID() };
    setBusy(true); setError(""); setNotice("");
    try {
      // Пробная — одна этикетка: её предпросмотр свой и дешёвый; обычная печать берёт хэш показанного.
      const hash = trial ? (await markingApi.manualPreview(body)).manifest_hash : (preview as MarkingPreview).manifest_hash;
      if (!active.current) return;
      const result = await markingApi.manualEnqueue({ ...body, manifest_hash: hash, idempotency_key: keys.current[slot].key });
      keys.current[slot] = { payload: "", key: "" };
      setNotice(queued(result, trial));
    } catch (problem) { setError(markingProblem(problem, "Печать не поставлена в очередь")); }
    finally { setBusy(false); }
  }

  async function cancelRest() {
    if (!batch || !cancel || busy || !cancel.reason.trim()) return;
    setBusy(true); setError(""); setNotice("");
    try {
      const result = await markingApi.cancelRest(batch.id, cancel.reason.trim());
      setBatch(result); setCancel(null); setCancelTick((tick) => tick + 1);
      setNotice(`Отменено этикеток: ${formatNumber(result.withdrawn ?? 0)}`);
    } catch (problem) { setError(failureText(problem, "Оставшиеся этикетки не отменены")); }
    finally { setBusy(false); }
  }

  const waitingJobs = jobs?.filter((item) => (item.progress?.remaining_labels ?? 1) > 0).length ?? 0;
  const lastJob = state?.marking?.last_job;
  const title = [row.inventory, row.name].filter(Boolean).join(" · ");
  const printerName = state?.marking?.printer || machine?.binding?.printer || "";
  // Размер из ЭТК: показанный предпросмотр — правда сервера (null — в ЭТК не указан, причина не нужна); до него — /progress.
  const shownEtk = jobPreview ? jobPreview.etk_size ?? null : etkSize;
  const etkMode = tab === "jobs" && job && jobLeft !== 0;
  const profileFits = profile && shownEtk ? (jobPreview ? jobPreview.profile_matches !== false : sizeMatches(profile.geometry, shownEtk)) : null;
  const etkChip = !etkMode ? null
    : shownEtk ? (profileFits ? { text: "из ЭТК", warn: false } : { text: `в ЭТК ${sizeText(shownEtk)}`, warn: true })
      : { text: job?.progress?.sizes_differ ? "в ЭТК размеры разные" : "размер в ЭТК не указан", warn: false };

  // Полоса состояния: одно слово, короткие факты, следующий шаг. Цвет — только при ненорме.
  // Макет, который сервер не принял: «Готов» было бы обещанием печати, которой не будет.
  const unprintable = tab === "jobs" ? Boolean(job) && jobPreviewBad : previewBad;
  const word = hardware?.word ?? (holdBlock ? holdBlock : stalled ? "Печать остановилась" : running ? `Печатает ${formatNumber(printedCount)} из ${formatNumber(batch?.total ?? 0)}`
    : stateError ? "Нет связи с ERP" : unprintable ? "Не печатается" : state?.state.text ?? "Загрузка…");
  const tone = hardware ? "danger" : holdBlock || stalled || (unprintable && !running) ? "warn" : state?.state.tone === "danger" ? "danger" : state?.state.tone === "warn" ? "warn" : "neutral";
  const facts = hardware?.word === "Принтер не на связи"
    ? [`ПК принтера на связи ${clock(state?.connection.last_seen)}`, `${printerName} не отвечает`]
    : hardware ? [state?.connection.pc && `ПК ${state.connection.pc}`, state?.connection.last_seen && `сигнал ${formatMoment(state.connection.last_seen)}`]
      : [printerName && `${printerName} на связи ${clock(state?.last_seen)}`.trim(),
        state && `сегодня ${formatNumber(state.counter.value ?? 0)} этикеток`,
        lastJob && `последняя партия ${dayMonth(lastJob.finished_at)}`, printer?.hold && printer.hold];
  const next = hardware?.next ?? (holdBlock ? "Проверьте принтер — печать продолжится сама"
    : stalled ? "Отмените оставшиеся этикетки и печатайте заново" : unprintable && !running
      ? `Этикетка${profile ? ` ${sizeText(profile.geometry)}` : ""} не печатается — исправьте профиль в «Наладка»` : running ? "Снимайте этикетки по порядку — номер на флажке"
      : tab === "jobs" ? "Выберите задание и нажмите «Печатать»" : "Введите надписи и нажмите «Печатать»");

  // Панель действий: порядок, итог, «Пробная · 1», «Печатать N»; почему нельзя — словами тут же.
  const activePreview = tab === "jobs" ? jobPreview : preview;
  const total = tab === "jobs" ? (jobPreview?.total ?? jobLeft ?? 0) : (preview?.total ?? count);
  const barReason = blocker || batchBlock || (tab === "jobs"
    ? (!job ? "Выберите задание в списке" : jobLeft === 0 ? "Все этикетки задания напечатаны" : reasonMissing ? "Укажите причину — размер этикетки не как в ЭТК"
      : jobPreviewError ? "Предпросмотр не получен" : !jobPreview ? "Обновляем предпросмотр…" : "")
    : (rowProblem >= 0 ? "Исправьте надписи — ошибка в строке " + (rowProblem + 1) : totalError || wireError || (!lines.length ? "Введите надпись — здесь появится этикетка"
      : previewError ? "Предпросмотр не получен" : !preview ? "Обновляем предпросмотр…" : "")));
  const ready = !barReason && !busy;
  const printNow = () => void (tab === "jobs" ? printJob(false) : printManual(false));
  const printTrial = () => void (tab === "jobs" ? printJob(true) : printManual(true));

  return <PageWindow label={title} close={close} size="table" dismissable>
    <section className="panel machine-card marking-card">
      <header className="machine-card-head">
        <h2>{title}{row.article && <span className="machine-muted"> · {row.article}</span>}</h2>
        <button type="button" className="secondary small machine-manual" aria-haspopup="dialog" onClick={() => setSetupOpen(true)}>
          Наладка{row.pending_setup ? " · ждёт" : ""}</button>
        <button type="button" className="secondary small" onClick={close}>Закрыть</button>
      </header>

      <div className={`machine-status marking-strip${tone === "danger" ? " is-danger" : tone === "warn" ? " is-warn" : ""}`} role="status" aria-label="Состояние принтера">
        <span className={`machine-status-title${tone === "danger" || tone === "warn" ? ` tone-${tone}` : ""}`}>{word}</span>
        <span className="machine-status-link tnum">{facts.filter(Boolean).join(" · ") || (catalog && !machine?.binding ? "Принтер не привязан" : "")}</span>
        <span className="machine-status-hint">{next}</span>
      </div>
      {catalogError && <div className="error-banner" role="alert">{catalogError} <button type="button" className="secondary small" onClick={() => setReload(reload + 1)}>Повторить</button></div>}
      {incoming && <p className={incomingError ? "error-banner" : "machine-muted"} role={incomingError ? "alert" : "status"}>
        {incomingError || `Операция ЭТК ${incoming.action.etk_position} · из задания`}</p>}

      <div className="marking-card-grid">
        <section className="marking-card-what" aria-label="Что печатаем">
          <div className="marking-card-what-head">
            <h3>Что печатаем</h3>
            <div className="seg-tabs" role="tablist" aria-label="Что печатаем">
              <button type="button" role="tab" aria-selected={tab === "jobs"} className={tab === "jobs" ? "on" : ""} onClick={() => switchTab("jobs")}>
                Из заданий<span className="ship-tab-count">{jobs ? waitingJobs : "…"}</span></button>
              <button type="button" role="tab" aria-selected={tab === "text"} className={tab === "text" ? "on" : ""} onClick={() => switchTab("text")}>Свой текст</button>
            </div>
          </div>

          {batch && running && <div className="marking-run" role="group" aria-label="Ход печати">
            <div className="marking-run-top"><strong className="marking-run-big tnum">{formatNumber(printedCount)} из {formatNumber(batch.total)}</strong>
              {currentJob?.text && <span className="machine-muted">Сейчас: {currentJob.text}</span>}</div>
            <progress max={batch.total} value={printedCount} aria-label="Напечатано" />
            {startedAt && <span className="machine-muted tnum">начата {clock(startedAt)}</span>}
          </div>}
          {batch && failedJobs.length > 0 && <div className="marking-failed warning-inline" role="alert">
            <strong>Не напечатано этикеток: {formatNumber(failedJobs.length)}</strong>
            {failureReasons.map((reason) => <span key={reason.text} title={reason.raw || undefined}>{reason.text}</span>)}
            <span className="machine-muted">{failedJobs.slice(0, 3).map((item) => `№${item.sequence}${item.text ? ` «${item.text}»` : ""}`).join(", ")}</span>
          </div>}

          {tab === "jobs" && <div className="marking-card-jobs">
            {jobsError && <div className="error-banner" role="alert">{jobsError}</div>}
            {!jobs && !jobsError && <p className="empty">Загрузка…</p>}
            {jobs && !jobs.length && !jobsError && <p className="empty">Нет заданий на печать маркировки — введите надписи во вкладке «Свой текст»</p>}
            {jobs && jobs.length > 0 && <ul className="marking-jobs" aria-label="Задания на печать маркировки">
              {jobs.map((item) => {
                const progress = item.progress;
                const itemsTotal = progress ? progress.printed + progress.remaining : 0;
                const disabled = Boolean(incoming) && !matchesIncoming(item);
                return <li key={item.key} className={`marking-job${item.key === chosenJob ? " is-selected" : ""}${disabled ? " is-disabled" : ""}`}
                  onClick={() => chooseJob(item)}>
                  <input type="radio" name="marking-card-job" aria-label={item.title} checked={item.key === chosenJob} disabled={disabled}
                    onChange={() => chooseJob(item)} onClick={(event) => event.stopPropagation()} />
                  <div className="marking-job-main"><strong>{item.title}</strong>
                    <span className="machine-muted">{item.detail}{item.planned ? ` · план ${formatMoment(item.planned)}` : ""}</span></div>
                  <div className="marking-job-left tnum">{progress
                    ? <><span><b>{formatNumber(progress.remaining_labels)}</b> этикеток осталось</span>
                      <progress max={itemsTotal || 1} value={progress.printed} aria-label={`Изделий напечатано ${formatNumber(progress.printed)} из ${formatNumber(itemsTotal)}`} /></>
                    : EMPTY}</div>
                </li>;
              })}
            </ul>}
            {job && jobLeft !== 0 && <p className="marking-job-note">
              {wireList.length
                ? <span className="tnum">Ø провода {wireList.map((value) => formatNumber(value)).join("; ")} мм · из ЭТК</span>
                : <span className="machine-muted">Ø провода в ЭТК не указан</span>}</p>}
            {needsReason && profile && <label className="marking-card-reason">
              <span className="tone-warn">Профиль {sizeText(profile.geometry)}, в ЭТК {shownEtk ? sizeText(shownEtk) : "другой размер"} — причина</span>
              <input name="marking-card-reason" autoComplete="off" maxLength={1000} required disabled={busy} value={reason}
                placeholder="Почему печатаем на этикетке не того размера" onChange={(event) => setReason(event.target.value)} /></label>}
            <div className="marking-job-tools">
              {!incoming && <button type="button" className="secondary small" disabled={!job || busy || Boolean(blocker)} onClick={() => job && setPrinting(job)}>Выбрать надписи…</button>}
              {job?.group && <button type="button" className="secondary small" disabled={busy} onClick={() => setOutside(job.group ?? null)}>Отметить напечатанные вне ERP</button>}
            </div>
          </div>}

          {tab === "text" && <div className="marking-text-editor">
            <div className="marking-text-list">
              <table aria-label="Надписи для печати">
                <colgroup><col className="c-n" /><col /><col className="c-to" /><col className="c-q" /><col className="c-tot" /><col className="c-x" /></colgroup>
                <thead><tr><th scope="col" className="r">№</th><th scope="col">Надпись</th><th scope="col" className="r">по №</th>
                  <th scope="col" className="r">Копий</th><th scope="col" className="r">Этикеток</th><th scope="col"><span className="visually-hidden-text">Удалить</span></th></tr></thead>
                <tbody>{manualRows.map((item, index) => {
                  const result = analysed[index];
                  const hint = result.error ? "" : seriesHint(result);
                  const mark = result.range ? numberPart(item.text) : null;
                  const lastRow = index === manualRows.length - 1;
                  const enter = (event: React.KeyboardEvent<HTMLInputElement>) => { if (event.key === "Enter" && lastRow && item.text.trim()) { event.preventDefault(); addManualRow(); } };
                  return <tr key={item.id}>
                    <td className="r tnum n">{index + 1}</td>
                    <td className="txt"><div className="marking-text-cell">
                      {mark && <div className="marking-text-mirror" aria-hidden="true">{mark.prefix}<mark>{mark.digits}</mark>{mark.suffix}</div>}
                      <input aria-label={`Надпись ${index + 1}`} name={`marking-text-${item.id}`} autoComplete="off" spellCheck={false} maxLength={300}
                        ref={(node) => { if (node) rowInputs.current.set(item.id, node); else rowInputs.current.delete(item.id); }}
                        value={item.text} disabled={busy} placeholder={index === 0 ? "Например, Жгут FRX.663К.2.КБ4.1" : ""}
                        aria-invalid={Boolean(result.error)} onChange={(event) => updateManualRow(item.id, { text: event.target.value })}
                        onPaste={(event) => pasteRows(event, index)} onKeyDown={enter} /></div>
                      {(result.error || hint) && <div className={`marking-text-ser tnum${result.error ? " is-error" : ""}`} role={result.error ? "alert" : undefined}>{result.error || hint}</div>}</td>
                    <td className="r"><input aria-label={`по № в строке ${index + 1}`} name={`marking-last-${item.id}`} autoComplete="off" inputMode="numeric" className="tnum"
                      placeholder="—" value={item.last} disabled={busy} onChange={(event) => updateManualRow(item.id, { last: event.target.value })} onKeyDown={enter} /></td>
                    <td className="r"><input aria-label={`Копий в строке ${index + 1}`} name={`marking-copies-${item.id}`} autoComplete="off" type="number" inputMode="numeric"
                      min={1} max={500} step={1} value={item.copies} disabled={busy} aria-invalid={result.error.startsWith("Копий")}
                      onChange={(event) => updateManualRow(item.id, { copies: event.target.value })} onKeyDown={enter} /></td>
                    <td className="r tnum tot"><output aria-label={`Итого в строке ${index + 1}`}>{result.error || !item.text.trim() ? EMPTY : formatNumber(result.count)}</output></td>
                    <td><button type="button" className="secondary marking-text-remove" aria-label={`Удалить строку ${index + 1}`} disabled={busy}
                      onClick={() => {
                        setManualRows((rows) => rows.length === 1 ? [{ ...item, text: "", last: "", copies: "1" }] : rows.filter((entry) => entry.id !== item.id));
                        requestAnimationFrame(() => rowInputs.current.get(manualRows[index + 1]?.id ?? manualRows[index - 1]?.id ?? item.id)?.focus());
                      }}>×</button></td>
                  </tr>;
                })}</tbody>
              </table>
            </div>
            <div className="marking-text-foot">
              <button type="button" className="secondary small" disabled={busy} onClick={addManualRow}>Добавить строку</button>
              <span className="machine-muted">Число в конце — первый номер, «по №» — последний · до {formatNumber(MAX_LABELS)} этикеток за раз</span>
              <button type="button" className="link-button" disabled={busy} onClick={() => setManualRows([{ id: nextRow.current++, text: "", last: "", copies: "1" }])}>Очистить</button>
            </div>
            {(totalError || wireError) && <p className="warning-inline" role="alert">{totalError || wireError}</p>}
          </div>}
        </section>

        <aside className="marking-label-box" aria-label="Этикетка и предпросмотр">
          <div className="marking-label-row">
            <label className="marking-label-pick"><span>Этикетка</span>
              <select name="marking-card-profile" autoComplete="off" value={profile?.id ?? ""} disabled={!profiles.length || busy}
                onChange={(event) => chooseProfile(event.target.value)}>
                {!profiles.length && <option value="">{catalog ? "Нет профилей" : "Загрузка…"}</option>}
                {tab === "text" && profiles.length > 0 && !profile && <option value="">Выберите профиль</option>}
                {profiles.map((item) => <option key={item.id} value={item.id}>{sizeText(item.geometry)}{profiles.filter((other) => sizeText(other.geometry) === sizeText(item.geometry)).length > 1 ? ` · ${item.name}` : ""}{item.calibrated ? "" : " · нужна калибровка"}</option>)}
              </select></label>
            {profile && (unprintable ? <span className="marking-chip is-warn">не печатается</span>
              : <span className={`marking-chip${profile.calibrated ? "" : " is-warn"}`}>{profile.calibrated ? "откалибрована" : "нужна калибровка"}</span>)}
            {etkChip && <span className={`marking-chip${etkChip.warn ? " is-warn" : " is-grey"}`}>{etkChip.text}</span>}
            <button type="button" className="link-button marking-label-calibrate" onClick={() => setSetupOpen(true)}>Калибровка…</button>
          </div>
          <LabelBox key={activePreview?.manifest_hash ?? "none"} preview={activePreview} profileGeometry={profile?.geometry}
            empty={tab === "jobs" ? (jobPreviewError ? "Предпросмотр не получен" : !job ? "Выберите задание — здесь появится этикетка" : jobLeft === 0 ? "Все этикетки задания напечатаны" : "Обновляем предпросмотр…")
              : (previewError ? "Предпросмотр не получен" : !lines.length ? "Введите надпись — здесь появится этикетка" : !request ? "Проверьте параметры слева" : "Обновляем предпросмотр…")}
            onRefresh={tab === "jobs" ? (job ? () => setJobTick((tick) => tick + 1) : undefined) : (previewError ? () => setRefreshTick((tick) => tick + 1) : undefined)}
            refreshLabel={tab === "jobs" ? "Обновить предпросмотр" : "Повторить предпросмотр"} busy={busy} />
          {tab === "jobs" && jobPreviewError && <p className="warning-inline">{jobPreviewError}</p>}
          {tab === "text" && previewError && <p className="warning-inline">{previewError}</p>}
          {tab === "text" && <label className="marking-text-wire"><span className="machine-muted">Ø провода, мм</span>
            <input aria-label="Ø провода, мм" name="marking-card-wire" inputMode="decimal" autoComplete="off" spellCheck={false} placeholder="—" value={wire} disabled={busy}
              aria-invalid={Boolean(wireError)} onChange={(event) => setWire(event.target.value)} />
            <span className="machine-muted">проверит, хватит ли флажка на провод</span></label>}
        </aside>
      </div>

      <div className="marking-bar" role="group" aria-label="Печать">
        <div className="seg-tabs" role="group" aria-label="Порядок этикеток">
          {tab === "jobs" ? <>
            <button type="button" className={!interleave ? "on" : ""} aria-pressed={!interleave} disabled={busy} onClick={() => setInterleave(false)}>По КБ</button>
            <button type="button" className={interleave ? "on" : ""} aria-pressed={interleave} disabled={busy} onClick={() => setInterleave(true)}>Через КБ по проводу</button>
          </> : <>
            <button type="button" className={order === "listed" ? "on" : ""} aria-pressed={order === "listed"} disabled={busy} onClick={() => setOrder("listed")}>Как введено</button>
            <button type="button" className={order === "number" ? "on" : ""} aria-pressed={order === "number"} disabled={busy} onClick={() => setOrder("number")}>По № провода</button>
          </>}
        </div>
        <div className="marking-bar-notes" role="status" id="marking-bar-note">
          {error && <span className="tone-danger" role="alert">{error}</span>}
          {notice && <span className="tone-ok">{notice}</span>}
          {barReason && <span className="tone-warn">{busy ? "Ставим этикетки в очередь…" : barReason}</span>}
          {!barReason && !notice && !error && <span className="machine-muted">Готово к печати</span>}
        </div>
        <span className="marking-bar-sum tnum">{(tab === "text" || job) && <><strong>{formatNumber(total)} {labelsNominative(total)}</strong>{profile ? ` · ${sizeText(profile.geometry)}` : ""}</>}</span>
        {pendingCount > 0 && canCancel && <button type="button" className="secondary" disabled={busy} onClick={() => setCancel({ reason: "Остановлена оператором" })}>
          Отменить оставшиеся {formatNumber(pendingCount)}…</button>}
        <button type="button" className="secondary" disabled={!ready || (tab === "jobs" ? !job || jobLeft === 0 : !request)} aria-describedby="marking-bar-note" onClick={printTrial}>Пробная · 1</button>
        <button type="button" className="primary" disabled={!ready || (tab === "jobs" ? !job || jobLeft === 0 : !request)} aria-describedby="marking-bar-note" onClick={printNow}>
          {busy ? "Обработка…" : tab === "jobs" && !job ? "Печатать…" : tab === "jobs" && jobLeft === 0 ? "Всё напечатано" : printText(total)}</button>
      </div>
      {cancel && batch && <div className="marking-cancel" role="group" aria-label="Отмена оставшихся">
        <span>Отменить {formatNumber(pendingCount)} эт., ещё не переданных принтеру. Переданные принтеру отмена не останавливает.</span>
        <label>Причина отмены<input name="marking-cancel-reason" autoComplete="off" maxLength={1000} disabled={busy} value={cancel.reason}
          onChange={(event) => setCancel({ reason: event.target.value })} /></label>
        <button type="button" className="primary" disabled={busy || !cancel.reason.trim()} onClick={() => void cancelRest()}>{busy ? "Обработка…" : `Отменить ${formatNumber(pendingCount)} эт.`}</button>
        <button type="button" className="secondary" disabled={busy} onClick={() => setCancel(null)}>Назад</button>
      </div>}

      {batch && <details className="machine-facts marking-card-fold">
        <summary>Ход партии и перепечатка</summary>
        <MarkingBatchProgress key={`${batch.id}:${cancelTick}`} initial={batch} onChange={setBatch}
          onReprinted={(next) => { setBatch(next); remember(`${storage}:batch`, next.id); }} />
      </details>}

      <details className="machine-facts marking-card-fold">
        <summary>Журнал печати <span className="machine-muted">· последние 30 партий</span></summary>
        {state?.journal.length ? <ul className="marking-card-journal">{state.journal.slice(0, 30).map((item, index) => <li key={index}>
          <span className="machine-mono tnum">{formatMoment(item.at)}</span> <span className={item.tone !== "ok" && item.tone !== "neutral" ? `tone-${item.tone}` : ""}>{item.text}</span></li>)}</ul>
          : <p className="machine-muted">Печати ещё не было</p>}
      </details>
      <details className="machine-facts marking-card-fold">
        <summary>Подключение <span className="machine-muted">{state ? `· ПК ${state.connection.pc || EMPTY}, ${state.connection.ip || "IP —"}, агент ${state.connection.version || EMPTY}` : ""}</span></summary>
        {state && <dl>{([["ПК", state.connection.pc], ["IP", state.connection.ip], ["Агент", state.connection.agent], ["Версия агента", state.connection.version],
          ["Связь", state.connection.link.text], ["Последний сигнал", state.connection.last_seen ? formatMoment(state.connection.last_seen) : ""],
          ...state.connection.extra] as [string, string][]).map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value || EMPTY}</dd></div>)}</dl>}
      </details>
    </section>
    {printing && <MarkingPrintWindow source={printing.source} remaining equipmentId={equipmentId} profileId={profile?.id}
      title={`${printing.title} · ${row.inventory}`} close={() => { setPrinting(null); setReload(reload + 1); setJobTick((tick) => tick + 1); }} />}
    {setupOpen && <MarkingSetupWindow equipmentId={equipmentId} inventory={row.inventory} title={title} canEdit={canConfigure}
      canWrite={canWrite} pendingSetup={Boolean(row.pending_setup)} sampleText={lines[0]?.text}
      close={() => { setSetupOpen(false); setReload(reload + 1); }} />}
    {outside && <MarkingOutsideWindow group={outside} close={() => setOutside(null)} onChange={() => { if (job) void refreshJob(job); }} />}
  </PageWindow>;
}

/** Одна крупная этикетка (картинка сервера по ширине блока), «‹ N из M ›» и следующие этикетки текстом. */
function LabelBox({ preview, profileGeometry, empty, onRefresh, refreshLabel, busy }: { preview: MarkingPreview | null;
  profileGeometry?: { width_mm: number; height_mm: number }; empty: string; onRefresh?: () => void; refreshLabel: string; busy: boolean }) {
  const [index, setIndex] = useState(0);
  const flat = useMemo(() => preview ? preview.labels.flatMap((label) => Array.from({ length: Math.max(1, label.quantity) }, () => label)) : [], [preview]);
  if (!preview || !flat.length) {
    return <div className="marking-label-empty">
      <span className="marking-label-blank" aria-hidden="true" style={{ aspectRatio: profileGeometry ? `${profileGeometry.width_mm} / ${profileGeometry.height_mm}` : "100 / 20" }}>Аа</span>
      <p>{empty}</p>
      {onRefresh && <button type="button" className="secondary small" disabled={busy} onClick={onRefresh}>{refreshLabel}</button>}
    </div>;
  }
  const at = Math.min(index, flat.length - 1);
  const label = flat[at];
  return <div className="marking-label-view" aria-label="Предпросмотр">
    <img className="marking-label-img" src={`data:image/png;base64,${label.png_b64}`} alt={`Этикетка: ${label.text}`}
      width={Math.round(preview.width_mm * preview.dpi / 25.4)} height={Math.round(preview.height_mm * preview.dpi / 25.4)} />
    <div className="marking-label-cap tnum">{sizeText(preview)} · как выйдет с принтера</div>
    <div className="marking-pager tnum">
      <button type="button" className="secondary small" aria-label="Предыдущая этикетка" disabled={at === 0} onClick={() => setIndex(at - 1)}>‹</button>
      <span><b>{formatNumber(at + 1)}</b> из {formatNumber(flat.length)}</span>
      <button type="button" className="secondary small" aria-label="Следующая этикетка" disabled={at >= flat.length - 1} onClick={() => setIndex(at + 1)}>›</button>
      {onRefresh && <button type="button" className="link-button" disabled={busy} onClick={onRefresh} aria-label={refreshLabel}>Обновить</button>}
    </div>
    {flat.length > at + 1 && <ol className="marking-next" aria-label="Следующие этикетки">
      {flat.slice(at + 1, at + 1 + NEXT_SHOWN).map((item, offset) => <li key={at + offset}><span className="tnum">{formatNumber(at + offset + 2)}</span><span>{item.text}</span></li>)}
    </ol>}
  </div>;
}
