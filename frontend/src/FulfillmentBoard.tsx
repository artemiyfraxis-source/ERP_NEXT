import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ApiError, failureText, fulfillmentApi } from "./api";
import type { FulfillmentHandout, FulfillmentRequest } from "./api";
import { formatDay, formatDayMonth } from "./format";
import { issuable, partlyIssuable, projectOf } from "./FulfillmentPage";
import { CardMenu } from "./IntakeBoardView";
import {
  absentPositions, arrivalLabel, buildBoard, CHIPS, chipTest, COLUMNS, completeRows, DEADLINE_GROUPS, deadlineGroup, dueTone, extraPositions, extraReason, kbList, kbName, kbRow, lastAbsentDay,
  mainOfExtra, openExtraFor, overReportOf, PAGE_SIZE, workshopStartOf, PARTLY, pieceRow, portionable, portionPrimary, progressOf, requestMatches, columnOf, startGroup, START_GROUPS,
  type ChipId, type PieceRow, type BoardCard, type BoardMode, type ColumnId, type ColumnInfo,
} from "./fulfillmentBoardModel";
import { cardFound, requestsStamp, ScanGrnField, useBoardFound, versionsOf, type BoardFound } from "./FulfillmentPick";
import "./productionIntake.css";
import "./fulfillmentBoard.css";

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
/** Подгруппы колонки «Набирается» экрана выдачи; «Не начата» свёрнута, пока владелец не раскроет. */
const GIVE_GROUPS: Array<{ id: string; title: string }> = [
  { id: "part", title: "Можно выдать часть" }, { id: "soon", title: "Скоро к выдаче" }, { id: "idle", title: "Не начата" },
];

export interface OpenOptions { tab?: string; issue?: boolean }
export interface BoardActions {
  open: (card: BoardCard, options?: OpenOptions) => void;
  complete: (card: BoardCard, requests: FulfillmentRequest[]) => void;
  sendOut: (card: BoardCard, requests: FulfillmentRequest[]) => void;
  issuePicked: (card: BoardCard, requests: FulfillmentRequest[]) => void;
  /** «Выдать на N шт…», «Закрыть остаток…», «Подтвердить…» — окна на КБ карточки (страница открывает окно). */
  portion: (card: BoardCard, requests: FulfillmentRequest[]) => void;
  closeRemainder: (card: BoardCard, requests: FulfillmentRequest[]) => void;
  confirmOver: (card: BoardCard, requests: FulfillmentRequest[]) => void;
  archive: () => void;
  /** «Комплект вернулся…» / «Разнести…»: окно возврата на КБ карточки (на одном экране). */
  giveBack: (card: BoardCard, requests: FulfillmentRequest[]) => void;
  /** Окно проекта на вкладке одной заявки (ссылка между довыдачей и её КБ). */
  openRequest: (request: FulfillmentRequest) => void;
}
interface Ctx extends BoardActions {
  mode: BoardMode; now: Date; busy: boolean; canEdit: boolean; canHandout: boolean;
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
    const extra = ctx && ctx.mode === "all" ? openExtraFor(row.request, ctx.all) : undefined;
    return <div className="fb-piece" key={row.request.id} data-kb={row.kb}>
      <span className="kb">{row.kb}</span><span className="fb-piece-q">{row.total} шт</span>
      <div className="fb-bar" role="img" aria-label={`выдано ${row.issued} из ${row.total} шт, набрано на ${row.covered}${extra ? ", есть довыдача" : ""}`}>
        <span className={extra ? "fb-bar-extra" : "fb-bar-done"} style={{ width: pct(row.issued, row.total) }} /><span className="fb-bar-ready" style={{ width: pct(row.covered - row.issued, row.total) }} /></div>
      <span className="fb-piece-t">{row.issued > 0 || !picked ? <>выдано <b>{row.issued}</b> из {row.total}</> : <>набрано на <b>{row.covered}</b> из {row.total}</>}
        {row.delivered !== null && <>, сдано <b>{row.delivered}</b></>}
        {extra && <span className="fb-extra-pill">довыдача: {extraPositions(extra)} поз.</span>}</span>
      {shop && <div className="fb-piece-t"><Handouts request={row.request} /></div>}
      {extra && ctx && <div className="fb-piece-t fb-xlink">Довыдача набирается · <button type="button" className="link-button" onClick={(event) => { event.stopPropagation(); ctx.openRequest(extra); }}>{kbName(extra)} · довыдача ↗</button></div>}
    </div>;
  })}{rows.length > ROWS_SHOWN && <div className="kb-more">ещё {rows.length - ROWS_SHOWN} КБ</div>}</div>;
}

/** КБ карточки: у кого есть количество — со шкалой штук, остальные — прежней строкой `legacy`. */
function KbBlock({ card, legacy, picked, shop, ctx }: { card: BoardCard; legacy: (request: FulfillmentRequest) => ReactNode; picked?: boolean; shop?: boolean; ctx?: Ctx }) {
  const pieces = card.requests.map(pieceRow).filter((row): row is PieceRow => row !== null);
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
  return <Rows more={Math.max(0, open.length - ROWS_SHOWN)}>{open.slice(0, ROWS_SHOWN).map((row) => <Row key={row.request.id} kb={row.kb}
    value={`${row.done}/${row.total}`}
    pills={<>{row.waiting > 0 && <Pill tone="warn">ждут ГРН {row.waiting}</Pill>}{row.absent > 0 && <Pill tone="danger">нет {row.absent}</Pill>}</>} />)}</Rows>;
}

/** «цех с 08.12» и «на складе найдено 12 из 14 поз.» с кнопкой «Набрать найденное · 12» у карточки набора. Считаются
    строки ЭТОЙ карточки: у проекта, разнесённого по колонкам, каждая карточка показывает и набирает только свои КБ. */
function FoundLine({ card, ctx, more = false }: { card: BoardCard; ctx: Ctx; more?: boolean }) {
  const start = workshopStartOf(card.requests);
  const known = Boolean(ctx.found[card.project]);
  const found = known ? cardFound(ctx.found, card.project, card.requests).length : 0;
  const total = card.requests.reduce((sum, request) => sum + (request.lines ?? []).length, 0);
  return <>
    {start && <div className="fb-start">цех с <b>{formatDayMonth(start)}</b></div>}
    {known && ctx.canEdit && (!more || found > 0) && <div className="fb-found">на складе найдено {more ? "ещё " : ""}<b>{more ? found : `${found} из ${total}`}</b> поз.</div>}
    {ctx.canEdit && found > 0 && <Act ctx={ctx} tone="primary" onClick={() => ctx.bindFound(card)}>Набрать найденное · {found}</Act>}
  </>;
}

function Act({ ctx, tone, onClick, children }: { ctx: Ctx; tone: "primary" | "secondary"; onClick: () => void; children: ReactNode }) {
  return <div className="card-act"><button type="button" className={`board-card-act ${tone}`} disabled={ctx.busy}
    onClick={(event) => { event.stopPropagation(); onClick(); }}>{children}</button></div>;
}

function Deadline({ card, now, mode }: { card: BoardCard; now: Date; mode: BoardMode }) {
  // Срок заявки — про набор и выдачу; у вернувшегося он больше ничего не значит. На одном экране у «В цехе» срок остаётся.
  if (!card.deadline || card.column === "returned" || (card.column === "inShop" && mode !== "all")) return null;
  const tone = dueTone(card.deadline, now);
  return <span className={`fb-due${tone ? ` ${tone}` : ""}`} title={`Срок заявки: ${formatDay(card.deadline)}`}>срок {formatDayMonth(card.deadline)}</span>;
}

/** Компактная карточка в одну строку: закрытая и «на выдаче». */
function CompactLine({ card, ctx, tail }: { card: BoardCard; ctx: Ctx; tail: string }) {
  const names = [...new Set(card.requests.map(kbName))];
  return <article className="board-card is-closed" data-column={card.column} data-card={card.id} onClick={() => ctx.open(card)}>
    <div className="board-card-head">
      {card.column === "closed" ? <span className="board-card-closed tone-ok" role="img" title="Закрыта" aria-label="Закрыта">✓</span> : <span className="board-card-closed tone-ok" role="img" title="На выдаче" aria-label="На выдаче">✓</span>}
      <button type="button" className="board-card-title" aria-label={`Открыть ${card.title}`} title={`${card.title} · ${kbList(names, 99)}${tail ? ` · ${tail}` : ""}`}
        onClick={(event) => { event.stopPropagation(); ctx.open(card); }}>
        <strong>{card.title}</strong><span className="board-card-customer"> · {kbList(names)}{tail ? ` · ${tail}` : ""}</span></button>
      <CardMenu items={[{ label: "Открыть", run: () => ctx.open(card) }]} label={card.title} />
    </div>
  </article>;
}

function Body({ card, ctx }: { card: BoardCard; ctx: Ctx }) {
  const rows = card.requests.map(kbRow);
  const names = (list: FulfillmentRequest[]) => kbList(list.map(kbName), 4);
  const positions = rows.reduce((sum, row) => sum + row.total, 0);
  const firstTab = card.requests[0]?.id;
  const all = ctx.mode === "all";
  const pickSide = ctx.mode !== "give";
  const start = workshopStartOf(card.requests);
  // На одном экране «цех с» стоит под сроком у каждой карточки; у набора её рисует FoundLine.
  const startLine = all && start ? <div className="fb-start">цех с <b>{formatDayMonth(start)}</b></div> : null;
  switch (card.column) {
    case "notStarted":
      return <>
        <div className="board-card-kb">{card.requests.length} КБ · {positions} поз.</div>
        {pickSide && <FoundLine card={card} ctx={ctx} />}
        {ctx.canEdit && <Act ctx={ctx} tone="primary" onClick={() => ctx.open(card)}>Набрать…</Act>}
      </>;
    case "picking": {
      const progress = progressOf(card.requests);
      const complete = completeRows(rows);
      const finishable = pickSide ? complete.map((row) => row.request) : [];
      const part = card.bucket === "part" ? card.requests : [];
      return <>
        <div className="fb-progress"><span>набрано <b>{progress.done}</b> из {progress.total} поз.</span></div>
        <Bar {...progress} />
        {pickSide && <>
          <FoundLine card={card} ctx={ctx} more />
          <PickRows card={card} />
          {complete.length > 0 && <div className="kb-more">{complete.length > 4 ? `набраны ${complete.length} КБ` : `${kbList(complete.map((row) => row.kb), 4)} ${complete.length > 1 ? "набраны" : "набран"} полностью`}</div>}
          {ctx.canEdit && finishable.length > 0 && <Act ctx={ctx} tone="secondary" onClick={() => ctx.complete(card, finishable)}>Укомплектован {names(finishable)}</Act>}
          {ctx.canEdit && <Act ctx={ctx} tone="primary" onClick={() => ctx.open(card)}>Продолжить набор…</Act>}
        </>}
        {ctx.mode === "give" && ctx.canHandout && part.length > 0 && <Act ctx={ctx} tone="secondary" onClick={() => ctx.issuePicked(card, part)}>Выдать набранное…</Act>}
        {ctx.mode === "give" && ctx.canHandout && card.requests.some(portionable) && <Act ctx={ctx} tone="secondary" onClick={() => ctx.portion(card, card.requests.filter(portionable))}>Выдать на N шт…</Act>}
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
          <span className="todo-who">{all ? "Не хватает" : "Нет на складе"}{last ? ` · отметка ${formatDayMonth(last)}` : ""}</span>
          {lack.slice(0, 4).map((item) => <div key={`${item.name}|${item.unit}`} className="fb-lack"><span className="nm" title={item.name}>{item.name}</span><span className="n">{item.qty} {item.unit}</span>
            {/* Приход — по закупке того же проекта и артикула (`arrival`, сервер); нет закупки — честно «срок не известен». */}
            {all && (() => { const eta = arrivalLabel(item.arrival, ctx.now); return <span className={`fb-lack-eta${eta.late ? " late" : eta.title ? " known" : ""}`} title={eta.title || undefined}>{eta.text}</span>; })()}</div>)}
          {lack.length > 4 && <div className="kb-more">ещё {lack.length - 4}</div>}
        </div>
        {all && <Act ctx={ctx} tone="secondary" onClick={() => ctx.open(card)}>Проверить приход…</Act>}
      </>;
    }
    case "picked": {
      const places = [...new Set(card.requests.map((request) => request.handout_place || DEFAULT_PLACE))];
      return <>
        <Rows more={Math.max(0, rows.length - ROWS_SHOWN)}>{rows.slice(0, ROWS_SHOWN).map((row) => <Row key={row.request.id} kb={row.kb} value={`${row.total} поз.`} />)}</Rows>
        <div className="fb-place">Место выдачи: <b>{places.length === 1 ? places[0] : "по КБ разное"}</b>{" "}
          {ctx.canEdit && <button type="button" className="link-button" onClick={(event) => { event.stopPropagation(); ctx.open(card, { tab: firstTab }); }}>другое</button>}</div>
        {ctx.canEdit && <Act ctx={ctx} tone="primary" onClick={() => ctx.sendOut(card, card.requests)}>Отправить на выдачу {names(card.requests)}</Act>}
      </>;
    }
    case "toIssue": {
      const ready = card.requests.filter(issuable);
      const byPieces = card.requests.filter(portionable);
      return <>
        {startLine}
        <KbBlock card={card} picked ctx={ctx} legacy={(request) => <Row key={request.id} kb={kbName(request)} value={`${(request.lines ?? []).length} поз.`}
          pills={request.status === "Готов к выдаче" ? <Pill tone="ok">{request.handout_location || "на выдаче"}</Pill>
            : <Pill tone="wait">{request.handout_place || DEFAULT_PLACE} · не отправлен</Pill>} />} />
        {ctx.canHandout && byPieces.length > 0 && <Act ctx={ctx} tone={portionPrimary(byPieces[0]) ? "primary" : "secondary"} onClick={() => ctx.portion(card, byPieces)}>Выдать на N шт…</Act>}
        {ctx.canHandout && ready.length > 0 && <Act ctx={ctx} tone={byPieces.length ? "secondary" : "primary"} onClick={() => ctx.open(card, { issue: true })}>Выдать {names(ready)}{byPieces.length ? " целиком" : ""}…</Act>}
      </>;
    }
    case "inShop": {
      const byPieces = card.requests.filter(portionable);
      const partly = card.requests.filter((request) => request.status === PARTLY);
      const back = card.requests.filter((request) => request.status === "КБ Выдана");
      return <>
        {startLine}
        <KbBlock card={card} shop ctx={ctx} legacy={(request) => {
          const extra = all ? openExtraFor(request, ctx.all) : undefined;
          return <Row key={request.id} kb={kbName(request)}
            value={<Handouts request={request} />}
            pills={extra ? <span className="fb-extra-pill">довыдача: {extraPositions(extra)} поз.</span> : request.kind === "extra" ? <Pill tone="info">довыдача</Pill> : undefined} />;
        }} />
        {all ? <>
          {ctx.canHandout && byPieces.length > 0 && <Act ctx={ctx} tone="primary" onClick={() => ctx.portion(card, byPieces)}>Выдать ещё…</Act>}
          {ctx.canHandout && partly.length > 0 && <Act ctx={ctx} tone="secondary" onClick={() => ctx.closeRemainder(card, partly)}>Закрыть остаток…</Act>}
          {ctx.canHandout && back.length > 0 && <Act ctx={ctx} tone="secondary" onClick={() => ctx.giveBack(card, back)}>Комплект вернулся…</Act>}
        </> : <>
          {ctx.canHandout && byPieces.length > 0 && <Act ctx={ctx} tone="primary" onClick={() => ctx.portion(card, byPieces)}>Выдать на N шт…</Act>}
          {ctx.canHandout && <Act ctx={ctx} tone="secondary" onClick={() => ctx.open(card, { tab: firstTab })}>Комплект вернулся…</Act>}
        </>}
      </>;
    }
    case "returned":
      return <>
        <Rows more={Math.max(0, rows.length - ROWS_SHOWN)}>{rows.slice(0, ROWS_SHOWN).map((row) => <Row key={row.request.id} kb={row.kb}
          value={row.request.at_returned ? `вернулась ${formatDayMonth(row.request.at_returned)}` : "вернулась"}
          pills={row.request.return_location ? <Pill tone="wait">{row.request.return_location}</Pill> : undefined} />)}</Rows>
        {ctx.canHandout && <Act ctx={ctx} tone="primary" onClick={() => all ? ctx.giveBack(card, card.requests) : ctx.open(card, { tab: firstTab })}>{all ? "Разнести…" : "Разнести возврат…"}</Act>}
      </>;
    default:
      return null;
  }
}

function BoardCardView({ card, ctx }: { card: BoardCard; ctx: Ctx }) {
  if (card.column === "closed") {
    const last = card.requests.map((request) => request.at_closed ?? "").sort().pop() ?? "";
    return <CompactLine card={card} ctx={ctx} tail={last ? formatDayMonth(last) : ""} />;
  }
  if (card.bucket === "handout") {
    const place = [...new Set(card.requests.map((request) => request.handout_location).filter(Boolean))].join(", ");
    return <CompactLine card={card} ctx={ctx} tail={place} />;
  }
  const all = ctx.mode === "all";
  const partly = ctx.canHandout ? card.requests.filter((request) => request.status === PARTLY) : [];
  // На одном экране «Закрыть остаток…» лежит на карточке «В цехе», а «Выдать набранное…» и порции — в меню «⋯» карточки набора.
  const menu = [{ label: "Открыть", run: () => ctx.open(card) },
    ...(all ? [] : partly.map((request) => ({ label: `Закрыть остаток${card.requests.length > 1 ? ` ${kbName(request)}` : ""}…`, run: () => ctx.closeRemainder(card, [request]) }))),
    ...(all && ctx.canHandout && card.column === "picking" && card.requests.some(partlyIssuable)
      ? [{ label: "Выдать набранное…", run: () => ctx.issuePicked(card, card.requests.filter(partlyIssuable)) }] : []),
    ...(all && ctx.canHandout && card.column === "picking" && card.requests.some(portionable)
      ? [{ label: "Выдать на N шт…", run: () => ctx.portion(card, card.requests.filter(portionable)) }] : [])];
  const extra = all && card.requests.length === 1 && card.requests[0].kind === "extra" ? card.requests[0] : undefined;
  const main = extra ? mainOfExtra(extra, ctx.all) : undefined;
  return <article className={`board-card${extra ? " is-extra" : ""}`} data-column={card.column} data-card={card.id} onClick={() => ctx.open(card)}>
    <div className="board-card-head">
      <button type="button" className="board-card-title" aria-label={`Открыть ${card.title}`} title={card.title} onClick={(event) => { event.stopPropagation(); ctx.open(card); }}>
        <strong>{card.title}</strong></button>
      <Deadline card={card} now={ctx.now} mode={ctx.mode} />
      <CardMenu items={menu} label={card.title} />
    </div>
    {extra && <div className="fb-extra-why"><b>{extraReason(extra) || "довыдача"}</b> <span className="muted">{extra.number}</span></div>}
    <Body card={card} ctx={ctx} />
    {extra && main && <div className="fb-xlink">Довыдача для {kbName(extra)} · <button type="button" className="link-button" onClick={(event) => { event.stopPropagation(); ctx.openRequest(main); }}>{kbName(main)} в «{COLUMNS.all.find((info) => info.id === columnOf("all", main, ctx.now)?.column)?.title ?? "цехе"}» ↗</button></div>}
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

function Column({ info, cards, ctx, filtered, folded, toggle }: {
  info: ColumnInfo; cards: BoardCard[]; ctx: Ctx; filtered: boolean; folded: Record<string, boolean>; toggle: (id: string) => void;
}) {
  const kbs = cards.reduce((sum, card) => sum + card.requests.length, 0);
  // Поиск или фильтр раскрывают свёрнутую по умолчанию «Не начата»: иначе найденное прячется за счётчиком.
  const fold = (id: string) => folded[`${info.id}:${id}`] ?? (id === "idle" && !filtered);
  const grouped = (): ReactNode => {
    if (ctx.mode === "all" && (info.id === "notStarted" || info.id === "toIssue")) {
      return START_GROUPS.map((group) => ({ group, list: cards.filter((card) => startGroup(card, ctx.now) === group.id) })).filter((item) => item.list.length)
        .map(({ group, list }) => <Group key={group.id} id={`${info.id}:${group.id}`} title={group.title} tone={group.id === "overdue" || group.id === "wait" ? "is-late" : undefined} cards={list} ctx={ctx}
          folded={fold(group.id)} toggle={toggle} />);
    }
    if (ctx.mode === "pick" && info.id === "notStarted") {
      return DEADLINE_GROUPS.map((group) => ({ group, list: cards.filter((card) => deadlineGroup(card.deadline, ctx.now) === group.id) })).filter((item) => item.list.length)
        .map(({ group, list }) => <Group key={group.id} id={`${info.id}:${group.id}`} title={group.title} tone={group.id === "overdue" ? "is-late" : undefined} cards={list} ctx={ctx}
          folded={fold(group.id)} toggle={toggle} />);
    }
    if (ctx.mode === "give" && info.id === "picking") {
      return GIVE_GROUPS.map((group) => ({ group, list: cards.filter((card) => card.bucket === group.id) })).filter((item) => item.list.length)
        .map(({ group, list }) => <Group key={group.id} id={`${info.id}:${group.id}`} title={group.title} cards={list} ctx={ctx} folded={fold(group.id)} toggle={toggle} />);
    }
    if (ctx.mode === "pick" && info.id === "picked") {
      const main = cards.filter((card) => card.bucket !== "handout");
      const out = cards.filter((card) => card.bucket === "handout");
      return <>
        {main.length > 0 && <Cards cards={main} ctx={ctx} />}
        {out.length > 0 && <Group id={`${info.id}:handout`} title="На выдаче" cards={out} ctx={ctx} folded={fold("handout")} toggle={toggle} />}
      </>;
    }
    return <Cards cards={cards} ctx={ctx} />;
  };
  return <section className={`board-column${info.context ? " is-context" : ""}`} data-column={info.id} aria-label={info.title}>
    <header className="board-column-head">
      <h2>{info.title}</h2>
      <span className="board-count">{cards.length}<span className="muted"> · {kbs} КБ</span></span>
    </header>
    <div className="fb-hint muted">{info.hint}</div>
    <div className="board-column-body">
      {cards.length ? grouped() : <div className="board-empty muted">{filtered ? "Ничего не найдено." : info.empty}</div>}
      {info.id === "closed" && <button type="button" className="board-journal link-button" onClick={ctx.archive}>Старше 30 дней — в архиве</button>}
    </div>
  </section>;
}

export function FulfillmentBoard({ mode, requests, loaded, busy, canEdit, canHandout, initialQuery, reload, ...actions }: BoardActions & {
  mode: BoardMode; requests: FulfillmentRequest[]; loaded: boolean; busy: boolean; canEdit: boolean; canHandout: boolean; initialQuery: string;
  /** Перечитать заявки после «Скан ГРН» и «Набрать найденное». */
  reload?: () => void | Promise<void>;
}) {
  const [query, setQuery] = useState(initialQuery);
  // Один активный чип (на одном экране — пять; в прежних двух — «Просрочено»).
  const [chip, setChip] = useState<ChipId | null>(null);
  const late = chip === "late";
  const [folded, setFolded] = useState<Record<string, boolean>>({});
  // «Сейчас» меняется со списком заявок: срок «сегодня» не залипает на открытой с вечера вкладке после обновления.
  const now = useMemo(() => new Date(), [requests]);
  const matched = useMemo(() => requests.filter((request) => requestMatches(request, query)), [requests, query]);
  const countOf = (id: ChipId) => Object.values(buildBoard(mode, matched.filter(chipTest(id, now)), now)).reduce((sum, cards) => sum + cards.length, 0);
  // Столько карточек, сколько покажет доска после клика по чипу.
  const counts = useMemo(() => Object.fromEntries(CHIPS.map((item) => [item.id, countOf(item.id)])) as Record<ChipId, number>, [matched, mode, now]);
  const board = useMemo(() => buildBoard(mode, chip ? matched.filter(chipTest(chip, now)) : matched, now), [mode, matched, chip, now]);
  const filtered = Boolean(query.trim() || chip);
  // Проекты карточек набора: «найдено на складе» читается одним запросом на все (склад — один раз) и только когда
  // меняется набор проектов или заявки/их версии — после загрузки или перезагрузки доски, не на каждый новый массив.
  const pickCards = useMemo(() => mode === "give" ? [] : (["notStarted", "picking", "waiting"] as ColumnId[]).flatMap((id) => board[id]), [board, mode]);
  const pickProjects = useMemo(() => [...new Set(pickCards.map((card) => card.project).filter(Boolean))].sort().slice(0, 200), [pickCards]);
  const stamp = useMemo(() => requestsStamp(pickCards.flatMap((card) => card.requests)), [pickCards]);
  const found = useBoardFound(pickProjects, mode !== "give" && loaded && canEdit, stamp);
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
  const ctx: Ctx = { ...actions, all: requests, mode, now, busy: busy || bindBusy, canEdit, canHandout, found, bindFound: (card) => void bindFound(card) };
  const toggle = (id: string) => setFolded((current) => ({ ...current, [id]: !(current[id] ?? id.endsWith(":idle")) }));
  const columns = COLUMNS[mode];

  return <div className="board fb" data-mode={mode}>
    <div className="board-tools">
      <input type="search" className="board-search" aria-label="Поиск по доске" placeholder="Проект, КБ, № заявки, артикул, ГРН" value={query} onChange={(event) => setQuery(event.target.value)} />
      {(mode === "all" ? CHIPS : CHIPS.slice(0, 1)).map((item) => <button key={item.id} type="button" className={`board-chip${chip === item.id ? " on" : ""}`} aria-pressed={chip === item.id}
        onClick={() => setChip(chip === item.id ? null : item.id)}>{item.label} <b>{counts[item.id]}</b></button>)}
      {filtered && <button type="button" className="link-button" onClick={() => { setQuery(""); setChip(null); }}>Сбросить</button>}
      {mode === "all" && (!canEdit || !canHandout) && <span className="fb-viewonly" role="note">{!canEdit && !canHandout ? "только просмотр" : !canEdit ? "набор — только просмотр" : "выдача и возврат — только просмотр"}</span>}
      {mode !== "give" && canEdit && <div className="fb-scan-bar">
        <ScanGrnField requests={requests} onChanged={async () => { setBindNote(""); setBindError(""); await reload?.(); }} compact />
      </div>}
    </div>
    {bindNote && <div className="fb-scan-res" role="status">{bindNote}</div>}
    {bindError && <div className="fb-scan-err" role="alert">{bindError}</div>}
    {!loaded ? <div className="empty">Загружаю…</div>
      : <div className="board-columns fb-columns" style={{ "--fb-cols": columns.length } as React.CSSProperties}>
        {columns.map((info) => <Column key={info.id} info={info} cards={board[info.id as ColumnId]} ctx={ctx} filtered={filtered} folded={folded} toggle={toggle} />)}
      </div>}
  </div>;
}
