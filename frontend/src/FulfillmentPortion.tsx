import { FulfillmentErrorText } from "./fulfillmentErrorText";
import { useEffect, useState, type ReactNode } from "react";
import { fulfillmentApi, type FulfillmentLine, type FulfillmentPortionPreview, type FulfillmentReleased, type FulfillmentRequest } from "./api";
import { parseDecimal } from "./decimalInput";
import { kbName, overReportOf, portionMax, purposeTitle } from "./fulfillmentBoardModel";
import { actionFailure, positionKey, positionNeeds } from "./fulfillmentShared";
import { formatDayMonth, plural } from "./format";
import { PageWindow, type PageWindowSize } from "./PageWindow";
import { ReceiverSelect, useReceiverChoice } from "./FulfillmentReceiver";
import "./fulfillmentBoard.css";

/* Окна доски «Выдача со списанием» для комплектов с количеством КБ (владелец 07.12.2026, макеты в
   docs/design/kitting-board-2026-12-07): «Выдать на N шт», «Закрыть остаток», подтверждение «сдано больше, чем выдано».
   Окно открывается на одной КБ; если на карточке их несколько, КБ переключаются вкладками. Количества считает и округляет
   сервер, экран только показывает. После успеха окно отдаёт сообщение странице (`done`), она обновляет список. */

export interface PortionWindowProps {
  /** КБ карточки, к которым относится действие; свежие версии берёт страница из списка. */
  requests: FulfillmentRequest[];
  close: () => void;
  /** Операция прошла: страница покажет сообщение и перечитает список. */
  done: (message: string) => void;
  /** Заявка изменилась (409): страница перечитывает список, окно остаётся с ошибкой. */
  stale: () => void;
}

const number = (value: string | number, digits = 3) => Number(value).toLocaleString("ru-RU", { maximumFractionDigits: digits });
const qty = (value: string | number, unit: string) => `${number(value)} ${unit}`;
const lotText = (grn: string | null, pkg: string | null, offBook: boolean) => offBook && !grn ? "есть, не заведено" : `${grn ?? "—"}${pkg ? ` · ${pkg}` : ""}`;

// ---- Вписанное количество ------------------------------------------------------------------------------------------------
/** Знаков после запятой, сколько принимает сервер (`NonnegativeQuantity`, fulfillment/api). */
const DECIMALS = 6;

/** Количество из текстового поля: пусто — 0; иначе число или причина отказа. Отказанное не превращается в другое число
 *  (`type=number` в браузере с английским интерфейсом читал «5,5» как 55). `whole` — штуки: без запятой и точки, чтобы
 *  «1,000» не стало одной штукой. */
export function typedQuantity(text: string, whole: boolean): { value: number; error: string } {
  const refused = (error: string) => ({ value: 0, error });
  if (!text.trim()) return { value: 0, error: "" };
  const value = parseDecimal(text);
  if (value === null) return refused(whole ? "Введите целое число, например 5" : "Введите число, например 5 или 5,5");
  if (value < 0) return refused("Не может быть меньше нуля");
  if (whole && /[.,]/.test(text)) return refused("Штуки — целым числом, без запятой");
  if (new RegExp(`[.,]\\d{${DECIMALS + 1}}`).test(text)) return refused(`Не больше ${DECIMALS} знаков после запятой`);
  return { value, error: "" };
}

/** Кнопка записи не держит фокус после нажатия: Enter из очереди сканера не повторит действие. */
export const unfocus = (event: { currentTarget: HTMLElement }) => event.currentTarget.blur();
/** Окна, где кнопки нажимают только рукой: скан не нажимает ничего (`PageWindow`). */
const SCAN_REFUSED = "Скан здесь не принимается — ничего не записано. Числа и фамилию вводите в поля.";

/** `dirty` — вписанное ещё не отправлено: Esc, «×» и «Отмена» (`data-window-close`) сначала спрашивают. */
export function Shell({ label, title, sub, meta, close, size, dirty = false, children }: { label: string; title: ReactNode; sub?: ReactNode; meta?: ReactNode; close: () => void; size: PageWindowSize; dirty?: boolean; children: ReactNode }) {
  // `replace` прячет окно, внутри которого открыто это (§3a: поверх окна — только подтверждение).
  return <PageWindow label={label} close={close} size={size} dirty={dirty} replace scanRefusal={SCAN_REFUSED}>
    <div className="panel fb-portion">
      <header className="page-head"><h2>{title}</h2>{meta}{sub && <span className="fb-portion-sub">{sub}</span>}
        <button type="button" className="fb-window-x" data-window-close="" aria-label="Закрыть" title="Закрыть (Esc)" onClick={close}>×</button></header>
      {children}
    </div>
  </PageWindow>;
}

/** Вкладки КБ в окне, если на карточке их несколько. */
export function KbTabs({ requests, active, pick, disabled }: { requests: FulfillmentRequest[]; active: string; pick: (id: string) => void; disabled?: boolean }) {
  if (requests.length < 2) return null;
  return <div className="seg-tabs fb-kb-tabs" role="tablist" aria-label="КБ">
    {requests.map((request) => <button key={request.id} type="button" role="tab" aria-selected={request.id === active} className={request.id === active ? "on" : undefined}
      disabled={disabled} onClick={() => pick(request.id)}>{kbName(request)}</button>)}
  </div>;
}

/** Выбранная КБ окна: по id, а если её не стало в списке — первая оставшаяся. */
export function useActive(requests: FulfillmentRequest[]) {
  const [id, setId] = useState(requests[0]?.id ?? "");
  const request = requests.find((item) => item.id === id) ?? requests[0];
  return { request, pick: setId };
}

/** «614К.1 · КБ1» — КБ в заголовке окна так же, как на карточке доски (обход 12.12: было «614К.1 / КБ1 · КБ1» и окна без КБ). */
export const kitTitle = (request: FulfillmentRequest) => purposeTitle(request);
/** Позиций среди строк: строки одной позиции (артикул + наименование + единица) считаются один раз. */
const positionCount = (lines: Array<Pick<FulfillmentLine, "article" | "name" | "unit">>) => new Set(lines.map(positionKey)).size;
const positions = (count: number) => `${count} ${plural(count, ["позиция", "позиции", "позиций"])}`;
/** «1 позиция, 2 партии»: позиции — главное число, партии — подробность, только когда их больше (одно число одного рода
 *  в окне и в итоге сервера, ревью #1444). */
const positionsWithLots = (count: number, lots: number) => `${positions(count)}${lots !== count ? `, ${lots} ${plural(lots, ["партия", "партии", "партий"])}` : ""}`;

/** «срок 08.12» и «КБ3 · 60 шт» в шапке окна: что за комплект и когда он нужен (закрытый остаток — исходная КБ). */
export function WinMeta({ request }: { request: FulfillmentRequest }) {
  return <>
    {request.deadline && <span className="fb-due" title="Срок заявки">срок {formatDayMonth(request.deadline)}</span>}
    {request.kb_quantity != null && <span className="fb-portion-sub">{kbName(request)} · <b>{request.remainder_closed?.kb_quantity ?? request.kb_quantity} шт</b></span>}
  </>;
}

/** Итог действия внутри окна: окно остаётся открытым, под шапкой — что произошло (всплывающая строка страницы дублирует). */
export function ResultBanner({ text }: { text: string }) {
  return <div className="success-banner fb-result" role="status">✓ {text}</div>;
}

// ---- «Выдать на N шт» ---------------------------------------------------------------------------------------------------

/** Что выдано этим нажатием: окно показывает только это, без формы (обход 26.12 — форма под итогом читалась как вторая выдача). */
interface Handed {
  id: string; version: number; title: string; message: string; receiver: string; left: number;
  lines: FulfillmentPortionPreview["lines"];
}

export function PortionIssueWindow({ requests, close, done, stale }: PortionWindowProps) {
  const { request, pick } = useActive(requests);
  const max = request ? portionMax(request) : 0;
  const [text, setText] = useState(String(max));
  const [preview, setPreview] = useState<FulfillmentPortionPreview | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [handed, setHanded] = useState<Handed | null>(null);
  // Фамилия, вписанная от руки, осталась после выдачи: это уже не «несохранённое».
  const [keptName, setKeptName] = useState("");
  const receiver = useReceiverChoice(request ? [request] : [], requests);
  const typed = typedQuantity(text, true);
  const pieces = typed.value;
  const valid = !typed.error && pieces >= 1 && pieces <= max;
  const id = request?.id ?? "";
  const version = request?.version ?? 0;
  // Итог — только своей КБ (или если её уже нет в списке): на вкладке другой КБ его не показываем.
  const result = handed && (handed.id === id || !requests.some((item) => item.id === handed.id)) ? handed : null;

  // Другая КБ — число заново; после перечитывания списка введённое число и ошибка сервера остаются.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { setText(String(max)); setError(""); }, [id]);
  useEffect(() => {
    setPreview(null);
    if (!id || !valid || result) return;
    let alive = true;
    fulfillmentApi.portionPreview(id, pieces)
      .then((answer) => { if (alive) { setPreview(answer); setError(""); } })
      .catch((reason) => { if (alive) setError(actionFailure(reason, "Не удалось посчитать, что спишется")); });
    return () => { alive = false; };
  }, [id, version, pieces, valid, Boolean(result)]);

  if (!request) return null;
  const lines = new Map<string, FulfillmentLine>(request.lines.map((line) => [line.id, line]));
  const total = request.kb_quantity ?? 0;
  // Норма — на позицию целиком (все её строки: выданные части и партии), как считает сервер, а не на одну строку.
  const need = positionNeeds(request.lines);
  const issued = request.pieces_issued ?? 0;
  const presets = [10, 20].filter((value) => value < max);

  async function issue() {
    if (!receiver.receiver || !preview) return;
    const sent = { id, version, pieces, title: kitTitle(request!), receiver: receiver.receiver.name, lines: preview.lines };
    const name = receiver.typed;
    setBusy(true);
    setError("");
    try {
      const answer = await fulfillmentApi.issuePortion(sent.id, sent.version, sent.pieces, receiver.receiver);
      const left = (answer.request?.kb_quantity ?? total) - (answer.request?.pieces_issued ?? issued + sent.pieces);
      setHanded({ ...sent, message: answer.message, left });
      setKeptName(name);
      done(answer.message);
    } catch (reason) {
      setError(actionFailure(reason, "Не удалось выдать"));
      stale();
    } finally {
      setBusy(false);
    }
  }

  // Пока список не перечитан после выдачи, «Выдать ещё» ждёт: со старой версией сервер ответил бы отказом.
  const reread = result !== null && version !== result.version;
  const again = result !== null && result.id === id && result.left > 0 && (!reread || max >= 1);
  function restart() {
    setText(String(max));
    setError("");
    setHanded(null);
  }

  return <Shell label={`Выдать на N шт · ${kbName(request)}`} size="l" close={close} dirty={!result && (text.trim() !== String(max) || receiver.typed.trim() !== keptName.trim())}
    title={result ? <>Выдано · {result.title}</> : <>{issued > 0 ? "Выдать ещё" : "Выдать в цех"} · {kitTitle(request)}</>} meta={result && result.id !== id ? undefined : <WinMeta request={request} />}>
    <KbTabs requests={requests} active={request.id} pick={pick} disabled={busy} />
    {result ? <>
      <ResultBanner text={result.message} />
      <div className="fb-portion-facts">
        <span>Получил: <b>{result.receiver}</b></span><span>Осталось выдать: <b>{result.left} шт</b></span>
      </div>
      <h3>Списано со склада</h3>
      <div className="table-wrap"><table className="grid wide fb-cards" aria-label="Списано со склада"><thead><tr>
        <th>Позиция</th><th className="num">Количество</th><th>Ед.</th><th>ГРН / партия</th></tr></thead>
      <tbody>
        {result.lines.map((item) => <tr key={item.line_id}>
          <td className="text">{item.name || item.article}{item.article && item.name ? <span className="muted"> · {item.article}</span> : null}</td>
          <td className="num" data-label="Количество"><b>{number(item.quantity)}</b></td><td data-label="Ед.">{item.unit}</td>
          <td data-label="ГРН / партия">{lotText(item.grn, item.package, item.off_book)}{item.off_book && <span className="muted"> · без списания</span>}</td>
        </tr>)}
      </tbody></table></div>
      <div className="fulfillment-actions">
        {again && <button type="button" className="secondary" disabled={!reread} onClick={restart}>Выдать ещё</button>}
        <button type="button" className="primary" onClick={close}>Готово</button>
      </div>
    </> : <>
      <div className="fb-portion-facts">
        {request.workshop_start?.planned_start && <span>Цех начинает <b>{formatDayMonth(request.workshop_start.planned_start)}</b></span>}
        <span>КБ: <b>{total} шт</b></span><span>Уже в цехе: <b>{issued} шт</b></span>
        <span>Набрано на: <b>{request.pieces_covered ?? 0} шт</b></span><span>Можно выдать: <b>{max} шт</b></span>
      </div>
      {error && <div className="error-banner" role="alert"><FulfillmentErrorText text={error} /></div>}
      <div className="fb-portion-pick">
        <label>Выдать сейчас
          <input type="text" inputMode="numeric" autoComplete="off" value={text} aria-invalid={!valid} aria-describedby={valid || max < 1 ? undefined : "fb-portion-error"} onChange={(event) => setText(event.target.value)} /></label>
        <span className="muted">шт</span>
        <div className="fb-presets" role="group" aria-label="Быстрый выбор">
          {presets.map((value) => <button key={value} type="button" className={`fb-preset${pieces === value ? " on" : ""}`} aria-pressed={pieces === value} onClick={() => setText(String(value))}>{value}</button>)}
          <button type="button" className={`fb-preset${pieces === max ? " on" : ""}`} aria-pressed={pieces === max} onClick={() => setText(String(max))}>все {max}</button>
        </div>
        <span className="fb-portion-left">{valid ? <>После выдачи в цехе <b>{issued + pieces}</b> из {total} шт, осталось выдать <b>{total - issued - pieces}</b></> : max < 1 ? "Выдавать нечего: всё набранное уже в цехе" : null}</span>
        {!valid && max >= 1 && <span id="fb-portion-error" className="fb-field-error" role="alert">{typed.error ? `${typed.error}. Нужно число от 1 до ${max}` : `${pieces > max ? `Набрано только на ${max} шт — введите` : "Введите"} число от 1 до ${max}`}</span>}
      </div>
      <ReceiverSelect choice={receiver} />
      <h3>Спишется со склада <span className="muted">— норма × изделия, по партиям</span></h3>
      <div className="table-wrap"><table className="grid wide fb-cards" aria-label="Спишется со склада"><thead><tr>
        <th>Позиция</th><th className="num">Норма на 1 шт</th><th className="num">К выдаче</th><th>Ед.</th><th>ГРН / партия</th></tr></thead>
      <tbody>
        {!valid && <tr><td colSpan={5} className="muted">Введите, на сколько штук выдать.</td></tr>}
        {valid && !preview && !error && <tr><td colSpan={5} className="muted">Считаю…</td></tr>}
        {preview?.lines.map((item) => {
          const source = lines.get(item.line_id);
          const norm = source && total ? (need.get(positionKey(source)) ?? 0) / total : null;
          return <tr key={item.line_id}>
            <td className="text">{item.name || item.article}{item.article && item.name ? <span className="muted"> · {item.article}</span> : null}</td>
            <td className="num" data-label="Норма на 1 шт">{norm === null ? "—" : number(norm)}</td>
            <td className="num" data-label="К выдаче"><b>{number(item.quantity)}</b></td><td data-label="Ед.">{item.unit}</td>
            <td data-label="ГРН / партия">{lotText(item.grn, item.package, item.off_book)}{item.off_book && <span className="muted"> · без списания</span>}</td>
          </tr>;
        })}
      </tbody></table></div>
      <div className="fulfillment-actions">
        <button type="button" className="secondary" data-window-close="" onClick={close}>Отмена</button>
        <button type="button" className="primary" disabled={busy || !valid || !preview || !receiver.receiver} onClick={(event) => { unfocus(event); void issue(); }}>Выдать на {valid ? pieces : "…"} шт</button>
      </div>
    </>}
  </Shell>;
}

// ---- «Закрыть остаток» --------------------------------------------------------------------------------------------------

export function CloseRemainderWindow({ requests, close, done, stale }: PortionWindowProps) {
  const { request, pick } = useActive(requests);
  const [result, setResult] = useState("");
  // Что сервер вернул на склад: итог после закрытия строится только из ответа (обход 12.12 — экран пересчитывал по
  // перечитанной заявке и писал «вернётся 0 поз.» рядом с «Снят резерв: 1»).
  const [released, setReleased] = useState<FulfillmentReleased[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  // Закрытие остатка меняет заказ: без причины не закрываем (обход склада 09.12) — она остаётся в заявке и журнале.
  const [reason, setReason] = useState("");
  if (!request) return null;
  const issued = request.pieces_issued ?? 0;
  // После закрытия сервер уменьшает КБ до выданного; исходная КБ — в `remainder_closed` («выдано 12 из 20»).
  const total = request.remainder_closed?.kb_quantity ?? request.kb_quantity ?? 0;
  const back = request.lines.filter((line) => line.lot && Number(line.reserved) > 0);
  // Без партии снимается то, что не выдано: ждущие строки и остаток «есть, не заведено» — по позициям, не по строкам.
  const waiting = positionCount(request.lines.filter((line) => !line.lot && Number(line.issued) < Number(line.requirement) && Number(line.reserved) === 0));

  async function run() {
    if (!reason.trim()) {
      setError("Укажите причину: почему остаток КБ больше не выдают");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const closed = await fulfillmentApi.closeRemainder(request!.id, request!.version, reason.trim());
      setReleased(closed.released ?? []);
      setResult(closed.message);
      done(closed.message);
    } catch (reason) {
      setError(actionFailure(reason, "Не удалось закрыть остаток"));
      stale();
    } finally {
      setBusy(false);
    }
  }

  return <Shell label={`Закрыть остаток · ${kbName(request)}`} size="l" close={close} dirty={!result && Boolean(reason.trim())}
    title={<>Закрыть остаток · {kitTitle(request)}</>}
    sub={<>Выдано <b>{issued}</b> из {total} шт</>} meta={<WinMeta request={request} />}>
    {result && <ResultBanner text={result} />}
    {!result && <p className="muted">Больше не выдаём: в заявке останется «выдано {issued} из {total} шт, остаток закрыт» с причиной. Невыданный резерв вернётся на склад, ожидание недостающего снимется.</p>}
    {!result && <KbTabs requests={requests} active={request.id} pick={pick} />}
    {error && <div className="error-banner" role="alert"><FulfillmentErrorText text={error} /></div>}
    {!result && <label className="fb-reason">Причина *
      <input name="remainder-reason" autoComplete="off" maxLength={500} value={reason} aria-invalid={error !== "" && !reason.trim()}
        placeholder="например: заказчик сократил партию" onChange={(event) => setReason(event.target.value)} />
    </label>}
    {result ? <>
      {released.length > 0 && <>
        <h3>Вернулось в свободный остаток: {positionsWithLots(positionCount(released.map((item) => ({ article: "", name: item.name, unit: item.unit }))), new Set(released.map((item) => item.lot_id)).size)}</h3>
        <div className="table-wrap"><table className="grid wide" aria-label="Вернулось на склад"><thead><tr>
          <th>Позиция</th><th className="num">Количество</th><th>Ед.</th><th>ГРН / партия</th></tr></thead>
        <tbody>
          {released.map((item) => <tr key={`${item.line_id}:${item.lot_id}`}>
            <td>{item.name}</td><td className="num"><b>{number(item.quantity)}</b></td><td>{item.unit}</td><td>{item.grn}</td>
          </tr>)}
        </tbody></table></div>
      </>}
    </> : <>
      <h3>Вернётся в свободный остаток: {positionsWithLots(positionCount(back), new Set(back.map((line) => line.lot!.id)).size)}</h3>
      <div className="table-wrap"><table className="grid wide" aria-label="Вернётся на склад"><thead><tr>
        <th>Позиция</th><th className="num">Количество</th><th>Ед.</th><th>ГРН / партия</th></tr></thead>
      <tbody>
        {back.length === 0 && <tr><td colSpan={4} className="muted">Резерва к возврату нет.</td></tr>}
        {back.map((line) => <tr key={line.id}>
          <td>{line.name || line.article}</td><td className="num"><b>{number(line.reserved)}</b></td><td>{line.unit}</td>
          <td>{lotText(line.lot!.grn, line.lot!.package, false)}</td>
        </tr>)}
      </tbody></table></div>
      {waiting > 0 && <p className="muted">Снимается потребность без партии: {positions(waiting)}</p>}
    </>}
    <div className="fulfillment-actions">
      {result ? <button type="button" className="primary" onClick={close}>Готово</button> : <>
        <button type="button" className="secondary" data-window-close="" onClick={close}>Отмена</button>
        <button type="button" className="primary" disabled={busy} onClick={() => void run()}>Больше не выдавать</button>
      </>}
    </div>
  </Shell>;
}

// ---- «Сдано больше, чем выдано» -----------------------------------------------------------------------------------------

export function OverReportWindow({ requests, close, done, stale }: PortionWindowProps) {
  const { request, pick } = useActive(requests);
  const [result, setResult] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  if (!request) return null;
  const pieces = overReportOf(request);
  const delivered = request.ready_pieces ?? 0;
  const issued = request.pieces_issued ?? 0;
  const waived = request.pieces_waived ?? 0;

  async function run() {
    setBusy(true);
    setError("");
    try {
      const confirmed = await fulfillmentApi.confirmOverReport(request!.id, request!.version, pieces);
      setResult(confirmed.message);
      done(confirmed.message);
    } catch (reason) {
      setError(actionFailure(reason, "Не удалось подтвердить"));
      stale();
    } finally {
      setBusy(false);
    }
  }

  return <Shell label={`Подтвердить сверх выданного · ${kbName(request)}`} size="m" close={close}
    title={<>Сдано больше, чем выдано · {kitTitle(request)}</>} meta={<WinMeta request={request} />}>
    <KbTabs requests={requests} active={request.id} pick={pick} />
    {result && <ResultBanner text={result} />}
    {error && <div className="error-banner" role="alert"><FulfillmentErrorText text={error} /></div>}
    <table className="grid fb-over-table" aria-label="Сдано и выдано"><tbody>
      <tr><th scope="row">Сдано цехом</th><td className="num">{delivered} шт</td></tr>
      <tr><th scope="row">Выдано со склада</th><td className="num">{issued} шт</td></tr>
      <tr><th scope="row">Уже подтверждено</th><td className="num">{waived} шт</td></tr>
      <tr className="fb-over-sum"><th scope="row">К подтверждению</th><td className="num"><b>{pieces} шт</b></td></tr>
    </tbody></table>
    <p className="muted">КБ уменьшится на {pieces} шт — станет {(request.kb_quantity ?? 0) - pieces}. Резерв, который больше не нужен, вернётся на склад; выданное и списанное остаётся.</p>
    <div className="fulfillment-actions">
      {result ? <button type="button" className="primary" onClick={close}>Готово</button> : <>
        <button type="button" className="secondary" data-window-close="" onClick={close}>Отмена</button>
        <button type="button" className="primary" disabled={busy || pieces < 1} onClick={() => void run()}>Подтвердить {pieces} шт</button>
      </>}
    </div>
  </Shell>;
}

export { positionKey, positionNeeds };
