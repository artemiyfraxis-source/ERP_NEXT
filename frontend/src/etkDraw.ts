// Эскизы электронной ТК строкой SVG — порт SUPPLYMAP PortalApp.html etkDraw* / etkHousing_ / etkChips (renderEtk_).
// Одни и те же строки идут и на экран (блок «Эскиз»), и в печать (etkPrint.ts): печатное окно — отдельный
// документ без React, поэтому рисунок — готовая разметка. Геометрия и подписи — как в SUPPLYMAP; разъёмы — рисунками
// серий из connectorArt.ts (владелец 30.09: одна общая иконка на все разъёмы непонятна).
import { coaxClampEtk, coaxMountEtk, coaxPartsEtk } from "./etkCoaxOpArt";
import { coaxOpState, contactKind, contactName, wrapSvgText } from "./etkPfCoaxArt";
import { coaxEndNames, coaxEndTitle, coaxKindTitle } from "./coaxNames";
import { etkConnectorShown, etkEndKeyName, etkEndLetter, etkEndLettersAB, etkEndSide } from "./etkEndLetter";
import { connectorFace, connectorFaceUnits, connectorSummary, wireColor, type HousingBody, type Mate, type Roof } from "./connectorArt";
import { connectorTopView } from "./connectorTopView";
import { contactMm2, contactWires, figureMark, heightText, markWord, withMark } from "./crimpContact";
import { etkSameWire, pinCoreColor, pinCoreName, pinCoreNet, pinCoreStripe, withCoreColors, type EtkRecordedContact } from "./etkCoreColors";
import { wireEndArt } from "./etkDefectArt";
import { solderMode } from "./etkOperation";
import { etkBuiltFigure, type FigContext } from "./etkFigures";
import { etkFigGroupSolder, etkFigOps, etkGroupEnds, etkGroupFirstEnd, etkGroupSingle, etkIsGroupOp, etkTimesMark } from "./etkFigOps";
import { etkConnectorText, etkEndName } from "./etkEndpoint";
import { etkSolderListOnly } from "./etkFigSolder";
export { coaxEndNames, coaxEndTitle, coaxKindTitle };

type Row = Record<string, unknown>;

export type EtkHousing = {
  art?: string; title?: string; pitch?: number | null; rows: number; cols: number; n?: number;
  kind?: string; color: string; latch?: string; cavity?: string; labels?: string[] | null;
  grid: number[][]; round?: Array<{ pin: number; x: number; y: number }> | null; conf?: string; note?: string;
  family?: string; male?: boolean | null; body?: HousingBody | null; model?: string; roof?: Roof | null; mate?: Mate | null;
};

export type EtkTopologyData = {
  nodes?: Array<{ id: string; conn: string; side?: string; depth?: number; kind?: string; housing?: EtkHousing }>;
  edges?: Array<{ from: string; to: string; wires: string[]; count: number; length: number }>;
};

function esc(value: unknown): string {
  return String(value == null ? "" : value)
    .replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;").replaceAll("'", "&#39;");
}

function obj(value: unknown): Row {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Row : {};
}

function list(value: unknown): Row[] {
  return Array.isArray(value) ? value.filter((item) => item && typeof item === "object") as Row[] : [];
}

function str(value: unknown): string {
  return value == null ? "" : String(value);
}

/** SUPPLYMAP etkWireColor_: цвет жилы по слову в наименовании, иначе серо-синий. */
export function etkWireColor(name: unknown): string {
  return wireColor(name);
}

export function etkUnwrap(value: unknown): string {
  return str(value).replace(/\n(?=[a-zа-яё(])/g, " ");
}

export function num(value: unknown): number {
  const n = parseFloat(str(value).replace(",", "."));
  return Number.isFinite(n) ? n : 0;
}

export function mm(value: unknown): string {
  // В карте число бывает с точкой («3.2»): на рисунке десятичный знак — запятая, как в таблицах листа.
  const s = str(value).trim().replace(/(\d)\.(?=\d)/g, "$1,");
  return s ? (/[a-zа-я]/i.test(s) ? s : `${s} мм`) : "";
}

function dim(x1: number, x2: number, y: number, label: string): string {
  return `<line data-role="dimension" x1="${x1}" y1="${y}" x2="${x2}" y2="${y}" stroke="#17272b" stroke-width="1" marker-start="url(#etkA)" marker-end="url(#etkA)"/>` +
    `<text x="${(x1 + x2) / 2}" y="${y - 6}" text-anchor="middle" font-size="12" fill="#17272b">${esc(label)}</text>`;
}

function svg(w: number, h: number, body: string): string {
  return `<svg class="etk-svg" viewBox="0 0 ${w} ${h}" width="100%" preserveAspectRatio="xMinYMin meet" xmlns="http://www.w3.org/2000/svg">` +
    `<defs><marker id="etkA" viewBox="0 0 10 10" refX="5" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">` +
    `<path d="M0,1 L9,5 L0,9 z" fill="#17272b"/></marker>` +
    `<pattern id="etkBraid" width="6" height="6" patternUnits="userSpaceOnUse"><path d="M0,0 L6,6 M6,0 L0,6" stroke="#8d9297" stroke-width="1"/></pattern></defs>` +
    body + "</svg>";
}

const LIGHT_TEXT = /#(222|2463c7|7a4a24|7b4bb3|d7322d|2e9e4f)/;

/** Допуск «(+/-)1мм», «±5» → «±1 мм», «±5 мм»; другой текст технолога — как есть. */
export function etkTolerance(value: unknown): string {
  const s = str(value).trim();
  const m = s.match(/^(?:\(\+\/-\)|±|\+\/-)\s*(\d+(?:[.,]\d+)?)\s*(?:мм)?$/i);
  return m ? `±${m[1].replace(".", ",")} мм` : s;
}

export type CutEndKind = "none" | "strip" | "tin" | "crimp";
/** `core` — зачистка жил кабеля в оболочке (ротор снимает оболочку `len` и зачищает жилы), "" — не кабель в оболочке. */
export type CutEnd = { kind: CutEndKind; len: string; terminal: string; core?: string };

/** Концы провода в операции резки: без зачистки, зачищен (медь), облужен или с обжатым терминалом. Считается при показе
 *  по типу, стороне и коду операции (CUT_WIRE+1crimp — обжим стороны операции, +2crimp — обеих, +tin — лудится свободный
 *  конец, +2tin — оба), поэтому выданные ЭТК перевыпускать не нужно. Терминал — строка «Шт.» комплектующих. */
export function etkCutEnds(operation: Row): { a: CutEnd; b: CutEnd } {
  const st = obj(obj(operation.fields).strip), code = str(operation.code);
  const crimpCode = code.match(/\+(\d)?crimp/i), tinCode = code.match(/\+(\d)?tin\b/i);
  const crimps = crimpCode ? Number(crimpCode[1] || 1) : operation.type === "cutWireCrimp" ? 1 : 0;
  const tins = tinCode ? Number(tinCode[1] || 1) : 0;
  const crimpSide = operation.side === "B" ? "b" : "a";
  const freeSide = crimps === 1 ? (crimpSide === "a" ? "b" : "a") : "b";
  const terminals = list(operation.components).filter((row) => /^шт/i.test(str(row.unit))).map((row) => str(row.art || row.name)).filter(Boolean);
  const kind = (key: "a" | "b"): CutEndKind => {
    if (crimps >= 2 || (crimps === 1 && key === crimpSide)) return "crimp";
    if (tins >= 2 || (tins === 1 && key === freeSide)) return "tin";
    return st[key] ? "strip" : "none";
  };
  const end = (key: "a" | "b"): CutEnd => {
    const k = kind(key);
    const coreKey = key === "a" ? "coreA" : "coreB";
    return { kind: k, len: str(key === "a" ? st.lenA : st.lenB).trim(),
      terminal: k === "crimp" ? terminals[key === "b" && terminals.length > 1 ? 1 : 0] || "" : "",
      ...(k === "strip" && coreKey in st ? { core: str(st[coreKey]).trim() } : {}) };
  };
  return { a: end("a"), b: end("b") };
}

/** Зачистка конца: «1,2 мм», длины нет — «?»; с пометкой — лужёный «3 мм (лужение)». Конец называет заголовок колонки. */
function endStrip(end: CutEnd, note = false): string {
  const core = end.core !== undefined ? `, жилы ${mm(end.core) || "?"}` : "";
  return `${mm(end.len) || "?"}${core}${note && end.kind === "tin" ? " (лужение)" : ""}`;
}

export const lengthText = (n: number) => String(Math.round(n * 100) / 100).replace(".", ",");

/** Длины реза партии по возрастанию и сколько штук каждой (qty провода): [{ length: 180, count: 3 }, { length: 200, count: 1 }].
 *  Считается при показе из `fields.wires`, поэтому выданные ЭТК перевыпускать не нужно. */
export function etkCutLengths(fields: Row): Array<{ length: number; count: number }> {
  const counts = new Map<number, number>();
  list(fields.wires).forEach((wire) => {
    const length = num(wire.length);
    if (length > 0) counts.set(length, (counts.get(length) ?? 0) + (num(wire.qty) || 1));
  });
  return [...counts].sort((a, b) => a[0] - b[0]).map(([length, count]) => ({ length, count }));
}

/** Допуск реза длины `length`: у партии, где допуски длин разные, сборка ЭТК пишет «150, 300 мм ±3 мм; 600 мм ±5 мм»,
 *  иначе допуск один на все длины. */
export function cutToleranceFor(fields: Row, length: number): string {
  const raw = str(fields.cutTolerance).trim();
  const parts = raw.split(";").map((part) => part.trim().match(/^(\d+(?:[.,]\d+)?(?:,\s+\d+(?:[.,]\d+)?)*)\s*мм\s+(.+)$/));
  if (parts.length < 2 || parts.some((part) => !part)) return etkTolerance(raw);
  const own = parts.find((part) => part![1].split(/,\s+/).some((item) => num(item) === length));
  return own ? etkTolerance(own[2]) : "";
}

/** Провода резки: одна компактная строка на провод — цвет и название × штук, конец А (зачистка), провод с концами (зачищенная
 *  медь, лужёный конец, обжатый терминал — рисунки библиотеки дефектов), конец В, длина реза с допуском скобкой на группу
 *  проводов одной длины. Подпись «обжат терминал …» / «лужение» — одной строкой под проводами. Партия проводов разной
 *  длины (владелец 17.10, 713К.4: «тут один чёрный 200 мм»): группы по длинам от короткой к длинной, у каждой скобка
 *  с числом штук, короче — короче нарисован (не короче 60 % самой длинной). Рисуются все провода (до MAX_WIRES). */
const MAX_WIRES = 40;
/** Колонка названия: от x = 20 до колонки конца А (x = 174) с зазором. Ширина текста 11 px по классам знаков (Arial/Segoe):
 *  заглавные шире строчных (промерено в Chromium: «НВ-4 0,35 оранжевый × 11» ≈ 135 единиц); сжимаем глифы, только если название всё равно не влезло. */
const NAME_ROOM = 150;
const labelWidth = (text: string) => [...text].reduce((sum, ch) => sum + (/[\s,.;:()-]/.test(ch) ? 3.2 : /[A-ZА-ЯЁ]/.test(ch) ? 7.4 : /[0-9×]/.test(ch) ? 6.2 : 6.3), 0);
export function etkDrawWires(operation: Row): string {
  const f = obj(operation.fields), ws = list(f.wires).slice(0, MAX_WIRES);
  if (!ws.length || !/^cutWire/.test(str(operation.type))) return "";
  const ends = etkCutEnds(operation);
  const crimped = ends.a.kind === "crimp" || ends.b.kind === "crimp";
  // Колонки (единицы viewBox; при ширине блока от 760 px текст не мельче 11 px): провод · А · рисунок · В · длина.
  const W = 760, x0 = 290, x1 = 490, rowH = 22, head = 20, S = crimped ? 0.55 : 1, END = 16;
  // Геометрия конца: где кончается изоляция, торец жилы и зона зачистки; `edgeB` — правый торец провода этой длины.
  const geo = (key: "a" | "b", edgeB = x1) => {
    const e = ends[key], dir = key === "a" ? -1 : 1, edge = key === "a" ? x0 : edgeB;
    if (e.kind === "crimp") {
      const attach = edge - dir * 92 * S, at = (local: number) => attach + dir * local * S;
      return { ins: at(26), tip: at(52), zone: true, attach, dir }; // изоляция выходит из крыльев в зазор
    }
    const inner = edge - dir * END;
    return e.kind === "none" ? { ins: edge, tip: edge, zone: false, attach: 0, dir } : { ins: inner, tip: edge, zone: true, attach: 0, dir };
  };
  type Geo = ReturnType<typeof geo>;
  const ga = geo("a"), gb0 = geo("b");
  const endArt = (key: "a" | "b", g: Geo, edge: number, cy: number) => {
    const e = ends[key];
    if (e.kind === "crimp") return `<g data-end="${key.toUpperCase()}:crimp" transform="translate(${g.attach.toFixed(1)},${cy}) scale(${g.dir * S},${S})">${wireEndArt.crimp(0)}</g>`;
    if (e.kind === "strip") return `<g data-end="${key.toUpperCase()}:strip">${wireEndArt.copper(Math.min(edge, g.ins), Math.max(edge, g.ins), cy)}</g>`;
    if (e.kind === "tin") {
      const gap = g.ins + g.dir * 3; // у торца изоляции жила без припоя, как в рисунке лужения
      return `<g data-end="${key.toUpperCase()}:tin">${wireEndArt.copper(Math.min(g.ins, gap), Math.max(g.ins, gap), cy)}` +
        `${wireEndArt.tin(Math.min(gap, edge), Math.max(gap, edge), cy)}</g>`;
    }
    return "";
  };
  // Провода по длинам: одна длина — одна группа в порядке операции; разные — от короткой к длинной, провода без длины —
  // последней группой «L: нет в карте». У каждой длины хотя бы один провод; штуки — всей партии.
  const all = list(f.wires), lengths = etkCutLengths(f), mixed = lengths.length > 1, longest = mixed ? lengths[lengths.length - 1].length : 0;
  const groups = mixed
    ? [...lengths.map(({ length, count }) => ({ length, count, wires: all.filter((w) => num(w.length) === length) })),
      { length: 0, count: 0, wires: all.filter((w) => !(num(w.length) > 0)) }].filter((group) => group.wires.length)
    : [{ length: 0, count: 0, wires: ws }];
  if (mixed) {
    const shown = groups.map((_, gi): number => (gi < MAX_WIRES ? 1 : 0));
    let budget = MAX_WIRES - Math.min(MAX_WIRES, groups.length);
    groups.forEach((group, gi) => {
      const more = shown[gi] ? Math.min(budget, group.wires.length - 1) : 0;
      shown[gi] += more;
      budget -= more;
    });
    groups.forEach((group, gi) => { group.wires = group.wires.slice(0, shown[gi]); });
  }
  const drawn = groups.filter((group) => group.wires.length);
  const hidden = all.length - drawn.reduce((sum, group) => sum + group.wires.length, 0);
  const caption = (end: CutEnd) => end.kind === "crimp" ? `обжат терминал${end.terminal ? ` ${end.terminal}` : ""}` : end.kind === "tin" ? "лужение" : "";
  const notes = [caption(ends.a), caption(ends.b)];
  const ink = "#17272b", grey = "#5f7470", cell = (x: number, y: number, label: string, fill = grey) =>
    `<text x="${x}" y="${y}" font-size="11" fill="${fill}">${esc(label)}</text>`;
  // Подписи концов: прежние листы — латиницей «A»/«B», как были выданы; с `endLetters` — «А»/«Б».
  let body = cell(20, head - 6, "Провод") + (ga.zone ? cell(174, head - 6, `Конец ${etkEndLetter(operation, "A", "B", "A")}`) : "") +
    (gb0.zone ? cell(494, head - 6, `Конец ${etkEndLetter(operation, "B", "B", "A")}`) : "") + cell(622, head - 6, "Длина реза"), y = head;
  drawn.forEach((group, gi) => {
    const edgeB = mixed && group.length > 0 ? x0 + (x1 - x0) * Math.max(0.6, group.length / longest) : x1;
    const gb = geo("b", edgeB), top = y;
    if (gi) body += `<line x1="0" y1="${y}" x2="${W}" y2="${y}" stroke="#c9d3d1" stroke-width="1"/>`;
    group.wires.forEach((w) => {
      const cy = y + rowH / 2, c = etkWireColor(w.name || w.art), label = `${str(w.art || w.name)} × ${str(w.qty)}`;
      body += `<rect x="2" y="${cy - 6}" width="12" height="12" rx="3" fill="${c}" stroke="${ink}" stroke-width=".8"/>` +
        `<text x="20" y="${cy + 4}" font-size="11" fill="${ink}"${labelWidth(label) > NAME_ROOM ? ` textLength="${NAME_ROOM}" lengthAdjust="spacingAndGlyphs"` : ""}>${esc(label)}</text>` +
        (ga.zone ? cell(174, cy + 4, endStrip(ends.a), ink) : "") +
        `<rect x="${ga.ins.toFixed(1)}" y="${cy - 4}" width="${(gb.ins - ga.ins).toFixed(1)}" height="8" rx="2.5" fill="${c}" stroke="${ink}" stroke-width=".8"/>` +
        endArt("a", ga, x0, cy) + endArt("b", gb, edgeB, cy) +
        (gb.zone ? cell(494, cy + 4, endStrip(ends.b), ink) : "");
      y += rowH;
    });
    let label: string;
    if (!mixed) {
      const tolerance = etkTolerance(f.cutTolerance);
      label = ws[0].length ? `L = ${str(ws[0].length)} мм${tolerance ? ` ${tolerance}` : ""}` : "L: нет в карте";
    } else if (group.length) {
      const tolerance = cutToleranceFor(f, group.length);
      label = `L = ${lengthText(group.length)} мм${tolerance ? ` ${tolerance}` : ""} · ${lengthText(group.count)} шт.`;
    } else {
      label = "L: нет в карте";
    }
    // Скобка длины на группу проводов: прямая линия с короткими засечками к проводам (не стрелки — это не высота); у
    // одного провода — только подпись.
    const bracket = group.wires.length > 1
      ? `<path data-role="dimension" d="M607,${top + 4} H612 V${y - 4} H607" fill="none" stroke="${ink}" stroke-width="1"/>` : "";
    body += `<g${mixed ? ` data-cut-length="${group.length || ""}"` : ""}><text x="622" y="${((top + y) / 2 + 4).toFixed(1)}" font-size="11" fill="${ink}">${esc(label)}</text>${bracket}</g>`;
  });
  if (notes.some(Boolean) || hidden > 0) {
    const yc = y + 14;
    if (notes[0]) body += cell(176, yc, notes[0]);
    if (notes[1]) body += cell(x1 + 4, yc, notes[1]);
    if (hidden > 0) body += cell(20, yc, `и ещё ${hidden} проводов`);
    y = yc + 4;
  }
  return svg(W, y + 4, body);
}

/** Coax stripping: a cut shows one cable; a standalone stripping operation shows its end. */
export function etkDrawCoax(operation: Row): string {
  const f = obj(operation.fields);
  const a = obj(f.coax), b = obj(f.coaxB);
  if (operation.type === "coaxCut" && (Object.keys(a).length || Object.keys(b).length)) return coaxCutStripSketch(f, operation);
  const sideB = `Сторона ${etkEndLetter(operation, "B")}`;
  if (!Object.keys(a).length) return Object.keys(b).length ? coaxSketch(b, sideB) : "";
  if (!Object.keys(b).length) return coaxSketch(a, "");
  return coaxSketch(a, `Сторона ${etkEndLetter(operation, "A")}`) + coaxSketch(b, sideB);
}

/** One cable, with both ends dimensioned from the conductor tip. Missing ends stay unstripped. */
function coaxCutStripSketch(fields: Row, operation: Row): string {
  const W = 640, edge = 32, span = 184, cy = 166;
  let body = "", error = "";
  (["coax", "coaxB"] as const).forEach((key, side) => {
    const end = obj(fields[key]), mirror = side === 1, tip = mirror ? W - edge : edge, letter = etkEndLetter(operation, side ? "B" : "A");
    const x = (distance: number) => tip + (mirror ? -distance : distance);
    const to = W / 2;
    const band = (layer: string, from: number, until: number, height: number, fill: string) =>
      `<rect data-band="${layer}" x="${Math.min(x(from), x(until))}" y="${cy - height / 2}" width="${Math.abs(until - from)}" height="${height}" fill="${fill}" stroke="#8d9297"/>`;
    if (!Object.keys(end).length) {
      body += band("jacket", 0, Math.abs(to - tip), 36, "#222");
      return;
    }
    const program = coaxStripProgram(end);
    let bounds: Row[], layers: string[];
    if (program) {
      bounds = list(program.boundaries);
      layers = ["conductor", ...bounds.slice(0, -1).map((b) => str(b.layer))];
    } else if (end.dimensionOrder === "HFM" || end.dimensionOrder === "Amphenol") {
      error += `<div class="tr-none">Сторона ${letter}: размеры от торца не заданы — согласовать разделку.</div>`;
      return;
    } else {
      const present = [1, 2, 3].filter((n) => num(end[`l${n}`]) > 0);
      bounds = present.map((n) => ({ value: str(end[`l${n}`]).replace(/\s*мм\s*$/, "") }));
      const flush = present.length === 1 && present[0] === 3;
      layers = flush ? ["braid"] : ["conductor", ...(present.includes(2) && present.includes(3) ? ["dielectric", "braid"] :
        present.includes(2) ? ["braid"] : present.includes(3) ? ["dielectric"] : [])];
      if (!flush && present[0] !== 1) bounds = [];
    }
    if (!bounds.length || layers.some((layer) => !["conductor", "dielectric", "foil", "braid"].includes(layer)) ||
        bounds.some((b, i) => !(num(b.value) > (i ? num(bounds[i - 1].value) : 0)))) {
      error += `<div class="tr-none">Сторона ${letter}: размеры от торца требуют проверки.</div>`;
      return;
    }
    body += `<text data-coax-title x="${tip}" y="22" text-anchor="${mirror ? "end" : "start"}" font-size="14" font-weight="600">${esc(`${letter} — ${coaxEndNames(end).kind || end.connector || "разъём"}`)}</text>`;
    const scale = span / num(bounds[bounds.length - 1].value);
    const heights: Record<string, number> = { conductor: 8, dielectric: 22, foil: 24, braid: 28 };
    const fills: Record<string, string> = { conductor: "#e08a2c", dielectric: "#fbfbf8", foil: "#c2c5b0", braid: "url(#etkBraid)" };
    bounds.forEach((b, i) => {
      const from = i ? num(bounds[i - 1].value) * scale : 0, until = num(b.value) * scale;
      const layer = layers[i], y = cy - 30 - i * 26;
      body += band(layer, from, until, heights[layer], fills[layer]) +
        `<line x1="${x(until)}" y1="${y - 4}" x2="${x(until)}" y2="${cy - heights[layer] / 2}" stroke="#55666b" stroke-width=".7" data-role="extension"/>` +
        dim(Math.min(tip, x(until)), Math.max(tip, x(until)), y, "") +
        `<text x="${tip + (mirror ? -4 : 4)}" y="${y - 6}" text-anchor="${mirror ? "end" : "start"}" font-size="13">${esc([b.value, b.tolerance].filter(Boolean).join(" "))}</text>`;
    });
    body += band("jacket", span, Math.abs(to - tip), 36, "#222") +
      `<line x1="${tip}" y1="${cy - 34 - (bounds.length - 1) * 26}" x2="${tip}" y2="${cy + 20}" stroke="#55666b" stroke-width=".7" data-role="extension"/>`;
  });
  if (error) return error;
  // The two jacket halves meet; the conventional break only shortens the long body on paper.
  body += `<g data-part="break"><path d="M309,143 l-8,46 h30 l8,-46 z" fill="#fff"/>` +
    `<path d="M309,143 l-8,46 M339,143 l-8,46" fill="none" stroke="#17272b" stroke-width="1.4"/></g>`;
  const cut = str(fields.lengthKd).replace(/\s*мм\s*$/i, "").trim();
  let y = cy + 54;
  const lengthDimension = (text: string) => {
    body += [edge, W - edge].map((x) => `<line x1="${x}" y1="${cy + 22}" x2="${x}" y2="${y + 5}" stroke="#55666b" stroke-width=".7" data-role="extension"/>`).join("") + dim(edge, W - edge, y, text);
    y += 34;
  };
  // Резчику нужна только длина реза; L готового изделия и припуски — расчёт технолога (владелец 17.11), не на эскиз.
  if (cut) lengthDimension(`Длина реза = ${mm(cut)}`);
  return svg(W, y - 16, body);
}

/** Use the backend program, or convert raw XYZ fields in older ETK snapshots. */
function coaxStripProgram(c: Row): Row | null {
  if (c.stripProgram && typeof c.stripProgram === "object") return obj(c.stripProgram);
  if (c.dimensionOrder !== "XYZ") return null;
  // Older ETK snapshots have only the raw reference fields: X=L3, Y=L2, Z=L1.
  const raw = ["l3", "l2", "l1"].map((key) => str(c[key]).match(/^\s*(\d+(?:[.,]\d+)?)\s*(?:±\s*(\d+(?:[.,]\d+)?))?\s*(?:мм)?\s*$/));
  const source = raw.map((match, i) => `${"XYZ"[i]} = ${match ? `${match[1]}±${match[2] || "0,2"}` : str(c[["l3", "l2", "l1"][i]])} мм`).join(" · ");
  const [x, y, z] = raw.map((match) => match ? num(match[1]) : 0);
  if (!raw.every(Boolean) || !(x > y && y > 0 && z > 0)) return { boundaries: [], source,
    note: "Программа от торца не рассчитана: проверьте X = L3, Y = L2, Z = L1." };
  const [tx, ty, tz] = raw.map((match) => num(match![2] || "0,2"));
  const value = (n: number) => String(Number(n.toFixed(4))).replace(".", ",");
  return { source, note: "От торца жилы: оболочка X+Z, оплётка Y+Z, диэлектрик Z. Допуски сумм — предельные; контролировать также исходные X/Y/Z.",
    boundaries: [
      { layer: "dielectric", label: "Диэлектрик / жила", value: value(z), tolerance: `±${value(tz)}` },
      { layer: "braid", label: "Оплётка", value: value(y + z), tolerance: `±${value(ty + tz)}` },
      { layer: "jacket", label: "Оболочка", value: value(x + z), tolerance: `±${value(tx + tz)}` },
    ] };
}

function coaxProgramSketch(c: Row, title: string, program: Row): string {
  const bounds = list(program.boundaries);
  // «Не задано» живёт только в допуске Контроля (план ЭТК п.5): предложения с ним из сохранённой сноски не показываем.
  const note = str(program.note).split(/(?<=[.!])\s+/).filter((sentence) => !/не задан/i.test(sentence)).join(" ");
  const description = `<div class="tr-none">Источник: ${esc(program.source)}<br/>${esc(note)}</div>`;
  if (!bounds.length) return `<div class="tr-none">${esc(title)}</div>${description}`;
  const W = 640, x0 = 40, cy = 164 + Math.max(0, bounds.length - 3) * 24, span = 400, end = num(bounds[bounds.length - 1].value);
  if (!(end > 0) || bounds.some((b, i) => !(num(b.value) > (i ? num(bounds[i - 1].value) : 0)))) {
    return `<div class="tr-none">${esc(title)}: проверьте размеры от торца.</div>${description}`;
  }
  const X = (n: number) => x0 + n * span / end;
  let body = `<text data-coax-title x="40" y="22" font-size="20" font-weight="700">${esc(title)}</text>` +
    `<text x="40" y="44" font-size="14">${c.dimensionOrder === "HFM" ? "Конечная геометрия" : "Разделка"} от торца жилы, мм</text>`;
  const bands: Array<[string, number, string]> = [["conductor", 8, "#e08a2c"], ["dielectric", 22, "#fbfbf8"],
    ...(bounds.some((b) => b.layer === "foil") ? [["foil", 24, "#c2c5b0"] as [string, number, string]] : []), ["braid", 28, "url(#etkBraid)"]];
  bounds.forEach((b, i) => {
    const from = i ? num(bounds[i - 1].value) : 0, to = num(b.value), [name, h, fill] = bands[i];
    body += `<rect data-band="${name}" x="${X(from)}" y="${cy - h / 2}" width="${X(to) - X(from)}" height="${h}" fill="${fill}" stroke="#8d9297"/>`;
    const y = cy - 30 - i * 24;
    body += `<line x1="${X(to)}" y1="${y - 4}" x2="${X(to)}" y2="${cy - h / 2}" stroke="#55666b" stroke-width=".7" data-role="extension"/>` +
      dim(x0, X(to), y, "") + `<text x="${x0}" y="${y - 6}" font-size="13">${esc(`${str(b.label)} = ${str(b.value)} ${str(b.tolerance)} мм`)}</text>`;
  });
  body += `<rect data-band="jacket" x="${X(end)}" y="${cy - 18}" width="170" height="36" rx="4" fill="#222"/>` +
    `<text x="525" y="${cy + 4}" text-anchor="middle" font-size="12" fill="#fff">${esc(c.cable || "кабель")}</text>` +
    `<line x1="${x0}" y1="${cy - 30 - (bounds.length - 1) * 24 - 4}" x2="${x0}" y2="${cy + 20}" stroke="#55666b" stroke-width=".7" data-role="extension"/>`;
  return svg(W, cy + 30, body) + description;
}

/** Legacy L1–L3 describe existing steps; an absent L means no step, not a zero-length cut.
    Manufacturer-based programs carry their own layers, source dimensions and qualifications. */
function coaxSketch(c: Row, caption: string): string {
  const program = coaxStripProgram(c);
  if (program) return coaxProgramSketch(c, coaxEndTitle(caption, c), program);
  if (c.dimensionOrder === "HFM" || c.dimensionOrder === "Amphenol") {
    const document = c.dimensionOrder === "HFM" ? "MA_AMV003" : "2FA1-NXSP-C30E2";
    return `<div class="tr-none">${esc(coaxEndTitle(caption, c))}: полная разделка по базам ${document}. ` +
      `Размеры из БД.КОАКС: L1 = ${esc(mm(c.l1))}, L2 = ${esc(mm(c.l2))}, L3 = ${esc(mm(c.l3))}. ` +
      `Не трактовать как три длины от торца; контроль — по чертежу изготовителя и ходу операции.</div>`;
  }
  const keys = ["l1", "l2", "l3"];
  const labels = ["L1", "L2", "L3"];
  const L = keys.map((key) => num(c[key]));
  const has = L.map((v) => v > 0);
  const present = [0, 1, 2].filter((i) => has[i]);
  const ordered = present.every((i, n) => n === 0 || L[i] > L[present[n - 1]]);
  const flush = !has[0] && !has[1] && has[2];
  if ((!has[0] && !flush) || !ordered) {
    return `<div class="tr-none">Размеров разделки нет в базе коакса для ${esc(c.connector || c.cable)}.</div>`;
  }
  const end = L[present[present.length - 1]];
  const W = 640, x0 = 40, span = 400, k = span / end, cy = 104;
  const X = (v: number) => x0 + v * k;
  const xe = X(end);
  const band = (name: string, from: number, to: number, hh: number, fill: string, stroke: string, sw = ".8") =>
    `<rect data-band="${name}" x="${from}" y="${cy - hh / 2}" width="${to - from}" height="${hh}" fill="${fill}" stroke="${stroke}" stroke-width="${sw}"/>`;
  let body = `<rect data-band="jacket" x="${xe}" y="${cy - 18}" width="${W - 30 - xe}" height="36" rx="4" fill="#222"/>` +
    `<text x="${(xe + W - 30) / 2}" y="${cy + 4}" text-anchor="middle" font-size="12" fill="#fff">${esc(c.cable || "кабель")}</text>`;
  if (flush) {
    body += band("braid", x0, xe, 28, "url(#etkBraid)", "#8d9297", "1") +
      `<text x="${x0}" y="${cy + 30}" font-size="12" fill="#5f7470">Жила, диэлектрик и внешний проводник — заподлицо с торцом</text>`;
  } else if (has[1] && has[2]) {
    body += band("braid", X(L[1]), xe, 28, "url(#etkBraid)", "#8d9297", "1") + band("dielectric", X(L[0]), X(L[1]), 22, "#fbfbf8", "#17272b");
  } else if (has[1]) {
    body += band("braid", X(L[0]), xe, 28, "url(#etkBraid)", "#8d9297", "1");
  } else if (has[2]) {
    body += band("dielectric", X(L[0]), xe, 22, "#fbfbf8", "#17272b");
  }
  if (!flush) body += band("conductor", x0, X(L[0]), 8, "#e08a2c", "#17272b");
  present.forEach((i, n) => {
    const y = cy - 30 - n * 24, x = X(L[i]), top = i === 0 ? 8 : i === 1 && !has[2] ? 28 : i === 1 ? 22 : has[1] ? 28 : 22;
    body += `<line x1="${x}" y1="${y - 4}" x2="${x}" y2="${cy - (i === 2 || present.length === 1 ? 18 : top / 2)}" stroke="#55666b" stroke-width=".7" data-role="extension"/>` +
      dim(x0, x, y, `${labels[i]} = ${mm(c[keys[i]])}`);
  });
  body += `<line x1="${x0}" y1="${cy - 30 - (present.length - 1) * 24 - 4}" x2="${x0}" y2="${cy + 20}" stroke="#55666b" stroke-width=".7" data-role="extension"/>`;
  const ds = ["d1", "d2", "d3"].filter((key) => c[key]).map((key) => `${key.toUpperCase()} = ${mm(c[key])}`);
  if (ds.length) body += `<text x="${x0}" y="${cy + 42}" font-size="12" fill="#5f7470">Ø: ${esc(ds.join(" · "))}</text>`;
  // Заголовок рисунка — над ним: какая сторона и под какой разъём разделка (а не мелкая подпись сбоку).
  const title = coaxEndTitle(caption, c);
  // Размер 20: на карточке схемы ПФ (640 → 320 px) заголовок остаётся не мельче 10 px.
  return svg(W, cy + 52 + 36, `<text data-coax-title x="${x0}" y="22" font-size="20" font-weight="700" fill="#17272b">${esc(title)}</text>` +
    `<g transform="translate(0,36)">${body}</g>`);
}

// ── Коакс по операциям (владелец 15.10, ТК КБ1 796К.2: «эскизов нет»): резка кабеля и ТУТ, пайка контакта, корпус,
// надеть ТУТ / втулки, обжать втулку экрана, усадить ТУТ. Рисуются из данных операции (длина реза, размеры разделки
// L1–L3 стороны, ТУТ и втулки), без картинок технолога; выданным ЭТК данные добавляет чтение (etk_builder.fill_generator_chain).
const CX = { jacket: "#222", diel: "#fbfbf8", cu: "#e08a2c", metal: "#d4d9dd", metalEdge: "#8d969c", tube: "#3b4147", ink: "#17272b", muted: "#5f7470" };

const caption = (x: number, y: number, value: string, anchor = "start", weight = 400, fill = CX.muted) =>
  `<text x="${x}" y="${y}" font-size="12" fill="${fill}" text-anchor="${anchor}" font-weight="${weight}">${esc(value)}</text>`;

/** Кабель в оболочке x1..x2 с подписью марки. */
function coaxJacket(x1: number, x2: number, cy: number, label = "", h = 30): string {
  return `<rect x="${x1}" y="${cy - h / 2}" width="${x2 - x1}" height="${h}" rx="3" fill="${CX.jacket}"/>` +
    `<rect x="${x1 + 3}" y="${cy - h / 2 + 3}" width="${Math.max(0, x2 - x1 - 6)}" height="4" rx="2" fill="#fff" opacity=".18"/>` +
    (label ? `<text x="${(x1 + x2) / 2}" y="${cy + 4}" text-anchor="middle" font-size="12" fill="#fff">${esc(label)}</text>` : "");
}

/** Торец коаксиала: оболочка, оплётка, диэлектрик, жила — вид с торца. */
function coaxFace(cx: number, cy: number, r = 26): string {
  return `<circle cx="${cx}" cy="${cy}" r="${r}" fill="${CX.jacket}"/>` +
    `<circle cx="${cx}" cy="${cy}" r="${r * 0.8}" fill="url(#etkBraid)" stroke="${CX.metalEdge}"/>` +
    `<circle cx="${cx}" cy="${cy}" r="${r * 0.64}" fill="${CX.diel}" stroke="${CX.ink}" stroke-width=".8"/>` +
    `<circle cx="${cx}" cy="${cy}" r="${r * 0.16}" fill="${CX.cu}" stroke="${CX.ink}" stroke-width=".6"/>`;
}

/** Трубка (ТУТ) или втулка x1..x2 поверх кабеля. */
function coaxSleeve(x1: number, x2: number, cy: number, h: number, kind: "tube" | "sleeve"): string {
  const fill = kind === "tube" ? CX.tube : CX.metal, edge = kind === "tube" ? CX.ink : CX.metalEdge;
  return `<rect x="${x1}" y="${cy - h / 2}" width="${x2 - x1}" height="${h}" rx="${kind === "tube" ? 5 : 2}" fill="${fill}" stroke="${edge}" stroke-width=".9"/>` +
    `<rect x="${x1 + 3}" y="${cy - h / 2 + 3}" width="${x2 - x1 - 6}" height="4" rx="2" fill="#fff" opacity="${kind === "tube" ? ".2" : ".7"}"/>`;
}

/** Корпус разъёма сбоку x1..x2 (металл), хвостовик справа до x3. */
function coaxBody(x1: number, x2: number, x3: number, cy: number): string {
  return `<path d="M${x1},${cy - 24} L${x2},${cy - 24} L${x2},${cy - 14} L${x3},${cy - 14} L${x3},${cy + 14} L${x2},${cy + 14} L${x2},${cy + 24} L${x1},${cy + 24} z" fill="${CX.metal}" stroke="${CX.metalEdge}" stroke-width="1"/>` +
    `<rect x="${x1 + 4}" y="${cy - 20}" width="${x2 - x1 - 8}" height="5" rx="2" fill="#fff" opacity=".7"/>` +
    [0.3, 0.55].map((f) => `<line x1="${x1 + (x2 - x1) * f}" y1="${cy - 24}" x2="${x1 + (x2 - x1) * f}" y2="${cy + 24}" stroke="${CX.metalEdge}" stroke-width=".8"/>`).join("");
}

/** `source` — операция: в документе с `endLetters` подпись конца из данных («В», «B», «Б») — буквой `etkEndLetter`; в прежних — как
 *  записана. */
function sideCaption(end: Row, source: unknown): string {
  const raw = str(end.side), key = etkEndSide(raw);
  const side = raw ? `Сторона ${key ? etkEndLetter(source, key, raw, raw) : raw}` : "";
  // Тип разъёма известен — «Сторона А — SMA-Male (вилка), артикул»; нет (старые данные) — как было: «Сторона А · артикул».
  return coaxKindTitle(end) ? coaxEndTitle(side, end) : [side, str(end.connector)].filter(Boolean).join(" · ");
}

/** Резка коаксиального кабеля: мерный отрезок с длиной и допуском, торец — вид с торца (рез 90°, слои не смяты). */
function coaxCutSketch(operation: Row): string {
  const f = obj(operation.fields), cable = str(list(operation.components)[0]?.art);
  const tolerance = etkTolerance(f.cutTolerance), length = mm(str(f.lengthKd).replace(/мм$/, ""));
  const cy = 46;
  const body = coaxJacket(40, 470, cy, cable) +
    [40, 470].map((x) => `<line x1="${x}" y1="${cy - 26}" x2="${x}" y2="${cy + 52}" stroke="#55666b" stroke-width=".7" data-role="extension"/>`).join("") +
    dim(40, 470, cy + 46, length ? `L = ${length}${tolerance ? ` ${tolerance}` : ""}` : "L: нет в карте") +
    coaxFace(556, cy) + caption(556, cy + 46, "торец: рез 90°", "middle") + caption(556, cy + 62, "слои не смяты", "middle");
  return svg(640, cy + 74, body);
}

/** Резка ТУТ: отрезок трубки с длиной, сколько отрезков на партию. */
function coaxTutSketch(operation: Row): string {
  const f = obj(operation.fields), part = list(operation.components)[0] || {};
  const length = mm(str(f.lengthKd).replace(/мм$/, "")), cy = 44;
  const amount = str(part.norm) ? `на партию: ${str(part.norm)} ${str(part.unit).replace(/\.$/, "").toLowerCase()}` : "";
  const body = coaxSleeve(160, 440, cy, 30, "tube") +
    `<text x="300" y="${cy + 4}" text-anchor="middle" font-size="12" fill="#fff">${esc(str(part.art) || "ТУТ")}</text>` +
    [160, 440].map((x) => `<line x1="${x}" y1="${cy - 24}" x2="${x}" y2="${cy + 46}" stroke="#55666b" stroke-width=".7" data-role="extension"/>`).join("") +
    dim(160, 440, cy + 40, length ? `L = ${length}` : "L: нет в карте") +
    `<circle cx="540" cy="${cy}" r="22" fill="${CX.tube}"/><circle cx="540" cy="${cy}" r="16" fill="#fff" stroke="${CX.ink}" stroke-width=".6"/>` +
    caption(540, cy + 40, "сечение круглое", "middle") + (amount ? caption(300, cy + 66, amount, "middle") : "");
  return svg(640, cy + (amount ? 76 : 56), body);
}

/** Конец кабеля с разделкой L1–L3 (жила с x0, диэлектрик, оплётка, оболочка) — основа пайки контакта и корпуса. */
function coaxEndGeometry(c: Row, x0: number, span: number) {
  const L = [num(c.l1), num(c.l2), num(c.l3)];
  const ok = L[0] > 0 && L[1] > L[0] && L[2] > L[1];
  const [l1, l2, l3] = ok ? L : [1, 2.4, 4];
  const X = (v: number) => x0 + (v * span) / l3;
  return { ok, x1: X(l1), x2: X(l2), x3: X(l3) };
}

function coaxEndBase(c: Row, x0: number, span: number, cy: number, braidOver = false): string {
  const g = coaxEndGeometry(c, x0, span);
  return coaxJacket(g.x3, 610, cy, str(c.cable)) +
    (braidOver ? "" : `<rect x="${g.x2}" y="${cy - 14}" width="${g.x3 - g.x2}" height="28" fill="url(#etkBraid)" stroke="${CX.metalEdge}"/>`) +
    `<rect x="${g.x1}" y="${cy - 11}" width="${g.x2 - g.x1}" height="22" fill="${CX.diel}" stroke="${CX.ink}" stroke-width=".8"/>` +
    `<rect x="${x0}" y="${cy - 4}" width="${g.x1 - x0}" height="8" fill="${CX.cu}" stroke="${CX.ink}" stroke-width=".6"/>`;
}

/** Центральный контакт на жиле: хвостовик (чашка с припоем или гильза обжима), буртик и рабочая часть влево — у вилки
 *  штырь с фаской, у розетки гнездо: втулка с открытым отверстием со стороны лица, без острия (S2 ревью 23.11). */
function coaxPin(x0: number, xEnd: number, cy: number, solder: boolean, gender: "socket" | "pin" | "unknown"): string {
  const work = gender === "unknown"
    ? `<rect x="${x0 - 74}" y="${cy - 4}" width="48" height="8" rx="1" fill="${CX.metal}" stroke="${CX.metalEdge}"/>`
    : gender === "socket"
    ? `<rect x="${x0 - 80}" y="${cy - 6}" width="54" height="12" fill="${CX.metal}" stroke="${CX.metalEdge}"/>` +
      `<rect data-part="socket-bore" x="${x0 - 80}" y="${cy - 2.5}" width="22" height="5" fill="${CX.tube}"/>` +
      `<line x1="${x0 - 58}" y1="${cy}" x2="${x0 - 44}" y2="${cy}" stroke="${CX.tube}" stroke-width=".8"/>`
    : `<rect x="${x0 - 70}" y="${cy - 3}" width="44" height="6" fill="${CX.metal}" stroke="${CX.metalEdge}"/>` +
      `<path data-part="pin-tip" d="M${x0 - 70},${cy - 3} L${x0 - 80},${cy} L${x0 - 70},${cy + 3} z" fill="${CX.metal}" stroke="${CX.metalEdge}"/>`;
  const barrel = `<rect x="${x0 - 20}" y="${cy - 7}" width="${xEnd - x0 + 20}" height="14" rx="1" fill="${CX.metal}" stroke="${CX.metalEdge}"/>`;
  const join = solder
    ? `<rect x="${x0 - 16}" y="${cy - 3.5}" width="${xEnd - x0 + 12}" height="7" fill="#c9ced3"/><rect x="${x0 - 16}" y="${cy - 1.5}" width="${xEnd - x0 + 12}" height="3" fill="${CX.cu}" opacity=".45"/>`
    : [0.2, 0.45, 0.7].map((k) => `<line x1="${x0 - 20 + (xEnd - x0 + 20) * k}" y1="${cy - 7}" x2="${x0 - 20 + (xEnd - x0 + 20) * k}" y2="${cy + 7}" stroke="${CX.metalEdge}" stroke-width=".8"/>`).join("");
  return `<g data-part="contact" data-state="${gender}">${work}` +
    `<rect x="${x0 - 26}" y="${cy - 8}" width="6" height="16" fill="${CX.metal}" stroke="${CX.metalEdge}"/>${barrel}${join}</g>`;
}

/** Операции конца коаксиала: пайка (обжим) центрального контакта, корпус разъёма, пайка экрана, крышка. */
function coaxEndSketch(operation: Row): string {
  const end = obj(obj(operation.fields).coaxEnd), type = str(operation.type), cy = 70, x0 = 150, span = 300;
  const g = coaxEndGeometry(end, x0, span), xPin = x0 + (g.x1 - x0) * 0.8;
  const crimp = type === "coaxPinCrimp" || /обжим/i.test(str(end.pinType));
  let body = caption(20, 18, sideCaption(end, operation), "start", 600, CX.ink);
  if (type === "coaxSupportCrimp") {
    body += coaxEndBase(end, x0, span, cy) +
      `<rect x="${g.x3 - 20}" y="${cy - 18}" width="60" height="36" rx="2" fill="${CX.metal}" stroke="${CX.metalEdge}"/>` +
      caption(20, cy + 44, "Опорная гильза HFM: установить и обжать после полной разделки") +
      caption(20, cy + 66, "11WS001_A · положение и высота обжима: нет в карте");
    return svg(640, cy + 78, body);
  }
  if (type === "coaxPin" || type === "coaxPinCrimp") {
    body += coaxEndBase(end, x0, span, cy) + coaxPin(x0, xPin, cy, !crimp, contactKind(end)) +
      `<line x1="${xPin}" y1="${cy + 10}" x2="${xPin}" y2="${cy + 34}" stroke="#55666b" stroke-width=".7" data-role="extension"/>` +
      `<line x1="${g.x1}" y1="${cy + 12}" x2="${g.x1}" y2="${cy + 34}" stroke="#55666b" stroke-width=".7" data-role="extension"/>` +
      caption(x0 - 80, cy - 22, `Центральный контакт${contactKind(end) === "unknown" ? "" : ` (${contactName(end)})`}: ${crimp ? "обжать" : "припаять"} на жилу`) +
      caption(g.x1 + 6, cy + 32, g.ok ? "зазор до диэлектрика" : "зазор до диэлектрика: нет в карте");
    if (g.ok) body += caption(x0, cy + 56, `L1 = ${mm(end.l1)} · L2 = ${mm(end.l2)} · L3 = ${mm(end.l3)}`);
    return svg(640, cy + (g.ok ? 66 : 46), body);
  }
  // Монтаж корпуса с прижимом: оплётка по конусу, контакт в изоляторе, гайка затянута — без втулки и обжима.
  if (type === "coaxHousing" && str(end.shield) === "прижим") {
    const art = coaxClampEtk(end, sideCaption(end, operation), "Оплётку расправить по конусу и обрезать, корпус собрать, гайку затянуть");
    return svg(640, art.height, art.body);
  }
  // Корпус, пайка экрана, крышка: разъём СВОЕГО семейства (S1 ревью 23.11) в состоянии после операции — по её коду: контакт во
  // вставке, пластмассовый корпус, уплотнитель и крышка, угловой корпус; без проверенной геометрии — схема с пометкой.
  const code = str(operation.code).toUpperCase();
  const mount: Record<string, string> = {
    coaxHousing: /_HOUSING$/.test(code) ? "Узел вставить в пластмассовый корпус до фиксации" : /_CONTACT$/.test(code)
      ? "Контакт ввести в металлический корпус до фиксации" : "Корпус надвинуть до упора: контакт зафиксирован в изоляторе",
    coaxSolderShield: "Экран припаять к корпусу по окружности",
    coaxCapCrimp: /_RA_CAP$/.test(code) ? "Металлическую крышку запрессовать заподлицо" : "Крышку надеть и обжать",
    coaxCapScrew: /_SEAL$/.test(code) ? "Уплотнитель и крышку установить без перекоса" : "Крышку завернуть до упора",
  };
  if (mount[type]) {
    const art = coaxMountEtk(end, sideCaption(end, operation), mount[type], coaxOpState(type, str(operation.code), end));
    return svg(640, art.height, art.body);
  }
  const tail = g.x3 + 16;
  body += coaxEndBase(end, x0, span, cy, true) + coaxBody(x0 - 90, g.x2, tail, cy) +
    `<path d="M${g.x2},${cy - 14} L${g.x3 + 24},${cy - 17} L${g.x3 + 24},${cy + 17} L${g.x2},${cy + 14} z" fill="url(#etkBraid)" stroke="${CX.metalEdge}"/>`;
  const what: Record<string, string> = {
    coaxHousing: "Корпус надвинуть до упора: контакт зафиксирован в изоляторе",
    coaxSolderShield: "Экран припаять к корпусу по окружности",
    coaxCapCrimp: "Крышку надеть и обжать", coaxCapScrew: "Крышку завернуть до упора",
  };
  body += caption(x0 - 90, cy - 32, what[type] || "Монтаж разъёма") +
    caption(g.x2, cy + 38, "оплётка расправлена по хвостовику, внутрь не завёрнута");
  return svg(640, cy + 48, body);
}

/** Надеть ТУТ / втулки экрана, обжать втулку, усадить ТУТ. */
function coaxPartsSketch(operation: Row): string {
  const p = obj(obj(operation.fields).coaxParts), type = str(operation.type), cy = 62;
  const kind = str(p.kind) === "sleeve" ? "sleeve" : "tube", count = Math.max(1, num(p.count) || 1);
  const clampSides = Array.isArray(p.clampSides) ? p.clampSides.length : 0;
  const name = clampSides >= count && kind === "sleeve" ? "гайка, шайба, уплотнитель, кольцо"
    : clampSides > 0 && kind === "sleeve" ? `${str(p.name) || "втулка экрана"} и гайка, шайба, уплотнитель, кольцо` : str(p.name) || (kind === "tube" ? "ТУТ" : "втулка экрана");
  const what = `${name}${count > 1 ? ` × ${count}` : ""}`;
  if ((type === "coaxInsTut" || type === "coaxInsSleeve") && list(p.ends).length) {
    // Оба конца со своими разъёмами, ТУТ / втулка на оболочке, знак разрыва (владелец 19.10).
    const art = coaxPartsEtk(list(p.ends), kind, name, str(p.offset).trim(), operation);
    return svg(640, art.height + 28, caption(8, 18, `Надеть: ${what}`, "start", 700, CX.ink) + art.body +
      caption(8, art.height + 20, "до монтажа корпусов", "start"));
  }
  if (type === "coaxInsTut" || type === "coaxInsSleeve") {
    const h = kind === "tube" ? 38 : 36, w = kind === "tube" ? 70 : 34;
    let body = coaxJacket(40, 600, cy, str(p.cable));
    const xs = count > 1 ? [150, 600 - 110 - w] : [150];
    xs.forEach((x) => { body += coaxSleeve(x, x + w, cy, h, kind); });
    body += `<line x1="50" y1="${cy + 34}" x2="140" y2="${cy + 34}" stroke="${CX.ink}" stroke-width="1" marker-end="url(#etkA)"/>` +
      (count > 1 ? `<line x1="590" y1="${cy + 34}" x2="${600 - 100}" y2="${cy + 34}" stroke="${CX.ink}" stroke-width="1" marker-end="url(#etkA)"/>` : "") +
      caption(40, 18, `Надеть: ${what}`, "start", 600, CX.ink) +
      caption(320, cy + 52, "до монтажа корпусов, отодвинуть от концов", "middle");
    return svg(640, cy + 62, body);
  }
  // Обжать втулку / усадить ТУТ — у корпуса разъёма: корпус слева, хвостовик с оплёткой, втулка, кабель.
  const bx = 60, tail = 260;
  let body = coaxJacket(tail - 20, 600, cy, str(p.cable)) + coaxBody(bx, 200, tail, cy) +
    `<rect x="200" y="${cy - 16}" width="${tail - 200 + 8}" height="32" fill="url(#etkBraid)" stroke="${CX.metalEdge}"/>`;
  if (type === "coaxShield") {
    body += `<path d="M196,${cy - 19} L${tail + 14},${cy - 19} L${tail + 20},${cy} L${tail + 14},${cy + 19} L196,${cy + 19} L190,${cy} z" fill="${CX.metal}" stroke="${CX.metalEdge}" stroke-width="1"/>` +
      `<line x1="196" y1="${cy - 7}" x2="${tail + 16}" y2="${cy - 7}" stroke="${CX.metalEdge}"/><line x1="196" y1="${cy + 7}" x2="${tail + 16}" y2="${cy + 7}" stroke="${CX.metalEdge}"/>` +
      `<line x1="${(196 + tail) / 2}" y1="${cy - 44}" x2="${(196 + tail) / 2}" y2="${cy - 22}" stroke="${CX.ink}" marker-end="url(#etkA)"/>` +
      `<line x1="${(196 + tail) / 2}" y1="${cy + 44}" x2="${(196 + tail) / 2}" y2="${cy + 22}" stroke="${CX.ink}" marker-end="url(#etkA)"/>` +
      caption(20, 14, `Втулку экрана${count > 1 ? " (с каждой стороны)" : ""} надвинуть до упора в корпус и обжать шестигранником`, "start", 600, CX.ink) +
      caption(300, cy + 40, "волоски оплётки не выступают из-под втулки");
    return svg(640, cy + 52, body);
  }
  body += `<rect x="186" y="${cy - 21}" width="${tail + 120 - 186}" height="42" rx="6" fill="${CX.tube}" opacity=".92" stroke="${CX.ink}"/>` +
    `<text x="${(186 + tail + 120) / 2}" y="${cy + 4}" text-anchor="middle" font-size="12" fill="#fff">${esc(name)}</text>` +
    dim(tail, tail + 120, cy - 30, "на оболочку") +
    caption(20, 14, `Усадить: ${what}`, "start", 600, CX.ink) + caption(186, cy + 40, "заходит на корпус; без складок и пузырей");
  return svg(640, cy + 50, body);
}

/** Эскиз операции коакса без разделки (её рисует etkDrawCoax): по виду операции и её данным. */
export function etkDrawCoaxOp(operation: Row): string {
  const type = str(operation.type), f = obj(operation.fields);
  if (type === "coaxCut" && !Object.keys(obj(f.coax)).length && !Object.keys(obj(f.coaxB)).length) return coaxCutSketch(operation);
  if (type === "coaxCutTut") return list(f.coaxMarks).length && !f.lengthKd ? "" : coaxTutSketch(operation);
  if (Object.keys(obj(f.coaxEnd)).length) return coaxEndSketch(operation);
  if (Object.keys(obj(f.coaxParts)).length) return coaxPartsSketch(operation);
  return "";
}

// ── Резка трубок (владелец 16.10, 713К.4 КБ1: «рисунка нет»): отрезки нарезанных трубок — тёмные скруглённые планки,
// на каждый вид подпись «ТТК 8/2 ×3 · 15 мм». Данные — `fields.tutParts` (если сервер их отдаёт) либо результат операции
// («Трубки нарезаны: ТТК 8/2мм, черная — 3 шт по 15 мм; …», «Трубка X нарезана: 2 шт по 120 мм; …»).
/** `perBatch` — штуки взяты из нормы строки результата (на партию); иначе — из названия или полей (на изделие). */
/** `name` — полное название материала из карты с цветом («ТУТ 3/1,5, белая»), когда оно длиннее короткой подписи `label`. */
export type EtkTubePiece = { label: string; count: number; len: string; perBatch?: boolean; name?: string };

const withName = (label: string, full: string): { name?: string } => {
  const name = full.replace(/\s+/g, " ").trim();
  return name && name !== label ? { name } : {};
};

const TUBE_ROWS = 7;

/** «ТТК 4,8/1,6мм прозрачная…, черная» → «ТТК 4,8/1,6мм»: слова до первого с размером (запятая в размере — не разделитель). */
function tubeLabel(value: string): string {
  const words = value.split(/,\s+/)[0].trim().split(/\s+/);
  const at = words.findIndex((word, index) => index > 0 && /\d/.test(word));
  return (at < 0 ? words : words.slice(0, at + 1)).join(" ");
}

/** «Длина по КД» как она хранится в ЭТК («264мм», выдана сборщиком) — на экран с пробелом перед единицей: «264 мм», как
 *  «±3 мм» рядом (обход 08.12, techcards1:TC-20), десятичная запятая вместо точки: «255.5мм» → «255,5 мм» (обход 21.12,
 *  TC-10). Хранимое значение не меняется — выданные ЭТК не перевыпускаются. */
export function etkLengthKdText(value: unknown): string {
  return str(value).trim().replace(/(\d)\.(\d)/g, "$1,$2").replace(/(\d)\s*(мм|mm)$/i, "$1 мм");
}

/** Отрезки трубок операции резки (`cutTut`): вид, число на изделие и длина; не резка трубок — пусто. */
export function etkTubePieces(operation: Row): EtkTubePiece[] {
  if (str(operation.type) !== "cutTut") return [];
  const own = list(obj(operation.fields).tutParts).map((item) => ({ label: tubeLabel(str(item.art) || str(item.name)), count: num(item.count), len: str(item.len).trim(), ...withName(tubeLabel(str(item.art) || str(item.name)), str(item.art) || str(item.name)) }))
    .filter((piece) => piece.label && piece.count > 0);
  if (own.length) return own;
  // Результат — строка на вид и длину: «ТТК 8/2мм, черная — 15 мм», количество в норме строки (отрезков на партию).
  const byRow = list(operation.result).flatMap((row) => {
    const found = str(row.name).trim().match(/^(.+?)\s+—\s+([\d.,]+)\s+мм$/);
    const count = Number(str(row.norm).replace(",", "."));
    return found && count > 0 ? [{ label: tubeLabel(found[1]), count, len: found[2], perBatch: true, ...withName(tubeLabel(found[1]), found[1]) }] : [];
  });
  if (byRow.length && byRow.length === list(operation.result).length) return byRow;
  const text = str(list(operation.result)[0]?.name);
  const at = text.indexOf(": ");
  if (at < 0) return [];
  const head = text.slice(0, at);
  if (!/^(Трубк|Маркировк)/.test(head)) return [];
  const material = tubeLabel(head.match(/^Трубка\s+(.+?)\s+нарезана$/)?.[1] ?? (head.startsWith("Маркировк") ? "Маркировка" : "Трубка"));
  return text.slice(at + 2).split(/;\s*/).flatMap((chunk) => {
    const found = chunk.trim().match(/^(?:(.+?)\s+—\s+)?(\d+(?:[.,]\d+)?)\s+шт(?:\s+по\s+([\d.,]+)\s+мм)?$/);
    return found ? [{ label: found[1] ? tubeLabel(found[1]) : material, count: Number(found[2].replace(",", ".")), len: found[3] ?? "", ...(found[1] ? withName(tubeLabel(found[1]), found[1]) : {}) }] : [];
  });
}

/** Печать и резка маркировочной трубки (PRINT_MARK_TUBE, маркиратор ZCUT-RT660): трубка печатается текстом и режется.
 *  Выпущенные ЭТК хранят прежний код INS_MARK_TUBE_AUTO — рисунок узнаёт оба. */
const MARK_PRINT_CODE = /^(PRINT_MARK_TUBE|INS_MARK_TUBE_AUTO)/;

/** Printed tape is a set of separate labels; mounting labels still uses the cable sketch. */
export function etkDrawLabelPrint(operation: Row): string {
  const print = [operation.code, operation.tmplHint, operation.opNumber].some((value) => /^PRINT_MARK_LABEL(?:_|$)/.test(str(value).toUpperCase()))
    || operation.opKey === "coaxPrintLabel";
  if (!print) return "";
  const fields = obj(operation.fields);
  let marks = list(fields.marks).length ? list(fields.marks) : list(fields.coaxMarks).length ? list(fields.coaxMarks) : list(operation.marks);
  if (!marks.length && operation.type === "cutTut") {
    // Wire-label printing stores the text and batch quantity in its output rows, not in coax fields.
    // Unlike tube article names, a wire label must retain every word and connection identifier.
    const printedText = (name: string) => /^Маркировка\s+[«"]/.test(name) ? etkMarkText(name) : name;
    marks = list(operation.result).flatMap((row) => {
      const text = printedText(str(row.name).trim().replace(/\s+—\s+[\d.,]+\s+мм$/, ""));
      return text && num(row.norm) > 0 ? [{ text, qty: row.norm }] : [];
    });
    if (!marks.length) marks = list(fields.tutParts).flatMap((part) => {
      const text = str(part.text) || etkMarkText(str(part.art || part.name));
      return text && num(part.count) > 0 ? [{ text, qty: part.count }] : [];
    });
  }
  if (!marks.length) return svg(320, 32, '<text x="8" y="20" font-size="12" fill="#5f7470">Надписи этикеток не заданы</text>');
  const columns = Math.min(3, marks.length), gap = 8, width = (320 - gap * (columns + 1)) / columns;
  const lines = marks.map((mark) => wrapSvgText(str(mark.text) || "Не задано", Math.max(1, Math.floor((width - 12) / 7.2))));
  let body = "", y = 8;
  for (let start = 0; start < marks.length; start += columns) {
    const row = marks.slice(start, start + columns);
    const height = Math.max(...row.map((_, index) => lines[start + index].length)) * 15 + 16;
    row.forEach((mark, index) => {
      const x = gap + index * (width + gap), text = str(mark.text), count = str(mark.qty || mark.count || 1).replace(".", ",");
      body += `<g data-mark-label="${start + index + 1}" aria-label="${esc(text)}"><title>${esc(text)}</title>` +
        `<rect x="${x}" y="${y}" width="${width}" height="${height}" rx="3" fill="#fffef6" stroke="#8a8f94" stroke-width="1"/>` +
        lines[start + index].map((line, at) => `<text x="${x + width / 2}" y="${y + 19 + at * 15}" text-anchor="middle" font-size="12" font-weight="600" fill="#17272b" textLength="${Math.min(width - 12, Array.from(line).length * 7.2)}" lengthAdjust="spacingAndGlyphs">${esc(line)}</text>`).join("") +
        `<text x="${x + width / 2}" y="${y + height + 17}" text-anchor="middle" font-size="12" fill="#17272b">×${esc(count)}</text></g>`;
    });
    y += height + 32;
  }
  return svg(320, y, body);
}

/** Текст на отрезке маркировки: «Маркировка «I3»» → «I3»; без кавычек — пусто. */
export function etkMarkText(label: string): string {
  return label.match(/[«"]([^»"]+)[»"]/)?.[1].trim() ?? "";
}

/** Отрезок маркировочной трубки: светлая планка с напечатанным текстом НА трубке (не тёмная трубка резки), число и длина справа. */
function markPrintFigure(pieces: EtkTubePiece[]): string {
  const shown = pieces.slice(0, TUBE_ROWS), rowH = 38, top = 16;
  const lens = shown.map((piece) => Number(piece.len.replace(",", ".")) || 0), longest = Math.max(1, ...lens);
  let body = "";
  shown.forEach((piece, at) => {
    const cy = top + at * rowH + 12, w = lens[at] ? 60 + (140 * lens[at]) / longest : 110, x1 = 20, x2 = x1 + w;
    const count = Number.isInteger(piece.count) ? String(piece.count) : String(piece.count).replace(".", ",");
    const printed = etkMarkText(piece.label);
    body += `<rect x="${x1}" y="${cy - 12}" width="${w}" height="24" rx="5" fill="#fbfaf5" stroke="#8a8f94" stroke-width="1"/>` +
      `<rect x="${x1 + 4}" y="${cy - 9}" width="${w - 8}" height="3" rx="1.5" fill="#fff" opacity=".8"/>` +
      (printed ? `<text x="${(x1 + x2) / 2}" y="${cy + 5.5}" text-anchor="middle" font-size="16" font-weight="700" fill="${CX.ink}">${esc(printed)}</text>` : "") +
      `<text x="${x2 + 12}" y="${cy + 5}" font-size="14" fill="${CX.ink}" font-weight="600">${esc(piece.label)} ×${count}${piece.len ? ` · ${esc(mm(piece.len))}` : ""}</text>`;
  });
  const more = pieces.length - shown.length;
  if (more > 0) body += caption(20, top + shown.length * rowH + 12, `и ещё ${more}`);
  return svg(640, top + shown.length * rowH + (more > 0 ? 24 : 4), body);
}

/** Нарезанные трубки: планка на вид, длина планки — по длине отрезка. Маркировочная трубка с печатью — светлые отрезки с текстом. */
export function etkDrawTubeCut(operation: Row): string {
  const pieces = etkTubePieces(operation);
  if (!pieces.length) return "";
  if (MARK_PRINT_CODE.test(str(operation.code).toUpperCase()) || MARK_PRINT_CODE.test(str(operation.tmplHint).toUpperCase())) return markPrintFigure(pieces);
  const shown = pieces.slice(0, TUBE_ROWS), rowH = 34, top = 14;
  const lens = shown.map((piece) => Number(piece.len.replace(",", ".")) || 0), longest = Math.max(1, ...lens);
  let body = "";
  shown.forEach((piece, at) => {
    const cy = top + at * rowH + 12, w = lens[at] ? 70 + (150 * lens[at]) / longest : 120;
    const count = Number.isInteger(piece.count) ? String(piece.count) : String(piece.count).replace(".", ",");
    body += coaxSleeve(20, 20 + w, cy, 22, "tube") +
      `<line x1="${20 + 12}" y1="${cy - 11}" x2="${20 + 12}" y2="${cy + 11}" stroke="#fff" stroke-width="1" opacity=".35"/>` +
      `<line x1="${20 + w - 12}" y1="${cy - 11}" x2="${20 + w - 12}" y2="${cy + 11}" stroke="#fff" stroke-width="1" opacity=".35"/>` +
      `<text x="${20 + w + 12}" y="${cy + 5}" font-size="14" fill="${CX.ink}" font-weight="600">${esc(piece.label)} ×${count}${piece.len ? ` · ${esc(mm(piece.len))}` : ""}</text>`;
  });
  const more = pieces.length - shown.length;
  if (more > 0) body += caption(20, top + shown.length * rowH + 12, `и ещё ${more}`);
  return svg(640, top + shown.length * rowH + (more > 0 ? 24 : 4), body);
}

/** Что измеряют шаги «Контроль» карты — одни слова для рисунка обжима и для таблицы «Проверить» (etkSheetModel.ts). */
export const ETK_CHECK_HEIGHT = /высот\S*\s+(?:опрессовк|обжим|обжат)/i;
export const ETK_CHECK_PULL = /разрыв|pull[\s-]*test|усили\S*\s+отрыв/i;

/** Слова «не измеряют»: «измерить невозможно», «не измеряется», «не контролируют», «не проверяют». */
const NOT_MEASURED = /невозможн|не\s+(?:из|за)мер|не\s+контролир|не\s+проверя|не\s+подлежит/i;

/** Текст шага меряет величину: слова величины стоят в отрезке (по «;», «—», «.»), где не сказано, что её не измеряют
 *  («…высоту обжима измерить невозможно (ГОСТ …) — проверить, что гнездо матрицы…» — высоту не измеряют). */
export function etkMeasuresText(text: string, pattern: RegExp): boolean {
  return text.split(/;|\s[—–]\s|(?<=[.!?])\s+/).some((part) => pattern.test(part) && !NOT_MEASURED.test(part));
}

/** Карта операции меряет величину: есть шаг «Контроль», где она названа и не отрицается. */
export function etkCardMeasures(operation: Row, pattern: RegExp): boolean {
  return list(obj(operation.card).steps).some((step) => str(step.kind).trim() === "Контроль" && etkMeasuresText(str(step.text), pattern));
}
const cardMeasures = etkCardMeasures;

/** Норма в подписи рисунка обжима: значение (с пометкой `mark`: «расч.» у расчётной, «по сумме» у проводов вместе) или предупреждение «нет нормы» с подсказкой технологу —
 *  только там, где величину меряют (`measured`); не меряют и нормы нет — подписи нет вовсе. */
function crimpNorm(x: number, y: number, label: string, value: string, mark: string, color: string, measured: boolean): string {
  if (value) return `<text x="${x}" y="${y}" font-size="12" fill="${color}">${esc(label)}: ${esc(value)}${mark ? ` ${mark}` : ""}</text>`;
  if (!measured) return "";
  return `<text x="${x}" y="${y}" font-size="12" fill="#b3261e">${esc(label)}: ⚠ нет нормы<title>Нет нормы обжима в справочнике терминалов для этого сечения</title></text>`;
}

/** Опрессовка предизолированного наконечника (РПИ-М, НВИ, НКИ, НШВИ, гильза ГС): по коду карты операции
 *  `PRS_НКИ/НВИ/РПИ`, `PRS_НШВИ`; кода нет — по артикулам терминалов в нормах обжима. Открытый контакт с «юбками» и окном
 *  таким наконечникам не подходит: обжим закрыт манжетой, высоту через неё не измеряют. */
export function etkIsLugCrimp(operation: Row): boolean {
  if (/^PRS_(?:НКИ|НВИ|РПИ|НШВИ)/i.test(str(operation.code).trim())) return true;
  const arts = etkCrimpEnds(obj(operation.fields)).map((entry) => entry.art.trim()).filter(Boolean);
  return arts.length > 0 && arts.every((art) => /^(?:РПИ|НВИ|НКИ|НШВИ|ГС)(?![A-Za-zА-Яа-я])/i.test(art));
}

/** Цвет манжеты по сечению: 0,5–1,5 красная, 1,5–2,5 синяя, 4–6 жёлтая; сечений несколько с разными цветами, нет сечения
 *  или оно вне ряда — манжета серая (цвет не выдумывается). Несколько проводов в наконечнике — по их сечению вместе: 2×0,75 мм² — это 1,5. */
export function etkLugCuffColor(sections: string[]): { name: string; fill: string } | null {
  const colours = sections.map((text) => {
    const value = contactMm2(text);
    if (value == null) return null;
    if (value >= 0.5 && value <= 1.5) return { name: "красная", fill: "#d9473f" };
    if (value > 1.5 && value <= 2.5) return { name: "синяя", fill: "#3a6fc4" };
    if (value >= 4 && value <= 6) return { name: "жёлтая", fill: "#e6c12e" };
    return null;
  });
  if (!colours.length || colours.some((item) => !item) || new Set(colours.map((item) => item!.name)).size > 1) return null;
  return colours[0];
}

/** Эскиз обжима предизолированного наконечника: провод в изоляции → манжета → зона обжима на металлической гильзе под ней
 *  → контактная часть. Отрыв — из карты, высоты обжима на эскизе нет. */
function etkDrawLugCrimp(operation: Row): string {
  const f = obj(operation.fields), edge = "#17272b", cy = 70;
  const entries = etkCrimpEnds(f);
  const cuff = etkLugCuffColor([...new Set(entries.map((entry) => (entry.section ?? "").trim()).filter(Boolean))]);
  const showPull = !!str(f.pullForce).trim() || etkCardMeasures(operation, ETK_CHECK_PULL);
  const calcPull = !!str(f.pullForceNote).trim() || entries.some((entry) => entry.pullForceNote);
  const call = (x: number, px: number, py: number, text: string) =>
    `<line data-role="leader" x1="${x}" y1="${cy - 34}" x2="${px}" y2="${cy + py}" stroke="#9aa7ad" stroke-width=".8"/>` +
    `<circle cx="${px}" cy="${cy + py}" r="1.8" fill="#9aa7ad"/>` +
    `<text x="${x}" y="${cy - 40}" text-anchor="middle" font-size="11" fill="#5f7470">${text}</text>`;
  const body = '<defs><linearGradient id="etkLugIns" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#8e9ca5"/><stop offset="1" stop-color="#4d5b64"/></linearGradient>' +
      '<linearGradient id="etkLugTin" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#f4f6f7"/><stop offset=".5" stop-color="#d2d7db"/><stop offset="1" stop-color="#a9b1b7"/></linearGradient></defs>' +
    `<rect x="24" y="${cy - 9}" width="150" height="18" rx="4" fill="url(#etkLugIns)" stroke="${edge}" stroke-width=".8"/>` +
    `<rect x="172" y="${cy - 4}" width="40" height="8" fill="url(#etkLugTin)" stroke="${edge}" stroke-width=".6"/>` +
    `<rect data-part="cuff" x="150" y="${cy - 15}" width="190" height="30" rx="6" fill="${cuff?.fill ?? "#aab4ba"}" fill-opacity=".85" stroke="${edge}" stroke-width=".9"/>` +
    `<rect data-part="crimp-zone" x="238" y="${cy - 17}" width="56" height="34" rx="2" fill="none" stroke="${edge}" stroke-width="1" stroke-dasharray="4 3"/>` +
    `<path d="M338,${cy - 8} L372,${cy - 8} L384,${cy - 12} L384,${cy + 12} L372,${cy + 8} L338,${cy + 8} z" fill="url(#etkLugTin)" stroke="${edge}" stroke-width=".8"/>` +
    `<rect x="384" y="${cy - 12}" width="64" height="24" rx="3" fill="url(#etkLugTin)" stroke="${edge}" stroke-width=".9"/>` +
    `<circle cx="424" cy="${cy}" r="6" fill="#fff" stroke="${edge}" stroke-width=".8"/>` +
    call(72, 84, -9, "изоляция провода") + call(196, 200, -15, "манжета" + (cuff ? ` · ${cuff.name}` : "")) + call(292, 266, -17, "зона обжима") + call(416, 416, -12, "контактная часть") +
    crimpNorm(24, cy + 44, "Отрыв", f.pullForce ? pullText(str(f.pullForce)) : "", calcPull ? "расч." : "", edge, showPull);
  return svg(560, cy + (showPull ? 54 : 30), body);
}

/** Опрессовка: обжатый открытый контакт сбоку, высота обжима и отрыв из БД.ТЕР (etkDrawCrimp_). */
export function etkDrawCrimp(operation: Row): string {
  const f = obj(operation.fields);
  if (!("crimpHeight" in f) || operation.type !== "prsTerm") return "";
  if (etkIsLugCrimp(operation)) return etkDrawLugCrimp(operation);
  const cy = 84, tin = "url(#etkTin)", edge = "#17272b";
  // Норма не из таблицы производителя (запись обжима с пометкой «расчётная: …», «по сумме сечений …») — рядом со значением короткая пометка.
  const entries = etkCrimpEnds(f);
  // Пометка — только у того значения, которое показано: у записи с другой высотой (другое сечение) своя норма.
  const same = (shown: unknown, own: unknown) => str(shown).trim() !== "" && str(shown).trim() === str(own).trim();
  const showHeight = !!str(f.crimpHeight).trim() || cardMeasures(operation, ETK_CHECK_HEIGHT);
  const showPull = !!str(f.pullForce).trim() || cardMeasures(operation, ETK_CHECK_PULL);
  // Высота проводов вместе — предположение: чем она подтверждается, стоит на рисунке целиком, своей строкой. В строке нормы несколько высот («2×20 AWG: 1,30; 20 AWG: 1,00») или одна у проводов
  // с разными пометками — каждая запись своей строкой: слово у числа не сказало бы, чья пометка. Расчётная — словом, полный текст стоит в таблице чисел рядом.
  const isSum = (note = "") => figureMark(note) === "по сумме";
  const shown = entries.filter((entry) => same(f.crimpHeight, entry.crimpHeight)), heightNotes = [str(f.crimpHeightNote).trim(), ...shown.map((entry) => entry.crimpHeightNote ?? "")].filter(Boolean);
  const held = entries.filter((entry) => entry.crimpHeight?.trim());
  const apart = held.some((entry) => entry.crimpHeightNote) && (!shown.length || new Set(shown.map((entry) => entry.crimpHeightNote ?? "")).size > 1);
  const whose = (entry: EtkCrimpEnd) => [new Set(held.map((item) => item.ends.join())).size > 1 ? endsText(entry.ends, operation) : "", entry.section || entry.wire].filter(Boolean).join(", ");
  const sums = [...new Set(apart ? held.map((entry) => `${whose(entry)}: ${heightText(entry.crimpHeight!, isSum(entry.crimpHeightNote) ? entry.crimpHeightNote : markWord(entry.crimpHeightNote))}`)
    : heightNotes.filter(isSum).map((note) => `Высота ${note}`))].flatMap((line) => (line.length > 88 ? line.split(/ (?=\((?:по сумме|расчётная))/) : [line])); // три провода с сечениями в ширину рисунка не входят
  const calcPull = !!str(f.pullForceNote).trim() || entries.some((entry) => entry.pullForceNote && same(f.pullForce, entry.pullForce));
  const ln = (x1: number, y1: number, x2: number, y2: number, extra = "") =>
    `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="${edge}" stroke-width=".8"${extra}/>`;
  const P = (d: string, fill?: string | null, sw?: string) => `<path d="${d}" fill="${fill || "none"}" stroke="${edge}" stroke-width="${sw || ".8"}"/>`;
  const call = (x: number, ty: number, px: number, py: number, text: string) => {
    const y1 = ty < py ? ty + 4 : ty - 12;
    return `<line data-role="leader" x1="${x}" y1="${y1}" x2="${px}" y2="${py}" stroke="#9aa7ad" stroke-width=".8"/>` +
      `<circle cx="${px}" cy="${py}" r="1.8" fill="#9aa7ad"/>` +
      `<text x="${x}" y="${ty}" text-anchor="middle" font-size="11" fill="#5f7470">${text}</text>`;
  };
  const grad = (id: string, stops: Array<[number, string]>) =>
    `<linearGradient id="${id}" x1="0" y1="0" x2="0" y2="1">${stops.map(([offset, color]) => `<stop offset="${offset}" stop-color="${color}"/>`).join("")}</linearGradient>`;
  const y = (d: number) => cy + d;
  const body = "<defs>" + grad("etkTin", [[0, "#f4f6f7"], [0.45, "#d2d7db"], [1, "#a9b1b7"]]) +
      grad("etkIns", [[0, "#8e9ca5"], [0.5, "#6b7c86"], [1, "#4d5b64"]]) +
      grad("etkCu", [[0, "#eba66e"], [0.5, "#c87533"], [1, "#94511e"]]) + "</defs>" +
    `<rect x="24" y="${y(-9)}" width="236" height="18" rx="5" fill="url(#etkIns)" stroke="${edge}" stroke-width=".8"/>` +
    `<rect x="258" y="${y(-5)}" width="96" height="10" fill="url(#etkCu)" stroke="${edge}" stroke-width=".6"/>` +
    [-2.5, 0, 2.5].map((d, i) => `<line x1="260" y1="${y(d)}" x2="${355 + (i % 2) * 3}" y2="${y(d)}" stroke="#7a3f14" stroke-width=".6"/>`).join("") +
    `<rect x="188" y="${y(11)}" width="200" height="4" fill="${tin}" stroke="${edge}" stroke-width=".6"/>` +
    `<rect x="182" y="${y(12)}" width="7" height="2.5" fill="${tin}" stroke="${edge}" stroke-width=".5"/>` +
    P(`M198,${y(-12)} Q220,${y(-17)} 242,${y(-12)} L244,${y(12)} L196,${y(12)} z`, tin) +
    P(`M204,${y(-13)} q2,-9 10,-7 q5,2 2,7`, tin) + P(`M236,${y(-13)} q-2,-9 -10,-7 q-5,2 -2,7`, tin) +
    ln(220, y(-15), 220, y(10), ' stroke-dasharray="2 2" stroke-opacity=".5" data-role="hidden"') +
    P(`M290,${y(-9)} Q314,${y(-12)} 338,${y(-9)} L338,${y(12)} L290,${y(12)} z`, tin) +
    P(`M290,${y(-9)} L283,${y(-13)} L283,${y(12)} L290,${y(12)}`, tin, ".7") +
    ln(292, y(-5), 336, y(-5), ' stroke-width=".6"') +
    P(`M338,${y(11)} L362,${y(11)} L378,${y(-6)} L387,${y(-6)} L387,${y(15)} L338,${y(15)} z`, tin, ".6") +
    `<rect x="386" y="${y(-14)}" width="132" height="30" rx="1.5" fill="${tin}" stroke="${edge}" stroke-width=".9"/>` +
    ln(386, y(-9), 518, y(-9), ' stroke-width=".5" stroke-opacity=".6"') +
    P(`M456,${y(-14)} L426,${y(-26)} L422,${y(-23)} L448,${y(-14)} z`, tin) +
    `<rect x="424" y="${y(-13)}" width="34" height="3" fill="#6d767b"/>` +
    `<rect x="468" y="${y(-3)}" width="36" height="10" rx="2" fill="#8d969c" stroke="${edge}" stroke-width=".5"/>` +
    P(`M470,${y(6)} Q486,${y(-2)} 502,${y(4)}`, null, ".7") +
    P(`M518,${y(-14)} L525,${y(-8)} L525,${y(10)} L518,${y(16)}`, tin) +
    call(80, 30, 80, cy - 9, "изоляция") +
    call(210, 30, 214, cy - 17, "обжим по изоляции") +
    call(312, 30, 304, cy - 9, "обжим по жиле") +
    call(468, 30, 468, cy - 14, "контактная часть · фиксатор") +
    call(262, cy + 38, 264, cy + 3, "окно") +
    call(356, cy + 38, 350, cy + 3, "выход жил") +
    (showHeight ? `<line x1="326" y1="${cy - 20}" x2="326" y2="${cy + 20}" stroke="#55666b" stroke-width=".7" data-role="extension"/>` +
      `<line x1="326" y1="${cy - 9}" x2="326" y2="${cy + 12}" stroke="${edge}" marker-start="url(#etkA)" marker-end="url(#etkA)"/>` : "") +
    crimpNorm(300, cy + 62, "Высота обжима по жиле", apart ? "по сечениям" : f.crimpHeight ? `${str(f.crimpHeight)} мм` : "", apart ? "" : figureMark(heightNotes.find(isSum) ?? heightNotes[0] ?? ""), edge, showHeight) +
    crimpNorm(24, cy + 62, "Отрыв", f.pullForce ? pullText(str(f.pullForce)) : "", calcPull ? "расч." : "", edge, showPull) +
    sums.map((line, at) => `<text x="536" y="${cy + 80 + at * 14}" text-anchor="end" font-size="11" fill="#5f7470" data-role="note">${esc(line)}</text>`).join("");
  return svg(560, showHeight || showPull ? cy + (sums.length ? 76 + sums.length * 14 : 72) : cy + 50, body);
}

/** Корпус разъёма по раскладке семейства: вид со стороны проводов (etkHousing_ → рисунок серии). {w, h, body} от (x, y). */
export function etkHousingSvg(hs: EtkHousing, x: number, y: number, s: number, byPin: Record<number, string> | null) {
  return connectorFace(hs, x, y, s, byPin);
}

/** Что у корпуса сверху — только подтверждённое листом производителя (hs.roof); метка ▽ и окна снизу — как в базе. */
function roofCaption(hs: EtkHousing): string {
  const roof = hs.roof, mark = hs.latch === "mark" ? ", метка ▽ сверху, над контактом 1" : "";
  if (roof?.kind === "latch") {
    // Сторона пары по листу (hs.mate.lock): у вилки и розетки одной серии на крыше разное — плечо, упор или окно.
    const lock = hs.mate?.lock, ends = roof.at === "ends", two = roof.at === "pair";
    const what = lock === "catch" ? (ends ? "упоры замка по торцам" : "упор замка") : lock === "window" ? (two ? "окна замка" : "окно замка")
      : ends ? "замок-плечи по торцам" : hs.body?.hood ? "рычаг замка" : "защёлка";
    // JST SMP: плечи по торцам ряда — крепление в панель, не замок пары (eSM с. 1).
    const wings = hs.body?.wings ? ", плечи крепления в панель по торцам" : "";
    return `, ${what} сверху${wings}${mark}`;
  }
  // JST PH/EH/ZH, Connfly DS1066: торец рисует окна фиксаторов на нижней грани (connectorArt bodyFace) — подпись та же.
  if (roof?.kind === "slots") return `${roof.at === "keys" ? ", кнопки поляризации сверху" : hs.latch === "windows" ? ", окна фиксаторов снизу" : ", окна фиксаторов сверху"}${mark}`;
  return mark || (hs.latch === "windows" ? ", окна фиксаторов снизу" : "");
}

const CAPTION_COLUMNS = 100;

/** Подпись корпуса: «артикул · серия, шаг · вид …» — до 100 знаков в строке (11 px, рисунок 640 ед.), дальше по словам. */
function housingCaption(hs: EtkHousing): string[] {
  return wrapSvgText(`${str(hs.art)} · ${str(hs.title)}${hs.pitch ? `, шаг ${String(hs.pitch).replace(".", ",")} мм` : ""}` +
    (hs.kind === "lug" || hs.kind === "banana" || hs.kind === "barrel" ? "" : ` · вид со стороны проводов${roofCaption(hs)}`), CAPTION_COLUMNS);
}

export function housingWarn(hs: EtkHousing): string {
  return hs.conf === "high" ? "" : `⚠ нумерация не сверена с чертежом производителя${hs.note ? ` — ${hs.note}` : ""}`;
}

/** Монтаж в разъём — ровно два вида (владелец 17.10: «оставить два вида: сверху и со стороны монтажа»): торец со стороны
 *  проводов крупно (номера контактов и цвета проводов) и корпус, развёрнутый видом сверху (только прямоугольные корпуса);
 *  объёмной картинки здесь нет — она только на лице карточки серии в каталоге. Ниже легенда «конт. — провод»
 *  (etkDrawHousingOp_). Без распиновки в генераторе — список проводов «контакт по КД». */
export function etkDrawHousingOp(operation: Row): string {
  const hs = operation.housing as EtkHousing, names: Record<number, string> = {}, byPin: Record<number, string> = {}, ws = list(obj(operation.fields).wires);
  // Многожильный кабель: цвет жилы в контакте (build_config) — на торце и в легенде; без цвета — по наименованию провода.
  ws.forEach((w) => (Array.isArray(w.pins) ? w.pins as number[] : []).forEach((p) => {
    const name = str(w.art || w.name), core = pinCoreName(w, p);
    const net = pinCoreNet(w, p);
    names[p] = `${core ? `${name}, ${core}` : name}${net ? ` · ${net}` : ""}`;
    byPin[p] = pinCoreColor(w, p) || name;
  }));
  const warn = housingWarn(hs), W = 640, warnLines = warn.length > 110 ? wrapSvgText(warn, 110) : warn ? [warn] : [];
  const captionLines = housingCaption(hs), shift = 12 * (captionLines.length - 1);
  const top = 30 + shift + (warnLines.length > 1 ? 28 : warn ? 16 : 0);
  const pictureW = 150, faceArea = W - pictureW - 70;
  const round = hs.kind === "round" || hs.kind === "barrel";
  const s = round ? 22 : Math.max(16, Math.min(46, faceArea / connectorFaceUnits(hs) / 1.15));
  const g = etkHousingSvg(hs, 0, 0, s, byPin);
  const x0 = Math.max(24, (faceArea - g.w) / 2 + 12);
  let body = captionLines.map((line, at) => `<text x="20" y="${16 + at * 12}" font-size="11" fill="#5f7470">${esc(line)}</text>`).join("") +
    warnLines.map((line, at) => `<text x="20" y="${32 + shift + at * 12}" font-size="10.5" fill="#b3261e">${esc(line)}</text>`).join("") +
    `<g transform="translate(${x0},${top + 6})">${g.body}</g>`;
  let right = 0;
  // Строка серии · шаг · контакты не шире правой колонки (не обрезается краем рисунка): по словам в несколько строк.
  const summaryLines = wrapSvgText(connectorSummary(hs), 30);
  const view = connectorTopView(hs, pictureW, 130, byPin);
  if (view) {
    const vy = top + 6;
    body += `<g transform="translate(${W - pictureW / 2 - 20 - view.w / 2},${vy})">${view.body}</g>` +
      `<text x="${W - pictureW / 2 - 20}" y="${vy + view.h + 14}" text-anchor="middle" font-size="10" fill="#5f7470">вид сверху, провода снизу</text>` +
      summaryLines.map((line, at) => `<text x="${W - pictureW / 2 - 20}" y="${vy + view.h + 27 + at * 12}" text-anchor="middle" font-size="10" fill="#5f7470">${esc(line)}</text>`).join("");
    right = view.h + 28 + summaryLines.length * 12;
  } else {
    body += summaryLines.map((line, at) => `<text x="${W - pictureW / 2 - 20}" y="${top + 30 + at * 12}" text-anchor="middle" font-size="10" fill="#5f7470">${esc(line)}</text>`).join("");
  }
  let ly = top + Math.max(g.h + 6, right) + 22;
  const wired = Object.keys(byPin).map(Number).sort((a, b) => a - b);
  // Гнёзда без провода названы «пусто»: до четырёх — строками легенды, больше — одной строкой «пусто: 2–4, 7, 9» под ней
  // (у большого разъёма десяток строк «пусто» вытесняет провода с экрана; по гнёздам их показывает таблица присоединений).
  const free = wired.length ? etkEmptyCavities(hs, wired) : [];
  const emptyPins = free.length <= 4 ? free : [];
  const pins = [...wired, ...emptyPins].sort((a, b) => a - b);
  if (pins.length) {
    const stripes: Record<number, string> = {};
    ws.forEach((w) => (Array.isArray(w.pins) ? w.pins as number[] : []).forEach((p) => { const own = pinCoreStripe(w, p); if (own) stripes[p] = own; }));
    const legend = pinLegend(pins, (pin) => names[pin], pinPeers(obj(operation.fields), operation), ly, (pin) => byPin[pin], (pin) => stripes[pin] || "", emptyPins);
    body += legend.body;
    ly += legend.h;
    if (free.length > 4) {
      wrapSvgText(`${ETK_EMPTY_CAVITY}: ${pinRanges(free)}`, 96).forEach((line) => {
        body += `<text x="40" y="${ly + 1}" font-size="11" fill="#5f7470">${esc(line)}</text>`;
        ly += 15;
      });
    }
  } else {
    const none = noPinoutList(ws, ly);
    body += none.body;
    ly = none.bottom;
  }
  return svg(W, ly + 4, body);
}

const NO_PINOUT = "Распиновки нет в карте — провода без контактов";

/** Красная строка «Распиновки нет в карте» и под ней провода: цвет и «наименование × штук», не больше двенадцати. */
function noPinoutList(ws: Row[], top: number, title = NO_PINOUT): { body: string; bottom: number } {
  let body = `<text x="40" y="${top}" font-size="11" fill="#b3261e">${title}:</text>`;
  ws.slice(0, 12).forEach((w, i) => {
    const cx = 40 + (i % 2) * 300, cy = top + 18 + Math.floor(i / 2) * 17;
    body += `<rect x="${cx}" y="${cy - 9}" width="12" height="12" fill="${etkWireColor(w.art || w.name)}" stroke="#17272b" stroke-width=".6"/>` +
      `<text x="${cx + 18}" y="${cy + 1}" font-size="11" fill="#17272b">${esc(`${str(w.art || w.name)} × ${str(w.qty || 1)}`)}</text>`;
  });
  return { body, bottom: top + 18 + Math.ceil(Math.min(ws.length, 12) / 2) * 17 };
}

/** Пайка, где гнёзд нет: наконечник и банан — контакт один, сросток — провода соединяются между собой. */
const SOLDER_NO_CAVITIES = new Set(["SDR_НК", "SDR_BANANA", "SDR_W_W"]);

/** Сечение провода, мм², из названия — как `etk_builder._wire_section`: число перед «мм», иначе первое отдельное число; имя с
 *  AWG без «мм» — неизвестно. */
function nameSection(name: string): number | null {
  const found = name.match(/(\d+(?:[.,]\d+)?)\s*мм/)
    ?? (/AWG/i.test(name) ? null : name.match(/(?<![\p{L}\p{N}_,.])(\d+(?:[.,]\d+)?)(?![\p{L}\p{N}_,.])/u));
  return found ? Number(found[1].replace(",", ".")) : null;
}

/** Что известно о контактах пайки на разъём, когда в самой операции они названы не все. */
export type EtkSolderPinout = {
  /** Записанные в документе вне операции — «V — провод; GND — провод»; нет — "". */
  recorded: string;
  /** Провода без контакта нигде. */
  missing: string[];
  /** Контакта нет ни у одного провода. */
  all: boolean;
};

/** Контакты каждого провода пайки, как их знает лист: из самой операции, без них — из связей операции и из записанных в
 *  документе (`fields.recordedPinout`, withCoreColors; `record` — взятая запись); нигде нет — пусто. Одна функция для строки
 *  «Распиновка», чипа, печатей и рисунка «Пайка на разъём»: они не расходятся. */
export function etkSolderWireContacts(operation: Row): Array<{ wire: Row; contacts: string[]; record?: EtkRecordedContact }> {
  const fields = obj(operation.fields);
  const links = list(fields.links).filter((link) => num(link.pin));
  const records = list(fields.recordedPinout) as unknown as EtkRecordedContact[];
  // Каждая запись — одному проводу: две строки одного названия с одной записью — вторая без контакта.
  const take = <T extends { wire?: unknown }>(pool: T[], wire: Row) => {
    const at = pool.findIndex((item) => !str(item.wire).trim() || etkSameWire(wire, item.wire));
    return at < 0 ? undefined : pool.splice(at, 1)[0];
  };
  return list(fields.wires).map((wire) => {
    const own = Array.isArray(wire.pins) ? (wire.pins as unknown[]).map(Number).filter((pin) => pin > 0) : [];
    if (own.length) return { wire, contacts: own.map(String) };
    const link = take(links, wire);
    if (link) return { wire, contacts: [String(num(link.pin))] };
    const record = take(records, wire);
    return record ? { wire, contacts: [record.pins], record } : { wire, contacts: [] };
  });
}

/** Пайка на разъём, где проводников (провод × жилы кабеля) больше одного, а в операции контакт назван не у каждого провода:
 *  записанные вне операции (`fields.recordedPinout`, withCoreColors; связи операции) и провода без контакта. Силовая пара (как
 *  `etk_builder._power_pair`: одна-две строки проводов сечением от 1 мм²) — полярность несёт цвет жил, номеров не ждут. Операции
 *  «× N» показывают пробелы своей таблицей концов. Ничего из этого — null. */
export function etkSolderPinout(operation: Row): EtkSolderPinout | null {
  if (str(operation.type) !== "solderConn" || etkIsGroupOp(operation)) return null;
  const housing = obj(operation.housing);
  if (SOLDER_NO_CAVITIES.has(str(operation.code).trim()) || ["lug", "banana", "barrel"].includes(str(housing.kind)) || num(housing.n) === 1) return null;
  const fields = obj(operation.fields), wires = list(fields.wires);
  const units = wires.reduce((sum, w) => sum + (num(w.qty) || 1) * Math.max(1, num(w.cores)), 0);
  const powerPair = wires.length <= 2 && wires.every((w) => (nameSection(str(w.name || w.art)) ?? 0) >= 1);
  if (units <= 1 || powerPair) return null;
  const resolved = etkSolderWireContacts(operation);
  const recorded = resolved.flatMap(({ record }) => (record ? [`${record.pins} — ${record.wire}`] : []));
  const missing = resolved.filter(({ contacts }) => !contacts.length).map(({ wire }) => str(wire.name || wire.art).trim());
  return recorded.length || missing.length ? { recorded: recorded.join("; "), missing, all: missing.length === wires.length } : null;
}

/** Та же красная строка, что у монтажа в колодку: есть рисунок пайки — полосой над ним (лужение и трубки на нём остаются), нет
 *  (проводов больше шести) — торец колодки, без колодки в справочнике — список проводов. Контакта нет не у всех проводов —
 *  строка называет те, у которых его нет. */
function withNoPinout(figure: string, operation: Row, { missing, all }: EtkSolderPinout): string {
  const PARTLY = "Нет контакта в карте у проводов";
  let base = figure;
  if (!base) {
    const wires = list(obj(operation.fields).wires);
    // Торец колодки сам пишет «Распиновки нет в карте», когда в операции нет ни одного контакта, — годится, когда их нет нигде.
    if (operation.housing && (all || wires.some((w) => Array.isArray(w.pins) && w.pins.length))) base = etkDrawHousingOp(operation);
    if (base && all) return base;
    if (!base) {
      const shown = all ? wires : wires.filter((w) => missing.includes(str(w.name || w.art).trim()));
      const none = noPinoutList(shown, 16, all ? NO_PINOUT : PARTLY);
      return svg(640, none.bottom + 4, none.body);
    }
  }
  const box = base.match(/viewBox="0 0 ([\d.]+) ([\d.]+)"/);
  if (!box || (all && base.includes(NO_PINOUT))) return base;
  const width = Number(box[1]), row = Math.round(width / 40), size = Math.round(width / 50);
  const lines = wrapSvgText(all ? NO_PINOUT : `${PARTLY}: ${missing.join(", ")}`, Math.floor((width - 2 * size) / (size * 0.6)));
  const inner = Math.round(width / 20) - 8 + (lines.length - 1) * row, band = inner + 8;
  const open = base.indexOf(">") + 1, close = base.lastIndexOf("</svg>");
  return base.slice(0, open).replace(box[0], `viewBox="0 0 ${width} ${Number(box[2]) + band}"`) +
    `<rect data-part="no-pinout" x="1" y="1" width="${width - 2}" height="${inner}" rx="6" fill="#fdecea" stroke="#b91c1c" stroke-width="1.5"/>` +
    lines.map((line, at) => `<text x="${size}" y="${Math.round((inner - (lines.length - 1) * row) / 2 + size * 0.36) + at * row}" font-size="${size}" font-weight="700" fill="#a8231a">${esc(line)}</text>`).join("") +
    `<g transform="translate(0,${band})">${base.slice(open, close)}</g></svg>`;
}

/** Распиновка: торец разъёма с пронумерованными контактами и легендой (etkDrawPinout_). */
export function etkDrawPinout(operation: Row): string {
  const f = obj(operation.fields);
  if (operation.housing && operation.type === "insTerm") return etkDrawHousingOp(operation);
  if (!f.pinout) return "";
  const byPin: Record<number, Row> = {};
  let max = 0;
  list(f.wires).forEach((w) => (Array.isArray(w.pins) ? w.pins as number[] : []).forEach((p) => { byPin[p] = w; if (p > max) max = p; }));
  if (!max) return "";
  const W = 640, cw = Math.min(40, 560 / max), x0 = (W - cw * max) / 2, y0 = 34;
  let body = `<text x="${x0}" y="16" font-size="11" fill="#5f7470">${esc(str(operation.connector) || "Разъём")} — вид со стороны контактов</text>`;
  for (let p = 1; p <= max; p++) {
    const x = x0 + (p - 1) * cw, w = byPin[p];
    body += `<rect x="${x}" y="${y0}" width="${cw}" height="${cw}" fill="#fff" stroke="#17272b" stroke-width="1.2"/>` +
      (w ? `<rect x="${x + cw * 0.22}" y="${y0 + cw * 0.22}" width="${cw * 0.56}" height="${cw * 0.56}" fill="${pinCoreColor(w, p) || etkWireColor(w.art || w.name)}" stroke="#17272b" stroke-width=".8"/>`
        + stripeMark(pinCoreStripe(w, p), x + cw * 0.22, y0 + cw * 0.22, cw * 0.56) : "") +
      `<text x="${x + cw / 2}" y="${y0 - 5}" text-anchor="middle" font-size="${cw < 22 ? 9 : 11}" fill="#17272b">${p}</text>`;
  }
  const used = Object.keys(byPin).map(Number).sort((a, b) => a - b);
  const ly = y0 + cw + 20;
  const legend = pinLegend(used, (pin) => [str(byPin[pin].art || byPin[pin].name), pinCoreName(byPin[pin], pin)].filter(Boolean).join(", "), pinPeers(f, operation), ly,
    (pin) => pinCoreColor(byPin[pin], pin) || str(byPin[pin].art || byPin[pin].name), (pin) => pinCoreStripe(byPin[pin], pin));
  return svg(W, ly + legend.h + 6, body + legend.body);
}

/** Другой конец провода из генератора (fields.links, etk_builder._links): контакт → «→ X5:3» / «← X1:1» (обозначение
 *  по КД, без него — артикул и ключ разъёма, etkEndName). */
function pinPeers(fields: Row, source?: unknown): Record<number, string[]> {
  const out: Record<number, string[]> = {};
  list(fields.links).forEach((link) => {
    const peer = obj(link.peer), pin = num(link.pin);
    if (!pin || !(peer.end || peer.label || peer.conn)) return;
    (out[pin] ||= []).push(`${link.dir === "from" ? "←" : "→"} ${etkEndName(peer, undefined, source)}`);
  });
  return out;
}

/** Легенда «конт. — провод» под торцом разъёма; с соединениями — в одну колонку, другой конец провода жирным. */
/** Полоса двухцветной жилы на квадрате цвета: нижний правый треугольник вторым цветом («белый/синий»). */
function stripeMark(stripe: string, x: number, y: number, size: number): string {
  return stripe ? `<path d="M${x + size} ${y} L${x + size} ${y + size} L${x} ${y + size} Z" fill="${stripe}" stroke="#17272b" stroke-width=".6"/>` : "";
}

/** Номера подряд — диапазоном: [2, 3, 4, 7, 9, 12, 13] → «2–4, 7, 9, 12, 13» (пара подряд остаётся парой чисел). */
export function pinRanges(pins: number[]): string {
  const parts: string[] = [];
  for (let at = 0; at < pins.length;) {
    let end = at;
    while (end + 1 < pins.length && pins[end + 1] === pins[end] + 1) end += 1;
    if (end - at >= 2) parts.push(`${pins[at]}–${pins[end]}`);
    else for (let single = at; single <= end; single += 1) parts.push(String(pins[single]));
    at = end + 1;
  }
  return parts.join(", ");
}

/** Гнёзда корпуса без провода: у корпуса с известным числом гнёзд (`housing.n`) — номера от 1 до n, которых нет среди занятых;
 *  число гнёзд неизвестно — пусто (гнёзда не выдумываются). */
export function etkEmptyCavities(housing: unknown, used: number[]): number[] {
  const count = Math.round(num(obj(housing).n));
  if (count < 1 || count > 200) return [];
  return Array.from({ length: count }, (_, at) => at + 1).filter((pin) => !used.includes(pin));
}

/** Слово для гнезда без провода — в таблице присоединений и в легенде рисунка. */
export const ETK_EMPTY_CAVITY = "пусто";

function pinLegend(pins: number[], wireOf: (pin: number) => string, peers: Record<number, string[]>, y: number,
  paintOf: (pin: number) => string = wireOf, stripeOf: (pin: number) => string = () => "", emptyPins: number[] = []): { body: string; h: number } {
  const cols = pins.some((pin) => peers[pin]) ? 1 : 2;
  const body = pins.map((pin, i) => {
    const cx = 40 + (i % cols) * 300, cy = y + Math.floor(i / cols) * 17, wire = wireOf(pin);
    if (emptyPins.includes(pin)) {
      return `<rect x="${cx}" y="${cy - 9}" width="12" height="12" fill="none" stroke="#17272b" stroke-width=".6" stroke-dasharray="2 1.5"/>` +
        `<text x="${cx + 18}" y="${cy + 1}" font-size="11" fill="#5f7470">конт. ${pin} — ${ETK_EMPTY_CAVITY}</text>`;
    }
    return `<rect x="${cx}" y="${cy - 9}" width="12" height="12" fill="${etkWireColor(paintOf(pin))}" stroke="#17272b" stroke-width=".6"/>` + stripeMark(stripeOf(pin), cx, cy - 9, 12) +
      `<text x="${cx + 18}" y="${cy + 1}" font-size="11" fill="#17272b">конт. ${pin} — ${esc(wire)}` +
      (peers[pin] ? ` <tspan font-weight="700" fill="#00554f">${esc(peers[pin].join(", "))}</tspan>` : "") + "</text>";
  }).join("");
  return { body, h: Math.ceil(pins.length / cols) * 17 };
}

export const ETK_CONNECTION_COLUMNS = ["№", "Провод", "Откуда", "Конт.", "Куда", "Конт."];

/** Конец связи в таблице соединений: ключ генератора («В1») — именем буквой документа `source` (etkEndKeyName); имя сростка по
 *  чертежу — как есть. */
function connectionEnd(end: Row, source?: unknown): string {
  return [[end.kind === "splice" ? str(end.end) : etkEndKeyName(source, str(end.end)), str(end.label)].filter(Boolean).join(" "), str(end.conn)].filter(Boolean).join(" · ");
}

/** Таблица соединений сборки (документ ЭТК `connections`, etk_builder._connections) строками — экран и печать. Экран на
 *  корпус (etk_builder._case_rows: конца «откуда» нет, у конца «куда» `case`) — «LiYCY 4x0,5 · экран → А1 · DB9, корпус». */
export function etkConnectionRows(value: unknown, source?: unknown): string[][] {
  return list(value).map((item, i) => {
    const from = obj(item.from), to = obj(item.to);
    if (to.case === true) return [String(i + 1), str(item.wire), "", "", connectionEnd(to, source), "корпус"];
    return [String(i + 1), str(item.wire), connectionEnd(from, source), str(from.pin), connectionEnd(to, source), str(to.pin)];
  });
}

/** A versioned export is authoritative, including an intentionally empty connection list. */
export function etkPhysicalConfig(document: unknown): Row | null {
  const config = obj(obj(document).build_config);
  return config.topologyVersion === 1 ? config : null;
}

export function etkMaterialLabel(value: unknown): string {
  const material = obj(value);
  return [...new Set([str(material.art), str(material.name)].filter(Boolean))].join(" · ");
}

/** Human labels never stringify the physical end reference or expose endpoint UUIDs. */
export function etkPhysicalEndLabel(value: unknown, config: Row = {}): string {
  const end = obj(value);
  switch (end.kind) {
    case "pin": {
      const op = list(config.ops).find((op) => op.epId === end.epId);
      const pins = list(config.physicalConnections).flatMap((link) => [obj(link.from), obj(link.to)])
        .filter((at) => at.kind === "pin");
      const ordinal = [...new Set(pins.map((at) => at.epId))].indexOf(end.epId);
      // Имя по ключу («Б1») совпало с обозначением другого разъёма по чертежу — со стороной: иначе два разъёма читаются одним.
      const key = str(op?.epKey), name = etkEndKeyName(config, key);
      const taken = !str(end.label) && etkEndLettersAB(config) && pins.some((at) => at.epId !== end.epId && str(at.label).trim() === name);
      const own = taken ? `${name} (сторона ${etkEndLetter(config, etkEndSide(key.charAt(0)) || "A")})` : name;
      const designation = str(end.label) || own || (ordinal >= 0 ? `XS${ordinal + 1}` : "");
      return ["Контакт разъёма", designation, str(end.conn)].filter(Boolean).join(" · ");
    }
    case "splice": return ["Сросток", str(end.label) || etkSpliceLabel(end.spliceId, config)].filter(Boolean).join(" · ");
    case "free": return "Свободный конец";
    case "lug": return ["Наконечник", etkMaterialLabel(end.material)].filter(Boolean).join(" · ");
    default: return "Не задано";
  }
}

function etkSpliceLabel(id: unknown, config: Row): string {
  const ends = list(config.physicalConnections).flatMap((link) => [obj(link.from), obj(link.to)]);
  return str(ends.find((end) => end.kind === "splice" && end.spliceId === id)?.label) || "Без обозначения";
}

/** Stable wire index and unit identify a segment independently of list order. */
export function etkPhysicalSegmentLabel(value: unknown): string {
  const end = obj(value);
  const idx = Number(end.idx), unit = Number(end.unit);
  return Number.isInteger(idx) && idx >= 0 && Number.isInteger(unit) && unit >= 0
    ? `${idx + 1}.${unit + 1}` : "Не задано";
}

export function etkPhysicalRefLabel(value: unknown, config: Row): string {
  const end = obj(value), side = etkEndLetter(config, end.side === "B" ? "B" : "A");
  const segment = list(config.physicalConnections).find((link) => link.idx === end.idx && link.unit === end.unit);
  const at = segment && obj(end.side === "B" ? segment.to : segment.from);
  return `Участок ${etkPhysicalSegmentLabel(end)}, конец ${side}${at ? ` · ${etkPhysicalEndLabel(at, config)}${at.kind === "pin" ? `, конт. ${str(at.pin)}` : ""}` : ""}`;
}

export function etkDocumentConnectionRows(document: unknown): string[][] {
  const config = etkPhysicalConfig(document);
  if (!config) return etkConnectionRows(obj(document).connections, document);
  return list(config.physicalConnections).map((link) => {
    const from = obj(link.from), to = obj(link.to);
    return [etkPhysicalSegmentLabel(link), `${link.shield ? "Экран · " : ""}${str(link.wire)}`,
      etkPhysicalEndLabel(from, config), from.kind === "pin" ? str(from.pin) : "",
      etkPhysicalEndLabel(to, config), to.kind === "pin" ? str(to.pin) : ""];
  });
}

export const ETK_TUBE_COLUMNS = ["Материал", "Длина, мм", "Кол-во, шт.", "Размещение", "Когда надеть", "Через какой конец"];

export function etkTubeTargetLabel(value: unknown, config: Row): string {
  const target = obj(value);
  if (target.kind === "splice") return `На сросток · ${etkSpliceLabel(target.spliceId, config)}`;
  if (target.kind === "branch" || target.kind === "cup") {
    return `${target.kind === "cup" ? "На чашку" : "На ветвь"} · ${etkPhysicalRefLabel(target.end, config)}`;
  }
  return "Не задано";
}

export function etkTubePlacementRows(document: unknown): string[][] {
  const config = etkPhysicalConfig(document);
  if (!config) return [];
  return list(config.tubePlacements).map((tube) => [etkMaterialLabel(tube.material),
    str(tube.lengthMm).replace(".", ","), str(tube.count), etkTubeTargetLabel(tube.target, config),
    tube.phase === "preload" ? "До соединения" : tube.phase === "afterJoin" ? "После соединения" : "Не задано",
    tube.preloadEnd ? etkPhysicalRefLabel(tube.preloadEnd, config) : ""]);
}

/** Свивка: пары двумя синусоидами в их цветах, шаг — размером (etkDrawTwist_). */
export function etkDrawTwist(operation: Row): string {
  const t = obj(obj(operation.fields).twist);
  if (!Object.keys(t).length) return "";
  const pairs = str(t.pairs).split("\n").map((s) => s.replace(/^\d+\)\s*/, "").split(" + "))
    .filter((p) => p.length === 2).slice(0, 3);
  if (!pairs.length) return "";
  const W = 640, x0 = 40, x1 = 560, per = (x1 - x0) / 4, rowH = 54;
  let body = "";
  pairs.forEach((p, r) => {
    const cy = 30 + r * rowH;
    [0, 1].forEach((k) => {
      let d = "";
      for (let x = x0; x <= x1; x += 4) {
        const y = cy + 9 * Math.sin((x - x0) / per * 2 * Math.PI + k * Math.PI);
        d += `${x === x0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
      }
      body += `<path d="${d}" fill="none" stroke="#17272b" stroke-width="6.5" stroke-linecap="round"/>` +
        `<path d="${d}" fill="none" stroke="${etkWireColor(p[k])}" stroke-width="5" stroke-linecap="round"/>`;
    });
    body += `<text x="${x1 + 12}" y="${cy - 2}" font-size="10.5" fill="#17272b">${esc(p[0])}</text>` +
      `<text x="${x1 + 12}" y="${cy + 11}" font-size="10.5" fill="#17272b">${esc(p[1])}</text>`;
  });
  const yd = 30 + pairs.length * rowH - 16;
  body += `<line x1="${x0}" y1="${yd - 18}" x2="${x0}" y2="${yd + 4}" stroke="#55666b" stroke-width=".7" data-role="extension"/>` +
    `<line x1="${x0 + per}" y1="${yd - 18}" x2="${x0 + per}" y2="${yd + 4}" stroke="#55666b" stroke-width=".7" data-role="extension"/>` +
    dim(x0, x0 + per, yd, t.pitch ? `шаг ${str(t.pitch)} мм` : "шаг: нет в карте");
  return svg(W + 180, yd + 12, body);
}

/* ── Коаксиал под пайку с оплётками на контакты (G4, 17.12) ───────────────────────────────────────────
 * Только у операций с новыми полями генератора правил 3: резка с `strip.braidA/braidB`, скрутка с экраном «на контакты …»,
 * пайка с `shieldBundle`. У прежних карт этих полей нет — их рисунки не меняются. */

const COAX_GAP_FILL = "#d7322d";
/** Границы ступеней на рисунке от торца: жила, диэлектрик, оплётка (условно). */
const COAX_REACH = [44, 114, 184];
/** Ступени конца коаксиала от торца: L1 — диэлектрик снят (жила открыта), L2 — оплётка снята, L3 — оболочка снята. */
type CoaxStep = { key: "L1" | "L2" | "L3"; layer: string; value: string };
function coaxSteps(strip: Row, key: "a" | "b"): CoaxStep[] {
  const up = key === "a" ? "A" : "B";
  return [
    { key: "L1", layer: "диэлектрик", value: str(strip[`core${up}`]).trim() },
    { key: "L2", layer: "оплётка", value: str(strip[`braid${up}`]).trim() },
    { key: "L3", layer: "оболочка", value: str(key === "a" ? strip.lenA : strip.lenB).trim() },
  ];
}
/** Резка коаксиала с разделкой под пайку: есть оплётка стороны в `strip` (генератор G4). */
export function etkIsCoaxBraidCut(operation: Row): boolean {
  const strip = obj(obj(operation.fields).strip);
  return /^cutWire/.test(str(operation.type)) && ("braidA" in strip || "braidB" in strip);
}
const stepText = (step: CoaxStep) => `${step.key} ${step.layer} — ${step.value ? mm(step.value) : ETK_NOT_SET}`;

/** Конец коаксиала: ступени от торца (жила, диэлектрик, оплётка, оболочка) — `tip` торец, `dir` 1 — вправо. */
function coaxEndArt(tip: number, dir: 1 | -1, cy: number, steps: CoaxStep[] | null, jacketTo: number): string {
  const seg = (from: number, until: number, h: number, fill: string, stroke: string, layer: string) => {
    const x1 = tip + dir * from, x2 = tip + dir * until;
    return `<rect data-band="${layer}" x="${Math.min(x1, x2)}" y="${cy - h / 2}" width="${Math.abs(x2 - x1)}" height="${h}" fill="${fill}" stroke="${stroke}" stroke-width=".8"/>`;
  };
  const end = Math.abs(jacketTo - tip);
  if (!steps) return seg(0, end, 30, "#222", "#222", "jacket");
  // Ступени нарисованы условно, не в масштабе (размеров у РК 50-0,6-23 в карте нет).
  return seg(COAX_REACH[2], end, 30, "#222", "#222", "jacket") + seg(COAX_REACH[1], COAX_REACH[2], 24, "url(#etkBraid)", "#8d9297", "braid")
    + seg(COAX_REACH[0], COAX_REACH[1], 16, "#fbfbf8", "#17272b", "dielectric") + seg(0, COAX_REACH[0], 5, "#e08a2c", "#a85f17", "conductor");
}

/** Рисунок резки с разделкой коаксиала: обе стороны ступенями, у каждой ступени L1–L3 с размером («нет в карте» красным),
 *  длина реза с допуском. */
export function etkDrawCoaxBraidCut(operation: Row): string {
  if (!etkIsCoaxBraidCut(operation)) return "";
  const f = obj(operation.fields), strip = obj(f.strip), W = 760, cy = 136, left = 40, right = W - 40;
  const wire = list(f.wires)[0], name = str(wire?.art || wire?.name).trim();
  let body = name ? `<text x="${left}" y="22" font-size="14" font-weight="600">${esc(name)}</text>` : "";
  (["a", "b"] as const).forEach((key) => {
    const tip = key === "a" ? left : right, dir = key === "a" ? 1 : -1;
    const steps = strip[key] ? coaxSteps(strip, key) : null;
    body += coaxEndArt(tip, dir, cy, steps, W / 2);
    const letter = etkEndLetter(operation, key === "a" ? "A" : "B");
    body += `<text x="${tip + (key === "a" ? -14 : 14)}" y="${cy + 5}" text-anchor="middle" font-size="14" font-weight="700">${letter}</text>`;
    (steps || []).forEach((step, i) => {
      // Размер — стрелка от торца до границы ступени, подпись над ней от торца (не на линии).
      const reach = COAX_REACH[i], y = cy - 30 - i * 26, x = tip + dir * reach, gap = !step.value;
      body += `<line x1="${x}" y1="${y - 4}" x2="${x}" y2="${cy - 8}" stroke="#55666b" stroke-width=".7" data-role="extension"/>` +
        `<line data-role="dimension" x1="${Math.min(tip, x)}" y1="${y}" x2="${Math.max(tip, x)}" y2="${y}" stroke="#17272b" stroke-width="1" marker-start="url(#etkA)" marker-end="url(#etkA)"/>` +
        // На размере — только «L1»: подпись в пролёте своей ступени, выносные линии длинных ступеней её не пересекают.
        `<text x="${tip + dir * reach / 2}" y="${y - 5}" text-anchor="middle" font-size="12.5" font-weight="600"${gap ? ` fill="${COAX_GAP_FILL}"` : ""}>${step.key}</text>`;
    });
    // Размеры — списком под рисунком, своя колонка у стороны: «L1 диэлектрик — 3 мм», нет размера — красным «нет в карте».
    (steps || []).forEach((step, i) => {
      const gap = !step.value;
      body += `<text data-step="${key.toUpperCase()}${step.key}" x="${key === "a" ? left : W / 2 + 20}" y="${cy + 100 + i * 20}" font-size="13"${gap ? ` fill="${COAX_GAP_FILL}" font-weight="600"` : ""}>${esc(`${letter}: ${stepText(step)}`)}</text>`;
    });
    if (steps) body += [["жила", 22], ["диэлектрик", 79], ["оплётка", 149]].map(([word, at]) =>
      `<text x="${tip + dir * Number(at)}" y="${cy + 30}" text-anchor="middle" font-size="11" fill="#55666b">${word}</text>`).join("");
    body += `<line x1="${tip}" y1="${cy - 30 - ((steps?.length || 1) - 1) * 26 - 8}" x2="${tip}" y2="${cy + 22}" stroke="#55666b" stroke-width=".7" data-role="extension"/>`;
  });
  body += `<g data-part="break"><path d="M${W / 2 - 15},${cy - 22} l-8,44 h30 l8,-44 z" fill="#fff"/>` +
    `<path d="M${W / 2 - 15},${cy - 22} l-8,44 M${W / 2 + 15},${cy - 22} l-8,44" fill="none" stroke="#17272b" stroke-width="1.4"/></g>`;
  const lengths = etkCutLengths(f), length = lengths.length === 1 ? lengths[0].length : 0;
  const tolerance = length ? cutToleranceFor(f, length) : "";
  if (length) body += dim(left, right, cy + 64, `Длина реза ${String(length).replace(".", ",")} мм${tolerance ? ` ${tolerance}` : ""}`);
  const rows = Math.max(...(["a", "b"] as const).map((key) => (strip[key] ? 3 : 0)));
  return svg(W, rows ? cy + 100 + (rows - 1) * 20 + 14 : cy + 78, body);
}

/** Экран «на контакты …» скрутки (генератор G4, `fields.shield.note`): контакты, доля на контакт и способ. */
export function etkBraidContacts(operation: Row): { contacts: string; share: string; method: string } | null {
  const note = str(obj(obj(operation.fields).shield).note).trim();
  const hit = /^на контакты\s+([\d,\s]+?)\s*\(([^)]*)\)\s*:\s*(.+)$/.exec(note);
  return str(operation.type) === "stripCable" && hit ? { contacts: hit[1].trim(), share: hit[2].trim(), method: hit[3].trim() } : null;
}
const methodOpen = (method: string) => !method.trim() || method.trim().toLowerCase() === "не задано";
function methodLine(x: number, y: number, method: string): string {
  return methodOpen(method)
    ? `<rect x="${x}" y="${y - 16}" width="360" height="24" rx="4" fill="#fdecea" stroke="${COAX_GAP_FILL}"/>` +
      `<text data-method="open" x="${x + 10}" y="${y + 1}" font-size="13" font-weight="700" fill="${COAX_GAP_FILL}">Способ не задан — ЭТК не выпускается</text>`
    : `<text data-method="set" x="${x}" y="${y}" font-size="13">Способ: <tspan font-weight="700">${esc(method)}</tspan></text>`;
}

/** Скрутка оплёток в вывод: один конец — оплётка снята с диэлектрика и скручена в вывод, «× N» концов, ниже — контакты,
 *  на которые идут выводы, и способ («не задано» — красной плашкой). */
export function etkDrawBraidTwist(operation: Row, ctx: FigContext = {}): string {
  const braids = etkBraidContacts(operation);
  if (!braids) return "";
  const own = list(obj(ctx.config).ops).find((op) => str(op.opKey) === str(operation.opKey));
  const n = Math.round(num(own?.tutCount));
  const W = 760, cy = 92, tip = 560;
  // Конец: оболочка слева, оплётка распущена и скручена в вывод вниз, диэлектрик и жила — вправо до торца.
  let body = `<rect data-band="jacket" x="40" y="${cy - 15}" width="300" height="30" fill="#222"/>` +
    `<rect data-band="dielectric" x="340" y="${cy - 8}" width="170" height="16" fill="#fbfbf8" stroke="#17272b" stroke-width=".8"/>` +
    `<rect data-band="conductor" x="510" y="${cy - 2.5}" width="50" height="5" fill="#e08a2c" stroke="#a85f17" stroke-width=".8"/>` +
    `<path data-band="braid-lead" d="M344,${cy + 10} C380,${cy + 40} 420,${cy + 52} 470,${cy + 58}" fill="none" stroke="#8d9297" stroke-width="9" stroke-linecap="round"/>` +
    `<path d="M344,${cy + 10} C380,${cy + 40} 420,${cy + 52} 470,${cy + 58}" fill="none" stroke="#5b6266" stroke-width="1.2" stroke-dasharray="3 3"/>` +
    `<text x="482" y="${cy + 62}" font-size="13">оплётка скручена в вывод</text>` +
    `<text x="60" y="${cy - 26}" font-size="12.5" fill="#55666b">оболочка</text><text x="370" y="${cy - 16}" font-size="12.5" fill="#55666b">диэлектрик</text>` +
    `<text x="${tip + 8}" y="${cy + 4}" font-size="12.5" fill="#55666b">жила</text>` +
    (n > 1 ? `<text data-times x="${W - 40}" y="${cy - 26}" text-anchor="end" font-size="22" font-weight="700">× ${n}</text>` : "");
  const y = cy + 104;
  body += `<text x="40" y="${y}" font-size="13.5">Выводы — на контакты <tspan font-weight="700">${esc(braids.contacts)}</tspan>${braids.share ? ` (${esc(braids.share)})` : ""}</text>` +
    methodLine(40, y + 30, braids.method);
  return svg(W, y + 46, body);
}

/** Пайка с оплётками на контакты: чашка контакта D-Sub с жилой и вывод оплёток к своим контактам, способ. */
export function etkDrawBraidSolder(operation: Row): string {
  const bundle = obj(obj(operation.fields).shieldBundle);
  if (str(operation.type) !== "solderConn" || !Object.keys(bundle).length) return "";
  const contacts = str(bundle.contacts).trim(), method = str(bundle.method).trim();
  const W = 760, cy = 86;
  const cup = (x: number, label: string, tag: string) => `<g data-cup="${tag}"><rect x="${x}" y="${cy - 30}" width="46" height="60" rx="3" fill="#d9b25a" stroke="#7a5a17"/>` +
    `<path d="M${x + 46},${cy - 12} h40 a12,12 0 0 1 0,24 h-40 z" fill="#e9c877" stroke="#7a5a17"/>` +
    `<text x="${x + 23}" y="${cy + 50}" text-anchor="middle" font-size="12.5">${esc(label)}</text></g>`;
  let body = cup(40, "контакт по таблице", "core") +
    `<rect data-band="conductor" x="104" y="${cy - 2.5}" width="60" height="5" fill="#e08a2c" stroke="#a85f17" stroke-width=".8"/>` +
    `<rect data-band="dielectric" x="164" y="${cy - 8}" width="90" height="16" fill="#fbfbf8" stroke="#17272b" stroke-width=".8"/>` +
    `<rect data-band="braid" x="254" y="${cy - 11}" width="46" height="22" fill="url(#etkBraid)" stroke="#8d9297" stroke-width=".8"/>` +
    `<rect data-band="jacket" x="300" y="${cy - 15}" width="190" height="30" fill="#222"/>` +
    `<text x="110" y="${cy - 18}" font-size="12.5">жила — в чашку</text>` +
    cup(560, `контакт ${contacts.split(/,\s*/)[0] || "…"}`, "braid") +
    `<path data-band="braid-lead" d="M276,${cy + 10} C340,${cy + 60} 520,${cy + 44} 646,${cy + 2}" fill="none" stroke="#8d9297" stroke-width="8" stroke-linecap="round"/>` +
    `<text x="420" y="${cy + 66}" font-size="12.5">вывод оплёток</text>`;
  const y = cy + 104;
  body += `<text x="40" y="${y}" font-size="13.5">Оплётки экранов — на контакты <tspan font-weight="700">${esc(contacts || ETK_NOT_SET)}</tspan></text>` +
    methodLine(40, y + 30, method);
  return svg(W, y + 46, body);
}

/** «Надеть детали корпуса» (генератор G4, `housingOn` строки сборки): детали корпуса из состава надеты на кабель и
 *  сдвинуты от концов, концы ещё не распаяны. Без `housingOn` (прежние карты) — рисунка здесь нет. */
export function etkDrawHousingOn(operation: Row, ctx: FigContext = {}): string {
  if (str(operation.type) !== "insTut") return "";
  const own = list(obj(ctx.config).ops).find((op) => str(op.opKey) === str(operation.opKey));
  const parts = list(own?.housingOn).filter((part) => str(part.art).trim());
  if (!parts.length) return "";
  const W = 760, cy = 96;
  const bySide = (side: string) => parts.filter((part) => (str(part.side) === "B" ? "B" : "A") === side);
  // Пучок кабелей с разрывом; концы веером — без разъёма, не распаяны.
  let body = `<rect data-band="bundle" x="150" y="${cy - 11}" width="460" height="22" rx="3" fill="#2b2f31"/>` +
    `<g data-part="break"><path d="M${W / 2 - 12},${cy - 18} l-8,36 h26 l8,-36 z" fill="#fff"/>` +
    `<path d="M${W / 2 - 12},${cy - 18} l-8,36 M${W / 2 + 14},${cy - 18} l-8,36" fill="none" stroke="#17272b" stroke-width="1.4"/></g>`;
  [-1, 1].forEach((dir) => {
    const root = dir < 0 ? 150 : 610, tip = dir < 0 ? 70 : 690;
    [-14, -5, 4, 13].forEach((dy) => {
      body += `<path d="M${root},${cy + dy / 3} C${root + dir * 30},${cy + dy / 3} ${tip - dir * 30},${cy + dy} ${tip},${cy + dy}" fill="none" stroke="#2b2f31" stroke-width="3.2"/>` +
        `<line x1="${tip}" y1="${cy + dy}" x2="${tip + dir * 9}" y2="${cy + dy}" stroke="#e08a2c" stroke-width="2"/>`;
    });
  });
  // Деталь корпуса — кожух на кабеле, сдвинут от конца к середине; подпись: что и для какого конца.
  (["A", "B"] as const).forEach((side) => {
    bySide(side).forEach((part, i) => {
      const x = side === "A" ? 196 + i * 70 : 504 - i * 70, dir = side === "A" ? -1 : 1;
      body += `<g data-hood="${esc(str(part.art))}"><path d="M${x},${cy - 26} h52 v52 h-52 z" fill="#c9ced1" fill-opacity=".85" stroke="#55666b" stroke-width="1.2"/>` +
        `<rect x="${dir < 0 ? x - 10 : x + 52}" y="${cy - 14}" width="10" height="28" fill="#c9ced1" stroke="#55666b"/></g>` +
        `<text x="${x + 26}" y="${cy - 34}" text-anchor="middle" font-size="12.5" font-weight="600">${esc(str(part.art))}</text>` +
        `<text x="${x + 26}" y="${cy + 44}" text-anchor="middle" font-size="12">на ${esc(etkEndKeyName(operation, str(part.end)))}</text>`;
    });
  });
  const ends = [...new Set(parts.map((part) => etkEndKeyName(operation, str(part.end))))].join(", ");
  body += `<text x="40" y="${cy + 80}" font-size="13.5">Детали корпуса надеты на кабель и сдвинуты от концов; концы ${esc(ends)} ещё не распаяны.</text>`;
  return svg(W, cy + 92, body);
}

/** «Сборка корпуса после пайки» с разъёмным кожухом (генератор, правила 3 — `hoodSplit` строки сборки): две половины
 *  кожуха вокруг распаянного разъёма, кабельный зажим на оболочке, трубка на жгуте кончается у кожуха (в кожух не входит —
 *  проход кожуха и Ø трубки не сверены). Оплётки на контактах — подписью. Без `hoodSplit` — рисунка здесь нет. */
export function etkDrawSplitHood(operation: Row, ctx: FigContext = {}): string {
  if (str(operation.type) !== "insHousing") return "";
  const own = list(obj(ctx.config).ops).find((op) => str(op.opKey) === str(operation.opKey));
  if (own?.hoodSplit !== true) return "";
  const contacts = str(own.braidContacts).trim();
  const parts = list(operation.components).map((row) => str(row.art || row.name).trim()).filter(Boolean);
  const hood = parts.find((art) => art !== str(operation.connector_article).trim()) || "кожух";
  const W = 760, cy = 118;
  let body = `<text x="40" y="24" font-size="14" font-weight="600">${esc(str(operation.connector_article || operation.connector))} · ${esc(hood)}</text>` +
    // Разъём (лицом влево) и две половины кожуха — верхняя приподнята: её кладут на нижнюю.
    `<rect data-part="connector" x="40" y="${cy - 34}" width="36" height="68" rx="4" fill="#9aa3a8" stroke="#55666b"/>` +
    `<path data-part="hood-lower" d="M76,${cy} h150 l40,12 v22 h-40 l-150,0 z" fill="#c9ced1" stroke="#55666b" stroke-width="1.2"/>` +
    `<path data-part="hood-upper" d="M76,${cy - 22} h150 l40,-12 v-22 h-40 l-150,0 z" fill="#dfe3e5" stroke="#55666b" stroke-width="1.2" transform="translate(0,-14)"/>` +
    `<text x="290" y="${cy - 52}" font-size="12">половина кожуха</text>` +
    `<text x="150" y="${cy + 54}" text-anchor="middle" font-size="12">половина кожуха</text>` +
    // Кабель: зажим на оболочке у выхода кожуха, трубка ПВХ с зазором после кожуха.
    `<rect data-band="cable" x="266" y="${cy - 9}" width="460" height="18" fill="#2b2f31"/>` +
    `<rect data-part="clamp" x="240" y="${cy - 14}" width="22" height="28" rx="2" fill="#b9853a" stroke="#7a5a17"/>` +
    `<text x="272" y="${cy + 30}" font-size="12">${own.hoodPlain === true ? "зажим на пучок проводов" : "зажим на оболочку"}</text>` +
    `<rect data-band="tube" x="320" y="${cy - 13}" width="400" height="26" rx="6" fill="#e6ebee" fill-opacity=".85" stroke="#55666b"/>` +
    `<text x="520" y="${cy - 22}" text-anchor="middle" font-size="12.5">трубка на жгуте — кончается у кожуха</text>`;
  const y = cy + 92;
  body += `<text x="40" y="${y}" font-size="13.5">${own.hoodPlain === true ? "Половины кожуха — вокруг распаянного разъёма; зажим — на пучок проводов." : "Половины кожуха сложить вокруг распаянного разъёма; кабельный зажим — на оболочку кабеля."}</text>` +
    (contacts ? `<text x="40" y="${y + 22}" font-size="13.5">Экран к зажиму не подключать: оплётки — на контактах <tspan font-weight="700">${esc(contacts)}</tspan>.</text>` : "");
  return svg(W, y + (contacts ? 34 : 12), body);
}

/** Эскиз операции; у пайки на разъём, где контакта не хватает, — с красной строкой. `document` — когда операция дана из
 *  документа как есть (комплект ТД): жилы кабеля и записанные контакты дочитываются из него, как на экране; рисунок тот же. */
export function etkFigure(source: Row, batch = 0, ctx: FigContext = {}, document?: unknown): string {
  if (str(source.type) !== "solderConn") return etkDrawnFigure(source, batch, ctx);
  const read = document ? withCoreColors([source], document)[0] : source;
  // Записанные в документе контакты рисунок берёт те же, что строка «Распиновка».
  const figure = etkDrawnFigure(obj(read.fields).recordedPinout ? read : source, batch, ctx);
  const pinout = etkSolderPinout(read);
  return pinout?.missing.length ? withNoPinout(figure, read, pinout) : figure;
}

/** Эскиз операции — первый подходящий, в порядке renderEtk_/etkPrintHtml_; без отметок о пробелах карты (миниатюры ПФ). */
export function etkDrawnFigure(source: Row, batch = 0, ctx: FigContext = {}): string {
  // Разъём на рисунке — обозначением по КД, иначе именем из операции; служебный перечень концов сборщика не подпись.
  const connector = str(source.connector_article).trim() ? ctx.designation || etkConnectorText(source) : etkConnectorShown(source, source.connector);
  const operation = connector === str(source.connector) ? source : { ...source, connector };
  // Операции 389К.3 (бандаж, заливка, пайка и патрубок 2РМ, уплотнение входа) — свои рисунки, и у пайки 2РМ на много контактов тоже.
  // Коаксиал под пайку и оплётки на контакты (G4): свои рисунки одного конца, не жгута.
  const coax = etkDrawCoaxBraidCut(operation) || etkDrawBraidTwist(operation, ctx) || etkDrawBraidSolder(operation) || etkDrawHousingOn(operation, ctx) || etkDrawSplitHood(operation, ctx);
  if (coax) return coax;
  const ops = etkFigOps(operation, ctx.config);
  if (ops !== null) return ops;
  // «× N» с таблицей концов (G3): рисунок работы на одном конце, не жгута — одноконтактные концы пайки: контакт, чашка,
  // зачистка, что ждёт на проводе; разъёмы на несколько контактов — свой рисунок разъёма один раз с «× N». Прочее — без рисунка.
  if (etkIsGroupOp(operation)) {
    const ends = etkGroupEnds(operation), n = new Set(ends.map((row) => row.label)).size;
    if (etkGroupSingle(ends)) return str(operation.type) === "solderConn" ? etkFigGroupSolder(operation, ctx.config) : "";
    const one = etkGroupFirstEnd(operation);
    return one ? etkTimesMark(etkDrawnFigure(one, batch, ctx), n) : "";
  }
  // Пайка многих контактов без раскладки: рисунка нет (не один выдуманный контакт и не ряд квадратов) — куда какой провод несёт таблица.
  if (etkSolderListOnly(operation)) return "";
  return etkBuiltFigure(operation, batch, ctx) || etkDrawLabelPrint(operation) || etkDrawWires(operation) || etkDrawTubeCut(operation) || etkDrawCoax(operation) || etkDrawCoaxOp(operation) || (operation.type !== "prsTerm" ? etkDrawPinout(operation) : "") ||
    etkDrawCrimp(operation) || etkDrawTwist(operation);
}

function cut(s: string, n: number): string {
  return s.length > n ? `${s.slice(0, n - 1)}…` : s;
}

/* ── Подписи пучков схемы жгута («10 пров. · 440 мм») ──
   Рисуются после всех пучков и разъёмов, каждая — на свободном месте своего пучка: не на чужом пучке, не на разъёме и не на
   другой подписи. Чистая геометрия без замера экрана: одинаковая схема — одинаковые места, на экране и в печати. Свободного
   места нет (пучки идут рядом или друг по другу) — место с наименьшим перекрытием, на белой подложке поверх пучков. */
type Bundle = { x1: number; y1: number; x2: number; y2: number; /** Половина толщины пучка. */ half: number };
type Area = { x: number; y: number; w: number; h: number };
const LABEL_H = 16, LABEL_GAP = 2, BUNDLE_STEPS = 80, LABEL_PLACES = 200;

/** Точка пучка — той же кривой, которой он нарисован: C(mx,y1)(mx,y2). */
function bundleAt({ x1, y1, x2, y2 }: Bundle, t: number): { x: number; y: number } {
  const u = 1 - t, middle = 3 * u * u * t + 3 * u * t * t;
  return { x: u * u * u * x1 + middle * (x1 + x2) / 2 + t * t * t * x2, y: y1 + (y2 - y1) * t * t * (3 - 2 * t) };
}

/** Ширина подписи 10,5 px с полями — по знакам, без замера шрифта (с запасом: экран и печать берут разные шрифты). */
function bundleLabelWidth(text: string): number {
  return Math.ceil([...text].reduce((sum, char) => sum + (/[ .·]/.test(char) ? 3.2 : /[мМ]/.test(char) ? 7.3 : 5.9), 14));
}

const overlap = (a: Area, b: Area) => Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x)) * Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y));

/** Середины подписей по порядку пучков; `boxes` — разъёмы и сростки. */
function bundleLabelPlaces(bundles: Bundle[], widths: number[], boxes: Area[]): Array<{ x: number; y: number }> {
  const lines = bundles.map((bundle) => Array.from({ length: BUNDLE_STEPS + 1 }, (_, at) => bundleAt(bundle, at / BUNDLE_STEPS)));
  const area = (index: number, point: { x: number; y: number }, gap = 0): Area =>
    ({ x: point.x - widths[index] / 2 - gap, y: point.y - LABEL_H / 2 - gap, w: widths[index] + gap * 2, h: LABEL_H + gap * 2 });
  // Чужие пучки: сколько точек их осей попало под подпись, раздвинутую на половину толщины пучка.
  const crossed = (index: number, point: { x: number; y: number }) => lines.reduce((sum, line, other) => {
    if (other === index) return sum;
    const { x, y, w, h } = area(index, point, LABEL_GAP + bundles[other].half);
    return sum + line.filter((dot) => dot.x > x && dot.x < x + w && dot.y > y && dot.y < y + h).length;
  }, 0);
  // Места подписи — вдоль своего пучка от середины к концам; разъёмы и чужие пучки от других подписей не зависят.
  const places = bundles.map((bundle, index) => Array.from({ length: LABEL_PLACES - 1 }, (_, at) => {
    const t = (at + 1) / LABEL_PLACES, point = bundleAt(bundle, t);
    return { point, onBox: boxes.reduce((sum, box) => sum + overlap(area(index, point, LABEL_GAP), box), 0), onBundle: crossed(index, point), far: Math.abs(at + 1 - LABEL_PLACES / 2) };
  }).sort((a, b) => a.onBox - b.onBox || a.onBundle - b.onBundle || a.far - b.far));
  const chosen = places.map((list) => list[0].point);
  // Подпись не ложится и на другую подпись: каждая ещё раз выбирает место при выбранных остальных.
  for (let round = 0; round < 3; round += 1) {
    chosen.forEach((_, index) => {
      const onLabel = (point: { x: number; y: number }) => chosen.reduce((sum, other, at) => sum + (at === index ? 0 : overlap(area(index, point, LABEL_GAP / 2), area(at, other, LABEL_GAP / 2))), 0);
      let best = places[index][0], cost = Infinity;
      places[index].forEach((place) => {
        // Разъём закрывать нельзя, подпись — хуже, чем чужой пучок под подложкой.
        const now = place.onBox * 1e6 + onLabel(place.point) * 1e3 + place.onBundle * 100 + place.far;
        if (now < cost) { cost = now; best = place; }
      });
      chosen[index] = best.point;
    });
  }
  return chosen;
}

/** Схема жгута: разъёмы по слоям слева направо — рисунком своей серии (connectorArt), связи — пучок жил, число
 *  проводов и длина (etkDrawHarness_). `pins` — распиновка по узлу «разъём::сторона» из операций монтажа: провода
 *  видны цветом в своих гнёздах. `source` — документ ЭТК: буква стороны разъёма (`etkEndLetter`). */
export function etkDrawHarness(topo: EtkTopologyData | null | undefined, pins: Record<string, Record<number, string>> = {}, source?: unknown): string {
  const nodes = topo?.nodes ?? [];
  if (nodes.length < 2) return "";
  const cols: Record<number, typeof nodes> = {};
  nodes.forEach((n) => { (cols[n.depth || 0] = cols[n.depth || 0] || []).push(n); });
  const depths = Object.keys(cols).map(Number).sort((a, b) => a - b);
  const maxRows = Math.max(...depths.map((d) => cols[d].length));
  const withHs = nodes.some((n) => n.housing);
  const picH = 78, bw = withHs ? 196 : 160, bh = withHs ? picH + 62 : 38, gapY = 26;
  const colW = depths.length > 1 ? Math.min(320, Math.max(bw + 120, 620 / (depths.length - 1))) : 0;
  const span = (depths.length - 1) * colW + bw, W = Math.max(640, span + 80), x0 = (W - span) / 2, H = 30 + maxRows * (bh + gapY);
  const pos: Record<string, { x: number; y: number; ay: number }> = {};
  depths.forEach((d, ci) => {
    const col = cols[d], top = (H - col.length * (bh + gapY) + gapY) / 2;
    col.forEach((n, i) => {
      const y = top + i * (bh + gapY);
      pos[n.id] = { x: x0 + ci * colW, y, ay: n.housing ? y + 8 + picH / 2 : y + bh / 2 };
    });
  });
  let body = "";
  const bundles: Bundle[] = [], labels: string[] = [];
  (topo?.edges ?? []).forEach((e) => {
    const a = pos[e.from], b = pos[e.to];
    if (!a || !b) return;
    const x1 = a.x + bw, y1 = a.ay, x2 = b.x, y2 = b.ay, mx = (x1 + x2) / 2;
    const strands = (e.wires || []).slice(0, 8), k = 2.6;
    body += `<path d="M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}" fill="none" stroke="#17272b" stroke-width="${strands.length * k + 1.6}" stroke-linecap="round"/>`;
    strands.forEach((wn, i) => {
      const d = (i - (strands.length - 1) / 2) * k;
      body += `<path d="M${x1},${y1 + d} C${mx},${y1 + d} ${mx},${y2 + d} ${x2},${y2 + d}" fill="none" stroke="${etkWireColor(wn)}" stroke-width="${k - 0.5}"/>`;
    });
    bundles.push({ x1, y1, x2, y2, half: (strands.length * k + 1.6) / 2 });
    labels.push(`${e.count || (e.wires || []).length} пров.${e.length ? ` · ${e.length} мм` : ""}`);
  });
  nodes.forEach((n) => {
    const p = pos[n.id], name = String(n.conn);
    let ty = p.y + bh - (n.housing ? 38 : 26);
    body += `<rect x="${p.x}" y="${p.y}" width="${bw}" height="${bh}" rx="7" fill="#f3f8f7" stroke="#00706a" stroke-width="1.2"/>`;
    if (n.housing) {
      // Плоский вид (владелец 17.10: объёмной картинки вне карточки серии нет): корпус сверху, без вида сверху — торец.
      const hs = n.housing, byPin = pins[`${name}::${n.side || ""}`] || null;
      let g: { w: number; h: number; body: string } | null = connectorTopView(hs, bw - 40, picH - 6, byPin);
      if (!g) {
        const fit = (s: number) => connectorFace(hs, 0, 0, s, byPin);
        const s0 = Math.min(16, (bw - 40) / connectorFaceUnits(hs)), first = fit(s0);
        g = first.h > picH - 6 ? fit(s0 * (picH - 6) / first.h) : first;
      }
      body += `<g transform="translate(${p.x + (bw - g.w) / 2},${p.y + 6 + (picH - g.h) / 2})">${g.body}</g>`;
    } else if (n.kind === "splice") {
      const cx = p.x + bw / 2, cy = p.y + (withHs ? picH / 2 + 8 : (bh - 26) / 2 + 4);
      body += `<line x1="${cx - 44}" y1="${cy}" x2="${cx + 44}" y2="${cy}" stroke="#6b7c86" stroke-width="4" stroke-linecap="round"/>` +
        `<rect x="${cx - 20}" y="${cy - 8}" width="40" height="16" rx="4" fill="#d9d9d9" stroke="#17272b" stroke-width="1"/>` +
        `<line x1="${cx - 8}" y1="${cy - 8}" x2="${cx - 8}" y2="${cy + 8}" stroke="#17272b"/>` +
        `<line x1="${cx + 8}" y1="${cy - 8}" x2="${cx + 8}" y2="${cy + 8}" stroke="#17272b"/>`;
      if (!withHs) ty = p.y + bh - 8;
    } else ty = withHs ? p.y + picH / 2 + 4 : p.y + 16;
    const side = n.side ? `сторона ${etkEndLetter(source, n.side === "B" ? "B" : "A")}` : "";
    // Две строки под рисунком: серия · шаг · контакты, затем сторона — в одну не влезает.
    const hs = n.housing, pitch = hs?.pitch && hs.kind !== "round" ? `${String(hs.pitch).replace(".", ",")} мм` : "";
    const lines = hs
      ? [[hs.title, pitch].filter(Boolean).join(" · "), [connectorSummary(hs).split(" · ").filter((part) => part !== hs.title && part !== pitch).join(" · "), side].filter(Boolean).join(" · ")]
      : [side];
    body += `<text x="${p.x + bw / 2}" y="${ty + 4}" text-anchor="middle" font-size="12" font-weight="700" fill="#00554f">` +
        `${esc(name.length > 26 ? `${name.slice(0, 25)}…` : name)}${name.length > 26 ? `<title>${esc(name)}</title>` : ""}</text>` +
      lines.filter(Boolean).map((line, i) => `<text x="${p.x + bw / 2}" y="${ty + 18 + i * 12}" text-anchor="middle" font-size="10" fill="#5f7470">` +
        `${esc(cut(line, 36))}${line.length > 36 ? `<title>${esc(line)}</title>` : ""}</text>`).join("");
  });
  const widths = labels.map(bundleLabelWidth), round = (value: number) => Math.round(value * 10) / 10;
  bundleLabelPlaces(bundles, widths, nodes.map((n) => ({ x: pos[n.id].x, y: pos[n.id].y, w: bw, h: bh }))).forEach((place, index) => {
    const x = round(place.x), y = round(place.y), w = widths[index];
    body += `<g data-bundle-label="${index}"><rect x="${round(x - w / 2)}" y="${round(y - LABEL_H / 2)}" width="${w}" height="${LABEL_H}" rx="8" fill="#fff" stroke="#dbe7e5"/>` +
      `<text x="${x}" y="${round(y + 3.8)}" text-anchor="middle" font-size="10.5" fill="#17272b">${esc(labels[index])}</text></g>`;
  });
  return svg(W, H, body);
}

/** Нет значения в карте — так и пишется (не «?» и не служебное «не задано»); экран красит его тоном опасности. */
export const ETK_NOT_SET = "нет в карте";
/** Значение, подставленное ERP вместо карты (жало и температура пайки), — пометка рядом с ним; в печати то же слово. */
export const ETK_TYPICAL = "(типовое)";

/** Норма обжима для чтения: «0,60 - 0,75» → «0,60–0,75», точка → запятая; старый «?», «⚠ нет данных» и «не задано» — «нет в карте». */
export function crimpText(value: unknown): string {
  return str(value).trim()
    .replace(/(\d)\.(\d)/g, "$1,$2")
    .replace(/(\d)\s*[-–—]\s*(?=\d)/g, "$1–")
    .replace(/⚠\s*нет данных/gi, ETK_NOT_SET)
    .replace(/не\s+задано/gi, ETK_NOT_SET)
    .replace(/(^|\s)\?(?=\s|$)/g, `$1${ETK_NOT_SET}`);
}

/** Обжим одного контакта на одном конце (или на обоих) и одном сечении — `fields.crimpEnds` новых ЭТК. */
export type EtkCrimpEnd = {
  ends: string[]; art: string; name?: string; wire?: string; section?: string;
  applicator?: string; crimpHeight?: string; pullForce?: string; strip?: string;
  /** Норма вне таблицы производителя (владелец 10.12.2026): как рассчитана — «расчётная: … +10 % / −10 % …», «по сечению, как у других контактов JST». */
  crimpHeightNote?: string; pullForceNote?: string;
  /** Почему у провода нет нормы: ячейка базы не для одного провода. Высота соседней записи — не его высота. */
  gap?: string;
};

export function etkCrimpEnds(fields: Row): EtkCrimpEnd[] {
  return list(fields.crimpEnds).map((item) => ({
    ends: Array.isArray(item.ends) ? item.ends.map(str) : [], art: str(item.art), name: str(item.name), wire: str(item.wire),
    section: str(item.section), applicator: str(item.applicator), crimpHeight: str(item.crimpHeight),
    pullForce: str(item.pullForce), strip: str(item.strip),
    ...(str(item.crimpHeightNote).trim() ? { crimpHeightNote: str(item.crimpHeightNote).trim() } : {}),
    ...(str(item.pullForceNote).trim() ? { pullForceNote: str(item.pullForceNote).trim() } : {}),
    ...(str(item.gap).trim() ? { gap: str(item.gap).trim() } : {}),
  }));
}

const withUnit = (value: string | undefined, unit: string) => value?.trim() ? `${crimpText(value)} ${unit}` : ETK_NOT_SET;
/** Отрыв: одно число — нижняя граница «≥ 9,8 Н», диапазон — как есть «9,8–39,2 Н». */
const pullText = (value: string | undefined) => !value?.trim() ? ETK_NOT_SET
  : /[–;:]/.test(crimpText(value)) ? `${crimpText(value)} Н` : `≥ ${crimpText(value)} Н`;
/** Концы записи обжима: прежние листы — ключом латиницей «A»/«B», как были выданы; с `endLetters` (`source` — операция) — «А»/«Б». */
const endsText = (ends: string[], source?: unknown) => {
  const names = ends.map((end) => (end === "A" || end === "B" ? etkEndLetter(source, end, "B", "A") : end));
  return names.length > 1 ? `Концы ${names.join(" и ")}` : `Конец ${names[0] || etkEndLetter(source, "A", "B", "A")}`;
};

/** Серая строка контакта в «Комплектующих»: конец, провод и сечение. Аппликатор, обжим, отрыв, зачистка — в шапке операции. */
export function etkCrimpSpec(entry: EtkCrimpEnd, source?: unknown): string {
  const wire = [entry.wire, entry.section && entry.section !== entry.wire ? `(${entry.section})` : ""].filter(Boolean).join(" ");
  return [endsText(entry.ends, source), wire].filter(Boolean).join(" · ");
}

/** Строки спецификации обжима для строки комплектующих по артикулу контакта; у выданных до 12.10 ЭТК — пусто. `source` —
 *  операция (буква конца). */
export function etkContactSpecs(fields: Row, art: unknown, source?: unknown): string[] {
  const key = str(art).trim();
  return key ? etkCrimpEnds(fields).filter((entry) => entry.art.trim() === key).map((entry) => etkCrimpSpec(entry, source)) : [];
}

const DASH = "—";
/** Параметр шапки: подпись, значение одной строкой (печать) и — когда у сечений партии оно разное — строки «сечение →
 *  значение» (владелец 16.10: «0,12 мм²: …; 0,5 мм²: …» в одну строку плохо читается). */
export type EtkParam = [label: string, value: string, rows?: Array<[sub: string, value: string]>];
export type EtkSideParams = { end: "A" | "B"; title: string; items: EtkParam[] };
/** Параметры операции в шапке ЭТК (владелец 14.10): «Сторона А» | «Общие» | «Сторона В». Сторона В — как везде в ERP
 *  (В1, «Сторона В»). Колонка стороны есть, только если операция что-то делает с этим концом. */
export type EtkParams = { sides: EtkSideParams[]; common: EtkParam[] };

/** Параметр по записям обжима одного конца: одинаковое у всех сечений — одно значение, разное — строка на сечение. */
function sideParam(label: string, entries: EtkCrimpEnd[], pick: (entry: EtkCrimpEnd) => string): EtkParam {
  const values = [...new Set(entries.map(pick))];
  if (values.length < 2) return [label, values[0]];
  const rows = entries.map((entry): [string, string] => [entry.section || entry.wire || "", pick(entry)]);
  return [label, rows.map(([sub, value]) => `${sub}: ${value}`).join("; "), rows];
}

function firstText(source: Row[], keys: string[]): string {
  for (const item of source) for (const key of keys) if (str(item[key]).trim()) return str(item[key]).trim();
  return "";
}

/** Конец, к которому относится режим пайки операции: сторона операции "B" — конец B, иначе A. Одна функция для таблицы
 *  чисел (etkParams) и чипов шапки «У станка» (etkHeadChips). */
export function etkSolderEnd(operation: Row): "A" | "B" {
  return operation.side === "B" ? "B" : "A";
}

function sideItems(operation: Row, end: "A" | "B"): EtkParam[] {
  const f = obj(operation.fields), key = end === "A" ? "a" : "b";
  const entries = etkCrimpEnds(f).filter((entry) => entry.ends.includes(end));
  const out: EtkParam[] = [];
  if (entries.length) {
    out.push(["Терминал", [...new Set(entries.map((entry) => entry.art).filter(Boolean))].join(", ") || ETK_NOT_SET],
      sideParam("Аппликатор", entries, (entry) => entry.applicator?.trim() || ETK_NOT_SET),
      sideParam("Высота обжима", entries, (entry) => withMark(withUnit(entry.crimpHeight, "мм"), entry.crimpHeightNote)),
      sideParam("Отрыв", entries, (entry) => withMark(pullText(entry.pullForce), entry.pullForceNote)));
  }
  // Зачистка: резка считает концы по коду операции (лужёный конец зачищен всегда); прочие — по полю зачистки.
  const entryStrip = entries.map((entry) => entry.strip?.trim()).find(Boolean) || "";
  const strip = obj(f.strip);
  const coreKey = key === "a" ? "coreA" : "coreB";
  if (strip[key] && (key === "a" ? "braidA" : "braidB") in strip) {
    // Коаксиал под пайку (G4): ступени слоями — оболочка L3, оплётка L2, диэлектрик L1; размера нет — «нет в карте».
    const up = key === "a" ? "A" : "B";
    out.push(["Оболочка (L3)", withUnit(str(key === "a" ? strip.lenA : strip.lenB), "мм")], ["Оплётка (L2)", withUnit(str(strip[`braid${up}`]), "мм")],
      ["Диэлектрик (L1)", withUnit(str(strip[coreKey]), "мм")]);
  } else if (strip[key] && coreKey in strip) {
    // Кабель в оболочке (владелец 15.10): разделка оболочки и зачистка жил под обжим или пайку — двумя строками.
    // Оболочку у операции не снимают (длины нет — зачистка жил отдельной операцией, USB) — только строка жил.
    const jacket = str(key === "a" ? strip.lenA : strip.lenB).trim();
    if (jacket || !str(strip[coreKey]).trim()) out.push(["Разделка оболочки", withUnit(jacket, "мм")]);
    out.push(["Зачистка жил", withUnit(str(strip[coreKey]), "мм")]);
  } else if (/^cutWire/.test(str(operation.type))) {
    const cut = etkCutEnds(operation)[key];
    if (cut.kind !== "none") out.push(["Зачистка", `${withUnit(entryStrip || cut.len, "мм")}${cut.kind === "tin" ? " (лужение)" : ""}`]);
  } else if (entryStrip || strip[key]) {
    out.push(["Зачистка", withUnit(entryStrip || str(key === "a" ? strip.lenA : strip.lenB), "мм")]);
  }
  // Резка коаксиала с разделкой: у каждой стороны — под какой разъём и какие ступени L1–L3 (владелец 19.10).
  const coax = obj(f[key === "a" ? "coax" : "coaxB"]);
  if (str(operation.type) === "coaxCut" && Object.keys(coax).length) {
    out.push(["Разъём", [coaxKindTitle(coax), str(coax.connector).trim()].filter(Boolean).join(", ") || DASH]);
    // Геометрия разделки — только в эскизе (одно место для факта, план ЭТК п.5): здесь лишь разъём стороны.
  }
  // Пайка: жало и температура — на стороне операции (значение ERP вместо карты — помечено «типовое»).
  const solder = solderMode(operation);
  if (solder && etkSolderEnd(operation) === end) {
    out.push([solder.method === "bath" ? "Ванна" : "Жало", `${solder.tip}${solder.tipAssumed ? ` ${ETK_TYPICAL}` : ""}`],
      ["Температура", `${solder.temperature}${solder.tolerance ? ` (${solder.tolerance})` : ""}${solder.temperatureAssumed ? ` ${ETK_TYPICAL}` : ""}`]);
  }
  return out;
}

export function etkParams(operation: Row): EtkParams {
  const f = obj(operation.fields), common: EtkParam[] = [];
  const sides = (["A", "B"] as const).map((end) => ({ end, title: `Сторона ${etkEndLetter(operation, end)}`, items: sideItems(operation, end) }))
    .filter((side) => side.items.length);
  // ЭТК, выданные до норм по концам (`crimpEnds`): аппликатор, высота обжима, отрыв — как были, в «Общих».
  if (!etkCrimpEnds(f).length) {
    if (f.applicator) common.push(["Аппликатор", crimpText(f.applicator)]);
    if ("crimpHeight" in f) common.push(["Высота обжима", f.crimpHeight ? heightText(crimpText(f.crimpHeight), str(f.crimpHeightNote)) : ETK_NOT_SET]);
    if (f.pullForce) common.push(["Отрыв", pullText(str(f.pullForce))]);
  }
  // Партия резки — провода разной длины: каждая длина со своим числом штук «180 мм ×3, 200 мм ×1», а не первая.
  const lengths = etkCutLengths(f);
  if (lengths.length > 1) common.push(["Длина реза", lengths.map(({ length, count }) => `${lengthText(length)} мм ×${lengthText(count)}`).join(", ")]);
  else if (f.lengthKd) common.push(["Длина реза", etkLengthKdText(f.lengthKd)]);
  if (f.cutTolerance) common.push(["Допуск реза", etkTolerance(f.cutTolerance)]);
  // Диаметры провода приходят из БД.ПРОВ при сборке ЭТК (techcard_build.enrich_wire_diameters); нет в базе — «—», не выдумываем.
  const wires = list(f.wires), isWire = wires.length > 0 || /^cutWire/.test(str(operation.type)) || etkCrimpEnds(f).length > 0;
  if (isWire) {
    const outer = firstText(wires, ["outerDiameter", "outerDiameterMm", "outer"]) || str(f.outerDiameter).trim();
    const core = firstText(wires, ["coreDiameter", "conductorDiameter", "conductorDiameterMm"]) || str(f.coreDiameter).trim();
    // Сечение — провода, а не контакта: у двух проводов вместе («2×20 AWG») — каждого из них.
    const own = (text: string | undefined) => [...new Set(contactWires(text ?? ""))];
    const section = own(etkCrimpEnds(f).map((entry) => entry.section?.trim()).find(Boolean)).join(", ") || firstText(wires, ["section"]);
    // Провода партии разного сечения: диаметры — строкой на марку провода (сечение — из нормы обжима той же марки).
    const marks = new Map<string, Row>();
    wires.forEach((wire) => {
      const art = str(wire.art || wire.name).trim();
      const entry = etkCrimpEnds(f).find((item) => item.wire && art.startsWith(item.wire));
      const sizes = own(entry?.section);
      const sub = sizes.length > 1 ? art : sizes[0] || entry?.wire || art;
      if (sub && !marks.has(sub)) marks.set(sub, wire);
    });
    const perMark = (keys: string[]) => [...marks].map(([sub, wire]): [string, string] => {
      const value = firstText([wire], keys);
      return [sub, value ? `${crimpText(value)} мм` : DASH];
    });
    const differs = (rows: Array<[string, string]>) => new Set(rows.map(([, value]) => value)).size > 1;
    const outerRows = perMark(["outerDiameter", "outerDiameterMm", "outer"]);
    const coreRows = perMark(["coreDiameter", "conductorDiameter", "conductorDiameterMm"]);
    const joined = (rows: Array<[string, string]>) => rows.map(([sub, value]) => `${sub}: ${value}`).join("; ");
    common.push(differs(outerRows) ? ["Внешний диаметр", joined(outerRows), outerRows] : ["Внешний диаметр", outer ? `${crimpText(outer)} мм` : DASH],
      differs(coreRows) ? ["Диаметр жилы", joined(coreRows), coreRows]
        : core || !section ? ["Диаметр жилы", core ? `${crimpText(core)} мм` : DASH] : ["Сечение жилы", section]);
  }
  // Ручная сборка: сколько раз операция на одно изделие, параметры и примечание технолога.
  if (f.perItem) common.push(["На изделие", `${str(f.perItem)} шт.`]);
  if (f.params) common.push(["Параметры", str(f.params)]);
  if (f.note) common.push(["Примечание", str(f.note)]);
  // Экран многожильного кабеля (10.12): куда его — изолировать, на корпус или на контакт (выбор в распиновке генератора).
  if (f.shield && str(obj(f.shield).note)) common.push(["Экран", str(obj(f.shield).note)]);
  if (f.twist) {
    const twist = obj(f.twist);
    common.push(["Шаг свивки", twist.pitch ? `${str(twist.pitch)} мм` : ETK_NOT_SET], ["Пар", str(twist.count)]);
  }
  const times = obj(operation.times);
  const sec = (v: unknown) => Number(str(v).replace(",", ".")) || 0;
  const fmt = (x: number) => String(Math.round(x * 100) / 100).replace(".", ",");
  const op = sec(times.operation_seconds), prep = sec(times.setup_seconds);
  common.push(["Время", `${op ? `${fmt(op)} с на шт.` : DASH} · подгот. ${prep ? `${fmt(prep / 60)} мин` : DASH}`]);
  return { sides, common };
}
