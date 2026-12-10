import { createContext, useContext, useEffect, useLayoutEffect, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";

/* Esc. Окно закрывается по Esc и тогда, когда фокус упал в никуда (поле на месте исчезло): документ слушаем только
   если цель Esc — `<body>`/`<html>`/ничто. Сфокусированный элемент вне окна (палитра Ctrl+K, чужой попап) сам
   владеет своим Esc, окно под ним не закрывается.
   Закрывается только верхнее окно — чей оверлей ПОСЛЕДНИЙ в порядке документа в момент нажатия.
   Слой над окном (первый Esc закрывает его, второй — окно): `[data-esc-layer]` (соглашение: всплывашка, которая
   сама ловит Esc, несёт этот атрибут), `[role=menu]` (ProjectStatus, ProcurementRowMenu), `[role=listbox]` и
   `[role=dialog]` кроме самих окон (палитра, pin-color-pop, zg-pop, offbook-pop, lot-picker, список ComboBox),
   `.route-edge-pop` (RouteDiagram), чужой `.dialog-overlay` без `data-page-window` (NewOperationDialog,
   PurchasingOrderCard x2, ProcurementStages). Слой считается, если он внутри оверлея этого окна, позже него в
   документе или вообще не внутри оверлея какого-либо окна (палитра в дереве приложения стоит РАНЬШЕ портала, но
   выше на экране); слой внутри НИЖНЕГО окна не считается. Идущий ввод (IME, `isComposing`) Esc не закрывает. */
export const FOREIGN_LAYER = "[data-esc-layer], [role=menu], [role=listbox], [role=dialog]:not(.page-window), .route-edge-pop, "
  + ".dialog-overlay:not([data-page-window])";

function foreignLayerOver(overlay: HTMLElement): boolean {
  return Array.from(document.querySelectorAll(FOREIGN_LAYER)).some((layer) => overlay.contains(layer)
    || Boolean(overlay.compareDocumentPosition(layer) & Node.DOCUMENT_POSITION_FOLLOWING)
    || !layer.closest("[data-page-window]"));
}

/** Верхнее окно — последнее ВИДИМОЕ: окно, спрятанное на время окна действия (`replace` / `hidden`), Esc не получает. */
function topmostOverlay(): Element | undefined {
  const all = Array.from(document.querySelectorAll<HTMLElement>("[data-page-window]")).filter((overlay) => !overlay.hidden);
  return all[all.length - 1];
}

/** Окно, внутри которого открыто это: `hold()` прячет его, пока окно действия на его месте, и возвращает отпускание. */
const EnclosingWindow = createContext<{ hold: () => () => void } | null>(null);

/** Окно поверх страницы (владелец 14.10: «тут все должно окнами открываться»): панель страницы внутри, Esc закрывает.
 *  `dismissable` — закрывать и щелчком мимо окна; у форм с правкой выключено, чтобы промах не стёр набранное.
 *  `replace` — окно действия (стандарт окон 09.12.2026, §3 «окно поверх окна — только подтверждение»): пока оно открыто,
 *  окно, внутри которого его открыли, спрятано (не размонтировано — выбор, набранное и прокрутка целы); закрылось — нижнее
 *  окно снова на месте, фокус на кнопке, которая открыла действие. `hidden` — то же снаружи: окно спрятано, пока на его
 *  месте окно, открытое соседом (страница держит оба). Подтверждение `replace` не ставит — оно над окном. */
export function PageWindow({ label, close, width = 1040, dismissable = false, replace = false, hidden = false, children }: {
  label: string; close: () => void; width?: number | string; dismissable?: boolean; replace?: boolean; hidden?: boolean; children: ReactNode;
}) {
  const box = useRef<HTMLDivElement>(null);
  const overlay = useRef<HTMLDivElement>(null);
  // Сколько окон действия сейчас на месте этого. Прячется прямо в DOM: отпускание в уборке окна действия идёт раньше
  // возврата фокуса (эффекты ниже), и кнопка, открывшая действие, к тому времени уже видна.
  const holds = useRef(0);
  const hiddenRef = useRef(hidden);
  hiddenRef.current = hidden;
  // Кнопка этого окна, с которой ушли в окно действия: окно снова видно, а фокус никуда не вернули (окно соседа открыли
  // по `hidden`) — фокус на неё.
  const restoreTo = useRef<HTMLElement | null>(null);
  const scrolled = useRef<Array<{ element: HTMLElement; top: number; left: number }>>([]);
  const sync = () => {
    const own = overlay.current;
    if (!own) return;
    const hide = hiddenRef.current || holds.current > 0;
    if (hide && !own.hidden) {
      const active = document.activeElement;
      restoreTo.current = active instanceof HTMLElement && own.contains(active) ? active : null;
      // display:none сбрасывает прокрутку: запоминаем её у самого окна и у всего, что внутри прокручено (таблица, правая часть).
      scrolled.current = [own, ...Array.from(own.querySelectorAll<HTMLElement>("*"))]
        .filter((element) => element.scrollTop > 0 || element.scrollLeft > 0)
        .map((element) => ({ element, top: element.scrollTop, left: element.scrollLeft }));
    } else if (!hide && own.hidden) {
      const target = restoreTo.current;
      restoreTo.current = null;
      const positions = scrolled.current;
      scrolled.current = [];
      own.hidden = false;
      for (const { element, top, left } of positions) if (element.isConnected) { element.scrollTop = top; element.scrollLeft = left; }
      setTimeout(() => {
        const active = document.activeElement;
        if (target?.isConnected && (!active || active === document.body)) target.focus();
      }, 0);
    }
    own.hidden = hide;
  };
  useLayoutEffect(sync, [hidden]);
  const stack = useRef({ hold: () => {
    holds.current += 1; sync();
    let released = false;
    return () => { if (released) return; released = true; holds.current -= 1; sync(); };
  } }).current;
  const enclosing = useContext(EnclosingWindow);
  // Закрылось окно поверх другого окна — фокус обратно туда, откуда открыли: Esc закроет и нижнее. Окно действия прячет
  // нижнее после того, как запомнило кнопку, и возвращает его до того, как вернуть на неё фокус.
  useEffect(() => {
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const release = replace && enclosing ? enclosing.hold() : undefined;
    box.current?.focus();
    return () => { release?.(); if (opener?.isConnected) opener.focus(); };
  }, []);
  const closeRef = useRef(close);
  closeRef.current = close;
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented || event.isComposing) return;
      const own = overlay.current;
      if (!own || topmostOverlay() !== own || foreignLayerOver(own)) return;
      const target = event.target;
      if (target && target !== document.body && target !== document.documentElement) return; // у сфокусированного свой Esc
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
    <div ref={box} tabIndex={-1} className="page-window" role="dialog" aria-modal="true" aria-label={label} style={{ width: typeof width === "number" ? `min(${width}px, 100%)` : width }}>
      <EnclosingWindow.Provider value={stack}>{children}</EnclosingWindow.Provider></div>
  </div>, document.body);
}
