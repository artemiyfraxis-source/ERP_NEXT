import { useEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { normalizeProjectNumber } from "./projectNumber";
import { productionApi, type VswrTaskListItem } from "./api";
import { formatDayMonth, formatMoment, formatNumber } from "./format";
import { parseServerTime, shopNow } from "./serverTime";
import { qualityApi, type QcBoard, type QcBoardGroup, type QcBoardItem, type QcCounts, type QcItemState, type QcProject, type QcProjectKb, type QcRejectionRow, type QcScanItem, type QcVswrProgress } from "./qualityApi";
import { BY_ITEMS_NOTE, QcReworkTab } from "./QcRework";
import { scanText } from "./vnaScan";

/** Значок состояния изделия в карточке задания; та же легенда там же. */
export const STATE_MARKS: Record<QcItemState, { mark: string; tone: string; label: string }> = {
  waiting: { mark: "•", tone: "", label: "ждёт" },
  open: { mark: "•", tone: "tone-info", label: "проверяется" },
  rework: { mark: "↺", tone: "tone-warn", label: "на доработке" },
  rejected: { mark: "✗", tone: "tone-danger", label: "брак" },
  rejected_batch: { mark: "✗", tone: "tone-danger", label: "брак (коробкой)" },
  accepted: { mark: "✓", tone: "tone-ok", label: "годен" },
  scrapped: { mark: "✗", tone: "tone-danger", label: "списан" },
  idle: { mark: "", tone: "muted", label: "не сдано" },
};

/** «КСВН ≤ 1,99 · 1 из 50 · померено 2 из 4 · брак 1» — ход замеров задания в карточке задания. */
export function vswrProgressText(progress: QcVswrProgress): string {
  if (progress.mode === "none") return "КСВН не проверять";
  if (progress.mode === "unread") return "КСВН: ЭТК не прочитана";
  const norm = progress.norm_vswr_max != null ? ` ≤ ${formatNumber(progress.norm_vswr_max, { digits: 2 })}` : "";
  const sample = progress.mode === "sample" ? ` · 1 из ${progress.every}` : "";
  return `КСВН${norm}${sample} · померено ${progress.measured} из ${progress.total}${progress.failed ? ` · брак ${progress.failed}` : ""}`;
}

/** Проект без кода (задание без проекта) показываем словами, не пустой ячейкой. */
export const projectLabel = (code: string) => code || "Без проекта";
/** Что значит «без ОТК» — подсказка колонки и счётчиков. */
export const WITHOUT_QC = "Отгружено без решения ОТК";
/** «КБ4» — последний отрезок номера задания «831К..КБ4». */
export const kbName = (item: string) => item.split(".").pop() || item;

/** Коробка, найденная сканом (`GET /qc/scan`, ключ `boxes`; старый сервер его не шлёт). `state` — что с ней у ОТК. */
export interface QcScanBox {
  box_id: string; code: string | null; number: string | null; task_id: string; task_number: string; project: string; item: string;
  state: "waiting" | "inspected" | "not_handed" | "other_operation" | "closed" | "shipped"; operation_position: number;
}
type ScanAnswer = { items: QcScanItem[]; boxes?: QcScanBox[] };
const boxName = (box: QcScanBox) => box.code || box.number || "";

/** Коробка для окна проекта: выбрать её, а нет её там — сказать `missed`. */
export interface SoughtBox { id: string; name: string; missed: string }
/** Что с коробкой, если в окне проекта её не выбрать: КБ по изделиям, решена давно, израсходована, отгружена. */
export function missedBoxText(box: QcScanBox, kb: Pick<QcProjectKb, "batch"> | undefined): string {
  const why = box.state === "inspected" ? "ОТК её уже проверил"
    : box.state === "closed" ? "израсходована, ОТК её не ждёт"
    : box.state === "shipped" ? "КБ уже отгружен, приёмки этой коробки не было"
    : kb && !kb.batch ? "ждёт ОТК, но этот КБ принимают по изделиям — выберите изделие"
    : "ждёт ОТК, но в списке её нет — обновите страницу";
  return `Коробка ${boxName(box)}: ${why}. В этом окне она не выбрана`;
}

/** «591К.3: в ОТК дел нет» — проекта нет на доске: все его изделия — в «Реестре изделий» (обход 26.12). */
export function NothingInQc({ project, box = "" }: { project: string; box?: string }) {
  const href = `/?section=registry${project ? `&project=${encodeURIComponent(project)}` : ""}`;
  return <>{box && `Коробка ${box} · `}{projectLabel(project)}: в ОТК дел нет. <a href={href}>Реестр изделий</a></>;
}

type BoardTab = "projects" | "decisions" | "rework" | "accepted";
const EMPTY_COUNTS: QcCounts = { items: 0, idle: 0, waiting: 0, rework: 0, rejected: 0, accepted: 0, scrapped: 0 };
const WEEK_MS = 7 * 24 * 3600 * 1000;

interface DecisionRow {
  key: string; source: "цех" | "ОТК"; number: string; project: string; kb: string; product: string; amount: string; character: string;
  description: string; who: string; at: string | null; group: QcBoardGroup; item?: QcBoardItem;
}

/** Строки «Брак — решение»: брак цеха, брак ОТК коробок и изделия в состоянии «брак» — по одной строке на каждое.
 *  «Номер» — номер брака Б-…, изделие (зав. номер) или коробка — в своей колонке (обход 21.12 Q10). */
export function decisionRows(groups: QcBoardGroup[]): DecisionRow[] {
  const rows: DecisionRow[] = [];
  for (const group of groups) {
    const project = group.task?.project ?? "";
    const kb = group.task ? kbName(group.task.item) : "";
    if (group.kind === "defect" && group.defect) {
      const defect = group.defect;
      rows.push({ key: group.key, source: "цех", number: defect.number, project, kb, product: "", amount: `${defect.quantity} шт`, character: defect.character,
        description: defect.description, who: defect.operator, at: group.handed_at, group });
    } else if (group.kind === "box_reject" && group.rejection) {
      const rejection = group.rejection;
      rows.push({ key: group.key, source: "ОТК", number: rejection.defect_number ?? "", project, kb, product: rejection.box ? `коробка ${rejection.box}` : "",
        amount: `${rejection.rejected} шт`, character: rejection.character, description: rejection.description, who: rejection.inspector ?? "", at: group.handed_at, group });
    } else if (group.kind === "items") {
      for (const item of group.items.filter((entry) => entry.state === "rejected")) {
        rows.push({ key: `${group.key}:${item.serial_id}`, source: "ОТК", number: item.defect_number ?? "", project, kb, product: item.factory_number || item.short, amount: "1 изделие",
          character: item.defect_character + (item.defects && item.defects.length > 1 ? ` +${item.defects.length - 1}` : ""), description: item.defect_description || item.reason, who: item.inspector, at: item.decided_at, group, item });
      }
    }
  }
  return rows;
}

/** КБ, принятые целиком за последние 7 дней, свежие выше. */
export function acceptedRows(projects: QcProject[], now = shopNow().getTime()): Array<{ project: QcProject; kb: QcProjectKb }> {
  return projects.flatMap((project) => project.kbs.filter((kb) => kb.done && kb.last_accepted_at && (parseServerTime(kb.last_accepted_at)?.getTime() ?? 0) >= now - WEEK_MS)
    .map((kb) => ({ project, kb })))
    .sort((left, right) => (right.kb.last_accepted_at ?? "").localeCompare(left.kb.last_accepted_at ?? ""));
}

/** Задания КСВН, которых нет на доске (ещё не сданы в ОТК), — проектами с нулевыми счётчиками. */
function coaxProjects(tasks: VswrTaskListItem[], known: Set<string>): QcProject[] {
  const byProject = new Map<string, QcProject>();
  for (const task of tasks) {
    if (known.has(task.id) || task.control.mode === "none") continue;
    const code = task.project ?? "";
    const project = byProject.get(code) ?? { key: normalizeProjectNumber(code), project: code, customer: "", deadline: null, last_handed_at: null, active: false, counts: { ...EMPTY_COUNTS }, kbs: [] };
    project.kbs.push({ task_id: task.id, task_number: task.number, kb: kbName(task.item), item: task.item, name: task.name, quantity: task.quantity,
      handed_at: null, control: "", escalated: false, vswr_mode: task.control.mode as QcProjectKb["vswr_mode"],
      vswr_norm: task.norm.status === "ok" ? task.norm.vswr_max : null, batch: false,
      counts: { ...EMPTY_COUNTS, items: task.quantity, idle: task.quantity }, last_accepted_at: null, done: false });
    project.counts.items += task.quantity;
    project.counts.idle += task.quantity;
    byProject.set(code, project);
  }
  return [...byProject.values()];
}

const Count = ({ value, tone }: { value: number; tone?: string }) =>
  value ? <b className={tone}>{value}</b> : <span className="qcb-zero">0</span>;

/** Строка таблицы целиком нажимаема; Enter на строке — то же, что щелчок. */
const rowProps = (open: () => void) => ({
  tabIndex: 0, onClick: open,
  onKeyDown: (event: KeyboardEvent<HTMLElement>) => { if (event.key === "Enter" && event.target === event.currentTarget) open(); },
});

/** Доска ОТК (владелец 07.12.2026): станция скана, затем «Проекты в ОТК» таблицей — по строке на проект; «Брак — решение»;
 *  «Доработка» — брак коробок после решения (шаг T3 22.12: сдать снова, исправить решение, списать остаток); «Принято за
 *  7 дней». Проект открывается карточкой с изделиями по КБ (QcProjectWindow). */
export function QcBoardView({ board, canQuality, canDecide, canHandIn = false, onChanged, initialShowVswr = false, flow = false, onFlow, itemOpen = false,
  onOpenTask, onOpenProject, onDecide }: {
  board: QcBoard;
  canQuality: boolean;
  canDecide: boolean;
  /** «Сдать после доработки» / «Отменить сдачу»: «Задания» на правку (маршруты требуют её и у мастера); участник ли — решает сервер. */
  canHandIn?: boolean;
  /** Действие на вкладке «Доработка» выполнено или отклонено — перечитать доску. */
  onChanged?: () => void | Promise<void>;
  /** `?tab=vswr`: сразу показать задания КСВН, ещё не сданные в ОТК. */
  initialShowVswr?: boolean;
  /** «Поток»: скан → карточка задания на этом изделии с замером на ВАЦ → закрыли — снова скан. */
  flow?: boolean;
  onFlow?: (on: boolean) => void;
  /** Открыта карточка: в «Потоке» поле скана берёт фокус, когда она закрылась. */
  itemOpen?: boolean;
  onOpenTask: (taskId: string, serialId?: string) => void;
  /** Проект ОТК — рабочее место; скан передаёт изделие и его задание, чтобы оно сразу открылось справа. */
  onOpenProject: (project: QcProject, serialId?: string, taskId?: string, box?: SoughtBox) => void;
  onDecide: (group: QcBoardGroup, item?: QcBoardItem) => void;
}) {
  const [tab, setTab] = useState<BoardTab>("projects");
  const [query, setQuery] = useState("");
  const [showVswr, setShowVswr] = useState(initialShowVswr);
  const [scan, setScan] = useState("");
  const [scanError, setScanError] = useState<ReactNode>("");
  const [matches, setMatches] = useState<QcScanItem[]>([]);
  const [boxes, setBoxes] = useState<QcScanBox[]>([]);
  const [scanning, setScanning] = useState(false);
  const scanInput = useRef<HTMLInputElement>(null);
  // Ответ на скан действует, только пока контролёр ждёт его: набран другой номер, открыто другое или доска закрыта — ответ
  // прошлого скана ничего не открывает.
  const scanRun = useRef(0);
  const dropScan = () => { scanRun.current += 1; setScanning(false); };
  useEffect(() => () => { scanRun.current += 1; }, []);
  useEffect(() => { if (flow && !itemOpen) scanInput.current?.focus(); }, [flow, itemOpen]);

  const projects = board.projects ?? [];
  const today = board.today ?? { checked: 0, rejected: 0 };
  const decisions = useMemo(() => decisionRows(board.groups), [board]);
  const accepted = useMemo(() => acceptedRows(projects), [board]);
  const working = projects.filter((project) => project.active);
  const acceptedWithoutQc = accepted.some(({ kb }) => kb.counts.without_qc);

  // Брак коробок (решения и штуки по состояниям) — вкладка «Доработка»; перечитывается вместе с доской.
  const [rejections, setRejections] = useState<QcRejectionRow[] | null>(null);
  const [rejectionsError, setRejectionsError] = useState("");
  const [rejectionsRead, setRejectionsRead] = useState(0);
  useEffect(() => {
    let live = true;
    qualityApi.rejections().then((result) => { if (live) { setRejections(result.rejections ?? []); setRejectionsError(""); } })
      .catch((reason) => { if (live) { setRejections((last) => last ?? []); setRejectionsError(reason instanceof Error ? reason.message : "Брак коробок не загрузился"); } });
    return () => { live = false; };
  }, [board, rejectionsRead]);
  /** Брак коробки у КБ, которую ОТК принимает по изделиям: решения по коробке сервер не примет. */
  const byItems = useMemo(() => new Set((rejections ?? []).filter((row) => row.by_items).map((row) => row.id)), [rejections]);
  // Штуки — те же, что в колонке «На доработке» таблицы проектов: число на вкладке равно её сумме.
  const reworkCount = working.reduce((sum, project) => sum + project.counts.rework, 0);

  const [coax, setCoax] = useState<VswrTaskListItem[] | null>(null);
  const [coaxError, setCoaxError] = useState("");
  useEffect(() => {
    if (!showVswr || coax) return;
    productionApi.vswrTasks().then((result) => setCoax(result.tasks))
      .catch((reason) => setCoaxError(reason instanceof Error ? reason.message : "Задания КСВН не загрузились"));
  }, [showVswr]);
  const extra = useMemo(() => showVswr && coax ? coaxProjects(coax, new Set(projects.flatMap((project) => project.kbs.map((kb) => kb.task_id)))) : [],
    [showVswr, coax, board]);

  // Зав. номера по проектам — для поиска «FRX.831К.КБ4.5» в строке проекта.
  const serials = useMemo(() => {
    const map = new Map<string, string>();
    for (const group of board.groups) {
      const numbers = group.items.map((item) => item.factory_number ?? "").join(" ");
      if (group.task && numbers.trim()) { const key = normalizeProjectNumber(group.task.project); map.set(key, `${map.get(key) ?? ""} ${numbers}`); }
    }
    return map;
  }, [board]);
  const needle = query.trim().toLocaleLowerCase("ru");
  const shown = [...working, ...extra].filter((project) => !needle || [project.project, project.customer, serials.get(project.key) ?? "",
    ...project.kbs.map((kb) => `${kb.kb} ${kb.item} ${kb.name}`)].join(" ").toLocaleLowerCase("ru").includes(needle));
  // «Без ОТК» — колонка только когда такие изделия есть: у остальных таблица прежняя.
  const shownWithoutQc = shown.some((project) => project.counts.without_qc);

  const clearScan = () => { setScanError(""); setMatches([]); setBoxes([]); };
  const openProject = (...target: Parameters<typeof onOpenProject>) => { dropScan(); onOpenProject(...target); };
  const decide = (row: DecisionRow) => { dropScan(); onDecide(row.group, row.item); };

  function openMatch(match: QcScanItem) {
    setScan(""); clearScan();
    const project = projects.find((entry) => entry.key === normalizeProjectNumber(match.project));
    // «Поток» и изделие вне доски проектов — прежний путь: сразу проверка изделия в задании.
    if (flow || !project) onOpenTask(match.task_id, match.serial_id);
    else onOpenProject(project, match.serial_id, match.task_id);
  }

  /** Ждущей коробки на открытой доске ещё нет (сдали после загрузки) — сперва перечитать доску, потом открывать. */
  const [reread, setReread] = useState<QcScanBox | null>(null);
  useEffect(() => { if (reread) { setReread(null); openBox(reread); } }, [reread]);
  async function foundBox(box: QcScanBox) {
    if (box.state !== "waiting" || !onChanged || board.groups.some((group) => group.box?.id === box.box_id)) { openBox(box); return; }
    const run = scanRun.current;
    await onChanged();
    if (run === scanRun.current) setReread(box);
  }

  /** Коробка → окно её проекта с ней; ОТК её не ждёт — словами, что с ней. */
  function openBox(box: QcScanBox) {
    clearScan();
    if (box.state === "not_handed") { setScanError(`Коробка ${boxName(box)} ещё не сдана в ОТК`); return; }
    if (box.state === "other_operation") { setScanError(`Коробка ${boxName(box)} — с операции ${box.operation_position}: в ОТК сдают коробку последней операции`); return; }
    const project = projects.find((entry) => entry.key === normalizeProjectNumber(box.project) && entry.kbs.some((kb) => kb.task_id === box.task_id));
    const kb = project?.kbs.find((entry) => entry.task_id === box.task_id);
    if (!project) { setScanError(<NothingInQc project={box.project} box={boxName(box)} />); return; }
    setScan("");
    onOpenProject(project, undefined, box.task_id, { id: box.box_id, name: boxName(box), missed: missedBoxText(box, kb) });
  }

  async function submitScan() {
    const text = scan.trim();
    if (!text || scanning) return;
    const run = ++scanRun.current;
    setScanning(true);
    clearScan();
    try {
      // Сканер при русской раскладке набирает «АКЧю…» — сначала исправленный текст, затем как набрано («ПЗ-0412-0005»).
      const typed = scanText(text);
      let found: ScanAnswer = await qualityApi.scan(typed);
      if (typed !== text && !found.items.length && !found.boxes?.length && run === scanRun.current) found = await qualityApi.scan(text);
      if (run !== scanRun.current) return;
      const foundBoxes = found.items.length ? [] : found.boxes ?? [];
      if (found.items.length === 1) openMatch(found.items[0]);
      else if (found.items.length) { setScanError(`«${text}» — несколько изделий, выберите:`); setMatches(found.items); }
      else if (foundBoxes.length === 1) await foundBox(foundBoxes[0]);
      else if (foundBoxes.length) { setScanError(`«${text}» — несколько коробок, выберите:`); setBoxes(foundBoxes); }
      else setScanError(`«${text}» — ни изделия, ни коробки с таким номером нет`);
    } catch (reason) {
      if (run === scanRun.current) setScanError(reason instanceof Error ? reason.message : "Поиск не выполнен");
    } finally {
      if (run === scanRun.current) setScanning(false);
    }
  }

  const tabs: Array<{ id: BoardTab; label: string; count: number; red?: boolean }> = [
    { id: "projects", label: "Проекты в ОТК", count: working.length + extra.length },
    { id: "decisions", label: "Брак — решение", count: decisions.length, red: decisions.length > 0 },
    { id: "rework", label: "Доработка", count: reworkCount },
    { id: "accepted", label: "Принято за 7 дней", count: accepted.length },
  ];

  return <div className="qc-board">
    {canQuality && <section className="qcb-station" aria-label="Станция ОТК">
      <form className="qcb-scan" role="search" onSubmit={(event) => { event.preventDefault(); void submitScan(); }}>
        <input ref={scanInput} name="qc-scan" autoComplete="off" aria-label="Скан или номер изделия или коробки"
          placeholder="Изделие или коробка: FRX.831К.КБ4.5"
          value={scan} onChange={(event) => { setScan(event.target.value); clearScan(); dropScan(); }} />
        <button type="submit" className="primary" disabled={!scan.trim() || scanning}>Найти</button>
      </form>
      {onFlow && <button type="button" role="switch" aria-checked={flow} className={`qcb-switch${flow ? " on" : ""}`}
        title="Скан изделия открывает его задание с замером на ВАЦ; закрыли — снова скан" onClick={() => onFlow(!flow)}><i aria-hidden="true" />Поток</button>}
      <span className="qcb-today muted">Сегодня проверено <b className="tabular">{today.checked}</b> · брак <b className={`tabular${today.rejected ? " tone-danger" : ""}`}>{today.rejected}</b></span>
    </section>}
    {scanError && <p className="danger-text qcb-scan-error" role="alert">{scanError}
      {matches.map((match) => <button key={match.serial_id} type="button" className="secondary small" onClick={() => openMatch(match)}>
        {match.factory_number || match.short} · {projectLabel(match.project)}</button>)}
      {boxes.map((box) => <button key={box.box_id} type="button" className="secondary small" onClick={() => void foundBox(box)}>
        Коробка {boxName(box)} · {projectLabel(box.project)}</button>)}</p>}
    <div className="qcb-bar">
      <div className="seg-tabs" role="tablist" aria-label="Разделы доски ОТК">
        {tabs.map((entry) => <button key={entry.id} type="button" role="tab" aria-selected={tab === entry.id} className={tab === entry.id ? "on" : undefined}
          onClick={() => setTab(entry.id)}>{entry.label} <span className={`qcb-cnt${entry.red ? " red" : ""}`}>{entry.count}</span></button>)}
      </div>
      {tab === "projects" && <>
        <input type="search" className="qcb-search" name="qc-search" aria-label="Поиск по доске" placeholder="Поиск: проект, КБ, зав. номер" value={query}
          onChange={(event) => setQuery(event.target.value)} />
        <label className="qcb-vswr-toggle"><input type="checkbox" checked={showVswr} onChange={(event) => setShowVswr(event.target.checked)} />
          Показать задания КСВН, ещё не сданные в ОТК</label>
      </>}
    </div>
    {coaxError && showVswr && <p className="warning-inline" role="status">{coaxError}</p>}

    {tab === "projects" && <div className="qcb-table qcb-projects"><table aria-label="Проекты в ОТК">
      <thead><tr><th>Проект</th><th>Заказчик</th><th>Срок отгрузки</th><th className="num">КБ</th><th className="num">Изделий</th><th className="num">Ждут ОТК</th>
        <th className="num">На доработке</th><th className="num">Брак</th><th className="num" title="Брак цеха, ждущий решения: в штуки КБ не входит">Брак цеха</th><th className="num">Годны</th>{shownWithoutQc && <th className="num" title={WITHOUT_QC}>Без ОТК</th>}<th>Последняя сдача</th><th /></tr></thead>
      <tbody>{shown.length ? shown.map((project) => {
        const open = () => openProject(project);
        return <tr key={`${project.active ? "" : "x:"}${project.project}`} className={project.counts.rejected || project.shop ? "hot" : undefined} aria-label={projectLabel(project.project)} {...rowProps(open)}>
          <td className="key">{projectLabel(project.project)}</td>
          <td className="name" title={project.customer}>{project.customer || "—"}</td>
          <td className="tabular">{project.deadline ? formatDayMonth(project.deadline) : "—"}</td>
          <td className="num tabular">{project.kbs.length}</td>
          <td className="num tabular">{project.counts.items}</td>
          <td className="num tabular"><Count value={project.counts.waiting} /></td>
          <td className="num tabular"><Count value={project.counts.rework} tone="tone-warn" /></td>
          <td className="num tabular"><Count value={project.counts.rejected} tone="tone-danger" /></td>
          <td className="num tabular" title={project.shop ? `брак цеха ждёт решения: ${project.shop} шт` : undefined}><Count value={project.shop ?? 0} tone="tone-danger" /></td>
          <td className="num tabular"><Count value={project.counts.accepted} tone="tone-ok" /></td>
          {shownWithoutQc && <td className="num tabular"><Count value={project.counts.without_qc ?? 0} tone="muted" /></td>}
          <td className="tabular">{formatMoment(project.last_handed_at) || "—"}</td>
          <td className="act"><button type="button" className="primary small" onClick={(event) => { event.stopPropagation(); open(); }}>Открыть</button></td>
        </tr>;
      }) : <tr className="qcb-empty"><td colSpan={12}><b>{needle ? "Ничего не найдено" : "Сейчас проверять нечего"}</b>
        {!needle && "Проект появится здесь, когда монтажник сдаст коробку с последней операции."}</td></tr>}</tbody>
    </table></div>}

    {tab === "decisions" && <div className="qcb-table qcb-decisions"><table aria-label="Брак — решение">
      <thead><tr><th>Откуда</th><th>Номер</th><th>Проект</th><th>КБ</th><th>Изделие</th><th>Сколько</th><th>Характер брака</th><th>Описание</th><th>Кто зафиксировал</th><th>Когда</th><th /></tr></thead>
      <tbody>{decisions.length ? decisions.map((row) => {
        // Решение по изделию КБ «по изделиям» — в карточке изделия, без права — только список: такая строка не нажимается.
        const byItem = Boolean(row.group.rejection && byItems.has(row.group.rejection.id));
        const open = canDecide && !byItem ? () => decide(row) : undefined;
        return <tr key={row.key} className={open ? "hot" : "hot still"} aria-label={`Брак ${row.number || row.product}`} {...(open ? rowProps(open) : {})}>
        <td><span className={`qcb-tag ${row.source === "цех" ? "shop" : "bad"}`}>{row.source}</span></td>
        <td className="key tabular">{row.number || "—"}</td>
        <td>{projectLabel(row.project)}</td><td>{row.kb}</td><td className="tabular">{row.product || "—"}</td><td>{row.amount}</td>
        <td className="tone-danger qcb-long" title={row.character}><span>{row.character || "—"}</span></td>
        <td className="qcb-long wide" title={row.description}><span>{row.description || "—"}</span></td>
        <td>{row.who || "—"}</td><td className="tabular">{formatMoment(row.at) || "—"}</td>
        <td className="act">{byItem ? <span className="muted qcb-elsewhere">{BY_ITEMS_NOTE}</span> : open && <button type="button" className="primary small" onClick={(event) => { event.stopPropagation(); open(); }}>Решение…</button>}</td>
      </tr>;
      }) : <tr className="qcb-empty"><td colSpan={11}><b>Брака на решение нет</b></td></tr>}</tbody>
    </table></div>}

    {tab === "rework" && <QcReworkTab rejections={rejections} projects={projects} groups={board.groups} onOpenProject={openProject} error={rejectionsError} canHandIn={canHandIn} canDecide={canDecide}
      onChanged={onChanged ?? (() => setRejectionsRead((value) => value + 1))} />}

    {tab === "accepted" && <div className="qcb-table qcb-accepted"><table aria-label="Принято за 7 дней">
      <thead><tr><th>Проект</th><th>КБ</th><th>Изделие</th><th className="num">Шт</th><th className="num">Годны</th>{acceptedWithoutQc && <th className="num" title={WITHOUT_QC}>Без ОТК</th>}<th className="num">Списано</th><th>Принято</th><th /></tr></thead>
      <tbody>{accepted.length ? accepted.map(({ project, kb }) => {
        const open = () => openProject(project);
        return <tr key={kb.task_id} aria-label={`${projectLabel(project.project)} ${kb.kb}`} {...rowProps(open)}>
          <td className="key">{projectLabel(project.project)}</td><td>{kb.kb}</td>
          <td className="name" title={kb.name}>{kb.name}</td>
          <td className="num tabular">{kb.quantity}</td>
          <td className="num tabular"><Count value={kb.counts.accepted} tone="tone-ok" /></td>
          {acceptedWithoutQc && <td className="num tabular"><Count value={kb.counts.without_qc ?? 0} tone="muted" /></td>}
          <td className="num tabular"><Count value={kb.counts.scrapped} tone="tone-danger" /></td>
          <td className="tabular">{formatMoment(kb.last_accepted_at)}</td>
          <td className="act"><button type="button" className="secondary small" onClick={(event) => { event.stopPropagation(); open(); }}>Открыть</button></td>
        </tr>;
      }) : <tr className="qcb-empty"><td colSpan={8}><b>За 7 дней ничего не принято</b></td></tr>}</tbody>
    </table></div>}
  </div>;
}
