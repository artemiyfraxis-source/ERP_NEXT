import { createContext, Fragment, memo, useCallback, useContext, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent as ReactKeyboardEvent, type MouseEvent as ReactMouseEvent, type PointerEvent as ReactPointerEvent, type ReactNode, type UIEvent as ReactUIEvent, type WheelEvent as ReactWheelEvent } from "react";
import { selectRange } from "./bulk";
import { EMPTY, displayCell, formatNumber } from "./format";
import { matchesSearch, searchRows } from "./searchText";
import { LoadMore } from "./LoadMore";
import { useColumnViews } from "./ColumnViews";
import { loadPersonalViews, migrateLocalView, resetPersonalView, savePersonalView } from "./personalViews";
import {
  CELL_PAD, CHUNK_ROWS, HEAD_HEIGHT, ROW_HEIGHT, SELECT_WIDTH, canvasMeasure, captionFloors, chunksOf, fullWidths, growCaps, levelWidths, longestTexts, naturalWidths,
  type LevelColumn, type LevelTable,
} from "./blockLayout";
import { RowActionMenu } from "./RowActionMenu";

/* Общая таблица разделов — то, что в SUPPLYMAP давал лист Google и портальные таблицы (portalGetView,
   portalSaveUserCols): поиск по всем словам, фильтр по значениям колонки, сортировка по заголовку,
   быстрые отборы-чипы, группировка, выбор строк с массовыми действиями, свои колонки, выгрузка в Excel,
   раскрытие строки под форму. Данные — уже загруженные строки страницы; сервер по-прежнему отдаёт их
   страницами, таблица работает с тем, что на экране. */

export type CellValue = string | number | null | undefined;

export interface DataColumn<T> {
  key: string;
  title: string;
  /** Значение для поиска, фильтра, сортировки и выгрузки. */
  value: (row: T) => CellValue;
  /** Как показать ячейку; по умолчанию — само значение. */
  render?: (row: T) => ReactNode;
  /** Выпадающий фильтр по значениям этой колонки. */
  filter?: boolean;
  /** Числовая колонка: сортировка по числу, выравнивание вправо. */
  numeric?: boolean;
  /** Колонка скрыта, пока пользователь её не включит. */
  hidden?: boolean;
  /** Колонка попадает в Excel, даже когда скрыта (остальные — как видны); `false` — никогда (кнопка действия, не данные). */
  export?: boolean;
  /** Ключ сортировки, когда `value` (фильтр, поиск) — слово группы: число, сравнивается как число («Просрочена на 9 дн.»
      раньше «на 29 дн.» по дням, а не по буквам). Необязательно; без него сортировка по `value`. */
  sortValue?: (row: T) => number | null;
  /** Значение ячейки в Excel, когда `value` (сортировка, поиск) — сырое: «годно» вместо «ok», «08.12.2026» вместо ISO,
      «1,22» с запятой. По умолчанию — `value`. */
  exportValue?: (row: T) => CellValue;
  /** Длинный текст с переносом. */
  wrap?: boolean;
  /** Ширина колонки (px) — чтобы несколько таблиц одной страницы шли колонка в колонку. */
  width?: number | string;
  /** Колонка забирает свободную ширину таблицы (длинное название, назначение, подробности) — но не больше своего самого
      длинного текста с небольшим запасом: остальное уходит в пустую колонку справа, чтобы статус и действие стояли рядом
      с данными и на 2560. Без `grow` колонки идут по содержимому, остаток ширины — в ту же пустую колонку. */
  grow?: boolean;
  /** Самая узкая ширина текста колонки с переносом (`wrap`); у `grow`, пока места не хватает, по умолчанию 240 px. */
  minWidth?: number | string;
  /** С какой ширины текст колонки с переносом (`wrap`) переносится; по умолчанию — по экрану, 240–520 px. `width` у
      такой колонки — нижняя граница: короче `maxWidth` текст идёт одной строкой. */
  maxWidth?: number | string;
  /** Выравнивание ячеек; числовая колонка — вправо. */
  align?: "left" | "center" | "right";
  /** Подсказка при наведении на заголовок (например, полное название при сокращённом). */
  hint?: string;
  /** Правка ячейки прямо в таблице, как в Google Таблицах (по выбору колонки; без неё ячейка только для чтения). */
  edit?: DataCellEdit<T>;
  /** Свой столбец пользователя («+ Столбец»): в «Колонках» у него кнопка «Удалить» — экран спрашивает подтверждение. */
  remove?: () => void;
  /** Считается из других данных («Почему здесь», диапазон, статус карточки): в таблице с правкой ячейка выглядит
      только для чтения. */
  computed?: boolean;
}

export interface DataCellOption {
  value: string;
  label: string;
  /** Как ещё пишут этот вариант при вводе и вставке («22», «22 AWG», «0,35»). */
  aliases?: string[];
}

export interface DataCellEdit<T> {
  /** Записать значение ячейки тем же путём, что окно записи (со старым значением для проверки). Отказ — Error с текстом
      для ячейки: введённое остаётся в поле. */
  save: (row: T, value: string) => Promise<unknown>;
  /** Текст в поле правки; по умолчанию — значение колонки. */
  value?: (row: T) => string;
  /** Можно ли править ячейку этой строки (у записи есть такое поле…); по умолчанию — да. */
  enabled?: (row: T) => boolean;
  /** Ячейка — выбор из списка (сечение из таблицы сечений, категория, вкладка): правка — выпадающий список в ячейке,
      `value` — значение варианта. Ввод буквы выбирает первый вариант на неё, вставка и Ctrl+D ищут вариант по значению,
      подписи или `aliases`. */
  options?: (row: T) => DataCellOption[];
}

export interface DataPreset<T> {
  label: string;
  test: (row: T) => boolean;
}

export interface DataBulkAction<T> {
  label: string;
  run: (rows: T[]) => void | Promise<unknown>;
  disabled?: (rows: T[]) => boolean;
  /** Действие не относится к выбранным строкам — кнопки нет вовсе (а не серой). */
  hidden?: (rows: T[]) => boolean;
  /** Необязательно: надпись кнопки по выбранным строкам («Отгрузить выбранные (2 · 30 шт)»); без неё — `label`. */
  text?: (rows: T[]) => string;
  /** Необязательно: подсказка кнопки по выбранным строкам — например, почему она выключена. */
  hint?: (rows: T[]) => string | undefined;
}

export interface DataTableProps<T> {
  rows: T[];
  columns: DataColumn<T>[];
  rowKey: (row: T) => string;
  /** Ключ для запоминания колонок, отбора и сортировки у пользователя (localStorage). */
  storageKey?: string;
  /** Личный вид на сервере (personalViews.ts, вместе со `storageKey`): колонки, порядок, ширины, сортировка идут за
      человеком на любой компьютер; localStorage — копия на случай без связи, прежняя настройка браузера переезжает
      на сервер один раз; «Сбросить вид» снимает личный вид. */
  personalKey?: string;
  /** Ключ общего набора столбцов (сервер, один на всех): «Сохранить для всех» в «Колонках» пишет его, «Только нужные»
      возвращает к нему. Первая колонка — опознаватель записи (Марка, Артикул) — всегда видна. Без `ColumnViewsProvider` — нет. */
  sharedKey?: string;
  /** Legacy raw-field keys mapped to the parsed columns of a split catalog; new saves use the current keys. */
  sharedColumnAliases?: Record<string, readonly string[]>;
  label?: string;
  presets?: DataPreset<T>[];
  /** Чип, открытый по умолчанию (пока пользователь не выбрал другой чип; «Все» не запоминается). */
  defaultPreset?: string;
  /** Выбранное «Все» тоже запоминается (без него «Все» при следующем открытии уступает `defaultPreset`). */
  rememberAll?: boolean;
  /** Поиск нашёл и то, что скрыл чип: слова о скрытом («ещё 3 в задачах»), рядом — «показать»; пустая строка — молчать. */
  presetHides?: (count: number, preset: string) => string;
  /** Счётчики чипов — по строкам, прошедшим поиск и фильтры колонок (без самого чипа), как issFilterRender_ в
      SUPPLYMAP. По умолчанию — по всем строкам. */
  presetCountsFollowSearch?: boolean;
  /** Что считают чипы: по умолчанию — строки; с ключом — разные его значения («Не уехали · 9» — отправок, а не строк КБ). */
  presetCountBy?: (row: T) => string;
  /** Сортировка по убыванию тоже держит пустые ячейки внизу (как сортировка внутри групп). По умолчанию выключено:
      без группировки убывание переворачивает и пустые наверх, как было. */
  emptiesLast?: boolean;
  groupBy?: (row: T) => string;
  /** Подпись заголовка группы (по умолчанию — её имя); например, заказ и поставщик. */
  /** Третий аргумент — все строки после поиска и фильтров, до разбиения на страницы. */
  groupLabel?: (name: string, rows: T[], filteredRows: T[]) => ReactNode;
  /** Status after the ordinary group row's count, also visible when folded. */
  groupNote?: (name: string, rows: T[]) => ReactNode;
  /** Parent headers above ordinary table groups, in first-seen parent order. Parent headers have no selection checkbox. */
  groupParent?: (row: T) => string;
  groupParentLabel?: (name: string, rows: T[], filteredRows: T[]) => ReactNode;
  /** Aligned ordinary-table group cells, keyed by column. Unspecified cells are empty; null omits the group header.
      Raw row values still drive search, filters and export. The fourth argument follows the visible header order. */
  groupCells?: (name: string, rows: T[], filteredRows: T[], visibleColumns: DataColumn<T>[]) => Partial<Record<string, ReactNode>> | null;
  /** Блок группы одной ячейкой на всю ширину вместо `groupCells`: `head` — шапка, `foot` — подвал после строк группы.
      `null`/`undefined` — группа без шапки. `fold` сворачивает группу (нужен `collapsibleGroups`). */
  groupBlock?: (name: string, rows: T[], filteredRows: T[], fold: { folded: boolean; toggle: () => void; selected: T[] }) => { head: ReactNode; foot?: ReactNode } | null | undefined;
  /** Необязательно: подпись флажка группы для чтения с экрана (по умолчанию «Выбрать группу»). */
  groupSelectLabel?: (name: string, rows: T[]) => string;
  /** Opt in to project/group headers above cards; existing card consumers keep their flat layout. */
  groupCards?: boolean;
  /** Заголовок группы сворачивает её строки (по умолчанию группы всегда раскрыты). */
  collapsibleGroups?: boolean;
  /** Optional controlled folds; the screen owns viewer-scoped persistence. */
  collapsedGroups?: ReadonlySet<string>;
  onToggleCollapsedGroup?: (name: string) => void;
  /** Группы обычной таблицы открываются свёрнутыми; поиск, фильтр колонки или чип раскрывают их.
      В режиме blocks начальное состояние всегда раскрыто, затем запоминается выбор пользователя. */
  foldedByDefault?: boolean;
  bulkActions?: DataBulkAction<T>[];
  /** Actions on every row matching the current search and filters, including rows beyond the page. */
  filteredActions?: DataBulkAction<T>[];
  /** Раскрытая строка: форма, карточка, история. */
  renderDetail?: (row: T) => ReactNode;
  rowClassName?: (row: T) => string;
  /** Клик по строке целиком — действие (вместо раскрытия строки); rowTitle — подсказка строки. */
  onRowClick?: (row: T) => void;
  rowTitle?: (row: T) => string;
  /** Подпись отметки строки для чтения с экрана (по умолчанию — ключ строки). */
  rowLabel?: (row: T) => string;
  /** Имя файла выгрузки без расширения; без него кнопки «Excel» нет. */
  exportName?: string;
  /** «Excel» — все строки и все колонки, без поиска, чипов, фильтров и выбора «Колонок» (отчёт, где вид по умолчанию урезан). */
  exportAll?: boolean;
  emptyText?: string;
  /** Строка под «Ничего не найдено» — что ещё можно сделать именно на этом экране («Разъёмы»: «Проверить артикул» покажет
      корпус). `emptyText` там не показывается: он про список без строк. */
  emptyHint?: ReactNode;
  pageSize?: number;
  /** Every row at once: no «Показать ещё» page cap and no block windowing (the lists of «База данных»: Ctrl+F finds any row). */
  renderAll?: boolean;
  toolbar?: ReactNode;
  /** Поиск сразу по всем записям на сервере (строки на экране — только страница): «Найти» или Enter в том же поле. */
  onSearch?: (query: string) => void;
  /** Подпись кнопки `onSearch` (по умолчанию «Найти»): «Проверить артикул». */
  searchButton?: string;
  /** Запрос, по которому сервер уже отобрал строки (`onSearch`): пока в поле он же, строки по словам не сужаются —
   *  найденное сервером (заводской номер, проект) может не быть ни в одной колонке. */
  searchedQuery?: string;
  /** Что ещё строки ищет поиск, кроме колонок: скрытые опознаватели записи (полное имя, артикул BAG, синонимы). */
  searchText?: (row: T) => CellValue[];
  searchLabel?: string;
  searchPlaceholder?: string;
  /** Наибольшая длина строки поиска (сервер больше не примет: «Реестр изделий» — 200 знаков). */
  searchMaxLength?: number;
  /** Слово в строке поиска при открытии (ссылка из общего поиска: `&q=`). */
  initialQuery?: string;
  /** Пока строк меньше — без строки поиска/фильтров/колонок и без «Показано N из N»: маленькой таблице они
      только мешают (блоки «Мои позиции» в листе закупки). По умолчанию всегда полная. */
  compactBelow?: number;
  /** Прячет только форму поиска (фильтры/колонки/Excel остаются): поиск есть у раздела выше. */
  hideSearch?: boolean;
  /** На телефоне (≤ 720 px, `responsive.css`) строки идут карточками «колонка: значение» вместо таблицы, которую
      пришлось бы листать вбок. `false` — таблица остаётся таблицей и на телефоне (сетки с правкой в ячейках). */
  phoneCards?: boolean;
  /** После записи ячеек в таблице (и после отказа): перечитать строки с сервера. */
  onEdited?: () => Promise<unknown> | void;
  /** Сортировка внутри групп (owner 16.10.2026: «у каждой группы своя, и это во всех кабелях»; 19.10: «сделай просто
      вверху столбцов сортировку»): щелчок по заголовку сортирует строки в каждой группе, порядок групп не меняется. */
  groupSort?: boolean;
  /** Группы — отдельными блоками (владелец 25.10.2026, как «Оболочки»: «чтобы визуал БД был один»): у каждой группы
      заголовок со счётчиком и своя таблица с шапкой; поиск, чипы, «Колонки», «Excel», порядок и ширины колонок — общие
      для всех блоков (колонки блоков идут вровень), щелчок по заголовку сортирует внутри каждого блока, пустой блок
      не показывается. Без `groupBy` — один блок с подписью таблицы (`label`). */
  blocks?: boolean;
  /** Блоки с `blocks`: раздел над блоком (заголовок раздела со счётчиком, блоки под ним — подгруппы: ТУТ → виды трубки);
      без раздела блок стоит сам по себе. */
  blockSection?: (name: string) => string | undefined;
  /** Блоки с `blocks`: ключи колонок, которые есть у блока (у оплётки нет «Ø до усадки»); без них — все колонки. Выбор
      «Колонок» общий: блок показывает выбранные из своих. */
  blockColumns?: (name: string) => string[] | undefined;
  /** Вид «Карточки» (выбирает экран своим переключателем в `toolbar`): те же отобранные и отсортированные строки сеткой
      карточек вместо таблицы; `card` рисует содержимое карточки, щелчок и клавиши — на экране. Без блоков и групп. */
  cards?: (row: T) => ReactNode;
  /** Строки ещё не пришли: вместо «Ничего не найдено» и «Показано 0 из 0» — «Загрузка…». */
  loading?: boolean;
  /** Подпись «Показано …» внизу, когда строки приходят с сервера страницами: «Показано 100 КБ из 123» (по умолчанию —
      по загруженным строкам). `shown` — строк на экране. */
  countText?: (shown: number) => ReactNode;
  /** Раскрыть строку `key` (`renderDetail`): каждый новый объект — снова (единственная находка точного поиска: новый
      ответ сервера раскрывает её, даже если человек свернул ту же строку). */
  openRow?: { key: string };
  /** Стандарт списка (PRINCIPLES §4, «База данных» RD8 10.12.2026): одна строка инструментов в одном порядке — поиск ·
      «Фильтры» · чипы-счётчики · справа «Колонки» · «Excel ▾» · главная кнопка (`primary`) крайней справа; ничего
      сверх этого над таблицей. Пустые, почти пустые (≤ 5 %) и одинаковые во всех строках колонки не показываются и не
      предлагаются в «Колонках» (junkColumns.ts, владелец 23.10); внизу — «Показано N из M», порядок строк (`sortHint`). */
  frame?: boolean;
  /** `frame`: главная кнопка списка («+ Запись») — последней справа в строке инструментов. */
  primary?: ReactNode;
  /** `frame`: то, что меняет состав колонок («+ Столбец»), — в окне «Колонки», а не в строке инструментов. */
  columnTools?: ReactNode;
  /** `frame`: порядок строк по умолчанию — в строке под списком («серия, затем сечение и артикул»). */
  sortHint?: string;
  /** `frame`: своё в строке под списком (итог вкладки: «91 модель · 130 шт.»). */
  footNote?: ReactNode;
  /** `frame`: свои чипы-отборы экрана после чипов `presets` (переключатель вида «Без привязки · 140»). */
  chips?: ReactNode;
}

/** Пункт меню «Excel ▾» из рамки экрана (`frame`): «Скачать для правки», «Загрузить исправленную», журнал. */
export type FrameMenuItem = { label: string; onSelect: () => void; disabled?: boolean };
/** Рамка экрана для списков `frame`: что экран добавляет в меню «Excel ▾» каждого своего списка. */
export const TableFrameContext = createContext<{ exportItems: FrameMenuItem[] }>({ exportItems: [] });

type Sort = { key: string; direction: 1 | -1 } | null;

export interface Saved {
  foldedBlocks?: string[];
  foldedSections?: string[];
  hidden?: string[];
  /** Колонки, которые таблица уже видела при сохранении (владелец 19.10: «почему пропал частотный диапазон»): колонка не
      из этого списка — новая, она показывается или прячется по своему умолчанию, а не по старому `hidden`. */
  known?: string[];
  sort?: Sort;
  preset?: string;
  /** Порядок колонок пользователя (ключи); колонка, которой нет в списке, встаёт после своей соседки слева. */
  order?: string[];
  /** Ширины колонок, перетянутые пользователем (px текста ячейки). */
  widths?: Record<string, number>;
  /** Свои подписи колонок. */
  titles?: Record<string, string>;
  /** Какой общий набор столбцов уже применён к этому виду: новый общий набор заменяет личные скрытие и порядок один раз. */
  sharedSig?: string;
}

type BlockFolds = { blocks: ReadonlySet<string>; sections: ReadonlySet<string> };
const OPEN_BLOCKS: BlockFolds = { blocks: new Set(), sections: new Set() };

/** `personalKey`: the next written layout is the base (just read from the server, or just reset), not a change. */
const RESET_BASE = "\u0000reset";
const MIN_WIDTH = 40;
const EDIT_HINT = "Щелчок по ячейке и ввод — правка · Enter — записать · Esc — отмена · Tab — дальше · Ctrl+V — вставить столбец · Ctrl+D — заполнить вниз";
const MAX_WIDTH = 900;
const WIDTH_STEP = 16;
/** A finger moved this far (px) shows where it goes: sideways — the table, up or down — the page. */
const SWIPE_START = 8;
/** Blocks: rows this far above and below the screen are in the page (the rest is empty space of their height). */
const WINDOW_MARGIN = "1000px 0px";
/** Blocks: rows put in the page before the window knows where the list is (about two screens). */
const FIRST_ROWS = 80;
/** Blocks: the window's key of a whole block («near the screen»), beside its pieces' keys. */
const blockKey = (name: string) => `\u0002block\u0001${name}`;
/** The box the page scrolls in (`main.workspace`), or null — the window. */
function scrollParent(node: HTMLElement): HTMLElement | null {
  for (let item = node.parentElement; item; item = item.parentElement) {
    if (/(auto|scroll)/.test(window.getComputedStyle(item).overflowY)) return item;
  }
  return null;
}
const clampWidth = (value: number) => Math.round(Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, value)));

/** Колонки в порядке пользователя; новые колонки (их нет в сохранённом порядке) — после соседки слева по описанию. */
export function orderColumns<T>(columns: DataColumn<T>[], order: string[] | undefined): DataColumn<T>[] {
  if (!order?.length) return columns;
  const byKey = new Map(columns.map((column) => [column.key, column]));
  const known = [...new Set(order)].filter((key) => byKey.has(key));
  const result = known.map((key) => byKey.get(key)!);
  columns.forEach((column, index) => {
    if (known.includes(column.key)) return;
    const left = columns.slice(0, index).reverse().find((item) => result.includes(item));
    result.splice(left ? result.indexOf(left) + 1 : 0, 0, column);
  });
  return result;
}

/** Ключ `key` встаёт на место `target` (тащим вправо — после него, влево — перед ним). */
export function moveKey(keys: string[], key: string, target: string): string[] {
  const from = keys.indexOf(key);
  const to = keys.indexOf(target);
  if (from < 0 || to < 0 || from === to) return keys;
  const next = keys.filter((item) => item !== key);
  next.splice(to, 0, key);
  return next;
}

/** Сохранённое состояние любой прошлой версии таблицы: битые поля порядка, ширин и подписей отбрасываются, остальное
    (в том числе поля, которые хранят в том же ключе экраны, — `groups` листа «В работе») остаётся как было. */
function cleanSaved(raw: unknown): Saved {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return {};
  const saved = { ...(raw as Record<string, unknown>) } as Saved & Record<string, unknown>;
  const map = (value: unknown) => value && typeof value === "object" && !Array.isArray(value) ? Object.entries(value as Record<string, unknown>) : [];
  const order = Array.isArray(saved.order) ? saved.order.filter((item): item is string => typeof item === "string") : [];
  const widths = map(saved.widths).filter((entry): entry is [string, number] => typeof entry[1] === "number" && Number.isFinite(entry[1]));
  const titles = map(saved.titles).filter((entry): entry is [string, string] => typeof entry[1] === "string" && entry[1].trim() !== "");
  delete saved.order;
  delete saved.widths;
  delete saved.titles;
  delete saved.groupSorts; // прежняя сортировка в строке группы (до 19.10) — не читается
  if (order.length) saved.order = order;
  if (widths.length) saved.widths = Object.fromEntries(widths.map(([key, width]) => [key, clampWidth(width)]));
  if (titles.length) saved.titles = Object.fromEntries(titles);
  if (saved.hidden !== undefined && !Array.isArray(saved.hidden)) delete saved.hidden;
  if (saved.sharedSig !== undefined && typeof saved.sharedSig !== "string") delete saved.sharedSig;
  if (saved.known !== undefined && !(Array.isArray(saved.known) && saved.known.every((item) => typeof item === "string"))) delete saved.known;
  for (const key of ["foldedBlocks", "foldedSections"] as const) {
    if (saved[key] !== undefined) saved[key] = Array.isArray(saved[key]) ? saved[key].filter((item) => typeof item === "string") : [];
  }
  return saved;
}

/** Все слова запроса — хотя бы в одной ячейке строки (SUPPLYMAP stock05Match_); правила сравнения — searchText.ts. */
export function matchesWords(values: CellValue[], query: string) {
  return matchesSearch(values, query);
}

function numberOf(value: CellValue) {
  if (typeof value === "number") return value;
  const parsed = Number(String(value ?? "").replace(/\s/g, "").replace(",", "."));
  return Number.isFinite(parsed) ? parsed : Number.NaN;
}

export function compareCells(a: CellValue, b: CellValue, numeric = false) {
  const emptyA = a === null || a === undefined || a === "";
  const emptyB = b === null || b === undefined || b === "";
  if (emptyA || emptyB) return emptyA === emptyB ? 0 : emptyA ? 1 : -1; // пустые всегда внизу
  if (numeric) {
    const left = numberOf(a);
    const right = numberOf(b);
    if (!Number.isNaN(left) && !Number.isNaN(right)) return left - right;
  }
  return String(a).localeCompare(String(b), "ru", { numeric: true, sensitivity: "base" });
}

/** Сравнение в направлении сортировки; пустые — внизу в обоих направлениях. */
function directed(a: CellValue, b: CellValue, direction: 1 | -1, numeric = false) {
  const empty = (value: CellValue) => value === null || value === undefined || value === "";
  return empty(a) || empty(b) ? compareCells(a, b) : direction * compareCells(a, b, numeric);
}

/** Вариант списка ячейки по введённому или вставленному тексту: значение, подпись или другое написание (без учёта
    регистра и лишних пробелов), иначе единственная подпись, которая с него начинается. */
export function findOption(options: DataCellOption[], text: string): DataCellOption | null {
  const fold = (value: string) => value.toLowerCase().replace(/\s+/g, " ").trim();
  const wanted = fold(text);
  const exact = options.find((option) => option.value === text.trim()
    || [option.label, ...(option.aliases ?? [])].some((name) => fold(name) === wanted));
  if (exact) return exact;
  if (!wanted) return null;
  const starts = options.filter((option) => fold(option.label).startsWith(wanted));
  return starts.length === 1 ? starts[0] : null;
}

/** Текст ячейки выгрузки, который Excel принял бы за формулу или число («=…», «+…», «-…», «@…», табуляция, CR, LF в
 *  начале), получает в начале один обычный пробел: Excel оставляет ячейку текстом и пробел не видно (проверено в Excel
 *  10.12.2026 — апостроф в таком файле виден в ячейке). Не трогаются только отрицательное число («-5», «-1,5») и
 *  одиночные «-» / «+»; «+7 900…», «+79005550191», «-5 шт» — с пробелом. */
export function excelSafe(text: string): string {
  if (!/^[=+\-@\t\r\n]/.test(text) || /^-?(?:\d+(?:[.,]\d+)?)?$/.test(text) || text === "+") return text;
  return ` ${text}`;
}

/** Текст выгрузки: табуляция, заголовок первой строкой, CRLF — Excel открывает как таблицу. */
export function tableText<T>(rows: T[], columns: DataColumn<T>[]) {
  // Сначала табуляции и переводы строк — в пробел (иначе ломают таблицу), потом защита: «\n=1» → « =1» уже текст.
  const cell = (value: CellValue) => typeof value === "number" ? String(value) : excelSafe(String(value ?? "").replace(/[\t\r\n]+/g, " "));
  const lines = [columns.map((column) => cell(column.title)).join("\t")];
  for (const row of rows) lines.push(columns.map((column) => cell((column.exportValue ?? column.value)(row))).join("\t"));
  return lines.join("\r\n") + "\r\n";
}

/** UTF-16LE с BOM: Excel открывает кириллицу без мастера импорта (как выгрузка склада SK-14). */
function utf16Bytes(text: string) {
  const bytes = new Uint8Array(2 + text.length * 2);
  bytes[0] = 0xff;
  bytes[1] = 0xfe;
  for (let i = 0; i < text.length; i++) {
    const code = text.charCodeAt(i);
    bytes[2 + i * 2] = code & 0xff;
    bytes[3 + i * 2] = code >> 8;
  }
  return bytes;
}

/** Ячейка без своего `render`: число — по-русски с разрядами («12 345,5»), ISO-дата — по-русски, пусто — «—». */
export function cellContent<T>(column: DataColumn<T>, value: CellValue): ReactNode {
  if (value === null || value === undefined || value === "") return <span className="cell-empty">{EMPTY}</span>;
  if (column.numeric) return formatNumber(value);
  return displayCell(value);
}

/** Подсказка поиска по умолчанию — что ищем: первые колонки таблицы («Поиск: №, проект, назначение…»). */
export function searchHint<T>(columns: DataColumn<T>[]) {
  const titles = columns.map((column) => column.title.trim()).filter(Boolean).slice(0, 3)
    // «Проект» → «проект», а сокращения («ГРН», «КД», «№») — как есть.
    .map((title) => (/^[А-ЯЁA-Z][а-яёa-z]/.test(title) ? title[0].toLowerCase() + title.slice(1) : title));
  return titles.length ? `Поиск: ${titles.join(", ")}…` : "Поиск…";
}

/** Классы ячейки колонки. `fit` — по содержимому (ширина 1 px в автоматической раскладке таблицы: колонка не шире
    своего текста), `grow` — забирает свободную ширину до своего самого длинного текста; в таблице с фиксированной раскладкой
    ширины задаёт экран. */
export function columnClass<T>(column: DataColumn<T>, index: number, sized: boolean) {
  return [
    column.numeric ? "num" : column.wrap ? "text" : "",
    column.align && column.align !== (column.numeric ? "right" : "left") ? `align-${column.align}` : "",
    sized ? (column.grow ? "grow" : column.width === undefined ? "fit" : "") : "",
    index === 0 ? "key" : "",
  ].filter(Boolean).join(" ") || undefined;
}

function cssSize(value: number | string | undefined) {
  return typeof value === "number" ? `${value}px` : value;
}

function wrapStyle<T>(column: DataColumn<T>): CSSProperties | undefined {
  const style: Record<string, string> = {};
  const min = cssSize(column.minWidth);
  const max = cssSize(column.maxWidth);
  if (min) style["--cell-min"] = min;
  if (max) style["--cell-max"] = max;
  return Object.keys(style).length ? style as CSSProperties : undefined;
}

export function readSaved(storageKey?: string): Saved {
  if (!storageKey) return {};
  try {
    return cleanSaved(JSON.parse(window.localStorage.getItem(`erp-table:${storageKey}`) ?? "{}"));
  } catch {
    return {};
  }
}

export function writeSaved(storageKey: string | undefined, saved: Saved) {
  if (!storageKey) return;
  try {
    window.localStorage.setItem(`erp-table:${storageKey}`, JSON.stringify(saved));
  } catch { /* хранилище недоступно — настройки живут до перезагрузки */ }
}

/** What an ordinary table with `grow` columns needs at its longest texts, one line each (`growCaps` turns it into widths). */
interface GrowMeasure {
  total: number;
  /** Each column's width and its cell padding. */
  heads: Record<string, { width: number; pad: number }>;
}

/** One layout pass with every column at its longest text (`dt-measure`, styles.css) — the rendered text, not the raw value;
    a text the cell itself cuts with «…» counts whole (not in a column the user dragged: his width is the width).
    `capped` — the columns stand on their caps now. null — the table is wider than its box: nothing to cap.
    undefined — the table or its rows are not on the screen: measure later. */
function measureGrow(table: HTMLTableElement, capped: boolean): GrowMeasure | null | undefined {
  const wrap = table.parentElement;
  if (!wrap?.clientWidth || !table.querySelector(":scope > tbody > tr:not(.group-row) > td.grow")) return undefined;
  if (window.getComputedStyle(table).display !== "table") return undefined; // rows as cards on a phone
  if (!capped && wrap.scrollWidth > wrap.clientWidth) return null;
  const { scrollTop, scrollLeft } = wrap;
  const height = wrap.style.height;
  wrap.style.height = `${wrap.getBoundingClientRect().height}px`; // the page around does not move while measuring
  table.classList.add("dt-measure");
  try {
    const cutText = new Map<number, number>();
    for (const node of table.querySelectorAll<HTMLElement>(":scope > tbody > tr:not(.group-row) > td.grow:not(.dt-w) *")) {
      const cut = node.scrollWidth - node.clientWidth;
      if (cut <= 0 || !node.clientWidth) continue;
      const at = (node.closest("td.grow") as HTMLTableCellElement).cellIndex;
      if (cut <= (cutText.get(at) ?? 0)) continue;
      const style = window.getComputedStyle(node);
      if (style.overflowX !== "visible" && style.maxWidth === "none") cutText.set(at, cut);
    }
    let total = table.getBoundingClientRect().width;
    const heads: GrowMeasure["heads"] = {};
    for (const head of table.querySelectorAll<HTMLTableCellElement>(":scope > thead > tr > th[data-col]")) {
      const more = cutText.get(head.cellIndex) ?? 0;
      const style = window.getComputedStyle(head);
      total += more;
      heads[head.dataset.col!] = { width: head.getBoundingClientRect().width + more,
        pad: (parseFloat(style.paddingLeft) || 0) + (parseFloat(style.paddingRight) || 0) };
    }
    return { total, heads };
  } finally {
    table.classList.remove("dt-measure");
    wrap.style.height = height;
    if (wrap.scrollTop !== scrollTop) wrap.scrollTop = scrollTop;
    if (wrap.scrollLeft !== scrollLeft) wrap.scrollLeft = scrollLeft;
  }
}

type CellRef = { row: string; col: string };
type Editing = CellRef & { draft: string; error: string; saving: boolean };
type Step = "up" | "down" | "left" | "right" | "next" | "prev";
type Note = { tone: "ok" | "danger" | "info"; text: string };

const failure = (reason: unknown) => reason instanceof Error && reason.message ? reason.message : "Не записано";
const sameCell = (a: CellRef | null, b: CellRef | null) => Boolean(a && b && a.row === b.row && a.col === b.col);

/** Blocks: a piece of rows, drawn again only when its rows or what a row shows (`token`) changed — the window moving
    over the list (a piece coming in or going) does not redraw the pieces already in the page. */
const ChunkRows = memo(function ChunkRows<T>({ rows, render }: { rows: T[]; render: (row: T) => ReactNode; token: string }) {
  return <>{rows.map(render)}</>;
}, (before, after) => before.token === after.token && before.rows.length === after.rows.length
  && before.rows.every((row, index) => row === after.rows[index])) as <T>(props: { rows: T[]; render: (row: T) => ReactNode; token: string }) => ReactNode;

/** A number per object (a state's identity) for the pieces' `token`. */
const identities = new WeakMap<object, number>();
let lastIdentity = 0;
function identity(value: object | null | undefined): number {
  if (!value) return 0;
  let id = identities.get(value);
  if (id === undefined) { id = ++lastIdentity; identities.set(value, id); }
  return id;
}

/** `frame`: a list this long or longer hides its almost empty columns; below 5 % of the rows a column is «almost empty». */
const SPARSE_MIN_ROWS = 20;
const SPARSE_SHARE = 0.05;
const SUPPLY_COLUMN = /поставщик|ссылк|цена|дата цены/i;
const filledCell = (value: CellValue) => { const text = String(value ?? "").trim(); return text !== "" && text !== "—" && text !== "-"; };

/** Слово, с которым открываются таблицы раздела (ссылка из общего поиска: `&q=`); раздел задаёт его провайдером. */
export const SearchSeedContext = createContext("");

export function DataTable<T>({
  rows,
  columns: columnsIn,
  rowKey,
  storageKey,
  personalKey,
  sharedKey,
  sharedColumnAliases,
  label = "Таблица",
  presets = [],
  defaultPreset = "",
  rememberAll = false,
  presetHides,
  presetCountsFollowSearch = false,
  presetCountBy,
  emptiesLast = false,
  groupBy,
  groupLabel,
  groupNote,
  groupParent,
  groupParentLabel,
  groupCells,
  groupBlock,
  groupCards = false,
  collapsibleGroups,
  collapsedGroups,
  onToggleCollapsedGroup,
  foldedByDefault = false,
  bulkActions = [],
  groupSelectLabel,
  filteredActions = [],
  renderDetail,
  rowClassName,
  onRowClick,
  rowTitle,
  rowLabel,
  exportName,
  exportAll = false,
  emptyText = "Ничего не найдено.",
  emptyHint,
  pageSize = 200,
  renderAll = false,
  toolbar,
  cards,
  onSearch,
  searchButton = "Найти",
  searchedQuery,
  searchText,
  searchLabel,
  searchPlaceholder,
  searchMaxLength,
  initialQuery,
  compactBelow = 0,
  hideSearch = false,
  phoneCards = true,
  onEdited,
  groupSort: groupSortProp = false,
  blocks = false,
  blockSection,
  blockColumns,
  loading = false,
  countText,
  openRow,
  frame = false,
  primary,
  columnTools,
  sortHint,
  footNote,
  chips,
}: DataTableProps<T>) {
  // `frame` (a list of 20 rows and more): a column empty in every row is neither shown nor offered in «Колонки», a column
  // filled in less than 5 % of the rows is hidden by default (still in «Колонки»); supply columns (поставщик, цена,
  // ссылка) only go when empty (owner 23.10, memory module-reference-db). Measured once per rows and column set; the
  // record's name column and action columns (`export: false`) always stay. A short list says little by its gaps.
  const columnSig = columnsIn.map((column) => `${column.key}\u0001${column.title}\u0001${column.hidden ? 1 : 0}`).join("\u0002");
  const sparse = useMemo(() => {
    if (!frame || rows.length < SPARSE_MIN_ROWS) return null;
    const keep = new Set([columnsIn[0]?.key, ...columnsIn.filter((column) => column.export === false).map((column) => column.key)]);
    const empty = new Set<string>();
    const rare = new Set<string>();
    for (const column of columnsIn) {
      if (keep.has(column.key) || column.remove) continue;
      // a column of some blocks only (`blockColumns`: «Ø до усадки» of the tubes) is judged by the rows of those blocks
      const own = blocks && blockColumns && groupBy ? rows.filter((row) => { const keys = blockColumns(groupBy(row)); return !keys || keys.includes(column.key); }) : rows;
      if (!own.length) continue;
      const filled = own.reduce((sum, row) => sum + (filledCell(column.value(row)) ? 1 : 0), 0);
      if (filled === 0) empty.add(column.key);
      else if (!column.hidden && filled / own.length < SPARSE_SHARE && !SUPPLY_COLUMN.test(column.title)) rare.add(column.key);
    }
    return empty.size || rare.size ? { empty, rare } : null;
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `columnSig` stands for `columnsIn`
  }, [frame, rows, columnSig]);
  const columns = useMemo(() => !sparse ? columnsIn : columnsIn.filter((column) => !sparse.empty.has(column.key))
    .map((column) => sparse.rare.has(column.key) ? { ...column, hidden: true } : column), [columnsIn, sparse]);
  const frameMenu = useContext(TableFrameContext);
  // `frame`: the search is the scan target — a scanner (or typing) with nothing focused and no window open lands in it.
  const searchInput = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (!frame) return undefined;
    const onKey = (event: KeyboardEvent) => {
      const input = searchInput.current;
      if (!input || event.defaultPrevented || event.ctrlKey || event.altKey || event.metaKey || event.key.length !== 1) return;
      const focused = document.activeElement;
      if (focused && focused !== document.body && focused !== document.documentElement) return;
      if (document.querySelector("[data-page-window]") || input.closest("[hidden]")) return;
      input.focus();
    };
    document.addEventListener("keydown", onKey, true);
    return () => document.removeEventListener("keydown", onKey, true);
  }, [frame]);
  // Blocks always sort inside every group (the groups keep the screen's order); a list without groups is one block.
  const groupSort = groupSortProp || blocks;
  const grouping = groupBy ?? (blocks ? () => label : undefined);
  const compact = rows.length < compactBelow;
  const searchSeed = useContext(SearchSeedContext);
  const saved = useMemo(() => readSaved(storageKey), [storageKey]);
  const blockId = useId();
  const savedFolds = useMemo<BlockFolds>(() => ({ blocks: new Set(saved.foldedBlocks), sections: new Set(saved.foldedSections) }), [saved]);
  const [storedFolds, setStoredFolds] = useState({ key: storageKey, folds: savedFolds });
  const persistentFolds = storedFolds.key === storageKey ? storedFolds.folds : savedFolds;
  const [searchFolds, setSearchFolds] = useState({ scope: "", folds: OPEN_BLOCKS });
  // Groups the user flipped from the default (folded or open); the default is open, or folded with foldedByDefault
  // while nothing narrows the list.
  const [flipped, setFlipped] = useState<ReadonlySet<string>>(new Set());
  const [query, setQuery] = useState(initialQuery ?? searchSeed);
  const [filters, setFilters] = useState<Record<string, string>>({});
  const [sort, setSort] = useState<Sort>(saved.sort ?? null);
  const [preset, setPreset] = useState(rememberAll ? saved.preset ?? defaultPreset : saved.preset || defaultPreset);
  const defaultHidden = () => columns.filter((column) => column.hidden).map((column) => column.key);
  const hiddenFrom = (stored: Saved) => {
    if (!stored.hidden) return defaultHidden();
    if (!stored.known) return stored.hidden;
    // Новая колонка (её не было при сохранении) — по своему умолчанию; остальные — как оставил пользователь.
    const known = new Set(stored.known);
    const fresh = columns.filter((column) => !known.has(column.key));
    return [...stored.hidden.filter((key) => !fresh.some((column) => column.key === key)),
      ...fresh.filter((column) => column.hidden).map((column) => column.key)];
  };
  const [hidden, setHidden] = useState<string[]>(() => hiddenFrom(saved));
  const [order, setOrder] = useState<string[] | undefined>(saved.order);
  // Общий набор столбцов: пока сервер его не отдал или его нет — всё как раньше. Новый набор (другая подпись) один раз
  // заменяет личные скрытие и порядок у каждого; дальше пользователь может подстроить под себя.
  const columnViews = useColumnViews();
  const rawSharedView = sharedKey ? columnViews?.views[sharedKey] : undefined;
  const sharedView = useMemo(() => {
    if (!rawSharedView || !sharedColumnAliases) return rawSharedView;
    const resolved = new Map<string, { key: string; visible: boolean }>();
    for (const column of rawSharedView) {
      for (const key of sharedColumnAliases[column.key] ?? [column.key]) {
        // A combined range stays hidden if either of its legacy endpoints was hidden.
        resolved.set(key, { key, visible: column.visible && (resolved.get(key)?.visible ?? true) });
      }
    }
    return [...resolved.values()];
  }, [rawSharedView, sharedColumnAliases]);
  const sharedSig = sharedView ? sharedView.map((item) => `${item.key}:${item.visible ? 1 : 0}`).join("|") : "";
  const [seenSig, setSeenSig] = useState(saved.sharedSig ?? "");
  const lockedKey = sharedKey ? (columns.find((column) => !column.hidden) ?? columns[0])?.key : undefined;
  const [sharing, setSharing] = useState<{ tone: "ok" | "danger"; text: string } | null>(null);
  const [listDrag, setListDrag] = useState<string | null>(null);
  function applyShared() {
    if (!sharedView) return;
    const shown = new Map(sharedView.map((item) => [item.key, item.visible]));
    setHidden(columns.filter((column) => shown.has(column.key) ? !shown.get(column.key) : column.hidden).map((column) => column.key));
    setOrder(sharedView.map((item) => item.key));
    setSeenSig(sharedSig);
  }
  useEffect(() => {
    if (sharedView && sharedSig !== seenSig) applyShared();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sharedSig]);
  const [widths, setWidths] = useState<Record<string, number>>(saved.widths ?? {});
  const [titles, setTitles] = useState<Record<string, string>>(saved.titles ?? {});
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [expanded, setExpanded] = useState<string | null>(null);
  useEffect(() => { if (openRow) setExpanded(openRow.key); }, [openRow]);
  const [limit, setLimit] = useState(pageSize);
  const [choosingColumns, setChoosingColumns] = useState(false);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [running, setRunning] = useState("");
  // Cell editing like a sheet: the active cell (and a range in its column from `rangeFrom`), the open editor, the note
  // about a pasted or filled range.
  const [active, setActive] = useState<CellRef | null>(null);
  const [rangeFrom, setRangeFrom] = useState<string | null>(null);
  const [editing, setEditing] = useState<Editing | null>(null);
  const editingRef = useRef<Editing | null>(null);
  editingRef.current = editing;
  const [note, setNote] = useState<Note | null>(null);
  const [dropTarget, setDropTarget] = useState<string | null>(null);
  const dragKey = useRef<string | null>(null);
  // An opened row's card stays inside the visible part of a table wider than the screen (its cell spans
  // every column): the card is pinned to the left edge and as wide as the scroll box, not the table. The scroll boxes
  // (one, or one per block) are as wide as the whole table: its width is set on the root and inherited.
  // Columns size by their content and the spare width goes to a `grow` column or to an empty last column — in the
  // automatic table layout. A screen that pins its widths with `table-layout: fixed` keeps them: no `fit`, no filler.
  const tableRef = useRef<HTMLTableElement>(null);
  // The whole table (all blocks): the active cell and a column's header are looked up in it.
  const rootRef = useRef<HTMLElement>(null);
  const [fixedLayout, setFixedLayout] = useState(false);
  useLayoutEffect(() => {
    const table = tableRef.current;
    if (table && typeof window.getComputedStyle === "function") setFixedLayout(window.getComputedStyle(table).tableLayout === "fixed");
  }, []);
  useEffect(() => {
    const root = rootRef.current;
    if (!root || typeof ResizeObserver === "undefined") return;
    // the visible width of the scroll box: the root's width without its own padding (`.panel > .data-table` has 16 px a side),
    // otherwise the right edge of a wide table's opened row (its buttons) is cut off
    const sync = () => {
      const style = window.getComputedStyle(root);
      const padding = (parseFloat(style.paddingLeft) || 0) + (parseFloat(style.paddingRight) || 0);
      root.style.setProperty("--detail-width", `${root.clientWidth - padding}px`);
      root.style.setProperty("--dt-view", `${Math.max(root.clientWidth - padding, 0)}`);
    };
    sync();
    const observer = new ResizeObserver(sync);
    observer.observe(root);
    return () => observer.disconnect();
  }, []);

  // The person's layout on the server (`personalKey`): it replaces this browser's copy once it comes; a browser with a
  // layout and a server without one sends it up once. Until it is read nothing is sent; after that only a change the
  // person makes is (`personalBase` — the layout as read, RESET_BASE — take the next one as read).
  const [personalReady, setPersonalReady] = useState(false);
  const [personalTick, setPersonalTick] = useState(0);
  const personalBase = useRef<string | null>(null);
  useEffect(() => {
    if (!personalKey || !storageKey) return;
    let live = true;
    void loadPersonalViews().then((views) => {
      if (!live || !views) return;
      const server = views[personalKey];
      if (server && typeof server === "object") {
        const stored = cleanSaved(server);
        setHidden(hiddenFrom(stored));
        setOrder(stored.order);
        setWidths(stored.widths ?? {});
        setTitles(stored.titles ?? {});
        if (stored.sort !== undefined) setSort(stored.sort);
        if (stored.preset !== undefined) setPreset(rememberAll ? stored.preset : stored.preset || defaultPreset);
      } else {
        // What this browser kept before this page wrote its copy, if it is more than the table's default.
        const own = saved.order || saved.widths || saved.titles || saved.sort
          || (saved.hidden && [...hiddenFrom(saved)].sort().join() !== [...defaultHidden()].sort().join());
        migrateLocalView(personalKey, own ? saved : null);
      }
      personalBase.current = RESET_BASE;
      setPersonalReady(true);
    });
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [personalKey, storageKey]);
  // A screen may keep its own fields under the same key (the «В работе» sheet's groups): they are written back as found.
  useEffect(() => {
    const { order: _order, widths: _widths, titles: _titles, ...kept } = readSaved(storageKey);
    const next: Saved = {
    ...kept, hidden, ...(seenSig ? { sharedSig: seenSig } : {}), known: [...new Set([...(kept.known ?? []), ...columns.map((column) => column.key)])], sort, preset,
    ...(blocks ? { foldedBlocks: [...persistentFolds.blocks], foldedSections: [...persistentFolds.sections] } : {}),
    ...(order ? { order } : {}),
    ...(Object.keys(widths).length ? { widths } : {}),
    ...(Object.keys(titles).length ? { titles } : {}),
    };
    writeSaved(storageKey, next);
    if (!personalKey || !personalReady) return;
    const text = JSON.stringify(next);
    if (personalBase.current === RESET_BASE) { personalBase.current = text; return; }
    if (text === personalBase.current) return;
    personalBase.current = null; // changed: from now on every change is sent (an identical one is not resent)
    savePersonalView(personalKey, next);
  }, [storageKey, hidden, sort, preset, order, widths, titles, columns, seenSig, personalKey, personalReady, personalTick, blocks, persistentFolds]);

  // The user's order and captions: everything below (headers, search hint, filters, Excel) reads these columns.
  const ordered = useMemo(() => orderColumns(columns, order), [columns, order]);
  const arranged = useMemo(() => ordered.map((column) => {
    const title = titles[column.key]?.trim();
    return title && title !== column.title ? { ...column, title, hint: column.hint ?? column.title } : column;
  }), [ordered, titles]);
  const activePreset = presets.find((item) => item.label === preset);

  const searched = useMemo(() => searchRows(rows.filter((row) => {
    for (const [key, wanted] of Object.entries(filters)) {
      if (!wanted) continue;
      const column = columns.find((item) => item.key === key);
      if (column && String(column.value(row) ?? "") !== wanted) return false;
    }
    return true;
  }), (row) => [...columns.map((column) => column.value(row)), ...(searchText?.(row) ?? [])],
  searchedQuery !== undefined && query.trim() === searchedQuery.trim() ? "" : query), [rows, columns, filters, query, searchText, searchedQuery]);
  const counted = presetCountsFollowSearch ? searched : rows;
  // the chips' counts: once per rows and chips, not on every render (a list in blocks renders as the window moves)
  const countOf = (list: T[]) => presetCountBy ? new Set(list.map(presetCountBy)).size : list.length;
  // eslint-disable-next-line react-hooks/exhaustive-deps -- `countOf` is `presetCountBy`
  const presetCounts = useMemo(() => presets.map((item) => countOf(counted.filter(item.test))), [counted, presets, presetCountBy]);

  const filtered = useMemo(() => {
    const result = searched.filter((row) => !activePreset || activePreset.test(row));
    const column = sort ? columns.find((item) => item.key === sort.key) : undefined;
    if (!sort || !column) return result;
    const key = column.sortValue ?? column.value;
    const numeric = column.sortValue ? true : column.numeric;
    if (!groupSort) return result.sort((a, b) => (emptiesLast
      ? directed(key(a), key(b), sort.direction, numeric)
      : sort.direction * compareCells(key(a), key(b), numeric)));
    if (!grouping) return result;
    // A sort inside groups: the groups stay in the screen's order (of their first row), the rows sort inside each —
    // before the page is cut, so a list shown in pages is sorted as a whole.
    const rank = new Map<string, number>();
    return result.map((row, index) => {
      const name = groupParent ? JSON.stringify([groupParent(row), grouping(row)]) : grouping(row);
      if (!rank.has(name)) rank.set(name, rank.size);
      return { row, group: rank.get(name)!, index };
    }).sort((a, b) => a.group - b.group || directed(key(a.row), key(b.row), sort.direction, numeric) || a.index - b.index)
      .map((item) => item.row);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `grouping` is `groupBy`, or the list's one block
  }, [searched, columns, sort, activePreset, groupSort, groupBy, groupParent, blocks, label, emptiesLast]);

  // A narrowed list (search, filter or chip) shows a column that the sparse rule hid by default when one of the found rows
  // has a value in it: the match must not sit in a column nobody sees.
  const found = sparse && sparse.rare.size > 0 && (query.trim() || activePreset || Object.values(filters).some((value) => value.trim())) ? filtered : null;
  const revealed = useMemo(() => {
    const keys = new Set<string>();
    if (found && found.length < rows.length) for (const column of columns) if (sparse!.rare.has(column.key) && found.some((row) => filledCell(column.value(row)))) keys.add(column.key);
    return keys;
  }, [found, columns, sparse, rows.length]);
  const visible = arranged.filter((column) => column.key === lockedKey || !hidden.includes(column.key) || revealed.has(column.key));

  // A search, a column filter or a chip opens every group of a folded-by-default list (the rows found are seen at once);
  // the user's flips start over whenever that changes.
  const narrowed = Boolean(query.trim() || activePreset || Object.values(filters).some((value) => value.trim()));
  // Blocks start open, including screens that still pass the old foldedByDefault option.
  const foldAll = Boolean(!blocks && collapsibleGroups && foldedByDefault && !narrowed);
  const foldScope = JSON.stringify([storageKey, query, filters, preset]);
  useEffect(() => { setSearchFolds({ scope: foldScope, folds: OPEN_BLOCKS }); }, [foldScope]);
  const blockFolds = narrowed ? (searchFolds.scope === foldScope ? searchFolds.folds : OPEN_BLOCKS) : persistentFolds;
  function changeBlockFolds(change: (current: BlockFolds) => BlockFolds) {
    if (narrowed) setSearchFolds((current) => ({ scope: foldScope, folds: change(current.scope === foldScope ? current.folds : OPEN_BLOCKS) }));
    else setStoredFolds((current) => ({ key: storageKey, folds: change(current.key === storageKey ? current.folds : savedFolds) }));
  }
  // Reset only on a real change of foldAll: the mount run must not undo a flip made right after the first render.
  const shownFoldAll = useRef(foldAll);
  useEffect(() => {
    if (shownFoldAll.current === foldAll) return;
    shownFoldAll.current = foldAll;
    setFlipped(new Set());
  }, [foldAll]);
  const isFolded = (name: string) => blocks ? blockFolds.blocks.has(name)
    : Boolean(collapsibleGroups) && (collapsedGroups ? collapsedGroups.has(name) : foldAll !== flipped.has(name));
  const isSectionFolded = (section: string | undefined) => section !== undefined && blockFolds.sections.has(section);
  const blockBodyId = (name: string) => `${blockId}-block-${encodeURIComponent(name)}`;
  const blockHeadingId = (name: string) => `${blockId}-heading-${encodeURIComponent(name)}`;

  // Blocks put only the rows near the screen in the page (below), so they show the whole list — no pages, nothing cut.
  // Without IntersectionObserver (an old browser, tests) the list goes in pages as before.
  const windowed = blocks && !renderAll && typeof IntersectionObserver !== "undefined";
  const shown = windowed || renderAll ? filtered : filtered.slice(0, limit);
  const groups: Array<[string, T[]]> = [];
  const parentRows = new Map<string, T[]>();
  if (groupParent && !blocks && !cards) {
    const parents = new Map<string, Map<string, T[]>>();
    for (const row of shown) {
      const parent = groupParent(row);
      if (!parents.has(parent)) { parents.set(parent, new Map()); parentRows.set(parent, []); }
      parentRows.get(parent)!.push(row);
      const children = parents.get(parent)!;
      const name = grouping?.(row) ?? "";
      if (!children.has(name)) children.set(name, []);
      children.get(name)!.push(row);
    }
    for (const children of parents.values()) groups.push(...children);
  } else if (grouping) {
    const byName = new Map<string, T[]>();
    for (const row of shown) {
      const name = grouping(row);
      if (!byName.has(name)) { byName.set(name, []); groups.push([name, byName.get(name)!]); }
      byName.get(name)!.push(row);
    }
    // The header's sort with `groupSort` orders the rows inside every group (`filtered`); the groups stay where they are.
  } else groups.push(["", shown]);
  // Editing, navigation and selection share the screen's row order, excluding folded blocks and sections.
  const lines = groups.flatMap(([name, groupRows]) => isFolded(name) || (blocks && isSectionFolded(blockSection?.(name))) ? [] : groupRows);
  const lineKeys = new Set(lines.map(rowKey));
  const linesSig = JSON.stringify([...lineKeys]);
  const keys = new Set(rows.map(rowKey));
  // Свёрнутая группа таблицы остаётся в выборе: массовые действия работают и с отмеченными строками внутри неё (блоки `blocks` — как раньше, без свёрнутых).
  const selectableKeys = new Set(groups.flatMap(([name, groupRows]) => blocks && (isFolded(name) || isSectionFolded(blockSection?.(name))) ? [] : groupRows).map(rowKey));
  const selectedRows = rows.filter((row) => selectableKeys.has(rowKey(row)) && selected.has(rowKey(row)));
  // Выбор переживает перезагрузку данных только для строк, которые остались.
  useEffect(() => {
    setSelected((current) => {
      const next = new Set([...current].filter((key) => keys.has(key)));
      return next.size === current.size ? current : next;
    });
  }, [rows]); // eslint-disable-line react-hooks/exhaustive-deps

  function toggleSort(key: string) {
    setSort((current) => {
      if (!current || current.key !== key) return { key, direction: 1 };
      if (current.direction === 1) return { key, direction: -1 };
      return null;
    });
  }

  // Shift+щелчок по флажку отмечает (или снимает) все строки от прошлого щелчка до этого, как в таблицах.
  const anchor = useRef<string | null>(null);
  function toggleRow(key: string, checked: boolean, shift: boolean) {
    const sequence = lines.map(rowKey);
    const from = anchor.current;
    setSelected((current) => selectRange(sequence, current, from, key, checked, shift));
    anchor.current = key;
  }

  const allShownSelected = lines.length > 0 && lines.every((row) => selected.has(rowKey(row)));
  function toggleAll(checked: boolean) {
    setSelected((current) => {
      const next = new Set(current);
      for (const row of lines) {
        if (checked) next.add(rowKey(row)); else next.delete(rowKey(row));
      }
      return next;
    });
  }

  function toggleGroup(groupRows: T[], checked: boolean) {
    setSelected((current) => {
      const next = new Set(current);
      for (const row of groupRows) {
        if (!lineKeys.has(rowKey(row))) continue;
        if (checked) next.add(rowKey(row)); else next.delete(rowKey(row));
      }
      return next;
    });
  }

  async function runBulk(action: DataBulkAction<T>, actionRows = selectedRows) {
    setRunning(action.label);
    try {
      await action.run(actionRows);
      setSelected(new Set());
    } catch { /* ошибку показывает страница, выбор остаётся */ } finally {
      setRunning("");
    }
  }

  function download() {
    const columnsOut = exportAll ? arranged : arranged.filter((column) => column.export !== false && (column.export || visible.includes(column)));
    const blob = new Blob([utf16Bytes(tableText(exportAll ? rows : filtered, columnsOut))], { type: "text/tab-separated-values" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `${exportName}.xls`;
    link.click();
    URL.revokeObjectURL(url);
  }

  // --- Columns: order, width, caption ---
  const moveColumn = (key: string, target: string) => setOrder(moveKey(ordered.map((column) => column.key), key, target));
  function shiftColumn(key: string, delta: number) {
    const list = ordered.map((column) => column.key);
    const target = list[list.indexOf(key) + delta];
    if (target) setOrder(moveKey(list, key, target));
  }
  const setWidth = (key: string, width: number | null) => setWidths((current) => {
    const next = { ...current };
    if (width === null) delete next[key]; else next[key] = clampWidth(width);
    return next;
  });
  /** Ширина текста колонки сейчас: перетянутая или измеренная по заголовку на экране. */
  function widthNow(key: string) {
    if (widths[key]) return widths[key];
    const head = [...(rootRef.current?.querySelectorAll<HTMLElement>("th[data-col]") ?? [])].find((item) => item.dataset.col === key);
    const measured = (head?.getBoundingClientRect().width ?? 0) - CELL_PAD;
    return measured > 0 ? measured : 120;
  }
  function startResize(event: ReactPointerEvent<HTMLSpanElement>, key: string) {
    event.preventDefault();
    event.stopPropagation();
    const handle = event.currentTarget;
    const start = event.clientX;
    const base = widthNow(key);
    try { handle.setPointerCapture(event.pointerId); } catch { /* jsdom, старые браузеры */ }
    const move = (next: PointerEvent) => setWidth(key, base + next.clientX - start);
    const stop = () => {
      handle.removeEventListener("pointermove", move);
      handle.removeEventListener("pointerup", stop);
      handle.removeEventListener("pointercancel", stop);
    };
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", stop);
    handle.addEventListener("pointercancel", stop);
  }
  function resetView() {
    setOrder(undefined);
    setWidths({});
    setTitles({});
    setHidden(defaultHidden());
    if (personalKey && personalReady) {
      resetPersonalView(personalKey);
      personalBase.current = RESET_BASE;
      setPersonalTick((value) => value + 1); // the layout after the reset is the new base, even when nothing moved
    }
  }
  /** «Только нужные»: общий набор, а пока его нет — умолчание таблицы. */
  function onlyNeeded() {
    if (sharedView) { applyShared(); return; }
    setOrder(undefined);
    setHidden(defaultHidden());
  }
  async function publishView() {
    if (!sharedKey || !columnViews) return;
    setSharing(null);
    try {
      await columnViews.save(sharedKey, ordered.map((column) => ({ key: column.key, visible: column.key === lockedKey || !hidden.includes(column.key) })));
      setSharing({ tone: "ok", text: "Сохранено для всех" });
    } catch (reason) {
      setSharing({ tone: "danger", text: failure(reason) });
    }
  }
  const customized = Boolean(order || Object.keys(widths).length || Object.keys(titles).length);

  const selectable = bulkActions.length > 0;
  const sized = !fixedLayout;
  const growing = sized && !blocks && visible.some((column) => column.grow);
  // The `grow` columns stop at their longest text when the screen has room to spare; the filler takes the rest. The page is
  // measured once per data and columns (`growKey`); the box's width and a dragged column only change the arithmetic.
  const growMeasure = useRef<{ key: string; rows: number; screen: number; measure: GrowMeasure | null } | null>(null);
  const growRoom = useRef(0);
  const [, redrawGrown] = useState(0);
  function grownWidths(): Record<string, number> | null {
    const measure = growMeasure.current?.measure;
    if (!growing || cards || !rows.length || !measure) return null;
    let total = measure.total;
    const now = (key: string) => {
      const head = measure.heads[key];
      return head && widths[key] ? widths[key] + head.pad : head?.width ?? 0;
    };
    for (const column of visible) if (widths[column.key]) total += now(column.key) - (measure.heads[column.key]?.width ?? 0);
    const result = growCaps(total, growRoom.current, visible.filter((column) => column.grow)
      .map((column) => ({ key: column.key, natural: now(column.key), dragged: Boolean(widths[column.key]) })));
    // the other columns keep their measured width too: a search that leaves shorter texts moves nothing
    if (result) for (const column of visible) {
      if (!column.grow && column.width === undefined && !widths[column.key] && measure.heads[column.key]) result[column.key] = Math.ceil(measure.heads[column.key].width);
    }
    return result;
  }
  const grown = grownWidths();
  const filler = sized && (grown !== null || !visible.some((column) => column.grow));
  const span = visible.length + (selectable ? 1 : 0) + (filler ? 1 : 0);
  // A block shows the chosen columns that are its own (`blockColumns`); a row — those of its block.
  const ownKeys = new Map<string, Set<string> | null>();
  const keysOf = (name: string) => {
    if (!ownKeys.has(name)) { const keys = blocks ? blockColumns?.(name) : undefined; ownKeys.set(name, keys ? new Set(keys) : null); }
    return ownKeys.get(name)!;
  };
  const columnsOf = (name: string) => { const keys = keysOf(name); return keys ? visible.filter((column) => keys.has(column.key)) : visible; };
  const rowHas = (row: T, key: string) => !blocks || !blockColumns || !grouping || (keysOf(grouping(row))?.has(key) ?? true);
  // The values of each filter column: once per rows and columns, not on every render (a list of a thousand rows).
  const filterOptions = useMemo(() => new Map(columns.filter((column) => column.filter).map((column) =>
    [column.key, [...new Set(rows.map((row) => String(column.value(row) ?? "")))].sort((a, b) => compareCells(a, b))] as const)), [rows, columns]);

  // A block's count is of all its rows that passed the search, filters and chip (a long list shows them in pages).
  const blockTotals = new Map<string, number>();
  if (blocks && grouping) for (const row of filtered) blockTotals.set(grouping(row), (blockTotals.get(grouping(row)) ?? 0) + 1);
  /* Blocks fit the page width with no scroll box of their own (owner 25.10.2026: «почему пролистывание есть — это
     неудобно»): the blocks go level — one set of widths for all of them, each column as wide as its longest text (measured
     from the data on a canvas, blockLayout.ts — not by laying the page out); when the columns are wider than the list,
     the text columns narrow in proportion (cut with «…», the whole text on hover), numbers keep their width. The tables
     use the fixed layout: one line per row, the page is laid out once. The header row sticks under the list's toolbar. */
  const [room, setRoom] = useState(0);
  const fonts = useRef<Record<"head" | "cell" | "key", string>>({ head: "600 13px sans-serif", cell: "13px sans-serif", key: "600 13px sans-serif" });
  useLayoutEffect(() => {
    const root = rootRef.current;
    if (!blocks || !root) return;
    const fontOf = (node: Element | null, fallback: string) => {
      if (!node) return fallback;
      const style = window.getComputedStyle(node);
      return style.fontFamily ? `${style.fontWeight} ${style.fontSize} ${style.fontFamily}` : fallback;
    };
    fonts.current = {
      head: fontOf(root.querySelector("thead th"), fonts.current.head),
      cell: fontOf(root.querySelector("tbody td:not(.key)"), fonts.current.cell),
      key: fontOf(root.querySelector("tbody td.key"), fonts.current.key),
    };
    const measure = () => {
      // a hidden list (a series opened over it) keeps its widths until it shows again
      if (!root.getClientRects().length) return;
      const bar = root.querySelector<HTMLElement>(":scope > .table-toolbar");
      const barStyle = bar ? window.getComputedStyle(bar) : null;
      root.style.setProperty("--dt-head-top", bar && barStyle?.position === "sticky" ? `${(parseFloat(barStyle.top) || 0) + bar.offsetHeight}px` : "0px");
      setRoom(root.clientWidth);
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    let width = root.clientWidth;
    const observer = new ResizeObserver(() => {
      if (root.clientWidth === width) return;
      width = root.clientWidth;
      measure();
    });
    observer.observe(root);
    return () => observer.disconnect();
  }, [blocks]);
  const widthsSig = JSON.stringify(widths);
  // The longest texts of the `grow` columns over ALL rows: a search, a chip, a sort or the next page change nothing here,
  // so the columns do not jump while the user types.
  const growSig = growing ? visible.map((column) => [column.key, column.title, column.width, column.minWidth, column.maxWidth, Boolean(column.grow), Boolean(widths[column.key])].join("\u0001")).join("\u0002") : "";
  const growTexts = useMemo(() => growing ? visible.filter((column) => column.grow)
    .map((column) => longestTexts(rows.map((row) => String(column.value(row) ?? "")))) : [],
  // eslint-disable-next-line react-hooks/exhaustive-deps -- `growSig` stands for `visible`
  [rows, growSig]);
  const growKey = growing ? JSON.stringify([rows.length, growSig, selectable, growTexts]) : "";
  const settleGrow = useRef((_again: boolean) => {});
  settleGrow.current = (again) => {
    const table = growing && !cards ? tableRef.current : null;
    const wrap = table?.parentElement;
    if (!table || !wrap) return;
    if (wrap.clientWidth) growRoom.current = wrap.clientWidth;
    const known = growMeasure.current;
    // (too wide for its box last time — look again: a column may have been dragged narrower, the box may have grown)
    // the next page of the whole list («ещё») is measured too; a narrowed list never is — nothing moves while the user types
    if (again || known?.key !== growKey || known.measure === null || (!narrowed && shown.length > known.rows)) {
      const measure = measureGrow(table, grown !== null);
      if (measure !== undefined) {
        if (measure) addUnseenRows(table, measure);
        growMeasure.current = { key: growKey, rows: shown.length, screen: window.innerWidth, measure };
      }
    }
    // (nothing changed — no update at all: a table with no spare width renders exactly as often as before)
    if (JSON.stringify(grownWidths()) !== JSON.stringify(grown)) redrawGrown((count) => count + 1);
  };
  /** The rows that are not in the page (the next pages, a folded group, a search): a longer text among them than among the
      shown ones widens the column by the difference (canvas, the table's font). */
  function addUnseenRows(table: HTMLTableElement, measure: GrowMeasure) {
    let at = 0;
    for (const column of visible) {
      if (!column.grow) continue;
      const all = growTexts[at++];
      const head = measure.heads[column.key];
      const seen = longestTexts(shown.filter((row) => !grouping || !isFolded(grouping(row))).map((row) => String(column.value(row) ?? "")));
      if (!head || widths[column.key] || all.join("\u0001") === seen.join("\u0001")) continue;
      const fontOf = (node: Element) => { const style = window.getComputedStyle(node); return `${style.fontWeight} ${style.fontSize} ${style.fontFamily}`; };
      const cell = fontOf(table.querySelector(":scope > tbody > tr:not(.group-row) > td.grow")!);
      const text = canvasMeasure({ head: fontOf(table.querySelector(":scope > thead > tr > th.grow")!), cell, key: cell });
      const widest = (texts: string[]) => Math.max(0, ...texts.map((value) => text(value, "cell")));
      // what the cell shows besides its text (a button, a mark): the measured width over the text, the caption and `minWidth`
      const floor = Math.max(text(column.title, "head"), column.wrap && typeof column.minWidth === "number" ? column.minWidth : 0);
      const besides = Math.max(0, head.width - head.pad - Math.max(widest(seen), floor));
      const more = Math.max(0, head.pad + widest(all) + besides - head.width);
      head.width += more;
      measure.total += more;
    }
  }
  // Before the browser paints. Rows and folds: the first rows of this data may come into the page only now.
  useLayoutEffect(() => { settleGrow.current(false); }, [growing, Boolean(cards), growKey, widthsSig, narrowed ? shown.length > 0 : shown.length, flipped, collapsedGroups]);
  // The room: the box's own width changes only the arithmetic (a window as wide as its table must not chase itself);
  // another screen width may change the texts' widths too — one more measurement when it settles.
  useEffect(() => {
    const wrap = growing && !cards ? tableRef.current?.parentElement : null;
    if (!wrap || typeof ResizeObserver === "undefined") return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const observer = new ResizeObserver(() => {
      if (!wrap.clientWidth || wrap.clientWidth === growRoom.current) return;
      const known = growMeasure.current;
      settleGrow.current(false);
      if (known?.measure && known.screen !== window.innerWidth) { clearTimeout(timer); timer = setTimeout(() => settleGrow.current(true), 150); }
    });
    observer.observe(wrap);
    return () => { clearTimeout(timer); observer.disconnect(); };
  }, [growing, Boolean(cards)]);
  // The columns of each table (a block shows its own, `blockColumns`); the widths are measured once per data and columns —
  // not on a search, a chip or a sort: the columns keep their widths while the user types.
  const visibleSig = visible.map((column) => `${column.key}\u0001${column.title}`).join("\u0002");
  const tableColumns = useMemo(() => {
    if (!blocks) return [] as DataColumn<T>[][];
    const sets = new Map<string, DataColumn<T>[]>();
    const names = grouping ? new Set(rows.map(grouping)) : new Set([""]);
    for (const name of names) {
      const own = columnsOf(name);
      sets.set(own.map((column) => column.key).join(","), own);
    }
    return [...sets.values()];
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `visibleSig` stands for `visible`
  }, [blocks, rows, visibleSig, groupBy, blockColumns]);
  const levelled = useMemo(() => {
    if (!blocks || room <= 0) return null;
    const free = (column: DataColumn<T>) => !widths[column.key] && column.width === undefined && !column.grow;
    const measured: LevelColumn[] = visible.filter(free).map((column) => ({
      key: column.key, title: column.title, numeric: Boolean(column.numeric), first: column === visible[0], rendered: Boolean(column.render),
      // (a wrap width, `maxWidth`, does not cap it: a row is one line, a too wide list cuts its widest texts first)
      texts: rows.map((row) => String(column.value(row) ?? "")),
    }));
    const measure = canvasMeasure(fonts.current);
    const natural = naturalWidths(measured, measure);
    // numbers and the record's name (the first column) are never cut to fit: the other texts give way
    const whole = new Set(measured.filter((column) => column.numeric || column.first).map((column) => column.key));
    const taken = (column: DataColumn<T>) => widths[column.key] ? widths[column.key] + CELL_PAD
      : typeof column.width === "number" ? column.width
        : column.grow ? (typeof column.minWidth === "number" ? column.minWidth : 240) : 0;
    const tables: LevelTable[] = tableColumns.map((own) => ({
      keys: own.filter((column) => natural.has(column.key)).map((column) => column.key),
      taken: (selectable ? SELECT_WIDTH : 0) + own.reduce((sum, column) => sum + (natural.has(column.key) ? 0 : taken(column)), 0),
    }));
    const result = levelWidths(natural, whole, tables, room, captionFloors(measured, measure), frame ? fullWidths(measured, measure) : undefined);
    const wide = new Map(tableColumns.map((own, index) => [own.map((column) => column.key).join(","), result.wide[index]]));
    return { widths: result.widths, wide };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `visibleSig`/`widthsSig` stand for `visible`/`widths`
  }, [blocks, room, rows, visibleSig, widthsSig, tableColumns, selectable, frame]);

  /* Blocks put only the rows near the screen in the page: a block goes in by pieces of `CHUNK_ROWS` rows; a piece (or a
     whole block) far from the screen is empty space of its height (measured once it was shown). An IntersectionObserver
     on the scroll box tells which pieces are near — no work on the scroll itself. */
  const [near, setNear] = useState<ReadonlySet<string> | null>(null);
  // a block no taller than this is one piece (all its rows or none)
  const screenHeight = typeof window !== "undefined" && window.innerHeight > 0 ? window.innerHeight : 900;
  const heights = useRef(new Map<string, number>());
  const headHeight = useRef(HEAD_HEIGHT);
  const gaps = useRef(new Map<string, { keys: string[]; tops: number[]; heights: number[] }>());
  gaps.current = new Map();
  const observer = useRef<IntersectionObserver | null>(null);
  const observed = useRef(new Set<Element>());
  useEffect(() => () => { observer.current?.disconnect(); observer.current = null; observed.current.clear(); }, []);
  // Belt and braces: when a scroll or a resize settles, a block that is on the screen but still empty space (whatever
  // the observer said — zoom, fractional pixels) is marked near. One read of a few boxes, not on every scroll event.
  useEffect(() => {
    const root = rootRef.current;
    if (!windowed || !root) return;
    const box = scrollParent(root);
    let timer: ReturnType<typeof setTimeout> | undefined;
    const check = () => {
      const view = box ? box.getBoundingClientRect() : { top: 0, bottom: window.innerHeight };
      const missing = [...root.querySelectorAll<HTMLElement>(".dt-window-gap[data-window]")].filter((gap) => {
        const rect = gap.getBoundingClientRect();
        return rect.height > 0 && rect.bottom > view.top && rect.top < view.bottom;
      }).map((gap) => blockKey(gap.dataset.window!));
      if (missing.length) setNear((current) => missing.every((key) => current?.has(key)) ? current : new Set([...(current ?? []), ...missing]));
    };
    // one timer per pause, not one per scroll event: it checks again until the page stood still for 150 ms
    let last = 0;
    const wait = () => { timer = setTimeout(() => { if (performance.now() - last < 150) wait(); else { timer = undefined; check(); } }, 150); };
    const settle = () => { last = performance.now(); if (timer === undefined) wait(); };
    const target: HTMLElement | Window = box ?? window;
    target.addEventListener("scroll", settle, { passive: true });
    window.addEventListener("resize", settle, { passive: true });
    return () => { clearTimeout(timer); target.removeEventListener("scroll", settle); window.removeEventListener("resize", settle); };
  }, [windowed]);
  useLayoutEffect(() => {
    const root = rootRef.current;
    if (!windowed || !root) return;
    if (!observer.current) {
      observer.current = new IntersectionObserver((entries) => setNear((current) => {
        const next = new Set(current ?? []);
        for (const entry of entries) {
          const node = entry.target as HTMLElement;
          if (node.dataset.chunk !== undefined) {
            if (entry.isIntersecting) next.add(node.dataset.chunk); else next.delete(node.dataset.chunk);
            continue;
          }
          // A whole block (its box: the table or the empty space standing for it). The observer speaks only when the box
          // starts or stops crossing the screen's margin, so «the block is near» is kept as such: a block that came in by
          // its header alone (no piece reached — a wheel moves the page a few pixels at a time) used to be asked never
          // again and stayed an empty box on the screen (26.10.2026, «Коаксиальные кабели»). A near block always shows rows.
          const name = node.dataset.window;
          if (name === undefined) continue;
          if (entry.isIntersecting) next.add(blockKey(name)); else next.delete(blockKey(name));
          // the pieces of a far block that the screen (with its margin) now reaches
          const layout = gaps.current.get(name);
          if (!layout) continue;
          const bounds = entry.rootBounds;
          layout.keys.forEach((key, index) => {
            const top = entry.boundingClientRect.top + headHeight.current + layout.tops[index];
            if (entry.isIntersecting && (!bounds || (top + layout.heights[index] >= bounds.top && top <= bounds.bottom))) next.add(key);
            if (!entry.isIntersecting) next.delete(key);
          });
        }
        const same = current !== null && next.size === current.size && [...next].every((key) => current.has(key));
        return same ? current : next;
      }), { root: scrollParent(root), rootMargin: WINDOW_MARGIN });
    }
    for (const node of root.querySelectorAll("[data-chunk], [data-window]")) {
      if (!observed.current.has(node)) { observer.current.observe(node); observed.current.add(node); }
    }
    for (const node of [...observed.current]) {
      if (!node.isConnected) { observer.current.unobserve(node); observed.current.delete(node); }
    }
    // the shown pieces' heights: the empty space of a piece out of the window is as tall as the piece was. Read on the
    // next frame, when the page is laid out for painting anyway (a read right after the change would lay it out twice);
    // only pieces not measured yet.
    const fresh = [...root.querySelectorAll<HTMLElement>("tbody[data-sig]:not(.dt-gap)")].filter((body) => !heights.current.has(body.dataset.sig!));
    const head = headHeight.current === HEAD_HEIGHT ? root.querySelector<HTMLElement>(":scope > .table-wrap > table > thead") : null;
    if (!fresh.length && !head) return;
    const measure = () => {
      for (const body of fresh) if (body.isConnected && body.offsetHeight > 0) heights.current.set(body.dataset.sig!, body.offsetHeight);
      if (head?.isConnected && head.offsetHeight) headHeight.current = head.offsetHeight;
    };
    if (typeof requestAnimationFrame !== "function") { measure(); return; }
    const frame = requestAnimationFrame(measure);
    return () => cancelAnimationFrame(frame);
  });

  // --- Cells edited in place ---
  const byKey = new Map(rows.map((row) => [rowKey(row), row]));
  const editable = (column: DataColumn<T> | undefined, row: T | undefined): column is DataColumn<T> & { edit: DataCellEdit<T> } =>
    Boolean(column?.edit && row && rowHas(row, column.key) && (column.edit.enabled?.(row) ?? true));
  const textOf = (column: DataColumn<T>, row: T) => column.edit?.value ? column.edit.value(row) : String(column.value(row) ?? "");
  // A choice cell copies what it shows (the size «22», not the size row's id); a paste finds the option again.
  const copyOf = (column: DataColumn<T>, row: T) => column.edit?.options ? String(column.value(row) ?? "") : textOf(column, row);
  /** The value a typed or pasted text writes: a choice cell takes an option of its list, or refuses. */
  function resolve(column: DataColumn<T>, row: T, text: string): string {
    const options = column.edit?.options?.(row);
    if (!options || text === textOf(column, row)) return text;
    const option = findOption(options, text);
    if (!option) throw new Error(`«${text}» — нет в списке`);
    return option.value;
  }
  const nameOf = (row: T) => rowLabel?.(row) ?? rowKey(row);
  // A choice opened by the mouse shows its list at once; arrows in a closed list only move the draft (Enter writes it),
  // a pick by the mouse is written at once.
  const pickerOnOpen = useRef(false);
  const keyed = useRef(false);
  const hasEditing = visible.some((column) => column.edit);
  // The grid is one Tab stop: the active cell, or the first editable one.
  const activeRow = active && lineKeys.has(active.row) ? byKey.get(active.row) : undefined;
  const entry: CellRef | null = active && editable(visible.find((column) => column.key === active.col), activeRow) ? active : (() => {
    for (const row of lines) {
      const column = visible.find((item) => editable(item, row));
      if (column) return { row: rowKey(row), col: column.key };
    }
    return null;
  })();
  // Folding the active row must leave one reachable cell; an editor/range cannot stay on an unmounted cell.
  useEffect(() => {
    if (active && !sameCell(active, entry)) {
      setActive(entry);
      setRangeFrom(null);
      setEditing(null);
    }
  }, [active, entry]);

  function step(cell: CellRef, where: Step): CellRef | null {
    const r = lines.findIndex((row) => rowKey(row) === cell.row);
    const c = visible.findIndex((column) => column.key === cell.col);
    if (r < 0 || c < 0) return null;
    if (where === "up" || where === "down") {
      const by = where === "down" ? 1 : -1;
      for (let i = r + by; i >= 0 && i < lines.length; i += by) {
        if (editable(visible[c], lines[i])) return { row: rowKey(lines[i]), col: cell.col };
      }
      return null;
    }
    const forward = where === "right" || where === "next";
    const wrap = where === "next" || where === "prev";
    let i = r;
    let j = c;
    for (;;) {
      j += forward ? 1 : -1;
      if (j < 0 || j >= visible.length) {
        if (!wrap) return null;
        i += forward ? 1 : -1;
        if (i < 0 || i >= lines.length) return null;
        j = forward ? 0 : visible.length - 1;
      }
      if (editable(visible[j], lines[i])) return { row: rowKey(lines[i]), col: visible[j].key };
    }
  }

  /** Rows of the selected range (in the active cell's column, as they stand on the screen), top first. */
  function rangeRows(): T[] {
    if (!active) return [];
    const column = visible.find((item) => item.key === active.col);
    const at = lines.findIndex((row) => rowKey(row) === active.row);
    const from = rangeFrom === null ? at : lines.findIndex((row) => rowKey(row) === rangeFrom);
    if (!column || at < 0 || from < 0) return [];
    return lines.slice(Math.min(at, from), Math.max(at, from) + 1).filter((row) => editable(column, row));
  }

  function select(cell: CellRef | null, extend = false) {
    if (!cell) return;
    if (extend && active && active.col === cell.col) setRangeFrom((current) => current ?? active.row);
    else setRangeFrom(null);
    setActive(cell);
  }

  function startEdit(cell: CellRef, draft?: string, byPointer = false) {
    const row = byKey.get(cell.row);
    const column = visible.find((item) => item.key === cell.col);
    if (!editable(column, row)) return;
    const current = textOf(column, row!);
    let text = draft ?? current;
    const options = column.edit.options?.(row!);
    if (options && draft !== undefined) {
      // A typed letter picks the first option starting with it; Delete — the empty option when the list has one.
      const fold = (value: string) => value.toLowerCase();
      const option = draft === "" ? options.find((item) => item.value === "")
        : findOption(options, draft) ?? options.find((item) => fold(item.label).startsWith(fold(draft)));
      text = option ? option.value : current;
    }
    setNote(null);
    setRangeFrom(null);
    setActive(cell);
    keyed.current = false;
    pickerOnOpen.current = Boolean(options && byPointer);
    setEditing({ ...cell, draft: text, error: "", saving: false });
  }

  async function refresh() {
    try { await onEdited?.(); } catch { /* перечитать не вышло — строки остаются прежними */ }
  }

  async function commit(then: Step | "stay") {
    const edit = editingRef.current;
    if (!edit || edit.saving) return;
    const row = byKey.get(edit.row);
    const column = visible.find((item) => item.key === edit.col);
    const value = column?.edit?.options ? edit.draft : edit.draft.trim();
    const move = () => { if (then !== "stay") select(step(edit, then) ?? edit); };
    if (!editable(column, row) || value === textOf(column, row!).trim()) {
      setEditing(null);
      move();
      return;
    }
    setEditing({ ...edit, saving: true, error: "" });
    const still = (current: Editing | null) => sameCell(current, edit);
    try {
      await column.edit.save(row!, value);
    } catch (reason) {
      const text = failure(reason);
      // The typed value stays in the cell with the reason; the rows are read again, so Enter writes over the fresh value.
      setEditing((current) => still(current) ? { ...edit, saving: false, error: text } : current);
      if (!still(editingRef.current)) setNote({ tone: "danger", text: `${nameOf(row!)}, ${column.title}: ${text}` });
      await refresh();
      return;
    }
    await refresh();
    setEditing((current) => still(current) ? null : current);
    if (still(editingRef.current)) move();
  }

  /** Paste and fill-down: the same save per cell, one after another, and one line about the result. */
  async function writeMany(column: DataColumn<T>, cells: Array<{ row: T; value: string }>) {
    if (!column.edit) return;
    const failed: string[] = [];
    // A choice cell writes the option the text names; a text that names none is refused for that row.
    const todo = cells.filter((cell) => editable(column, cell.row)).flatMap((cell) => {
      try { return [{ row: cell.row, value: resolve(column, cell.row, cell.value.trim()) }]; } catch (reason) {
        failed.push(`${nameOf(cell.row)} — ${failure(reason)}`);
        return [];
      }
    }).filter((cell) => cell.value !== textOf(column, cell.row).trim());
    const total = todo.length + failed.length;
    if (!total) return;
    setNote({ tone: "info", text: `Записываем ячеек: ${todo.length}…` });
    for (const cell of todo) {
      try { await column.edit.save(cell.row, cell.value); } catch (reason) { failed.push(`${nameOf(cell.row)} — ${failure(reason)}`); }
    }
    await refresh();
    setNote(failed.length
      ? { tone: "danger", text: `Не записано ${failed.length} из ${total}: ${failed.slice(0, 3).join("; ")}${failed.length > 3 ? "…" : ""}` }
      : { tone: "ok", text: `${column.title}: записано ячеек — ${todo.length}` });
  }

  function paste(text: string) {
    if (!active) return;
    const column = visible.find((item) => item.key === active.col);
    if (!column?.edit) return;
    // A column copied from Excel or Sheets: one value per line (the first cell of a line copied with several columns).
    const values = text.replace(/\r\n?/g, "\n").replace(/\n+$/, "").split("\n").map((line) => line.split("\t")[0]);
    const range = rangeRows();
    if (values.length === 1 && range.length > 1) {
      void writeMany(column, range.map((row) => ({ row, value: values[0] })));
      return;
    }
    const start = lines.indexOf(range[0] ?? byKey.get(active.row)!);
    const targets = lines.slice(Math.max(start, 0)).filter((row) => editable(column, row)).slice(0, values.length);
    void writeMany(column, targets.map((row, index) => ({ row, value: values[index] })));
  }

  function fillDown() {
    if (!active) return;
    const column = visible.find((item) => item.key === active.col);
    if (!column?.edit) return;
    const range = rangeRows();
    if (range.length > 1) {
      const value = textOf(column, range[0]);
      void writeMany(column, range.slice(1).map((row) => ({ row, value })));
      return;
    }
    // One cell: the value of the editable cell above, as Ctrl+D in a sheet.
    const above = step(active, "up");
    const source = above && byKey.get(above.row);
    const row = byKey.get(active.row);
    if (source && row) void writeMany(column, [{ row, value: textOf(column, source) }]);
  }

  function cellKeys(event: ReactKeyboardEvent<HTMLTableCellElement>, cell: CellRef) {
    if (event.target !== event.currentTarget) return;
    const ctrl = event.ctrlKey || event.metaKey;
    const arrows: Record<string, Step> = { ArrowUp: "up", ArrowDown: "down", ArrowLeft: "left", ArrowRight: "right" };
    if (event.key === "Enter" || event.key === "F2") { event.preventDefault(); startEdit(cell); return; }
    if (event.key === "Escape") {
      event.preventDefault();
      setActive(null);
      setRangeFrom(null);
      const line = event.currentTarget.closest("tr");
      if (line?.tabIndex === 0) line.focus(); else event.currentTarget.blur();
      return;
    }
    if (event.key === "Delete" || event.key === "Backspace") { event.preventDefault(); startEdit(cell, ""); return; }
    if (ctrl && event.code === "KeyD") { event.preventDefault(); fillDown(); return; }
    if (arrows[event.key]) {
      event.preventDefault();
      const where = arrows[event.key];
      select(step(cell, where), event.shiftKey && (where === "up" || where === "down"));
      return;
    }
    if (event.key === "Tab") {
      const next = step(cell, event.shiftKey ? "prev" : "next");
      if (next) { event.preventDefault(); select(next); }
      return;
    }
    if (!ctrl && !event.altKey && event.key.length === 1) { event.preventDefault(); startEdit(cell, event.key); }
  }

  function editorKeys(event: ReactKeyboardEvent<HTMLInputElement | HTMLSelectElement>) {
    event.stopPropagation();
    if (event.key === "Enter") { event.preventDefault(); void commit(event.shiftKey ? "up" : "down"); }
    else if (event.key === "Tab") { event.preventDefault(); void commit(event.shiftKey ? "prev" : "next"); }
    else if (event.key === "Escape") { event.preventDefault(); setEditing(null); }
  }

  // Keyboard focus follows the active cell (not while its editor is open: the editor has it).
  useEffect(() => {
    if (!active || (editing && sameCell(editing, active))) return;
    const cell = [...(rootRef.current?.querySelectorAll<HTMLElement>("td[data-col]") ?? [])]
      .find((item) => item.dataset.col === active.col && item.dataset.row === active.row);
    if (cell && document.activeElement !== cell) cell.focus({ preventScroll: Boolean(cell.closest(".dt-scroll-x")) });
    // In a wide block the active cell comes into view through the block's bar (the block itself does not scroll).
    const wrap = cell?.closest<HTMLElement>(".dt-scroll-x");
    const bar = wrap?.querySelector<HTMLElement>(":scope > .dt-hscroll");
    if (cell && wrap && bar) {
      const key = wrap.querySelector<HTMLElement>("thead th.key, thead th:first-child")?.offsetWidth ?? 0;
      const left = cell.offsetLeft - key;
      const right = cell.offsetLeft + cell.offsetWidth - wrap.clientWidth;
      if (left < bar.scrollLeft) bar.scrollLeft = Math.max(0, left);
      else if (right > bar.scrollLeft) bar.scrollLeft = right;
      cell.scrollIntoView?.({ block: "nearest", inline: "nearest" });
    }
  }, [active, editing]);

  const inRange = new Set(rangeFrom !== null ? rangeRows().map(rowKey) : []);

  function renderCell(row: T, column: DataColumn<T>, index: number) {
    const key = rowKey(row);
    const width = widths[column.key];
    const sizedColumn = width ? { ...column, width } : column;
    const classes = [columnClass(sizedColumn, index, sized), width ? "dt-w" : ""];
    const style = width ? { "--dt-w": `${width}px` } as CSSProperties : undefined;
    const content = column.render ? column.render(row) : cellContent(column, column.value(row));
    const body = column.wrap
      ? <div className="cell-wrap" style={wrapStyle(column)}>{content}</div>
      // A narrowed column cuts long text with «…»: the whole value on hover.
      : width ? <div className="dt-clip" title={String(column.value(row) ?? "") || undefined}>{content}</div> : content;
    if (!editable(column, row)) {
      if (column.computed && hasEditing) classes.push("dt-computed");
      return <td key={column.key} className={classes.filter(Boolean).join(" ") || undefined} style={style} data-label={column.title}>{body}</td>;
    }
    const cell = { row: key, col: column.key };
    const isActive = sameCell(active, cell);
    const edit = editing && sameCell(editing, cell) ? editing : null;
    const options = edit ? column.edit.options?.(row) : undefined;
    if (column.edit.options) classes.push("dt-choice");
    classes.push("dt-editable", isActive ? "dt-active" : "", inRange.has(key) && active?.col === column.key ? "dt-in-range" : "",
      edit ? "dt-editing" : "", edit?.error ? "dt-error" : "");
    return (
      <td
        key={column.key}
        className={classes.filter(Boolean).join(" ")}
        style={style}
        data-label={column.title}
        data-row={key}
        data-col={column.key}
        tabIndex={edit ? undefined : sameCell(entry, cell) ? 0 : -1}
        onClick={(event) => {
          event.stopPropagation();
          if (edit) return;
          if (isActive && !event.shiftKey) startEdit(cell, undefined, true); else select(cell, event.shiftKey);
        }}
        onDoubleClick={(event) => { event.stopPropagation(); if (!edit) startEdit(cell, undefined, true); }}
        onKeyDown={(event) => cellKeys(event, cell)}
        onCopy={(event) => {
          if (edit || event.target !== event.currentTarget) return;
          event.preventDefault();
          const range = rangeRows();
          event.clipboardData.setData("text/plain", (range.length ? range : [row]).map((item) => copyOf(column, item)).join("\r\n"));
        }}
        onPaste={(event) => {
          if (edit || event.target !== event.currentTarget) return;
          event.preventDefault();
          paste(event.clipboardData.getData("text/plain"));
        }}
      >
        {edit ? <>
          {options ? <select
            className="dt-cell-input dt-cell-select"
            aria-label={`${column.title}: ${nameOf(row)}`}
            aria-invalid={edit.error ? true : undefined}
            aria-busy={edit.saving || undefined}
            autoFocus
            disabled={edit.saving}
            value={edit.draft}
            ref={(select) => {
              if (!select || !pickerOnOpen.current) return;
              pickerOnOpen.current = false;
              try { (select as HTMLSelectElement & { showPicker?: () => void }).showPicker?.(); } catch { /* the list opens on the next click */ }
            }}
            onPointerDown={() => { keyed.current = false; }}
            onChange={(event) => {
              const draft = event.target.value;
              const next = { ...edit, draft, error: "" };
              setEditing((current) => current && sameCell(current, edit) ? next : current);
              if (!keyed.current) { editingRef.current = next; void commit("stay"); }
            }}
            onKeyDown={(event) => { keyed.current = true; editorKeys(event); }}
            onClick={(event) => event.stopPropagation()}
            onBlur={() => { const current = editingRef.current; if (current && sameCell(current, edit) && !current.saving && !current.error) void commit("stay"); }}
          >
            {!options.some((option) => option.value === edit.draft) && <option value={edit.draft}>{copyOf(column, row) || EMPTY}</option>}
            {options.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
          </select> : <input
            className="dt-cell-input"
            autoComplete="off"
            aria-label={`${column.title}: ${nameOf(row)}`}
            aria-invalid={edit.error ? true : undefined}
            aria-busy={edit.saving || undefined}
            autoFocus
            inputMode={column.numeric ? "decimal" : undefined}
            readOnly={edit.saving}
            value={edit.draft}
            onChange={(event) => { const draft = event.target.value; setEditing((current) => current && sameCell(current, edit) ? { ...current, draft, error: "" } : current); }}
            onKeyDown={editorKeys}
            onClick={(event) => event.stopPropagation()}
            onBlur={() => { const current = editingRef.current; if (current && sameCell(current, edit) && !current.saving && !current.error) void commit("stay"); }}
          />}
          {edit.error && <small className="cell-edit-error" role="alert">{edit.error}</small>}
        </> : body}
      </td>
    );
  }

  function renderRow(row: T) {
    const key = rowKey(row);
    const cells = blocks && blockColumns && grouping ? columnsOf(grouping(row)) : visible;
    const open = expanded === key;
    const activate = onRowClick ? () => onRowClick(row) : renderDetail ? () => setExpanded(open ? null : key) : undefined;
    return (
      <Fragment key={key}>
        <tr
          className={[rowClassName?.(row) ?? "", activate ? "clickable" : "", open ? "open" : ""].join(" ").trim() || undefined}
          title={rowTitle?.(row) || undefined}
          onClick={activate}
          // A clickable row opens from the keyboard too: Tab to it, Enter (erp-dense-ui «Enter opens a row»).
          tabIndex={activate ? 0 : undefined}
          aria-expanded={renderDetail && !onRowClick ? open : undefined}
          onKeyDown={activate ? (event) => {
            if (event.target === event.currentTarget && (event.key === "Enter" || event.key === " ")) { event.preventDefault(); activate(); }
          } : undefined}
        >
          {selectable && (
            <td onClick={(event) => event.stopPropagation()}>
              <label className="sel-hit"><input type="checkbox" aria-label={rowLabel ? `Выбрать: ${rowLabel(row)}` : `Выбрать ${key}`} checked={selected.has(key)} onChange={() => undefined} onClick={(event) => toggleRow(key, event.currentTarget.checked, event.shiftKey)} /></label>
            </td>
          )}
          {cells.map((column, index) => renderCell(row, column, index))}
          {filler && <td className="dt-fill" aria-hidden="true" />}
        </tr>
        {open && renderDetail && (
          <tr className="detail"><td colSpan={span - visible.length + cells.length}><div className="detail-body">{renderDetail(row)}</div></td></tr>
        )}
      </Fragment>
    );
  }

  /** A wide block's bar moves the tables of every wide block together — their columns are level (`--dt-x` on the list);
      the key column stays in place. */
  function sideScroll(event: ReactUIEvent<HTMLDivElement>) {
    const x = event.currentTarget.scrollLeft;
    rootRef.current?.style.setProperty("--dt-x", `${x}px`);
    for (const bar of rootRef.current?.querySelectorAll<HTMLElement>(":scope > .table-wrap > .dt-hscroll") ?? []) {
      if (bar !== event.currentTarget && bar.scrollLeft !== x) bar.scrollLeft = x;
    }
  }
  /** A finger drawn sideways over a wide block moves its bar. The block leaves only the vertical move to the browser
      (`touch-action`, styles.css) — then this pointer is cancelled and the page scrolls; a field and a cell's own
      scroll box keep their gesture. */
  const swipe = useRef<{ pointer: number; x: number; y: number; left: number; bar: HTMLElement; moving: boolean } | null>(null);
  function swipeStart(event: ReactPointerEvent<HTMLDivElement>) {
    swipe.current = null;
    const bar = event.currentTarget.querySelector<HTMLElement>(":scope > .dt-hscroll");
    if (event.pointerType !== "touch" || !event.isPrimary || !bar) return;
    for (let node = event.target as HTMLElement | null; node && node !== event.currentTarget; node = node.parentElement) {
      if (node === bar || node.matches("input, select, textarea, .dt-resize")) return;
      if (node.scrollWidth > node.clientWidth + 1 && /auto|scroll/.test(window.getComputedStyle(node).overflowX)) return;
    }
    swipe.current = { pointer: event.pointerId, x: event.clientX, y: event.clientY, left: bar.scrollLeft, bar, moving: false };
  }
  function swipeMove(event: ReactPointerEvent<HTMLDivElement>) {
    const from = swipe.current;
    if (!from || from.pointer !== event.pointerId) return;
    const dx = event.clientX - from.x;
    const dy = event.clientY - from.y;
    if (!from.moving) {
      if (Math.max(Math.abs(dx), Math.abs(dy)) < SWIPE_START) return;
      if (Math.abs(dy) >= Math.abs(dx)) { swipe.current = null; return; }
      from.moving = true;
    }
    from.bar.scrollLeft = from.left - dx;
  }
  const swipeEnd = () => { swipe.current = null; };
  /** A sideways wheel or a trackpad swipe over a wide block moves its bar. */
  function sideWheel(event: ReactWheelEvent<HTMLDivElement>) {
    const bar = event.currentTarget.querySelector<HTMLElement>(":scope > .dt-hscroll");
    if (!bar) return;
    const delta = event.deltaX || (event.shiftKey ? event.deltaY : 0);
    if (delta) bar.scrollLeft += delta;
  }
  function toggleCollapsed(name: string) {
    if (!blocks && collapsedGroups && onToggleCollapsedGroup) {
      onToggleCollapsedGroup(name);
      return;
    }
    if (blocks) {
      changeBlockFolds((current) => {
        const next = new Set(current.blocks);
        if (!next.delete(name)) next.add(name);
        return { ...current, blocks: next };
      });
      return;
    }
    setFlipped((current) => {
      const next = new Set(current);
      if (!next.delete(name)) next.add(name);
      return next;
    });
  }
  const tableClass = ["grid wide", selectable ? "selectable" : "", sized ? "sized" : "", grown ? "dt-capped" : "", hasEditing ? "dt-edit-grid" : ""].filter(Boolean).join(" ");
  // Blocks: rows counted before a block (the first screens go in before the window knows where the list is); the rows
  // that stay in the page whatever the window (the active and the edited cell's, the opened one).
  let rowsBefore = 0;
  const pinned = new Set([active?.row, editing?.row, expanded].filter((key): key is string => Boolean(key)));
  // What a row shows besides its own data (a piece is drawn again when it changes): the screen's props (new on each of
  // its renders), the selection, the active and the edited cell, the opened row, the columns and their widths.
  const rowProps: unknown[] = [rows, columns, rowClassName, rowTitle, onRowClick, renderDetail, rowKey, rowLabel, blockColumns, groupBy];
  const lastRowProps = useRef<unknown[]>([]);
  const propsVersion = useRef(0);
  if (rowProps.some((value, index) => value !== lastRowProps.current[index])) { lastRowProps.current = rowProps; propsVersion.current += 1; }
  const rowToken = [propsVersion.current, identity(selected), identity(active), identity(editing), rangeFrom, expanded,
    entry ? `${entry.row}:${entry.col}` : "", linesSig, visibleSig, widthsSig, sized, filler, hasEditing].join("|");
  /** A block table's column widths (the fixed layout): dragged, set by the screen, levelled; `grow` and the filler take the rest. */
  function colsOf(heads: DataColumn<T>[]) {
    const widthOf = (column: DataColumn<T>) => widths[column.key] ? `${widths[column.key] + CELL_PAD}px`
      : column.width !== undefined ? cssSize(column.width)
        : column.grow ? undefined : levelled?.widths.has(column.key) ? `${levelled.widths.get(column.key)}px` : undefined;
    return <colgroup>
      {selectable && <col style={{ width: SELECT_WIDTH }} />}
      {heads.map((column) => <col key={column.key} style={{ width: widthOf(column) }} />)}
      {filler && <col />}
    </colgroup>;
  }
  /** Blocks: a block's bar that has just come into the page takes the list's sideways position. A stable function: React
      calls it once per bar, not on every render (setting `scrollLeft` lays the page out). */
  const placeBar = useCallback((bar: HTMLDivElement | null) => {
    const x = parseFloat(rootRef.current?.style.getPropertyValue("--dt-x") || "0") || 0;
    if (bar && x) bar.scrollLeft = x;
  }, []);
  /** Blocks: a cell cut with «…» shows its whole text on hover (set when the pointer comes, not on every cell). */
  function cutTitle(event: ReactMouseEvent<HTMLElement>) {
    const cell = (event.target as HTMLElement).closest?.("td");
    if (cell && !cell.title && !cell.querySelector("input, select") && cell.scrollWidth > cell.clientWidth + 1) {
      cell.title = (cell.textContent ?? "").trim();
    }
  }
  /** The header row: one per table — the whole list, or a block (`block`: its title and rows for «select all»). */
  function headOf(block: { title: string; rows: T[] } | null, heads: DataColumn<T>[] = visible) {
    return (
      <thead>
        <tr>
          {selectable && <th><label className="sel-hit">{block === null
            ? <input type="checkbox" aria-label="Выбрать все показанные" checked={allShownSelected} onChange={(event) => toggleAll(event.target.checked)} />
            : <input type="checkbox" aria-label={`Выбрать все: ${block.title}`} checked={block.rows.length > 0 && block.rows.every((row) => selected.has(rowKey(row)))} onChange={(event) => toggleGroup(block.rows, event.target.checked)} />}</label></th>}
          {heads.map((column, index) => {
            const direction = sort?.key === column.key ? sort.direction : 0;
            const width = widths[column.key];
            const dragged = dragKey.current;
            const drop = dropTarget === column.key && dragged
              ? visible.findIndex((item) => item.key === dragged) < index ? "dt-drop-after" : "dt-drop-before" : "";
            return (
              <th
                key={column.key}
                data-col={column.key}
                className={[columnClass(width ? { ...column, width } : column, index, sized), width ? "dt-w" : "", drop].filter(Boolean).join(" ") || undefined}
                style={{ ...(width ? { "--dt-w": `${width}px` } as CSSProperties : column.width ? { width: column.width } : undefined),
                  ...(grown?.[column.key] ? { width: grown[column.key] } : undefined) }}
                title={column.hint ?? (column.computed && hasEditing ? "Считается — в таблице не правится"
                  : groupSort ? "Сортировка — внутри каждой группы" : undefined)}
                aria-sort={direction === 1 ? "ascending" : direction === -1 ? "descending" : "none"}
                draggable
                onDragStart={(event) => {
                  if ((event.target as HTMLElement).closest?.(".dt-resize")) { event.preventDefault(); return; }
                  dragKey.current = column.key;
                  if (event.dataTransfer) { event.dataTransfer.effectAllowed = "move"; event.dataTransfer.setData("text/plain", column.title); }
                }}
                onDragOver={(event) => {
                  if (!dragKey.current || dragKey.current === column.key) return;
                  event.preventDefault();
                  if (dropTarget !== column.key) setDropTarget(column.key);
                }}
                onDragLeave={() => setDropTarget((current) => current === column.key ? null : current)}
                onDrop={(event) => {
                  event.preventDefault();
                  const moved = dragKey.current;
                  dragKey.current = null;
                  setDropTarget(null);
                  if (moved && moved !== column.key) moveColumn(moved, column.key);
                }}
                onDragEnd={() => { dragKey.current = null; setDropTarget(null); }}
              >
                <button type="button" className="sort-head" onClick={() => toggleSort(column.key)}>
                  {column.title}{direction === 1 ? " ▲" : direction === -1 ? " ▼" : ""}
                </button>
                <span
                  className="dt-resize"
                  aria-hidden="true"
                  title="Тянуть — ширина, двойной щелчок — по содержимому"
                  draggable={false}
                  onPointerDown={(event) => startResize(event, column.key)}
                  onDoubleClick={() => setWidth(column.key, null)}
                  onClick={(event) => event.stopPropagation()}
                />
              </th>
            );
          })}
          {filler && <th className="dt-fill" aria-hidden="true" />}
        </tr>
      </thead>
    );
  }

  const filterColumns = arranged.filter((column) => column.filter);
  // A filter is on when a value is chosen; "" means «все».
  const activeFilters = filterColumns.filter((column) => (filters[column.key] ?? "") !== "");
  const presetChips = presets.length > 0 || chips ? <div className="calendar-chips" role="group" aria-label="Быстрый отбор">
    {presets.length > 0 && <button type="button" className={`calendar-chip${preset ? "" : " active"}`} aria-pressed={!preset} onClick={() => setPreset("")}>Все · {countOf(counted)}</button>}
    {presets.map((item, index) => (
      <button type="button" key={item.label} className={`calendar-chip${preset === item.label ? " active" : ""}`} aria-pressed={preset === item.label} onClick={() => setPreset(preset === item.label ? "" : item.label)}>
        {item.label} · {presetCounts[index]}
      </button>
    ))}
    {chips}
  </div> : null;
  const foldNames = blocks ? [...blockTotals.keys()] : groups.map(([name]) => name);
  const foldShown = blocks ? blockTotals.size > 1 : Boolean(collapsibleGroups && foldedByDefault && groups.length > 1);
  const allOpen = foldNames.every((name) => !isFolded(name) && (!blocks || !isSectionFolded(blockSection?.(name))));
  // «open all» / «fold all» as flips from the default of the moment (folded, or open while searching)
  const foldAllButton = foldShown ? <button type="button" className="secondary small" aria-pressed={allOpen}
    onClick={() => {
      if (!blocks) { setFlipped(new Set(allOpen !== foldAll ? foldNames : [])); return; }
      changeBlockFolds((current) => {
        const next = new Set(current.blocks);
        const sections = new Set(current.sections);
        for (const name of foldNames) {
          if (allOpen) next.add(name); else next.delete(name);
          const section = blockSection?.(name);
          if (section !== undefined) sections.delete(section);
        }
        return { blocks: next, sections };
      });
    }}>{allOpen ? (frame ? "Свернуть все блоки" : "Свернуть все") : (frame ? "Развернуть все блоки" : "Развернуть все")}</button> : null;
  const searchForm = !hideSearch && <form className="table-search" role="search" onSubmit={(event) => { event.preventDefault(); onSearch?.(query.trim()); }}>
    <input ref={searchInput} className="search" type="search" aria-label={searchLabel ?? `Поиск: ${label}`} placeholder={searchPlaceholder ?? searchHint(visible)} value={query} maxLength={searchMaxLength}
      data-scan-target={frame ? "" : undefined} autoComplete="off" spellCheck={false} onChange={(event) => { setQuery(event.target.value); setLimit(pageSize); }} />
    {onSearch && <button type="submit" className="secondary small">{searchButton}</button>}
  </form>;
  const filtersButton = filterColumns.length > 0 && (
    <button type="button" className={activeFilters.length ? "secondary small filter-toggle active" : "secondary small filter-toggle"} aria-expanded={filtersOpen} onClick={() => setFiltersOpen((open) => !open)}>
      Фильтры{activeFilters.length ? ` · ${activeFilters.length}` : ""}
    </button>
  );
  const bulkButtons = filteredActions.filter((action) => !action.hidden?.(filtered)).map((action) => (
    <button type="button" key={action.label} className="secondary small" disabled={Boolean(running) || filtered.length === 0 || action.disabled?.(filtered)} onClick={() => void runBulk(action, filtered)}>
      {running === action.label ? "Выполнение…" : action.label}
    </button>
  ));
  // `frame`: the line under the list — how many a search or chip left (the whole count is on the tab and in the block
  // headings, 25.10), the screen's own note, the order of the rows, what a row click does.
  const frameFoot: ReactNode[] = [
    ...(countText && filtered.length === rows.length ? [] : shown.length < filtered.length
      ? [`Показано ${shown.length} из ${filtered.length}${filtered.length !== rows.length ? ` (всего ${rows.length})` : ""}`]
      : filtered.length !== rows.length ? [`Найдено ${filtered.length} из ${rows.length}`] : []),
    ...(footNote ? [footNote] : []),
    ...(sortHint ? [`порядок: ${sortHint}`] : []),
    ...(onRowClick ? ["щелчок по строке открывает запись"] : []),
  ];
  // Rows there are, but none is left on the screen: the words name what hid them, and one press takes it off. The chip is
  // named only when the search and the filters alone would leave rows. A list that has only a part of the server's rows
  // (`countText`) or searches the server by its button (`onSearch`) says so. The list as it opens (its default chip, no
  // search, no filter) keeps the screen's own words: «Отклонений нет: задания идут по базовому плану» is the answer there.
  const asked = Boolean(query.trim()) && !(searchedQuery !== undefined && query.trim() === searchedQuery.trim());
  const asOpened = !query.trim() && activeFilters.length === 0 && preset === defaultPreset;
  const nothingLeft = !loading && rows.length > 0 && filtered.length === 0 && !asOpened;
  const nothingText = searched.length > 0 ? `В отборе «${activePreset?.label}» ничего нет`
    : `${onSearch || countText ? "Среди показанных ничего не найдено" : "Ничего не найдено"} — ${onSearch && asked && !emptyHint ? `нажмите «${searchButton}» или измените поиск`
      : activeFilters.length === 0 ? "измените поиск" : asked ? "измените поиск или фильтры" : "измените фильтры"}`;
  function showAgain() {
    setPreset("");
    if (searched.length === 0) { setQuery(""); setFilters({}); }
    setLimit(pageSize);
    // the button goes away with the message: the keyboard stays in the search (on a tablet that would open its keyboard)
    if (window.matchMedia?.("(pointer: fine)").matches) searchInput.current?.focus();
  }
  const emptyState: ReactNode = loading ? "Загрузка…" : nothingLeft ? <div className="dt-nothing">
    <span>{nothingText}</span> <button type="button" className="secondary small" onClick={showAgain}>{searched.length > 0 ? "Показать все" : "Сбросить"}</button>
    {emptyHint && <small className="dt-nothing-hint">{emptyHint}</small>}
  </div> : emptyText;
  // Часть найденного под чипом не видна: иначе «не нашлось» читается как «этого нет».
  const hiddenWords = presetHides && query.trim() && activePreset && filtered.length > 0 && filtered.length < searched.length
    ? presetHides(searched.length - filtered.length, activePreset.label) : "";
  const columnsButton = <button type="button" className="secondary small" aria-expanded={choosingColumns} onClick={() => setChoosingColumns((current) => !current)}>Колонки</button>;
  // `frame`: one «Excel ▾» — the list as it is shown, then what the screen adds (a file for editing, its upload, a journal).
  const exportMenu = exportName ? <RowActionMenu label={`Excel: ${label}`} caption="Excel ▾" buttonClass="secondary small dt-excel-menu"
    items={[{ label: exportAll ? "Выгрузить в Excel — все строки и колонки" : "Выгрузить в Excel — как на экране", run: download },
      ...frameMenu.exportItems.map((item) => ({ label: item.label, run: item.onSelect, disabled: item.disabled }))]} /> : null;

  return (
    <section ref={rootRef} className={[phoneCards ? "data-table dt-cards" : "data-table", blocks ? "dt-blocks" : ""].filter(Boolean).join(" ")} aria-label={label}
      onMouseOver={blocks ? cutTitle : undefined}>
      {frame ? <div className="filters table-toolbar dt-frame-bar">
        {searchForm}
        {filtersButton}
        {presetChips}
        <div className="toolbar-end">
          {toolbar}
          {bulkButtons}
          {columnsButton}
          {exportMenu}
          {primary}
        </div>
      </div> : (!compact || blocks) && <div className="filters table-toolbar">
        {searchForm}
        {filtersButton}
        <div className="toolbar-end">
          {toolbar}
          {bulkButtons}
          {foldAllButton}
          {blocks && hasEditing && <span className="dt-help" tabIndex={0} role="note" aria-label={`Правка в таблице: ${EDIT_HINT}`} data-hint={EDIT_HINT}>?</span>}
          {columnsButton}
          {exportName && <button type="button" className="secondary small" onClick={download}
            title={exportAll ? "В файле — все строки и колонки, без отбора" : undefined}>Excel</button>}
        </div>
      </div>}
      {activeFilters.length > 0 && (
        <div className="filter-tags" aria-label="Выбранные фильтры">
          {activeFilters.map((column) => (
            <button type="button" key={column.key} className="filter-tag" aria-label={`Снять фильтр: ${column.title}`} onClick={() => setFilters((current) => ({ ...current, [column.key]: "" }))}>
              {column.title}: <b>{filters[column.key] || "—"}</b> <span aria-hidden="true">✕</span>
            </button>
          ))}
          {activeFilters.length > 1 && <button type="button" className="link-button" onClick={() => setFilters({})}>Сбросить все</button>}
        </div>
      )}
      <div className="filter-panel" hidden={!filtersOpen}>
        {filterColumns.map((column) => (
          <select key={column.key} aria-label={`Фильтр: ${column.title}`} value={filters[column.key] ?? ""} onChange={(event) => setFilters((current) => ({ ...current, [column.key]: event.target.value }))}>
            <option value="">{column.title}: все</option>
            {(filterOptions.get(column.key) ?? []).map((value) => <option key={value} value={value}>{value || "—"}</option>)}
          </select>
        ))}
      </div>
      {choosingColumns && (
        <fieldset className="column-chooser">
          <legend>Показывать колонки</legend>
          <div className="column-chooser-head">
            <span>Показано <b>{visible.length}</b> из {columns.length}. Порядок — перетаскиванием строки; ширину можно менять и в заголовке.</span>
            <span className="column-actions">
              {sharing && <span className={sharing.tone === "ok" ? "tone-ok" : "tone-danger"} role="status">{sharing.text}</span>}
              {frame && columnTools}
              {frame && foldAllButton}
              <button type="button" className="secondary small" disabled={hidden.length === 0} onClick={() => setHidden([])}>Показать все</button>
              <button type="button" className="secondary small" onClick={onlyNeeded}>Только нужные</button>
              {sharedKey && columnViews?.canEdit && <button type="button" className="primary small" onClick={() => void publishView()}>Сохранить для всех</button>}
              <button type="button" className="secondary small" disabled={!customized && hidden.join() === defaultHidden().join()} onClick={resetView}>Сбросить вид</button>
            </span>
          </div>
          <div className="column-scroll"><ol className="column-list">
            {ordered.map((column, index) => {
              const width = widths[column.key];
              return (
                <li key={column.key} className={`column-item${listDrag === column.key ? " dragging" : ""}`}
                  onDragOver={(event) => { if (listDrag) event.preventDefault(); }}
                  onDrop={(event) => { event.preventDefault(); if (listDrag && listDrag !== column.key) moveColumn(listDrag, column.key); setListDrag(null); }}>
                  <span className="column-name">
                    <span className="column-grip" draggable aria-hidden="true" title="Перетащите, чтобы переставить"
                      onDragStart={(event) => { setListDrag(column.key); event.dataTransfer.effectAllowed = "move"; event.dataTransfer.setData("text/plain", column.key); }}
                      onDragEnd={() => setListDrag(null)}>⠿</span>
                    <label className="check-inline">
                      <input type="checkbox" checked={column.key === lockedKey || !hidden.includes(column.key)} disabled={column.key === lockedKey} title={column.key === lockedKey ? "Опознаватель записи — всегда в таблице" : undefined} onChange={(event) => setHidden((current) => event.target.checked ? current.filter((key) => key !== column.key) : [...current, column.key])} />
                      {column.title}
                    </label>
                    {column.remove && <button type="button" className="link-button danger-link column-remove" aria-label={`Удалить столбец: ${column.title}`} title="Удалить свой столбец" onClick={column.remove}>Удалить</button>}
                  </span>
                  <input
                    className="column-caption" aria-label={`Своя подпись: ${column.title}`} placeholder="своя подпись…" maxLength={60} autoComplete="off"
                    value={titles[column.key] ?? ""}
                    onChange={(event) => { const value = event.target.value; setTitles((current) => { const next = { ...current, [column.key]: value }; if (!value.trim()) delete next[column.key]; return next; }); }}
                  />
                  <span className="column-tools">
                    <button type="button" className="secondary small" aria-label={`Выше: ${column.title}`} title="Выше" disabled={index === 0} onClick={() => shiftColumn(column.key, -1)}>↑</button>
                    <button type="button" className="secondary small" aria-label={`Ниже: ${column.title}`} title="Ниже" disabled={index === ordered.length - 1} onClick={() => shiftColumn(column.key, 1)}>↓</button>
                    <button type="button" className="secondary small" aria-label={`Уже: ${column.title}`} title="Уже" onClick={() => setWidth(column.key, widthNow(column.key) - WIDTH_STEP)}>−</button>
                    <button type="button" className="link-button column-width" aria-label={`Ширина ${column.title}: ${width ? `${width} пикселей, вернуть по содержимому` : "по содержимому"}`} title={width ? "Вернуть ширину по содержимому" : undefined} disabled={!width} onClick={() => setWidth(column.key, null)}>{width ? `${width}\u00a0px` : "авто"}</button>
                    <button type="button" className="secondary small" aria-label={`Шире: ${column.title}`} title="Шире" onClick={() => setWidth(column.key, widthNow(column.key) + WIDTH_STEP)}>+</button>
                  </span>
                </li>
              );
            })}
          </ol></div>
        </fieldset>
      )}
      {!frame && presetChips}
      {hiddenWords && <p className="muted dt-preset-hides" role="status">{hiddenWords} — <button type="button" className="link-button" onClick={() => setPreset("")}>показать</button></p>}
      {selectable && selectedRows.length > 0 && (
        <div className="bulk-bar" role="toolbar" aria-label="Действия с выбранными">
          <span>Выбрано: {selectedRows.length}</span>
          {bulkActions.filter((action) => !action.hidden?.(selectedRows)).map((action) => (
            <button type="button" key={action.label} className="primary small" disabled={Boolean(running) || action.disabled?.(selectedRows)} title={action.hint?.(selectedRows)} onClick={() => void runBulk(action)}>
              {running === action.label ? "Выполняем…" : action.text?.(selectedRows) ?? action.label}
            </button>
          ))}
          <button type="button" className="secondary small" onClick={() => setSelected(new Set())}>Снять выбор</button>
        </div>
      )}
      {blocks ? <>
        {groups.map(([name, groupRows], index) => {
          const startAt = rowsBefore;
          rowsBefore += groupRows.length;
          const title = (groupLabel ? groupLabel(name, groupRows, filtered) : name) || "—";
          const folded = isFolded(name);
          const picked = selectable ? groupRows.filter((row) => selected.has(rowKey(row))).length : 0;
          const caption = <>{title} <span className="page-count">{blockTotals.get(name) ?? groupRows.length}</span>{picked > 0 && <span className="group-picked">выбрано {picked}</span>}</>;
          // A section over its blocks (ТУТ over the kinds of tube): its heading before its first block, with all their rows.
          const section = blockSection?.(name);
          const sectionFolded = isSectionFolded(section);
          const hidden = folded || sectionFolded;
          const opens = section !== undefined && (index === 0 || blockSection?.(groups[index - 1][0]) !== section);
          const sectionTotal = opens ? [...blockTotals].filter(([other]) => blockSection?.(other) === section).reduce((sum, [, total]) => sum + total, 0) : 0;
          const Heading = section !== undefined ? "h3" : "h2";
          const heads = columnsOf(name);
          const wide = levelled?.wide.get(heads.map((column) => column.key).join(",")) ?? null;
          // The pieces of the block in the window; the row being edited, opened or active is always in the page.
          // a block no taller than the screen is one piece: all its rows or none, never a part of them
          const pieces = chunksOf(groupRows, groupRows.length * ROW_HEIGHT <= screenHeight ? Math.max(groupRows.length, 1) : CHUNK_ROWS);
          const keyOf = (at: number) => `${name}\u0001${at}`;
          const sigOf = (part: T[]) => `${rowKey(part[0])}\u0001${part.length}`;
          const heightOf = (part: T[]) => heights.current.get(sigOf(part)) ?? part.length * ROW_HEIGHT;
          const live = pieces.map((part, at) => !windowed
            || (near ? near.has(keyOf(at)) : startAt + at * CHUNK_ROWS < FIRST_ROWS)
            || part.some((row) => pinned.has(rowKey(row))));
          // A near block with no piece reached (it crosses the margin by its header alone) shows its first piece — a small
          // block (one piece) all its rows: the box on the screen is never an empty one; the other pieces of a long block
          // then come and go by their own observation (a whole long block at once would stall the scroll).
          if (windowed && near?.has(blockKey(name)) && !live.some(Boolean)) live[0] = true;
          if (windowed && !hidden && !live.some(Boolean)) {
            const tops: number[] = [];
            pieces.reduce((top, part) => { tops.push(top); return top + heightOf(part); }, 0);
            gaps.current.set(name, { keys: pieces.map((_, at) => keyOf(at)), tops, heights: pieces.map(heightOf) });
          }
          const asGap = windowed && !hidden && !live.some(Boolean);
          const label = typeof title === "string" ? title : name;
          return <Fragment key={`block:${name}`}>
            {opens && <h2 className="dt-block-title dt-section-title"><button type="button" className="dt-block-fold" aria-expanded={!sectionFolded}
              aria-controls={groups.filter(([other]) => blockSection?.(other) === section).flatMap(([other]) => [blockHeadingId(other), blockBodyId(other)]).join(" ")}
              onClick={() => changeBlockFolds((current) => {
                const sections = new Set(current.sections);
                if (!sections.delete(section)) sections.add(section);
                return { ...current, sections };
              })}><span aria-hidden="true">{sectionFolded ? "▸" : "▾"}</span> {section} <span className="page-count">{sectionTotal}</span></button></h2>}
            <Heading id={blockHeadingId(name)} hidden={sectionFolded} className={section !== undefined ? "dt-block-title dt-sub-title" : "dt-block-title"}>
              <button type="button" className="dt-block-fold" aria-expanded={!folded} aria-controls={blockBodyId(name)} onClick={() => toggleCollapsed(name)}><span aria-hidden="true">{folded ? "▸" : "▾"}</span> {caption}</button>
            </Heading>
            <div id={blockBodyId(name)} hidden={hidden} className={asGap ? "dt-window-gap" : wide ? "table-wrap dt-scroll-x" : "table-wrap"} onWheel={wide ? sideWheel : undefined}
              onPointerDown={wide ? swipeStart : undefined} onPointerMove={wide ? swipeMove : undefined} onPointerUp={wide ? swipeEnd : undefined} onPointerCancel={wide ? swipeEnd : undefined}
              aria-hidden={asGap ? true : undefined} style={asGap ? { height: headHeight.current + pieces.reduce((sum, part) => sum + heightOf(part), 0) } : undefined}
              data-window={windowed && !hidden ? name : undefined}>
              {!hidden && !asGap && <>
              {/* A wide block moves sideways by its bar on top of its header: it sticks with the header and never covers
                  a row (owner 26.10.2026; it used to be pinned to the screen bottom, over the last row). */}
              {wide && <div className="dt-hscroll" aria-hidden="true" onScroll={sideScroll} ref={placeBar} style={{ "--dt-wide": wide } as CSSProperties}>
                <div style={{ width: wide }} />
              </div>}
              <table ref={index === 0 ? tableRef : undefined} className={levelled ? `${tableClass} dt-fixed` : tableClass} aria-label={label}
                style={levelled && wide ? { "--dt-table-width": `${wide}px` } as CSSProperties : undefined}>
                {levelled && colsOf(heads)}
                {headOf({ title: label, rows: groupRows }, heads)}
                {pieces.map((part, at) => live[at]
                  ? <tbody key={keyOf(at)} data-chunk={windowed ? keyOf(at) : undefined} data-sig={windowed ? sigOf(part) : undefined}>
                    <ChunkRows rows={part} render={renderRow} token={rowToken} />
                  </tbody>
                  : <tbody key={keyOf(at)} className="dt-gap" data-chunk={keyOf(at)} aria-hidden="true">
                    <tr><td colSpan={span - visible.length + heads.length} style={{ height: heightOf(part) }} /></tr>
                  </tbody>)}
              </table>
              </>}
            </div>
          </Fragment>;
        })}
        {!shown.length && <div className="table-wrap">
          <table ref={tableRef} className={tableClass}>
            {headOf(null)}
            <tbody><tr><td colSpan={span} className="empty">{emptyState}</td></tr></tbody>
          </table>
        </div>}
        {filtered.length > shown.length && <LoadMore token={shown.length} onMore={() => setLimit((current) => current + pageSize)} />}
      </> : cards ? <>
        {shown.length ? groupCards && grouping ? groups.map(([name, groupRows]) => <div className="dt-card-group" key={name}>
          <div className="dt-card-group-title">{groupLabel ? groupLabel(name, groupRows, filtered) : name} <span className="page-count">{groupRows.length}</span></div>
          <div className="dt-card-grid">{groupRows.map((row) => <Fragment key={rowKey(row)}>{cards(row)}</Fragment>)}</div>
        </div>) : <div className="dt-card-grid">{shown.map((row) => <Fragment key={rowKey(row)}>{cards(row)}</Fragment>)}</div>
          : <div className="empty">{emptyState}</div>}
        {filtered.length > shown.length && <LoadMore token={shown.length} onMore={() => setLimit((current) => current + pageSize)} />}
      </> : <div className="table-wrap">
        <table ref={tableRef} className={tableClass}>
          {headOf(null)}
          <tbody>
            {groups.map(([name, groupRows], index) => {
              const parent = groupParent?.(groupRows[0]);
              const startsParent = parent !== undefined && (index === 0 || groupParent?.(groups[index - 1][1][0]) !== parent);
              const block = grouping && groupBlock ? groupBlock(name, groupRows, filtered, { folded: isFolded(name), toggle: () => toggleCollapsed(name),
                selected: selectable ? groupRows.filter((row) => selected.has(rowKey(row))) : [] }) : undefined;
              const cells = grouping && groupCells && !groupBlock ? groupCells(name, groupRows, filtered, visible) : undefined;
              const checkbox = selectable ? (() => {
                const picked = groupRows.filter((row) => selected.has(rowKey(row))).length;
                const groupLabelText = groupSelectLabel?.(name, groupRows) ?? "Выбрать группу";
                return <input type="checkbox" aria-label={groupLabelText} title={groupLabelText}
                  checked={picked === groupRows.length}
                  ref={(input) => { if (input) input.indeterminate = picked > 0 && picked < groupRows.length; }}
                  onChange={(event) => toggleGroup(groupRows, event.currentTarget.checked)} />;
              })() : null;
              return <Fragment key={`group:${JSON.stringify([parent, name])}`}>
                {startsParent && <tr className="group-row dt-parent-row">
                  <td colSpan={span}>{groupParentLabel ? groupParentLabel(parent, parentRows.get(parent)!, filtered) : parent}</td>
                </tr>}
                {grouping && cells !== null && !(groupBlock && !block) && (block ? <tr className="group-row dt-group-block">
                  {selectable && <td>{checkbox}</td>}
                  <td colSpan={span - (selectable ? 1 : 0)}>{block.head}</td>
                </tr> : cells !== undefined ? <tr className="group-row dt-group-cells">
                  {selectable && <td>{checkbox}</td>}
                  {visible.map((column, at) => {
                    const width = widths[column.key];
                    return <td key={column.key} data-col={column.key} data-label={column.title}
                      className={[columnClass(width ? { ...column, width } : column, at, sized), width ? "dt-w" : ""].filter(Boolean).join(" ") || undefined}
                      style={width ? { "--dt-w": `${width}px` } as CSSProperties : undefined}>{cells[column.key]}</td>;
                  })}
                  {filler && <td className="dt-fill" aria-hidden="true" />}
                </tr> : <tr className="group-row">
                    <td colSpan={span}>
                      {checkbox}
                      {(() => {
                        const picked = selectable ? groupRows.filter((row) => selected.has(rowKey(row))).length : 0;
                        const title = <><strong>{(groupLabel ? groupLabel(name, groupRows, filtered) : name) || "—"}</strong> · {groupRows.length}{groupNote?.(name, groupRows)}{picked > 0 && <span className="group-picked"> · выбрано {picked}</span>}</>;
                        return collapsibleGroups
                          ? <button type="button" className="dt-group-fold" aria-expanded={!isFolded(name)} onClick={() => toggleCollapsed(name)}><span aria-hidden="true">{isFolded(name) ? "▸" : "▾"}</span> {title}</button>
                          : title;
                      })()}
                    </td>
                  </tr>)}
                {!isFolded(name) && groupRows.map(renderRow)}
                {block?.foot && !isFolded(name) && <tr className="group-row dt-group-foot"><td colSpan={span}>{block.foot}</td></tr>}
              </Fragment>;
            })}
            {!shown.length && <tr><td colSpan={span} className="empty">{emptyState}</td></tr>}
          </tbody>
        </table>
        {filtered.length > shown.length && <LoadMore token={shown.length} onMore={() => setLimit((current) => current + pageSize)} />}
      </div>}
      {/* Blocks: the counts are in the block headings and the keys under the toolbar's «?» — only an edit's result shows here. */}
      {/* `frame`: the count only when a search, filter or chip narrowed the list (the whole list's count is on its tab and in
          the block headings — 25.10), then the order of the rows and what a row click does. */}
      {frame && !(loading && !rows.length) && <div className="table-footer dt-frame-foot">
        <span>{frameFoot.map((part, index) => <Fragment key={index}>{index ? " · " : ""}{part}</Fragment>)}</span>
        {countText && filtered.length === rows.length ? <span>{countText(shown.length)}</span> : null}
        {note ? <span className={`dt-edit-note tone-${note.tone}`} role="status">{note.text}</span>
          : hasEditing ? <span className="dt-edit-hint">Правка в ячейке: {EDIT_HINT}</span> : null}
      </div>}
      {!frame && !compact && (!blocks || note) && (
        <div className="table-footer">
          {!blocks && !(loading && !rows.length) && <span>{countText && filtered.length === rows.length ? countText(shown.length)
            : <>Показано {shown.length} из {filtered.length}{filtered.length !== rows.length ? ` (всего ${rows.length})` : ""}</>}</span>}
          {note && <span className={`dt-edit-note tone-${note.tone}`} role="status">{note.text}</span>}
          {!note && !blocks && hasEditing && !(loading && !rows.length) && <span className="dt-edit-hint">{EDIT_HINT}</span>}
        </div>
      )}
    </section>
  );
}
