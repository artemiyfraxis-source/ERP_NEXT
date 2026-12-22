// Рисунки операций 389К.3 листа «У станка» (рендеры docs/design/tc-fig-ops-1217/render): нитяной бандаж, заливка компаундом,
// пайка круглого разъёма 2РМ / 2РМТ, монтаж его патрубка, уплотнение входа скрученной трубкой. Числа и имена — только из карты
// (`fields.lace`, `fields.pot`, комплектующие операции, справочник колодки); чего нет — сказано словами плашкой, не нарисовано
// как известное. Те же SVG идут на экран, в окно увеличения и в обе печати.
import { etkHousingSvg, etkWireColor, type EtkHousing } from "./etkDraw";
import { etkConnectorText } from "./etkEndpoint";
import { etkEndLetter } from "./etkEndLetter";
import { pinCoreColor } from "./etkCoreColors";
import { COPPER, FIG_W, METAL, MUTED, chip, chipWidth, dimLine, f, figSvg, fitText, gapText, text, wireLine } from "./etkFigKit";

type Row = Record<string, unknown>;
const obj = (value: unknown): Row => (value && typeof value === "object" && !Array.isArray(value) ? value as Row : {});
const list = (value: unknown): Row[] => (Array.isArray(value) ? value.filter((item) => item && typeof item === "object") as Row[] : []);
const str = (value: unknown) => (value == null ? "" : String(value));
const comma = (value: string) => value.replace(/(\d)\.(?=\d)/g, "$1,");

export type OpsFigKind = "lace" | "pot" | "sdr2rm" | "housing2rm" | "sealTube" | "tubeLong";

/** Вид рисунка по коду карты (`code`) или виду операции сборщика (`lace`, `pot`); чужая операция — null. */
export function etkFigOpsKind(operation: Row): OpsFigKind | null {
  const code = str(operation.code).trim(), type = str(operation.type).trim();
  if (type === "lace" || /^INS_LACE\b/i.test(code)) return "lace";
  if (type === "pot" || /^POT_COMPOUND\b/i.test(code)) return "pot";
  if (/^SDR_2RM/i.test(code)) return "sdr2rm";
  if (/^INS_housing_2RM/i.test(code)) return "housing2rm";
  if (/^INS_SEAL_TUBE/i.test(code)) return "sealTube";
  if (/^INS_TUT_long\b/i.test(code)) return "tubeLong";
  return null;
}

const SHRINK_RE = /(?<![\p{L}])(?:ТУТ|ТТК)(?![\p{L}])|термоусаж/iu;
const rowName = (row: Row) => str(row.art || row.name).trim();
/** Строки «что взять» операции: комплектующие и полуфабрикаты с именем. */
const inputs = (operation: Row): Row[] => [...list(operation.components), ...list(operation.semis)].filter((row) => rowName(row) || str(row.name).trim());

function places(value: unknown): number {
  const n = Math.round(Number(value) || 0);
  return n > 0 ? n : 0;
}

const plural = (n: number, forms: [string, string, string]) => {
  const ten = n % 10, hundred = n % 100;
  return forms[ten === 1 && hundred !== 11 ? 0 : ten >= 2 && ten <= 4 && (hundred < 10 || hundred >= 20) ? 1 : 2];
};

/** «× 2 места» справа в шапке; мест нет в карте — красная плашка. */
function placesMark(n: number): string {
  return n ? text(FIG_W - 16, 28, `× ${n} ${plural(n, ["место", "места", "мест"])}`, "xl", "end", 'data-places="1"')
    : chip(FIG_W - 16 - chipWidth(gapText("число мест")), 24, gapText("число мест"));
}

/** Подпись разъёма операции: обозначение (etkFigure уже подставил его в `connector`) и артикул, без повтора. */
function connectorHead(operation: Row): string {
  const housing = obj(operation.housing);
  return [etkConnectorText(operation), str(operation.connector_article || housing.art).trim()]
    .filter((part, at, all) => part && all.findIndex((other) => other.toLowerCase() === part.toLowerCase()) === at).join(" ");
}

const DEFS = `<defs><pattern id="figOpThread" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(70)"><rect width="6" height="6" fill="#efe3c4"/><line x1="0" y1="0" x2="0" y2="6" stroke="#8a6d2f" stroke-width="2.2"/></pattern>` +
  `<pattern id="figOpHatch" width="7" height="7" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="7" height="7" fill="#dfe3e6"/><line x1="0" y1="0" x2="0" y2="7" stroke="#6b747c" stroke-width="1.4"/></pattern>` +
  `<pattern id="figOpCompound" width="10" height="10" patternUnits="userSpaceOnUse"><rect width="10" height="10" fill="#f3d48a"/><circle cx="3" cy="3" r="1" fill="#b98a1e"/><circle cx="8" cy="7" r="1" fill="#b98a1e"/></pattern>` +
  `<pattern id="figOpWound" width="9" height="9" patternUnits="userSpaceOnUse" patternTransform="rotate(-60)"><rect width="9" height="9" fill="#3c4247"/><line x1="0" y1="0" x2="0" y2="9" stroke="#8b949b" stroke-width="2"/></pattern>` +
  `<marker id="figOpMove" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="8" markerHeight="8" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="#00807a"/></marker></defs>`;

const NEUTRAL = "#7a8691";
/** Жгут: серый пучок без выдуманных цветов (у бандажа, заливки и уплотнения провода не различают). */
function bundle(x1: number, x2: number, y: number, h = 36): string {
  return `<rect data-part="harness" x="${f(x1)}" y="${f(y - h / 2)}" width="${f(x2 - x1)}" height="${f(h)}" rx="${f(h / 2 - 2)}" fill="#9aa3aa" stroke="#333" stroke-width="1.6"/>` +
    [-0.25, 0, 0.25].map((k) => `<line x1="${f(x1 + 10)}" y1="${f(y + k * h)}" x2="${f(x2 - 10)}" y2="${f(y + k * h)}" stroke="#c3c9cd" stroke-width="2"/>`).join("");
}

function moveArrow(x1: number, x2: number, y: number): string {
  return `<line data-role="move" x1="${f(x1)}" y1="${f(y)}" x2="${f(x2)}" y2="${f(y)}" stroke="#00807a" stroke-width="2.4" marker-end="url(#figOpMove)"/>`;
}

// ---------- Нитяной бандаж ----------
const TUBE_WORD = /трубк|оплётк|оплетк|гофр|рукав/i;
const BOTH_ENDS = /(?<![\p{L}])(?:оба|обоих)(?![\p{L}])|двух\s+конц|с\s+двух\s+сторон/iu;

/** Жгут, трубка (если «где» её называет), бандаж у названного конца на расстоянии из карты, число мест; ТУТ поверх бандажа —
 *  пунктиром, только по полю операции `fields.lace.cover` (G1, 17.12): нет поля — трубки нет ни на рисунке, ни словами. */
export function etkFigLace(operation: Row): string {
  const lace = obj(obj(operation.fields).lace);
  const n = places(lace.places), where = str(lace.end).trim(), distance = comma(str(lace.distanceMm).trim()), thread = str(lace.material).trim();
  const cover = obj(lace.cover);
  const shrinkName = str(cover.name).trim(), coverLength = comma(str(cover.lengthMm).trim());
  const tube = TUBE_WORD.test(where), both = tube && n === 2 && BOTH_ENDS.test(where);
  let s = DEFS + fitText(16, 24, `Бандаж на жгуте · где: ${where || "по чертежу"}`, 700, "m") + placesMark(n);
  const y = 150;
  s += bundle(20, FIG_W - 20, y);
  const tx1 = 210, tx2 = 756;
  if (tube) s += `<rect data-part="tube" x="${tx1}" y="${y - 28}" width="${tx2 - tx1}" height="56" rx="10" fill="rgba(29,79,145,.22)" stroke="#333" stroke-width="1.8"/>` + text((tx1 + tx2) / 2, y - 36, "трубка", "l", "middle");
  // Бандаж: у конца трубки на расстоянии (в масштабе рисунка — условно 49 ед.), без трубки — посреди жгута.
  const spots = tube ? (both ? [{ x: tx1 + 49, from: tx1 }, { x: tx2 - 49, from: tx2 }] : [{ x: tx1 + 49, from: tx1 }]) : [{ x: 483, from: 0 }];
  spots.forEach((spot) => {
    if (shrinkName) s += `<rect data-part="shrink-over" x="${spot.x - 36}" y="${y - 42}" width="72" height="84" rx="8" fill="none" stroke="#555" stroke-width="1.6" stroke-dasharray="5 3"/>`;
    s += `<rect data-part="lace" x="${spot.x - 13}" y="${y - 34}" width="26" height="68" rx="4" fill="url(#figOpThread)" stroke="#5c4716" stroke-width="1.6"/>`;
    if (spot.from && distance) s += dimLine(Math.min(spot.from, spot.x), Math.max(spot.from, spot.x), y + 76, { e1: 36, e2: 36, label: `${distance} мм` });
  });
  const first = spots[0].x;
  s += `<line x1="${first + 30}" y1="${y - 76}" x2="${first + 6}" y2="${y - 36}" stroke="${MUTED}"/>` + text(first + 40, y - 80, "бандаж", "b");
  s += thread ? fitText(first + 40, y - 62, `нитки: ${thread}`, FIG_W - first - 60, "m") : chip(first + 40, y - 64, gapText("нитки"));
  let bottom = y + 110;
  if (!distance) s += chip(tube ? tx1 : 400, y + 76, `расстояние — ${str(lace.distanceText).trim() || "по чертежу"}`, "calc");
  else if (!tube) s += text(483, y + 76, `${distance} мм от места «где»`, "dim", "middle");
  if (n > spots.length) { s += text(16, bottom, `на рисунке — одно место; всего ${n} ${plural(n, ["место", "места", "мест"])}: ${where || "по чертежу"}`, "m"); bottom += 18; }
  if (shrinkName) {
    s += fitText(16, bottom, `пунктир — ${shrinkName}${coverLength ? ` L ${coverLength} мм` : ""}: надеть до бандажа, надвинуть на каждый бандаж и усадить`, FIG_W - 32, "m");
    bottom += 18;
  }
  return figSvg(bottom, s, "lace");
}

// ---------- Заливка компаундом ----------
/** Марки компаунда в карте нет (строка состава «Компаунд», сборщик даёт `pot.material` пустым): не «нет в карте» второй строкой,
 *  а то, что видит монтажник: марка — по чертежу. */
const POT_NO_GRADE = "марка — по чертежу, не задана";
/** Разъём в разрезе: контакты закрыты заглушкой, место заливки со стороны проводов, компаунд из карты, уровень — по чертежу. */
export function etkFigPot(operation: Row): string {
  const pot = obj(obj(operation.fields).pot);
  const n = places(pot.places), compound = str(pot.material).trim(), head = connectorHead(operation);
  // Залитые концы — одноконтактные (банан, наконечник): один контакт в своём корпусе, не разъём на три контакта.
  const ends = etkGroupEnds(operation);
  if (ends.length && etkGroupSingle(ends)) return etkFigPotSingle(n, compound, ends);
  let s = DEFS + fitText(16, 24, `${head ? `${head} · ` : ""}разрез · заливка со стороны проводов`, 700, "m") + placesMark(n);
  s += `<rect data-part="cap" x="40" y="96" width="70" height="168" rx="8" fill="url(#figOpHatch)" stroke="#333" stroke-width="1.6"/>`;
  s += text(75, 290, "заглушка", "b", "middle") + text(75, 306, "контакты закрыты", "m", "middle");
  s += `<path data-part="body" d="M110,86 H460 V120 H140 V240 H460 V274 H110 Z" fill="#eceff1" stroke="#333" stroke-width="1.8"/>`;
  s += `<rect x="140" y="120" width="60" height="120" fill="#cfd6db" stroke="#333" stroke-width="1.4"/>`;
  s += `<rect data-part="compound" x="200" y="120" width="190" height="120" fill="url(#figOpCompound)" stroke="#9a6d0a" stroke-width="1.4"/>`;
  [144, 180, 216].forEach((cy) => { s += `<rect data-part="contact" x="96" y="${cy - 4}" width="150" height="8" rx="3" fill="${METAL}" stroke="#333"/>`; });

  s += `<line data-part="level" x1="390" y1="100" x2="390" y2="260" stroke="#9a6d0a" stroke-width="2" stroke-dasharray="6 4"/>`;
  // Провод доходит до хвостовика контакта: пайка принята до заливки — короткое паяное соединение на конце.
  [144, 180, 216].forEach((cy, i) => {
    s += wireLine(238, cy, FIG_W - 26, 150 + i * 30, NEUTRAL, 8) + `<ellipse data-part="joint" cx="238" cy="${cy}" rx="10" ry="6" fill="#cfd4d8" stroke="#333"/>`;
  });
  s += `<line x1="390" y1="96" x2="520" y2="60" stroke="${MUTED}"/>` + chip(524, 60, "уровень — по чертежу", "calc");
  s += `<line x1="380" y1="136" x2="520" y2="104" stroke="${MUTED}"/>` + text(524, 104, "компаунд", "b");
  s += compound ? fitText(524, 122, compound, FIG_W - 540, "m") : chip(524, 110, POT_NO_GRADE, "calc");
  s += text(285, 306, head ? `корпус ${head}` : "корпус разъёма", "l", "middle");
  return figSvg(320, s, "pot");
}

/** Заливка одноконтактных концов: один контакт в своём корпусе (банан — в изолирующем корпусе штекера), компаунд — во входе
 *  провода собранного корпуса, рабочая часть контакта закрыта; «× N мест», концы — таблицей «Концы операции». */
function etkFigPotSingle(n: number, compound: string, ends: GroupEndRow[]): string {
  const wire = ends[0]?.wire || "";
  let s = DEFS + fitText(16, 24, "один конец в разрезе · заливка со стороны провода · так на каждом месте", 700, "m") + placesMark(n);
  const y = 170;
  // Рабочая часть контакта (штырь) закрыта колпачком; корпус контакта (изолятор) — от штыря до входа провода.
  s += `<rect data-part="contact-pin" x="40" y="${y - 9}" width="150" height="18" rx="9" fill="${METAL}" stroke="#333" stroke-width="1.6"/>`;
  s += `<rect data-part="cap" x="30" y="${y - 30}" width="130" height="60" rx="10" fill="url(#figOpHatch)" stroke="#333" stroke-width="1.6" opacity=".9"/>`;
  s += text(95, y + 58, "рабочая часть закрыта", "m", "middle");
  s += `<path data-part="body" d="M190,${y - 46} H560 V${y - 22} H520 V${y + 22} H560 V${y + 46} H190 Z" fill="#eceff1" stroke="#333" stroke-width="1.8"/>`;
  s += `<rect data-part="compound" x="300" y="${y - 22}" width="220" height="44" fill="url(#figOpCompound)" stroke="#9a6d0a" stroke-width="1.4"/>`;
  s += `<rect data-part="contact" x="190" y="${y - 8}" width="150" height="16" rx="3" fill="${METAL}" stroke="#333"/>`;
  s += `<path data-part="cup" d="M320,${y - 12} H360 V${y + 12} H320" fill="none" stroke="#333" stroke-width="1.6"/>`;
  s += `<rect x="332" y="${y - 5}" width="40" height="10" fill="${COPPER}" stroke="#333"/>`;
  s += wireLine(372, y, FIG_W - 26, y, NEUTRAL, 12) + `<ellipse data-part="joint" cx="346" cy="${y}" rx="12" ry="8" fill="#cfd4d8" stroke="#333"/>`;
  s += `<line data-part="level" x1="520" y1="${y - 40}" x2="520" y2="${y + 40}" stroke="#9a6d0a" stroke-width="2" stroke-dasharray="6 4"/>`;
  s += `<line x1="520" y1="${y - 42}" x2="610" y2="${y - 92}" stroke="${MUTED}"/>` + chip(614, y - 104, "уровень — по чертежу", "calc");
  s += `<line x1="430" y1="${y - 16}" x2="610" y2="${y - 50}" stroke="${MUTED}"/>` + text(614, y - 46, "компаунд", "b");
  s += compound ? fitText(614, y - 28, compound, FIG_W - 630, "m") : chip(614, y - 40, POT_NO_GRADE, "calc");
  s += text(375, y + 70, "корпус контакта", "l", "middle");
  if (wire) s += fitText(600, y + 30, wire, FIG_W - 620, "m");
  s += text(16, y + 104, "места — в таблице «Концы операции» ниже", "m");
  return figSvg(y + 118, s, "pot");
}

// ---------- «× N»: одна работа вместо N одинаковых ----------
/** Все концы группы — одноконтактные (у каждого обозначения одна строка таблицы). */
export function etkGroupSingle(rows: GroupEndRow[]): boolean {
  const per = new Map<string, number>();
  rows.forEach((row) => per.set(row.label, (per.get(row.label) ?? 0) + 1));
  return per.size > 0 && [...per.values()].every((count) => count === 1);
}
const BANANA = /banana|банан/i;

/** «× N концов» в правом верхнем углу готового рисунка. */
export function etkTimesMark(svg: string, n: number): string {
  if (!svg || n < 2) return svg;
  return svg.replace(/<\/svg>\s*$/, `${text(FIG_W - 16, 28, `× ${n} ${plural(n, ["конец", "конца", "концов"])}`, "xl", "end", 'data-times="1"')}</svg>`);
}

/** Длина зачистки под пайку и ТУТ на чашки «× N» — из сборки генератора (поля операции по `opKey`). */
function groupSolderConfig(config: Row | undefined, operation: Row): { strip: string; tube: { name: string; len: string } | null } {
  const key = str(operation.opKey).trim();
  const own = key ? list(obj(config).ops).find((op) => str(op.opKey) === key) : undefined;
  return { strip: comma(str(own?.stripMm).trim()), tube: etkCupTube(config, operation) };
}

/** Пайка «× N» одноконтактных концов: работа на одном конце — контакт с чашкой, жила с длиной зачистки, провод, изолирующий
 *  корпус штекера и ТУТ (если есть), которые ждут на проводе; «× N концов»; концы — таблицей под рисунком. */
export function etkFigGroupSolder(operation: Row, config?: Row): string {
  const rows = etkGroupEnds(operation);
  const n = new Set(rows.map((row) => row.label)).size;
  const article = str(operation.connector_article || operation.connector).trim();
  const banana = BANANA.test(`${article} ${str(operation.code)}`);
  const { strip, tube } = groupSolderConfig(config, operation);
  const wire = rows[0]?.wire || "";
  let s = DEFS + fitText(16, 24, `${article || "контакт"} · пайка одного конца — так на каждом`, 640, "m");
  s += text(FIG_W - 16, 28, `× ${n} ${plural(n, ["конец", "конца", "концов"])}`, "xl", "end", 'data-times="1"');
  const y = 92;
  // Контакт: рабочая часть (штырь), тело, чашка с открытой стороны к проводу.
  s += `<rect data-part="contact-pin" x="30" y="${y - 9}" width="150" height="18" rx="9" fill="${METAL}" stroke="#333" stroke-width="1.6"/>`;
  s += `<rect data-part="contact" x="180" y="${y - 16}" width="120" height="32" rx="6" fill="${METAL}" stroke="#333" stroke-width="1.8"/>`;
  s += `<path data-part="cup" d="M300,${y - 16} H372 M300,${y + 16} H372" stroke="#333" stroke-width="2.2"/>`;
  s += `<rect data-part="cup-wall" x="300" y="${y - 16}" width="72" height="32" fill="none" stroke="#333" stroke-width="1" stroke-dasharray="3 3"/>`;
  s += text(336, y - 26, "чашка", "b", "middle");
  // Жила на полную глубину чашки, зачищенная длина — размером.
  s += `<rect data-part="core" x="304" y="${y - 6}" width="120" height="12" fill="${COPPER}" stroke="#333"/>`;
  s += wireLine(424, y, FIG_W - 26, y, wire ? etkWireColor(wire) : NEUTRAL, 16);
  s += strip ? dimLine(304, 424, y + 58, { e1: 52, e2: 52, label: `зачистка ${strip} мм` }) : chip(304, y + 48, gapText("зачистка"));
  if (wire) s += fitText(760, y - 22, wire, FIG_W - 780, "l");
  let at = 470;
  if (banana) {
    s += `<rect data-part="sleeve-wait" x="${at}" y="${y - 26}" width="120" height="52" rx="10" fill="rgba(255,255,255,.35)" stroke="#555" stroke-width="1.6" stroke-dasharray="5 3"/>`;
    s += text(at, y + 48, "корпус штекера", "b") + text(at, y + 66, "ждёт на проводе: надеть до пайки", "m");
    at += 150;
  }
  if (tube) {
    s += `<rect data-part="tube-wait" x="${at}" y="${y - 20}" width="80" height="40" rx="8" fill="rgba(255,255,255,.35)" stroke="#555" stroke-width="1.6" stroke-dasharray="5 3"/>`;
    s += fitText(at, y + 48, `${tube.name}${tube.len ? `, ${tube.len} мм` : ""}`, FIG_W - at - 20, "b") + text(at, y + 66, "ждёт на проводе: надеть до пайки", "m");
  }
  s += text(16, y + 104, "куда какой провод — в таблице «Концы операции» ниже", "m");
  return figSvg(y + 118, s, "group-solder");
}

/** Операция одного конца группы с несколькими контактами: провода первого обозначения таблицы с их контактами — рисунок
 *  разъёма рисуется один раз, «× N» ставится поверх. */
export function etkGroupFirstEnd(operation: Row): Row | null {
  const rows = etkGroupEnds(operation);
  if (!rows.length || etkGroupSingle(rows)) return null;
  const first = rows.filter((row) => row.label === rows[0].label);
  const byWire = new Map<string, number[]>();
  first.forEach((row) => {
    const pins = row.pin.split(/[,\s]+/).map(Number).filter((pin) => pin > 0);
    byWire.set(row.wire, [...(byWire.get(row.wire) ?? []), ...pins]);
  });
  const fields = obj(operation.fields);
  const wires = [...byWire.entries()].map(([wire, pins]) => {
    const known = list(fields.wires).find((item) => rowName(item) === wire) ?? {};
    return { ...known, art: wire, name: str(known.name || wire), qty: pins.length || 1, pins };
  });
  const { groupEnds: _ends, ...rest } = fields;
  return { ...operation, connector: rows[0].label, fields: { ...rest, wires } };
}

// ---------- Пайка разъёма 2РМ / 2РМТ ----------
function layoutKnown(housing: Row): boolean {
  return (Array.isArray(housing.round) && housing.round.length > 0) || (Array.isArray(housing.grid) && housing.grid.length > 0);
}

/** Круглый разъём со стороны пайки с ключом: раскладка из справочника — контакты с номерами, занятые цветом своего провода;
 *  раскладки нет — ни одного выдуманного контакта, надпись «расположение контактов — по чертежу». Справа — чашка, жила,
 *  провод и трубка на контакт (артикул из комплектующих, иначе «нет в карте»). */
/** ТУТ на чашки этого разъёма из сборки генератора: поле `cupTube` операции пайки (своя трубка разъёма и длина её отрезка,
 *  G2). Нет поля — трубки на рисунке нет («нет в карте»), чужая трубка той же марки не подставляется. */
export function etkCupTube(config: Row | undefined, operation?: Row): { name: string; len: string } | null {
  const key = str(operation?.opKey).trim();
  const own = key ? list(obj(config).ops).find((op) => str(op.opKey) === key) : undefined;
  const cup = obj(own?.cupTube), name = str(cup.art || cup.name).trim();
  return name ? { name, len: comma(str(cup.len).trim()) } : null;
}

export function etkFigSdr2rm(operation: Row, config?: Row): string {
  const housing = obj(operation.housing), fields = obj(operation.fields), head = connectorHead(operation) || "Разъём 2РМ";
  const known = layoutKnown(housing);
  let s = DEFS + fitText(16, 24, `${head} · вид со стороны пайки${known ? " (чашки к вам)" : ""}`, 900, "m");
  const cx = 170, cy = 180, R = 120;
  if (known) {
    const byPin: Record<number, string> = {};
    list(fields.wires).forEach((wire) => (Array.isArray(wire.pins) ? wire.pins as unknown[] : []).map(Number).filter((pin) => pin > 0)
      .forEach((pin) => { byPin[pin] = pinCoreColor(wire, pin) || rowName(wire); }));
    const g = etkHousingSvg(housing as unknown as EtkHousing, 0, 0, 22, byPin);
    const k = Math.min((2 * R) / Math.max(g.w, 1), (2 * R + 10) / Math.max(g.h, 1));
    s += `<g data-part="face" data-layout="known" transform="translate(${f(cx - (g.w * k) / 2)},${f(cy - R)}) scale(${Math.round(k * 1000) / 1000})">${g.body}</g>`;
    s += text(cx + 24, cy - R - 14, "ключ", "b");
    s += text(cx, cy + R + 34, "цвет — провод в контакте, золотистый — свободный контакт", "m", "middle");
  } else {
    s += `<g data-part="face" data-layout="unknown"><circle cx="${cx}" cy="${cy}" r="${R}" fill="#eceff1" stroke="#333" stroke-width="2"/>` +
      `<circle cx="${cx}" cy="${cy}" r="${R - 20}" fill="#3a4147" stroke="#333"/>` +
      `<rect data-part="key" x="${cx - 10}" y="${cy - R - 2}" width="20" height="18" fill="#fff" stroke="#333"/></g>`;
    s += text(cx + 24, cy - R - 14, "ключ", "b");
    s += `<text x="${cx}" y="${cy - 4}" font-size="15" font-weight="700" fill="#fff" text-anchor="middle" data-note="layout">расположение контактов</text>` +
      `<text x="${cx}" y="${cy + 16}" font-size="15" font-weight="700" fill="#fff" text-anchor="middle">— по чертежу</text>`;
  }
  // Деталь: чашка контакта, жила на полную глубину, провод, трубка на контакт ждёт на проводе.
  const names = [...new Set(list(fields.wires).map(rowName).filter(Boolean))];
  const color = names.length === 1 ? etkWireColor(names[0]) : NEUTRAL;
  const tubes = list(operation.components).filter((row) => SHRINK_RE.test(`${rowName(row)} ${str(row.name)}`));
  // ТУТ на чашки: из комплектующих пайки, иначе — из сборки (её режет «Резка трубок», надевает «Надеть ТУТ на провод»).
  const cup = tubes.length ? null : etkCupTube(config, operation);
  const tubeName = tubes.length ? rowName(tubes[0]) : cup ? `${cup.name}${cup.len ? `, ${cup.len} мм` : ""}` : "";
  const strip = obj(fields.strip), stripLen = comma(str(strip.lenA || strip.lenB).trim());
  s += `<line x1="350" y1="44" x2="350" y2="330" stroke="#e2e4ea"/>` + text(372, 56, "Чашка контакта · жила на полную глубину", "m");
  const y = 170;
  s += `<path data-part="cup" d="M390,${y - 20} H520 A20,20 0 0 1 520,${y + 20} H390 Z" fill="${METAL}" stroke="#333" stroke-width="1.8"/>`;
  s += `<rect data-part="core" x="420" y="${y - 8}" width="130" height="16" fill="${COPPER}" stroke="#333"/>`;
  s += wireLine(550, y, FIG_W - 26, y, color, 16);
  s += text(440, y - 30, "чашка", "b", "middle");
  s += fitText(700, y - 22, names.length === 1 ? names[0] : "провод — по таблице присоединений", 250, "l");
  if (tubeName) {
    s += `<rect data-part="tube-wait" x="580" y="${y - 22}" width="96" height="44" rx="8" fill="rgba(255,255,255,.35)" stroke="#555" stroke-width="1.6" stroke-dasharray="5 3"/>`;
    s += fitText(580, y + 50, tubeName, FIG_W - 600, "b") + text(580, y + 68, "ждёт на проводе: надеть до пайки", "m");
  } else s += chip(580, y + 46, gapText("трубка на контакт"));
  if (stripLen) s += dimLine(420, 550, y + 100, { e1: 90, e2: 90, label: `зачистка ${stripLen} мм` });
  return figSvg(known ? 340 : 330, s, "sdr2rm");
}

// ---------- Монтаж патрубка 2РМ / 2РМТ ----------
type Part = { role: "clamp" | "seal" | "backshell"; names: string[] };
const ROLE: Array<[Part["role"], RegExp]> = [["backshell", /патрубок|кожух|корпус|гайк/i], ["clamp", /зажим|хомут/i], ["seal", /уплотн|трубк/i]];

/** Детали патрубка из комплектующих операции по ролям; что не узнано — отдельным списком (место на жгуте не выдумывается). */
export function etkHousing2rmParts(operation: Row): { parts: Record<Part["role"], string[]>; other: string[] } {
  const parts: Record<Part["role"], string[]> = { clamp: [], seal: [], backshell: [] }, other: string[] = [];
  list(operation.components).forEach((row) => {
    const name = rowName(row), full = `${name} ${str(row.name)}`;
    if (!name) return;
    const role = ROLE.find(([, re]) => re.test(full))?.[0];
    if (role) parts[role].push(name); else other.push(name);
  });
  return { parts, other };
}

/** Порядок деталей на жгуте от свободного конца к разъёму: зажим, уплотнение (есть в карте), патрубок, разъём; стрелки — куда
 *  сдвигать; цифры — порядок сборки (1 патрубок на разъём, 2 уплотнение в патрубок, 3 зажим). Патрубка или зажима нет в
 *  комплектующих — контур пунктиром и «нет в карте». */
export function etkFigHousing2rm(operation: Row): string {
  const { parts, other } = etkHousing2rmParts(operation), head = connectorHead(operation);
  const seal = parts.seal.length > 0;
  let s = DEFS + fitText(16, 24, `${head ? `${head} · ` : ""}детали на жгуте сдвигаются к разъёму · цифры — порядок сборки`, 900, "m");
  const y = 160;
  s += bundle(20, 780, y, 28);
  const dash = (_known: boolean) => "";
  const slots: Array<{ x: number; w: number; role: Part["role"]; title: string; order: number; shape: string }> = [];
  const clampX = seal ? 130 : 220, sealX = 290;
  slots.push({ x: clampX, w: 60, role: "clamp", title: "зажим", order: seal ? 3 : 2,
    shape: `<rect data-part="clamp" x="${clampX}" y="${y - 34}" width="60" height="68" rx="6" fill="#b0b7bb" stroke="#333" stroke-width="1.8"${dash(parts.clamp.length > 0)}/>` +
      `<rect x="${clampX + 20}" y="${y - 48}" width="20" height="16" fill="#8a949b" stroke="#333"${dash(parts.clamp.length > 0)}/>` });
  if (seal) slots.push({ x: sealX, w: 70, role: "seal", title: "уплотнение", order: 2,
    shape: `<rect data-part="seal" x="${sealX}" y="${y - 28}" width="70" height="56" rx="6" fill="url(#figOpWound)" stroke="#333" stroke-width="1.6"/>` });
  slots.push({ x: 460, w: 240, role: "backshell", title: "патрубок", order: 1,
    shape: `<path data-part="backshell" d="M460,${y - 40} H640 L660,${y - 56} H700 V${y + 56} H660 L640,${y + 40} H460 Z" fill="#c8ced3" stroke="#333" stroke-width="1.8"${dash(parts.backshell.length > 0)}/>` });
  slots.forEach((slot) => {
    const names = parts[slot.role], cxp = slot.x + slot.w / 2;
    s += slot.shape + moveArrow(slot.x + 10, slot.x + Math.max(slot.w, 100) - 0, y - 78);
    s += text(cxp, y + 76, String(slot.order), "m", "middle") + text(cxp, y + 94, slot.title, "b", "middle");
    s += names.length ? fitText(cxp, y + 112, names.join(", "), slot.role === "backshell" ? 230 : 150, "m", "middle")
      // Патрубок и зажим приходят с разъёмом (комплект разъёма), отдельной строкой состава их нет — это не пробел карты.
      : fitText(cxp, y + 112, "из комплекта разъёма", slot.role === "backshell" ? 230 : 150, "m", "middle");
  });
  s += `<rect data-part="connector" x="780" y="${y - 64}" width="120" height="128" rx="10" fill="#eceff1" stroke="#333" stroke-width="2"/>` +
    `<rect x="900" y="${y - 50}" width="40" height="100" rx="6" fill="#d7dcdf" stroke="#333" stroke-width="1.6"/>`;
  s += text(860, y + 94, "разъём", "b", "middle") + fitText(860, y + 112, head || "пайка принята", 180, "m", "middle");
  let bottom = y + 134;
  if (other.length) { s += fitText(16, bottom + 4, `ещё в комплекте: ${other.join(", ")} — место по чертежу`, FIG_W - 32, "m"); bottom += 20; }
  return figSvg(bottom, s, "housing2rm");
}

// ---------- Уплотнение входа скрученной трубкой ----------
/** Вход жгута в патрубок в разрезе: стенки патрубка, жгут, скрученная трубка между ними; трубка — из комплектующих, положение
 *  от торца — по чертежу. */
export function etkFigSealTube(operation: Row): string {
  const head = connectorHead(operation);
  const rows = list(operation.components).filter((row) => rowName(row));
  const tube = rows.find((row) => /трубк|ТВ-|ПВХ|ТУТ/iu.test(`${rowName(row)} ${str(row.name)}`)) ?? rows[0];
  const tubeName = tube ? rowName(tube) : "";
  let s = DEFS + fitText(16, 24, `${head ? `${head} · ` : ""}вход жгута в патрубок, разрез`, 900, "m");
  s += `<path data-part="backshell" d="M520,70 H900 V110 H600 L560,96 H520 Z" fill="url(#figOpHatch)" stroke="#333" stroke-width="1.6"/>` +
    `<path d="M520,230 H900 V190 H600 L560,204 H520 Z" fill="url(#figOpHatch)" stroke="#333" stroke-width="1.6"/>`;
  s += bundle(20, 920, 150);
  s += `<rect data-part="wound" x="500" y="104" width="150" height="28" fill="url(#figOpWound)" stroke="#333" stroke-width="1.4"/>` +
    `<rect x="500" y="168" width="150" height="28" fill="url(#figOpWound)" stroke="#333" stroke-width="1.4"/>`;
  s += text(575, 258, "скрученная трубка", "b", "middle");
  s += tubeName ? fitText(575, 276, tubeName, 400, "m", "middle") : chip(575 - chipWidth(gapText("трубка")) / 2, 274, gapText("трубка"));
  s += text(760, 56, "патрубок", "b", "middle") + text(120, 120, "жгут", "l");
  s += chip(230, 70, "положение от торца — по чертежу", "calc");
  return figSvg(292, s, "sealTube");
}

// ---------- Монтаж длинной трубки ----------
/** Длинная трубка (ПВХ или ТУТ до усадки) на жгуте: контактные концы защищены и торчат слева, трубка надета со свободного
 *  конца и стоит на расстоянии от разъёма или метки по чертежу. Длина — из операции (`fields.tubeLen` слоя, `fields.wrapLen`
 *  рукава), трубка — из комплектующих или материала операции; чего нет — плашка «нет в карте», расстояние — «по чертежу». */
export function etkFigTubeLong(operation: Row): string {
  const fields = obj(operation.fields);
  const length = comma(str(fields.tubeLen || fields.wrapLen).trim());
  const material = obj(list(fields.shrinkMaterials)[0]);
  const rows = list(operation.components).filter((row) => rowName(row));
  const tubeName = (rows[0] ? rowName(rows[0]) : "") || str(fields.tubeName || material.art || material.name || fields.wrapArt || fields.wrapName || fields.tutArt || fields.tutName).trim();
  const head = connectorHead(operation);
  // Отступы торцов трубки на ствол от разъёмов сторон А и В (правила 5, `fields.trunkGap`): числа на рисунке, а не «по чертежу».
  const gap = obj(fields.trunkGap), gaps = [[etkEndLetter(operation, "A"), str(gap.A).trim()], [etkEndLetter(operation, "B"), str(gap.B).trim()]].filter(([, mm]) => mm).map(([side, mm]) => `${side}: ${comma(mm)} мм`);
  const gapLabel = gaps.length ? `от разъёмов ${gaps.join(" · ")}` : "по чертежу";
  const y = 150, tx1 = 250, tx2 = 650;
  let s = DEFS + fitText(16, 24, `${head ? `${head} · ` : ""}трубка надевается на жгут со свободного конца`, 800, "m");
  s += bundle(20, FIG_W - 20, y);
  // Контактные концы: защищены, чтобы не цеплялись за трубку и не царапали её.
  s += `<rect data-part="contacts" x="20" y="${y - 24}" width="150" height="48" rx="8" fill="rgba(0,176,155,.14)" stroke="#00807a" stroke-width="1.6" stroke-dasharray="5 3"/>`;
  s += text(95, y - 34, "концы защищены", "b", "middle");
  s += `<rect data-part="tube" x="${tx1}" y="${y - 30}" width="${tx2 - tx1}" height="60" rx="12" fill="rgba(29,79,145,.22)" stroke="#333" stroke-width="1.8"/>`;
  s += moveArrow(tx1 - 150, tx1 - 10, y - 52) + text(tx1 - 80, y - 60, "надеть", "m", "middle");
  s += `<rect data-part="reference" x="${FIG_W - 150}" y="${y - 52}" width="130" height="104" rx="10" fill="#eceff1" stroke="#333" stroke-width="2"/>` +
    text(FIG_W - 85, y + 4, "разъём / метка", "b", "middle");
  // Подпись расстояния — между выносными линиями (зазор 166 ед. шире надписи), не на пунктире конца трубки.
  s += dimLine(tx2, FIG_W - 150, y + 66, { e1: 36, e2: 54 }) + text((tx2 + FIG_W - 150) / 2, y + 90, gapLabel, "dim", "middle", 'data-role="gap-label"');
  s += length ? dimLine(tx1, tx2, y + 110, { e1: 90, e2: 90, label: `L ${length} мм` })
    : chip((tx1 + tx2) / 2 - chipWidth(gapText("длина")) / 2, y + 110, gapText("длина"));
  s += tubeName ? fitText((tx1 + tx2) / 2, y - 40, tubeName, 480, "l", "middle") : chip((tx1 + tx2) / 2 - chipWidth(gapText("трубка")) / 2, y - 42, gapText("трубка"));
  return figSvg(y + 140, s, "tubeLong");
}

/** Рисунок операции 389К.3 по виду; null — операция не из этих видов (рисунок выбирает etkBuiltFigure). */
export function etkFigOps(operation: Row, config?: Row): string | null {
  switch (etkFigOpsKind(operation)) {
    case "lace": return etkFigLace(operation);
    case "pot": return etkFigPot(operation);
    case "sdr2rm": return etkFigSdr2rm(operation, config);
    case "housing2rm": return etkFigHousing2rm(operation);
    case "sealTube": return etkFigSealTube(operation);
    case "tubeLong": return etkFigTubeLong(operation);
    default: return null;
  }
}

// ---------- Операция «× N»: таблица концов ----------
/** `other` — другой конец провода («X7:3», правила 5); у прежних карт пусто. */
export type GroupEndRow = { label: string; wire: string; pin: string; other: string };
export type GroupEndBlock = { label: string; rows: GroupEndRow[] };
const GROUP_TYPES = new Set(["solderConn", "insTerm", "prsTerm", "insHousing"]);

/** Концы операции «× N» (`fields.groupEnds` сборщика: обозначение, провод, контакт — строка на провод конца); не группа — []. */
export function etkGroupEnds(operation: Row): GroupEndRow[] {
  // Заливка (G3) несёт залитые концы той же таблицей.
  if (!GROUP_TYPES.has(str(operation.type)) && str(operation.type) !== "pot") return [];
  return list(obj(operation.fields).groupEnds).map((row) => ({ label: str(row.label).trim(), wire: str(row.wire).trim(), pin: str(row.pin).trim(), other: str(row.other).trim() }))
    .filter((row) => row.label || row.wire || row.pin);
}

/** Группа «× N» с таблицей концов: рисунок одного конца по проводам операции (у них нет контактов) был бы неправдой — его нет. */
export function etkIsGroupOp(operation: Row): boolean {
  return GROUP_TYPES.has(str(operation.type)) && str(operation.type) !== "prsTerm" && etkGroupEnds(operation).length > 0;
}

/** Таблица концов столбцами: строки одного обозначения подряд и не разрываются; до 14 строк — один столбец, до 40 — два,
 *  больше — три (78 строк — по 26, читаются на 1366 и на А4). */
export function etkGroupColumns(rows: GroupEndRow[]): GroupEndBlock[][] {
  const blocks: GroupEndBlock[] = [];
  rows.forEach((row) => {
    const last = blocks.at(-1);
    if (last && last.label === row.label) last.rows.push(row); else blocks.push({ label: row.label, rows: [row] });
  });
  const count = rows.length > 40 && !rows.some((row) => row.other) ? 3 : rows.length > 14 ? 2 : 1, target = Math.ceil(rows.length / count);
  const columns: GroupEndBlock[][] = [[]];
  let filled = 0;
  blocks.forEach((block) => {
    if (filled > 0 && filled + block.rows.length / 2 > target && columns.length < count) { columns.push([]); filled = 0; }
    columns[columns.length - 1].push(block);
    filled += block.rows.length;
  });
  return columns;
}

/** «78 проводов» — хвост заголовка таблицы концов. */
export function etkGroupTitleTail(count: number): string {
  return `${count} ${plural(count, ["провод", "провода", "проводов"])}`;
}
