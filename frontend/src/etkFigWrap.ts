// Рисунки 08 и 07 листа «У станка» (docs/design/TC-MOCK-FIG, рендеры 08-zashchita-*, 07-trubka-metka-*): пучок проводов своей
// ветви (имена и цвета из карты), на нём то, что уже надето к этой операции, и то, что надевают сейчас — рукав (гладкая трубка,
// гофра, оплётка), трубка ТУТ/ТТК или маркировочная трубка с надписью. Число — только из карты: длина рукава — `wrapLen`,
// длина и надпись метки — строка метки; расстояния от колодки или метки в карте нет — размера нет, есть подпись «положение — по
// чертежу». Нет ветви с проводами (или вид не наш) — "" и прежний эскиз.
import type { PfBranch } from "./etkPfArt";
import { etkWireColor } from "./etkDraw";
import { FIG_W, chip, chipWidth, dimLine, f, figSvg, fitText, gapText, text, wireLine } from "./etkFigKit";
import type { FigContext } from "./etkFigSplice";

type Row = Record<string, unknown>;
const obj = (value: unknown): Row => (value && typeof value === "object" && !Array.isArray(value) ? value as Row : {});
const list = (value: unknown): Row[] => (Array.isArray(value) ? value.filter((item) => item && typeof item === "object") as Row[] : []);
const str = (value: unknown) => (value == null ? "" : String(value));
const comma = (value: string) => value.replace(/(\d)\.(?=\d)/g, "$1,");
const TEAL = "#0e6f68";
const MAX_STRANDS = 8;

type Strand = { name: string; color: string };

/** Провода ветви: имя из карты и настоящий цвет; одно имя дважды (по жиле многожильного кабеля) — по своему цвету. */
function strands(branch: PfBranch): Strand[] {
  const seen = new Set<string>();
  return branch.wires.flatMap((name, index) => {
    const color = branch.colors?.[index] || etkWireColor(name), key = `${name}|${color}`;
    if (!name.trim() || seen.has(key)) return [];
    seen.add(key);
    return [{ name, color }];
  });
}

/** «X4 «A6» · 174047-2» → «X4»: название разъёма на рисунке. */
const connectorName = (branch: PfBranch) => branch.name.split(" · ")[0].replace(/\s*«[^»]*»/g, "").trim() || "разъём";
const mmText = (value: unknown) => { const t = str(value).trim(); return !t ? "" : /^\d+(?:[.,]\d+)?$/.test(t) ? `${comma(t)} мм` : comma(t); };

type Scene = { body: string; top: number; rowH: number; bottom: number; xs: number };

/** Пучок слева направо: разъём блоком, провода цветом от него до `x1`, имена справа; на пучке — уже надетое (ТТК у разъёма, метки). */
function scene(branch: PfBranch, items: Strand[], top: number, x1 = 770): Scene {
  const n = items.length, rowH = n <= 4 ? 22 : n <= 6 ? 18 : 15, h = n * rowH + 14, x0 = 24, bw = 72;
  let body = `<rect data-part="connector" x="${x0}" y="${top - 7}" width="${bw}" height="${h}" rx="8" fill="#eceff1" stroke="#333" stroke-width="2"/>` +
    fitText(x0 + bw / 2, top + h / 2 - 2, connectorName(branch), bw - 10, "b", "middle");
  items.forEach((item, i) => {
    const y = top + 7 + i * rowH;
    body += wireLine(x0 + bw, y, x1, y, item.color, rowH - 5) + fitText(x1 + 14, y + 5, item.name, FIG_W - x1 - 24, "l");
  });
  let xs = x0 + bw + 18;
  if (branch.sleeve) {
    body += `<rect data-part="sleeve" x="${xs}" y="${top - 5}" width="76" height="${h - 4}" rx="9" fill="#2f3b40" opacity=".94" stroke="#333" stroke-width="1.6"/>`;
    xs += 76 + 10;
  }
  branch.marks.slice(0, 3).forEach((mark) => {
    body += `<rect data-part="mark" x="${xs}" y="${top - 6}" width="58" height="${h - 2}" rx="8" fill="#fff" stroke="#333" stroke-width="2"/>` +
      fitText(xs + 29, top + h / 2 - 1, mark.text, 50, "b", "middle");
    xs += 58 + 10;
  });
  return { body, top, rowH, bottom: top + h, xs: xs + 6 };
}

/** «уже на жгуте: колодка X1, ТТК …, метка А6». */
function mounted(branch: PfBranch): string {
  const parts = [`колодка ${connectorName(branch)}`, ...(branch.sleeve ? [branch.sleeve.label] : []), ...branch.marks.map((mark) => `метка ${mark.text}`),
    ...(branch.twist ? ["свивка"] : []), ...(branch.braid ? [branch.braid.label] : [])];
  return `уже на жгуте: ${parts.join(", ")}`;
}

const WRAP_WORD = { braid: "оплётку", tube: "трубку ПВХ", corrugated: "гофру" } as const;
const WRAP_PART = { braid: "braid", tube: "pvc-tube", corrugated: "corrugated" } as const;

/** 08. Рукав на жгут: трубка ПВХ, гофра или оплётка — своего вида, с названием материала и длиной из карты. */
export function etkFigWrap(operation: Row, ctx: FigContext = {}): string {
  const own = ctx.generator ?? {}, kind = str(own.wrapKind);
  if (str(operation.type) !== "insWrap" || !(kind === "braid" || kind === "tube" || kind === "corrugated") || !ctx.branch) return "";
  const items = strands(ctx.branch).slice(0, MAX_STRANDS);
  if (!items.length) return "";
  const parts = list(operation.components), first = parts[0] ?? {};
  const material = (str(own.wrapName) || str(own.wrapArt) || str(first.name) || str(first.art)).trim(), length = mmText(own.wrapLen);
  const top = 92, sc = scene(ctx.branch, items, top);
  const x = sc.xs, w = Math.max(160, 750 - x), mid = x + w / 2, h = sc.bottom - sc.top - 10;
  const fill = kind === "tube" ? "rgba(29,79,145,.14)" : kind === "corrugated" ? "url(#figRib)" : "url(#figBraid)";
  // Название материала из карты уже называет вид («Трубка ТВ-50 ПВХ…», «Гофра…», «Оплётка…») — вид вторым разом не пишется.
  const named = /^(?:трубк|гофр|опл[её]тк)/i.test(material);
  const what = material ? (named ? `Надеть: ${material}` : `Надеть ${WRAP_WORD[kind]}: ${material}`) : `Надеть ${WRAP_WORD[kind]}`;
  let s = fitText(FIG_W / 2, 28, `${what}${kind === "tube" ? ", со свободного конца" : ""}`, 900, "b", "middle");
  if (!material) s += chip(24, 52, gapText("материал"));
  s += sc.body;
  s += `<rect data-part="${WRAP_PART[kind]}" x="${f(x)}" y="${top - 6}" width="${f(w)}" height="${h}" rx="12" fill="${fill}"${kind === "tube" ? "" : ' fill-opacity=".82"'} stroke="${TEAL}" stroke-width="2.4"${length ? "" : ' stroke-dasharray="6 4"'}/>`;
  if (length) s += dimLine(x, x + w, 66, { e1: 12, e2: 12 }) + text(mid, 56, length, "dim", "middle", `data-wrap-length="1"`);
  else s += chip(mid - chipWidth(gapText("длина")) / 2, 56, gapText("длина"));
  const y = sc.bottom + 30;
  s += text(24, y, mounted(ctx.branch), "m") + text(24, y + 18, "Положение на жгуте — по чертежу; длина участка на рисунке не в масштабе.", "m");
  return figSvg(y + 30, s, "wrap");
}

const labelMarks = (label: string) => {
  const tail = label.includes(" — ") ? label.slice(label.lastIndexOf(" — ") + 3) : "";
  return [...tail.matchAll(/«([^»]+)»/g)].map((match) => match[1]);
};
const TUBE_RE = /трубк|ТУТ|ТТК|термо|кембр/i;

/** 07. Надеть / усадить трубку: маркировочная — с надписью, материалом, длиной и «где» метки из карты; ТУТ/ТТК на разъёме — её названием. */
export function etkFigTube(operation: Row, ctx: FigContext = {}): string {
  const type = str(operation.type), own = ctx.generator ?? {};
  if ((type !== "insTut" && type !== "heatTut") || !ctx.branch || /^(insSpl|heatSpl)/.test(str(own.opKey))) return "";
  const items = strands(ctx.branch).slice(0, MAX_STRANDS);
  if (!items.length) return "";
  const fields = obj(operation.fields), rows = list(fields.markPlaces).length ? list(fields.markPlaces) : list(fields.marks);
  const marked = !!own.markTube || rows.length > 0;
  const on = type === "insTut", verb = on ? "Надеть" : "Усадить";
  const tubeName = (str(own.tutName) || str(own.tutArt) || str(list(operation.components)[0]?.art)).trim();
  if (!marked && !tubeName) return "";
  const top = 112, sc = scene(ctx.branch, items, top);
  let s = "", y = sc.bottom + 34;
  if (marked) {
    const marks = rows.length ? rows.map((row) => ({ text: str(row.text).trim(), material: str(row.material).trim(), place: str(row.place).trim(), length: mmText(row.length) }))
      : labelMarks(str(own.label)).map((mark) => ({ text: mark, material: "", place: "", length: "" }));
    const shown = marks.slice(0, 4);
    s += fitText(FIG_W / 2, 28, `${verb} ${shown.length > 1 ? "метки" : "метку"} на пучок${on ? "" : " (усадка на месте)"}`, 900, "b", "middle") + sc.body;
    shown.forEach((mark, i) => {
      const x = sc.xs + i * 90, boxW = 78;
      s += `<rect data-part="mark-new" x="${x}" y="${top - 6}" width="${boxW}" height="${sc.bottom - sc.top - 12}" rx="8" fill="#fff" stroke="${TEAL}" stroke-width="2.4"${mark.length ? "" : ' stroke-dasharray="6 4"'}/>`;
      s += mark.text ? fitText(x + boxW / 2, top + (sc.bottom - sc.top) / 2 - 6, mark.text, boxW - 12, "b", "middle") : text(x + boxW / 2, top + (sc.bottom - sc.top) / 2 - 6, "?", "xl", "middle");
      if (mark.length) s += dimLine(x, x + boxW, top - 18, { e1: 8, e2: 8 }) + text(x + boxW / 2, top - 28, mark.length, "dim", "middle", 'data-mark-length="1"');
    });
    if (shown.length === 1 && shown[0].text) {
      const cx = 640;
      s += text(cx + 170, 54, "Надпись на трубке", "m", "middle") + `<rect x="${cx + 50}" y="62" width="240" height="42" rx="10" fill="#fff" stroke="#333" stroke-width="2"/>` + fitText(cx + 170, 91, shown[0].text, 220, "xl", "middle");
    }
    s += text(24, y, mounted(ctx.branch), "m");
    y += 26;
    shown.forEach((mark) => {
      const line = [mark.text ? `«${mark.text}»` : "", mark.material, mark.place ? `место: ${mark.place}` : ""].filter(Boolean).join(" · ");
      let x = 24;
      s += fitText(x, y, line || "метка", 560, "b");
      x = 24 + Math.min(560, Math.max(60, line.length * 8.4)) + 14;
      const gaps = [!mark.text ? gapText("надпись") : "", !mark.material ? gapText("трубка") : "", !mark.length && (!mark.material || TUBE_RE.test(mark.material)) ? gapText("длина") : "", !mark.place ? gapText("где надеть") : ""].filter(Boolean);
      gaps.forEach((label) => { s += chip(x, y - 5, label); x += chipWidth(label) + 8; });
      y += 28;
    });
    s += text(24, y, "Расстояния от колодки до метки в карте операции нет — размер не рисуется; место — по чертежу.", "m");
    return figSvg(y + 22, s, "tube");
  }
  // ТУТ / ТТК на разъёме: трубка названием из карты; длины у этой операции в карте нет.
  const x = sc.xs, hh = sc.bottom - sc.top;
  s += fitText(FIG_W / 2, 28, `${verb} ${tubeName}`, 900, "b", "middle") + sc.body;
  s += `<rect data-part="tube-new" x="${x}" y="${top - 6}" width="120" height="${hh - 12}" rx="10" fill="#2f3b40" fill-opacity="${on ? ".55" : ".94"}" stroke="${TEAL}" stroke-width="2.4" stroke-dasharray="${on ? "6 4" : "0"}"/>`;
  s += fitText(x + 60, sc.bottom + 22, tubeName, 360, "b", "middle");
  y = sc.bottom + 52;
  s += text(24, y, mounted(ctx.branch), "m") + text(24, y + 18, `Ветвь: ${ctx.branch.name || connectorName(ctx.branch)}. Положение и длина трубки — по чертежу.`, "m");
  return figSvg(y + 40, s, "tube");
}
