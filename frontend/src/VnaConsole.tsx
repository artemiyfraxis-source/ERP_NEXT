import { Fragment, useEffect, useRef, useState, type ReactNode } from "react";
import { failureText, productionApi, type VswrTaskOverview } from "./api";
import { printCoaxPassport } from "./coaxPassportPrint";
import { formatDayMonth, formatMoment, formatNumber } from "./format";
import { formatServerClock, serverDay } from "./serverTime";
import { otkTarget } from "./VnaWizard";
import { vnaBenchApi, type VnaBenchDue, type VnaBenchState, type VnaBenchTarget, type VnaHistoryRow } from "./vnaBenchApi";
import { begunCheck, checkWhere } from "./vnaBenchWorkflow";
import type { StandChain, StandStatus, StandTodo } from "./vnaStandModel";
import { notMeasuredWord } from "./vnaNext";
import { isIncomplete } from "./vswrIncomplete";
import { countedMeasure, latestVerdict } from "./vswrLegacyBorder";

/* Левый пульт окна стенда (вариант Б): лампа — отсчёт или что сделать руками — клавиши — ниже партия и прошлые замеры. Всё на
   одних местах в любом состоянии; то, что говорит пульт, больше нигде на экране не повторяется. */

export function VnaConsole({ status, side, read, keys, label, kind, step, children }: {
  /** «calibration»: место под крупный итог не держим, галочка и клавиша стоят сразу под текстом. */ step?: string;
  /** Вид изделия: у КБ время записи стоит в лампе. */ kind?: string;
  status: StandStatus; /** Справа в лампе: «записано в 14:34». */ side?: string;
  read: ReactNode; keys: ReactNode; label: string; children?: ReactNode;
}) {
  return <section className="vb-console">
    <div className="vb-front" role="region" aria-label={label} data-kind={kind} data-step={step}>
      <div className="vb-lamp" data-tone={status.tone} data-long={status.text.length > 20 || undefined} role="status"><strong>{status.text}</strong>{side && <span>{side}</span>}</div>
      <div className="vb-read">{read}</div>
      <div className="vb-keys">{keys}</div>
    </div>
    <div className="vb-tape">{children}</div>
  </section>;
}

/** Шаги до первого замера: текущий выделен. */
export const VnaSteps = ({ at, items }: { at: number; items: ReactNode[] }) => <ol className="vb-steps">
  {items.map((item, index) => <li key={index} aria-current={index === at ? "step" : undefined}>{item}</li>)}</ol>;

/** Куда подключить изделие: сторона — деталь, на которую её навернуть, — порт. */
export function JoinTable({ chain }: { chain: StandChain }) {
  if (chain.pair?.partner) return <table className="vb-swap"><thead><tr><th scope="col"><span className="visually-hidden-text">порт</span></th><th scope="col">SMA-конец</th><th scope="col">к переходу</th></tr></thead>
    <tbody>{([1, 2] as const).map((port) => <tr key={port}><th scope="row">порт {port}</th><td>{port === 1 ? chain.item?.number : chain.pair!.partner!.number}</td>
      <td className="put">{chain.drawn[port].at(-1)?.number || chain.ports[port - 1].permanent.at(-1)?.number || chain.ports[port - 1].cables.at(-1)?.number || "—"}</td></tr>)}</tbody></table>;
  const names = chain.item?.kind === "instrument" ? ["1", "2"] : ["А", "Б"];
  const end = (port: 1 | 2) => chain.drawn[port].at(-1)?.number || chain.ports[port - 1].permanent.at(-1)?.number || chain.ports[port - 1].cables.at(-1)?.number || "—";
  return <table className="vb-swap" data-kind="join"><thead><tr><th scope="col">сторона</th><th scope="col">{([1, 2] as const).every((port) => chain.drawn[port].length || chain.ports[port - 1].permanent.length) ? "к переходу" : "к чему"}</th><th scope="col">порт</th></tr></thead>
    <tbody>{([1, 2] as const).filter((port) => port === 1 || !chain.onePort).map((port) => <tr key={port}><th scope="row">{names[port - 1]}</th><td className="put">{end(port)}</td><td>{port}</td></tr>)}</tbody></table>;
}

/** Стенд расходится с замером: по портам, что снять и что поставить; или что стоит с прошлого раза. */
export function TodoTable({ todo }: { todo: StandTodo }) {
  const cell = (rows: { id: string; number: string; serial_number?: string | null }[]) => rows.length
    ? rows.map((row) => <span key={row.id} className="vb-swap-part">{row.number}{row.serial_number && <small>зав. № {row.serial_number}</small>}</span>) : "—";
  return <table className="vb-swap" data-long={todo.ports.some((one) => (one as { put?: unknown[] }).put?.length ?? 0 > 1) || undefined}>
    <thead><tr><th scope="col"><span className="visually-hidden-text">порт</span></th>{todo.kind === "confirm" ? <th scope="col">{todo.other ? "стоит с прошлого изделия" : "стоит с прошлого раза"}</th> : <><th scope="col">снять</th><th scope="col">поставить</th></>}</tr></thead>
    <tbody>{todo.kind === "confirm" ? todo.ports.map((one) => <tr key={one.port}><th scope="row">порт {one.port}</th><td className="put">{cell(one.rows)}</td></tr>)
      : todo.ports.map((one) => <tr key={one.port}><th scope="row">порт {one.port}</th><td>{one.remove.map((row) => <span key={row.id} className="vb-swap-part">{row.number}</span>)}{!one.remove.length && "—"}</td><td className="put">{cell(one.put)}</td></tr>)}</tbody></table>;
}

const CHECK_NAME: Record<string, string> = { weekly: "Еженедельная", monthly: "Ежемесячная" };
/** Какая проверка просрочена, с какого дня, когда была последняя и мешает ли она замерам. `stopped` — замеры уже остановила другая
 *  проверка: «не остановлены» рядом с ней было бы неправдой. */
export function checkNotice(due: VnaBenchDue, stopped = false): { head: string; rest: string; failed: boolean } | null {
  const name = `${CHECK_NAME[due.kind] ?? "Плановая"} проверка ВАЦ`;
  if (due.status === "failed") return { head: `${name} не пройдена`, rest: "замеры остановлены, пока её не пройдут или не аннулируют", failed: true };
  if (due.status !== "due" && due.status !== "overdue") return null;
  const dayOf = (moment: string) => formatDayMonth(serverDay(moment));   // день цеха: сервер шлёт момент в UTC, и ночью его дата — вчерашняя
  const day = due.due_at ? dayOf(due.due_at) : "";
  const rest = (said: string) => [said, stopped ? "" : "замеры не остановлены"].filter(Boolean).join(", ");
  if (!day && !due.last_at) return { head: due.annulled ? `${name} аннулирована` : `${name} ещё не выполнялась`, rest: rest(due.annulled ? "нужна новая" : ""), failed: false };
  return { head: due.status === "overdue" ? `${name} просрочена${day ? ` с ${day}` : ""}` : `${name}: срок сегодня${day ? `, ${day}` : ""}`,
    rest: rest(due.last_at ? `последняя ${dayOf(due.last_at)}` : "раньше не выполнялась"), failed: false };
}
/** Одна строка о проверках ВАЦ. Проверка держит стенд — строка о ней, и клавиши при ней нет: к проверке ведёт главная клавиша пульта
 *  (`led`). Сроки остальных вернутся, когда она кончится. */
export function VnaCheckNotice({ state, onChecks, led = false }: { state: VnaBenchState; onChecks?: () => void; led?: boolean }) {
  const begun = state.session?.status === "open" ? begunCheck(state.session) : null;
  if (begun) return <div className="vb-notice" data-tone="warn" role="status">
    <p><b>Проверка ВАЦ начата: {checkWhere(begun)}</b> — изделия не измеряются</p></div>;
  const due = (state.due ?? []).filter((one) => one.kind !== "flex"), stopped = due.some((one) => one.status === "failed");
  // Та, что остановила замеры, — первой строкой.
  const notes = due.map((one) => checkNotice(one, stopped)).filter((one): one is NonNullable<typeof one> => one !== null).sort((a, b) => Number(b.failed) - Number(a.failed));
  if (!notes.length) return null;
  return <div className="vb-notice" data-tone={notes.some((one) => one.failed) ? "danger" : "warn"}>
    <div>{notes.map((one) => <p key={one.head}><b>{one.head}</b>{one.rest && <> <span>{one.rest}</span></>}</p>)}</div>
    {led ? null : onChecks ? <button type="button" className="secondary" onClick={onChecks}>Проверить ВАЦ</button> : <span>Проверка — в открытом сеансе</span>}
  </div>;
}

/** КСВН на стенде — всегда три знака: «1,410» рядом с «1,382». Норма — как задана: «1,35». */
const vswr = (value: number | null | undefined) => value == null ? "" : formatNumber(value, { digits: 3, minDigits: 3 });
const normLimit = (value: number | null | undefined) => value == null ? "" : `≤ ${formatNumber(value, { digits: 3, minDigits: 2 })}`;

/** Изделия КБ по порядку («3 из 6»): что уже измерено, что на стенде, что следующее. Нажатие ставит изделие на стенд. */
export function VnaBatch({ overview, error, onRetry, current, next, locked, onPick }: {
  /** Прочитать изделия КБ ещё раз. */ onRetry?: () => void;
  overview: VswrTaskOverview | null; error: string; current: number; next: number | null; locked: boolean; onPick: (target: VnaBenchTarget) => void;
}) {
  const [printError, setPrintError] = useState("");
  // Партия длиннее окна списка: изделие, которое на стенде, видно без прокрутки.
  const list = useRef<HTMLOListElement>(null);
  useEffect(() => { const box = list.current, row = box?.querySelector<HTMLElement>("[data-now]"); if (box && row) box.scrollTop = row.offsetTop - box.offsetTop - row.offsetHeight; }, [current, overview?.serials.length]);
  if (error) return <div className="error-banner" role="alert">{error}{onRetry && <> <button type="button" className="secondary" onClick={onRetry}>Повторить загрузку</button></>}</div>;
  if (!overview) return <p className="empty" role="status">Загрузка изделий…</p>;
  const { task, required, otk_control: otk } = overview;
  // Выборочный контроль ОТК: на стенд идут только изделия выборки (и уже измеренные).
  const serials = overview.serials.filter((serial) => serial.in_sample !== false || serial.latest);
  async function passport(position: number) {
    setPrintError("");
    try { printCoaxPassport(await productionApi.vswrPassport(task.id, position)); }
    catch (reason) { setPrintError(failureText(reason, "Паспорт не открыт")); }
  }
  return <section className="vb-batch" aria-label={`Изделия ${task.item?.trim() || "КБ"}`}>
    <h3>Изделия {task.item?.trim() || "КБ"}</h3>
    {otk && otk.mode !== "all" ? <p className="cap">контроль ОТК: {otk.text}</p> : required.total < serials.length && <p className="cap">обязательно {required.total}</p>}
    <ol ref={list}>{serials.map((serial) => {
      const latest = countedMeasure(serial), verdict = latest ? latestVerdict(latest) : null,   // замер до доработки не в счёт
         name = serial.factory_number || `№ ${serial.position}`, here = serial.position === current, idle = notMeasuredWord(serial);
      return <li key={serial.position} data-now={here || undefined}>
        <button type="button" className="vb-batch-pick" data-gap={serial.vswr_gap ? true : undefined} data-long={verdict && verdict.word.length > 10 || undefined} aria-pressed={here} disabled={locked} onClick={() => onPick(otkTarget(task, serial))}>
          <i data-tone={verdict?.tone} aria-hidden="true" /><span>{name}</span><b>{vswr(latest?.max_vswr)}</b>
          {serial.vswr_gap ? <><span className="next">{here ? "на стенде" : serial.position === next ? "следующее" : ""}</span><span className="gap tone-warn">{serial.vswr_gap}</span></> : <span className={verdict?.tone === "danger" ? "tone-danger" : verdict?.tone === "warning" ? "tone-warn" : verdict ? "word ok" : "word"}>{verdict ? verdict.word : here ? "на стенде" : serial.position === next ? "следующее" : idle || "ждёт"}</span>}</button>
        <span className="vb-batch-end">{latest && serial.passport_available && <button type="button" className="link-button" aria-label={`Паспорт ${name}`} onClick={() => void passport(serial.position)}>Паспорт</button>}</span>
      </li>;
    })}</ol>
    {printError && <div className="error-banner" role="alert">{printError}</div>}
  </section>;
}

const VERDICT_WORD: Record<string, { word: string; tone: string }> = {
  pass: { word: "Годен", tone: "ok" }, fail: { word: "Не годен", tone: "danger" }, border: { word: "На границе", tone: "warn" },
  held: { word: "Ждёт контролёра", tone: "warn" }, not_assessed: { word: "Не оценено", tone: "warn" },
};
const dayOf = (moment: string) => formatMoment(moment).slice(0, 5);
/** Номер переносится только по точкам: «FRX.591К.3.» и «КБ1.2», а не посреди «КБ1». */
const breakable = (number: string) => number.split(/(?<=\.)/u).map((part, index) => <Fragment key={index}>{index > 0 && <wbr />}{part}</Fragment>);

/** «Предыдущие замеры» (журнал ВАЦ, новые сверху); изделия текущей партии стоят списком выше и здесь не повторяются. */
export function RecentMeasures({ refresh, limit = 16, without }: { refresh: string; limit?: number; without?: Set<string> }) {
  const [rows, setRows] = useState<VnaHistoryRow[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    Promise.resolve().then(() => vnaBenchApi.history()).then((result) => { if (active) { setRows(result?.rows ?? []); setError(""); } })
      .catch((reason) => { if (active) setError(failureText(reason, "Не удалось прочитать журнал замеров")); });
    return () => { active = false; };
  }, [refresh]);
  const shown = (rows ?? []).filter((row) => !row.factory_number || !without?.has(row.factory_number)).slice(0, limit);
  const today = dayOf(new Date().toISOString());
  return <section className="vb-recent" aria-label="Предыдущие замеры">
    <h3>Предыдущие замеры</h3>
    {error ? <p className="tone-warn" role="status">{error}</p>
      : rows === null ? <p className="cap" role="status">Загрузка…</p>
        : shown.length === 0 ? <p className="cap">Других замеров на этом приборе пока нет.</p>
          : <div className="vb-log-scroll"><table className="vb-log"><thead><tr><th scope="col">Время</th><th scope="col">Изделие</th><th scope="col" className="n">КСВН</th><th scope="col" className="n">Норма</th><th scope="col">Итог</th></tr></thead>
            <tbody>{shown.flatMap((row, index) => {
              const word = isIncomplete(row) ? { word: "Неполный замер", tone: "warn" } : VERDICT_WORD[row.verdict] ?? { word: "—", tone: "neutral" }, day = dayOf(row.measured_at);
              // Прежний день — своей строкой над его замерами.
              const head = day !== today && (index === 0 || dayOf(shown[index - 1].measured_at) !== day) ? [<tr key={`d${day}`} className="day"><td colSpan={5}>{day}</td></tr>] : [];
              return [...head, <tr key={row.id}><td>{formatServerClock(row.measured_at)}</td>
                <td title={[row.product, row.item].filter(Boolean).join(", ")}>{row.factory_number || row.serial_number ? breakable(row.factory_number || row.serial_number) : row.product || "—"}</td>
                <td className={`n no${word.tone === "danger" ? " tone-danger" : ""}`}>{vswr(row.max_vswr) || "—"}</td>
                <td className="n">{normLimit(row.norm_vswr_max) || "—"}</td>
                <td className={word.tone === "ok" ? undefined : `tone-${word.tone}`}>{word.word}</td></tr>];
            })}</tbody></table></div>}
  </section>;
}

/** Что понадобится для калибровки: АКМ на связи и температура прибора и АКМ — видно до открытия сеанса. */
export function CalibrationFacts({ state }: { state: VnaBenchState }) {
  const { acm, temperatures } = state.device, degrees = (value: number | null | undefined) => value == null ? "—" : `${formatNumber(value, { digits: 1, minDigits: 1 })} °C`;
  return <section className="vb-facts-list" aria-label="Для калибровки"><h3>Для калибровки</h3><dl>
    <div><dt>АКМ</dt><dd>{acm ? `${acm.model}, был на связи при последнем опросе` : "не опрошен"}</dd></div>
    <div><dt>Температура</dt><dd>{temperatures ? `ВАЦ ${degrees(temperatures.vna_c.find((value) => value != null))}, АКМ ${degrees(temperatures.acm_c)}` : "нет данных"}</dd></div></dl></section>;
}
