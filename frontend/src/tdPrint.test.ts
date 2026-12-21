import { afterEach, expect, it, vi } from "vitest";

vi.mock("./print", () => ({ openPrintHtml: vi.fn() }));
vi.mock("./tdPrintSheets", () => ({ buildTdKitHtml: vi.fn(() => "<p>комплект</p>") }));
vi.mock("./routeSheetPrint", () => ({ buildRouteSheetHtml: vi.fn(() => "<p>лист</p>") }));

import { openPrintHtml } from "./print";
import { ANNULLED_NO_PRINT, openRouteSheetPrint, openTdKitPrint } from "./tdPrint";
import type { TdPrintModel } from "./tdTypes";

afterEach(() => vi.clearAllMocks());

const model = (status: string) => ({ issue: { status } }) as unknown as TdPrintModel;

it("TC-05 (обход 21.12): an annulled issue is never printed as a valid kit or route sheet", () => {
  expect(() => openTdKitPrint(model("annulled"))).toThrow(ANNULLED_NO_PRINT);
  expect(() => openRouteSheetPrint(model("annulled"), { serial: "", batch: "", qty: "" })).toThrow(ANNULLED_NO_PRINT);
  expect(openPrintHtml).not.toHaveBeenCalled();

  openTdKitPrint(model("active"));
  openRouteSheetPrint(model("draft"), { serial: "", batch: "", qty: "" });
  expect(openPrintHtml).toHaveBeenCalledTimes(2);
});
