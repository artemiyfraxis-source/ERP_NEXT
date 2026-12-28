// Выданные ЭТК (документ без `endLetters`) рисуются байт в байт как на main: sha256 каждого вида (test/etkMainRenders.ts)
// сверяется с test/etkMainReference.json, снятым на чистой копии origin/main.
// Переснять эталон: скопировать этот файл и frontend/src/test/etkMainRenders.ts в чистую копию origin/main <sha>
// (`git worktree add <папка> origin/main`), там `cd frontend && ETK_REF_WRITE=src/test/etkMainReference.json npx vitest run
// src/etkMainReference.test.ts`, перенести json в ветку и закоммитить. С ветки эталон не снимать: он потеряет main, поэтому запись
// отказывает, когда HEAD не лежит на origin/main или файлы репозитория правлены. Осознанное исключение — ETK_REF_REASON="почему":
// причина пишется в json рядом с SHA main, от которого идёт ветка.
// Сейчас эталон переснят с ветки etk-strip-tolerance-1228 (REASON и TAKEN ниже): допуск зачистки по умолчанию на экране и печати листа операции —
// изменились конец В операции 3 карты 713К.4 (диапазон карты «2–3 мм») и карта «допуск зачистки», на которой видны все допуски по умолчанию. Комплект ЭТК, ТД и прочие карты — прежние.
// Эталон временный: после репетиции букв концов на копии прода задача T5 заменит его обычным снимком.
// @ts-ignore — типы node в проекте не подключены: хеш, запись эталона и SHA копии
import { createHash } from "node:crypto";
// @ts-ignore — см. выше
import { writeFileSync } from "node:fs";
// @ts-ignore — см. выше
import { execSync } from "node:child_process";
import { cleanup } from "@testing-library/react";
import { afterAll, afterEach, beforeEach, describe, expect, it } from "vitest";
import { ETK_REF_NOW, etkMainPlainRenders, etkMainRenders, etkRefDocs, freezeClock, thawClock } from "./test/etkMainRenders";

type Reference = { main: string; /** Почему снят не с main (ETK_REF_REASON). */ reason?: string; now: string; views: Record<string, Record<string, string>> };

/** Сколько видов в эталоне: 9 документов и «оглавление и Э4». Лишний или пропавший вид — красный тест, а не тихий пропуск. */
const VIEW_COUNT = 161;

/** Единственное осознанное отличие от main, с которым эталон переснят. Причина действует только для этого снимка: TAKEN —
 *  отпечаток всех его видов, и следующий пересъём с ветки (любой изменившийся вид) снова красный. */
const REASON = "ЭТК-ДОПУСК 28.12: зачистка на листе операции — ±1 мм у простого конца, ±0,2 мм под контакт, карта говорит сама — без допуска; 713К.4 (операция 3, конец В) и карта «допуск зачистки»";
const TAKEN = "04413b16fe916ae7";

const env = (globalThis as { process?: { env: Record<string, string | undefined> } }).process?.env ?? {};
const WRITE = env.ETK_REF_WRITE;
const git = (command: string): string => String(execSync(`git ${command}`, { stdio: ["ignore", "pipe", "pipe"] })).trim();
/** SHA, с которого снимают эталон: коммит main без правок в файлах репозитория, кроме самих файлов эталона. */
function referenceHead(): Pick<Reference, "main" | "reason"> {
  const main = git("rev-parse HEAD"), reason = (env.ETK_REF_REASON ?? "").trim();
  if (reason) return { main: git("merge-base HEAD origin/main"), reason }; // main, с которым сравнивают, а не коммит ветки
  try {
    git("merge-base --is-ancestor HEAD origin/main");
    git(`diff --quiet HEAD -- ":(top)" ${["src/etkMainReference.test.ts", "src/test/etkMainRenders.ts", "src/test/etkMainReference.json"].map((file) => `":(top,exclude)frontend/${file}"`).join(" ")}`);
  } catch {
    throw new Error(`Эталон снимают только с чистого коммита origin/main, а HEAD — ${main}. Иначе — ETK_REF_REASON="почему".`);
  }
  return { main };
}
const head = WRITE ? referenceHead() : { main: "" };

// Через Vite, а не по пути: в jsdom `import.meta.url` — http-адрес. Файла нет (снимают эталон) — пустой объект.
const stored = Object.values(import.meta.glob("./test/etkMainReference.json", { eager: true, import: "default" }))[0] as Reference | undefined;
const reference: Reference = WRITE || !stored ? { ...head, now: ETK_REF_NOW, views: {} } : stored;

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
  if (WRITE) writeFileSync(WRITE, `${JSON.stringify(reference, null, 1)}\n`);
});

describe("документ без endLetters — как на main, байт в байт", () => {
  it("эталон снят на main при тех же замороженных часах", () => {
    if (WRITE) return;
    expect(reference.main).toMatch(/^[0-9a-f]{40}$/);
    // Снятый не с main (ETK_REF_REASON) — для разбора, не для коммита: проходит только тот снимок, что назван REASON и TAKEN.
    if (reference.reason !== undefined) expect([reference.reason, sha(JSON.stringify(reference.views))]).toEqual([REASON, TAKEN]);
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
