import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { PageWindow } from "./PageWindow";

export interface ConfirmQuestion {
  /** Вопрос заголовком: «Отгрузить 614К.1?». */
  title: string;
  /** Что произойдёт и чего не вернуть. */
  text?: ReactNode;
  /** Кнопка действия — глаголом: «Отгрузить 30 шт», не «ОК» и не «Да». */
  action: string;
  /** Красная кнопка действия: удаление, отмена, списание. По умолчанию — обычная. */
  danger?: boolean;
}

/** Вопрос перед необратимым шагом окном ERP вместо `window.confirm`:
 *  `const [confirm, confirmWindow] = useConfirm();` … `if (!await confirm({ title, text, action })) return;`;
 *  `confirmWindow` экран ставит у себя. `true` — только по кнопке действия. «Отмена» (на ней фокус), Esc, закрытие экрана
 *  (и вопрос после него), второй вопрос поверх открытого — `false`. Скан сканером не ответ: вопрос стоит и говорит об
 *  этом (`PageWindow` вида `confirm`). */
export function useConfirm(): [confirm: (question: ConfirmQuestion) => Promise<boolean>, window: ReactNode] {
  const [question, setQuestion] = useState<ConfirmQuestion | null>(null);
  const answer = useRef<((yes: boolean) => void) | null>(null);
  const shown = useRef(true);
  const settle = useCallback((yes: boolean) => {
    const resolve = answer.current;
    answer.current = null;
    setQuestion(null);
    resolve?.(yes);
  }, []);
  const confirm = useCallback((next: ConfirmQuestion) => new Promise<boolean>((resolve) => {
    if (answer.current || !shown.current) { resolve(false); return; }
    answer.current = resolve;
    setQuestion(next);
  }), []);
  useEffect(() => {
    shown.current = true;
    return () => { shown.current = false; answer.current?.(false); answer.current = null; };
  }, []);
  return [confirm, question && <PageWindow label={question.title} size="confirm" close={() => settle(false)} initialFocus="[data-cancel]"><div className="panel confirm-panel">
    <h2>{question.title}</h2>
    {question.text !== undefined && <div>{question.text}</div>}
    <div className="form-actions">
      <button type="button" className="secondary" data-cancel="" onClick={() => settle(false)}>Отмена</button>
      <button type="button" className={question.danger ? "primary danger" : "primary"} onClick={() => settle(true)}>{question.action}</button>
    </div>
  </div></PageWindow>];
}
