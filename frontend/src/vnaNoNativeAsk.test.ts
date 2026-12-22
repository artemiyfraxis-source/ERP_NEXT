// @ts-ignore — типы node в проекте не подключены, исходники читаются напрямую из src
import { readdirSync, readFileSync } from "node:fs";
import { expect, it } from "vitest";

/* «ОК» системного окна нажимает Enter сканера: на стенде ВАЦ вопросы задаёт только окно ERP (`useConfirm`). */
declare const process: { cwd(): string };
const dir = `${process.cwd()}/src`;
const files = readdirSync(dir).filter((name: string) => /^(Vna|vna|Arinst|arinst|QcVna|RemeasureReason).*\.tsx?$/u.test(name) && !/\.(test|fixture)\./u.test(name));
const NATIVE = /(?<![.\w])(?:(?:window|globalThis|self)\s*\.\s*)?(?:confirm|alert|prompt)\s*\(/gu;

it("the bench asks nothing through the browser's own windows", () => {
  expect(files).toEqual(expect.arrayContaining(["VnaBench.tsx", "VnaStand.tsx", "VnaScreensEditor.tsx", "VnaBenchFailure.tsx", "QcVnaPanel.tsx", "RemeasureReason.tsx"]));
  expect(files.flatMap((name: string) => (readFileSync(`${dir}/${name}`, "utf8") as string).split("\n").flatMap((line, index) => line.match(NATIVE) ? [`${name}:${index + 1}: ${line.trim()}`] : []))).toEqual([]);
});

it("the scan itself: what it catches and what it lets through", () => {
  for (const bad of ["window.confirm(\"a\")", "if (confirm(\"a\"))", "!confirm (text)", "alert(\"a\")", "globalThis.prompt(\"a\")"]) expect(bad.match(NATIVE)).not.toBeNull();
  for (const good of ["arinstBenchApi.confirm(session.id)", "await ask({ title })", "confirmPass()", "onConfirm()"]) expect(good.match(NATIVE)).toBeNull();
});
