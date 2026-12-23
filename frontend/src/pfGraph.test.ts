import { describe, expect, it } from "vitest";
import type { BoardTask, ProductionOperator, ProductionShift } from "./api";
import { fastestFor, pfKey, pfKits, pfNodes, pfPrecedence, pfSchemeInput, pfSources, pfUpstream } from "./pfGraph";
import type { PfNode, PlanContext } from "./resourceBoardTypes";
import fixture from "./pfPlanFixture.json";
import { serverMoment } from "./masterBoardModel";

const SHIFT: ProductionShift = { weekdays: [0, 1, 2, 3, 4], start: "09:00", finish: "17:30", breaks: [["13:00", "13:30"]], effective_hours: "8" };
// Вторник 08.12.2026, 09:00 (местное время).
const NOW = new Date("2026-12-08T09:00:00+01:00").getTime();

const people: ProductionOperator[] = [
  { id: "p1", name: "Иванов И.", site: "ЦАР" },
  { id: "p2", name: "Петров П.", site: "ЦАР" },
  { id: "p3", name: "Сидоров С.", site: "ЦАР" },
];

interface Spec { id: string; position: number; code: string; inputs: string[]; shares?: Array<Record<string, unknown>>; state?: string }

function task(specs: Spec[], extra: Partial<BoardTask> = {}): BoardTask {
  return {
    id: "t1", number: "ПЗ-1", version: 1, project: "708К", item: "КБ1", name: "Жгут", quantity: 10, status: "В работе",
    operations: specs.map((spec) => ({
      id: spec.id, position: spec.position, code: spec.code, stage: `Этап ${spec.position}`, description: "", norm_seconds: 3600,
      seconds_per_unit: "360", setup_seconds: "0", operator_ids: [], planned_start: null, planned_finish: null, assigned_by: null,
      shares: spec.shares ?? [], state: spec.state ?? "не начата", final: spec.position === specs.length,
      inputs: spec.inputs.map((id) => ({ operation_id: id, position: null, per_unit: "1", transfer_batch: null })),
      etk_ops: [{ position: 1, code: spec.code, stage: "Резка" }, { position: 2, code: spec.code, stage: "Обжим" }],
      equipment: { key: "", label: "", limited: false },
    })),
    ...extra,
  } as unknown as BoardTask;
}

const DIAMOND: Spec[] = [
  { id: "a", position: 1, code: "CUT", inputs: [] },
  { id: "b", position: 2, code: "CRIMP", inputs: ["a"] },
  { id: "c", position: 3, code: "CUT", inputs: ["a"] },
  { id: "d", position: 4, code: "CUT", inputs: ["b", "c"] },
];

function plan(extra: Partial<PlanContext> = {}): PlanContext {
  return { operators: people, tasks: [], shift: SHIFT, holidays: [], absences: [], skills: [], now: NOW, ...extra };
}

describe("pfNodes", () => {
  it("levels of a diamond network are the longest path from sources", () => {
    const nodes = pfNodes(task(DIAMOND), plan());
    expect(Object.fromEntries(nodes.map((node) => [node.key, node.level]))).toEqual({ a: 0, b: 1, c: 1, d: 2 });
    expect(nodes.find((node) => node.key === "d")?.inputs).toEqual(["b", "c"]);
    expect(nodes.find((node) => node.key === "d")?.final).toBe(true);
    expect(nodes[0].ops).toBe("Резка · Обжим");
  });

  it("an operation chain without inputs in the answer is read by position", () => {
    const t = task([{ id: "a", position: 1, code: "", inputs: [] }, { id: "b", position: 2, code: "", inputs: [] }]);
    for (const operation of t.operations) delete (operation as { inputs?: unknown }).inputs;
    const nodes = pfNodes(t, plan());
    expect(nodes.map((node) => node.level)).toEqual([0, 1]);
    expect(nodes[1].inputs).toEqual(["a"]);
  });

  it("state and slots come from shares", () => {
    const share = (id: string, extra = {}) => ({ operator_id: id, quantity: null, planned_start: "2026-12-08T10:00:00", planned_finish: "2026-12-08T12:00:00", started_at: null, finished_at: null, ...extra });
    const t = task([
      { id: "a", position: 1, code: "", inputs: [], shares: [share("p1", { started_at: "2026-12-08T10:00:00", finished_at: "2026-12-08T11:50:00" })], state: "выполнена" },
      { id: "b", position: 2, code: "", inputs: ["a"], shares: [share("p2", { started_at: "2026-12-08T10:00:00" })], state: "в работе" },
      { id: "c", position: 3, code: "", inputs: ["a"], shares: [share("p3")] },
      { id: "d", position: 4, code: "", inputs: ["b", "c"] },
    ]);
    const nodes = pfNodes(t, plan({ now: new Date("2026-12-08T10:30:00+01:00").getTime() }));
    expect(nodes.map((node) => node.state)).toEqual(["done", "progress", "assigned", "free"]);
    expect(nodes[2].slots[0].operatorName).toBe("Сидоров С.");
    expect(nodes[2].slots[0].finish - nodes[2].slots[0].start).toBe(2 * 3600_000);
    expect(nodes[3].slots).toEqual([]);
  });

  it("a future task keys blocks by techcard and position", () => {
    const t = task([{ id: "a", position: 1, code: "", inputs: [] }], { pending: true, techcard_id: "tc9" });
    expect(pfNodes(t, plan())[0].key).toBe("tc9:1");
    expect(pfKey(t, 3, "x")).toBe("tc9:3");
    expect(pfKey(task([]), 3, "x")).toBe("x");
  });
});

describe("fastestFor", () => {
  it("returns the top three by earliest finish, the busier fitter last", () => {
    const busy = task([{ id: "z", position: 1, code: "", inputs: [], shares: [{ operator_id: "p1", quantity: null, planned_start: "2026-12-08T09:00:00", planned_finish: "2026-12-08T15:00:00", started_at: null, finished_at: null }] }], { id: "t2" });
    const t = task(DIAMOND);
    const nodes = pfNodes(t, plan({ tasks: [busy] }));
    const result = fastestFor("a", nodes, t, plan({ tasks: [busy] }));
    expect(result.map((item) => item.operatorId)).toEqual(["p2", "p3", "p1"]);
    expect(result[0].start).toBe(NOW);
    expect(result[0].finish).toBe(NOW + 3600_000);
    expect(result[2].start).toBeGreaterThanOrEqual(new Date("2026-12-08T15:00:00+01:00").getTime());
  });

  it("inputs gate the start: no earlier than the end of the input ПФ", () => {
    const share = { operator_id: "p1", quantity: null, planned_start: "2026-12-08T09:00:00", planned_finish: "2026-12-08T12:00:00", started_at: null, finished_at: null };
    const t = task([{ id: "a", position: 1, code: "", inputs: [], shares: [share] }, { id: "b", position: 2, code: "", inputs: ["a"] }]);
    const result = fastestFor("b", pfNodes(t, plan()), t, plan());
    expect(result.length).toBe(3);
    for (const item of result) expect(item.start).toBeGreaterThanOrEqual(new Date("2026-12-08T12:00:00+01:00").getTime());
  });

  it("a fitter without a skill is blocked and listed after the others", () => {
    const skills = [
      { operator_id: "p1", operation_code: "CRIMP", allowed: false, stars: 0, coefficient: "1" },
      { operator_id: "p2", operation_code: "CRIMP", allowed: true, stars: 3, coefficient: "1" },
    ];
    const t = task(DIAMOND);
    const result = fastestFor("b", pfNodes(t, plan({ skills })), t, plan({ skills }));
    expect(result.map((item) => item.operatorId)).toEqual(["p2", "p1", "p3"]);
    expect(result[0].blocked).toBeUndefined();
    expect(result.slice(1).every((item) => item.blocked === "нет допуска")).toBe(true);
  });

  it("an absent fitter starts after the absence", () => {
    const absences = [{ operator_id: "p2", from_date: "2026-12-08", to_date: "2026-12-09", kind: "отпуск" }];
    const t = task(DIAMOND);
    const result = fastestFor("a", pfNodes(t, plan({ absences })), t, plan({ absences }));
    expect(result.at(-1)?.operatorId).toBe("p2");
    expect(result.at(-1)?.start).toBeGreaterThanOrEqual(new Date("2026-12-10T09:00:00+01:00").getTime());
  });
});

describe("pfSchemeInput", () => {
  const mk = (key: string, position: number, inputs: string[], over: Partial<PfNode> = {}): PfNode =>
    ({ key, taskId: "t", techcardId: null, position, title: `Этап ${position}`, ops: "", seconds: 1200, inputs, final: false, level: 0, state: "free", slots: [], ...over });
  it("orders blocks by operation position, links inputs and sets minutes per product", () => {
    const { route, list } = pfSchemeInput([mk("c", 3, ["a", "b"], { final: true }), mk("b", 2, []), mk("a", 1, [])], 10);
    expect(route.blocks.map((block) => block.key)).toEqual(["a", "b", "c"]);
    expect(route.blocks.map((block) => block.ops)).toEqual([[1], [2], [3]]);
    expect(route.final).toBe("c");
    expect(route.edges).toEqual([{ from: "a", to: "c", per_unit: 1 }, { from: "b", to: "c", per_unit: 1 }]);
    expect(route.blocks[0].unit_minutes).toBe(2);
    expect(list.map((item) => item.title)).toEqual(["Этап 1", "Этап 2", "Этап 3"]);
  });
  it("ignores unknown inputs, takes the last block as final when none is marked, zero quantity gives no norm", () => {
    const { route } = pfSchemeInput([mk("a", 1, ["ghost"]), mk("b", 2, ["a"])], 0);
    expect(route.edges).toEqual([{ from: "a", to: "b", per_unit: 1 }]);
    expect(route.final).toBe("b");
    expect(route.blocks[0].unit_minutes).toBe(0);
  });
});

describe("pfKits", () => {
  const withShares = (shares: Record<string, string[]>) => {
    const base = task(DIAMOND);
    base.operations.forEach((operation) => {
      const wanted = shares[operation.id];
      if (wanted) operation.inputs = (operation.inputs ?? []).map((input, index) => ({ ...input, per_unit: wanted[index] ?? input.per_unit }));
    });
    return base;
  };
  it("a source whose shares to two or more consumers are fractions summing to one is a kit", () => {
    const kits = pfKits(withShares({ b: ["0.5"], c: ["0.5"] }));
    expect([...kits]).toEqual(["a"]);
  });
  it("whole-piece arrows, a single consumer and shares that do not sum to one are not kits", () => {
    expect(pfKits(task(DIAMOND)).size).toBe(0);
    expect(pfKits(withShares({ b: ["0.5"], c: ["0.3"] })).size).toBe(0);
    expect(pfKits(task([{ id: "a", position: 1, code: "CUT", inputs: [] }, { id: "b", position: 2, code: "CUT", inputs: ["a"] }])).size).toBe(0);
  });
  it("rounding of the shares to six digits still counts", () => {
    const kits = pfKits(withShares({ b: ["0.142858"], c: ["0.857142"] }));
    expect(kits.has("a")).toBe(true);
  });
  it("pfSchemeInput marks the blocks given as kits", () => {
    const { route } = pfSchemeInput(pfNodes(task(DIAMOND), plan()), 10, new Set(["a"]));
    expect(route.blocks.map((block) => Boolean(block.kit))).toEqual([true, false, false, false]);
  });
});

it("pfSources: blocks without inputs that feed something", () => {
  const nodes = pfNodes(task(DIAMOND), plan());
  expect([...pfSources(nodes)]).toEqual(["a"]);
  expect(pfSources(pfNodes(task([{ id: "x", position: 1, code: "CUT", inputs: [] }]), plan())).size).toBe(0);
});

describe("порядок ПФ (PROD-04) и норма на штуку (PROD-06)", () => {
  const slot = (start: number, finish: number) => ({ operatorId: "p1", operatorName: "П", start, finish, quantity: null });
  const base = { taskId: "t", techcardId: null, title: "Э", ops: "", seconds: 600, final: false, level: 0, state: "free" as const, slots: [] };
  const node = (key: string, position: number, inputs: string[], over: Partial<PfNode> = {}): PfNode => ({ ...base, key, position, inputs, ...over });

  it("pfUpstream — все ПФ выше по схеме, как upstream_ids на сервере", () => {
    const nodes = [node("a", 1, []), node("b", 2, ["a"]), node("c", 3, ["b"])];
    expect([...pfUpstream("c", nodes)].sort()).toEqual(["a", "b"]);
    expect(pfUpstream("a", nodes).size).toBe(0);
  });

  const task = (nodes: PfNode[], batch: number | null = null, quantity = 50) => ({
    id: "t", quantity, operations: nodes.map((item) => ({ id: item.key, position: item.position, inputs: item.inputs.map((input) => ({ operation_id: input, transfer_batch: batch == null ? null : String(batch) })) })),
  }) as unknown as BoardTask;
  const calendar = { shift: SHIFT, holidays: [] as string[] };
  const day = (hhmm: string) => new Date(`2026-12-08T${hhmm}:00`).getTime();
  const pair = (consumerStart: string, consumerFinish: string, over: Partial<PfNode> = {}) => [
    node("a", 1, [], { state: "assigned", slots: [{ ...slot(day("09:00"), day("11:00")), quantity: 50 }] }),
    node("b", 2, ["a"], { state: "assigned", slots: [{ ...slot(day(consumerStart), day(consumerFinish)), quantity: 50 }], ...over }),
  ];

  it("pfPrecedence: потребитель раньше конца входа и вход без плана — в статусе, выполненный вход не мешает", () => {
    const hour = 3600_000;
    const nodes = [
      node("a", 1, [], { state: "assigned", slots: [slot(NOW + 8 * hour, NOW + 10 * hour)] }),
      node("b", 2, ["a"], { state: "assigned", slots: [slot(NOW + 7 * hour, NOW + 8 * hour)] }),
      node("c", 3, [], {}),
      node("d", 4, ["c"], { state: "assigned", slots: [slot(NOW, NOW + hour)] }),
      node("e", 5, [], { state: "done", slots: [slot(NOW + 20 * hour, NOW + 21 * hour)] }),
      node("f", 6, ["e"], { state: "assigned", slots: [slot(NOW, NOW + hour)] }),
    ];
    const status = pfPrecedence(nodes, task(nodes));
    expect(status.get("b")?.[0].text).toMatch(/^ПФ 2 раньше входа: ПФ 1 будет готов \d\d\.\d\d \d\d:\d\d$/);
    expect(status.get("d")?.map((note) => note.text)).toEqual(["Вход ПФ 3 ещё не назначен — ПФ 4 может встать раньше входа"]);
    expect(status.has("a") || status.has("f")).toBe(false);
  });

  it("партия целиком: старт ровно в конец входа — без заметки, на минуту раньше — одна заметка (календарь не нужен)", () => {
    expect(pfPrecedence(pair("11:00", "12:00"), task(pair("11:00", "12:00"))).size).toBe(0);
    const early = pair("10:59", "11:59");
    const status = pfPrecedence(early, task(early));
    expect([...status.values()].flat()).toHaveLength(1);
  });

  it("партия 10 из 50: потребитель вправе начать раньше конца входа; граница — минута (как dispatch.ready_by_input)", () => {
    // Вход 09:00–11:00 (7200 с), первая партия — 1440 с → 09:24; потребитель 1 ч: хвост 3600 − 720 = 2880 с → не раньше 11:00 − 48 мин = 10:12.
    const ok = pair("10:12", "11:12");
    expect(pfPrecedence(ok, task(ok, 10), calendar).size).toBe(0);
    const early = pair("10:11", "11:11");
    expect([...pfPrecedence(early, task(early, 10), calendar).values()].flat()).toHaveLength(1);
    // Без календаря партию меньше входа не решить — метки нет, а не ложная красная.
    expect(pfPrecedence(early, task(early, 10)).size).toBe(0);
  });

  it("вход сдан полностью, но не закрыт (сдано ≥ нужного) — готов, как на сервере (stage_done)", () => {
    const rows = [{ id: "x", position: 1, stage: "Резка", norm_seconds: 60, required_quantity: "10", fact: { good: "8", defect: "2", processed: "10" }, shares: [{ operator_id: "p", planned_start: "2026-12-08T09:00:00", planned_finish: "2026-12-08T10:00:00" }] }];
    const parsed = pfNodes({ id: "t", techcard_id: "tc", quantity: 10, pending: false, operations: rows } as unknown as BoardTask, { operators: [{ id: "p", name: "П" }], tasks: [], shift: SHIFT, holidays: [], absences: [], skills: [], now: NOW } as unknown as PlanContext);
    expect(parsed[0].state).toBe("done");
  });

  it("pfSchemeInput: наладка не делится на тираж — штучная норма стоит при любом тираже", () => {
    const nodes = [node("a", 1, [], { seconds: 600 + 90 * 100, final: true })];
    const [block] = pfSchemeInput(nodes, 100, new Set(), new Map([["a", 600]])).route.blocks;
    expect(block.unit_minutes).toBeCloseTo(1.5);
  });
});

// Фикстура `pfPlanFixture.json` — вывод самого сервера (авторасчёт задания из двух ПФ, `/api/production/tasks`): без партии
// (стрелка «целиком», окно через обед), с партией 25 (внахлёст, окно через обед) и с партией 500 на 6000 шт (окно через выходные 26–27.09).
describe("порядок ПФ по плану, посчитанному сервером (PROD-04)", () => {
  interface Case {
    quantity: number;
    shift: unknown;
    holidays: string[];
    operations: Array<{ id: string; position: number; inputs: Array<{ id: string; batch: string | null }>; shares: Array<{ start: string; finish: string; quantity: number | null }> }>;
  }
  const plans = fixture as unknown as Record<"whole" | "batch" | "weekend", Case>;
  const build = (plan: Case, earlierMinutes = 0, calendar = true) => {
    const ops = plan.operations;
    const nodes: PfNode[] = ops.map((operation, index) => {
      const shift = index === ops.length - 1 ? earlierMinutes * 60_000 : 0;
      return {
        key: operation.id, taskId: "t", techcardId: null, position: operation.position, title: `Э${operation.position}`, ops: "", seconds: 600,
        inputs: operation.inputs.map((input) => input.id), final: index === ops.length - 1, level: index, state: "assigned" as const,
        slots: operation.shares.map((share) => ({
          operatorId: "p", operatorName: "П", quantity: share.quantity, start: serverMoment(share.start)! - shift, finish: serverMoment(share.finish)! - shift,
        })),
      };
    });
    const task = { id: "t", quantity: plan.quantity, operations: ops.map((operation) => ({
      id: operation.id, position: operation.position, inputs: operation.inputs.map((input) => ({ operation_id: input.id, transfer_batch: input.batch })),
    })) } as unknown as BoardTask;
    return pfPrecedence(nodes, task, calendar ? { shift: plan.shift as unknown as ProductionShift, holidays: plan.holidays } : undefined);
  };

  // Сервер ставит потребителя на целую минуту ВВЕРХ от «разрешённого» момента, а длительности округляет на часах: у случая «batch»
  // разрешённый старт 14:44:34 (вход 12:49–17:08 по 25 из 400, хвост потребителя 2 ч 23 м 26 с от конца входа), сервер поставил 14:46.
  // «Минута раньше разрешённого» (целая минута 14:45 − 1) — это на 2 минуты раньше плана сервера; у остальных случаев запаса нет.
  const EARLIER = { whole: 1, batch: 2, weekend: 1 } as const;
  for (const name of ["whole", "batch", "weekend"] as const) {
    it(`${name}: план сервера — ноль меток, потребитель на минуту раньше разрешённого — одна`, () => {
      expect(build(plans[name]).size).toBe(0);
      const marks = [...build(plans[name], EARLIER[name]).values()].flat();
      expect(marks).toHaveLength(1);
      expect(marks[0].text).toContain("раньше входа");
    });
  }

  it("без календаря партия меньше входа не помечается (нет ложной красной), «целиком» — помечается", () => {
    expect(build(plans.batch, 1, false).size).toBe(0);
    expect(build(plans.whole, 1, false).size).toBe(1);
  });
});
