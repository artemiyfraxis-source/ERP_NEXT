import type { GrnInput, GrnPassport, MaterialOwner, QualityState } from "./grn";
import type { CuttingAssignOptions, CuttingGroup, CuttingSubmission, CuttingWorkResult, MarkingProgress } from "./cuttingGroups";
import type { BoardWindowBefore } from "./boardMoveApi";
import type { Sto, TdFinding, TdIssue, TdIssueInput, TdPrintModel } from "./tdTypes";

export type AccessMode = "view" | "edit";
export const AUTH_REQUIRED_EVENT = "erp:auth-required";

/** Access levels (owner 04.10.2026, 14.10.2026), strongest first; names as in backend identity LEVEL_LABELS. «admin» is
 *  no level a person holds since 14.10.2026 — only the session of «Режим админа» carries it (backend ADMIN_MODE_LEVEL). */
export const ACCESS_LEVEL_LABELS: Readonly<Record<string, string>> = {
  superadmin: "Суперадминистратор",
  commercial: "Коммерческое руководство",
  tech_lead: "Технический руководитель",
  pm: "Менеджер по проектам",
  storekeeper: "Кладовщик",
  foreman: "Бригадир",
  operator: "Оператор",
  admin: "Администратор",
};

/** The level's Russian name; an unknown key is shown as is, an empty one as a dash. */
export function accessLevelLabel(level: string | null | undefined): string {
  const key = String(level ?? "").trim();
  return ACCESS_LEVEL_LABELS[key] ?? (key || "—");
}

export interface Principal {
  user: {
    id: string;
    email: string;
    name: string;
    department: string;
  };
  /** The access level key, one element (backend keeps the legacy name for one release); `access_level` is the same key. */
  roles: string[];
  /** superadmin | commercial | tech_lead | pm | storekeeper | foreman | operator — the effective level; «admin» while
   *  the admin mode is on. */
  access_level?: string;
  /** Section → mode. superadmin/admin carry every section on edit; the screens never read anything else. */
  permissions: Record<string, AccessMode>;
  /** portalState_ roleLabel: the level's name, «· режим» while the admin mode is on. */
  role_label?: string;
  /** «Режим админа» (portalToggleAdmin): the account may switch it / it is on for this session. */
  can_admin_mode?: boolean;
  admin_mode?: boolean;
  /** «Смотреть как сотрудник»: `user` and the rights above are the viewed employee's; who really looks and until when.
   *  The server refuses every change while it is on, except «Вернуться к себе» and «Выйти». */
  viewing?: { viewer: { id: string; name: string }; until: string | null } | null;
}

/** Who signed in: the viewer in «Смотреть как сотрудник», otherwise the user. */
export function signedInPerson(principal: Principal): string {
  return principal.viewing?.viewer.id ?? principal.user.id;
}

/** The PIN login list (portalStaffLite_, open before sign-in): id and name only; namesakes get `hint` (site, number). */
export interface LoginStaff {
  id: string;
  name: string;
  hint?: string;
}

/** An active employee for pickers of signed-in screens (`GET /api/auth/people`). */
export interface PersonOption {
  id: string;
  name: string;
  department: string;
}

/** portalRevealPin_: the new PIN of a newcomer, shown once. */
export interface PinReveal {
  reveal: true;
  name: string;
  pin: string;
}

export interface RequestSchema {
  required: string[];
  purposes: string[];
  delivery_points: string[];
  units: string[];
  categories: string[];
  /** `purposeProjects_`: open registry projects for the ЦЕЛЬ dropdown (empty = registry unavailable). */
  projects?: string[];
  /** ТИП combobox options (REQUEST_FORM_FIELDS «ТИП»). */
  item_types?: string[];
  /** open internal projects «ВП-001» (empty when there are none). */
  internal_projects?: InternalProjectBrief[];
}

export interface InternalProjectBrief {
  number: string;
  name: string;
  purpose: string;
}

/** a project of the company itself; requests refer to it by `number`. */
export interface InternalProject extends InternalProjectBrief {
  id: string;
  responsible_id: string | null;
  responsible: string | null;
  note: string | null;
  closed: boolean;
  closed_at: string | null;
  version: number;
  /** Procurement lines of the project by stage. */
  lines: Record<string, number>;
  open_requests: number;
}

export interface RequestRow {
  id: string;
  legacy_id: string;
  designation: string;
  status: string;
  /** RQ-MINE: the pipeline stage — Procurement's own status once handed off, else Requests' status. */
  stage: string;
  created_at: string;
  initiator: string;
  department: string;
  purpose: string;
  project_reference: string | null;
  delivery_point: string;
  name: string;
  item_type: string;
  category: string;
  quantity: string;
  unit: string;
  priority: string;
  planned_date: string;
  procurement_deadline?: string;
  quality_document?: string;
  design_article?: string | null;
  link?: string | null;
  price?: string | null;
  price_with_vat?: string | null;
  line_sum?: string | null;
  comment?: string | null;
  /** «Мои заявки» only: the purchase-sheet columns the initiator sees (via Procurement's read port). */
  buyer?: string | null;
  supplier?: string | null;
  order_number?: string | null;
  expected_arrival?: string | null;
  procurement_sum?: string | null;
}

export interface MineRequestsResult {
  requests: RequestRow[];
  total: number;
  limit: number;
  offset: number;
}

/** RQ-5 `/api/requests/import/parse`: one ЗКП row as read from a calculation grid. */
export interface CalcImportItem {
  item_type: string;
  name: string;
  quantity: string | null;
  price: string | null;
  price_with_vat: string | null;
  link: string | null;
  country: string | null;
  unit: string | null;
  quality_document: string;
  planned_date: string | null;
}

export interface CalcImportPreview {
  project: string;
  items: CalcImportItem[];
  /** `/import/calc` only: the soft unknown-project warning of `importRequests_`. */
  warnings?: string[];
}

export interface SupplierOrder {
  order_number: string;
  order_date: string;
  supplier: string;
  task_type: string;
  delivery_point: string;
  buyer: string;
  letter: string;
  line_ids: string[];
  /** Документ запроса в хранилище ERP (SUPPLYMAP: Google Doc из шаблона в папке год/месяц/поставщик). */
  document?: SupplierOrderDocument | null;
}

export interface SupplierOrderDocument {
  url: string;
  file_name: string;
  folder: string;
}

export interface SupplierRequestsResult {
  orders: SupplierOrder[];
  lines: ProcurementLine[];
  /** Строки, которые в запрос не попали, и почему (поставщик не указан, строка изменилась…). */
  skipped: SkippedRequestLine[];
  other_buyer: number;
}

export interface SkippedRequestLine {
  line_id: string;
  reason: string;
}

export interface ProcurementLine {
  id: string;
  /** ЦЕЛЬ заявки, из которой строка (списки листа; в ответах на правки её нет). */
  purpose?: string | null;
  legacy_id: string;
  revision: string;
  status: string;
  version: number;
  request_date: string;
  initiator: string;
  department: string;
  task_type?: string;
  designation: string;
  project_reference: string | null;
  priority: string;
  delivery_point: string;
  planned_date: string;
  link: string | null;
  item_type: string;
  design_article: string | null;
  category: string;
  calculated_name: string;
  calculated_quantity: string;
  calculated_unit: string;
  /** ЦЕНА / ЦЕНА С НДС / СУММА (Расчет): цены расчёта, с которыми пришла заявка. */
  calculated_price?: string | null;
  calculated_price_with_vat?: string | null;
  calculated_sum?: string | null;
  buyer: string | null;
  supplier: string | null;
  site_name: string | null;
  actual_quantity: string | null;
  actual_unit: string | null;
  quality_document: string;
  supplier_request_reference: string | null;
  order_number: string | null;
  order_date: string | null;
  /** «ЗАКАЗ»: ссылка на документ запроса поставщику. */
  order_url?: string | null;
  /** ОЖИД. ДАТА: закупщик меняет её от «Жду счет» до «Карантин» (setExpectedArrival). */
  expected_arrival: string | null;
  /** ФАКТ. ДАТА: последняя дата входного контроля среди поставок строки (ставит приёмка). */
  actual_arrival?: string | null;
  /** КОММЕНТАРИЙ: свободная заметка закупщика, от «В работе»; не на «Новый»/«Отменено» (setNote). */
  note?: string | null;
  /** DATASHEET: ссылка или текст, правится как комментарий (setDatasheet). */
  datasheet?: string | null;
  /** Файлы РАЗРЕШЕНИЕ и ДОК. КАЧЕСТВА (только в списках: «Мои позиции», «Весь лист», «По поставщикам»). */
  permit_files?: ProcurementFile[];
  quality_files?: ProcurementFile[];
  invoice_url: string | null;
  paid_at: string | null;
  currency: string | null;
  actual_price: string | null;
  actual_vat_rate: string | null;
  actual_price_with_vat: string | null;
  actual_sum: string | null;
  source_currency: string | null;
  source_price: string | null;
  source_price_with_vat: string | null;
  source_sum: string | null;
  exchange_rate: string | null;
  exchange_rate_date: string | null;
  exchange_rate_manual: boolean;
  invoice_item_name: string | null;
  invoice_number: string | null;
  invoice_date: string | null;
  pay_missing: string[];
  is_backorder: boolean;
  replacement: boolean | null;
  replacement_decision: "Разрешено" | "Запрещено" | null;
  replacement_open: boolean;
  permission_number: string | null;
  permission_date: string | null;
  manufacturer?: string | null;
  country?: string | null;
  quality_document_type?: string | null;
  quality_document_number?: string | null;
  quality_document_date?: string | null;
  standard?: string | null;
}

export interface ProcurementTraceabilityInput {
  manufacturer: string;
  country: string;
  quality_document_type: string;
  quality_document_number: string;
  quality_document_date: string | null;
  standard: string;
}

export type MoneyDriver = "net" | "gross" | "vat" | "qty" | "sum";

export interface ProcurementMoneyInput {
  driver?: MoneyDriver;
  currency: string;
  price?: string | null;
  vat_rate?: string | null;
  price_with_vat?: string | null;
  sum?: string | null;
  invoice_item_name?: string | null;
  invoice_number?: string | null;
  invoice_date?: string | null;
  manual_exchange_rate?: string | null;
}

export interface ManualRatePrompt {
  code: "manual_rate_required";
  currency: string;
  date: string;
  message: string;
}

export interface WarehouseRackLayout {
  racks: number;
  shelves: number;
  perRack: Record<string, number>;
}

export interface ReceivingLine extends GrnPassport {
  id: string;
  legacy_id: string;
  /** ГРН prefix derived from НАЗНАЧЕНИЕ / ЦЕЛЬ / ССЫЛКА; null — the storekeeper picks CSM or PPM. */
  grn_prefix?: string | null;
  status: string;
  version: number;
  warehouse: string;
  article: string;
  series: string;
  name: string;
  item_type: string;
  purpose: string;
  /** The project the line was bought for (ЦЕЛЬ): «591К.3» or an internal «ВП-001». */
  goal?: string;
  supplier: string;
  ordered_quantity: string;
  unit: string;
  quality_document_required: boolean;
  shipping_document_url: string | null;
  quality_document_url: string | null;
  document_quantity: string | null;
  fact_quantity: string | null;
  expiry_date: string | null;
  unit_mass_g?: string | null;
  mass_fields?: UnitMassFields;
  disposition: string | null;
  verdict: string | null;
  nonconformities: string[];
  /** КОЛ-ВО БРАКА: сколько из факта брак, при «Механическое повреждение / брак»; null — брака нет или не указано. */
  defect_quantity?: string | null;
  /** «УПД не приложен — придёт по ЭДО»: ВК прошёл без УПД, не блокирует; null после «Внести УПД». */
  shipping_document_note?: string | null;
  accepted_quantity: string | null;
  backorder_quantity: string;
  grn: string | null;
  package: string;
  storage_location: string | null;
  inspector: string | null;
  warehouse_event_emitted: boolean;
  inspected_on: string | null;
  revision_of_id?: string | null;
  nonconformity_description?: string;
  supplier_returns?: number;
  order_number?: string;
  expected_arrival?: string | null;
  document_number?: string;
  document_date?: string | null;
  document_name?: string;
  inspection_note?: string;
  manufacture_date?: string | null;
  manufacturer?: string;
  country?: string;
  quality_document_type?: string;
  quality_document_number?: string;
  quality_document_date?: string | null;
  standard?: string;
  split_of_id?: string | null;
  /** RC-9: выпущенные акты строки — печатаются бланком. */
  acts?: { kind: string; title: string; number: string; date: string | null }[];
}

/** RC-6: принятая позиция в форме возврата поставщику и что по её ГРН лежит на складе. */
export interface SupplierReturnCandidate extends ReceivingLine {
  stock_warehouse: string | null;
  stock_balance: string | null;
}

export interface SupplierReturnPayload {
  items: { id: string; version: number; quantity?: string }[];
  reason: string;
  mode: "wait" | "close";
  claim?: string;
  comment?: string;
}

/** One place a lot was written off to: a project number or a surname, with what is still out there. */
export interface WarehouseDestination {
  name: string;
  written_off: string;
  returned: string;
  outstanding: string;
  unit: string;
  last_date: string;
}

export interface WarehouseLot extends GrnPassport {
  id: string;
  version: number;
  /** The day the lot was accepted (the shop's day, «2026-12-10»), as the label's «поступило»; null — the data has none. The stock
   *  list reads it for every lot; an answer of a single operation does not carry it. */
  received_on?: string | null;
  /** The lot came from the old system: it was accepted before the transfer, the day is not known. */
  received_legacy?: boolean;
  warehouse: string;
  grn: string;
  package: string;
  article: string;
  series: string;
  name: string;
  item_type: string;
  purpose: string;
  unit: string;
  storage_location: string;
  inbound: string;
  written_off: string;
  reserved: string;
  balance: string;
  available: string;
  source_receiving_ids: string[];
  /** Who holds the reserve: kit requests, techcards, procurement covers. Only lots with a reserve carry holders. */
  reserve_holders?: Array<{ kind: string; label: string; quantity: string; unit: string }>;
  reserve_note?: string;
  // Lot passport (SK-6); older payloads may lack it.
  unit_mass_g?: string | null;
  expiry_date?: string | null;
  manufacturer?: string;
  description?: string;
  storage_conditions?: string;
  datasheet?: string;
  certificate?: string;
  /** The supply («Поставка») the lot was accepted with; null for lots entered before it existed. */
  receipt?: WarehouseReceiptRef | null;
  /** The item row as the УПД prints it (the lot's own name is ours); hidden column «Наим. по УПД». */
  upd_name?: string;
  /** The row as the paid invoice names it (from purchasing, later); hidden column «Наим. по счёту». */
  invoice_name?: string;
  /** «Артикул производителя» — the code the item left the factory with ("" — not known). `article` is ours,
   *  «Артикул номенклатуры». */
  maker_article?: string;
  /** «Артикул поставщика» — the code the seller sells it under (the УПД «Код товара»). */
  supplier_article?: string;
}

export interface WarehouseReceiptRef {
  id: string;
  supplier: string;
  invoice_number: string;
  invoice_date: string | null;
  upd_number: string;
  upd_date: string | null;
  /** «К платёжно-расчётному документу № … от …»: numbers joined by «, », the first date. */
  prd_number?: string;
  prd_date?: string | null;
  /** The stored УПД (scan or ЭДО file) of the delivery. */
  scan_file?: string;
}

/** The supply document of «+ Внести позиции»: header fields; `scan_file` is the stored scan of the УПД. */
export interface WarehouseReceiptFields {
  warehouse: string;
  supplier: string;
  supplier_inn?: string;
  invoice_number: string;
  invoice_date: string | null;
  upd_number: string;
  upd_date: string | null;
  purpose: string;
  scan_file?: string;
  prd_number?: string;
  prd_date?: string | null;
}

export interface WarehouseReceipt extends WarehouseReceiptRef, Omit<WarehouseReceiptFields, "scan_file"> {
  version: number;
  scan_file: string;
  created_at: string;
  created_by: string;
  lots_count: number;
  /** POST /receipts only: an open delivery of the same supplier + № УПД + date was returned, none was created */
  found?: boolean;
  /** GET /receipts: open (started within 24 h) and not finished — «Продолжить поставку» offers it */
  continuable?: boolean;
  /** GET /receipts/{id}: the delivery's document is an ЭДО file, not a scan */
  scan_edo?: boolean;
  /** GET /receipts/{id}: what was said of the document when it was read — a sheet of it is no УПД */
  scan_remark?: string;
}

export interface WarehouseReceiptAccept extends GrnInput {
  /** the doubtful quantity as the УПД was read, answered in the window — for the journal */
  read_quantity?: string;
  acceptance_id?: string;
  learning?: WarehouseReceiptLearningChoice;
  article: string;
  quantity: string;
  unit: string;
  item_type: string;
  manufacturer: string;
  series: string;
  name: string;
  purpose: string;
  expiry_date: string | null;
  datasheet: string;
  certificate: string;
  storage_location: string;
  labels: number;
  confirm_expected: boolean;
  /** the storekeeper typed or confirmed the name himself: the server does not ask about the colour of a wire;
   *  false — nobody looked; absent only from a window older than the field */
  confirm_color?: boolean;
  /** the item row as the УПД prints it (kept on the lot, read-only) */
  upd_name: string;
  /** «Артикул производителя» / «Артикул поставщика» of the УПД line (editable later in the lot card) */
  maker_article: string;
  supplier_article: string;
}

export interface WarehouseReceiptLearningChoice {
  convert_quantity: boolean;
  file_id: string;
  source_line_key: string;
  action: "none" | "remember" | "deactivate";
  confirm_supplier_name: boolean;
  pack_size: string;
  quantity_basis: "packs" | "base";
  rule_id?: string;
  rule_version?: number;
}

export interface WarehouseReceiptRule {
  convert_quantity?: boolean;
  rule_id: string;
  rule_version: number;
  supplier_key: string;
  active: boolean;
  article: string;
  manufacturer: string;
  stock_unit: string;
  pack_size: string;
  quantity_basis: "packs" | "base";
  quantity: string | null;
  warning: string;
}

export interface WarehouseReceiptOriginal {
  learning_eligible?: boolean;
  article: string;
  manufacturer?: string | null;
  name: string;
  upd_name?: string | null;
  quantity: string;
  unit: string;
  invoice_quantity?: string | null;
  invoice_unit?: string | null;
  supplier_code?: string | null;
  number?: string;
}

export type WarehouseScanJobStatus = "pending" | "claimed" | "done" | "failed";

/** «Сканер с любого ПК»: ПК с агентом, у которого Windows видит сканер. */
/** Сканер ПК: прежний ответ — строка-название, новый — {id, name}. */
export type ScanAgentScanner = string | { id: string; name: string };
export interface ScanAgentInfo { id: string; pc: string; scanners: ScanAgentScanner[]; version: string; live?: boolean; last_seen?: string }
/** ПК с агентом: `old_key` — ключ выпущен до команд на один ПК, работает до переустановки или своего срока; `bench` — ПК
 *  стенда ВАЦ; `key_state` — почему сервер откажет ключу (`active` — не откажет), `days_left` — целых дней у живого;
 *  `unused` — ключ выдан, ПК с ним ещё не приходил (`repeatable` — его
 *  команда ещё действует); `reinstall` — можно ли сейчас выпустить команду на этот ПК. */
export type AgentKeyState = "active" | "expired" | "revoked" | "issuer_closed" | "none";
export interface AgentPc {
  pc: string; version: string; live: boolean; last_seen: string | null; bench: boolean; old_key: boolean; unused: boolean; repeatable: boolean; reinstall: boolean;
  key_state: AgentKeyState; expires_at: string | null; days_left: number | null;
}
export interface AgentInstallCommand { command: string; expires_at: string; valid_minutes: number; pc_name?: string; key_kind?: "pc" | "vna" | "vna-old" }
/** Ответ на «Сканировать»: задание — или «нет агента» (окно установки), или «выберите ПК». */
export type WarehouseScanStart =
  | WarehouseScanJob
  | { status: "no_agent"; idle?: string[] }
  | { status: "choose"; agents: ScanAgentInfo[] };

export interface WarehouseScanJob {
  id: string;
  status: WarehouseScanJobStatus;
  error?: string;
  result?: WarehouseReceiptScan | null;
  /** done, the УПД is being read in the background (a model takes 8–100 s) */
  recognising?: boolean;
  scan_file?: string;
}

/** «Распознавание УПД» (administrator): the key is write-only — only `key_hint` «sk-ib…AgnD» comes back. */
export interface UpdLlmSettings {
  base_url: string;
  model: string;
  fallback_model: string;
  effort: string;
  key_set: boolean;
  key_hint: string;
  env: string[];
  defaults: { base_url: string; model: string; fallback_model: string; effort: string };
  efforts: string[];
  updated_at: string | null;
  updated_by: string;
}

export interface UpdLlmSettingsInput {
  base_url: string;
  model: string;
  fallback_model: string;
  effort: string;
  api_key?: string;
  clear_key?: boolean;
}

export interface WarehouseReceiptScan {
  scan_file: string;
  recognised: {
    supplier: string; inn: string; upd_number: string; upd_date: string; invoice_number: string; invoice_date: string;
    prd_number?: string | null; prd_date?: string | null;
  };
  /** Lines read off a scan carry how they came: packs × pack («3» × «100 м», «рул.»), the supplier's code, the source.
   *  `name` — our name (a model's short one, else as printed), `upd_name` — as printed; `item_type` / `manufacturer` —
   *  what the model said. */
  lines: Array<{
    article: string; name: string; quantity: string; unit: string;
    upd_name?: string | null; item_type?: string | null; manufacturer?: string | null;
    packs?: string | null; pack?: string | null; pack_kind?: string | null; supplier_code?: string | null; source?: string | null;
    /** as invoiced, before the pack («3» «рул») — «Принять по УПД» compares an order written in that unit */
    invoice_quantity?: string | null; invoice_unit?: string | null;
    /** «проверьте количество по документу»: the quantity read is doubtful and never fills the cell by itself */
    check?: string | null;
    /** the quantities the row's sum fits as well («960…1043» of a cheap piece) */
    fits?: number[] | null;
    /** the maker stood after «@» in the document («XHP-4@JST»); absent otherwise */
    maker_printed?: boolean;
    file_id?: string;
    source_line_key?: string;
    original?: WarehouseReceiptOriginal;
    learning?: WarehouseReceiptRule | null;
  }>;
  note: string;
  /** «В документе 12 строк / 1 234,00 ₽, прочитано 11 / 1 100,00 ₽ — …»; "" — nothing is missing */
  missing?: string;
  /** «В файле есть знаки без расшифровки (стр. 1, 3) — сверьте количества и цены с документом»; absent — none */
  remark?: string;
}

/** МАССА 1 ШТ as typed: the weight of 1, 10 or 100 pieces, grams; any one is enough. */
export interface UnitMassFields {
  mass_1: string;
  mass_10: string;
  mass_100: string;
}

export interface WarehouseLotPassport extends UnitMassFields {
  expiry_date: string | null;
  manufacturer: string;
  description: string;
  storage_conditions: string;
  datasheet: string;
  certificate: string;
}

/** Editable fields of a stock row (SK-7); ГРН, пакет and склад are the row key and are not here. */
export type WarehouseRowEdit = Partial<Record<
  | "article" | "maker_article" | "supplier_article" | "series" | "name" | "item_type" | "unit" | "purpose"
  | "storage_location" | "unit_mass_g" | "expiry_date" | "manufacturer" | "description" | "storage_conditions"
  | "datasheet" | "certificate" | "inbound" | "written_off" | "reserved",
  string
>> & { expiry_required?: boolean };

/** SK-14: the item type dictionary, rows per type as written on the stock, and the dropdown choices. */
export interface WarehouseItemTypes {
  types: string[];
  counts: Record<string, number>;
  choices: string[];
}

/** SK-14: reference fields of one stock row, as text — the export row and the import edit share them. */
export type WarehouseReferenceField =
  | "name" | "item_type" | "unit" | "storage_location" | "purpose" | "unit_mass_g" | "expiry_date"
  | "manufacturer" | "description" | "storage_conditions" | "article" | "series";

export type WarehouseExportRow = { warehouse: string; grn: string; package: string; balance: string }
  & Record<WarehouseReferenceField, string>;

export type WarehouseReferenceEdit = { warehouse?: string; grn: string; package?: string }
  & Partial<Record<WarehouseReferenceField, string>>;

/** Bulk edit answer (stock05BulkEdit_): the first 500 changes, 200 missing keys, rows skipped with a reason. */
export interface WarehouseBulkResult {
  applied: boolean;
  rows: number;
  count: number;
  changes: Array<{ warehouse: string; grn: string; package: string; name: string; column: string; was: string; now: string }>;
  missing: string[];
  missing_count: number;
  errors: Array<{ warehouse: string; grn: string; package: string; error: string }>;
}

/** SK-16 «Журнал склада» (portalStock05Log): the last 400 matches, newest first. */
export interface WarehouseJournalRow {
  occurred_at: string;
  kind: string;
  lot: string;
  name: string;
  event: string;
  who: string;
  warehouse: string;
}

export interface WarehouseJournal {
  rows: WarehouseJournalRow[];
  total: number;
  truncated: number;
}

export interface WarehouseShelfPlaces {
  warehouse: string;
  shelf: string;
  occupied: string[];
  next_number: number | null;
}

/** «lot» — the scanned ГРН's lots, «place» — what lies on the scanned place. */
export interface WarehouseScan {
  kind: "lot" | "place";
  code: string;
  place: string;
  lots: WarehouseLot[];
}

/** what «Отменить последнее» would take back (null — and why not). */
export interface WarehouseUndoPreview {
  undo: { label: string; occurred_at: string } | null;
  reason: string;
}

export interface WarehouseArticleInfo {
  series: string;
  name: string;
  item_type: string;
  source: string;
  unit?: string;
  manufacturer?: string;
  datasheet?: string;
  certificate?: string;
  description?: string;
  storage_conditions?: string;
  expiry_date?: string | null;
}

/** What the supply asked about an article: the places it already lies on and an order waiting in «Приёмка». */
export interface WarehouseArticleHints {
  info: WarehouseArticleInfo | null;
  places?: string[];
  expected?: { order_number: string; supplier: string } | null;
  /** the name by the colour of the document (a hookup wire; any item the last lot of another colour would name): `source` document — no name was taken, the row keeps the УПД's own; `doubt` — why
   *  its colour is not known; `said` — «Цвет по УПД: чёрный». Null or absent (an old server) — the usual name */
  wire?: { name: string; source: "ref" | "stock" | "document"; doubt: string; said?: string } | null;
}

export interface FulfillmentLot {
  id: string;
  warehouse: string;
  grn: string;
  package: string;
  article: string;
  name: string;
  unit: string;
  storage_location: string;
  available: string;
}

/** «Возможно есть»: a warehouse lot that may be a КД position; `kind` exact — the same article, fuzzy — a lookalike;
 * `by` — matched by the position's name (against the lot's article) or, as the fallback, by the КД article. */
export interface FulfillmentCandidate extends FulfillmentLot {
  lot_id: string;
  kind: "exact" | "fuzzy";
  match: string;
  by?: "name" | "article";
}

export interface FulfillmentPositionCandidates {
  article: string;
  name: string;
  unit: string;
  candidates: FulfillmentCandidate[];
  more: number;
}

/** `overdue` — дата уже в прошлом (по календарю цеха), а будущих нет: «срок прошёл», не ожидание. */
export interface FulfillmentArrival { date: string; kind: "expected" | "planned"; source: string | null; overdue?: boolean }
export interface FulfillmentLine {
  links?: string[];
  id: string;
  requirement_id: string;
  article: string;
  name: string;
  unit: string;
  requirement: string;
  reserved: string;
  issued: string;
  returned_good: string;
  defective_returned: string;
  defective_missing: string;
  consumed: string;
  /** «Ждёт поставки» (доска, `starts=1`): когда придёт недостающая позиция по закупке; null — закупки не нашли. */
  arrival?: FulfillmentArrival | null;
  lot: null | {
    id: string;
    warehouse: string;
    grn: string;
    package: string;
    storage_location: string;
  };
}

export interface PrintSheet {
  title: string;
  subtitle: string;
  columns: string[];
  rows: string[][];
  note: string;
  sign: string;
}

/** Строка раздела «Описание» PL/DN (shipping/documents.py `FormRow`): у PL — номер этикетки, у DN — PL и места. */
export interface ShippingFormRow {
  part: string;
  name: string;
  quantity: string;
  unit: string;
  batch: string;
  pl: string;
  boxes: string;
  /** Та же «КБ артикул» по клеткам: № КБ и артикул (пусто, если он сам — «КБ1» или «проект + КБ»). */
  item_index?: string;
  article?: string;
}

/** Строка сводки мест PL (shipping/documents.py `PlaceSummary`). */
export interface PlaceSummary {
  place: string;
  package: string;
  dims: string;
  net: string;
  gross: string;
  seal: string;
  /** «КБ1 — 12 шт; КБ2 — 25 шт». */
  contents: string;
}

/** PL одного короба — форма 04.2 (shipping/documents.py `PackingList`); пустое поле — клетка для руки. */
export interface PackingListForm {
  kind: "pl";
  title: string;
  /** «PL | 533К.10 | - | 1». */
  number: string[];
  place: string;
  places: string;
  package: string;
  dims: string;
  net: string;
  gross: string;
  seal: string;
  rows: ShippingFormRow[];
  packed_at: string;
  shipped_at: string;
  packer: string;
  /** Шапка отправки — те же значения, что в DN; пусто — данных нет (клетка для руки). */
  shipper?: string;
  customer?: string;
  consignee?: string;
  shipping_address?: string;
  contact?: string;
  phone?: string;
  project?: string;
  shipment?: string;
  dn?: string;
  terms?: string;
  carrier?: string;
  track?: string;
  /** Итоги места («2 позиции», «37 шт») и брутто всей отправки (пусто, пока не взвешен каждый короб). */
  positions?: string;
  quantity?: string;
  total_gross?: string;
  /** Сводка мест — когда коробов больше одного. */
  summary?: PlaceSummary[];
}

/** DN отправки — форма 04.1 (shipping/documents.py `DeliveryNote`); реквизиты заказа — из карточки проекта. */
export interface DeliveryNoteForm {
  kind: "dn";
  title: string;
  number: string[];
  date: string;
  customer: string;
  po: string;
  /** «PO #» перед номером — только заказ заказчика из карточки; иначе в клетке номер проекта. */
  po_from_card: boolean;
  contract: string;
  spec: string;
  invoice: string;
  terms: string;
  shipping_address: string;
  hours: string;
  contact: string;
  phone: string;
  carrier: string;
  track: string;
  tk_note: string;
  rows: ShippingFormRow[];
  upd_edo: boolean;
  upd_paper: boolean;
  paper_box: string;
  note: string;
  places: string;
  gross: string;
  upd: string;
  shipped_at: string;
  packer: string;
  /** Итоги «Описания»: «4 позиции», «77 шт». */
  positions?: string;
  quantity?: string;
}

export type ShippingForm = PackingListForm | DeliveryNoteForm;

export interface FulfillmentRequest {
  id: string;
  number: string;
  version: number;
  created_at: string;
  requester: string;
  purpose: string;
  deadline: string | null;
  status: string;
  /** «main» — комплект КБ (одна живая заявка на КБ проекта); «extra» — «Довыдача» сверх выданного комплекта. */
  kind?: "main" | "extra";
  handout_location: string | null;
  /** «Укомплектован», or a kit «Выдать набранное» takes: the place «Отправить на выдачу» offers — the last one used at the kit's site, else «Зона выдачи». */
  handout_place?: string;
  return_location: string | null;
  fully_reserved: boolean;
  /** НЕДОБОР (issueShortText_): what a lot does not close yet. */
  shortfall?: string;
  /** issueProjectOf_: the part of НАЗНАЧЕНИЕ before « · »; "" for a manual request. */
  project?: string;
  /** FF-4 stage dates by the first hit: В РАБОТУ / НАБРАНА / ВЫДАНА / ВОЗВРАЩЕНА / ЗАКРЫТА. */
  at_work?: string | null;
  at_picked?: string | null;
  at_issued?: string | null;
  at_returned?: string | null;
  at_closed?: string | null;
  /** «Выдать на N шт»: штук в КБ (null — комплект выдаётся только целиком), выдано, снято подтверждением перевыпуска,
      «набрано на» (с выданными) и сколько осталось выдать. */
  kb_quantity?: number | null;
  pieces_issued?: number;
  pieces_waived?: number;
  pieces_covered?: number | null;
  pieces_left?: number | null;
  /** «Закрыть остаток»: КБ до закрытия и кто / когда / почему; null — остаток не закрывали. */
  remainder_closed?: { kb_quantity: number; by: string; at: string | null; reason: string } | null;
  /** Сдано цехом (null — производство не прочитано) и «сдано больше, чем выдано» ещё без подтверждения. */
  ready_pieces?: number | null;
  over_reported?: number | null;
  /** Исполнитель производственного задания по КБ (если заявка его несёт) — получатель по умолчанию в окнах выдачи. */
  executor?: FulfillmentReceiver | null;
  /** Когда цех начинает по этой КБ: плановый старт первого задания (null — задание без даты или без задания). */
  /** Заказчик проекта из плана производства (доска, `starts=1`); пусто — проекта нет в плане. */
  customer?: string;
  workshop_start?: { planned_start: string | null; task_id: string; task_number: string } | null;
  /** Каждая выдача заявки в цех: кто получил, когда и сколько штук (portion — частичная). */
  handouts?: FulfillmentHandout[];
  lines: FulfillmentLine[];
}

/** Кто получил выданное: `staff_id` пуст, если сотрудника нет в справочнике. */
/** «Найдено на складе»: позиция проекта по строке КБ — в какой группе и какие партии на полке. */
export interface FulfillmentFoundLot {
  lot_id: string; grn: string; package: string; free: string | number; place: string;
  /** Площадка (ЦАР / ЖУК): «2B4» без неё неоднозначно. */
  warehouse?: string;
  /** «Найдено»: сколько строка возьмёт из партии — ровно это резервирует «Взять отмеченные». */
  take?: string | number;
  /** Чем партия совпала: «exact-name_article», «exact-name_kd», «exact», «fuzzy-…». */
  match?: string;
}
export interface FulfillmentFoundPosition {
  line_id: string; request_id: string; kb: string; article: string; name: string; unit: string; need: string | number;
  group: "found" | "similar" | "absent" | "picked"; lots: FulfillmentFoundLot[];
  /** Чем совпала первая партия строки. */
  match?: string;
  /** Почему «похоже»: «другая единица», «не хватает: есть 10 шт», «похожий артикул». */
  note?: string;
}
/** «Взять отмеченные»: что взято по каждой строке и почему не взято (`refused`, пусто — взято). */
export interface FulfillmentTakeLine {
  request_id: string; line_id: string; kb: string; name: string; unit: string; taken: string; short: string; grns: string[]; refused: string;
}
export interface FulfillmentTakeResult { message: string; taken: number; partly?: number; lines: FulfillmentTakeLine[]; requests: FulfillmentRequest[] }
/** Строка для «Взять отмеченные»; `lots` — партии, закреплённые сканом (сервер берёт их первыми, если они точные для строки). */
export interface FulfillmentTakeRequestLine { request_id: string; line_id: string; lots?: Array<{ lot_id: string; quantity?: string }> }
/** Позиция «на весь заказ» (владелец 10.12.2026): одинаковые артикул, наименование и единица во всех КБ одной строкой.
    `take` — сколько резервирует одно «Взять», КБ по порядку (`kbs[].take` — кому); `short` — взять можно, но не всем. */
export interface FulfillmentFoundItem {
  key: string; article: string; name: string; unit: string;
  need: string; taken: string; waiting: string; take: string;
  group: "found" | "short" | "similar" | "absent" | "picked";
  /** similar — почему «похоже»; short — «не хватает: КБ4 — 50 м, КБ5 — 120 м». */
  note: string; match: string;
  kbs: Array<{ request_id: string; kb: string; need: string; taken: string; waiting: string; take: string }>;
  lots: FulfillmentFoundLot[];
  /** Ждущие строки КБ по порядку и взятые строки (для «Снять резерв» по КБ и ГРН). */
  line_ids: string[]; picked_ids?: string[];
  /** «Набрано» (владелец 17.12.2026): артикулы взятых партий из базы, без повторов; `substitute` — не артикул КД. */
  picked_articles?: string[]; substitute?: boolean;
  /** Сервер (`pick_relation`): same — то же написанное иначе; refined — уточнение артикула; unsure — сравнить не удалось;
      replaced — замена (`substitute`). */
  picked_relation?: "" | "same" | "refined" | "unsure" | "replaced";
}
/** «Взять» позиции на весь заказ: `lot_id` — выбранная («Выбрать…», `only_lot`) или отсканированная партия — первой. */
export interface FulfillmentTakeItem { article: string; name: string; unit: string; lot_id?: string; only_lot?: boolean }
export interface FulfillmentTakeItemsResult {
  message: string;
  /** Повтор с тем же ключом: первый результат, ничего не записано. */
  replayed?: boolean;
  items: Array<{ name: string; unit: string; taken: string; short: Array<{ kb: string; quantity: string }> }>;
  requests: FulfillmentRequest[];
}
export interface FulfillmentFound {
  project: string;
  positions: FulfillmentFoundPosition[];
  /** Окно проекта: позиции одной строкой по всем КБ. */
  items?: FulfillmentFoundItem[];
  counts: { found: number; similar: number; absent: number; picked: number; total: number };
}
/** Результат «Скан ГРН»: что поставлено в резерв и чего КБ ещё ждёт; bindings/versions нужны для «отменить». */
export interface FulfillmentScanResult {
  message: string; lot_id: string; grn: string; package: string; article: string; name?: string; request_id?: string; line_id?: string;
  /** Проект, куда встала партия — для «отменить скан». */
  project?: string; kb: string; reserved: string | number;
  remaining: string | number; waiting_kb: string | null; waiting_kb_need: string | number | null; unit: string;
  /** Привязки скана — для показа; «отменить» шлёт только `scan_id` и версии, взятое сервер читает из записи скана. */
  bindings: unknown[]; versions: Record<string, number>;
  /** Id записи скана на сервере — по нему идёт «отменить скан». */
  scan_id?: string | null;
}
/** «На складе найдено» по проектам доски: счётчики групп и найденные строки (карточка считает свои). */
export interface FulfillmentFoundBrief {
  counts: FulfillmentFound["counts"];
  found: Array<{ line_id: string; request_id: string }>;
}

export interface FulfillmentReceiver { staff_id?: string | null; name: string }

export interface FulfillmentHandout {
  seq: number;
  kind: "whole" | "picked" | "portion" | "extra";
  pieces: number | null;
  issued_at: string;
  issued_by: string;
  receiver: { staff_id: string | null; name: string };
}

/** Что заберёт «Выдать на N шт»: по строке — количество, ГРН и партия (округляет сервер). */
export interface FulfillmentPortionPreview {
  id: string;
  version: number;
  pieces: number;
  kb_quantity: number;
  pieces_issued: number;
  pieces_covered: number;
  pieces_after: number;
  lines: Array<{
    line_id: string; article: string; name: string; unit: string; quantity: string; off_book: boolean;
    grn: string | null; package: string | null; storage_location: string | null;
  }>;
}

/** Резерв, который вернула операция на склад. */
export interface FulfillmentReleased { line_id: string; lot_id: string; grn: string; name: string; unit: string; quantity: string }

/** Rack layout for the handout address (SUPPLYMAP issueCardResp_ `places.config`). */
export interface FulfillmentPlaces {
  racks: number;
  shelves: number;
  per_rack: Record<string, number>;
  slots: string;
}

export interface FulfillmentPlace {
  rack: string;
  shelf: string;
  num: string;
  slot: string;
}

/** Issue.gs issueCalcMatch_: one ЗКП position of the calculation matched against the warehouse. */
export interface FulfillmentCalcLine {
  name: string;
  qty: string;
  unit: string;
  found: boolean;
  short: string;
  picks: Array<{
    lot_id: string;
    warehouse: string;
    grn: string;
    package: string;
    article: string;
    name: string;
    unit: string;
    storage_location: string;
    qty: string;
    /** The part taken from the project's own «Со склада» reserve (absent when none). */
    reserved?: string;
  }>;
}

export interface FulfillmentDraftLine {
  article: string;
  name: string;
  unit: string;
  requirement: string;
  /** The picked warehouse lot (IssueForm FIFO pick); reserved when the request is created. */
  lot_id?: string;
}

export interface ProductionOperator {
  id: string;
  name: string;
  site: string;
  department?: string;
}

/** Откуда карточка операции ЭТК (`position` — номер в ЭТК): template / edited / snapshot и дата шаблона или правки. */
export interface EtkCardVersion { position: number; source: string; changed_at: string }

export interface ProductionOperation {
  id: string;
  position: number;
  code: string;
  stage: string;
  description: string;
  seconds_per_unit: string;
  setup_seconds: string;
  norm_seconds: number;
  operator_ids: string[];
  planned_start: string | null;
  planned_finish: string | null;
  assigned_by: string | null;
  // Доли по людям: штуки (null — вся операция бригадой), своё окно, факт «взял»/«закончил».
  shares?: ProductionShare[];
  my_share?: ProductionShare | null;
  fact?: { good: string; defect: string; processed: string };
  /** Сколько операция может сделать, если брак выше по графу не вернётся (не больше `required_quantity`); `lost` —
   *  штуки, ушедшие в брак выше (решает мастер). Нет поля — старый ответ: достижимое = нужное. */
  reachable_quantity?: string;
  lost?: string;
  state?: "не начата" | "в работе" | "выполнена";
  wip?: { ok: string; closed: string };
  first?: boolean;
  mates?: string[];
  /** Готовность входов для монтажника («Мои задания») и сколько штук ему осталось сдать. */
  readiness?: ProductionReadiness;
  remaining?: string;
  /** «Факт / норма» сданного исполнителем по журналу времени: факт без пауз, норма на сданные штуки. */
  time_fact?: { actual_seconds: number; norm_seconds: number; percent: number | null; finishes: number } | null;
  /** «Мои задания»: откуда карточки операций ЭТК этой операции сейчас (`live`) и на первом «Начать» (`started`;
   *  null — ещё не начинали). Записанное на начале не меняется. */
  etk_cards?: { live: EtkCardVersion[]; started: EtkCardVersion[] | null };
  // Сетевой график: блок схемы, этапы-входы, финальная ли операция (её выход идёт в ОТК и на склад ГП) и сколько
  // штук она сдаёт по заданию (тираж × штук её полуфабриката на изделие; в цепочке — тираж).
  stage_key?: string | null;
  /** Задание по ПФ (13.10): операции ЭТК этого полуфабриката по порядку; пусто или нет — прежняя операция с одной операцией ЭТК. */
  etk_ops?: Array<{ position: number; code: string; stage: string }>;
  inputs?: ProductionOperationInput[];
  final?: boolean;
  required_quantity?: string;
  /** Блок схемы — комплект (`route.blocks[].kit` ревизии, к которой закреплено задание); нет поля — не известно. */
  kit?: boolean;
  /** «Мои задания»: ПФ-источники и ПФ-потребители своей операции в том же задании — кто делает и ход. */
  neighbours?: { sources: ProductionNeighbour[]; consumers: ProductionNeighbour[] };
}

/** Соседний ПФ задания для монтажника: номер ПФ (место в route.blocks), ключ блока, ход и короткие фамилии. */
export interface ProductionNeighbour {
  number: number;
  key: string | null;
  name: string;
  state: "done" | "in_work" | "waiting" | "unassigned";
  done: string;
  required: string;
  /** «Смирнова Е.»; пусто — никто не назначен. */
  people: string[];
  kit?: boolean;
}

export interface ProductionReadyBox {
  id: string;
  number: string | null;
  /** Код с коробки «180К.11·КБ1·13.10·Б07·3»; null — коробка до 13.10.2026. */
  code?: string | null;
  /** Доступно в коробке, шт. */
  quantity: string;
  operation_position: number;
  stage: string;
}

export interface ProductionReadiness {
  state: "ready" | "assembly" | "waiting_master" | "waiting_stage" | "done";
  text: string;
  /** Подтверждённые мастером коробки этого ПЗ, которые можно взять на вход. */
  boxes: ProductionReadyBox[];
  /** Готово: сколько штук этой операции дают коробки входов (у сборки — по самому бедному входу). */
  available?: string;
  /** Ждёт: номер этапа-входа, сколько он сдал и сколько должен сдать. */
  source_position?: number | null;
  handed?: string;
  need?: string;
  /** «3 шт ушли в брак на этапе 1 — решает мастер»: только когда операция из-за брака выше сделает меньше нужного. */
  losses?: string;
}

export interface ProductionOperationInput {
  operation_id: string;
  /** Номер этапа-входа. */
  position: number | null;
  /** Штук полуфабриката входа на одно изделие этой операции. */
  per_unit: string;
  /** Передаточная партия ребра; null — партия задания. */
  transfer_batch: string | null;
  /** Название этапа-входа, если сервер его прислал; иначе его берут из операций задания. */
  stage?: string;
}

export interface ProductionShare {
  operator_id: string;
  quantity: number | null;
  planned_start: string | null;
  planned_finish: string | null;
  started_at: string | null;
  finished_at: string | null;
  /** Сдано по доле (годные + брак, штуки операции); есть в списке заданий. */
  output?: string;
}

/** «Загрузка»: КБ проекта — осталось по ЭТК × (тираж − сделано). */
export interface WorkloadKb {
  index: string;
  name: string;
  run: number | null;
  done: number;
  /** «сдано цехом» / «принято складом» / «отгружено»; пусто — фактов нет. */
  done_source: string;
  remaining: number;
  hours: number;
  unit_hours: number;
  unknown_operations?: number;
  site: string;
  site_note: string;
  by_kind: Record<string, number>;
}

export interface WorkloadProject {
  project: string;
  customer: string;
  deadline: string | null;
  /** Выданная ЭТК проекта, которого нет в реестре «Проекты» (и в листе): часы в расчёте, строка помечена. */
  outside_registry?: boolean;
  hours: number;
  unknown_operations?: number;
  by_site: Record<string, number>;
  by_kind: Record<string, number>;
  ready: string | null;
  /** «в срок» / «риск» / «не успевает» / «без срока». */
  status: string;
  slack_days: number | null;
  order: number;
  kbs: WorkloadKb[];
}

export interface WorkloadWeekSite {
  capacity: number;
  demand: number;
  planned: number;
  kinds: Record<string, number>;
}

export interface ShopWorkload {
  today: string;
  horizon_to: string;
  shift_hours: number;
  sites: string[];
  unassigned: string;
  shop: string;
  kinds: string[];
  people: Record<string, number>;
  projects: WorkloadProject[];
  weeks: Array<{ start: string; end: string; sites: Record<string, WorkloadWeekSite> }>;
  bottlenecks: Array<{ site: string; start: string; demand: number; capacity: number; kinds: Array<[string, number]> }>;
  no_run: string[];
  /** Открытые проекты листа «Загрузка цеха» без выданной ЭТК — часов у них нет. */
  no_etk?: string[];
  /** Проекты с выданной ЭТК, которых нет в реестре «Проекты» (и в листе): их часы в расчёте, сами они названы отдельно. */
  outside?: Array<{ project: string; hours: number; unknown_operations?: number }>;
}

export interface ProductionLaunchable {
  techcard_id: string;
  project: string;
  index: string;
  item: string;
  name: string;
  customer: string;
  run: string;
  deadline: string | null;
  launched: number;
  /** Списано ОТК и снова к запуску; остаток — тем же счётом, что предел запуска. Старый ответ без полей. */
  written_off?: number;
  remainder?: number | null;
  operations: number;
}

export interface ProductionAssignPlan {
  start: string | null;
  finish: string | null;
  warnings: string[];
}

export interface ProductionTask {
  id: string;
  number: string;
  version: number;
  created_at: string;
  project: string;
  item: string;
  name: string;
  quantity: number;
  fulfillment_request_id: string | null;
  deadline: string | null;
  status: string;
  launched_by: string;
  handed_to?: string;
  planned_start: string | null;
  planned_finish: string | null;
  assigned: number;
  operations: ProductionOperation[];
  /** План задания (Цель 2): техкарта и ревизия норм, режим передачи, партия, «первые k раньше», команда. */
  techcard_id?: string | null;
  techcard_revision?: number | null;
  flow_mode?: ProductionFlowMode;
  transfer_batch?: number | null;
  early_quantity?: number | null;
  team?: string[];
  /** «Сдано N шт» площадки без отменённых; null — не считалось в этом ответе. */
  delivered?: number | null;
  /** Доска мастера: будущее задание КБ с выданной техкартой (в базе его ещё нет) и версия техкарты для назначения. */
  pending?: boolean;
  techcard_version?: number | null;
}

export type ProductionFlowMode = "sequential" | "parallel" | "mixed";

export interface ProductionDelivery {
  id: string;
  site: string;
  quantity: number;
  delivered_at: string;
  delivered_by: string;
  cancelled_at: string | null;
  cancelled_by: string | null;
}

export interface ProductionFlowStep {
  operation_id: string;
  position: number;
  stage: string;
  code: string;
  people: string;
  operator_ids: string[];
  start: string;
  first_out: string;
  finish: string;
  wait_seconds: number;
}

export interface ProductionFlow {
  task: ProductionTask;
  modes: { value: ProductionFlowMode; name: string }[];
  thresholds: { notice: string; limit: string };
  plan: {
    anchor: string;
    transfer_batch: number;
    first_ready: string;
    first_quantity: number;
    finish: string;
    baseline_finish: string;
    baseline_early_ready: string | null;
    delay_percent: string | null;
    level: "" | "ok" | "notice" | "limit";
    work_seconds: number;
    warnings: string[];
    steps: ProductionFlowStep[];
  };
  deliveries: ProductionDelivery[];
  delivered: number;
  norms: { techcard_id: string | null; revision: number | null; current_revision: number | null; outdated: boolean };
}

export type KbProgressField = "started" | "done" | "qc" | "passed";
export type KbProgressCounts = Record<KbProgressField, number | null>;
export type KbProgressChanges = Partial<Record<KbProgressField, number>>;

export interface KbProgressState {
  project: string;
  kb: string;
  run: number | null;
  counts: KbProgressCounts;
  sequence: number;
  warnings: string[];
  unavailable: string;
  notices?: string[];
}

export interface ProductionPlanEvent {
  id: string;
  project: string;
  occurred_at: string;
  who: string;
  kind: string;
  blocker: string;
  text: string;
  deadline: string | null;
  item_index: string;
  value: string;
  /** Колонка листа «ЗАГРУЗ» у записи «Отметка плана». */
  field?: string;
  from_value?: string;
  reason?: string;
  progress?: { run: number | null; counts: KbProgressCounts };
}

/** Ячейка листа «ЗАГРУЗ»: показанное значение, вычисленное ERP и признак ручной отметки поверх него. */
export interface ProductionPlanSheetCell {
  value: string;
  auto: string;
  manual: boolean;
}

export type ProductionPlanSheetField =
  | "comment" | "status" | "ready" | "in_plan" | "customer_supplied" | "kit_checked" | "kit_present"
  | "zkp" | "kit_arrival" | "tc_ready" | "test_sb" | "kit_picked";

export interface ProductionPlanRow {
  project: string;
  customer: string;
  opened_on: string | null;
  deadline: string | null;
  days_left: number | null;
  /** Рабочих дней до дедлайна: график смены и праздники календаря цеха. */
  work_days_left?: number | null;
  stage: string;
  /** Registry status is terminal (closed/cancelled): the row is dimmed and out of «В работе». */
  terminal: boolean;
  stage_manual: boolean;
  tc_ready?: boolean;
  kit_picked?: boolean;
  tc_manual?: ProjectMarkerManual;
  kit_manual?: ProjectMarkerManual;
  kits: Array<{
    item_index: string;
    status: string;
    manual: boolean;
    tc: boolean;
    kit: boolean;
    progress?: { run: number | null; counts: KbProgressCounts; warnings: string[] };
    review: null | { value: string; text: string; who: string; occurred_at: string | null };
  }>;
  supply: null | {
    total: number;
    stock: number;
    transit: number;
    buying: number;
    request: number;
    customer_supplied: number;
    customer_supplied_stock: number;
    eta: string;
  };
  /** Комплектующие: ждём приход / всё на складе / комплект КБ набран; открытые позиции заявок и их приход (ISO). */
  kit_supply?: null | {
    state: "none" | "waiting" | "stock" | "picked";
    open: number;
    eta: string | null;
    overdue: boolean;
    picked_kbs: number;
    kbs: number;
  };
  plan: null | {
    tasks: number;
    assigned: number;
    total: number;
    start: string | null;
    finish: string | null;
  };
  blocker: null | { type: string; text: string; since: string; who: string };
  last: null | { occurred_at: string; who: string; text: string };
  events: ProductionPlanEvent[];
  /** Группа строки листа: на паузе сверху, в работе, готово/отгрузка внизу, закрытые проекты отдельно. */
  group?: "hold" | "active" | "done" | "closed";
  sheet?: Partial<Record<ProductionPlanSheetField, ProductionPlanSheetCell>>;
  /** Календарь проекта: плановые дни работ, кол-во задания в первый день, отметки дней. Даты ISO. */
  calendar?: { work: string[]; starts: Record<string, number>; notes: Record<string, string> };
}

export interface ProductionPlanResult {
  blockers: string[];
  stages: string[];
  review_values: string[];
  shop_statuses?: string[];
  supplied_values?: string[];
  arrival_values?: string[];
  today?: string;
  calendar_from?: string;
  calendar_to?: string;
  rows: ProductionPlanRow[];
}

export interface ProductionAbsence {
  id?: string;
  operator_id: string;
  from_date: string;
  to_date: string;
  kind: string;
  /** Отсутствие по зарегистрированному заявлению: календарь его показывает, но не правит и не сохраняет. */
  leave_request_id?: string | null;
  /** ФИО из справочника сотрудников (у заявления — любой сотрудник, не только монтажник). */
  operator_name?: string | null;
}

export interface ProductionShift {
  weekdays: number[];
  start: string;
  finish: string;
  breaks: [string, string][];
  effective_hours: string;
}

export interface ProductionSkill {
  operator_id: string;
  operation_code: string;
  allowed: boolean;
  stars: number;
  coefficient: string;
}

export interface ProductionScheduleVariant {
  transfer_batch: number;
  first_ready: string;
  start: string;
  finish: string;
  idle_seconds: number;
  warnings: string[];
  operations: Array<{
    operation_id: string;
    position: number;
    operator_ids: string[];
    start: string;
    finish: string;
    automatic: boolean;
  }>;
}

export interface ProductionBox {
  id: string;
  number: string | null;
  /** Код для подписи маркером «180К.11·КБ1·13.10·Б07·3»; null — коробка до 13.10.2026. */
  code: string | null;
  version: number;
  task_id: string;
  operation_id: string;
  item: string;
  operation_position: number;
  operator_id: string;
  quantity: string;
  consumed: string;
  reserved: string;
  rejected: string;
  available: string;
  status: string;
  created_at: string;
  closed_at: string | null;
  closed_by: string | null;
  confirmed_at: string | null;
  confirmed_by: string | null;
  return_reason: string;
  qc_inspected?: boolean;
  /** КБ коробки уехала целиком (отгружено ≥ заказано) — в «Очередь ОТК» не идёт. */
  kb_shipped?: boolean;
}

export interface ProductionWorkSession {
  id: string;
  cutting_group_id?: string | null;
  task_id: string;
  operation_id: string;
  operator_id: string;
  /** Имя того, кто ведёт сессию (сессия группы резки: «Группу ведёт …»). */
  operator_name?: string;
  started_at: string;
  status: string;
  pause_started_at: string | null;
  pause_seconds: number;
  /** Сколько штук можно сдать из взятых входных коробок; нет входов — null. */
  input_limit?: string | null;
  /** Коды взятых входных коробок (полоса «Сейчас»). */
  input_boxes?: string[];
  /** До конца смены исполнителя по календарю цеха не меньше 30 минут: «Продолжаю эту работу» включено само. */
  in_shift?: boolean;
}

export interface ProductionMaterialSource {
  fulfillment_line_id: string;
  article: string;
  name: string;
  unit: string;
  grn: string;
  package: string;
  issued: string;
  consumed: string;
  reserved: string;
  available: string;
}

export interface ProductionDefect {
  id: string;
  number: string;
  version: number;
  created_at: string;
  output_id: string;
  source_box_id: string;
  task_id: string;
  operation_id: string;
  operator_id: string;
  quantity: string;
  character: string;
  description: string;
  status: string;
  replaced_by_output_id: string | null;
}

export interface ProductionOutput {
  id: string;
  good_quantity: string;
  defect_quantity: string;
  finished_at: string;
  correction_of_id: string | null;
}

export interface WorkCall {
  onBehalfOf?: string;
  key?: string;
}

function behalfQuery(onBehalfOf: string | undefined): string {
  return onBehalfOf ? `?on_behalf_of=${encodeURIComponent(onBehalfOf)}` : "";
}

function replayHeaders(key: string | undefined): Record<string, string> | undefined {
  return key ? { "Idempotency-Key": key } : undefined;
}

export interface CorrectBoxInput {
  output_id: string;
  good_quantity: string;
  defect_quantity: string;
  defect_character: string;
  defect_description: string;
  /** Исправление вверх сверх входных коробок подтверждено (сервер без него отказывает с тем, что в коробках сейчас). */
  over_inputs?: boolean;
}

export interface VswrTracePoint { mhz: number; vswr: number }
export interface VswrMeasurement {
  id: string;
  serial_number: string;
  attempt: number;
  band_mhz: [number | null, number | null];
  max_vswr: number | null;
  max_vswr_mhz: number | null;
  norm: unknown;
  norm_vswr_max: number | null;
  /** «border» — «на границе допуска», только у замеров до 04.12.2026; новые решает один замер (≤ норма + U — pass). */
  verdict: "pass" | "fail" | "border" | "held";
  verdict_name: string;
  /** «Годно» через переход без подтверждённых данных — ждёт подтверждения контролёра ОТК (СТО ФРАК-002); тогда
   *  `verdict` — «held»: ни приёмки, ни паспорта. */
  awaits_confirmation?: boolean;
  verdict_manual: boolean;
  verdict_reason: string;
  /** Решение сервера по СТО ФРАК-002-2026 п. 13.3: ≤ норма + U — pass, выше — fail; «border» — замеры до 04.12.2026. */
  decision?: { status: "pass" | "fail" | "border" | "held"; uncertainty: number | null; text: string };
  /** Замер «на границе», который этот замер повторяет; у решившего повтор — все подключения повтора. */
  repeat_of?: string | null;
  /** Причина повторного измерения (СТО ФРАК-002 п. 12.4.1, 0258); null — первая попытка, решение, перемер старой серии. */
  remeasure_reason?: string | null;
  repeat_set?: Array<{ attempt: number; max_vswr: number; max_vswr_mhz: number; uncertainty: number }>;
  /** Разброс повторных подключений (наибольший минус наименьший из пиков КСВН подключений); null — одно подключение. */
  vswr_spread?: number | null;
  inspector: { id: string; name: string };
  measured_at: string;
  file_name: string;
  points: number;
  file_meta: { capture_settings?: VnaCaptureSettings; capture_warnings?: string[]; [key: string]: unknown };
  trace?: VswrTracePoint[];
}
export interface VswrNorm {
  status: "ok" | "undefined";
  reason: string;
  vswr_max: number | null;
  band_mhz: [number | null, number | null] | null;
  s21_db?: number | null;
  length_m?: number | null;
  source?: string | null;
  basis?: string;
  /** При норме заказчика (`source: "customer"`) — справочная норма по комплектующим. */
  components?: { status: "ok" | "undefined"; reason: string; vswr_max: number | null; band_mhz: [number | null, number | null] | null } | null;
  /** Карточка задания (ВАЦ, 02.12.2026): кабель, разъёмы сторон и норма затухания по ЭТК. */
  cable?: string | null;
  ends?: Array<{ side: string; article: string; vswr_text?: string | null; vswr?: number | null; max_ghz?: number | null }>;
  loss?: { status: string; loss_max_db: number | null } | null;
}
/** «Контроль КСВН» ЭТК задания: каждое изделие, выборочно 1 из `every` (первое и каждое N-е) или без проверки. */
export interface VswrControl { mode: "all" | "sample" | "none"; every: number | null }
/** Строка выбора задания в «Замерах КСВН»: только задания, чья ЭТК — коаксиальная сборка. */
export interface VswrTaskListItem {
  id: string;
  number: string;
  name: string;
  /** КБ задания («КБ1»). */
  item: string;
  project?: string;
  quantity: number;
  status: string;
  /** Ревизия ЭТК, на которой запущено задание. */
  etk_revision?: number | null;
  norm: { status: "ok" | "undefined"; vswr_max: number | null; source: string | null; band_mhz?: [number | null, number | null] | null };
  control: VswrControl;
  /** Требуемые замеры партии, сколько замерено; брак и наибольший КСВН — по последним замерам изделий. */
  required: { total: number; measured: number; failed?: number; max_vswr?: number | null };
}
/** Окно ОТК коробки: проверки из шагов «Контроль» ЭТК и СТО ФРАК-001, СИ из реестра, замеры КСВН, причины брака по СТО. */
export interface QcCheck {
  kind: "visual" | "dimensions" | "vswr" | "continuity";
  title: string;
  /** Методика: «СТО ФРАК-001-2026, разд. 4.1, 4.2». */
  method: string;
  tools: string[];
  items: Array<{ operation: string; text: string; tolerance: string }>;
  /** Только у КСВН: false — ЭТК контроль не требует. */
  required?: boolean;
}
export interface QcPlan {
  task: { id: string; number: string; project: string; item: string; name: string; quantity: number };
  etk: { item_index: string; product_name: string; revision: number | null; current_revision: number | null };
  checks: QcCheck[];
  instruments: Array<{ id: string; inventory_number: string; name: string; purpose: string }>;
  missing_instruments: Array<{ tool: string; purpose: string }>;
  vswr: {
    mode: VswrControl["mode"]; every: number | null; total: number; measured: number; failed: number;
    max_vswr: number | null; norm_vswr_max: number | null; band_mhz: [number | null, number | null] | null;
    norm_status: "ok" | "undefined"; norm_reason: string;
    units: Array<{ position: number; serial_number: string; factory_number?: string | null; verdict: "pass" | "fail"; verdict_name: string; max_vswr: number | null; instrument_id: string;
      /** «нужен новый замер после доработки»: замер изделия не в счёт, паспорта по нему нет; нет ключа — в счёт. */
      vswr_gap?: string;
      /** Выдаст ли сервер паспорт изделия сейчас; нет ключа — паспорт не предлагаем. */
      passport_available?: boolean }>;
  } | null;
  defects: Array<{ code: string; section: string; designation?: string; defect: string; criterion: string; class: string }>;
  sto: { designation: string; revision: string; title: string };
}
export interface VswrSerialRow {
  position: number;
  serial_id: string;
  serial_number: string;
  /** Заводской номер FRX.<проект>.<изделие>.<k>; null — ещё не выдан. */
  factory_number?: string | null;
  status: string;
  attempts: number;
  /** Изделие входит в требуемые замеры (выборка 1 из N — первое и каждое N-е). */
  in_sample: boolean;
  latest: VswrMeasurement | null;
  /** «нужен новый замер после доработки»: замер был до доработки — не в счёт; "" или нет ключа — в счёт. */
  vswr_gap?: string;
  /** Выдаст ли сервер паспорт изделия сейчас; нет ключа — паспорт не предлагаем. */
  passport_available?: boolean;
}
export interface VswrTaskOverview {
  task: { id: string; number: string; name: string; quantity: number; project?: string; item?: string; version?: number; status?: string };
  etk?: { item_index: string; revision: number | null; current_revision: number | null };
  norm: VswrNorm;
  control: VswrControl;
  /** «Контроль ОТК» ЭТК: на стенд ВАЦ предлагаются только изделия `in_sample`. */
  otk_control?: { mode: "all" | "batch" | "sample" | "none"; every: number | null; text: string; escalated: boolean; escalation_reason: string };
  /** Требуемые замеры по всей партии задания и сколько из них замерено. */
  required: { total: number; measured: number };
  serials: VswrSerialRow[];
}
/** Проверка замера до записи: ровно то, что запишет «Загрузить замер» (готовность — худшее из КСВН и затухания). */
export interface VswrPreview {
  serial_id: string; attempt: number; band_mhz: [number | null, number | null]; max_vswr: number; max_vswr_mhz: number; norm_vswr_max: number | null;
  verdict: "pass" | "fail" | "border" | "held"; verdict_name: string; awaits_confirmation: boolean; verdict_reason: string; file_name: string;
}
export interface VswrUploadPayload {
  task_id: string;
  position: number;
  /** Причина повторного измерения (12.4.1): обязательна со второй попытки изделия. */
  remeasure_reason?: string;
  instrument_id: string;
  file_name: string;
  file_base64: string;
  capture_settings?: VnaCaptureSettings;
  capture_job_id?: string;
  band_from_mhz?: number | null;
  band_to_mhz?: number | null;
  verdict?: "pass" | "fail";
  reason?: string;
}
export interface PassportInstrument {
  name: string;
  instrument_type: string;
  inventory_number: string;
  verification_number: string | null;
  verified_at: string | null;
  verification_due: string | null;
}
export interface PassportCheck {
  kind: string;
  title: string;
  verdict: string;
  verdict_name: string;
  measurement?: VswrMeasurement;
  instrument: PassportInstrument | null;
  attempts: number;
  inspector: { id: string; name: string };
  inspected_at: string;
}
export interface PassportEnd { side: string | null; article: string | null; vswr_text: string | null; vswr: number | null; max_ghz: number | null }
export interface CableAssemblyPassport {
  product: {
    task_number: string; project: string; item: string; name: string; serial_number: string | null; position: number;
    /** Заводской номер FRX.<проект>.<изделие>.<k>; null — не выдан (паспорт печатает подсказку). */
    factory_number?: string | null;
    cable: { name: string | null; loss_db_m: number | null; standard?: string | null }; length_m: number | null; ends: PassportEnd[];
  };
  etk: { techcard_id: string | null; item_index: string; product_name: string; revision: number | null };
  norm: VswrNorm & { basis: string };
  checks: PassportCheck[];
  control?: VswrControl;
  /** Изделие вне выборки «1 из N» без своего замера: выборка партии с последними вердиктами. */
  vswr_sample?: { every: number; units: Array<{ position: number; serial_number: string | null; factory_number?: string | null; verdict: string | null; verdict_name: string | null; max_vswr: number | null;
    /** 03.12.2026: образец измерен до предела стенда — «Выше 18 ГГц не проверяется — предел стенда». */
    stand_note?: string }> } | null;
  verdict: string | null;
  inspector: { id: string; name: string } | null;
  inspected_at: string | null;
  /** «Паспорт качества» (форма без чертежа, 01.12): шапка и строки разделов; строк без данных сервер не даёт. */
  certificate?: PassportCertificate | null;
  /** Выдаётся ли паспорт (сервер: принято ОТК, действующий годный замер); false или нет ключа — лист не печатается. */
  passport_available?: boolean;
  /** Почему не выдаётся: ЭТК не прочитана, нет годного замера; `archived.reason` — у изделия с выданным раньше паспортом. */
  etk_unread?: string;
  withheld?: string | unknown[] | null;
  refused?: unknown;
  archived?: { reason?: string } | null;
  /** Адрес электронного паспорта (QR листа); публичный адрес ERP или ключ не заданы — пусто. */
  public_url?: string;
  /** Сборка из базы без задания (стенд ВАЦ): номер паспорта «дата-короткий номер», без заводского № и номера заказа. */
  adhoc?: { number: string; /** Выдан (закреплён заводской №): кто и когда. */ issued?: { at: string; by: string } | null;
    /** Просмотр до выдачи: лист помечен «ПРОСМОТР», номер не закреплён. */ preview?: boolean;
    /** «без поправки на переход ВО.047» и кто задал ручную цепочку. */ note?: string | null; chain_set_by?: string | null } | null;
}

/** «Производство» → «Паспорта»: строка на проект. */
export interface PassportProject { project: string; customer: string | null; items: number; passports: number; issued: number; last_issued: string | null; numbers?: string[] }
export type PassportItemStatus = "issued" | "ready" | "rejected" | "rework" | "border" | "unmeasured" | "no_number" | "not_accepted" | "accepted_open_box" | "held" | "etk_unread";
export interface PassportItem {
  factory_number: string | null; status: PassportItemStatus; reason: string; issued_at: string | null; issued_local?: string | null; version: number | null;
  measured_on: string | null; public_url: string; pdf_url: string;
  /** Статус `border` (старый «на границе», до 04.12.2026): разрешён ли новый замер или перемер ждёт решения контролёра. */
  border_state?: "open" | "awaiting_controller" | null;
  /** Можно перевыпустить: у пользователя право ОТК на правку, последняя версия архива — по нынешнему замеру. */
  reissuable?: boolean;
}
export interface PassportProjectCard {
  project: string; customer: string | null; items: number; passports: number;
  kbs: Array<{ item: string; name: string; items: PassportItem[]; batches?: PassportBatch[] }>;
}
/** Паспорт на партию (выборочный контроль ОТК, 03.12): одна строка на задание вместо строк изделий. */
export interface PassportBatch {
  task_id: string; item: string; name: string; number: string; quantity: number; task_quantity: number; numbers: string;
  status: "issued" | "ready" | "not_accepted"; reason: string; version: number | null; issued_at: string | null; issued_local?: string | null; pdf_url: string; public_url: string; reissuable?: boolean;
}
export interface PassportRow { label: string; value: string }
export interface PassportCertificate {
  issued_on: string;
  made_on: string | null;
  made_on_source: "task" | "measurement" | null;
  customer: string | null;
  order_number: string;
  quantity: number;
  parameters: PassportRow[];
  mechanical: PassportRow[];
  climatic: PassportRow[];
  electrical: PassportRow[];
}

export type InstrumentKind = "Средство измерений" | "Принадлежность" | "Средство контроля";
/** Категория реестра (0240): СИ — поверка, ИО — аттестация (в тех же полях), ВО — без поверки. */
export type InstrumentCategory = "СИ" | "ИО" | "ВО";
export type InstrumentStatus = "Действует" | "Не используется" | "Поверка не подтверждена";
export type InstrumentFileKind = "Паспорт" | "Свидетельство о поверке" | "Руководство" | "Прочее";

export interface InstrumentFile {
  id: string;
  kind: InstrumentFileKind;
  file_name: string;
  size: number;
  uploaded_at: string;
  uploaded_by_name: string;
  /** Эталонная кривая СИ: с ней еженедельно сравнивают контрольную меру (СТО ФРАК-002-2026, разд. 14). */
  is_reference?: boolean;
  /** false: запись журнала (замер ВАЦ) или эталонная кривая — удалять нельзя (СТО ФРАК-002-2026, 15.4). */
  deletable?: boolean;
}

/** Своя этикетка прибора (ВАЦ, АКМ, набор мер): у остальных `forms` пуст — печатается общая. */
export interface InstrumentLabelForm { form: "card" | "lid"; title: string; width_mm: number; height_mm: number }
export interface InstrumentLabelForms {
  forms: InstrumentLabelForm[];
  /** Рулон принтера склада по действующим настройкам печати; null — прежний сервер, настройки не сохраняли. */
  roll: { width_mm: number; height_mm: number } | null;
  tags: { text: string; png_b64: string }[];
  /** Почему бирок нет, хотя состав набора известен. */
  tags_problem?: string;
  /** Почему нет листа в крышку, хотя состав набора известен. */
  lid_problem?: string;
}
export interface LabelSize { width_mm: number; height_mm: number }
/** Размеры для печати списка: рулон из действующих настроек (null — прежний сервер), общая этикетка и приборы со своей. */
export interface InstrumentLabelSizes { roll: LabelSize | null; shared: LabelSize; own: Record<string, LabelSize> }

export interface ProductionInstrument {
  id: string;
  legacy_unit_id?: string | null;
  custom_fields?: Record<string, string>;
  article?: string;
  notes?: string;
  measurement_category?: string;
  version: number;
  inventory_number: string;
  name: string;
  instrument_type: string;
  kind: InstrumentKind;
  /** Сервер отдаёт всегда; в старых снимках и тестовых данных её может не быть — тогда по виду (`instrumentCategory`). */
  category?: InstrumentCategory;
  vna_app?: "" | "S2VNA" | "Arinst VL" | null;
  parent_id: string | null;
  serial_number: string;
  manufacturer: string;
  suggested_serial_number?: string | null;
  doc_designation: string;
  quantity: string | number;
  storage_location: string;
  warehouse_grn: string;
  warehouse_writeoff_id?: string | null;
  verification_number: string | null;
  verified_at: string | null;
  verification_due: string | null;
  status: InstrumentStatus;
  /** Срок по дате, как его считает сервер (дата цеха, «до» включительно); нет срока — null/нет поля. */
  validity?: "valid" | "soon" | "expired" | null;
  /** Статус для списка: у действующего — «Просрочена» / «До 30 дней» по дате; прочие состояния — как хранятся. */
  display_status?: string;
  /** Ресурс сочленений по худшей стороне; нет счётчика — null. */
  mating_status?: MatingStatus | null;
  files: InstrumentFile[];
}

export type InstrumentInput = Omit<ProductionInstrument, "id" | "version" | "files" | "warehouse_writeoff_id" | "suggested_serial_number" | "legacy_unit_id">;

export interface ReferenceInstrumentsResult {
  instruments: ProductionInstrument[];
  count: number;
  quantity: string | number;
  custom_columns: string[];
  can_edit_identity: boolean;
  can_edit_custom: boolean;
}

export interface InstrumentHistory {
  instrument_id: string;
  events: Array<{
    id: string;
    aggregate_id: string;
    event_type: string;
    actor_name: string;
    occurred_at: string;
    details: Record<string, unknown>;
  }>;
}
export interface RfInterface {
  series: string;
  body: string;
  center: string;
  impedance_ohm: number | null;
  f_max_ghz: number | null;
  f_confirmed: boolean;
  f_source: string;
}
export interface InstrumentRfDetails {
  version: number;
  interfaces: RfInterface[];
  role: string;
  confirmed: boolean;
  source: string;
  f_min_ghz: number | null;
  max_points: number | null;
  kit_definition: string;
  mating_resource?: number | null;
}
export type MatingStatus = "unknown" | "ok" | "warning" | "exhausted";
export interface InstrumentMatingEnd {
  end: "A" | "B";
  total: number;
  version: number;
  percent_used: number | null;
  status: MatingStatus;
  initial_recorded: boolean;
  can_initialize: boolean;
}
export interface InstrumentMatingEvent {
  id: string;
  instrument_id: string;
  end: "A" | "B";
  delta: number;
  total_after: number;
  kind: "measurement" | "calibration" | "manual" | "initial" | "correction";
  note: string;
  source: string | null;
  actor: string;
  created_at: string;
}
export interface InstrumentMatingsSnapshot {
  instrument_id: string;
  resource: number | null;
  status: MatingStatus;
  has_connectors: boolean;
  ends: InstrumentMatingEnd[];
  events: InstrumentMatingEvent[];
  /** Следующий контроль: 12 мес. или 100 сочленений с последнего замера, что раньше; null — замера нет. */
  control?: InstrumentControl | null;
}
export interface InstrumentControl {
  measured_on: string;
  due_on: string | null;
  matings_since: number | null;
  matings_left: number | null;
  overdue: boolean;
  /** Готовая строка сервера: «следующий контроль до 16.11.2027 или ещё 87 сочленений из 100 — что раньше». */
  line: string;
}
export interface InstrumentMatingInput {
  end: "A" | "B";
  delta: number;
  kind: "manual" | "initial" | "correction";
  note: string;
  version?: number;
}
export const instrumentMatingsApi = {
  get: (id: string) => api<InstrumentMatingsSnapshot>(`/api/production/instruments/${encodeURIComponent(id)}/matings`),
  append: (id: string, input: InstrumentMatingInput) => api<InstrumentMatingsSnapshot>(`/api/production/instruments/${encodeURIComponent(id)}/matings`, {
    method: "POST", body: JSON.stringify(input),
  }),
};
export type VnaCheckKind = "session" | "flex" | "control_standard" | "kit_standards";
export type VnaDueStatus = "ok" | "overdue" | "never" | "failed";
export interface VnaCheckDue {
  kind: "control_standard" | "kit_standards";
  label: string;
  last_at: string | null;
  last_passed: boolean | null;
  due_at: string | null;
  status: VnaDueStatus;
  status_label: string;
  /** Самая последняя проверка вида аннулирована: `last_at` — у той, что действует. Прежний сервер поля не присылает. */
  annulled?: boolean;
}
export interface VnaCheckRecord {
  id: string;
  kind: VnaCheckKind;
  kind_label: string;
  passed: boolean;
  performed_at: string;
  recorded_at: string;
  source: string;
  operator: string;
  actor: string;
  calibration_id: string;
  acm_serial: string;
  profile: string;
  vna_temperature_c: number | null;
  acm_temperature_c: number | null;
  confidence_passed: boolean | null;
  confidence_tx_dev_db: number | null;
  confidence_rx_dev_db: number | null;
  load_p1_vswr: number | null;
  load_p2_vswr: number | null;
  standard_inventory: string | null;
  reference: string;
  vswr_dev: number | null;
  vswr_limit: number | null;
  s21_dev_db: number | null;
  s21_limit_db: number | null;
  kit_ratio: number | null;
  note: string;
  /** Кто, когда и почему аннулировал непройденную проверку; пройденной она не становится. */
  annulment?: { by: string; at: string; reason: string } | null;
  /** Проверка держит замеры ВАЦ, и этому человеку есть что с ней сделать или у кого просить. `lifts` — после аннулирования замеры
   *  пойдут; нет — за ней стоит ещё одна непройденная. */
  annul?: { allowed: boolean; refusal: string; lifts: boolean } | null;
}
export interface VnaChecksSnapshot {
  instrument_id: string;
  applicable: boolean;
  due: VnaCheckDue[];
  records: VnaCheckRecord[];
}
export const vnaChecksApi = {
  get: (id: string) => api<VnaChecksSnapshot>(`/api/production/instruments/${encodeURIComponent(id)}/vna-checks`),
  annul: (id: string, checkId: string, reason: string) => api<VnaChecksSnapshot>(
    `/api/production/instruments/${encodeURIComponent(id)}/vna-checks/${encodeURIComponent(checkId)}/annulment`,
    { method: "POST", body: JSON.stringify({ reason }) }),
};
/** «Допущен с отклонением» (0227): the measured range, the owner's concession and the worst points inside fmax. */
export type InstrumentConcessionState = {
  can_grant: boolean;
  margin: number;
  orientation: string;
  orientation_mark: boolean;
  ports: string;
  measured: { file_id: string; measured_on: string; connections: number; range_line: string; applicable_ghz: number | null;
    top_ghz: number; norm: string;
    /** Разброс худших КСВН повторных подключений; null — подключение одно. */
    vswr_spread?: number | null;
    /** Сетка этикетки: полосы в пределах применения, круглые пределы (null — «>2») и норма КСВН на границе полосы. */
    bands?: InstrumentBand[] } | null;
  active: { id: string; fmax_ghz: number; line: string; label_line: string; granted_at: string; granted_by: string;
    current: boolean } | null;
  preview: { fmax_ghz: number; allowed: boolean; refusal: string; worst_vswr?: number; worst_vswr_ghz?: number;
    norm_at_worst?: number | null; excess?: number; excess_ghz?: number; excess_value?: number; excess_norm?: number;
    max_loss_db?: number; max_loss_ghz?: number; line?: string } | null;
  unrecorded: { measured_on: string; range_line: string } | null;
  /** «Замеры на ВАЦ»: каждый `.s2p` карточки, новые сверху, с тем, что о нём знает стенд. */
  measurements?: InstrumentMeasurement[];
  /** Эталонная кривая: отмеченный файл, иначе (`auto`) — последний замер, не признанный негодным. */
  reference?: { file_id: string; auto: boolean } | null;
};
export interface InstrumentBand { stop_ghz: number; vswr: number | null; loss_db: number | null; norm_vswr: number | null }
export interface InstrumentMeasurement {
  file_id: string;
  vna: string;
  verdict: "pass" | "fail" | "border" | "not_judged" | null;
  worst_vswr: number | null;
  worst_mhz: number | null;
}
export const instrumentConcessionApi = {
  get: (id: string, fmaxGhz?: number) => api<InstrumentConcessionState>(
    `/api/production/instruments/${encodeURIComponent(id)}/concession${fmaxGhz ? `?fmax_ghz=${fmaxGhz}` : ""}`),
  grant: (id: string, fmaxGhz: number) => api<InstrumentConcessionState>(`/api/production/instruments/${encodeURIComponent(id)}/concession`, {
    method: "POST", body: JSON.stringify({ fmax_ghz: fmaxGhz }),
  }),
  withdraw: (id: string) => api<InstrumentConcessionState>(`/api/production/instruments/${encodeURIComponent(id)}/concession/withdraw`, {
    method: "POST", body: "{}",
  }),
};
export const rfInterfacesApi = {
  get: (id: string) => api<{ rf: InstrumentRfDetails }>(`/api/production/instruments/${encodeURIComponent(id)}/rf-interfaces`),
  save: (id: string, rf: InstrumentRfDetails) => api<{ rf: InstrumentRfDetails; suggested_serial_number?: string | null }>(`/api/production/instruments/${encodeURIComponent(id)}/rf-interfaces`, {
    method: "PUT", body: JSON.stringify(rf),
  }),
};
export interface InstrumentFromStockInput {
  parent_id: string;
  lot_id: string;
  lot_version: number;
  quantity: number;
  inventory_number?: string;
  name?: string;
  doc_designation?: string;
  storage_location?: string;
}

export interface ProductionQcRejection {
  id: string;
  box_id: string;
  box_number: string | null;
  box_code?: string | null;
  item: string;
  inspected_at: string;
  rejected: number;
  defect_number: string;
  defect_character: string;
  defect_description: string;
  status: string;
  decision: null | {
    id: string;
    disposition: string;
    decided_by: string;
    decided_at: string;
    act_reference: string;
  };
}

export interface ProductionSerial {
  id: string;
  serial_number: string;
  position: number;
  status: string;
  current_box_id: string | null;
  finished_goods_grn: string | null;
}

export interface GenealogyResult {
  nodes: Array<{ key: string; kind: string; label: string; details: string }>;
  edges: Array<{ source: string; target: string; quantity: string; relation: string }>;
}

/** Способ УПД: ЭДО, бумага или отгрузка без УПД (закрывается без файла и номера). */
export type UpdType = "ЭДО" | "БУМАГА" | "БЕЗ УПД";

export interface FinishedGood {
  id: string;
  version: number;
  project: string;
  item_index: string;
  customer: string;
  article: string;
  name: string;
  ordered: string;
  unit: string;
  accepted: string;
  shipped: string;
  remaining: string;
  /** Уехало с завода: отправки «Отгружена»/«Закрыта» плюс отгруженное до ERP. */
  sent: string;
  /** Отгружено ещё в Google (лист цеха «ЗАГРУЗ»), входит в принятое, отобранное и уехавшее. */
  before_erp: string;
  received_at: string | null;
  grn: string | null;
  note: string;
  /** Место хранения на складе. */
  location?: string | null;
  /** Набрано в отправки, но ещё не уехало (`shipped − sent`); старый сервер поля не присылает. */
  in_shipments?: string | null;
}

/** Состояние штук КБ в регистре готовой продукции: В производстве → Принято складом → Упаковано → Отгружено. */
export type GoodsStateKey = "production" | "accepted" | "packed" | "shipped";

/** Задание цеха КБ и сколько из его тиража сдано (площадка — «Сдано N шт», цех — годные финальной операции). */
export interface FinishedGoodsTaskShare {
  number: string;
  status: string;
  /** Площадка (ЖУК), пусто — свой цех. */
  site: string;
  quantity: number;
  delivered: string;
}

/** «Из производства»: КБ с живыми заданиями, которые склад принял не целиком. */
export interface FromProductionRow {
  project: string;
  item_index: string;
  name: string;
  unit: string;
  needed: string;
  /** Сдано цехом по живым заданиям. */
  delivered: string;
  accepted: string;
  /** Сдано, но склад ещё не принял — можно принять сейчас. */
  remaining: string;
  in_production: string;
  good_id: string | null;
  good_version: number | null;
  tasks: FinishedGoodsTaskShare[];
}

/** Ход журнала готовой продукции (новые сверху). */
export interface FinishedGoodsMove {
  id: string;
  item_index: string;
  kind: string;
  kind_label: string;
  quantity: string;
  from: GoodsStateKey;
  to: GoodsStateKey;
  from_label: string;
  to_label: string;
  shipment_id: string | null;
  shipment_number: string | null;
  actor: string;
  occurred_at: string;
  reason: string;
}

/** Сквозной статус КБ проекта: штуки в каждом состоянии, отправки КБ. */
export interface ProjectGoodsKb {
  item_index: string;
  name: string;
  unit: string;
  good_id: string | null;
  needed: string;
  delivered: string | null;
  waiting: string;
  pieces: Record<GoodsStateKey, string>;
  totals: { accepted: string; packed: string; shipped: string };
  has_tasks: boolean;
  journal_ok: boolean;
  shipments: Array<{ id: string; number: string; status: string; picked: string }>;
}

export interface ProjectGoodsStatus {
  project: string;
  states: Array<{ key: GoodsStateKey; label: string }>;
  kbs: ProjectGoodsKb[];
  moves: FinishedGoodsMove[];
}

export interface ShipmentLine {
  id: string;
  good_id: string;
  project: string;
  item_index: string;
  article: string;
  name: string;
  requested: string;
  picked: string;
  shortage: string;
  unit: string;
  /** ГРН первой партии строки (прежнее поле). */
  grn: string | null;
  /** Все ГРН партий, из которых набрана строка; первая = `grn`. Старый сервер их не присылает. */
  grns?: string[] | null;
  /** Сколько штук из какого акта приёмки (0173). */
  lots?: { grn: string; quantity: string; act_id: string | null }[];
}

export interface Shipment {
  id: string;
  number: string;
  version: number;
  created_at: string;
  status: string;
  customer: string;
  receiver: string;
  shipping_point: string;
  contact: string;
  phone: string;
  terms: "САМОВЫВОЗ" | "ДОСТАВКА ТК" | null;
  carrier: string;
  deadline: string | null;
  upd_type: UpdType | null;
  upd_number: string;
  upd_date: string | null;
  upd_url: string;
  pl_number: string;
  dn_number: string;
  track_number: string;
  track_required?: boolean;
  packed_at: string | null;
  shipped_at: string | null;
  manager: string;
  note: string;
  tk_note: string;
  places: number;
  weight: string;
  boxes: ShipmentBox[];
  lines: ShipmentLine[];
  /** Поля адресата, которые идут за карточкой проекта до отгрузки. */
  inherited: string[];
  delivery_snapshot_at?: string | null;
  /** Чего не хватает для отгрузки, считает сервер (`shipping_gaps`): `missing_data` — что вносит менеджер (с этим
   *  печатается DN), `missing_ship` — то же и трек-номер ТК, без которого «Отгрузить» откажет. */
  missing_data: string[];
  missing_ship: string[];
  /** Этапы 29.10: УПД и ТК внесены — ждём трек от склада; упакована + УПД + ТК + трек; «без УПД» разрешил уполномоченный. */
  ready_for_track?: boolean;
  ready_to_ship?: boolean;
  no_upd_approved_by?: string | null;
  no_upd_approved_at?: string | null;
  /** «Исправить позицию» (0272): что исправляли в этой отправке. Есть только в списке отправок; старый сервер не присылает. */
  corrections?: ItemCorrectionNote[];
  /** Из справочника заказчика: сам заказчик и записи, чей текст стоит в отправке. */
  customer_id?: string | null;
  address_id?: string | null;
  contact_id?: string | null;
}

/** «исправлено: КБ7 → КБ5, 58 шт, причина» — у отправки и у актов приёмки. `quantity` — штук здесь, `total` — всего по
 *  исправлению. */
export interface ItemCorrectionNote {
  id: string; version: number; from: string; to: string; from_grn: string; to_grn: string; quantity: string; total: string;
  unit: string; reason: string; actor: string; created_at: string; undone_at: string | null; undone_by: string; undo_reason: string;
}

export interface ShipmentBox {
  place: number;
  kind: string;
  dims: string;
  net: string;
  gross: string;
  seal: string;
  items: Array<{ item_index: string; quantity: string }>;
}

export type ShipmentHistoryField = "receiver" | "shipping_point" | "contact" | "phone" | "carrier" | "track_number";
export type ShipmentHistoryCorrection = { version: number; reason: string; source: string } & Partial<Record<ShipmentHistoryField, string>>;

/** Карточка отгрузки проекта (`ОТГРУЗКА.ПРОЕКТЫ`): адресат, доставка, тип УПД и реквизиты DN. */
export interface PackPermission {
  item_index: string; name?: string; unit?: string; quantity: string; consumed: string;
  remaining: string; physical_remaining: string; version: number; updated_by: string | null; updated_at: string | null;
}

export interface ProjectAddressee {
  project: string;
  version: number;
  /** Server-owned project-card gaps; does not certify an individual shipment. */
  dispatch_gaps?: string[];
  receiver: string;
  shipping_point: string;
  contact: string;
  phone: string;
  terms: "САМОВЫВОЗ" | "ДОСТАВКА ТК" | null;
  carrier: string;
  upd_type: UpdType | null;
  updated_by: string;
  updated_at: string | null;
  po: string;
  contract: string;
  spec: string;
  invoice: string;
  pays: string;
  customer_address: string;
  hours: string;
  /** Плановая дата отгрузки проекта (ISO) и комментарий — новые отправки берут их, пока свои пусты. */
  plan_date?: string | null;
  note?: string;
  /** Записи справочника заказчика, чей текст стоит в адресе и получателе; null — вписан сам. Прежний сервер не присылает. */
  address_id?: string | null;
  contact_id?: string | null;
  /** Бумажная УПД, приложенная к данным отправки заранее: ссылка и имя файла («УПД: имя»). */
  upd_url?: string;
  upd_file_name?: string;
  /** Решение менеджера «упаковывать» (29.10): кто и когда; после него Алексей может паковать. */
  pack_decided?: boolean;
  pack_decided_by?: string | null;
  pack_decided_at?: string | null;
  upd_number?: string;
  upd_date?: string | null;
}

/** Подсказка «как у этого заказчика раньше» (01.12.2026): сводка справочника заказчиков или карточка другого проекта. */
export interface AddresseeSuggestion {
  source: "directory" | "project"; project: string; customer: string; updated_at: string | null; addressee: ProjectAddressee;
}

export const DELIVERY_FIELDS = ["receiver", "contact", "phone", "shipping_point", "terms", "carrier", "upd_type"] as const;
export type DeliveryField = typeof DELIVERY_FIELDS[number];
export type DeliveryValues = Pick<ProjectAddressee, DeliveryField>;
export interface ItemAddressee {
  project: string; item_index: string; name: string; version: number;
  overrides: Partial<DeliveryValues>; effective: DeliveryValues;
  provenance: Record<DeliveryField, "item" | "project" | "customer" | "empty">;
  /** Записи справочника, действующие у КБ с учётом карточки проекта. */
  effective_records?: { address_id: string | null; contact_id: string | null };
  updated_by: string; updated_at: string | null;
}
export interface ItemAddresseeChange {
  item_index: string; version: number; fields?: Partial<DeliveryValues> & { address_id?: string | null; contact_id?: string | null }; inherit?: DeliveryField[];
}
export interface ItemAddresseesResult { project: string; items: ItemAddressee[] }

/** Кто может разрешить отгрузку без УПД (PIN вводится на экране кладовщика). */
export interface NoUpdApprover { id: string; name: string }

export interface ReferencePair {
  key: string;
  value: string;
}

export interface ReferenceMaps {
  suppliers: ReferencePair[];
  countries: ReferencePair[];
  gost_awg: ReferencePair[];
  /** Which maps this user may change: supplier/country — «Лист закупки» on edit, ГОСТ→AWG — «Справочник» on edit. */
  can_edit?: { suppliers: boolean; gost_awg: boolean };
}

/** A tile of «Справочник» (SUPPLYMAP portalRefList): a base with its record count. */
export interface ReferenceBase {
  id: string;
  label: string;
  editable: boolean;
  icon: string;
  sub: string;
  count: number | null;
}

/** A base of «База данных» — its own table (migration 0165): «Наконечники» (lug) and each cable kind (prov = монтажные,
 *  cab_coax, cab_multi, cab_lan) too. */
export type TechOperationTab = "ob" | "ob_measuring" | "ob_support" | "ob_applicators" | "ob_dies" | "ob_tools" | "op" | "ter" | "lug" | "coax" | "prov" | "cab_coax" | "cab_multi" | "cab_lan" | "mat" | "heat_shrink" | "cov"
  | "kab_coax" | "kab_awg";

/** «Кабели и провода»: the list a БД.ПРОВ row is in (backend `references/cables.py`). */
export type CableKind = "coax" | "wire" | "multi" | "lan";
/** The base a cable kind is stored in: монтажные stay `prov`, the other kinds have `cab_*`. */
export const CABLE_BASES: Record<CableKind, TechOperationTab> = { wire: "prov", coax: "cab_coax", multi: "cab_multi", lan: "cab_lan" };
export const cableTab = (kind: CableKind): TechOperationTab => CABLE_BASES[kind];
/** Столбец общего набора таблицы: ключ и виден ли он всем. */
export interface SharedColumn { key: string; visible: boolean }

export interface BasesResult {
  bases: ReferenceBase[];
  /** Records per base (each its own table: ter, lug, prov, cab_coax…) — the counts on the tab chips. */
  tabs?: Partial<Record<TechOperationTab, number>>;
  cables?: Record<CableKind, number>;
  /** Rows of «Сечения AWG ↔ мм²». */
  gauges?: number;
}

/** «Сечения AWG ↔ мм²»: one conductor size (backend `references/cable_structure.py`). */
export interface WireGauge {
  id: string;
  /** «28», «1/0»; empty — a ГОСТ-only size. */
  awg: string;
  section_mm2: number;
  conductor_d_mm: number | null;
  strands: string;
  label: string;
  /** Hook-up wires on this size. */
  wires: number;
}

/** «Монтажные провода»: the structure of a БД.ПРОВ wire; the conductor is a size row. */
export interface HookupWire {
  series: string;
  gauge_id: string;
  insulation: string;
  outer_d_mm: number | null;
  voltage_v: number | null;
  temp_min_c: number | null;
  temp_max_c: number | null;
  /** «медь луженая»; "" — not known yet. Filled by the hook-up wire file import. */
  conductor_material?: string;
  insulation_thickness_mm?: number | null;
}

export interface CoaxCard {
  id: string;
  name: string;
  family: string;
  layers: Array<{ layer: string; label: string; material: string; diameter_mm: number | null }>;
  connectors: Array<{ family: string; max_ghz: number | null; max_note: string; span_to_ghz: number | null }>;
  /** VSWR — an acceptance norm proposed for the VNA check, not a datasheet value. `peak` — the «Peak» marker. */
  /** `vswr_ref` — what a reference assembly's datasheet guarantees (to settle a disputed reject). */
  markers: Array<{ freq_mhz: number | null; peak: boolean; vswr_max: number | null; vswr_ref: number | null; note: string }>;
  /** As the datasheet publishes it, plus the derived dB/m; `interpolated` + `basis` — not published at that frequency. */
  attenuation: Array<{
    freq_mhz: number; kind: "nominal" | "typical" | "max"; value: number; unit: string; ref_length_m: number;
    temp_c: number | null; loss_db_m: number; derived: boolean; interpolated: boolean; source: string; basis: string;
  }>;
  span_from_mhz: number | null;
  span_to_ghz: number | null;
  span_note: string;
  /** Cut-off of the first higher mode (TE11) — physics; not the rated limit `max_operating_ghz`. */
  fc_ghz: number | null;
  fc_note: string;
  max_operating_ghz: number | null;
  max_operating_note: string;
  /** Datasheet wording behind a number («50 ±2», «>165 (EZ)»), and `mechanical` notes. */
  param_notes: Record<string, string>;
  notes: string;
  sources: string[];
  confidence: string;
  verified: boolean;
  changes: string[];
  params: Partial<Record<CoaxParam, number>>;
  /** A maker's card (owner 01.12.2026): the cable the shop buys, by maker and the maker's article; `base_type` — the
      type card it falls back to. A type card has them empty. */
  maker?: string;
  article?: string;
  base_type?: string;
  /** The rated span's lower end, МГц (upper — `max_operating_ghz`). */
  min_operating_mhz?: number | null;
  /** The maker's documents: passport, datasheet, product page. */
  documents?: Array<{ title: string; url: string; kind: "passport" | "datasheet" | "page" }>;
}

/** «Кабель по изготовителю» of the ETK generator: every coax cable card, short (`GET /api/references/coax-cards`). */
export interface CoaxCardChoice {
  name: string; maker: string; article: string; type: string; full_name: string;
  min_operating_mhz: number | null; max_operating_ghz: number | null; aliases: string[]; urls: string[];
}

export type CoaxParam = "impedance_ohm" | "velocity_pct" | "capacitance_pf_m" | "shielding_db" | "bend_static_mm"
  | "bend_dynamic_mm" | "temp_min_c" | "temp_max_c" | "voltage_max_v" | "max_power_w" | "max_power_at_mhz" | "weight_g_m"
  | "return_loss_db";

/** The D1·D2·D3 row the ETK generator uses for a coax cable (СПР.КАБ · коаксиал). */
export interface CableDiameters {
  id: string;
  cable: string;
  D1: string;
  D2: string;
  D3: string;
}

export interface CableRow {
  /** БД.ПРОВ record id, or `dia:<id>` for a cable that is only in the D-table. */
  id: string;
  kind: CableKind;
  auto_kind: CableKind;
  reason: string;
  manual: boolean;
  cable: string;
  record: TechOperationRecord | null;
  dia: CableDiameters | null;
  /** No own D row: the row of the same family («RG58» for «RG-58 A/U»), to copy from. */
  dia_hint: CableDiameters | null;
  /** Coax: the card by the exact name (`card_exact`) or of the family («RG-58» for «RG-58 C/U»). */
  card?: CoaxCard | null;
  card_exact?: boolean;
  /** Coax: the БД.КОАКС rows made for this cable (by its mark, the exact card's name and aliases), only the cells the
      card shows — «Совместимые разъёмы» (owner 19.10.2026). The server sends each connector once (`connector_cells`)
      and the row its ids (`connector_ids`); `referencesApi.cables` puts them back on the row. */
  connectors?: Array<{ id: string; fields: Record<string, string> }>;
  connector_ids?: string[];
  /** The connectors are the family card's («5D-FB» for «5D-FB CCA PE AL PE»): its name; "" — the row's own. */
  connectors_family?: string;
  /** Монтажный wire: its structure, or — not structured yet — why, and what the БД.ПРОВ row suggests. */
  hookup?: HookupWire | null;
  hookup_problem?: string;
  hookup_suggestion?: Omit<HookupWire, "gauge_id"> & { gauge_id: string };
}

export interface CablesResult {
  columns: string[];
  /** Столбцы, добавленные владельцем («+ Столбец»), в конце `columns`. */
  custom_columns?: string[];
  /** Столбцы каждого списка: свои у коаксиальных, монтажных и многожильных (общий `columns` — всех списков вместе). */
  columns_by_kind?: Partial<Record<CableKind, string[]>>;
  /** Столбцы владельца в каждом списке («+ Столбец»), в конце `columns_by_kind[список]`. */
  custom_columns_by_kind?: Partial<Record<CableKind, string[]>>;
  /** Столбцы, убранные из списка 25.10.2026: в таблице их нет, карточка строки их показывает и правит. */
  removed_columns_by_kind?: Partial<Record<CableKind, string[]>>;
  counts: Record<CableKind, number>;
  /** Записи каждого списка в архиве (чип «Архив · N»). */
  archived_counts?: Record<CableKind, number>;
  rows: CableRow[];
  gauges?: WireGauge[];
  /** «Совместимые разъёмы» of every coax row, each connector once: id → the cells the card shows. */
  connector_cells?: Record<string, Record<string, string>>;
}

/** The coax rows' connectors from the shared `connector_cells` (one object per connector, shared by the rows). */
export function withConnectors(result: CablesResult): CablesResult {
  const cells = result.connector_cells;
  if (!cells) return result;
  const shared = new Map<string, { id: string; fields: Record<string, string> }>();
  const of = (id: string) => {
    let item = shared.get(id);
    if (!item) { item = { id, fields: cells[id] ?? {} }; shared.set(id, item); }
    return item;
  };
  return { ...result, rows: result.rows.map((row) => row.connector_ids ? { ...row, connectors: row.connector_ids.map(of) } : row) };
}

/** Independent material catalogs, grouped and parsed by the server. */
export type CoveringTab = "heat_shrink" | "cov";
export type CoveringGroup = "tut" | "ttk" | "cambric" | "corrugated" | "braid" | "tape" | "other";
export interface ShrinkTemperature {
  needs_review?: boolean;
  validation_error?: string;
  raw_fields?: Record<string, string>;
  lower_c: number | null;
  upper_c: number | null;
  kind: "" | "рекомендуемая" | "диапазон" | "минимальная" | "оптимальная";
  characteristic_c: number | null;
  source_url: string;
  document: string;
  page: string;
  quote: string;
}
export interface CoveringRow {
  id: string;
  name: string;
  group: CoveringGroup;
  /** «вручную» — the override cell; otherwise how the classifier decided. */
  group_source: string;
  auto_group: CoveringGroup | null;
  classification_status?: "classified" | "unknown";
  material_group?: string;
  datasheet: string;
  unit: string;
  before_mm: number | null;
  after_mm: number | null;
  ratio: string;
  wall_mm: number | null;
  adhesive: string;
  nominal_mm: number | null;
  min_mm: number | null;
  max_mm: number | null;
  density: string;
  inner_mm: number | null;
  outer_mm: number | null;
  split: boolean | null;
  /** Ленты: ширина, мм. */
  width_mm?: number | null;
  material: string;
  material_short: string;
  temp_min_c: number | null;
  temp_max_c: number | null;
  shrink_temperature?: ShrinkTemperature;
  color: string;
  maker: string;
  series: string;
  series_family: string;
  kind?: string;
  notes: string[];
}
export interface CoveringsResult {
  counts: Record<CoveringGroup, number>;
  titles: Record<CoveringGroup, string>;
  /** Подгруппы ТУТ/ТТК по виду, в порядке экрана (только непустые). */
  kinds?: Partial<Record<CoveringGroup, Array<{ id: string; title: string }>>>;
  rows: CoveringRow[];
}

export interface HookupPayload {
  series: string;
  gauge_id: string;
  insulation: string;
  outer_d_mm: string;
  voltage_v: string;
  temp_min_c: string;
  temp_max_c: string;
}

export interface TechOperationRecord {
  id: string;
  tab: TechOperationTab;
  display_text: string;
  source_sheet: string;
  /** Кабель: вид его базы — монтажный (wire, prov), многожильный (multi), LAN (lan), коаксиал (coax). */
  cable_kind?: string;
  /** «Терминалы» (contact) / «Наконечники» (lug): вид базы строки; `ter_rule` — какой даёт правило. */
  ter_kind?: TerKind;
  ter_rule?: TerKind;
  fields: Record<string, string>;
  material_group?: string;
  classification_status?: "classified" | "unknown";
  /** БД.ОП: операция в архиве («В архив»); строки архива приходят только с «Показать архив». Записи баз (терминалы,
   *  наконечники, разъёмы, расходники, кабели) — тоже: архивная приходит только с `include_archived`, после действующих. */
  archived?: boolean;
  archive_reason?: string;
  archive_by?: string;
  archive_at?: string;
  /** БД.ОБ / БД.ОП — связи по id (миграция 0171): модель единицы, её вид, «Инструмент» и «Обслуживает»; ячейки БД.ОП → модели. */
  equipment_model_id?: string;
  instrument_id?: string | null;
  instrument_passport?: { serial_number: string; status: string; verification_number: string | null; verified_at: string | null; verification_due: string | null };
  equipment_role?: EquipmentRole | null;
  /** БД.ОБ: «Группа на экране» модели — код группы экрана «Оборудование»; null — «авто» (по названию и операциям). */
  equipment_screen_group?: string | null;
  tool_unit_id?: string | null;
  serves_unit_ids?: string[];
  equipment_links?: Array<{ column: string; position: number; model_id: string }>;
}

/** «Операционное» делает операции, «обеспечивающее» обслуживает машины (компрессор, чиллер) и не бывает машиной операции. */
export type EquipmentRole = "operational" | "supporting";
export interface EquipmentModelInfo {
  id: string; name: string; article: string; maker: string; role: EquipmentRole; role_confirmed: boolean; display: string;
  unit_ids: string[]; inventory_numbers: string[]; operations: number;
  screen_group?: string | null;
}
export interface EquipmentScreenGroup { code: string; label: string }
export interface EquipmentUnresolvedOperation {
  operation_id: string; number: string; column: string; position: number; text: string;
  reason: "unmatched" | "ambiguous" | "supporting"; candidates: Array<{ model_id: string; display: string }>;
}
export interface EquipmentLinksReport {
  counts: Record<string, number>;
  operations: EquipmentUnresolvedOperation[];
  tools: Array<{ unit_id: string; inventory: string; text: string; reason: "unmatched" | "ambiguous" }>;
  templates: Array<{ template_id: string; position: number; tool_name: string; inventory_number: string; reason: "unmatched" | "ambiguous" }>;
  models_without_units: EquipmentModelInfo[];
  models_units_disagree: EquipmentModelInfo[];
  roles_unconfirmed: EquipmentModelInfo[];
}

/** БД.ТЕР: «Терминалы» — обжимные контакты разъёмов, «Наконечники» — НШВИ, НКИ, РПИ… (backend `references/lugs.py`). */
export type TerKind = "contact" | "lug";

/** GET /api/references/wire-dia — «Ø изоляции по маркам» из базы монтажных проводов: строка на размер «Сечения AWG ↔
 *  мм²», поля по порядку «По старой таблице» · AWG · ГОСТ · Ø жилы · Ø наружный по каждой из 12 серий («—» — нет).
 *  «По старой таблице» — серии, чей Ø в строке взят из старой СПР.КАБ (в базе его ещё нет). Читает генератор ЭТК. */
export interface WireDiaResult {
  columns: string[];
  series: string[];
  records: Array<{ id: string; display_text: string; source_sheet: string; fields: Record<string, string> }>;
}

export type RecordArchiveResult = { id: string; tab: TechOperationTab; archived: boolean; reason: string };
export type RecordUsage = { places: string[]; total: number; complete: boolean };
/** Что «В архив» / «Вернуть из архива» меняет в выданных ЭТК (до действия): какие получат новую редакцию (`cards`), сколько
 *  проверено (`checked` из `total`, `more` — не успели), на какую действующую запись перейдут (`twin`; пусто — запись этого ключа остаётся только в архиве), включено ли автоматическое обновление ЭТК (`auto`). */
export type RecordReissue = {
  cards: Array<{ card_id: string; project: string; item: string; product: string }>;
  /** Не получат редакцию, а встанут на проверку технолога. */
  review?: Array<{ card_id: string; project: string; item: string; product: string }>;
  total: number; checked: number; more: number; twin: string; auto: boolean;
  /** Выданные ЭТК прочитать не удалось. */
  failed?: boolean;
  /** false — действие ничего не меняет в том, что читают ЭТК: проверять нечего. */
  touches: boolean;
  /** Контакт с усилием отрыва: от него могут зависеть расчётные усилия других контактов (их ЭТК не проверены). */
  pull?: boolean;
};
export type BroughtCell = { field: string; old: string; new: string };

export interface TechOperationResult {
  metadata: null | {
    schema_version: number;
    source_updated_at: string | null;
    imported_at: string;
    record_count: number;
  };
  columns?: string[];
  custom_columns?: string[];
  removed_columns?: string[];
  /** Сколько записей этой базы в архиве (чип «Архив · N»); у баз без архива — нет. */
  archived_count?: number;
  records: TechOperationRecord[];
}

/** ЭТК `document.route`: схема полуфабрикатов (блок = один полуфабрикат из 1..n операций ЭТК, стрелка = «берёт per_unit
 *  штук с блока-источника»). `ops` — 1-based позиции в `document.operations`. */
export interface EtkRouteBlock {
  key: string;
  name: string;
  ops: number[];
  final: boolean;
  components: unknown[];
  outputs: number;
  /** Входных полуфабрикатов на одну штуку блока (Σ per_unit входящих стрелок). */
  inputs: number;
  minutes: number;
  unit_minutes: number;
  rolled_minutes: number;
  rolled_ops: number;
  /** Штук блока на ОДНО изделие, как их спросит запуск задания (сервер, PF-QTY 12.12); нет — старый документ или схема,
   *  правимая на экране: считается по стрелкам. */
  per_product?: number;
  /** Numeric times are lower bounds when an operation has no norm. */
  unknown_operations?: number;
  rolled_unknown_operations?: number;
  /** ПФ-комплект («Сложная сборка», 16.10): резка, трубки, оплётка, маркировка для нескольких ПФ — один на изделие. */
  kit?: boolean;
  /** Уровень на схеме: «2» — один блок на уровне, «2.1» — первый из нескольких (считает сервер). */
  label?: string;
}

export interface EtkRouteEdge {
  from: string;
  to: string;
  per_unit: number;
  /** Что идёт по стрелке: «НВ4 0,12 белый ×2; ТТК 8/2 ×1». */
  item?: string;
}

export interface EtkRoute {
  /** derived — по ПФ на операцию (схема до 13.10), generated — разбивка по правилу генератора, manual — технолог. */
  source: "derived" | "generated" | "manual";
  final: string;
  blocks: EtkRouteBlock[];
  edges: EtkRouteEdge[];
}

export interface ProjectTechcard {
  id: string;
  version: number;
  project: string;
  item_index: string;
  product_name: string;
  source_calculation: string;
  deadline: string | null;
  status: "Черновик" | "Выдана";
  revision: number;
  document: Record<string, unknown> | null;
  manual_operation_keys: string[];
  created_at: string;
  updated_at: string;
  issued_at: string | null;
  /** С каким временем ЭТК выдана — стенные часы без пояса, показываются как записаны; прежний сервер их не отдаёт. */
  issued_local?: string | null;
  /** С каким временем выпущена ТЕКУЩАЯ ревизия — для тех, кому журнал ревизий не открыт (монтажник в «Моих заданиях»). */
  revision_local?: string | null;
  /** Нужна проверка технолога после автоматической ревизии (текст причины); нет — null. */
  review_note?: string | null;
  /** Ключ правленной вручную операции → почему её правку нельзя «Сохранить также в шаблон»; таких нет — поля нет. */
  template_refusals?: Record<string, string>;
}

export interface TechcardRevision {
  id: string;
  revision: number;
  reason: string;
  actor_name: string;
  occurred_at: string;
  /** С каким временем ревизия выпущена (печатается на листе) — стенные часы без пояса; у прежнего сервера нет. */
  issued_local?: string | null;
  /** «manual» — выпустил человек; «auto» — система после правки справочника или правила. */
  source?: "manual" | "auto";
  /** У автоматической ревизии — список {operation_key, label, field, old, new}. */
  diff?: unknown;
  document: Record<string, unknown>;
}

export interface OperationCardSummary {
  id: string;
  code: string;
  title: string;
  name: string;
  category: string;
  steps: number;
  tooling: number;
  /** Catalog meta as SUPPLYMAP openTcRecords shows it; optional for older API answers. */
  controls?: number;
  first_step?: string;
  step_text?: string;
  /** БД.ОП time norms by code; null — no row in БД.ОП («нет норм»), norms_known=false — references not loaded. */
  norms?: { operation_seconds: string; setup_seconds: string } | null;
  norms_known?: boolean;
  changed_at?: string | null;
  changed_by?: string;
  /** «В архив»: карточка архивной операции приходит только с «Показать архив» (`include_archived`). */
  archived?: boolean;
  archive_reason?: string;
  /** Кто и когда перенёс в архив (последнее «В архив» из журнала). */
  archive_by?: string;
  archive_at?: string;
}

/** «В архив» / «Вернуть»: что показывает окно до подтверждения — где операция используется. */
export interface OperationArchiveUsage {
  code: string;
  name: string;
  has_row: boolean;
  has_template: boolean;
  archived: boolean;
  reason: string;
  issued: number;
  drafts: number;
  /** Пусто, если нет права на «Техкарты проектов» (`restricted`): тогда только числа. */
  cards: Array<{ card_id: string; project: string; item_index: string; product_name: string; status: string; revision: number; operations: number }>;
  restricted: boolean;
}

export interface OperationCardStepValue { number?: string; kind: string; text: string; tolerance: string }
export interface OperationCardToolValue {
  section: string;
  number?: string;
  name: string;
  inventory_number: string;
  program: string;
  parameters: string;
  norm: string;
  unit: string;
}

/** Шаблон-лист БД.ТК в каталоге (SUPPLYMAP tcTemplateCatalogForPortal). */
export interface TemplateSheet {
  id: string;
  title: string;
  category: string;
  description: string;
  size: string;
  updatedAt: string;
  savedBy: string;
}

/** Черновик шаблона-листа (SUPPLYMAP лист «Черновик — …»). */
export interface TemplateSheetDraft {
  id: string;
  draftSheet: string;
  existingTemplateId: string;
  title: string;
  category: string;
  description: string;
  createdAt: string;
  createdBy: string;
  updatedAt: string;
  rows?: string[][];
}

export interface TemplateSheetSaveResult {
  action: "created" | "updated";
  id: string;
  title: string;
  sizeLabel: string;
}

export interface OperationCardDetail extends OperationCardSummary {
  document: {
    safety: string;
    defects: string;
    revision?: string;
    steps: Array<{ number: string; kind: string; text: string; tolerance: string }>;
    tooling: Array<{
      section: string; number: string; name: string; inventory_number: string; program: string;
      parameters?: string; norm?: string; unit?: string;
    }>;
  };
  raw_rows: string[][];
}

/** SUPPLYMAP tcCardEditForm_ → portalTcRecordSave payload. */
export interface OperationSketch {
  operation_key: string;
  file_name: string;
  size: number;
  uploaded_by: string;
  uploaded_at: string;
}

/** Рисунок стандарта к строке СТО (вырезка ГОСТ Р 72182 / IPC/WHMA-A-620E), байты — в базе ERP. */
export interface StdFigure {
  id: string;
  sto_code: string;
  position: number;
  role: "norm" | "defect" | "ref";
  source_kind: "gost" | "ipc";
  caption: string;
  content_type: string;
  sha256: string;
  width: number;
  height: number;
  size: number;
  /** Можно печатать в комплект ТД заказчику: только ГОСТ; IPC — для цеха. */
  customer_allowed: boolean;
  created_at: string;
  created_by: string;
}

export interface ConnectorFamily {
  family: string;
  title: string;
  sample: string;
  housing: import("./connectorArt").ConnectorHousing & { conf?: string; note?: string };
}

/** «База данных → Разъёмы» по сериям (backend techcards/connector_series.py). */
export interface ConnectorSeriesHousing {
  article: string;
  n: number;
  housing: ConnectorFamily["housing"];
  headers: Array<{ title: string; article: string }>;
}

export interface ConnectorTerminal {
  /** Запись БД.ТЕР и то, что она хранит в правимых ячейках (старое значение для правки). */
  id?: string;
  raw?: Record<string, string>;
  article: string; maker: string; product: string; series: string; kind: string;
  awg_from: string; awg_to: string; mm2_from: string; mm2_to: string; strip: string; applicator: string; crimp_height: string;
  pull_force: string;
  /** Высота обжима по изоляции, тем же текстом по AWG, что crimp_height. */
  ins_crimp_height?: string;
  /** Почему из ячеек высоты и усилия ничего не берёт один провод («2 провода», незнакомое слово); поля нет — ячейки для одного провода. */
  crimp_gap?: string;
}

export interface ConnectorSeries {
  id: string;
  title: string;
  maker: string;
  variants: Array<{ title: string; family: string; housings: ConnectorSeriesHousing[] }>;
  range_checked: boolean;
  range_src: string;
  datasheet: string;
  note: string;
  terminals: ConnectorTerminal[];
  wire: { awg_thin?: number; awg_thick?: number; mm2_min?: number; mm2_max?: number } | null;
  housing_count: number;
  /** Документированные корпуса ВЧ-серии и стандарт её интерфейса. */
  body_count?: number;
  bodies?: Array<{
    id: string; title: string; gender: string; angle: number; pin_type: string; shield_type: string;
    cables: string[]; src: string; note?: string; sources?: Array<{ title: string; url: string }>;
    segments: import("./rfBodySection").RfBodySegment[];
    interface: {
      depth?: import("./rfBodySection").RfContactDepth | null;
      thread?: { value: string; src: string } | null;
      hex?: { value: number; src: string } | null;
      ref_plane?: { value: number; src: string } | null;
    };
  }>;
  standard?: Array<{ doc: string; fig: string; url: string }>;
  counts: number[];
  pitch: number | null;
  color: string | null;
  checked: boolean;
  checked_on_part?: boolean;
  sample: ConnectorSeriesHousing | null;
  /** Раздел галереи: «Провод — плата», «Автомобильные», … — у каждой серии ровно один. */
  category: string;
  /** Артикулы БД.КОАКС для ВЧ-серий. */
  catalog: Array<{ article: string; kind: string; maker: string; wire: string }>;
  /** Документы производителя, по которым заполнен каталог серии (первый — основной). */
  sources?: Array<{ title: string; url: string }>;
  /** Контакты из каталога производителя; in_base — есть ли артикул (REEL или BAG) во вкладке «Терминалы». */
  contacts?: Array<{ article: string; wire: string; in_base: boolean }>;
}

export interface ConnectorSeriesMatch {
  series: string | null;
  article: string | null;
  housing: ConnectorFamily["housing"];
}

export interface OperationRecordEdit {
  name: string;
  safety: string;
  defects: string;
  revision?: string;
  steps: OperationCardStepValue[];
  tooling: OperationCardToolValue[];
}

export interface GrapherImportResult {
  project: { designation: string; name: string };
  harnesses: Array<{
    designation: string;
    quantity: number;
    pairs: number;
    warnings: string[];
    connectors: Array<{ designation: string; part_number: string; terminals: string[] }>;
    groups: Array<{
      material: string;
      length_mm: string | number | null;
      quantity: number;
      cores: number;
      jacket_mm: string | number | null;
      correction_from_mm: string | number;
      correction_to_mm: string | number;
      cut_mm: string | number | null;
      ends: string[];
      source_ids: string[];
      component_id: string;
      mixed_corrections?: boolean;
    }>;
  } & GrapherHarnessDetails>;
  format?: { snapshot_format: number | null; source_commit: string };
  catalog?: {
    pinned: Array<{ source_kind: string; record_key: string; version: string; name: string; value: string; unit: string }>;
    components: Array<{ snapshot_id: string; code: string; name: string; version: number | null; articles: string[] }>;
    placements: Array<{ harness_id: string; article_key: string; entity_type: string; snapshot_id: string; component_code: string }>;
  };
  import_warnings?: string[];
}

/** Операция генератора, которую подразумевает провод чертежа (type — тип операции генератора; shared — общая для
 *  нескольких проводов: сросток, пара, кабель, оболочка — брать один раз; block — строка маршрута чертежа). */
export interface GrapherImpliedOp {
  type: string; label: string; side: "" | "A" | "B"; shared: string; block: string; data: Record<string, unknown>;
}

export interface GrapherWireEnd {
  type: "contact" | "junction" | "screen" | "free"; type_label: string; title: string;
  connector_id: string; connector: string; part_number: string; contact_id: string; contact_number: number | null;
  contact_name: string; contact_type: string; circuit: string; terminal_article: string; terminal: string;
  terminal_l_plus_mm: number | null; terminal_l_minus_mm: number | null;
  terminal_details: { manufacturer: string; series: string; description: string; article: string } | null;
  junction_id: string; screen_id: string; screen_side: string; correction_mm: number; strip_profile: string;
}

type GrapherBlock = { id: string; title: string; index: string } | null;

/** Полное чтение жгута TECHMAP-GRAPHER (модель жгута ERP, backend/app/modules/techcards/harness). Необязательные —
 *  старый backend их не присылает. */
export interface GrapherHarnessDetails {
  id?: string;
  format?: { schema_version: number; writer_contract: number | null };
  wires?: Array<{
    id: string; circuit: string; color: string; material: string; material_article: string; section: string;
    component_id: string; cable_id: string; length_mm: number | null; correction_from_mm: number; correction_to_mm: number;
    rounding_step_mm: number; unrounded_mm: number | null; cut_mm: number | null; label: string;
    from: GrapherWireEnd; to: GrapherWireEnd; block: GrapherBlock; covering_ids: string[];
    ops: GrapherImpliedOp[]; route_ops: GrapherImpliedOp[];
  }>;
  junctions?: Array<{ id: string; label: string; wire_ids: string[]; ending_wire_ids: string[]; circuits: string[] }>;
  screens?: Array<{ id: string; label: string; wire_ids: string[]; terminal_side: string; drain_wire_ids: string[] }>;
  diff_pairs?: Array<{ id: string; wire_ids: string[]; circuits: string[]; step: number | null; amplitude: number | null; variant: number }>;
  twisted_groups?: Array<{ id: string; kind: string; label: string; wire_ids: string[] }>;
  cables?: Array<{
    id: string; label: string; material: string; material_article: string; component_id: string;
    member_wire_ids: string[]; cores: number; length_mm: number | null; correction_from_mm: number; correction_to_mm: number;
    rounding_step_mm: number; unrounded_mm: number | null; cut_mm: number | null;
    sheath_strip: { from_mm: number | null; to_mm: number | null; cut_from_mm: number | null; cut_to_mm: number | null } | null;
    block: GrapherBlock;
  }>;
  strip_profiles?: Array<{
    wire_id: string; end: "from" | "to"; circuit: string; profile: string; source_key: string;
    layers: Array<{ name: string; index: number; length_mm: number; step_mm: number; diameter_mm: number | null }>;
  }>;
  coverings?: Array<{
    id: string; name: string; kind: string; kind_label: string; material: string; material_article: string;
    component_id: string; color: string; length_mode: string; length_mm: number | null;
    spans: Array<{ segment_id: string; from: number; to: number; from_connector: string; to_connector: string }>;
    segment_ids: string[]; wire_ids: string[]; cable_ids: string[]; block: GrapherBlock; ops: GrapherImpliedOp[];
  }>;
  route_status?: string;
  route_status_label?: string;
  route_rows?: Array<{
    id: string; kind: string; kind_label: string; role: string; index: string; title: string;
    quantity: number | null; reserve: number | null; operation_time_min: number | null; comment: string; prepared: boolean;
    depends_on: string[]; sources: Array<{ kind: string; id: string; label: string }>;
    operations: Array<{ id: string; code: string; name: string; mode: string; note: string }>;
    terminal_requirements: Array<{ wire_id: string; end: "from" | "to"; terminal_article: string; strip_length_mm: number | null }>;
  }>;
  connector_details?: Array<{
    id: string; designation: string; part_number: string; library: string; template_code: string; template_name: string;
    template_article: string; template_version: number | null;
    contacts: Array<{
      id: string; number: number | null; name: string; contact_type: string; circuit: string; terminal_article: string;
      terminal: string; terminal_l_plus_mm: number | null; terminal_l_minus_mm: number | null; wire: string;
      wire_section: string; color: string; status: string;
    }>;
  }>;
  sheet_match?: Array<{
    kind: string; name: string; article: string; unit: string; quantity: number | null; item_ids: string[];
    sheet_id: string; sheet_quantity: number | null; matched_by: string;
    status: "ok" | "quantity" | "not_in_sheet" | "not_in_drawing";
  }>;
  sheet_warnings?: string[];
  import_warnings?: string[];
}

/** Строка «Данных из листа» для сверки с чертежом. */
export type GrapherSheetRow = { id: string; type: string; name: string; article: string; kd: string; qty: number | string | null };

export interface NotificationItem {
  id: string;
  created_at: string;
  type: string;
  reference: string;
  title: string;
  body: string;
  read: boolean;
}

export interface AuditItem {
  id: string;
  aggregate_id: string;
  event_type: string;
  actor: string;
  department: string;
  occurred_at: string;
  details: Record<string, unknown>;
}

/** Страница журнала: фильтры уходят на сервер, `next_before` — курсор следующей страницы (null — конец). */
export interface AuditQuery {
  eventTypes?: string[];
  actor?: string;
  q?: string;
  qEvents?: string[];
  dateFrom?: string;
  dateTo?: string;
  before?: string | null;
  limit?: number;
}
export interface AuditPage {
  events: AuditItem[];
  total: number;
  next_before: string | null;
  actors: Array<{ name: string; department: string }>;
}

export type BackgroundStatus = "ok" | "warn" | "red";

/** Группа фоновых работ воркера (аудит U08): последний успех, время прогона, сбои подряд. */
export interface BackgroundGroup {
  key: string;
  label: string;
  status: BackgroundStatus;
  success_at: string | null;
  failure_at: string | null;
  error: string | null;
  duration_ms: number;
  failures: number;
  max_silence_seconds: number;
}

/** Тема очереди с ожидающими сообщениями: сколько и сколько ждёт самое старое. */
export interface BackgroundTopic {
  topic: string;
  count: number;
  oldest_at: string;
  age_seconds: number;
  status: BackgroundStatus;
}

export interface OutboxHealth {
  total: number;
  published: number;
  pending: number;
  dead: number;
  failures: Array<{
    id: string;
    topic: string;
    attempts: number;
    error: string;
    dead: boolean;
    /** Когда задание встало в очередь, когда остановлено, когда следующая попытка, и о чём оно (номер, проект). */
    created_at?: string | null;
    failed_at?: string | null;
    next_attempt_at?: string | null;
    reference?: string;
  }>;
  ok?: boolean;
  groups?: BackgroundGroup[];
  topics?: BackgroundTopic[];
  oldest_pending_seconds?: number | null;
  /** «Повторить» остановленное задание — только администратору. */
  can_retry?: boolean;
  /** Сайты поставщиков, которые читаются без проверки сертификата (ERP_TLS_UNVERIFIED_HOSTS). */
  tls_exceptions?: string[];
}

export class ApiError extends Error {
  constructor(
    message: string,
    public readonly status: number,
    public readonly detail?: unknown,
    /** Всё тело ответа с ошибкой: рядом с `detail` сервер кладёт разбор (`code`, `rows`). */
    public readonly body?: unknown,
  ) {
    super(message);
  }
}

/** Почему поле не принято — по типу ошибки Pydantic; своё сообщение сервера («Value error, …») — как есть. */
const VALIDATION_TEXT: Record<string, (ctx: Record<string, unknown>) => string> = {
  missing: () => "не заполнено",
  greater_than: (ctx) => `должно быть больше ${String(ctx.gt)}`,
  greater_than_equal: (ctx) => `должно быть не меньше ${String(ctx.ge)}`,
  less_than: (ctx) => `должно быть меньше ${String(ctx.lt)}`,
  less_than_equal: (ctx) => `должно быть не больше ${String(ctx.le)}`,
  string_too_long: (ctx) => `не длиннее ${String(ctx.max_length)} знаков`,
  string_too_short: () => "не может быть пустым",
  too_long: (ctx) => `не больше ${String(ctx.max_length)} записей`,
  too_short: () => "нужна хотя бы одна запись",
  int_parsing: () => "должно быть целым числом",
  int_type: () => "должно быть целым числом",
  float_parsing: () => "должно быть числом",
  float_type: () => "должно быть числом",
  uuid_parsing: () => "неверный идентификатор — обновите страницу",
  uuid_type: () => "неверный идентификатор — обновите страницу",
  bool_parsing: () => "должно быть «да» или «нет»",
  literal_error: () => "недопустимое значение",
  enum: () => "недопустимое значение",
  extra_forbidden: () => "лишнее поле — обновите страницу",
  date_from_datetime_parsing: () => "неверная дата",
  date_parsing: () => "неверная дата",
};

/** Имена полей отправки для экранов отгрузки: «поле «Получатель» — не длиннее 255 знаков». Общий разбор их не применяет. */
export const SHIPPING_FIELD_LABELS: Record<string, string> = {
  receiver: "Организация", contact: "Получатель", phone: "Телефон", shipping_point: "Адрес", carrier: "ТК", track_number: "Трек-номер", upd_number: "№ УПД",
};

/** 422 Pydantic ({loc, msg, type}[]) словами: «Сервер не принял запрос: поле «target.left» — не заполнено». `labels` дополняют имена полей. */
export function validationText(detail: unknown, labels: Record<string, string> = {}): string {
  if (!Array.isArray(detail)) return "";
  const parts = detail.map((entry) => {
    const item = (entry ?? {}) as { loc?: unknown[]; msg?: unknown; type?: unknown; ctx?: Record<string, unknown> };
    const own = typeof item.msg === "string" && item.msg.startsWith("Value error, ") ? item.msg.slice("Value error, ".length) : "";
    const reason = own || (typeof item.type === "string" && VALIDATION_TEXT[item.type]?.(item.ctx ?? {})) || "недопустимое значение";
    const field = (item.loc ?? []).filter((part) => part !== "body" && part !== "query" && part !== "path" && typeof part === "string").map((part) => labels[part as string] ?? part).join(".");
    return field ? `поле «${field}» — ${reason}` : reason;
  });
  return parts.length ? `Сервер не принял запрос: ${[...new Set(parts)].join("; ")}` : "";
}

function errorMessage(detail: unknown, status: number): string {
  if (typeof detail === "string") return detail;
  if (detail && typeof detail === "object" && typeof (detail as { message?: unknown }).message === "string") {
    return (detail as { message: string }).message;
  }
  const validation = validationText(detail);
  if (validation) return validation;
  if (status >= 500) return `Ошибка сервера (код ${status}) — повторите позже или сообщите администратору`;
  if (status === 404) return "Не найдено на сервере — обновите страницу";
  if (status === 403) return "Нет прав на это действие";
  return `Сервер не принял запрос (код ${status})`;
}

/** Отказ сдачи или исправления вверх больше, чем во входных коробках, без подтверждения (422, `code: "over_inputs"`):
 *  `available` — сколько штук выхода дают коробки сейчас, `requested` — сколько сдают (добавляют). Текст — `message`. */
export interface OverInputsRefusal { code: "over_inputs"; message: string; available: string; requested: string }

export function overInputsRefusal(error: unknown): OverInputsRefusal | null {
  if (!(error instanceof ApiError) || error.status !== 422) return null;
  const detail = error.detail as Partial<OverInputsRefusal> | undefined;
  return detail?.code === "over_inputs" ? (detail as OverInputsRefusal) : null;
}

export function manualRatePrompt(error: unknown): ManualRatePrompt | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null;
  const detail = error.detail as Partial<ManualRatePrompt> | undefined;
  return detail?.code === "manual_rate_required" ? (detail as ManualRatePrompt) : null;
}

function cookie(name: string): string {
  const prefix = `${encodeURIComponent(name)}=`;
  const item = document.cookie.split("; ").find((part) => part.startsWith(prefix));
  return item ? decodeURIComponent(item.slice(prefix.length)) : "";
}

/** «Failed to fetch» (TypeError): ERP не ответила — перезапуск при обновлении или сеть. */
export const NO_CONNECTION = "Нет связи с ERP: сервер перезапускается или недоступен. Обновите страницу через минуту.";
/** Срок ответа на чтение; дольше — чтение обрывается понятным текстом, кнопки снова доступны. */
export const READ_DEADLINE_MS = 20_000;
/** Срок ответа на запись. Его истечение — не отказ: запись могла пройти (см. UnknownResultError). */
export const WRITE_DEADLINE_MS = 120_000;
export const READ_TIMEOUT_TEXT = "ERP не ответила за 20 с — проверьте связь и нажмите «Повторить».";
export const UNKNOWN_RESULT_TEXT = "Результат неизвестен: ответ ERP не дошёл. Проверьте, записалось ли, прежде чем повторять.";

/** Чтение не уложилось в срок (READ_DEADLINE_MS): ничего не записано, повтор безопасен. */
export class ApiTimeoutError extends Error {
  constructor(message = READ_TIMEOUT_TEXT) {
    super(message);
    this.name = "ApiTimeoutError";
  }
}

/** Запись ушла, а ответ не пришёл (сеть оборвалась или истёк срок): она могла выполниться. Не повторять вслепую —
 *  сверить состояние или повторить с тем же ключом идемпотентности; резерв и оплату сами не повторяем. */
export class UnknownResultError extends Error {
  constructor(message = UNKNOWN_RESULT_TEXT) {
    super(message);
    this.name = "UnknownResultError";
  }
}

/** Чтение отменено, потому что его заменило более новое (`latestRead`): ни ошибку, ни данные показывать не нужно. */
export function isAborted(reason: unknown): boolean {
  return reason instanceof DOMException && reason.name === "AbortError";
}

/** Отмена устаревших чтений: каждый вызов отменяет предыдущий сигнал и выдаёт новый (поиск, перезагрузка списка). */
export function latestRead(): () => AbortSignal {
  let current: AbortController | null = null;
  return () => {
    current?.abort();
    current = new AbortController();
    return current.signal;
  };
}

/** `failureText` для правок отправки: отказ проверки полей (422) называет поля по-русски. */
export function shippingFailureText(reason: unknown, fallback: string) {
  if (reason instanceof ApiError && reason.status === 422 && Array.isArray(reason.detail)) {
    const text = validationText(reason.detail, SHIPPING_FIELD_LABELS);
    if (text) return text;
  }
  return failureText(reason, fallback);
}

export function failureText(reason: unknown, fallback: string) {
  if (reason instanceof TypeError) return NO_CONNECTION;
  return reason instanceof Error ? reason.message : fallback;
}

/** `timeoutMs`: свой срок ответа (null — без срока); `safe`: POST, который ничего не меняет или безопасен к повтору
 *  (предпросмотр, вход, выход) — его срок и обрыв сети считаются как у чтения; `blob`: ответ — файл, не JSON. */
export type ApiInit = RequestInit & { timeoutMs?: number | null; safe?: boolean; blob?: boolean };

const READ_METHODS = ["GET", "HEAD", "OPTIONS", "TRACE"];

/* «База данных» reads each list once per visit (26.10.2026, «БД как-то глючит»: the tab counts, the tab itself and its
   embedded screens fetched the same lists two or three times, a switch back re-downloaded them). While a visit is open
   (`openReadVisit`, ReferencesPage), a `visitRead` of a path already asked for returns the same promise; any write
   through `api` forgets them all, so the list a screen re-reads after an edit or an import comes fresh. Outside a visit
   `visitRead` is a plain read. */
const visitReads = new Map<string, Promise<unknown>>();
// The settled values of the visit's reads: `visitPeek` answers from here with no await (a tab switch paints at once).
const visitValues = new Map<string, unknown>();
let openVisits = 0;

/** The value of a visit read that has already settled, or `undefined` (not asked, still loading, failed, no visit). */
export function visitPeek<T>(path: string): T | undefined {
  return openVisits > 0 ? visitValues.get(path) as T | undefined : undefined;
}
const visitClearedListeners = new Set<(path: string) => void>();
/** Called after a write finished and the visit's reads were forgotten, with the write's path (the screen may read its
 *  lists again). */
export function onVisitCleared(listener: (path: string) => void): () => void {
  visitClearedListeners.add(listener);
  return () => { visitClearedListeners.delete(listener); };
}
function forgetVisitReads() { visitReads.clear(); visitValues.clear(); }

/** Opens a visit (reads shared until it closes); the returned function closes it. */
export function openReadVisit(): () => void {
  openVisits += 1;
  let open = true;
  return () => {
    if (!open) return;
    open = false;
    openVisits -= 1;
    if (openVisits === 0) forgetVisitReads();
  };
}

/** A read shared inside an open visit: `load` runs once per path (a failed read is asked again next time). */
export function visitRead<T>(path: string, load: () => Promise<T> = () => api<T>(path)): Promise<T> {
  if (openVisits === 0) return load();
  const known = visitReads.get(path);
  if (known) return known as Promise<T>;
  const pending = load();
  visitReads.set(path, pending);
  pending.then((value) => { if (visitReads.get(path) === pending) visitValues.set(path, value); },
    () => { if (visitReads.get(path) === pending) visitReads.delete(path); });
  return pending;
}

/* ── Who the screen shows (walk 08.12: SHELL-03 session expiry, SHELL-04 two tabs, SHELL-05 no connection) ──
   The shell tells this module whom it shows (`setSessionUser`); every request names that person (`X-ERP-User`) and the
   server refuses one whose session now belongs to someone else (409 `session_changed`) — another tab signed in. A read
   refused that way, or with 401 (the session ended), does not fail on the screen: it waits for the sign-in dialog and
   goes again when the same person is back (`settleParked(true)`), so the screen under the dialog shows its data, not
   «0 партий» with «Требуется вход в ERP». Writes are never repeated by themselves: their form keeps the input and
   the person presses again. Sign-in and sign-out in one tab are announced to the others (BroadcastChannel). */

/** Check who is signed in now: another tab signed in or out, or the server refused a request for the shown person. */
export const SESSION_CHECK_EVENT = "erp:session-check";
/** A response came after «нет связи»: the server is reachable again. */
export const CONNECTION_RESTORED_EVENT = "erp:connection-restored";
export const SESSION_USER_HEADER = "X-ERP-User";
const SESSION_CHANNEL = "erp-session";

let sessionUser: string | null = null;
let connectionLost = false;
/** The last request got no answer at all, and nothing has answered since. */
export const isConnectionLost = () => connectionLost;
type Parked = { resume: () => void; fail: (reason: unknown) => void };
const parked = new Set<Parked>();

/** The person the screen shows — the one who signed in (the viewer in «Смотреть как сотрудник»); null — nobody. */
export function setSessionUser(id: string | null) {
  sessionUser = id;
  if (id === null) settleParked(false);
}

/** The sign-in dialog is done. `resume` — the same person is back: the waiting reads go again; otherwise they fail
 *  (the screen that asked is replaced by the new person's). */
export function settleParked(resume: boolean) {
  for (const entry of [...parked]) {
    if (resume) entry.resume();
    else entry.fail(new ApiError("Требуется вход в ERP", 401));
  }
}

/** How many reads wait for the sign-in (tests). */
export function parkedReads(): number {
  return parked.size;
}

function waitForSignIn(signal?: AbortSignal | null): Promise<void> {
  return new Promise((resolve, reject) => {
    const abort = () => entry.fail(new DOMException("Запрос заменён более новым", "AbortError"));
    const done = () => { parked.delete(entry); signal?.removeEventListener("abort", abort); };
    const entry: Parked = { resume: () => { done(); resolve(); }, fail: (reason) => { done(); reject(reason); } };
    parked.add(entry);
    if (signal?.aborted) abort();
    else signal?.addEventListener("abort", abort, { once: true });
  });
}

function sessionChanged(reason: unknown): boolean {
  return reason instanceof ApiError && reason.status === 409
    && (reason.detail as { code?: unknown } | undefined)?.code === "session_changed";
}

function waitsForSignIn(path: string, method: string, reason: unknown): boolean {
  return sessionUser !== null && method === "GET" && path !== "/api/auth/me"
    && ((reason instanceof ApiError && reason.status === 401) || sessionChanged(reason));
}

let channel: BroadcastChannel | null | undefined;
function sessionChannel(): BroadcastChannel | null {
  if (channel === undefined) {
    channel = typeof BroadcastChannel === "function" ? new BroadcastChannel(SESSION_CHANNEL) : null;
    // Node (tests) keeps a process alive while a channel is open.
    (channel as unknown as { unref?: () => void } | null)?.unref?.();
  }
  return channel;
}

/** Tell the other tabs of this browser that the sign-in changed. */
export function announceSession() {
  try { sessionChannel()?.postMessage("changed"); } catch { /* a closed channel: the next request tells them anyway */ }
}

/** Another tab announced a sign-in, sign-out or switch; returns the unsubscribe. */
export function onSessionAnnounced(listener: () => void): () => void {
  const target = sessionChannel();
  if (!target) return () => undefined;
  const handler = () => listener();
  target.addEventListener("message", handler);
  return () => target.removeEventListener("message", handler);
}

/** «Failed to fetch» on a read, in Russian. Still a TypeError: screens test `instanceof TypeError` for «нет связи». */
export class NetworkError extends TypeError {
  constructor() {
    super(NO_CONNECTION);
    this.name = "NetworkError";
  }
}

const MAX_SIGN_IN_WAITS = 3;

export async function api<T>(path: string, init: ApiInit = {}): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();
  // A few sign-ins at most: a read the server keeps refusing fails instead of going round forever.
  for (let waits = 0; ; waits += 1) {
    try {
      return await requestOnce<T>(path, init);
    } catch (reason) {
      if (sessionChanged(reason)) window.dispatchEvent(new Event(SESSION_CHECK_EVENT));
      if (waits >= MAX_SIGN_IN_WAITS || !waitsForSignIn(path, method, reason)) throw reason;
      await waitForSignIn(init.signal);
    }
  }
}

async function requestOnce<T>(path: string, init: ApiInit): Promise<T> {
  const { timeoutMs, safe, blob, signal: outer, ...request } = init;
  if (!(safe ?? READ_METHODS.includes((request.method ?? "GET").toUpperCase()))) forgetVisitReads();
  const headers = new Headers(request.headers);
  // FormData (a file upload) sets its own multipart boundary — the header is left to the browser.
  if (request.body && !(request.body instanceof FormData) && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  const method = (request.method ?? "GET").toUpperCase();
  if (!READ_METHODS.includes(method)) {
    const csrf = cookie("__Host-erp_csrf") || cookie("erp_csrf");
    if (csrf) headers.set("X-CSRF-Token", csrf);
  }
  if (sessionUser && !headers.has(SESSION_USER_HEADER)) headers.set(SESSION_USER_HEADER, sessionUser);
  const reading = safe ?? READ_METHODS.includes(method);
  // A file upload has no deadline: a large scan over a slow link is not a hung request.
  const deadline = timeoutMs !== undefined ? timeoutMs
    : reading ? READ_DEADLINE_MS
      : request.body instanceof FormData ? null : WRITE_DEADLINE_MS;
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  let onAbort: (() => void) | undefined;
  // Settles only on the deadline or the caller's cancel; it races the request, so a fetch that ignores the signal ends too.
  const stop = new Promise<never>((_, reject) => {
    if (deadline) {
      timer = setTimeout(() => {
        controller.abort();
        reject(reading ? new ApiTimeoutError() : new UnknownResultError());
      }, deadline);
    }
    if (outer) {
      onAbort = () => {
        controller.abort();
        reject(new DOMException("Запрос заменён более новым", "AbortError"));
      };
      if (outer.aborted) onAbort();
      else outer.addEventListener("abort", onAbort, { once: true });
    }
  });
  async function send(): Promise<T> {
    const response = await fetch(path, { ...request, headers, credentials: "include", signal: controller.signal });
    if (connectionLost) {
      connectionLost = false;
      window.dispatchEvent(new Event(CONNECTION_RESTORED_EVENT));
    }
    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      if (response.status === 401 && path !== "/api/auth/login" && path !== "/api/auth/pin-login") {
        window.dispatchEvent(new Event(AUTH_REQUIRED_EVENT));
      }
      throw new ApiError(errorMessage(payload.detail, response.status), response.status, payload.detail, payload);
    }
    if (response.status === 204) return undefined as T;
    // `blob` — a picture (label preview PNG), not JSON.
    return (blob ? response.blob() : response.json()) as Promise<T>;
  }
  try {
    return await Promise.race([send(), stop]);
  } catch (reason) {
    if (reason instanceof TypeError) {
      connectionLost = true;
      // A write whose connection broke may still have been applied on the server: not a failure, an unknown result.
      throw reading ? new NetworkError() : new UnknownResultError();
    }
    throw reason;
  } finally {
    if (timer !== undefined) clearTimeout(timer);
    if (outer && onAbort) outer.removeEventListener("abort", onAbort);
    // a read shared while the write ran may hold the old state
    if (!reading) { forgetVisitReads(); for (const listener of [...visitClearedListeners]) listener(path); }
  }
}

/** A sign-in change done here: the other tabs are told once it succeeded. */
function announced<T>(change: Promise<T>): Promise<T> {
  return change.then((value) => { announceSession(); return value; });
}

export const identityApi = {
  me: () => api<Principal>("/api/auth/me"),
  // Sign-in, sign-out and the admin switch carry the target state: repeating them is harmless (`safe`).
  login: (login: string, password: string) =>
    announced(api<Principal>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ login, password }),
      safe: true,
    })),
  /** The PIN screen's list (open before sign-in): names only. */
  loginStaff: () => api<{ staff: LoginStaff[] }>("/api/auth/login-staff"),
  /** Active employees with departments for pickers of signed-in screens. */
  people: () => api<{ staff: PersonOption[] }>("/api/auth/people"),
  /** An empty PIN asks for «узнать PIN» (first sign-in); the answer is then a PinReveal, not a session. */
  pinLogin: (who: string, pin: string) =>
    announced(api<Principal | PinReveal>("/api/auth/pin-login", { method: "POST", body: JSON.stringify({ who, pin }), safe: true })),
  adminMode: (on: boolean) =>
    announced(api<Principal>("/api/auth/admin-mode", { method: "POST", body: JSON.stringify({ on }), safe: true })),
  logout: () => announced(api<void>("/api/auth/logout", { method: "POST", safe: true })),
  /** «Смотреть как сотрудник» (administrator only): the answer is the viewed employee's principal. */
  viewAs: (userId: string) =>
    announced(api<Principal>("/api/auth/view-as", { method: "POST", body: JSON.stringify({ user_id: userId }) })),
  /** «Вернуться к себе»: the own principal again. */
  stopViewAs: () => announced(api<Principal>("/api/auth/view-as", { method: "DELETE", safe: true })),
  profile:() => api<OwnProfile>("/api/auth/profile"),
  /** The signed-in person's own screen layouts (columns, order, widths) by view, e.g. «stock.grouped». */
  uiSettings: () => api<{ views: Record<string, unknown> }>("/api/auth/ui-settings"),
  saveUiSetting: (view: string, value: object) =>
    api<{ view: string; value: unknown }>(`/api/auth/ui-settings/${encodeURIComponent(view)}`, {
      method: "PUT", body: JSON.stringify({ value }), safe: true }),
  /** «По умолчанию»: the person's layout of the view is dropped. */
  resetUiSetting: (view: string) =>
    api<void>(`/api/auth/ui-settings/${encodeURIComponent(view)}`, { method: "DELETE", safe: true }),
  /** The own password; the employee's other sessions end (`closed_sessions` — how many), this one stays. */
  changePassword: (current: string, next: string) =>
    api<{ closed_sessions: number } | undefined>("/api/auth/password", { method: "POST", body: JSON.stringify({ current, new: next }) }),
  /** «Разрешительный ПИН» (владелец 29.10): only whether it is set and since when — the PIN never comes back. */
  approvalPin: () => api<ApprovalPinState>("/api/auth/approval-pin"),
  /** Sets or changes the own approval PIN; `current` — the account password or the login PIN. */
  setApprovalPin: (current: string, pin: string) =>
    api<ApprovalPinState>("/api/auth/approval-pin", { method: "POST", body: JSON.stringify({ current, pin }) }),
};

/** «Разрешительный ПИН»: задан ли и с какого момента (ISO, UTC). */
export interface ApprovalPinState {
  set: boolean;
  set_at: string | null;
}

/** The signed-in employee as the header shows them (SUPPLYMAP portalState_: role, department, site). */
export interface OwnProfile {
  name: string;
  login: string;
  email: string;
  department: string;
  /** Legacy position key; the level is `access_level`. */
  role: string;
  role_label: string;
  access_level?: string;
  access_level_label?: string;
  site: string;
  site_label: string;
  /** «Личная карточка»: кадровые поля, blank until the administrator fills them. */
  personnel_number?: string;
  job_title?: string;
  qualification?: string;
  job_since?: string | null;
  manager_id?: string | null;
  manager?: PersonRef | null;
  department_head?: PersonRef | null;
}

export interface PersonRef {
  id: string;
  name: string;
}

/** Кадровые поля «Личной карточки»: «» / null — не заполнено. `job_since` — ISO date (2026-10-04). */
export interface PersonnelFields {
  /** Табельный номер, unique (FRX-0017). */
  personnel_number: string;
  /** Должность. */
  job_title: string;
  /** Категория / квалификация. */
  qualification: string;
  /** В должности с. */
  job_since: string | null;
  /** Непосредственный руководитель (id сотрудника). */
  manager_id: string | null;
}

/** ID-8 «Сотрудники»: the directory as the administrator sees it. No password ever comes back. */
export interface Employee extends PersonnelFields {
  id: string;
  login: string;
  email: string;
  name: string;
  department: string;
  /** Уровень доступа (ключ) и его подпись; `role` — прежняя роль, один выпуск. */
  access_level: string;
  access_level_label?: string;
  role?: string;
  site: string;
  active: boolean;
  /** «Монтажник (работает в цеху)» и «Мастер площадки»: флаги человека, не уровня. */
  shop_worker: boolean;
  site_master: boolean;
  /** portalStaffGet `pinSet`: a PIN is assigned (the PIN itself never comes back). */
  pin_set?: boolean;
  /** «Разрешительный ПИН»: задан ли и когда; задаёт сам сотрудник, администратор только сбрасывает. */
  approval_pin_set?: boolean;
  approval_pin_set_at?: string | null;
  /** Вход закрыт после 10 неверных попыток — до этого момента (ISO, UTC); null — не заблокирован. */
  login_locked_until?: string | null;
}

/** Уровень доступа; `full` — суперадминистратор и администратор: всегда полный доступ, матрица их не меняет. */
export interface AccessLevel {
  key: string;
  label: string;
  full: boolean;
}

export interface StaffDirectory {
  users: Employee[];
  departments: string[];
  /** Отдел → id руководителя (только отделы с руководителем). */
  department_heads: Record<string, string>;
  levels: AccessLevel[];
  sites: Array<{ code: string; city: string }>;
  /** Устройства (адреса), закрытые лимитом неверных входов, — снимаются только все разом. */
  locked_devices?: number;
}

export interface EmployeeCreate extends PersonnelFields {
  login: string;
  email: string;
  name: string;
  department: string;
  access_level: string;
  site: string;
  password: string;
  /** 6–8 digits; empty — no PIN yet. */
  pin: string;
  shop_worker: boolean;
  site_master: boolean;
}

/** A personnel field left out stays as stored; «» / null clears it. A flag left out stays as stored too (it still
 *  follows the old role rule); true / false sets it. */
export interface EmployeeUpdate extends Partial<PersonnelFields> {
  name: string;
  department: string;
  access_level: string;
  site: string;
  active: boolean;
  password?: string | null;
  pin?: string | null;
  shop_worker?: boolean;
  site_master?: boolean;
}

export const staffApi = {
  directory: () => api<StaffDirectory>("/api/auth/staff"),
  create: (payload: EmployeeCreate) =>
    api<{ user: Employee; pin: string }>("/api/auth/staff", { method: "POST", body: JSON.stringify(payload) }),
  update: (id: string, payload: EmployeeUpdate) =>
    api<{ user: Employee }>(`/api/auth/staff/${encodeURIComponent(id)}`, { method: "PUT", body: JSON.stringify(payload) }),
  /** «Сбросить разрешительный ПИН» (только администратор, в журнал): `reset` false — он и не был задан. */
  resetApprovalPin: (id: string) =>
    api<ApprovalPinState & { reset: boolean }>(`/api/auth/staff/${encodeURIComponent(id)}/approval-pin`, { method: "DELETE" }),
  /** «Снять блокировку входа» (только администратор, в журнал): `released` 0 — блокировки уже не было. */
  releaseLoginLock: (id: string) =>
    api<{ released: number }>(`/api/auth/staff/${encodeURIComponent(id)}/login-lock/release`, { method: "POST" }),
  /** «Снять все блокировки входа»: учётки, устройства и общий счётчик (в журнал). */
  releaseAllLoginLocks: () => api<{ released: number }>("/api/auth/login-locks/release", { method: "POST", body: "{}" }),
  /** Erases an employee without history; one with history is switched off and hidden (`deleted: false`). */
  remove: (id: string) =>
    api<{ user: Employee; deleted: boolean }>(`/api/auth/staff/${encodeURIComponent(id)}`, { method: "DELETE" }),
  saveDepartments: (departments: string[]) =>
    api<{ departments: string[] }>("/api/auth/departments", { method: "PUT", body: JSON.stringify({ departments }) }),
  renameDepartment: (source: string, target: string) =>
    api<{ departments: string[]; users: number }>("/api/auth/departments/rename", {
      method: "POST",
      body: JSON.stringify({ source, target }),
    }),
  /** Руководитель отдела; `headId` null — без руководителя. */
  setDepartmentHead: (department: string, headId: string | null) =>
    api<{ departments: string[]; department_heads: Record<string, string> }>("/api/auth/departments/head", {
      method: "PUT",
      body: JSON.stringify({ department, head_id: headId }),
    }),
};

/** NAV-ACCESS «Доступы»: a stored cell. In the level matrix an absent / "" cell is closed; in a person's
 *  exceptions it is «как у уровня» and `none` closes the section. */
export type AccessSetting = "none" | "view" | "edit";
export type AccessRow = Partial<Record<string, AccessSetting>>;

export interface AccessUser {
  id: string;
  login: string;
  name: string;
  /** Уровень доступа человека (ключ); `role` — прежняя роль. */
  access_level: string;
  role?: string;
  active: boolean;
  /** Личные исключения поверх уровня. */
  access: AccessRow;
}

export interface AccessOverview {
  sections: Array<{ key: string; label: string }>;
  levels: AccessLevel[];
  /** What a level has with nothing stored: superadmin / admin — everything on edit, any other level — closed. */
  defaults: Record<string, Partial<Record<string, AccessMode>>>;
  /** Рекомендованные строки уровней (план доступов). */
  seed?: Record<string, AccessRow>;
  /** Stored rows of the levels the matrix drives (not superadmin / admin). */
  matrix: Record<string, AccessRow>;
  users: AccessUser[];
}

export const accessApi = {
  overview: () => api<AccessOverview>("/api/auth/access"),
  saveLevels: (matrix: Record<string, AccessRow>) =>
    api<{ matrix: Record<string, AccessRow> }>("/api/auth/access/levels", { method: "PUT", body: JSON.stringify({ matrix }) }),
  saveUser: (id: string, access: AccessRow) =>
    api<{ user_id: string; access: AccessRow }>(`/api/auth/access/users/${encodeURIComponent(id)}`, {
      method: "PUT",
      body: JSON.stringify({ access }),
    }),
};

export const internalProjectsApi = {
  list: () => api<{ projects: InternalProject[] }>("/api/purchasing/internal-projects"),
  create: (body: { name: string; purpose: string; responsible_id?: string | null; note?: string | null }) =>
    api<InternalProject>("/api/purchasing/internal-projects", { method: "POST", body: JSON.stringify(body) }),
  close: (id: string) => api<InternalProject>(`/api/purchasing/internal-projects/${id}/close`, { method: "POST" }),
  reopen: (id: string) => api<InternalProject>(`/api/purchasing/internal-projects/${id}/reopen`, { method: "POST" }),
};

export const requestsApi = {
  schema: () => api<RequestSchema>("/api/requests/schema"),
  list: (q = "", signal?: AbortSignal) =>
    api<{ requests: RequestRow[] }>(q ? `/api/requests?q=${encodeURIComponent(q)}` : "/api/requests", { signal }),
  /** RQ-MINE: server-side filter by the authenticated initiator, paginated (replaces the client-side
   *  name match over the latest 200 rows). */
  mine: (limit: number, offset: number, q = "", signal?: AbortSignal) =>
    api<MineRequestsResult>(
      `/api/requests/mine?limit=${limit}&offset=${offset}${q ? `&q=${encodeURIComponent(q)}` : ""}`,
      { signal },
    ),
  create: (request: Record<string, unknown>, idempotencyKey: string) =>
    api<{ requests: RequestRow[] }>("/api/requests", {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify({ requests: [request] }),
    }),
  /** RQ-IMPORT-UI «Вставить из Excel»: one create call, every pasted position at once. */
  createMany: (requests: Record<string, unknown>[], idempotencyKey: string) =>
    api<{ requests: RequestRow[] }>("/api/requests", {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify({ requests }),
    }),
  handoff: (requestIds: string[], retransfer = false) =>
    api<{ accepted: unknown[] }>("/api/requests/handoff", {
      method: "POST",
      body: JSON.stringify({ request_ids: requestIds, retransfer }),
    }),
  /** «Из расчёта» as SUPPLYMAP `portalExtractFromCalc`: the server reads the linked calculation sheet. */
  importFromLink: (url: string) =>
    api<CalcImportPreview>("/api/requests/import/calc", {
      method: "POST",
      body: JSON.stringify({ url }),
      // A preview writes nothing; reading a Google sheet may take longer than a plain read.
      safe: true,
      timeoutMs: 60_000,
    }),
  /** Fallback when the server has no Google key: the ЗКП range pasted as a grid. */
  importParse: (grid: Array<Array<string | null>>) =>
    api<CalcImportPreview>("/api/requests/import/parse", {
      method: "POST",
      body: JSON.stringify({ grid }),
      safe: true,
    }),
  importCreate: (
    payload: {
      project: string;
      purpose: string;
      delivery_point: string;
      procurement_deadline: string;
      items: Array<Record<string, unknown>>;
    },
    idempotencyKey: string,
  ) =>
    api<{ requests: RequestRow[]; warnings: string[] }>("/api/requests/import", {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify(payload),
    }),
};

export type KpRowInput = {
  line_id: string;
  version: number;
  actual_quantity: string | null;
  actual_unit: string | null;
  currency: string | null;
  driver?: MoneyDriver;
  price: string | null;
  vat_rate: string | null;
  price_with_vat: string | null;
  sum: string | null;
  invoice_item_name: string | null;
  invoice_number: string | null;
  invoice_date: string | null;
  expected_arrival: string | null;
};

export type KpMatch = { line_id: string; name: string; qty: string; price: string; vat: string };

export type OrderLineRef = { line_id: string; version: number };

/** «Вставить счёт» / «Вставить КП»: what the server read from the file, matched to the order's lines. */
export type OrderDocumentKind = "invoice" | "kp";
export type MatchConfidence = "article" | "name" | "weak" | null;

export interface RecognizedOrderLine {
  line_id: string;
  legacy_id: string;
  version: number;
  price_with_vat: string | null;
  price: string | null;
  vat_rate: string | null;
  quantity: string | null;
  unit: string | null;
  sum: string | null;
  matched_name: string | null;
  confidence: MatchConfidence;
  /** Кол-во или ед. в документе расходятся со строкой. */
  warnings?: string[];
}

export interface OrderDocumentRecognition {
  file: { url: string; name: string };
  kind: OrderDocumentKind;
  invoice_number: string | null;
  invoice_date: string | null;
  /** Продавец и его ИНН, как их называет PDF счёта; пусто — не найдены. */
  seller_name?: string;
  seller_inn?: string;
  /** Продавец в счёте не поставщик заказа — предупреждение, не запрет. */
  seller_warning?: string;
  currency: string | null;
  /** false — цены не читаются автоматически (скан без текста, валюта); `hint` говорит, что делать. */
  auto?: boolean;
  hint?: string;
  lines: RecognizedOrderLine[];
  unmatched_items: { name: string; quantity: string | null; price_with_vat: string | null }[];
  unmatched_lines: string[];
  totals: { sum: string | null; vat: string | null; sum_with_vat: string | null } | null;
}

export interface ApplyOrderDocumentInput {
  kind: OrderDocumentKind;
  file_url: string;
  invoice_number?: string | null;
  invoice_date?: string | null;
  expected_arrival?: string | null;
  /** `invoice_item_name` — «Наименование в счёте»; пусто — сервер берёт название с сайта поставщика. */
  lines: (OrderLineRef & { price_with_vat: string | null; invoice_item_name?: string | null })[];
}

/** Вид файла строки закупки: разрешение (на замену) или документ качества. */
export type ProcurementFileKind = "permit" | "quality";

export interface ProcurementFile {
  id: string;
  kind: ProcurementFileKind;
  file_name: string;
  url: string;
  uploaded_by: string;
  uploaded_at: string;
}

/** Позиция счёта, как её прочитал разборщик Roller_Buyer: цена и сумма в копейках, как напечатаны (с НДС или без). */
export interface InvoiceReadingLine {
  seq: number;
  name: string;
  article: string;
  qty: number | null;
  unit: string;
  price: number | null;
  sum: number | null;
}

/** Полный разбор счёта из текста PDF: шапка с деньгами (копейки), позиции, замечания разбора. */
export interface InvoiceReading {
  number: string | null;
  date: string | null;
  seller_name: string | null;
  seller_inn: string | null;
  total: number | null;
  vat: number | null;
  vat_free: boolean;
  /** Текста в файле нет (скан, фото) — разбирать нечего. */
  scan: boolean;
  lines: InvoiceReadingLine[];
  issues: string[];
}

/** Что сверить: продавец против поставщика заказа, сумма против строк, позиции против строк заказа. */
export interface InvoiceCheck {
  kind: "seller" | "total" | "lines";
  level: "ok" | "warning" | "info";
  text: string;
}

export interface InvoiceUpload {
  url: string;
  file_name: string;
  invoice_number: string;
  invoice_date: string;
  hint: string;
  reading?: InvoiceReading;
  checks?: InvoiceCheck[];
}

// «Мои позиции» / «Режим просмотра»: большие страницы — тысячи строк за 1–5 запросов, а не за 50.
const PROCUREMENT_QUEUE_PAGE = 500;

export const procurementApi = {
  kpOrder: (reference: string) =>
    api<{ order_reference: string; lines: ProcurementLine[] }>(
      `/api/procurement/kp?reference=${encodeURIComponent(reference)}`,
    ),
  parseKp: (reference: string, fileName: string, contentBase64: string) =>
    api<{ matches: KpMatch[]; not_found: string[]; items: Omit<KpMatch, "line_id">[] }>(
      "/api/procurement/kp/parse",
      {
        method: "POST",
        body: JSON.stringify({ order_reference: reference, file_name: fileName, content_base64: contentBase64 }),
      },
    ),
  saveKp: (reference: string, rows: KpRowInput[], invoiceUrl: string, manualExchangeRate?: string) =>
    api<{ lines: ProcurementLine[]; invoice_error: string; warnings?: string[] }>("/api/procurement/kp", {
      method: "POST",
      body: JSON.stringify({
        order_reference: reference,
        rows,
        invoice_url: invoiceUrl || null,
        manual_exchange_rate: manualExchangeRate || null,
      }),
    }),
  available: (after?: string) =>
    api<{ lines: ProcurementLine[]; next_cursor: string | null }>(
      `/api/procurement/available${after ? `?after=${encodeURIComponent(after)}` : ""}`,
    ),
  mine: (after?: string) =>
    api<{ lines: ProcurementLine[]; next_cursor: string | null }>(
      `/api/procurement/mine?limit=${PROCUREMENT_QUEUE_PAGE}${after ? `&after=${encodeURIComponent(after)}` : ""}`,
    ),
  // «Режим просмотра» (ID-6): every buyer's lines in work — the read-only «что едет».
  inWork: (after?: string) =>
    api<{ lines: ProcurementLine[]; next_cursor: string | null }>(
      `/api/procurement/in-work?limit=${PROCUREMENT_QUEUE_PAGE}${after ? `&after=${encodeURIComponent(after)}` : ""}`,
    ),
  // Весь лист закупки: все статусы и закупщики, поиск и отбор на сервере, страницы по курсору.
  sheet: (filters: { q?: string; status?: string; buyer?: string }, after?: string) => {
    const params = new URLSearchParams();
    if (filters.q) params.set("q", filters.q);
    if (filters.status) params.set("status", filters.status);
    if (filters.buyer) params.set("buyer", filters.buyer);
    if (after) params.set("after", after);
    const query = params.toString();
    return api<{ lines: ProcurementLine[]; next_cursor: string | null; buyers: string[] }>(
      `/api/procurement/lines${query ? `?${query}` : ""}`,
    );
  },
  // PR-11 portalPurchaseBySupplier: открытые строки всех закупщиков и порядок этапов.
  bySupplier: () => api<{ lines: ProcurementLine[]; stages: string[] }>("/api/procurement/by-supplier"),
  meta: () => api<{ units: string[]; statuses: string[] }>("/api/procurement/meta"),
  // portalSavePurchaseFacts: отмеченные строки одним вызовом.
  saveFactsBatch: (rows: Record<string, unknown>[]) =>
    api<{
      lines: ProcurementLine[];
      saved: number;
      ready: number;
      skipped: string[];
      failed: { legacy_id: string; error: string }[];
    }>("/api/procurement/facts", { method: "POST", body: JSON.stringify({ rows }) }),
  /** Файл счёта или КП по заказу → цены строк, № и дата, распознанные сервером (ничего в строки не пишет). */
  recognizeOrderDocument: async (orderNumber: string, file: File, kind: OrderDocumentKind) => {
    // Файл — base64 в JSON, как у загрузки счёта строки (сервер без multipart).
    const content = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result).split(",")[1] ?? "");
      reader.onerror = () => reject(new Error("Не удалось прочитать файл"));
      reader.readAsDataURL(file);
    });
    return api<OrderDocumentRecognition>(`/api/procurement/orders/${encodeURIComponent(orderNumber)}/recognize`, {
      method: "POST",
      body: JSON.stringify({ kind, file_name: file.name, content_type: file.type || "application/octet-stream", content_base64: content }),
    });
  },
  /** Проверенные цены документа — все строки заказа или ни одной (409 — набор устарел, 422 — сервер называет строку).
   *  КП: цены, строки остаются «Жду счет»; счёт: цены и счёт, строки уходят «В оплату». */
  applyOrderDocument: (orderNumber: string, input: ApplyOrderDocumentInput) =>
    api<{ lines: ProcurementLine[]; warnings?: string[] }>(`/api/procurement/orders/${encodeURIComponent(orderNumber)}/apply-document`, {
      method: "POST",
      body: JSON.stringify(input),
    }),
  /** «Оплачено» по заказу: все строки «В оплату» → «В пути»; 409 `manual_rate_required` — ЦБ молчит, нужен курс. */
  orderPaid: (orderNumber: string, lines: OrderLineRef[], manualExchangeRate?: string) =>
    api<{ lines: ProcurementLine[] }>(`/api/procurement/orders/${encodeURIComponent(orderNumber)}/paid`, {
      method: "POST",
      body: JSON.stringify(manualExchangeRate ? { lines, manual_exchange_rate: manualExchangeRate } : { lines }),
    }),
  take: (lineIds: string[]) =>
    api<{ lines: ProcurementLine[]; skipped?: string[] }>("/api/procurement/take", {
      method: "POST",
      body: JSON.stringify({ line_ids: lineIds }),
    }),
  save: (lineId: string, facts: Record<string, unknown>) =>
    api<{ line: ProcurementLine }>(`/api/procurement/${lineId}/facts`, {
      method: "PATCH",
      body: JSON.stringify(facts),
    }),
  /** Без списка — все свои строки «Готов к запросу»; со списком — только отмеченные. */
  buildSupplierRequests: (lineIds?: string[]) =>
    api<SupplierRequestsResult>("/api/procurement/supplier-requests", lineIds
      ? { method: "POST", body: JSON.stringify({ line_ids: lineIds }) }
      : { method: "POST" }),
  setReplacement: (
    lineId: string,
    version: number,
    replacement: boolean,
    decision: "Разрешено" | "Запрещено" | null,
  ) =>
    api<{ line: ProcurementLine }>(`/api/procurement/${lineId}/replacement`, {
      method: "PATCH",
      body: JSON.stringify({ version, replacement, decision }),
    }),
  setTraceability: (lineId: string, version: number, trace: ProcurementTraceabilityInput) =>
    api<{ line: ProcurementLine }>(`/api/procurement/${lineId}/traceability`, {
      method: "PATCH",
      body: JSON.stringify({ version, ...trace }),
    }),
  setNote: (lineId: string, version: number, note: string) =>
    api<{ line: ProcurementLine }>(`/api/procurement/${lineId}/note`, {
      method: "PATCH",
      body: JSON.stringify({ version, note }),
    }),
  setDatasheet: (lineId: string, version: number, datasheet: string) =>
    api<{ line: ProcurementLine }>(`/api/procurement/${lineId}/datasheet`, {
      method: "PATCH",
      body: JSON.stringify({ version, datasheet }),
    }),
  /** Файл разрешения или документа качества к строке; документ качества ставит «Док. качества: Да». */
  uploadLineFile: (lineId: string, kind: ProcurementFileKind, file: { name: string; type: string; base64: string }) =>
    api<{ file: ProcurementFile; line: ProcurementLine }>(`/api/procurement/${lineId}/files`, {
      method: "POST",
      body: JSON.stringify({ kind, file_name: file.name, content_type: file.type, content_base64: file.base64 }),
    }),
  setExpectedArrival: (lineId: string, version: number, expectedArrival: string) =>
    api<{ line: ProcurementLine }>(`/api/procurement/${lineId}/expected-arrival`, {
      method: "PATCH",
      body: JSON.stringify({ version, expected_arrival: expectedArrival }),
    }),
  /** ФАКТ. ДАТА руками (необязательно): пустая строка стирает дату. */
  setActualArrival: (lineId: string, version: number, actualArrival: string) =>
    api<{ line: ProcurementLine }>(`/api/procurement/${lineId}/actual-arrival`, {
      method: "PATCH",
      body: JSON.stringify({ version, actual_arrival: actualArrival || null }),
    }),
  replacementPermissionSheet: (lineId: string) =>
    api<{ sheet: PrintSheet }>(`/api/procurement/${lineId}/replacement-permission`),
  recordInvoice: (
    lineId: string,
    version: number,
    invoiceUrl: string,
    expectedArrival: string,
    invoiceNumber = "",
    invoiceDate = "",
  ) =>
    api<{ line: ProcurementLine; warnings?: string[] }>(`/api/procurement/${lineId}/invoice`, {
      method: "POST",
      body: JSON.stringify({
        version,
        invoice_url: invoiceUrl,
        expected_arrival: expectedArrival,
        invoice_number: invoiceNumber.trim() || null,
        invoice_date: invoiceDate || null,
      }),
    }),
  /** Invoices.gs `uploadInvoice`: the file goes to ERP storage; № and date come back recognised for the form. */
  uploadInvoiceFile: (lineId: string, file: { name: string; type: string; base64: string }) =>
    api<InvoiceUpload>("/api/procurement/invoice-files", {
      method: "POST",
      body: JSON.stringify({ line_id: lineId, file_name: file.name, content_type: file.type, content_base64: file.base64 }),
    }),
  replaceInvoice: (
    lineId: string,
    version: number,
    invoiceUrl: string,
    invoiceNumber: string,
    invoiceDate: string,
  ) =>
    api<{ line: ProcurementLine; warnings?: string[] }>(`/api/procurement/${lineId}/invoice/replace`, {
      method: "POST",
      body: JSON.stringify({
        version,
        invoice_url: invoiceUrl,
        invoice_number: invoiceNumber.trim() || null,
        invoice_date: invoiceDate || null,
      }),
    }),
  saveMoney: (lineId: string, version: number, money: ProcurementMoneyInput) =>
    api<{ line: ProcurementLine }>(`/api/procurement/${lineId}/money`, {
      method: "PATCH",
      body: JSON.stringify({ version, ...money }),
    }),
  markPaid: (lineId: string, version: number, manualExchangeRate?: string) =>
    api<{ line: ProcurementLine }>(`/api/procurement/${lineId}/paid`, {
      method: "POST",
      body: JSON.stringify(
        manualExchangeRate ? { version, manual_exchange_rate: manualExchangeRate } : { version },
      ),
    }),
  reconcileRate: (lineId: string, version: number) =>
    api<{ line: ProcurementLine }>(`/api/procurement/${lineId}/exchange-rate/reconcile`, {
      method: "POST",
      body: JSON.stringify({ version }),
    }),
  confirmBackorder: (lineId: string, version: number, expectedArrival: string) =>
    api<{ line: ProcurementLine }>(`/api/procurement/${lineId}/backorder/confirm`, {
      method: "POST",
      body: JSON.stringify({ version, expected_arrival: expectedArrival }),
    }),
  // Ручного «На согласование» нет (владелец, 04.10): сервер отвечает 422. Выход остаётся для строк,
  // поставленных туда раньше.
  resumeFromApproval: (lineId: string, version: number) =>
    api<{ line: ProcurementLine }>(`/api/procurement/${lineId}/approval/resume`, {
      method: "POST",
      body: JSON.stringify({ version }),
    }),
  cancelLine: (lineId: string, version: number) =>
    api<{ line: ProcurementLine }>(`/api/procurement/${lineId}/cancel`, {
      method: "POST",
      body: JSON.stringify({ version }),
    }),
  cancelBackorder: (lineId: string, version: number) =>
    api<{ line: ProcurementLine }>(`/api/procurement/${lineId}/backorder/cancel`, {
      method: "POST",
      body: JSON.stringify({ version }),
    }),
  split: (lineId: string, version: number, copies: number) =>
    api<{ line: ProcurementLine; copies: ProcurementLine[] }>(`/api/procurement/${lineId}/split`, {
      method: "POST",
      body: JSON.stringify({ version, copies }),
    }),
};

export interface ReceivingQuery {
  after?: string;
  preset?: "open" | "to_stock" | "done" | "archive" | "all";
  status?: string[];
  limit?: number;
}

export type DeliveryDeviation = "none" | "brak" | "peresort" | "no_quality_doc" | "expired";

export interface DeliveryLinePayload extends GrnInput {
  id: string;
  version: number;
  document_quantity?: string;
  fact_quantity?: string;
  storage_location?: string;
  deviation?: DeliveryDeviation;
  deviation_quantity?: string;
  expiry_date?: string;
}
/** A line of «Принять по УПД»; `read_quantity` — the doubtful quantity as it was read, answered in the window: for the journal. */
export interface UpdDeliveryLinePayload extends DeliveryLinePayload {
  read_quantity?: string;
  /** the УПД rows on this line as printed: the server compares the colour of a wire with the name the lot will get; absent —
   *  only from a window older than the field */
  upd_rows?: Array<{ article: string; name: string }>;
  /** the storekeeper answered about the colour of a wire: the ordered one came */
  confirm_color?: boolean;
  /** …the ordered mark and size; sent for every wire: absent — a window that does not ask about them */
  confirm_size?: boolean;
}

export interface DeliveryPayload {
  lines: DeliveryLinePayload[];
  shipping_document_url: string | null;
  /** УПД необязателен: часто приходит по ЭДО позже («Внести УПД»). */
  document_number?: string;
  document_date?: string | null;
  warehouse?: string;
}

/** «Принять по УПД»: how a waiting line was found — по счёту / по артикулу / по названию / слабое. */
export type UpdConfidence = "invoice" | "article" | "name" | "weak" | "";

export interface UpdProposalLine {
  line: ReceivingLine;
  ticked: boolean;
  /** «По УПД» from the share-out; "" — the line is not on this УПД */
  document_quantity: string;
  confidence: UpdConfidence;
  by_invoice: boolean;
  /** the quantity read is doubtful: `document_quantity` is empty, `read_quantity` is what was read — to confirm or retype */
  check?: boolean;
  read_quantity?: string;
  /** a hookup wire: the colours of the name its LOT will get (`colors`), of each text of the order (`says`: «артикуле»,
   *  «заказе», «счёте»); `ticks` — nothing but the colour holds the tick back */
  wire?: boolean;
  colors?: string[];
  says?: Array<[string, string[]]>;
  ticks?: boolean;
  /** the series and size the lot will be called by; the printed marks that are another wire, each with its question */
  mark?: string;
  another_wire?: Record<string, string>;
  /** the УПД rows (indexes into `rows`) this line takes, with their share */
  rows: { index: number; quantity: string }[];
  warnings: string[];
}

export interface UpdProposalRow {
  index: number;
  article: string;
  name: string;
  upd_name: string;
  quantity: string;
  unit: string;
  invoice_quantity: string;
  invoice_unit: string;
  check?: boolean;
  /** a hookup wire, the colours, the series and size printed */
  wire?: boolean;
  colors?: string[];
  mark?: string;
  /** receiving line ids the row went to */
  lines: string[];
  confidence: UpdConfidence;
}

/** The recognised УПД laid over the waiting list: the delivery pre-filled. */
export interface UpdProposal {
  supplier: string;
  warehouse: string;
  other_warehouses: { warehouse: string; matched: number }[];
  invoice_numbers: string[];
  lines: UpdProposalLine[];
  rows: UpdProposalRow[];
  unmatched: number[];
  matched: number;
  orders: string[];
}

export interface UpdAcceptPayload extends DeliveryPayload {
  scan_file: string;
  recognised: WarehouseReceiptScan["recognised"];
}

export const receivingApi = {
  /** `preset` (open / to_stock / done / archive / all) and the repeatable `status` filter on the server. */
  list: (options: string | ReceivingQuery = {}) => {
    const { after, preset, status = [], limit } = typeof options === "string" ? { after: options } as ReceivingQuery : options;
    const query = new URLSearchParams();
    if (after) query.set("after", after);
    if (preset) query.set("preset", preset);
    for (const value of status) query.append("status", value);
    if (limit) query.set("limit", String(limit));
    const text = query.toString();
    return api<{ lines: ReceivingLine[]; next_cursor: string | null }>(`/api/receiving${text ? `?${text}` : ""}`);
  },
  /** «Провести поставку»: один УПД, позиции одного поставщика на один склад; количества — только при расхождении. */
  acceptDelivery: (payload: DeliveryPayload) =>
    api<{ delivery_id: string; lines: ReceivingLine[] }>("/api/receiving/deliveries", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  /** «Принять по УПД»: скан со сканера ПК склада, файл, «+ Страница» — та же очередь и то же распознавание, что
   *  у «Склад → Поставка», под правом «Приёмка». */
  updScan: {
    startScanJob: (agentId?: string, targetScanner?: string) =>
      api<WarehouseScanStart>("/api/receiving/upd/scan-jobs", { method: "POST", body: JSON.stringify({ agent_id: agentId ?? "", ...(targetScanner ? { target_scanner: targetScanner } : {}) }) }),
    scanJob: (id: string) => api<WarehouseScanJob>(`/api/receiving/upd/scan-jobs/${encodeURIComponent(id)}`),
    cancelScanJob: (id: string) => api<WarehouseScanJob>(`/api/receiving/upd/scan-jobs/${encodeURIComponent(id)}`, { method: "DELETE" }),
    scanFile: (file: File) => {
      const form = new FormData();
      form.append("file", file);
      return api<WarehouseScanJob>("/api/receiving/upd/scan", { method: "POST", body: form });
    },
    mergeScans: (files: string[]) =>
      api<WarehouseScanJob>("/api/receiving/upd/scan-merge", { method: "POST", body: JSON.stringify({ files }) }),
  },
  /** Распознанный УПД поверх листа ожидания: какая это поставка, с отмеченными строками и «По УПД». */
  updProposal: (scan: Pick<WarehouseReceiptScan, "recognised" | "lines">, options: { warehouse?: string; supplier?: string } = {}) =>
    api<UpdProposal>("/api/receiving/upd/proposal", {
      method: "POST",
      body: JSON.stringify({
        recognised: scan.recognised,
        lines: scan.lines.map((item) => ({
          article: item.article ?? "", name: item.name ?? "", upd_name: item.upd_name ?? "", quantity: item.quantity ?? "",
          unit: item.unit ?? "", invoice_quantity: item.invoice_quantity ?? "", invoice_unit: item.invoice_unit ?? "",
          supplier_code: item.supplier_code ?? "", check: item.check ?? "", ...(item.fits ? { fits: item.fits } : {}),
        })),
        ...(options.warehouse ? { warehouse: options.warehouse } : {}),
        ...(options.supplier ? { supplier: options.supplier } : {}),
      }),
    }),
  /** «Провести поставку» по УПД: скан становится УПД принятых строк и уходит в «Реестр УПД». */
  acceptByUpd: (payload: UpdAcceptPayload) =>
    api<{ delivery_id: string; lines: ReceivingLine[]; upd_file: string; registry: { status: string } | null }>(
      "/api/receiving/upd/accept", { method: "POST", body: JSON.stringify(payload) }),
  /** WH-6: «Принято» без места на складе — печатный бланк через тот же механизм, что FF-8 (print.ts). */
  putawaySheet: () => api<{ sheet: PrintSheet }>("/api/receiving/putaway-sheet"),
  inspect: (lineId: string, payload: Record<string, unknown>) =>
    api<{ line: ReceivingLine; lines?: ReceivingLine[] }>(`/api/receiving/${lineId}/inspect`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  /** «Внести УПД»: один документ на несколько позиций заказа, всё или ничего. */
  attachDocuments: (
    lines: { id: string; version: number }[],
    payload: { shipping_document_url: string | null; document_number: string; document_date: string | null },
  ) =>
    api<{ lines: ReceivingLine[] }>("/api/receiving/documents", {
      method: "POST",
      body: JSON.stringify({ lines, ...payload }),
    }),
  place: (lineId: string, version: number, storageLocation: string) =>
    api<{ line: ReceivingLine }>(`/api/receiving/${lineId}/place`, {
      method: "POST",
      body: JSON.stringify({ version, storage_location: storageLocation }),
    }),
  /** RC-8 «Разукомплектовка (пакеты)»: принятая строка делится на пакеты с общим ГРН до раскладки. */
  unpack: (lineId: string, version: number, quantities: string[]) =>
    api<{ lines: ReceivingLine[] }>(`/api/receiving/${lineId}/unpack`, {
      method: "POST",
      body: JSON.stringify({ version, quantities }),
    }),
  /** УПД/М-15 or the quality document into the ERP storage; the returned link goes into the ВК form. */
  uploadFile: (lineId: string, kind: "upd" | "quality", file: { name: string; type: string; base64: string }) =>
    api<{ url: string; file_name: string; size: number }>("/api/receiving/files", {
      method: "POST",
      body: JSON.stringify({ line_id: lineId, kind, file_name: file.name, content_type: file.type, content_base64: file.base64 }),
    }),
  actSheet: (lineId: string, kind: string) =>
    api<{ sheet: PrintSheet }>(`/api/receiving/${lineId}/acts/${kind}`),
  openVkRevision: (lineId: string, version: number) =>
    api<{ archived: ReceivingLine; line: ReceivingLine }>(`/api/receiving/${lineId}/vk-revision`, {
      method: "POST",
      body: JSON.stringify({ version }),
    }),
  supplierReturnCandidates: () =>
    api<{ lines: SupplierReturnCandidate[]; reasons: string[]; modes: Record<string, string> }>(
      "/api/receiving/supplier-return",
    ),
  returnToSupplier: (payload: SupplierReturnPayload) =>
    api<{ lines: ReceivingLine[]; writeoffs: number; notes: string[]; message: string }>(
      "/api/receiving/supplier-return",
      { method: "POST", body: JSON.stringify(payload) },
    ),
};

/** Sums of a group split by unit: metres, pieces and packs are never added together. */
export type WarehouseUnitTotal = { unit: string; balance: string; reserved: string; available: string };
export type WarehouseTotal = { balance: string; reserved: string; available: string; lots: number; units: string[]; by_unit?: WarehouseUnitTotal[] };
export type WarehouseTotals = {
  group: string;
  groups: Array<WarehouseTotal & { group: string; articles: number }>;
  articles: Array<WarehouseTotal & { group: string; article: string }>;
};

export const warehouseApi = {
  materialOwners: () => api<{owners: MaterialOwner[]}>("/api/stock/material-owners"),
  createMaterialOwner: (display_name: string, legal_identity: string) => api<{owner: MaterialOwner}>("/api/stock/material-owners", {method: "POST", body: JSON.stringify({display_name, legal_identity})}),
  decideQuality: (lot: WarehouseLot, state: QualityState, basis: string) => api<{lot: WarehouseLot}>(`/api/stock/batches/${encodeURIComponent(lot.id)}/quality`, {method: "POST", body: JSON.stringify({version: lot.version, quality_version: lot.quality_version, state, basis})}),
  list: ({ after, query = "", includeZero = false, warehouse = "", sort = "", desc = false, group = "" }: {
    after?: string;
    query?: string;
    includeZero?: boolean;
    warehouse?: string;
    /** The column of the grouped table: the server orders the whole filter by it before the page is cut. */
    sort?: string;
    desc?: boolean;
    group?: string;
  } = {}) => {
    const params = new URLSearchParams();
    if (after) params.set("after", after);
    if (sort) {
      params.set("sort", sort);
      if (desc) params.set("desc", "true");
      if (group) params.set("group", group);
    }
    if (query.trim()) params.set("q", query.trim());
    if (includeZero) params.set("zero", "true");
    if (warehouse) params.set("warehouse", warehouse);
    const suffix = params.size ? `?${params}` : "";
    return api<{ lots: WarehouseLot[]; total: number; truncated: number; next_cursor: string | null }>(`/api/stock${suffix}`);
  },
  /** Sums per group and per article of a group over ALL lots of the filter (not just the loaded pages). */
  totals: ({ group = "", query = "", includeZero = false, warehouse = "" }: {
    group?: string;
    query?: string;
    includeZero?: boolean;
    warehouse?: string;
  } = {}) => {
    const params = new URLSearchParams();
    if (group) params.set("group", group);
    if (query.trim()) params.set("q", query.trim());
    if (includeZero) params.set("zero", "true");
    if (warehouse) params.set("warehouse", warehouse);
    const suffix = params.size ? `?${params}` : "";
    return api<WarehouseTotals>(`/api/stock/totals${suffix}`);
  },
  scan: (code: string) => api<WarehouseScan>(`/api/stock/scan?code=${encodeURIComponent(code)}`),
  undoPreview: (lotId: string) => api<WarehouseUndoPreview>(`/api/stock/batches/${lotId}/undo`),
  undo: (lotId: string, version: number) => api<{ lot: WarehouseLot; undone: string }>(`/api/stock/batches/${lotId}/undo`, {
    method: "POST",
    body: JSON.stringify({ version }),
  }),
  shelfPlaces: (warehouse: string, shelf: string) => api<WarehouseShelfPlaces>(
    `/api/stock/places?warehouse=${encodeURIComponent(warehouse)}&shelf=${encodeURIComponent(shelf)}`,
  ),
  articleInfo: (article: string, supply?: { supplier?: string; invoice_number?: string; warehouse?: string; document?: string }) => api<WarehouseArticleHints>(
    `/api/stock/article-info?${new URLSearchParams({ q: article, ...Object.fromEntries(Object.entries(supply ?? {}).filter(([, value]) => value)) as Record<string, string> })}`,
  ),
  receipts: (limit = 20) => api<{ receipts: WarehouseReceipt[] }>(`/api/stock/receipts?limit=${limit}`),
  receipt: (id: string) => api<{ receipt: WarehouseReceipt; lots: WarehouseLot[] }>(`/api/stock/receipts/${encodeURIComponent(id)}`),
  createReceipt: (fields: WarehouseReceiptFields) => api<WarehouseReceipt>("/api/stock/receipts", { method: "POST", body: JSON.stringify(fields) }),
  updateReceipt: (id: string, fields: WarehouseReceiptFields & { version: number }) =>
    api<WarehouseReceipt>(`/api/stock/receipts/${encodeURIComponent(id)}`, { method: "PUT", body: JSON.stringify(fields) }),
  acceptReceiptLot: (id: string, item: WarehouseReceiptAccept) =>
    api<{ lot: WarehouseLot; label_job_id: string | null; label_error: string }>(`/api/stock/receipts/${encodeURIComponent(id)}/accept`, { method: "POST", body: JSON.stringify(item) }),
  /** The lot a row's «Принять» (its stable acceptance id) put on stock; 404 — not accepted. Asked when the answer was lost. */
  receiptAcceptance: (id: string, acceptanceId: string) =>
    api<{ lot: WarehouseLot; label_job_id: string | null; label_error: string }>(`/api/stock/receipts/${encodeURIComponent(id)}/acceptances/${encodeURIComponent(acceptanceId)}`),
  scanReceipt: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return api<WarehouseScanJob>("/api/stock/receipts/scan", { method: "POST", body: form });
  },
  /** Скан со сканера ПК склада: задание, опрос, отмена. */
  mergeScans: (files: string[]) =>
    api<WarehouseScanJob>("/api/stock/receipts/scan-merge", { method: "POST", body: JSON.stringify({ files }) }),
  updLlmSettings: () => api<UpdLlmSettings>("/api/stock/receipts/llm-settings"),
  saveUpdLlmSettings: (fields: UpdLlmSettingsInput) =>
    api<UpdLlmSettings>("/api/stock/receipts/llm-settings", { method: "PUT", body: JSON.stringify(fields) }),
  startScanJob: (agentId?: string, targetScanner?: string) =>
    api<WarehouseScanStart>("/api/stock/receipts/scan-jobs", { method: "POST", body: JSON.stringify({ agent_id: agentId ?? "", ...(targetScanner ? { target_scanner: targetScanner } : {}) }) }),
  /** ПК с агентом и их сканеры: из них человек выбирает свой («Сменить сканер»). */
  scanAgents: () => api<{ agents: ScanAgentInfo[]; offline_devices?: OfflineScanner[] }>("/api/stock/scan/agents"),
  /** Администратору: все ПК с агентом и их ключи; `bench_ready` — можно ли уже переустановить ПК стенда ВАЦ. */
  agentPcs: () => api<{ pcs: AgentPc[]; bench_ready: boolean }>("/api/stock/scan/agent/pcs"),
  /** Одноразовая команда установки агента на названный ПК (минуты); `vnaControl` — ПК стенда ВАЦ. */
  scanAgentInstallToken: (pcName: string, vnaControl = false) =>
    api<AgentInstallCommand>("/api/stock/scan/agent/install-token", { method: "POST", body: JSON.stringify({ pc_name: pcName, vna_control: vnaControl }) }),
  scanJob: (id: string) => api<WarehouseScanJob>(`/api/stock/receipts/scan-jobs/${encodeURIComponent(id)}`),
  cancelScanJob: (id: string) => api<WarehouseScanJob>(`/api/stock/receipts/scan-jobs/${encodeURIComponent(id)}`, { method: "DELETE" }),
  writeOff: (lotId: string, version: number, quantity: string, purpose: string, reason: string, date?: string) =>
    api<{ lot: WarehouseLot }>(`/api/stock/batches/${lotId}/writeoff`, {
      method: "POST",
      body: JSON.stringify({ version, quantity, purpose, reason, ...(date ? { date } : {}) }),
    }),
  /** Where the lot was written off to, with what is still there («Откуда» of a return), newest first. */
  issuedTo: (lotId: string) => api<{ destinations: WarehouseDestination[] }>(`/api/stock/batches/${lotId}/issued-to`),
  returnWriteOff: (lotId: string, version: number, quantity: string, source: string, reason: string) =>
    api<{ lot: WarehouseLot }>(`/api/stock/batches/${lotId}/return`, {
      method: "POST",
      body: JSON.stringify({ version, quantity, source, reason }),
    }),
  editIdentity: (lotId: string, version: number, article: string, name: string, series: string) =>
    api<{ lot: WarehouseLot }>(`/api/stock/batches/${lotId}/identity`, {
      method: "PUT",
      body: JSON.stringify({ version, article, name, series }),
    }),
  /** SK-7: the whole stock row by hand. Only the fields sent change; "" clears a text field. */
  editRow: (lotId: string, version: number, changes: WarehouseRowEdit) =>
    api<{ lot: WarehouseLot; changes: Array<{ field: string; column: string; from: string; to: string }>; message: string }>(
      `/api/stock/batches/${lotId}/row`,
      { method: "PUT", body: JSON.stringify({ version, ...changes }) },
    ),
  correctLocation: (lotId: string, version: number, storageLocation: string) =>
    api<{ lot: WarehouseLot }>(`/api/stock/batches/${lotId}/location`, {
      method: "PUT",
      body: JSON.stringify({ version, storage_location: storageLocation }),
    }),
  move: (lotId: string, version: number, storageLocation: string, warehouse = "") =>
    api<{ lot: WarehouseLot }>(`/api/stock/batches/${lotId}/move`, {
      method: "POST",
      body: JSON.stringify({ version, storage_location: storageLocation, warehouse }),
    }),
  moveLocation: (warehouse: string, sourceLocation: string, targetLocation: string) =>
    api<{ lots: WarehouseLot[] }>("/api/stock/locations/move", {
      method: "POST",
      body: JSON.stringify({ warehouse, source_location: sourceLocation, target_location: targetLocation }),
    }),
  itemTypes: () => api<WarehouseItemTypes>("/api/stock/item-types"),
  saveItemTypes: (types: string[]) => api<WarehouseItemTypes & { message: string }>("/api/stock/item-types", {
    method: "PUT",
    body: JSON.stringify({ types }),
  }),
  renameItemType: (source: string, target: string) =>
    api<WarehouseBulkResult & { message: string }>("/api/stock/item-types/rename", {
      method: "POST",
      body: JSON.stringify({ source, target }),
    }),
  exportRows: () => api<{ rows: WarehouseExportRow[] }>("/api/stock/export"),
  /** The administrator only; the search runs on the server. */
  /** «Раскладка» (portalStock05PlacesSave): стеллажи, полок по умолчанию, стеллажи со своим числом полок. */
  rackLayout: () => api<{ layout: WarehouseRackLayout }>("/api/stock/rack-layout"),
  saveRackLayout: (layout: WarehouseRackLayout) =>
    api<{ layout: WarehouseRackLayout; message: string }>("/api/stock/rack-layout", { method: "PUT", body: JSON.stringify(layout) }),
  journal: (query = "") => api<WarehouseJournal>(`/api/stock/journal${query.trim() ? `?q=${encodeURIComponent(query.trim())}` : ""}`),
  /** apply=false is the preview: the same diff, nothing written. The administrator only. */
  importTable: (edits: WarehouseReferenceEdit[], apply: boolean) => api<WarehouseBulkResult>("/api/stock/import", {
    method: "POST",
    body: JSON.stringify({ edits, apply }),
  }),
};

export const fulfillmentApi = {
  // portalIssueList reads the whole sheet; the API pages by 100, so the screens walk every page (real projects give
  // hundreds of requests — the first page alone lost the rest).
  // `starts` (доски набора и выдачи): заявки несут «когда в цех» и исполнителя — сервер читает производство только тогда.
  list: async ({ starts = false }: { starts?: boolean } = {}) => {
    type Page = { requests: FulfillmentRequest[]; next_cursor: string | null; places?: FulfillmentPlaces };
    const first = await api<Page>(starts ? "/api/issues?starts=1" : "/api/issues");
    const requests = [...first.requests];
    for (let cursor = first.next_cursor; cursor;) {
      const page: Page = await api<Page>(`/api/issues?${starts ? "starts=1&" : ""}after=${encodeURIComponent(cursor)}`);
      requests.push(...page.requests);
      cursor = page.next_cursor;
    }
    return { ...first, requests, next_cursor: null };
  },
  create: (
    payload: { purpose: string; deadline: string; lines: FulfillmentDraftLine[]; short_note?: string[] },
    idempotencyKey: string,
  ) => api<{ request: FulfillmentRequest }>("/api/issues", {
    method: "POST",
    headers: { "Idempotency-Key": idempotencyKey },
    body: JSON.stringify(payload),
  }),
  calcPreview: (url: string, warehouse: string) =>
    api<{ project: string; lines: FulfillmentCalcLine[]; note?: string }>("/api/issues/calc-preview", {
      method: "POST",
      body: JSON.stringify({ url, warehouse }),
    }),
  complete: (requestId: string, version: number) =>
    api<{ request: FulfillmentRequest }>(`/api/issues/${requestId}/complete`, {
      method: "POST",
      body: JSON.stringify({ version }),
    }),
  close: (requestId: string, version: number) =>
    api<{ request: FulfillmentRequest }>(`/api/issues/${requestId}/close`, {
      method: "POST",
      body: JSON.stringify({ version }),
    }),
  remove: (requestId: string) =>
    api<{ message: string }>(`/api/issues/${requestId}`, { method: "DELETE" }),
  lots: () => api<{ lots: FulfillmentLot[] }>("/api/issues/lots"),
  /** «Возможно есть»: the lots that may be each position of the project, one request for the whole card. */
  candidates: (project: string) =>
    api<{ positions: FulfillmentPositionCandidates[] }>(`/api/issues/projects/${encodeURIComponent(project)}/candidates`),
  /** The same «Возможно есть» for positions the caller names (the project's «Снабжение», before any kit request). */
  candidatesFor: (project: string, positions: Array<{ article: string; name: string; unit?: string }>) =>
    api<{ positions: FulfillmentPositionCandidates[] }>(`/api/issues/projects/${encodeURIComponent(project)}/candidates`, {
      method: "POST", body: JSON.stringify({ positions }),
    }),
  /** «На складе найдено»: позиции проекта по группам (найдено / похожее / нет / набрано) с партиями на полке. */
  found: (project: string) => api<FulfillmentFound>(`/api/issues/projects/${encodeURIComponent(project)}/found`),
  /** Окно заявки: её строки с группами — у ждущей строки «есть на складе: место, ГРН». */
  requestFound: (requestId: string) =>
    api<{ positions: FulfillmentFoundPosition[] }>(`/api/issues/${requestId}/found`),
  /** «Взять отмеченные»: всё или с отчётом — сервер берёт найденные строки и называет остальные с причиной. */
  takeLines: (lines: FulfillmentTakeRequestLine[], versions: Record<string, number>) =>
    api<FulfillmentTakeResult>("/api/issues/take-lines", { method: "POST", body: JSON.stringify({ lines, versions }) }),
  /** «Взять» на весь заказ: всё или ничего — партии раскладываются всем КБ позиции по порядку, каждой своей строкой.
      `idempotencyKey` — один на нажатие: повтор с ним (ответ потерян) отдаёт первый результат и ничего не пишет. */
  takeItems: (project: string, items: FulfillmentTakeItem[], versions: Record<string, number>, idempotencyKey?: string) =>
    api<FulfillmentTakeItemsResult>(`/api/issues/projects/${encodeURIComponent(project)}/take-items`, {
      method: "POST", body: JSON.stringify({ items, versions }), ...(idempotencyKey ? { headers: { "Idempotency-Key": idempotencyKey } } : {}),
    }),
  /** «Нет на складе» / снять отметку на весь заказ: все ждущие строки позиций во всех КБ, всё или ничего. */
  absentItems: (project: string, items: FulfillmentTakeItem[], absent: boolean, versions: Record<string, number>) =>
    api<{ message: string; changed: number; requests: FulfillmentRequest[] }>(`/api/issues/projects/${encodeURIComponent(project)}/absent-items`, {
      method: "POST", body: JSON.stringify({ items, absent, versions }),
    }),
  /** Доска: «найдено» для многих проектов одним запросом (склад читается один раз). */
  foundMany: (projects: string[], signal?: AbortSignal) =>
    api<{ projects: Record<string, FulfillmentFoundBrief> }>(`/api/issues/found?${projects.map((project) => `project=${encodeURIComponent(project)}`).join("&")}`, { signal }),
  /** «Скан ГРН»: партия по коду этикетки встаёт в резерв позиции проекта, которой подходит. */
  scanGrn: (project: string, code: string, versions?: Record<string, number>) =>
    api<FulfillmentScanResult>(`/api/issues/projects/${encodeURIComponent(project)}/scan-grn`, { method: "POST", body: JSON.stringify({ code, versions }) }),
  /** «Скан ГРН» с доски: сервер сам выбирает проект и берёт текущие версии заявок; `project` в ответе — для отмены. */
  scanGrnAny: (code: string) =>
    api<FulfillmentScanResult & { project: string }>("/api/issues/scan-grn", { method: "POST", body: JSON.stringify({ code }) }),
  /** «Отменить скан»: id скана и версии заявок после него; что скан привязал и забрал, сервер читает сам. */
  undoScan: (project: string, scanId: string, versions: Record<string, number>) =>
    api<{ requests: FulfillmentRequest[] }>(`/api/issues/projects/${encodeURIComponent(project)}/scan-grn/undo`, { method: "POST", body: JSON.stringify({ scan_id: scanId, versions }) }),
  /** «Набрать найденное» / «Назначить отмеченные»: резерв найденных позиций; без line_ids — всех найденных проекта. */
  bindFound: (project: string, lineIds?: string[], versions?: Record<string, number>) =>
    api<{ reserved_positions: number; partial_positions?: number; requests: FulfillmentRequest[] }>(`/api/issues/projects/${encodeURIComponent(project)}/bind-found`, {
      method: "POST", body: JSON.stringify({ line_ids: lineIds, versions }),
    }),
  printSheet: (requestId: string) => api<{ sheet: PrintSheet }>(`/api/issues/${requestId}/print`),
  returnSheet: (requestId: string) => api<{ sheet: PrintSheet }>(`/api/issues/${requestId}/return-sheet`),
  /** «Исправить единицу позиции»: новая единица и новое количество вместе, с причиной (позиция без партии и выдачи). */
  correctUnit: (requestId: string, lineId: string, version: number, unit: string, quantity: string, reason: string) =>
    api<{ request: FulfillmentRequest }>(`/api/issues/${requestId}/lines/${lineId}/unit`, {
      method: "POST",
      body: JSON.stringify({ version, unit, quantity, reason }),
    }),
  bind: (requestId: string, lineId: string, version: number, lotId: string) =>
    api<{ request: FulfillmentRequest }>(`/api/issues/${requestId}/lines/${lineId}/bind`, {
      method: "POST",
      body: JSON.stringify({ version, lot_id: lotId }),
    }),
  unbind: (requestId: string, lineId: string, version: number) =>
    api<{ request: FulfillmentRequest }>(`/api/issues/${requestId}/lines/${lineId}/bind`, {
      method: "DELETE",
      body: JSON.stringify({ version }),
    }),
  /** Either a rack address (the server glues the code, placeCode_) or a free-text place. */
  ready: (requestId: string, version: number, place: FulfillmentPlace | string) =>
    api<{ request: FulfillmentRequest }>(`/api/issues/${requestId}/ready`, {
      method: "POST",
      body: JSON.stringify(typeof place === "string" ? { version, handout_location: place } : { version, place }),
    }),
  /** «Выдать на N шт…»: что спишется на N изделий (предпросмотр, ничего не пишет). */
  portionPreview: (requestId: string, pieces: number) =>
    api<FulfillmentPortionPreview>(`/api/issues/${requestId}/portion-preview?pieces=${pieces}`),
  /** «Сдано больше, чем выдано»: КБ уменьшается на `pieces`, лишний резерв возвращается на склад. */
  confirmOverReport: (requestId: string, version: number, pieces: number) =>
    api<{ request: FulfillmentRequest; released: FulfillmentReleased[]; message: string }>(`/api/issues/${requestId}/confirm-over-report`, {
      method: "POST", body: JSON.stringify({ version, pieces }),
    }),
  /** «Закрыть остаток» у «Выдана частично»: невыданный резерв возвращается, КБ становится выданным числом штук. */
  closeRemainder: (requestId: string, version: number, reason: string) =>
    api<{ request: FulfillmentRequest; released: FulfillmentReleased[]; message: string }>(`/api/issues/${requestId}/close-remainder`, {
      method: "POST", body: JSON.stringify({ version, reason }),
    }),
  returned: (requestId: string, version: number, returnLocation: string) =>
    api<{ request: FulfillmentRequest }>(`/api/issues/${requestId}/returned`, {
      method: "POST",
      body: JSON.stringify({ version, return_location: returnLocation }),
    }),
  completeReturn: (
    requestId: string,
    version: number,
    lines: Array<{
      line_id: string;
      returned_good: string;
      defective_returned: string;
      defective_missing: string;
      storage_location: string | null;
    }>,
  ) => api<{ request: FulfillmentRequest }>(`/api/issues/${requestId}/complete-return`, {
    method: "POST",
    body: JSON.stringify({ version, lines }),
  }),
  /** «Вернуть на склад…»: что вернулось СЕЙЧАС (добавляется к прежним возвратам строки); статус заявки не меняется. */
  returnToStock: (
    requestId: string,
    version: number,
    lines: Array<{
      line_id: string;
      returned_good: string;
      defective_returned: string;
      defective_missing: string;
      storage_location?: string | null;
    }>,
  ) => api<{ request: FulfillmentRequest }>(`/api/issues/${requestId}/return-to-stock`, {
    method: "POST",
    body: JSON.stringify({ version, lines }),
  }),
  cancel: (requestId: string, version: number) =>
    api<{ request: FulfillmentRequest }>(`/api/issues/${requestId}/cancel`, {
      method: "POST",
      body: JSON.stringify({ version }),
    }),
  /** «Довыдать»: заявка «Довыдача» на позиции выданного комплекта — с причиной, ждёт ГРН как новая. */
  extra: (
    requestId: string,
    payload: { reason: string; deadline?: string | null; lines: Array<{ article: string; name: string; unit: string; quantity: string }> },
    idempotencyKey: string,
  ) => api<{ request: FulfillmentRequest }>(`/api/issues/${requestId}/extra`, {
    method: "POST",
    headers: { "Idempotency-Key": idempotencyKey },
    body: JSON.stringify(payload),
  }),
  /** «Вернуть в комплектацию»: «Готов к выдаче» → «Укомплектован», резервы остаются на партиях. */
  returnToKitting: (requestId: string, version: number) =>
    api<{ request: FulfillmentRequest }>(`/api/issues/${requestId}/return-to-kitting`, {
      method: "POST",
      body: JSON.stringify({ version }),
    }),
};

/** Validated navigation context; each write endpoint rechecks its source and current readiness. */
export type TaskMachineSource =
  | { kind: "ob019"; group_id: string; version: number; length_mm: string;
      members: { task_id: string; operation_id: string; item: string; quantity: string }[] }
  | { kind: "marking"; source: { group_id: string; version: number } |
      { task_id: string; operation_id: string; version: number }; selected: string[] }
  | { kind: "generic"; task_id: string; operation_id: string; etk_position: number; queue_kind: "machine" | "cutting" };
export type TaskMachineAction = {
  etk_position: number; equipment_id: string | null; inventory_number: string | null;
  display_name: string | null; model: string | null;
  card_kind: "ob019" | "marking" | "generic" | "ob099" | "none";
  connectivity: { state: string; fresh: boolean; last_seen: string | null };
  open_permitted: boolean; load_permitted: boolean; can_open: boolean; can_load: boolean;
  blocker: string | null; source: TaskMachineSource | null;
};
export type TaskMachineActions = {
  task_id: string; operation_id: string; task_version: number; actions: TaskMachineAction[];
};

/** Set-up unit of a concrete machine for an ETK position of a task (ready setup, one per position). */
export type EtkSetupUnit = { etk_position: number; unit_id: string; inventory_number: string; model: string | null;
  name: string | null; ready_at: string; task_number: string | null };

export interface ProductionMachineBinding { etk_position: number; machine_id: string }
export interface ProductionResources {
  enabled: boolean;
  task_version?: number;
  site?: string | null;
  requirements?: Array<{ etk_position: number; family: string; machines: Array<{ id: string; name: string; model: string; site: string }> }>;
  blocked_reason?: string | null;
  occupancy_rule?: string;
}

export interface AutoplanProposal {
  task_id: string;
  task_version: number;
  task_number: string;
  operation_id: string;
  position: number;
  stage: string;
  code: string;
  operator_id: string;
  operator_name: string;
  start: string;
  finish: string;
  machine: string;
  setup_label: string;
  changeover_seconds: number;
  setup_seconds: number;
  batched: boolean;
  /** Операция будущего задания: КБ с выданной техкартой без задания, задание создаст «Применить». */
  new?: boolean;
  resources?: ProductionResources | null;
}

/** «Весь цех» — вся работа на всех монтажников; «По проекту» — работа проекта на выбранных людей. */
export type AutoplanMode = "shop" | "project";

export interface AutoplanRequest {
  mode: AutoplanMode;
  project?: string;
  people?: string[];
  /** «Весь цех»: исключённые задания (id) и КБ без задания (id техкарты). */
  exclude?: string[];
  /** «До даты» вручную; без неё — план до горизонта работы. */
  date_to?: string | null;
  /** Тиражи новых заданий по id техкарты КБ (окно проекта на доске); нет — весь тираж КБ. */
  runs?: Record<string, number>;
  /** Площадка, чьих людей ставить (ЦАР / ЖУК); нет — обе. Мастер площадки — всегда своя. */
  site?: string;
}

export interface AutoplanContext {
  period: { start: string; last_day: string; auto: boolean };
  max_days: number;
  tasks: Array<{ id: string; number: string; project: string; item: string; name: string; deadline: string | null }>;
  /** launched — уже запущено по КБ, quantity — остаток тиража к запуску (новое задание). */
  new: Array<{ techcard_id: string; project: string; index: string; name: string; run: string; launched?: number; quantity?: number | null; deadline: string | null; operations: number; skipped: string }>;
  projects: Array<{ project: string; deadline: string | null; tasks: number; new: number }>;
  fitters: Array<{ id: string; name: string; site: string; free_seconds: number }>;
  /** Площадка расчёта ("" — обе) и из каких можно выбрать (у мастера площадки — только своя). */
  site?: string;
  sites?: string[];
}

export interface AutoplanPreview {
  period: { start: string; last_day: string };
  scope: { tasks: number; new: number; fitters: number };
  new_tasks: Array<{ task_id: string; techcard_id: string; project: string; index: string; name: string; quantity: number; deadline: string | null }>;
  proposals: AutoplanProposal[];
  batches: Array<{ operator_id: string; operator_name: string; batches: Array<{ label: string; machine: string; operations: number; tasks: string[]; start: string; finish: string; changeover_seconds: number }> }>;
  unplaced: Array<{ operation_id: string | null; task_id: string | null; techcard_id?: string; task_number: string; position: number | null; reason: string }>;
  warnings: string[];
  stats: { changeovers: number; changeovers_naive: number; saved_seconds: number };
  fingerprint: string;
}

export type EtkRevisionNotice = { pinned: number | null; current: number; newer: boolean; fallback: string | null };

export interface BoardEquipment { key: string; label: string; limited: boolean }
export interface BoardTask extends ProductionTask {
  operations: Array<ProductionOperation & { equipment: BoardEquipment }>;
  run?: string;
  /** Новое задание: уже запущено по КБ (quantity — остаток тиража к запуску). */
  launched?: number;
  warnings?: string[];
}
export interface BoardSkipped { techcard_id: string; techcard_version: number; project: string; index: string; name: string; reason: string }
export interface BoardData { project: string; tasks: BoardTask[]; future: BoardTask[]; skipped: BoardSkipped[] }
export type BoardAssignItem = (
  | { task_id: string; task_version: number; operation_id: string }
  | { techcard_id: string; techcard_version: number; position: number; quantity?: number; run?: number; launched?: number }) & { machine_bindings?: ProductionMachineBinding[] };
export interface BoardAssignResult {
  tasks: ProductionTask[];
  created: Array<{ id: string; number: string }>;
  placed: Array<{ task_id: string; task_number: string; operation_id: string; position: number; quantity: number | null; start: string; finish: string }>;
  refused: Array<{ task_id: string | null; techcard_id: string | null; operation_id: string | null; position: number | null; reason: string }>;
  warnings: string[];
}

export type VnaSource = "s2vna" | "arinst";
export interface VnaCaptureSettings {
  points?: number;
  start_hz?: number;
  stop_hz?: number;
  if_bandwidth_hz?: number;
  averaging_enabled?: boolean;
  averaging_factor?: number;
  smoothing_enabled?: boolean;
  smoothing_aperture_percent?: number;
  correction_enabled?: boolean;
  correction_status?: string;
  s_parameter?: "S11" | "S22";
  frequency_step_hz?: number;
  unavailable?: string[];
}
export interface OfflineScanner { agent_id: string; scanner_id: string; name: string; pc: string }
export interface VnaAgent { id: string; pc: string; version: string; vna: { name: string; ready: boolean; reason?: "" | "s2vna_not_running" | "device_not_connected" | "probe_failed" } | null; vna_sources?: VnaSource[] }
export interface VnaTransfer { serial: string; owner_id: string; agents: VnaAgent[] }
export interface VnaCaptureJob {
  id: string; status: WarehouseScanJobStatus; error: string; vna: { name: string }; source: VnaSource; file_name: string; agent?: VnaAgent;
  instrument_id: string;
  capture_settings: VnaCaptureSettings | null;
}
/** Снятый файл замера из «Последних файлов» карточки анализатора: только свои, завершённые. */
export interface VnaCaptureFile {
  id: string; file_name: string; source: VnaSource; finished_at: string | null; pc: string; capture_settings: VnaCaptureSettings | null;
}
export type VnaCaptureStart = VnaCaptureJob | { status: "choose"; agents: VnaAgent[]; preferred_agent_id?: string } | { status: "no_agent"; message?: string; transfer?: VnaTransfer | null };
const VNA_JOBS = "/api/stock/vna/jobs";
export const vnaCaptureApi = {
  transfer: (instrumentId: string, serial: string, ownerId: string, agentId: string) => api<{ status: "transferred" }>(`${VNA_JOBS}/transfer`, { method: "POST", body: JSON.stringify({ instrument_id: instrumentId, serial, owner_id: ownerId, agent_id: agentId }) }),
  start: (instrumentId: string, agentId = "", chooseDevice = false) => api<VnaCaptureStart>(VNA_JOBS, { method: "POST", body: JSON.stringify({ instrument_id: instrumentId, agent_id: agentId, choose_device: chooseDevice }) }),
  status: (id: string, signal?: AbortSignal) => api<VnaCaptureJob>(`${VNA_JOBS}/${encodeURIComponent(id)}`, { signal }),
  file: (id: string, signal?: AbortSignal) => api<Blob>(`${VNA_JOBS}/${encodeURIComponent(id)}/file`, { blob: true, signal }),
  cancel: (id: string) => api<VnaCaptureJob>(`${VNA_JOBS}/${encodeURIComponent(id)}`, { method: "DELETE" }),
  recent: (instrumentId: string, limit = 10) =>
    api<{ captures: VnaCaptureFile[] }>(`${VNA_JOBS}?instrument_id=${encodeURIComponent(instrumentId)}&limit=${limit}`),
};

export interface HandOverCheck {
  open_work: { operator_id: string; operator_name: string; operation_id: string; position: number; stage: string }[];
  kit_issued: boolean;
}

export const productionApi = {
  /** Доска мастера: задания с группой оборудования операций, будущие задания КБ и КБ, которые не собрались. */
  board: (project = "") => api<BoardData>(`/api/production/board${project ? `?project=${encodeURIComponent(project)}` : ""}`),
  /** Перед «Отдать в ЖУК»: начатые и не сданные работы (держат передачу) и выдан ли комплект задания в цех. */
  handOverCheck: (taskId: string) => api<HandOverCheck>(`/api/production/board/tasks/${encodeURIComponent(taskId)}/handover`),
  boardAssign: (payload: { operator_id: string; requested_start: string | null; items: BoardAssignItem[] }) =>
    api<BoardAssignResult>("/api/production/board/assign", { method: "POST", body: JSON.stringify(payload) }),
  boardResources: (payload: { operator_id: string; items: BoardAssignItem[] }) =>
    api<{ items: Array<{ index: number; resources: ProductionResources | null }> }>("/api/production/board/resources", { method: "POST", body: JSON.stringify(payload) }),
  /** «Уже сделано» по новому заданию КБ: задание (тираж run, по умолчанию весь остаток тиража КБ) и готовые штуки этапа — одной транзакцией. */
  boardOutput: (payload: { techcard_id: string; techcard_version: number; position: number; good_quantity: number; fill_inputs: boolean; run?: number; launched?: number }) =>
    api<{ task: ProductionTask; operation_id: string; box: ProductionBox; filled: ProductionBox[]; warnings: string[] }>("/api/production/board/manual-output", {
      method: "POST", body: JSON.stringify(payload),
    }),
  autoplanContext: (payload: AutoplanRequest) => api<AutoplanContext>("/api/production/autoplan/context", {
    method: "POST",
    body: JSON.stringify(payload),
  }),
  autoplanPreview: (payload: AutoplanRequest) => api<AutoplanPreview>("/api/production/autoplan/preview", {
    method: "POST",
    body: JSON.stringify(payload),
  }),
  autoplanApply: (payload: AutoplanRequest & { items: Array<{ task_id: string; operation_id: string; operator_id: string; machine_bindings?: ProductionMachineBinding[] }>; fingerprint: string }) =>
    api<{ applied: number; tasks: Array<{ id: string; number: string; version: number }>; created: Array<{ id: string; number: string }>; before?: BoardWindowBefore[]; warnings?: string[] }>("/api/production/autoplan/apply", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  list: (task = "") => api<{ tasks: ProductionTask[]; next_cursor: string | null }>(`/api/production/tasks${task ? `?task=${encodeURIComponent(task)}` : ""}`),
  /** can_act — смотрящий может работать за выбранного сотрудника (сервер проверяет то же при каждом действии). */
  mine: (operatorId = "") => api<{ tasks: ProductionTask[]; can_act?: boolean; cutting_groups?: CuttingGroup[] }>(`/api/production/my${operatorId ? `?operator_id=${operatorId}` : ""}`),
  operators: () => api<{ operators: ProductionOperator[]; viewer_site?: string }>("/api/production/operators"),
  calendar: () => api<{ holidays: string[]; absences: ProductionAbsence[]; shift: ProductionShift }>("/api/production/calendar"),
  saveCalendar: (holidays: string[], absences: ProductionAbsence[], shift: ProductionShift) => api<void>("/api/production/calendar", {
    method: "PUT",
    body: JSON.stringify({ holidays, shift, absences: absences.filter((item) => !item.leave_request_id).map(({ operator_id, from_date, to_date, kind }) => ({ operator_id, from_date, to_date, kind })) }),
  }),
  skills: () => api<{ skills: ProductionSkill[]; operation_codes?: Array<{ code: string; name: string }> }>("/api/production/skills"),
  launchable: () => api<{ items: ProductionLaunchable[] }>("/api/production/launchable"),
  /** «Загрузка»: часы по выданным ЭТК, мощность площадок по календарю цеха и прогноз готовности — только чтение. */
  workload: () => api<ShopWorkload>("/api/production/workload"),
  launch: (idempotencyKey: string, payload: {
    techcard_id: string;
    quantity: number;
    deadline: string | null;
    fulfillment_request_id: string | null;
  }) => api<{ task: ProductionTask }>("/api/production/tasks", {
    method: "POST",
    headers: { "Idempotency-Key": idempotencyKey },
    body: JSON.stringify(payload),
  }),
  resources: (taskId: string, operationId: string, operatorIds: string[]) => api<ProductionResources>(`/api/production/tasks/${taskId}/operations/${operationId}/resources?${new URLSearchParams(operatorIds.map((id) => ["operator_ids", id]))}`),
  assign: (taskId: string, operationId: string, version: number, operatorIds: string[], requestedStart: string | null, dry = false, machineBindings?: ProductionMachineBinding[]) =>
    api<{ task: ProductionTask; warnings: string[]; plan: ProductionAssignPlan; dry: boolean }>(`/api/production/tasks/${taskId}/operations/${operationId}/assign`, {
      method: "POST",
      body: JSON.stringify({ version, operator_ids: operatorIds, requested_start: requestedStart, dry, ...(machineBindings !== undefined ? { machine_bindings: machineBindings } : {}) }),
    }),
  // Экран мастера: доля операции монтажнику (штуки, с какого момента) или снять её.
  share: (taskId: string, operationId: string, version: number, operatorId: string, quantity: number | null, requestedStart: string | null, remove = false, machineBindings?: ProductionMachineBinding[]) =>
    api<{ task: ProductionTask; warnings: string[]; plan: { start: string | null; finish: string | null; warnings: string[] } }>(`/api/production/tasks/${taskId}/operations/${operationId}/share`, {
      method: "POST",
      body: JSON.stringify(remove
        ? { version, operator_id: operatorId, remove: true }
        : { version, operator_id: operatorId, quantity, requested_start: requestedStart, ...(machineBindings !== undefined ? { machine_bindings: machineBindings } : {}) }),
    }),
  // Ввод готовых мастером (владелец 20.10): штуки этапа мимо терминала; operatorId — чьи (пусто — без исполнителя);
  // fillInputs — пропущенные этапы-входы отбить готовыми.
  manualOutput: (taskId: string, operationId: string, goodQuantity: number, operatorId: string, fillInputs: boolean) =>
    api<{ box: ProductionBox; filled: ProductionBox[]; warnings: string[] }>(`/api/production/tasks/${taskId}/operations/${operationId}/manual-output`, {
      method: "POST",
      body: JSON.stringify({ good_quantity: goodQuantity, operator_id: operatorId || null, fill_inputs: fillInputs }),
    }),
  cancel: (taskId: string, version: number, cancelled: boolean) =>
    api<{ task: ProductionTask }>(`/api/production/tasks/${taskId}/cancel`, {
      method: "POST",
      body: JSON.stringify({ version, cancelled }),
      }),
  handOver: (taskId: string, version: number, site: string) =>
    api<{ task: ProductionTask }>(`/api/production/tasks/${taskId}/handover`, {
      method: "POST",
      body: JSON.stringify({ version, site }),
    }),
  /** «План задания»: расчёт по этапам в датах смены, сдачи площадки, свежесть норм ЭТК. */
  flow: (taskId: string) => api<ProductionFlow>(`/api/production/tasks/${taskId}/flow`),
  updateFlow: (taskId: string, version: number, settings: { flow_mode: ProductionFlowMode; transfer_batch: number | null; early_quantity: number | null; team: string[] }) =>
    api<{ task: ProductionTask }>(`/api/production/tasks/${taskId}/flow`, {
      method: "PUT", body: JSON.stringify({ version, ...settings }),
    }),
  refreshNorms: (taskId: string, version: number) =>
    api<{ task: ProductionTask }>(`/api/production/tasks/${taskId}/norms/refresh`, {
      method: "POST", body: JSON.stringify({ version }),
    }),
  /** «Сдано N шт»; quantity null — весь остаток. */
  deliver: (taskId: string, version: number, quantity: number | null) =>
    api<{ task: ProductionTask; delivery: ProductionDelivery }>(`/api/production/tasks/${taskId}/deliveries`, {
      method: "POST", body: JSON.stringify({ version, quantity }),
    }),
  cancelDelivery: (taskId: string, deliveryId: string, version: number) =>
    api<{ task: ProductionTask }>(`/api/production/tasks/${taskId}/deliveries/${deliveryId}/cancel`, {
      method: "POST", body: JSON.stringify({ version }),
    }),
  /** «Выполнено» (done) / «Вернуть в работу». */
  setDone: (taskId: string, version: number, done: boolean) =>
    api<{ task: ProductionTask }>(`/api/production/tasks/${taskId}/status`, {
      method: "POST", body: JSON.stringify({ version, done }),
    }),
  schedule:(taskId: string, version: number, replan: boolean, maxCrew: number) =>
    api<{ variants: ProductionScheduleVariant[] }>(`/api/production/tasks/${taskId}/schedule`, {
      method: "POST", body: JSON.stringify({ version, replan, max_crew: maxCrew }),
    }),
  applySchedule: (taskId: string, version: number, replan: boolean, maxCrew: number, transferBatch: number, machineBindings?: Record<string, ProductionMachineBinding[]>) =>
    api<{ task: ProductionTask; variant: ProductionScheduleVariant }>(`/api/production/tasks/${taskId}/schedule/apply`, {
      method: "POST", body: JSON.stringify({ version, replan, max_crew: maxCrew, transfer_batch: transferBatch, ...(machineBindings !== undefined ? { machine_bindings: machineBindings } : {}) }),
    }),
  execution: (operatorId = "") => api<{ session: ProductionWorkSession | null; boxes: ProductionBox[] }>(`/api/production/my/execution${operatorId ? `?operator_id=${operatorId}` : ""}`),
  /** ЭТК операции для монтажника: выданная карта ПЗ и операция, на которой её открыть (не требует раздела техкарт). */
  operationEtkSketches: (taskId: string, operationId: string) =>
    api<{ items: OperationSketch[] }>(`/api/production/my/tasks/${taskId}/operations/${operationId}/etk/sketches`),
  operationEtkSketchUrl: (taskId: string, operationId: string, operationKey: string, at = "") =>
    `/api/production/my/tasks/${taskId}/operations/${operationId}/etk/sketches/${encodeURIComponent(operationKey)}${at ? `?v=${encodeURIComponent(at)}` : ""}`,
  /** Налаженные станки по позициям ЭТК операции задания (подставляются вместо «любой свободный …»). */
  operationEtkUnits: (taskId: string, operationId: string) =>
    api<{ units: EtkSetupUnit[] }>(`/api/production/my/tasks/${taskId}/operations/${operationId}/etk/units`),
  operationMachineActions: (taskId: string, operationId: string) =>
    api<TaskMachineActions>(`/api/production/my/tasks/${taskId}/operations/${operationId}/etk/machine-actions`),
  /** Сохранённый чертёж жгута позиции задания — только чтение, без раздела «Проекты» (нет чертежа — `design: null`). */
  taskHarness: (taskId: string) => api<HarnessDrawing>(`/api/production/my/tasks/${taskId}/harness`),
  operationEtk: (taskId: string, operationId: string) =>
    api<{ card: ProjectTechcard; focus: { position: number; positions?: number[]; code: string };
      /** Ревизия, по которой идёт задание: показанная, последняя, есть ли новее и почему показана текущая ЭТК. */
      revision?: EtkRevisionNotice;
      /** Номера изделий задания для «№ изделия» в надписях меток (сквозь задания позиции проекта). */
      serial?: { first: number; last: number; task: string } }>(`/api/production/my/tasks/${taskId}/operations/${operationId}/etk`),
  inputs: (taskId: string, operationId: string, operatorId = "") =>
    api<{ boxes: ProductionBox[]; materials: ProductionMaterialSource[] }>(`/api/production/tasks/${taskId}/operations/${operationId}/inputs${operatorId ? `?operator_id=${operatorId}` : ""}`),
  boxes: (taskId?: string) => api<{ boxes: ProductionBox[] }>(`/api/production/boxes${taskId ? `?task_id=${taskId}` : ""}`),
  // «Задания»: work.onBehalfOf — работа за выбранного сотрудника (право проверяет сервер), work.key — ключ повтора:
  // тот же ключ второй раз не делает действие дважды (двойной клик, повтор после обрыва связи).
  markingProgress: (groupId: string) => api<MarkingProgress>(`/api/production/marking/progress?group_id=${encodeURIComponent(groupId)}`),
  refreshCuttingGroupEtk: (groupId: string, version: number) =>
    api<{ group: CuttingGroup }>(`/api/production/cutting-groups/${groupId}/refresh-etk`, {
      method: "POST", body: JSON.stringify({ version }),
    }),
  startCuttingGroup: (groupId: string, version: number, work: WorkCall) =>
    api<CuttingWorkResult>(`/api/production/cutting-groups/${groupId}/start${behalfQuery(work.onBehalfOf)}`, {
      method: "POST", headers: replayHeaders(work.key), body: JSON.stringify({ version }),
    }),
  submitCuttingGroup: (groupId: string, version: number, rows: CuttingSubmission[], work: WorkCall) =>
    api<CuttingWorkResult>(`/api/production/cutting-groups/${groupId}/submit${behalfQuery(work.onBehalfOf)}`, {
      method: "POST", headers: replayHeaders(work.key), body: JSON.stringify({ version, rows }),
    }),
  /** Combined group: pieces of one line (КБ × wire / tube / mark). Negative quantity returns them («Вернуть»). */
  cuttingGroupLine: (groupId: string, body: { version: number; member_id: string; line_key: string; quantity: number }, work: WorkCall) =>
    api<{ group: CuttingGroup }>(`/api/production/cutting-groups/${groupId}/line${behalfQuery(work.onBehalfOf)}`, {
      method: "POST", headers: replayHeaders(work.key), body: JSON.stringify(body),
    }),
  cuttingGroupAssignOptions: (groupId: string) => api<CuttingAssignOptions>(`/api/production/cutting-groups/${groupId}/assign-options`),
  assignCuttingGroup: (groupId: string, body: { version: number; operator_ids: string[]; requested_start?: string | null; machine_id?: string | null }) =>
    api<{ group: CuttingGroup; warnings?: string[] }>(`/api/production/cutting-groups/${groupId}/assign`, { method: "POST", body: JSON.stringify(body) }),
  cuttingDowntime: (groupId: string, version: number, action: "start" | "stop", payload: { reason?: string; comment?: string }, work: WorkCall) =>
    api<CuttingWorkResult>(`/api/production/cutting-groups/${groupId}/downtime/${action}${behalfQuery(work.onBehalfOf)}`, {
      method: "POST", headers: replayHeaders(work.key), body: JSON.stringify({ version, ...payload }),
    }),
  startWork: (taskId: string, operationId: string, inputs: string[], materials: Array<{ fulfillment_line_id: string; quantity: string }> = [], work: WorkCall = {}) =>
    api<{ session: ProductionWorkSession }>(`/api/production/tasks/${taskId}/operations/${operationId}/work/start${behalfQuery(work.onBehalfOf)}`, {
      method: "POST", headers: replayHeaders(work.key), body: JSON.stringify({ inputs, materials }),
    }),
  workAction: (sessionId: string, action: "pause" | "resume" | "cancel", work: WorkCall = {}) =>
    api<{ session: ProductionWorkSession }>(`/api/production/work/${sessionId}/${action}${behalfQuery(work.onBehalfOf)}`, { method: "POST", headers: replayHeaders(work.key) }),
  /** `continueWork` — «Продолжаю эту работу»: сервер сразу начинает новую работу с остатком тех же коробок (`continued`). */
  submitWork: (sessionId: string, goodQuantity: string, defectQuantity: string, defectCharacter = "", defectDescription = "", work: WorkCall & { continueWork?: boolean; overInputs?: boolean } = {}) =>
    api<{ session: ProductionWorkSession; box: ProductionBox; output_id: string; defect: ProductionDefect | null; continued?: ProductionWorkSession | null }>(`/api/production/work/${sessionId}/submit${behalfQuery(work.onBehalfOf)}`, {
      method: "POST", headers: replayHeaders(work.key), body: JSON.stringify({ good_quantity: goodQuantity, defect_quantity: defectQuantity, defect_character: defectCharacter, defect_description: defectDescription, ...(work.continueWork ? { continue_work: true } : {}), ...(work.overInputs ? { over_inputs: true } : {}) }),
    }),
  boxOutputs: (boxId: string) => api<{ outputs: ProductionOutput[] }>(`/api/production/boxes/${boxId}/outputs`),
  correctBox: (boxId: string, version: number, input: CorrectBoxInput, onBehalfOf = "") =>
    api<{ box: ProductionBox; output: ProductionOutput; defect: ProductionDefect | null }>(`/api/production/boxes/${boxId}/correct${behalfQuery(onBehalfOf)}`, {
      method: "POST", body: JSON.stringify({ version, ...input }),
    }),
  returnBox: (boxId: string, version: number, reason: string) =>
    api<{ box: ProductionBox }>(`/api/production/boxes/${boxId}/return`, {
      method: "POST", body: JSON.stringify({ version, reason }),
    }),
  defects: () => api<{ defects: ProductionDefect[] }>("/api/production/defects"),
  decideDefect: (defectId: string, version: number, disposition: "Доработка" | "Списание" | "Использовать как есть", actReference: string) =>
    api<{ defect: ProductionDefect; decision_id: string }>(`/api/production/defects/${defectId}/decide`, {
      method: "POST", body: JSON.stringify({ version, disposition, act_reference: actReference }),
    }),
  instruments: () => api<{ instruments: ProductionInstrument[] }>("/api/production/instruments"),
  instrumentLabelAgent: () => api<{ online: boolean; qr_link_enabled: boolean; qr_warning?: string }>("/api/production/instruments/label-agent"),
  instrumentPassportUrl: (id: string) => `/api/production/instruments/${encodeURIComponent(id)}/passport.pdf`,
  instrumentLabelUrl: (id: string, stamp: number | string = 0, form: InstrumentLabelForm["form"] = "card") =>
    `/api/production/instruments/${encodeURIComponent(id)}/label.png?t=${stamp}${form === "card" ? "" : `&form=${form}`}`,
  instrumentLabelForms: (id: string) => api<InstrumentLabelForms>(`/api/production/instruments/${encodeURIComponent(id)}/label-forms`),
  instrumentLabelSizes: () => api<InstrumentLabelSizes>("/api/production/instruments/label-sizes"),
  printInstrumentLabel: (id: string, copies: number, form: InstrumentLabelForm["form"] = "card") =>
    api<{ status: "queued"; job_ids: string[] }>(`/api/production/instruments/${encodeURIComponent(id)}/label`, {
      method: "POST", body: JSON.stringify({ copies, ...(form === "card" ? {} : { form }) }) }),
  printInstrumentLabels: (ids: string[], copies: number) =>
    api<{ status: "queued"; job_ids: string[] }>("/api/production/instruments/labels", { method: "POST", body: JSON.stringify({ ids, copies }) }),
  assignInstrumentSerial: (id: string, version: number) =>
    api<{ instrument: ProductionInstrument }>(`/api/production/instruments/${encodeURIComponent(id)}/serial`, { method: "POST", body: JSON.stringify({ version }) }),
  vswrTasks: () => api<{ tasks: VswrTaskListItem[] }>("/api/production/vswr/tasks"),
  vswrTask: (taskId: string) => api<VswrTaskOverview>(`/api/production/vswr/tasks/${taskId}`),
  uploadVswr: (payload: VswrUploadPayload) =>
    api<{ measurement: VswrMeasurement; position: number }>("/api/production/vswr", { method: "POST", body: JSON.stringify(payload) }),
  /** Тот же замер без записи (сервер проверяет файл тем же путём и откатывает): вердикт до записи; `recorded` — файл уже записан. */
  previewVswr: (payload: VswrUploadPayload) =>
    api<{ measurement: VswrPreview; position: number; recorded: boolean }>("/api/production/vswr/preview", { method: "POST", body: JSON.stringify(payload) }),
  vswrPassport: (taskId: string, position: number) =>
    api<CableAssemblyPassport>(`/api/production/vswr/tasks/${taskId}/serials/${position}/passport`),
  /** PDF паспорта качества (архив 0226 после «Годно»). */
  vswrPassportPdfUrl: (taskId: string, position: number) => `/api/production/vswr/tasks/${taskId}/serials/${position}/passport.pdf`,
  /** «Перевыпустить»: новая версия выданного паспорта по тому же замеру; прежние остаются в архиве. Адрес — из `pdf_url`. */
  reissuePassport: (pdfUrl: string, reason: string) =>
    api<{ old_version: number; new_version: number; file_name: string }>(
      pdfUrl.replace(/\/(batch-)?passport\.pdf$/, "/$1passport/reissue"), { method: "POST", body: JSON.stringify({ reason }) }),
  passportProjects: () => api<{ projects: PassportProject[] }>("/api/production/passports"),
  passportProject: (project: string) =>
    api<PassportProjectCard>(`/api/production/passports/project?project=${encodeURIComponent(project)}`),
  /** «Выдать заводские номера» изделиям задания, у которых их нет; выданные не меняются. */
  issueFactoryNumbers: (taskId: string, version: number) =>
    api<{ task_id: string; issued: number; serials: Array<{ position: number; serial_number: string; factory_number: string }> }>(
      `/api/production/tasks/${taskId}/factory-numbers`, { method: "POST", body: JSON.stringify({ version }) }),
  vswrFileUrl: (measurementId: string) => `/api/production/vswr/measurements/${measurementId}/file`,
  qcRejections: () => api<{ rejections: ProductionQcRejection[] }>("/api/production/qc/rejections"),
  qcPlan: (taskId: string) => api<QcPlan>(`/api/production/qc/plan/${taskId}`),
  decideQcRejection: (inspectionId: string, disposition: "Доработка" | "Списание" | "Использовать как есть", actReference: string) =>
    api(`/api/production/qc/rejections/${inspectionId}/decide`, {
      method: "POST", body: JSON.stringify({ disposition, act_reference: actReference }),
    }),
  nextInstrumentNumber: () => api<{ inventory_number: string; by_category?: Record<InstrumentCategory, string> }>("/api/production/instruments/next-number"),
  registerInstrument: (payload: InstrumentInput) =>
    api<{ instrument: ProductionInstrument }>("/api/production/instruments", {
      method: "POST", body: JSON.stringify(payload),
    }),
  updateInstrument: (id: string, payload: Partial<InstrumentInput> & { version: number }) =>
    api<{ instrument: ProductionInstrument }>(`/api/production/instruments/${encodeURIComponent(id)}`, {
      method: "PATCH", body: JSON.stringify(payload),
    }),
  uploadInstrumentFile: (id: string, payload: { kind: InstrumentFileKind; file_name: string; content_base64: string }) =>
    api(`/api/production/instruments/${encodeURIComponent(id)}/files`, { method: "POST", body: JSON.stringify(payload) }),
  instrumentFileUrl: (id: string, fileId: string) => `/api/production/instruments/${encodeURIComponent(id)}/files/${encodeURIComponent(fileId)}`,
  setInstrumentReferenceCurve: (id: string, fileId: string) =>
    api(`/api/production/instruments/${encodeURIComponent(id)}/files/${encodeURIComponent(fileId)}/reference`, { method: "POST" }),
  deleteInstrumentFile: (id: string, fileId: string) =>
    api(`/api/production/instruments/${encodeURIComponent(id)}/files/${encodeURIComponent(fileId)}`, { method: "DELETE" }),
  instrumentFromStock: (payload: InstrumentFromStockInput) =>
    api<{ instrument: ProductionInstrument }>("/api/production/instruments/from-stock", { method: "POST", body: JSON.stringify(payload) }),
  returnInstrumentToStock: (id: string, version: number) =>
    api<{ instrument: ProductionInstrument }>(`/api/production/instruments/${encodeURIComponent(id)}/return-to-stock`, {
      method: "POST", body: JSON.stringify({ version }),
    }),
  inspectBox: (boxId: string, payload: { version: number; accepted: number; rejected: number; defect_character: string; defect_description: string; instrument_ids: string[] }) =>
    api<{ box: ProductionBox; inspection_id: string; defect_number: string | null; serials: Array<{ serial_number: string; status: string }> }>(`/api/production/boxes/${boxId}/qc`, {
      method: "POST", body: JSON.stringify(payload),
    }),
  serials: (taskId: string) => api<{ serials: ProductionSerial[] }>(`/api/production/tasks/${taskId}/serials`),
  traceability: (query: string) => api<GenealogyResult>(`/api/production/traceability?q=${encodeURIComponent(query)}`),
};

export const productionPlanApi = {
  load: () => api<ProductionPlanResult>("/api/production/plan"),
  kbProgress: (project: string, kb: string) =>
    api<KbProgressState>(`/api/production/plan/kb-progress?project=${encodeURIComponent(project)}&kb=${encodeURIComponent(kb)}`),
  saveKbProgress: (project: string, kb: string, counts: KbProgressChanges, expectedSequence: number, expectedRun: number) =>
    api<KbProgressState>("/api/production/plan/kb-progress", {
      method: "POST", body: JSON.stringify({ project, kb, counts, expected_sequence: expectedSequence, expected_run: expectedRun }),
    }),
  stagePreview: (project: string, value: string, kb = "") =>
    api<StagePreview>(`/api/production/plan/stage-preview?project=${encodeURIComponent(project)}&value=${encodeURIComponent(value)}&kb=${encodeURIComponent(kb)}`),
  addEvent: (payload: {
    project: string;
    kind: "note" | "block" | "unblock" | "deadline" | "stage" | "tcReview" | "mark" | "status";
    blocker?: string;
    text?: string;
    deadline?: string | null;
    item_index?: string;
    value?: string;
    field?: string;
    reason?: string;
    preview_token?: string;
    /** «Этап КБ»: человек подтвердил отмену заданий с выполненной работой (без него — 409 `worked_tasks`). */
    confirm_cancel?: boolean;
    /** «ОТК», хотя не всё сделано: человек подтвердил (без него — 409 `not_ready`). */
    confirm_not_ready?: boolean;
  }) => api<{ event: ProductionPlanEvent }>("/api/production/plan/events", {
    method: "POST",
    body: JSON.stringify(payload),
  }),
};

/** Прогноз готовности проекта по плану цеха: `ready` — дата, `status` — «в срок» / «риск» / «не успевает» / «без срока». */
export interface ProjectForecast { ready: string; status: string; slack_days: number | null }

export interface StockLotRequest {
  origin: "leftover" | "stock"; good_id?: string; article?: string; name?: string; unit?: string;
  quantity: string; location: string; reason: string; received_at?: string; idempotency_key: string;
}
export interface StockLot { id: string; grn: string; origin: string; origin_text: string; article: string; name: string; unit: string; quantity: string; location: string; reason: string; project?: string; item_index?: string; assigned?: string; free?: string }
export interface StockItemSuggestion {
  article: string; name: string; unit: string; last_project: string | null; last_item_index: string | null;
  last_customer: string | null; last_date: string | null; last_text: string;
}

export const shippingApi = {
  /** Прошлые данные доставки заказчика проекта; `customer` — название, которое знает экран (проект может быть без ГП). */
  addresseeSuggestions: async (project: string, customer?: string) => (await api<{ suggestions?: AddresseeSuggestion[] }>(
    `/api/shipping/projects/${encodeURIComponent(project)}/addressee-suggestions${customer ? `?customer=${encodeURIComponent(customer)}` : ""}`,
  )).suggestions ?? [],
  goods: () => api<{ goods: FinishedGood[] }>("/api/shipping/goods"),
  shipments: () => api<{ shipments: Shipment[] }>("/api/shipping/shipments"),
  /** Прогноз готовности проектов из «Загрузки» цеха (открыт по праву на отправки): проект → дата, статус, запас дней. */
  forecast: () => api<{ projects: Record<string, ProjectForecast> }>("/api/shipping/forecast"),
  /** «+ Приход ГП на склад»: партия запаса без заказа со своим ГРН. Тот же ключ — та же партия (`replayed`); отказ — словами сервера. */
  receiveStockLot: (payload: StockLotRequest) => api<{ lot: StockLot; replayed: boolean }>("/api/shipping/stock-lots", {
    method: "POST", body: JSON.stringify(payload),
  }),
  /** Подсказки «что приходуем»: артикул, наименование, ед. и «последний раз делали для …». */
  stockItems: async (q: string) => (await api<{ items?: StockItemSuggestion[] }>(`/api/shipping/stock-items?q=${encodeURIComponent(q)}`)).items ?? [],
  registerGood: (payload: Record<string, unknown>) => api<{ good: FinishedGood }>("/api/shipping/goods", {
    method: "POST", body: JSON.stringify(payload),
  }),
  /** Партии запаса без заказа; `article` — тот же артикул, `free` — только с непереданными штуками. */
  stockLots: async (article: string, free = true) => (await api<{ lots?: StockLot[] }>(`/api/shipping/stock-lots?article=${encodeURIComponent(article)}${free ? "&free=1" : ""}`)).lots ?? [],
  /** `idempotencyKey` обязателен с `stock_lots`: тот же ключ с тем же телом — та же заявка. */
  create: (payload: Record<string, unknown>, idempotencyKey?: string) => api<{ shipment: Shipment; warnings?: string[] }>("/api/shipping/shipments", {
    method: "POST", body: JSON.stringify(payload), ...(idempotencyKey ? { headers: { "Idempotency-Key": idempotencyKey } } : {}),
  }),
  action: (shipmentId: string, action: "pick" | "pack" | "ship" | "close" | "cancel", version: number) =>
    api<{ shipment: Shipment; closed?: boolean; why?: string }>(`/api/shipping/shipments/${shipmentId}/${action}`, {
      method: "POST", body: JSON.stringify({ version }),
    }),
  /** «Отгрузить без данных…» (руководитель): причина обязательна, дата отгрузки — фактическая. Сервер сам вносит
   *  разрешение «без УПД» на имя руководителя, если УПД нет. */
  shipWithoutData: (shipmentId: string, version: number, missingReason: string, shipDate: string) =>
    api<{ shipment: Shipment; closed?: boolean; why?: string }>(`/api/shipping/shipments/${shipmentId}/ship`, {
      method: "POST", body: JSON.stringify({ version, missing_reason: missingReason, ship_date: shipDate }),
    }),
  unpick: (shipmentId: string, version: number, lineId: string) => api<{ shipment: Shipment }>(`/api/shipping/shipments/${shipmentId}/unpick`, {
    method: "POST", body: JSON.stringify({ version, line_id: lineId }),
  }),
  documents: (shipmentId: string, payload: Record<string, unknown>) => api<{ shipment: Shipment }>(`/api/shipping/shipments/${shipmentId}/documents`, {
    method: "PUT", body: JSON.stringify(payload),
  }),
  /** `shipSetHead_`: шапка отправки; приходят только правленые поля, пустое поле адресата — из карточки проекта. */
  head: (shipmentId: string, payload: Record<string, unknown>) => api<{ shipment: Shipment; warnings?: string[] }>(`/api/shipping/shipments/${shipmentId}/head`, {
    method: "PUT", body: JSON.stringify(payload),
  }),
  correctHistory: (shipmentId: string, payload: ShipmentHistoryCorrection) => api<{ shipment: Shipment }>(`/api/shipping/shipments/${encodeURIComponent(shipmentId)}/history-correction`, {
    method: "POST", body: JSON.stringify(payload),
  }),
  /** SH-4 `portalShipItemQty`: «Заказано» после создания, не ниже набранного. */
  setRequested: (shipmentId: string, version: number, lineId: string, quantity: string) => api<{ shipment: Shipment }>(`/api/shipping/shipments/${shipmentId}/lines/${lineId}`, {
    method: "PUT", body: JSON.stringify({ version, quantity }),
  }),
  /** `portalShipDocs`: короба и примечания для ТК; первый раз — ещё и «Упакована» с номерами PL/DN. */
  boxes: (shipmentId: string, payload: Record<string, unknown>) => api<{ shipment: Shipment; warnings?: string[] }>(`/api/shipping/shipments/${shipmentId}/boxes`, {
    method: "PUT", body: JSON.stringify(payload),
  }),
  /** «Объединить с PL…»: всё из `shipmentId` (строки, партии ГРН, места) переходит в `intoId`, она — «Отменена». */
  merge: (shipmentId: string, version: number, intoId: string, intoVersion: number) => api<{ shipment: Shipment }>(`/api/shipping/shipments/${encodeURIComponent(shipmentId)}/merge`, {
    method: "POST", body: JSON.stringify({ version, into_id: intoId, into_version: intoVersion }),
  }),
  /** «Сформировать» PL или DN отдельно: PL упаковывает (без DN), DN выдаёт номер без смены статуса. */
  issueDocument: (shipmentId: string, version: number, document: "pl" | "dn") => api<{ shipment: Shipment }>(`/api/shipping/shipments/${shipmentId}/issue-document`, {
    method: "POST", body: JSON.stringify({ version, document }),
  }),
  print: (shipmentId: string, document: "pl" | "dn") => api<{ forms: ShippingForm[] }>(`/api/shipping/shipments/${shipmentId}/print?document=${document}`),
  addressees: (projects?: string[]) => api<{ addressees: ProjectAddressee[] }>(`/api/shipping/project-addressees${projects?.length ? `?${new URLSearchParams(projects.map((project) => ["project", project]))}` : ""}`),
  itemAddressees: (project: string) => api<ItemAddresseesResult>(`/api/shipping/item-addressees?project=${encodeURIComponent(project)}`),
  saveItemAddressee: (project: string, item: ItemAddresseeChange) => api<ItemAddresseesResult & { warnings?: string[] }>("/api/shipping/item-addressee", {
    method: "PUT", body: JSON.stringify({ project, ...item }),
  }),
  saveItemAddressees: (project: string, items: ItemAddresseeChange[]) => api<ItemAddresseesResult & { warnings?: string[] }>("/api/shipping/item-addressees/bulk", {
    method: "PUT", body: JSON.stringify({ project, items }),
  }),
  /** `portalShipUpdFile`: файл УПД к отправке; ссылка на него встаёт в отправку. */
  uploadUpd: (shipmentId: string, version: number, file: { name: string; type: string; base64: string }) => api<{ shipment: Shipment }>("/api/shipping/upd-files", {
    method: "POST", body: JSON.stringify({ shipment_id: shipmentId, version, file_name: file.name, content_type: file.type, content_base64: file.base64 }),
  }),
  /** «Данные отправок»: скан УПД со сканера ПК склада, файл (PDF, фото, ЭДО XML/ZIP), «+ Страница» — та же очередь и то же
   *  распознавание, что у «Склад → Поставка», под правом «Отгрузка» и привязанные к отправке. */
  updScan: (shipmentId: string) => {
    const base = `/api/shipping/shipments/${encodeURIComponent(shipmentId)}/upd-scan`;
    return {
      startScanJob: (agentId?: string, targetScanner?: string) =>
        api<WarehouseScanStart>(`${base}/jobs`, { method: "POST", body: JSON.stringify({ agent_id: agentId ?? "", ...(targetScanner ? { target_scanner: targetScanner } : {}) }) }),
      scanJob: (id: string) => api<WarehouseScanJob>(`${base}/jobs/${encodeURIComponent(id)}`),
      cancelScanJob: (id: string) => api<WarehouseScanJob>(`${base}/jobs/${encodeURIComponent(id)}`, { method: "DELETE" }),
      scanFile: (file: File) => {
        const form = new FormData();
        form.append("file", file);
        return api<WarehouseScanJob>(`${base}/file`, { method: "POST", body: form });
      },
      mergeScans: (files: string[]) => api<WarehouseScanJob>(`${base}/merge`, { method: "POST", body: JSON.stringify({ files }) }),
    };
  },
  /** Прочитанный УПД ложится в отправку: файл, тип, № и дата; `number` — что делать с другим уже внесённым №. */
  applyUpdScan: (shipmentId: string, body: { version: number; scan_file: string; upd_number: string; upd_date: string | null; invoice_number: string; number?: "replace" | "keep"; edo?: boolean }) =>
    api<{ status: "applied"; shipment: Shipment; invoice: string; remark?: string } | { status: "conflict"; current: string; found: string }>(
      `/api/shipping/shipments/${encodeURIComponent(shipmentId)}/upd-scan/apply`, { method: "POST", body: JSON.stringify(body) }),
  /** Файл бумажной УПД к данным отправки проекта (то же хранилище); ссылку в карточку ставит `saveAddressee` с `upd_url`. */
  uploadCardUpd: (project: string, file: { name: string; type: string; base64: string }) => api<{ file: { id: string; url: string; name: string } }>("/api/shipping/upd-files", {
    method: "POST", body: JSON.stringify({ project, file_name: file.name, content_type: file.type, content_base64: file.base64 }),
  }),
  packPermissions: (project: string) => api<{ project: string; permissions: PackPermission[] }>(`/api/shipping/project-pack-permissions?project=${encodeURIComponent(project)}`),
  savePackPermissions: (project: string, lines: { item_index: string; quantity: string; version: number }[]) => api<{ project: string; permissions: PackPermission[] }>("/api/shipping/project-pack-permissions", {
    method: "POST", body: JSON.stringify({ project, lines }),
  }),
  /** Кто уполномочен разрешить отгрузку без УПД. */
  noUpdApprovers: async () => (await api<{ approvers: NoUpdApprover[] }>("/api/shipping/no-upd-approvers")).approvers,
  /** Отгрузка без УПД: разрешение уполномоченного по PIN (на экране кладовщика). */
  approveNoUpd: (shipmentId: string, version: number, approverId: string, pin: string) => api<{ shipment: Shipment }>(`/api/shipping/shipments/${shipmentId}/approve-no-upd`, {
    method: "POST", body: JSON.stringify({ version, approver_id: approverId, pin }),
  }),
  saveAddressee: (payload: Record<string, unknown>) => api<{ addressee: ProjectAddressee; warnings?: string[] }>("/api/shipping/project-addressee", {
    method: "PUT", body: JSON.stringify(payload),
  }),
  /** `portalShipPack`: «Упаковать» отмеченное в карточке проекта. */
  projectPack: (project: string, lines: Array<{ good_id: string; quantity: string }>) => api<{ shipment: Shipment }>("/api/shipping/project-pack", {
    method: "POST", body: JSON.stringify({ project, lines }),
  }),
  /** «Отгрузить» / «Упаковать, отгрузить позже» карточки проекта: карточка, отправка, УПД и отгрузка — одна транзакция.
   * Тот же ключ с тем же телом возвращает уже сделанное, с другим — 409. */
  projectShip: (payload: {
    project: string;
    addressee_version: number;
    lines: Array<{ good_id: string; version: number; quantity: string }>;
    addressee?: Record<string, string | null>;
    documents?: { upd_number: string; upd_date: string | null; deadline: string | null };
    upd_file?: { file_name: string; content_type: string; content_base64: string };
    ship: boolean;
    /** «Куда упаковать»: открытая отправка проекта с той же доставкой и её версия; без них — новая отправка. */
    shipment_id?: string;
    shipment_version?: number;
    /** Количество больше остатка заказа допущено явно (после предупреждения 409 `beyond_order`). */
    confirm_beyond_order?: boolean;
  }, idempotencyKey: string) => api<{ shipment: Shipment; shipped: boolean; closed: boolean; why: string; replayed: boolean;
    /** Упаковано в существующую отправку; `reissued` — у неё уже были PL/DN: перепечатать с новым составом. */
    added?: boolean; reissued?: boolean;
    /** У отправки уже был УПД: «Проверьте УПД № … — в нём должны быть и новые КБ». */
    warning?: string }>("/api/shipping/project-ship", {
    method: "POST", headers: { "Idempotency-Key": idempotencyKey }, body: JSON.stringify(payload),
  }),
  /** «Из производства»: что цех сдал, а склад ещё не принял, и что ещё в производстве. */
  fromProduction: () => api<{ rows: FromProductionRow[] }>("/api/shipping/finished-goods/from-production"),
  /** Сквозной статус проекта по КБ и журнал ходов. */
  projectGoods: (project: string) => api<ProjectGoodsStatus>(`/api/shipping/finished-goods/project?project=${encodeURIComponent(project)}`),
  /** Откат «Отгружено» — только администратор, с причиной; штуки снова «Упаковано». */
  unship: (shipmentId: string, version: number, reason: string) => api<{ shipment: Shipment }>(`/api/shipping/shipments/${shipmentId}/unship`, {
    method: "POST", body: JSON.stringify({ version, reason }),
  }),
};

const coveringsPath = (tab: CoveringTab) => `/api/references/coverings?${new URLSearchParams({ tab })}`;
function techOperationsPath(tab: TechOperationTab, query = "", limit?: number, family = false, archived = false) {
  const params = new URLSearchParams({ tab });
  if (archived) params.set("include_archived", "true");
  if (query.trim()) params.set("q", query.trim());
  if (limit) params.set("limit", String(limit));
  if (family) params.set("family", "true");
  return `/api/references/tech-operations?${params}`;
}

export const referencesApi = {
  instruments: () => visitRead<ReferenceInstrumentsResult>("/api/references/instruments"),
  instrument: (id: string) => api<{ instrument: ProductionInstrument }>(`/api/references/instruments/${encodeURIComponent(id)}`),
  updateInstrument: (id: string, payload: Partial<InstrumentInput> & { version: number }) =>
    api<{ instrument: ProductionInstrument }>(`/api/references/instruments/${encodeURIComponent(id)}`, {
      method: "PATCH", body: JSON.stringify(payload),
    }),
  instrumentHistory: (id: string) => api<InstrumentHistory>(`/api/references/instruments/${encodeURIComponent(id)}/history`),
  instrumentFileUrl: (id: string, fileId: string) => `/api/references/instruments/${encodeURIComponent(id)}/files/${encodeURIComponent(fileId)}`,
  // The lists of «База данных» are visit reads (`visitRead`): one download per visit, fresh after a write.
  bases: () => visitRead<BasesResult>("/api/references/bases"),
  cables: () => visitRead("/api/references/cables", () => api<CablesResult>("/api/references/cables").then(withConnectors)),
  coverings: (tab: CoveringTab = "cov") => visitRead<CoveringsResult>(coveringsPath(tab)),
  moveCable: (recordId: string, kind: CableKind) =>
    api<CableRow>(`/api/references/cables/${recordId}/kind`, { method: "PUT", body: JSON.stringify({ kind }) }),
  saveCableDiameters: (payload: { cable: string; dia_id: string | null; old: Record<string, string>; value: Record<string, string> }) =>
    api<CableDiameters>("/api/references/cables/diameters", { method: "PUT", body: JSON.stringify(payload) }),
  saveHookup: (recordId: string, payload: HookupPayload & { old: HookupPayload | null }) =>
    api<{ hookup: HookupWire; record: TechOperationRecord }>(`/api/references/cables/${recordId}/hookup`, { method: "PUT", body: JSON.stringify(payload) }),
  saveGauge: (gaugeId: string | null, payload: { awg: string; section_mm2: string; conductor_d_mm: string; strands: string }) =>
    api<WireGauge>(gaugeId ? `/api/references/wire-gauges/${gaugeId}` : "/api/references/wire-gauges", { method: gaugeId ? "PUT" : "POST", body: JSON.stringify(payload) }),
  deleteGauge: (gaugeId: string) => api<void>(`/api/references/wire-gauges/${gaugeId}`, { method: "DELETE" }),
  maps: () => visitRead<ReferenceMaps>("/api/references/maps"),
  saveMaps: (maps: ReferenceMaps) => api<ReferenceMaps>("/api/references/maps", {
    method: "PUT",
    body: JSON.stringify(maps),
  }),
  /** Строки одной базы и её столбцы (каждая база — своя таблица, миграция 0165); `family` — строки всего листа семьи
   *  (БД.ТЕР: «Терминалы» и «Наконечники»; БД.ПРОВ: четыре базы кабелей), столбцы остаются базы `tab`. */
  techOperations: (tab: TechOperationTab, query = "", limit?: number, family = false, archived = false) =>
    visitRead<TechOperationResult>(techOperationsPath(tab, query, limit, family, archived)),
  /** The same lists as already settled visit reads, with no await (`visitPeek`); `undefined` until they came. */
  peekTechOperations: (tab: TechOperationTab, query = "", limit?: number, family = false) =>
    visitPeek<TechOperationResult>(techOperationsPath(tab, query, limit, family)),
  peekCables: () => visitPeek<CablesResult>("/api/references/cables"),
  peekCoverings: (tab: CoveringTab = "cov") => visitPeek<CoveringsResult>(coveringsPath(tab)),
  peekInstruments: () => visitPeek<ReferenceInstrumentsResult>("/api/references/instruments"),
  /** «Перенести в …»: строка в другую базу своей семьи («Терминалы» ↔ «Наконечники», монтажные ↔ виды кабелей);
   *  id и значения строки не меняются. */
  moveRecord: (recordId: string, tab: TechOperationTab) =>
    api<TechOperationRecord>(`/api/references/tech-operations/${recordId}/tab`, { method: "PUT", body: JSON.stringify({ tab }) }),
  wireDia: () => api<WireDiaResult>("/api/references/wire-dia"),
  /** СПР.КАБ · коаксиал для генератора ЭТК: строки D1·D2·D3 и по строке на каждое другое имя кабеля (полное название,
   *  артикул поставщика, другое написание марки) с D1–D3 этого кабеля. */
  coaxDia: () => api<TechOperationResult>("/api/references/coax-dia"),
  /** «Кабель по изготовителю» генератора ЭТК: все карточки коаксиальных кабелей, коротко. */
  coaxCards: () => api<{ cards: CoaxCardChoice[] }>("/api/references/coax-cards"),
  editRecord: (id: string, edits: Array<{ field: string; old: string; value: string }>) =>
    api<TechOperationRecord>(`/api/references/tech-operations/${id}`, { method: "PATCH", body: JSON.stringify({ edits }) }),
  /** «+ Столбец» — своя колонка одной базы (у каждой базы свои). */
  addColumn: (tab: TechOperationTab, name: string) =>
    api<{ tab: TechOperationTab; name: string; records: number }>("/api/references/tech-operations/columns", {
      method: "POST", body: JSON.stringify({ tab, name }) }),
  /** Общий набор столбцов таблиц: что видно всем и в каком порядке. */
  columnViews: () => api<{ views: Record<string, SharedColumn[]>; can_edit: boolean }>("/api/references/column-views"),
  /** Пустой список снимает общий набор. */
  saveColumnView: (view: string, columns: SharedColumn[]) =>
    api<{ view: string; columns: SharedColumn[] }>(`/api/references/column-views/${encodeURIComponent(view)}`, {
      method: "PUT", body: JSON.stringify({ columns }) }),
  /** Удалить свой столбец вместе со значениями: они остаются в журнале. */
  removeColumn: (tab: TechOperationTab, name: string) =>
    api<{ tab: TechOperationTab; name: string; records: number }>("/api/references/tech-operations/columns/remove", {
      method: "POST", body: JSON.stringify({ tab, name }) }),
  /** Новая строка в базе `tab` (для кабеля — `cableTab(kind)`). */
  createRecord: (tab: TechOperationTab, fields: Record<string, string>) =>
    api<TechOperationRecord>("/api/references/tech-operations", { method: "POST", body: JSON.stringify({ tab, fields }) }),
  deleteRecord: (id: string) => api<{ id: string }>(`/api/references/tech-operations/${id}`, { method: "DELETE" }),
  /** «В архив» / «Вернуть из архива» записи базы; причина обязательна. 409 — состояние уже другое (обновите список). */
  archiveRecord: (id: string, reason: string) => api<RecordArchiveResult>(`/api/references/tech-operations/${id}/archive`, {
    method: "POST", body: JSON.stringify({ reason }) }),
  /** `brought` — ячейки, которые окно показало как переписываемые; сервер перепишет только их, иначе 409. */
  unarchiveRecord: (id: string, reason: string, brought: BroughtCell[]) => api<RecordArchiveResult>(`/api/references/tech-operations/${id}/unarchive`, {
    method: "POST", body: JSON.stringify({ reason, brought }) }),
  /** «Где используется» перед «В архив» — сведения, не запрет: первые места, сколько всего, успела ли проверка. */
  recordUsage: (id: string) => api<RecordUsage>(`/api/references/tech-operations/${id}/usage`),
  /** Ячейки, которые возврат перепишет по действующей строке той же марки / артикула, — быстрый ответ, без проверки ЭТК. `refused` — сервер
   *  откажет в «В архив» / «Вернуть» при любой причине: почему и что сделать. */
  recordReturnPlan: (id: string) => api<{ brought: BroughtCell[]; refused?: string }>(`/api/references/tech-operations/${id}/return-plan`),
  /** Что архив / возврат изменит в выданных ЭТК — отдельно от «Где используется», чтобы список мест не ждал проверки ЭТК. */
  recordReissue: (id: string) => api<RecordReissue>(`/api/references/tech-operations/${id}/reissue`),
  equipmentNumber: (type: string) =>
    api<{ inventory: string; row: string }>(`/api/references/tech-operations/equipment-number?${new URLSearchParams({ type })}`),
  deleteEquipment: (id: string) => api<{ id: string }>(`/api/references/equipment/${id}`, { method: "DELETE" }),
  duplicateRecord: (id: string) =>
    api<TechOperationRecord>(`/api/references/tech-operations/${id}/duplicate`, { method: "POST" }),
  crimps: (id: string) => api<CrimpOverview>(`/api/references/tech-operations/${id}/crimps`),
  equipmentShown: () => visitRead<{ ids: string[] }>("/api/references/equipment-shown"),
  equipmentSetupBy: () => visitRead<{ technician_ids: string[] }>("/api/references/equipment-setup-by"),
  equipmentModels: () => visitRead<{ models: EquipmentModelInfo[]; screen_groups?: EquipmentScreenGroup[] }>("/api/references/equipment-models"),
  setEquipmentScreenGroup: (modelId: string, group: string | null) =>
    api<EquipmentModelInfo>(`/api/references/equipment-models/${modelId}/screen-group`, { method: "PUT", body: JSON.stringify({ group }) }),
  equipmentLinksReport: () => visitRead<EquipmentLinksReport>("/api/references/equipment-links/report"),
  setEquipmentRole: (modelId: string, role: EquipmentRole) =>
    api<EquipmentModelInfo>(`/api/references/equipment-models/${modelId}/role`, { method: "PUT", body: JSON.stringify({ role }) }),
  /** «Обслуживает» единицы обеспечивающего оборудования: весь список обслуживаемых единиц. */
  setEquipmentServes: (unitId: string, unitIds: string[]) =>
    api<{ serves_unit_ids: string[] }>(`/api/references/tech-operations/${unitId}/serves`, { method: "PUT", body: JSON.stringify({ unit_ids: unitIds }) }),
  /** Единица БД.ОБ → другая модель (null — своя модель). */
  setEquipmentUnitModel: (unitId: string, modelId: string | null) =>
    api<{ equipment_model_id: string }>(`/api/references/tech-operations/${unitId}/equipment-model`, { method: "PUT", body: JSON.stringify({ model_id: modelId }) }),
  crimpCodes: () => visitRead<CrimpCodes>("/api/references/tech-operations/crimp-codes"),
  crimpTargets: () => visitRead<CrimpTargets>("/api/references/tech-operations/crimp-targets"),
  crimpTerminal: (toolId: string, terminalId: string, add: boolean) =>
    api<CrimpTerminal>(`/api/references/tech-operations/${toolId}/crimps/terminals/${terminalId}`, { method: add ? "POST" : "DELETE" }),
  crimpTarget: (toolId: string, target: CrimpTarget, add: boolean) =>
    api<{ targets: CrimpTarget[] }>(`/api/references/tech-operations/${toolId}/crimps/targets${add ? "" : "/remove"}`, {
      method: "POST", body: JSON.stringify(target),
    }),
  resolveTerminal: (payload: { article: string; wires: string[]; folded?: boolean; gost_awg?: Record<string, number> } & SharedContacts) =>
    api<TerminalResolution>("/api/references/technology/resolve-terminal", { method: "POST", body: JSON.stringify(payload) }),
};

export interface CrimpTerminal {
  id: string; display_text: string; article: string; series: string; maker: string; kind: string;
  applicator: string; doubtful: boolean;
}
export interface CrimpTarget { kind: string; key: string; label: string }
export interface CrimpOverview { code: string; terminals: CrimpTerminal[]; targets: CrimpTarget[] }
export interface CrimpCodes { owners: Record<string, string>; missing: Array<{ code: string; count: number }> }
export interface CrimpSeries { series: string; maker: string; articles: string[]; doubtful: boolean }
export interface CrimpTargets { by_code: Record<string, CrimpSeries[]> }

/** Кто с кем в контакте: строка на провод из `wires` — сколько жил и их контакты; `per` — «двойной обжим», проводов в каждом контакте; `doubled` — контакты, отмеченные двойными. Нет ничего —
 *  каждый провод в своём контакте. */
export interface SharedContacts { contacts?: Array<{ count: number; contacts: string[] }>; per?: number; doubled?: string[] }

export interface TerminalResolution {
  applicator: string;
  crimp_height: string;
  pull_force: string;
  by_section: Array<{ section: string; crimp_height: string; pull_force: string; applicator: string; range_only: boolean; found: boolean; gap?: string;
    /** Высота нескольких проводов в контакте по сумме их сечений — чем она не из таблицы производителя; стоит у числа. */ note?: string }>;
  /** Почему ячейки базы не дают нормы одному проводу; у провода с известным сечением — в его строке. Поля нет — причины нет (или ответ прежней версии). */
  gap?: string;
}

export const techcardsApi = {
  list: () => api<{ items: ProjectTechcard[] }>("/api/techcards/projects"),
  /** Одна карточка ТК по id — генератор и вкладка «ТК КБn» не тянут весь список со всеми ЭТК. */
  get: (cardId: string) => api<ProjectTechcard>(`/api/techcards/projects/${encodeURIComponent(cardId)}`),
  /** Налаженные станки карточки по позициям ЭТК (открытые задания) — для строк пула на экране ЭТК. */
  setupUnits: (cardId: string) => api<{ units: EtkSetupUnit[] }>(`/api/techcards/projects/${encodeURIComponent(cardId)}/setup-units`),
  /** Библиотека операций; карточки архивных операций — только с `archived` («Показать архив»), иначе их нет ни в одном выборе. */
  templates: (archived = false) => visitRead<{ items: OperationCardSummary[] }>(`/api/techcards/templates${archived ? "?include_archived=true" : ""}`),
  /** «В архив» / «Вернуть» операции БД.ОП вместе с шаблоном; 409 — её состояние уже другое. */
  archiveOperation: (code: string, reason: string) =>
    api<{ code: string; archived: boolean; reason: string }>("/api/techcards/operations/archive", { method: "POST", body: JSON.stringify({ code, reason }) }),
  restoreOperation: (code: string) =>
    api<{ code: string; archived: boolean; reason: string }>("/api/techcards/operations/restore", { method: "POST", body: JSON.stringify({ code }) }),
  archiveUsage: (code: string) => api<OperationArchiveUsage>(`/api/techcards/operations/archive-usage?${new URLSearchParams({ code })}`),
  /** Коды операций в архиве (ключ `codeKey`): лист ЭТК пишет «операция в архиве» у операции с таким кодом. */
  archivedOperationCodes: () => visitRead<{ codes: string[] }>("/api/techcards/operations/archived"),
  template: (templateId: string) =>
    api<OperationCardDetail>(`/api/techcards/templates/${encodeURIComponent(templateId)}`),
  saveTemplate: (templateId: string, record: OperationRecordEdit) =>
    api<OperationCardDetail>(`/api/techcards/templates/${encodeURIComponent(templateId)}`, {
      method: "PUT",
      body: JSON.stringify(record),
    }),
  /** «Создать операцию»: строка БД.ОП и карточка БД.ТК вместе — пустая или копия `copy_of`. */
  createOperation: (body: { code: string; name: string; copy_of?: string; category?: string }) =>
    api<{ code: string; name: string; record: TechOperationRecord; templates: OperationCardDetail[] }>("/api/techcards/operations", {
      method: "POST", body: JSON.stringify(body),
    }),
  templateSheets: () => api<{ list: TemplateSheet[]; drafts: TemplateSheetDraft[] }>("/api/techcards/template-sheets"),
  openTemplateDraft: (templateId: string, title: string) =>
    api<TemplateSheetDraft>("/api/techcards/template-sheets/drafts", {
      method: "POST", body: JSON.stringify({ template_id: templateId, title }),
    }),
  templateDraft: (draftId: string) => api<TemplateSheetDraft>(`/api/techcards/template-sheets/drafts/${draftId}`),
  /** `baseUpdatedAt` — «Изменён» черновика, который правят на экране: черновик записали из другого окна или шаблон
   *  изменили после открытия — 409, сетка не записывается. */
  editTemplateDraft: (draftId: string, rows: string[][], baseUpdatedAt?: string) =>
    api<TemplateSheetDraft>(`/api/techcards/template-sheets/drafts/${draftId}`, {
      method: "PUT", body: JSON.stringify(baseUpdatedAt ? { rows, base_updated_at: baseUpdatedAt } : { rows }),
    }),
  saveTemplateDraft: (draftId: string, form: { title: string; category: string; description: string }) =>
    api<TemplateSheetSaveResult>(`/api/techcards/template-sheets/drafts/${draftId}/save`, {
      method: "POST", body: JSON.stringify(form),
    }),
  dropTemplateDraft: (draftId: string) =>
    api<{ dropped: boolean }>(`/api/techcards/template-sheets/drafts/${draftId}`, { method: "DELETE" }),
  deleteTemplateSheet: (templateId: string) =>
    api<{ deleted: boolean; id: string; title: string }>(`/api/techcards/template-sheets/${encodeURIComponent(templateId)}`, { method: "DELETE" }),
  /** «Править операцию»; `toTemplate` — «Сохранить также в шаблон»: правка уходит и в шаблон операции. */
  editOperation: (cardId: string, version: number, operationKey: string, operation: Record<string, unknown>, toTemplate = false) =>
    api<ProjectTechcard>(`/api/techcards/projects/${cardId}/operations/${encodeURIComponent(operationKey)}`, {
      method: "PUT",
      body: JSON.stringify(toTemplate ? { version, operation, to_template: true } : { version, operation }),
    }),
  /** «Вернуть операцию к шаблону» до подтверждения: что изменится (`changes`) и отметка показанного (`seen`) — с ней подтверждают. */
  operationReturnPreview: (cardId: string, operationKey: string) =>
    api<{ changes: unknown; seen: string }>(`/api/techcards/projects/${cardId}/template-return/${encodeURIComponent(operationKey)}`),
  /** «Вернуть операцию к шаблону»: ручная правка снята, карта операции — по шаблону; новая ревизия. */
  returnOperation: (cardId: string, version: number, operationKey: string, seen: string) =>
    api<ProjectTechcard>(`/api/techcards/projects/${cardId}/template-return/${encodeURIComponent(operationKey)}`, {
      method: "POST",
      body: JSON.stringify({ version, seen }),
    }),
  /** «ЭТК: правка размеров» (наладчик, 20.11.2026): зачистка начала / конца резки провода, мм; новая ревизия
   *  «правка наладчика», технологу — уведомление. */
  editSizes: (cardId: string, version: number, operationKey: string, sizes: { strip_front_mm?: string; strip_back_mm?: string }) =>
    api<ProjectTechcard>(`/api/techcards/projects/${cardId}/operations/${encodeURIComponent(operationKey)}/sizes`, {
      method: "PATCH",
      body: JSON.stringify({ version, ...sizes }),
    }),
  /** «Сохранить ПФ»: операции ЭТК по полуфабрикатам (блоки схемы, порядок операций в блоке — порядок работы). */
  saveRoute: (cardId: string, version: number, route: Record<string, unknown>) =>
    api<ProjectTechcard>(`/api/techcards/projects/${cardId}/route`, {
      method: "PUT",
      body: JSON.stringify({ version, route }),
    }),
  /** «Предложить разбивку на ПФ»: схема по правилу генератора (ручная сборка — её блоки); ничего не сохраняет. */
  proposeRoute: (cardId: string) =>
    api<{ route: EtkRoute; same: boolean; rule: "generator" | "blocks" }>(`/api/techcards/projects/${cardId}/route/propose`, { method: "POST" }),
  importGrapher: (filename: string, contentBase64: string, components: Array<{ id: string; article: string; name: string }> = [],
    sheet: GrapherSheetRow[] = []) =>
    api<GrapherImportResult>("/api/techcards/grapher/import", {
      method: "POST", body: JSON.stringify({ filename, content_base64: contentBase64, components, sheet }),
    }),
  create: (payload: {
    project: string;
    item_index: string;
    product_name: string;
    source_calculation: string;
    deadline: string | null;
  }) => api<ProjectTechcard>("/api/techcards/projects", {
    method: "POST",
    body: JSON.stringify(payload),
  }),
  rebuild: (cardId: string, version: number, document: Record<string, unknown>) =>
    api<ProjectTechcard>(`/api/techcards/projects/${cardId}/etk`, {
      method: "PUT",
      body: JSON.stringify({ version, document }),
    }),
  /** generatorOrigin — типовая сборка, из которой «Поправить вручную» сделало ручную (`generator_origin`, та же форма). */
  /** accepted — принятое как есть на «Проверке» генератора (`accepted_warnings`; кто и когда ставит сервер); без него
   *  у ЭТК остаётся принятое в её документе. */
  autoBuild: (cardId: string, version: number, config: Record<string, unknown>, draftId?: string, generatorOrigin?: Record<string, unknown>,
    accepted?: Array<{ key: string; text: string; reason: string }>) =>
    api<ProjectTechcard>(`/api/techcards/projects/${cardId}/build`, {
      method: "POST",
      body: JSON.stringify({ version, config, ...(draftId ? { draft_id: draftId } : {}), ...(generatorOrigin ? { generator_origin: generatorOrigin } : {}),
        ...(accepted ? { accepted_warnings: accepted } : {}) }),
    }),
  /** Схема ПФ и «Проверка» генератора: та же сборка без записи — техкарта, какой она станет (ревизии нет); у выданной —
   *  `changes`, что изменит «Выпустить ревизию N». */
  buildPreview: (cardId: string, version: number, config: Record<string, unknown>, accepted?: Array<{ key: string; text: string; reason: string }>) =>
    api<ProjectTechcard>(`/api/techcards/projects/${cardId}/build/preview`, {
      method: "POST",
      body: JSON.stringify({ version, config, ...(accepted ? { accepted_warnings: accepted } : {}) }),
    }),
  /** accepted — «Выпустить с N предупреждениями» листа ЭТК: непринятые предупреждения с одной причиной (кто и когда —
   *  ставит сервер). */
  issue: (cardId: string, version: number, accepted: Array<{ key: string; text: string; reason: string }> = []) =>
    api<ProjectTechcard>(`/api/techcards/projects/${cardId}/issue`, {
      method: "POST",
      body: JSON.stringify({ version, ...(accepted.length ? { accepted_warnings: accepted } : {}) }),
    }),
  revisions: (cardId: string) =>
    api<{ items: TechcardRevision[] }>(`/api/techcards/projects/${cardId}/revisions`),
  /** Свои картинки эскиза к операциям ЭТК (одна на операцию), байты — в базе ERP. */
  sketches: (cardId: string) => api<{ items: OperationSketch[] }>(`/api/techcards/projects/${cardId}/sketches`),
  sketchUrl: (cardId: string, operationKey: string, at = "") =>
    `/api/techcards/projects/${cardId}/sketches/${encodeURIComponent(operationKey)}${at ? `?v=${encodeURIComponent(at)}` : ""}`,
  putSketch: (cardId: string, operationKey: string, file: { file_name: string; content_type: string; content_base64: string }) =>
    api<OperationSketch & { card_version?: number }>(`/api/techcards/projects/${cardId}/sketches/${encodeURIComponent(operationKey)}`, {
      method: "PUT", body: JSON.stringify(file),
    }),
  deleteSketch: (cardId: string, operationKey: string) =>
    api<{ deleted: number; card_version?: number }>(`/api/techcards/projects/${cardId}/sketches/${encodeURIComponent(operationKey)}`, { method: "DELETE" }),
  /** Рисунки стандартов к строкам СТО (без байтов); картинка — по id, кешируется браузером надолго. */
  stdFigures: () => api<{ items: StdFigure[] }>("/api/techcards/std-figures"),
  stdFigureUrl: (figure: Pick<StdFigure, "id" | "sha256">) =>
    `/api/techcards/std-figures/${encodeURIComponent(figure.id)}/image?v=${encodeURIComponent(figure.sha256.slice(0, 12))}`,
  /** База разъёмов: семейства корпусов с образцом артикула и раскладкой контактов. */
  connectorFamilies: (article = "") => visitRead<{ items: ConnectorFamily[]; match: ConnectorFamily["housing"] | null; series_count?: number }>(
    `/api/techcards/connector-families${article ? `?article=${encodeURIComponent(article)}` : ""}`),
  peekConnectorSeries: () => visitPeek<{ series: ConnectorSeries[]; match: ConnectorSeriesMatch | null }>("/api/techcards/connector-series"),
  connectorSeries: (article = "") => visitRead<{ series: ConnectorSeries[]; match: ConnectorSeriesMatch | null }>(
    `/api/techcards/connector-series${article ? `?article=${encodeURIComponent(article)}` : ""}`),
  discardDraft: (cardId: string, version: number) =>
    api<ProjectTechcard>(`/api/techcards/projects/${cardId}/etk`, {
      method: "DELETE",
      body: JSON.stringify({ version }),
    }),
};

export const operationsApi = {
  notifications: () => api<{ notifications: NotificationItem[]; unread: number }>("/api/notifications"),
  unread: () => api<{ unread: number }>("/api/notifications/unread"),
  markRead: (ids: string[] = []) => api<{ unread: number }>("/api/notifications/read", {
    method: "POST",
    body: JSON.stringify({ ids }),
  }),
  // Удаление уведомлений — `notificationsApi.remove` (notificationLinks.ts): непрочитанное только с подтверждением.
  audit: (query: AuditQuery = {}) => {
    const params = new URLSearchParams();
    (query.eventTypes ?? []).forEach((item) => params.append("event_type", item));
    (query.qEvents ?? []).forEach((item) => params.append("q_event", item));
    if (query.actor) params.set("actor", query.actor);
    if (query.q?.trim()) params.set("q", query.q.trim());
    if (query.dateFrom) params.set("date_from", query.dateFrom);
    if (query.dateTo) params.set("date_to", query.dateTo);
    if (query.before) params.set("before", query.before);
    if (query.limit) params.set("limit", String(query.limit));
    return api<AuditPage>(`/api/operations/audit${params.size ? `?${params}` : ""}`);
  },
  outbox: () => api<OutboxHealth>("/api/operations/outbox"),
  /** Вернуть остановленное задание в очередь как есть (журналируется; повторный вызов ничего не меняет). */
  retryOutbox: (id: string) =>
    api<{ id: string; requeued: boolean }>(`/api/operations/outbox/${encodeURIComponent(id)}/retry`, { method: "POST" }),
};

/** Задача модулю по проекту: её ставит арбитр ERP по событию модуля (ARCH-TRACK-3). */
export type ProjectTaskStatus = "open" | "done" | "cancelled";
export type ProjectTaskItem = {
  id: string;
  /** Номер проекта в каноническом виде («708К.4»). */
  project: string;
  /** КБ («КБ1»); пусто — задача на весь проект. */
  item_index: string;
  /** Раздел, которому задача: ключ доступа (`production`, `shipping`, …) и его название («Производство»). */
  module: string;
  module_label: string;
  /** Вид задачи: `plan_item`, `launch_task`, `ship_goods`. */
  kind: string;
  /** Текст по-русски: «Поставить в план: 708К.4 КБ1». */
  title: string;
  status: ProjectTaskStatus;
  /** «Открыта» / «Закрыта» / «Отменена». */
  status_label: string;
  created_at: string;
  closed_at: string | null;
  /** Кто закрыл: сотрудник или «Арбитр ERP». */
  closed_by: string;
  /** Тип события журнала, из которого задача родилась. */
  source_type: string;
  /** Может ли текущий сотрудник закрыть её руками. */
  can_close: boolean;
};

export const projectTasksApi = {
  list: (filters: { project?: string; module?: string; status?: ProjectTaskStatus | "" } = {}) => {
    const params = new URLSearchParams();
    for (const [key, value] of Object.entries(filters)) if (value?.trim()) params.set(key, value.trim());
    return api<{ tasks: ProjectTaskItem[] }>(`/api/project-tasks${params.size ? `?${params}` : ""}`);
  },
  close: (id: string) =>
    api<{ task: ProjectTaskItem }>(`/api/project-tasks/${encodeURIComponent(id)}/close`, { method: "POST" }),
};

/**
 * «Личная карточка» сотрудника (концепт владельца, 04.10): сводка по человеку из всех модулей, только чтение.
 * Нет данных — `null` или пустой список, не выдуманный ноль; модуль не подключён на сервере — раздел пустой
 * (`count`/`hours`/`sessions` = null).
 */
export type EmployeeCardSite = "ЦАР" | "ЖУК" | "АДМ";
export type EmployeeCardHeader = {
  id: string;
  /** ФИО. */
  name: string;
  department: string | null;
  /** Роли с русскими названиями: `{ key: "master", label: "Мастер" }`. */
  roles: Array<{ key: string; label: string }>;
  /** Площадка и её город («ЦАР» → «Москва»); null — человек видит все площадки. */
  site: EmployeeCardSite | null;
  site_label: string | null;
  active: boolean;
};
export type EmployeeCardSubordinate = { id: string; name: string; site: string | null; department: string | null };
/** Проект человека: «Исполнитель» (операции задания) и/или «Инициатор заявок»; срок — из снимка плана. */
export type EmployeeCardProject = {
  /** Номер проекта в каноническом виде («708К.4»). */
  project: string;
  roles: Array<"Исполнитель" | "Инициатор заявок">;
  /** ISO-дата; null — в снимке плана срока нет. */
  deadline: string | null;
};
export type EmployeeCardSkill = {
  /** Код операции из матрицы компетенций. */
  operation: string;
  /** Название операции из выданных техкарт или запущенных операций; null — названия нет. */
  name?: string | null;
  allowed: boolean;
  stars: number;
  /** Десятичная строка: "1.25". */
  coefficient: string;
};
export type EmployeeCardAbsence = { kind: string; from_date: string; to_date: string };
export type EmployeeCardRequest = { id: string; number: string; name: string; status: string };
export type EmployeeCardTask = {
  id: string;
  project: string;
  item_index: string | null;
  module: string;
  module_label: string;
  kind: string;
  title: string;
  created_at: string;
};
/** Кадровые данные: приходят, когда справочник сотрудников их хранит; пока поля нет в ответе — раздел их не показывает. */
export type EmployeeCardPersonnel = {
  tab_number: string | null;
  position: string | null;
  category: string | null;
  /** ISO-дата «в должности с». */
  since: string | null;
  manager_name: string | null;
};
export type EmployeeCard = {
  /** Дата, на которую собрана карточка (день цеха). */
  as_of: string;
  header: EmployeeCardHeader;
  personnel?: EmployeeCardPersonnel | null;
  /** Для мастера — монтажники его площадки, иначе пусто. */
  subordinates: EmployeeCardSubordinate[];
  projects: EmployeeCardProject[];
  skills: EmployeeCardSkill[];
  /** Текущие и будущие отсутствия по возрастанию даты; `next_vacation` — ближайший «Отпуск». */
  absences: { upcoming: EmployeeCardAbsence[]; next_vacation: EmployeeCardAbsence | null };
  /** Отработано по закрытым рабочим сессиям за текущий месяц (по календарю цеха); hours null — сессий нет. */
  hours_this_month: { month: string; label: string; hours: number | null; sessions: number | null };
  /** Свои открытые заявки: всего и первые 10, новые сверху. */
  requests: { count: number | null; items: EmployeeCardRequest[] };
  /** Открытые задачи арбитра в разделах, которые человек правит: всего и первые 10, старые сверху. */
  tasks: { count: number | null; items: EmployeeCardTask[] };
  /** Только в чужой карточке (её открывает полный доступ): задан ли разрешительный ПИН и с какого дня; сам ПИН не отдаётся. */
  approval_pin_set?: boolean;
  approval_pin_set_at?: string | null;
};

export const employeeCardApi = {
  /** Своя карточка — открыта любому вошедшему. */
  me: () => api<EmployeeCard>("/api/employee-card/me"),
  /** Чужая — только с доступом к разделу «Сотрудники» (403 без него, 404 — нет такого сотрудника). */
  byId: (id: string) => api<EmployeeCard>(`/api/employee-card/${encodeURIComponent(id)}`),
  /** «Рабочее время»: месяц ГГГГ-ММ (не задан — текущий) по дням и баланс года; чужой — по доступу к «Сотрудникам». */
  worktime: (month?: string, id?: string) =>
    api<WorkTimeView>(`/api/employee-card/${id ? encodeURIComponent(id) : "me"}/worktime${month ? `?month=${encodeURIComponent(month)}` : ""}`),
};

export type WorkTimeDay = {
  date: string;
  /** «пн» … «вс». */
  weekday: string;
  workday: boolean;
  /** Вид отсутствия («отпуск», «Отгул» …) или null. */
  absence: string | null;
  day_off: boolean;
  future: boolean;
  norm_hours: number;
  worked_hours: number | null;
  overtime_hours: number | null;
};
export type WorkTimeBalance = {
  year: number;
  from: string;
  to: string;
  overtime_hours: number;
  day_off_days: number;
  day_off_hours: number;
  balance_hours: number;
  state: "debt" | "overtime" | "even";
  label: string;
};
export type WorkTimeView = {
  employee_id: string;
  month: string;
  /** «октябрь 2026». */
  label: string;
  as_of: string;
  source: string;
  note: string;
  available: boolean;
  /** «Нет данных: …» — когда available = false. */
  no_data_reason: string | null;
  shift_hours: number | null;
  days: WorkTimeDay[];
  totals: { norm_hours: number; worked_hours: number; overtime_hours: number } | null;
  balance: WorkTimeBalance | null;
};

/**
 * Заявления на отпуск и отгул («Моя карточка» → «Отпуска и заявления»): Сотрудник → Руководитель → Кадры, каждый шаг —
 * подпись PIN или паролем. `version` — версия строки: шаг с чужой версией сервер отклоняет (409).
 */
export type LeaveKind = "vacation" | "day_off";
export type LeaveStatus = "draft" | "signed" | "approved" | "registered" | "rejected" | "withdrawn";
export type LeaveSignatureView = {
  step: string;
  step_label: string;
  decision: string;
  decision_label: string;
  signer_name: string;
  signed_at: string;
  method_label: string;
  content_version: number;
  content_sha256: string;
  comment: string;
};
export type LeaveRequestView = {
  id: string;
  employee_id: string;
  employee_name: string;
  kind: LeaveKind;
  kind_label: string;
  from_date: string;
  to_date: string;
  days: number;
  comment: string;
  status: LeaveStatus;
  status_label: string;
  /** Кто решает сейчас: ФИО руководителя (и замещающего) или «Кадры»; null — решений не ждёт. */
  waiting_for: string | null;
  content_version: number;
  content_sha256: string;
  version: number;
  created_at: string;
  updated_at: string;
  signatures: LeaveSignatureView[];
  actions: { edit: boolean; sign: boolean; decide: boolean; withdraw: boolean };
};
export type LeaveBalance = { year: number; norm: number; registered: number; pending: number; left: number };
export type LeaveOverview = {
  today: string;
  balance: LeaveBalance;
  own: LeaveRequestView[];
  /** Ждут решения этого человека (руководитель, замещающий, «Кадры»). */
  inbox: LeaveRequestView[];
  /** Журнал кадров (все, кроме черновиков); null — без доступа «Кадры». */
  journal: LeaveRequestView[] | null;
  hr: boolean;
};
export type LeaveDraft = { kind: LeaveKind; from_date: string; to_date: string; comment: string };

export const leaveApi = {
  overview: () => api<LeaveOverview>("/api/leave-requests"),
  waiting: () => api<{ count: number }>("/api/leave-requests/waiting"),
  create: (draft: LeaveDraft) =>
    api<LeaveRequestView>("/api/leave-requests", { method: "POST", body: JSON.stringify(draft) }),
  update: (id: string, version: number, draft: LeaveDraft) =>
    api<LeaveRequestView>(`/api/leave-requests/${encodeURIComponent(id)}`, { method: "PUT", body: JSON.stringify({ ...draft, version }) }),
  sign: (id: string, version: number, secret: string) =>
    api<LeaveRequestView>(`/api/leave-requests/${encodeURIComponent(id)}/sign`, { method: "POST", body: JSON.stringify({ version, secret }) }),
  decide: (id: string, version: number, approve: boolean, comment: string, secret: string) =>
    api<LeaveRequestView>(`/api/leave-requests/${encodeURIComponent(id)}/decision`, {
      method: "POST", body: JSON.stringify({ version, approve, comment, secret }),
    }),
  withdraw: (id: string, version: number, secret: string, comment: string) =>
    api<LeaveRequestView>(`/api/leave-requests/${encodeURIComponent(id)}/withdraw`, {
      method: "POST", body: JSON.stringify({ version, secret, comment }),
    }),
};

/** «Проекты» — карточки наборов (SUPPLYMAP erptechmap, TcKitset.gs). */
export interface KitsetKbStage {
  index: string;
  status: string;
  manual: boolean;
  tc: boolean;
  kit: boolean;
  review: { value: string; text: string; who: string } | null;
  /** Этапы, которые ручная смена перескочила (в порядке лестницы) — «пропущен» в карточке. */
  skipped?: string[];
  progress?: { run: number | null; counts: KbProgressCounts; warnings: string[] };
}

/** Предпросмотр ручной смены этапа (GET …/status/preview и /api/production/plan/stage-preview). */
export interface StagePreviewKb {
  kb: string;
  label: string;
  from: string;
  to: string;
  skipped: string[];
  change: boolean;
  note: string;
  warnings: string[];
  /** Что смена закроет в этой КБ и что оставит (с причиной). */
  close?: StageCloseItem[];
  keep?: StageKeepItem[];
  not_ready?: StageNotReadyItem[];
}

/** КБ, которая не готова к «ОТК»: сделано меньше тиража или ничего нет в коробках (`confirm_not_ready`). */
export interface StageNotReadyItem {
  item_index: string; label: string; name: string; planned: string; made: string; boxed: string; text: string;
}

/** Закрываемое ручной сменой вперёд: задание цеха, заявка на комплектацию, резерв техкарты. */
export interface StageCloseItem {
  kind: "task" | "kit_request" | "reserve" | string; id: string; label: string; qty: string; unit: string;
  /** Задание с выполненной работой: отменяется только с подтверждением (`confirm_cancel`); `work` — что сделано. */
  worked?: boolean;
  work?: string;
}
/** 409 смены этапа: задания с выполненной работой не подтверждены к отмене (`worked_tasks`) или перевод в «ОТК»,
 *  хотя не всё сделано (`not_ready`); при обоих — оба списка (`ApiError.detail`). */
export interface StageWorkedConflict {
  code: "worked_tasks" | "not_ready";
  message: string;
  tasks: Array<{ id: string; number: string; name: string; work: string }>;
  not_ready?: StageNotReadyItem[];
  preview_token: string;
}
export interface StageKeepItem { kind: string; label: string; reason: string }
export interface StageCascadeTotals { tasks: number; kit_requests: number; reserves: number; close: number; keep: number }

export interface StagePreview {
  project: string;
  value: string;
  kb: string;
  direction: "forward" | "back" | "auto" | "none";
  reason_required: boolean;
  error: string;
  message: string;
  terminal: string;
  blocker: string;
  kbs: StagePreviewKb[];
  warnings: string[];
  close?: StageCloseItem[];
  keep?: StageKeepItem[];
  totals?: StageCascadeTotals;
  /** «Назад ничего не открывается» — для хода назад и «авто». */
  cascade_note?: string;
  /** Перевод в «ОТК»: КБ, у которых сделано меньше тиража или ничего нет в коробках. */
  not_ready?: StageNotReadyItem[];
  /** Уходит с записью: изменилось закрываемое с момента предпросмотра — сервер ответит 409. */
  preview_token?: string;
}

export interface KitsetTile {
  project: string;
  customer: string;
  calc_source: string;
  updated_at: string;
  updated_by: string;
  assemblies: number;
  lines: number;
  kbs: string[];
  /** КБ, снятые с заказа (в `kbs` и `assemblies` их нет). */
  excluded_kbs?: string[];
  status: string;
  kb_stages: KitsetKbStage[];
  blocker: string;
  tc_ready?: boolean;
  kit_picked?: boolean;
  tc_manual?: ProjectMarkerManual;
  kit_manual?: ProjectMarkerManual;
}

export interface KitsetLot {
  lot_id: string | null;
  warehouse: string;
  grn: string;
  package: string;
  /** Версия партии из списка ГРН: уходит вместе с выбором, устаревшая даёт 409. */
  version?: number;
}

/** Что ГРН строки держит под КБ прямо сейчас; null — ничего не зарезервировано. */
export interface KitsetReserve {
  quantity: string;
  unit: string;
  lot_id: string;
  warehouse: string;
  grn: string;
  package: string;
}

export interface KitsetComponent {
  art: string;
  type: string;
  name: string;
  link: string;
  per: string;
  scrap: string;
  batch: string;
  /** шт / м — by type, as the calc import (ZPK_UNIT_BY_TYPE). */
  unit: string;
  lot: KitsetLot | null;
  reserve?: KitsetReserve | null;
  /** A printed mark without a bound ГРН: the marking printer's consumable, never picked into the kit. */
  printer_mark?: boolean;
}

/** Строка реестра «КД» (SUPPLYMAP TcKd.gs): файл хранится в базе ERP (`stored`), его отдаёт `documentUrl`.
 *  Строка из времён Google Диска без байтов — только `url` на Диск, архив для чтения. */
export interface KitsetDocument {
  id: string;
  index: string;
  name: string;
  size: number | null;
  stored: boolean;
  url: string | null;
  uploaded_at: string;
  who: string;
  /** «harness» — чертёж жгута, правится в ERP (`kitsetsApi.harness`); «harness_unlinked» — чертёж, отвязанный от позиции
   *  (хранится, «Вернуть» — `kitsetsApi.restoreHarness`); «file» — вложенный файл. */
  kind?: "harness" | "harness_unlinked" | "file";
}

/** Файл КД для общего PDF «Открыть КД»: `reason` — почему точно не войдёт; пусто — войдёт, если файл читается. */
export interface KdFileInOne { id: string; reason: string }

/** Чертёж жгута позиции (документ TECHMAP-GRAPHER, schemaVersion 1) — строка КД с текущим чертежом и история версий.
 *  `revision` — номер версии, с которым сохранять: чужое сохранение после него даёт 409. Чертежа нет — всё null.
 *  `version` — прежнее имя того же номера (текстом), сервер отдаёт его один выпуск для открытых вкладок. */
export interface HarnessDrawing {
  document: KitsetDocument | null;
  design: Record<string, unknown> | null;
  revision: number | null;
  version?: string | null;
  warnings: string[];
}

/** Строка «Истории версий»: чертёж на версию `revision`; автосохранения одного сотрудника в пределах 10 минут —
 *  одна строка (`first_revision`…`revision`, `started_at`…`saved_at`). Как появилась — сохранение, загрузка из
 *  TECHMAP-GRAPHER, восстановление (`restored_from` — из какой), начальная (чертёж до истории); `closed` — закреплена
 *  кнопкой «Сохранить версию». */
export interface HarnessRevision {
  revision: number;
  first_revision: number;
  started_at: string;
  closed: boolean;
  saved_at: string;
  saved_by: string;
  size: number;
  kind: "saved" | "imported" | "restored" | "initial";
  restored_from: number | null;
}

export interface HarnessRevisions {
  document_id: string;
  current: number;
  total: number;
  revisions: HarnessRevision[];
}

/** Документы чертежа жгута, построенные сервером из самого чертежа (techcards/harness/documents.py): ничего не хранится. */
export type HarnessDocumentKind = "connections" | "cut" | "bom";

/** Строка «Таблицы соединений» — один провод; пустое значение — «—». */
export interface HarnessConnectionRow {
  wire_id: string; index: string; mark: string; section: string; marking: string;
  from: string; to: string; color: string; color_hex: string; length_mm: number | null; route: string;
}

export interface HarnessStripStep { index: number; diameter_mm: number | null; length_mm: number; step_mm: number }
export interface HarnessCutEnd { label: string; profile: string | null; steps: HarnessStripStep[] }

/** Заготовка «Карты резки»: провод вне кабеля, кабель или оболочка; длины — мм, метраж — м на все жгуты. */
export interface HarnessCutItem {
  id: string; kind: "wire" | "cable" | "covering"; title: string; material: string | null; material_key: string | null;
  length_mm: number | null; correction_a_mm: number; correction_b_mm: number; rounding_step_mm: number;
  cut_mm: number | null; unrounded_mm: number | null; pieces: number; total_m: number | null;
  status: "ready" | "incomplete"; warnings: ("material-missing" | "length-missing")[];
}

/** Лист резки и разделки одной заготовки (провода или кабеля). */
export interface HarnessCutSheet {
  object_id: string; member_wire_ids: string[]; kind: "wire" | "cable"; title: string; material: string | null;
  a: HarnessCutEnd; b: HarnessCutEnd;
  sheath: { a_mm: number | null; b_mm: number | null; total_mm: number | null; complete: boolean } | null;
  conductors: { id: string; a: HarnessCutEnd; b: HarnessCutEnd }[];
  warnings: string[];
}

/** Строка «Спецификации»; `key` — тот же ключ, по которому на чертеже стоят позиции, порядок и правки текста. */
export interface HarnessBomRow {
  key: string; position: number; index: string; designation: string; name: string; amount: number | null;
  unit: string; note: string; object_ids: string[];
}

export interface HarnessDocuments {
  connections: { kind: "connections"; rows: HarnessConnectionRow[] };
  cut: { kind: "cut"; quantity: number; items: HarnessCutItem[]; sheets: HarnessCutSheet[]; status: "ready" | "incomplete" };
  bom: { kind: "bom"; quantity: number; rows: HarnessBomRow[] };
}

/** «Ручная сборка» из чертежа: build_config (операции с `origin` = `harness:<объект>:<код>`, блоки по маршруту КД) —
 *  экран сливает её со схемой мастера через `rederive`. Ничего не сохраняется. */
export interface HarnessDerived {
  build_config: Record<string, unknown>;
  warnings: string[];
}

export interface KitsetAssembly {
  index: string;
  name: string;
  run: string;
  /** Тираж введён вручную в ERP — «Обновить из расчёта» его не меняет. */
  run_manual?: boolean;
  item: string;
  stage: KitsetKbStage | null;
  techcard: { card_id: string; status: string; issued: boolean; stages: number; revision: number } | null;
  kd: KitsetDocument[];
  components: KitsetComponent[];
  /** КБ снята с заказа: кто, когда (ISO-момент), почему; null — КБ в заказе. Снятая остаётся в карточке, `stage` у неё null. */
  excluded?: KitsetExclusion | null;
}

/** Снятие КБ с заказа (кто, когда, почему). */
export interface KitsetExclusion { who: string; at: string; reason: string }

/** Ответ «Снять с заказа» / «Вернуть в заказ»: новая версия карточки; `reserve_error` — резерв ГРН пересчитан не полностью
 *  (само снятие или возврат уже записаны). */
export interface KbExclusionResult {
  project: string;
  index: string;
  version: number;
  excluded: KitsetExclusion | null;
  reserve_error: string;
}

/** КБ проекта перед отправкой на комплектацию: живая заявка — уже отправлена, второй раз не уйдёт. */
export interface KitsetIssueAssembly {
  index: string;
  name: string;
  /** Тираж КБ, штук. */
  run?: string;
  has_items: boolean;
  /** Состав есть, но каждая позиция выпадает из заявки (давальческие, расходник маркиратора): почему отправлять нечего. */
  nothing_to_pick?: string;
  request: { id: string; no: string; status: string } | null;
}

export interface KitsetCard {
  project: string;
  customer: string;
  calc_source: string;
  /** Ссылка на папку проекта (http/https); null — не задана. */
  folder_url?: string | null;
  updated_at: string;
  updated_by: string;
  version: number;
  status: string;
  blocker: string;
  /** Активный блокер журнала проекта: вид, причина, с какого момента, кто поставил. */
  blocker_info?: { type: string; text: string; since: string; who: string } | null;
  deadline?: string | null;
  journal?: KitsetJournalEvent[];
  stages: string[];
  review_values: string[];
  terminals?: string[];
  blockers?: string[];
  assemblies: KitsetAssembly[];
  tc_ready?: boolean;
  kit_picked?: boolean;
  tc_manual?: ProjectMarkerManual;
  kit_manual?: ProjectMarkerManual;
  /** Что держит проект от удаления (словами для строки меню) и отказ сервера целиком; пусто — удалить можно. */
  delete_holds?: string[];
  delete_refusal?: string;
}

export interface KitsetJournalEvent {
  id: string;
  occurred_at: string;
  who: string;
  kind: string;
  blocker: string;
  text: string;
  item_index: string;
  value: string;
  /** Для смены этапа: что было и почему (назад — причина обязательна). */
  from_value?: string;
  reason?: string;
  /** «run» — запись смены тиража КБ (`value` — новый тираж, `reason` — причина). */
  field?: string;
}

/** Смена статуса проекта в один клик (POST …/status): этап на все КБ, «авто», закрытие, блокер. */
export type ProjectStatusAction = { action: "status"; value: string; text?: string; reason?: string; preview_token?: string; confirm_cancel?: boolean; confirm_not_ready?: boolean }
  | { action: "block"; value: string; text: string }
  | { action: "unblock"; text?: string }
  | { action: "marker"; field: ProjectMarkerField; value: ProjectMarkerValue };

/** Отметки проекта «ТК готова» и «КБ набрана»: считаются по фактам, вручную — «да» / «нет», «авто» снимает ручную. */
export type ProjectMarkerField = "tc_ready" | "kit_picked";
export type ProjectMarkerValue = "да" | "нет" | "авто";
/** Ручная отметка проекта: «да» / «нет»; null — считается по фактам. */
export type ProjectMarkerManual = "да" | "нет" | null;
export interface ProjectMarkers {
  tc_ready?: boolean;
  kit_picked?: boolean;
  tc_manual?: ProjectMarkerManual;
  kit_manual?: ProjectMarkerManual;
}

/** Тираж КБ, введённый вручную: что пошло следом — «Заказано» готовой продукции, заявка на комплектацию, резерв ГРН. */
export interface KitsetRunResult {
  project: string;
  index: string;
  run: string;
  run_from: string;
  version: number;
  ship_error: string;
  /** Живая заявка на комплектацию этой КБ; null — КБ на комплектацию не отправляли (или см. kit_error). */
  kit: { id: string; no: string; status: string; changed: boolean; note?: string } | null;
  kit_error: string;
  reserve_error: string;
}

export interface KitsetLoadResult {
  project: string;
  assemblies: number;
  lines: number;
  erp_error: string;
  ship_error: string;
  ship_to_error: string;
  deadline_error: string;
  /** «Сразу создать заявки на закупку»: null — галочка не стояла или заявки не созданы (см. requests_error). */
  requests?: { created: number; existing: number; skipped: string[] } | null;
  requests_error?: string;
  /** Не пусто — резерв ГРН пересчитался не полностью. */
  reserve_error?: string;
  /** Что «Обновить из расчёта» не сохранило: строки артикула, число которых изменилось, снятый ГРН. */
  notes?: string[];
}

export interface KdPullResult {
  attached: Array<[string, string]>;
  already_present: number;
  assemblies_without_files: string[];
  /** КБ, в названии которых нет децимального номера: файл к ним не подобрать. */
  assemblies_without_designation?: string[];
  files_unmatched: string[];
  failed: string[];
  /** Same name already attached, but the file on Drive differs in size — not replaced. */
  changed?: string[];
  folder_url: string;
  folder_found_now: boolean;
}

export interface KitsetSupplyLine {
  /** Opaque supply selection key; absent on older servers. */
  key?: string;
  art: string;
  name: string;
  /** Where the name comes from: ref — справочник ERP, spec — спецификация, stock — склад, site — сайт, "" — not found. */
  name_source?: "ref" | "spec" | "stock" | "site" | "";
  /** Tooltip of the name: its source, or why the article is unknown. */
  name_hint?: string;
  /** «Стадия» in one word: short · kitting · procurement · received · outside · stock · none. */
  state?: string;
  state_label?: string;
  state_tone?: "ok" | "warn" | "danger" | "info" | "neutral";
  /** The numbers behind the state. */
  state_hint?: string;
  kbs: string[];
  need: string;
  unit: string;
  grn: string;
  stage: string;
  received: boolean;
  rows: Array<{ where: string; status: string; source_id: string }>;
}

export interface KitsetStockLot {
  lot_id: string;
  warehouse: string;
  grn: string;
  package: string;
  article: string;
  name: string;
  unit: string;
  storage_location: string;
  available: string;
  /** The part of `available` that is the project's own «Со склада» reserve (absent when none). */
  reserved?: string;
  /** Версия партии: уходит с выбором в `lot.version`, устаревшая даёт 409. */
  version?: number;
}

export interface KitsetLineEdit {
  index: string;
  art: string;
  per: string;
  scrap: string;
  name?: string;
  link?: string;
  lot?: KitsetLot | null;
}

export interface KitsetDeleteResult {
  project: string;
  deleted: number;
  erp: Record<string, number>;
  cards: { cards: number; revisions: number };
  gp: { deleted: number; kept: number };
  /** Записи журнала проекта в производственном плане, снесённые вместе с проектом. */
  journal?: { deleted: number };
  /** Не пусто — резерв ГРН вернулся на склад не полностью. */
  reserve_error?: string;
  /** Хвосты без движения: журнал, запросы на комплектацию, задания, заявки на закупку; `message` — итог по-русски. */
  tails?: {
    fulfillment: { deleted: number; kept: number };
    production: { deleted: number; kept: number };
    requests: { deleted: number; kept: number };
    journal?: { deleted: number; kept: number };
    freed: number;
    kept: { section: string; label: string; reason: string }[];
    message: string;
  } | null;
  tails_error?: string;
}

const kitsetPath = (project: string) => `/api/techcards/kitsets/${encodeURIComponent(project)}`;
const harnessPath = (project: string, index: string) => `${kitsetPath(project)}/harness/${encodeURIComponent(index)}`;

/** Запись трека проекта: что создано в одном из модулей. `at` — ISO-время; null — события ещё нет (такие идут в конце). */
export type ProjectTrackEntry = {
  at: string | null;
  /** Время выданного документа, как оно на нём стоит (без пояса): показывается вместо `at`, порядок — по `at`. */
  at_local?: string;
  /** Раздел ERP по-русски: «Заявки», «Закупка», «Приёмка», «Комплектация», «Производство», «Отгрузка», «Задачи», …
   * У «Задачи» kind — текст задачи, ref — кому она («Производство»), status — «Открыта»/«Закрыта». */
  module: string;
  /** Что за запись: «Запрос на комплектацию», «Задание запущено», … */
  kind: string;
  /** Человеческий номер: SM-…, ПЗ-…, ГРН; у карточки проекта — номер проекта. */
  ref: string;
  status: string;
  /** КБ записи («КБ1»); пусто, если запись относится ко всему проекту. */
  item_index: string;
};

export type ProjectTrack = { project: string; entries: ProjectTrackEntry[] };

/** `tcLoadBomFromKit`: состав сборки для генератора и строки листа КБn расчёта (`tcCalcOps_`). */
export type KitsetBom = {
  project: string; index: string; name: string; run: string; part_qty: string; calc_source: string;
  /** `manual` — строку добавил технолог в генераторе (не расчёт): её можно убрать, «Обновить из расчёта» её не стирает. */
  components: Array<{
    id: string; type: string; name: string; art: string; kd: string; qty: number | string; manual?: boolean;
    /** Страница поставщика из расчёта: по ней генератор узнаёт карточку кабеля изготовителя. */
    link?: string;
    /** Название для показа «как в КД» (справочник ERP → спецификация → склад → сайт); `name` по-прежнему читает логика генератора. */
    title?: string; title_source?: "ref" | "stock" | "spec" | "site" | ""; title_hint?: string;
  }>;
  calc_ops: Array<{ code: string; comp: string; n: string; l: string; req: string }>;
};

/** Комплектующее, которое технолог добавляет в состав КБ: `per` — количество на одно изделие. */
export type KitComponentInput = { type: string; art: string; name: string; per: string };

export const kitsetsApi = {
  list: (sort = "upd") => api<{ items: KitsetTile[]; statuses: string[]; stages?: string[]; terminals?: string[]; blockers?: string[] }>(`/api/techcards/kitsets?sort=${encodeURIComponent(sort)}`),
  get: (project: string) => api<KitsetCard>(kitsetPath(project)),
  load: (payload: {
    url: string;
    number?: string;
    deadline?: string | null;
    ship?: { shipping_point: string; contact: string; phone: string } | null;
    requests?: { purpose: string; delivery_point: string; procurement_deadline: string } | null;
  }) => api<{ res: KitsetLoadResult }>("/api/techcards/kitsets/load", { method: "POST", body: JSON.stringify(payload) }),
  saveLines: (project: string, edits: KitsetLineEdit[]) =>
    api<{ res: { updated: number } }>(`${kitsetPath(project)}/lines`, { method: "PUT", body: JSON.stringify({ edits }) }),
  supply: (project: string) => api<{ lines: KitsetSupplyLine[] }>(`${kitsetPath(project)}/supply`),
  /** Трек проекта: записи всех модулей по времени. */
  track: (project: string) => api<ProjectTrack>(`${kitsetPath(project)}/track`),
  bom: (project: string, index: string) =>
    api<KitsetBom>(
      `${kitsetPath(project)}/bom/${encodeURIComponent(index)}`,
    ),
  /** Добавить комплектующее в состав КБ — оно встаёт в набор проекта и уходит в комплектацию. `note` — КБ уже отправлена. */
  addComponent: (project: string, index: string, row: KitComponentInput) =>
    api<{ bom: KitsetBom; note: string }>(`${kitsetPath(project)}/bom/${encodeURIComponent(index)}/components`, {
      method: "POST", body: JSON.stringify(row),
    }),
  removeComponent: (project: string, index: string, art: string) =>
    api<{ bom: KitsetBom }>(`${kitsetPath(project)}/bom/${encodeURIComponent(index)}/components/remove`, {
      method: "POST", body: JSON.stringify({ art }),
    }),
  lots: (query: string, project: string) =>
    api<{ lots: KitsetStockLot[] }>(`/api/techcards/kitsets/lots?q=${encodeURIComponent(query)}&project=${encodeURIComponent(project)}`),
  /** Перед «Отправить на комплектацию»: по каждой КБ — её живая заявка (не «Отменена») или null. */
  issueState: (project: string) =>
    api<{ project: string; assemblies: KitsetIssueAssembly[] }>(`${kitsetPath(project)}/issue`),
  /** Уходят только отмеченные КБ (`indexes`): пустой или пропущенный список сервер отклоняет. */
  issue: (project: string, deadline: string, indexes: string[]) =>
    api<{ created: Array<{ no: string; index: string; shortfall: string[] }>; skipped: string[]; already?: Array<{ index: string; no: string; status: string }>; message: string; reserve_error?: string }>(
      `${kitsetPath(project)}/issue`, { method: "POST", body: JSON.stringify({ deadline, indexes }) },
    ),
  /** «Снять с заказа»: причина обязательна; отказ — 422 с готовым текстом (что отменить сначала), 409 — карточка изменилась. */
  excludeKb: (project: string, index: string, reason: string, version: number) =>
    api<KbExclusionResult>(`${kitsetPath(project)}/kb/${encodeURIComponent(index)}/exclude`, { method: "POST", body: JSON.stringify({ reason, version }) }),
  restoreKb: (project: string, index: string, version: number) =>
    api<KbExclusionResult>(`${kitsetPath(project)}/kb/${encodeURIComponent(index)}/restore`, { method: "POST", body: JSON.stringify({ version }) }),
  remove: (project: string) => api<{ res: KitsetDeleteResult }>(kitsetPath(project), { method: "DELETE" }),
  mark: (project: string, payload: { kb: string; kind: "stage" | "tcReview"; value: string; text: string; reason?: string; preview_token?: string; confirm_cancel?: boolean; confirm_not_ready?: boolean }) =>
    api<{ msg: string }>(`${kitsetPath(project)}/marks`, { method: "POST", body: JSON.stringify(payload) }),
  stagePreview: (project: string, value: string, kb = "") =>
    api<StagePreview>(`${kitsetPath(project)}/status/preview?value=${encodeURIComponent(value)}&kb=${encodeURIComponent(kb)}`),
  kbProgress: (project: string, kb: string) =>
    api<KbProgressState>(`${kitsetPath(project)}/progress/${encodeURIComponent(kb)}`),
  saveKbProgress: (project: string, kb: string, counts: KbProgressChanges, expectedSequence: number, expectedRun: number) =>
    api<KbProgressState>(`${kitsetPath(project)}/progress/${encodeURIComponent(kb)}`, {
      method: "POST", body: JSON.stringify({ counts, expected_sequence: expectedSequence, expected_run: expectedRun }),
    }),
  setStatus: (project: string, payload: ProjectStatusAction) =>
    api<{ events: number; card: KitsetCard }>(`${kitsetPath(project)}/status`, { method: "POST", body: JSON.stringify(payload) }),
  setMarker: (project: string, field: ProjectMarkerField, value: ProjectMarkerValue) =>
    api<{ events: number; card: KitsetCard }>(`${kitsetPath(project)}/status`, { method: "POST", body: JSON.stringify({ action: "marker", field, value }) }),
  journal: (project: string, payload: { kind: "note" | "deadline"; text: string; deadline?: string | null }) =>
    api<{ card: KitsetCard }>(`${kitsetPath(project)}/journal`, { method: "POST", body: JSON.stringify(payload) }),
  setFolder: (project: string, url: string) =>
    api<{ card: KitsetCard }>(`${kitsetPath(project)}/folder`, { method: "PUT", body: JSON.stringify({ url }) }),
  folderFromCalc: (project: string) => api<{ card: KitsetCard }>(`${kitsetPath(project)}/folder/from-calc`, { method: "POST" }),
  pullKd: (project: string) => api<{ card: KitsetCard; res: KdPullResult }>(`${kitsetPath(project)}/documents/from-folder`, { method: "POST" }),
  addDocument: (project: string, payload: { index: string; file_name: string; content_type: string; content_b64: string }) =>
    api<{ res: KitsetDocument }>(`${kitsetPath(project)}/documents`, { method: "POST", body: JSON.stringify(payload) }),
  documentUrl: (project: string, id: string) => `${kitsetPath(project)}/documents/${encodeURIComponent(id)}`,
  /** «Открыть КД» — вся КД КБ одним PDF, собирает сервер. */
  kdUrl: (project: string, index: string) => `${kitsetPath(project)}/kd/${encodeURIComponent(index)}`,
  kdFiles: (project: string, index: string) => api<{ files: KdFileInOne[] }>(`${kitsetPath(project)}/kd/${encodeURIComponent(index)}/files`),
  removeDocument: (project: string, id: string) =>
    api<{ res: { deleted: number } }>(`${kitsetPath(project)}/documents/${encodeURIComponent(id)}`, { method: "DELETE" }),
  openTechcard: (project: string, index: string) =>
    api<{ card_id: string }>(`${kitsetPath(project)}/techcards/${encodeURIComponent(index)}`, { method: "POST", body: JSON.stringify({}) }),
};

/** Шаблон библиотеки компонентов жгута (последняя версия): разъём по ключу справочника и номеру версии. */
export interface HarnessComponentSummary {
  templateId: string;
  version: number;
  code: string;
  name: string;
  connectorRef: string;
  articleBindings: { sourceId: string; entityType: string; articleKey: string }[];
  createdUtc: string;
  updatedUtc: string;
  hasImage: boolean;
}

/** Версия шаблона целиком: модель TECHMAP-GRAPHER (v3–v5) и рисунки; соединитель на чертеже закрепляет
 *  `templateId` + `version` + `versionSha256`. */
export interface HarnessComponent extends HarnessComponentSummary {
  versionSha256: string;
  assets: { assetId: string; fileName: string; mediaType: "image/png"; sha256: string; sizeBytes: number }[];
  content: Record<string, unknown>;
}

/** Тело записи шаблона: модель, код и название; картинка разъёма — по желанию. */
export interface HarnessComponentInput {
  code: string;
  name: string;
  model: Record<string, unknown>;
  png_base64?: string;
}

/** Библиотечные соединители чертежа и закреплённые ими версии шаблонов; `unresolved` — соединители, чьей версии нет
 *  ни в библиотеке, ни в копии старого чертежа (рисуются по своим контактам). */
export interface HarnessPlacementGraph {
  placements: Record<string, unknown>[];
  snapshots: Record<string, unknown>[];
  unresolved: string[];
}

/** «Маршрут» позиции как его читает холст (techcards/harness/route_application.py `view`): `stale` — чертёж с тех пор
 *  изменился; `missing_refs` — части, которых в чертеже уже нет; `complete` — одна карточка «Готовый жгут» со всеми
 *  частями чертежа. Маршрута нет — `route: null`; чертежа нет — `drawing: null`. */
export interface HarnessRouteRead {
  route: {
    revision: number; document: Record<string, unknown>; drawing_document_id: string; drawing_revision: number;
    updated_at: string; updated_by: string;
  } | null;
  drawing: { document_id: string; revision: number } | null;
  stale: boolean;
  missing_refs: Array<{ kind: string; id: string }>;
  complete: boolean;
}

/** «Заполнить техкарту» (techcards/harness/route_to_assembly.py): карточки маршрута — черновиком «Ручной сборки».
 *  `route` — схема полуфабрикатов, как её собрал сборщик ЭТК (блоки с операциями, стрелки с количеством на штуку);
 *  `draft` — сохранённый черновик (при просмотре — null). */
export interface HarnessRouteDraft {
  dry_run: boolean;
  revision: number;
  build_config: { ops?: Array<{ label?: string; qty?: string; tOp?: string; seq?: number }> } & Record<string, unknown>;
  operations: number;
  route: {
    source: string; final: string;
    blocks: Array<{ key: string; name: string; ops: number[]; final: boolean; minutes: number }>;
    edges: Array<{ from: string; to: string; per_unit: number }>;
  } | null;
  warnings: string[];
  draft: { id: string; project: string; item_index: string; source: string; author: string; status: string; note: string; created_at: string } | null;
}

const componentsPath = "/api/techcards/harness-components";
const componentPath = (templateId: string, revision?: number) =>
  `${componentsPath}/${encodeURIComponent(templateId)}${revision === undefined ? "" : `/versions/${revision}`}`;

/** Чертёж жгута позиции — единственный сетевой слой редактора жгута: чертёж и его история, документы, «Ручная сборка»,
 *  обмен с TECHMAP-GRAPHER, справочники ERP для пикеров и библиотека компонентов. */
export const harnessApi = {
  /** Чертёж позиции; `revision` — номер версии, с которым сохранять (чертежа нет — всё null). */
  drawing: (project: string, index: string) => api<HarnessDrawing>(harnessPath(project, index)),
  /** Сохранить чертёж новой версией: `revision` — из последнего чтения (null — чертежа ещё нет; иначе 409, если его
   *  сохранили после). Чертёж, который нельзя хранить, — 422 со списком причин (`ApiError.detail.errors`).
   *  `checkpoint` — записать версию сразу закрытой строкой истории (автосохранения в неё не сольются). */
  save: (project: string, index: string, design: Record<string, unknown>, revision: number | null, options: { checkpoint?: boolean } = {}) =>
    api<HarnessDrawing & { created: boolean }>(harnessPath(project, index), { method: "PUT",
      body: JSON.stringify({ design, revision, ...(options.checkpoint ? { checkpoint: true } : {}) }) }),
  /** «Сохранить версию»: текущая версия остаётся в истории отдельной строкой; `revision` — версия на экране (иначе 409). */
  checkpoint: (project: string, index: string, revision: number | null) =>
    api<{ revision: number | null; row: HarnessRevision | null }>(`${harnessPath(project, index)}/checkpoint`, { method: "POST", body: JSON.stringify({ revision }) }),
  /** «История версий» чертежа, новые сверху. */
  revisions: (project: string, index: string) => api<HarnessRevisions>(`${harnessPath(project, index)}/revisions`),
  /** Восстановить версию: она становится чертежом новой версией; `current` — версия на экране (иначе 409). */
  restoreRevision: (project: string, index: string, revision: number, current: number | null) =>
    api<HarnessDrawing>(`${harnessPath(project, index)}/revisions/${revision}/restore`, { method: "POST", body: JSON.stringify({ revision: current }) }),
  /** «Ручная сборка» из чертежа: переданного (несохранённого в редакторе) или сохранённого. */
  derive: (project: string, index: string, design?: Record<string, unknown>) =>
    api<HarnessDerived>(`${harnessPath(project, index)}/derive`, { method: "POST", body: JSON.stringify(design ? { design } : {}) }),
  /** Документ чертежа: по чертежу из редактора (`design`, ещё не сохранённому) или по сохранённому. */
  documents: <K extends HarnessDocumentKind>(project: string, index: string, kind: K, quantity = 1, design?: Record<string, unknown>) => {
    const path = `${harnessPath(project, index)}/documents?kind=${kind}&quantity=${quantity}`;
    return design
      ? api<HarnessDocuments[K]>(path, { method: "POST", body: JSON.stringify({ design }) })
      : api<HarnessDocuments[K]>(path);
  },
  /** Документ сохранённого чертежа файлом для Excel. */
  documentsExcelUrl: (project: string, index: string, kind: HarnessDocumentKind, quantity = 1) =>
    `${harnessPath(project, index)}/documents?kind=${kind}&quantity=${quantity}&format=xlsx`,
  /** «Отвязать» чертёж от позиции: строка КД и чертёж остаются, карточка показывает его с «Вернуть». */
  unlink: (project: string, index: string, revision: number | null = null) =>
    api<{ document: KitsetDocument }>(`${harnessPath(project, index)}/unlink`, { method: "POST", body: JSON.stringify({ revision }) }),
  /** «Вернуть» отвязанный чертёж позиции (если у неё нет другого). */
  relink: (project: string, index: string, documentId: string) =>
    api<HarnessDrawing>(`${harnessPath(project, index)}/restore`, { method: "POST", body: JSON.stringify({ document_id: documentId }) }),
  /** «Удалить» отвязанный чертёж позиции насовсем, с историей версий; привязанный сервер не удалит (409). */
  removeUnlinked: (project: string, index: string, documentId: string) =>
    api<{ res: { deleted: number; revisions: number } }>(`${harnessPath(project, index)}/unlinked/${encodeURIComponent(documentId)}`, { method: "DELETE" }),
  /** «Маршрут» позиции (Маршрут v3): карточки, связи, версия и версия чертежа, на которой он построен. */
  route: (project: string, index: string) => api<HarnessRouteRead>(`${harnessPath(project, index)}/route`),
  /** Сохранить маршрут новой версией: `revision` — из последнего чтения (null — маршрута ещё нет; иначе 409, если его
   *  сохранили после); `drawingRevision` — версия чертежа, на которой маршрут построен. Нельзя хранить — 422 со списком. */
  saveRoute: (project: string, index: string, document: Record<string, unknown>, revision: number | null, drawingRevision: number) =>
    api<HarnessRouteRead>(`${harnessPath(project, index)}/route`, { method: "PUT", body: JSON.stringify({ document, revision, drawing_revision: drawingRevision }) }),
  /** «Построить по чертежу»: карточки и связи заново по сохранённому чертежу (ручные правки карточек пропадают). */
  generateRoute: (project: string, index: string, revision: number | null) =>
    api<HarnessRouteRead>(`${harnessPath(project, index)}/route/generate`, { method: "POST", body: JSON.stringify({ revision }) }),
  /** «Заполнить техкарту»: карточки маршрута — черновиком «Ручной сборки». `dryRun` — только показать результат;
   *  без него — сохранить черновик по просмотренной версии маршрута `revision` (изменился после просмотра — 409). */
  routeDraft: (project: string, index: string, revision: number | null, dryRun: boolean) =>
    api<HarnessRouteDraft>(`${harnessPath(project, index)}/route/draft${dryRun ? "?dry_run=true" : ""}`, { method: "POST", body: JSON.stringify({ revision }) }),
  /** `.techmap-project.zip` чертежа — открыть в TECHMAP-GRAPHER. */
  exportUrl: (project: string, index: string) => `${harnessPath(project, index)}/export`,
  /** Чертёж из `.techmap-project.zip` TECHMAP-GRAPHER — новой версией (та же проверка версии и содержимого). */
  import: (project: string, index: string, payload: { file_name: string; content_b64: string; revision: number | null }) =>
    api<HarnessDrawing & { created: boolean }>(`${harnessPath(project, index)}/import`, { method: "POST", body: JSON.stringify(payload) }),
  /** Справочники ERP для пикеров редактора (БД.ТЕР, БД.ПРОВ, СПР.КАБ, БД.КОАКС, БД.МАТ, разъёмы) — снимками. */
  catalog: () => api<unknown>("/api/techcards/harness-catalog"),
  /** Библиотека компонентов: последняя версия каждого шаблона. */
  components: () => api<HarnessComponentSummary[]>(componentsPath),
  /** Версия шаблона (без номера — последняя). */
  component: (templateId: string, revision?: number) => api<HarnessComponent>(componentPath(templateId, revision)),
  /** Новый шаблон библиотеки (версия 1): модель TECHMAP-GRAPHER, код и название; `png_base64` — картинка разъёма.
   *  403 — нет права «Проекты: правка»; 422 — русская причина, по которой модель не принята. */
  createComponent: (input: HarnessComponentInput) =>
    api<HarnessComponent>(componentsPath, { method: "POST", body: JSON.stringify(input) }),
  /** Новая версия шаблона (N+1); `base_revision` — версия, с которой правили (устаревшая — 409 «Шаблон уже изменил …»). */
  publishComponentVersion: (templateId: string, baseRevision: number, input: HarnessComponentInput) =>
    api<HarnessComponent>(`${componentPath(templateId)}/versions`, { method: "POST", body: JSON.stringify({ base_revision: baseRevision, ...input }) }),
  /** Рисунок версии шаблона (PNG). */
  componentAssetUrl: (templateId: string, revision: number, assetId: string) =>
    `${componentPath(templateId, revision)}/assets/${encodeURIComponent(assetId)}`,
  /** Библиотечные соединители сохранённого чертежа и закреплённые версии. */
  placements: (project: string, index: string) => api<HarnessPlacementGraph>(`${harnessPath(project, index)}/components`),
};

/** «Чертёж → схема»: черновики «Ручной сборки» по позиции проекта; финал и урок — пара для корпуса образцов. */
export type AssemblyDraftSource = "claude-code" | "server-agent" | "manual";

export interface AssemblyDraft {
  id: string;
  project: string;
  item_index: string;
  drawing_document_id: string | null;
  drawing_url: string | null;
  source: AssemblyDraftSource | string;
  author: string;
  status: "draft" | "final" | string;
  final_revision: number | null;
  lesson: string;
  note: string;
  created_at: string;
  updated_at: string;
  /** Есть только у одного черновика (GET /drafts/{id}), в списке их нет. */
  draft_config?: Record<string, unknown>;
  final_config?: Record<string, unknown> | null;
}

export const assemblyApi = {
  /** Типовая сборка генератора как «Ручная сборка»: блоки с операциями; ничего не сохраняется. */
  fromGenerator: (config: Record<string, unknown>) =>
    api<Record<string, unknown>>("/api/techcards/assembly/from-generator", { method: "POST", body: JSON.stringify({ config }) }),
  drafts: (project: string, itemIndex: string) =>
    api<{ items: AssemblyDraft[] }>(`/api/techcards/assembly/drafts?project=${encodeURIComponent(project)}&item_index=${encodeURIComponent(itemIndex)}`),
  draft: (id: string) => api<AssemblyDraft>(`/api/techcards/assembly/drafts/${encodeURIComponent(id)}`),
  setLesson: (id: string, lesson: string) =>
    api<AssemblyDraft>(`/api/techcards/assembly/drafts/${encodeURIComponent(id)}/lesson`, { method: "PUT", body: JSON.stringify({ lesson }) }),
  /** Чертёж позиции — в КД её сборки: PDF, JPG или PNG до 20 МБ. */
  uploadDrawing: (project: string, itemIndex: string, fileName: string, contentBase64: string) =>
    api<{ id: string; name: string; url: string | null }>("/api/techcards/assembly/drawings", {
      method: "POST", body: JSON.stringify({ project, item_index: itemIndex, file_name: fileName, content_base64: contentBase64 }),
    }),
  /** Несколько PDF в заданном порядке — один файл КД позиции; сервер читает все части и сохраняет всё или ничего. */
  uploadMergedDrawing: (project: string, itemIndex: string, fileName: string, files: { file_name: string; content_base64: string }[]) =>
    api<{ id: string; name: string; url: string | null; pages: { file_name: string; pages: number }[] }>("/api/techcards/assembly/drawings/merge", {
      method: "POST", body: JSON.stringify({ project, item_index: itemIndex, file_name: fileName, files }),
    }),
};

/* Черновик генератора ТК на сервере (владелец 11.10): недособранная форма генератора — своя у каждого человека за
   проектом и КБ; сохраняется поверх версии (409 — изменён в другом месте). */
export interface GeneratorDraftRecord {
  project: string;
  item_index: string;
  payload: Record<string, unknown>;
  build_fingerprint: string;
  version: number;
  created_at: string;
  updated_at: string;
}
export interface GeneratorDraftConflict { message: string; code: "generator_draft_conflict"; version: number; updated_at: string | null }

const generatorDraftUrl = (project: string, itemIndex: string) =>
  `/api/techcards/generator-draft?project=${encodeURIComponent(project)}&item_index=${encodeURIComponent(itemIndex)}`;

export const generatorDraftApi = {
  get: (project: string, itemIndex: string) => api<{ draft: GeneratorDraftRecord | null }>(generatorDraftUrl(project, itemIndex)),
  /** Повтор безвреден (`safe`): запись идёт поверх версии. keepalive — при закрытии страницы: запрос доходит и после
   *  её выгрузки. */
  save: (project: string, itemIndex: string, body: { payload: unknown; build_fingerprint: string; base_version: number }, keepalive = false) =>
    api<GeneratorDraftRecord>(generatorDraftUrl(project, itemIndex), { method: "PUT", body: JSON.stringify(body), keepalive, safe: true }),
  remove: (project: string, itemIndex: string) =>
    api<{ deleted: boolean }>(generatorDraftUrl(project, itemIndex), { method: "DELETE", safe: true }),
  /** Последний выбор печатной маркировки проводов в проекте (владелец 20.11): чем метить, ширина ленты, Ø трубки по Ø провода. */
  markDefaults: (project: string) =>
    api<{ kind: "tube" | "tape" | null; tapeMm: number | null; tubeByDia: Record<string, number> }>(
      `/api/techcards/generator-mark-defaults?project=${encodeURIComponent(project)}`),
};

/* Токены API (генератор техкарт, черновики сборки): выпускает и отзывает только полный доступ. */
export type ApiTokenStatus = "active" | "expired" | "revoked";
export interface ApiTokenRow {
  id: string;
  name: string;
  scopes: string[];
  scope_labels: string[];
  status: ApiTokenStatus;
  created_at: string | null;
  created_by: string;
  expires_at: string | null;
  last_used_at: string | null;
  revoked_at: string | null;
  revoked_by: string;
}
export interface ApiTokenIssued extends ApiTokenRow {
  /** Секрет `erp_…` приходит один раз, в ответе на выпуск. */
  token: string;
}

export const apiTokensApi = {
  list: () => api<{ tokens: ApiTokenRow[]; scopes: Record<string, string> }>("/api/auth/api-tokens"),
  issue: (payload: { name: string; scopes: string[]; days: number }) =>
    api<ApiTokenIssued>("/api/auth/api-tokens", { method: "POST", body: JSON.stringify(payload) }),
  revoke: (id: string) =>
    api<ApiTokenRow>(`/api/auth/api-tokens/${encodeURIComponent(id)}/revoke`, { method: "POST", body: JSON.stringify({}) }),
};

/** «Документы с ознакомлением» (Личная карточка, фаза 3): PDF приходит и уходит base64 внутри JSON. */
export type DocumentKind = "job_description" | "regulation" | "other";
export type DocumentScope = "all" | "department" | "job_title";
export type DocumentVersionView = {
  id: string;
  version_no: number;
  file_name: string;
  size: number;
  sha256: string;
  uploaded_by_name: string;
  uploaded_at: string;
};
export type DocumentBase = {
  id: string;
  title: string;
  kind: DocumentKind;
  kind_label: string;
  scope: DocumentScope;
  scope_label: string;
  scope_value: string;
  /** «Все сотрудники» / «Отдел: Монтаж» / «Должность: Мастер». */
  audience: string;
  archived: boolean;
  created_by_name: string;
  created_at: string;
  current: DocumentVersionView | null;
};
export type OwnDocument = DocumentBase & {
  signed: { signed_at: string; method_label: string } | null;
  /** Номер ранее подписанной редакции, когда текущая ещё не подписана. */
  signed_earlier_version: number | null;
};
export type JournalDocument = DocumentBase & {
  versions: DocumentVersionView[];
  readers: number;
  signed: number;
};
export type DocumentsOverview = { own: OwnDocument[]; journal: JournalDocument[] | null; hr: boolean };
export type SheetRow = {
  user_id: string;
  name: string;
  department: string | null;
  job_title: string | null;
  in_scope: boolean;
  signed_at: string | null;
  method_label: string | null;
};
export type DocumentSheet = DocumentBase & {
  versions: DocumentVersionView[];
  version: DocumentVersionView;
  is_current: boolean;
  readers: number;
  signed: number;
  rows: SheetRow[];
};
export type DocumentDraft = { title: string; kind: DocumentKind; scope: DocumentScope; scope_value: string };

export const documentsApi = {
  overview: () => api<DocumentsOverview>("/api/documents"),
  pending: () => api<{ count: number }>("/api/documents/pending"),
  fileUrl: (versionId: string) => `/api/documents/versions/${encodeURIComponent(versionId)}/file`,
  create: (draft: DocumentDraft, file_name: string, content_base64: string) =>
    api<DocumentSheet>("/api/documents", { method: "POST", body: JSON.stringify({ ...draft, file_name, content_base64 }) }),
  sheet: (id: string, versionNo?: number) =>
    api<DocumentSheet>(`/api/documents/${encodeURIComponent(id)}/sheet${versionNo ? `?version_no=${versionNo}` : ""}`),
  addVersion: (id: string, file_name: string, content_base64: string) =>
    api<DocumentSheet>(`/api/documents/${encodeURIComponent(id)}/versions`, { method: "POST", body: JSON.stringify({ file_name, content_base64 }) }),
  archive: (id: string, archived: boolean) =>
    api<DocumentSheet>(`/api/documents/${encodeURIComponent(id)}/archive`, { method: "POST", body: JSON.stringify({ archived }) }),
  removeVersion: (versionId: string) =>
    api<{ deleted_document: boolean; document: DocumentSheet | null }>(`/api/documents/versions/${encodeURIComponent(versionId)}`, { method: "DELETE" }),
  acknowledge: (versionId: string, secret: string) =>
    api<DocumentsOverview>(`/api/documents/versions/${encodeURIComponent(versionId)}/acknowledge`, { method: "POST", body: JSON.stringify({ secret }) }),
};

/* Комплект ТД по ЕСТД: выпуски, нормоконтроль, печать. 422 при смене статуса несёт detail.findings (ApiError.detail). */
const tdPath = (id: string) => `/api/techcards/td-issues/${encodeURIComponent(id)}`;
const tdPost = (body: unknown) => ({ method: "POST", body: JSON.stringify(body) });
const tdCardPath = (cardId: string) => `/api/techcards/projects/${encodeURIComponent(cardId)}/td-issues`;

export const listTdIssues = (cardId: string) => api<TdIssue[]>(tdCardPath(cardId));
export const createTdIssue = (cardId: string, input: TdIssueInput) => api<TdIssue>(tdCardPath(cardId), tdPost(input));
export const getTdIssue = (id: string) => api<TdIssue>(tdPath(id));
export const updateTdIssue = (id: string, version: number, input: TdIssueInput) =>
  api<TdIssue>(tdPath(id), { method: "PUT", body: JSON.stringify({ version, ...input }) });
export const resnapshotTdIssue = (id: string, version: number) => api<TdIssue>(`${tdPath(id)}/resnapshot`, tdPost({ version }));
export const setTdIssueStatus = (id: string, version: number, to: "signing" | "draft" | "active" | "annulled") =>
  api<TdIssue>(`${tdPath(id)}/status`, tdPost({ version, to }));
export const getTdNormcontrol = (id: string) => api<{ findings: TdFinding[] }>(`${tdPath(id)}/normcontrol`);
export const getTdPrintModel = (id: string) => api<TdPrintModel>(`${tdPath(id)}/print`);
export const getSto = (doc?: string) => api<Sto>(doc ? `/api/techcards/sto?doc=${encodeURIComponent(doc)}` : "/api/techcards/sto");

/** Замечания нормоконтроля из отказа 422 (смена статуса заблокирована); пусто, если отказ другой. */
export function tdFindingsOf(reason: unknown): TdFinding[] {
  if (!(reason instanceof ApiError) || reason.status !== 422) return [];
  const findings = (reason.detail as { findings?: unknown } | undefined)?.findings;
  return Array.isArray(findings) ? (findings as TdFinding[]) : [];
}
