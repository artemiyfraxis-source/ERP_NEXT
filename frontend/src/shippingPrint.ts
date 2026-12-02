// Печать PL / DN отгрузки. Поля — форм 04.2 (PL) и 04.1 (DN) по образцам владельца 15.10.2026; вид — свой (владелец
// 20.11.2026: «PL отвратительно выглядит»): A4 книжный, шапка с логотипом и реквизитами Fraxis, номер документа крупно,
// данные отправки сеткой «подпись — значение», плотная таблица позиций с итогами, сводка мест, подписи «сдал / принял»,
// номер страницы в поле листа. Подписи только по-русски; пустая клетка — дописать от руки, ERP заглушек не пишет.
// Значения строит backend (shipping/documents.py); печать — через тот же скрытый iframe, что и остальные бланки
// (print.ts → openPrintHtml). Длинный текст переносится, лист не обрезается: таблица переходит на следующую страницу
// с повтором шапки столбцов.
import { api, type DeliveryNoteForm, type PackingListForm, type ShippingForm, type ShippingFormRow } from "./api";
import { escapeHtml, FIELD_COLS, FORM_CSS, headRow, sign, signs, top, wideRow } from "./fraxisDocument";
import { openPrintHtml } from "./print";

/** КБ и артикул по клеткам; старый ответ без них — «КБ1 FRX.…» целиком в КБ. */
function partCells(row: ShippingFormRow): [string, string] {
  return row.item_index !== undefined ? [row.item_index, row.article ?? ""] : [row.part, ""];
}

const joinNonEmpty = (parts: (string | undefined)[], separator = " · ") => parts.map((part) => (part ?? "").trim()).filter(Boolean).join(separator);

function packingListHtml(form: PackingListForm): string {
  const date = `Дата упаковки <b>${escapeHtml(form.packed_at)}</b>`;
  const badge = `<div class="place-badge">Место ${escapeHtml(form.place)} из ${escapeHtml(form.places)}</div>`;
  const rows = form.rows.map((row, index) => {
    const [kb, article] = partCells(row);
    return `<tr><td class="num">${index + 1}</td><td class="kb">${escapeHtml(kb)}</td><td>${escapeHtml(article)}</td>` +
      `<td class="name">${escapeHtml(row.name)}</td><td>${escapeHtml(row.batch)}</td>` +
      `<td class="num qty">${escapeHtml(row.quantity)}</td><td class="center">${escapeHtml(row.unit)}</td></tr>`;
  }).join("");
  const summary = form.summary?.length
    ? `<div class="keep"><h2>Места отправки</h2><table class="summary"><colgroup><col style="width:8%"><col style="width:15%"><col style="width:13%">` +
      `<col style="width:9%"><col style="width:9%"><col style="width:11%"><col></colgroup>` +
      `<thead><tr><th class="num">Место</th><th>Вид упаковки</th><th>Габариты, см</th><th class="num">Нетто, кг</th>` +
      `<th class="num">Брутто, кг</th><th>Пломба</th><th>Состав</th></tr></thead><tbody>` +
      form.summary.map((place) => `<tr${place.place === form.place ? ` class="current"` : ""}><td class="num">${escapeHtml(place.place)}</td>` +
        `<td>${escapeHtml(place.package)}</td><td>${escapeHtml(place.dims)}</td><td class="num">${escapeHtml(place.net)}</td>` +
        `<td class="num">${escapeHtml(place.gross)}</td><td>${escapeHtml(place.seal)}</td><td>${escapeHtml(place.contents)}</td></tr>`).join("") +
      `</tbody><tfoot><tr><td colspan="4">Всего мест: ${escapeHtml(form.places)}</td><td class="num total-gross">${escapeHtml(form.total_gross)}</td><td colspan="2"></td></tr></tfoot></table></div>`
    : "";
  return `<section class="form pl" aria-label="${escapeHtml(form.title)} место ${escapeHtml(form.place)}">` +
    top("Упаковочная ведомость", "Packing list", form.title, date, badge) +
    `<h2>Отправка</h2><table class="fields parties">${FIELD_COLS}` +
    headRow([["Отправитель", form.shipper ?? "", "shipper"], ["Проект", form.project ?? "", "project"]]) +
    headRow([["Заказчик", form.customer ?? "", "customer"], ["Отправка", form.shipment ?? "", "shipment"]]) +
    headRow([["Грузополучатель", form.consignee ?? "", "consignee"], ["Отгрузочная ведомость", form.dn ?? "", "dn"]]) +
    wideRow("Адрес доставки", form.shipping_address ?? "", "shipping-address") +
    headRow([["Получатель", form.contact ?? "", "contact"], ["Телефон", form.phone ?? "", "phone"]]) +
    headRow([["Доставка", joinNonEmpty([form.terms, form.carrier]), "delivery"], ["Трек / ТТН", form.track ?? "", "track"]]) +
    `</table>` +
    `<h2>Характеристики места</h2>` +
    `<table class="boxrow"><thead><tr><th>Вид упаковки</th><th>Габариты (Ш×Д×В), см</th><th>Вес нетто, кг</th><th>Вес брутто, кг</th><th>Пломба</th></tr></thead>` +
    `<tbody><tr><td class="package">${escapeHtml(form.package)}</td><td class="dims">${escapeHtml(form.dims)}</td><td class="net">${escapeHtml(form.net)}</td>` +
    `<td class="gross">${escapeHtml(form.gross)}</td><td class="seal">${escapeHtml(form.seal)}</td></tr></tbody></table>` +
    `<h2>Содержимое места</h2><table class="items"><colgroup><col style="width:5%"><col style="width:9%"><col style="width:14%"><col>` +
    `<col style="width:15%"><col style="width:9%"><col style="width:6%"></colgroup>` +
    `<thead><tr><th class="num">№</th><th>КБ</th><th>Обозначение</th><th>Наименование</th><th>ГРН (этикетка)</th><th class="num">Кол-во</th><th class="center">Ед.</th></tr></thead>` +
    `<tbody>${rows}</tbody><tfoot><tr><td colspan="5" class="positions">Итого в месте: ${escapeHtml(form.positions || String(form.rows.length))}</td>` +
    `<td colspan="2" class="num quantity">${escapeHtml(form.quantity)}</td></tr></tfoot></table>` +
    summary +
    `<p class="note">Вес короба может различаться на ________ г из-за расхода упаковочных материалов.</p>` +
    signs([
      sign("Сдал — кладовщик", [["ФИО", form.packer, "packer"], ["Подпись", ""], ["Дата отгрузки", form.shipped_at, "shipped"]]),
      sign("Проверил", [["ФИО", ""], ["Подпись", ""], ["Дата", ""]]),
      sign("Принял — получатель", [["ФИО", ""], ["Подпись", ""], ["Дата", ""]]),
    ]) +
    `<div class="foot">Форма/Form 04.2 / Rev.4 / 25.05.2026</div></section>`;
}

const tick = (on: boolean) => `<span class="check">${on ? "☒" : "☐"}</span>`;

function deliveryNoteHtml(form: DeliveryNoteForm): string {
  // Заказ заказчика — «PO # номер»; без него номер проекта как есть.
  const po = form.po_from_card ? `PO # ${form.po}` : form.po;
  const rows = form.rows.map((row, index) => {
    const [kb, article] = partCells(row);
    return `<tr><td class="num">${index + 1}</td><td class="kb">${escapeHtml(kb)}</td><td>${escapeHtml(article)}</td>` +
      `<td class="name">${escapeHtml(row.name)}</td><td class="num qty">${escapeHtml(row.quantity)}</td><td class="center">${escapeHtml(row.unit)}</td>` +
      `<td>${escapeHtml(row.pl)}</td><td>${escapeHtml(row.boxes)}</td></tr>`;
  }).join("");
  return `<section class="form dn" aria-label="${escapeHtml(form.title)}">` +
    top("Отгрузочная ведомость", "Delivery note", form.title, `Дата <b class="date">${escapeHtml(form.date)}</b>`) +
    `<h2>Заказ</h2><table class="fields refs">${FIELD_COLS}` +
    headRow([["Заказчик", form.customer, "customer"], ["Заказ №", po, "po"]]) +
    headRow([["Номер договора", form.contract, "contract"], ["Номер спецификации", form.spec, "spec"]]) +
    headRow([["Номер счёта", form.invoice, "invoice"], ["Время работы", form.hours, "hours"]]) +
    `</table>` +
    `<h2>Данные о поставке</h2><table class="fields delivery">${FIELD_COLS}` +
    wideRow("Условия поставки", form.terms, "terms") +
    wideRow("Адрес доставки", form.shipping_address, "shipping-address") +
    headRow([["Получатель", form.contact, "contact"], ["Телефон", form.phone, "phone"]]) +
    headRow([["Перевозчик / ТК", form.carrier, "carrier"], ["№ ТТН / перевозки", form.track, "track"]]) +
    wideRow("Примечания для ТК", form.tk_note, "tk-note") +
    `</table>` +
    `<h2>Описание</h2><table class="items"><colgroup><col style="width:5%"><col style="width:9%"><col style="width:13%"><col>` +
    `<col style="width:8%"><col style="width:5.5%"><col style="width:13%"><col style="width:10%"></colgroup>` +
    `<thead><tr><th class="num">№</th><th>КБ</th><th>Обозначение</th><th>Наименование</th><th class="num">Кол-во</th><th class="center">Ед.</th>` +
    `<th>Упаковочная ведомость</th><th>Места</th></tr></thead><tbody>${rows}</tbody>` +
    `<tfoot><tr><td colspan="4" class="positions">Итого: ${escapeHtml(form.positions || String(form.rows.length))}</td>` +
    `<td colspan="2" class="num quantity">${escapeHtml(form.quantity)}</td><td colspan="2"></td></tr></tfoot></table>` +
    `<h2>Итоги и УПД</h2><table class="fields totals">${FIELD_COLS}` +
    headRow([["Мест (упаковок)", form.places, "places"], ["Общий вес брутто, кг", form.gross, "gross"]]) +
    `<tr><th scope="row">Номер УПД / ТТН</th><td class="upd">${escapeHtml(form.upd)}</td><th scope="row">УПД</th>` +
    `<td class="upd-ticks"><span class="ticks"><span>${tick(form.upd_edo)} передан по ЭДО</span>` +
    `<span>${tick(form.upd_paper)} бумажный в ${escapeHtml(form.paper_box)}</span></span></td></tr>` +
    `</table>` +
    `<h2>Примечания</h2><table class="fields notes">` +
    `<tr><td>1. Упаковочные ведомости (PL) лежат внутри мест; место (BXN) каждой позиции — в столбце «Места».</td></tr>` +
    (form.note ? `<tr><td class="note-text">2. ${escapeHtml(form.note)}</td></tr>` : "") + `</table>` +
    signs([
      sign("Сдал — кладовщик", [["ФИО", form.packer, "packer"], ["Подпись", ""], ["Дата отгрузки", form.shipped_at, "shipped"]]),
      sign("Принял — получатель / ТК", [["ФИО", ""], ["Подпись", ""], ["Дата", ""]]),
    ]) +
    `<div class="foot">Форма/Form 04.1 Rev.4 / 24.05.2026</div></section>`;
}

/** HTML печати: каждая форма (PL на короб или DN) — с нового листа A4. */
export function buildShippingFormsHtml(forms: ShippingForm[]): string {
  // Заголовок окна печати = имя файла при «Сохранить как PDF»: номер документа, как в папке проекта.
  const title = forms[0]?.title ?? "";
  const sheets = forms.map((form) => form.kind === "pl" ? packingListHtml(form) : deliveryNoteHtml(form));
  return `<!doctype html><html lang="ru"><head><meta charset="utf-8"><title>${escapeHtml(title)}</title>` +
    `<style>${FORM_CSS}</style></head><body>${sheets.join("")}</body></html>`;
}

export function openShippingForms(forms: ShippingForm[]): void {
  openPrintHtml(buildShippingFormsHtml(forms));
}

/** Этикетка одного короба (shipping/documents.py `BoxLabel`): пустые вес и габариты — короб не измерен. */
export interface BoxLabel {
  shipper: string;
  consignee: string;
  address: string;
  /** Человек, которому передать груз, и его телефон; пусто — строки нет. */
  contact?: string;
  phone?: string;
  project: string;
  pl_number: string;
  place: string;
  items: { item_index: string; quantity: string; unit: string }[];
  net: string;
  dims: string;
}

export function fetchBoxLabels(shipmentId: string): Promise<{ labels: BoxLabel[] }> {
  return api<{ labels: BoxLabel[] }>(`/api/shipping/shipments/${shipmentId}/labels`);
}

// Этикетка короба — A6, по одной на лист: образца у владельца нет, раскладка своя. Сверху отправитель, крупно получатель
// и адрес, проект и PL, «Упаковка N/M» — самое крупное (его ищут глазами на складе ТК), состав КБ, внизу вес и габариты.
const LABEL_CSS = `
  @page { size: A6 portrait; margin: 5mm; }
  body { margin: 0; color: #000; font-family: Calibri, Carlito, Arial, sans-serif; font-size: 10pt; }
  .label { page-break-after: always; border: 1.5px solid #000; padding: 3mm; min-height: 128mm; box-sizing: border-box; display: flex; flex-direction: column; gap: 2mm; }
  .label:last-child { page-break-after: auto; }
  .caption { font-size: 7.5pt; text-transform: uppercase; letter-spacing: .04em; }
  .shipper { font-weight: bold; border-bottom: 1px solid #000; padding-bottom: 1.5mm; }
  .consignee { font-size: 13pt; font-weight: bold; line-height: 1.15; }
  .address { line-height: 1.2; }
  .refs { display: grid; grid-template-columns: 1fr 1fr; border-top: 1px solid #000; border-bottom: 1px solid #000; }
  .refs > div { padding: 1mm 0; }
  .refs > div + div { border-left: 1px solid #000; padding-left: 2mm; }
  .refs strong { display: block; font-size: 11pt; }
  .place { font-size: 22pt; font-weight: bold; text-align: center; padding: 1mm 0; }
  table { width: 100%; border-collapse: collapse; }
  th, td { border: 1px solid #000; padding: 1px 3px; text-align: left; }
  th { font-weight: bold; font-size: 8.5pt; }
  td.qty, th.qty { text-align: right; font-variant-numeric: tabular-nums; width: 22%; }
  td.unit, th.unit { width: 14%; }
  .measures { margin-top: auto; display: grid; grid-template-columns: 1fr 1fr; gap: 2mm; }
  .measures strong { display: block; font-size: 12pt; min-height: 5.5mm; border-bottom: 1px solid #000; }
`;

function labelHtml(label: BoxLabel): string {
  const items = label.items.map((item) =>
    `<tr><td>${escapeHtml(item.item_index)}</td><td class="qty">${escapeHtml(item.quantity)}</td><td class="unit">${escapeHtml(item.unit)}</td></tr>`).join("");
  return `<section class="label" aria-label="${escapeHtml(label.place)}">` +
    `<div class="shipper"><span class="caption">Отправитель</span><br>${escapeHtml(label.shipper)}</div>` +
    `<div><span class="caption">Организация</span><div class="consignee">${escapeHtml(label.consignee)}</div>` +
    `<div class="address">${escapeHtml(label.address)}</div></div>` +
    (label.contact || label.phone ? `<div class="recipient"><span class="caption">Получатель</span><br>` +
      `${escapeHtml([label.contact, label.phone].filter(Boolean).join(" · "))}</div>` : "") +
    `<div class="refs"><div><span class="caption">Проект</span><strong>${escapeHtml(label.project)}</strong></div>` +
    `<div><span class="caption">Упаковочная ведомость</span><strong>${escapeHtml(label.pl_number)}</strong></div></div>` +
    `<div class="place">${escapeHtml(label.place)}</div>` +
    `<table><thead><tr><th>№ КБ</th><th class="qty">кол-во</th><th class="unit">ед.</th></tr></thead><tbody>${items}</tbody></table>` +
    `<div class="measures"><div><span class="caption">Вес нетто, кг</span><strong class="net">${escapeHtml(label.net)}</strong></div>` +
    `<div><span class="caption">Габариты, см</span><strong class="dims">${escapeHtml(label.dims)}</strong></div></div>` +
    `</section>`;
}

/** HTML печати этикеток: каждая — отдельный лист A6. */
export function buildBoxLabelsHtml(labels: BoxLabel[]): string {
  const title = labels[0] ? `Этикетки ${labels[0].pl_number}` : "Этикетки";
  return `<!doctype html><html><head><meta charset="utf-8"><title>${escapeHtml(title)}</title>` +
    `<style>${LABEL_CSS}</style></head><body>${labels.map(labelHtml).join("")}</body></html>`;
}

export function openBoxLabels(labels: BoxLabel[]): void {
  openPrintHtml(buildBoxLabelsHtml(labels));
}
