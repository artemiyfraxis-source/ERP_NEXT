import { fixtureChain, withSide } from "./vnaBenchApi";
import type { VnaBenchFixture, VnaBenchFixtureChoice, VnaBenchState, VnaBenchTarget, VnaPlanParts, VnaStandLinkInput } from "./vnaBenchApi";
import { benchTargetKey, saidLinks } from "./vnaBenchWorkflow";
import type { StandChosen } from "./vnaStandModel";

/* Переходы, которые человек выбрал для СИ или пары до сеанса, — предложение для стенда, по портам. Что стоит на самом деле, говорит стенд сеанса
   (и «из прошлого раза» тоже): то же — подтвердить, другое — снять и поставить, пусто — поставить. Сервер меряет по показанному плану, а не
   по стенду, поэтому выбор сам по себе не теряется: его отпускает человек или окно говорит, что он сброшен. КБ и своей сборке переходы
   выбирают в сеансе. */

export type Port = 1 | 2;
type Instrument = Extract<VnaBenchTarget, { kind: "instrument" }>;
/** `ids` — что выбрано, `rows` — вся цепочка порта с ним. */
export interface PortPick { ids: string[]; rows: StandChosen[] }
export interface Picks { key: string; ports: Partial<Record<Port, PortPick>>;
  /** Что показано для порта, которого человек не трогал: предложение, пока на порт ничего не записали. */
  rest: { left: VnaBenchFixture[] | null; right: VnaBenchFixture[] | null } }
const PORTS = [1, 2] as const, sideOf = (port: Port) => port === 1 ? "left" as const : "right" as const;
const linksOf = (state: VnaBenchState | null | undefined, port: Port) => state?.session?.status === "open" ? state.stand?.links?.find((entry) => entry.port === port)?.links ?? [] : [];
const has = (links: readonly { instrument_id: string }[], ids: readonly string[]) => ids.every((id) => links.some((link) => link.instrument_id === id));

/** Порты, на которых выбранное ещё не стоит: не подтверждённое «из прошлого раза» — не стоит. */
export function pendingPicks(picks: Picks | null, state: VnaBenchState | null | undefined): Partial<Record<Port, PortPick>> {
  const open: Partial<Record<Port, PortPick>> = {};
  for (const port of PORTS) { const pick = picks?.ports[port], links = linksOf(state, port);
    if (pick && !(has(links, pick.ids) && !links.some((link) => link.carried_over))) open[port] = pick; }
  return open;
}
/** Выбор поверх цели, которая уже следует стенду. Порт, где выбранное стоит, ведёт стенд. `offer` — подбор СИ: что поставить на порт,
 *  которого человек не трогал. */
export function withPicks(target: VnaBenchTarget, picks: Picks, state: VnaBenchState | null | undefined, offer: Record<"left" | "right", VnaBenchFixtureChoice[]> | null = null): VnaBenchTarget {
  const open = pendingPicks(picks, state);
  if (target.kind !== "instrument" || !open[1] && !open[2] && !target.pair_with) return target;   // паре сервер не подбирает: показанное ей для другого порта остаётся предложением
  const next = { ...target }, taken = new Set(PORTS.flatMap((port) => open[port]?.rows.map((row) => row.id) ?? []));
  for (const port of PORTS) { const side = sideOf(port), pick = open[port];
    if (pick) { next[side] = pick.rows.map((row) => withSide({ instrument_id: row.id }, row.reversed)); continue; }
    // Один переход на два порта не поставить: выбранный здесь занят другим портом.
    const free = (list: readonly VnaBenchFixture[]) => list.length > 0 && !list.some((one) => taken.has(one.instrument_id));
    const own = fixtureChain(next[side]), other = offer?.[side].find((one) => one.measured && !taken.has(one.instrument_id));
    next[side] = free(own) ? saidLinks(own) : free(picks.rest[side] ?? []) ? picks.rest[side] : other ? saidLinks([{ instrument_id: other.instrument_id, reversed: other.reversed }]) : null; }
  return next;
}
/** Выбор на порту: `next` — цель с ним, `plan` — принятый план, из него — чем переход назван; `stood` — что подобрано было и до него. */
export function pickPort(was: Picks | null, next: Instrument, plan: VnaPlanParts, port: Port, links: readonly VnaStandLinkInput[], stood: ReadonlySet<string>): Picks {
  const rows = links.map((link): StandChosen => { const one = plan.adapters?.find((entry) => entry.end === (port === 1 ? "A" : "B") && entry.instrument_id === link.instrument_id);
    return { id: link.instrument_id, number: one?.number ?? "…", name: one?.name, text: one?.text ?? "", article: one?.article, serial_number: one?.serial_number, grn: one?.grn, reversed: one?.reversed ?? link.reversed ?? null }; });
  const key = benchTargetKey(next), before = was?.key === key ? was.ports : {}, all = rows.map((row) => row.id), fresh = all.filter((id) => !stood.has(id));
  return { key, ports: { ...before, [port]: { ids: [...new Set([...(fresh.length ? fresh : all), ...(before[port]?.ids ?? []).filter((id) => all.includes(id))])], rows } }, rest: { left: saidLinks(next.left), right: saidLinks(next.right) } };
}
/** Сеанс открыт: для порта, которого человек не трогал, предложением остаётся то, что схема показывала последним. */
export const withShown = (picks: Picks, shown: VnaBenchTarget | null): Picks => shown?.kind === "instrument" && benchTargetKey(shown) === picks.key ? { ...picks, rest: { left: saidLinks(shown.left), right: saidLinks(shown.right) } } : picks;
/** Порты записаны на стенд. Поставили выбранное — дальше ведёт стенд; сняли — выбранное ещё впереди; поставили другое — человек передумал,
 *  и окно говорит об этом (`said`). */
export function afterWrite(picks: Picks, target: VnaBenchTarget, written: ReadonlyMap<Port, readonly { instrument_id: string }[]>): { picks: Picks | null; said: string } {
  const ports = { ...picks.ports }, said: string[] = [];
  for (const [port, links] of written) { const pick = ports[port];
    if (!pick || !links.length) continue;
    if (!has(links, pick.ids)) said.push(`порт ${port}: вместо выбранного до сеанса ${numbersOf(pick)} — то, что записано на стенде`);
    delete ports[port]; }
  // Порт записан — дальше, как всегда, ведёт стенд: снимут с него переход — окно предложит выбрать, а не вернуть прежний.
  const left = (port: Port) => target.kind === "instrument" && target.pair_with && !written.get(port)?.length ? picks.rest[sideOf(port)] : null, rest = { left: left(1), right: left(2) };
  return { picks: ports[1] || ports[2] || rest.left || rest.right ? { ...picks, ports, rest } : null, said: capital(said.join("; ")) };
}
const numbersOf = (pick: PortPick) => pick.rows.filter((row) => pick.ids.includes(row.id)).map((row) => row.number).join(", ");
const capital = (text: string) => text && `${text.charAt(0).toUpperCase()}${text.slice(1)}`;
/** «Выбор сброшен: ВО.946 на порту 1 — …»; "" — сбрасывать было нечего. */
export const dropped = (ports: Partial<Record<Port, PortPick>> | undefined, why: string): string => { const list = PORTS.filter((port) => ports?.[port]).map((port) => `${numbersOf(ports![port]!)} на порту ${port}`);
  return list.length ? `Выбор сброшен: ${list.join(", ")} — ${why}` : ""; };
