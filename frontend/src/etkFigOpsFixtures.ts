// Синтетические операции 389К.3 для рисунков (docs/design/tc-fig-ops-1217): изделие выдуманное, данные той же формы, что пишет
// сборщик ЭТК (`fields.lace`, `fields.pot`, `fields.groupEnds`, комплектующие). Те же данные берут тесты и снимки «рендер | сборка».
export type FigOp = Record<string, unknown>;

const card = (name: string) => ({ name, steps: [] as unknown[] });
const comp = (art: string, unit = "Шт.", norm = "40") => ({ art, name: art, norm, unit });

export const opsLace = (): FigOp => ({
  position: 1, type: "lace", code: "INS_LACE", card: card("Нитяной бандаж"),
  components: [comp("Нитки капроновые 93,5 текс", "М.", "8")],
  fields: { lace: { places: 2, end: "оба конца трубки ТВ-40 Ø15", distanceMm: "20", material: "Нитки капроновые 93,5 текс",
    cover: { name: "ТУТ 20/10 чёрная", lengthMm: "40" } } },
});
export const opsLaceGap = (): FigOp => ({
  position: 1, type: "lace", code: "INS_LACE", card: card("Нитяной бандаж"), components: [],
  fields: { lace: { places: 3, end: "у разветвления на X3", distanceMm: "", material: "" } },
});

export const opsPot = (): FigOp => ({
  position: 1, type: "pot", code: "POT_COMPOUND", connector: "X2", card: card("Заливка компаундом"),
  components: [comp("Компаунд Виксинт ПК-68", "Кг.", "0,4")], fields: { pot: { places: 1, material: "Компаунд Виксинт ПК-68" } },
});
export const opsPotGap = (): FigOp => ({ position: 1, type: "pot", code: "POT_COMPOUND", card: card("Заливка компаундом"), components: [], fields: { pot: { places: 0, material: "" } } });

const ROUND4 = { art: "2РМ14КПН4Г1В1", title: "2РМ14", kind: "round", rows: 1, cols: 4, n: 4, color: "#b7bec4", grid: [], conf: "high",
  round: [{ pin: 1, x: -0.4, y: -0.4 }, { pin: 2, x: 0.4, y: -0.4 }, { pin: 3, x: 0.4, y: 0.4 }, { pin: 4, x: -0.4, y: 0.4 }] };
const wire = (name: string, pins: number[]) => ({ art: name, name, length: "500", qty: 1, pins });
export const opsSdrKnown = (): FigOp => ({
  position: 1, type: "solderConn", code: "SDR_2RM", connector: "X1", connector_article: "2РМ14КПН4Г1В1", housing: ROUND4, card: card("Пайка разъёма 2РМ / 2РМТ"),
  components: [comp("2РМ14КПН4Г1В1"), comp("ТУТ 4/2 белая")],
  fields: { wires: [wire("МГТФ 0,35 красный", [1]), wire("МГТФ 0,35 чёрный", [2]), wire("МГТФ 0,35 жёлтый", [3])], strip: { a: true, lenA: "6,0" }, pinout: true },
});
export const opsSdrUnknown = (): FigOp => ({
  position: 1, type: "solderConn", code: "SDR_2RM", connector: "X1", connector_article: "2РМТ22Б10Г1В1", card: card("Пайка разъёма 2РМ / 2РМТ"),
  components: [comp("2РМТ22Б10Г1В1")],
  fields: { wires: Array.from({ length: 10 }, (_, i) => wire(`МГТФ 0,2 ${["красный", "чёрный", "белый", "синий", "жёлтый"][i % 5]}`, [i + 1])), pinout: true },
});

export const opsHousing = (): FigOp => ({
  position: 1, type: "insHousing", code: "INS_housing_2RM", connector: "X1", connector_article: "2РМТ22Б10Г1В1", card: card("Монтаж патрубка разъёма 2РМ / 2РМТ"),
  components: [comp("Патрубок 2РМ22 прямой"), comp("Зажим 2РМ22"), comp("Трубка ТВ-40 Ø6", "М.", "4")],
});
export const opsHousingGap = (): FigOp => ({
  position: 1, type: "insHousing", code: "INS_housing_2RM", connector: "X1", connector_article: "2РМТ22Б10Г1В1", card: card("Монтаж патрубка разъёма 2РМ / 2РМТ"), components: [],
});

export const opsSeal = (): FigOp => ({
  position: 1, type: "insWrap", code: "INS_SEAL_TUBE", connector: "X1", card: card("Уплотнение входа кабеля скрученной трубкой"),
  components: [comp("Трубка ТВ-40 Ø6", "М.", "4")],
});
export const opsSealGap = (): FigOp => ({ position: 1, type: "insWrap", code: "INS_SEAL_TUBE", card: card("Уплотнение входа кабеля скрученной трубкой"), components: [] });

/** Шаги карты INS_TUT_long — как в docs/data/operation-templates-tut-long-1217/payload.json (лист «У станка» берёт их из карты). */
const TUT_LONG_CARD = {
  name: "Монтаж длинной трубки",
  tooling: [{ section: "Инструмент", name: "Рулетка измерительная металлическая ГОСТ 7502-98" }],
  steps: [
  { number: "1", kind: "Операция", text: "Проверить отрезок трубки: длина — по КД, торцы без заусенцев и острых кромок, срез ровный.", tolerance: "по КД" },
  { number: "2", kind: "Операция", text: "Собрать провода в ровный жгут без перекрещивания; при нескольких трубках — взять их в порядке по КД.", tolerance: "по КД" },
  { number: "3", kind: "Операция", text: "Защитить контактные концы жгута, чтобы они не цеплялись за трубку и не царапали её.", tolerance: "-" },
  { number: "4", kind: "Операция", text: "Надеть трубку на жгут со свободного конца без перекрута и растяжения трубки; усадка термоусаживаемой трубки — отдельной операцией.", tolerance: "-" },
  { number: "5", kind: "Операция", text: "Установить трубку на расстоянии от разъёма или от метки по чертежу, измерить рулеткой.", tolerance: "по КД" },
  { number: "6", kind: "Контроль", text: "Контролировать: положение и длина трубки — по КД; трубка без надрывов, проколов, складок и перекрута; изоляция проводов не повреждена.", tolerance: "по КД" },
  ],
};
export const opsTubeLong = (): FigOp => ({
  position: 1, type: "insWrap", code: "INS_TUT_long", card: TUT_LONG_CARD, connector: "X1", components: [],
  fields: { wrapKind: "tube", wrapLen: "1400", wrapArt: "Трубка ПВХ ТВ-40 Ø12", wrapName: "Трубка ПВХ ТВ-40 Ø12" },
});
/** Слой ТУТ на ветви (правила 4): длина слоя и материал — из операции. */
export const opsTubeLongLayer = (): FigOp => ({
  position: 1, type: "insTut", code: "INS_TUT_long", card: TUT_LONG_CARD, connector: "X2", components: [],
  fields: { tubeLen: "300", shrinkMaterials: [{ art: "ТУТ 16/8мм, черная", name: "ТУТ 16/8мм, черная" }] },
});
export const opsTubeLongGap = (): FigOp => ({ position: 1, type: "insTut", code: "INS_TUT_long", card: TUT_LONG_CARD, components: [], fields: {} });

/** «× 26»: 26 одинаковых трёхконтактных разъёмов X11…X36, по три провода — 78 строк таблицы концов. */
export const opsGroup78 = (): FigOp => {
  const colors = ["красный", "чёрный", "белый"];
  const groupEnds = Array.from({ length: 26 }, (_, i) => colors.map((color, k) => ({ label: `X${i + 11}`, wire: `МГТФ 0,2 ${color}`, pin: String(k + 1) }))).flat();
  return { position: 1, type: "solderConn", code: "SDR_DB", connector: "X11…X36", connector_article: "РС-3", card: card("Пайка разъёмов × 26"),
    components: [comp("РС-3", "Шт.", "1040")], fields: { wires: colors.map((color) => ({ art: `МГТФ 0,2 ${color}`, name: `МГТФ 0,2 ${color}`, qty: 26, length: "400" })), groupEnds } };
};
export const opsGroupGap = (): FigOp => ({ ...opsGroup78(), fields: { wires: [], groupEnds: [{ label: "X11", wire: "МГТФ 0,2 красный", pin: "" }, { label: "X12", wire: "", pin: "1" }] } });

export const OPS_CASES: Record<string, () => FigOp> = {
  "lace-normal": opsLace, "lace-gap": opsLaceGap, "pot-normal": opsPot, "pot-gap": opsPotGap,
  "sdr2rm-known": opsSdrKnown, "sdr2rm-unknown": opsSdrUnknown, "housing2rm-normal": opsHousing, "housing2rm-gap": opsHousingGap,
  "sealtube-normal": opsSeal, "sealtube-gap": opsSealGap, "tubelong-normal": opsTubeLong, "tubelong-layer": opsTubeLongLayer, "tubelong-gap": opsTubeLongGap, "group-78": opsGroup78, "group-gap": opsGroupGap,
};
