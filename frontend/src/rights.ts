import { useSyncExternalStore } from "react";
import type { Principal } from "./api";
import { accessLevelOf, canSee, canWrite } from "./navigation";

/* Права «Сканирование документов» (scan) и «Печать документов» (print) нужны глубоко в экранах, куда принципал не
   доходит пропсами. App кладёт сюда вошедшего человека; пока никого не положили (тесты отдельных экранов) — кнопки
   видны, а запрет всё равно держит сервер. */
let current: Principal | null = null;
const listeners = new Set<() => void>();

export function setRightsPrincipal(principal: Principal | null) {
  current = principal;
  listeners.forEach((listener) => listener());
}

const subscribe = (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener); }; };
const snapshot = () => current;

export function useCurrentUserId(): string | null {
  return useSyncExternalStore(subscribe, snapshot, snapshot)?.user.id ?? null;
}

/** Может ли вошедший действовать в разделе («edit»): суперадмин/админ — всегда; в «Смотреть как сотрудник» — никто. */
export function useCanAct(section: string): boolean {
  const principal = useSyncExternalStore(subscribe, snapshot, snapshot);
  return principal ? canWrite(principal, section) : true;
}

/** Видит ли вошедший раздел (просмотр достаточно): ссылка на раздел нужна только тем, у кого он есть. */
export function useCanSee(section: string): boolean {
  const principal = useSyncExternalStore(subscribe, snapshot, snapshot);
  return principal ? canSee(principal, section) : true;
}

/** Ставит и переустанавливает агентов на ПК цеха — суперадминистратор: сервер (`scan_agent_install.py`) смотрит на уровень
 *  самой учётки, «Режим админа» не в счёт. Пока вошедшего не положили, шаги установки не показываются. */
export function useInstallsAgents(): boolean {
  const principal = useSyncExternalStore(subscribe, snapshot, snapshot);
  return principal !== null && accessLevelOf(principal) === "superadmin";
}

export const useCanScan = () => useCanAct("scan");
export const useCanPrint = () => useCanAct("print");
