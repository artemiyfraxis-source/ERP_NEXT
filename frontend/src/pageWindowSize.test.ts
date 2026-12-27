// @ts-ignore — типы node в проекте не подключены, исходники читаются напрямую из src
import { readdirSync, readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

declare const process: { cwd(): string };

/* Охрана стандарта размера окон (10.12.2026, PRINCIPLES «Ширина»): размер окна задаёт его вид — `size`, ширин в пикселях
   у окон нет. Новый `<PageWindow width=…>` и инлайн-`style={{ width }}` на `.page-window` ломают тест.
   Файлы ниже ещё на старой `width` (она переводится в вид внутри PageWindow, `sizeOfWidth`): они принадлежат полосам,
   которые переключатся на `size` при ребейзе, — как только файл переведён, его надо убрать из списка. */
const ON_OLD_WIDTH = [
  "GenPfScheme.tsx", "GenCheck.tsx", "TcGenerator.tsx",                        // файлы генератора, PR #1369 / #1370
];
const dir = `${process.cwd()}/src`;
const files = readdirSync(dir).filter((name: string) => /\.tsx$/.test(name) && !/\.test\./.test(name));

/** Теги `<PageWindow …>` файла: от `<PageWindow` до закрывающей `>` вне фигурных скобок. */
function pageWindowTags(source: string): string[] {
  const tags: string[] = [];
  for (let at = source.indexOf("<PageWindow"); at >= 0; at = source.indexOf("<PageWindow", at + 1)) {
    let depth = 0; let end = at;
    for (; end < source.length; end += 1) {
      const char = source[end];
      if (char === "{") depth += 1;
      else if (char === "}") depth -= 1;
      else if (char === ">" && depth === 0 && source[end - 1] !== "=") break;
    }
    tags.push(source.slice(at, end + 1));
  }
  return tags;
}

describe("размер окон PageWindow", () => {
  it("новые окна задают size, а не width", () => {
    const offenders: string[] = [];
    for (const name of files) {
      if (ON_OLD_WIDTH.includes(name)) continue;
      for (const tag of pageWindowTags(readFileSync(`${dir}/${name}`, "utf8"))) {
        if (/\swidth=/.test(tag)) offenders.push(`${name}: ${tag.slice(0, 90)}`);
      }
    }
    expect(offenders).toEqual([]);
  });

  it("файлы из списка старой width ещё на ней (иначе — убрать из списка)", () => {
    for (const name of ON_OLD_WIDTH) {
      const tags = pageWindowTags(readFileSync(`${dir}/${name}`, "utf8"));
      expect(tags.some((tag) => /\swidth=/.test(tag)), name).toBe(true);
    }
  });

  it("на .page-window нет инлайн-стиля с шириной", () => {
    const offenders = files.filter((name: string) => /<[^<>]*className=(?:"[^"]*|\{[^}]*)\bpage-window\b[^<>]*\sstyle=/.test(readFileSync(`${dir}/${name}`, "utf8")));
    expect(offenders).toEqual([]);
  });

  it("границы видов лежат в одном месте — styles.css", () => {
    const css = readFileSync(`${dir}/styles.css`, "utf8");
    for (const kind of ["confirm", "s", "m", "l", "table"]) expect(css).toContain(`.page-window[data-size="${kind}"]`);
    expect(css).toContain(`.page-window[data-size="table"] { width: fit-content; min-width: min(96vw, max(72rem, 66vw)); }`);
  });

  it("на телефоне любое окно — во весь экран, без полей (§3a)", () => {
    const css = readFileSync(`${dir}/styles.css`, "utf8") as string;
    const phone = css.split("@media (max-width: 640px) {").find((part) => part.includes("--pw-full-h: 100dvh"))!;
    expect(phone).toContain("html .dialog-overlay[data-page-window] { padding: 0; }");
    expect(phone).toMatch(/\.dialog-overlay\[data-page-window\] > \.page-window\[data-size\] \{ width: 100%; [^}]*height: var\(--pw-full-h\); max-height: var\(--pw-full-h\);/);
    // Chrome 70 (ТСД склада) не знает dvh: сначала vh, dvh — только под @supports
    expect(phone).toMatch(/:root \{ --pw-full-h: 100vh; --pw-max-h: 100vh; \}\s*@supports \(height: 100dvh\)/);
    expect(phone).toMatch(/\[data-scan-strip\] \{ --pw-max-h: calc\(var\(--pw-full-h\) - 64px\); padding-bottom: 64px; \}/);
  });
});
