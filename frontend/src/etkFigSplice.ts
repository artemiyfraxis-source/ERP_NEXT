// Рисунок 06 «Сросток» листа «У станка» (docs/design/TC-MOCK-FIG, рендер 06-srostok-*): слева провода одной стороны, справа другой,
// гильза С1 между ними с трубкой поверх. Состав сростка — из снимка формы генератора (`build_config.gen_state`, тот же источник, что
// у эскиза ПФ «Пайка С…»); гильза — из «Комплектующих» операции; зачистка — из `build_config.strip`; ТУТ — из слоя сростка формы.
// Снимка нет или в нём нет этого сростка — "" (прежний эскиз ПФ).
import { harnessModel } from "./etkPfScheme";
import type { PfBranch } from "./etkPfArt";
import type { FigFacts } from "./etkFigFacts";
import { chip, chipWidth, figSvg, fitText, gapText, text, textSize, wirePath, wireFill, FIG_W } from "./etkFigKit";

type Row = Record<string, unknown>;
const obj = (value: unknown): Row => (value && typeof value === "object" && !Array.isArray(value) ? value as Row : {});
const list = (value: unknown): Row[] => (Array.isArray(value) ? value.filter((item) => item && typeof item === "object") as Row[] : []);
const str = (value: unknown) => (value == null ? "" : String(value));
const comma = (value: string) => value.replace(/(\d)\.(?=\d)/g, "$1,");

/** Что рисунку нужно сверх самой операции: снимок формы генератора, строка генератора этой операции и ветвь — что уже надето
 *  на провода этой ветви ДО операции (`etkFigContext`); экран, окно, печать листа и печать комплекта собирают её одинаково. */
/** `designation` — обозначение разъёма операции по КД («X1», etkOperationEndpoint): рисунок подписывает им разъём вместо поля
 *  `connector`, в котором у сложной сборки служебный перечень концов. */
export type FigContext = { config?: Row; generator?: Row; branch?: PfBranch | null; facts?: FigFacts; designation?: string };

/** Провод одной стороны сростка: имя из карты, цвет, и сечение, если оно в названии. */
type SideWire = { name: string; color: string };

export function etkFigSplice(operation: Row, ctx: FigContext = {}): string {
  if (str(operation.type) !== "splice" || !ctx.config) return "";
  const model = harnessModel(ctx.config);
  if (!model) return "";
  const own = ctx.generator ?? {};
  const names = [...str(own.branch).matchAll(/[СC]\s*(\d+)/g)].map((match) => `С${match[1]}`);
  const splices = model.splices.filter((splice) => !names.length || names.includes(splice.name));
  if (!splices.length) return "";
  const splice = splices[0];
  const side = (key: "A" | "B"): SideWire[] => splice.ends.filter((end) => end.side === key).map((end) => {
    const wire = model.wires[end.idx];
    return { name: wire?.name || `провод ${end.idx + 1}`, color: wire?.color ?? wireFill("") };
  });
  // Провода, которые пришли от разъёмов А, — слева (сторона сростка Б), как в эскизе ПФ.
  const left = side("B"), right = side("A");
  if (!left.length && !right.length) return "";
  const method = str(own.method).trim();
  const sleeve = list(operation.components).find((row) => !/ТТК|ТУТ|трубк|термоус/i.test(`${str(row.art)} ${str(row.name)}`));
  const sleeveName = str(sleeve?.art || sleeve?.name).trim();
  const strip = obj(obj(ctx.config).strip), stripLen = strip.a || strip.b ? str(strip.lenA || strip.lenB).trim() : "";
  const crimped = method === "sleeve" || (!method && !!sleeve);
  const tube = model.spliceTube, tubeLen = model.spliceTubeLen;

  const n = Math.max(left.length, right.length, 1), H = Math.min(300, Math.max(120, n * 66)), top = 60;
  const sx1 = 392, sx2 = 574, sy = top + H / 2;
  const ys = (count: number) => Array.from({ length: count }, (_, i) => (count === 1 ? top + H / 2 : top + (i * H) / (count - 1)));
  let s = text(sx1 + (sx2 - sx1) / 2, 30, `Сросток ${splice.name}`, "b", "middle");
  const lys = ys(left.length), rys = ys(right.length);
  left.forEach((wire, i) => {
    const y = lys[i], ty = sy + (i - (left.length - 1) / 2) * 9;
    s += wirePath(`M60,${y} L190,${y} C300,${y} 300,${ty} ${sx1},${ty}`, wire.color, 12) + fitText(60, y - 14, wire.name, 320, "l");
  });
  right.forEach((wire, i) => {
    const y = rys[i], ty = sy + (i - (right.length - 1) / 2) * 8;
    s += wirePath(`M${sx2},${ty} C690,${ty} 690,${y} 790,${y} L906,${y}`, wire.color, 12) + fitText(906, y - 14, wire.name, 320, "l", "end");
  });
  s += `<rect data-part="tube" x="${sx1 - 18}" y="${sy - 40}" width="${sx2 - sx1 + 36}" height="80" rx="14" fill="rgba(0,176,155,.1)" stroke="#0e6f68" stroke-width="2" stroke-dasharray="6 4"/>`;
  s += `<rect data-part="sleeve" x="${sx1}" y="${sy - 22}" width="${sx2 - sx1}" height="44" rx="10" fill="#d8dcdf" stroke="#333" stroke-width="2"/>` +
    [sx1 + 36, sx1 + 62, sx2 - 62, sx2 - 36].map((x) => `<line x1="${x}" y1="${sy - 20}" x2="${x}" y2="${sy + 20}" stroke="#555" stroke-width="3"/>`).join("");
  s += textSize((sx1 + sx2) / 2, sy + 6, splice.name, 18);
  if (tube) s += text((sx1 + sx2) / 2, sy - 48, "трубка ТУТ", "m", "middle");
  let y = top + H + 40;
  const sideLine = (title: string, wires: SideWire[]) => {
    s += fitText(60, y, `${title} · ${wires.length} ${wires.length === 1 ? "провод" : wires.length < 5 ? "провода" : "проводов"}: ${wires.map((wire) => wire.name).join(", ")}`, FIG_W - 120, "b");
    y += 26;
  };
  if (left.length) sideLine("Сторона А", left);
  if (right.length) sideLine("Сторона Б", right);
  y += 8;
  const parts: string[] = [];
  if (crimped) {
    if (sleeveName) parts.push(/^гильза/i.test(sleeveName) ? sleeveName : `Гильза ${sleeveName}`);
    if (stripLen) parts.push(`зачистка ${comma(stripLen)} мм`);
  } else if (method) parts.push(method === "weld" ? "Ультразвуковая сварка" : "");
  if (parts.filter(Boolean).length) { s += text(60, y, parts.filter(Boolean).join(" · "), "dim"); y += 26; }
  let cx = 60;
  const gaps: string[] = [];
  if (crimped && !sleeveName) gaps.push("гильза: артикул — нет в карте");
  if (crimped && !stripLen) gaps.push(gapText("зачистка"));
  gaps.forEach((label) => { s += chip(cx, y, label); cx += chipWidth(label) + 10; });
  if (gaps.length) y += 28;
  if (tube) {
    s += text(60, y, `${/^(?:ТУТ|ТТК)/i.test(tube) ? "" : "ТУТ "}${tube}${tubeLen ? ` · ${comma(tubeLen)} мм` : ""}`, "dim");
    if (!tubeLen) s += chip(60 + 150, y - 5, gapText("длина ТУТ"));
    y += 28;
  }
  if (splices.length > 1) { s += text(60, y, `Ещё сростки: ${splices.slice(1).map((item) => item.name).join(", ")}`, "m"); y += 20; }
  return figSvg(y + 6, s, "splice");
}
