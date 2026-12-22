import { api, ApiError, type ItemCorrectionNote } from "./api";

/* «Исправить позицию: не то изделие» (0272, `workflows/goods_item_correction_api.py`): штуки одного акта приёмки переходят
   на другую КБ того же проекта вместе со складом, отправками и коробами. Всё — полный доступ; числа — строками, как у
   остальной отгрузки. */

export interface CorrectionGood {
  good_id: string; project: string; item_index: string; name: string; unit: string;
  ordered: string; accepted: string; packed: string; sent: string;
}

/** Где лежат штуки акта: склад — без `shipment_id`, отправка без раскладки — без `place`, короб — его номер.
 *  `quantity` — сколько там штук КБ, `of_act` — сколько в этой отправке штук именно этого акта. */
export interface CorrectionPlace {
  title: string; status: string; shipment_id: string | null; place: number | null; quantity: string; of_act: string;
}

export interface CorrectionWindowData {
  /** `available` — сколько штук акта можно исправить; меньше `quantity` — `available_note` говорит почему. */
  act: { grn: string; quantity: string; available?: string; received_at: string; actor: string; location: string };
  available_note?: string;
  source: CorrectionGood; targets: CorrectionGood[]; places: CorrectionPlace[];
  /** Почему исправить нельзя; "" — можно. */
  blocked: string;
  corrections?: ItemCorrectionNote[];
}

export interface PlaceShare { shipment_id: string | null; place: number | null; quantity: string }
/** Место проверки: `after` — что там окажется, со штуками, которые уже лежат. */
export type PlannedPlace = PlaceShare & { after?: BoxContent };
/** `shipment_id` — отправка, из которой открыли окно: без `places` сервер предлагает сначала её штуки. */
export interface CorrectionRequest { grn: string; to_good_id: string; quantity: string; places?: PlaceShare[]; shipment_id?: string }

type Counters = { accepted: string; packed: string; sent: string };
export type GoodChange = Pick<CorrectionGood, "good_id" | "project" | "item_index" | "name" | "unit" | "ordered"> & { before: Counters; after: Counters };
type LineFacts = { requested: string; picked: string; grns: string[] } | null;
type BoxContent = { item_index: string; quantity: string }[];
export interface ShipmentChange {
  id: string; title: string; status: string; places: number;
  lines: { item_index: string; before: LineFacts; after: LineFacts }[];
  boxes: { place: number; before: BoxContent; after: BoxContent }[];
}

/** Что изменится (проверка) или что записано. `token` — отпечаток увиденного: его сверяет запись. */
export interface CorrectionResult {
  id: string | null; version: number; applied: boolean; undo: boolean; replayed: boolean; undone: boolean; token: string;
  project: string; quantity: string; unit: string; reason: string; source: GoodChange; target: GoodChange;
  source_act: { grn: string; before: string; after: string };
  /** Номер нового ГРН выдаётся при записи: у проверки он `null`. */
  target_act: { grn: string | null; quantity: string };
  places: PlannedPlace[]; on_stock: string; shipments: ShipmentChange[];
  limits: { item_index: string; before: string; after: string }[]; warnings: string[];
  /** Расхождения учёта, которые были и до команды: она их не создала и не исправила. */
  standing: string[];
}

const root = "/api/shipping/item-corrections";
const post = <T>(path: string, body: unknown, init: { safe?: boolean; headers?: Record<string, string> } = {}) =>
  api<T>(`${root}${path}`, { method: "POST", body: JSON.stringify(body), ...init });

export const itemCorrectionApi = {
  window: (grn: string) => api<CorrectionWindowData>(`${root}?grn=${encodeURIComponent(grn)}`),
  /** Проверка: та же команда с откатом транзакции — ничего не записывает. */
  preview: (request: CorrectionRequest) => post<CorrectionResult>("/preview", request, { safe: true }),
  correct: (request: CorrectionRequest & { reason: string; token: string }, idempotencyKey: string) =>
    post<CorrectionResult>("", request, { headers: { "Idempotency-Key": idempotencyKey } }),
  previewUndo: (id: string, version: number) =>
    post<CorrectionResult>(`/${encodeURIComponent(id)}/undo/preview`, { version, reason: "проверка" }, { safe: true }),
  undo: (id: string, version: number, reason: string) =>
    post<CorrectionResult>(`/${encodeURIComponent(id)}/undo`, { version, reason }),
};

/** 409 `code: "stale"`: данные окна устарели — обновить и повторить; остальные отказы повтор не лечит. */
export const isStale = (failure: unknown): boolean => failure instanceof ApiError && failure.status === 409
  && (failure.body as { code?: unknown } | null | undefined)?.code === "stale";
