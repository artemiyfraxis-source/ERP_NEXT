// Рисунок 05 «Пайка на разъём» листа «У станка» (docs/design/TC-MOCK-FIG, рендер 05-pajka-*): разъём со стороны пайки, у каждого
// провода — его контакт (знак «+» / «−» из карточки колодки, когда она его задаёт, иначе номер), провод своим цветом в чашке,
// длина лужения и трубки, что ждут на проводе; справа «Куда паять» — провод → контакт → полярность. Нет провода, контакта,
// полярности (у разъёма, где она бывает), лужения — плашка «нет в карте» на своём месте, работа не блокируется.
import { etkSolderWireContacts, etkWireColor } from "./etkDraw";
import { etkConnectorText, etkEndName } from "./etkEndpoint";
import { COPPER, FIG_W, METAL, chip, chipWidth, dimLine, f, figSvg, fitText, gapText, text, textSize, wireLine } from "./etkFigKit";

type Row = Record<string, unknown>;
const obj = (value: unknown): Row => (value && typeof value === "object" && !Array.isArray(value) ? value as Row : {});
const list = (value: unknown): Row[] => (Array.isArray(value) ? value.filter((item) => item && typeof item === "object") as Row[] : []);
const str = (value: unknown) => (value == null ? "" : String(value));
const comma = (value: string) => value.replace(/(\d)\.(?=\d)/g, "$1,");
const MAX_WIRES = 6;
const SIGN = /^[+\-−–]$/;
const TUBE_RE = /трубк|ТУТ|ТТК|термо/i;

/** Знак контакта из карточки колодки (`labels`): «+» / «−»; нет знака — "". */
function polarityOf(housing: Row, pin: number): string {
  const labels = Array.isArray(housing.labels) ? housing.labels as unknown[] : [];
  const label = str(labels[pin - 1]).trim();
  return SIGN.test(label) ? (label === "+" ? "+" : "−") : "";
}

/** Контакты пайки: строка на каждый контакт каждого провода (etkSolderWireContacts — те же, что в строке «Распиновка»; провод без
 *  контактов — одна строка без него) и другой конец провода из `fields.links` («X1:1»). `mark` — контакт, как он записан («1»,
 *  «V»); `pin` — его номер, у контакта именем — 0. */
export function etkSolderContacts(operation: Row): Array<{ name: string; pin: number; mark: string; far: string }> {
  if (str(operation.type) !== "solderConn") return [];
  const links = list(obj(operation.fields).links);
  return etkSolderWireContacts(operation).flatMap(({ wire, contacts }) => {
    const name = str(wire.art || wire.name).trim();
    if (!name) return [];
    return (contacts.length ? contacts : [""]).map((mark) => {
      const pin = /^\d+$/.test(mark) ? Number(mark) : 0;
      const far = pin ? [...new Set(links.filter((link) => Number(link.pin) === pin).map((link) => etkEndName(obj(link.peer), undefined, operation)).filter(Boolean))] : [];
      return { name, pin, mark, far: far.length === 1 ? far[0] : "" };
    });
  });
}

/** Контактов пайки больше, чем рисунок покажет столбиком (больше шести): рисунка нет — ни одного выдуманного квадрата, ни ряда
 *  клеток; куда какой провод несёт таблица присоединений. Пометку «расположение контактов — по чертежу» над ней даёт
 *  etkSolderLayoutNote — только когда раскладки нет и в справочнике (`housing` без сетки и круга). */
export function etkSolderListOnly(operation: Row): boolean {
  return etkSolderContacts(operation).length > MAX_WIRES;
}

/** Колодка из справочника с раскладкой контактов (сетка или круг). */
export function etkSolderLayoutKnown(operation: Row): boolean {
  return layoutKnown(obj(operation.housing));
}

function layoutKnown(housing: Row): boolean {
  return (Array.isArray(housing.grid) && housing.grid.length > 0) || (Array.isArray(housing.round) && housing.round.length > 0);
}

export function etkFigSolder(operation: Row): string {
  if (str(operation.type) !== "solderConn") return "";
  const housing = obj(operation.housing), fields = obj(operation.fields);
  const wires = etkSolderContacts(operation);
  if (!wires.length || wires.length > MAX_WIRES) return "";
  wires.sort((a, b) => (a.pin || 1e9) - (b.pin || 1e9));
  const connector = etkConnectorText(operation), name = connector || "разъём";
  const article = str(operation.connector_article || housing.art).trim();
  // Полярность бывает у двухконтактного разъёма или там, где колодка сама ставит знаки; у остальных её не ждут.
  const signed = wires.some((wire) => wire.pin && polarityOf(housing, wire.pin)), polar = signed || Number(housing.n) === 2;
  const strip = obj(fields.strip), tin = strip.a || strip.b ? str(strip.lenA || strip.lenB).trim() : "";
  const tubes = list(operation.components).filter((row) => TUBE_RE.test(`${str(row.art)} ${str(row.name)}`));
  const tubeName = str(tubes[0]?.art || tubes[0]?.name).trim();
  const rowH = wires.length <= 3 ? 84 : 62, top = 70, h = wires.length * rowH + 36;
  const head = [connector, article].filter((part, at, all) => part && all.findIndex((other) => other.toLowerCase() === part.toLowerCase()) === at).join(" ") || "Разъём";
  // Один контакт — раскладки нет; у нескольких без раскладки в справочнике столбик не выдаёт себя за вид разъёма.
  const view = wires.length < 2 ? "" : layoutKnown(housing) ? "вид со стороны пайки" : "расположение контактов — по чертежу";
  let s = fitText(24, 26, view ? `${head} · ${view}` : head, 560, "m");
  s += `<rect data-part="connector" x="24" y="${top - 18}" width="168" height="${h}" rx="12" fill="#eceff1" stroke="#333" stroke-width="2"/>`;
  s += `<line x1="610" y1="40" x2="610" y2="${top - 18 + h}" stroke="#e2e4ea"/>` + text(630, 56, "Куда паять", "m");
  wires.forEach((wire, i) => {
    const y = top + 24 + i * rowH, color = etkWireColor(wire.name), sign = wire.pin ? polarityOf(housing, wire.pin) : "";
    s += text(44, y - 22, wire.mark ? `контакт ${wire.mark}` : "контакт", "m");
    s += `<circle data-part="contact" cx="104" cy="${y}" r="17" fill="#fff" stroke="#333" stroke-width="2"/>` +
      // Имя контакта длиннее двух знаков («GND») — мельче, чтобы не вылезало из кружка.
      (!wire.pin && wire.mark.length > 2 ? textSize(104, y + 5, wire.mark, 12) : text(104, y + 7, sign || wire.mark || "?", "xl", "middle"));
    s += `<rect x="150" y="${y - 12}" width="86" height="24" rx="10" fill="${METAL}" stroke="#333" stroke-width="1.5"/>`;
    s += wireLine(200, y, 590, y, color, 14);
    if (tin) s += `<rect x="200" y="${y - 6}" width="40" height="12" fill="${COPPER}" stroke="#333"/>`;
    s += fitText(262, y - 16, wire.name, 320, "b");
    if (tubeName) s += `<rect data-part="tube-wait" x="400" y="${y - 14}" width="60" height="28" rx="8" fill="rgba(255,255,255,.35)" stroke="#555" stroke-width="1.6" stroke-dasharray="5 3"/>`;
    // Справа: провод → контакт → полярность.
    const ry = top + 10 + i * rowH;
    s += wireLine(630, ry + 8, 664, ry + 8, color, 10) + fitText(674, ry + 13, wire.far ? `${wire.name} · от ${wire.far}` : wire.name, 270, "b");
    const to = wire.mark ? `→ ${connector ? `${name}:${wire.mark}` : `контакт ${wire.mark}`}` : "";
    if (to) s += text(630, ry + 40, to, "b");
    else s += chip(630, ry + 36, gapText("контакт"));
    if (polar && wire.pin) {
      if (sign) s += text(750, ry + 40, sign === "+" ? "плюс (+)" : "минус (−)", "b", "start", 'data-polarity="1"');
      else s += chip(750, ry + 36, gapText("полярность"));
    }
  });
  const y0 = top + 24 + (wires.length - 1) * rowH;
  if (tin) s += dimLine(200, 240, y0 + 26, { e1: 8, e2: 8 }) + text(204, y0 + 48, `лужение ${comma(tin)}`, "dim", "start", 'data-tin="1"');
  else s += chip(200, y0 + 40, gapText("лужение"));
  const bottom = top - 18 + h;
  if (tubeName) s += fitText(430, y0 + 48, `${tubeName}`, 170, "dim", "middle") + text(430, y0 + 66, "ждёт на проводе: надеть до пайки", "m", "middle");
  return figSvg(bottom + 16, s, "solder");
}
