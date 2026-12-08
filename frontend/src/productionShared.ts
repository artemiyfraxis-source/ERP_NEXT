import type { ProductionWorkSession } from "./api";

// Ключ повтора действия по сессии: двойной клик по той же кнопке в том же состоянии — один и тот же ключ, сервер не
// делает действие второй раз; после паузы и продолжения состояние другое — и ключ новый.
export function stepKey(session: ProductionWorkSession, action: string): string {
  return `${session.id}:${action}:${session.pause_seconds}:${session.pause_started_at ?? ""}`;
}

export function hours(seconds: number) {
  const value = (Number(seconds) || 0) / 3600;
  return `${(value < 10 ? value.toFixed(1) : String(Math.round(value))).replace(".", ",")} ч`;
}
