import { ApiError } from "./api";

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

/* Адрес раздела (PJ-LIST PRJ-05): `?section=projects` — список (`&tab=internal` — «Внутренние»), `&project=…` — карточка,
   `&tab=…` у карточки — её вкладка. Открытие карточки — новый шаг истории («Назад» браузера возвращает к списку), смена
   вкладки — замена адреса. Итог удаления переживает переход к списку через `takeFlash`. */
export type ProjectsPlace = { project: string; tab: string; list: "commercial" | "internal" };

export function projectsPlace(): ProjectsPlace {
  const params = new URLSearchParams(window.location.search);
  const project = params.get("project") || "";
  const tab = params.get("tab") || "";
  return { project, tab: project ? tab : "", list: !project && tab === "internal" ? "internal" : "commercial" };
}

function projectsUrl(extra: Record<string, string>): URL {
  const url = new URL(window.location.href);
  url.search = "";
  url.searchParams.set("section", "projects");
  for (const [key, value] of Object.entries(extra)) if (value) url.searchParams.set(key, value);
  return url;
}

function moveTo(url: URL) {
  window.history.pushState({}, "", url);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

export function openProjectInUrl(project: string, tab = "") {
  moveTo(projectsUrl({ project, tab }));
}

let pendingFlash: Flash | null = null;

/** «← Проекты» и удаление: к списку; `flash` — итог, который список покажет баннером. */
export function backToProjects(flash?: Flash) {
  pendingFlash = flash ?? null;
  moveTo(projectsUrl({}));
}

export function takeFlash(): Flash | null {
  const flash = pendingFlash;
  pendingFlash = null;
  return flash;
}

export function setProjectsListTab(tab: "commercial" | "internal") {
  window.history.replaceState({}, "", projectsUrl({ tab: tab === "internal" ? "internal" : "" }));
}

export function setCardTabInUrl(project: string, tab: string) {
  window.history.replaceState({}, "", projectsUrl({ project, tab }));
}

/** Переход в другой раздел по ссылке из карточки: адрес — только новый раздел и его параметры (как у меню оболочки). */
export function goToSection(section: string, extra: Record<string, string> = {}) {
  const url = new URL(window.location.href);
  url.search = "";
  url.searchParams.set("section", section);
  for (const [key, value] of Object.entries(extra)) url.searchParams.set(key, value);
  moveTo(url);
}
