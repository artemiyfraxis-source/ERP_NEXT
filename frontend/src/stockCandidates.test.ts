import { expect, it } from "vitest";
// @ts-ignore — типы node в проекте не подключены (как в CustomerNames.test.tsx): исходник сервера читается напрямую
import { readFileSync } from "node:fs";
// @ts-ignore
import { cwd } from "node:process";
import type { FulfillmentCandidate } from "./api";
import { MATCH_RULE_TEXT, candidateTone, matchLabelText, matchText } from "./stockCandidates";

const candidate = (part: Partial<FulfillmentCandidate>) => ({ available: "10", kind: "fuzzy", by: "article", ...part }) as FulfillmentCandidate;

it("the texts cover exactly the server's rules", () => {
  const source: string = readFileSync(`${cwd()}/../backend/app/shared/article_match.py`, "utf-8");
  const ranked = /_RANK_ORDER = \(([\s\S]*?)\)/.exec(source)![1];
  const constant = /^OTHER_COLOUR = "(\w+)"/m.exec(source)![1];
  const rules = [...ranked.replace("OTHER_COLOUR", `"${constant}"`).matchAll(/"(\w*)"/g)].map((found) => found[1]);
  expect(rules.length).toBeGreaterThan(9);
  expect(Object.keys(MATCH_RULE_TEXT).sort()).toEqual([...rules].sort());
});

it("another colour is named as such, whatever found the lot, and never makes the row green", () => {
  for (const by of ["name", "article"] as const) {
    const lot = candidate({ match: "fuzzy-other_colour", by });
    expect(matchText(lot)).toBe("другой цвет");
    expect(candidateTone(5, [lot])).toBe("maybe");
  }
  expect(matchLabelText("fuzzy-other_colour")).toBe("другой цвет");
});

it("the labels before it read as they did, a rule of tomorrow too", () => {
  const texts: Array<[string | undefined, string]> = [
    [undefined, ""], ["", ""], ["exact", "тот же артикул"], ["exact-name_kd", "тот же артикул"], ["exact-name_article", "по наименованию"],
    ["fuzzy-name", "похоже по наименованию"], ["fuzzy-name_in", "похоже по наименованию"], ["fuzzy-wire", "похожий артикул"],
    ["fuzzy-in_name", "похожий артикул"], ["fuzzy-kit_name", "похожий артикул"], ["fuzzy-article", "похожий артикул"], ["fuzzy-name_new", "похоже по наименованию"],
  ];
  for (const [match, text] of texts) expect(matchLabelText(match)).toBe(text);
  expect(matchText(candidate({ match: "fuzzy-wire" }))).toBe("похожий артикул");
  expect(matchText(candidate({ by: "name" }))).toBe("похоже по наименованию");
  expect(matchText(candidate({ kind: "exact" }))).toBe("тот же артикул");
});
