import { useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  ApiError,
  productionApi,
  type Principal,
  type ProductionBox,
  type ProductionInstrument,
  type ProductionTask,
  type QcCheck,
  type QcPlan,
} from "./api";
import { formatNumber, formatRecordedDay, plural } from "./format";
import { canAct } from "./navigation";
import { normalizeProjectNumber } from "./projectNumber";
import { boxTitle } from "./BoxLabel";
import { PageWindow } from "./PageWindow";
import { printCoaxPassport } from "./coaxPassportPrint";
import { useCanPrint } from "./rights";
import { NothingInQc, QcBoardView, type SoughtBox } from "./QcBoard";
import { QcProjectWindow } from "./QcProjectWindow";
import { QcItemWindow } from "./QcItemWindow";
import { QcTaskWindow } from "./QcTaskWindow";
import { QcDecisionWindow, defectStandards, sectionLabel, vswrDefectCode } from "./QcRejectWindow";
import { QualityMethods } from "./QualityMethods";
import { ProductionPassports } from "./ProductionPassports";
import { qualityApi, type PassportQueue, type QcBoard, type QcBoardGroup, type QcBoardItem, type QcDisposition, type QcProject } from "./qualityApi";
import "./quality.css";

type Mutate = (key: string, operation: () => Promise<unknown>) => Promise<boolean>;

/** Старые вкладки ведут на доску (план ОТК v2 §3): «Замеры КСВН» — с заданиями КСВН, ещё не сданными в ОТК. */
function urlShowVswr(): boolean {
  return new URLSearchParams(window.location.search).get("tab") === "vswr";
}

type QualityTab = "board" | "methods" | "passports";

/** Вкладка ОТК из адреса: `&tab=methods` — «Методики» (СТО ФРАК-002 и ФРАК-001), иначе доска. */
function urlTab(): QualityTab {
  const tab = new URLSearchParams(window.location.search).get("tab");
  return tab === "methods" || tab === "passports" ? tab : "board";
}

/* «ОТК» (владелец 27.11.2026, план ОТК v2): одна доска изделий — «Проекты в ОТК», «Брак и доработка», «Принято».
   Изделие по номерам открывает карточку с чек-листом из ЭТК; КБ «партией» — прежнее окно коробки (годных / брак числом).
   Права: проверку и решение по изделию ведёт правка «ОТК» (`quality`), решение по браку — правка «Ресурсного
   планирования» (`production`); уровни с полным доступом проходят оба. */
export function QualityPage({ principal }: { principal: Principal }) {
  const canEdit = canAct(principal, "production");
  const canQuality = canAct(principal, "quality");
  const [board, setBoard] = useState<QcBoard | null>(null);
  const [instruments, setInstruments] = useState<ProductionInstrument[]>([]);
  const [instrumentsError, setInstrumentsError] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState("");
  // `?section=quality&item=<изделие>` — карточка изделия сразу (возврат со стенда ВАЦ, ссылка из других экранов).
  const [openItem, setOpenItem] = useState(() => {
    const params = new URLSearchParams(window.location.search);
    return params.get("task") ? "" : params.get("item") ?? "";
  });
  const [batch, setBatch] = useState<QcBoardGroup | null>(null);
  // Карточка задания (владелец 01.12): `?section=quality&task=<задание>&item=<изделие>` открывает её сразу.
  const [openTask, setOpenTask] = useState<{ taskId: string; serialId: string } | null>(() => {
    const params = new URLSearchParams(window.location.search);
    const task = params.get("task");
    return task ? { taskId: task, serialId: params.get("item") ?? "" } : null;
  });
  /** Изделие (владелец 08.12, макет окна проверки) — окно изделия с переходом по изделиям задания; без изделия — карточка задания. */
  function openSerialOrTask(taskId: string, serialId?: string) {
    setNotice("");   // итог прошлой коробки относится к ней, не к следующему делу
    if (serialId) { setItemTask(taskId); setOpenItem(serialId); } else setOpenTask({ taskId, serialId: "" });
  }
  // Задание открытого изделия: после решения в окне изделия таблица изделий карточки проекта перезапрашивается.
  const [itemTask, setItemTask] = useState("");
  const [deciding, setDeciding] = useState<{ group: QcBoardGroup; item?: QcBoardItem } | null>(null);
  const [drafts, setDrafts] = useState<Record<string, QcDraft>>({});
  const [initialShowVswr] = useState(urlShowVswr);
  // Карточка проекта (владелец 07.12.2026): `?project=<код>` открывает её сразу; скан — с выделенным изделием.
  // `snapshot` — проект вне списка доски (задание КСВН, ещё не сданное в ОТК): карточка собрана на экране доски.
  const [openProject, setOpenProject] = useState<{ code: string; serial: string; task?: string; snapshot?: QcProject; box?: SoughtBox; asked?: string; run?: number } | null>(() => {
    const code = new URLSearchParams(window.location.search).get("project");
    return code === null ? null : { code: normalizeProjectNumber(code), serial: "", asked: code.trim() };
  });
  // Каждый переход в окно проекта — новый: оно снова выбирает названное изделие, даже если это то же, что в прошлый раз.
  const projectRun = useRef(0);
  // Задание, в карточке которого что-то изменили: его КБ в карточке проекта перечитывается, остальные — только по своим данным.
  const [touched, setTouched] = useState<{ taskId: string; n: number } | null>(null);
  const [flow, setFlow] = useState(false);
  // «Доска · Методики» (владелец 02.12.2026: «где посмотреть наши 2 методики» — «внутри ОТК»).
  const [tab, setTab] = useState<QualityTab>(urlTab);

  function pickTab(next: QualityTab) {
    setTab(next);
    const url = new URL(window.location.href);
    if (next !== "board") url.searchParams.set("tab", next);
    else { url.searchParams.delete("tab"); url.searchParams.delete("doc"); }
    window.history.replaceState(window.history.state, "", url);
  }

  async function reload() {
    setError("");
    try {
      const [boardResult, instrumentResult] = await Promise.all([
        qualityApi.board(),
        canQuality ? productionApi.instruments().then((result) => { setInstrumentsError(false); return result; })
          .catch(() => { setInstrumentsError(true); return { instruments: [] as ProductionInstrument[] }; })
          : Promise.resolve({ instruments: [] as ProductionInstrument[] }),
      ]);
      setBoard(boardResult);
      setInstruments(instrumentResult.instruments);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Не удалось загрузить доску ОТК");
    } finally {
      setLoaded(true);
    }
  }

  useEffect(() => { if (canQuality || canEdit) void reload(); else setLoaded(true); }, []);

  async function mutate(key: string, operation: () => Promise<unknown>) {
    if (busy) return false;
    setBusy(key);
    setError("");
    setNotice("");
    try {
      const result = await operation();
      if (result && typeof result === "object" && "warnings" in result && Array.isArray(result.warnings) && result.warnings.length) {
        setNotice(result.warnings.join(" "));
      }
      await reload();
      return true;
    } catch (reason) {
      // Изделие или коробку успели изменить (другой контролёр, мастер) — показываем свежее, чтобы следующий клик прошёл.
      if (reason instanceof ApiError && reason.status === 409) await reload();
      setError(reason instanceof Error ? reason.message : "Действие ОТК не выполнено");
      return false;
    } finally {
      setBusy("");
    }
  }

  async function decide(disposition: QcDisposition, act: string) {
    if (!deciding) return;
    const { group, item } = deciding;
    const done = await mutate(`decide:${group.key}:${item?.serial_id ?? ""}`, () => {
      if (item) return qualityApi.dispose(item.serial_id, item.review_version, disposition, act);
      if (group.defect) return productionApi.decideDefect(group.defect.id, group.defect.version, disposition, act);
      return productionApi.decideQcRejection(group.rejection!.id, disposition, act);
    });
    if (done) {
      setDeciding(null);
      // Строка ушла из «Брак — решение» — итог говорим словами (обход 21.12 Q5); предупреждения сервера — следом.
      const number = item?.defect_number ?? group.defect?.number ?? group.rejection?.defect_number ?? "";
      setNotice((warnings) => [`Решение по ${number || "браку"} записано: ${disposition}`, warnings].filter(Boolean).join(". "));
    }
  }

  const batchBox = batch?.box;
  const boxDraft = (boxId: string) => drafts[boxId] ?? emptyDraft();
  const patchDraft = (boxId: string) => (patch: Partial<QcDraft>) =>
    setDrafts((current) => ({ ...current, [boxId]: { ...(current[boxId] ?? emptyDraft()), ...patch } }));
  /** Коробка решена: черновик больше не нужен, итог — зелёной строкой (с предупреждениями сервера, если были). */
  const boxDone = (boxId: string) => (message: string) => {
    setDrafts((current) => { const rest = { ...current }; delete rest[boxId]; return rest; });
    setNotice((warnings) => [message, warnings].filter(Boolean).join(". "));
  };
  const projectData = openProject ? board?.projects?.find((entry) => entry.key === openProject.code) ?? openProject.snapshot ?? null : null;
  const deadlineOf = (code: string) => board?.projects?.find((entry) => entry.key === normalizeProjectNumber(code))?.deadline ?? null;
  /** Проект из шапки окна изделия: его окно с этим же изделием. */
  const toProject = (code: string, taskId: string, serialId: string) => {
    setNotice(""); setOpenItem(""); setOpenTask(null); setOpenProject({ code: normalizeProjectNumber(code), serial: serialId, task: taskId, asked: code, run: (projectRun.current += 1) });
  };
  const windowOpen = Boolean(openItem || openTask || batch || deciding || projectData);
  return <section className="page quality-page">
    <header className="page-head qc-head"><h1>ОТК</h1>
      <div className="seg-tabs" role="tablist" aria-label="Вид ОТК">
        <button type="button" role="tab" aria-selected={tab === "board"} className={tab === "board" ? "on" : undefined} onClick={() => pickTab("board")}>Доска</button>
        <button type="button" role="tab" aria-selected={tab === "methods"} className={tab === "methods" ? "on" : undefined} onClick={() => pickTab("methods")}>Методики</button>
        <button type="button" role="tab" aria-selected={tab === "passports"} className={tab === "passports" ? "on" : undefined} onClick={() => pickTab("passports")}>Паспорта</button>
      </div>
      {tab === "board" && board && board.expired_instruments > 0 && <a className="qcb-si-alert" href="/?section=references&tab=ob_measuring&quick=unverified">
        СИ не действуют: <b className="tabular">{board.expired_instruments}</b> — открыть реестр</a>}
    </header>
    {tab === "methods" && <QualityMethods />}
    {tab === "passports" && <ProductionPassports />}
    {tab === "board" && <>
    {error && !windowOpen && <div className="error-banner" role="alert">{error}</div>}
    {notice && <div className="success-banner" role="status">{notice}</div>}
    {!loaded && <div className="empty">Загрузка…</div>}
    {loaded && !canQuality && !canEdit && <div className="empty">ОТК открыт вам только на просмотр.</div>}
    {/* Ссылка на проект, которого на доске нет (обход 26.12): молчащая доска читалась как «ссылка не сработала». */}
    {board?.projects && openProject && !projectData && <p className="qcb-absent" role="status"><span><NothingInQc project={openProject.asked ?? openProject.code} /></span>
      <button type="button" className="secondary small" aria-label="Убрать сообщение" onClick={() => setOpenProject(null)}>×</button></p>}
    {loaded && board && <QcBoardView board={board} canQuality={canQuality} canDecide={canEdit} canHandIn={canAct(principal, "myops")} onChanged={reload}
      initialShowVswr={initialShowVswr}
      flow={flow} onFlow={canQuality ? setFlow : undefined} itemOpen={Boolean(openItem || openTask)}
      onOpenTask={openSerialOrTask}
      onOpenProject={(project, serial, task, box) => setOpenProject({ code: project.key, serial: serial ?? "", task, box, snapshot: project, run: (projectRun.current += 1) })}
      onDecide={(group, item) => setDeciding({ group, item })} />}
    {/* Карточка задания, коробка, изделие или решение по браку, открытые из окна проекта, встают НА ЕГО МЕСТО (стандарт окон
        09.12.2026 §3): окно проекта спрятано, не закрыто — после них оно снова здесь, с тем же выбором и свежими данными. */}
    {board && projectData && <QcProjectWindow project={projectData} board={board} canQuality={canQuality} highlight={openProject?.serial ?? ""}
      hidden={Boolean(openTask || openItem || batch || deciding)}
      highlightTask={openProject?.task ?? ""} highlightRun={openProject?.run} highlightBox={openProject?.box} refreshed={touched} notice={notice} instruments={instruments} instrumentsError={instrumentsError}
      close={() => setOpenProject(null)} onOpenTask={openSerialOrTask} onOpenBatch={(group) => { setNotice(""); setBatch(group); }} onChanged={reload}
      onPick={() => { setNotice(""); setError(""); }}
      boxPane={(group) => group.box && <QcWindow key={group.box.id} embedded box={group.box} task={group.task} instruments={instruments} busy={Boolean(busy)}
        error={error} mutate={mutate} draft={boxDraft(group.box.id)} setDraft={patchDraft(group.box.id)} close={() => undefined} done={boxDone(group.box.id)} />} />}
    {openTask && <QcTaskWindow key={`${openTask.taskId}:${openTask.serialId}`} taskId={openTask.taskId} initialSerial={openTask.serialId}
      canQuality={canQuality} canDecide={canEdit} instruments={instruments} instrumentsError={instrumentsError}
      deadlineOf={deadlineOf} onOpenProject={toProject}
      batches={(board?.groups ?? []).filter((group) => group.kind === "batch" && group.task?.id === openTask.taskId)}
      close={() => setOpenTask(null)}
      onChanged={() => { setTouched((last) => ({ taskId: openTask.taskId, n: (last?.n ?? 0) + 1 })); return reload(); }} onOpenBatch={(group) => { setOpenTask(null); setBatch(group); }} />}
    {openItem && <QcItemWindow serialId={openItem} canQuality={canQuality} instruments={instruments} instrumentsError={instrumentsError} flow={flow} deadlineOf={deadlineOf} onOpenProject={toProject}
      close={() => setOpenItem("")}
      onChanged={() => { if (itemTask) setTouched((last) => ({ taskId: itemTask, n: (last?.n ?? 0) + 1 })); return reload(); }} />}
    {batchBox && canQuality && <QcWindow box={batchBox} task={batch.task} instruments={instruments} busy={Boolean(busy)} error={error} mutate={mutate}
      draft={boxDraft(batchBox.id)} setDraft={patchDraft(batchBox.id)}
      close={() => { if (!busy) setBatch(null); }}
      done={(message) => { setBatch(null); boxDone(batchBox.id)(message); }} />}
    {deciding && <QcDecisionWindow group={deciding.group} item={deciding.item} busy={Boolean(busy)} error={error}
      close={() => { if (!busy) setDeciding(null); }} submit={decide} />}
    </>}
  </section>;
}

const lastInstrumentsKey = "erp-quality-last-instruments";

function savedInstruments(): string[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(lastInstrumentsKey) ?? "[]");
    return Array.isArray(value) ? value.filter((id): id is string => typeof id === "string") : [];
  } catch { return []; }
}

function QcInstrumentPicker({ instruments, selected, onChange, disabled, boxNumber }: {
  instruments: ProductionInstrument[];
  selected: string[];
  onChange: (ids: string[]) => void;
  disabled: boolean;
  boxNumber: string | null;
}) {
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const popup = useRef<HTMLDivElement>(null);
  const [place, setPlace] = useState<{ left: number; top?: number; bottom?: number } | null>(null);
  const [query, setQuery] = useState("");
  const picked = instruments.filter((item) => selected.includes(item.id));
  const title = (item: ProductionInstrument) => `${item.inventory_number} ${item.name} · поверка до ${formatRecordedDay(item.verification_due) || "—"}`;
  const close = () => { setPlace(null); trigger.current?.focus(); };
  useEffect(() => {
    if (!place) return;
    popup.current?.querySelector<HTMLInputElement>("input")?.focus();
    const outside = (event: Event) => {
      if (event.target instanceof Node && !popup.current?.contains(event.target) && !trigger.current?.contains(event.target)) setPlace(null);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.preventDefault(); event.stopPropagation(); close();
    };
    const moved = (event: Event) => {
      if (event.target instanceof Node && popup.current?.contains(event.target)) return;
      setPlace(null);
    };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("focusin", outside);
    document.addEventListener("keydown", escape, true);
    window.addEventListener("resize", moved);
    window.addEventListener("scroll", moved, true);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("focusin", outside);
      document.removeEventListener("keydown", escape, true);
      window.removeEventListener("resize", moved);
      window.removeEventListener("scroll", moved, true);
    };
  }, [place]);
  const toggle = (item: ProductionInstrument) => onChange(selected.includes(item.id) ? selected.filter((key) => key !== item.id) : [...selected, item.id]);
  const shown = instruments.filter((item) => `${item.inventory_number} ${item.name}`.toLocaleLowerCase("ru").includes(query.trim().toLocaleLowerCase("ru")));
  return <div className="qc-instruments" role="group" aria-label={`Средства измерения ${boxNumber}`}>
    {picked.length > 0 ? <div className={`qc-selected${picked.length > 2 ? " qc-selected-many" : ""}`}>
      {picked.map((item) => <button key={item.id} type="button" className="secondary small qc-instrument" disabled={disabled}
        title={title(item)} aria-label={`Убрать ${item.inventory_number} ${item.name}`} onClick={() => { toggle(item); trigger.current?.focus(); }}>
        <span>{item.inventory_number} {item.name.split(/[·,;\n]| [—–] /)[0].trim()}</span><span aria-hidden="true">×</span>
      </button>)}
    </div> : <span className="muted qc-unselected">не выбраны</span>}
    <button ref={trigger} type="button" className="secondary small qc-instrument-add" disabled={disabled} aria-haspopup="dialog"
      aria-expanded={Boolean(place)} aria-controls={place ? id : undefined} onClick={() => {
        if (place) { close(); return; }
        const rect = trigger.current!.getBoundingClientRect();
        setQuery("");
        setPlace({ left: Math.max(8, Math.min(rect.left, window.innerWidth - 328)),
          ...(window.innerHeight - rect.bottom >= Math.min(360, window.innerHeight / 2)
            ? { top: rect.bottom + 4 } : { bottom: window.innerHeight - rect.top + 4 }) });
      }}>+ СИ</button>
    {place && createPortal(<div ref={popup} id={id} role="dialog" aria-label={`Выбрать СИ · ${boxNumber}`} className="qc-instrument-popup" style={place}>
      <div className="qc-instrument-popup-head"><strong>Средства измерения</strong><button type="button" className="secondary small" aria-label="Закрыть выбор СИ" onClick={close}>×</button></div>
      {instruments.length > 8 && <input type="search" name="instrument-search" autoComplete="off" aria-label="Найти СИ" placeholder="Инв. № или наименование…" value={query} onChange={(event) => setQuery(event.target.value)} />}
      <div className="qc-instrument-options">
        {shown.map((item) => <label key={item.id} title={title(item)}>
          <input type="checkbox" checked={selected.includes(item.id)} disabled={disabled} onChange={() => toggle(item)} />
          <span>{item.inventory_number} {item.name}</span>
        </label>)}
        {!shown.length && <span className="muted">{instruments.length ? "СИ не найдены" : "Нет действующих СИ"}</span>}
      </div>
    </div>, document.body)}
  </div>;
}

const CHECK_FALLBACK: Record<QcCheck["kind"], string> = {
  visual: "Типовые дефекты разделов СТО",
  dimensions: "Размеры по КД и ЭТК",
  vswr: "КСВН по норме ЭТК",
  continuity: "Цепи и подключение экрана",
};
const OTHER_REASON = "other";

/** Операция ЭТК в строке проверки: «1. CUT_WIRE+1crimp | Автомат резка + опрессовка» → «1. Автомат резка + опрессовка»
 *  (код операции — в подсказке строки, правило экранов: русское название вместо кода). */
export function operationName(operation: string): string {
  const [head, ...rest] = operation.split(" | ");
  if (!rest.length) return operation;
  const number = /^\s*(\d+\.)/.exec(head)?.[1];
  return `${number ? `${number} ` : ""}${rest.join(" | ")}`;
}
const qty = (text: string) => (text.trim() === "" ? NaN : Number(text));
/** Строка типового дефекта в выборе причины брака: «4.1.1 Длина провода / коаксиала вне допуска · критический». */
const reasonLabel = (row: { code: string; defect: string; class: string }) => `${row.code} ${row.defect} · ${row.class.toLocaleLowerCase("ru")}`;

/** Строка «КСВН» окна ОТК: «померено 12 из 20 · брак 1 · макс. КСВН 1,18 при норме ≤ 1,35». */
export function qcVswrText(vswr: NonNullable<QcPlan["vswr"]>): string {
  if (vswr.mode === "none") return "контроль КСВН по ЭТК не проводится";
  const peak = vswr.max_vswr != null ? ` · макс. КСВН ${formatNumber(vswr.max_vswr, { digits: 2 })}` : "";
  const norm = vswr.norm_vswr_max != null ? ` при норме ≤ ${formatNumber(vswr.norm_vswr_max, { digits: 2 })}` : vswr.norm_status === "ok" ? "" : " · норма не определена";
  return `померено ${vswr.measured} из ${vswr.total}${vswr.failed ? ` · брак ${vswr.failed}` : ""}${peak}${peak ? norm : ""}`;
}

/** Ошибки решения ОТК; пусто — можно «Принять». Годные не подставляются (владелец 19.11): контролёр сам вводит число
 *  годных; «Брак» стоит нулём (макет 02 обхода 09.12.2026) — ноль вводить не нужно. */
export function qcProblems(available: number, draft: { accepted: string; rejected: string; character: string; description: string }): string[] {
  const accepted = qty(draft.accepted), rejected = qty(draft.rejected);
  if (draft.accepted.trim() === "") return ["Введите число годных"];
  if (!Number.isInteger(accepted) || !Number.isInteger(rejected) || accepted < 0 || rejected < 0) return ["Годные и брак — целые числа"];
  const problems: string[] = [];
  if (accepted + rejected !== available) problems.push(`Годные и брак вместе — ${available} шт, сейчас ${accepted + rejected}`);
  if (rejected > 0 && !draft.character.trim()) problems.push("Выберите причину брака");
  if (rejected > 0 && !draft.description.trim()) problems.push("Опишите брак");
  return problems;
}

type QcDraft = { accepted: string; rejected: string; reason: string; character: string; description: string; instrumentIds: string[] | null };

const emptyDraft = (): QcDraft => ({ accepted: "", rejected: "0", reason: "", character: "", description: "", instrumentIds: null });

/** Строка итога после решения по коробке — в окне проекта и на доске: «Коробка … принята: 50 шт»; годных нет —
 *  «забракована: 1 шт, Б-000002-7». Номер брака называет ответ сервера. */
export function boxAcceptedText(box: Pick<ProductionBox, "code" | "number">, accepted: number, rejected: number, defect = ""): string {
  const number = rejected > 0 && defect ? `, ${defect}` : "";
  if (!accepted && rejected > 0) return `Коробка ${boxTitle(box)} забракована: ${rejected} шт${number}`;
  return `Коробка ${boxTitle(box)} принята: ${accepted} шт${rejected > 0 ? `, брак ${rejected} шт${number}` : ""}`;
}
/** Брак, по которому коробка вернулась с доработки (ключ доски `rework_defects`; старый сервер шлёт только номера). */
type ReworkDefect = { number: string; character: string; description: string };

export function QcWindow({ box, task, instruments, busy, error, mutate, draft, setDraft, close, done, embedded = false }: {
  box: NonNullable<QcBoardGroup["box"]>;
  task: Pick<ProductionTask, "project" | "name"> | null | undefined;
  instruments: ProductionInstrument[];
  busy: boolean;
  error: string;
  mutate: Mutate;
  draft: QcDraft;
  setDraft: (patch: Partial<QcDraft>) => void;
  close: () => void;
  /** Принято или возвращено: строка итога для окна проекта и доски. */
  done: (message: string) => void;
  /** Правая часть рабочего места ОТК (окно проекта): без своего окна, «×» и «Отмена» — выбор другой строки и есть отмена. */
  embedded?: boolean;
}) {
  const canPrint = useCanPrint();
  const acceptedInput = useRef<HTMLInputElement>(null);
  // Курсор — в «Годных»: окно открыли ради этого числа. На планшете не ставим, чтобы клавиатура не закрыла окно.
  useEffect(() => {
    if (typeof window.matchMedia === "function" && window.matchMedia("(pointer: coarse)").matches) return;
    acceptedInput.current?.focus();
  }, []);
  const [plan, setPlan] = useState<QcPlan | null>(null);
  const [planError, setPlanError] = useState("");
  const [returning, setReturning] = useState(false);
  const [returnReason, setReturnReason] = useState("");
  const [printError, setPrintError] = useState("");
  const [queue, setQueue] = useState<PassportQueue | null>(null);
  const active = instruments.filter((item) => item.kind === "Средство измерений" && item.status === "Действует");
  const validIds = (ids: string[]) => [...new Set(ids)].filter((id) => active.some((item) => item.id === id));
  const available = Number(box.available);

  useEffect(() => {
    if (!canPrint) return;
    let alive = true;
    qualityApi.passportQueue().then((loaded) => { if (alive) setQueue(loaded); }).catch(() => undefined);
    return () => { alive = false; };
  }, [canPrint, box.task_id]);

  useEffect(() => {
    let alive = true;
    setPlan(null); setPlanError("");
    productionApi.qcPlan(box.task_id).then((loaded) => {
      if (!alive) return;
      setPlan(loaded);
      // СИ — из плана (ЭТК, СТО, ВАЦ замеров); план ничего не нашёл — прошлый выбор контролёра.
      if (draft.instrumentIds === null) {
        const planned = validIds(loaded.instruments.map((item) => item.id));
        setDraft({ instrumentIds: planned.length ? planned : validIds(savedInstruments()) });
      }
      if (draft.reason === "vswr") {
        const row = loaded.defects.find((item) => item.code === vswrDefectCode(loaded.defects));
        setDraft(row ? { reason: row.code, character: `${row.code} ${row.defect}` } : { reason: OTHER_REASON, character: "КСВН выше нормы" });
      }
    }).catch((reason) => {
      if (!alive) return;
      setPlanError(reason instanceof Error ? reason.message : "Проверки по ЭТК не загружены");
      if (draft.instrumentIds === null) setDraft({ instrumentIds: validIds(savedInstruments()) });
      if (draft.reason === "vswr") setDraft({ reason: OTHER_REASON, character: "КСВН выше нормы" });
    });
    return () => { alive = false; };
  }, [box.task_id]);

  const selected = draft.instrumentIds ?? [];
  const problems = qcProblems(available, draft);
  const rejected = qty(draft.rejected);
  const accepted = qty(draft.accepted);

  /** Причина — только «характер»; описание брака пишет контролёр сам (обход 21.12 Q6): критерий СТО — подсказкой под полем. */
  function pickReason(code: string) {
    const row = plan?.defects.find((item) => item.code === code);
    setDraft({ reason: code, character: row ? `${row.code} ${row.defect}` : "" });
  }

  async function accept() {
    if (busy || problems.length) return;
    const ids = validIds(selected);
    let defect = "";
    const success = await mutate(`qc:${box.id}`, async () => {
      const result = await productionApi.inspectBox(box.id, {
      version: box.version, accepted, rejected,
      defect_character: rejected > 0 ? draft.character.trim() : "", defect_description: rejected > 0 ? draft.description.trim() : "", instrument_ids: ids,
      });
      defect = result.defect_number ?? "";
      return result;
    });
    if (success) {
      try { localStorage.setItem(lastInstrumentsKey, JSON.stringify(ids)); } catch { /* Selection remains usable without storage. */ }
      done(boxAcceptedText(box, accepted, rejected, defect));
    }
  }
  // Коробка после доработки брака коробки (шаг T2): «вернуть» её нельзя — сдачу отменяют, изделия снова «На доработке».
  const reworkOf = box.rework_of ?? [];
  const reworkDefects = (box as { rework_defects?: ReworkDefect[] }).rework_defects ?? reworkOf.map((number) => ({ number, character: "", description: "" }));
  const returnWord = reworkOf.length ? "Отменить сдачу после доработки" : "Вернуть монтажнику";
  async function sendBack() {
    const reason = returnReason.trim();
    if (!reason) return;
    if (reworkOf.length) {
      if (await mutate(`qc-cancel:${box.id}`, () => qualityApi.cancelReworkBox(box.id, box.version, reason))) {
        done(`Сдача после доработки отменена: коробка ${boxTitle(box)}, изделия снова «На доработке»`);
      }
      return;
    }
    if (await mutate(`qc-return:${box.id}`, () => productionApi.returnBox(box.id, box.version, reason))) done(`Коробка ${boxTitle(box)} возвращена монтажнику`);
  }
  async function passport(position: number) {
    setPrintError("");
    try { printCoaxPassport(await productionApi.vswrPassport(box.task_id, position)); }
    catch (reason) { setPrintError(reason instanceof Error ? reason.message : "Паспорт не получен"); }
  }

  const sub = [`№ ${box.number}`, task?.project, box.item, task?.name,
    plan?.etk.revision != null ? `ЭТК ${plan.etk.item_index}, ред. ${plan.etk.revision}` : ""].filter(Boolean).join(" · ");
  const checks = plan?.checks ?? [];
  const points = checks.reduce((sum, check) => sum + Math.max(check.items.length, 1), 0);
  const sections = [...new Set((plan?.defects ?? []).map((row) => row.section))];
  // Паспорт — кому его выдаёт сервер (`passport_available`): годного замера мало, изделие должно быть принято ОТК.
  const passed = plan?.vswr?.units.filter((unit) => unit.verdict === "pass" && !unit.vswr_gap && unit.passport_available) ?? [];
  const touched = draft.accepted !== "" || draft.rejected !== "0";
  const reasonRow = plan?.defects.find((row) => row.code === draft.reason);
  const reasonText = reasonRow ? reasonLabel(reasonRow) : draft.reason === OTHER_REASON ? "Другая причина…" : "";
  // Числа сошлись — кнопка называет их, даже пока не хватает причины или описания брака (обход 21.12).
  const counted = draft.accepted.trim() !== "" && Number.isInteger(accepted) && Number.isInteger(rejected) && accepted >= 0 && rejected >= 0
    && accepted + rejected === available;
  const unassigned = Number.isInteger(accepted + rejected) && accepted + rejected !== available ? available - accepted - rejected : 0;

  // Макет 02 обхода 09.12.2026: решение сверху, СИ под ним, текст ЭТК ниже и свёрнут по видам проверки; нижняя строка
  // действий закреплена — на 1024 кнопку видно без прокрутки. Отказ сервера — красной строкой над нижней строкой.
  const form = <form className={`panel qcw${embedded ? " qcw-embedded" : ""}`} aria-label={embedded ? `Коробка ${boxTitle(box)}` : undefined} onSubmit={(event) => { event.preventDefault(); void (returning ? sendBack() : accept()); }}>
      <header className="qcw-head">
        {embedded ? <h3>Коробка {boxTitle(box)}</h3> : <h2>Коробка {boxTitle(box)}</h2>}
        <span className="qcw-sub" title={sub}>{sub}</span>
        {!embedded && <button type="button" className="secondary qcw-x" aria-label="Закрыть" disabled={busy} onClick={close}>×</button>}
      </header>
      {reworkDefects.length > 0 && <div className="qcw-back" role="note"><b>После доработки</b>
        {reworkDefects.map((defect) => <span key={defect.number}><b className="tabular">{defect.number}</b>{defect.character && ` ${defect.character}`}{defect.description && ` — ${defect.description}`}</span>)}</div>}
      {returning ? <div className="qcw-body">
        <label className="qcw-return">{reworkOf.length ? "Почему сдача отменяется" : "Причина возврата монтажнику"}<textarea name="reason" aria-label={`Причина возврата ${box.number}`} disabled={busy} value={returnReason} onChange={(event) => setReturnReason(event.target.value)} /></label>
      </div> : <div className="qcw-body">
        <div className="qcw-decide" role="group" aria-label="Решение ОТК">
          <div className="qcw-field"><span>В коробке, шт</span><b className="qcw-total tabular">{available}</b></div>
          <label className="qcw-field">Годных, шт<input ref={acceptedInput} name="accepted" type="number" min="0" max={available} step="1" inputMode="numeric" aria-label={`Годные ОТК ${box.number}`}
            disabled={busy} value={draft.accepted} onChange={(event) => setDraft({ accepted: event.target.value })} /></label>
          <label className="qcw-field">Брак, шт<input name="rejected" type="number" min="0" max={available} step="1" inputMode="numeric" aria-label={`Брак ОТК ${box.number}`}
            disabled={busy} value={draft.rejected} onChange={(event) => setDraft({ rejected: event.target.value })} /></label>
          <span className="qcw-left muted" role="status">{unassigned ? `не распределено ${unassigned} шт` : ""}</span>
        </div>
        {rejected > 0 && <div className="qc-decision qcw-reject">
          <label className="qc-reason">Причина брака ({defectStandards(plan?.defects ?? [], plan?.sto.designation ?? "СТО ФРАК-001-2026")})
            {/* Выбранная причина видна целиком (до двух строк) — список тот же, нативный, поверх подписи (обход 10.12.2026). */}
            <span className="qc-reason-pick">
              <span className={`qc-reason-shown${reasonText ? "" : " empty-choice"}`} aria-hidden="true">{reasonText || "— выберите типовой дефект —"}</span>
              <select name="reason" disabled={busy} value={draft.reason} onChange={(event) => pickReason(event.target.value)}>
                <option value="">— выберите типовой дефект —</option>
                {sections.map((section) => <optgroup key={section} label={sectionLabel(plan!.defects, section, plan?.sto.designation ?? "СТО ФРАК-001-2026")}>
                  {plan!.defects.filter((row) => row.section === section).map((row) => <option key={row.code} value={row.code}>{reasonLabel(row)}</option>)}
                </optgroup>)}
                <option value={OTHER_REASON}>Другая причина…</option>
              </select>
            </span>
          </label>
          {draft.reason === OTHER_REASON && <label className="qc-reason">Характер брака<input name="character" autoComplete="off" disabled={busy} value={draft.character} onChange={(event) => setDraft({ character: event.target.value })} /></label>}
          <label className="qc-description">Описание брака<textarea name="description" disabled={busy} value={draft.description} placeholder="где и что именно"
            aria-describedby={reasonRow?.criterion ? `qc-criterion-${box.id}` : undefined} onChange={(event) => setDraft({ description: event.target.value })} /></label>
          {reasonRow?.criterion && <small id={`qc-criterion-${box.id}`} className="muted qc-criterion">Критерий СТО: {reasonRow.criterion}</small>}
        </div>}
        <div className="qcw-tools">
          <span className="qcw-label">Чем проверяли</span>
          <QcInstrumentPicker instruments={active} selected={selected} disabled={busy} boxNumber={box.number} onChange={(instrumentIds) => setDraft({ instrumentIds })} />
        </div>
        {plan?.missing_instruments.length ? <p className="warning-inline qcw-missing">Нет действующего СИ в реестре: {plan.missing_instruments.map((item) => `${item.tool.toLocaleLowerCase("ru")} (${item.purpose.toLocaleLowerCase("ru")})`).join(", ")}.</p> : null}
        {plan?.vswr && <div className="qc-vswr-status">
          <span><b>Замеры КСВН по заданию:</b> <span className={plan.vswr.failed ? "tone-danger" : plan.vswr.measured >= plan.vswr.total ? "tone-ok" : "tone-warn"}>{qcVswrText(plan.vswr)}</span></span>
          {canPrint && passed.length > 0 && <span className="qc-passports" aria-label="Паспорта годных изделий">Паспорта:
            {passed.slice(0, 12).map((unit) => <button key={unit.position} type="button" className="link-button" title={`Паспорт ${unit.factory_number || `изделия № ${unit.position}`}`}
              onClick={() => void passport(unit.position)}>{unit.factory_number || `№ ${unit.position}`}</button>)}
            {passed.length > 12 && <span className="muted">ещё {passed.length - 12}</span>}
          </span>}
          {canPrint && queue && queue.waiting > 0 && <small className={queue.online ? "muted" : "tone-warn"} role="status">
            {queue.online ? `Паспорта в очереди печати: ${queue.waiting}` : `Паспорт в очереди печати — принтер не на связи (${queue.waiting})`}</small>}
          {printError && <small className="danger-text" role="alert">{printError}</small>}
        </div>}
        <h3 className="qcw-etk">Что проверить по ЭТК{checks.length > 0 && <span className="muted"> · {checks.length} {plural(checks.length, ["вид", "вида", "видов"])} · {points} {plural(points, ["пункт", "пункта", "пунктов"])}</span>}</h3>
        {planError && <p className="warning-inline" role="status">{planError} — проверьте по ЭТК задания.</p>}
        {!plan && !planError && <div className="empty">Загрузка проверок по ЭТК…</div>}
        {plan && !checks.length && <div className="empty">В ЭТК задания нет операций с контролем — проверьте по КД.</div>}
        {checks.map((check) => {
          const items = check.items.length ? check.items : [{ operation: "", text: CHECK_FALLBACK[check.kind], tolerance: "" }];
          return <details key={check.kind} className="qcw-sec">
            <summary><b>{check.title}</b>
              <span className="muted"> · {items.length} {plural(items.length, ["пункт", "пункта", "пунктов"])}{check.tools.length ? ` · ${check.tools.join(", ")}` : ""}{check.required === false ? " · не требуется" : ""}</span></summary>
            <p className="qcw-method muted">Методика: {check.method || "—"}</p>
            <table className="qcw-points" aria-label={`Проверки ОТК по ЭТК: ${check.title}`}>
              <thead><tr><th scope="col">Операция ЭТК</th><th scope="col">Что проверить</th><th scope="col">Допуск</th></tr></thead>
              <tbody>{items.map((item, index) => <tr key={index}>
                <td title={item.operation || undefined}>{operationName(item.operation) || <span className="muted">—</span>}</td>
                <td>{item.text}</td>
                <td className="num">{item.tolerance || <span className="muted">—</span>}</td>
              </tr>)}</tbody>
            </table>
          </details>;
        })}
      </div>}
      {error && <div className="error-banner qcw-error" role="alert">{error}</div>}
      <footer className="qcw-foot">
        {returning
          ? <button type="button" className="secondary" disabled={busy} onClick={() => setReturning(false)}>Назад к проверке</button>
          : box.status === "Закрыта оператором" && <button type="button" className="secondary" disabled={busy} onClick={() => setReturning(true)}>{returnWord}…</button>}
        <span className="sp" />
        {!returning && problems.length > 0 && <small className={touched ? "danger-text qcw-why" : "muted qcw-why"} role="status">{problems.join(". ")}</small>}
        {!returning && !embedded && <button type="button" className="secondary" disabled={busy} onClick={close}>Отмена</button>}
        {returning
          ? <button type="submit" className="primary" disabled={busy || !returnReason.trim()}>{busy ? "Сохраняю…" : returnWord}</button>
          : <button type="submit" className="primary" disabled={busy || problems.length > 0}>
            {busy ? "Сохраняю…" : counted ? `Принять ${accepted} шт${rejected ? ` · брак ${rejected}` : ""}` : "Принять … шт"}</button>}
      </footer>
    </form>;
  return embedded ? form : <PageWindow label={`Коробка ${boxTitle(box)}`} size="l" close={close}>{form}</PageWindow>;
}
