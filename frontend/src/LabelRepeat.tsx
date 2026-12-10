import "./warehouseReceipt.css";
import { PageWindow } from "./PageWindow";
import { plural } from "./format";

/* A repeat print of a lot's labels is a conscious step wherever it is made (owner, 10.12.2026): the button reads
   «Ещё раз…» and the ERP confirmation names how many labels and which print it will be. A first print asks nothing. */

/** Where a print was made; the server journals it and the lot's history says it. */
export type PrintSource = "delivery" | "lot_card" | "printer" | "receipt";

export const LABEL_FORMS = ["этикетку", "этикетки", "этикеток"] as const;

export type RepeatAsk = { title: string; text: string; yes: string; run: () => void };

/** «Напечатать ещё 8 этикеток для ГРН …? Это будет 2-я печать»; `prints` — how many prints the lot has now. */
export function repeatAsk(prints: number, copies: number, grn: string, run: () => void): RepeatAsk {
  return {
    title: "Напечатать ещё раз?",
    text: `Напечатать ещё ${copies} ${plural(copies, LABEL_FORMS)} для ГРН ${grn}? Это будет ${prints + 1}-я печать.`,
    yes: `Напечатать ${copies} ${plural(copies, LABEL_FORMS)}`,
    run,
  };
}

export function RepeatConfirm({ ask, close }: { ask: RepeatAsk | null; close: () => void }) {
  if (!ask) return null;
  return <PageWindow label={ask.title} width={560} close={close}>
    <div className="panel wr-ask">
      <h2>{ask.title}</h2>
      <p>{ask.text}</p>
      <div className="wr-ask-actions">
        <button type="button" className="secondary" autoFocus onClick={close}>Вернуться</button>
        <button type="button" className="primary" onClick={() => { const run = ask.run; close(); run(); }}>{ask.yes}</button>
      </div>
    </div>
  </PageWindow>;
}
