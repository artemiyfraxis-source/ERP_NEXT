// @vitest-environment node
// @ts-ignore — типы node в проекте не подключены (как в tcGenSleeveKinds.test.ts): исходники сервера читаются напрямую
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { placeOp, type Route, type RouteBlock } from "./routeLogic";
import { COAX_RULE, coaxFinishingProblem, moveProblem, routeRuleProblem, ruleContext, serverNamed, type RuleContext } from "./routeRules";

/* Зеркало правил сервера для правки схемы ПФ (TC-E T4). Тексты — слово в слово с сервером: структурные — из
   backend/tests/techcards/test_route.py (test_hand_edited_scheme_errors_are_explained_in_russian), правила коаксиала —
   из backend/app/modules/techcards/domain/pf_split.py validate_coax_finishing (тестов с этими текстами на сервере нет —
   поэтому тест ниже читает сами исходники). */

// Read at run time (tests run from frontend/), not imported: tsc -b must not need the backend sources.
const cwd = (globalThis as unknown as { process: { cwd(): string } }).process.cwd();
const source = (name: "pf_split.py" | "route.py") => readFileSync(`${cwd}/../backend/app/modules/techcards/domain/${name}`, "utf-8");

const b = (key: string, ops: number[], extra: Partial<RouteBlock> = {}): RouteBlock => ({ key, name: "", ops, final: false, components: [], ...extra });
const e = (from: string, to: string, per_unit = 1) => ({ from, to, per_unit });

/** OPS из test_route.py: продукты операций «Резка», «Обжим», «Монтаж», изделие без названия. */
const three: RuleContext = ruleContext({ operations: ["Резка", "Обжим", "Монтаж"].map((name) => ({ code: "X", result: [{ name }] })) });

describe("routeRuleProblem — structure, word for word with test_route.py", () => {
  it.each<[string, Route, string]>([
    ["операция 2 не входит", { blocks: [b("a", [1]), b("b", [3], { final: true })], edges: [e("a", "b")] }, "операция 2 не входит ни в один блок"],
    ["операции 2, 3 не входят", { blocks: [b("a", [1], { final: true })], edges: [] }, "операции 2, 3 не входят ни в один блок"],
    ["нет итогового", { blocks: [b("a", [1, 2, 3])], edges: [] }, "не отмечен итоговый блок (изделие)"],
    ["два итоговых", { blocks: [b("a", [1, 2], { final: true }), b("b", [3], { final: true })], edges: [] }, "итоговый блок должен быть один, отмечено: «Обжим», «Монтаж»"],
    ["в себя", { blocks: [b("a", [1, 2]), b("b", [3], { final: true })], edges: [e("a", "a"), e("a", "b")] }, "стрелка из блока «Обжим» в него же"],
    ["повтор", { blocks: [b("a", [1, 2]), b("b", [3], { final: true })], edges: [e("a", "b"), e("a", "b")] }, "стрелка «Обжим» → «Монтаж» повторяется"],
    ["ноль штук", { blocks: [b("a", [1, 2]), b("b", [3], { final: true })], edges: [e("a", "b", 0)] }, "количество на стрелке «Обжим» → «Монтаж» должно быть числом больше нуля"],
    ["из изделия", { blocks: [b("a", [1, 2]), b("b", [3], { final: true })], edges: [e("b", "a")] }, "из итогового блока «Монтаж» не может выходить стрелка"],
    ["цикл", { blocks: [b("a", [1]), b("b", [2]), b("c", [3], { final: true })], edges: [e("a", "b"), e("b", "a"), e("b", "c")] }, "схема зациклена — «Резка» → «Обжим» → «Резка»"],
    ["не доходит", { blocks: [b("a", [1]), b("b", [2]), b("c", [3], { final: true })], edges: [e("a", "c")] }, "блок «Обжим» не доходит до итогового блока"],
    ["не доходят", { blocks: [b("a", [1]), b("b", [2]), b("c", [3], { final: true })], edges: [] }, "блоки «Резка», «Обжим» не доходят до итогового блока"],
  ])("%s", (_name, route, message) => {
    expect(routeRuleProblem(route, three)).toBe(message);
  });

  it("names a block the way the server does: own name, the product for the final block, else the last operation by hand order", () => {
    const context = { ...three, finalName: "Жгут" };
    const named = serverNamed({ blocks: [b("a", [2, 1]), b("c", [3], { final: true }), b("n", [], { name: " Своё " })], edges: [] }, context);
    expect(named.blocks.map((block) => block.name)).toEqual(["Резка", "Жгут", "Своё"]);
    expect(routeRuleProblem({ blocks: [b("a", [1, 2]), b("c", [3], { final: true })], edges: [e("a", "c")] }, context)).toBeNull();
  });

  it("takes the server's names and types: build_config ops when they line up, assemblyName before kit.name", () => {
    const context = ruleContext({
      kit: { name: "Набор" }, build_config: { mode: "coax", assemblyName: "Кабель", ops: [{ type: "coaxCut", opKey: "coaxCut" }, { type: "coaxHeat", opKey: "coaxHeat" }] },
      operations: [{ type: "cut", title: "Резка", result: [{ name: "Кабель отрезан" }, { name: "Кабель отрезан" }, { name: "Остаток" }] }, { code: "HEAT" }],
    });
    expect(context).toEqual({ finalName: "Кабель", coax: true, ops: [
      { position: 1, type: "coaxCut", key: "coaxCut", name: "Кабель отрезан; Остаток" },
      { position: 2, type: "coaxHeat", key: "coaxHeat", name: "HEAT" },
    ] });
    const loose = ruleContext({ kit: { name: "Набор" }, build_config: { ops: [] }, operations: [{ type: "cut", opKey: "x" }] });
    expect(loose).toEqual({ finalName: "Набор", coax: false, ops: [{ position: 1, type: "cut", key: "x", name: "Операция 1" }] });
  });
});

/** Коаксиал: 1 резка, 2 печать этикеток, 3 центральный контакт А, 4 защита, 5 наклейка этикеток, 6 усадка прозрачной
 *  ТУТ, 7 КСВН, 8 цветовая маркировка. */
const coaxOps: Array<[string, string]> = [
  ["coaxCut", "coaxCut"], ["coaxCutTut", "coaxPrintLabel"], ["coaxPin", "coaxPinA"], ["coaxProtectIns", "coaxProtectIns"],
  ["coaxInsLabel", "coaxInsLabel"], ["coaxHeat", "coaxHeat"], ["coaxVswr", "coaxVswr"], ["coaxConnColor", "coaxConnColor"],
];
const coaxDocument = (mode = "coax") => ({
  build_config: { mode, assemblyName: "Кабель К1", ops: coaxOps.map(([type, opKey]) => ({ type, opKey })) },
  operations: coaxOps.map(([type], index) => ({ type, title: `Операция ${type}`, result: [{ name: `П${index + 1}` }] })),
});
const coax = ruleContext(coaxDocument());
const good: Route = {
  blocks: [b("cut", [1]), b("labels", [2]), b("pin", [3]), b("final", [4, 5, 6, 7, 8], { final: true })],
  edges: [e("cut", "pin"), e("pin", "final"), e("labels", "final")],
};
const withFinal = (ops: number[]): Route => ({ ...good, blocks: good.blocks.map((block) => (block.final ? { ...block, ops } : block)) });

describe("coax finishing rules (pf_split.validate_coax_finishing)", () => {
  it("accepts the generator's finishing order", () => {
    expect(routeRuleProblem(good, coax)).toBeNull();
    // КСВН и цветовая маркировка после усадки — можно.
    expect(coaxFinishingProblem(withFinal([4, 5, 6, 8]), coax.ops.filter((op) => op.position !== 7))).toBeNull();
  });

  it("colour marking must close the final ПФ", () => {
    expect(routeRuleProblem(withFinal([4, 5, 6, 8, 7]), coax)).toBe(COAX_RULE.color);
  });

  it("labels go right before the clear TUT shrink, both in the final ПФ", () => {
    expect(routeRuleProblem(withFinal([4, 6, 5, 7, 8]), coax)).toBe(COAX_RULE.labelBeforeHeat);
    expect(routeRuleProblem(withFinal([4, 5, 7, 6, 8]), coax)).toBe(COAX_RULE.labelBeforeHeat);
    // Наклейка ушла в свой ПФ — тоже нельзя.
    expect(routeRuleProblem(placeOp(good, 5, null), coax)).toBe(COAX_RULE.labelBeforeHeat);
  });

  it("nothing but VSWR and colour marking after the shrink", () => {
    // Центральный контакт (единственная операция своего ПФ) переносят в изделие после усадки: ПФ сливается, правило ловит.
    expect(routeRuleProblem(placeOp(good, 3, "final", 3), coax)).toBe(COAX_RULE.afterAssembly);
  });

  it("printed labels must feed the final ПФ", () => {
    const route = { ...good, edges: [e("cut", "pin"), e("pin", "final"), e("labels", "pin")] };
    expect(routeRuleProblem(route, coax)).toBe(COAX_RULE.printedIntoFinal);
    // Печать прямо в изделии — тоже поступает в итоговый ПФ.
    expect(routeRuleProblem(placeOp(good, 2, "final", 0), coax)).toBeNull();
  });

  it("only for coax ETKs, and only after the structure is fine", () => {
    expect(routeRuleProblem(withFinal([4, 5, 6, 8, 7]), ruleContext(coaxDocument("inter")))).toBeNull();
    const broken = { ...withFinal([4, 5, 6, 8, 7]), edges: [e("cut", "pin"), e("pin", "final")] };
    expect(routeRuleProblem(broken, coax)).toBe("блок «П2» не доходит до итогового блока");
  });

  it("mirrors the server's own wording (read from the backend sources)", () => {
    const split = source("pf_split.py");
    Object.values(COAX_RULE).forEach((text) => expect(split).toContain(`RouteError("${text}")`));
    const route = source("route.py");
    expect(route).toContain('PREFIX = "Схема полуфабрикатов"');
    ["должно быть числом больше нуля", "схема зациклена — ", "не доходит до итогового блока", "не доходят до итогового блока",
      "не может выходить стрелка", "итоговый блок должен быть один, отмечено: ", "не отмечен итоговый блок (изделие)"].forEach((text) => expect(route).toContain(text));
  });
});

describe("moveProblem — what a move breaks", () => {
  it("says the new problem, keeps quiet when the move breaks nothing or the scheme was already off the same way", () => {
    expect(moveProblem(good, withFinal([4, 5, 6, 8, 7]), coax)).toBe(COAX_RULE.color);
    expect(moveProblem(good, placeOp(good, 1, "pin", 0), coax)).toBeNull();
    const old = withFinal([4, 5, 6, 8, 7]);
    expect(moveProblem(old, { ...old, blocks: old.blocks.map((block) => (block.key === "cut" ? { ...block, name: "Отрезан" } : block)) }, coax)).toBeNull();
  });
});
