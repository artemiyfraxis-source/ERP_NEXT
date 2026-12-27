import { useState, type ReactNode } from "react";
import { PageWindow, type PageWindowSize } from "./PageWindow";
import "./projectWindow.css";

/* Окно правки по стандарту прохода 09.12.2026 (PRINCIPLES.md §3, макет manager 06 «Изменить тираж»): шапка с названием и ×,
   тело, закреплённая строка действий — опасное слева красным, «Отмена» и одна главная кнопка справа. Esc и × закрывают;
   если что-то введено — сначала спрашивают в самом окне (окна поверх окна нет). */


/** Один текст вопроса «закрыть без сохранения?» для всех окон правки (и меню статуса). */
export const UNSAVED_QUESTION = "Закрыть без сохранения? Введённое пропадёт.";

export function ProjectWindow({ title, label, size = "s", dirty = false, busy = false, close, primary, danger, confirming, children, onSubmit }: {
  title: ReactNode;
  /** Имя окна для чтения с экрана (без разметки). */
  label: string;
  /** Вид окна (PageWindow): s — одна колонка, m — две, l — три или форма с небольшой таблицей, table — выбор строк таблицей (ГРН). */
  size?: PageWindowSize;
  /** Введено и не сохранено: закрытие спрашивает. */
  dirty?: boolean;
  busy?: boolean;
  close: () => void;
  /** Главная кнопка: глагол с числом; `disabled` — с причиной в `hint`; `danger` — красная (необратимое: «Отменить проект 713К.4»).
   *  Нет главной кнопки — действия живут в строках таблицы окна (выбор ГРН); внизу остаётся только «опасное» слева. */
  primary?: { label: string; disabled?: boolean; hint?: string; danger?: boolean };
  /** Слева в строке действий. Красная кнопка опасного действия — вместе с `confirming`: нажатие открывает подтверждение. */
  danger?: ReactNode;
  /** Подтверждение опасного действия в самой строке действий (окна поверх окна нет): что произойдёт, «Вернуться», красный глагол. */
  confirming?: { text: string; verb: string; run: () => void; back: () => void } | null;
  children: ReactNode;
  onSubmit: () => void;
}) {
  const [asking, setAsking] = useState(false);
  const requestClose = () => {
    if (busy) return;
    if (confirming) { confirming.back(); return; }
    // Вопрос уже задан: ещё один Esc / × закрытием не считается — окно остаётся с вопросом (как меню статуса).
    if (asking) return;
    if (dirty) { setAsking(true); return; }
    close();
  };
  // Курсор — в поле с `data-autofocus` (мышь и клавиатура; на планшете — на окне). `autoFocus` здесь не работает: PageWindow
  // после него ставит фокус на само окно (PRJ-16).
  return <PageWindow label={label} size={size} close={requestClose} initialFocus="[data-autofocus]">
    <form className="pw-form" noValidate onSubmit={(event) => { event.preventDefault(); if (!busy && !confirming && !asking && primary && !primary.disabled) onSubmit(); }}>
      <header className="pw-head">
        <h2>{title}</h2>
        <button type="button" className="pw-close" aria-label="Закрыть окно" disabled={busy} onClick={requestClose}>×</button>
      </header>
      <div className="pw-body">{children}</div>
      {confirming
        ? <footer className="pw-foot pw-ask" role="alert">
          <span>{confirming.text}</span>
          <span className="pw-foot-end">
            <button type="button" className="secondary" autoFocus disabled={busy} onClick={confirming.back}>Вернуться</button>
            <button type="button" className="primary danger" disabled={busy} onClick={confirming.run}>{confirming.verb}</button>
          </span>
        </footer>
        : asking
        ? <footer className="pw-foot pw-ask" role="alert">
          <span>{UNSAVED_QUESTION}</span>
          <span className="pw-foot-end">
            <button type="button" className="secondary" autoFocus onClick={() => setAsking(false)}>Вернуться к правке</button>
            <button type="button" className="danger" onClick={close}>Закрыть без сохранения</button>
          </span>
        </footer>
        : (primary || danger) && <footer className="pw-foot">
          {danger && <span className="pw-foot-start">{danger}</span>}
          {primary && <span className="pw-foot-end">
            {primary.hint && primary.disabled && <span className="pw-hint">{primary.hint}</span>}
            <button type="button" className="secondary" disabled={busy} onClick={requestClose}>Отмена</button>
            <button type="submit" className={primary.danger ? "primary danger" : "primary"} disabled={busy || primary.disabled}>{primary.label}</button>
          </span>}
        </footer>}
    </form>
  </PageWindow>;
}
