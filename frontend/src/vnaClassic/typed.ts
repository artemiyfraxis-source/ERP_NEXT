import { createContext, useContext, useEffect, useRef } from "react";

/* Не из `main`: что набрано в старом окне и пропадёт при смене окна. Говорит состояние самих частей окна, а не их поля на экране: своя
   сборка с посчитанной нормой сворачивается в строку, и полей у неё уже нет. */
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
