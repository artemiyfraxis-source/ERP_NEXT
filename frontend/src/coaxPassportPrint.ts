// «Паспорт качества» кабельной сборки (ОТК → «Замеры КСВН»): форма Василия Касаточкина без чертежа заказчика
// (владелец 01.12.2026) — сборку делают по ЭТК изготовителя, поэтому нет «Чертёж заказчика №», «ТХ / спецификация №» и
// столбца «Пункт чертежа / ТХ». Все значения — из ответа сервера `.../serials/{n}/passport`: шапка и строки разделов —
// `certificate` (строк без данных сервер не даёт), КСВН и диапазон частот — из нормы и замера (`norm`, `checks`).
// Печать — тот же скрытый iframe, что и у остальных бланков (print.ts → openPrintHtml): бланк чёрно-белый, на A4.
import type { CableAssemblyPassport, PassportCheck, PassportRow } from "./api";
import { formatDay, formatNumber } from "./format";
import { openPrintHtml } from "./print";

function escapeHtml(value: string | number | null | undefined): string {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

const DASH = "—";
const BLANK = "____________________";
const num = (value: number | null | undefined, digits = 2) => (value === null || value === undefined ? DASH : formatNumber(value, { digits }));
const ghz = (mhz: number | null | undefined) => (mhz === null || mhz === undefined ? "" : formatNumber(mhz / 1000, { digits: 3 }));

export const PASSPORT_CSS = `
  @page { size: A4 portrait; margin: 12mm 12mm 12mm 16mm; }
  body { margin: 0; color: #000; background: #fff; font-family: Arial, Helvetica, sans-serif; font-size: 9pt; line-height: 1.25; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
  h1 { font-size: 15pt; margin: 0; text-align: center; }
  .sub { margin: 0 0 3mm; text-align: center; font-size: 10pt; }
  h2 { font-size: 9.5pt; margin: 3mm 0 1mm; }
  p { margin: 0 0 1mm; }
  table { width: 100%; border-collapse: collapse; page-break-inside: avoid; }
  th, td { border: 1px solid #000; padding: 0.6mm 1.8mm; text-align: left; vertical-align: top; font-weight: normal; }
  thead th { background: #e6e6e6; font-weight: bold; }
  .head th { width: 34%; background: #f2f2f2; }
  .head td { font-weight: bold; }
  .rows td:first-child { width: 46%; }
  .rows.measured td:first-child { width: 38%; }
  .rows.measured td:last-child { width: 32%; }
  .note { font-size: 8.5pt; margin-top: 0.8mm; }
  .blank, .head td.blank { font-weight: normal; }
  .sign { margin-top: 5mm; }
  .sign td { height: 14mm; vertical-align: top; }
  .sign .stamp { width: 40%; }
`;

function headTable(rows: [string, string][]): string {
  return `<table class="head"><tbody>${rows.map(([name, value]) => `<tr><th>${escapeHtml(name)}</th><td>${value}</td></tr>`).join("")}</tbody></table>`;
}

function rowsTable(rows: PassportRow[]): string {
  const body = rows.map((row) => `<tr><td>${escapeHtml(row.label)}</td><td>${escapeHtml(row.value)}</td></tr>`).join("");
  return `<table class="rows"><thead><tr><th>Характеристика</th><th>Значение</th></tr></thead><tbody>${body}</tbody></table>`;
}

function section(title: string, rows: PassportRow[]): string {
  return rows.length ? `<h2>${escapeHtml(title)}</h2>${rowsTable(rows)}` : "";
}

/** «Параметры» сервера; ответ без `certificate` (старый сервер) — то, что есть в `product`. */
function parameterRows(passport: CableAssemblyPassport): PassportRow[] {
  if (passport.certificate) return passport.certificate.parameters;
  const { product } = passport;
  const end = (side: string) => product.ends.find((item) => item.side === side)?.article ?? "";
  const cable = product.cable.name ? `${product.cable.name}${product.cable.standard ? ` (${product.cable.standard})` : ""}` : "";
  return ([
    ["Разъём (сторона 1)", end("A")], ["Разъём (сторона 2)", end("B")],
    ["Длина, м", product.length_m !== null ? num(product.length_m, 3) : ""], ["Марка кабеля", cable],
  ] as [string, string][]).filter(([, value]) => value).map(([label, value]) => ({ label, value }));
}

function vswrCheckOf(passport: CableAssemblyPassport): PassportCheck | undefined {
  return passport.checks.find((check) => check.kind === "vswr");
}

function electricalTable(passport: CableAssemblyPassport): string {
  const { norm } = passport;
  const check = vswrCheckOf(passport);
  const measurement = check?.measurement;
  const customer = norm.status === "ok" && norm.source === "customer";
  const normText = norm.status === "ok" ? `не более ${num(norm.vswr_max)}${customer ? " (норма заказчика)" : ""}` : `не определена — ${norm.reason || "причина не указана"}`;
  let measured = DASH;
  if (measurement && measurement.max_vswr !== null) {
    measured = `${num(measurement.max_vswr)}${measurement.max_vswr_mhz !== null ? ` (наибольший, на ${ghz(measurement.max_vswr_mhz)} ГГц)` : ""}`;
  } else if (passport.vswr_sample) {
    measured = `выборочный контроль 1 из ${passport.vswr_sample.every}`;
  }
  const band = norm.band_mhz && norm.band_mhz[0] !== null && norm.band_mhz[1] !== null ? `${ghz(norm.band_mhz[0])} – ${ghz(norm.band_mhz[1])}` : "";
  const measuredBand = measurement?.band_mhz && measurement.band_mhz[0] !== null && measurement.band_mhz[1] !== null
    ? `${ghz(measurement.band_mhz[0])} – ${ghz(measurement.band_mhz[1])}` : "";
  const rows: [string, string, string][] = [["КСВН", normText, measured]];
  if (band || measuredBand) rows.push(["Диапазон рабочих частот, ГГц", band || DASH, measuredBand]);
  for (const row of passport.certificate?.electrical ?? []) rows.push([row.label, row.value, ""]);
  const body = rows.map(([label, value, fact]) => `<tr><td>${escapeHtml(label)}</td><td>${escapeHtml(value)}</td><td>${escapeHtml(fact)}</td></tr>`).join("");
  const basis = norm.basis ? `<p class="note">Норма КСВН: ${escapeHtml(norm.basis)}.</p>` : "";
  return `<h2>Электрические характеристики</h2><table class="rows measured"><thead><tr><th>Характеристика</th><th>Значение</th><th>Измерено</th></tr></thead><tbody>${body}</tbody></table>${basis}`;
}

function instrumentText(check: PassportCheck): string {
  const item = check.instrument;
  if (!item) return "СИ не указано";
  const verification = item.verification_number && item.verified_at && item.verification_due
    ? `свидетельство о поверке № ${item.verification_number} от ${formatDay(item.verified_at)}, действительно до ${formatDay(item.verification_due)}`
    : "Поверка не подтверждена";
  return `СИ — ${item.name}, ${item.instrument_type}, инв. № ${item.inventory_number}; ${verification}`;
}

function acceptance(passport: CableAssemblyPassport): string {
  const lead = "ОТК подтверждает соответствие изделия требованиям, указанным в паспорте.";
  const lines: string[] = [];
  for (const check of passport.checks) {
    const measurement = check.measurement;
    const manual = measurement?.verdict_manual ? ` (вердикт назначен вручную: ${measurement.verdict_reason})` : "";
    lines.push(`${check.title}: запись замера от ${formatDay(check.inspected_at)}${measurement ? `, попытка ${measurement.attempt}` : ""}` +
      `, результат — ${check.verdict_name}${manual}; ${instrumentText(check)}; контролёр ${check.inspector.name.replace(/\.+$/, "")}.`);
  }
  const sample = passport.vswr_sample;
  let table = "";
  if (!passport.checks.length && sample) {
    lines.push(`КСВН: контроль выборочный 1 из ${sample.every} — изделие в выборку не входило. Результаты выборки партии:`);
    const rows = sample.units.map((unit) => `<tr><td>${unit.position}</td><td>${escapeHtml(unit.factory_number || "не выдан")}</td>` +
      `<td>${escapeHtml(unit.verdict_name ?? "не измерено")}</td><td>${unit.max_vswr !== null ? num(unit.max_vswr) : DASH}</td></tr>`).join("");
    table = `<table><thead><tr><th>№ в партии</th><th>Заводской №</th><th>Результат</th><th>Наибольший КСВН</th></tr></thead><tbody>${rows}</tbody></table>`;
  } else if (!passport.checks.length) {
    lines.push("Протокол (запись) приёмки № __________________ от ______________.");
  }
  if (passport.control?.mode === "sample" && passport.checks.length) {
    lines.push(`Контроль КСВН партии — выборочный, 1 из ${passport.control.every}.`);
  }
  return `<h2>Приёмка</h2><p>${escapeHtml(lead)}</p>${lines.map((line) => `<p>${escapeHtml(line)}</p>`).join("")}${table}`;
}

const TRANSPORT = "Перевозить в закрытом транспорте, в упаковке, защищающей от влаги и механических повреждений. Хранить в упаковке " +
  "изготовителя. Особые условия по документации заказа (пункт, температура, влажность) ________________________________.";
const USAGE = [
  "Изготовитель отвечает за качество изготовления сборки. Если конечное применение и режимы работы изготовителю неизвестны, " +
  "гарантия работы сборки в конкретной аппаратуре настоящим паспортом не предоставляется. Пригодность для такого применения " +
  "оценивает заказчик. Обязательства по договору и закону сохраняются.",
  "При выявлении несоответствия укажите заводской номер изделия, номер заказа и пункт паспорта, опишите дефект. Порядок " +
  "рассмотрения рекламации определяется договором и применимым законодательством.",
];
const NORMS = "ГОСТ Р ИСО 9001-2015, п. 8.2.3.1 — анализ требований, п. 8.6 — выпуск продукции. ГОСТ Р 2.601-2019, п. 5.1.2, " +
  "табл. 1 — сведения в паспорте. IPC/WHMA-A-620E, класс 3, и СТО КОАК-008-3-2026 применяют при приёмке в объёме, " +
  "установленном документацией заказа.";
const WARRANTY: [string, string][] = [
  ["Гарантийный срок на качество изготовления", "По договору, п. ______   Срок __________"],
  ["Гарантийный срок хранения", "Документ и пункт __________   Срок __________"],
  ["Срок службы сборки", "Документ и пункт __________   Срок __________"],
];

export function buildCoaxPassportHtml(passport: CableAssemblyPassport): string {
  const { product, etk, certificate } = passport;
  const factory = passport.adhoc?.number || product.factory_number?.trim() || "";
  // Владелец 01.12: «вместо ПЗ — понятные номера» — изделие называет только заводской №, номера задания «ПЗ-…» в паспорте нет.
  const title = `Паспорт качества ${factory}`.trim();
  const blank = (value: string | null | undefined, suffix = "") => value ? `${escapeHtml(value)}${suffix}` : `<span class="blank">${BLANK}</span>`;
  const factoryCell = passport.adhoc ? DASH : factory ? escapeHtml(factory)
    : `<span class="blank">заводской номер не выдан</span>`;
  const head: [string, string][] = [
    ["Дата выдачи", blank(certificate ? formatDay(certificate.issued_on) : "", " г.")],
    ["Наименование изделия", escapeHtml(product.name || etk.product_name || DASH)],
    ["Кол-во", `${certificate?.quantity ?? 1} шт.`],
    ["Дата изготовления", blank(certificate?.made_on ? formatDay(certificate.made_on) : "")],
    ["Заводской №", factoryCell],
    ["Кому выдан", blank(certificate?.customer)],
    // Сборка из базы без задания: заказа нет — строки нет.
    ...(passport.adhoc ? [] : [["Номер заказа", escapeHtml(certificate?.order_number || product.project)] as [string, string]]),
    ["Конечное применение", `<span class="blank">☐ не сообщено&nbsp;&nbsp;&nbsp;☐ см. документ __________</span>`],
  ];
  const documentation = etk.techcard_id ? ` (ЭТК ${etk.item_index}, ревизия ${etk.revision ?? DASH})` : "";
  const purpose = `ООО «ЗЭП «ФРАКСИС» изготавливает кабельную сборку по технологической документации изготовителя${documentation}. ` +
    "Паспорт подтверждает соответствие изделия параметрам, установленным этой документацией и проверенным при приёмке.";
  const warranty = `<table class="head"><tbody>${WARRANTY.map(([name, value]) => `<tr><th>${escapeHtml(name)}</th><td class="blank">${escapeHtml(value)}</td></tr>`).join("")}</tbody></table>`;
  return `<!doctype html><html><head><meta charset="utf-8"><title>${escapeHtml(title)}</title><style>${PASSPORT_CSS}</style></head><body>` +
    `<h1>Паспорт качества № ${escapeHtml(factory || "_______")}</h1><p class="sub">Quality certificate</p>` +
    headTable(head) +
    `<h2>Назначение и основание изготовления</h2><p>${escapeHtml(purpose)}</p>` +
    section("Параметры", parameterRows(passport)) +
    section("Механические характеристики", certificate?.mechanical ?? []) +
    section("Климатические характеристики", certificate?.climatic ?? []) +
    electricalTable(passport) +
    `<h2>Условия транспортирования и хранения</h2><p>${escapeHtml(TRANSPORT)}</p>` +
    `<h2>Гарантии изготовителя</h2>${warranty}` +
    `<h2>Применение в аппаратуре заказчика и рекламации</h2>${USAGE.map((text) => `<p>${escapeHtml(text)}</p>`).join("")}` +
    acceptance(passport) +
    `<h2>Нормативные ссылки</h2><p>${escapeHtml(NORMS)}</p>` +
    `<table class="sign"><tbody><tr><td class="stamp">Штамп ОТК</td><td>Контролёр ОТК: ______________________</td><td>Дата: ______________</td></tr></tbody></table>` +
    `</body></html>`;
}

export function printCoaxPassport(passport: CableAssemblyPassport): void {
  openPrintHtml(buildCoaxPassportHtml(passport));
}
