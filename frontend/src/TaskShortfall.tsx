import { Fragment, useRef, useState } from "react";
import { ApiError, failureText } from "./api";
import { CountStepper } from "./CountStepper";
import { parseDecimal } from "./decimalInput";
import { formatMoment, formatNumber } from "./format";
import { PageWindow } from "./PageWindow";
import {
  decisionWord, handInRows, handInState, productionShortApi, reworkRows, shortfallDefects, taskShortfall,
  type ReworkHandIn, type ShortOperation, type ShortTask, type StageDefect,
} from "./productionShortApi";
import "./productionQueue.css";
import "./taskShortfall.css";

type Refresh = (result?: unknown) => Promise<void>;

const pieces = (value: number | string) => `${formatNumber(value)} шт`;

/** «Выполнено с недостачей» (обход 08.12, PB-2a): окно называет число — сколько изделий финальный этап не сдал
 *  годными, — почему (записи брака за недостачей с решением) и что будет с КБ; задание закрывается только с этим числом
 *  (сервер сверяет его, иначе 409). Недостача возвращается в «остаток к запуску» КБ (ревью #1344). */
export function ShortCloseWindow({ task, close, refresh }: { task: ShortTask; close: () => void; refresh: Refresh }) {
  const { good, short } = taskShortfall(task);
  const why = shortfallDefects(task);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit() {
    setBusy(true);
    setError("");
    try {
      const result = await productionShortApi.closeShort(task.id, task.version, short);
      close();
      await refresh(result);
    } catch (reason) {
      setError(failureText(reason, "Задание не закрыто"));
      await refresh();
    } finally {
      setBusy(false);
    }
  }
  return <PageWindow label="Выполнено с недостачей" width={560} close={() => { if (!busy) close(); }}>
    <div className="panel short-window">
      <div className="manual-stock-head"><div><h2>Выполнено с недостачей</h2><small>{task.number} · {task.item}</small></div>
        <button type="button" className="win-x" aria-label="Закрыть окно" onClick={close}>×</button></div>
      <dl className="short-facts">
        <dt>Тираж</dt><dd className="tabular">{pieces(task.quantity)}</dd>
        <dt>Сдано годными</dt><dd className="tabular">{pieces(good)}</dd>
        <dt>Недостача</dt><dd className="tabular short-number">{pieces(short)}</dd>
      </dl>
      {why.length > 0 && <table className="short-rework-table short-why" aria-label="Брак за недостачей">
        <thead><tr><th>Брак</th><th>Этап</th><th className="num">Шт</th><th>Решение</th></tr></thead>
        <tbody>{why.map(({ defect, operation, pieces: count }) => <tr key={defect.id}>
          <td><b>{defect.number}</b></td>
          <td>{operation.position} «{operation.stage}»</td>
          <td className="num tabular">{formatNumber(count)}</td>
          <td>{decisionWord(defect)}</td>
        </tr>)}</tbody>
      </table>}
      <p className="short-consequence">КБ недополучит {pieces(short)}. Их можно запустить отдельным заданием: остаток к запуску КБ вырастет на {pieces(short)}.</p>
      {error && <div className="error-banner" role="alert">{error}</div>}
      <div className="win-foot">
        <button type="button" className="secondary" disabled={busy} onClick={close}>Отмена</button>
        <button type="button" className="primary" disabled={busy || short <= 0 || good <= 0} onClick={() => void submit()}>
          {busy ? "Отмечаю…" : `Отметить «Выполнено» — недостача ${pieces(short)}`}
        </button>
      </div>
    </div>
  </PageWindow>;
}

/** «Сдать после доработки»: брак с решением «Доработка» — снова годные того же этапа, не больше оставшегося. Число —
 *  общим счётчиком «−» / «+» окна «Сдать работу» (`CountStepper`: текстовое поле, целые штуки). Ключ повтора
 *  живёт до определённого ответа сервера: потерянный ответ и повторное «Сдать» не сдают второй раз. */
function ReworkWindow({ defect, operation, operatorId, close, refresh }: {
  defect: StageDefect; operation: ShortOperation; operatorId?: string; close: () => void; refresh: Refresh;
}) {
  const left = Number(defect.rework_left);
  const [quantity, setQuantity] = useState(String(left));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const key = useRef(crypto.randomUUID());
  const value = parseDecimal(quantity);
  const problem = value === null || !Number.isInteger(value) || value < 1 ? "Целое число штук, не меньше 1"
    : value > left ? `Доработать можно не больше ${pieces(left)}` : "";
  async function submit() {
    if (value === null || problem) return;
    setBusy(true);
    setError("");
    try {
      const result = await productionShortApi.rework(defect.id, defect.version, value, key.current, operatorId);
      close();
      await refresh(result);
    } catch (reason) {
      // Сервер ответил отказом — следующее «Сдать» уже новая сдача; нет ответа (сеть, 5xx) — тот же ключ.
      if (reason instanceof ApiError && reason.status < 500) key.current = crypto.randomUUID();
      setError(failureText(reason, "Не сдано"));
      await refresh();
    } finally {
      setBusy(false);
    }
  }
  return <PageWindow label="Сдать после доработки" width={520} close={() => { if (!busy) close(); }}>
    <div className="panel short-window">
      <div className="manual-stock-head"><div><h2>Сдать после доработки</h2>
        <small>Брак {defect.number} · этап {operation.position} «{operation.stage}»</small></div>
        <button type="button" className="win-x" aria-label="Закрыть окно" onClick={close}>×</button></div>
      <dl className="short-facts">
        <dt>Брак</dt><dd className="tabular">{pieces(defect.quantity)}</dd>
        <dt>Уже доработано</dt><dd className="tabular">{pieces(defect.reworked)}</dd>
      </dl>
      <div className="short-field">
        <CountStepper label="Доработано, шт" aria="Доработано, шт" stepLabel="Доработано" name="rework-quantity" value={quantity}
          floor={1} max={left} busy={busy} invalid={Boolean(problem)} describedBy={problem ? "rework-problem" : undefined}
          onChange={(next) => { setQuantity(next); setError(""); }} />
      </div>
      {problem && <small id="rework-problem" className="short-problem">{problem}</small>}
      {error && <div className="error-banner" role="alert">{error}</div>}
      <div className="win-foot">
        <button type="button" className="secondary" disabled={busy} onClick={close}>Отмена</button>
        <button type="button" className="primary" disabled={busy || Boolean(problem)} onClick={() => void submit()}>
          {busy ? "Сдаю…" : problem || value === null ? "Сдать" : `Сдать ${pieces(value)}`}
        </button>
      </div>
    </div>
  </PageWindow>;
}

/** Окно действия по браку с обязательной причиной (в журнал действий): «Отменить сдачу после доработки» и «Списать
 *  остаток доработки». Числа — в шапке окна; причина пустая — ошибка под полем, главная кнопка неактивна. */
function ReasonWindow({ title, subtitle, facts, consequence, action, busyText, placeholder, submit, close, refresh }: {
  title: string; subtitle: string; facts: Array<[string, string]>; consequence: string; action: string; busyText: string;
  placeholder: string; submit: (reason: string) => Promise<unknown>; close: () => void; refresh: Refresh;
}) {
  const [reason, setReason] = useState("");
  const [touched, setTouched] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const problem = reason.trim() ? "" : "Укажите причину — она останется в журнале действий";
  async function run() {
    setTouched(true);
    if (problem) return;
    setBusy(true);
    setError("");
    try {
      const result = await submit(reason.trim());
      close();
      await refresh(result);
    } catch (reason) {
      setError(failureText(reason, "Не сохранилось"));
      await refresh();
    } finally {
      setBusy(false);
    }
  }
  return <PageWindow label={title} width={520} close={() => { if (!busy) close(); }}>
    <div className="panel short-window">
      <div className="manual-stock-head"><div><h2>{title}</h2><small>{subtitle}</small></div>
        <button type="button" className="win-x" aria-label="Закрыть окно" onClick={close}>×</button></div>
      <dl className="short-facts">
        {facts.map(([name, value]) => <Fragment key={name}><dt>{name}</dt><dd className="tabular">{value}</dd></Fragment>)}
      </dl>
      <p className="short-consequence">{consequence}</p>
      <label className="short-reason">Причина
        <textarea name="reason" rows={2} maxLength={2000} value={reason} placeholder={placeholder}
          aria-invalid={touched && Boolean(problem)} aria-describedby={touched && problem ? "reason-problem" : undefined}
          onChange={(event) => { setReason(event.target.value); setError(""); }} />
      </label>
      {touched && problem && <small id="reason-problem" className="short-problem">{problem}</small>}
      {error && <div className="error-banner" role="alert">{error}</div>}
      <div className="win-foot">
        <button type="button" className="secondary" disabled={busy} onClick={close}>Отмена</button>
        <button type="button" className="primary" disabled={busy || (touched && Boolean(problem))} onClick={() => void run()}>
          {busy ? busyText : action}
        </button>
      </div>
    </div>
  </PageWindow>;
}

type Opened =
  | { kind: "rework"; defect: StageDefect; operation: ShortOperation }
  | { kind: "scrap"; defect: StageDefect; operation: ShortOperation }
  | { kind: "cancel"; defect: StageDefect; operation: ShortOperation; handIn: ReworkHandIn };

/** Брак на доработке по заданию: строка на запись с её действиями («Сдать после доработки…», «Списать остаток
 *  доработки…»), ниже — сдачи после доработки, у каждой в строке «Отменить сдачу…» (пока коробку никто не взял и не
 *  проверял) или почему уже нельзя. Пусто — ничего не показывается. */
export function ReworkList({ task, canAct, refresh, names = {} }: {
  task: ShortTask; canAct: boolean; refresh: Refresh; names?: Record<string, string>;
}) {
  const rows = reworkRows(task);
  const handIns = handInRows(task);
  const [open, setOpen] = useState<Opened | null>(null);
  if (!rows.length && !handIns.length) return null;
  const stage = (operation: ShortOperation) => `${operation.position} «${operation.stage}»`;
  return <section className="short-rework" aria-label="Брак на доработке">
    {rows.length > 0 && <>
      <h3>Брак на доработке</h3>
      <table className="short-rework-table" aria-label="Брак на доработке">
        <thead><tr><th>Брак</th><th>Этап</th><th className="num">Брак, шт</th><th className="num">Доработано</th><th className="num">Осталось</th><th>Действия</th></tr></thead>
        <tbody>{rows.map(({ defect, operation }) => <tr key={defect.id}>
          <td><b>{defect.number}</b></td>
          <td>{stage(operation)}</td>
          <td className="num tabular">{formatNumber(defect.quantity)}</td>
          <td className="num tabular">{formatNumber(defect.reworked)}</td>
          <td className="num tabular">{formatNumber(defect.rework_left)}</td>
          <td>{canAct && <div className="short-actions">
            <button type="button" className="secondary small" onClick={() => setOpen({ kind: "rework", defect, operation })}>Сдать после доработки…</button>
            <button type="button" className="secondary small" onClick={() => setOpen({ kind: "scrap", defect, operation })}>Списать остаток доработки…</button>
          </div>}</td>
        </tr>)}</tbody>
      </table>
    </>}
    {handIns.length > 0 && <>
      <h3>Сдано после доработки</h3>
      <table className="short-rework-table" aria-label="Сдано после доработки">
        <thead><tr><th>Брак</th><th>Этап</th><th>Коробка</th><th className="num">Шт</th><th>Сдал</th><th>Когда</th><th>Действия</th></tr></thead>
        <tbody>{handIns.map(({ defect, operation, handIn }) => <tr key={handIn.output_id}>
          <td><b>{defect.number}</b></td>
          <td>{stage(operation)}</td>
          <td className="tabular">{handIn.box}</td>
          <td className="num tabular">{formatNumber(handIn.good)}</td>
          <td>{names[handIn.operator_id] ?? "—"}</td>
          <td className="tabular">{formatMoment(handIn.at)}</td>
          <td>{handIn.cancellable
            ? canAct && <button type="button" className="secondary small" onClick={() => setOpen({ kind: "cancel", defect, operation, handIn })}>Отменить сдачу…</button>
            : <span className="short-muted">{handInState(defect, handIn)}</span>}</td>
        </tr>)}</tbody>
      </table>
    </>}
    {open?.kind === "rework" && <ReworkWindow defect={open.defect} operation={open.operation}
      operatorId={open.operation.operator_ids.includes(open.defect.operator_id) ? open.defect.operator_id : undefined}
      close={() => setOpen(null)} refresh={refresh} />}
    {open?.kind === "scrap" && <ReasonWindow
      title="Списать остаток доработки" subtitle={`Брак ${open.defect.number} · этап ${stage(open.operation)}`}
      facts={[["Брак", pieces(open.defect.quantity)], ["Доработано", pieces(open.defect.reworked)], ["Списать", pieces(open.defect.rework_left)]]}
      consequence={`Остаток ${pieces(open.defect.rework_left)} по браку ${open.defect.number} станет «Списание»: этапы дальше перестанут его ждать.`}
      action={`Списать ${pieces(open.defect.rework_left)}`} busyText="Списываю…" placeholder="Например: при доработке порвали жилу"
      submit={(reason) => productionShortApi.scrapRest(open.defect.id, open.defect.version, reason)}
      close={() => setOpen(null)} refresh={refresh} />}
    {open?.kind === "cancel" && <ReasonWindow
      title="Отменить сдачу после доработки" subtitle={`Брак ${open.defect.number} · этап ${stage(open.operation)} · коробка ${open.handIn.box}`}
      facts={[["Сдано после доработки", pieces(open.handIn.good)], ["Осталось доработать сейчас", pieces(open.defect.rework_left)],
        ["После отмены осталось доработать", pieces(Number(open.defect.rework_left) + Number(open.handIn.good))]]}
      consequence={`Коробка ${open.handIn.box} удаляется, ${pieces(open.handIn.good)} снова ждут доработки по браку ${open.defect.number}.`}
      action={`Отменить сдачу ${pieces(open.handIn.good)}`} busyText="Отменяю…" placeholder="Например: сдали 1 шт, а доработано 0"
      submit={(reason) => productionShortApi.cancelRework(open.handIn.output_id, open.defect.version, reason)}
      close={() => setOpen(null)} refresh={refresh} />}
  </section>;
}
