import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { ApiError } from "./api";
import { boxTitle } from "./BoxLabel";
import { formatMoment, formatNumber } from "./format";
import { shopNow, parseServerTime } from "./serverTime";
import { PageWindow } from "./PageWindow";
import { defectLabel } from "./QcDefectPicker";
import { USE_AS_IS_CLAUSE, boxUseAsIsRefusal } from "./QcRejectWindow";
import { RowActionMenu } from "./RowActionMenu";
import { qualityApi, type QcBoardGroup, type QcBoardItem, type QcBoxRework, type QcDisposition, type QcPieceState, type QcProject, type QcProjectKb, type QcRejectionPiece, type QcRejectionPieces, type QcRejectionRow } from "./qualityApi";
import "./qcDecision.css";

/* «Брак и доработка» доски ОТК (27.12.2026): брак цеха, коробок и изделий и всё, что вернулось с доработки, — одной таблицей
   вместо «Брак — решение» и «Доработка»; строка — одно дело, в её ячейке — её следующий шаг. «Доработка» не списание: штуки на
   доработке КБ должны. Каждое действие предлагается тому, кто может, и в том состоянии, которое примет сервер; отказ сервера
   (409/422/403) — его словами в окне, строка обновляется. */

/** КБ по изделиям: где принимают решение вместо действий по коробке. */
export const BY_ITEMS_NOTE = "решение по изделию — в карточке изделия";
const WEEK_MS = 7 * 24 * 3600 * 1000;

/** Слова цеха для состояний изделия брака коробки — одни и те же в таблице, окнах и итоге. */
export const PIECE_WORDS: Record<QcPieceState, string> = {
  pending: "Брак — решение",
  rework: "На доработке",
  rechecking: "Вернулось, ждёт ОТК",
  accepted: "Принято после доработки",
  rejected_again: "Снова брак",
  conceded: "Допущено по акту",
  scrapped: "Списано",
  use_as_is: "Решено «как есть» до 22.12 — выбыло из КБ",
};
const PIECE_TONES: Record<QcPieceState, string> = {
  pending: "tone-danger", rework: "tone-warn", rechecking: "tone-info", accepted: "tone-ok", rejected_again: "tone-danger",
  conceded: "tone-ok", scrapped: "tone-danger", use_as_is: "tone-danger",
};
/** Тон плашки «Где сейчас» — токенами общей плашки статуса (`.status-chip`). */
const PIECE_TONE: Record<DefectRow["state"], string> = { pending: "danger", rework: "warning", rechecking: "info", accepted: "success", rejected_again: "danger",
  conceded: "success", scrapped: "neutral", use_as_is: "neutral", decided: "neutral" };
const STATES: QcPieceState[] = ["pending", "rework", "rechecking", "accepted", "rejected_again", "conceded", "scrapped", "use_as_is"];

export type PieceCounts = Record<QcPieceState, number>;

/** Штуки брака по состояниям; ключа нет (старый сервер) — 0. Брак без решения и без журнала — все штуки ждут решения. */
export function pieceCounts(row: QcRejectionRow): PieceCounts {
  const counts = Object.fromEntries(STATES.map((state) => [state, Math.max(0, Number(row.pieces?.[state] ?? 0) || 0)])) as PieceCounts;
  if (!row.decision && !STATES.some((state) => counts[state])) counts.pending = row.rejected;
  return counts;
}
const total = (counts: PieceCounts) => STATES.reduce((sum, state) => sum + counts[state], 0);

/** «КБ4» — последний отрезок «831К..КБ4». */
const kbOf = (item: string) => item.split(".").pop() || item;

export interface ReworkRow {
  row: QcRejectionRow;
  counts: PieceCounts;
  project: string;
  kb: string;
  /** КБ принимается коробкой (партией) — сдать после доработки можно; false — по изделиям; null — КБ нет на доске. */
  batch: boolean | null;
  /** Сплошной контроль КБ словами («сплошной — замер каждой штуки»): выборка ОТК не прошла; "" — нет. */
  fullControl: string;
  /** Есть штуки на доработке или сданные после неё — КБ их должен. */
  open: boolean;
}

/** Выборка ОТК не прошла (в том числе из-за брака коробки) — контроль сплошной; что это значит для штук КБ, словами. */
export const fullControlText = (kb: Pick<QcProjectKb, "escalated" | "vswr_mode"> | undefined): string =>
  !kb?.escalated ? "" : kb.vswr_mode === "none" ? "сплошной — проверка каждой штуки" : "сплошной — замер каждой штуки";

/** Брак коробки с решением, у которого штуки на доработке или сданы после неё, и решённый за 7 дней
 *  (ошибочное решение можно исправить). Должные — выше, старые — ниже. */
export function reworkRows(rejections: QcRejectionRow[], projects: QcProject[], now = shopNow().getTime()): ReworkRow[] {
  const kbs = projects.flatMap((project) => project.kbs.map((kb) => ({ project, kb })));
  const rows: ReworkRow[] = [];
  for (const row of rejections) {
    if (!row.decision) continue;
    const counts = pieceCounts(row);
    const open = counts.rework + counts.rechecking > 0;
    const decided = parseServerTime(row.decision.decided_at)?.getTime() ?? 0;
    if (!open && decided < now - WEEK_MS) continue;
    // Старый ответ без `task_id`: КБ по номеру коробки — только если такой один на доске («КБ1» есть почти у каждого проекта).
    const byItem = row.task_id ? [] : kbs.filter((entry) => entry.kb.item === row.item);
    const found = row.task_id ? kbs.find((entry) => entry.kb.task_id === row.task_id) : byItem.length === 1 ? byItem[0] : undefined;
    rows.push({ row, counts, open, project: row.project ?? found?.project.project ?? "", kb: kbOf(row.item_index || row.item), fullControl: fullControlText(found?.kb),
      batch: row.by_items !== undefined ? !row.by_items : found ? found.kb.batch : null });
  }
  return rows.sort((left, right) => Number(right.open) - Number(left.open)
    || (right.row.decision?.decided_at ?? "").localeCompare(left.row.decision?.decided_at ?? ""));
}

/** `refused` — почему сервер этот вариант не примет: известно заранее (класс дефекта СТО). */
export interface ReplaceOption { disposition: QcDisposition; hint: string; refused?: string }

/** Куда можно «Исправить решение» — ровно команды таблицы T2 (`docs/architecture/production.md`, «решение × состояние
 *  штуки»): из «Доработки» в «Списание» — пока есть штуки на доработке; остальное — пока ВСЕ штуки в одном состоянии.
 *  Почему нельзя, экран не сочиняет: класс дефекта сервер называет в строке брака (`use_as_is_refusal`; старый ответ без
 *  него — вариант открыт, отказ придёт на запись), замер после доработки он проверяет при записи. */
export function replaceOptions(entry: ReworkRow): ReplaceOption[] {
  const before = entry.row.decision?.disposition;
  if (!before || entry.row.by_items) return [];
  const counts = entry.counts;
  const all = total(counts);
  const refused = boxUseAsIsRefusal(entry.row.defect_character, entry.row.defect_description, (entry.row as RowWithRefusal).use_as_is_refusal);
  const concede = (pieces: number): ReplaceOption => ({ disposition: "Использовать как есть", ...(refused ? { refused } : {}),
    hint: `${pieces} шт принимаются новой коробкой; паспорта — после обычных проверок ОТК. Проверка не пройдёт — решение не изменится` });
  const rework = (pieces: number): ReplaceOption => ({ disposition: "Доработка",
    hint: `${pieces} шт вернутся монтажнику «На доработке»; КБ не готов, пока их не примут после доработки или не спишут` });
  const options: ReplaceOption[] = [];
  if (before === "Доработка" && counts.rework) {
    options.push({ disposition: "Списание", hint: `${counts.rework} шт на доработке будут списаны`
      + (counts.rechecking ? `; ${counts.rechecking} шт, сданные после доработки, решит ОТК приёмкой их коробки` : "") });
    if (counts.rework === all) options.push(concede(all));
  } else if (before === "Списание" && all && counts.scrapped === all) {
    options.push(rework(all), concede(all));
  } else if (before === "Использовать как есть" && all && counts.use_as_is === all) {   // до шага T2 решение только записывалось
    options.push(rework(all), { disposition: "Списание", hint: `${all} шт будут списаны` });
  }
  return options;
}

/** Ключ ответа `GET /qc/rejections` с 27.12: "" — «как есть» по классу дефекта можно; ключа нет — старый сервер. */
type RowWithRefusal = QcRejectionRow & { use_as_is_refusal?: string };

export interface ReworkRights { canHandIn: boolean; canDecide: boolean }

/** Какие действия есть у строки: кому можно и в каком состоянии сервер их примет. КБ по изделиям — никаких действий по
 *  коробке: решение по изделию — в карточке изделия. */
export function rowActions(entry: ReworkRow, rights: ReworkRights) {
  if (entry.row.by_items) return { handIn: false, scrap: false, cancel: false, replace: false };
  const rework = entry.row.decision?.disposition === "Доработка";
  const counts = entry.counts;
  const waitingBox = entry.row.rework_boxes ? entry.row.rework_boxes.some((box) => !box.inspected) : true;
  return {
    handIn: rights.canHandIn && rework && counts.rework > 0 && entry.batch !== false,
    scrap: rights.canDecide && rework && counts.rework > 0,
    // После «Исправить решение» сдачу сервер уже не отменит: только пока решение «Доработка».
    cancel: rights.canHandIn && rework && counts.rechecking > 0 && waitingBox,
    replace: rights.canDecide && Boolean(entry.row.version) && replaceOptions(entry).length > 0,
  };
}

/** Штуки перед своим действием: «2 шт [Сдать в ОТК…]»; ноль — «—». Одна ячейка и на доске, и в «Моих заданиях». */
export const PieceCell = ({ value, tone, children }: { value: number; tone?: string; children?: ReactNode }) =>
  <span className="qcr-cell"><span className="qcr-n tabular">{value ? <><b className={tone}>{value}</b>{"\u00a0"}шт</> : <span className="qcb-zero">—</span>}</span>{children}</span>;

export type ReworkWindowKind = "handin" | "cancel" | "scrap" | "replace" | "pieces";

/** Брак — решение · на доработке · вернулось, ждёт ОТК · решено — отбор таблицы; «все» — открытое, без решённого. */
export type DefectFilter = "open" | "pending" | "rework" | "rechecking" | "closed";
const filterOf = (state: DefectRow["state"]): DefectFilter =>
  state === "pending" || state === "rework" || state === "rechecking" ? state : "closed";

/** Строка таблицы «Брак и доработка»: одно дело — штуки одного брака в одном состоянии. Брак коробки, чьи штуки в разных
 *  состояниях, — строка на состояние: у каждой свой следующий шаг, а «Шт» строк складываются в счётчики доски. */
export interface DefectRow {
  key: string;
  /** `decided` — решено, а штук по состояниям в ответе нет (старый сервер). */
  state: QcPieceState | "decided";
  /** `rest` — на доработке по счёту КБ, но поштучно не названо (КБ уже отгружена, брак коробок не прочитан). */
  kind: "shop" | "box" | "item" | "rest";
  number: string; project: string; kb: string; taskId: string;
  /** «КБ1.4» или «коробка …»; `title` — полный заводской номер. */
  product: string; title: string; pieces: number; defect: string; place: string; who: string; at: string | null;
  /** «сплошной — …» — выборка ОТК КБ не прошла. */
  fullControl: string;
  /** Брак коробки у КБ, которую ОТК решает по изделиям: действий по коробке сервер не примет. */
  byItems: boolean;
  /** Задание отменено: в проектах доски его нет, а брак по нему ещё ждёт решения — решить его можно только здесь. */
  cancelled?: boolean;
  /** Решение словами: что, акт, кто и когда («Кто отметил» — про сам брак). */
  decision?: string;
  group?: QcBoardGroup;
  item?: QcBoardItem;
  entry?: ReworkRow;
  /** Коробка после доработки, которая ждёт ОТК. */
  waitingBox?: { id: string; name: string };
}

type Verdict = Pick<QcBoardItem, "defects" | "defect_character" | "defect_description" | "reason">;
/** Дефекты изделия: что — отдельно от «где и что именно»; старые решения — характер и описание. */
function itemDefects(item: Verdict): { defect: string; place: string } {
  if (item.defects?.length) return { defect: item.defects.map(defectLabel).join("; "), place: item.defects.map((entry) => entry.location).filter(Boolean).join("; ") };
  return { defect: item.defect_character, place: item.defect_description || item.reason };
}

/** Состояние изделия доски, если оно — дело этой таблицы. Вернулось с доработки — попытка вторая и дальше: ждёт ОТК снова. */
function itemState(item: QcBoardItem, now: number): QcPieceState | null {
  if (item.state === "rejected") return "pending";
  if (item.state === "rework") return "rework";
  if (item.state === "waiting" || item.state === "open") return item.attempt > 1 ? "rechecking" : null;
  // Решение по браку изделия — за те же 7 дней, что у коробок.
  if (!item.disposition || (parseServerTime(item.disposed_at ?? "")?.getTime() ?? 0) < now - WEEK_MS) return null;
  return item.state === "scrapped" ? "scrapped" : item.state === "accepted" && item.disposition === "Использовать как есть" ? "conceded" : null;
}

type Ruling = { disposition?: string | null; act_reference?: string; by?: string; at?: string | null };
const rulingText = ({ disposition, act_reference, by, at }: Ruling) => disposition ? [disposition, act_reference, by, formatMoment(at ?? null)].filter(Boolean).join(" · ") : undefined;

/** Все строки «Брак и доработка»: брак цеха и коробок без решения, штуки решённого брака коробок по состояниям, изделия. Штуки
 *  «на доработке» в сумме равны счётчику «На доработке» доски: чего строки не назвали — строкой со счётом (обход 26.12:
 *  счётчик 7, список пуст). Брак коробок ещё не прочитан (null) или не загрузился — его штуки стоят в той же строке со счётом:
 *  она говорит только «на доработке N шт», а не чьи это штуки. Отменённые задания доска не ведёт — и таблица тоже, кроме брака без
 *  решения: решить его больше негде, строка так и говорит — «задание отменено». */
export function defectRows(groups: QcBoardGroup[], projects: QcProject[], rejections: QcRejectionRow[] | null, now = shopNow().getTime()): DefectRow[] {
  const rows: DefectRow[] = [];
  const kbs = new Map(projects.flatMap((project) => project.kbs.map((kb) => [kb.task_id, { project, kb }] as const)));
  const byItems = new Set((rejections ?? []).filter((row) => row.by_items).map((row) => row.id));
  const named = new Map<string, number>();
  const name = (taskId: string, count: number) => named.set(taskId, (named.get(taskId) ?? 0) + count);
  const waitingBoxes = new Map(groups.flatMap((group) => group.kind === "batch" && group.box ? [[group.box.id, Number(group.box.available) || 0] as const] : []));
  for (const group of groups) {
    const cancelled = Boolean(group.task?.cancelled);
    const base = { cancelled, project: group.task?.project ?? "", kb: group.task ? kbOf(group.task.item) : "", taskId: group.task?.id ?? "", group,
      fullControl: fullControlText(kbs.get(group.task?.id ?? "")?.kb), byItems: false };
    if (group.kind === "defect" && group.defect) {
      const defect = group.defect;
      rows.push({ ...base, key: group.key, state: "pending", kind: "shop", number: defect.number, product: "", title: "", pieces: Number(defect.quantity) || 0,
        defect: defect.character, place: defect.description, who: defect.operator, at: group.handed_at });
    } else if (group.kind === "box_reject" && group.rejection) {
      const reject = group.rejection;
      rows.push({ ...base, key: group.key, state: "pending", kind: "box", number: reject.defect_number ?? "", ...boxProduct(reject.box, base.project, base.kb),
        pieces: reject.rejected, defect: reject.character, place: reject.description, who: reject.inspector ?? "", at: group.handed_at, byItems: byItems.has(reject.id) });
    } else if (group.kind === "items" && group.task) {
      for (const item of group.items) {
        const state = itemState(item, now);
        if (!state || (cancelled && state !== "pending")) continue;
        // Попытка после доработки уже открыта — своего решения у неё нет: что перепроверять, говорит прошлая.
        const last = item.before_rework ?? item;
        rows.push({ ...base, key: `${group.key}:${item.serial_id}`, state, kind: "item", number: last.defect_number ?? "", product: item.short.replace(/^\./, "") || item.factory_number || "",
          title: item.factory_number ?? "", pieces: 1, ...itemDefects(last), who: last.inspector, at: last.decided_at,
          decision: rulingText({ ...last, by: last.disposed_by, at: last.disposed_at }), item });
        if (state === "rework") name(group.task.id, 1);
      }
    }
  }
  for (const entry of rejections ? reworkRows(rejections, projects, now) : []) {
    const { row, counts } = entry;
    if (row.cancelled) continue;
    const base = { kind: "box" as const, number: row.defect_number ?? "", project: entry.project, kb: entry.kb, taskId: row.task_id ?? "",
      ...boxProduct(row.box_code || row.box_number || "", entry.project, entry.kb), defect: row.defect_character, place: row.defect_description,
      who: row.inspector ?? "", at: row.inspected_at, decision: rulingText({ ...row.decision, by: row.decision?.decided_by, at: row.decision?.decided_at }), fullControl: entry.fullControl, byItems: Boolean(row.by_items), entry };
    for (const state of STATES) {
      // Брак, решённый по изделиям: его решённые штуки — сами изделия, они стоят своими строками.
      if (!counts[state] || (row.by_items && filterOf(state) === "closed")) continue;
      let left = counts[state];
      // Вернулись несколькими коробками — строка на коробку: ОТК принимает коробку, и кнопка называет её штуки.
      if (state === "rechecking") for (const box of row.rework_boxes ?? []) {
        const pieces = Math.min(left, waitingBoxes.get(box.id) ?? 0);
        if (box.inspected || !pieces) continue;
        rows.push({ ...base, key: `${row.id}:${state}:${box.id}`, state, pieces, waitingBox: { id: box.id, name: box.code || box.number } });
        left -= pieces;
      }
      if (left) rows.push({ ...base, key: `${row.id}:${state}`, state, pieces: left });
    }
    if (!total(counts) && !row.by_items) rows.push({ ...base, key: `${row.id}:decided`, state: "decided", pieces: row.rejected });
  }
  // Старый ответ без `task_id`: чьи это штуки, не узнать — остаток не выдумываем.
  if ((rejections ?? []).every((row) => row.task_id)) {
    for (const row of rejections ?? []) name(row.task_id!, pieceCounts(row).rework);
    for (const { project, kb } of kbs.values()) {
      const rest = kb.counts.rework - (named.get(kb.task_id) ?? 0);
      if (rest > 0) rows.push({ key: `rest:${kb.task_id}`, state: "rework", kind: "rest", number: "", project: project.project, kb: kb.kb, taskId: kb.task_id, product: "", title: "",
        pieces: rest, defect: "", place: "", who: "", at: null, fullControl: "", byItems: false });
    }
  }
  const order: DefectFilter[] = ["pending", "rechecking", "rework", "closed"];
  return rows.sort((left, right) => order.indexOf(filterOf(left.state)) - order.indexOf(filterOf(right.state)) || (right.at ?? "").localeCompare(left.at ?? ""));
}

/** «коробка 27.12·С01·4»: проект и КБ, с которых начинается код коробки, уже стоят в своих колонках; код целиком — в подсказке. */
function boxProduct(code: string, project: string, kb: string): { product: string; title: string } {
  const head = `${project}·${kb}·`;
  return code ? { product: `коробка ${code.startsWith(head) ? code.slice(head.length) : code}`, title: `коробка ${code}` } : { product: "", title: "" };
}

const inFilter = (row: DefectRow, filter: DefectFilter) => filter === "open" ? filterOf(row.state) !== "closed" : filterOf(row.state) === filter;
/** Штуки отбора — сумма «Шт» его строк. */
export const defectPieces = (rows: DefectRow[], filter: DefectFilter) => rows.reduce((sum, row) => sum + (inFilter(row, filter) ? row.pieces : 0), 0);

const FILTERS: Array<[DefectFilter, string]> = [["open", "Открытые"], ["pending", PIECE_WORDS.pending], ["rework", PIECE_WORDS.rework], ["rechecking", PIECE_WORDS.rechecking], ["closed", "Решено по браку ОТК"]];

/** Отбор таблицы чипами со счётом штук. */
export function DefectFilters({ rows, filter, onFilter }: { rows: DefectRow[]; filter: DefectFilter; onFilter: (next: DefectFilter) => void }) {
  return <div className="calendar-chips qcb-filters" role="group" aria-label="Отбор: где сейчас">{FILTERS.map(([id, label]) => <button key={id} type="button"
    className={`calendar-chip${id === "closed" ? " apart" : ""}${filter === id ? " active" : ""}`} aria-pressed={filter === id} onClick={() => onFilter(id)}>{label} <b className="tabular">{formatNumber(defectPieces(rows, id))}</b></button>)}</div>;
}

interface Step { label: string; run: () => void; primary?: boolean; title?: string }
export interface DefectRights extends ReworkRights { canQuality: boolean }

/** Вкладка «Брак и доработка»: одна таблица коробок и изделий, у строки — её следующий шаг, редкие действия — в «⋯». Каждое
 *  действие предлагается тому, кто может, и в том состоянии, которое примет сервер. `onChanged` — перечитать доску. */
export function QcDefectsTab({ rows, filter, projects, loading = false, error, canQuality, canHandIn, canDecide, onChanged, onDecide, onOpenItem, onOpenProject }: DefectRights & {
  rows: DefectRow[]; filter: DefectFilter; projects: QcProject[]; loading?: boolean; error: string;
  onChanged: () => void | Promise<void>;
  onDecide: (group: QcBoardGroup, item?: QcBoardItem) => void;
  onOpenItem: (taskId: string, serialId: string) => void;
  onOpenProject: (project: QcProject, serialId?: string, taskId?: string, box?: { id: string; name: string; missed: string }) => void;
}) {
  const [opened, setOpened] = useState<{ kind: ReworkWindowKind; entry: ReworkRow } | null>(null);
  const [done, setDone] = useState("");
  const shown = rows.filter((row) => inFilter(row, filter));
  const withControl = shown.some((row) => row.fullControl);   // колонка — только когда есть что сказать
  const width = withControl ? 13 : 12;
  // Окно держит свежую строку (после обновления доски), а если строки больше нет — последнюю увиденную.
  const current = opened ? rows.find((row) => row.entry?.row.id === opened.entry.row.id)?.entry ?? opened.entry : null;
  const act = (kind: ReworkWindowKind, entry: ReworkRow) => () => { setDone(""); setOpened({ kind, entry }); };
  const finish = (message: string) => { setOpened(null); setDone(message); void onChanged(); };

  /** Шаги строки: `main` — кнопка, `more` — «⋯», `open` — нажатие на саму строку (открыть предмет). */
  function steps(row: DefectRow): { main?: Step; more: Step[]; open?: () => void } {
    const { entry, group, item } = row;
    const project = projects.find((one) => one.kbs.some((kb) => kb.task_id === row.taskId));
    if (item) {
      const open = () => { setDone(""); onOpenItem(row.taskId, item.serial_id); };
      if (row.state === "pending" && canDecide) return { main: { label: "Решение…", primary: true, run: () => { setDone(""); onDecide(group!, item); } }, more: [], open };
      return { main: { label: row.state === "rechecking" && canQuality ? "Проверить" : "Открыть", primary: row.state === "rechecking" && canQuality, run: open }, more: [], open };
    }
    if (row.kind === "rest") {
      const open = project && (() => onOpenProject(project, undefined, row.taskId));
      return { main: open && { label: "Открыть", run: open }, more: [], open };
    }
    if (!entry) {   // брак цеха или коробки без решения: своей карточки нет, предмет строки — решение
      const open = canDecide && !row.byItems ? () => { setDone(""); onDecide(group!); } : undefined;
      return { main: open && { label: "Решение…", primary: true, run: open }, more: [], open };
    }
    const open = act("pieces", entry);
    if (row.byItems) return { more: [], open };
    const can = rowActions(entry, { canHandIn, canDecide });
    const pieces: Step = { label: "Открыть", run: open };
    const fix: Step = { label: "Исправить решение…", run: act("replace", entry) };
    if (row.state === "rework") {
      const rare = [...(can.scrap ? [{ label: "Списать остаток…", run: act("scrap", entry) }] : []), ...(can.replace ? [fix] : [])];
      return { main: can.handIn ? { label: "Сдать в ОТК…", title: "Сдать после доработки", run: act("handin", entry) } : pieces, more: rare, open };
    }
    if (row.state === "rechecking") {
      const box = row.waitingBox;
      const check = canQuality && project && box ? () => onOpenProject(project, undefined, row.taskId, { ...box, missed: `Коробка ${box.name}: ждёт ОТК, но в списке её нет — обновите страницу` }) : undefined;
      return { main: check ? { label: `Проверить ${formatNumber(row.pieces)} шт`, primary: true, run: check } : pieces,
        more: can.cancel ? [{ label: "Отменить сдачу…", run: act("cancel", entry) }] : [], open };
    }
    // Исправляют штуки, которые решение создало: «Списание» — у списанных, «как есть» до 22.12 — у выбывших.
    return { main: can.replace && (row.state === "scrapped" || row.state === "use_as_is") ? { ...fix, label: "Исправить…" } : pieces, more: [], open };
  }

  const dash = <span className="muted">—</span>;
  return <>
    {error && <p className="error-banner" role="alert">{error}</p>}
    {done && <p className="success-banner" role="status">{done}</p>}
    <div className="qcb-table qcb-defects"><table aria-label="Брак и доработка">
      <thead><tr><th>Брак</th><th className="src">Откуда</th><th>Проект</th><th>КБ</th><th>Изделие</th><th className="num">Шт</th><th>Дефект</th><th>Где и что именно</th><th>Где сейчас</th>
        {withControl && <th>Контроль</th>}<th className="who">Кто отметил</th><th className="when">Когда</th><th className="act">Следующий шаг</th></tr></thead>
      <tbody>{shown.map((row) => {
        const { main, more, open } = steps(row);
        const closed = filterOf(row.state) === "closed";
        const word = row.state === "decided" ? `Решено: ${row.entry?.row.decision?.disposition}` : PIECE_WORDS[row.state];
        const why = row.state === "rework" && row.entry?.batch === false && !row.byItems ? "КБ принимается по изделиям — сдать по коробке нельзя: исправьте решение или спишите остаток" : undefined;
        return <tr key={row.key} className={[row.state === "pending" ? "hot" : closed ? "quiet" : "", open ? "" : "still", row.number ? "" : "nonumber"].filter(Boolean).join(" ") || undefined}
          aria-label={[row.number ? `Брак ${row.number}` : row.title || row.product || `${row.project} ${row.kb}`, word].join(" · ")} tabIndex={open ? 0 : undefined} onClick={open}
          onKeyDown={(event: KeyboardEvent<HTMLElement>) => { if (open && event.key === "Enter" && event.target === event.currentTarget) open(); }}>
          <td className="key tabular">{row.number || "—"}</td>
          <td className="src"><span className={`qcb-tag ${row.kind === "shop" ? "shop" : "idle"}`}>{row.kind === "shop" ? "цех" : "ОТК"}</span></td>
          <td className="pr">{row.project || "Без проекта"}</td><td className="kb">{row.kb || "—"}</td>
          <td className="it tabular" title={row.title || undefined}>{row.product || dash}</td>
          <td className="num tabular q">{formatNumber(row.pieces)}</td>
          <td className="qcb-long" title={row.defect || undefined}><span>{row.defect || dash}</span></td>
          <td className="qcb-long place" title={row.place || undefined}><span>{row.place || dash}</span></td>
          <td className="now"><span className="status-chip" data-tone={PIECE_TONE[row.state]} title={why ?? (row.decision && `Решение: ${row.decision}`)}>{word}</span>{row.cancelled && <span className="qcb-cancelled">задание отменено</span>}</td>
          {withControl && <td className="ctl">{row.fullControl ? <span className="tone-warn" title={`Контроль ${row.fullControl}: выборка ОТК не прошла`}>сплошной</span> : dash}</td>}
          <td className="who">{row.who || dash}</td><td className="tabular when">{formatMoment(row.at) || dash}</td>
          <td className="act"><span className="in" onClick={(event) => event.stopPropagation()}>
            {row.byItems && !main && <span className="muted qcb-elsewhere">{BY_ITEMS_NOTE}</span>}
            {main && <button type="button" className={`${main.primary ? "primary" : "secondary"} small`} title={main.title} onClick={main.run}>{main.label}</button>}
            {more.length > 0 && <RowActionMenu label={`Ещё действия: ${row.number || row.product}`} items={more} />}
          </span></td>
        </tr>;
      })}
        {loading ? <tr className="qcb-empty"><td colSpan={width}>Загрузка…</td></tr> : !shown.length && <tr className="qcb-empty"><td colSpan={width}>
          {error ? <><b>Брак коробок не загрузился</b>Обновите страницу.</> : filter === "open" ? <><b>Брака и доработки нет</b>Здесь будут забракованные изделия и коробки, пока их не примут или не спишут.</>
            : <b>{EMPTY_WORDS[filter]}</b>}</td></tr>}</tbody>
    </table></div>
    {opened && current && <ReworkWindow kind={opened.kind} entry={current} close={() => setOpened(null)} finish={finish} refreshed={onChanged} />}
  </>;
}

const EMPTY_WORDS: Record<Exclude<DefectFilter, "open">, string> = { pending: "Брака на решение нет", rework: "На доработке ничего нет", rechecking: "С доработки ничего не вернулось",
  closed: "За 7 дней решений по браку ОТК нет" };

const subject = (entry: ReworkRow, box?: string) => [entry.project, entry.kb, box ? `коробка брака ${box}` : ""].filter(Boolean).join(" · ");
const label = (entry: ReworkRow) => entry.row.defect_number || "коробки";

/** Изделия брака из `GET …/pieces` — только когда окно открыто; `reload` — после отказа сервера. */
function usePieces(id: string, needed: boolean) {
  const [data, setData] = useState<QcRejectionPieces | null>(null);
  const [loadError, setLoadError] = useState("");
  const [n, setN] = useState(0);
  useEffect(() => {
    if (!needed) return;
    let live = true;
    setLoadError("");
    qualityApi.rejectionPieces(id).then((value) => { if (live) setData(value); })
      .catch((reason) => { if (live) setLoadError(reason instanceof Error ? reason.message : "Изделия брака не загрузились"); });
    return () => { live = false; };
  }, [id, n, needed]);
  return { data, loadError, reload: () => setN((value) => value + 1) };
}

/** Строка брака из ответа «Моих заданий». Ключей состояний нет (старый сервер) — на доработке столько, сколько номеров. */
export function reworkRowOfCard(entry: QcBoxRework): ReworkRow {
  const row: QcRejectionRow = {
    id: entry.inspection_id, box_id: "", box_number: null, box_code: null, item: "", inspected_at: "", rejected: 0,
    defect_number: entry.defect_number, defect_character: "", defect_description: entry.reason, status: "", version: entry.version,
    pieces: entry.pieces ?? { rework: entry.items.length }, decision: entry.decision ?? null, task_id: entry.task_id, project: entry.project,
    item_index: entry.item_index, by_items: entry.by_items, rework_boxes: entry.rework_boxes,
  };
  const counts = pieceCounts(row);
  return { row, counts, project: entry.project ?? "", kb: kbOf(entry.item_index ?? ""), batch: null, fullControl: "", open: counts.rework + counts.rechecking > 0 };
}

/** Окно действия по браку коробки — одно и то же на доске ОТК и в «Моих заданиях»; внутри другого окна встаёт на его место. */
export function ReworkWindow({ kind, entry, close, finish, refreshed }: {
  kind: ReworkWindowKind; entry: ReworkRow; close: () => void; finish: (message: string) => void; refreshed: () => void | Promise<void>;
}) {
  const pieces = usePieces(entry.row.id, kind !== "replace");   // «Исправить решение» хватает строки доски
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  /** Команда: успех — итог словами и окно закрыто (null — записано, но окну есть что сказать: доска перечитана, оно остаётся);
   *  отказ — слова сервера здесь же, строка и изделия перечитаны. */
  async function run(action: () => Promise<string | null>) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const message = await action();
      if (message === null) void refreshed(); else finish(message);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Действие не выполнено");
      if (reason instanceof ApiError) { pieces.reload(); void refreshed(); }
    } finally {
      setBusy(false);
    }
  }
  const shut = () => { if (!busy) close(); };
  const props = { entry, pieces: pieces.data, loadError: pieces.loadError, busy, error, close: shut, run, finish };
  if (kind === "handin") return <HandInWindow {...props} />;
  if (kind === "cancel") return <CancelWindow {...props} />;
  if (kind === "scrap") return <ScrapWindow {...props} />;
  if (kind === "replace") return <ReplaceWindow {...props} />;
  return <PiecesWindow {...props} />;
}

interface WindowProps {
  entry: ReworkRow; pieces: QcRejectionPieces | null; loadError: string; busy: boolean; error: string; close: () => void;
  run: (action: () => Promise<string | null>) => Promise<void>;
  finish: (message: string) => void;
}

/** Шапка окна: что делаем и по какому браку, проект и коробка, «×» — на планшете Esc нет. */
const Head = ({ title, entry, box, close, busy }: { title: string; entry: ReworkRow; box?: string; close: () => void; busy: boolean }) =>
  <div className="manual-stock-head"><h2>{title} · <span className="tabular">{label(entry)}</span></h2><span className="qc-window-head">{subject(entry, box)}</span>
    <button type="button" className="secondary qcw-x" aria-label="Закрыть" disabled={busy} onClick={close}>×</button></div>;

const Loading = ({ pieces, loadError }: { pieces: QcRejectionPieces | null; loadError: string }) =>
  loadError ? <p className="error-banner" role="alert">{loadError}</p> : !pieces ? <p className="empty">Загрузка…</p> : null;

const what = (entry: ReworkRow) => [entry.row.defect_character, entry.row.defect_description].filter(Boolean).join(" — ");

/** Номер со сканера или с клавиатуры → изделие списка: целиком, без «FRX.», или окончание («.КБ4.17», «17»). */
export function matchPiece(pieces: QcRejectionPiece[], text: string): QcRejectionPiece | null {
  const norm = (value: string) => value.trim().toLocaleUpperCase("ru").replace(/\s+/g, "");
  const needle = norm(text);
  if (!needle) return null;
  const exact = pieces.find((piece) => norm(piece.number) === needle || norm(piece.short) === needle);
  if (exact) return exact;
  const tail = needle.startsWith(".") ? needle : `.${needle}`;
  const ends = pieces.filter((piece) => norm(piece.number).endsWith(tail));
  return ends.length === 1 ? ends[0] : null;   // «1» у «.КБ4.1» и «.КБ4.11» — не угадываем
}

function HandInWindow({ entry, pieces, loadError, busy, error, close, run }: WindowProps) {
  const list = (pieces?.pieces ?? []).filter((piece) => piece.state === "rework");
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [scan, setScan] = useState("");
  const [scanNote, setScanNote] = useState("");
  const rows = useRef(new Map<string, HTMLTableRowElement>());
  const chosen = list.filter((piece) => picked.has(piece.serial_id));
  const rest = list.length - chosen.length;
  const toggle = (id: string) => setPicked((current) => { const next = new Set(current); if (next.has(id)) next.delete(id); else next.add(id); return next; });
  function scanned() {
    const piece = matchPiece(list, scan);
    if (piece) { setPicked((current) => new Set(current).add(piece.serial_id)); setScan(""); setScanNote("");
      rows.current.get(piece.serial_id)?.scrollIntoView?.({ block: "nearest" }); }
    else setScanNote(`«${scan.trim()}» — не на доработке по браку ${label(entry)}`);
  }
  const title = "Сдать после доработки";
  return <PageWindow label={`${title} ${label(entry)}`} size="s" close={close} replace initialFocus="input[name=rework-scan]">
    <form className="panel qc-reject qcr-window" onSubmit={(event) => {
      event.preventDefault();
      if (!chosen.length || !pieces) return;
      void run(async () => {
        const result = await qualityApi.reworkHandIn(entry.row.id, chosen.map((piece) => piece.number), pieces.version);
        return `Сдано после доработки ${result.handed} шт по браку ${label(entry)} в коробку ${boxTitle(result.box)} — ждёт ОТК`
          + (result.rest ? `; на доработке осталось ${result.rest} шт` : "");
      });
    }}>
      <Head title={title} entry={entry} box={pieces?.box} close={close} busy={busy} />
      {error && <div className="error-banner" role="alert">{error}</div>}
      <Loading pieces={pieces} loadError={loadError} />
      {pieces && <>
        <p className="qcr-what">Отметьте изделия, которые вернулись с доработки. {PIECE_WORDS.rework} <b className="tabular">{list.length}</b>{"\u00a0"}шт.</p>
        {what(entry) && <p className="qcr-what-sub muted">Брак: {what(entry)}</p>}
        {list.length > 0 && <label className="qcr-scan">Скан<input name="rework-scan" autoComplete="off" spellCheck={false} value={scan} disabled={busy}
          placeholder="Отсканируйте номер изделия…" aria-label="Скан номера изделия"
          onChange={(event) => { setScan(event.target.value); setScanNote(""); }}
          onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); scanned(); } }} /></label>}
        {scanNote && <p className="tone-danger qcr-note" role="alert">{scanNote}</p>}
        {list.length ? <div className="qcr-picks qcr-tick"><table aria-label="Изделия на доработке">
          <thead><tr><th className="chk"><input type="checkbox" aria-label="Отметить все" disabled={busy} checked={chosen.length === list.length}
            onChange={(event) => setPicked(event.target.checked ? new Set(list.map((piece) => piece.serial_id)) : new Set())} /></th>
            <th>Изделие</th><th>На доработке с</th></tr></thead>
          <tbody>{list.map((piece) => <tr key={piece.serial_id} ref={(node) => { if (node) rows.current.set(piece.serial_id, node); else rows.current.delete(piece.serial_id); }} className={picked.has(piece.serial_id) ? "on" : undefined} onClick={() => !busy && toggle(piece.serial_id)}>
            <td className="chk"><input type="checkbox" aria-label={piece.number} disabled={busy} checked={picked.has(piece.serial_id)}
              onClick={(event) => event.stopPropagation()} onChange={() => toggle(piece.serial_id)} /></td>
            <td className="tabular"><b>{piece.number}</b></td><td className="tabular">{formatMoment(piece.released_at) || "—"}</td>
          </tr>)}</tbody>
        </table></div> : <p className="empty">На доработке по этому браку изделий нет.</p>}
      </>}
      <div className="qcr-foot">
        <span className="left" role="status">{!chosen.length ? "Отметьте изделия, которые сдаются в ОТК"
          : <>Сдаётся <b className="tabular">{chosen.length}</b> из <b className="tabular">{list.length}</b>{"\u00a0"}шт — {rest
            ? <><b className="tabular tone-warn">{rest}</b>{"\u00a0"}шт останется на доработке</> : "на доработке ничего не останется"}</>}</span>
        <button type="button" className="secondary small" disabled={busy} onClick={close}>Отмена</button>
        <button type="submit" className="primary small" disabled={busy || !chosen.length || !pieces}>{busy ? "Сдаю…" : chosen.length ? `Сдать ${chosen.length} шт в ОТК` : "Сдать в ОТК"}</button>
      </div>
    </form>
  </PageWindow>;
}

function CancelWindow({ entry, pieces, loadError, busy, error, close, run }: WindowProps) {
  const [reason, setReason] = useState("");
  // Коробки после доработки, которые ОТК ещё не проверял (`rework_boxes`, без коробки допуска); изделия — из чтения брака.
  const listed = entry.row.rework_boxes;
  const boxes = new Map<string, { id: string; code: string; version: number | null; numbers: string[] }>();
  for (const box of listed ?? []) {
    if (!box.inspected) boxes.set(box.id, { id: box.id, code: box.code || box.number, version: box.version ?? null, numbers: [] });
  }
  for (const piece of pieces?.pieces ?? []) {
    if (piece.state !== "rechecking" || !piece.rework_box) continue;
    const known = boxes.get(piece.rework_box.id);
    if (!known && listed) continue;   // коробку уже проверил ОТК
    const box = known ?? { id: piece.rework_box.id, code: piece.rework_box.code, version: null, numbers: [] };
    box.version = piece.rework_box.version ?? box.version;   // чтение брака свежее строки доски
    box.numbers.push(piece.number);
    boxes.set(box.id, box);
  }
  const shown = [...boxes.values()].filter((box) => box.numbers.length);
  const title = "Отменить сдачу после доработки";
  return <PageWindow label={`${title} ${label(entry)}`} size="s" close={close} replace initialFocus="input[name=cancel-reason]">
    <section className="panel qc-reject qcr-window">
      <Head title={title} entry={entry} close={close} busy={busy} />
      {error && <div className="error-banner" role="alert">{error}</div>}
      <Loading pieces={pieces} loadError={loadError} />
      {pieces && (shown.length ? <>
        <p className="qcr-what">ОТК эти коробки ещё не проверял. Изделия из отменённой коробки вернутся «{PIECE_WORDS.rework}».</p>
        <label>Почему сдача отменяется<input name="cancel-reason" autoComplete="off" value={reason} disabled={busy} onChange={(event) => setReason(event.target.value)} /></label>
        <div className="qcr-picks qcr-boxes"><table aria-label="Коробки после доработки">
          <thead><tr><th>Коробка</th><th className="num">Штук</th><th>Изделия</th><th /></tr></thead>
          <tbody>{shown.map((box) => <tr key={box.id}>
            <td data-label="Коробка" className="tabular"><b>{box.code}</b></td><td data-label="Штук" className="num tabular">{box.numbers.length}</td>
            <td data-label="Изделия" className="tabular qcr-numbers" title={box.numbers.join(", ")}>{box.numbers.join(", ")}</td>
            <td className="act"><button type="button" className="secondary danger small" disabled={busy || !reason.trim() || box.version === null} onClick={() => void run(async () => {
              const result = await qualityApi.cancelReworkBox(box.id, box.version!, reason.trim());
              return `Сдача коробки ${box.code} отменена — ${result.pieces} шт снова «${PIECE_WORDS.rework}» по браку ${label(entry)}`;
            })}>{busy ? "Отменяю…" : `Отменить сдачу ${box.numbers.length} шт`}</button></td>
          </tr>)}</tbody>
        </table></div></> : <p className="empty">Коробок после доработки, которые ждут ОТК, нет — отменять нечего.</p>)}
    </section>
  </PageWindow>;
}

function ScrapWindow({ entry, pieces, loadError, busy, error, close, run }: WindowProps) {
  const [reason, setReason] = useState("");
  const list = (pieces?.pieces ?? []).filter((piece) => piece.state === "rework");
  // Номера читаются правом «Задания», списывает правка производства: не прочитались — число берём из строки доски, сервер
  // его сверит (409, если изменилось).
  const count = pieces ? list.length : loadError ? entry.counts.rework : 0;
  const title = "Списать остаток доработки";
  return <PageWindow label={`${title} ${label(entry)}`} size="s" close={close} replace initialFocus="input[name=scrap-reason]">
    <form className="panel qc-reject qcr-window" onSubmit={(event) => {
      event.preventDefault();
      if (!count || !reason.trim()) return;
      void run(async () => {
        const result = await qualityApi.scrapReworkRest(entry.row.id, count, reason.trim());
        return `Списано с доработки ${result.scrapped} шт по браку ${label(entry)}`;
      });
    }}>
      <Head title={title} entry={entry} close={close} busy={busy} />
      {error && <div className="error-banner" role="alert">{error}</div>}
      <Loading pieces={pieces} loadError={loadError} />
      {pieces && (list.length
        ? <p className="qcr-what">{PIECE_WORDS.rework} <b className="tabular">{list.length}</b>{"\u00a0"}шт — будут списаны: <span className="tabular">{list.map((piece) => piece.number).join(", ")}</span></p>
        : <p className="empty">На доработке по этому браку изделий нет — списывать нечего.</p>)}
      <label>Почему списывается<input name="scrap-reason" autoComplete="off" value={reason} disabled={busy} onChange={(event) => setReason(event.target.value)} /></label>
      <div className="form-actions">
        <button type="button" className="secondary small" disabled={busy} onClick={close}>Отмена</button>
        <button type="submit" className="secondary small" disabled={busy || !count || !reason.trim()}>{busy ? "Списываю…" : count ? `Списать ${count} шт` : "Списать"}</button>
      </div>
    </form>
  </PageWindow>;
}

function ReplaceWindow({ entry, busy, error, close, run, finish }: WindowProps) {
  // Записано, но по КБ теперь запущено больше тиража: окно остаётся с этим предупреждением, пока его не прочтут.
  const [saved, setSaved] = useState<{ disposition: QcDisposition; act: string; message: string; warning: string } | null>(null);
  const warned = useRef<HTMLDivElement>(null);
  useEffect(() => { if (saved) warned.current?.focus(); }, [saved]);   // не на кнопку: Enter сканера не закроет непрочитанное
  const options = replaceOptions(entry);
  const [choice, setChoice] = useState<QcDisposition | "">("");
  const [act, setAct] = useState("");
  const decision = entry.row.decision;
  const counts = entry.counts;
  const parts = STATES.filter((state) => counts[state]).map((state) => `${PIECE_WORDS[state][0].toLocaleLowerCase("ru")}${PIECE_WORDS[state].slice(1)} ${counts[state]}`);
  const ready = Boolean(choice && act.trim() && options.some((option) => option.disposition === choice && !option.refused));
  const title = "Исправить решение";
  const box = entry.row.box_code || entry.row.box_number || "";
  if (saved) {
    const read = () => finish(saved.message);
    return <PageWindow label={`${title} ${label(entry)}`} size="m" close={read} replace>
      <section className="panel qc-reject qcr-window">
        <Head title={title} entry={entry} box={box} close={read} busy={false} />
        <p className="qcr-what">Решение исправлено: <b>{saved.disposition}</b> · акт <b>{saved.act}</b></p>
        <div className="warning-inline qcr-overrun" role="status" tabIndex={-1} ref={warned}>{saved.warning}</div>
        <div className="form-actions"><button type="button" className="primary small" onClick={read}>Понятно</button></div>
      </section>
    </PageWindow>;
  }
  return <PageWindow label={`${title} ${label(entry)}`} size="m" close={close} replace>
    <form className="panel qc-reject qcr-window" onSubmit={(event) => {
      event.preventDefault();
      if (!ready || !choice || !entry.row.version) return;
      const version = entry.row.version;
      void run(async () => {
        const result = await qualityApi.replaceRejectionDecision(entry.row.id, choice, act.trim(), version);
        const message = `Решение по браку ${label(entry)} исправлено: ${choice}` + (result.box ? ` — штуки приняты коробкой ${boxTitle(result.box)}` : "");
        if (!result.overrun?.text) return message;
        setSaved({ disposition: choice, act: act.trim(), message, warning: result.overrun.text });
        return null;
      });
    }}>
      <Head title={title} entry={entry} box={box} close={close} busy={busy} />
      {error && <div className="error-banner" role="alert">{error}</div>}
      {decision && <p className="qcr-fact">Сейчас: <b>{decision.disposition}</b>{decision.act_reference && <> · акт <b>{decision.act_reference}</b></>}
        {decision.decided_by && ` · ${decision.decided_by}`}{decision.decided_at && ` · ${formatMoment(decision.decided_at)}`}</p>}
      <p className="qcr-fact">Забраковано <b className="tabular">{entry.row.rejected}</b>{"\u00a0"}шт{parts.length ? `: ${parts.join(" · ")}` : ""}</p>
      <fieldset className="qc-dispositions qcd-options">
        <legend>Новое решение</legend>
        {options.map((option) => <div key={option.disposition} className="qcd-option">
          <label className="qcd-choice"><input type="radio" name="replace-disposition" value={option.disposition} checked={choice === option.disposition}
            disabled={busy || Boolean(option.refused)} onChange={() => setChoice(option.disposition)} /><b>{option.disposition}</b></label>
          <small className={option.refused ? "tone-danger qcd-hint" : "muted qcd-hint"}>{option.refused || option.hint}</small>
          {option.refused && <details className="qcd-why"><summary>Основание</summary>{USE_AS_IS_CLAUSE}</details>}
        </div>)}
      </fieldset>
      <label>Акт / основание<input name="replace-act" autoComplete="off" aria-label={`Акт для ${label(entry)}`} value={act} disabled={busy} onChange={(event) => setAct(event.target.value)} /></label>
      <div className="form-actions">
        <button type="button" className="secondary small" disabled={busy} onClick={close}>Отмена</button>
        <button type="submit" className="primary small" disabled={busy || !ready}>{busy ? "Сохраняю…" : choice ? `Исправить на «${choice}»` : "Исправить решение"}</button>
      </div>
    </form>
  </PageWindow>;
}

function PiecesWindow({ entry, pieces, loadError, busy, close }: WindowProps) {
  return <PageWindow label={`Изделия брака ${label(entry)}`} size="m" close={close} replace dismissable>
    <section className="panel qc-reject qcr-window">
      <Head title="Изделия брака" entry={entry} box={pieces?.box} close={close} busy={busy} />
      {/* Весь текст дефекта, сколько забраковано и что решено: в таблице доски дефект — до трёх строк. */}
      {what(entry) && <p className="qcr-what">{what(entry)}</p>}
      <p className="qcr-fact">Забраковано <b className="tabular">{entry.row.rejected}</b>{"\u00a0"}шт{entry.row.inspector && ` · ${entry.row.inspector}`}{entry.row.inspected_at && ` · ${formatMoment(entry.row.inspected_at)}`}</p>
      {entry.row.decision && <p className="qcr-fact">Решение: <b>{entry.row.decision.disposition}</b>{entry.row.decision.act_reference && <> · акт <b>{entry.row.decision.act_reference}</b></>}
        {entry.row.decision.decided_by && ` · ${entry.row.decision.decided_by}`}{entry.row.decision.decided_at && ` · ${formatMoment(entry.row.decision.decided_at)}`}</p>}
      <Loading pieces={pieces} loadError={loadError} />
      {pieces && <div className="qcr-picks"><table aria-label="Изделия брака">
        <thead><tr><th>Изделие</th><th>Состояние</th><th>Коробка после доработки</th><th>Когда</th><th>Кто</th></tr></thead>
        <tbody>{pieces.pieces.length ? pieces.pieces.map((piece) => <tr key={piece.serial_id}>
          <td className="tabular"><b>{piece.number || "—"}</b></td>
          <td>{piece.state ? <span className={`qcr-state ${PIECE_TONES[piece.state]}`}>{PIECE_WORDS[piece.state]}</span> : "—"}</td>
          <td className="tabular">{piece.rework_box?.code || <span className="muted">—</span>}</td>
          <td className="tabular">{formatMoment(piece.closed_at ?? piece.released_at) || <span className="muted">—</span>}</td>
          <td>{piece.closed_by || <span className="muted">—</span>}</td>
        </tr>) : <tr><td colSpan={5} className="muted">Изделий в журнале брака нет</td></tr>}</tbody>
      </table></div>}
    </section>
  </PageWindow>;
}
