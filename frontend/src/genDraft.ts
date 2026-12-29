import type { ManualState } from "./manualLogic";
import { restoreCoaxState, type GenState, type PhysicalTopology } from "./tcGenLogic";

/*
 * Черновик формы генератора — что лежит в браузере и на сервере (useGeneratorDraft).
 *
 * Поля может не быть в черновике по двум причинам. Черновик старее поля — тогда его берут из засева карты. Или поля не было и в самой форме: «сам», «не
 * выбрано», «длина набрана руками» форма пишет тем, что поле убирает. Черновик их не различал: «Ветви — на стороне: сам» с другого компьютера открывались
 * стороной выданной карты, и рукав молча переезжал. Поэтому черновик называет поля, которых в форме нет (`unset`), и засев их не дополняет.
 */
export type GenDraft = {
  S: GenState; manual: ManualState; terEdits: Record<string, Record<string, string>>; coaxAdd: Record<string, Record<string, string>>;
  complexTopology: PhysicalTopology | undefined; accepted: Record<string, string>;
};

type Optional<T> = { [K in keyof T]-?: object extends Pick<T, K> ? K : never }[keyof T];
/** Необязательные поля формы. Список полный по типу: новое поле, не вписанное сюда, не соберётся — иначе его «нет» снова дополнял бы засев. */
const FORM: Record<Optional<GenState>, true> = {
  genRules: true, endLetters: true, compMarks: true, topology: true, rework: true, otkMode: true, otkEvery: true, branches: true, splices: true, tails: true, note: true, colorHex: true,
  coaxLenFrom: true, wireMarks: true, markPrint: true, tailTin: true, tailLug: true, lace: true, branchSide: true, pot: true, jacketShrink: true,
};
const COAX: Record<Optional<GenState["coax"]>, true> = {
  fakraCutStrip: true, fakraTwoEnds: true, lengthBasis: true, finishedLength: true, lPlusA: true, lPlusB: true, finishedLengthFrom: true, markMaterial: true, markProtect: true, marks: true, connColor: true,
  cables: true, shieldB: true, vswrMode: true, vswrEvery: true, vswrReason: true, vswrCust: true, serialMark: true, serialProduct: true, labelProfile: true, markTubeLen: true, vswrPassport: true,
  cableCard: true,
};
const MANUAL: Record<Optional<ManualState>, true> = { extra: true, kdDropped: true, kdVersion: true };
/** Черновик до `unset`: чего в нём нет, берётся из засева, как и бралось, — кроме полей, которых в нём нет не по возрасту. */
const GONE_THEN = [
  // Эти форма убирает сама. Нет их в черновике — не было и в форме: черновик поверх карты, у которой они есть, набран уже с ними.
  "S.branchSide", "S.topology", "S.coaxLenFrom", "S.jacketShrink", "coax.labelProfile", "manual.extra", "manual.kdDropped", "manual.kdVersion",
  // Номер на изделии форма карты без снимка тогда теряла, черновик набирали без него; засев теперь его знает.
  "coax.serialMark", "coax.serialProduct", "coax.markTubeLen",
];

type Row = Record<string, unknown>;
const isRow = (value: unknown): value is Row => !!value && typeof value === "object" && !Array.isArray(value);
const absent = (part: string, value: object, fields: object) => Object.keys(fields).filter((key) => (value as Row)[key] === undefined).map((key) => `${part}.${key}`);

/** Черновик на запись: значения и список полей, которых в форме нет. */
export function writeDraft(value: GenDraft): GenDraft & { unset: string[] } {
  return { ...value, unset: [...absent("S", value.S, FORM), ...absent("coax", value.S.coax, COAX), ...absent("manual", value.manual, MANUAL)] };
}

/** Черновик из хранилища; чего он не знал — из засева карты `base`. Что убрали из записей целиком (правка терминала после «Записать в БД», снятое «принято как
 *  есть»), не возвращается. Негодный черновик проходит как есть: его отбросит проверка формы (draftUsable). */
export function readDraft(base: GenDraft, stored: unknown): GenDraft {
  if (!isRow(stored)) return stored as GenDraft;
  const { unset, ...own } = stored, gone = new Set(Array.isArray(unset) ? unset : GONE_THEN);
  const out: Row = { ...base, ...own };
  const drop = (part: string, value: Row, saved: Row): Row => Object.fromEntries(Object.entries(value).filter(([key]) => key in saved || !gone.has(`${part}.${key}`)));
  if (isRow(own.S)) {
    const S = drop("S", { ...base.S, ...own.S }, own.S), coax = own.S.coax;
    if (isRow(coax)) {
      const full = drop("coax", restoreCoaxState(base.S.coax, coax as Partial<GenState["coax"]>), coax);
      // «Почему КСВН не проверяется» — только у «Не проверять»: черновику с другим режимом причина карты не нужна.
      if (full.vswrMode !== "none" && !("vswrReason" in coax)) delete full.vswrReason;
      S.coax = full;
    }
    out.S = S;
  }
  if (isRow(own.manual)) out.manual = drop("manual", { ...base.manual, ...own.manual }, own.manual);
  return out as unknown as GenDraft;
}
