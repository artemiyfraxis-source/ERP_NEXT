import { expect, it } from "vitest";
import entry from "./entryStyles.ts?raw";

/* Все стили приложения — одним файлом в порядке entryStyles.ts (vite.config.ts, `cssCodeSplit: false`): отдельный
   кусок старый бандл вставил бы тегом <style>, который CSP блокирует. Файл, не названный в списке, попал бы в общий
   файл стилей в случайном месте каскада. Поэтому: всё, что импортирует приложение (по цепочке от main.tsx, и ленивые
   разделы тоже), есть в списке, и в списке нет ничего лишнего (мёртвый компонент не добавляет правил). `?url` — не в
   счёт: такой файл подключают <link> сами (старое окно стенда ВАЦ). */

const sources = import.meta.glob<string>("./**/*.{ts,tsx}", { query: "?raw", import: "default", eager: true });
const files = new Set(Object.keys(import.meta.glob("./**/*.css")));

/** `import … from "./x"`, `export … from "./x"`, `import "./x"`, `import("./x")`; `import type` не в счёт. */
const IMPORTS = /(?:^|\n)\s*(?:import|export)\s+(?!type\s)(?:[^'";]*?\sfrom\s+)?["'](\.[^"']+)["']|(?<![\w.])import\(\s*["'](\.[^"']+)["']\s*\)/g;

function resolve(from: string, spec: string): string {
  const parts = from.split("/").slice(0, -1);
  for (const part of spec.split("/")) {
    if (part === "..") parts.pop();
    else if (part !== ".") parts.push(part);
  }
  const base = parts.join("/");
  return [base, `${base}.ts`, `${base}.tsx`, `${base}/index.ts`, `${base}/index.tsx`].find((path) => path in sources) ?? base;
}

/** Таблицы стилей, до которых доходит приложение. Общие два файла называет только entryStyles.ts — они свои сразу. */
function imported(): string[] {
  const styles = new Set<string>(["./styles.css", "./responsive.css"]);
  const seen = new Set<string>(["./entryStyles.ts"]);
  const queue = ["./main.tsx"];
  while (queue.length) {
    const module = queue.pop()!;
    if (seen.has(module)) continue;
    seen.add(module);
    for (const match of sources[module]?.matchAll(IMPORTS) ?? []) {
      const spec = match[1] ?? match[2];
      if (spec.endsWith(".css")) styles.add(resolve(module, spec));
      else if (!spec.includes("?")) queue.push(resolve(module, spec));
    }
  }
  return [...styles].sort();
}

const listed = [...entry.matchAll(/^import "(\.\/[^"]+\.css)";/gm)].map((match) => match[1]);

it("в entryStyles.ts — ровно те .css, что импортирует приложение, каждый один раз", () => {
  const used = imported();
  // Обход дошёл и до ленивых разделов, и до их вложенных кусков — иначе проверка ничего не проверяет.
  expect(used).toEqual(expect.arrayContaining(["./styles.css", "./machines.css", "./ob019Setup.css",
    "./harness/editor/harness-editor.css", "./harness/component-library/component-library.css", "./vnaClassic/VnaClassic.css"]));
  expect(used.filter((file) => !listed.includes(file)), "допишите в entryStyles.ts перед styles.css").toEqual([]);
  expect(listed.filter((file) => !used.includes(file)), "этот .css приложение не импортирует — уберите строку").toEqual([]);
  expect(listed.filter((file) => !files.has(file))).toEqual([]);
  expect(new Set(listed).size).toBe(listed.length);
});

it("после общих стилей — только чертёж жгута, библиотека, «Оборудование» и «Наладка»; новый файл — перед ними", () => {
  const common = listed.indexOf("./styles.css");
  expect(listed[common + 1]).toBe("./responsive.css");
  const late = /^\.\/(harness\/|vnaClassic\/|ob0|machine|equipmentSetup|markingSetup|VnaJournal)/;
  expect(listed.slice(common + 2).filter((file) => !late.test(file))).toEqual([]);
});
