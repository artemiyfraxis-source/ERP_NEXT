import type { FulfillmentCandidate } from "./api";

/* «Возможно есть» (owner 12.10.2026): the row of a position is coloured by what the warehouse may hold for it.
   done — nothing left to pick · ok — an exact article with enough free quantity · maybe — only lookalikes, or exact but
   too little · none — nothing found. The articles on the warehouse are not normalized yet, hence «maybe».
   Shared by «Запросы на комплектацию» and the project's «Снабжение»; the matcher itself is the server's
   (`app.shared.article_match`). */
export type CandidateTone = "done" | "ok" | "maybe" | "none";

export function candidateTone(remaining: number, candidates: FulfillmentCandidate[]): CandidateTone {
  if (remaining <= 0.0001) return "done";
  if (!candidates.length) return "none";
  const exact = candidates.filter((candidate) => candidate.kind === "exact");
  return exact.reduce((sum, candidate) => sum + Number(candidate.available), 0) >= remaining - 0.0001 ? "ok" : "maybe";
}

export const CANDIDATE_LEGEND: Array<{ tone: CandidateTone; text: string }> = [
  { tone: "ok", text: "есть, хватает" },
  { tone: "maybe", text: "возможно есть: похожий артикул или не хватает" },
  { tone: "none", text: "на складе не найдено" },
  { tone: "done", text: "уже набрано" },
];

/** What the lot matched by (owner, 13.10.2026: the position's name against the warehouse article first, the КД article
    only when the name finds nothing). */
export function matchText(candidate: FulfillmentCandidate) {
  // «name_kd» (обход 09.12): наименование совпало нечётко, а артикул КД тот же — это та же деталь.
  if (candidate.match === "exact-name_kd") return "тот же артикул";
  if (candidate.by === "name") return candidate.kind === "exact" ? "по наименованию" : "похоже по наименованию";
  return candidate.kind === "exact" ? "тот же артикул" : "похожий артикул";
}

/** Подпись совпадения по его метке с сервера (`article_match.Match.label`) — для партий из «найдено». */
export function matchLabelText(match: string | undefined) {
  if (!match) return "";
  if (match === "exact-name_article") return "по наименованию";
  if (match === "exact-name_kd" || match === "exact") return "тот же артикул";
  return /^fuzzy-name/.test(match) ? "похоже по наименованию" : "похожий артикул";
}
