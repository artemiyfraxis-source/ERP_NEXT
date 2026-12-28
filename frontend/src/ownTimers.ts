import { useEffect, useMemo, useRef } from "react";

/** Отложенное экраном живёт не дольше экрана: ушли с него — кадр или таймер отменён. Сохранять так нельзя: отменённое не
 *  выполняется; черновик пишут до ухода. */
export function useOwnTimers() {
  const waiting = useRef(new Set<() => void>());
  useEffect(() => () => { for (const cancel of waiting.current) cancel(); waiting.current.clear(); }, []);
  return useMemo(() => {
    const own = (start: (done: () => void) => () => void) => (run: () => void) => {
      const cancel = start(() => { waiting.current.delete(cancel); run(); });
      waiting.current.add(cancel);
    };
    return {
      /** После ближайшей отрисовки. */
      frame: own((done) => { const id = requestAnimationFrame(done); return () => cancelAnimationFrame(id); }),
      /** Сразу после текущей работы. */
      soon: own((done) => { const id = setTimeout(done, 0); return () => clearTimeout(id); }),
    };
  }, []);
}
