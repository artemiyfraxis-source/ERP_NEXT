import { useEffect, useState } from "react";
import { operationsApi } from "./api";

/** Сигнал ленты «Уведомления» об изменении числа непрочитанных (прочитали на странице). */
export const NOTIFICATIONS_CHANGED = "erp:notifications-changed";
const POLL_MS = 60000;

/** Колокольчик с числом непрочитанных на каждом экране (PortalApp.html paintBell_/notifRefresh). */
export function NotificationBell({ open }: { open: () => void }) {
  const [unread, setUnread] = useState(0);
  // Нет связи с ERP: число — последнее известное, подсказка говорит об этом (SHELL-05).
  const [offline, setOffline] = useState(false);

  useEffect(() => {
    let alive = true;
    // Один опрос за раз: пока сессия истекла, опрос ждёт входа (api.ts) — следующие не копятся за ним.
    let asking = false;
    // Сигнал пришёл во время опроса: один повторный опрос сразу после него (не параллельно).
    let again = false;
    const refresh = () => {
      if (asking) { again = true; return; }
      asking = true;
      operationsApi.unread()
        .then((result) => { if (alive) { setUnread(result.unread); setOffline(false); } })
        .catch((reason) => { if (alive && reason instanceof TypeError) setOffline(true); }) // сбой опроса не мешает работе
        .finally(() => { asking = false; if (again && alive) { again = false; refresh(); } });
    };
    const changed = (event: Event) => {
      const value = (event as CustomEvent<number>).detail;
      if (typeof value === "number") setUnread(value); else refresh();
    };
    refresh();
    const timer = window.setInterval(refresh, POLL_MS);
    window.addEventListener(NOTIFICATIONS_CHANGED, changed);
    return () => {
      alive = false;
      window.clearInterval(timer);
      window.removeEventListener(NOTIFICATIONS_CHANGED, changed);
    };
  }, []);

  const label = (unread > 0 ? `Уведомления: ${unread} непрочитанных` : "Уведомления") + (offline ? " (нет связи с ERP)" : "");
  return <button type="button" className="notif-bell" aria-label={label} title={label} onClick={open}>
    <span aria-hidden="true">🔔</span>
    {unread > 0 && <span className="notif-badge" data-testid="notif-badge">{unread > 99 ? "99+" : unread}</span>}
  </button>;
}
