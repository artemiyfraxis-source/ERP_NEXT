import { api } from "./api";

/* «Производство» → «Реестр изделий» (`workflows/production_registry_api.py`, владелец 02.12.2026): строка на изделие
   задания — заводской номер, КСВН, решение ОТК, паспорт, коробка, готовая продукция КБ. Только чтение. */

export const REGISTRY_STATUSES = ["В работе", "Принято ОТК", "Сдано на ГП", "Брак", "На доработке"] as const;
export type RegistryStatus = typeof REGISTRY_STATUSES[number];

export interface RegistryRow {
  serial_id: string;
  factory_number: string | null;
  position: number;
  project: string;
  item: string;
  name: string;
  task_id: string;
  task_number: string;
  etk_revision: number | null;
  status: RegistryStatus;
  /** Дата строки: решение ОТК, без него — последний замер, без него — запуск задания (ISO-день). */
  date: string;
  vswr: {
    max_vswr: number | null; max_vswr_mhz: number | null; norm: number | null;
    verdict: "pass" | "fail" | "border"; verdict_name: string;
    loss_db: number | null; loss_norm_db: number | null; loss_verdict: string; loss_verdict_name: string;
    measured_at: string;
  } | null;
  qc: { state: string; state_name: string; decided_at: string | null; inspector: string; defect_number: string | null } | null;
  passport: { version: number; issued_at: string; pdf_url: string; public_url: string } | null;
  box: { number: string | null; code: string | null } | null;
  goods: { grn: string; state: string; accepted: number | null; sent: number | null; location: string } | null;
}

export interface RegistryFilters {
  q: string;
  project: string;
  status: "" | RegistryStatus;
  date_from: string;
  date_to: string;
}

export interface RegistryPage {
  rows: RegistryRow[];
  total: number;
  offset: number;
  limit: number;
  counts: Record<RegistryStatus, number>;
  projects: string[];
}

export const REGISTRY_PAGE = 200;

export function registryQuery(filters: RegistryFilters, offset = 0, limit = REGISTRY_PAGE): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(filters)) if (value) params.set(key, value);
  if (offset) params.set("offset", String(offset));
  params.set("limit", String(limit));
  return params.toString();
}

export const registryApi = {
  page: (filters: RegistryFilters, offset = 0) => api<RegistryPage>(`/api/production/registry?${registryQuery(filters, offset)}`),
};
