import { ApiError, api, type CableAssemblyPassport, type VnaTransfer, type VswrTracePoint } from "./api";

/* Клиент «ВАЦ — рабочее место» (план «ВАЦ только через ERP», слайс S5). Все формы экрана — в этом одном файле, по
   контракту сервера `backend/app/workflows/vna_bench_api.py` (S3/S4): входы — его модели SessionInput/Target/CheckInput,
   ответы — `_state`, `_plan`, `resolve`. Пути — под /api/production/vna-bench/*. Команды прибору асинхронны: POST ставит команду агенту и сразу
   возвращает состояние; экран опрашивает `state`, пока что-то выполняется. Тексты отказов — по-русски с сервера;
   известные коды экран переводит сам (`refusalText`), код наружу не показывается. */

/** С 26.11.2026 сервер присылает один шаг «calibration»; confidence и load_port* — только у сеанса, открытого раньше. */
export type VnaBenchStepKey = "calibration" | "confidence" | "load_port1" | "load_port2";
export type VnaBenchStatus = "pending" | "running" | "passed" | "failed" | "refused";
export type VnaBenchCheckKind = "flex" | "weekly" | "monthly";
export type VnaBenchVerdictCode = "pass" | "border" | "fail" | "not_assessed";

/** Отказ агента или сервера: `code` — для перевода на экране, `message` — русский текст сервера. */
export interface VnaBenchRefusal { code: string; message: string;
  /** Отказ плана по одной причине: какой переход и на каком порту мешает (старый сервер поля не присылает). */
  problems?: VnaStandProblem[] }
/** Одна причина отказа: переход (`null` — причина не о звене) и порт, которые она называет, и текст сервера. */
export interface VnaStandProblem { instrument_id: string | null; port: number | null; code: string; text: string }

/** Показания датчиков; неизвестное — null (никогда не выдуманный 0 °C). */
export interface VnaBenchTemperatures { vna_c: (number | null)[]; acm_c: number | null }

export interface VnaBenchDevice {
  /** Имя ПК ОТК, где работает агент. */
  pc_name: string | null;
  /** ПК привязки; наличие ВАЦ на другом ПК не меняет владельца сеанса. */
  bound_pc?: string | null;
  bound_agent_id?: string | null;
  agent_online: boolean;
  agent_last_seen?: string | null;
  agent_ip?: string | null;
  /** Свежий отчёт именно о приборе на закреплённом ПК, отдельно от связи с агентом. */
  vna_online?: boolean;
  last_seen_pc?: string | null;
  last_seen_at?: string | null;
  /** Явный перенос доступен администратору, когда другой живой ПК сообщает прибор сейчас. */
  transfer?: VnaTransfer | null;
  transfer_blocked_reason?: string | null;
  agent_version: string | null;
  /** Карточка ВАЦ в реестре СИ: «СИ.002». */
  instrument_number: string;
  instrument_id: string | null;
  /** «Planar S50180». */
  model: string;
  /** Живой заводской номер с прибора; null — прибор не ответил. */
  serial: string | null;
  /** S2VNA в состоянии «Готов». */
  s2vna_ready: boolean | null;
  /** Минут с запуска S2VNA (прогрев ≥ 40 мин). */
  warmup_min: number | null;
  temperatures: VnaBenchTemperatures | null;
  acm: { model: string; serial: string } | null;
  /** Почему прибором сейчас пользоваться нельзя (нет агента, другой серийный номер, не прогрет). */
  refusal: VnaBenchRefusal | null;
  read_at: string | null;
}

export interface VnaBenchCalibration {
  valid: boolean;
  calibrated_at: string | null;
  valid_until: string | null;
  /** Почему недействительна: «прошло 4 ч», «температура ВАЦ ушла на 1,3 °C», «коррекция К?» … */
  reason: string | null;
  temperatures: VnaBenchTemperatures | null;
}

/** Срок еженедельной и ежемесячной проверки (шевеление кабелей отменено 26.11.2026 и в сроках не бывает). */
export interface VnaBenchDue {
  kind: VnaBenchCheckKind;
  due_at: string | null;
  last_at: string | null;
  status: "ok" | "due" | "overdue" | "failed";
  /** Самая последняя проверка вида аннулирована (23.12.2026); прежний сервер поля не присылает. */
  annulled?: boolean;
}

export interface VnaBenchStep {
  key: VnaBenchStepKey;
  status: VnaBenchStatus;
  /** Итог с числами: «передача 0,031 дБ ≤ 0,1; отражение 0,12 дБ ≤ 0,4». */
  result_text: string | null;
  refusal: VnaBenchRefusal | null;
  finished_at: string | null;
}

/** Что сейчас выполняет агент: экран показывает «Выполняется: …» и опрашивает состояние. */
export interface VnaBenchCommand { label: string; state: "queued" | "running"; since: string }

/** Оснастка перехода (СТО 12.2): своя карточка СИ с файлом .s2p; `reversed` — развёрнута: к порту 1 смотрит её сторона 2, к порту 2 — сторона 1;
 *  null или нет ключа — сторону никто не называл, её выберет сервер. */
export interface VnaBenchFixture { instrument_id: string; reversed?: boolean | null }
/** Звено с названной стороной; не названную не отправляем вовсе — «false» сервер прочёл бы как слово оператора. */
export const withSide = <T extends object>(one: T, reversed: boolean | null | undefined): T & { reversed?: boolean } => reversed == null ? one : { ...one, reversed };

/** Оснастка на одной стороне: до трёх переходов подряд, от порта к изделию. Старый ответ сервера — один объект или null. */
export function fixtureChain(value: VnaBenchFixture | VnaBenchFixture[] | null | undefined): VnaBenchFixture[] {
  if (!value) return [];
  return Array.isArray(value) ? value : [value];
}

export type VnaBenchTarget =
  | {
    kind: "instrument"; instrument_id: string; number: string; name: string; serial_number: string | null;
    /** «На каком порту стоял»: «Сторона 1 → порт 1 ВАЦ, сторона 2 → порт 2; оснастка: …» (только в ответе сеанса). */
    ports?: string;
    /** Набор мер SMA-MF06: скан ведёт в «Характеристику мер», а не в замер перехода. */
    kit?: "SMA-MF06" | null;
    /** Цепочка оснастки и верхняя частота ниже, чем позволяют серия и норма; без них — «напрямую», по серии. */
    left?: VnaBenchFixture[] | VnaBenchFixture | null; right?: VnaBenchFixture[] | VnaBenchFixture | null; fmax_ghz?: number | null;
    /** Парный переход (деление пары): карточка второго перехода B; instrument_id — первый (A). Без поля — обычный замер. */
    pair_with?: string | null;
    /** Номер второго перехода пары (только в ответе сеанса). */
    pair_number?: string | null;
  }
  | {
    kind: "assembly"; task_id: string; task_number: string; position: number; serial: string | number | null; name: string;
    item: string; operation_id?: string | null;
    /** Переход стенда, который оператор поставил на кабель порта 1 / 2 (владелец 02.12.2026); без него — выбор плана. */
    port1?: string | null; port2?: string | null;
  }
  /** «Собрать сборку из базы»: разъёмы сторон А и Б, кабель и длина; без задания (владелец 01.12.2026). */
  | { kind: "adhoc"; connector_a: string; connector_b: string; cable: string; length_mm: number; name?: string;
    port1?: string | null; port2?: string | null;
    /** Ручная цепочка переходов порта 1 / 2 от порта к изделию; [] — напрямую; нет — автоподбор. */
    chain1?: string[] | null; chain2?: string[] | null;
    /** Человек подтвердил предупреждения цепочки (износ прецизионного перехода, переход без поправки). */
    chain_confirmed?: boolean;
    /** Заводской № по выбору человека (владелец 17.12.2026): текст как набран; null — без номера. */
    factory_number?: string | null };

export type VnaBenchInstrumentTarget = Extract<VnaBenchTarget, { kind: "instrument" }> & {
  interfaces_text: string;
  last_measured_at: string | null;
  /** Роль в реестре (adapter, solt_kit…) и серии разъёмов — порядок списка: переходы по серии, затем меры. */
  role?: string; series?: string;
};

/** Ресурс перехода: «warning» — выбрано 80 % или больше («ВО.050: ресурс: осталось 60 из 500»); «unknown» — предел в карточке не
 *  задан (`limit` — null): это сведение, а не предупреждение оператору. */
export interface VnaResourceWarning { instrument_id: string; number: string; port: 1 | 2; used: number; limit: number | null; text: string; status?: "warning" | "unknown" }

export interface VnaBenchPlanTrace { label: string; scale: string }

export interface VnaBenchPlan {
  /** Отпечаток цепочки этого плана: его возвращает каждый замер, и сервер откажет (`chain_changed`), если с тех пор подобрал бы
   *  другие переходы. Старый сервер поля не присылает. */
  chain_token?: string | null;
  /** Переходы цепочки, у которых ресурс на исходе или его предел не задан; нет таких — поля нет. */
  resource_warnings?: VnaResourceWarning[];
  /** Экран прибора: «ОТК — переход», «ОТК — кабельная сборка», «ОТК — один порт». */
  screen_name: string;
  band_mhz: [number, number];
  points: number;
  ifbw_hz: number;
  power_dbm: number;
  traces: VnaBenchPlanTrace[];
  /** Норма КСВН; null — нормы нет, вердикт «не оценивается». */
  norm_vswr: number | null;
  /** Источник нормы: «ЭТК 591К.3: КД заказчика», «по ДИ разъёмов», «ADP1A, изготовитель». */
  norm_source: string | null;
  /** Норма КСВН не определена: замер идёт без допуска, вердикт ставит контролёр (владелец 03.12.2026). */
  no_norm_reason?: string | null;
  /** Расширенная неопределённость U для значения нормы. */
  uncertainty: number | null;
  /** Сторона 1 → порт 1 и т. п. — что куда подключить, словами сервера. */
  connection_hint: string | null;
  /** Почему замер по плану невозможен (нет полосы в ЭТК, на полосе ЭТК больше 10001 точки, другая калибровка). */
  refusal: VnaBenchRefusal | null;
  /** Переходы между кабелями стенда (концы SMA) и разъёмами изделия; `characterized` — у перехода есть свой файл. */
  adapters?: VnaBenchAdapter[];
  /** КБ: почему поправка на переходы не вносится (или какой переход нужен). */
  adapter_note?: string | null;
  /** Своя сборка: цепочка переходов по портам для ручной смены и исключения; `warnings` — подтвердить перед замером. */
  chain?: VnaChain;
  /** «Сначала померьте переход СИ.0xx»: какой переход мерить первым. */
  adapter_to_measure?: VnaBenchAdapter | null;
  /** Какие переходы можно поставить на порт 1 / порт 2 (того же вида, что выбор плана). */
  adapter_choices?: { port1: VnaBenchAdapterChoice[]; port2: VnaBenchAdapterChoice[] };
  /** Калибровка сеанса не годится КБ по шагу прил. А.2: шаг, на котором калибровать заново, МГц. */
  grid_step_mhz?: number | null;
  /** Парный переход: чем можно дополнить выбранный переход (чужая серия стыкуется с его стороной); нет — выбора нет. */
  pair_choices?: VnaPairChoice[] | null;
  /** СИ: как каждая сторона встаёт на свой порт. Только в ответе «план», в замер не пишется; ключа нет — сервер старый или отказал
   *  раньше этой проверки. */
  stand?: VnaItemStand | null;
  /** Серия чужого разъёма пары («BNC») — для строки «меры серии … ещё не закуплены»; без неё — «этой серии». */
  pair_series?: string | null;
  /** СИ без выбранной цепочки (владелец 04.12.2026): подбор переходов по разъёмам — выбор плана по сторонам и что ещё
   *  подходит (снятые первыми). Только в ответе «план», в замер не пишется; оператор может заменить. */
  fixture_suggestion?: VnaBenchFixtureSuggestion | null;
}
/** Что в плане есть всегда — и в сеансе, и до него. */
export type VnaPlanParts = Omit<VnaBenchPlan, "band_mhz" | "points" | "ifbw_hz" | "power_dbm">;
/** План до сеанса. Полоса и настройки null — план не составлен: станция не описана или задание не готово. */
export interface VnaPlanBefore extends VnaPlanParts {
  band_mhz: [number, number] | null; points: number | null; ifbw_hz: number | null; power_dbm: number | null;
  /** Отказ самого изделия на этом наборе переходов портов; `refusal` — почему не открыть сеанс сейчас. */
  target_refusal?: VnaBenchRefusal | null;
}

/** Чем человек узнаёт прибор: артикул, заводской № и наш ГРН — каждое своим полем; пусто — не задано (не показывать). */
export interface VnaBenchIdent { article?: string; serial_number?: string | null; grn?: string }
/** Как переход стоит у порта — слова сервера: сторона, которой он на самом деле стоит, а не та, что назвал запрос; `side_to_port` — какой
 *  стороной к порту (null — никто не сказал); `turnable` — встаёт любым концом, и сторону знает только человек. Старый сервер их не присылает. */
export interface VnaAdapterSide { reversed?: boolean | null; side_to_port?: 1 | 2 | null; turnable?: boolean }
export interface VnaBenchFixtureChoice extends VnaBenchIdent, VnaAdapterSide { instrument_id: string; number: string; name: string; text: string; reversed: boolean | null; measured: boolean }
export interface VnaBenchFixtureSuggestion {
  left: VnaBenchFixture[]; right: VnaBenchFixture[];
  choices: { left: VnaBenchFixtureChoice[]; right: VnaBenchFixtureChoice[] };
}

/** Сторона СИ (или половины пары) против того, чем кончается порт. `fits`: false — не собрать, `reason` говорит почему и чем закрыть;
 *  null — у карточки не указан разъём: это предупреждение, а не отказ. `adapters` — что закроет место, снятые первыми. */
export interface VnaItemPort { port: number; item_face: string | null; port_face: string | null; on_port: string; fits: boolean | null; reason: string; adapters: VnaBenchFixtureChoice[] }
export interface VnaItemStand { can_build: boolean | null; reason: string; ports: VnaItemPort[] }
/** Парный переход реестра; частота, ресурс и контроль — как у звена стенда, старый сервер их не присылает. */
export interface VnaPairChoice extends VnaBenchAdapterChoice { f_max_ghz?: number | null; resource_used?: number | null; resource_limit?: number | null; control_due?: string | null }
export interface VnaBenchAdapterChoice extends VnaBenchIdent, VnaAdapterSide { instrument_id: string; number: string; name: string; text: string }
export interface VnaBenchAdapter extends VnaBenchIdent, VnaAdapterSide { end: string; instrument_id: string; number: string; name: string; text: string; characterized: boolean;
  /** Ручная цепочка: поправка на переход вносится (false — его отражение входит в результат). */
  corrected?: boolean }

/** Переход, который можно поставить в это место ручной цепочки («Сменить…», «Добавить переход»). */
export interface VnaChainOption extends VnaBenchIdent {
  instrument_id: string; number: string; name: string; text: string; serial_number: string | null;
  /** Есть файл замера / файл годен для поправки; `fits` — стыкуется и со следующим звеном. */
  characterized: boolean; usable: boolean; fits?: boolean;
}
/** Ручная цепочка своей сборки (владелец 17.12.2026): переходы порта от порта к изделию. */
export interface VnaChainPort {
  port: 1 | 2; side: "left" | "right"; end: string; manual: boolean;
  /** Плоскость калибровки: постоянный переход порта или кабель стенда. */
  plane: string; item: string;
  /** Автоподбор остановился раньше: на порту не «напрямую», а «не подобрано». */
  unresolved?: boolean;
  /** `exclude` — цепочка порта без этого перехода, уже стыкующаяся (сервер убирает и то, что без него не встанет). */
  adapters: (VnaChainOption & VnaAdapterSide & { corrected: boolean; reversed: boolean | null; options: VnaChainOption[]; exclude?: string[] })[];
  add_options: VnaChainOption[];
}
export interface VnaChain { manual: boolean; warnings: string[]; ports: VnaChainPort[] }

export interface VnaBenchConnection {
  no: number;
  status: VnaBenchStatus;
  max_vswr: number | null;
  max_mhz: number | null;
  measured_at: string | null;
}

export interface VnaBenchVerdict {
  /** Своя сборка: затухание выше нормы — «затухание 21,3 дБ выше нормы 19,8 дБ»; паспорта нет (итог — худшее из двух). */
  loss_fail?: string | null;
  code: VnaBenchVerdictCode;
  worst_vswr: number | null;
  worst_mhz: number | null;
  norm_vswr: number | null;
  uncertainty: number | null;
  /** Причина решения: «не оценивается», решение контролёра, пояснение старого «на границе». */
  reason: string | null;
  /** Окончательный (сразу; у старых серий «на границе» — после всех подключений) — можно записывать. */
  final: boolean;
  /** Решает контролёр — «Принять» или «Брак»: норма не определена или старая КБ «на границе» и после перемера. */
  decision_needed?: boolean;
  /** КБ через переход без подтверждённых данных (СТО ФРАК-002): «Годно» совещательное — паспорт и приёмка только после
   *  подтверждения контролёра ОТК с причиной. */
  confirmation_needed?: boolean;
  /** Почему нужно подтверждение («замер через переход СИ.054 без подтверждённых данных производителя — …»). */
  confirmation_text?: string | null;
  /** Кто подтвердил и с какой причиной; null — не подтверждено или не требовалось. */
  confirmed_by?: { name: string; reason: string } | null;
  /** Сверка поправки S2VNA на переходы стенда с расчётом ERP (владелец 02.12.2026); null — переходы не снимались. */
  instrument_check?: VnaInstrumentCheck | null;
  /** Парный переход: по записи на половину пары; нет — обычный замер. */
  halves?: VnaBenchPairHalf[] | null;
  /** Серия чужого разъёма пары («BNC»). */
  pair_series?: string | null;
}

/** «Сверка с поправкой ВАЦ: … — сходится» (ok) или предупреждение с портом/трассой (warn); error — сверка не выполнена. */
export interface VnaInstrumentCheck {
  status: "ok" | "warn" | "error";
  line: string;
}

/** Расширенная неопределённость деления пары (verdict.halves[].split_u). */
export interface VnaBenchSplitU { gamma_res: number; loss_res_db: number; vswr_extra: number; loss_extra_db: number; vswr: number | null; loss_db: number | null }

/** Половина пары: свой номер, вердикт и худший КСВН (verdict.halves). */
export interface VnaBenchPairHalf {
  instrument_id: string;
  number: string;
  verdict: VnaBenchVerdictCode;
  worst_vswr: number | null;
  worst_mhz: number | null;
  vswr_line?: string | null;
  loss_line?: string | null;
  range_line?: string | null;
  fit_ghz?: number | null;
  file_name?: string | null;
  split_u?: VnaBenchSplitU | null;
}

export interface VnaBenchItem {
  id: string;
  version: number;
  /** «Измерить заново» (12.4.1, 0258): причина контролёра, с которой объект измерен повторно. */
  remeasure_reason?: string | null;
  target: VnaBenchTarget;
  /** Артикул, зав. № и ГРН СИ-изделия (отдельным полем: `target` клиент присылает обратно). */
  target_card?: VnaBenchIdent | null;
  plan: VnaBenchPlan;
  /** 1 — решает один замер; 2–3 — только старые серии «на границе» (до 04.12.2026). */
  connections_total: number;
  connections: VnaBenchConnection[];
  /** График худшего подключения: КСВН max(S11, S22) по частоте. */
  trace: VswrTracePoint[];
  verdict: VnaBenchVerdict | null;
  refusal: VnaBenchRefusal | null;
  recorded_at: string | null;
  /** Куда записано: «карточка СИ.035» / «FRX.831К.КБ1.3» (без заводского номера — «ПЗ-0001, изделие № 3»). */
  recorded_to: string | null;
  /** После записи СИ — его карточка для «Печать этикетки». */
  label_instrument_id?: string | null;
  /** Парный переход: этикетки обеих карточек; когда есть — печатаем по каждой. */
  label_instrument_ids?: string[] | null;
  /** Замер СИ записывается и этикетка печатается сами (владелец 04.12.2026): queued — напечатана; waiting — в очереди
   *  принтера (22.12.2026); offline — агента печати нет; failed — не напечатана; record_failed — замер не записан в карточку. null — не печаталась. */
  label_status?: "queued" | "waiting" | "offline" | "failed" | "record_failed" | null;
  /** Текст сервера к label_status: «Этикетка напечатана», «Этикетка в очереди принтера», «Принтер склада не на связи — этикетка не напечатана». */
  label_message?: string | null;
  /** Своя сборка: паспорт выдан — заводской № больше не меняется; `printed` — последнее задание на принтер ОТК. */
  passport_issued?: { at: string; by: string; printed?: { at: string; by: string; job_id: string; printer: string } | null } | null;
  /** Своя сборка: тот же заводской № у других замеров — предупреждение (не отказ). */
  same_number?: VnaSameNumber[];
}

/** Задание печати паспорта на принтер ОТК (очередь документов). */
export interface AdhocPrintJob { id: string; title: string; printer: string; status: "pending" | "taken" | "spooled" | "failed" | "unknown" | "cancelled"; error: string }

/** Другой замер с тем же заводским №: своя сборка (когда, кто) или изделие КБ (задание, позиция). */
export interface VnaSameNumber {
  kind: "adhoc" | "assembly"; measured_at: string | null; name: string; operator?: string;
  task_number?: string; position?: number;
}

export interface VnaBenchCheckPhase extends Partial<VnaWeeklyValues> {
  /** flex: load_p1/load_p2/thru_memory/thru_flex; weekly: si009, новая кривая — 3 подключения; monthly: open_p1…load_p2 и thru, по 3. */
  key: string;
  label: string;
  status: VnaBenchStatus;
  connection_no: number | null;
  connections_total: number | null;
  result_text: string | null;
  /** Ежемесячная: мера, как на её этикетке («ХХ розетка»), обозначение изготовителя, момент ключа; `again` — повтор меры. Прежний
   *  сервер этих полей не присылает. */
  piece?: string;
  mark?: string;
  torque?: string;
  again?: boolean;
  /** Доля допуска этого подключения (1 — предел) и худшее из снятых у этой меры; null — ещё не снято или снято до 23.12.2026. */
  share?: number | null;
  worst?: { share: number; text: string } | null;
  /** Еженедельная: больше предела, а с переставленными концами — в пределах: переход, похоже, поставили другой стороной. */
  reversed?: boolean;
}

/** Наибольшее отличие КСВН и S21 по полосе и предел в той же точке; null — сравнивать не с чем. */
export interface VnaWeeklyValues { vswr_dev: number | null; vswr_limit: number | null; s21_dev_db: number | null; s21_limit_db: number | null }

/** Мера ежемесячной проверки и места, где она вне допуска: «СН розетка, 6650F27-LF, порты 1 и 2». */
export interface VnaBenchRepeat { measure: string; places: string[]; label: string }
export type VnaBenchRepeated = VnaBenchRepeat & { reason: string; by: string; at: string };

/** Что снять с кабелей — словами для строки — и нажатие «Измерить» в проверке, для которого это подключили: слово оператора — о нём и ни о чём
 *  после него. */
export interface VnaOnCables { text: string; press: string }

export interface VnaBenchCheck {
  id: string;
  version: number;
  /** `reference` — съёмка новой эталонной кривой: не проверка, и под своим именем — окно, которое её не знает, не примет её за
   *  пройденную еженедельную. */
  kind: VnaBenchCheckKind | "reference";
  status: VnaBenchStatus;
  phases: VnaBenchCheckPhase[];
  result_text: string | null;
  refusal: VnaBenchRefusal | null;
  /** Проверка начата, и её продолжают: в ней нажимали «Измерить», к ней ведёт главная клавиша. Не больше одной в сеансе; решает сервер, окна
   *  сами этого не считают. Прежний сервер поля не присылает. */
  holds?: string | null;
  /** «Снимите ВО.004 с кабелей»: мера этой проверки или контрольный переход, может быть, ещё на кабелях — и когда проверка закончена, начата
   *  заново или брошена. Пока оператор не скажет, что снял (`pieceRemoved`), сервер не измерит и не запишет ни одного изделия. Не больше
   *  одной в сеансе. */
  on_cables?: VnaOnCables | null;
  started_at: string;
  finished_at: string | null;
  /** Какую меру сейчас можно измерить ещё раз (СТО изм. 3, 14.8.2) и какую уже повторяют: кто решил и почему. */
  can_repeat?: VnaBenchRepeat | null;
  repeated?: VnaBenchRepeated | null;
  /** Строка этой проверки уже в журнале — она не пройдена и открыта повтором: повтор не закончат — такой и останется. */
  journaled?: boolean;
  /** Повторы, которые сняла новая калибровка: `made` — сколько подключений в них сделали, в счёт они не идут. */
  dropped?: (VnaBenchRepeated & { made: number })[];
  /** Оговорка о пределах: «Пределы предварительные — до сверки на стенде»; нет её или прежний сервер — нет и поля. */
  limits_note?: string;
  /** Еженедельная: `compare` — сравнение контрольного перехода с его кривой, `reference` — съёмка новой кривой; прежний сервер поля не
   *  присылает. `approved` — снятая кривая утверждена (false — ждёт; null — ждать нечего: не снята, сравнение или переход уже сменили),
   *  `shared` — переход служит и переходом стенда (проект изм. 3, 14.7.2). */
  mode?: "compare" | "reference";
  number?: string;
  approved?: boolean | null;
  shared?: boolean;
}

export interface VnaBenchSession {
  id: string;
  version: number;
  status: "open" | "closed" | "aborted";
  /** Состояние сеанса на сервере (ready, awaiting_standard, …) — только для отладки, на экран не выводится. */
  state?: string;
  /** Сеанс открыл этот пользователь: управлять им может только он. */
  owned?: boolean;
  /** Остановить или восстановить сеанс может открывший его или администратор (чужой сеанс — с записью в журнал). */
  can_recover?: boolean;
  /** Администратор: закрыть сеанс без восстановления настроек S2VNA, когда восстановление не проходит. */
  can_release_unrestored?: boolean;
  /** Администратор: «Закрыть без ВАЦ» — остановленный сеанс ждёт выключенный ВАЦ ≥ 10 мин, агент ≥ 2.15.0. */
  can_close_without_vna?: boolean;
  /** Почему «Закрыть без ВАЦ» сейчас нельзя (только администратору; иначе null). */
  close_without_vna_reason?: string | null;
  /** Остановка или закрытие ждёт ВАЦ, которого нет на связи: «Прерывание ждёт ВАЦ 26030095: прибор не подключён». */
  vna_wait?: string | null;
  /** Потерян ответ безвредного шага (экран, развёртка, чтение прибора): «Повторить» сохраняет калибровку. */
  can_retry?: boolean;
  /** Неудачная команда, на которой стоит сеанс (22.12.2026): что случилось и что сделать словами оператора; `detail` — исходный
   *  текст агента; `go_on` — любое другое действие оставит шаг позади (не при открытии и закрытии сеанса). null — команда не
   *  падала; поля нет — старый сервер: он не знает и `drop_calibration`. */
  failure?: VnaBenchFailureView | null;
  /** ВАЦ не принял экран изделия — замер снят на простом экране. */
  screen_note?: string | null;
  error?: string | null;
  started_at: string;
  operator: string | null;
  steps: VnaBenchStep[];
  command: VnaBenchCommand | null;
  /** Сохранённый экран, который оператор вывел на S2VNA («Показать на ВАЦ»), пока его не сменил следующий замер. */
  view_screen_id?: string | null;
  items: VnaBenchItem[];
  checks: VnaBenchCheck[];
  /** Сеанс «Характеристика мер» набора SMA-MF06; в обычном сеансе — null. */
  characterization?: KitView | null;
  /** Сетка калибровки сеанса: «1–18 000 МГц, 2001 точка, −5 дБм». */
  profile?: VnaBenchProfile | null;
  /** Стенд по портам: кабель порта и постоянный переход на нём — для цепочки подключения на экране. */
  cables?: VnaBenchCable[];
}

export interface VnaBenchCablePart extends VnaBenchIdent { number: string; name: string; text: string }
export interface VnaBenchCable { port: number; cable: VnaBenchCablePart | null; adapter: VnaBenchCablePart | null }
/** Скелет стенда (`state.stand`): по порту его кабели и постоянные переходы, что стоят внутри калибровки. «card» — по карточке
 *  ВАЦ, пока сеанса нет; «session» — как в открытом сеансе. Старый ответ сервера ключа не присылает. */
export interface VnaBenchStandPort { port: number; cables?: VnaBenchCablePart[]; permanent?: VnaBenchCablePart[];
  /** Калибровать с постоянным переходом на кабеле или без него; старый сервер ключа не присылает. */
  port_adapter?: VnaPortAdapterChoice | null }
export interface VnaPortAdapterOption { ok: boolean; reason?: string | null }
/** Выбор по порту до открытия сеанса; `reason` — почему вариант недоступен. `now` — с чем открыт сеанс, без сеанса null.
 *  `number` null — у порта нет своей карточки перехода, выбирать нечего. */
export interface VnaPortAdapterChoice extends VnaBenchIdent { instrument_id: string | null; number: string | null;
  /** Карточка перехода; ключей нет — сервер прислал только номер. */
  name?: string; text?: string; with: VnaPortAdapterOption; without: VnaPortAdapterOption; now?: "with" | "without" | null }
export interface VnaPortCard extends VnaBenchIdent { instrument_id: string; number: string; name: string; text: string }
/** Кто на каком порту стоит — до сеанса: порт 1, порт 2. `version` 0 — никто не указывал, порядок по номерам. `problem` — сеанс не откроется,
 *  пока не укажут заново; на месте карточки, которой у ВАЦ больше нет, — null. `adapters` null — двух постоянных переходов в работе нет.
 *  `eligible` — все карточки, которые можно указать; `choose` — это не те же, что стоят: спрашивают, что на каком порту. */
export interface VnaPortCables { version: number; stated_at: string | null; stated_by: string | null; problem: string | null; cables: (VnaPortCard | null)[]; adapters: (VnaPortCard | null)[] | null;
  choose?: boolean; eligible?: { cables: VnaPortCard[]; adapters: VnaPortCard[] } }
export interface VnaPortCablesInput { version: number; cables: [string, string]; adapters: [string, string] | null }
export interface VnaBenchStand { source: "card" | "session"; ports: VnaBenchStandPort[];
  /** Старый сервер ключа не присылает; в сеансе его нет: кабели меняют между сеансами. */
  port_cables?: VnaPortCables;
  /** Что стоит на портах (VNA-T4b) — только в открытом сеансе; старый сервер ключа не присылает. */
  links?: VnaStandPortLinks[];
  /** Почему сеанс не откроется, если ни на одном порту переход не снять (один переход на два порта); только до сеанса. */
  port_adapter_problem?: string | null;
  /** Состояние стенда не читается или файлы снятия не прочитаны — причина словами сервера. */
  problem?: string | null;
  mode?: "two_port" | "one_port"; version?: number | null; carried_over?: boolean; stored?: boolean }

/** Откуда звено: предложила программа и оператор подтвердил, скан или номер, выбор из списка, прошлый сеанс. */
export type VnaStandLinkSource = "proposed-confirmed" | "scan" | "picked" | "carried-over";
/** Годность звена словами сервера (`vna_stand.link_status`): частота, ресурс, контроль, файл снятия. */
export interface VnaStandLinkStatus {
  /** Настоящие серии сторон 1 и 2: «3,5 мм розетка». */
  faces?: string[];
  frequency_ok: boolean; frequency_text: string; resource_left: number | null; resource_text: string;
  control_overdue: boolean; control_text: string; has_file: boolean; file_problem: string; file_text: string;
}
/** Звено, которое стоит на порту (от плоскости калибровки к изделию). */
export interface VnaStandLink extends VnaBenchIdent, VnaAdapterSide {
  instrument_id: string; number: string; name: string; text: string;
  /** Порт 1: сторона 2 перехода обращена к порту; порт 2: сторона 1 обращена к порту; null — сторону никто не называл. */
  reversed: boolean | null;
  source: VnaStandLinkSource; set_at: string | null; confirmed: boolean;
  /** «Из прошлого раза»: ждёт подтверждения, в подборе пока не участвует. */
  carried_over: boolean;
  status: VnaStandLinkStatus | null; f_max_ghz: number | null; resource_used: number | null; resource_limit: number | null; control_due: string | null;
  /** Отказ реестра: «СИ.041: снят с использования». */
  problem: string | null;
}
/** Порт стенда: звенья и строка сервера, почему стенд не ведёт замер (`null` — ведёт или на порту пусто). */
export interface VnaStandPortLinks { port: number; links: VnaStandLink[]; unused?: string | null }
export interface VnaStandLinkInput { instrument_id: string; reversed?: boolean; source: VnaStandLinkSource }

/* «Характеристика мер» SMA-MF06 (СИ.004) на Planar: два прохода с калибровкой АКМ — «до 3 ГГц» и «3–6 ГГц» на сетке
   1 МГц; меры «вилка» — через оснастку розетка–розетка, снятую на той же калибровке. Сервер хранит снятое в сеансе,
   «Сохранить» делает неизменяемую ревизию меры, «Активировать набор» публикует все восемь сразу. */
export type KitBand = "low" | "high";
export type KitKind = "OPEN" | "SHORT" | "LOAD" | "THRU";
export type KitGender = "male" | "female";
/** нет данных / снято / проверено / действует. */
export type KitPieceState = "none" | "captured" | "validated" | "active";
export interface KitCapture { command_id: string; captured_at: string; summary: string; current: boolean; fixtures: string[] }
export interface KitRevision {
  id: string; revision: number; sha256: string; valid: boolean; reason: string | null;
  max_residual: number | null; limit: number | null; f_min_hz: number; f_max_hz: number; points: number;
  /** Скачок между проходами на стыке 3000 МГц и его допуск (только у мер, снятых в обоих проходах). */
  join_step?: number | null; join_limit?: number | null;
  created_at: string; created_by: string; download: string;
}
export interface KitPiece {
  id: string; label: string; kind: KitKind; gender: KitGender; gender2: KitGender | null;
  /** «ХХ (розетка)», «Проход М–М». */
  name: string; f_min_hz: number; f_max_hz: number; version: number;
  /** Проходы, в которых мера снимается: ХХ/КЗ «розетка» — только «до 3 ГГц». */
  bands: KitBand[]; fixtures_needed: 0 | 1 | 2; in_band: boolean; state: KitPieceState; active: boolean;
  captures: Partial<Record<KitBand, KitCapture>>;
  /** [МГц, |Γ| (для прохода — |S21|, дБ), фаза °] — до 121 точки последнего снятия. */
  preview: { band: KitBand; points: [number, number, number][] } | null;
  plane: string; can_save: boolean; latest_revision: KitRevision | null;
}
export interface KitFixtureView {
  instrument_id: string; number: string;
  bands: Partial<Record<KitBand, { captured_at: string; summary: string; current: boolean }>>;
}
export interface KitActivation { expected_kit_version: number; revisions: Record<string, string>; expected_standard_versions: Record<string, number> }
export interface KitView {
  kit: { id: string; number: string; name: string; version: number | null; generation: number; hash: string | null; manifest: string | null };
  band: KitBand;
  bands: { key: KitBand; label: string; start_mhz: number; stop_mhz: number; points: number; step_mhz: number }[];
  torque: string;
  pieces: KitPiece[];
  /** Незарегистрированные меры комплекта поставщика: их вносят по маркировке. */
  missing: { kind: KitKind; gender: KitGender; name: string; f_max_hz: number }[];
  fixtures: KitFixtureView[];
  fixture_choices: { instrument_id: string; number: string; name: string }[];
  can_activate: boolean;
  activation: KitActivation | null;
}
/** Неудачная команда. Потерянное названо, чтобы «Повторить» не сняло одно под именем другого (22.12.2026): `name` — слова для
 *  кнопки, `target` / `capture` / `check_id` — оно же в том виде, в каком его выбирает экран; `through` — его переходы словами,
 *  `chain_token` — они же, как у плана. `name: null` — у шага нет объекта (калибровка, вид); полей нет вовсе — старый ответ. */
export interface VnaBenchFailureView {
  text: string; detail: string | null; go_on?: boolean;
  name?: string | null; target?: VnaBenchTarget | null; through?: string | null; chain_token?: string | null;
  capture?: KitCaptureInput | null; check_id?: string | null;
  /** Потеряно подключение новой эталонной кривой: «Повторить» его называет, иначе сервер откажет. */
  mode?: "reference" | null;
}
export interface VnaRetrySaid { target?: VnaBenchTarget | null; chain_token?: string | null; capture?: KitCaptureInput | null; check_id?: string | null; mode?: "reference" }

export interface KitCaptureInput { standard_id?: string; fixture_id?: string; fixtures?: { instrument_id: string; reversed?: boolean | null }[] }

/** Прошлый сеанс закрыт без ВАЦ: новый сеанс на приборе не откроется, пока агент не вернёт настройки (или администратор не снимет блокировку). */
export interface VnaRestoreFence {
  session_id: string;
  version: number;
  closed_at: string | null;
  closed_by: string | null;
  /** ПК, агент которого вернёт настройки, когда ВАЦ снова подключат. */
  pc: string;
  note: string;
  /** Администратор: копия настроек утеряна — снять блокировку. */
  can_waive_restore: boolean;
}

export interface VnaBenchState {
  device: VnaBenchDevice;
  calibration: VnaBenchCalibration;
  due: VnaBenchDue[];
  session: VnaBenchSession | null;
  restore_fence?: VnaRestoreFence | null;
  stand?: VnaBenchStand | null;
}

/** Тело «Открыть сеанс»: без `assembly` — сетка «ОТК — переход» (СИ и проверки); с ним — полоса ЭТК задания. */
export interface VnaBenchSessionInput {
  assembly?: { task_id: string; operation_id?: string | null };
  /** «Характеристика мер»: набор SMA-MF06, сетка 1 МГц «до 3 ГГц», затем «3–6 ГГц». */
  characterization?: { kit_id: string };
  /** Полная сетка 1 МГц – 18 ГГц с шагом не крупнее этого (прил. А.2 выбранной КБ), МГц. */
  step_mhz?: number;
  /** Порты, на которых калибровка пойдёт без постоянного перехода; пусто — поля нет. */
  without_port_adapter?: (1 | 2)[];
  /** Версия расстановки кабелей, которую показывал экран (`seenCables`): её успели изменить — сеанс не откроется. */
  cables_version?: number;
}
/** Расстановка, которую видел оператор, — с открытием сеанса; старый сервер её не присылает, поля нет. */
export const seenCables = (state: VnaBenchState | null): { cables_version?: number } => { const seen = state?.stand?.port_cables; return seen ? { cables_version: seen.version } : {}; };

export interface VnaBenchProfile {
  kind: string; start_mhz: number; stop_mhz: number; points: number; power_dbm: number; ifbw_hz: number;
}

export interface VnaBenchCheckInput {
  kind: VnaBenchCheckKind;
  /** Еженедельная: `reference` — снять новую эталонную кривую вместо сравнения с действующей. */
  mode?: "reference";
  instrument_id?: string;
  label?: string;
  /** Выбор меры, когда в наборе их несколько одного типа: {"THRU": "MA6666B"}. */
  selection?: Record<string, string>;
}

/* «Экраны» (S5b): экраны ВАЦ хранятся в ERP и правятся ОТК. Линия допуска — источник, а не числа: норма СИ,
   норма ЭТК, своё число или без линии; сами отрезки сервер рисует для объекта замера. */
export type VnaScreenPurpose = "adapter" | "assembly" | "one_port" | "load" | "flex" | "engineer";
export type VnaScreenParam = "S11" | "S21" | "S12" | "S22";
export type VnaScreenFormat = "SWR" | "MLOG" | "PHAS" | "GDEL" | "SMIT";
export type VnaScreenLimit = "norm" | "etk" | "fixed" | "none";
export interface VnaScreenScale { pdiv: number; rlev: number | null; rpos: number | null }
export interface VnaScreenTrace {
  param: VnaScreenParam;
  format: VnaScreenFormat;
  /** "auto" — автомасштаб после каждой развёртки; "norm" — КСВН 1,00…max(норма×1,15; 1,20); иначе своя шкала. */
  scale: VnaScreenScale | "auto" | "norm";
  limit: VnaScreenLimit;
  fixed: { kind: "upper" | "lower"; value: number } | null;
  hidden: boolean;
  memory: boolean;
}
export interface VnaScreenFields {
  name: string;
  purpose: VnaScreenPurpose;
  /** Код расположения окон S2VNA (DISPlay:WINDow:SPLit), 1…16. */
  split: number;
  traces: VnaScreenTrace[];
  markers_hz: number[];
  note: string;
  /** Основной экран назначения: его рабочее место ставит само. */
  is_default: boolean;
}
export interface VnaScreen extends VnaScreenFields {
  id: string;
  active: boolean;
  version: number;
  updated_by: string | null;
  updated_at: string;
}

const SCREENS = "/api/production/vna-bench/screens";

export const vnaScreensApi = {
  list: () => api<{ screens: VnaScreen[] }>(SCREENS),
  create: (fields: VnaScreenFields) => api<VnaScreen>(SCREENS, { method: "POST", body: JSON.stringify(fields) }),
  /** «Сохранить»: новая версия; устаревшая `version` — отказ 409 (экран уже сохранили в другом месте). */
  save: (id: string, version: number, fields: VnaScreenFields) =>
    api<VnaScreen>(`${SCREENS}/${encodeURIComponent(id)}`, { method: "PUT", body: JSON.stringify({ ...fields, version }) }),
  setActive: (id: string, version: number, active: boolean) =>
    api<VnaScreen>(`${SCREENS}/${encodeURIComponent(id)}/${active ? "activate" : "deactivate"}`,
      { method: "POST", body: JSON.stringify({ version }) }),
};

const BASE = "/api/production/vna-bench";
const post = <T>(path: string, body: unknown = {}) => api<T>(`${BASE}${path}`, { method: "POST", body: JSON.stringify(body) });
const id = encodeURIComponent;

// Protocol 3 has partial diagnostic traces, not Planar's ACM/acceptance DTO.
export interface ArinstProfile { start_hz: number; stop_hz: number; points: number; if_bandwidth_hz: number }
export interface ArinstOptions { scan_range_hz: [number, number]; bandwidths_hz: number[]; max_slice_points: number; raw: string }
export interface ArinstStep {
  op: string; human: boolean; label: string;
  args: { standard?: "OPEN" | "SHORT" | "LOAD" | "THRU"; orientation?: "forward" | "reverse" };
}
export interface ArinstSession {
  id: string; version: number; state: string; step: number; status: string; owned: boolean;
  operator: string | null; error: string | null; steps: ArinstStep[];
  command: { id: string; op: string; status: string } | null;
  artifacts: { id: string; command_id: string; file_name: string; sha256: string }[];
}
export interface ArinstTrace {
  command_id: string; artifact_id: string; sha256: string; profile: ArinstProfile; acceptance_eligible: false;
  acquisition: {
    schema: "arinst.partial.v1"; points: number; orientation: "forward" | "reverse";
    measured_channels: ("S11" | "S21")[]; data: Partial<Record<"S11" | "S21", [number, number][]>>;
    grid_confirmed: boolean; frequencies_hz: number[] | null; correction_origin: string;
  };
}
export interface ArinstKitSet {
  gender: KitGender; sol_mhz: [number, number]; thru_mhz: [number, number] | null;
  pieces: { kind: KitKind; label: string; revision: number }[];
}
export interface ArinstKit { id: string; number: string; name: string; generation: number; hash: string | null; active: boolean; sets: ArinstKitSet[] }
export interface ArinstBenchState {
  source: "arinst";
  device: {
    instrument_id: string; inventory_number: string; serial: string; printed_serial: string | null;
    hardware_uid: string | null; firmware: string | null; machine_id: string | null;
    connection_ready: boolean; control_ready: boolean; reason: string | null; supported_ops: string[];
    license: { state: "not_required" | "UNKNOWN"; message: string };
    options?: ArinstOptions | null;
  };
  profile: ArinstProfile | null;
  calibration: { valid: boolean; status: string; reason?: string | null };
  acceptance: { eligible: boolean; code: string; message: string };
  /** Наборы SMA-MF06: действующее поколение характеристики и полосы мер по полу. */
  kits?: ArinstKit[];
  /** Калибровка идёт по поколению набора — какие меры (ревизии) взяты. */
  calibration_kit?: {
    kit_id: string; generation: number; hash: string; standard_gender: KitGender;
    pieces: { kind: KitKind; label: string; revision: number; sha256: string; f_min_hz: number; f_max_hz: number }[];
  } | null;
  session: ArinstSession | null;
  latest_trace: ArinstTrace | null;
}

const arinstPost = (path: string, body: unknown) => api<ArinstBenchState>(`${BASE}${path}`,
  { method: "POST", body: JSON.stringify(body), timeoutMs: 20_000 });

export const arinstBenchApi = {
  state: (instrumentId: string, signal?: AbortSignal) =>
    api<ArinstBenchState>(`${BASE}/state?instrument_id=${id(instrumentId)}`, { signal, timeoutMs: 15_000 }),
  start: (instrumentId: string) => arinstPost("/sessions", { instrument_id: instrumentId }),
  connect: (sessionId: string, version: number) =>
    arinstPost(`/sessions/${id(sessionId)}/arinst/connect`, { version }),
  profile: (sessionId: string, version: number, profile: ArinstProfile) =>
    arinstPost(`/sessions/${id(sessionId)}/arinst/profile`, { version, profile }),
  calibration: (sessionId: string, version: number, kitId: string, referencePlane: string, transmission: boolean,
    standardGender?: KitGender) =>
    arinstPost(`/sessions/${id(sessionId)}/arinst/calibration`,
      { version, kit_id: kitId, reference_plane: referencePlane, transmission, orientation: "forward",
        ...(standardGender ? { standard_gender: standardGender } : {}) }),
  capture: (sessionId: string, version: number, orientation: "forward" | "reverse") =>
    arinstPost(`/sessions/${id(sessionId)}/arinst/capture`, { version, orientation }),
  confirm: (sessionId: string, version: number) =>
    arinstPost(`/sessions/${id(sessionId)}/arinst/confirm`, { version }),
  close: (sessionId: string, version: number) => arinstPost(`/sessions/${id(sessionId)}/close`, { version }),
  abort: (sessionId: string, version: number) => arinstPost(`/sessions/${id(sessionId)}/abort`, { version }),
  artifactUrl: (sessionId: string, artifactId: string) =>
    `/api/production/vna-sessions/${id(sessionId)}/artifacts/${id(artifactId)}`,
};

/** Строка «Журнала замеров» ВАЦ: один замер КСВН изделия (производственная карточка и заводской номер — как на этикетке). */
export interface VnaHistoryRow {
  id: string; measured_at: string; factory_number: string | null; serial_number: string; product: string; item: string;
  project: string; task_number: string; position: number; attempt: number;
  /** «held» — «Годно» через переход без подтверждённых данных ждёт подтверждения контролёра; «not_assessed» — своя
   *  сборка без нормы ждёт решения контролёра. */
  verdict: "pass" | "fail" | "border" | "held" | "not_assessed";
  /** Своя сборка (без задания): номер — её заводской № (может не быть), задания и проекта нет. */
  kind?: "adhoc"; run_id?: string;
  /** Своя сборка: «без поправки на переход ВО.047» — его отражение вошло в результат. */
  adapter_note?: string | null;
  max_vswr: number; max_vswr_mhz: number; norm_vswr_max: number | null; operator: string;
  /** Причина повторного измерения (12.4.1, 0258); null — первая попытка. */
  remeasure_reason?: string | null;
}

/** Разъём БД.КОАКС для «Собрать сборку из базы»: КСВ и «Частота до» — как их читает генератор ЭТК. */
export interface AdhocConnector {
  article: string; name: string; series: string; wires: string[];
  vswr_text: string; vswr: number | null; max_ghz: number | null;
  /** Из «Тип/Серия» (02.12.2026): вилка/розетка, прямой/угловой, на кабель/на панель; изготовитель; типы кабеля, под которые
   *  сделан разъём; `generic` — «общий стандарт» серии (изготовитель неизвестен). */
  gender?: string; angle?: string; mount?: string; maker?: string; cable_types?: string[]; generic?: boolean;
}
/** Тип кабеля: карточка типа — его «общий стандарт» (`generic`, может не быть), ниже — карточки изготовителей. */
export interface AdhocCableType { type: string; generic: string | null; cards: { name: string; maker: string; article: string }[] }
export interface AdhocChoices { connectors: AdhocConnector[]; cables: string[]; maker_cables?: string[]; cable_types?: AdhocCableType[] }
export interface AdhocAssembly { connector_a: string; connector_b: string; cable: string; length_mm: number }
/** Норма по комплектующим (контракт ЭТК `coaxVswrNorm`): «undefined» — с причиной, без подстановки. */
export interface AdhocNorm {
  status: "ok" | "undefined"; reason: string; vswrMax: number | null; bandMhz: [number, number | null];
  s21Db: number | null; lengthM: number | null; cable: { name: string; lossDbM: number | null };
  ends: { side: "A" | "B"; article: string; vswrText: string; vswr: number | null; maxGhz: number | null }[];
}

/** Единственный путь к развёртке изделия («Измерить», «Перемерить», повторное подключение, «Повторить» потерянную развёртку): с ней
 *  уходит отпечаток цепочки последнего плана этого изделия, который видел оператор, — иначе сервер снял бы поправку не того
 *  перехода, что стоит на порту. У отказанного плана и у старого сервера отпечатка нет — поле не уходит (пустую строку сервер не принимает). */
const capture = (path: string, body: Record<string, unknown>, seen: VnaBenchPlan | null) =>
  post<VnaBenchState>(path, { ...body, ...(seen?.chain_token ? { chain_token: seen.chain_token } : {}) });

export const vnaBenchApi = {
  /** Журнал замеров прибора, новые сверху; дни — `ГГГГ-ММ-ДД` по календарю цеха. */
  history: (range: { from?: string; to?: string } = {}) => {
    const query = new URLSearchParams();
    if (range.from) query.set("date_from", range.from);
    if (range.to) query.set("date_to", range.to);
    return api<{ rows: VnaHistoryRow[]; truncated: boolean }>(`${BASE}/history${query.size ? `?${query}` : ""}`);
  },
  /** Состояние рабочего места: прибор, калибровка, сроки проверок, открытый сеанс. */
  state: () => api<VnaBenchState>(`${BASE}/state`),
  /** Открыть сеанс рабочего места (purpose='bench'). */
  startSession: (input: VnaBenchSessionInput = {}) => post<VnaBenchState>("/sessions", input),
  /** «Калибровать АКМ» после подключения АКМ (и повтор); доверительного теста и нагрузки после неё больше нет. */
  runStep: (sessionId: string, version: number, step: "calibration") =>
    post<VnaBenchState>(`/sessions/${id(sessionId)}/steps/${step}`, { version }),
  /** Найти объект по скану или номеру: СИ («СИ.035»), задание и позиция («ПЗ-0001/3»), серийный номер изделия. */
  resolve: (query: string) => post<{ candidates: VnaBenchTarget[] }>("/resolve", { query }),
  targets: () => api<{ targets: VnaBenchInstrumentTarget[] }>(`${BASE}/targets`),
  /** План замера объекта в этом сеансе: экран, полоса, точки, ПЧ, мощность, графики, шкалы, норма. */
  plan: (sessionId: string, target: VnaBenchTarget) => post<VnaBenchPlan>(`/sessions/${id(sessionId)}/plan`, { target }),
  /** «Поменять кабели местами»: что стоит на портах. Прибору ничего не отправляется; при открытом сеансе сервер откажет. */
  portCables: (input: VnaPortCablesInput) => post<VnaBenchState>("/port-cables", input),
  /** План до сеанса: тот же ответ, что дал бы сеанс, открытый с этими полями. Ничего не пишет и прибор не спрашивает. */
  planBefore: (opens: VnaBenchSessionInput, target: VnaBenchTarget) => post<VnaPlanBefore>("/plan", { ...opens, target }),
  /** Начать замер объекта (подключение 1). */
  /** `reason` — причина «Измерить заново» (СТО ФРАК-002 п. 12.4.1): обязательна, если объект уже измерен. */
  measure: (sessionId: string, version: number, target: VnaBenchTarget, seen: VnaBenchPlan | null, reason = "") =>
    capture(`/sessions/${id(sessionId)}/items`, { version, target, reason }, seen),
  /** Следующее подключение старой серии «на границе» (поворот на 120°). */
  nextConnection: (sessionId: string, itemId: string, version: number, seen: VnaBenchPlan | null) =>
    capture(`/sessions/${id(sessionId)}/items/${id(itemId)}/connections`, { version }, seen),
  /** «Принять» / «Брак» контролёра: норма не определена или старая КБ «на границе» после перемера. */
  decide: (sessionId: string, itemId: string, version: number, decision: "accept" | "reject") =>
    post<VnaBenchState>(`/sessions/${id(sessionId)}/items/${id(itemId)}/decision`, { version, decision }),
  /** «Подтвердить годность»: «Годно» через переход без подтверждённых данных — подтверждение контролёра с причиной. */
  confirmPass: (sessionId: string, itemId: string, version: number, reason: string) =>
    post<VnaBenchState>(`/sessions/${id(sessionId)}/items/${id(itemId)}/confirm`, { version, reason }),
  /** «Паспорт качества» своей сборки — просмотр: лист «ПРОСМОТР», ничего не закрепляет. */
  adhocPassportPreview: (sessionId: string, itemId: string) =>
    api<CableAssemblyPassport>(`${BASE}/sessions/${id(sessionId)}/items/${id(itemId)}/passport`),
  /** «Выдать и напечатать»: первая выдача закрепляет заводской №, повторная печатает тот же паспорт. */
  adhocPassport: (sessionId: string, itemId: string) =>
    post<CableAssemblyPassport>(`/sessions/${id(sessionId)}/items/${id(itemId)}/passport`),
  /** PDF паспорта своей сборки в виде паспорта КБ; не выдан — лист «ПРОСМОТР». */
  adhocPassportPdfUrl: (sessionId: string, itemId: string) => `${BASE}/sessions/${id(sessionId)}/items/${id(itemId)}/passport.pdf`,
  /** «Выдать и напечатать» (`issue`) / «Напечатать» — на принтер паспортов ОТК; ключ — одно задание на нажатие. */
  printAdhocPassport: (sessionId: string, itemId: string, key: string, issue: boolean) =>
    post<{ job: AdhocPrintJob }>(`/sessions/${id(sessionId)}/items/${id(itemId)}/passport/print`, { idempotency_key: key, issue }),
  /** Последнее задание печати паспорта своей сборки: принтер и состояние. */
  adhocPrintState: (sessionId: string, itemId: string) =>
    api<{ job: AdhocPrintJob | null }>(`${BASE}/sessions/${id(sessionId)}/items/${id(itemId)}/passport/print`),
  /** «Заводской №» своей сборки после замера: указать, исправить или убрать (null) — до выдачи паспорта. */
  setFactoryNumber: (sessionId: string, itemId: string, version: number, factoryNumber: string | null) =>
    post<VnaBenchState>(`/sessions/${id(sessionId)}/items/${id(itemId)}/factory-number`, { version, factory_number: factoryNumber }),
  /** «Собрать сборку из базы»: разъёмы БД.КОАКС и коаксиальные кабели справочников. */
  adhocChoices: () => api<AdhocChoices>(`${BASE}/adhoc/choices`),
  /** Норма КСВН сборки по комплектующим — то же правило, что у генератора ЭТК (Γ1 + Γ2 через затухание кабеля). */
  adhocNorm: (input: AdhocAssembly) => post<AdhocNorm>("/adhoc/norm", input),
  /** Записать окончательный результат в карточку СИ / в замеры КСВН изделия. */
  record: (sessionId: string, itemId: string, version: number) =>
    post<VnaBenchState>(`/sessions/${id(sessionId)}/items/${id(itemId)}/record`, { version }),
  /** «Напечатать этикетку» / «Напечатать ещё раз»: этикетка записанного СИ снова в очередь; ответ — состояние сеанса. */
  printLabel: (sessionId: string, itemId: string, version: number) =>
    post<VnaBenchState>(`/sessions/${id(sessionId)}/items/${id(itemId)}/label`, { version }),
  /** Начать проверку: еженедельную контрольным переходом (или съёмку его новой кривой), ежемесячную мерами 6650F27. */
  startCheck: (sessionId: string, version: number, input: VnaBenchCheckInput) =>
    post<VnaBenchState>(`/sessions/${id(sessionId)}/checks`, { version, ...input }),
  /** Выполнить текущую фазу проверки (после того, как оператор подключил то, что сказано). Съёмку кривой сервер продолжает, только если окно
   *  само её назвало (`mode`): оно просит отключить и повернуть переход перед каждым подключением. */
  checkNext: (sessionId: string, checkId: string, version: number, mode?: "reference") =>
    post<VnaBenchState>(`/sessions/${id(sessionId)}/checks/${id(checkId)}/next`, { version, ...(mode && { mode }) }),
  /** Повтор одной меры ежемесячной проверки: по три подключения везде, где она вне допуска. Развёртки здесь нет — её снимет «Измерить». */
  repeatMeasure: (sessionId: string, checkId: string, version: number, measure: string, reason: string) =>
    post<VnaBenchState>(`/sessions/${id(sessionId)}/checks/${id(checkId)}/repeat`, { version, measure, reason }),
  /** «Снято — к изделиям»: мера проверки или контрольный переход сняты с кабелей. Слово оператора — в журнале ВАЦ. */
  pieceRemoved: (sessionId: string, version: number, press: string) =>
    post<VnaBenchState>(`/sessions/${id(sessionId)}/check-piece/removed`, { version, press }),
  /** Прервать текущую команду и вернуть прибор оператору. */
  /** Прервать сеанс. `dropCalibration` — оператор подтвердил, что действующая калибровка будет стёрта: без этого сервер откажет. */
  abort: (sessionId: string, version: number, dropCalibration = false) =>
    post<VnaBenchState>(`/sessions/${id(sessionId)}/abort`, dropCalibration ? { version, drop_calibration: true } : { version }),
  /** «Повторить»: перечитать прибор и, если калибровка цела, выполнить потерянный шаг ещё раз в том же сеансе. */
  /** `said` — что выбрано на экране: сервер повторит шаг, только если это и есть потерянное (22.12.2026); `seen` — показанный план:
   *  его отметка говорит серверу, те же ли переходы на стенде. */
  retry: (sessionId: string, version: number, said: VnaRetrySaid = {}, seen: VnaBenchPlan | null = null) => capture(`/sessions/${id(sessionId)}/retry`, { version, ...said }, seen),
  /** Администратор: освободить ВАЦ без загрузки резервной копии оператора (восстановление не проходит). */
  releaseUnrestored: (sessionId: string, version: number) =>
    post<VnaBenchState>(`/sessions/${id(sessionId)}/release-unrestored`, { version }),
  /** Администратор: остановленный сеанс ждёт выключенный ВАЦ — закрыть без возврата настроек (вернёт агент, когда ВАЦ подключат). */
  closeWithoutVna: (sessionId: string, version: number) =>
    post<VnaBenchState>(`/sessions/${id(sessionId)}/close-without-vna`, { version }),
  /** Администратор: резервная копия настроек утеряна — снять блокировку прибора. */
  waiveRestore: (sessionId: string, version: number) =>
    post<VnaBenchState>(`/sessions/${id(sessionId)}/waive-restore`, { version }),
  /** Что стоит на одном порту: весь список звеньев от плоскости калибровки к изделию ([] — пусто). Поставить, снять,
   *  заменить, развернуть, подтвердить — всё это одна такая запись; ответ — новое состояние (`state.stand`). */
  stand: (sessionId: string, version: number, port: 1 | 2, links: VnaStandLinkInput[]) =>
    post<VnaBenchState>(`/sessions/${id(sessionId)}/stand`, { version, port, links }),
  /** Выбран объект — его экран сразу на S2VNA (линия нормы КБ или СИ), без развёртки: оператор видит нужные линии,
   *  пока подключает и затягивает. Сеанс не готов или экран уже стоит — ничего не ставится. */
  preview: (sessionId: string, version: number, target: VnaBenchTarget) =>
    post<VnaBenchState>(`/sessions/${id(sessionId)}/preview`, { version, target }),
  /** «Показать на ВАЦ»: сохранённый экран — на S2VNA в откалиброванном сеансе, без развёртки; калибровка остаётся. */
  showScreen: (sessionId: string, version: number, screenId: string) =>
    post<VnaBenchState>(`/sessions/${id(sessionId)}/screen`, { version, screen_id: screenId }),
  /** «Характеристика мер»: перейти к другому проходу (новый профиль и полная калибровка АКМ). */
  kitBand: (sessionId: string, version: number, band: KitBand) =>
    post<VnaBenchState>(`/sessions/${id(sessionId)}/characterization/band`, { version, band }),
  /** Снять меру (или оснастку розетка–розетка между концами кабелей) в текущем проходе. */
  kitCapture: (sessionId: string, version: number, input: KitCaptureInput) =>
    post<VnaBenchState>(`/sessions/${id(sessionId)}/characterization/captures`, { version, ...input }),
  /** Сохранить меру: кривая обоих проходов — новая неизменяемая ревизия с проверкой середин. */
  kitSave: (sessionId: string, standardId: string, version: number) =>
    post<VnaBenchState>(`/sessions/${id(sessionId)}/characterization/pieces/${id(standardId)}/save`, { version }),
  /** Зарегистрировать меру набора по маркировке. */
  kitRegister: (kitId: string, body: {
    expected_kit_version: number; piece_label: string; kind: KitKind; gender: KitGender;
    gender2: KitGender | null; f_min_hz: number; f_max_hz: number;
  }) => api<unknown>(`/api/production/instruments/${id(kitId)}/standards`, { method: "POST", body: JSON.stringify(body) }),
  /** «Активировать набор»: все восемь последних проверенных ревизий — новое поколение. */
  kitActivate: (kitId: string, activation: KitActivation) =>
    api<unknown>(`/api/production/instruments/${id(kitId)}/standards/activate`, { method: "POST", body: JSON.stringify(activation) }),
  /** Закрыть сеанс: экран ERP и калибровка остаются на приборе для просмотра. */
  close: (sessionId: string, version: number) => post<VnaBenchState>(`/sessions/${id(sessionId)}/close`, { version }),
};

/** Выключатель экрана: вкладка видна, только если сервер отвечает на `state` (до S3/S4 на main — 404, вкладки нет). */
export async function vnaBenchAvailable(): Promise<boolean> {
  try {
    const state = await vnaBenchApi.state();
    return Boolean(state && typeof state === "object" && "device" in state && "calibration" in state);
  } catch {
    return false;
  }
}

/** Отказы агента и сервера — понятной русской причиной с тем, что делать. Неизвестный код — текст сервера. */
const REFUSALS: Record<string, string> = {
  agent_offline: "Агент на закреплённом ПК не отвечает — проверьте, что ПК включён и запущен агент ERP.",
  vna_not_connected: "ВАЦ не подключён — включите ВАЦ, подключите USB и запустите S2VNA.",
  agent_capability_missing: "Агент не подтвердил метод калибровки — проверьте подключение АКМ и настройки управления ВАЦ.",
  agent_old: "Агент на ПК ОТК старый и не умеет рабочее место ВАЦ — он обновится сам в течение 5 минут.",
  device_busy: "ВАЦ занят другой командой — дождитесь её окончания или нажмите «Прервать» в строке «Выполняется».",
  recovery_required: "ВАЦ не выполнил шаг — нажмите «Повторить» в полосе сверху; если её нет — «Прервать сеанс и вернуть прибор в состояние до сеанса».",
  serial_changed: "Заводской номер ВАЦ не совпал с его карточкой в реестре — подключён другой прибор. Замеры запрещены.",
  not_ready: "S2VNA не в состоянии «Готов» — дождитесь прогрева (не меньше 40 минут).",
  screen_changed: "Экран S2VNA изменили вручную — замер остановлен. S2VNA только для просмотра; экран ERP вернётся при следующем замере.",
  correction_lost: "Коррекция не «Кор» (К? или К!) — калибровка не действует для этой сетки. Откалибруйте заново.",
  smoothing_on: "На приборе включено сглаживание или усреднение — для замера оно запрещено. Выключите и повторите.",
  profile_changed: "Профиль стимула изменён после калибровки — калибровка недействительна. Откалибруйте заново.",
  temperature_drift: "Температура ВАЦ ушла от калибровочной больше чем на 1 °C — откалибруйте заново.",
  temperature_unknown: "Прибор не сообщил температуру — без неё замер не принимается. Проверьте связь с ВАЦ.",
  calibration_expired: "Калибровка истекла (4 часа или конец смены) — откалибруйте заново.",
  acm_missing: "АКМ не подключён по USB — подключите модуль и дождитесь зелёного индикатора.",
  points_over_limit: "Точек в профиле больше, чем может ВАЦ. Нужен другой профиль.",
  no_norm: "Нормы КСВН для этого объекта нет — вердикт ставит контролёр с указанием причины.",
  no_band: "В ЭТК нет полосы для замера КСВН — технолог должен задать её в операции «Контроль КСВН».",
  other_calibration: "Этому объекту нужна другая калибровка (другая полоса или число точек) — откройте новый сеанс.",
  stale: "Состояние уже изменилось (другая вкладка или контролёр) — экран обновлён, повторите действие.",
  calibration_required: "Калибровка не подтверждена (доверительный тест или нагрузка не пройдены) — проверьте соединения и откалибруйте заново.",
  control_failed: "Еженедельная или ежемесячная проверка не пройдена — замеры СИ и КБ остановлены: пройдите её заново или аннулируйте в карточке ВАЦ → «Журнал проверок ВАЦ» (суперадминистратор).",
  not_final: "Решение ещё не окончательное — выполните все подключения, затем записывайте.",
  stopped: "Прервано — начат следующий объект или проверка.",
  station_setup: "Рабочее место не собрано в реестре СИ: у карточки ВАЦ нужны АКМ и два тестовых кабеля.",
  no_fixture_file: "У оснастки нет своего файла .s2p — замер с ней не выполняют (СТО п. 12.2).",
  no_reference: "У контрольного перехода нет эталонной кривой — снимите её в окне «Проверки ВАЦ».",
  kit_choice: "В наборе несколько мер одного типа — укажите, какую подключаете.",
  conflict: "Действие не выполнено: сеанс в другом состоянии. Экран обновлён.",
  invalid: "Данные не приняты сервером.",
  not_found: "Не найдено — возможно, сеанс уже закрыт.",
  refused: "Команда не выполнена.",
};
/** Коды, у которых текст сервера точнее общего: в нём номер СИ, список мер, имя поля. */
const DETAILED = new Set(["vna_not_connected", "station_setup", "no_fixture_file", "no_reference", "kit_choice", "conflict", "invalid", "not_mating", "not_found", "refused",
  // 02.12.2026: причина плана (какая полоса, какой шаг, какой АКМ) точнее общей фразы — её и показывает строка у кнопки.
  "other_calibration", "points_over_limit", "no_band", "no_norm"]);
/** Что делать — к причинам плана, которые сервер говорит словами реестра (владелец 02.12.2026: «объясняй по-русски»). */
const PLAN_HINTS: [RegExp, string][] = [
  [/подтверждённого АКМ|полного 6650F27/, "Проверьте карточку АКМ в реестре СИ: разъёмы и рабочая полоса должны быть подтверждены и покрывать полосу изделия."],
  [/ВЧ-интерфейсы и рабочая полоса не подтверждены/, "Проверьте карточку ВАЦ в реестре СИ: разъёмы портов и рабочая полоса."],
  [/Интерфейсы изделия должны иметь подтверждённые 50 Ом/, "В ЭТК у разъёмов изделия нет волнового сопротивления или верхней частоты — их дополняет технолог в БД.КОАКС."],
];

/** Ни кода в словаре, ни текста сервера — всё равно понятная строка, никогда не пустой баннер. */
export const REFUSAL_FALLBACK = "Команда ВАЦ не выполнена";
/** Отказы, после которых калибровка недействительна и нужна новая (СТО 11.5); прочие — повтор того же шага. */
export const CALIBRATION_REFUSALS = new Set(["calibration_required", "calibration_expired", "correction_lost", "profile_changed",
  "temperature_drift", "temperature_unknown", "acm_missing"]);

/** Страница говорит о стороне перехода не то, что стенд (его развернули в другой вкладке): ничего не начато и не записано. */
export const STAND_SIDE = "stand_side_differs";

export function refusalText(refusal: VnaBenchRefusal | null | undefined): string {
  if (!refusal) return "";
  // «Обновите страницу» окно делает само: стенд и план оно уже перечитало, человеку остаётся посмотреть на переход.
  if (refusal.code === STAND_SIDE && refusal.message) return `${refusal.message.replace(/: обновите страницу\.?$/u, "")}. Проверьте, как стоит переход, и повторите`;
  if (DETAILED.has(refusal.code) && refusal.message) {
    const hint = PLAN_HINTS.find(([pattern]) => pattern.test(refusal.message))?.[1];
    return hint ? `${refusal.message.replace(/[.\s]+$/, "")}. ${hint}` : refusal.message;
  }
  return REFUSALS[refusal.code] || refusal.message || REFUSAL_FALLBACK;
}

/** Отказ записи стенда для окна: текст как прислал сервер и причины по звеньям. `stale` — стенд изменился в другом окне.
 *  null — это не отказ сервера (нет связи): его показывает общий баннер. */
export interface StandRefusal { text: string; problems: VnaStandProblem[]; stale: boolean }
export function standRefusal(reason: unknown): StandRefusal | null {
  if (!(reason instanceof ApiError)) return null;
  const detail = reason.detail as { code?: unknown; message?: unknown; problems?: unknown } | undefined;
  if (reason.status === 409 && detail?.code === "stale") return { text: "Стенд уже изменился — показан новый. Проверьте и повторите", problems: [], stale: true };
  const problems = Array.isArray(detail?.problems) ? (detail.problems as VnaStandProblem[]).filter((one) => one && typeof one.text === "string") : [];
  return { text: typeof detail?.message === "string" && detail.message ? detail.message : reason.message || REFUSAL_FALLBACK, problems, stale: false };
}

/** Замер не начат: на столе собрано не то, что стыкуется (другой оператор сменил переход, окно показывало прежний план).
 *  "" — отказ другой: его показывает общая полоса. */
export function standRefused(reason: unknown): string {
  const detail = reason instanceof ApiError ? reason.detail as { code?: unknown; message?: unknown } | undefined : undefined;
  return (detail?.code === "no_adapter" || detail?.code === "pair_invalid" || detail?.code === "not_mating") && typeof detail.message === "string" ? detail.message : "";
}
/** Сторона перехода на странице — не та, что на стенде; "" — отказ другой. */
export function sideDiffers(reason: unknown): string {
  const detail = reason instanceof ApiError ? reason.detail as { code?: unknown; message?: unknown } | undefined : undefined;
  return detail?.code === STAND_SIDE ? refusalText({ code: STAND_SIDE, message: typeof detail.message === "string" && detail.message ? detail.message : "Переход на стенде развёрнут иначе, чем на странице" }) : "";
}
/** Замер не начат, план на экране устарел — прочитать его заново: переходы с тех пор другие (`chain_changed`) или стоят другой стороной
 *  (`stand_side_differs`). Предложение сервера, что именно; "" — отказ другой. */
export function chainChanged(reason: unknown): string {
  const detail = reason instanceof ApiError ? reason.detail as { code?: unknown; message?: unknown } | undefined : undefined;
  if (detail?.code === STAND_SIDE) return sideDiffers(reason);
  if (detail?.code !== "chain_changed") return "";
  return typeof detail.message === "string" && detail.message ? detail.message : "Переходы для этого изделия изменились — проверьте стенд";
}
