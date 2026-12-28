// После `vite build`: каждый кусок, который качается вперёд (src/aheadChunks.json), назван в .vite/manifest.json сборки —
// по одному разу в современной и в старой (-legacy). Иначе фоновая докачка (src/downloadChunk.ts) молча не качает ничего:
// после переименования файла или слияния кусков скан сразу после открытия раздела снова пропадает.
// `node scripts/check-ahead-chunks.mjs [папка сборки]` — по умолчанию dist.
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const frontend = fileURLToPath(new URL("..", import.meta.url));
const read = (file) => JSON.parse(readFileSync(file, "utf8"));
const wanted = Object.entries(read(path.join(frontend, "src/aheadChunks.json")));
const dist = process.argv[2] ?? path.join(frontend, "dist");
const built = Object.values(read(path.join(dist, ".vite/manifest.json")));

const wrong = [];
for (const [name, what] of wanted) for (const [bundle, legacy] of [["современной", false], ["старой (-legacy)", true]]) {
  // Так же ищет downloadChunk.ts.
  const found = built.filter((chunk) => chunk.name === name && chunk.file.includes("-legacy-") === legacy).length;
  if (found !== 1) wrong.push(`  «${name}» (${what}): в ${bundle} сборке кусков с этим именем — ${found}, нужен один`);
}
if (wrong.length) {
  console.error(`Фоновая докачка не найдёт свой кусок сборки (список — frontend/src/aheadChunks.json):\n${wrong.join("\n")}\n`
    + "Файл переименован или кусок слит с другим — поправьте имя в списке и там, где объявлен раздел или окно.");
  process.exit(1);
}
console.log(`Фоновая докачка: куски (${wanted.length}) названы в обеих сборках.`);
