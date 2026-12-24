// Набор для рисунков операций листа «У станка» (docs/design/TC-MOCK-FIG): провода настоящими цветами с тёмным контуром,
// размерные линии, плашки «нет в карте» / «⚠ нет нормы» / «расч.». Чистые функции без разметки приложения: один и тот же
// SVG идёт на экран, в окно увеличения и в обе печати (там нет таблицы стилей — оформление только атрибутами).
import { wireColor } from "./connectorArt";

export const FIG_W = 966;
export const FIG_GAP = "нет в карте";
export const FIG_WARN = "⚠ нет нормы";
export const INK = "#001a18";
export const MUTED = "#5f6b85";
export const COPPER = "#d9a46a";
export const METAL = "#c9a640";
export const STEEL = "#b0b7bb";
export const HOUSING = "#eceff1";

export function esc(value: unknown): string {
  return String(value == null ? "" : value)
    .replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;").replaceAll("'", "&#39;");
}

export type TextKind = "l" | "b" | "m" | "xl" | "dim";
const TEXT: Record<TextKind, { size: number; weight: number; fill: string }> = {
  l: { size: 15, weight: 400, fill: INK }, b: { size: 15, weight: 700, fill: INK }, m: { size: 12, weight: 400, fill: MUTED },
  xl: { size: 17, weight: 600, fill: INK }, dim: { size: 15, weight: 700, fill: INK },
};

/** Текст рисунка: `l` обычный 15, `b` жирный, `m` серая сноска 12, `xl` число 17 жирным, `dim` размер 15 жирным. */
export function text(x: number, y: number, value: string, kind: TextKind = "l", anchor: "start" | "middle" | "end" = "start", extra = ""): string {
  const t = TEXT[kind];
  return `<text x="${f(x)}" y="${f(y)}" font-size="${t.size}" font-weight="${t.weight}" fill="${t.fill}" text-anchor="${anchor}"${extra ? ` ${extra}` : ""}>${esc(value)}</text>`;
}

export function textSize(x: number, y: number, value: string, size: number, anchor: "start" | "middle" | "end" = "middle", weight = 700): string {
  return `<text x="${f(x)}" y="${f(y)}" font-size="${size}" font-weight="${weight}" fill="${INK}" text-anchor="${anchor}">${esc(value)}</text>`;
}

export function f(n: number): string {
  return String(Math.round(n * 10) / 10);
}

/** Ширина текста по классам знаков (как в etkDraw `labelWidth`, в единицах 15 px): для подгонки плашек и колонок. */
export function textWidth(value: string, size = 15): number {
  const unit = size / 15;
  return [...value].reduce((sum, ch) => sum + (/[\s,.;:()\-–—]/.test(ch) ? 4.2 : /[A-ZА-ЯЁ]/.test(ch) ? 10.6 : /[0-9×±]/.test(ch) ? 8.6 : /[ilIl|1]/.test(ch) ? 5.2 : 8.8), 0) * unit * 1.1;
}

export type ChipKind = "gap" | "warn" | "calc" | "ok";
const CHIP: Record<ChipKind, { fill: string; stroke: string; ink: string; dash: string }> = {
  gap: { fill: "#fdecea", stroke: "#b91c1c", ink: "#a8231a", dash: ' stroke-dasharray="4 3"' },
  warn: { fill: "#fff7e6", stroke: "#f0b44c", ink: "#7f5300", dash: "" },
  calc: { fill: "#eef1f2", stroke: "#8a94a0", ink: "#4b5563", dash: "" },
  ok: { fill: "#e6f4ea", stroke: "#6fae85", ink: "#1e6b3c", dash: "" },
};

/** Плашка: (x, y) — левый край и середина по высоте; ширина по тексту. `data-chip` — вид пробела для тестов. */
export function chip(x: number, y: number, label: string, kind: ChipKind = "gap"): string {
  const c = CHIP[kind], w = textWidth(label, 12) * 1.04 + 18;
  return `<g data-chip="${kind}"><rect x="${f(x)}" y="${f(y - 11)}" width="${f(w)}" height="22" rx="11" fill="${c.fill}" stroke="${c.stroke}" stroke-width="1.2"${c.dash}/>` +
    `<text x="${f(x + 9)}" y="${f(y + 4.5)}" font-size="12" font-weight="700" fill="${c.ink}">${esc(label)}</text></g>`;
}

export const chipWidth = (label: string) => textWidth(label, 12) * 1.04 + 18;
/** «<что> — нет в карте». */
export const gapText = (what: string) => `${what} — ${FIG_GAP}`;

/** Длина зачистки для рисунков сростка — из общей разделки сборки (`build_config.strip`). «⚠ НЕТ ДАННЫХ» генератора (в базе несколько строк терминала, и ни одна не взята) — та
 *  же пустая длина: рисунок ставит плашку пробела. */
export function commonStripLen(config: unknown): string {
  const strip = (config as { strip?: Record<string, unknown> | null } | null | undefined)?.strip ?? {};
  const len = strip.a || strip.b ? String(strip.lenA || strip.lenB || "").trim() : "";
  return /^⚠\s*нет данных$/i.test(len) ? "" : len;
}

/** Цвет жилы по названию провода (слово цвета в имени), без слова — серо-синий. */
export function wireFill(name: string): string {
  return wireColor(name);
}

function lum(hex: string): number {
  const h = hex.replace("#", ""), full = h.length === 3 ? [...h].map((c) => c + c).join("") : h.padEnd(6, "0");
  const [r, g, b] = [0, 2, 4].map((i) => parseInt(full.slice(i, i + 2), 16) || 0);
  return 0.299 * r + 0.587 * g + 0.114 * b;
}

/** Провод отрезком или кривой: тёмный контур, настоящий цвет изоляции, блик (чёрный — светло-серый блик). */
export function wirePath(d: string, color: string, w = 12, cap: "round" | "butt" = "butt"): string {
  const hi = lum(color) < 60 ? "#7a7a7a" : "rgba(255,255,255,.38)";
  return `<path d="${d}" fill="none" stroke="#333" stroke-width="${w + 2}" stroke-linecap="${cap}" stroke-linejoin="round"/>` +
    `<path d="${d}" fill="none" stroke="${color}" stroke-width="${w}" stroke-linecap="${cap}" stroke-linejoin="round"/>` +
    `<path d="${d}" fill="none" stroke="${hi}" stroke-width="${Math.max(2, w * 0.18)}" stroke-linecap="round" transform="translate(0,${f(-w * 0.24)})"/>`;
}

export const wireLine = (x1: number, y1: number, x2: number, y2: number, color: string, w = 12, cap: "round" | "butt" = "butt") =>
  wirePath(`M${f(x1)},${f(y1)} L${f(x2)},${f(y2)}`, color, w, cap);

/** Размерная линия со стрелками на концах и выносными линиями; подпись — отдельно (число или плашка). */
export function dimLine(x1: number, x2: number, y: number, o: { e1?: number; e2?: number; label?: string; up?: boolean; kind?: TextKind } = {}): string {
  const { e1 = 0, e2 = 0, label = "", up = false, kind = "dim" } = o;
  const ext = (x: number, e: number) => `<line x1="${f(x)}" y1="${f(y - e)}" x2="${f(x)}" y2="${f(y + 6)}" stroke="${MUTED}"${e ? ' stroke-dasharray="3 3"' : ""}/>`;
  return `<g data-role="dimension">${ext(x1, e1)}${ext(x2, e2)}` +
    `<line x1="${f(x1)}" y1="${f(y)}" x2="${f(x2)}" y2="${f(y)}" stroke="${MUTED}" marker-start="url(#figA)" marker-end="url(#figA)"/>` +
    (label ? text((x1 + x2) / 2, up ? y - 8 : y + 20, label, kind, "middle") : "") + "</g>";
}

export function vdimLine(x: number, y1: number, y2: number, e = 12): string {
  return `<g data-role="dimension"><line x1="${f(x - e)}" y1="${f(y1)}" x2="${f(x + 6)}" y2="${f(y1)}" stroke="${MUTED}"/>` +
    `<line x1="${f(x - e)}" y1="${f(y2)}" x2="${f(x + 6)}" y2="${f(y2)}" stroke="${MUTED}"/>` +
    `<line x1="${f(x)}" y1="${f(y1)}" x2="${f(x)}" y2="${f(y2)}" stroke="${MUTED}" marker-start="url(#figA)" marker-end="url(#figA)"/></g>`;
}

const DEFS = `<defs><marker id="figA" viewBox="0 0 10 10" refX="5" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,1 L9,5 L0,9 z" fill="${MUTED}"/></marker>` +
  `<pattern id="figBraid" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="8" height="8" fill="#e3e6e8"/>` +
  `<line x1="0" y1="0" x2="0" y2="8" stroke="#6b747c" stroke-width="2"/><line x1="0" y1="4" x2="8" y2="4" stroke="#9aa3aa" stroke-width="1.5"/></pattern>` +
  `<pattern id="figRib" width="12" height="12" patternUnits="userSpaceOnUse"><rect width="12" height="12" fill="#e3e6e8"/><rect width="5" height="12" fill="#9aa3aa"/></pattern></defs>`;

/** Рисунок «У станка»: viewBox 966 единиц — ширина блока рисунка в окне 1366; масштабируется на ширину области. */
export function figSvg(height: number, body: string, kind: string): string {
  return `<svg class="etk-svg etk-fig" data-fig="${kind}" viewBox="0 0 ${FIG_W} ${Math.ceil(height)}" width="100%" preserveAspectRatio="xMinYMin meet" xmlns="http://www.w3.org/2000/svg">${DEFS}${body}</svg>`;
}

/** Подпись провода: имя как в карте (в нём цвет и сечение), жирным — первое слово-обозначение, если это короткий код. */
export function wireLabel(x: number, y: number, name: string, anchor: "start" | "end" = "start", extra = ""): string {
  return text(x, y, name, "l", anchor, extra);
}

/** Название провода, не шире `room` единиц: длинное сжимается по глифам (как в etkDraw), чтобы не залезть на соседний столбец. */
export function fitText(x: number, y: number, value: string, room: number, kind: TextKind = "l", anchor: "start" | "middle" | "end" = "start"): string {
  const size = TEXT[kind].size;
  return text(x, y, value, kind, anchor, textWidth(value, size) > room ? `textLength="${f(room)}" lengthAdjust="spacingAndGlyphs"` : "");
}

/** Подпись жилы «<название провода>, <цвет> · <цепь>»: цепь жирная, в одну строку. Не влезает — сокращается НАЗВАНИЕ многоточием
 *  (полное — в таблице ниже), шрифт не сжимается, цвет и цепь не режутся. Цепи нет — как `fitText`. */
export function netLabel(x: number, y: number, name: string, tail: string, net: string, room: number, kind: TextKind = "l"): string {
  if (!net) return fitText(x, y, `${name}${tail}`, room, kind);
  const size = TEXT[kind].size, rest = `${tail} · `, wide = (value: string) => textWidth(value, size) + textWidth(net, size) * 0.06;
  let head = name;
  while (head.length > 4 && wide(`${head}${rest}${net}`) > room) head = `${head.slice(0, head.length - 2).trimEnd()}…`;
  const t = TEXT[kind], squeeze = wide(`${head}${rest}${net}`) > room ? ` textLength="${f(room)}" lengthAdjust="spacingAndGlyphs"` : "";
  return `<text x="${f(x)}" y="${f(y)}" font-size="${t.size}" font-weight="${t.weight}" fill="${t.fill}"${squeeze}>${esc(`${head}${rest}`)}<tspan font-weight="700" fill="#00554f">${esc(net)}</tspan></text>`;
}
