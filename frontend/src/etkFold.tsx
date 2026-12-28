import { createContext, useCallback, useContext, useEffect, useState, type ReactNode, type SyntheticEvent } from "react";

/* Свёрнутые блоки ЭТК (владелец 13.10: «по дефолту всё свёрнуто и по необходимости открывалось»). Каждый блок —
   схема жгута, требование безопасности, разделы операции, журнал ревизий — закрыт, пока сотрудник его не откроет;
   «Оснастка» и «Ход операции» открыты сразу (владелец 16.10: монтажнику они нужны каждый раз). Что сотрудник открыл
   или закрыл не по умолчанию, запоминается в этом браузере для него (localStorage), одно на все операции и ЭТК. */

/** Блоки, открытые, пока сотрудник их не закрыл. */
const OPEN_BY_DEFAULT: ReadonlySet<string> = new Set(["sec:Оснастка", "sec:Ход операции", "sec:Типовые дефекты СТО"]);

const FoldUser = createContext("");

/** Чьи открытые блоки помнить: id сотрудника, вошедшего в ERP. */
export function EtkFoldScope({ user, children }: { user: string; children: ReactNode }) {
  return <FoldUser.Provider value={user}>{children}</FoldUser.Provider>;
}

export const foldKey = (user: string, block: string) => `etk-fold:${user || "-"}:${block}`;

function readFold(key: string, byDefault: boolean): boolean {
  try {
    const stored = window.localStorage.getItem(key);
    return stored === "1" ? true : stored === "0" ? false : byDefault;
  } catch { return byDefault; }
}

function writeFold(key: string, open: boolean, byDefault: boolean) {
  try {
    if (open === byDefault) window.localStorage.removeItem(key);
    else window.localStorage.setItem(key, open ? "1" : "0");
  } catch { /* приватное окно или запрет хранилища: блок просто откроется как по умолчанию в следующий раз */ }
}

/** Открыт ли блок и обработчик `onToggle` для его `<details>`. */
export function useEtkFold(block: string): { open: boolean; onToggle: (event: SyntheticEvent<HTMLDetailsElement>) => void } {
  const key = foldKey(useContext(FoldUser), block);
  const byDefault = OPEN_BY_DEFAULT.has(block);
  const [state, setState] = useState(() => ({ key, open: readFold(key, byDefault) }));
  const open = state.key === key ? state.open : readFold(key, byDefault);
  const onToggle = useCallback((event: SyntheticEvent<HTMLDetailsElement>) => {
    const next = event.currentTarget.open;
    setState((current) => (current.key === key && current.open === next ? current : { key, open: next }));
    writeFold(key, next, byDefault);
  }, [key, byDefault]);
  return { open, onToggle };
}

/** Выбор сделан: тот же переключатель в другом месте страницы (вкладка под окном листа) показывает его сразу. */
const choiceListeners = new Set<(key: string, value: boolean) => void>();

/** Выбор сотрудника «да / нет», пока не сделан — null (решает экран); помнится так же, как раскрытые блоки. */
export function useEtkChoice(name: string): [boolean | null, (value: boolean) => void] {
  const key = foldKey(useContext(FoldUser), name);
  const read = (): boolean | null => {
    try {
      const stored = window.localStorage.getItem(key);
      return stored === "1" ? true : stored === "0" ? false : null;
    } catch { return null; }
  };
  const [state, setState] = useState(() => ({ key, value: read() }));
  const value = state.key === key ? state.value : read();
  useEffect(() => {
    const hear = (changed: string, next: boolean) => { if (changed === key) setState({ key, value: next }); };
    choiceListeners.add(hear);
    return () => { choiceListeners.delete(hear); };
  }, [key]);
  const choose = useCallback((next: boolean) => {
    setState({ key, value: next });
    choiceListeners.forEach((hear) => hear(key, next));
    try { window.localStorage.setItem(key, next ? "1" : "0"); } catch { /* приватное окно: до закрытия листа */ }
  }, [key]);
  return [value, choose];
}

/** `<details>` ЭТК, закрытый по умолчанию и помнящий своё состояние. `lazy` — содержимое строится только открытым
 *  (тяжёлая схема жгута грузится по щелчку). `openSummary` — строка раскрытого блока: то, что стало видно ниже, она не повторяет. */
export function EtkFold({ block, summary, openSummary, className, label, lazy = false, children }: {
  block: string; summary: ReactNode; openSummary?: ReactNode; className?: string; label?: string; lazy?: boolean; children: ReactNode;
}) {
  const { open, onToggle } = useEtkFold(block);
  return <details className={className} open={open} onToggle={onToggle} aria-label={label}>
    <summary>{open && openSummary !== undefined ? openSummary : summary}</summary>
    {(!lazy || open) && children}
  </details>;
}
