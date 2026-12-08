import { useEffect, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";

/** Открытые окна, верхнее — последнее: Esc закрывает только его, даже если фокус упал на <body>. */
const openWindows: symbol[] = [];

/** Окно поверх страницы (владелец 14.10: «тут все должно окнами открываться»): панель страницы внутри, Esc закрывает.
 *  `dismissable` — закрывать и щелчком мимо окна; у форм с правкой выключено, чтобы промах не стёр набранное. */
export function PageWindow({ label, close, width = 1040, dismissable = false, children }: {
  label: string; close: () => void; width?: number | string; dismissable?: boolean; children: ReactNode;
}) {
  const box = useRef<HTMLDivElement>(null);
  // Закрылось окно поверх другого окна — фокус обратно туда, откуда открыли: Esc закроет и нижнее.
  useEffect(() => {
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    box.current?.focus();
    return () => { if (opener?.isConnected) opener.focus(); };
  }, []);
  // Поле на месте закрылось, фокус упал на <body> (владелец 08.12): Esc ловим на документе, пока окно верхнее.
  const closeRef = useRef(close);
  closeRef.current = close;
  useEffect(() => {
    const id = Symbol("page-window");
    openWindows.push(id);
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented || openWindows[openWindows.length - 1] !== id) return;
      const target = event.target;
      if (target instanceof Node && box.current?.contains(target)) return; // уже обработано на оверлее
      closeRef.current();
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      const at = openWindows.indexOf(id);
      if (at >= 0) openWindows.splice(at, 1);
    };
  }, []);
  return createPortal(<div className="dialog-overlay" onMouseDown={(event) => { if (dismissable && event.target === event.currentTarget) close(); }}
    onKeyDown={(event) => { if (event.key === "Escape") { event.stopPropagation(); close(); } }}>
    <div ref={box} tabIndex={-1} className="page-window" role="dialog" aria-modal="true" aria-label={label} style={{ width: typeof width === "number" ? `min(${width}px, 100%)` : width }}>{children}</div>
  </div>, document.body);
}
