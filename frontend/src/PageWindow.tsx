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

const TABBABLE = "a[href], button, input, select, textarea, summary, [tabindex]";

/** Куда Tab может попасть внутри окна: видимое, не отключённое, не `tabindex=-1`; невидимое и спрятанное (`hidden`, display:none) не считается. */
function tabbables(root: HTMLElement): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>(TABBABLE)).filter((element) => {
    if (element.tabIndex < 0 || (element as HTMLButtonElement).disabled) return false;
    if (element instanceof HTMLInputElement && element.type === "hidden") return false;
    if (element.closest("[hidden], [inert]")) return false;
    const style = getComputedStyle(element);
    return style.display !== "none" && style.visibility !== "hidden";
  });
}

/** Верхнее окно — последнее ВИДИМОЕ: окно, спрятанное на время окна действия (`replace` / `hidden`), Esc не получает. */
function topmostOverlay(): Element | undefined {
  const all = Array.from(document.querySelectorAll<HTMLElement>("[data-page-window]")).filter((overlay) => !overlay.hidden);
  return all[all.length - 1];
}

/** Окно, внутри которого открыто это: `hold()` прячет его, пока окно действия на его месте, и возвращает отпускание. */
const EnclosingWindow = createContext<{ hold: () => () => void } | null>(null);

/** Размер окна задаёт его ВИД (стандарт окон 10.12.2026, PRINCIPLES «Ширина»); ширин в пикселях у окон нет.
 *  confirm — вопрос (30 % экрана, 440–560 px); s — форма в одну колонку (30 %, 560–720); m — две колонки (50 %, 900–1200);
 *  l — три колонки или форма с небольшой таблицей (70 %, 1180–1600); table — окно с таблицей, очередью, доской или листом:
 *  по ширине своего содержимого (`fit-content`), не уже общего пола `min(96vw, max(72rem, 66vw))` (растёт с экраном) и не шире 96 %, без потолка в пикселях.
 *  Все границы — в styles.css (`.page-window[data-size]`), единственное место; здесь только вид и его запись в DOM. */
export type PageWindowSize = "confirm" | "s" | "m" | "l" | "table";

/** УСТАРЕЛО: прежняя ширина в пикселях принимается и переводится в вид (для открытых PR и окон чужих полос); новый код
 *  пишет `size`. Число: ≤ 520 — s, ≤ 760 — m, ≤ 1199 — l, от 1200 — table; любая строка CSS (`min(1760px, 100%)`,
 *  `max-content`, `calc(…)`) — table (так задавали только окна с таблицей); без ширины — m. Вопрос (confirm) —
 *  только явным `size`. Охраняет `pageWindowSize.test.ts` / `PageWindow.test.tsx`. */
export function sizeOfWidth(width: number | string | undefined): PageWindowSize {
  if (width === undefined) return "m";
  if (typeof width === "string") return "table";
  return width <= 520 ? "s" : width <= 760 ? "m" : width < 1200 ? "l" : "table";
}

/** Окно поверх страницы (владелец 14.10: «тут все должно окнами открываться»): панель страницы внутри, Esc закрывает.
 *  `dismissable` — закрывать и щелчком мимо окна; у форм с правкой выключено, чтобы промах не стёр набранное.
 *  `replace` — окно действия (стандарт окон 09.12.2026, §3 «окно поверх окна — только подтверждение»): пока оно открыто,
 *  окно, внутри которого его открыли, спрятано (не размонтировано — выбор, набранное и прокрутка целы); закрылось — нижнее
 *  окно снова на месте, фокус на кнопке, которая открыла действие. `hidden` — то же снаружи: окно спрятано, пока на его
 *  месте окно, открытое соседом (страница держит оба). Подтверждение `replace` не ставит — оно над окном. */
export function PageWindow({ label, close, size, width, dismissable = false, replace = false, hidden = false, children }: {
  label: string; close: () => void; size?: PageWindowSize; /** @deprecated */ width?: number | string; dismissable?: boolean; replace?: boolean; hidden?: boolean; children: ReactNode;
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
  /* Tab не уводит из модального окна: с последнего элемента — на первый, с первого назад (Shift+Tab) — на последний;
     фокус, упавший за окно (на `<body>`, в шапку страницы), возвращается в окно. Слой над окном (всплывашка, список,
     подтверждение) водит фокус сам — ему не мешаем; окно под верхним ловушку не держит. */
  const trapTab = (event: KeyboardEvent) => {
    const own = overlay.current;
    const win = box.current;
    if (!own || !win || topmostOverlay() !== own || foreignLayerOver(own)) return;
    const active = document.activeElement;
    const items = tabbables(win);
    const first = items[0];
    const last = items[items.length - 1];
    if (!first || !last) { event.preventDefault(); win.focus(); return; }
    if (!(active instanceof HTMLElement) || !win.contains(active) || active === win) {
      if (active === win && !event.shiftKey) return;  // обычный Tab из окна — на первый элемент и так
      event.preventDefault(); (event.shiftKey ? last : first).focus(); return;
    }
    if (event.shiftKey ? active === first : active === last) { event.preventDefault(); (event.shiftKey ? last : first).focus(); }
  };
  const closeRef = useRef(close);
  closeRef.current = close;
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Tab" && !event.defaultPrevented && !event.isComposing) { trapTab(event); return; }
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
    <div ref={box} tabIndex={-1} className="page-window" role="dialog" aria-modal="true" aria-label={label} data-size={size ?? sizeOfWidth(width)}>
      <EnclosingWindow.Provider value={stack}>{children}</EnclosingWindow.Provider></div>
  </div>, document.body);
}
