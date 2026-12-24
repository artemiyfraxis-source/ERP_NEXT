// Рисунок 06 «Сросток» по данным самой карты (`etkFigFacts.spliceFacts`): без снимка формы генератора. Число проводов в каждом сростке —
// из метки операции («Сростки X10, X9 … по 3, 4 провода»); имена и цвета проводов — из «принимает» операции. Карта не хранит, какие именно
// провода в каком сростке и с какой стороны, поэтому у одного сростка рисуются названные провода, у нескольких — по сростку строка
// нейтральных жил с числом, а названные провода перечислены строкой «Провода операции». Нет гильзы, зачистки, числа — плашки.
import { FIG_W, chip, chipWidth, figSvg, fitText, gapText, text, wireLine } from "./etkFigKit";
import type { FigContext } from "./etkFigSplice";

type Row = Record<string, unknown>;
const obj = (value: unknown): Row => (value && typeof value === "object" && !Array.isArray(value) ? value as Row : {});
const str = (value: unknown) => (value == null ? "" : String(value));
const comma = (value: string) => value.replace(/(\d)\.(?=\d)/g, "$1,");
const word = (n: number) => `${n} ${n === 1 ? "провод" : n >= 2 && n <= 4 ? "провода" : "проводов"}`;
const MAX_ROWS = 3;
const MAX_STRANDS = 6;

export function etkFigSpliceDoc(operation: Row, ctx: FigContext = {}): string {
  const facts = ctx.facts?.splice;
  if (!facts || str(operation.type) !== "splice" || (!facts.counts.length && !facts.wires.length)) return "";
  const known = facts.wires.reduce((sum, wire) => sum + wire.count, 0);
  const units = Math.max(facts.names.length, facts.counts.length, 1), shown = Math.min(units, MAX_ROWS);
  const named = units === 1 && facts.wires.length > 0 && (!facts.counts[0] || facts.counts[0] === known);
  const strip = obj(obj(ctx.config).strip), stripLen = strip.a || strip.b ? str(strip.lenA || strip.lenB).trim() : "";
  const crimped = facts.method === "sleeve" || (!facts.method && !!facts.sleeve);
  const x0 = 24, x1 = 770, sx = 280, sw = 130;
  let s = fitText(FIG_W / 2, 28, units > 1 ? `Сростки ${facts.names.join(", ")} — ${units} шт` : `Сросток${facts.names[0] ? ` ${facts.names[0]}` : ""}`, 900, "b", "middle");
  let y = 52;
  for (let i = 0; i < shown; i += 1) {
    const strands = named ? facts.wires.slice(0, MAX_STRANDS).map((wire) => ({ color: wire.color, name: wire.count > 1 ? `${wire.name} ×${wire.count}` : wire.name }))
      : Array.from({ length: Math.min(facts.counts[i] || (units === 1 ? known : 0) || 1, MAX_STRANDS) }, () => ({ color: "#9aa3aa", name: "" }));
    const n = strands.length, rowH = n <= 4 ? 22 : 18, h = n * rowH + 14, top = y + 20;
    strands.forEach((strand, k) => {
      const yy = top + 7 + k * rowH;
      s += wireLine(x0, yy, x1, yy, strand.color, rowH - 5) + (strand.name ? fitText(x1 + 14, yy + 5, strand.name, FIG_W - x1 - 24, "l") : "");
    });
    s += `<rect data-part="sleeve" x="${sx}" y="${top + h / 2 - 20}" width="${sw}" height="40" rx="10" fill="#d8dcdf" stroke="#333" stroke-width="2"/>` +
      [sx + 30, sx + 56, sx + sw - 56, sx + sw - 30].map((x) => `<line x1="${x}" y1="${top + h / 2 - 18}" x2="${x}" y2="${top + h / 2 + 18}" stroke="#555" stroke-width="3"/>`).join("");
    const count = facts.counts[i] || (units === 1 ? known : 0);
    const title = [facts.names[i] ?? "", count ? word(count) : ""].filter(Boolean).join(" · ");
    if (!named && title) s += fitText(x1 + 14, top + h / 2 + 5, title, FIG_W - x1 - 24, "b");
    if (!named && !count) s += chip(x1 + 14, top + h / 2 + 30, gapText("проводов"));
    y = top + h + 8;
  }
  if (units > shown) { s += text(24, y + 14, `Ещё сростки: ${facts.names.slice(shown).join(", ")}`, "m"); y += 20; }
  y += 14;
  if (facts.wires.length && !named) {
    s += fitText(24, y, `Провода операции: ${facts.wires.map((wire) => (wire.count > 1 ? `${wire.name} ×${wire.count}` : wire.name)).join(", ")}`, FIG_W - 48, "b");
    y += 24;
    s += text(24, y, "Какие провода в каком сростке — по чертежу: в карте записано только их число.", "m");
    y += 24;
  }
  if (facts.others.length) { s += fitText(24, y, `Входит также: ${facts.others.join("; ")}`, FIG_W - 48, "l"); y += 24; }
  const parts: string[] = [];
  if (crimped && facts.sleeve) parts.push(/^гильза/i.test(facts.sleeve) ? facts.sleeve : `Гильза ${facts.sleeve}`);
  if (crimped && stripLen) parts.push(`зачистка ${comma(stripLen)} мм`);
  if (facts.method === "weld") parts.push("Ультразвуковая сварка");
  if (parts.length) { s += text(24, y, parts.join(" · "), "dim"); y += 26; }
  let cx = 24;
  const gaps = [crimped && !facts.sleeve ? "гильза: артикул — нет в карте" : "", crimped && !stripLen ? gapText("зачистка") : ""].filter(Boolean);
  gaps.forEach((label) => { s += chip(cx, y, label); cx += chipWidth(label) + 10; });
  if (gaps.length) y += 28;
  return figSvg(y + 6, s, "splice");
}
