// Рисунки операций листа «У станка» по рендерам docs/design/TC-MOCK-FIG: рисунок показывает ЭТО изделие на ЭТОЙ операции —
// его провода (цвет, имя, сечение) и числа карты. Каждое число и имя — из карты; нет значения, которое операции нужно, —
// красная пунктирная плашка «… — нет в карте»; нет нормы там, где замер, — «⚠ нет нормы»; чего операция не использует, не рисуется.
// Данных на рисунок не хватает (нет проводов, нет длин) — функция возвращает "" и `etkFigure` берёт прежний эскиз.
import {
  ETK_CHECK_HEIGHT, ETK_CHECK_PULL, crimpText, etkEmptyCavities, etkHousingSvg, housingWarn, pinRanges, type EtkHousing, cutToleranceFor, etkCardMeasures, etkCrimpEnds, etkCutEnds, etkCutLengths, etkIsLugCrimp,
  etkLugCuffColor, etkTubePieces, etkTolerance, etkWireColor, mm, num, type CutEnd, type EtkCrimpEnd,
} from "./etkDraw";
import { contactWires, figureMark, sectionWithUnit, wiresTogether } from "./crimpContact";
import { wireSection } from "./etkDocOps";
import { etkEndLetter } from "./etkEndLetter";
import { etkFigSplice, type FigContext } from "./etkFigSplice";
import { etkFigSolder } from "./etkFigSolder";
import { etkFigTube, etkFigWrap } from "./etkFigWrap";
import { etkFigTubeDoc } from "./etkFigTubeDoc";
import { etkFigSpliceDoc } from "./etkFigSpliceDoc";
import { etkFigSpliceSets } from "./etkFigSpliceSets";
import { etkFigWrapDoc } from "./etkFigWrapDoc";
import { connectorFaceUnits, connectorSummary } from "./connectorArt";
import { pinCoreColor, pinCoreName, pinCoreNet } from "./etkCoreColors";
import {
  COPPER, FIG_W, FIG_WARN, INK, METAL, MUTED, STEEL, chip, chipWidth, dimLine, esc, f, figSvg, fitText, gapText, netLabel, text, textSize, textWidth,
  vdimLine, wireLine, wirePath,
} from "./etkFigKit";

type Row = Record<string, unknown>;
const obj = (value: unknown): Row => (value && typeof value === "object" && !Array.isArray(value) ? value as Row : {});
const list = (value: unknown): Row[] => (Array.isArray(value) ? value.filter((item) => item && typeof item === "object") as Row[] : []);
const str = (value: unknown) => (value == null ? "" : String(value));
const wireName = (wire: Row) => str(wire.art || wire.name).trim();
const comma = (value: string) => value.replace(/(\d)\.(?=\d)/g, "$1,");

/** «420 ±3 мм»; допуск не в форме «±N мм» — «420 мм <как в карте>»; допуска нет — «420 мм». */
function lenLabel(length: string, tolerance: string): string {
  const own = comma(length.trim());
  if (!tolerance) return `${own} мм`;
  return /^±\s*\d[\d,]*\s*мм$/.test(tolerance) ? `${own} ${tolerance}` : `${own} мм ${tolerance}`;
}

// ---------- 1. Резка и зачистка проводов ----------
const MAX_CUT_WIRES = 40;
const TERMINAL = "#c9a640";

function endLabel(end: CutEnd): { number: string; gap: boolean } {
  const core = end.core !== undefined && end.core ? ` / жилы ${comma(end.core)}` : "";
  return end.len ? { number: `${comma(end.len)}${core}`, gap: false } : { number: "", gap: true };
}

/** Резка и зачистка: строка на провод, длина в масштабе, концы А/Б увеличены, над концом — длина зачистки, под проводом
 *  размерная линия и «длина ±допуск мм». Нет проводов или ни у одного нет длины — "" (прежний эскиз). */
export function etkFigCut(operation: Row, batch = 0): string {
  const f0 = obj(operation.fields), wires = list(f0.wires).slice(0, MAX_CUT_WIRES);
  if (!/^cutWire/.test(str(operation.type)) || !wires.length || !wires.some((wire) => num(wire.length) > 0)) return "";
  const ends = etkCutEnds(operation), mixed = etkCutLengths(f0).length > 1;
  const count = wires.length, mode = count <= 5 ? "full" : count <= 10 ? "mid" : "dense";
  const rowH = mode === "full" ? 76 : mode === "mid" ? 64 : 30, top = mode === "full" ? 86 : mode === "mid" ? 78 : 62;
  const x0 = 290, longest = Math.max(...wires.map((wire) => num(wire.length)), 1);
  const room = mode === "dense" ? 430 : FIG_W - x0 - 76;
  const k = Math.min(1.4, room / longest), minLen = 90;
  const tolerance = etkTolerance(f0.cutTolerance);
  const stripped = ends.a.kind !== "none" || ends.b.kind !== "none";
  const hint = stripped ? "Длины — в масштабе, концы увеличены. Числа над концами — длина зачистки, мм." : "Длины — в масштабе.";
  let body = text(16, 24, hint, "m");
  // Пробелы карты, общие для всей операции (допуск реза, длина зачистки конца), — плашками в шапке, а не на каждом проводе.
  const headGaps = [!tolerance && !mixed ? gapText("допуск реза") : "",
    ...(["a", "b"] as const).map((key) => (ends[key].kind === "strip" || ends[key].kind === "tin") && !ends[key].len ? gapText(`зачистка ${etkEndLetter(operation, key === "a" ? "A" : "B", "Б")}`) : "")].filter(Boolean);
  let hx = FIG_W - 16 - headGaps.reduce((sum, label) => sum + chipWidth(label) + 8, -8);
  headGaps.forEach((label) => { body += chip(hx, 20, label); hx += chipWidth(label) + 8; });
  const endShape = (end: CutEnd, x: number, y: number, dir: 1 | -1) => {
    // dir: 1 — конец справа (торец в x), -1 — слева. Длина зоны 26.
    const a = dir === 1 ? x - 26 : x, mark = `data-end="${dir === -1 ? "A" : "B"}:${end.kind}"`;
    if (end.kind === "crimp") {
      const tx = dir === 1 ? x - 38 : x;
      return `<g ${mark}><rect x="${f(tx)}" y="${y - 8}" width="38" height="16" rx="3" fill="${TERMINAL}" stroke="#333" stroke-width="1.2"/>` +
        `<rect x="${f(tx + (dir === 1 ? 22 : 4))}" y="${y - 11}" width="12" height="22" rx="2" fill="${STEEL}" stroke="#333"/></g>`;
    }
    if (end.kind === "strip" || end.kind === "tin") {
      const fill = end.kind === "tin" ? "#cfd4d8" : COPPER;
      return `<g ${mark}><rect x="${f(a)}" y="${y - 3}" width="26" height="6" fill="${fill}" stroke="#333"/></g>`;
    }
    return "";
  };
  wires.forEach((wire, i) => {
    const y = top + i * rowH, name = wireName(wire), length = num(wire.length), color = etkWireColor(name);
    const len = length > 0 ? Math.max(length * k, minLen) : 160, xe = x0 + len;
    const usable = (end: CutEnd) => end.kind === "strip" || end.kind === "tin" || end.kind === "crimp";
    // `qty` провода карты — штук на изделие: на партию это qty × тираж; тираж неизвестен — «на изделие», не «на партию».
    const per = num(wire.qty), total = Math.round(per * (batch > 0 ? batch : 1) * 100) / 100;
    const qty = per > 0 ? `${String(total).replace(".", ",")} шт ${batch > 0 ? "на партию" : "на изделие"}` : "";
    if (mode === "dense") body += fitText(16, y + 5, name, 244, "l");
    else {
      body += fitText(16, y - 2, name, 250, "l");
      if (qty) body += text(16, y + 16, qty, "m");
    }
    const inA = ends.a.kind === "crimp" ? 38 : usable(ends.a) ? 26 : 0, inB = ends.b.kind === "crimp" ? 38 : usable(ends.b) ? 26 : 0;
    body += text(x0 - 20, y + 5, etkEndLetter(operation, "A", "Б"), "b", "middle") + text(xe + 22, y + 5, etkEndLetter(operation, "B", "Б"), "b", "middle");
    body += wireLine(x0 + inA, y, xe - inB, y, color, mode === "dense" ? 10 : 12);
    body += endShape(ends.a, x0, y, -1) + endShape(ends.b, xe, y, 1);
    // Длина зачистки над концом; терминалу — его артикул из карты.
    ([["a", x0, -1], ["b", xe, 1]] as const).forEach(([key, x, dir]) => {
      const end = ends[key];
      if (end.kind === "none" || mode === "dense") return;
      if (end.kind === "crimp") {
        if (end.terminal) body += text(dir === -1 ? x + 19 : x - 19, y - 16, end.terminal, "m", "middle");
        return;
      }
      const label = endLabel(end), edge = dir === -1 ? x + 13 : x - 13;
      if (!label.gap) body += text(edge, y - 14, label.number, "dim", "middle");
    });
    const tol = mixed ? cutToleranceFor(f0, length) : tolerance;
    if (mode === "dense") {
      body += length > 0 ? text(xe + 44, y + 5, `${lenLabel(str(wire.length), tol)}${qty ? ` · ${qty.replace(/ на (партию|изделие)$/, "")}` : ""}`, "dim", "start", `data-cut-length="${length}"`)
        : chip(xe + 40, y, gapText("длина"));
      return;
    }
    const dy = mode === "full" ? y + 22 : y + 16, ty = mode === "full" ? y + 42 : y + 34;
    if (length > 0) {
      body += dimLine(x0, xe, dy) + text((x0 + xe) / 2, ty, lenLabel(str(wire.length), tol), "dim", "middle", `data-cut-length="${length}"`);
    } else {
      body += dimLine(x0, xe, dy) + chip((x0 + xe) / 2 - chipWidth(gapText("длина")) / 2, ty - 4, gapText("длина"));
    }
  });
  const height = top + (count - 1) * rowH + (mode === "full" ? 56 : mode === "mid" ? 44 : 20);
  const hidden = list(f0.wires).length - count;
  return figSvg(height + (hidden > 0 ? 22 : 0), body + (hidden > 0 ? text(16, height + 12, `и ещё ${hidden} проводов`, "m") : ""), "cut");
}

// ---------- 2 и 3. Обжим контакта ----------
type CrimpView = {
  wire: string; section: string; art: string; applicator: string; strip: string; height: string; pull: string;
  heightNote: string; calcPull: boolean; measuresHeight: boolean; measuresPull: boolean; more: EtkCrimpEnd[];
};

/** Что рисует обжим: провод (имя из карты), контакт и нормы первой записи обжима (или поля операции); записей несколько
 *  (разные сечения) — остальные идут строками под нормой. */
function crimpView(operation: Row): CrimpView {
  const fields = obj(operation.fields), entries = etkCrimpEnds(fields), first = entries[0];
  // Несколько проводов в контакте — их общее имя: сечения стоят рядом, у каждого своё.
  const wires = list(fields.wires), common = (first?.wire ?? "").trim(), wire = (contactWires(first?.section ?? "").length > 1 && common) || wireName(wires[0] ?? {}) || common;
  const strip = obj(fields.strip), stripOwn = str(strip.lenA || strip.lenB).trim();
  // Ячейка базы не для одного провода: чисел у записи нет, и числа другого сечения из общего поля — не её.
  const own = (value: string | undefined, common: unknown) => (first?.gap ? "" : value || str(common)).trim();
  const height = own(first?.crimpHeight, fields.crimpHeight), pull = own(first?.pullForce, fields.pullForce);
  const art = (first?.art || str(list(operation.components).find((row) => /^шт/i.test(str(row.unit)))?.art)).trim();
  return {
    wire, section: ((first?.section ?? "").trim() || wireSection(wire)), art, applicator: crimpText(first?.applicator || fields.applicator),
    strip: (first?.strip || stripOwn).trim(), height, pull,
    heightNote: (first?.crimpHeightNote || str(fields.crimpHeightNote)).trim(), calcPull: !!(first?.pullForceNote || str(fields.pullForceNote).trim()),
    measuresHeight: etkCardMeasures(operation, ETK_CHECK_HEIGHT), measuresPull: etkCardMeasures(operation, ETK_CHECK_PULL),
    more: entries.slice(1),
  };
}

const pullFigText = (value: string) => { const v = crimpText(value); return /[–;:]/.test(v) ? `${v} Н` : `не менее ${v} Н`; };
const withSection = (name: string, section: string) => wiresTogether(name, section) || (section && !name.includes(section) ? `${name} ${section}` : name);

function moreRows(view: CrimpView, x: number, y: number, lug: boolean): string {
  if (!view.more.length) return "";
  let out = text(x, y, "Другие сечения партии", "m");
  view.more.slice(0, 4).forEach((entry, at) => {
    const section = sectionWithUnit(entry.section ?? "") || entry.wire || "", note = entry.crimpHeightNote?.trim() ?? "";
    // Число без своей пометки не стоит нигде: проводов вместе — целиком, расчётное — коротко (полная — в шапке и шагах).
    const mark = !note ? "" : figureMark(note) === "расч." ? " (расч.)" : ` (${note})`;
    const parts = [section, lug ? "" : entry.crimpHeight ? `${crimpText(entry.crimpHeight)} мм${mark}` : "высота — нет в карте",
      entry.pullForce ? pullFigText(entry.pullForce) : "отрыв — нет в карте"].filter(Boolean);
    out += fitText(x, y + 20 + at * 18, parts.join(" · "), 900, "l");
  });
  return out;
}

/** 2. Обжим открытого контакта: провод входит в контакт, зачистка, справа сечение обжима с высотой и отрыв. */
export function etkFigCrimp(operation: Row): string {
  if (operation.type !== "prsTerm" || etkIsLugCrimp(operation) || !("crimpHeight" in obj(operation.fields))) return "";
  const view = crimpView(operation);
  if (!view.wire && !view.art) return "";
  const color = etkWireColor(view.wire), showHeight = !!view.height || view.measuresHeight, showPull = !!view.pull || view.measuresPull;
  let s = view.wire ? text(30, 84, withSection(view.wire, view.section), "l") : chip(30, 78, gapText("провод"));
  s += wireLine(40, 170, 302, 170, color, 22);
  s += `<rect x="298" y="163" width="56" height="14" fill="${COPPER}" stroke="#333"/>` + [166, 170, 174].map((y) => `<line x1="300" y1="${y}" x2="352" y2="${y}" stroke="#a9763f" stroke-width="1"/>`).join("");
  s += `<rect x="266" y="146" width="40" height="48" rx="4" fill="${METAL}" stroke="#333" stroke-width="1.5"/><rect x="312" y="150" width="34" height="40" rx="4" fill="${METAL}" stroke="#333" stroke-width="1.5"/>` +
    `<rect x="346" y="158" width="28" height="24" fill="#d8b84e" stroke="#333"/><rect x="374" y="144" width="100" height="52" rx="6" fill="#d8b84e" stroke="#333" stroke-width="1.5"/><ellipse cx="452" cy="170" rx="14" ry="10" fill="#fff" stroke="#333"/>`;
  s += `<line x1="286" y1="144" x2="250" y2="118" stroke="${MUTED}"/>` + text(250, 110, "обжим по изоляции", "m", "end");
  s += `<line x1="329" y1="148" x2="360" y2="112" stroke="${MUTED}"/>` + text(366, 108, "обжим по жиле", "m");
  s += dimLine(298, 354, 262, { e1: 92, e2: 92 });
  s += view.strip ? text(326, 286, `зачистка ${mm(crimpText(view.strip))}`, "dim", "middle", 'data-strip="1"') : chip(250, 292, gapText("зачистка"));
  s += view.art ? text(424, 228, view.art, "b", "middle") : chip(330, 222, gapText("артикул контакта"));
  s += text(424, 246, view.applicator && !view.applicator.includes("нет в карте") ? `аппликатор ${view.applicator}` : "аппликатор", "m", "middle");
  if (!view.applicator || view.applicator.includes("нет в карте")) s += chip(Math.max(372, 424 - chipWidth(gapText("аппликатор")) / 2), 270, gapText("аппликатор"));
  s += `<line x1="560" y1="40" x2="560" y2="320" stroke="#e2e4ea"/>`;
  if (showHeight) {
    s += text(700, 66, "Сечение обжима по жиле", "m", "middle");
    s += `<rect x="658" y="94" width="84" height="56" rx="12" fill="${METAL}" stroke="#333" stroke-width="1.5"/>` +
      [[680, 114], [700, 114], [720, 114], [690, 130], [710, 130], [680, 140], [720, 140]].map(([x, y]) => `<circle cx="${x}" cy="${y}" r="7" fill="${COPPER}" stroke="#7a5420"/>`).join("");
    s += vdimLine(776, 94, 150);
    if (!view.height) s += chip(792, 112, FIG_WARN, "warn") + text(792, 140, "замер без допуска", "m");
    else {
      s += text(792, 118, crimpText(view.height), "xl", "start", 'data-crimp-height="1"') + text(792, 138, "мм", "l");
      const mark = figureMark(view.heightNote), copper = /сечений\s+(\S+ мм²)/.exec(view.heightNote)?.[1];
      if (mark) s += chip(792, 160, mark, "calc") + (mark === "расч." ? ["норма рассчитана по", "ближайшему сечению"] : [`сечений ${copper ?? "проводов"}`, "подтвердить на", "пробных образцах"])
        .map((line, at) => text(792, 190 + at * 16, line, "m")).join("");
    }
  }
  if (showPull) {
    s += text(600, 232, "Отрыв", "b");
    s += `<rect x="600" y="248" width="26" height="22" rx="3" fill="#d8b84e" stroke="#333"/>` + wireLine(626, 259, 760, 259, color, 14) +
      `<line x1="772" y1="259" x2="840" y2="259" stroke="${INK}" stroke-width="3" marker-end="url(#figA)"/>`;
    s += view.pull ? text(600, 302, pullFigText(view.pull), "xl", "start", 'data-pull="1"') + (view.calcPull ? chip(780, 296, "расч.", "calc") : "") : chip(600, 296, gapText("не менее"), "gap");
  }
  s += moreRows(view, 30, 334, false);
  return figSvg(332 + (view.more.length ? 20 + Math.min(4, view.more.length) * 18 + 12 : 0), s, "crimp");
}

const CUFF_ROWS: Array<[range: string, name: string, fill: string]> = [["0,5–1,5", "красная", "#d94b4b"], ["1,5–2,5", "синяя", "#2d6fd0"], ["4–6", "жёлтая", "#f2c200"]];

/** 3. Опрессовка изолированного наконечника (РПИ / НВИ / НКИ): манжета по сечению провода, зачистка, отрыв; высоты нет. */
export function etkFigLug(operation: Row): string {
  if (operation.type !== "prsTerm" || !etkIsLugCrimp(operation)) return "";
  const view = crimpView(operation);
  if (!view.wire && !view.art) return "";
  const cuff = view.section ? etkLugCuffColor([view.section]) : null, color = etkWireColor(view.wire);
  const showPull = !!view.pull || view.measuresPull;
  let s = view.wire ? text(30, 96, cuff || view.section ? withSection(view.wire, view.section) : view.wire, "l") : chip(30, 90, gapText("провод"));
  if (!view.section) s += chip(30 + textWidth(view.wire, 15) + 14, 90, gapText("сечение"));
  s += wireLine(40, 170, 334, 170, color, 20);
  s += `<rect x="410" y="158" width="44" height="24" rx="3" fill="${STEEL}" stroke="#333" stroke-width="1.5"/><rect x="454" y="164" width="22" height="12" fill="${STEEL}" stroke="#333"/>` +
    `<circle cx="512" cy="170" r="36" fill="${STEEL}" stroke="#333" stroke-width="1.5"/><circle cx="512" cy="170" r="12" fill="#fff" stroke="#333"/>`;
  s += `<rect data-part="cuff" x="290" y="140" width="130" height="60" rx="8" fill="${cuff?.fill ?? "#e4e7e9"}" stroke="#333" stroke-width="1.8"${cuff ? "" : ' stroke-dasharray="5 4"'}/>` +
    `<line x1="334" y1="160" x2="334" y2="180" stroke="#333" stroke-dasharray="3 3"/><line x1="334" y1="170" x2="404" y2="170" stroke="#a9763f" stroke-width="5" stroke-dasharray="6 3"/>`;
  if (!cuff) s += text(355, 176, "?", "xl");
  s += `<line x1="372" y1="104" x2="372" y2="134" stroke="${INK}" stroke-width="2.5" marker-end="url(#figA)"/><line x1="372" y1="236" x2="372" y2="206" stroke="${INK}" stroke-width="2.5" marker-end="url(#figA)"/>` + text(372, 92, "обжим", "m", "middle");
  s += dimLine(334, 404, 262, { e1: 62, e2: 62 });
  s += view.strip ? text(369, 286, `зачистка ${mm(crimpText(view.strip))}`, "dim", "middle", 'data-strip="1"') : chip(369 - chipWidth(gapText("зачистка")) / 2, 292, gapText("зачистка"));
  s += view.art ? text(512, 232, view.art, "b", "middle") : chip(430, 226, gapText("артикул наконечника"));
  s += text(512, 250, cuff ? `манжета ${cuff.name}` : "цвет манжеты не определён", "m", "middle");
  s += `<line x1="640" y1="40" x2="640" y2="320" stroke="#e2e4ea"/>` + text(660, 66, "Цвет манжеты по сечению", "m");
  CUFF_ROWS.forEach(([range, name, fill], i) => {
    const y = 90 + i * 34, mine = !!cuff && cuff.name === name;
    s += `<rect x="660" y="${y - 12}" width="30" height="22" rx="5" fill="${fill}" stroke="#333"${mine ? ' stroke-width="2.5"' : ""}/>` +
      text(702, y + 4, `${range} мм² — ${name}`, mine ? "b" : "l") + (mine ? text(900, y + 4, "← у вас", "b") : "");
  });
  if (showPull) {
    s += text(660, 218, "Отрыв", "b") + `<rect x="660" y="232" width="20" height="18" rx="9" fill="${STEEL}" stroke="#333"/>` + wireLine(680, 241, 790, 241, color, 12) +
      `<line x1="800" y1="241" x2="866" y2="241" stroke="${INK}" stroke-width="3" marker-end="url(#figA)"/>`;
    s += view.pull ? text(660, 284, pullFigText(view.pull), "xl", "start", 'data-pull="1"') + (view.calcPull ? chip(840, 278, "расч.", "calc") : "") : chip(660, 278, gapText("не менее"));
  }
  s += text(660, 312, "высота обжима для наконечника не задаётся", "m");
  s += moreRows(view, 40, 336, true);
  return figSvg(332 + (view.more.length ? 20 + Math.min(4, view.more.length) * 18 + 20 : 0), s, "lug");
}

// ---------- 4. Монтаж контактов в колодку ----------
const TOP_VIEW_MAX = 8;
/** Вид колодки сверху (рендер 04): колодка с пронумерованными гнёздами, из каждого занятого — провод своим цветом с именем, пучок
 *  уходит вправо. Только для одного ряда до 8 гнёзд. Расстояния до метки и самой метки в операции монтажа нет — их нет и здесь. */
function housingTopView(hs: EtkHousing, rows: Array<{ name: string; pin: number | null; color: string; base?: string; tail?: string; net?: string }>, label: string): { svg: string; h: number } | null {
  const grid = hs.grid?.[0] ?? [];
  if (hs.kind === "round" || hs.kind === "barrel" || (hs.rows ?? 1) !== 1 || grid.length < 1 || grid.length > TOP_VIEW_MAX) return null;
  // Подпись с цепью длиннее: провода идут прямо дальше и сходятся позже, чтобы подпись не лежала на изгибе.
  const longer = rows.some((row) => / · /.test(row.name) && row.pin != null), step = 34, bt = 44, bh = grid.length * step + 12, bx = 40, bw = 76, trunk = longer ? 520 : 380;
  const used = grid.map((pin) => rows.find((row) => row.pin === pin)).map((row, at) => ({ row, at })).filter((item) => item.row);
  let s = text(24, 24, `${label} · вид сверху: гнёзда по порядку, провода уходят вправо`, "m");
  if (hs.latch && hs.latch !== "none") s += `<rect data-part="latch" x="${bx + 14}" y="${bt - 12}" width="${bw - 28}" height="12" rx="3" fill="#cfd5d9" stroke="#333" stroke-width="1.5"/>` + text(bx + bw + 8, bt - 2, "замок", "m");
  s += `<rect data-part="top-block" x="${bx}" y="${bt}" width="${bw}" height="${bh}" rx="8" fill="#eceff1" stroke="#333" stroke-width="2"/>`;
  const trunkY = bt + bh / 2;
  grid.forEach((pin, at) => {
    const cy = bt + 6 + step / 2 + at * step, row = rows.find((item) => item.pin === pin);
    s += `<circle cx="${bx + bw / 2}" cy="${cy}" r="14" fill="#fff" stroke="#333" stroke-width="1.8"${row ? "" : ' stroke-dasharray="3 3"'}/>` + text(bx + bw / 2, cy + 5, String(pin), "b", "middle");
    if (!row) return;
    const k = used.findIndex((item) => item.at === at), by = trunkY + (k - (used.length - 1) / 2) * 9;
    s += wirePath(`M${bx + bw},${cy} L${bx + bw + (longer ? 270 : 150)},${cy} C${bx + bw + (longer ? 360 : 240)},${cy} ${trunk - 90},${by} ${trunk},${by} L900,${by}`, row.color, 8);
    s += row.net ? netLabel(bx + bw + 14, cy - 10, row.base ?? row.name, row.tail ?? "", row.net, longer ? 360 : 190) : fitText(bx + bw + 14, cy - 10, row.name, longer ? 360 : 190, "l");
  });
  return { svg: s, h: bt + bh + 22 };
}

/** Колодка со стороны монтажа: корпус серии из каталога, занятые гнёзда — цветом своего провода, остальные пусты; справа
 *  «провод → гнездо» (два столбца, когда проводов много). Расстояния до метки в операции монтажа нет в карте — размера нет
 *  вовсе. Нет колодки или гнёзд ни у одного провода — "" (прежний эскиз). */
export function etkFigHousing(operation: Row): string {
  const hs = operation.housing as EtkHousing | undefined;
  if (!hs || operation.type !== "insTerm") return "";
  const wires = list(obj(operation.fields).wires);
  const pinned = wires.filter((wire) => Array.isArray(wire.pins) && (wire.pins as number[]).length);
  if (!pinned.length) return "";
  const byPin: Record<number, string> = {}, rows: Array<{ name: string; pin: number | null; color: string; base?: string; tail?: string; net?: string }> = [];
  wires.forEach((wire) => {
    const name = wireName(wire), pins = Array.isArray(wire.pins) ? wire.pins as number[] : [];
    if (!pins.length) rows.push({ name, pin: null, color: etkWireColor(name) });
    pins.forEach((pin) => {
      const core = pinCoreName(wire, pin), net = pinCoreNet(wire, pin), color = pinCoreColor(wire, pin) || name;
      byPin[pin] = color;
      // Цепь — после названия провода: у одноцветных жил различает гнёзда только она.
      rows.push({ name: `${core ? `${name}, ${core}` : name}${net ? ` · ${net}` : ""}`, base: name, tail: core ? `, ${core}` : "", net, pin, color: etkWireColor(color) });
    });
  });
  rows.sort((a, b) => (a.pin ?? 1e9) - (b.pin ?? 1e9));
  const many = rows.length > 10, listX = many ? 500 : 600, faceArea = listX - 60;
  const round = hs.kind === "round" || hs.kind === "barrel";
  const sc = round ? 22 : Math.max(16, Math.min(46, faceArea / connectorFaceUnits(hs) / 1.15));
  const g = etkHousingSvg(hs, 0, 0, sc, byPin);
  const connector = str(operation.connector).trim();
  // Название разъёма в операции часто и есть артикул колодки («SMP-02V-BC») — в подписи он один раз, а не «SMP-02V-BC · SMP-02V-BC · …».
  const heading = [connector && !/^\d+$/.test(connector) ? connector : "", str(hs.art).trim()].filter((part, at, all) => part && all.findIndex((other) => other.toLowerCase() === part.toLowerCase()) === at);
  const caption = `${[...heading, connectorSummary(hs)].filter(Boolean).join(" · ")} — со стороны монтажа, провода к вам`;
  let s = fitText(16, 26, caption, FIG_W - 32, "m");
  const topView = housingTopView(hs, rows, connector && !/^\d+$/.test(connector) ? connector : str(hs.art));
  const warn = housingWarn(hs);
  const x0 = Math.max(24, (faceArea - g.w) / 2 + 12), top = 50;
  s += `<g data-part="face" transform="translate(${f(x0)},${top})">${g.body}</g>`;
  let y = top + g.h + 30;
  const free = etkEmptyCavities(hs, Object.keys(byPin).map(Number));
  if (free.length) {
    // Гнездо неизвестно у k проводов — они занимают k из «свободных»: пусты на k меньше, и это сказано.
    const unknown = rows.filter((row) => row.pin == null), empty = free.length - unknown.length;
    const unknownText = unknown.length ? `, ${unknown.length === 1 ? "одно занято" : `занято ${unknown.length}:`} ${unknown.map((row) => row.name.split(/\s+/)[0]).join(", ")}` : "";
    const label = unknown.length ? `${empty > 0 ? `${empty} гнёзд пусты` : "пустых гнёзд нет"}${unknownText}` : free.length >= 5 ? `остальные ${free.length} гнёзд пусты` : `пусто: ${pinRanges(free)}`;
    s += chip(24, y, label, "calc");
    y += 30;
  }
  if (warn) { s += chip(24, y, warn.length > 90 ? `${warn.slice(0, 89)}…` : warn, "warn"); y += 30; }
  // Список «провод → гнездо».
  const perCol = many ? Math.ceil(rows.length / 2) : rows.length, colW = many ? 232 : 340, rowH = many ? 26 : 30;
  s += text(listX, 56, "Провод → гнездо", "m");
  rows.forEach((row, i) => {
    const col = Math.floor(i / perCol), x = listX + col * colW, cy = 84 + (i % perCol) * rowH;
    s += wireLine(x, cy - 4, x + 30, cy - 4, row.color, 10) + (row.net ? netLabel(x + 40, cy, row.base ?? row.name, row.tail ?? "", row.net, colW - 80) : fitText(x + 40, cy, row.name, colW - 80, "l"));
    s += row.pin == null ? chip(x + colW - chipWidth("гнездо — нет в карте") - 4, cy, "гнездо — нет в карте") : text(x + colW - 22, cy, `→ ${row.pin}`, "b", "end");
  });
  y = Math.max(y, 84 + perCol * rowH + 10);
  if (!topView) return figSvg(y + 6, s, "housing");
  return figSvg(y + 6 + topView.h, `<g data-part="top-view">${topView.svg}</g><line x1="16" y1="${topView.h - 8}" x2="${FIG_W - 16}" y2="${topView.h - 8}" stroke="#e2e4ea"/><g transform="translate(0,${topView.h})">${s}</g>`, "housing");
}

// ---------- 9. Резка трубок и оплётки ----------
const TUBE_ROWS = 7;
/** Резка трубок и оплётки: строка на вид материала — кусок в масштабе длины, «12 ±1 мм», «× 80 шт» (на партию, когда тираж
 *  известен; иначе «на изделие» — число не выдумывается). Печать маркировочной трубки рисует прежний эскиз. */
export function etkFigTubeCut(operation: Row, batch = 0): string {
  const code = `${str(operation.code)} ${str(operation.tmplHint)}`.toUpperCase();
  if (/(^|\s)(PRINT_MARK_TUBE|INS_MARK_TUBE_AUTO|PRINT_MARK_LABEL)/.test(code)) return "";
  const pieces = etkTubePieces(operation);
  if (!pieces.length) return "";
  const shown = pieces.slice(0, TUBE_ROWS), tolerance = etkTolerance(obj(operation.fields).cutTolerance);
  const lens = shown.map((piece) => num(piece.len)), longest = Math.max(1, ...lens), x0 = 300, k = Math.min(2.7, 470 / longest);
  const perBatch = shown.every((piece) => piece.perBatch || batch > 0);
  let s = text(16, 24, `Длина кусков — в масштабе. Число — ${perBatch ? "на партию" : "на изделие"}.`, "m");
  shown.forEach((piece, i) => {
    const y = 74 + i * 62, len = lens[i], w = Math.max(len * k, 24), xe = x0 + w;
    const title = piece.name || piece.label, kind = /оплёт|оплет/i.test(title) ? "braid" : /пвх|гофр/i.test(title) ? "pvc" : "tut";
    const fill = kind === "tut" ? "#fff" : kind === "pvc" ? "rgba(29,79,145,.22)" : "url(#figBraid)";
    s += fitText(16, y + 5, title, 270, "b");
    if (len > 0) {
      s += `<rect data-part="${kind}" x="${x0}" y="${y - 16}" width="${f(w)}" height="32" rx="${kind === "tut" ? 6 : 8}" fill="${fill}" stroke="#333" stroke-width="1.8"/>`;
      s += text(xe + 16, y + 6, lenLabel(piece.len, tolerance), "dim", "start", `data-cut-length="${len}"`);
    } else {
      s += `<path d="M${x0},${y - 16} h200 l8,8 l-8,8 l8,8 l-8,8 l8,8 h-208 z" fill="${fill}" stroke="#333" stroke-width="1.8" stroke-dasharray="5 3"/>` + chip(x0 + 236, y, gapText("длина"));
    }
    const total = piece.perBatch ? piece.count : batch > 0 ? piece.count * batch : piece.count;
    s += text(FIG_W - 36, y + 6, `× ${String(Math.round(total * 100) / 100).replace(".", ",")} шт${perBatch ? "" : " на изделие"}`, "dim", "end", 'data-count="1"');
  });
  const more = pieces.length - shown.length;
  if (more > 0) s += text(16, 74 + shown.length * 62, `и ещё ${more}`, "m");
  return figSvg(74 + shown.length * 62 + (more > 0 ? 16 : -20), s, "tubecut");
}

/** Рисунок операции по виду; "" — данных мало или вид без нового рисунка (остаётся прежний эскиз). */
export function etkBuiltFigure(operation: Row, batch = 0, ctx: FigContext = {}): string {
  return etkFigSpliceSets(operation, ctx) || etkFigSplice(operation, ctx) || etkFigSpliceDoc(operation, ctx) || etkFigWrap(operation, ctx) || etkFigWrapDoc(operation, ctx) || etkFigTube(operation, ctx) || etkFigTubeDoc(operation, ctx) || etkFigSolder(operation) || etkFigCut(operation, batch) || etkFigTubeCut(operation, batch) || etkFigLug(operation) || etkFigCrimp(operation) || etkFigHousing(operation) || "";
}

export type { FigContext };
export { esc, mm };
