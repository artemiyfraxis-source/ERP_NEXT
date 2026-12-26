import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { ApiError } from "./api";
import { boxTitle } from "./BoxLabel";
import { formatMoment } from "./format";
import { shopNow, parseServerTime } from "./serverTime";
import { PageWindow } from "./PageWindow";
import { defectLabel } from "./QcDefectPicker";
import { USE_AS_IS_CLAUSE, boxUseAsIsRefusal } from "./QcRejectWindow";
import { qualityApi, type QcBoardGroup, type QcBoardItem, type QcBoxRework, type QcDisposition, type QcPieceState, type QcProject, type QcProjectKb, type QcRejectionPiece, type QcRejectionPieces, type QcRejectionRow } from "./qualityApi";
import "./qcDecision.css";

/* «Доработка» доски ОТК (план «ОТК: возврат доработки по коробке», шаг T3, 22.12.2026): брак коробки после решения —
   строка на брак, штуки по состояниям в своих колонках, действие — в ячейке того, на что оно действует. «Доработка» не
   списание: штуки на доработке КБ должны. Каждое действие предлагается тому, кто может, и в том состоянии, которое примет
   сервер; отказ сервера (409/422/403) — его словами в окне, строка обновляется. */

/** КБ по изделиям: где принимают решение вместо действий по коробке. */
export const BY_ITEMS_NOTE = "решение по изделию — в карточке изделия";
const WEEK_MS = 7 * 24 * 3600 * 1000;

/** Слова цеха для состояний изделия брака коробки — одни и те же в таблице, окнах и итоге. */
export const PIECE_WORDS: Record<QcPieceState, string> = {
  pending: "Брак ждёт решения",
  rework: "На доработке",
  rechecking: "Сдано после доработки — ждёт ОТК",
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

/** Строки вкладки: брак коробки с решением, у которого штуки на доработке или сданы после неё, и решённый за 7 дней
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

/** Изделие на доработке — строкой таблицы изделий. `serialId` пуст — доска таких изделий поштучно не назвала (КБ уже
 *  отгружена): строка со счётом ведёт в проект. */
export interface ReworkItemRow {
  key: string; serialId: string; number: string; pieces: number; project: string; kb: string; taskId: string;
  defect: string; what: string; who: string; at: string | null;
}

const itemDefects = (item: QcBoardItem): string => item.defects?.length
  ? item.defects.map((defect) => [defectLabel(defect), defect.location].filter(Boolean).join(" — ")).join("; ")
  : [item.defect_character, item.defect_description].filter(Boolean).join(" — ") || item.reason;

/** Изделия в состоянии «на доработке» с доски, свежие выше. Счётчик «На доработке» КБ больше, чем названо изделиями и
 *  штуками брака коробок, — остаток строкой со счётом (обход 26.12: счётчик 7, вкладка пуста). */
export function reworkItems(groups: QcBoardGroup[], projects: QcProject[], rejections: QcRejectionRow[] | null): ReworkItemRow[] {
  const rows: ReworkItemRow[] = [];
  const named = new Map<string, number>();
  for (const group of groups) {
    if (group.kind !== "items" || !group.task) continue;
    for (const item of group.items.filter((entry) => entry.state === "rework")) {
      rows.push({ key: item.serial_id, serialId: item.serial_id, number: item.factory_number || item.short, pieces: 1, project: group.task.project,
        kb: kbOf(group.task.item), taskId: group.task.id, defect: item.defect_number ?? "", what: itemDefects(item),
        who: item.disposed_by || item.inspector, at: item.disposed_at ?? item.decided_at });
      named.set(group.task.id, (named.get(group.task.id) ?? 0) + 1);
    }
  }
  rows.sort((left, right) => (right.at ?? "").localeCompare(left.at ?? ""));
  // Старый ответ без `task_id`: чьи это штуки, не узнать — остаток не выдумываем.
  if (!rejections || rejections.some((row) => !row.task_id)) return rows;
  for (const row of rejections) named.set(row.task_id!, (named.get(row.task_id!) ?? 0) + pieceCounts(row).rework);
  for (const project of projects) for (const kb of project.kbs) {
    const rest = kb.counts.rework - (named.get(kb.task_id) ?? 0);
    if (rest > 0) rows.push({ key: `rest:${kb.task_id}`, serialId: "", number: "", pieces: rest, project: project.project, kb: kb.kb, taskId: kb.task_id,
      defect: "", what: "", who: "", at: null });
  }
  return rows;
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

/** Число колонки: ноль — «—», чтобы строку несли ненулевые. */
const Count = ({ value, tone }: { value: number; tone?: string }) =>
  value ? <b className={`tabular ${tone ?? ""}`}>{value}</b> : <span className="qcb-zero">—</span>;

/** Штуки перед своим действием: «2 шт [Сдать в ОТК…]»; ноль — «—». Одна ячейка и на доске, и в «Моих заданиях». */
export const PieceCell = ({ value, tone, children }: { value: number; tone?: string; children?: ReactNode }) =>
  <span className="qcr-cell"><span className="qcr-n tabular">{value ? <><b className={tone}>{value}</b>{"\u00a0"}шт</> : <span className="qcb-zero">—</span>}</span>{children}</span>;

export type ReworkWindowKind = "handin" | "cancel" | "scrap" | "replace" | "pieces";
type Opened = { kind: ReworkWindowKind; id: string };

/** Вкладка «Доработка»: итог, таблица и окна действий. `onChanged` — перечитать доску (и брак коробок вместе с ней). */
export function QcReworkTab({ rejections, projects, groups = [], error, canHandIn, canDecide, onChanged, onOpenProject }: {
  rejections: QcRejectionRow[] | null;
  projects: QcProject[];
  /** Группы доски: из них — изделия «на доработке». */
  groups?: QcBoardGroup[];
  onOpenProject?: (project: QcProject, serialId?: string, taskId?: string) => void;
  error: string;
  canHandIn: boolean;
  canDecide: boolean;
  onChanged: () => void | Promise<void>;
}) {
  const [opened, setOpened] = useState<(Opened & { entry: ReworkRow }) | null>(null);
  const [done, setDone] = useState("");
  const rows = rejections ? reworkRows(rejections, projects) : [];
  // Брак коробок не прочитан — остаток не считаем: его штуки попали бы в «изделия».
  const items = reworkItems(groups, projects, error ? null : rejections);
  const rights = { canHandIn, canDecide };
  const withControl = rows.some((entry) => entry.fullControl);   // колонка — только когда есть что сказать
  const width = withControl ? 12 : 11;
  // Окно держит свежую строку (после обновления доски), а если строки больше нет — последнюю увиденную.
  const current = opened ? rows.find((entry) => entry.row.id === opened.id) ?? opened.entry : null;
  const open = (kind: Opened["kind"], entry: ReworkRow) => { setDone(""); setOpened({ kind, id: entry.row.id, entry }); };
  const finish = (message: string) => { setOpened(null); setDone(message); void onChanged(); };
  const stop = (action: () => void) => (event: { stopPropagation: () => void }) => { event.stopPropagation(); action(); };

  return <>
    {error && <p className="error-banner" role="alert">{error}</p>}
    {done && <p className="success-banner" role="status">{done}</p>}
    {items.length > 0 && <ReworkItems rows={items} projects={projects} onOpenProject={onOpenProject} />}
    {items.length > 0 && rows.length > 0 && <h2 className="qcb-part">Штуки из брака коробок</h2>}
    {(rows.length > 0 || !items.length || rejections === null) && <div className="qcb-table qcb-rework"><table aria-label="Доработка брака коробок">
      {/* Штуки — перед своим действием, действие — в колонке своего счёта; «Списать» — у «Списано», не рядом с «Сдать».
          «Решение» — последней: исправляют его редко, а счёт штук на телефоне должен быть виден первым. */}
      <thead><tr><th>Брак</th><th>Проект</th><th>КБ</th>{withControl && <th>Контроль</th>}<th className="num nw">Забраковано</th>
        <th>{PIECE_WORDS.rework}</th><th>{PIECE_WORDS.rechecking}</th><th className="num">{PIECE_WORDS.accepted}</th>
        <th className="num">{PIECE_WORDS.rejected_again}</th><th className="num">{PIECE_WORDS.conceded}</th><th>{PIECE_WORDS.scrapped}</th><th>Решение</th></tr></thead>
      <tbody>{rejections === null ? <tr className="qcb-empty"><td colSpan={width}>Загрузка…</td></tr>
        : rows.length ? rows.map((entry) => {
          const { row, counts } = entry;
          const can = rowActions(entry, rights);
          const number = row.defect_number || "—";
          return <tr key={row.id} className={entry.open ? undefined : "quiet"} aria-label={`Брак ${number}`} tabIndex={0}
            onClick={() => open("pieces", entry)} onKeyDown={(event: KeyboardEvent<HTMLElement>) => { if (event.key === "Enter" && event.target === event.currentTarget) open("pieces", entry); }}>
            <td className="key tabular">{number}</td>
            <td>{entry.project || "—"}</td>
            <td>{entry.kb || "—"}</td>
            {withControl && <td>{entry.fullControl ? <span className="tone-warn" title={`Контроль ${entry.fullControl}: выборка ОТК не прошла`}>сплошной</span> : <span className="qcb-zero">—</span>}</td>}
            <td className="num tabular">{row.rejected}</td>
            <td title={entry.batch === false && counts.rework && !row.by_items ? "КБ принимается по изделиям — сдать по коробке нельзя: исправьте решение или спишите остаток" : undefined}>
              <PieceCell value={counts.rework} tone="tone-warn">
                {row.by_items && <span className="muted qcr-elsewhere">{BY_ITEMS_NOTE}</span>}
                {can.handIn && <button type="button" className="secondary small" aria-haspopup="dialog" title="Сдать после доработки" onClick={stop(() => open("handin", entry))}>Сдать в ОТК…</button>}
              </PieceCell></td>
            <td><PieceCell value={counts.rechecking} tone="tone-info">
              {can.cancel && <button type="button" className="secondary small" aria-haspopup="dialog" title="Отменить сдачу после доработки" onClick={stop(() => open("cancel", entry))}>Отменить сдачу…</button>}
            </PieceCell></td>
            <td className="num"><Count value={counts.accepted} tone="tone-ok" /></td>
            <td className="num"><Count value={counts.rejected_again} tone="tone-danger" /></td>
            <td className="num"><Count value={counts.conceded} tone="tone-ok" /></td>
            <td><PieceCell value={counts.scrapped + counts.use_as_is} tone="tone-danger">
              {can.scrap && <button type="button" className="secondary small" aria-haspopup="dialog" title="Списать остаток доработки" onClick={stop(() => open("scrap", entry))}>Списать остаток…</button>}
            </PieceCell></td>
            <td className="decision"><span className="in"><span className="w">{row.decision?.disposition}</span>
              {can.replace && <button type="button" className="secondary small" aria-haspopup="dialog" onClick={stop(() => open("replace", entry))}>Исправить…</button>}</span></td>
          </tr>;
        }) : error ? <tr className="qcb-empty"><td colSpan={width}><b>Брак коробок не загрузился</b>Обновите страницу.</td></tr>
        : <tr className="qcb-empty"><td colSpan={width}><b>На доработке ничего нет</b>
          Здесь будут изделия и штуки из брака коробок, отправленные «На доработку», пока их не примут или не спишут.</td></tr>}</tbody>
    </table></div>}
    {opened && current && <ReworkWindow kind={opened.kind} entry={current} close={() => setOpened(null)} finish={finish} refreshed={onChanged} />}
  </>;
}

/** «Изделия на доработке»: сдаёт их монтажник в «Моих заданиях», здесь — найти изделие и открыть его проект. */
function ReworkItems({ rows, projects, onOpenProject }: { rows: ReworkItemRow[]; projects: QcProject[]; onOpenProject?: (project: QcProject, serialId?: string, taskId?: string) => void }) {
  return <>
    <h2 className="qcb-part">Изделия на доработке</h2>
    <div className="qcb-table qcb-rework-items"><table aria-label="Изделия на доработке">
      <thead><tr><th>Изделие</th><th>Проект</th><th>КБ</th><th>Брак</th><th>Что доработать</th><th>Отправил</th><th>Когда</th><th /></tr></thead>
      <tbody>{rows.map((row) => {
        const project = projects.find((entry) => entry.kbs.some((kb) => kb.task_id === row.taskId));
        const open = project && onOpenProject ? () => onOpenProject(project, row.serialId || undefined, row.taskId) : undefined;
        const name = row.number || `${row.pieces} шт`;
        return <tr key={row.key} className={[row.serialId ? "" : "rest", open ? "" : "still"].filter(Boolean).join(" ") || undefined} aria-label={`На доработке ${name}`} tabIndex={open ? 0 : undefined} onClick={open}
          onKeyDown={(event: KeyboardEvent<HTMLElement>) => { if (open && event.key === "Enter" && event.target === event.currentTarget) open(); }}>
          <td className="key tabular">{name}</td><td>{row.project || "Без проекта"}</td><td>{row.kb}</td><td className="tabular">{row.defect || "—"}</td>
          <td className="qcb-long wide" title={row.what}><span>{row.what || "—"}</span></td><td>{row.who || "—"}</td><td className="tabular">{formatMoment(row.at) || "—"}</td>
          <td className="act">{open && <button type="button" className="secondary small" onClick={(event) => { event.stopPropagation(); open(); }}>Открыть</button>}</td>
        </tr>;
      })}</tbody>
    </table></div>
  </>;
}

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
  /** Команда: успех — итог словами и окно закрыто; отказ — слова сервера здесь же, строка и изделия перечитаны. */
  async function run(action: () => Promise<string>) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      finish(await action());
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Действие не выполнено");
      if (reason instanceof ApiError) { pieces.reload(); void refreshed(); }
    } finally {
      setBusy(false);
    }
  }
  const shut = () => { if (!busy) close(); };
  const props = { entry, pieces: pieces.data, loadError: pieces.loadError, busy, error, close: shut, run };
  if (kind === "handin") return <HandInWindow {...props} />;
  if (kind === "cancel") return <CancelWindow {...props} />;
  if (kind === "scrap") return <ScrapWindow {...props} />;
  if (kind === "replace") return <ReplaceWindow {...props} />;
  return <PiecesWindow {...props} />;
}

interface WindowProps {
  entry: ReworkRow; pieces: QcRejectionPieces | null; loadError: string; busy: boolean; error: string; close: () => void;
  run: (action: () => Promise<string>) => Promise<void>;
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

function ReplaceWindow({ entry, busy, error, close, run }: WindowProps) {
  const options = replaceOptions(entry);
  const [choice, setChoice] = useState<QcDisposition | "">("");
  const [act, setAct] = useState("");
  const decision = entry.row.decision;
  const counts = entry.counts;
  const parts = STATES.filter((state) => counts[state]).map((state) => `${PIECE_WORDS[state][0].toLocaleLowerCase("ru")}${PIECE_WORDS[state].slice(1)} ${counts[state]}`);
  const ready = Boolean(choice && act.trim() && options.some((option) => option.disposition === choice && !option.refused));
  const title = "Исправить решение";
  return <PageWindow label={`${title} ${label(entry)}`} size="m" close={close} replace>
    <form className="panel qc-reject qcr-window" onSubmit={(event) => {
      event.preventDefault();
      if (!ready || !choice || !entry.row.version) return;
      const version = entry.row.version;
      void run(async () => {
        const result = await qualityApi.replaceRejectionDecision(entry.row.id, choice, act.trim(), version);
        return `Решение по браку ${label(entry)} исправлено: ${choice}` + (result.box ? ` — штуки приняты коробкой ${boxTitle(result.box)}` : "");
      });
    }}>
      <Head title={title} entry={entry} box={entry.row.box_code || entry.row.box_number || ""} close={close} busy={busy} />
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
