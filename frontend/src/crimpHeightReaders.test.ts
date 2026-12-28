import { expect, it } from "vitest";

/* Каждое место экранов, где читают высоту обжима, — поимённо (координатор 26.12.2026). Высота не из таблицы производителя несёт пометку, и число без неё — предположение, выданное за норму. Поэтому
   тот, кто высоту ПОКАЗЫВАЕТ, берёт текст из `crimpContact.ts`, а кто только сравнивает или передаёт её вместе с пометкой, назван здесь с причиной. Новое место роняет тест, пока не станет одним из
   двух. На сервере то же — `backend/tests/test_crimp_height_readers.py`; что печатает каждый выход — `sharedContact.test.tsx` и `crimpHeightShown.test.tsx`. */

const sources = import.meta.glob<string>("./**/*.{ts,tsx}", { query: "?raw", import: "default", eager: true });
const FORMATTER = "./crimpContact.ts";
const WORDS = /\b(?:crimpHeight|crimp_height)\b/;  // поле ЭТК, поле ответа сервера

const SHOWN = "показывает через `crimpContact.ts`";
const WITH_ITS_MARK = "передаёт высоту и её пометку рядом, данными";
const COMPARES = "только сравнивает: есть ли высота, чья она, сколько их";
const TYPE = "поле в описании данных";
const CELL = "ячейка справочника: свои нормы производителя, пометок там нет";
const PICTURE = "имя рисунка «высота опрессовки», а не высота";
/** Файл → куски кода и почему им можно; одинаковых кусков в списке столько, сколько в файле. */
const READERS: Record<string, Array<[code: string, why: string]>> = {
  "./api.ts": [["crimp_height: string;", TYPE], ["crimp_height: string;", TYPE], ["crimp_height: string;", TYPE]],
  "./ConnectorGallery.tsx": [["t.raw?.terCrimpHeight ?? t.crimp_height", CELL]],
  "./etkDefectArt.ts": [["crimpHeight: () => ({", PICTURE], ["[\"crimpHeight\", /высот", PICTURE]],
  "./etkDraw.ts": [
    ["if (!(\"crimpHeight\" in f) || operation.type", COMPARES],
    ["const showHeight = !!str(f.crimpHeight).trim()", COMPARES],
    ["shown = entries.filter((entry) => same(f.crimpHeight, entry.crimpHeight))", COMPARES],
    ["entries.filter((entry) => entry.crimpHeight?.trim())", COMPARES],
    ["heightText(entry.crimpHeight!, isSum(entry.crimpHeightNote) ? entry.crimpHeightNote : markWord(entry.crimpHeightNote))", SHOWN],
    ["f.crimpHeight ? `${str(f.crimpHeight)} мм` : \"\", apart ? \"\" : figureMark(", "рисунок: слово пометки — у числа, полная — строкой под ним или в таблице чисел рядом"],
    ["applicator?: string; crimpHeight?: string;", TYPE],
    ["crimpHeight: str(item.crimpHeight),", WITH_ITS_MARK],
    ["withMark(withUnit(entry.crimpHeight, \"мм\"), entry.crimpHeightNote)", SHOWN],
    ["if (\"crimpHeight\" in f) common.push([\"Высота обжима\", f.crimpHeight ? heightText(crimpText(f.crimpHeight), str(f.crimpHeightNote))", SHOWN],
  ],
  "./etkFigures.ts": [
    ["own(first?.crimpHeight, fields.crimpHeight)", "рисунок у станка: рядом `heightNote` — слово и чем подтверждается под числом"],
    ["first?.crimpHeight ? first.crimpHeightNote :", COMPARES],
    ["entry.crimpHeight ? heightText(crimpText(entry.crimpHeight), entry.crimpHeightNote)", SHOWN],
    ["!(\"crimpHeight\" in obj(operation.fields))", COMPARES],
  ],
  "./etkSheetModel.ts": [
    ["known(fields.applicator) || known(fields.crimpHeight)", COMPARES],
    ["crimpHeight: str(fields.crimpHeight), crimpHeightNote: str(fields.crimpHeightNote)", WITH_ITS_MARK],
    ["const height = known(entry.crimpHeight), applicator = known(entry.applicator), note = entry.crimpHeightNote", "шаг у станка: ниже `heightText(height, note)`"],
    ["value: known(entry.crimpHeight) ? `${known(entry.crimpHeight)} мм` : \"\", note: entry.crimpHeightNote", "число и пометку проверки вместе ставит `entryNorm` — через `withMark`"],
    ["known(fields.crimpHeight) ? heightText(known(fields.crimpHeight), str(fields.crimpHeightNote))", SHOWN],
    ["known(what === \"отрыв\" ? entry.pullForce : entry.crimpHeight)", COMPARES],
  ],
  "./etkStoScenes.ts": [["\"4.3.14\": \"crimpHeight\"", PICTURE], ["\"4.4.3.3\": \"crimpHeight\"", PICTURE]],
  "./machineQueueApi.ts": [["crimp_height: string | null;", TYPE]],
  "./machineSetupModel.ts": [
    ["press.crimpHeight && !press.crimpHeight.includes(\":\")", COMPARES],
    ["const norm = parseNorm(press.crimpHeight);", "границы нормы; пометка — в `note` той же нормы, её показывают `needText` и ячейка «Нужно по ЭТК»"],
    ["height: crimp.crimp_height, note: crimp.crimp_height_note", WITH_ITS_MARK],
  ],
  "./machineWorkModel.ts": [
    ["one(distinct(crimp.map((item) => item.crimp_height)))", "ниже — `heightText(height, note)`"],
    ["crimp.filter((item) => item.crimp_height === height).map((item) => item.crimp_height_note)", COMPARES],
  ],
  "./Ob099Setup.tsx": [
    ["applicator: string; crimpHeight: string;", TYPE],
    ["distinct(entries.map((entry) => entry.crimpHeight)).length > 1", COMPARES],
    ["crimpHeight: bySection((entry) => (entry.crimpHeight ? crimpText(entry.crimpHeight) : \"\"))", "рядом — `crimpNote`, пометка той же высоты"],
    ["height: entry.crimpHeight ? crimpText(entry.crimpHeight) : \"\", note: entry.crimpHeightNote", WITH_ITS_MARK],
    ["key === \"crimp_height_mm\" ? required?.crimpHeight :", "«Требуется»: пометку у числа ставит `markOf` — в строке таблицы, в подсказке и в журнале"],
  ],
  "./TcGenerator.tsx": [
    ["withMark(item.crimp_height || \"—\", item.note)", SHOWN],
    ["if (item.crimp_height && !item.gap)", COMPARES],
    ["withMark(item.crimp_height, item.note || \"расчётная: нет в таблице производителя\")", SHOWN],
  ],
  "./TerminalCard.tsx": [["crimp_height: string;", TYPE], ["profileLines(card.crimp_height)", CELL]],
};
/** «мм» после высоты мимо `crimpContact.ts`: две — из списка выше, остальные — не нормы, а показание пресса, его пределы и отклонение от нормы. */
const MILLIMETRES: Record<string, string[]> = {
  "./etkDraw.ts": ["${str(f.crimpHeight)}"],
  "./etkSheetModel.ts": ["${known(entry.crimpHeight)}"],
  "./Ob099Setup.tsx": ["${deviation(height - bounds[1])}", "${deviation(bounds[0] - height)}", "${deviation(Math.abs(height - nominal))}", "${mm3(height)}", "${mm3(live.crimp.height_max_mm)}", "${mm3(height)}"],
};

/** Код без пояснений: комментарий о высоте — не её читатель. */
const code = (text: string) => text.replace(/(?<=^|[\s({,;])\/\*[\s\S]*?\*\//gm, "").replace(/(?<=^|\s)\/\/.*$/gm, "");
const screens = Object.entries(sources).filter(([file]) => !/\.test\.tsx?$|Fixtures\.ts$|\/__fixtures__\//.test(file) && file !== FORMATTER).map(([file, text]) => [file, code(text)] as const);

it("каждый, кто читает высоту обжима, берёт её текст из crimpContact.ts или назван здесь с причиной", () => {
  const unnamed: string[] = [], gone: string[] = [];
  for (const [file, text] of screens) {
    let rest = text;
    for (const [place] of READERS[file] ?? []) {
      if (rest.includes(place)) rest = rest.replace(place, () => "");
      else gone.push(`${file}: ${place}`);
    }
    rest.split("\n").filter((line) => WORDS.test(line)).forEach((line) => unnamed.push(`${file}: ${line.trim().slice(0, 160)}`));
  }
  expect(unnamed, "новое место читает высоту: показывает — через heightText / withMark, иначе — в READERS с причиной").toEqual([]);
  expect(gone, "этого места в коде уже нет — уберите строку из READERS").toEqual([]);
  expect(Object.keys(READERS).filter((file) => !screens.some(([own]) => own === file))).toEqual([]);
});

it("«мм» после высоты дописывает только crimpContact.ts", () => {
  const found = Object.fromEntries(screens.filter(([file]) => READERS[file]).map(([file, text]) => [file, [...text.matchAll(/(\$\{[^{}]*height[^{}]*\})\s*мм/gi)].map((match) => match[1])]).filter(([, list]) => list.length));
  expect(found).toEqual(MILLIMETRES);
});
