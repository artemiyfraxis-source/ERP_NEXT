import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { DELIVERY_FIELDS, type DeliveryValues, type ItemAddressee } from "./api";
import { IntakeCardWindow } from "./IntakeCardWindow";
import { IntakeProjectBlocks } from "./IntakeProjectBlocks";

afterEach(() => cleanup());

/* Владелец 10.12.2026: «почему нет везде нижней таблицы с данными?» — четыре блока данных во всех окнах карточки доски. */
const kb = (index: string, extra: Record<string, unknown> = {}) => ({
  item_index: index, name: "Жгут", unit: "шт", needed: "10", launched: "10", delivered: "6", accepted: "0", packed: "0", remaining: "10",
  pack_permission_remaining: "0", tasks: [], ...extra,
});
const RIGHTS = { canEdit: true, canHistory: false, canWarehouse: true, canRollback: false };
const delivery = (over: Record<string, unknown> = {}) => ({ receiver: "ООО Заказчик", contact: "Иван", phone: "+7 900 555-01-91", shipping_point: "Тула, Ленина 1",
  terms: "ДОСТАВКА ТК", carrier: "СДЭК", upd_type: "ЭДО", ...over });
const item = (index: string): ItemAddressee => ({ project: "663К.1", item_index: index, version: 1, name: "Жгут", overrides: {}, updated_by: "", updated_at: null,
  effective: delivery() as never, provenance: Object.fromEntries(DELIVERY_FIELDS.map((key) => [key, "project"])) as ItemAddressee["provenance"] });
const card = (over: Record<string, unknown>) => ({ id: "c", project: "663К.1", customer: "Заказчик", blockers: [], action: null, shipment: undefined, ...over }) as never;

function show(cardValue: never, props: Record<string, unknown> = {}) {
  const handlers = { onAccept: vi.fn(), onAction: vi.fn(), onDelivery: vi.fn(), onReload: vi.fn(), close: vi.fn() };
  render(<IntakeCardWindow card={cardValue} rights={RIGHTS} focus={null} busy={false} docLink={() => null} piecesReady={(row) => Number(row.delivered) - Number(row.accepted)}
    shares={() => []} onShipment={vi.fn()} onConflict={vi.fn()} onRollback={vi.fn()} onPrintLabel={vi.fn()}
    groups={[{ delivery: delivery(), items: ["КБ1", "КБ2"] }] as never} deliveryItems={[item("КБ1"), item("КБ2")]} projectCard={{ project: "663К.1", version: 1, plan_date: "2026-12-20", note: "Хрупкое", ...delivery() } as never} {...handlers} {...props} />);
  return handlers;
}

it("трек проекта: перевозчику — «после УПД», нашему курьеру, Яндекс Доставке и самовывозу — «не нужен»", () => {
  for (const [terms, carrier, words] of [["ДОСТАВКА ТК", "СДЭК", "после УПД"], [null, "", "после УПД"], ["ДОСТАВКА ТК", "Курьер (наш)", "не нужен"], ["ДОСТАВКА ТК", "Яндекс Доставка", "не нужен"], ["САМОВЫВОЗ", "", "не нужен"]] as const) {
    const view = render(<IntakeProjectBlocks groups={[{ delivery: delivery({ terms, carrier }) as unknown as DeliveryValues, items: ["КБ1"] }]} projectCard={null} canEdit={false} onEditDelivery={vi.fn()} onEditPlan={vi.fn()} />);
    expect(screen.getByText("Трек-номер").parentElement).toHaveTextContent(`Трек-номер${words}`);
    view.unmount();
  }
});

it("окно «Принято» без отправки показывает те же четыре блока с честными пустыми местами и «Редактировать»", () => {
  const handlers = show(card({ column: "accepted", group: "accepted", kbs: [kb("КБ1", { accepted: "10" }), kb("КБ2", { accepted: "10" })], started: [],
    action: { id: "permit", label: "Разрешить упаковку…" } }));
  for (const title of ["Документы", "Доставка", "Получатель", "Срок и комментарии"]) expect(screen.getByRole("region", { name: title })).toBeInTheDocument();
  const place = screen.getByRole("region", { name: "Получатель" });
  expect(within(place).getByText("+7 900 555-01-91")).toBeInTheDocument();
  expect(within(place).getByText("Тула, Ленина 1")).toBeInTheDocument();
  expect(within(screen.getByRole("region", { name: "Документы" })).getAllByText("после упаковки")).toHaveLength(2);  // PL и DN; № и файл УПД вносят до отгрузки
  expect(within(screen.getByRole("region", { name: "Доставка" })).getByText("СДЭК")).toBeInTheDocument();
  expect(within(screen.getByRole("region", { name: "Доставка" })).getByText("после УПД")).toBeInTheDocument();
  expect(within(screen.getByRole("region", { name: "Срок и комментарии" })).getByText("Хрупкое")).toBeInTheDocument();
  // «Редактировать» открывает форму на месте тела окна — не вторым слоем; «Отмена» возвращает к карточке.
  fireEvent.click(screen.getByRole("button", { name: "Редактировать: Доставка" }));
  expect(screen.getAllByRole("dialog")).toHaveLength(1);
  expect(screen.getByLabelText("Способ доставки")).toBeInTheDocument();
  expect(screen.queryByRole("region", { name: "Получатель" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
  expect(screen.getByRole("region", { name: "Получатель" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Редактировать: Срок и комментарии" }));
  expect(screen.getAllByRole("dialog")).toHaveLength(1);
  expect(screen.getByLabelText("Срок")).toHaveValue("2026-12-20");
  expect(screen.getByLabelText("Комментарий для склада")).toHaveValue("Хрупкое");
  fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
  expect(handlers.onDelivery).not.toHaveBeenCalled();
  expect(screen.queryByRole("button", { name: "Доставка КБ…" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Закрыть" })).toBeNull();
  expect(screen.getByRole("button", { name: "Закрыть окно" })).toBeInTheDocument();
});

it("разная доставка у КБ одного проекта показана по группам, а не одним значением", () => {
  show(card({ column: "accepted", group: "accepted", kbs: [kb("КБ3"), kb("КБ7")], started: [] }), {
    groups: [{ delivery: delivery(), items: ["КБ3"] }, { delivery: delivery({ carrier: "Деловые линии", shipping_point: "Казань" }), items: ["КБ7"] }],
  });
  expect(screen.getByRole("region", { name: "Доставка КБ3" })).toBeInTheDocument();
  expect(within(screen.getByRole("region", { name: "Доставка КБ7" })).getByText("Деловые линии")).toBeInTheDocument();
  expect(screen.getAllByRole("region", { name: "Срок и комментарии" })).toHaveLength(1);
});

it("окно «Производство»: «Принять…» в строке КБ и одна общая кнопка только при двух и более отмеченных", () => {
  const rows = [kb("КБ1"), kb("КБ2")];
  const handlers = show(card({ column: "production", group: "started", kbs: rows, started: rows, action: { id: "accept", label: "Принять КБ1…" } }));
  expect(screen.getAllByRole("button", { name: /^Принять КБ/ })).toHaveLength(2);
  expect(screen.queryByRole("button", { name: "Принять КБ1…" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Принять КБ2" }));
  expect(handlers.onAccept).toHaveBeenCalledWith([rows[1]]);
  const bulk = screen.getByRole("button", { name: "Принять выбранные · 2 КБ" });
  fireEvent.click(bulk);
  expect(handlers.onAccept).toHaveBeenLastCalledWith(rows);
  fireEvent.click(screen.getByRole("checkbox", { name: "Отметить КБ2" }));
  expect(screen.queryByRole("button", { name: /Принять выбранные/ })).toBeNull();
});

it("«Принято»: «Разрешить…» в строке КБ; общая кнопка внизу — только при двух и более КБ", () => {
  const waiting = (index: string) => kb(index, { accepted: "10", pack_permission_remaining: "0" });
  const one = show(card({ column: "accepted", group: "accepted", kbs: [waiting("КБ1")], started: [], action: { id: "permit", label: "Разрешить упаковку…" } }));
  fireEvent.click(screen.getByRole("button", { name: "Разрешить упаковку КБ1" }));
  expect(one.onAction).toHaveBeenCalledWith(expect.anything(), expect.objectContaining({ id: "permit", items: ["КБ1"] }));
  expect(screen.queryByRole("button", { name: /Разрешить упаковку · / })).toBeNull();
  cleanup();
  show(card({ column: "accepted", group: "accepted", kbs: [waiting("КБ1"), waiting("КБ2")], started: [], action: { id: "permit", label: "Разрешить упаковку…" } }));
  expect(screen.getAllByRole("button", { name: /^Разрешить упаковку КБ/ })).toHaveLength(2);
  expect(screen.getByRole("button", { name: "Разрешить упаковку · 2 КБ…" })).toBeInTheDocument();
});

it("«Отгрузить» считает по единицам: 150 м и 10 шт не складываются", () => {
  const line = (id: string, unit: string, picked: string) => ({ id, project: "663К.1", item_index: id, name: "Позиция", unit, picked, requested: picked });
  show(card({ column: "to_ship", group: "to_ship", kbs: [], started: [], action: { id: "ship", label: "Отгрузить" },
    shipment: { id: "s1", status: "Упакована", pl_number: "PL1", dn_number: "DN1", upd_type: "ЭДО", upd_number: "1", upd_url: "x", terms: "ДОСТАВКА ТК", carrier: "СДЭК", track_number: "", receiver: "", contact: "", phone: "", shipping_point: "", note: "", tk_note: "",
      inherited: [], missing_data: [], missing_ship: [], lines: [line("КБ1", "м", "150"), line("КБ2", "шт", "10")] } }));
  expect(screen.getByRole("button", { name: /^Отгрузить 150.м · 10.шт$/ })).toBeInTheDocument();
});

it("самовывоз: вместо адреса в блоке написано «самовывоз»", () => {
  show(card({ column: "accepted", group: "accepted", kbs: [kb("КБ1")], started: [] }), { groups: [{ delivery: delivery({ terms: "САМОВЫВОЗ", carrier: "Самовывоз" }), items: ["КБ1"] }] });
  expect(within(screen.getByRole("region", { name: "Получатель" })).getByText("самовывоз")).toBeInTheDocument();
  expect(screen.queryByText("Тула, Ленина 1")).toBeNull();
});

it("«Остаток» — число; ранняя приёмка названа «Принять досрочно…», как в «⋯» карточки; сверх заказа объяснено", () => {
  const early = kb("КБ1", { delivered: "0", stage: "В работе", launched: "40" });
  const done = kb("КБ2", { delivered: "0", stage: "ОТК пройден" });
  const handed = kb("КБ3", { delivered: "7", stage: "В работе" });
  show(card({ column: "production", group: "work", kbs: [early, done, handed], started: [early, done, handed] }));
  const row = (index: string) => screen.getByRole("cell", { name: index }).closest("tr")!;
  expect(row("КБ1").querySelector('[data-label="Остаток"]')).toHaveTextContent(/^10Принять досрочно…$/);
  expect(within(row("КБ1")).getByRole("button", { name: "Принять досрочно КБ1" })).toBeInTheDocument();
  expect(row("КБ1").querySelector('[data-label="Запущено"]')).toHaveTextContent("40 · сверх заказа 30");
  // Цех закончил или уже сдал — это не «досрочно».
  expect(within(row("КБ2")).getByRole("button", { name: "Принять КБ2" })).toHaveTextContent(/^Принять…$/);
  expect(row("КБ3").querySelector('[data-label="Остаток"]')).toHaveTextContent(/^10Принять 7\sшт…$/);
  expect(row("КБ2").querySelector('[data-label="Запущено"]')!.textContent).toBe("10");
});

it("«Срок»: свой срок отправки — как есть; не задан — срок проекта с пометкой «(проект)»; нет обоих — «—»", () => {
  const value = card({ column: "accepted", group: "accepted", kbs: [kb("КБ1", { accepted: "10" })], started: [], deadline: "2027-01-16" });
  const term = () => screen.getByRole("region", { name: "Срок и комментарии" }).querySelector('[data-label="Срок"]')!;
  show(value);
  expect(term()).toHaveTextContent(/^20\.12\.2026$/);
  cleanup();
  show(value, { projectCard: { project: "663К.1", version: 1, plan_date: null, note: "", ...delivery() } });
  expect(term()).toHaveTextContent(/^16\.01 \(проект\)$/);
  cleanup();
  show(card({ column: "accepted", group: "accepted", kbs: [kb("КБ1", { accepted: "10" })], started: [], deadline: null }), { projectCard: null });
  expect(term()).toHaveTextContent(/^—$/);
});
