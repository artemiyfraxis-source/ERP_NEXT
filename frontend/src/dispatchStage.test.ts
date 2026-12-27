import { describe, expect, it } from "vitest";
import { DISPATCH_STAGES, projectDispatchStage, shipmentDispatchStage, shipmentStageHint, shipmentStageLabel, stageLabel, type DispatchStage } from "./dispatchStage";
import { isKnownStatus, statusTone } from "./statusTone";

describe("dispatchStage", () => {
  it("keeps the ladder order and Russian labels", () => {
    expect(DISPATCH_STAGES.map(([, label]) => label)).toEqual(["В ожидании", "В производстве", "Готово", "Принято", "Упаковано", "На отгрузку", "Отгружено"]);
  });

  it.each<[string, DispatchStage]>([
    ["Новый", "waiting"], ["ТК готова", "waiting"], ["КБ набрана", "waiting"], ["что-то новое", "waiting"], ["", "waiting"],
    ["В работе", "production"], ["Готово", "ready"], ["ОТК", "ready"], ["ОТК пройден", "ready"],
    ["Принято складом", "accepted"], ["Упаковано", "packed"], ["Отгружено", "shipped"],
  ])("project «%s» is %s", (word, stage) => expect(projectDispatchStage(word)).toBe(stage));

  it.each<[{ status: string; ready_to_ship?: boolean }, string, DispatchStage | null]>([
    [{ status: "Отгружена" }, "ОТК", "shipped"], [{ status: "Закрыта" }, "Новый", "shipped"],
    [{ status: "Упакована", ready_to_ship: true }, "ОТК", "to_ship"], [{ status: "Упакована", ready_to_ship: false }, "ОТК", "packed"], [{ status: "Упакована" }, "ОТК", "packed"],
    [{ status: "Новая" }, "Новый", "waiting"], [{ status: "Новая" }, "В работе", "production"], [{ status: "Собрана" }, "ОТК", "ready"],
    [{ status: "Собрана" }, "Готово", "ready"], [{ status: "Новая" }, "ОТК пройден", "ready"],
    [{ status: "Собрана" }, "Принято складом", "accepted"], [{ status: "Собрана" }, "Упаковано", "accepted"], [{ status: "Новая" }, "Отгружено", "accepted"],
    [{ status: "Отменена" }, "ОТК", null],
    [{ status: "Собрана", ready_to_ship: true }, "Принято складом", "to_ship"], [{ status: "Собрана", ready_to_ship: true }, "ОТК", "to_ship"], [{ status: "Новая", ready_to_ship: true }, "Принято складом", "accepted"],
  ])("shipment %j on project «%s» is %s", (shipment, word, stage) => expect(shipmentDispatchStage(shipment, word)).toBe(stage));

  it("one word and one colour for every status a shipment can have; the status itself stays in the hint", () => {
    const words = (["Новая", "Собрана", "Упакована", "Отгружена", "Закрыта", "Отменена"] as const).map((status) => shipmentStageLabel({ status }));
    expect(words).toEqual(["Не набрано", "Принято", "Упаковано", "Отгружено", "Отгружено", "Отменена"]);
    for (const status of ["Собрана", "Упакована"]) expect(shipmentStageLabel({ status, ready_to_ship: true })).toBe("На отгрузку");
    expect([[], [{ picked: "0" }], [{ picked: "0" }, { picked: "2,5" }]].map((lines) => shipmentStageLabel({ status: "Новая", lines }))).toEqual(["Не набрано", "Не набрано", "Принято"]);
    expect(statusTone("Не набрано")).toBe("neutral");  // пустая заявка не зелёная: принятого в ней нет
    for (const [stage] of DISPATCH_STAGES) expect([stage, isKnownStatus(stageLabel(stage))]).toEqual([stage, true]);
    expect(DISPATCH_STAGES.map(([, word]) => statusTone(word))).toEqual(["neutral", "info", "success", "success", "info", "info", "success"]);
    expect(shipmentStageHint({ status: "Закрыта" })).toBe("Статус «Закрыта»: уехала, документы на месте");
    expect(shipmentStageHint({ status: "Новый статус" })).toBe("Статус «Новый статус»");
  });
});
