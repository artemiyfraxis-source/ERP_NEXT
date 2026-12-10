import { parseDecimal } from "./decimalInput";
import "./productionQueue.css";

/** Целое число штук 0 или больше из поля; пусто — `empty`, иначе (дробь, минус, мусор) — null. */
export function wholePieces(text: string, empty: number | null): number | null {
  if (!text.trim()) return empty;
  const value = parseDecimal(text);
  return value !== null && Number.isInteger(value) && value >= 0 ? value : null;
}

/** Число штук крупным полем с «−» / «+» (палец в перчатке, клавиатура не нужна для ±1): «Сдать работу», «Исправить
 *  коробку», «Сдать после доработки». «−» не опускает ниже `floor`, «+» не поднимает выше `max` (не задан — без
 *  предела); набранное руками поле принимает любой текст — проверка числа у окна. */
export function CountStepper({ label, aria, value, onChange, floor, max, busy, stepLabel = label, name, invalid, describedBy }: {
  label: string;
  /** Подпись поля для чтеца экрана (`aria-label`). */
  aria: string;
  value: string;
  onChange: (value: string) => void;
  floor: number;
  max?: number;
  busy: boolean;
  /** Начало подписи кнопок «…: меньше на 1» / «…: больше на 1» (по умолчанию — `label`). */
  stepLabel?: string;
  name?: string;
  invalid?: boolean;
  describedBy?: string;
}) {
  const current = wholePieces(value, 0) ?? 0;
  const step = (delta: number) => {
    const next = Math.max(floor, current + delta);
    onChange(String(max === undefined ? next : Math.min(max, next)));
  };
  return <div className="mw-count">
    <span className="mw-count-label">{label}</span>
    <div className="mw-count-row">
      <button type="button" className="secondary mw-step" aria-label={`${stepLabel}: меньше на 1`} disabled={busy || current <= floor} onClick={() => step(-1)}>−</button>
      <input className="mw-num" name={name} aria-label={aria} type="text" inputMode="numeric" autoComplete="off" value={value}
        aria-invalid={invalid || undefined} aria-describedby={describedBy} onChange={(event) => onChange(event.target.value)} />
      <button type="button" className="secondary mw-step" aria-label={`${stepLabel}: больше на 1`} disabled={busy || (max !== undefined && current >= max)} onClick={() => step(1)}>+</button>
    </div>
  </div>;
}
