import { createContext, useContext, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { SCAN_TAIL_MS, ScanReader } from "./scanKeys";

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

const TABBABLE = "a[href], button, input, select, textarea, summary, iframe, [contenteditable]:not([contenteditable=false]), "
  + "audio[controls], video[controls], [tabindex]";

/** Попадёт ли Tab на элемент: подходит по виду, не отключён, не `tabindex<0`, не спрятан (`hidden`, `inert`, display/visibility).
 *  Дорогая проверка стиля — только у кандидата, поэтому вызывать её на каждом узле окна нельзя. */
function tabbable(node: Element): node is HTMLElement {
  if (!node.matches(TABBABLE) || node.matches(":disabled")) return false;
  const index = node.getAttribute("tabindex");
  if (index !== null && Number(index) < 0) return false;
  if (node instanceof HTMLInputElement && node.type === "hidden") return false;
  if (node.closest("[hidden], [inert]")) return false;
  const style = getComputedStyle(node);
  return style.display !== "none" && style.visibility !== "hidden";
}

/** Первый доступный Tab-ом элемент окна после `from` (назад — перед ним); `from = null` — с самого начала (с конца).
 *  Идёт по документу лениво и останавливается на первом найденном: Tab в середине окна на сотни строк стоит пары проверок. */
function scanTabbable(root: HTMLElement, from: Element | null, back: boolean): HTMLElement | null {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
  const step = () => (back ? walker.previousNode() : walker.nextNode());
  let node: Node | null;
  if (from) { walker.currentNode = from; node = step(); }
  else if (back) { while (walker.lastChild()) { /* в самый конец */ } node = walker.currentNode === root ? null : walker.currentNode; }
  else node = step();
  for (; node; node = step()) if (tabbable(node as Element)) return node as HTMLElement;
  return null;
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

/** Кнопки, которые закрывают окно и бросают введённое: их щелчок у окна с `dirty` сначала спрашивает. */
const WINDOW_CLOSE = ".td-x, [data-window-close]";

/** Сроки одного скана — в `scanKeys`, одни на всю программу; через это окно их берут меню «⋯» и печать ГРН (`scanHandoff`). */
export { SCAN_PAUSE_MS, SCAN_TAIL_MS } from "./scanKeys";
const EDITABLE = "input, textarea, select, [contenteditable]:not([contenteditable=false])";

/** Клавиша в слое НАД вопросом — палитре Ctrl+K (в дереве она раньше окна, на экране выше) или всплывашке, открытой позже:
 *  там печатают и отвечают сами. Поле ПОД вопросом сюда не попадает. */
function inLayerOver(target: Element, overlay: HTMLElement): boolean {
  if (target.closest(".palette")) return true;
  const layer = target.closest(FOREIGN_LAYER);
  return Boolean(layer && (overlay.contains(layer) || overlay.compareDocumentPosition(layer) & Node.DOCUMENT_POSITION_FOLLOWING));
}

/** Скан, пока открыт вопрос: сканер печатает код и Enter, а Enter нажимал кнопку в фокусе — «Отмена», «Остаться» или само
 *  действие, и коробка пропадала молча. Набранное подряд и следом Enter, Tab или пробел (`scanKeys`) — скан: кнопку не нажимает,
 *  страницы под вопросом не достигает, вопрос стоит. Здесь хватает и одного знака в любом темпе: принять скан за ответ — потерять
 *  коробку или подтвердить удаление, принять за скан случайную букву и Enter — нажать Enter ещё раз. Возвращает, был ли такой
 *  скан. Enter, пробел, Tab и Esc сами по себе работают как всегда; поле внутри вопроса (причина, количество) печатает как всегда,
 *  поле под вопросом скан не получает. Слушает только верхнее окно: сканы окна поверх вопроса сюда не относятся. `lasting` — окно
 *  рабочее, ответом не закроется: слова об отказе снимает следующий щелчок. */
function useScanGuard(active: boolean, overlay: { current: HTMLElement | null }, lasting = false): boolean {
  const [refused, setRefused] = useState(false);
  useEffect(() => {
    if (!refused || !lasting) return;
    const onPress = () => setRefused(false);
    window.addEventListener("pointerdown", onPress, true);
    return () => window.removeEventListener("pointerdown", onPress, true);
  }, [refused, lasting]);
  useEffect(() => {
    if (!active) return;
    const keys = new ScanReader();
    const onKey = (event: KeyboardEvent) => {
      const own = overlay.current;
      if (!own || topmostOverlay() !== own) return;
      const target = event.target instanceof Element ? event.target : null;
      if (target && (own.contains(target) && target.closest(EDITABLE) || inLayerOver(target, own))) { keys.forget(); return; }
      const key = keys.read(event);
      if (key?.end && (key.typed || key.sinceEnd <= SCAN_TAIL_MS)) {   // без набора перед ней — нажатие человека
        keys.take(event);
        event.preventDefault(); event.stopImmediatePropagation();
        setRefused(true);
      } else if (key?.sign && !key.end) event.preventDefault();
    };
    window.addEventListener("keydown", onKey, true);  // раньше ловушки Tab окон (они на document)
    return () => window.removeEventListener("keydown", onKey, true);
  }, [active]);
  return refused;
}

/** Окно поверх страницы (владелец 14.10: «тут все должно окнами открываться»): панель страницы внутри, Esc закрывает.
 *  `dismissable` — закрывать и щелчком мимо окна; у форм с правкой выключено, чтобы промах не стёр набранное.
 *  `replace` — окно действия (стандарт окон 09.12.2026, §3 «окно поверх окна — только подтверждение»): пока оно открыто,
 *  окно, внутри которого его открыли, спрятано (не размонтировано — выбор, набранное и прокрутка целы); закрылось — нижнее
 *  окно снова на месте, фокус на кнопке, которая открыла действие. `hidden` — то же снаружи: окно спрятано, пока на его
 *  месте окно, открытое соседом (страница держит оба). Подтверждение `replace` не ставит — оно над окном.
 *  `dirty` — в окне есть введённое и не сохранённое: Esc, × и щелчок мимо окна (`dismissable`) сначала спрашивают «Закрыть
 *  без сохранения?». × окна — кнопка `.td-x`; другая кнопка, которая бросает введённое («Отмена», «Закрыть»), спрашивает
 *  так же с атрибутом `data-window-close`. Щелчок по ним окно перехватывает, согласие вызывает `close`. Своего вопроса у
 *  экрана тогда быть не должно. Без `dirty` окно закрывается сразу. Уход мимо окна — «Назад» браузера, закрытие вкладки,
 *  размонтирование экраном — `dirty` не ловит: это `useUnsavedGuard` (EditSection.tsx).
 *  Вопрос (`size="confirm"`, в том числе `useConfirm`) сканом не отвечается — см. `useScanGuard`.
 *  `scanRefusal` — то же для рабочего окна, где клавиши нажимают только рукой («Проверки ВАЦ»: Enter скана снял бы подключение,
 *  которого никто не делал): скан ничего не нажимает, окно отвечает этими словами. */
export function PageWindow({ label, close, size, width, dismissable = false, replace = false, hidden = false, dirty = false, initialFocus, scanRefusal, children }: {
  label: string; close: () => void; size?: PageWindowSize; /** @deprecated */ width?: number | string; dismissable?: boolean; replace?: boolean; hidden?: boolean; dirty?: boolean;
  /** Селектор поля, на которое встаёт фокус при открытии — только с мышью и клавиатурой (`pointer: fine`): на планшете
   *  фокус в поле открыл бы экранную клавиатуру поверх окна (кнопке это не грозит — на неё и на планшете). Нет такого
   *  поля — фокус на самом окне, как без селектора. */
  initialFocus?: string;
  scanRefusal?: string;
  children: ReactNode;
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
  /** Отложенный возврат фокуса: окно закрыли раньше — возвращать некуда. */
  const refocus = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(refocus.current), []);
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
      const page = own.ownerDocument;
      clearTimeout(refocus.current);
      refocus.current = setTimeout(() => {
        const active = page.activeElement;
        if (target?.isConnected && (!active || active === page.body)) target.focus();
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
    const fine = typeof window.matchMedia === "function" && window.matchMedia("(pointer: fine)").matches;
    const field = initialFocus ? box.current?.querySelector<HTMLElement>(initialFocus) : null;
    (field && (fine || field instanceof HTMLButtonElement) ? field : box.current)?.focus();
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
    const inside = active instanceof HTMLElement && win.contains(active) && active !== win;
    // Внутри окна ловушка нужна только на краю: пока дальше по ходу есть куда идти, Tab отдаём браузеру.
    if (inside) {
      if (scanTabbable(win, active, event.shiftKey)) return;
      const target = scanTabbable(win, null, event.shiftKey);
      event.preventDefault(); (target ?? win).focus();
      return;
    }
    if (active === win && !event.shiftKey) return;  // обычный Tab из окна — на первый элемент и так
    event.preventDefault();
    (scanTabbable(win, null, event.shiftKey) ?? win).focus();
  };
  const kind = size ?? sizeOfWidth(width);
  const scanRefused = useScanGuard(kind === "confirm" || Boolean(scanRefusal), overlay, Boolean(scanRefusal));
  const [asking, setAsking] = useState(false);
  const leave = () => { if (dirty) setAsking(true); else close(); };
  const closeRef = useRef(leave);
  closeRef.current = leave;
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
  return createPortal(<div ref={overlay} data-page-window="" className="dialog-overlay" onMouseDown={(event) => { if (!dismissable || event.target !== event.currentTarget) return;
      if (dirty) event.preventDefault(); // щелчок не уводит фокус с «Остаться»
      leave(); }}
    onClickCapture={dirty ? (event) => {
      // щелчки окна, открытого из этого, тоже приходят сюда (портал) — у него свой ×
      const button = (event.target as Element).closest?.(WINDOW_CLOSE);
      if (!button || button.closest("[data-page-window]") !== overlay.current) return;
      event.preventDefault(); event.stopPropagation(); leave();
    } : undefined}
    onKeyDown={(event) => {
      if (event.key !== "Escape" || event.nativeEvent.isComposing) return;
      if (overlay.current && foreignLayerOver(overlay.current)) return;
      event.stopPropagation(); leave();
    }}>
    <div ref={box} tabIndex={-1} className="page-window" role="dialog" aria-modal="true" aria-label={label} data-size={kind}
      // окну может понадобиться полоса «Скан не принят»: на телефоне место под неё есть всегда, кнопки не сдвигаются (styles.css)
      data-scan-strip={kind === "confirm" || scanRefusal ? "" : undefined}>
      {scanRefused && <p className="warning-inline scan-refused" role="alert">{scanRefusal || "Скан не принят — ответьте на вопрос и отсканируйте ещё раз."}</p>}
      <EnclosingWindow.Provider value={stack}>{children}
        {asking && <PageWindow label="Закрыть без сохранения?" size="confirm" close={() => setAsking(false)} initialFocus="[data-stay]"><div className="panel confirm-panel">
          <h2>Закрыть без сохранения?</h2>
          <p>Введённое пропадёт.</p>
          <div className="form-actions">
            <button type="button" className="secondary danger" onClick={() => { setAsking(false); close(); }}>Закрыть без сохранения</button>
            <button type="button" className="primary" data-stay="" onClick={() => setAsking(false)}>Остаться</button>
          </div>
        </div></PageWindow>}
      </EnclosingWindow.Provider></div>
  </div>, document.body);
}
