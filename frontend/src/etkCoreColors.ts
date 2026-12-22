// Цвета жил многожильного кабеля в операциях монтажа ЭТК (владелец 19.10, 545К.9: «цвета задавал», а эскиз серый).
// Цвета лежат в `build_config` документа: `wires[].coreColors` (по жилам кабеля) и `pinout.cores` — оттуда же их берёт
// «Схема связей» (etkLinkScheme). Операция монтажа знает только провод и его контакты (`fields.wires[].pins`), поэтому при
// чтении документа каждому проводу операции добавляется `coreColors` (названия) и `coreHex` (готовые цвета, свои — по
// `build_config.colorHex`): жила k сидит в контакте pins[k]. Выданные карты показывают цвета без пересборки.
import { etkEndKey, etkOperationEndKey, etkOperationEndpoint } from "./etkEndpoint";
import { coreColor } from "./pinoutCheck";
import { setCustomColors } from "./wireColors";

type Row = Record<string, unknown>;

const obj = (value: unknown): Row => (value && typeof value === "object" && !Array.isArray(value) ? value as Row : {});
const list = (value: unknown): Row[] => (Array.isArray(value) ? value.filter((item) => item && typeof item === "object") as Row[] : []);
const text = (value: unknown): string => (value == null ? "" : String(value).trim());
const key = (wire: Row): string => text(wire.art) || text(wire.name);
const lengthOf = (wire: Row): string => { const value = Number(text(wire.length).replace(",", ".").replace(/\s+/g, "")); return Number.isFinite(value) && value > 0 ? String(value) : ""; };
const qtyOf = (wire: Row): string => { const value = Number(text(wire.qty).replace(",", ".")); return Number.isFinite(value) && value > 0 ? String(value) : ""; };

/** Контакты пайки на разъём, которые есть в документе, но не дошли до самой операции: распиновка генератора
 *  (`build_config.pinout.ends` по ключу конца «В1» — и контакты именами «V», «GND», которые сборщик не переносит), иначе
 *  таблица соединений. «V — провод; GND — провод»; нигде не записаны — "". */
function recordedPinout(operation: Row, document: Row): string {
  const fields = obj(operation.fields);
  if (operation.type !== "solderConn" || list(fields.wires).some((wire) => Array.isArray(wire.pins) && wire.pins.length)) return "";
  const key = etkOperationEndKey(operation);
  const names = [text(operation.connector_article), text(operation.connector)].filter(Boolean);
  const wires = new Set(list(fields.wires).flatMap((wire) => [text(wire.art), text(wire.name)]).filter(Boolean));
  const end = key ? list(obj(obj(document.build_config).pinout).ends).find((item) => etkEndKey(item.end) === key) : undefined;
  const entries = list(end?.wires).filter((wire) => text(wire.pins));
  // Ключ конца называет место; чтобы снимок не оказался от другого разъёма — тот же артикул или те же провода (артикул
  // разъёма в выданной карте бывает заменён аналогом из комплекта).
  const same = Boolean(end) && (names.includes(text(end!.conn)) || entries.every((wire) => wires.has(text(wire.art))));
  const found = same ? entries.map((wire) => `${text(wire.pins)} — ${text(wire.art)}`) : [];
  if (!found.length) {
    // Соединения: тот же ключ конца; без ключа — разъём по артикулу (etkOperationEndpoint), когда он один.
    const endpoint = key ? null : etkOperationEndpoint(document, operation);
    if (endpoint && (endpoint.how === "none" || endpoint.ambiguous)) return "";
    const own = (item: Row) => (endpoint ? endpoint.own(item) : etkEndKey(item.end) === key);
    list(document.connections).forEach((link) => [obj(link.from), obj(link.to)].forEach((item) => {
      if (own(item) && text(item.pin)) found.push(`${text(item.pin)} — ${text(link.wire)}`);
    }));
  }
  return [...new Set(found)].join("; ");
}

/** Операции документа, дочитанные из него же: у проводов — цвета и цепи жил и число жил кабеля (`build_config.wires`), у пайки
 *  без контактов в самой операции — записанные в документе (`fields.recordedPinout`). Дочитывать нечего — те же объекты. */
export function withCoreColors<T>(operations: T[], document: unknown): T[] {
  const read = withCables(operations, document);
  const noted = read.map((operation) => {
    const found = recordedPinout(obj(operation), obj(document));
    return found ? { ...operation, fields: { ...obj(obj(operation).fields), recordedPinout: found } } : operation;
  });
  return noted.some((operation, at) => operation !== read[at]) ? noted : read;
}

function withCables<T>(operations: T[], document: unknown): T[] {
  const config = obj(obj(document).build_config);
  const cables = list(config.wires), cores = list(obj(config.pinout).cores), nets = list(obj(config.pinout).nets);
  if (!cables.length || !operations.length) return operations;
  setCustomColors(config.colorHex as Record<string, string> | undefined);
  const colorsOf = (pos: number): string[] => {
    const own = Array.isArray(cables[pos]?.coreColors) ? (cables[pos].coreColors as unknown[]).map(text) : [];
    const size = Math.max(own.length, ...cores.filter((item) => Number(item.pos) === pos).map((item) => Number(item.unit) + 1), 0);
    return Array.from({ length: size }, (_, k) => own[k] || text(cores.find((item) => Number(item.pos) === pos && Number(item.unit) === k)?.color));
  };
  // Цепи жил (`pinout.nets`: кабель, жила, имя) — по жилам кабеля, как цвета; жила k сидит в контакте pins[k].
  const netsOf = (pos: number): string[] => {
    const size = Math.max(0, ...nets.filter((item) => Number(item.pos) === pos).map((item) => Number(item.unit) + 1));
    return Array.from({ length: size }, (_, k) => text(nets.find((item) => Number(item.pos) === pos && Number(item.unit) === k)?.net));
  };
  return operations.map((operation) => {
    const fields = obj(obj(operation).fields), wires = list(fields.wires);
    if (!wires.length) return operation;
    const seen = new Map<string, number>();
    let changed = false;
    const next = wires.map((wire) => {
      const name = key(wire), size = lengthOf(wire);
      // Одноимённые кабели с разной длиной — разные строки: сначала по названию и длине, по порядку — только среди неразличимых.
      const same = cables.map((cable, pos) => ({ cable, pos })).filter((item) => key(item.cable) === name);
      const byLength = size ? same.filter((item) => lengthOf(item.cable) === size) : [];
      const near = byLength.length ? byLength : same;
      // Одноимённые строки одной длины с разным количеством (663К.2 КБ18: «ETH» 4 шт и «UART» 3 шт) различает количество.
      const count = qtyOf(wire), byQty = count ? near.filter((item) => qtyOf(item.cable) === count) : [];
      const matches = byQty.length ? byQty : near;
      const order = `${name}|${byLength.length ? size : ""}|${byQty.length ? count : ""}`, nth = seen.get(order) ?? 0;
      seen.set(order, nth + 1);
      const pos = (matches[nth] ?? matches[0])?.pos;
      const colors = pos == null ? [] : colorsOf(pos);
      const named = pos == null ? [] : netsOf(pos);
      // Число жил кабеля: сборщик его в провода операции не пишет, а один кабель из четырёх жил — четыре проводника.
      const strands = pos == null ? 0 : Math.round(Number(cables[pos].cores) || 0);
      const cored = strands > 1 ? { ...wire, cores: strands } : wire;
      if (strands > 1) changed = true;
      if ((!colors.some(Boolean) && !named.some(Boolean)) || !Array.isArray(wire.pins)) return cored;
      changed = true;
      const withNets = named.some(Boolean) ? { coreNets: named } : {};
      if (!colors.some(Boolean)) return { ...cored, ...withNets };
      // Название — как записано в документе: выданная карта со старым «бело-синий» без ревизии не меняет текст; двухцветная
      // жила рисуется с полосой (`coreStripe`) — цвет тот же, картинка яснее.
      const own = colors.map((color) => (color ? coreColor(color) : null));
      return { ...cored, ...withNets, coreColors: colors, coreHex: own.map((item) => item?.hex ?? ""),
        ...(own.some((item) => item?.stripe) ? { coreStripe: own.map((item) => item?.stripe ?? "") } : {}) };
    });
    return changed ? { ...operation, fields: { ...fields, wires: next } } : operation;
  });
}

/** Цвет жилы в контакте `pin` провода `wire` — hex; жилы без своего цвета и провода без цветов — "" (красят по наименованию). */
export function pinCoreColor(wire: Row, pin: number): string {
  const pins = Array.isArray(wire.pins) ? wire.pins as number[] : [], hex = Array.isArray(wire.coreHex) ? wire.coreHex as unknown[] : [];
  const at = pins.indexOf(pin);
  return at >= 0 ? text(hex[at]) : "";
}

/** Полоса двухцветной жилы в контакте `pin` — hex; одноцветная и провод без цветов — "". */
export function pinCoreStripe(wire: Row, pin: number): string {
  const pins = Array.isArray(wire.pins) ? wire.pins as number[] : [], hex = Array.isArray(wire.coreStripe) ? wire.coreStripe as unknown[] : [];
  const at = pins.indexOf(pin);
  return at >= 0 ? text(hex[at]) : "";
}

/** Название цвета жилы в контакте `pin` («красный»); "" — цвета нет. */
export function pinCoreName(wire: Row, pin: number): string {
  const pins = Array.isArray(wire.pins) ? wire.pins as number[] : [], names = Array.isArray(wire.coreColors) ? wire.coreColors as unknown[] : [];
  const at = pins.indexOf(pin);
  return at >= 0 ? text(names[at]) : "";
}

/** Цепь жилы в контакте `pin` провода `wire` («MCU.RX», `build_config.pinout.nets`); "" — цепи нет. */
export function pinCoreNet(wire: Row, pin: number): string {
  const pins = Array.isArray(wire.pins) ? wire.pins as number[] : [], names = Array.isArray(wire.coreNets) ? wire.coreNets as unknown[] : [];
  const at = pins.indexOf(pin);
  return at >= 0 ? text(names[at]) : "";
}
