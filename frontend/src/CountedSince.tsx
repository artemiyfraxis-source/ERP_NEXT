import { formatDate } from "./format";
import "./countedSince.css";

/** Серая подпись у выбора периода: с какой даты ведётся учёт статистики (`counted_since` из ответа сервера). */
export function CountedSince({ since }: { since?: string | null }) {
  if (!since) return null;
  return <span className="counted-since">Учёт с {formatDate(since)} — пробный период не учитывается</span>;
}
