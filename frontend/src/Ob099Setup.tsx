import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { failureText, productionApi } from "./api";
import { heightText, markWord, sectionWithUnit, sharedContact, unbroken, withMark, wiresTogether } from "./crimpContact";
import { etkDocOperations } from "./etkDocOps";
import { crimpText, etkCrimpEnds } from "./etkDraw";
import { EMPTY, formatMoment, formatNumber } from "./format";
import type { MachineQueue } from "./machineQueueApi";
import { machinesApi, type MachineTaskContext, type Ob099Live, type UnitSetup } from "./machinesApi";
import { applicatorCodes, applicatorKey, nameCodes, Ob099Queue, plainKey, pressOptions, rowKeyOf } from "./Ob099Queue";
import { etalonsOf, etalonsTogether, recordedTogether, setupWire, type CrimpedWires } from "./pressEtalons";
import { inBounds, MARGIN, toleranceBounds } from "./setupTolerance";
import { formatServerClock, shopNow } from "./serverTime";

/** Наладка пресса ОБ.099 (владелец 23.11.2026: «тут не готов всё ещё экран настройки»; навык erp-machine-hmi):
 *  одна главная команда — «Подтвердить наладку» с результатом рядом, «Что обжимаем» (задание наладки, операция из
 *  инструкции или клемма и провод вручную) и таблица «Требуется | На прессе | Настроено». Требуемое — из операции ЭТК
 *  задания, иначе из эталона той же клеммы, провода и аппликатора (несколько подходящих — наладчик выбирает); «На прессе» — то, что агент прочитал из ПЛК. Агент пресса только
 *  читает (FINS 01 01): ERP не пишет в пресс, значения выставляются на пульте пресса, а «Подтвердить наладку» —
 *  запись наладчика в ERP (журнал наладки, задание наладки → «Готова»). */

export const PRESS_READ_ONLY = "значения ставятся на пульте пресса, ERP их не пишет — «Настроено» записывается в журнал наладки";

/** Что требует операция ЭТК пресса: клеммы, провод, аппликатор и высота обжима по записям обжима (`fields.crimpEnds`). */
export interface PressRequired {
  terminal: string; wire: string; sections: string[]; applicator: string; crimpHeight: string;
  /** Высота вне таблицы производителя (владелец 10.12.2026): «расчётная: … — подтвердить на пробных образцах»; по сечениям — с сечением. */
  crimpNote?: string;
  /** Несколько проводов в одном контакте: записи обжима — по ним выбирают эталон, — провод наладки (`setupWire`) и высота каждой записи словами: со своей пометкой или (`none`) причиной, почему её
   *  нет. Каждый провод в своём контакте — нет. */
  together?: { crimps: CrimpedWires[]; wire: string; heights: Array<{ text: string; none: boolean }>; reason: boolean };
}

const distinct = (values: (string | undefined)[]) => [...new Set(values.map((value) => (value ?? "").trim()).filter(Boolean))];

/** Записи обжима операции, где в одном контакте несколько проводов, — для выбора эталона и строками для «Требуется». */
export interface CrimpLine extends CrimpedWires { height?: string | null; note?: string | null; gap?: string }
export function togetherOf(crimps: CrimpLine[]): NonNullable<PressRequired["together"]> {
  const text = (crimp: CrimpLine) => (crimp.height ? heightText(crimp.height, crimp.note) : `нормы нет: ${crimp.gap || "в карте не задана"}`);
  const heights = new Map(crimps.map((crimp) => [crimps.length > 1 ? `${crimp.section || crimp.wire || EMPTY} — ${text(crimp)}` : text(crimp), !crimp.height]));
  return { crimps: crimps.map(({ wire, section }) => ({ wire, section })), wire: setupWire(crimps), reason: crimps.some((crimp) => !crimp.height), heights: [...heights].map(([line, none]) => ({ text: line, none })) };
}

/** Операция `position` документа ЭТК → требуемое прессу; null — операции нет или в ней нет записей обжима. */
export function etkPressRequired(document: Record<string, unknown> | null | undefined, position: number): PressRequired | null {
  const operation = etkDocOperations(document ?? null).find((item) => item.position === position) as { fields?: unknown } | undefined;
  const entries = operation ? etkCrimpEnds((operation.fields ?? {}) as Record<string, unknown>) : [];
  if (!entries.length) return null;
  const bySection = (pick: (entry: typeof entries[number]) => string | undefined) => {
    const values = distinct(entries.map(pick));
    // Провод без нормы (`gap`) рядом с проводом с нормой: высота — по сечениям, а не одна на операцию.
    const partly = values.length === 1 && entries.some((entry) => entry.gap && !pick(entry)?.trim());
    if (values.length < 2 && !partly) return values[0] ?? "";
    return entries.map((entry) => `${entry.section || entry.wire || EMPTY}: ${pick(entry)?.trim() || EMPTY}`).join("; ");
  };
  // Высота вне таблицы производителя — с пометкой; у разных высот по сечениям — с сечением.
  const perSection = distinct(entries.map((entry) => entry.crimpHeight)).length > 1;
  const crimpNote = distinct(entries.filter((entry) => entry.crimpHeightNote).map((entry) => perSection
    ? `${entry.section || entry.wire || EMPTY} — ${entry.crimpHeightNote}` : entry.crimpHeightNote)).join("; ");
  return {
    terminal: distinct(entries.map((entry) => entry.art)).join(", "),
    wire: distinct(entries.map((entry) => wiresTogether(entry.wire ?? "", entry.section ?? "") || (entry.section && !(entry.wire ?? "").includes(entry.section)
      ? [entry.wire, sectionWithUnit(entry.section)].filter(Boolean).join(" ") : entry.wire))).join(", "),
    sections: distinct(entries.map((entry) => entry.section)),
    applicator: bySection((entry) => entry.applicator),
    crimpHeight: bySection((entry) => (entry.crimpHeight ? crimpText(entry.crimpHeight) : "")),
    ...(crimpNote ? { crimpNote } : {}),
    ...(entries.some((entry) => sharedContact(entry.section ?? "")) ? { together: togetherOf(entries.map((entry) => (
      { wire: entry.wire, section: entry.section, height: entry.crimpHeight ? crimpText(entry.crimpHeight) : "", note: entry.crimpHeightNote, gap: entry.gap }))) } : {}),
  };
}

/** Заглушка пульта пресса вместо провода: «A» или пусто — это не провод. */
const stubWire = (text: string | null | undefined) => !(text ?? "").trim() || /^A$/i.test((text ?? "").trim());


/** Одно из перечисленных («A, B» / «A; B» / «S5/M5/A2») совпадает со значением пресса; без требования — не сравнивается. */
/** Аппликатор: любой код списка ЭТК («S5/M5/A2»), набранная кириллицей «С5» — это S5. */
function sameApplicator(required: string, live: string | null): boolean | null {
  if (!required || !live || required.includes(":")) return null;
  return applicatorCodes(required).has(applicatorKey(live));
}

function sameName(required: string, live: string | null): boolean | null {
  if (!required || !live || required.includes(":")) return null;
  return nameCodes(required).has(plainKey(live));
}

const decimal = (text: string) => Number(text.replace(",", "."));

/** Высота в норме: «1,10–1,20», «1,15 ± 0,05»; одно число «1,15» — только с допуском (`tolerance`, допуск пресса), без
 *  допуска не сравнивается; другой вид (по сечениям) — тоже. Разбор допуска — общий (`setupTolerance.ts`), как у сервера. */
export function heightFits(required: string, live: number | null, tolerance: number | null = null): boolean | null {
  const bounds = heightBounds(required, tolerance);
  if (!bounds || live === null) return null;
  return inBounds(live, bounds[0], bounds[1]);
}

const EPS = MARGIN;

/** Допуск высоты числами — общий разбор `toleranceBounds` (дефис, короткое и длинное тире, «±»; одно число — только с
 *  допуском пресса); другой вид (по сечениям) — null. */
const heightBounds = (required: string, tolerance: number | null = null) => toleranceBounds(required, tolerance);

const plural = (count: number) => count % 10 === 1 && count % 100 !== 11 ? "параметр"
  : count % 10 >= 2 && count % 10 <= 4 && (count % 100 < 12 || count % 100 > 14) ? "параметра" : "параметров";

/** Миллиметры пресса: два знака, третий — только когда он есть («2,58», «2,583»), как требуемое в ЭТК. */
const mm3 = (value: number) => formatNumber(value, { digits: 3, minDigits: 2 });

/** Строка таблицы: `id` — что это на прессе и в ЭТК; `key` — ключ записи (параметр модели наладки, без модели —
 *  подпись с единицей; «contact»/«wire» — клемма и провод записи). */
interface PressRow { id: string; key: string; label: string; unit: string; numeric: boolean }

const PRESS_ROWS: PressRow[] = [
  { id: "applicator", key: "applicator", label: "Аппликатор", unit: "", numeric: false },
  { id: "crimp_height_mm", key: "crimp_height_mm", label: "Высота обжима жилы", unit: "мм", numeric: true },
  { id: "ins_crimp_height_mm", key: "ins_crimp_height_mm", label: "Высота обжима изоляции", unit: "мм", numeric: true },
  { id: "force_window", key: "force_window", label: "Окно усилия обжима", unit: "Н", numeric: true },
  { id: "program", key: "program", label: "Программа пресса", unit: "", numeric: false },
];
const IDENTITY_ROWS: PressRow[] = [
  { id: "contact", key: "contact", label: "Клемма", unit: "", numeric: false },
  { id: "wire", key: "wire", label: "Провод", unit: "", numeric: false },
];

/** Данные наладки станка: загрузка и перезагрузка после записи (их читают и «Наладка», и «Журнал»). */
export function usePressSetup(inventory: string) {
  const [setup, setSetup] = useState<UnitSetup | null>(null);
  const [error, setError] = useState("");
  const reload = useCallback(async () => {
    try { setSetup(await machinesApi.setup(inventory)); setError(""); }
    catch (reason) { setError(failureText(reason, "Не удалось загрузить наладку пресса")); }
  }, [inventory]);
  useEffect(() => { void reload(); }, [reload]);
  return { setup, error, reload };
}

type Choice = string; // `task:<id>` · «instruction» · «manual»
const MANUAL = "manual", INSTRUCTION = "instruction";

type Reference = UnitSetup["references"][number];

/** Размер провода целыми токенами: «AWG22» / «22 AWG» → `awg22`; сечение — числом («0,35» и «0.350» → `mm0.35`),
 *  у «2х0,5» — сечение жилы `mm0.5`. «1» не совпадает с «1,5», «0,5» — с «10,5». */
export function wireTokens(text: string): Set<string> {
  const tokens = new Set<string>();
  let rest = text.replace(/(?:\bAWG\s*(\d+)|(\d+)\s*AWG)\b/gi, (_, a, b) => { tokens.add(`awg${Number(a ?? b)}`); return " "; });
  rest = rest.replace(/\d+\s*[хx×*]\s*(\d+(?:[.,]\d+)?)/gi, (_, size) => { tokens.add(`mm${Number(size.replace(",", "."))}`); return " "; });
  for (const number of rest.match(/\d+(?:[.,]\d+)?/g) ?? []) tokens.add(`mm${Number(number.replace(",", "."))}`);
  return tokens;
}

/** Эталоны клеммы, подходящие по проводу (сечение из ЭТК, провод ЭТК или пресса) и аппликатору, когда они известны.
 *  Провод без размера (метка пресса «A») сравнивается целиком. Это выбор для одного провода в контакте: эталон, записанный для
 *  нескольких вместе («2×НВ4 0,5»), ему не предлагается; их самих выбирает `etalonsTogether`. */
export function referenceCandidates(references: Reference[], contact: string, wires: string[], applicator: string): Reference[] {
  const key = plainKey(contact);
  if (!key) return [];
  const sizes = new Set(wires.flatMap((wire) => [...wireTokens(wire)]));
  const wireKeys = wires.map(plainKey).filter(Boolean);
  const wireFits = (wire: string) => sizes.size ? [...wireTokens(wire)].some((token) => sizes.has(token)) : wireKeys.includes(plainKey(wire));
  const wanted = plainKey(applicator);
  return references.filter((item) => plainKey(item.contact) === key)
    .filter((item) => !wireKeys.length || (wireFits(item.wire) && !recordedTogether(item, wires)))
    .filter((item) => !wanted || !item.values.applicator || applicatorCodes(applicator).has(applicatorKey(item.values.applicator)))
    .sort((a, b) => b.created_at.localeCompare(a.created_at));
}

const referenceLabel = (item: Reference) => [formatMoment(item.created_at).slice(0, 5), item.wire, item.values.applicator].filter(Boolean).join(" · ");

interface EtkSource { taskId: string; operationId: string; position: number }
type EtkState = { key: string; done: boolean; required: PressRequired | null; error: string } | null;

/** Что наладка говорит строке состояния карточки: что не так (в заголовок после «Готов ·») и что делать (справа). */
export interface SetupHint { note: string; hint: string }

const SHORT_LABEL: Record<string, string> = { crimp_height_mm: "высота жилы", ins_crimp_height_mm: "высота изоляции" };

const hhmm = (value: string | null | undefined) => (value ? formatMoment(value).slice(-5) : "");
const deviation = (value: number) => formatNumber(value, { digits: 3, minDigits: 2 });
const needSource = (from: string) => (from === "ЭТК" ? "из ЭТК" : from.replace(/^эталон/, "из эталона"));
/** Проверяемые наладкой строки: только то, что можно сравнить с ЭТК. */
const COMPARABLE = ["contact", "applicator", "crimp_height_mm"];
const NOT_SET = "не задан на пульте";

/** `neutral` — the note is a plain difference (the ETK sets no tolerance), never an amber «вне допуска». */
interface PressValue { shown: string; raw: string; fits: boolean | null; muted?: boolean; note?: string; neutral?: boolean }

export function Ob099Setup({ inventory, live, fresh, canWrite = false, incoming, setup, error: loadError, reload, onHint, queue = null,
  queueError = "", seenAt = null }: {
  inventory: string; live: Ob099Live | null; fresh: boolean; canWrite?: boolean; incoming?: MachineTaskContext;
  setup: UnitSetup | null; error: string; reload: () => Promise<void>; onHint?: (hint: SetupHint) => void;
  /** Очередь пресса (`machine-queue`); null — ещё не загружена. */
  queue?: MachineQueue | null; queueError?: string;
  /** Когда пресс отвечал в последний раз (ISO): подпись столбца «На прессе», пока он не на связи. */
  seenAt?: string | null;
}) {
  const [choice, setChoice] = useState<Choice | null>(null);
  const [values, setValues] = useState<Record<string, string>>({});
  // null — поле не трогали: причина подставляется из выбранной строки очереди.
  const [reason, setReason] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ tone: "ok" | "danger"; text: string } | null>(null);
  const [etk, setEtk] = useState<EtkState>(null);
  const [picked, setPicked] = useState("");
  const [confirming, setConfirming] = useState(false);
  // «Подтвердить, как есть» always needs its own reason: a task or a queue row gives none (review 09.12).
  const [asIsReason, setAsIsReason] = useState("");
  // A second click while the first request is pending: `busy` is not rendered yet, the ref stops it at once.
  const sending = useRef(false);

  const queueRows = queue?.rows ?? [];
  const unnamed = queue?.unnamed_crimps ?? [];
  const incomingKey = incoming ? `${incoming.taskId}:${incoming.operationId}:${incoming.action.etk_position}` : "";
  const incomingTask = incoming ? setup?.open_tasks.find((item) => item.source && rowKeyOf(item.source) === incomingKey) : undefined;
  const incomingInQueue = queueRows.some((item) => item.key === incomingKey);
  const options = setup ? pressOptions({ rows: queueRows, tasks: setup.open_tasks, live, fresh,
    instruction: incoming && !incomingTask && !incomingInQueue ? { position: incoming.action.etk_position } : null }) : [];
  const chosen = ((): Choice => {
    if (!setup) return "";
    if (choice && options.some((item) => item.value === choice)) return choice;
    if (incoming) return incomingTask ? `task:${incomingTask.id}` : incomingInQueue ? `row:${incomingKey}` : INSTRUCTION;
    const mine = setup.open_tasks.find((item) => item.mine && item.can_confirm) ?? setup.open_tasks.find((item) => item.can_confirm);
    // No job chosen by anyone: «Без задания» — never a queue row the press may not be on (the row order is by project).
    return mine ? `task:${mine.id}` : MANUAL;
  })();
  const option = options.find((item) => item.value === chosen);
  const task = option?.task ?? null;
  const row = option?.row ?? null;
  const rowPosition = row ? Number(row.etk_position) : Number.NaN;
  const source: EtkSource | null = task?.source ? { taskId: task.source.task_id, operationId: task.source.operation_id, position: task.source.etk_position }
    : row && Number.isFinite(rowPosition) ? { taskId: row.task_id, operationId: row.operation_id, position: rowPosition }
      : chosen === INSTRUCTION && incoming ? { taskId: incoming.taskId, operationId: incoming.operationId, position: incoming.action.etk_position } : null;
  const sourceKey = source ? `${source.taskId}:${source.operationId}:${source.position}` : "";
  useEffect(() => {
    if (!source) { setEtk(null); return; }
    let alive = true;
    setEtk({ key: sourceKey, done: false, required: null, error: "" });
    productionApi.operationEtk(source.taskId, source.operationId)
      .then((answer) => { if (alive) setEtk({ key: sourceKey, done: true, required: etkPressRequired(answer.card.document, source.position), error: "" }); })
      .catch((reason) => { if (alive) setEtk({ key: sourceKey, done: true, required: null, error: failureText(reason, "ЭТК задания недоступна") }); });
    return () => { alive = false; };
    // The key names the source; the object itself is rebuilt on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sourceKey]);
  const required = etk?.key === sourceKey ? etk.required : null;
  const etkLoading = Boolean(source) && !(etk?.key === sourceKey && etk.done);

  const model = setup?.parameters ?? [];
  const rows: PressRow[] = model.length
    ? model.map((item) => ({ id: item.key, key: item.key, label: item.label, unit: item.unit, numeric: Boolean(item.unit) }))
    : PRESS_ROWS.map((item) => ({ ...item, key: item.unit ? `${item.label}, ${item.unit}` : item.label }));
  const configuration = setup?.configuration ?? null;
  const running = fresh && live?.state.text === "Работа";

  /** Что прочитано с пресса: показ (с единицами), сырое значение для «Настроено» и сравнение с требуемым (только на связи). */
  const pressValue = (key: string): PressValue | null => {
    if (!live) return null;
    const text = (value: string | null, stub = false) => (value && !stub ? { shown: value, raw: value }
      : { shown: NOT_SET, raw: "", muted: true });
    const compared = (fits: boolean | null) => (fresh ? fits : null);
    switch (key) {
      case "contact": return { ...text(live.job.terminal), fits: compared(sameName(required?.terminal ?? "", live.job.terminal)) };
      case "wire": return { ...text(live.job.wire, stubWire(live.job.wire)), fits: null };
      case "applicator": return { ...text(live.job.applicator), fits: compared(sameApplicator(requiredOf("applicator").value, live.job.applicator)) };
      case "program": return { ...text(live.job.product), fits: null };
      case "crimp_height_mm": {
        const height = live.crimp.height_mm;
        if (height === null) return { shown: EMPTY, raw: "", fits: null, muted: true };
        const need = requiredOf(key).value;
        // ✓ / «вне допуска» only against the ETK's own tolerance: a single number («1,15») borrowing the press's
        // tolerance would let the press approve itself (set ±0,50 on the panel and 1,60 passes).
        const fits = compared(heightFits(need, height));
        const bounds = heightBounds(need);
        const nominal = !bounds && /^\d+(?:[.,]\d+)?$/.test(need.replace(/\s*мм\s*$/, "").trim()) ? decimal(need.replace(/\s*мм\s*$/, "")) : null;
        const note = fits === false && bounds
          ? height > bounds[1] ? `выше допуска на ${deviation(height - bounds[1])} мм` : `ниже допуска на ${deviation(bounds[0] - height)} мм`
          : nominal !== null && fresh ? `${Math.abs(height - nominal) < EPS ? "как в ЭТК" : `${height > nominal ? "+" : "−"}${deviation(Math.abs(height - nominal))} мм от ЭТК`} · ЭТК допуск не задаёт`
            : undefined;
        return { shown: `${mm3(height)} мм`, raw: mm3(height), fits, note, neutral: nominal !== null };
      }
      default: return { shown: "пресс не сообщает", raw: "", fits: null, muted: true };
    }
  };

  // Эталон той же клеммы, провода и аппликатора: требуемое, когда в ЭТК его нет или наладка без задания. Несколько
  // подходящих — не выбираем молча: «Несколько эталонов — выберите».
  const contactNow = values.contact ?? (required?.terminal || (fresh ? live?.job.terminal : "") || configuration?.contact || "");
  const liveWire = fresh && !stubWire(live?.job.wire) ? live?.job.wire ?? "" : "", liveApplicator = fresh ? live?.job.applicator ?? "" : "";
  const wiresNow = useMemo(() => values.wire ? [values.wire] : required ? [...required.sections, required.wire].filter(Boolean)
    : liveWire ? [liveWire] : [], [values.wire, required, liveWire]);
  const applicatorNow = values.applicator ?? (required?.applicator && !/[;:]/.test(required.applicator) ? required.applicator : liveApplicator);
  // Несколько проводов в контакте — только эталон, записанный для них же вместе; за операцию, где рядом есть и другой провод, сам он не берётся. ЭТК прочитана — о них говорит только она; нет её —
  // имя, которое набрали или показывает пресс.
  const together = useMemo(() => etalonsTogether(etalonsOf(setup?.references ?? [], contactNow, applicatorNow),
    required ? required.together?.crimps ?? [] : wiresNow.map((section) => ({ section }))), [setup, contactNow, wiresNow, applicatorNow, required]);
  const candidates = useMemo(() => together?.offered ?? referenceCandidates(setup?.references ?? [], contactNow, wiresNow, applicatorNow),
    [together, setup, contactNow, wiresNow, applicatorNow]);
  // A single candidate is taken by itself only when the wire is known; with no wire any эталон of the terminal fits,
  // so the наладчик picks one (an эталон of another wire would give a false «вне допуска»).
  const auto = candidates.length === 1 && (together ? together.whole : wiresNow.length > 0);
  const reference = auto ? candidates[0] : candidates.find((item) => item.id === picked) ?? null;
  const choose = candidates.length > (auto ? 1 : 0) && !reference;
  function requiredOf(key: string): { value: string; from: string } {
    const fromEtk = key === "contact" ? required?.terminal : key === "wire" ? required?.wire
      : key === "applicator" ? required?.applicator : key === "crimp_height_mm" ? required?.crimpHeight : "";
    if (fromEtk) return { value: fromEtk, from: "ЭТК" };
    const stored = reference && key !== "contact" ? key === "wire" ? reference.wire : reference.values[key] : "";
    const numeric = rows.some((item) => item.id === key && item.numeric);
    return stored ? { value: numeric ? stored.replace(".", ",") : stored, from: `эталон ${formatMoment(reference!.created_at).slice(0, 5)}` }
      : { value: "", from: "" };
  }

  /** Пометка требуемой высоты, когда она не из таблицы производителя: рядом с числом — и в строке таблицы, и в подсказке, и в журнале. */
  const markOf = (item: PressRow) => (item.id === "crimp_height_mm" && requiredOf(item.id).from === "ЭТК" ? required?.crimpNote ?? "" : "");
  const recorded = (item: PressRow) => (item.key === "contact" ? configuration?.contact : item.key === "wire" ? configuration?.wire
    : configuration?.values[item.key]) ?? "";
  /** «Настроено»: введённое; пресс работает — записанное в ERP; пресс не на связи — пусто (устаревшие слова не подставляем);
   *  иначе с пресса (свежее и не расходится с требуемым), иначе одно число/имя из требуемого, иначе как было записано.
   *  Пресс расходится с требуемым — пусто: наладчик вводит, что выставил. */
  const draftOf = (item: PressRow): { value: string; from: string } => {
    if (values[item.key] !== undefined) return { value: values[item.key], from: "" };
    if (running) {
      const stored = recorded(item);
      return stored ? { value: item.numeric ? stored.replace(".", ",") : stored, from: `записано ${hhmm(configuration?.set_at)}` } : { value: "", from: "" };
    }
    if (!fresh) return { value: "", from: "" };
    // Провода одного контакта называет карта («2×НВ4 0,5»), а не пульт и не прежняя наладка: иначе их высота ушла бы в журнал под чужим именем. Обжимы с разными проводами — имя пишет наладчик.
    if (item.id === "wire" && required?.together) return { value: required.together.wire, from: required.together.wire ? needSource("ЭТК") : "" };
    const press = pressValue(item.id);
    if (press?.fits === false) return { value: "", from: "" };
    if (press?.raw) return { value: press.raw, from: "с пресса" };
    const need = requiredOf(item.id);
    if (need.value && (item.numeric ? /^\d+(?:,\d+)?$/.test(need.value) : !/[,;:]/.test(need.value))) return { value: need.value, from: [needSource(need.from).replace(/^из эталона.*/, "из эталона"), markWord(markOf(item))].filter(Boolean).join(" · ") };
    const before = recorded(item);
    return before ? { value: item.numeric ? before.replace(".", ",") : before, from: "как записано" } : { value: "", from: "" };
  };

  const allRows = [...IDENTITY_ROWS, ...rows];
  const differsRows = allRows.filter((item) => pressValue(item.id)?.fits === false);
  /** «Настроено» не как требуется (там, где это можно сравнить). */
  const draftFits = (item: PressRow): boolean | null => {
    const value = draftOf(item).value.trim(), need = requiredOf(item.id).value;
    if (!value || !need) return null;
    if (item.id === "crimp_height_mm") return heightFits(need, decimal(value));
    return item.id === "contact" ? sameName(need, value) : item.id === "applicator" ? sameApplicator(need, value) : null;
  };
  /** «Как есть»: строка, где пресс расходится с требуемым, а «Настроено» пусто, — записывается значение пресса. */
  const asIs = (item: PressRow) => {
    const press = fresh ? pressValue(item.id) : null;
    return press?.fits === false && !draftOf(item).value.trim() ? press.raw.trim() : "";
  };
  /** ЭТК требует одно значение (клемма, аппликатор, высота числом или с допуском), а «Настроено» пусто и «как есть» с
   *  пресса его не подставит — «не записано»: это отличие, запись идёт через «как есть» (сервер считает так же). */
  const notRecorded = (item: PressRow) => {
    const need = requiredOf(item.id);
    if (!COMPARABLE.includes(item.id) || need.from !== "ЭТК" || !need.value || /[;:]/.test(need.value)) return false;
    if (item.id === "crimp_height_mm" && !heightBounds(need.value) && !/^\d+(?:[.,]\d+)?$/.test(need.value.replace(/\s*мм\s*$/, "").trim())) return false;
    return !draftOf(item).value.trim() && !asIs(item);
  };
  const mismatchedRows = allRows.filter((item) => pressValue(item.id)?.fits === false || draftFits(item) === false || notRecorded(item));
  const mismatched = mismatchedRows.map((item) => item.label);
  // The dialog lists the differences; with none left it closes by itself.
  useEffect(() => { if (!mismatched.length) setConfirming(false); }, [mismatched.length]);
  const byTask = Boolean(task);
  const defaultReason = row && !task ? `по заданию ${row.task_number} · операция ЭТК ${row.etk_position}` : "";
  const reasonText = reason ?? defaultReason;
  const draft = Object.fromEntries(rows.map((item) => [item.key, draftOf(item).value.trim()]).filter(([, text]) => text));
  const contact = draftOf(IDENTITY_ROWS[0]).value.trim(), wire = draftOf(IDENTITY_ROWS[1]).value.trim();
  const why = !setup ? "" : !canWrite ? "Нет права записывать наладку"
    : task && !task.can_confirm ? "Задание наладки назначено другому наладчику"
      : running ? "Пока пресс обжимает, наладку не меняют"
        : !Object.keys(draft).length ? (fresh ? "Заполните «Настроено»" : "Нет связи — введите «Настроено» с пульта пресса")
          : !byTask && !reasonText.trim() ? "Укажите причину наладки без задания" : "";

  const action = byTask ? "Подтвердить наладку" : "Записать наладку";
  const shortOf = (item: PressRow) => SHORT_LABEL[item.id] ?? item.label.toLocaleLowerCase("ru");
  /** Что выставить: «2,50 мм» из «2,50 ± 0,05», диапазон и имена — как в требуемом. */
  const target = (item: PressRow, labeled: boolean) => {  // высота — со своей пометкой: подсказка стоит вверху карточки, отдельно от таблицы
    const need = requiredOf(item.id).value;
    const nominal = /^(\d+(?:[.,]\d+)?)\s*±/.exec(need)?.[1] ?? need;
    return `${labeled ? `${shortOf(item)} ` : ""}${withMark(`${nominal}${item.unit && /\d$/.test(nominal) ? ` ${item.unit}` : ""}`, markOf(item))}`;
  };
  /** Под «Требуется»: откуда значение и допуск словами — свой допуск ЭТК, а у одного числа — допуск пресса. */
  function needWords(item: PressRow): string {
    const need = requiredOf(item.id);
    const own = item.id === "crimp_height_mm" ? heightBounds(need.value) : null;
    const borrowed = item.id === "crimp_height_mm" && !own ? heightBounds(need.value, live?.crimp.tolerance_mm ?? null) : null;
    const words = own && !/^\d+(?:[.,]\d+)?\s*[–—-]\s*\d/.test(need.value) ? `допуск ${deviation(own[0])}–${deviation(own[1])}`
      : borrowed ? `допуск пресса ${deviation(borrowed[0])}–${deviation(borrowed[1])}` : "";
    return [need.from ? needSource(need.from) : "", markOf(item), words].filter(Boolean).join(" · ");
  }
  /** Что уходит в журнал при «как есть»: по каждому параметру не как требуется — требуемое с источником и допуском,
   *  что показывал пресс (или «нет связи»), что записано. */
  const deviations = () => mismatchedRows.map((item) => {
    const need = requiredOf(item.id), words = needWords(item), press = pressValue(item.id);
    const recorded = item.id === "contact" ? contact || asIs(item) : item.id === "wire" ? wire || asIs(item) : draftOf(item).value.trim() || asIs(item);
    return { parameter: item.label, required: withMark(`${need.value}${item.unit && /\d$/.test(need.value) ? ` ${item.unit}` : ""}`, words),
      on_machine: !press ? "пресс не ответил" : fresh ? press.shown : `${press.shown} (нет связи)`, recorded };
  });
  const note = !setup || !live || !differsRows.length ? ""
    : `${differsRows.map(shortOf).join(", ")} не ${differsRows.every((item) => requiredOf(item.id).from === "ЭТК") ? "по ЭТК" : "как требуется"}`;
  // Нормы нет, эталона этих проводов тоже — сверять высоту не с чем: её находят по образцам.
  const compare = required?.together?.reason && together?.missing ? "Наладьте по пробным образцам" : "";
  const hint = !setup || !live ? "" : differsRows.length === 1 ? `Выставьте ${target(differsRows[0], false)} на пульте и нажмите «${action}»`
    : differsRows.length ? `Выставьте на пульте: ${differsRows.map((item) => target(item, true)).join(", ")} — и нажмите «${action}»`
      : byTask && task?.can_confirm ? `${compare || "Сверьте пресс с ЭТК"} и нажмите «Подтвердить наладку»`
        // «Без задания» with nothing typed: no setup is wanted — the strip says the press is ready, not «укажите причину».
        : !byTask && !running && reasonText.trim() ? `${compare || "Сверьте значения"} и нажмите «Записать наладку»` : "";
  useEffect(() => { onHint?.({ note, hint }); }, [note, hint, onHint]);

  /** First press with differences — a confirmation listing them; «Подтвердить, как есть» records. */
  function press() {
    if (!setup || busy || sending.current || why) return;
    if (mismatched.length && !confirming) { setConfirming(true); return; }
    void save(false);
  }

  async function save(confirmedAsIs: boolean) {
    if (!setup || sending.current || why) return;
    sending.current = true;
    setBusy(true); setResult(null); setConfirming(false);
    try {
      const answer = await machinesApi.configure(inventory, {
        expected_version: setup.configuration?.version ?? 0, task_id: task ? task.id : null,
        ...(task ? { task_version: task.version } : {}), reason: reasonText.trim(),
        ...(confirmedAsIs ? {
          as_is: true, as_is_reason: asIsReason.trim(), deviations: deviations(),
          values: { ...draft, ...Object.fromEntries(rows.map((item) => [item.key, asIs(item)]).filter(([, text]) => text)) },
          wire: wire || asIs(IDENTITY_ROWS[1]), contact: contact || asIs(IDENTITY_ROWS[0]),
        } : { values: draft, wire, contact }) });
      const at = formatServerClock(shopNow());
      setResult({ tone: "ok", text: `Записано в ERP ${at}${answer.task_status === "Ready" ? " · задание наладки готово" : ""}` });
      setValues({}); setReason(null); setChoice(null); setPicked(""); setAsIsReason("");
      await reload();
    } catch (reason) { setResult({ tone: "danger", text: `Отказ: ${failureText(reason, "не удалось записать наладку")}` }); }
    finally { sending.current = false; setBusy(false); }
  }

  if (!setup) return <section className="ob099-sec" aria-label="Наладка пресса">
    {loadError ? <p className="error-banner" role="alert">{loadError}</p> : <p className="empty">Загрузка наладки…</p>}
  </section>;

  const pick = (value: Choice) => { setChoice(value); setValues({}); setResult(null); setReason(null); setConfirming(false); setAsIsReason(""); };
  const showPress = Boolean(live);
  const plc = live && fresh ? { set: live.counters.batch_set, done: live.counters.batch_done } : null;
  const cell = (item: PressRow) => {
    const own = draftOf(item), need = requiredOf(item.id).value;
    const wrong = pressValue(item.id)?.fits === false && !own.value;
    return <td><span className="ob099-set">
      <input name={`press_${item.key}`} autoComplete="off" spellCheck={false} aria-label={`${item.label}, настроено`}
        className={`${item.numeric ? "num tnum" : "txt"}${(own.value || need).length > 7 ? " rng" : ""}${wrong ? " need" : ""}`} placeholder={markOf(item) || needHeights(item) ? "" : need || (item.id === "program" ? "№ программы" : "")} value={own.value}
        disabled={!canWrite || busy || running} inputMode={item.numeric ? "decimal" : "text"}
        onChange={(event) => { setValues({ ...values, [item.key]: event.target.value }); setConfirming(false); }} />
      {item.unit && <span className="u">{item.unit}</span>}
      {notRecorded(item) && !running ? <span className="from miss">{fresh ? "не записано" : "не записано — введите с пульта"}</span>
        : <span className="from">{own.value ? own.from : !fresh && !running ? "введите с пульта" : ""}</span>}
    </span></td>;
  };
  /** Несколько проводов в контакте: высота каждой записи со своей пометкой, а где нормы нет — причина; число эталона этих же проводов стоит над ней. */
  function needHeights(item: PressRow): NonNullable<PressRequired["together"]>["heights"] | null {
    const own = item.id === "crimp_height_mm" ? required?.together : null;
    return own && (own.reason || own.crimps.length > 1) ? own.heights : null;
  }
  const line = (item: PressRow, extra?: string) => {
    const need = requiredOf(item.id), pressNow = pressValue(item.id), src = needWords(item);
    const heights = needHeights(item);
    // Эталон одного из контактов операции выбрал наладчик: его высота — с проводами, для которых он записан.
    const chosenOwn = heights && need.from === "ЭТК" ? reference?.values[item.id] : "";
    const [figure, whose] = chosenOwn ? [chosenOwn.replace(".", ","), `эталон ${referenceLabel(reference!)}`] : need.from === "ЭТК" ? ["", ""] : [need.value, src];
    return <tr key={item.key} className={pressNow?.fits === false ? "is-diff" : ""}>
      <th scope="row">{item.label}{extra && <small>{extra}</small>}</th>
      <td>{heights ? <>{figure && <><span className="ob099-val tnum">{figure}</span><span className="ob099-src">{unbroken(whose)}</span></>}
          {heights.map(({ text, none }) => <span className={`ob099-src${none ? " is-none" : ""}`} key={text}>{unbroken(text)}</span>)}</>
        : need.value ? <><span className="ob099-val tnum">{need.value}</span>{src && <span className="ob099-src">{unbroken(src)}</span>}</>
          : <span className="machine-muted">{etkLoading && item.id !== "program" ? "…" : EMPTY}</span>}</td>
      {showPress && <td className={`ob099-live${pressNow?.muted ? " no" : ""}`}>
        <span className={`machine-mono${fresh ? "" : " machine-muted"}${pressNow?.fits === false ? " bad" : ""}`}>{pressNow?.shown ?? EMPTY}</span>
        {pressNow?.fits === true && <span className="ob099-ok" aria-label="как требуется"> ✓</span>}
        {pressNow?.note && <span className={`ob099-src${pressNow.neutral ? "" : " need-note"}`}>{pressNow.note}</span>}
      </td>}
      {cell(item)}
    </tr>;
  };
  const limits = live && live.crimp.height_min_mm !== null && live.crimp.height_max_mm !== null
    ? `пределы пресса ${mm3(live.crimp.height_min_mm)}–${mm3(live.crimp.height_max_mm)} мм` : "";
  const reasonField = !byTask ? <div className="ob099-reason">
    <label><span>Причина</span>
      <input name="press_reason" autoComplete="off" value={reasonText} maxLength={500} disabled={!canWrite || busy}
        className={reasonText.trim() ? "" : "need"}
        placeholder={chosen === INSTRUCTION ? "например, обжим по инструкции" : "например, смена аппликатора, проба на образцах"}
        onChange={(event) => setReason(event.target.value)} /></label>
  </div> : null;

  // Сколько из проверяемых строк (клемма, аппликатор, высота жилы) пресс держит как требуется.
  const compared = COMPARABLE.map((id) => pressValue(id)?.fits).filter((fits): fits is boolean => typeof fits === "boolean");
  const sum = compared.length ? `${compared.filter(Boolean).length} из ${compared.length} проверяемых как требуется` : "";
  const subject = row ? <>По заданию <b>{[row.task_number, row.item].filter(Boolean).join(" · ")}</b></>
    : task ? <>По заданию <b>{task.operation}</b></>
      : chosen === INSTRUCTION && incoming ? <>По операции <b>ЭТК {incoming.action.etk_position}</b></> : <>Без задания</>;
  const height = live?.crimp.height_mm;
  const diffWords = differsRows.map((item) => item.id === "crimp_height_mm" && height !== null && height !== undefined
    ? `Высота жилы ${mm3(height)} мм вне допуска`
    : `${item.label}: на прессе ${pressValue(item.id)?.raw || EMPTY}, нужно ${target(item, false) || EMPTY}`).join("; ");
  const message = result?.text ?? (why || (diffWords ? `${diffWords} — поправьте на пульте` : ""));
  const messageTone = result ? `tone-${result.tone}` : why ? "grey" : "amber";
  const by = setup.history[0]?.operation ? "по ЭТК" : "без задания";

  return <>
    <section className="ob099-sec" aria-label="Что обжимаем">
      <div className="ob099-head"><h3>Что обжимаем</h3>
        <span className="machine-muted">операции опрессовки из ЭТК запущенных заданий</span></div>
      {queueError && <p className="warning-inline">Очередь пресса не загрузилась: {queueError}</p>}
      <Ob099Queue options={options} choice={chosen} onPick={pick} disabled={busy} plc={plc} reasonField={reasonField}
        empty={queue && !queueRows.length && !setup.open_tasks.length && !unnamed.length
          ? "Заданий на пресс нет: в запущенных заданиях нет операций опрессовки для этого пресса." : ""} />
      {unnamed.length > 0 && <p className="warning-inline ob099-unnamed">В ЭТК не указан пресс: {unnamed.map((item) =>
        `${[item.task_number, item.project, item.item].filter(Boolean).join(" · ")} · ЭТК ${item.etk_position}`).join("; ")} — в очередь пресса эти операции не попадают</p>}
      {(candidates.length > 1 || (candidates.length === 1 && !auto)) && <label className="machine-pick"><span>{!choose ? "Эталон" : candidates.length > 1 ? "Несколько эталонов — выберите" : together ? "Эталон не для всех проводов операции — выберите" : "Провод не известен — выберите эталон"}</span>
        <select name="press_reference" value={reference?.id ?? ""} disabled={busy} onChange={(event) => { setPicked(event.target.value); setConfirming(false); }}>
          <option value="">не брать эталон</option>
          {candidates.map((item) => <option key={item.id} value={item.id}>{referenceLabel(item)}</option>)}
        </select></label>}
      {together?.missing && <p className="warning-inline" role="status">{together.missing}</p>}
      {source && etk?.key === sourceKey && etk.error && <p className="warning-inline">ЭТК задания не прочитана: {etk.error}</p>}
      {source && etk?.key === sourceKey && !etk.error && !etk.required && !etkLoading
        && <p className="warning-inline">В операции ЭТК {source.position} нет клеммы и высоты обжима</p>}
    </section>

    <section className="ob099-sec" aria-label="Наладка пресса">
      <div className="ob099-head"><h3>Наладка</h3>
        <span className="machine-muted">{PRESS_READ_ONLY}</span>
        <span className="machine-muted">Аварийная остановка — кнопкой на прессе</span></div>
      <table className="ob099-params" aria-label="Параметры пресса">
        <thead><tr>
          <th scope="col">Параметр</th>
          <th scope="col">Требуется</th>
          {showPress && <th scope="col">На прессе · {fresh ? "сейчас" : seenAt ? formatMoment(seenAt) : "последние"}</th>}
          <th scope="col">Настроено</th>
        </tr></thead>
        <tbody>
          {IDENTITY_ROWS.map((item) => line(item))}
          {rows.map((item) => line(item, item.id === "crimp_height_mm" ? limits : undefined))}
        </tbody>
      </table>
      {configuration && <p className="machine-muted ob099-written">
        Записано в ERP: {configuration.set_by || EMPTY}{configuration.set_at ? `, ${formatMoment(configuration.set_at)}` : ""}</p>}
    </section>

    <div className="ob099-dock">
    {confirming && !why && <div className="warning-inline machine-setup-actions ob099-confirm" role="alertdialog" aria-label="Не как требуется">
      <span>Подтвердить, как есть: {mismatched.length} {plural(mismatched.length)} не как требуется — {mismatchedRows.map((item) => {
        const kept = asIs(item);
        return `${item.label.toLocaleLowerCase("ru")}${kept ? ` (запишется как на прессе: ${kept})` : notRecorded(item) ? " (не записано)" : ""}`;
      }).join(", ")}</span>
      <label className="ob099-asis"><span>Причина</span>
        <input name="press_as_is_reason" autoComplete="off" value={asIsReason} maxLength={500} disabled={busy}
          className={asIsReason.trim() ? "" : "need"} placeholder="почему принимаете не как требуется" aria-describedby="ob099-asis-why"
          onChange={(event) => setAsIsReason(event.target.value)} /></label>
      {!asIsReason.trim() && <span id="ob099-asis-why" className="machine-muted">без причины не записывается — она уйдёт в журнал наладки</span>}
      <button type="button" className="primary" disabled={busy || !asIsReason.trim()} onClick={() => void save(true)}>Подтвердить, как есть</button>
      <button type="button" className="secondary" disabled={busy} onClick={() => setConfirming(false)}>Отмена</button>
    </div>}
    {running ? <div className="ob099-act" aria-label="Команда наладки">
      <span className="res">{configuration ? `Наладка подтверждена ${hhmm(configuration.set_at)} · ${by}` : "Наладка в ERP не записана"}</span>
      <span className="sp" />
      <span className="why grey" role="status">{why}</span>
      <button type="button" className="secondary big" disabled>Изменить наладку</button>
    </div> : <div className="ob099-act" aria-label="Команда наладки">
      <span className="sum">{subject}{sum && fresh && <> · <span className="tnum">{sum}</span></>}</span>
      <span className="sp" />
      <span className={`why ${messageTone}`} role="status">{message}</span>
      <button type="button" className="primary big" disabled={busy || Boolean(why)} onClick={press}>{busy ? "Записываю…" : action}</button>
    </div>}
    </div>
  </>;
}
