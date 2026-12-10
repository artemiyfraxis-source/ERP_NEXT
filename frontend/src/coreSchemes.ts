/* Цвета жил многожильного кабеля (владелец 10.12: «цвета многожильного провода не могу настроить»): типовые схемы
   расцветки, двухцветные жилы и чёрные жилы с номерами. Название жилы в карте:
   - один цвет палитры — «белый»;
   - двухцветная (основной цвет + полоса или кольцо) — «белый/синий»: первым основной, вторым полоса;
   - чёрная жила с номером — «чёрный №3» (номер напечатан на изоляции).
   «жёлто-зелёный» (PE) — своё имя палитры, как было. Старые карты хранили пару как «бело-синий» — рисуется так же
   (основной белый, полоса синяя), а текст показывается как записан: выданный документ без ревизии не меняется. */
import { EARTH, PALETTE, canonicalColor, customHex, splitPair } from "./wireColors";

/** Столбец «Многожильные кабели» в «База данных» (бэкенд `domain.CORE_COLORS_ORDER_FIELD`). */
export const CORE_COLORS_FIELD = "Цвета жил";

const NUMBERED = /^(.*?)\s*№\s*(\d{1,3})$/;
const fold = (text: string) => text.trim().toLowerCase().replace(/ё/g, "е");
const EARTH_PARTS = new Set(["жёлтый", "зелёный"]);

/** Разбор названия жилы: основной цвет, полоса, номер на изоляции. null — не цвет палитры. «зелёно-жёлтый» (так пишет
 *  ГОСТ) и «жёлтый/зелёный» — жила PE, а не пара. */
export function coreParts(text: string | null | undefined): { base: string; stripe: string | null; label: string | null } | null {
  const raw = String(text ?? "").trim();
  if (!raw) return null;
  const numbered = NUMBERED.exec(raw);
  const body = numbered ? numbered[1] : raw;
  const label = numbered ? String(Number(numbered[2])) : null;
  const name = canonicalColor(body);
  if (!name) return null;
  if (fold(name) === fold(EARTH)) return { base: EARTH, stripe: null, label };
  if (PALETTE.some((color) => color.name === name)) return { base: name, stripe: null, label };
  const pair = splitPair(name);
  if (!pair) return null;
  if (EARTH_PARTS.has(pair[0].name) && EARTH_PARTS.has(pair[1].name)) return { base: EARTH, stripe: null, label };
  return { base: pair[0].name, stripe: pair[1].name, label };
}

/** Цвет жилы можно нарисовать: название палитры (одно, пара, с номером) или свой цвет карты («болотный»). Опечатка
 *  («белй») — нет: такая жила считается без цвета. */
export const coreColorKnown = (text: string | null | undefined): boolean => !!coreParts(text) || (!!text && !!customHex(text));

/** Название двухцветной жилы — ОДНО место, где оно складывается (владелец выбирает между «белый/синий» и «бело-синий»;
 *  сменить — здесь). Применяется к жилам, которые задают сейчас; выданные карты показывают то, что в них записано. */
export const twoColorName = (base: string, stripe: string) => `${base}/${stripe}`;

/** Каноническое название жилы для новой записи: «белый/синий», «чёрный №3», «красный»; не цвет палитры — null. */
export function coreName(text: string | null | undefined): string | null {
  const parts = coreParts(text);
  if (!parts) return null;
  return `${parts.stripe ? twoColorName(parts.base, parts.stripe) : parts.base}${parts.label ? ` №${parts.label}` : ""}`;
}

/** Ячейка «Цвета жил» записи БД.ПРОВ: «белый, коричневый; белый/синий» → цвета по порядку жил. Повторы остаются
 *  (у чёрных с номерами и у схем с повтором цвета — свои жилы), незнакомое название — как набрано. */
export function parseCoreList(text: string | null | undefined): string[] {
  return String(text ?? "").split(/[,;\n]+/).map((piece) => piece.trim()).filter(Boolean).map((piece) => coreName(piece) ?? piece);
}

/** Цвета ×N по порядку стандарта, после конца списка — пусто (схему на столько жил стандарт не даёт). */
const take = (list: string[], n: number) => (n <= list.length ? list.slice(0, n) : null);

/* DIN 47100 (кабели связи и управления; отменён в 1998 г. без замены, производители — LAPP, HELUKABEL, igus — держат
   его как код расцветки). Порядок жил 1–44 по таблице igus «DIN 47100» (https://www.igus.eu/flexible-cable/wiki/din-47100,
   сверено 10.12.2026): 1 белый, 2 коричневый, 3 зелёный, 4 жёлтый, 5 серый, 6 розовый, 7 синий, 8 красный, 9 чёрный,
   10 фиолетовый, 11 серый/розовый, 12 красный/синий, 13 белый/зелёный … 44 красный/чёрный. Первый цвет — основной цвет
   изоляции, второй — напечатанное кольцо (полоса). Жилы 45+ — трёхцветные, их в схеме нет. */
export const DIN_47100: string[] = [
  "белый", "коричневый", "зелёный", "жёлтый", "серый", "розовый", "синий", "красный", "чёрный", "фиолетовый",
  "серый/розовый", "красный/синий", "белый/зелёный", "коричневый/зелёный", "белый/жёлтый", "жёлтый/коричневый",
  "белый/серый", "серый/коричневый", "белый/розовый", "розовый/коричневый", "белый/синий", "коричневый/синий",
  "белый/красный", "коричневый/красный", "белый/чёрный", "коричневый/чёрный", "серый/зелёный", "жёлтый/серый",
  "розовый/зелёный", "жёлтый/розовый", "зелёный/синий", "жёлтый/синий", "зелёный/красный", "жёлтый/красный",
  "зелёный/чёрный", "жёлтый/чёрный", "серый/синий", "розовый/синий", "серый/красный", "розовый/красный",
  "серый/чёрный", "розовый/чёрный", "синий/чёрный", "красный/чёрный",
];

/* ГОСТ 31947-2012 «Провода и кабели для электрических установок на номинальное напряжение до 450/750 В», п. 5.2.1.6,
   «предпочтительная схема расцветки» (сверено по тексту стандарта 10.12.2026). Схемы на 2 жилы и больше 5 жил стандарт
   не даёт — их здесь нет. Зелёно-жёлтая — только жила заземления (PE), синяя — только нулевая (N). */
const GOST_31947_PE: Record<number, string[]> = {
  3: [EARTH, "синий", "коричневый"],
  4: [EARTH, "коричневый", "чёрный", "серый"],
  5: [EARTH, "синий", "коричневый", "чёрный", "серый"],
};
const GOST_31947: Record<number, string[]> = {
  3: ["коричневый", "чёрный", "серый"],
  4: ["синий", "коричневый", "чёрный", "серый"],
  5: ["синий", "коричневый", "чёрный", "серый", "чёрный"],
};
/** Типовой порядок цеха (был единственным до 10.12). */
const SHOP: Record<number, string[]> = {
  2: ["красный", "чёрный"],
  3: ["красный", "чёрный", "белый"],
  4: ["красный", "чёрный", "белый", "зелёный"],
};

export type CoreScheme = { id: string; title: string; colors: (n: number) => string[] | null };

/** Типовые схемы окна «Цвета жил» — по порядку показа; схема, которой нет на N жил, в окне не показывается. */
export const CORE_SCHEMES: CoreScheme[] = [
  { id: "din47100", title: "DIN 47100", colors: (n) => take(DIN_47100, n) },
  { id: "numbered", title: "Чёрные с номерами", colors: (n) => (n >= 2 ? Array.from({ length: n }, (_, k) => `чёрный №${k + 1}`) : null) },
  { id: "red-black", title: "Красный / чёрный", colors: (n) => (n === 2 ? ["красный", "чёрный"] : null) },
  { id: "shop", title: "Типовой порядок цеха", colors: (n) => (n !== 2 ? SHOP[n] ?? null : null) },
  { id: "gost31947-pe", title: "ГОСТ 31947, с PE", colors: (n) => GOST_31947_PE[n] ?? null },
  { id: "gost31947", title: "ГОСТ 31947, без PE", colors: (n) => GOST_31947[n] ?? null },
];

/** Схемы, которые есть на `n` жил. */
export const schemesFor = (n: number) => CORE_SCHEMES.flatMap((scheme) => {
  const colors = scheme.colors(n);
  return colors ? [{ ...scheme, list: colors }] : [];
});

const same = (a: string, b: string) => (coreName(a) ?? a.trim().toLowerCase()) === (coreName(b) ?? b.trim().toLowerCase());

/** Какой схеме отвечают цвета жил (все заданы и совпадают по порядку); нет — null. */
export function schemeOf(colors: string[]): CoreScheme | null {
  if (!colors.length || colors.some((color) => !color)) return null;
  return CORE_SCHEMES.find((scheme) => {
    const list = scheme.colors(colors.length);
    return !!list && list.every((color, k) => same(color, colors[k]));
  }) ?? null;
}

/** Совпадают ли два списка цветов жил (пустые места — тоже). */
export const sameCores = (a: string[], b: string[]) => a.length === b.length && a.every((color, k) => (!color && !b[k]) || (!!color && !!b[k] && same(color, b[k])));
