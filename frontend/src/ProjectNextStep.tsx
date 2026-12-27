import { Fragment } from "react";
import type { Principal } from "./api";
import { canSee } from "./navigation";
import type { NextStepItem } from "./projectsApi";
import { goToSection, openProjectInUrl } from "./projectsShared";

/* «Дальше» проекта — одно действие в строке списка и в строке фактов карточки (UX: действие строки живёт в строке).
   Текст и место шага отдаёт сервер (`project_now.next_action`: `next_step` + `next_place`); здесь — куда ведёт ссылка и
   кто делает шаг, если раздел читателю не открыт. Цель открывается суженной до проекта, где она это умеет: «Комплектация
   и выдача» и «Приёмка с производства» — поиском `q`, ОТК — `project`; у «Ресурсного планирования» отбора по проекту нет. */

export const NEXT_PLACES: Record<string, { who: string; can: (principal: Principal) => boolean; go: (project: string) => void }> = {
  tc: { who: "выпускает технолог («Генератор техкарт»)", can: (p) => canSee(p, "tcgen"), go: (project) => openProjectInUrl(project, "gen") },
  kit: { who: "набирает склад («Комплектация и выдача»)", can: (p) => canSee(p, "fulfillment") || canSee(p, "handout"), go: (project) => goToSection("kitting", { q: project }) },
  shop: { who: "ведёт мастер цеха («Ресурсное планирование»)", can: (p) => canSee(p, "production"), go: () => goToSection("production") },
  qc: { who: "проверяет ОТК", can: (p) => canSee(p, "quality"), go: (project) => goToSection("quality", { project }) },
  stock: { who: "делает склад ГП («Приёмка с производства»)", can: (p) => canSee(p, "shipping") || canSee(p, "shipping_goods"), go: (project) => goToSection("intake", { q: project }) },
};

/** Все шаги «Дальше» строкой: у каждого своя ссылка. */
export function NextSteps({ steps, ...rest }: {
  project: string; steps: NextStepItem[]; principal: Principal; className?: string; here?: Partial<Record<string, () => void>>;
}) {
  if (!steps.length) return <span className="muted">—</span>;
  return <>{steps.map((item, index) => <Fragment key={item.step}>{index > 0 && " · "}<NextStep {...rest} step={item.step} place={item.place} /></Fragment>)}</>;
}

/** Ссылка туда, где шаг делается; без права на раздел — текст с подсказкой, кто делает шаг. `here` — шаг, который
 *  делается в этом же экране (карточка проекта открывает «Генератор» своей вкладкой, а не переходом). */
export function NextStep({ project, step, place, principal, className, here }: {
  project: string; step?: string; place?: string; principal: Principal; className?: string;
  here?: Partial<Record<string, () => void>>;
}) {
  if (!step) return <span className="muted">—</span>;
  const target = NEXT_PLACES[place ?? ""];
  if (!target) return <>{step}</>;
  if (!target.can(principal)) return <span title={`Шаг ${target.who}; раздел вам не открыт`}>{step}</span>;
  const go = here?.[place ?? ""] ?? (() => target.go(project));
  return <button type="button" className={`link-button${className ? ` ${className}` : ""}`} title={`Открыть, где это делается: ${target.who}`}
    onClick={(event) => { event.stopPropagation(); go(); }} onKeyDown={(event) => event.stopPropagation()}>{step}</button>;
}
