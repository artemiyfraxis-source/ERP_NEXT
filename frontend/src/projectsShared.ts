import {
  ApiError,
  type KitsetTile,
} from "./api";
import { tcProgress } from "./ProjectCard";

export function stored(key: string, fallback: string) {
  try { return localStorage.getItem(key) || fallback; } catch { return fallback; }
}

/* Переключатели «Скрыть …» над списком проектов: чтобы отгруженные и закрытые по техкартам проекты не засоряли
   список. Помнятся у каждого пользователя отдельно; «Скрыть отгруженные» включён, пока его не выключили. */
export type HideKey = "shipped" | "working" | "tcReady" | "tcChecked" | "blocked";

export function hidden(item: KitsetTile, hide: Record<HideKey, boolean>, status: string) {
  const { total, tc, unreviewed } = tcProgress(item);
  // Статус «Отгружено», выбранный в фильтре явно, важнее переключателя.
  if (hide.shipped && item.status === "Отгружено" && status !== "Отгружено") return true;
  if (hide.working && item.status === "В работе" && status !== "В работе") return true; // владелец 19.10
  if (hide.tcReady && total > 0 && tc === total) return true;             // чип «ТК на все КБ»
  if (hide.tcChecked && total > 0 && tc === total && !unreviewed) return true; // и ни одной «не проверена»
  if (hide.blocked && item.blocker) return true;                           // СТОП, ОЖИД ИНФ, ОЖИД КОМПЛ
  return false;
}

export function message(reason: unknown, fallback: string) {
  return reason instanceof Error ? reason.message : fallback;
}

export function gone(reason: unknown) {
  return reason instanceof ApiError && reason.status === 404
    && !!reason.detail && typeof reason.detail === "object" && (reason.detail as { gone?: boolean }).gone === true;
}

/** File → base64 без префикса data:. */
export function readFileBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || "").split(",")[1] || "");
    reader.onerror = () => reject(new Error("Не удалось прочитать файл"));
    reader.readAsDataURL(file);
  });
}

export function openSection(section: string, extra: Record<string, string> = {}) {
  const url = new URL(window.location.href);
  url.searchParams.set("section", section);
  url.searchParams.delete("block");
  for (const [key, value] of Object.entries(extra)) url.searchParams.set(key, value);
  window.history.pushState({}, "", url);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

/** Итог, с которым карточка возвращает к списку (удаление проекта): текст и тон баннера. */
export type Flash = { text: string; tone: "ok" | "warn" };
