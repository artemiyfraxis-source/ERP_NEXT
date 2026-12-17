import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { PageNoticeView } from "./TaskCardWindows";
import { cancelConsequences, noticeLine, splitNotice, staleWarning } from "./taskCardApi";
import type { ProductionTask } from "./api";

it("splits server lines into confirmations, warnings and «Сдвинуто», one per line, warnings never green", () => {
  const notice = splitNotice([
    "Записано 3 шт на этап 1, коробка 708К.2·КБ1·17.12·С01·1.",
    "Волков Дмитрий занят(а): ПЗ-0002",
    "Старт раньше окончания предыдущего этапа",
    "Сдвинуто: ПЗ-0001 · этап 3 «Прозвонка» (Смирнова) — 17.12 12:20–17.12 13:50",
    "…и ещё сдвинуто: 4",
  ]);
  const close = vi.fn();
  const { container } = render(<PageNoticeView notice={notice} close={close} />);

  expect(container.querySelector(".success-banner")?.textContent).toBe("Записано 3 шт на этап 1, коробка 708К.2·КБ1·17.12·С01·1.");
  expect(Array.from(container.querySelectorAll(".warning-inline li")).map((item) => item.textContent)).toEqual([
    "Волков Дмитрий занят(а): ПЗ-0002", "Старт раньше окончания предыдущего этапа",
  ]);
  expect(screen.getByText("Сдвинуто")).toBeInTheDocument();
  expect(Array.from(container.querySelectorAll(".tc-moved li")).map((item) => item.textContent)).toEqual([
    "ПЗ-0001 · этап 3 «Прозвонка» (Смирнова) — 17.12 12:20–17.12 13:50", "…и ещё сдвинуто: 4",
  ]);
  fireEvent.click(screen.getByRole("button", { name: "Скрыть" }));
  expect(close).toHaveBeenCalled();
});

it("draws nothing for an empty notice and picks the stale-plan line out of the warnings", () => {
  const { container } = render(<PageNoticeView notice={splitNotice([])} close={() => undefined} />);
  expect(container.firstChild).toBeNull();
  expect(staleWarning(["Всё готово 13.10", "План устарел: этап 2 стоял до 14.12 11:30 и не сдан"])).toEqual({
    stale: "План устарел: этап 2 стоял до 14.12 11:30 и не сдан", rest: ["Всё готово 13.10"],
  });
});

it("lists what a cancellation touches: running work, boxes, people, handed pieces", () => {
  const task = { number: "ПЗ-0001", quantity: 10, operations: [
    { id: "a", position: 1, stage: "Нарезка", operator_ids: ["p1"], state: "в работе", wip: { ok: "4", closed: "0" }, fact: { good: "0", defect: "0", processed: "0" } },
    { id: "b", position: 2, stage: "Сборка", operator_ids: ["p1", "p2"], state: "не начата", final: true, fact: { good: "3", defect: "0", processed: "3" } },
  ] } as unknown as ProductionTask;
  const lines = cancelConsequences(task, (id) => ({ p1: "Волков", p2: "Смирнова" })[id] ?? id);
  expect(lines[0]).toContain("этап 1 «Нарезка»");
  expect(lines).toContain("Штуки в коробках: этап 1 — 4.");
  expect(lines).toContain("Назначены люди: Волков, Смирнова — их окна освободятся.");
  expect(lines).toContain("Сдано по заданию: 3 из 10 шт — сданное остаётся.");
});

it("writes the times of a warning in the viewer's zone (Berlin), not in the shop's (Moscow)", () => {
  const past = { kind: "past" as const, text: "Старт 14.12.2026 11:46 — в прошлом (сейчас 17.12.2026 17:59)", start: "2026-12-14T11:46:00", now: "2026-12-17T17:59:00" };
  const overlap = { kind: "overlap" as const, text: "x", who: "Волков Дмитрий", label: "ПЗ-0002 · этап 3", start: "2026-12-14T11:46:00", until: "2026-12-14T13:42:00" };
  const input = { kind: "before_previous" as const, text: "x", stage: 2, stage_name: "Этикетки", ready: "2026-12-17T14:20:00", start: "2026-12-14T11:46:00" };

  // Форма «Плановый старт» показывает 09:46 (Берлин, МСК − 2 ч): в предупреждении то же время.
  expect(noticeLine(past, "Europe/Berlin")).toBe("Старт 14.12 09:46 — в прошлом (сейчас 17.12 15:59)");
  expect(noticeLine(overlap, "Europe/Berlin")).toBe("Волков Дмитрий занят(а): ПЗ-0002 · этап 3, 14.12 09:46–14.12 11:42");
  expect(noticeLine(input, "Europe/Berlin")).toBe("Старт раньше окончания этапа 2 «Этикетки» (17.12 12:20)");
  expect(noticeLine(past, "Europe/Moscow")).toBe("Старт 14.12 11:46 — в прошлом (сейчас 17.12 17:59)");
  // Старый ответ без полей — строка сервера как есть.
  expect(noticeLine({ kind: "past", text: "Старт 14.12.2026 11:46 — в прошлом" })).toBe("Старт 14.12.2026 11:46 — в прошлом");
});
