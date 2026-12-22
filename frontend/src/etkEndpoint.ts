// Разъём операции в таблице соединений документа ЭТК (`connections`, etk_builder._connections): какой ФИЗИЧЕСКИЙ разъём
// монтирует или паяет операция, его обозначение по КД («X1») и имена концов на другой стороне провода. Читает документ как есть:
// сборщик ничего нового не пишет, выпущенные карты не перевыпускаются.
//
// Как операция называет свой разъём (по порядку):
//  1. `fields.epId` — сложная сборка с физической схемой: концы связей несут тот же `epId` («a1», «b1», «e2»);
//  2. ключ конца генератора в `opKey` («insTermA1», «solderConnB12», «prsTermA2», «housingA1») или в `operation_key`
//     («…::op:insTermA1::A») — концы связей несут его строкой «А1» / «В12» (кириллица; латиница читается так же);
//  3. только артикул колодки и сторона (старые документы) — однозначно, лишь когда в связях с этим артикулом один разъём;
//     несколько — «не определён», и экран показывает концы каждого разъёма со своим именем, а не слитый список.
import { etkConnectorShown, etkEndKeyName, etkEndLetter } from "./etkEndLetter";

type Row = Record<string, unknown>;
const obj = (value: unknown): Row => (value && typeof value === "object" && !Array.isArray(value) ? value as Row : {});
const list = (value: unknown): Row[] => (Array.isArray(value) ? value.filter((item) => item && typeof item === "object") as Row[] : []);
const str = (value: unknown) => (value == null ? "" : String(value));

/** Служебный текст сборщика в поле `connector`: перечень концов «провод 1, жила 1, конец А; …; всего концов: 48» и хвост «· № 21d6…». */
const SERVICE = /всего концов|провод\s+\d+,\s*жила\s+\d+/i;
const HASH_TAIL = /\s*·\s*№\s*[0-9a-f]{8,}\s*$/i;

/** Поле `connector` операции, когда это имя разъёма или места («X1», «разделка»): хвост «· № 5ca1…», перечень концов сборщика и
 *  голый номер — не имя (пусто). Буква конца — документа операции (etkConnectorShown); ключ операции строят из самого поля. */
export function etkConnectorText(operation: Row): string {
  const text = str(operation.connector).trim().replace(HASH_TAIL, "").trim();
  return !text || /^\d+$/.test(text) || SERVICE.test(text) ? "" : etkConnectorShown(operation, text);
}

/** Ключ конца генератора «А1» / «В12» из строки «А1», «A1», «b3»; не ключ (сторона «A», пусто, объект) — "". */
export function etkEndKey(value: unknown): string {
  if (typeof value !== "string") return "";
  const match = /^([AАBВ])(\d+)$/i.exec(value.trim());
  return match ? `${/^[aа]$/i.test(match[1]) ? "А" : "В"}${match[2]}` : "";
}

const KEY_OP = /^(?:insTerm|solderConn|prsTerm|housing)([AB])(\d+)$/;
const KEY_IN_OPERATION_KEY = /::op:(?:insTerm|solderConn|prsTerm|housing)([AB])(\d+)::/;

/** Ключ конца, к которому генератор привязал операцию (`opKey`, иначе `operation_key`); нет — "". */
export function etkOperationEndKey(operation: Row): string {
  const match = KEY_OP.exec(str(operation.opKey).trim()) ?? KEY_IN_OPERATION_KEY.exec(str(operation.operation_key));
  return match ? `${match[1] === "A" ? "А" : "В"}${match[2]}` : "";
}

/** Опознавательный знак разъёма у конца связи: ключ генератора «В1» или `epId` физической схемы; нет — "". */
function endIdentity(end: Row): string {
  return etkEndKey(end.end) || str(end.epId).trim();
}

/** Одинаковые колодки документа: артикул → (опознавательный знак разъёма → как его назвать без обозначения). */
export type EtkTwins = ReadonlyMap<string, ReadonlyMap<string, string>>;

/** Имя конца связи на листе: обозначение по КД с гнездом («X5:1»); без обозначения — артикул, а у артикула из `twins` (он стоит
 *  на нескольких разъёмах документа) ещё и место («SHR-04 (сторона В):1», при двух на одной стороне — «(В2)»): одинаковые
 *  колодки не читаются одной. Корпус, свободный конец — словом; сросток — его именем строкой (у физической схемы `end` —
 *  объект, тогда обозначение сростка). */
export function etkEndName(end: Row, twins: EtkTwins = new Map(), source?: unknown): string {
  if (end.case === true) return "корпус";
  const kind = str(end.kind);
  if (kind === "free") return "свободный конец";
  if (kind === "splice") return (typeof end.end === "string" ? end.end.trim() : "") || str(end.label).trim() || (str(end.spliceId).trim() ? `сросток ${str(end.spliceId).trim()}` : "сросток");
  const pin = str(end.pin).trim();
  const label = str(end.label).trim();
  const key = etkEndKey(end.end);
  const conn = str(end.conn).trim();
  const where = twins.get(conn)?.get(endIdentity(end)) ?? "";
  // Ключ генератора без обозначения — имя буквой документа (`source`, etkEndKeyName); сам ключ не меняется.
  const name = label || (conn ? `${conn}${where ? ` (${where})` : ""}` : etkEndKeyName(source, key) || (typeof end.end === "string" ? end.end.trim() : ""));
  return `${name}${pin ? `:${pin}` : ""}`;
}

/** Артикулы, что стоят в связях документа на нескольких разъёмах, и как назвать каждый такой разъём: сторона, если он на ней
 *  один («сторона В»), иначе ключ генератора («В2»). Сторону и ключ разъёма физической схемы (`epId`) дают операции с тем же
 *  `fields.epId` (их `opKey`, иначе `side`); не узнать — без пометки, догадок нет. */
export function etkTwinArticles(document: Row | null | undefined): Map<string, Map<string, string>> {
  const keyOfEp = new Map<string, string>();
  list(obj(document).operations).forEach((operation) => {
    const epId = str(obj(operation.fields).epId).trim();
    if (!epId || keyOfEp.get(epId)) return;
    const side = str(operation.side).trim();
    keyOfEp.set(epId, etkOperationEndKey(operation) || (side === "A" ? "А" : side === "B" ? "В" : ""));
  });
  const seen = new Map<string, Map<string, string>>();
  list(obj(document).connections).flatMap((item) => [obj(item.from), obj(item.to)]).forEach((end) => {
    const conn = str(end.conn).trim(), id = endIdentity(end);
    if (!conn || !id) return;
    const key = etkEndKey(end.end) || keyOfEp.get(str(end.epId).trim()) || "";
    seen.set(conn, (seen.get(conn) ?? new Map()).set(id, key));
  });
  const out = new Map<string, Map<string, string>>();
  seen.forEach((ids, conn) => {
    if (ids.size < 2) return;
    const names = new Map<string, string>();
    ids.forEach((key, id) => {
      if (!key) return;
      const sameSide = [...ids.values()].filter((other) => other && other[0] === key[0]).length;
      // Ключ «А1/В1» — идентификатор генератора, не подпись: буква стороны — `etkEndLetter` документа.
      names.set(id, sameSide === 1 ? `сторона ${etkEndLetter(document, key[0] === "В" ? "B" : "A")}` : /\d/.test(key) ? etkEndKeyName(document, key) : "");
    });
    out.set(conn, names);
  });
  return out;
}

export type EtkEndpoint = {
  /** Артикул колодки операции. */
  article: string;
  /** Обозначение разъёма по КД («X1»), когда разъём определён и оно есть в связях. */
  label: string;
  /** Чем определён разъём: `epId`, ключ генератора, единственный разъём с этим артикулом; `none` — связей нет или не определён. */
  how: "epId" | "key" | "article" | "none";
  /** Конец связи — на разъёме этой операции (при `ambiguous` — на любом из разъёмов-кандидатов). */
  own: (end: Row) => boolean;
  /** Связи с артикулом колодки идут к нескольким разъёмам, а операция не говорит, к какому: догадок нет. */
  ambiguous: boolean;
  /** Имя разъёма-кандидата конца («X2»; без обозначения — ключ «А2» или артикул). */
  nameOf: (end: Row) => string;
};

/** Разъём операции среди концов таблицы соединений документа (см. шапку файла). */
export function etkOperationEndpoint(document: Row | null | undefined, operation: Row): EtkEndpoint {
  const article = str(operation.connector_article).trim(), side = str(operation.side).trim();
  const ends = list(obj(document).connections).flatMap((item) => [obj(item.from), obj(item.to)]);
  const ofArticle = (end: Row) => Boolean(article) && str(end.conn).trim() === article;
  const nameOf = (end: Row) => str(end.label).trim() || etkEndKeyName(document, etkEndKey(end.end)) || str(end.conn).trim();
  const labelOf = (mine: Row[]) => {
    const labels = new Set(mine.map((end) => str(end.label).trim()));
    return labels.size === 1 ? [...labels][0] : "";
  };
  const epId = str(obj(operation.fields).epId).trim(), key = etkOperationEndKey(operation);
  const tries: Array<[EtkEndpoint["how"], (end: Row) => boolean]> = [];
  if (epId) tries.push(["epId", (end) => str(end.epId).trim() === epId]);
  if (key) tries.push(["key", (end) => etkEndKey(end.end) === key && (!article || !str(end.conn).trim() || ofArticle(end))]);
  for (const [how, own] of tries) {
    const mine = ends.filter(own);
    if (mine.length) return { article, label: labelOf(mine), how, own, ambiguous: false, nameOf };
  }
  // Своего конца в таблице нет (сборщик не пишет туда провода с контактом на одном разъёме и операции, правленные вручную):
  // конец с ДРУГИМ ключом или `epId` — чужой разъём, даже если артикул тот же; кандидаты — только концы без опознавательного
  // знака (старые документы). Ложный адрес хуже пустого: нет кандидата — пусто, концы дадут `fields.links` операции.
  const identified = Boolean(epId || key);
  // Старый документ: только артикул и сторона. Сторону сверяют по самому концу — «A» / «B» или первая буква ключа «А1».
  const letter = side === "A" ? "А" : side === "B" ? "В" : "";
  const sideOk = (end: Row) => {
    const raw = typeof end.end === "string" ? end.end.trim() : "";
    if (/^[AB]$/.test(raw)) return !side || raw === side;
    const own = etkEndKey(raw);
    return !own || !letter || own[0] === letter;
  };
  const own = (end: Row) => ofArticle(end) && sideOk(end) && !(identified && endIdentity(end));
  const mine = ends.filter(own);
  const identity = (end: Row) => str(end.epId).trim() || etkEndKey(end.end) || str(end.label).trim();
  const ambiguous = new Set(mine.map(identity)).size > 1;
  return { article, label: ambiguous ? "" : labelOf(mine), how: mine.length && !ambiguous ? "article" : "none", own, ambiguous, nameOf };
}

/** Имя разъёма операции для заголовков («Присоединения X9 — 2РМТ42…», рисунок): обозначение по КД и артикул колодки; без
 *  обозначения — имя из операции или артикул. Служебный текст сборщика сюда не попадает. */
export function etkConnectorName(document: Row | null | undefined, operation: Row): string {
  const label = etkOperationEndpoint(document, operation).label;
  const own = etkConnectorText(operation), article = str(operation.connector_article).trim();
  const parts = [label, article || own].filter(Boolean);
  return parts.filter((part, at) => parts.findIndex((other) => other.toLowerCase() === part.toLowerCase()) === at).join(" — ");
}
