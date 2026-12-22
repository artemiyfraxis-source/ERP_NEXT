import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";
const { chromium } = createRequire("C:/Users/Артемий Васильев/AppData/Roaming/npm/node_modules/noop.js")("playwright");
const [,, htmlPath, outDir] = process.argv;
const b = await chromium.launch();
for (const [vn, o] of [["1536", { width: 1536, height: 864 }], ["tablet-1400", { width: 1400, height: 900, hasTouch: true }]]) {
  const c = await b.newContext({ viewport: { width: o.width, height: o.height }, hasTouch: !!o.hasTouch });
  const p = await c.newPage();
  for (const s of ["long", "vswr", "unread", "boxes", "nonorm"]) {
    await p.goto(pathToFileURL(htmlPath).href + "#" + s); await p.reload(); await p.waitForTimeout(300);
    await p.screenshot({ path: `${outDir}/${s}-${vn}.png` });
  }
}
await b.close();
