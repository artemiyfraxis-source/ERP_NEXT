import { useEffect, useMemo, useRef, useState } from "react";
import { ApiError, failureText } from "./api";
import { parseDecimal } from "./decimalInput";
import { countLabel, formatMoment, formatNumber, formatQty, plural } from "./format";
import {
  misreceiptApi, type MisreceiptConversion, type MisreceiptGood, type MisreceiptLot, type MisreceiptWindow,
} from "./misreceiptApi";
import { PageWindow } from "./PageWindow";

/* «В готовую продукцию» у партии склада (08.12.2026): партии, принятые материалом по ошибке, списываются и принимаются
   в КБ одним актом ГП. Окно показывает до записи, сколько спишется с каких партий и сколько примет КБ. */

// Числа — как везде в ERP (`decimalInput`): «12,5», «1 000»; знаков после запятой — не больше 6, как у сервера.
const fraction = (text: string) => (text.trim().split(/[.,]/)[1] ?? "").length;
const validQuantity = (text: string) => parseDecimal(text) !== null && fraction(text) <= 6;
/** То, что уходит на сервер: набранное число без разделителей тысяч, с точкой. */
const wire = (text: string) => text.trim().replace(/[ \u00a0\u202f]/g, "").replace(",", ".").replace(/\.$/, "");
const STALE = "Данные изменились — окно обновлено, проверьте и повторите";
const UNDO_FOR_MANAGER = "Отменить перевод может руководитель";

const num = (value: string | number | null | undefined) => parseDecimal(String(value ?? "")) ?? 0;
const round = (value: number) => Math.round(value * 1e6) / 1e6;
const place = (lot: MisreceiptLot) => [lot.storage_location || "без места", lot.warehouse].join(" · ");
const projectKey = (value: string) => value.replace(/\s+/g, "").toLocaleLowerCase("ru");
const sameText = (left: string | undefined, right: string | undefined) =>
  Boolean(left?.trim()) && projectKey(left ?? "") === projectKey(right ?? "");
/** Партия называет то же изделие, что КБ: артикул КБ = артикул или артикул производителя партии, или то же название. */
const sameProduct = (lot: MisreceiptLot, good: MisreceiptGood) =>
  sameText(good.article, lot.article) || sameText(good.article, lot.maker_article) || sameText(good.name, lot.name);
/** 409 из-за устаревших версий окна (`code: "stale"`): окно обновляется, повтор поможет. Отказ по делу («часть акта уже
 *  откачена», «перевод уже отменён») — свой текст без приставки про обновление. */
const stale = (failure: unknown) => failure instanceof ApiError && failure.status === 409
  && (failure.body as { code?: string } | undefined)?.code === "stale";

export function MisreceiptToFinishedWindow({ lotId, close, onChanged }: {
  lotId: string; close: () => void; onChanged: () => void;
}) {
  const [data, setData] = useState<MisreceiptWindow | null>(null);
  const [project, setProject] = useState("");
  const [goodId, setGoodId] = useState("");
  const [picked, setPicked] = useState<Record<string, string>>({});
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const [busy, setBusy] = useState(false);
  const [undoBusy, setUndoBusy] = useState(false);
  const sending = useRef(false);
  const [changed, setChanged] = useState(false);
  // Списанная целиком партия пропадает из списка склада вместе с карточкой — список обновляется, когда окно закрыли.
  const [dirty, setDirty] = useState(false);
  // Ключ повтора живёт до удачного перевода: повтор после 409/422/обрыва связи — тот же запрос.
  const [key, setKey] = useState(() => crypto.randomUUID());
  const [undoing, setUndoing] = useState<MisreceiptConversion | null>(null);

  // Проект ищется без учёта регистра и пробелов среди проектов, чьи КБ ждут штук.
  const known = useMemo(() => project.trim() ? data?.projects.find((item) => projectKey(item) === projectKey(project)) ?? "" : "",
    [data, project]);
  useEffect(() => {
    let live = true;
    misreceiptApi.window(lotId, known).then((next) => {
      if (!live) return;
      setData(next);
      // Партию, у которой открыли окно, отмечаем сразу, только если с неё есть что перевести.
      setPicked((current) => Object.keys(current).length || next.lot.hold || num(next.lot.available) <= 0
        ? current : { [next.lot.id]: next.lot.available });
      // КБ выбирают явно, даже единственную: команда двигает остатки.
      setGoodId((current) => next.goods.some((good) => good.id === current) ? current : "");
    }, (reason) => { if (live) setError(failureText(reason, "Не удалось загрузить партии")); });
    return () => { live = false; };
  }, [lotId, known, changed]);

  const lots = useMemo(() => data ? [data.lot, ...data.siblings] : [], [data]);
  const good = data?.goods.find((item) => item.id === goodId);
  const chosen = lots.filter((lot) => lot.id in picked);
  const total = round(chosen.reduce((sum, lot) => sum + num(picked[lot.id]), 0));
  const unit = data?.lot.unit || "шт";
  const waiting = good ? num(good.waiting) : 0;
  const problems = [
    ...chosen.filter((lot) => !validQuantity(picked[lot.id]))
      .map((lot) => `${lot.grn}: укажите число, не больше 6 знаков после запятой`),
    ...chosen.filter((lot) => validQuantity(picked[lot.id]) && num(picked[lot.id]) <= 0)
      .map((lot) => `${lot.grn}: укажите количество`),
    ...chosen.filter((lot) => num(picked[lot.id]) > num(lot.available)).map((lot) => `${lot.grn}: остаток ${formatQty(lot.available, lot.unit)}`),
    ...(good && total > waiting ? [`${good.project} ${good.item_index} ждёт ещё ${formatQty(waiting, good.unit)} — уменьшите количество`] : []),
  ];
  const other = good ? chosen.find((lot) => !sameProduct(lot, good)) : undefined;
  const allowed = data?.can_convert !== false;
  const ready = allowed && Boolean(good) && chosen.length > 0 && total > 0 && problems.length === 0 && !busy;

  function toggle(lot: MisreceiptLot) {
    setPicked((current) => {
      const next = { ...current };
      if (lot.id in next) delete next[lot.id]; else next[lot.id] = lot.available;
      return next;
    });
  }

  function reload() { setChanged((value) => !value); setDirty(true); }
  // Пока запрос в пути, окно не закрывается (и Esc тоже): ответ иначе пропал бы вместе с ним.
  function finish() { if (sending.current || busy || undoBusy) return; if (dirty) onChanged(); close(); }

  async function submit() {
    if (!ready || !good || sending.current) return;
    sending.current = true;
    setBusy(true); setError(""); setDone("");
    try {
      const result = await misreceiptApi.convert({
        good_id: good.id, good_version: good.version, note: note.trim(),
        lots: chosen.map((lot) => ({ lot_id: lot.id, version: lot.version, quantity: wire(picked[lot.id]) })),
      }, key);
      setDone(result.undone
        ? `Этот перевод уже был сделан и отменён: акт ${result.grn}, ${result.project} ${result.item_index}`
        : `Переведено в готовую продукцию: ${formatQty(result.quantity, unit)} → ${result.project} ${result.item_index}, акт ${result.grn}`);
      setPicked({}); setNote(""); setKey(crypto.randomUUID());
      reload();
    } catch (failure) {
      if (stale(failure)) { setError(`${STALE}. ${failureText(failure, "")}`.trim()); reload(); }
      else setError(failureText(failure, "Перевод не выполнен"));
    } finally { sending.current = false; setBusy(false); }
  }

  return <PageWindow label="В готовую продукцию" close={finish} width={1040}>
    <section className="panel misreceipt-window">
      <header className="page-head">
        <h2>В готовую продукцию</h2>
        <button type="button" className="secondary small" disabled={busy || undoBusy} onClick={finish}>Закрыть</button>
      </header>
      {data && <p className="misreceipt-what">{`ГРН ${data.lot.grn} · ${data.lot.article} · ${data.lot.name}`}</p>}
      {error && <div className="error-banner" role="alert">{error}</div>}
      {done && <div className="success-banner" role="status">{done}</div>}
      {!data && !error && <div className="empty">Загрузка…</div>}
      {data && <>
        {data.conversions.length > 0 && <Conversions rows={data.conversions} canUndo={data.can_undo === true}
          undoing={undoing} setUndoing={setUndoing} busy={undoBusy} setBusy={setUndoBusy}
          onUndone={(message) => { setUndoing(null); setError(""); setDone(message); reload(); }}
          onStale={(message) => { setError(message); reload(); }} onError={setError} />}

        <h3>Куда</h3>
        <div className="move-grid two">
          <label>Проект<input aria-label="Проект" list="misreceipt-projects" placeholder="например: 35К.М.35…" autoComplete="off"
            spellCheck={false} value={project} onChange={(event) => setProject(event.target.value)} />
            {project.trim() && !known && <small className="tone-warn" role="status">проект не найден среди тех, чьи КБ ждут штук</small>}</label>
          <datalist id="misreceipt-projects">{data.projects.map((item) => <option key={item} value={item} />)}</datalist>
          <label>КБ<select aria-label="КБ" value={goodId} disabled={!known} onChange={(event) => setGoodId(event.target.value)}>
            <option value="">{known ? (data.goods.length ? "выберите КБ" : "КБ проекта ничего не ждут") : "сначала проект"}</option>
            {data.goods.map((item) => <option key={item.id} value={item.id}>
              {`${item.item_index} · ${item.name} · ждёт ${formatQty(item.waiting, item.unit)}`}</option>)}
          </select></label>
        </div>

        <h3>{`Партии артикула ${data.lot.article}`}</h3>
        <div className="table-wrap"><table className="grid compact misreceipt-lots" aria-label="Партии для перевода">
          <thead><tr><th aria-label="Выбрать" /><th>ГРН</th><th>Партия поставщика</th><th>Место</th>
            <th className="num">Свободно</th><th className="num">{`Перевести, ${unit}`}</th><th>Нельзя, потому что</th></tr></thead>
          <tbody>{lots.map((lot) => {
            const on = lot.id in picked;
            return <tr key={lot.id} className={lot.hold ? "muted" : undefined}>
              <td><input type="checkbox" aria-label={`Перевести ${lot.grn}`} checked={on} disabled={Boolean(lot.hold)} onChange={() => toggle(lot)} /></td>
              <td><strong>{lot.grn}</strong>{lot.package ? ` / ${lot.package}` : ""}</td>
              <td>{lot.series || "—"}</td>
              <td>{place(lot)}</td>
              <td className="num">{formatNumber(lot.available)}</td>
              <td className="num">{on
                ? <input type="text" inputMode="decimal" aria-label={`Количество ${lot.grn}`} autoComplete="off"
                    value={picked[lot.id]} onChange={(event) => setPicked((current) => ({ ...current, [lot.id]: event.target.value }))} />
                : "—"}</td>
              <td className={lot.hold ? "tone-warn" : undefined}>{lot.hold ? lot.hold.replace(/^Партия [^:]+: /, "") : ""}</td>
            </tr>;
          })}</tbody>
        </table></div>

        <h3>Что произойдёт</h3>
        <dl className="misreceipt-plan" aria-label="Что произойдёт">
          <div><dt>Спишется со склада</dt><dd>{chosen.length
            ? `${formatQty(total, unit)} с ${chosen.length} ${plural(chosen.length, ["партии", "партий", "партий"])}: ${chosen.map((lot) => `${lot.grn} — ${formatNumber(num(picked[lot.id]))}`).join(", ")}`
            : "отметьте партии"}</dd></div>
          <div><dt>Примет готовая продукция</dt><dd>{good
            ? `${good.project} ${good.item_index}: ${formatQty(total, good.unit)} одним новым актом приёмки`
            : "выберите проект и КБ"}</dd></div>
          {good && <div><dt>КБ будет ждать ещё</dt><dd>{`${formatNumber(waiting)} → ${formatQty(Math.max(round(waiting - total), 0), good.unit)}`}</dd></div>}
          <div><dt>Основание списания</dt><dd>{good ? `Ошибочный приход → ГП ${good.project} ${good.item_index}, акт — номер при записи` : "—"}</dd></div>
        </dl>
        {good && other && <div className="warning-inline" role="status">
          {`Партия называется «${other.name}», а КБ — «${good.name}»: перевод разрешён, проверьте, что на складе лежат именно эти изделия`}</div>}
        {problems.length > 0 && <div className="warning-inline" role="status">{problems.join("; ")}</div>}
        {!allowed && <div className="warning-inline" role="status">Перевести может сотрудник с правкой «Склада» и «Отгрузки — склад»</div>}
        <label className="misreceipt-note">Примечание<input aria-label="Примечание" maxLength={300} autoComplete="off"
          placeholder="например: УПД пришла как на материал…" value={note} onChange={(event) => setNote(event.target.value)} /></label>
        <div className="move-actions">
          <button type="button" className="secondary" disabled={busy || undoBusy} onClick={finish}>{dirty ? "Закрыть" : "Отмена"}</button>
          <button type="button" className="primary" disabled={!ready} onClick={() => void submit()}>
            {busy ? "Переводим…" : `Перевести ${formatQty(total, unit)} в ГП`}</button>
        </div>
      </>}
    </section>
  </PageWindow>;
}

/** Прежние переводы партии: акт, КБ, штук. Неотменённый руководитель отменяет с причиной — штуки вернутся на партии. */
function Conversions({ rows, canUndo, undoing, setUndoing, busy, setBusy, onUndone, onStale, onError }: {
  rows: MisreceiptConversion[]; canUndo: boolean; undoing: MisreceiptConversion | null;
  setUndoing: (row: MisreceiptConversion | null) => void; busy: boolean; setBusy: (value: boolean) => void;
  onUndone: (message: string) => void; onStale: (message: string) => void; onError: (message: string) => void;
}) {
  const [reason, setReason] = useState("");
  const sending = useRef(false);
  // Другая строка — своя причина: набранное для прежней не переносится.
  useEffect(() => { setReason(""); }, [undoing?.id]);

  async function confirm() {
    if (!undoing || !reason.trim() || sending.current) return;
    sending.current = true;
    setBusy(true);
    try {
      const result = await misreceiptApi.undo(undoing.id, undoing.version, reason.trim());
      setReason("");
      onUndone(`Перевод отменён: акт ${result.grn}, ${formatQty(result.quantity, undoing.unit)} вернулись на партии`);
    } catch (failure) {
      if (stale(failure)) onStale(`${STALE}. ${failureText(failure, "")}`.trim());
      else onError(failureText(failure, "Отмена перевода не выполнена"));
    } finally { sending.current = false; setBusy(false); }
  }

  return <section className="misreceipt-done" aria-label="Уже переведено">
    <h3>Уже переведено</h3>
    <div className="table-wrap"><table className="grid compact" aria-label="Переводы партии">
      <thead><tr><th>Акт ГП</th><th>КБ</th><th className="num">С этой партии</th><th className="num">Всего по акту</th>
        <th>Когда</th><th>Кто</th><th>Состояние</th></tr></thead>
      <tbody>{rows.map((row) => <tr key={row.id}>
        <td><strong>{row.act_grn}</strong></td>
        <td>{`${row.project} ${row.item_index}`}</td>
        <td className="num">{formatNumber(row.lot_quantity)}</td>
        <td className="num">{`${formatNumber(row.quantity)} · ${countLabel(row.lots, ["партия", "партии", "партий"])}`}</td>
        <td>{formatMoment(row.created_at)}</td>
        <td>{row.actor}</td>
        <td>{row.undone_at
          ? <span className="tone-neutral" title={row.undo_reason ?? ""}>{`Отменён ${formatMoment(row.undone_at)}`}</span>
          : canUndo
            ? <button type="button" className="secondary small" disabled={busy} onClick={() => setUndoing(row)}>Отменить перевод…</button>
            : <span className="muted">{UNDO_FOR_MANAGER}</span>}</td>
      </tr>)}</tbody>
    </table></div>
    {canUndo && undoing && <div className="misreceipt-undo" role="group" aria-label={`Отмена перевода ${undoing.act_grn}`}>
      <p>{`Акт ${undoing.act_grn} откатится, ${formatQty(undoing.quantity, undoing.unit)} вернутся на свои партии. `
        + "Нельзя, если штуки уже набраны в отправку или после акта была другая приёмка этой КБ."}</p>
      <label>Причина<input aria-label="Причина отмены" required maxLength={300} autoComplete="off" value={reason} onChange={(event) => setReason(event.target.value)} /></label>
      <div className="move-actions">
        <button type="button" className="secondary" disabled={busy} onClick={() => setUndoing(null)}>Не отменять</button>
        <button type="button" className="danger" disabled={!reason.trim() || busy} onClick={() => void confirm()}>
          {busy ? "Отменяем…" : `Отменить перевод · вернуть ${formatQty(undoing.quantity, undoing.unit)}`}</button>
      </div>
    </div>}
  </section>;
}
