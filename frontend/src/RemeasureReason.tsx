import { useEffect, useRef } from "react";
import { ApiError } from "./api";
import { useHandTyped } from "./vnaScan";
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

/** Слова формы: чем она озаглавлена, что спрашивает и что сделает; по умолчанию — повторный замер изделия. `once` — сделать это можно один
 *  раз: Enter в поле не отвечает (сканер печатает код и Enter), только кнопка. */
export interface RemeasureWords { title: string; label: string; submit: string; presets: ReadonlyArray<{ label: string; text: string }>; once?: boolean }
const REMEASURE_WORDS: RemeasureWords = { title: "Повторное измерение", label: "Причина повторного измерения", submit: "Измерить заново", presets: REMEASURE_PRESETS };

/** Отказ сервера «повторное измерение — только с причиной» (код `remeasure_reason`): клиент не всегда знает заранее,
 *  что объект уже измерен (замер из другого сеанса, загрузка файла) — по этому отказу открывается форма причины. */
export function isRemeasureRefusal(error: unknown): boolean {
  if (!(error instanceof ApiError) || typeof error.detail !== "object" || error.detail === null) return false;
  return (error.detail as { code?: unknown }).code === "remeasure_reason";
}

/** Кнопки частых причин (≥ 44 px) — общие для формы стенда и окна загрузки замера ОТК. */
export function RemeasurePresets({ reason, onPick, presets = REMEASURE_PRESETS }: {
  reason: string; onPick: (text: string) => void; presets?: RemeasureWords["presets"];
}) {
  return <div className="vna-remeasure-presets" role="group" aria-label="Частые причины">
    {presets.map((preset) => <button type="button" key={preset.text} className="vna-remeasure-chip" title={preset.text}
      aria-pressed={reason.trim() === preset.text} onClick={() => onPick(preset.text)}>{preset.label}</button>)}
  </div>;
}

export function RemeasureReasonForm({ reason, onReason, onSubmit, onCancel, busy = false, disabled = false, second = false, words = REMEASURE_WORDS }: {
  reason: string;
  onReason: (text: string) => void;
  onSubmit: () => void;
  /** «Отмена» и Esc: форма закрывается, замер не запускается; окно под ней остаётся (слой `data-esc-layer`). */
  onCancel: () => void;
  busy?: boolean;
  /** Прибор не готов: кнопка неактивна, текст причины сохраняется. */
  disabled?: boolean;
  /** Главная клавиша сейчас другая (на экране она одна) — кнопка формы второстепенная. */
  second?: boolean;
  words?: RemeasureWords;
}) {
  const input = useRef<HTMLInputElement>(null);
  const typed = useHandTyped(reason, onReason);
  useEffect(() => { input.current?.focus(); }, []);
  // `data-esc-layer` + stopPropagation: первый Esc закрывает только форму, окно изделия ОТК (PageWindow) — второй.
  return <form className="vna-remeasure" aria-label={words.title} data-esc-layer=""
    onSubmit={(event) => { event.preventDefault(); if (reason.trim() && !busy && !disabled) onSubmit(); }}
    onKeyDown={(event) => {
      if (typed.fromScanner(event)) return;   // код этикетки — не причина, а его Enter — не «измерить»
      if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); onCancel(); }
      if (event.key === "Enter" && words.once && event.target === input.current) event.preventDefault();
    }}>
    <RemeasurePresets reason={reason} presets={words.presets} onPick={(text) => { typed.answered(); onReason(text); input.current?.focus(); }} />
    <div className="vna-remeasure-row">
      <label>{words.label}
        <input ref={input} name="remeasure-reason" value={reason} maxLength={500} autoComplete="off" required
          placeholder="Своими словами" onChange={(event) => onReason(event.target.value)} />
      </label>
      <button type="submit" className={`${second ? "secondary" : "primary"} vna-remeasure-go`} disabled={busy || disabled || !reason.trim()}>{words.submit}</button>
      <button type="button" className="secondary vna-remeasure-cancel" onClick={onCancel}>Отмена</button>
    </div>
    {typed.refused && <p className="tone-warn vna-remeasure-scan" role="alert">Скан не принят: причину выбирают или пишут словами.</p>}
  </form>;
}
