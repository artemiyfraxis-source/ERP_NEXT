/* Ответ сервера на действие в отгрузке — одним видом на всех экранах: что сделано — зелёной строкой, слова сервера
   («перепечатайте PL…», «прежняя доставка осталась в…») — жёлтой плашкой под ней, каждое своей строкой. Просьба что-то
   сделать внутри зелёной строки читается как «всё хорошо» (`serverSaid.test.ts` следит, что мимо этого показа их не выводят). */

/** Слова сервера из ответа: `warnings` или одиночное `warning`; прежний сервер молчит — пусто. */
export function serverWords(answer: unknown): string[] {
  const { warnings, warning } = (answer ?? {}) as { warnings?: string[] | null; warning?: string | null };
  return [...(warnings ?? []), ...(warning ? [warning] : [])];
}

/** Итог действия: что сделано и что сказал сервер. */
export interface Result { done: string; said: string[] }
export const NOTHING: Result = { done: "", said: [] };

export function ServerSaid({ done = "", said = [] }: Partial<Result>) {
  if (!done && !said.length) return null;
  return <div className="server-said">{done && <div className="success-banner" role="status">{done}</div>}
    {said.length > 0 && <div className="warning-inline" role="status">{said.map((text) => <div key={text}>{text}</div>)}</div>}</div>;
}
