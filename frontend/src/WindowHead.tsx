import type { ReactNode } from "react";
import "./techcards.css";

/** Шапка окна: название, факты справа и ×; остаётся видна при прокрутке. Общая для окон карточки операции и ЭТК. */
export function WindowHead({ title, sub, children, close }: { title: ReactNode; sub?: ReactNode; children?: ReactNode; close: () => void }) {
  return <header className="manual-stock-head tc-window-head">
    <div className="tc-window-title"><h2>{title}</h2>{sub && <span className="muted">{sub}</span>}</div>
    <div className="tc-window-acts">{children}<button type="button" className="tc-win-x" aria-label="Закрыть" title="Закрыть (Esc)" onClick={close}>×</button></div>
  </header>;
}
