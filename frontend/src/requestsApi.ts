/* «Заявки» on the server (walk 21.12.2026, RQ-02/RQ-09/RQ-07): the list a page at a time with chip counts over every
   request, and the «Из расчёта» fallback with the project the operator names. The rest of `requestsApi` stays in api.ts. */
import { api, type CalcImportPreview, type RequestRow } from "./api";
import { pointLabel } from "./requestFormV2Logic";
import { statusTone, type Tone } from "./statusTone";

/** Chip keys of `GET /api/requests?preset=`, in the order of the chips. Each chip is named with the words of the row
    statuses it covers (`covers`, shown on hover) — one vocabulary for the list, the window, filters and Excel. */
export const REQUEST_PRESETS = [
  { key: "new", label: "Ждут переноса", covers: "Не передана в закупку" },
  { key: "in_work", label: "В закупке", covers: "В закупке: не начата, готова к запросу, в работе; ждёт счёта, ждёт оплаты, в пути" },
  { key: "awaiting_invoice", label: "Ждут счёта", covers: "Ждёт счёта" },
  { key: "to_pay", label: "Ждут оплаты", covers: "Ждёт оплаты" },
  { key: "done", label: "Выполнены", covers: "Выполнена" },
  { key: "cancelled", label: "Отменены", covers: "Отменена, отозвана" },
] as const;

export type RequestPreset = (typeof REQUEST_PRESETS)[number]["key"];

/** A row of «Заявки»: the request, its procurement stage and purchase columns, and what a repeat would send. */
export interface RequestListRow extends RequestRow {
  /** RQ-10: the version the request window saves against; absent in an older answer — the window only shows. */
  version?: number;
  /** RQ-10: who filed it — the window offers «Сохранить»/«Отозвать» on one's own request. */
  initiator_id?: string;
  /** L21: Moscow days past the deadline, counted by the server (never the viewer's clock); null — closed. */
  overdue_days?: number | null;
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
  /** «В закупку» with the versions the screen shows (request id → version): a request changed since is refused with
      409. The API's own `requestsApi.handoff` stays for callers without versions. */
  handoff: (requestIds: string[], versions: Record<string, number>) =>
    api<{ accepted: unknown[] }>("/api/requests/handoff", {
      method: "POST",
      body: JSON.stringify({ request_ids: requestIds, retransfer: false, versions }),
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

/* ── One vocabulary for a request's state (walk 21.12.2026, L21, checked on a copy of production) ──
   The server keeps its words: the request's own status («Новый», «В работе», «Отменено») and, once handed over, the
   statuses of its purchase lines («Новый», «Готов к запросу», «Жду счет» …) — the same «Новый» meant two things. The
   screen says one thing per state, here only; the list, the window badge, filters and Excel read it from here. */

const STAGE_WORDS: Record<string, string> = {
  "Новый": "В закупке: не начата",
  "Готов к запросу": "В закупке: готова к запросу",
  "В работе": "В закупке: в работе",
  "Согласование": "В закупке: на согласовании",
  "Жду счет": "Ждёт счёта",
  "Жду счёт": "Ждёт счёта",
  "В оплату": "Ждёт оплаты",
  "В пути": "В пути",
  "Карантин": "На входном контроле",
  "Готово": "Выполнена",
  "Отменено": "Отменена",
};

export interface RequestStateWord {
  /** what the row, the window and Excel say */
  label: string;
  tone: Tone;
  /** the server's word it stands for (hover) */
  word: string;
}

type StateRow = Pick<RequestListRow, "status" | "stage"> & { withdraw_reason?: string | null };

/** Every state of the request, one per purchase line («Ждёт счёта», «В пути» for a split request). */
export function requestStates(row: StateRow): RequestStateWord[] {
  if (row.status === "Новый") return [{ label: "Не передана в закупку", tone: "warning", word: "Новый" }];
  if (row.status === "Закрыто") return [{ label: "Выполнена", tone: "success", word: "Закрыто" }];
  const parts = String(row.stage ?? "").split(" / ").map((part) => part.trim()).filter(Boolean);
  if (row.status === "Отменено" && (!parts.length || parts.every((part) => part === "Отменено"))) {
    return [row.withdraw_reason
      ? { label: "Отозвана", tone: "neutral", word: "Отменено" }
      : { label: "Отменена", tone: "neutral", word: "Отменено" }];
  }
  if (!parts.length) parts.push("Новый");
  return parts.map((part) => ({ label: STAGE_WORDS[part] ?? part, tone: statusTone(part), word: part }));
}

/** The states as one text — filter, sorting, search and Excel. */
export function requestStateText(row: StateRow): string {
  return requestStates(row).map((state) => state.label).join(" / ");
}

/** Nothing moves any more: done, cancelled in purchasing, withdrawn. */
export function requestClosed(row: StateRow): boolean {
  return requestStates(row).every((state) => ["Выполнена", "Отменена", "Отозвана"].includes(state.label));
}

const DAY = 86_400_000;

type PriorityRow = StateRow & Pick<RequestListRow, "priority" | "procurement_deadline" | "overdue_days">;

/** Priority as a person needs it: none for a closed request; «Просрочена на N дн.» once the deadline has passed (the
    stored priority of an old request is always «Очень срочно» — it says nothing); else the live priority. The days are
    the server's (`overdue_days`, Moscow day); only an older answer without them is counted on this computer. */
export function requestPriority(row: PriorityRow, today = new Date()): { label: string; tone: Tone | null; days: number } {
  if (requestClosed(row)) return { label: "—", tone: null, days: 0 };
  if (typeof row.overdue_days === "number" || row.overdue_days === null) {
    const days = row.overdue_days ?? 0;
    return days > 0 ? { label: `Просрочена на ${days} дн.`, tone: "danger", days } : { label: row.priority || "—", tone: null, days: 0 };
  }
  const deadline = String(row.procurement_deadline ?? "").slice(0, 10);
  const match = deadline.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (match) {
    const due = Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
    const now = Date.UTC(today.getFullYear(), today.getMonth(), today.getDate());
    const late = Math.round((now - due) / DAY);
    if (late > 0) return { label: `Просрочена на ${late} дн.`, tone: "danger", days: late };
  }
  return { label: row.priority || "—", tone: null, days: 0 };
}

/** The «Приоритет» filter: one value per kind, not one per number of days. */
export function requestPriorityGroup(row: PriorityRow, today = new Date()): string {
  const priority = requestPriority(row, today);
  return priority.days > 0 ? "Просрочена" : priority.label;
}

const URGENCY: Record<string, number> = { "Очень срочно": 4, "Срочно": 3, "Не срочно": 2, "В свободное время": 1 };

/** Sorting «Приоритет»: ascending = most urgent first — the longest overdue, then by urgency; closed last (null). */
export function requestPrioritySort(row: PriorityRow, today = new Date()): number | null {
  const priority = requestPriority(row, today);
  if (priority.label === "—") return null;
  return priority.days > 0 ? -(1000 + priority.days) : -(URGENCY[priority.label] ?? 0);
}
