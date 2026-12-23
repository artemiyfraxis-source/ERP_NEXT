import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { TcGenerator } from "./TcGenerator";
import type { KitsetBom, ProjectTechcard } from "./api";
import { snapshotFromConfig } from "./genBuildState";
import { formConfig } from "./genConfigRestore";
import { addEndpoint, complexByHand, initState, switchGenTab, toggleLengthMode, updateEndpoint, type GenData, type GenState } from "./tcGenLogic";
import { toCheck } from "./test/pressBuild";

/* TC-N01: выданная карта без снимка формы открывается формой из своей сборки и говорит об этом строкой на «Исходных
   данных»; карта со снимком — как раньше, без строки. Что проверить перед выпуском, видно, пока карту не выпустили: и под черновиком
   формы, и у сохранённого черновика ЭТК. Демо-данные (КБ6-подобная: провод с наконечниками НВИ, разделка 6/6). */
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
const card = (build_config: Record<string, unknown>, patch: Partial<ProjectTechcard> = {}): ProjectTechcard => ({
  id: "40000000-0000-0000-0000-000000000006", version: 3, project: "P-1", item_index: "КБ6", product_name: "Кабельная сборка демо",
  source_calculation: "", deadline: null, status: "Выдана", revision: 2, manual_operation_keys: [],
  document: { kit: {}, operations: [], warnings: [], build_config },
  created_at: "2026-10-05T10:00:00+02:00", updated_at: "2026-10-05T10:00:00+02:00", issued_at: "2026-10-05T10:00:00+02:00", ...patch,
});
const DRAFT: Partial<ProjectTechcard> = { status: "Черновик", revision: 0, issued_at: null };
/** Сборка с операциями, которых генератор не делает: столько же пунктов «проверьте». */
const withExtra = (config: Record<string, unknown>, count: number) => ({ ...config, ops: [...(config.ops as object[]), ...Array.from({ length: count }, (_, i) => ({ type: "custom", opKey: `extra${i}`, label: `Операция демо ${i + 1}` }))] });

// Подгонка формы ограничена и временем: часы стоят — на занятой машине она та же.
beforeEach(() => { const now = Date.now(); vi.spyOn(Date, "now").mockReturnValue(now); });
afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); });
function mockApi(templates: object[] = []) {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    const body = path.split("?")[0] === "/api/techcards/templates" ? { metadata: null, items: templates }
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
  expect(screen.getByText(/^Форма восстановлена из выданной ЭТК\. Что изменится в ЭТК/)).toBeInTheDocument();
});

it("a long not-restored list is shown in full, never «и ещё N»", async () => {
  mockApi();
  const config = formConfig(data, issuedForm())!;
  render(<TcGenerator card={card(withExtra(config, 8))} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kit} />);
  expect(await screen.findByText(/^Форма восстановлена из выданной ЭТК\. Проверьте перед выпуском 8 пунктов — список ниже\.$/)).toBeInTheDocument();
  expect(screen.getByText("Что проверить")).toBeInTheDocument();
  for (let i = 1; i <= 8; i++) expect(screen.getByText(`Операция «Операция демо ${i}» не повторяется`)).toBeInTheDocument();
  expect(screen.queryByText(/и ещё/)).not.toBeInTheDocument();
});

const TO_CHECK = "Форма восстановлена из выданной ЭТК. Проверьте перед выпуском: операция «Операция демо 1» не повторяется.";
const WAIT = "Восстанавливаю форму из выданной ЭТК…";
/** Пока форма подбирается — одна эта строка, без полей. Смотрится сразу обо всём: после ожидания подгонка уже могла кончиться. */
const waiting = (text = WAIT) => waitFor(() => { screen.getByText(text); expect(screen.queryByLabelText("Длина кабеля 1")).toBeNull(); });

it("what to check stays under the draft of the form, and «Отбросить» returns the form of the card — until the revision is issued", async () => {
  mockApi();
  const issued = card(withExtra(formConfig(data, issuedForm())!, 1));
  const view = (of: ProjectTechcard) => <TcGenerator card={of} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kit} userId="u1" />;
  const first = render(view(issued));
  expect(await screen.findByText(TO_CHECK)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Длина кабеля 1"), { target: { value: "500" } });
  expect(screen.getByText(TO_CHECK)).toBeInTheDocument();
  first.unmount();

  // Вкладку переключили: форма открывается из черновика — с тем же «проверьте».
  // Форма карты подбирается и под черновиком (до 4 с): это видно, а не выглядит зависшим экраном.
  const second = render(view(issued));
  await waiting();
  expect(await screen.findByLabelText("Длина кабеля 1")).toHaveValue("500");
  expect(screen.queryByText(WAIT)).not.toBeInTheDocument();
  expect(await screen.findByText(TO_CHECK)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Отбросить" }));
  expect(screen.getByLabelText("Длина кабеля 1")).toHaveValue("420");
  expect(screen.getAllByDisplayValue("XS26").length).toBeGreaterThan(0); // форма карты, а не засев по составу: обозначения — только в сборке
  expect(screen.getByText(TO_CHECK)).toBeInTheDocument();

  second.rerender(view({ ...issued, revision: 3 }));
  expect(screen.queryByText(/Проверьте перед выпуском/)).not.toBeInTheDocument();
});

it("a draft sheet built from the restored form remembers what to check; the issued one does not ask any more", async () => {
  const codes = ["CUT_WIRE+2strip", "PRS_НКИ/НВИ/РПИ"];
  mockApi(codes.map((code) => ({ id: code, code, title: `${code} | ${code}`, name: code, category: code.startsWith("PRS") ? "Опрессовка наконечников" : "Резка", steps: 1, tooling: 1 })));
  const onBuild = vi.fn().mockResolvedValue(true);
  const cards = codes.map((code) => ({ id: code, title: `${code} | ${code}`, category: code.startsWith("PRS") ? "Опрессовка наконечников" : "Резка" }));
  const config = withExtra(formConfig({ ...data, templates: cards }, issuedForm())!, 1), BUILT = TO_CHECK.replace("выданной", "собранной");
  const first = render(<TcGenerator card={card(config, DRAFT)} busy={false} onBuild={onBuild} onDiscard={vi.fn()} kit={kit} />);
  await waiting(WAIT.replace("выданной", "собранной"));
  expect(await screen.findByText(BUILT)).toBeInTheDocument();
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 250)); });
  toCheck();
  fireEvent.click(await screen.findByRole("button", { name: "Сохранить черновик ЭТК" }));
  await waitFor(() => expect(onBuild).toHaveBeenCalledTimes(1));
  const saved = onBuild.mock.calls[0][0] as Record<string, unknown>;
  expect(snapshotFromConfig(saved)!.lost).toEqual(["операция «Операция демо 1» не повторяется"]);
  first.unmount();

  // Сборки, с которой форму сверяли, больше нет — список едет со снимком, пока ЭТК не выпущена.
  const second = render(<TcGenerator card={card(saved, DRAFT)} busy={false} onBuild={onBuild} onDiscard={vi.fn()} kit={kit} />);
  expect(await screen.findByText(BUILT)).toBeInTheDocument();
  second.unmount();
  render(<TcGenerator card={card(saved)} busy={false} onBuild={onBuild} onDiscard={vi.fn()} kit={kit} />);
  await screen.findAllByRole("tab");
  expect(screen.queryByText(/Форма восстановлена/)).not.toBeInTheDocument();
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
