import { ActState, OtkFactsText } from "./IntakeOtk";
import { useRef, useState, type ReactNode } from "react";
import { nextPress } from "./actionOutcomes";
import { ApiError, failureText } from "./api";
import { PageWindow } from "./PageWindow";
import { intakeApi, type IntakeAct, type IntakeRow } from "./productionIntakeApi";
import { formatDay, formatNumber } from "./format";
import { handedOf, kbKey, leftOf } from "./intakeStages";
import { checkQuantity, isQuantityError } from "./shipQuantity";
import { parseDecimal } from "./decimalInput";
import { leaveButton } from "./scanHandoff";
import { shopToday } from "./serverTime";
import "./deliveryFields.css";
import "./packWindow.css";

/* Окно приёмки на склад (владелец 22.10): число в колонке «Можно принять» открывает его; та же форма — для
   «Принять всё» проекта. Количество по умолчанию — всё, что можно принять; место — своё у каждой КБ (пусто — прежнее).
   Сверх сданного цехом по заданиям — только через окно подтверждения (20.11: 708К. КБ20 приняли 14 «вне заданий»
   при одной сданной); «Принять досрочно» количество не подставляет — его вписывают.
   Шапка с ×, прокручиваемое тело, закреплённая строка действий, карточки на телефоне — как у окон упаковки (packWindow.css);
   Esc и × спрашивают, если что-то введено, а пока идёт запись — не закрывают: ответ пришёл бы в чужое окно. */

const num = (value: string | number | null | undefined) => {
  const parsed = Number(String(value ?? "").replace(",", "."));
  return Number.isFinite(parsed) ? parsed : 0;
};
const round2 = (value: number) => Math.round(value * 100) / 100;
export const keyOf = (row: Pick<IntakeRow, "project" | "item_index">) => `${row.project}\u0000${row.item_index}`;
/** Остаток заказа и «сдано цехом, не принято» (N) — общие с карточкой доски, чтобы числа доски и окна не расходились. */
export { handedOf, leftOf };

/** Строка сверх сданного: N, M и есть ли у КБ задания в ERP (нет — N = 0 не потому, что цех ничего не сдал). */
type Beyond = { row: IntakeRow; handed: number; quantity: number; hasTasks: boolean };
/** 409 сервера «подтвердите приёмку сверх сданного»: строки с N сервера (`finished_goods_api._guarded`). */
type ServerBeyond = { code?: string; rows?: Array<{ project: string; item_index: string; handed_over: string; quantity: string; has_tasks: boolean }> };

/** `quantities` — сколько предложить по умолчанию (штуки строки, с которой открыли окно); предел — всё, что можно принять
 *  по КБ. `blank` — поле пустое: «Принять досрочно» (сверх сданного) не подставляет остаток до тиража. */
export function IntakeWindow({ rows, quantities, blank = false, close, onDone }: {
  rows: IntakeRow[]; quantities?: Record<string, number | null>; blank?: boolean; close: () => void; onDone: (pieces: number, press: number) => Promise<void> | void;
}) {
  const [offered] = useState<Record<string, string>>(() => Object.fromEntries(rows.map((row) => [keyOf(row),
    blank || quantities?.[keyOf(row)] === null ? "" : quantities?.[keyOf(row)] !== undefined ? String(quantities[keyOf(row)]) : row.remaining])));
  const [qty, setQty] = useState(offered);
  const [places, setPlaces] = useState<Record<string, string>>({});
  const [today] = useState(() => shopToday());
  const [day, setDay] = useState(today);
  const [problems, setProblems] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState<Beyond[] | null>(null);
  // Ключ повтора живёт до успеха: повтор после обрыва связи вернёт уже сделанную приёмку, а не примет второй раз.
  // Отказ «подтвердите сверх сданного» ничего не записал — повтор с подтверждением идёт с новым ключом.
  // Ключ повтора живёт до успеха: повтор после обрыва связи вернёт уже сделанную приёмку, а не примет второй раз; если ответ
  // потерян, а количество правят, сервер ответит 409 «ключ уже использован для другой приёмки» — второй приёмки не будет.
  // Отказ «подтвердите сверх сданного» ничего не записал — повтор с подтверждением идёт с новым ключом.
  const idempotencyKey = useRef<string>(crypto.randomUUID());
  const confirmedKeys = useRef<Set<string>>(new Set());
  const total = round2(rows.reduce((sum, row) => sum + (parseDecimal(qty[keyOf(row)]) ?? 0), 0));
  const single = rows.length === 1;
  const dirty = day !== today || rows.some((row) => (qty[keyOf(row)] ?? "") !== offered[keyOf(row)] || (places[keyOf(row)] ?? "").trim() !== "");
  const leave = () => { if (!busy) close(); };
  const title = `Принять на склад · ${rows[0].project} ${single ? rows[0].item_index : `· ${rows.length} КБ`}`;
  // Число на кнопке — только когда все строки верны: «1.5 шт» / «-3 шт» на кнопке не показываем.
  const allValid = rows.every((row) => !isQuantityError(checkQuantity(qty[keyOf(row)], { unit: row.unit, max: num(row.remaining) })));
  const units = [...new Set(rows.map((row) => row.unit).filter(Boolean))];
  const totalText = allValid ? ` · ${formatNumber(total)}${units.length === 1 ? ` ${units[0]}` : ""}` : "";

  function submit() {
    if (busy) return;
    leaveButton();  // после отказа Enter сканера не примет второй раз
    const bad: Record<string, string> = {};
    for (const row of rows) {
      const checked = checkQuantity(qty[keyOf(row)], { unit: row.unit, max: num(row.remaining) });
      if (isQuantityError(checked)) bad[keyOf(row)] = checked.error.startsWith("больше допустимого") ? `больше остатка заказа: можно ${formatNumber(num(row.remaining))}` : checked.error;
    }
    setProblems(bad);
    if (Object.keys(bad).length) return;
    const beyond = rows.map((row) => ({ row, handed: handedOf(row), quantity: round2(parseDecimal(qty[keyOf(row)]) ?? 0), hasTasks: row.tasks.length > 0 }))
      .filter((item) => item.quantity > item.handed);
    if (beyond.length) setConfirming(beyond);
    else void send(new Set());
  }

  async function send(confirmed: Set<string>) {
    setConfirming(null);
    confirmedKeys.current = confirmed;
    const lines = rows.map((row) => {
      const place = (places[keyOf(row)] ?? "").trim();
      return { project: row.project, item_index: row.item_index, quantity: String(parseDecimal(qty[keyOf(row)]) ?? 0),
        ...(place ? { location: place } : {}), ...(confirmed.has(keyOf(row)) ? { confirm_beyond_tasks: true } : {}) };
    });
    setBusy(true); setError("");
    const press = nextPress();
    try {
      await intakeApi.accept(lines, day || null, "", idempotencyKey.current);
      await onDone(total, press);
    } catch (reason) {
      // Сервер насчитал сданного меньше, чем видел экран: спросить о его строках с его N и повторить с новым ключом.
      const server = reason instanceof ApiError && reason.status === 409 ? reason.body as ServerBeyond | undefined : undefined;
      const asked = server?.code === "beyond_tasks" ? (server.rows ?? []).flatMap((item): Beyond[] => {
        const row = rows.find((candidate) => kbKey(candidate) === kbKey(item));
        return row ? [{ row, handed: num(item.handed_over), quantity: num(item.quantity), hasTasks: item.has_tasks }] : [];
      }) : [];
      if (asked.length) {
        idempotencyKey.current = crypto.randomUUID();
        setError(""); setProblems({});
        setConfirming(asked);
        return;
      }
      // Пакет — все строки или ни одной: сервер называет строку («591К.3 КБ1: сдано цехом …»), показываем её у строки.
      const text = reason instanceof Error ? reason.message : "";
      const hit = reason instanceof ApiError && [409, 422].includes(reason.status) ? rows.find((row) => text.startsWith(`${row.project} ${row.item_index}:`)) : undefined;
      if (hit) {
        const why = text.slice(`${hit.project} ${hit.item_index}:`.length).trim();
        setProblems({ [keyOf(hit)]: why });
        setError(`Ничего не принято: ${hit.project} ${hit.item_index} — ${why}`);
      } else setError(failureText(reason, "Приёмка не выполнена"));
    } finally { setBusy(false); }
  }

  return <PageWindow label={title} close={leave} size="l" dirty={dirty && !busy}>
    <section className="panel intake-window pack-window">
      <WindowHead title={title} close={leave} />
      {error && <div className="error-banner" role="alert">{error}</div>}
      <div className="pack-body"><div className="table-scroll pack-scroll"><table className="pack-table intake-accept-table">
        <thead><tr><th>КБ</th><th>Наименование</th><th className="num">Заказано</th><th className="num">Принято</th><th className="num" title="Сдано цехом по заданиям и ещё не принято">Сдано, не принято</th><th className="num">Остаток</th><th className="num">{units.length === 1 ? `Принять, ${units[0]}` : "Принять"}</th><th>Место хранения</th><th>ОТК</th></tr></thead>
        <tbody>{rows.map((row) => {
          const key = keyOf(row);
          return <tr key={key}>
            <td className="pack-kb"><strong>{row.item_index}</strong></td>
            <td className="pack-name">{row.name}</td>
            <td className="num" data-label="Заказано">{row.needed}</td><td className="num" data-label="Принято">{row.accepted}</td>
            <td className="num" data-label="Сдано, не принято" title="Сдано цехом по заданиям и ещё не принято">{handedOf(row)}</td><td className="num" data-label="Остаток">{leftOf(row)}</td>
            <td className="num intake-take-cell" data-label={`Принять, ${row.unit || "шт"}`}><input className={problems[key] ? "pack-input pack-number ship-qty invalid" : "pack-input pack-number ship-qty"} type="text" inputMode="decimal" autoComplete="off"
              aria-label={`Сколько принять ${row.project} ${row.item_index}`} aria-invalid={problems[key] ? true : undefined}
              value={qty[key] ?? ""} onChange={(event) => { setQty({ ...qty, [key]: event.target.value }); if (problems[key]) setProblems((current) => Object.fromEntries(Object.entries(current).filter(([name]) => name !== key))); }} />
              {problems[key] && <small className="tone-danger pack-note" role="alert">{problems[key]}</small>}</td>
            <td className="intake-place-cell" data-label="Место хранения"><input className="pack-input" type="text" autoComplete="off" maxLength={255} aria-label={`Место хранения ${row.project} ${row.item_index}`}
              placeholder={row.location || "ячейка"} value={places[key] ?? ""} onChange={(event) => setPlaces({ ...places, [key]: event.target.value })} /></td>
            <td className="intake-otk-cell" data-label="ОТК"><OtkFactsText row={row} /></td>
          </tr>;
        })}</tbody>
      </table></div></div>
      <div className="pack-foot">
        <label className="intake-foot-day">Дата приёмки<input className="pack-input" type="date" aria-label="Дата приёмки" value={day} max={shopToday()} onChange={(event) => setDay(event.target.value)} /></label>
        <button type="button" className="primary" disabled={busy} onClick={submit}>{busy ? "Принимаем…" : `Принять на склад${totalText}`}</button>
      </div>
    </section>
    {confirming && <BeyondConfirm items={confirming} total={total} cancel={() => setConfirming(null)}
      confirm={() => void send(new Set([...confirmedKeys.current, ...confirming.map((item) => keyOf(item.row))]))} />}
  </PageWindow>;
}

/** Шапка окна: название и × — одни у всех окон раздела. */
function WindowHead({ title, close, children }: { title: string; close: () => void; children?: ReactNode }) {
  return <header className="page-head"><h2>{title}</h2>{children}
    <button type="button" className="win-x" data-window-close="" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={close}>×</button></header>;
}

/** Подтверждение приёмки сверх сданного цехом по заданиям: по строкам — сдано N, принимаете M, сверх M−N. */
function BeyondConfirm({ items, total, cancel, confirm }: { items: Beyond[]; total: number; cancel: () => void; confirm: () => void }) {
  const beyond = round2(items.reduce((sum, item) => sum + item.quantity - item.handed, 0));
  const title = items.length > 1 ? `Сверх сданного цехом — ${items.length} КБ`
    : items[0].hasTasks ? `Цех сдал по заданиям ${formatNumber(items[0].handed)}, принимаете ${formatNumber(items[0].quantity)}`
      : `У КБ нет заданий в ERP — принимаете ${formatNumber(items[0].quantity)}`;
  return <PageWindow label={title} close={cancel} size="m">
    <section className="panel intake-window pack-window intake-confirm">
      <WindowHead title={title} close={cancel} />
      <div className="pack-body"><div className="table-scroll pack-scroll"><table className="pack-table intake-beyond-table">
        <thead><tr><th>КБ</th><th>Наименование</th><th className="num">Сдано по заданиям</th><th className="num">Принимаете</th><th className="num">Сверх сданного</th></tr></thead>
        <tbody>{items.map(({ row, handed, quantity, hasTasks }) => <tr key={keyOf(row)}>
          <td className="pack-kb"><strong>{row.item_index}</strong></td>
          <td className="pack-name">{row.name}</td>
          <td className="num" data-label="Сдано по заданиям">{hasTasks ? formatNumber(handed) : <span className="muted">нет заданий</span>}</td><td className="num" data-label="Принимаете">{formatNumber(quantity)}</td>
          <td className="num tone-warn" data-label="Сверх сданного">{formatNumber(round2(quantity - handed))}</td>
        </tr>)}</tbody>
      </table></div></div>
      <div className="pack-foot">
        <button type="button" className="secondary" onClick={cancel}>Отмена</button>
        <button type="button" className="primary" onClick={confirm}>{`Принять ${formatNumber(total)}, из них сверх сданного ${formatNumber(beyond)}`}</button>
      </div>
    </section>
  </PageWindow>;
}

/** Что мешает откату, когда часть штук акта уже не на складе: отгруженное не вернуть, набранное в отправки — можно.
 *  `taken` / `shipped` — по самому акту (сервер, `act.taken` / `act.shipped`). */
export function takenReason(taken: number, sent: number, unit: string): string {
  const shipped = round2(Math.min(taken, Math.max(sent, 0)));
  const packed = round2(taken - shipped);
  const piece = (value: number) => `${formatNumber(value)} ${unit}`;
  if (shipped <= 0) return `Из акта ${piece(packed)} уже в отправках — сначала верните их на склад`;
  const gone = `Из акта ${piece(shipped)} уже отгружено — отгруженное не вернуть, поэтому откатить эту приёмку нельзя`;
  return packed <= 0 ? gone : `${gone} (ещё ${piece(packed)} в отправках)`;
}

/** «Откатить приёмку» акта (руководитель): сводка акта, причина обязательна; штуки акта снова «В производстве».
 *  `onStock` — сколько штук акта ещё лежит на складе (не набрано в отправки). */
export function RollbackActWindow({ row, act, onStock, close, onDone }: {
  row: IntakeRow; act: IntakeAct; onStock: number; close: () => void; onDone: (message: string, press: number) => Promise<void> | void;
}) {
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [idempotencyKey] = useState(() => crypto.randomUUID());
  const acts = row.acts ?? [];
  const later = acts.slice(acts.findIndex((item) => item.grn === act.grn) + 1).find((item) => num(item.quantity) > 0);
  const taken = round2(num(act.quantity) - onStock);
  const sources = act.sources ?? [];
  const blocked = sources.length ? "Это акт перевода ошибочного прихода в ГП — его отменяют в карточке партии на складе (списанная целиком — с отметкой «показывать нулевые»): «В готовую продукцию…» → «Отменить перевод»"
    : later ? `После этого акта есть приёмка ${later.grn} — сначала откатите её`
    : taken > 0 ? takenReason(act.taken !== undefined ? num(act.taken) : taken, num(act.shipped), row.unit) : "";

  async function submit() {
    if (busy || blocked || !reason.trim()) return;
    leaveButton();
    setBusy(true); setError("");
    const press = nextPress();
    try {
      const result = await intakeApi.rollbackAct(act.grn, reason.trim(), idempotencyKey);
      await onDone(`Приёмка откатена: ${result.grn} · ${result.quantity} шт снова в производстве`, press);
    } catch (failure) { setError(failureText(failure, "Откат приёмки не выполнен")); }
    finally { setBusy(false); }
  }

  const leave = () => { if (!busy) close(); };
  return <PageWindow label={`Акт приёмки ${act.grn}`} close={leave} size="m" dirty={!busy && reason.trim() !== ""}>
    <section className="panel intake-window pack-window intake-act">
      <WindowHead title={`Акт приёмки ${act.grn}`} close={leave}><ActState act={act} /></WindowHead>
      {error && <div className="error-banner" role="alert">{error}</div>}
      <div className="pack-body">
      <dl className="intake-act-facts">
        <div><dt>КБ</dt><dd>{row.project} {row.item_index}</dd></div>
        <div className="wide"><dt>Наименование</dt><dd>{row.name}</dd></div>
        <div><dt>Принято по акту</dt><dd>{formatNumber(num(act.quantity))} {row.unit}</dd></div>
        <div><dt>Дата приёмки</dt><dd>{formatDay(act.received_at)}</dd></div>
        <div><dt>Место хранения</dt><dd>{act.location || "—"}</dd></div>
        <div><dt>Принял</dt><dd>{act.actor || "—"}</dd></div>
        <div><dt>Сдано цехом по заданиям</dt><dd>{formatNumber(num(row.delivered))} {row.unit}</dd></div>
        <div className="wide"><dt>ОТК</dt><dd><OtkFactsText row={row} /></dd></div>
        {sources.length > 0 && <div className="wide"><dt>Из партий склада (ошибочный приход)</dt><dd>
          {sources.map((item) => `${item.grn}${item.series ? ` · партия ${item.series}` : ""} — ${formatNumber(num(item.quantity))}`).join("; ")}</dd></div>}
      </dl>
      {blocked && <div className="warning-inline" role="status">{blocked}</div>}
      <label className="intake-act-reason">Причина<textarea aria-label={`Причина отката ${act.grn}`} required rows={2} maxLength={2000}
        placeholder="например: приняли больше, чем сдал цех" value={reason} onChange={(event) => setReason(event.target.value)} /></label>
      </div>
      <div className="pack-foot">
        <button type="button" className="secondary" data-window-close="" disabled={busy} onClick={leave}>Отмена</button>
        <button type="button" className="danger" disabled={busy || Boolean(blocked) || !reason.trim()} onClick={() => void submit()}>
          {busy ? "Откатываем…" : `Откатить приёмку · ${formatNumber(num(act.quantity))} ${row.unit}`}</button>
      </div>
    </section>
  </PageWindow>;
}
