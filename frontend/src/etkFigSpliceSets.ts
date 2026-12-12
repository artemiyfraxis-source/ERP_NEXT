// Рисунок 06 «Сросток» с настоящим составом (docs/design/TC-MOCK-FIG, рендеры 06-srostok-sets-*): читает `operation.fields.spliceSets` —
// состав каждой гильзы, который сервер дописывает к документу при чтении: `{ name, size, ends: [{ side: "A" | "B", wire, color, to }] }`.
// По блоку на гильзу, друг под другом (не больше трёх, остальные — строкой «Ещё сростки»): слева провода стороны А, справа Б, каждый
// своего цвета с названием, а «→ X1:2» / «→ С2» / «→ свободный конец» — куда он идёт, когда это записано. Ключа нет — "" (рисунок по числу
// проводов, `etkFigSpliceDoc`, и его пометка «по чертежу»).
import { FIG_W, chip, chipWidth, figSvg, f, fitText, gapText, text, textSize, textWidth, wirePath, wireFill } from "./etkFigKit";
import type { FigContext } from "./etkFigSplice";

type Row = Record<string, unknown>;
const obj = (value: unknown): Row => (value && typeof value === "object" && !Array.isArray(value) ? value as Row : {});
const list = (value: unknown): Row[] => (Array.isArray(value) ? value.filter((item) => item && typeof item === "object") as Row[] : []);
const str = (value: unknown) => (value == null ? "" : String(value));
const comma = (value: string) => value.replace(/(\d)\.(?=\d)/g, "$1,");
const MAX_SETS = 3;
const MAX_ENDS = 6;
const noun = (n: number) => (n === 1 ? "провод" : n >= 2 && n <= 4 ? "провода" : "проводов");

type SetEnd = { wire: string; color: string; to: string };
type Sleeve = { name: string; left: SetEnd[]; right: SetEnd[] };

/** Куда идёт провод: «X1:2», «С2» — как записано; «хвост» — свободный конец; не записано — "". */
const target = (to: string) => (/^хвост$/i.test(to.trim()) ? "свободный конец" : to.trim());

/** Гильзы операции из `fields.spliceSets`; пусто — ключа нет или в нём нет проводов. */
export function etkSpliceSets(operation: Row): Sleeve[] {
  return list(obj(operation.fields).spliceSets).map((set, index) => {
    const ends = list(set.ends).map((end) => ({ side: str(end.side).trim().toUpperCase(), wire: str(end.wire).trim(), color: str(end.color).trim(), to: target(str(end.to)) }));
    const pick = (side: string): SetEnd[] => ends.filter((end) => end.side === side && (end.wire || end.color)).map(({ wire, color, to }) => ({ wire, color, to }));
    return { name: str(set.name).trim() || `С${index + 1}`, left: pick("A"), right: pick("B") };
  }).filter((sleeve) => sleeve.left.length || sleeve.right.length);
}

export function etkFigSpliceSets(operation: Row, ctx: FigContext = {}): string {
  if (str(operation.type) !== "splice") return "";
  const sets = etkSpliceSets(operation);
  if (!sets.length) return "";
  const multi = sets.length > 1, shown = sets.slice(0, MAX_SETS);
  const rowH = multi ? 32 : 40, thick = multi ? 9 : 12, sx1 = 400, sx2 = 566, xl = 24, xr = 942;
  const facts = ctx.facts?.splice;
  const part = list(operation.components).find((row) => !/ТТК|ТУТ|трубк|термоус/i.test(`${str(row.art)} ${str(row.name)}`));
  const sleeveName = facts?.sleeve || str(part?.art || part?.name).trim();
  const method = facts?.method ?? "";
  const crimped = method === "sleeve" || (!method && !!sleeveName);
  const strip = obj(obj(ctx.config).strip), stripLen = strip.a || strip.b ? str(strip.lenA || strip.lenB).trim() : "";

  const label = (end: SetEnd) => end.wire || end.color;
  const tint = (end: SetEnd) => wireFill(end.color || end.wire);
  let s = "", y = multi ? 22 : 30;
  if (!multi) { s += text(FIG_W / 2, y, `Сросток ${shown[0].name}`, "b", "middle"); y += 14; }
  shown.forEach((sleeve) => {
    const left = sleeve.left.slice(0, MAX_ENDS), right = sleeve.right.slice(0, MAX_ENDS);
    const n = Math.max(left.length, right.length), h = n * rowH + 24, top = y + (multi ? 34 : 14), cy = top + h / 2;
    if (multi) s += text(24, y + 16, `Сросток ${sleeve.name} · ${sleeve.left.length} + ${sleeve.right.length} ${noun(sleeve.right.length)}`, "b");
    const spread = (count: number, i: number) => cy + (i - (count - 1) / 2) * 8;
    left.forEach((end, i) => {
      const yy = top + 18 + i * rowH, ty = spread(left.length, i), name = label(end);
      s += wirePath(`M${xl},${f(yy)} L170,${f(yy)} C290,${f(yy)} 290,${f(ty)} ${sx1},${f(ty)}`, tint(end), thick);
      s += fitText(xl, yy - 9, name, end.to ? 330 : 360, "l");
      if (end.to) { const at = xl + Math.min(textWidth(name, 15) * 0.93, 330) + 10; s += fitText(at, yy - 9, `→ ${end.to}`, sx1 - at, "b"); }
    });
    right.forEach((end, i) => {
      const yy = top + 18 + i * rowH, ty = spread(right.length, i), name = label(end);
      s += wirePath(`M${sx2},${f(ty)} C676,${f(ty)} 676,${f(yy)} 796,${f(yy)} L${xr},${f(yy)}`, tint(end), thick);
      if (end.to) {
        const arrow = `→ ${end.to}`, room = Math.min(textWidth(arrow, 15) * 0.97, 190);
        s += fitText(xr, yy - 9, arrow, room, "b", "end");
        s += fitText(xr - room - 10, yy - 9, name, 330, "l", "end");
      } else s += fitText(xr, yy - 9, name, 360, "l", "end");
    });
    s += `<rect data-part="sleeve" x="${sx1}" y="${f(cy - 20)}" width="${sx2 - sx1}" height="40" rx="10" fill="#d8dcdf" stroke="#333" stroke-width="2"/>` +
      [sx1 + 34, sx1 + 58, sx2 - 58, sx2 - 34].map((x) => `<line x1="${x}" y1="${f(cy - 18)}" x2="${x}" y2="${f(cy + 18)}" stroke="#555" stroke-width="3"/>`).join("") +
      textSize((sx1 + sx2) / 2, cy + 6, sleeve.name, 17);
    y = top + h + 4;
  });
  if (sets.length > shown.length) { s += text(24, y + 14, `Ещё сростки: ${sets.length - shown.length} (${sets.slice(shown.length).map((item) => item.name).join(", ")})`, "m"); y += 24; }
  const parts: string[] = [];
  if (crimped && sleeveName) parts.push(/^гильза/i.test(sleeveName) ? sleeveName : `Гильза ${sleeveName}`);
  if (crimped && stripLen) parts.push(`зачистка ${comma(stripLen)} мм`);
  if (method === "weld") parts.push("Ультразвуковая сварка");
  y += 4;
  if (parts.length) { s += text(24, y + 14, parts.join(" · "), "dim"); y += 26; }
  let cx = 24;
  const gaps = [crimped && !sleeveName ? "гильза: артикул — нет в карте" : "", crimped && !stripLen ? gapText("зачистка") : ""].filter(Boolean);
  gaps.forEach((gap) => { s += chip(cx, y + 10, gap); cx += chipWidth(gap) + 10; });
  if (gaps.length) y += 28;
  return figSvg(y + 10, s, "splice");
}
