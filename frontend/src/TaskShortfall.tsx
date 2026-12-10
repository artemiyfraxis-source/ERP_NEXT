import { useState } from "react";
import { failureText } from "./api";
import { formatNumber } from "./format";
import { PageWindow } from "./PageWindow";
import { productionShortApi, reworkRows, taskShortfall, type ShortOperation, type ShortTask, type StageDefect } from "./productionShortApi";
import "./productionQueue.css";
import "./taskShortfall.css";

type Refresh = (result?: unknown) => Promise<void>;

const pieces = (value: number | string) => `${formatNumber(value)} шт`;

/** «Выполнено с недостачей» (обход 08.12, PB-2a): окно называет число — сколько изделий финальный этап не сдал
 *  годными — и брак без решения; задание закрывается только с этим числом (сервер сверяет его, иначе 409). */
export function ShortCloseWindow({ task, close, refresh }: { task: ShortTask; close: () => void; refresh: Refresh }) {
  const { good, short, undecided } = taskShortfall(task);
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
      {undecided.length > 0 && <p className="warning-inline">Брак без решения: {undecided.join(", ")} — останется в списке ОТК.</p>}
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

/** «Сдать после доработки»: брак с решением «Доработка» — снова годные того же этапа, не больше оставшегося. */
function ReworkWindow({ defect, operation, operatorId, close, refresh }: {
  defect: StageDefect; operation: ShortOperation; operatorId?: string; close: () => void; refresh: Refresh;
}) {
  const left = Number(defect.rework_left);
  const [quantity, setQuantity] = useState(String(left));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const value = Number(quantity);
  const problem = quantity.trim() === "" || !Number.isInteger(value) || value < 1 ? "Целое число штук, не меньше 1"
    : value > left ? `Доработать можно не больше ${pieces(left)}` : "";
  async function submit() {
    setBusy(true);
    setError("");
    try {
      const result = await productionShortApi.rework(defect.id, defect.version, value, operatorId);
      close();
      await refresh(result);
    } catch (reason) {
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
      <label className="short-field">Доработано, шт
        <input type="number" name="rework-quantity" min={1} max={left} step={1} inputMode="numeric" autoComplete="off"
          value={quantity} aria-invalid={Boolean(problem)} aria-describedby="rework-problem"
          onChange={(event) => setQuantity(event.target.value)} /></label>
      {problem && <small id="rework-problem" className="short-problem">{problem}</small>}
      {error && <div className="error-banner" role="alert">{error}</div>}
      <div className="win-foot">
        <button type="button" className="secondary" disabled={busy} onClick={close}>Отмена</button>
        <button type="button" className="primary" disabled={busy || Boolean(problem)} onClick={() => void submit()}>
          {busy ? "Сдаю…" : `Сдать ${problem ? "" : pieces(value)}`.trim()}
        </button>
      </div>
    </div>
  </PageWindow>;
}

/** Брак на доработке по заданию: строка на запись с её действием. Пусто — ничего не показывается. */
export function ReworkList({ task, canAct, refresh }: { task: ShortTask; canAct: boolean; refresh: Refresh }) {
  const rows = reworkRows(task);
  const [open, setOpen] = useState<{ defect: StageDefect; operation: ShortOperation } | null>(null);
  if (!rows.length) return null;
  return <section className="short-rework" aria-label="Брак на доработке">
    <h3>Брак на доработке</h3>
    <table className="short-rework-table">
      <thead><tr><th>Брак</th><th>Этап</th><th className="num">Брак, шт</th><th className="num">Доработано</th><th className="num">Осталось</th><th /></tr></thead>
      <tbody>{rows.map(({ defect, operation }) => <tr key={defect.id}>
        <td><b>{defect.number}</b></td>
        <td>{operation.position} «{operation.stage}»</td>
        <td className="num tabular">{formatNumber(defect.quantity)}</td>
        <td className="num tabular">{formatNumber(defect.reworked)}</td>
        <td className="num tabular">{formatNumber(defect.rework_left)}</td>
        <td>{canAct && <button type="button" className="secondary small" onClick={() => setOpen({ defect, operation })}>Сдать после доработки…</button>}</td>
      </tr>)}</tbody>
    </table>
    {open && <ReworkWindow defect={open.defect} operation={open.operation}
      operatorId={open.operation.operator_ids.includes(open.defect.operator_id) ? open.defect.operator_id : undefined}
      close={() => setOpen(null)} refresh={refresh} />}
  </section>;
}
