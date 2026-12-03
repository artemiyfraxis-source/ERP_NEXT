// «ОТК» → «Методики» (владелец 02.12.2026: «где посмотреть наши 2 методики — по дефектам и по проверке коаксиалов»).
// Три СТО из docs/quality, текстом в ERP: оглавление по разделам, «Печать / PDF» (диалог печати браузера, «Сохранить как
// PDF») и «Скачать PDF» — СТО в оформлении владельца (титул, «УТВЕРЖДАЮ»), выпущенный scripts/quality/sto_pdf.mjs
// в docs/quality/pdf. Текст подгружается отдельным куском сборки при открытии, а не вместе со всем приложением. Тот же документ
// открывает кнопка «Методика проверки» стенда ВАЦ.
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { MarkdownText, headingAnchor, parseMarkdown } from "./MarkdownText";
import { openPrintHtml } from "./print";
import sto001Pdf from "../../docs/quality/pdf/sto-frak-001-2026.pdf?url";
import sto003Pdf from "../../docs/quality/pdf/sto-frak-003-2026.pdf?url";
import sto002Pdf from "../../docs/quality/pdf/sto-frak-002-2026.pdf?url";
import "./VnaWizard.css";
import "./productionRegistry.css";

export type MethodDocId = "sto-002" | "sto-001" | "sto-003";

export interface MethodDoc {
  id: MethodDocId;
  designation: string;
  title: string;
  /** Подзаголовок в списке: о чём документ. */
  about: string;
  load: () => Promise<string>;
  /** Выпущенный PDF (Vite-ресурс; `node scripts/quality/sto_pdf.mjs` после каждой правки .md). */
  pdf: string;
}

export const METHOD_DOCS: readonly MethodDoc[] = [
  { id: "sto-002", designation: "СТО ФРАК-002-2026", title: "Методика измерений КСВН и вносимых потерь",
    about: "Проверка коаксиальных сборок и переходов на ВАЦ: условия, калибровка, замер, критерии, паспорт",
    load: () => import("./sto002Text").then((module) => module.default), pdf: sto002Pdf },
  { id: "sto-001", designation: "СТО ФРАК-001-2026", title: "Типовые дефекты и критерии приёмки",
    about: "Дефекты жгутов и кабельных сборок по операциям, классы по ГОСТ 15467, методы контроля, действия",
    load: () => import("./sto001Text").then((module) => module.default), pdf: sto001Pdf },
  { id: "sto-003", designation: "СТО ФРАК-003-2026", title: "Кабельные сборки коаксиальные. Типовые дефекты и критерии приёмки",
    about: "Дефекты коаксиальных сборок по операциям: резка, разделка, пайка, обжим, КСВН и затухание",
    load: () => import("./sto003Text").then((module) => module.default), pdf: sto003Pdf },
];

const plain = (text: string) => text.replace(/\*\*(.+?)\*\*/g, "$1").replace(/`([^`]+)`/g, "$1");

/** Оглавление: заголовки 2-го и 3-го уровня с номерами блоков разметки (якоря `MarkdownText`). */
export function tableOfContents(text: string): { block: number; level: number; title: string }[] {
  return parseMarkdown(text).flatMap((block, index) =>
    block.kind === "h" && (block.level === 2 || block.level === 3) ? [{ block: index, level: block.level, title: plain(block.text) }] : []);
}

/** Имя скачанного файла: «СТО ФРАК-001-2026 ред. 4.pdf» (редакция — из строки «Редакция N от …» текста). */
export function pdfFileName(doc: MethodDoc, text: string | null): string {
  const edition = text ? /Редакция\s+(\d+)/.exec(text)?.[1] : undefined;
  return `${doc.designation}${edition ? ` ред. ${edition}` : ""}.pdf`;
}

const PRINT_CSS = `
  @page { size: A4; margin: 15mm 12mm; }
  body { font-family: Arial, Helvetica, sans-serif; font-size: 10pt; line-height: 1.4; color: #000; margin: 0; }
  h1 { font-size: 15pt; margin: 0 0 3mm; } h2 { font-size: 12pt; margin: 6mm 0 2mm; } h3 { font-size: 11pt; margin: 4mm 0 1.5mm; }
  h4 { font-size: 10pt; margin: 3mm 0 1mm; } p { margin: 1.5mm 0; } ul, ol { margin: 1.5mm 0 1.5mm 6mm; padding: 0; }
  table { width: 100%; border-collapse: collapse; margin: 1.5mm 0 3mm; } thead { display: table-header-group; }
  tr { page-break-inside: avoid; } th, td { border: 0.25mm solid #000; padding: 0.6mm 1.2mm; text-align: left; vertical-align: top; font-size: 8pt; }
  th { background: #eee; } code { font-family: inherit; } hr { border: 0; border-top: 0.25mm solid #999; }
`;

function printDocument(doc: MethodDoc, article: HTMLElement) {
  const title = `${doc.designation} ${doc.title}`.replaceAll("&", "&amp;").replaceAll("<", "&lt;");
  openPrintHtml(`<!doctype html><html><head><meta charset="utf-8"><title>${title}</title><style>${PRINT_CSS}</style></head><body>${article.innerHTML}</body></html>`);
}

/** Текст СТО с оглавлением и «Печать / PDF». */
export function MethodDocument({ doc, extra }: { doc: MethodDoc; extra?: ReactNode }) {
  const [text, setText] = useState<string | null>(null);
  const [error, setError] = useState("");
  const article = useRef<HTMLElement>(null);

  useEffect(() => {
    let live = true;
    setText(null);
    setError("");
    doc.load().then((loaded) => { if (live) setText(loaded); }).catch(() => { if (live) setError(`${doc.designation} не загрузился — обновите страницу`); });
    return () => { live = false; };
  }, [doc]);

  const toc = useMemo(() => (text ? tableOfContents(text) : []), [text]);

  function jump(block: number) {
    document.getElementById(headingAnchor(doc.id, block))?.scrollIntoView({ block: "start" });
  }

  return <section className="panel qc-method-doc" aria-label={`${doc.designation} ${doc.title}`}>
    <div className="qc-method-bar">
      <span className="qc-method-meta">{doc.designation} · {doc.title}</span>
      {extra}
      <a className="secondary button-link" href={doc.pdf} download={pdfFileName(doc, text)}>Скачать PDF</a>
      <button type="button" className="secondary" disabled={!text} onClick={() => { if (article.current) printDocument(doc, article.current); }}>Печать / PDF</button>
    </div>
    {error && <div className="error-banner" role="alert">{error}</div>}
    {!error && text === null && <p className="empty">Загрузка…</p>}
    {text !== null && <>
      {toc.length > 0 && <nav className="qc-method-toc" aria-label="Оглавление">
        <h2>Оглавление</h2>
        <ol>{toc.map((entry) => <li key={entry.block} className={entry.level === 3 ? "sub" : undefined}>
          <a href={`#${headingAnchor(doc.id, entry.block)}`} onClick={(event) => { event.preventDefault(); jump(entry.block); }}>{entry.title}</a>
        </li>)}</ol>
      </nav>}
      <article ref={article} lang="ru" className="vna-method qc-method-text"><MarkdownText text={text} anchor={doc.id} /></article>
    </>}
  </section>;
}

function urlDoc(): MethodDocId {
  const doc = new URLSearchParams(window.location.search).get("doc");
  return doc === "sto-001" || doc === "sto-003" ? doc : "sto-002";
}

/** «ОТК → Методики»: список СТО слева, выбранный — справа (`&doc=sto-001` / `&doc=sto-003` в адресе — сразу нужный СТО). */
export function QualityMethods() {
  const [current, setCurrent] = useState<MethodDocId>(urlDoc);
  const doc = METHOD_DOCS.find((item) => item.id === current) ?? METHOD_DOCS[0];

  function pick(id: MethodDocId) {
    setCurrent(id);
    const url = new URL(window.location.href);
    url.searchParams.set("doc", id);
    window.history.replaceState(window.history.state, "", url);
  }

  return <div className="qc-methods">
    <div className="qc-methods-list" role="tablist" aria-label="Методики ОТК">
      {METHOD_DOCS.map((item) => <button key={item.id} type="button" role="tab" aria-selected={item.id === current}
        className={`qc-method-pick${item.id === current ? " on" : ""}`} onClick={() => pick(item.id)}>
        <b>{item.designation}</b>
        <span>{item.title}</span>
        <span>{item.about}</span>
      </button>)}
    </div>
    <MethodDocument key={doc.id} doc={doc} />
  </div>;
}
