// Цвета жил многожильного кабеля в операциях монтажа ЭТК (владелец 19.10, 545К.9: «цвета задавал», а эскиз серый).
// Цвета лежат в `build_config` документа: `wires[].coreColors` (по жилам кабеля) и `pinout.cores` — оттуда же их берёт
// «Схема связей» (etkLinkScheme). Операция монтажа знает только провод и его контакты (`fields.wires[].pins`), поэтому при
// чтении документа каждому проводу операции добавляется `coreColors` (названия) и `coreHex` (готовые цвета, свои — по
// `build_config.colorHex`): жила k сидит в контакте pins[k]. Выданные карты показывают цвета без пересборки.
import { coreColor } from "./pinoutCheck";
import { setCustomColors } from "./wireColors";

type Row = Record<string, unknown>;

const obj = (value: unknown): Row => (value && typeof value === "object" && !Array.isArray(value) ? value as Row : {});
const list = (value: unknown): Row[] => (Array.isArray(value) ? value.filter((item) => item && typeof item === "object") as Row[] : []);
const text = (value: unknown): string => (value == null ? "" : String(value).trim());
const key = (wire: Row): string => text(wire.art) || text(wire.name);
const lengthOf = (wire: Row): string => { const value = Number(text(wire.length).replace(",", ".").replace(/\s+/g, "")); return Number.isFinite(value) && value > 0 ? String(value) : ""; };
const qtyOf = (wire: Row): string => { const value = Number(text(wire.qty).replace(",", ".")); return Number.isFinite(value) && value > 0 ? String(value) : ""; };

/** Операции документа, у проводов которых есть цвета жил из `build_config`; без цветов — те же объекты. */
export function withCoreColors<T>(operations: T[], document: unknown): T[] {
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
      if ((!colors.some(Boolean) && !named.some(Boolean)) || !Array.isArray(wire.pins)) return wire;
      changed = true;
      const withNets = named.some(Boolean) ? { coreNets: named } : {};
      if (!colors.some(Boolean)) return { ...wire, ...withNets };
      // Название — как записано в документе: выданная карта со старым «бело-синий» без ревизии не меняет текст; двухцветная
      // жила рисуется с полосой (`coreStripe`) — цвет тот же, картинка яснее.
      const own = colors.map((color) => (color ? coreColor(color) : null));
      return { ...wire, ...withNets, coreColors: colors, coreHex: own.map((item) => item?.hex ?? ""),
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
