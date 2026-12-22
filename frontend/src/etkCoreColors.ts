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

/** Контакт, записанный в документе вне самой операции: гнездо («1», «GND») и провод. */
export type EtkRecordedContact = { pins: string; wire: string };

const normal = (value: unknown) => text(value).toLocaleLowerCase("ru-RU").replace(/\s+/g, " ");

/** Провод записи — это провод операции: то же название, или название поставщика, содержащее его целыми словами
 *  («Автомобильный провод ПВАМ 0,35 красный» — «ПВАМ 0,35 красный»). */
export function etkSameWire(wire: Row, recorded: unknown): boolean {
  const name = normal(recorded);
  return Boolean(name) && [wire.art, wire.name].some((own) => ` ${normal(own)} `.includes(` ${name} `));
}

/** Контакты пайки на разъём, которые есть в документе, но не дошли до самой операции: распиновка генератора
 *  (`build_config.pinout.ends` по ключу конца «В1» — и контакты именами «V», «GND», которые сборщик не переносит), иначе
 *  таблица соединений. Запись берётся целиком или никак: каждый её провод — среди проводов операции, а разъём — тот же, что у
 *  операции. Другой артикул прощён только аналогу из комплекта (строка комплектующих «по КД: тот, применён этот», etk_parts) у
 *  операции без ручной правки: иначе правка заменила разъём, а запись осталась от прежнего. */
function recordedContacts(operation: Row, document: Row): EtkRecordedContact[] {
  const fields = obj(operation.fields), wires = list(fields.wires);
  if (operation.type !== "solderConn" || wires.every((wire) => Array.isArray(wire.pins) && wire.pins.length)) return [];
  const names = [text(operation.connector_article), text(operation.connector)].filter(Boolean);
  const edited = Boolean(operation.edited) || operation.card_source === "edited";
  const analogue = (conn: string) => !edited && list(document.operations).some((item) =>
    list(item.components).some((row) => text(row.kd) === conn && names.includes(text(row.art))));
  const sameConnector = (conn: unknown) => !text(conn) || !names.length || names.includes(text(conn)) || analogue(text(conn));
  const ownWire = (name: unknown) => wires.some((wire) => etkSameWire(wire, name));
  const key = etkOperationEndKey(operation);
  const end = key ? list(obj(obj(document.build_config).pinout).ends).find((item) => etkEndKey(item.end) === key) : undefined;
  const snapshot = list(end?.wires).filter((wire) => text(wire.pins)).map((wire) => ({ pins: text(wire.pins), wire: text(wire.art) }));
  if (end && snapshot.length && sameConnector(end.conn) && snapshot.every((item) => ownWire(item.wire))) return snapshot;
  // Соединения: тот же ключ конца; без ключа — разъём по артикулу (etkOperationEndpoint), когда он один. Те же условия: связи
  // сборщик строит из той же распиновки, и отвергнутая запись не должна вернуться отсюда.
  const endpoint = key ? null : etkOperationEndpoint(document, operation);
  if (endpoint && (endpoint.how === "none" || endpoint.ambiguous)) return [];
  const own = (item: Row) => (endpoint ? endpoint.own(item) : etkEndKey(item.end) === key);
  const linked = list(document.connections).flatMap((link) => [obj(link.from), obj(link.to)]
    .filter((item) => own(item) && text(item.pin)).map((item) => ({ conn: item.conn, pins: text(item.pin), wire: text(link.wire) })));
  if (!linked.every((item) => sameConnector(item.conn) && ownWire(item.wire))) return [];
  return linked.map(({ pins, wire }) => ({ pins, wire }));
}

/** Операции документа, дочитанные из него же: у проводов — цвета и цепи жил и число жил кабеля (`build_config.wires`), у пайки
 *  без контактов в самой операции — записанные в документе (`fields.recordedPinout`). Дочитывать нечего — те же объекты. */
export function withCoreColors<T>(operations: T[], document: unknown): T[] {
  const read = withCables(operations, document);
  const noted = read.map((operation) => {
    const found = recordedContacts(obj(operation), obj(document));
    return found.length ? { ...operation, fields: { ...obj(obj(operation).fields), recordedPinout: found } } : operation;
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
