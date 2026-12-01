import type { CoaxCardChoice } from "./api";

/** «Кабель по изготовителю» коакс-сборки (владелец 01.12.2026: «надо учесть, чтобы выбирать какой провод»).
 *  Технолог выбирает карточку кабеля — изготовителя с артикулом («RG-58 C/U», Baltic Signal BS1889) или карточку типа
 *  («RG-58», запасной вариант). Предвыбор — карточка, которую называет строка состава: ссылка поставщика из расчёта
 *  (страница ГСМ Репитеры арт. 0090 → Baltic Signal BS1896), иначе её артикул или название — одно из имён карточки.
 *  Выбор уходит в build_config.coax.cableCard; по нему норма КСВН берёт затухание и рабочую частоту. */

export type BomCable = { art?: string; name?: string; link?: string } | null;

/** Ключ генератора: без регистра, пробелов и дефисов («RG-58 C/U» = «RG58C/U»). */
export const coaxCardKey = (value: string | undefined) => String(value || "").toLowerCase().replace(/[\s-]/g, "");

/** Ссылка без протокола, www, метки ?utm… и последнего «/» — страница поставщика из расчёта и из файла поставщиков. */
export function pageKey(url: string | undefined): string {
  const text = String(url || "").trim().toLowerCase();
  if (!/^https?:\/\//.test(text)) return "";
  return text.replace(/^https?:\/\/(www\.)?/, "").replace(/[?#].*$/, "").replace(/\/+$/, "");
}

/** Карточка, которую называет строка состава: сначала по ссылке поставщика, затем по артикулу и названию. */
export function matchCoaxCard(cards: CoaxCardChoice[], cable: BomCable): CoaxCardChoice | null {
  if (!cable) return null;
  const page = pageKey(cable.link);
  const byPage = page ? cards.find((card) => card.urls.some((url) => pageKey(url) === page)) : undefined;
  if (byPage) return byPage;
  for (const name of [cable.art, cable.name]) {
    const key = coaxCardKey(name);
    if (!key) continue;
    const found = cards.find((card) => coaxCardKey(card.name) === key) ?? cards.find((card) => card.aliases.some((alias) => coaxCardKey(alias) === key));
    if (found) return found;
  }
  return null;
}

/** Выбор технолога: его карточка, если она есть в базе, иначе предвыбор по составу; нет ни того, ни другого — "". */
export function coaxCardChoice(cards: CoaxCardChoice[], chosen: string | undefined, cable: BomCable): string {
  const own = chosen ? cards.find((card) => coaxCardKey(card.name) === coaxCardKey(chosen)) : undefined;
  return own?.name ?? matchCoaxCard(cards, cable)?.name ?? "";
}

/** Карточки, из которых выбирают: тип кабеля состава и все карточки изготовителей этого типа (тип — первым). */
export function coaxCardOptions(cards: CoaxCardChoice[], cable: BomCable, chosen?: string): CoaxCardChoice[] {
  const current = cards.find((card) => coaxCardKey(card.name) === coaxCardKey(coaxCardChoice(cards, chosen, cable)));
  if (!current) return [];
  const same = cards.filter((card) => card.type === current.type);
  return [...same.filter((card) => !card.maker), ...same.filter((card) => card.maker).sort((a, b) => a.name.localeCompare(b.name, "ru"))];
}

/** «КСВН по полосам» разъёма для человека: '[{"to_ghz":1,"vswr":1.07},{"to_ghz":3,"vswr":1.09}]' → «≤1,07 до 1 ГГц;
 *  ≤1,09 до 3 ГГц»; нечитаемая ячейка — "" (как `coax_vswr_bands.bands_label`). */
export function vswrBandsLabel(cell: string | undefined): string {
  let steps: unknown;
  try { steps = JSON.parse(String(cell || "").trim() || "[]"); } catch { return ""; }
  if (!Array.isArray(steps)) return "";
  const rows = steps.map((step) => [Number((step as { to_ghz?: unknown })?.to_ghz), Number((step as { vswr?: unknown })?.vswr)]);
  if (rows.some(([to, vswr]) => !(to > 0) || !(vswr >= 1))) return "";
  const shown = (value: number) => String(Math.round(value * 1000) / 1000).replace(".", ",");
  return rows.sort((a, b) => a[0] - b[0]).map(([to, vswr]) => `≤${shown(vswr)} до ${shown(to)} ГГц`).join("; ");
}

/** Подпись варианта: «RG-58 C/U — Baltic Signal BS1889, до 3 ГГц»; карточка типа — «RG-58 — тип, без изготовителя». */
export function coaxCardLabel(card: CoaxCardChoice): string {
  const rated = card.max_operating_ghz !== null ? `, до ${String(card.max_operating_ghz).replace(".", ",")} ГГц` : "";
  return card.maker ? `${card.name} — ${card.maker} ${card.article}${rated}` : `${card.name} — тип, без изготовителя${rated}`;
}
