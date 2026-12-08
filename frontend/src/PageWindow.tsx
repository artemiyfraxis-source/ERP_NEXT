import { useEffect, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";

/* Esc. Окно закрывается по Esc и тогда, когда фокус упал на <body> (поле на месте исчезло): слушаем документ.
   Закрывается только верхнее окно — то, чей оверлей ПОСЛЕДНИЙ в порядке документа в момент нажатия.
   Выпадашка или окно, которые сами ловят Esc, носят `data-esc-layer`; PageWindow под таким слоем не закрывается
   (один Esc закрывает слой, второй — окно). Уже покрыто без метки: `[role=menu]` (ProjectStatus, ProcurementRowMenu),
   `.route-edge-pop` (RouteDiagram), чужой `.dialog-overlay` без `data-page-window` (NewOperationDialog,
   PurchasingOrderCard x2, ProcurementStages). Идущий ввод (IME, `isComposing`) Esc не закрывает. */
const FOREIGN_LAYER = "[data-esc-layer], [role=menu], .route-edge-pop, .dialog-overlay:not([data-page-window])";

function foreignLayerOver(overlay: HTMLElement): boolean {
  return Array.from(document.querySelectorAll(FOREIGN_LAYER)).some((layer) => overlay.contains(layer)
    || Boolean(overlay.compareDocumentPosition(layer) & Node.DOCUMENT_POSITION_FOLLOWING));
}

function topmostOverlay(): Element | undefined {
  const all = document.querySelectorAll("[data-page-window]");
  return all[all.length - 1];
}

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
  const overlay = useRef<HTMLDivElement>(null);
  const closeRef = useRef(close);
  closeRef.current = close;
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented || event.isComposing) return;
      const own = overlay.current;
      if (!own || topmostOverlay() !== own || foreignLayerOver(own)) return;
      if (event.target instanceof Node && own.contains(event.target)) return; // обработано на оверлее
      closeRef.current();
    };
    document.addEventListener("keydown", onKey, true);
    return () => document.removeEventListener("keydown", onKey, true);
  }, []);
  return createPortal(<div ref={overlay} data-page-window="" className="dialog-overlay" onMouseDown={(event) => { if (dismissable && event.target === event.currentTarget) close(); }}
    onKeyDown={(event) => {
      if (event.key !== "Escape" || event.nativeEvent.isComposing) return;
      if (overlay.current && foreignLayerOver(overlay.current)) return;
      event.stopPropagation(); close();
    }}>
    <div ref={box} tabIndex={-1} className="page-window" role="dialog" aria-modal="true" aria-label={label} style={{ width: typeof width === "number" ? `min(${width}px, 100%)` : width }}>{children}</div>
  </div>, document.body);
}
