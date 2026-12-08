import type { ReactNode } from "react";

/* Текст ошибки действия «Комплектации и выдачи». Сервер отвечает «Партия <ГРН> заблокирована: требуется решение ОТК» без id партии:
   ГРН в таком сообщении — ссылка на склад с фильтром по этому ГРН (приложение слушает popstate, страница не перезагружается). */

const BLOCKED = /(Партия\s+)(\S+?)(\s+заблокирована)/;

export function openLotInWarehouse(grn: string) {
  const url = new URL(window.location.href);
  for (const key of ["block", "tab", "view", "q"]) url.searchParams.delete(key);
  url.searchParams.set("section", "stock");
  url.searchParams.set("q", grn);
  window.history.pushState({}, "", url);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

export function FulfillmentErrorText({ text }: { text: string }): ReactNode {
  const found = BLOCKED.exec(text);
  if (!found) return text;
  const [whole, before, grn, after] = found;
  const head = text.slice(0, found.index);
  const tail = text.slice(found.index + whole.length);
  const href = `?section=stock&q=${encodeURIComponent(grn)}`;
  return <>
    {head}{before}
    <a className="link-button" href={href} title="Открыть партию на складе" onClick={(event) => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.button !== 0) return;
      event.preventDefault();
      openLotInWarehouse(grn);
    }}>{grn}</a>
    {after}{tail}
  </>;
}
