import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { TcGenerator } from "./TcGenerator";
import type { KitsetBom, ProjectTechcard } from "./api";
import { formConfig } from "./genConfigRestore";
import { addEndpoint, complexByHand, initState, switchGenTab, toggleLengthMode, updateEndpoint, type GenData, type GenState } from "./tcGenLogic";

/* TC-N01: выданная карта без снимка формы открывается формой из своей сборки и говорит об этом строкой на «Исходных
   данных»; карта со снимком — как раньше, без строки. Демо-данные (КБ6-подобная: провод с наконечниками НВИ, разделка 6/6). */
const kit: KitsetBom = { project: "P-1", index: "КБ6", name: "Кабельная сборка демо", run: "60", part_qty: "1", calc_source: "", calc_ops: [], components: [
  { id: "kit-0", type: "Провод", name: "НВ4 1,5 красный", art: "НВ4 1,5 красный", kd: "", qty: 0.42 },
  { id: "kit-1", type: "Терминал", name: "НВИ 1,5-4", art: "НВИ 1,5-4", kd: "", qty: 2 },
] };
const data: GenData = {
  components: kit.components.map((c) => ({ id: c.id, type: c.type || "", name: c.name || "", art: c.art || "", kd: "", qty: c.qty })),
  assemblyInfo: { "Индекс": "КБ6", "Наименование": "Кабельная сборка демо", "Кол-во": "60" }, projectNo: "P-1", itemIndex: "КБ6", partQty: 1,
  templates: [], ops: [], terRecords: [], coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [],
};
function issuedForm(): GenState {
  let S = complexByHand(switchGenTab(initState(data), "complex"));
  if (!S.endpoints.some((e) => e.side === "A")) S = addEndpoint(S, "A");
  if (!S.endpoints.some((e) => e.side === "B")) S = addEndpoint(S, "B");
  const [a, b] = [S.endpoints.find((e) => e.side === "A")!, S.endpoints.find((e) => e.side === "B")!];
  S = updateEndpoint(data, S, a.id, { label: "XS26", termId: "kit-1", termAuto: false, otp: true, stripLen: "6" });
  S = updateEndpoint(data, S, b.id, { label: "XS9", termId: "kit-1", termAuto: false, otp: true, stripLen: "6" });
  return { ...toggleLengthMode({ ...S, wires: [{ idx: 0, compId: "kit-0", length: 420, qty: 1 }], nextWireIdx: 1 }, 0), mark: false, markRows: [] };
}
const card = (build_config: Record<string, unknown>): ProjectTechcard => ({
  id: "40000000-0000-0000-0000-000000000006", version: 3, project: "P-1", item_index: "КБ6", product_name: "Кабельная сборка демо",
  source_calculation: "", deadline: null, status: "Выдана", revision: 2, manual_operation_keys: [],
  document: { kit: {}, operations: [], warnings: [], build_config },
  created_at: "2026-10-05T10:00:00+03:00", updated_at: "2026-10-05T10:00:00+03:00", issued_at: "2026-10-05T10:00:00+03:00",
});

afterEach(() => vi.restoreAllMocks());
function mockApi() {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    const body = path.split("?")[0] === "/api/techcards/templates" ? { metadata: null, items: [] }
      : path.startsWith("/api/references/technology/resolve-terminal") ? { applicator: "", crimp_height: "", pull_force: "", by_section: [] }
      : path.includes("/assembly/drafts") ? { items: [] } : { metadata: null, columns: [], records: [] };
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  });
}

const SAME = "Форма восстановлена из выданной ЭТК: параметры формы совпадают. Данные справочников и нормы сверит „Проверка“.";

it("an issued card without a form snapshot opens from its own build and says so; the line follows the first edit", async () => {
  mockApi();
  const config = formConfig(data, issuedForm())!;
  render(<TcGenerator card={card(config)} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kit} />);
  expect(await screen.findByText(SAME)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Длина кабеля 1"), { target: { value: "500" } });
  expect(screen.queryByText(SAME)).not.toBeInTheDocument();
  expect(screen.getByText(/^Форма восстановлена из выданной ЭТК и изменена\. Что изменится в ЭТК/)).toBeInTheDocument();
});

it("a long not-restored list is shown in full, never «и ещё N»", async () => {
  mockApi();
  const config = formConfig(data, issuedForm())!;
  const extra = Array.from({ length: 8 }, (_, i) => ({ type: "custom", opKey: `extra${i}`, label: `Операция демо ${i + 1}` }));
  render(<TcGenerator card={card({ ...config, ops: [...(config.ops as object[]), ...extra] })} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kit} />);
  expect(await screen.findByText(/не восстановлено — 8 пунктов \(список ниже\), проверьте перед выпуском\.$/)).toBeInTheDocument();
  for (let i = 1; i <= 8; i++) expect(screen.getByText(`операция «Операция демо ${i}» не повторяется`)).toBeInTheDocument();
  expect(screen.queryByText(/и ещё/)).not.toBeInTheDocument();
});

it("a card with a form snapshot opens as before, without the line", async () => {
  mockApi();
  const S = issuedForm();
  const config = { ...formConfig(data, S)!, gen_state: { v: 1, kit: [], S, terEdits: {}, coaxAdd: {} } };
  render(<TcGenerator card={card(config)} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kit} />);
  await screen.findAllByRole("tab");
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(screen.queryByText(/Форма восстановлена из выданной ЭТК/)).not.toBeInTheDocument();
});
