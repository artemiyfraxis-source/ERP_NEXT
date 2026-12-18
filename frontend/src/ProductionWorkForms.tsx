import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { ApiError, overInputsRefusal, productionApi, type OverInputsRefusal, type Principal, type ProductionBox, type ProjectTechcard, type EtkSetupUnit, type TaskMachineActions, type ProductionMaterialSource, type EtkRevisionNotice, type ProductionOperation, type ProductionOutput, type ProductionTask, type ProductionWorkSession } from "./api";
import { EtkSheet } from "./ProjectEtk";
import { useNarrow } from "./EtkSheetShell";
import type { MarkSerialRange } from "./markSerial";
import { formatMoment, formatNumber, formatQty, plural } from "./format";
import { AutoTextarea } from "./AutoTextarea";
import { StatusChip } from "./StatusChip";
import { BoxLabelPanel, BoxName, boxTitle } from "./BoxLabel";
import { feedsText, isFirst, previousStage, taskItemLabel } from "./productionGraph";
import { stepKey } from "./productionShared";
import { parseDecimal } from "./decimalInput";
import { CountStepper, wholePieces } from "./CountStepper";
import { requirementsOf } from "./PfTaskBlocks";
import { PageWindow } from "./PageWindow";
import { canSee } from "./navigation";
import { useOwnQuestion, useUnsavedGuard } from "./EditSection";
import "./productionWork.css";

// ЭТК операции для монтажника: выданная карта проекта и изделия, только чтение, открыта на этой операции — в окне поверх
// списка (владелец 16.10: раскрытая в списке ЭТК сдвигала карточки; правило «правка и карточки — окнами»).
/** Сообщение монтажнику: карта получила новую ревизию, а задание идёт по своей; нет закреплённой ревизии — почему показана текущая. */
export function etkRevisionNotice(revision: EtkRevisionNotice | undefined): string {
  if (!revision) return "";
  if (revision.newer && revision.pinned != null) return `Есть новая ревизия ТК ${revision.current} — задание идёт по ревизии ${revision.pinned}`;
  return revision.fallback ?? "";
}

export function OperationEtk({ principal, task, operation, title, subtitle, close, allowMachineLoad, children, bench = false, footer, aside, menuExtra }: { allowMachineLoad: boolean; principal: Principal; task: Pick<ProductionTask, "id">; operation: Pick<ProductionOperation, "id">; title: string; close: () => void;
  /** Строка под заголовком окна: задание, этап, КБ, ревизия. */
  subtitle?: string;
  /** Подробности работы из «Моих заданий» (план, срок, «вместе с», версия шаблона): у стола — свёрнутой строкой. */
  children?: ReactNode;
  /** ЭТК у стола (редизайн 10.12, макет «ЭТК у монтажника»): открывается на «Ходе операции», слева оглавление 1–6,
   *  схема ПФ и станки задания — свёрнутыми строками ниже операции. */
  bench?: boolean;
  /** Закреплённая строка действий окна: «Начать» / «Сдать…» той же работы — не закрывая ЭТК вручную. */
  footer?: ReactNode;
  /** Над операцией, не свёрнуто: открытый простой работы с «Закончить простой». */
  aside?: ReactNode;
  /** Планшет и телефон: то, что окно добавляет в «⋯» шапки (на телефоне — «Простой…» вместо кнопки в нижней строке). */
  menuExtra?: ReactNode }) {
  // Макеты 04/05: до 1100 px — одна шапка окна и «⋯» с режимом и печатью; до 700 px режим — внутри «⋯».
  const compact = useNarrow(1101) && bench;
  const phone = useNarrow(701);
  const [menuHost, setMenuHost] = useState<HTMLElement | null>(null);
  const [view, setView] = useState<{ card: ProjectTechcard; focus: { position: number; code: string }; revision?: EtkRevisionNotice; serial?: MarkSerialRange } | undefined>(undefined);
  const [units, setUnits] = useState<EtkSetupUnit[]>([]);
  const [machineActions, setMachineActions] = useState<TaskMachineActions | null>(null);
  const [machineError, setMachineError] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    productionApi.operationEtk(task.id, operation.id)
      .then((result) => { if (live) setView(result); })
      .catch((reason) => { if (live) setError(reason instanceof Error ? reason.message : "ЭТК не открылась"); });
    productionApi.operationMachineActions(task.id, operation.id)
      .then((result) => { if (live) setMachineActions(result); })
      .catch((reason) => { if (live) setMachineError(reason instanceof Error ? reason.message : "Состояние оборудования не загружено"); });
    // Set-up units are optional: a failed fetch leaves the pool text «любой свободный …».
    productionApi.operationEtkUnits(task.id, operation.id)
      .then((result) => { if (live) setUnits(result.units ?? []); })
      .catch(() => { if (live) setUnits([]); });
    return () => { live = false; };
  }, [task.id, operation.id]);
  // Только чтение: правка и пересборка ЭТК — у технолога.
  // Журнал ревизий читает «Техкарты проектов»: у монтажника этого права нет, и запрос 403 в консоли не нужен — только тем, кто его имеет.
  const viewer: Principal = { ...principal, permissions: { myops: "view", ...(canSee(principal, "techcards") ? { techcards: "view" as const } : {}) } };
  const body = useRef<HTMLDivElement>(null);
  const [sections, setSections] = useState<Array<{ label: string; element: HTMLElement }>>([]);
  const [current, setCurrent] = useState("");
  // Оглавление — по блокам, которые операция действительно показывает (эскиза или результата бывает нет); окно сразу
  // на «Ходе операции» (нет хода — на первом блоке).
  useEffect(() => {
    if (!bench || !view) return;
    // Оглавление есть только у карточки «Полный по СТО»; «У станка» — один лист с рисунком сверху, без оглавления.
    // Режим меняют переключателем внутри листа (`data-etk-mode`), поэтому оглавление пересобирается по нему.
    const scan = (scroll: boolean) => {
      const root = body.current?.querySelector(".etk-op");
      if (!root) { setSections([]); return; }
      const found = Array.from(root.querySelectorAll<HTMLElement>(":scope > section.etk-sec[aria-label], :scope > details.etk-defects[aria-label]"))
        .map((element) => {
          const label = element.getAttribute("aria-label") ?? "";
          const count = element.matches("details") ? (element.querySelector("summary .etk-sec-hint")?.textContent?.match(/^\d+$/)?.[0] ?? element.querySelector("summary")?.textContent?.match(/·\s*(\d+)/)?.[1]) : undefined;
          return { label: label === "Типовые дефекты" ? `Дефекты${count ? ` · ${count}` : ""}` : label, element };
        });
      setSections(found);
      const start = found.find((item) => item.label === "Ход операции") ?? found[0];
      // Только подвести: свёрнутый сотрудником блок не раскрывать (его выбор помнится, etkFold.tsx).
      if (scroll && start) show(start, false);
    };
    const frame = requestAnimationFrame(() => scan(true));
    const watched = body.current;
    const observer = typeof MutationObserver === "function" && watched ? new MutationObserver(() => requestAnimationFrame(() => scan(true))) : null;
    observer?.observe(watched as HTMLElement, { attributes: true, attributeFilter: ["data-etk-mode"], subtree: true });
    return () => { cancelAnimationFrame(frame); observer?.disconnect(); };
  }, [bench, view]); // eslint-disable-line react-hooks/exhaustive-deps
  function show(item: { label: string; element: HTMLElement }, open = true) {
    const fold = item.element.matches("details") ? item.element as HTMLDetailsElement : item.element.querySelector("details");
    if (open && fold && !fold.open) fold.open = true;
    item.element.scrollIntoView?.({ block: "start" });
    setCurrent(item.label);
  }
  const sheet = view && <EtkSheet card={view.card} principal={viewer} onChange={() => undefined} focus={view.focus} progressTask={Array.isArray((task as Partial<ProductionTask>).operations) ? task as ProductionTask : undefined} task bench={bench} headMenu={compact ? { host: menuHost, phone, extra: phone ? menuExtra : undefined } : undefined} taskId={task.id} machineActions={machineActions} machineError={machineError} allowMachineLoad={allowMachineLoad} serial={view.serial} units={units} sketchSource={{
    list: () => productionApi.operationEtkSketches(task.id, operation.id),
    url: (key, at) => productionApi.operationEtkSketchUrl(task.id, operation.id, key, at),
  }} />;
  return <div className={`panel mo-etk${bench ? " mo-etk-bench" : ""}`}>
    <div className="manual-stock-head"><div><h2>{title}</h2>{subtitle && <small>{subtitle}</small>}</div>
      {compact && <span className="etk-head-host" ref={setMenuHost} />}
      <button type="button" className="win-x" aria-label="Закрыть" onClick={close}>×</button></div>
    {error && <div className="error-banner" role="alert">{error}</div>}
    {!error && !view && <div className="empty">Загрузка…</div>}
    {view && etkRevisionNotice(view.revision) && <div className="warning-inline" role="status">{etkRevisionNotice(view.revision)}</div>}
    {bench ? <div className={sections.length ? "etk-bench" : "etk-bench etk-bench-flat"}>
      {sections.length > 0 && <nav className="etk-bench-nav" aria-label="Содержание операции">
        {sections.map((item, index) => <button key={item.label} type="button" className={item.label === current ? "on" : undefined} aria-current={item.label === current ? "true" : undefined}
          onClick={() => show(item)}><span className="etk-sec-n">{index + 1}</span>{item.label}</button>)}
      </nav>}
      <div className="etk-bench-body" ref={body}>
        {aside}
        {sheet}
        {/* Макет 04/05: рисунок и числа первыми, «О работе» — под листом. */}
        {children && <details className="etk-bench-more mo-job-more"><summary>О работе: план, срок, кто ещё, версия ЭТК</summary>{children}</details>}
      </div>
    </div> : <>{children}{sheet}</>}
    {footer && <div className="win-foot etk-bench-foot">{footer}</div>}
  </div>;
}

export function goodPrefill(remaining: string | undefined, inputLimit: string | null | undefined): string {
  if (!remaining) return "";
  if (inputLimit == null || inputLimit === "") return remaining;
  const left = Number(remaining), limit = Number(inputLimit);
  if (!Number.isFinite(left) || !Number.isFinite(limit)) return remaining;
  // Во взятых коробках хватает на дробь штук (на одну — 2 или 3 входных): вписывается целое, что из них выйдет.
  const whole = Math.floor(limit + 1e-9);
  return whole < left ? String(Math.max(0, whole)) : remaining;
}

/** Входных штук в коробках по пределу в штуках выхода (сервер: в коробках ÷ per_unit), без хвоста деления. */
export const inputPieces = (limit: number, perUnit: number) => Math.round(limit * perUnit * 1000) / 1000;
/** Сколько целых штук выхода дают коробки. */
const wholeOf = (limit: number) => Math.floor(limit + 1e-9);

const pcs = (value: number) => String(value).replace(".", ",");
/** Больше миллиона штук за одну сдачу не бывает (как у ручной выработки на сервере) — и число не уйдёт как «1e+21». */
const MAX_PIECES = 1_000_000;


export type HandInLimits = { limit?: number | null; left?: number | null; share?: number | null; run?: number | null;
  /** Сборка (входов несколько): нехватка одного из входов — отказ целиком, как на сервере (`take_inputs`). */
  assembly?: boolean;
  /** Этап-вход ещё не сдал всё нужное: «этап 1 сдал 37 из 40: ещё 3 шт не сданы» — к предупреждению о сдаче сверх коробок. */
  openSource?: string;
  /** Входных штук на одну штуку выхода у единственного входа (1 — цепочка). Не 1 — окно говорит о коробках во входных
   *  штуках, как их видят в коробке («в коробках 10 шт — хватает на 3 шт»), вводят по-прежнему целые штуки выхода. */
  perUnit?: number };

/** «в коробках 10 шт — хватает на 3 шт» (на одну — 3 входных); при 1 на одну — просто «37 шт». */
export function boxesText(limit: number, perUnit = 1): string {
  return perUnit === 1 ? formatQty(limit, "шт") : `${formatQty(inputPieces(limit, perUnit), "шт")} — хватает на ${formatQty(wholeOf(limit), "шт")}`;
}

/** Проверка сдачи до запроса (сервер проверяет то же сам): `block` — «Сдать» серая с причиной; `confirm` — сдать можно
 *  после галочки «Подтверждаю»; `warn` — сдать можно. `run` — сколько ещё можно сдать по заданию (нужно − сдано: выше
 *  сервер отказывает), `limit` — сколько во взятых коробках, `left` — остаток этапа (число сервера, без своей доли),
 *  `share` — остаток своей доли (тоже число сервера). Владелец (пока цех пробует): больше, чем в коробках, — предупреждение
 *  с подтверждением, не отказ; отказ — только сверх задания. */
export function handInCheck(good: string, defect: string, { limit = null, left = null, share = null, run = null, assembly = false, openSource = "", perUnit = 1 }: HandInLimits): { block: string; warn: string; confirm: string } {
  const none = { block: "", warn: "", confirm: "" };
  if (!good.trim()) return { ...none, block: "Введите годные" };
  const goodValue = wholePieces(good, null);
  if (goodValue === null) return { ...none, block: "Годные — целое число штук, 0 или больше" };
  const defectValue = wholePieces(defect, 0);
  if (defectValue === null) return { ...none, block: "Брак — целое число штук, 0 или больше" };
  if (goodValue > MAX_PIECES || defectValue > MAX_PIECES) return { ...none, block: "Не больше 1 000 000 шт за одну сдачу" };
  const sum = goodValue + defectValue;
  if (sum <= 0) return { ...none, block: "Годные и брак вместе должны быть больше 0" };
  if (run !== null && sum > run) return { ...none, block: `Больше, чем в задании: по этапу можно сдать ещё ${pcs(run)} шт` };
  // Во взятых коробках ничего нет — сервер откажет и с подтверждением: сразу так и сказать.
  if (limit !== null && limit <= 0) return { ...none, block: "Во взятых коробках ничего не осталось — сдать не из чего: отмените начало и возьмите другую коробку" };
  if (assembly && limit !== null && sum > limit) return { ...none, block: `Во взятых коробках хватает на ${formatQty(wholeOf(limit), "шт")}, а вы сдаёте ${formatNumber(sum)} (годные + брак)` };
  const over = limit !== null && sum > limit ? `${overText(limit, sum, perUnit)}${openSource ? ` · ${openSource}` : ""}` : "";
  // Остаток этапа и своя доля — ориентир, а не запрет (владелец 29.10: пока цех пробует, лишнее предупреждает).
  // Сверх коробок уже сказано с подтверждением — второе предупреждение о том же не нужно.
  const warn = over ? "" : left !== null && sum > left ? `Больше, чем осталось по этапу: ${pcs(left)} шт`
    : share !== null && sum > share ? `Больше вашей доли: вам осталось ${pcs(share)} шт` : "";
  return { block: "", warn, confirm: over };
}

/** Сдача сверх коробок словами: при 1 на одну — «Во взятых коробках 37 шт, а вы сдаёте 40 (годные + брак): 3 шт запишутся
 *  без входной коробки»; при 2–3 на одну — во входных штуках: «Во взятых коробках 10 шт — хватает на 3 шт, а вы сдаёте 4
 *  (годные + брак): на 1 шт не хватает 2 входных — запишутся без входной коробки». */
function overText(limit: number, sum: number, perUnit: number): string {
  const head = `Во взятых коробках ${boxesText(limit, perUnit)}, а вы сдаёте ${formatNumber(sum)} (годные + брак)`;
  if (perUnit === 1) return `${head}: ${formatQty(sum - limit, "шт")} запишутся без входной коробки`;
  const missing = inputPieces(sum, perUnit) - inputPieces(limit, perUnit);
  const pieces = Math.ceil(sum - limit - 1e-9);
  return `${head}: на ${formatQty(pieces, "шт")} не хватает ${formatNumber(missing)} ${plural(missing, ["входной", "входных", "входных"])} — запишутся без входной коробки`;
}

/** Сколько штук останется для «Продолжаю эту работу» после этой сдачи: во взятых коробках (нет коробок — по этапу);
 *  null — продолжать нечего (числа неверны, всё сдаётся или своя доля сдана). */
export function continueAfter(good: string, defect: string, { limit = null, left = null, share = null }: HandInLimits): number | null {
  const goodValue = wholePieces(good, null), defectValue = wholePieces(defect, 0);
  if (goodValue === null || defectValue === null || goodValue + defectValue <= 0) return null;
  const sum = goodValue + defectValue;
  // Из коробок выходят только целые штуки: «на одну 3», в коробке 10 — продолжать можно на 3, не на 3,33.
  const base = limit !== null ? wholeOf(limit) : left ?? share;
  if (base === null || base - sum <= 0) return null;
  if (left !== null && left - sum <= 0) return null;
  if (share !== null && share - sum <= 0) return null;
  return base - sum;
}

const finite = (value: string | number | null | undefined): number | null => {
  if (value === null || value === undefined || value === "") return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
};

/** Лимиты сдачи из ответа сервера: во взятых коробках, остаток (`remaining` сервера — тот же, что в полосе «Сейчас»:
 *  достижимое − сданное, у поделённой операции — остаток своей доли) и предел задания (нужно − сдано), выше которого
 *  сервер отказывает. Остаток один: окно не пересчитывает его само (обход 17.12, MYOPS-01: окно 40, полоса 37). */
export function handInLimits(session: Pick<ProductionWorkSession, "input_limit">, operation: ProductionOperation | undefined): Required<HandInLimits> {
  const limit = finite(session.input_limit);
  const required = finite(operation?.required_quantity), processed = finite(operation?.fact?.processed);
  const hasShare = operation?.my_share?.quantity != null;
  const run = required !== null && processed !== null ? Math.max(0, required - processed) : null;
  const remaining = finite(operation?.remaining) ?? run;
  return { limit, left: hasShare ? null : remaining, share: hasShare ? remaining : null, run, assembly: (operation?.inputs?.length ?? 0) > 1,
    openSource: openSourceText(operation), perUnit: singlePerUnit(operation) };
}

/** «этап 1 сдал 37 из 40: ещё 3 шт не сданы» — единственный вход ещё не сдал всё нужное (обход 17.12): сдача сверх
 *  коробок тогда опережает этот этап, и это надо назвать. Сосед из ответа «Моих заданий» (`neighbours.sources`). */
/** Входных штук на одну у единственного входа; нет входа, сборка или не число — 1. */
function singlePerUnit(operation: ProductionOperation | undefined): number {
  const inputs = operation?.inputs ?? [];
  const value = inputs.length === 1 ? Number(inputs[0].per_unit) : 1;
  return Number.isFinite(value) && value > 0 ? value : 1;
}

export function openSourceText(operation: ProductionOperation | undefined): string {
  const sources = operation?.neighbours?.sources ?? [];
  if (sources.length !== 1) return "";
  const [source] = sources;
  const done = Number(source.done), required = Number(source.required);
  if (source.state === "done" || !Number.isFinite(done) || !Number.isFinite(required) || done >= required) return "";
  return `этап ${source.number} сдал ${pcs(done)} из ${pcs(required)}: ещё ${pcs(required - done)} шт не сданы`;
}

/** Ошибка действия — в самой форме: окно не закрывается, а баннер страницы за затемнением оператор не видит. 409
 *  (данные поменялись) — и в окне, и на странице: страница перечитается; если сессии больше нет, окно закроется, а
 *  причина останется на странице. */
function useFormError(mutate: (key: string, operation: () => Promise<unknown>) => Promise<void>) {
  const [error, setText] = useState("");
  // Разобранный отказ «больше, чем во входных коробках» (`code: "over_inputs"`): окно просит подтвердить по коду.
  const [refusal, setRefusal] = useState<OverInputsRefusal | null>(null);
  const setError = (text: string) => { setText(text); if (!text) setRefusal(null); };
  const run = (key: string, operation: () => Promise<unknown>) => mutate(key, async () => {
    setError("");
    try {
      return await operation();
    } catch (reason) {
      setRefusal(overInputsRefusal(reason));
      setText(reason instanceof Error ? reason.message : "Не сохранилось — попробуйте ещё раз");
      if (reason instanceof ApiError && reason.status === 409) throw reason;
      return undefined;
    }
  });
  return { error, setError, run, refusal };
}

// Сдача начатой работы (редизайн 10.12, макет «Сдать работу»): годные и брак — крупные поля с «−» / «+» (палец в перчатке,
// клавиатура не нужна для ±1); одна строка сверки под полями; брак — плиткой из «Типовых дефектов» ЭТК этой операции
// (+ «Другое…»), описание — одной строкой; «Продолжаю эту работу»; строка действий как во всей ERP: слева «Отменить
// начало…» (с подтверждением), справа «Отмена» и главная «Сдать N шт». Поле «Годные» пустое: окно не должно сдавать работу
// одним случайным касанием (walk 08.12) — «Вписать N» подставляет известное число отдельным касанием.
export function SubmitWorkForm({ session, operation, busy, mutate, onBehalfOf = "", onSubmitted, onCancel, closeAsk = 0 }: {
  session: ProductionWorkSession;
  /** Закрыть окно сдачи: «Отмена» и успешное «Отменить начало». */
  onCancel?: () => void;
  /** Esc или «×» окна: с введённым числом — вопрос «Закрыть без сдачи?», без него — сразу закрыть. */
  closeAsk?: number;
  operation: ProductionOperation | undefined;
  busy: boolean;
  onBehalfOf?: string;
  onSubmitted: (number: string, box?: ProductionBox) => void;
  mutate: (key: string, operation: () => Promise<unknown>) => Promise<void>;
}) {
  const [good, setGood] = useState("");
  const [defect, setDefect] = useState("0");
  const [defectCharacter, setDefectCharacter] = useState("");
  const [other, setOther] = useState(false);
  const [defectDescription, setDefectDescription] = useState("");
  const [confirmCancel, setConfirmCancel] = useState(false);
  const [askClose, setAskClose] = useState(false);
  // Сдача сверх взятых коробок подтверждена — на это число и этот остаток в коробках (поменяли число или напарник взял
  // часть из коробки и страница перечиталась — подтвердить снова).
  const [overOk, setOverOk] = useState("");
  const { error, setError, run, refusal } = useFormError(mutate);
  // Сервер отказал «больше, чем в коробках»: его `available` — то, что в коробках сейчас (напарник мог взять часть),
  // пока страница не перечиталась; меньшее из двух.
  const sessionLimits = handInLimits(session, operation);
  const refusedLimit = refusal ? Number(refusal.available) : NaN;
  const limits = Number.isFinite(refusedLimit) && (sessionLimits.limit === null || refusedLimit < sessionLimits.limit)
    ? { ...sessionLimits, limit: refusedLimit } : sessionLimits;
  const fill = goodPrefill(operation?.remaining, session.input_limit);
  const check = handInCheck(good, defect, limits);
  const withDefect = (wholePieces(defect, 0) ?? 0) > 0;
  // Типовой брак из ЭТК выбран плиткой — описание по желанию; «Другое…» — характер и описание обязательны (правило 10.12).
  const missingDefect = withDefect && other && !defectDescription.trim();
  const goodValue = wholePieces(good, null), defectValue = wholePieces(defect, 0);
  const total = goodValue !== null && defectValue !== null ? goodValue + defectValue : null;
  const overKey = `${total}/${limits.limit}`;
  const overConfirmed = Boolean(check.confirm) && overOk === overKey;
  const why = check.block || (check.confirm && !overConfirmed ? "Подтвердите сдачу сверх коробок" : "") || (withDefect && !defectCharacter.trim() ? (other ? "Впишите характер брака" : "Выберите, какой брак") : missingDefect ? "Опишите брак" : "");
  const edit = (set: (value: string) => void) => (value: string) => { set(value); setError(""); };
  const work = { onBehalfOf };
  const fillable = wholePieces(fill, null);
  const after = continueAfter(good, defect, limits);
  // «Продолжаю эту работу» (редизайн 10.12): сдача части не заканчивает работу, если галочка отмечена.
  const [keep, setKeep] = useState<boolean | null>(null);
  // Включено само, только если до конца смены по календарю цеха не меньше 30 минут (сервер: `in_shift`): автопаузы по
  // концу смены нет — работа, оставленная идущей, копила бы время до утра. Нет данных или вне смены — выключено (#1331).
  const continuing = after !== null && (keep ?? session.in_shift === true);
  const typical = useTypicalDefects(session.task_id, session.operation_id, withDefect);
  const dirty = Boolean(good.trim()) || withDefect;
  // Typed quantity: the shell asks before Back / Ctrl+K / the bell throw it away; the form's own «Закрыть без сдачи?» stands alone.
  useUnsavedGuard(dirty && !busy, "Сдать работу");
  useOwnQuestion(askClose);
  // Esc / «×» окна: введённое не теряется молча.
  // Счётчик живёт в очереди дольше окна: считается только нажатие после открытия этого окна.
  const openedAsk = useRef(closeAsk);
  useEffect(() => {
    if (closeAsk === openedAsk.current) return;
    if (dirty && !busy) setAskClose(true); else if (!busy) onCancel?.();
  }, [closeAsk]); // eslint-disable-line react-hooks/exhaustive-deps
  const submit = () => void run(session.id, async () => {
    // Брак 0 — поля брака скрыты и не уходят на сервер, даже если в них что-то набрали раньше.
    const goodText = String(goodValue ?? good), defectText = String(defectValue ?? defect);
    const result = await productionApi.submitWork(session.id, goodText, defectText,
      withDefect ? defectCharacter.trim() : "", withDefect ? defectDescription.trim() : "", { ...work, key: `${session.id}:submit:${continuing ? "continue" : "stop"}`, continueWork: continuing, overInputs: overConfirmed });
    onSubmitted(result.box.number ?? "", result.box);
    setGood(""); setDefect("0"); setDefectCharacter(""); setDefectDescription(""); setOther(false); setOverOk("");
    return result;
  });
  const cancelStart = () => void run(session.id, async () => {
    const result = await productionApi.workAction(session.id, "cancel", { ...work, key: `${session.id}:cancel` });
    setConfirmCancel(false);
    onCancel?.();
    return result;
  });
  const counter = (label: string, aria: string, value: string, set: (value: string) => void, floor: number, name: string) =>
    <CountStepper label={label} aria={aria} name={name} value={value} floor={floor} busy={busy} onChange={edit(set)} />;
  // Enter в поле числа сдаёт, когда «Сдать» доступна (клавиатура на ноутбуке мастера, MYOPS-19).
  const enterSubmits = (event: KeyboardEvent) => {
    if (event.key !== "Enter" || !(event.target instanceof HTMLInputElement) || event.nativeEvent.isComposing) return;
    event.preventDefault();
    if (!busy && !why && !askClose && !confirmCancel) submit();
  };
  const losses = operation?.readiness?.losses ?? "";
  const boxes = session.input_boxes ?? [];
  const where = boxes.length ? ` в ${boxes.length > 1 ? "коробках" : "коробке"} ${boxes.join(", ")}` : "";
  const facts = <>
    {limits.limit !== null && limits.perUnit !== 1
      // 2–3 входных на одну: в коробке — входные штуки, сдают — целые штуки выхода (обход 17.12, ревью #1466).
      ? <span>{total !== null && total > 0 ? <>Сдаёте <b>{formatQty(total, "шт")}</b> · в коробках </> : "Во взятых коробках "}<b>{boxesText(limits.limit, limits.perUnit)}</b>{where}</span>
      : limits.limit !== null
      ? <span>{total !== null && total > 0 ? <>Сдаёте <b>{pcs(total)}</b> из </> : "Во взятых коробках "}<b>{pcs(limits.limit)} шт</b>{where}</span>
      : total !== null && total > 0 ? <span>Сдаёте <b>{pcs(total)} шт</b></span> : null}
    {limits.left !== null && <span>по этапу осталось <b>{pcs(limits.left)} шт</b></span>}
    {limits.share !== null && <span>вам осталось <b>{pcs(limits.share)} шт</b></span>}
  </>;
  const hasFacts = limits.limit !== null || limits.left !== null || limits.share !== null || (total !== null && total > 0);
  const tiles = [...typical.names];
  return <div className="execution-actions mo-submit mw-form">
    <div className="mw-counts" onKeyDown={enterSubmits}>
      {counter("Годные, шт", "Годные изделия", good, setGood, 0, "good")}
      {counter("Брак, шт", "Брак", defect, setDefect, 0, "defect")}
    </div>
    {/* Ошибка числа — под полями, а не над кнопками. */}
    {check.block && good.trim() && !confirmCancel && <div className="mw-field-error" role="alert">{check.block}</div>}
    {(hasFacts || fillable) && <div className={`mw-limits${check.block && good.trim() ? " over" : ""}`}>
      {hasFacts && <span className="mw-facts">{facts}</span>}
      {fillable && !good.trim() ? <button type="button" className="secondary" disabled={busy} onClick={() => edit(setGood)(String(fillable))}>Вписать {pcs(fillable)} шт</button> : null}
    </div>}
    {/* Брак выше по графу: почему остаток меньше задания (тот же текст, что в полосе «Сейчас»). */}
    {losses && <div className="warning-inline mw-alert mw-losses" role="note">{losses}</div>}
    {check.confirm && !confirmCancel && <div className="warning-inline mw-alert mw-over" role="status">
      <span>{check.confirm}</span>
      <label className="mw-keep"><input type="checkbox" checked={overConfirmed} onChange={(event) => { setOverOk(event.target.checked ? overKey : ""); setError(""); }} />
        <span>Подтверждаю: сдаю {pcs(total ?? 0)} шт</span></label>
    </div>}
    {withDefect && <div className="mw-defect">
      <div className="mw-defect-title">Какой брак{tiles.length ? " — из ЭТК этой операции" : ""}</div>
      {typical.state === "loading" && <small className="mw-why">Загрузка типовых дефектов…</small>}
      <div className="mw-tiles" role="radiogroup" aria-label="Какой брак">
        {tiles.map((name) => <button key={name} type="button" role="radio" aria-checked={!other && defectCharacter === name}
          className={`mw-tile${!other && defectCharacter === name ? " on" : ""}`} onClick={() => { setOther(false); edit(setDefectCharacter)(name); }}>{name}</button>)}
        <button type="button" role="radio" aria-checked={other} className={`mw-tile${other ? " on" : ""}`}
          onClick={() => { setOther(true); edit(setDefectCharacter)(""); }}>Другое…</button>
      </div>
      {other && <label className="defect-text">Характер брака<input aria-label="Характер брака" maxLength={255} value={defectCharacter} onChange={(event) => edit(setDefectCharacter)(event.target.value)} /></label>}
      <label className="defect-text"><span>Описание брака{other ? "" : <span className="mw-optional"> — по желанию</span>}</span><AutoTextarea aria-label="Описание брака" multiline maxLength={5000} value={defectDescription} onChange={edit(setDefectDescription)} placeholder="например: контакт 7, недосыл 1 мм" /></label>
    </div>}
    {/* Отказ сервера — в окне над строкой действий (ошибки чисел — под полями). */}
    {error && <div className="error-banner mw-alert" role="alert">{error}</div>}
    {!error && !confirmCancel && check.warn && <div className="warning-inline mw-alert" role="status">{check.warn}</div>}
    {askClose
      ? <div className="mw-confirm" role="group" aria-label="Закрыть без сдачи" data-esc-layer=""
          onKeyDown={(event) => { if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); setAskClose(false); } }}>
        <span>Закрыть без сдачи? Введённое не сохранится, работа продолжится.</span>
        <button type="button" className="secondary" onClick={() => { setAskClose(false); onCancel?.(); }}>Закрыть без сдачи</button>
        <button type="button" className="primary" autoFocus onClick={() => setAskClose(false)}>Вернуться к сдаче</button>
      </div>
      : confirmCancel
      ? <div className="mw-confirm" role="group" aria-label="Отменить начало" data-esc-layer=""
          onKeyDown={(event) => { if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); setConfirmCancel(false); } }}>
        <span>Отменить начало? Время не запишется, работа вернётся в очередь.</span>
        <button type="button" className="secondary danger" disabled={busy} onClick={cancelStart}>Да, отменить начало</button>
        <button type="button" className="primary" autoFocus disabled={busy} onClick={() => setConfirmCancel(false)}>Нет, вернуться</button>
      </div>
      : <div className={onCancel ? "win-foot mw-foot" : "mw-actions mw-foot"}>
        {/* Галочка — в закреплённой строке над кнопками: на планшете 1024×768 видна вместе с «Сдать N шт». */}
        {after !== null && <label className="mw-keep"><input type="checkbox" checked={continuing} onChange={(event) => setKeep(event.target.checked)} />
          <span>Продолжаю эту работу — {limits.limit !== null && limits.perUnit !== 1 ? `коробок хватит ещё на ${pcs(after)} шт`
            : `${limits.limit !== null ? "в коробке" : "по этапу"} останется ${pcs(after)} шт`}</span></label>}
        <button type="button" className="link-button danger-link mw-cancel-start" disabled={busy} onClick={() => { setError(""); setConfirmCancel(true); }}>Отменить начало…</button>
        {why && !(check.block && good.trim()) && <small className="mw-why win-why">{why}</small>}
        {onCancel && <button type="button" className="secondary" disabled={busy} onClick={onCancel}>Отмена</button>}
        <button className="primary mw-go" disabled={busy || Boolean(why)} onClick={submit}>{total !== null && total > 0 && !why ? `Сдать ${pcs(total)} шт` : "Сдать"}</button>
      </div>}
  </div>;
}

/** «Типовые дефекты» ЭТК операции для плиток брака — читаются только когда брак ввели (чтение ЭТК может выдавать
 *  этикетки, поэтому не на каждое открытие окна). Не прочиталось — остаётся «Другое…». */
function useTypicalDefects(taskId: string, operationId: string, wanted: boolean): { state: "" | "loading" | "ready" | "failed"; names: string[] } {
  const [result, setResult] = useState<{ state: "" | "loading" | "ready" | "failed"; names: string[] }>({ state: "", names: [] });
  const alive = useRef(true);
  useEffect(() => () => { alive.current = false; }, []);
  useEffect(() => {
    if (!wanted || result.state) return;
    const live = alive;
    setResult({ state: "loading", names: [] });
    productionApi.operationEtk(taskId, operationId)
      .then((answer) => {
        if (!live.current) return;
        const positions = answer.focus.positions?.length ? answer.focus.positions : [answer.focus.position];
        const names = [...new Set(requirementsOf(answer.card, positions).flatMap((item) => item.defects))];
        setResult({ state: "ready", names });
      })
      .catch(() => { if (live.current) setResult({ state: "failed", names: [] }); });
  }, [wanted, taskId, operationId]); // eslint-disable-line react-hooks/exhaustive-deps
  return result;
}

// Начатая работа, которой нет в очереди (задание отменили или оно за пределом списка): управление здесь, чтобы её
// можно было сдать или отменить. Коробки на исправление — тоже здесь.
/** Сколько коробок на исправление видно сразу: с несколькими панель не сталкивает «Сейчас в работе» за край планшета. */
const BOXES_SHOWN = 2;

export function OperatorExecution({ execution, tasks, busy, mutate, readOnly = false, ownerName = "", onBehalfOf = "", onSubmitted, onCorrected, focusBox = null }: {
  execution: { session: ProductionWorkSession | null; boxes: ProductionBox[] };
  /** Коробка, которую открыли с карточки операции («вернули с ОТК»): панель раскрывается и показывает её. */
  focusBox?: { id: string; seq: number } | null;
  tasks: ProductionTask[];
  busy: boolean;
  readOnly?: boolean;
  ownerName?: string;
  onBehalfOf?: string;
  onSubmitted: (number: string, box?: ProductionBox) => void;
  onCorrected: (number: string, box?: ProductionBox) => void;
  mutate: (key: string, operation: () => Promise<unknown>) => Promise<void>;
}) {
  const [correcting, setCorrecting] = useState("");
  const [closeAsk, setCloseAsk] = useState(0);
  const session = execution.session;
  const queued = session ? tasks.some((item) => item.id === session.task_id && item.operations[0]?.id === session.operation_id) : false;
  const task = session ? tasks.find((item) => item.id === session.task_id) : null;
  const operation = task?.operations.find((item) => item.id === session?.operation_id);
  const work = { onBehalfOf };
  const returnedBoxes = execution.boxes.filter((box) => box.status === "Возвращена");
  const correctingBox = returnedBoxes.find((box) => box.id === correcting);
  const [allBoxes, setAllBoxes] = useState(false);
  const focusIndex = focusBox ? returnedBoxes.findIndex((box) => box.id === focusBox.id) : -1;
  useEffect(() => { if (focusIndex >= BOXES_SHOWN) setAllBoxes(true); }, [focusBox?.seq]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!focusBox || (focusIndex >= BOXES_SHOWN && !allBoxes)) return;
    const element = document.getElementById(`returned-box-${focusBox.id}`);
    element?.scrollIntoView?.({ block: "center" });
    element?.focus();
  }, [focusBox?.seq, allBoxes]); // eslint-disable-line react-hooks/exhaustive-deps
  const shownBoxes = allBoxes ? returnedBoxes : returnedBoxes.slice(0, BOXES_SHOWN);
  const hiddenBoxes = returnedBoxes.length - shownBoxes.length;
  return <>
    {session && !session.cutting_group_id && !queued && <div className="panel execution-current">
      <div className="manual-stock-head"><div><h2>Идёт работа{operation?.stage ? `: ${operation.stage}` : ""}</h2><small>{task?.number ?? "Задание"}{operation ? ` · этап ${operation.position}` : ""}{task ? ` · ${taskItemLabel(task)}` : ""} · с {formatMoment(session.started_at)}{session.pause_seconds ? ` · пауз ${Math.round(session.pause_seconds / 60)} мин` : ""}</small></div><StatusChip status={session.status} /></div>
      {!readOnly && <div className="execution-actions">
        {session.status === "В работе" && <button className="secondary" disabled={busy} onClick={() => void mutate(session.id, () => productionApi.workAction(session.id, "pause", { ...work, key: stepKey(session, "pause") }))}>Пауза</button>}
        {session.status === "Пауза" && <button className="secondary" disabled={busy} onClick={() => void mutate(session.id, () => productionApi.workAction(session.id, "resume", { ...work, key: stepKey(session, "resume") }))}>Продолжить</button>}
        <SubmitWorkForm key={session.id} session={session} operation={operation} busy={busy} mutate={mutate} onBehalfOf={onBehalfOf} onSubmitted={onSubmitted} />
      </div>}
    </div>}
    {returnedBoxes.length > 0 && <div className="panel execution-boxes">
      <h2>{ownerName ? `Коробки на исправление: ${ownerName}` : "Коробки на исправление"}</h2>
      <div className="box-grid">{shownBoxes.map((box) => <div className="production-box" key={`${box.id}:${box.version}`} id={`returned-box-${box.id}`} tabIndex={-1}>
        <BoxName box={box} />
        <span>{box.item} · этап {box.operation_position}</span>
        <span>{box.quantity} шт · доступно {box.available}</span>
        <StatusChip status={box.status} />
        {box.return_reason && <small className="danger-text">{box.return_reason}</small>}
        {!readOnly && box.status === "Возвращена" && <button className="secondary" aria-haspopup="dialog" disabled={busy} onClick={() => setCorrecting(box.id)}>Исправить</button>}
      </div>)}</div>
      {hiddenBoxes > 0 && <button type="button" className="secondary" aria-expanded={false} onClick={() => setAllBoxes(true)}>ещё {hiddenBoxes}…</button>}
    </div>}
    {/* Исправление — окном, как «Сдать работу» (владелец 14.10: формы правки — окнами), с «Отмена» и своим отказом. */}
    {!readOnly && correctingBox && <PageWindow label="Исправить коробку" size="s" close={() => setCloseAsk((count) => count + 1)}>
      <BoxCorrection key={correctingBox.id} box={correctingBox} stage={stageOf(tasks, correctingBox)} busy={busy} mutate={mutate} onBehalfOf={onBehalfOf} closeAsk={closeAsk}
        onCancel={() => setCorrecting("")} onDone={(number, box) => { setCorrecting(""); onCorrected(number, box); }} />
    </PageWindow>}
  </>;
}

// prodBoxShow_: после «Сдать» — код коробки крупно (его пишут маркером), свежая коробка из списка или из ответа сдачи.
export function ShownBox({ shown, boxes, tasks, close }: {
  shown: { number: string; fixed: boolean; box?: ProductionBox };
  boxes: ProductionBox[];
  tasks: ProductionTask[];
  close: () => void;
}) {
  const box = boxes.find((item) => item.id === shown.box?.id) ?? shown.box;
  const operation = box ? operationOf(tasks, box) : undefined;
  // Последний этап: коробка идёт в «Очередь ОТК» (кроме КБ, которая уже уехала целиком).
  const final = operation?.final === true && !box?.kb_shipped;
  return <BoxLabelPanel number={shown.number} box={box} stage={operation?.stage ?? ""} fixed={shown.fixed} final={final} close={close} />;
}

// В «Моих заданиях» одно задание приходит несколькими карточками (по операции на карточку) — ищем по всем.
function operationOf(tasks: ProductionTask[], box: ProductionBox): ProductionOperation | undefined {
  return tasks.flatMap((task) => task.id === box.task_id ? task.operations : []).find((item) => item.id === box.operation_id);
}

const stageOf = (tasks: ProductionTask[], box: ProductionBox) => operationOf(tasks, box)?.stage || `этап ${box.operation_position}`;

// Correction replaces one output of a returned box (SUPPLYMAP `prodWorkFix_`); the box goes back to the master.
function BoxCorrection({ box, stage, busy, mutate, onDone, onCancel, closeAsk = 0, onBehalfOf = "" }: {
  box: ProductionBox;
  stage: string;
  busy: boolean;
  onBehalfOf?: string;
  mutate: (key: string, operation: () => Promise<unknown>) => Promise<void>;
  onDone: (number: string, box?: ProductionBox) => void;
  onCancel: () => void;
  /** Esc или «×» окна: с изменёнными числами — вопрос «Закрыть без исправления?». */
  closeAsk?: number;
}) {
  const [outputs, setOutputs] = useState<ProductionOutput[]>([]);
  const [outputId, setOutputId] = useState("");
  const [good, setGood] = useState("");
  const [defect, setDefect] = useState("0");
  const [defectCharacter, setDefectCharacter] = useState("");
  const [defectDescription, setDefectDescription] = useState("");
  const [loadError, setLoadError] = useState("");
  const { error, setError, run, refusal } = useFormError(mutate);
  const shown = (value: string | undefined) => { const number = parseDecimal(value ?? ""); return number === null ? value ?? "" : pcs(number); };
  function pick(output: ProductionOutput | undefined) {
    setOutputId(output?.id ?? "");
    setGood(shown(output?.good_quantity));
    setDefect(shown(output?.defect_quantity ?? "0"));
  }
  // Коробку изменили (409 → страница перечиталась, версия новая): записи и числа — свежие, причина отказа остаётся в окне.
  useEffect(() => {
    let live = true;
    productionApi.boxOutputs(box.id)
      .then((result) => { if (!live) return; setOutputs(result.outputs); pick(result.outputs.find((output) => output.id === outputId) ?? result.outputs[0]); })
      .catch((reason) => { if (live) setLoadError(reason instanceof Error ? reason.message : "Записи коробки не загружены"); });
    return () => { live = false; };
  }, [box.id, box.version]); // eslint-disable-line react-hooks/exhaustive-deps
  const selected = outputs.find((output) => output.id === outputId);
  const check = handInCheck(good, defect, {});
  const defectValue = wholePieces(defect, 0);
  // Брак изменился — нужен его характер; брак прежний или 0 — поля скрыты и не уходят на сервер.
  const newDefect = Boolean(selected) && (defectValue ?? 0) > 0 && defectValue !== parseDecimal(selected?.defect_quantity ?? "0");
  const why = !selected ? "Нет записи выработки" : check.block || (newDefect && (!defectCharacter.trim() || !defectDescription.trim()) ? "Опишите новый брак: характер и описание" : "");
  const edit = (set: (value: string) => void) => (value: string) => { set(value); setError(""); };
  const refused = Boolean(check.block && good.trim());
  const total = wholePieces(good, null) !== null && defectValue !== null ? (wholePieces(good, null) as number) + defectValue : null;
  // Исправление вверх сверх входных коробок — по правилу сдачи (обход 17.12): сервер отказал с тем, что в коробках
  // сейчас, — галочка «Подтверждаю», и повтор уходит с подтверждением на это число.
  const [overFor, setOverFor] = useState<number | null>(null);
  const overAsked = refusal?.code === "over_inputs" || (overFor !== null && overFor === total);
  const overConfirmed = overFor !== null && overFor === total;
  // Окно как «Сдать работу»: × в шапке, «−/+» у чисел, ошибка под полем, «Отмена» слева от главной «Исправить на N шт».
  const dirty = Boolean(selected) && (good !== shown(selected?.good_quantity) || defect !== shown(selected?.defect_quantity ?? "0") || Boolean(defectCharacter.trim() || defectDescription.trim()));
  const [askClose, setAskClose] = useState(false);
  const openedAsk = useRef(closeAsk);
  useEffect(() => {
    if (closeAsk === openedAsk.current) return;
    if (dirty && !busy) setAskClose(true); else if (!busy) onCancel();
  }, [closeAsk]); // eslint-disable-line react-hooks/exhaustive-deps
  const counter = (label: string, aria: string, value: string, set: (value: string) => void) => <CountStepper label={label} aria={aria} value={value} floor={0} busy={busy} onChange={edit(set)} />;
  return <div className="panel mo-submit-window mw-correct">
    <div className="manual-stock-head"><div><h2>Исправить коробку {boxTitle(box)}</h2><small>{box.item} · {stage}{selected ? ` · было: ${shown(selected.good_quantity)} годных, ${shown(selected.defect_quantity)} брак` : ""}</small></div>
      <button type="button" className="win-x" aria-label="Закрыть" onClick={() => { if (!busy) { if (dirty) setAskClose(true); else onCancel(); } }}>×</button></div>
    {box.return_reason && <p className="warning-inline mw-alert" role="status">Вернули: {box.return_reason}</p>}
    <div className="execution-actions mo-submit mw-form">
      {outputs.length > 1 && <label className="defect-text">Запись выработки<select aria-label="Запись выработки" value={outputId} onChange={(event) => { pick(outputs.find((output) => output.id === event.target.value)); setError(""); }}>
        {outputs.map((output) => <option key={output.id} value={output.id}>{formatMoment(output.finished_at)} · {shown(output.good_quantity)} годных · {shown(output.defect_quantity)} брак</option>)}
      </select></label>}
      <div className="mw-counts">
        {counter("Годные, шт", `Годные в коробке ${box.number}`, good, setGood)}
        {counter("Брак, шт", `Брак в коробке ${box.number}`, defect, setDefect)}
      </div>
      {refused && <div className="mw-field-error" role="alert">{check.block}</div>}
      {newDefect && <><label className="defect-text">Характер брака<input aria-label={`Характер брака в коробке ${box.number}`} maxLength={255} value={defectCharacter} onChange={(event) => edit(setDefectCharacter)(event.target.value)} /></label><label className="defect-text">Описание брака<AutoTextarea aria-label={`Описание брака в коробке ${box.number}`} multiline maxLength={5000} value={defectDescription} onChange={edit(setDefectDescription)} /></label></>}
      {(loadError || error) && <div className="error-banner mw-alert" role="alert">{loadError || error}</div>}
      {overAsked && total !== null && <label className="mw-keep mw-over-correct"><input type="checkbox" checked={overConfirmed}
        onChange={(event) => setOverFor(event.target.checked ? total : null)} />
        <span>Подтверждаю: исправить на {pcs(total)} шт — сверх входных коробок, без входной коробки</span></label>}
      {askClose
        ? <div className="mw-confirm" role="group" aria-label="Закрыть без исправления" data-esc-layer=""
            onKeyDown={(event) => { if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); setAskClose(false); } }}>
          <span>Закрыть без исправления? Введённое не сохранится.</span>
          <button type="button" className="secondary" onClick={() => { setAskClose(false); onCancel(); }}>Закрыть без исправления</button>
          <button type="button" className="primary" autoFocus onClick={() => setAskClose(false)}>Вернуться</button>
        </div>
        : <div className="win-foot mw-foot">
          {why && !refused && <small className="mw-why win-why">{why}</small>}
          <button type="button" className="secondary" disabled={busy} onClick={onCancel}>Отмена</button>
          <button className="primary mw-go" disabled={busy || Boolean(why)} onClick={() => void run(box.id, async () => {
            const result = await productionApi.correctBox(box.id, box.version, {
              output_id: outputId, good_quantity: String(wholePieces(good, null) ?? good), defect_quantity: String(defectValue ?? defect),
              defect_character: newDefect ? defectCharacter.trim() : "", defect_description: newDefect ? defectDescription.trim() : "",
              ...(overConfirmed ? { over_inputs: true } : {}),
            }, onBehalfOf);
            onDone(result.box.number ?? box.number ?? "", result.box);
            return result;
          })}>{total !== null && !why ? `Исправить на ${pcs(total)} шт` : "Исправить"}</button>
        </div>}
    </div>
  </div>;
}

/** Сколько штук с каждого этапа-входа нужно этому монтажнику (остаток × штук на изделие) и какие коробки отметить заранее:
 *  по порядку чипов, пока сумма не покроет нужное; остальные — по желанию. Нет остатка — отмечена первая коробка этапа. */
export function inputNeeds(chips: Array<{ number: string; quantity: string; stage: string; position: number }>, operation: ProductionOperation): { ticked: string[]; needs: Array<{ position: number; label: string; need: number }> } {
  const remaining = Number(operation.remaining);
  const left = operation.remaining !== undefined && Number.isFinite(remaining) ? remaining
    : Math.max(0, (Number(operation.required_quantity) || 0) - (Number(operation.fact?.processed) || 0));
  const ticked: string[] = [];
  const needs: Array<{ position: number; label: string; need: number }> = [];
  for (const position of [...new Set(chips.map((chip) => chip.position))]) {
    const group = chips.filter((chip) => chip.position === position);
    const perUnit = Number(operation.inputs?.find((input) => input.position === position)?.per_unit);
    const need = left > 0 ? Math.ceil(left * (Number.isFinite(perUnit) && perUnit > 0 ? perUnit : 1) - 1e-9) : 0;
    let sum = 0;
    for (const chip of group) {
      if (sum > 0 && sum >= need) break;
      ticked.push(chip.number);
      sum += Number(chip.quantity) || 0;
    }
    needs.push({ position, label: group[0].stage || `этап ${position}`, need });
  }
  return { ticked, needs };
}

// prodWorkStart_: первая операция начинается сразу (складские партии — по желанию), дальше оператор вводит номера
// входных коробок с предыдущего этапа — сданных (подтверждения мастером нет с 13.10); штуки из них берутся при сдаче.
// Владелец 20.10 («как-то сложно»): заголовок говорит, что это шаг перед началом; без «×0,142857» и «сданные» — этап
// написан на самой коробке; с каждого этапа одна готовая коробка — она отмечена сразу, остаётся «Начать работу».
export function StartWorkForm({ task, operation, busy, mutate, onBehalfOf = "", onStarted, onCancel }: {
  task: ProductionTask;
  /** Окно «Начать работу»: «Отмена» слева от главной кнопки. */
  onCancel?: () => void;
  operation: ProductionOperation;
  busy: boolean;
  onBehalfOf?: string;
  /** Работа началась: карточка закрывает форму старта, чтобы после сдачи или отмены она не открылась сама. */
  onStarted?: () => void;
  mutate: (key: string, operation: () => Promise<unknown>) => Promise<void>;
}) {
  const [boxes, setBoxes] = useState<ProductionBox[]>([]);
  const [materials, setMaterials] = useState<ProductionMaterialSource[]>([]);
  const [quantities, setQuantities] = useState<Record<string, string>>({});
  const [numbers, setNumbers] = useState("");
  const [error, setError] = useState("");
  // Отказ «Начать работу» (неверный код коробки, 422) — в окне над строкой действий, а не на странице за затемнением.
  const { error: startError, setError: setStartError, run } = useFormError(mutate);
  const first = isFirst(operation);
  const source = feedsText(task, operation);
  const [loaded, setLoaded] = useState(false);
  // Ключ повтора на эту форму: двойной клик «Начать работу» не начинает дважды.
  const key = useRef(crypto.randomUUID());
  useEffect(() => {
    productionApi.inputs(task.id, operation.id, onBehalfOf)
      .then((result) => { setBoxes(result.boxes); setMaterials(result.materials); })
      .catch((reason) => setError(reason instanceof Error ? reason.message : "Коробки не загружены"))
      .finally(() => setLoaded(true));
  }, [task.id, operation.id, operation.position]);
  const chips = operation.readiness?.boxes.map((box) => ({ id: box.id, number: box.number ?? "", code: box.code ?? null, quantity: box.quantity, stage: box.stage, position: box.operation_position }))
    ?? boxes.map((box) => ({ id: box.id, number: box.number ?? "", code: box.code, quantity: box.available, stage: "", position: box.operation_position }));
  // Отмечены сразу коробки лишь на то, что этот монтажник ещё должен сделать (его остаток, иначе остаток этапа): сервер
  // записывает каждую отмеченную коробку входом работы, и лишняя, которую успел выбрать другой, потом не даст сдать.
  // `chosen` = null, пока монтажник не щёлкнул сам; между заданиями выбор не помнится.
  const [chosen, setChosen] = useState<string[] | null>(null);
  const need = inputNeeds(chips, operation);
  const picked = chosen ?? need.ticked;
  // Готовых коробок нет — с каких этапов их ждать: номер и название этапа, без штук на изделие.
  const awaited = (operation.inputs ?? []).map((input) => `${input.position ?? "?"}${input.stage ? ` «${input.stage}»` : ""}`);
  const typed = numbers.split(/[,;\n]+/).map((item) => item.trim()).filter(Boolean);
  const inputs = [...picked, ...typed.filter((item) => !picked.includes(item))];
  const materialInputs = materials.flatMap((material) => {
    const quantity = quantities[material.fulfillment_line_id]?.trim();
    return quantity && Number(quantity) > 0 ? [{ fulfillment_line_id: material.fulfillment_line_id, quantity }] : [];
  });
  const [manual, setManual] = useState(false);
  const wrongMaterial = materialInputs.some((item) => Number(item.quantity) > Number(materials.find((material) => material.fulfillment_line_id === item.fulfillment_line_id)?.available ?? 0));
  const needBox = !first && !inputs.length;
  const why = busy ? "Идёт сохранение" : needBox ? "Выберите коробку или введите её код" : wrongMaterial ? "Количество больше доступного в партии" : "";
  return <div className="start-work sw-col">
    {error && <small className="danger-text">{error}</small>}
    {first && materials.map((material) => <label key={material.fulfillment_line_id}>{material.grn}{material.package ? ` · ${material.package}` : ""} · {material.article || material.name} · доступно {material.available} {material.unit}<input aria-label={`Количество из партии ${material.grn} ${material.package}`} type="number" min="0" max={material.available} step="any" value={quantities[material.fulfillment_line_id] ?? ""} onChange={(event) => setQuantities((current) => ({ ...current, [material.fulfillment_line_id]: event.target.value }))} /></label>)}
    {!first && <>
      <div className="sw-title">Перед началом отметьте коробки, из которых берёте детали</div>
      {loaded && !chips.length && <small className="sw-why">Готовых коробок {awaited.length > 1 ? `с этапов ${awaited.join(", ")}` : `с этапа ${awaited[0] ?? previousStage(operation)}`} пока нет — введите код с коробки</small>}
      {chips.length > 0 && <div className="box-chips" role="group" aria-label="Готовые коробки">{chips.map((chip) => <button key={chip.id} type="button" className={`box-chip${picked.includes(chip.number) ? " on" : ""}`} aria-pressed={picked.includes(chip.number)}
        onClick={() => setChosen(picked.includes(chip.number) ? picked.filter((item) => item !== chip.number) : [...picked, chip.number])}>
        <b>{boxTitle(chip)}</b><span>{chip.quantity} шт{source ? ` · ${chip.stage || `этап ${chip.position}`}` : ""}</span></button>)}</div>}
      {chips.length > 0 && need.needs.some((line) => line.need > 0) && <div className="sw-covered" role="status">{need.needs.map((line) => {
        const sum = chips.filter((chip) => chip.position === line.position && picked.includes(chip.number)).reduce((total, chip) => total + (Number(chip.quantity) || 0), 0);
        return <span key={line.position} className={sum < line.need ? "short" : undefined}>отмечено {sum}{"\u00a0"}шт из {line.need}{"\u00a0"}нужно{need.needs.length > 1 ? ` · ${line.label}` : ""}</span>;
      })}</div>}
      {chips.length > 0 && !manual && !typed.length
        ? <button type="button" className="link-button sw-manual-toggle" onClick={() => setManual(true)}>Ввести код вручную</button>
        : <label className="sw-manual">Ввести код вручную<textarea aria-label="Номера коробок" rows={2} placeholder="код с коробки или номер 000001-8; несколько — через запятую" value={numbers} onChange={(event) => { setNumbers(event.target.value); setStartError(""); }} /></label>}
    </>}
    {startError && <div className="error-banner mw-alert" role="alert">{startError}</div>}
    <div className="win-foot">
      {why && <small className="sw-why win-why">{why}</small>}
      {onCancel && <button type="button" className="secondary" disabled={busy} onClick={onCancel}>Отмена</button>}
      <button className="primary sw-go" disabled={busy || needBox || wrongMaterial} onClick={() => void run(operation.id, async () => {
        const result = await productionApi.startWork(task.id, operation.id, inputs, materialInputs, { onBehalfOf, key: key.current });
        onStarted?.();
        return result;
      })}>Начать работу</button>
    </div>
  </div>;
}
