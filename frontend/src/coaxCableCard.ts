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

/** Ступени «КСВН по полосам» так, как их читает норма (backend `coax_vswr.vswr_bands`, один разборщик): нечитаемая
 *  ступень пропускается, у одной границы — больший КСВН. */
export function vswrBandsSteps(cell: string | undefined): Array<[number, number]> {
  let steps: unknown;
  try { steps = JSON.parse(String(cell || "").trim() || "[]"); } catch { return []; }
  if (!Array.isArray(steps)) return [];
  const byTop = new Map<number, number>();
  for (const step of steps) {
    const to = Number(String((step as { to_ghz?: unknown })?.to_ghz ?? "").replace(",", "."));
    const vswr = Number(String((step as { vswr?: unknown })?.vswr ?? "").replace(",", "."));
    if (to > 0 && vswr >= 1) byTop.set(to, Math.max(vswr, byTop.get(to) ?? vswr));
  }
  return [...byTop.entries()].sort((a, b) => a[0] - b[0]);
}

/** «КСВН по полосам» для человека: «≤1,07 до 1 ГГц; ≤1,09 до 3 ГГц»; нечитаемая ячейка — "". */
export function vswrBandsLabel(cell: string | undefined): string {
  const shown = (value: number) => String(Math.round(value * 1000) / 1000).replace(".", ",");
  return vswrBandsSteps(cell).map(([to, vswr]) => `≤${shown(vswr)} до ${shown(to)} ГГц`).join("; ");
}

/** Предупреждение редактора: ступень, которую норма пропустит (как backend `coax_vswr_bands.bands_problem`); "" — всё
 *  читается или ячейка пуста. */
export function vswrBandsProblem(cell: string | undefined): string {
  const text = String(cell || "").trim();
  if (!text) return "";
  let steps: unknown;
  try { steps = JSON.parse(text); } catch { return "не JSON: нужен список ступеней [{\"to_ghz\": …, \"vswr\": …}]"; }
  if (!Array.isArray(steps)) return "нужен список ступеней [{\"to_ghz\": …, \"vswr\": …}]";
  const tops: number[] = [];
  for (const [index, step] of steps.entries()) {
    const to = Number((step as { to_ghz?: unknown })?.to_ghz), vswr = Number((step as { vswr?: unknown })?.vswr);
    if (!Number.isFinite(to) || !Number.isFinite(vswr)) return `ступень ${index + 1}: нужны to_ghz и vswr числами`;
    if (!(to > 0) || !(vswr >= 1)) return `ступень ${index + 1}: частота > 0 и КСВН ≥ 1`;
    if (tops.includes(to)) return `ступень ${index + 1}: граница ${String(to).replace(".", ",")} ГГц повторяется`;
    tops.push(to);
  }
  return "";
}

/** Подпись варианта: «RG-58 C/U — Baltic Signal BS1889, до 3 ГГц»; карточка типа — «RG-58 — тип, без изготовителя». */
export function coaxCardLabel(card: CoaxCardChoice): string {
  const rated = card.max_operating_ghz !== null ? `, до ${String(card.max_operating_ghz).replace(".", ",")} ГГц` : "";
  return card.maker ? `${card.name} — ${card.maker} ${card.article}${rated}` : `${card.name} — тип, без изготовителя${rated}`;
}
