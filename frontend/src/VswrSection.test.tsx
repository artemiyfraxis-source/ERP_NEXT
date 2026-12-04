import { expect, it } from "vitest";
import { VSWR_TONES, vswrTone } from "./VswrSection";

it("the border verdict tells the assembly to turn the connector by 120° (one re-measure, then ОТК decides)", () => {
  expect(VSWR_TONES.edge.hint).toBe("в пределах погрешности ВАЦ от нормы — перемер: поверните разъём на 120° и подключите снова");
  expect(VSWR_TONES.edge.hint).not.toMatch(/3 подключ/);
});

it("a pass held for the controller (unconfirmed adapter) shows «ждёт подтверждения ОТК», not «на границе»", () => {
  expect(vswrTone({ verdict: "held", decision: { status: "held", uncertainty: null, text: "" } })).toBe("held");
  expect(VSWR_TONES.held.label).toBe("Ждёт подтверждения ОТК");
  expect(vswrTone({ verdict: "pass", decision: { status: "pass", uncertainty: 0.03, text: "выше нормы на 0,01, в пределах U ВАЦ ±0,03" } })).toBe("pass");
});
