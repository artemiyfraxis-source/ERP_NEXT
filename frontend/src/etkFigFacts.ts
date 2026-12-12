// Факты для рисунков 06/07/08 из самого документа ЭТК — без снимка формы генератора (`build_config.gen_state`) и без `branch`.
// Что берётся: операции (`fields`, `components`, входы «принимает» — `semis`, шаги карты, `connector`/`side`), строки
// `build_config.ops` (метка операции, трубка, надписи меток) и маршрут (блоки ПФ). Каждый факт — из карты; нет значения —
// пустая строка, рисунок ставит плашку «… — нет в карте». Снимок генератора, когда он есть, только уточняет (см. etkFigContext).
import { etkConfigOp } from "./etkPfArt";
import { wireColorKnown } from "./connectorArt";
import { etkWireColor } from "./etkDraw";

type Row = Record<string, unknown>;
const obj = (value: unknown): Row => (value && typeof value === "object" && !Array.isArray(value) ? value as Row : {});
const list = (value: unknown): Row[] => (Array.isArray(value) ? value.filter((item) => item && typeof item === "object") as Row[] : []);
const str = (value: unknown) => (value == null ? "" : String(value));
const numOf = (value: unknown) => Number(str(value).replace(",", ".").match(/\d+(?:\.\d+)?/)?.[0]) || 0;

export type FactWire = { name: string; color: string; count: number };
/** Кусок трубки: название (с цветом) из карты, длина мм (пусто — в карте не нашли однозначной), штук на изделие. */
export type FactTube = { name: string; len: string; count: number };
export type FactMark = { text: string; material: string; place: string; length: string };
export type TubeTarget = "wire" | "splice" | "connector" | "harness" | "mark" | "";
export type TubeFacts = { on: boolean; target: TubeTarget; targetName: string; wires: FactWire[]; tubes: FactTube[]; marks: FactMark[] };
/** Сросток из документа: имена («X10, X9»), провода по сросткам («по 3, 4 провода»), провода входов, гильза, способ. */
export type SpliceFacts = { names: string[]; counts: number[]; wires: FactWire[]; others: string[]; sleeve: string; method: string };
/** Рукав на жгут (`insWrap`): вид (трубка ПВХ / гофра / оплётка, "" — не назван), название, длина, провода ветви, разъём ветви. */
export type WrapFacts = { kind: "" | "braid" | "tube" | "corrugated"; material: string; length: string; wires: FactWire[]; connector: string };
export type FigFacts = { tube?: TubeFacts; splice?: SpliceFacts; wrap?: WrapFacts };

/** «Название — 4 шт» → [«Название», 4]. */
const item = (name: string): [string, number] | null => {
  const found = name.trim().match(/^(.+?)\s+—\s+(\d+(?:[.,]\d+)?)\s*шт\.?$/);
  return found ? [found[1].trim(), Number(found[2].replace(",", "."))] : null;
};
const STATE = /надет|усаж|припаян|обжат|опрессован|установлен|нарезан|^ветвь|^опрессовка|^кабельная сборка|^тут на месте|состоя/i;
const isMark = (name: string) => /^маркировк\w*\s+[«"]/i.test(name.trim());
const isTube = (name: string) => /^(ТУТ|ТТК|трубк)/i.test(name.trim()) && !STATE.test(name);
const tubeKey = (name: string) => name.toLowerCase().replace(/мм|[\s,.]/g, "");

/** «ПВАМ 1,0 красный ×1, черный ×2» → провода по цветам: у второго и далее только слово цвета — имя берётся у первого. */
function wireGroup(text: string): FactWire[] {
  const parts = text.split(/,\s+/).map((part) => part.trim()).filter(Boolean);
  const read = (part: string): [string, number] => {
    const found = part.match(/^(.*?)\s*×\s*(\d+)$/);
    return found ? [found[1].trim(), Number(found[2])] : [part, 1];
  };
  const [first, firstCount] = read(parts[0] ?? "");
  const at = first.lastIndexOf(" "), base = at > 0 ? first.slice(0, at) : "";
  const out: Array<[string, number]> = [[first, firstCount]];
  parts.slice(1).forEach((part) => {
    const [name, count] = read(part);
    out.push([/\s/.test(name) || !base ? name : `${base} ${name}`, count]);
  });
  return out.filter(([name]) => name).map(([name, count]) => ({ name, color: etkWireColor(name), count }));
}

/** Провода по именам; одно имя дважды — одной строкой с числом. */
function merge(wires: FactWire[]): FactWire[] {
  const seen = new Map<string, FactWire>();
  wires.forEach((wire) => {
    const own = seen.get(wire.name);
    if (own) own.count += wire.count; else seen.set(wire.name, { ...wire });
  });
  return [...seen.values()];
}

/** Строки «принимает» операции по их виду: провода, трубки, метки (по имени строки; состояния «Трубка надета…» не берутся). */
function inputs(operation: Row) {
  const wires: FactWire[] = [], tubes: Array<[string, number]> = [], marks: string[] = [];
  list(operation.semis).forEach((row) => {
    const name = str(row.name).trim(), found = item(name);
    if (!found) return;
    if (isMark(name)) marks.push(name.match(/[«"]([^»"]+)[»"]/)?.[1].trim() ?? "");
    else if (isTube(name)) tubes.push(found);
    else if (!STATE.test(name) && /^ПФ/.test(str(row.source)) && wireColorKnown(found[0]) !== null) wires.push(...wireGroup(found[0]));
  });
  return { wires, tubes, marks: marks.filter(Boolean) };
}

/** Куски резки трубок документа: «ТУТ 4/2мм, белая — 15 мм» с нормой строки (штук на партию) → штук на изделие. */
function cutPieces(operations: Row[], batch: number): Array<{ name: string; len: string; count: number }> {
  return operations.filter((op) => str(op.type) === "cutTut").flatMap((op) => list(op.result).flatMap((row) => {
    const found = str(row.name).trim().match(/^(.+?)\s+—\s+(\d+(?:[.,]\d+)?)\s*мм$/), count = numOf(row.norm);
    return found && count > 0 ? [{ name: found[1].trim(), len: found[2], count: batch > 0 ? Math.round((count / batch) * 100) / 100 : count }] : [];
  }));
}

const markRows = (operations: Row[]): Row[] => operations.flatMap((op) => [...list(obj(op.fields).marks), ...list(obj(op.fields).markPlaces)]);
const labelMarks = (label: string): string[] => {
  const tail = label.includes(" — ") ? label.slice(label.lastIndexOf(" — ") + 3) : label;
  return [...tail.matchAll(/«([^»]+)»/g)].map((match) => match[1]);
};

/** Что документ знает про надевание и усадку трубок и меток в этой операции (`insTut` / `heatTut`); другая операция — null. */
export function tubeFacts(document: Row | null | undefined, operation: Row, batch = 0): TubeFacts | null {
  const type = str(operation.type);
  if (type !== "insTut" && type !== "heatTut") return null;
  const operations: Row[] = list(document?.operations).map((op, index): Row => ({ ...op, position: Number(op.position) || index + 1 }));
  const at = Number(operation.position) || 0, source = etkConfigOp(document), own = source(operation);
  const blocks = list(obj(document?.route).blocks).concat(list(obj(obj(document?.build_config).route).blocks));
  const block = blocks.find((item) => (Array.isArray(item.ops) ? item.ops as unknown[] : []).map(Number).includes(at));
  const blockOps = operations.filter((op) => (block ? (block.ops as unknown[]).map(Number).includes(Number(op.position)) : false));
  const textOf = (op: Row) => `${str(source(op).label)} ${str(op.side)}`;
  const markish = (op: Row) => !!source(op).markTube || list(obj(op.fields).markPlaces).length > 0 || /маркир/i.test(textOf(op));
  // Усадка берёт то, что надевали раньше: ближайшая надевающая операция того же вида (метка / трубка) в этом ПФ.
  const partner = type === "insTut" ? operation
    : [...(blockOps.length ? blockOps : operations)].reverse().find((op) => str(op.type) === "insTut" && Number(op.position) < at && markish(op) === markish(operation)) ?? operation;
  const label = `${str(own.label)} ${str(operation.side)}`, partnerLabel = textOf(partner);
  const mine = inputs(partner), mineSelf = partner === operation ? mine : inputs(operation);
  const mark = markish(operation) || markish(partner);
  const spliceBlock = blockOps.find((op) => str(op.type) === "splice");
  const target: TubeTarget = mark ? "mark"
    : /сросто?к/i.test(`${label} ${partnerLabel}`) || list(partner.semis).some((row) => /опрессован/i.test(str(row.name))) || (/Spl/.test(str(own.opKey)) && !!spliceBlock) ? "splice"
      : source(operation).harness || source(partner).harness || /на жгут/i.test(`${label} ${partnerLabel}`) ? "harness"
        : /на провод|под пайку/i.test(`${label} ${partnerLabel}`) && type === "insTut" ? "wire"
          : type === "heatTut" && blockOps.some((op) => /^(solderConn|insTerm|prsTerm)$/.test(str(op.type))) ? "connector" : /на провод/i.test(`${label} ${partnerLabel}`) ? "wire" : "";
  let targetName = "";
  if (target === "splice") targetName = label.match(/сросто?к\S*\s+[^—\s][^—]*?(?=\s+—|\s*$)/i)?.[0].trim() ?? "";
  if (target === "connector") {
    const conn = blockOps.find((op) => /^(solderConn|insTerm)$/.test(str(op.type)));
    targetName = str(conn?.connector_article).trim() || str(list(conn?.components)[0]?.art).trim();
  }
  // Провода: входы операции (или её надевающей пары) → операции ПФ → провода самой операции.
  let wires = merge(partner === operation ? mine.wires : [...mine.wires, ...mineSelf.wires]);
  if (!wires.length && target === "splice" && spliceBlock) wires = merge(inputs(spliceBlock).wires);
  if (!wires.length) wires = merge(blockOps.flatMap((op) => list(obj(op.fields).wires)).map((wire) => ({ name: str(wire.art || wire.name).trim(), color: etkWireColor(str(wire.art || wire.name)), count: 1 })).filter((wire) => wire.name));
  if (!wires.length) wires = merge(list(obj(operation.fields).wires).map((wire) => ({ name: str(wire.art || wire.name).trim(), color: etkWireColor(str(wire.art || wire.name)), count: 1 })).filter((wire) => wire.name));
  // Трубки: куски из резки ПФ — по виду и числу на изделие; длина берётся, только когда кусок с таким числом один.
  const pieces = cutPieces(operations, batch > 0 ? batch : 0);
  const materials = [...list(obj(operation.fields).shrinkMaterials), ...list(obj(partner.fields).shrinkMaterials)].map((row) => str(row.name || row.article).trim()).filter(Boolean);
  const tubes: FactTube[] = [];
  if (!mark) {
    const wanted = mine.tubes.length ? mine.tubes : (() => {
      const count = numOf(own.tutCount) || numOf(`${str(own.label)} ${str(source(partner).label)}`.match(/—\s*(\d+)\s*шт/)?.[1]);
      const name = str(own.tutName || own.tutArt || source(partner).tutName || source(partner).tutArt).trim() || materials[0] || str(list(operation.components)[0]?.art).trim();
      return name ? [[name, count] as [string, number]] : [];
    })();
    wanted.forEach(([short, count]) => {
      const same = pieces.filter((piece) => tubeKey(piece.name).startsWith(tubeKey(short)) || tubeKey(short).startsWith(tubeKey(piece.name)));
      const full = materials.find((name) => tubeKey(name).startsWith(tubeKey(short)) || tubeKey(short).startsWith(tubeKey(name))) ?? (same.length ? same[0].name : short);
      const exact = count > 0 ? same.filter((piece) => piece.count === count) : same;
      const lens = new Set(exact.map((piece) => piece.len));
      const mono = new Set(same.map((piece) => piece.len)).size === 1 ? same[0]?.len ?? "" : "";
      tubes.push({ name: full, count, len: lens.size === 1 ? [...lens][0] : mono });
    });
  }
  // Метки: надписи из входов, строк меток операции и метки генератора; материал, место и длину берёт строка печати метки.
  const marks: FactMark[] = [];
  if (mark) {
    const own2 = list(obj(partner.fields).markPlaces).length ? list(obj(partner.fields).markPlaces) : list(obj(partner.fields).marks);
    const texts = [...mine.marks, ...mineSelf.marks, ...own2.map((row) => str(row.text).trim()), ...labelMarks(str(own.label)), ...labelMarks(str(source(partner).label))].filter(Boolean);
    const rows = markRows(operations);
    [...new Set(texts)].forEach((text) => {
      const row = rows.find((candidate) => str(candidate.text).trim() === text) ?? {};
      marks.push({ text, material: str(row.material).trim(), place: str(row.place).trim(), length: str(row.length).trim() });
    });
  }
  return { on: type === "insTut", target, targetName, wires, tubes, marks };
}

/** Что документ знает про сросток (`splice`): метка строки генератора («Сростки X10, X9 опрессовкой гильзой — 2 шт по 3, 4 провода»),
 *  провода из «принимает», гильза из «Комплектующих»; какие именно провода в каком сростке, карта не хранит — только их число. */
export function spliceFacts(document: Row | null | undefined, operation: Row): SpliceFacts | null {
  if (str(operation.type) !== "splice") return null;
  const own = etkConfigOp(document)(operation), label = str(own.label);
  const head = label.match(/^Сросто?к\S*\s+(.+?)\s+(?:опрессовк|сварк|пайк|—)/i)?.[1] ?? "";
  const names = head.split(/,\s*/).map((name) => name.trim()).filter(Boolean);
  const per = label.match(/по\s+([\d,\s]+?)\s+провод/i)?.[1].split(",").map((n) => Number(n.trim())).filter((n) => n > 0) ?? [];
  const units = numOf(own.units) || names.length || 1;
  const counts = per.length === 1 ? Array.from({ length: units }, () => per[0]) : per;
  const read = inputs(operation);
  const others = list(operation.semis).map((row) => str(row.name).trim()).filter((name) => /^ветвь/i.test(name)).map((name) => name.replace(/\s+—\s+\d+\s*шт$/, ""));
  const part = list(operation.components).find((row) => !/ТТК|ТУТ|трубк|термоус/i.test(`${str(row.art)} ${str(row.name)}`));
  const sleeve = str(list(own.sleeves)[0]?.art || list(own.sleeves)[0]?.name).trim() || str(part?.art || part?.name).trim();
  return { names, counts, wires: merge(read.wires), others, sleeve, method: str(own.method).trim() };
}

/** Что документ знает про рукав (`insWrap`): название и длина — из строки «принимает» («Трубка … чёрная 300 мм — 1 шт») или резки ПФ, вид — из строки
 *  генератора либо из слов названия; провода — этой ветви: операции ПФ раньше этой (провода монтажа и пайки, входы «принимает»). */
export function wrapFacts(document: Row | null | undefined, operation: Row, batch = 0): WrapFacts | null {
  if (str(operation.type) !== "insWrap") return null;
  const operations: Row[] = list(document?.operations).map((op, index): Row => ({ ...op, position: Number(op.position) || index + 1 }));
  const at = Number(operation.position) || 0, own = etkConfigOp(document)(operation);
  const blocks = list(obj(document?.route).blocks).concat(list(obj(obj(document?.build_config).route).blocks));
  const block = blocks.find((item) => (Array.isArray(item.ops) ? item.ops as unknown[] : []).map(Number).includes(at));
  const before = operations.filter((op) => block && (block.ops as unknown[]).map(Number).includes(Number(op.position)) && Number(op.position) < at);
  const sleeveRow = list(operation.semis).map((row) => str(row.name).trim()).find((name) => item(name) && /^(трубк|гофр|опл[её]тк)/i.test(name) && !STATE.test(name) && !isMark(name));
  const fromRow = sleeveRow ? item(sleeveRow)![0] : "";
  const material0 = str(own.wrapName || own.wrapArt).trim() || str(list(operation.components)[0]?.art || list(operation.components)[0]?.name).trim() || fromRow;
  // Строка «принимает» несёт длину за названием («… чёрная 300 мм»): отличить её от размера в самом названии («Оплётка 8 мм») можно
  // только по резке ПФ — кусок «название — длина мм», чьи название и длина дают эту строку; нет такого куска — длина только из `wrapLen`.
  const pieces = cutPieces(operations, batch), key = tubeKey(material0);
  const piece = pieces.find((row) => tubeKey(`${row.name} ${row.len}`) === key)
    ?? (pieces.filter((row) => key.startsWith(tubeKey(row.name)) || tubeKey(row.name).startsWith(key)).length === 1 ? pieces.find((row) => key.startsWith(tubeKey(row.name)) || tubeKey(row.name).startsWith(key)) : undefined);
  const material = piece ? piece.name : material0;
  const length = str(own.wrapLen).trim() || piece?.len || "";
  const named = str(own.wrapKind);
  const kind = named === "braid" || named === "tube" || named === "corrugated" ? named : /опл[её]тк/i.test(material) ? "braid" : /гофр/i.test(material) ? "corrugated" : /трубк|кембр|ПВХ/i.test(material) ? "tube" : "";
  let wires = merge(before.flatMap((op) => list(obj(op.fields).wires)).map((wire) => ({ name: str(wire.art || wire.name).trim(), color: etkWireColor(str(wire.art || wire.name)), count: 1 })).filter((wire) => wire.name));
  if (!wires.length) wires = merge([...before, operation].flatMap((op) => inputs(op).wires));
  const connector = str(operation.connector).match(/^X\d+/i)?.[0] ?? "";
  return { kind, material, length, wires, connector };
}

export function etkFigFacts(document: Row | null | undefined, operation: Row, batch = 0): FigFacts {
  const tube = tubeFacts(document, operation, batch), splice = spliceFacts(document, operation), wrap = wrapFacts(document, operation, batch);
  return { ...(tube ? { tube } : {}), ...(splice ? { splice } : {}), ...(wrap ? { wrap } : {}) };
}
