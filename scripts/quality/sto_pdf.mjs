#!/usr/bin/env node
// PDF of the company standards (СТО ФРАК-001-2026, -002-2026, -003-2026) from their Markdown in docs/quality, in the
// owner's layout: title page (organisation, «СТАНДАРТ ОРГАНИЗАЦИИ», designation, title, «Издание официальное», edition,
// «УТВЕРЖДАЮ» with blanks), «Предисловие» on page 1, Times 11 pt justified text, ruled section headings, tables with
// a repeated grey header, footer «СТО ФРАК-00X-2026 … Page n of N». Printed by headless Chromium (Playwright).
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

function renderList(list) {
  const tag = list.ordered ? "ol" : "ul";
  const start = list.ordered && list.start && list.start !== 1 ? ` start="${list.start}"` : "";
  return `<${tag}${start}>${list.items.map((item) =>
    `<li>${inline(item.text)}${item.children ? renderList(item.children) : ""}</li>`).join("")}</${tag}>`;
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

function renderHeading(block, inAppendix) {
  const appendix = /^Приложение\s+(\S+)\s*(\(([^)]*)\))?\.?\s*(.*)$/.exec(block.text);
  if (block.level === 2 && appendix) {
    return `<section class="appendix-head"><div class="appendix-name">Приложение ${escape(appendix[1])}</div>`
      + (appendix[3] ? `<div class="appendix-kind">(${escape(appendix[3])})</div>` : "")
      + (appendix[4] ? `<div class="appendix-title">${inline(appendix[4])}</div>` : "") + "</section>";
  }
  const level = Math.min(Math.max(block.level, 2), 4);
  const kind = block.level === 2 && /^Лист регистрации изменений/.test(block.text) ? ' class="new-page"'
    : inAppendix && level > 2 ? ' class="appx"' : "";
  return `<h${level}${kind}>${inline(block.text)}</h${level}>`;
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
    if (block.kind === "hr") return "<hr>";
    if (block.kind === "table") return renderTable(block);
    if (block.kind === "list") return renderList(block.tree);
    const text = block.text;
    if (/^\*\*Нормативные требования:?\*\*/.test(text)) return `<p class="norms">${inline(text)}</p>`;
    if (/^(\*\*)?Таблица\s+[\dА-ЯA-Z][\w.]*\s+[—–-]/.test(text)) return `<p class="caption">${inline(text)}</p>`;
    if (/^Предисловие/.test(section)) return `<p class="flush">${preface(inline(text))}</p>`;
    const formula = text.length < 200 ? FORMULA.exec(text) : null;
    if (formula) return `<p class="formula"><span>${inline(formula[1])}</span><span>(${escape(formula[2])})</span></p>`;
    if (where[index]) return `<p class="where${where[index + 1] ? "" : " last"}">${inline(text)}</p>`;
    return `<p>${inline(text)}</p>`;
  }).join("\n");
}

// ---------------------------------------------------------------- page

const CSS = `
  @page { size: A4; margin: 18mm 18mm 25mm 18mm; }
  * { box-sizing: border-box; }
  html { -webkit-print-color-adjust: exact; print-color-adjust: exact; background: #fff; }
  body { margin: 0; font-family: "Times New Roman", Tinos, "Liberation Serif", serif; font-size: 11pt; line-height: 1.5;
    color: #111827; }
  .title-page { margin-bottom: 8pt; }
  .org { padding: 1pt 0 0 10mm; font-weight: bold; font-size: 11pt; letter-spacing: 0.5pt; line-height: 1.4; }
  .kind { padding-left: 10mm; margin-top: 6.8pt; font-weight: bold; font-size: 12pt; letter-spacing: 1.05pt; line-height: 1.4; }
  .designation { margin-top: 9.8pt; text-align: right; font-weight: bold; font-size: 14pt; line-height: 1.4; }
  .title { margin-top: 10.7pt; text-align: center; font-weight: bold; font-size: 13pt; line-height: 1.33; padding: 0 2mm; }
  .edition-row { display: flex; justify-content: space-between; margin-top: 2.5pt; padding: 0 0 0 10mm;
    font-size: 10.5pt; color: #374151; line-height: 1.5; }
  .heavy-rule { margin-top: 10.9pt; border-top: 1.4pt solid #111827; }
  .approve { margin: 13.3pt 0 0 52%; font-size: 10pt; line-height: 1.5; }
  .approve .head { font-weight: bold; margin-bottom: -0.5pt; }
  .approve .blank { margin-top: 15pt; }
  h2 { font-size: 12.5pt; font-weight: bold; line-height: 1.35; margin: 17pt 0 6pt; padding-bottom: 2pt;
    border-bottom: 0.75pt solid #374151; break-after: avoid; }
  .title-page + h2 { margin-top: 20pt; }
  h3 { font-size: 11.5pt; font-weight: bold; line-height: 1.35; margin: 16pt 0 8pt; break-after: avoid; }
  h4 { font-size: 11pt; font-weight: bold; line-height: 1.35; margin: 12pt 0 6pt; break-after: avoid; }
  h2.new-page { break-before: page; }
  p { margin: 0 0 14.5pt; text-align: justify; text-indent: 10mm; orphans: 2; widows: 2; }
  p.flush { text-indent: 0; }
  p.norms { text-indent: 0; font-size: 9.5pt; line-height: 1.45; color: #374151; margin-bottom: 10pt; }
  p.formula { display: flex; justify-content: space-between; text-indent: 0; padding-left: 12mm; text-align: left;
    margin: -3pt 0 21pt; }
  p.where { text-indent: 0; margin-bottom: 0; text-align: left; }
  p.where.last { margin-bottom: 14.5pt; }
  p.caption { text-indent: 0; text-align: left; font-size: 10pt; font-weight: bold; margin: 4pt 0 8pt; break-after: avoid; }
  ul, ol { margin: 0 0 14.5pt; padding-left: 14mm; text-align: justify; }
  li { margin: 0 0 3pt; }
  li > ul, li > ol { margin: 2.5pt 0 0; padding-left: 7mm; }
  sup, sub { font-size: 72%; line-height: 0; }
  .code { font-family: inherit; }
  hr { border: 0; border-top: 0.75pt solid #9ca3af; margin: 10pt 0; }
  table { width: 100%; border-collapse: collapse; margin: 4pt 0 16pt; font-size: 9.5pt; line-height: 12.75pt; }
  thead { display: table-header-group; }
  tr { break-inside: avoid; }
  th, td { border: 0.75pt solid #1f2937; padding: 4.5pt 5.25pt; text-align: left; vertical-align: top;
}
  th { background: #f3f4f6; font-weight: bold; text-align: center; vertical-align: middle; }
  .appendix-head { margin: 18pt 0 14pt 10mm; break-inside: avoid; break-after: avoid; }
  .appendix-name { font-size: 12pt; font-weight: bold; line-height: 1.5; }
  .appendix-kind { margin-top: 3.2pt; font-size: 10.5pt; font-style: italic; line-height: 1.5; }
  .appendix-title { margin-top: 2.5pt; font-size: 11.5pt; font-weight: bold; line-height: 1.35; }
  h3.appx, h4.appx { font-size: 11pt; padding-left: 10mm; }
`;

function titlePage(designation, title, edition) {
  return `<section class="title-page">
  <div class="org">${escape(ORGANISATION)}</div>
  <div class="kind">СТАНДАРТ ОРГАНИЗАЦИИ</div>
  <div class="designation">${escape(designation)}</div>
  <div class="title">${title.map((line) => `<div>${escape(line)}</div>`).join("")}</div>
  <div class="edition-row"><span>Издание официальное</span><span>${escape(edition)}</span></div>
  <div class="heavy-rule"></div>
  <div class="approve">
    <div class="head">УТВЕРЖДАЮ</div>
    <div>${escape(APPROVER)}</div>
    <div class="blank">_________________ / _______________ /</div>
    <div>«____» _______________ 2026 г.</div>
    <div>Приказ № _________ от «____» _________ 2026 г.</div>
  </div>
</section>`;
}

const footer = (designation) => `<div style="width:100%; margin:0 18mm; margin-bottom:7.9mm; padding-top:4.1mm; border-top:0.75pt solid #9ca3af;
  display:flex; justify-content:space-between; font-family:'Times New Roman',Tinos,'Liberation Serif',serif; font-size:8.5pt;
  color:#4b5563; -webkit-print-color-adjust:exact;"><span>${escape(designation)}</span>
  <span>Page <span class="pageNumber"></span> of <span class="totalPages"></span></span></div>`;

/** The .md → { designation, edition text, PDF date, body HTML }. */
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
  const body = renderBody(issued);
  const docTitle = `${designation} — ${config.title.join(" ").replace(/\s+/g, " ")}`;
  const html = `<!doctype html><html lang="ru"><head><meta charset="utf-8"><title>${escape(docTitle)}</title>
<style>${CSS}</style></head><body>${titlePage(designation, config.title, edition)}
${body}</body></html>`;
  return { designation, edition, date, html };
}

/** Chromium writes the print time into /CreationDate and /ModDate; the edition date keeps the bytes reproducible. */
function pinDates(pdf, date) {
  const text = pdf.toString("latin1").replace(/\/(CreationDate|ModDate) \(D:\d{14}([^)]*)\)/g,
    (_m, key, zone) => `/${key} (D:${date}000000${zone})`);
  return Buffer.from(text, "latin1");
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
      const { designation, edition, date, html } = buildDocument(readFileSync(path.join(ROOT, config.source), "utf8"), config);
      await page.setContent(html, { waitUntil: "load" });
      const pdf = await page.pdf({
        preferCSSPageSize: true, printBackground: true, displayHeaderFooter: true,
        headerTemplate: "<span></span>", footerTemplate: footer(designation),
        margin: { top: "18mm", right: "18mm", bottom: "25mm", left: "18mm" },
      });
      const output = path.join(ROOT, config.output);
      mkdirSync(path.dirname(output), { recursive: true });
      const bytes = pinDates(pdf, date);
      writeFileSync(output, bytes);
      console.log(`${config.output}: ${designation}, ${edition || "редакция не найдена"}, ${(bytes.length / 1024).toFixed(0)} КБ`);
    }
  } finally {
    await browser.close();
  }
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().catch((error) => { console.error(error); process.exit(1); });
}
