import { describe, expect, it } from "vitest";
import type { CoaxCardChoice } from "./api";
import { coaxCardChoice, coaxCardLabel, coaxCardOptions, matchCoaxCard, vswrBandsLabel, vswrBandsProblem } from "./coaxCableCard";

const card = (name: string, extra: Partial<CoaxCardChoice> = {}): CoaxCardChoice => ({
  name, maker: "", article: "", type: name, full_name: "", min_operating_mhz: null, max_operating_ghz: null, aliases: [], urls: [], ...extra,
});
const CARDS: CoaxCardChoice[] = [
  card("RG-58"),
  card("RG-58 C/U", { maker: "Baltic Signal", article: "BS1889", type: "RG-58", max_operating_ghz: 3, aliases: ["1893", "BS1889"],
    urls: ["https://gsm-repiteri.ru/prodazha/cable/kabel-rg-58-c-u-chernyy", "https://baltic-signal.ru/catalog/accessories/kabel/vch-cable-rg-58u/"] }),
  card("RG-58 A/U Baltic Signal BS1872", { maker: "Baltic Signal", article: "BS1872", type: "RG-58", aliases: ["RG-58 A/U", "0448"] }),
  card("5D-FB"),
  card("5D-FB CCA PVC Baltic Signal BS1896", { maker: "Baltic Signal", article: "BS1896", type: "5D-FB",
    urls: ["https://gsm-repiteri.ru/prodazha/cable/kabel-5d-fb-pvc-chernyy"] }),
];

describe("Кабель по изготовителю", () => {
  it("предвыбирает карточку по ссылке поставщика из расчёта, затем по артикулу состава", () => {
    // 447К.9: «5D-FB» со ссылкой на ГСМ Репитеры арт. 0090 (метка utm) — это Baltic Signal BS1896
    expect(matchCoaxCard(CARDS, { art: "5D-FB", link: "https://gsm-repiteri.ru/prodazha/cable/kabel-5d-fb-pvc-chernyy?utm_medium=cpc" })?.article).toBe("BS1896");
    // 831К.: «RG58C/U» — имя карточки «RG-58 C/U» (Baltic Signal BS1889)
    expect(matchCoaxCard(CARDS, { art: "RG58C/U" })?.article).toBe("BS1889");
    expect(matchCoaxCard(CARDS, { art: "RG58 A/U" })?.article).toBe("BS1872");
    expect(matchCoaxCard(CARDS, { art: "5D-FB" })?.name).toBe("5D-FB");
    expect(matchCoaxCard(CARDS, { art: "LMR-100" })).toBeNull();
  });

  it("выбор технолога главнее предвыбора, пропавшая карточка — снова по составу", () => {
    expect(coaxCardChoice(CARDS, "RG-58", { art: "RG58C/U" })).toBe("RG-58");
    expect(coaxCardChoice(CARDS, "Нет такой", { art: "RG58C/U" })).toBe("RG-58 C/U");
    expect(coaxCardChoice(CARDS, undefined, { art: "LMR-100" })).toBe("");
  });

  it("варианты — тип кабеля и его изготовители, тип первым", () => {
    expect(coaxCardOptions(CARDS, { art: "RG58C/U" }).map((item) => item.name)).toEqual(["RG-58", "RG-58 A/U Baltic Signal BS1872", "RG-58 C/U"]);
    expect(coaxCardOptions(CARDS, { art: "LMR-100" })).toEqual([]);
    expect(coaxCardLabel(CARDS[1])).toBe("RG-58 C/U — Baltic Signal BS1889, до 3 ГГц");
    expect(coaxCardLabel(CARDS[0])).toBe("RG-58 — тип, без изготовителя");
  });

  it("КСВН по полосам показывается ступенями, как их читает норма; ошибочная ступень — предупреждение", () => {
    expect(vswrBandsLabel('[{"to_ghz": 3, "vswr": 1.09}, {"to_ghz": 1, "vswr": 1.07}]')).toBe("≤1,07 до 1 ГГц; ≤1,09 до 3 ГГц");
    expect(vswrBandsProblem('[{"to_ghz": 3, "vswr": 1.09}]')).toBe("");
    expect(vswrBandsLabel("≤1,3")).toBe("");
    expect(vswrBandsProblem("≤1,3")).toMatch(/не JSON/);
    // a bad step is skipped, as the norm does, and named in the warning
    const mixed = '[{"to_ghz": 1, "vswr": 0.9}, {"to_ghz": 6, "vswr": 1.22}]';
    expect(vswrBandsLabel(mixed)).toBe("≤1,22 до 6 ГГц");
    expect(vswrBandsProblem(mixed)).toBe("ступень 1: частота > 0 и КСВН ≥ 1");
    expect(vswrBandsLabel("")).toBe("");
    expect(vswrBandsProblem("")).toBe("");
  });
});
