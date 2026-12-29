/*
 * Шаг «Проверка» генератора ЭТК (аудит 09.12, очередь 9): всё, что генератор не решил сам или что выглядит неверно, —
 * одним списком на одном экране, у каждой строки своё действие. Блокирующее (форма не собирается, сервер отказал)
 * держит выпуск, пока его не исправят; предупреждение выпуск не держит (владелец: на время испытаний количества
 * предупреждают, жёсткие пределы остаются жёсткими) — его исправляют или принимают как есть с причиной.
 *
 * Здесь только данные: что проверить и куда вести исправление (`target`). Кнопки вешает генератор.
 */

import { ETK_NOT_SET } from "./etkDraw";
import { etkOperationTitle } from "./etkOpHead";
import type { WiringGaps } from "./tcGenLogic";
import TERMINAL_NORM from "./terminalNormWarnings.json";

/** Слова предупреждений сервера о норме терминала — общие с ЭТК-сборщиком (контрактный тест бэкенда читает этот JSON). */
const NO_NORM = new RegExp(TERMINAL_NORM.missing);
const NO_NORM_ART = new RegExp(`${TERMINAL_NORM.missing}\\s+(.+?)\\s+для\\s`);
const CALCULATED_NORM = new RegExp(`^${TERMINAL_NORM.calculated}\\s+.+\\s${TERMINAL_NORM.calculatedMark}`);
const CALCULATED_ART = new RegExp(`${TERMINAL_NORM.calculated}\\s+(.+?)\\s+для\\s`);
const SUMMED_NORM = new RegExp(`^${TERMINAL_NORM.calculated}\\s+.+\\s${TERMINAL_NORM.summedMark}`);

export type CheckLevel = "block" | "warn";

/** Куда ведёт «Исправить…»: поле формы по подписи, распиновка разъёма, карточка или норма операции «Итога»,
 *  строка состава, вкладка ручной сборки, схема ПФ, свежая ЭТК с сервера. */
export type CheckTarget =
  | { kind: "field"; label: string }
  | { kind: "pinout"; id: string }
  | { kind: "card"; label: string }
  | { kind: "time"; label: string }
  | { kind: "kitRemove"; art: string }
  | { kind: "manualTab" }
  | { kind: "route" }
  | { kind: "form" }
  | { kind: "reload" }
  /** Терминал в «Базе данных» → «Терминалы» в новой вкладке (поиск по артикулу). */
  | { kind: "terminal"; art: string };

export interface CheckItem {
  /** Ключ строки: по нему помнится «Принять как есть» (текст без лишних пробелов). */
  id: string;
  level: CheckLevel;
  title: string;
  text: string;
  target?: CheckTarget;
  /** Подпись кнопки исправления; без неё — «Исправить…». */
  fixLabel?: string;
  /** Где это правится, когда в форме поля нет (справочник). */
  where?: string;
  /** Предупреждение, которое причиной не снимается (сервер: «принятием не снимается», G4 — способ оплёток): выпуск закрыт,
   *  пока его не исправят; черновик сохраняется. */
  noAccept?: boolean;
  /** Проверка только экрана генератора (провод вне диапазона контакта, операция без карточки, прочие предупреждения
   *  формы): текст, которым она пишется в `document.warnings` собранной ЭТК — лист и `/issue` требуют то же решение
   *  (обход 21.12, TC-01). */
  stored?: string;
}

/** Метка сборщика ЭТК (etk_builder.NOT_ACCEPTABLE): такое предупреждение сервер не снимает принятием. */
export const NOT_ACCEPTABLE = "принятием не снимается";
export const isNotAcceptable = (text: string) => text.includes(NOT_ACCEPTABLE);

/** Операция, которую генератор не кладёт в ЭТК — у неё нет карточки (обход 21.12): принять как есть нельзя, ЭТК потеряла бы
 *  операцию целиком. Текст пишется в ЭТК как есть (`formWarnings`), с меткой «принятием не снимается» — сервер её не снимает. */
export const OP_WITHOUT_CARD = "Операция без карточки";
export const opWithoutCardWarning = (label: string) =>
  `${OP_WITHOUT_CARD}: «${label}» не войдёт в ЭТК — заведите карточку операции (${NOT_ACCEPTABLE})`;
const OP_WITHOUT_CARD_TEXT = new RegExp(`^${OP_WITHOUT_CARD}:\\s*(.+?)\\s*\\(${NOT_ACCEPTABLE}\\)\\s*$`);

/** Провод схемы, который никуда не идёт, и двойной обжим с одним проводом (обход 26.12, PRJ-03): предупреждения — выпуск ждёт исправления или принятия с причиной. Текст пишется в ЭТК
 *  (`formWarnings`), чтобы и лист не выпустил её молча; начало текста — название строки. */
const NOT_CONNECTED = ["Провод не подключён", "Провода не подключены"];
const WITH_ONE_WIRE = "с одним проводом";
const WIRING_TEXT = new RegExp(`^(${NOT_CONNECTED.join("|")}|(?:Двойной|Групповой) обжим(?: по \\d+)? ${WITH_ONE_WIRE}):\\s*(.+)$`);
/** Сервер хранит до 1000 знаков предупреждения: длинный перечень — с «ещё N». */
const listed = (items: Array<string | number>, max = 8) => (items.length > max ? `${items.slice(0, max).join(", ")} и ещё ${items.length - max}` : items.join(", "));

/** Предупреждения о разводке (`Gen.wiringGaps_`) — готовым текстом и с разъёмом, к которому вести. `firstEnd` — разъём для провода без контакта. */
export function wiringWarnings(gaps: WiringGaps, firstEnd?: string): Array<{ text: string; id?: string }> {
  const count = gaps.loose.reduce((sum, row) => sum + row.nums.length, 0);
  const rows = gaps.loose.slice(0, 6).map((row) => `№ ${listed(row.nums)}${row.name ? ` ${row.name.slice(0, 60)}` : ""}`);
  if (gaps.loose.length > rows.length) rows.push(`и ещё строк «Кабели»: ${gaps.loose.length - rows.length}`);
  return [
    ...(count ? [{ text: checkId(`${NOT_CONNECTED[count > 1 ? 1 : 0]}: ${rows.join("; ")} — на схеме нет контакта ни на одном разъёме`), ...(firstEnd ? { id: firstEnd } : {}) }] : []),
    ...gaps.singles.map((end) => {
      const title = `${end.per > 2 ? `Групповой обжим по ${end.per}` : "Двойной обжим"} ${WITH_ONE_WIRE}`;
      // Два провода только в части контактов: отметка на весь разъём лишняя — двойным отмечают сам контакт на схеме (так — только по два).
      const mark = end.paired && end.per === 2 ? ` или отметьте двойным только ${end.paired > 1 ? "нужные контакты" : "нужный контакт"} на схеме` : "";
      const where = `${end.end}${end.conn ? ` (${end.conn.slice(0, 60)})` : ""}`;
      return { id: end.epId, text: checkId(`${title}: ${end.contacts.length
        ? `${where}, ${end.contacts.length > 1 ? "контакты" : "контакт"} ${listed(end.contacts)} — подключите второй провод${mark ? "," : " или"} снимите ${end.per > 2 ? "групповой" : "двойной"} обжим${mark}`
        : `${where} — проводов ${end.wires}, по ${end.per} в терминал: в одном терминале останется один провод`}`) };
    }),
  ];
}

/** Терминала нет в БД.ТЕР, а похожий есть (координатор 29.12.2026): значений от похожего форма не берёт — «НШВ 2.5-16» не «НШВ 25-16», — и говорит, что исправить. */
const NO_TERMINAL = "Терминала нет в БД.ТЕР";
const NO_TERMINAL_TEXT = /^«.+» нет в БД\.ТЕР, похож(?:е на «.+»|их строк несколько) — исправьте артикул$/;
const SEVERAL_ROWS = "Несколько строк терминала в БД.ТЕР";
const SEVERAL_ROWS_TEXT = /^«.+»: в БД\.ТЕР один и тот же артикул записан несколькими строками: «.+» — оставьте одну действующую$/;
/** Под ключом артикула — действующие строки разных артикулов: одни слова для строки «Проверки», листа ЭТК и «Записать в БД».
 *  «Открыть терминал…» ищет первый из них: поиск справочника (searchText.ts) тире, букву-двойника и знак дроби не различает и показывает все строки. */
export const severalRowsText = (asked: string, several: string[]) =>
  checkId(`«${asked}»: в БД.ТЕР один и тот же артикул записан несколькими строками: ${several.slice(0, 6).map((own) => `«${own}»`).join(", ")}${several.length > 6 ? ` и ещё ${several.length - 6}, последняя «${several[several.length - 1]}»` : ""} — оставьте одну действующую`);
export function terminalWarnings(rows: Array<{ key?: string; asked: string; like: string[]; several?: string[] }>): Array<{ text: string; label?: string; art?: string }> {
  return rows.map(({ key, asked, like, several }) => (several?.length ? { text: severalRowsText(asked, several), art: several[0] }
    : { text: checkId(`«${asked}» нет в БД.ТЕР, ${like.length === 1 ? `похоже на «${like[0]}»` : "похожих строк несколько"} — исправьте артикул`), ...(key ? { label: `Терминал ${key}` } : {}) }));
}
function terminalItem(text: string, label?: string, art?: string): CheckItem | null {
  const own = checkId(text);
  if (SEVERAL_ROWS_TEXT.test(own)) return { id: own, level: "warn", title: SEVERAL_ROWS, text: `${own}.`, stored: own, ...(art ? { target: { kind: "terminal", art } as CheckTarget, fixLabel: "Открыть терминал…" } : {}) };
  return NO_TERMINAL_TEXT.test(own) ? { id: own, level: "warn", title: NO_TERMINAL, text: `${own}.`, stored: own, ...(label ? { target: { kind: "field", label } as CheckTarget, fixLabel: "К форме" } : {}) } : null;
}

/** Строка о разводке по её тексту — в «Проверке» и на листе ЭТК одинаково; номер провода («1.2») — не десятичная дробь. */
function wiringItem(text: string, id?: string): CheckItem | null {
  const found = WIRING_TEXT.exec(checkId(text));
  return found && { id: checkId(text), level: "warn", title: found[1], text: `${found[2]}.`, stored: checkId(text), ...(id ? { target: { kind: "pinout", id } as CheckTarget, fixLabel: "К распиновке" } : {}) };
}

/** Принятое как есть: ключ строки → причина (пишется в снимок формы сборки). */
export type Accepted = Record<string, string>;

export interface CheckInput {
  topology?: string[];
  /** `label` — подпись поля (по ней оно находится), `text` — как назвать поле человеку (Gen.fieldText_); нет — подпись. */
  numbers?: Array<{ label: string; error: string; text?: string }>;
  formError?: { text: string; field?: string } | null;
  routeProblem?: string;
  manualProblem?: string;
  /** Сервер не собрал ЭТК из формы (предпросмотр) или отказал при сохранении/выпуске. */
  serverError?: string;
  /** Отказ «ЭТК изменилась после того, как вы открыли форму» — ведёт к свежей ЭТК. */
  conflict?: string;
  pinout?: Array<{ id: string; key: string; conn: string }>;
  /** Провода без контакта и двойной обжим с одним проводом (`wiringWarnings`). */
  wiring?: Array<{ text: string; id?: string }>;
  /** Терминалы, которых нет в БД.ТЕР, хотя похожие есть, и те, под чьим ключом строк несколько (`terminalWarnings`). */
  terminals?: Array<{ text: string; label?: string; art?: string }>;
  unusedKit?: string[];
  canRemoveKit?: boolean;
  warnings?: string[];
  /** Карта собрана «Ручной сборкой», а собирается по вкладке: ручной список операций не сохранится. */
  savedManualTab?: string;
  opsWithoutCard?: Array<{ label: string; number: number }>;
  /** ЭТК, которую сервер собрал из формы без записи. */
  preview?: { warnings: string[]; operations: Array<Record<string, unknown>>; hasRoute: boolean } | null;
  /** Метки операций «Итога» — поле нормы времени ищется по названию операции. */
  opLabels?: string[];
}

export const checkId = (text: string) => text.replace(/\s+/g, " ").trim();
/** Без маркера списка; десятичная точка числа — запятой («0.5 мм²» → «0,5 мм²»), артикул («P0.6») — как есть. */
export const clean = (text: string) => checkId(text.replace(/^[•·\-\s]+/, "").replace(/(^|[\s(–—])(\d+)\.(\d+)(?=[\s)–—,;:]|$)/g, "$1$2,$3"));

/** Предупреждения формы: провод вне диапазона контакта ведёт к полю «Терминал А1». */
function formWarning(text: string): CheckItem {
  const shown = clean(text);
  // «… вне диапазона терминала A «…»» — сторона латиницей (A/B), по правилам 7 — «А» / «Б»; поле формы подписано ключом конца —
  // «Терминал А1», «Терминал В1» (ключ от правил не зависит).
  const terminal = /вне диапазона терминала\s+([АБВAB])(\d*)\s/.exec(shown);
  if (terminal) {
    const side = terminal[1] === "A" ? "А" : terminal[1] === "B" ? "В" : terminal[1];
    return { id: checkId(text), level: "warn", title: "Провод не подходит к контакту", text: shown.replace(/терминала\s+[AB](\d*)\s/, (_all, n: string) => `терминала ${side}${n} `),
      target: { kind: "field", label: `Терминал ${side === "Б" ? "В" : side}${terminal[2] || "1"}` }, fixLabel: "Сменить контакт…", stored: checkId(text) };
  }
  return { id: checkId(text), level: "warn", title: "Предупреждение формы", text: shown, target: { kind: "form" }, fixLabel: "К форме", stored: checkId(text) };
}

/** Предупреждения собранной сервером ЭТК: «Операция 4 (Опрессовка …): не задана норма времени» → поле нормы. */
function serverWarning(text: string, labels: string[]): CheckItem {
  let shown = clean(text);
  const raw = /^Операция\s+(\d+)\s+\((.+?)\):\s*(.+)$/.exec(shown);
  // Сервер называет операцию кодом карточки («PRS_TERMINAL_auto») — на экране её название из «Итога» по номеру.
  if (raw && /^[A-Za-z0-9_+.,\-]+$/.test(raw[2]) && labels[Number(raw[1]) - 1]) shown = `Операция ${raw[1]} (${labels[Number(raw[1]) - 1]}): ${raw[3]}`;
  const op = /^Операция\s+(\d+)\s+\((.+?)\):\s*(.+)$/.exec(shown);
  const label = op ? labels.find((item) => item === op[2] || op[2].includes(item) || item.includes(op[2])) : undefined;
  const withoutCard = OP_WITHOUT_CARD_TEXT.exec(checkId(text));
  if (withoutCard) {
    return { id: checkId(text), level: "warn", noAccept: true, title: OP_WITHOUT_CARD, text: `${withoutCard[1]}. Принять как есть нельзя.`,
      target: { kind: "form" }, fixLabel: "К форме" };
  }
  if (op && /нет карточки/.test(op[3])) {
    // Операция без карточки в ЭТК (L07: у карт новой редакции сервер пишет «принятием не снимается») — шагов у монтажника нет.
    const hard = isNotAcceptable(text);
    const what = op[3].replace(/\s*—\s*заведите карточку операции\s*\(принятием не снимается\)\s*$/, "");
    return { id: checkId(text), level: "warn", title: "Нет карточки операции", text: `Операция ${op[1]} «${op[2]}»: ${what}${hard ? " — заведите карточку операции. Принять как есть нельзя" : ""}.`,
      ...(hard ? { noAccept: true } : {}),
      ...(label ? { target: { kind: "card", label } as CheckTarget, fixLabel: "Выбрать карточку…" } : {}) };
  }
  if (isNotAcceptable(text)) {
    // Способ присоединения оплёток (G4): выбирают у разъёма, принять как есть нельзя — сервер такую ЭТК не выпускает.
    return { id: checkId(text), level: "warn", noAccept: true, title: "Способ присоединения оплёток не задан",
      text: `${shown.replace(/\s*\(принятием не снимается\)\s*$/, "")}. Принять как есть нельзя.`, target: { kind: "form" }, fixLabel: "К разъёму" };
  }
  if (op && /не задана норма времени/.test(op[3])) {
    return { id: checkId(text), level: "warn", title: "Нет нормы времени", text: `Операция ${op[1]} «${op[2]}» — в ЭТК время будет «не задано».`,
      ...(label ? { target: { kind: "time", label } as CheckTarget, fixLabel: "Задать время…" } : { where: "норма — в «Шаблонах техкарт» → «Операции»" }) };
  }
  if (op && /не заполнен ход операции/.test(op[3])) {
    return { id: checkId(text), level: "warn", title: "Пустой ход операции", text: `Операция ${op[1]} «${op[2]}»: монтажник не увидит шагов.`,
      where: "ход операции — в «Шаблонах техкарт» → «Операции»" };
  }
  if (op && NO_NORM.test(op[3])) {
    // Как печатает ЭТК (etkDraw.ts, ETK_NOT_SET): нормы нет в БД.ТЕР — «не задано».
    // Артикул — из текста сервера как есть (без замены десятичной точки).
    const art = NO_NORM_ART.exec(text)?.[1]?.trim();
    return { id: checkId(text), level: "warn", title: "Нет нормы обжима", text: `Операция ${op[1]} «${op[2]}»: ${op[3]} — в ЭТК высота обжима будет «${ETK_NOT_SET}».`,
      where: "нормы — в «Базе данных» → «Терминалы»",
      ...(art ? { target: { kind: "terminal", art } as CheckTarget, fixLabel: "Открыть терминал…" } : {}) };
  }
  const summed = !!op && SUMMED_NORM.test(op[3]);
  if (op && (summed || CALCULATED_NORM.test(op[3]))) {
    // Провод толще таблицы производителя (владелец 10.12.2026) или несколько проводов в контакте без своей записи: число в ЭТК есть — сервер говорит, откуда; «не задано» нет.
    const art = CALCULATED_ART.exec(text)?.[1]?.trim();
    return { id: checkId(text), level: "warn", title: summed ? "Норма обжима по сумме сечений" : "Норма обжима расчётная", text: `Операция ${op[1]} «${op[2]}»: ${op[3]}.`,
      where: "нормы — в «Базе данных» → «Терминалы»",
      ...(art ? { target: { kind: "terminal", art } as CheckTarget, fixLabel: "Открыть терминал…" } : {}) };
  }
  return { id: checkId(text), level: "warn", title: "Предупреждение сборки", text: shown };
}

const KVT = /производитель по умолчанию — КВТ\s*([^;—"\\]*)/;

/** Термоусадка без читаемого производителя: взята КВТ того же типа и размера (владелец 17.11) — сказать прямо. */
function kvtDefaults(operations: Array<Record<string, unknown>>): CheckItem[] {
  const found = new Map<string, string[]>();
  operations.forEach((op, index) => {
    const hit = KVT.exec(JSON.stringify(op));
    if (!hit) return;
    const series = hit[1].trim() || "КВТ";
    const name = String(op.label ?? op.name ?? op.code ?? "").replace(/^[A-Z0-9_+.()-]+\s*\|\s*/, "").trim();
    found.set(series, [...(found.get(series) || []), `${op.position ?? index + 1}${name ? ` «${name}»` : ""}`]);
  });
  return [...found.entries()].map(([series, ops]) => ({
    id: checkId(`КВТ по умолчанию: ${series}`), level: "warn" as const, title: "Термоусадка без производителя — взята КВТ",
    text: `${series} — по умолчанию, в составе производитель не читается. Операции: ${ops.join(", ")}.`,
    where: "производителя трубки — в составе КБ",
  }));
}

/** Строка состава «SXH-001T-P0.6 × 8 — контакт» → артикул. */
export const kitArt = (line: string) => line.split(" — ")[0].split(" × ")[0].trim();

/** Всё, что показывает шаг «Проверка», в порядке: блокирующее сверху, потом предупреждения формы, потом сервера. */
export function collectChecks(input: CheckInput): CheckItem[] {
  const items: CheckItem[] = [];
  const block = (id: string, title: string, text: string, target?: CheckTarget, fixLabel?: string) =>
    items.push({ id: checkId(id), level: "block", title, text: clean(text), ...(target ? { target } : {}), ...(fixLabel ? { fixLabel } : {}) });
  if (input.conflict) block(input.conflict, "ЭТК изменили, пока вы проверяли", input.conflict, { kind: "reload" }, "Открыть свежую ЭТК");
  (input.topology || []).forEach((text) => block(text, "Схема жгута не сходится", text, { kind: "form" }, "К форме"));
  const numbers = input.numbers || [];
  numbers.forEach((item) => block(`число:${item.label}`, "Неверное число", `Поле «${item.text ?? item.label}»: ${item.error}.`, { kind: "field", label: item.label }, "К полю"));
  const numberText = new Set(numbers.map((item) => checkId(`Поле «${item.text ?? item.label}»: ${item.error}.`)));
  if (input.formError && !numberText.has(checkId(input.formError.text)) && !(input.topology || []).length) {
    block(input.formError.text, "Форма не собирается", input.formError.text,
      input.formError.field ? { kind: "field", label: input.formError.field } : { kind: "form" }, input.formError.field ? undefined : "К форме");
  }
  if (input.manualProblem) block(input.manualProblem, "Ручная сборка не готова", input.manualProblem, { kind: "form" }, "К форме");
  if (input.routeProblem) block(input.routeProblem, "Схема ПФ не подходит", input.routeProblem, { kind: "route" }, "К схеме ПФ");
  if (input.serverError) block(input.serverError, "Сервер не собрал ЭТК", input.serverError, { kind: "form" }, "К форме");

  const pinout = input.pinout || [];
  if (pinout.length) {
    items.push({ id: checkId(`Распиновка не проверена: ${pinout.map((end) => end.key).join(", ")}`), level: "warn",
      title: "Распиновка не проверена", text: `${pinout.map((end) => `${end.key}${end.conn ? ` ${end.conn}` : ""}`).join(", ")} — проверьте контакты на схеме, даже если порядок прямой.`,
      target: { kind: "pinout", id: pinout[0].id }, fixLabel: "Проверить распиновку" });
  }
  (input.wiring || []).forEach((row) => { const item = wiringItem(row.text, row.id); if (item) items.push(item); });
  (input.terminals || []).forEach((row) => { const item = terminalItem(row.text, row.label, row.art); if (item) items.push(item); });
  (input.unusedKit || []).forEach((line) => items.push({
    id: checkId(`Состав вне операций: ${line}`), level: "warn", title: "Состав не вошёл в операции",
    text: `${line} — монтажник его не получит.`,
    ...(input.canRemoveKit ? { target: { kind: "kitRemove", art: kitArt(line) } as CheckTarget, fixLabel: "Убрать из состава" } : { where: "контакт — в поле «Терминал» разъёма, провод — в «Кабелях»" }),
  }));
  // Операция без карточки выпадает из ЭТК целиком — принять как есть нельзя (обход 21.12); черновик сохраняется.
  (input.opsWithoutCard || []).forEach((op) => items.push({
    id: checkId(`Без карточки: ${op.label}`), level: "warn", noAccept: true, title: OP_WITHOUT_CARD,
    text: `${op.number} «${op.label}» не войдёт в ЭТК — заведите карточку операции. Принять как есть нельзя.`,
    target: { kind: "card", label: op.label }, fixLabel: "Выбрать карточку…", stored: checkId(opWithoutCardWarning(op.label)),
  }));
  if (input.savedManualTab) {
    items.push({ id: checkId(`Ручная сборка → ${input.savedManualTab}`), level: "warn", title: "ЭТК была ручной сборкой",
      text: `Сборка по вкладке «${input.savedManualTab}» заменит ручной список операций.`, target: { kind: "manualTab" }, fixLabel: "Вернуться к ручной сборке" });
  }
  const seen = new Set(items.map((item) => item.id));
  for (const text of input.warnings || []) {
    const item = formWarning(text);
    if (!seen.has(item.id)) { seen.add(item.id); items.push(item); }
  }
  if (input.preview) {
    const shownForm = new Set((input.warnings || []).map(clean));
    // Проверки экрана, которые сборка записала в ЭТК (`stored`), — уже строки выше.
    const storedForm = new Set(items.flatMap((item) => (item.stored ? [item.stored] : [])));
    for (const text of input.preview.warnings) {
      // «Состав КБ не вошёл…» сервер пишет только для принятого «без них»; строки состава уже выше.
      if (/^Состав КБ не вошёл/.test(text) || shownForm.has(clean(text)) || storedForm.has(checkId(text))) continue;
      const item = serverWarning(text, input.opLabels || []);
      if (!seen.has(item.id)) { seen.add(item.id); items.push(item); }
    }
    for (const item of kvtDefaults(input.preview.operations)) if (!seen.has(item.id)) { seen.add(item.id); items.push(item); }
    if (!input.preview.hasRoute && input.preview.operations.length) {
      items.push({ id: "Нет схемы ПФ", level: "warn", title: "Нет схемы ПФ", text: "Собранная ЭТК без схемы полуфабрикатов — задания разобьются по операциям.", target: { kind: "route" }, fixLabel: "К схеме ПФ" });
    }
  }
  return items;
}

export const blockingCount = (items: CheckItem[]) => items.filter((item) => item.level === "block").length;

/** «Осталось N»: блокирующие и непринятые предупреждения. */
export const openCount = (items: CheckItem[], accepted: Accepted) =>
  items.filter((item) => item.level === "block" || item.noAccept || !accepted[item.id]).length;

/** Принятое как есть, как его хранит ЭТК (`document.accepted_warnings`): кто и когда — ставит сервер. `form` — не
 *  принятое, а проверка экрана генератора, которую сборка пишет в ЭТК (`key` — её текст, `reason` пустой): хозяин
 *  генератора (`GeneratorPane`) кладёт такие в конфиг сборки (`formWarnings`), на сервер принятым они не уходят. */
export type AcceptedEntry = { key: string; text: string; reason: string; form?: true };
export type AcceptedStamp = { text: string; reason: string; by: string; at: string };

/** Принятое из собранной ЭТК: ключ → причина и ключ → кто и когда — «Проверка» открывается с ним. */
export function acceptedFromDocument(document: unknown): { accepted: Accepted; stamps: Record<string, AcceptedStamp> } {
  const raw = document && typeof document === "object" ? (document as Record<string, unknown>).accepted_warnings : null;
  const accepted: Accepted = {};
  const stamps: Record<string, AcceptedStamp> = {};
  for (const item of Array.isArray(raw) ? raw : []) {
    if (!item || typeof item !== "object") continue;
    const row = item as Record<string, unknown>;
    const key = checkId(String(row.key ?? ""));
    const reason = String(row.reason ?? "").trim();
    if (!key || !reason) continue;
    accepted[key] = reason;
    stamps[key] = { text: String(row.text ?? key), reason, by: String(row.by ?? ""), at: String(row.at ?? "") };
  }
  return { accepted, stamps };
}

/** Что уходит на сервер как принятое: принятые строки, которые сейчас есть в «Проверке» или среди предупреждений сервера
 *  (принятое по исчезнувшему предупреждению не уходит — вернётся предупреждение, оно снова откроется), и ключи
 *  предупреждений сервера, показанных на экране другой строкой: предупреждение формы с тем же текстом;
 *  «Состав КБ не вошёл…» — строками состава (принято, когда приняты все они). */
export function acceptedEntries(accepted: Accepted, items: CheckItem[] = [], serverWarnings: string[] = []): AcceptedEntry[] {
  const byId = new Map(items.map((item) => [item.id, item]));
  const server = new Set(serverWarnings.map(checkId));
  const out = new Map<string, AcceptedEntry>();
  for (const [key, reason] of Object.entries(accepted)) {
    if (!reason.trim()) continue;
    const item = byId.get(key);
    if ((!item && !server.has(key)) || item?.noAccept || isNotAcceptable(key)) continue;
    out.set(key, { key, text: item ? `${item.title}. ${item.text}` : key, reason: reason.trim() });
  }
  const kit = items.filter((item) => item.level === "warn" && item.id.startsWith("Состав вне операций:"));
  for (const text of serverWarnings) {
    const key = checkId(text);
    if (!key || out.has(key)) continue;
    let reason = "";
    if (/^Состав КБ не вошёл/.test(key)) {
      if (kit.length && kit.every((item) => accepted[item.id])) reason = [...new Set(kit.map((item) => accepted[item.id].trim()))].join("; ");
    } else {
      const twin = isNotAcceptable(key) ? undefined : items.find((item) => item.level === "warn" && !item.noAccept && accepted[item.id] && clean(item.id) === clean(key));
      if (twin) reason = accepted[twin.id].trim();
    }
    if (reason) out.set(key, { key, text: key, reason });
  }
  const form = new Map<string, AcceptedEntry>();
  for (const item of items) {
    if (item.level === "warn" && item.stored && !form.has(item.stored)) form.set(item.stored, { key: item.stored, text: `${item.title}. ${item.text}`, reason: "", form: true });
  }
  return [...out.values(), ...form.values()];
}

/** Конфиг сборки и принятое из списка генератора: проверки экрана (`form`) — в конфиг под `formWarnings` (сервер пишет их в
 *  `document.warnings`, автоматическая пересборка берёт их из сохранённого ввода), принятое — отдельно. Без проверок экрана
 *  конфиг не меняется. */
export const FORM_WARNINGS_KEY = "formWarnings";
/** Редакция слов листа (сервер `etk_builder.WORDING_KEY`): 1 — отступ трубки на ствол «0» читается «вплотную к разъёмам». Сборка
 *  из генератора шлёт её всегда; у карт, собранных раньше, её нет — их слова не меняются. */
export const ETK_WORDING_KEY = "etkWording";
export const ETK_WORDING = 1;
export const withEtkWording = (config: Record<string, unknown>) => ({ ...config, [ETK_WORDING_KEY]: ETK_WORDING });
export function splitFormWarnings(config: Record<string, unknown>, entries?: AcceptedEntry[]): { config: Record<string, unknown>; accepted?: AcceptedEntry[] } {
  if (!entries) return { config };
  const form = entries.filter((entry) => entry.form).map((entry) => entry.key);
  const accepted = entries.filter((entry) => !entry.form);
  return { config: form.length ? { ...config, [FORM_WARNINGS_KEY]: form } : config, accepted };
}

/** Предупреждения сборки в записанной ЭТК, которые никто не исправил и не принял (`document.warnings` без
 *  `accepted_warnings`, то же правило, что у сервера `open_warnings`): строками, как в «Проверке». */
export function openDocumentWarnings(document: unknown): CheckItem[] {
  const doc = document && typeof document === "object" ? document as Record<string, unknown> : {};
  const { accepted } = acceptedFromDocument(doc);
  // Операция — тем же названием, что на листе («Опрессовка терминалов А1»), не кодом и не заголовком карточки (TC-18).
  const labels = (Array.isArray(doc.operations) ? doc.operations : []).map((op) => {
    const row = op && typeof op === "object" ? op as Record<string, unknown> : {};
    return etkOperationTitle(row, doc);
  });
  const seen = new Set<string>();
  const items: CheckItem[] = [];
  for (const raw of Array.isArray(doc.warnings) ? doc.warnings : []) {
    const text = String(raw ?? "").trim();
    const key = checkId(text);
    if (!key || seen.has(key)) continue;
    seen.add(key);
    // Проверка экрана генератора, записанная в ЭТК (провод вне диапазона контакта) — так же, как в «Проверке».
    const item = wiringItem(text) ?? terminalItem(text) ?? (/вне диапазона терминала/.test(text) ? formWarning(text) : serverWarning(text, labels));
    // Неснимаемое принятием — открыто, даже если в ЭТК записано «принято» (сервер его так же не снимает).
    if (accepted[key] && !item.noAccept) continue;
    items.push({ id: key, level: "warn", title: item.title, text: item.text, ...(item.noAccept ? { noAccept: true } : {}) });
  }
  return items;
}

/** «Выпуск закрыт: …» листа ЭТК — открытое предупреждение, которое причиной не снимается; нет такого — пусто. */
export function issueStopText(items: CheckItem[]): string {
  const stops = items.filter((item) => item.noAccept);
  if (!stops.length) return "";
  const BRAIDS = "Способ присоединения оплёток не задан";
  const braids = stops.some((item) => item.title === BRAIDS);
  const cards = stops.filter((item) => item.title !== BRAIDS).map((item) => item.text.replace(/\.\s*Принять как есть нельзя\.$/, ""));
  return `Выпуск закрыт: ${[...cards, ...(braids ? ["не задан способ присоединения оплёток к контактам — выберите его в генераторе"] : [])].join("; ")}`;
}

/** Что изменится в выданной ЭТК (сервер, предпросмотр): [{label, field, old, new}]. */
export type PreviewChange = { operation_key?: string; label: string; field: string; old: string; new: string };
