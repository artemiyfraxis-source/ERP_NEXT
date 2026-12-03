// СТО типовых дефектов (ФРАК-001-2026) для печати: A4 альбомная, шапка таблиц повторяется на каждой странице.
import { cleanCodes, esc } from "./tdPrintSheets";
import type { Sto, StoSection } from "./tdTypes";

const CSS = `
  @page { size: A4 landscape; margin: 10mm; }
  body { font-family: Arial, Helvetica, sans-serif; font-size: 9pt; color: #000; margin: 0; }
  h1 { font-size: 15pt; text-align: center; margin: 0 0 3mm; }
  h2 { font-size: 12pt; margin: 6mm 0 2mm; }
  h3 { font-size: 10.5pt; margin: 4mm 0 1.5mm; }
  .title { text-align: center; margin-bottom: 8mm; }
  .designation { font-size: 12pt; font-weight: bold; }
  p { margin: 1.5mm 0; text-align: justify; }
  table { width: 100%; border-collapse: collapse; margin: 1.5mm 0 3mm; }
  thead { display: table-header-group; }
  tr { page-break-inside: avoid; }
  th, td { border: 0.25mm solid #000; padding: 0.6mm 1.2mm; text-align: left; vertical-align: top; font-size: 8pt; }
  th { background: #eee; }
  td.code { white-space: nowrap; }
  p.norms { text-align: left; font-size: 8pt; }
  ol { margin: 1.5mm 0 1.5mm 6mm; padding: 0; }
`;

function stoSectionHtml(section: StoSection, level: number): string {
  const tag = level === 0 ? "h2" : "h3";
  const norms = section.norms_text !== undefined ? section.norms_text :
    (section.norms ?? []).map((norm) => (norm.clauses ? `${norm.doc}, ${norm.clauses}` : norm.doc)).join("; ");
  const head = `<${tag}>${esc(section.code)} ${esc(cleanCodes(section.title))}</${tag}>` +
    (norms ? `<p class="norms"><b>Нормативные требования:</b> ${esc(norms)}</p>` : "") + (section.scope ? `<p>${esc(section.scope)}</p>` : "");
  const table = section.rows.length ?
    `<table><colgroup><col width="6%"><col width="14%"><col width="25%"><col width="8%"><col width="13%"><col width="15%"><col width="19%"></colgroup>` +
    `<thead><tr><th>Код</th><th>Дефект</th><th>Признак / критерий отбраковки</th><th>Класс</th><th>Метод контроля</th><th>Действие</th><th>Основание</th></tr></thead><tbody>` +
    section.rows.map((row) => `<tr><td class="code">${esc(row.code)}</td><td>${esc(row.defect)}</td><td>${esc(row.criterion)}</td><td>${esc(row.class)}</td><td>${esc(row.method)}</td><td>${esc(row.action)}</td><td>${esc(row.basis ?? "")}</td></tr>`).join("") +
    `</tbody></table>` : "";
  return head + table + (section.subsections ?? []).map((sub) => stoSectionHtml(sub, level + 1)).join("");
}

/** Абзацы раздела; перечисление «1. …», «2. …» — нумерованным списком. */
function paragraphsHtml(items: string[]): string {
  let html = "", list: string[] = [];
  const flush = () => { if (list.length) html += `<ol>${list.map((item) => `<li>${esc(item)}</li>`).join("")}</ol>`; list = []; };
  for (const item of items) {
    const numbered = /^\d+\.\s+(.*)$/.exec(item);
    if (numbered) list.push(numbered[1]); else { flush(); html += `<p>${esc(item)}</p>`; }
  }
  flush();
  return html;
}

/** Тело одного СТО (без обёртки документа). СТО-001 — разделы 1–5; СТО-003 — 1–6 со своими «Общими требованиями». */
function stoBodyHtml(sto: Sto): string {
  const intro = sto.intro;
  const abbreviations = intro.abbreviations ?? [];
  const own = intro.general !== undefined;   // СТО-003: «Общие требования» вместо классов, разделы дефектов — 5.x
  const sectionNo = own ? "5" : "4";
  const head = `<div class="title"><div class="designation">${esc(sto.designation)}</div><h1>${esc(sto.title)}</h1>` +
    `<div>Редакция ${esc(sto.revision)} · ${esc(sto.date)}</div></div>` +
    (sto.foreword?.length ? `<h2>Предисловие</h2>${paragraphsHtml(sto.foreword)}` : "") +
    `<h2>1 Область применения</h2>${paragraphsHtml(intro.scope)}` +
    `<h2>2 Нормативные ссылки</h2>${intro.references.map((reference) => `<p>${esc(reference)}</p>`).join("")}`;
  const terms = own
    ? `<h2>3 Термины и определения</h2>` + (abbreviations.length ? `<table><thead><tr><th>Термин</th><th>Определение</th></tr></thead><tbody>` +
        abbreviations.map((item) => `<tr><td>${esc(item.abbr)}</td><td>${esc(item.meaning)}</td></tr>`).join("") + `</tbody></table>` : "") +
      (intro.classes_note ? `<p>${esc(intro.classes_note)}</p>` : "") + `<h2>4 Общие требования</h2>${paragraphsHtml(intro.general ?? [])}`
    : (abbreviations.length ? `<h2>3 Термины, сокращения и классификация дефектов</h2><h3>3.1 Сокращения</h3>` +
      `<table><thead><tr><th>Сокращение</th><th>Расшифровка</th></tr></thead><tbody>` +
      abbreviations.map((item) => `<tr><td>${esc(item.abbr)}</td><td>${esc(item.meaning)}</td></tr>`).join("") + `</tbody></table>` +
      `<h3>3.2 Классы дефектов и соответствие уровней качества</h3>` : `<h2>3 Классы дефектов</h2>`) +
    `<table><thead><tr><th>Класс</th><th>Значение</th><th>Для изделия по РВ</th></tr></thead><tbody>` +
    intro.classes.map((item) => `<tr><td>${esc(item.class)}</td><td>${esc(item.meaning)}</td><td>${esc(item.rv)}</td></tr>`).join("") + `</tbody></table>` +
    (intro.classes_note ? `<p>${esc(intro.classes_note)}</p>` : "");
  const tail = `<h2>${sectionNo} Типовые дефекты, признаки отбраковки и методы контроля</h2>${sto.sections.map((section) => stoSectionHtml(section, 1)).join("")}` +
    (own ? `<h2>6 Порядок действий при выявлении несоответствия</h2>${paragraphsHtml(intro.nonconformity ?? [])}`
      : `<h2>5 Порядок действий при выявлении дефекта</h2>${paragraphsHtml(sto.actions)}`) +
    (sto.bibliography?.length ? `<h2>Приложение А (справочное). Библиография</h2>${sto.bibliography.map((item) => `<p>${esc(item)}</p>`).join("")}` : "") +
    `<h2>Лист регистрации изменений</h2><table><thead><tr><th>Изм.</th><th>Извещение</th><th>Изменённые разделы</th><th>Дата</th><th>Подпись</th></tr></thead><tbody>` +
    sto.changes.map((change) => `<tr><td>${esc(change.change)}</td><td>${esc(change.notice)}</td><td>${esc(change.sections)}</td><td>${esc(change.date)}</td><td>${esc(change.signature)}</td></tr>`).join("") + `</tbody></table>`;
  return head + terms + tail;
}

/** Печать одного или нескольких СТО подряд: каждый с новой страницы. */
export function buildStoSetHtml(stos: Sto[]): string {
  const body = stos.map((sto, index) => `<div${index ? ' style="page-break-before: always"' : ""}>${stoBodyHtml(sto)}</div>`).join("");
  return `<!doctype html><html><head><meta charset="utf-8"><title>${esc(stos.map((sto) => `${sto.designation} ${sto.title}`).join(" · "))}</title><style>${CSS}</style></head><body>${body}</body></html>`;
}

export const buildStoHtml = (sto: Sto): string => buildStoSetHtml([sto]);
