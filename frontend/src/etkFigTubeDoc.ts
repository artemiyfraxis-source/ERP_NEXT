// Рисунок 07 «Надеть / усадить трубку ТУТ и метку» по данным самого документа (`etkFigFacts`): без снимка генератора и без `branch`.
// Пучок — провода, которые карта называет (цвет и имя); не называет — нейтральный пучок с подписью «на провод / на жгут / на сросток / на
// разъём». На нём куски трубки: название с цветом, длина, число; метка — с надписью. «Надеть» — штрих (трубка ждёт на проводе),
// «Усадить» — сплошная, облегает. Чего в карте нет — плашка «… — нет в карте»; места от колодки в карте нет — размера нет.
import { wireColorKnown } from "./connectorArt";
import { FIG_W, chip, chipWidth, dimLine, f, figSvg, fitText, gapText, text, wireLine } from "./etkFigKit";
import type { FigContext } from "./etkFigSplice";
import type { FactMark, FactTube, TubeFacts } from "./etkFigFacts";

type Row = Record<string, unknown>;
const comma = (value: string) => value.replace(/(\d)\.(?=\d)/g, "$1,");
const TEAL = "#0e6f68";
const MAX_STRANDS = 6;
const MAX_PIECES = 4;
const TUBE_RE = /трубк|ТУТ|ТТК|термо|кембр/i;

/** Заливка трубки по слову цвета в названии: «белая» — светлая, «прозрачная» — почти без заливки, нет слова — нейтральная серая. */
function tubeFill(name: string): string {
  if (/прозрачн/i.test(name)) return "rgba(255,255,255,.35)";
  return wireColorKnown(name) ?? "#cfd8dc";
}

const TARGET_WORD: Record<string, string> = { wire: "на провода", splice: "на сросток", connector: "на разъём", harness: "на жгут", mark: "на пучок" };
const targetPhrase = (t: TubeFacts) => {
  if (t.target === "splice" && /^сросто?к/i.test(t.targetName)) return `на ${t.targetName}`;
  const word = TARGET_WORD[t.target] ?? "";
  return t.target === "wire" && t.wires.length === 1 ? "на провод" : [word, t.target === "splice" || t.target === "connector" ? t.targetName : ""].filter(Boolean).join(" ");
};

type Piece = { kind: "tube" | "mark"; title: string; sub: string; len: string; count: number; tube?: FactTube; mark?: FactMark };

/** 07 по данным документа; "" — документ не называет ни трубки, ни метки (остаётся прежний эскиз). */
export function etkFigTubeDoc(operation: Row, ctx: FigContext = {}): string {
  const t = ctx.facts?.tube;
  if (!t || (!t.tubes.length && !t.marks.length)) return "";
  const pieces: Piece[] = t.marks.length
    ? t.marks.map((mark) => ({ kind: "mark", title: mark.text, sub: [mark.material, mark.place ? `место: ${mark.place}` : ""].filter(Boolean).join(" · "), len: mark.length, count: 1, mark }))
    : t.tubes.map((tube) => ({ kind: "tube", title: tube.name, sub: "", len: tube.len, count: tube.count, tube }));
  const shown = pieces.slice(0, MAX_PIECES), verb = t.on ? "Надеть" : "Усадить", phrase = targetPhrase(t);
  const wires = t.wires.slice(0, MAX_STRANDS), n = Math.max(wires.length, 1), rowH = n <= 4 ? 22 : 18, top = 118, h = n * rowH + 14;
  const hasEnd = t.target === "connector" || t.target === "splice";
  const x0 = 24, endW = t.target === "splice" ? 150 : 72, xw0 = hasEnd && t.target === "connector" ? x0 + endW : x0, xw1 = 770;
  const noun = t.marks.length ? (shown.length > 1 ? "метки" : "метку") : shown.length > 1 ? "трубки" : "трубку";
  const head = !t.marks.length && shown.length === 1 ? `${verb} ${shown[0].title}${shown[0].count ? ` — ${comma(String(shown[0].count))} шт` : ""}${phrase ? ` ${phrase}` : ""}`
    : `${verb} ${noun}${phrase ? ` ${phrase}` : ""}${!t.on ? " (усадка на месте)" : ""}`;
  let s = fitText(FIG_W / 2, 28, head, 900, "b", "middle");
  // Пучок: провода своими цветами с именами справа; нет названных проводов — нейтральный пучок с подписью, чем он назван в карте.
  if (wires.length) {
    wires.forEach((wire, i) => {
      const y = top + 7 + i * rowH;
      s += wireLine(xw0, y, xw1, y, wire.color, rowH - 5) + fitText(xw1 + 14, y + 5, wire.count > 1 ? `${wire.name} ×${wire.count}` : wire.name, FIG_W - xw1 - 24, "l");
    });
  } else {
    const y = top + h / 2;
    s += `<g data-part="bundle-stub">${wireLine(xw0, y, xw1, y, "#9aa3aa", 18)}</g>` + text(xw1 + 14, y + 5, phrase.replace(/^на /, "") || "пучок", "l");
  }
  if (t.target === "connector") {
    s += `<rect data-part="connector" x="${x0}" y="${top - 7}" width="${endW}" height="${h}" rx="8" fill="#eceff1" stroke="#333" stroke-width="2"/>` +
      (t.targetName ? fitText(x0 + endW / 2, top + h / 2 - 2, t.targetName, endW - 10, "b", "middle") : text(x0 + endW / 2, top + h / 2 - 2, "разъём", "l", "middle"));
  }
  let sx = hasEnd ? x0 + endW + 40 : x0 + 90;
  if (t.target === "splice") {
    const sleeve = { x: 250, w: 130 };
    s += `<rect data-part="sleeve" x="${sleeve.x}" y="${top + h / 2 - 20}" width="${sleeve.w}" height="40" rx="10" fill="#d8dcdf" stroke="#333" stroke-width="2"/>` +
      [sleeve.x + 30, sleeve.x + 56, sleeve.x + sleeve.w - 56, sleeve.x + sleeve.w - 30].map((x) => `<line x1="${x}" y1="${top + h / 2 - 18}" x2="${x}" y2="${top + h / 2 + 18}" stroke="#555" stroke-width="3"/>`).join("");
    sx = t.on ? 100 : sleeve.x - 14;
  }
  const lens = shown.map((piece) => Number(piece.len.replace(",", ".")) || 0), longest = Math.max(1, ...lens);
  shown.forEach((piece, i) => {
    const len = lens[i], isMark = piece.kind === "mark";
    const w = isMark ? 78 : len > 0 ? Math.min(150, Math.max(44, (len / longest) * 120)) : 70;
    const box = t.target === "splice" && !t.on && !isMark ? 158 : w, x = sx + (t.target === "splice" && !t.on ? 0 : i * (w + 14));
    const tall = t.on ? 6 : 0;
    const fill = isMark ? "#fff" : tubeFill(piece.title);
    s += `<rect data-part="${isMark ? "mark-new" : "tube-new"}" x="${f(x)}" y="${top - 6 - tall}" width="${f(box)}" height="${h - 2 + tall * 2}" rx="${isMark ? 8 : 10}" fill="${fill}" fill-opacity="${isMark ? "1" : t.on ? ".6" : ".92"}" ` +
      `stroke="${TEAL}" stroke-width="2.4"${t.on ? ' stroke-dasharray="6 4"' : ""}/>`;
    if (isMark) s += piece.title ? fitText(x + box / 2, top + h / 2 - 2, piece.title, box - 12, "b", "middle") : text(x + box / 2, top + h / 2 - 2, "?", "xl", "middle");
    else if (piece.count > 1) s += text(x + box / 2, top + h / 2 + 4, `× ${comma(String(piece.count))}`, "b", "middle");
    if (len > 0) s += dimLine(x, x + box, top - 24, { e1: 8, e2: 8 }) + text(x + box / 2, top - 34, `${comma(piece.len)} мм`, "dim", "middle", 'data-piece-length="1"');
  });
  let y = top + h + 30;
  shown.forEach((piece) => {
    const line = piece.kind === "mark" ? [piece.title ? `«${piece.title}»` : "", piece.sub].filter(Boolean).join(" · ")
      : [piece.title, piece.len ? `${comma(piece.len)} мм` : "", piece.count ? `${comma(String(piece.count))} шт на изделие` : ""].filter(Boolean).join(" · ");
    s += fitText(24, y, line || "метка", 600, "b");
    let x = 24 + Math.min(600, Math.max(60, line.length * 8.4)) + 14;
    const m = piece.mark;
    const gaps = piece.kind === "mark"
      ? [!piece.title ? gapText("надпись") : "", !m?.material ? gapText("трубка") : "", !piece.len && (!m?.material || TUBE_RE.test(m.material)) ? gapText("длина") : "", !m?.place ? gapText("где надеть") : ""]
      : [!piece.len ? gapText("длина") : "", !piece.count ? gapText("число") : ""];
    gaps.filter(Boolean).forEach((label) => { s += chip(x, y - 5, label); x += chipWidth(label) + 8; });
    y += 28;
  });
  if (pieces.length > shown.length) { s += text(24, y, `и ещё ${pieces.length - shown.length}`, "m"); y += 20; }
  s += text(24, y, "Положение и длина участка на рисунке не в масштабе; расстояния от колодки в карте операции нет — место по чертежу.", "m");
  return figSvg(y + 22, s, "tube");
}
