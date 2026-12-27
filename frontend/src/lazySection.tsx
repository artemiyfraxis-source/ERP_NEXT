import { lazy, useState, type ComponentType } from "react";

/* Раздел — отдельный кусок сборки (27.12.2026: один скрипт на 5,6 МБ шёл по внешнему адресу 4–8 с после каждого релиза).
   `React.lazy` и для уже скачанного куска один раз показывает «Загрузка…» (и держит её 300 мс), а до показа раздел не
   слышит сканер. Поэтому скачанный раздел рисуется сразу, а разделы со сканом качаются заранее (`preload`). */

/** Тот же компонент по типу пропсов, плюс `preload`. */
export type LazySection<C> = C & { preload: () => Promise<unknown> };

type AnyComponent = ComponentType<any>;

const sections: Array<() => Promise<unknown>> = [];

/** Скачать все разделы: тестам оболочки, чтобы экран открывался тем же рендером. */
export const preloadAllSections = () => Promise.all(sections.map((preload) => preload()));

export function lazySection<M, C extends AnyComponent>(load: () => Promise<M>, pick: (module: M) => C): LazySection<C> {
  let ready: AnyComponent | null = null;
  let pending: Promise<{ default: AnyComponent }> | null = null;
  const fetchChunk = () => pending ??= load().then(
    (module) => ({ default: (ready = pick(module)) }),
    // Неудачную загрузку не запоминаем: заранее не скачался — откроют раздел, попробует ещё раз.
    (error) => { pending = null; throw error; },
  );
  const Lazy = lazy(fetchChunk);
  function Section(props: object) {
    // Один раз на монтирование: смена типа элемента пересоздала бы раздел и стёрла набранное в нём.
    const [Component] = useState<AnyComponent>(() => ready ?? Lazy);
    return <Component {...props} />;
  }
  sections.push(fetchChunk);
  return Object.assign(Section, { preload: fetchChunk }) as unknown as LazySection<C>;
}
