import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type HTMLAttributes, type ReactNode } from "react";
import type { EtkRoute } from "./api";
import type { PfArt } from "./etkPfArt";
import { etkPfComponentInputs, etkPfGroups, etkPfNeed, etkPfOutput, etkRouteDiagram, formatDuration, formatTimeTotal, opNumber, timeNotSet,
  type EtkPfGroup, type EtkPfOperation } from "./etkRoute";
import { CableArt } from "./RouteCanvas";
import { PF_BLOCK, PF_FIT_PADS, pfBlockSize, pfSchemeChoose, pfSchemeGraph, PF_MODE_HYSTERESIS, PF_READABLE_SCALE, type PfFitOptions, type PfLayout, type PfOrientation, type PfSchemeNode } from "./pfSchemeLayout";
import { pluralRu } from "./tcGenLogic";
import "./PfScheme.css";

/* Схема ПФ для чтения (TC-E T2, макеты TC-MOCK 01, 02, 05): одна схема, вписанная в окно целиком. Блоки одного размера
   («ПФ N Название · мин на изделие», «комплект · ×N на изделие», операции с номерами листа ТК), стрелки ортогональные
   по дорожкам между колонками (раскладка — pfSchemeLayout, T1), подписи у стрелок — что передаётся. Фон тянется рукой,
   колесо меняет масштаб, «− % +» и «Вписать» в строке инструментов; масштаб помнится в браузере. Схема крупная для окна
   (полные блоки мельче PF_READABLE_SCALE) — блоки свёрнуты в строку «ПФ 11 Сросток С2», операции — во всплывающей
   карточке по щелчку. Мир схемы — блоки и стрелки; легенда и подсказка — строкой под окном, поверх схемы ничего нет.
   Подпись стрелки стоит только в своём промежутке перед потребителем: не влезла — короче («2 шт»), иначе её нет;
   полная — в подсказке стрелки и во входах карточки блока (T2R, 12.12). Карточка выбранного блока: входы (три и «ещё N»), эскиз ПФ в полосе фиксированной высоты, выход,
   кнопки «Открыть операции», «ЭТК ПФ», «Задание». Первый щелчок по блоку выбирает его (связи и соседи горят), щелчок по
   операции выбранного блока открывает её; щелчок по фону или Esc снимает выбор.

   Сквозной API для следующих задач TC-E: `progress` (ход производства на блоке, T3a), слоты `renderOps` (правка, T4),
   `blockFooter` и `blockClassName` (T3a, T3b, T5), `overlay` (подсказки поверх схемы в координатах окна, T4), `onBlockClick`
   (T3b), `selected`/`onSelect` (выбор снаружи), `orientation` LR/TB (телефон, T5), `mine` (блок монтажника), `only`
   (показать часть блоков). */

export type PfSchemeOperation = EtkPfOperation & { position?: number };

/** Ход производства блока (T3a считает по заданиям карточки). */
export interface PfBlockProgress {
  /** сделано · в работе · ждёт · не назначен. */
  state: "done" | "work" | "wait" | "none";
  /** Сколько готово и из скольких, шт. */
  done?: number;
  total?: number;
  /** Кто делает и с какого дня: «Смирнова Е. · с 11.12». */
  who?: string;
}

/** Всё о блоке для слотов. */
export interface PfBlockContext<T extends PfSchemeOperation = PfSchemeOperation> {
  key: string;
  number: number;
  name: string;
  node: PfSchemeNode;
  group: EtkPfGroup | undefined;
  /** Операции блока в порядке работы: позиция в ЭТК (1-based) и сама операция. */
  operations: Array<{ position: number; operation: T }>;
  compact: boolean;
  selected: boolean;
  mine: boolean;
  orientation: PfOrientation;
  progress?: PfBlockProgress;
}

/** Геометрия схемы на экране — для слоя `overlay` (координаты окна схемы, px). */
export interface PfSchemeGeometry {
  scale: number;
  /** Сдвиг мира в окне. */
  x: number;
  y: number;
  view: { width: number; height: number };
  layout: PfLayout;
  compact: boolean;
  orientation: PfOrientation;
  /** Прямоугольник блока в окне схемы; блока нет на схеме — null. */
  rect: (key: string) => { x: number; y: number; width: number; height: number } | null;
}

export interface PfSchemeProps<T extends PfSchemeOperation> {
  route: EtkRoute;
  /** Операции ЭТК; позиция блока `ops` — 1-based индекс в этом списке. */
  list: T[];
  /** Тираж ЭТК (партия), шт: время на тираж в итоге, выход в карточке блока. */
  batch: number;
  /** Название операции в блоке. */
  title: (operation: T) => string;
  /** Короткая пометка операции («шаг 20 мм») — в подсказке и в карточке блока. */
  opNote?: (operation: T) => string;
  /** Подсвеченные операции (1-based позиции). */
  marked?: number[];
  /** Открыть операцию (позиция 1-based); нет — операции на схеме не открываются (задание монтажника). */
  onPick?: (position: number) => void;
  /** «ЭТК ПФ» в карточке блока. */
  onOpenPf?: (key: string) => void;
  /** Ссылка на задание блока; null — кнопки нет. */
  taskHref?: (key: string) => string | null;
  /** Эскиз ПФ для карточки блока. */
  art?: (group: EtkPfGroup, inputs: string[]) => PfArt | null;
  /** Итог «6 ПФ · 14 операций · 12,1 мин на изделие · … на тираж» в строке инструментов. */
  summary?: boolean;
  /** Кнопки справа в строке инструментов («Править ПФ», «Вся схема»). */
  actions?: ReactNode;
  /** Слева в строке инструментов вместо итога (правка схемы, T4: «Правка схемы» и подсказка). */
  lead?: ReactNode;
  /** Строка в шапке рядом с итогом («Задание ПЗ-0003: сделано 2 из 6 ПФ · …»): одна строка, на узком окне — под итогом.
   *  Пусто — ничего не рисуется. */
  headNote?: ReactNode;
  /** Показать только эти блоки (номера — как во всей схеме). */
  only?: ReadonlySet<string>;
  /** Блок монтажника: метка «ваше задание». */
  mine?: string;
  /** LR — слева направо, TB — сверху вниз, auto — TB на узком окне (≤ 640). */
  orientation?: PfOrientation | "auto";
  /** Свёрнутые блоки: всегда, никогда или когда полные не читаются (auto). */
  compact?: boolean | "auto";
  /** Ключ, под которым браузер помнит выбранный рукой масштаб — свой у каждой карточки и вида (`<id карточки>:card`);
   *  нет — масштаб не помнится (генератор). По умолчанию схема вписана. */
  zoomKey?: string;
  /** Колесо без Ctrl меняет масштаб (по умолчанию да); нет — колесо листает страницу, масштаб — Ctrl + колесо. */
  wheelZoom?: boolean;
  /** Выбор снаружи: ключ выбранного блока или null. */
  selected?: string | null;
  onSelect?: (key: string | null) => void;
  /** Ход производства по ключу блока. */
  progress?: Readonly<Record<string, PfBlockProgress>>;
  /** Вместо списка операций блока. */
  renderOps?: (context: PfBlockContext<T>) => ReactNode;
  /** Под списком операций блока. */
  blockFooter?: (context: PfBlockContext<T>) => ReactNode;
  /** Свой класс блока («mine», «far», «drop-bad»…). */
  blockClassName?: (context: PfBlockContext<T>) => string | undefined;
  /** Слой поверх схемы в координатах окна схемы (не масштабируется). Сам слой не ловит мышь — дочерним нужен
   *  `pointer-events: auto`. */
  overlay?: (geometry: PfSchemeGeometry) => ReactNode;
  /** Свойства самого блока для переноса его мышью («draggable», «onDragStart», «onDragEnd»): планирование тянет свободный ПФ на строку
   *  человека. Блок вне фона: щелчок по нему схему не двигает (рука тянет только фон). */
  blockProps?: (context: PfBlockContext<T>) => Pick<HTMLAttributes<HTMLElement>, "draggable" | "onDragStart" | "onDragEnd"> | undefined;
  /** Вторая строка свёрнутого блока (планирование: часы и состояние). Блок с ней выше на `PF_COMPACT_FOOTER`: раскладка
   *  узнаёт высоту через те же размеры, что и у полного блока (до первого замера — оценка), не из одного CSS. */
  compactFooter?: (context: PfBlockContext<T>) => ReactNode;
  /** false — в легенде нет строки «комплект» (блоки названы комплектами по догадке, не по признаку схемы). */
  kitLegend?: false;
  /** false — без карточки выбранного блока (планирование: в ней нет ничего, чего нет в блоке). */
  card?: false;
  /** Щелчок по блоку (кроме кнопок внутри) — вместе с выбором. */
  onBlockClick?: (key: string, context: PfBlockContext<T>) => void;
  /** Планшет и телефон (задание монтажника, T5): масштаб схемы не мельче этого (подписи блоков 14 px × масштаб ≥ 11–12 px).
   *  Схема крупнее окна — открывается на блоке `mine`, листается рукой. Ориентация `auto` с ним: слева направо, пока так
   *  читается, иначе сверху вниз; высота окна схемы — по самой схеме (листается окно, не схема). */
  minScale?: number;
  /** Касание: «page» (по умолчанию) — один палец по вертикали листает страницу, по горизонтали двигает схему, два пальца —
   *  масштаб и сдвиг; «scheme» — любой палец двигает схему (слой «Вся схема»). */
  touchPan?: "page" | "scheme";
  /** Планшет, задание монтажника: схема вписывается в высоту, которая видна над строкой `footer` и подвалом окна (та же
   *  мера видимой высоты, что у вкладки листа ТК, но рамка — окно `.page-window`): схема, строка и кнопки окна видны разом.
   *  Полные блоки не читаются в этой высоте — свой блок полный, остальные свёрнуты, затем все свёрнуты; не влезло и так —
   *  схема листается внутри окна схемы, строка остаётся на месте. */
  fitVisible?: boolean;
  /** Эскиз ПФ в каждом полном блоке (лист ТК): переключатель «Эскизы» в строке инструментов. `choice` — выбор сотрудника;
   *  null — решает схема: да, пока с эскизами она целиком читается на экране. С эскизами блоки не сворачиваются. */
  sketches?: { choice: boolean | null; choose: (value: boolean) => void };
  /** Под строкой легенды, внутри рамки схемы (задание монтажника: «Получить … Сдать …»). */
  footer?: ReactNode;
}

/** Масштаб кнопками и колесом — в этих границах. */
/** Высота второй строки свёрнутого блока (`compactFooter`), px: 11 px текста и поля. */
export const PF_COMPACT_FOOTER = 20;

/** Блоки `<details>` между окном и схемой: пока хоть один закрыт, схемы не видно. */
function foldsOver(node: Element, win: Element): HTMLDetailsElement[] {
  const folds: HTMLDetailsElement[] = [];
  for (let fold = node.closest("details"); fold && win.contains(fold); fold = fold.parentElement?.closest("details") ?? null) folds.push(fold);
  return folds;
}
/** Окно задания держит место под полосу прокрутки, пока схема в нём видна (`data-pf-fit`, PfScheme.css). */
function markFit(node: Element | null, win: HTMLElement) {
  if (node && foldsOver(node, win).every((fold) => fold.open)) win.dataset.pfFit = "";
  else delete win.dataset.pfFit;
}

export const PF_ZOOM_MIN = 0.3;
export const PF_ZOOM_MAX = 2;
const ZOOM_STEP = 0.1;
const INPUTS_SHOWN = 3;
/** Поля окна вокруг схемы: легенда — под окном, поля ровные. */
const FIT: PfFitOptions = { ...PF_FIT_PADS };
/** Меньше этого окно схемы в листе не считается (рамка вкладки ещё не разложена). */
const PF_AVAIL_MIN = 240;
/** Лист ТК на странице (вкладка карточки проекта): окно схемы не ниже этого — карточке выбранного блока хватает места. */
const PF_PAGE_MIN = 430;
/** Окно схемы на странице уменьшается, только когда стало лишним больше ширины полосы прокрутки: иначе схема, из-за которой
 *  у страницы появилась полоса, стала бы ниже, полоса пропала бы, схема выросла — и так по кругу. */
const PF_PAGE_SLACK = 24;
/** Эскиз в блоке не выше этого, px (PfScheme.css, .pfs-bart); с полями и рамкой — ещё PF_ART_PADS. */
export const PF_ART_MAX = 110;
const PF_ART_PADS = 14;
/** Схема сама показала эскизы — держит их, пока масштаб не упал ниже порога на столько: полоса прокрутки страницы не
 *  переключает эскизы туда-обратно. */
const PF_ART_HOLD = 0.04;
/** Строка инструментов и легенда — вместе с окном схемы с эскизами помещаются на экран, px. */
const PF_PAGE_FRAME = 90;
/** С эскизами по выбору сотрудника «Вписать» показывает схему целиком и там, где для этого нужно мельче PF_ZOOM_MIN. */
const PF_ART_MIN_SCALE = 0.1;
/** Окно задания совсем низкое: схема не ниже этого, строка «Получить / Сдать» её не закрывает — схема листается внутри окна. */
const PF_AVAIL_FIT_MIN = 120;
const FIT_PHONE: PfFitOptions = { padX: 12, padTop: 14, padBottom: 14 };
const clamp = (value: number, low: number, high: number) => Math.min(high, Math.max(low, value));

/** Пауза после последнего шага масштаба, мс: тогда он пишется в браузер. */
export const PF_ZOOM_SAVE_DELAY = 400;

/** Размеры блоков те же, если ни одна высота не сдвинулась на 1 px и больше: дробные доли от масштаба и шрифта не
 *  заставляют схему перемериваться без конца (прежний etkGeoSame, обход 08.12 techcards1:TC-01 — React #185). */
export function pfSizesSame(a: ReadonlyMap<string, { height: number }>, b: ReadonlyMap<string, { height: number }>): boolean {
  if (a.size !== b.size) return false;
  return [...b].every(([key, value]) => { const old = a.get(key); return Boolean(old) && Math.abs(old!.height - value.height) < 1; });
}

/** Ключ браузера для масштаба схемы. */
export const pfZoomStorageKey = (key: string) => `pf-scheme-zoom:${key}`;

export function readPfZoom(key: string): number | null {
  try {
    const raw = window.localStorage.getItem(pfZoomStorageKey(key));
    const value = raw == null ? NaN : Number(raw);
    return Number.isFinite(value) && value >= PF_ZOOM_MIN && value <= PF_ZOOM_MAX ? value : null;
  } catch { return null; }
}

export function writePfZoom(key: string, value: number | null) {
  try {
    if (value == null) window.localStorage.removeItem(pfZoomStorageKey(key));
    else window.localStorage.setItem(pfZoomStorageKey(key), String(Math.round(value * 1000) / 1000));
  } catch { /* приватное окно: масштаб просто не запомнится */ }
}

/** Минуты на изделие в блоке: «1,2 мин», «14 мин», «1 ч 5 мин»; меньше 0,05 — секунды; норм нет — «норма не задана». */
export function pfMinutes(minutes: number, unknown = 0): string {
  if (timeNotSet(minutes, unknown)) return "норма не задана";
  let text: string;
  if (minutes >= 60) text = formatDuration(minutes);
  else {
    const value = minutes >= 10 ? Math.round(minutes) : Math.round(minutes * 10) / 10;
    text = value > 0 ? `${String(value).replace(".", ",")} мин` : formatDuration(minutes);
  }
  return unknown ? `≥ ${text}` : text;
}

const times = (value: number) => `×${String(Math.round(value * 1000) / 1000).replace(".", ",")}`;

type BlockSizes = ReadonlyMap<string, { width: number; height: number }>;

/** Ширина подписи стрелки шрифтом экрана (11,5 px, поля 4 + 4); без canvas (тесты) — оценка раскладки. */
function labelMeasure(): ((text: string) => number) | undefined {
  if (typeof document === "undefined" || typeof navigator === "undefined" || /jsdom/i.test(navigator.userAgent)) return undefined;
  const context = document.createElement("canvas").getContext("2d");
  if (!context) return undefined;
  context.font = `11.5px ${getComputedStyle(document.body).fontFamily || "sans-serif"}`;
  const cache = new Map<string, number>();
  return (text) => {
    let width = cache.get(text);
    if (width == null) { width = Math.ceil(context.measureText(text).width + 9); cache.set(text, width); }
    return width;
  };
}

type BlockSketch = NonNullable<PfArt["main"]> | { svg: string };
/** Рисунок в блок: сам ПФ, нет его — детали на пучке. */
const blockSketchOf = (art: PfArt | null): BlockSketch | null => art?.main ?? (art?.layers ? { svg: art.layers } : null);

/** Высота эскиза в блоке до замера: по сторонам рисунка (viewBox), не выше PF_ART_MAX. */
function sketchHeight(sketch: BlockSketch, width: number): number {
  if ("image" in sketch) return PF_ART_MAX + PF_ART_PADS;
  const boxes = "svg" in sketch ? [...sketch.svg.matchAll(/viewBox="\S+ \S+ (\S+) (\S+)"/g)] : [];
  const ratio = boxes.reduce((sum, [, w, h]) => sum + (Number(h) / Number(w) || 0), 0) || 0.35;
  return Math.min(PF_ART_MAX, (width - 30) * ratio) + PF_ART_PADS;
}

function SketchPicture({ sketch }: { sketch: BlockSketch }) {
  if ("svg" in sketch) return <div dangerouslySetInnerHTML={{ __html: sketch.svg }} />;
  if ("cable" in sketch) return <div className="pfs-art-cable" title={sketch.cable.title}><CableArt wire={sketch.cable} /></div>;
  return <img src={sketch.image} alt="" />;
}
type Zoom = { scale: number | null; dx: number; dy: number };

export function PfScheme<T extends PfSchemeOperation>(props: PfSchemeProps<T>) {
  const { route, list, batch, title, opNote, marked, onPick, onOpenPf, taskHref, art, summary = true, actions, lead, headNote, only, mine,
    orientation: orientationProp = "auto", compact: compactProp = "auto", zoomKey, wheelZoom = true, progress,
    renderOps, blockFooter, blockClassName, overlay, onBlockClick, blockProps, compactFooter, minScale, touchPan = "page", footer, fitVisible = false, sketches } = props;
  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const canvas = useRef<HTMLDivElement>(null);
  const world = useRef<HTMLDivElement>(null);
  const pop = useRef<HTMLDivElement>(null);
  const [view, setView] = useState({ width: 0, height: 0 });
  const [hover, setHover] = useState<string | null>(null);
  const [ownPick, setOwnPick] = useState<string | null>(null);
  const controlled = props.selected !== undefined;
  const picked = controlled ? props.selected ?? null : ownPick;
  const setPicked = useCallback((key: string | null) => {
    if (!controlled) setOwnPick(key);
    props.onSelect?.(key);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [controlled, props.onSelect]);
  const touch = useRef(false);
  const [zoom, setZoomState] = useState<Zoom>(() => ({ scale: zoomKey ? readPfZoom(zoomKey) : null, dx: 0, dy: 0 }));
  const saving = useRef<{ key: string; value: number; timer: number } | null>(null);
  // Замеренные блоки каждого вида («wide|f» — полные, «narrow|c» — свёрнутые, «|m» — свой полный, «|s» — с эскизами). Замер
  // одного вида не стирает другой: иначе вид выбирался бы то по замеру, то по оценке — и так по кругу (React #185).
  const [sizesOf, setSizesOf] = useState<ReadonlyMap<string, BlockSizes>>(() => new Map());
  const [autoHeight, setAutoHeight] = useState(0);
  // Видимая высота под окно схемы в листе ТК (вкладка «Схема ПФ»): низ окна листа минус верх окна схемы и строка легенды —
  // схема вписывается в неё, а не в CSS-высоту, которую плашка предупреждений и свёрнутая «Схема связей» уводят за экран.
  const [avail, setAvail] = useState(0);
  // Лист ТК на странице, не в окне: у вкладки нет своей высоты, её растягивает сама схема — мерить по ней нечего
  // (замер ходил бы по кругу, React #185 при открытой «Схеме жгута», 28.12). Схема — по ширине, не крупнее 100 %, окно схемы — по ней.
  const [pageSheet, setPageSheet] = useState(false);
  // Высота экрана: лист на странице с эскизами вписан в неё (от самой схемы она не зависит).
  const [screenHigh, setScreenHigh] = useState(() => window.innerHeight);
  // Высота карточки выбранного блока — с экрана (для выбора места рядом с блоком).
  const [popHigh, setPopHigh] = useState(160);
  // Эскиз ПФ в карточке виден сразу (28.12), если его нет на самих блоках; «Скрыть эскиз» прячет его и у следующих блоков.
  const [sketchPick, setSketchPick] = useState<boolean | null>(null);

  // Скрытая вкладка не разложена (ширина 0): мерить нечего, правило страницы действует с показа.
  const onPage = pageSheet && view.width > 0;

  // Окно схемы: ширина и высота — от рамки (ResizeObserver); скрытая вкладка — 0, схема ждёт.
  useEffect(() => {
    const node = canvas.current;
    if (!node) return undefined;
    const read = () => setView((previous) => (previous.width === node.clientWidth && previous.height === node.clientHeight
      ? previous : { width: node.clientWidth, height: node.clientHeight }));
    read();
    if (typeof ResizeObserver === "undefined") return undefined;
    const watcher = new ResizeObserver(read);
    watcher.observe(node);
    return () => watcher.disconnect();
  }, []);

  // ПРАВИЛО: ничто вне окна схемы не меняет свою высоту от того, что схема показывает (масштаб, свёрнутые блоки, стрелки).
  // Высота окна схемы — это место минус всё вокруг; меняйся вокруг от вида — вид и высота меняли бы друг друга без конца
  // (React #185, трижды 28.12). Строка инструментов: всё, что зависит от масштаба, всегда на месте и своей ширины. Легенда:
  // у полных блоков она выше, чем у свёрнутых, а сверху вниз её нет — отнимается самая высокая при этой ширине рамки (ширина
  // — вместе с полосой прокрутки). Тест — PfSchemeConverge.test.tsx.
  const footSeen = useRef({ width: 0, height: 0 });
  const footHigh = (section: HTMLElement, width: number) => {
    const foot = section.querySelector<HTMLElement>(".pfs-foot")?.offsetHeight ?? 0;
    footSeen.current = { width, height: footSeen.current.width === width ? Math.max(footSeen.current.height, foot) : foot };
    return footSeen.current.height;
  };
  // Видимая высота: панель вкладки листа в окне — прокручиваемая рамка своей высоты; верх окна схемы считается внутри неё
  // (не зависит от прокрутки).
  const measureAvail = useCallback(() => {
    const node = canvas.current, section = node?.parentElement;
    if (fitVisible) {
      // Окно задания: низ видимой части окна минус легенда, строка «Получить / Сдать» и подвал окна с кнопками.
      const win = node?.closest<HTMLElement>(".page-window");
      if (!node || !section || !win || win.clientHeight <= 0) return 0;
      // `toggle` приходит чуть позже, чем блок раскрылся: отметка — до замера, чтобы он не застал окно без места под полосу.
      markFit(node, win);
      const top = node.getBoundingClientRect().top - win.getBoundingClientRect().top + win.scrollTop;
      const below = [...section.children].filter((child) => child !== node && !child.classList.contains("pfs-tools") && !child.classList.contains("pfs-foot")).reduce((sum, child) => sum + (child as HTMLElement).offsetHeight, 0)
        + footHigh(section, win.offsetWidth);
      const bench = win.querySelector<HTMLElement>(".etk-bench-foot")?.offsetHeight ?? 0;
      section.style.setProperty("--pf-bench-h", `${bench}px`);
      // Окно ниже своего предела — его высоту задаёт содержимое, то есть и сама схема: место считается до предела (`max-height`).
      const frame = Math.max(win.clientHeight, parseFloat(getComputedStyle(win).maxHeight) || 0);
      return Math.max(PF_AVAIL_FIT_MIN, Math.floor(frame - top - below - bench - 2));
    }
    const panel = section?.parentElement;
    if (!node || !section || !panel || !panel.classList.contains("etk-scheme-panel") || !panel.closest(".page-window") || panel.clientHeight <= 0) return 0;
    const top = node.getBoundingClientRect().top - panel.getBoundingClientRect().top + panel.scrollTop;
    return Math.max(PF_AVAIL_MIN, Math.floor(panel.clientHeight - top - footHigh(section, panel.offsetWidth) - 2));
  }, [fitVisible]);
  useLayoutEffect(() => {
    const panel = canvas.current?.parentElement?.parentElement;
    setPageSheet(Boolean(panel?.classList.contains("etk-scheme-panel") && !panel.closest(".page-window")));
  }, []);
  // Окно задания, пока в нём видна схема: место под полосу прокрутки занято всегда (PfScheme.css) — до первого замера.
  // Схема в закрытом блоке «Где эта операция в изделии» — не занято: раскрыт ли блок, решает сотрудник, а не вид схемы.
  useLayoutEffect(() => {
    const win = fitVisible ? canvas.current?.closest<HTMLElement>(".page-window") : null;
    if (!win) return undefined;
    const folds = foldsOver(canvas.current!, win), mark = () => markFit(canvas.current, win);
    mark();
    folds.forEach((fold) => fold.addEventListener("toggle", mark));
    return () => { folds.forEach((fold) => fold.removeEventListener("toggle", mark)); delete win.dataset.pfFit; };
  }, [fitVisible]);
  useLayoutEffect(() => {
    const next = measureAvail();
    if (Math.abs(next - avail) > 1) setAvail(next);
  });
  useEffect(() => {
    const node = canvas.current, section = node?.parentElement;
    if (fitVisible) {
      const win = node?.closest<HTMLElement>(".page-window");
      if (!win || !section || typeof ResizeObserver === "undefined") return undefined;
      const watcher = new ResizeObserver(() => setAvail((previous) => (Math.abs(measureAvail() - previous) > 1 ? measureAvail() : previous)));
      watcher.observe(win);
      [...section.children].forEach((child) => { if (child !== node) watcher.observe(child); });
      const bench = win.querySelector(".etk-bench-foot");
      if (bench) watcher.observe(bench);
      return () => watcher.disconnect();
    }
    const panel = section?.parentElement;
    if (!panel || !section || !panel.classList.contains("etk-scheme-panel") || !panel.closest(".page-window") || typeof ResizeObserver === "undefined") return undefined;
    const watcher = new ResizeObserver(() => setAvail((previous) => (Math.abs(measureAvail() - previous) > 1 ? measureAvail() : previous)));
    watcher.observe(panel);
    [...panel.children].forEach((child) => { if (child !== section) watcher.observe(child); });
    const tools = section.querySelector(".pfs-tools");
    if (tools) watcher.observe(tools);
    return () => watcher.disconnect();
  }, [measureAvail]);

  useEffect(() => {
    if (!onPage) return undefined;
    const read = () => setScreenHigh(window.innerHeight);
    read();
    window.addEventListener("resize", read);
    return () => window.removeEventListener("resize", read);
  }, [onPage]);

  const baseOrientation: PfOrientation = orientationProp === "auto" ? (view.width > 0 && view.width <= 640 ? "TB" : "LR") : orientationProp;
  const sizeFor = (value: PfOrientation): "wide" | "narrow" | "phone" => (value === "TB" ? "phone" : view.width > 0 && view.width <= 1060 ? "narrow" : "wide");
  const tall = minScale !== undefined && !fitVisible;

  const graph = useMemo(() => {
    const full = pfSchemeGraph(route);
    if (!only) return full;
    return { nodes: full.nodes.filter((node) => only.has(node.key)), links: full.links.filter((link) => only.has(link.from) && only.has(link.to)) };
  }, [route, only]);
  const groups = useMemo(() => new Map(etkPfGroups(route, list, batch).map((group) => [group.key, group])), [route, list, batch]);
  const need = useMemo(() => etkPfNeed(route, batch), [route, batch]);
  const inputsOf = useMemo(() => new Map(etkRouteDiagram(route).columns.flatMap((column) => column.boxes).map((box) => [box.key, box.inputs])), [route]);
  const nodeOf = useMemo(() => new Map(graph.nodes.map((node) => [node.key, node])), [graph]);

  // Раскладка (pfSchemeChoose): полные блоки по измеренным размерам (первый кадр — оценка pfBlockSize), комплекты в две
  // подколонки или свёрнутые блоки — когда полные не читаются; подписи стрелок меряются шрифтом экрана.
  const measure = useMemo(() => labelMeasure(), []);
  // Эскизы в блоках. Показывать ли, пока сотрудник не выбрал сам, решают ОЦЕНКИ высот блоков и место на экране, а не замер
  // уже нарисованной схемы: иначе схема с эскизами и без них переключали бы друг друга.
  const shown = view.width > 0 && (onPage || avail > 0);
  const pictures = useMemo(() => {
    const map = new Map<string, BlockSketch>();
    if (!sketches || !art || !shown) return map;
    graph.nodes.forEach((node) => {
      const group = groups.get(node.key);
      const sketch = group ? blockSketchOf(art(group, (inputsOf.get(node.key) ?? []).map((input) => input.text))) : null;
      if (sketch) map.set(node.key, sketch);
    });
    return map;
  }, [Boolean(sketches), art, shown, graph, groups, inputsOf]); // eslint-disable-line react-hooks/exhaustive-deps
  const sketchRoom = { width: view.width, height: onPage ? Math.max(PF_PAGE_MIN, screenHigh - PF_PAGE_FRAME) : avail };
  const sketchGuess = useMemo(() => {
    const metrics = PF_BLOCK[sizeFor(baseOrientation)];
    return new Map(graph.nodes.map((node) => {
      const own = pfBlockSize(node, metrics), sketch = pictures.get(node.key);
      // Длинное название — вторая строка; ход производства — метка, полоса и кто делает.
      const extra = (node.name.length * 8 > metrics.width - 110 ? 18 : 0) + (progress?.[node.key] ? 48 : 0);
      return [node.key, { width: own.width, height: own.height + extra + (sketch ? sketchHeight(sketch, metrics.width) : 0) }];
    }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [graph, pictures, progress, baseOrientation, view.width <= 1060]);
  const heldSketches = useRef(false);
  const sketchesFit = useMemo(() => {
    if (!pictures.size || baseOrientation === "TB") return false;
    const guess = pfSchemeChoose(graph, sketchRoom, { orientation: "LR", size: sizeFor("LR"), compact: false, bigger: true, sizes: sketchGuess, measure, fit: { ...FIT, min: PF_ART_MIN_SCALE, max: 1 } });
    return guess.fit.scale >= PF_READABLE_SCALE - (heldSketches.current ? PF_ART_HOLD : 0);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [graph, pictures, sketchGuess, baseOrientation, sketchRoom.width, sketchRoom.height, measure]);
  heldSketches.current = sketchesFit;
  const sketchesOn = pictures.size > 0 && (sketches?.choice ?? sketchesFit);
  const lastSketchSplit = useRef<boolean | undefined>(undefined);
  // Прошлый выбранный вид — запас у порогов (PF_MODE_HYSTERESIS): окно, дрогнувшее на 1–2 px, вид не переключает.
  const lastMode = useRef<{ compact: boolean; split: boolean } | undefined>(undefined);
  const mixedOk = fitVisible && Boolean(mine) && compactProp === "auto";
  const lastOrientation = useRef<PfOrientation | undefined>(undefined);
  const scheme = useMemo(() => {
    const plan = (orientation: PfOrientation) => {
      const size = sizeFor(orientation);
      const sizes = (compact: boolean) => {
        const measured = sizesOf.get(`${size}|${compact ? "c" : "f"}`);
        if (measured) return measured;
        // Свёрнутые блоки со второй строкой до замера: оценка выше на строку.
        if (compact && compactFooter) {
          const base = PF_BLOCK[size === "phone" ? "phone" : "compact"];
          return new Map(graph.nodes.map((node) => [node.key, { width: base.width, height: base.compact + PF_COMPACT_FOOTER }]));
        }
        return undefined;
      };
      const fitOptions: PfFitOptions = { ...(size === "phone" ? FIT_PHONE : FIT), max: onPage ? 1 : view.width >= 1800 ? 1.4 : 1.15, ...(tall || onPage ? { byWidthOnly: true } : {}) };
      const fitView = avail > 0 ? { width: view.width, height: avail } : view;
      const chosen = pfSchemeChoose(graph, view.width > 0 ? fitView : { width: 0, height: 0 }, {
        orientation, size, compact: compactProp === "auto" ? undefined : compactProp, fit: fitOptions, sizes, measure, previous: lastMode.current,
        heightFloor: avail > 0, ...(minScale !== undefined ? { readable: minScale } : {}),
      });
      const plain = { ...chosen, orientation, size, mixed: false, cls: `${size}|${chosen.compact ? "c" : "f"}` };
      // Полные блоки не читаются в видимой высоте: свой блок полный, остальные свёрнуты — до того, как свернуть все.
      if (mixedOk && view.width > 0 && chosen.compact && minScale !== undefined) {
        const metrics = size === "phone" ? PF_BLOCK.phone : PF_BLOCK.compact;
        const cls = `${size}|m`;
        const sizesMixed = () => (sizesOf.get(cls)
          ?? new Map(graph.nodes.map((node) => [node.key, pfBlockSize(node, metrics, node.key !== mine)])));
        const mixed = pfSchemeChoose(graph, view.width > 0 ? fitView : { width: 0, height: 0 }, {
          orientation, size, compact: true, fit: fitOptions, sizes: sizesMixed, measure, previous: lastMode.current, heightFloor: avail > 0, readable: minScale,
        });
        if (mixed.fit.scale >= minScale - 0.005) return { ...mixed, orientation, size, mixed: true, cls };
      }
      return plain;
    };
    if (sketchesOn) {
      const size = sizeFor(baseOrientation), cls = `${size}|s`;
      // В окне листа — целиком в видимую высоту; на странице — в экран, но не мельче читаемого: окно схемы растёт за ней.
      const chosen = pfSchemeChoose(graph, sketchRoom, {
        orientation: baseOrientation, size, compact: false, bigger: true, sizes: () => sizesOf.get(cls) ?? sketchGuess, measure, heightFloor: onPage,
        previous: lastSketchSplit.current === undefined ? undefined : { compact: false, split: lastSketchSplit.current },
        fit: { ...(size === "phone" ? FIT_PHONE : FIT), min: PF_ART_MIN_SCALE, max: onPage ? 1 : view.width >= 1800 ? 1.4 : 1.15 },
      });
      lastSketchSplit.current = chosen.layout.split;
      return { ...chosen, orientation: baseOrientation, size, mixed: false, cls };
    }
    let result = plan(baseOrientation);
    // Планшет, задание монтажника: слева направо, пока так читается (подписи не мельче `minScale`), иначе сверху вниз.
    if (orientationProp === "auto" && minScale !== undefined && baseOrientation === "LR" && view.width > 0) {
      const need = minScale + (lastOrientation.current === "TB" ? 0.04 : 0);
      if (result.fit.scale < need) {
        const down = plan("TB");
        if (down.fit.scale > result.fit.scale) result = down;
      }
    }
    if (view.width > 0) { lastMode.current = { compact: result.compact, split: result.layout.split }; lastOrientation.current = result.orientation; }
    return result;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [graph, baseOrientation, orientationProp, minScale, compactProp, sizesOf, mine, fitVisible, view.width, view.height, avail, onPage, measure, sketchesOn, sketchGuess, sketchRoom.height]);
  const { layout, fit, compact, orientation, size, mixed } = scheme;

  // Масштаб и сдвиг: выбранный (кнопки, колесо; помнится) или «вписать»; сдвиг — рукой, от центра схемы.
  const scale = zoom.scale ?? Math.max(fit.scale, minScale ?? 0);
  const room = { width: view.width > 0 ? view.width : layout.width * scale + 64, height: view.height > 0 ? view.height : layout.height * scale + 48 };
  const pads = size === "phone" ? FIT_PHONE : FIT;
  const padsHigh = (pads.padTop ?? 24) + (pads.padBottom ?? 24);
  const rects = useMemo(() => new Map(layout.blocks.map((block) => [block.key, block])), [layout]);
  // Положение схемы без сдвига рукой: по центру окна; схема шире окна (масштаб не мельче `minScale`) — открыта на блоке монтажника.
  const baseAt = (value: number) => {
    const wide = layout.width * value, high = layout.height * value;
    // Рамка схемы по высоте: видимая часть окна листа; схема выше неё (читаемый масштаб не дал сжать) — высота самой схемы.
    const frame = avail > 0 ? (fitVisible ? avail : Math.max(avail, high + padsHigh)) : room.height;
    let bx = (room.width - wide) / 2;
    let by = (pads.padTop ?? 24) + (frame - padsHigh - high) / 2;
    const own = mine ? rects.get(mine) : undefined;
    if (own && minScale !== undefined) {
      const padX = pads.padX ?? 32;
      if (wide > room.width - 2 * padX) bx = clamp(room.width / 2 - (own.x + own.width / 2) * value, room.width - wide - padX, padX);
      if (high > frame - padsHigh) by = clamp(frame / 2 - (own.y + own.height / 2) * value, frame - high - (pads.padBottom ?? 24), pads.padTop ?? 24);
    }
    return { x: bx, y: by };
  };
  const base = baseAt(scale);
  const x = base.x + zoom.dx, y = base.y + zoom.dy;
  // Мельче руками — до того же масштаба, что даёт «Вписать»: с эскизами он бывает меньше PF_ZOOM_MIN.
  const lowest = Math.min(PF_ZOOM_MIN, fit.scale);
  const lowestRef = useRef(lowest);
  lowestRef.current = lowest;
  const baseRef = useRef(baseAt);
  baseRef.current = baseAt;
  const transform = useRef({ x, y, scale });
  transform.current = { x, y, scale };

  const setScale = useCallback((next: number | null, at?: { x: number; y: number }) => {
    setZoomState((previous) => {
      if (next == null) return { scale: null, dx: 0, dy: 0 };
      const value = clamp(next, lowestRef.current, PF_ZOOM_MAX);
      const now = transform.current;
      // Точка под курсором (или центр окна) остаётся на месте.
      const point = at ?? { x: room.width / 2, y: room.height / 2 };
      const wx = (point.x - now.x) / now.scale, wy = (point.y - now.y) / now.scale;
      const nextBase = baseRef.current(value);
      return { scale: value, dx: point.x - wx * value - nextBase.x, dy: point.y - wy * value - nextBase.y };
    });
    remember(next);
  }, [room.width, room.height, zoomKey]); // eslint-disable-line react-hooks/exhaustive-deps
  // В браузер — после конца жеста (пауза колеса), не на каждый шаг; «Вписать» забывает сразу.
  function remember(next: number | null) {
    if (!zoomKey) return;
    if (saving.current) window.clearTimeout(saving.current.timer);
    if (next == null) { saving.current = null; writePfZoom(zoomKey, null); return; }
    const value = clamp(next, lowestRef.current, PF_ZOOM_MAX), key = zoomKey;
    saving.current = { key, value, timer: window.setTimeout(() => { writePfZoom(key, value); saving.current = null; }, PF_ZOOM_SAVE_DELAY) };
  }
  // Закрыли схему посреди жеста — масштаб всё равно запомнится.
  useEffect(() => () => {
    const pending = saving.current;
    if (pending) { window.clearTimeout(pending.timer); writePfZoom(pending.key, pending.value); }
  }, []);
  const zoomBy = (direction: number) => setScale(Math.round((scale + direction * ZOOM_STEP) * 10) / 10);

  // Размеры блоков — с экрана (offsetHeight не зависит от масштаба): высота от названий, слотов и хода производства.
  useLayoutEffect(() => {
    const node = world.current;
    if (!node) return;
    const map = new Map<string, { width: number; height: number }>();
    node.querySelectorAll<HTMLElement>(":scope > [data-pf]").forEach((element) => {
      if (element.offsetHeight > 0) map.set(element.dataset.pf || "", { width: element.offsetWidth, height: element.offsetHeight });
    });
    if (!map.size) return;
    const known = sizesOf.get(scheme.cls);
    if (known && pfSizesSame(known, map)) return;
    setSizesOf((all) => new Map(all).set(scheme.cls, map));
  });

  // Высота окна схемы вне листа ТК (генератор, задание): по схеме, но не ниже 320 и не ниже края экрана.
  useLayoutEffect(() => {
    const node = canvas.current;
    if (!node) return;
    const top = Math.min(Math.max(node.getBoundingClientRect().top, 0), window.innerHeight / 2);
    const screen = Math.max(320, window.innerHeight - top - 24);
    const width = view.width || layout.width + 64;
    // Задание монтажника (`minScale`): окно схемы — по самой схеме, листается окно, а не схема.
    const natural = tall ? layout.height * Math.max(fit.scale, minScale ?? 0) + padsHigh : layout.height * Math.min(1, (width - 64) / Math.max(1, layout.width)) + 48;
    if (onPage) {
      const page = Math.round(Math.max(PF_PAGE_MIN, layout.height * fit.scale + padsHigh));
      if (page > autoHeight || autoHeight - page > PF_PAGE_SLACK) setAutoHeight(page);
      return;
    }
    const next = Math.round(tall ? Math.max(natural, 200) : clamp(natural, 280, screen));
    if (Math.abs(next - autoHeight) > 2) setAutoHeight(next);
  });

  // Лист ТК: сохранённый масштаб, при котором схема не влезает целиком, при открытии не берётся (края были бы обрезаны) — схема
  // вписана; в браузере он остаётся: на экране шире он ещё пригодится. Решается один раз, когда у окна схемы есть размер.
  const openedAt = useRef(zoom.scale);
  useLayoutEffect(() => {
    if (openedAt.current == null || view.width <= 0) return;
    const saved = openedAt.current;
    openedAt.current = null;
    // Задание монтажника, правка, планирование: масштаб — как оставили (на телефоне схема и так больше окна).
    if (!canvas.current?.parentElement?.parentElement?.classList.contains("etk-scheme-panel") || fitVisible) return;
    const high = onPage ? layout.height * fit.scale + padsHigh : measureAvail() || view.height;
    if (saved > fit.scale && (layout.width * saved > view.width || layout.height * saved > high)) {
      setZoomState((now) => (now.scale === saved ? { scale: null, dx: 0, dy: 0 } : now));
    }
  });

  // Колесо — масштаб у курсора (нативный слушатель: React вешает колесо пассивным, страницу не остановить).
  useEffect(() => {
    const node = canvas.current;
    if (!node) return undefined;
    const wheel = (event: WheelEvent) => {
      // Карточка блока листается сама: колесо над ней схему не масштабирует.
      if (event.target instanceof Element && event.target.closest(".pfs-pop")) return;
      if (!wheelZoom && !event.ctrlKey && !event.metaKey) return;
      event.preventDefault();
      const rect = node.getBoundingClientRect();
      const factor = Math.exp(-event.deltaY * (event.deltaMode === 1 ? 0.05 : 0.0015));
      setScale(transform.current.scale * factor, { x: event.clientX - rect.left, y: event.clientY - rect.top });
    };
    node.addEventListener("wheel", wheel, { passive: false });
    return () => node.removeEventListener("wheel", wheel);
  }, [setScale, wheelZoom]);

  // Фон тянется рукой; щелчок по фону без сдвига снимает выбор. Касание (T5): два пальца — масштаб и сдвиг (щипок);
  // один палец по вертикали листает страницу (touch-action: pan-y), по горизонтали двигает схему; в слое «Вся схема»
  // (`touchPan="scheme"`) один палец двигает схему как мышь. Щипок, начатый на блоке, блок не выбирает.
  const drag = useRef<{ id: number; x: number; y: number; dx: number; dy: number; moved: boolean; touch: boolean } | null>(null);
  const fingers = useRef(new Map<number, { x: number; y: number }>());
  const pinch = useRef<{ dist: number; cx: number; cy: number; scale: number; x: number; y: number } | null>(null);
  const swallowUntil = useRef(0);
  // Один палец двигает схему и по вертикали: слой «Вся схема» или схема выше своего окна (строка и кнопки окна не
  // листаются; на странице — увеличенная рукой: её окно за масштабом не растёт).
  const panAll = touchPan === "scheme" || ((fitVisible || onPage) && layout.height * scale > room.height - padsHigh + 1);
  const local = (event: { clientX: number; clientY: number }) => {
    const rect = canvas.current?.getBoundingClientRect();
    return { x: event.clientX - (rect?.left ?? 0), y: event.clientY - (rect?.top ?? 0) };
  };
  const pinchState = () => {
    const [one, two] = [...fingers.current.values()];
    return { dist: Math.max(1, Math.hypot(one.x - two.x, one.y - two.y)), cx: (one.x + two.x) / 2, cy: (one.y + two.y) / 2 };
  };
  const onPointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    const target = event.target as HTMLElement;
    if (event.pointerType === "touch") {
      fingers.current.set(event.pointerId, local(event));
      if (fingers.current.size === 2) {
        drag.current = null;
        pinch.current = { ...pinchState(), scale: transform.current.scale, x: transform.current.x, y: transform.current.y };
        swallowUntil.current = performance.now() + 250;
        return;
      }
      if (fingers.current.size > 2) return;
    }
    // Слой «Вся схема» (`touchPan="scheme"`): палец, начатый на блоке, тоже двигает схему (нажатие без сдвига выбирает блок).
    const grab = event.pointerType === "touch" && panAll;
    if (event.button !== 0 || target.closest?.(grab ? ".pfs-pop, .pfs-legend, .pfs-overlay *" : "[data-pf], .pfs-pop, .pfs-legend, .pfs-overlay *")) return;
    drag.current = { id: event.pointerId, x: event.clientX, y: event.clientY, dx: zoom.dx, dy: zoom.dy, moved: false, touch: event.pointerType === "touch" };
    // Касание держит цель само (неявный захват): явный захват уводит щелчок с блока на окно.
    if (event.pointerType !== "touch") canvas.current?.setPointerCapture?.(event.pointerId);
  };
  const onPointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    if (fingers.current.has(event.pointerId)) {
      fingers.current.set(event.pointerId, local(event));
      const start = pinch.current;
      if (start && fingers.current.size >= 2) {
        const now = pinchState();
        const value = clamp(start.scale * (now.dist / start.dist), lowestRef.current, PF_ZOOM_MAX);
        // Точка схемы под серединой пальцев в начале жеста остаётся под серединой пальцев — масштаб и сдвиг разом.
        const wx = (start.cx - start.x) / start.scale, wy = (start.cy - start.y) / start.scale;
        const place = baseRef.current(value);
        setZoomState({ scale: value, dx: now.cx - wx * value - place.x, dy: now.cy - wy * value - place.y });
        remember(value);
        swallowUntil.current = performance.now() + 250;
        return;
      }
    }
    const now = drag.current;
    if (!now || now.id !== event.pointerId) return;
    const mx = event.clientX - now.x, my = event.clientY - now.y;
    if (!now.moved && Math.hypot(mx, my) < 4) return;
    now.moved = true;
    // Один палец на странице: вертикаль отдана странице, схема двигается только по горизонтали.
    const pageScroll = now.touch && !panAll;
    setZoomState((previous) => ({ ...previous, dx: now.dx + mx, dy: pageScroll ? previous.dy : now.dy + my }));
  };
  const onPointerUp = (event: React.PointerEvent<HTMLDivElement>) => {
    if (fingers.current.delete(event.pointerId) && pinch.current) {
      if (fingers.current.size < 2) {
        pinch.current = null;
        drag.current = null;
        // Щелчок, которым браузер заканчивает щипок, блок не выбирает.
        swallowUntil.current = performance.now() + 150;
      }
      return;
    }
    const now = drag.current;
    if (!now || now.id !== event.pointerId) return;
    drag.current = null;
    canvas.current?.releasePointerCapture?.(event.pointerId);
    if (now.moved) swallowUntil.current = performance.now() + 150;
    else setPicked(null);
  };
  const onPointerCancel = (event: React.PointerEvent<HTMLDivElement>) => {
    fingers.current.delete(event.pointerId);
    if (fingers.current.size < 2 && pinch.current) { pinch.current = null; swallowUntil.current = performance.now() + 150; }
    drag.current = null;
  };
  const onKeyDown = (event: React.KeyboardEvent<HTMLElement>) => {
    if (event.key === "Escape" && picked) { event.stopPropagation(); setPicked(null); return; }
    if (event.target !== canvas.current) return;
    const pan = (dx: number, dy: number) => { event.preventDefault(); setZoomState((previous) => ({ ...previous, dx: previous.dx + dx, dy: previous.dy + dy })); };
    if (event.key === "+" || event.key === "=") { event.preventDefault(); zoomBy(1); }
    else if (event.key === "-") { event.preventDefault(); zoomBy(-1); }
    else if (event.key === "0") { event.preventDefault(); setScale(null); }
    else if (event.key === "ArrowLeft") pan(48, 0);
    else if (event.key === "ArrowRight") pan(-48, 0);
    else if (event.key === "ArrowUp") pan(0, 48);
    else if (event.key === "ArrowDown") pan(0, -48);
  };

  const idle = Boolean(mine) && !picked && !hover;
  const hot = picked ?? hover ?? mine ?? null;
  const linked = (key: string) => hot === key || layout.edges.some((edge) => (edge.from === hot && edge.to === key) || (edge.to === hot && edge.from === key));
  const names = new Map(graph.nodes.map((node) => [node.key, `ПФ ${node.number}`]));
  const mineSet = new Set(marked ?? []);
  // Блок открытой операции (или блок монтажника): его операции открываются с первого щелчка.
  const active = mine ?? graph.nodes.find((node) => node.ops.some((position) => mineSet.has(position)))?.key;

  const contextOf = (node: PfSchemeNode): PfBlockContext<T> => ({
    key: node.key, number: node.number, name: node.name, node, group: groups.get(node.key),
    operations: node.ops.flatMap((position) => (list[position - 1] ? [{ position, operation: list[position - 1] }] : [])),
    compact, selected: picked === node.key, mine: mine === node.key, orientation, progress: progress?.[node.key],
  });

  const openOp = (key: string, position: number) => {
    if (picked === key || active === key) onPick?.(position);
    else setPicked(key);
  };

  const opLine = (operation: T, position: number, key: string, inCard: boolean) => {
    const name = title(operation);
    const note = opNote?.(operation) ?? "";
    const on = mineSet.has(position);
    const body = <>
      <span className="pfs-ono">{opNumber(operation.position || position)}</span>
      <span className="pfs-oname">{name}</span>
      {note && <small className="pfs-onote">{note}</small>}
    </>;
    const tip = [name, note].filter(Boolean).join(" · ");
    if (!onPick) return <li key={position}><span className={`pfs-op${on ? " on" : ""}`} aria-current={on ? "step" : undefined} title={tip}>{body}</span></li>;
    return <li key={position}><button type="button" className={`pfs-op${on ? " on" : ""}`} aria-current={on ? "step" : undefined} title={tip}
      onClick={(event) => { event.stopPropagation(); if (inCard) onPick(position); else openOp(key, position); }}>{body}</button></li>;
  };

  const progressView = (state: PfBlockProgress) => {
    const word = { done: "сделано", work: "в работе", wait: "ждёт", none: "не назначен" }[state.state];
    const tone = { done: "tone-ok", work: "tone-warn", wait: "tone-neutral", none: "tone-danger" }[state.state];
    const share = state.total ? clamp((state.done ?? 0) / state.total, 0, 1) : 0;
    return <div className="pfs-prog" aria-label={`Ход: ${word}`}>
      <div className="pfs-prog-row"><span className={`pfs-chip ${tone}`}>{word}</span>
        {state.total ? <span className="num"><b>{state.done ?? 0}</b> / {state.total} шт</span> : null}</div>
      {state.total ? <div className="pfs-bar" aria-hidden="true"><i className={state.state} style={{ width: `${share * 100}%` }} /></div> : null}
      {state.who && <div className={`pfs-prog-row pfs-who${state.state === "none" ? " tone-danger" : ""}`}>{state.who}</div>}
    </div>;
  };

  const blockView = (node: PfSchemeNode) => {
    const rect = rects.get(node.key);
    const compact = scheme.compact && !(mixed && node.key === mine);
    const context = { ...contextOf(node), compact };
    const label = `ПФ ${node.number}`;
    const isMine = mine === node.key;
    const sub = [node.kit ? "комплект" : "", node.final ? "изделие" : ""].filter(Boolean);
    const per = Boolean(node.perText) && !node.final;
    // Задание монтажника без выбора: свой блок и соседи обычные, остальные бледные («far»).
    const state = hot ? (linked(node.key) ? (idle ? " nb" : " near") : (idle ? " far" : " dim")) : "";
    const own = blockClassName?.(context);
    const time = pfMinutes(node.unitMinutes, node.unknownOperations);
    const select = () => { if (picked !== node.key) setPicked(node.key); };
    return <section key={node.key} {...blockProps?.(context)} data-pf={node.key} aria-label={`${label} · ${node.name}`} aria-current={active === node.key ? "step" : undefined}
      className={`pfs-block${node.kit ? " kit" : ""}${node.final ? " final" : ""}${compact ? " pfs-compact" : ""}${picked === node.key ? " picked" : ""}${isMine ? " mine" : ""}${progress?.[node.key] ? ` st-${progress[node.key].state}` : ""}${state}${own ? ` ${own}` : ""}`}
      style={{ left: rect?.x ?? 0, top: rect?.y ?? 0, width: scheme.metrics.width }}
      onClick={() => { onBlockClick?.(node.key, context); select(); }}
      onPointerDown={(event) => { touch.current = event.pointerType !== "mouse"; }}
      onMouseEnter={() => !touch.current && setHover(node.key)} onMouseLeave={() => setHover(null)}
      onFocus={() => !touch.current && setHover(node.key)} onBlur={() => setHover(null)}>
      {isMine && <span className="pfs-mine-tag">ваше задание</span>}
      <div className="pfs-bh">
        <button type="button" className="pfs-btitle" aria-expanded={picked === node.key}
          title={`${label} · ${node.name}${picked === node.key ? (onPick ? " — щелчок: открыть первую операцию" : "") : " — щелчок: связи и карточка ПФ"}`}
          onClick={(event) => {
            event.stopPropagation();
            onBlockClick?.(node.key, context);
            // Выбранный (или открытый) блок — щелчок по заголовку открывает его первую операцию.
            if ((picked === node.key || active === node.key) && onPick && node.ops.length) { setPicked(node.key); onPick(node.ops[0]); } else select();
          }}>
          <span className="pfs-bno">{label}</span><span className="pfs-bname">{node.name}</span>
        </button>
        {compact ? (node.perProduct !== 1 && !node.final && !node.kit && <b className="pfs-bper" title={node.perText}>{times(node.perProduct)}</b>)
          : <span className="pfs-btime" title="Время на изделие">{time}</span>}
      </div>
      {!compact && (sub.length > 0 || per) && <div className="pfs-bsub">{sub.join(" · ")}{sub.length > 0 && per ? " · " : ""}
        {per && (node.perProduct !== 1 ? <><b className="pfs-bper">{times(node.perProduct)}</b>{node.perText.slice(times(node.perProduct).length)}</> : node.perText)}</div>}
      {!compact && progress?.[node.key] && progressView(progress[node.key])}
      {sketchesOn && pictures.has(node.key) && <div className="pfs-bart" role="img" aria-label={`Эскиз ${label}`}><SketchPicture sketch={pictures.get(node.key)!} /></div>}
      {!compact && (renderOps ? renderOps(context)
        : context.operations.length > 0 && <ol className="pfs-bops" aria-label={`Операции ${label}`}>
          {context.operations.map(({ position, operation }) => opLine(operation, position, node.key, false))}</ol>)}
      {!compact && blockFooter?.(context)}
      {compact && compactFooter?.(context)}
    </section>;
  };

  // Эскиз выбранного блока для его карточки — один раз на блок: пока схему двигают и масштабируют, он тот же.
  const pickedArt = useMemo(() => {
    const group = picked && props.card !== false ? groups.get(picked) : undefined;
    return group && art ? art(group, (inputsOf.get(group.key) ?? []).map((input) => input.text)) : null;
  }, [picked, props.card, groups, art, inputsOf]);
  // Карточка выбранного блока — рядом с ним, в координатах окна (не масштабируется).
  const card = props.card === false ? null : (() => {
    const node = picked ? nodeOf.get(picked) : undefined;
    const rect = node ? rects.get(node.key) : undefined;
    if (!node || !rect) return null;
    const group = groups.get(node.key);
    const label = `ПФ ${node.number}`;
    const parts = group ? etkPfComponentInputs(group) : [];
    // Комплектующие ПФ (когда схема без блоков комплекта — у «Сложной сборки» они приходят блоками), затем ПФ-входы.
    const ins = [
      ...(route.blocks.some((block) => block.kit) ? [] : parts.map((part) => ({ key: `part:${part.title}`, text: <>{part.text}{part.qty && <> — <i className="num">{part.qty}</i></>}</>, title: part.title }))),
      ...(inputsOf.get(node.key) ?? []).map((input) => ({ key: `pf:${input.label}:${input.text}`, text: <><b>ПФ {input.label}</b> {input.text}{input.times && <i> {input.times}</i>}</>, title: `ПФ ${input.label}: ${input.text}` })),
    ];
    const shown = ins.slice(0, INPUTS_SHOWN);
    const sketch = pickedArt;
    const output = group && group.output.length ? etkPfOutput(group, need.get(node.key) ?? 0) : null;
    const next = layout.edges.filter((edge) => edge.from === node.key).map((edge) => nodeOf.get(edge.to)).filter(Boolean) as PfSchemeNode[];
    const operations = contextOf(node).operations;
    const href = taskHref?.(node.key) ?? null;
    const width = Math.min(260, Math.max(200, room.width - 16));
    const bx = x + rect.x * scale, by = y + rect.y * scale, bw = rect.width * scale;
    // Место карточки (макет 05 — маленькая карточка рядом с блоком): справа, снизу, слева или сверху, у верхнего или
    // нижнего края блока; не закрывать сам блок, его входы и потребителя, если где-то есть свободное место; иначе — место,
    // где она закрывает меньше всего.
    const bh = rect.height * scale, high = Math.min(popHigh, room.height - 16);
    const fit = (x0: number, y0: number) => ({ left: clamp(x0, 8, Math.max(8, room.width - width - 8)), top: clamp(y0, 8, Math.max(8, room.height - high - 8)) });
    const spots = [
      fit(bx + bw + 10, by - 8), fit(bx + bw + 10, by + bh - high + 8), fit(bx, by + bh + 10), fit(bx + bw - width, by + bh + 10),
      fit(bx - width - 10, by - 8), fit(bx - width - 10, by + bh - high + 8), fit(bx, by - high - 10), fit(bx + bw - width, by - high - 10),
      // Рядом места нет (низкое окно, карточка с входами) — угол окна, где она не закрывает ни блок, ни его соседей.
      fit(room.width - width - 8, room.height - high - 8), fit(room.width - width - 8, 8), fit(8, room.height - high - 8), fit(8, 8),
    ];
    const near = new Set(layout.edges.flatMap((edge) => (edge.from === node.key ? [edge.to] : edge.to === node.key ? [edge.from] : [])));
    const covered = (spot: { left: number; top: number }) => layout.blocks.reduce((sum, block) => {
      const gx = x + block.x * scale, gy = y + block.y * scale, gw = block.width * scale, gh = block.height * scale;
      const w = Math.min(spot.left + width, gx + gw) - Math.max(spot.left, gx), h = Math.min(spot.top + high, gy + gh) - Math.max(spot.top, gy);
      return sum + (w > 0 && h > 0 ? w * h * (block.key === node.key ? 1000 : near.has(block.key) ? 200 : 1) : 0);
    }, 0);
    const { left, top } = spots.reduce((best, spot) => (covered(spot) < covered(best) ? spot : best));
    const hasSketch = Boolean(sketch && (sketch.main || sketch.layers));
    const sketchOpen = sketchPick ?? !(sketchesOn && pictures.has(node.key));
    return <div ref={pop} className="pfs-pop" role="group" aria-label={`Карточка ${label}`} style={{ left, top, width }}
      onClick={(event) => event.stopPropagation()}>
      <div className="pfs-pop-head"><h4><span className="pfs-bno">{label}</span> {node.name}</h4>
        <button type="button" className="pfs-pop-x" aria-label="Закрыть карточку ПФ" onClick={() => setPicked(null)}>×</button></div>
      {(node.kit || node.final || node.perText) && <div className="pfs-pop-sub">
        {[node.kit ? "комплект" : "", node.final ? "изделие" : "", !node.final ? node.perText : ""].filter(Boolean).join(" · ")}</div>}
      {shown.length > 0 && <div className="pfs-pop-ins" aria-label="Вход">
        {shown.map((input) => <span key={input.key} className="pfs-pop-in" title={input.title}>{input.text}</span>)}
        {ins.length > shown.length && <span className="pfs-pop-in more" title={ins.slice(INPUTS_SHOWN).map((input) => input.title).join("\n")}>ещё {ins.length - shown.length}</span>}
      </div>}
      {compact && operations.length > 0 && <ol className="pfs-bops" aria-label={`Операции ${label}`}>
        {operations.map(({ position, operation }) => opLine(operation, position, node.key, true))}</ol>}
      {/* Эскиз — после операций: у свёрнутого блока они только здесь и не уходят под рисунок. */}
      {hasSketch && sketchOpen && sketch && <div className="pfs-art" role="img" aria-label={`Эскиз ${label}`}>
        {sketch.main && <SketchPicture sketch={sketch.main} />}
        {sketch.layers && <div dangerouslySetInnerHTML={{ __html: sketch.layers }} />}
        <small>эскиз — на изделие</small>
      </div>}
      <div className="pfs-pop-foot">
        <span>{pfMinutes(node.unitMinutes, node.unknownOperations)}{timeNotSet(node.unitMinutes, node.unknownOperations) ? "" : " на изделие"}</span>
        {next.length > 0 && <span>→ {next.map((item) => `ПФ ${item.number} «${item.name}»`).join(", ")}</span>}
      </div>
      {output && output.qty && <div className="pfs-pop-out" aria-label={`Выход ${label}`} title={output.title || undefined}>
        Выход: <b className="num">{output.qty}</b> на тираж</div>}
      {((onPick || onOpenPf || href) && operations.length > 0 || hasSketch) && <div className="pfs-pop-actions">
        {onPick && operations.length > 0 && <button type="button" className="secondary small" onClick={() => onPick(operations[0].position)}>Открыть операции</button>}
        {onOpenPf && operations.length > 0 && <button type="button" className="secondary small" title="Открыть ЭТК этого ПФ" aria-label="Открыть ЭТК этого ПФ" onClick={() => onOpenPf(node.key)}>ЭТК ПФ</button>}
        {href && operations.length > 0 && <a className="secondary small pfs-pop-link" href={href} title="Открыть задание" aria-label="Открыть задание">Задание</a>}
        {hasSketch && <button type="button" className="secondary small" aria-expanded={sketchOpen} onClick={() => setSketchPick(!sketchOpen)}>
          {sketchOpen ? "Скрыть эскиз" : "Эскиз"}</button>}
      </div>}
    </div>;
  })();

  useLayoutEffect(() => {
    const node = pop.current;
    if (node && node.offsetHeight > 0 && Math.abs(node.offsetHeight - popHigh) > 4) setPopHigh(node.offsetHeight);
  });

  const geometry: PfSchemeGeometry = {
    scale, x, y, view: room, layout, compact, orientation,
    rect: (key) => { const rect = rects.get(key); return rect ? { x: x + rect.x * scale, y: y + rect.y * scale, width: rect.width * scale, height: rect.height * scale } : null; },
  };

  const totals = (() => {
    const final = route.blocks.find((block) => block.final || block.key === route.final);
    const operations = route.blocks.reduce((sum, block) => sum + block.ops.length, 0);
    const minutes = final?.rolled_minutes ?? 0, unknown = final?.rolled_unknown_operations ?? 0;
    return { blocks: route.blocks.length, operations, minutes, unknown };
  })();
  const anyKit = graph.nodes.some((node) => node.kit);
  const anyPer = graph.nodes.some((node) => node.perText && !node.final && !(compact && node.kit)) || layout.edges.some((edge) => edge.label.includes("×"));
  const anyLabel = layout.edges.some((edge) => edge.text);
  // Подсказка ствола комплектов: каждый источник своим названием перед своим («ПФ 6 Резка трубок: ТТК 8/2 — 1 шт; …»).
  const trunkTitle = (to: string) => {
    const bySource = new Map<string, string[]>();
    layout.edges.filter((edge) => edge.trunk && edge.to === to).forEach((edge) => bySource.set(edge.from, [...(bySource.get(edge.from) ?? []), edge.label].filter(Boolean)));
    return `→ ${names.get(to)}: ${[...bySource].map(([from, labels]) => `${names.get(from)} ${nodeOf.get(from)?.name ?? ""}: ${labels.join(", ") || "—"}`).join("; ")}`;
  };
  const wide = room.width > 1100;
  const arrowId = `pfs-arrow-${uid}`, kitArrowId = `pfs-arrow-kit-${uid}`, hotArrowId = `pfs-arrow-on-${uid}`;

  return <section className={`pfs-scheme${orientation === "TB" ? " tb" : ""}${mine ? " worker" : ""}${fitVisible ? " fitvis" : ""}${panAll ? " free" : ""}`} aria-label="Схема полуфабрикатов" onKeyDown={onKeyDown}>
    <div className="pfs-tools">
      {lead}
      {summary && !lead && <span className="pfs-sum"><b>{totals.blocks} ПФ</b> · {totals.operations} {pluralRu(totals.operations, "операция", "операции", "операций")}
        {totals.minutes > 0 || totals.unknown ? <> · <b>{pfMinutes(totals.minutes, totals.unknown)}</b>{timeNotSet(totals.minutes, totals.unknown) ? "" : " на изделие"}
          {batch > 0 && !timeNotSet(totals.minutes, totals.unknown) && <> · {formatTimeTotal(totals.minutes * batch)} на тираж</>}</> : null}</span>}
      {headNote && <span className="pfs-note">{headNote}</span>}
      <span className="pfs-sp" />
      {/* Всегда на месте, пока эскизы выбраны рукой: появляясь от масштаба, строка переносила бы инструменты и меняла масштаб. */}
      {sketches?.choice && sketchesOn && <button type="button" className={`pfs-tiny${fit.scale < PF_READABLE_SCALE - PF_MODE_HYSTERESIS ? "" : " off"}`} onClick={() => { sketches.choose(false); setScale(null); }}>
        Эскизы мелкие — выключить</button>}
      <span className="pfs-zoom" role="group" aria-label="Масштаб схемы">
        <button type="button" aria-label="Схема мельче" title="Мельче" disabled={scale <= lowest + 0.001} onClick={() => zoomBy(-1)}>−</button>
        <span className="pfs-zoom-now" aria-live="polite">{Math.round(scale * 100)} %</span>
        <button type="button" aria-label="Схема крупнее" title="Крупнее" disabled={scale >= PF_ZOOM_MAX - 0.001} onClick={() => zoomBy(1)}>+</button>
        <button type="button" className="pfs-fit" aria-pressed={zoom.scale == null && !zoom.dx && !zoom.dy} title="Вся схема в окне" onClick={() => setScale(null)}>Вписать</button>
      </span>
      {sketches && pictures.size > 0 && <label className="pfs-switch" title="Рисунок полуфабриката в каждом блоке">
        <input type="checkbox" role="switch" checked={sketchesOn} onChange={(event) => { sketches.choose(event.target.checked); setScale(null); }} />Эскизы</label>}
      {actions && <span className="pfs-actions">{actions}</span>}
    </div>
    <div className="pfs-canvas" ref={canvas} tabIndex={0} role="group"
      aria-label={`Схема ПФ: ${graph.nodes.length} ${pluralRu(graph.nodes.length, "блок", "блока", "блоков")}; тяните фон, колесо — масштаб`}
      style={{ ["--pf-auto-h" as string]: autoHeight ? `${autoHeight}px` : undefined,
        ["--pf-avail-h" as string]: avail > 0 ? `${avail}px` : undefined, ["--pf-need-h" as string]: avail > 0 ? `${Math.ceil(layout.height * scale + padsHigh)}px` : undefined }}
      onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={onPointerUp} onPointerCancel={onPointerCancel}
      onClickCapture={(event) => { if (performance.now() < swallowUntil.current) { event.stopPropagation(); event.preventDefault(); } }}
      onContextMenu={(event) => { if (touch.current) event.preventDefault(); }}>
      <div className={`pfs-world${hot ? " hot" : ""}`} ref={world}
        style={{ width: layout.width, height: layout.height, transform: `translate(${Math.round(x * 10) / 10}px, ${Math.round(y * 10) / 10}px) scale(${scale})` }}>
        <svg className="pfs-edges" width={Math.max(1, layout.width)} height={Math.max(1, layout.height)} aria-hidden="true">
          <defs>
            <marker id={arrowId} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,1 L10,5 L0,9 z" className="pfs-head" /></marker>
            <marker id={kitArrowId} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M0,1 L10,5 L0,9 z" className="pfs-head kit" /></marker>
            <marker id={hotArrowId} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M0,1 L10,5 L0,9 z" className="pfs-head on" /></marker>
          </defs>
          {/* Связи выбранного (наведённого) блока — поверх остальных, каждая своей линией от источника до потребителя:
              общая шина комплектов сама по себе не говорит, какой комплект куда идёт. */}
          {[...layout.edges].map((edge) => ({ edge, on: hot != null && (edge.from === hot || edge.to === hot) }))
            .sort((a, b) => Number(a.on) - Number(b.on) || Number(b.edge.kit) - Number(a.edge.kit)).map(({ edge, on }) =>
              <path key={`${edge.from}>${edge.to}`} d={edge.path} data-edge={`${edge.from}>${edge.to}`} markerEnd={`url(#${on ? hotArrowId : edge.kit ? kitArrowId : arrowId})`}
                className={`pfs-edge${edge.kit ? " kit" : ""}${on ? " on" : hot ? " dim" : ""}`} />)}
          {/* Подсказка стрелки — полная подпись: невидимая широкая линия поверх (сама схема мышь не ловит). Стрелки
              комплектов на общей шине и в стволе идут по общим отрезкам: у них подсказка — у подписи и в карточке ПФ. */}
          {layout.edges.filter((edge) => !(edge.kit && (layout.bus || edge.trunk))).map((edge) => <path key={`h:${edge.from}>${edge.to}`} d={edge.path} className="pfs-edge-hit">
            <title>{`${names.get(edge.from)} → ${names.get(edge.to)}${edge.label ? `: ${edge.label}` : ""}`}</title>
          </path>)}
        </svg>
        {layout.edges.filter((edge) => edge.text && edge.labelAt).map((edge) => <span key={`l:${edge.from}>${edge.to}`}
          className={`pfs-label${edge.labelAt!.align === "start" ? " start" : ""}${edge.kit ? " kit" : ""}${hot && edge.from !== hot && edge.to !== hot ? " dim" : ""}`}
          title={edge.trunk ? trunkTitle(edge.to) : `${names.get(edge.from)} → ${names.get(edge.to)}: ${edge.label}`}
          style={{ left: edge.labelAt!.x, top: edge.labelAt!.y }}>{edge.text}</span>)}
        {graph.nodes.map(blockView)}
      </div>
      {overlay && <div className="pfs-overlay">{overlay(geometry)}</div>}
      {card}
    </div>
    {orientation === "LR" && <div className="pfs-foot">
      <div className="pfs-legend" aria-label="Обозначения">
        {anyKit && props.kitLegend !== false && <span><i className="kit" />комплект — набор деталей на всё изделие</span>}
        <span><i className="final" />изделие</span>
        {anyPer && <span><b>×N</b> — штук на одну штуку следующего ПФ (изделия)</span>}
        {anyLabel && <span>подпись у стрелки — что передаётся (полностью — в подсказке)</span>}
        {layout.bus && <span>линии комплектов идут общей шиной — связи блока видны по щелчку</span>}
      </div>
      {wide && <div className="pfs-hint">тяните фон — двигать · {wheelZoom ? "колесо" : "Ctrl + колесо"} — масштаб · щелчок по блоку — {compact ? "его операции" : "связи и карточка"}</div>}
    </div>}
    {footer && <div className="pfs-pin">{footer}</div>}
  </section>;
}
