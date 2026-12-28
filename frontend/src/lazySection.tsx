import { lazy, Suspense, useState, type ComponentType, type ReactNode } from "react";
import type aheadChunks from "./aheadChunks.json";
import { isConnectionLost } from "./api";
import { downloadChunk } from "./downloadChunk";
import { askServerBuild, ChunkNotRequested, renewOnNextOpen, SectionErrorBoundary } from "./ErrorBoundary";

/* Раздел — отдельный кусок сборки (27.12.2026: один скрипт на 5,6 МБ шёл по внешнему адресу 4–8 с после каждого релиза).
   `React.lazy` и для уже скачанного куска один раз показывает «Загрузка…» (и держит её 300 мс), а до показа раздел не
   слышит сканер. Поэтому скачанный раздел рисуется сразу, а разделы со сканом качаются заранее (`ahead`). */

/** Тот же компонент по типу пропсов, плюс `preload` (import() сразу) и `ahead` (вперёд, пока никто не просил: import()
 *  только после того, как файлы куска скачаны, — см. downloadChunk.ts; без имени куска `chunk` не делает ничего). */
export type LazySection<C> = C & { preload: () => Promise<unknown>; ahead: () => Promise<unknown> };

type AnyComponent = ComponentType<any>;

/** Имя куска сборки, который качают вперёд, — только из aheadChunks.json: сборка проверяет, что каждое названо в ней
 *  (scripts/check-ahead-chunks.mjs). */
export type AheadChunk = keyof typeof aheadChunks;

export function lazySection<M, C extends AnyComponent>(load: () => Promise<M>, pick: (module: M) => C, chunk?: AheadChunk): LazySection<C> {
  let ready: AnyComponent | null = null;
  let pending: Promise<{ default: AnyComponent }> | null = null;
  let Lazy = lazy(fetchChunk);
  /* Браузер помнит неудачный import() до перезагрузки страницы (Chrome повторно и не спрашивает). Поэтому, когда связи
     заведомо нет, кусок не запрашивается вовсе — после возвращения связи раздел откроется без перезагрузки. */
  async function request(): Promise<M> {
    if ((navigator.onLine === false || isConnectionLost()) && await askServerBuild() === "down") throw new ChunkNotRequested();
    return load();
  }
  function fetchChunk(): Promise<{ default: AnyComponent }> {
    return pending ??= request().then(
      (module) => ({ default: (ready = pick(module)) }),
      (error) => {
        pending = null;
        // `React.lazy` помнит отказ навсегда: новый — когда ошибка уже на экране (см. ErrorBoundary.componentDidCatch).
        renewOnNextOpen.add(() => { Lazy = lazy(fetchChunk); });
        throw error;
      },
    );
  }
  function Section(props: object) {
    // Один раз на монтирование: смена типа элемента пересоздала бы раздел и стёрла набранное в нём.
    const [Component] = useState<AnyComponent>(() => ready ?? Lazy);
    return <Component {...props} />;
  }
  let coming: Promise<unknown> | null = null;
  function ahead(): Promise<unknown> {
    if (pending || !chunk) return pending ?? Promise.resolve();
    return coming ??= downloadChunk(chunk).then((found) => found ? fetchChunk() : undefined).finally(() => { coming = null; });
  }
  return Object.assign(Section, { preload: fetchChunk, ahead }) as unknown as LazySection<C>;
}

/* Часть раздела (28.12.2026): окно или вкладка, чей код нужен только после щелчка, — ЭТК, генератор, доска, карточка
   станка. Тот же `lazySection`; части названы поимённо, чтобы тесты скачивали их заранее и экран открывался тем же
   рендером. */
const parts: Array<() => Promise<unknown>> = [];

export function lazyPart<M, C extends AnyComponent>(load: () => Promise<M>, pick: (module: M) => C, chunk?: AheadChunk): LazySection<C> {
  const part = lazySection(load, pick, chunk);
  parts.push(part.preload);
  return part;
}

/** Скачать все объявленные части (и те, что объявит уже скачанная часть). */
export async function preloadParts() {
  for (let index = 0; index < parts.length; index += 1) await parts[index]();
}

/** Run once the browser has nothing more urgent (jsdom and Safari have no `requestIdleCallback`); returns the cancel. */
export function whenIdle(run: () => void): () => void {
  if (typeof window.requestIdleCallback === "function") {
    const handle = window.requestIdleCallback(run, { timeout: 2000 });
    return () => window.cancelIdleCallback(handle);
  }
  const timer = window.setTimeout(run, 200);
  return () => window.clearTimeout(timer);
}

const bare = (content: ReactNode) => content;

/** Место части: «Загрузка…» и сообщение о сбое стоят там же, где будет часть, — для окна `frame` даёт его рамку. Сама
 *  страницу не перезагружает: в окне и на экране вокруг может лежать набранное. */
export function LazyPart({ frame = bare, children }: { frame?: (content: ReactNode) => ReactNode; children: ReactNode }) {
  return <SectionErrorBoundary frame={frame} keepPage>
    <Suspense fallback={frame(<p className="empty">Загрузка…</p>)}>{children}</Suspense>
  </SectionErrorBoundary>;
}
