import { FulfillmentErrorText } from "./fulfillmentErrorText";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ApiError, failureText, fulfillmentApi } from "./api";
import type { FulfillmentHandout, FulfillmentRequest, FulfillmentScanResult } from "./api";
import { formatDay, formatDayMonth } from "./format";
import { issuable, partlyIssuable, projectOf } from "./FulfillmentPage";
import { CardMenu } from "./IntakeBoardView";
import { Shortage, useShortage, type ShortageState } from "./FulfillmentShortage";
import type { ShortageLine } from "./fulfillmentShortageApi";
import { shortageTable, type ShortageTable } from "./fulfillmentShortageModel";
import {
  absentPositions, arrivalLabel, buildBoard, CHIPS, chipTest, COLUMNS, completeRows, dueTone, extraPositions, extraReason, foundPositions, kbList, kbName, kbRow, lastAbsentDay, countedOf,
  mainOfExtra, openExtraFor, openPositions, overReportOf, kitTitle, waitsAfterPortions, PAGE_SIZE, dayOf, returnable, workshopStartOf, PARTLY, pieceRow, portionable, portionPrimary, positionsText, progressOf, projectCancelled, requestMatches, columnOf, startGroup, START_GROUPS,
  type ChipId, type OpenPosition, type PieceRow, type BoardCard, type ColumnId, type ColumnInfo,
} from "./fulfillmentBoardModel";
import { useMedia } from "./FulfillmentKitTable";
import { cardFound, latinKeys, requestsStamp, ScanGrnField, useBoardFound, versionsOf, type BoardFound } from "./FulfillmentPick";
import { useScanAnywhere } from "./scanHandoff";
import "./productionIntake.css";
import "./fulfillmentBoard.css";
import "./fulfillmentBoardStages.css";
import { shopNow } from "./serverTime";

/* Доска вместо плиток на «Запросах на комплектацию» и «Выдаче со списанием» (владелец 07.12.2026, макеты в
   docs/design/kitting-board-2026-12-07): колонки по стадиям, карточка — проект в колонке. Клик по карточке открывает окно
   с карточкой проекта; кнопки на карточке делают следующий шаг или открывают окно на нужной КБ. Классы доски — из
   productionIntake.css («Приёмка с производства»), свои — fulfillmentBoard.css. */

const DEFAULT_PLACE = "Зона выдачи";
const NO_RECEIVER = "получатель не записан";

/** «выдана 05.12 · Иванов», частичная — «выдана 05.12 · 4 шт · Иванов». */
const handoutText = (handout: FulfillmentHandout) =>
  ["выдана " + formatDayMonth(handout.issued_at), handout.kind === "portion" && handout.pieces != null ? `${handout.pieces} шт` : "", handout.receiver.name || NO_RECEIVER]
    .filter(Boolean).join(" · ");

/** Выдачи заявки в цех, по строке на каждую; без записей — «получатель не записан». */
function Handouts({ request, kb }: { request: FulfillmentRequest; kb?: string }) {
  const list = request.handouts ?? [];
  return <div className="fb-handouts" data-handouts={request.id}>
    {list.length === 0 ? <span className="none">{kb ? `${kb} · ` : ""}{request.at_issued ? `выдана ${formatDayMonth(request.at_issued)} · ` : ""}{NO_RECEIVER}</span>
      : list.map((handout) => <span key={handout.seq}>{kb ? `${kb} · ` : ""}{handoutText(handout)}</span>)}
  </div>;
}
const ROWS_SHOWN = 6;
/** Имя КБ в строке карточки; единственная заявка без КБ зовётся номером, а он уже в шапке (обход 26.12, M-3) — пусто. */
const rowName = (card: BoardCard, request: FulfillmentRequest) => (card.requests.length === 1 && kbName(request) === request.number ? "" : kbName(request));
/** «: КБ2, КБ8» — у карточки из нескольких заявок; единственной имя не нужно: её называет сама карточка. */
const ofKits = (card: BoardCard, list: FulfillmentRequest[]) => (card.requests.length > 1 ? `: ${kbList(list.map(kbName), 4)}` : "");
/** Строк «КБ — чего ждёт» и недостающих позиций на карточке: первые, остальное — «ещё N» (критика 22.12, K9: на 1366 в
    колонку входила одна карточка). Одна лишняя строка показывается сама — «ещё 1» заняло бы столько же. */
const PICK_ROWS = 3;
const LACK_ROWS = 2;
const firstOf = <T,>(list: T[], limit: number) => (list.length <= limit + 1 ? list : list.slice(0, limit));

/** «Смирнова Елена» → «Смирнова Е.»; одно слово — как есть. */
export const shortName = (name: string) => {
  const [family, first] = name.trim().split(/\s+/);
  return first ? `${family} ${first[0]}.` : family ?? "";
};

export interface OpenOptions { tab?: string }
export interface BoardActions {
  open: (card: BoardCard, options?: OpenOptions) => void;
  complete: (card: BoardCard, requests: FulfillmentRequest[]) => void;
  issuePicked: (card: BoardCard, requests: FulfillmentRequest[]) => void;
  /** «Выдать на N шт…», «Закрыть остаток…», «Подтвердить…» — окна на КБ карточки (страница открывает окно). */
  portion: (card: BoardCard, requests: FulfillmentRequest[]) => void;
  closeRemainder: (card: BoardCard, requests: FulfillmentRequest[]) => void;
  confirmOver: (card: BoardCard, requests: FulfillmentRequest[]) => void;
  archive: () => void;
  /** Старые «КБ Выдана» / «КБ Возвращена»: «Комплект вернулся…» / «Разнести…» — окно возврата на КБ карточки. */
  giveBack: (card: BoardCard, requests: FulfillmentRequest[]) => void;
  /** «Вернуть на склад…»: окно возврата излишков по КБ «Готово» и «Выдана частично». */
  returnToStock: (card: BoardCard, requests: FulfillmentRequest[]) => void;
  /** Окно проекта на вкладке одной заявки (ссылка между довыдачей и её КБ). */
  openRequest: (request: FulfillmentRequest) => void;
  /** Окно набора заявки на позиции строки («Ждёт поставки», клик по числу проекта). */
  openLine: (request: FulfillmentRequest, line: Pick<ShortageLine, "article" | "name" | "unit">) => void;
  /** «Выдать в цех…»: одна КБ — сразу окно выдачи (кому, что спишется), несколько — выбор КБ в окне проекта. */
  issueWhole: (card: BoardCard, requests: FulfillmentRequest[]) => void;
  /** Скан ГРН в поле доски прошёл: открыть проект, куда встала партия (с ответом и «отменить» в окне); false — окно не
   *  открылось, ответ остаётся на доске. */
  scanned?: (result: FulfillmentScanResult) => boolean;
}
interface Ctx extends BoardActions {
  now: Date; busy: boolean; canEdit: boolean; canHandout: boolean;
  /** Все заявки доски: довыдачу и её КБ связывают по проекту и названию КБ. */
  all: FulfillmentRequest[];
  /** «На складе найдено» по проектам доски и «Набрать найденное» (резерв найденных строк карточки). */
  found: BoardFound; bindFound: (card: BoardCard) => void;
}

function Bar({ done, absent, total }: { done: number; absent: number; total: number }) {
  const pct = (value: number) => `${total ? Math.min(100, (value / total) * 100) : 0}%`;
  return <div className="fb-bar" role="img" aria-label={`набрано ${done} из ${total}${absent ? `, нет на складе ${absent}` : ""}`}>
    <span className="fb-bar-done" style={{ width: pct(done) }} /><span className="fb-bar-absent" style={{ width: pct(absent) }} />
  </div>;
}

function Rows({ children, more }: { children: ReactNode; more: number }) {
  return <>
    <table className="kb-list"><tbody>{children}</tbody></table>
    {more > 0 && <div className="kb-more">ещё {more} КБ</div>}
  </>;
}

const Row = ({ kb, value, pills }: { kb: string; value?: ReactNode; pills?: ReactNode }) =>
  <tr><td className="kb">{kb}</td><td className="n">{value}</td><td className="st">{pills}</td></tr>;

/** КБ с количеством: «КБ3  60 шт  [шкала]  выдано 20 из 60, сдано 12». Тёмная часть шкалы — выдано, светлая — набрано и ждёт выдачи. */
function PieceRows({ rows, picked, shop, ctx }: { rows: PieceRow[]; picked?: boolean; shop?: boolean; ctx?: Ctx }) {
  const pct = (value: number, total: number) => `${total ? Math.min(100, (value / total) * 100) : 0}%`;
  return <div className="fb-pieces">{rows.slice(0, ROWS_SHOWN).map((row) => {
    // Открытая довыдача: шкала не зелёная «всё выдано», а янтарная — комплект ещё добирается.
    const extra = ctx ? openExtraFor(row.request, ctx.all) : undefined;
    return <div className="fb-piece" key={row.request.id} data-kb={row.kb}>
      <span className="kb">{row.kb}</span><span className="fb-piece-q">{row.total} шт</span>
      <div className="fb-bar" role="img" aria-label={`выдано ${row.issued} из ${row.total} шт, набрано на ${row.covered}${extra ? ", есть довыдача" : ""}`}>
        <span className={extra ? "fb-bar-extra" : "fb-bar-done"} style={{ width: pct(row.issued, row.total) }} /><span className="fb-bar-ready" style={{ width: pct(row.covered - row.issued, row.total) }} /></div>
      <span className="fb-piece-t">{row.issued > 0 || !picked ? <>выдано <b>{row.issued}</b> из {row.total}</> : <>набрано на <b>{row.covered}</b> из {row.total}</>}
        {row.delivered !== null && <>, сдано <b>{row.delivered}</b></>}
        {row.request.remainder_closed && <span title={`${row.request.remainder_closed.by} — ${row.request.remainder_closed.reason}`}>, остаток закрыт</span>}
        {extra && <span className="fb-extra-pill">довыдача: {extraPositions(extra)} поз.</span>}</span>
      {shop && row.request.status === PARTLY && <div className="fb-piece-t"><Handouts request={row.request} /></div>}
      {extra && ctx && <div className="fb-piece-t fb-xlink">Довыдача набирается · <button type="button" className="link-button" onClick={(event) => { event.stopPropagation(); ctx.openRequest(extra); }}>{kbName(extra)} · довыдача ↗</button></div>}
    </div>;
  })}{rows.length > ROWS_SHOWN && <div className="kb-more">ещё {rows.length - ROWS_SHOWN} КБ</div>}</div>;
}

/** КБ карточки: у кого есть количество — со шкалой штук, остальные — прежней строкой `legacy`. */
function KbBlock({ card, legacy, picked, shop, ctx }: { card: BoardCard; legacy: (request: FulfillmentRequest) => ReactNode; picked?: boolean; shop?: boolean; ctx?: Ctx }) {
  const pieces = card.requests.map(pieceRow).filter((row): row is PieceRow => row !== null).map((row) => ({ ...row, kb: rowName(card, row.request) }));
  const plain = card.requests.filter((request) => request.kb_quantity == null);
  return <>
    {pieces.length > 0 && <PieceRows rows={pieces} picked={picked} shop={shop} ctx={ctx} />}
    {plain.length > 0 && <Rows more={Math.max(0, plain.length - ROWS_SHOWN)}>{plain.slice(0, ROWS_SHOWN).map(legacy)}</Rows>}
  </>;
}

/** «Сдано больше, чем выдано, на X шт» по КБ карточки — янтарная строка с «Подтвердить…». */
function OverReport({ card, ctx }: { card: BoardCard; ctx: Ctx }) {
  const over = card.requests.filter((request) => overReportOf(request) > 0);
  if (!over.length || !ctx.canHandout) return null;
  return <div className="fb-over" role="status">
    <span>{over.map((request) => <span key={request.id} className="fb-over-line">{over.length > 1 ? `${kbName(request)}: ` : ""}Сдано больше, чем выдано, на <b>{overReportOf(request)} шт</b></span>)}</span>
    <button type="button" className="secondary small" disabled={ctx.busy} onClick={(event) => { event.stopPropagation(); ctx.confirmOver(card, over); }}>Подтвердить…</button>
  </div>;
}

function Pill({ tone, children }: { tone: "ok" | "warn" | "wait" | "danger" | "info"; children: ReactNode }) {
  return <span className={`pill ${tone}`}>{children}</span>;
}

/** КБ с недобором: «КБ3  12/14  [ждут ГРН 2] [нет 1]». */
function PickRows({ card }: { card: BoardCard }) {
  const open = card.requests.map(kbRow).filter((row) => row.waiting + row.absent > 0);
  const shown = firstOf(open, PICK_ROWS);
  return <Rows more={open.length - shown.length}>{shown.map((row) => <Row key={row.request.id} kb={rowName(card, row.request)}
    value={`${row.done}/${row.total}`}
    pills={<>{row.waiting > 0 && <Pill tone="warn">ждут ГРН {row.waiting}</Pill>}{row.absent > 0 && <Pill tone="danger">нет {row.absent}</Pill>}</>} />)}</Rows>;
}

/** Чего не хватает: первые позиции с количеством, «ещё N» и сроки прихода. Известный срок — у своей позиции (по закупке
    того же проекта и артикула, `arrival`); неизвестные — одной строкой на карточку, а не под каждой позицией. */
function Lack({ list }: { list: Array<Pick<OpenPosition, "name" | "qty" | "unit" | "arrival"> & { absent?: boolean }> }) {
  const shown = firstOf(list, LACK_ROWS);
  const more = list.length - shown.length;
  const unknown = list.filter((item) => item.absent !== false && !arrivalLabel(item.arrival).title).length;
  const tail = [more > 0 ? `ещё ${more}` : "", !unknown ? "" : unknown === list.length ? (unknown > 1 ? "сроки не известны" : "срок не известен") : `срок не известен: ${unknown} поз.`].filter(Boolean).join(" · ");
  return <>
    {shown.map((item) => {
      const eta = arrivalLabel(item.arrival);
      const text = item.absent === false ? "ждёт ГРН" : eta.title ? eta.text : "";
      return <div key={`${item.name}|${item.unit}`} className="fb-lack"><span className="nm" title={item.name}>{item.name}</span><span className="n">{item.qty} {item.unit}</span>
        {text && <span className={`fb-lack-eta${item.absent === false ? "" : eta.late ? " late" : " known"}`} title={item.absent === false ? undefined : eta.title || undefined}>{text}</span>}</div>;
    })}
    {tail && <div className="kb-more">{tail}</div>}
  </>;
}

/** «цех с 08.12» и «на складе найдено 12 из 14 поз.» с кнопкой «Набрать найденное · 12» у карточки набора. Считаются
    строки ЭТОЙ карточки: у проекта, разнесённого по колонкам, каждая карточка показывает и набирает только свои КБ. */
function FoundLine({ card, ctx, more = false }: { card: BoardCard; ctx: Ctx; more?: boolean }) {
  const start = workshopStartOf(card.requests);
  const known = Boolean(ctx.found[card.project]);
  const { full, partial } = foundPositions(card.requests, known ? cardFound(ctx.found, card.project, card.requests).map((item) => item.line_id) : []);
  const total = progressOf(card.requests).total;
  return <>
    {start && <div className="fb-start">цех с <b>{formatDayMonth(start)}</b></div>}
    {known && ctx.canEdit && (!more || full + partial > 0) && <div className="fb-found">на складе найдено {more ? "ещё " : ""}<b>{more ? full : `${full} из ${total}`}</b> поз.{partial > 0 && `, частично ${partial}`}</div>}
  </>;
}

function Act({ ctx, tone, onClick, children }: { ctx: Ctx; tone: "primary" | "secondary"; onClick: () => void; children: ReactNode }) {
  return <div className="card-act"><button type="button" className={`board-card-act ${tone}`} disabled={ctx.busy}
    onClick={(event) => { event.stopPropagation(); onClick(); }}>{children}</button></div>;
}

function Deadline({ card, now }: { card: BoardCard; now: Date }) {
  if (!card.deadline) return null;
  const tone = dueTone(card.deadline, now);
  return <span className={`fb-due${tone ? ` ${tone}` : ""}`} title={`Срок заявки: ${formatDay(card.deadline)}`}>срок {formatDayMonth(card.deadline)}</span>;
}

/** Компактная карточка в одну строку: закрытая. */
function CompactLine({ card, ctx, day, who }: { card: BoardCard; ctx: Ctx; day: string; who: string }) {
  const tail = [day, who].filter(Boolean).join(" · ");
  const names = [...new Set(card.requests.map(kbName))];
  return <article className="board-card is-closed" data-column={card.column} data-card={card.id} onClick={() => ctx.open(card)}>
    <div className="board-card-head">
      <span className="board-card-closed tone-ok" role="img" title="Закрыта" aria-label="Закрыта">✓</span>
      <button type="button" className="board-card-title" aria-label={`Открыть ${card.title}`} title={`${card.title} · ${kbList(names, 99)}${tail ? ` · ${tail}` : ""}`}
        onClick={(event) => { event.stopPropagation(); ctx.open(card); }}>
        {/* Макет 01: «проект · КБ», под ним кому выдано — своей строкой (на 1024 «08.12 · С…» не читалось), дата — ниже. */}
        <strong>{card.title}</strong>{who && <span className="board-card-tail is-who">{who}</span>}{day && <span className="board-card-tail">{day}</span>}</button>
      <CardMenu items={cardMenu(card, ctx)} label={card.title} />
    </div>
  </article>;
}

/** Меню «⋯»: «Открыть» и действия, которых нет на самой карточке. */
function cardMenu(card: BoardCard, ctx: Ctx) {
  const handout = ctx.canHandout;
  const back = card.requests.filter((request) => request.status === "КБ Выдана");
  const sort = card.requests.filter((request) => request.status === "КБ Возвращена");
  const stock = card.requests.filter(returnable);
  const step = nextStep(card, ctx);
  const hits = foundPositions(card.requests, ctx.canEdit && card.project && (card.column === "notStarted" || card.column === "picking") ? cardFound(ctx.found, card.project, card.requests).map((item) => item.line_id) : []);
  const found = hits.full + hits.partial;
  const finishable = completeRows(card.requests.map(kbRow)).map((row) => row.request);
  const ready = card.requests.filter(issuable);
  const partly = card.requests.filter((request) => request.status === PARTLY);
  return [{ label: "Открыть", run: () => ctx.open(card) },
    // Остальные шаги карточки — здесь: на самой карточке одна кнопка следующего шага (обход 09.12).
    ...(found > 0 ? [{ label: `Набрать найденное (${found})`, run: () => ctx.bindFound(card) }] : []),
    ...(ctx.canEdit && card.column === "picking" && finishable.length && step?.id !== "complete" ? [{ label: `Передать к выдаче${ofKits(card, finishable)}`, run: () => ctx.complete(card, finishable) }] : []),
    ...(handout && card.column === "toIssue" && ready.length && step?.id !== "issue" ? [{ label: card.requests.length > 1 ? `Выдать ${kbList(ready.map(kbName), 4)} целиком…` : "Выдать целиком…", run: () => ctx.issueWhole(card, ready) }] : []),
    ...(handout && card.column === "toIssue" && partly.length ? [{ label: "Закрыть остаток…", run: () => ctx.closeRemainder(card, partly) }] : []),
    ...(handout && card.column === "picking" && card.requests.some(partlyIssuable) ? [{ label: "Выдать набранное…", run: () => ctx.issuePicked(card, card.requests.filter(partlyIssuable)) }] : []),
    // «Ждёт поставки» — тот же случай «выдать по штукам»: что набрано на N комплектов, уходит, остальное ждёт.
    ...(handout && (card.column === "picking" || card.column === "waiting") && card.requests.some(portionable) && step?.id !== "portion" ? [{ label: "Выдать на N шт…", run: () => ctx.portion(card, card.requests.filter(portionable)) }] : []),
    ...(ctx.canEdit && card.column === "toIssue" && card.requests.some(waitsAfterPortions) && step?.id !== "pick" ? [{ label: "Продолжить набор…", run: () => ctx.open(card) }] : []),
    ...(handout && stock.length > 0 ? [{ label: "Вернуть на склад…", run: () => ctx.returnToStock(card, stock) }] : []),
    ...(handout && back.length > 0 ? [{ label: "Комплект вернулся…", run: () => ctx.giveBack(card, back) }] : []),
    ...(handout && sort.length > 0 ? [{ label: "Разнести…", run: () => ctx.giveBack(card, sort) }] : [])];
}

type StepCtx = BoardActions & Pick<Ctx, "canEdit" | "canHandout">;

/** Следующий шаг одной заявки в её строке таблицы — тот же, что у карточки доски; «открыть» открывает саму заявку. */
export function rowStep(request: FulfillmentRequest, ctx: StepCtx, now: Date) {
  const place = columnOf(request, now);
  if (!place) return null;
  const card: BoardCard = { id: `row:${request.id}`, column: place.column, project: projectOf(request), title: kitTitle(request), requests: [request], deadline: dayOf(request.deadline) };
  const step = nextStep(card, { ...ctx, open: () => ctx.openRequest(request) });
  // В строке одна КБ — перечень «: КБ1» лишний; «…» — кнопка сначала спросит.
  return step?.id === "complete" ? { ...step, label: "Передать к выдаче…" } : step;
}

/** Одна кнопка следующего шага карточки для того, кто смотрит (PRINCIPLES 4, обход 09.12); остальное — в «⋯». */
function nextStep(card: BoardCard, ctx: StepCtx): { id: string; label: string; run: () => void } | null {
  switch (card.column) {
    case "notStarted":
      return ctx.canEdit ? { id: "pick", label: "Набрать…", run: () => ctx.open(card) } : null;
    case "picking": {
      if (!ctx.canEdit) return null;
      const finishable = completeRows(card.requests.map(kbRow)).map((row) => row.request);
      return finishable.length === card.requests.length
        ? { id: "complete", label: `Передать к выдаче${ofKits(card, finishable)}`, run: () => ctx.complete(card, finishable) }
        : { id: "pick", label: "Продолжить набор…", run: () => ctx.open(card) };
    }
    case "waiting": {
      const byPieces = ctx.canHandout ? card.requests.filter(portionable) : [];
      return byPieces.length ? { id: "portion", label: "Выдать на N шт…", run: () => ctx.portion(card, byPieces) } : { id: "open", label: "Проверить приход…", run: () => ctx.open(card) };
    }
    case "toIssue": {
      if (!ctx.canHandout) return null;
      const byPieces = card.requests.filter(portionable);
      if (byPieces.length) {
        const more = byPieces.every((request) => request.status === PARTLY);
        return { id: "portion", label: more ? "Выдать ещё…" : "Выдать на N шт…", run: () => ctx.portion(card, byPieces) };
      }
      const ready = card.requests.filter(issuable);
      if (ready.length) return { id: "issue", label: "Выдать в цех…", run: () => ctx.issueWhole(card, ready) };
      // Выдано всё, что набрано, а строки ещё открыты: следующий шаг — добирать.
      return ctx.canEdit && card.requests.some(waitsAfterPortions) ? { id: "pick", label: "Продолжить набор…", run: () => ctx.open(card) } : null;
    }
    default:
      return null;
  }
}

function Body({ card, ctx }: { card: BoardCard; ctx: Ctx }) {
  const rows = card.requests.map(kbRow);
  const positions = rows.reduce((sum, row) => sum + row.total, 0);

  const start = workshopStartOf(card.requests);
  // «Цех с» стоит под сроком у каждой карточки; у набора её рисует FoundLine.
  const startLine = start ? <div className="fb-start">цех с <b>{formatDayMonth(start)}</b></div> : null;
  switch (card.column) {
    case "notStarted":
      return <>
        <div className="board-card-kb">{card.requests.length} КБ · {positions} поз.</div>
        <FoundLine card={card} ctx={ctx} />
      </>;
    case "picking": {
      const progress = progressOf(card.requests);
      const complete = completeRows(rows);
      return <>
        <div className="fb-progress"><span>набрано <b>{progress.done}</b> из {progress.total} поз.</span></div>
        <Bar {...progress} />
        <FoundLine card={card} ctx={ctx} more />
        <PickRows card={card} />
        {complete.length > 0 && <div className="kb-more">{card.requests.length === 1 ? "набрано полностью" : complete.length > 4 ? `набраны ${complete.length} КБ` : `${kbList(complete.map((row) => row.kb), 4)} ${complete.length > 1 ? "набраны" : "набран"} полностью`}</div>}
      </>;
    }
    case "waiting": {
      const progress = progressOf(card.requests);
      const lack = absentPositions(card.requests);
      const last = lastAbsentDay(card.requests);
      return <>
        {startLine}
        <div className="fb-progress"><span>набрано <b>{progress.done}</b> из {progress.total} поз.</span></div>
        <Bar {...progress} />
        <PickRows card={card} />
        <div className="todo danger">
          <span className="todo-who">Не хватает{last ? ` · отметка ${formatDayMonth(last)}` : ""}</span>
          <Lack list={lack} />
        </div>
      </>;
    }
    case "toIssue": {
      return <>
        {startLine}
        <KbBlock card={card} picked shop ctx={ctx} legacy={(request) => {
          if (request.status === PARTLY) {
            const extra = openExtraFor(request, ctx.all);
            return <Row key={request.id} kb={rowName(card, request)} value={<Handouts request={request} />}
              pills={extra ? <span className="fb-extra-pill">довыдача: {extraPositions(extra)} поз.</span> : undefined} />;
          }
          return <Row key={request.id} kb={rowName(card, request)} value={positionsText(request.lines ?? [])}
            pills={request.status === "Готов к выдаче" ? <Pill tone="ok">{request.handout_location || "на выдаче"}</Pill>
              : <Pill tone="wait">{request.handout_place || DEFAULT_PLACE} · не отправлен</Pill>} />;
        }} />
        <StillOpen card={card} />
      </>;
    }
    default:
      return null;
  }
}

/** Выдана часть комплекта, а позиции ещё открыты: что ждёт ГРН и что отмечено «нет на складе» (как в «Ждёт поставки»). */
function StillOpen({ card }: { card: BoardCard }) {
  const list = openPositions(card.requests.filter(waitsAfterPortions));
  if (!list.length) return null;
  return <div className="todo warn">
    <span className="todo-who">Ещё не набрано</span>
    <Lack list={list} />
  </div>;
}

function BoardCardView({ card, ctx }: { card: BoardCard; ctx: Ctx }) {
  if (card.column === "closed") {
    const last = card.requests.map((request) => request.at_closed ?? request.at_issued ?? "").sort().pop() ?? "";
    // «08.12 · Смирнова Е.» — когда и кому выдано (макет 01); получателей несколько — последний.
    const handouts = card.requests.flatMap((request) => request.handouts ?? []).sort((a, b) => String(a.issued_at).localeCompare(String(b.issued_at)));
    const who = shortName(handouts[handouts.length - 1]?.receiver.name ?? "");
    return <CompactLine card={card} ctx={ctx} day={last ? formatDayMonth(last) : ""} who={who} />;
  }
  const extra = card.requests.length === 1 && card.requests[0].kind === "extra" ? card.requests[0] : undefined;
  const main = extra ? mainOfExtra(extra, ctx.all) : undefined;
  return <article className={`board-card${extra ? " is-extra" : ""}`} data-column={card.column} data-card={card.id} onClick={() => ctx.open(card)}>
    <div className="board-card-head">
      <button type="button" className="board-card-title" aria-label={`Открыть ${card.title}`} title={card.title} onClick={(event) => { event.stopPropagation(); ctx.open(card); }}>
        <strong>{card.title}</strong></button>
      {card.requests.length === 1 && !card.title.includes(card.requests[0].number) && <span className="board-card-num" title="Номер заявки">{card.requests[0].number}</span>}
      <Deadline card={card} now={ctx.now} />
      <CardMenu items={cardMenu(card, ctx)} label={card.title} />
    </div>
    {card.requests.some(projectCancelled) && <div title="Проект отменён, а заявка осталась открытой"><Pill tone="danger">проект отменён</Pill></div>}
    {extra && <div className="fb-extra-why"><b>{extraReason(extra) || "довыдача"}</b></div>}
    <Body card={card} ctx={ctx} />
    {(() => { const step = nextStep(card, ctx); return step ? <Act ctx={ctx} tone="primary" onClick={step.run}>{step.label}</Act> : null; })()}
    {extra && main && <div className="fb-xlink">Довыдача для <button type="button" className="link-button" onClick={(event) => { event.stopPropagation(); ctx.openRequest(main); }}>{kitTitle(main)} ↗</button>{(() => { const column = columnOf(main, ctx.now)?.column; return column === "closed" ? " (закрыта)" : ` (в «${COLUMNS.find((info) => info.id === column)?.title ?? "цехе"}»)`; })()}</div>}
    <OverReport card={card} ctx={ctx} />
  </article>;
}

/** Первые 20 карточек группы, дальше «ещё N · показать». */
function Cards({ cards, ctx }: { cards: BoardCard[]; ctx: Ctx }) {
  const [shown, setShown] = useState(PAGE_SIZE);
  const rest = cards.length - shown;
  return <>
    {cards.slice(0, shown).map((card) => <BoardCardView key={card.id} card={card} ctx={ctx} />)}
    {rest > 0 && <button type="button" className="board-more" onClick={() => setShown(shown + PAGE_SIZE)}>ещё {rest} · показать</button>}
  </>;
}

function Group({ id, title, tone, cards, ctx, folded, toggle }: {
  id: string; title: string; tone?: string; cards: BoardCard[]; ctx: Ctx; folded: boolean; toggle: (id: string) => void;
}) {
  const kbs = cards.reduce((sum, card) => sum + card.requests.length, 0);
  return <div className="board-group">
    <button type="button" className={`board-group-head${tone ? ` ${tone}` : ""}`} aria-expanded={!folded} onClick={() => toggle(id)}>
      <span aria-hidden="true">{folded ? "▸" : "▾"}</span>
      <span className="board-group-text">{title} · {cards.length}<span className="muted"> · {kbs} КБ</span></span></button>
    {!folded && <Cards cards={cards} ctx={ctx} />}
  </div>;
}

/** Пустая стадия — узкая полоса (обход 26.12, KIT-20): место уходит колонкам с работой; нажали — колонка с пояснением. */
function Strip({ info, empty, open }: { info: ColumnInfo; empty: string; open: () => void }) {
  return <section className="board-column fb-strip" data-column={info.id} aria-label={info.title}>
    <button type="button" aria-expanded="false" title={`Пусто. ${empty}`} onClick={open}>{info.title} <b>0</b></button>
  </section>;
}

/** Список недостающего в колонке «Ждёт поставки»: `table` — по отбору доски, `state` — ответ сервера. */
interface Lacking { table: ShortageTable; state: ShortageState; phone: boolean; empty: string; filter: string }
/** Пустая «Ждёт поставки»: «есть на складе» — только когда сервер это посчитал. */
const nothingLacks = (info: ColumnInfo, state: ShortageState, picking: boolean) => (!picking || state.lines ? info.empty
  : state.loading ? "Считаю, чего не хватает…" : "Чего не хватает, не посчитано — обновите.");

function Column({ info, cards, ctx, filtered, folded, toggle, fold: foldColumn, lacking }: {
  lacking?: Lacking;
  info: ColumnInfo; cards: BoardCard[]; ctx: Ctx; filtered: boolean; folded: Record<string, boolean>; toggle: (id: string) => void; fold?: () => void;
}) {
  const kbs = cards.reduce((sum, card) => sum + card.requests.length, 0);
  const fold = (id: string) => folded[`${info.id}:${id}`] ?? false;
  const grouped = (): ReactNode => {
    if (info.id === "notStarted" || info.id === "toIssue") {
      return START_GROUPS.map((group) => ({ group, list: cards.filter((card) => startGroup(card, ctx.now) === group.id) })).filter((item) => item.list.length)
        .map(({ group, list }) => <Group key={group.id} id={`${info.id}:${group.id}`} title={group.title} tone={group.id === "overdue" || group.id === "wait" ? "is-late" : group.id === "due" ? "is-soon" : undefined} cards={list} ctx={ctx}
          folded={fold(group.id)} toggle={toggle} />);
    }
    return <Cards cards={cards} ctx={ctx} />;
  };
  const short = lacking !== undefined && lacking.table.rows.length > 0;
  return <section className={`board-column${info.context ? " is-context" : ""}`} data-column={info.id} aria-label={info.title}>
    <header className="board-column-head">
      <h2>{info.title}</h2>
      {(!short || cards.length > 0) && <span className="board-count">{cards.length}<span className="muted"> · {kbs} КБ</span></span>}
    </header>
    {/* Пустой стадии её правило говорит пояснение ниже — двумя строками об одном не пишем. */}
    {(cards.length > 0 || filtered) && !short && <div className="fb-hint muted">{info.hint}</div>}
    <div className="board-column-body">
      {short && <Shortage table={lacking.table} phone={lacking.phone} busy={ctx.busy} filter={lacking.filter} open={ctx.openLine} />}
      {lacking?.state.error && <div className="error-banner" role="alert"><FulfillmentErrorText text={lacking.state.error} /> <button type="button" className="secondary small" onClick={lacking.state.retry}>Повторить</button></div>}
      {short && cards.length > 0 && <div className="sh-sub">Ждут целиком</div>}
      {cards.length ? grouped() : !short && !lacking?.state.error && <div className="board-empty muted">{filtered ? "Ничего не найдено." : lacking?.empty ?? info.empty}{foldColumn && <button type="button" className="link-button fb-fold" onClick={foldColumn}>Свернуть</button>}</div>}
      {info.id === "closed" && <button type="button" className="board-journal link-button" onClick={ctx.archive}>Старше 30 дней — в архиве</button>}
    </div>
  </section>;
}

/** Фильтр «Заказчик» доски и таблицы: «Все заказчики» — без отбора; проект без заказчика — «Без заказчика». */
export function CustomerFilter({ customers, value, onChange }: { customers: string[]; value: string; onChange: (value: string) => void }) {
  return <select className="board-customer" aria-label="Заказчик" value={value} onChange={(event) => onChange(event.target.value)}>
    <option value="">Все заказчики</option>{customers.map((name) => <option key={name} value={name}>{name}</option>)}
  </select>;
}

export function FulfillmentBoard({ requests, customers, customer, onCustomer, loaded, busy, canEdit, canHandout, initialQuery, reload, ...actions }: BoardActions & {
  customers: string[]; customer: string; onCustomer: (value: string) => void;
  requests: FulfillmentRequest[]; loaded: boolean; busy: boolean; canEdit: boolean; canHandout: boolean; initialQuery: string;
  /** Перечитать заявки после «Скан ГРН» и «Набрать найденное». */
  reload?: () => void | Promise<void>;
}) {
  const [query, setQuery] = useState(initialQuery);
  // Один активный чип (на одном экране — пять; в прежних двух — «Просрочено»).
  const [chip, setChip] = useState<ChipId | null>(null);
  const late = chip === "late";
  const [folded, setFolded] = useState<Record<string, boolean>>({});
  // «Сейчас» меняется со списком заявок: срок «сегодня» не залипает на открытой с вечера вкладке после обновления.
  const now = useMemo(() => shopNow(), [requests]);
  const matched = useMemo(() => requests.filter((request) => requestMatches(request, query)), [requests, query]);
  const countOf = (id: ChipId) => Object.values(buildBoard(matched.filter(chipTest(id, now)), now)).reduce((sum, cards) => sum + cards.length, 0);
  // Столько карточек, сколько покажет доска после клика по чипу.
  const counts = useMemo(() => Object.fromEntries(CHIPS.map((item) => [item.id, countOf(item.id)])) as Record<ChipId, number>, [matched, now]);
  const board = useMemo(() => buildBoard(chip ? matched.filter(chipTest(chip, now)) : matched, now), [matched, chip, now]);
  const filtered = Boolean(query.trim() || chip || customer);
  // Проекты карточек набора: «найдено на складе» читается одним запросом на все (склад — один раз) и только когда
  // меняется набор проектов или заявки/их версии — после загрузки или перезагрузки доски, не на каждый новый массив.
  // По всей доске, а не по отбору: поиск (и скан, который печатается в то же поле) не перечитывает «найдено».
  const fullBoard = useMemo(() => buildBoard(requests, now), [requests, now]);
  const pickCards = useMemo(() => (["notStarted", "picking", "waiting"] as ColumnId[]).flatMap((id) => fullBoard[id]), [fullBoard]);
  const pickProjects = useMemo(() => [...new Set(pickCards.map((card) => card.project).filter(Boolean))].sort().slice(0, 200), [pickCards]);
  const stamp = useMemo(() => requestsStamp(pickCards.flatMap((card) => card.requests)), [pickCards]);
  const found = useBoardFound(pickProjects, loaded && canEdit, stamp);
  const [bindError, setBindError] = useState("");
  const [bindBusy, setBindBusy] = useState(false);
  const [bindNote, setBindNote] = useState("");
  // Строка итога «Набрать найденное» живёт до следующего действия или перезагрузки доски (свою перезагрузку пропускаем).
  const ownReload = useRef(false);
  useEffect(() => {
    if (ownReload.current) { ownReload.current = false; return; }
    setBindNote(""); setBindError("");
  }, [stamp]);
  async function reloadOwn() { ownReload.current = true; await reload?.(); }
  async function bindFound(card: BoardCard) {
    if (bindBusy || !card.project) return;
    // Только строки этой карточки и версии только их заявок: остальные КБ проекта эта кнопка не трогает.
    const lines = cardFound(found, card.project, card.requests);
    if (lines.length === 0) return;
    const ids = new Set(lines.map((item) => item.request_id));
    ownReload.current = false; setBindBusy(true); setBindError(""); setBindNote("");
    try {
      const done = await fulfillmentApi.bindFound(card.project, lines.map((item) => item.line_id), versionsOf(card.requests.filter((request) => ids.has(request.id))));
      await reloadOwn();
      const partial = done.partial_positions ? `, частично ${done.partial_positions}` : "";
      setBindNote(`${card.title}: назначено поз. ${done.reserved_positions}${partial}`);
    } catch (reason) {
      // 409 — заявку изменили: причина и перечитанная доска; 422 «нечего набирать» — строка рядом с кнопкой.
      if (reason instanceof ApiError && reason.status === 409) await reloadOwn();
      setBindError(`${card.title}: ${failureText(reason, "Не удалось набрать найденное")}`);
    } finally { setBindBusy(false); }
  }
  // «Ждёт поставки»: чего не хватает тем, кого набирают, — и выданным частично, у которых строки ещё открыты («Ещё не
  // набрано»). Считается по всей доске, показывается по отбору.
  const picked = useMemo(() => countedOf(fullBoard), [fullBoard]);
  const pickedStamp = useMemo(() => requestsStamp(picked), [picked]);
  const shortage = useShortage(loaded && picked.length > 0, pickedStamp);
  const lackingAll = useMemo(() => shortageTable(shortage.lines ?? [], picked, now), [shortage.lines, picked, now]);
  const lackingShown = useMemo(() => shortageTable(shortage.lines ?? [], countedOf(board), now), [shortage.lines, board, now]);
  const filterText = [query.trim() && `поиск «${query.trim()}»`, chip && CHIPS.find((item) => item.id === chip)?.label, customer && `заказчик ${customer}`].filter(Boolean).join(", ");
  const ctx: Ctx = { ...actions, all: requests, now, busy: busy || bindBusy, canEdit, canHandout, found, bindFound: (card) => void bindFound(card) };
  const toggle = (id: string) => setFolded((current) => ({ ...current, [id]: !current[id] }));
  // Ноутбук (K9): «Закрыто» занимало пятую часть экрана ради одной карточки — здесь это ссылка в строке отборов, колонка
  // открывается по ней. Поиск нашёл закрытую заявку — колонка показывается сама.
  const laptop = useMedia("(max-width: 1500px)");
  const [closedOpen, setClosedOpen] = useState(false);
  const closedShown = !laptop || closedOpen || (filtered && board.closed.length > 0);
  // Телефон (обход 26.12, KIT-26): одна стадия во всю ширину, стадии — вкладками над ней. Выбранная вкладка держится; отбор
  // оставил её пустой — показывается первая, где есть карточки.
  const phone = useMedia("(max-width: 640px)");
  const [stage, setStage] = useState<{ id: ColumnId; of: string } | null>(null);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const filterKey = `${query}|${chip ?? ""}|${customer}`;
  const current = stage && (stage.of === filterKey || board[stage.id].length > 0) ? stage.id : COLUMNS.find((info) => board[info.id].length > 0)?.id ?? "notStarted";
  // Пуста вся стадия, а не её отбор: поиск колонок не сворачивает. Доска без работы вовсе — колонки с пояснениями.
  const [unfolded, setUnfolded] = useState<Partial<Record<ColumnId, boolean>>>({});
  const anyWork = COLUMNS.some((info) => !info.context && fullBoard[info.id].length > 0);
  const strip = (id: ColumnId) => anyWork && id !== "closed" && fullBoard[id].length === 0 && !(id === "waiting" && (lackingAll.rows.length > 0 || shortage.error));
  // Со списком колонка шире остальных: деталь, «Всего» и хотя бы два-три проекта видны без прокрутки.
  const small = useMedia("(max-width: 1180px)");
  const wide = lackingShown.rows.length > 0 ? `minmax(300px, ${small ? "1.8" : "2"}fr)` : "";
  const columns = phone ? COLUMNS.filter((info) => info.id === current) : closedShown ? COLUMNS : COLUMNS.filter((info) => info.id !== "closed");
  const grid = columns.map((info) => (!phone && strip(info.id) && !unfolded[info.id] ? "40px" : info.id === "closed" && !phone ? "minmax(124px, .8fr)" : info.id === "waiting" && wide ? wide : "minmax(150px, 1fr)")).join(" ");
  // Нет права набора — нет и поля скана: код, отсканированный мимо поиска, ищет заявку этой партии.
  useScanAnywhere((code) => setQuery(latinKeys(code)), !canEdit);
  // Скан из открытого «⋯» приходит в поле как набран и отправляет форму: в русской раскладке партия находится по латинским
  // клавишам. Набранное рукой («713К.4») и так находит — его не трогаем.
  const finds = (text: string) => requests.some((request) => requestMatches(request, text));
  const searchByKeys = () => { if (!finds(query) && finds(latinKeys(query))) setQuery(latinKeys(query)); };

  return <div className="board fb" data-mode="all">
    <div className="board-tools">
      {/* Одно поле поиска и скана (обход 09.12): слова — фильтр доски, Enter с кодом ГРН — скан (партия встаёт в резерв
          там, где её ждут, и открывается этот проект); у кого нет права набора — только поиск. */}
      {canEdit
        ? <ScanGrnField requests={requests} compact query={query} onQuery={setQuery} onScanned={actions.scanned}
          onChanged={async () => { setBindNote(""); setBindError(""); await reload?.(); }} />
        : <form className="fb-scan is-compact is-shared" onSubmit={(event) => { event.preventDefault(); searchByKeys(); }}><input type="search" data-scan-field="" className="board-search" aria-label="Поиск по доске" placeholder="Проект, КБ, № заявки, артикул, ГРН" value={query} onChange={(event) => setQuery(event.target.value)} /></form>}
      {phone && <button type="button" className="secondary fb-filters-key" aria-expanded={filtersOpen} onClick={() => setFiltersOpen(!filtersOpen)}>Отбор{chip || customer ? <> · <b>{(chip ? 1 : 0) + (customer ? 1 : 0)}</b></> : null}</button>}
      {(!phone || filtersOpen) && <>{CHIPS.map((item) => <button key={item.id} type="button" className={`board-chip${chip === item.id ? " on" : ""}`} aria-pressed={chip === item.id}
        onClick={() => setChip(chip === item.id ? null : item.id)}>{item.label} <b>{counts[item.id]}</b></button>)}
      <CustomerFilter customers={customers} value={customer} onChange={onCustomer} /></>}
      {laptop && !phone && !(filtered && board.closed.length > 0) && <button type="button" className="link-button fb-closed-link" aria-pressed={closedOpen} title="Закрытые за 30 дней" onClick={() => setClosedOpen(!closedOpen)}>{closedOpen ? "Скрыть закрытые" : <>Закрыто <b>{board.closed.length}</b></>}</button>}
      {filtered && <button type="button" className="link-button" onClick={() => { setQuery(""); setChip(null); onCustomer(""); }}>Сбросить</button>}
      {(!canEdit || !canHandout) && <span className="fb-viewonly" role="note">{!canEdit && !canHandout ? "только просмотр" : !canEdit ? "набор — только просмотр" : "выдача и возврат — только просмотр"}</span>}
    </div>
    {bindNote && <div className="fb-scan-res" role="status">{bindNote}</div>}
    {bindError && <div className="fb-scan-err" role="alert"><FulfillmentErrorText text={bindError} /></div>}
    {!loaded ? <div className="empty">Загружаю…</div>
      : <>
        {phone && <div className="seg-tabs fb-stage-tabs" role="tablist" aria-label="Стадия">{COLUMNS.map((info) => <button key={info.id} type="button" role="tab" aria-selected={current === info.id}
          className={current === info.id ? "on" : undefined} onClick={() => setStage({ id: info.id, of: filterKey })}>{info.title} <b>{info.id === "waiting" && lackingShown.rows.length > 0 ? `${lackingShown.rows.length} поз.` : board[info.id].length}</b></button>)}</div>}
        <div className="board-columns fb-columns fb-stages" style={{ "--fb-grid": grid } as React.CSSProperties}>
          {columns.map((info) => !phone && strip(info.id) && !unfolded[info.id]
            ? <Strip key={info.id} info={info} empty={info.id === "waiting" ? nothingLacks(info, shortage, picked.length > 0) : info.empty} open={() => setUnfolded({ ...unfolded, [info.id]: true })} />
            : <Column key={info.id} info={info} cards={board[info.id]} ctx={ctx} filtered={filtered} folded={folded} toggle={toggle}
              lacking={info.id === "waiting" ? { table: lackingShown, state: shortage, phone, empty: nothingLacks(info, shortage, picked.length > 0), filter: filterText } : undefined}
              fold={!phone && strip(info.id) ? () => setUnfolded({ ...unfolded, [info.id]: false }) : undefined} />)}
        </div>
      </>}
  </div>;
}
