import { api, type ProductionSkill } from "./api";

/** Строка матрицы без монтажника — как её принимает сервер. */
export type SkillRow = Omit<ProductionSkill, "operator_id">;

/** Один монтажник в общем сохранении: что окно видело при открытии (`expected`) и его новая полная матрица. */
export interface OperatorSkillsChange {
  operator_id: string;
  expected: SkillRow[];
  skills: SkillRow[];
}

/** «Компетенции» одним сохранением (`skills_api.py`): все правки вместе; 409 — кого-то из них уже правил другой
 *  компьютер, сервер ничего не записал. */
export const saveSkillsTogether = (operators: OperatorSkillsChange[]) => api<void>("/api/production/skills", {
  method: "PUT", body: JSON.stringify({ operators }),
});
