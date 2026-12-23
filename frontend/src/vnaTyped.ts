import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";

/* Что набрано в окне стенда ВАЦ и пропадёт при смене окна (`vnaClassic`): об этом спрашивают до перехода. Говорит состояние самих частей
   окна, а не их поля на экране: своя сборка с посчитанной нормой сворачивается в строку, и полей у неё уже нет. Временно, вместе со старым окном. */
export const Typed = createContext<Set<object> | null>(null);
export function useTyped(typed: boolean) {
  const all = useContext(Typed), me = useRef({});
  useEffect(() => {
    if (!all || !typed) return;
    const own = me.current;
    all.add(own);
    return () => { all.delete(own); };
  }, [all, typed]);
}
export const TYPED_TEXT = "Набранное в этом окне не сохранится: своя сборка и её номер, выбранные переходы, пара или мера, причина.";

interface Hand { choice: boolean; number: boolean }
const NONE: Hand = { choice: false, number: false };
/** Что изменил сам оператор: `choice` — переходы, пара, цепочка, частота выбранного; `number` — заводской № своей сборки. Подставленное
 *  программой — не в счёт; записанный замер (`recordedAt` появился у того же изделия) уносит всё это с собой. */
export function useByHand(key: string, recordedAt: string | null): [Hand, (change: Partial<Hand>) => void] {
  const [hand, setHand] = useState(NONE), was = useRef({ key, recordedAt });
  useEffect(() => {
    if (recordedAt && was.current.key === key && was.current.recordedAt !== recordedAt) setHand(NONE);
    was.current = { key, recordedAt };
  }, [key, recordedAt]);
  return [hand, useCallback((change) => setHand((now) => ({ ...now, ...change })), [])];
}
