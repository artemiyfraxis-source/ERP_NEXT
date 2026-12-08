import { useEffect, useMemo, useState } from "react";
import { failureText } from "./api";
import { countLabel, formatMoment, formatNumber, formatQty, plural } from "./format";
import { misreceiptApi, type MisreceiptConversion, type MisreceiptLot, type MisreceiptWindow } from "./misreceiptApi";
import { PageWindow } from "./PageWindow";

/* «В готовую продукцию» у партии склада (08.12.2026): партии, принятые материалом по ошибке, списываются и принимаются
   в КБ одним актом ГП. Окно показывает до записи, сколько спишется с каких партий и сколько примет КБ. */

const num = (value: string | number | null | undefined) => {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : 0;
};
const round = (value: number) => Math.round(value * 1e6) / 1e6;
const place = (lot: MisreceiptLot) => [lot.storage_location || "без места", lot.warehouse].join(" · ");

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
  const [changed, setChanged] = useState(false);
  // Списанная целиком партия пропадает из списка склада вместе с карточкой — список обновляется, когда окно закрыли.
  const [dirty, setDirty] = useState(false);
  const [key, setKey] = useState(() => crypto.randomUUID());
  const [undoing, setUndoing] = useState<MisreceiptConversion | null>(null);

  const known = data?.projects.includes(project.trim()) ? project.trim() : "";
  useEffect(() => {
    let live = true;
    misreceiptApi.window(lotId, known).then((next) => {
      if (!live) return;
      setData(next);
      setPicked((current) => Object.keys(current).length || next.lot.hold ? current : { [next.lot.id]: next.lot.available });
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
    ...chosen.filter((lot) => num(picked[lot.id]) <= 0).map((lot) => `${lot.grn}: укажите количество`),
    ...chosen.filter((lot) => num(picked[lot.id]) > num(lot.available)).map((lot) => `${lot.grn}: остаток ${formatQty(lot.available, lot.unit)}`),
    ...(good && total > waiting ? [`${good.project} ${good.item_index} ждёт ещё ${formatQty(waiting, good.unit)} — уменьшите количество`] : []),
  ];
  const ready = Boolean(good) && chosen.length > 0 && total > 0 && problems.length === 0 && !busy;

  function toggle(lot: MisreceiptLot) {
    setPicked((current) => {
      const next = { ...current };
      if (lot.id in next) delete next[lot.id]; else next[lot.id] = lot.available;
      return next;
    });
  }

  function reload() { setChanged((value) => !value); setDirty(true); }
  function finish() { if (dirty) onChanged(); close(); }

  async function submit() {
    if (!ready || !good) return;
    setBusy(true); setError(""); setDone("");
    try {
      const result = await misreceiptApi.convert({
        good_id: good.id, good_version: good.version, note: note.trim(),
        lots: chosen.map((lot) => ({ lot_id: lot.id, version: lot.version, quantity: String(num(picked[lot.id])) })),
      }, key);
      setDone(`Переведено в готовую продукцию: ${formatQty(result.quantity, unit)} → ${result.project} ${result.item_index}, акт ${result.grn}`);
      setPicked({}); setNote(""); setKey(crypto.randomUUID());
      reload();
    } catch (failure) { setError(failureText(failure, "Перевод не выполнен")); }
    finally { setBusy(false); }
  }

  return <PageWindow label="В готовую продукцию" close={finish} width={1040}>
    <section className="panel misreceipt-window">
      <header className="page-head">
        <h2>В готовую продукцию</h2>
        <button type="button" className="secondary small" onClick={finish}>Закрыть</button>
      </header>
      {data && <p className="misreceipt-what">{`ГРН ${data.lot.grn} · ${data.lot.article} · ${data.lot.name}`}</p>}
      {error && <div className="error-banner" role="alert">{error}</div>}
      {done && <div className="success-banner" role="status">{done}</div>}
      {!data && !error && <div className="empty">Загрузка…</div>}
      {data && <>
        {data.conversions.length > 0 && <Conversions rows={data.conversions} undoing={undoing} setUndoing={setUndoing}
          onUndone={(message) => { setUndoing(null); setDone(message); reload(); }} onError={setError} />}

        <h3>Куда</h3>
        <div className="move-grid two">
          <label>Проект<input aria-label="Проект" list="misreceipt-projects" placeholder="например: 35К.М.35…" autoComplete="off" spellCheck={false} value={project}
            onChange={(event) => setProject(event.target.value)} /></label>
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
                ? <input type="number" aria-label={`Количество ${lot.grn}`} min="0.000001" max={lot.available} step="any" autoComplete="off"
                    value={picked[lot.id]} onChange={(event) => setPicked((current) => ({ ...current, [lot.id]: event.target.value }))} />
                : "—"}</td>
              <td className={lot.hold ? "tone-warn" : undefined}>{lot.hold ? lot.hold.replace(/^Партия [^:]+: /, "") : ""}</td>
            </tr>;
          })}</tbody>
        </table></div>

        <h3>Что произойдёт</h3>
        <dl className="misreceipt-plan" aria-label="Что произойдёт">
          <div><dt>Спишется со склада</dt><dd>{chosen.length
            ? `${formatQty(total, unit)} с ${chosen.length} ${plural(chosen.length, ["партии", "партий", "партий"])}: ${chosen.map((lot) => `${lot.grn} — ${formatNumber(picked[lot.id])}`).join(", ")}`
            : "отметьте партии"}</dd></div>
          <div><dt>Примет готовая продукция</dt><dd>{good
            ? `${good.project} ${good.item_index}: ${formatQty(total, good.unit)} одним новым актом приёмки`
            : "выберите проект и КБ"}</dd></div>
          {good && <div><dt>КБ будет ждать ещё</dt><dd>{`${formatNumber(waiting)} → ${formatQty(Math.max(round(waiting - total), 0), good.unit)}`}</dd></div>}
          <div><dt>Основание списания</dt><dd>{good ? `Ошибочный приход → ГП ${good.project} ${good.item_index}, акт — номер при записи` : "—"}</dd></div>
        </dl>
        {problems.length > 0 && <div className="warning-inline" role="status">{problems.join("; ")}</div>}
        <label className="misreceipt-note">Примечание<input aria-label="Примечание" maxLength={300} autoComplete="off"
          placeholder="например: УПД пришла как на материал…" value={note} onChange={(event) => setNote(event.target.value)} /></label>
        <div className="move-actions">
          <button type="button" className="secondary" onClick={finish}>{dirty ? "Закрыть" : "Отмена"}</button>
          <button type="button" className="primary" disabled={!ready} onClick={() => void submit()}>
            {busy ? "Переводим…" : `Перевести ${formatQty(total, unit)} в ГП`}</button>
        </div>
      </>}
    </section>
  </PageWindow>;
}

/** Прежние переводы партии: акт, КБ, штук; неотменённый можно отменить с причиной — штуки вернутся на партии. */
function Conversions({ rows, undoing, setUndoing, onUndone, onError }: {
  rows: MisreceiptConversion[]; undoing: MisreceiptConversion | null; setUndoing: (row: MisreceiptConversion | null) => void;
  onUndone: (message: string) => void; onError: (message: string) => void;
}) {
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);

  async function confirm() {
    if (!undoing || !reason.trim() || busy) return;
    setBusy(true);
    try {
      const result = await misreceiptApi.undo(undoing.id, undoing.version, reason.trim());
      setReason("");
      onUndone(`Перевод отменён: акт ${result.grn}, ${formatQty(result.quantity, undoing.unit)} вернулись на партии`);
    } catch (failure) { onError(failureText(failure, "Отмена перевода не выполнена")); }
    finally { setBusy(false); }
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
          : <button type="button" className="secondary small" onClick={() => setUndoing(row)}>Отменить перевод…</button>}</td>
      </tr>)}</tbody>
    </table></div>
    {undoing && <div className="misreceipt-undo" role="group" aria-label={`Отмена перевода ${undoing.act_grn}`}>
      <p>{`Акт ${undoing.act_grn} откатится, ${formatQty(undoing.quantity, undoing.unit)} вернутся на свои партии. `
        + "Нельзя, если штуки уже набраны в отправку или после акта была другая приёмка этой КБ."}</p>
      <label>Причина<input aria-label="Причина отмены" required maxLength={300} autoComplete="off" value={reason} onChange={(event) => setReason(event.target.value)} /></label>
      <div className="move-actions">
        <button type="button" className="secondary" onClick={() => setUndoing(null)}>Не отменять</button>
        <button type="button" className="danger" disabled={!reason.trim() || busy} onClick={() => void confirm()}>
          {busy ? "Отменяем…" : `Отменить перевод · вернуть ${formatQty(undoing.quantity, undoing.unit)}`}</button>
      </div>
    </div>}
  </section>;
}
