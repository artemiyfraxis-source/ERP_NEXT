import type { ReactNode } from "react";
import { refusalText, type VnaBenchAdapter, type VnaBenchPlan, type VnaBenchTarget } from "./vnaBenchApi";
import { correctionAhead, type AheadWords } from "./vnaPlanBefore";
import type { StandChain } from "./vnaStandModel";

/** Замер, который впереди: под схемой калибровки — та же схема, но с переходами плана и изделием, ниже — поправка и что мешает. Стоит на
 *  месте графика: до калибровки рисовать на нём нечего. */
export function VnaPlanAhead({ target, plan, chain, scheme, error, numberOf, note, advice, applyAdvice, measureFirst, retry }: {
  target: VnaBenchTarget; plan: VnaBenchPlan | null; chain: StandChain;
  /** Схема замера — тот же `VnaStand`, что и у стенда. */
  scheme: ReactNode; error: string; numberOf: (id: string) => string; note: string;
  /** Другой набор переходов на портах, с которым изделие меряется; `applyAdvice` null — сеанс уже открыт, порты в нём не меняют. */
  advice: string; applyAdvice: (() => void) | null;
  measureFirst: ((adapter: VnaBenchAdapter) => void) | null; retry: (() => void) | null;
}) {
  const empty = !chain.drawn[1].length && !chain.drawn[2].length, refusal = plan?.refusal ?? null, stops = refusal ? refusalText(refusal) : "";
  const pair = chain.pair, first = plan?.adapter_to_measure ?? null;
  // Отказ не про переходы (нет ЭТК, нормы, карточки): рисовать замер, которого не будет, не из чего.
  const drawn = Boolean(plan) && !(refusal && empty && !pair && refusal.code !== "no_adapter");
  const correction: AheadWords | null = plan && !pair?.gap ? correctionAhead(target, plan, numberOf) : null;
  const line = (name: string, words: AheadWords, act?: ReactNode) => <div key={name} data-tone={words.tone}><dt>{name}</dt><dd><span>{words.text}</span>{act}</dd></div>;
  return <section className="vb-ahead" aria-label="План замера" aria-busy={!plan && !error || undefined}>
    <h3>Замер <span>{!plan || !drawn ? "" : refusal || pair?.gap ? "что понадобится на портах" : empty && !pair?.partner ? "на порты ставится само изделие" : "поставить после калибровки, приготовьте заранее"}</span></h3>
    {error ? <p className="vb-ahead-line tone-warn" role="alert">План замера не прочитан: {error} {retry && <button type="button" className="secondary" onClick={retry}>Повторить</button>}</p>
      : !plan ? <p className="vb-ahead-line empty" role="status">Считаю план замера…</p> : null}
    {drawn && scheme}
    {plan && <dl>
      {stops && line("Что мешает", { text: stops, tone: refusal?.code === "no_adapter" ? "warn" : "danger" })}
      {!stops && pair?.gap && line("Парный переход", { text: pair.text, tone: "warn" })}
      {pair?.open && !stops && line("Порт 2", { text: [pair.open, pair.other].filter(Boolean).join(". "), tone: "warn" })}
      {advice && line("Переходы портов", { text: applyAdvice ? `${advice} до калибровки: так изделие меряется` : `${advice} в новом сеансе: в этом калибровка не подойдёт` },
        applyAdvice && <button type="button" className="primary" onClick={applyAdvice}>Сделать так</button>)}
      {first && measureFirst && line("Сначала снять", { text: `Файла ${first.number} нет`, tone: "warn" }, <button type="button" className="secondary" onClick={() => measureFirst(first)}>Померить {first.number}</button>)}
      {correction && line("Поправка", correction)}
      {plan.no_norm_reason && !refusal && line("Норма", { text: plan.no_norm_reason, tone: "warn" })}
      {note && line("Заметьте", { text: note })}
      {(plan.resource_warnings ?? []).map((one) => line(`Ресурс ${one.number}`, { text: one.text, tone: "warn" }))}
    </dl>}
  </section>;
}
