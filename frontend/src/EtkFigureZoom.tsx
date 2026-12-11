import { useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { PageWindow } from "./PageWindow";
import "./EtkFigureZoom.css";

/** Рисунок ЭТК на всю ширину своего блока; щелчок, Enter или пробел открывают его крупно в окне. Окно — `PageWindow`:
 *  Esc, щелчок мимо окна и кнопка «Закрыть» закрывают, фокус возвращается на рисунок. Рисунок — готовый SVG (`svg`)
 *  или любое содержимое (`children`); в окне он рисуется второй раз по ширине окна. */
export function EtkFigureZoom({ title, svg, children }: { title: string; svg?: string; children?: ReactNode }) {
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const big = useRef<HTMLDivElement>(null);
  const suffix = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  // Крупная копия — тот же SVG второй раз на странице: её id (маркеры стрелок, штриховки, градиенты) и ссылки на них
  // переименованы, чтобы копия не ссылалась на определения рисунка на листе.
  useLayoutEffect(() => { if (open && big.current) uniqueIds(big.current, `-z${suffix}`); }, [open, suffix]);
  const figure = (className: string, ref?: typeof big) => svg !== undefined
    ? <div ref={ref} className={className} dangerouslySetInnerHTML={{ __html: svg }} />
    : <div ref={ref} className={className}>{children}</div>;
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
            {figure("etk-zoom-big", big)}
          </div>
        </PageWindow>
      )}
    </>
  );
}

/** id внутри `root` с суффиксом и ссылки на них (`url(#id)` в атрибутах и стилях, `href`/`xlink:href="#id"`). */
function uniqueIds(root: HTMLElement, suffix: string) {
  const renamed = new Map<string, string>();
  root.querySelectorAll<Element>("[id]").forEach((element) => {
    if (element.id.endsWith(suffix)) return;
    renamed.set(element.id, `${element.id}${suffix}`);
    element.id = `${element.id}${suffix}`;
  });
  if (!renamed.size) return;
  root.querySelectorAll<Element>("*").forEach((element) => {
    [...element.attributes].forEach((attribute) => {
      const value = attribute.value.replace(/url\(\s*#([^)\s]+)\s*\)/g, (match, id: string) => (renamed.has(id) ? `url(#${renamed.get(id)})` : match))
        .replace(/^#(.+)$/, (match, id: string) => (renamed.has(id) && /href$/i.test(attribute.name) ? `#${renamed.get(id)}` : match));
      if (value !== attribute.value) element.setAttribute(attribute.name, value);
    });
  });
}
