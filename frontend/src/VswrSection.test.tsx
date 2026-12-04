import { expect, it } from "vitest";
import { VSWR_TONES } from "./VswrSection";

it("the border verdict tells the assembly to turn the connector by 120° (one re-measure, then ОТК decides)", () => {
  expect(VSWR_TONES.edge.hint).toBe("в пределах погрешности ВАЦ от нормы — перемер: поверните разъём на 120° и подключите снова");
  expect(VSWR_TONES.edge.hint).not.toMatch(/3 подключ/);
});
