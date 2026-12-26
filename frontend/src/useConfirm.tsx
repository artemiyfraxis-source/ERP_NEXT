import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from "react";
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

/** Вопрос, на который отвечают ещё и причиной: поле под текстом вопроса. */
export interface ReasonQuestion extends ConfirmQuestion {
  reason: {
    /** Подпись поля: «Причина». */
    label: string;
    /** Меньше знаков — действие не проходит, поле говорит, скольких не хватает. */
    min: number;
    max: number;
    placeholder?: string;
    /** Набранное в прошлый раз: сервер отказал — печатать заново не нужно. */
    initial?: string;
  };
}

/** Один вопрос на экране и обещание ответа. Второй вопрос поверх открытого, вопрос после закрытия экрана и само закрытие —
 *  `refusal`. */
function useQuestion<Question, Answer>(refusal: Answer): [question: Question | null, ask: (next: Question) => Promise<Answer>, settle: (given: Answer) => void] {
  const [question, setQuestion] = useState<Question | null>(null);
  const answer = useRef<((given: Answer) => void) | null>(null);
  const shown = useRef(true);
  const settle = useCallback((given: Answer) => {
    const resolve = answer.current;
    answer.current = null;
    setQuestion(null);
    resolve?.(given);
  }, []);
  const ask = useCallback((next: Question) => new Promise<Answer>((resolve) => {
    if (answer.current || !shown.current) { resolve(refusal); return; }
    answer.current = resolve;
    setQuestion(() => next);
  }), []);
  useEffect(() => {
    shown.current = true;
    return () => { shown.current = false; answer.current?.(refusal); answer.current = null; };
  }, []);
  return [question, ask, settle];
}

/** Вопрос перед необратимым шагом окном ERP вместо `window.confirm`:
 *  `const [confirm, confirmWindow] = useConfirm();` … `if (!await confirm({ title, text, action })) return;`;
 *  `confirmWindow` экран ставит у себя. `true` — только по кнопке действия. «Отмена» (на ней фокус), Esc, закрытие экрана
 *  (и вопрос после него), второй вопрос поверх открытого — `false`. Скан сканером не ответ: вопрос стоит и говорит об
 *  этом (`PageWindow` вида `confirm`). */
export function useConfirm(): [confirm: (question: ConfirmQuestion) => Promise<boolean>, window: ReactNode] {
  const [question, confirm, settle] = useQuestion<ConfirmQuestion, boolean>(false);
  return [confirm, question && <PageWindow label={question.title} size="confirm" close={() => settle(false)} initialFocus="[data-cancel]"><div className="panel confirm-panel">
    <h2>{question.title}</h2>
    {question.text !== undefined && <div>{question.text}</div>}
    <div className="form-actions">
      <button type="button" className="secondary" data-cancel="" onClick={() => settle(false)}>Отмена</button>
      <button type="button" className={question.danger ? "primary danger" : "primary"} onClick={() => settle(true)}>{question.action}</button>
    </div>
  </div></PageWindow>];
}

/** Тот же вопрос с обязательной причиной: ответ — её текст одной строкой, `null` — отказ.
 *  `const [askReason, reasonWindow] = useConfirmReason();` … `const reason = await askReason({ title, action, reason: { label: "Причина",
 *  min: 10, max: 500 } }); if (reason === null) return;`. Фокус — в поле. Скан печатается в поле и действием не становится: Enter там —
 *  новая строка. Набранное не пропадает молча: «Отмена» и Esc сначала спрашивают. */
export function useConfirmReason(): [ask: (question: ReasonQuestion) => Promise<string | null>, window: ReactNode] {
  const [question, ask, settle] = useQuestion<ReasonQuestion, string | null>(null);
  return [ask, question && <ReasonWindow question={question} settle={settle} />];
}

function ReasonWindow({ question, settle }: { question: ReasonQuestion; settle: (reason: string | null) => void }) {
  const { label, min, max, placeholder, initial = "" } = question.reason;
  const [text, setText] = useState(initial);
  const [pressed, setPressed] = useState(false);
  const field = useRef<HTMLTextAreaElement>(null);
  const hint = useId();
  const reason = text.trim().replace(/\s+/g, " ");
  const missing = min - [...reason].length;
  const refused = pressed && missing > 0;
  return <PageWindow label={question.title} size="confirm" close={() => settle(null)} dirty={Boolean(reason) && reason !== initial}
    initialFocus="textarea"><div className="panel confirm-panel">
    <h2>{question.title}</h2>
    {question.text !== undefined && <div>{question.text}</div>}
    <label className="confirm-reason">{label}
      <textarea ref={field} name="reason" autoComplete="off" aria-label={label} rows={3} maxLength={max} value={text} placeholder={placeholder} aria-invalid={refused || undefined}
        aria-describedby={refused ? hint : undefined} onChange={(event) => setText(event.target.value)} />
      {refused && <small className="field-error" id={hint} role="alert">Не короче {min} знаков: нужно ещё {missing}</small>}
    </label>
    <div className="form-actions">
      <button type="button" className="secondary" data-window-close="" onClick={() => settle(null)}>Отмена</button>
      <button type="button" className={question.danger ? "primary danger" : "primary"} onClick={() => {
        if (missing > 0) { setPressed(true); field.current?.focus(); } else settle(reason);
      }}>{question.action}</button>
    </div>
  </div></PageWindow>;
}
