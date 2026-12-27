/* Русские подписи справочников «База данных» (аудит дизайна 10.10, БД-1, БД-5).
   Заголовки приходят с листов SUPPLYMAP как есть — с переносами строк, опечатками и английскими словами
   («Product Name», «Series», «DATASHEET», «N»). Бэкенд их не меняет, поэтому подпись и значение приводятся здесь,
   только для показа: в форме правки и в выгрузке поле остаётся под своим ключом. */

/** Заголовок листа без переносов, двойных пробелов и пробела перед запятой. */
// Headers are a few dozen strings read for every cell of a list (a value, a hint, a sort): each is cleaned once.
const CLEAN = new Map<string, string>();
const LABEL = new Map<string, string>();
const KEY = new Map<string, string>();

export function cleanHeader(header: string): string {
  const raw = String(header ?? "");
  let clean = CLEAN.get(raw);
  if (clean === undefined) { clean = raw.replace(/\s+/g, " ").replace(/\s+,/g, ",").trim(); CLEAN.set(raw, clean); }
  return clean;
}

/** `cleanHeader` in lower case — the key headers are compared by. */
export function headerKey(header: string): string {
  const raw = String(header ?? "");
  let key = KEY.get(raw);
  if (key === undefined) { key = cleanHeader(raw).toLocaleLowerCase("ru-RU"); KEY.set(raw, key); }
  return key;
}

// Целые заголовки, которые нельзя починить общей заменой (ключ — после `cleanHeader`, без регистра).
const HEADERS: Record<string, string> = {
  "product name": "Наименование",
  "series": "Серия",
  "наменование": "Наименование",
  "cрок окупаемости, мес.": "Срок окупаемости, мес.",
  "максисмальная сила тока, а": "Макс. ток, А",
  "шаг разьема": "Шаг разъёма, мм",
  "шаг разъема": "Шаг разъёма, мм",
  "ссылка на datasheet на сайте производителя": "Даташит на сайте производителя",
  "ссылка на datasheet": "Ссылка на даташит",
  // БД.ОБ, «Экономика» карточки станка: заголовок листа «Потребление,вват/ч» (опечатка; столбец — мощность станка)
  "потребление,вват/ч": "Потребление, Вт",
};
// Копия этих подписей для сервера — `backend/app/modules/references/domain.py` (FIELD_TITLES, HEADER_TITLES): «+ Столбец»
// сравнивает новое имя с подписями, а отказ называет поле так, как его показывает окно записи. Тест держит их равными.

/** Слова внутри заголовка: единицы и латиница листа → русские. */
const WORDS: Array<[RegExp, string]> = [
  [/\(REEL\)/i, "(катушка)"],
  [/\(BAG\)/i, "(пакет)"],
  [/\bDATASHEET\b/i, "даташит"],
  [/, N$/, ", Н"],
  [/разьем/gi, "разъём"],
  [/разъема/gi, "разъёма"],
];

/** Заголовок листа по-русски, как его пишет файл «Скачать для правки». */
function sheetLabel(header: string): string {
  const clean = cleanHeader(header);
  return HEADERS[headerKey(header)] ?? WORDS.reduce((text, [pattern, to]) => text.replace(pattern, to), clean);
}

/** Подпись колонки справочника: русская, без переносов строк; сечение — «мм²», как по всей ERP (лист пишет «мм2»). */
export function headerLabel(header: string): string {
  const raw = String(header ?? "");
  let label = LABEL.get(raw);
  if (label === undefined) {
    label = sheetLabel(raw).replace(/мм2(?![0-9])/g, "мм²");
    LABEL.set(raw, label);
  }
  return label;
}

// Значения «Тип контакта» на листе БД.ТЕР — по-английски; на экране — как говорит цех.
const CONTACT_SEX: Array<[RegExp, string]> = [
  [/^male\s*\(tab\)$/i, "штырь (плоский)"],
  [/^female(\s*\(socket\))?$/i, "гнездо"],
  [/^male(\s*\(pin\))?$/i, "штырь"],
];

// «Цар» на листе БД.ОБ вперемешку с «ЦАР»: площадки пишутся заглавными, как в остальном ERP.
const SITES: Record<string, string> = { "цар": "ЦАР", "жук": "ЖУК" };

/** Значение ячейки справочника для показа (поиск, сортировка и выгрузка идут по нему же). */
export function valueLabel(header: string, value: string): string {
  const text = String(value ?? "");
  const key = headerKey(header);
  // Да/нет листа («С зачисткой», «ОТР», «Пневма Автомат») — словами, не TRUE/FALSE.
  if (/^(true|false)$/i.test(text.trim())) return text.trim().toLowerCase() === "true" ? "да" : "нет";
  if (key === "тип контакта") {
    for (const [pattern, to] of CONTACT_SEX) if (pattern.test(text.trim())) return to;
  }
  if (key === "расположение") return SITES[text.trim().toLocaleLowerCase("ru-RU")] ?? text;
  return text;
}

/** Подписи ключей схемы БД.ТЕР/ОБ/ОП/КОАКС (поля записи приходят под ключом схемы). */
export const FIELD_TITLES: Record<string, string> = {
  baseValue: "Для базы", obType: "Тип",
  opNumber: "Номер", opName: "Название", tOp: "Время операции, с", tPrep: "Время подготовки, с", tMachine: "Время машины, с/оп; с/м",
  opProfession: "Профессия", opGrade: "Разряд",
  terManufacturer: "Производитель", terSeries: "Серия", terComponent: "Наименование", connType: "Тип разъёма",
  terType: "Тип контакта", artISL: "Артикул ISL", artSAG: "Артикул SAG", terArticle: "Артикул контакта", terLPlus: "L+",
  terLMinus: "L−", terStep: "Шаг", terApplicator: "Аппликатор", terStrip: "Длина зачистки, мм",
  terCrimpHeight: "Высота обжима проводника, мм", terPullForceMin: "Усилие обрыва от, Н", terPullForceMax: "Усилие обрыва до, Н",
  // Карточка контакта по протоколу v5.2 (TerminalCard): выгрузка «Скачать для правки» пишет их под этими подписями.
  awgFrom: "От AWG", awgTo: "До AWG", mm2From: "Сечение от, мм²", mm2To: "Сечение до, мм²", terGender: "Пол",
  terArticleBag: "Артикул BAG (россыпь)", terMaterial: "Материал / покрытие", terMaxCurrent: "Макс. ток, А",
  terDatasheet: "Даташит", terInsCrimpHeight: "Высота обжима изоляции, мм", terInsOdFrom: "Диаметр изоляции от, мм",
  terInsOdTo: "Диаметр изоляции до, мм",
  coaxArticle: "Артикул", coaxType: "Тип/серия", coaxMfr: "Производитель", supplier: "Поставщик", coaxWire: "Провод", program: "Программа",
};

/* Смысл L+ / L− терминала БД.ТЕР (владелец 16.10.2026): генератор прибавляет L+ к длине между корпусами и вычитает L−
   из длины от краёв разъёмов, поэтому L+ + L− = длина корпуса. Длина контакта — не L+. */
export const TER_L_PLUS_HINT = "L+ — глубина конца жилы от торца корпуса со стороны провода";
export const TER_L_MINUS_HINT = "L− — от конца жилы до стыковочного торца";
const TER_HINTS: Record<string, string> = {
  terLPlus: TER_L_PLUS_HINT, "L+": TER_L_PLUS_HINT, terLMinus: TER_L_MINUS_HINT, "L-": TER_L_MINUS_HINT, "L−": TER_L_MINUS_HINT,
};
/** Подсказка к полю БД.ТЕР (ключ схемы или колонка листа), если она есть. */
export const terFieldHint = (field: string): string | undefined => TER_HINTS[cleanHeader(field)];

/** Русский заголовок поля записи: ключ схемы → карта, иначе заголовок листа. */
export const fieldTitle = (field: string) => FIELD_TITLES[field] ?? headerLabel(field);
/** Заголовок столбца в файле «Скачать для правки»: тот же, но «мм2» листа остаётся как было — подпись меняется только
 *  на экране, заголовки файла прежние. */
export const fileTitle = (field: string) => FIELD_TITLES[field] ?? sheetLabel(field);
