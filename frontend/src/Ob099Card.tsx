import { useCallback, useState } from "react";
import { EMPTY, formatMoment, formatNumber } from "./format";
import { machineQueueApi } from "./machineQueueApi";
import { usePolled, type MachineTaskContext, type Ob099Live, type Ob099MachineCard, type Tone } from "./machinesApi";
import { Ob099Folds } from "./Ob099Folds";
import { Ob099Setup, usePressSetup, type SetupHint } from "./Ob099Setup";
import "./ob019Shell.css";
import "./ob099.css";

/** Живая карточка пресса ОБ.099 (BZW, сервопривод, монитор усилия CFM) как пульт наладчика по макету владельца
 *  08.12.2026 (навык erp-machine-hmi): строка состояния — тот же каркас, что у ОБ.019; под ней одна строка счётчиков;
 *  «Что обжимаем» — очередь пресса из ЭТК (Ob099Queue.tsx), «Наладка» «Требуется | На прессе | Настроено» и команда
 *  внизу (Ob099Setup.tsx); обжимы и аварии, журналы и «Подключение» — свёрнутые группы (Ob099Folds.tsx).
 *  Агент пресса только читает ПЛК, журнал обжимов и журнал аварий: ERP в пресс не пишет. */

const toneClass = (tone?: Tone) => (tone && tone !== "neutral" && tone !== "ok" ? `tone-${tone}` : "");

const count = (value: number | null) => (value === null ? EMPTY : formatNumber(value));

const hhmm = (value: string | null | undefined) => (value ? formatMoment(value).slice(-5) : "");

function ago(seconds: number | null): string {
  if (seconds === null) return "";
  if (seconds < 60) return `${seconds} с назад`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} мин назад`;
  return `${Math.floor(seconds / 3600)} ч назад`;
}

export interface PressStatus { title: string; tone: Tone; link: string; hint: string }

/** Что делать дальше в состоянии пресса (ob099._state); «Готов»/«Ожидание» — подсказка наладки или «можно обжимать». */
const NEXT_STEP: Record<string, string> = {
  "Нужен сброс": "Сбросьте пресс на его пульте",
  "Сброс выполняется": "Дождитесь конца сброса",
  "Калибровка": "Идёт калибровка — дождитесь конца",
  "Приработка": "Идёт приработка — дождитесь конца",
  "CMK-проверка": "Идёт CMK-проверка — дождитесь конца",
  "Работа": "Наладку меняйте после остановки",
};

/** Строка состояния пресса: что с ним, связь с возрастом сигнала и следующий шаг. `setup` — от наладки: `hint` — что
 *  делать, `note` — что не так («Готов · высота жилы не по ЭТК»). */
export function pressStatus(card: Ob099MachineCard, setup: string | SetupHint = ""): PressStatus {
  const { hint: setupHint, note } = typeof setup === "string" ? { hint: setup, note: "" } : setup;
  const live = card.live;
  if (card.link.code !== "ok") {
    const signal = card.reported_at ? `сигнал ${formatMoment(card.reported_at)}${card.age_seconds === null ? "" : `, ${ago(card.age_seconds)}`}`
      : "сигнала ещё не было";
    if (card.link.code === "stale" || card.link.code === "not_installed") {
      const since = card.reported_at ? `ПК пресса не отвечает с ${formatMoment(card.reported_at)}${card.age_seconds === null ? "" : `, ${ago(card.age_seconds)}`}`
        : "ПК пресса ещё не выходил на связь";
      return { title: "Нет связи с прессом", tone: "danger", link: since,
        hint: "Включите ПК пресса — карточка обновится сама" };
    }
    // The press PC answers, the press does not (the agent's `no_plc`): operator words and what to check, never the
    // agent's own line (that one is the engineer's, in «Подключение»).
    return { title: "Пресс не отвечает", tone: "danger", link: `ПК пресса на связи, ${signal}${live ? " · ниже серым — последние значения" : ""}`,
      hint: "Проверьте, что пресс включён и кабель связи с ПК подключён — карточка обновится сама" };
  }
  const link = card.reported_at ? `на связи ${hhmm(card.reported_at)}` : "сигнала ещё не было";
  if (!live) return { title: "ПК пресса на связи, пресс ещё не ответил", tone: "warn", link, hint: "Проверьте, что пресс включён" };
  const alarm = live.alarms.find((item) => item.tone === "danger" && item.code.startsWith("W80"));
  if (live.state.text === "Авария" || alarm) {
    return { title: `Авария: ${alarm?.text ?? "см. пульт пресса"}`, tone: "danger", link, hint: "Устраните причину и сбросьте аварию на пульте пресса" };
  }
  const { batch_set: set, batch_done: done } = live.counters;
  const running = live.state.text === "Работа";
  const title = running ? set ? `Обжимает ${count(done)} из ${count(set)}` : "Обжимает" : note ? `${live.state.text} · ${note}` : live.state.text;
  const tone: Tone = live.state.tone === "danger" ? "danger" : live.state.tone === "warn" || (note && !running) ? "warn" : "neutral";
  const next = NEXT_STEP[live.state.text] ?? (setupHint || "Пресс готов — можно обжимать");
  return { title, tone, link: running && live.crimp.cfm_on ? `${link} · контроль усилия включён` : link, hint: next };
}

/** «Нож обжима» → «обжима», «Нож отсечки отходов» → «отсечки». */
const toolName = (name: string) => name.replace(/^Нож\s+/i, "").replace(/\s+отходов$/i, "");

/** Счётчики одной строкой под состоянием: партия с полоской, всего, ресурс ножей, обжимы за день; пресс работает —
 *  последний обжим. Нет связи — те же значения серым и время, на которое они верны. */
function Counters({ card, running }: { card: Ob099MachineCard; running: boolean }) {
  const fresh = card.link.code === "ok";
  const { live, today } = card;
  const counters = live?.counters;
  const set = counters?.batch_set ?? null, done = counters?.batch_done ?? null;
  const share = set && done !== null ? Math.min(100, Math.round((done / set) * 100)) : 0;
  const ngShare = today.ng_pct === null || !today.ng ? "" : ` (${formatNumber(today.ng_pct, { digits: 1, minDigits: 1 })} %)`;
  const tools = (live?.tools ?? []).filter((tool) => tool.used_pct !== null);
  const last = today.last;
  const lastTime = /[T ](\d\d:\d\d:\d\d)/.exec(last?.at ?? "")?.[1] ?? "";
  return <div className={`ob099-counters${fresh ? "" : " old"}`} role="group" aria-label="Счётчики и ресурс">
    {live && (set !== null
      ? <span className="c"><span>Партия</span><b className="tnum">{count(done)} из {count(set)}</b><span>шт</span>
        <span className="mini" aria-hidden="true"><i style={{ width: `${share}%` }} /></span></span>
      : <span className="c"><span>Партия</span><b>не задана</b></span>)}
    {counters && counters.total_done !== null && <span className="c"><span>Всего</span><b className="tnum">{count(counters.total_done)}{counters.total_set ? ` из ${count(counters.total_set)}` : ""}</b><span>шт</span></span>}
    {tools.length > 0 && <span className="c"><span>Ножи</span>
      {tools.map((tool, index) => <span key={tool.name} className="c">
        {index > 0 && <span>·</span>}<span>{toolName(tool.name)}</span>
        <b className={`tnum ${toneClass(tool.tone)}`}>{formatNumber(tool.used_pct, { digits: 1, minDigits: 1 })} %</b></span>)}
      <span>ресурса</span></span>}
    {live?.crimp.cfm_on === false && <span className="c"><span>Контроль усилия</span><b className="tone-warn">выключен — брак не будет замечен</b></span>}
    <span className="c"><span>Сегодня</span>
      <b className={`tnum ${today.ng ? "tone-danger" : ""}`}>{today.total ? `${formatNumber(today.total)} обжимов · брак ${formatNumber(today.ng)}${ngShare}` : "обжимов нет"}</b></span>
    {running && last && <span className="c"><span>Последний</span><b className="tnum">{lastTime || EMPTY}</b>
      <span className={last.result === "NG" ? "tone-danger" : ""}>{last.result === "OK" ? "годный" : "брак"}{last.peak === null ? "" : ` · пик ${formatNumber(last.peak)}`}</span></span>}
    {!fresh && card.reported_at && <span className="at">значения на {formatMoment(card.reported_at)}</span>}
  </div>;
}

export function Ob099CardView({ card, incoming, header, canWrite = false }: {
  card: Ob099MachineCard; incoming?: MachineTaskContext; header?: { title: string; close: () => void }; canWrite?: boolean;
}) {
  const fresh = card.link.code === "ok";
  const [hint, setHint] = useState<SetupHint>({ note: "", hint: "" });
  const { setup, error, reload } = usePressSetup(card.inventory);
  // The press queue (steps of the running tasks' ETKs): once a minute, like the machine queue of other machines.
  const loadQueue = useCallback((signal: AbortSignal) => machineQueueApi.queue(card.equipment_id, signal), [card.equipment_id]);
  const { data: queue, error: queueError } = usePolled(loadQueue, 60000, "Не удалось загрузить очередь пресса");
  const status = pressStatus(card, hint);
  const shownAlarm = status.title.startsWith("Авария: ") ? status.title.slice(8) : "";
  const alarms = fresh && card.live ? card.live.alarms.filter((alarm) => alarm.text !== shownAlarm) : [];
  const running = fresh && card.live?.state.text === "Работа";
  return <>
    <header className="machine-card-head ob099-head-bar">
      {header && <h2>{header.title}</h2>}
      {header && <button type="button" className="secondary small" onClick={header.close}>Закрыть</button>}
    </header>
    <div className={`machine-status ob019-strip${status.tone !== "neutral" ? ` is-${status.tone}` : ""}`} role="status" aria-label="Состояние пресса">
      <strong className={`machine-status-title ${toneClass(status.tone)}`}><span className="dot" aria-hidden="true" />{status.title}</strong>
      <span className="machine-status-link">{status.link}</span>
      {status.hint && <span className="machine-status-hint">{status.hint}</span>}
    </div>
    {alarms.length > 0 && <ul className="machine-alarms ob099-alarms" aria-label="Предупреждения пресса">
      {alarms.map((alarm) => <li key={alarm.code} className={toneClass(alarm.tone)}>{alarm.text}</li>)}
    </ul>}
    <Counters card={card} running={running} />
    <Ob099Setup inventory={card.inventory} live={card.live} fresh={fresh} canWrite={canWrite} incoming={incoming}
      setup={setup} error={error} reload={reload} onHint={setHint} queue={queue} queueError={queueError} seenAt={card.reported_at} />
    <Ob099Folds card={card} setup={setup} />
  </>;
}
