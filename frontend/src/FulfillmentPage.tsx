import { FulfillmentErrorText } from "./fulfillmentErrorText";
import { usePurposeLabel } from "./purposeLabels";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { AutoTextarea } from "./AutoTextarea";
import {
  ApiError,
  fulfillmentApi,
  type FulfillmentCalcLine,
  type FulfillmentDraftLine,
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
import { canAct, hasFullAccess, setUrlParam, urlParam } from "./navigation";
import { DataTable, matchesWords, type DataColumn } from "./DataTable";
import { openPrintSheet } from "./print";
import { PageWindow } from "./PageWindow";
import { useConfirm } from "./useConfirm";
import { RowActionMenu, type RowAction } from "./RowActionMenu";
import { CorrectUnitWindow, canCorrectUnit } from "./FulfillmentUnitFix";
import { countLabel, formatNumber, formatQty, plural, unitConflict } from "./format";
import { formatServerDateTime, parseServerTime, serverDay, shopNow, shopToday } from "./serverTime";
import { ReceiverSelect, useReceiverChoice } from "./FulfillmentReceiver";
import { useCanPrint } from "./rights";
import { StatusChip } from "./StatusChip";
import { CustomerFilter, FulfillmentBoard, rowStep, type BoardActions } from "./FulfillmentBoard";
import { CloseRemainderWindow, OverReportWindow, PortionIssueWindow } from "./FulfillmentPortion";
import { ReturnPanel, ReturnToStockWindow, ReturnWindow } from "./FulfillmentReturn";
import { basePurpose, CLOSED_STATUSES, columnOf, COLUMNS, customerMatches, customerOptions, dueTone, extraPositions, kbName, kbRow, kitTitle, openExtraFor, portionable, PARTLY, portionMax, progressOf, purposeTitle, returnable, stateWord, type ColumnId } from "./fulfillmentBoardModel";
import { positionKey as linePositionKey, positionNeeds, positionStats, RENEWED_TEXT } from "./fulfillmentShared";
import { useFound, useRequestFound } from "./FulfillmentPick";
import { KB_STATE_WORDS, KbLegend, kbColumnLabel, kbPickedFull, kbGrid, KitFoot, KitScanStrip, KitTable, kitRows, type KitStep } from "./FulfillmentKitTable";
import { LotPrintKey, printOneLabel, useCanPrintLot } from "./FulfillmentLotPrint";
import { focusScan, useScanAnywhere } from "./scanHandoff";
import { searchSeed, OffBookQtyPopover, absentMark, bulkApi, isOffBook, matchLabelText, offBookQtyError } from "./FulfillmentBulkLots";
import { issuedText, receiversOf, RequestHistory } from "./FulfillmentHistory";
import "./fulfillmentPage.css";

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

/** «2 позиции, 3 партии» — как пишет итог сервера: у каждой КБ свои позиции, сколько бы партий их ни закрывало; партии — один
    раз на всё и только когда их другое число. */
function positionsText(...kits: FulfillmentLine[][]) {
  const positions = kits.reduce((sum, lines) => sum + positionStats(lines).total, 0);
  const lots = new Set(kits.flat().flatMap((line) => (line.lot ? [line.lot.id] : []))).size;
  return countLabel(positions, ["позиция", "позиции", "позиций"]) + (lots > 0 && lots !== positions ? `, ${countLabel(lots, ["партия", "партии", "партий"])}` : "");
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

/** В таблице — «13.12», год — только когда он другой: ширина нужна назначению и следующему шагу. */
function shortDay(value: string | null | undefined, now: Date) {
  const text = day(value);
  return text.endsWith(`.${now.getFullYear()}`) ? text.slice(0, 5) : text;
}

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
  // Ссылка сюда: `&q=` — слово поиска доски и таблицы («Поиск по ERP», 28.10.2026), `&request=<id>` — открыть окно этой
  // заявки («Главная», колокольчик). Переход по ссылке на уже открытом экране — тот же popstate, что у оболочки.
  const [query, setQuery] = useState(() => urlParam("q"));
  const [link, setLink] = useState(() => urlParam("request"));
  const [visit, setVisit] = useState(0);
  // Фильтр «Заказчик» общий у доски и таблицы; живёт в адресе (`&customer=`), перезагрузка его не теряет.
  const [customer, setCustomerState] = useState(() => urlParam("customer"));
  function setCustomer(next: string) {
    setCustomerState(next);
    const url = new URL(window.location.href);
    if (next) url.searchParams.set("customer", next); else url.searchParams.delete("customer");
    window.history.replaceState(window.history.state, "", url);
  }
  const [win, setWin] = useState<Win | null>(null);
  // Коробки отсканированы, но не взяты: закрытие окна набора спрашивает.
  const [winDirty, setWinDirty] = useState(false);
  const [confirm, confirmWindow] = useConfirm();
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
  // «открыть» в сообщении о созданной заявке: ссылка живёт, пока на экране это самое сообщение.
  const [created, setCreated] = useState<{ text: string; id: string } | null>(null);
  // Список прочитан хоть раз: «Заявок нет» пишем только после ответа сервера, до него — «Загружаю…» или ошибка.
  const [loaded, setLoaded] = useState(false);
  const [failed, setFailed] = useState(false);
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
      setLoaded(true);
      setFailed(false);
    } catch (reason) {
      setFailed(true);
      setError(reason instanceof Error ? reason.message : "Не удалось загрузить выдачу");
    }
  }

  useEffect(() => { void reload(); }, []);
  // `&request=<id>`: заявки прочитаны — открываем её окно; такой нет — говорим, доска остаётся с поиском по номеру.
  useEffect(() => {
    if (!link || !loaded) return;
    setLink("");
    const request = requests.find((item) => item.id === link);
    if (request) openRequest(request);
    else setError(`Заявка${query ? ` ${query}` : ""} не найдена — возможно, её удалили.`);
  }, [link, loaded, requests]);  // eslint-disable-line react-hooks/exhaustive-deps
  // Окно закрыли — перезагрузка его не вернёт.
  useEffect(() => { if (!win && !link) setUrlParam("request", null); }, [win, link]);
  useEffect(() => {
    const moved = () => {
      setQuery(urlParam("q"));
      setLink(urlParam("request"));
      setCustomerState(urlParam("customer"));
      setArchiveState(urlParam("archive") === "1");
      setWin(null);
      setVisit((count) => count + 1);
    };
    window.addEventListener("popstate", moved);
    return () => window.removeEventListener("popstate", moved);
  }, []);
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

  /** Заявка создана: номер, сколько позиций и ждёт ГРН, где она стоит, предупреждения сервера и «открыть». */
  async function showCreated({ request, warnings }: CreatedRequest) {
    await reload();
    const { total, done } = positionStats(request.lines ?? []);
    const text = `Заявка ${request.number} создана: ${countLabel(total, ["позиция", "позиции", "позиций"])}${done < total ? `, ждут ГРН: ${total - done}` : ""} — «${stateWord(request)}»${(warnings ?? []).filter((item) => typeof item === "string" && item).map((item) => `. ${item}`).join("")}`;
    setCreated({ text, id: request.id });
    setNotice(text);
  }

  const cardProps = {
    lots, places, canEdit, canHandout, isAdmin, error,
    mutate,
    reload,
    allRequests: requests,
    portion: (list: FulfillmentRequest[]) => setPortionWin({ kind: "issue", ids: list.map((request) => request.id) }),
    closeRemainder: (request: FulfillmentRequest) => setPortionWin({ kind: "close", ids: [request.id] }),
    giveBack: (request: FulfillmentRequest) => setReturnWin({ ids: [request.id] }),
    returnToStock: (request: FulfillmentRequest) => setStockWin({ ids: [request.id] }),
    complete: (list: FulfillmentRequest[]) => void completeKits(list, list[0].id),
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

  // Проект стоит в своей колонке (или в заголовке группы) — в «Назначении» он не повторяется; в Excel — назначение целиком.
  const purposeShort = (request: FulfillmentRequest) => {
    const text = purposeText(request.purpose);
    const project = projectOf(request);
    return project && text.startsWith(`${project} · `) ? text.slice(project.length + 3) : text;
  };
  const startOf = (request: FulfillmentRequest) => dayOnly(request.workshop_start?.planned_start);
  /* Порядок таблицы — как у доски: сначала у кого раньше срок, затем кого раньше ждёт цех; без срока — ниже, закрытые —
     в самом низу (критика 22.12, K8: по номеру первыми стояли давно закрытые). Щелчок по заголовку сортирует иначе. */
  const ordered = useMemo(() => {
    const rank = (request: FulfillmentRequest) => (CLOSED_STATUSES.includes(request.status) || request.status === "Отменена" ? "1" : "0")
      + (dayOnly(request.deadline) || "9999") + (startOf(request) || "9999");
    // Архив — с последней закрытой: ищут то, что закрыли недавно (обход 26.12, KIT-21); дата закрытия — у отменённых тоже.
    const closedAt = (request: FulfillmentRequest) => parseServerTime(request.at_closed ?? request.at_issued ?? request.created_at)?.getTime() ?? 0;
    return archive ? [...shown].sort((a, b) => closedAt(b) - closedAt(a) || b.number.localeCompare(a.number, "ru", { numeric: true })) : [...shown].sort((a, b) => rank(a).localeCompare(rank(b)) || a.number.localeCompare(b.number, "ru", { numeric: true }));
  }, [requests, customer, archive, mode]);  // eslint-disable-line react-hooks/exhaustive-deps
  /* Колонка без единого значения места не занимает (1366), но остаётся в «Колонках» и в Excel. Скрытые колонки таблица
     запоминает при открытии, до ответа сервера, — поэтому у пустой колонки свой ключ. */
  const orHidden = (key: string, filled: boolean) => (filled ? { key } : { key: `${key}-empty`, hidden: true, export: true });
  const listed = useMemo(() => requests.filter(inScreen), [requests, archive, mode]);  // eslint-disable-line react-hooks/exhaustive-deps
  const columns: DataColumn<FulfillmentRequest>[] = [
    { key: "number", title: "№", value: (request) => request.number, render: (request) => <strong>{request.number}</strong> },
    // «По проектам»: проект — заголовок группы, своей колонки не нужно.
    ...(byProject ? [] : [{
      key: "project",
      title: "Проект",
      value: (request: FulfillmentRequest) => projectOf(request),
      render: (request: FulfillmentRequest) => projectOf(request)
        ? <button type="button" className="link-button table-link" onClick={(event) => { event.stopPropagation(); openProject(projectOf(request)); }}>{projectOf(request)}</button>
        : "—",
    }]),
    { key: "purpose", title: "Назначение", value: purposeShort, exportValue: (request) => purposeText(request.purpose), wrap: true, grow: true, minWidth: 140 },
    { key: "status", title: "Статус", value: (request) => mode === "all" && !archive ? columnTitle(request) : stateWord(request, nowDay), filter: true,
      render: (request) => mode === "all" && !archive
        // Одно слово — один цвет: «К выдаче» у собранного, отправленного и выданного частично.
        ? <span className="fb-status-chips"><StatusChip status={columnTitle(request) === "К выдаче" ? PICKED : request.status}>{columnTitle(request)}</StatusChip>{request.kind === "extra" ? <StatusChip tone="warning">довыдача</StatusChip> : openExtraFor(request, requests) ? <StatusChip tone="warning">{`довыдача: ${extraPositions(openExtraFor(request, requests)!)} поз.`}</StatusChip> : null}</span>
        : <RequestStatus request={request} /> },
    // Следующий шаг заявки — в её строке, тот же, что кнопка карточки на доске.
    ...(mode === "all" && !archive && (canEdit || canHandout) ? [{ key: "step", title: "Дальше", export: false, value: (request: FulfillmentRequest) => stepOf(request)?.label ?? "",
      render: (request: FulfillmentRequest) => { const step = stepOf(request); return step
        ? <button type="button" className="secondary small" disabled={Boolean(busy)} aria-label={`${step.label} ${kitTitle(request)}`} onClick={(event) => { event.stopPropagation(); step.run(); }}>{step.label}</button> : "—"; } }] : []),
    { key: "deadline", title: "Дедлайн", value: (request) => request.deadline ?? "", render: (request) => shortDay(request.deadline, nowDay) || "—" },
    // «Цех с» is the plan of a kit still to go out; the archive has none to plan. Beside the deadline: both say when.
    ...(mode === "all" && !archive ? [{ ...orHidden("start", listed.some(startOf)), title: "Цех с", value: startOf, render: (request: FulfillmentRequest) => shortDay(request.workshop_start?.planned_start, nowDay) || "—" }] : []),
    // One helper for card, window and table: positions, not lines (a lot split does not count).
    { key: "count", title: "Позиций", numeric: true, value: (request) => positionStats(request.lines ?? []).total },
    // В архиве вместо «Ждут ГРН» — когда закрыта и кто получил; сама колонка остаётся в «Колонках» и в Excel.
    ...(archive ? [
      { key: "closed", title: "Закрыта", value: (request: FulfillmentRequest) => request.at_closed ?? "", exportValue: (request: FulfillmentRequest) => stamp(request.at_closed),
        render: (request: FulfillmentRequest) => request.at_closed ? <span title={stamp(request.at_closed)}>{shortDay(serverDay(request.at_closed), nowDay)}</span> : "—" },
      { key: "receiver", title: "Получил", wrap: true, minWidth: 120, maxWidth: 160, value: (request: FulfillmentRequest) => receiversOf(request), render: (request: FulfillmentRequest) => receiversOf(request) || "—" },
    ] : []),
    // Закрытая и отменённая заявка ничего не ждёт: «—», а не остаток строк, которые уже не придут.
    { key: "waiting", title: "Ждут ГРН", numeric: true, hidden: archive, export: true, value: (request) => { const row = kbRow(request); return row.waiting + row.absent; },
      render: (request) => { if (ARCHIVE.includes(request.status) || CLOSED_STATUSES.includes(request.status)) return "—"; const row = kbRow(request); return row.waiting + row.absent; } },
    ...(mode === "all" ? [{ ...orHidden("issued", !archive || listed.some(issuedOf)), title: "Выдано, шт", numeric: true, value: issuedOf,
        // Short in the cell («5/20 · закрыт») so the table fits 1366; the full text is in the hover (review of #1297).
        render: (request: FulfillmentRequest) => request.remainder_closed
          ? <span title={remainderClosedText(request)}>{request.pieces_issued ?? 0}/{request.remainder_closed.kb_quantity} · закрыт</span>
          : issuedOf(request) || "—" }] : []),
    { key: "requester", title: "Заявитель", hidden: Boolean(mode), export: true, value: (request) => request.requester },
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
  /** Окно одной заявки: в проекте — вкладка её КБ; отменённая в окно проекта не входит — открывается сама. */
  function openRequest(request: FulfillmentRequest) {
    setWin({ project: request.status === "Отменена" ? "" : projectOf(request), requestId: request.id, tab: request.id });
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
  async function completeKits(list: FulfillmentRequest[], key: string) {
    const names = list.map(kbOf).join(", ");
    if (!await confirm({ title: `Передать к выдаче: ${names}?`, text: "Комплект собран полностью и перейдёт в «К выдаче». Отдать его в цех — кнопкой «Выдать в цех…».", action: "Передать к выдаче" })) return;
    void mutate(key, () => eachRequest(list, "Переданы к выдаче", (request) => fulfillmentApi.complete(request.id, request.version)));
  }
  const boardActions: BoardActions = {
    open: (card, options) => setWin({ project: card.project, requestId: card.requests[0].id, tab: options?.tab, issue: options?.issue }),
    complete: (card, list) => void completeKits(list, `batch:${card.id}`),
    issuePicked: (card, list) => { if (list.length === 1) setIssuingId(list[0].id); else boardActions.open(card); },
    portion: (_card, list) => setPortionWin({ kind: "issue", ids: list.map((request) => request.id) }),
    closeRemainder: (_card, list) => setPortionWin({ kind: "close", ids: list.map((request) => request.id) }),
    confirmOver: (_card, list) => setPortionWin({ kind: "over", ids: list.map((request) => request.id) }),
    archive: () => { setWin(null); setArchive(true); },
    openRequest,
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
  const stepOf = (request: FulfillmentRequest) => rowStep(request, { ...boardActions, canEdit, canHandout }, nowDay);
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

  /* Окно действия, открытое страницей, стоит на месте окна набора, а не поверх него (обход 26.12, KIT-28): окно спрятано, не
     размонтировано — отметки, вкладка и прокрутка целы. Закрылось — фокус в поле скана (нет его — на само окно): Enter
     сканера не нажмёт кнопку, с которой уходили. */
  const covered = portionRequests.length > 0 || returnRequests.length > 0 || stockRequests.length > 0 || Boolean(whole || issuing);
  const winHeadRef = useRef<HTMLDivElement>(null);
  const wasCovered = useRef(false);
  useEffect(() => {
    if (wasCovered.current && !covered) window.setTimeout(() => { if (winHeadRef.current) focusScan(winHeadRef.current); }, 0);
    wasCovered.current = covered;
  }, [covered]);

  const projectWindow = Boolean(win && (win.project ? winProject.length > 0 : winRequest));
  const winHead = winProject.length === 1 ? winProject[0] : winProject.find((request) => request.id === win?.requestId) ?? winProject[0];
  const winGone = win?.project ? goneOf(winProject, cancelledOf(win.project)) : [];
  const winProgress = progressOf(winProject);
  // Срок заказа — ближайший из ещё открытых КБ, как на карточке доски; выданная КБ его не держит (обход 26.12, KIT-09).
  const winOpen = winProject.filter((request) => !CLOSED_STATUSES.includes(request.status));
  const winDeadline = (winOpen.length ? winOpen : winProject).map((request) => request.deadline ?? "").filter(Boolean).sort()[0] ?? "";

  return (
    <section className="page">
      <header className="page-head">
        <h1>{screen?.title ?? "Выдача в цех"}</h1>{loaded && <span className="page-count">{boardOn ? boardCount : shown.length}</span>}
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
      {!projectWindow && error && <div className="error-banner" role="alert"><FulfillmentErrorText text={error} />
        {failed && <> <button type="button" className="secondary small" onClick={() => void reload()}>Повторить</button></>}</div>}
      {!projectWindow && notice && <div className="fb-toast" role="status"><span aria-hidden="true">✓</span> {notice}
        {created?.text === notice && requests.some((request) => request.id === created.id) && <> <button type="button" className="link-button" onClick={() => { setNotice(""); openRequest(requests.find((request) => request.id === created.id)!); }}>открыть</button></>}</div>}
      {fromCalc && <CalcRequestForm onClose={() => setFromCalc(false)} onCreated={async (answer) => { setFromCalc(false); await showCreated(answer); }} />}
      {creating && <CreateRequestForm lots={lots} onClose={() => setCreating(false)} onCreated={async (answer) => { setCreating(false); await showCreated(answer); }} />}
      {boardOn && mode && (loaded || !failed) && <FulfillmentBoard key={`board-${visit}`} requests={visible} customers={customerList} customer={customer} onCustomer={setCustomer} loaded={loaded} busy={Boolean(busy)} canEdit={canEdit} canHandout={canHandout}
        initialQuery={query} reload={reload} {...boardActions} />}
      {!boardOn && (loaded || !failed) && <DataTable
        key={`${archive ? "archive" : "active"}-${visit}`}
        rows={ordered}
        initialQuery={query}
        columns={columns}
        rowKey={(request) => request.id}
        label={screen?.title ?? "Заявки на выдачу"}
        presets={presets}
        presetCountsFollowSearch
        groupBy={byProject ? (request) => projectOf(request) || "Без проекта" : undefined}
        groupLabel={byProject ? (name) => activeOf(name).length ? <button type="button" className="link-button table-link" onClick={() => openProject(name)}>{name}</button> : name : undefined}
        // Найдено мало — «ничего нет» про запрос, а не про состав комплекта (прод: поиск «ПВАМ» отвечал «Заявок нет»).
        emptyText={!loaded ? "Загружаю…" : shown.length ? "По запросу ничего нет — сотрите слова или фильтры." : emptyText}
        searchText={(request) => [projectOf(request), ...(request.lines ?? []).flatMap((line) => [line.article, line.name, line.lot?.grn ?? ""])]}
        exportName="komplektaciya"
        toolbar={<>
          {mode && <CustomerFilter customers={customerList} value={customer} onChange={setCustomer} />}
          <label className="check-inline"><input type="checkbox" checked={byProject} onChange={(event) => setByProject(event.target.checked)} /> По проектам</label>
        </>}
        onRowClick={openRequest}
      />}
      {win && (win.project ? winProject.length > 0 : Boolean(winRequest)) && <PageWindow label={win.project || winRequest!.number} close={() => setWin(null)}
        // Окно набора — по ширине своей таблицы, до 96 % экрана, без прокрутки вбок, пока есть место (PRINCIPLES «Ширина», 10.12).
        size="table" dirty={winDirty} hidden={covered}>
        {/* Шапка окна по стандарту (PRINCIPLES 3): что и над чем слева, состояние и «×» справа. */}
        <div className="fb-window-head" ref={winHeadRef}>
          {win.project ? <span className="fb-window-title"><strong>Набор · {win.project}{winProject.length === 1 ? ` · ${kbName(winHead!)}` : ""}</strong>
            {winProject.length === 1 && winHead?.kb_quantity != null && <span className="muted"><b>{winHead.kb_quantity} шт</b></span>}
            {winDeadline && <span className={`fb-due${winOpen.length ? ` ${dueTone(winDeadline, nowDay)}` : ""}`} title="Срок заявки">срок {day(winDeadline).slice(0, 5)}</span>}
            {/* Один счёт с карточкой доски (K3): позиции каждой КБ, а не сведённые по заказу. */}
            <span className="muted">КБ: {winProject.length}{winGone.length ? ` · отменено: ${winGone.length}` : ""} · набрано <b>{winProgress.done}</b> из {winProgress.total} поз.{winProject.length > 1 ? " по всем КБ" : ""}</span></span>
            : <span className="fb-window-title"><strong>{kitTitle(winRequest!)}</strong><span className="muted">{[winRequest!.number, winRequest!.requester].filter((part) => part && part !== kitTitle(winRequest!)).join(" · ")}</span></span>}
          <span className="fb-window-side">
            {win.project && winProject.length === 1 && winHead && <CardState request={winHead} />}
            {!win.project && <CardState request={winRequest!} />}
            <button type="button" className="fb-window-x" data-window-close="" aria-label="Закрыть" title="Закрыть (Esc)" onClick={() => setWin(null)}>×</button>
          </span>
        </div>
        {error && <div className="error-banner" role="alert"><FulfillmentErrorText text={error} /></div>}
        {notice && <div className="success-banner" role="status">{notice}</div>}
        {win.project
          ? <ProjectPanel key={`${win.project}:${win.tab ?? ""}`} project={win.project} requests={winProject} gone={winGone} onClose={() => setWin(null)} onDirty={setWinDirty}
            initialTab={win.tab} openIssue={win.issue} initialScan={win.scan} busyId={busy} {...cardProps} />
          : <><FulfillmentCard key={`${winRequest!.id}:${winRequest!.version}`} request={winRequest!} bare busy={busy === winRequest!.id} {...cardProps} />
            {canEdit && <LooseScan onScan={(code) => setError(`${code}: в резерв не встала — у этой заявки нет проекта. Возьмите партию в строке позиции или закройте окно и сканируйте на доске.`)} />}</>}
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
      {confirmWindow}
    </section>
  );
}

/** Скан в окне заявки без проекта: ставить его некуда (сервер ставит партию по проекту), но и молча он не пропадает. */
function LooseScan({ onScan }: { onScan: (code: string) => void }) {
  const root = useRef<HTMLSpanElement>(null);
  useScanAnywhere(onScan, true, root);
  return <span ref={root} hidden />;
}

/** Отменённые КБ проекта, по одной на КБ: отправленная после отмены заново показывает только живую заявку. */
function goneOf(requests: FulfillmentRequest[], cancelled: FulfillmentRequest[]) {
  const live = new Set(requests.map((request) => kbOf(request)));
  return [...new Map(cancelled.filter((request) => !live.has(kbOf(request))).map((request) => [kbOf(request), request])).values()]
    .sort((a, b) => kbOf(a).localeCompare(kbOf(b), "ru", { numeric: true }));
}

/** Состояние заявки в шапке: слово и «не отправлен» у собранного, но не отправленного комплекта. */
function CardState({ request }: { request: FulfillmentRequest }) {
  return <><RequestStatus request={request} />{request.status === PICKED && <StatusChip tone="neutral" title="Комплект собран, но на выдачу ещё не отправлен">не отправлен</StatusChip>}</>;
}

type CardProps = {
  lots: FulfillmentLot[];
  places?: FulfillmentPlaces;
  canEdit: boolean;
  canHandout: boolean;
  isAdmin: boolean;
  /** Отказ последнего действия: окно действия стоит на месте этого и показывает его само. */
  error: string;
  mutate: Mutate;
  /** Все заявки экрана: довыдачи и история КБ. */
  allRequests: FulfillmentRequest[];
  /** «Закрыть остаток» выданной частью КБ. */
  closeRemainder?: (request: FulfillmentRequest) => void;
  /** Перечитать заявки (после «Скан ГРН» в окне проекта). */
  reload?: () => void | Promise<void>;
  /** Окно «Комплект вернулся» на одной КБ (старые «КБ Выдана»). */
  giveBack?: (request: FulfillmentRequest) => void;
  /** Окно «Вернуть на склад» на одной КБ («Готово», «Выдана частично»). */
  returnToStock?: (request: FulfillmentRequest) => void;
  /** Окно «Выдать на N шт…» на КБ (окно набора и вкладка КБ предлагают его, пока что-то набрано на целые изделия). */
  portion?: (requests: FulfillmentRequest[]) => void;
  /** «Передать к выдаче»: вопрос и передача набранных целиком КБ. */
  complete?: (requests: FulfillmentRequest[]) => void;
};

/* portalIssueProject: requests are created one per КБ; the project card glues them on reading — «Весь заказ» (every
   position across the КБ, picked / needed per КБ) and a tab per КБ with the ordinary request card. */
function ProjectPanel({ project, requests, gone, onClose, busyId, onDirty, initialTab, openIssue = false, initialScan, reload, ...cardProps }: CardProps & {
  project: string;
  requests: FulfillmentRequest[];
  gone: FulfillmentRequest[];
  onClose: () => void;
  busyId: string;
  onDirty: (dirty: boolean) => void;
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
  const round = (value: number) => formatNumber(value, { digits: 2 });
  const canBulk = cardProps.canEdit;
  const versionKey = requests.map((request) => `${request.id}:${request.version}`).join(",");
  // Набор одной таблицей (обход 09.12): что нашёл сервер по каждой строке проекта; перечитывается с версиями заявок.
  const { found, loading: foundLoading, error: foundError, retry: retryFound } = useFound(project, versionKey, canBulk);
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
  // Следующие шаги заказа — в строке кнопок окна (K4): собранные КБ передать, переданные выдать, набранное на N шт отдать.
  const finishable = canBulk ? requests.filter((request) => TO_PICK_STAGES.includes(request.status) && request.lines.length > 0 && openLines(request).length === 0) : [];
  const portionOffered = portionList.length > 0 && Boolean(cardProps.portion);
  const steps: KitStep[] = [
    ...(finishable.length && cardProps.complete ? [{ id: "complete", label: `Передать к выдаче: ${finishable.length <= 4 ? finishable.map(kbOf).join(", ") : `${finishable.length} КБ`}`, run: () => cardProps.complete!(finishable) }] : []),
    ...(canGive && canIssue ? [{ id: "issue", label: issueLabel, run: () => setChoosing(true) }] : []),
    ...(portionOffered ? [{ id: "portion", label: "Выдать на N шт…", run: () => cardProps.portion!(portionList),
      title: `Набрано на ${portionList.map((request) => `${portionMax(request)} шт`).join(", ")} — остальное ждёт поставки` }] : []),
    // Есть что выдать на N шт — серой «Выдать комплекты» с «нечего выдавать» рядом нет (обход 26.12, KIT-17).
    ...(canGive && !canIssue && !portionOffered ? [{ id: "issue", label: issueLabel, run: () => undefined, disabled: true, title: issueWhy, describedBy: `issue-why-${project}` }] : []),
  ];
  // Почему «Выдать комплекты» недоступна — тут же, текстом (координатор RD3), а не только во всплывающей подсказке.
  const why = canGive && issueWhy && !portionOffered ? <span id={`issue-why-${project}`} className="project-issue-why">{issueWhy}</span> : null;

  return <div className="panel fulfillment-project">
    {choosing && canIssue && <IssueChooser
      project={project}
      requests={requests}
      busy={Boolean(busyId)}
      error={cardProps.error}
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
        const text = `${kbColumnLabel(request)}${CLOSED_STATUSES.includes(request.status) ? " · закрыто" : kbPickedFull(request) ? " ✓" : ` · ждут ${waiting}`}${absent ? ` (нет ${absent})` : ""}`;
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
    </div>
    {/* Таблицы набора на экране нет (вкладка КБ, «Загружаю…») — скан коробки всё равно принят, ответ здесь же. */}
    {canBulk && (current || !found) && <KitScanStrip project={project} requests={requests} busy={Boolean(busyId)} initialScan={initialScan} reload={reload} onDirty={onDirty} />}
    {current
      ? <FulfillmentCard key={`${current.id}:${current.version}`} request={current} stateInHead={requests.length === 1} busy={busyId === current.id} {...cardProps}
        foundPositions={foundByLine} foundLoading={foundLoading} />
      : canBulk
        ? found ? <KitTable project={project} requests={requests} found={found} lots={cardProps.lots} busy={Boolean(busyId)} canEdit={canBulk} initialScan={initialScan}
            run={(operation) => void cardProps.mutate(`project:${project}`, operation)} reload={reload} onCancel={onClose}
            onKb={setTab} steps={steps} why={why} onDirty={onDirty} />
          : <>{foundError
            ? <div className="error-banner" role="alert"><FulfillmentErrorText text={foundError} /> <button type="button" className="secondary small" onClick={retryFound}>Повторить</button></div>
            : <div className="empty">Загружаю…</div>}<KitFoot busy={Boolean(busyId)} steps={steps} note={why} onCancel={onClose} /></>
        : <><KbLegend /><div className="table-wrap"><table className="grid wide"><thead><tr><th>Артикул КД</th><th>Наименование</th><th>По КБ (набрано / нужно)</th><th className="num">Нужно</th><th className="num">Набрано</th></tr></thead><tbody>
          {positions.map((position) => <tr key={`${position.article}|${position.name}`}>
            <td>{position.article || "—"}</td><td><strong>{position.name}</strong><ComponentLinks links={position.links} /></td>
            <td>{[...position.kb.values()].map((kb) => <button type="button" key={kb.request.id} className="secondary small" onClick={() => setTab(kb.request.id)}>{kbOf(kb.request)} {round(kb.got + kb.off)} / {round(kb.need)}{kb.off > 0 ? ` · ${round(kb.off)} не заведено` : ""}{kb.absent > 0 ? " · нет на складе" : ""}</button>)}</td>
            <td className="num">{formatQty(position.need, position.unit, { digits: 2 })}</td>
            <td className="num">{round(position.got + position.off)}{position.off > 0 && <small>из них {round(position.off)} есть, не заведено</small>}{position.absent > 0 && <small>{round(position.absent)} нет на складе</small>}</td>
          </tr>)}
          {!positions.length && <tr><td colSpan={5} className="empty">Позиций нет.</td></tr>}
        </tbody></table></div>{steps.length > 0 && <KitFoot busy={Boolean(busyId)} steps={steps} note={why} onCancel={onClose} />}</>}
  </div>;
}

/* «Выдать…» on the order: a box per КБ — the fully picked ones ticked, the rest disabled with the reason — and what
   the ticked kits write off. «Выдать выбранные» is one call: the server issues all of them or none. */
function IssueChooser({ project, requests, busy, error, onCancel, onIssue }: {
  project: string;
  requests: FulfillmentRequest[];
  busy: boolean;
  error: string;
  onCancel: () => void;
  onIssue: (chosen: FulfillmentRequest[], receiver: FulfillmentReceiver) => void;
}) {
  const ordered = [...requests].sort((a, b) => kbOf(a).localeCompare(kbOf(b), "ru", { numeric: true }));
  const [picked, setPicked] = useState(() => new Set(ordered.filter(issuable).map((request) => request.id)));
  const chosen = ordered.filter((request) => picked.has(request.id) && issuable(request));
  const receiver = useReceiverChoice(chosen);
  const writeOff = new Map<string, { article: string; name: string; grn: string; place: string; qty: number; unit: string }>();
  const offBook = chosen.reduce((sum, request) => sum + positionStats(request.lines.filter(isOffBook)).total, 0);
  for (const request of chosen) {
    for (const line of request.lines) {
      if (isOffBook(line)) continue;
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

  return <PageWindow label={`Выдать комплекты · ${project}`} size="l" replace close={onCancel} dirty={Boolean(receiver.typed.trim())}><div className="panel issue-picked" role="group" aria-label={`Выдать комплекты проекта ${project}`}>
    <WindowHead title={`Выдать комплекты · ${project}`} close={onCancel} />
    {error && <div className="error-banner" role="alert"><FulfillmentErrorText text={error} /></div>}
    <div className="issue-chooser">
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
      <summary>Спишется со склада: {positionsText(...chosen.map((request) => request.lines.filter((line) => line.lot && !isOffBook(line))))} по {chosen.length} КБ{offBook ? ` · без списания («есть, не заведено»): ${offBook}` : ""}</summary>
      {writeOff.size > 0 && <div className="table-wrap"><table className="grid wide"><thead><tr><th>Позиция</th><th>Партия</th><th>Место</th><th className="num">Спишется</th></tr></thead><tbody>
        {[...writeOff.values()].map((item) => <tr key={`${item.grn}|${item.name}`}><td className="text"><strong>{item.article || "—"}</strong><small>{item.name}</small></td><td>{item.grn}</td><td>{item.place}</td><td className="num">{formatQty(item.qty, item.unit)}</td></tr>)}
      </tbody></table></div>}
    </details>
    </div>
    <ReceiverSelect choice={receiver} />
    <div className="fulfillment-actions">
      <button className="secondary" data-window-close="" onClick={onCancel}>Отмена</button>
      <button className="primary" disabled={busy || !chosen.length || !receiver.receiver} onClick={() => receiver.receiver && onIssue(chosen, receiver.receiver)}>{chosen.length ? `Выдать выбранные (${chosen.length})` : "Выдать выбранные"}</button>
    </div>
  </div></PageWindow>;
}

/** Шапка окна действия (PRINCIPLES 3): что и над чем слева, «×» справа; у окна с введённым «×» и «Отмена» спрашивают. */
function WindowHead({ title, close, children }: { title: ReactNode; close: () => void; children?: ReactNode }) {
  return <header className="page-head"><h2>{title}</h2>{children}
    <button type="button" className="fb-window-x" data-window-close="" aria-label="Закрыть" title="Закрыть (Esc)" onClick={close}>×</button></header>;
}

function FulfillmentCard({ request, bare = false, stateInHead = false, lots, places, canEdit, canHandout, isAdmin, error, busy, mutate, allRequests, giveBack, returnToStock, portion, closeRemainder, complete, foundPositions, foundLoading = false }: CardProps & {
  request: FulfillmentRequest;
  /** Своё окно заявки: название, номер и состояние уже в его шапке. */
  bare?: boolean;
  /** Единственная КБ заказа: её состояние уже в шапке окна, второй раз не пишем. */
  stateInHead?: boolean;
  busy: boolean;
  /** «Найдено» проекта по строкам (окно проекта уже прочитало его); без него карточка читает своё. */
  foundPositions?: Map<string, FulfillmentFoundPosition>;
  /** Окно проекта ждёт ответа склада на текущие версии заявок. */
  foundLoading?: boolean;
}) {
  const purposeText = usePurposeLabel();
  const [view, setView] = useState<"lines" | "history">("lines");
  const [sending, setSending] = useState(false);
  const [adding, setAdding] = useState(false);
  const [issuingPicked, setIssuingPicked] = useState(false);
  const [issuingWhole, setIssuingWhole] = useState(false);
  const [printError, setPrintError] = useState("");
  const [confirm, confirmWindow] = useConfirm();
  const closed = [...CLOSED_STATUSES, "Отменена"].includes(request.status);
  const hasIssuedLines = request.lines.some((line) => Number(line.issued) > 0);
  const stats = positionStats(request.lines);
  const waiting = openLines(request);
  const canPick = canEdit && !closed && request.status !== "Готов к выдаче";
  // «Ждём поставки», а партия с тем же артикулом лежит на складе (обход 09.12): строка называет место и ГРН и берёт одним нажатием.
  // Вкладка КБ окна проекта отдаёт уже прочитанное «найдено» проекта: второй проход по складу после каждого действия не нужен.
  const ownFound = useRequestFound(request.id, String(request.version), !foundPositions && !foundLoading && canPick && waiting.length > 0);
  const found = foundPositions ?? ownFound.found;
  const searching = canPick && (foundLoading || ownFound.loading);
  // G1-T3: the server offers the last place used at the kit's site, else «Зона выдачи» — sending is one click.
  const offered = request.handout_place || DEFAULT_HANDOUT_PLACE;
  const purpose = purposeText(request.purpose);
  const meta: Array<[string, string]> = ([
    // В шапке окна — короткое «проект · КБ»; назначение длиннее его («… · Жгут питания блока») — здесь.
    ["Назначение", bare && purpose !== kitTitle(request) && purpose.replace(/\s*\/\s*/g, " · ") !== kitTitle(request) ? purpose : ""],
    ["Дедлайн", day(request.deadline)],
    ["Создана", stamp(request.created_at)],
    ["Место выдачи", request.handout_location ?? ""],
    ["Место возврата", request.return_location ?? ""],
    ["Взята в работу", stamp(request.at_work)],
    ["Отправлена на выдачу", stamp(request.at_picked)],
    ["Выдана", issuedText(request)],
    ["Получил", receiversOf(request)],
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
  async function move(question: { title: string; text: string; action: string; danger?: boolean }, operation: () => Promise<unknown>) {
    if (await confirm({ ...question, text: <span className="fb-ask">{question.text}</span> })) void mutate(request.id, operation);
  }

  const finished = canPick && ["Новая", "Недоукомплектован"].includes(request.status) && !waiting.length;
  const toSend = canPick && request.status === "Укомплектован" && !sending;
  const canIssueWhole = canHandout && issuable(request);
  const canPortion = canHandout && portionable(request) && Boolean(portion);
  const closable = canHandout && request.status === "КБ Выдана";
  // Одна главная кнопка — следующий шаг заявки: передать → выдать (или отправить на выдачу, если выдаёт другой) → добрать.
  const main = finished ? "complete" : canIssueWhole ? "issue" : toSend ? "send" : canPortion && request.status === "Выдана частично" ? "portion" : "";
  const tone = (step: string) => (main === step ? "primary fb-main" : "secondary");
  // Выданное сервер не отменяет и не удаляет (это документ списания): ни вопроса, ни кнопки — вместо них «Закрыть остаток…»
  // у КБ, выданной частью (обход 26.12, KIT-08).
  const cancellable = canEdit && !closed && !hasIssuedLines && request.status !== "Готов к выдаче";
  const canClose = canHandout && request.status === PARTLY && request.kb_quantity != null && Boolean(closeRemainder);
  // Удаление — уборка администратора: в «⋯», а не единственной цветной кнопкой закрытой заявки (критика 22.12, K12).
  const rare: RowAction[] = isAdmin && !hasIssuedLines ? [{ label: "Удалить заявку…", danger: true, disabled: busy, run: () => void move({
    title: `Удалить заявку ${request.number}?`, text: "Строки заявки исчезнут совсем — это не «Отменена», в архив она не уедет. Резерв вернётся складу.",
    action: "Удалить заявку", danger: true }, () => fulfillmentApi.remove(request.id)) }] : [];

  // «Вернули» и «Брак» — у выданного; «Брак» — только когда он есть.
  const defects = request.lines.some((line) => Number(line.defective_returned ?? 0) + Number(line.defective_missing ?? 0) > 0);
  const cols = 7 + (hasIssuedLines ? 1 : 0) + (defects ? 1 : 0) + (canPick ? 1 : 0);

  return (
    <article className="panel fulfillment-card">
      {!bare && <div className="fb-card-line"><span><strong>{request.number}</strong> <span className="muted">{purpose} · {request.requester}</span></span>
        {!stateInHead && <span className="fb-window-side"><CardState request={request} /></span>}</div>}
      {meta.length > 0 && <dl className="fulfillment-meta">{meta.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>}
      <p className="fulfillment-progress">Набрано {stats.done} из {stats.total} поз.{stats.waiting > 0 && !closed ? ` · ждут ГРН: ${stats.waiting}` : ""}{stats.absent > 0 && !closed ? ` · нет на складе: ${stats.absent}` : ""}</p>
      {request.shortfall && <details className="fulfillment-short"><summary>Недобор по составу</summary><div>{request.shortfall}</div></details>}
      <div className="seg-tabs fb-card-tabs" role="tablist" aria-label="Карточка заявки">
        <button type="button" role="tab" aria-selected={view === "lines"} className={view === "lines" ? "on" : undefined} onClick={() => setView("lines")}>Позиции</button>
        <button type="button" role="tab" aria-selected={view === "history"} className={view === "history" ? "on" : undefined} onClick={() => setView("history")}>История</button>
      </div>
      {view === "history" ? <RequestHistory request={request} all={allRequests} now={shopNow()} />
      : <div className="table-wrap fulfillment-lines"><table className="grid wide fb-cards"><thead><tr><th>Место</th><th>Позиция</th><th>Артикул КД</th><th className="num">Потребность</th><th className="num">Резерв</th><th className="num">Выдано</th>
        {hasIssuedLines && <th className="num">Вернули</th>}{defects && <th className="num" title="Брак: возвращён и не возвращён">Брак</th>}<th>Партия</th>{canPick && <th aria-label="Действия" />}</tr></thead><tbody>
        {request.lines.map((line) => <FulfillmentLineRow key={line.id} request={request} cols={cols} returns={hasIssuedLines} defects={defects} line={line} lots={lots} canEdit={canPick} busy={busy} mutate={mutate} found={found.get(line.id)} searching={searching} />)}
      </tbody></table></div>}
      <div className="fulfillment-actions fulfillment-card-actions">
        {(rare.length > 0 || cancellable || canClose) && <span className="fulfillment-danger-group">
          {rare.length > 0 && <RowActionMenu label={`Ещё действия: ${request.number}`} items={rare} buttonClass="secondary small board-menu-btn" />}
          {cancellable && <button className="secondary danger" disabled={busy} onClick={() => void move({ title: `Отменить заявку ${request.number}?`, text: cancelHint(request), action: "Отменить заявку", danger: true },
            () => fulfillmentApi.cancel(request.id, request.version))}>Отменить заявку</button>}
          {canClose && <button className="secondary danger" disabled={busy} aria-haspopup="dialog" onClick={() => closeRemainder!(request)}>Закрыть остаток…</button>}
        </span>}
        {canPrint && <button className="secondary" onClick={() => void print(() => fulfillmentApi.printSheet(request.id))}>Печать заявки</button>}
        {canPrint && hasIssuedLines && <button className="secondary" onClick={() => void print(() => fulfillmentApi.returnSheet(request.id))}>Печать листа возврата</button>}
        {canEdit && request.status === "Готов к выдаче" && <button className="secondary" disabled={busy} title="Снять комплект с выдачи — это не возврат материала из цеха" onClick={() => void move({
          title: `Вернуть ${request.number} в комплектацию?`, action: "Вернуть в комплектацию",
          text: `Комплект снимут с выдачи${request.handout_location ? ` (${request.handout_location})` : ""} и вернут в комплектацию — в «${openLines(request).length ? "Набирается" : "К выдаче"}», не отправлен. Это не возврат материала из цеха: со склада ничего не списано и ничего не двигается, резерв остаётся на партиях. Отменить заявку можно будет после этого.` },
          async () => { await fulfillmentApi.returnToKitting(request.id, request.version); return { message: `${kitTitle(request)}: комплект снят с выдачи и лежит в «К выдаче», не отправлен — место выдачи можно выбрать заново.` }; })}>Вернуть в комплектацию</button>}
        {canHandout && returnable(request) && <button className="secondary" disabled={busy} aria-haspopup="dialog" onClick={() => returnToStock?.(request)}>Вернуть на склад…</button>}
        {canEdit && request.kind !== "extra" && CLOSED_STATUSES.includes(request.status) && <button className="secondary" disabled={busy} aria-haspopup="dialog" onClick={() => setAdding(true)}>Довыдать…</button>}
        {closable && <><button className="secondary" disabled={busy} aria-haspopup="dialog" onClick={() => giveBack?.(request)}>Комплект вернулся…</button><button className="secondary" disabled={busy} onClick={() => void move({
          title: `Закрыть заявку ${request.number}?`, text: "Заявка закроется и через 30 дней уйдёт в архив.", action: "Закрыть заявку" }, () => fulfillmentApi.close(request.id, request.version))}>Отметить «Закрыто»</button></>}
        {canHandout && partlyIssuable(request) && <button className="secondary" disabled={busy} aria-haspopup="dialog" onClick={() => setIssuingPicked(true)}>Выдать набранное…</button>}
        {canPortion && <button className={tone("portion")} disabled={busy} aria-haspopup="dialog" onClick={() => portion!([request])}>Выдать на N шт…</button>}
        {toSend && <>
          <span className="handout-offer">Место выдачи: <b>{offered}</b> <button className="link-button table-link" disabled={busy} onClick={() => setSending(true)}>Другое место</button></span>
          <button className={tone("send")} disabled={busy} onClick={() => void mutate(request.id, () => fulfillmentApi.ready(request.id, request.version, offered))}>Отправить на выдачу</button>
        </>}
        {finished && <button className={tone("complete")} disabled={busy} onClick={() => complete?.([request])}>Передать к выдаче</button>}
        {canIssueWhole && <button className={tone("issue")} disabled={busy} aria-haspopup="dialog" onClick={() => setIssuingWhole(true)}>Выдать в цех…</button>}
      </div>
      {sending && <HandoutPlaceForm request={request} places={places} offered={offered} busy={busy} error={error} mutate={mutate} onCancel={() => setSending(false)} />}
      {adding && <ExtraIssueForm request={request} busy={busy} error={error} mutate={mutate} onClose={() => setAdding(false)} />}
      {issuingPicked && <IssuePickedWindow request={request} place={offered} busy={busy} close={() => setIssuingPicked(false)}
        onIssue={(to) => { setIssuingPicked(false); void mutate(request.id, () => fulfillmentApi.issuePicked(request.id, request.version, to)); }} />}
      {issuingWhole && <IssueWholeWindow request={request} place={offered} busy={busy} close={() => setIssuingWhole(false)}
        onIssue={(to) => { setIssuingWhole(false); void mutate(request.id, () => fulfillmentApi.issueBatch([{ id: request.id, version: request.version }], to)); }} />}
      {printError && <div className="error-banner" role="alert">{printError}</div>}
      {confirmWindow}
      {canHandout && request.status === "КБ Возвращена" && <ReturnPanel request={request} busy={busy} run={(operation) => void mutate(request.id, operation)} />}
    </article>
  );
}

/* «Довыдать» (owner, 10.10.2026): the kit went out exactly to the need; what the shop lacks is handed out on top as a
   «Довыдача» request — the positions of the kit with the quantity to add and the reason. It waits for lots as a new one. */
function ExtraIssueForm({ request, busy, error, mutate, onClose }: {
  request: FulfillmentRequest;
  busy: boolean;
  error: string;
  mutate: Mutate;
  onClose: () => void;
}) {
  // Позиция — одной строкой, сколько бы партий и выдач её ни делили; «По комплекту» — на всю КБ.
  const positions = [...new Map([...request.lines].reverse().map((line) => [linePositionKey(line), line])).values()].reverse();
  const needs = positionNeeds(request.lines);
  const [quantities, setQuantities] = useState<Record<string, string>>({});
  const [reason, setReason] = useState("");
  const key = useRef(crypto.randomUUID());
  const chosen = positions
    .map((line) => ({ line, quantity: String(quantities[line.id] ?? "").replace(/\s/g, "").replace(",", ".") }))
    .filter((item) => item.quantity);
  // То же правило, что у «Сколько есть?»: число больше нуля, штуки — целые; вписанное с ошибкой молча не пропадает.
  const problem = (line: FulfillmentLine) => { const text = String(quantities[line.id] ?? "").replace(/\s/g, ""); return text ? offBookQtyError(text, Number.MAX_SAFE_INTEGER, line.unit) : ""; };
  const wrong = positions.filter(problem).length;
  // Отказ сервера по одной позиции — под её полем, пока в нём то же число; остальные отказы — строкой сверху.
  const [sent, setSent] = useState<Record<string, string>>({});
  const named = error ? chosen.filter(({ line }) => (line.name || line.article) && error.includes(line.name || line.article)) : [];
  const refused = named.length === 1 && quantities[named[0].line.id] === sent[named[0].line.id] ? named[0].line.id : "";
  const ready = Boolean(reason.trim()) && chosen.length > 0 && !wrong;
  function submit() {
    if (!ready) return;
    setSent(quantities);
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
  const dirty = Boolean(reason.trim()) || Object.values(quantities).some((value) => value.trim());
  return <PageWindow label={`Довыдать · ${kitTitle(request)}`} size="m" replace close={onClose} dirty={dirty}><div className="panel issue-picked extra-issue" role="group" aria-label={`Довыдать по ${request.number}`}>
    <WindowHead title={`Довыдать · ${kitTitle(request)}`} close={onClose}><span className="fb-portion-sub">{request.number}</span></WindowHead>
    {error && !refused && <div className="error-banner" role="alert"><FulfillmentErrorText text={error} /></div>}
    <div className="table-wrap"><table className="grid wide fb-cards"><thead><tr><th>Позиция</th><th>Артикул КД</th><th className="num">По комплекту</th><th className="num">Довыдать</th></tr></thead><tbody>
      {positions.map((line) => <tr key={line.id}>
        <td className="text">{line.name || line.article}</td><td data-label="Артикул КД">{line.article || "—"}</td>
        <td className="num" data-label="По комплекту">{formatQty(needs.get(linePositionKey(line)), line.unit)}</td>
        <td className="num fb-qty" data-label="Довыдать"><input aria-label={`Довыдать ${line.name || line.article}`} inputMode="decimal" autoComplete="off" aria-invalid={Boolean(problem(line)) || refused === line.id} aria-describedby={problem(line) || refused === line.id ? `extra-${line.id}` : undefined} value={quantities[line.id] ?? ""} onChange={(event) => setQuantities((current) => ({ ...current, [line.id]: event.target.value }))} /> <span className="fb-unit">{line.unit}</span>
          <FieldError id={`extra-${line.id}`} text={problem(line) || (refused === line.id ? error : "")} /></td>
      </tr>)}
    </tbody></table></div>
    <label className="fb-reason">Причина *<AutoTextarea aria-label="Причина довыдачи" maxLength={200} value={reason} placeholder="брак при опрессовке, не хватило провода…" onChange={setReason} /></label>
    <div className="fulfillment-actions">
      {wrong > 0 && <span className="fb-not-saved" role="alert">Не сохранено: исправьте {countLabel(wrong, ["поле", "поля", "полей"])}</span>}
      <button className="secondary" data-window-close="" onClick={onClose}>Отмена</button>
      <button className="primary" disabled={busy || !ready} onClick={submit}>{chosen.length ? `Создать довыдачу (${chosen.length} поз.)` : "Создать довыдачу"}</button>
    </div>
  </div></PageWindow>;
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
  const givenCount = positionStats(given).total;
  const offBook = positionStats(given.filter(isOffBook)).total;
  const moved = request.lines.filter((line) => !coveredLine(line));
  const state = (line: FulfillmentLine) => absentMark(line) !== null ? "нет на складе"
    : line.lot && Number(line.reserved) > 0 ? `резерв ${formatQty(line.reserved, line.unit)} на ГРН ${line.lot.grn}` : "ждёт ГРН";
  return <PageWindow label={`Выдать набранное · ${request.number}`} close={close} size="l" replace dirty={Boolean(receiver.typed.trim())}>
    <div className="panel issue-picked">
      <WindowHead title={`Выдать набранное · ${kitTitle(request)}`} close={close}><span className="fb-portion-sub">{request.number}</span></WindowHead>
      <p className="muted">Набранное уйдёт на выдачу (место: {place}), сразу будет выдано и спишется со склада, заявка станет «Закрыто». Остальное уйдёт в новую довыдачу этой КБ и будет ждать ГРН.</p>
      <h3>Выдаётся сейчас: {positionsText(given)}{offBook ? ` · без списания («есть, не заведено»): ${offBook}` : ""}</h3>
      <div className="table-wrap"><table className="grid wide" aria-label="Выдаётся сейчас"><thead><tr><th>Артикул</th><th>Наименование</th><th className="num">Количество</th><th>Ед.</th><th>Партия (ГРН)</th></tr></thead><tbody>
        {given.map((line) => <tr key={line.id}>
          <td>{line.article || "—"}</td><td>{line.name}</td>
          <td className="num">{formatNumber(isOffBook(line) ? line.requirement : line.reserved)}</td><td>{line.unit}</td>
          <td>{line.lot ? `${line.lot.grn}${line.lot.package ? ` · ${line.lot.package}` : ""}` : "есть, не заведено"}</td>
        </tr>)}
      </tbody></table></div>
      <h3>В довыдачу: {positionsText(moved)}</h3>
      <div className="table-wrap"><table className="grid wide" aria-label="В довыдачу"><thead><tr><th>Артикул</th><th>Наименование</th><th className="num">Осталось</th><th>Ед.</th><th>Отметка</th></tr></thead><tbody>
        {moved.map((line) => <tr key={line.id}>
          <td>{line.article || "—"}</td><td>{line.name}</td>
          <td className="num">{formatNumber(line.requirement)}</td><td>{line.unit}</td><td>{state(line)}</td>
        </tr>)}
      </tbody></table></div>
      <ReceiverSelect choice={receiver} />
      <div className="fulfillment-actions">
        <button type="button" className="secondary" data-window-close="" onClick={close}>Отмена</button>
        <button type="button" className="primary" disabled={busy || !receiver.receiver} onClick={() => receiver.receiver && onIssue(receiver.receiver)}>Выдать набранное ({givenCount} поз.)</button>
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
  const offBook = positionStats(request.lines.filter(isOffBook)).total;
  return <PageWindow label={title} close={close} size="m" replace dirty={Boolean(receiver.typed.trim())}>
    <div className="panel issue-picked">
      <WindowHead title={title} close={close} />
      <p className="muted">{request.status === "Укомплектован" ? `Комплект уйдёт на выдачу (место: ${place}) и сразу будет выдан. ` : ""}Количество спишется со склада, заявка станет «Закрыто». Отменить можно только возвратом на склад.</p>
      <div className="table-wrap"><table className="grid wide" aria-label="Спишется со склада"><thead><tr><th>Место</th><th>Позиция</th><th>ГРН</th><th className="num">Спишется</th></tr></thead><tbody>
        {writeOff.map((line) => <tr key={line.id}><td>{line.lot!.storage_location || "—"}</td><td>{line.name}</td><td>{line.lot!.grn}</td><td className="num">{formatQty(line.reserved, line.unit)}</td></tr>)}
        {offBook > 0 && <tr><td colSpan={4} className="muted">без списания («есть, не заведено»): {offBook} поз.</td></tr>}
      </tbody></table></div>
      <ReceiverSelect choice={receiver} />
      <div className="fulfillment-actions fb-actions-right">
        <button type="button" className="secondary" data-window-close="" onClick={close}>Отмена</button>
        <button type="button" className="primary" disabled={busy || !receiver.receiver} onClick={() => receiver.receiver && onIssue(receiver.receiver)}>Выдать в цех</button>
      </div>
    </div>
  </PageWindow>;
}

/* What «Отменить заявку» gives back: every lot reserve of the kit, named, so nobody cancels a picked kit blind. */
export function cancelHint(request: FulfillmentRequest) {
  const held = request.lines.filter((line) => line.lot && Number(line.reserved) > 0);
  const kb = projectOf(request) ? ` ${kbOf(request)} проекта ${projectOf(request)}` : "";
  const lot = (line: FulfillmentLine) => `${line.lot!.grn}${line.lot!.package ? ` · ${line.lot!.package}` : ""}`;
  const rows = held.slice(0, 12).map((line) => `· ${line.name || line.article} — ${formatQty(line.reserved, line.unit)} (${lot(line)})`);
  if (held.length > 12) rows.push(`… и ещё ${held.length - 12}`);
  const released = held.length ? [`Освободится резерв: ${positionsText(held)}`, ...rows].join("\n") : "Резерва на партиях у заявки нет.";
  return `${released}\n\nЗаявка${kb} уйдёт в архив «Отменена»; КБ можно будет отправить на комплектацию заново.`;
}

/* «Отправить на выдачу» offers this place when the server sends none (same default as the backend). */
const DEFAULT_HANDOUT_PLACE = "Зона выдачи";
/* placeCode_ «12C7» / «12C7B» → its rack fields, so the offered rack address opens already picked. */
const PLACE_CODE = /^(\d{1,2})([A-Z])(\d{1,3})([A-Z]?)$/;

/* issSendToHandout_: the kit lies on a warehouse shelf, so the place is a rack address (rack / shelf / № / cell →
   placeCode_ on the server). Free text stays as a fallback for a place outside the layout. Opens with the offered
   place filled in: a rack code in the rack fields, anything else as text. */
function HandoutPlaceForm({ request, places, offered, busy, error, mutate, onCancel }: {
  request: FulfillmentRequest;
  places?: FulfillmentPlaces;
  offered: string;
  busy: boolean;
  error: string;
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

  const start = offeredCode ? offeredCode.slice(1, 5).map((part) => part ?? "").join("|") + "|" : `||||${offered}`;
  return <PageWindow label={`Место выдачи · ${kitTitle(request)}`} size="m" replace close={onCancel} dirty={[rack, shelf, num, slot, text].join("|") !== start}><div className="panel issue-picked handout-place">
    <WindowHead title={`Отправить на выдачу · ${kitTitle(request)}`} close={onCancel} />
    {error && <div className="error-banner" role="alert"><FulfillmentErrorText text={error} /></div>}
    <p className="muted">Укажите, куда положен комплект: заявитель и мастера площадки получат уведомление с этим адресом, и заявка встанет в «К выдаче» на этом месте.</p>
    {places && <div className="return-line">
      <label>Стеллаж<select aria-label="Стеллаж" value={rack} onChange={(event) => { setRack(event.target.value); setShelf(""); }}><option value="">—</option>{Array.from({ length: places.racks }, (_, index) => String(index + 1)).map((value) => <option key={value}>{value}</option>)}</select></label>
      <label>Полка<select aria-label="Полка" value={shelf} onChange={(event) => setShelf(event.target.value)}><option value="">—</option>{letters.slice(0, shelvesIn).split("").map((value) => <option key={value}>{value}</option>)}</select></label>
      <label>№ на полке<input aria-label="№ на полке" type="number" min="1" step="1" value={num} onChange={(event) => setNum(event.target.value)} /></label>
      <label>Ячейка<select aria-label="Ячейка" value={slot} onChange={(event) => setSlot(event.target.value)}><option value="">—</option>{(places.slots || letters).split("").map((value) => <option key={value}>{value}</option>)}</select></label>
      <span>Адрес: <b>{code || "—"}</b></span>
    </div>}
    <label>{places ? "Или место текстом" : "Место выдачи"}<input aria-label="Место выдачи текстом" value={text} disabled={Boolean(address)} onChange={(event) => setText(event.target.value)} /></label>
    <div className="fulfillment-actions">
      <button className="secondary" data-window-close="" onClick={onCancel}>Отмена</button>
      <button className="primary" disabled={busy || !ready} onClick={send}>Отправить</button>
    </div>
  </div></PageWindow>;
}

function FulfillmentLineRow({ request, line, lots, canEdit, busy, mutate, found: answer, searching, cols, returns, defects }: {
  request: FulfillmentRequest;
  line: FulfillmentLine;
  lots: FulfillmentLot[];
  canEdit: boolean;
  busy: boolean;
  mutate: Mutate;
  /** Что сервер нашёл на складе для этой строки (`/issues/{id}/found`). */
  found?: FulfillmentFoundPosition;
  /** Ответа склада на эту версию заявки ещё нет. */
  searching: boolean;
  /** Колонок в таблице; есть ли среди них «Вернули» и «Брак». */
  cols: number;
  returns: boolean;
  defects: boolean;
}) {
  // Пока склад не ответил, главной кнопки нет: на её месте встала бы другая («Выбрать ГРН…» → «Нет на складе»), и нажатие
  // в этот миг отметило бы «нет на складе» и дёрнуло снабжение (ревью #1618). Прежний ответ тоже не в счёт.
  const found = searching ? undefined : answer;
  const [picking, setPicking] = useState(false);
  const [asking, setAsking] = useState<HTMLElement | null>(null);
  const [fixing, setFixing] = useState(false);
  const actions = useRef<HTMLSpanElement>(null);
  const off = isOffBook(line);
  const broken = Number(line.defective_returned ?? 0) + Number(line.defective_missing ?? 0);
  const absent = absentMark(line);
  const here = !line.lot && !off && !absent && found?.group === "found" ? found.lots[0] : undefined;
  // Партия есть, но взять из неё нечего (занята, вся уже в этом заказе): показываем почему, а действие — как у ненайденной.
  // Новый сервер говорит это сам (`nothing_to_take`), у прежнего видно по нулевому свободному остатку.
  const spent = found && ((found as FulfillmentFoundPosition & { nothing_to_take?: boolean }).nothing_to_take
    ?? (found.group === "similar" && (found.lots.length ? found.lots.every((lot) => Number(lot.free) <= 0) : /занята/.test(found.note ?? ""))));
  const taken = !line.lot && !off && !absent && spent ? found!.note || "взять нечего: партия занята" : "";
  const lookalike = !line.lot && !off && !absent && !taken && found?.group === "similar" ? found : undefined;
  const open = !line.lot && !off;
  // Партия в другой единице не берётся: главное действие — исправить единицу позиции, а не список с недоступной кнопкой.
  const otherUnit = Boolean(lookalike) && canCorrectUnit(line) && (lookalike!.note === "другая единица"
    || lookalike!.lots.length > 0 && lookalike!.lots.every((lot) => { const unit = lots.find((item) => item.id === lot.lot_id)?.unit; return unit !== undefined && unitConflict(unit, line.unit); }));
  const canPrintLot = useCanPrintLot();
  // «Взять»: та же команда, что «Взять отмеченные» в окне проекта — сервер берёт точные партии или пишет, почему нет.
  const take = () => void mutate(request.id, () => fulfillmentApi.takeLines([{ request_id: request.id, line_id: line.id }], { [request.id]: request.version }));
  const markAbsent = () => void mutate(request.id, () => bulkApi.absent(request.id, line.id, request.version, true));
  const placeOf = (lot: FulfillmentFoundLot) => [lot.place || "без места", lot.warehouse].filter(Boolean).join(" · ");
  const more = (count: number) => (count > 1 ? ` +${count - 1}` : "");
  const doubt = lookalike ? `${lookalike.note || "похожий артикул"}${/проверьте$/.test(lookalike.note ?? "") ? "" : " — проверьте"}` : "";
  /* Одно главное действие строки — по тому, что нашёл склад (критика 22.12, K6): лежит — «Взять ГРН», похоже — «Выбрать…»,
     не найдено — «Есть, не заведено…», как в «Весь заказ» (владелец 11.12); «Нет на складе» зовёт снабжение сразу, поэтому
     оно в «⋯» (обход 26.12, KIT-19). Остальное — там же. */
  // Этикетка — бумага: пункт есть и у выданной позиции.
  const printItem: RowAction[] = line.lot && canPrintLot ? [{ label: `Печать ГРН ${line.lot.grn}${line.lot.package ? ` · ${line.lot.package}` : ""}`,
    run: () => { focusScan(document.activeElement); void mutate(request.id, () => printOneLabel(line.lot!.id, line.lot!.grn)); } }] : [];
  const rare: RowAction[] = [
    ...(open && !absent ? [
      ...((lookalike && !otherUnit) || !found ? [] : [{ label: here ? "Другой ГРН…" : "Выбрать ГРН…", run: () => setPicking(true) }]),
      ...(here || lookalike || !found ? [{ label: "Есть, не заведено…", run: () => setAsking(actions.current?.querySelector<HTMLElement>(".board-menu-btn") ?? null) }] : []),
      { label: "Нет на складе", run: markAbsent },
    ] : []),
    ...(canCorrectUnit(line) && !otherUnit ? [{ label: "Исправить единицу позиции…", run: () => setFixing(true) }] : []),
    ...printItem,
  ];
  return <>
    <tr>
      <td className="fb-loc" data-label="Место">{line.lot ? line.lot.storage_location || "без места" : here ? placeOf(here) : lookalike?.lots[0] ? placeOf(lookalike.lots[0]) : "—"}</td>
      <td className="text"><strong>{line.name || line.article}</strong><ComponentLinks links={line.links} /></td><td data-label="Артикул КД">{line.article || "—"}</td>
      <td className="num" data-label="Потребность">{formatQty(line.requirement, line.unit)}</td><td className="num" data-label="Резерв">{formatQty(line.reserved, line.unit)}</td><td className="num" data-label="Выдано">{formatQty(line.issued, line.unit)}</td>
      {returns && <td className="num" data-label="Вернули">{Number(line.returned_good ?? 0) > 0 ? formatQty(line.returned_good, line.unit) : "—"}</td>}
      {defects && <td className="num" data-label="Брак">{broken > 0 ? formatQty(broken, line.unit) : "—"}</td>}
      <td data-label="Партия">{line.lot ? `${line.lot.grn}${line.lot.package ? ` · ${line.lot.package}` : ""}`
        : off ? <StatusChip tone="neutral">есть, не заведено</StatusChip>
          : absent ? <span className="absent-mark"><StatusChip tone="danger">нет на складе</StatusChip><small>{[absent.by, stamp(absent.at)].filter(Boolean).join(" · ")}</small></span>
            : here ? <span className="stock-here">есть на складе: <b>{here.grn}</b>{more(found!.lots.length)}</span>
              : lookalike ? <span className="stock-lookalike"><b><span aria-hidden="true">⚠ </span>{doubt}</b>{lookalike.lots[0] ? `: ${lookalike.lots[0].grn}${more(lookalike.lots.length)}` : ""}</span>
                : request.status === "Отменена" ? <span className="muted">отменена</span>
                  // «Ждём поставки» было бы неправдой: никто ещё не сказал, что детали нет, и не заказал её (критика 22.12, K5).
                  : taken ? <span className="muted">{taken}</span> : found ? "не найдено на складе" : searching ? "—" : "ждёт ГРН"}</td>
      {canEdit && <td className="fb-act">{Number(line.issued) > 0 && printItem.length > 0 && <span className="line-take"><RowActionMenu label={`Ещё действия: ${line.name}`} items={printItem} disabled={busy} buttonClass="secondary small board-menu-btn" /></span>}
        {Number(line.issued) <= 0 && <span className="line-take" ref={actions}>
        {line.lot
          ? <button className="link-button table-link" disabled={busy} onClick={() => void mutate(request.id, () => fulfillmentApi.unbind(request.id, line.id, request.version))}>Снять резерв</button>
          : off
            ? <button className="link-button table-link" disabled={busy} onClick={() => void mutate(request.id, () => bulkApi.offBook(request.id, line.id, request.version, false))}>Снять отметку</button>
            : absent
              ? <button className="link-button table-link" disabled={busy} onClick={() => void mutate(request.id, () => bulkApi.absent(request.id, line.id, request.version, false))}>Снять отметку</button>
              : searching ? <button className="secondary small" disabled>ищем на складе…</button>
              : here
                ? <button className="secondary small fb-line-main" disabled={busy} aria-label={`Взять ${here.grn} · ${here.place || "без места"}`} onClick={take}>Взять {here.grn}</button>
                : otherUnit
                  ? <button className="secondary small fb-line-main" disabled={busy} aria-haspopup="dialog" onClick={() => setFixing(true)}>Исправить единицу…</button>
                : lookalike
                  ? <button className="secondary small fb-line-main" disabled={busy} aria-expanded={picking} aria-label={`Выбрать партию: ${line.name}`} onClick={() => setPicking((value) => !value)}>Выбрать…</button>
                  : found
                    ? <button className="secondary small" disabled={busy} title="Деталь лежит на складе, но партии в ERP нет: отметить, сколько есть" onClick={(event) => setAsking(event.currentTarget)}>Есть, не заведено…</button>
                    : <button className="secondary small" disabled={busy} aria-expanded={picking} onClick={() => setPicking((value) => !value)}>Выбрать ГРН…</button>}
        {rare.length > 0 && <RowActionMenu label={`Ещё действия: ${line.name}`} items={rare} disabled={busy || (searching && open && !absent)} buttonClass="secondary small board-menu-btn" />}
        {asking && <OffBookQtyPopover anchor={asking} name={line.name} unit={line.unit} max={Number(line.requirement)} busy={busy} onCancel={() => setAsking(null)}
          onConfirm={(quantity) => { setAsking(null); void mutate(request.id, () => bulkApi.offBook(request.id, line.id, request.version, true, quantity)); }} />}
      </span>}
        {fixing && <CorrectUnitWindow request={request} line={line} project={projectOf(request)} close={() => setFixing(false)}
          done={(message) => void mutate(request.id, async () => ({ message }))} />}</td>}
    </tr>
    {picking && !line.lot && <tr className="detail"><td colSpan={cols}>
      <LotPicker line={line} suggested={lookalike?.lots} reason={doubt} lots={lots} busy={busy} onPick={(lotId) => void mutate(request.id, () => fulfillmentApi.bind(request.id, line.id, request.version, lotId))} />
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
    {reason && <p className="fb-doubt">{reason}</p>}
    <input className="search" type="search" aria-label={`Поиск партии для ${line.name}`} placeholder="поиск: вилка usb · 3B4 · ГРН-2026 …" value={query} onChange={(event) => setQuery(event.target.value)} />
    {!found.length && <div className="empty">{lots.length ? `По запросу ничего нет. Сотрите слова — покажется весь склад (${lots.length} строк).` : "На складе нет ни одной строки с остатком."}</div>}
    {found.length > 0 && <table className="grid lot-grid fb-cards"><thead><tr><th>Место</th><th>Наименование</th><th>Артикул</th><th>ГРН</th><th className="num">Доступно</th><th>Почему здесь</th><th aria-label="Выбрать" /></tr></thead><tbody>
      {found.slice(0, 300).map((lot) => {
        const low = need > 0 && Number(lot.available) < need;
        const other = unitConflict(lot.unit, line.unit);  // known before choosing, not refused after
        const hint = offered.get(lot.id)?.lot;
        return <tr key={lot.id} className={other ? "lot-other-unit" : undefined}>
          <td className="fb-loc" data-label="Место">{[lot.storage_location || "без места", lot.warehouse].filter(Boolean).join(" · ")}</td>
          <td className="text">{lot.name || lot.article}</td><td data-label="Артикул">{lot.article || "—"}</td>
          <td className="fb-loc" data-label="ГРН">{lot.grn}{lot.package ? ` · пакет ${lot.package}` : ""}</td>
          <td className="num lot-avail" data-label="Доступно">{formatQty(lot.available, lot.unit)}{other ? <small>другая единица</small> : low && <small>меньше нужного</small>}</td>
          <td className="cand-tag" data-label="Почему здесь">{hint ? matchLabelText(hint.match) || "похоже" : "—"}</td>
          <td className="lot-act fb-act"><button className="secondary small" disabled={busy || other} title={other ? `Партия в ${lot.unit}, потребность в ${line.unit}` : undefined} aria-label={`Выбрать ${lot.grn}`} onClick={() => onPick(lot.id)}>Выбрать</button><LotPrintKey lotId={lot.id} grn={lot.grn} /></td>
        </tr>;
      })}
    </tbody></table>}
    {found.length > 300 && <p className="page-sub">Показаны первые 300 из {found.length} — уточните поиск.</p>}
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

/** Поля заявки, без которых она не оформляется: ошибка — под полем, итог — строкой у кнопки. */
function FieldError({ id, text }: { id: string; text: string }) {
  return text ? <small id={id} className="fb-field-error">{text}</small> : null;
}
const NEED = { purpose: "Укажите назначение", deadline: "Укажите дедлайн" };
const headErrors = (tried: boolean, purpose: string, deadline: string) =>
  ({ purpose: tried && !purpose.trim() ? NEED.purpose : "", deadline: tried && !deadline ? NEED.deadline : "" });
/** Срок раньше сегодняшнего дня цеха — не отказ, а предупреждение под полем. Год набирают по цифре: «0002» — ещё не срок. */
function PastDeadline({ id, deadline }: { id: string; deadline: string }) {
  return deadline >= "2000" && deadline < shopToday() ? <small id={id} role="status" className="fb-field-warn">Срок уже прошёл — заявка встанет в «Просрочено»</small> : null;
}
/** Дробное число штук в заявке — предупреждение у строки, не отказ: расчёт бывает дробным, заявку он не держит. */
const fractionOfPiece = (amount: number, unit: string) => amount > 0 && offBookQtyError(String(amount), Number.MAX_SAFE_INTEGER, unit) !== "";
const FRACTION_NOTE = "штуки дробные — проверьте";
/** Ответ на создание заявки: новый сервер добавляет предупреждения, прежний — нет. */
type CreatedRequest = { request: FulfillmentRequest; warnings?: string[] };
/** Чего-то не хватает — фокус в первое пустое поле. */
const focusMissing = (form: HTMLElement | null, purpose: string) =>
  form?.querySelector<HTMLElement>(purpose.trim() ? 'input[name="deadline"]' : 'input[name="purpose"]')?.focus();
const notSaved = (errors: Record<string, string>) => {
  const count = Object.values(errors).filter(Boolean).length;
  return count ? `Не сохранено: исправьте ${count === 1 ? "1 поле" : `${count} поля`}` : "";
};

function CreateRequestForm({ lots, onClose, onCreated }: { lots: FulfillmentLot[]; onClose: () => void; onCreated: (answer: CreatedRequest) => Promise<void> }) {
  const key = useRef(crypto.randomUUID());
  const form = useRef<HTMLDivElement>(null);
  // WAREHOUSE_STOCK_SHEETS order: ЦАР, ЖУК; any other warehouse after them.
  const warehouses = [...new Set(["ЦАР", "ЖУК", ...lots.map((lot) => lot.warehouse)])].filter((name) => lots.some((lot) => lot.warehouse === name));
  const [purpose, setPurpose] = useState("");
  const [deadline, setDeadline] = useState("");
  const [warehouse, setWarehouse] = useState(warehouses[0] ?? "");
  const [query, setQuery] = useState("");
  // Сколько взять — в строке самой позиции (критика 22.12, K7): сначала нашли, потом число и «+ Добавить» рядом. Число
  // помнит свой склад: смена склада не переносит его на одноимённую позицию другого.
  const [quantities, setQuantities] = useState<Record<string, string>>({});
  const [tried, setTried] = useState(false);
  const [askTyped, setAskTyped] = useState(false);
  const [added, setAdded] = useState<Array<{ lot: FulfillmentLot; qty: number }>>([]);
  const [shorts, setShorts] = useState<Short[]>([]);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const norm = (value: string) => value.toLocaleLowerCase("ru").replace(/ё/g, "е").trim();
  // Позиция списка — артикул + наименование + единица (имя первым: артикул один на несколько проводов не годится в заголовок).
  const itemKey = (lot: FulfillmentLot) => `${norm(lot.article ?? "")}|${norm(lot.name)}|${norm(lot.unit)}`;
  const taken = (lot: FulfillmentLot) => added.filter((pick) => pick.lot.id === lot.id).reduce((sum, pick) => sum + pick.qty, 0);
  const free = (lot: FulfillmentLot) => Math.round((Number(lot.available) - taken(lot)) * 100) / 100;
  const site = warehouse || warehouses[0] || "";
  const here = lots.filter((lot) => lot.warehouse === site);
  const fieldOf = (key: string, at = site) => `${at}\n${key}`;
  const names = (() => {
    const wanted = norm(query);
    const byKey = new Map<string, { key: string; name: string; article: string; unit: string; avail: number; places: string[] }>();
    for (const lot of here) {
      if (wanted && !norm(lot.article ?? "").includes(wanted) && !norm(lot.name).includes(wanted) && !norm(lot.grn).includes(wanted)) continue;
      const item = byKey.get(itemKey(lot)) ?? { key: itemKey(lot), name: lot.name || lot.article || "—", article: lot.article ?? "", unit: lot.unit, avail: 0, places: [] };
      item.avail = Math.round((item.avail + free(lot)) * 100) / 100;
      if (lot.storage_location && !item.places.includes(lot.storage_location)) item.places.push(lot.storage_location);
      byKey.set(item.key, item);
    }
    // По местам, как идти по складу; без места — в конце.
    return [...byKey.values()].sort((a, b) => (a.places[0] ? 0 : 1) - (b.places[0] ? 0 : 1)
      || (a.places[0] ?? "").localeCompare(b.places[0] ?? "", "ru", { numeric: true }) || a.name.localeCompare(b.name, "ru"));
  })();
  /** Вписанное в «Сколько», но не добавленное, — на любом складе и мимо поиска: в заявку само не попадает. */
  const typed = Object.entries(quantities).filter(([, text]) => text.trim()).map(([field, text]) => {
    const [at, ...rest] = field.split("\n");
    const key = rest.join("\n");
    const lot = lots.find((item) => item.warehouse === at && itemKey(item) === key);
    return { field, at, key, text: text.trim(), amount: decimalOf(text), name: lot?.name || lot?.article || "—", unit: lot?.unit ?? "" };
  });
  function add(fields: string[]) {
    const picks: typeof added = [];
    const lacking: Short[] = [];
    const done: string[] = [];
    for (const { field, at, key: chosen, amount } of typed) {
      if (!fields.includes(field) || !(amount > 0)) continue;
      const group = lots.filter((lot) => lot.warehouse === at && itemKey(lot) === chosen).sort(fifoOrder);
      const result = fifoPick(group.map((lot) => ({ lot, free: free(lot) })), amount);
      picks.push(...result.picks);
      done.push(field);
      // Чего на складе не хватило, остаётся в заявке: строка без партии ждёт поставки (а не пропадает после оформления).
      const first = group[0];
      if (result.short > 0 && first) lacking.push({ key: chosen, article: first.article ?? "", name: first.name || first.article || "—", unit: first.unit || "шт", qty: result.short });
    }
    setAdded((current) => [...current, ...picks]);
    setShorts((current) => lacking.reduce((list, item) => {
      const same = list.find((other) => other.key === item.key);
      return [...list.filter((other) => other.key !== item.key), { ...item, qty: Math.round(((same?.qty ?? 0) + item.qty) * 100) / 100 }];
    }, current));
    setQuantities((current) => ({ ...current, ...Object.fromEntries(done.map((field) => [field, ""])) }));
  }

  async function submit(without = false) {
    setError("");
    setTried(true);
    if (!purpose.trim() || !deadline) { focusMissing(form.current, purpose); return; }
    if (!added.length && !shorts.length) return;
    if (typed.length && !without) { setAskTyped(true); return; }
    setSaving(true);
    try {
      const payload = {
        purpose: purpose.trim(),
        deadline,
        // Партии выбрал человек: новый сервер ставит собранную целиком заявку в «К выдаче». Расчёт этого не шлёт.
        picked_by_hand: true,
        lines: [
          ...added.map((pick) => ({
            article: pick.lot.article ?? "", name: pick.lot.name || pick.lot.article || "—", unit: pick.lot.unit || "шт",
            requirement: String(pick.qty), lot_id: pick.lot.id,
          })),
          ...shorts.map((item) => ({ article: item.article, name: item.name, unit: item.unit, requirement: String(item.qty) })),
        ],
        // Строка в журнале заявки — обычными пробелами (неразрывные нужны только на экране).
        short_note: shorts.map((item) => `${item.name}: не хватает ${formatQty(item.qty, item.unit)}`.replace(/\s/g, " ")),
      };
      const answer: CreatedRequest = await fulfillmentApi.create(payload, key.current);
      key.current = crypto.randomUUID();
      await onCreated(answer);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Заявка не создана");
    } finally {
      setSaving(false);
    }
  }

  const errors = headErrors(tried, purpose, deadline);
  const count = new Set([...added.map((pick) => itemKey(pick.lot)), ...shorts.map((item) => item.key)]).size;
  const dirty = Boolean(purpose.trim() || deadline || added.length || shorts.length || typed.length);
  const addable = typed.filter((item) => item.amount > 0);
  return <PageWindow label="Новая заявка на комплектацию" close={onClose} size="l" dirty={dirty}><div ref={form} className="panel fulfillment-create issue-picked" role="form" aria-label="Новая заявка на комплектацию">
    <WindowHead title="Новая заявка на комплектацию" close={onClose} />
    <div className="fb-create-head">
      <label>Назначение *<input name="purpose" autoComplete="off" aria-label="Назначение" placeholder="напр. 48К.13" value={purpose} aria-invalid={Boolean(errors.purpose)} aria-describedby={errors.purpose ? "fb-create-purpose" : undefined} onChange={(event) => setPurpose(event.target.value)} />
        <FieldError id="fb-create-purpose" text={errors.purpose} /></label>
      <label>Дедлайн *<input name="deadline" aria-label="Дедлайн" type="date" value={deadline} aria-invalid={Boolean(errors.deadline)} aria-describedby={errors.deadline ? "fb-create-deadline" : "fb-create-past"} onChange={(event) => setDeadline(event.target.value)} />
        <FieldError id="fb-create-deadline" text={errors.deadline} /><PastDeadline id="fb-create-past" deadline={deadline} /></label>
      <label>Склад<select aria-label="Склад" value={warehouse} onChange={(event) => setWarehouse(event.target.value)}>{warehouses.map((value) => <option key={value}>{value}</option>)}</select></label>
      <label className="fb-create-search">Поиск по складу<input name="stock-search" autoComplete="off" aria-label="Поиск по складу" type="search" placeholder="артикул, наименование или ГРН" value={query} onChange={(event) => setQuery(event.target.value)} /></label>
    </div>
    <div className="fb-create-cols">
    <section><h3>На складе</h3>
    <div className="table-wrap fb-create-stock"><table className="grid wide fb-cards" aria-label="Наименования на складе"><thead><tr><th>Место</th><th>Позиция</th><th>Артикул</th><th className="num">Доступно</th><th className="num">Сколько</th><th aria-label="Добавить" /></tr></thead><tbody>
      {names.slice(0, 40).map((item) => {
        // Дробное с запятой («5,5») — как в остальных полях количества: type=number склеивал его в 55.
        const field = fieldOf(item.key);
        const amount = decimalOf(quantities[field] ?? "");
        const lack = amount > item.avail ? Math.round((amount - item.avail) * 100) / 100 : 0;
        return <tr key={item.key}>
          <td className="fb-loc" data-label="Место">{item.places[0] ?? "—"}{item.places.length > 1 ? ` +${item.places.length - 1}` : ""}</td>
          <td className="text">{item.name}</td><td data-label="Артикул">{item.article && item.article !== item.name ? item.article : "—"}</td>
          <td className="num" data-label="Доступно">{formatQty(item.avail, item.unit)}</td>
          <td className="num fb-qty" data-label="Сколько"><input aria-label={`Сколько: ${item.name}`} inputMode="decimal" autoComplete="off" value={quantities[field] ?? ""}
            onChange={(event) => setQuantities((current) => ({ ...current, [field]: event.target.value }))}
            onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); add([field]); } }} /> <span className="fb-unit">{item.unit}</span>
            {fractionOfPiece(amount, item.unit) && <small className="fb-field-warn">{FRACTION_NOTE}</small>}
            {lack > 0 && <small className="fb-lack-note">на складе меньше: {formatQty(lack, item.unit)} останется недостающим</small>}</td>
          <td className="fb-act"><button type="button" className="secondary small" disabled={!(amount > 0)} aria-label={`Добавить: ${item.name}`} onClick={() => add([field])}>+ Добавить</button></td>
        </tr>; })}
      {!names.length && <tr><td colSpan={6} className="empty">{here.length ? "По запросу ничего нет — сотрите слова." : "На этом складе нет строк с остатком."}</td></tr>}
    </tbody></table></div>
    {names.length > 40 && <p className="page-sub">Показаны первые 40 из {names.length} — уточните поиск.</p>}
    </section>
    <section><h3>В заявке{count ? ` · ${count} поз.` : ""}</h3>
    <div className="table-wrap"><table className="grid wide fb-cards" aria-label="Позиции заявки"><thead><tr><th>Место</th><th>Позиция</th><th>Артикул</th><th>ГРН</th><th>Пакет</th><th className="num">Кол-во</th><th aria-label="Убрать" /></tr></thead><tbody>
      {added.map((pick, index) => <tr key={`${pick.lot.id}:${index}`}>
        <td className="fb-loc" data-label="Место">{pick.lot.storage_location || "—"}</td><td className="text">{pick.lot.name || pick.lot.article}</td><td>{pick.lot.article && pick.lot.article !== pick.lot.name ? pick.lot.article : "—"}</td><td>{pick.lot.grn}</td><td>{pick.lot.package || "—"}</td><td className="num">{formatQty(pick.qty, pick.lot.unit)}</td>
        <td><button type="button" className="link-button danger-link" aria-label={`Удалить позицию ${index + 1}`} onClick={() => setAdded((current) => current.filter((_, at) => at !== index))}>✕</button></td>
      </tr>)}
      {shorts.map((item) => <tr key={`short:${item.key}`} className="muted-row">
        <td>—</td><td className="text">{item.name}</td><td>{item.article && item.article !== item.name ? item.article : "—"}</td><td colSpan={2}>не хватает на складе</td><td className="num">{formatQty(item.qty, item.unit)}</td>
        <td><button type="button" className="link-button danger-link" aria-label={`Убрать недостающее: ${item.name}`} onClick={() => setShorts((current) => current.filter((other) => other.key !== item.key))}>✕</button></td>
      </tr>)}
      {!count && <tr><td colSpan={7} className="empty">Пока пусто: впишите «Сколько» у позиции и нажмите «+ Добавить».</td></tr>}
    </tbody></table></div>
    {shorts.length > 0 && <p className="fulfillment-progress">Не хватает на складе: {shorts.map((item) => `${item.name} — ${formatQty(item.qty, item.unit)}`).join("; ")}. Заявка оформится, недостающее останется в ней без ГРН.</p>}
    </section>
    </div>
    {error && <div className="error-banner" role="alert"><FulfillmentErrorText text={error} /></div>}
    <div className="fulfillment-actions">
      {notSaved(errors) && <span className="fb-not-saved" role="alert">{notSaved(errors)}</span>}
      <button type="button" className="secondary" data-window-close="" onClick={onClose}>Отмена</button>
      <button type="button" className="primary" disabled={saving || !count} onClick={() => void submit()}>Оформить заявку{count ? ` (${count} поз.)` : ""}</button>
    </div>
    {askTyped && <PageWindow label="Вписано, но не добавлено" size="confirm" close={() => setAskTyped(false)} initialFocus="[data-main]"><div className="panel confirm-panel">
      <h2>Вписано, но не добавлено: {typed.length} {plural(typed.length, ["строка", "строки", "строк"])}</h2>
      <ul className="fb-typed">{typed.map((item) => <li key={item.field}>{item.name} — {item.amount > 0 ? `${item.text} ${item.unit}` : `«${item.text}» — не количество`} · {item.at}</li>)}</ul>
      <div className="form-actions">
        <button type="button" className="secondary" onClick={() => setAskTyped(false)}>Отмена</button>
        <button type="button" className={addable.length ? "secondary" : "primary"} data-main={addable.length ? undefined : ""} onClick={() => { setAskTyped(false); void submit(true); }}>Создать без них</button>
        {addable.length > 0 && <button type="button" className="primary" data-main="" onClick={() => { setAskTyped(false); add(addable.map((item) => item.field)); }}>Добавить все</button>}
      </div>
    </div></PageWindow>}
  </div></PageWindow>;
}

/** Строки заявки по одной позиции расчёта: подобранные партии и, без партии, всё, чего не хватило (обход 26.12, KIT-03) —
 *  в сумме ровно «Нужно». Недостающее носит артикул и название подобранной партии, если она одна такая: это та же позиция.
 *  Партия в другой единице не идёт: сервер её не зарезервирует, потребность ждёт в единице расчёта. */
export function calcDraft(line: FulfillmentCalcLine): FulfillmentDraftLine[] {
  const micro = (value: unknown) => Math.round(Number(value) * 1e6);
  const text = (value: number) => String(value / 1e6);
  const need = micro(line.qty);
  if (!(need > 0)) return [];
  const picks = line.picks.filter((item) => micro(item.qty) > 0 && !unitConflict(item.unit, line.unit));
  const drafts = picks.map((item) => ({
    article: item.article, name: item.name || item.article || line.name, unit: item.unit || line.unit || "шт", requirement: micro(item.qty), lot_id: item.lot_id as string | undefined,
  }));
  let rest = need - drafts.reduce((sum, item) => sum + item.requirement, 0);
  // Подбор округлён до сотых: крошка — к последней партии, а не отдельной ждущей строкой.
  if (drafts.length && Math.abs(rest) < 10_000) { drafts[drafts.length - 1].requirement += rest; rest = 0; }
  if (rest > 0) {
    const same = new Set(drafts.map(linePositionKey)).size === 1 ? drafts[0] : undefined;
    drafts.push({ article: same?.article ?? "", name: same?.name ?? line.name, unit: same?.unit ?? (line.unit || "шт"), requirement: rest, lot_id: undefined });
  }
  return drafts.map(({ lot_id, requirement, ...item }) => ({ ...item, requirement: text(requirement), ...(lot_id ? { lot_id } : {}) }));
}

/** «Недобор» заявки: чего расчёту не хватило и позиции, у которых в расчёте нет количества. */
function calcNotes(lines: FulfillmentCalcLine[]) {
  return lines.flatMap((line) => {
    if (!(Number(line.qty) > 0)) return [`${line.name}: в расчёте нет количества`];
    const short = calcDraft(line).find((item) => !item.lot_id);
    // Партия есть, но в другой единице: без причины «не хватает» послало бы закупать то, что лежит на складе.
    const other = [...new Set(line.picks.filter((item) => unitConflict(item.unit, line.unit)).map((item) => item.unit))].join(", ");
    return short ? [`${short.name}: ${line.found ? "не хватает" : "нет на складе —"} ${formatQty(short.requirement, short.unit)}${other ? `, на складе есть в другой единице (${other}) — исправьте единицу партии` : ""}`] : [];
  });
}

/* «Заявка по расчёту» (SUPPLYMAP IssueCalc.html → issueCalcPreview → queueIssueRequest): ссылка на расчёт (Google
   Таблица с листом ЗКП) и склад → позиции расчёта, подобранные по складу FIFO: подобрано / недобор / нет на складе.
   «Оформить» шлёт подобранные партии и строками без партии — недостающее; оно же записано в НЕДОБОР заявки. */
function CalcRequestForm({ onClose, onCreated }: { onClose: () => void; onCreated: (answer: CreatedRequest) => Promise<void> }) {
  const key = useRef(crypto.randomUUID());
  const form = useRef<HTMLDivElement>(null);
  const [url, setUrl] = useState("");
  const [purpose, setPurpose] = useState("");
  const [deadline, setDeadline] = useState("");
  const [warehouse, setWarehouse] = useState("ЦАР");
  const [lines, setLines] = useState<FulfillmentCalcLine[] | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [tried, setTried] = useState(false);
  const [urlError, setUrlError] = useState("");
  // Ответ на прежние ссылку и склад не применяется: подбор — только того, что стоит в полях.
  const asked = useRef(0);
  function forget(why: string) {
    asked.current += 1;
    setBusy(false);
    setMessage(lines || busy ? why : "");
    setLines(null);
    setNote("");
  }

  async function pick() {
    setError("");
    setMessage("");
    setUrlError("");
    if (!url.trim()) { setUrlError("Вставьте ссылку на расчёт"); return; }
    const ask = ++asked.current;
    setBusy(true);
    setMessage("Читаю расчёт и подбираю по складу…");
    try {
      const result = await fulfillmentApi.calcPreview(url.trim(), warehouse);
      if (ask !== asked.current) return;
      setLines(result.lines);
      setNote(result.note ?? "");
      if (result.project && !purpose) setPurpose(result.project);
      setMessage("");
    } catch (reason) {
      if (ask !== asked.current) return;
      setMessage("");
      setError(reason instanceof Error ? reason.message : "Расчёт не прочитан");
    } finally {
      if (ask === asked.current) setBusy(false);
    }
  }

  async function send() {
    setError("");
    if (!lines) return;
    setTried(true);
    if (!purpose.trim() || !deadline) { focusMissing(form.current, purpose); return; }
    if (!draft.length) return;
    setBusy(true);
    try {
      const answer: CreatedRequest = await fulfillmentApi.create({
        purpose: purpose.trim(), deadline, lines: draft,
        // Строка в журнале заявки — обычными пробелами (неразрывные нужны только на экране).
        short_note: calcNotes(lines).map((text) => text.replace(/\s/g, " ")),
      }, key.current);
      key.current = crypto.randomUUID();
      await onCreated(answer);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Заявка не создана");
    } finally {
      setBusy(false);
    }
  }

  // Счёт — по тем же строкам, что уйдут в заявку, а не по `short` сервера: партию в другой единице он считает подобранной.
  const waitsIn = (line: FulfillmentCalcLine) => calcDraft(line).some((item) => !item.lot_id);
  const full = lines?.filter((line) => line.found && Number(line.qty) > 0 && !waitsIn(line)).length ?? 0;
  const part = lines?.filter((line) => line.found && waitsIn(line)).length ?? 0;
  const missing = lines?.filter((line) => !line.found).length ?? 0;
  const draft = lines ? lines.flatMap(calcDraft) : [];
  const waits = draft.filter((line) => !line.lot_id);
  const count = new Set(draft.map(linePositionKey)).size;

  const errors = headErrors(tried, purpose, deadline);
  return <PageWindow label="Заявка по расчёту" close={onClose} size="l" dirty={Boolean(url.trim() || purpose.trim() || deadline || lines)}><div ref={form} className="panel fulfillment-create issue-picked" role="form" aria-label="Заявка по расчёту">
    <WindowHead title="Заявка по расчёту" close={onClose} />
    <div className="fb-create-head is-calc">
      <label className="fb-create-search">Ссылка на расчёт *<input aria-label="Ссылка на расчёт" placeholder="Google Таблица с листом ЗКП" value={url} aria-invalid={Boolean(urlError)} aria-describedby={urlError ? "fb-calc-url" : undefined} onChange={(event) => { setUrl(event.target.value); setUrlError(""); forget("Ссылка сменилась — нажмите «Подобрать» заново."); }}
        // Enter подбирает только из поля ссылки: в «Назначении» и «Дедлайне» он перечитал бы расчёт заново.
        onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); if (!busy) void pick(); } }} />
        <FieldError id="fb-calc-url" text={urlError} /></label>
      <label>Склад<select aria-label="Склад расчёта" value={warehouse} onChange={(event) => { setWarehouse(event.target.value); forget("Склад сменился — нажмите «Подобрать» заново."); }}><option>ЦАР</option><option>ЖУК</option></select></label>
      <button type="button" className="secondary" disabled={busy} onClick={() => void pick()}>Подобрать</button>
      <label>Назначение *<input name="purpose" autoComplete="off" aria-label="Назначение по расчёту" value={purpose} aria-invalid={Boolean(errors.purpose)} aria-describedby={errors.purpose ? "fb-calc-purpose" : undefined} onChange={(event) => setPurpose(event.target.value)} />
        <FieldError id="fb-calc-purpose" text={errors.purpose} /></label>
      <label>Дедлайн *<input name="deadline" aria-label="Дедлайн по расчёту" type="date" value={deadline} aria-invalid={Boolean(errors.deadline)} aria-describedby={errors.deadline ? "fb-calc-deadline" : "fb-calc-past"} onChange={(event) => setDeadline(event.target.value)} />
        <FieldError id="fb-calc-deadline" text={errors.deadline} /><PastDeadline id="fb-calc-past" deadline={deadline} /></label>
    </div>
    {message && <p className="fulfillment-progress" role="status">{message}</p>}
    {lines && <>
      <p className="fulfillment-progress">Позиций: {lines.length} · полностью: {full} · с недобором: {part} · нет на складе: {missing}</p>
      {note && <p className="fulfillment-progress">{note}</p>}
      <div className="table-wrap"><table className="grid wide fb-cards"><thead><tr><th>Позиция расчёта</th><th className="num">Нужно</th><th>Подобрано (FIFO)</th><th>Статус</th></tr></thead><tbody>
        {lines.map((line, index) => <tr key={`${line.name}:${index}`}>
          <td className="text">{line.name}</td><td className="num" data-label="Нужно">{formatQty(line.qty, line.unit)}</td>
          <td data-label="Подобрано (FIFO)">{line.picks.map((item) => `${item.grn}${item.package ? `·п${item.package}` : ""}: ${formatQty(item.qty, item.unit || line.unit)}${unitConflict(item.unit, line.unit) ? " — другая единица, не берётся" : item.reserved ? ` (резерв под заявку ${formatNumber(item.reserved)})` : ""}`).join(", ") || "—"}</td>
          <td data-label="Статус">{!(Number(line.qty) > 0) ? "в расчёте нет количества" : !line.found ? "нет на складе" : Number(calcDraft(line).find((item) => !item.lot_id)?.requirement ?? 0) > 0 ? `недобор ${formatQty(calcDraft(line).find((item) => !item.lot_id)!.requirement, line.unit)}` : "✓"}{fractionOfPiece(Number(line.qty), line.unit) && <small className="fb-field-warn">{FRACTION_NOTE}</small>}</td>
        </tr>)}
      </tbody></table></div>
      {waits.length > 0 && <p className="fulfillment-progress">Не хватает на складе: {waits.map((item) => `${item.name} — ${formatQty(item.requirement, item.unit)}`).join("; ")}. Заявка оформится, недостающее останется в ней без ГРН.</p>}
    </>}
    {error && <div className="error-banner" role="alert"><FulfillmentErrorText text={error} /></div>}
    <div className="fulfillment-actions">
      {notSaved(errors) && <span className="fb-not-saved" role="alert">{notSaved(errors)}</span>}
      <button type="button" className="secondary" data-window-close="" onClick={onClose}>Отмена</button>
      <button type="button" className="primary" disabled={busy || !count} onClick={() => void send()}>Оформить заявку{count ? ` (${count} поз.)` : ""}</button>
    </div>
  </div></PageWindow>;
}
