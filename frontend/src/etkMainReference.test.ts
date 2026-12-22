// Выданные ЭТК (документ без `endLetters`) рисуются байт в байт как на main: sha256 каждого вида (test/etkMainRenders.ts)
// сверяется с test/etkMainReference.json, снятым на чистой копии origin/main.
// Переснять эталон: скопировать этот файл и frontend/src/test/etkMainRenders.ts в чистую копию origin/main <sha>
// (`git worktree add <папка> origin/main`), там `cd frontend && ETK_REF_WRITE=src/test/etkMainReference.json npx vitest run
// src/etkMainReference.test.ts`, перенести json в ветку и закоммитить. С ветки эталон не снимать: он потеряет main.
// @ts-ignore — типы node в проекте не подключены: хеш, запись эталона и SHA копии
import { createHash } from "node:crypto";
// @ts-ignore — см. выше
import { writeFileSync } from "node:fs";
// @ts-ignore — см. выше
import { execSync } from "node:child_process";
import { cleanup } from "@testing-library/react";
import { afterAll, afterEach, beforeEach, describe, expect, it } from "vitest";
import { ETK_REF_NOW, etkMainPlainRenders, etkMainRenders, etkRefDocs, freezeClock, thawClock } from "./test/etkMainRenders";

type Reference = { main: string; now: string; views: Record<string, Record<string, string>> };

/** Сколько видов в эталоне: 8 документов и «оглавление и Э4». Лишний или пропавший вид — красный тест, а не тихий пропуск. */
const VIEW_COUNT = 142;

const env = (globalThis as { process?: { env: Record<string, string | undefined> } }).process?.env ?? {};
const WRITE = env.ETK_REF_WRITE;
// Через Vite, а не по пути: в jsdom `import.meta.url` — http-адрес. Файла нет (снимают эталон) — пустой объект.
const stored = Object.values(import.meta.glob("./test/etkMainReference.json", { eager: true, import: "default" }))[0] as Reference | undefined;
const reference: Reference = WRITE || !stored ? { main: "", now: ETK_REF_NOW, views: {} } : stored;

const sha = (text: string): string => createHash("sha256").update(text).digest("hex").slice(0, 16);

/** sha256 каждого вида по всем операциям подряд («station 1», «station 2», … — одна строка). */
function prints(shown: Record<string, string>): Record<string, string> {
  const kinds = new Map<string, string[]>();
  Object.entries(shown).forEach(([key, value]) => {
    const kind = key.replace(/ \d+$/, "");
    kinds.set(kind, [...(kinds.get(kind) ?? []), `${key}\n${value}`]);
  });
  return Object.fromEntries([...kinds].map(([kind, parts]) => [kind, sha(parts.join("\n\n"))]));
}

beforeEach(freezeClock);
afterEach(() => { cleanup(); thawClock(); });

afterAll(() => {
  if (!WRITE) return;
  reference.main = String(execSync("git rev-parse HEAD")).trim();
  writeFileSync(WRITE, `${JSON.stringify(reference, null, 1)}\n`);
});

describe("документ без endLetters — как на main, байт в байт", () => {
  it("эталон снят на main при тех же замороженных часах", () => {
    if (WRITE) return;
    expect(reference.main).toMatch(/^[0-9a-f]{40}$/);
    expect(reference.now).toBe(ETK_REF_NOW);
    expect(Object.keys(reference.views).sort()).toEqual([...Object.keys(etkRefDocs()), "оглавление и Э4"].sort());
    expect(Object.values(reference.views).reduce((sum, views) => sum + Object.keys(views).length, 0)).toBe(VIEW_COUNT);
  });

  it.each(Object.keys(etkRefDocs()))("%s: экран, листы, окна, рисунки ПФ, печати", async (name) => {
    const views = prints(await etkMainRenders(etkRefDocs()[name]));
    if (WRITE) reference.views[name] = views;
    else expect(views).toEqual(reference.views[name]);
  }, 180_000);

  it("оглавление и схема Э4 по топологии", () => {
    const views = prints(etkMainPlainRenders());
    if (WRITE) reference.views["оглавление и Э4"] = views;
    else expect(views).toEqual(reference.views["оглавление и Э4"]);
  });
});
