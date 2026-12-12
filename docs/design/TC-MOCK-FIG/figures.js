// Рисунки операций листа ТК «У станка» — макеты. Изделие выдуманное: 999К.1 · КБ1 «Жгут датчиков ЖД-1 (демо)».
// Адрес: figures.html?fig=1..9&v=normal|gap|calc|large|large-gap|braid[&full=1]; без параметров — галерея.
const W = 966; // ширина viewBox = ширина блока рисунка в листе при окне 1366
const C = { gray: "#9aa3aa", red: "#d32f2f", black: "#222", yellow: "#f2c200", green: "#2e9d48", blue: "#1e6fd0", white: "#f4f4f4" };
const N = { red: "красный", black: "чёрный", yellow: "жёлтый", green: "зелёный", blue: "синий", white: "белый" };
const CU = "#d9a46a"; // медная жила
const DEFS = `<defs><marker id="ar" viewBox="0 0 10 10" refX="5" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,1 L9,5 L0,9 z" fill="#5f6b85"/></marker>
<pattern id="braid" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="8" height="8" fill="#e3e6e8"/><line x1="0" y1="0" x2="0" y2="8" stroke="#6b747c" stroke-width="2"/><line x1="0" y1="4" x2="8" y2="4" stroke="#9aa3aa" stroke-width="1.5"/></pattern></defs>`;

// ---------- примитивы ----------
function wp(d, c, w = 12, cap = "round", extra = "") {
  const hi = c === "black" ? "#7a7a7a" : "rgba(255,255,255,.38)";
  return `<path d="${d}" fill="none" stroke="#333" stroke-width="${w + 2}" stroke-linecap="${cap}" stroke-linejoin="round" ${extra}/>` +
    `<path d="${d}" fill="none" stroke="${C[c]}" stroke-width="${w}" stroke-linecap="${cap}" stroke-linejoin="round" ${extra}/>` +
    `<path d="${d}" fill="none" stroke="${hi}" stroke-width="${Math.max(2, w * 0.18)}" stroke-linecap="round" transform="translate(0,${-w * 0.24})" ${extra}/>`;
}
const wl = (x1, y1, x2, y2, c, w, cap) => wp(`M${x1},${y1} L${x2},${y2}`, c, w, cap);
const t = (x, y, s, cls = "", anchor = "start") => `<text x="${x}" y="${y}" class="${cls}" text-anchor="${anchor}">${s}</text>`;
const tb = (x, y, s, size) => `<text x="${x}" y="${y}" class="b" style="font-size:${size}px" text-anchor="middle">${s}</text>`;
const wname = (n, c, sec) => `<tspan class="b">${n}</tspan> ${N[c]}${sec ? " " + sec : ""}`;
// плашка: (x, y) — левый край и середина по высоте; ширину по тексту подгоняет fit()
const chip = (x, y, txt, kind = "gap") => `<g class="chip ${kind}" data-x="${x}" data-y="${y}"><rect/><text>${txt}</text></g>`;
const GAP = "нет в карте";
const WARN = "⚠ нет нормы";
function dim(x1, x2, y, label, o = {}) {
  const { up = false, e1 = 0, e2 = 0, cls = "dimt", skipText = false } = o;
  const ty = up ? y - 8 : y + 20;
  return `<g><line x1="${x1}" y1="${y - e1}" x2="${x1}" y2="${y + 6}" stroke="#5f6b85" stroke-dasharray="${e1 ? "3 3" : ""}"/><line x1="${x2}" y1="${y - e2}" x2="${x2}" y2="${y + 6}" stroke="#5f6b85" stroke-dasharray="${e2 ? "3 3" : ""}"/>` +
    `<line x1="${x1}" y1="${y}" x2="${x2}" y2="${y}" stroke="#5f6b85" marker-start="url(#ar)" marker-end="url(#ar)"/>` +
    (skipText ? "" : t((x1 + x2) / 2, ty, label, cls, "middle")) + `</g>`;
}
function vdim(x, y1, y2, e = 12) {
  return `<g><line x1="${x - e}" y1="${y1}" x2="${x + 6}" y2="${y1}" stroke="#5f6b85"/><line x1="${x - e}" y1="${y2}" x2="${x + 6}" y2="${y2}" stroke="#5f6b85"/>` +
    `<line x1="${x}" y1="${y1}" x2="${x}" y2="${y2}" stroke="#5f6b85" marker-start="url(#ar)" marker-end="url(#ar)"/></g>`;
}
const svg = (h, body) => `<svg viewBox="0 0 ${W} ${h}" xmlns="http://www.w3.org/2000/svg">${DEFS}${body}</svg>`;
const metal = "#c9a640", steel = "#b0b7bb", housing = "#eceff1";

// ---------- 1. Резка и зачистка ----------
function fig1(v) {
  const gap = v === "gap";
  const rows = [["W1", "red", "0,5", 420, "3,2", "5,0", 3], ["W2", "black", "0,5", 380, "3,2", "5,0", 3], ["W4", "yellow", "0,2", 260, "2,5", "2,5", 3], ["W5", "green", "0,2", 140, "2,5", "2,5", 2]];
  const x0 = 290, k = 1.4;
  let s = t(16, 24, "Длины — в масштабе, зачищенные концы увеличены. Числа над концами — длина зачистки, мм.", "m");
  rows.forEach((r, i) => {
    const [n, c, sec, len, sa, sb, tol] = r, y = 86 + i * 76, xe = x0 + len * k;
    const noLen = gap && n === "W4", noB = gap && n === "W5";
    s += t(16, y - 2, wname(n, c, sec), "l") + t(16, y + 16, "40 шт на партию", "m");
    s += t(x0 - 20, y + 5, "А", "l b", "middle") + t(xe + 22, y + 5, "Б", "l b", "middle");
    s += wl(x0 + 26, y, xe - 26, y, c, 12, "butt");
    s += `<rect x="${x0}" y="${y - 3}" width="26" height="6" fill="${CU}" stroke="#333"/><rect x="${xe - 26}" y="${y - 3}" width="26" height="6" fill="${CU}" stroke="#333"/>`;
    s += t(x0 + 13, y - 14, sa, "dimt", "middle");
    if (noB) s += chip(xe + 40, y - 11, "зачистка Б — " + GAP); else s += t(xe - 13, y - 14, sb, "dimt", "middle");
    s += dim(x0, xe, y + 22, "", { skipText: true });
    if (noLen) s += chip((x0 + xe) / 2 - 62, y + 40, "длина — " + GAP);
    else s += t((x0 + xe) / 2, y + 42, `${len} ±${tol} мм`, "dimt", "middle");
  });
  return svg(378, s);
}

// ---------- 2. Обжим открытого контакта ----------
function fig2(v) {
  const gap = v === "gap", calc = v === "calc";
  let s = t(30, 96, wname("W1", "red", "0,5"), "l");
  s += wl(40, 170, 302, 170, "red", 22, "butt");
  s += `<rect x="298" y="163" width="56" height="14" fill="${CU}" stroke="#333"/>` + [166, 170, 174].map((y) => `<line x1="300" y1="${y}" x2="352" y2="${y}" stroke="#a9763f" stroke-width="1"/>`).join("");
  // контакт: обжим по изоляции, по жиле, шейка, гнездо
  s += `<rect x="266" y="146" width="40" height="48" rx="4" fill="${metal}" stroke="#333" stroke-width="1.5"/><rect x="312" y="150" width="34" height="40" rx="4" fill="${metal}" stroke="#333" stroke-width="1.5"/>`;
  s += `<rect x="346" y="158" width="28" height="24" fill="#d8b84e" stroke="#333"/><rect x="374" y="144" width="100" height="52" rx="6" fill="#d8b84e" stroke="#333" stroke-width="1.5"/><ellipse cx="452" cy="170" rx="14" ry="10" fill="#fff" stroke="#333"/>`;
  s += `<line x1="286" y1="144" x2="250" y2="118" stroke="#5f6b85"/>` + t(250, 110, "обжим по изоляции", "m", "end");
  s += `<line x1="329" y1="148" x2="360" y2="112" stroke="#5f6b85"/>` + t(366, 108, "обжим по жиле", "m");
  s += dim(298, 354, 262, "", { e1: 92, e2: 92, skipText: true });
  if (gap) s += chip(312 - 62, 292, "зачистка — " + GAP); else s += t(326, 286, "зачистка 3,2 мм", "dimt", "middle");
  s += t(424, 228, "T-DS1071-SC600", "l b", "middle") + t(424, 246, "гнездо · аппликатор A14", "m", "middle");
  // разделитель и сечение обжима
  s += `<line x1="560" y1="40" x2="560" y2="320" stroke="#e2e4ea"/>`;
  s += t(700, 66, "Сечение обжима по жиле", "m", "middle");
  s += `<rect x="658" y="94" width="84" height="56" rx="12" fill="${metal}" stroke="#333" stroke-width="1.5"/>` +
    [[680, 114], [700, 114], [720, 114], [690, 130], [710, 130], [680, 140], [720, 140]].map(([x, y]) => `<circle cx="${x}" cy="${y}" r="7" fill="${CU}" stroke="#7a5420"/>`).join("");
  s += vdim(776, 94, 150);
  if (gap) { s += chip(792, 112, WARN, "warn"); s += t(792, 140, "замер без допуска", "m"); }
  else {
    s += t(792, 118, "0,68–0,73", "xl") + t(792, 138, "мм", "l");
    if (calc) { s += chip(792, 160, "расч.", "calc"); s += t(792, 190, "норма рассчитана по", "m") + t(792, 206, "ближайшему сечению", "m"); }
  }
  // отрыв
  s += t(600, 232, "Отрыв", "l b");
  s += `<rect x="600" y="248" width="26" height="22" rx="3" fill="#d8b84e" stroke="#333"/>` + wl(626, 259, 760, 259, "red", 14, "butt") + `<line x1="772" y1="259" x2="840" y2="259" stroke="#001a18" stroke-width="3" marker-end="url(#ar)"/>`;
  if (gap) s += chip(600, 296, "не менее — " + GAP); else s += t(600, 302, "не менее 29,4 Н", "xl");
  return svg(332, s);
}

// ---------- 3. Изолированный наконечник ----------
function fig3(v) {
  const gap = v === "gap";
  const cuffC = gap ? "#e4e7e9" : "#d94b4b";
  let s = t(30, 96, gap ? '<tspan class="b">W3</tspan> жёлтый' : wname("W3", "yellow", "1,0"), "l");
  if (gap) s += chip(150, 90, "сечение — " + GAP);
  s += wl(40, 170, 334, 170, "yellow", 20, "butt");
  s += `<rect x="410" y="158" width="44" height="24" rx="3" fill="${steel}" stroke="#333" stroke-width="1.5"/><rect x="454" y="164" width="22" height="12" fill="${steel}" stroke="#333"/><circle cx="512" cy="170" r="36" fill="${steel}" stroke="#333" stroke-width="1.5"/><circle cx="512" cy="170" r="12" fill="#fff" stroke="#333"/>`;
  s += `<rect x="290" y="140" width="130" height="60" rx="8" fill="${cuffC}" stroke="#333" stroke-width="1.8" ${gap ? 'stroke-dasharray="5 4"' : ""}/>`;
  s += `<line x1="334" y1="160" x2="334" y2="180" stroke="#333" stroke-dasharray="3 3"/><line x1="334" y1="170" x2="404" y2="170" stroke="#a9763f" stroke-width="5" stroke-dasharray="6 3"/>`;
  s += t(355, 176, gap ? "?" : "", "xl");
  s += `<line x1="372" y1="104" x2="372" y2="134" stroke="#001a18" stroke-width="2.5" marker-end="url(#ar)"/><line x1="372" y1="236" x2="372" y2="206" stroke="#001a18" stroke-width="2.5" marker-end="url(#ar)"/>` + t(372, 92, "обжим", "m", "middle");
  s += dim(334, 404, 262, "", { e1: 62, e2: 62, skipText: true });
  if (gap) s += chip(369 - 62, 292, "зачистка — " + GAP); else s += t(369, 286, "зачистка 6,0 мм", "dimt", "middle");
  s += t(512, 232, "НКИ 1,0-5", "l b", "middle") + t(512, 250, gap ? "цвет манжеты не определён" : "кольцевой · манжета красная", "m", "middle");
  // справа: цвет манжеты по сечению
  s += `<line x1="640" y1="40" x2="640" y2="320" stroke="#e2e4ea"/>`;
  s += t(660, 66, "Цвет манжеты по сечению", "m");
  [["0,5–1,5", "красная", "#d94b4b"], ["1,5–2,5", "синяя", "#2d6fd0"], ["4–6", "жёлтая", "#f2c200"]].forEach(([r, n, col], i) => {
    const y = 90 + i * 34, mine = !gap && i === 0;
    s += `<rect x="660" y="${y - 12}" width="30" height="22" rx="5" fill="${col}" stroke="#333" ${mine ? 'stroke-width="2.5"' : ""}/>`;
    s += t(702, y + 4, `${r} мм² — ${n}`, mine ? "l b" : "l");
    if (mine) s += t(900, y + 4, "← у вас", "l b");
  });
  s += t(660, 218, "Отрыв", "l b");
  s += `<rect x="660" y="232" width="20" height="18" rx="9" fill="${steel}" stroke="#333"/>` + wl(680, 241, 790, 241, "yellow", 12, "butt") + `<line x1="800" y1="241" x2="866" y2="241" stroke="#001a18" stroke-width="3" marker-end="url(#ar)"/>`;
  if (gap) s += chip(660, 278, "не менее — " + GAP); else s += t(660, 284, "не менее 49 Н", "xl");
  s += t(660, 312, "высота обжима для наконечника не задаётся", "m");
  return svg(332, s);
}

// ---------- 4. Монтаж контактов в колодку ----------
const PINS4 = [["1", "W1", "red", "0,5"], ["2", "W2", "black", "0,5"], ["3", "W4", "yellow", "0,2"], ["4", "W5", "green", "0,2"]];
function fig4(v) {
  const gap = v === "gap", top = 84, pitch = 50, hx = 60;
  let s = `<rect x="${hx}" y="${top - 30}" width="110" height="${pitch * 3 + 60}" rx="6" fill="${housing}" stroke="#333" stroke-width="2"/>` +
    `<rect x="${hx + 18}" y="${top - 50}" width="74" height="20" rx="3" fill="#cfd8dc" stroke="#333" stroke-width="1.5"/>` + t(hx + 55, top - 56, "замок", "m", "middle") +
    t(hx + 55, top + pitch * 3 + 54, "X1", "l b", "middle") + t(hx + 55, top + pitch * 3 + 72, "вид сверху", "m", "middle");
  PINS4.forEach((p, i) => {
    const y = top + i * pitch, w = p[3] === "0,5" ? 13 : 10, yb = 150 + (i - 1.5) * 12, unk = gap && i === 2;
    s += `<circle cx="${hx + 32}" cy="${y}" r="13" fill="#fff" stroke="${unk ? "#b91c1c" : "#333"}" ${unk ? 'stroke-dasharray="3 2"' : ""}/>` + t(hx + 32, y + 5, unk ? "?" : p[0], "l b", "middle");
    s += `<rect x="${hx + 110}" y="${y - 7}" width="26" height="14" fill="${steel}" stroke="#333"/>`;
    s += wp(`M${hx + 136},${y} L 390,${y} C 450,${y} 450,${yb} 510,${yb} L 880,${yb}`, p[2], w, "butt");
    s += t(hx + 148, y - 12, wname(p[1], p[2], p[3]), "l");
  });
  s += `<rect x="580" y="118" width="74" height="64" rx="6" fill="#fff" stroke="#333" stroke-width="2"/>` + tb(617, 158, "А6", 22);
  if (gap) { s += dim(hx + 110, 580, 300, "", { e1: 40, e2: 118, skipText: true }); s += chip(250, 318, "расстояние до метки — " + GAP); }
  else s += dim(hx + 110, 580, 300, "30 ±5 мм — от колодки до метки", { e1: 40, e2: 118, cls: "xl" });
  s += t(890, 154, "ПФ 6", "m");
  if (gap) s += chip(690, 318, "гнездо провода W4 — " + GAP);
  const fx = 690, fy = 214;
  s += t(fx, fy - 10, "X1 со стороны монтажа (провода к вам)", "m");
  s += `<rect x="${fx}" y="${fy}" width="230" height="64" rx="6" fill="${housing}" stroke="#333" stroke-width="2"/><rect x="${fx + 78}" y="${fy - 1}" width="74" height="9" fill="#cfd8dc" stroke="#333"/>`;
  PINS4.forEach((p, i) => {
    const cx = fx + 32 + i * 55, unk = gap && i === 2;
    s += `<rect x="${cx - 17}" y="${fy + 15}" width="34" height="34" rx="3" fill="#fff" stroke="${unk ? "#b91c1c" : "#333"}" ${unk ? 'stroke-dasharray="3 2"' : ""}/>`;
    s += unk ? t(cx, fy + 38, "?", "l b", "middle") : `<circle cx="${cx}" cy="${fy + 32}" r="11" fill="${C[p[2]]}" stroke="#333"/>`;
    s += t(cx, fy + 84, p[0], "l b", "middle");
  });
  return svg(338, s);
}

// ---------- 4б. Колодка с одноцветными жилами: цепь рядом с гнездом ----------
// Готовый шнур с четырьмя белыми жилами: цвет и имя провода у всех одинаковые, различает только цепь с чертежа заказчика.
// v: nets — цепи у трёх гнёзд из четырёх (1 пусто); part — цепь только у части; same — белые жилы без цепей (заметка); none — как сегодня, разные цвета.
const NETS4 = { nets: [["1", ""], ["2", "MCU.0V"], ["3", "MCU.RX"], ["4", "MCU.TX"]], part: [["1", ""], ["2", "MCU.0V"], ["3", ""], ["4", "MCU.TX"]] };
function fig4nets(v) {
  const same = v !== "none", nets = NETS4[v] || [["1", ""], ["2", ""], ["3", ""], ["4", ""]];
  const colors = same ? ["white", "white", "white", "white"] : ["red", "black", "yellow", "green"];
  const rows = nets.map((n, i) => ({ pin: n[0], net: n[1], c: colors[i], empty: v === "nets" && i === 0 }));
  const top = 60, pitch = 46, hx = 60;
  let s = t(16, 24, "Шнур SRV-4 — X1 DS1071-04F, вид сверху: гнёзда по порядку, провода уходят вправо", "m");
  s += `<rect x="${hx}" y="${top - 24}" width="110" height="${pitch * 3 + 48}" rx="6" fill="${housing}" stroke="#333" stroke-width="2"/>`;
  rows.forEach((r, i) => {
    const y = top + i * pitch;
    s += `<circle cx="${hx + 32}" cy="${y}" r="13" fill="#fff" stroke="#333" ${r.empty ? 'stroke-dasharray="3 3"' : ""}/>` + t(hx + 32, y + 5, r.pin, "l b", "middle");
    if (r.empty) { s += t(hx + 148, y + 5, "пусто", "m"); return; }
    const yb = 130 + (i - 1.5) * 10;
    s += `<rect x="${hx + 110}" y="${y - 7}" width="26" height="14" fill="${steel}" stroke="#333"/>`;
    s += wp(`M${hx + 136},${y} L 330,${y} C 400,${y} 400,${yb} 470,${yb} L 700,${yb}`, r.c, 11, "butt");
    s += t(hx + 148, y - 12, `<tspan class="b">SRV-4</tspan> ${N[r.c]}` + (r.net ? ` · <tspan class="b net">${r.net}</tspan>` : ""), "l");
  });
  s += t(890, 134, "к плате", "m");
  if (v === "part") s += chip(520, 40, "цепь задана не у всех жил");
  return svg(top + pitch * 3 + 40, s);
}
function pinsTable(v) {
  const same = v !== "none", nets = NETS4[v], names = same ? ["белый", "белый", "белый", "белый"] : ["красный", "чёрный", "жёлтый", "зелёный"];
  const hex = same ? ["#f4f4f4", "#f4f4f4", "#f4f4f4", "#f4f4f4"] : [C.red, C.black, C.yellow, C.green];
  const anyNet = nets && nets.some((n) => n[1]);
  const body = [0, 1, 2, 3].map((i) => {
    if (v === "nets" && i === 0) return `<tr class="empty"><td class="n"><b>1</b></td><td colspan="${anyNet ? 4 : 3}">пусто</td></tr>`;
    return `<tr><td class="n"><b>${i + 1}</b></td><td><span class="sw" style="background:${hex[i]}"></span>${names[i]}</td>` +
      (anyNet ? `<td class="net">${nets[i][1]}</td>` : "") + `<td>${same ? "SRV-4" : ["W1", "W2", "W4", "W5"][i]}</td><td class="n">0,5</td></tr>`;
  }).join("");
  const note = same && !anyNet ? `<p class="note">жилы одного цвета — соответствие гнёздам по чертежу</p>` : "";
  return `<div class="pins"><h4>Присоединения X1</h4><table class="kv pt"><thead><tr><th class="n">Гнездо</th><th>Цвет</th>${anyNet ? "<th>Цепь</th>" : ""}<th>Провод</th><th class="n">Сеч., мм²</th></tr></thead><tbody>${body}</tbody></table>${note}</div>`;
}
const fig4netsFull = (v) => fig4nets(v) + pinsTable(v);

// 20-гнёздная колодка, 8 проводов, остальные гнёзда пустые
const PINS20 = [[1, "W1", "red", "0,5"], [2, "W2", "black", "0,5"], [6, "W3", "blue", "0,5"], [7, "W4", "yellow", "0,2"], [11, "W5", "green", "0,2"], [12, "W6", "white", "0,2"], [16, "W7", "blue", "0,2"], [17, "W8", "yellow", "0,5"]];
function fig4large(v) {
  const gap = v === "large-gap";
  const pins = PINS20.map((p) => ({ ...p, unk: gap && p[1] === "W7" }));
  let s = t(16, 26, "X5 DS1071-20F, 20 гнёзд (2 × 10) — со стороны монтажа, провода к вам", "m");
  const bx = 24, by = 40, step = 46;
  s += `<rect x="${bx}" y="${by}" width="${step * 10 + 20}" height="240" rx="8" fill="${housing}" stroke="#333" stroke-width="2"/><rect x="${bx + 190}" y="${by - 1}" width="90" height="9" fill="#cfd8dc" stroke="#333"/>`;
  const cav = (n) => { const r = n > 10 ? 1 : 0, c = (n - 1) % 10; return [bx + 28 + c * step, by + 44 + r * 106]; };
  for (let n = 1; n <= 20; n++) {
    const [cx, cy] = cav(n), p = pins.find((q) => q[0] === n && !q.unk), unkSlot = false;
    s += `<rect x="${cx - 18}" y="${cy - 18}" width="36" height="36" rx="3" fill="${p ? "#fff" : "#f6f8f9"}" stroke="${p && !unkSlot ? "#333" : p ? "#b91c1c" : "#c3cbd0"}" ${unkSlot ? 'stroke-dasharray="3 2"' : ""}/>`;
    if (p && !unkSlot) s += `<circle cx="${cx}" cy="${cy}" r="12" fill="${C[p[2]]}" stroke="#333"/>` + t(cx, cy + 36, p[1], "b", "middle");
    s += t(cx, cy - 23, n, p ? "m b" : "m", "middle");
  }
  // подпись номеров: ниже пустых гнёзд не рисуем текст, номер — в углу гнезда
  s += chip(bx, by + 262, gap ? "12 гнёзд пусты, одно занято W7" : "остальные 12 гнёзд пусты", "calc");
  if (gap) s += chip(bx + 250, by + 262, "W7 — какое гнездо: " + GAP);
  // справа: таблица присоединений
  const lx = 560;
  s += t(lx, 56, "Провод → гнездо", "m");
  pins.forEach((p, i) => {
    const y = 84 + i * 28;
    s += wl(lx, y - 4, lx + 40, y - 4, p[2], 10, "butt") + t(lx + 54, y, wname(p[1], p[2], p[3]), "l");
    if (p.unk) s += chip(lx + 270, y - 5, "гнездо — " + GAP); else s += t(lx + 270, y, "→  " + p[0], "l b");
  });
  // пучок до метки
  const by2 = 316;
  s += `<rect x="${lx}" y="${by2 - 22}" width="44" height="44" rx="5" fill="${housing}" stroke="#333" stroke-width="2"/>` + t(lx + 22, by2 + 5, "X5", "b", "middle");
  s += [0, 1, 2, 3, 4, 5, 6, 7].map((i) => wl(lx + 44, by2 - 17 + i * 4.8, lx + 250, by2 - 17 + i * 4.8, pins[i][2], 4.6, "butt")).join("");
  s += `<rect x="${lx + 250}" y="${by2 - 24}" width="54" height="48" rx="6" fill="#fff" stroke="#333" stroke-width="2"/>` + tb(lx + 277, by2 + 7, "Б3", 18);
  if (gap) { s += dim(lx + 44, lx + 250, by2 + 38, "", { skipText: true }); s += chip(lx + 20, by2 + 62, "расстояние до метки — " + GAP); }
  else s += dim(lx + 44, lx + 250, by2 + 38, "40 ±5 мм — от колодки до метки", { cls: "dimt" });
  return svg(404, s);
}

// ---------- 5. Пайка на разъём ----------
function fig5(v) {
  const gap = v === "gap";
  let s = t(30, 40, "X3 DS1070-02M, вилка · вид со стороны пайки", "m");
  s += `<rect x="40" y="70" width="130" height="170" rx="8" fill="${housing}" stroke="#333" stroke-width="2"/>`;
  [[120, "1", "+"], [190, "2", "−"]].forEach(([y, n, pol], i) => {
    s += `<path d="M170,${y - 18} h60 a18,18 0 0 1 0,36 h-60 z" fill="#d8b84e" stroke="#333" stroke-width="1.5"/><path d="M200,${y - 18} h30 v10 h-30 z" fill="#fff" fill-opacity=".6" stroke="#333" stroke-dasharray="3 2"/>`;
    s += `<circle cx="100" cy="${y}" r="18" fill="#fff" stroke="#333"/>` + tb(100, y + 8, gap ? "?" : pol, 22);
    s += t(54, y - 26, `контакт ${n}`, "m");
  });
  // провода к чашкам
  s += wl(560, 120, 244, 120, "red", 14, "butt") + wl(560, 190, 244, 190, "black", 14, "butt");
  s += `<rect x="226" y="115" width="40" height="10" fill="${CU}" stroke="#333"/><rect x="226" y="185" width="40" height="10" fill="${CU}" stroke="#333"/>`;
  s += dim(226, 266, 232, "", { e1: 36, e2: 36, skipText: true });
  if (gap) s += chip(110, 254, "лужение — " + GAP); else s += t(246, 258, "лужение 4,0", "dimt", "middle");
  // трубки ждут на проводах
  [[120, "red"], [190, "black"]].forEach(([y]) => {
    s += `<rect x="380" y="${y - 16}" width="64" height="32" rx="8" fill="rgba(0,0,0,.1)" stroke="#333" stroke-width="1.5" stroke-dasharray="5 3"/>`;
  });
  s += `<line x1="412" y1="208" x2="412" y2="224" stroke="#5f6b85"/>`;
  if (gap) s += chip(412 - 80, 236, "ТУТ — длина " + GAP); else s += t(412, 240, "ТУТ 3/1,5 · 12 мм × 2", "dimt", "middle");
  s += t(412, 264, "ждёт на проводе: надеть до пайки", "m", "middle");
  s += t(300, 96, wname("W1", "red", "0,5"), "l") + t(300, 166, wname("W2", "black", "0,5"), "l");
  // соответствие
  s += `<line x1="590" y1="40" x2="590" y2="300" stroke="#e2e4ea"/>`;
  s += t(612, 66, "Куда паять", "m");
  [["W1", "red", "1", "плюс (+)"], ["W2", "black", "2", "минус (−)"]].forEach(([n, c, pin, pol], i) => {
    const y = 110 + i * 78;
    s += wl(612, y - 5, 652, y - 5, c, 12, "butt") + t(664, y, wname(n, c, "0,5"), "l");
    s += t(664, y + 30, `→ X3:${pin}`, "l b");
    s += gap ? chip(748, y + 25, "полярность — " + GAP) : t(748, y + 30, pol, "l b");
  });
  return svg(320, s);
}

// ---------- 6. Сросток гильзой ----------
function fig6(v) {
  const gap = v === "gap";
  const L = [["W1", "red", "0,5"], ["W7", "red", "0,5"], ["W8", "red", "0,5"]];
  const R = [["W9", "red", "0,5"], ["W10", "red", "0,5"], ["W11", "red", "0,5"], ["W12", "white", "0,5"]];
  const sx1 = 392, sx2 = 574, sy = 190;
  let s = "";
  L.forEach(([n, c, sec], i) => {
    const y = 80 + i * 80, d = `M60,${y} L190,${y} C300,${y} 300,${sy + (i - 1) * 9} ${sx1},${sy + (i - 1) * 9}`;
    s += wp(d, c, 12, "butt") + t(60, y - 14, wname(n, c, sec), "l");
  });
  R.forEach(([n, c, sec], i) => {
    const y = 70 + i * 66, yy = sy + (i - 1.5) * 8, d = `M${sx2},${yy} C690,${yy} 690,${y} 790,${y} L906,${y}`, nm = gap && n === "W11";
    s += wp(d, c, 12, "butt") + t(906, y - 14, nm ? `<tspan class="b">${n}</tspan> красный` : wname(n, c, sec), "l", "end");
    if (nm) s += chip(660, y - 5, "сечение — " + GAP);
  });
  // гильза и трубка
  s += `<rect x="${sx1 - 18}" y="150" width="${sx2 - sx1 + 36}" height="80" rx="14" fill="rgba(0,176,155,.1)" stroke="#0e6f68" stroke-width="2" stroke-dasharray="6 4"/>`;
  s += `<rect x="${sx1}" y="168" width="${sx2 - sx1}" height="44" rx="10" fill="#d8dcdf" stroke="#333" stroke-width="2"/>` +
    [sx1 + 36, sx1 + 62, sx2 - 62, sx2 - 36].map((x) => `<line x1="${x}" y1="170" x2="${x}" y2="210" stroke="#555" stroke-width="3"/>`).join("");
  s += tb((sx1 + sx2) / 2, 196, "С1", 18);
  s += t(60, 300, "Сторона А · 3 провода: W1, W7, W8", "l b") + t(906, 300, "Сторона Б · 4 провода: W9, W10, W11, W12", "l b", "end");
  if (gap) { s += chip(60, 334, "гильза — артикул " + GAP); s += chip(60, 362, "ТУТ — длина " + GAP); s += chip(280, 334, "зачистка — " + GAP); }
  else {
    s += t(60, 338, "Гильза ГСИ 2,5–6 · зачистка 6,0 мм", "dimt");
    s += t(60, 364, "ТУТ 6/2 · 30 мм — надеть после опрессовки", "dimt");
  }
  s += t((sx1 + sx2) / 2, 142, "трубка ТУТ", "m", "middle");
  return svg(378, s);
}

// ---------- общий пучок для 7-8 ----------
const WIRES4 = [["W1", "red", "0,5"], ["W2", "black", "0,5"], ["W4", "yellow", "0,2"], ["W5", "green", "0,2"]];
function bundle(x1, x2, y, named = true) {
  return WIRES4.map(([n, c, sec], i) => wl(x1, y - 24 + i * 16, x2, y - 24 + i * 16, c, 12, "butt") + (named ? t(x2 + 14, y - 19 + i * 16, wname(n, c, sec), "") : "")).join("");
}
const houseX1 = (x, y) => `<rect x="${x}" y="${y - 40}" width="60" height="80" rx="6" fill="${housing}" stroke="#333" stroke-width="2"/>` + tb(x + 30, y + 5, "X1", 16);

// ---------- 7. Трубка ТУТ / метка ----------
function fig7(v) {
  const gap = v === "gap", k = 6, x1 = 140, y = 176;
  const tx = x1 + 30 * k, tl = 12 * k;
  let s = houseX1(80, y) + bundle(x1, 760, y);
  s += `<rect x="${tx}" y="${y - 38}" width="${tl}" height="76" rx="8" fill="#fff" stroke="#333" stroke-width="2"/>`;
  s += gap ? tb(tx + tl / 2, y + 8, "?", 22) : tb(tx + tl / 2, y + 8, "А6", 22);
  if (gap) { s += dim(x1, tx, y + 62, "", { e1: 62, e2: 32, skipText: true }); s += chip(x1 + 40, y + 88, "положение — " + GAP); }
  else s += dim(x1, tx, y + 62, "30 ±5 мм — от колодки", { e1: 62, e2: 32 });
  s += dim(tx, tx + tl, y - 58, "", { up: true, e1: -20, e2: -20, skipText: true });
  if (gap) s += chip(tx + tl / 2 - 40, y - 86, "длина — " + GAP); else s += t(tx + tl / 2, y - 68, "12 мм", "dimt", "middle");
  // увеличенная метка
  s += t(600, 34, "Надпись на трубке", "m");
  s += `<rect x="600" y="44" width="170" height="50" rx="10" fill="#fff" stroke="#333" stroke-width="2"/>`;
  s += gap ? chip(626, 69, "текст — " + GAP) : tb(685, 82, "А6", 30);
  s += t(600, 116, "ТУТ 4,8/2,4 · белая", "l b") + t(600, 136, "надпись чёрная", "m");
  s += t(80, 300, "Надеть на пучок и усадить в этом положении.", "m");
  return svg(316, s);
}

// ---------- 6б. Сросток по данным самой карты (без снимка генератора): число проводов — из метки операции, имена — из «принимает» ----------
function fig6doc(v) {
  const GRAY = "gray", sleeve = (top, h) => `<rect x="280" y="${top + h / 2 - 20}" width="130" height="40" rx="10" fill="#d8dcdf" stroke="#333" stroke-width="2"/>` + [310, 336, 354, 380].map((x) => `<line x1="${x}" y1="${top + h / 2 - 18}" x2="${x}" y2="${top + h / 2 + 18}" stroke="#555" stroke-width="3"/>`).join("");
  const row = (top, list, label, named) => { const n = list.length, rh = n <= 4 ? 22 : 18, h = n * rh + 14; let s = list.map(([nm, c], i) => wl(24, top + 7 + i * rh, 770, top + 7 + i * rh, c, rh - 5, "butt") + (named ? t(784, top + 12 + i * rh, nm) : "")).join(""); s += sleeve(top, h); if (label) s += t(784, top + h / 2 + 5, label, "l b"); return [s, top + h + 8]; };
  if (v === "doc-one") {
    const w = [["ПВС 0,5 красный", "red"], ["ПВС 0,5 чёрный", "black"], ["ПВС 0,35 жёлтый", "yellow"]];
    let [s, y] = row(72, w, "", true); s = t(W / 2, 28, "Сросток С1", "l b", "middle") + s; y += 14;
    s += t(24, y, "Гильза ГС-2.5 · зачистка 6 мм", "l b"); return svg(y + 20, s);
  }
  if (v === "doc-multi") {
    let s = t(W / 2, 28, "Сростки С1, С2 — 2 шт", "l b", "middle"), y = 52, r;
    [["С1", 3], ["С2", 4]].forEach(([nm, n]) => { [r, y] = row(y + 20, Array.from({ length: n }, () => ["", GRAY]), `${nm} · ${n} ${n < 5 ? "провода" : "проводов"}`, false); s += r; });
    y += 14;
    s += t(24, y, "Провода операции: ПВС 0,5 красный, ПВС 0,5 чёрный ×2, ПВС 0,35 жёлтый, ПВС 0,35 зелёный", "l b") + t(24, y + 24, "Какие провода в каком сростке — по чертежу: в карте записано только их число.", "m") + t(24, y + 48, "Гильза ГС-2.5 · зачистка 6 мм", "l b");
    return svg(y + 74, s);
  }
  // doc-gap: число проводов и гильза в карте не названы, зачистки нет
  let s = t(W / 2, 28, "Сростки С1, С2 — 2 шт", "l b", "middle"), y = 52, r;
  ["С1", "С2"].forEach((nm) => { [r, y] = row(y + 20, [["", GRAY]], nm, false); s += r + chip(784, y + 4, "проводов — " + GAP); });
  y += 14;
  s += t(24, y, "Провода операции: ПВС 0,5 красный, ПВС 0,5 чёрный", "l b") + t(24, y + 24, "Какие провода в каком сростке — по чертежу: в карте записано только их число.", "m");
  s += chip(24, y + 56, "гильза: артикул — " + GAP) + chip(250, y + 56, "зачистка — " + GAP);
  return svg(y + 80, s);
}

// ---------- 6в. Сросток с настоящим составом (`operation.fields.spliceSets`): каждая гильза со своими проводами по сторонам и «куда» ----------
const SETS = {
  X10: { A: [["ПВАМ 0,5 красный", "red", "X1:2"], ["ПВАМ 0,5 чёрный", "black", "X1:3"], ["ПВАМ 0,35 жёлтый", "yellow", "X2:1"]], B: [["ПВАМ 0,5 зелёный", "green", "С2"], ["ПВАМ 0,5 синий", "blue", "хвост"]] },
  X9: { A: [["ПВАМ 0,35 красный", "red", "X1:4"], ["ПВАМ 0,35 чёрный", "black", "X1:5"]], B: [["ПВАМ 0,35 жёлтый", "yellow", "X2:2"], ["ПВАМ 0,35 зелёный", "green", "X2:3"], ["ПВАМ 0,35 белый", "white", "X2:4"]] },
  X8: { A: [["ПВАМ 0,5 красный", "red", "X3:1"]], B: [["ПВАМ 0,5 чёрный", "black", "X3:2"], ["ПВАМ 0,5 синий", "blue", ""]] },
};
function fig6sets(v) {
  const multi = v === "sets-multi", names = multi ? ["X10", "X9", "X8"] : ["X10"], rowH = multi ? 32 : 40, sx1 = 400, sx2 = 566;
  let s = "", y = multi ? 22 : 30;
  if (!multi) { s += t(W / 2, y, "Сросток X10", "l b", "middle"); y += 14; }
  names.forEach((nm) => {
    const set = SETS[nm], n = Math.max(set.A.length, set.B.length), h = n * rowH + 24, top = y + (multi ? 34 : 14), cy = top + h / 2;
    if (multi) s += t(24, y + 16, `Сросток ${nm} · ${set.A.length} + ${set.B.length} провода`, "l b");
    set.A.forEach(([w, c, to], i) => {
      const yy = top + 18 + i * rowH, ty = cy + (i - (set.A.length - 1) / 2) * 8;
      s += wp(`M24,${yy} L170,${yy} C290,${yy} 290,${ty} ${sx1},${ty}`, c, multi ? 9 : 12, "butt") + t(24, yy - 9, `${w}${to ? `  <tspan class="b">→ ${to}</tspan>` : ""}`, "l");
    });
    set.B.forEach(([w, c, to], i) => {
      const yy = top + 18 + i * rowH, ty = cy + (i - (set.B.length - 1) / 2) * 8;
      s += wp(`M${sx2},${ty} C676,${ty} 676,${yy} 796,${yy} L942,${yy}`, c, multi ? 9 : 12, "butt") + t(942, yy - 9, `${w}${to ? `  <tspan class="b">→ ${to === "хвост" ? "свободный конец" : to}</tspan>` : ""}`, "l", "end");
    });
    s += `<rect x="${sx1}" y="${cy - 20}" width="${sx2 - sx1}" height="40" rx="10" fill="#d8dcdf" stroke="#333" stroke-width="2"/>` +
      [sx1 + 34, sx1 + 58, sx2 - 58, sx2 - 34].map((x) => `<line x1="${x}" y1="${cy - 18}" x2="${x}" y2="${cy + 18}" stroke="#555" stroke-width="3"/>`).join("") + tb((sx1 + sx2) / 2, cy + 6, nm, 17);
    y = top + h + 4;
  });
  if (multi) { s += t(24, y + 14, "Ещё сростки: 1 (X7)", "m"); y += 24; }
  s += t(24, y + 18, "Гильза ГС-2.5 · зачистка 6 мм", "dimt");
  return svg(y + 32, s);
}

// ---------- 7б. Трубка и метка по данным самой карты (без снимка генератора): надеть / усадить на провода, разъём, сросток, жгут ----------
function fig7doc(v) {
  const TEAL = "#0e6f68", gap = v === "doc-gap";
  const strands = (list, x0, x1, top) => list.map(([n, c], i) => wl(x0, top + 7 + i * 22, x1, top + 7 + i * 22, c, 17, "butt") + t(x1 + 14, top + 12 + i * 22, n)).join("");
  const wires2 = [["ПВС 0,5 красный", "red"], ["ПВС 0,5 чёрный", "black"]];
  const legend = (y, line, chips) => { let s = `<text x="24" y="${y}" class="l b">${line}</text>`; return s + chips.map(([x, txt]) => chip(x, y - 5, txt)).join(""); };
  const foot = (y) => t(24, y, "Положение и длина участка на рисунке не в масштабе; расстояния от колодки в карте операции нет — место по чертежу.", "m");
  const tubeBox = (x, w, top, h, on, fill, label) => `<rect x="${x}" y="${top - 6 - (on ? 6 : 0)}" width="${w}" height="${h - 2 + (on ? 12 : 0)}" rx="10" fill="${fill}" fill-opacity="${on ? 0.6 : 0.92}" stroke="${TEAL}" stroke-width="2.4"${on ? ' stroke-dasharray="6 4"' : ""}/>` + (label ? t(x + w / 2, top + 22, label, "l b", "middle") : "");
  let s = "", top = 118, h = 2 * 22 + 14;
  if (v === "doc-wire") {
    s = t(W / 2, 28, "Надеть ТУТ 3/1,5 белая — 4 шт на провода", "l b", "middle") + strands(wires2, 24, 770, top) + tubeBox(114, 80, top, h, true, "#fff", "× 4");
    s += dim(114, 194, top - 24, "8 мм", { up: true, e1: 8, e2: 8, cls: "dimt" }).replace(/y="94"/, 'y="84"');
    s += legend(top + h + 30, "ТУТ 3/1,5 белая · 8 мм · 4 шт на изделие", []) + foot(top + h + 58);
    return svg(top + h + 80, s);
  }
  if (v === "doc-heat") {
    s = t(W / 2, 28, "Усадить ТУТ 3/1,5 белая — 4 шт на разъём XT-02M", "l b", "middle") + strands(wires2, 96, 770, top);
    s += `<rect x="24" y="${top - 7}" width="72" height="${h}" rx="8" fill="#eceff1" stroke="#333" stroke-width="2"/>` + t(60, top + h / 2 - 2, "XT-02M", "l b", "middle");
    s += tubeBox(136, 80, top, h, false, "#fff", "× 4") + dim(136, 216, top - 24, "8 мм", { up: true, e1: 8, e2: 8 }).replace(/y="94"/, 'y="84"');
    s += legend(top + h + 30, "ТУТ 3/1,5 белая · 8 мм · 4 шт на изделие", []) + foot(top + h + 58);
    return svg(top + h + 80, s);
  }
  if (v === "doc-splice") {
    const four = [["ПВС 0,5 красный", "red"], ["ПВС 0,5 чёрный", "black"], ["ПВС 0,35 жёлтый", "yellow"], ["ПВС 0,35 зелёный", "green"]], hh = 4 * 18 + 14;
    s = t(W / 2, 28, "Надеть ТУТ 6/2 прозрачная — 1 шт на сросток С1", "l b", "middle") + four.map(([n, c], i) => wl(24, top + 7 + i * 18, 770, top + 7 + i * 18, c, 13, "butt") + t(784, top + 12 + i * 18, n)).join("");
    s += `<rect x="250" y="${top + hh / 2 - 20}" width="130" height="40" rx="10" fill="#d8dcdf" stroke="#333" stroke-width="2"/>` + [280, 306, 324, 350].map((x) => `<line x1="${x}" y1="${top + hh / 2 - 18}" x2="${x}" y2="${top + hh / 2 + 18}" stroke="#555" stroke-width="3"/>`).join("");
    s += tubeBox(100, 100, top, hh, true, "rgba(255,255,255,.35)", "") + dim(100, 200, top - 24, "30 мм", { up: true, e1: 8, e2: 8 }).replace(/y="94"/, 'y="84"');
    s += legend(top + hh + 30, "ТУТ 6/2 прозрачная · 30 мм · 1 шт на изделие", []) + foot(top + hh + 58);
    return svg(top + hh + 80, s);
  }
  if (v === "doc-marks") {
    const marks = [["А6", "15 мм", "место: 25 мм от конца"], ["В3", "15 мм", "место: у гильзы С1"], ["ЖД-1", "30 мм", ""]];
    s = t(W / 2, 28, "Надеть метки на пучок", "l b", "middle") + strands(wires2, 24, 770, top);
    marks.forEach(([m, l], i) => { const x = 114 + i * 92; s += `<rect x="${x}" y="${top - 6}" width="78" height="${h - 2}" rx="8" fill="#fff" stroke="${TEAL}" stroke-width="2.4" stroke-dasharray="6 4"/>` + tb(x + 39, top + h / 2 - 2, m, 17) + dim(x, x + 78, top - 24, l, { up: true, e1: 8, e2: 8 }).replace(/y="94"/, 'y="84"'); });
    let y = top + h + 30;
    marks.forEach(([m, , , place], i) => { s += legend(y, `«${m}» · ТУТ 4,8/2,4 белая${marks[i][2] ? " · " + marks[i][2] : ""}`, marks[i][2] ? [] : [[430, "где надеть — " + GAP]]); y += 28; });
    return svg(y + 28, s + foot(y));
  }
  // doc-gap: карта не называет проводов (нейтральный пучок «на жгут»), у трубки нет длины
  s = t(W / 2, 28, "Надеть ТУТ 3/1,5 белая на жгут", "l b", "middle") + wl(24, top + h / 2, 770, top + h / 2, "gray", 18, "butt") + t(784, top + h / 2 + 5, "жгут");
  s += tubeBox(114, 70, top, h, true, "#fff", "");
  s += legend(top + h + 30, "ТУТ 3/1,5 белая", [[200, "длина — " + GAP], [370, "число — " + GAP]]) + foot(top + h + 58);
  return svg(top + h + 80, s);
}

// ---------- 8. Защитная трубка ПВХ / оплётка ----------
function fig8(v) {
  const gap = v === "gap", braid = v === "braid", k = 3.2, y = 150;
  const x1 = 120, ax = x1 + 40 * k, a2 = ax + 54, off = 10 * k, tx = a2 + off, tl = 120 * k;
  let s = houseX1(60, y) + bundle(x1, 760, y);
  s += `<rect x="${ax}" y="${y - 28}" width="54" height="56" rx="6" fill="#fff" stroke="#333" stroke-width="2"/>` + tb(ax + 27, y + 7, "А6", 20);
  s += `<rect x="${tx}" y="${y - 32}" width="${tl}" height="64" rx="10" fill="${braid ? "url(#braid)" : "rgba(255,255,255,.5)"}" fill-opacity="${braid ? 0.9 : 1}" stroke="#0e6f68" stroke-width="2.5" stroke-dasharray="${gap ? "6 4" : ""}"/>`;
  s += dim(a2, tx, y + 64, "", { e1: 36, e2: 32, skipText: true });
  if (gap) { s += chip(tx + 8, y + 76, "начало — " + GAP); s += dim(tx, tx + tl, y - 54, "", { up: true, e1: -22, e2: -22, skipText: true }); s += chip(tx + tl / 2 - 40, y - 74, "длина — " + GAP); }
  else { s += t((a2 + tx) / 2, y + 86, "10 мм", "dimt", "middle"); s += dim(tx, tx + tl, y - 54, "", { up: true, e1: -22, e2: -22, skipText: true }); s += t(tx + tl / 2, y - 64, "120 мм", "dimt", "middle"); }
  // что уже стоит
  s += `<rect x="40" y="228" width="${a2 - 40}" height="0" />`;
  s += `<path d="M60,200 v10 H${a2} v-10" fill="none" stroke="#5f6b85"/>` + t((60 + a2) / 2, 228, "уже на жгуте: колодка X1, метка А6", "m", "middle");
  s += t(tx + tl / 2, 36, braid ? "Надеть оплётку 8 мм со свободного конца" : "Надеть трубку ПВХ Ø 8, прозрачную, со свободного конца", "l b", "middle");
  return svg(262, s);
}

// ---------- 8б. Рукав по данным самой карты (без строки генератора с ветвью): ветвь из операций ПФ, материал и длина из «принимает» / резки ----------
function fig8doc(v) {
  const TEAL = "#0e6f68", wires = [["ПВС 0,5 красный", "red"], ["ПВС 0,5 чёрный", "black"]], top = 92, h = 2 * 22 + 14;
  const bundleOf = (conn) => wires.map(([n, c], i) => wl(conn ? 96 : 24, top + 7 + i * 22, 770, top + 7 + i * 22, c, 17, "butt") + t(784, top + 12 + i * 22, n)).join("") +
    (conn ? `<rect x="24" y="${top - 7}" width="72" height="${h}" rx="8" fill="#eceff1" stroke="#333" stroke-width="2"/>` + t(60, top + h / 2 - 2, "X1", "l b", "middle") : "");
  const sleeve = (x, w, fill, dash, label) => `<rect x="${x}" y="${top - 6}" width="${w}" height="${h - 10}" rx="12" fill="${fill}" stroke="${TEAL}" stroke-width="2.4"${dash ? ' stroke-dasharray="6 4"' : ""}/>` + (label ? dim(x, x + w, 66, "", { e1: 12, e2: 12, skipText: true }) + t(x + w / 2, 56, label, "dimt", "middle") : "");
  const foot = t(24, top + h + 30, "Положение на жгуте — по чертежу; длина участка на рисунке не в масштабе.", "m");
  if (v === "doc-tube") return svg(top + h + 52, t(W / 2, 28, "Надеть: Трубка ПВХ Ø 8 прозрачная, со свободного конца", "l b", "middle") + bundleOf(true) + sleeve(156, 594, "rgba(29,79,145,.14)", false, "120 мм") + foot);
  if (v === "doc-braid") {
    const stub = wl(24, top + h / 2, 770, top + h / 2, "gray", 18, "butt") + t(784, top + h / 2 + 5, "жгут");
    return svg(top + h + 52, t(W / 2, 28, "Надеть: Оплётка 8 мм", "l b", "middle") + stub + sleeve(84, 666, "url(#braid)", false, "150 мм") + foot);
  }
  return svg(top + h + 52, t(W / 2, 28, "Надеть рукав", "l b", "middle") + chip(24, 52, "материал — " + GAP) + bundleOf(true) + sleeve(156, 594, "#e3e6e8", true, "") + chip(380, 56, "длина — " + GAP) + foot);
}

// ---------- 9. Резка трубок и оплётки ----------
function fig9(v) {
  const gap = v === "gap", x0 = 300, k = 2.7;
  const rows = [["ТУТ 3/1,5 белая", "метки А6, В3", 12, 1, 80, "tut"], ["ТУТ 6/2 прозрачная", "сросток С1", 30, 1, 40, "tut"], ["Трубка ПВХ Ø 8", "защита ветви А6", 120, 2, 40, "pvc"], ["Оплётка 8 мм", "ствол жгута", 150, 2, 40, "braid"]];
  let s = t(16, 24, "Длина кусков — в масштабе. Считать кусков — по партии.", "m");
  rows.forEach(([name, use, len, tol, cnt, kind], i) => {
    const y = 74 + i * 62, xe = x0 + len * k, noLen = gap && i === 2, noCnt = gap && i === 3;
    s += t(16, y - 2, name, "l b") + t(16, y + 16, use, "m");
    const fill = kind === "tut" ? "#fff" : kind === "pvc" ? "rgba(29,79,145,.22)" : "url(#braid)";
    if (noLen) {
      s += `<path d="M${x0},${y - 16} h200 l8,8 l-8,8 l8,8 l-8,8 l8,8 h-208 z" fill="${fill}" stroke="#333" stroke-width="1.8" stroke-dasharray="5 3"/>`;
      s += chip(x0 + 236, y, "длина — " + GAP);
    } else {
      s += `<rect x="${x0}" y="${y - 16}" width="${len * k}" height="32" rx="${kind === "tut" ? 6 : 8}" fill="${fill}" stroke="#333" stroke-width="1.8"/>`;
      s += t(xe + 16, y + 6, `${len} ±${tol} мм`, "dimt");
    }
    if (noCnt) s += chip(810, y - 5, "число — " + GAP); else s += t(930, y + 6, `× ${cnt} шт`, "dimt", "end");
  });
  return svg(318, s);
}

// ---------- галерея, окно ----------
const FIGS = {
  1: { f: fig1, name: "Резка и зачистка проводов", op: "Резка и зачистка 4 проводов", pf: "ПФ 1 · Нарезанные провода", n: 1 },
  2: { f: fig2, name: "Обжим открытого контакта", op: "Обжим контакта T-DS1071-SC600 на провод W1", toc: "Обжим контакта на W1", pf: "ПФ 1 · Нарезанные провода", n: 1 },
  3: { f: fig3, name: "Опрессовка изолированного наконечника", op: "Опрессовка наконечника НКИ 1,0-5 на провод W3", pf: "ПФ 7 · Питание", n: 1 },
  10: { f: fig4netsFull, name: "Колодка: цепи одноцветных жил", op: "Монтаж терминалов в колодку X1", pf: "ПФ 4 · Ветвь А6", n: 8 },
  4: { f: fig4, name: "Монтаж контактов в колодку", op: "Монтаж терминалов в колодку X1", pf: "ПФ 4 · Ветвь А6", n: 8 },
  5: { f: fig5, name: "Пайка на разъём", op: "Пайка проводов на разъём X3", pf: "ПФ 7 · Питание", n: 1 },
  6: { f: (v) => (v.startsWith("sets-") ? fig6sets(v) : v.startsWith("doc-") ? fig6doc(v) : fig6(v)), name: "Сросток гильзой", op: "Опрессовка гильзы С1", pf: "ПФ 3 · Сросток С1", n: 6 },
  7: { f: (v) => (v.startsWith("doc-") ? fig7doc(v) : fig7(v)), name: "Трубка ТУТ с меткой", op: "Надеть и усадить метку А6", pf: "ПФ 4 · Ветвь А6", n: 9 },
  8: { f: (v) => (v.startsWith("doc-") ? fig8doc(v) : fig8(v)), name: "Защитная трубка ПВХ / оплётка", op: "Надеть защитную трубку на ветвь А6", pf: "ПФ 4 · Ветвь А6", n: 9 },
  9: { f: fig9, name: "Резка трубок и оплётки", op: "Резка трубок и оплётки", pf: "ПФ 2 · Трубки, оплётка, метки", n: 3 },
};
const TOC = [["ПФ 1 · Нарезанные провода", "комплект", [[1, "Резка и обжим 6 проводов"], [2, "Резка с лужением провода W6"]]], ["ПФ 2 · Трубки, оплётка, метки", "комплект", [[3, "Резка трубок ТУТ"], [4, "Резка оплётки 120 мм"], [5, "Печать меток А6, В3"]]], ["ПФ 3 · Сросток С1", "", [[6, "Опрессовка гильзы С1"], [7, "Усадка ТУТ на С1"]]], ["ПФ 4 · Ветвь А6", "", [[8, "Монтаж терминалов в X1"], [9, "Надеть и усадить метку А6"]]], ["ПФ 5 · Ветвь В3", "", [[10, "Монтаж терминалов в X2"], [11, "Надеть и усадить метку В3"]]], ["ПФ 6 · Жгут ЖД-1", "изделие", [[12, "Оплётка на ствол"]]]];

function windowHTML(key, v) {
  const F = FIGS[key], on = F.n;
  const toc = TOC.map(([pf, k, ops]) => `<div class="pf">${pf} <span class="k">${k}</span></div>` + ops.map(([n, nm]) => `<div class="op${n === on ? " on" : ""}"><span class="n">${n}</span>${n === on ? (F.toc || F.op) : nm}</div>`).join("")).join("");
  return `<div class="app-bg"><div class="app-side"><b>FRAXIS</b><div>Главная</div><div>Проекты</div><div>Техкарты</div><div>Склад</div></div></div>
<div class="dialog-overlay"><div class="page-window">
<div class="pw-head"><h2>Лист ТК</h2><div class="facts"><b>999К.1 · КБ1</b><span>Жгут датчиков ЖД-1 (демо)</span><span>ред. 3</span><span class="status-chip">Выдана</span><span>тираж <b>40 шт</b></span></div><div class="sp"></div><button class="x-btn">×</button></div>
<div class="pw-tabs"><div class="seg-tabs"><span class="on">Операции 14</span><span>Схема ПФ 6</span><span>Комплект ТД (ЕСТД)</span><span>Журнал</span></div><div class="sp" style="flex:1"></div><span class="muted">Текст во всём документе</span><div class="seg-tabs"><span class="on">У станка</span><span>Полный по СТО</span></div></div>
<div class="pw-body"><div class="toc">${toc}</div><div class="main">
<div class="op-head"><div class="num">${on}</div><div><h3>${F.op}</h3><div class="sub"><span>${F.pf}</span><b>2,1 мин на изделие</b><span>тираж <b>40 шт</b></span></div></div><div style="flex:1"></div><button class="secondary">Править операцию</button></div>
<div class="fig-block">${F.f(v)}</div>
<div class="row2"><div class="panel"><h4>Числа этого изделия</h4><table class="kv"><tr><td>Проводов в операции</td><td>4</td></tr><tr><td>Тираж</td><td>40 шт</td></tr><tr><td>Время на изделие</td><td>2,1 мин</td></tr></table></div><div class="panel"><h4>Присоединения</h4><table class="kv"><tr><td>W1 красный 0,5</td><td>X1:1 → X2:1</td></tr><tr><td>W2 чёрный 0,5</td><td>X1:2 → С1</td></tr><tr><td>W4 жёлтый 0,2</td><td>X1:3 → X2:3</td></tr></table></div></div>
</div></div>
<div class="pw-foot"><span class="muted">Ред. 3 от 09.12.2026</span><div class="sp"></div><button class="secondary">Печать листа операции</button><button class="primary">Печать комплекта · 16 л.</button></div>
</div></div>`;
}

function fit() {
  document.querySelectorAll("g.chip").forEach((g) => {
    const tx = g.querySelector("text"), r = g.querySelector("rect"), x = +g.dataset.x, y = +g.dataset.y;
    tx.setAttribute("x", x + 8); tx.setAttribute("y", y + 4.5);
    const bb = tx.getBBox();
    r.setAttribute("x", x); r.setAttribute("y", y - 11); r.setAttribute("width", bb.width + 16); r.setAttribute("height", 22); r.setAttribute("rx", 11);
  });
}

const q = new URLSearchParams(location.search), root = document.getElementById("root");
if (q.get("fig")) {
  const key = q.get("fig"), v = q.get("v") || "normal";
  const vv = key === "4" && v.startsWith("large") ? "large" : v;
  const f = key === "4" && v.startsWith("large") ? { f: fig4large } : FIGS[key];
  if (q.get("full")) { FIGS[key] && (FIGS[key].f = f.f); root.innerHTML = windowHTML(key, v); }
  else root.innerHTML = `<div class="fig-block" id="fig">${f.f(v)}</div>`;
} else {
  const items = [[1, "normal"], [1, "gap"], [2, "normal"], [2, "calc"], [2, "gap"], [3, "normal"], [3, "gap"], [4, "normal"], [4, "gap"], [4, "large"], [4, "large-gap"], [10, "nets"], [10, "part"], [10, "same"], [10, "none"], [5, "normal"], [5, "gap"], [6, "normal"], [6, "gap"], [6, "doc-one"], [6, "doc-multi"], [6, "doc-gap"], [6, "sets-one"], [6, "sets-multi"], [7, "normal"], [7, "gap"], [7, "doc-wire"], [7, "doc-heat"], [7, "doc-splice"], [7, "doc-marks"], [7, "doc-gap"], [8, "normal"], [8, "braid"], [8, "gap"], [8, "doc-tube"], [8, "doc-braid"], [8, "doc-gap"], [9, "normal"], [9, "gap"]];
  root.innerHTML = `<div class="gallery">` + items.map(([k, v]) => `<div><h3>${k} · ${FIGS[k].name} · ${v}</h3><div class="fig-block">${(k === 4 && v.startsWith("large") ? fig4large : FIGS[k].f)(v)}</div></div>`).join("") + `</div>`;
}
fit();
