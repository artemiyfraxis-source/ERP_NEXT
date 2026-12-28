import { api, type ProductionBox } from "./api";

/** ОТК по изделиям (план ОТК v2, 0224): доска, карточка изделия, чек-лист, решение и брак. */

/** `rejected_batch` — брак из приёмки коробкой: решения ОТК по изделию нет, статус «Брак» записала коробка. */
export type QcItemState = "waiting" | "open" | "rework" | "rejected" | "rejected_batch" | "accepted" | "scrapped" | "idle";
export type QcColumn = "waiting" | "rework" | "rejected" | "accepted";
export type QcDisposition = "Доработка" | "Списание" | "Использовать как есть";

/** `cancelled` — только у группы доски: задание отменено, в проектах доски его нет, а брак по нему ещё ждёт решения. */
export interface QcTaskRef { id: string; number: string; project: string; item: string; name: string; quantity: number; version?: number; cancelled?: boolean }

/** Дефект последней попытки изделия (брак / доработка): код СТО (null — свой текст), название, класс, где и что именно. */
export interface QcItemDefect { code: string | null; name: string; class: string | null; location: string }

export interface QcBoardItem {
  serial_id: string;
  /** Годный замер, но автоприёмка не выполнена (ЭТК задания не прочитана): примите изделие вручную; "" — нет. */
  auto_accept_note?: string;
  position: number;
  serial_number: string;
  factory_number: string | null;
  /** «.КБ1.3» — номер без «FRX.<проект>», иначе «№ 3». */
  short: string;
  state: QcItemState;
  state_name: string;
  /** «Ждёт замера» / «Ждёт подтверждения замера» / «Ждёт отметки размера» — то же, что `state_name`; ключа нет — не ждёт (или старый сервер). */
  waits?: string;
  attempt: number;
  /** Версия открытой попытки (0 — попытки ещё нет): её шлёт запись проверки и решения. */
  version: number;
  /** Версия последней попытки — для решения по браку. */
  review_version: number;
  reason: string;
  defect_number: string | null;
  defect_character: string;
  defect_description: string;
  defects?: QcItemDefect[];
  decided_at: string | null;
  inspector: string;
  disposition: QcDisposition | null;
  act_reference: string;
  disposed_by: string;
  disposed_at: string | null;
  /** Вернулось с доработки, новая попытка уже открыта: решение прошлой — что перепроверить и кто отправил. Нет ключа — такой
   *  попытки нет (или старый сервер). */
  before_rework?: Pick<QcBoardItem, "defects" | "reason" | "defect_number" | "defect_character" | "defect_description" | "inspector" | "decided_at" | "disposition"
    | "act_reference" | "disposed_by" | "disposed_at">;
}

/** Ход замеров КСВН задания (бывший обзор «Замеры КСВН»): контроль ЭТК, «померено N из M», брак, норма. */
export interface QcVswrProgress { mode: "all" | "sample" | "none" | "unread"; every: number | null; total: number; measured: number; failed: number; norm_vswr_max: number | null }

/** «Контроль ОТК» ЭТК (03.12): все / 1 шт. на партию / 1 из N / без проверки; `escalated` — выборка не прошла, контроль сплошной. */
export interface QcOtkControl { mode: "all" | "batch" | "sample" | "none"; every: number | null; text: string; escalated: boolean; escalation_reason: string }
export interface QcBatchPassport { number: string; available: boolean; quantity: number; pdf_url: string }

export interface QcBoardGroup {
  key: string;
  column: QcColumn;
  kind: "items" | "batch" | "defect" | "box_reject";
  task: QcTaskRef | null;
  /** «КСВН каждое · паспорт» — что требует ЭТК. */
  control: string;
  /** «ОТК 1 из 50» / «сплошной — выборка не прошла»; уже включён в `control`. */
  otk?: string;
  handed_at: string | null;
  vswr: QcVswrProgress | null;
  items: QcBoardItem[];
  /** `rework_of` — браки коробок, штуки которых сданы сюда после доработки (коробка R); у обычной коробки пусто. */
  box?: ProductionBox & { rework_of?: string[] };
  defect?: { id: string; number: string; version: number; quantity: number; character: string; description: string; operator: string };
  /** `inspector` — контролёр приёмки коробки («Кто зафиксировал»). */
  rejection?: { id: string; defect_number: string | null; rejected: number; character: string; description: string; inspector?: string; box: string };
}

/** Счётчики изделий (или штук партии) КБ и проекта на доске ОТК. accepted — только приёмка ОТК; rejected — брак, ждущий
 *  решения; scrapped — списано; without_qc — КБ отгружена, а решения ОТК по изделию не было (старый сервер не шлёт). */
export interface QcCounts { items: number; idle: number; waiting: number; rework: number; rejected: number; accepted: number; scrapped: number; without_qc?: number }

/** КБ проекта на доске: контроль из ЭТК, норма КСВН, счётчики. `vswr_mode: "none"` — в карточке проекта нет колонки КСВН. */
export interface QcProjectKb {
  task_id: string; task_number: string; kb: string; item: string; name: string; quantity: number;
  handed_at: string | null; control: string; escalated: boolean; vswr_mode: "all" | "sample" | "none" | "unread"; vswr_norm: number | null;
  batch: boolean; counts: QcCounts; last_accepted_at: string | null; done: boolean;
  /** Брак цеха, ждущий решения, штук — отдельно от `counts` (единицы операции, не КБ); старый сервер не шлёт. */
  shop?: number;
  /** Из `counts.waiting` ждут замера КСВН, которого требует ЭТК; старый сервер не шлёт. */
  to_measure?: number;
  /** Принятых коробок КБ. На экране не показывается: растёт с каждым закрытием, и фоновым — тогда открытое окно КБ
   *  перечитывает изделия; старый сервер не шлёт. */
  boxes_closed?: number;
}

/** Проект на доске ОТК: строка таблицы «Проекты в ОТК» и содержимое карточки проекта. */
export interface QcProject {
  /** Нормализованный номер проекта (как на сервере): по нему ищут проект по коду из скана и ссылки; "" — без проекта. */
  key: string; project: string; customer: string; deadline: string | null; last_handed_at: string | null; active: boolean; counts: QcCounts; kbs: QcProjectKb[];
  /** Брак цеха, ждущий решения, штук: проект с ним остаётся на доске; в `counts` не входит. */
  shop?: number;
  /** Сумма `to_measure` по КБ. */
  to_measure?: number;
}

/** Приёмка коробки партией (последние `accepted_days` дней). */
export interface QcBatchInspection { task_id: string; box: string; quantity: number; accepted: number; rejected: number; inspector: string; inspected_at: string; handed_at?: string | null }

export interface QcBoard {
  groups: QcBoardGroup[]; workshop_defects: number; expired_instruments: number; accepted_days: number;
  /** Старый сервер этих ключей не шлёт — экран читает их как пустые. */
  projects?: QcProject[]; today?: { checked: number; rejected: number }; batch_history?: QcBatchInspection[];
}

export type QcCheckKind = "visual" | "dimensions" | "marking" | "vswr" | "continuity" | "insulation" | "passport";

export interface QcItemCheck {
  position: number;
  kind: QcCheckKind;
  title: string;
  criterion: string;
  /** Что смотрит ОТК — по пункту на шаг ЭТК (контроля исполнителя здесь нет); нет — критерий по «; ». */
  points?: string[];
  source: string;
  tools: string;
  required: boolean;
  result: "ok" | "fail" | null;
  value: string;
  instrument_id: string | null;
  suggested_instrument_id: string | null;
  checked_by: string;
  checked_at: string | null;
}

export interface QcVswr {
  id: string; attempt: number; max_vswr: number; max_vswr_mhz: number; norm_vswr_max: number | null;
  verdict: "pass" | "fail" | "border" | "held"; verdict_name: string; measured_at: string; inspector: string; instrument: string;
  /** 03.12.2026: замер до предела стенда — «выше 18 ГГц не проверяется — предел стенда» (строчными); "" — вся полоса нормы. */
  stand_note?: string;
  /** Причина повторного измерения (СТО ФРАК-002 п. 12.4.1, 0258); null — первая попытка. */
  remeasure_reason?: string | null;
  /** Решение замера по затуханию (сервер отдаёт в `_vswr_result`): нужно плитке решённого изделия. */
  loss_verdict?: "pass" | "fail" | "undefined" | null;
  /** Причина вердикта словами сервера («замер не покрывает полосу нормы…») — текст брака берётся из неё, когда КСВН не выше нормы. */
  verdict_reason?: string | null;
}

export interface QcItemLink { serial_id: string; short: string }

export interface QcItemCard {
  item: QcBoardItem & {
    task: QcTaskRef;
    etk: { item_index: string; product_name: string; revision: number | null; current_revision: number | null; case?: string; unread?: string };
    handed_at: string | null;
    status: string;
    can_check: boolean;
    /** Запишет ли сервер замер сейчас (не то же, что `can_check`: штуку в коробке R решает коробка, а замер ей нужен свой). */
    can_measure?: boolean;
    /** Паспорт изделия есть (принято ОТК или у сборки — после замера КСВН). */
    passport_available?: boolean;
    /** Когда выпущен документ паспорта; null — документа нет (паспорт лишь «готов к печати»). */
    passport_issued_at?: string | null;
    /** То же стенными часами, с которыми паспорт выпущен, — показывается как записано. */
    passport_issued_local?: string | null;
    /** ОТК решило, но паспорта нет: замер КСВН, которого требует ЭТК, не годен или не сделан — причина текстом; "" — нет причины. */
    vswr_gap?: string;
    /** Чей замер КСВН стоит за изделием: `own` — свой, `other_attempt` — у своего есть только замер до «На доработку», он не в счёт. */
    vswr_witness?: { position: number; number: string; own: boolean; outcome: string | null; incomplete: boolean; other_attempt: boolean; passes: boolean } | null;
    /** ЭТК задания не прочитана: текст для окна (паспорта нет, «Годно» сервер не примет); "" — прочитана. */
    etk_unread?: string;
    blocked: string;
    state_label: string;
    /** Образец выборки ОТК (его проверяют); остальные изделия партии принимаются по образцу. */
    otk_sample?: boolean;
    accepted_by_sample?: boolean;
    /** ЭТК велит мерить КСВН изделия (коаксиальная сборка, КСВН «каждое» или в образце КСВН), а годного замера
     *  и решения «использовать как есть» нет: без замера не принять и паспорт не выдать. */
    vswr_missing?: boolean;
    otk_control?: QcOtkControl;
  };
  checks: QcItemCheck[];
  /** Контроль исполнителя в операциях ЭТК — ОТК не повторяет, окно показывает справочно. */
  executor_points?: string[];
  /** Соседние изделия задания по позиции и ближайшее ждущее ОТК (после «Годно» окно открывает его). */
  nav?: { prev: QcItemLink | null; next: QcItemLink | null; index: number; total: number; next_waiting: QcItemLink | null };
  vswr: QcVswr | null;
  /** Строка «Затухание» сразу за «КСВН» (02.12): норма вносимых потерь и решение замера; КСВН не меряется — null. */
  loss?: QcLoss | null;
  measurements: QcVswr[];
  attempts: Array<{ attempt: number; state: string; state_name: string; decided_at: string | null; inspector: string; reason: string;
    defect_number: string | null; defect_character: string; disposition: QcDisposition | null }>;
  instruments: Array<{ id: string; inventory_number: string; name: string; verification_due: string | null; without_verification?: boolean;
    /** Серверный признак «векторный анализатор цепей» (PR #1289); в ответе без него вид берётся по реестру и названию. */
    is_vna?: boolean; instrument_type?: string; vna_app?: string }>;
  defects: Array<{ code: string; section: string; designation?: string; defect: string; criterion: string; class: string }>;
  sto: { designation: string; revision: string; title: string };
  machine: { vna: boolean; analyser_id: string | null; link: string };
}

export interface QcLoss {
  after: number;
  norm_db: number | null;
  reason: string;
  source: string;
  peak_db: number | null;
  peak_mhz: number | null;
  verdict: "pass" | "fail" | "undefined" | null;
  verdict_name: string;
}

/** Задание печати паспорта на принтер ОТК (очередь документов, 0229). */
export interface PassportQueue { waiting: number; printer: string | null; pc: string | null; online: boolean }
export interface PassportPrintJob { id: string; title: string; pages: number; printer: string; status: string; error: string }

/** Карточка задания ОТК (владелец 01.12): норма и полоса, ход КСВН, изделия плиткой, все замеры задания. */
export interface QcTaskCard {
  task: QcTaskRef;
  etk: { item_index: string; product_name: string; revision: number | null; current_revision: number | null };
  control: string;
  otk_control?: QcOtkControl;
  /** Сданные изделия, которые «Принять по выборке» примет разом. */
  can_accept_batch?: boolean;
  accept_batch_count?: number;
  batch_passport?: QcBatchPassport | null;
  handed_at: string | null;
  items_mode: boolean;
  norm: { vswr_max: number | null; band_mhz: [number | null, number | null] | null; status: string; reason: string; basis: string | null; source: string | null } | null;
  vswr: QcVswrProgress | null;
  items: Array<QcBoardItem & { in_qc: boolean; in_sample: boolean; otk_sample?: boolean; sample_of?: string | null; accepted_by_sample?: boolean; vswr: QcVswr | null; passport_available?: boolean;
    /** Запишет ли сервер замер сейчас — и штуке в коробке R, которую по изделию не проверяют; старый сервер не шлёт. */
    can_measure?: boolean;
    /** «нужен новый замер после доработки»: прежний замер не в счёт; "" — всё в порядке. */
    vswr_gap?: string }>;
  without_numbers: number;
  measurements: Array<QcVswr & { serial_id: string; number: string }>;
}

export interface QcScanItem {
  serial_id: string; serial_number: string; factory_number: string | null; task_id: string; task_number: string;
  project: string; item: string; short: string; status: string;
}

export interface QcVnaSessionInfo { id: string; mine: boolean; task_id: string | null; for_task: boolean; characterization: boolean }

export interface QcReworkItem { serial_id: string; short: string; number: string; reason: string; attempt: number; task_id?: string; project?: string; item_index?: string }

/** «Принять партию» (07.12.2026): все сданные в ОТК изделия КБ с зав. номерами, кроме отсеянных (дефект, место, решение). */
export interface QcBatchAcceptItem {
  serial_id: string; number: string; position: number; handed_at: string | null;
  values: Record<string, { text: string; bad: boolean }>;
  /** Не null — изделие принять нельзя (негодный последний замер): оно отсеяно заранее. */
  blocked: string | null;
  suggest: { code: string; location: string } | null;
  /** Ключи колонок, чей замер ЭТК требует от этого изделия, а его нет: окно предупреждает (КСВН — см. `vswr_gap`). */
  missing: string[];
  /** Почему изделие не принять по КСВН (нет годного замера, которого требует ЭТК); null — можно. Измерить или отсеять. */
  vswr_gap?: string | null;
  /** «Ждёт замера» / «Ждёт подтверждения замера» / «Ждёт отметки размера»: партией не принимается и остаётся в ней; "" — решается сейчас. */
  waits?: string;
}
export const WAIT_SIZE = "Ждёт отметки размера";
/** «3 ждут замера, 1 ждёт отметки размера» — сколько изделий чего ждёт, словами сервера (`waits`). */
export function waitCounts(items: Array<{ waits?: string }>, unit = ""): string {
  const size = items.filter((item) => item.waits === WAIT_SIZE).length;
  const say = (count: number, what: string) => (count ? `${count}${unit} ${count % 10 === 1 && count % 100 !== 11 ? "ждёт" : "ждут"} ${what}` : "");
  return [say(items.length - size, "замера"), say(size, "отметки размера")].filter(Boolean).join(", ");
}
export interface QcBatchAcceptDefect { code: string; name: string; class: string; action: string; decision: "rework" | "reject"; quick: boolean }
export interface QcBatchAcceptCard {
  task: { id: string; number: string; version: number; project: string; kb: string; name: string };
  control_text: string;
  not_handed: number;
  /** Сервер оставляет ждущих замера в партии (`waiting` запроса). Старый не шлёт: без годного замера — отказ, как раньше. */
  leaves_waiting?: boolean;
  /** ЭТК задания не прочитана: принять нельзя (сервер отвечает 409), отсеять брак и доработку — можно; "" — прочитана. */
  etk_unread?: string;
  columns: Array<{ key: string; title: string }>;
  items: QcBatchAcceptItem[];
  defects: QcBatchAcceptDefect[];
}
export interface QcBatchAcceptSifted {
  serial_id: string; decision: "rework" | "reject";
  defects: Array<{ code: string | null; name?: string; location: string }>;
}
export interface QcDecisionDefect { code: string | null; name?: string; location: string }
export interface QcBatchAcceptResult { accepted: number; rework: number; rejected: number; unmeasured: number; defect_numbers: string[]; passport: string;
  /** Остались в партии ждать; старый сервер не шлёт. `passport: "waiting"` — паспорт партии напечатается, когда решены и они. */
  waiting?: number }

/** Состояние изделия брака коробки (журнал 0269, `qc_pieces.piece_word`): ждёт решения, на доработке, сдано после
 *  доработки, принято после доработки, снова брак, допущено по акту, списано; `use_as_is` — «как есть» до 22.12.2026. */
export type QcPieceState = "pending" | "rework" | "rechecking" | "accepted" | "rejected_again" | "conceded" | "scrapped" | "use_as_is";

/** Штуки брака коробки по состояниям. Старый сервер шлёт не все ключи — недостающий читается как 0. */
export type QcRejectionPieceCounts = Partial<Record<QcPieceState, number>>;

export interface QcRejectionDecision { id: string; disposition: QcDisposition; decided_by: string; decided_at: string; act_reference: string }

/** Брак коробки ОТК (`GET /qc/rejections`): решение, версия для команд, штуки по состояниям, коробки R после доработки.
 *  `task_id`, `project`, `item_index`, `rework_boxes` — шаг T2 (старый сервер их не шлёт: КБ берётся из `item`). */
export interface QcRejectionRow {
  id: string; box_id: string; box_number: string | null; box_code: string | null; item: string; inspected_at: string; rejected: number;
  defect_number: string | null; defect_character: string; defect_description: string; status: string;
  version?: string; pieces?: QcRejectionPieceCounts; decision: QcRejectionDecision | null;
  task_id?: string; project?: string; item_index?: string;
  /** КБ принимается ОТК по изделиям: действий по коробке нет — решение по изделию в карточке изделия. */
  by_items?: boolean;
  /** Кто забраковал (решил — `decision.decided_by`); задание отменено. Старый сервер не шлёт. */
  inspector?: string; cancelled?: boolean;
  /** Коробки R «Сдать после доработки» (без коробки допуска «как есть»); `inspected` — ОТК её уже проверил (отменить
   *  сдачу нельзя); `version` — версия коробки для отмены сдачи. */
  rework_boxes?: Array<{ id: string; number: string; code?: string | null; version?: number; inspected: boolean }>;
}

/** Изделие брака коробки (`GET /qc/rejections/{id}/pieces`). */
export interface QcRejectionPiece {
  serial_id: string; position: number | null; number: string; short: string; state: QcPieceState | "";
  released_at: string | null; closed_at: string | null; closed_by: string | null;
  rework_box: { id: string; code: string; version: number } | null;
}
export interface QcRejectionPieces {
  inspection_id: string; defect_number: string | null; box: string; task: QcTaskRef; rejected: number;
  decision: QcRejectionDecision | null; version: string; counts: QcRejectionPieceCounts; pieces: QcRejectionPiece[];
}

/** Брак коробки в «Моих заданиях» (`GET /qc/rework`): его штуки сдают номерами в коробку, не по одной. Состояния, решение и
 *  коробки R — те же ключи, что в `GET /qc/rejections`; старый сервер шлёт только номера на доработке. */
export interface QcBoxRework {
  inspection_id: string; defect_number: string | null; reason: string; version: string; items: Array<{ serial_id: string; short: string; number: string }>;
  pieces?: QcRejectionPieceCounts; rework_boxes?: QcRejectionRow["rework_boxes"]; decision?: QcRejectionDecision | null;
  task_id?: string; project?: string; item_index?: string; by_items?: boolean;
}

const json = (body: unknown) => ({ method: "POST", body: JSON.stringify(body) });

export const qualityApi = {
  board: () => api<QcBoard>("/api/production/qc/board"),
  scan: (query: string) => api<{ items: QcScanItem[] }>(`/api/production/qc/scan?q=${encodeURIComponent(query)}`),
  task: (taskId: string) => api<QcTaskCard>(`/api/production/qc/tasks/${taskId}`),
  /** Чьи открытые сеансы ВАЦ и под какое задание — по данным сервера (не браузера). */
  taskVnaSessions: (taskId: string) => api<{ sessions: QcVnaSessionInfo[] }>(`/api/production/qc/tasks/${taskId}/vna-session`),
  item: (serialId: string) => api<QcItemCard>(`/api/production/qc/items/${serialId}`),
  check: (serialId: string, position: number, body: { version: number; result: "ok" | "fail" | null; value?: string; instrument_id?: string | null }) =>
    api<{ version: number; attempt: number }>(`/api/production/qc/items/${serialId}/checks/${position}`, json(body)),
  decide: (serialId: string, body: { version: number; decision: "accept" | "rework" | "reject"; reason?: string; defect_character?: string; defect_description?: string; defects?: QcDecisionDefect[] }) =>
    api<{ state: string; state_name: string; defect_number: string | null; attempt: number; passport?: string }>(`/api/production/qc/items/${serialId}/decision`, json(body)),
  /** Дефекты СТО для окна «Брак» изделия (как в «Принять партию»: быстрые кнопки, 4.13 всегда). */
  defectCatalogue: (serialId: string) => api<{ defects: QcBatchAcceptDefect[] }>(`/api/production/qc/items/${serialId}/defect-catalogue`),
  /** «Печать паспорта» — на принтер паспортов ОТК; ключ повтора — одно задание на нажатие. */
  printPassport: (taskId: string, position: number, key: string) =>
    api<{ job: PassportPrintJob }>(`/api/production/vswr/tasks/${taskId}/serials/${position}/passport/print`, json({ idempotency_key: key })),
  /** Паспорта, ждущие печати (принтер не на связи — они в очереди). */
  passportQueue: () => api<PassportQueue>("/api/production/vswr/passports/queue"),
  printTaskPassports: (taskId: string, key: string) =>
    api<{ jobs: PassportPrintJob[]; items: string[] }>(`/api/production/vswr/tasks/${taskId}/passports/print`, json({ idempotency_key: key })),
  /** «Принять по выборке» / «Принять партию без проверки»: одно действие на задание, версия — с экрана. */
  acceptBatch: (taskId: string, version?: number) =>
    api<{ accepted: number; serial_ids: string[]; passport: string }>(`/api/production/qc/tasks/${taskId}/accept-batch`, json({ version })),
  getBatchAccept: (taskId: string) => api<QcBatchAcceptCard>(`/api/production/qc/tasks/${taskId}/batch-accept`),
  /** `items` — изделия, которые контролёр видел в окне: другой набор на сервере — 409 «Партия изменилась». `waiting` — кто
   *  остаётся ждать замера; старому серверу ключ не шлём (лишних он не принимает). */
  postBatchAccept: (taskId: string, version: number, sifted: QcBatchAcceptSifted[], items: string[], waiting?: string[]) =>
    api<QcBatchAcceptResult>(`/api/production/qc/tasks/${taskId}/batch-accept`, json({ version, sifted, items, ...(waiting ? { waiting } : {}) })),
  printBatchPassport: (taskId: string, key: string) =>
    api<{ job: PassportPrintJob }>(`/api/production/qc/tasks/${taskId}/batch-passport/print`, json({ idempotency_key: key })),
  dispose: (serialId: string, version: number, disposition: QcDisposition, actReference: string) =>
    api<{ disposition: QcDisposition; box_id: string | null }>(`/api/production/qc/items/${serialId}/disposition`,
      json({ version, disposition, act_reference: actReference })),
  /** Всё, что спрашивающий должен после доработки по своим заданиям, — одним чтением на «Мои задания» (шаг T2). */
  rework: () => api<{ items: QcReworkItem[]; box_rework?: QcBoxRework[] }>("/api/production/qc/rework"),
  reworkDone: (serialId: string) => api<{ serial_id: string; status: string; attempt: number }>(`/api/production/my/serials/${serialId}/rework-done`, { method: "POST" }),
  /** Брак коробок ОТК: решения, штуки по состояниям, версия (вкладка «Брак и доработка» доски). */
  rejections: () => api<{ rejections: QcRejectionRow[] }>("/api/production/qc/rejections"),
  /** Изделия брака коробки — выбор номеров в окнах «Сдать после доработки», «Отменить сдачу», «Списать остаток». */
  rejectionPieces: (inspectionId: string) => api<QcRejectionPieces>(`/api/production/qc/rejections/${inspectionId}/pieces`),
  /** «Сдать после доработки» по браку коробки: номера с доработки — в новую коробку для ОТК; `version` — из чтения изделий. */
  reworkHandIn: (inspectionId: string, numbers: string[], version: string) =>
    api<{ box: ProductionBox; serial_ids: string[]; handed: number; rest: number; version: string }>(
      `/api/production/qc/rejections/${inspectionId}/rework-hand-in`, json({ numbers, version })),
  /** «Отменить сдачу после доработки»: коробка R, которую ОТК ещё не проверял, — изделия снова «На доработке».
   *  `version` — версия коробки R, причина обязательна. */
  cancelReworkBox: (boxId: string, version: number, reason: string) =>
    api<{ inspection_id: string; box_id: string; serial_ids: string[]; pieces: number; version: string }>(
      `/api/production/qc/rework-boxes/${boxId}/cancel`, json({ version, reason })),
  /** «Исправить решение» по браку коробки. */
  replaceRejectionDecision: (inspectionId: string, disposition: QcDisposition, actReference: string, version: string) =>
    api<{ decision: QcRejectionDecision; pieces: number; box: ProductionBox | null; version: string;
      /** Списанное сняли, а замену уже запустили: по КБ больше тиража. Решение записано; старый ответ — без поля. */
      overrun?: { launched: number; written_off: number; run: number; over: number; replacements: string[]; text: string } | null }>(
      `/api/production/qc/rejections/${inspectionId}/replace-decision`, json({ disposition, act_reference: actReference, version })),
  /** «Списать остаток доработки»: `pieces` — сколько штук на доработке видел человек (изменилось — 409). */
  scrapReworkRest: (inspectionId: string, pieces: number, reason: string) =>
    api<{ inspection_id: string; scrapped: number }>(`/api/production/qc/rejections/${inspectionId}/scrap-rework-rest`, json({ pieces, reason })),
};
