import { useState, type ReactNode } from "react";
import { WorkJournal } from "./ManualJobsPage";
import { EMPTY, formatDay, formatMoment, formatNumber } from "./format";
import { formatServerMoment } from "./serverTime";
import type { Ob099MachineCard, Ob099Today, Tone, UnitSetup } from "./machinesApi";

/** Свёрнутые группы внизу карточки пресса (макет владельца 08.12.2026), у каждой одна строка итога: «Обжимы и аварии»,
 *  «Журнал наладки», «Журнал работ», «Подключение» — последним. Оператору они не нужны, инженеру и мастеру — да. */

type Fact = [label: string, value: string, tone?: Tone];

const toneClass = (tone?: Tone) => (tone && tone !== "neutral" && tone !== "ok" ? `tone-${tone}` : "");
const plain = (value: string | null | undefined) => (value ? value : EMPTY);

function Facts({ title, facts, empty }: { title: string; facts: Fact[]; empty?: string }) {
  return <section className="machine-facts" aria-label={title}>
    <h3>{title}</h3>
    {facts.length === 0
      ? <p className="machine-muted machine-none">{empty}</p>
      : <dl>
        {facts.map(([label, value, tone], index) => <div key={`${label}-${index}`}>
          <dt>{label}</dt>
          <dd className={toneClass(tone)}>{value}</dd>
        </div>)}
      </dl>}
  </section>;
}

function dayFacts(today: Ob099Today): Fact[][] {
  const last = today.last;
  const ngShare = today.ng_pct === null ? "" : ` · ${formatNumber(today.ng_pct, { digits: 1, minDigits: 1 })} %`;
  return [
    [
      ["Всего обжимов", formatNumber(today.total)],
      ["Годных", formatNumber(today.ok)],
      ["Брак", `${formatNumber(today.ng)}${ngShare}`, today.ng ? "danger" : undefined],
      ["Последний обжим", last
        ? [formatServerMoment(last.at), last.result === "OK" ? "годный" : "брак",
          last.peak === null ? "" : `пик ${formatNumber(last.peak)}`].filter(Boolean).join(" · ")
        : EMPTY, last?.result === "NG" ? "danger" : undefined],
    ],
    today.ng_reasons.map((reason): Fact => [reason.text, formatNumber(reason.count), "danger"]),
    today.alarms.map((alarm): Fact => [alarm.text,
      `${formatNumber(alarm.count)}${alarm.last_at ? ` · последняя ${formatServerMoment(alarm.last_at)}` : ""}`]),
  ];
}

function Fold({ title, summary, children, lazy = false }: { title: string; summary: string; children: ReactNode; lazy?: boolean }) {
  const [opened, setOpened] = useState(false);
  return <details className="machine-extra ob099-fold" onToggle={(event) => setOpened(event.currentTarget.open)}>
    <summary>{title}<span className="fold-sum"> · {summary}</span></summary>
    {(!lazy || opened) && children}
  </details>;
}

/** Агент и связь: то, что нужно инженеру (ПК, адрес, версия агента, сырой текст ошибки агента). */
function Connection({ card }: { card: Ob099MachineCard }) {
  const raw = card.error_raw ?? (card.error && card.error !== card.link.text ? card.error : "");
  const head = [card.pc ? `ПК ${card.pc}` : "", card.ip, card.bridge_version ? `агент ${card.bridge_version}` : ""].filter(Boolean).join(", ");
  return <Fold title="Подключение" summary={`${head || "нет данных"}${raw ? " · есть ошибка агента" : ""}`}>
    <Facts title="Подключение" facts={[
      ["ПК", plain(card.pc)], ["Адрес", plain(card.ip)], ["Агент", plain(card.bridge_version)],
      ...(card.channel ? [["Обмен с сервером", card.channel.text] as Fact] : []),
      ["Связь с ПЛК", plain(card.service_version)], ["Номер оборудования", plain(card.live?.job.equipment_no)],
      ["Сигнал ПК", card.reported_at ? formatMoment(card.reported_at) : "ещё не было"],
    ]} />
    {raw && <p className="ob099-raw"><span className="machine-muted">Последняя ошибка агента: </span><code>{raw}</code></p>}
  </Fold>;
}

export function Ob099Folds({ card, setup }: { card: Ob099MachineCard; setup: UnitSetup | null }) {
  const today = card.today;
  const day = formatDay(today.day).slice(0, 5);
  const [crimps, reasons, alarms] = dayFacts(today);
  const alarmCount = today.alarms.reduce((sum, item) => sum + item.count, 0);
  const last = setup?.history[0];
  return <div className="ob099-folds">
    <Fold title="Обжимы и аварии" summary={`за ${day} · ${today.total ? `${formatNumber(today.total)} обжимов, брак ${formatNumber(today.ng)}` : "обжимов нет"}, ${alarmCount ? `аварий ${formatNumber(alarmCount)}` : "аварий нет"}`}>
      <div className="machine-grid">
        <Facts title={`Обжимы за ${day}`} facts={crimps} />
        <Facts title={`Причины брака за ${day}`} facts={reasons} empty="Брака нет" />
        <Facts title={`Аварии за ${day}`} facts={alarms} empty="Аварий нет" />
      </div>
    </Fold>
    <Fold title="Журнал наладки" summary={last ? `последняя ${formatMoment(last.at)}, ${last.by}` : "записей нет"}>
      <section className="machine-facts" aria-label="Журнал наладки">
        <h3>Журнал наладки</h3>
        {!setup?.history.length ? <p className="machine-muted machine-none">Записей наладки нет</p>
          : <ul className="machine-commands">{setup.history.map((item, index) => <li key={index}>
            <span className="machine-mono">{formatMoment(item.at)}</span><span>{item.by}</span>
            <span>{item.operation ? `по заданию: ${item.operation}` : `без задания: ${item.reason}`}</span>
            <span>{Object.entries(item.values).map(([key, text]) => `${setup.parameters.find((row) => row.key === key)?.label ?? key} ${/^-?\d+\.\d+$/.test(text) ? text.replace(".", ",") : text}`).join(", ")}</span>
            {item.as_is && <span className="tone-warn">как есть: {item.as_is_reason || EMPTY}{(item.deviations ?? []).map((row) =>
              ` · ${row.parameter}: нужно ${row.required || EMPTY}, на прессе ${row.on_machine || EMPTY}, записано ${row.recorded || EMPTY}`).join("")}</span>}
            {item.not_checked && <span className="tone-warn">не сверено с ЭТК — {item.not_checked}</span>}
            {/* Без «как есть» сервер пишет только отличие от числа ЭТК без допуска — это не нарушение, просто след. */}
            {!item.as_is && (item.deviations ?? []).length > 0 && <span className="machine-muted">отличие от ЭТК: {(item.deviations ?? []).map((row) =>
              `${row.parameter} ${row.recorded || EMPTY} — ${row.required || EMPTY}`).join("; ")}</span>}
          </li>)}</ul>}
      </section>
    </Fold>
    <Fold title="Журнал работ" summary="ручные работы и смены на прессе" lazy>
      <WorkJournal equipmentId={card.equipment_id} />
    </Fold>
    <Connection card={card} />
  </div>;
}
