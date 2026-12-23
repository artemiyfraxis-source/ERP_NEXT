import { expect, it } from "vitest";
import type { CableAssemblyPassport, PassportCheck } from "./api";
import { buildCoaxPassportHtml, passportRefusal, printCoaxPassport } from "./coaxPassportPrint";

const check: PassportCheck = {
  kind: "vswr", title: "КСВН по ВАЦ", verdict: "pass", verdict_name: "Годно", attempts: 2,
  inspector: { id: "u", name: "Иванов <И.>" }, inspected_at: "2026-10-22T10:00:00+02:00",
  instrument: { name: "Анализатор Arinst", instrument_type: "ВАЦ", inventory_number: "СИ-021", verification_number: "С-ВУ/01-2026", verified_at: "2026-03-01T00:00:00", verification_due: "2027-03-01T00:00:00" },
  measurement: {
    id: "m", serial_number: "ПЗ-1-01", attempt: 2, band_mhz: [1700, 1900], max_vswr: 1.62, max_vswr_mhz: 1812.5, norm: {}, norm_vswr_max: 2.06,
    verdict: "pass", verdict_name: "Годно", verdict_manual: false, verdict_reason: "", inspector: { id: "u", name: "Иванов" },
    measured_at: "2026-10-22T10:00:00+02:00", file_name: "cable.s1p", points: 3, file_meta: {},
    trace: [{ mhz: 1700, vswr: 1.2 }, { mhz: 1800, vswr: 1.6 }, { mhz: 1900, vswr: 1.4 }],
  },
};

const certificate = {
  issued_on: "2026-12-01", made_on: "2026-10-22", made_on_source: "measurement" as const, customer: "ООО «Ромашка»",
  order_number: "716К.1", quantity: 1,
  parameters: [
    { label: "Разъём (сторона 1)", value: "SMA-male (SMA-J 1,25)" }, { label: "Длина, м", value: "1,5" },
    { label: "Марка кабеля", value: "RG-316 (MIL-DTL-17/113)" }, { label: "Изоляция (материал)", value: "ПТФЭ сплошной" },
  ],
  mechanical: [{ label: "Мин. радиус изгиба кабеля, мм", value: "12,7 (однократный изгиб)" }],
  climatic: [{ label: "Диапазон рабочей температуры кабеля, °C", value: "−55 … +200" }],
  electrical: [{ label: "Волновое сопротивление, Ом", value: "50 ±2" }, { label: "Погонная ёмкость, пФ/м", value: "96,5" }],
};

const passport = (checks: PassportCheck[] = [check], over: Partial<CableAssemblyPassport> = {}): CableAssemblyPassport => ({
  product: {
    task_number: "ПЗ-0001", project: "716К.1", item: "716К.1.КБ2", name: "Кабель SMA-SMA", serial_number: "ПЗ-1-01", position: 1,
    factory_number: "FRX.716К.1.КБ2.3",
    cable: { name: "RG-316", loss_db_m: 0.9 }, length_m: 1.5,
    ends: [{ side: "A", article: "SMA-J 1,25", vswr_text: "≤ 1,25", vswr: 1.25, max_ghz: 6 }, { side: "B", article: "SMA-J 1,3", vswr_text: "", vswr: 1.3, max_ghz: 6 }],
  },
  etk: { techcard_id: "t", item_index: "716К.1.КБ2", revision: 3, product_name: "Кабель" },
  norm: { status: "ok", reason: "", vswr_max: 2.06, band_mhz: [1700, 1900], basis: "ЭТК 716К.1.КБ2, ревизия 3" },
  checks, verdict: checks[0]?.verdict ?? null, inspector: checks[0]?.inspector ?? null, inspected_at: checks[0]?.inspected_at ?? null,
  certificate,
  ...over,
});

// Числа форматируются узким пробелом разрядов — в проверках приводим любые пробелы к обычному.
const flat = (html: string) => html.replace(/[   ]/g, " ").replaceAll("&nbsp;", " ");

it("prints the «Паспорт качества» form: header, sections, VSWR norm next to the measured value", () => {
  const html = flat(buildCoaxPassportHtml(passport()));
  for (const part of [
    "Паспорт качества", "№ FRX.716К.1.КБ2.3", "Quality certificate", "Дата выдачи <b>01.12.2026</b>", "ИНН 5040191181", "<h2>Изделие</h2>", "Кабель SMA-SMA", "1 шт.",
    "Дата изготовления</th><td>22.10.2026", "Заводской №</th><td>FRX.716К.1.КБ2.3",
    "Кому выдан</th><td>ООО «Ромашка»", "Номер заказа</th><td>716К.1",
    "по технологической документации изготовителя (ЭТК 716К.1.КБ2, ревизия 3)",
    "<h2>Параметры</h2>", "SMA-male (SMA-J 1,25)", "RG-316 (MIL-DTL-17/113)", "ПТФЭ сплошной",
    "<h2>Механические характеристики</h2>", "12,7 (однократный изгиб)", "<h2>Климатические характеристики</h2>", "−55 … +200",
    "<th>Значение</th><th>Измерено</th>", "<td>КСВН</td><td>не более 2,06</td><td>1,62 (наибольший, на 1,813 ГГц)</td>",
    "<td>Диапазон рабочих частот, ГГц</td><td>1,7 – 1,9</td><td>1,7 – 1,9</td>", "50 ±2", "96,5",
    "Условия транспортирования и хранения", "Гарантии изготовителя", "По договору, п. ______",
    "Применение в аппаратуре заказчика и рекламации", "<h2>Приёмка</h2>", "запись замера от 22.10.2026", "СИ-021",
    "свидетельство о поверке № С-ВУ/01-2026 от 01.03.2026, действительно до 01.03.2027", "Нормативные ссылки",
    "Место штампа ОТК", "Контролёр ОТК", "Начальник ОТК", "Подпись",
  ]) {
    expect(html).toContain(part);
  }
  // Владелец 01.12: «вместо ПЗ — понятные номера» — ни задания, ни серийного номера «ПЗ-…», ни строки «Номер партии».
  for (const absent of ["Чертёж заказчика", "Пункт чертежа", "ТХ / спецификация", "Паспорт кабельной сборки", "<svg", "ПЗ-", "Номер партии"]) {
    expect(html).not.toContain(absent);
  }
  expect(html).not.toMatch(/null|undefined|Invalid Date|NaN/);
});

it("falls back to the internal serial when no factory number is issued, and leaves blanks for missing data", () => {
  const html = flat(buildCoaxPassportHtml(passport([], {
    product: { ...passport().product, factory_number: null },
    certificate: { ...certificate, customer: null, made_on: null, made_on_source: null, mechanical: [], climatic: [] },
  })));
  expect(html).toContain("Паспорт качества");
  expect(html).toContain("№ _______");
  expect(html).toContain("Заводской №</th><td><span class=\"blank\">заводской номер не выдан</span>");
  expect(html).not.toContain("ПЗ-");
  expect(html).toContain("Кому выдан</th><td><span class=\"blank\">____");
  expect(html).not.toContain("Механические характеристики");
  expect(html).not.toContain("Климатические характеристики");
  expect(html).toContain("<td>КСВН</td><td>не более 2,06</td><td>—</td>");
  expect(html).toContain("Протокол (запись) приёмки № ____");
});

it("prints the verification dates of an instrument stored as the old server's midnight (UTC+3) as the written days", () => {
  const html = buildCoaxPassportHtml(passport([{ ...check, instrument: { ...check.instrument!, verified_at: "2026-02-28T21:00:00Z", verification_due: "2027-02-28T21:00:00Z" } }]));
  expect(html).toContain("от 01.03.2026, действительно до 01.03.2027");
});

it("prints an honest warning instead of a null verification certificate", () => {
  const html = buildCoaxPassportHtml(passport([{ ...check, instrument: { ...check.instrument!, verification_number: null, verified_at: null, verification_due: null } }]));
  expect(html).toContain("Поверка не подтверждена");
  expect(html).not.toContain("свидетельство о поверке №");
  expect(html).not.toMatch(/null|undefined|Invalid Date/);
});

it("escapes names and uses black on white with no inline style", () => {
  const html = buildCoaxPassportHtml(passport());
  expect(html).toContain("Иванов &lt;И.&gt;");
  expect(html).not.toContain("<И.>");
  expect(html).not.toContain("style=");
  expect(html).toContain("background: #fff");
});

it("prints the spread of repeat connections under КСВН only when there are two or more", () => {
  const repeated: PassportCheck = { ...check, measurement: { ...check.measurement!, vswr_spread: 0.0002 } };
  expect(flat(buildCoaxPassportHtml(passport([repeated])))).toContain(
    "(наибольший, на 1,813 ГГц)</td></tr><tr><td>Разброс повторных подключений</td><td></td><td>0,0002</td></tr>");
  const single: PassportCheck = { ...check, measurement: { ...check.measurement!, vswr_spread: null } };
  expect(buildCoaxPassportHtml(passport([single]))).not.toContain("Разброс");
  expect(buildCoaxPassportHtml(passport())).not.toContain("Разброс");
});

it("states an undefined norm with its reason and a hand-set verdict", () => {
  const manual: PassportCheck = { ...check, verdict: "fail", verdict_name: "Не годно", measurement: { ...check.measurement!, verdict: "fail", verdict_name: "Не годно", verdict_manual: true, verdict_reason: "Нет КСВ у разъёма", norm_vswr_max: null } };
  const html = buildCoaxPassportHtml(passport([manual], { norm: { status: "undefined", reason: "у разъёма нет КСВ", vswr_max: null, band_mhz: null, basis: "ЭТК 716К.1.КБ2, ревизия 3" } }));
  expect(html).toContain("не определена — у разъёма нет КСВ");
  expect(html).toContain("вердикт назначен вручную: Нет КСВ у разъёма");
  expect(html).toContain("результат — Не годно");
});

it("a unit outside the 1-of-N sample refers to the batch sample and its verdicts", () => {
  const sample = { every: 50, units: [
    { position: 1, serial_number: "ПЗ-1-01", factory_number: "FRX.716К.1.КБ2.1", verdict: "pass", verdict_name: "Годно", max_vswr: 1.42 },
    { position: 51, serial_number: null, verdict: null, verdict_name: null, max_vswr: null },
  ] };
  const html = flat(buildCoaxPassportHtml(passport([], { control: { mode: "sample", every: 50 }, vswr_sample: sample })));
  expect(html).toContain("КСВН: контроль выборочный 1 из 50 — изделие в выборку не входило.");
  expect(html).toContain("<td>1</td><td>FRX.716К.1.КБ2.1</td><td>Годно</td><td>1,42</td>");
  expect(html).toContain("<td>51</td><td>не выдан</td><td>не измерено</td><td>—</td>");
  expect(html).not.toContain("ПЗ-");
  expect(html).toContain("<td>выборочный контроль 1 из 50</td>");
  const measured = buildCoaxPassportHtml(passport([check], { control: { mode: "sample", every: 50 }, vswr_sample: null }));
  expect(measured).not.toContain("в выборку не входило");
  expect(measured).toContain("Контроль КСВН партии — выборочный, 1 из 50.");
});

it("a customer norm prints as the acceptance norm with its basis", () => {
  const html = flat(buildCoaxPassportHtml(passport([check], { norm: {
    status: "ok", reason: "", vswr_max: 1.5, band_mhz: [700, 2700], source: "customer",
    basis: "ЭТК 716К.1.КБ2, ревизия 3; ТУ 16-505.123, п. 3.4",
    components: { status: "ok", reason: "", vswr_max: 2.06, band_mhz: [1, 6000] },
  } })));
  expect(html).toContain("не более 1,5 (норма заказчика)");
  expect(html).toContain("Норма КСВН: ЭТК 716К.1.КБ2, ревизия 3; ТУ 16-505.123, п. 3.4.");
  expect(html).toContain("0,7 – 2,7");
});

it("an answer without the certificate block (older server) still prints the parameters it has", () => {
  const html = flat(buildCoaxPassportHtml(passport([check], { certificate: undefined })));
  expect(html).toContain("<td>Разъём (сторона 1)</td><td>SMA-J 1,25</td>");
  expect(html).toContain("<td>Длина, м</td><td>1,5</td>");
  expect(html).toContain("Номер заказа</th><td>716К.1");
  expect(html).not.toContain("ПЗ-");
  expect(html).not.toMatch(/null|undefined|Invalid Date|NaN/);
});

// Ревью #1261: КБ до 26,5 ГГц, измеренная до предела стенда 18 ГГц (03.12.2026), — заметка в таблице «Измерено» и в приёмке.
it("states «выше 18 ГГц не проверяется — предел стенда» in the measured band and at the verdict", () => {
  const stand: PassportCheck = { ...check, measurement: { ...check.measurement!, band_mhz: [10, 18000],
    file_meta: { stand_top_mhz: 18000, stand_note: "Выше 18 ГГц не проверяется — предел стенда" } } };
  const html = buildCoaxPassportHtml(passport([stand], { norm: { ...passport().norm, band_mhz: [10, 26500] } }));
  expect(html.match(/выше 18 ГГц не проверяется — предел стенда/g)).toHaveLength(2);
  expect(html).toContain("результат — Годно (выше 18 ГГц не проверяется — предел стенда)");
  expect(buildCoaxPassportHtml(passport())).not.toContain("предел стенда");
});

// Ревью #1261, «1 из N»: изделие вне выборки — оговорку о пределе стенда несут образцы выборки.
it("an item outside the sample states the stand limit of the sampled units", () => {
  const note = "выше 18 ГГц не проверяется — предел стенда";
  const html = buildCoaxPassportHtml(passport([], { vswr_sample: { every: 3, units: [
    { position: 1, serial_number: "ПЗ-1-01", factory_number: "FRX.1", verdict: "pass", verdict_name: "Годно", max_vswr: 1.31, stand_note: note }] } }));
  expect(html).toContain(`изделие в выборку не входило; образцы — ${note}`);
});

// Своя сборка (ВАЦ, 17.12.2026): заводской № по выбору человека — в заголовке и строке «Заводской №»; без него — как было.
it("an own assembly prints its chosen factory number; without one — the passport number and a dash", () => {
  const own = (factory: string | null) => passport([check], {
    product: { ...passport().product, task_number: "", project: "", item: "", factory_number: factory, serial_number: null },
    adhoc: { number: "17.12.2026-A1B2C3", issued: null } });
  const named = buildCoaxPassportHtml(own("FRX.M.x.SMSF.1"));
  expect(named).toContain("Паспорт качества FRX.M.x.SMSF.1");
  expect(named).toMatch(/Заводской №<\/t[dh]>\s*<td[^>]*>FRX\.M\.x\.SMSF\.1</);
  expect(named).not.toContain("Номер заказа");
  const bare = buildCoaxPassportHtml(own(null));
  expect(bare).toContain("Паспорт качества 17.12.2026-A1B2C3");
  expect(bare).not.toContain("FRX.M.x.SMSF.1");
});

it("a preview of an own assembly's passport is marked «ПРОСМОТР»; the issued one is not", () => {
  const own = (preview: boolean) => buildCoaxPassportHtml(passport([check], { adhoc: { number: "17.12.2026-A1B2C3", issued: null, preview } }));
  expect(own(true)).toContain("ПРОСМОТР — паспорт не выдан");
  expect(own(false)).not.toContain("ПРОСМОТР");
});

it("an own assembly measured through an uncorrected adapter says so on the passport; a direct one does not", () => {
  const own = (note: string | null) => buildCoaxPassportHtml(passport([check], { adhoc: { number: "17.12.2026-A1B2C3", note } }));
  expect(own("без поправки на переход ВО.047")).toContain("Измерено без поправки на переход ВО.047: его отражение входит в результат.");
  expect(own(null)).not.toContain("без поправки");
});

it("prints nothing when the server does not issue the passport, and says why in the server's words", () => {
  const refused = (over: Partial<CableAssemblyPassport>) => passport([check], { passport_available: false, ...over });
  expect(passportRefusal(refused({ withheld: "нужен новый замер после доработки" }))).toBe("нужен новый замер после доработки");
  expect(passportRefusal(refused({ archived: { reason: "Паспорт не выдаётся: изделие не принято ОТК" } }))).toBe("Паспорт не выдаётся: изделие не принято ОТК");
  const plain = "Паспорт не выдаётся: ОТК ещё не приняло изделие или нет действующего годного замера";
  expect(passportRefusal(refused({}))).toBe(plain);
  expect(passportRefusal(refused({ withheld: [], archived: null }))).toBe(plain);   // паспорт на партию: список, не слова
  const frames = document.querySelectorAll("iframe").length;
  expect(() => printCoaxPassport(refused({ withheld: "нужен новый замер после доработки" }))).toThrow("нужен новый замер после доработки");
  expect(document.querySelectorAll("iframe")).toHaveLength(frames);
  expect(passportRefusal(passport([check], { passport_available: true }))).toBe("");
  expect(passportRefusal(passport())).toBe(plain);   // ответ без признака: паспорт на догадке не печатаем
  expect(() => printCoaxPassport(passport())).toThrow(plain);
});
