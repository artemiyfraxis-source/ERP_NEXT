#!/usr/bin/env node
// PDF of the company standards (СТО ФРАК-001-2026, -002-2026, -003-2026) from their Markdown in docs/quality, laid out as
// a printed standard after ГОСТ Р 1.5-2012 (adapted to СТО per ГОСТ Р 1.4-2004):
//   – title sheet on its own page (organisation, «СТАНДАРТ ОРГАНИЗАЦИИ», designation, «УТВЕРЖДАЮ», title,
//     «Издание официальное», edition mark), no page number;
//   – «Предисловие» and «Содержание» (generated, with page numbers) on their own pages, numbered II, III, …;
//   – first page of the text with the ГОСТ Р 1.5 heading block and «Дата введения», Arabic numbering from 1;
//   – running header with the designation (odd pages right, even pages left) and the page number at the outer
//     bottom corner on every page but the title sheet;
//   – Times New Roman 12 pt justified, 1.25 cm paragraph indent, lists with «–» / «1)», tables with the caption above
//     and the header row repeated, formulas centred with the number at the right, each приложение from a new page,
//     «Лист регистрации изменений» last, from a new page. Black on white, no web styling.
// Printed by headless Chromium (Playwright) in two passes: the first finds the page of every section (from the PDF
// outline), the second prints the «Содержание» with those numbers and restarts the page counter after it.
//
//   node scripts/quality/sto_pdf.mjs            — all documents
//   node scripts/quality/sto_pdf.mjs 001        — one of them (001 | 002 | 003)
//
// Writes docs/quality/pdf/sto-frak-001-2026.pdf, sto-frak-002-2026.pdf and sto-frak-003-2026.pdf (ASCII names: they are Vite assets of the
// «ОТК → Методики» screen, «Скачать PDF»). Re-run after every change of the .md files and commit the PDFs with them.
// Markdown read: line 1 `# <designation>`, a line `Редакция N от DD.MM.YYYY.` (edition mark on the title page);
// everything before `## Предисловие` is title-page material and is not repeated. Body: ##/###/#### headings,
// paragraphs, nested `-`/`1.` lists, pipe tables (`:---:` centres a column), **bold**, *italic*, `code`, <sub>/<sup>/<br>.
// Same input gives the same bytes: the PDF dates are set to the edition date.
// Needs Playwright with Chromium: the repo's frontend/node_modules or a global install (`npm i -g playwright`,
// `npx playwright install chromium`).
import { execSync } from "node:child_process";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const require = createRequire(path.join(ROOT, "frontend", "package.json"));
function loadPlaywright() {
  try { return require("playwright"); } catch { /* fall through to the global install */ }
  const global = execSync("npm root -g").toString().trim();
  return require(path.join(global, "playwright"));
}

const ORGANISATION = "ОБЩЕСТВО С ОГРАНИЧЕННОЙ ОТВЕТСТВЕННОСТЬЮ «ЗЭП «ФРАКСИС»";
const APPROVER = "Директор ООО «ЗЭП «ФРАКСИС»";

/** Title-page wording per document (the .md title is one sentence; the title page splits it and uppercases a part). */
const DOCUMENTS = {
  "001": {
    source: "docs/quality/СТО-ФРАК-001-2026-типовые-дефекты.md",
    output: "docs/quality/pdf/sto-frak-001-2026.pdf",
    title: ["ЖГУТЫ И КАБЕЛЬНЫЕ СБОРКИ.", "Типовые дефекты и критерии приёмки"],
  },
  "002": {
    source: "docs/quality/СТО-ФРАК-002-2026-методика-КСВН.md",
    output: "docs/quality/pdf/sto-frak-002-2026.pdf",
    title: [
      "Государственная система обеспечения единства измерений.",
      "ПЕРЕХОДЫ КОАКСИАЛЬНЫЕ И КАБЕЛЬНЫЕ СБОРКИ.",
      "Методика измерений коэффициента стоячей волны по напряжению и вносимых потерь векторным анализатором цепей",
    ],
  },
  "003": {
    source: "docs/quality/СТО-ФРАК-003-2026-коаксиальные-сборки.md",
    output: "docs/quality/pdf/sto-frak-003-2026.pdf",
    title: ["КАБЕЛЬНЫЕ СБОРКИ КОАКСИАЛЬНЫЕ.", "Типовые дефекты и критерии приёмки"],
  },
};

// ---------------------------------------------------------------- Markdown → blocks

const LIST_ITEM = /^(\s*)([-*]|\d+[.)])\s+(.*)$/;
const TABLE_RULE = /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/;
const cells = (line) => line.trim().replace(/^\||\|$/g, "").split("|").map((cell) => cell.trim());

function parse(text) {
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  const blocks = [];
  for (let index = 0; index < lines.length;) {
    const line = lines[index];
    if (!line.trim()) { index += 1; continue; }
    const heading = /^(#{1,6})\s+(.*)$/.exec(line);
    if (heading) { blocks.push({ kind: "h", level: heading[1].length, text: heading[2].trim() }); index += 1; continue; }
    if (/^\s*(-{3,}|\*{3,}|_{3,})\s*$/.test(line)) { blocks.push({ kind: "hr" }); index += 1; continue; }
    if (line.trim().startsWith("|") && TABLE_RULE.test(lines[index + 1] ?? "")) {
      const head = cells(line);
      const align = cells(lines[index + 1]).map((rule) => (rule.startsWith(":") && rule.endsWith(":") ? "center"
        : rule.endsWith(":") ? "right" : ""));
      const rows = [];
      index += 2;
      while (index < lines.length && lines[index].trim().startsWith("|")) { rows.push(cells(lines[index])); index += 1; }
      blocks.push({ kind: "table", head, align, rows });
      continue;
    }
    if (LIST_ITEM.test(line)) {
      const items = [];
      while (index < lines.length) {
        const item = LIST_ITEM.exec(lines[index]);
        if (item) {
          items.push({ indent: item[1].length, ordered: /\d/.test(item[2]), number: parseInt(item[2], 10), text: item[3] });
          index += 1;
          continue;
        }
        // A wrapped line of the item above (indented continuation).
        if (lines[index].trim() && /^\s{2,}/.test(lines[index]) && items.length) {
          items[items.length - 1].text += ` ${lines[index].trim()}`; index += 1; continue;
        }
        break;
      }
      blocks.push({ kind: "list", tree: nest(items) });
      continue;
    }
    let paragraph = line.trim();
    index += 1;
    while (index < lines.length && lines[index].trim() && !/^(#{1,6}\s|\s*\|)/.test(lines[index])
      && !LIST_ITEM.test(lines[index]) && !/^\s*(-{3,}|\*{3,})\s*$/.test(lines[index])) {
      paragraph += ` ${lines[index].trim()}`; index += 1;
    }
    blocks.push({ kind: "p", text: paragraph });
  }
  return blocks;
}

/** Flat list items with their indents → nested lists (a deeper indent opens a sub-list of the item above). */
function nest(items) {
  const root = { ordered: items[0].ordered, start: items[0].number, items: [] };
  const stack = [{ indent: items[0].indent, list: root }];
  for (const item of items) {
    while (stack.length > 1 && item.indent < stack[stack.length - 1].indent) stack.pop();
    let top = stack[stack.length - 1];
    if (item.indent > top.indent && top.list.items.length) {
      const parent = top.list.items[top.list.items.length - 1];
      parent.children ??= { ordered: item.ordered, start: item.number, items: [] };
      top = { indent: item.indent, list: parent.children };
      stack.push(top);
    }
    top.list.items.push({ text: item.text, children: null });
  }
  return root;
}

// ---------------------------------------------------------------- blocks → HTML

const escape = (text) => text.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");

/** Inline Markdown and the document typography (magnification 4× → 4ˣ, S11 → S₁₁, fmax → f_max), as in the owner's PDF. */
function inline(text) {
  let html = escape(text)
    .replace(/&lt;(\/?)(sub|sup)&gt;/g, "<$1$2>")
    .replace(/&lt;br\s*\/?&gt;/g, "<br>");
  const codes = [];
  html = html.replace(/`([^`]+)`/g, (_m, code) => { codes.push(code); return `\u0000${codes.length - 1}\u0000`; });
  html = html
    .replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")
    .replace(/(^|[\s(«])\*(?![\s*])([^*]+?)\*(?=[\s).,;:»]|$)/g, "$1<i>$2</i>")
    .replace(/(\d)×(?!\s*\d)/g, "$1<sup>×</sup>")
    .replace(/(^|[^\wА-Яа-яЁё])S(11|12|21|22)(?![\wА-Яа-яЁё])/g, "$1S<sub>$2</sub>")
    .replace(/(Δ?f)max(?![\wА-Яа-яЁё])/g, "$1<sub>max</sub>");
  return html.replace(/\u0000(\d+)\u0000/g, (_m, n) => `<span class="code">${codes[Number(n)]}</span>`);
}

/** Перечисления as in ГОСТ Р 1.5: a dash for plain items, «1)» for numbered ones, from the paragraph indent. */
function renderList(list, depth = 1) {
  const tag = list.ordered ? "ol" : "ul";
  const start = list.ordered ? ` style="counter-reset: item ${(list.start || 1) - 1}"` : "";
  return `<${tag} class="d${Math.min(depth, 3)}"${start}>${list.items.map((item) =>
    `<li>${inline(item.text)}${item.children ? renderList(item.children, depth + 1) : ""}</li>`).join("")}</${tag}>`;
}

/** The defect tables of СТО-001 (Код … Основание): the owner's column widths. */
const DEFECT_COLUMNS = ["7%", "15.4%", "28.9%", "13.7%", "11.7%", "11.4%", "11.9%"];

function renderTable(block) {
  const defect = block.head.length === 7 && /^код$/i.test(block.head[0]);
  const columns = defect ? `<colgroup>${DEFECT_COLUMNS.map((width) => `<col style="width:${width}">`).join("")}</colgroup>` : "";
  // A column of values (most body cells start with a number or ±, ≤ …) is centred, as in the owner's tables.
  const align = block.head.map((_head, index) => {
    if (block.align[index]) return block.align[index];
    const filled = block.rows.map((row) => row[index] ?? "").filter((text) => text.trim());
    const values = filled.filter((text) => /^[±≤≥<>~≈+−-]?\s*\d/.test(text.replace(/\*\*/g, "")));
    return index > 0 && filled.length && values.length * 2 >= filled.length ? "center" : "";
  });
  const cell = (tag, text, index) => {
    const style = align[index] ? ` style="text-align:${align[index]}"` : "";
    return `<${tag}${tag === "td" ? style : ""}>${inline(text)}</${tag}>`;
  };
  return `<table${defect ? ' class="defects"' : ""}>${columns}<thead><tr>${block.head.map((text, index) => cell("th", text, index)).join("")}</tr></thead>`
    + `<tbody>${block.rows.map((row) => `<tr>${row.map((text, index) => cell("td", text, index)).join("")}</tr>`).join("")}</tbody></table>`;
}

const APPENDIX = /^Приложение\s+(\S+)\s*(\(([^)]*)\))?\.?\s*(.*)$/;

/** Every level-2 heading is an <h2> (the PDF outline of the first pass gives their pages); nothing else is. */
function renderHeading(block, inAppendix) {
  const appendix = APPENDIX.exec(block.text);
  if (block.level === 2 && appendix) {
    return `<h2 class="appendix"><span class="appendix-name">Приложение ${escape(appendix[1])}</span>`
      + (appendix[3] ? `<span class="appendix-kind">(${escape(appendix[3])})</span>` : "")
      + (appendix[4] ? `<span class="appendix-title">${inline(appendix[4])}</span>` : "") + "</h2>";
  }
  if (block.level <= 2) {
    const kind = /^Лист регистрации изменений/.test(block.text) ? ' class="centre new-page"'
      : /^(Содержание изменений|Предисловие)/.test(block.text) ? ' class="centre"' : "";
    return `<h2${kind}>${inline(block.text)}</h2>`;
  }
  const level = Math.min(block.level, 4);
  return `<h${level}${inAppendix ? ' class="appx"' : ""}>${inline(block.text)}</h${level}>`;
}

/** «Предисловие» as in ГОСТ Р 1.5: the item number and its lead words («РАЗРАБОТАН», «ВЗАМЕН» …) in bold. */
const preface = (html) => html.replace(
  /^(\d+)\s+(УТВЕРЖДЁН И ВВЕДЁН В ДЕЙСТВИЕ|ВВЕДЁН В ДЕЙСТВИЕ|ВВЕДЁН ВПЕРВЫЕ\.?|РАЗРАБОТАН|ВНЕСЁН|ВЗАМЕН)?/,
  (_m, number, lead) => (lead ? `<b>${number} ${lead}</b>` : `<b>${number}</b> `));

const FORMULA = /^(.*=.*?)\s+\(((?:[А-ЯA-Z]\.)?\d+)\)$/;
const WHERE = /^где\s/;
const WHERE_MORE = /^\S{1,24}(?:,\s*\S{1,24})*\s+—\s/;

function renderBody(blocks) {
  let section = "";
  const where = blocks.map(() => false);
  blocks.forEach((block, index) => {
    if (block.kind !== "p") return;
    if (WHERE.test(block.text) || (index > 0 && where[index - 1] && WHERE_MORE.test(block.text))) where[index] = true;
  });
  return blocks.map((block, index) => {
    if (block.kind === "h") { if (block.level <= 2) section = block.text; return renderHeading(block, /^Приложение/.test(section)); }
    if (block.kind === "hr") return "";
    if (block.kind === "table") return renderTable(block);
    if (block.kind === "list") return renderList(block.tree);
    const text = block.text;
    if (/^\*\*Нормативные требования:?\*\*/.test(text)) return `<p class="norms">${inline(text)}</p>`;
    if (/^(\*\*)?Таблица\s+[\dА-ЯA-Z][\w.]*\s+[—–-]/.test(text)) return `<p class="caption">${inline(text.replace(/\*\*/g, ""))}</p>`;
    if (/^(\*\*)?Примечани[ея]/.test(text)) return `<p class="note">${inline(text)}</p>`;
    if (/^Предисловие/.test(section)) return `<p>${preface(inline(text))}</p>`;
    const formula = text.length < 200 ? FORMULA.exec(text) : null;
    if (formula) return `<p class="formula"><span>${inline(formula[1])}</span><span class="number">(${escape(formula[2])})</span></p>`;
    if (where[index]) return `<p class="where${where[index + 1] ? "" : " last"}">${inline(text)}</p>`;
    return `<p>${inline(text)}</p>`;
  }).join("\n");
}

// ---------------------------------------------------------------- page

const FONT = `"Times New Roman", Tinos, "Liberation Serif", serif`;
/** Page margins (ГОСТ 2.105 / ГОСТ Р 1.5 practice): left 25, right 10, top and bottom 20 mm. */
const MARGIN = "20mm 10mm 20mm 25mm";
const BOX = `font-family: ${FONT}; font-size: 11pt; color: #000;`;

const CSS = `
  @page { size: A4; margin: ${MARGIN}; }
  * { box-sizing: border-box; }
  html { background: #fff; }
  body { margin: 0; font-family: ${FONT}; font-size: 12pt; line-height: 1.3; color: #000; }
  .title-page { page: title; height: 256mm; display: flex; flex-direction: column; }
  .prelim { page: prelim; break-before: page; }
  .toc { page: toc; break-before: page; }
  .main { page: main; break-before: page; }
  .title-page .org { text-align: center; font-weight: bold; font-size: 12pt; letter-spacing: 0.3pt; }
  .title-page .kind-row { display: flex; justify-content: space-between; align-items: baseline; margin-top: 14mm;
    padding-bottom: 2mm; border-bottom: 2.25pt double #000; }
  .title-page .kind { font-weight: bold; font-size: 14pt; letter-spacing: 1.5pt; }
  .title-page .designation { font-weight: bold; font-size: 16pt; }
  .title-page .approve { width: max-content; margin: 12mm 0 0 auto; line-height: 1.5; }
  .title-page .approve .head { font-weight: bold; }
  .title-page .approve .blank { margin-top: 10pt; }
  .title-page .title { margin: auto 0; text-align: center; font-weight: bold; font-size: 16pt; line-height: 1.35; }
  .title-page .bottom { display: flex; justify-content: space-between; padding-top: 2mm; border-top: 0.75pt solid #000; }
  .first-head { text-align: center; margin-bottom: 10pt; }
  .first-head .org { font-size: 12pt; }
  .first-head .kind { font-weight: bold; font-size: 14pt; letter-spacing: 1.5pt; margin-top: 2pt; padding-bottom: 2mm;
    border-bottom: 2.25pt double #000; }
  .first-head .title { font-weight: bold; font-size: 14pt; line-height: 1.35; padding: 4mm 0; border-bottom: 0.75pt solid #000; }
  .first-head .date { text-align: right; margin-top: 4mm; font-weight: bold; }
  h2, h3, h4 { font-size: 12pt; font-weight: bold; line-height: 1.3; margin: 12pt 0 6pt; text-indent: 12.5mm;
    break-after: avoid; }
  h3, h4 { margin: 8pt 0 4pt; }
  h2.centre { text-indent: 0; text-align: center; }
  h2.new-page, h2.appendix { break-before: page; }
  h2.appendix { text-indent: 0; text-align: center; margin: 0 0 12pt; font-weight: normal; }
  h2.appendix span { display: block; }
  .appendix-name { font-weight: bold; }
  .appendix-title { font-weight: bold; margin-top: 4pt; }
  p { margin: 0 0 3pt; text-align: justify; text-indent: 12.5mm; orphans: 2; widows: 2; }
  p.norms, p.note { font-size: 11pt; }
  p.formula { position: relative; text-indent: 0; text-align: center; margin: 6pt 0; padding: 0 14mm; }
  p.formula .number { position: absolute; right: 0; }
  p.where { text-indent: 0; margin-bottom: 0; text-align: left; }
  p.where.last { margin-bottom: 6pt; }
  p.caption { text-indent: 0; text-align: left; margin: 8pt 0 2pt; break-after: avoid; }
  ul, ol { list-style: none; margin: 0 0 3pt; padding: 0; }
  li { text-align: justify; margin: 0 0 1pt; }
  ul.d1 > li, ol.d1 > li { text-indent: 12.5mm; }
  ul.d2 > li, ol.d2 > li { text-indent: 25mm; }
  ul.d3 > li, ol.d3 > li { text-indent: 37.5mm; }
  ul > li::before { content: "– "; }
  ol > li { counter-increment: item; }
  ol > li::before { content: counter(item) ") "; }
  li > ul, li > ol { margin: 1pt 0 0; }
  sup, sub { font-size: 72%; line-height: 0; }
  .code { font-family: inherit; }
  table { width: 100%; border-collapse: collapse; margin: 0 0 8pt; font-size: 10pt; line-height: 1.2; }
  thead { display: table-header-group; }
  tr { break-inside: avoid; }
  th, td { border: 0.5pt solid #000; padding: 2pt 4pt; text-align: left; vertical-align: top; text-indent: 0; }
  th { font-weight: normal; text-align: center; vertical-align: middle; }
  .toc-row { display: flex; align-items: flex-end; margin: 0 0 3pt; }
  .toc-text { flex: 0 1 auto; }
  .toc-dots { flex: 1 0 12mm; margin: 0 2pt 3pt; border-bottom: 1pt dotted #000; }
  .toc-page { flex: 0 0 9mm; text-align: right; }
`;

const ROMAN = [["M", 1000], ["CM", 900], ["D", 500], ["CD", 400], ["C", 100], ["XC", 90], ["L", 50], ["XL", 40],
  ["X", 10], ["IX", 9], ["V", 5], ["IV", 4], ["I", 1]];
function roman(number) {
  let rest = number; let text = "";
  for (const [digit, value] of ROMAN) while (rest >= value) { text += digit; rest -= value; }
  return text;
}

/**
 * Page furniture as CSS page-margin boxes: no header/footer on the title sheet; II, III … on the preliminary pages;
 * the «Содержание» page (sheet `tocPage` of the file) carries its Roman number as text and moves the page counter
 * back to 0, so the text starts at 1. Chromium decides left/right by the sheet index (sheet 1 is a right page):
 * for the text the sides follow the printed number — odd numbers outer right, even numbers outer left.
 */
function pageCss(designation, tocPage) {
  const header = (side) => `@top-${side} { content: "${designation}"; ${BOX} vertical-align: bottom; padding-bottom: 4mm; }`;
  const number = (side, content) => `@bottom-${side} { content: ${content}; ${BOX} vertical-align: top; padding-top: 4mm; }`;
  const tocSide = tocPage % 2 ? "right" : "left";
  const oddSide = tocPage % 2 ? "left" : "right";
  const evenSide = oddSide === "right" ? "left" : "right";
  return `
  @page prelim:right { ${header("right")} ${number("right", "counter(page, upper-roman)")} }
  @page prelim:left { ${header("left")} ${number("left", "counter(page, upper-roman)")} }
  @page toc { counter-increment: page ${-(tocPage - 1)}; ${header(tocSide)} ${number(tocSide, `"${roman(tocPage)}"`)} }
  @page main:${oddSide} { ${header("right")} ${number("right", "counter(page)")} }
  @page main:${evenSide} { ${header("left")} ${number("left", "counter(page)")} }`;
}

function titlePage(designation, title, edition) {
  return `<section class="title-page">
  <div class="org">${escape(ORGANISATION)}</div>
  <div class="kind-row"><span class="kind">СТАНДАРТ ОРГАНИЗАЦИИ</span><span class="designation">${escape(designation)}</span></div>
  <div class="approve">
    <div class="head">УТВЕРЖДАЮ</div>
    <div>${escape(APPROVER)}</div>
    <div class="blank">_________________ / _______________ /</div>
    <div>«____» _______________ 2026 г.</div>
    <div>Приказ № _________ от «____» _________ 2026 г.</div>
  </div>
  <div class="title">${title.map((line) => `<div>${escape(line)}</div>`).join("")}</div>
  <div class="bottom"><span>Издание официальное</span><span>${escape(edition)}</span></div>
</section>`;
}

/** The ГОСТ Р 1.5 heading of the first page of the text. */
const firstHead = (title) => `<div class="first-head">
  <div class="org">${escape(ORGANISATION)}</div>
  <div class="kind">СТАНДАРТ ОРГАНИЗАЦИИ</div>
  <div class="title">${title.map((line) => `<div>${escape(line)}</div>`).join("")}</div>
  <div class="date">Дата введения — «____» _______________ 2026 г.</div>
</div>`;

/** «Содержание»: every level-2 heading of the text (sections, приложения, лист регистрации) with its page. */
function contents(entries, pages) {
  return `<section class="toc"><h2 class="centre">Содержание</h2>
${entries.map((entry, index) => {
    const appendix = APPENDIX.exec(entry);
    const text = appendix ? `Приложение ${appendix[1]}${appendix[3] ? ` (${appendix[3]})` : ""}${appendix[4] ? ` ${appendix[4]}` : ""}` : entry;
    return `<div class="toc-row"><span class="toc-text">${inline(text)}</span><span class="toc-dots"></span>`
      + `<span class="toc-page">${pages ? pages[index] : "00"}</span></div>`;
  }).join("\n")}</section>`;
}

/**
 * The .md → { designation, edition text, PDF date, entries of «Содержание», html(paging) }. `paging` — from the
 * first pass: { tocPage, pages } (sheet of «Содержание» in the file and the printed page of every entry); without it
 * the page numbers are placeholders of the same width class.
 */
export function buildDocument(markdown, config) {
  const blocks = parse(markdown);
  const designation = blocks.find((block) => block.kind === "h" && block.level === 1)?.text ?? "";
  const editionMatch = /Редакция\s+(\d+)\D*?(\d{2})\.(\d{2})\.(\d{4})/.exec(markdown);
  const edition = editionMatch ? `Редакция ${editionMatch[1]} от ${editionMatch[2]}.${editionMatch[3]}.${editionMatch[4]}` : "";
  const date = editionMatch ? `${editionMatch[4]}${editionMatch[3]}${editionMatch[2]}` : "20260101";
  let start = blocks.findIndex((block) => block.kind === "h" && block.level === 2 && /^Предисловие/.test(block.text));
  if (start < 0) start = blocks.findIndex((block) => block.kind === "h" && block.level === 2);
  // «История изменений …» (подробности прежних редакций) — только на экране ERP, в выпускаемый PDF не входит.
  let skip = false;
  const issued = blocks.slice(Math.max(start, 0)).filter((block) => {
    if (block.kind === "h" && block.level === 2) skip = /^История изменений/.test(block.text);
    return !skip;
  });
  // «Предисловие» (if any) is the preliminary part; the text starts at the next level-2 heading.
  const hasPreface = issued[0]?.kind === "h" && /^Предисловие/.test(issued[0].text);
  let split = hasPreface ? issued.findIndex((block, index) => index > 0 && block.kind === "h" && block.level <= 2) : 0;
  if (split < 0) split = issued.length;
  const prelim = issued.slice(0, split);
  const text = issued.slice(split);
  const entries = text.filter((block) => block.kind === "h" && block.level <= 2).map((block) => block.text);
  const docTitle = `${designation} — ${config.title.join(" ").replace(/\s+/g, " ")}`;
  const html = (paging) => `<!doctype html><html lang="ru"><head><meta charset="utf-8"><title>${escape(docTitle)}</title>
<style>${CSS}${pageCss(designation, paging?.tocPage ?? 3)}</style></head><body>${titlePage(designation, config.title, edition)}
${prelim.length ? `<section class="prelim">${renderBody(prelim)}</section>` : ""}
${contents(entries, paging?.pages)}
<section class="main">${firstHead(config.title)}
${renderBody(text)}</section></body></html>`;
  return { designation, edition, date, entries, html };
}

// ---------------------------------------------------------------- PDF outline → pages

/** Sheet (1-based) of every top-level outline item, in order; Chromium makes the outline from the <h2> headings. */
export function outlinePages(pdf) {
  const text = pdf.toString("latin1");
  const objects = new Map();
  for (const match of text.matchAll(/(\d+) 0 obj\s*(<<[\s\S]*?>>)\s*(?:stream|endobj)/g)) objects.set(match[1], match[2]);
  const ref = (dict, key) => new RegExp(`/${key}\\s+(\\d+) 0 R`).exec(dict ?? "")?.[1];
  const catalog = [...objects.values()].find((dict) => /\/Type\s*\/Catalog/.test(dict));
  const sheets = [];
  const walk = (id) => {
    const dict = objects.get(id) ?? "";
    if (/\/Type\s*\/Pages/.test(dict)) {
      for (const kid of (/\/Kids\s*\[([^\]]*)\]/.exec(dict)?.[1] ?? "").matchAll(/(\d+) 0 R/g)) walk(kid[1]);
    } else sheets.push(id);
  };
  walk(ref(catalog, "Pages"));
  const sheetOf = new Map(sheets.map((id, index) => [id, index + 1]));
  const pages = [];
  for (let item = ref(objects.get(ref(catalog, "Outlines")), "First"); item; item = ref(objects.get(item), "Next")) {
    const target = /\/Dest\s*\[\s*(\d+) 0 R/.exec(objects.get(item) ?? "")?.[1];
    pages.push(sheetOf.get(target) ?? 0);
  }
  return pages;
}

const pageCount = (pdf) => (pdf.toString("latin1").match(/\/Type\s*\/Page\b(?!s)/g) ?? []).length;

/** Chromium writes the print time into /CreationDate and /ModDate; the edition date keeps the bytes reproducible. */
function pinDates(pdf, date) {
  const text = pdf.toString("latin1").replace(/\/(CreationDate|ModDate) \(D:\d{14}([^)]*)\)/g,
    (_m, key, zone) => `/${key} (D:${date}000000${zone})`);
  return Buffer.from(text, "latin1");
}

/**
 * Two passes: sheets of the headings, then the PDF with «Содержание» filled in; checks the layout did not move.
 * The measuring prints are tagged (Chromium builds the outline only from the structure tree); the issued one is not —
 * the tags would triple the file.
 */
async function printDocument(page, document) {
  const print = async (paging, measure = true) => {
    await page.setContent(document.html(paging), { waitUntil: "load" });
    return page.pdf({ preferCSSPageSize: true, printBackground: true, ...(measure ? { outline: true, tagged: true } : {}) });
  };
  const sheetsOf = (pdf) => {
    const outline = outlinePages(pdf);
    const hasPreface = outline.length === document.entries.length + 2;
    if (outline.length !== document.entries.length + (hasPreface ? 2 : 1)) {
      throw new Error(`${document.designation}: в оглавлении PDF ${outline.length} заголовков, ожидалось ${document.entries.length + 2}`);
    }
    const tocPage = outline[hasPreface ? 1 : 0];
    return { tocPage, text: outline.slice(hasPreface ? 2 : 1) };
  };
  const first = sheetsOf(await print(null));
  if (first.text[0] !== first.tocPage + 1) throw new Error(`${document.designation}: «Содержание» не помещается на одну страницу`);
  const paging = { tocPage: first.tocPage, pages: first.text.map((sheet) => sheet - first.tocPage) };
  const measured = await print(paging);
  const second = sheetsOf(measured);
  if (second.tocPage !== first.tocPage || second.text.join() !== first.text.join()) {
    throw new Error(`${document.designation}: страницы разделов сдвинулись между проходами`);
  }
  const pdf = await print(paging, false);
  if (pageCount(pdf) !== pageCount(measured)) throw new Error(`${document.designation}: число страниц изменилось при печати`);
  return pdf;
}

async function main() {
  const wanted = process.argv.slice(2);
  const ids = wanted.length ? wanted : Object.keys(DOCUMENTS);
  for (const id of ids) if (!DOCUMENTS[id]) throw new Error(`Неизвестный документ «${id}»: ${Object.keys(DOCUMENTS).join(", ")}`);
  const { chromium } = loadPlaywright();
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage();
    for (const id of ids) {
      const config = DOCUMENTS[id];
      const document = buildDocument(readFileSync(path.join(ROOT, config.source), "utf8"), config);
      const pdf = await printDocument(page, document);
      const output = path.join(ROOT, config.output);
      mkdirSync(path.dirname(output), { recursive: true });
      const bytes = pinDates(pdf, document.date);
      writeFileSync(output, bytes);
      console.log(`${config.output}: ${document.designation}, ${document.edition || "редакция не найдена"}, ${(bytes.length / 1024).toFixed(0)} КБ`);
    }
  } finally {
    await browser.close();
  }
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().catch((error) => { console.error(error); process.exit(1); });
}
