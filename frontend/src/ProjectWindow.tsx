import { useState, type ReactNode } from "react";
import { PageWindow } from "./PageWindow";
import "./projectWindow.css";

/* Окно правки по стандарту прохода 09.12.2026 (PRINCIPLES.md §3, макет manager 06 «Изменить тираж»): шапка с названием и ×,
   тело, закреплённая строка действий — опасное слева красным, «Отмена» и одна главная кнопка справа. Esc и × закрывают;
   если что-то введено — сначала спрашивают в самом окне (окна поверх окна нет). */

export const WINDOW_WIDTHS = { narrow: 560, wide: 960, full: 1280 } as const;

export function ProjectWindow({ title, label, width = "narrow", dirty = false, busy = false, close, primary, danger, children, onSubmit }: {
  title: ReactNode;
  /** Имя окна для чтения с экрана (без разметки). */
  label: string;
  width?: keyof typeof WINDOW_WIDTHS;
  /** Введено и не сохранено: закрытие спрашивает. */
  dirty?: boolean;
  busy?: boolean;
  close: () => void;
  /** Главная кнопка: глагол с числом; `disabled` — с причиной в `hint`. */
  primary: { label: string; disabled?: boolean; hint?: string };
  danger?: ReactNode;
  children: ReactNode;
  onSubmit: () => void;
}) {
  const [asking, setAsking] = useState(false);
  const requestClose = () => {
    if (busy) return;
    if (dirty && !asking) { setAsking(true); return; }
    close();
  };
  return <PageWindow label={label} width={WINDOW_WIDTHS[width]} close={requestClose}>
    <form className="pw-form" noValidate onSubmit={(event) => { event.preventDefault(); if (!busy && !primary.disabled) onSubmit(); }}>
      <header className="pw-head">
        <h2>{title}</h2>
        <button type="button" className="pw-close" aria-label="Закрыть окно" disabled={busy} onClick={requestClose}>×</button>
      </header>
      <div className="pw-body">{children}</div>
      {asking
        ? <footer className="pw-foot pw-ask" role="alert">
          <span>Закрыть без сохранения? Введённое пропадёт.</span>
          <span className="pw-foot-end">
            <button type="button" className="secondary" autoFocus onClick={() => setAsking(false)}>Вернуться к правке</button>
            <button type="button" className="danger" onClick={close}>Закрыть без сохранения</button>
          </span>
        </footer>
        : <footer className="pw-foot">
          {danger && <span className="pw-foot-start">{danger}</span>}
          <span className="pw-foot-end">
            {primary.hint && primary.disabled && <span className="pw-hint">{primary.hint}</span>}
            <button type="button" className="secondary" disabled={busy} onClick={requestClose}>Отмена</button>
            <button type="submit" className="primary" disabled={busy || primary.disabled}>{primary.label}</button>
          </span>
        </footer>}
    </form>
  </PageWindow>;
}
