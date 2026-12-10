import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { buildBoard, distinctKbNames, type BoardRights } from "./intakeBoard";
import { IntakeBoard } from "./IntakeBoardView";
import type { DispatchShipment } from "./productionIntakeApi";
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

const board = (cards = buildBoard({ rows: [], shipments: [packed], addressees: [], rights: both, now: new Date(2026, 10, 9, 12) })) => render(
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
