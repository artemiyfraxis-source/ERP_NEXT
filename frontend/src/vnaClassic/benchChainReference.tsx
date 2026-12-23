import type { ReactNode } from "react";
import type { ProductionInstrument } from "../api";
import { ReplaceMenu } from "./VnaStand";
import { identLine, standItemTitle } from "./VnaBench";
import { fixtureChain, type VnaBenchFixture, type VnaBenchFixtureChoice, type VnaBenchIdent, type VnaBenchPlan, type VnaBenchSession, type VnaBenchTarget } from "./vnaBenchApi";

/* Справочник для теста: цепочка подключения такой, какой её рисовало окно ВАЦ до «Окна = стенда» (VNA-T1, 21.12.2026). Нужна
   только тесту совпадения (`VnaStand.test.tsx`): новая схема показывает те же звенья в том же порядке. В приложение не входит. */

type ChainBox = VnaBenchIdent & { id: string; number: string; text: string; auto: boolean; side: "left" | "right"; index: number };

/** Номер · артикул одной строкой (номер жирным), длинное — с многоточием и полным текстом в подсказке. */
function IdentHead({ number, ident, children }: { number: string; ident: VnaBenchIdent | null | undefined; children?: ReactNode }) {
  return <span className="vnac-chain-number"><b>{number}</b>
    {ident?.article && <span className="vnac-chain-article" title={ident.article}>· {ident.article}</span>}{children}</span>;
}

/** Цепочка подключения прямоугольниками (владелец 04.12.2026): Порт 1 → кабель порта → переход(ы) → ИЗДЕЛИЕ ← переход(ы) ←
 *  кабель порта ← Порт 2. Переходы — из плана (КБ, своя сборка) или из цепочки оснастки СИ; у перехода «заменить ▾» со
 *  списком подходящих по разъёмам (снятые первыми). */
export function BenchChain({ session, target, targetCard, plan, fixtures, suggested, locked, onSide, onPorts }: {
  session: VnaBenchSession; target: VnaBenchTarget; targetCard?: VnaBenchIdent | null; plan: VnaBenchPlan; fixtures: ProductionInstrument[] | null;
  suggested: { ids: Set<string>; choices: Record<"left" | "right", VnaBenchFixtureChoice[]> } | null; locked: boolean;
  onSide: (side: "left" | "right", value: VnaBenchFixture[] | null) => void;
  onPorts: (ports: { port1?: string | null; port2?: string | null }) => void;
}) {
  const instrument = target.kind === "instrument";
  const nameOf = (id: string) => {
    const choice = [...(suggested?.choices.left ?? []), ...(suggested?.choices.right ?? [])].find((item) => item.instrument_id === id);
    if (choice) return { number: choice.number, text: choice.text, article: choice.article, serial_number: choice.serial_number, grn: choice.grn };
    const card = fixtures?.find((item) => item.id === id);
    return { number: card?.inventory_number ?? "…", text: card?.name ?? "", article: card?.article, serial_number: card?.serial_number,
      grn: card?.warehouse_grn };
  };
  const chosenPorts = { port1: target.kind !== "instrument" ? target.port1 ?? session.ports?.port1 : null,
    port2: target.kind !== "instrument" ? target.port2 ?? session.ports?.port2 : null };
  const boxes = (side: "left" | "right"): ChainBox[] => {
    if (instrument) {
      return fixtureChain(target[side]).map((fixture, index) => ({ id: fixture.instrument_id, ...nameOf(fixture.instrument_id),
        auto: Boolean(suggested?.ids.has(fixture.instrument_id)), side, index }));
    }
    return (plan.adapters ?? []).filter((adapter) => adapter.end === (side === "left" ? "A" : "B")).map((adapter, index) => ({
      id: adapter.instrument_id, number: adapter.number, text: adapter.text || adapter.name, side, index,
      article: adapter.article, serial_number: adapter.serial_number, grn: adapter.grn,
      auto: !chosenPorts[side === "left" ? "port1" : "port2"] && !plan.chain?.manual }));
  };
  const left = boxes("left"), right = boxes("right");
  const planned = (end: "A" | "B") => (plan.adapters ?? []).find((adapter) => adapter.end === end)?.instrument_id ?? "";
  function replace(box: { side: "left" | "right"; index: number; id: string | null }, count: number): ReactNode {
    if (locked) return null;
    if (instrument) {
      const options = suggested?.choices[box.side] ?? [];
      if (!options.length || count > 1) return null;
      return <ReplaceMenu label={box.id ? `Заменить ${nameOf(box.id).number}` : `Переход ${box.side === "left" ? "слева" : "справа"}`}
        summary={box.id ? "заменить" : "добавить переход"} items={[
          ...options.map((option) => ({ key: option.instrument_id, number: option.number, text: option.text, ident: option, on: option.instrument_id === box.id,
            note: option.measured ? "снят — поправка учтётся" : "померить сначала",
            pick: () => onSide(box.side, [{ instrument_id: option.instrument_id, reversed: option.reversed }]) })),
          { key: "", number: "напрямую", text: "без перехода", on: !box.id, note: "", pick: () => onSide(box.side, null) },
        ]} />;
    }
    const port = box.side === "left" ? "port1" : "port2";
    const options = plan.adapter_choices?.[port] ?? [];
    if (options.length < 2 || !box.id) return null;
    const port1 = planned("A"), port2 = planned("B");
    return <ReplaceMenu label={`Заменить ${box.id ? options.find((option) => option.instrument_id === box.id)?.number ?? "" : "переход"}`} summary="заменить"
      items={options.map((option) => ({ key: option.instrument_id, number: option.number, text: option.text, ident: option, on: option.instrument_id === box.id, note: "",
        pick: () => onPorts(port === "port1" ? { port1: option.instrument_id, port2 } : { port1, port2: option.instrument_id }) }))} />;
  }
  const cable = (port: 1 | 2) => {
    const view = session.cables?.find((entry) => entry.port === port);
    if (!view?.cable && !view?.adapter) return null;
    return <div className="vnac-chain-box">
      <span className="vnac-chain-label">Кабель порта {port}</span>
      <IdentHead number={view.cable?.number ?? "—"} ident={view.cable} />
      {identLine(view.cable) && <span className="vnac-chain-ident">{identLine(view.cable)}</span>}
      <span className="vnac-chain-text">{view.cable?.text || view.cable?.name || ""}</span>
      {view.adapter && <span className="vnac-chain-text vna-chain-permanent" title={[view.adapter.article, identLine(view.adapter)].filter(Boolean).join(" · ")}>
        + {view.adapter.number}{view.adapter.article ? ` · ${view.adapter.article}` : ""} — постоянно, в калибровке{identLine(view.adapter) ? ` · ${identLine(view.adapter)}` : ""}</span>}
    </div>;
  };
  const adapterBox = (box: ChainBox, count: number) => <div className="vnac-chain-box" key={`${box.side}-${box.id}-${box.index}`}>
    <span className="vnac-chain-label vnac-chain-labelrow">Переход{replace(box, count)}</span>
    <IdentHead number={box.number} ident={box} />
    {identLine(box) && <span className="vnac-chain-ident">{identLine(box)}</span>}
    <span className="vnac-chain-text">{box.text}</span>
    {box.auto && <span className="vnac-chip" data-tone="ok">подобран по разъёмам</span>}
  </div>;
  const empty = (side: "left" | "right") => {
    const control = replace({ side, index: 0, id: null }, 0);
    return control ? <div className="vnac-chain-box vnac-chain-direct"><span className="vnac-chain-label">Без перехода</span>{control}</div> : null;
  };
  const arrow = (direction: "→" | "←") => <span className="vnac-chain-arrow" aria-hidden="true">{direction}</span>;
  const itemTitle = standItemTitle(target);
  // Зав. № СИ уже в шапке карточки — здесь только артикул и ГРН (из ответа сервера, до замера — из реестра СИ).
  const itemCard = target.kind === "instrument" ? fixtures?.find((card) => card.id === target.instrument_id) : undefined;
  const itemIdent = target.kind === "instrument"
    ? { article: targetCard?.article || itemCard?.article || "", grn: targetCard?.grn || itemCard?.warehouse_grn || "" } : null;
  const parts: ReactNode[] = [<div className="vnac-chain-port" key="p1"><b>Порт 1</b><span>ВАЦ</span></div>];
  const push = (node: ReactNode, direction: "→" | "←", key: string) => { if (node) parts.push(<span key={`a-${key}`} className="vnac-chain-step">{arrow(direction)}{node}</span>); };
  push(cable(1), "→", "c1");
  if (left.length) left.forEach((box) => push(adapterBox(box, left.length), "→", `l${box.index}`)); else push(empty("left"), "→", "l");
  push(<div className="vnac-chain-box vnac-chain-item">
    <span className="vnac-chain-label">Изделие · {target.kind === "instrument" ? "сторона 1 ↔ сторона 2" : "сторона А ↔ сторона Б"}</span>
    <b>{itemTitle}</b>
    {(itemIdent?.article || itemIdent?.grn) && <span className="vnac-chain-ident">{[itemIdent.article, itemIdent.grn ? `ГРН ${itemIdent.grn}` : ""].filter(Boolean).join(" · ")}</span>}
  </div>, "→", "item");
  const rightShown = [...right].reverse();
  if (rightShown.length) rightShown.forEach((box) => push(adapterBox(box, right.length), "←", `r${box.index}`)); else push(empty("right"), "←", "r");
  push(cable(2), "←", "c2");
  parts.push(<span key="p2" className="vnac-chain-step">{arrow("←")}<div className="vnac-chain-port"><b>Порт 2</b><span>ВАЦ</span></div></span>);
  return <div className="vnac-chain" role="group" aria-label="Цепочка подключения">{parts}</div>;
}

