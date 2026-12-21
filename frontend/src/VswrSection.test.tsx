import { expect, it } from "vitest";
import { FILE_ACCEPT, VSWR_TONES, uploadProblems, vswrTone } from "./VswrSection";

it("the border verdict tells the assembly to turn the connector by 120° (one re-measure, then ОТК decides)", () => {
  expect(VSWR_TONES.edge.hint).toBe("в пределах погрешности ВАЦ от нормы — перемер: поверните разъём на 120° и подключите снова");
  expect(VSWR_TONES.edge.hint).not.toMatch(/3 подключ/);
});

it("a pass held for the controller (unconfirmed adapter) shows «ждёт подтверждения ОТК», not «на границе»", () => {
  expect(vswrTone({ verdict: "held", decision: { status: "held", uncertainty: null, text: "" } })).toBe("held");
  expect(VSWR_TONES.held.label).toBe("Ждёт подтверждения ОТК");
  expect(vswrTone({ verdict: "pass", decision: { status: "pass", uncertainty: 0.03, text: "выше нормы на 0,01, в пределах U ВАЦ ±0,03" } })).toBe("pass");
});

// 0258, СТО ФРАК-002 п. 12.4.1: изделие уже измерено — повторный замер загружается только с причиной.
it("asks for the re-measure reason when the item already has a measurement", () => {
  const base = { instrumentId: "planar", file: new File(["x"], "a.s2p"), bandFrom: "10", bandTo: "6000",
    norm: { status: "ok", reason: "", vswr_max: 1.45 } as unknown as Parameters<typeof uploadProblems>[0]["norm"], verdict: "", reason: "" };
  expect(uploadProblems(base)).toEqual([]);
  expect(uploadProblems({ ...base, remeasure: true, remeasureReason: "  " })).toEqual(["Изделие уже измерено — укажите причину повторного измерения"]);
  expect(uploadProblems({ ...base, remeasure: true, remeasureReason: "загрязнение соединителей" })).toEqual([]);
});

it("the missing-file reminder is a neutral hint, not a red error", () => {
  expect(uploadProblems({ instrumentId: "i1", file: null, bandFrom: "", bandTo: "", verdict: "", reason: "",
    norm: { status: "ok", reason: "", vswr_max: 1.45 } as unknown as Parameters<typeof uploadProblems>[0]["norm"] })).toEqual(["Приложите файл замера"]);
});

it("offers .s2p in the file dialog, the server needs S11 and S22", () => {
  expect(FILE_ACCEPT.split(",")).toContain(".s2p");
});

it("a norm without a band asks for the band before sending, a norm with a band does not", () => {
  const input = { instrumentId: "planar", file: new File(["x"], "a.s2p"), bandFrom: "", bandTo: "", verdict: "", reason: "" };
  const noBand = { status: "ok", reason: "", vswr_max: 1.45, band_mhz: [null, null] } as unknown as Parameters<typeof uploadProblems>[0]["norm"];
  const withBand = { ...noBand, band_mhz: [10, 6000] } as unknown as Parameters<typeof uploadProblems>[0]["norm"];
  expect(uploadProblems({ ...input, norm: noBand })).toEqual(["Укажите полосу замера: в норме ЭТК её нет"]);
  expect(uploadProblems({ ...input, norm: noBand, bandFrom: "10" })).toEqual(["Укажите полосу замера: в норме ЭТК её нет"]);
  expect(uploadProblems({ ...input, norm: noBand, bandFrom: "10", bandTo: "6000" })).toEqual([]);
  expect(uploadProblems({ ...input, norm: withBand, bandFrom: "10", bandTo: "6000" })).toEqual([]);
});
