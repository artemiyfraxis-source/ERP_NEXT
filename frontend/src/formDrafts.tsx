import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

const STORAGE_PREFIX = "erp.drafts:";
/** Потолок записи одного пользователя в sessionStorage (символов JSON): больше — только память вкладки, запись стирается. */
export const MAX_STORED_CHARS = 1_000_000;

function storage(): Storage | null {
  try { return window.sessionStorage; } catch { return null; }
}

/** Сборка, в которой открыта вкладка: адрес главного модуля меняется с каждым релизом. */
function currentBuild(): string {
  try {
    const modules = Array.from(document.querySelectorAll("script[type=module][src]")).map((el) => el.getAttribute("src") ?? "");
    return modules.find((src) => /\/index-/.test(src)) ?? (modules.join("|") || "dev");
  } catch { return "dev"; }
}

const isObject = (value: unknown): value is Record<string, unknown> => typeof value === "object" && value !== null && !Array.isArray(value);

/** Какие черновики вообще попадают в sessionStorage: только перечисленные здесь формы заявки. Всё остальное (карточки,
 *  схемы ПФ и любая форма с паролем, токеном или PIN) живёт только в памяти вкладки. `schema` — версия формы: сменили
 *  форму так, что старый черновик не читается, — поднимите её; черновик другой сборки с другой схемой проходит `isDraft`,
 *  иначе отбрасывается с уведомлением. */
export const PERSISTED_DRAFTS: Record<string, {
  schema: string;
  isDraft: (value: unknown) => boolean;
  /** Введено ли что-то, что стоит ждать перед автоперезагрузкой (шапка без позиций — нет: она вернётся из хранилища). */
  hasContent: (value: unknown) => boolean;
}> = {
  "requests:create": {
    schema: "1",
    isDraft: (v) => isObject(v) && typeof v.creationKey === "string" && Array.isArray(v.calcRows) && typeof v.excelText === "string",
    hasContent: (v) => isObject(v) && ((Array.isArray(v.calcRows) && v.calcRows.length > 0) || (typeof v.excelText === "string" && v.excelText.trim() !== "")),
  },
  "requests:form-v2": {
    schema: "1",
    isDraft: (v) => isObject(v) && typeof v.creationKey === "string" && isObject(v.header)
      && Array.isArray(v.lines) && v.lines.every(isObject),
    hasContent: (v) => isObject(v) && Array.isArray(v.lines) && v.lines.some((line) =>
      isObject(line) && [line.name, line.design_article, line.link, line.price, line.price_with_vat, line.comment]
        .some((field) => typeof field === "string" && field.trim() !== "")),
  },
};

interface StoredDrafts { build: string; entries: Record<string, { schema: string; value: unknown }> }

/** Неотправленные формы в памяти оболочки, по пользователю (аудит F07): истёкшая сессия, вход другого сотрудника на
 *  общем ПК или уход в другой раздел не стирают введённую пачку. Память вкладки; формы из `PERSISTED_DRAFTS` ещё и в
 *  sessionStorage (F5 и автоперезагрузка возвращают их), с отметкой сборки и схемы. Другой пользователь чужих
 *  черновиков не получает; «Выйти» стирает черновики вышедшего; форма стирает свой черновик после подтверждённой записи. */
export class DraftStore {
  private readonly byUser = new Map<string, Map<string, unknown>>();
  private readonly discarded = new Map<string, number>();

  /** `persistent` — писать в sessionStorage (оболочка); без него только память (тесты форм, один экземпляр на тест). */
  constructor(private readonly persistent = false, private readonly build = currentBuild()) {}

  /** Читает сохранённые черновики пользователя в память; нечитаемые отбрасывает и считает. Вызывается один раз. */
  hydrate(userId: string): number {
    if (this.byUser.has(userId)) return this.discarded.get(userId) ?? 0;
    const drafts = new Map<string, unknown>();
    let dropped = 0;
    if (this.persistent) {
      try {
        const raw = storage()?.getItem(STORAGE_PREFIX + userId);
        const parsed = raw ? (JSON.parse(raw) as StoredDrafts) : null;
        if (isObject(parsed) && isObject(parsed.entries)) {
          for (const [key, entry] of Object.entries(parsed.entries)) {
            const known = PERSISTED_DRAFTS[key];
            if (!known || !isObject(entry)) { dropped += 1; continue; }
            const sameForm = parsed.build === this.build && entry.schema === known.schema;
            let valid = sameForm;
            if (!valid) { try { valid = known.isDraft(entry.value); } catch { valid = false; } }
            if (valid) drafts.set(key, entry.value); else dropped += 1;
          }
        } else if (raw) dropped += 1;
      } catch { dropped += 1; }
    }
    this.byUser.set(userId, drafts);
    this.discarded.set(userId, dropped);
    if (dropped || drafts.size) this.persist(userId);
    return dropped;
  }

  private persist(userId: string) {
    const store = this.persistent ? storage() : null;
    if (!store) return;
    const entries: StoredDrafts["entries"] = {};
    this.byUser.get(userId)?.forEach((value, key) => {
      const known = PERSISTED_DRAFTS[key];
      if (known) entries[key] = { schema: known.schema, value };
    });
    try {
      const json = JSON.stringify({ build: this.build, entries } satisfies StoredDrafts);
      if (!Object.keys(entries).length || json.length > MAX_STORED_CHARS) store.removeItem(STORAGE_PREFIX + userId);
      else store.setItem(STORAGE_PREFIX + userId, json);
    } catch { try { store.removeItem(STORAGE_PREFIX + userId); } catch { /* память вкладки остаётся */ } }
  }

  get<T>(userId: string, key: string): T | undefined {
    this.hydrate(userId);
    return this.byUser.get(userId)?.get(key) as T | undefined;
  }

  set(userId: string, key: string, value: unknown) {
    this.hydrate(userId);
    this.byUser.get(userId)!.set(key, value);
    this.persist(userId);
  }

  delete(userId: string, key: string) {
    this.hydrate(userId);
    this.byUser.get(userId)?.delete(key);
    this.persist(userId);
  }

  clearUser(userId: string) {
    this.byUser.delete(userId);
    this.discarded.delete(userId);
    try { if (this.persistent) storage()?.removeItem(STORAGE_PREFIX + userId); } catch { /* nothing to clear */ }
  }

  /** Есть ли неотправленный черновик, который перезагрузка потеряет или который стоит дождаться: форма с введёнными
   *  позициями или любая форма вне `PERSISTED_DRAFTS`. Шапка без позиций не считается. */
  hasAny(): boolean {
    for (const drafts of this.byUser.values()) {
      for (const [key, value] of drafts) {
        const known = PERSISTED_DRAFTS[key];
        // Незнакомая форма живёт только в памяти: перезагрузка её потеряет, ждём.
        try { if (!known || known.hasContent(value)) return true; } catch { return true; }
      }
    }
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
  // Черновик, который новая сборка не смогла прочитать: говорим об этом, форма открывается пустой.
  const [lost, setLost] = useState(() => store.hydrate(userId));
  useEffect(() => { setLost(store.hydrate(userId)); }, [store, userId]);
  useEffect(() => {
    activeStore = store;
    return () => { if (activeStore === store) activeStore = null; };
  }, [store]);
  return (
    <DraftContext.Provider value={value}>
      {lost > 0 && (
        <div className="update-pending" role="status">
          <span>Черновик не восстановлен: форма изменилась</span>
          <button type="button" className="secondary small" onClick={() => setLost(0)}>Понятно</button>
        </div>
      )}
      {children}
    </DraftContext.Provider>
  );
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
