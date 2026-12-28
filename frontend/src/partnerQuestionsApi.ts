import { api } from "./api";

/** Строка состава, которую меняет вариант партнёра: количества на 1 шт, «0» — строки нет или она не применяется. */
export interface PartnerQuestionRow {
  art: string; name: string; unit: string; before: string; after: string;
  change: "added" | "removed" | "changed";
  tolling: { before: boolean; after: boolean };
  /** «% брака» и тип — тоже то, что запишет согласие; null — строки у нас нет. Прежний сервер их не присылает. */
  scrap?: { before: string | null; after: string };
  type?: { before: string | null; after: string };
  /** Наше количество отличается от записанного у строки партнёрского: его вписал человек. */
  typed?: boolean;
}

/** «Партнёр изменил КБ, по которой уже работали»: наша КБ сейчас и какой её сделает согласие (`partner_questions.question_payload`). */
export interface PartnerQuestion {
  id: string;
  kind: "changed" | "dropped" | "new";
  /** Наша КБ; у новой КБ партнёра — индекс, под которым она встанет. */
  index: string;
  why: string; asked_at: string; partner_number: string; partner_index: string | null;
  name: { before: string | null; after: string };
  run: { before: string | null; after: string; note: string };
  rows: PartnerQuestionRow[];
  /** Строк состава без изменений. */
  same: number;
  /** Отпечаток показанного варианта: «Принять» с другим сервер не проводит. Прежний сервер его не присылает. */
  variant?: string;
}

export interface PartnerQuestions { project: string; version: number; questions: PartnerQuestion[] }
export interface PartnerDecision { project: string; version: number; index: string; accepted: boolean; errors: string[] }

const path = (project: string) => `/api/techcards/kitsets/${encodeURIComponent(project)}/partner-questions`;

export const partnerQuestionsApi = {
  list: (project: string) => api<PartnerQuestions>(path(project)),
  decide: (project: string, id: string, accept: boolean, version: number, variant?: string) =>
    api<PartnerDecision>(`${path(project)}/${encodeURIComponent(id)}`, { method: "POST", body: JSON.stringify({ accept, version, variant }) }),
};
