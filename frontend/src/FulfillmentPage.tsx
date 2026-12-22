import { FulfillmentErrorText } from "./fulfillmentErrorText";
import { usePurposeLabel } from "./purposeLabels";
import { useEffect, useMemo, useRef, useState } from "react";
import { AutoTextarea } from "./AutoTextarea";
import {
  ApiError,
  fulfillmentApi,
  type FulfillmentCalcLine,
  type FulfillmentFoundLot,
  type FulfillmentFoundPosition,
  type FulfillmentLine,
  type FulfillmentLot,
  type FulfillmentPlaces,
  type FulfillmentReceiver,
  type FulfillmentScanResult,
  type FulfillmentRequest,
  type Principal,
} from "./api";
import { canAct, hasFullAccess, urlParam } from "./navigation";
import { DataTable, matchesWords, type DataColumn } from "./DataTable";
import { openPrintSheet } from "./print";
import { PageWindow } from "./PageWindow";
import { CorrectUnitWindow, canCorrectUnit } from "./FulfillmentUnitFix";
import { formatQty, unitConflict } from "./format";
import { formatServerDateTime, shopNow } from "./serverTime";
import { ReceiverSelect, useReceiverChoice } from "./FulfillmentReceiver";
import { useCanPrint } from "./rights";
import { StatusChip } from "./StatusChip";
import { CardMenu } from "./IntakeBoardView";
import { CustomerFilter, FulfillmentBoard, type BoardActions } from "./FulfillmentBoard";
import { CloseRemainderWindow, OverReportWindow, PortionIssueWindow } from "./FulfillmentPortion";
import { ReturnPanel, ReturnToStockWindow, ReturnWindow } from "./FulfillmentReturn";
import { basePurpose, CLOSED_STATUSES, columnOf, COLUMNS, customerMatches, customerOptions, extraPositions, kbName, kbRow, kitTitle, openExtraFor, portionable, portionMax, purposeTitle, returnable, stateWord, type ColumnId } from "./fulfillmentBoardModel";
import { positionStats, RENEWED_TEXT } from "./fulfillmentShared";
import { useFound, useRequestFound } from "./FulfillmentPick";
import { KB_STATE_WORDS, KbLegend, kbColumnLabel, kbGrid, KitTable, kitRows } from "./FulfillmentKitTable";
import { searchSeed, OffBookQtyPopover, absentMark, bulkApi, isOffBook, matchLabelText } from "./FulfillmentBulkLots";

/** One position of a project card: article + name, the same key for the groups and for the candidates (a line's unit is not part of it here). */
export const positionKey = (article: string, name: string) => `${article}|${name}`.trim().toLocaleLowerCase("ru");

function ComponentLinks({ links = [] }: { links?: string[] }) {
  return <>{links.map((url, index) => <small key={url}><a href={url} target="_blank" rel="noopener noreferrer">{links.length > 1 ? `Ссылка ${index + 1}` : "Ссылка"}</a></small>)}</>;
}

/* «Комплектация и выдача» (owner 08.12.2026): one board — pick, hand out to the shop, take the return back. The former
   «Запросы на комплектацию» and «Выдача со списанием» screens are gone. «Готов к выдаче» is the joint and reads as «Укомплектован». */
const MODES: Record<"all", { title: string; stages: string[]; empty: string }> = {
  all: {
    title: "Комплектация и выдача",
    stages: ["Новая", "Недоукомплектован", "Укомплектован", "Готов к выдаче", "Выдана частично", "КБ Выдана", "КБ Возвращена"],
    empty: "Заявок нет. Они появятся из состава производственного комплекта.",
  },
};
const ARCHIVE = ["Готово", "Отменена"];

/* «Новая» reads «Не начата» on the screen — the stored status value stays «Новая». */
export const TO_PICK_STAGES = ["Новая", "Недоукомплектован"];
const NOT_STARTED_HINT = "заявка пришла, комплектовщик ещё ничего не набрал";

/* «Укомплектован» and «Готов к выдаче» are one stage for the person (owner, 12.10.2026: «в чём разница … сводить в
   одно»): the kit is picked in full; «Готов к выдаче» only adds that it was sent to a handout point (place, message to
   the requester, closed for re-binding). The stored status stays; the screens show «Укомплектован» and the place. */
const PICKED = "Укомплектован";
const AT_HANDOUT = "Готов к выдаче";
export const PICKED_STAGES = [PICKED, AT_HANDOUT];

/* One state — one word (warehouse walk 09.12.2026): the stored status read as the person's word, the same the server
   writes in its messages (`FulfillmentStatus.word`). «Ждёт поставки» depends on the lines — `stateWord` on the board. */
const STATUS_WORDS: Record<string, string> = {
  "Новая": "Не начата", "Недоукомплектован": "Набирается", "Укомплектован": "К выдаче", "Готов к выдаче": "К выдаче",
  "Выдана частично": "К выдаче", "КБ Выдана": "Закрыто", "КБ Возвращена": "Закрыто", "Готово": "Закрыто",
};

export function stageLabel(status: string) {
  return STATUS_WORDS[status] ?? status;
}

/** Значок состояния заявки — то же слово, что колонка доски и архив (`stateWord`); тон — по хранимому статусу. */
function RequestStatus({ request }: { request: FulfillmentRequest }) {
  const word = stateWord(request);
  if (request.status === "Новая") return <StatusChip status={request.status} title={NOT_STARTED_HINT}>{word}</StatusChip>;
  if (request.status === AT_HANDOUT) {
    const place = request.handout_location;
    return <StatusChip status={PICKED} title={place ? `Лежит в зоне выдачи: ${place}` : "Отправлен на выдачу"}>{place ? `${word} · ${place}` : word}</StatusChip>;
  }
  return <StatusChip status={request.status} title={word}>{word}</StatusChip>;
}

type StageChip = { label: string; stages: string[]; hint?: string };

/* The chips of the screen: a chip per stage; «Укомплектован» counts both of its stored statuses. */
function stageChips(stages: string[]): StageChip[] {
  return stages.filter((stage) => stage !== AT_HANDOUT || !stages.includes(PICKED)).map((stage) => ({
    label: stageLabel(stage),
    stages: stage === PICKED ? PICKED_STAGES : [stage],
    hint: stage === "Новая" ? NOT_STARTED_HINT : undefined,
  }));
}

const ALL_STAGES = ["Новая", "Недоукомплектован", "Укомплектован", "Готов к выдаче", "Выдана частично", "КБ Выдана", "КБ Возвращена"];

type Mutate = (requestId: string, operation: () => Promise<unknown>) => Promise<void>;

/** SUPPLYMAP issueProjectOf_ / issProj_: the part of НАЗНАЧЕНИЕ before « · »; a manual request has none. */
export function projectOf(request: Pick<FulfillmentRequest, "purpose" | "project"> & Partial<Pick<FulfillmentRequest, "kind">>) {
  // Довыдача: проект — из назначения комплекта, без хвоста «Довыдача: причина» (прежний ответ сервера брал за проект «708К.2 / КБ1»).
  if (request.kind === "extra") {
    const parts = basePurpose(request).split(" · ");
    return parts.length > 1 ? parts[0].trim() : "";
  }
  if (request.project !== undefined) return request.project;
  const parts = String(request.purpose ?? "").split(" · ");
  return parts.length > 1 ? parts[0].trim() : "";
}

/** issKb_: the КБ of a request inside its project (second part of НАЗНАЧЕНИЕ), otherwise its number. */
export function kbOf(request: FulfillmentRequest) {
  const kb = String(request.purpose ?? "").split(" · ")[1] || request.number;
  return request.kind === "extra" ? `${kb} · довыдача ${request.number}` : kb;
}

/** «Набрано» of a line: what the lot holds for it, or what was issued (SUPPLYMAP КОЛ-ВО stays after issue). */
function picked(line: FulfillmentLine) {
  return Number(line.issued) > 0 ? Number(line.issued) : Number(line.reserved);
}

/** A line is closed by a lot that covers it, or by «есть, не заведено» (the part is there, not entered yet). */
export function closedLine(line: FulfillmentLine) {
  return isOffBook(line) || (Boolean(line.lot) && picked(line) >= Number(line.requirement));
}

export function openLines(request: FulfillmentRequest) {
  return (request.lines ?? []).filter((line) => !closedLine(line));
}

/* «Выдать комплект» (owner 06.10.2026): a fully picked kit, sent to the handout point or not yet — the server sends a
   «Укомплектован» kit there on the way. */
const ISSUABLE = ["Укомплектован", "Готов к выдаче"];

export function issuable(request: FulfillmentRequest) {
  return ISSUABLE.includes(request.status) && openLines(request).length === 0;
}

/* «Выдать набранное» (owner 17.11.2026): a main kit still being picked with something picked and something waiting —
   the picked lines are issued, the rest goes to a new «Довыдача». The server decides; this only shows the button. */
export function partlyIssuable(request: FulfillmentRequest) {
  if (request.kind === "extra" || !TO_PICK_STAGES.includes(request.status)) return false;
  // КБ с количеством отдаётся по штукам — «Выдать на N шт…», а не «набранное» (сервер такой отказ даёт сам).
  if (request.kb_quantity != null) return false;
  if (request.lines.some((line) => Number(line.issued) > 0)) return false;
  const covered = request.lines.filter(coveredLine).length;
  return covered > 0 && covered < request.lines.length;
}

/** The server's `covered` (what «Выдать набранное» issues): nothing issued yet, and «есть, не заведено» without a lot or
    a lot holding exactly the whole need. */
function coveredLine(line: FulfillmentLine) {
  if (Number(line.issued) !== 0) return false;
  if (isOffBook(line)) return !line.lot && Number(line.reserved) === 0;
  return Boolean(line.lot) && Number(line.reserved) === Number(line.requirement);
}

/** Why a kit of the order can't be handed out now — the chooser shows it next to the disabled box. */
export function notIssuable(request: FulfillmentRequest) {
  if (CLOSED_STATUSES.includes(request.status)) return request.at_issued ? `выдана ${stamp(request.at_issued)}` : "уже выдана";
  if (request.status === "Отменена") return "заявка отменена";
  // Позициями, как «набрано 2 из 3 поз.» в шапке окна: деление строки по партиям позицию не умножает.
  const { total, done } = positionStats(request.lines);
  if (done < total) return `набрано ${done} из ${total}`;
  return "не передан к выдаче";
}

function stamp(value?: string | null) {
  return value ? formatServerDateTime(value) : "";
}

/** «Закрыть остаток» не прячет исходную КБ (обход склада 09.12): «выдано 5 из 20, остаток закрыт: Кладовщик, 09.12.2026,
 *  14:30 — заказчик сократил партию». Пусто — остаток не закрывали. */
export function remainderClosedText(request: FulfillmentRequest) {
  const closed = request.remainder_closed;
  if (!closed) return "";
  const who = [closed.by, stamp(closed.at)].filter(Boolean).join(", ");
  return `выдано ${request.pieces_issued ?? 0} из ${closed.kb_quantity}, остаток закрыт: ${who} — ${closed.reason}`;
}

/** Столбец «Выдано, шт»: «5 из 20» — от исходной КБ, если остаток закрыт. */
const issuedOf = (request: FulfillmentRequest) => request.kb_quantity == null ? ""
  : `${request.pieces_issued ?? 0} из ${request.remainder_closed?.kb_quantity ?? request.kb_quantity}`;

const dayOnly = (value?: string | null) => /^\d{4}-\d{2}-\d{2}/.exec(value ?? "")?.[0] ?? "";

function day(value?: string | null) {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(value ?? "");
  return match ? `${match[3]}.${match[2]}.${match[1]}` : value ?? "";
}

// The screen opens as the board («Доска», formerly tiles — the stored value stays "tiles"); «Таблица» is remembered per
// browser, and a blocked storage keeps the board.
const VIEW_KEY = "erp.fulfillment.view";

function savedView(): "tiles" | "table" {
  try {
    return window.localStorage.getItem(VIEW_KEY) === "table" ? "table" : "tiles";
  } catch {
    return "tiles";
  }
}

function saveView(view: "tiles" | "table") {
  try {
    window.localStorage.setItem(VIEW_KEY, view);
  } catch {
    // Private window or blocked site data: the choice lives until the page is reloaded.
  }
}

type Win = { project: string; requestId: string; tab?: string; issue?: boolean; scan?: FulfillmentScanResult };

export function FulfillmentPage({ principal, mode }: { principal: Principal; mode?: "all" }) {
  const returnState = useState<{ ids: string[] } | null>(null);
  const [returnWin, setReturnWin] = returnState;
  const [stockWin, setStockWin] = useState<{ ids: string[] } | null>(null);
  const purposeText = usePurposeLabel();
  const [archive, setArchiveState] = useState(() => urlParam("archive") === "1");
  // «Архив» живёт в адресе (`&archive=1`): перезагрузка и ссылка открывают его же.
  function setArchive(next: boolean) {
    setArchiveState(next);
    const url = new URL(window.location.href);
    if (next) url.searchParams.set("archive", "1"); else url.searchParams.delete("archive");
    window.history.replaceState(window.history.state, "", url);
  }
  const [byProject, setByProject] = useState(false);
  const [view, setView] = useState(savedView);
  const [query] = useState(() => urlParam("q"));  // from «Поиск по ERP» (28.10.2026): its word opens the board searched
  // Фильтр «Заказчик» общий у доски и таблицы; живёт в адресе (`&customer=`), перезагрузка его не теряет.
  const [customer, setCustomerState] = useState(() => urlParam("customer"));
  function setCustomer(next: string) {
    setCustomerState(next);
    const url = new URL(window.location.href);
    if (next) url.searchParams.set("customer", next); else url.searchParams.delete("customer");
    window.history.replaceState(window.history.state, "", url);
  }
  const [win, setWin] = useState<Win | null>(null);
  const [issuingId, setIssuingId] = useState<string | null>(null);
  const [wholeId, setWholeId] = useState<string | null>(null);
  const [portionWin, setPortionWin] = useState<{ kind: "issue" | "close" | "over"; ids: string[] } | null>(null);
  const [creating, setCreating] = useState(false);
  const [fromCalc, setFromCalc] = useState(false);
  const [requests, setRequests] = useState<FulfillmentRequest[]>([]);
  const [lots, setLots] = useState<FulfillmentLot[]>([]);
  const [places, setPlaces] = useState<FulfillmentPlaces | undefined>(undefined);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [loaded, setLoaded] = useState(false);
  // The matrix alone decides (picking: fulfillment edit); a full-access level passes every section.
  const canEdit = canAct(principal, "fulfillment");
  // NAV-SECTIONS: handing out writes off stock and has its own key; picking (reserve) stays on `fulfillment`.
  const canHandout = canAct(principal, "handout");
  // FF-5: deleting is the administrator's cleanup (portalIssueDelete + portalRealAdmin_).
  const isAdmin = hasFullAccess(principal);

  const screen = mode ? MODES[mode] : null;
  const stages = screen ? screen.stages : null;
  const nowDay = useMemo(() => shopNow(), [requests]);
  // «Комплектация и выдача»: таблица показывает те же заявки, что доска, — с «Закрыто» за 30 дней.
  const inScreen = (request: FulfillmentRequest) => archive
    ? ARCHIVE.includes(request.status)
    : mode === "all" ? columnOf(request, nowDay) !== null
    : stages ? stages.includes(request.status) : true;
  const customerList = useMemo(() => customerOptions(requests.filter(inScreen), customer), [requests, customer, archive, mode]);
  const visible = useMemo(() => mode ? requests.filter((request) => customerMatches(request, customer)) : requests, [requests, customer, mode]);
  const shown = visible.filter(inScreen);

  async function reload() {
    setError("");
    try {
      const [requestResult, lotResult] = await Promise.all([
        fulfillmentApi.list({ starts: Boolean(mode) }),
        canEdit ? fulfillmentApi.lots() : Promise.resolve({ lots: [] }),
      ]);
      setRequests(requestResult.requests);
      setPlaces(requestResult.places);
      setLots(lotResult.lots);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Не удалось загрузить выдачу");
    } finally {
      setLoaded(true);
    }
  }

  useEffect(() => { void reload(); }, []);
  // The result toast is out of the layout (fixed): it leaves by itself.
  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(""), 9000);
    return () => window.clearTimeout(timer);
  }, [notice]);

  const mutate: Mutate = async (requestId, operation) => {
    if (busy) return;
    setBusy(requestId);
    setError("");
    setNotice("");
    try {
      const result = await operation();
      if (result && typeof result === "object" && "message" in result) setNotice(String((result as { message: string }).message));
      await reload();
    } catch (reason) {
      // Any failure or lost answer: the data is re-read first, so the screen shows what the server really holds (a reserve
      // that was made despite the error is visible), then the reason. 409 texts that already say «обновлено» stand alone.
      await reload();
      if (reason instanceof ApiError && reason.status === 409) setError(/обновлено/.test(reason.message) ? reason.message : `${RENEWED_TEXT}. ${reason.message}`);
      else setError(reason instanceof Error ? reason.message : "Операция выдачи не выполнена");
    } finally {
      setBusy("");
    }
  };

  const cardProps = {
    lots, places, canEdit, canHandout, isAdmin,
    mutate,
    reload,
    portion: (list: FulfillmentRequest[]) => setPortionWin({ kind: "issue", ids: list.map((request) => request.id) }),
    giveBack: (request: FulfillmentRequest) => setReturnWin({ ids: [request.id] }),
    returnToStock: (request: FulfillmentRequest) => setStockWin({ ids: [request.id] }),
  };

  // issFilterRender_: the table keeps the stage presets with their counts; the archive splits into its two closings.
  const chips: StageChip[] = archive ? ARCHIVE.map((stage) => ({ label: stageLabel(stage), stages: [stage] })) : stageChips(stages ?? ALL_STAGES);
  // «Комплектация и выдача»: the chips of the table are the board's columns — one status name on the board and in the table.
  const columnTitle = (request: FulfillmentRequest) => { const place = columnOf(request, nowDay); return place ? COLUMNS.find((info) => info.id === place.column)?.title ?? "" : stageLabel(request.status); };
  const presets = mode === "all" && !archive
    ? COLUMNS.map((info) => ({ label: info.title, test: (request: FulfillmentRequest) => columnOf(request, nowDay)?.column === (info.id as ColumnId) }))
    : chips.map((chip) => ({
      label: chip.label,
      test: (request: FulfillmentRequest) => chip.stages.includes(request.status),
    }));

  const columns: DataColumn<FulfillmentRequest>[] = [
    { key: "number", title: "№", value: (request) => request.number, render: (request) => <strong>{request.number}</strong> },
    {
      key: "project",
      title: "Проект",
      value: (request) => projectOf(request),
      render: (request) => projectOf(request)
        ? <button type="button" className="link-button table-link" onClick={(event) => { event.stopPropagation(); openProject(projectOf(request)); }}>{projectOf(request)}</button>
        : "—",
    },
    { key: "purpose", title: "Назначение", value: (request) => purposeText(request.purpose), wrap: true, grow: true },
    { key: "requester", title: "Заявитель", value: (request) => request.requester },
    { key: "status", title: "Статус", value: (request) => mode === "all" && !archive ? columnTitle(request) : stateWord(request, nowDay), filter: true,
      render: (request) => mode === "all" && !archive
        ? <><StatusChip status={request.status}>{columnTitle(request)}</StatusChip>{request.kind === "extra" ? <StatusChip tone="warning">довыдача</StatusChip> : openExtraFor(request, requests) ? <StatusChip tone="warning">{`довыдача: ${extraPositions(openExtraFor(request, requests)!)} поз.`}</StatusChip> : null}</>
        : <RequestStatus request={request} /> },
    { key: "deadline", title: "Дедлайн", value: (request) => request.deadline ?? "", render: (request) => day(request.deadline) || "—" },
    // One helper for card, window and table: positions, not lines (a lot split does not count).
    { key: "count", title: "Позиций", numeric: true, value: (request) => positionStats(request.lines ?? []).total },
    // Закрытая и отменённая заявка ничего не ждёт: «—», а не остаток строк, которые уже не придут.
    { key: "waiting", title: "Ждут ГРН", numeric: true, value: (request) => { const row = kbRow(request); return row.waiting + row.absent; },
      render: (request) => { if (ARCHIVE.includes(request.status) || CLOSED_STATUSES.includes(request.status)) return "—"; const row = kbRow(request); return row.waiting + row.absent; } },
    ...(mode === "all" ? [{ key: "issued", title: "Выдано, шт", numeric: true, value: issuedOf,
        // Short in the cell («5/20 · закрыт») so the table fits 1366; the full text is in the hover (review of #1297).
        render: (request: FulfillmentRequest) => request.remainder_closed
          ? <span title={remainderClosedText(request)}>{request.pieces_issued ?? 0}/{request.remainder_closed.kb_quantity} · закрыт</span>
          : issuedOf(request) || "—" },
      // «Цех с» is the plan of a kit still to go out; the archive has none to plan, and at 1366 it pushed the table wider
      // than the screen (review of #1297).
      ...(archive ? [] : [{ key: "start", title: "Цех с", value: (request: FulfillmentRequest) => dayOnly(request.workshop_start?.planned_start), render: (request: FulfillmentRequest) => day(request.workshop_start?.planned_start) || "—" }])] : []),
  ];

  // The project card shows every active request of the project, on the board window and from the table alike.
  const activeOf = (name: string) => requests.filter((request) => projectOf(request) === name && !ARCHIVE.includes(request.status));
  // Прод 719К.2: отменённая КБ пропадала из карточки проекта без следа — в активной карточке она остаётся серой плашкой.
  const cancelledOf = (name: string) => archive ? [] : requests.filter((request) => projectOf(request) === name && request.status === "Отменена");

  // Проект из таблицы — то же окно набора, что у карточки доски.
  function openProject(name: string) {
    const first = activeOf(name)[0];
    if (first) setWin({ project: name, requestId: first.id });
  }

  function switchView(next: "tiles" | "table") {
    setView(next);
    saveView(next);
  }

  const boardOn = Boolean(mode) && !archive && view === "tiles";
  const boardCount = useMemo(() => {
    if (!mode) return 0;
    const now = shopNow();
    return visible.filter((request) => columnOf(request, now)).length;
  }, [mode, visible]);
  const emptyText = archive ? "В архиве пусто." : screen?.empty ?? "Заявок на выдачу нет. Они появятся из состава производственного комплекта.";

  /* Board actions. A card is a project in a column: its buttons either act on the requests of the card in one go
     (one confirmation, requests one after another, one reload) or open the project window on the right КБ. */
  async function eachRequest(list: FulfillmentRequest[], done: string, run: (request: FulfillmentRequest) => Promise<unknown>) {
    const finished: string[] = [];
    for (const request of list) {
      try {
        await run(request);
        finished.push(kbOf(request));
      } catch (reason) {
        // Some kits already moved: show them before the error says which one stopped.
        if (finished.length || (reason instanceof ApiError && reason.status === 409)) await reload();
        throw new Error(`${finished.length ? `${done}: ${finished.join(", ")}. ` : ""}${kbOf(request)}: ${reason instanceof Error ? reason.message : "не выполнено"}`);
      }
    }
    return { message: `${done}: ${finished.join(", ")}` };
  }
  const boardActions: BoardActions = {
    open: (card, options) => setWin({ project: card.project, requestId: card.requests[0].id, tab: options?.tab, issue: options?.issue }),
    complete: (card, list) => {
      if (!window.confirm(`Передать к выдаче: ${list.map(kbOf).join(", ")}\n\nКомплект собран полностью и перейдёт в «К выдаче». Отдать его в цех — кнопкой «Выдать в цех…».`)) return;
      void mutate(`batch:${card.id}`, () => eachRequest(list, "Переданы к выдаче", (request) => fulfillmentApi.complete(request.id, request.version)));
    },
    issuePicked: (card, list) => { if (list.length === 1) setIssuingId(list[0].id); else boardActions.open(card); },
    portion: (_card, list) => setPortionWin({ kind: "issue", ids: list.map((request) => request.id) }),
    closeRemainder: (_card, list) => setPortionWin({ kind: "close", ids: list.map((request) => request.id) }),
    confirmOver: (_card, list) => setPortionWin({ kind: "over", ids: list.map((request) => request.id) }),
    archive: () => { setWin(null); setArchive(true); },
    openRequest: (request) => setWin({ project: projectOf(request), requestId: request.id, tab: request.id }),
    giveBack: (_card, list) => setReturnWin({ ids: list.map((request) => request.id) }),
    returnToStock: (_card, list) => setStockWin({ ids: list.map((request) => request.id) }),
    // «Выдать в цех…» с карточки (обход 09.12, J4): одна КБ — сразу окно выдачи, а не окно заявки.
    issueWhole: (card, list) => { if (list.length === 1) setWholeId(list[0].id); else boardActions.open(card, { issue: true }); },
    // Скан ГРН в поле доски: партия встала в резерв — открыть проект, где её ждали; ответ с «отменить» — в окне.
    scanned: (result) => {
      const requestId = result.request_id || requests.find((request) => projectOf(request) === result.project)?.id;
      if (!result.project || !requestId) return false;
      setWin({ project: result.project, requestId, scan: result });
      return true;
    },
  };
  const stockRequests = stockWin ? stockWin.ids.map((id) => requests.find((request) => request.id === id)).filter((request): request is FulfillmentRequest => Boolean(request)) : [];
  const returnRequests = returnWin ? returnWin.ids.map((id) => requests.find((request) => request.id === id)).filter((request): request is FulfillmentRequest => Boolean(request)) : [];
  // Окна порций держат id заявок, свежие версии берутся из списка; исчезнувшая заявка из окна уходит сама.
  const portionRequests = portionWin ? portionWin.ids.map((id) => requests.find((request) => request.id === id)).filter((request): request is FulfillmentRequest => Boolean(request)) : [];
  const portionProps = {
    requests: portionRequests, close: () => setPortionWin(null),
    // The window stays open and shows the result itself; the page only toasts it and re-reads the list.
    done: (message: string) => { setError(""); setNotice(message); void reload(); },
    stale: () => void reload(),
  };

  const winRequest = win ? requests.find((request) => request.id === win.requestId) : undefined;
  // Карточка «Закрыто» — проект, у которого всё закрыто: окно показывает его закрытые заявки (довыдача, печать).
  const winActive = win?.project ? activeOf(win.project) : [];
  // Окно открытого проекта — все КБ заказа, и уже выданные («Готово») тоже: набор видит каждую КБ столбцом (владелец 10.12.2026).
  const winProject = win?.project
    ? requests.filter((request) => projectOf(request) === win.project && (winActive.includes(request) || request.status === "Готово"))
      // КБ по номеру (КБ2 перед КБ10), а не по времени создания заявки: столбцы и чипы — в одном порядке.
      .sort((a, b) => kbOf(a).localeCompare(kbOf(b), "ru", { numeric: true }))
    : winActive;
  const issuing = issuingId ? requests.find((request) => request.id === issuingId) : undefined;
  const whole = wholeId ? requests.find((request) => request.id === wholeId) : undefined;

  const projectWindow = Boolean(win && (win.project ? winProject.length > 0 : winRequest));
  const winHead = winProject.length === 1 ? winProject[0] : winProject.find((request) => request.id === win?.requestId) ?? winProject[0];
  const winDeadline = winProject.map((request) => request.deadline ?? "").filter(Boolean).sort()[0] ?? "";

  return (
    <section className="page">
      <header className="page-head">
        <h1>{screen?.title ?? "Выдача в цех"}</h1><span className="page-count">{boardOn ? boardCount : shown.length}</span>
        {mode && !archive && <div className="seg-tabs" role="tablist" aria-label="Вид экрана">
          <button type="button" role="tab" aria-selected={view === "tiles"} className={view === "tiles" ? "on" : undefined} onClick={() => switchView("tiles")}>Доска</button>
          <button type="button" role="tab" aria-selected={view === "table"} className={view === "table" ? "on" : undefined} onClick={() => switchView("table")}>Таблица</button>
        </div>}
        <div className="page-actions">
        {mode && <button className={archive ? "secondary small active" : "secondary small"} onClick={() => { setArchive(!archive); setWin(null); }}>{archive ? "Активные" : "Архив"}</button>}
        {canEdit && !archive && <button className="primary small" onClick={() => { setCreating((value) => !value); setFromCalc(false); }}>+ Заявка</button>}
        {canEdit && !archive && <button className="secondary small" onClick={() => { setFromCalc((value) => !value); setCreating(false); }}>Заявка по расчёту</button>}
        </div>
      </header>
      {!projectWindow && error && <div className="error-banner" role="alert"><FulfillmentErrorText text={error} /></div>}
      {!projectWindow && notice && <div className="fb-toast" role="status"><span aria-hidden="true">✓</span> {notice}</div>}
      {fromCalc && <PageWindow label="Заявка по расчёту" close={() => setFromCalc(false)} width={960}>
        <CalcRequestForm onClose={() => setFromCalc(false)} onCreated={async () => { setFromCalc(false); await reload(); }} /></PageWindow>}
      {creating && <PageWindow label="Новая заявка на комплектацию" close={() => setCreating(false)} width={960}>
        <CreateRequestForm lots={lots} onClose={() => setCreating(false)} onCreated={async () => { setCreating(false); await reload(); }} /></PageWindow>}
      {boardOn && mode && <FulfillmentBoard requests={visible} customers={customerList} customer={customer} onCustomer={setCustomer} loaded={loaded} busy={Boolean(busy)} canEdit={canEdit} canHandout={canHandout}
        initialQuery={query} reload={reload} {...boardActions} />}
      {!boardOn && <DataTable
        key={archive ? "archive" : "active"}
        rows={shown}
        columns={columns}
        rowKey={(request) => request.id}
        label={screen?.title ?? "Заявки на выдачу"}
        presets={presets}
        presetCountsFollowSearch
        groupBy={byProject ? (request) => projectOf(request) || "Без проекта" : undefined}
        // Найдено мало — «ничего нет» про запрос, а не про состав комплекта (прод: поиск «ПВАМ» отвечал «Заявок нет»).
        emptyText={!loaded ? "Загружаю…" : shown.length ? "По запросу ничего нет — сотрите слова или фильтры." : emptyText}
        searchText={(request) => (request.lines ?? []).flatMap((line) => [line.article, line.name, line.lot?.grn ?? ""])}
        exportName="komplektaciya"
        toolbar={<>
          {mode && <CustomerFilter customers={customerList} value={customer} onChange={setCustomer} />}
          <label className="check-inline"><input type="checkbox" checked={byProject} onChange={(event) => setByProject(event.target.checked)} /> По проектам</label>
        </>}
        onRowClick={(request) => boardActions.openRequest(request)}
      />}
      {win && (win.project ? winProject.length > 0 : Boolean(winRequest)) && <PageWindow label={win.project || winRequest!.number} close={() => setWin(null)}
        // Окно набора — по ширине своей таблицы, до 96 % экрана, без прокрутки вбок, пока есть место (PRINCIPLES «Ширина», 10.12).
        width={win.project ? "max-content" : 1280}>
        {/* Шапка окна по стандарту (PRINCIPLES 3): что и над чем слева, состояние и «×» справа. */}
        <div className="fb-window-head">
          {win.project ? <span className="fb-window-title"><strong>Набор · {win.project}{winProject.length === 1 ? ` · ${kbName(winHead!)}` : ""}</strong>
            {winProject.length === 1 && winHead?.kb_quantity != null && <span className="muted"><b>{winHead.kb_quantity} шт</b></span>}
            {winProject.length > 1 && <span className="muted">КБ {winProject.length}</span>}
            {winDeadline && <span className="fb-due" title="Срок заявки">срок {day(winDeadline).slice(0, 5)}</span>}</span>
            : <span className="fb-window-title"><strong>{kitTitle(winRequest!)}</strong></span>}
          <span className="fb-window-side">
            {win.project && winProject.length === 1 && winHead && <StatusChip status={winHead.status} title={stateWord(winHead)}>{stateWord(winHead)}</StatusChip>}
            <button type="button" className="fb-window-x" aria-label="Закрыть" title="Закрыть (Esc)" onClick={() => setWin(null)}>×</button>
          </span>
        </div>
        {error && <div className="error-banner" role="alert"><FulfillmentErrorText text={error} /></div>}
        {notice && <div className="success-banner" role="status">{notice}</div>}
        {win.project
          ? <ProjectPanel project={win.project} requests={winProject} cancelled={cancelledOf(win.project)} onClose={() => setWin(null)} inWindow
            initialTab={win.tab} openIssue={win.issue} initialScan={win.scan} busyId={busy} {...cardProps} />
          : <FulfillmentCard key={`${winRequest!.id}:${winRequest!.version}`} request={winRequest!} busy={busy === winRequest!.id} {...cardProps} />}
      </PageWindow>}
      {portionWin?.kind === "issue" && portionRequests.length > 0 && <PortionIssueWindow {...portionProps} />}
      {portionWin?.kind === "close" && portionRequests.length > 0 && <CloseRemainderWindow {...portionProps} />}
      {portionWin?.kind === "over" && portionRequests.length > 0 && <OverReportWindow {...portionProps} />}
      {returnWin && returnRequests.length > 0 && <ReturnWindow requests={returnRequests} close={() => setReturnWin(null)}
        done={(message) => { setError(""); setNotice(message); void reload(); }} stale={() => void reload()} />}
      {stockWin && stockRequests.length > 0 && <ReturnToStockWindow requests={stockRequests} close={() => setStockWin(null)}
        done={(message) => { setError(""); setNotice(message); void reload(); }} stale={() => void reload()} />}
      {whole && <IssueWholeWindow request={whole} place={whole.handout_place || DEFAULT_HANDOUT_PLACE} busy={busy === whole.id} close={() => setWholeId(null)}
        onIssue={(to) => { setWholeId(null); void mutate(whole.id, () => fulfillmentApi.issueBatch([{ id: whole.id, version: whole.version }], to)); }} />}
      {issuing && <IssuePickedWindow request={issuing} place={issuing.handout_place || DEFAULT_HANDOUT_PLACE} busy={busy === issuing.id} close={() => setIssuingId(null)}
        onIssue={(to) => { setIssuingId(null); void mutate(issuing.id, () => fulfillmentApi.issuePicked(issuing.id, issuing.version, to)); }} />}
    </section>
  );
}

type CardProps = {
  lots: FulfillmentLot[];
  places?: FulfillmentPlaces;
  canEdit: boolean;
  canHandout: boolean;
  isAdmin: boolean;
  mutate: Mutate;
  /** Перечитать заявки (после «Скан ГРН» в окне проекта). */
  reload?: () => void | Promise<void>;
  /** Окно «Комплект вернулся» на одной КБ (старые «КБ Выдана»). */
  giveBack?: (request: FulfillmentRequest) => void;
  /** Окно «Вернуть на склад» на одной КБ («Готово», «Выдана частично»). */
  returnToStock?: (request: FulfillmentRequest) => void;
  /** Окно «Выдать на N шт…» на КБ (окно набора и вкладка КБ предлагают его, пока что-то набрано на целые изделия). */
  portion?: (requests: FulfillmentRequest[]) => void;
};

/* portalIssueProject: requests are created one per КБ; the project card glues them on reading — «Весь заказ» (every
   position across the КБ, picked / needed per КБ) and a tab per КБ with the ordinary request card. */
function ProjectPanel({ project, requests, cancelled = [], onClose, busyId, inWindow = false, initialTab, openIssue = false, initialScan, reload, ...cardProps }: CardProps & {
  project: string;
  requests: FulfillmentRequest[];
  cancelled?: FulfillmentRequest[];
  onClose: () => void;
  busyId: string;
  /** Inside the board's window: the window has its own close, «← К заявкам» goes. */
  inWindow?: boolean;
  /** The request to open on (its КБ tab); «Весь заказ» otherwise. */
  initialTab?: string;
  /** Start with the «Выдать комплекты» chooser open. */
  openIssue?: boolean;
  /** Скан с доски, открывший окно: его ответ с «отменить» — в поле набора. */
  initialScan?: FulfillmentScanResult;
}) {
  const [tab, setTab] = useState(initialTab ?? "all");
  const current = requests.find((request) => request.id === tab);
  const positions = useMemo(() => {
    const groups = new Map<string, { article: string; name: string; links: string[]; unit: string; need: number; got: number; off: number; absent: number; remaining: number; kb: Map<string, { request: FulfillmentRequest; need: number; got: number; off: number; absent: number; remaining: number }> }>();
    for (const request of requests) {
      for (const line of request.lines ?? []) {
        const key = positionKey(line.article, line.name);
        if (!groups.has(key)) groups.set(key, { article: line.article, name: line.name, links: [], unit: line.unit, need: 0, got: 0, off: 0, absent: 0, remaining: 0, kb: new Map() });
        const group = groups.get(key)!;
        for (const link of line.links ?? []) if (!group.links.includes(link)) group.links.push(link);
        const off = isOffBook(line) ? Math.max(Number(line.requirement) - picked(line), 0) : 0;
        const open = closedLine(line) ? 0 : Math.max(Number(line.requirement) - picked(line), 0);
        const absent = absentMark(line) ? Number(line.requirement) : 0;
        group.need += Number(line.requirement);
        group.got += picked(line);
        group.off += off;
        group.absent += absent;
        group.remaining += open;
        const kb = group.kb.get(request.id) ?? { request, need: 0, got: 0, off: 0, absent: 0, remaining: 0 };
        kb.need += Number(line.requirement);
        kb.got += picked(line);
        kb.off += off;
        kb.absent += absent;
        kb.remaining += open;
        group.kb.set(request.id, kb);
      }
    }
    return [...groups.values()];
  }, [requests]);
  const round = (value: number) => Math.round(value * 100) / 100;
  const done = positions.filter((position) => round(position.got + position.off) >= round(position.need)).length;
  const canBulk = cardProps.canEdit;
  const versionKey = requests.map((request) => `${request.id}:${request.version}`).join(",");
  // Набор одной таблицей (обход 09.12): что нашёл сервер по каждой строке проекта; перечитывается с версиями заявок.
  const { found, error: foundError, retry: retryFound } = useFound(project, versionKey, canBulk);
  const foundByLine = useMemo(() => found ? new Map(found.positions.map((item) => [item.line_id, item])) : undefined, [found]);
  // Цвет чипа КБ — по худшей позиции этой КБ (те же правила, что у ячеек КБ в таблице набора).
  const chipStates = useMemo(() => kbGrid(found ? kitRows(found, requests) : [], requests).chips, [found, versionKey]);  // eslint-disable-line react-hooks/exhaustive-deps
  // «Выдать…» (owner 06.10.2026): the whole order or the КБ ticked, in one call; the chooser closes once it went through.
  const [choosing, setChoosing] = useState(openIssue);
  const canGive = cardProps.canHandout;
  const canIssue = canGive && requests.some(issuable);
  const issuableRequests = requests.filter(issuable);
  const issuableLines = issuableRequests.reduce((sum, request) => sum + positionStats(request.lines).total, 0);
  // «Выдать на N шт…»: КБ с количеством, у которой набрано на целые изделия — и из «Ждёт поставки» тоже (набрано всё, что есть).
  const portionList = canGive ? requests.filter(portionable) : [];
  const issueLabel = issuableRequests.length
    // Перечень КБ, а не «2 КБ» — «Выдать 2 КБ» читалось как «выдать КБ2» (владелец 12.10.2026).
    ? `Выдать: ${issuableRequests.length <= 4 ? issuableRequests.map(kbOf).join(", ") : `${issuableRequests.length} готовых КБ`} · ${issuableLines} поз.`
    : "Выдать комплекты";
  // Disabled, not hidden, when nothing is ready: the title says why — the first КБ that is not closed (issued КБ stay in
  // the window, sorted by number: «КБ1 — выдана» would not be the reason).
  const blocking = requests.find((request) => !CLOSED_STATUSES.includes(request.status)) ?? requests[0];
  const issueWhy = issuableRequests.length ? undefined
    : requests.length && requests.every((request) => CLOSED_STATUSES.includes(request.status)) ? "Все КБ проекта уже выданы"
    : `нечего выдавать${blocking ? `: ${requests.length > 1 ? `${kbOf(blocking)} — ` : ""}${notIssuable(blocking)}` : ""}`;
  // A КБ sent again after its cancel shows only its live request; one cancelled request per КБ is enough of a trace.
  const liveKbs = new Set(requests.map((request) => kbOf(request)));
  const gone = [...new Map(cancelled.filter((request) => !liveKbs.has(kbOf(request))).map((request) => [kbOf(request), request])).values()]
    .sort((a, b) => kbOf(a).localeCompare(kbOf(b), "ru", { numeric: true }));

  return <div className="panel fulfillment-project">
    <div className="procurement-title">
      <div>{!inWindow && <strong>Проект {project}</strong>}<small>КБ: {requests.length}{gone.length ? ` · отменено: ${gone.length}` : ""} · набрано {done} из {positions.length} поз. по заказу</small></div>
      <div className="fulfillment-head-actions">
        {!inWindow && <button className="secondary" onClick={onClose}>← К заявкам</button>}
      </div>
    </div>
    {choosing && canIssue && <IssueChooser
      project={project}
      requests={requests}
      busy={Boolean(busyId)}
      onCancel={() => setChoosing(false)}
      onIssue={(chosen, to) => void cardProps.mutate(`project:${project}`, async () => {
        const result = await fulfillmentApi.issueBatch(chosen.map((request) => ({ id: request.id, version: request.version })), to);
        setChoosing(false);
        return result;
      })}
    />}
    <div className="project-kb-bar">
    <div className="calendar-chips" role="tablist" aria-label="Заявки проекта">
      <button type="button" role="tab" aria-selected={tab === "all"} className={`calendar-chip${tab === "all" ? " active" : ""}`} onClick={() => setTab("all")}>Весь заказ</button>
      {requests.map((request) => {
        const { waiting: waitingPositions, absent } = positionStats(request.lines ?? []);
        const waiting = waitingPositions + absent;
        const state = chipStates.get(request.id) ?? "none";
        const text = `${kbColumnLabel(request)}${CLOSED_STATUSES.includes(request.status) ? " · закрыто" : waiting ? ` · ждут ${waiting}` : " ✓"}${absent ? ` (нет ${absent})` : ""}`;
        // Имя КБ — как в шапке её столбца; слово состояния — в имени вкладки для чтения с экрана (цвет — не единственный сигнал).
        return <button type="button" role="tab" key={request.id} aria-selected={tab === request.id} className={`calendar-chip kb-chip${tab === request.id ? " active" : ""}`}
          data-kb={state} title={`${kbOf(request)}: ${KB_STATE_WORDS[state]}`} aria-label={`${text} — ${KB_STATE_WORDS[state]}`} onClick={() => setTab(request.id)}>
          <i className="kb-dot" data-kb={state} aria-hidden="true" />{text}
        </button>;
      })}
      {gone.map((request) => <span key={request.id} className="calendar-chip chip-cancelled" title={`Заявка ${request.number} отменена — КБ можно отправить на комплектацию заново из карточки проекта`}>
        {kbOf(request)} · отменена · {request.number}
      </span>)}
    </div>
    {portionList.length > 0 && cardProps.portion && <button className="secondary project-issue-btn" aria-haspopup="dialog" disabled={Boolean(busyId)}
      title={`Набрано на ${portionList.map((request) => `${portionMax(request)} шт`).join(", ")} — остальное ждёт поставки`} onClick={() => cardProps.portion?.(portionList)}>Выдать на N шт…</button>}
    {canGive && <button className="primary project-issue-btn" aria-expanded={choosing && canIssue} disabled={!canIssue || Boolean(busyId)} title={issueWhy}
      aria-describedby={issueWhy ? `issue-why-${project}` : undefined} onClick={() => setChoosing((value) => !value)}>{issueLabel}</button>}
    {/* Почему «Выдать комплекты» недоступна — тут же, текстом (координатор RD3), а не только во всплывающей подсказке. */}
    {canGive && issueWhy && <span id={`issue-why-${project}`} className="project-issue-why muted">{issueWhy}</span>}
    </div>
    {current
      ? <FulfillmentCard key={`${current.id}:${current.version}`} request={current} busy={busyId === current.id} {...cardProps}
        foundPositions={foundByLine} />
      : canBulk
        ? found ? <KitTable project={project} requests={requests} found={found} lots={cardProps.lots} busy={Boolean(busyId)} canEdit={canBulk} initialScan={initialScan}
            run={(operation) => void cardProps.mutate(`project:${project}`, operation)} reload={reload} onCancel={inWindow ? onClose : undefined}
            onKb={setTab} />
          : foundError
            ? <div className="error-banner" role="alert"><FulfillmentErrorText text={foundError} /> <button type="button" className="secondary small" onClick={retryFound}>Повторить</button></div>
            : <div className="empty">Загружаю…</div>
        : <><KbLegend /><div className="table-wrap"><table className="grid wide"><thead><tr><th>Артикул КД</th><th>Наименование</th><th>По КБ (набрано / нужно)</th><th className="num">Нужно</th><th className="num">Набрано</th></tr></thead><tbody>
          {positions.map((position) => <tr key={`${position.article}|${position.name}`}>
            <td>{position.article || "—"}</td><td><strong>{position.name}</strong><ComponentLinks links={position.links} /></td>
            <td>{[...position.kb.values()].map((kb) => <button type="button" key={kb.request.id} className="secondary small" onClick={() => setTab(kb.request.id)}>{kbOf(kb.request)} {round(kb.got + kb.off)} / {round(kb.need)}{kb.off > 0 ? ` · ${round(kb.off)} не заведено` : ""}{kb.absent > 0 ? " · нет на складе" : ""}</button>)}</td>
            <td className="num">{round(position.need)} {position.unit}</td>
            <td className="num">{round(position.got + position.off)}{position.off > 0 && <small>из них {round(position.off)} есть, не заведено</small>}{position.absent > 0 && <small>{round(position.absent)} нет на складе</small>}</td>
          </tr>)}
          {!positions.length && <tr><td colSpan={5} className="empty">Позиций нет.</td></tr>}
        </tbody></table></div></>}
  </div>;
}

/* «Выдать…» on the order: a box per КБ — the fully picked ones ticked, the rest disabled with the reason — and what
   the ticked kits write off. «Выдать выбранные» is one call: the server issues all of them or none. */
function IssueChooser({ project, requests, busy, onCancel, onIssue }: {
  project: string;
  requests: FulfillmentRequest[];
  busy: boolean;
  onCancel: () => void;
  onIssue: (chosen: FulfillmentRequest[], receiver: FulfillmentReceiver) => void;
}) {
  const ordered = [...requests].sort((a, b) => kbOf(a).localeCompare(kbOf(b), "ru", { numeric: true }));
  const [picked, setPicked] = useState(() => new Set(ordered.filter(issuable).map((request) => request.id)));
  const chosen = ordered.filter((request) => picked.has(request.id) && issuable(request));
  const receiver = useReceiverChoice(chosen);
  const writeOff = new Map<string, { article: string; name: string; grn: string; place: string; qty: number; unit: string }>();
  let offBook = 0;
  for (const request of chosen) {
    for (const line of request.lines) {
      if (isOffBook(line)) { offBook += 1; continue; }
      if (!line.lot) continue;
      const key = `${line.lot.id}|${line.name}`;
      const item = writeOff.get(key) ?? { article: line.article, name: line.name, grn: `${line.lot.grn}${line.lot.package ? ` · ${line.lot.package}` : ""}`, place: line.lot.storage_location || "без места", qty: 0, unit: line.unit };
      item.qty = Math.round((item.qty + Number(line.reserved)) * 1000) / 1000;
      writeOff.set(key, item);
    }
  }
  const toggle = (id: string) => setPicked((current) => {
    const next = new Set(current);
    if (next.has(id)) next.delete(id); else next.add(id);
    return next;
  });

  return <div className="issue-chooser" role="group" aria-label={`Выдать комплекты проекта ${project}`}>
    <h3>Выдать комплекты</h3>
    <div className="table-wrap"><table className="grid wide"><thead><tr><th className="check" /><th>КБ</th><th>Заявка</th><th>Статус</th><th className="num">Позиций</th><th>Отправлена на выдачу</th><th>Примечание</th></tr></thead><tbody>
      {ordered.map((request) => {
        const can = issuable(request);
        return <tr key={request.id} className={can ? undefined : "muted-row"}>
          <td className="check"><input type="checkbox" aria-label={`Выдать ${kbOf(request)}`} disabled={!can || busy} checked={can && picked.has(request.id)} onChange={() => toggle(request.id)} /></td>
          <td><strong>{kbOf(request)}</strong></td>
          <td>{request.number}</td>
          <td><RequestStatus request={request} /></td>
          <td className="num">{positionStats(request.lines).total}</td>
          <td>{request.at_picked ? `${stamp(request.at_picked)}${request.handout_location ? ` · ${request.handout_location}` : ""}` : can ? `сейчас · ${request.handout_place || DEFAULT_HANDOUT_PLACE}` : "—"}</td>
          <td>{can ? "" : notIssuable(request)}</td>
        </tr>;
      })}
    </tbody></table></div>
    <details className="issue-writeoff" open>
      <summary>Спишется со склада: {writeOff.size} поз. по {chosen.length} КБ{offBook ? ` · без списания («есть, не заведено»): ${offBook}` : ""}</summary>
      {writeOff.size > 0 && <div className="table-wrap"><table className="grid wide"><thead><tr><th>Позиция</th><th>Партия</th><th>Место</th><th className="num">Спишется</th></tr></thead><tbody>
        {[...writeOff.values()].map((item) => <tr key={`${item.grn}|${item.name}`}><td className="text"><strong>{item.article || "—"}</strong><small>{item.name}</small></td><td>{item.grn}</td><td>{item.place}</td><td className="num">{item.qty} {item.unit}</td></tr>)}
      </tbody></table></div>}
    </details>
    <ReceiverSelect choice={receiver} />
    <div className="fulfillment-actions">
      <button className="secondary" onClick={onCancel}>Отмена</button>
      <button className="primary" disabled={busy || !chosen.length || !receiver.receiver} onClick={() => receiver.receiver && onIssue(chosen, receiver.receiver)}>{chosen.length ? `Выдать выбранные (${chosen.length})` : "Выдать выбранные"}</button>
    </div>
  </div>;
}

function FulfillmentCard({ request, lots, places, canEdit, canHandout, isAdmin, busy, mutate, giveBack, returnToStock, portion, foundPositions }: CardProps & {
  request: FulfillmentRequest;
  busy: boolean;
  /** «Найдено» проекта по строкам (окно проекта уже прочитало его); без него карточка читает своё. */
  foundPositions?: Map<string, FulfillmentFoundPosition>;
}) {
  const purposeText = usePurposeLabel();
  const [sending, setSending] = useState(false);
  const [adding, setAdding] = useState(false);
  const [issuingPicked, setIssuingPicked] = useState(false);
  const [issuingWhole, setIssuingWhole] = useState(false);
  const [printError, setPrintError] = useState("");
  const closed = [...CLOSED_STATUSES, "Отменена"].includes(request.status);
  const hasIssuedLines = request.lines.some((line) => Number(line.issued) > 0);
  const stats = positionStats(request.lines);
  const waiting = openLines(request);
  const canPick = canEdit && !closed && request.status !== "Готов к выдаче";
  // «Ждём поставки», а партия с тем же артикулом лежит на складе (обход 09.12): строка называет место и ГРН и берёт одним нажатием.
  // Вкладка КБ окна проекта отдаёт уже прочитанное «найдено» проекта: второй проход по складу после каждого действия не нужен.
  const ownFound = useRequestFound(request.id, String(request.version), !foundPositions && canPick && waiting.length > 0);
  const found = foundPositions ?? ownFound;
  // G1-T3: the server offers the last place used at the kit's site, else «Зона выдачи» — sending is one click.
  const offered = request.handout_place || DEFAULT_HANDOUT_PLACE;
  const meta: Array<[string, string]> = ([
    ["Дедлайн", day(request.deadline)],
    ["Создана", stamp(request.created_at)],
    ["Место выдачи", request.handout_location ?? ""],
    ["Место возврата", request.return_location ?? ""],
    ["Взята в работу", stamp(request.at_work)],
    ["Отправлена на выдачу", stamp(request.at_picked)],
    ["Выдана", stamp(request.at_issued)],
    ["Возвращена", stamp(request.at_returned)],
    ["Закрыта", stamp(request.at_closed)],
    ["Выдача", remainderClosedText(request)],
  ] as Array<[string, string]>).filter(([, value]) => value);

  const canPrint = useCanPrint();
  async function print(load: () => Promise<{ sheet: Parameters<typeof openPrintSheet>[0] }>) {
    setPrintError("");
    try {
      const { sheet } = await load();
      openPrintSheet(sheet);
    } catch (reason) {
      setPrintError(reason instanceof Error ? reason.message : "Не удалось сформировать бланк");
    }
  }

  // issMove_: every stage move is confirmed with what it does; handing out writes stock off and only a return undoes it.
  function move(status: string, hint: string, operation: () => Promise<unknown>) {
    if (window.confirm(`Заявка ${request.number} → ${status}\n\n${hint}`)) void mutate(request.id, operation);
  }

  function remove() {
    const sure = window.confirm(`Удалить заявку ${request.number}? Строки заявки исчезнут совсем — это не «Отменена», в архив она не уедет. Резерв вернётся складу.`);
    if (sure) void mutate(request.id, () => fulfillmentApi.remove(request.id));
  }

  return (
    <article className="panel fulfillment-card">
      <div className="procurement-title"><div><strong>{request.number}</strong><small>{purposeText(request.purpose)} · {request.requester}</small></div>
        <span className="fb-window-side"><RequestStatus request={request} />{request.status === PICKED && <StatusChip tone="neutral" title="Комплект собран, но на выдачу ещё не отправлен">не отправлен</StatusChip>}</span></div>
      {meta.length > 0 && <dl className="fulfillment-meta">{meta.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>}
      <p className="fulfillment-progress">Набрано {stats.done} из {stats.total} поз.{stats.waiting > 0 && !closed ? ` · ждут ГРН: ${stats.waiting}` : ""}{stats.absent > 0 && !closed ? ` · нет на складе: ${stats.absent}` : ""}</p>
      {request.shortfall && <details className="fulfillment-short"><summary>Недобор по составу</summary><div>{request.shortfall}</div></details>}
      <div className="table-wrap fulfillment-lines"><table className="grid wide"><thead><tr><th>Позиция</th><th className="num">Потребность</th><th className="num">Резерв</th><th className="num">Выдано</th><th>Партия</th><th>Место</th><th /></tr></thead><tbody>
        {request.lines.map((line) => <FulfillmentLineRow key={line.id} request={request} line={line} lots={lots} canEdit={canPick} busy={busy} mutate={mutate} found={found.get(line.id)} />)}
      </tbody></table></div>
      <div className="fulfillment-actions fulfillment-card-actions">
        {canPick && ["Новая", "Недоукомплектован"].includes(request.status) && !waiting.length && <button className="secondary" disabled={busy} onClick={() => move("К выдаче", "Комплект собран полностью и перейдёт в «К выдаче». Отдать его в цех — кнопкой «Выдать комплект…».", () => fulfillmentApi.complete(request.id, request.version))}>Передать к выдаче</button>}
        {canPick && request.status === "Укомплектован" && !sending && <>
          <span className="handout-offer">Место выдачи: <b>{offered}</b> <button className="link-button table-link" disabled={busy} onClick={() => setSending(true)}>Другое место</button></span>
          <button className="primary" disabled={busy} onClick={() => void mutate(request.id, () => fulfillmentApi.ready(request.id, request.version, offered))}>Отправить на выдачу</button>
        </>}
        {canHandout && issuable(request) && <button className="primary" disabled={busy} aria-haspopup="dialog" onClick={() => setIssuingWhole(true)}>Выдать в цех…</button>}
        {canHandout && portionable(request) && portion && <button className="secondary" disabled={busy} aria-haspopup="dialog" onClick={() => portion([request])}>Выдать на N шт…</button>}
        {canHandout && partlyIssuable(request) && <button className="secondary" disabled={busy} aria-haspopup="dialog" onClick={() => setIssuingPicked(true)}>Выдать набранное…</button>}
        {canHandout && returnable(request) && <button className="secondary" disabled={busy} aria-haspopup="dialog" onClick={() => returnToStock?.(request)}>Вернуть на склад…</button>}
        {canHandout && request.status === "КБ Выдана" && <><button className="secondary" disabled={busy} aria-haspopup="dialog" onClick={() => giveBack?.(request)}>Комплект вернулся…</button><button className="secondary" disabled={busy} onClick={() => move("Закрыто", "Заявка закроется и через 30 дней уйдёт в архив.", () => fulfillmentApi.close(request.id, request.version))}>Отметить «Закрыто»</button></>}
        {canEdit && request.status === "Готов к выдаче" && <button className="secondary" disabled={busy} title="Снять комплект с выдачи — это не возврат материала из цеха" onClick={() => move(returnTarget(request), `Комплект снимут с выдачи${request.handout_location ? ` (${request.handout_location})` : ""} и вернут в комплектацию. Это не возврат материала из цеха: со склада ничего не списано и ничего не двигается, резерв остаётся на партиях. Отменить заявку можно будет после этого.`,
          async () => { await fulfillmentApi.returnToKitting(request.id, request.version); return { message: `${kitTitle(request)}: комплект снят с выдачи и лежит в «К выдаче», не отправлен — место выдачи можно выбрать заново.` }; })}>Вернуть в комплектацию</button>}
        {canEdit && request.kind !== "extra" && CLOSED_STATUSES.includes(request.status) && !adding && <button className="secondary" disabled={busy} onClick={() => setAdding(true)}>Довыдать</button>}
        {canPrint && <button className="secondary" onClick={() => void print(() => fulfillmentApi.printSheet(request.id))}>Печать заявки</button>}
        {canPrint && hasIssuedLines && <button className="secondary" onClick={() => void print(() => fulfillmentApi.returnSheet(request.id))}>Печать листа возврата</button>}
        {(canEdit && !closed && request.status !== "Готов к выдаче") || isAdmin ? <span className="fulfillment-danger-group">
          {canEdit && !closed && request.status !== "Готов к выдаче" && <button className="secondary danger" disabled={busy} onClick={() => move("Отменена", cancelHint(request), () => fulfillmentApi.cancel(request.id, request.version))}>Отменить заявку</button>}
          {isAdmin && <button className="secondary danger" disabled={busy} onClick={remove}>Удалить заявку</button>}
        </span> : null}
      </div>
      {sending && <HandoutPlaceForm request={request} places={places} offered={offered} busy={busy} mutate={mutate} onCancel={() => setSending(false)} />}
      {adding && <ExtraIssueForm request={request} busy={busy} mutate={mutate} onClose={() => setAdding(false)} />}
      {issuingPicked && <IssuePickedWindow request={request} place={offered} busy={busy} close={() => setIssuingPicked(false)}
        onIssue={(to) => { setIssuingPicked(false); void mutate(request.id, () => fulfillmentApi.issuePicked(request.id, request.version, to)); }} />}
      {issuingWhole && <IssueWholeWindow request={request} place={offered} busy={busy} close={() => setIssuingWhole(false)}
        onIssue={(to) => { setIssuingWhole(false); void mutate(request.id, () => fulfillmentApi.issueBatch([{ id: request.id, version: request.version }], to)); }} />}
      {printError && <div className="error-banner" role="alert">{printError}</div>}
      {canHandout && request.status === "КБ Возвращена" && <ReturnPanel request={request} busy={busy} run={(operation) => void mutate(request.id, operation)} />}
    </article>
  );
}

/* «Довыдать» (owner, 10.10.2026): the kit went out exactly to the need; what the shop lacks is handed out on top as a
   «Довыдача» request — the positions of the kit with the quantity to add and the reason. It waits for lots as a new one. */
function ExtraIssueForm({ request, busy, mutate, onClose }: {
  request: FulfillmentRequest;
  busy: boolean;
  mutate: Mutate;
  onClose: () => void;
}) {
  const positions = [...new Map(request.lines.map((line) => [`${line.article}|${line.name}|${line.unit}`, line])).values()];
  const [quantities, setQuantities] = useState<Record<string, string>>({});
  const [reason, setReason] = useState("");
  const key = useRef(crypto.randomUUID());
  const chosen = positions
    .map((line) => ({ line, quantity: String(quantities[line.id] ?? "").replace(",", ".").trim() }))
    .filter((item) => Number(item.quantity) > 0);
  const ready = Boolean(reason.trim()) && chosen.length > 0;
  function submit() {
    if (!ready) return;
    void mutate(request.id, async () => {
      const result = await fulfillmentApi.extra(request.id, {
        reason: reason.trim(),
        lines: chosen.map(({ line, quantity }) => ({ article: line.article, name: line.name, unit: line.unit, quantity })),
      }, key.current);
      key.current = crypto.randomUUID();
      onClose();
      return { message: `Довыдача ${result.request.number} создана: ${chosen.length} поз. — привяжите ГРН и выдайте.` };
    });
  }
  return <div className="return-form extra-issue" role="group" aria-label={`Довыдать по ${request.number}`}>
    <h3>Довыдать по {request.number}</h3>
    <div className="table-wrap"><table className="grid wide"><thead><tr><th>Позиция</th><th className="num">По комплекту</th><th className="num">Довыдать</th></tr></thead><tbody>
      {positions.map((line) => <tr key={line.id}>
        <td className="text"><strong>{line.article || "—"}</strong><small>{line.name}</small></td>
        <td className="num">{line.requirement} {line.unit}</td>
        <td className="num"><input aria-label={`Довыдать ${line.name || line.article}`} inputMode="decimal" value={quantities[line.id] ?? ""} onChange={(event) => setQuantities((current) => ({ ...current, [line.id]: event.target.value }))} /> {line.unit}</td>
      </tr>)}
    </tbody></table></div>
    <label>Причина<AutoTextarea aria-label="Причина довыдачи" maxLength={200} value={reason} placeholder="брак при опрессовке, не хватило провода…" onChange={setReason} /></label>
    <div className="fulfillment-actions">
      <button className="secondary" onClick={onClose}>Отмена</button>
      <button className="primary" disabled={busy || !ready} onClick={submit}>{chosen.length ? `Создать довыдачу (${chosen.length} поз.)` : "Создать довыдачу"}</button>
    </div>
  </div>;
}

/* «Выдать набранное…» (owner 17.11.2026): what goes out now — the picked lines, written off their ГРН like any issue —
   and what moves to a new «Довыдача» of the same КБ with its remaining need and marks. One call; the server checks. */
function IssuePickedWindow({ request, place, busy, close, onIssue }: {
  request: FulfillmentRequest;
  place: string;
  busy: boolean;
  close: () => void;
  onIssue: (receiver: FulfillmentReceiver) => void;
}) {
  const receiver = useReceiverChoice([request]);
  const given = request.lines.filter(coveredLine);
  const moved = request.lines.filter((line) => !coveredLine(line));
  const writtenOff = given.filter((line) => !isOffBook(line)).length;
  const state = (line: FulfillmentLine) => absentMark(line) !== null ? "нет на складе"
    : line.lot && Number(line.reserved) > 0 ? `резерв ${line.reserved} на ГРН ${line.lot.grn}` : "ждёт ГРН";
  return <PageWindow label={`Выдать набранное · ${request.number}`} close={close} width={900}>
    <div className="panel issue-picked">
      <header className="page-head"><h2>Выдать набранное · {request.number}</h2>
        <button type="button" className="fb-window-x" aria-label="Закрыть" title="Закрыть (Esc)" onClick={close}>×</button></header>
      <p className="muted">Набранное уйдёт на выдачу (место: {place}), сразу будет выдано и спишется со склада, заявка станет «Закрыто». Остальное уйдёт в новую довыдачу этой КБ и будет ждать ГРН.</p>
      <h3>Выдаётся сейчас: {given.length} поз.{writtenOff < given.length ? ` · без списания («есть, не заведено»): ${given.length - writtenOff}` : ""}</h3>
      <div className="table-wrap"><table className="grid wide" aria-label="Выдаётся сейчас"><thead><tr><th>Артикул</th><th>Наименование</th><th className="num">Количество</th><th>Ед.</th><th>Партия (ГРН)</th></tr></thead><tbody>
        {given.map((line) => <tr key={line.id}>
          <td>{line.article || "—"}</td><td>{line.name}</td>
          <td className="num">{isOffBook(line) ? line.requirement : line.reserved}</td><td>{line.unit}</td>
          <td>{line.lot ? `${line.lot.grn}${line.lot.package ? ` · ${line.lot.package}` : ""}` : "есть, не заведено"}</td>
        </tr>)}
      </tbody></table></div>
      <h3>В довыдачу: {moved.length} поз.</h3>
      <div className="table-wrap"><table className="grid wide" aria-label="В довыдачу"><thead><tr><th>Артикул</th><th>Наименование</th><th className="num">Осталось</th><th>Ед.</th><th>Отметка</th></tr></thead><tbody>
        {moved.map((line) => <tr key={line.id}>
          <td>{line.article || "—"}</td><td>{line.name}</td>
          <td className="num">{line.requirement}</td><td>{line.unit}</td><td>{state(line)}</td>
        </tr>)}
      </tbody></table></div>
      <ReceiverSelect choice={receiver} />
      <div className="fulfillment-actions">
        <button type="button" className="secondary" onClick={close}>Отмена</button>
        <button type="button" className="primary" disabled={busy || !receiver.receiver} onClick={() => receiver.receiver && onIssue(receiver.receiver)}>Выдать набранное ({given.length} поз.)</button>
      </div>
    </div>
  </PageWindow>;
}

/* «Выдать комплект…» на карточке одной КБ: кто получил и что спишется; заявка становится «Закрыто». */
function IssueWholeWindow({ request, place, busy, close, onIssue }: {
  request: FulfillmentRequest;
  place: string;
  busy: boolean;
  close: () => void;
  onIssue: (receiver: FulfillmentReceiver) => void;
}) {
  const receiver = useReceiverChoice([request]);
  // Окно выдачи как образец «Выдать на N шт» (обход 09.12): кому, что спишется; «Отмена» слева от главной кнопки, «×» в шапке.
  const title = `Выдать в цех · ${projectOf(request) ? `${projectOf(request)} · ${kbOf(request)}` : purposeTitle(request)}`;
  const writeOff = request.lines.filter((line) => line.lot && Number(line.reserved) > 0)
    .sort((a, b) => (a.lot!.storage_location || "").localeCompare(b.lot!.storage_location || "", "ru", { numeric: true }));
  const offBook = request.lines.filter(isOffBook).length;
  return <PageWindow label={title} close={close} width={560}>
    <div className="panel issue-picked">
      <header className="page-head"><h2>{title}</h2>
        <button type="button" className="fb-window-x" aria-label="Закрыть" title="Закрыть (Esc)" onClick={close}>×</button></header>
      <p className="muted">{request.status === "Укомплектован" ? `Комплект уйдёт на выдачу (место: ${place}) и сразу будет выдан. ` : ""}Количество спишется со склада, заявка станет «Закрыто». Отменить можно только возвратом на склад.</p>
      <div className="table-wrap"><table className="grid wide" aria-label="Спишется со склада"><thead><tr><th>Место</th><th>Позиция</th><th>ГРН</th><th className="num">Спишется</th></tr></thead><tbody>
        {writeOff.map((line) => <tr key={line.id}><td>{line.lot!.storage_location || "—"}</td><td>{line.name}</td><td>{line.lot!.grn}</td><td className="num">{line.reserved} {line.unit}</td></tr>)}
        {offBook > 0 && <tr><td colSpan={4} className="muted">без списания («есть, не заведено»): {offBook} поз.</td></tr>}
      </tbody></table></div>
      <ReceiverSelect choice={receiver} />
      <div className="fulfillment-actions fb-actions-right">
        <button type="button" className="secondary" onClick={close}>Отмена</button>
        <button type="button" className="primary" disabled={busy || !receiver.receiver} onClick={() => receiver.receiver && onIssue(receiver.receiver)}>Выдать в цех</button>
      </div>
    </div>
  </PageWindow>;
}

/* «Вернуть в комплектацию»: a kit whose lines are all closed goes back «Укомплектован», otherwise «Недоукомплектован». */
function returnTarget(request: FulfillmentRequest) {
  return openLines(request).length ? "Недоукомплектован" : "Укомплектован";
}

/* What «Отменить заявку» gives back: every lot reserve of the kit, named, so nobody cancels a picked kit blind. */
export function cancelHint(request: FulfillmentRequest) {
  const held = request.lines.filter((line) => line.lot && Number(line.reserved) > 0);
  const kb = projectOf(request) ? ` ${kbOf(request)} проекта ${projectOf(request)}` : "";
  const lot = (line: FulfillmentLine) => `${line.lot!.grn}${line.lot!.package ? ` · ${line.lot!.package}` : ""}`;
  const rows = held.slice(0, 12).map((line) => `· ${line.name || line.article} — ${line.reserved} ${line.unit} (${lot(line)})`);
  if (held.length > 12) rows.push(`… и ещё ${held.length - 12}`);
  const released = held.length ? [`Освободится резерв ${held.length} поз.:`, ...rows].join("\n") : "Резерва на партиях у заявки нет.";
  return `${released}\n\nЗаявка${kb} уйдёт в архив «Отменена»; КБ можно будет отправить на комплектацию заново.`;
}

/* «Отправить на выдачу» offers this place when the server sends none (same default as the backend). */
const DEFAULT_HANDOUT_PLACE = "Зона выдачи";
/* placeCode_ «12C7» / «12C7B» → its rack fields, so the offered rack address opens already picked. */
const PLACE_CODE = /^(\d{1,2})([A-Z])(\d{1,3})([A-Z]?)$/;

/* issSendToHandout_: the kit lies on a warehouse shelf, so the place is a rack address (rack / shelf / № / cell →
   placeCode_ on the server). Free text stays as a fallback for a place outside the layout. Opens with the offered
   place filled in: a rack code in the rack fields, anything else as text. */
function HandoutPlaceForm({ request, places, offered, busy, mutate, onCancel }: {
  request: FulfillmentRequest;
  places?: FulfillmentPlaces;
  offered: string;
  busy: boolean;
  mutate: Mutate;
  onCancel: () => void;
}) {
  const offeredCode = places ? PLACE_CODE.exec(offered) : null;
  const [rack, setRack] = useState(offeredCode?.[1] ?? "");
  const [shelf, setShelf] = useState(offeredCode?.[2] ?? "");
  const [num, setNum] = useState(offeredCode?.[3] ?? "");
  const [slot, setSlot] = useState(offeredCode?.[4] ?? "");
  const [text, setText] = useState(offeredCode ? "" : offered);
  const letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ";
  const shelvesIn = rack && places ? places.per_rack[rack] ?? places.shelves : 0;
  const address = rack || shelf || num || slot;
  const code = rack && shelf && Number(num) >= 1 ? `${rack}${shelf}${Number(num)}${slot}` : "";
  const ready = address ? Boolean(code) : Boolean(text.trim());

  function send() {
    const place = address ? { rack, shelf, num, slot } : text.trim();
    void mutate(request.id, () => fulfillmentApi.ready(request.id, request.version, place));
  }

  return <div className="return-form handout-place">
    <h3>Отправить на выдачу</h3>
    <p>Укажи, куда положен комплект: заявитель и мастера площадки получат уведомление с этим адресом, и заявка встанет в «К выдаче» на этом месте.</p>
    {places && <div className="return-line">
      <label>Стеллаж<select aria-label="Стеллаж" value={rack} onChange={(event) => { setRack(event.target.value); setShelf(""); }}><option value="">—</option>{Array.from({ length: places.racks }, (_, index) => String(index + 1)).map((value) => <option key={value}>{value}</option>)}</select></label>
      <label>Полка<select aria-label="Полка" value={shelf} onChange={(event) => setShelf(event.target.value)}><option value="">—</option>{letters.slice(0, shelvesIn).split("").map((value) => <option key={value}>{value}</option>)}</select></label>
      <label>№ на полке<input aria-label="№ на полке" type="number" min="1" step="1" value={num} onChange={(event) => setNum(event.target.value)} /></label>
      <label>Ячейка<select aria-label="Ячейка" value={slot} onChange={(event) => setSlot(event.target.value)}><option value="">—</option>{(places.slots || letters).split("").map((value) => <option key={value}>{value}</option>)}</select></label>
      <span>Адрес: <b>{code || "—"}</b></span>
    </div>}
    <label>{places ? "Или место текстом" : "Место выдачи"}<input aria-label="Место выдачи текстом" value={text} disabled={Boolean(address)} onChange={(event) => setText(event.target.value)} /></label>
    <div className="fulfillment-actions">
      <button className="secondary" onClick={onCancel}>Отмена</button>
      <button className="primary" disabled={busy || !ready} onClick={send}>Отправить</button>
    </div>
  </div>;
}

function FulfillmentLineRow({ request, line, lots, canEdit, busy, mutate, found }: {
  request: FulfillmentRequest;
  line: FulfillmentLine;
  lots: FulfillmentLot[];
  canEdit: boolean;
  busy: boolean;
  mutate: Mutate;
  /** Что сервер нашёл на складе для этой строки (`/issues/{id}/found`). */
  found?: FulfillmentFoundPosition;
}) {
  const [picking, setPicking] = useState(false);
  const [asking, setAsking] = useState<HTMLElement | null>(null);
  const [fixing, setFixing] = useState(false);
  const actions = useRef<HTMLSpanElement>(null);
  const off = isOffBook(line);
  const absent = absentMark(line);
  const here = !line.lot && !off && !absent && found?.group === "found" ? found.lots[0] : undefined;
  const lookalike = !line.lot && !off && !absent && found?.group === "similar" ? found : undefined;
  // «Взять»: та же команда, что «Взять отмеченные» в окне проекта — сервер берёт точные партии или пишет, почему нет.
  const take = () => void mutate(request.id, () => fulfillmentApi.takeLines([{ request_id: request.id, line_id: line.id }], { [request.id]: request.version }));
  return <>
    <tr>
      <td className="text"><strong>{line.name}</strong><small>{line.article || "—"}</small><ComponentLinks links={line.links} /></td>
      <td className="num">{line.requirement} {line.unit}</td><td className="num">{line.reserved} {line.unit}</td><td className="num">{line.issued} {line.unit}</td>
      <td>{line.lot ? `${line.lot.grn}${line.lot.package ? ` · ${line.lot.package}` : ""}`
        : off ? <StatusChip tone="neutral">есть, не заведено</StatusChip>
          : absent ? <span className="absent-mark"><StatusChip tone="danger">нет на складе</StatusChip><small>{[absent.by, stamp(absent.at)].filter(Boolean).join(" · ")}</small></span>
            : here ? <span className="stock-here">есть на складе: <b>{[here.warehouse, here.place || "без места"].filter(Boolean).join(" ")}</b>, {here.grn}{found!.lots.length > 1 ? ` и ещё ${found!.lots.length - 1}` : ""}</span>
              : request.status === "Отменена" ? <span className="muted">отменена</span>
              : <>Ждём поставки{lookalike && <small className="stock-lookalike">на складе похожее: {lookalike.lots[0]?.grn}{lookalike.note ? ` · ${lookalike.note}` : ""}</small>}</>}</td>
      <td>{line.lot ? line.lot.storage_location || "без места" : "—"}</td>
      <td>{canEdit && Number(line.issued) <= 0 && (line.lot
        ? <button className="link-button table-link" disabled={busy} onClick={() => void mutate(request.id, () => fulfillmentApi.unbind(request.id, line.id, request.version))}>Снять резерв</button>
        : off
          ? <button className="link-button table-link" disabled={busy} onClick={() => void mutate(request.id, () => bulkApi.offBook(request.id, line.id, request.version, false))}>Снять отметку</button>
          : absent
            ? <button className="link-button table-link" disabled={busy} onClick={() => void mutate(request.id, () => bulkApi.absent(request.id, line.id, request.version, false))}>Снять отметку</button>
            : here
              // Деталь лежит на складе: одно действие «Взять», редкое — в «⋯» (PRINCIPLES 4, design-critique RD3).
              ? <span className="line-take" ref={actions}>
                <button className="primary small" disabled={busy} aria-label={`Взять ${here.grn} · ${here.place || "без места"}`} onClick={take}>Взять {here.grn}</button>
                <CardMenu label={line.name} items={[
                  { label: "Другой ГРН…", run: () => setPicking(true) },
                  { label: "Есть, не заведено…", run: () => setAsking(actions.current?.querySelector<HTMLElement>(".board-menu-btn") ?? null) },
                  { label: "Нет на складе", run: () => void mutate(request.id, () => bulkApi.absent(request.id, line.id, request.version, true)) },
                  ...(canCorrectUnit(line) ? [{ label: "Исправить единицу позиции…", run: () => setFixing(true) }] : []),
                ]} />
                {asking && <OffBookQtyPopover anchor={asking} name={line.name} unit={line.unit} max={Number(line.requirement)} busy={busy} onCancel={() => setAsking(null)}
                  onConfirm={(quantity) => { setAsking(null); void mutate(request.id, () => bulkApi.offBook(request.id, line.id, request.version, true, quantity)); }} />}
              </span>
              : <>
            <button className="secondary small" disabled={busy} aria-expanded={picking} onClick={() => setPicking((value) => !value)}>Выбрать ГРН</button>{" "}
            <button className="secondary small" disabled={busy} aria-haspopup="dialog" aria-expanded={Boolean(asking)} title="Деталь физически есть, но ещё не заведена на склад: строка закроется без списания"
              onClick={(event) => { const anchor = event.currentTarget; setAsking((at) => at ? null : anchor); }}>Есть, не заведено</button>{" "}
            {asking && <OffBookQtyPopover anchor={asking} name={line.name} unit={line.unit} max={Number(line.requirement)} busy={busy} onCancel={() => setAsking(null)}
              onConfirm={(quantity) => { setAsking(null); void mutate(request.id, () => bulkApi.offBook(request.id, line.id, request.version, true, quantity)); }} />}
            <button className="secondary small" disabled={busy} title="Детали физически нет на складе: строка останется недобором, снабжение получит уведомление" onClick={() => void mutate(request.id, () => bulkApi.absent(request.id, line.id, request.version, true))}>Нет на складе</button>
          </>)}
        {canEdit && !here && canCorrectUnit(line) && <div className="unit-fix-link"><button className="link-button table-link" disabled={busy} aria-haspopup="dialog" onClick={() => setFixing(true)}>Исправить единицу позиции</button></div>}
        {fixing && <CorrectUnitWindow request={request} line={line} project={projectOf(request)} close={() => setFixing(false)}
          done={(message) => void mutate(request.id, async () => ({ message }))} />}</td>
    </tr>
    {picking && !line.lot && <tr className="detail"><td colSpan={7}>
      <LotPicker line={line} lots={lots} busy={busy} onPick={(lotId) => void mutate(request.id, () => fulfillmentApi.bind(request.id, line.id, request.version, lotId))} />
    </td></tr>}
  </>;
}

/* stockPick_ / portalIssueStock: the whole warehouse with a balance, searched by words (stockPickMatch_: наименование,
   ГРН, пакет, место, склад, единица). The first opening is already filtered by the position's name — usually what is
   needed is on screen at once; if not, the person erases the words and searches their own way. */
export function LotPicker({ line, lots, busy, onPick, suggested = [], reason = "" }: {
  line: FulfillmentLine;
  lots: FulfillmentLot[];
  busy: boolean;
  onPick: (lotId: string) => void;
  /** Партии, которые сервер нашёл для строки («похоже»): первыми и с причиной совпадения, поиск — запасной путь. */
  suggested?: FulfillmentFoundLot[];
  /** Почему строку надо выбрать глазами: «не хватает: есть 10 шт», «тот же артикул КД, наименование другое — проверьте». */
  reason?: string;
}) {
  const [query, setQuery] = useState(searchSeed(line.name, line.article));
  const offered = new Map(suggested.map((lot, index) => [lot.lot_id, { lot, index }]));
  const found = lots.filter((lot) => offered.has(lot.id) || matchesWords([lot.article, lot.name, lot.grn, lot.package, lot.storage_location, lot.warehouse, lot.unit], query))
    .sort((a, b) => (offered.get(a.id)?.index ?? 1e9) - (offered.get(b.id)?.index ?? 1e9));
  const need = Number(line.requirement);
  return <div className="lot-picker">
    {reason && <p className="page-sub">{reason}</p>}
    <input className="search" type="search" aria-label={`Поиск партии для ${line.name}`} placeholder="поиск: вилка usb · 3B4 · ГРН-2026 …" value={query} onChange={(event) => setQuery(event.target.value)} />
    {!found.length && <div className="empty">{lots.length ? `По запросу ничего нет. Сотри слова — покажется весь склад (${lots.length} строк).` : "На складе нет ни одной строки с остатком."}</div>}
    {found.length > 0 && <table className="grid lot-grid"><thead><tr><th>Наименование</th><th>ГРН</th><th className="num">Доступно</th><th /></tr></thead><tbody>
      {found.slice(0, 300).map((lot) => {
        const low = need > 0 && Number(lot.available) < need;
        const other = unitConflict(lot.unit, line.unit);  // known before choosing, not refused after
        const hint = offered.get(lot.id)?.lot;
        return <tr key={lot.id} className={other ? "lot-other-unit" : undefined}>
          <td className="text"><strong>{lot.article || "—"}</strong> <span>{lot.name}</span><small>{lot.storage_location || "без места"}</small>
            {hint && <small className="cand-tag">найдено для строки · {matchLabelText(hint.match) || "похоже"}</small>}</td>
          <td>{lot.grn}<small>{lot.warehouse}{lot.package ? ` · пакет ${lot.package}` : ""}</small></td>
          <td className="num lot-avail">{formatQty(lot.available, lot.unit)}{other ? <small>другая единица</small> : low && <small>меньше нужного</small>}</td>
          <td><button className="secondary small" disabled={busy || other} title={other ? `Партия в ${lot.unit}, потребность в ${line.unit}` : undefined} aria-label={`Выбрать ${lot.grn}`} onClick={() => onPick(lot.id)}>Выбрать</button></td>
        </tr>;
      })}
    </tbody></table>}
    {found.length > 300 && <p className="page-sub">Показаны первые 300 из {found.length} — уточни поиск.</p>}
  </div>;
}

/** FIFO order of warehouse lots: the older receipt first. ERP keeps no receipt date on a lot, the ГРН is issued in
    order («FRX.26.0000012»: year, then number), so it stands in for the order of the SUPPLYMAP sheet rows. */
export function fifoOrder(a: FulfillmentLot, b: FulfillmentLot) {
  const key = (lot: FulfillmentLot) => {
    const match = /(\d{2})\.(\d+)$/.exec(lot.grn);
    return match ? [Number(match[1]), Number(match[2])] : [Number.MAX_SAFE_INTEGER, 0];
  };
  const [yearA, numberA] = key(a);
  const [yearB, numberB] = key(b);
  return yearA - yearB || numberA - numberB || a.grn.localeCompare(b.grn) || a.package.localeCompare(b.package, "ru", { numeric: true });
}

/** SUPPLYMAP fifoPick_: from the first delivery to the last until the nominal quantity is reached. */
export function fifoPick(rows: Array<{ lot: FulfillmentLot; free: number }>, need: number) {
  let rest = need;
  const picks: Array<{ lot: FulfillmentLot; qty: number }> = [];
  if (!(need > 0)) return { picks, short: 0 };
  for (const row of rows) {
    if (rest <= 0.0001) break;
    if (!(row.free > 0)) continue;
    const take = Math.min(row.free, rest);
    picks.push({ lot: row.lot, qty: Math.round(take * 100) / 100 });
    rest = Math.round((rest - take) * 100) / 100;
  }
  return { picks, short: Math.max(rest, 0) };
}

/* Ручная заявка (SUPPLYMAP IssueForm.html → queueIssueRequest → issueCreateTasks_): назначение, дедлайн, склад; поиск
   по складу даёт наименования с доступным остатком, количество подбирается FIFO по партиям этого наименования,
   нехватка остаётся в заявке строкой без партии — «ждёт поставки». «Оформить» шлёт выбранные партии и эти строки:
   сервер резервирует партии по свежему остатку. Idempotency-Key живёт на форму: повтор отправки не плодит дубль. */
type Short = { key: string; article: string; name: string; unit: string; qty: number };

/** «5,5» и «5.5» — одно число; пусто и не число — NaN. */
const decimalOf = (text: string) => (text.trim() ? Number(text.replace(/\s/g, "").replace(",", ".")) : Number.NaN);

function CreateRequestForm({ lots, onClose, onCreated }: { lots: FulfillmentLot[]; onClose: () => void; onCreated: () => Promise<void> }) {
  const key = useRef(crypto.randomUUID());
  // WAREHOUSE_STOCK_SHEETS order: ЦАР, ЖУК; any other warehouse after them.
  const warehouses = [...new Set(["ЦАР", "ЖУК", ...lots.map((lot) => lot.warehouse)])].filter((name) => lots.some((lot) => lot.warehouse === name));
  const [purpose, setPurpose] = useState("");
  const [deadline, setDeadline] = useState("");
  const [warehouse, setWarehouse] = useState(warehouses[0] ?? "");
  const [query, setQuery] = useState("");
  const [chosen, setChosen] = useState<string | null>(null);
  const [quantity, setQuantity] = useState("");
  const [added, setAdded] = useState<Array<{ lot: FulfillmentLot; qty: number }>>([]);
  const [shorts, setShorts] = useState<Short[]>([]);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const norm = (value: string) => value.toLocaleLowerCase("ru").replace(/ё/g, "е").trim();
  // Позиция списка — артикул + наименование + единица (имя первым: артикул один на несколько проводов не годится в заголовок).
  const itemKey = (lot: FulfillmentLot) => `${norm(lot.article ?? "")}|${norm(lot.name)}|${norm(lot.unit)}`;
  const taken = (lot: FulfillmentLot) => added.filter((pick) => pick.lot.id === lot.id).reduce((sum, pick) => sum + pick.qty, 0);
  const free = (lot: FulfillmentLot) => Math.round((Number(lot.available) - taken(lot)) * 100) / 100;
  const here = lots.filter((lot) => lot.warehouse === (warehouse || warehouses[0]));
  const amount = decimalOf(quantity);
  const names = (() => {
    const wanted = norm(query);
    const byKey = new Map<string, { key: string; name: string; article: string; unit: string; avail: number }>();
    for (const lot of here) {
      if (wanted && !norm(lot.article ?? "").includes(wanted) && !norm(lot.name).includes(wanted) && !norm(lot.grn).includes(wanted)) continue;
      const item = byKey.get(itemKey(lot)) ?? { key: itemKey(lot), name: lot.name || lot.article || "—", article: lot.article ?? "", unit: lot.unit, avail: 0 };
      item.avail = Math.round((item.avail + free(lot)) * 100) / 100;
      byKey.set(item.key, item);
    }
    return [...byKey.values()];
  })();
  const chosenItem = names.find((item) => item.key === chosen);
  const chosenAvail = chosen ? here.filter((lot) => itemKey(lot) === chosen).reduce((sum, lot) => sum + free(lot), 0) : 0;

  function add() {
    if (!chosen || !(amount > 0)) return;
    const group = here.filter((lot) => itemKey(lot) === chosen).sort(fifoOrder);
    const result = fifoPick(group.map((lot) => ({ lot, free: free(lot) })), amount);
    setAdded((current) => [...current, ...result.picks]);
    // Чего на складе не хватило, остаётся в заявке: строка без партии ждёт поставки (а не пропадает после оформления).
    if (result.short > 0 && group[0]) {
      const first = group[0];
      setShorts((current) => {
        const same = current.find((item) => item.key === chosen);
        const rest = current.filter((item) => item.key !== chosen);
        const qty = Math.round(((same?.qty ?? 0) + result.short) * 100) / 100;
        return [...rest, { key: chosen, article: first.article ?? "", name: first.name || first.article || "—", unit: first.unit || "шт", qty }];
      });
    }
    setQuantity("");
    setChosen(null);
  }

  async function submit() {
    setError("");
    if (!purpose.trim()) { setError("Укажи назначение."); return; }
    if (!deadline) { setError("Укажи дедлайн."); return; }
    if (!added.length && !shorts.length) { setError("Нет позиций для выдачи."); return; }
    setSaving(true);
    try {
      await fulfillmentApi.create({
        purpose: purpose.trim(),
        deadline,
        lines: [
          ...added.map((pick) => ({
            article: pick.lot.article ?? "", name: pick.lot.name || pick.lot.article || "—", unit: pick.lot.unit || "шт",
            requirement: String(pick.qty), lot_id: pick.lot.id,
          })),
          ...shorts.map((item) => ({ article: item.article, name: item.name, unit: item.unit, requirement: String(item.qty) })),
        ],
        // Строка в журнале заявки — обычными пробелами (неразрывные нужны только на экране).
        short_note: shorts.map((item) => `${item.name}: не хватает ${formatQty(item.qty, item.unit)}`.replace(/\s/g, " ")),
      }, key.current);
      key.current = crypto.randomUUID();
      await onCreated();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Заявка не создана");
    } finally {
      setSaving(false);
    }
  }

  return <div className="panel fulfillment-create issue-picked" role="form" aria-label="Новая заявка на комплектацию">
    <header className="page-head"><h2>Заявка на выдачу КБ</h2>
      <button type="button" className="fb-window-x" aria-label="Закрыть" title="Закрыть (Esc)" onClick={onClose}>×</button></header>
    <div className="return-line">
      <label>Назначение *<input aria-label="Назначение" placeholder="напр. 48К.13" value={purpose} onChange={(event) => setPurpose(event.target.value)} /></label>
      <label>Дедлайн *<input aria-label="Дедлайн" type="date" value={deadline} onChange={(event) => setDeadline(event.target.value)} /></label>
      <label>Склад<select aria-label="Склад" value={warehouse} onChange={(event) => { setWarehouse(event.target.value); setChosen(null); }}>{warehouses.map((value) => <option key={value}>{value}</option>)}</select></label>
    </div>
    <div className="return-line">
      <label>Поиск<input aria-label="Поиск по складу" placeholder="Поиск: артикул / наименование" value={query} onChange={(event) => { setQuery(event.target.value); setChosen(null); }} /></label>
      {/* Дробное с запятой («5,5») — как в остальных полях количества: type=number склеивал его в 55. */}
      <label>Кол-во<input aria-label="Кол-во" inputMode="decimal" autoComplete="off" value={quantity} onChange={(event) => setQuantity(event.target.value)} /></label>
      <button type="button" className="secondary small" disabled={!chosen || !(amount > 0)} onClick={add}>Добавить</button>
    </div>
    <div className="lot-picker" role="listbox" aria-label="Наименования на складе">
      {names.slice(0, 40).map((item) => <button type="button" role="option" aria-selected={chosen === item.key} key={item.key} className={chosen === item.key ? "secondary small active" : "secondary small"} onClick={() => setChosen(item.key)}>
        {item.name}{item.article && item.article !== item.name ? ` · ${item.article}` : ""} — доступно {formatQty(item.avail, item.unit)}</button>)}
      {!names.length && <span className="page-sub">Ничего не найдено (или всё в резерве)</span>}
      {chosenItem && <span className="page-sub">Выбрано: {chosenItem.name} · доступно {formatQty(Math.round(chosenAvail * 100) / 100, chosenItem.unit)}</span>}
    </div>
    <h4>Позиции заявки (FIFO — от первой поставки)</h4>
    <div className="table-wrap"><table className="grid wide"><thead><tr><th>Наименование</th><th>Артикул</th><th>ГРН</th><th>Пакет</th><th className="num">Кол-во</th><th>Место</th><th /></tr></thead><tbody>
      {added.map((pick, index) => <tr key={`${pick.lot.id}:${index}`}>
        <td>{pick.lot.name || pick.lot.article}</td><td>{pick.lot.article && pick.lot.article !== pick.lot.name ? pick.lot.article : "—"}</td><td>{pick.lot.grn}</td><td>{pick.lot.package}</td><td className="num">{formatQty(pick.qty, pick.lot.unit)}</td><td>{pick.lot.storage_location}</td>
        <td><button type="button" className="link-button danger-link" aria-label={`Удалить позицию ${index + 1}`} onClick={() => setAdded((current) => current.filter((_, at) => at !== index))}>✕</button></td>
      </tr>)}
      {shorts.map((item) => <tr key={`short:${item.key}`} className="muted-row">
        <td>{item.name}</td><td>{item.article && item.article !== item.name ? item.article : "—"}</td><td colSpan={2}>не хватает — ждёт поставки</td><td className="num">{formatQty(item.qty, item.unit)}</td><td>—</td>
        <td><button type="button" className="link-button danger-link" aria-label={`Убрать недостающее: ${item.name}`} onClick={() => setShorts((current) => current.filter((other) => other.key !== item.key))}>✕</button></td>
      </tr>)}
    </tbody></table></div>
    {shorts.length > 0 && <p className="fulfillment-progress">Не хватает на складе: {shorts.map((item) => `${item.name} — ${formatQty(item.qty, item.unit)}`).join("; ")}. Заявка оформится, недостающее будет ждать поставки.</p>}
    {error && <div className="error-banner" role="alert"><FulfillmentErrorText text={error} /></div>}
    <div className="fulfillment-actions">
      <button type="button" className="secondary" onClick={onClose}>Отмена</button>
      <button type="button" className="primary" disabled={saving || (!added.length && !shorts.length)} onClick={() => void submit()}>Оформить заявку</button>
    </div>
  </div>;
}

/* «Заявка по расчёту» (SUPPLYMAP IssueCalc.html → issueCalcPreview → queueIssueRequest): ссылка на расчёт (Google
   Таблица с листом ЗКП) и склад → позиции расчёта, подобранные по складу FIFO: подобрано / недобор / нет на складе.
   «Оформить» шлёт подобранные партии, а позиции, которых нет на складе, — пометкой в НЕДОБОР заявки. */
function CalcRequestForm({ onClose, onCreated }: { onClose: () => void; onCreated: () => Promise<void> }) {
  const key = useRef(crypto.randomUUID());
  const [url, setUrl] = useState("");
  const [purpose, setPurpose] = useState("");
  const [deadline, setDeadline] = useState("");
  const [warehouse, setWarehouse] = useState("ЦАР");
  const [lines, setLines] = useState<FulfillmentCalcLine[] | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  async function pick() {
    setError("");
    setMessage("");
    if (!url.trim()) { setError("Вставь ссылку на расчёт."); return; }
    setBusy(true);
    setMessage("Читаю расчёт и подбираю по складу…");
    try {
      const result = await fulfillmentApi.calcPreview(url.trim(), warehouse);
      setLines(result.lines);
      setNote(result.note ?? "");
      if (result.project && !purpose) setPurpose(result.project);
      setMessage("");
    } catch (reason) {
      setMessage("");
      setError(reason instanceof Error ? reason.message : "Расчёт не прочитан");
    } finally {
      setBusy(false);
    }
  }

  async function send() {
    setError("");
    if (!lines) return;
    if (!purpose.trim()) { setError("Укажи назначение."); return; }
    if (!deadline) { setError("Укажи дедлайн."); return; }
    const picked = lines.flatMap((line) => line.picks.map((item) => ({
      article: item.article, name: item.name || item.article || line.name, unit: item.unit || line.unit || "шт",
      requirement: item.qty, lot_id: item.lot_id,
    })));
    const shortNote = lines.filter((line) => !line.found).map((line) => `${line.name}: нет на складе (−${line.qty})`);
    setBusy(true);
    try {
      await fulfillmentApi.create({ purpose: purpose.trim(), deadline, lines: picked, short_note: shortNote }, key.current);
      key.current = crypto.randomUUID();
      await onCreated();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Заявка не создана");
    } finally {
      setBusy(false);
    }
  }

  const full = lines?.filter((line) => line.found && !(Number(line.short) > 0)).length ?? 0;
  const part = lines?.filter((line) => line.found && Number(line.short) > 0).length ?? 0;
  const missing = lines?.filter((line) => !line.found).length ?? 0;

  return <div className="panel fulfillment-create issue-picked" role="form" aria-label="Заявка по расчёту">
    <header className="page-head"><h2>Заявка на выдачу по расчёту</h2>
      <button type="button" className="fb-window-x" aria-label="Закрыть" title="Закрыть (Esc)" onClick={onClose}>×</button></header>
    <div className="return-line">
      <label>Ссылка на расчёт<input aria-label="Ссылка на расчёт" placeholder="Ссылка на расчёт (Google Таблица с листом ЗКП)" value={url} onChange={(event) => setUrl(event.target.value)} /></label>
      <label>Склад<select aria-label="Склад расчёта" value={warehouse} onChange={(event) => {
        setWarehouse(event.target.value);
        if (lines) { setLines(null); setMessage("Склад сменился — нажми «Подобрать» заново."); }
      }}><option>ЦАР</option><option>ЖУК</option></select></label>
      <button type="button" className="secondary small" disabled={busy} onClick={() => void pick()}>Подобрать</button>
    </div>
    <div className="return-line">
      <label>Назначение *<input aria-label="Назначение по расчёту" value={purpose} onChange={(event) => setPurpose(event.target.value)} /></label>
      <label>Дедлайн *<input aria-label="Дедлайн по расчёту" type="date" value={deadline} onChange={(event) => setDeadline(event.target.value)} /></label>
    </div>
    {message && <p className="fulfillment-progress" role="status">{message}</p>}
    {lines && <>
      <p className="fulfillment-progress">Позиций: {lines.length} · полностью: {full} · с недобором: {part} · нет на складе: {missing}</p>
      {note && <p className="fulfillment-progress">{note}</p>}
      <div className="table-wrap"><table className="grid wide"><thead><tr><th>Позиция расчёта</th><th className="num">Нужно</th><th>Подобрано (FIFO)</th><th>Статус</th></tr></thead><tbody>
        {lines.map((line, index) => <tr key={`${line.name}:${index}`}>
          <td>{line.name}</td><td className="num">{line.qty} {line.unit}</td>
          <td>{line.picks.map((item) => `${item.grn}${item.package ? `·п${item.package}` : ""}: ${item.qty}${item.reserved ? ` (резерв под заявку ${item.reserved})` : ""}`).join(", ") || "—"}</td>
          <td>{!line.found ? "нет на складе" : Number(line.short) > 0 ? `недобор ${line.short}` : "✓"}</td>
        </tr>)}
      </tbody></table></div>
    </>}
    {error && <div className="error-banner" role="alert"><FulfillmentErrorText text={error} /></div>}
    <div className="fulfillment-actions">
      <button type="button" className="secondary" onClick={onClose}>Отмена</button>
      <button type="button" className="primary" disabled={busy || !lines?.some((line) => line.picks.length)} onClick={() => void send()}>Оформить заявку</button>
    </div>
  </div>;
}
