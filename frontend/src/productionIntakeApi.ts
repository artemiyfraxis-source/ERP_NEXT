import type { GrnPassport } from "./grn";
import { api, DELIVERY_FIELDS, type DeliveryValues, type ItemAddressee, type ItemCorrectionNote, type ProjectAddressee, type Shipment } from "./api";
import type { PrintResult } from "./LabelPrint";

/* «Приёмка с производства»: список всего, что в работе (GET /api/shipping/intake), приёмка кусками и данные отправки. */

export interface IntakeTask { number: string; status: string; site: string; quantity: number | string; delivered: string }

/** Акт приёмки КБ складом: свой ГРН, штуки с учётом откатов, дата, место и кто принял. */
/** Складская партия, из которой принят акт перевода ошибочного прихода в ГП: ГРН, партия поставщика, штук. */
export interface IntakeActSource { grn: string; series: string; quantity: string }
export interface IntakeAct extends GrnPassport {
  grn: string; quantity: string; received_at: string; location: string; actor?: string;
  /** Штук акта в отправках (набрано, упаковано, отгружено) и из них уже отгружено — по самому акту (0173). */
  taken?: string; shipped?: string;
  /** Есть только у акта перевода ошибочного прихода в ГП. */
  sources?: IntakeActSource[];
  /** «Исправить позицию» (0272): штуки акта переходили на другую КБ или пришли с неё. Есть только у таких актов. */
  corrections?: ItemCorrectionNote[];
}

/** Решения ОТК по изделиям КБ, штук. `excess` — на сколько принятое складом больше годных («0» — не доказано), `outside` —
 *  сколько принято вне заданий ERP, `cancelled` — изделия отменённых заданий. */
export interface OtkFacts { accepted: number; rework: number; rejected: number; undecided: number; cancelled: number; excess: string; outside: string }

export interface IntakeRow {
  project: string;
  customer: string;
  deadline: string | null;
  item_index: string;
  name: string;
  unit: string;
  stage: string;
  /** Этап проекта: Новый → В работе → Готово → ОТК → ОТК пройден → Принято складом → Упаковано → Отгружено. */
  project_stage: string;
  /** Есть разрешение упаковывать эту КБ (владелец 29.10): без него склад принятое не упаковывает. */
  pack_allowed?: boolean;
  /** Прежнее имя `pack_allowed` — старый сервер присылает его. */
  pack_decided?: boolean;
  pack_permission_quantity?: string;
  pack_permission_remaining?: string;
  pack_permission_version?: number;
  needed: string;
  launched: string;
  delivered: string;
  accepted: string;
  packed: string;
  sent: string;
  /** Можно принять сейчас. */
  remaining: string;
  good_id: string | null;
  good_version: number | null;
  grn: string | null;
  location: string;
  tasks: IntakeTask[];
  /** `null` — изделий КБ в ERP нет, ОТК ведут вне ERP; поля нет — ответ старого сервера. */
  otk?: OtkFacts | null;
  acts?: IntakeAct[];
}

/** Отправка с готовностью от сервера (владелец 29.10): трек вносится, когда есть УПД и ТК; «Отгрузить» — когда
 *  упакована и есть УПД, ТК и трек; без УПД — по разрешению одного из уполномоченных (ПИН на экране кладовщика). */
export type DispatchShipment = Shipment & {
  ready_for_track?: boolean;
  ready_to_ship?: boolean;
  no_upd_approved_by?: string | null;
  no_upd_approved_at?: string | null;
  /** Коды пробелов (сервер, 06.11): terms, receiver, phone, carrier, shipping_point, upd_type, no_upd_approval, upd_file,
   *  upd_number, track_number; слова — в `missing_data` / `missing_ship`. */
  missing_data_codes?: string[];
  missing_ship_codes?: string[];
  /** Предлагать «Без УПД…» (разрешение по ПИН): отправку держит УПД — его нет совсем или нет его № (владелец 20.11). */
  no_upd_offered?: boolean;
};

export interface NoUpdApprover { id: string; name: string }

/** Use every delivery field, including explicit blanks, just as shipment validation does. */
export function deliveryGroups(items: ItemAddressee[]): Array<{ delivery: DeliveryValues; items: string[] }> {
  const groups = new Map<string, { delivery: DeliveryValues; items: string[] }>();
  for (const item of items) {
    const key = JSON.stringify(DELIVERY_FIELDS.map((field) => item.effective[field]));
    const group = groups.get(key) ?? { delivery: item.effective, items: [] };
    if (!group.items.includes(item.item_index)) group.items.push(item.item_index);
    groups.set(key, group);
  }
  return [...groups.values()];
}

export type UpdType = "ЭДО" | "БУМАГА" | "БЕЗ УПД";

/** Данные отправки проекта: карточка получателя + плановая дата и комментарий. */
export type DispatchData = Omit<ProjectAddressee, "upd_type"> & { upd_type: UpdType | null; plan_date: string | null; note: string };

/** `location` строки заменяет общее место пакета; пусто — общее (или прежнее место КБ). `confirm_beyond_tasks` —
 *  кладовщик подтвердил приёмку сверх сданного цехом по заданиям (без него сервер отвечает 409). */
export interface AcceptLine { project: string; item_index: string; quantity: string; location?: string; confirm_beyond_tasks?: boolean }

export const intakeApi = {
  rows: () => api<{ rows: IntakeRow[] }>("/api/shipping/intake"),
  /** Пакет: все отмеченные КБ или ни одной. Тот же ключ с тем же телом возвращает уже сделанное. */
  accept: (lines: AcceptLine[], receivedAt: string | null, location: string, idempotencyKey: string) =>
    api<{ replayed: boolean }>("/api/shipping/finished-goods/accept", {
      method: "POST", headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify({ lines, ...(receivedAt ? { received_at: receivedAt } : {}), ...(location.trim() ? { location: location.trim() } : {}) }),
    }),
  /** «Откатить приёмку» акта (руководитель, с причиной): штуки акта снова «В производстве». 409 — уже откачен, есть
   *  более поздний акт или штуки акта набраны / упакованы / уехали; тот же ключ — уже сделанное (`replayed`). */
  rollbackAct: (grn: string, reason: string, idempotencyKey: string) =>
    api<{ grn: string; quantity: string; replayed: boolean }>(`/api/shipping/acts/${encodeURIComponent(grn)}/rollback`, {
      method: "POST", headers: { "Idempotency-Key": idempotencyKey }, body: JSON.stringify({ reason }),
    }),
  /** Этикетка ГРН акта приёмки — в ту же очередь печати склада, что у партий (права «Склад» на правку). */
  printLabel: (grn: string, copies = 1) =>
    api<PrintResult>(`/api/shipping/intake/${encodeURIComponent(grn)}/label`, { method: "POST", body: JSON.stringify({ copies }) }),
  dispatch: (project: string) => api<{ addressee: DispatchData | null }>(`/api/shipping/project-addressee?project=${encodeURIComponent(project)}`),
  shipments: (shipment = "") => api<{ shipments: DispatchShipment[] }>(`/api/shipping/shipments${shipment ? `?shipment=${encodeURIComponent(shipment)}` : ""}`),
  /** Кто может разрешить отгрузку без УПД (Артемий, Зингер, Касаточкин). */
  noUpdApprovers: () => api<{ approvers: NoUpdApprover[] }>("/api/shipping/no-upd-approvers").then((result) => result.approvers ?? []),
  /** Разрешение на одну отправку: ПИН уполномоченного. Отказы — словами сервера: 403 неверный ПИН / не уполномочен /
   *  ПИН не назначен, 429 блокировка после попыток, 409 отправка изменилась, 422 уже разрешено или уехала. */
  approveNoUpd: (shipmentId: string, body: { version: number; approver_id: string; pin: string }) =>
    api<{ shipment: DispatchShipment }>(`/api/shipping/shipments/${encodeURIComponent(shipmentId)}/approve-no-upd`, {
      method: "POST", body: JSON.stringify(body),
    }),
  /** Трек ТК: та же правка документов отправки (сервер откажет, пока нет УПД и ТК); остальные поля — как есть. */
  saveTrack: (shipment: Shipment, trackNumber: string) =>
    api<{ shipment: DispatchShipment }>(`/api/shipping/shipments/${encodeURIComponent(shipment.id)}/documents`, {
      method: "PUT", body: JSON.stringify({
        version: shipment.version, upd_type: shipment.inherited.includes("upd_type") ? null : shipment.upd_type,
        upd_number: shipment.upd_number, upd_date: shipment.upd_date, upd_url: shipment.upd_url, track_number: trackNumber.trim(),
      }),
    }),
  saveDispatch: (payload: Record<string, unknown>) => api<{ addressee: DispatchData; warnings?: string[] }>("/api/shipping/project-addressee", {
    method: "PUT", body: JSON.stringify(payload),
  }),
};
