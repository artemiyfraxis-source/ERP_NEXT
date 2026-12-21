import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

const STORAGE_PREFIX = "erp.drafts:";

function storage(): Storage | null {
  try { return window.sessionStorage; } catch { return null; }
}

/** Неотправленные формы в памяти оболочки, по пользователю (аудит F07): истёкшая сессия, вход другого сотрудника на
 *  общем ПК или уход в другой раздел не стирают введённую пачку. Память вкладки плюс sessionStorage (перезагрузка
 *  страницы черновик возвращает), не сервер. Другой пользователь чужих черновиков не получает;
 *  «Выйти» стирает черновики вышедшего; форма стирает свой черновик после подтверждённой записи. */
export class DraftStore {
  private readonly byUser = new Map<string, Map<string, unknown>>();

  /** `persist` — писать в sessionStorage (оболочка); без него только память (тесты форм, один экземпляр на тест). */
  constructor(private readonly persistent = false) {}

  /** Память вкладки + sessionStorage: F5 и автоперезагрузка после релиза возвращают черновик (тот же пользователь,
   *  та же вкладка). Что не сериализуется в JSON — остаётся только в памяти. */
  private drafts(userId: string, create: boolean): Map<string, unknown> | undefined {
    const known = this.byUser.get(userId);
    if (known) return known;
    const drafts = new Map<string, unknown>();
    if (!this.persistent) { if (create) this.byUser.set(userId, drafts); return create ? drafts : undefined; }
    try {
      const raw = storage()?.getItem(STORAGE_PREFIX + userId);
      const parsed = raw ? (JSON.parse(raw) as Record<string, unknown>) : null;
      if (parsed && typeof parsed === "object") for (const [key, value] of Object.entries(parsed)) drafts.set(key, value);
    } catch { /* повреждённая запись — как будто черновика нет */ }
    if (!create && !drafts.size) return undefined;
    this.byUser.set(userId, drafts);
    return drafts;
  }

  private persist(userId: string) {
    const store = this.persistent ? storage() : null;
    if (!store) return;
    const drafts = this.byUser.get(userId);
    const plain: Record<string, unknown> = {};
    drafts?.forEach((value, key) => {
      try { JSON.stringify(value); plain[key] = value; } catch { /* только память */ }
    });
    try {
      if (Object.keys(plain).length) store.setItem(STORAGE_PREFIX + userId, JSON.stringify(plain));
      else store.removeItem(STORAGE_PREFIX + userId);
    } catch { /* квота или приватный режим: остаётся память вкладки */ }
  }

  get<T>(userId: string, key: string): T | undefined {
    return this.drafts(userId, false)?.get(key) as T | undefined;
  }

  set(userId: string, key: string, value: unknown) {
    this.drafts(userId, true)!.set(key, value);
    this.persist(userId);
  }

  delete(userId: string, key: string) {
    this.drafts(userId, false)?.delete(key);
    this.persist(userId);
  }

  clearUser(userId: string) {
    this.byUser.delete(userId);
    try { if (this.persistent) storage()?.removeItem(STORAGE_PREFIX + userId); } catch { /* nothing to clear */ }
  }

  /** Есть ли хоть один неотправленный черновик. Формы стирают черновик, когда пусты (`save(null)`), поэтому
   *  в хранилище лежит только введённое. */
  hasAny(): boolean {
    for (const drafts of this.byUser.values()) if (drafts.size) return true;
    return false;
  }
}

let activeStore: DraftStore | null = null;

/** Для автоперезагрузки (UpdateBanner): в оболочке есть неотправленная форма. */
export function hasUnsentDrafts(): boolean {
  return activeStore?.hasAny() ?? false;
}

const DraftContext = createContext<{ store: DraftStore; userId: string } | null>(null);

export function DraftProvider({ store, userId, children }: { store: DraftStore; userId: string; children: ReactNode }) {
  const value = useMemo(() => ({ store, userId }), [store, userId]);
  useEffect(() => {
    activeStore = store;
    return () => { if (activeStore === store) activeStore = null; };
  }, [store]);
  return <DraftContext.Provider value={value}>{children}</DraftContext.Provider>;
}

export interface FormDraft<T> {
  /** Черновик этого пользователя на момент открытия формы (undefined — нет). */
  initial: T | undefined;
  /** Запомнить состояние формы; null — стереть (форма пуста или запись подтверждена). */
  save: (value: T | null) => void;
}

/** Черновик формы `key` текущего пользователя. Вне оболочки (тест одной страницы) — ничего не хранит. */
export function useFormDraft<T>(key: string): FormDraft<T> {
  const context = useContext(DraftContext);
  const [initial] = useState<T | undefined>(() => context?.store.get<T>(context.userId, key));
  return useMemo(() => ({
    initial,
    save: (value: T | null) => {
      if (!context) return;
      if (value === null) context.store.delete(context.userId, key);
      else context.store.set(context.userId, key, value);
    },
  }), [context, initial, key]);
}
