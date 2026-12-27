import { useEffect, useRef, useState, type ReactNode, type RefObject } from "react";
import { failureText, type ItemCorrectionNote } from "./api";
import { parseDecimal } from "./decimalInput";
import "./deliveryFields.css";
import { useLeaveAsk, useUnsavedGuard } from "./EditSection";
import { shipmentStageLabel } from "./dispatchStage";
import { formatDay, formatMoment, formatNumber, formatQty } from "./format";
import { num } from "./intakeStages";
import "./itemCorrection.css";
import {
  isStale, itemCorrectionApi, type CorrectionPlace, type CorrectionResult, type CorrectionWindowData, type PlaceShare,
} from "./itemCorrectionApi";
import { PageWindow } from "./PageWindow";
import { checkQuantity, isQuantityError } from "./shipQuantity";

/* «Исправить позицию…» (0272; владелец 22.12.2026: «мы случайно отгрузили КБ7 вместо КБ5»). Штуки одного акта приёмки
   переходят на другую КБ проекта вместе со складом, строками отправок и коробами. Что изменится, считает сервер — та же
   команда с откатом (`/preview`), — окно только показывает; запись сверяет отпечаток увиденного. Отмена — отсюда же. */

const SCOPE = "item-correction";
const REASON_LIMIT = 1000;
const comma = (value: string | number) => String(value).replace(".", ",");
const keyOf = (place: Pick<PlaceShare, "shipment_id" | "place">) => `${place.shipment_id ?? ""}:${place.place ?? ""}`;
const placeName = (place: CorrectionPlace) => !place.shipment_id ? "На складе" : place.place ? `Короб ${place.place}` : "Без раскладки по коробам";
/** Набранное у места: пусто — ноль; не число — null. */
const typed = (text: string | undefined) => (text ?? "").trim() ? parseDecimal(text) : 0;
const natural = new Intl.Collator("ru", { numeric: true });

function Head({ title, busy, close }: { title: string; busy: boolean; close: () => void }) {
  return <header className="page-head"><h2>{title}</h2>
    <button type="button" className="win-x" aria-label="Закрыть окно" title="Закрыть (Esc)" disabled={busy} onClick={close}>×</button></header>;
}

/** «60 → 2»; число не меняется — одно число. */
function Delta({ before, after }: { before: string; after: string }) {
  if (num(before) === num(after)) return <>{formatNumber(after)}</>;
  return <><span className="item-fix-was">{formatNumber(before)} →</span> <span className="item-fix-now">{formatNumber(after)}</span></>;
}

/** Обе КБ: принято, упаковано, отгружено, сколько разрешено упаковать и что с актом приёмки — было → станет. У отмены
 *  прежний акт берёт штуки обратно, а акт исправления остаётся в журнале пустым. */
function GoodsTable({ result }: { result: CorrectionResult }) {
  const limits = new Map((result.limits ?? []).map((limit) => [limit.item_index, limit]));
  const acts = [result.source_act, { grn: result.target_act.grn, before: result.undo ? result.target_act.quantity : "0", after: result.undo ? "0" : result.target_act.quantity }];
  return <div className="board-table-wrap"><table className="board-table">
    <thead><tr><th>КБ</th><th>Наименование</th><th className="num">Заказано</th><th className="num">Принято</th><th className="num">Упаковано</th>
      <th className="num">Отгружено</th>{limits.size > 0 && <th className="num">Разрешено упаковать</th>}<th>Акт приёмки</th><th className="num">В акте</th></tr></thead>
    <tbody>{[result.source, result.target].map((good, index) => {
      const limit = limits.get(good.item_index); const act = acts[index];
      return <tr key={good.good_id}>
        <td className="bt-kb">{good.item_index}</td><td className="bt-name item-fix-text">{good.name}</td>
        <td className="num" data-label="Заказано">{formatNumber(good.ordered)}</td>
        <td className="num" data-label="Принято"><Delta before={good.before.accepted} after={good.after.accepted} /></td>
        <td className="num" data-label="Упаковано"><Delta before={good.before.packed} after={good.after.packed} /></td>
        <td className="num" data-label="Отгружено"><Delta before={good.before.sent} after={good.after.sent} /></td>
        {limits.size > 0 && <td className="num" data-label="Разрешено">{limit ? <Delta before={limit.before} after={limit.after} /> : <span className="muted">—</span>}</td>}
        <td data-label="Акт приёмки">{act.grn ?? "новый"}</td>
        <td className="num" data-label="В акте"><Delta before={act.before} after={act.after} /></td>
      </tr>;
    })}</tbody>
  </table></div>;
}

/** «КБ7 60 → 2, КБ5 2 → 60» — строки двух КБ в этой отправке; заказано и набрано меняются по-разному — называем оба. */
function lineChanges(result: CorrectionResult, shipmentId: string): string {
  const step = (before: string | undefined, after: string | undefined) => `${formatNumber(before ?? "0")} → ${formatNumber(after ?? "0")}`;
  const change = result.shipments.find((item) => item.id === shipmentId);
  return (change?.lines ?? []).map(({ item_index, before, after }) => {
    const requested = step(before?.requested, after?.requested), picked = step(before?.picked, after?.picked);
    return requested === picked ? `${item_index} ${picked}` : `${item_index} заказано ${requested}, набрано ${picked}`;
  }).join("; ");
}

/** Что окажется на месте после исправления — из проверки сервера: он знает и штуки верной КБ, которые там уже лежат. */
const placeAfter = (place: CorrectionPlace, result: CorrectionResult): string =>
  (result.places.find((item) => keyOf(item) === keyOf(place))?.after ?? []).map((item) => `${item.item_index} — ${formatNumber(item.quantity)}`).join(", ");
/** Больше на этом месте не исправить: сколько там штук КБ и сколько из них — этого акта. */
const mostAt = (place: CorrectionPlace) => Math.min(num(place.quantity), num(place.of_act ?? place.quantity));

/** Где исправить: сервер предлагает места (склад, открытые отправки, уехавшие; короба с последнего), руководитель меняет
 *  число у места. */
function PlacesTable({ data, result, amounts, errors, busy, edit, stageOf }: {
  data: CorrectionWindowData; result: CorrectionResult; amounts: Record<string, string>; errors: Record<string, string>; busy: boolean;
  edit: (key: string, text: string) => void; stageOf?: (shipmentId: string) => string | undefined;
}) {
  const from = data.source.item_index;
  return <div className="board-table-wrap"><table className="board-table">
    <thead><tr><th>Где</th><th className="num">{from} там, шт</th><th className="num">Исправить, шт</th><th>Станет</th></tr></thead>
    <tbody>{data.places.map((place, index) => {
      const key = keyOf(place); const error = errors[key]; const id = `item-fix-place-${index}`;
      const after = (typed(amounts[key]) ?? 0) > 0 ? placeAfter(place, result) : "";
      const lines = place.shipment_id ? lineChanges(result, place.shipment_id) : "";
      const first = Boolean(place.shipment_id) && place.shipment_id !== data.places[index - 1]?.shipment_id;
      return [
        first && <tr key={`group:${place.shipment_id}`} className="item-fix-group"><td className="item-fix-text" colSpan={4}>{place.title} · {stageOf?.(place.shipment_id!) ?? shipmentStageLabel({ status: place.status, lines: [{ picked: place.quantity }] })}
          {lines && <span className="muted"> · в отправке: {lines}</span>}</td></tr>,
        <tr key={key} className="item-fix-place">
          <td className="bt-kb">{placeName(place)}</td>
          <td className="num" data-label={`${from} там, шт`}>{formatNumber(place.quantity)}</td>
          <td className="num" data-label="Исправить, шт"><input type="text" inputMode="decimal" autoComplete="off" disabled={busy}
            aria-label={`Исправить, шт: ${place.shipment_id ? `${place.title}, ` : ""}${placeName(place).toLocaleLowerCase("ru")}`}
            aria-invalid={error ? true : undefined} aria-describedby={error ? id : undefined}
            value={amounts[key] ?? "0"} onChange={(event) => edit(key, event.target.value)} />
            {error && <small className="field-error" id={id} role="alert">{error}</small>}</td>
          <td className="item-fix-text" data-label="Станет">{after || <span className="muted">без изменений</span>}</td>
        </tr>,
      ];
    })}</tbody>
  </table></div>;
}

/** Предупреждения сервера и расхождения, которые были до команды: сразу под числами — их читают до кнопки. */
function Notes({ result }: { result: CorrectionResult }) {
  const standing = result.standing ?? [];
  if (!result.warnings.length && !standing.length) return null;
  return <ul className="item-fix-notes">{result.warnings.map((text) => <li key={text}>{text}</li>)}
    {standing.length > 0 && <li>Учёт расходился и до исправления, оно этого не меняет: {standing.join("; ")}</li>}</ul>;
}

function ReasonField({ label, placeholder, value, invalid, disabled, error, change, inputRef }: {
  label: string; placeholder: string; value: string; invalid: boolean; disabled: boolean; error: string;
  change: (value: string) => void; inputRef: RefObject<HTMLInputElement | null>;
}) {
  return <label className="item-fix-reason">{label}<input ref={inputRef} aria-label={label} maxLength={REASON_LIMIT} autoComplete="off" disabled={disabled}
    placeholder={placeholder} aria-invalid={invalid ? true : undefined} aria-describedby={invalid ? "item-fix-reason-error" : undefined}
    value={value} onChange={(event) => change(event.target.value)} />
    {invalid && <small className="field-error" id="item-fix-reason-error" role="alert">{error}</small>}</label>;
}

/** Акт приёмки на выбор: `item` — чьи в нём штуки («КБ7», в объединённой отправке — с проектом). */
export interface FixAct { grn: string; quantity: string; unit: string; item: string }

/** Окно исправления: что исправляют (если актов несколько), верная КБ, сколько, причина — и всё, что изменится. */
export function ItemCorrectionWindow({ title, acts, shipmentId, close, onDone, stageOf }: {
  /** «PL900К.2-1» или «900К.2 КБ7» — откуда открыли. */
  title: string;
  /** Из «⋯» отправки — акты всех её строк, из строки — только её. */
  acts: FixAct[];
  /** Открыли из этой отправки: подставляются и предлагаются её штуки акта, а не весь акт со складом. */
  shipmentId?: string;
  close: () => void;
  /** Исправление записано: окно закрывает и список обновляет тот, кто открыл. */
  onDone: (message: string) => void;
  /** Слово этапа отправки, как его говорит экран: ответ сервера знает статус записи, а не то, всего ли ей хватает. */
  stageOf?: (shipmentId: string) => string | undefined;
}) {
  const [grn, setGrn] = useState(acts.length === 1 ? acts[0].grn : "");
  // Открыли из «⋯» отправки: позицию выбирают вместе с актом, КБ в списке — первой (по ней ищут с клавиатуры).
  const several = new Set(acts.map((act) => act.item)).size > 1;
  const [data, setData] = useState<CorrectionWindowData | null>(null);
  const [to, setTo] = useState("");
  const [quantity, setQuantity] = useState("");
  // Числа у мест, набранные руками; null — места предлагает сервер.
  const [places, setPlaces] = useState<Record<string, string> | null>(null);
  const [reason, setReason] = useState("");
  const [askReason, setAskReason] = useState(false);
  // Дата приёмки у каждого акта на выбор: приёмку помнят по дню, а не по номеру. Не пришла — в списке номер и штуки.
  const [days, setDays] = useState<Record<string, string>>({});
  const [seen, setSeen] = useState<{ body: string; result: CorrectionResult } | null>(null);
  const [refusal, setRefusal] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  // Растёт, когда данные окна устарели: перечитать акт и проверить заново.
  const [round, setRound] = useState(0);
  // Ключ повтора — на тело: повтор после обрыва связи — тот же запрос, правка в окне — уже другой.
  const sent = useRef({ text: "", key: "" });
  const sending = useRef(false);
  const reasonInput = useRef<HTMLInputElement>(null);

  useUnsavedGuard(Boolean(to || reason.trim()) && !busy, "Исправить позицию", SCOPE);
  const [leave, leaveWindow] = useLeaveAsk();
  const finish = () => { if (!sending.current) leave(close, SCOPE); };

  useEffect(() => {
    let live = true;
    // День нужен, только чтобы различить приёмки одной КБ: у остальных запросов нет.
    for (const act of acts.filter((act) => acts.filter((other) => other.item === act.item).length > 1)) itemCorrectionApi.window(act.grn).then(
      (next) => { if (live && next.act?.received_at) setDays((current) => ({ ...current, [act.grn]: formatDay(next.act.received_at) })); }, () => undefined);
    return () => { live = false; };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!grn) return;
    let live = true;
    itemCorrectionApi.window(grn).then((next) => {
      if (!live) return;
      setData(next);
      const here = shipmentId ? num(acts.find((act) => act.grn === grn)?.quantity) : Infinity;
      setQuantity((current) => current || comma(Math.min(num(next.act.available ?? next.act.quantity), here)));
      // Верную КБ выбирают явно, даже единственную: команда двигает остатки.
      setTo((current) => next.targets.some((good) => good.good_id === current) ? current : "");
    }, (failure) => { if (live) setError(failureText(failure, "Не удалось загрузить акт приёмки")); });
    return () => { live = false; };
  }, [grn, round]); // eslint-disable-line react-hooks/exhaustive-deps

  const from = data?.source.item_index ?? "";
  const measure = data?.source.unit || (acts.find((act) => act.grn === grn) ?? acts[0])?.unit || "шт";
  const actLabel = several ? "Позиция и акт приёмки" : "Акт приёмки";
  const target = data?.targets.find((good) => good.good_id === to);
  const amount = checkQuantity(quantity, { unit: measure, max: data ? num(data.act.available ?? data.act.quantity) : null });
  const proposed = Object.fromEntries((seen?.result.places ?? []).map((place) => [keyOf(place), comma(place.quantity)]));
  const amounts = places ?? proposed;
  const errors: Record<string, string> = {};
  if (places) for (const place of data?.places ?? []) {
    const text = places[keyOf(place)];
    const checked = text?.trim() ? checkQuantity(text, { unit: measure, max: mostAt(place), allowZero: true }) : null;
    if (checked && isQuantityError(checked)) errors[keyOf(place)] = checked.error;
  }
  const body = !data || data.blocked || !to || isQuantityError(amount) || Object.keys(errors).length > 0 ? "" : JSON.stringify({
    grn, to_good_id: to, quantity: amount.text,
    ...(places ? { places: data.places.filter((place) => (typed(places[keyOf(place)]) ?? 0) > 0)
      .map((place) => ({ shipment_id: place.shipment_id, place: place.place, quantity: String(typed(places[keyOf(place)])) })) } : shipmentId ? { shipment_id: shipmentId } : {}),
  });

  useEffect(() => {
    setRefusal("");
    if (!body) return;
    let live = true;
    const timer = window.setTimeout(() => {
      itemCorrectionApi.preview(JSON.parse(body)).then(
        (result) => { if (live) setSeen({ body, result }); },
        (failure) => { if (live) { setSeen(null); setRefusal(failureText(failure, "Не удалось проверить исправление")); } });
    }, 250);
    return () => { live = false; window.clearTimeout(timer); };
  }, [body, round]);

  const fresh = Boolean(body) && seen?.body === body;
  const ready = fresh && !refusal && !busy;

  function chooseAct(next: string) {
    setGrn(next); setData(null); setTo(""); setQuantity(""); setPlaces(null); setSeen(null); setRefusal(""); setError("");
  }
  function editPlace(key: string, text: string) {
    const next = { ...amounts, [key]: text };
    setPlaces(next);
    const numbers = (data?.places ?? []).map((place) => typed(next[keyOf(place)]));
    if (numbers.every((value) => value !== null)) setQuantity(comma(Math.round(numbers.reduce<number>((sum, value) => sum + (value ?? 0), 0) * 1e6) / 1e6));
  }

  async function submit() {
    if (!ready || !seen || !target || sending.current) return;
    if (!reason.trim()) { setAskReason(true); reasonInput.current?.focus(); return; }
    // «Станет» и отправка, из которой открыли, — только для проверки: записываются сами места.
    const { shipment_id: _opened, ...chosen } = JSON.parse(body);
    const request = { ...chosen, places: seen.result.places.map(({ shipment_id, place, quantity: at }) => ({ shipment_id, place, quantity: at })), reason: reason.trim() };
    const text = JSON.stringify(request);
    if (sent.current.text !== text) sent.current = { text, key: crypto.randomUUID() };
    sending.current = true;
    setBusy(true); setError("");
    try {
      const result = await itemCorrectionApi.correct({ ...request, token: seen.result.token }, sent.current.key);
      onDone(result.undone ? `Это исправление уже было записано и отменено: ${from} → ${target.item_index}`
        : `Исправлено: ${from} → ${target.item_index}, ${formatQty(result.quantity, measure)}. Новый ГРН ${target.item_index} — ${result.target_act.grn}`);
    } catch (failure) {
      setError(failureText(failure, "Исправление не записано"));
      if (isStale(failure)) { setSeen(null); setRound((value) => value + 1); }
    } finally { sending.current = false; setBusy(false); }
  }

  const waiting = !grn ? (several ? "Выберите позицию, в которой ошибка" : "Выберите акт приёмки, в котором ошибка") : !data ? (error ? "" : "Загрузка…")
    : !to ? "Выберите верную КБ — покажем, что изменится" : body && !refusal && !seen ? "Считаем, что изменится…" : "";
  const amountError = data && !data.blocked && isQuantityError(amount) ? amount.error : "";
  const goal = target?.item_index ?? "Верная КБ";
  const pieces = isQuantityError(amount) ? "" : ` ${formatQty(amount.value, measure)}`;
  return <PageWindow label={`Исправить позицию ${title}`} close={finish} size="table" replace initialFocus="select">
    <section className="panel board-window item-fix">
      <Head title={`Исправить позицию · ${title}`} busy={busy} close={finish} />
      {leaveWindow}
      {error && <div className="error-banner" role="alert">{error}</div>}
      {data && <dl className="item-fix-facts">
        {acts.length === 1 && <div><dt>Акт приёмки</dt><dd>{data.act.grn}</dd></div>}
        <div><dt>Принято как</dt><dd>{from} · {data.source.name}</dd></div>
        <div><dt>Осталось по акту</dt><dd>{formatQty(data.act.quantity, measure)}</dd></div>
        <div><dt>Дата приёмки</dt><dd>{formatDay(data.act.received_at)}</dd></div>
        <div><dt>Принял</dt><dd>{data.act.actor || "—"}</dd></div>
      </dl>}
      {data?.blocked && <div className="warning-inline" role="alert">{data.blocked}</div>}
      {data?.available_note && <div className="warning-inline" role="status">{data.available_note}</div>}
      {(acts.length > 1 || (data && !data.blocked)) && <div className={acts.length > 1 ? "item-fix-form with-act" : "item-fix-form"}>
        {acts.length > 1 && <label className="item-fix-act">{actLabel}<select aria-label={actLabel} value={grn} disabled={busy} onChange={(event) => chooseAct(event.target.value)}>
          <option value="" disabled>{several ? "выберите позицию" : "выберите акт"}</option>
          {acts.map((act) => <option key={act.grn} value={act.grn}>{[several && act.item, days[act.grn], act.grn, formatQty(act.quantity, act.unit)].filter(Boolean).join(" · ")}</option>)}
        </select></label>}
        {data && !data.blocked && <>
          <label>На самом деле это<select aria-label="На самом деле это" autoFocus={acts.length === 1} value={to} disabled={busy} onChange={(event) => setTo(event.target.value)}>
            <option value="" disabled>{data.targets.length ? "выберите КБ" : "других КБ в проекте нет"}</option>
            {[...data.targets].sort((a, b) => natural.compare(a.item_index, b.item_index)).map((good) => <option key={good.good_id} value={good.good_id}>
              {`${good.item_index} · ${good.name} · принято ${formatNumber(good.accepted)} из ${formatNumber(good.ordered)}`}</option>)}
          </select></label>
          <label>{`Сколько, ${measure}`}<input type="text" inputMode="decimal" autoComplete="off" aria-label={`Сколько, ${measure}`} disabled={busy}
            aria-invalid={amountError ? true : undefined} aria-describedby={amountError ? "item-fix-quantity-error" : undefined} value={quantity}
            onChange={(event) => { setQuantity(event.target.value); setPlaces(null); }} />
            {amountError && <small className="field-error" id="item-fix-quantity-error" role="alert">{amountError}</small>}</label>
          <ReasonField label="Причина" placeholder={`например: приняли ${target?.item_index ?? "другую КБ"} как ${from}…`} value={reason} disabled={busy}
            invalid={askReason && !reason.trim()} error="укажите причину: она останется в журнале" change={setReason} inputRef={reasonInput} />
        </>}
      </div>}
      {waiting && <div className="empty" role="status">{waiting}</div>}
      {refusal && <div className="warning-inline" role="alert">{refusal}</div>}
      {data && to && seen && <div className={`item-fix-body is-wide${fresh ? "" : " item-fix-wait"}`} aria-busy={!fresh}>
        <div className="item-fix-part"><h3>Что изменится</h3><GoodsTable result={seen.result} /></div>
        <Notes result={seen.result} />
        <div className="item-fix-part item-fix-places"><h3>Где исправить</h3>
          <PlacesTable data={data} result={seen.result} amounts={amounts} errors={errors} busy={busy} edit={editPlace} stageOf={stageOf} /></div>
      </div>}
      {data && !data.blocked && <footer className="item-fix-foot">
        <small className="muted">{goal} получит новый акт и ГРН. Этикетки не печатаются.</small>
        <button type="button" className="secondary" disabled={busy} onClick={finish}>Отмена</button>
        <button type="button" className="primary" disabled={!ready} onClick={() => void submit()}>
          {busy ? "Исправляем…" : `Исправить${pieces}${target ? `: ${from} → ${target.item_index}` : ""}`}</button>
      </footer>}
    </section>
  </PageWindow>;
}

/** Окно отмены: что вернётся (проверка сервера) и почему отменяют. */
export function UndoCorrectionWindow({ note, close, onDone, onStale }: {
  note: ItemCorrectionNote; close: () => void; onDone: (message: string) => void;
  /** Исправление с тех пор меняли: перечитать список — новая версия придёт сюда же. */
  onStale?: () => Promise<void> | void;
}) {
  const [seen, setSeen] = useState<CorrectionResult | null>(null);
  const [refusal, setRefusal] = useState("");
  const [reason, setReason] = useState("");
  const [askReason, setAskReason] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [round, setRound] = useState(0);
  const sending = useRef(false);
  const reasonInput = useRef<HTMLInputElement>(null);
  useUnsavedGuard(Boolean(reason.trim()) && !busy, "Отменить исправление", SCOPE);
  const [leave, leaveWindow] = useLeaveAsk();
  const finish = () => { if (!sending.current) leave(close, SCOPE); };
  const what = `${note.from} → ${note.to}, ${formatQty(note.total, note.unit)}`;

  useEffect(() => {
    let live = true;
    setSeen(null); setRefusal("");
    itemCorrectionApi.previewUndo(note.id, note.version).then(
      (result) => { if (live) setSeen(result); },
      (failure) => { if (live) setRefusal(failureText(failure, "Не удалось проверить отмену")); });
    return () => { live = false; };
  }, [note.id, note.version, round]);

  async function submit() {
    if (!seen || busy || sending.current) return;
    if (!reason.trim()) { setAskReason(true); reasonInput.current?.focus(); return; }
    sending.current = true;
    setBusy(true); setError("");
    try {
      await itemCorrectionApi.undo(note.id, note.version, reason.trim());
      onDone(`Исправление отменено: ${what}. Всё снова как до него`);
    } catch (failure) {
      setError(failureText(failure, "Отмена не записана"));
      if (isStale(failure)) { await onStale?.(); setRound((value) => value + 1); }
    } finally { sending.current = false; setBusy(false); }
  }

  const shipments = (seen?.shipments ?? []).map((item) => item.title).join(", ");
  return <PageWindow label={`Отменить исправление ${what}`} close={finish} size="l" replace>
    <section className="panel board-window item-fix">
      <Head title={`Отменить исправление · ${what}`} busy={busy} close={finish} />
      {leaveWindow}
      {error && <div className="error-banner" role="alert">{error}</div>}
      <dl className="item-fix-facts">
        <div><dt>Исправил</dt><dd>{note.actor}, {formatMoment(note.created_at)}</dd></div>
        <div><dt>Причина</dt><dd>{note.reason}</dd></div>
        <div><dt>Новый ГРН</dt><dd>{note.to_grn}</dd></div>
      </dl>
      {!seen && !refusal && <div className="empty" role="status">Загрузка…</div>}
      {refusal && <div className="warning-inline" role="alert">{refusal}</div>}
      {seen && <>
        <div className="item-fix-part"><h3>Вернётся как было</h3><GoodsTable result={seen} /></div>
        <Notes result={seen} />
        <ReasonField label="Почему отменяете" placeholder="например: выбрали не ту КБ…" value={reason} disabled={busy}
          invalid={askReason && !reason.trim()} error="укажите причину: она останется в журнале" change={setReason} inputRef={reasonInput} />
        <footer className="item-fix-foot">
          <small className="muted">{shipments ? `Строки, короба и ГРН ${shipments} станут прежними. ` : ""}В акте {note.to_grn} штук не останется.</small>
          <button type="button" className="secondary" disabled={busy} onClick={finish}>Не отменять</button>
          <button type="button" className="secondary danger" disabled={busy} onClick={() => void submit()}>{busy ? "Отменяем…" : `Отменить исправление ${formatQty(note.total, note.unit)}`}</button>
        </footer>
      </>}
    </section>
  </PageWindow>;
}

/** «Исправления позиций» отправки или остатка: кто, когда, что на что, почему — и отмена. Нет исправлений — ничего. */
export function ItemCorrections({ notes, grn = (value) => value, onUndo, hint }: {
  notes: ItemCorrectionNote[] | undefined;
  /** Как исправить там, где кнопки нет: блок показывается и без исправлений. */
  hint?: string;
  /** Как показать ГРН: у кого есть печать — ссылкой на этикетку. */
  grn?: (value: string) => ReactNode;
  onUndo?: (note: ItemCorrectionNote) => void;
}) {
  if (!notes?.length && !hint) return null;
  const rows = [...(notes ?? [])].sort((a, b) => b.created_at.localeCompare(a.created_at));
  const last = Boolean(onUndo) || rows.some((note) => note.undone_at);
  return <section className="item-fix-record" aria-label="Исправления позиций"><h3>Исправления позиций</h3>
    {rows.length > 0 && <div className="board-table-wrap"><table className="board-table">
      <thead><tr><th>Исправлено</th><th className="num">Кол-во</th><th>Новый ГРН</th><th>Был ГРН</th><th>Причина</th><th>Когда</th><th>Кто</th>{last && <th aria-label="Отмена" />}</tr></thead>
      <tbody>{rows.map((note) => <tr key={note.id} className={note.undone_at ? "is-undone" : undefined}>
        <td className="bt-kb">{note.from} → {note.to}</td>
        <td className="num" data-label="Кол-во">{num(note.quantity) === num(note.total) ? formatQty(note.total, note.unit) : `${formatNumber(note.quantity)} из ${formatQty(note.total, note.unit)}`}</td>
        <td data-label="Новый ГРН">{note.undone_at ? note.to_grn : grn(note.to_grn)}</td>
        <td data-label="Был ГРН">{note.from_grn}</td>
        <td className="item-fix-text" data-label="Причина">{note.reason}</td>
        <td data-label="Когда">{formatMoment(note.created_at)}</td>
        <td data-label="Кто">{note.actor}</td>
        {last && (note.undone_at
          ? <td className="item-fix-text" data-label="Отмена">отменено {formatMoment(note.undone_at)}, {note.undone_by}: {note.undo_reason}</td>
          : <td className="bt-act">{onUndo && <button type="button" className="link-button" aria-label={`Отменить исправление ${note.from} → ${note.to}, ${note.to_grn}`} onClick={() => onUndo(note)}>Отменить…</button>}</td>)}
      </tr>)}</tbody>
    </table></div>}
    {hint && <p className="muted item-fix-hint">{hint}</p>}
  </section>;
}

/** Исправления всех актов карточки остатка: одно исправление стоит у двух актов — показывается раз. */
export function correctionsOfActs(kbs: { acts?: { corrections?: ItemCorrectionNote[] }[] }[]): ItemCorrectionNote[] {
  return [...new Map(kbs.flatMap((kb) => kb.acts ?? []).flatMap((act) => act.corrections ?? []).map((note) => [note.id, note])).values()];
}
