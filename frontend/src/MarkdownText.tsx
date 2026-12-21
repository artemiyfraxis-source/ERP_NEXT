import type { ReactNode } from "react";

/* Документ из репозитория (СТО в docs/quality) на экране: заголовки, абзацы, списки, таблицы, **жирный**, `код`, черта.
   Разметка собирается из React-элементов — текст документа никогда не вставляется как HTML. */

function inline(text: string): ReactNode[] {
  const parts: ReactNode[] = [];
  const pattern = /\*\*(.+?)\*\*|`([^`]+)`/g;
  let last = 0;
  for (let match = pattern.exec(text); match; match = pattern.exec(text)) {
    if (match.index > last) parts.push(text.slice(last, match.index));
    parts.push(match[1] !== undefined ? <strong key={match.index}>{match[1]}</strong> : <code key={match.index}>{match[2]}</code>);
    last = match.index + match[0].length;
  }
  if (last < text.length) parts.push(text.slice(last));
  return parts;
}

const cells = (line: string) => line.trim().replace(/^\||\|$/g, "").split("|").map((cell) => cell.trim());

type Block = { kind: "h"; level: number; text: string } | { kind: "p"; text: string } | { kind: "hr" }
  | { kind: "list"; ordered: boolean; items: { depth: number; text: string }[] } | { kind: "table"; head: string[]; rows: string[][] };

export function parseMarkdown(text: string): Block[] {
  const blocks: Block[] = [];
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  for (let index = 0; index < lines.length;) {
    const line = lines[index];
    if (!line.trim()) { index += 1; continue; }
    const heading = /^(#{1,6})\s+(.*)$/.exec(line);
    if (heading) { blocks.push({ kind: "h", level: heading[1].length, text: heading[2] }); index += 1; continue; }
    if (/^\s*(-{3,}|\*{3,})\s*$/.test(line)) { blocks.push({ kind: "hr" }); index += 1; continue; }
    if (line.trim().startsWith("|") && /^\s*\|?\s*:?-{3,}/.test(lines[index + 1] ?? "")) {
      const head = cells(line);
      const rows: string[][] = [];
      index += 2;
      while (index < lines.length && lines[index].trim().startsWith("|")) { rows.push(cells(lines[index])); index += 1; }
      blocks.push({ kind: "table", head, rows });
      continue;
    }
    const item = /^(\s*)([-*]|\d+\.)\s+(.*)$/.exec(line);
    if (item) {
      const ordered = /\d/.test(item[2]);
      const items: { depth: number; text: string }[] = [];
      while (index < lines.length) {
        const current = /^(\s*)([-*]|\d+\.)\s+(.*)$/.exec(lines[index]);
        if (current) { items.push({ depth: Math.floor(current[1].length / 2), text: current[3] }); index += 1; continue; }
        // A wrapped line of the item above (indented continuation).
        if (lines[index].trim() && /^\s{2,}/.test(lines[index]) && items.length) {
          items[items.length - 1].text += ` ${lines[index].trim()}`; index += 1; continue;
        }
        break;
      }
      blocks.push({ kind: "list", ordered, items });
      continue;
    }
    let paragraph = line.trim();
    index += 1;
    while (index < lines.length && lines[index].trim() && !/^(#{1,6}\s|\s*([-*]|\d+\.)\s|\s*\|)/.test(lines[index])) {
      paragraph += ` ${lines[index].trim()}`; index += 1;
    }
    blocks.push({ kind: "p", text: paragraph });
  }
  return blocks;
}

/** Таблица, где первый столбец — короткий «Код» (дефекты СТО-001): только его держим в одну строку. */
export const codeFirst = (head: string[]) => /^код(\s|$)/i.test((head[0] ?? "").trim());

/** Якорь заголовка для оглавления: `anchor` документа и номер блока разметки (`parseMarkdown`). */
export const headingAnchor = (anchor: string, block: number) => `${anchor}-${block}`;

export function MarkdownText({ text, anchor }: { text: string; anchor?: string }) {
  return <>{parseMarkdown(text).map((block, key) => {
    if (block.kind === "h") {
      const Tag = (`h${Math.min(block.level, 4)}`) as "h1" | "h2" | "h3" | "h4";
      return <Tag key={key} id={anchor ? headingAnchor(anchor, key) : undefined}>{inline(block.text)}</Tag>;
    }
    if (block.kind === "hr") return <hr key={key} />;
    if (block.kind === "p") return <p key={key}>{inline(block.text)}</p>;
    if (block.kind === "table") return <div className="table-wrap" key={key}><table className={codeFirst(block.head) ? "vna-method-table vna-method-table-code" : "vna-method-table"}>
      <thead><tr>{block.head.map((cell, index) => <th scope="col" key={index}>{inline(cell)}</th>)}</tr></thead>
      <tbody>{block.rows.map((row, rowIndex) => <tr key={rowIndex}>{row.map((cell, index) => <td key={index}>{inline(cell)}</td>)}</tr>)}</tbody>
    </table></div>;
    const List = block.ordered ? "ol" : "ul";
    return <List key={key}>{block.items.map((item, index) => <li key={index} style={item.depth ? { marginLeft: item.depth * 24 } : undefined}>
      {inline(item.text)}</li>)}</List>;
  })}</>;
}
