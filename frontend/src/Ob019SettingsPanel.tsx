import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, failureText, productionApi } from "./api";
import { equipmentSetupApi } from "./equipmentSetupApi";
import { EMPTY, formatMoment, formatNumber } from "./format";
import {
  clock, commandResult, IDLE_STATES, machineControlApi, operatorText, resetCountersText, type MachineCommand, type MachineRun, type MachineRunState,
  type ConfirmedRunRequest, type MachineWindow, type RunRequest,
  type SettingField, type TransferChoice, type TransferPlan, type TransferRow, type WireChoice,
} from "./machineControlApi";
import { usePolled, type MachineTaskContext, type Ob019Live } from "./machinesApi";
import { PageWindow } from "./PageWindow";
import type { ManualJob } from "./manualJobsApi";
import { WorkJournal } from "./ManualJobsPage";
import { Ob019Correction } from "./Ob019Correction";
import { NEW_MANUAL, Ob019RunJob, manualKey } from "./Ob019RunJob";
import { Ob019Queue } from "./Ob019Queue";
import { Ob019Remember, Ob019WriteBar, type WriteChange, type WriteOutcome } from "./Ob019WriteBar";
import "./ob019Body.css";
import { MARK_KEYS, MARK_MODES, MarkText, latin, latinLength, markMode, modeValues, Ob019MarkingBlock, Ob019MarkingRow, planValues,
  TEXT_CHARS, type MarkMode } from "./Ob019MarkingBlock";
import { markCount, Ob019WireDrawing } from "./Ob019WireDrawing";
import { Ob019WirePicker } from "./Ob019WirePicker";

/** Live OB.019 setpoints, run previews and wire presets (owner's mockup 08.12.2026). Every edit — a field, a step, a
 * pull or marking mode, a picked ETK task or wire — is a local draft: yellow where it differs from the machine, listed
 * «было → станет» in the write bar. ONE «Записать в станок…» confirms the old → new list and sends everything in one
 * command: a picked job without a matching open run goes as a run (`POST /run` with values), otherwise as a batch write.
 * After the command the values are read back from the machine. «Запомнить для провода» is an explicit button.
 * Marking modes and texts follow the same staging path, including clearing old texts for a new unmarked job. A
 * standalone wire run needs a positive quantity and complete drawing geometry, without creating a manual-work record.
 * Quantities are logical pieces: the backend converts them to D22 = D649 + remaining and keeps each run's baseline.
 * New-batch confirmation captures the displayed run/state, then waits for the reset command's verified result before
 * clearing local selection. The PLC's cumulative counters are never cleared here.
 * Known auxiliary settings remain in inline collapsed groups; unknown registers are hidden and never written.
 * Successfully applied geometry and available speeds are saved per wire after a quiet period. */

const MODES: [string, string][] = [["0", "Пошаговый"], ["1", "Один цикл"], ["2", "Автомат"]];
/** Переключатель страницы пульта (бит 0 слова): сервер меняет только этот бит. */
const SWITCH: [string, string][] = [["1", "Вкл"], ["0", "Выкл"]];
/** Primary wire geometry shown on the drawing. */
const DRAWN = ["length_mm", "strip_front_mm", "pull_front_mm", "strip_back_mm", "pull_back_mm", "diameter_mm", "knife_back_mm"];
/** The drawing derives pull-off distances from the chosen mode. */
const PULL_OF: Record<string, string> = { strip_front_mm: "pull_front_mm", strip_back_mm: "pull_back_mm" };
export type PullMode = "full" | "half" | "none";
/** Режим по значениям станка; «own» — своё стягивание, не по правилу режима (правка зачистки его не трогает). */
export type PullState = PullMode | "own";
const PULL_MODES: [PullMode, string][] = [["full", "Полностью"], ["half", "Наполовину"], ["none", "Не стягивать"]];
/** Что хранит настройка провода (рецепт ОБ.019): всё с чертежа, кроме длины. */
const SPEED_KEYS = ["speed_feed", "speed_cutter", "speed_pipe", "speed_clamp_front", "speed_clamp_back",
  "speed_cut_slow", "speed_strip", "speed_out", "speed_film"];
const RECIPE_KEYS = [...DRAWN.filter((key) => key !== "length_mm"), ...SPEED_KEYS];
/** Шаг кнопок −/+: длина — 1 мм, нож — 0,01 мм, зачистка — 0,1 мм, штуки — 1. */
const STEPS: Record<string, number> = { length_mm: 1, diameter_mm: 0.01, knife_back_mm: 0.01 };
const OPEN = ["queued", "taken"];
const FAST_MS = 1000;
const IDLE_MS = 3000;
/** The machine queue is read again at least this often while the card is open (new cutting groups). */
const CHOICES_MS = 30000;
/** Выбор в списке пишется после паузы: стрелки по закрытому списку меняют значение на каждом шаге. */
export const SELECT_WAIT_MS = 800;
/** Запись, итога которой опрос так и не показал, перестаёт держать очередь (сервер: 10 с на взятие + 30 с на ответ). */
const IN_FLIGHT_MAX_MS = 45000;
/** How long a finished write may wait for the machine to show its values before «Записать» opens again. */
const SETTLE_MAX_MS = 15000;
/** Начало текста сервера «нельзя писать в этом состоянии» (machine_writes.idle_problem) — его заменяет одна причина. */
const STATE_PROBLEM = "Записывать можно, когда";
/** The server's refusal for a job whose «сделано» is unknown (workflows/machine_writes_api.COUNT_UNKNOWN). */
const COUNT_UNKNOWN = "Счёт станка неизвестен — введите тираж";
/** Full parameters without fresh machine data: one status line instead of empty rows. */
export const NO_DATA = "Нет связи со станком — параметры появятся, когда ERP получит данные";
/** То же, когда порт держит открытый на ПК пульт станка. */
export const PULT_NO_DATA = "Открыт пульт станка на ПК — параметры появятся, когда пульт закроют";
/** Состояния, когда станок в цикле (работает, пауза, пучок готов): правка — после остановки. */
const RUNNING_STATES = [103, 104, 106];
/** Стадии прогона, когда его опрашивают чаще. */
const RUN_FAST = ["writing", "running", "ready"];

type Tone = "ok" | "danger" | "warn" | "info";
type FieldStatus = { kind: "held" | "failed"; value: string; text?: string };
type PlanQuery = { group_id: string; length: string; wire?: undefined } | { wire: string; length: string; group_id?: undefined };
/** A proposed run waiting for explicit confirmation of its preview. */
type RunDue = { body: RunRequest; values: Record<string, string>; wire?: string;
  preview: TransferPlan | null; activeRunId: string | null; label?: string };

/** Число как на пульте станка, без единицы: мм — два знака, секунды — три. */
function bare(value: number, unit: string): string {
  const digits = unit === "мм" ? 2 : unit === "с" ? 3 : 0;
  return formatNumber(value, { digits, minDigits: digits });
}

function shown(field: SettingField): string {
  if (field.value === null || field.value === undefined) return EMPTY;
  if (field.kind === "mode") return field.text ?? String(field.value);
  if (typeof field.value === "boolean") return field.value ? "Вкл" : "Выкл";
  if (typeof field.value === "string") return field.value || EMPTY;
  const number = bare(field.value, field.unit);
  return field.unit ? `${number} ${field.unit}` : number;
}

/** Значение станка в поле ввода: «325,00», код режима, «1»/«0» переключателя; не прочитано — пусто. */
function liveText(field: SettingField | undefined): string {
  if (!field || !field.read || field.value === null || field.value === undefined) return "";
  if (field.kind === "mode") return String(field.value);
  if (typeof field.value === "boolean") return field.value ? "1" : "0";
  if (typeof field.value === "string") return field.value;
  return bare(field.value, field.unit).replace(/\s/g, "");
}

function decimal(text: string): number | null {
  const value = Number(text.replace(",", ".").replace(/\s/g, ""));
  return text.trim() && Number.isFinite(value) ? value : null;
}

const numeric = (field: SettingField) => field.kind !== "mode" && field.kind !== "bit0" && field.kind !== "text15";

const mm = (value: number) => value.toFixed(2).replace(".", ",");

const cents = (value: number) => Math.round(value * 100);

/** «Стягивание» тянет дальше зачистки на 2,00 мм (сервер: recipes.FULL_PULL_EXTRA), не больше слова ПЛК 655,35. */
export const FULL_PULL_EXTRA = 2;
const PLC_MAX_CENTS = 65535;

/** Стягивание для режима при этой зачистке: зачистка + 2,00 мм (до 655,35), половина или ноль. Счёт в сотых, половина
 *  округляется 0,005 вверх — как сервер (recipes.ob019_proposal, ROUND_HALF_UP). */
export function pullFor(mode: PullMode, strip: number): number {
  const strip100 = cents(strip);
  if (mode === "full") return Math.min(strip100 + FULL_PULL_EXTRA * 100, PLC_MAX_CENTS) / 100;
  return mode === "half" ? Math.floor((strip100 + 1) / 2) / 100 : 0;
}

/** Режим стягивания по значениям станка (владелец 19.11.2026): 0 — без; ровно половина зачистки — полу; зачистка + 2,00
 *  или не меньше зачистки — стягивание; иначе своё значение («own»). */
export function pullMode(strip: number | null, pull: number | null): PullState | null {
  if (pull === null) return null;
  const pull100 = cents(pull);
  if (pull100 === 0) return "none";
  if (strip === null) return "own";
  if (pull100 === cents(pullFor("half", strip))) return "half";
  if (pull100 === cents(pullFor("full", strip)) || pull100 >= cents(strip)) return "full";
  return "own";
}

/** Введённое отличается от того, что сейчас на станке (пусто — «не менять», не отличается). */
export function enteredDiffers(field: SettingField | undefined, entered: string): boolean {
  if (!entered.trim()) return false;
  if (!field || field.value === null || field.value === undefined) return true;
  if (field.kind === "mode") return String(field.value) !== entered.trim();
  if (typeof field.value === "string") return field.value !== entered.split(/\s+/).filter(Boolean).join(" ");
  if (typeof field.value === "boolean") return (entered.trim() === "1") !== field.value;
  const number = decimal(entered);
  return number === null || Math.abs(number - field.value) >= 0.005;
}

/** Как `enteredDiffers`, но «» — тоже значение (стереть текст метки), а не «не менять». */
export function markDiffers(field: SettingField | undefined, value: string): boolean {
  if (!field || field.value === null || field.value === undefined) return true;
  if (typeof field.value === "string") return field.value !== value.split(/\s+/).filter(Boolean).join(" ");
  return enteredDiffers(field, value);
}

/** Запас диаметра реза над жилой без настройки провода (сервер: recipes.DIAMETER_OVER_CONDUCTOR, владелец 20.11.2026). */
export const DIAMETER_OVER = "0,15";

/** Откуда значение плана, словами: «0,79 = Ø жилы 0,64 + 0,15», «из настройки 18.11», «ЭТК 5,00 + поправка 0,40». */
export function sourceText(row: TransferRow, conductor: string | null, recipeAt: string | null): string {
  if (row.value === null) return "";
  const offset = row.offset && row.offset !== "0,00" ? row.offset : "";
  const plus = offset ? ` + поправка ${offset.startsWith("-") ? offset : `+${offset}`}` : "";
  if (row.source.startsWith("Ø жилы")) {
    // The sum names the base (Ø жилы + запас), not the value with the machine's correction on top.
    const base = row.nominal ?? row.value;
    return (conductor ? `${base} = Ø жилы ${conductor} + ${DIAMETER_OVER}` : `${base} = Ø жилы + ${DIAMETER_OVER}`) + plus;
  }
  if (row.source.startsWith("Рецепт")) return recipeAt ? `из настройки ${formatMoment(recipeAt).split(" ")[0]}` : "из настройки провода";
  if (row.source === "Задание") return plus ? `задание ${row.nominal}${plus}` : "из задания";
  if (row.source.startsWith("ЭТК")) return plus ? `ЭТК ${row.nominal}${plus}` : row.source === "ЭТК" ? "из ЭТК" : row.source;
  return row.source;
}

function CommandLine({ command }: { command: MachineCommand }) {
  return <li>
    <span className={`tone-${command.tone}`}>{command.status_text}</span>
    <span>{command.summary}</span>
    {(command.state_before || command.state_after) && <span>{command.state_before ?? EMPTY} → {command.state_after ?? EMPTY}</span>}
    {command.length_correction_before != null && <span>Поправка длины: {command.length_correction_before}
      {command.length_correction_after != null ? ` → ${command.length_correction_after} мм` : " мм; результат ещё не подтверждён"}</span>}
    <span className="machine-muted">{command.created_by} · {formatMoment(command.created_at)}</span>
    {command.error && <span className="tone-danger">{operatorText(command.error)}</span>}
  </li>;
}

const without = <T,>(values: Record<string, T>, keys: string[]) =>
  Object.fromEntries(Object.entries(values).filter(([key]) => !keys.includes(key)));

/** Тот же прогон: резка — группа и длина, работа — сама работа. */
function sameRun(run: MachineRun, job: RunRequest): boolean {
  if (job.kind === "manual") return run.kind === "manual" && run.job_id === job.job_id;
  if (job.kind === "wire") return run.kind === "wire" && run.wire === job.wire;
  return run.kind === "cutting" && run.group_id === job.group_id
    && Number((run.length_mm ?? "").replace(",", ".")) === Number(job.length_mm.replace(",", "."));
}

/** `onRun` — прогон станка, как его видит эта панель (карточка показывает по нему строку состояния и «Пуск»); `pult` —
 *  порт держит открытый на ПК пульт станка; `onPending` — сколько отличий от станка ещё не записано («Пуск» ждёт их запись).
 *  Журнал — свёрнутая группа внизу. */
export function Ob019SettingsPanel({ inventory, equipmentId, live = null, old = false, onRun, onPending, incoming: initialIncoming }: {
  inventory: string; equipmentId?: string; live?: Ob019Live | null; old?: boolean; pult?: boolean;
  onRun?: (state: MachineRunState | null) => void;
  onPending?: (count: number) => void;
  incoming?: MachineTaskContext;
}) {
  const [incomingReleased, setIncomingReleased] = useState(false);
  const incoming = incomingReleased ? undefined : initialIncoming;
  const source = incoming?.action.source?.kind === "ob019" ? incoming.action.source : null;
  const [confirmLoad, setConfirmLoad] = useState(incoming?.loadRequested ?? false);
  const [checkingLoad, setCheckingLoad] = useState(false);
  const loadLock = useRef(false);
  const runPanel = useRef<HTMLDivElement>(null);
  const focusRun = useRef(false);
  useEffect(() => {
    if (!confirmLoad && focusRun.current) { focusRun.current = false; runPanel.current?.focus(); }
  }, [confirmLoad]);
  const postingLoad = useRef(false);
  const loadAttempt = useRef(0);
  const active = useRef(true);
  useEffect(() => { active.current = true; return () => { active.current = false; }; }, []);
  const dismissLoad = () => {
    if (postingLoad.current) return;
    loadAttempt.current += 1;
    setConfirmLoad(false);
  };
  const [sourceProblem, setSourceProblem] = useState("");
  const [fast, setFast] = useState(false);
  const period = fast ? FAST_MS : IDLE_MS;
  const loadWindow = useCallback((signal: AbortSignal) => machineControlApi.window(inventory, signal), [inventory]);
  const loadControl = useCallback((signal: AbortSignal) => machineControlApi.control(inventory, signal), [inventory]);
  const { data: card, error: cardError, reload: reloadWindow } = usePolled<MachineWindow>(loadWindow, period, "Не удалось загрузить настройки станка");
  const { data: control, error: controlError, reload: reloadControl } = usePolled(loadControl, period, "Не удалось загрузить запись на станок");
  const loadRun = useCallback((signal: AbortSignal) => machineControlApi.run(inventory, signal), [inventory]);
  const [runFast, setRunFast] = useState(false);
  const { data: runData, reload: reloadRun } = usePolled(loadRun, runFast || fast ? FAST_MS : IDLE_MS, "Не удалось загрузить задание станка");
  const runState = runData && typeof runData === "object" && "run" in runData ? runData : null;
  const fastNow = !!runState?.run && RUN_FAST.includes(runState.run.stage);
  if (fastNow !== runFast) setRunFast(fastNow);
  // A manual job just started here: picked at once, before the next poll brings it.
  const [started, setStarted] = useState<ManualJob | null>(null);
  const [due, setDue] = useState<RunDue | null>(null);
  // Только для задания из инструкции (`incoming`): введённое ждёт, пока введены все недостающие размеры ЭТК.
  const [held, setHeld] = useState<Record<string, string> | null>(null);
  // «Новый тираж»: `counters` — сделано (D649) и пучок (D645), как их показало окно; `zero` — обнулить их в той же команде.
  const [confirmReset, setConfirmReset] = useState<{ activeRunId: string | null; state: number | null; description: string;
    counters: { total: number; batch: number } | null; zero: boolean } | null>(null);
  const [resetPending, setResetPending] = useState<string | null>(null);
  const [choices, setChoices] = useState<TransferChoice[] | null>(null);
  const [wires, setWires] = useState<WireChoice[] | null>(null);
  const [choice, setChoice] = useState("");
  const [wire, setWire] = useState("");
  const [tab, setTab] = useState<"queue" | "wire">("queue");
  const [plan, setPlan] = useState<TransferPlan | null>(null);
  const [planLoading, setPlanLoading] = useState(false);
  // `drafts` — текст в поле, пока его печатают; `edits` — принятое значение, ещё не записанное на станок.
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [status, setStatus] = useState<Record<string, FieldStatus>>({});
  const [sending, setSending] = useState(false);
  /** Typed tirage above what the job still needs: asks «Сверх задания +E шт — подтвердить» before anything is sent. */
  const [overDue, setOverDue] = useState<{ excess: number; body: ConfirmedRunRequest; values: Record<string, string> } | null>(null);
  const [message, setMessage] = useState<{ tone: Tone; text: string } | null>(null);
  const [recipeAt, setRecipeAt] = useState<string | null>(null);
  const [recipeVersion, setRecipeVersion] = useState<number | null>(null);
  const [recipeNote, setRecipeNote] = useState<{ tone: Tone; text: string } | null>(null);
  const [recipeBusy, setRecipeBusy] = useState(false);
  // The write this card sent last: open until the poll shows it finished (one open write per machine on the server).
  const [inFlight, setInFlight] = useState<{ id: string; at: number } | null>(null);
  // The last write's keys and values, to say how it ended and to read it back from the machine.
  const [settledAt, setSettledAt] = useState<{ id: string; at: number } | null>(null);
  const [lastWrite, setLastWrite] = useState<{ id: string; keys: string[]; values: Record<string, string> } | null>(null);
  // A batch write (no job to start) waiting for the operator's confirmation of «было → станет».
  const [batchDue, setBatchDue] = useState<Record<string, string> | null>(null);
  const [journalOpen, setJournalOpen] = useState(false);
  const query = useRef<PlanQuery | null>(null);

  // The queue («сделано X из N», new cutting groups) is read again on the run's poll — a run that appears, counts or
  // closes — after «Новый тираж», and every CHOICES_MS; only the newest answer counts.
  const choicesRead = useRef(0);
  const choicesShown = useRef(false);
  const reloadChoices = useCallback(() => {
    const read = ++choicesRead.current;
    machineControlApi.choices(inventory).then((answer) => {
      if (!active.current || read !== choicesRead.current) return;
      choicesShown.current = true;
      setChoices(answer.choices);
      setWires(Array.isArray(answer.wires) ? answer.wires : []);
    }).catch((reason) => {
      // A later read that fails keeps the queue shown; only a queue never loaded says so.
      if (active.current && read === choicesRead.current && !choicesShown.current) setMessage({ tone: "danger", text: failureText(reason, "Не удалось загрузить задания резки") });
    });
  }, [inventory]);
  useEffect(() => {
    choicesShown.current = false;
    reloadChoices();
    const timer = window.setInterval(reloadChoices, CHOICES_MS);
    return () => { choicesRead.current += 1; window.clearInterval(timer); };
  }, [reloadChoices]);

  const fields = useMemo(() => new Map((card?.settings ?? []).flatMap((item) => item.fields)
    .filter((field) => field.key).map((field) => [field.key as string, field])), [card]);
  const commands = Array.isArray(control?.commands) ? control!.commands : [];
  const open = commands.find((row) => OPEN.includes(row.status));
  // The machine is in a cycle (or not ready): drawing fields closed with one reason, not a refusal per field. The card's
  // own live state counts too — it may be fresher than this panel's poll.
  const notIdle = (state: number | null | undefined) => typeof state === "number" && !IDLE_STATES.includes(state);
  const busyState = !old && control ? (notIdle(control.state) ? control.state : notIdle(live?.state.code) ? live!.state.code : null) : null;
  const linkProblem = !!control?.problem && !control.problem.startsWith(STATE_PROBLEM);
  const runningText = busyState === null || linkProblem ? ""
    : RUNNING_STATES.includes(busyState) ? "Станок режет — правка после остановки" : "Станок не готов — правка после сброса";
  const canWrite = !!control && control.can_edit && !control.problem && !old && busyState === null && !resetPending;
  // Drafts can be prepared without the link (a job picked in advance); only the write itself needs the machine.
  const canEdit = !!control && control.can_edit && busyState === null && !resetPending;
  const linkUp = !old && !!card;
  const runManual = runState?.manual ?? null;
  const runNow = runState?.run ?? null;
  // A run that still counts on the machine (not closed, failed or void).
  const runOpen = runNow && !["closed", "failed", "moved"].includes(runNow.stage) ? runNow : null;
  useEffect(() => { onRun?.(runState); }, [runState, onRun]);
  useEffect(() => { if (runNow) reloadChoices(); }, [runNow?.id, runNow?.stage, runNow?.done]); // eslint-disable-line react-hooks/exhaustive-deps
  const manualJob = [runManual, started].find((item) => item && choice === manualKey(item.id)) ?? null;
  /** «Тираж» — штук в этом задании: сколько станку осталось до цели (цель D22 − счётчик D649). */
  const counter = typeof live?.job?.total_finished === "number" ? live.job.total_finished : null;
  const target = typeof live?.job?.total_set === "number" ? live.job.total_set : null;
  const left = counter !== null && target !== null ? Math.max(target - counter, 0) : null;
  /** «Тираж» в поле: при открытом прогоне — тираж задания, иначе — сколько станку осталось до цели. */
  const tirazh = runOpen?.quantity ?? left;
  /** The picked ETK job has a run without a machine count («сделано N + ?») and is not the job counting on the machine:
   *  its plan «Тираж» (planned − known done) could cut that run's pieces again. The field starts empty, «Записать» waits
   *  for the operator's own tirage, and only that is sent (`typed_tirage`; the server refuses anything else). */
  const tirageUnknown = !!plan?.group_id && plan.done_unknown === true
    && !(runOpen && sameRun(runOpen, { kind: "cutting", group_id: plan.group_id, length_mm: plan.length_mm }));
  const busyWriting = !!inFlight;

  const free = !open && !inFlight && !sending;
  const refusal = () => old ? "нет связи со станком" : !control?.can_edit ? "запись вам не разрешена"
    : runningText ? runningText.toLowerCase() : operatorText(control?.problem ?? "");
  /** Выбранное задание как прогон станка: правка тиража при нём идёт прогоном (сервер считает цель от счётчика). */
  const jobRequest = (): RunRequest | null => query.current?.group_id
    ? { kind: "cutting", group_id: query.current.group_id, length_mm: query.current.length }
    : query.current?.wire ? { kind: "wire", wire: query.current.wire }
    : manualJob ? { kind: "manual", job_id: manualJob.id }
      // Nothing picked here (the card was reopened) but a job is open on the machine: «Тираж» goes as its run, so the
      // run's target follows and «Пуск» is not refused («Тираж на станке не совпадает с заданием»).
      : !choice && !query.current && runOpen
        ? runOpen.kind === "wire" && runOpen.wire ? { kind: "wire", wire: runOpen.wire }
          : runOpen.kind === "manual" && runOpen.job_id ? { kind: "manual", job_id: runOpen.job_id }
          : runOpen.group_id && runOpen.length_mm ? { kind: "cutting", group_id: runOpen.group_id, length_mm: runOpen.length_mm } : null
        : null;
  if (busyWriting !== fast) setFast(busyWriting);

  /** Значение без набираемого: то, что ждёт записи, иначе то, что на станке. */
  const liveOf = (key: string) => key === "total_set" ? (tirageUnknown || tirazh === null ? "" : String(tirazh)) : liveText(fields.get(key));
  const settledOf = (key: string) => held?.[key] ?? edits[key] ?? liveOf(key);
  /** Отличается ли значение от станка; «Тираж» — от того, сколько станку осталось до цели. */
  const differs = (key: string, value: string) => key === "total_set"
    ? !!value.trim() && (tirageUnknown || tirazh === null || decimal(value) !== tirazh) : enteredDiffers(fields.get(key), value);
  /** Отличается ли ждущее записи значение от станка; тексты — и пустой (стереть метку). */
  const draftDiffers = (key: string, value: string) => fields.get(key)?.kind === "text15" ? markDiffers(fields.get(key), value) : differs(key, value);
  /** Задание из инструкции: введённое подменяет значение; «вернул» значение станка тоже должно заменить удержанное. */
  const stagedDiffers = (key: string, value: string) => {
    const staged = held?.[key];
    if (staged === undefined) return differs(key, value);
    const field = fields.get(key);
    return field && numeric(field) ? decimal(value) !== decimal(staged) : value !== staged;
  };
  /** «Тираж» задания при открытом прогоне этого задания → штук станку: тираж − уже сделано (сервер пишет цель от счётчика).
   *  null — сделано неизвестно (счётчик не прочитан): не писать. */
  const pieces = (values: Record<string, string>, job: RunRequest | null): Record<string, string> | null => {
    if (!("total_set" in values) || !runOpen || runOpen.quantity === null || (job && !sameRun(runOpen, job))) return values;
    const typed = decimal(values.total_set);
    if (runOpen.done === null || typed === null) return null;
    return { ...values, total_set: String(Math.max(typed - runOpen.done, 0)) };
  };

  // A write's end: the command left the queue; what was sent stops being a draft once the machine shows it.
  useEffect(() => {
    if (!control) return;
    if (inFlight) {
      const row = control.commands.find((command) => command.id === inFlight.id);
      if ((row && !OPEN.includes(row.status)) || Date.now() - inFlight.at > IN_FLIGHT_MAX_MS) {
        setInFlight(null);
        if (resetPending === inFlight.id && !row) {
          setResetPending(null);
          setMessage({ tone: "danger", text: "Нет подтверждения нового тиража — обновите карточку и проверьте станок" });
        }
      }
    }
    if (lastWrite) {
      const row = control.commands.find((command) => command.id === lastWrite.id);
      if (row?.status === "done") {
        const settled = lastWrite.keys.filter((key) => edits[key] === lastWrite.values[key] && !draftDiffers(key, lastWrite.values[key]));
        // An open run took the typed total as pieces (total − done): the draft is spent once the run holds the typed total.
        if (edits.total_set !== undefined && runOpen && runOpen.quantity !== null && lastWrite.keys.includes("total_set")
          && decimal(edits.total_set) === decimal(String(runOpen.quantity)) && !settled.includes("total_set")) settled.push("total_set");
        if (settled.length) setEdits((current) => without(current, settled));
      }
    }
  }, [control, card]); // eslint-disable-line react-hooks/exhaustive-deps

  /** Принять значения как черновик: на станок они уйдут одной записью. */
  const stage = (values: Record<string, string>) => {
    const keys = Object.keys(values);
    setEdits((current) => ({ ...current, ...values }));
    setStatus((current) => without(current, keys));
    setLastWrite(null);
  };

  /** Поле изменено — черновик (на станок не уходит). Не число — «нужно число». Зачистка уходит вместе со стягиванием
   *  своего конца по текущему режиму (стягивание = зачистка + 2,00, полу = половина, без = 0; своё стягивание не
   *  трогается). Задание из инструкции — как раньше: введённое ждёт все недостающие размеры. */
  const commit = (key: string, text: string) => {
    setDrafts((current) => without(current, [key]));
    const field = fields.get(key);
    const value = text.trim();
    const missingSize = plan?.group_id && blockingKeys(plan).includes(key);
    if (!field || !value) return;
    if (numeric(field) && typeof field.value !== "string" && decimal(value) === null) {
      setStatus((current) => ({ ...current, [key]: { kind: "failed", value, text: "нужно число" } }));
      return;
    }
    // «Тираж» of the open job itself (not another job picked meanwhile) must be above what it has made.
    const sentJob = key === "total_set" ? jobRequest() : null;
    if (key === "total_set" && runOpen && runOpen.done !== null && (!sentJob || sameRun(runOpen, sentJob))
      && (decimal(value) ?? 0) <= runOpen.done) {
      setStatus((current) => ({ ...current, [key]: { kind: "failed", value, text: `уже сделано ${runOpen.done} — тираж больше` } }));
      return;
    }
    const values: Record<string, string> = { [key]: value };
    const pullKey = PULL_OF[key];
    const strip = decimal(value);
    if (pullKey && fields.has(pullKey) && strip !== null) {
      const mode = pullMode(decimal(settledOf(key)), decimal(settledOf(pullKey)));
      if (mode && mode !== "own") values[pullKey] = mm(pullFor(mode, strip));
    }
    if (incoming && plan?.group_id) {
      if (!missingSize && !stagedDiffers(key, value)) return;
      holdForJob(plan, Object.fromEntries(Object.entries(values).filter(([item, text]) => item === key || stagedDiffers(item, text))));
      return;
    }
    // Back to what the machine holds: no difference — the earlier draft of it (and of its pull-off) goes away.
    if (!missingSize && !differs(key, value)) {
      // An unrun ETK job would write its plan value over the machine's: keep the reverted value as an explicit edit.
      const planned = unrun && jobNow?.kind === "cutting" && plan?.group_id ? planDiff(plan) : {};
      const keep = Object.fromEntries(Object.keys(values).filter((item) => item in planned && !differs(item, values[item])).map((item) => [item, values[item]]));
      // Only the pull-off that follows this strip goes with it; one the operator set on its own stays.
      setEdits((current) => ({ ...without(current, Object.keys(values)), ...keep }));
      setStatus((current) => without(current, [key]));
      return;
    }
    stage(values);
  };
  const commitRef = useRef(commit);
  commitRef.current = commit;

  /** Маркировка: все значения одним черновиком, как есть — и совпадающие со станком, и «» (стереть текст). Настройку провода
   *  не трогает. */
  const commitBatch = (values: Record<string, string>) => {
    const keys = Object.keys(values).filter((key) => fields.has(key));
    if (!keys.length) return;
    setDrafts((current) => without(current, keys));
    const batch = Object.fromEntries(keys.map((key) => [key, values[key]]));
    if (incoming && plan?.group_id) {
      holdForJob(plan, batch);
      return;
    }
    stage(batch);
  };

  /** Текст метки: в латиницу, как ляжет на станок; пустой — стирает текст на станке; длиннее 30 знаков — не уходит. */
  const commitText = (key: string, raw: string) => {
    setDrafts((current) => without(current, [key]));
    if (!fields.has(key)) return;
    if (latinLength(raw) > TEXT_CHARS) {
      setStatus((current) => ({ ...current, [key]: { kind: "failed", value: raw, text: `не длиннее ${TEXT_CHARS} знаков` } }));
      return;
    }
    const text = latin(raw);
    if (text === settledOf(key)) return;
    commitBatch({ [key]: text });
  };

  /** «Запомнить для провода» — только по кнопке: значения станка сохраняются как настройка выбранного провода, когда
   *  ничего не ждёт записи и последняя запись прошла (иначе станок держит не то, что видно на чертеже). */
  async function remember() {
    const job = plan;
    if (!equipmentId || !job?.wire || !linkUp) return;
    const recipeKeys = RECIPE_KEYS.filter((key) => !SPEED_KEYS.includes(key)
      || (fields.get(key)?.read && typeof fields.get(key)?.value === "number"));
    const missing = recipeKeys.filter((key) => typeof fields.get(key)?.value !== "number");
    if (missing.length) {
      setRecipeNote({ tone: "danger", text: `Настройка провода не сохранена: станок не прислал ${missing.map((key) => fields.get(key)?.label ?? key).join(", ")}` });
      return;
    }
    setRecipeBusy(true);
    setRecipeNote(null);
    try {
      const proposal = await equipmentSetupApi.ob019Proposal(equipmentId, job.group_id
        ? { group_id: job.group_id, length_mm: job.length_mm.replace(",", ".") } : { wire: job.wire });
      const saved = await equipmentSetupApi.ob019SaveVersion(equipmentId, {
        ...proposal.publish, wire: proposal.wire,
        values: Object.fromEntries(recipeKeys.map((key) => [key, String(fields.get(key)!.value)])),
        etk_strip_front_mm: proposal.etk?.strip_front_mm ?? null, etk_strip_back_mm: proposal.etk?.strip_back_mm ?? null,
        context: job.number ? `Карточка станка, ${job.number}` : "Карточка станка",
      });
      setRecipeAt(saved.created_at);
      setRecipeVersion(saved.version);
      setRecipeNote({ tone: "ok", text: `Настройка провода ${proposal.wire} сохранена ${clock(saved.created_at)}` });
      setWires((current) => current?.map((item) => item.label === proposal.wire ? { ...item, has_recipe: true } : item) ?? current);
    } catch (reason) {
      setRecipeNote({ tone: "danger", text: failureText(reason, "Настройка провода не сохранена") });
    } finally {
      setRecipeBusy(false);
    }
  }

  // The date and version of the wire's saved setting, for «из настройки 18.11» and «сейчас: версия 3 от 18.11».
  useEffect(() => {
    setRecipeAt(null);
    setRecipeVersion(null);
    if (!equipmentId || !plan?.wire) return;
    let alive = true;
    equipmentSetupApi.ob019Proposal(equipmentId, { wire: plan.wire })
      .then((answer) => { if (alive) { setRecipeAt(answer?.recipe?.created_at ?? null); setRecipeVersion(answer?.recipe?.version ?? null); } })
      .catch(() => undefined);
    return () => { alive = false; };
  }, [equipmentId, plan?.wire]);

  const loadPlan = (next: PlanQuery) => next.group_id
    ? machineControlApi.plan(inventory, next.group_id, next.length)
    : machineControlApi.wirePlan(inventory, next.wire!, next.length);

  /** Значения плана, которые отличаются от станка, и маркировка ЭТК. Маркировку с ошибкой сюда не берут: такое задание
   *  не пишется вовсе (`markingRefused` — до записи; сервер тоже отказывает 422 «Маркировка: …»). */
  function planDiff(next: TransferPlan): Record<string, string> {
    const values: Record<string, string> = {};
    for (const row of next.rows) if (row.value !== null && fields.has(row.key) && differs(row.key, row.value)) values[row.key] = row.value;
    for (const [key, value] of Object.entries(next.job)) {
      // «сделано» unknown: the plan's tirage is not offered at all — the operator types his own.
      if (key === "total_set" && next.done_unknown) continue;
      if (value !== null && value !== "" && fields.has(key) && differs(key, String(value))) values[key] = String(value);
    }
    const marking = next.marking ?? null;
    if (marking && marking.blocking.length === 0) {
      for (const [key, value] of Object.entries(planValues(marking))) if (fields.has(key) && markDiffers(fields.get(key), value)) values[key] = value;
    } else if (!marking && next.group_id && !(runOpen?.kind === "cutting" && runOpen.group_id === next.group_id
      && decimal(runOpen.length_mm ?? "") === decimal(next.length_mm))) {
      for (const [key, value] of Object.entries(modeValues("none", () => ""))) {
        if (fields.has(key) && markDiffers(fields.get(key), value)) values[key] = value;
      }
    }
    return values;
  }

  /** Маркировка ЭТК с ошибкой: задание не пишется вовсе (без маркировки оно ушло бы молча). true — отказано. */
  function markingRefused(next: TransferPlan): boolean {
    const blocking = next.marking?.blocking ?? [];
    if (!blocking.length) return false;
    setHeld(null);
    // The reason itself is in «Маркировка» (Ob019MarkingBlock: «Маркировка из ЭТК не записывается: …»).
    setMessage({ tone: "danger", text: "Задание не передано: маркировка из ЭТК с ошибкой — исправьте ЭТК" });
    return true;
  }

  /** Ключи размеров, которых нет в ЭТК задания. */
  const blockingKeys = (next: TransferPlan) => next.rows.filter((row) => row.value === null && next.blocking.includes(row.label)).map((row) => row.key);

  /** Задание из инструкции без размера: введённое ждёт, пока введены все недостающие размеры, затем всё уходит одним прогоном
   *  (сервер: значения прогона вместо плана ЭТК, тираж — задания). Раньше на станок не пишется ничего. */
  function holdForJob(next: TransferPlan, values: Record<string, string>) {
    if (markingRefused(next)) return;
    const typed = { ...(held ?? {}), ...values };
    setHeld(typed);
    setStatus((current) => ({ ...current, ...Object.fromEntries(Object.keys(values).map((key) => [key, { kind: "held", value: values[key] }])) }));
    const missing = blockingKeys(next).filter((key) => !(key in typed));
    if (missing.length) return;
    void jobRun(next, typed);
  }

  /** Задание ЭТК одним прогоном: введённое (с тиражом в штуках), автоматическая маркировка и размеры плана. */
  async function jobRun(next: TransferPlan, typed: Record<string, string>) {
    const body: RunRequest = { kind: "cutting", group_id: next.group_id!, length_mm: query.current?.length ?? next.length_mm };
    if (next.done_unknown && !("total_set" in typed)) {
      setMessage({ tone: "warn", text: `Задание не передано: ${COUNT_UNKNOWN.toLowerCase()}` });
      return;
    }
    const remaining = pieces(typed, body);
    if (remaining === null) {
      setMessage({ tone: "warn", text: "Счётчик станка не прочитан — повторите, когда станок на связи" });
      return;
    }
    // A partial resend of the open job preserves its adjusted settings; only ETK marking is automatic.
    const sameOpenJob = !!runOpen && sameRun(runOpen, body);
    const markingKeys = new Set(Object.keys(next.marking ? planValues(next.marking) : {}));
    const automatic = Object.fromEntries(Object.entries(planDiff(next)).filter(([key]) => !sameOpenJob || markingKeys.has(key)));
    const all: Record<string, string> = { ...automatic, ...remaining };
    // A new job supplies its quantity unless the operator typed «Тираж» meanwhile.
    if (!sameOpenJob && !next.done_unknown && fields.has("total_set") && next.quantity !== null && !("total_set" in typed)) all.total_set = String(next.quantity);
    await runJob({ ...body, values: all }, all, next.wire, next);
  }

  /** Задание — прогоном станка (`POST …/run`): сервер пишет значения задания, тираж и маркировку и начинает счёт. */
  async function sendRun(body: ConfirmedRunRequest, values: Record<string, string>, overConfirm?: number) {
    const attempt = loadAttempt.current;
    // «сделано» unknown: a tirage in the values can only be the operator's (the plan's is never staged) — say so.
    if (body.kind === "cutting" && body.values?.total_set !== undefined && (due?.preview ?? plan)?.done_unknown) body = { ...body, typed_tirage: true };
    // The typed tirage against the job's remainder (quantity − done): above it only after the operator confirms the excess.
    if (overConfirm === undefined && body.kind === "cutting" && values.total_set !== undefined) {
      const row = choices?.find((item) => item.group_id === body.group_id && item.length_mm === body.length_mm);
      const quantity = row ? decimal(row.quantity) : null;
      const typed = decimal(values.total_set);
      // The plan's own quantity is not a typed tirage (the server judges only what the operator entered).
      const planned = due?.preview?.quantity ?? plan?.quantity ?? null;
      if (row && quantity !== null && typeof row.done === "number" && typed !== null && typed > quantity - row.done
        && !(planned !== null && typed === planned)) {
        setOverDue({ excess: Math.round(typed - (quantity - row.done)), body, values });
        return;
      }
    }
    postingLoad.current = true;
    const keys = Object.keys(values);
    setSending(true);
    try {
      const command = await machineControlApi.startRun(inventory, overConfirm === undefined ? body : { ...body, over_confirm: overConfirm },
        control?.state ?? null);
      setOverDue(null);
      setInFlight({ id: command.id, at: Date.now() });
      setLastWrite({ id: command.id, keys, values });
      setStatus((current) => without(current, keys));
      reloadRun();
      reloadControl();
      setConfirmLoad(false);
      setHeld(null);
      setDue(null);
    } catch (reason) {
      if (!active.current || attempt !== loadAttempt.current) return;
      const text = operatorText(failureText(reason, "не записано"));
      const over = reason instanceof ApiError && reason.status === 422 ? /^Сверх задания \+(\d+) шт — подтвердите$/.exec(reason.message) : null;
      if (over) { setOverDue({ excess: Number(over[1]), body, values }); return; }
      setOverDue(null);
      // «По станку уже сделано N из M» (and «Тираж задания уже выполнен»): the queue's «сделано» is stale — read it again.
      if (reason instanceof ApiError && (reason.status === 422 || reason.status === 409) && /уже сделано|уже выполнен/.test(reason.message)) reloadChoices();
      if (keys.length) setStatus((current) => ({ ...current, ...Object.fromEntries(keys.map((key) => [key, { kind: "failed", value: values[key], text }])) }));
      setMessage({ tone: "danger", text: `Задание не передано: ${text}` });
      if (reason instanceof ApiError && reason.status === 409) {
        // Refresh only the preview. A second POST always requires another operator click.
        setDue(null);
        setPlan(null);
        setHeld(null);
        try {
          if (body.kind === "cutting") {
            const fresh = await machineControlApi.plan(inventory, body.group_id, body.length_mm);
            if (!active.current || attempt !== loadAttempt.current) return;
            setPlan(fresh);
            setHeld({});
            setDue({ body: { kind: "cutting", group_id: body.group_id, length_mm: body.length_mm },
              values: planDiff(fresh), wire: fresh.wire, preview: fresh, activeRunId: fresh.expected_active_run_id ?? null });
          } else {
            const fresh = await machineControlApi.run(inventory);
            if (!active.current || attempt !== loadAttempt.current) return;
            if (fresh.expected_active_run_id === undefined) throw new Error("Обновите карточку и подтвердите загрузку ещё раз");
            setDue({ body, values: body.values ?? {}, preview: null, activeRunId: fresh.expected_active_run_id, label: fresh.run?.label });
          }
          setConfirmLoad(true);
          setMessage({ tone: "danger", text: `${text}. Проверьте обновлённые значения и подтвердите загрузку ещё раз` });
          reloadRun();
        } catch (refreshError) {
          setMessage({ tone: "danger", text: `${text}. ${failureText(refreshError, "Не удалось обновить план — выберите задание заново")}` });
        }
      }
    } finally {
      postingLoad.current = false;
      setSending(false);
    }
  }

  /** Подготовка прогона: показывает «было → станет» и ждёт подтверждения, на станок ничего не уходит. */
  async function runJob(body: RunRequest, values: Record<string, string>, wire?: string, preview?: TransferPlan) {
    if (!canWrite) {
      setMessage({ tone: "warn", text: `Не записано: ${refusal()}` });
      return;
    }
    const attempt = ++loadAttempt.current;
    try {
      if (body.kind === "cutting") {
        const shown = preview ?? await machineControlApi.plan(inventory, body.group_id, body.length_mm);
        if (!active.current || attempt !== loadAttempt.current) return;
        setDue({ body, values, wire, preview: shown, activeRunId: shown.expected_active_run_id ?? null });
      } else {
        const shown = await machineControlApi.run(inventory);
        if (!active.current || attempt !== loadAttempt.current) return;
        if (shown.expected_active_run_id === undefined) throw new Error("Обновите карточку и подтвердите загрузку ещё раз");
        setDue({ body, values, wire, preview: null, activeRunId: shown.expected_active_run_id, label: shown.run?.label });
      }
      setConfirmLoad(true);
    } catch (reason) {
      if (active.current && attempt === loadAttempt.current) setMessage({ tone: "danger", text: failureText(reason, "Не удалось обновить план загрузки") });
    }
  }

  function clearSelection() {
    loadAttempt.current += 1;
    query.current = null;
    setChoice(""); setWire(""); setPlan(null); setHeld(null); setDue(null); setBatchDue(null);
    setDrafts({}); setEdits({}); setStatus({}); setLastWrite(null); setRecipeNote(null);
    setConfirmLoad(false);
  }

  async function resetJob() {
    if (!canWrite || !free || !confirmReset || resetPending || loadLock.current) return;
    loadLock.current = true;
    setSending(true);
    try {
      const command = await machineControlApi.resetRun(inventory, confirmReset.activeRunId, confirmReset.state,
        confirmReset.zero && confirmReset.counters ? confirmReset.counters : undefined);
      setResetPending(command.id);
      setInFlight({ id: command.id, at: Date.now() });
      setConfirmReset(null);
      reloadControl();
    } catch (reason) {
      setMessage({ tone: "danger", text: failureText(reason, "Новый тираж не подготовлен") });
      reloadRun();
    } finally { loadLock.current = false; setSending(false); }
  }

  useEffect(() => {
    if (!resetPending) return;
    const command = commands.find((item) => item.id === resetPending);
    if (!command || OPEN.includes(command.status)) return;
    setResetPending(null);
    if (command.status === "done") {
      clearSelection();
      setIncomingReleased(true);
      setMessage({ tone: "info", text: "Новый тираж: выберите провод или задание" });
      reloadRun(); reloadWindow(); reloadChoices();
    } else setMessage({ tone: "danger", text: `Новый тираж не подготовлен: ${operatorText(command.error || command.status_text)}` });
  }, [control]); // eslint-disable-line react-hooks/exhaustive-deps

  /** Выбор задания ЭТК или провода: значения встают на чертёж черновиком (жёлтым — что отличается от станка); на станок
   *  ничего не уходит, пока оператор не нажмёт «Записать в станок…». */
  async function writePlan(next: TransferPlan) {
    const values = planDiff(next);
    if (next.group_id) {
      if (markingRefused(next)) return;
      // The job just opened on the machine: only its ETK marking is a draft, its dimensions stay as they are.
      const markingKeys = new Set(Object.keys(next.marking ? planValues(next.marking) : {}));
      const sameOpenJob = !!runOpen && sameRun(runOpen, { kind: "cutting", group_id: next.group_id, length_mm: next.length_mm });
      setEdits(sameOpenJob ? Object.fromEntries(Object.entries(values).filter(([key]) => markingKeys.has(key))) : values);
      return;
    }
    const reset = { ...modeValues("none", () => ""), total_set: "0", order_number: "", product: "" };
    const preset = Object.fromEntries(next.rows.filter((row) => row.value !== null && fields.has(row.key))
      .map((row) => [row.key, row.value!]));
    setEdits({ ...values, ...preset, ...Object.fromEntries(Object.entries(reset).filter(([key]) => fields.has(key))) });
  }

  const writePlanRef = useRef(writePlan);
  writePlanRef.current = writePlan;

  async function pick(next: PlanQuery | null) {
    query.current = next;
    setPlan(null);
    setMessage(null);
    setRecipeNote(null);
    setHeld(null);
    setDue(null);
    setEdits({});
    if (!next) return;
    setPlanLoading(true);
    try {
      const answer = await loadPlan(next);
      if (query.current !== next) return;
      setPlan(answer);
      if (incoming && blockingKeys(answer).length) setHeld({});
      // The latest render's writePlan: the open run and the machine values as they are now, not as they were when the pick started.
      if (!incoming) await writePlanRef.current(answer);
    } catch (reason) {
      if (query.current === next) setMessage({ tone: "danger", text: failureText(reason, "Не удалось посчитать значения") });
    } finally {
      if (query.current === next) setPlanLoading(false);
    }
  }
  const pickRef = useRef(pick);
  pickRef.current = pick;
  // The card reopened with a cutting job on the machine and nothing picked: its plan is loaded quietly (no draft) — the
  // trial's strip correction and «Запомнить для провода» work from it.
  useEffect(() => {
    if (incoming || query.current || !runOpen || runOpen.kind !== "cutting" || !runOpen.group_id || !runOpen.length_mm) return;
    const next: PlanQuery = { group_id: runOpen.group_id, length: runOpen.length_mm };
    query.current = next;
    loadPlan(next).then((answer) => { if (query.current === next) setPlan(answer); })
      .catch(() => { if (query.current === next) query.current = null; });
  }, [incoming, runOpen?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  // The queue is read again while the card is open: the job from the instruction is picked once, not on every read.
  const incomingPicked = useRef("");
  useEffect(() => {
    if (!incoming || !choices) return;
    const matches = source ? choices.filter((item) => item.group_id === source.group_id
      && decimal(item.length_mm) === decimal(source.length_mm)) : [];
    if (matches.length !== 1) {
      setSourceProblem("Задание резки из инструкции больше недоступно — откройте инструкцию заново");
      return;
    }
    const item = matches[0];
    if (incomingPicked.current === item.key) return;
    incomingPicked.current = item.key;
    setChoice(item.key);
    void pickRef.current({ group_id: item.group_id, length: item.length_mm });
  }, [incoming, choices, source]);
  /** A manual job: the server derives its length, remaining quantity and order number; the write still waits for the operator. */
  const pickManual = (job: ManualJob) => {
    setMessage(null);
    setRecipeNote(null);
    query.current = null;
    setPlan(null);
    const run = runNow && runNow.kind === "manual" && runNow.job_id === job.id && runNow.stage !== "closed" ? runNow : null;
    const done = run?.done ?? 0;
    if (done && job.quantity_planned) setMessage({ tone: "info", text: `Уже сделано ${done} из ${job.quantity_planned} — на станок уходит остаток` });
  };
  /** Выбор строки очереди: считает значения и ставит их на чертёж черновиком — на станок ничего не уходит. */
  const pickJob = (key: string) => {
    // The same row again does nothing — unless its plan failed to load: then it is the way to try again.
    if (postingLoad.current || busyWriting || resetPending || (key === choice && (plan || planLoading))) return;
    clearSelection();
    setChoice(key);
    if (key === NEW_MANUAL) return;  // the form opens in «Выполнение задания»; its job is picked once started
    const job = [runManual, started].find((item) => item && manualKey(item.id) === key);
    if (job) { pickManual(job); return; }
    const item = choices?.find((row) => row.key === key);
    void pickRef.current(item ? { group_id: item.group_id, length: item.length_mm } : null);
  };
  const pickWire = (label: string) => {
    if (runOpen || !free || resetPending) return;
    clearSelection();
    setWire(label);
    setTab("wire");
    const length = fields.get("length_mm")?.value;
    if (typeof length !== "number" || length <= 0) {
      query.current = null;
      setPlan(null);
      setMessage({ tone: "warn", text: "Станок не прислал длину — задайте её на чертеже и выберите провод ещё раз" });
      return;
    }
    void pick({ wire: label, length: String(length) });
  };

  /** После поправки: план задания или провода заново; новое значение зачистки — на чертёж черновиком. */
  async function afterCorrection(parameter: string): Promise<string> {
    // Length correction is executed by the PLC. Never rewrite its D32 job setpoint here.
    if (parameter === "length_mm") {
      await Promise.all([reloadControl(), reloadWindow()]);
      return "";
    }
    const current = query.current;
    if (!current) return "выберите задание или провод — поправка войдёт в их значения";
    try {
      const answer = await loadPlan(current);
      if (query.current !== current) return "";
      setPlan(answer);
      const row = answer.rows.find((item) => item.key === parameter);
      if (!row || row.value === null) return "";
      if (row.offset === null) return "у этого провода значение из настройки — исправьте его на чертеже";
      // Equal to the machine too: commit drops an older draft of this strip (5,40 staged before the offset went back
      // to 0 would still be written otherwise).
      const pending = differs(parameter, row.value);
      commitRef.current(parameter, row.value);
      return pending ? `${row.label} ${row.value} мм ждёт записи в станок` : "";
    } catch (reason) {
      return failureText(reason, "не удалось пересчитать значения");
    }
  }

  const stepper = (key: string, field: SettingField, direction: 1 | -1) => {
    const step = STEPS[key] ?? (field.unit === "мм" ? 0.1 : 1);
    const base = decimal(drafts[key] ?? settledOf(key)) ?? 0;
    const next = Math.max(0, Math.round((base + direction * step) * 100) / 100);
    commit(key, field.unit === "мм" ? next.toFixed(2).replace(".", ",") : String(Math.round(next)));
  };

  /** Что сказать у поля: отказ или «уйдёт с заданием»; «✓ на станке» и «на станке 4,00» — в `machineNote`. */
  const fieldNote = (key: string): { tone: Tone; text: string } | null => {
    const st = status[key];
    if (!st) return null;
    if (st.kind === "failed") return { tone: "danger", text: `отказ: ${st.text}` };
    return { tone: "warn", text: plan && blockingKeys(plan).some((item) => !(item in (held ?? {})))
      ? "уйдёт с заданием, когда введены все размеры" : "уйдёт с заданием после подтверждения" };
  };
  const valueOf = (key: string) => drafts[key] ?? settledOf(key);

  /** Значение станка под полем: «✓ на станке» или жёлтое «на станке 4,00» (без связи — «было 4,00», только если отличается). */
  const machineNote = (key: string, value: string) => {
    const field = fields.get(key);
    const mine = liveOf(key);
    if (!field || !field.read || !mine || field.kind === "text15") return null;
    const text = field.kind === "mode" ? MODES.find(([code]) => code === mine)?.[1] ?? mine
      : field.kind === "bit0" ? SWITCH.find(([code]) => code === mine)?.[1] ?? mine : mine;
    if (!draftDiffers(key, value)) return linkUp ? <span className="on-machine">✓ на станке</span> : null;
    return linkUp ? <span className="differs">на станке {text}</span> : <span className="was">было {text}</span>;
  };

  /** Стягивание конца на чертеже: «Полностью · Наполовину · Не стягивать» по значениям станка; выбор — черновик. */
  const pullSwitch = (key: string, label: string) => {
    const stripKey = key === "pull_front_mm" ? "strip_front_mm" : "strip_back_mm";
    const strip = decimal(settledOf(stripKey));
    const pull = decimal(settledOf(key));
    const mode = pullMode(strip, pull);
    const editable = fields.has(key) && canEdit && strip !== null;
    const note = fieldNote(key);
    return <div key={key} className={`machine-input machine-pull${old ? " is-old" : ""}`}>
      <span className="machine-input-label">{label}</span>
      <span className="machine-pull-modes" role="radiogroup" aria-label={label}>
        {PULL_MODES.map(([code, text]) => <button key={code} type="button" role="radio" aria-checked={mode === code}
          className={mode === code ? "on" : undefined} disabled={!editable}
          onClick={() => { if (mode !== code && strip !== null) commit(key, mm(pullFor(code, strip))); }}>{text}</button>)}
      </span>
      <span className="machine-input-note">
        {note && <span className={`tone-${note.tone}`} role="status">{note.text}</span>}
        {pull !== null && <span className="machine-muted">{mode === "own" ? `своё: ${mm(pull)} мм` : `${mm(pull)} мм`}</span>}
      </span>
    </div>;
  };
  const drawn = (key: string, label: string) => key in PULL_OF || !Object.values(PULL_OF).includes(key) ? input(key, label) : pullSwitch(key, label);

  const conductor = plan ? wires?.find((item) => item.label === plan.wire)?.conductor_mm ?? null : null;
  /** Поле чертежа и строки задания: в поле — то, что запишем (черновик), под ним — откуда оно и что на станке; правка — по
   *  Enter, уходу из поля, −/+; на станок уходит только общей кнопкой «Записать в станок…». */
  const input = (key: string, label: string, extra = "", plain = false) => {
    const field = fields.get(key);
    const editable = !!field && canEdit;
    const note = fieldNote(key);
    const row = plan?.rows.find((item) => item.key === key);
    const missing = !!row && row.value === null && !!plan?.blocking.includes(row.label);
    const value = valueOf(key);
    // «сделано» unknown: the tirage is the operator's to type (empty field, a warning instead of the machine's value).
    const askTirage = key === "total_set" && tirageUnknown && !(key in edits) && !(key in (held ?? {}));
    const source = row && row.value !== null && decimal(row.value) === decimal(value) ? sourceText(row, conductor, recipeAt) : "";
    const name = field?.label ?? label;
    const options = field?.kind === "mode" ? MODES : SWITCH;
    const onMachine = field && !missing ? machineNote(key, value) : null;
    const diff = !!field && linkUp && !!liveOf(key) && field.kind !== "text15" && draftDiffers(key, value);
    return <div key={key} className={`machine-input${diff ? " is-diff" : ""}${missing || askTirage ? " is-missing" : ""}${old ? " is-old" : ""}${field && !editable ? " is-locked" : ""}`}>
      <label className="machine-input-label" htmlFor={`ob019-${key}`}>{label}</label>
      <span className="machine-input-box">
        {field?.kind === "mode" || field?.kind === "bit0"
          ? <span id={`ob019-${key}`} className="machine-pull-modes" role="radiogroup" aria-label={name}
            onKeyDown={(event) => {
              if (!editable || !["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
              event.preventDefault();
              const current = Math.max(options.findIndex(([code]) => code === value), 0);
              const next = event.key === "Home" ? 0 : event.key === "End" ? options.length - 1
                : (current + (event.key === "ArrowRight" ? 1 : -1) + options.length) % options.length;
              commit(key, options[next][0]);
              event.currentTarget.querySelectorAll<HTMLButtonElement>("button")[next]?.focus();
            }}>
            {options.map(([code, text]) => <button key={code} type="button" role="radio"
              aria-checked={value === code} className={value === code ? "on" : undefined} disabled={!editable}
              onClick={() => { if (value !== code) commit(key, code); }}>{text}</button>)}
          </span>
          : <>
            {field && numeric(field) && !plain && <button type="button" className="machine-step" aria-label={`${name}: меньше`} disabled={!editable}
              onClick={() => stepper(key, field, -1)}>−</button>}
            <input id={`ob019-${key}`} name={key} aria-label={name} value={value} disabled={!editable} spellCheck={false}
              inputMode={field?.kind === "text15" ? "text" : "decimal"} maxLength={field?.kind === "text15" ? 30 : 12}
              autoComplete="off" placeholder={field?.read ? "" : EMPTY}
              onChange={(event) => setDrafts((current) => ({ ...current, [key]: event.target.value }))}
              onBlur={() => { if (key in drafts) (field?.kind === "text15" ? commitText : commit)(key, drafts[key]); }}
              onKeyDown={(event) => {
                if (event.key === "Enter") { event.preventDefault(); (field?.kind === "text15" ? commitText : commit)(key, (event.target as HTMLInputElement).value); }
                if (event.key === "Escape") setDrafts((current) => without(current, [key]));
              }} />
            {field?.unit && <span className="machine-input-unit">{field.unit}</span>}
            {field && numeric(field) && !plain && <button type="button" className="machine-step" aria-label={`${name}: больше`} disabled={!editable}
              onClick={() => stepper(key, field, 1)}>+</button>}
          </>}
      </span>
      {(note || missing || askTirage || source || extra || onMachine) && <span className="machine-input-note">
        {note && <span className={`tone-${note.tone}`} role="status">{note.text}</span>}
        {missing ? <span className="tone-warn">в ЭТК не задано — введите</span>
          : askTirage && !note ? <span className="tone-warn">{COUNT_UNKNOWN.toLowerCase()}</span>
          : source ? <span className="machine-muted">{source}</span> : !note && extra ? <span className="machine-muted">{extra}</span> : null}
        {onMachine}
      </span>}
    </div>;
  };

  const error = cardError || controlError;
  // Fresh words from the machine: the link is up and the snapshot carries values (the panel on the PC sends none).
  const machine = Object.fromEntries(DRAWN.map((key) => { const value = fields.get(key)?.value; return [key, typeof value === "number" ? value : null]; }));
  const size = (key: string) => decimal(valueOf(key));
  const middle = settledOf("middle_strip") === "1";
  const job = live?.job;
  const shownPlan = due ? due.preview : plan;
  const selectedJob = due?.body ?? jobRequest();
  const differentJob = !!runOpen && !!selectedJob && !sameRun(runOpen, selectedJob);
  const openRunProblem = differentJob ? `На станке идёт задание ${runOpen.label} — сначала завершите или прервите его` : "";
  const openRunningJob = () => {
    if (confirmLoad) { focusRun.current = true; dismissLoad(); }
    else runPanel.current?.focus();
  };
  const shownValues = due?.body.values ?? {};
  const repeatsOpenRun = !!runOpen && shownPlan?.expected_active_run_id === runOpen.id
    && !!due?.body.values && Object.keys(due.body.values).length > 0 && sameRun(runOpen, due.body);
  const missingSizes = repeatsOpenRun ? [] : shownPlan?.rows.filter((row) => row.value === null && shownPlan.blocking.includes(row.label)
    && !(row.key in shownValues)).map((row) => row.label) ?? [];
  const loadProblem = sourceProblem || (incoming && !incoming.action.load_permitted ? "Загрузка задания вам не разрешена" : "")
    || (!canWrite ? refusal() : "") || (!old && (live?.alarm.tone === "danger" || live?.alarm.tone === "warn") ? "Устраните аварию на станке" : "")
    || (missingSizes.length ? `Не заданы параметры: ${missingSizes.join(", ")}` : "")
    || (shownPlan?.marking?.blocking.length ? "Маркировка из ЭТК с ошибкой — исправьте ЭТК" : "")
    || (shownPlan?.group_id && shownPlan.done_unknown && due?.body.values?.total_set === undefined ? COUNT_UNKNOWN : "")
    || (shownPlan?.group_id && (!shownPlan.expected_source || shownPlan.expected_active_run_id === undefined)
      ? "Обновите план и подтвердите загрузку ещё раз" : "")
    || openRunProblem;
  const planChanges = shownPlan ? planDiff(shownPlan) : {};
  // Partial resends keep the open run's dimensions and identity; the backend still adds ETK marking.
  const automaticKeys = new Set([...(repeatsOpenRun ? [] : ["length_mm", "order_number", "product"]),
    ...Object.keys(shownPlan?.marking ? planValues(shownPlan.marking) : {})]);
  const changes = due?.body.values ? { ...Object.fromEntries(Object.entries(planChanges).filter(([key]) => automaticKeys.has(key))), ...shownValues }
    : planChanges;
  /** Строки подтверждения «Параметр · На станке · Будет записано» для значений `values`. */
  const rowsOf = (values: Record<string, string>) => Object.entries(values).filter(([key]) => fields.has(key)).map(([key, value]) => {
    const field = fields.get(key)!;
    const after = field.kind === "mode" ? MODES.find(([code]) => code === value)?.[1] ?? value
      : field.kind === "bit0" ? SWITCH.find(([code]) => code === value)?.[1] ?? value
      : `${value}${field.unit ? ` ${field.unit}` : ""}`;
    return { key, label: key === "total_set" ? "Тираж задания" : field.label,
      before: key === "total_set" ? `${tirazh ?? EMPTY} шт` : shown(field), after };
  });
  // A value reverted to the machine's is sent only so the plan does not override it: not a difference to show.
  const changedRows = rowsOf(Object.fromEntries(Object.entries(changes)
    .filter(([key, value]) => !fields.has(key) || MARK_KEYS.includes(key) || key === "total_set" || differs(key, value)
      || (shownPlan ? blockingKeys(shownPlan) : []).includes(key))));
  const rowTable = (rows: ReturnType<typeof rowsOf>, empty: string) => rows.length ? <table className="machine-table" aria-label="Изменённые значения">
    <thead><tr><th>Параметр</th><th>На станке</th><th>Будет записано</th></tr></thead>
    <tbody>{rows.map((row) => <tr key={row.key}><th scope="row">{row.label}</th><td className="num">{row.before}</td><td className="num">{row.after}</td></tr>)}</tbody>
  </table> : <p>{empty}</p>;
  async function confirmJobLoad() {
    if ((!due && (!incoming || !source || !plan)) || loadProblem || !free || loadLock.current) return;
    loadLock.current = true;
    const attempt = ++loadAttempt.current;
    setCheckingLoad(true);
    try {
      if (incoming && source) {
        const result = await productionApi.operationMachineActions(incoming.taskId, incoming.operationId);
        if (!active.current || attempt !== loadAttempt.current) return;
        const current = result.actions.find((item) => item.etk_position === incoming.action.etk_position && item.equipment_id === equipmentId);
        if (!current || JSON.stringify(current.source) !== JSON.stringify(source)) {
          setSourceProblem(current?.blocker || "Задание изменилось — откройте инструкцию заново");
          return;
        }
        const fresh = await loadPlan({ group_id: source.group_id, length: source.length_mm });
        if (!active.current || attempt !== loadAttempt.current) return;
        // Discovery still sees the issued ETK; only its missing-input blocker can be resolved by staged values.
        const suppliedSizes = fresh.blocking.length > 0
          && blockingKeys(fresh).length === fresh.blocking.length
          && blockingKeys(fresh).every((key) => key in shownValues)
          && current.load_permitted && current.blocker === `В ЭТК не задано: ${fresh.blocking.join(", ")}`;
        if (!current.can_load && !suppliedSizes) {
          setMessage({ tone: "warn", text: current.blocker || "Станок сейчас не готов к загрузке" }); return;
        }
        // Include the source and active-run guards: identical values can still come from a newer source.
        if (JSON.stringify([fresh.rows, fresh.job, fresh.quantity, fresh.marking, fresh.blocking, fresh.expected_source, fresh.expected_active_run_id])
          !== JSON.stringify([shownPlan?.rows, shownPlan?.job, shownPlan?.quantity, shownPlan?.marking, shownPlan?.blocking,
            shownPlan?.expected_source, shownPlan?.expected_active_run_id])) {
          setPlan(fresh);
          setDue(null);
          setHeld(null);
          setMessage({ tone: "warn", text: "Параметры задания изменились — проверьте значения и подтвердите ещё раз" });
          return;
        }
      }
      const body = due?.body ?? (source ? { kind: "cutting" as const, group_id: source.group_id, length_mm: source.length_mm } : null);
      if (!body) return;
      if (body.kind === "cutting") {
        if (!shownPlan?.expected_source || shownPlan.expected_active_run_id === undefined) return;
        await sendRun({ ...body, expected_source: shownPlan.expected_source,
          expected_active_run_id: shownPlan.expected_active_run_id }, due?.values ?? planDiff(shownPlan));
      } else if (due) {
        await sendRun({ ...body, expected_active_run_id: due.activeRunId }, due.values);
      }
    } catch (reason) {
      setMessage({ tone: "danger", text: failureText(reason, "Задание не загружено") });
    } finally { loadLock.current = false; setCheckingLoad(false); }
  }

  /** Подтверждённая пачка значений одной командой записи (нет задания, которое надо начать). */
  async function sendBatch() {
    if (!batchDue || !control || !canWrite || !free || loadLock.current) return;
    loadLock.current = true;
    setSending(true);
    try {
      const command = await machineControlApi.write(inventory, batchDue, control.state);
      setInFlight({ id: command.id, at: Date.now() });
      setLastWrite({ id: command.id, keys: Object.keys(batchDue), values: batchDue });
      setBatchDue(null);
      setMessage(null);
      reloadControl();
    } catch (reason) {
      setMessage({ tone: "danger", text: operatorText(failureText(reason, "не записано")) });
    } finally { loadLock.current = false; setSending(false); }
  }

  // ——— Что ждёт записи ———
  const hasMarking = fields.has("marking");
  const markNow = hasMarking ? markMode(settledOf("marking"), settledOf("mark_by_step")) : null;
  const markSaved = hasMarking ? markMode(liveOf("marking"), liveOf("mark_by_step")) : null;
  const pendingKeys = Object.keys(edits).filter((key) => fields.has(key) && draftDiffers(key, edits[key]));
  const markLabel = (mode: MarkMode | null) => MARK_MODES.find(([code]) => code === mode)?.[1] ?? EMPTY;
  const quoted = (text: string) => (text ? `«${text}»` : "");
  const fieldWord = (key: string, raw: string) => {
    const field = fields.get(key)!;
    if (field.kind === "mode") return MODES.find(([code]) => code === raw)?.[1] ?? raw;
    if (field.kind === "bit0") return SWITCH.find(([code]) => code === raw)?.[1] ?? raw;
    if (field.kind === "text15") return quoted(raw) || EMPTY;
    const number = decimal(raw);
    return number === null ? raw : bare(number, field.unit);
  };
  const changeList = (keys: string[]): WriteChange[] => {
    const list: WriteChange[] = [];
    let markDone = false;
    for (const key of keys) {
      const field = fields.get(key)!;
      if (MARK_KEYS.includes(key)) {
        if (markDone) continue;
        markDone = true;
        const texts = ["mark_front", "mark_back", "mark_middle"].map((item) => settledOf(item)).filter(Boolean).map(quoted).join(" / ");
        list.push({ key: "marking", label: "Лазерная маркировка", before: markLabel(markSaved),
          after: [markLabel(markNow), texts].filter(Boolean).join(" "), unit: "" });
        continue;
      }
      // A pull follows its strip: «Зачистка конца 4,00 → 5,00 мм» already says it, the confirmation lists both.
      const stripOf = Object.entries(PULL_OF).find(([, pull]) => pull === key)?.[0];
      if (stripOf && keys.includes(stripOf)) continue;
      const before = key === "total_set" ? (tirazh === null ? EMPTY : String(tirazh)) : liveOf(key) ? fieldWord(key, liveOf(key)) : EMPTY;
      list.push({ key, label: key === "total_set" ? "Тираж" : field.label, before, after: fieldWord(key, edits[key]),
        unit: field.kind === "mode" || field.kind === "bit0" || field.kind === "text15" ? "" : field.unit });
    }
    return list;
  };
  const changeRows = changeList(pendingKeys);
  // The picked job is not on the machine yet: «Записать» starts it even when every value already matches.
  const jobNow = jobRequest();
  const unrun = !!jobNow && !(runOpen && sameRun(runOpen, jobNow)) && !incoming;
  const jobText = !unrun || !jobNow ? "" : jobNow.kind === "cutting"
    ? `Задание ${plan?.number ?? ""} · ${plan?.wire ?? ""} · ${(plan?.length_mm ?? jobNow.length_mm).replace(".", ",")} мм будет передано`
    : jobNow.kind === "manual" ? `Работа ${manualJob?.number ?? ""} будет передана` : `Провод ${wire || plan?.wire || ""} будет передан`;
  const pendingCount = changeRows.length || (unrun ? 1 : 0);
  const onPendingRef = useRef(onPending);
  onPendingRef.current = onPending;
  useEffect(() => { onPendingRef.current?.(pendingCount); }, [pendingCount]);
  // «Завершить» (here or on another screen) closed the run of the picked job: the finished job is not offered for
  // writing again — nothing stays picked, no draft stays pending; the queue shows what was cut.
  const seenRun = useRef<{ id: string; stage: string } | null>(null);
  useEffect(() => {
    const previous = seenRun.current;
    seenRun.current = runNow ? { id: runNow.id, stage: runNow.stage } : null;
    if (!runNow || runNow.stage !== "closed" || !previous || previous.id !== runNow.id || previous.stage === "closed") return;
    if (incoming || (jobNow && !sameRun(runNow, jobNow))) return;
    clearSelection();
  }, [runNow?.id, runNow?.stage]); // eslint-disable-line react-hooks/exhaustive-deps
  const missingNow = plan?.group_id && !incoming && unrun ? blockingKeys(plan).filter((key) => !(key in edits)) : [];
  const wireValues = () => {
    const values: Record<string, string> = Object.fromEntries(Object.entries(edits).filter(([key]) => fields.has(key)));
    for (const key of DRAWN) if (!(key in values) && fields.has(key)) values[key] = settledOf(key);
    return values;
  };
  const wireNotReady = jobNow?.kind === "wire" && unrun
    && ((decimal(wireValues().total_set ?? "") ?? 0) <= 0 || (decimal(wireValues().length_mm ?? "") ?? 0) <= 0);
  const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);
  // How the last write ended: «записывается…», «✓ Записано 11:46 и прочитано обратно», the refusal.
  const lastRow = lastWrite ? commands.find((command) => command.id === lastWrite.id) : undefined;
  // «Тираж» of an open run went as pieces (total − done) and the field shows the run's total: its read-back is the
  // run's own counter check, not this comparison.
  const readBack = !!lastWrite && lastWrite.keys.every((key) => !fields.has(key) || (key === "total_set" && (tirazh === null || !!runOpen))
    || !liveOf(key) || !draftDiffers(key, lastWrite.values[key]));
  const outcome: WriteOutcome | null = !lastWrite ? null
    : !lastRow ? (inFlight?.id === lastWrite.id ? { kind: "writing" } : null)
    : OPEN.includes(lastRow.status) ? { kind: "writing" }
    : lastRow.status === "done" ? { kind: "done", at: clock(lastRow.finished_at), verified: readBack }
    : { kind: "failed", text: commandResult(lastRow).text.replace(/^отказ: /, "") };
  // Between «command done» and «the poll shows the new values» nothing is in flight but the edits still differ: the
  // button stays closed (a second press would write the same changes again) until the read-back or SETTLE_MAX_MS.
  // Derived from the command itself in this render: the first render that sees it done already counts as settling and
  // starts the wait (no frame with the button open before an effect could record it).
  const lastDone = !!lastWrite && lastRow?.status === "done";
  if (lastDone && settledAt?.id !== lastWrite!.id) setSettledAt({ id: lastWrite!.id, at: Date.now() });
  const settling = lastDone && !readBack && (settledAt?.id !== lastWrite!.id || Date.now() - settledAt.at < SETTLE_MAX_MS);
  const writeWhy = old ? "Запись — когда станок на связи" : !canWrite ? capital(refusal())
    : !free ? "Дождитесь конца записи" : settling ? "Ждём, пока станок покажет записанные значения"
    : planLoading || (unrun && jobNow?.kind === "cutting" && !plan?.group_id) ? "Расчёт параметров…"
    : missingNow.length ? `Не заданы параметры: ${plan!.rows.filter((row) => missingNow.includes(row.key)).map((row) => row.label).join(", ")}`
    : tirageUnknown && unrun && !("total_set" in edits) ? COUNT_UNKNOWN
    : wireNotReady ? "Укажите положительные длину и тираж"
    : plan?.marking?.blocking.length && unrun ? "Маркировка из ЭТК с ошибкой — исправьте ЭТК"
    : differentJob ? openRunProblem : "";

  /** «Записать в станок…»: задание без открытого прогона (или тираж открытого) — прогоном, иначе — пачкой; до команды —
   *  подтверждение «было → станет». */
  async function writeAll() {
    if (writeWhy || !pendingCount) return;
    // A marking change goes with every register of its mode, also those equal to the machine's (the clears included).
    const markingPending = pendingKeys.some((key) => MARK_KEYS.includes(key));
    const typed = Object.fromEntries([...pendingKeys, ...(markingPending ? Object.keys(edits).filter((key) => MARK_KEYS.includes(key) && fields.has(key)) : [])]
      .map((key) => [key, edits[key]]));
    setMessage(null);
    if (jobNow && (unrun || "total_set" in typed)) {
      if (jobNow.kind === "wire") {
        // An open run takes «Тираж» as pieces (total − done); an unrun wire is sent as typed.
        const values = unrun ? wireValues() : pieces(wireValues(), jobNow);
        if (values === null) {
          setMessage({ tone: "warn", text: "Счётчик станка не прочитан — повторите, когда станок на связи" });
          return;
        }
        await runJob({ kind: "wire", wire: jobNow.wire, values }, values, jobNow.wire);
      } else if (jobNow.kind === "cutting" && plan?.group_id && unrun) {
        const staged = Object.fromEntries(Object.entries(edits).filter(([key]) => fields.has(key)));
        const fromPlan = planDiff(plan);
        // Nothing but what the plan itself gives: the job goes plain and the server derives the same values from the ETK.
        if (Object.keys(fromPlan).every((key) => staged[key] === fromPlan[key]) && Object.keys(staged).every((key) => key in fromPlan)) {
          await runJob({ kind: "cutting", group_id: plan.group_id, length_mm: query.current?.length ?? plan.length_mm }, fromPlan, plan.wire, plan);
        } else await jobRun(plan, staged);
      } else {
        const values = pieces(typed, jobNow);
        if (values === null) {
          setMessage({ tone: "warn", text: "Счётчик станка не прочитан — повторите, когда станок на связи" });
          return;
        }
        await runJob(Object.keys(values).length ? { ...jobNow, values } : jobNow, values, plan?.wire);
      }
      return;
    }
    setBatchDue(typed);
  }

  // The job from an instruction is not on the machine until «Загрузить в станок»: the machine still holds another
  // wire's values, which must not be saved as this wire's setting.
  const rememberWhy = !plan?.wire ? "выберите задание или провод" : !linkUp ? "нужна связь со станком"
    : incoming && !(runOpen && jobNow && sameRun(runOpen, jobNow)) ? "сначала «Загрузить в станок»"
    : pendingCount > 0 ? "сначала «Записать в станок»" : outcome?.kind === "writing" ? "идёт запись"
    : outcome?.kind === "failed" ? "последняя запись не прошла" : "";
  const recipeText = recipeVersion !== null ? `версия ${recipeVersion}${recipeAt ? ` от ${formatMoment(recipeAt).split(" ")[0]}` : ""}`
    : plan?.wire ? "настройки ещё нет" : "";

  // Маркировка: режим — с регистров станка (то, что ждёт записи, видно сразу); поля — под проводом на чертеже.
  const markText = (key: string, label: string) => <MarkText key={key} id={`ob019-${key}`} label={label}
    name={fields.get(key)?.label ?? label} value={valueOf(key)} dirty={key in drafts} disabled={!fields.has(key) || !canEdit}
    old={old} note={fieldNote(key)} onChange={(value) => setDrafts((current) => ({ ...current, [key]: value }))}
    onCommit={(value) => commitText(key, value)} onCancel={() => setDrafts((current) => without(current, [key]))} />;
  const markSegment = <Ob019MarkingBlock mode={markNow} disabled={!hasMarking || !canEdit} old={old}
    note={fieldNote("marking")} plan={plan?.marking ?? null} onPick={(mode) => commitBatch(modeValues(mode, settledOf))} />;
  const markRow = hasMarking ? <Ob019MarkingRow mode={markNow} text={markText} number={(key, label) => input(key, label, "", true)} segment={markSegment} /> : null;

  // The job just picked, before its run shows up in «Выполнение задания»: its write in words — «записывается…» or the
  // refusal (said there, not again in «Что режем»; a size still missing is said at the fields).
  const jobPicked = !!choice && choice !== NEW_MANUAL;
  const runSent = !!inFlight && lastWrite?.id === inFlight.id && runNow?.id !== inFlight.id && !!jobNow;
  const refusedPick = jobPicked && message?.tone === "danger" ? message : null;
  const pickNote = !jobPicked ? null : refusedPick ? { tone: "danger", text: refusedPick.text }
    : due && confirmLoad ? { tone: "warn", text: "Проверьте значения и подтвердите загрузку" }
      : planLoading || runSent ? { tone: "info", text: planLoading ? "Расчёт параметров…" : "записывается на станок…" } : null;
  // Unknown register meanings remain read-only and hidden; known editable settings stay reachable.
  const fieldsOf = (prefix: string) => [...fields.keys()].filter((key) => key.startsWith(prefix));
  const anyOn = (keys: string[]) => keys.some((key) => { const value = fields.get(key)?.value; return typeof value === "number" ? value > 0 : value === true; });
  const brief = (keys: string[]) => keys.filter((key) => fields.get(key)?.read).slice(0, 2)
    .map((key) => `${fields.get(key)!.label.toLowerCase()} ${shown(fields.get(key)!)}`).join(", ");
  const innerKeys = fieldsOf("inner_");
  const splitKeys = fieldsOf("split_");
  const coilKeys = fieldsOf("coil_").filter((key) => key !== "coil_speed");
  const markingKeys = ["mark_tail_mm", "mark_head_mm", "mark_hold_s", "mark_roll_speed", "mark_char_mm",
    "mark_font", "mark_bold", "mark_divider", "mark_turn_front", "mark_turn_middle", "mark_turn_back", "mark_drop_mm"];
  const extraSettings = [
    { title: "Внутренний слой", keys: innerKeys, sum: innerKeys.length ? (anyOn(innerKeys) ? "включён" : "выключен") : "" },
    { title: "Средняя зачистка", keys: ["middle_strip", ...(middle ? ["middle_end_fix_mm", "middle_dia_fix_mm"] : [])],
      sum: fields.has("middle_strip") ? (middle ? "включена" : "выключена") : "" },
    { title: "Разделение жил", keys: splitKeys, sum: splitKeys.length ? (anyOn(splitKeys) ? "включено" : "выключено") : "" },
    { title: "Намотка", keys: coilKeys, sum: coilKeys.length ? (anyOn(coilKeys) ? "включена" : "выключена") : "" },
    { title: "Настройка маркировки", keys: markingKeys, sum: brief(markingKeys) },
    { title: "Скорости", keys: SPEED_KEYS, sum: brief(SPEED_KEYS) },
  ];
  const completed = !!runOpen && runOpen.quantity !== null && runOpen.done !== null && runOpen.done >= runOpen.quantity
    || !runOpen && target !== null && target > 0 && counter !== null && counter >= target;
  // The queue row of the job on the machine: while it runs, only that row stays (the job changes after «Новый тираж»).
  const runChoice = runOpen?.kind === "cutting" ? choices?.find((item) => item.group_id === runOpen.group_id
    && decimal(item.length_mm) === decimal(runOpen.length_mm ?? "")) ?? null : null;
  const selectedKey = choice || runChoice?.key || "";
  const wireInfo = wires?.find((item) => item.label === wire);
  const sectionTitle = plan ? `Параметры · ${plan.wire} · ${plan.length_mm.replace(".", ",")} мм` : runOpen ? `Параметры · ${runOpen.label}` : "Параметры";
  const lockedHint = control && !old && !control.can_edit ? "Изменять значения станка вам не разрешено"
    : runningText || (control && !old && control.problem ? `Изменения не записываются: ${operatorText(control.problem)}` : "")
    || (old ? "«было» — что стояло на станке" : "жёлтым — отличается от станка; остальное уже на станке");
  const quietTrial = busyState !== null ? "— когда станок стоит: отрежьте 1–3 шт в режиме «Один цикл» и измерьте"
    : old ? "— когда станок на связи: поправка считается от значения на станке" : "";
  return <section className="machine-settings ob019-body" aria-label="Настройки станка">
    {incoming && <section className="machine-block" aria-label="Задание из инструкции">
      <h3>Операция ЭТК {incoming.action.etk_position} · из задания</h3>
      {sourceProblem && <p className="error-banner" role="alert">{sourceProblem}</p>}
      {planLoading && <p className="empty">Расчёт параметров…</p>}
      {plan && <>
        <p>{plan.number} · {plan.wire} · длина {plan.length_mm} мм · тираж {plan.quantity ?? EMPTY} шт</p>
        {source && <ul>{source.members.map((member) => <li key={`${member.task_id}:${member.operation_id}`}>{member.item} · {member.quantity} шт</li>)}</ul>}
        <button type="button" className="primary" disabled={Boolean(loadProblem) || !free || checkingLoad} onClick={() => setConfirmLoad(true)}>Загрузить в станок</button>
        {loadProblem && !sourceProblem && <p className="warning-inline">{loadProblem}</p>}
        {differentJob && <button type="button" className="secondary" onClick={openRunningJob}>К заданию на станке</button>}
      </>}
    </section>}
    {confirmLoad && (shownPlan || due) && !sourceProblem && <PageWindow label="Загрузить в станок" close={dismissLoad} size="s">
      <section className="panel machine-card">
      <h2>Загрузить в станок · {inventory}</h2>
      {shownPlan ? <p>{shownPlan.number} · {shownPlan.wire} · {shownPlan.length_mm} мм · {shownPlan.quantity ?? EMPTY} шт</p>
        : due?.body.kind === "wire" ? <p>{due.body.wire} · {due.values.length_mm || runOpen?.length_mm} мм · {due.values.total_set} шт</p>
          : <p>{manualJob?.number} · {manualJob?.wire} · {manualJob?.length_mm} мм · {manualJob?.quantity_planned ?? EMPTY} шт</p>}
      <p>Задание на станке: {due ? due.label || (due.activeRunId ? runNow?.label || "Открытое задание" : "нет")
        : shownPlan?.expected_active_run_id ? runNow?.label || "Открытое задание" : "нет"}</p>
      {source && <ul>{source.members.map((member) => <li key={`${member.task_id}:${member.operation_id}`}>{member.item} · {member.quantity} шт</li>)}</ul>}
      {rowTable(changedRows, "Параметры совпадают. Будет загружено выбранное задание.")}
      {loadProblem && <p className="warning-inline">{loadProblem}</p>}
      {message && <p className={`tone-${message.tone}`} role="status">{message.text}</p>}
      <div className="machine-actions">
        {differentJob && <button type="button" className="secondary" disabled={sending} onClick={openRunningJob}>К заданию на станке</button>}
        <button type="button" className="secondary" disabled={sending} onClick={dismissLoad}>Отмена</button>
        <button type="button" className="primary" disabled={Boolean(loadProblem) || !free || checkingLoad} onClick={() => void confirmJobLoad()}>
          {checkingLoad ? "Проверка…" : "Подтвердить загрузку"}</button>
      </div>
      </section>
    </PageWindow>}
    {overDue && <PageWindow label="Сверх задания" close={() => { if (!sending) setOverDue(null); }} size="confirm">
      <section className="panel machine-card ob019-touch">
        <h2>Сверх задания +{overDue.excess} шт — подтвердить</h2>
        <p className="ob019-dialog-note">Проверка тиража: сколько ещё осталось нарезать по группе резки.</p>
        <p>Введённый тираж больше, чем осталось сделать по заданию. Лишние штуки запишутся в журнал как «сверх задания».</p>
        <div className="machine-actions">
          <button type="button" className="secondary" disabled={sending} onClick={() => setOverDue(null)}>Отмена</button>
          <button type="button" className="primary" disabled={sending || loadLock.current}
            onClick={() => void sendRun(overDue.body, overDue.values, overDue.excess)}>Подтвердить</button>
        </div>
      </section>
    </PageWindow>}
    {batchDue && <PageWindow label="Записать в станок" close={() => { if (!sending) setBatchDue(null); }} size="confirm">
      <section className="panel machine-card">
        <h2>Записать в станок · {inventory}</h2>
        {rowTable(rowsOf(batchDue), "Значения совпадают со станком.")}
        {writeWhy && <p className="warning-inline">{writeWhy}</p>}
        {message?.tone === "danger" && <p className="error-banner" role="alert">{message.text}</p>}
        <div className="machine-actions">
          <button type="button" className="secondary" disabled={sending} onClick={() => setBatchDue(null)}>Отмена</button>
          <button type="button" className="primary" disabled={!canWrite || !free || sending} onClick={() => void sendBatch()}>Подтвердить запись</button>
        </div>
      </section>
    </PageWindow>}
    {confirmReset && <PageWindow label="Новый тираж" close={() => { if (!sending) setConfirmReset(null); }} size="confirm">
      <section className="panel machine-card">
        <h2>Новый тираж</h2>
        <p>{confirmReset.description}</p>
        {confirmReset.counters && (confirmReset.counters.total > 0 || confirmReset.counters.batch > 0) &&
          <label className="machine-check">
            <input type="checkbox" checked={confirmReset.zero} disabled={sending}
              onChange={(event) => setConfirmReset({ ...confirmReset, zero: event.target.checked })} />
            {" "}Обнулить счётчик (сделано {formatNumber(confirmReset.counters.total)})
          </label>}
        {confirmReset.zero && confirmReset.counters
          ? <p><strong className="tnum">{resetCountersText(confirmReset.counters.total, confirmReset.counters.batch)}</strong>.
            Тираж станет 0, маркировка и связь с заданием будут сняты.</p>
          : <p>Тираж станет 0, маркировка и связь с заданием будут сняты. Общий счётчик станка сохранится.</p>}
        {message?.tone === "danger" && <p className="error-banner" role="alert">{message.text}</p>}
        <div className="machine-actions">
          <button type="button" className="secondary" disabled={sending} onClick={() => setConfirmReset(null)}>Отмена</button>
          <button type="button" className="primary" disabled={!canWrite || !free || sending} onClick={() => void resetJob()}>Подтвердить новый тираж</button>
        </div>
      </section>
    </PageWindow>}
    {error && <div className="error-banner" role="alert">{error}</div>}

    <section className="sec" aria-label="Что режем">
      <div className="sec-head"><span className="step">1</span><h3>Что режем</h3>
        <div className="tabs" role="tablist" aria-label="Что режем">
          <button type="button" role="tab" aria-selected={tab === "queue"} className={tab === "queue" ? "on" : undefined}
            onClick={() => setTab("queue")}>Очередь станка<span className="cnt">{choices?.length ?? 0}</span></button>
          <button type="button" role="tab" aria-selected={tab === "wire"} className={tab === "wire" ? "on" : undefined}
            onClick={() => setTab("wire")}>Провод вручную</button>
        </div>
        <span className="sp" />
        <span className="hint">{runOpen ? "сменить задание — после «Стоп по сети» и «Новый тираж»" : "группы резки из ЭТК на площадке станка"}</span>
      </div>
      {tab === "queue"
        ? <Ob019Queue choices={choices} choice={selectedKey} onPick={pickJob} only={runOpen && runChoice ? runChoice.key : undefined}
          inventory={inventory} canFix={!!control?.can_edit} onFixed={() => { reloadChoices(); reloadRun(); }}
          disabled={Boolean(incoming) || busyWriting || !!resetPending || !!runOpen} />
        : <div className="way">
          <Ob019WirePicker wires={wires} value={wire || plan?.wire || ""} onPick={pickWire}
            disabled={!!runOpen || Boolean(incoming) || busyWriting || !!resetPending} />
          {runOpen && <span className="machine-muted">Сменить провод — «Новый тираж»</span>}
          {wireInfo && <span className="machine-muted">
            {[wireInfo.conductor_mm ? `Ø жилы ${wireInfo.conductor_mm} мм` : "", wireInfo.has_recipe ? "есть настройка" : "настройки ещё нет"].filter(Boolean).join(" · ")}
          </span>}
          {(runManual || started) && !runOpen && <button type="button" className="secondary" disabled={busyWriting || !!resetPending}
            onClick={() => pickJob(manualKey((runManual ?? started)!.id))}>Продолжить работу {(runManual ?? started)!.number}</button>}
        </div>}
      <div className="q-foot">
        {!runOpen && !incoming && tab === "queue" && <span>Выбрал строку — ниже её значения, на станок ничего не уходит до «Записать в станок»</span>}
        {plan?.group_id && <span>Заказ {plan.job.order_number || EMPTY} · провод {plan.wire}</span>}
        <div className="machine-actions">
          <button type="button" className="secondary" disabled={!canWrite || !free || !!resetPending}
            onClick={() => setConfirmReset({ activeRunId: runOpen?.id ?? null, state: control?.state ?? null, zero: false,
              counters: counter !== null && typeof live?.job?.batch_finished === "number"
                ? { total: counter, batch: live.job.batch_finished } : null,
              description: runOpen ? `${runOpen.label}: сделано ${runOpen.done ?? EMPTY} шт. Результат сохранится в журнале.`
                : `Текущий тираж: осталось ${left ?? EMPTY} шт.` })}>Новый тираж</button>
          {completed && <span className="machine-muted">Тираж готов — подготовьте новый</span>}
          {resetPending && <span className="machine-muted" role="status">Подготовка нового тиража…</span>}
        </div>
      </div>
      {plan && (unrun || incoming) && blockingKeys(plan).some((key) => !(key in (incoming ? held ?? {} : edits))) && <p className="warning-inline" role="status">
        В ЭТК не задано: {plan.blocking.join(", ")} — введите на чертеже{incoming ? " и подтвердите загрузку" : ""}
      </p>}
      {message && !refusedPick && <p className={`machine-message tone-${message.tone}`} role="status">{message.text}</p>}
    </section>

    <section className="sec" aria-label="Параметры">
      <div className="sec-head"><span className="step">2</span><h3>{sectionTitle}</h3>
        {recipeAt && plan?.wire && <span className="chip">настройка провода от {formatMoment(recipeAt).split(" ")[0]}</span>}
        <span className="sp" /><span className="hint">{lockedHint}</span></div>
      <Ob019WireDrawing middle={middle} field={drawn} markRow={markRow}
        marks={{ mode: markNow, count: markCount(size("length_mm"), size("mark_step_mm")) }}
        sizes={{ strip_front: size("strip_front_mm"), pull_front: size("pull_front_mm"), strip_back: size("strip_back_mm"),
          pull_back: size("pull_back_mm") }} />
      <div className="jobrow">
        {input("total_set", "Тираж",
          runOpen && runOpen.done !== null && runOpen.quantity !== null
            ? `сделано ${formatNumber(runOpen.done)} · осталось ${formatNumber(Math.max(runOpen.quantity - runOpen.done, 0))}` : "")}
        {input("batch_set", "Пучок", typeof job?.batch_finished === "number" ? `сделано ${formatNumber(job.batch_finished)}` : "")}
        {input("mode", "Режим")}
        {fields.has("batch_delay_s") && input("batch_delay_s", "Пауза между пучками")}
      </div>
      <div ref={runPanel} tabIndex={-1} aria-label="Текущее задание"><Ob019RunJob inventory={inventory} equipmentId={equipmentId} picker={false} live={live} state={runState} choices={choices}
        choice={choice} onPick={pickJob} reload={reloadRun} pickNote={pickNote}
        onStarted={(job) => { setStarted(job); setChoice(manualKey(job.id)); setWire(""); query.current = null;
          setPlan(null); pickManual(job); }} /></div>
      <Ob019WriteBar changes={changeRows} outcome={outcome} why={writeWhy} canWrite={!writeWhy && free} jobText={jobText}
        onWrite={() => void writeAll()} />
    </section>

    {control && <Ob019Correction inventory={inventory} control={control} plan={plan} machine={machine} linkUp={linkUp}
      onSaved={afterCorrection} quiet={quietTrial}>
      <Ob019Remember wire={plan?.wire ?? ""} version={recipeText} enabled={!rememberWhy && !!equipmentId} why={rememberWhy} busy={recipeBusy}
        note={recipeNote} onRemember={() => void remember()} />
    </Ob019Correction>}

    <div className="folds">
      {extraSettings.map(({ title, keys, sum }) => keys.some((key) => fields.has(key)) && <details key={title} className="machine-extra">
        <summary>{title}{sum && <span className="fold-sum"> · {sum}</span>}</summary>
        <div className="machine-extra-fields">{keys.filter((key) => fields.has(key)).map((key) => input(key, fields.get(key)!.label))}</div>
      </details>)}
      <details className="machine-extra" onToggle={(event) => setJournalOpen(event.currentTarget.open)}>
        <summary>Журнал станка<span className="fold-sum"> · последних записей: {commands.length}</span></summary>
        {journalOpen && <div className="machine-journal">
          {controlError && <p className="error-banner" role="alert">{controlError}</p>}
          {!control && !controlError && <p className="empty">Загрузка…</p>}
          {control && !commands.length && <p className="empty">Записей пока нет</p>}
          <ul className="machine-commands" aria-label="Последние записи">
            {commands.slice(0, 10).map((command) => <CommandLine key={command.id} command={command} />)}
          </ul>
          {equipmentId && <WorkJournal equipmentId={equipmentId} />}
        </div>}
      </details>
    </div>
  </section>;
}
