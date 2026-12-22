import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { TcGenerator, resetGeneratorRefs } from "./TcGenerator";
import { WireMarks } from "./GenWireMarks";
import { resetPinoutHousings } from "./PinoutDiagram";
import { PinEndLetter } from "./PinoutTable";
import { genSnapshot } from "./genBuildState";
import { COMPONENTS_663, harness663 } from "./tcGenComplex663.fixture";
import type { WireMarkRow } from "./tcGenWireMarks";
import type { KitsetBom, ProjectTechcard } from "./api";

/* Форма карты по правилам 7 (`endLetters: "АБ"`) пишет конец «Б» и там, где подпись стоит в разметке; карта по прежним — «В». */
const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
const kit: KitsetBom = { project: "663К.1", index: "КБ2", name: "Жгут", run: "1", part_qty: "1", calc_source: "", calc_ops: [], components: COMPONENTS_663.map((c) => ({ ...c, kd: "" })) };
beforeEach(() => {
  resetGeneratorRefs(); resetPinoutHousings(); window.localStorage.clear();
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ items: [], metadata: null, records: [], columns: [], by_section: [], applicator: "", crimp_height: "", pull_force: "" }));
});
afterEach(() => { cleanup(); window.localStorage.clear(); vi.restoreAllMocks(); });

async function table(rules: { genRules?: number; endLetters?: string }) {
  const card = { id: "letters-card", version: 1, project: kit.project, item_index: kit.index, product_name: kit.name, status: "Черновик", manual_operation_keys: [],
    document: { build_config: { tab: "complex", ...rules, gen_state: genSnapshot(COMPONENTS_663, harness663(), {}, {}) } } } as unknown as ProjectTechcard;
  render(<TcGenerator card={card} kit={kit} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} userId="letters-user" />);
  return within(await screen.findByRole("region", { name: "Распиновка и сростки" }));
}

it.each([["Б", { genRules: 3, endLetters: "АБ" }], ["В", { genRules: 6 }]])("«Распиновка и сростки»: столбец «Конец %s»; у конца с наконечником «не задан» не пишется", async (letter, rules) => {
  const view = await table(rules);
  expect(view.getAllByRole("columnheader").map((th) => th.textContent)).toEqual(["№", "Провод", "Длина, мм", "Конец А", `Конец ${letter}`]);
  const missing = `Конец ${letter} не задан: выберите контакт, сросток или свободный конец`;
  fireEvent.change(view.getByLabelText(`Конец ${letter} провода № 3`), { target: { value: "" } });
  expect(view.getByText(missing)).toBeInTheDocument();
  fireEvent.change(view.getByLabelText(`Конец ${letter} провода № 3`), { target: { value: "lug" } });
  expect(view.getByLabelText(`Зачистка: Наконечник № 3, конец ${letter}`)).toBeInTheDocument();
  expect(view.queryByText(missing)).toBeNull();
}, 30000);

it("«Метка на проводе»: конец В — буквой карты, без формы (прежние карты) — «В»", () => {
  const row = { key: "0.0", num: "1", textA: "a", textB: "b", autoA: "a", autoB: "b" } as unknown as WireMarkRow;
  const block = <WireMarks cfg={{ enabled: true, kind: "laser", mat: "", len: "", dist: "" }} onChange={vi.fn()} rows={[row]} skipped={[]} tubes={[]} autoTube="" />;
  const { unmount } = render(block);
  const seen = (letter: string) => {
    expect(screen.getByRole("columnheader", { name: `Метка на конце ${letter}` })).toBeInTheDocument();
    expect(screen.getByLabelText(`Метка конца ${letter}, провод 1`)).toHaveValue("b");
    expect(screen.getByLabelText(`Лазер: от торца ${letter}`)).toBeInTheDocument();
    expect(screen.getByText(`От торца ${letter}`)).toBeInTheDocument();
  };
  seen("В");
  unmount();
  render(<PinEndLetter.Provider value={(side) => (side === "A" ? "А" : "Б")}>{block}</PinEndLetter.Provider>);
  seen("Б");
});
