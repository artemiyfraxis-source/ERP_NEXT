import { FulfillmentErrorText } from "./fulfillmentErrorText";
import { useEffect, useMemo, useState } from "react";
import { fulfillmentApi, type FulfillmentLine, type FulfillmentRequest } from "./api";
import { kbName } from "./fulfillmentBoardModel";
import { actionFailure, positionKey } from "./fulfillmentShared";
import { KbTabs, kitTitle, ResultBanner, Shell, useActive, WinMeta, type PortionWindowProps } from "./FulfillmentPortion";
import "./fulfillmentBoard.css";

/* «Комплект вернулся…» и «Разнести…» (владелец 08.12.2026, макет docs/design/kitting-one-2026-12-08/4-vozvrat.png): одна строка на
   позицию, поля пустые, «Израсходовано в цехе» считает экран, сверху — «Место возврата», перед «Провести» — итог. Запросы к серверу
   те же, что были: «вернулся» (место) и «разбор возврата» построчно; позиция из нескольких партий раскладывается по строкам. */

const PLACE_MAX = 16; // ячейка склада в разборе возврата — до 16 символов (api ReturnLinePayload)
const num = (value: string) => { const n = Number(String(value).replace(",", ".")); return Number.isFinite(n) && n > 0 ? n : 0; };
const round = (value: number) => Math.round(value * 1000) / 1000;
const show = (value: number) => String(round(value)).replace(".", ",");
const lotNames = (lines: FulfillmentLine[]) => [...new Set(lines.filter((line) => line.lot).map((line) => line.lot!.grn))];

interface Position { key: string; article: string; name: string; unit: string; issued: number; lines: FulfillmentLine[] }
interface Entry { good: string; defectReturned: string; defectMissing: string }
const EMPTY: Entry = { good: "", defectReturned: "", defectMissing: "" };

/** Впечатанное количество есть хоть в одной строке. */
const typed = (entries: Record<string, Entry>) => Object.values(entries).some((entry) => Boolean(entry.good.trim() || entry.defectReturned.trim() || entry.defectMissing.trim()));
/** Форма говорит окну, есть ли в ней вписанное; ушла — нет. */
function useReportDirty(dirty: boolean, onDirty?: (dirty: boolean) => void) {
  useEffect(() => { onDirty?.(dirty); }, [dirty]);  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => onDirty?.(false), []);  // eslint-disable-line react-hooks/exhaustive-deps
}

/** Позиции возврата: артикул + название + единица, выдано — сумма по строкам; без выданного возвращать нечего. */
function positionsOf(request: FulfillmentRequest): Position[] {
  const groups = new Map<string, Position>();
  for (const line of request.lines ?? []) {
    const key = positionKey(line);
    const item = groups.get(key) ?? { key, article: line.article, name: line.name, unit: line.unit, issued: 0, lines: [] };
    item.issued = round(item.issued + Number(line.issued));
    item.lines.push(line);
    groups.set(key, item);
  }
  const all = [...groups.values()];
  const issued = all.filter((item) => item.issued > 0);
  return issued.length ? issued : all;
}

/** Сумма по позиции раскладывается по её строкам: каждая берёт не больше своего выданного (годное, затем брак). */
function spread(position: Position, entry: Entry, place: string) {
  let good = num(entry.good), defectReturned = num(entry.defectReturned), defectMissing = num(entry.defectMissing);
  return position.lines.map((line) => {
    let room = Number(line.issued);
    const take = (want: number) => { const part = Math.min(want, room); room = round(room - part); return part; };
    const g = take(good); good = round(good - g);
    const dr = take(defectReturned); defectReturned = round(defectReturned - dr);
    const dm = take(defectMissing); defectMissing = round(defectMissing - dm);
    // Место строке — только когда годное кладём в партию без своей ячейки: «переместить» двигает всю партию, а не выданную часть.
    const home = String(line.lot?.storage_location ?? "").trim();
    return { line_id: line.id, returned_good: String(g), defective_returned: String(dr), defective_missing: String(dm), storage_location: g > 0 && line.lot && !home && place.trim() ? place.trim() : null };
  });
}

/** Форма разбора возврата одной КБ; `run` выполняет операцию (карточка — через mutate страницы, окно — со своим итогом). */
export function ReturnPanel({ request, busy, run, onCancel, onDirty }: {
  request: FulfillmentRequest; busy: boolean; run: (operation: () => Promise<{ message: string }>) => void; onCancel?: () => void; onDirty?: (dirty: boolean) => void;
}) {
  const positions = useMemo(() => positionsOf(request), [request]);
  const [place, setPlace] = useState(request.return_location ?? "");
  const [entries, setEntries] = useState<Record<string, Entry>>({});
  useReportDirty(typed(entries) || place.trim() !== (request.return_location ?? "").trim(), onDirty);
  const entryOf = (key: string) => entries[key] ?? EMPTY;
  const set = (key: string, field: keyof Entry, value: string) => setEntries((current) => ({ ...current, [key]: { ...entryOf(key), ...current[key], [field]: value } }));

  const rows = positions.map((position) => {
    const entry = entryOf(position.key);
    const good = num(entry.good), dr = num(entry.defectReturned), dm = num(entry.defectMissing);
    const used = round(good + dr + dm);
    return { position, good, dr, dm, over: used > position.issued + 0.0001, consumed: Math.max(0, round(position.issued - used)) };
  });
  const spent = rows.filter((row) => row.consumed > 0);
  const back = rows.filter((row) => row.good > 0);
  const defects = rows.filter((row) => row.dr + row.dm > 0);
  const over = rows.some((row) => row.over);
  const needPlace = request.status === "КБ Выдана" || back.length > 0;
  const placeTooLong = place.trim().length > PLACE_MAX;
  const nothingEntered = back.length === 0 && defects.length === 0;
  const ready = !over && !placeTooLong && (!needPlace || place.trim().length > 0);
  const phrase = (list: typeof rows, pick: (row: (typeof rows)[number]) => number) => list.map((row) => `${row.position.name || row.position.article} ${show(pick(row))} ${row.position.unit}`).join(" · ");

  const post = async () => {
    const lines = positions.flatMap((position) => spread(position, entryOf(position.key), place));
    let current = request;
    // Комплект ещё «КБ Выдана»: сначала «вернулся» с местом, затем разбор — те же два запроса, что и раньше.
    if (request.status === "КБ Выдана") current = (await fulfillmentApi.returned(request.id, request.version, place.trim())).request ?? request;
    await fulfillmentApi.completeReturn(current.id, current.version ?? request.version, lines);
    return { message: `Возврат проведён: ${kbName(request)} · списано в производство ${spent.length} поз., на склад ${back.length} поз.` };
  };

  return <div className="return-form fb-return">
    <label className="fb-return-place">Место возврата
      <input aria-label="Место возврата" value={place} maxLength={PLACE_MAX} placeholder="напр. Р-1" onChange={(event) => setPlace(event.target.value)} /></label>
    <span className="muted fb-return-note">где лежит вернувшийся комплект; годное вернётся в ячейку своей партии</span>
    <h3>Что вернулось <span className="muted">— заполните только то, что вернулось; остальное считается израсходованным</span></h3>
    <div className="table-wrap"><table className="grid wide fb-return-grid" aria-label="Что вернулось"><thead><tr>
      <th>Позиция</th><th className="num">Выдано</th><th className="num">Вернули годное</th><th className="num">Брак возвращён</th><th className="num">Брак не возвращён</th><th className="num">Израсходовано в цехе</th></tr></thead>
    <tbody>
      {rows.map(({ position, over: bad, consumed }) => {
        const entry = entryOf(position.key);
        const grn = lotNames(position.lines);
        const field = (label: string, key: keyof Entry) => <td className="num"><input aria-label={`${label} ${position.name}`} type="number" min="0" step="any" inputMode="decimal" aria-invalid={bad}
          value={entry[key]} placeholder="—" onChange={(event) => set(position.key, key, event.target.value)} /> {position.unit}</td>;
        return <tr key={position.key} className={bad ? "is-bad" : undefined}>
          <td className="text"><strong>{position.name || position.article}</strong>
            <small>{position.article ? `${position.article} · ` : ""}{grn.length > 1 ? `${grn.length} партии · ` : ""}{grn.join(", ") || "без партии"}</small></td>
          <td className="num">{show(position.issued)} {position.unit}</td>
          {field("Годное", "good")}{field("Брак возвращён", "defectReturned")}{field("Брак не возвращён", "defectMissing")}
          <td className="num"><b>{show(consumed)}</b> {position.unit}{bad && <small className="fb-return-err">больше выданного</small>}</td>
        </tr>;
      })}
    </tbody></table></div>
    <div className="fb-return-sum" role="group" aria-label="Проверьте перед проведением">
      <strong>Проверьте перед проведением</strong>
      <div>Списать в производство: <b>{spent.length} поз.</b>{spent.length > 0 && <span className="muted"> {phrase(spent, (row) => row.consumed)}</span>}</div>
      <div>Вернуть на склад: <b>{back.length} поз.</b>{back.length > 0 && <span className="muted"> {phrase(back, (row) => row.good)}</span>}</div>
      <div>Брак: <b>{defects.length}</b>{defects.length > 0 && <span className="muted"> поз.</span>}</div>
    </div>
    {needPlace && !place.trim() && <div className="warning-inline" role="status">Укажите место возврата.</div>}
    <div className="fulfillment-actions">
      {onCancel && <button type="button" className="secondary" data-window-close="" onClick={onCancel}>Отмена</button>}
      {request.status === "КБ Выдана" && <button type="button" className="secondary" disabled={busy || !place.trim() || placeTooLong}
        onClick={() => run(async () => { await fulfillmentApi.returned(request.id, request.version, place.trim()); return { message: `Возврат принят: ${kbName(request)} — разобрать можно позже в «Возвращено»` }; })}>Принять, разобрать позже</button>}
      <button type="button" className="primary" disabled={busy || !ready} onClick={() => run(post)}>{nothingEntered ? `Провести: всё израсходовано (${spent.length} поз.)` : `Провести: списать ${spent.length} поз., вернуть ${back.length}`}</button>
    </div>
  </div>;
}

/** Окно на одной КБ (вкладки КБ, если их несколько на карточке); итог остаётся в окне. */
export function ReturnWindow({ requests, close, done, stale }: PortionWindowProps) {
  const { request, pick } = useActive(requests);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState("");
  const [dirty, setDirty] = useState(false);
  if (!request) return null;
  const run = async (operation: () => Promise<{ message: string }>) => {
    setBusy(true); setError("");
    try { const done_ = await operation(); setResult(done_.message); done(done_.message); }
    catch (reason) { setError(actionFailure(reason, "Не удалось провести возврат")); stale(); }
    finally { setBusy(false); }
  };
  const title = request.status === "КБ Возвращена" ? "Разнести возврат" : "Комплект вернулся";
  return <Shell label={`${title} · ${kbName(request)}`} size="l" close={close} dirty={dirty} meta={<WinMeta request={request} />}
    title={<>{title} · {kitTitle(request)}</>}>
    <KbTabs requests={requests} active={request.id} pick={pick} />
    {error && <div className="error-banner" role="alert"><FulfillmentErrorText text={error} /></div>}
    {result ? <>
      <ResultBanner text={result} />
      <div className="fulfillment-actions"><button type="button" className="primary" onClick={close}>Готово</button></div>
    </> : <ReturnPanel key={`${request.id}:${request.version}`} request={request} busy={busy} run={(op) => void run(op)} onCancel={close} onDirty={setDirty} />}
  </Shell>;
}

// ---- «Вернуть на склад…» ---------------------------------------------------------------------------------------------------
/* Выдача уже списала материал: здесь только возврат лишнего на склад (владелец 08.12.2026). Суммы прибавляются к прежним
   возвратам строки; статус заявки не меняется. */

const amount = (value: string | number | null | undefined) => Number(value) || 0;
const returnedOf = (line: FulfillmentLine) => round(amount(line.returned_good) + amount(line.defective_returned) + amount(line.defective_missing));
const homeOf = (line: FulfillmentLine) => String(line.lot?.storage_location ?? "").trim();

interface StockPosition extends Position { already: number }

/** Позиции окна: выдано и «уже вернули» — суммы по строкам; без выданного возвращать нечего. */
function stockPositionsOf(request: FulfillmentRequest): StockPosition[] {
  return positionsOf(request).filter((item) => item.issued > 0)
    .map((item) => ({ ...item, already: round(item.lines.reduce((sum, line) => sum + returnedOf(line), 0)) }));
}

/** Сумма по позиции раскладывается по строкам: каждая берёт не больше своего остатка (выдано минус уже возвращённое). */
function spreadNow(position: StockPosition, entry: Entry, place: string) {
  let good = num(entry.good), defectReturned = num(entry.defectReturned), defectMissing = num(entry.defectMissing);
  return position.lines.map((line) => {
    let room = Math.max(0, round(Number(line.issued) - returnedOf(line)));
    const take = (want: number) => { const part = Math.min(want, room); room = round(room - part); return part; };
    const g = take(good); good = round(good - g);
    const dr = take(defectReturned); defectReturned = round(defectReturned - dr);
    const dm = take(defectMissing); defectMissing = round(defectMissing - dm);
    const homeless = g > 0 && Boolean(line.lot) && !homeOf(line); // без партии («есть, не заведено») места нет — сервер его не примет
    return { homeless, any: g + dr + dm > 0, payload: { line_id: line.id, returned_good: String(g), defective_returned: String(dr), defective_missing: String(dm), storage_location: homeless && place.trim() ? place.trim() : null } };
  });
}

/** Форма «Вернуть на склад» одной КБ: что возвращается сейчас, с учётом уже возвращённого. */
export function ReturnToStockPanel({ request, busy, run, onCancel, onDirty }: {
  request: FulfillmentRequest; busy: boolean; run: (operation: () => Promise<{ message: string }>) => void; onCancel?: () => void; onDirty?: (dirty: boolean) => void;
}) {
  const positions = useMemo(() => stockPositionsOf(request), [request]);
  const [place, setPlace] = useState("");
  const [entries, setEntries] = useState<Record<string, Entry>>({});
  useReportDirty(typed(entries) || place.trim() !== "", onDirty);
  const entryOf = (key: string) => entries[key] ?? EMPTY;
  const set = (key: string, field: keyof Entry, value: string) => setEntries((current) => ({ ...current, [key]: { ...entryOf(key), ...current[key], [field]: value } }));

  const rows = positions.map((position) => {
    const entry = entryOf(position.key);
    const good = num(entry.good), dr = num(entry.defectReturned), dm = num(entry.defectMissing);
    const room = Math.max(0, round(position.issued - position.already));
    const spreadLines = spreadNow(position, entry, place);
    return { position, good, dr, dm, room, over: round(good + dr + dm) > room + 0.0001, homeless: spreadLines.some((item) => item.homeless) };
  });
  const back = rows.filter((row) => row.good > 0);
  const defects = rows.filter((row) => row.dr + row.dm > 0);
  const over = rows.some((row) => row.over);
  const needPlace = rows.some((row) => row.homeless);
  const placeTooLong = place.trim().length > PLACE_MAX;
  const nothingEntered = back.length === 0 && defects.length === 0;
  const ready = !over && !nothingEntered && !placeTooLong && (!needPlace || place.trim().length > 0);
  const phrase = (list: typeof rows) => list.map((row) => `${row.position.name || row.position.article} ${show(row.good)} ${row.position.unit}`).join(" · ");

  const post = async () => {
    const lines = positions.flatMap((position) => spreadNow(position, entryOf(position.key), place)).filter((item) => item.any).map((item) => item.payload);
    await fulfillmentApi.returnToStock(request.id, request.version, lines);
    return { message: `Возвращено на склад: ${kbName(request)} · ${back.length} поз.${defects.length ? `, брак ${defects.length} поз.` : ""}` };
  };

  return <div className="return-form fb-return">
    <h3>Что возвращается на склад <span className="muted">— впишите только то, что возвращается сейчас</span></h3>
    <div className="table-wrap"><table className="grid wide fb-return-grid" aria-label="Что возвращается на склад"><thead><tr>
      <th>Позиция</th><th className="num">Выдано</th><th className="num">Уже вернули</th><th className="num">Вернуть годное</th><th className="num">Брак возвращён</th><th className="num">Брак не возвращён</th></tr></thead>
    <tbody>
      {rows.map(({ position, over: bad, room }) => {
        const entry = entryOf(position.key);
        const grn = lotNames(position.lines);
        const field = (label: string, key: keyof Entry) => <td className="num"><input aria-label={`${label} ${position.name}`} type="number" min="0" max={room} step="any" inputMode="decimal" aria-invalid={bad}
          disabled={room <= 0} value={entry[key]} placeholder="—" onChange={(event) => set(position.key, key, event.target.value)} /> {position.unit}</td>;
        return <tr key={position.key} className={bad ? "is-bad" : undefined}>
          <td className="text"><strong>{position.name || position.article}</strong>
            <small>{position.article ? `${position.article} · ` : ""}{grn.length > 1 ? `${grn.length} партии · ` : ""}{grn.join(", ") || "без партии"}</small></td>
          <td className="num">{show(position.issued)} {position.unit}</td>
          <td className="num">{show(position.already)} {position.unit}</td>
          {field("Вернуть годное", "good")}{field("Брак возвращён", "defectReturned")}{field("Брак не возвращён", "defectMissing")}
        </tr>;
      })}
    </tbody></table></div>
    {rows.some((row) => row.over) && <div className="warning-inline" role="alert">Больше, чем осталось вернуть: {rows.filter((row) => row.over).map((row) => `${row.position.name || row.position.article} — не больше ${show(row.room)} ${row.position.unit}`).join("; ")}.</div>}
    {needPlace && <label className="fb-return-place">Место на складе
      <input aria-label="Место на складе" value={place} maxLength={PLACE_MAX} placeholder="напр. Р-1" onChange={(event) => setPlace(event.target.value)} /></label>}
    <div className="fb-return-sum" role="group" aria-label="Проверьте перед возвратом">
      <strong>Проверьте перед возвратом</strong>
      <div>Вернуть на склад: <b>{back.length} поз.</b>{back.length > 0 && <span className="muted"> {phrase(back)}</span>}</div>
      <div>Брак: <b>{defects.length}</b>{defects.length > 0 && <span className="muted"> поз.</span>}</div>
    </div>
    {needPlace && !place.trim() && <div className="warning-inline" role="status">Укажите место на складе: у партии нет своей ячейки.</div>}
    <div className="fulfillment-actions">
      {onCancel && <button type="button" className="secondary" data-window-close="" onClick={onCancel}>Отмена</button>}
      <button type="button" className="primary" disabled={busy || !ready} onClick={() => run(post)}>Вернуть на склад</button>
    </div>
  </div>;
}

/** Окно «Вернуть на склад…» на одной КБ (вкладки КБ, если их несколько на карточке); итог остаётся в окне. */
export function ReturnToStockWindow({ requests, close, done, stale }: PortionWindowProps) {
  const { request, pick } = useActive(requests);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState("");
  const [dirty, setDirty] = useState(false);
  if (!request) return null;
  const run = async (operation: () => Promise<{ message: string }>) => {
    setBusy(true); setError("");
    try { const done_ = await operation(); setResult(done_.message); done(done_.message); }
    catch (reason) { setError(actionFailure(reason, "Не удалось вернуть на склад")); stale(); }
    finally { setBusy(false); }
  };
  return <Shell label={`Вернуть на склад · ${kbName(request)}`} size="l" close={close} dirty={dirty} meta={<WinMeta request={request} />}
    title={<>Вернуть на склад · {kitTitle(request)}</>}>
    <KbTabs requests={requests} active={request.id} pick={pick} />
    {error && <div className="error-banner" role="alert"><FulfillmentErrorText text={error} /></div>}
    {result ? <>
      <ResultBanner text={result} />
      <div className="fulfillment-actions"><button type="button" className="primary" onClick={close}>Готово</button></div>
    </> : <ReturnToStockPanel key={request.id} /* без версии: после 409/422 введённое остаётся, версия берётся из свежей заявки */ request={request} busy={busy} run={(op) => void run(op)} onCancel={close} onDirty={setDirty} />}
  </Shell>;
}
