import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { buildBoard, distinctKbNames, type BoardRights } from "./intakeBoard";
import { IntakeBoard } from "./IntakeBoardView";
import type { DispatchShipment, IntakeRow } from "./productionIntakeApi";
import { formatNumber } from "./format";
import { shippedText } from "./ProductionIntakePage";

const both: BoardRights = { canManage: true, canWarehouse: true, canDispatch: true };
const line = (item_index: string, name: string) => ({ id: item_index, good_id: "g", project: "708К.1", item_index, article: "", name, requested: "1", picked: "1", shortage: "0", unit: "шт", grn: null });
const packed = {
  id: "s1", number: "ОТГ-1", version: 1, created_at: "2026-11-05T09:00:00", status: "Упакована", customer: "ООО «Научно-производственное предприятие Длинное»",
  receiver: "", shipping_point: "", contact: "", phone: "", terms: null, carrier: "", deadline: null, upd_type: null, upd_number: "", upd_date: null, upd_url: "",
  pl_number: "PL708К.1-1", dn_number: "", track_number: "", packed_at: null, shipped_at: null, manager: "", note: "", tk_note: "", places: 1, weight: "", boxes: [],
  inherited: [], missing_data: [], missing_ship: [], ready_to_ship: false,
  lines: [line("КБ1", "Кабельная сборка 1225-01 L=500"), line("КБ2", "Кабельная сборка 1225-02 L=750"), line("КБ3", "Кабельная сборка 1226-01")],
} as unknown as DispatchShipment;

const board = (cards = buildBoard({ rows: [], shipments: [packed], addressees: [], rights: both, now: new Date("2026-11-09T12:00:00+01:00") })) => render(
  <IntakeBoard cards={cards} busy={false} rights={{ canManage: true, canWarehouse: true, canPrint: false }} initial={{}} picked={null}
    onOpen={() => undefined} onAction={() => undefined} onPrint={() => undefined} menuOf={() => []} columnTools={() => null} onJournal={() => undefined} />);

afterEach(cleanup);

describe("карточка доски «Приёмка с производства»", () => {
  it("проект, PL и «⋯» — в первой строке, заказчик — целиком своей строкой", () => {
    board();
    const card = within(screen.getByRole("region", { name: "Упаковано" })).getByRole("article");
    const head = card.querySelector(".board-card-head")!;
    expect(within(head as HTMLElement).getByRole("button", { name: /^Открыть 708К\.1/ })).toHaveTextContent(/^708К\.1$/);
    expect(head.querySelector(".board-card-pl")).toHaveTextContent("PL708К.1-1");
    const org = card.querySelector(".board-card-org")!;
    expect(org).toHaveTextContent("ООО «Научно-производственное предприятие Длинное»");
    expect(org).toHaveAttribute("title", "ООО «Научно-производственное предприятие Длинное»");
  });

  it("у КБ одной карточки — различающаяся часть имени, полное имя — в подсказке", () => {
    board();
    const names = [...document.querySelectorAll(".kb-list td.nm")];
    expect(names.map((cell) => cell.textContent)).toEqual(["…1225-01 L=500", "…1225-02 L=750", "…1226-01"]);
    expect(names[0]).toHaveAttribute("title", "Кабельная сборка 1225-01 L=500");
  });

  it("пустая «На отгрузку» не требует ТК и трека: самовывозу они не нужны", () => {
    board([]);
    const empty = within(screen.getByRole("region", { name: "На отгрузку" })).getByText(/Готового к отгрузке нет/);
    expect(empty.textContent).toBe("Готового к отгрузке нет.");
    expect(empty.textContent).not.toMatch(/ТК|трек/);
  });
});

describe("«Производство»: сдано цехом и остаток заказа — разными словами (владелец 21.12)", () => {
  const kb = (project: string, over: Partial<IntakeRow>) => ({
    project, customer: "ООО «Пример»", deadline: null, item_index: "КБ1", name: "Жгут", unit: "шт", stage: "Готово", project_stage: "Готово",
    needed: "0", launched: "0", delivered: "0", accepted: "0", packed: "0", sent: "0", remaining: "0", good_id: "g", good_version: 1, grn: null, location: "", tasks: [], ...over,
  }) as IntakeRow;
  it("принятое — «принято N из M · осталось K» с «можно принять» на «Готово», а «ждёт приёмки» — только у сданного цехом", () => {
    const rows = [kb("901К.1", { needed: "90", accepted: "80", remaining: "10" }), kb("902К.1", { needed: "70", accepted: "50", remaining: "20" }),
      kb("903К.1", { needed: "1000", accepted: "300", remaining: "700" }), kb("904К.1", { stage: "В работе", project_stage: "В работе", needed: "70", launched: "70", delivered: "70", accepted: "50", remaining: "20" })];
    board(buildBoard({ rows, shipments: [], addressees: [], rights: both, now: new Date("2026-12-21T12:00:00+01:00") }));
    const column = screen.getByRole("region", { name: "Производство" });
    const text = (project: string) => within(column).getByRole("button", { name: new RegExp(`^Открыть ${project}`) }).closest("article")!.querySelector(".kb-list")!.textContent!.replace(/\u00a0/g, " ");
    expect(text("901К.1")).toBe("КБ1Жгутпринято 80 из 90 · осталось 10можно принять");
    expect(text("902К.1")).toBe("КБ1Жгутпринято 50 из 70 · осталось 20можно принять");
    expect(text("903К.1")).toBe(`КБ1Жгутпринято 300 из ${formatNumber(1000).replace(/\u00a0/g, " ")} · осталось 700можно принять`);
    expect(text("904К.1")).toBe("КБ1Жгутсдано цехом 20 · принято 50 из 70ждёт приёмки");
    expect(column.textContent).not.toMatch(/сдал/);
    expect(within(column).getAllByRole("button", { name: /^Принять КБ1/ })).toHaveLength(4);
  });
});

describe("distinctKbNames", () => {
  it("заменяет общие начальные слова на «…», только если у каждого имени что-то остаётся", () => {
    expect(distinctKbNames(["Кабельная сборка 1225-01", "Кабельная сборка 1225-02"])).toEqual(["…1225-01", "…1225-02"]);
    expect(distinctKbNames(["Жгут питания стойки", "Жгут питания блока"])).toEqual(["…стойки", "…блока"]);
    expect(distinctKbNames(["Кабельная сборка", "Кабельная сборка RG58"])).toEqual(["Кабельная сборка", "Кабельная сборка RG58"]);
    expect(distinctKbNames(["Жгут", "Кабель"])).toEqual(["Жгут", "Кабель"]);
    expect(distinctKbNames(["Кабельная сборка 1225"])).toEqual(["Кабельная сборка 1225"]);
    expect(distinctKbNames(["Жгут А", "Жгут А"])).toEqual(["Жгут А", "Жгут А"]);
    expect(distinctKbNames(["Жгут, тип 1", "Жгут, тип 2"])).toEqual(["…1", "…2"]);
    expect(distinctKbNames(["Жгут А", ""])).toEqual(["Жгут А", ""]);
  });
});

describe("итог «Отгрузить все готовые»", () => {
  it("глагол согласован с числом", () => {
    expect(shippedText(1)).toBe("Отгружена 1 отправка");
    expect(shippedText(3)).toBe("Отгружены 3 отправки");
    expect(shippedText(5)).toBe("Отгружено 5 отправок");
    expect(shippedText(21)).toBe("Отгружена 21 отправка");
    expect(shippedText(12)).toBe("Отгружено 12 отправок");
  });
});

describe("карточка говорит один раз (критика 22.12, I3)", () => {
  const kbRow = { project: "614К.1", customer: "ООО «Пример»", deadline: null, item_index: "КБ2", name: "Жгут питания блока", unit: "шт", stage: "Готово", project_stage: "Готово",
    needed: "40", launched: "40", delivered: "40", accepted: "40", packed: "35", sent: "0", remaining: "0", good_id: "g", good_version: 1, grn: null, location: "", tasks: [],
    pack_permission_remaining: "0" } as unknown as IntakeRow;
  it("нет разрешения: пилюля в строке КБ и одна кнопка — без блока «Менеджер»", () => {
    board(buildBoard({ rows: [kbRow], shipments: [], addressees: [], rights: both, now: new Date(2026, 11, 22, 12) }));
    const card = within(screen.getByRole("region", { name: "Принято" })).getByRole("article");
    expect(card.querySelector(".todo, .todo-wait")).toBeNull();
    expect(within(card).getByText("нет разрешения")).toBeInTheDocument();
    expect(within(card).getByRole("button", { name: "Разрешить упаковку…" })).toBeInTheDocument();
    expect(card.textContent!.match(/разреш/gi)).toHaveLength(2);
  });
});
