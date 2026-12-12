// Рисунок 08 «Надеть рукав на жгут» по данным самой карты (`etkFigFacts.wrapFacts`): без строки генератора с ветвью и без снимка формы.
// Провода — ветви операции (цвета и имена из карты), рукав — название и длина из «принимает» / резки ПФ, вид — по строке генератора или словам
// названия («Трубка …», «Гофра …», «Оплётка …»). Карта не называет провода — нейтральный пучок «жгут»; не называет материал или длину — плашки.
import { FIG_W, chip, chipWidth, dimLine, f, figSvg, fitText, gapText, text, wireLine } from "./etkFigKit";
import type { FigContext } from "./etkFigSplice";

type Row = Record<string, unknown>;
const str = (value: unknown) => (value == null ? "" : String(value));
const comma = (value: string) => value.replace(/(\d)\.(?=\d)/g, "$1,");
const TEAL = "#0e6f68";
const MAX_STRANDS = 6;
const WORD = { braid: "оплётку", tube: "трубку", corrugated: "гофру", "": "рукав" } as const;
const PART = { braid: "braid", tube: "pvc-tube", corrugated: "corrugated", "": "sleeve-new" } as const;

export function etkFigWrapDoc(operation: Row, ctx: FigContext = {}): string {
  const wrap = ctx.facts?.wrap;
  if (!wrap || str(operation.type) !== "insWrap" || (!wrap.material && !wrap.wires.length)) return "";
  const wires = wrap.wires.slice(0, MAX_STRANDS), n = Math.max(wires.length, 1), rowH = n <= 4 ? 22 : 18, top = 92, h = n * rowH + 14;
  const x0 = 24, endW = 72, xw0 = wrap.connector ? x0 + endW : x0, xw1 = 770;
  const named = /^(?:трубк|гофр|опл[её]тк)/i.test(wrap.material);
  const what = wrap.material ? (named ? `Надеть: ${wrap.material}` : `Надеть ${WORD[wrap.kind]}: ${wrap.material}`) : `Надеть ${WORD[wrap.kind]}`;
  let s = fitText(FIG_W / 2, 28, `${what}${wrap.kind === "tube" ? ", со свободного конца" : ""}`, 900, "b", "middle");
  if (!wrap.material) s += chip(24, 52, gapText("материал"));
  if (wires.length) wires.forEach((wire, i) => {
    const y = top + 7 + i * rowH;
    s += wireLine(xw0, y, xw1, y, wire.color, rowH - 5) + fitText(xw1 + 14, y + 5, wire.count > 1 ? `${wire.name} ×${wire.count}` : wire.name, FIG_W - xw1 - 24, "l");
  });
  else s += `<g data-part="bundle-stub">${wireLine(xw0, top + h / 2, xw1, top + h / 2, "#9aa3aa", 18)}</g>` + text(xw1 + 14, top + h / 2 + 5, "жгут", "l");
  if (wrap.connector) s += `<rect data-part="connector" x="${x0}" y="${top - 7}" width="${endW}" height="${h}" rx="8" fill="#eceff1" stroke="#333" stroke-width="2"/>` + fitText(x0 + endW / 2, top + h / 2 - 2, wrap.connector, endW - 10, "b", "middle");
  const x = xw0 + 60, w = Math.max(160, 750 - x), mid = x + w / 2, ph = h - 10;
  const fill = wrap.kind === "tube" ? "rgba(29,79,145,.14)" : wrap.kind === "corrugated" ? "url(#figRib)" : wrap.kind === "braid" ? "url(#figBraid)" : "#e3e6e8";
  const length = wrap.length ? `${comma(wrap.length)} мм` : "";
  s += `<rect data-part="${PART[wrap.kind]}" x="${f(x)}" y="${top - 6}" width="${f(w)}" height="${ph}" rx="12" fill="${fill}"${wrap.kind === "tube" || !wrap.kind ? "" : ' fill-opacity=".82"'} stroke="${TEAL}" stroke-width="2.4"${length ? "" : ' stroke-dasharray="6 4"'}/>`;
  if (length) s += dimLine(x, x + w, 66, { e1: 12, e2: 12 }) + text(mid, 56, length, "dim", "middle", `data-wrap-length="1"`);
  else s += chip(mid - chipWidth(gapText("длина")) / 2, 56, gapText("длина"));
  const y = top + h + 30;
  s += text(24, y, "Положение на жгуте — по чертежу; длина участка на рисунке не в масштабе.", "m");
  return figSvg(y + 22, s, "wrap");
}
