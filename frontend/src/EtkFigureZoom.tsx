import { useRef, useState, type ReactNode } from "react";
import { PageWindow } from "./PageWindow";
import "./EtkFigureZoom.css";

/** Рисунок ЭТК на всю ширину своего блока; щелчок, Enter или пробел открывают его крупно в окне. Окно — `PageWindow`:
 *  Esc, щелчок мимо окна и кнопка «Закрыть» закрывают, фокус возвращается на рисунок. Рисунок — готовый SVG (`svg`)
 *  или любое содержимое (`children`); в окне он рисуется второй раз по ширине окна. */
export function EtkFigureZoom({ title, svg, children }: { title: string; svg?: string; children?: ReactNode }) {
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const figure = (className: string) => svg !== undefined
    ? <div className={className} dangerouslySetInnerHTML={{ __html: svg }} />
    : <div className={className}>{children}</div>;
  const close = () => {
    setOpen(false);
    // Окно возвращает фокус тому, кто был активен при открытии; если им не был рисунок (щелчок мышью в Safari) — ему.
    setTimeout(() => trigger.current?.focus(), 0);
  };
  return (
    <>
      <button ref={trigger} type="button" className="etk-zoom" aria-label="Увеличить рисунок" aria-haspopup="dialog" title={`Увеличить рисунок: ${title}`}
        onClick={() => setOpen(true)}>
        {figure("etk-zoom-figure")}
        <span className="etk-zoom-hint" aria-hidden="true">Увеличить</span>
      </button>
      {open && (
        <PageWindow label={title} close={close} size="table" dismissable>
          <div className="etk-zoom-window">
            <div className="etk-zoom-head">
              <h2>{title}</h2>
              <button type="button" className="secondary small" onClick={close}>Закрыть</button>
            </div>
            {figure("etk-zoom-big")}
          </div>
        </PageWindow>
      )}
    </>
  );
}
