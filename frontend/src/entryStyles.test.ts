import { expect, it } from "vitest";
import entry from "./entryStyles.ts?raw";

/* CSS раздела, попавший в его отдельный кусок, встаёт в каскаде после styles.css, а старый бандл (ТСД, Chrome 70)
   вставляет его тегом <style>, который CSP (`style-src 'self'`) блокирует — стиля там нет вовсе. Поэтому новый .css
   дописывают в entryStyles.ts перед styles.css. Ниже — то, что и до разделения по разделам грузилось своими кусками. */
const OWN_CHUNK = [
  "./ShipDatePlan.css", "./VnaJournal.css", "./cuttingQueue.css", "./equipmentSetup.css", "./machineSetup.css",
  "./machineWork.css", "./machines.css", "./markingSetup.css", "./ob019Body.css", "./ob019Setup.css", "./ob019Shell.css",
  "./ob099.css", "./semiLeftovers.css",
];
const OWN_CHUNK_FOLDERS = ["./harness/", "./vnaClassic/"];

it("каждый .css раздела есть во входных стилях (или давно грузится своим куском)", () => {
  const files = Object.keys(import.meta.glob("./**/*.css"));
  const listed = [...entry.matchAll(/^import "(\.\/[^"]+\.css)";/gm)].map((match) => match[1]);
  const missing = files.filter((file) => !listed.includes(file) && !OWN_CHUNK.includes(file)
    && !OWN_CHUNK_FOLDERS.some((folder) => file.startsWith(folder)));
  expect(missing, "допишите в entryStyles.ts перед styles.css").toEqual([]);
  expect(listed.slice(-2)).toEqual(["./styles.css", "./responsive.css"]);
});
