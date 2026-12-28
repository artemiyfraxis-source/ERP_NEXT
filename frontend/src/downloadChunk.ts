/* Вперёд кусок качается через fetch(), а не import(): неудачный import() браузер помнит до перезагрузки страницы, и щелчок
   после обрыва связи показывал бы ошибку вместо окна; про неудачный fetch() не помнит никто. import() зовут, когда все
   файлы куска уже здесь (сборка отдаёт их на год, см. security_headers.py) — из списка `build.manifest` (vite.config). */

type Chunk = { file: string; name?: string; isEntry?: boolean; imports?: string[] };

async function arrived(url: string, init?: RequestInit): Promise<Response> {
  const response = await fetch(url, init);
  if (!response.ok) throw new Error(`${response.status} ${url}`);
  return response;
}

// Список читается один раз на вкладку. На вкладке, открытой до выпуска, это может быть уже список новой сборки: тогда
// вперёд скачаются лишние файлы, а щелчок покажет «Вышла новая версия» (старых файлов на сервере уже нет).
let listed: Promise<Record<string, Chunk>> | null = null;

function list(): Promise<Record<string, Chunk>> {
  return listed ??= arrived("/.vite/manifest.json", { cache: "no-store" }).then((response) => response.json() as Promise<Record<string, Chunk>>)
    .catch((error) => { listed = null; throw error; });
}

/** Скачать в кэш браузера файлы куска `name` и всего, что он берёт. `false` — сборка такого куска не называет: вперёд не
 *  качать ничего, import() тоже не звать. Отказ — какой-то файл не пришёл. */
export async function downloadChunk(name: string): Promise<boolean> {
  if (!import.meta.env.PROD) return true; // dev-сервер и тесты: списка сборки нет
  const manifest = await list();
  const legacy = String(import.meta.env.LEGACY) === "true"; // сборка подставляет true/false, vitest — строку
  const root = Object.keys(manifest).find((key) => manifest[key].name === name && manifest[key].file.includes("-legacy-") === legacy);
  if (!root) return false;
  const keys = new Set([root]);
  for (const key of keys) for (const next of manifest[key].imports ?? []) keys.add(next);
  // Точки входа страница уже выполняет — их заново не спрашиваем.
  const files = [...keys].filter((key) => !manifest[key].isEntry).map((key) => `/${manifest[key].file}`);
  await Promise.all(files.map(async (file) => (await arrived(file)).arrayBuffer()));
  return true;
}
