import { Component, useMemo, useState, type ErrorInfo, type ReactNode } from "react";
import type { EtkRoute } from "./api";
import type { PfArt } from "./etkPfArt";
import { etkRoutePathDiagram, type EtkPfGroup, type EtkPfOperation } from "./etkRoute";
import { useEtkChoice } from "./etkFold";
import { useNarrow } from "./EtkSheetShell";
import { PageWindow } from "./PageWindow";
import { PfScheme, pfZoomStorageKey, type PfBlockProgress, type PfSchemeProps } from "./PfScheme";
import "./EtkRouteDiagram.css";

/* Схема ПФ — навигация ЭТК и схема генератора. С TC-E (12.12) это тонкая обёртка над PfScheme (макеты TC-MOCK 01/02/05):
   одна схема, вписанная в окно, фон тянется рукой, колесо — масштаб, «− % +» и «Вписать»; боковой прокрутки и «‹ ›»
   больше нет. Props прежние, поэтому GenPfScheme и TcGenerator не меняются. Из прежнего поведения осталось:
   - первый щелчок по блоку выбирает ПФ (связи и соседи горят), щелчок по операции выбранного ПФ открывает её, Esc и
     щелчок по фону снимают выбор; наведение подсвечивает связи;
   - в задании монтажника (без `onPick`) операции не открываются, его ПФ отмечен «ваше задание», его операции
     (`marked`) подсвечены; по умолчанию показан его путь (входы, его ПФ и дальше до изделия): его блок, соседи обычные,
     остальные бледные; «Вся схема» открывает весь маршрут слоем на всё окно (двигается и масштабируется пальцами,
     закрывается × и «← Назад»); колесо в задании листает страницу, масштаб — Ctrl + колесо. На планшете и телефоне
     (окно до 1100 px, T5) подписи блоков не мельче 11 / 12 px: слева направо, пока так читается, иначе сверху вниз;
     под схемой — строка «Получить / Сдать» (`strip`);
   - схема упала — ЭТК открыта, сохранённый масштаб забыт, «Показать схему снова». */

type DiagramProps<T> = {
  route: EtkRoute;
  list: T[];
  batch: number;
  /** 1-based позиция открытой операции в `list`. */
  current: number;
  /** Подсвеченные операции (1-based): задание монтажника; по умолчанию — открытая `current`. */
  marked?: number[];
  /** Открыть операцию; нет — схема только показывает (задание монтажника). */
  onPick?: (position: number) => void;
  /** Название операции в блоке — своё, из генератора. */
  title: (operation: T) => string;
  /** Короткая пометка операции («шаг 20 мм») — в подсказке и в карточке блока. */
  opNote?: (operation: T) => string;
  /** «ЭТК ПФ» в карточке блока; нет — кнопки нет. */
  onOpenPf?: (key: string) => void;
  /** Ссылка на задание этого ПФ; нет задания — кнопки нет. */
  taskHref?: (key: string) => string | null;
  /** Эскиз ПФ (etkPfArt) — в карточке выбранного блока. */
  art: (group: EtkPfGroup, inputs: string[]) => PfArt | null;
  /** Кнопки в строке инструментов («Править ПФ», «Во весь экран»). */
  actions?: ReactNode;
  /** Итог схемы в строке инструментов; нет — его пишет тот, кто встроил схему (генератор). */
  heading?: boolean;
  /** Ход производства по ключу блока (TC-E T3a): на блоке «сделано / в работе / ждёт», «N / M шт», кто. */
  progress?: Readonly<Record<string, PfBlockProgress>>;
  /** Итог хода производства в шапке схемы («Задание ПЗ-0003: сделано 2 из 6 ПФ · …»); пусто — нет. */
  headNote?: string;
  /** Чья схема (id карточки ЭТК): масштаб, выбранный рукой, помнится для неё и вида (лист / задание); нет — не помнится
   *  (генератор). */
  zoomKey?: string;
  /** Задание монтажника: строка под схемой «Получить … Сдать …» (PfWorkerStrip). */
  strip?: ReactNode;
  /** Переключатель «Эскизы»: рисунок ПФ в каждом блоке (лист ТК); выбор помнится за сотрудником. */
  sketches?: boolean;
};

/** Подписи блоков не мельче: 14 px × масштаб ≥ 12 px на телефоне и ≥ 11 px на планшете (T5, измерено на экране). */
export const PF_TOUCH_MIN_SCALE = { phone: 0.86, tablet: 0.8 } as const;

/** Весь маршрут на всё окно (T5): двигается и масштабируется пальцами, закрывается × и «← Назад» (кнопка «Назад» браузера
 *  не подключена: оболочка по popstate перечитывает страницу и закрыла бы окно задания). */
function WholeSchemeLayer({ close, children }: { close: () => void; children: ReactNode }) {
  return <PageWindow label="Вся схема" size="table" replace close={close}>
    <div className="pfw-layer">
      <div className="pfw-head">
        <button type="button" className="pfw-back secondary small" onClick={close}>← Назад</button>
        <h2>Вся схема</h2>
        <button type="button" className="pfw-x" aria-label="Закрыть схему" onClick={close}>×</button>
      </div>
      {children}
    </div>
  </PageWindow>;
}

/** Забыть выбранный масштаб схемы (лист ТК и задание): после падения схемы масштаб, при котором она упала, не
 *  возвращается. Старые ключи (до TC-E) тоже. */
export function clearEtkDiagramZoom() {
  try {
    const prefix = pfZoomStorageKey("");
    const keys = Array.from({ length: window.localStorage.length }, (_, at) => window.localStorage.key(at) ?? "")
      .filter((key) => key.startsWith(prefix) || key.startsWith("etk-dag-zoom:"));
    keys.forEach((key) => window.localStorage.removeItem(key));
  } catch { /* приватное окно */ }
}

/** Схема упала (обход 08.12, techcards1:TC-01): ЭТК остаётся открытой, сохранённый масштаб забывается, «Показать схему
 *  снова» рисует её заново. */
class DiagramBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error: unknown, info: ErrorInfo) {
    clearEtkDiagramZoom();
    console.error("ERP: схема ПФ не нарисовалась", error, info.componentStack);
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return <section className="etk-route" aria-label="Схема полуфабрикатов">
      <p className="error-banner" role="alert">Схема ПФ не нарисовалась из-за ошибки — операции ЭТК открываются как обычно. Сообщите в техотдел.</p>
      <button type="button" className="secondary small" onClick={() => this.setState({ failed: false })}>Показать схему снова</button>
    </section>;
  }
}

export function EtkRouteDiagram<T extends EtkPfOperation & { position?: number }>(props: DiagramProps<T>) {
  return <DiagramBoundary><RouteScheme {...props} /></DiagramBoundary>;
}

function RouteScheme<T extends EtkPfOperation & { position?: number }>({ route, list, batch, current, marked, onPick, title, opNote, onOpenPf, taskHref, art, actions, heading = true, progress, headNote, zoomKey, strip, sketches = false }: DiagramProps<T>) {
  const active = route.blocks.find((block) => block.ops.includes(current))?.key;
  const task = !onPick;
  // Задание: только путь монтажника; «Вся схема» — весь маршрут слоем на всё окно.
  const [whole, setWhole] = useState(false);
  const [sketchChoice, chooseSketches] = useEtkChoice("pf-sketches");
  const touch = useNarrow(1101);
  const phone = useNarrow(641);
  const path = useMemo(() => (task && active
    ? new Set(etkRoutePathDiagram(route, active).columns.flatMap((column) => column.boxes.map((box) => box.key)))
    : undefined), [task, active, route]);
  const hidden = path ? route.blocks.length - path.size : 0;
  const toggle = task && active ? <button type="button" className="secondary small" aria-haspopup="dialog" onClick={() => setWhole(true)}>
    {hidden > 0 ? `Вся схема · ещё ${hidden}` : "Вся схема"}</button> : null;
  const minScale = task && touch ? (phone ? PF_TOUCH_MIN_SCALE.phone : PF_TOUCH_MIN_SCALE.tablet) : undefined;
  const hint = task && active ? <span className="pfs-sum pfs-hint-line">Ваш блок выделен; рядом — откуда приходит и куда сдавать.</span> : undefined;
  const scheme = (extra: Partial<PfSchemeProps<T>>) => <PfScheme route={route} list={list} batch={batch} title={title} opNote={opNote} marked={marked ?? [current]} onPick={onPick}
    onOpenPf={onOpenPf} taskHref={taskHref} art={art} summary={heading} progress={progress} mine={task ? active : undefined}
    sketches={sketches && !task ? { choice: sketchChoice, choose: chooseSketches } : undefined} {...extra} />;
  return <>
    {scheme({ actions: toggle || actions ? <>{toggle}{actions}</> : undefined, lead: touch ? hint : undefined, only: path, minScale, fitVisible: task && touch && !phone, compact: task && phone ? true : "auto",
      zoomKey: zoomKey ? `${zoomKey}:${task ? "task" : "card"}` : undefined, wheelZoom: !task, headNote: headNote || undefined, footer: strip })}
    {whole && <WholeSchemeLayer close={() => setWhole(false)}>{scheme({ wheelZoom: true, touchPan: "scheme", orientation: "auto", summary: false })}</WholeSchemeLayer>}
  </>;
}

/* ── Прежняя раскладка колонками (до TC-E): чистые функции остались для тестов etkRoute.test.tsx; схема ими больше не
   пользуется. ── */

/** Ширина компактной колонки прежней схемы. */
export const COLUMN_MIN = 280;
export const COLUMN_MAX = 520;
export const OPEN_MIN = 560;
export const OPEN_MAX = 820;
const OPEN_RATIO = 1.6;
export const GAP = 288;
const PAD = 12;
export const ZOOM_MIN = 0.5;
const clamp = (value: number, low: number, high: number) => Math.min(high, Math.max(low, value));

/** Масштаб «вписать по высоте» прежней схемы: шагом 5 %, от ZOOM_MIN до 1. */
export function etkDiagramFit(height: number, room: number): number {
  if (height <= 0 || room <= 0) return 1;
  return clamp(Math.floor((room / height) * 20) / 20, ZOOM_MIN, 1);
}

/** Ширины колонок прежней схемы в один ряд. */
export function etkDiagramWidths(open: boolean[], room: number, gap = GAP, pad = PAD): number[] {
  const count = open.length, opened = open.filter(Boolean).length;
  if (!count) return [];
  const avail = room - pad * 2 - (count - 1) * gap;
  if (room <= 0) return open.map((wide) => (wide ? OPEN_MIN : COLUMN_MIN));
  let narrow = avail / (count - opened + opened * OPEN_RATIO);
  let wide = clamp(narrow * OPEN_RATIO, OPEN_MIN, OPEN_MAX);
  if (count > opened) narrow = (avail - wide * opened) / (count - opened);
  narrow = clamp(Math.floor(narrow), COLUMN_MIN, COLUMN_MAX);
  if (count === opened) wide = clamp(avail / count, OPEN_MIN, OPEN_MAX);
  return open.map((on) => (on ? Math.floor(wide) : narrow));
}
