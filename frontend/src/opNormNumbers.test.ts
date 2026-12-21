import { expect, it } from "vitest";
import table from "./fixtures/opNormNumbers.json";
import { canonNumber_ } from "./tcGenLogic";

/** `opRow` (tcGenLogic): `nt` puts the first comma as a point, the config takes `canonNumber_` of it. The ETK refresh
 *  writes a БД.ОП norm into an issued card the same way (backend `generator_number`, same table). */
const nt = (value: string) => (value ? String(value).replace(",", ".") : "");

it.each(table.cases as Array<[string, string]>)("норма БД.ОП %j записывается в конфиг как %j", (input, written) => {
  expect(canonNumber_(nt(input))).toBe(written);
});
