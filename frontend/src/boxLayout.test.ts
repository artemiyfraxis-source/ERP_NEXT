import { describe, expect, it } from "vitest";
import cases from "./__fixtures__/boxPieces.json";
import { addBox, blankBox, boxesBody, boxesState, filled, heldBy, quantityProblems, removeBox, spread, type BoxDraft } from "./boxLayout";

const box = (quantity: string, more: Partial<BoxDraft> = {}): BoxDraft => ({ ...blankBox(), q: { КБ1: quantity }, ...more });
const item = (qty: number, unit = "шт") => [{ index: "КБ1", qty, unit }];

describe("количество в месте", () => {
  /* Та же таблица, что у `check_boxes` сервера (`backend/tests/shipping/test_whole_pieces.py`): правило одно. */
  it.each(cases)("$case", ({ unit, total, stored, boxes, refused }) => {
    const problems = quantityProblems(boxes.map((text) => box(text)), item(Number(total), unit), stored.map((quantity) => ({ items: [{ item_index: "КБ1", quantity }] })));
    expect(problems.flatMap((place, at) => place.КБ1 ? [at + 1] : [])).toEqual(refused);
  });

  it.each(cases.filter((row) => row.held))("окно упаковки, места отправки уже есть: $case", ({ unit, total, stored, boxes, refused, held = 0 }) => {
    const already = boxes.slice(0, held), sum = already.reduce((all, text) => all + Number(text), 0);
    const shipment = { lines: [{ item_index: "КБ1", picked: String(sum) }], boxes: [] };   // раскладки нет — всё набранное одним местом
    const state = boxesState(boxes.slice(held).map((text) => box(text)), item(Number(total) - sum, unit), [], heldBy(shipment as never));
    expect(stored.slice(0, held)).toEqual(already);
    expect(state.wrong).toEqual(refused.map((place) => `КБ1 в месте ${place}`));
  });

  it("слова отказа — под полем, поле названо с номером места, как на печати", () => {
    const state = boxesState([box("5,5"), box("4,5")], item(10), [], heldBy({ lines: [], boxes: ["1", "1"].map((quantity) => ({ items: [{ item_index: "КБ1", quantity }] })) } as never));
    expect(state.quantities.map((place) => place.КБ1)).toEqual(["штуки — только целым числом", "штуки — только целым числом"]);
    expect(state.wrong).toEqual(["КБ1 в месте 3", "КБ1 в месте 4"]);
    expect(state.ok).toBe(false);
  });

  it("сумма меньше и больше упакованного, пустое место — не готово; «1 000» — тысяча", () => {
    expect(boxesState([box("3"), box("1")], item(5)).laid[0].got).toBe(4);
    for (const boxes of [[box("3"), box("1")], [box("3"), box("4")], [box("5"), box("")]]) expect(boxesState(boxes, item(5)).ok).toBe(false);
    expect(boxesState([box("5"), box("")], item(5)).empty).toEqual([2]);
    expect(boxesState([box("1 000")], item(1000)).ok).toBe(true);
    expect(boxesBody([box("1 000")], item(1000))[0].items).toEqual([{ item_index: "КБ1", quantity: "1000" }]);
  });
});

describe("вес", () => {
  it("брутто меньше нетто — вопрос, а не отказ; не число — отказ", () => {
    const low = boxesState([box("5", { net: "5", gross: "4,9" })], item(5));
    expect([low.weights[0].low, low.ok]).toEqual([true, true]);
    const bad = boxesState([box("5", { gross: "abc" })], item(5));
    expect([bad.weights[0].gross, bad.weights[0].low, bad.ok, bad.wrong]).toEqual(["число в кг, например 12,5", false, false, ["брутто, место 1"]]);
  });

  it("вес только у одного места: названо место без веса", () => {
    expect(boxesState([box("3", { gross: "4" }), box("2")], item(5)).gross).toEqual({ sum: 4, missing: [2] });
    expect(boxesState([box("3", { gross: "4" }), box("2", { gross: "1,5" })], item(5)).gross).toEqual({ sum: 5.5, missing: [] });
  });
});

describe("места", () => {
  it("одно место держит всё упакованное и идёт за количеством КБ, пока в него не вписали другое", () => {
    const dims = [{ ...blankBox(), dims: "30х30х30" }];
    expect(filled(dims, item(5))[0].q).toEqual({ КБ1: "5" });
    expect(filled(dims, item(7))[0]).toMatchObject({ dims: "30х30х30", q: { КБ1: "7" } });
    expect(filled([box("3")], item(7))[0].q).toEqual({ КБ1: "3" });
  });

  it("новое место получает неразложенное, убранное отдаёт своё последнему", () => {
    const two = addBox([box("3")], item(5));
    expect(two[1].q).toEqual({ КБ1: "2" });
    const three = addBox([box("3"), box("1")], item(5));
    expect(removeBox(three, 0, item(5)).map((place) => place.q.КБ1)).toEqual(["1", "4"]);
    expect(filled(removeBox(two, 0, item(5)), item(5))[0].q).toEqual({ КБ1: "5" });
  });

  it("поровну: штуки целые, дробь старой записи — в одном месте, метры — по сотым", () => {
    const quantities = (qty: number, unit?: string) => spread([box(""), box("")], item(qty, unit)).map((place) => place.q.КБ1);
    expect(quantities(5)).toEqual(["3", "2"]);
    expect(quantities(2.5)).toEqual(["1,5", "1"]);
    expect(quantities(2.5, "м")).toEqual(["1,25", "1,25"]);
  });
});
