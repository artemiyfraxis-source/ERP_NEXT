import { createContext, useCallback, useContext, useState, type ReactNode } from "react";

/* Режим текста «Листа ТК»: «У станка» (коротко, по умолчанию) или «Полный по СТО». Один на весь документ; выбор
   сотрудника помнится в этом браузере для него (localStorage), как свёрнутые блоки (etkFold.tsx). Пока оба режима
   показывают одну и ту же карточку операции — переключатель только хранит выбор, по нему слой текста сменят следующие
   срезы; видно его по `data-etk-mode` на корне листа. */

export type EtkSheetModeName = "station" | "full";

export const ETK_SHEET_MODES: ReadonlyArray<{ mode: EtkSheetModeName; label: string }> = [
  { mode: "station", label: "У станка" },
  { mode: "full", label: "Полный по СТО" },
];

export const etkSheetModeKey = (user: string) => `etk-sheet-mode:${user || "-"}`;

function readMode(key: string): EtkSheetModeName {
  try {
    return window.localStorage.getItem(key) === "full" ? "full" : "station";
  } catch { return "station"; }
}

function writeMode(key: string, mode: EtkSheetModeName) {
  try {
    if (mode === "station") window.localStorage.removeItem(key);
    else window.localStorage.setItem(key, mode);
  } catch { /* приватное окно или запрет хранилища: в следующий раз откроется «У станка» */ }
}

interface EtkSheetModeValue { mode: EtkSheetModeName; setMode: (mode: EtkSheetModeName) => void }

const Mode = createContext<EtkSheetModeValue>({ mode: "station", setMode: () => undefined });

/** Режим листа для сотрудника `user`; вне провайдера хук отдаёт «У станка» без записи. */
export function EtkSheetModeProvider({ user, children }: { user: string; children: ReactNode }) {
  const key = etkSheetModeKey(user);
  const [state, setState] = useState(() => ({ key, mode: readMode(key) }));
  const mode = state.key === key ? state.mode : readMode(key);
  const setMode = useCallback((next: EtkSheetModeName) => {
    setState({ key, mode: next });
    writeMode(key, next);
  }, [key]);
  return <Mode.Provider value={{ mode, setMode }}>{children}</Mode.Provider>;
}

export function useEtkSheetMode(): EtkSheetModeValue {
  return useContext(Mode);
}
