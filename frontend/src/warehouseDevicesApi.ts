import { api } from "./api";

/* «Принтеры склада» в «Оборудовании» (владелец 20.11.2026: «по принтерам тоже функционала нет никакого»): карточки
   принтера этикеток и МФУ. Сервер: `warehouse/print_scan_api.py`, очереди — `label_jobs.py`, `document_print.py`,
   `plain_scans.py`. */

export type WarehouseStation =
  | { kind: "labels" }
  | { kind: "mfp"; machine_id: string; scanners: string[]; printers: string[]; aliases?: string[] };

export interface LabelJob {
  id: string;
  kind: string;
  /** «ГРН 123/2», «Пробная этикетка», «Этикетка СИ», «Партия удалена». */
  what: string;
  article: string;
  name: string;
  warehouse: string;
  lot_id: string | null;
  copies: number;
  by: string;
  at: string | null;
  status: string;
  finished_at: string | null;
  error: string;
}

export interface LabelPrinterView {
  now: string;
  online: boolean;
  agent: { last_seen: string | null; host: string; printer: string; queue: number; last_error: string | null };
  jobs: LabelJob[];
  /** The print-settings printer name: the key printing looks the saved templates up by. */
  template_printer?: string;
}

export type ScanColor = "color" | "gray";

export interface PlainScan {
  id: string;
  status: "pending" | "claimed" | "done" | "failed";
  error: string;
  by: string;
  at: string;
  finished_at: string | null;
  color: ScanColor | "";
  dpi: number | null;
  pages: number | null;
  append_to: string | null;
  scanner: string;
  /** Ссылка на PDF; «» — файла ещё нет. */
  file: string;
}

export interface DocumentPrint {
  id: string;
  title: string;
  source: "upload" | "test" | "scan" | "passport";
  /** Цветная (true) или ч/б печать (0231); прежние задания — цветные. */
  color?: boolean;
  /** Двусторонняя печать (0267); прежние задания — только паспорта. */
  duplex?: boolean;
  pages: number;
  copies: number;
  printer: string;
  status: "pending" | "taken" | "spooled" | "failed" | "unknown" | "cancelled";
  error: string;
  by: string;
  at: string;
  finished_at: string | null;
  /** Отдано Windows, но ещё ждёт в очереди ПК (агент 2.15.1, 0244): МФУ не печатает — например, не подключено. */
  in_pc_queue?: boolean;
}

export interface MfpView {
  pc: { id: string; name: string; version: string; last_seen: string | null };
  online: boolean;
  scanners: { id: string; name: string; present: boolean }[];
  /** `alias` — другая очередь того же аппарата (другой драйвер): печатает очередь с драйвером производителя. */
  /** `connected` — Windows видит сам МФУ на USB-порту очереди (агент 2.15.1); `null` — неизвестно (старый агент, сеть). */
  printers: { name: string; driver: string; present: boolean; connected?: boolean | null; alias?: boolean }[];
  scans: PlainScan[];
  prints: DocumentPrint[];
  /** Принтер паспортов ОТК (0229): очередь какого ПК печатает паспорта и «сразу после замера»; не выбран — null. */
  passport_printer?: PassportPrinter | null;
}

export interface PassportPrinter { machine_id: string; pc: string; printer: string; auto_print: boolean; online: boolean }

const mfpPath = (machineId: string) => `/api/stock/devices/mfp/${encodeURIComponent(machineId)}`;

export const warehouseDevicesApi = {
  labels: (signal?: AbortSignal) => api<LabelPrinterView>("/api/stock/devices/labels", { signal }),
  testLabel: () => api<{ status: string }>("/api/stock/labels/test", { method: "POST" }),
  /** «Ещё раз…» из карточки принтера: тот же путь, что у «Поставки» — ключ повтора, запись в истории партии. */
  reprintLot: (lotId: string, copies: number, key: string) =>
    api<{ status: string }>(`/api/stock/batches/${encodeURIComponent(lotId)}/label`, { method: "POST",
      body: JSON.stringify({ copies, idempotency_key: key, repeat: true, source: "printer" }) }),
  lotPrints: (lotId: string) => api<{ prints: number }>(`/api/stock/batches/${encodeURIComponent(lotId)}/label/prints`),
  mfp: (machineId: string, signal?: AbortSignal) => api<MfpView>(mfpPath(machineId), { signal }),
  /** «Сканировать» (02.12.2026): без цвета и разрешения — сервер ставит цветной скан в наибольшем разрешении до 600 dpi. */
  scan: (machineId: string, fields: { scanner: string; color?: ScanColor; dpi?: number; append_to?: string }) =>
    api<PlainScan>(`${mfpPath(machineId)}/scan`, { method: "POST", body: JSON.stringify(fields) }),
  cancelScan: (id: string) => api<PlainScan>(`/api/stock/devices/scans/${encodeURIComponent(id)}`, { method: "DELETE" }),
  /** `key` — ключ повтора: тот же ключ с тем же запросом возвращает уже поставленное задание, а не печатает снова. */
  print: (machineId: string, printer: string, copies: number, file: File, key: string, color = true, duplex?: boolean) => {
    const form = new FormData();
    form.append("file", file);
    const query = new URLSearchParams({ printer, copies: String(copies), idempotency_key: key, color: String(color) });
    if (duplex !== undefined) query.set("duplex", String(duplex));
    return api<DocumentPrint>(`${mfpPath(machineId)}/print?${query}`, { method: "POST", body: form });
  },
  testPage: (machineId: string, printer: string, key: string, color = true) =>
    api<DocumentPrint>(`${mfpPath(machineId)}/print-test`, { method: "POST", body: JSON.stringify({ printer, idempotency_key: key, color }) }),
  printScan: (scanId: string, printer: string, copies: number, key: string, color = true, duplex?: boolean) =>
    api<DocumentPrint>(`/api/stock/devices/scans/${encodeURIComponent(scanId)}/print`, {
      method: "POST", body: JSON.stringify({ printer, copies, idempotency_key: key, color, ...(duplex === undefined ? {} : { duplex }) }) }),
  /** «Печатать паспорта ОТК» на этой очереди ПК; `printer: null` — снять. */
  passportPrinter: (machineId: string, printer: string | null, autoPrint: boolean) =>
    api<{ passport_printer: PassportPrinter | null }>(`${mfpPath(machineId)}/passport-printer`, {
      method: "PUT", body: JSON.stringify({ printer, auto_print: autoPrint }) }),
  cancelPrint: (id: string) => api<DocumentPrint>(`/api/stock/devices/prints/${encodeURIComponent(id)}`, { method: "DELETE" }),
};
