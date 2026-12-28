import { useEffect, useRef, useState, type ReactNode } from "react";
import { ApiError, productionApi, type ProductionInstrument, type VswrTaskOverview } from "./api";
import { formatDay, formatDayMonth, formatMoment, formatNumber, formatRecordedDay } from "./format";
import { PageWindow } from "./PageWindow";
import { defectLabel, MAX_DEFECTS } from "./QcDefectPicker";
import { QcDecisionWindow, QcRejectWindow, vswrDefectCode, type DefectPrefill } from "./QcRejectWindow";
import { qualityApi, type QcBoardItem, type QcDisposition, type QcItemCard, type QcItemCheck, type QcLoss, type QcVswr } from "./qualityApi";
import { VswrUploadWindow } from "./VswrSection";
import { isVectorAnalyser, suitsCheck } from "./instrumentKind";
import { useCanAct, useCanPrint, useCanSee } from "./rights";
import { scanText } from "./vnaScan";
import "./qcItemWindow.css";

const num = (value: number | null | undefined, digits = 2) => (value == null ? "" : formatNumber(value, { digits }));
/** Значение плитки замера — всегда два знака, как в паспорте и на приборе: «1,60», «1,40 дБ». */
const fixed2 = (value: number) => formatNumber(value, { digits: 2, minDigits: 2 });
/** С 04.12.2026 решает один замер (≤ норма + U — годно, СТО ФРАК-002-2026 п. 13.3); «на границе» бывает только у замера,
 *  записанного раньше, — его решает новый замер изделия. */
export const LEGACY_BORDER = "КСВН: старый замер «на границе» (до 04.12.2026) — нужен новый замер";
const NEEDS_INSTRUMENT = new Set(["dimensions", "continuity", "insulation"]);
/** Размер числом — «500», «499,5»: им «Размеры» принимаются и без СИ (владелец 28.12.2026: «и так и так»). */
const LENGTH = /^\s*\d{1,6}(?:[.,]\d{1,4})?\s*$/;

/** «1,27 при 11 820 МГц · годно» — строка КСВН карточки изделия. */
export function vswrLine(vswr: QcVswr): string {
  return `${num(vswr.max_vswr)} при ${num(vswr.max_vswr_mhz, 0)} МГц · ${vswr.verdict_name.toLocaleLowerCase("ru")}`;
}

/** Текст дефекта «КСВН вне нормы» из РЕАЛЬНЫХ значений замера и нормы: «> норма» — только когда пик выше нормы; иначе причина
 *  сервера (полоса замера не покрывает норму), а не выдуманное сравнение. */
export function vswrDefectText(vswr: QcVswr): string {
  const peak = `КСВН ${num(vswr.max_vswr)} при ${num(vswr.max_vswr_mhz, 0)} МГц`;
  const norm = vswr.norm_vswr_max;
  if (norm != null && vswr.max_vswr > norm) return `${peak} > ${num(norm)}`;
  if (vswr.verdict_reason) return `${peak}${norm != null ? `, норма ≤ ${num(norm)}` : ""}: ${vswr.verdict_reason}`;
  return `${peak}${norm != null ? `, норма ≤ ${num(norm)}` : ""}${vswr.stand_note ? `; ${vswr.stand_note}` : ""}`;
}

/** Текст дефекта «Затухание выше нормы»: измеренное число и норма; числа нет (старый замер) — без него. */
export const lossDefectText = (loss?: QcLoss | null): string => loss?.peak_db == null ? "затухание выше нормы"
  : `Затухание ${num(loss.peak_db)} дБ${loss.peak_mhz != null ? ` при ${num(loss.peak_mhz, 0)} МГц` : ""}${loss.norm_db != null ? ` > ${num(loss.norm_db)} дБ` : ""}`;

/** Дефекты негодного замера — по виду проверки, что не прошла: КСВН, затухание или оба; код — из плана изделия (СТО, разд. 5.8).
 *  «Не годен» замер и по одному затуханию: тогда КСВН выше нормы в пределах погрешности ВАЦ — не дефект (причина сервера
 *  «КСВН … при норме …», а не «… выше нормы …», `decide_by_rule`). */
export function measureDefects(vswr: QcVswr | null, loss: QcLoss | null | undefined, defects: QcItemCard["defects"]): DefectPrefill[] {
  if (vswr?.verdict !== "fail") return [];
  const planned = (kind: RegExp) => defects.find((row) => /^5\.8(\.|$)/.test(row.section) && kind.test(row.defect))?.code;
  const lossFailed = (vswr.loss_verdict ?? loss?.verdict) === "fail";
  const over = vswr.norm_vswr_max != null && vswr.max_vswr > vswr.norm_vswr_max && !/КСВН [\d,]+ при норме/.test(vswr.verdict_reason ?? "");
  return [
    ...(over || !lossFailed ? [{ code: planned(/КСВН/i) ?? vswrDefectCode(defects), description: vswrDefectText(vswr) }] : []),
    ...(lossFailed ? [{ code: planned(/затухан/i) ?? null, name: "Затухание сборки выше нормы", description: lossDefectText(loss) }] : []),
  ];
}

/** «≤ 2,4 дБ» — критерий строки «Затухание»; нормы нет (в замере или в ЭТК) — «норма не задана (причина)». */
export function lossCriterion(loss: QcLoss): string {
  return loss.norm_db != null ? `≤ ${num(loss.norm_db, 1)} дБ` : `норма не задана${loss.reason ? ` (${loss.reason})` : ""}`;
}

/** «0,62 дБ при 3 000 МГц · годно» — результат строки «Затухание»; без замера — пусто. */
export function lossLine(loss: QcLoss): string {
  if (!loss.verdict) return "";
  const peak = loss.peak_db != null ? `${num(loss.peak_db)} дБ${loss.peak_mhz != null ? ` при ${num(loss.peak_mhz, 0)} МГц` : ""} · ` : "";
  return `${peak}${loss.verdict_name}`;
}

/** Что ответить после «Годен»: паспорт ушёл на принтер ОТК сам (`printed`) — так и сказать. */
export const acceptedText = (passport?: string) => passport === "printed" ? "Годен · паспорт отправлен на принтер ОТК" : "";

/** Почему «Годен» нельзя — как на сервере: обязательная строка не «годно», КСВН не померен / не годен / старый «на границе». */
export function acceptProblems(card: Pick<QcItemCard, "checks" | "vswr">): string[] {
  const problems: string[] = [];
  for (const check of card.checks) {
    if (!check.required || check.kind === "passport") continue;
    if (check.kind === "vswr") {
      if (!card.vswr) problems.push("КСВН не померен");
      else if (card.vswr.verdict === "held") problems.push("КСВН ждёт подтверждения ОТК");
      else if (card.vswr.verdict === "border") problems.push(LEGACY_BORDER);
      else if (card.vswr.verdict !== "pass") problems.push("КСВН не годен");
    } else if (check.result === "ok" && beyond(check)) problems.push(`«${check.title}» — ${check.value} мм вне допуска`);
    else if (check.result !== "ok") problems.push(`«${check.title}» — ${check.result === "fail" ? "не годно" : "не проверено"}`);
  }
  return problems;
}

/** Критерий без повторов: в записанных раньше проверках пункты двух концов сборки стоят дважды через «; ». */
export function criterionText(text: string): string {
  return [...new Set(text.split(/;\s+/).map((part) => part.trim()).filter(Boolean))].join("; ");
}

/** Значение результата: дробь с прибора («1.5970») — по-русски, два знака («1,60»); целые и текст — как есть. */
export function resultValue(value: string): string {
  return /^-?\d+\.\d+$/.test(value.trim()) ? formatNumber(Number(value), { digits: 2, minDigits: 2 }) : value;
}

/** Строка чек-листа изделия, принятого партией ОТК, которую по изделию не проверяли (сервер: `BATCH_VALUE`). «Не требуется»
 *  сказать нельзя: что требовала ЭТК, у такой строки уже не записано. */
const byBatchOnly = (check: QcItemCheck) => check.value === "партией" && !check.result && !check.required;
const notCheckedText = (check: QcItemCheck) => `принято партией, ${NEEDS_INSTRUMENT.has(check.kind) ? "не измерялось" : "отдельно не проверялось"}`;

/** Дефект из «Размеров — не годно»: измеренное значение и требование строки. Код СТО — только когда вид размера назван
 *  однозначно и код есть в плане изделия; иначе дефект без кода, под именем самой проверки. То же правило у «Принять партию»
 *  на сервере (`qc_items.dimension_defect`). */
export function dimensionDefect(check: Pick<QcItemCheck, "title" | "criterion" | "value">, defects: QcItemCard["defects"]): DefectPrefill {
  const criterion = criterionText(check.criterion);
  const text = `${check.title} ${criterion}`.toLocaleLowerCase("ru");
  const height = /высот\S* обжима/.test(text), length = /длин/.test(text) && !/зачист|разделк|луж|трубк/.test(text);
  const code = height === length ? null : height ? "4.3.14" : "4.1.1";
  const value = check.value.trim() ? `${resultValue(check.value)} мм` : "";
  return { code: code && defects.some((row) => row.code === code) ? code : null, name: `${check.title} — не годно`,
    description: [value, criterion && `требование: ${criterion}`].filter(Boolean).join("; ").slice(0, 500) };
}

/** Дефект забракованного изделия словами: «5.8.1 КСВН вне нормы — разъём А»; старые решения — характер и описание. */
export const rejectText = (item: Pick<QcBoardItem, "defects" | "defect_character" | "defect_description">): string =>
  item.defects?.length ? item.defects.map((defect) => [defectLabel(defect), defect.location].filter(Boolean).join(" — ")).join("; ")
    : [item.defect_character, item.defect_description].filter(Boolean).join(" — ");

const SHORT_TITLE: Record<string, string> = { visual: "осмотр", dimensions: "размеры", marking: "маркировка", vswr: "КСВН", continuity: "прозвонка", insulation: "изоляция" };

/** Падежи для «осталось: 5 размеров»: у видов, у которых строк бывает много (по размеру на строку). */
const PLURAL: Record<string, [string, string, string]> = { dimensions: ["размер", "размера", "размеров"], visual: ["осмотр", "осмотра", "осмотров"],
  marking: ["маркировка", "маркировки", "маркировок"], continuity: ["прозвонка", "прозвонки", "прозвонок"], insulation: ["изоляция", "изоляции", "изоляций"],
  vswr: ["КСВН", "КСВН", "КСВН"] };
function plural(count: number, forms: [string, string, string]): string {
  const tail = count % 100;
  if (tail >= 11 && tail <= 14) return forms[2];
  const last = count % 10;
  return last === 1 ? forms[0] : last >= 2 && last <= 4 ? forms[1] : forms[2];
}

/** «осталось: 5 размеров, маркировка, КСВН» — подсказка у недоступной кнопки «Годно»; пусто, когда принять можно. Строки одного вида
 *  (по размеру на строку чек-листа) собраны в одну запись со счётом: одно слово «размеры» пять раз читать нельзя. */
export function remainingText(card: Pick<QcItemCard, "checks" | "vswr">): string {
  const left: Array<{ kind: string; name: string; count: number }> = [];
  const add = (kind: string, name: string) => {
    const same = left.find((entry) => entry.kind === kind && entry.name === name);
    if (same) same.count += 1; else left.push({ kind, name, count: 1 });
  };
  for (const check of card.checks) {
    if (!check.required || check.kind === "passport") continue;
    const name = SHORT_TITLE[check.kind] ?? check.title.toLocaleLowerCase("ru");
    if (check.kind === "vswr") {
      const verdict = card.vswr?.verdict;
      if (!card.vswr) add(check.kind, name);
      else if (verdict === "held") add(check.kind, `${name} (ждёт подтверждения)`);
      else if (verdict === "border") add(check.kind, `${name} (старый замер — перемерить)`);
      else if (verdict !== "pass") add(check.kind, `${name} (не годен)`);
    } else if (check.result === "ok" ? beyond(check) : true) add(check.kind, beyond(check) ? `${name} (вне допуска)` : check.result === "fail" ? `${name} (не годно)` : name);
  }
  const words = left.map((entry) => {
    if (entry.count === 1) return entry.name;
    const suffix = entry.name.includes(" (") ? entry.name.slice(entry.name.indexOf(" (")) : "";
    const forms = PLURAL[entry.kind];
    return forms ? `${entry.count} ${plural(entry.count, forms)}${suffix}` : `${entry.name} — ${entry.count}`;
  });
  return words.length ? `осталось: ${words.join(", ")}` : "";
}

/** Пустые места ЭТК внутри шагов («…; глубина и усилие — не задано») — не повторять в каждом шаге: шаги без хвоста, пропуски — одним списком. */
const GAP_TAIL = /[;.]\s*([^;.]*?—\s*не задано)\.?\s*$/;
export function splitGaps(points: string[]): { steps: string[]; gaps: string[] } {
  const steps: string[] = [];
  const gaps: string[] = [];
  for (const point of points) {
    const found = GAP_TAIL.exec(point);
    if (found && found.index > 0) { steps.push(point.slice(0, found.index).trim()); gaps.push(found[1].replace(/\s*—\s*не задано$/, "").trim()); }
    else steps.push(point);
  }
  return { steps, gaps };
}

/** Пункты строки для ОТК: свежие с сервера, у записанных раньше — критерий по «; » без повторов. */
export const checkPoints = (check: QcItemCheck): string[] =>
  check.points?.length ? check.points : criterionText(check.criterion).split(/;\s+/).filter(Boolean);

/** Результат строки, как в макете: решение (и значение) — первой строкой, кто и когда — второй, серым. `pressed` — решение
 *  уже видно нажатой кнопкой «Годно / Не годно»: слово не повторяется, остаются значение и кто/когда. */
function ResultText({ check, pressed = false }: { check: QcItemCheck; pressed?: boolean }) {
  if (!check.result) return null;
  const who = [check.checked_by, formatMoment(check.checked_at)].filter(Boolean).join(" · ");
  // Набранный размер стоит в поле ввода рядом — под ним его не повторяем.
  const value = check.value && !(pressed && check.kind === "dimensions") ? resultValue(check.value) : "";
  const verdict = pressed ? value : [check.result === "ok" ? "годно" : "не годно", value].filter(Boolean).join(" · ");
  return <span className="qci-result">
    {verdict && <b className={check.result === "ok" ? "tone-ok" : "tone-danger"}>{verdict}</b>}
    {who && <small className="muted">{who}</small>}
  </span>;
}

/** Размер вне допуска: «Годно» против числа сервер не примет — ошибка в числе или «Не годно». */
const beyond = (check: QcItemCheck) => (check as QcItemCheck & { out_of_tolerance?: boolean | null }).out_of_tolerance === true;
const outOfTolerance = (check: QcItemCheck, editable: boolean) => beyond(check)
  && <small className="tone-warn qci-oot" role="status">{check.result === "fail" || !editable ? "вне допуска" : "вне допуска — отметьте «Не годно» или исправьте размер"}</small>;

/** Ключ длины «Размеров» в рамках КБ: строка чек-листа ЭТК (номер и название проверки одинаковы у изделий одной КБ). */
const lengthKey = (check: Pick<QcItemCheck, "position" | "title">) => `${check.position}:${check.title}`;

/** Подпись изделия на экранах ОТК: заводской номер, без него — «№ 3» (номер задания ПЗ на экран не выводится). */
export const itemNumber = (item: { factory_number: string | null; position: number }) => item.factory_number || `№ ${item.position}`;

/** Окно изделия ОТК — одно для доски, карточки задания, скана, ссылки `?section=quality&item=…` и реестра; в окне проекта то же
 *  изделие стоит правой частью (`QcItemPanel pane`). Соседние изделия задания открываются здесь же: «‹ КБ1.2 · 3 из 4 · КБ1.4 ›» и
 *  после решения — ближайшее ждущее, а что записано у прошлого, говорит строка под шапкой. */
export function QcItemWindow({ close, replace = false, onSerial, ...props }: Omit<Parameters<typeof QcItemPanel>[0], "onLabel" | "pane" | "onNavigate" | "onDecided" | "result" | "close"> & {
  close: () => void;
  /** Открыто из другого окна (карточка задания) — встаёт на его место и возвращает в него. */
  replace?: boolean;
  /** Окно перешло к другому изделию задания: открывшее окно выделяет его же. `byHand` — стрелкой, а не само после решения. */
  onSerial?: (serialId: string, byHand: boolean) => void;
}) {
  const [label, setLabel] = useState("ОТК · изделие");
  const [serialId, setSerialId] = useState(props.serialId);
  const [result, setResult] = useState("");
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => setSerialId(props.serialId), [props.serialId]);
  /** Кнопка, нажатая у прошлого изделия, у следующего значит другое — фокус с неё снимается (Enter сканера решил бы не то). */
  function navigate(next: string, byHand = false) {
    setResult(""); setSerialId(next); onSerial?.(next, byHand);
    const box = root.current?.closest<HTMLElement>(".page-window");
    box?.focus({ preventScroll: true });
    if (box) box.scrollTop = 0;
  }
  return <PageWindow label={label} size="table" close={close} replace={replace}>
    <div ref={root} className="qci-frame"><QcItemPanel {...props} regRow={serialId === props.serialId ? props.regRow : undefined} serialId={serialId} close={close} result={result} onLabel={setLabel}
      onNavigate={navigate} onDecided={setResult} /></div>
  </PageWindow>;
}

/** Статусы реестра изделий, при которых изделие уже ушло из ОТК на склад ГП или к заказчику. */
const SENT_STATUSES = ["Отгружено", "Сдано на ГП"];

const shortName = (link: { short: string }) => link.short.replace(/^\./, "");

/** Изделие ОТК — одно на все места (27.12.2026): шапка, чем плохо, замер, чек-лист из ЭТК и одна нижняя строка: опасное слева,
 *  следующий шаг справа. `pane` — правая часть окна проекта: проект, КБ и соседние изделия там уже названы окном. */
export function QcItemPanel({ serialId, canQuality, instruments, instrumentsError = false, flow = false, close, onChanged, onLabel, pane = false, result = "", deadlineOf, onOpenProject, tools: rememberedTools, onToolPicked, lengths, onLengthTyped, onDecided, onMeasure, refreshKey = 0, sampleOf = "", onNavigate, regRow, shippedWithoutQc = false, nextWaiting }: {
  /** Реестр изделий: статус строки (из склада ГП) — ОТК-состояние «ждёт» у отгруженного изделия не показываем. */
  regRow?: { status: string; date: string; grn: string; noQc?: boolean };
  serialId: string;
  canQuality: boolean;
  /** «Поток»: замер на ВАЦ открывается сразу, после него — назад к скану следующего. */
  flow?: boolean;
  instruments: ProductionInstrument[];
  /** Реестр приборов не загрузился: окно замера работает по приборам задания и говорит об этом. */
  instrumentsError?: boolean;
  close?: () => void;
  onChanged: () => Promise<void> | void;
  onLabel?: (label: string) => void;
  pane?: boolean;
  /** Итог решения по прошлому изделию («КБ1.5 — брак записан»): окно уже показывает следующее. */
  result?: string;
  /** Срок отгрузки проекта — знает доска ОТК, карточка изделия его не несёт; null — срока нет. */
  deadlineOf?: (project: string) => string | null;
  /** Проект в шапке — ссылкой в его окно с этим изделием. */
  onOpenProject?: (project: string, taskId: string, serialId: string) => void;
  /** Окно проекта: прибор, выбранный для вида проверки у прошлого изделия КБ («Размеры» — штангенциркуль), — подставляется
   *  у следующего, пока не сменят КБ (обход 09.12.2026: не выбирать одно и то же 8 раз). Выбор — `onToolPicked`. */
  tools?: Partial<Record<string, string>>;
  onToolPicked?: (kind: string, instrumentId: string) => void;
  /** Окно проекта: длина, набранная в «Размерах» у прошлого изделия КБ, — кнопкой «как у прошлого: 500 мм» рядом с пустым
   *  полем, пока не сменят КБ (повторный обход 10.12.2026: не набирать 500 у каждого). Поле само не заполняется: замер этого
   *  изделия — только набранный или взятый нажатием на кнопку (ревью #1351). */
  lengths?: Partial<Record<string, string>>;
  onLengthTyped?: (key: string, value: string) => void;
  /** Брак, доработка или решение записаны — строка итога («КБ1.5 — брак записан»), т. к. выбор уходит дальше. */
  onDecided?: (text: string) => void;
  /** Карточка задания: «Измерить КСВН на ВАЦ» — её панель ВАЦ на это изделие. */
  onMeasure?: () => void;
  /** Обновить замер (панель ВАЦ записала новый): меняется — карточка перечитывается. */
  refreshKey?: number;
  /** Карточка задания: номер образца, по которому принимается это изделие (выборочный контроль ОТК). */
  sampleOf?: string;
  /** Окно изделия: открыть другое изделие задания (стрелки шапки, «Годно — следующее изделие»). */
  onNavigate?: (serialId: string, byHand?: boolean) => void;
  /** КБ отгружена, а решения ОТК по изделию не было (знает окно проекта, карточка изделия об отгрузке не знает): проверку от
   *  ОТК не ждут — форма свёрнута, записать задним числом можно. */
  shippedWithoutQc?: boolean;
  /** Ближайшее ждущее после решения вместо `nav.next_waiting` — без отгруженных; null — идти не к чему. */
  nextWaiting?: { serial_id: string; short: string } | null;
}) {
  const [card, setCard] = useState<QcItemCard | null>(null);
  const [loadError, setLoadError] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [picked, setPicked] = useState<Record<number, string>>({});
  const [showAll, setShowAll] = useState<Record<number, boolean>>({});
  // Шаги строки раскрыты («ещё N шагов») / строку с «Годно» снова открыли («Изменить»).
  const [stepsOpen, setStepsOpen] = useState<Record<number, boolean>>({});
  const [reopened, setReopened] = useState<Record<number, boolean>>({});
  const scrollToNext = useRef(false);
  const checksRef = useRef<HTMLTableElement>(null);
  const [values, setValues] = useState<Record<number, string>>({});
  const [returning, setReturning] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [disposing, setDisposing] = useState(false);
  const [upload, setUpload] = useState<{ overview: VswrTaskOverview; capture: boolean } | null>(null);
  const [notice, setNotice] = useState("");
  // Отгруженное без решения: контролёр сам открыл форму, чтобы записать проверку задним числом.
  const [backdated, setBackdated] = useState(false);
  const panelRef = useRef<HTMLDivElement>(null);
  const canPrint = useCanPrint();
  const seesQuality = useCanSee("quality");
  // Решение по браку — «Производство» на правку, как на доске ОТК (сервер: `production_edit_principal`).
  const canDecide = useCanAct("production");
  const flowStarted = useRef(false);
  const loadSeq = useRef(0);
  // Окно закрыли или выбрали другое изделие, пока решение писалось: поздний ответ никуда не ведёт и ничего не закрывает.
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);

  async function load() {
    const seq = ++loadSeq.current;
    try {
      const loaded = await qualityApi.item(serialId);
      if (seq !== loadSeq.current) return;
      setCard(loaded);
      setLoadError("");
    } catch (reasonError) {
      if (seq === loadSeq.current) setLoadError(reasonError instanceof Error ? reasonError.message : "Карточка изделия не загрузилась");
    }
  }
  // Другое изделие — чистая карточка: ни выбранных СИ, ни набранных значений, ни причины доработки прежнего.
  useEffect(() => {
    setCard(null); setPicked({}); setShowAll({}); setStepsOpen({}); setReopened({}); setValues({}); setReturning(false); setDisposing(false); setError(""); setNotice(""); setBackdated(false);
    flowStarted.current = false;
  }, [serialId]);
  useEffect(() => { void load(); }, [serialId, refreshKey]);

  async function write(operation: () => Promise<unknown>, after?: () => void) {
    if (busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await operation();
      after?.();
      await load();
      await onChanged();
    } catch (reasonError) {
      if (reasonError instanceof ApiError && reasonError.status === 409) await load();
      setError(reasonError instanceof Error ? reasonError.message : "Не записано");
    } finally {
      setBusy(false);
    }
  }

  const item = card?.item;
  const number = item ? itemNumber(item) : "";
  const shippedRow = Boolean(item && (item.state === "waiting" || item.state === "accepted") && regRow && SENT_STATUSES.includes(regRow.status));
  useEffect(() => { if (number) onLabel?.(`ОТК · ${number}`); }, [number]);
  const editable = Boolean(canQuality && item?.can_check);
  const remembered = (check: QcItemCheck) => {
    const id = rememberedTools?.[check.kind];
    return id && card?.instruments.some((entry) => entry.id === id) ? id : null;
  };
  const instrumentOf = (check: QcItemCheck) => picked[check.position] ?? check.instrument_id ?? remembered(check) ?? check.suggested_instrument_id ?? "";
  /** «Чем» по виду проверки (QUALITY-14): размеры — штангенциркуль и подобные, КСВН — только ВАЦ, прозвонка — электрические приборы;
   *  остальное — за «Показать все СИ» (ВАЦ в чужие проверки не попадает никогда). Выбранный прибор виден всегда. */
  const toolsFor = (check: QcItemCheck) => {
    const known = new Map(registry.map((entry) => [entry.id, entry]));
    const chosen = instrumentOf(check);
    const base = (card?.instruments ?? []).filter((entry) => !entry.without_verification || check.kind === "dimensions").map((entry) => {
      const meta = { instrument_type: entry.instrument_type, vna_app: entry.vna_app as ProductionInstrument["vna_app"], ...known.get(entry.id), is_vna: entry.is_vna, name: known.get(entry.id)?.name ?? entry.name };
      return { entry, fits: suitsCheck(check.kind, meta) || entry.id === chosen, banned: isVectorAnalyser(meta) && entry.id !== chosen };
    }).filter((tool) => !tool.banned);
    const fitting = base.filter((tool) => tool.fits);
    const visible = showAll[check.position] || !fitting.length ? base : fitting;
    return { options: visible.map((tool) => tool.entry), hidden: base.length - visible.length };
  };
  /** Длина «Размеров» прошлого изделия КБ — для кнопки рядом с полем: только пока у этого изделия своей записи нет. */
  const carried = (check: QcItemCheck) => (check.kind === "dimensions" && !check.value && !check.result ? lengths?.[lengthKey(check)] ?? "" : "");
  const shownValue = (check: QcItemCheck) => values[check.position] ?? check.value;
  const record = (check: QcItemCheck, result: "ok" | "fail" | null, value?: string) => {
    if (!card) return;
    const instrument = NEEDS_INSTRUMENT.has(check.kind) ? instrumentOf(check) || null : null;
    const sent = value ?? shownValue(check);
    if (check.kind === "dimensions" && sent.trim()) onLengthTyped?.(lengthKey(check), sent.trim());
    if (result === "ok") { scrollToNext.current = true; setReopened((current) => ({ ...current, [check.position]: false })); }
    void write(() => qualityApi.check(serialId, check.position, {
      version: card.item.version, result, value: sent, instrument_id: instrument,
    }));
  };
  /** Enter в поле «мм»: только число (сканер, набравший номер, ничего не запишет); в допуске сервер сам ставит «годно», вне
   *  допуска число остаётся без решения — его даёт кнопка. */
  const recordLength = (check: QcItemCheck) => {
    const value = shownValue(check).trim();
    if (LENGTH.test(value) && !(check.result && value === check.value.trim())) record(check, null, value);
  };
  // «Годно» записано — строка свернулась в одну, следующая непроверенная показывается целиком.
  useEffect(() => {
    if (!scrollToNext.current || !card) return;
    scrollToNext.current = false;
    const next = card.checks.find((check) => check.kind !== "vswr" && check.kind !== "passport" && check.required && !check.result);
    if (next) checksRef.current?.querySelector(`tr[data-check="${next.position}"]`)?.scrollIntoView?.({ block: "nearest" });
  }, [card]);
  const problems = card ? acceptProblems(card) : [];
  // Выборочный контроль: изделие вне выборки не проверяется — партия принимается по образцу (одним действием на карточке задания).
  const outside = Boolean(item && item.otk_control && item.otk_control.mode !== "all" && item.otk_sample === false);
  // «Без проверки», но ЭТК велит мерить КСВН этого изделия (координатор 03.12.2026): без замера партию не принять.
  const needsVswr = Boolean(item && item.otk_control?.mode === "none" && item.vswr_missing);
  const accepted = item?.state === "accepted";
  const awaitsDecision = item?.state === "rejected" && !item.disposition;
  // Начатая попытка (`review_version`) — уже проверка: её показываем как обычно.
  const blind = Boolean(shippedWithoutQc && item && !item.review_version && !accepted);
  const folded = blind && !backdated;
  const recordable = Boolean(canQuality && (item?.can_check || item?.can_measure));
  // Кнопка, открывшая форму, исчезла — фокус в форму, а не в <body> (Esc оттуда закрыл бы всё рабочее место).
  useEffect(() => { if (backdated) panelRef.current?.querySelector<HTMLElement>(".qci-strip button, .qci-checks button")?.focus({ preventScroll: true }); }, [backdated]);
  // Мерили, но замер изделие не покрывает: причина — словами сервера (просто не мерянному об этом скажет плитка КСВН).
  const measuredGap = card && !accepted && (card.vswr || card.measurements.length > 0) ? item?.vswr_gap ?? "" : "";
  const vswrCheck = card?.checks.find((check) => check.kind === "vswr");
  const tableChecks = card?.checks.filter((check) => check.kind !== "vswr" && check.kind !== "passport") ?? [];
  // Паспорт принятого изделия: в блоке ВАЦ (изделие с замером КСВН), иначе — в подвале.
  const passportShown = Boolean(card && canPrint && accepted && card.item.passport_available && !card.item.vswr_gap);
  // ЭТК задания не прочитана: печати нет (сервер отвечает 409), на месте кнопки — почему.
  const passportBlocked = card && canPrint && accepted && item?.etk_unread
    ? <small className="tone-warn qci-hint" role="status">Печать паспорта недоступна: ЭТК не прочитана</small> : null;
  const passportActions = card ? <span className="qci-passport">
    <button type="button" className="secondary small" disabled={busy} onClick={() => void printPassport()}>Печать паспорта</button>
    <a className="link-button" href={productionApi.vswrPassportPdfUrl(card.item.task.id, card.item.position)} target="_blank" rel="noreferrer" aria-label="Открыть PDF паспорта">PDF</a>
    <small className="muted">двусторонняя печать</small>
  </span> : null;

  async function openUpload(capture: boolean) {
    if (!card) return;
    setError("");
    try { setUpload({ overview: await productionApi.vswrTask(card.item.task.id), capture }); }
    catch (reasonError) { setError(reasonError instanceof Error ? reasonError.message : "Задание на замер не загрузилось"); }
  }
  /** «Печать паспорта»: PDF паспорта — на принтер ОТК через ERP (агент печатает двусторонний цветной лист). */
  async function printPassport() {
    if (!card || busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const { job } = await qualityApi.printPassport(card.item.task.id, card.item.position, crypto.randomUUID());
      setNotice(`Паспорт отправлен на принтер «${job.printer}»`);
    } catch (reasonError) {
      setError(reasonError instanceof Error ? reasonError.message : "Паспорт не отправлен на печать");
    } finally {
      setBusy(false);
    }
  }
  // «Поток»: изделие без замера — сразу съём трассы с ВАЦ (агент выбирается в окне замера).
  useEffect(() => {
    if (!flow || pane || !card || flowStarted.current || !canQuality || !card.item.can_check) return;
    flowStarted.current = true;
    if (card.checks.some((check) => check.kind === "vswr" && check.required) && !card.vswr) void openUpload(true);
  }, [flow, card]);

  const following = nextWaiting !== undefined ? nextWaiting : card?.nav?.next_waiting;
  /** «Годно — следующее изделие»: после решения открывается ближайшее ждущее ОТК изделие задания, нет такого — окно закрывается. */
  async function accept() {
    if (!card) return;
    const version = card.item.version;
    const next = following?.serial_id;
    let done = false;
    await write(async () => { await qualityApi.decide(serialId, { version, decision: "accept" }); }, () => { done = true; });
    if (!done || !alive.current) return;
    if (next && onNavigate) onNavigate(next);
    else if (!pane) close?.();
  }
  /** «Брак…» и «На доработку…» ведут дальше так же, как «Годно» (обход 09.12.2026, дефект 8): к ближайшему ждущему ОТК
   *  изделию задания; нет такого — остаёмся на решённом изделии. */
  async function decideAndMove(body: Parameters<typeof qualityApi.decide>[1], closeForm: () => void) {
    const next = following?.serial_id;
    let done = false;
    const label = card ? shortName(card.item) || itemNumber(card.item) : "";
    await write(() => qualityApi.decide(serialId, body), () => { closeForm(); done = true; });
    if (!done || !alive.current) return;
    if (next && next !== serialId) onNavigate?.(next);
    onDecided?.(`${label} — ${body.decision === "reject" ? "брак записан" : "отправлено на доработку"}`);
  }

  /** «Решение…» по браку этого изделия — то же окно, что на доске ОТК. */
  async function dispose(disposition: QcDisposition, act: string) {
    if (!card) return;
    const text = `${shortName(card.item) || itemNumber(card.item)} — решение по ${card.item.defect_number || "браку"} записано: ${disposition}`;
    let done = false;
    await write(() => qualityApi.dispose(serialId, card.item.review_version, disposition, act), () => { setDisposing(false); done = true; });
    if (!done || !alive.current) return;
    // Кнопка решения исчезла — фокус на это же изделие (строку списка, окно), а не в никуда.
    onNavigate?.(serialId);
    if (onDecided) onDecided(text); else setNotice(text);
  }

  // Предложенные дефекты — из каждой проверки «не годно» с измеренным значением: КСВН, затухание, «Размеры».
  const defectPrefill: DefectPrefill[] = card ? [
    ...measureDefects(card.vswr, card.loss, card.defects),
    ...card.checks.filter((check) => check.kind === "dimensions" && check.result === "fail").map((check) => dimensionDefect(check, card.defects)),
  ].slice(0, MAX_DEFECTS) : [];
  // Реестр не пришёл (отказ, пусто): замер не должен быть невозможен — список из приборов задания и ВАЦ стенда.
  const registry: ProductionInstrument[] = instruments.length || !card ? instruments : card.instruments.map((entry) => ({
    id: entry.id, inventory_number: entry.inventory_number, name: entry.name, kind: "Средство измерений", status: "Действует",
    verification_due: entry.verification_due, instrument_type: entry.instrument_type ?? "", vna_app: (entry.vna_app ?? "") as ProductionInstrument["vna_app"],
    ...(entry.is_vna !== undefined ? { is_vna: entry.is_vna } : {}),
  }) as unknown as ProductionInstrument);
  const uploadRow = upload?.overview.serials.find((row) => row.serial_id === serialId);
  const nav = card?.nav;
  const nextShort = following && following.serial_id !== serialId ? shortName(following) : "";

  return <>
    <div ref={panelRef} className="panel qci">
      {!card && !loadError && <div className="empty">Загрузка карточки изделия…</div>}
      {loadError && <div className="error-banner" role="alert">{loadError}</div>}
      {card && item && <>
        <div className="manual-stock-head qci-head">
          {pane ? <h3 className="tabular">{number}</h3> : <h2 className="tabular">{number}</h2>}
          {blind ? <span className="qci-tag muted">Без ОТК · отгружено</span> : shippedRow
            ? <span className={`qci-tag ${regRow!.noQc ? "state-waiting" : "state-accepted"}`} title="Статус из реестра изделий (склад ГП)">{[regRow!.status, regRow!.date ? formatDay(regRow!.date) : "", regRow!.grn ? `ГРН ${regRow!.grn}` : "", regRow!.noQc ? "без ОТК" : ""].filter(Boolean).join(" · ")}</span>
            : <span className={`qci-tag state-${item.state}${item.waits ? " measure" : ""}`}>{item.state_name}{item.attempt > 1 ? ` · попытка ${item.attempt}` : ""}</span>}
          <span className="qci-spacer" />
          {nav && nav.total > 1 && (pane ? <span className="qci-nav tabular">{nav.index} из {nav.total}</span> : <span className="qci-nav" role="group" aria-label="Изделия задания">
            <button type="button" className="secondary small" disabled={!nav.prev || busy} aria-label="Предыдущее изделие" onClick={() => nav.prev && onNavigate?.(nav.prev.serial_id, true)}>
              ‹{nav.prev ? ` ${shortName(nav.prev)}` : ""}</button>
            <span className="tabular">{nav.index} из {nav.total}</span>
            <button type="button" className="secondary small" disabled={!nav.next || busy} aria-label="Следующее изделие" onClick={() => nav.next && onNavigate?.(nav.next.serial_id, true)}>
              {nav.next ? `${shortName(nav.next)} ` : ""}›</button>
          </span>)}
          {close && <button type="button" className="secondary qcw-x" aria-label="Закрыть" onClick={close}>×</button>}
        </div>
        {!pane && <ItemFacts item={item} deadline={deadlineOf ? deadlineOf(item.task.project) : undefined} onOpenProject={onOpenProject && (() => onOpenProject(item.task.project, item.task.id, serialId))} />}
        {result && <div className="success-banner" role="status">{result}</div>}
        <ItemVerdict item={item} />
        {!canQuality && <p className="qci-readonly" role="note">только просмотр{seesQuality && <> · <a className="link-button" href={`?section=quality&item=${serialId}`}>Открыть в ОТК</a></>}</p>}
        {folded ? <>
          {error && <div className="error-banner" role="alert">{error}</div>}
          {recordable ? <button type="button" className="link-button qci-backdate" onClick={() => setBackdated(true)}>Изделие отгружено. Записать проверку задним числом…</button>
            : <p className="qci-readonly">Изделие отгружено.</p>}
        </> : <>
        {item.auto_accept_note && !accepted && <p className="warning-inline" role="status">{item.auto_accept_note}</p>}
        {item.etk_unread ? <p className="warning-inline" role="status">{item.etk_unread}</p>
          : accepted ? item.vswr_gap && <p className="warning-inline" role="status">Паспорта нет: {item.vswr_gap}</p>
          : measuredGap && <p className="warning-inline" role="status">{measuredGap.includes("КСВН") ? measuredGap[0].toLocaleUpperCase("ru") + measuredGap.slice(1) : `КСВН: ${measuredGap}`}</p>}
        {error && <div className="error-banner" role="alert">{error}</div>}
        {notice && <div className="success-banner" role="status">{notice}</div>}
        {item.blocked && !shippedRow && <p className="warning-inline" role="status">{item.blocked}</p>}
        {outside && <div className="qc-otk-outside" role="status">
          <b>{item.accepted_by_sample ? "Принято по выборке" : needsVswr ? "Вне выборки ОТК — нужен замер КСВН"
            : `Вне выборки — принимается по образцу${sampleOf ? ` ${sampleOf}` : ""}`}</b>
          <span className="muted">{item.accepted_by_sample ? `Контроль ОТК: ${item.otk_control?.text}${sampleOf ? ` · образец ${sampleOf}` : ""}`
            : needsVswr ? "Чек-лист ОТК не нужен, но ЭТК требует замер КСВН: замерьте изделие на стенде ВАЦ — без годного замера партию не принять и паспорт не выдать."
            : item.otk_control?.mode === "none" ? "Проверка не требуется — партию принимает кнопка «Принять партию без проверки» в карточке задания."
              : `Контроль ОТК: ${item.otk_control?.text}. Изделие примет кнопка «Принять по выборке» в карточке задания, когда образец годен.`}</span>
        </div>}
        {!outside && vswrCheck && <MeasureStrip card={card} check={vswrCheck} accepted={accepted} editable={editable} canMeasure={Boolean(canQuality && (item.can_measure ?? item.can_check))} busy={busy} onMeasure={onMeasure}
          openUpload={(capture) => void openUpload(capture)} passport={passportShown ? passportActions : null} />}
        {!outside && <div className="table-wrap"><table ref={checksRef} className="grid qci-checks" aria-label="Чек-лист ОТК изделия">
          <thead><tr><th scope="col" className="num">№</th><th scope="col">Проверка</th><th scope="col">Что смотрит ОТК на готовом изделии</th>
            <th scope="col">Чем</th><th scope="col">Результат</th></tr></thead>
          <tbody>{tableChecks.map((check) => { const tools = toolsFor(check);
            // Решённая «Годно» строка — одной строкой (проверка · результат · кто); у остальных первый шаг и «ещё N шагов».
            if (editable && check.result === "ok" && !reopened[check.position]) return <tr key={check.position} data-check={check.position} className="qci-row-ok qci-done">
              <td className="num">{check.position}</td>
              <th scope="row">{check.title}</th>
              <td colSpan={3} className="qc-result"><ResultText check={check} />{outOfTolerance(check, editable)}
                <button type="button" className="link-button qci-reopen" aria-label={`Изменить: ${check.title}`} onClick={() => setReopened((current) => ({ ...current, [check.position]: true }))}>Изменить</button></td>
            </tr>;
            const { steps, gaps } = splitGaps(checkPoints(check));
            const folded = steps.length > 1 && !stepsOpen[check.position];
            return <tr key={check.position} data-check={check.position} className={[check.required ? "" : "qc-optional", check.result === "ok" ? "qci-row-ok" : check.result === "fail" ? "qci-row-fail" : ""].filter(Boolean).join(" ") || undefined}>
            <td className="num">{check.position}</td>
            <th scope="row">{check.title}{!check.required && !byBatchOnly(check) && <small className="muted"> · не требуется</small>}</th>
            <td><ol className={`qci-points${folded ? " qci-clamp" : ""}`}>{(folded ? steps.slice(0, 1) : steps).map((point, index) => <li key={index}>{point}</li>)}</ol>
              {folded && <button type="button" className="link-button qci-more" aria-expanded={false} onClick={() => setStepsOpen((current) => ({ ...current, [check.position]: true }))}>
                ещё {steps.length - 1} {plural(steps.length - 1, ["шаг", "шага", "шагов"])}</button>}
              {!folded && gaps.length > 0 && <div className="qci-gaps">Не задано в ЭТК: {gaps.join("; ")}</div>}
              {!folded && check.source && <div className="qci-basis">Основание: {check.source}</div>}
              {!folded && steps.length > 1 && <button type="button" className="link-button qci-more" aria-expanded onClick={() => setStepsOpen((current) => ({ ...current, [check.position]: false }))}>свернуть</button>}</td>
            <td>{NEEDS_INSTRUMENT.has(check.kind) && !editable ? <InstrumentText card={card} id={instrumentOf(check)} />
              : NEEDS_INSTRUMENT.has(check.kind) ? <>
              <select aria-label={`СИ для «${check.title}»`} value={instrumentOf(check)} disabled={!editable || busy}
                title={(() => { const chosen = card.instruments.find((entry) => entry.id === instrumentOf(check)); return chosen ? `${chosen.inventory_number} ${chosen.name}` : undefined; })()}
                onChange={(event) => { const id = event.target.value; setPicked((current) => ({ ...current, [check.position]: id })); if (id) onToolPicked?.(check.kind, id); }}>
                <option value="">{card.instruments.length ? "— выберите СИ —" : "нет действующих СИ"}</option>
                {tools.options.map((entry) => <option key={entry.id} value={entry.id}>{entry.inventory_number} {entry.name} · {entry.without_verification ? "средство контроля, поверка не требуется" : `до ${formatRecordedDay(entry.verification_due)}`}</option>)}
              </select>
              {tools.hidden > 0 && <button type="button" className="link-button" onClick={() => setShowAll((current) => ({ ...current, [check.position]: true }))}>
                Показать все СИ ({tools.hidden})</button>}
              {!instrumentOf(check) && (check.kind !== "dimensions" ? <small className="tone-warn"> нужно действующее СИ</small>
                : !LENGTH.test(shownValue(check)) && <small className="muted"> впишите размер или выберите СИ</small>)}</>
              : <ToolChips tools={check.tools} />}</td>
            <td className="qc-result">
              {editable && <span className="qc-result-actions">
                {check.kind === "marking" && <input aria-label={`Скан этикетки ${number}`} placeholder="Скан этикетки" autoComplete="off" disabled={busy}
                  value={values[check.position] ?? ""} onChange={(event) => setValues((current) => ({ ...current, [check.position]: event.target.value }))}
                  onKeyDown={(event) => { if (event.key === "Enter" && (values[check.position] ?? "").trim()) { event.preventDefault(); record(check, null, item.factory_number ? scanText(values[check.position]) : values[check.position]); } }} />}
                {check.kind === "dimensions" && <input aria-label={`Замер «${check.title}»`} placeholder="мм" inputMode="decimal" className="qc-value" disabled={busy}
                  value={shownValue(check)} onChange={(event) => setValues((current) => ({ ...current, [check.position]: event.target.value }))}
                  onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); recordLength(check); } }} />}
                {check.kind === "dimensions" && !shownValue(check) && carried(check) !== "" && <button type="button" className="secondary small qci-carried" disabled={busy}
                  onClick={() => setValues((current) => ({ ...current, [check.position]: carried(check) }))}>как у прошлого: {carried(check)} мм</button>}
                <span className="qci-seg" role="group" aria-label={`Результат: ${check.title}`}>
                  <button type="button" className={check.result === "ok" ? "on-ok" : undefined} aria-pressed={check.result === "ok"} disabled={busy}
                    aria-label={`Годно: ${check.title}`} onClick={() => record(check, "ok")}>Годно</button>
                  <button type="button" className={check.result === "fail" ? "on-bad" : undefined} aria-pressed={check.result === "fail"} disabled={busy}
                    aria-label={`Не годно: ${check.title}`} onClick={() => record(check, "fail")}>Не годно</button>
                </span>
              </span>}
              <ResultText check={check} pressed={editable} />
              {editable && check.kind === "dimensions" && check.value && !check.result && !beyond(check) && <small className="tone-warn" role="status">размер записан — отметьте «Годно» или «Не годно»</small>}
              {outOfTolerance(check, editable)}
              {!editable && !check.result && <span className="muted">{byBatchOnly(check) ? notCheckedText(check) : "—"}</span>}
            </td>
          </tr>; })}</tbody>
        </table></div>}
        {!outside && !!card.executor_points?.length && <section className="qci-exec" aria-label="Контроль исполнителя в операциях">
          <h3>Контроль исполнителя в операциях <span className="muted">— ОТК не повторяет, видно для справки</span></h3>
          <div className="qci-exec-cols">{card.executor_points.map((point, index) => <div key={index}>• {point}</div>)}</div>
        </section>}
        </>}
        {!outside && card.measurements.length > 0 && <details className="qc-history">
          <summary>Замеры изделия: {card.measurements.length}</summary>
          <table className="grid" aria-label="Замеры КСВН изделия"><thead><tr><th scope="col">Дата</th><th scope="col">СИ</th>
            <th scope="col" className="num">Макс. КСВН</th><th scope="col" className="num">Частота, МГц</th><th scope="col">Вердикт</th><th scope="col">Контролёр</th><th scope="col">Файл</th></tr></thead>
          <tbody>{card.measurements.map((entry) => <tr key={entry.id}><td>{formatMoment(entry.measured_at)}</td><td>{entry.instrument || "—"}</td>
            <td className="num">{fixed2(entry.max_vswr)}</td><td className="num">{num(entry.max_vswr_mhz, 0)}</td><td>{entry.verdict_name}{entry.stand_note ? ` (${entry.stand_note})` : ""}
              {entry.remeasure_reason && <small className="muted"> · повторно: {entry.remeasure_reason}</small>}</td><td>{entry.inspector}</td>
            <td><a className="link-button" href={productionApi.vswrFileUrl(entry.id)} download aria-label={`Файл замера ${formatMoment(entry.measured_at)}`}>Файл</a></td></tr>)}</tbody></table>
        </details>}
        {card.attempts.length > 1 && <details className="qc-history">
          <summary>Попытки ОТК: {card.attempts.length}</summary>
          <ul>{card.attempts.map((entry) => <li key={entry.attempt}>Попытка {entry.attempt}: {entry.state_name}
            {entry.decided_at ? ` · ${formatMoment(entry.decided_at)} · ${entry.inspector}` : ""}{entry.reason ? ` · ${entry.reason}` : ""}
            {entry.defect_number ? ` · ${entry.defect_number} ${entry.defect_character}` : ""}{entry.disposition ? ` · решение: ${entry.disposition}` : ""}</li>)}</ul>
        </details>}
        {!folded && <div className="qci-foot">
          {accepted ? <span className="qci-hint">Изделие принято {formatMoment(item.decided_at)}{item.inspector ? ` · ${item.inspector}` : ""}{item.reason && !item.defect_number ? ` · ${item.reason}` : ""}</span> : <>
            {/* Вне выборки «Годно» нет (примет образец); «Брак» и «На доработку» остаются — они переводят партию на сплошной контроль. */}
            {editable && <button type="button" className="secondary qci-reject" disabled={busy} onClick={() => setRejecting(true)}>Брак…</button>}
            {editable && <button type="button" className="secondary" disabled={busy} onClick={() => setReturning(true)}>На доработку…</button>}
          </>}
          <span className="qci-spacer" />
          {!accepted && editable && !outside && <small className="muted qci-hint" role="status">{problems.length > 0 ? remainingText(card) : "все проверки годны"}</small>}
          {awaitsDecision && (canDecide ? <button type="button" className="primary" disabled={busy} onClick={() => setDisposing(true)}>Решение по браку…</button>
            : <span className="qci-hint">Ждёт решения по браку</span>)}
          {!accepted && editable && !outside && <button type="button" className="primary" disabled={busy || problems.length > 0 || Boolean(item.etk_unread)} title={item.etk_unread || undefined} onClick={() => void accept()}>
            {nextShort ? `Годно → ${nextShort}` : "Годно"}</button>}
          {passportShown && !(vswrCheck && !outside) && passportActions}
          {passportBlocked}
        </div>}
      </>}
    </div>
    {returning && card && <QcRejectWindow mode="rework" serialId={serialId} number={number} defects={card.defects} sto={card.sto} prefill={defectPrefill} busy={busy} error={error}
      close={() => { if (!busy) setReturning(false); }}
      submit={(found) => void decideAndMove({ version: card.item.version, decision: "rework", defects: found }, () => setReturning(false))} />}
    {rejecting && card && <QcRejectWindow serialId={serialId} number={number} defects={card.defects} sto={card.sto} prefill={defectPrefill} busy={busy} error={error}
      close={() => { if (!busy) setRejecting(false); }}
      submit={(rejected) => void decideAndMove({ version: card.item.version, decision: "reject", defects: rejected }, () => setRejecting(false))} />}
    {disposing && card && <QcDecisionWindow group={{ key: `item:${serialId}`, column: "rejected", kind: "items", task: card.item.task, control: "", handed_at: null,
      vswr: null, items: [card.item] }} item={card.item} busy={busy} error={error} close={() => { if (!busy) setDisposing(false); }} submit={(disposition, act) => void dispose(disposition, act)} />}
    {upload && uploadRow && <VswrUploadWindow task={upload.overview.task} norm={upload.overview.norm} row={uploadRow} instruments={registry} standInstrumentId={card?.machine.analyser_id}
      registryNote={instrumentsError ? "Список приборов не загрузился — показаны приборы задания" : undefined}
      capture={upload.capture} flow={flow} close={() => setUpload(null)} onSaved={async () => { await load(); await onChanged(); }}
      label={number} next={flow && close ? () => { setUpload(null); close(); } : undefined} nextLabel={flow ? "Сканировать следующий" : ""}
      canReject={false} onReject={() => undefined} />}
  </>;
}

/** Чьё изделие: проект, КБ, сборка, срок отгрузки и ревизия ЭТК — строкой под шапкой окна. */
function ItemFacts({ item, deadline, onOpenProject }: { item: QcItemCard["item"]; deadline?: string | null; onOpenProject?: () => void }) {
  const project = item.task.project || "Без проекта";
  return <div className="qci-facts" title={`Задание ${item.task.number}`}>
    <span>Проект {onOpenProject ? <button type="button" className="link-button" onClick={onOpenProject}>{project}</button> : <b>{project}</b>}</span>
    <span>КБ <b>{item.task.item.split(".").pop()}</b></span>
    <span className="nm">{item.task.name}</span>
    {deadline !== undefined && <span>Срок отгрузки <b className="tabular">{deadline ? formatDayMonth(deadline) : "—"}</b></span>}
    {item.etk.revision != null && <span>ЭТК <b>ред. {item.etk.revision}</b></span>}
  </div>;
}

/** Чем изделие плохо — первым под шапкой: номер брака, дефекты с местом, класс, кто и когда, решение по браку. У вернувшегося с
 *  доработки — то же о прошлой попытке («До доработки»): это и перепроверяют. Принятому без замечаний и нетронутому сказать нечего. */
function ItemVerdict({ item }: { item: QcItemCard["item"] }) {
  const checking = item.state === "waiting" || item.state === "open";
  const last = checking ? item.before_rework ?? item : item;
  // У принятого причина решения («принято партией …») — не брак: она стоит внизу, у «Изделие принято».
  const text = rejectText(last) || (item.state === "accepted" ? "" : last.reason);
  const decided = !checking && item.state !== "accepted" && Boolean(item.inspector || item.decided_at);
  if (!last.defect_number && !text && !decided) return null;
  const bad = item.state === "rejected" || item.state === "rejected_batch" || item.state === "scrapped";
  const classes = [...new Set((last.defects ?? []).map((defect) => (defect.class ?? "").trim().toLocaleLowerCase("ru")).filter(Boolean))].join(", ");
  const who = [classes, last.inspector, formatMoment(last.decided_at)].filter(Boolean).join(" · ");
  return <div className={`qci-why${bad ? " bad" : item.state === "rework" ? " rework" : ""}`} role="note" aria-label="Брак изделия">
    {(last.defect_number || text) && <p>{checking && <span className="muted">До доработки: </span>}{last.defect_number && <b className="tabular">{last.defect_number}</b>} <span>{text}</span></p>}
    {who && <small>{who}</small>}
    {last.disposition && <small>решение: {[last.disposition, last.act_reference, last.disposed_by, formatMoment(last.disposed_at)].filter(Boolean).join(" · ")}</small>}
  </div>;
}

/** Только просмотр или решённое изделие: записанное СИ текстом (или «—»), без выбора, «Показать все СИ» и «нужно СИ». */
function InstrumentText({ card, id }: { card: QcItemCard; id: string }) {
  const chosen = card.instruments.find((entry) => entry.id === id);
  return chosen ? <span className="tabular">{chosen.inventory_number} {chosen.name}</span> : <span className="muted">—</span>;
}

/** «Лупа 4×, Визуально» — приборы строки чипами. */
function ToolChips({ tools }: { tools: string }) {
  const list = tools.split(/,\s*/).map((tool) => tool.trim()).filter((tool) => tool && tool !== "—");
  return list.length ? <span className="qci-chips">{list.map((tool) => <span key={tool} className="qci-chip">{tool}</span>)}</span> : <small className="muted">—</small>;
}

/** Единственный замер сделан до «На доработку» — не в счёт. Только по свидетелю сервера: `vswr_gap` называет и другие причины
 *  («последний замер КСВН негоден», «ждёт подтверждения»), при них замер действующий и показан со своим решением. */
const measuredBeforeRework = (item: QcItemCard["item"]) => item.state !== "accepted" && Boolean(item.vswr_witness?.own && item.vswr_witness.other_attempt);

/** Полоса замера: КСВН, затухание и блок ВАЦ (замер / перемер) — у принятого изделия вместо ВАЦ паспорт. */
function MeasureStrip({ card, check, accepted, editable, canMeasure, busy, onMeasure, openUpload, passport }: {
  card: QcItemCard; check: QcItemCheck; accepted: boolean; editable: boolean; canMeasure: boolean; busy: boolean; onMeasure?: () => void;
  openUpload: (capture: boolean) => void; passport: ReactNode;
}) {
  // Решённое изделие карточка отдаёт без «текущего» замера — показываем последний. Принятое партией без требования КСВН могли
  // мерить до доработки: такой замер — со своей оговоркой.
  const witness = card.item.vswr_witness;
  const stale = measuredBeforeRework(card.item) || (!check.required && Boolean(witness?.own && witness.other_attempt));
  const vswr = card.vswr ?? (editable || stale ? null : card.measurements[0] ?? null);
  // Мерили до доработки: число видно, но не как годное — замер не в счёт.
  const old = !vswr && stale ? card.measurements[0] ?? null : null;
  const norm = check.criterion.split(/;\s+замер /)[0];
  const normText = norm.startsWith("≤") ? ` · норма ${norm}` : "";
  const tone = !vswr ? "need" : vswr.verdict === "pass" ? "ok" : vswr.verdict === "fail" ? "bad" : "need";
  const loss = card.loss;
  // Решённое изделие: карточка отдаёт затухание только открытой попытки, а КСВН плитки — последний замер. Затухание берём из
  // того же замера (его решение `loss_verdict`), а не оставляем «—» рядом с числом КСВН (QUALITY-19).
  const sameMeasure = !card.vswr && vswr && (vswr.loss_verdict === "pass" || vswr.loss_verdict === "fail") ? vswr.loss_verdict : null;
  const lossVerdict = loss?.verdict ?? sameMeasure;
  const lossTone = lossVerdict === "pass" ? "ok" : lossVerdict === "fail" ? "bad" : "";
  const measuring = canMeasure && check.required;
  // «Выпущен» — только когда документ паспорта есть (его время); решение ОТК само паспорт не выпускает.
  const issuedAt = card.item.passport_issued_local || card.item.passport_issued_at;
  // Замер есть — показан, требует его строка чек-листа или нет: у принятого партией строка КСВН уже «не обязательна» (обход 26.12).
  const shown = check.required || vswr || old;
  return <div className="qci-strip">
    <div className={`qci-tile ${shown ? tone : ""}`} title={check.source || undefined}>
      <span className="qci-label">КСВН{normText}</span>
      {shown ? vswr
        ? <span className={`qci-value ${tone === "ok" ? "tone-ok" : tone === "bad" ? "tone-danger" : "tone-warn"}`} title={vswrLine(vswr)}>{fixed2(vswr.max_vswr)}</span>
        : old ? <span className="qci-value muted">{fixed2(old.max_vswr)}</span> : <span className="qci-value tone-warn">не померено</span> : <span className="qci-value muted">—</span>}
      <span className="qci-note">{shown ? vswr
        ? `${vswr.verdict_name.toLocaleLowerCase("ru")}${vswr.stand_note ? ` (${vswr.stand_note})` : ""} · ${vswr.instrument} · ${formatMoment(vswr.measured_at)}${vswr.max_vswr_mhz != null ? ` · при ${num(vswr.max_vswr_mhz, 0)} МГц` : ""}`
        : old ? `замер до доработки — не в счёт · ${formatMoment(old.measured_at)}` : "замер на ВАЦ обязателен" : norm}</span>
    </div>
    {loss && <div className={`qci-tile ${lossTone}`} title={loss.source || undefined}>
      <span className="qci-label">{lossCriterion(loss).startsWith("≤") ? `Затухание · норма ${lossCriterion(loss)}` : "Затухание: норма не задана"}</span>
      <span className={`qci-value ${lossTone === "ok" ? "tone-ok" : lossTone === "bad" ? "tone-danger" : "muted"}`}>{loss.verdict && loss.peak_db != null ? `${fixed2(loss.peak_db)} дБ` : sameMeasure ? (sameMeasure === "pass" ? "годно" : "не годно") : "—"}</span>
      <span className="qci-note">{loss.verdict ? lossLine(loss).replace(/^[\d,]+ дБ /, "") : sameMeasure && vswr ? `по замеру ${formatMoment(vswr.measured_at)}`
        : loss.norm_db == null && loss.reason ? <details className="qci-more-note"><summary>почему</summary>{loss.reason}</details> : null}</span>
    </div>}
    <div className="qci-vna">
      {accepted && passport ? <><b>Паспорт изделия</b><span className="qci-note">{issuedAt ? `выпущен ${formatMoment(issuedAt)}` : "готов к печати"}</span>{passport}</>
        : <><b>ВАЦ</b><span className="qci-note">{vswr?.instrument || "замер КСВН и затухания"}</span>
          {measuring && <div className="qci-vna-actions">
            {onMeasure ? <button type="button" className={vswr ? "secondary small" : "primary small"} disabled={busy} onClick={onMeasure}>{vswr ? "Перемерить" : "Измерить КСВН на ВАЦ"}</button>
              : <button type="button" className={vswr ? "secondary small" : "primary small"} disabled={busy} onClick={() => openUpload(true)}>{vswr ? "Перемерить" : "Измерить КСВН на ВАЦ"}</button>}
            <button type="button" className="link-button" disabled={busy} onClick={() => openUpload(false)}>Загрузить файл замера</button>
            {!onMeasure && <a className="link-button" href={card.machine.link}>Открыть станок</a>}
          </div>}</>}
    </div>
  </div>;
}
