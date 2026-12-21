// @vitest-environment node
// @ts-ignore — типы node в проекте не подключены, эталон читается и (намеренно) пишется напрямую
import { readFileSync, writeFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { harness663, harness663Wrap, harness708k5, harnessKb14, D663 } from "./tcGenComplex663.fixture";
import { makeGen, type GenData, type GenState } from "./tcGenLogic";
import { pickData, pickHarness, REF_NOW, REF_NOW_GENERAL } from "./tcGenOpsPick.fixture";
import { DSA, fullHarness } from "./tcGenRealHarness.fixture";

/*
 * Выданные карты не меняются (OPS-PICK, 21.12): сборка по правилам 5 и ниже — та же, что давал код до правил 6.
 * Эталон `fixtures/opsPickIssued.golden.json` снят кодом main dfbb29d21 (до правил 6): на каждую форму × версию правил ×
 * состояние справочника — коды карт по порядку и отпечаток всей сборки (build_config целиком). Перезаписать эталон
 * можно только намеренно: OPS_PICK_WRITE_GOLDEN=1 npx vitest run src/tcGenOpsPickIssued.test.ts.
 *
 * Чего харнес не доказывает: выданные ЭТК пересобирает сервер (`etk_refresh`) из сохранённой сборки, а не этим кодом;
 * формы здесь выдуманные или из демо, не 131 карта прода. Настоящее сравнение — `etk_refresh --all --dry-run` на копии прода.
 */
const GOLDEN = new URL("./fixtures/opsPickIssued.golden.json", import.meta.url);
type Case = { name: string; D: GenData; S: GenState };
type Ref = { templates: GenData["templates"]; ops: GenData["ops"] };
const withRef = (D: GenData, ref: Ref): GenData => ({ ...D, templates: ref.templates, ops: [...(D.ops || []), ...ref.ops] });

function forms(ref: Ref): Array<{ name: string; build: (rules: number | null) => Case }> {
  const at = (S: GenState, rules: number | null): GenState => {
    const next = { ...S };
    if (rules === null) delete next.genRules; else next.genRules = rules;
    return next;
  };
  return [
    { name: "pick", build: (rules) => { const D = pickData(ref); return { name: "pick", D, S: at(pickHarness(D), rules) }; } },
    { name: "pick-general", build: (rules) => { const D = pickData(ref); return { name: "pick-general", D, S: at(pickHarness(D, { general: true }), rules) }; } },
    { name: "663", build: (rules) => ({ name: "663", D: withRef(D663, ref), S: at(harness663(), rules) }) },
    { name: "663-wrap", build: (rules) => ({ name: "663-wrap", D: withRef(D663, ref), S: at(harness663Wrap(), rules) }) },
    { name: "kb14", build: (rules) => { const { D, S } = harnessKb14(); return { name: "kb14", D: withRef(D, ref), S: at(S, rules) }; } },
    { name: "708k5", build: (rules) => { const { D, S } = harness708k5(); return { name: "708k5", D: withRef(D, ref), S: at(S, rules) }; } },
    { name: "713k4", build: (rules) => ({ name: "713k4", D: { ...DSA, templates: [...DSA.templates, ...ref.templates.filter((t) => !DSA.templates.some((x) => x.id === t.id))], ops: [...DSA.ops, ...ref.ops] }, S: at(fullHarness(), rules) }) },
  ];
}
const RULES: Array<number | null> = [null, 2, 3, 4, 5];

/** Отпечаток строки (FNV-1a, 2 × 32 бита): сборка целиком без хранения мегабайтов эталона. */
function digest(text: string): string {
  let a = 0x811c9dc5, b = 0x01000193 ^ 0x5bd1e995;
  for (let i = 0; i < text.length; i++) {
    const c = text.charCodeAt(i);
    a = Math.imul(a ^ c, 0x01000193) >>> 0;
    b = Math.imul(b ^ c, 0x5bd1e995) >>> 0;
  }
  return a.toString(16).padStart(8, "0") + b.toString(16).padStart(8, "0");
}
function snapshot(ref: Ref): Record<string, { codes: string; digest: string }> {
  const out: Record<string, { codes: string; digest: string }> = {};
  for (const form of forms(ref)) for (const rules of RULES) {
    const c = form.build(rules);
    const cfg = makeGen(c.D, c.S).buildConfig() as { ops?: Array<Record<string, unknown>> };
    out[`${c.name} · правила ${rules ?? "—"}`] = { codes: (cfg.ops || []).map((o) => String(o.opNum || o.templateId || "—")).join(" "), digest: digest(JSON.stringify(cfg)) };
  }
  return out;
}

describe("выданные карты (правила 5 и ниже) собираются, как до правил 6", () => {
  const now = snapshot(REF_NOW);
  // @ts-ignore — process без типов node
  if (process.env.OPS_PICK_WRITE_GOLDEN) writeFileSync(GOLDEN, JSON.stringify(now, null, 1) + "\n");
  const golden = JSON.parse(readFileSync(GOLDEN, "utf-8")) as Record<string, { codes: string; digest: string }>;

  it("эталон покрывает все формы и версии правил", () => {
    expect(Object.keys(now).sort()).toEqual(Object.keys(golden).sort());
  });
  it.each(Object.keys(golden))("%s: коды карт и сборка целиком — как в эталоне", (key) => {
    expect(now[key].codes).toBe(golden[key].codes);
    expect(now[key].digest).toBe(golden[key].digest);
  });
  it("общие строки «Пайка разъёма» и «Монтаж корпуса разъёма» в справочнике не меняют сборку по правилам 5 и ниже", () => {
    expect(snapshot(REF_NOW_GENERAL)).toEqual(now);
  });
});
