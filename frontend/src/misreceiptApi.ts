import { api } from "./api";

/* «Перевести в ГП» у партии склада (POST /api/stock/to-finished): партии одного артикула, принятые материалом по
   ошибке, списываются и принимаются в КБ готовой продукции одним актом. */

/** Партия того же артикула: `hold` — почему её нельзя перевести (резерв, ОТК, давальческая), "" — можно. */
export interface MisreceiptLot {
  id: string; version: number; grn: string; package: string; warehouse: string; storage_location: string;
  article: string; maker_article?: string; name: string; series: string; unit: string; balance: string; reserved: string;
  available: string; hold: string;
}

/** КБ проекта, которая ещё ждёт штук: `waiting` = заказано − принято. */
export interface MisreceiptGood {
  id: string; version: number; project: string; item_index: string; name: string; article?: string; unit: string;
  ordered: string; accepted: string; waiting: string;
}

/** Прежний перевод этой партии: акт, КБ, штук всего и с этой партии; `undone_at` — отменён. */
export interface MisreceiptConversion {
  id: string; version: number; act_grn: string; project: string; item_index: string; unit: string; quantity: string;
  lot_quantity: string; lots: number; created_at: string; actor: string; reason: string; undone_at: string | null;
  undo_reason: string | null;
}

/** `can_convert` / `can_undo` — что этому сотруднику можно в окне (отмена — руководитель, как «Откатить приёмку»). */
export interface MisreceiptWindow {
  lot: MisreceiptLot; siblings: MisreceiptLot[]; conversions: MisreceiptConversion[]; projects: string[];
  goods: MisreceiptGood[]; project?: string; project_found?: boolean | null; can_convert?: boolean; can_undo?: boolean;
}

export interface MisreceiptResult {
  id: string; version: number; act_id: string; grn: string; quantity: string; project: string; item_index: string;
  replayed: boolean;
  /** Повтор того же ключа после отмены: перевод уже отменён. */
  undone?: boolean;
}

export const misreceiptApi = {
  window: (lotId: string, project = "") =>
    api<MisreceiptWindow>(`/api/stock/to-finished/lots/${encodeURIComponent(lotId)}${project ? `?project=${encodeURIComponent(project)}` : ""}`),
  convert: (body: { good_id: string; good_version: number; lots: { lot_id: string; version: number; quantity: string }[]; note: string },
    idempotencyKey: string) =>
    api<MisreceiptResult>("/api/stock/to-finished", {
      method: "POST", headers: { "Idempotency-Key": idempotencyKey }, body: JSON.stringify(body),
    }),
  undo: (id: string, version: number, reason: string) =>
    api<MisreceiptResult>(`/api/stock/to-finished/${encodeURIComponent(id)}/undo`, {
      method: "POST", body: JSON.stringify({ version, reason }),
    }),
};
