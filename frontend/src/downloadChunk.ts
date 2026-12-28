import aheadChunks from "./aheadChunks.json";

/* Вперёд кусок качается через fetch(), а не import(): неудачный import() браузер помнит до перезагрузки страницы, и щелчок
   после обрыва связи показывал бы ошибку вместо окна; про неудачный fetch() не помнит никто. import() зовут, когда все
   файлы куска уже здесь (сборка отдаёт их на год, см. security_headers.py) — из списка `build.manifest` (vite.config). */

type Chunk = { file: string; name?: string; isEntry?: boolean; imports?: string[] };

async function arrived(url: string, init?: RequestInit): Promise<Response> {
  const response = await fetch(url, init);
  if (!response.ok) throw new Error(`${response.status} ${url}`);
  return response;
}

/* Вперёд — не больше двух запросов разом на все части вместе. На HTTP/1.1 (стенд, ПК цеха по LAN) у браузера шесть
   соединений на сервер: сотня файлов докачки занимала все, и запросы открытого окна стояли за ними (28.12.2026). Очередь
   идёт по порядку aheadChunks.json: разделы со сканом, окно «ЭТК», остальное. Щелчок очереди не ждёт: он зовёт import()
   сам. */
const AT_ONCE = 2;
type Turn = { rank: number; start: () => void };
const waiting: Turn[] = [];
let flying = 0;

function next() {
  while (flying < AT_ONCE && waiting.length) {
    const turn = waiting.reduce((first, one) => one.rank < first.rank ? one : first);
    waiting.splice(waiting.indexOf(turn), 1);
    turn.start();
  }
}

// Каждый адрес спрашивают один раз: общий файл двух частей не занимает два места. Неудачный забывается.
const asked = new Map<string, { turn: Turn; done: Promise<unknown> }>();

/** Запрос в свою очередь: место занято, пока не прочитано тело. */
function inTurn(url: string, rank: number, read: (response: Response) => Promise<unknown>, init?: RequestInit): Promise<unknown> {
  const known = asked.get(url);
  if (known) {
    known.turn.rank = Math.min(known.turn.rank, rank);
    return known.done;
  }
  const turn: Turn = { rank, start: () => {} };
  const done = new Promise<unknown>((resolve, reject) => {
    turn.start = () => {
      flying += 1;
      arrived(url, { priority: "low", ...init }).then(read).then(resolve, reject).then(() => { flying -= 1; next(); });
    };
  }).catch((error) => { asked.delete(url); throw error; });
  asked.set(url, { turn, done });
  waiting.push(turn);
  // Выбор — следующим шагом: сначала в очередь встают все, кто ждал тот же список, и порядок решает не первый пришедший.
  void Promise.resolve().then(next);
  return done;
}

/** Скачать в кэш браузера файлы куска `name` и всего, что он берёт. `false` — сборка такого куска не называет: вперёд не
 *  качать ничего, import() тоже не звать. Отказ — какой-то файл не пришёл. */
export async function downloadChunk(name: string): Promise<boolean> {
  if (!import.meta.env.PROD) return true; // dev-сервер и тесты: списка сборки нет
  const rank = Object.keys(aheadChunks).indexOf(name);
  // Список читается один раз на вкладку. На вкладке, открытой до выпуска, это может быть уже список новой сборки: тогда
  // вперёд скачаются лишние файлы, а щелчок покажет «Вышла новая версия» (старых файлов на сервере уже нет).
  const manifest = await inTurn("/.vite/manifest.json", rank, (response) => response.json(), { cache: "no-store" }) as Record<string, Chunk>;
  const legacy = String(import.meta.env.LEGACY) === "true"; // сборка подставляет true/false, vitest — строку
  const root = Object.keys(manifest).find((key) => manifest[key].name === name && manifest[key].file.includes("-legacy-") === legacy);
  if (!root) return false;
  const keys = new Set([root]);
  for (const key of keys) for (const next of manifest[key].imports ?? []) keys.add(next);
  // Точки входа страница уже выполняет — их заново не спрашиваем.
  const files = [...keys].filter((key) => !manifest[key].isEntry).map((key) => `/${manifest[key].file}`);
  await Promise.all(files.map((file) => inTurn(file, rank, async (response) => { await response.arrayBuffer(); })));
  return true;
}
