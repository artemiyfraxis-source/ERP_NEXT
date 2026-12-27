import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode } from "react";
import type { ProductionInstrument } from "./api";
import { boxMatches } from "./BoxLabel";
import { formatDayMonth, formatMoment, formatNumber } from "./format";
import { PageWindow } from "./PageWindow";
import { projectLabel, WITHOUT_QC } from "./QcBoard";
import { QcBatchAcceptWindow } from "./QcBatchAcceptWindow";
import { QcBatchFilesWindow, etkHref, vswrFilesRefusal } from "./QcBatchFilesWindow";
import { QcItemPanel } from "./QcItemWindow";
import { fullControlText } from "./QcRework";
import { qualityApi, type QcBatchAcceptCard, type QcBatchInspection, type QcBoard, type QcBoardGroup, type QcProject, type QcProjectKb, type QcRejectionRow, type QcTaskCard } from "./qualityApi";
import { scanText } from "./vnaScan";

type SerialRow = QcTaskCard["items"][number];

const STATE_TAG: Record<string, { cls: string; label: string }> = {
  waiting: { cls: "wait", label: "ждёт ОТК" },
  open: { cls: "prog", label: "проверяется" },
  accepted: { cls: "ok", label: "годен" },
  rework: { cls: "rw", label: "на доработке" },
  rejected: { cls: "bad", label: "брак" },
  rejected_batch: { cls: "bad", label: "брак — приёмка коробкой" },
  scrapped: { cls: "bad", label: "списан" },
  idle: { cls: "idle", label: "не сдано в ОТК" },
};

const num = (value: number) => formatNumber(value, { digits: 2, minDigits: 2 });

/** Состояние изделия словами: «по образцу» (в подсказке — «принят по образцу FRX.831К.КБ4.2») — для изделий партии, принятых по выборке. */
function stateTag(item: SerialRow): { cls: string; label: string; title?: string } {
  if (item.accepted_by_sample && item.state === "accepted") return { cls: "ok", label: "по образцу", title: `принят по образцу${item.sample_of ? ` ${item.sample_of}` : ""}` };
  const tag = STATE_TAG[item.state] ?? STATE_TAG.idle;
  // Слова — сервера: у изделия брака коробки они говорят, где оно («Ждёт ОТК в коробке …», «Принято из доработки»).
  const name = item.state_name;
  return name ? { cls: tag.cls, label: name[0].toLocaleLowerCase("ru") + name.slice(1) } : tag;
}
/** Штука сдана после доработки и лежит в коробке: ждёт ОТК, но решает её коробка, а не изделие. */
const inReworkBox = (item: SerialRow) => item.state === "waiting" && item.in_qc === false;

/** Изделие отгруженной КБ (`without_qc`), по которому ОТК ничего не решал: ни попытки, ни коробки после доработки. Счётчики
 *  КБ считают его «без ОТК», карточка задания об отгрузке не знает и называет его «ждёт ОТК» или «не сдано». */
const shippedWithoutQc = (kb: QcProjectKb, item: SerialRow) => Boolean(kb.counts.without_qc) && !item.review_version
  && (item.state === "idle" || (item.state === "waiting" && !inReworkBox(item)));

/** Ближайшее ждущее после решения в отгруженной КБ — по позиции дальше, иначе с начала, без «без ОТК» (штука в коробке после
 *  доработки ждёт ОТК по-настоящему): карточка изделия об отгрузке не знает и повела бы к отгруженному. */
function nextToCheck(kb: QcProjectKb, rows: SerialRow[], current: SerialRow) {
  const left = rows.filter((item) => item.serial_id !== current.serial_id && WAITING.has(item.state) && !shippedWithoutQc(kb, item))
    .sort((a, b) => a.position - b.position);
  const found = left.find((item) => item.position > current.position) ?? left[0];
  return found ? { serial_id: found.serial_id, short: found.short } : null;
}

/** Номер в списке КБ: без общего «FRX.<проект>» («КБ1.5»), полный заводской номер — в подсказке и в шапке изделия. */
const listNumber = (item: SerialRow, kbName: string) => {
  const short = (item.short || "").replace(/^\./, "");
  if (short && !short.startsWith("№")) return short;
  return `${kbName} · ${item.factory_number || `№ ${item.position}`}`;
};

/** Образец выборки ОТК или КСВН — пометкой в строке, а не цветом кнопки (обход 09.12.2026); при сплошном контроле — нет. */
function isSample(item: SerialRow, control: QcTaskCard["otk_control"]): boolean {
  const sampled = control != null && control.mode !== "all" && !control.escalated;
  return sampled && (item.otk_sample === true || item.in_sample === true);
}

const rowProps = (open: () => void) => ({
  tabIndex: 0, onClick: open,
  onKeyDown: (event: KeyboardEvent<HTMLElement>) => {
    if ((event.key === "Enter" || event.key === " ") && event.target === event.currentTarget) { event.preventDefault(); open(); }
  },
});

/** Что выбрано справа: изделие КБ по изделиям, ждущая коробка или принятая коробка КБ партией. */
type Picked = { kind: "serial"; id: string } | { kind: "box"; key: string } | { kind: "history"; key: string };
const historyKey = (entry: QcBatchInspection) => `${entry.box}:${entry.inspected_at}`;
/** Ждут решения ОТК: с них открывается КБ. */
const WAITING = new Set(["waiting", "open"]);

/** «Принять партию · N из M»: N — изделия, которые сервер примет сейчас (не отсеяны заранее, замер КСВН, которого требует ЭТК,
 *  годен); почему не все — словами рядом. `closed` — в окне и отсеять нечего: каждое изделие уже отсеяно заранее. */
export function batchOffer(card: QcBatchAcceptCard): { n: number; m: number; why: string; closed: boolean } {
  const m = card.items.length;
  const blocked = card.items.filter((item) => item.blocked);
  const gaps = card.items.filter((item) => !item.blocked && item.vswr_gap).length;
  const closed = blocked.length === m;
  if (card.etk_unread) return { n: 0, m, closed, why: m ? "принять нельзя: ЭТК не прочитана" : "" };
  const n = m - blocked.length - gaps;
  // Окно не открыть — причины здесь же, словами сервера; иначе они стоят в окне у каждого изделия.
  if (closed) return { n, m, closed, why: m ? `принимать нечего: ${[...new Set(blocked.map((item) => item.blocked))].join("; ")}` : "" };
  const why = [gaps ? `${gaps} шт без годного замера КСВН — измерьте или отсейте` : "",
    blocked.length ? `${blocked.length} шт принять нельзя — отсеяны, причина в окне` : ""].filter(Boolean).join(" · ");
  return { n, m, closed, why: why && n === 0 ? `принимать нечего: ${why}` : why };
}

/** Дефекты проверенной коробки: ждущий решения — с доски, решённый — из списка браков коробок; пусто — ещё не известны. */
export function boxRejects(entry: QcBatchInspection, groups: QcBoardGroup[], rows: QcRejectionRow[]): string[] {
  const line = (number: string | null, character: string, description: string) =>
    [number, [character, description].filter(Boolean).join(" — ")].filter(Boolean).join(" · ");
  const waiting = groups.filter((group) => group.rejection && group.task?.id === entry.task_id && group.rejection.box === entry.box && group.handed_at === entry.inspected_at)
    .map((group) => line(group.rejection!.defect_number, group.rejection!.character, group.rejection!.description));
  return (waiting.length ? waiting : rows.filter((row) => (row.box_code || row.box_number) === entry.box && row.inspected_at === entry.inspected_at
    && (!row.task_id || row.task_id === entry.task_id)).map((row) => line(row.defect_number, row.defect_character, row.defect_description))).filter(Boolean);
}

export function controlText(kb: QcProjectKb): string {
  const norm = kb.vswr_mode === "unread" ? "КСВН: ЭТК не прочитана"
    : kb.vswr_mode !== "none" && kb.vswr_norm != null ? `норма КСВН ≤ ${num(kb.vswr_norm)}` : "";
  const control = kb.control || (kb.batch ? "партией" : "");
  // «КСВН каждое» читается как обрывок: говорим, у чего.
  const controlLine = control === "КСВН каждое" ? "КСВН — у каждого изделия" : control ? `Контроль: ${control}` : "";
  return [controlLine, norm].filter(Boolean).join(" · ");
}

/** КБ слева: номер, название, контроль и счётчики; выбранная — с полосой. */
function KbButton({ kb, suffix, selected, onSelect }: { kb: QcProjectKb; suffix: boolean; selected: boolean; onSelect: () => void }) {
  const counts = kb.counts;
  return <button type="button" className="qcwp-kb" aria-pressed={selected} onClick={onSelect}>
    <span className="t"><b>{kb.kb}</b>{suffix && <span className="muted tabular"> ({kb.task_number})</span>}</span>
    <span className="n" title={kb.name}>{kb.name}</span>
    {kb.escalated ? <span className="c full tone-warn">сплошной — выборка не прошла, {fullControlText(kb).replace("сплошной — ", "")}</span> : controlText(kb) && <span className="c" title={controlText(kb)}>{controlText(kb)}</span>}
    <span className="q tabular">{counts.items} шт
      {counts.idle > 0 && <> · не сдано <b>{counts.idle}</b></>}
      {counts.waiting > 0 && <> · ждут <b>{counts.waiting}</b></>}
      {counts.accepted > 0 && <> · годны <b className="tone-ok">{counts.accepted}</b></>}
      {(counts.without_qc ?? 0) > 0 && <> · без&nbsp;ОТК&nbsp;<b className="muted">{counts.without_qc}</b></>}
      {counts.rework > 0 && <> · дораб. <b className="tone-warn">{counts.rework}</b></>}
      {counts.rejected > 0 && <> · брак <b className="tone-danger">{counts.rejected}</b></>}
      {counts.scrapped > 0 && <> · списано <b>{counts.scrapped}</b></>}
      {(kb.shop ?? 0) > 0 && <> · брак&nbsp;цеха&nbsp;<b className="tone-danger">{kb.shop}</b></>}</span>
  </button>;
}

/** Изделия КБ: узкий список «номер + состояние» (КСВН — только если у КБ есть замеры); кто, когда и замечание — над карточкой изделия.
 *  Строка кликается и открывает изделие справа; кнопок в строках нет. */
function SerialTable({ kb, card, picked, onPick, focusKey = 0, suffix = false }: { kb: QcProjectKb; card: QcTaskCard; picked: string; onPick: (serialId: string) => void;
  /** В окне несколько заданий с этим КБ: к номеру добавлен номер задания, чтобы строки не путались. */
  suffix?: boolean;
  /** Меняется — фокус на строку выбранного изделия (после решения окно перешло к следующему: кнопка, открывшая решение, ушла). */
  focusKey?: number }) {
  const selected = useRef<HTMLTableRowElement>(null);
  useEffect(() => { selected.current?.scrollIntoView?.({ block: "nearest" }); }, [picked]);
  useEffect(() => { if (focusKey) selected.current?.focus({ preventScroll: true }); }, [focusKey]);
  const rows = [...card.items].sort((left, right) => left.position - right.position);
  const showVswr = kb.vswr_mode !== "none" && rows.some((item) => item.vswr != null);
  const showWho = rows.some((item) => item.inspector || item.decided_at);
  return <table className="qcp-serials" aria-label={`Изделия ${kb.kb}`}>
    <colgroup><col className="c-serial" /><col className="c-state" />{showVswr && <col className="c-vswr" />}{showWho && <><col className="c-who c-wide" /><col className="c-when c-wide" /></>}</colgroup>
    <thead><tr><th scope="col">Номер</th><th scope="col">Состояние</th>{showVswr && <th scope="col" className="num">КСВН</th>}
      {showWho && <><th scope="col" className="c-wide">Проверил</th><th scope="col" className="c-wide">Когда</th></>}</tr></thead>
    <tbody>{rows.map((item) => {
      const tag = shippedWithoutQc(kb, item) ? { cls: "idle", label: "без ОТК", title: WITHOUT_QC } : stateTag(item);
      const norm = item.vswr?.norm_vswr_max ?? kb.vswr_norm;
      // Замер был до доработки — не в счёт: число не показано, причина строкой под состоянием.
      const vswr = item.vswr_gap ? null : item.vswr;
      const over = vswr != null && norm != null && vswr.max_vswr > norm;
      const isPicked = picked === item.serial_id;
      return <tr key={item.serial_id} ref={isPicked ? selected : undefined} aria-selected={isPicked}
        className={[item.state === "rejected" ? "hot" : "", isPicked ? "sel" : ""].filter(Boolean).join(" ") || undefined} {...rowProps(() => onPick(item.serial_id))}>
        <td className="serial" title={item.factory_number || undefined}>{listNumber(item, kb.kb)}{suffix && <span className="muted tabular"> ({kb.task_number})</span>}
          {isSample(item, card.otk_control) && <span className="qcwp-mark" title="Образец выборки: его проверяет ОТК, остальные изделия партии принимаются по нему">образец</span>}</td>
        <td><span className={`qcb-tag ${tag.cls}`} title={tag.title}>{tag.label}</span>{item.vswr_gap && <span className="qcwp-gap">{item.vswr_gap}</span>}</td>
        {showVswr && <td className={`num tabular${over || vswr?.verdict === "fail" ? " tone-danger" : vswr?.verdict === "pass" ? " tone-ok" : ""}`}>{vswr ? (over || vswr.verdict === "fail" ? <b>{num(vswr.max_vswr)}</b> : num(vswr.max_vswr)) : <span className="qcb-zero">—</span>}</td>}
        {showWho && <><td className="c-wide" title={item.inspector}>{item.inspector}</td><td className="tabular c-wide">{formatMoment(item.decided_at)}</td></>}
      </tr>;
    })}</tbody>
  </table>;
}

/** Коробки КБ партией: ждущие приёмки (с доски) и принятые (`batch_history`); кто принял и замечание — справа в сводке коробки.
 *  `allWaiting` — коробки после доработки под своим заголовком «ждёт ОТК»: колонка состояния его только повторяла бы. */
function BatchTable({ kb, waiting, history, picked, onPick, allWaiting = false }: {
  allWaiting?: boolean;
  kb: QcProjectKb; waiting: QcBoardGroup[]; history: QcBatchInspection[]; picked: Picked | null; onPick: (pick: Picked) => void;
}) {
  return <table className="qcp-boxes" aria-label={`Коробки ${kb.kb}`}>
    <colgroup><col className="c-box" /><col className="c-qty" />{!allWaiting && <col className="c-state" />}<col className="c-time" /></colgroup>
    <thead><tr><th scope="col">Коробка</th><th scope="col" className="num">Шт</th>{!allWaiting && <th scope="col">Состояние</th>}<th scope="col">Сдано</th></tr></thead>
    <tbody>
      {waiting.map((group) => {
        const isPicked = picked?.kind === "box" && picked.key === group.key;
        return <tr key={group.key} aria-selected={isPicked} className={isPicked ? "sel" : undefined} {...rowProps(() => onPick({ kind: "box", key: group.key }))}>
          <td className="serial">{group.box?.code ?? group.box?.number}</td>
          <td className="num tabular">{group.box?.available}</td>
          {!allWaiting && <td><span className="qcb-tag wait">ждёт ОТК</span></td>}
          <td className="tabular">{formatMoment(group.handed_at)}</td>
        </tr>;
      })}
      {history.map((entry) => {
        const isPicked = picked?.kind === "history" && picked.key === historyKey(entry);
        return <tr key={historyKey(entry)} aria-selected={isPicked} className={[entry.rejected ? "hot" : "", isPicked ? "sel" : ""].filter(Boolean).join(" ") || undefined}
          {...rowProps(() => onPick({ kind: "history", key: historyKey(entry) }))}>
          <td className="serial">{entry.box}</td><td className="num tabular">{entry.quantity}</td>
          <td><span className={`qcb-tag ${entry.accepted ? "ok" : "bad"}`}>{entry.accepted ? "принята" : "брак"}</span></td>
          <td className="tabular">{formatMoment(entry.handed_at ?? null)}</td>
        </tr>;
      })}
      {!waiting.length && !history.length && <tr className="qcb-empty"><td colSpan={4}>Коробок нет</td></tr>}
    </tbody>
  </table>;
}

/** Окно проекта ОТК — рабочее место контролёра (макет 01 обхода 09.12.2026): слева КБ проекта, в середине изделия или
 *  коробки выбранной КБ (строка кликается, скан номера выбирает изделие), справа выбранное изделие или коробка с решением в
 *  закреплённой нижней строке. Окна действий (брак, доработка, «Принять партию», замеры, карточка задания) встают на место
 *  этого окна и возвращают в него (стандарт окон 09.12.2026 §3); поверх — только подтверждение.
 *  Правила приёмки — на сервере: окно показывает его отказы словами. */
export function QcProjectWindow({ project, board, canQuality, highlight = "", highlightTask = "", refreshed = null, notice = "", close, onOpenTask, onOpenBatch, onChanged,
  instruments = [], instrumentsError = false, boxPane, onPick, hidden = false, highlightBox = null }: {
  project: QcProject;
  board: QcBoard;
  canQuality: boolean;
  /** Изделие, найденное сканом на доске: открывается справа сразу. */
  highlight?: string;
  /** Задание (КБ) этого изделия — чтобы сразу выбрать его КБ. */
  highlightTask?: string;
  /** Задание, в карточке которого только что что-то изменили: его КБ перечитывается. */
  refreshed?: { taskId: string; n: number } | null;
  close: () => void;
  /** «Карточка задания»: плитки, ВАЦ задания, «Принять по выборке», паспорта задания, заводские номера. */
  onOpenTask: (taskId: string, serialId?: string) => void;
  /** Коробка без права «ОТК» или без правой части — отдельное окно коробки. */
  onOpenBatch: (group: QcBoardGroup) => void;
  /** Что-то решено: доску стоит перечитать (счётчики КБ). */
  onChanged?: () => Promise<void> | void;
  /** Итог последнего действия («Коробка … принята: 50 шт») — зелёной строкой под шапкой. */
  notice?: string;
  instruments?: ProductionInstrument[];
  instrumentsError?: boolean;
  /** Решение по ждущей коробке в правой части (окно коробки без своей рамки). */
  boxPane?: (group: QcBoardGroup) => ReactNode;
  /** Контролёр сам выбрал другое (строка, скан, КБ): итог и отказ прошлого дела больше не относятся к выбранному. */
  onPick?: () => void;
  /** На месте окна — окно, открытое страницей отсюда (карточка задания, коробка): окно спрятано, его выбор цел. */
  hidden?: boolean;
  /** Коробка, найденная сканом на доске (её КБ — `highlightTask`): выбрана сразу — ждущая или строка уже принятой. В окне её
   *  нет — `missed` словами и ничего не выбрано: другую коробку или изделие вместо отсканированной окно не предлагает. */
  highlightBox?: { id: string; name: string; missed: string } | null;
}) {
  const counts = project.counts;
  const perKb = new Map<string, number>();
  for (const kb of project.kbs) perKb.set(kb.kb, (perKb.get(kb.kb) ?? 0) + 1);
  const [kbTask, setKbTask] = useState(() => ((highlightTask && project.kbs.find((kb) => kb.task_id === highlightTask))
    || project.kbs.find((kb) => kb.counts.waiting > 0) || project.kbs.find((kb) => kb.counts.idle < kb.counts.items) || project.kbs[0])?.task_id ?? "");
  const kb = project.kbs.find((entry) => entry.task_id === kbTask) ?? project.kbs[0];
  const [cards, setCards] = useState<Record<string, QcTaskCard>>({});
  const [cardError, setCardError] = useState("");
  const [picked, setPicked] = useState<Picked | null>(highlight ? { kind: "serial", id: highlight } : null);
  const [acceptTask, setAcceptTask] = useState("");
  const [filesTask, setFilesTask] = useState("");
  const [bump, setBump] = useState(0);
  // «Принять партию · N из M» (`batchOffer`); ответ не пришёл — только число ждущих, без обещания принять их.
  //  `state` — данные КБ, по которым получен ответ: изменились — прежнее N уже ничего не обещает.
  const [acceptCard, setAcceptCard] = useState<{ taskId: string; state: string; card: QcBatchAcceptCard } | null>(null);
  const [rejectRows, setRejectRows] = useState<QcRejectionRow[]>([]);
  const [scan, setScan] = useState("");
  const [scanNote, setScanNote] = useState("");
  const [scanning, setScanning] = useState(false);
  // Прибор по виду проверки, выбранный у прошлого изделия КБ, — до смены КБ.
  const [tools, setTools] = useState<Partial<Record<string, string>>>({});
  // Длина «Размеров», набранная у прошлого изделия КБ, — подставляется у следующего (правится) до смены КБ.
  const [lengths, setLengths] = useState<Partial<Record<string, string>>>({});
  // Итог решения здесь же («КБ1.5 — брак записан»): до следующего действия контролёра.
  const [localNotice, setLocalNotice] = useState("");
  // Решение по изделию перевело к следующему: кнопка, открывшая окно решения, размонтирована — фокус на строку следующего,
  // а не в никуда (иначе случайный Esc с <body> закрыл бы всё рабочее место).
  const [focusRow, setFocusRow] = useState(0);

  /** Другая КБ — с чистого листа: прибор, запомненный у прошлой КБ, итог и строка скана к ней не относятся. Один путь для
   *  выбора КБ слева, скана в строке над таблицей и скана на доске. */
  function enterKb(taskId: string) {
    if (taskId === kbTask) return;
    setKbTask(taskId); setTools({}); setLengths({}); setLocalNotice(""); setScanNote("");
  }
  // Поздний ответ скана не уводит с изделия, которое контролёр успел выбрать сам или скан с доски открыл после него.
  const pickRun = useRef(0);
  /** Выбор самим контролёром (строка, скан): итог прошлого дела уходит. */
  function userPick(next: Picked | null) {
    pickRun.current += 1; setPicked(next); setLocalNotice(""); setSoughtDone(highlightBox); onPick?.();
  }

  // Новый скан на доске при открытом окне — сразу его КБ и изделие.
  useEffect(() => {
    if (!highlight) return;
    if (highlightTask && project.kbs.some((entry) => entry.task_id === highlightTask)) enterKb(highlightTask);
    pickRun.current += 1; setPicked({ kind: "serial", id: highlight });
  }, [highlight, highlightTask]);
  // Коробка со скана доски ищется, пока не найдена или контролёр не выбрал сам (`soughtDone`).
  const [soughtDone, setSoughtDone] = useState<typeof highlightBox>(null);
  const sought = highlightBox && highlightBox !== soughtDone ? highlightBox : null;
  const soughtGroup = sought ? board.groups.find((entry) => entry.kind === "batch" && entry.box?.id === sought.id) : undefined;
  const soughtPast = sought && project.kbs.some((entry) => entry.task_id === highlightTask && entry.batch)
    ? (board.batch_history ?? []).find((entry) => entry.task_id === highlightTask && entry.box === sought.name) : undefined;
  const missedBox = sought && !soughtGroup && !soughtPast ? sought : null;
  // Только сам скан коробки: перечитанная доска (этот же скан, коробка всё ещё не найдена) скан в окне не отменяет.
  useEffect(() => { if (highlightBox) pickRun.current += 1; }, [highlightBox]);
  useEffect(() => {
    if (!sought) return;
    enterKb(highlightTask);
    setPicked(soughtGroup ? { kind: "box", key: soughtGroup.key } : soughtPast ? { kind: "history", key: historyKey(soughtPast) } : null);
    if (!missedBox) setSoughtDone(sought);
  }, [highlightBox, board]);

  // Изделия КБ перечитываются, когда изменились её данные на доске, в её карточке задания или решение принято здесь.
  const signature = kb ? `${JSON.stringify(kb.counts)}|${kb.handed_at ?? ""}|${kb.last_accepted_at ?? ""}` : "";
  const refresh = (refreshed?.taskId === kb?.task_id ? refreshed.n : 0) + bump;
  const allIdle = Boolean(kb && kb.counts.idle === kb.counts.items);
  const serialKb = Boolean(kb && !kb.batch && !allIdle);
  useEffect(() => {
    if (!kb || !serialKb) return;
    let live = true;
    qualityApi.task(kb.task_id).then((result) => { if (live) { setCards((current) => ({ ...current, [kb.task_id]: result })); setCardError(""); } })
      .catch((reason) => { if (live) setCardError(reason instanceof Error ? reason.message : "Изделия КБ не загрузились"); });
    return () => { live = false; };
  }, [kb?.task_id, signature, refresh, serialKb]);

  // КБ партией — все ждущие коробки; КБ по изделиям — только коробки после доработки: их штуки ОТК принимает коробкой.
  const waitingBoxes = kb ? board.groups.filter((group) => group.kind === "batch" && group.task?.id === kb.task_id && (kb.batch || Boolean(group.box?.rework_of?.length))) : [];
  // «Принять партию» — изделия по номерам: штуки в коробке после доработки ждут ОТК, но принимают их коробкой.
  const waiting = Math.max(0, (kb?.counts.waiting ?? 0) - (kb?.batch ? 0 : waitingBoxes.reduce((sum, group) => sum + (Number(group.box?.available) || 0), 0)));
  // Партию сервер собирает без оглядки на отгрузку (и «без ОТК» вошли бы в неё), а набор из запроса менять не даёт (409):
  // у КБ с «без ОТК» кнопки нет — решают по изделию.
  const batchBlocked = Boolean(canQuality && kb && !kb.batch && waiting > 0 && kb.counts.without_qc);
  const canBatch = Boolean(canQuality && kb && !kb.batch && waiting > 0 && !batchBlocked);
  const acceptState = `${signature}|${refresh}`;
  useEffect(() => {
    if (!kb || !canBatch) return;
    let live = true;
    qualityApi.getBatchAccept(kb.task_id).then((result) => { if (live && result && Array.isArray(result.items)) setAcceptCard({ taskId: kb.task_id, state: acceptState, card: result }); }).catch(() => undefined);
    return () => { live = false; };
  }, [kb?.task_id, signature, refresh, canBatch]);
  const card = kb && serialKb ? cards[kb.task_id] : undefined;
  const history = kb?.batch ? (board.batch_history ?? []).filter((entry) => entry.task_id === kb.task_id)
    .sort((left, right) => right.inspected_at.localeCompare(left.inspected_at)) : [];

  // Выбор по умолчанию: в КБ по изделиям — найденное сканом или первое ждущее ОТК, иначе первое сданное; в КБ партией — первая
  // ждущая коробка, иначе последняя принятая. Выбранное исчезло из КБ (коробку приняли) — то же правило.
  // Решаем по выбору на момент записи, а не отрисовки: строку, нажатую сразу после её появления, выбор по умолчанию не перебивает.
  useEffect(() => {
    if (!kb || missedBox) return;
    setPicked((current) => {
      if (current?.kind === "box" && waitingBoxes.some((group) => group.key === current.key)) return current;
      const firstBox: Picked | null = waitingBoxes[0] ? { kind: "box", key: waitingBoxes[0].key } : null;
      if (kb.batch) {
        if (current?.kind === "history" && history.some((entry) => historyKey(entry) === current.key)) return current;
        return firstBox ?? (history[0] ? { kind: "history", key: historyKey(history[0]) } : null);
      }
      if (!card || (current?.kind === "serial" && card.items.some((item) => item.serial_id === current.id))) return current;
      const rows = [...card.items].sort((left, right) => left.position - right.position);
      const waitingRow = rows.find((item) => WAITING.has(item.state) && !inReworkBox(item) && !shippedWithoutQc(kb, item));
      if (!waitingRow && firstBox) return firstBox;
      const next = waitingRow ?? rows.find((item) => item.state !== "idle" && !shippedWithoutQc(kb, item)) ?? rows[0];
      return next ? { kind: "serial", id: next.serial_id } : null;
    });
  }, [kb?.task_id, card, board]);

  function selectKb(taskId: string) {
    if (taskId === kb?.task_id) return;
    enterKb(taskId); userPick(null);
  }
  const changed = async () => { setBump((value) => value + 1); await onChanged?.(); };

  /** Скан или номер в строке над таблицей: коробка выбранной КБ или изделие любой КБ проекта. */
  async function submitScan(event: FormEvent) {
    event.preventDefault();
    const text = scan.trim();
    if (!text || scanning) return;
    setScanNote("");
    // Сканер при русской раскладке набирает «АКЧю…» — сначала исправленный текст, затем как набрано (как на доске ОТК).
    const typed = scanText(text);
    const box = waitingBoxes.find((group) => group.box && (boxMatches(group.box, typed) || boxMatches(group.box, text)));
    if (box) { userPick({ kind: "box", key: box.key }); setScan(""); return; }
    setScanning(true);
    const run = pickRun.current;
    // Ответ опоздал: его текст уходит из поля, набранное после него остаётся — иначе следующий скан допишется к старому.
    const forget = () => setScan((current) => (current.startsWith(scan) ? current.slice(scan.length) : current));
    try {
      const search = async (value: string) => (await qualityApi.scan(value)).items.filter((match) => project.kbs.some((entry) => entry.task_id === match.task_id));
      let found = await search(typed);
      if (!found.length && typed !== text) found = await search(text);
      if (run !== pickRun.current) { forget(); return; }
      if (found.length === 1) {
        enterKb(found[0].task_id); userPick({ kind: "serial", id: found[0].serial_id }); setScan("");
      } else setScanNote(found.length ? `«${text}» — несколько изделий, уточните номер` : `«${text}» — в проекте ${projectLabel(project.project)} такого изделия нет`);
    } catch (reason) {
      if (run !== pickRun.current) forget();
      else setScanNote(reason instanceof Error ? reason.message : "Поиск изделия не выполнен");
    } finally {
      setScanning(false);
    }
  }

  // Слова сервера об изделиях брака коробки длиннее плашки, рядом — таблица коробок: списку нужно больше места.
  const boxWords = waitingBoxes.length > 0 || Boolean(card?.items.some((item) => item.vswr_gap || (item.state_name ?? "").length > 24));
  const pickedBox = picked?.kind === "box" ? waitingBoxes.find((group) => group.key === picked.key) : undefined;
  const pickedHistory = picked?.kind === "history" ? history.find((entry) => historyKey(entry) === picked.key) : undefined;

  // Дефект проверенной коробки: решённый брак с доски ушёл — читается один раз из списка браков коробок.
  const historyRejects = pickedHistory?.rejected ? boxRejects(pickedHistory, board.groups, rejectRows) : [];
  const readRejects = Boolean(pickedHistory?.rejected && !historyRejects.length);
  useEffect(() => {
    if (!readRejects) return;
    let live = true;
    qualityApi.rejections().then((result) => { if (live && Array.isArray(result?.rejections)) setRejectRows(result.rejections); }).catch(() => undefined);
    return () => { live = false; };
  }, [readRejects, picked, board]);

  // Кто, когда и замечание выбранного изделия: из списка эти колонки ушли (в нём только номер и состояние).
  const pickedItem = picked?.kind === "serial" ? card?.items.find((item) => item.serial_id === picked.id) : undefined;
  // Брак с номером называет сама карточка изделия («Б-… · дефект — где»): здесь его замечание было бы повтором без номера.
  const pickedNote = pickedItem && !pickedItem.defect_number ? pickedItem.reason || pickedItem.defect_description : "";
  const pickedBlind = Boolean(kb && pickedItem && shippedWithoutQc(kb, pickedItem));
  // Только у отгруженной КБ: у остальных следующее называет сервер.
  const nextWaiting = kb?.counts.without_qc && card && pickedItem ? nextToCheck(kb, card.items, pickedItem) : undefined;
  const decision = pickedItem && (pickedItem.inspector || pickedItem.decided_at || pickedNote)
    ? <div className="qcwp-decision" aria-label="Решение по изделию">
      {pickedItem.inspector && <span>Проверил <b>{pickedItem.inspector}</b></span>}
      {pickedItem.decided_at && <span className="tabular">{formatMoment(pickedItem.decided_at)}</span>}
      {pickedNote && <span className={pickedItem.state === "rejected" ? "tone-danger" : pickedItem.state === "rework" ? "tone-warn" : undefined}>{pickedItem.state === "accepted" ? "" : "Замечание: "}{pickedNote}</span>}
    </div> : null;
  // Ничего не сдано — это уже сказано слева на месте списка, второй раз не повторяем.
  let pane: ReactNode = allIdle ? null : <p className="empty qcwp-hint">{kb?.batch && kb.counts.without_qc ? `${WITHOUT_QC}: ${kb.counts.without_qc} шт`
    : "Выберите изделие в таблице или отсканируйте его номер"}</p>;
  if (picked?.kind === "serial" && kb && !kb.batch && kb.counts.without_qc && !pickedItem) {
    // Пока карточка задания не пришла, неизвестно, «без ОТК» ли изделие, — форму проверки не показываем.
    pane = cardError ? null : <p className="empty qcwp-hint">Загрузка…</p>;
  } else if (picked?.kind === "serial" && kb && !kb.batch) {
    pane = <QcItemPanel key={picked.id} serialId={picked.id} canQuality={canQuality} instruments={instruments} instrumentsError={instrumentsError}
      workplace tools={tools} onToolPicked={(kind, id) => setTools((current) => ({ ...current, [kind]: id }))} onChanged={changed} onNavigate={(serialId) => { setPicked({ kind: "serial", id: serialId }); setFocusRow((value) => value + 1); }}
      lengths={lengths} onLengthTyped={(key, value) => setLengths((current) => ({ ...current, [key]: value }))}
      // Вернулись из окна действия (замеры, «Принять партию», карточка задания) — изделие справа перечитывается тоже.
      refreshKey={refresh}
      shippedWithoutQc={pickedBlind}
      nextWaiting={nextWaiting}
      onDecided={setLocalNotice}
      sampleOf={card?.items.find((item) => item.serial_id === picked.id)?.sample_of ?? ""} />;
  } else if (pickedBox) {
    pane = canQuality && boxPane ? boxPane(pickedBox) : <div className="qcwp-summary">
      <h3>Коробка {pickedBox.box?.code ?? pickedBox.box?.number}</h3>
      <p className="muted">Ждёт ОТК · {pickedBox.box?.available} шт · сдано {formatMoment(pickedBox.handed_at)}</p>
      <button type="button" className="secondary" onClick={() => onOpenBatch(pickedBox)}>Открыть коробку</button>
    </div>;
  } else if (pickedHistory && kb) {
    pane = <div className="qcwp-summary">
      <h3>Коробка {pickedHistory.box}</h3>
      <dl className="qcwp-facts">
        <dt>Сдано</dt><dd className="tabular">{formatMoment(pickedHistory.handed_at ?? null)}</dd>
        <dt>{pickedHistory.accepted ? "Принята" : "Проверена"}</dt><dd className="tabular">{formatMoment(pickedHistory.inspected_at)}</dd>
        <dt>Проверил</dt><dd>{pickedHistory.inspector || "—"}</dd>
        <dt>Годных</dt><dd className="tabular">{pickedHistory.accepted} шт</dd>
        <dt>Брак</dt><dd className={`tabular${pickedHistory.rejected ? " tone-danger" : ""}`}>{pickedHistory.rejected} шт</dd>
        {pickedHistory.rejected > 0 && <><dt>Замечание</dt><dd className="tone-danger">{historyRejects.length
          ? historyRejects.map((text) => <div key={text}>{text}</div>) : `брак ${pickedHistory.rejected} шт`}</dd></>}
      </dl>
    </div>;
  }

  const offer = canBatch && acceptCard && acceptCard.taskId === kb?.task_id && acceptCard.state === acceptState && acceptCard.card.items.length > 0
    ? batchOffer(acceptCard.card) : null;
  const acceptWhy = offer?.why ?? "";
  // Кнопки «Принять партию» нет, потому что ждущих не осталось: «решены» — только когда решено каждое изделие КБ.
  const settled = kb && !kb.batch && canQuality && kb.counts.items > 0 && kb.counts.waiting === 0 && kb.counts.idle === 0 && !kb.counts.without_qc
    ? kb.counts.rework || kb.counts.rejected ? "ждущих ОТК изделий нет" : "все изделия решены" : "";
  // «Загрузить замеры…» — только КБ, чья ЭТК велит мерить КСВН («не проверять» — кнопки нет) и чья норма судит файл: без
  // нормы или без её полосы окно было тупиком (повторный обход 10.12.2026) — кнопка неактивна, причина и ссылка на ЭТК под ней.
  const vswrFiles = Boolean(canQuality && serialKb && kb && kb.vswr_mode !== "none");
  const filesRefusal = vswrFiles && card?.norm ? vswrFilesRefusal(card.norm) : "";
  return <PageWindow label={`ОТК · проект ${projectLabel(project.project)}`} close={close} size="table" hidden={hidden}>
    <div className="panel qcp qcwp">
      <header className="qcp-head">
        <h2>{projectLabel(project.project)}</h2>
        <span className="pname" title={project.customer}>{project.customer}</span>
        <span className="sp" />
        <button type="button" className="secondary qcw-x" aria-label="Закрыть" onClick={close}>×</button>
      </header>
      <div className="qcp-facts">
        <span>Срок отгрузки <b className="tabular">{project.deadline ? formatDayMonth(project.deadline) : "—"}</b></span>
        <span>КБ <b className="tabular">{project.kbs.length}</b></span>
        <span>Изделий <b className="tabular">{counts.items}</b></span>
        <span>Ждут ОТК <b className="tabular">{counts.waiting}</b></span>
        <span className="tone-warn">На доработке <b className="tabular">{counts.rework}</b></span>
        <span className="tone-danger">Брак <b className="tabular">{counts.rejected}</b></span>
        <span className="tone-ok">Годны <b className="tabular">{counts.accepted}</b></span>
        {(project.shop ?? 0) > 0 && <span className="tone-danger" title="Брак цеха, ждущий решения: в штуки КБ не входит">Брак цеха <b className="tabular">{project.shop}</b></span>}
        {(counts.without_qc ?? 0) > 0 && <span className="muted" title={WITHOUT_QC}>Без ОТК <b className="tabular">{counts.without_qc}</b></span>}
      </div>
      {(localNotice || notice) && <div className="success-banner qcp-notice" role="status">{localNotice || notice}</div>}
      <div className="qcwp-grid">
        <nav className="qcwp-kbs" aria-label="КБ проекта">
          {project.kbs.map((entry) => <KbButton key={entry.task_id} kb={entry} suffix={(perKb.get(entry.kb) ?? 0) > 1}
            selected={entry.task_id === kb?.task_id} onSelect={() => selectKb(entry.task_id)} />)}
        </nav>
        {kb ? <div className="qcwp-main">
          <div className="qcwp-bar">
            <b className="kb" title={kb.name}>{kb.kb}</b>
            <span className="nm" title={kb.name}>{kb.name}</span>
            <span className="sp" />
            <form className="qcwp-scan" role="search" onSubmit={(event) => void submitScan(event)}>
              <input name="qcwp-scan" type="search" autoComplete="off" aria-label="Скан или номер в проекте" placeholder={kb.batch ? "Скан коробки" : "Скан / зав. №"}
                value={scan} onChange={(event) => { setScan(event.target.value); setScanNote(""); }} />
            </form>
            {vswrFiles && <button type="button" className="secondary" disabled={!card || Boolean(filesRefusal)} aria-describedby={filesRefusal ? "qcwp-files-why" : undefined}
              onClick={() => setFilesTask(kb.task_id)}>Загрузить замеры…</button>}
            {canBatch && <button type="button" className="secondary" disabled={offer?.closed} aria-describedby={acceptWhy ? "qcwp-accept-why" : undefined}
              onClick={() => setAcceptTask(kb.task_id)}>{offer ? `Принять партию · ${offer.n} из ${offer.m}` : `Принять партию · ждут ${waiting} шт`}</button>}
            {settled && <span className="qcwp-accept-why">{settled}</span>}
            {batchBlocked && <span className="qcwp-accept-why">партией не принять: есть отгруженные без решения</span>}
            <button type="button" className="link-button qcwp-task" onClick={() => onOpenTask(kb.task_id)}>Карточка задания {kb.kb}</button>
            {acceptWhy && <span className="qcwp-accept-why line" id="qcwp-accept-why">{acceptWhy}</span>}
          </div>
          {filesRefusal && <details className="warning-inline qcwp-files-why" id="qcwp-files-why">
            <summary>{card?.norm && card.norm.status !== "ok" ? "Норма КСВН в ЭТК не задана" : "В норме КСВН нет полосы замера"} — замер по одному изделию ·{" "}
              <a className="link-button" href={etkHref(project.project)} target="_blank" rel="noopener">Открыть ЭТК {kb.kb}</a></summary>
            <p className="qcwp-why-detail">Замеры файлами партии не загружаются: {filesRefusal}. Замер одного изделия — «Загрузить файл замера» в его карточке справа, решение за контролёром.</p>
          </details>}
          {scanNote && <p className="danger-text qcwp-scan-note" role="alert">{scanNote}</p>}
          {missedBox && <p className="warning-inline qcwp-scan-note" role="alert">{missedBox.missed}</p>}
          <div className={`qcwp-split${kb.batch ? " qcwp-boxes" : boxWords ? " qcwp-rework" : ""}`}>
          <section className="qcwp-list" aria-label={`${kb.kb} ${kb.name}`}>
          {!kb.batch && waitingBoxes.length > 0 && <div className="qcwp-after qcp-table">
            <h3>Сдано после доработки — ждёт ОТК{fullControlText(kb) && <span className="tone-warn"> · контроль {fullControlText(kb)}</span>}</h3>
            <BatchTable kb={kb} waiting={waitingBoxes} history={[]} picked={picked} onPick={userPick} allWaiting />
          </div>}
          <div className="qcwp-table qcp-table">
            {allIdle ? <p className="muted qcp-idle">В ОТК ещё не сдано</p>
              : kb.batch ? <BatchTable kb={kb} waiting={waitingBoxes} history={history} picked={picked} onPick={userPick} />
              : card ? <SerialTable kb={kb} card={card} picked={picked?.kind === "serial" ? picked.id : ""} onPick={(id) => userPick({ kind: "serial", id })} focusKey={focusRow} suffix={(perKb.get(kb.kb) ?? 0) > 1} />
              : cardError ? <p className="error-banner" role="alert">{cardError}</p>
              : <p className="empty qcp-load">Загрузка…</p>}
            {card && cardError && <p className="error-banner" role="alert">{cardError}</p>}
          </div>
          </section>
          <aside className="qcwp-pane" aria-label="Выбранное">{decision}{pane}</aside>
          </div>
        </div> : <p className="empty">В проекте нет КБ</p>}
      </div>
    </div>
    {filesTask && kb && <QcBatchFilesWindow taskId={filesTask} label={`${projectLabel(project.project)} · ${kb.kb}`} instruments={instruments}
      close={() => setFilesTask("")} onSaved={async (message) => { setLocalNotice(message); await changed(); }} />}
    {acceptTask && <QcBatchAcceptWindow taskId={acceptTask} close={() => setAcceptTask("")} onAccepted={() => void changed()} />}
  </PageWindow>;
}
