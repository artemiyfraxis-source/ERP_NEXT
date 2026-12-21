import { describe, expect, it } from "vitest";
import { CARRIERS, isPickupShipment, needsTrack, OWN_COURIER, shipmentCarrierText, termsFor } from "./carriers";

describe("shipment tracking rule", () => {
  it("keeps our courier a carrier delivery without requiring a track", () => {
    expect(termsFor(OWN_COURIER)).toBe("ДОСТАВКА ТК");
    expect(needsTrack({ terms: "ДОСТАВКА ТК", carrier: ` ${OWN_COURIER} ` })).toBe(false);
    for (const carrier of ["СДЭК", "Курьер внешний", "курьер (наш)", "old carrier"]) {
      expect(needsTrack({ terms: "ДОСТАВКА ТК", carrier })).toBe(true);
    }
    expect(needsTrack({ terms: "САМОВЫВОЗ", carrier: "" })).toBe(false);
    expect(needsTrack({ terms: "ДОСТАВКА ТК", carrier: "Яндекс Доставка" })).toBe(false);
  });
  it("uses the server decision when provided", () => {
    expect(needsTrack({ terms: "ДОСТАВКА ТК", carrier: OWN_COURIER, track_required: true })).toBe(true);
    expect(needsTrack({ terms: "ДОСТАВКА ТК", carrier: "СДЭК", track_required: false })).toBe(false);
  });
});

describe("одно правило показа ТК", () => {
  it("самовывоз и пустой выбор — «—»; ТК остаётся как есть; null и пустая строка равны", () => {
    expect(shipmentCarrierText({ terms: "САМОВЫВОЗ", carrier: "" })).toBe("—");
    expect(shipmentCarrierText({ terms: "САМОВЫВОЗ", carrier: null })).toBe("—");
    expect(shipmentCarrierText({ terms: "ДОСТАВКА ТК", carrier: "Самовывоз" })).toBe("—");
    expect(shipmentCarrierText({ terms: null, carrier: "Самовывоз" })).toBe("—");
    expect(shipmentCarrierText({ terms: "ДОСТАВКА ТК", carrier: " СДЭК " })).toBe("СДЭК");
    expect(shipmentCarrierText({ terms: "ДОСТАВКА ТК", carrier: "" })).toBe("—");
    expect(isPickupShipment({ terms: "САМОВЫВОЗ", carrier: null })).toBe(true);
    expect(isPickupShipment({ terms: "ДОСТАВКА ТК", carrier: null })).toBe(false);
  });
  it("«Самовывоз» не предлагается как ТК, но условия по старому значению выводятся", () => {
    expect(CARRIERS).not.toContain("Самовывоз");
    expect(termsFor("Самовывоз")).toBe("САМОВЫВОЗ");
    expect(termsFor(null)).toBeNull();
    expect(needsTrack({ terms: "ДОСТАВКА ТК", carrier: null })).toBe(true);
  });
});
