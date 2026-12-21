/* «Заявки» on the server (walk 21.12.2026, RQ-02/RQ-09/RQ-07): the list a page at a time with chip counts over every
   request, and the «Из расчёта» fallback with the project the operator names. The rest of `requestsApi` stays in api.ts. */
import { api, type CalcImportPreview, type RequestRow } from "./api";
import { pointLabel } from "./requestFormV2Logic";

/** Chip keys of `GET /api/requests?preset=`, in the order of the chips. */
export const REQUEST_PRESETS = [
  { key: "new", label: "Ждут переноса" },
  { key: "in_work", label: "В работе" },
  { key: "awaiting_invoice", label: "Ждут счёт" },
  { key: "to_pay", label: "Ждут оплаты" },
  { key: "done", label: "Выполнено" },
  { key: "cancelled", label: "Отменено" },
] as const;

export type RequestPreset = (typeof REQUEST_PRESETS)[number]["key"];

/** A row of «Заявки»: the request, its procurement stage and purchase columns, and what a repeat would send. */
export interface RequestListRow extends RequestRow {
  /** RQ-10: the version the request window saves against; absent in an older answer — the window only shows. */
  version?: number;
  /** RQ-10: who filed it — the window offers «Сохранить»/«Отозвать» on one's own request. */
  initiator_id?: string;
  /** RQ-10: why a withdrawn («Отменено» by its initiator) request was withdrawn. */
  withdraw_reason?: string | null;
  /** «Повторно в закупку» would send this much now («150»); null — a repeat would buy what is already bought. */
  retransfer_quantity?: string | null;
  /** Why a repeat is refused, as the server says it. */
  retransfer_reason?: string | null;
  /** The request's procurement lines: «"Отменено" 150 м, "В пути" 50 м». */
  procurement_lines?: string | null;
  /** An earlier transfer never reached purchasing (the background job gave up): the repeat closes it, after a yes. */
  retransfer_failed?: string | null;
}

/** RQ-10: what the request window saves — every field of the line except НАЗНАЧЕНИЕ and № ПРОЕКТА. */
export interface RequestEditPayload {
  version: number;
  delivery_point: string;
  name: string;
  item_type: string | null;
  quantity: string;
  unit: string;
  quality_document: string | null;
  procurement_deadline: string;
  planned_date: string;
  category: string | null;
  design_article: string | null;
  link: string | null;
  price: string | null;
  price_with_vat: string | null;
  comment: string | null;
}

/** Short warehouse code of a delivery address («ЦАР», «ЖУК»); an unknown address stays as it is. */
export function pointCode(address: string | null | undefined): string {
  const label = pointLabel(String(address ?? ""));
  const cut = label.indexOf(" — ");
  return cut > 0 ? label.slice(0, cut) : label;
}

export interface RequestListPage {
  requests: RequestListRow[];
  /** requests in the search under the chosen chip */
  total: number;
  /** every request in the search («Все») */
  all: number;
  counts: Record<RequestPreset, number>;
  limit: number;
  offset: number;
}

export const requestsListApi = {
  page: (params: { q?: string; preset?: RequestPreset | ""; limit: number; offset: number }, signal?: AbortSignal) => {
    const query = new URLSearchParams();
    if (params.q) query.set("q", params.q);
    if (params.preset) query.set("preset", params.preset);
    query.set("limit", String(params.limit));
    query.set("offset", String(params.offset));
    return api<RequestListPage>(`/api/requests?${query.toString()}`, { signal });
  },
  /** «Повторно в закупку»; `replaceFailed` — the person confirmed closing a failed earlier transfer. */
  retransfer: (requestId: string, replaceFailed: boolean) =>
    api<{ accepted: unknown[] }>("/api/requests/handoff", {
      method: "POST",
      body: JSON.stringify({ request_ids: [requestId], retransfer: true, replace_failed: replaceFailed }),
    }),
  /** RQ-10: «Сохранить» in the request window — the whole line against the version the window was opened on. */
  update: (requestId: string, edit: RequestEditPayload) =>
    api<RequestListRow>(`/api/requests/${encodeURIComponent(requestId)}`, { method: "PUT", body: JSON.stringify(edit) }),
  /** RQ-10: «Отозвать» — a «Новый» request becomes «Отменено»; `reason` is required and kept in the journal. */
  withdraw: (requestId: string, version: number, reason: string) =>
    api<RequestListRow>(`/api/requests/${encodeURIComponent(requestId)}/withdraw`, {
      method: "POST",
      body: JSON.stringify({ version, reason }),
    }),
  /** RQ-10: the request as stored now (the window's «Обновить и оставить мой ввод»). */
  get: (requestId: string) => api<RequestListRow>(`/api/requests/${encodeURIComponent(requestId)}`),
  /** «Из расчёта» without Google: the pasted ЗКП range plus the project the operator chose. */
  importParse: (grid: Array<Array<string | null>>, project: string) =>
    api<CalcImportPreview>("/api/requests/import/parse", {
      method: "POST",
      body: JSON.stringify(project ? { grid, project } : { grid }),
      safe: true,
    }),
};

/** The chips of the rows at hand, by the server's rules (`requests/stages.py`) — only for an answer without `counts`. */
export function countPresets(rows: RequestListRow[]): Record<RequestPreset, number> {
  const counts = Object.fromEntries(REQUEST_PRESETS.map((item) => [item.key, 0])) as Record<RequestPreset, number>;
  for (const row of rows) {
    const parts = String(row.stage || row.status || "").split(" / ").map((part) => part.trim()).filter(Boolean);
    const closed = parts.length > 0 && parts.every((part) => part === "Готово" || part === "Отменено");
    if (row.status === "Новый") counts.new += 1;
    if (row.status === "В работе" && !closed) counts.in_work += 1;
    if (parts.includes("Жду счет")) counts.awaiting_invoice += 1;
    if (parts.includes("В оплату")) counts.to_pay += 1;
    if (closed && parts.includes("Готово")) counts.done += 1;
    if (closed && !parts.includes("Готово")) counts.cancelled += 1;
  }
  return counts;
}

/** «1 200,50» → «1200.50»: spaces (incl. non-breaking) out, decimal comma to a point. */
export function plainNumber(value: string): string {
  return value.replace(/[\s\u00a0\u202f]/g, "").replace(",", ".");
}

/** A customer project number (591К.3, 51МФ.1, П2510-1.2) — its requests buy for «Коммерческий проект». */
export function isCustomerProject(value: string | null | undefined): boolean {
  const text = String(value ?? "").replace(/\s+/g, "").toUpperCase();
  return /^(?:[1-9]\d*(?:К[А-Я]?|МФ)(?:\.(?:[А-Я]{1,3}|[1-9]\d*))*\.?|П\d{4}-[1-9]\d*(?:\.[1-9]\d*)?)$/.test(text);
}
