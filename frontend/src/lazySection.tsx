import { lazy, useState, type ComponentType } from "react";
import { isConnectionLost } from "./api";
import { askServerBuild, ChunkNotRequested, renewOnNextOpen } from "./ErrorBoundary";

/* Раздел — отдельный кусок сборки (27.12.2026: один скрипт на 5,6 МБ шёл по внешнему адресу 4–8 с после каждого релиза).
   `React.lazy` и для уже скачанного куска один раз показывает «Загрузка…» (и держит её 300 мс), а до показа раздел не
   слышит сканер. Поэтому скачанный раздел рисуется сразу, а разделы со сканом качаются заранее (`preload`). */

/** Тот же компонент по типу пропсов, плюс `preload`. */
export type LazySection<C> = C & { preload: () => Promise<unknown> };

type AnyComponent = ComponentType<any>;

export function lazySection<M, C extends AnyComponent>(load: () => Promise<M>, pick: (module: M) => C): LazySection<C> {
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
  return Object.assign(Section, { preload: fetchChunk }) as unknown as LazySection<C>;
}
