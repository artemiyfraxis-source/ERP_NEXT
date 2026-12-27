// @ts-ignore — типы node в проекте не подключены (как в CustomerNames.test.tsx): исходник сервера читается напрямую
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import type { KitsetIssueAssembly } from "./api";
import { KD_EXTENSIONS } from "./kdFiles";
import { canSendKb } from "./projectSpecApi";
import cases from "./sendToKitting.cases.json";

describe("one rule on the screen and on the server", () => {
  // Та же таблица случаев проверяет `project_now.unsent_kbs` (backend/tests/workflows/test_project_now_next.py).
  it.each(cases)("КБ можно отправить на комплектацию: $name", ({ items, request, send }) => {
    const live = request && request !== "Отменена" ? { id: "r", no: "REQ.26.0000001", status: request } : null;
    expect(canSendKb({ index: "КБ1", name: "Жгут", run: "10", has_items: items !== "нет", nothing_to_pick: items === "нечего" ? "набирать нечего" : "", request: live } as unknown as KitsetIssueAssembly)).toBe(send);
  });

  it("the file window offers for КД exactly what the server accepts (PRJ-30)", () => {
    const { cwd } = (globalThis as unknown as { process: { cwd(): string } }).process;
    const source: string = readFileSync(`${cwd()}/../backend/app/workflows/project_kitset.py`, "utf-8");
    const list = /DOCUMENT_EXTENSIONS = frozenset\(([\s\S]*?)\.split\(\)/.exec(source)![1];
    expect([...KD_EXTENSIONS].sort()).toEqual([...list.matchAll(/"([^"]*)"/g)].map((part) => part[1]).join("").trim().split(/\s+/).sort());
    expect(KD_EXTENSIONS).not.toContain("exe");
  });
});
