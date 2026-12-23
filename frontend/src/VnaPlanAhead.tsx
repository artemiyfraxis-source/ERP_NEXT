import type { ReactNode } from "react";
import { refusalText } from "./vnaBenchApi";
import { correctionAhead, planLost, type AheadWords, type PlanBefore } from "./vnaPlanBefore";
import { aheadDrawn, type StandChain } from "./vnaStandModel";

/** Замер, который впереди: под схемой калибровки — та же схема, но с переходами плана и изделием, ниже — поправка и что мешает. Только показ:
 *  выбирают переходы и пару в сеансе. Стоит на месте графика: до сеанса рисовать на нём нечего. */
export function VnaPlanAhead({ found, chain, scheme, error, numberOf, note, retry }: {
  found: PlanBefore | null; chain: StandChain;
  /** Схема замера — тот же `VnaStand`, что и у стенда, без кнопок. */
  scheme: ReactNode; error: string; numberOf: (id: string) => string; note: string; retry: () => void;
}) {
  const plan = found?.plan ?? null, pair = chain.pair, first = plan?.adapter_to_measure ?? null, refusal = plan?.refusal ?? null, stops = refusal ? refusalText(refusal) : "";
  const empty = !chain.drawn[1].length && !chain.drawn[2].length, drawn = aheadDrawn(plan, chain);
  if (plan && !drawn) return null;   // причину говорит пульт, рядом с клавишей; рисовать нечего
  const correction = found && !pair?.gap ? correctionAhead(found.target, found.plan, numberOf) : null;
  const line = (name: string, words: AheadWords) => <div key={name} data-tone={words.tone}><dt>{name}</dt><dd>{words.text}</dd></div>;
  return <section className="vb-ahead" aria-label="План замера" aria-busy={!plan && !error || undefined}>
    <h3>Замер <span>{!plan ? "" : refusal || pair?.gap ? "что понадобится на портах" : empty && !pair?.partner ? "на порты ставится само изделие" : "поставить после калибровки, приготовьте заранее"}</span></h3>
    {error ? <p className="vb-ahead-line tone-warn" role="alert">{planLost(error)} <button type="button" className="secondary" onClick={retry}>Повторить</button></p>
      : !plan ? <p className="vb-ahead-line empty" role="status">Считаю план замера…</p> : null}
    {drawn && scheme}
    {plan && <dl>
      {stops && line("Что мешает", { text: stops, tone: refusal?.code === "no_adapter" ? "warn" : "danger" })}
      {!stops && pair?.gap && line("Парный переход", { text: pair.text, tone: "warn" })}
      {pair?.open && !stops && line("Порт 2", { text: [pair.open, pair.other].filter(Boolean).join(". "), tone: "warn" })}
      {first && line("Сначала снять", { text: `${first.number}: файла снятия нет`, tone: "warn" })}
      {correction && line("Поправка", correction)}
      {plan.no_norm_reason && !refusal && line("Норма", { text: plan.no_norm_reason, tone: "warn" })}
      {note && line("Заметьте", { text: note })}
      {(plan.resource_warnings ?? []).map((one) => line(`Ресурс ${one.number}`, { text: one.text, tone: "warn" }))}
    </dl>}
  </section>;
}
