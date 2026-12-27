/** Несколько замечаний в одной плашке: каждая строка текста — своим пунктом, порядок как пришёл; одно — просто текстом.
 *  `lead` — первая строка стоит над списком (итог, к которому замечания относятся). */
export function NoticeLines({ text, lead = false }: { text: string; lead?: boolean }) {
  const lines = text.split("\n").filter(Boolean);
  const head = lead ? lines.shift() : undefined;
  if (!lead && lines.length < 2) return <>{text}</>;
  return <>{head}{lines.length > 0 && <ul>{lines.map((line, index) => <li key={index}>{line}</li>)}</ul>}</>;
}
