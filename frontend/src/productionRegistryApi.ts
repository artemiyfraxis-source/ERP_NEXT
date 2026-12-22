import { api } from "./api";
import { formatNumber } from "./format";

/* «Производство» → «Реестр изделий» (`workflows/production_registry_api.py`, владелец 02.12.2026; v2 — группы «заказ →
   КБ», колонки по типу сборки, карточка КБ, без отменённых заданий). Только чтение. */

// «Сдано на ГП» и «Отгружено» не хранятся: сервер выводит их из штук склада ГП (`derived`).
export const REGISTRY_STATUSES = ["В работе", "Принято ОТК", "Сдано на ГП", "Отгружено", "Брак", "На доработке"] as const;
export const CANCELLED_STATUS = "Задание отменено";
export type RegistryStatus = typeof REGISTRY_STATUSES[number] | typeof CANCELLED_STATUS;

/** Виды проверок чек-листа ОТК из ЭТК (`qc_checklist.build_checklist`), по порядку. */
export type CheckKind = "visual" | "dimensions" | "marking" | "vswr" | "continuity" | "insulation" | "passport";
export const CHECK_NAMES: Record<CheckKind, string> = {
  visual: "Осмотр", dimensions: "Размеры", marking: "Маркировка", vswr: "КСВН", continuity: "Прозвонка",
  insulation: "Изоляция", passport: "Паспорт",
};

export interface RegistryCheckResult { result: "ok" | "fail" | null; value: string; checked_by: string; checked_at: string | null }

export interface RegistryItem {
  serial_id: string;
  factory_number: string | null;
  position: number;
  project: string;
  item: string;
  name: string;
  task_id: string;
  task_number: string;
  task_cancelled: boolean;
  /** Номер присвоен в ERP задним числом (после отгрузки), на изделии не нанесён: без задания, проверок и паспорта. */
  archive: boolean;
  etk_revision: number | null;
  status: RegistryStatus;
  /** Статус из базы; `status` — выведенный из склада ГП (`derived`). */
  stored_status: RegistryStatus;
  derived: boolean;
  /** Сдано на ГП или отгружено без решения ОТК. */
  no_qc: boolean;
  /** Чем изделие принято: попыткой ОТК («Годен») или приёмкой коробкой; null — решения ОТК нет. */
  accepted_by?: "review" | "box" | null;
  /** Паспорт по одному правилу с окном изделия: «ready» — принято ОТК, документа ещё нет; «issued» — документ выпущен. */
  passport_state?: "ready" | "issued" | "waiting" | null;
  /** Почему паспорт «waiting»: замер КСВН, которого требует ЭТК, не сделан или не годен, либо «ЭТК не прочитана — замер не проверен». */
  vswr_gap?: string;
  /** Код причины «waiting»: «ETK_UNREAD» — ЭТК задания не прочитана (паспорта нет ни у одного изделия задания), «VSWR» — нет годного замера КСВН. */
  passport_reason?: "ETK_UNREAD" | "VSWR" | "";
  /** Принято попыткой ОТК, но ждёт замера КСВН (статус остаётся «В работе»). */
  awaiting_vswr?: boolean;
  /** Дата изделия: решение ОТК, без него — последний замер, без него — запуск задания (ISO-день). */
  date: string;
  /** Результаты строк последней попытки ОТК по видам проверок. */
  checks: Partial<Record<CheckKind, RegistryCheckResult>>;
  vswr: {
    max_vswr: number | null; max_vswr_mhz: number | null; norm: number | null;
    /** `none` — замер не в счёт: «нужен новый замер после доработки» (`verdict_name`). */
    verdict: "pass" | "fail" | "border" | "held" | "none"; verdict_name: string;
    loss_db: number | null; loss_norm_db: number | null; loss_verdict: string; loss_verdict_name: string;
    measured_at: string;
  } | null;
  qc: { state: string; state_name: string; decided_at: string | null; inspector: string; defect_number: string | null } | null;
  passport: { version: number; issued_at: string; issued_local?: string; pdf_url: string; public_url: string } | null;
  box: { number: string | null; code: string | null } | null;
  goods: { grn: string; state: string; accepted: number | null; sent: number | null; location: string } | null;
}

export interface RegistryGoods {
  grn: string;
  ordered: number;
  accepted: number;
  packed: number;
  sent: number;
  state: string;
  /** День последней отгрузки (ISO) или null. */
  shipped_at: string | null;
}

export interface RegistryGroup {
  key: string;
  project: string;
  item: string;
  name: string;
  tasks: { id: string; number: string; quantity: number; cancelled: boolean }[];
  /** Штук по заданиям КБ (без отменённых). */
  quantity: number;
  /** Изделий (заводских номеров) в группе по отбору; у КБ без номеров 0 — штуки в `counts`. */
  items: number;
  counts: Record<RegistryStatus, number>;
  numbered: number;
  /** Изделий с замером КСВН или записанной проверкой ОТК. */
  measured: number;
  /** Принято решением ОТК (попытка «Годен» или приёмка коробкой); то же, что `accepted_qc`. */
  passed: number;
  accepted_qc?: number;
  /** Изделий, принятых попыткой ОТК, но ждущих замера КСВН. */
  awaiting_vswr?: number;
  /** Карточка КБ: изделий заданий, чью ЭТК не прочитать (в любом статусе) — новых паспортов нет. */
  etk_unread?: number;
  /** Почему ЭТК не прочитана — вид причины для администратора («документ не разбирается», «в документе нет операций», «карта запуска не найдена»). */
  etk_unread_kinds?: string[];
  /** Сдано на ГП или отгружено без решения ОТК (штук); то же, что `no_qc`. */
  handed_without_qc?: number;
  /** Заказано минус всё учтённое по статусам; null — под отбором (статус, период, слова) не считается. */
  unaccounted?: number | null;
  /** «Склад принял N, годных M»: приёмка коробкой записала брак, склад принял коробку целиком. */
  warehouse_conflict?: { accepted: number; good: number } | null;
  passports: number;
  /** Чем изделия КБ уже проверяли (виды проверок попыток ОТК и замер КСВН). */
  controls: CheckKind[];
  date_from: string;
  date_to: string;
  last: string;
  cancelled: boolean;
  /** КБ принята/отгружена складом без заводских номеров: штуки склада вместо изделий. */
  no_serials: boolean;
  /** Штук склада ГП сверх изделий КБ (приняты сверх тиража заданий или сделаны до номеров) — в счётчиках, без номеров. */
  unnumbered: number;
  /** Изделий КБ с номерами, присвоенными в ERP после отгрузки (архивные; входят в `numbered`). */
  archive: number;
  /** Отгружено без решения ОТК (штук). */
  no_qc: number;
  /** Строка склада ГП этой КБ (штуки КБ); null — склад её не вёл. */
  goods: RegistryGoods | null;
}

export interface KbPlanCheck {
  kind: CheckKind; title: string; criterion: string; source: string; tools: string; required: boolean;
  /** Пункты критерия из ЭТК по отдельности (`criterion` — они же через «; »; пункт сам может содержать «; »). */
  points?: string[];
}

export interface KbPlan {
  task_number: string;
  etk: { item_index: string; product_name: string; revision: number | null; current_revision: number | null };
  checks: KbPlanCheck[];
  vswr: {
    mode: "all" | "sample" | "none"; every: number | null; norm: number | null; band_mhz: number[] | null;
    norm_status: string; norm_reason: string; basis: string | null; source: string | null;
    loss_norm_db: number | null; loss_reason: string;
  } | null;
  instruments: { name: string; number: string; purpose: string }[];
  missing_instruments: { tool: string; purpose: string }[];
}

export interface KbCard extends RegistryGroup {
  /** Изделий КБ по отбору списка (поиск, статус, период) — всего строк; `rows` — одна страница из них; `items` — вся КБ. */
  shown: number;
  offset: number;
  limit: number;
  plan: KbPlan | null;
  /** План ОТК не собрался (ЭТК, справочник): причина; колонки тогда — по записанным проверкам. */
  plan_error: string;
  /** Проверки плана КБ — колонки изделий (без ЭТК — записанные в попытках ОТК). */
  columns: CheckKind[];
  rows: RegistryItem[];
}

export interface RegistryFilters {
  q: string;
  project: string;
  status: "" | RegistryStatus;
  date_from: string;
  date_to: string;
  /** Показать и изделия отменённых заданий (по умолчанию — нет). */
  cancelled: boolean;
}

export interface RegistryPage {
  groups: RegistryGroup[];
  total: number;
  /** Заказано, но нигде не учтено, по всем группам без отбора. */
  unaccounted?: number;
  items: number;
  offset: number;
  limit: number;
  counts: Record<RegistryStatus, number>;
  projects: string[];
  /** Поиск нашёл точный заводской номер: в списке только его КБ, счётчики — по этому изделию. */
  exact?: boolean;
}

export const REGISTRY_PAGE = 100;
/** Строк карточки КБ за один запрос (сервер: 1–500). */
export const KB_PAGE = 200;

/** Счётчики реестра и карточки КБ (заголовок, вкладки, «Показано …»): разряды неразрывным пробелом. Узкий пробел
 *  `format.ts` в мелких счётчиках почти не виден («380074»); общий формат приложения здесь не меняется. */
export const counter = (value: number) => formatNumber(value).replace(/\u202f/g, "\u00a0");

/** Excel «По изделиям» и карточки КБ — вся выборка страницами сервера по 500; больше 20 000 строк не выгружается (сузьте отбор). */
export const EXPORT_PAGE = 500;
export const EXPORT_CAP = 20_000;

/** Строки новой страницы — к загруженным без повторов по изделию (данные могли сдвинуться между страницами). */
export function mergeRows(current: RegistryItem[], more: RegistryItem[]): RegistryItem[] {
  const seen = new Set(current.map((row) => row.serial_id));
  return [...current, ...more.filter((row) => !seen.has(row.serial_id) && seen.add(row.serial_id))];
}

/** UTF-16LE с BOM — как Excel списков (`DataTable`): кириллица открывается без мастера импорта. */
export function utf16(text: string) {
  const bytes = new Uint8Array(2 + text.length * 2);
  bytes[0] = 0xff;
  bytes[1] = 0xfe;
  for (let index = 0; index < text.length; index++) {
    const code = text.charCodeAt(index);
    bytes[2 + index * 2] = code & 0xff;
    bytes[3 + index * 2] = code >> 8;
  }
  return bytes;
}

/** Отбор изделий карточки КБ: свой поиск и статус карточки (сервер ищет по всем изделиям КБ, не по загруженной странице);
 *  период и «Отменённые задания» — снимок отбора списка в момент открытия карточки (список под ней их уже не меняет). */
export interface KbQuery {
  q: string; status: "" | RegistryStatus;
  date_from?: string; date_to?: string; cancelled?: boolean;
}

export function registryQuery(filters: RegistryFilters, offset = 0, limit = REGISTRY_PAGE): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(filters)) {
    if (value === true) params.set(key, "true");
    else if (value) params.set(key, String(value));
  }
  if (offset) params.set("offset", String(offset));
  params.set("limit", String(limit));
  return params.toString();
}

export const registryApi = {
  page: (filters: RegistryFilters, offset = 0) => api<RegistryPage>(`/api/production/registry?${registryQuery(filters, offset)}`),
  /** Карточка КБ; изделия — по отбору (период и «Отменённые задания» — списка, поиск и статус — свои у карточки; проект
   *  не нужен: КБ уже названа). */
  kb: (project: string, item: string, filters: RegistryFilters, offset = 0, limit = KB_PAGE) => {
    const params = new URLSearchParams({ project, item, limit: String(limit) });
    if (offset) params.set("offset", String(offset));
    if (filters.cancelled) params.set("cancelled", "true");
    for (const key of ["q", "status", "date_from", "date_to"] as const) if (filters[key]) params.set(key, filters[key]);
    return api<KbCard>(`/api/production/registry/kb?${params.toString()}`);
  },
};
