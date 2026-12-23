import { useEffect, useRef } from "react";
import { ApiError } from "./api";
import "./RemeasureReason.css";

/* «Измерить заново» (СТО ФРАК-002 п. 12.4.1, 0258): повторное измерение — только при неправильном подключении ИУ и по
   решению контролёра; причину фиксируют в ERP. Одна форма для пульта ВАЦ и панели ВАЦ в окне изделия ОТК. */

/** Частые причины из п. 12.4.1: короткая надпись на крупной кнопке (планшет, перчатки, один ряд) и полный текст, который
 *  кнопка кладёт в поле. Контролёр может написать свою. */
export const REMEASURE_PRESETS: ReadonlyArray<{ label: string; text: string }> = [
  { label: "Затяжка", text: "Момент затяжки не соответствует" },
  { label: "Загрязнение", text: "Загрязнение соединителей" },
  { label: "Переход", text: "Применён не тот переход" },
];

/** Отказ сервера «повторное измерение — только с причиной» (код `remeasure_reason`): клиент не всегда знает заранее,
 *  что объект уже измерен (замер из другого сеанса, загрузка файла) — по этому отказу открывается форма причины. */
export function isRemeasureRefusal(error: unknown): boolean {
  if (!(error instanceof ApiError) || typeof error.detail !== "object" || error.detail === null) return false;
  return (error.detail as { code?: unknown }).code === "remeasure_reason";
}

/** Кнопки частых причин (≥ 44 px) — общие для формы стенда и окна загрузки замера ОТК. */
export function RemeasurePresets({ reason, onPick }: { reason: string; onPick: (text: string) => void }) {
  return <div className="vna-remeasure-presets" role="group" aria-label="Частые причины">
    {REMEASURE_PRESETS.map((preset) => <button type="button" key={preset.text} className="vna-remeasure-chip" title={preset.text}
      aria-pressed={reason.trim() === preset.text} onClick={() => onPick(preset.text)}>{preset.label}</button>)}
  </div>;
}

export function RemeasureReasonForm({ reason, onReason, onSubmit, onCancel, busy = false, disabled = false, second = false }: {
  reason: string;
  onReason: (text: string) => void;
  onSubmit: () => void;
  /** «Отмена» и Esc: форма закрывается, замер не запускается; окно под ней остаётся (слой `data-esc-layer`). */
  onCancel: () => void;
  busy?: boolean;
  /** Прибор не готов: кнопка неактивна, текст причины сохраняется. */
  disabled?: boolean;
  /** Главная клавиша сейчас другая (на экране она одна) — «Измерить заново» второстепенная. */
  second?: boolean;
}) {
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => { input.current?.focus(); }, []);
  // `data-esc-layer` + stopPropagation: первый Esc закрывает только форму, окно изделия ОТК (PageWindow) — второй.
  return <form className="vna-remeasure" aria-label="Повторное измерение" data-esc-layer=""
    onSubmit={(event) => { event.preventDefault(); if (reason.trim() && !busy && !disabled) onSubmit(); }}
    onKeyDown={(event) => { if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); onCancel(); } }}>
    <RemeasurePresets reason={reason} onPick={(text) => { onReason(text); input.current?.focus(); }} />
    <div className="vna-remeasure-row">
      <label>Причина повторного измерения
        <input ref={input} name="remeasure-reason" value={reason} maxLength={500} autoComplete="off" required
          placeholder="Своими словами" onChange={(event) => onReason(event.target.value)} />
      </label>
      <button type="submit" className={`${second ? "secondary" : "primary"} vna-remeasure-go`} disabled={busy || disabled || !reason.trim()}>Измерить заново</button>
      <button type="button" className="secondary vna-remeasure-cancel" onClick={onCancel}>Отмена</button>
    </div>
  </form>;
}
