import { useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError, fulfillmentApi, type FulfillmentLine, type FulfillmentPortionPreview, type FulfillmentReceiver, type FulfillmentRequest } from "./api";
import { FulfillmentErrorText } from "./fulfillmentErrorText";
import { ReceiverSelect, useReceiverChoice } from "./FulfillmentReceiver";
import { absentMark, isOffBook } from "./FulfillmentBulkLots";
import { coveredLine, issuable, kbOf, notIssuable, partlyIssuable, projectOf } from "./FulfillmentPage";
import { CLOSED_STATUSES, dueTone, kitTitle, portionMax, purposeTitle, stateWord, workshopStartOf } from "./fulfillmentBoardModel";
import { actionFailure, positionKey, positionNeeds, positionStats } from "./fulfillmentShared";
import { ResultBanner, SCAN_REFUSED, typedQuantity, unfocus } from "./FulfillmentPortion";
import { countLabel, formatDayMonth, formatNumber } from "./format";
import { PageWindow } from "./PageWindow";
import { shopNow } from "./serverTime";
import { StatusChip } from "./StatusChip";
import "./fulfillmentIssue.css";

/* «Выдать в цех» — одно окно на все выдачи (обход 26.12.2026, KIT-14; рендеры docs/design/issue-window-1227). Раньше их
   было четыре: «Выдать комплекты» (все КБ заказа), «Выдать в цех» (одна КБ), «Выдать на N шт» и «Выдать набранное» —
   с разными столбцами. Теперь: КБ с галочкой и «Выдать сейчас, шт», кто получил, одна таблица «Спишется со склада» по
   местам. Списывает сервер одним нажатием на все отмеченные КБ (`/hand-out`): либо все, либо ничего. */

/** Что можно выдать по КБ сейчас: `max` — штук по числу (0 — у КБ нет количества); `null` — нечего. */
interface Way { kind: "whole" | "portion" | "picked"; max: number }

export function wayOf(request: FulfillmentRequest): Way | null {
  const max = portionMax(request);
  if (issuable(request)) return { kind: "whole", max };
  if (max > 0) return { kind: "portion", max };
  return partlyIssuable(request) ? { kind: "picked", max: 0 } : null;
}

const closed = (request: FulfillmentRequest) => CLOSED_STATUSES.includes(request.status) || request.status === "Отменена";
/** КБ в окне: у заказа — все ещё не выданные его КБ, по номеру; у заявки без проекта — она одна. */
export function issueRows(all: FulfillmentRequest[], asked: string[]): FulfillmentRequest[] {
  const first = all.find((request) => asked.includes(request.id));
  const project = first && projectOf(first);
  return all.filter((request) => !closed(request) && (project ? projectOf(request) === project : asked.includes(request.id)))
    .sort((a, b) => kbOf(a).localeCompare(kbOf(b), "ru", { numeric: true }));
}

/** Отказ — словами сервера: он называет КБ, на которой всё остановилось. При 409 прямо сказано, что ничего не выдано;
 *  заявки перечитывает само окно — «обновите экран» лишнее, вышло ли — `reread`. */
function refusal(reason: unknown): string {
  if (!(reason instanceof ApiError) || reason.status !== 409) return actionFailure(reason, "Не удалось выдать");
  const words = reason.message.replace(" — обновите экран", "");
  return `${words}${/ничего не выдано/i.test(words) ? "" : `${/[.!]$/.test(words) ? "" : "."} Ничего не выдано.`}`;
}
const reread = (reason: unknown, fresh: boolean) => !fresh ? " Список не обновился — закройте окно и откройте снова."
  : reason instanceof ApiError && reason.status === 409 ? " Данные обновлены." : "";

interface Item { id: string; version: number; kind: Way["kind"]; pieces?: number }
const handOut = (requests: Item[], receivedBy: FulfillmentReceiver) =>
  api<{ requests: FulfillmentRequest[]; extras?: FulfillmentRequest[]; message: string }>("/api/issues/hand-out", {
    method: "POST", body: JSON.stringify({ requests, received_by: receivedBy }),
  });

/** Одна строка «Спишется со склада»: партия на своём месте, сколько уйдёт на все отмеченные КБ. */
interface Take { key: string; position: string; lot: string; place: string; name: string; article: string; grn: string; pack: string; quantity: number; unit: string; norm?: number }

const placeText = (place?: string | null, warehouse?: string | null) => [place || "без места", warehouse].filter(Boolean).join(" · ");

function takeOf(line: FulfillmentLine, quantity: number): Take {
  const lot = isOffBook(line) ? null : line.lot;
  const position = positionKey(line);
  return {
    key: `${lot?.id ?? "—"}|${position}`, position, lot: lot?.id ?? "", quantity, unit: line.unit,
    place: lot ? placeText(lot.storage_location, lot.warehouse) : "", name: line.name || line.article, article: line.article,
    grn: lot?.grn ?? "", pack: lot?.package ?? "",
  };
}

/** Что спишется по КБ. Целиком и «набранное» видно по строкам заявки, штуки делит и округляет сервер (`preview`). */
function takesOf(request: FulfillmentRequest, item: Item, preview?: FulfillmentPortionPreview): Take[] {
  if (item.kind === "portion") {
    const lines = new Map(request.lines.map((line) => [line.id, line]));
    // Норма — на позицию целиком (все её строки: выданные части и партии), как считает сервер, а не на одну строку.
    const need = positionNeeds(request.lines);
    const norm = (take: Take) => ({ ...take, norm: need.has(take.position) && request.kb_quantity ? need.get(take.position)! / request.kb_quantity : undefined });
    return (preview?.lines ?? []).map((part) => {
      // Партию и место называет сервер; склад и номер партии (одна партия — одна строка) — из строки заявки.
      const source = lines.get(part.line_id)?.lot;
      const lot = part.grn ? { id: part.grn, warehouse: "", ...(source?.grn === part.grn ? source : {}), grn: part.grn, package: part.package ?? "", storage_location: part.storage_location ?? "" } : null;
      return norm(takeOf({ article: part.article, name: part.name, unit: part.unit, off_book: part.off_book, lot } as unknown as FulfillmentLine, Number(part.quantity)));
    });
  }
  return request.lines.filter((line) => coveredLine(line)).map((line) => takeOf(line, Number(isOffBook(line) ? line.requirement : line.reserved)));
}

/** Строки всех КБ одной таблицей: партия — одной строкой, по местам, как идти по складу; без места и без партии — внизу. */
function byPlace(kits: Take[][]): Take[] {
  const rows = new Map<string, Take>();
  for (const take of kits.flat()) {
    const same = rows.get(take.key);
    rows.set(take.key, same ? { ...same, quantity: Math.round((same.quantity + take.quantity) * 1e6) / 1e6 } : take);
  }
  const rank = (take: Take) => (!take.lot ? 2 : take.place.startsWith("без места") ? 1 : 0);
  return [...rows.values()].sort((a, b) => rank(a) - rank(b) || a.place.localeCompare(b.place, "ru", { numeric: true })
    || a.name.localeCompare(b.name, "ru") || a.grn.localeCompare(b.grn, "ru", { numeric: true }) || a.pack.localeCompare(b.pack, "ru", { numeric: true }));
}

const POSITIONS = ["позиция", "позиции", "позиций"] as const;
/** «7 позиций, 6 партий · без списания: 1 позиция» — как считает итог сервера: у каждой КБ свои позиции, партии — раз на всё. */
function takenText(kits: Take[][]) {
  const count = (pick: (take: Take) => boolean) => kits.reduce((sum, takes) => sum + new Set(takes.filter(pick).map((take) => take.position)).size, 0);
  const positions = count((take) => Boolean(take.lot));
  const lots = new Set(kits.flat().filter((take) => take.lot).map((take) => take.lot)).size;
  const off = count((take) => !take.lot);
  return [`${countLabel(positions, POSITIONS)}${lots !== positions ? `, ${countLabel(lots, ["партия", "партии", "партий"])}` : ""}`,
    off ? `без списания: ${countLabel(off, POSITIONS)}` : ""].filter(Boolean).join(" · ");
}

/** `norm` — столбец «Норма на 1 шт»: одна КБ по штукам; у нескольких КБ нормы разные, а строка партии одна. */
function TakeTable({ rows, title, label, norm = false }: { rows: Take[]; title: string; label: string; norm?: boolean }) {
  const packs = rows.some((take) => take.pack);
  return <div className="table-wrap"><table className="grid wide fb-cards fb-issue-takes" aria-label={label}><thead><tr>
    <th>Место</th><th>Позиция</th><th>Артикул КД</th><th>ГРН</th>{packs && <th>Пакет</th>}{norm && <th className="num">Норма на 1 шт</th>}<th className="num">{title}</th><th>Ед.</th></tr></thead><tbody>
    {rows.map((take) => <tr key={take.key}>
      <td className="fb-loc" data-label="Место">{take.place || "—"}</td><td className="text">{take.name}</td>
      <td className="mono" data-label="Артикул КД">{take.article || "—"}</td>
      <td className={take.lot ? "mono" : "muted"} data-label="ГРН">{take.lot ? take.grn : "есть, не заведено"}</td>
      {packs && (take.pack ? <td data-label="Пакет">{take.pack}</td> : <td className="fb-none">—</td>)}
      {norm && <td className="num" data-label="Норма на 1 шт">{take.norm === undefined ? "—" : formatNumber(take.norm, { digits: 3 })}</td>}
      <td className="num" data-label={title}>{take.lot ? <b>{formatNumber(take.quantity, { digits: 6 })}</b> : <span className="muted">без списания</span>}<span className="fb-issue-unit"> {take.unit}</span></td>
      <td>{take.unit}</td>
    </tr>)}
  </tbody></table></div>;
}

/** Итог нажатия: окно остаётся, под шапкой — что произошло; формы под итогом нет (она читалась бы как вторая выдача). */
interface Handed { title: string; message: string; receiver: string; kits: Take[][]; answered: FulfillmentRequest[]; portions: string[] }

/** Отмечено сразу: одна КБ, на которой нажали, или готовые КБ карточки и заказа («Выдать в цех…», «Выдать: КБ1, КБ2»). Несколько КБ «на
 *  N шт» или «набранное» не отмечены: штуки и рассыпание на довыдачу человек решает по каждой (ревью #1724). */
function ticked(all: FulfillmentRequest[], asked: string[], byPieces: boolean): Set<string> {
  const whole = !byPieces && all.every((request) => !asked.includes(request.id) || wayOf(request)?.kind === "whole");
  return new Set(asked.length === 1 || whole ? asked : []);
}

export interface IssueWindowProps {
  /** Все заявки экрана; окно само берёт из них КБ заказа, свежие версии — тоже отсюда. */
  all: FulfillmentRequest[];
  /** На какие заявки нажали «Выдать…»: из них окно и узнаёт заказ; какие отмечены сразу — `ticked`. */
  asked: string[];
  /** Открыто кнопкой «Выдать на N шт…»: все штуки КБ тоже уходят записью «на N шт», как и раньше из этого окна. Из «Выдать
   *  в цех…» и «Выдать: КБ1…» полный набор — «КБ выдана». «Задание можно запускать» заводят обе записи: порция — та,
   *  с которой ушла последняя штука. */
  byPieces?: boolean;
  close: () => void;
  /** Выдано: страница перечитывает заявки; `text` — итог, если окно уже закрыли и показать его больше негде. */
  done: (text?: string) => void;
  /** Не выдано: страница перечитывает заявки и отвечает, вышло ли. */
  stale: () => Promise<boolean>;
  /** Причина отказа, если окно закрыли раньше и сказать её больше негде. */
  lost: (text: string) => void;
}

export function FulfillmentIssueWindow({ all, asked, byPieces = false, close, done, stale, lost }: IssueWindowProps) {
  const [ticks, setTicks] = useState(() => ticked(all, asked, byPieces));
  const [texts, setTexts] = useState<Record<string, string>>({});
  const [previews, setPreviews] = useState<Record<string, FulfillmentPortionPreview>>({});
  const [failed, setFailed] = useState<Record<string, string>>({});
  const [again, setAgain] = useState(0);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [handed, setHanded] = useState<Handed | null>(null);
  // С какой версией нажимали, а выдача не прошла: заявка с тех пор изменилась — отметка снята, пока человек не посмотрит.
  const [tried, setTried] = useState<Record<string, number>>({});
  // Фамилия, вписанная от руки, осталась после выдачи: это уже не «несохранённое».
  const [keptName, setKeptName] = useState("");
  const sending = useRef(false);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);

  // Ответ на выдачу новее списка, пока страница его не перечитала.
  const fresh = useMemo(() => all.map((request) => {
    const answer = handed?.answered.find((item) => item.id === request.id && item.version > request.version);
    return answer ? { ...request, ...answer } : request;
  }), [all, handed]);
  const rows = issueRows(fresh, asked);
  const moved = (request: FulfillmentRequest) => tried[request.id] !== undefined && tried[request.id] !== request.version;
  // У неотмеченной КБ поле пустое: число в нём читалось бы как «уйдёт и это».
  const field = (request: FulfillmentRequest, max: number, on: boolean) => {
    const text = texts[request.id] ?? (on ? String(max) : "");
    const typed = typedQuantity(text, true);
    const valid = !typed.error && typed.value >= 1 && typed.value <= max;
    return { text, pieces: typed.value, error: valid ? "" : typed.error ? `${typed.error}. Нужно число от 1 до ${max}`
      : `${typed.value > max ? `Набрано только на ${max} шт — введите` : "Введите"} число от 1 до ${max}` };
  };
  const kits = rows.map((request) => {
    const way = wayOf(request);
    const on = Boolean(way) && ticks.has(request.id) && !moved(request);
    const count = way && way.max > 0 ? field(request, way.max, on) : null;
    // Весь набранный комплект — «КБ выдана»; часть штук, добор после выданной части и окно «на N шт» — по штукам.
    const pieces = way && count && (way.kind === "portion" || byPieces || count.pieces !== way.max) ? count.pieces : undefined;
    const item: Item | null = way && { id: request.id, version: request.version, kind: pieces === undefined ? way.kind : "portion", ...(pieces === undefined ? {} : { pieces }) };
    return { request, way, count, item, on, name: projectOf(request) ? kbOf(request) : purposeTitle(request) };
  });
  const chosen = kits.filter((kit) => kit.on);
  const receiver = useReceiverChoice(chosen.map((kit) => kit.request), rows);

  const keyOf = (item: Item) => `${item.id}:${item.version}:${item.pieces}`;
  const wanted = chosen.filter((kit) => kit.item!.kind === "portion" && !kit.count!.error).map((kit) => kit.item!);
  // Ответ лежит под своим «КБ, версия, штук»: поздний ответ на прежнее число нового не заменит.
  useEffect(() => {
    if (handed) return;
    for (const item of wanted) {
      const key = keyOf(item);
      if (previews[key]) continue;
      fulfillmentApi.portionPreview(item.id, item.pieces!)
        .then((answer) => { if (alive.current) setPreviews((current) => ({ ...current, [key]: answer })); })
        .catch((reason) => { if (alive.current) setFailed((current) => ({ ...current, [key]: actionFailure(reason, "Не удалось посчитать, что спишется") })); });
    }
  }, [wanted.map(keyOf).join(), Boolean(handed), again]);  // eslint-disable-line react-hooks/exhaustive-deps

  const wrong = chosen.some((kit) => kit.count?.error);
  const ready = wanted.every((item) => previews[keyOf(item)]);
  const uncounted = [...new Set(wanted.filter((item) => !previews[keyOf(item)]).map((item) => failed[keyOf(item)]).filter(Boolean))].join(". ");
  const takes = chosen.map((kit) => takesOf(kit.request, kit.item!, previews[keyOf(kit.item!)]));
  const left = chosen.filter((kit) => kit.item!.kind === "picked").flatMap((kit) => kit.request.lines.filter((line) => !coveredLine(line)));

  const single = kits.length === 1 && !moved(kits[0].request);
  const head = rows[0] ?? fresh.find((request) => asked.includes(request.id));
  const project = head ? projectOf(head) : "";
  const title = head ? rows.length === 1 || !project ? kitTitle(head) : project : "";
  const deadline = rows.map((request) => request.deadline ?? "").filter(Boolean).sort()[0] ?? "";
  const start = workshopStartOf(rows);
  const can = kits.filter((kit) => kit.way).length;
  const shipped = project ? fresh.filter((request) => projectOf(request) === project && CLOSED_STATUSES.includes(request.status)).length : 0;
  const counted = rows.some((request) => request.kb_quantity != null);
  // Где лежит собранный комплект — только у отправленных на выдачу; не отправлен никто — столбца нет.
  const placed = rows.some((request) => request.handout_location);
  // После неудачи: КБ, которые за это время ушли в цех или изменились, — словами, а не только снятой галочкой.
  const changed = Object.keys(tried).map((id) => fresh.find((request) => request.id === id)).filter((request): request is FulfillmentRequest => Boolean(request && moved(request)));
  const typedName = receiver.typed.trim();

  function tick(id: string, on: boolean) {
    setTried(({ [id]: _seen, ...rest }) => rest);
    if (!on) setTexts(({ [id]: _typed, ...rest }) => rest);
    setTicks((current) => { const next = new Set(current); if (on) next.add(id); else next.delete(id); return next; });
  }
  function type(id: string, text: string) {
    setTexts((current) => ({ ...current, [id]: text }));
    if (!ticks.has(id) || tried[id] !== undefined) tick(id, true);
  }

  async function issue() {
    if (sending.current || !receiver.receiver || !chosen.length || wrong || !ready) return;
    sending.current = true;
    const items = chosen.map((kit) => kit.item!);
    const sent = { title, receiver: receiver.receiver.name, kits: takes, portions: items.filter((item) => item.kind === "portion").map((item) => item.id) };
    setBusy(true);
    setError("");
    try {
      const answer = await handOut(items, receiver.receiver);
      setHanded({ ...sent, message: answer.message, answered: answer.requests ?? [] });
      setKeptName(typedName);
      done(alive.current ? undefined : answer.message);
    } catch (reason) {
      const text = refusal(reason);
      // К прежним неудачам, а не вместо них: КБ, снятая после первого отказа, вторым не отмечается сама.
      setTried((current) => ({ ...current, ...Object.fromEntries(items.map((item) => [item.id, item.version])) }));
      setError(text);
      const said = `${text}${reread(reason, await stale())}`;
      if (alive.current) setError(said); else lost(said);
    } finally {
      sending.current = false;
      setBusy(false);
    }
  }
  /** «Выдать ещё»: отмечена КБ, выданная частью, — остаток; их несколько — ни одна; получатель прежний. */
  function restart() {
    const rest = handed!.portions.filter((id) => kits.some((kit) => kit.request.id === id && kit.way));
    setTicks(new Set(rest.length === 1 ? rest : []));
    setTexts({});
    setTried({});
    setError("");
    setHanded(null);
  }

  const shown = handed ? `Выдано · ${handed.title}` : `Выдать в цех · ${title}`;
  const what = (kit: (typeof kits)[number], short: boolean) => {
    const words = kit.item!.kind === "portion" ? `${kit.item!.pieces} шт` : kit.item!.kind === "picked" ? "набранное" : "";
    return short ? words || "комплект" : words ? `${kit.name} — ${words}` : kit.name;
  };
  const verb = !chosen.length || wrong ? "Выдать" : single ? `Выдать ${what(chosen[0], true)}`
    : `Выдать: ${chosen.length <= 3 ? chosen.map((kit) => what(kit, false)).join(", ") : `${chosen.length} КБ`}`;
  // Кнопка на четыре КБ и больше называет только их число — что именно уйдёт, строкой над ней.
  const total = chosen.length > 3 && !wrong ? chosen.map((kit) => `${kit.name} — ${what(kit, true) === "комплект" ? "весь комплект" : what(kit, true)}`).join(", ") : "";
  const blocked = !can ? "" : !chosen.length ? "Отметьте, что выдать" : wrong ? "Исправьте число штук" : !receiver.receiver ? "Укажите, кто получил" : "";

  return <PageWindow label={shown} size="l" close={close} replace scanRefusal={SCAN_REFUSED}
    dirty={!handed && (kits.some((kit) => kit.way && texts[kit.request.id] !== undefined && texts[kit.request.id].trim() !== String(kit.way.max)) || typedName !== keptName)}>
    <div className="panel fb-issue">
      <header className="fb-issue-head"><h2>{shown}</h2>
        {!handed && deadline && <span className={`fb-due ${dueTone(deadline, shopNow())}`} title="Срок заявки">срок {formatDayMonth(deadline)}</span>}
        {!handed && <span className="muted fb-issue-facts">{[start && `цех начинает ${formatDayMonth(start)}`, rows.length > 1 && `можно выдать: ${can} КБ из ${rows.length}`, shipped > 0 && `уже выдано: ${shipped} КБ`].filter(Boolean).join(" · ")}</span>}
        <button type="button" className="fb-window-x" data-window-close="" aria-label="Закрыть" title="Закрыть (Esc)" onClick={close}>×</button></header>
      <div className="fb-issue-body">
        {handed ? <>
          <ResultBanner text={handed.message} />
          <div className="fb-portion-facts"><span>Получил: <b>{handed.receiver}</b></span>
            <span>Осталось выдать: <b>{kits.map((kit) => `${kit.name} — ${kit.request.kb_quantity != null && kit.way ? `${kit.request.kb_quantity - (kit.request.pieces_issued ?? 0)} шт` : kit.way?.kind === "whole" ? "весь комплект" : notIssuable(kit.request)}`).join(", ") || "ничего"}</b></span></div>
          <h3>Списано со склада: {takenText(handed.kits)}</h3>
          <TakeTable rows={byPlace(handed.kits)} title="Списано" label="Списано со склада" />
        </> : <>
          {error && <div className="error-banner" role="alert"><FulfillmentErrorText text={error} /></div>}
          {changed.length > 0 && <div className="warning-inline" role="status">{changed.map((request) => closed(request) ? `${kitTitle(request)}: уже выдана.` : `${kitTitle(request)}: заявка изменилась — проверьте, сколько уже в цехе, и отметьте заново.`).join(" ")}</div>}
          {kits.length === 0 ? <p className="empty">Выдавать нечего: всё набранное уже в цехе.</p> : <div className="table-wrap"><table className="grid wide fb-cards fb-issue-kits" aria-label="Что выдать"><thead><tr>
            {!single && <th className="check" aria-label="Выдать" />}<th>КБ</th><th>Заявка</th><th>Состояние</th>{placed && <th>Лежит</th>}
            {counted && <><th className="num">КБ, шт</th><th className="num">Уже в цехе</th><th className="num">Набрано на</th></>}
            <th className="num">Выдать сейчас, шт</th><th className="num">Позиций</th></tr></thead><tbody>
            {kits.map(({ request, way, count, on, name }) => {
              const stats = positionStats(request.lines);
              const issued = request.pieces_issued ?? 0;
              const problem = on && count ? count.error : "";
              return <tr key={request.id} className={way ? undefined : "fb-issue-off"}>
                {!single && <td className="check"><label className="fb-issue-hit"><input type="checkbox" aria-label={`Выдать ${name}`} disabled={!way || busy} checked={on} onChange={(event) => tick(request.id, event.target.checked)} /></label></td>}
                <td className="text"><strong>{name}</strong></td>
                <td className="mono" data-label="Заявка">{request.number}</td>
                {/* Одно слово — один цвет: «К выдаче» у собранного, отправленного и выданного частично. */}
                <td className="fb-issue-state"><StatusChip status={stateWord(request) === "К выдаче" ? "Укомплектован" : request.status}>{stateWord(request)}</StatusChip></td>
                {placed && (request.handout_location ? <td data-label="Лежит">{request.handout_location}</td> : <td className="fb-none">—</td>)}
                {counted && (request.kb_quantity != null ? <><td className="num" data-label="КБ, шт">{request.kb_quantity}</td><td className="num" data-label="Уже в цехе">{issued}</td><td className="num" data-label="Набрано на">{request.pieces_covered ?? "—"}</td></>
                  : <><td className="num fb-none">—</td><td className="num fb-none">—</td><td className="num fb-none">—</td></>)}
                <td className="num fb-issue-now" data-label="Выдать сейчас, шт">{!way ? notIssuable(request) : !count ? way.kind === "picked" ? `набранное: ${positionStats(request.lines.filter(coveredLine)).total} поз.` : "весь комплект" : <>
                  <input type="text" inputMode="numeric" autoComplete="off" aria-label={`Выдать сейчас, шт: ${name}`} value={count.text} disabled={busy} aria-invalid={Boolean(problem)} aria-describedby={problem ? `issue-${request.id}` : undefined}
                    onChange={(event) => type(request.id, event.target.value)} />
                  {count.text.trim() === String(way.max) ? <span className="muted">из {way.max}</span>
                    : <button type="button" className="link-button" disabled={busy} aria-label={`${name}: все ${way.max} шт`} onClick={() => type(request.id, String(way.max))}>все {way.max}</button>}
                  {problem && <span id={`issue-${request.id}`} className="fb-field-error" role="alert">{problem}</span>}</>}</td>
                <td className="num" data-label="Позиций">{stats.total}</td>
              </tr>;
            })}
          </tbody></table></div>}
          {can > 0 && <>
            <ReceiverSelect choice={receiver} disabled={busy} />
            <h3>Спишется со склада{chosen.length > 0 && !wrong && ready ? `: ${takenText(takes)}` : ""}</h3>
            {!chosen.length ? <p className="muted">Отметьте КБ — здесь появится, что и откуда спишется.</p>
              : wrong ? <p className="muted">Исправьте число штук — здесь появится, что и откуда спишется.</p>
                : ready ? <TakeTable rows={byPlace(takes)} title="Спишется" label="Спишется со склада" norm={chosen.length === 1 && chosen[0].item!.kind === "portion"} />
                  : uncounted ? <div className="error-banner" role="alert"><FulfillmentErrorText text={uncounted} /> <button type="button" className="secondary small" onClick={() => { setFailed({}); setAgain(again + 1); }}>Повторить</button></div>
                    : <p className="muted">Считаю…</p>}
            {left.length > 0 && <><h3>Останется в новой довыдаче: {countLabel(new Set(left.map(positionKey)).size, POSITIONS)}</h3>
              <div className="table-wrap"><table className="grid wide fb-cards" aria-label="В довыдачу"><thead><tr><th>Позиция</th><th>Артикул КД</th><th>Чего ждёт</th><th className="num">Осталось</th><th>Ед.</th></tr></thead><tbody>
                {left.map((line) => <tr key={line.id}><td className="text">{line.name || line.article}</td><td className="mono" data-label="Артикул КД">{line.article || "—"}</td>
                  <td data-label="Чего ждёт">{absentMark(line) ? "нет на складе" : line.lot && Number(line.reserved) > 0 ? `часть на ${line.lot.grn}: ${formatNumber(line.reserved)} ${line.unit}` : "ждёт ГРН"}</td>
                  <td className="num" data-label="Осталось"><b>{formatNumber(line.requirement, { digits: 6 })}</b><span className="fb-issue-unit"> {line.unit}</span></td><td>{line.unit}</td></tr>)}
              </tbody></table></div></>}
          </>}
        </>}
      </div>
      <footer className="fb-issue-foot">
        {handed ? <>
          {can > 0 && <button type="button" className="secondary" onClick={restart}>Выдать ещё</button>}
          <button type="button" className="primary" onClick={close}>Готово</button>
        </> : <>
          {total && <p className="fb-issue-total">Всего: <b>{total}</b></p>}
          <span className="muted">{blocked || (can > 0 ? "Отменить можно только возвратом на склад" : "")}</span>
          <button type="button" className="secondary" data-window-close="" onClick={close}>{can ? "Отмена" : "Закрыть"}</button>
          {can > 0 && <button type="button" className="primary" disabled={busy || Boolean(blocked) || !ready} onClick={(event) => { unfocus(event); void issue(); }}>{verb}</button>}
        </>}
      </footer>
    </div>
  </PageWindow>;
}
