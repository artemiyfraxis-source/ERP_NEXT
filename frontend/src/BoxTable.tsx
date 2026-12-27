import { fmt, type BoxDraft, type BoxesState, type PackItem } from "./boxLayout";
import { round2 } from "./intakeStages";
import "./packWindow.css";

const KINDS = ["Короб", "Пакет"];

/** Места отправки: строка — место, отказ и вопрос — под своим полем. На телефоне место — карточка с подписями. */
export function BoxTable({ boxes, items, state, first = 0, onChange, onRemove }: {
  boxes: BoxDraft[]; items: PackItem[]; state: BoxesState;
  /** Сколько мест у отправки уже есть: нумерация продолжается. */
  first?: number;
  /** `q` — только изменённое количество (`changeBox`). */
  onChange: (at: number, patch: Partial<BoxDraft>) => void; onRemove: (at: number) => void;
}) {
  return <div className="table-scroll pack-scroll"><table className="pack-table pack-boxes">
    <thead><tr><th>Место</th>{items.map((item) => <th key={item.index} className="num" title={item.name}>{item.index}, {item.unit || "шт"}</th>)}
      <th>Вид упаковки</th><th>Габариты ШхДхВ, см</th><th className="num">Нетто, кг</th><th className="num">Брутто, кг</th><th>Пломба №</th><th aria-label="Действия" /></tr></thead>
    <tbody>{boxes.map((box, at) => {
      const place = first + at + 1, weights = state.weights[at];
      const text = (key: "dims" | "seal", label: string, placeholder: string) => <input className="pack-input" aria-label={`${label}, место ${place}`} placeholder={placeholder} value={box[key]}
        autoComplete="off" onChange={(event) => onChange(at, { [key]: event.target.value })} />;
      const number = (label: string, value: string, problem: string, change: (text: string) => void, warning = "") => <>
        <input className={`pack-input pack-number${problem ? " invalid" : warning ? " doubt" : ""}`} inputMode="decimal" autoComplete="off" aria-label={label} aria-invalid={problem ? true : undefined}
          value={value} onChange={(event) => change(event.target.value)} />
        {problem ? <small className="tone-danger pack-note" role="alert">{problem}</small> : warning && <small className="tone-warn pack-note">{warning}</small>}</>;
      return <tr key={at}>
        <td className="pack-place"><strong>Место {place}</strong></td>
        {items.map((item) => <td key={item.index} className="num" data-label={`${item.index}, ${item.unit || "шт"}`}>
          {number(`${item.index} в месте ${place}`, box.q[item.index] ?? "", state.quantities[at][item.index] ?? "", (value) => onChange(at, { q: { [item.index]: value } }))}</td>)}
        <td data-label="Вид упаковки"><select className="pack-input" aria-label={`Вид упаковки, место ${place}`} value={box.kind} onChange={(event) => onChange(at, { kind: event.target.value })}>
          {[...new Set([...KINDS, box.kind])].map((kind) => <option key={kind} value={kind}>{kind}</option>)}</select></td>
        <td data-label="Габариты ШхДхВ, см">{text("dims", "Габариты", "30х30х30")}</td>
        <td className="num" data-label="Нетто, кг">{number(`Нетто, место ${place}`, box.net, weights.net, (net) => onChange(at, { net }))}</td>
        <td className="num" data-label="Брутто, кг">{number(`Брутто, место ${place}`, box.gross, weights.gross, (gross) => onChange(at, { gross }), weights.low ? "меньше нетто — проверьте" : "")}</td>
        <td data-label="Пломба №">{text("seal", "Пломба", "—")}</td>
        <td className="pack-remove">{boxes.length > 1 && <button type="button" className="secondary small" aria-label={`Убрать место ${place}`} onClick={() => onRemove(at)}>Убрать</button>}</td>
      </tr>;
    })}</tbody>
  </table></div>;
}

/** «Разложено: КБ1 5 из 5» — сошлось ли упакованное с местами. */
export function LaidLine({ state }: { state: BoxesState }) {
  if (!state.laid.length) return null;
  const fits = !state.empty.length && state.laid.every((item) => item.got === round2(item.qty));
  return <p className={`pack-laid ${state.ok ? "tone-ok" : fits ? "muted" : "tone-warn"}`} role="status">{state.ok ? "✓ " : ""}Разложено: {state.laid.map((item) => `${item.index} ${fmt(item.got)} из ${fmt(item.qty)}`).join(" · ")}
    {state.empty.length > 0 && ` · пустое место: ${state.empty.join(", ")}`}</p>;
}
