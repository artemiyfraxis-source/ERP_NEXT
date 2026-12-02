// Фирменный лист Fraxis (владелец 20.11.2026 — вид PL / DN; 01.12.2026 — «дизайн как на PL / DN» и для паспорта качества):
// A4 книжный, шапка с логотипом и реквизитами, вид документа и крупный номер справа, сетка «подпись — значение», плотные
// таблицы, подписи «кто — ФИО / подпись / дата». Общий для печати PL / DN (shippingPrint.ts) и паспорта качества
// (coaxPassportPrint.ts); серверный PDF паспорта рисует тот же вид (backend/app/shared/fraxis_document.py).
import logo from "./assets/fraxis-logo.png?inline";

export function escapeHtml(value: string | undefined): string {
  return (value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

// Реквизиты отправителя — как в образце; в ERP их больше нигде нет.
export const REQUISITES = `ИНН 5040191181 / КПП 504001001 · ОГРН 1245000065100<br>140188, М.О., г. Жуковский, ул. Молодежная, д. 29<br>` +
  `+7 (495) 085-14-79 доб. 1 · +7 (910) 084-54-25<br>order@fraxis.ru · fraxis.ru`;

// Один вид для PL и DN: рубленый шрифт Windows, 9 pt, табличные цифры, тонкие серые линии, подписи клеток мелким серым.
export const FORM_CSS = `
  @page { size: A4 portrait; margin: 11mm 11mm 13mm; }
  @page { @bottom-right { content: "Стр. " counter(page) " из " counter(pages); font: 7.5pt "Segoe UI", Arial, sans-serif; color: #555; } }
  * { box-sizing: border-box; }
  body { margin: 0; color: #111; font: 9pt/1.3 "Segoe UI", Arial, "Liberation Sans", sans-serif; font-variant-numeric: tabular-nums;
    -webkit-print-color-adjust: exact; print-color-adjust: exact; }
  .form { page-break-after: always; break-after: page; }
  .form:last-child { page-break-after: auto; break-after: auto; }
  .top { display: grid; grid-template-columns: 1fr auto; gap: 6mm; align-items: start; padding-bottom: 3mm; border-bottom: 1.5pt solid #111; }
  .brand img { width: 46mm; display: block; }
  .requisites { margin-top: 2mm; font-size: 7.5pt; line-height: 1.35; color: #444; }
  .doc { text-align: right; }
  .doc .kind { font-size: 10.5pt; font-weight: 700; letter-spacing: .04em; }
  .doc .kind small { display: block; font-size: 7.5pt; font-weight: 400; letter-spacing: .08em; color: #555; text-transform: uppercase; }
  .doc .number { font-size: 19pt; font-weight: 700; line-height: 1.1; margin-top: 1.5mm; white-space: nowrap; }
  .doc .meta { margin-top: 1mm; font-size: 9pt; }
  .doc .meta b { font-weight: 700; }
  .doc .place-badge { display: inline-block; margin-top: 2mm; padding: 1mm 3mm; border: 1.5pt solid #111; font-size: 13pt; font-weight: 700; }
  .keep { break-inside: avoid; page-break-inside: avoid; }
  h2 { break-after: avoid; page-break-after: avoid; margin: 4.5mm 0 1.5mm; font-size: 8pt; font-weight: 700; letter-spacing: .06em; text-transform: uppercase; color: #333; }
  table { width: 100%; border-collapse: collapse; table-layout: fixed; }
  th, td { border: .6pt solid #9a9a9a; padding: 1.2mm 1.6mm; vertical-align: top; text-align: left; overflow-wrap: anywhere; }
  .fields th, .fields td { vertical-align: middle; }
  .fields th { background: #f1f1f1; font-weight: 400; color: #444; font-size: 8pt; }
  .fields td { font-weight: 600; }
  .fields td:empty::after, .boxrow td:empty::after { content: "\\00a0"; }
  .boxrow th { background: #f1f1f1; font-weight: 400; color: #444; font-size: 8pt; text-align: center; }
  .boxrow td { text-align: center; font-size: 12pt; font-weight: 700; height: 9mm; vertical-align: middle; }
  .items thead { display: table-header-group; }
  .items th, .summary th { background: #e6e6e6; font-size: 8pt; font-weight: 700; vertical-align: bottom; }
  .items tr { break-inside: avoid; page-break-inside: avoid; }
  .items tbody tr:nth-child(even) td { background: #fafafa; }
  .num, .items .num { text-align: right; white-space: nowrap; }
  .center { text-align: center; }
  .kb { font-weight: 700; white-space: nowrap; }
  .items tfoot td, .summary tfoot td { font-weight: 700; background: #f1f1f1; border-top: 1.2pt solid #111; }
  .summary .current td { font-weight: 700; background: #fff4cc; }
  .note { margin-top: 2mm; font-size: 8pt; color: #333; }
  .ticks > span { display: block; }
  .check { font-size: 11pt; line-height: 1; vertical-align: -1px; }
  .signs { display: grid; grid-template-columns: repeat(var(--signs, 2), 1fr); gap: 6mm; margin-top: 5mm; break-inside: avoid; page-break-inside: avoid; }
  .sign .who { font-size: 8pt; font-weight: 700; text-transform: uppercase; letter-spacing: .05em; color: #333; }
  .sign .line { display: grid; grid-template-columns: 22mm 1fr; align-items: end; margin-top: 2.5mm; }
  .sign .line span { font-size: 8pt; color: #555; }
  .sign .line b { border-bottom: .6pt solid #111; min-height: 5mm; padding: 0 1mm; font-weight: 600; }
  .foot { margin-top: 4mm; font-size: 7pt; color: #777; }
`;

// Сетка «подпись — значение» в две пары: ширины одни на всех строках, и в строках на всю ширину тоже.
export const FIELD_COLS = `<colgroup><col style="width:19%"><col style="width:31%"><col style="width:19%"><col style="width:31%"></colgroup>`;

export function headRow(cells: [string, string, string?][]): string {
  return `<tr>${cells.map(([title, value, css]) => `<th scope="row">${escapeHtml(title)}</th><td${css ? ` class="${css}"` : ""}>${escapeHtml(value)}</td>`).join("")}</tr>`;
}

/** Строка «подпись — значение» на всю ширину. */
export function wideRow(title: string, value: string, css = ""): string {
  return `<tr><th scope="row">${escapeHtml(title)}</th><td colspan="3"${css ? ` class="${css}"` : ""}>${escapeHtml(value)}</td></tr>`;
}

export function top(kind: string, kindEn: string, number: string, meta: string, badge = ""): string {
  return `<header class="top"><div class="brand"><img src="${logo}" alt="Fraxis"><div class="requisites">${REQUISITES}</div></div>` +
    `<div class="doc"><div class="kind">${escapeHtml(kind)}<small>${escapeHtml(kindEn)}</small></div>` +
    `<div class="number">${escapeHtml(number)}</div><div class="meta">${meta}</div>${badge}</div></header>`;
}

export function sign(who: string, lines: [string, string, string?][]): string {
  return `<div class="sign"><div class="who">${escapeHtml(who)}</div>` +
    lines.map(([caption, value, css]) => `<div class="line"><span>${escapeHtml(caption)}</span><b${css ? ` class="${css}"` : ""}>${escapeHtml(value)}</b></div>`).join("") + `</div>`;
}

export function signs(blocks: string[]): string {
  return `<div class="signs" style="--signs:${blocks.length}">${blocks.join("")}</div>`;
}

