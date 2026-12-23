import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { EquipmentSetupPage } from "./EquipmentSetupPage";
import { EquipmentRecipeEditor } from "./EquipmentRecipeEditor";
import { EquipmentSetupTrials, checkedParameters, readiness, readinessText, showDeviation } from "./EquipmentSetupTrials";
import { EquipmentSetupForm } from "./EquipmentSetupForm";
import { overdueText, readyNote, setupOperationChoices } from "./EquipmentSetupPage";
import { equipmentSetupApi, type SetupRecipe, type SetupTask } from "./equipmentSetupApi";
import { productionApi } from "./api";

vi.mock("./equipmentSetupApi", () => ({ equipmentSetupApi: { viewer: vi.fn(), tasks: vi.fn(), machines: vi.fn(), operations: vi.fn(), assignmentContext: vi.fn(), recipes: vi.fn(), assign: vi.fn(), executors: vi.fn(), recipe: vi.fn(), trials: vi.fn(), transition: vi.fn(), publish: vi.fn(), recordTrial: vi.fn(), task: vi.fn() } }));
vi.mock("./api", async (original) => ({ ...await original<typeof import("./api")>(), productionApi: { list: vi.fn() } }));
const task: SetupTask = { id: "setup-1", version: 2, operation: { card_id: "card", card_revision: 3, production_task_id: "production", production_operation_id: "operation", etk_position: 2 }, operation_info: { label: "999К.4 · КБ1 · Резка с разделкой (А и В) · ЭТК 2, рев. 3", project: "999К.4", item: "КБ1", operation: "Резка с разделкой (А и В)", etk_position: 2, card_revision: 3 }, machine_id: "machine-1", technician_id: "person", recipe: { recipe_id: "recipe", version: 1 }, planned_start: "2026-11-04T08:00:00+01:00", planned_finish: "2026-11-04T09:00:00+01:00", created_at: "2026-11-03T08:00:00+01:00", updated_at: "2026-11-03T08:00:00+01:00", status: "InProgress", blocked_reason: "", blocked_machine_available: null };
const result = <T,>(items: T[]) => ({ items, limit: 100, offset: 0 });
beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(equipmentSetupApi.viewer).mockResolvedValue({ actor_id: "person", site: "ЦАР", can_assign: false, writable: true });
  vi.mocked(equipmentSetupApi.tasks).mockResolvedValue(result([task]));
  vi.mocked(equipmentSetupApi.machines).mockResolvedValue(result([{ id: "machine-1", name: "Автомат резки", model: "EW-1165", site: "ЦАР", inventory_number: "ОБ.027.2" }]));
  vi.mocked(equipmentSetupApi.executors).mockResolvedValue(result([{ id: "person", name: "Иван Петров", site: "ЦАР" }]));
  vi.mocked(equipmentSetupApi.trials).mockResolvedValue(result([]));
  vi.mocked(equipmentSetupApi.recipe).mockResolvedValue({ recipe_id: "recipe", version: 1, machine_id: "machine-1", title: "Ручная настройка", geometry: [{ label: "Длина", value: "325,00", unit: "мм", tolerance: "0,5" }], panel_settings: [{ label: "Скорость", value: "12", unit: "" }], source: "Панель станка", created_at: task.created_at, created_by: "person" });
  vi.mocked(productionApi.list).mockResolvedValue({ tasks: [], next_cursor: null });
});
it("shows inventory number, project and the operation name for a technician, with no production-list call", async () => {
  render(<EquipmentSetupPage />);
  expect(await screen.findByText("ОБ.027.2")).toBeInTheDocument();
  expect(screen.getByText("999К.4")).toBeInTheDocument();
  expect(screen.getByText("Резка с разделкой (А и В)")).toBeInTheDocument();
  expect(screen.queryByText(/Данные операции недоступны/)).not.toBeInTheDocument();
  expect(screen.queryByText("machine-1")).not.toBeInTheDocument();
  expect(productionApi.list).not.toHaveBeenCalled();
  expect(equipmentSetupApi.operations).not.toHaveBeenCalled();
  expect(screen.queryByRole("button", { name: "Назначить наладку" })).not.toBeInTheDocument();
});
it("has an explicit loading error instead of empty success", async () => {
  vi.mocked(equipmentSetupApi.tasks).mockRejectedValue(new Error("Нет связи"));
  render(<EquipmentSetupPage />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Нет связи");
});
it("marks an unfinished task past its window overdue, and only that one", () => {
  const now = Date.parse("2026-12-12T12:00:00+01:00");
  expect(overdueText({ ...task, planned_finish: "2026-12-12T09:00:00+01:00" }, now)).toBe("просрочено 3 ч");
  expect(overdueText({ ...task, planned_finish: "2026-12-10T09:00:00+01:00" }, now)).toBe("просрочено 2 д");
  expect(overdueText({ ...task, planned_finish: "2026-12-12T13:00:00+01:00" }, now)).toBe("");
  expect(overdueText({ ...task, status: "Ready", planned_finish: "2026-12-10T09:00:00+01:00" }, now)).toBe("");
});
it("publishes manual sections separately without guessed presets", async () => {
  vi.mocked(equipmentSetupApi.publish).mockResolvedValue({} as never);
  render(<EquipmentRecipeEditor machine={{ id: "ОБ.027.2", name: "Автомат", model: "EW-1165", site: "ЦАР" }} saved={vi.fn()} close={vi.fn()} />);
  fireEvent.change(screen.getByLabelText("Название рецепта"), { target: { value: "Ручная настройка" } });
  fireEvent.change(screen.getByLabelText("Источник настроек"), { target: { value: "Панель станка" } });
  fireEvent.change(screen.getByLabelText("Панель: параметр 1"), { target: { value: "Скорость" } });
  fireEvent.change(screen.getByLabelText("Панель: значение 1"), { target: { value: "12" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить версию" }));
  await waitFor(() => expect(equipmentSetupApi.publish).toHaveBeenCalled());
  expect(vi.mocked(equipmentSetupApi.publish).mock.calls[0][1]).toMatchObject({ geometry: [], panel_settings: [{ label: "Скорость", value: "12", unit: "", tolerance: "" }], expected_version: 0 });
});
const recipe: SetupRecipe = { recipe_id: "recipe", version: 1, machine_id: "machine-1", title: "Резка ПВАМ 0,35", source: "Панель станка", created_at: task.created_at, created_by: "person",
  geometry: [{ label: "Длина", value: "325,00", unit: "мм", tolerance: "0,5" }, { label: "Зачистка с начала", value: "6,00", unit: "мм", tolerance: "0,3" }, { label: "Комментарий", value: "A", unit: "" }],
  panel_settings: [{ label: "Скорость", value: "12", unit: "" }] };
const NOMINAL: Record<string, [number, number]> = { "Длина": [325, 0.5], "Зачистка с начала": [6, 0.3] };
/** A trial as the server returns it: the verdict and deviation are the server's (here computed the same way for the fixture). */
const trial = (label: string, value: string, at: string) => {
  const [nominal, tolerance] = NOMINAL[label] ?? [0, 0], deviation = Number(value.replace(",", ".")) - nominal;
  return { id: `${label}-${at}`, task_id: task.id, recipe_id: "recipe", recipe_version: 1, label, value, unit: "мм", measured_by: "person", measured_at: `2026-11-04T08:${at}:00+01:00`,
    nominal: String(nominal), tolerance: String(tolerance), deviation: `${deviation >= 0 ? "+" : "-"}${Math.abs(deviation).toFixed(2)}`, verdict: Math.abs(deviation) <= tolerance + 1e-9 ? "ok" as const : "bad" as const };
};
const noop = () => undefined;

it("checks only recipe parameters that carry a number and a tolerance", () => {
  expect(checkedParameters(recipe).map(item => item.label)).toEqual(["Длина", "Зачистка с начала"]);
});
it("only shows the server's deviation, with a comma and a real minus", () => {
  expect(showDeviation("+0.20")).toBe("+0,20");
  expect(showDeviation("-0.50")).toBe("−0,50");
});
it("never counts an out-of-tolerance or missing trial as passed", () => {
  const parameters = checkedParameters(recipe);
  expect(readiness(parameters, [])).toEqual({ total: 2, ok: 0, bad: 0, missing: 2 });
  expect(readinessText(readiness(parameters, [])).needsTrial).toBe(true);
  const bad = readiness(parameters, [trial("Длина", "325,2", "10"), trial("Зачистка с начала", "6,5", "11")]);
  expect(bad).toEqual({ total: 2, ok: 1, bad: 1, missing: 0 });
  expect(readinessText(bad).outOfTolerance).toBe(true);
  // the later trial of a parameter decides, the earlier one is history
  expect(readiness(parameters, [trial("Зачистка с начала", "6,5", "11"), trial("Зачистка с начала", "6,1", "15")]).ok).toBe(1);
  expect(readiness(parameters, [trial("Зачистка с начала", "6,1", "11"), trial("Зачистка с начала", "6,5", "15")]).bad).toBe(1);
});
it("builds the trial table from the recipe and states each verdict in words", async () => {
  vi.mocked(equipmentSetupApi.trials).mockResolvedValue(result([trial("Зачистка с начала", "6,5", "17"), trial("Длина", "325,2", "12")]));
  render(<EquipmentSetupTrials task={task} recipe={recipe} canRecord canConfirm onConfirm={noop} changed={noop} />);
  expect((await screen.findAllByText("+0,50")).length).toBe(2); // the row and the journal
  expect(screen.getAllByText("Вне допуска").length).toBeGreaterThan(0);
  expect(screen.getAllByText("В допуске").length).toBeGreaterThan(0);
  expect(screen.getByText(/вне допуска 1/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Подтвердить готовность, несмотря на выход за допуск" })).toBeEnabled();
});
it("does not offer readiness before the first trial", async () => {
  render(<EquipmentSetupTrials task={task} recipe={recipe} canRecord canConfirm onConfirm={noop} changed={noop} />);
  expect(await screen.findByText(/Подтвердить готовность можно после первой пробы/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Подтвердить готовность наладки" })).toBeDisabled();
});
it("records exact decimal text per parameter and keeps what was typed when the save is refused", async () => {
  vi.mocked(equipmentSetupApi.recordTrial).mockRejectedValue(new Error("Задание уже изменилось"));
  render(<EquipmentSetupTrials task={task} recipe={recipe} canRecord canConfirm onConfirm={noop} changed={noop} />);
  await screen.findByText("Нужно");
  fireEvent.change(screen.getByLabelText("Новая проба: Длина"), { target: { value: "325,2000" } });
  fireEvent.click(screen.getByRole("button", { name: "Записать пробы (1)" }));
  expect((await screen.findAllByRole("alert"))[0]).toHaveTextContent("Задание уже изменилось");
  expect(screen.getByLabelText("Новая проба: Длина")).toHaveValue("325,2000");
  expect(vi.mocked(equipmentSetupApi.recordTrial).mock.calls[0][2]).toEqual({ label: "Длина", value: "325.2000", unit: "мм" });
});
it("refuses a value out of bounds before it leaves the screen", async () => {
  render(<EquipmentSetupTrials task={task} recipe={recipe} canRecord canConfirm onConfirm={noop} changed={noop} />);
  await screen.findByText("Нужно");
  fireEvent.change(screen.getByLabelText("Новая проба: Длина"), { target: { value: "99999999999999999999,123456" } });
  fireEvent.click(screen.getByRole("button", { name: "Записать пробы (1)" }));
  expect(await screen.findByText("Не больше 1 000 000")).toBeInTheDocument();
  expect(equipmentSetupApi.recordTrial).not.toHaveBeenCalled();
});
it("records several typed trials in turn, each on the version the previous one produced", async () => {
  vi.mocked(equipmentSetupApi.recordTrial).mockResolvedValue({} as never);
  const changed = vi.fn();
  render(<EquipmentSetupTrials task={task} recipe={recipe} canRecord canConfirm onConfirm={noop} changed={changed} />);
  await screen.findByText("Нужно");
  fireEvent.change(screen.getByLabelText("Новая проба: Длина"), { target: { value: "325,2" } });
  fireEvent.change(screen.getByLabelText("Новая проба: Зачистка с начала"), { target: { value: "6,2" } });
  fireEvent.click(screen.getByRole("button", { name: "Записать пробы (2)" }));
  await waitFor(() => expect(changed).toHaveBeenCalled());
  expect(vi.mocked(equipmentSetupApi.recordTrial).mock.calls.map(call => call[0].version)).toEqual([2, 3]);
});

it("requires explicit physical machine and submits the pinned recipe and visible Moscow window", async () => {
  vi.mocked(equipmentSetupApi.assignmentContext).mockResolvedValue(result([{ id: task.machine_id, name: "Автомат", model: "", site: "ЦАР", inventory_number: "ОБ.027.2" }]));
  vi.mocked(equipmentSetupApi.recipes).mockResolvedValue(result([await equipmentSetupApi.recipe("recipe", 1)]));
  vi.mocked(equipmentSetupApi.assign).mockResolvedValue(task);
  render(<EquipmentSetupForm choices={[{ key: "operation", label: "Проект · Резка · ЭТК 2, рев. 3", operation: task.operation }]} saved={vi.fn()} close={vi.fn()} />);
  fireEvent.change(screen.getByLabelText("Операция со станком"), { target: { value: "operation" } });
  await screen.findByRole("option", { name: /ОБ.027.2 · Автомат/ });
  expect(screen.getByLabelText("Станок")).toHaveValue("");
  fireEvent.change(screen.getByLabelText("Станок"), { target: { value: task.machine_id } });
  await screen.findByRole("option", { name: "Ручная настройка · версия 1" });
  fireEvent.change(screen.getByLabelText("Наладчик"), { target: { value: "person" } });
  fireEvent.change(screen.getByLabelText("Ручной рецепт и версия"), { target: { value: "recipe:1" } });
  fireEvent.change(screen.getByLabelText("Начало наладки"), { target: { value: "2026-11-05T10:00" } });
  fireEvent.change(screen.getByLabelText("Окончание наладки"), { target: { value: "2026-11-05T11:00" } });
  fireEvent.click(screen.getByRole("button", { name: "Назначить на 05.11.2026" }));
  await waitFor(() => expect(equipmentSetupApi.assign).toHaveBeenCalled());
  expect(vi.mocked(equipmentSetupApi.assign).mock.calls[0][0]).toMatchObject({ operation: task.operation, machine_id: task.machine_id, recipe: task.recipe, planned_start: "2026-11-05T10:00:00+01:00", planned_finish: "2026-11-05T11:00:00+01:00" });
});

it("block requires separate explicit machine availability and retains task version", async () => {
  vi.mocked(equipmentSetupApi.transition).mockResolvedValue({ ...task, version: 3, status: "Blocked", blocked_reason: "Проверка оснастки", blocked_machine_available: false });
  render(<EquipmentSetupPage />);
  fireEvent.click(await screen.findByText("ОБ.027.2"));
  fireEvent.click(await screen.findByRole("button", { name: "Заблокировать" }));
  expect(screen.getByLabelText("Станок доступен другим работам?")).toHaveValue("");
  fireEvent.change(screen.getByLabelText("Причина блокировки"), { target: { value: "Проверка оснастки" } });
  fireEvent.change(screen.getByLabelText("Станок доступен другим работам?"), { target: { value: "no" } });
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить блокировку" }));
  await waitFor(() => expect(equipmentSetupApi.transition).toHaveBeenCalled());
  expect(vi.mocked(equipmentSetupApi.transition).mock.calls[0]).toEqual([task, "block", expect.any(String), "Проверка оснастки", false]);
});

it("saving a nested recipe never submits the filled assignment form", async () => {
  const recipe = await equipmentSetupApi.recipe("recipe", 1);
  vi.mocked(equipmentSetupApi.assignmentContext).mockResolvedValue(result([{ id: task.machine_id, name: "Автомат", model: "", site: "ЦАР", inventory_number: "ОБ.027.2" }]));
  vi.mocked(equipmentSetupApi.recipes).mockResolvedValue(result([recipe]));
  vi.mocked(equipmentSetupApi.publish).mockResolvedValue({ ...recipe, recipe_id: "new-recipe" });
  render(<EquipmentSetupForm choices={[{ key: "operation", label: "Резка · ЭТК 2, рев. 3", operation: task.operation }]} saved={vi.fn()} close={vi.fn()} />);
  fireEvent.change(screen.getByLabelText("Операция со станком"), { target: { value: "operation" } });
  await screen.findByRole("option", { name: /ОБ.027.2 · Автомат/ });
  fireEvent.change(screen.getByLabelText("Станок"), { target: { value: task.machine_id } });
  await screen.findByRole("option", { name: "Ручная настройка · версия 1" });
  fireEvent.change(screen.getByLabelText("Наладчик"), { target: { value: "person" } });
  fireEvent.change(screen.getByLabelText("Ручной рецепт и версия"), { target: { value: "recipe:1" } });
  fireEvent.click(screen.getByRole("button", { name: "Создать ручной рецепт" }));
  fireEvent.change(screen.getByLabelText("Название рецепта"), { target: { value: "Новый рецепт" } });
  fireEvent.change(screen.getByLabelText("Источник настроек"), { target: { value: "Запись оператора" } });
  fireEvent.change(screen.getByLabelText("Панель: параметр 1"), { target: { value: "Поле" } });
  fireEvent.change(screen.getByLabelText("Панель: значение 1"), { target: { value: "12" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить версию" }));
  await waitFor(() => expect(equipmentSetupApi.publish).toHaveBeenCalledTimes(1));
  await waitFor(() => expect(screen.queryByLabelText("Название рецепта")).not.toBeInTheDocument());
  expect(equipmentSetupApi.assign).not.toHaveBeenCalled();
  expect(screen.getByLabelText("Ручной рецепт и версия")).toHaveValue("new-recipe:1");
});

it("view-as has no mutation controls even when server reports assignment capability", async () => {
  vi.mocked(equipmentSetupApi.viewer).mockResolvedValue({ actor_id: "person", site: "ЦАР", can_assign: true, writable: false });
  render(<EquipmentSetupPage />);
  fireEvent.click(await screen.findByText("ОБ.027.2"));
  await screen.findByText("Ручная настройка · версия 1");
  expect(screen.queryByRole("button", { name: "Назначить наладку" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Подтвердить готовность наладки" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Записать пробы/ })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Отменить наладку" })).not.toBeInTheDocument();
});

const operation = (id: string, project: string, name: string) => ({ label: `${project} · КБ1 · ${name} · ЭТК 2, рев. 3`, project, item: "КБ1", operation: name, etk_position: 2, card_revision: 3, card_id: "card", production_task_id: id, production_operation_id: `${id}-op` });
it("offers only the machine operations the server lists, and loads later pages without replacing the first", async () => {
  vi.mocked(equipmentSetupApi.viewer).mockResolvedValue({ actor_id: "person", site: "ЦАР", can_assign: true, writable: true });
  vi.mocked(equipmentSetupApi.operations).mockResolvedValueOnce({ items: [operation("first", "ПЕРВЫЙ", "Резка")], limit: 1, next_cursor: "cursor-1" }).mockResolvedValueOnce({ items: [operation("second", "ВТОРОЙ", "Разделка")], limit: 100, next_cursor: null });
  render(<EquipmentSetupPage />);
  fireEvent.click(await screen.findByRole("button", { name: "Назначить наладку" }));
  expect(await screen.findByRole("option", { name: /ПЕРВЫЙ/ })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Ещё операции" }));
  await screen.findByRole("option", { name: /ВТОРОЙ/ });
  expect(screen.getByRole("option", { name: /ПЕРВЫЙ/ })).toBeInTheDocument();
  expect(equipmentSetupApi.operations).toHaveBeenLastCalledWith("cursor-1");
  expect(productionApi.list).not.toHaveBeenCalled();
  expect(setupOperationChoices([operation("x", "П", "Резка")])[0].operation).toMatchObject({ production_task_id: "x", production_operation_id: "x-op", etk_position: 2 });
});
it("lists machines by inventory number and warns when the operator sets the machine up himself", async () => {
  vi.mocked(equipmentSetupApi.assignmentContext).mockResolvedValue(result([{ id: "unit-uuid-1", name: "Станок резки", model: "", site: "ЦАР", inventory_number: "ОБ.094", operator_set: true }, { id: "unit-uuid-2", name: "Станок резки", model: "", site: "ЦАР", inventory_number: "ОБ.095", operator_set: false }]));
  render(<EquipmentSetupForm choices={[{ key: "operation", label: "Проект · Резка · ЭТК 2, рев. 3", operation: task.operation }]} saved={vi.fn()} close={vi.fn()} />);
  fireEvent.change(screen.getByLabelText("Операция со станком"), { target: { value: "operation" } });
  await screen.findByRole("option", { name: "ОБ.094 · Станок резки · ЦАР" });
  expect(screen.queryByRole("option", { name: /unit-uuid/ })).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Станок"), { target: { value: "unit-uuid-2" } });
  expect(screen.queryByText(/налаживает оператор/)).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Станок"), { target: { value: "unit-uuid-1" } });
  expect(await screen.findByText(/Этот станок налаживает оператор \(БД.ОБ\)/)).toBeInTheDocument();
});
it("says an operation without a machine needs no setup instead of the raw refusal", async () => {
  const { ApiError } = await import("./api");
  vi.mocked(equipmentSetupApi.assignmentContext).mockRejectedValue(new ApiError("У оборудования ЭТК не указан инвентарный номер", 409));
  render(<EquipmentSetupForm choices={[{ key: "operation", label: "Проект · Надеть крышку · ЭТК 5, рев. 3", operation: task.operation }]} saved={vi.fn()} close={vi.fn()} />);
  fireEvent.change(screen.getByLabelText("Операция со станком"), { target: { value: "operation" } });
  expect(await screen.findByRole("alert")).toHaveTextContent("Эта операция без станка — наладка не нужна");
});

it("shows the server's reason for an operation that can't take setup as is, not a generic «not found»", async () => {
  const { ApiError } = await import("./api");
  vi.mocked(equipmentSetupApi.assignmentContext).mockRejectedValue(new ApiError("Площадка не определена — назначьте исполнителя или выберите станок", 409));
  render(<EquipmentSetupForm choices={[{ key: "operation", label: "Проект · Резка · ЭТК 2, рев. 3", operation: task.operation }]} saved={vi.fn()} close={vi.fn()} />);
  fireEvent.change(screen.getByLabelText("Операция со станком"), { target: { value: "operation" } });
  expect(await screen.findByRole("alert")).toHaveTextContent(/^Площадка не определена — назначьте исполнителя или выберите станок$/);
  expect(screen.queryByText(/не найдена/)).not.toBeInTheDocument();
  expect(screen.queryByText(/нет подтверждённых станков/)).not.toBeInTheDocument();
});

it("asks for a short reason before confirming readiness out of tolerance, and sends it as an override", async () => {
  vi.mocked(equipmentSetupApi.trials).mockResolvedValue(result([trial("Длина", "325,2", "12"), trial("Зачистка с начала", "6,5", "17")]));
  const confirm = vi.fn();
  render(<EquipmentSetupTrials task={task} recipe={recipe} canRecord canConfirm onConfirm={confirm} changed={noop} />);
  fireEvent.click(await screen.findByRole("button", { name: "Подтвердить готовность, несмотря на выход за допуск" }));
  expect(confirm).not.toHaveBeenCalled();
  const send = screen.getByRole("button", { name: "Подтвердить с выходом за допуск" });
  expect(send).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Причина выхода за допуск"), { target: { value: "Допуск КД шире" } });
  fireEvent.click(send);
  expect(confirm).toHaveBeenCalledWith("Допуск КД шире");
});
it("confirms without a reason when every parameter is in tolerance", async () => {
  vi.mocked(equipmentSetupApi.trials).mockResolvedValue(result([trial("Длина", "325,2", "12"), trial("Зачистка с начала", "6,1", "17")]));
  const confirm = vi.fn();
  render(<EquipmentSetupTrials task={task} recipe={recipe} canRecord canConfirm onConfirm={confirm} changed={noop} />);
  fireEvent.click(await screen.findByRole("button", { name: "Подтвердить готовность наладки" }));
  expect(confirm).toHaveBeenCalledWith();
});
it("words how the readiness was confirmed: by trials, by the machine's configuration, with or without an override", () => {
  const base = { by: "trials" as const, who: "Волков Дмитрий", at: "2026-11-04T09:00:00+01:00", reason: "", out_of_tolerance: [], without_trials: [], verdicts: [], override: false };
  expect(readyNote(null)).toBe("");
  expect(readyNote({ ...base, override: true, reason: "Допуск КД шире", out_of_tolerance: ["Зачистка с начала"] })).toMatch(/^Готовность подтверждена с выходом за допуск: Зачистка с начала — Допуск КД шире \(Волков Дмитрий, /);
  expect(readyNote(base)).toMatch(/^Готовность подтверждена: все проверяемые параметры в допуске \(Волков Дмитрий/);
  expect(readyNote({ ...base, by: "configuration", without_trials: ["Длина провода", "Зачистка с начала"] })).toMatch(/^Готовность по настройке станка, без проб: длина провода, зачистка с начала \(Волков Дмитрий, /);
  expect(readyNote({ ...base, by: "configuration" })).toMatch(/^Готовность по настройке станка, пробы: все в допуске \(Волков Дмитрий/);
});
it("keeps the row's label when a write comes back without one, instead of showing an unknown operation", async () => {
  vi.mocked(equipmentSetupApi.transition).mockResolvedValue({ ...task, version: 3, status: "Blocked", blocked_reason: "Нет ножей", blocked_machine_available: true, operation_info: null, refresh: true });
  vi.mocked(equipmentSetupApi.viewer).mockResolvedValue({ actor_id: "person", site: "ЦАР", can_assign: false, writable: true });
  render(<EquipmentSetupPage />);
  fireEvent.click(await screen.findByText("ОБ.027.2"));
  fireEvent.click(await screen.findByRole("button", { name: "Заблокировать" }));
  fireEvent.change(screen.getByLabelText("Причина блокировки"), { target: { value: "Нет ножей" } });
  fireEvent.change(screen.getByLabelText("Станок доступен другим работам?"), { target: { value: "yes" } });
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить блокировку" }));
  await waitFor(() => expect(equipmentSetupApi.transition).toHaveBeenCalled());
  expect((await screen.findAllByText("Резка с разделкой (А и В)")).length).toBeGreaterThan(0);
  expect(screen.queryByText(/Операция недоступна/)).not.toBeInTheDocument();
});
