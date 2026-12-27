import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { BOX_HINTS, QcDecisionWindow, QcRejectWindow, SHOP_HINTS, useAsIsRefusal } from "./QcRejectWindow";
import { qualityApi, type QcBatchAcceptDefect, type QcBoardGroup, type QcBoardItem, type QcItemCard } from "./qualityApi";

const planDefects: QcItemCard["defects"] = [
  { code: "5.8.1", section: "5.8", designation: "СТО ФРАК-003-2026", defect: "КСВН вне нормы", criterion: "КСВН выше нормы", class: "Критический" },
];
const catalogue: QcBatchAcceptDefect[] = [
  { code: "5.8.1", name: "КСВН вне нормы", class: "Критический", action: "Переделать", decision: "rework", quick: true },
  { code: "5.2.3", name: "Порез диэлектрика", class: "Значительный", action: "Брак, изолятор", decision: "reject", quick: true },
  { code: "4.13.1", name: "Обрыв, КЗ", class: "Критический", action: "Переделать", decision: "rework", quick: false },
];
const sto = { designation: "СТО ФРАК-003-2026", revision: "1", title: "" };
const NUMBER = "FRX.831К.КБ1.3";

const show = (prefill?: Parameters<typeof QcRejectWindow>[0]["prefill"]) => {
  vi.spyOn(qualityApi, "defectCatalogue").mockResolvedValue({ defects: catalogue });
  const submit = vi.fn(); const close = vi.fn();
  render(<QcRejectWindow serialId="s3" number={NUMBER} defects={planDefects} sto={sto} prefill={prefill} busy={false} error="" close={close} submit={submit} />);
  return { submit, close };
};

afterEach(() => { vi.restoreAllMocks(); });

it("records an STO defect and an own one with a required place for each", async () => {
  const { submit } = show();
  const record = screen.getByRole("button", { name: "Записать брак" });
  expect(record).toBeDisabled();
  fireEvent.click(await screen.findByRole("button", { name: /5\.2\.3/ }));
  expect(record).toBeDisabled();   // без «где и что именно»
  fireEvent.change(screen.getByLabelText(`Где дефект 1: ${NUMBER}`), { target: { value: "конец А" } });
  expect(screen.getByText("Значительный")).toBeInTheDocument();
  expect(record).toBeEnabled();
  fireEvent.click(screen.getByRole("button", { name: "+ ещё дефект" }));
  fireEvent.click(screen.getByRole("button", { name: "Другая причина…" }));
  fireEvent.change(screen.getByLabelText("Своя причина дефекта"), { target: { value: "Нет заглушки" } });
  fireEvent.click(screen.getByRole("button", { name: "Добавить" }));
  expect(record).toBeDisabled();   // у второго дефекта места ещё нет
  fireEvent.change(screen.getByLabelText(`Где дефект 2: ${NUMBER}`), { target: { value: "разъём Х2" } });
  fireEvent.click(record);
  expect(submit).toHaveBeenCalledWith([{ code: "5.2.3", location: "конец А" }, { code: null, name: "Нет заглушки", location: "разъём Х2" }]);
});

it("prefills the failed VSWR defect with the measured value as its place and offers all STO defects", async () => {
  const { submit } = show({ code: "5.8.1", description: "КСВН 2,31 при 9 400 МГц > 1,99" });
  expect(screen.getByLabelText(`Где дефект 1: ${NUMBER}`)).toHaveValue("КСВН 2,31 при 9 400 МГц > 1,99");
  const list = await screen.findByLabelText("Все дефекты СТО по операциям задания");
  await waitFor(() => expect(document.querySelectorAll("#qcr-sto option")).toHaveLength(3));
  fireEvent.change(list, { target: { value: "4.13.1 Обрыв, КЗ" } });   // заменяет первый дефект, место остаётся
  expect(within(screen.getByRole("list")).getByText("4.13.1 Обрыв, КЗ")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Записать брак" }));
  expect(submit).toHaveBeenCalledWith([{ code: "4.13.1", location: "КСВН 2,31 при 9 400 МГц > 1,99" }]);
});

it("works from the plan defects while the catalogue has not arrived", () => {
  vi.spyOn(qualityApi, "defectCatalogue").mockRejectedValue(new Error("offline"));
  render(<QcRejectWindow serialId="s3" number={NUMBER} defects={planDefects} sto={sto} busy={false} error="" close={vi.fn()} submit={vi.fn()} />);
  expect(screen.getByRole("button", { name: "Записать брак" })).toBeDisabled();
  expect(document.querySelectorAll("#qcr-sto option")).toHaveLength(1);
});

it("rework mode needs at least one defect with a place, shows no class and says «На доработку»", async () => {
  vi.spyOn(qualityApi, "defectCatalogue").mockResolvedValue({ defects: catalogue });
  const submit = vi.fn();
  render(<QcRejectWindow mode="rework" serialId="s3" number={NUMBER} defects={planDefects} sto={sto} busy={false} error="" close={vi.fn()} submit={submit} />);
  expect(screen.getByRole("dialog", { name: `На доработку · ${NUMBER}` })).toBeInTheDocument();
  const send = screen.getByRole("button", { name: "Отправить на доработку" });
  expect(send).toBeDisabled();
  fireEvent.click(await screen.findByRole("button", { name: /5\.2\.3/ }));
  expect(screen.queryByText("Значительный")).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText(`Где дефект 1: ${NUMBER}`), { target: { value: "конец А" } });
  fireEvent.click(send);
  expect(submit).toHaveBeenCalledWith([{ code: "5.2.3", location: "конец А" }]);
});

const boxReject = (character: string): QcBoardGroup => ({ key: "inspection:r1", column: "rejected", kind: "box_reject", control: "", handed_at: null, items: [], vswr: null,
  task: { id: "t1", number: "ПЗ-1", project: "614К.1", item: "614К.1.КБ1", name: "Жгут", quantity: 50 },
  rejection: { id: "r1", defect_number: "Б-000001-8", rejected: 2, character, description: "конец А", inspector: "Иванова", box: "К-1" } });

it("offers «Использовать как есть» only where the STO class allows it, with the reason when it does not", () => {
  // Брак коробки: без кода СТО — нельзя; с кодом — класс решает сервер.
  expect(useAsIsRefusal(boxReject("Царапина изоляции"))).toBe("Нельзя: нет кода дефекта СТО");
  expect(useAsIsRefusal(boxReject("4.6.16 Трубка-маркер: вмятины"))).toBe("");
  // Изделие: каждый дефект — с кодом и малозначительный.
  const item = { defects: [{ code: "4.6.16", name: "Вмятины", class: "Малозначительный", location: "А" }] } as QcBoardItem;
  expect(useAsIsRefusal(boxReject(""), item)).toBe("");
  const heavy = { defects: [...item.defects!, { code: "5.8.1", name: "КСВН вне нормы", class: "Критический", location: "Б" }] } as QcBoardItem;
  expect(useAsIsRefusal(boxReject(""), heavy)).toMatch(/5\.8\.1 КСВН вне нормы — критический/);
  // Брак цеха — правила нет.
  expect(useAsIsRefusal({ ...boxReject(""), kind: "defect", rejection: undefined })).toBe("");

  const submit = vi.fn();
  render(<QcDecisionWindow group={boxReject("Царапина")} busy={false} error="" close={vi.fn()} submit={submit} />);
  const asIs = screen.getByRole("radio", { name: /Использовать как есть/ });
  expect(asIs).toBeDisabled();
  // Порядок в строке: радио, название, затем пояснение второй строкой; основание запрета — раскрытием.
  const option = asIs.closest(".qcd-option")!;
  expect([...option.querySelectorAll("input, b, small, details")].map((node) => node.tagName)).toEqual(["INPUT", "B", "SMALL", "DETAILS"]);
  expect(asIs.nextElementSibling).toHaveTextContent("Использовать как есть");
  expect(within(option as HTMLElement).getByText("Нельзя: нет кода дефекта СТО")).toHaveClass("tone-danger");
  expect(within(option as HTMLElement).getByText("Основание").closest("details")).not.toHaveAttribute("open");
  // Пояснения брака коробки — только то, что программа делает сегодня (координатор 22.12; журнал брака коробки
  // 0269): «Доработка» не выбывает из тиража — КБ не готов, пока штуки на доработке. Без обещаний будущих шагов.
  expect(screen.getByText(BOX_HINTS["Доработка"])).toBeInTheDocument();
  expect(BOX_HINTS["Доработка"]).toBe("штуки возвращаются монтажнику; КБ не готов, пока они на доработке");
  expect(screen.queryByText(/выбывшими из тиража/)).not.toBeInTheDocument();
  for (const hint of Object.values(BOX_HINTS)) expect(hint).not.toMatch(/появится|следующим шагом|пока не ведётся|не списан/);
  expect(screen.getByText(BOX_HINTS["Списание"])).toBeInTheDocument();
  expect(BOX_HINTS["Списание"]).toBe("штуки списаны и выбывают из тиража КБ");
  // Шаг T2: «как есть» принимает штуки новой коробкой через проверки ОТК — пояснение говорит это, без обещания паспорта.
  expect(BOX_HINTS["Использовать как есть"]).toBe("штуки принимаются новой коробкой; паспорта — после обычных проверок ОТК (класс дефекта, годный замер КСВН). Проверка не пройдёт — решение не запишется");
  fireEvent.click(screen.getByRole("radio", { name: /Списание/ }));
  fireEvent.change(screen.getByLabelText("Акт для Б-000001-8"), { target: { value: "Акт 1" } });
  fireEvent.click(screen.getByRole("button", { name: "Принять решение" }));
  expect(submit).toHaveBeenCalledWith("Списание", "Акт 1");
});

it("explains a shop reject's decisions by what the shop can do with them", () => {
  const shop: QcBoardGroup = { ...boxReject(""), key: "defect:d1", kind: "defect", rejection: undefined,
    defect: { id: "d1", number: "Б-000003-4", version: 1, quantity: 1, character: "Царапина", description: "у разъёма", operator: "Смирнова" } };
  render(<QcDecisionWindow group={shop} busy={false} error="" close={vi.fn()} submit={vi.fn()} />);
  expect(screen.getByText(SHOP_HINTS["Доработка"])).toBeInTheDocument();
  expect(screen.getByRole("radio", { name: /Использовать как есть/ })).toBeEnabled();
});

// Обход 26.12.2026: КСВН и «Размеры» оба не годны — предложены оба, каждый под своим именем; контролёр убирает любой.
it("prefills a list of failed checks, each under its own name, and lets the inspector drop either of them", async () => {
  const both = [{ code: "5.8.1", description: "КСВН 2,31 при 9 400 МГц > 1,99" }, { code: null, name: "Размеры — не годно", description: "510 мм" }];
  const { submit } = show(both);
  const rows = () => within(screen.getByRole("list")).getAllByRole("listitem");
  expect(rows()).toHaveLength(2);
  expect(rows()[0]).toHaveTextContent("5.8.1 КСВН вне нормы");
  expect(rows()[1]).toHaveTextContent("Размеры — не годно");
  expect(screen.getByLabelText(`Где дефект 2: ${NUMBER}`)).toHaveValue("510 мм");
  fireEvent.click(screen.getByRole("button", { name: "Убрать дефект 5.8.1 КСВН вне нормы" }));
  fireEvent.click(screen.getByRole("button", { name: "Записать брак" }));
  expect(submit).toHaveBeenLastCalledWith([{ code: null, name: "Размеры — не годно", location: "510 мм" }]);
});

it("drops the size defect and keeps the VSWR one", () => {
  const { submit } = show([{ code: "5.8.1", description: "КСВН 2,31" }, { code: null, name: "Размеры — не годно", description: "510 мм" }]);
  fireEvent.click(screen.getByRole("button", { name: "Убрать дефект Размеры — не годно" }));
  fireEvent.click(screen.getByRole("button", { name: "Записать брак" }));
  expect(submit).toHaveBeenLastCalledWith([{ code: "5.8.1", location: "КСВН 2,31" }]);
});

it("names a single defect missing from the plan by the given name, and as before when no name is given", () => {
  const { submit } = show({ code: "4.1.1", name: "Размеры — не годно", description: "510 мм" });
  fireEvent.click(screen.getByRole("button", { name: "Записать брак" }));
  expect(submit).toHaveBeenLastCalledWith([{ code: null, name: "Размеры — не годно", location: "510 мм" }]);
  cleanup();
  const old = show({ code: "5.9.9", description: "2,31" });
  fireEvent.click(screen.getByRole("button", { name: "Записать брак" }));
  expect(old.submit).toHaveBeenLastCalledWith([{ code: null, name: "КСВН выше нормы", location: "2,31" }]);
});
